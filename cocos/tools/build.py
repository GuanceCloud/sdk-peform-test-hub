#!/usr/bin/env python3
"""Export the Cocos host and build it with the shared native collectors."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile

COCOS = Path(__file__).resolve().parents[1]
REPOSITORY = COCOS.parent
PROJECT = COCOS / 'creator3'
DEFAULT_CREATOR = Path('/Applications/Cocos/Creator/3.8.8/CocosCreator.app/Contents/MacOS/CocosCreator')


class BuildError(RuntimeError):
    pass


def atomic_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.replace(path)


def require_tool(value: str | Path | None, label: str) -> str:
    candidate = str(value or '')
    resolved = shutil.which(candidate) if candidate else None
    if not resolved and candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
        resolved = str(Path(candidate).resolve())
    if not resolved:
        raise BuildError(f'{label} is not installed or executable; provide its existing path')
    return resolved


def asset_identity(config: dict, project: Path = PROJECT) -> str:
    """Identify export inputs, excluding generated Creator assets and caches."""
    paths = [*project.joinpath('assets/scripts').rglob('*.ts'),
             *project.joinpath('assets/scripts').rglob('*.ts.meta'),
             *project.joinpath('assets').glob('*.scene'), *project.joinpath('assets').glob('*.fire'),
             *project.joinpath('assets').glob('*.scene.meta'), *project.joinpath('assets').glob('*.fire.meta'),
             *project.joinpath('assets/resources').rglob('*.json'),
             project / 'package-lock.json', project / 'tsconfig.json']
    paths += [path for path in (project / 'project.json', project / 'settings/project.json',
                               project / 'cocos-sdk.config.json') if path.is_file()]
    digest = hashlib.sha256(json.dumps(config, sort_keys=True).encode())
    for path in sorted(paths):
        contents = (json.dumps(json.loads(path.read_text()), sort_keys=True).encode()
                    if path.suffix == '.meta' else path.read_bytes())
        digest.update(str(path.relative_to(project)).encode() + b'\0' + contents + b'\0')
    return digest.hexdigest()


def verify_creator2_storage_metadata_export(export: Path) -> dict:
    """Reject a stale script bundle missing the current public storage contract."""
    scripts = sorted((export / 'assets/main').glob('index*.js'))
    required = ('cache_isolation', 'storage_initialization', 'first_run_in_host_storage')
    contents = {str(path.relative_to(export)): path.read_bytes() for path in scripts}
    missing = [token for token in required
               if not any(token.encode() in data for data in contents.values())]
    if missing:
        raise BuildError('Creator 2 exported a stale or unreadable storage-metadata script bundle: '
                         + ', '.join(missing) + '; refresh the editor script import before rebuilding')
    return {'schema_version': 1, 'policy': 'public_storage_metadata_contract_v1',
            'required_tokens': list(required),
            'scripts_sha256': {name: hashlib.sha256(data).hexdigest() for name, data in contents.items()}}


def verify_creator2_android_resources(export: Path, apk: Path) -> dict:
    """Check packaged resources against the exact export before calling it ready."""
    files = [export / name for name in ('main.js', 'project.json')]
    for name in ('assets', 'src', 'jsb-adapter'):
        files.extend(path for path in (export / name).rglob('*') if path.is_file())
    hashes = {}
    with zipfile.ZipFile(apk) as package:
        names = set(package.namelist())
        for path in files:
            relative = path.relative_to(export).as_posix()
            entry = 'assets/' + relative
            if not path.is_file() or entry not in names or package.read(entry) != path.read_bytes():
                raise BuildError(f'Android APK contains missing or stale Creator 2 resources: {relative}')
            hashes[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {'schema_version': 1, 'policy': 'exact_export_copy_before_installation', 'sha256': hashes}


def sync_creator2_ios_resources(export: Path, app: Path) -> dict:
    """Replace cached resource copies with one internally consistent export."""
    names = ('main.js', 'project.json', 'src', 'assets', 'jsb-adapter')
    for name in names:
        if not (export / name).exists():
            raise BuildError(f'Creator 2 export is missing the required iOS resource: {name}')
    settings = re.findall(r"require\(['\"](src/settings[^'\"]*\.js)['\"]\)",
                          (export / 'main.js').read_text())
    if not settings or any(not (export / path).is_file() for path in settings):
        raise BuildError('Creator 2 startup script references missing exported settings')
    digests = {}
    for name in names:
        source, destination = export / name, app / name
        if source.is_dir():
            if destination.exists():
                shutil.rmtree(destination)
            shutil.copytree(source, destination)
            files = sorted(path for path in source.rglob('*') if path.is_file())
        else:
            shutil.copyfile(source, destination)
            files = [source]
        digest = hashlib.sha256()
        for path in files:
            relative = path.relative_to(export)
            contents = path.read_bytes()
            if (app / relative).read_bytes() != contents:
                raise BuildError(f'Creator 2 iOS resource copy differs from export: {relative}')
            digest.update(str(relative).encode() + b'\0' + contents + b'\0')
        digests[name] = digest.hexdigest()
    return {'policy': 'exact_export_copy_before_signing', 'sha256': digests,
            'settings': sorted(set(settings))}


@contextmanager
def project_lock(project: Path = PROJECT):
    directory = project / 'build'
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / '.ft-perf-build.lock').open('a+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise BuildError('Another Cocos build owns this project; wait for that build to finish') from error
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


@contextmanager
def explicit_native_installation(extension: Path):
    """Prevent the npm hook from rewriting another platform during export.

    The official hook searches parent directories, potentially reaching both
    native projects. This entry point invokes the same installer explicitly for
    the selected build root after export. Only the generated extension is edited.
    """
    hooks = extension / 'dist/hooks.js'
    original = hooks.read_bytes()
    replacement = (b"'use strict';\n// Native integration is owned by cocos/tools/build.py.\n"
                   b'exports.onBeforeMake = async function () {};\n'
                   b'exports.onAfterMake = async function () {};\n'
                   b'exports.onAfterBuild = async function () {};\n')
    hooks.write_bytes(replacement)
    try:
        yield
    finally:
        hooks.write_bytes(original)


class Build:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.project = PROJECT if args.creator_version == '3.8.8' else COCOS / 'creator2'
        timestamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
        self.output = REPOSITORY / 'perf-results/cocos' / f'build-{timestamp}-{args.platform}-{args.target}'
        self.output.mkdir(parents=True)
        self.manifest = {'schema_version': 1, 'status': 'running', 'platform': args.platform,
                         'framework': 'cocos', 'target_type': args.target,
                         'configuration': args.configuration, 'creator_version': args.creator_version,
                         'started_at': datetime.now(timezone.utc).isoformat(), 'steps': [],
                         'device_operations': 'none', 'automatic_retries': 0,
                         'native_sdk_versions': json.loads((COCOS / 'native/sdk-versions.json').read_text())[args.platform]}
        self.save()

    def save(self):
        atomic_json(self.output / 'build-manifest.json', self.manifest)

    def run(self, name: str, command: list[str], cwd: Path, accepted=(0,), timeout=1800, env=None):
        log = self.output / f'{len(self.manifest["steps"]) + 1:02d}-{name}.log'
        step = {'name': name, 'command': list(map(str, command)), 'cwd': str(cwd),
                'log': log.name, 'status': 'running'}
        self.manifest['steps'].append(step)
        self.save()
        print(f'{name}: {log}', flush=True)
        started = time.monotonic()
        with log.open('wb') as output:
            try:
                process = subprocess.Popen(command, cwd=cwd, stdout=output, stderr=subprocess.STDOUT,
                                           start_new_session=True, env=env)
            except OSError as error:
                step.update(status='failed', error=str(error))
                self.save()
                raise
            step['pid'] = process.pid
            self.save()
            try:
                code = process.wait(timeout=timeout)
            except BaseException:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                step['status'] = 'interrupted'
                self.save()
                raise
        step.update(return_code=code, duration_seconds=round(time.monotonic() - started, 3),
                    status='completed' if code in accepted else 'failed')
        self.save()
        if code not in accepted:
            raise BuildError(f'{name} failed with exit code {code}; see {log}')

    def integrate(self, native: Path, build_root: Path, name='shared-native-integration'):
        self.run(name, [sys.executable, str(COCOS / 'tools/integrate_native.py'), self.args.platform,
                       str(native), '--build-root', str(build_root), '--creator-version', self.args.creator_version], REPOSITORY)

    def official_native_install(self, node: str, extension: Path, build_root: Path, name='sdk-native-install'):
        # Native version overrides intentionally differ from the npm ownership
        # hashes. Retain that generated tree before asking the official installer
        # for a clean copy; never rewrite its ownership manifest to bypass checks.
        previous = build_root / 'cocos-sdk-native'
        if previous.is_symlink():
            raise BuildError(f'Expected an owned generated SDK directory, found a symbolic link: {previous}')
        if previous.exists():
            retained = self.output / f'{name}-previous-native'
            previous.rename(retained)
            self.manifest.setdefault('retained_generated_inputs', []).append(str(retained))
            self.save()
        script = 'require(process.argv[1]).installNative(process.argv[2], process.argv[3]);'
        self.run(name, [node, '-e', script, str(extension / 'install-native.cjs'),
                       str(build_root), str(extension)], self.project)

    def execute(self):
        args = self.args
        config = json.loads((PROJECT / f'build-{args.platform}.json').read_text())
        config['debug'] = args.configuration == 'Debug'
        config['buildPath'] = f'project://build/{args.platform}'
        config['outputName'] = args.platform
        if args.platform == 'android':
            sdk = os.environ.get('ANDROID_HOME') or os.environ.get('ANDROID_SDK_ROOT')
            if sdk:
                android = config.setdefault('packages', {}).setdefault('android', {})
                android['sdkPath'] = str(Path(sdk).expanduser())
                android['ndkPath'] = str(Path(sdk).expanduser() / 'ndk' / args.android_ndk)
                if os.environ.get('JAVA_HOME'):
                    android['javaHome'] = os.environ['JAVA_HOME']
        config_path = self.output / 'creator-build.json'
        atomic_json(config_path, config)
        fingerprint = asset_identity(config)
        self.manifest['asset_input_sha256'] = fingerprint
        self.manifest['creator_export'] = 'reused' if args.skip_export else 'performed'
        self.save()
        node = require_tool(args.node or 'node', 'Node.js')
        sdk_cli = PROJECT / 'node_modules/@cloudcare/cocos-sdk/bin/cli.cjs'
        if not sdk_cli.is_file():
            raise BuildError('Install the locked npm dependencies before building; this command does not install tools or npm packages')
        native = PROJECT / 'native/engine' / args.platform
        build_root = PROJECT / 'build' / args.platform / args.platform
        export_marker = build_root / 'ft-perf-asset-export.json'
        extension = PROJECT / 'extensions/guance-cocos-sdk'

        if args.skip_export:
            if not export_marker.is_file() or json.loads(export_marker.read_text()).get('asset_input_sha256') != fingerprint:
                raise BuildError('--skip-export needs a previous export from this entry point matching the current assets and configuration')
            if not (extension / 'install-native.cjs').is_file():
                raise BuildError('The official SDK extension is missing; run a full build first')
        else:
            creator = require_tool(args.creator, 'Creator 3.8.8')
            export_environment = None
            if args.platform == 'ios':
                # Xcode's Python or a host shell may export the macOS SDKROOT.
                # Creator invokes CMake before our explicit native configure;
                # that first configure must already select an iOS SDK.
                sdk = 'iphonesimulator' if args.target == 'simulator' else 'iphoneos'
                sdk_path = subprocess.check_output([require_tool('xcrun', 'Xcode'),
                                                   '--sdk', sdk, '--show-sdk-path'], text=True).strip()
                export_environment = {**os.environ, 'SDKROOT': sdk_path}
            # This local CLI installs the already-locked extension, not packages.
            self.run('sdk-extension-install', [node, str(sdk_cli), 'install', '--project', str(PROJECT),
                     '--creator', '3', '--replay', '--ios-dependency-manager', 'cocoapods'], PROJECT)
            with explicit_native_installation(extension):
                self.run('creator-export', [creator, '--project', str(PROJECT), '--build',
                         f'stage=build;configPath={config_path}'], PROJECT, accepted=(36,), timeout=900,
                         env=export_environment)
            if asset_identity(config) != fingerprint:
                raise BuildError('Host assets changed during Creator export; export again from a stable source tree')
            if not native.is_dir() or not build_root.is_dir():
                raise BuildError('Creator reported success without the expected native export')
            atomic_json(export_marker, {'schema_version': 1, 'asset_input_sha256': fingerprint,
                                        'configuration': args.configuration, 'platform': args.platform})

        self.official_native_install(node, extension, build_root)
        self.integrate(native, build_root)
        if args.export_only:
            self.manifest.update(status='exported', native_build=json.loads((native / 'ft-perf-native-build.json').read_text()),
                                 finished_at=datetime.now(timezone.utc).isoformat())
            self.save()
            print(f'Exported and integrated: {build_root}', flush=True)
            return
        if args.platform == 'android':
            artifact = self.android_build(build_root)
        else:
            artifact = self.ios_build(native, build_root, node, extension)
        if asset_identity(config) != fingerprint:
            raise BuildError('Host assets changed while building; the exported artifact no longer matches the current source')
        native_manifest = native / 'ft-perf-native-build.json'
        self.manifest['native_build'] = json.loads(native_manifest.read_text())
        if artifact.is_file():
            self.manifest['artifact'] = {'path': str(artifact), 'size_bytes': artifact.stat().st_size,
                                         'sha256': hashlib.sha256(artifact.read_bytes()).hexdigest()}
        elif artifact.is_dir():
            metadata = plistlib.loads((artifact / 'Info.plist').read_bytes())
            executable = artifact / metadata['CFBundleExecutable']
            if not executable.is_file():
                raise BuildError(f'Built app does not contain its executable: {artifact}')
            self.manifest['artifact'] = {'path': str(artifact), 'executable_sha256': hashlib.sha256(executable.read_bytes()).hexdigest()}
        else:
            raise BuildError(f'Build completed without expected artifact: {artifact}')
        self.manifest.update(status='completed', finished_at=datetime.now(timezone.utc).isoformat())
        self.save()
        print(f'Built: {artifact}\nManifest: {self.output / "build-manifest.json"}', flush=True)

    def android_build(self, build_root: Path) -> Path:
        args = self.args
        project = build_root / 'proj'
        properties = (project / 'gradle.properties').read_text()
        sdk = os.environ.get('ANDROID_HOME') or os.environ.get('ANDROID_SDK_ROOT')
        local = project / 'local.properties'
        if local.is_file():
            match = re.search(r'^sdk\.dir=(.+)$', local.read_text(), re.M)
            if match:
                sdk = match[1].replace('\\:', ':').replace('\\ ', ' ').strip()
        if not sdk:
            raise BuildError('Configure the existing Android SDK in Creator or ANDROID_HOME')
        sdk_root = Path(sdk).expanduser()
        required = [sdk_root / f'platforms/android-{args.android_compile_sdk}/android.jar',
                    sdk_root / 'ndk' / args.android_ndk / 'source.properties',
                    sdk_root / 'build-tools' / args.android_build_tools / 'aapt2']
        cmake_version = re.search(r'version\s+"([^"]+)"', (PROJECT / 'native/engine/android/app/build.gradle').read_text())
        if cmake_version:
            required.append(sdk_root / 'cmake' / cmake_version[1] / 'bin/cmake')
        missing = [str(path) for path in required if not path.is_file()]
        if missing:
            raise BuildError('Required installed Android build tools are missing: ' + ', '.join(missing))
        architecture = re.search(r'^PROP_APP_ABI=(.+)$', properties, re.M)
        self.manifest['android_toolchain'] = {'compile_sdk': args.android_compile_sdk, 'ndk': args.android_ndk,
                                               'build_tools': args.android_build_tools,
                                               'abis': architecture[1].split(':') if architecture else []}
        command = [str(project / 'gradlew'), f':FTPerfCocos:assemble{args.configuration}',
                   f'-PPROP_COMPILE_SDK_VERSION={args.android_compile_sdk}',
                   f'-PPROP_NDK_VERSION={args.android_ndk}', f'-PPROP_BUILD_TOOLS_VERSION={args.android_build_tools}',
                   '--console=plain', '--no-daemon', '--max-workers', str(args.jobs)]
        if args.offline:
            command.append('--offline')
        self.run('android-build', command, project)
        variant = args.configuration.lower()
        return project / f'build/FTPerfCocos/outputs/apk/{variant}/FTPerfCocos-{variant}.apk'

    def ios_build(self, native: Path, build_root: Path, node: str, extension: Path) -> Path:
        args = self.args
        if args.offline:
            raise BuildError('--offline is supported for Android Gradle builds; CocoaPods has no equivalent guarantee')
        cmake = require_tool(args.cmake or 'cmake', 'CMake')
        pod = require_tool('pod', 'CocoaPods')
        xcodebuild = require_tool('xcodebuild', 'Xcode')
        sdk = 'iphonesimulator' if args.target == 'simulator' else 'iphoneos'
        destination = 'generic/platform=iOS Simulator' if args.target == 'simulator' else 'generic/platform=iOS'
        project = build_root / 'proj'
        derived = PROJECT / 'build/ios' / ('Arm64SimulatorData' if args.target == 'simulator' else 'DeviceData')
        self.run('ios-cmake', [cmake, '-S', str(native), '-B', str(project), '-G', 'Xcode',
                 f'-DRES_DIR={build_root}', f'-DCMAKE_OSX_SYSROOT={sdk}', '-DCMAKE_OSX_ARCHITECTURES=arm64'], PROJECT)
        # On the first export the Xcode project may not exist until CMake runs.
        # Install bridge Pods now, then reapply the authoritative native pins.
        self.official_native_install(node, extension, build_root, 'ios-sdk-project-install')
        self.integrate(native, build_root, 'ios-reapply-native-pins')
        pod_command = ([pod, 'update', 'GuanceSDK', 'FTCocosBridge', 'FTCocosReplayBridge', '--no-repo-update']
                       if (project / 'Podfile.lock').is_file() else [pod, 'install'])
        self.run('ios-pods', pod_command, project)
        if args.target == 'device':
            self.prepare_ios_webp(project)
        self.run('ios-build', [xcodebuild, '-workspace', str(project / 'FTPerfCocos.xcworkspace'),
                 '-scheme', 'FTPerfCocos-mobile', '-configuration', args.configuration, '-sdk', sdk,
                 '-destination', destination, '-jobs', str(args.jobs), '-derivedDataPath', str(derived),
                 'CODE_SIGNING_ALLOWED=NO', 'IPHONEOS_DEPLOYMENT_TARGET=15.0',
                 'CLANG_CXX_LANGUAGE_STANDARD=c++17', 'build'], project)
        self.manifest['signing'] = 'disabled; physical-device installation requires local signing'
        return derived / f'Build/Products/{args.configuration}-{sdk}/FTPerfCocos-mobile.app'


    def prepare_ios_webp(self, native):
        """Rearchive legacy ARM64 objects without modifying the installed engine."""
        from creator2_native import cocoapods_ruby
        creator = Path(require_tool(self.args.creator, f'Creator {self.args.creator_version}'))
        legacy = self.args.creator_version == '2.4.9'
        source = creator.parents[1] / ('Resources/cocos2d-x/external/ios/libs/libwebp.a' if legacy else
                                      'Resources/resources/3d/engine/native/external/ios/libs/libwebp.a')
        project_name = 'FTPerfCocos249' if legacy else 'FTPerfCocos'
        compatibility = self.output / 'ios-compat'
        objects = compatibility / 'webp-objects'
        objects.mkdir(parents=True)
        thin = compatibility / 'libwebp-original-arm64.a'
        archive = compatibility / 'libwebp.a'
        xcrun = require_tool('xcrun', 'Xcode tools')
        self.run('ios-webp-thin', [xcrun, 'lipo', '-thin', 'arm64', str(source), '-output', str(thin)], native)
        members = subprocess.check_output([xcrun, 'ar', '-t', str(thin)], text=True).splitlines()
        members = [name for name in members if not name.startswith('__.SYMDEF')]
        if not members or len(set(members)) != len(members) or any(
                Path(name).name != name or not name.endswith('.o') for name in members):
            raise BuildError('Unexpected ARM64 WebP archive members')
        self.run('ios-webp-extract', [xcrun, 'ar', '-x', str(thin)], objects)
        extracted = [path.name for path in objects.iterdir() if not path.name.startswith('__.SYMDEF')]
        if sorted(extracted) != sorted(members):
            raise BuildError('WebP extraction did not preserve every object')
        self.run('ios-webp-repack', [xcrun, 'libtool', '-static', '-o', str(archive),
                 *[str(objects / name) for name in members]], native)
        repacked = subprocess.check_output([xcrun, 'ar', '-t', str(archive)], text=True).splitlines()
        if sorted(name for name in repacked if not name.startswith('__.SYMDEF')) != sorted(members):
            raise BuildError('WebP repacking did not preserve every object')
        ruby, environment = cocoapods_ruby()
        script = '''require 'xcodeproj'
project = Xcodeproj::Project.open(ARGV.fetch(0))
target = project.targets.find { |t| t.respond_to?(:product_type) && t.product_type == 'com.apple.product-type.application' && t.name.end_with?('-mobile') }
raise 'Cocos iOS app target missing' unless target
target.build_configurations.each do |config|
  paths = Array(config.build_settings['LIBRARY_SEARCH_PATHS'] || ['$(inherited)'])
  paths.reject! { |path| path.end_with?('/ios-compat') }
  config.build_settings['LIBRARY_SEARCH_PATHS'] = [ARGV.fetch(1), *paths]
  flags = config.build_settings['OTHER_LDFLAGS']
  if flags.is_a?(Array)
    config.build_settings['OTHER_LDFLAGS'] = flags.map { |flag| flag.end_with?('/libwebp.a') ? File.join(ARGV.fetch(1), 'libwebp.a') : flag }
  end
end
project.save
'''
        self.run('ios-webp-search-path', [ruby, '-e', script,
                 str(native / (project_name + '.xcodeproj')), str(compatibility)], native, env=environment)
        self.manifest['ios_webp_compatibility'] = {
            'architecture': 'arm64', 'object_count': len(members), 'source': str(source),
            'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
            'archive': str(archive), 'archive_sha256': hashlib.sha256(archive.read_bytes()).hexdigest()}
        self.save()


class Creator2Build(Build):
    def execute(self):
        from prepare_creator2 import prepare
        args, project = self.args, self.project
        creator = require_tool(args.creator, 'Creator 2.4.9')
        python2 = require_tool(args.python2 or os.environ.get('COCOS_PYTHON2') or 'python2.7', 'Creator 2 Python 2.7')
        version = subprocess.check_output([python2, '-c', 'import sys; print("%s.%s" % sys.version_info[:2])'], text=True).strip()
        if version != '2.7':
            raise BuildError('Creator 2 native tooling requires an existing Python 2.7 interpreter')
        legacy_python = Path(python2).parent / 'python'
        if not legacy_python.is_file() or subprocess.check_output(
                [str(legacy_python), '-c', 'import sys; print("%s.%s" % sys.version_info[:2])'], text=True).strip() != '2.7':
            raise BuildError('Creator 2 invokes python; provide Python 2.7 with a python executable beside it')
        prepare(project, creator)
        node = require_tool(args.node or 'node', 'Node.js')
        sdk_cli = project / 'node_modules/@cloudcare/cocos-sdk/bin/cli.cjs'
        if not sdk_cli.is_file():
            raise BuildError('Run npm ci in cocos/creator2 before building')
        config = json.loads((project / f'build-{args.platform}.json').read_text())
        config.update(debug=args.configuration == 'Debug', buildPath=str(project / 'build'), buildName='jsb-link')
        if args.assets_only:
            config['buildScriptsOnly'] = True
        config_path = self.output / 'creator-build.json'
        atomic_json(config_path, config)
        fingerprint = asset_identity(config, project)
        self.manifest.update(asset_input_sha256=fingerprint, creator_export='reused' if args.skip_export else 'performed')
        self.save()
        build_root = project / 'build/jsb-link'
        runtime = build_root / 'frameworks/runtime-src'
        native = runtime / ('proj.android-studio' if args.platform == 'android' else 'proj.ios_mac')
        extension = project / 'packages/guance-cocos-sdk'
        marker = build_root / 'ft-perf-asset-export.json'
        if args.skip_export:
            if not marker.is_file() or json.loads(marker.read_text()).get('asset_input_sha256') != fingerprint:
                raise BuildError('--skip-export requires an export matching the current Creator 2 inputs/configuration')
        else:
            self.run('sdk-extension-install', [node, str(sdk_cli), 'install', '--project', str(project),
                     '--creator', '2', '--replay', '--ios-dependency-manager', 'cocoapods'], project)
            hook = extension / 'main.js'
            original = hook.read_bytes()
            try:
                # Use the official installer explicitly after export, scoped to this build.
                # Creator 2 reads native paths from its in-memory legacy preferences,
                # even for export. Apply explicit environment paths without saving
                # or modifying the user's editor settings on disk.
                hook.write_text("""'use strict';
