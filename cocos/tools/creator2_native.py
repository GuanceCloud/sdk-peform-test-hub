"""Creator 2 native layout adapter; collectors and SDK pins are shared with 3.x."""
from pathlib import Path
import hashlib
import json
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import xml.etree.ElementTree as ET

from integrate_native import (ROOT, REPOSITORY, ANDROID_SHARED, IOS_SHARED,
    ANDROID_FILES, IOS_FILES, native_versions, override_android_dependencies,
    override_ios_dependencies, override_ios_podfile, keep_android_screen_on,
    configure_android_plugin)


def build_identity():
    project = ROOT / 'creator2'
    paths = [*ROOT.joinpath('creator3/assets/scripts').glob('*.ts'),
             *project.joinpath('assets/scripts').glob('*.ts'), *project.joinpath('assets').glob('*.fire'),
             project / 'assets/resources/perf-profile.json', project / 'package-lock.json',
             project / 'project.json', project / 'build-android.json', project / 'build-ios.json',
             ROOT / 'tools/prepare_creator2.py', ROOT / 'tools/build.py',
             ROOT / 'tools/integrate_native.py', Path(__file__),
             ROOT / 'native/sdk-versions.json', *ROOT.joinpath('native').rglob('*.java'),
             *ROOT.joinpath('native').rglob('*.m'), *ROOT.joinpath('native').rglob('*.mm')]
    paths += [ANDROID_SHARED / name for name in ANDROID_FILES] + [IOS_SHARED / name for name in IOS_FILES]
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(str(path.relative_to(REPOSITORY)).encode() + b'\0' + path.read_bytes() + b'\0')
    return 'cocos2-source-sha256:' + digest.hexdigest()


def android_source(identity, versions):
    source = (ROOT / 'native/android/com/ft/perftest/FTPerfHost.java').read_text()
    if 'import com.cocos.lib.GlobalObject;' not in source:
        raise ValueError('Shared activity binding changed; review the Creator 2 native adapter')
    source = source.replace('import com.cocos.lib.GlobalObject;', 'import org.cocos2dx.lib.Cocos2dxActivity;')
    source = source.replace('GlobalObject.getActivity()', '((android.app.Activity) Cocos2dxActivity.getContext())')
    source = source.replace('FT_PERF_BUILD_ID_UNRECORDED', identity)
    for token, artifact in [('DIAGNOSTICS', 'ft-diagnostics'), ('REPLAY', 'ft-session-replay'),
                            ('NATIVE', 'ft-native'), ('PLUGIN', 'ft-plugin')]:
        source = source.replace(f'FT_PERF_{token}_VERSION_UNRECORDED', versions['android'][artifact])
    return source


