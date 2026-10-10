#!/usr/bin/env python3
"""Install the shared metrics/file bridge into a generated Creator native project."""
import argparse
from pathlib import Path
import plistlib
import xml.etree.ElementTree as ET
import json
import re
import hashlib
import shutil

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = ROOT.parent
ANDROID_SHARED = REPOSITORY / 'android/ft-perf-test-app/perf-test-app/src/main/java/com/ft/perftest'
IOS_SHARED = REPOSITORY / 'ios/FTPerfTestApp/Sources'
ANDROID_FILES = ['NativeSdkMonitor.java', 'NativeResourceProbe.java', 'NativeUploadDrain.java']
IOS_FILES = [name + suffix for name in ('PerfSDKDiagnostics', 'PerfSDKUploadMonitor', 'PerfSystemMetrics')
             for suffix in ('.h', '.m')]


def native_versions():
    versions = json.loads((ROOT / 'native/sdk-versions.json').read_text())
    for version in [*versions['android'].values(), *versions['ios'].values()]:
        if not re.fullmatch(r'[0-9][0-9A-Za-z.\-]+', version):
            raise ValueError('Invalid native SDK version')
    return versions


def override_ios_dependencies(bridge_root, versions):
    """Patch generated local bridge manifests, leaving installed npm packages intact."""
    version = versions['ios']['GuanceSDK']
    for relative in ('ios', 'replay/ios'):
        directory = bridge_root / relative
        if not directory.is_dir():
            raise ValueError(f'Run the official SDK native installer first: {directory}')
        specs = list(directory.glob('*.podspec'))
        if len(specs) != 1:
            raise ValueError(f'Expected one bridge podspec: {directory}')
        spec = specs[0]
        text, count = re.subn(r"(s\.dependency 'GuanceSDK/[^']+', ')[^']+(')",
                              lambda match: match[1] + version + match[2], spec.read_text())
        if not count:
            raise ValueError(f'No pinned native dependency found: {spec}')
        if relative == 'ios' and "'GuanceSDK/Diagnostics'" not in text:
            text = text.replace('\nend', f"\n  s.dependency 'GuanceSDK/Diagnostics', '{version}'\nend")
        spec.write_text(text)
        swift = directory / 'Package.swift'
        if swift.exists():
            text = re.sub(r'\.exact\("[^"]+"\)', f'.exact("{version}")', swift.read_text())
            # This test host links Diagnostics through CocoaPods. SPM pins are
            # kept consistent but are not a supported test-host build path.
            swift.write_text(text)


def override_ios_podfile(path, versions):
    text = path.read_text()
    text = re.sub(r'platform :ios, [^\n]+', "platform :ios, '15.0'", text)
    marker = '  # FT_PERF_NATIVE_SDK_SOURCE'
    text = re.sub(r'  # FT_PERF_NATIVE_SDK_SOURCE\n(?:  pod [^\n]+\n){3}', '', text)
    pins = marker + '\n' + ''.join(f"  pod 'GuanceSDK/{module}', :git => 'https://github.com/GuanceCloud/datakit-ios.git', :tag => '{versions['ios']['GuanceSDK']}'\n"
                                    for module in ('Agent', 'FTSessionReplay', 'Diagnostics'))
    if '  # COCOS_SDK_BEGIN' not in text:
        raise ValueError('Expected official bridge Podfile marker')
    path.write_text(text.replace('  # COCOS_SDK_BEGIN', pins + '  # COCOS_SDK_BEGIN'))


