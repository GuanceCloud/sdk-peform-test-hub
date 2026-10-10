#!/usr/bin/env python3
"""Preserved physical comparisons and historical isolated matrix collection.

Compare shares the retained-storage scheduler. Legacy matrix cases use fresh
installations only after the stronger storage-disposal gate has been satisfied.
Resume never repeats an attempted launch. Collected results still need G1 review.
"""
import argparse
from contextlib import contextmanager, nullcontext
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

import device_runner as device
from simulator_matrix import build_cases, suite_profiles
from generate_report import load_run
from validate_configs import validate

ROOT=device.ROOT
SUITES=('core','modules','sampling','storage','privacy')
CASE_FIELDS=('matrix_case_id','scenario','profile','profile_sha256','rate','repetition','baseline_case_id','launch_id')


def validate_comparison_fixture(profile, environment):
    """A physical comparison cannot use the Mac's simulator loopback fixture."""
    from urllib.parse import urlsplit
    import ipaddress
    url=urlsplit(environment.get('FT_PERF_HTTP_URL',''))
    host=(url.hostname or '').lower().rstrip('.')
    unavailable=host=='localhost'
    try:
        address=ipaddress.ip_address(host)
        unavailable=address.is_loopback or address.is_unspecified
        if isinstance(address,ipaddress.IPv6Address) and address.ipv4_mapped:
            unavailable=unavailable or address.ipv4_mapped.is_loopback or address.ipv4_mapped.is_unspecified
    except ValueError:
        pass
    kind=profile.get('scenario_workload',{}).get('kind')
    identity=('local-browsing-4k-16k-images-v4' if kind in ('browsing_v4','browsing_v5')
              else 'local-fixed-512-v1')
    if (url.scheme not in ('http','https') or not host or unavailable
            or environment.get('FT_PERF_HTTP_WORKLOAD_ID')!=identity):
        raise device.DeviceError('Physical compare requires an explicit device-reachable controlled HTTP fixture '
                                 'and FT_PERF_HTTP_WORKLOAD_ID='+identity)
    return {key:environment[key] for key in ('FT_PERF_HTTP_URL','FT_PERF_HTTP_WORKLOAD_ID')}


def execute_compare(args, profile):
    """The same preserved three-variant schedule, through the physical transport."""
    from preserved_compare import execute_compare as execute_shared
    fixture=validate_comparison_fixture(profile,os.environ)
    with device.device_lock(args.device), device.network_authorization(args) as authorization:
        device.require_device(device.CoreDevice(),args.device)
        device.check_app(args.app.resolve())
        fingerprint=app_digest(args.app.resolve())

        def run_case(child, case_profile, source_environment):
            if authorization is not None:
                authorization.check()
            if app_digest(child.app.resolve())!=fingerprint:
                raise device.DeviceError('Signed app changed during this comparison; storage retained')
            return device.run_case(child,case_profile,source_environment=source_environment)

        def validate_case(run, case_profile):
            if (run.get('platform')!='ios' or run.get('device',{}).get('simulator') is not False
                    or run.get('build_type')!='release' or run.get('cache_isolation')!='preserved'):
                raise device.DeviceError('Expected a physical Release run with retained SDK storage')

        return execute_shared(args,profile,run_case,fixture_context=lambda path:nullcontext(fixture),
                              validate_case=validate_case)


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


def read(path,limit=8*1024*1024):
    if path.stat().st_size>limit:raise device.DeviceError('Matrix input exceeds the size limit')
    value=json.loads(path.read_text())
    if not isinstance(value,dict):raise device.DeviceError('Expected a JSON object')
    return value


def validate_profile(profile):
    validate(profile)
    device.reject_unknown_fields(profile,read(ROOT/'ios/configs/native-default.json'))
    if profile.get('platform')!='ios':raise device.DeviceError('Expected an iOS configuration')
    if profile['workload']['duration_seconds']<60:
        raise device.DeviceError('Physical matrix measurements require at least 60 seconds')


def contract(matrix):
    return {key:matrix[key] for key in ('schema_version','platform','simulator','suite','cooldown_seconds')} | {
        'cases':[{key:case[key] for key in CASE_FIELDS} for case in matrix['cases']]}


