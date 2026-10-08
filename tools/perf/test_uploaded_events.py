"""SDK upload record counts: evidence failures and shared presentation parity."""
import importlib.util
import json
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from portable_report_core import uploaded_events
from generate_report import generate, load_run
from generate_matrix_report import summarize, render
from test_report_details import write_fixture

ROOT = Path(__file__).resolve().parents[2]


def fixture(platform='ios'):
    run = dict(run_id='upload-fixture', platform=platform, scenario='sdk_light',
               sdk_version='1.6.8-alpha.8' if platform == 'ios' else '1.7.6-alpha08')
    events, counters = [], {}
    for channel, count in [('log', 2), ('rum', 3), ('replay', 99)]:
        for kind in ('batch', 'upload_start', 'upload_end'):
            row = dict(schema_version=1, session_id='session', event_type=kind,
                       channel=channel, time_ms=len(events)+100)
            if kind == 'batch':
                row['count'] = count
            else:
                row['attempt_id'] = channel + '-attempt'
            if kind == 'upload_end':
                row.update(outcome='success', status_code=200, transport_error=False)
            events.append(row)
        counters.update({channel+'.batch.count': count, channel+'.batch.observations': 1,
                         channel+'.upload_end.observations': 1, channel+'.upload_end.success': 1})
    envelope = dict(schema_version=1, run_id=run['run_id'], summary=dict(
        schema_version=1, session_id='session', platform=platform, state='stopped',
        started_ms=100, updated_ms=200, incomplete=False, omitted_records=0,
        pending_records=0, in_flight_uploads=0, records=len(events), counters=counters))
    return dict(run=run, envelope=envelope, events=events, complete_case_count=1)


