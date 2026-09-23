#!/usr/bin/env python3
"""Install the test-only metrics/file bridge into a generated Creator 3 project."""
import argparse
from pathlib import Path
import plistlib
import xml.etree.ElementTree as ET
import json
import re
import hashlib

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('platform', choices=['ios', 'android'])
    parser.add_argument('native_platform_dir', type=Path, help='Generated native/engine/ios or native/engine/android directory')
    args = parser.parse_args()
    directory = args.native_platform_dir.resolve()
    # Identity covers checked-in host code/config plus pinned dependency lock.
    # It is a source identity, not a signature or device attestation.
    paths = [*ROOT.joinpath('creator3/assets/scripts').glob('*.ts'),
             *ROOT.joinpath('native').rglob('*.java'), *ROOT.joinpath('native').rglob('*.m'),
             ROOT / 'creator3/assets/Performance.scene', ROOT / 'creator3/assets/resources/perf-profile.json',
             ROOT / 'creator3/package-lock.json', ROOT / 'creator3/build-ios.json', ROOT / 'creator3/build-android.json']
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(str(path.relative_to(ROOT)).encode()+b'\0'+path.read_bytes()+b'\0')
    identity = 'cocos-source-sha256:' + digest.hexdigest()
    if args.platform == 'ios':
        cmake = directory / 'CMakeLists.txt'
        text = cmake.read_text()
        if 'add_executable(${EXECUTABLE_NAME}' not in text:
            raise SystemExit('Unrecognized iOS CMake layout; refusing an ambiguous edit')
        source = (ROOT / 'native/ios/FTPerfHost.m').read_text()
        (directory / 'FTPerfHost.mm').write_text(source.replace('FT_PERF_BUILD_ID_UNRECORDED', identity))
        plist = directory / 'Info.plist'
        settings = plistlib.loads(plist.read_bytes())
        settings['UIFileSharingEnabled'] = True
        settings['LSSupportsOpeningDocumentsInPlace'] = True
        settings['UISupportedInterfaceOrientations'] = ['UIInterfaceOrientationPortrait']
        settings['UISupportedInterfaceOrientations~ipad'] = ['UIInterfaceOrientationPortrait']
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
            prefix = (compatibility + '\nif(CMAKE_CXX_COMPILER_ID STREQUAL "AppleClang")\n'
                      '  add_compile_options("$<$<COMPILE_LANGUAGE:CXX>:-Wno-error=invalid-specialization>")\n'
                      'endif()\n\n')
            text = text.replace('include(${CC_PROJECT_DIR}/../common/CMakeLists.txt)', prefix + 'include(${CC_PROJECT_DIR}/../common/CMakeLists.txt)')
            cmake.write_text(text)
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
    else:
        app = directory / 'app'
        if not (app / 'build.gradle').exists():
            raise SystemExit('Expected Creator Android app/build.gradle')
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
        (destination / 'FTPerfHost.java').write_text(source.replace('FT_PERF_BUILD_ID_UNRECORDED', identity))
        rules = app / 'proguard-rules.pro'
        existing = rules.read_text() if rules.exists() else ''
        keep = '-keep class com.ft.perftest.FTPerfHost { public static *; }'
        if keep not in existing:
            rules.write_text(existing + '\n' + keep + '\n')
    print(f'Installed performance bridge: {directory}')


if __name__ == '__main__':
    main()
