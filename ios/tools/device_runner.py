#!/usr/bin/env python3
"""Install, launch and resume collection from a physical iOS test host.

Uses only devicectl's versioned JSON interface. Runtime credentials travel through
DEVICECTL_CHILD_ environment variables, never command arguments or saved logs.
A timeout leaves the app alone; --resume collects the same launch without reruns.
"""
import hashlib
import copy
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from upload_boundary import require_disposable_storage, require_settled_history, collection_budget
from rvi_network import network_authorization

ROOT=Path(__file__).resolve().parents[2]
BUNDLE='com.ft.perftest.ios'
sys.path.insert(0,str(ROOT/'tools/perf'))
RUN_ID=re.compile(r'\d{13}-(?:comparison-)?[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
RUNTIME_KEYS=('FT_PERF_DATAKIT_URL','FT_PERF_DATAWAY_URL','FT_PERF_CLIENT_TOKEN','FT_PERF_RUM_APP_ID',
              'FT_PERF_HTTP_URL','FT_PERF_HTTP_WORKLOAD_ID','FT_PERF_MATRIX_CASE_ID','FT_PERF_BASELINE_RUN_ID',
              'FT_PERF_REPLAY_CONTROL_RUN_ID',
              'FT_PERF_UPLOAD_SOFT_SECONDS','FT_PERF_UPLOAD_STEP_SECONDS','FT_PERF_UPLOAD_HARD_SECONDS',
              'FT_PERF_UPLOAD_SAMPLE_SECONDS','FT_PERF_UPLOAD_EMPTY_SAMPLES','FT_PERF_PROCESS_BOUNDARY')
TERMINAL=('completed','failed','stopped','interrupted','upload_pending')


class DeviceError(RuntimeError):pass


def device_failure_message(document):
    """Recognize actionable system codes without exposing the JSON environment."""
    errors=[document.get('error')]
    while errors:
        item=errors.pop()
        if not isinstance(item,dict):continue
        if item.get('BSErrorCodeDescription')=={'string':'Locked'}:
            return 'iOS device is locked; unlock it and keep the screen awake before launching the app'
        errors.extend(value for value in item.values() if isinstance(value,dict))
    return 'Device command failed; check device connection, trust, Developer Mode and signing'


def launch_environment(source,launch_id,fresh):
    env={k:v for k,v in source.items() if not k.startswith(('DEVICECTL_CHILD_','SIMCTL_CHILD_','FT_PERF_'))}
    for key in RUNTIME_KEYS:
        if key in source:env['DEVICECTL_CHILD_'+key]=source[key]
    env['DEVICECTL_CHILD_FT_PERF_LAUNCH_ID']=launch_id
    env['DEVICECTL_CHILD_FT_PERF_CACHE_ISOLATION']='fresh_install' if fresh else 'preserved'
    return env


class CoreDevice:
    def call(self,*arguments,env=None):
        # devicectl's JSON envelope can include the caller environment. Keep it
        # inside an owner-only temporary directory, parse, then remove it.
        with tempfile.TemporaryDirectory(prefix='ft-perf-devicectl-') as temporary:
            path=Path(temporary)/'result.json'
            base_env={k:v for k,v in os.environ.items() if not k.startswith(('DEVICECTL_CHILD_','SIMCTL_CHILD_','FT_PERF_'))}
            command=['xcrun','devicectl','--timeout','30','--json-output',str(path),*arguments]
            try:
                process=subprocess.run(command,env=env if env is not None else base_env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=40)
            except subprocess.TimeoutExpired as error:raise DeviceError('Device command timed out; completion is unknown') from error
            if not path.exists():raise DeviceError('Device command failed; check device connection, trust, Developer Mode and signing')
            document=json.loads(path.read_text())
            if process.returncode:raise DeviceError(device_failure_message(document))
            if document.get('info',{}).get('outcome')!='success' or not isinstance(document.get('result'),dict):
                raise DeviceError('Unsupported or unsuccessful devicectl JSON result')
            return document['result']

    def transfer(self,direction,device,source,destination):
        return self.call('device','copy',direction,'--device',device,'--domain-type','appDataContainer',
                         '--domain-identifier',BUNDLE,'--source',str(source),'--destination',str(destination))


def _inventory_device(result,identifier):
    devices=result.get('devices')
    if not isinstance(devices,list):raise DeviceError('Unsupported device inventory schema')
    def matches_identifier(device):
        if not isinstance(device,dict):return False
        if device.get('identifier')==identifier:return True
        properties=device.get('properties')
        current=properties.get('hardware') if isinstance(properties,dict) else None
        return any(isinstance(hardware,dict) and hardware.get('udid')==identifier
                   for hardware in (device.get('hardwareProperties'),current))
    matches=[v for v in devices if matches_identifier(v)]
    if len(matches)!=1:raise DeviceError('The specified paired device was not found')
    device=dict(matches[0])
    properties=device.get('properties') or {}
    if not isinstance(properties,dict):raise DeviceError('Unsupported device properties schema')
    # Recent devicectl versions deprecate the legacy fields. Normalize the new
    # properties for existing consumers, including the USB/RVI identity check.
    for category,legacy in (('hardware','hardwareProperties'),('connection','connectionProperties')):
        old=device.get(legacy) or {};current=properties.get(category) or {}
        if not isinstance(old,dict) or not isinstance(current,dict):
            raise DeviceError('Unsupported device properties schema')
        device[legacy]={**old,**current}
    if 'state' in (properties.get('connection') or {}):
        device['connectionProperties']['tunnelState']=properties['connection']['state']
    if device.get('hardwareProperties',{}).get('platform')!='iOS':raise DeviceError('The selected device is not iOS')
    return device


def select_device(result,identifier):
    device=_inventory_device(result,identifier)
    if device.get('connectionProperties',{}).get('tunnelState')!='connected':
        raise DeviceError('The paired iOS device is unavailable; connect, unlock and trust it before running')
    return device


def require_device(core,identifier):
    """Resolve an existing paired iPhone and establish its connection if needed."""
    inventory=core.call('list','devices')
    device=_inventory_device(inventory,identifier)
    connection=device['connectionProperties']
    if connection.get('tunnelState')!='connected' and connection.get('pairingState')=='paired':
        # Inventory is a snapshot, not a connection attempt. The read-only
        # details command can connect to built-in services on a paired device.
        # CoreDevice.call bounds this single attempt; pairing alone never passes.
        try:device=core.call('device','info','details','--device',identifier)
        except DeviceError as error:
            raise DeviceError('The paired iOS device could not establish a CoreDevice connection; '
                              'unlock it and check its USB connection and Developer Mode') from error
    return select_device({'devices':[device]},identifier)


def check_app(app):
    try:
        info=plistlib.loads((app/'Info.plist').read_bytes())
    except (OSError,ValueError) as error:raise DeviceError('A built physical-device .app is required') from error
    if info.get('CFBundleIdentifier')!=BUNDLE or info.get('DTPlatformName')!='iphoneos':
        raise DeviceError('Expected the physical iOS performance app, not another bundle or simulator build')
    if not (app/'embedded.mobileprovision').is_file():raise DeviceError('The .app has no embedded provisioning profile; build/sign it for this device first')
    result=subprocess.run(['codesign','--verify','--deep','--strict',str(app)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
    if result.returncode:raise DeviceError('The physical-device .app signature could not be verified')


def save(path,document):
    data=json.dumps(document,indent=2)+'\n';temporary=path.with_suffix('.tmp');temporary.write_text(data);temporary.replace(path)


def reject_unknown_fields(value,template):
    if isinstance(template,dict):
        if not isinstance(value,dict) or set(value)-set(template):raise DeviceError('Profile contains unsupported fields; credentials belong in runtime environment only')
        for key,item in value.items():reject_unknown_fields(item,template[key])


def verify_history_backup(backup):
    if not backup.is_dir():raise DeviceError('Run history backup was not created; refusing to uninstall')
    for directory in backup.rglob('*'):
        if directory.is_dir() and RUN_ID.fullmatch(directory.name):
            summary=directory/'summary.json'
            if not summary.is_file() or json.loads(summary.read_text()).get('status') not in TERMINAL:
                raise DeviceError('Existing run is active or incomplete; finish/recover it before requesting a fresh install')
            run_path=directory/'run.json'
            try:
                require_disposable_storage(json.loads(run_path.read_text()) if run_path.exists() else {},json.loads(summary.read_text()))
            except RuntimeError as error:raise DeviceError(str(error)) from error


def check_status(value,launch_id):
    if not isinstance(value,dict) or value.get('launch_id')!=launch_id or not isinstance(value.get('run_id'),str) or not RUN_ID.fullmatch(value['run_id']):
        raise DeviceError('Launch status identity is invalid; refusing to select an unrelated run')
    if value.get('status') not in ('running',*TERMINAL):raise DeviceError('Unrecognized native run status')
    return value


def validate_resume(manifest):
    try:
        if str(uuid.UUID(manifest['launch_id']))!=manifest['launch_id']:raise ValueError()
    except (ValueError,KeyError,TypeError) as error:raise DeviceError('Invalid launch manifest identity') from error
    if manifest.get('bundle_id')!=BUNDLE or manifest.get('phase') not in ('launch_requested','launched','awaiting_resume','collecting','finished'):
        raise DeviceError('This manifest does not identify an attempted app launch')
    if not isinstance(manifest.get('device_id'),str):raise DeviceError('Missing original device identifier')


def raw_hashes(directory):
    """Fingerprint native exports; host reports/RVI sidecars have separate provenance."""
    result={}
    for path in sorted(directory.rglob('*')):
        if path.is_symlink():raise DeviceError('Run evidence must not contain symbolic links')
        if not path.is_file():continue
        relative=path.relative_to(directory).as_posix()
        if relative in ('report.html','report_summary.json') or relative.startswith('rvi-network/'):continue
        digest=hashlib.sha256()
        with path.open('rb') as source:
            for block in iter(lambda:source.read(1024*1024),b''):digest.update(block)
        result[relative]=digest.hexdigest()
    return result


def import_run(source,destination,run_id,launch_id):
    candidates=[p for p in (source,source/run_id) if (p/'run.json').is_file() and (p/'summary.json').is_file()]
    if len(candidates)!=1:raise DeviceError('Downloaded run layout is incomplete or ambiguous')
    candidate=candidates[0];run=json.loads((candidate/'run.json').read_text());summary=json.loads((candidate/'summary.json').read_text())
    mapping=candidate/'launch.json'
    if not mapping.is_file() or json.loads(mapping.read_text())!={'launch_id':launch_id,'run_id':run_id}:
        raise DeviceError('Downloaded run has no matching original launch mapping')
    if run.get('run_id')!=run_id or summary.get('run_id')!=run_id or summary.get('status') not in TERMINAL:
        raise DeviceError('Downloaded artifacts do not belong to the completed launch')
    new=raw_hashes(candidate)
    destination.parent.mkdir(parents=True,exist_ok=True)
    if destination.exists():
        old=raw_hashes(destination)
        if old!=new:raise DeviceError('Existing local run differs; refusing to overwrite evidence')
    else:shutil.copytree(candidate,destination)
    return run,summary


def collect(core,manifest,path,wait_seconds,poll_seconds=3,network=None):
    identifier=manifest['launch_id'];device=manifest['device_id'];deadline=time.monotonic()+wait_seconds
    last_status=None
    with tempfile.TemporaryDirectory(prefix='ft-perf-device-pull-') as temporary:
        temporary=Path(temporary)
        while time.monotonic()<deadline:
            status_file=temporary/'status.json';status_file.unlink(missing_ok=True)
            try:
                core.transfer('from',device,f'Documents/ft-perf-launch-{identifier}.json',status_file)
            except DeviceError:
                manifest['last_observation']='device_transfer_unavailable';save(path,manifest)
                time.sleep(min(poll_seconds,max(0,deadline-time.monotonic())));continue
            if not status_file.is_file():raise DeviceError('Device copy did not produce the requested status file')
            last_status=check_status(json.loads(status_file.read_text()),identifier)
            manifest['run_id']=last_status['run_id'];manifest['native_status']=last_status['status'];manifest['last_observation']='native_status_received';save(path,manifest)
            if last_status['status'] in TERMINAL:break
            time.sleep(min(poll_seconds,max(0,deadline-time.monotonic())))
        else:
            manifest['phase']='awaiting_resume';save(path,manifest)
            raise DeviceError('Observation timed out; the app was not restarted or terminated. Resume using this launch.json')
        manifest['phase']='collecting';save(path,manifest)
        directory=temporary/'download'
        directory.mkdir()
        core.transfer('from',device,'Library/Application Support/ft-perf/'+last_status['run_id'],directory)
        output=path.parent/'runs'
        if manifest.get('comparison_run_output'):
            output=Path(manifest['comparison_run_output']).resolve()
            if path.parent.parent.name!='launches' or output!=path.parent.parent.parent.resolve()/'runs':
                raise DeviceError('Comparison exports must remain in their original campaign runs directory')
        destination=output/last_status['run_id']
        run,summary=import_run(directory,destination,last_status['run_id'],identifier)
        manifest['run_dir']=str(destination)
        save(path,manifest)
        if summary['status']!=last_status['status']:
            raise DeviceError('Downloaded summary and launch status disagree; artifacts were retained')
        if network is not None:
            network.export(destination,run)
        elif manifest.get('network_capture_directory'):
            from rvi_network import export_capture
            export_capture(Path(manifest['network_capture_directory']),destination,run)
        report=destination/'report.html'
        if manifest.get('mode')=='comparison':
            if run.get('kind')!='comparison':raise DeviceError('Expected the original comparison run')
            from export_latest import validate_run, generate
            validate_run(destination)
            report,_=generate(destination,path.parent/'reports')
        else:
            result=subprocess.run([sys.executable,str(ROOT/'tools/perf/generate_report.py'),str(destination)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=60)
            if result.returncode:raise DeviceError('Artifacts saved, but report generation failed')
        if run.get('platform')!='ios' or run.get('device',{}).get('simulator') is not False or run.get('build_type')!='release':
            raise DeviceError('Artifacts saved, but they do not establish a physical Release run')
        manifest.update(phase='finished',native_status=summary['status'],run_dir=str(destination),report=str(report),acceptance_status='pending',
                        workload_status=summary.get('workload_status',summary['status']),upload_completion=summary.get('upload_completion'))
        save(path,manifest);return manifest


def start(core,args,manifest,path,profile,runtime_environment=None,network=None):
    device=args.device
    require_device(core,device);check_app(args.app)
    process_boundary = None
    if not args.fresh_install and not (args.compatibility or args.network_probe):
        result=core.call('device','info','apps','--device',device,'--bundle-id',BUNDLE)
        apps=result.get('apps')
        if not isinstance(apps,list) or any(a.get('bundleIdentifier')!=BUNDLE for a in apps):
            raise DeviceError('Unsupported filtered app inventory; refusing to replace process')
        if apps:
            history=path.parent/'history-before-launch'
            history.mkdir(parents=True,exist_ok=True)
            core.transfer('from',device,'Library/Application Support/ft-perf',history)
            from upload_boundary import prepare_history
            try:process_boundary = prepare_history(args, history)
            except RuntimeError as error:raise DeviceError(str(error)) from error
        else:
            from pending_uploads import apply_policy
            process_boundary=apply_policy(args,[],lambda _:None)
    if args.fresh_install:
        result=core.call('device','info','apps','--device',device,'--bundle-id',BUNDLE)
        apps=result.get('apps')
        if not isinstance(apps,list) or any(a.get('bundleIdentifier')!=BUNDLE for a in apps):raise DeviceError('Unsupported filtered app inventory; refusing to uninstall')
        if apps:
            backup=path.parent/'history-before-reinstall'
            backup.mkdir(parents=True,exist_ok=True)
            core.transfer('from',device,'Library/Application Support/ft-perf',backup)
            verify_history_backup(backup)
            manifest['phase']='history_backed_up';save(path,manifest)
            core.call('device','uninstall','app','--device',device,BUNDLE)
    core.call('device','install','app','--device',device,str(args.app))
    manifest['phase']='installed';save(path,manifest)
    filename='perf-profile-'+manifest['launch_id']+'.json';profile_path=path.parent/filename
    save(profile_path,profile);core.transfer('to',device,profile_path,'Documents/'+filename)
    manifest['phase']='profile_copied';save(path,manifest)
    mode=['--compatibility'] if args.compatibility else ['--network-probe'] if args.network_probe else []
    # Persist this phase before launching: an uncertain launch response must never
    # authorize another launch, install or cache reset on resume.
    manifest['phase']='launch_requested';save(path,manifest)
    runtime_environment = dict(os.environ if runtime_environment is None else runtime_environment)
    if process_boundary is not None:
        process_boundary['launch_id'] = manifest['launch_id']
        runtime_environment['FT_PERF_PROCESS_BOUNDARY'] = json.dumps(process_boundary)
        manifest['process_boundary'] = process_boundary
        save(path, manifest)
    launched=core.call('device','process','launch','--device',device,'--terminate-existing',BUNDLE,
              '--config-document',filename,'--scenario',args.scenario,'--baseline-rate',str(args.baseline_rate),'--autostart',*mode,
              env=launch_environment(os.environ if runtime_environment is None else runtime_environment,manifest['launch_id'],args.fresh_install))
    if network is not None:
        network.bind((launched.get('process') or {}).get('processIdentifier'))
        manifest['network_capture_pid']=network.pid
    manifest['phase']='launched';save(path,manifest)


def prepare_network(core,args,manifest,path):
    capture=os.environ.get('FT_PERF_IOS_NETWORK_CAPTURE','rvi')
    if capture not in ('rvi','off'):raise DeviceError('FT_PERF_IOS_NETWORK_CAPTURE must be rvi or off')
    if manifest['mode']!='performance' or capture=='off':return None
    from rvi_network import RviNetworkCollector,device_identity
    device=require_device(core,args.device)
    network=RviNetworkCollector(path.parent/'network-capture',device_identity(device),manifest['launch_id'],BUNDLE)
    manifest['network_capture_directory']=str(network.directory);save(path,manifest)
    network.start()
    return network


@contextmanager
def device_lock(identifier):
    # Share the existing physical matrix lock so competing launchers cannot
    # replace the same app process midway through a campaign.
    lock_root=ROOT/'perf-results/ios-device-matrix-locks'
    lock_root.mkdir(parents=True,exist_ok=True)
    key=hashlib.sha256(json.dumps(identifier,sort_keys=True).encode()).hexdigest()
    with (lock_root/(key+'.lock')).open('a') as stream:
        try:fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as error:raise DeviceError('Another test is using this iPhone') from error
        try:yield
        finally:fcntl.flock(stream,fcntl.LOCK_UN)


def execute(args, profile=None):
    if args.resume or args.preflight:
        return _execute(args,profile)
    with device_lock(args.device), network_authorization(args):
        return _execute(args,profile)


def run_case(args, profile, source_environment=None):
    """Shared scheduler transport; retain one checkpoint per physical launch."""
    if args.fresh_install or args.resume or args.preflight:
        raise DeviceError('Preserved comparison cannot reinstall or resume another launch')
    child=copy.copy(args)
    child.output=args.output.resolve().parent/'launches'
    return _execute(child,profile,source_environment=source_environment,comparison_output=args.output.resolve())


def _execute(args, profile=None, source_environment=None, comparison_output=None):
    """Launch or recover using arguments validated by the shared entry."""
    core=CoreDevice();path=None;manifest=None;network=None
    try:
        if args.resume:
            path=args.resume.resolve();manifest=json.loads(path.read_text());validate_resume(manifest)
            if args.device and args.device!=manifest['device_id']:raise DeviceError('Resume must use the original device')
            result=collect(core,manifest,path,args.wait_seconds or 120)
        else:
            if args.preflight:
                require_device(core,args.device)
                if args.app:check_app(args.app.resolve())
                print(json.dumps({'status':'ready','device_id':args.device,'app_checked':args.app is not None,'acceptance_status':'pending'}));return 0
            args.app=args.app.resolve()
            identifier=str(uuid.uuid4());directory=args.output.resolve()/identifier;directory.mkdir(parents=True,exist_ok=False);path=directory/'launch.json'
            manifest={'schema_version':1,'launch_id':identifier,'device_id':args.device,'bundle_id':BUNDLE,'phase':'prepared',
                      'scenario':args.scenario,'mode':'compatibility' if args.compatibility else 'network_probe' if args.network_probe else 'performance',
                      'fresh_install':args.fresh_install,'profile_sha256':hashlib.sha256(json.dumps(profile,sort_keys=True).encode()).hexdigest(),
                      'acceptance_status':'pending'};save(path,manifest)
            if comparison_output is not None:
                manifest['comparison_run_output']=str(comparison_output)
                manifest['matrix_case_id']=(source_environment or {}).get('FT_PERF_MATRIX_CASE_ID')
                save(path,manifest)
                if getattr(args,'resolution',None):
                    from profile_contract import write_resolution
                    write_resolution(directory/'invocation',args.resolution)
            network=prepare_network(core,args,manifest,path)
            start(core,args,manifest,path,profile,runtime_environment=source_environment,network=network)
            wait=args.wait_seconds or (75 if args.compatibility or args.network_probe else collection_budget(profile['workload'], policy=getattr(args, 'upload_drain', None)))
            result=collect(core,manifest,path,wait,network=network)
        print(json.dumps({'status':result['native_status'],'run_dir':result['run_dir'],'report':result['report'],
                          'launch_manifest':str(path),'acceptance_status':'pending',
                          'workload_status':result.get('workload_status'), 'upload_completion':result.get('upload_completion'),
                          'sdk_storage_retained':not getattr(args,'fresh_install',False)},indent=2))
        return 0 if result['native_status']=='completed' else 1
    except (RuntimeError,OSError,ValueError,KeyError,subprocess.SubprocessError,KeyboardInterrupt) as error:
        message=str(error) if isinstance(error,RuntimeError) else 'Device workflow interrupted or invalid input; inspect configuration and resume the saved launch if one was attempted'
        if manifest is not None:
            manifest['last_error']=message;save(path,manifest)
        if comparison_output is not None and isinstance(error,KeyboardInterrupt):
            raise
        result={'status':'needs_attention','reason':message,'launch_manifest':str(path) if path else None}
        if comparison_output is not None and manifest is not None and manifest.get('run_dir'):
            result['run_dir']=manifest['run_dir']
        print(json.dumps(result),
              file=sys.stdout if comparison_output is not None else sys.stderr)
        return 1
    finally:
        if network is not None:network.stop()