module.exports = { load() {
  const profile = Editor.App._profile;
  if (process.env.ANDROID_HOME) profile.set('android-sdk-root', process.env.ANDROID_HOME);
  if (process.env.ANDROID_NDK_HOME) profile.set('ndk-root', process.env.ANDROID_NDK_HOME);
}, unload() {} };
""")
                environment = dict(os.environ)
                environment['PATH'] = str(Path(python2).parent) + os.pathsep + environment.get('PATH', '')
                sdk = environment.get('ANDROID_HOME') or environment.get('ANDROID_SDK_ROOT')
                if sdk:
                    environment.update(ANDROID_HOME=sdk, ANDROID_NDK_HOME=str(Path(sdk) / 'ndk' / args.android_ndk))
                self.run('creator-export', [creator, '--path', str(project), '--build',
                         f'platform={args.platform};configPath={config_path}'], project,
                         accepted=(0,), timeout=900, env=environment)
            finally:
                hook.write_bytes(original)
            if (not args.assets_only and not native.is_dir()) or asset_identity(config, project) != fingerprint:
                raise BuildError('Creator 2 did not export a stable native project')
        self.manifest['script_export_validation'] = verify_creator2_storage_metadata_export(build_root)
        self.save()
        if not args.skip_export:
            atomic_json(marker, {'schema_version': 1, 'creator_version': '2.4.9', 'asset_input_sha256': fingerprint})
        if args.assets_only:
            if not (build_root / 'assets').is_dir() or not (build_root / 'src').is_dir():
                raise BuildError('Creator 2 reported success without the native JS/assets bundle')
            self.manifest.update(status='assets_exported', limitations=['Native project integration and compilation were not performed'],
                                 finished_at=datetime.now(timezone.utc).isoformat())
            self.save()
            print(f'Exported native JS/assets: {build_root}', flush=True)
            return
        self.official_native_install(node, extension, build_root)
        self.integrate(native, build_root)
        self.manifest['native_build'] = json.loads((native / 'ft-perf-native-build.json').read_text())
        if args.export_only:
            self.manifest.update(status='exported', finished_at=datetime.now(timezone.utc).isoformat())
            self.save()
            print(f'Exported and integrated: {build_root}', flush=True)
            return
        if args.platform == 'android':
            compiled_native = self.android_stage(build_root, native)
            artifact = self.android_build2(compiled_native)
        else:
            artifact = self.ios_build2(native)
        if asset_identity(config, project) != fingerprint:
            raise BuildError('Creator 2 inputs changed during the build')
        if not artifact.exists():
            raise BuildError(f'Expected build artifact missing: {artifact}')
        self.manifest['artifact'] = {'path': str(artifact)}
        if artifact.is_file():
            self.manifest['artifact'].update(size_bytes=artifact.stat().st_size,
                sha256=hashlib.sha256(artifact.read_bytes()).hexdigest())
        else:
            metadata = plistlib.loads((artifact / 'Info.plist').read_bytes())
            executable = artifact / metadata['CFBundleExecutable']
            if not executable.is_file():
                raise BuildError(f'Built app does not contain its executable: {artifact}')
            self.manifest['artifact']['executable_sha256'] = hashlib.sha256(executable.read_bytes()).hexdigest()
        self.manifest.update(status='completed', finished_at=datetime.now(timezone.utc).isoformat())
        self.save()
        print(f'Built: {artifact}\nManifest: {self.output / "build-manifest.json"}', flush=True)

    def android_stage(self, build_root, native):
        """Keep GNU make inputs outside workspace paths containing whitespace."""
        if not any(character.isspace() for character in str(build_root)):
            return native
        identity = hashlib.sha256(str(self.project.resolve()).encode()).hexdigest()[:16]
        stage = Path(tempfile.gettempdir()) / f'ft-perf-cocos249-native-{identity}'
        # macOS TMPDIR may itself contain spaces; /private/tmp is the fallback.
        if any(character.isspace() for character in str(stage)):
            stage = Path('/private/tmp') / stage.name
        owner = stage / 'ft-perf-stage-owner.json'
        expected = {'schema_version': 1, 'source_project': str(self.project.resolve())}
        if stage.exists() and (not owner.is_file() or json.loads(owner.read_text()) != expected):
            raise BuildError(f'Native staging directory has no matching ownership marker: {stage}')
        stage.mkdir(parents=True, exist_ok=True)
        atomic_json(owner, expected)
        # This directory contains generated inputs and reusable compiler output.
        # Clear only old JS/assets bundles; never copy compiler caches or reports.
        for name in ('assets', 'src', 'remote', 'jsb-adapter'):
            previous = stage / name
            if previous.is_dir():
                shutil.rmtree(previous)
        shutil.copytree(build_root, stage, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('build', '.gradle', '.cxx', 'perf-results', 'proj.ios_mac'))
        self.manifest['native_work_directory'] = str(stage)
        self.save()
        return stage / native.relative_to(build_root)

    def android_build2(self, native):
        args = self.args
        sdk = os.environ.get('ANDROID_HOME') or os.environ.get('ANDROID_SDK_ROOT')
        if not sdk:
            local = native / 'local.properties'
            match = re.search(r'^sdk\.dir=(.+)$', local.read_text(), re.M) if local.exists() else None
            sdk = match[1] if match else None
        if not sdk:
            raise BuildError('Set ANDROID_HOME to the installed Android SDK')
        sdk = Path(sdk).expanduser()
        required = [sdk / f'platforms/android-{args.android_compile_sdk}/android.jar',
                    sdk / 'ndk' / args.android_ndk / 'ndk-build',
                    sdk / 'build-tools' / args.android_build_tools / 'aapt2']
        if any(not path.exists() for path in required):
            raise BuildError('Missing installed Creator 2 Android tools: ' + ', '.join(str(p) for p in required if not p.exists()))
        host = 'darwin' if sys.platform == 'darwin' else 'linux' if sys.platform.startswith('linux') else 'windows'
        prebuilt = sdk / 'ndk' / args.android_ndk / 'toolchains/llvm/prebuilt'
        compilers = list(prebuilt.glob(f'{host}-*/bin/clang' + ('.exe' if host == 'windows' else '')))
        if len(compilers) != 1:
            raise BuildError(f'Expected one installed NDK host compiler under {prebuilt}')
        compiler = compilers[0]
        try:
            probe = subprocess.run([str(compiler), '--version'], stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, timeout=15)
        except OSError as error:
            raise BuildError(f'Installed NDK host compiler cannot execute: {compiler}: {error}') from error
        if probe.returncode:
            raise BuildError(f'Installed NDK host compiler failed: {compiler}: {probe.stdout[:1000]}')
        self.manifest['android_toolchain'] = {'ndk': args.android_ndk, 'compile_sdk': args.android_compile_sdk,
            'build_tools': args.android_build_tools, 'host_compiler': str(compiler), 'jobs': args.jobs}
        aapt2 = require_tool(args.android_aapt2 or sdk / 'build-tools' / args.android_build_tools / 'aapt2', 'Android AAPT2')
        self.manifest['android_toolchain']['aapt2'] = aapt2
        self.save()
        # The 2.x adapter retains ndk-build and upgrades Gradle/AGP for ft-plugin.
        # Bound native jobs as well as Gradle workers, replacing template all-core jobs.
        for gradle in native.rglob('build.gradle'):
            contents = gradle.read_text()
            contents = contents.replace("'-j' + Runtime.runtime.availableProcessors()", f"'-j{args.jobs}'")
            contents = contents.replace('Runtime.runtime.availableProcessors()', str(args.jobs))
            gradle.write_text(contents)
        (native / 'local.properties').write_text(f'sdk.dir={sdk}\nndk.dir={sdk / "ndk" / args.android_ndk}\n')
        gradle = require_tool(args.gradle, 'Selected installed Gradle') if args.gradle else str(native / 'gradlew')
        command = [gradle, f':FTPerfCocos249:assemble{args.configuration}',
                   f'-PPROP_COMPILE_SDK_VERSION={args.android_compile_sdk}',
                   f'-PPROP_BUILD_TOOLS_VERSION={args.android_build_tools}',
                   f'-Pandroid.aapt2FromMavenOverride={aapt2}',
                   '--console=plain', '--no-daemon', '--max-workers', str(args.jobs)]
        if args.offline:
            command.append('--offline')
        self.run('android-build', command, native)
        variant = args.configuration.lower()
        built = native / f'app/build/outputs/apk/{variant}/FTPerfCocos249-{variant}.apk'
        if not built.is_file():
            raise BuildError(f'Android build completed without the expected APK: {built}')
        self.manifest['android_resource_export'] = verify_creator2_android_resources(native.parents[2], built)
        self.save()
        artifact = self.output / built.name
        shutil.copy2(built, artifact)
        return artifact

    def ios_build2(self, native):
        args = self.args
        pod = require_tool('pod', 'CocoaPods')
        self.run('ios-pods', [pod, 'install'], native)
        if args.target == 'device':
            self.prepare_ios_webp(native)
        sdk = 'iphonesimulator' if args.target == 'simulator' else 'iphoneos'
        destination = 'generic/platform=iOS Simulator' if args.target == 'simulator' else 'generic/platform=iOS'
        derived = self.project / 'build' / f'{args.target}-derived'
        self.run('ios-build', [require_tool('xcodebuild', 'Xcode'), '-workspace', str(native / 'FTPerfCocos249.xcworkspace'),
                 '-scheme', 'FTPerfCocos249-mobile', '-configuration', args.configuration, '-sdk', sdk,
                 '-destination', destination, '-jobs', str(args.jobs), '-derivedDataPath', str(derived),
                 'CODE_SIGNING_ALLOWED=NO', 'IPHONEOS_DEPLOYMENT_TARGET=15.0', 'build'], native)
        self.manifest['signing'] = 'disabled; physical-device installation requires local signing'
        app = derived / f'Build/Products/{args.configuration}-{sdk}/FTPerfCocos249-mobile.app'
        self.manifest['ios_resource_export'] = sync_creator2_ios_resources(native.parents[2], app)
        self.save()
        return app



def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--platform', required=True, choices=('android', 'ios'))
    parser.add_argument('--target', required=True, choices=('device', 'simulator'))
    parser.add_argument('--configuration', choices=('Debug', 'Release'), default='Release')
    parser.add_argument('--creator-version', choices=('3.8.8', '2.4.9'), default='3.8.8')
    parser.add_argument('--creator', help='Existing executable for the selected Creator version')
    parser.add_argument('--python2', help='Existing Python 2.7 executable required by Creator 2 native export; also COCOS_PYTHON2')
    parser.add_argument('--node', help='Existing Node.js executable (defaults to PATH)')
    parser.add_argument('--gradle', help='Existing Gradle executable for Creator 2 Android builds; default uses the generated wrapper')
    parser.add_argument('--cmake', help='Existing CMake executable for iOS (defaults to PATH)')
    parser.add_argument('--android-compile-sdk', type=int, default=35)
    parser.add_argument('--android-ndk', help='Installed NDK (Creator 2 default: 22.1.7171670; Creator 3: 26.1.10909125)')
    parser.add_argument('--android-build-tools', default='35.0.0')
    parser.add_argument('--android-aapt2', help='Existing host-compatible AAPT2 executable for Creator 2 Android builds')
    parser.add_argument('--jobs', type=int, choices=range(1, 5), default=2, help='Maximum native build jobs and Gradle workers (default: 2)')
    parser.add_argument('--skip-export', action='store_true', help='Reuse a matching export previously recorded by this command')
    parser.add_argument('--export-only', action='store_true', help='Export and integrate native collectors without compiling the app')
    parser.add_argument('--assets-only', action='store_true', help='Creator 2 only: compile/export native JS and scenes without native project generation')
    parser.add_argument('--offline', action='store_true', help='Use only cached Gradle dependencies (Android only)')
    args = parser.parse_args(argv)
    if not args.creator:
        variable = 'COCOS_CREATOR2' if args.creator_version == '2.4.9' else 'COCOS_CREATOR'
        args.creator = os.environ.get(variable, str(DEFAULT_CREATOR).replace('3.8.8', args.creator_version))
    if not args.android_ndk:
        args.android_ndk = '22.1.7171670' if args.creator_version == '2.4.9' else '26.1.10909125'
    if args.android_compile_sdk < 34 or not re.fullmatch(r'\d+(?:\.\d+)+', args.android_ndk) or not re.fullmatch(r'\d+(?:\.\d+)+', args.android_build_tools):
        parser.error('Android SDK must be >=34 and NDK/build-tools must be numeric installed versions')
    if args.platform == 'ios' and args.offline:
        parser.error('--offline only applies to Android Gradle dependencies')
    if args.assets_only and (args.creator_version != '2.4.9' or args.skip_export or args.export_only):
        parser.error('--assets-only requires Creator 2.4.9 and cannot combine with --skip-export or --export-only')
    if (args.gradle or args.android_aapt2) and (args.creator_version != '2.4.9' or args.platform != 'android'):
        parser.error('--gradle and --android-aapt2 only apply to Creator 2 Android builds')
    return args


def main(argv=None):
    args = parse_args(argv)
    build = None
    try:
        project = PROJECT if args.creator_version == '3.8.8' else COCOS / 'creator2'
        with project_lock(project):
            build = Creator2Build(args) if args.creator_version == '2.4.9' else Build(args)
            build.execute()
        return 0
    except (BuildError, OSError, ValueError, subprocess.TimeoutExpired, KeyboardInterrupt) as error:
        if build is not None:
            build.manifest.update(status='failed', error=str(error) or 'Build interrupted',
                                  finished_at=datetime.now(timezone.utc).isoformat())
            build.save()
        print(f'Build stopped: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