def integrate_android(directory, identity, versions):
    app = directory / 'app'
    if not (app / 'build.gradle').is_file():
        raise ValueError('Expected Creator 2 frameworks/runtime-src/proj.android-studio/app/build.gradle')
    keep_android_screen_on(app / 'src/org/cocos2dx/javascript/AppActivity.java')
    # ft-plugin needs AGP 7.4.2+. Keep the existing D8/R8 override for SDK 35.
    root_gradle = directory / 'build.gradle'
    contents = root_gradle.read_text()
    contents, count = re.subn(r'com\.android\.tools\.build:gradle:[^\s\'"\n]+',
                            'com.android.tools.build:gradle:7.4.2', contents)
    if count != 1:
        raise ValueError('Expected one Creator 2 Android Gradle Plugin dependency')
    dependency = "classpath 'com.android.tools:r8:8.3.37'"
    if dependency not in contents:
        contents, count = re.subn(r'(dependencies\s*\{)', r'\1\n        ' + dependency, contents, count=1)
        if count != 1:
            raise ValueError('Creator 2 buildscript dependencies were not found')
    root_gradle.write_text(contents)
    wrapper = directory / 'gradle/wrapper/gradle-wrapper.properties'
    contents, count = re.subn(r'(?m)^distributionUrl=.*$',
                            r'distributionUrl=https\://services.gradle.org/distributions/gradle-7.6-all.zip',
                            wrapper.read_text())
    if count != 1:
        raise ValueError('Expected one Creator 2 Gradle wrapper distribution')
    wrapper.write_text(contents)
    destination = app / 'src/com/ft/perftest'
    destination.mkdir(parents=True, exist_ok=True)
    (destination / 'FTPerfHost.java').write_text(android_source(identity, versions))
    for name in ANDROID_FILES:
        shutil.copyfile(ANDROID_SHARED / name, destination / name)
    override_android_dependencies(app, versions)
    configure_android_plugin(directory, app, versions)
    gradle = app / 'build.gradle'
    text = gradle.read_text()
    marker = '// FT_PERF_CREATOR2_JAVA8'
    if marker not in text:
        text += ('\n' + marker + '\nandroid { compileOptions {\n'
                 '  sourceCompatibility JavaVersion.VERSION_1_8\n'
                 '  targetCompatibility JavaVersion.VERSION_1_8\n} }\n')
        gradle.write_text(text)
    marker = '// FT_PERF_CREATOR2_EXPORTED_ASSETS'
    if marker not in text:
        # The legacy doLast copy has no inputs; Gradle may reuse old scripts.
        text += '''
// FT_PERF_CREATOR2_EXPORTED_ASSETS
android.applicationVariants.all { variant ->
    def ftPerfExport = file("${buildDir}/../../../../..")
    variant.mergeAssets.inputs.files(fileTree(ftPerfExport) {
        include 'assets/**', 'src/**', 'jsb-adapter/**', 'main.js', 'project.json'
    }).withPropertyName('ftPerfCreator2Export')
    variant.mergeAssets.doLast {
        def ftPerfOutput = project.file(variant.mergeAssets.outputDir)
        // Only replace the Cocos-owned exported resource layout.
        ['assets', 'src', 'jsb-adapter', 'main.js', 'project.json'].each { name ->
            delete new File(ftPerfOutput, name)
        }
        copy {
            from ftPerfExport
            include 'assets/**', 'src/**', 'jsb-adapter/**', 'main.js', 'project.json'
            into ftPerfOutput
        }
    }
}
'''
        gradle.write_text(text)
    namespace = 'http://schemas.android.com/apk/res/android'
    ET.register_namespace('android', namespace)
    manifest = app / 'AndroidManifest.xml'
    tree = ET.parse(manifest)
    application = tree.getroot().find('application')
    activity = next((item for item in application.findall('activity')
        if item.get(f'{{{namespace}}}name') in ('org.cocos2dx.javascript.AppActivity', '.AppActivity')), None)
    if activity is None:
        raise ValueError('Creator 2 AppActivity was not found')
    activity.set(f'{{{namespace}}}screenOrientation', 'portrait')
    activity.set(f'{{{namespace}}}exported', 'true')
    # Keep the existing shared runner component. The alias targets the real 2.x activity.
    if not any(item.get(f'{{{namespace}}}name') == 'com.cocos.game.AppActivity' for item in application.findall('activity-alias')):
        ET.SubElement(application, 'activity-alias', {
            f'{{{namespace}}}name': 'com.cocos.game.AppActivity',
            f'{{{namespace}}}targetActivity': activity.get(f'{{{namespace}}}name'),
            f'{{{namespace}}}exported': 'true'})
    tree.write(manifest, encoding='utf-8', xml_declaration=True)
    rules = app / 'proguard-rules.pro'
    contents = rules.read_text() if rules.exists() else ''
    keep = '-keep class com.ft.perftest.FTPerfHost { public static *; }'
    if keep not in contents:
        rules.write_text(contents + '\n' + keep + '\n')


def adopt_ios_scene_lifecycle(directory):
    """Connect the pinned Creator 2 window and engine through one UIKit scene."""
    path = directory / 'AppController.mm'
    text = path.read_text()
    marker = '// FT_PERF_SCENE_LIFECYCLE'
    if marker not in text:
        pattern = r'- \(BOOL\)application:\(UIApplication \*\)application didFinishLaunchingWithOptions:\(NSDictionary \*\)launchOptions \{(.*?)\n\}'
        match = re.search(pattern, text, re.S)
        setup = '    [[SDKWrapper getInstance] application:application didFinishLaunchingWithOptions:launchOptions];'
        if (not match or setup not in match[1]
                or 'window = [[UIWindow alloc] initWithFrame: bounds];' not in match[1]
                or match[1].count('app->start();') != 1 or match[1].count('return YES;') != 1):
            raise ValueError('Unrecognized Creator 2 window/engine startup; refusing an ambiguous migration')
        body = match[1].replace(setup, '')
        body = body.replace('[[UIScreen mainScreen] scale]', 'scene.screen.scale')
        body = body.replace('[[UIScreen mainScreen] bounds]', 'scene.screen.bounds')
        body = body.replace('[[UIWindow alloc] initWithFrame: bounds]', '[[UIWindow alloc] initWithWindowScene:scene]')
        body = body.replace('    return YES;', '')
        replacement = (marker + '\n'
            '- (BOOL)application:(UIApplication *)application didFinishLaunchingWithOptions:(NSDictionary *)launchOptions {\n'
            + setup + '\n    return YES;\n}\n\n'
            '- (void)ft_connectWindowScene:(UIWindowScene *)scene {\n'
            '    if (window) { window.windowScene = scene; return; }'
            + body + '\n}')
        path.write_text(text[:match.start()] + replacement + text[match.end():])
    # Reuse the existing lifecycle forwarding; Creator 2 names its UIKit delegate
    # AppController, while AppDelegate is its C++ engine delegate.
    source = (ROOT / 'native/ios/FTPerfSceneDelegate.mm').read_text()
    (directory / 'FTPerfSceneDelegate.mm').write_text(source.replace('AppDelegate', 'AppController'))