def plan(profile,suite,output):
    validate_profile(profile)
    profiles=suite_profiles(profile,suite)
    for value in profiles.values():validate_profile(value)
    cases=build_cases(profile,profile['workload']['repetitions'],suite)
    for index,case in enumerate(cases):
        value=profiles[Path(case['profile']).stem]
        case.update(profile_sha256=digest(value),launch_id=str(uuid.uuid4()),
                    baseline_case_id=None if index%2==0 else cases[index-1]['matrix_case_id'])
    matrix={'schema_version':1,'platform':'ios','simulator':False,'suite':suite,
            'cooldown_seconds':profile['workload']['cooldown_seconds'],'cases':cases,
            'status':'planned','acceptance_status':'pending','performance_eligible':False}
    matrix['plan_sha256']=digest(contract(matrix))
    output.mkdir(parents=True,exist_ok=False);(output/'profiles').mkdir()
    for name,value in profiles.items():device.save(output/'profiles'/f'{name}.json',value)
    path=output/'matrix.json';device.save(path,matrix);return path


def load_plan(path):
    matrix=read(path)
    if (matrix.get('schema_version')!=1 or matrix.get('platform')!='ios'
            or matrix.get('simulator') is not False or matrix.get('suite') not in SUITES
            or not isinstance(matrix.get('cases'),list) or not matrix['cases']):
        raise device.DeviceError('Not a physical iOS matrix')
    if digest(contract(matrix))!=matrix.get('plan_sha256'):
        raise device.DeviceError('The matrix plan changed after creation')
    if type(matrix['cooldown_seconds']) is not int or not 0<=matrix['cooldown_seconds']<=120:
        raise device.DeviceError('Invalid cooldown')
    profiles={};seen=set();launches=set()
    for index,case in enumerate(matrix['cases']):
        identifier=case['matrix_case_id'];launch=case['launch_id']
        if not isinstance(identifier,str) or identifier in seen or launch in launches or str(uuid.UUID(launch))!=launch:
            raise device.DeviceError('Duplicate or invalid case/launch identity')
        seen.add(identifier);launches.add(launch)
        profile_path=(path.parent/case['profile']).resolve()
        if not profile_path.is_relative_to((path.parent/'profiles').resolve()):
            raise device.DeviceError('Profile must remain inside the matrix profiles directory')
        value=read(profile_path,64*1024);validate_profile(value)
        if digest(value)!=case['profile_sha256']:raise device.DeviceError('Planned profile hash mismatch')
        profiles[identifier]=value
        if index%2==0:
            if case['scenario']!='baseline' or case['baseline_case_id'] is not None:
                raise device.DeviceError('Every pair must begin with its own SDK-off baseline')
        else:
            base=matrix['cases'][index-1]
            if (case['scenario'] not in ('sdk_light','sdk_medium') or case['baseline_case_id']!=base['matrix_case_id']
                    or any(case[key]!=base[key] for key in ('profile','profile_sha256','rate','repetition'))
                    or case['rate']!=value['workload'][case['scenario'][4:]+'_rate_per_second']):
                raise device.DeviceError('SDK case does not match its adjacent baseline')
    if len(matrix['cases'])%2:raise device.DeviceError('Incomplete baseline/SDK pair')
    return matrix,profiles


@contextmanager
def lock(path):
    with path.open('a') as stream:
        try:fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as error:raise device.DeviceError('Another scheduler is using this matrix or device') from error
        try:yield
        finally:fcntl.flock(stream,fcntl.LOCK_UN)


def app_digest(app):
    # Pin the full signed app, including provisioning and bundled resources.
    return digest(device.raw_hashes(app))


