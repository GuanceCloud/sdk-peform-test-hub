import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'ios/tools'))
import export_latest as latest

FIRST = '1700000000000-11111111-1111-1111-1111-111111111111'
LAST = '1700000001000-comparison-22222222-2222-2222-2222-222222222222'


class LatestExportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.history = self.root / 'history'
        self.history.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def run_data(self, name, status='completed', parent=None):
        directory = (parent or self.history) / name
        directory.mkdir(parents=True)
        (directory / 'run.json').write_text(json.dumps({'run_id': name, 'platform': 'ios'}))
        (directory / 'summary.json').write_text(json.dumps({'run_id': name, 'status': status}))
        return directory

    def test_latest_includes_comparisons_and_specific_id_override(self):
        first = self.run_data(FIRST)
        last = self.run_data(LAST)
        (self.history / 'unrelated').mkdir()
        self.assertEqual(latest.select_run(self.history), last)
        self.assertEqual(latest.select_run(self.history, FIRST), first)

    def test_active_latest_does_not_fall_back_to_old_completed_result(self):
        self.run_data(FIRST)
        self.run_data(LAST, 'running')
        with self.assertRaisesRegex(latest.DeviceError, 'still running'):
            latest.select_run(self.history)

    def test_empty_history_invalid_id_and_identity_mismatch(self):
        with self.assertRaises(latest.DeviceError): latest.select_run(self.history)
        with self.assertRaises(latest.DeviceError): latest.select_run(self.history, '../outside')
        directory = self.run_data(FIRST)
        (directory / 'summary.json').write_text(json.dumps({'run_id': LAST, 'status': 'completed'}))
        with self.assertRaisesRegex(latest.DeviceError, 'identity'): latest.select_run(self.history)

    def test_copy_is_immutable_and_repeat_does_not_overwrite_different_evidence(self):
        source = self.run_data(FIRST)
        destination = self.root / 'export/raw'
        original = latest.snapshot(source, destination)
        self.assertEqual(latest.snapshot(source, destination), original)
        (source / 'extra.json').write_text('{}')
        with self.assertRaisesRegex(latest.DeviceError, 'differs'): latest.snapshot(source, destination)
        self.assertFalse((destination / 'extra.json').exists())

    def test_source_change_during_copy_is_not_published(self):
        source = self.run_data(FIRST)
        copy = shutil.copytree
        def changing_copy(*args, **kwargs):
            value = copy(*args, **kwargs)
            (source / 'late.json').write_text('{}')
            return value
        destination = self.root / 'export/raw'
        with patch.object(latest.shutil, 'copytree', side_effect=changing_copy):
            with self.assertRaisesRegex(latest.DeviceError, 'changed'): latest.snapshot(source, destination)
        self.assertFalse(destination.exists())

    def test_symlinks_and_comparison_path_traversal_are_rejected(self):
        source = self.run_data(LAST)
        (source / 'escape').symlink_to(self.root / 'outside')
        with self.assertRaisesRegex(latest.DeviceError, 'symbolic'): latest.snapshot(source, self.root / 'out/raw')
        (source / 'escape').unlink()
        (source / 'comparison.json').write_text(json.dumps({'run_id': LAST, 'cases': [{'run_id': FIRST, 'path': '../' + FIRST}]}))
        with self.assertRaisesRegex(latest.DeviceError, 'case path'): latest.validate_run(source)

    def test_comparison_with_active_nested_case_is_rejected(self):
        source = self.run_data(LAST)
        self.run_data(FIRST, 'running', source / 'runs')
        (source / 'comparison.json').write_text(json.dumps({'run_id': LAST, 'cases': [{'run_id': FIRST, 'path': 'runs/' + FIRST}]}))
        with self.assertRaisesRegex(latest.DeviceError, 'still running'): latest.validate_run(source)

    def test_physical_copy_supports_both_known_directory_layouts(self):
        self.run_data(FIRST)
        self.assertEqual(latest.copied_history(self.history), self.history)
        download = self.root / 'download'
        target = download / 'ft-perf'
        target.mkdir(parents=True)
        self.run_data(FIRST, parent=target)
        self.assertEqual(latest.copied_history(download), target)

    def test_simulator_selection_never_starts_a_device_and_rejects_ambiguity(self):
        devices = {'devices': {'runtime': [{'udid': 'one', 'state': 'Booted', 'isAvailable': True}, {'udid': 'two', 'state': 'Booted', 'isAvailable': True}]}}
        with patch.object(latest, 'command', side_effect=[json.dumps(devices)]):
            with self.assertRaisesRegex(latest.DeviceError, 'exactly one'): latest.simulator_history()
        with patch.object(latest, 'command', side_effect=[json.dumps(devices), '/app-container']) as command:
            identifier, history = latest.simulator_history('two')
            self.assertEqual(identifier, 'two')
            self.assertEqual(history, Path('/app-container') / latest.HISTORY)
            self.assertEqual(command.call_count, 2)


if __name__ == '__main__':
    unittest.main()
