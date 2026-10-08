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
import time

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


def asset_identity(config: dict) -> str:
    """Identify export inputs, excluding generated Creator assets and caches."""
    paths = [*PROJECT.joinpath('assets/scripts').glob('*.ts'),
             *PROJECT.joinpath('assets').glob('*.scene'),
             *PROJECT.joinpath('assets/resources').rglob('*.json'),
             PROJECT / 'package-lock.json', PROJECT / 'tsconfig.json']
    digest = hashlib.sha256(json.dumps(config, sort_keys=True).encode())
    for path in sorted(paths):
        digest.update(str(path.relative_to(PROJECT)).encode() + b'\0' + path.read_bytes() + b'\0')
    return digest.hexdigest()


@contextmanager
def project_lock():
    directory = PROJECT / 'build'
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
        timestamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
        self.output = REPOSITORY / 'perf-results/cocos' / f'build-{timestamp}-{args.platform}-{args.target}'
        self.output.mkdir(parents=True)
        self.manifest = {'schema_version': 1, 'status': 'running', 'platform': args.platform,
                         'framework': 'cocos', 'target_type': args.target,
                         'configuration': args.configuration, 'creator_version': '3.8.8',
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
                       str(native), '--build-root', str(build_root)], REPOSITORY)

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
                       str(build_root), str(extension)], PROJECT)

    def execute(self):
        args = self.args
        config = json.loads((PROJECT / f'build-{args.platform}.json').read_text())
        config['debug'] = args.configuration == 'Debug'
        config['buildPath'] = f'project://build/{args.platform}'
        config['outputName'] = args.platform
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
                   '--console=plain']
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
        self.run('ios-build', [xcodebuild, '-workspace', str(project / 'FTPerfCocos.xcworkspace'),
                 '-scheme', 'FTPerfCocos-mobile', '-configuration', args.configuration, '-sdk', sdk,
                 '-destination', destination, '-jobs', str(args.jobs), '-derivedDataPath', str(derived),
                 'CODE_SIGNING_ALLOWED=NO', 'IPHONEOS_DEPLOYMENT_TARGET=15.0',
                 'CLANG_CXX_LANGUAGE_STANDARD=c++17', 'build'], project)
        self.manifest['signing'] = 'disabled; physical-device installation requires local signing'
        return derived / f'Build/Products/{args.configuration}-{sdk}/FTPerfCocos-mobile.app'


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--platform', required=True, choices=('android', 'ios'))
    parser.add_argument('--target', required=True, choices=('device', 'simulator'))
    parser.add_argument('--configuration', choices=('Debug', 'Release'), default='Release')
    parser.add_argument('--creator', default=os.environ.get('COCOS_CREATOR', str(DEFAULT_CREATOR)))
    parser.add_argument('--node', help='Existing Node.js executable (defaults to PATH)')
    parser.add_argument('--cmake', help='Existing CMake executable for iOS (defaults to PATH)')
    parser.add_argument('--android-compile-sdk', type=int, default=35)
    parser.add_argument('--android-ndk', default='26.1.10909125')
    parser.add_argument('--android-build-tools', default='35.0.0')
    parser.add_argument('--jobs', type=int, choices=range(1, 5), default=2, help='Maximum iOS build jobs (default: 2)')
    parser.add_argument('--skip-export', action='store_true', help='Reuse a matching export previously recorded by this command')
    parser.add_argument('--offline', action='store_true', help='Use only cached Gradle dependencies (Android only)')
    args = parser.parse_args(argv)
    if args.android_compile_sdk < 34 or not re.fullmatch(r'\d+(?:\.\d+)+', args.android_ndk) or not re.fullmatch(r'\d+(?:\.\d+)+', args.android_build_tools):
        parser.error('Android SDK must be >=34 and NDK/build-tools must be numeric installed versions')
    if args.platform == 'ios' and args.offline:
        parser.error('--offline only applies to Android Gradle dependencies')
    return args


def main(argv=None):
    args = parse_args(argv)
    build = None
    try:
        with project_lock():
            build = Build(args)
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