def verify_result(case,profile,launch,path,baseline_id):
    device.validate_resume(launch)
    if (launch.get('phase')!='finished' or launch.get('native_status')!='completed'
            or launch.get('launch_id')!=case['launch_id']):
        raise device.DeviceError('The original launch did not finish successfully; matrix stopped')
    run_id=launch.get('run_id','')
    if not device.RUN_ID.fullmatch(run_id):raise device.DeviceError('Invalid collected run identity')
    directory=path.parent/'runs'/run_id
    if Path(launch.get('run_dir','')).resolve()!=directory.resolve():
        raise device.DeviceError('Run directory differs from the original launch')
    data=load_run(directory);run=data['run'];summary=data['summary']
    try:device.require_disposable_storage(run,summary)
    except RuntimeError as error:raise device.DeviceError(str(error)) from error
    isolation=run.get('isolation_evidence',{})
    if (isolation.get('version')!=1 or isolation.get('launch_id')!=case['launch_id']
            or isolation.get('sdk_initialized_before_run') is not False
            or isolation.get('sdk_database_bytes_before_init')!=0
            or isolation.get('replay_cache_present_before_init') is not False
            or isolation.get('performance_runs_in_process')!=1):
        raise device.DeviceError('Missing clean-start isolation evidence; rebuild the iOS app')
    if (run.get('platform')!='ios' or run.get('device',{}).get('simulator') is not False
            or run.get('build_type')!='release' or run.get('cache_isolation')!='fresh_install'
            or run.get('run_id')!=run_id or summary.get('status')!='completed'
            or run.get('matrix_case_id')!=case['matrix_case_id'] or run.get('scenario')!=case['scenario']
            or run.get('baseline_run_id')!=baseline_id or run.get('config',{}).get('rate_per_second')!=case['rate']
            or run.get('sdk_version')!=profile['sdk_reference_version']):
        raise device.DeviceError('Collected metadata does not match this physical Release case')
    expected=copy.deepcopy(profile);actual=copy.deepcopy(run.get('requested_config',{}))
    for value in (expected,actual):
        value.pop('connection',None);value.pop('configuration_only',None)
    # Native loader fills the backwards-compatible optional storage defaults.
    defaults=read(ROOT/'ios/configs/native-default.json')['sdk_config']
    for group,fields in expected['sdk_config'].items():expected['sdk_config'][group]={**defaults[group],**fields}
    if digest(expected)!=digest(actual):raise device.DeviceError('Native requested configuration differs from the plan')
    if read(directory/'launch.json')!={'launch_id':case['launch_id'],'run_id':run_id}:
        raise device.DeviceError('Native run mapping differs from the original launch')
    hashes=device.raw_hashes(directory)
    if case.get('raw_sha256') is not None and case['raw_sha256']!=hashes:
        raise device.DeviceError('Previously collected raw evidence changed')
    return directory,run_id,hashes


def report_run(directory,baseline=None):
    command=[sys.executable,str(ROOT/'tools/perf/generate_report.py'),str(directory)]
    if baseline is not None:command+=['--baseline',str(baseline)]
    result=subprocess.run(command,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=60)
    if result.returncode:raise device.DeviceError('Raw evidence retained; report generation failed')


def execute(core,path,matrix,profiles,app,identifier,wait_seconds=None,allow_new_launch=False):
    original=matrix.get('device_id')
    if original and original!=identifier:raise device.DeviceError('Resume must use the original device')
    if original is None:matrix['device_id']=identifier
    if app is not None:
        fingerprint=app_digest(app)
        if matrix.get('app_sha256') and matrix['app_sha256']!=fingerprint:
            raise device.DeviceError('Resume must use the original signed app build')
    else:fingerprint=None
    matrix.update(status='collecting',acceptance_status='pending',performance_eligible=False);device.save(path,matrix)
    completed={};run_ids=set()
    for index,case in enumerate(matrix['cases']):
        profile=profiles[case['matrix_case_id']]
        attempt=path.parent/'attempts'/case['launch_id']/'launch.json'
        baseline=completed.get(case['baseline_case_id'])
        baseline_id=baseline[1] if baseline else None
        try:
            if case['baseline_case_id'] is not None and baseline is None:
                raise device.DeviceError('Matching baseline has not been collected')
            if attempt.exists():
                launch=read(attempt)
                if (launch.get('launch_id')!=case['launch_id'] or launch.get('device_id')!=identifier
                        or launch.get('profile_sha256')!=case['profile_sha256'] or launch.get('scenario')!=case['scenario']
                        or launch.get('fresh_install') is not True or launch.get('mode')!='performance'):
                    raise device.DeviceError('Original launch checkpoint does not match the planned case')
                # Even a prepared checkpoint may have preceded an uncertain
                # installation/removal. Do not repeat any device mutation.
                device.validate_resume(launch)
                if launch['phase']!='finished':
                    device.collect(core,launch,attempt,wait_seconds or 120)
            else:
                if not allow_new_launch:
                    raise device.DeviceError('Whole-round SDK delivery confirmation is unavailable; '
                                             'collect attempted cases only and retain pending cases')
                if case.get('status')!='pending':raise device.DeviceError('Attempt checkpoint is missing; refusing to relaunch')
                if app is None:raise device.DeviceError('Provide --app to launch remaining pending cases with the original build')
                device.require_device(core,identifier);device.check_app(app)
                if app_digest(app)!=fingerprint:raise device.DeviceError('App changed while the matrix was running')
                matrix['app_sha256']=fingerprint;device.save(path,matrix)
                if index:
                    remaining=matrix['cooldown_seconds']-(time.time()-matrix['cases'][index-1]['collected_at'])
                    if remaining>matrix['cooldown_seconds']+1:raise device.DeviceError('System clock moved backwards; cannot establish cooldown')
                    if remaining>0:time.sleep(remaining)
                attempt.parent.mkdir(parents=True,exist_ok=False)
                launch={'schema_version':1,'launch_id':case['launch_id'],'device_id':identifier,'bundle_id':device.BUNDLE,
                        'phase':'prepared','scenario':case['scenario'],'mode':'performance','fresh_install':True,
                        'profile_sha256':case['profile_sha256'],'acceptance_status':'pending'}
                device.save(attempt,launch);case['status']='running';device.save(path,matrix)
                environment=dict(os.environ);environment['FT_PERF_MATRIX_CASE_ID']=case['matrix_case_id']
                environment.pop('FT_PERF_BASELINE_RUN_ID',None)
                if baseline_id:environment['FT_PERF_BASELINE_RUN_ID']=baseline_id
                args=argparse.Namespace(device=identifier,app=app,fresh_install=True,compatibility=False,network_probe=False,
                                        scenario=case['scenario'],baseline_rate=case['rate'])
                network=device.prepare_network(core,args,launch,attempt)
                try:
                    device.start(core,args,launch,attempt,profile,runtime_environment=environment,network=network)
                    device.collect(core,launch,attempt,wait_seconds or device.collection_budget(profile['workload']),network=network)
                finally:
                    if network is not None:network.stop()
            directory,run_id,hashes=verify_result(case,profile,launch,attempt,baseline_id)
            if run_id in run_ids:raise device.DeviceError('A run was reused for more than one matrix case')
            run_ids.add(run_id)
            case.update(status='completed',run_id=run_id,run_dir=str(directory.relative_to(path.parent)),
                        baseline_run_id=baseline_id,raw_sha256=hashes,
                        collected_at=case.get('collected_at',time.time()))
            case.pop('reason',None);device.save(path,matrix)
            report_run(directory,baseline[0] if baseline else None)
            completed[case['matrix_case_id']]=(directory,run_id)
            print(f'{index+1}/{len(matrix["cases"])} collected: {case["matrix_case_id"]}',flush=True)
        except (RuntimeError,OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError,KeyboardInterrupt):
            matrix['status']='needs_attention'
            # Preserve pending when preflight failed before creating a checkpoint.
            if attempt.exists() and case.get('status')!='completed':case['status']='needs_attention'
            case['reason']='Original case requires attention; inspect its launch checkpoint and retained evidence'
            device.save(path,matrix);raise
    matrix['status']='collected';device.save(path,matrix)
    result=subprocess.run([sys.executable,str(ROOT/'tools/perf/generate_matrix_report.py'),'--matrix',str(path),
                           '--output',str(path.parent/'aggregate')],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=60)
    if result.returncode:raise device.DeviceError('All raw cases collected; aggregate report generation failed')
    return matrix


