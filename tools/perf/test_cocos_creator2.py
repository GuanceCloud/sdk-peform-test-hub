"""Creator 2 configuration, native integration and shared-report contracts."""
import copy
import argparse
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'cocos/tools'))
import build as cocos_build
import creator2_native
import integrate_native
import plan_matrix
import prepare_creator2
from profile_contract import resolve_profile
from runner_cli import add_common_arguments, add_cocos_arguments, normalize
from validate_configs import validate


class Creator2Tests(unittest.TestCase):
    def test_android_packaged_resources_reject_stale_exported_scripts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); export = root / 'export'; export.mkdir()
            (export / 'main.js').write_text('current script')
            (export / 'project.json').write_text('{}')
            apk = root / 'app.apk'
            with zipfile.ZipFile(apk, 'w') as z:
                z.writestr('assets/main.js', 'old script'); z.writestr('assets/project.json', '{}')
            with self.assertRaisesRegex(cocos_build.BuildError, 'stale'):
                cocos_build.verify_creator2_android_resources(export, apk)
            with zipfile.ZipFile(apk, 'w') as z:
                z.writestr('assets/main.js', 'current script'); z.writestr('assets/project.json', '{}')
            result = cocos_build.verify_creator2_android_resources(export, apk)
            self.assertEqual(result['policy'], 'exact_export_copy_before_installation')
            self.assertEqual(set(result['sha256']), {'main.js', 'project.json'})

    def test_storage_metadata_export_rejects_stale_bundles(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            main = root / 'assets/main'; main.mkdir(parents=True)
            script = main / 'index.current.js'
            script.write_text('cache_isolation')
            with self.assertRaisesRegex(cocos_build.BuildError, 'stale or unreadable'):
                cocos_build.verify_creator2_storage_metadata_export(root)
            script.write_text('cache_isolation storage_initialization first_run_in_host_storage')
            record = cocos_build.verify_creator2_storage_metadata_export(root)
            self.assertEqual(record['policy'], 'public_storage_metadata_contract_v1')
            self.assertIn('assets/main/index.current.js', record['scripts_sha256'])
            for token in record['required_tokens']:
                script.write_text(' '.join(value for value in record['required_tokens'] if value != token))
                with self.assertRaisesRegex(cocos_build.BuildError, token):
                    cocos_build.verify_creator2_storage_metadata_export(root)

    def setUp(self):
        self.profile = json.loads((ROOT / 'tools/perf/fixtures/cocos-legacy-profile.json').read_text())
        self.profile['creator_version'] = '2.4.9'

    def test_creator2_scene_adoption_moves_engine_start_and_survives_reexport(self):
        original = ('@implementation AppController\n'
            '- (BOOL)application:(UIApplication *)application didFinishLaunchingWithOptions:(NSDictionary *)launchOptions {\n'
            '    [[SDKWrapper getInstance] application:application didFinishLaunchingWithOptions:launchOptions];\n'
            '    float scale = [[UIScreen mainScreen] scale];\n'
            '    CGRect bounds = [[UIScreen mainScreen] bounds];\n'
            '    window = [[UIWindow alloc] initWithFrame: bounds];\n'
            '    app = new AppDelegate(bounds.size.width * scale, bounds.size.height * scale);\n'
            '    [window makeKeyAndVisible];\n    app->start();\n    return YES;\n}\n@end\n')
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            path = directory / 'AppController.mm'
            for _ in range(2):
                path.write_text(original)
                creator2_native.adopt_ios_scene_lifecycle(directory)
                migrated = path.read_text()
                creator2_native.adopt_ios_scene_lifecycle(directory)
                self.assertEqual(path.read_text(), migrated)
                launch, connect = migrated.split('- (void)ft_connectWindowScene:', 1)
                self.assertNotIn('app->start()', launch)
                self.assertIn('didFinishLaunchingWithOptions:launchOptions', launch)
                self.assertIn('if (window)', connect)
                self.assertIn('initWithWindowScene:scene', connect)
                self.assertIn('scene.screen.scale', connect)
                self.assertEqual(connect.count('app->start();'), 1)
                delegate = (directory / 'FTPerfSceneDelegate.mm').read_text()
                self.assertIn('#import "AppController.h"', delegate)
                self.assertNotIn('AppDelegate', delegate)
                for method in ('applicationWillResignActive:', 'applicationDidBecomeActive:',
                               'applicationDidEnterBackground:', 'applicationWillEnterForeground:'):
                    self.assertIn(method, delegate)
                active = delegate.split('- (void)sceneDidBecomeActive:', 1)[1].split('\n}', 1)[0]
                self.assertLess(active.index('applicationDidBecomeActive:'),
                                active.index('[FTPerfHost refreshTestScreenAwake]'))
            path.write_text(original.replace('app->start();', 'changedEngineStart();'))
            before = path.read_text()
            with self.assertRaisesRegex(ValueError, 'Unrecognized Creator 2'):
                creator2_native.adopt_ios_scene_lifecycle(directory)
            self.assertEqual(path.read_text(), before)

    def test_ios_resource_refresh_replaces_stale_entrypoint_and_obsolete_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            export,app=Path(tmp)/'export',Path(tmp)/'app'
            export.mkdir();app.mkdir()
            for directory in ('src','assets','jsb-adapter'):
                (export/directory).mkdir();(app/directory).mkdir()
                (app/directory/'obsolete.js').write_text('old data')
                (export/directory/'current.js').write_text('current data')
            (export/'src/settings.new.js').write_text('window._CCSettings={};')
            (export/'main.js').write_text("require('src/settings.new.js');")
            (export/'project.json').write_text('{}')
            (app/'main.js').write_text("require('src/settings.old.js');")
            (app/'Info.plist').write_bytes(b'preserved native metadata')
            record=cocos_build.sync_creator2_ios_resources(export,app)
            self.assertEqual(record['settings'],['src/settings.new.js'])
            self.assertEqual((app/'main.js').read_bytes(),(export/'main.js').read_bytes())
            self.assertTrue((app/'src/settings.new.js').is_file())
            for directory in ('src','assets','jsb-adapter'):
                self.assertFalse((app/directory/'obsolete.js').exists())
            self.assertEqual((app/'Info.plist').read_bytes(),b'preserved native metadata')
            (export/'main.js').write_text("require('src/settings.missing.js');")
            with self.assertRaisesRegex(cocos_build.BuildError,'missing exported settings'):
                cocos_build.sync_creator2_ios_resources(export,app)
            self.assertEqual((app/'main.js').read_text(),"require('src/settings.new.js');")

    def test_shared_resolution_preserves_version_and_cli_precedence(self):
        for platform in ('ios', 'android'):
            parser = argparse.ArgumentParser()
            add_common_arguments(parser)
            add_cocos_arguments(parser)
            args = normalize(parser, parser.parse_args(['--platform', platform, '--framework', 'cocos',
                '--target', 'device', '--profile', str(ROOT / 'cocos/configs/gameplay-scripted-creator2.json'),
                '--duration-seconds', '120']))
            legacy, _ = resolve_profile(args)
            self.assertEqual(legacy['creator_version'], '2.4.9')
            self.assertEqual(legacy['workload']['duration_seconds'], 120)
            validate(legacy)

    def test_unsupported_version_is_rejected_before_planning(self):
        validate(self.profile)
        for version in ('2.4.15', '2.4', 'latest'):
            invalid = copy.deepcopy(self.profile)
            invalid['creator_version'] = version
            with self.subTest(version=version), self.assertRaises(ValueError):
                plan_matrix.build_plan(invalid)

    def test_matrix_retains_creator2_in_all_rate_matched_pairs(self):
        matrix, profiles = plan_matrix.build_plan(self.profile, platforms=('android',), tiers=('light', 'medium'), repetitions=1)
        self.assertEqual(len(matrix['cases']), 6)
        for case in matrix['cases']:
            profile = json.loads(profiles[case['profile']])
            self.assertEqual(profile['creator_version'], '2.4.9')
            self.assertEqual(profile['execution']['baseline_rate_per_second'], case['rate'])

    def test_project_versions_and_fires_reference_the_shared_controller(self):
        project = ROOT / 'cocos/creator2'
        self.assertEqual(json.loads((project / 'project.json').read_text())['version'], '2.4.9')
        expected_type = json.loads((ROOT / 'cocos/creator3/assets/Performance.scene').read_text())[3]['__type__']
        for name in ('Gameplay', 'Performance'):
            scene = json.loads((project / f'assets/{name}.fire').read_text())
            self.assertEqual(scene[3]['__type__'], expected_type)
            self.assertEqual(scene[1]['_name'], name)

    def test_android_integration_is_idempotent_and_retains_shared_launch_component(self):
        ns = '{http://schemas.android.com/apk/res/android}'
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            app = directory / 'app'
            app.mkdir()
            (directory / 'build.gradle').write_text("buildscript { repositories { google() } dependencies { classpath 'com.android.tools.build:gradle:4.2.2' } }\n")
            wrapper = directory / 'gradle/wrapper/gradle-wrapper.properties'
            wrapper.parent.mkdir(parents=True)
            wrapper.write_text('distributionUrl=https\\://services.gradle.org/distributions/gradle-6.7.1-all.zip\n')
            (app / 'build.gradle').write_text('/* COCOS_SDK_BEGIN */\n/* COCOS_SDK_END */\n')
            (app / 'AndroidManifest.xml').write_text('<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application><activity android:name="org.cocos2dx.javascript.AppActivity" /></application></manifest>')
            activity = app / 'src/org/cocos2dx/javascript/AppActivity.java'
            activity.parent.mkdir(parents=True)
            activity.write_text('public class AppActivity extends Cocos2dxActivity {\n'
                                '    protected void onCreate(Bundle savedInstanceState) {\n'
                                '        super.onCreate(savedInstanceState);\n'
                                '        SDKWrapper.getInstance().init(this);\n    }\n}\n')
            versions = creator2_native.native_versions()
            for _ in range(2):
                creator2_native.integrate_android(directory, 'fixture-build-id', versions)
            source = (app / 'src/com/ft/perftest/FTPerfHost.java').read_text()
            self.assertNotIn('com.cocos.lib', source)
            self.assertIn('Cocos2dxActivity.getContext()', source)
            self.assertIn('fixture-build-id', source)
            self.assertIn('.put("ft-plugin", "' + versions['android']['ft-plugin'] + '")', source)
            self.assertNotIn('VERSION_UNRECORDED', source)
            tree = ET.parse(app / 'AndroidManifest.xml')
            aliases = tree.findall('./application/activity-alias')
            self.assertEqual(len(aliases), 1)
            self.assertEqual(aliases[0].get(ns + 'name'), 'com.cocos.game.AppActivity')
            self.assertEqual(aliases[0].get(ns + 'targetActivity'), 'org.cocos2dx.javascript.AppActivity')
            gradle = (app / 'build.gradle').read_text()
            self.assertEqual(gradle.count('ft-diagnostics-api:'), 1)
            self.assertIn(versions['android']['ft-sdk'], gradle)
            self.assertEqual(gradle.count('sourceCompatibility JavaVersion.VERSION_1_8'), 1)
            self.assertEqual(gradle.count("apply plugin: 'ft-plugin'"), 1)
            self.assertEqual(gradle.count('autoUploadMap = false'), 1)
            self.assertNotIn('tracker.agent:ft-plugin:', gradle)
            root_gradle = (directory / 'build.gradle').read_text()
            self.assertIn('com.android.tools.build:gradle:7.4.2', root_gradle)
            self.assertEqual(root_gradle.count('tracker.plugin:ft-plugin:' + versions['android']['ft-plugin']), 1)
            self.assertEqual(root_gradle.count('https://mvnrepo.guance.com/repository/maven-releases'), 1)
            self.assertIn('gradle-7.6-all.zip', wrapper.read_text())
            self.assertEqual(root_gradle.count('com.android.tools:r8:8.3.37'), 1)
            self.assertLess(root_gradle.index('com.android.tools:r8'), root_gradle.index('com.android.tools.build:gradle'))
            activity_source = activity.read_text()
            self.assertEqual(activity_source.count('FLAG_KEEP_SCREEN_ON'), 1)
            self.assertLess(activity_source.index('super.onCreate('), activity_source.index('FLAG_KEEP_SCREEN_ON'))

    def test_creator3_android_integration_keeps_the_foreground_host_awake_after_reexport(self):
        original = ('public class AppActivity extends CocosActivity {\n'
                    '    protected void onCreate(Bundle savedInstanceState) {\n'
                    '        super.onCreate(savedInstanceState);\n'
                    '        SDKWrapper.shared().init(this);\n    }\n}\n')
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            app = directory / 'app'
            app.mkdir()
            project = directory / 'export/proj'
            project.mkdir(parents=True)
            root_template = "buildscript { repositories { google() } dependencies { classpath 'com.android.tools.build:gradle:8.10.1' } }\n"
            (project / 'build.gradle').write_text(root_template)
            (directory / 'build.gradle').write_text(root_template)
            (app / 'build.gradle').write_text('/* COCOS_SDK_BEGIN */\n/* COCOS_SDK_END */\n')
            (app / 'AndroidManifest.xml').write_text('<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application><activity android:name="com.cocos.game.AppActivity" /></application></manifest>')
            activity = app / 'src/com/cocos/game/AppActivity.java'
            activity.parent.mkdir(parents=True)
            for _ in range(2):
                # Creator may replace its generated Activity on every export.
                activity.write_text(original)
                (project / 'build.gradle').write_text(root_template)
                (app / 'build.gradle').write_text('/* COCOS_SDK_BEGIN */\n/* COCOS_SDK_END */\n')
                for _ in range(2):
                    with patch.object(sys, 'argv', ['integrate_native.py', 'android', str(directory),
                                                   '--build-root', str(project.parent)]):
                        integrate_native.main()
                activity_source = activity.read_text()
                self.assertEqual(activity_source.count('FLAG_KEEP_SCREEN_ON'), 1)
                self.assertLess(activity_source.index('super.onCreate('), activity_source.index('FLAG_KEEP_SCREEN_ON'))
                self.assertEqual((directory / 'build.gradle').read_text(), root_template)
                self.assertEqual((project / 'build.gradle').read_text().count('tracker.plugin:ft-plugin:'), 1)
                gradle = (app / 'build.gradle').read_text()
                self.assertEqual(gradle.count("apply plugin: 'ft-plugin'"), 1)
                self.assertEqual(gradle.count('autoUploadNativeDebugSymbol = false'), 1)
                self.assertNotIn('tracker.agent:ft-plugin:', gradle)
                versions = integrate_native.native_versions()['android']
                source = (app / 'src/com/ft/perftest/FTPerfHost.java').read_text()
                self.assertIn('.put("ft-plugin", "' + versions['ft-plugin'] + '")', source)
                self.assertNotIn('VERSION_UNRECORDED', source)

    def test_creator3_android_plugin_survives_reexport(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            app = directory / 'app'
            app.mkdir()
            project = directory / 'export/proj'
            project.mkdir(parents=True)
            root_template = "buildscript { repositories { google() } dependencies { classpath 'com.android.tools.build:gradle:8.10.1' } }\n"
            (directory / 'build.gradle').write_text(root_template)
            (app / 'AndroidManifest.xml').write_text('<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application><activity android:name="com.cocos.game.AppActivity" /></application></manifest>')
            activity = app / 'src/com/cocos/game/AppActivity.java'
            activity.parent.mkdir(parents=True)
            versions = integrate_native.native_versions()['android']
            for _ in range(2):
                (project / 'build.gradle').write_text(root_template)
                (app / 'build.gradle').write_text('/* COCOS_SDK_BEGIN */\n/* COCOS_SDK_END */\n')
                activity.write_text('class AppActivity {\n    void onCreate(Bundle state) {\n        super.onCreate(state);\n    }\n}\n')
                for _ in range(2):
                    with patch.object(sys, 'argv', ['integrate_native.py', 'android', str(directory),
                                                   '--build-root', str(project.parent)]):
                        integrate_native.main()
                self.assertEqual((directory / 'build.gradle').read_text(), root_template)
                self.assertEqual((project / 'build.gradle').read_text().count('tracker.plugin:ft-plugin:'), 1)
                gradle = (app / 'build.gradle').read_text()
                self.assertEqual(gradle.count("apply plugin: 'ft-plugin'"), 1)
                self.assertEqual(gradle.count('autoUploadNativeDebugSymbol = false'), 1)
                self.assertNotIn('tracker.agent:ft-plugin:', gradle)
                source = (app / 'src/com/ft/perftest/FTPerfHost.java').read_text()
                self.assertIn('.put("ft-plugin", "' + versions['ft-plugin'] + '")', source)
                self.assertNotIn('VERSION_UNRECORDED', source)

    def test_android_plugin_updates_existing_pin_and_rejects_incompatible_agp(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            app = project / 'app'
            app.mkdir()
            root = project / 'build.gradle'
            module = app / 'build.gradle'
            template = ("buildscript { repositories { google() } dependencies {\n"
                        "classpath 'com.android.tools.build:gradle:7.4.2'\n"
                        "classpath 'com.cloudcare.ft.mobile.sdk.tracker.plugin:ft-plugin:1.3.8'\n} }\n")
            root.write_text(template)
            module.write_text("apply plugin: 'com.android.application'\napply plugin: 'ft-plugin'\n")
            versions = integrate_native.native_versions()
            for _ in range(2):
                integrate_native.configure_android_plugin(project, app, versions)
            self.assertEqual(root.read_text().count('tracker.plugin:ft-plugin:'), 1)
            self.assertIn(versions['android']['ft-plugin'], root.read_text())
            self.assertEqual(module.read_text().count("apply plugin: 'ft-plugin'"), 1)
            self.assertEqual(module.read_text().count('FTExt {'), 1)
            before = module.read_text()
            root.write_text(template.replace('gradle:7.4.2', 'gradle:4.2.2'))
            with self.assertRaisesRegex(ValueError, 'requires Android Gradle Plugin'):
                integrate_native.configure_android_plugin(project, app, versions)
            self.assertEqual(module.read_text(), before)
            self.assertIn('gradle:4.2.2', root.read_text())

    def test_android_keep_screen_on_rejects_unknown_lifecycle_without_editing(self):
        with tempfile.TemporaryDirectory() as tmp:
            activity = Path(tmp) / 'AppActivity.java'
            for source in ('public class AppActivity {}\n',
                           '    super.onCreate(first);\n    super.onCreate(second);\n'):
                with self.subTest(source=source):
                    activity.write_text(source)
                    with self.assertRaisesRegex(ValueError, 'Expected one AppActivity'):
                        integrate_native.keep_android_screen_on(activity)
                    self.assertEqual(activity.read_text(), source)

    def test_native_stage_replaces_assets_but_preserves_compiler_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / 'workspace with spaces'
            exported = project / 'build/jsb-link'
            native = exported / 'frameworks/runtime-src/proj.android-studio'
            native.mkdir(parents=True)
            ios_pod = exported / 'frameworks/runtime-src/proj.ios_mac/Pods/SDK/source.m'
            ios_pod.parent.mkdir(parents=True)
            ios_pod.write_text('read-only iOS dependency')
            ios_pod.chmod(0o444)
            (exported / 'assets').mkdir()
            (exported / 'assets/old.json').write_text('{}')
            build = cocos_build.Creator2Build.__new__(cocos_build.Creator2Build)
            build.project, build.manifest = project, {}
            with patch('build.tempfile.gettempdir', return_value=str(root)), patch.object(build, 'save'):
                first = build.android_stage(exported, native)
                cache = first / '.cxx/cache.o'
                cache.parent.mkdir()
                cache.write_bytes(b'compiled')
                (exported / 'assets/old.json').unlink()
                (exported / 'assets/new.json').write_text('{}')
                second = build.android_stage(exported, native)
            self.assertEqual(first, second)
            self.assertEqual(cache.read_bytes(), b'compiled')
            stage = Path(build.manifest['native_work_directory'])
            self.assertFalse((stage / 'assets/old.json').exists())
            self.assertTrue((stage / 'assets/new.json').exists())
            self.assertFalse((stage / 'frameworks/runtime-src/proj.ios_mac').exists())
            self.assertEqual(ios_pod.read_text(), 'read-only iOS dependency')
            (stage / 'ft-perf-stage-owner.json').unlink()
            with patch('build.tempfile.gettempdir', return_value=str(root)), self.assertRaisesRegex(cocos_build.BuildError, 'ownership marker'):
                build.android_stage(exported, native)

    def test_generation_fails_closed_when_a_required_engine_binding_changes(self):
        controller = (prepare_creator2.SOURCE / 'PerfController.ts').read_text()
        with self.assertRaisesRegex(ValueError, 'binding changed'):
            prepare_creator2.adapt('PerfController', controller.replace('const canvas = this.canvas.addComponent(Canvas);', ''))

    def test_build_selection_keeps_existing_creator3_defaults(self):
        base = ['--platform', 'android', '--target', 'device']
        old = cocos_build.parse_args(base)
        new = cocos_build.parse_args([*base, '--creator-version', '2.4.9', '--jobs', '1'])
        self.assertEqual(old.creator_version, '3.8.8')
        self.assertEqual(old.android_ndk, '26.1.10909125')
        self.assertEqual(new.android_ndk, '22.1.7171670')
        self.assertIn('/2.4.9/', new.creator)

    def test_export_identity_tracks_scene_bindings_without_formatting_noise(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            for name in ('package-lock.json', 'tsconfig.json'):
                (project / name).write_text('{}')
            scripts = project / 'assets/scripts'
            scripts.mkdir(parents=True)
            binding = scripts / 'Controller.ts.meta'
            binding.write_text('{"uuid":"first"}')
            first = cocos_build.asset_identity({}, project)
            binding.write_text('{\n  "uuid": "first"\n}\n')
            self.assertEqual(cocos_build.asset_identity({}, project), first)
            binding.write_text('{"uuid":"another-component"}')
            self.assertNotEqual(cocos_build.asset_identity({}, project), first)

    def test_cocoapods_wrapper_preserves_its_gem_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gem_home = root / 'libexec'
            (gem_home / 'bin').mkdir(parents=True)
            interpreter = root / 'ruby'
            interpreter.write_text('# synthetic interpreter fixture\n')
            (gem_home / 'bin/pod').write_text(f'#!{interpreter}\n')
            wrapper = root / 'pod'
            wrapper.write_text(f'#!/bin/bash\nGEM_HOME="{gem_home}" exec "{gem_home}/bin/pod" "$@"\n')
            ruby, env = creator2_native.cocoapods_ruby(wrapper)
            self.assertEqual(ruby, str(interpreter))
            self.assertEqual(env['GEM_HOME'], str(gem_home))

    def test_bad_ndk_host_compiler_fails_before_gradle_or_downloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = Path(tmp)
            args = cocos_build.parse_args(['--creator-version', '2.4.9', '--platform', 'android', '--target', 'device'])
            host = 'darwin' if sys.platform == 'darwin' else 'linux' if sys.platform.startswith('linux') else 'windows'
            suffix = '.exe' if host == 'windows' else ''
            files = [sdk / 'platforms/android-35/android.jar', sdk / 'ndk/22.1.7171670/ndk-build',
                     sdk / 'build-tools/35.0.0/aapt2', sdk / f'ndk/22.1.7171670/toolchains/llvm/prebuilt/{host}-x86_64/bin/clang{suffix}']
            for path in files:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            build = cocos_build.Creator2Build.__new__(cocos_build.Creator2Build)
            build.args = args
            with patch.dict('os.environ', {'ANDROID_HOME': str(sdk)}), patch('build.subprocess.run', side_effect=OSError(86, 'Bad CPU type')):
                with self.assertRaisesRegex(cocos_build.BuildError, 'host compiler cannot execute'):
                    build.android_build2(sdk / 'unused-native-project')

    def test_creator2_facts_and_sections_share_single_matrix_and_word_models(self):
        from generate_report import generate
        from generate_matrix_report import summarize, render
        from generate_word_report import build_analysis
        from report_sections import SECTIONS
        from test_report_details import write_fixture
        with tempfile.TemporaryDirectory() as tmp:
            for variant in ('valid', 'pending', 'failed', 'missing_cpu'):
                with self.subTest(variant=variant):
                    path = write_fixture(Path(tmp), variant, scenario='sdk_light')
                    run = json.loads((path / 'run.json').read_text())
                    run.update(platform='cocos', creator_version='2.4.9')
                    run['config']['thread_count'] = 1
                    (path / 'run.json').write_text(json.dumps(run))
                    frame = {'run_id': variant, 'phase': 'measured', 'frame_count': 60,
                             'foreground_duration_ms': 1000, 'slow_frame_count': 0,
                             'active_nodes': 0, 'pool_miss_count': 0}
                    (path / 'frame_samples.jsonl').write_text(json.dumps(frame) + '\n')
                    if variant in ('pending', 'failed'):
                        (path / 'summary.json').write_text(json.dumps({'run_id': variant,
                            'status': 'upload_pending' if variant == 'pending' else 'failed',
                            'workload_status': 'completed' if variant == 'pending' else 'failed'}))
                    if variant == 'missing_cpu':
                        rows = [json.loads(line) for line in (path / 'resource_samples.jsonl').read_text().splitlines()]
                        for row in rows: row.pop('cpu_process_pct_total')
                        (path / 'resource_samples.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
                    original = (path / 'frame_samples.jsonl').read_bytes()
                    single, matrix, word = generate(path), summarize([path]), build_analysis([path])
                    row = (matrix['runs'] or matrix['excluded'])[0]
                    self.assertEqual(single['status_dimensions'], row['status_dimensions'])
                    self.assertEqual(matrix['runs'], word['runs'])
                    self.assertEqual(matrix['excluded'], word['excluded'])
                    if matrix['runs']:
                        self.assertEqual(row['metrics']['render_fps'], single['frame_statistics']['render_fps'])
                        self.assertEqual(row['metrics']['cpu_process_pct_total'], single['resource_statistics']['cpu_process_pct_total']['avg'])
                        self.assertEqual(row['metrics']['cocos_active_nodes_peak'], 0)
                        self.assertEqual(matrix['groups'][0]['conditions']['creator_version'], '2.4.9')
                    rendered_model = matrix if matrix['runs'] else summarize([Path(tmp) / 'valid', path])
                    for html in ((path / 'report.html').read_text(), render(rendered_model, [path])):
                        positions = [html.index(f'id="section-{key}"') for key, _, _ in SECTIONS]
                        self.assertEqual(positions, sorted(positions))
                        self.assertIn('N/A', html)
                    self.assertEqual((path / 'frame_samples.jsonl').read_bytes(), original)

    def test_reports_reject_creator3_as_creator2_sdk_overhead_baseline(self):
        from generate_report import comparison, load_run
        from generate_matrix_report import summarize
        from generate_word_report import build_analysis
        from test_report_details import write_fixture
        with tempfile.TemporaryDirectory() as tmp:
            baseline = write_fixture(Path(tmp), 'base')
            current = write_fixture(Path(tmp), 'sdk', scenario='sdk_light')
            for path, version in ((baseline, '3.8.8'), (current, '2.4.9')):
                run = json.loads((path / 'run.json').read_text())
                run.update(platform='cocos', creator_version=version)
                if path == current: run['baseline_run_id'] = baseline.name
                (path / 'run.json').write_text(json.dumps(run))
            single = comparison(load_run(current), load_run(baseline))
            self.assertFalse(single['eligible'])
            self.assertTrue(any('creator_version' in reason for reason in single['reasons']))
            matrix, word = summarize([baseline, current]), build_analysis([baseline, current])
            self.assertEqual(matrix['runs'], word['runs'])
            pair = next(row['pair'] for row in matrix['runs'] if row['run_id'] == 'sdk')
            self.assertFalse(pair['eligible'])
            self.assertTrue(any('creator_version' in reason for reason in pair['reasons']))


if __name__ == '__main__':
    unittest.main()