def integrate_ios(directory, build_root, identity, versions):
    projects = list(directory.glob('*.xcodeproj'))
    if len(projects) != 1 or not (directory / 'ios/Info.plist').is_file():
        raise ValueError('Expected one Creator 2 proj.ios_mac Xcode project and ios/Info.plist')
    destination = directory / 'ios/ft-perf'
    destination.mkdir(parents=True, exist_ok=True)
    (destination / 'FTPerfHost.m').write_text((ROOT / 'native/ios/FTPerfHost.m').read_text().replace('FT_PERF_BUILD_ID_UNRECORDED', identity))
    for name in IOS_FILES:
        shutil.copyfile(IOS_SHARED / name, destination / name)
    adopt_ios_scene_lifecycle(directory / 'ios')
    shutil.copyfile(directory / 'ios/FTPerfSceneDelegate.mm', destination / 'FTPerfSceneDelegate.mm')
    override_ios_dependencies(build_root / 'cocos-sdk-native', versions)
    override_ios_podfile(directory / 'Podfile', versions)
    # CocoaPods already requires xcodeproj; use its parser instead of regex-editing PBX source lists.
    ruby, environment = cocoapods_ruby()
    script = '''require 'xcodeproj'
project = Xcodeproj::Project.open(ARGV.fetch(0))
target = project.targets.find { |t| t.product_type == 'com.apple.product-type.application' && t.name.end_with?('-mobile') }
raise 'Creator 2 iOS app target missing' unless target
group = project.main_group.find_subpath('FTPerfCollectors', true)
Dir.glob(File.join(ARGV.fetch(1), '*')).sort.each do |path|
  relative = Pathname.new(path).relative_path_from(project.path.parent).to_s
  reference = project.files.find { |f| f.path == relative } || group.new_file(relative)
  if path.end_with?('.m', '.mm') && !target.source_build_phase.files_references.include?(reference)
    target.source_build_phase.add_file_reference(reference).settings = {'COMPILER_FLAGS' => '-fobjc-arc'}
  end
end
project.targets.each do |item|
  item.build_configurations.each { |c| c.build_settings['IPHONEOS_DEPLOYMENT_TARGET'] = '15.0' }
end
project.save
'''
    subprocess.run([ruby, '-e', script, str(projects[0]), str(destination)], check=True, env=environment)
    plist = directory / 'ios/Info.plist'
    settings = plistlib.loads(plist.read_bytes())
    settings.update(UIFileSharingEnabled=True, LSSupportsOpeningDocumentsInPlace=True,
                    UISupportedInterfaceOrientations=['UIInterfaceOrientationPortrait'],
                    **{'UISupportedInterfaceOrientations~ipad': ['UIInterfaceOrientationPortrait']})
    settings['UIApplicationSceneManifest'] = {
        'UIApplicationSupportsMultipleScenes': False,
        'UISceneConfigurations': {'UIWindowSceneSessionRoleApplication': [{
            'UISceneConfigurationName': 'FTPerf Cocos',
            'UISceneDelegateClassName': 'FTPerfSceneDelegate',
        }]},
    }
    plist.write_bytes(plistlib.dumps(settings))


def cocoapods_ruby(pod=None):
    """Reuse CocoaPods' Ruby/gem environment, including Homebrew wrappers."""
    executable = pod or shutil.which('pod')
    if not executable:
        raise ValueError('An existing CocoaPods installation with xcodeproj is required')
    launcher = Path(executable).resolve()
    environment = dict(os.environ)
    # Homebrew's outer shell launcher scopes GEM_HOME to its private runtime.
    # Read the literal path only; never execute or evaluate shell wrapper text.
    wrapper = launcher.read_text()
    home = re.search(r'^GEM_HOME="([^"\n]+)" exec ', wrapper, re.M)
    if home:
        gem_home = Path(home[1])
        if not gem_home.is_absolute() or not (gem_home / 'bin/pod').is_file():
            raise ValueError('CocoaPods wrapper has an unavailable gem environment')
        environment['GEM_HOME'] = str(gem_home)
        launcher = gem_home / 'bin/pod'
    line = launcher.read_text().splitlines()[0]
    interpreter = shlex.split(line[2:]) if line.startswith('#!') else []
    ruby = (shutil.which('ruby') if interpreter and Path(interpreter[0]).name == 'env'
            else interpreter[0] if interpreter else None)
    if not ruby or not Path(ruby).is_file():
        raise ValueError('Cannot locate the existing CocoaPods Ruby interpreter')
    return ruby, environment


def integrate(platform, directory, build_root):
    versions = native_versions()
    identity = build_identity()
    if platform == 'android':
        integrate_android(directory, identity, versions)
    else:
        integrate_ios(directory, build_root, identity, versions)
    (directory / 'ft-perf-native-build.json').write_text(json.dumps({
        'schema_version': 1, 'creator_version': '2.4.9', 'build_identity': identity,
        'native_sdk_versions': versions[platform]}, indent=2) + '\n')
    print(f'Installed Creator 2 adapter with shared native collectors: {directory}')