class UploadedEventTests(unittest.TestCase):
    def test_cocos_counts_require_supported_native_sdk_and_matching_collector_identity(self):
        for platform in ('android', 'ios'):
            data = fixture(platform)
            native_version = data['run']['sdk_version']
            data['run'].update(platform='cocos', framework='cocos', native_platform=platform,
                               sdk_version='0.1.0-alpha.7', native_sdk_versions={'sdk': native_version})
            with self.subTest(platform=platform):
                result = uploaded_events(**data)
                self.assertEqual(result['value'], 5)
                self.assertEqual(result['sdk_identity'], {'platform': platform, 'version': native_version})
                for mismatch in ({'native_platform': 'unknown'}, {'native_sdk_versions': {}},
                                 {'native_sdk_versions': {'sdk': 'future'}}, {'framework': 'unity'}):
                    variant = {**data, 'run': {**data['run'], **mismatch}}
                    self.assertIsNone(uploaded_events(**variant)['value'])
                data['envelope']['summary']['platform'] = 'cocos'
                self.assertIsNone(uploaded_events(**data)['value'])

    def test_ios_alpha9_preserves_serial_batch_counts_and_rejects_unknown_versions(self):
        for version, expected in [('1.6.8-alpha.8', 5), ('1.6.8-alpha.9', 5), ('1.6.8-alpha.10', None)]:
            data = fixture('ios')
            data['run']['sdk_version'] = version
            with self.subTest(version=version):
                self.assertEqual(uploaded_events(**data)['value'], expected)

    def test_repeated_count_median_preserves_fractional_values(self):
        from report_details import uploaded_event_cells
        value, _ = uploaded_event_cells(dict(median=5.5, min=5, max=6, count=2), {})
        self.assertEqual(value, '5.5 (5–6; n=2)')

    def test_native_channels_exclude_replay_and_preserve_whole_session_scope(self):
        for platform in ('android', 'ios'):
            result = uploaded_events(**fixture(platform))
            self.assertEqual(result['value'], 5)
            self.assertEqual(result['phase'], 'whole_session')
            self.assertEqual(result['channels']['log']['successful_requests'], 1)
            self.assertNotIn('replay', result['channels'])

    def test_failed_discarded_retried_or_concurrent_uploads_are_not_counted(self):
        variations = []
        v = fixture(); v['events'][2].update(status_code=400, outcome='failure'); variations.append(v)
        v = fixture(); v['events'][2].update(status_code=400); variations.append(v)
        v = fixture(); v['events'][2]['transport_error'] = True; variations.append(v)
        v = fixture(); v['events'][2]['attempt_id'] = 'wrong'; variations.append(v)
        v = fixture(); v['events'][1]['event_type'] = 'retry'; variations.append(v)
        v = fixture(); v['events'][1]['event_type'] = 'discard'; variations.append(v)
        v = fixture(); v['events'][1].update(event_type='batch', count=2); variations.append(v)
        v = fixture(); v['events'][4]['attempt_id'] = 'log-attempt'; variations.append(v)
        for value in variations:
            with self.subTest(value=value['events'][:5]):
                result = uploaded_events(**value)
                self.assertIsNone(result['value'])
                self.assertTrue(result['reason'])

    def test_identity_coverage_counter_and_time_guards(self):
        variations = []
        for key, value in [('records', 10), ('omitted_records', 1), ('incomplete', True),
                           ('pending_records', 1), ('in_flight_uploads', 1), ('state', 'active'),
                           ('started_ms', None), ('updated_ms', 105), ('session_id', 'other')]:
            v = fixture(); v['envelope']['summary'][key] = value; variations.append(v)
        v = fixture(); v['envelope']['run_id'] = 'other'; variations.append(v)
        v = fixture(); v['events'][0]['count'] = True; variations.append(v)
        v = fixture(); v['events'][1]['time_ms'] = 99; variations.append(v)
        v = fixture(); v['envelope']['summary']['counters']['log.batch.count'] = 99; variations.append(v)
        v = fixture(); v['run']['sdk_version'] = 'future'; variations.append(v)
        v = fixture(); v['complete_case_count'] = 2; variations.append(v)
        for value in variations:
            with self.subTest(value=value):
                self.assertIsNone(uploaded_events(**value)['value'])

    def test_no_upload_is_zero_only_for_a_complete_empty_stream(self):
        v = fixture(); v['events'] = []
        v['envelope']['summary'].update(records=0, counters={})
        self.assertEqual(uploaded_events(**v)['value'], 0)
        v['envelope'] = {}
        self.assertIsNone(uploaded_events(**v)['value'])

    def test_baseline_and_legacy_scopes_are_explicit(self):
        v = fixture(); v['run']['scenario'] = 'baseline'; v['envelope'] = {}; v['events'] = []
        self.assertEqual(uploaded_events(**v)['status'], 'not_required')
        self.assertIsNone(uploaded_events(**v)['value'])
        v['run']['scenario'] = 'sdk_light'; v['legacy_count'] = 17
        result = uploaded_events(**v)
        self.assertEqual(result['value'], 17)
        self.assertEqual(result['scope'], 'legacy_recorded_scope_unverified')

    def test_single_matrix_and_word_analysis_share_counts_and_keep_raw_input(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for platform, framework in (('android', 'native'), ('ios', 'native'),
                                        ('android', 'cocos'), ('ios', 'cocos')):
                identifier = platform + '-' + framework
                path = write_fixture(root, identifier, scenario='sdk_light')
                v = fixture(platform)
                run = json.loads((path/'run.json').read_text())
                run.update(v['run'], run_id=identifier, native_platform=platform)
                if framework == 'cocos':
                    run.update(platform='cocos', framework='cocos', sdk_version='0.1.0-alpha.7',
                               native_sdk_versions={'sdk': v['run']['sdk_version']})
                run['config'].update(scenario='sdk_light', light_rate_per_second=20)
                (path/'run.json').write_text(json.dumps(run))
                v['envelope']['run_id'] = identifier
                (path/'sdk_diagnostics.json').write_text(json.dumps(v['envelope']))
                (path/'sdk-diagnostics').mkdir()
                (path/'sdk-diagnostics/events.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in v['events']))
                original = (path/'stress.jsonl').read_bytes()
                self.assertEqual(load_run(path)['uploaded_events']['value'], 5)
                generate(path, lang='zh')
                summary = summarize([path])
                self.assertEqual(summary['groups'][0]['metrics']['uploaded_count']['median'], 5)
                for html in ((path/'report.html').read_text(), render(summary, [path], lang='zh')):
                    tables = [table for table in re.findall(r'<table\b.*?</table>',
                              html.split('<script', 1)[0], re.S) if '诊断全程' in table]
                    self.assertEqual(len(tables), 1)
                    table = tables[0]
                    self.assertIn('诊断全程', table)
                    self.assertNotIn('进程 RX 累计计数', table)
                    self.assertIn('>5', table)
                if importlib.util.find_spec('docx'):
                    from generate_word_report import build_analysis
                    self.assertEqual(build_analysis([path])['runs'][0]['metrics']['uploaded_count'], 5)
                self.assertEqual((path/'stress.jsonl').read_bytes(), original)


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('xcrun'), 'macOS JavaScriptCore required')
class NativeUploadedEventParityTests(unittest.TestCase):
    def test_objc_bridge_uses_identical_core_for_success_and_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            main = root/'main.m'
            main.write_text('''#import "PerfReportCore.h"
int main(int argc, const char **argv) { @autoreleasepool {
  NSData *data = [NSData dataWithContentsOfFile:@(argv[1])];
  NSDictionary *input = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
  NSError *error = nil;
  NSDictionary *answer = [PerfReportCore uploadedEvents:input error:&error];
  if (!answer) { fprintf(stderr, "%s", error.description.UTF8String); return 1; }
  NSData *json = [NSJSONSerialization dataWithJSONObject:answer options:0 error:nil];
  fwrite(json.bytes, 1, json.length, stdout); return 0;
} }
''')
            sources = ROOT/'ios/FTPerfTestApp/Sources'
            binary = root/'count'
            compiled = subprocess.run(['xcrun', '--sdk', 'macosx', 'clang', '-fobjc-arc', '-fblocks',
                '-framework', 'Foundation', '-framework', 'JavaScriptCore', '-I', str(sources),
                str(main), str(sources/'PerfReportCore.m'), '-o', str(binary)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(compiled.returncode, 0, compiled.stderr[-4000:])
            shutil.copy2(ROOT/'tools/perf/report_core.js', root/'report_core.js')
            values = [fixture('ios'), fixture('android')]
            failed = fixture(); failed['events'][2].update(status_code=400, outcome='failure'); values.append(failed)
            for value in values:
                expected = uploaded_events(**value)
                payload = dict(value)
                (root/'input.json').write_text(json.dumps(payload))
                executed = subprocess.run([str(binary), str(root/'input.json')], capture_output=True, text=True, timeout=15)
                self.assertEqual(executed.returncode, 0, executed.stderr[-4000:])
                self.assertEqual(json.loads(executed.stdout), expected)


if __name__ == '__main__':
    unittest.main()