def configure_android_plugin(project, app, versions):
    """Load the build plugin in the actual Gradle root, including split 3.x exports."""
    root_gradle = project / 'build.gradle'
    text = root_gradle.read_text()
    agp = re.search(r'com\.android\.tools\.build:gradle:(\d+)\.(\d+)\.(\d+)', text)
    if not agp or tuple(map(int, agp.groups())) < (7, 4, 2):
        raise ValueError('Cocos ft-plugin integration requires Android Gradle Plugin >= 7.4.2')
    repository = 'https://mvnrepo.guance.com/repository/maven-releases'
    buildscript = re.search(r'buildscript\s*\{.*?dependencies\s*\{', text, re.S)
    if not buildscript:
        raise ValueError('Expected Creator buildscript repositories and dependencies')
    if repository not in buildscript[0]:
        text, count = re.subn(r'(buildscript\s*\{\s*repositories\s*\{)',
                             lambda match: match[0] + f"\n        maven {{ url '{repository}' }}",
                             text, count=1)
        if not count:
            raise ValueError('Expected Creator buildscript repositories')
    notation = 'com.cloudcare.ft.mobile.sdk.tracker.plugin:ft-plugin:' + versions['android']['ft-plugin']
    text, count = re.subn(r'com\.cloudcare\.ft\.mobile\.sdk\.tracker\.plugin:ft-plugin:[^\s\'"\n]+',
                         notation, text)
    if not count:
        text = re.sub(r'(buildscript\s*\{.*?dependencies\s*\{)',
                      lambda match: match[0] + f"\n        classpath '{notation}'", text, count=1, flags=re.S)
    root_gradle.write_text(text)
    gradle = app / 'build.gradle'
    text = gradle.read_text()
    text = re.sub(r'\n// FT_PERF_ANDROID_PLUGIN_BEGIN\n.*?// FT_PERF_ANDROID_PLUGIN_END\n?',
                  '', text, flags=re.S)
    apply = '' if re.search(r"apply\s+plugin\s*:\s*['\"]ft-plugin['\"]", text) else "apply plugin: 'ft-plugin'\n"
    text += ('\n// FT_PERF_ANDROID_PLUGIN_BEGIN\n' + apply
             + 'FTExt {\n    openAutoTrack = true\n    autoUploadMap = false\n'
             '    autoUploadNativeDebugSymbol = false\n}\n// FT_PERF_ANDROID_PLUGIN_END\n')
    gradle.write_text(text)


def override_android_dependencies(app, versions):
    gradle = app / 'build.gradle'
    text = gradle.read_text()
    if '/* COCOS_SDK_BEGIN */' not in text:
        raise ValueError('Run the official SDK native installer before host integration')
    # Match the native performance host: preserve pinned SDK reflection names
    # for its shared queue probe, while retaining release debuggable=false.
    text = re.sub(r'\bminifyEnabled\s+true', 'minifyEnabled false', text)
    text = re.sub(r'\bshrinkResources\s+true', 'shrinkResources false', text)
    for artifact, version in versions['android'].items():
        if artifact == 'ft-plugin':
            continue  # Buildscript dependency; never package it as a runtime agent.
        notation = f'com.cloudcare.ft.mobile.sdk.tracker.agent:{artifact}:{version}'
        pattern = r'com\.cloudcare\.ft\.mobile\.sdk\.tracker\.agent:' + re.escape(artifact) + r':[^\s\'"\n]+'
        text, count = re.subn(pattern, notation, text)
        if not count:
            text = text.replace('/* COCOS_SDK_END */', f"dependencies {{ implementation '{notation}' }}\n/* COCOS_SDK_END */")
    gradle.write_text(text)


def keep_android_screen_on(activity):
    """Match the native Android host while the generated Activity is foreground."""
    text = activity.read_text()
    statement = 'getWindow().addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);'
    if statement in text:
        return
    text, count = re.subn(r'(?m)^([ \t]*)super\.onCreate\([^;\n]+\);[ \t]*$',
                         lambda match: match[0] + '\n' + match[1] + statement, text)
    if count != 1:
        raise ValueError(f'Expected one AppActivity super.onCreate call: {activity}')
    activity.write_text(text)