def execute_request(args, profile=None):
    """Plan, execute or recover a matrix from the unified entry."""
    path=None
    try:
        confirmed_delivery = read(ROOT/'ios/configs/capabilities.json')['sdk']['whole_run_delivery_confirmation'] is True
        if not args.plan_only and not args.resume and not confirmed_delivery:
            raise device.DeviceError('Whole-round SDK delivery confirmation is unavailable; '
                                     'new iOS matrices cannot start')
        if args.resume:path=args.resume.resolve()
        else:
            directory=args.output.resolve()/(time.strftime('%Y%m%d-%H%M%S')+'-'+args.suite+'-'+uuid.uuid4().hex[:6])
            path=plan(profile,args.suite,directory)
        if args.plan_only:print(path);return 0
        with lock(path.with_suffix('.lock')):
            matrix,profiles=load_plan(path);identifier=args.device or matrix.get('device_id')
            if not identifier:raise device.DeviceError('Provide --device for this unstarted plan')
            # Same-device matrices cannot run concurrently, even from different folders.
            lock_path=ROOT/'perf-results/ios-device-matrix-locks'/f'{digest(identifier)}.lock'
            lock_path.parent.mkdir(parents=True,exist_ok=True)
            with lock(lock_path), device.network_authorization(args):
                execute(device.CoreDevice(),path,matrix,profiles,args.app.resolve() if args.app else None,
                        identifier,args.wait_seconds,allow_new_launch=confirmed_delivery)
        print(json.dumps({'matrix':str(path),'status':'collected','acceptance_status':'pending'}));return 0
    except (device.DeviceError,OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError,KeyboardInterrupt) as error:
        message=str(error) if isinstance(error,device.DeviceError) else 'Matrix interrupted or invalid; inspect retained checkpoints before continuing'
        print(json.dumps({'status':'needs_attention','matrix':str(path) if path else None,'reason':message}),file=sys.stderr);return 1