def adopt_ios_scene_lifecycle(directory):
    """Move the pinned Creator window/engine startup to the single scene connection."""
    path = directory / 'AppDelegate.mm'
    text = path.read_text()
    marker = '// FT_PERF_SCENE_LIFECYCLE'
    if marker not in text:
        pattern = r'- \(BOOL\)application:\(UIApplication \*\)application didFinishLaunchingWithOptions:\(NSDictionary \*\)launchOptions \{(.*?)\n\}'
        match = re.search(pattern, text, re.S)
        if not match:
            raise ValueError('Unrecognized Creator AppDelegate launch method')
        body = match[1]
        setup = '    [[SDKWrapper shared] application:application didFinishLaunchingWithOptions:launchOptions];\n    appDelegateBridge = [[AppDelegateBridge alloc] init];'
        if setup not in body or 'self.window   = [[UIWindow alloc] initWithFrame:bounds];' not in body:
            raise ValueError('Unrecognized Creator window/engine startup; refusing an ambiguous migration')
        body = body.replace(setup, '')
        body = body.replace('[[UIScreen mainScreen] bounds]', 'scene.screen.bounds')
        body = body.replace('[[UIWindow alloc] initWithFrame:bounds]', '[[UIWindow alloc] initWithWindowScene:scene]')
        body = body.replace('UIScreen.mainScreen.scale', 'scene.screen.scale')
        body = body.replace('    return YES;', '    self.ft_launchOptions = nil;')
        replacement = (marker + '\n'
            '- (BOOL)application:(UIApplication *)application didFinishLaunchingWithOptions:(NSDictionary *)launchOptions {\n'
            + setup + '\n    self.ft_launchOptions = launchOptions;\n    return YES;\n}\n\n'
            '- (void)ft_connectWindowScene:(UIWindowScene *)scene {\n'
            '    if (self.window) { self.window.windowScene = scene; return; }\n'
            '    UIApplication *application = UIApplication.sharedApplication;\n'
            '    NSDictionary *launchOptions = self.ft_launchOptions;'
            + body + '\n}')
        text = text[:match.start()] + replacement + text[match.end():]
        text = text.replace('@implementation AppDelegate',
            '@interface AppDelegate ()\n@property(nonatomic, copy) NSDictionary *ft_launchOptions;\n@end\n\n@implementation AppDelegate', 1)
        path.write_text(text)
    shutil.copyfile(ROOT / 'native/ios/FTPerfSceneDelegate.mm', directory / 'FTPerfSceneDelegate.mm')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('platform', choices=['ios', 'android'])
    parser.add_argument('native_platform_dir', type=Path, help='Generated native/engine/ios or native/engine/android directory')
    parser.add_argument('--build-root', type=Path, help='Creator export root; defaults to creator3/build/<platform>/<platform>')
    parser.add_argument('--creator-version', choices=('3.8.8', '2.4.9'), default='3.8.8')
    args = parser.parse_args()
    if args.creator_version == '2.4.9':
        from creator2_native import integrate
        if not args.build_root:
            parser.error('Creator 2 integration requires --build-root (the generated jsb-link directory)')
        integrate(args.platform, args.native_platform_dir.resolve(), args.build_root.resolve())
        return
    versions = native_versions()
    directory = args.native_platform_dir.resolve()
    build_root = (args.build_root or ROOT / f'creator3/build/{args.platform}/{args.platform}').resolve()
    # Identity covers checked-in host code/config plus pinned dependency lock.
    # It is a source identity, not a signature or device attestation.
    paths = [*ROOT.joinpath('creator3/assets/scripts').glob('*.ts'),
             *ROOT.joinpath('native').rglob('*.java'), *ROOT.joinpath('native').rglob('*.m'),
             *ROOT.joinpath('native').rglob('*.mm'),
             ROOT / 'creator3/assets/Performance.scene', ROOT / 'creator3/assets/resources/perf-profile.json',
             ROOT / 'creator3/package-lock.json', ROOT / 'creator3/build-ios.json', ROOT / 'creator3/build-android.json']
    paths += [ROOT / 'native/sdk-versions.json', ROOT / 'native/ios/simulator-arm64.cmake', Path(__file__).resolve()]
    paths += [ANDROID_SHARED / name for name in ANDROID_FILES] + [IOS_SHARED / name for name in IOS_FILES]
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(str(path.relative_to(REPOSITORY)).encode()+b'\0'+path.read_bytes()+b'\0')
    identity = 'cocos-source-sha256:' + digest.hexdigest()
    if args.platform == 'ios':
        cmake = directory / 'CMakeLists.txt'
        text = cmake.read_text()
        if 'add_executable(${EXECUTABLE_NAME}' not in text:
            raise SystemExit('Unrecognized iOS CMake layout; refusing an ambiguous edit')
        source = (ROOT / 'native/ios/FTPerfHost.m').read_text()
        (directory / 'FTPerfHost.mm').write_text(source.replace('FT_PERF_BUILD_ID_UNRECORDED', identity))
        for name in IOS_FILES:
            shutil.copyfile(IOS_SHARED / name, directory / name)
        adopt_ios_scene_lifecycle(directory)
        shutil.copyfile(ROOT / 'native/ios/simulator-arm64.cmake', directory / 'simulator-arm64.cmake')
        override_ios_dependencies(build_root / 'cocos-sdk-native', versions)
        podfile = build_root / 'proj/Podfile'
        if podfile.exists():
            # Older official installer outputs referenced a project-level copy.
            # Preserve that entry point while migrating to the scoped build path.
            legacy_bridge = ROOT / 'creator3/cocos-sdk-native'
            if str(legacy_bridge) in podfile.read_text() and legacy_bridge.exists():
                override_ios_dependencies(legacy_bridge, versions)
            override_ios_podfile(podfile, versions)
        plist = directory / 'Info.plist'
        settings = plistlib.loads(plist.read_bytes())
        settings['UIFileSharingEnabled'] = True
        settings['LSSupportsOpeningDocumentsInPlace'] = True
        settings['UISupportedInterfaceOrientations'] = ['UIInterfaceOrientationPortrait']
        settings['UISupportedInterfaceOrientations~ipad'] = ['UIInterfaceOrientationPortrait']
        settings['UIApplicationSceneManifest'] = {
            'UIApplicationSupportsMultipleScenes': False,
            'UISceneConfigurations': {'UIWindowSceneSessionRoleApplication': [{
                'UISceneConfigurationName': 'FTPerf Cocos',
                'UISceneDelegateClassName': 'FTPerfSceneDelegate',
            }]},
        }
        plist.write_bytes(plistlib.dumps(settings))
        marker = '# FT_PERF_HOST_BRIDGE'
        if marker not in text:
            text += '\n' + marker + '\ntarget_sources(${EXECUTABLE_NAME} PRIVATE "${CMAKE_CURRENT_LIST_DIR}/FTPerfHost.mm")\nset_source_files_properties("${CMAKE_CURRENT_LIST_DIR}/FTPerfHost.mm" PROPERTIES COMPILE_FLAGS "-fobjc-arc")\n'
            cmake.write_text(text)
        compatibility = '# FT_PERF_XCODE26_ENOKI'
        if compatibility not in text:
            # Creator 3.8.8's bundled Enoki specializes standard arithmetic traits.
            # Xcode 26.6 newly diagnoses these as errors. Preserve the warning and
            # avoid editing the shared engine installation or SDK packages.
            prefix = (compatibility + '\nif(CMAKE_CXX_COMPILER_ID MATCHES "Clang" OR CMAKE_GENERATOR STREQUAL "Xcode")\n'
                      '  add_compile_options("$<$<COMPILE_LANGUAGE:CXX>:-Wno-error=invalid-specialization>")\n'
                      'endif()\n\n')
            text = text.replace('include(${CC_PROJECT_DIR}/../common/CMakeLists.txt)', prefix + 'include(${CC_PROJECT_DIR}/../common/CMakeLists.txt)')
            cmake.write_text(text)
        text = text.replace('if(CMAKE_CXX_COMPILER_ID STREQUAL "AppleClang")',
                            'if(CMAKE_CXX_COMPILER_ID MATCHES "Clang")')
        # Creator's Xcode toolchain can deliberately skip compiler identification,
        # leaving CMAKE_CXX_COMPILER_ID empty even though Xcode uses Apple Clang.
        text = text.replace('if(CMAKE_CXX_COMPILER_ID MATCHES "Clang")',
                            'if(CMAKE_CXX_COMPILER_ID MATCHES "Clang" OR CMAKE_GENERATOR STREQUAL "Xcode")')
        build = json.loads((ROOT / 'creator3/build-ios.json').read_text())
        minimum = str(build['packages']['ios']['targetVersion'])
        if not re.fullmatch(r'\d+(?:\.\d+){0,2}', minimum) or int(minimum.split('.')[0]) < 15:
            raise SystemExit('This test host requires an iOS deployment target of at least 15')
        # Set before project(): applying only the app target's Xcode property
        # leaves CMake-built static libraries targeting the host's newest SDK.
        deployment = '# FT_PERF_IOS_DEPLOYMENT\nset(CMAKE_OSX_DEPLOYMENT_TARGET "' + minimum + '" CACHE STRING "Test host minimum iOS version" FORCE)\n\n'
        if '# FT_PERF_IOS_DEPLOYMENT' in text:
            text = re.sub(r'# FT_PERF_IOS_DEPLOYMENT\nset\(CMAKE_OSX_DEPLOYMENT_TARGET [^\n]+\)\n\n', deployment, text)
        elif 'project(${APP_NAME} CXX)' in text:
            text = text.replace('project(${APP_NAME} CXX)', deployment + 'project(${APP_NAME} CXX)')
        else:
            raise SystemExit('Unrecognized project declaration; cannot apply deployment target to native libraries')
        cmake.write_text(text)
        shared_marker = '# FT_PERF_SHARED_NATIVE_COLLECTORS'
        if shared_marker in text:
            text = text[:text.index(shared_marker)]
        sources = ' '.join('"${CMAKE_CURRENT_LIST_DIR}/' + name + '"' for name in [*IOS_FILES, 'FTPerfSceneDelegate.mm'] if name.endswith(('.m', '.mm')))
        text += f'\n{shared_marker}\ntarget_sources(${{EXECUTABLE_NAME}} PRIVATE {sources})\nset_source_files_properties({sources} PROPERTIES COMPILE_FLAGS "-fobjc-arc")\ninclude(${{CMAKE_CURRENT_LIST_DIR}}/simulator-arm64.cmake)\n'
        cmake.write_text(text)
    else:
        app = directory / 'app'
        if not (app / 'build.gradle').exists():
            raise SystemExit('Expected Creator Android app/build.gradle')
        keep_android_screen_on(app / 'src/com/cocos/game/AppActivity.java')
        namespace = 'http://schemas.android.com/apk/res/android'
        ET.register_namespace('android', namespace)
        manifest = app / 'AndroidManifest.xml'
        tree = ET.parse(manifest)
        for activity in tree.getroot().findall('./application/activity'):
            if activity.get(f'{{{namespace}}}name') == 'com.cocos.game.AppActivity':
                activity.set(f'{{{namespace}}}screenOrientation', 'portrait')
        tree.write(manifest, encoding='utf-8', xml_declaration=True)
        destination = app / 'src/com/ft/perftest'
        destination.mkdir(parents=True, exist_ok=True)
        source = (ROOT / 'native/android/com/ft/perftest/FTPerfHost.java').read_text()
        source = source.replace('FT_PERF_BUILD_ID_UNRECORDED', identity)
        for token, artifact in [('DIAGNOSTICS', 'ft-diagnostics'), ('REPLAY', 'ft-session-replay'),
                                ('NATIVE', 'ft-native'), ('PLUGIN', 'ft-plugin')]:
            source = source.replace(f'FT_PERF_{token}_VERSION_UNRECORDED', versions['android'][artifact])
        (destination / 'FTPerfHost.java').write_text(source)
        for name in ANDROID_FILES:
            shutil.copyfile(ANDROID_SHARED / name, destination / name)
        override_android_dependencies(app, versions)
        configure_android_plugin(build_root / 'proj', app, versions)
        rules = app / 'proguard-rules.pro'
        existing = rules.read_text() if rules.exists() else ''
        keep = '-keep class com.ft.perftest.FTPerfHost { public static *; }'
        if keep not in existing:
            rules.write_text(existing + '\n' + keep + '\n')
    (directory / 'ft-perf-native-build.json').write_text(json.dumps({'build_identity': identity, 'native_sdk_versions': versions[args.platform]}, indent=2) + '\n')
    print(f'Installed shared native collectors and pinned SDKs: {directory}')


if __name__ == '__main__':
    main()
