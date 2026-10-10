"""SDK inventory presentation and version-preserving grouping regressions."""
import copy
import html
import importlib.util
import unittest

from generate_matrix_report import matrix_environment_cards, render, summarize
from generate_report import generate, table
from generate_word_report import build_analysis, render_docx
from report_presentation import sdk_versions_text
import test_matrix_report as fixtures


class SDKVersionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.MatrixReportTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def run_fixture(self, platform, **versions):
        return self.fixture.run_fixture(platform, changes=lambda run: run.update(
            platform=platform, **versions))

    def test_missing_versions_and_package_maps(self):
        self.assertEqual(sdk_versions_text({'platform': 'android', 'sdk_version': 'old'}),
                         'ft-sdk: old\nft-native: N/A\nft-session-replay: N/A')
        self.assertEqual(sdk_versions_text({}), 'N/A')
        self.assertEqual(sdk_versions_text({'platform': 'ios', 'sdk_version': 'unified',
                                           'session_replay_version': 'unified',
                                           'diagnostics_version': 'unified'}), 'GuanceSDK: unified')
        value = sdk_versions_text({'platform': 'android', 'sdk_version': 'legacy',
                                  'sdk_versions': {'ft-sdk': 'recorded', 'extra-sdk': 'extra'}})
        self.assertIn('ft-sdk: recorded', value)
        self.assertNotIn('legacy', value)
        self.assertIn('extra-sdk: extra', value)
        escaped = table([{'sdk_versions': 'ft-sdk: <script>\nft-native: 1&2'}],
                        [('sdk_versions', 'SDK versions')])
        self.assertIn('ft-sdk: &lt;script&gt;<br>ft-native: 1&amp;2', escaped)

    def cases(self):
        return [
            ('android', {'sdk_version': 'agent-1', 'native_version': 'native-2',
                         'session_replay_version': 'replay-3', 'diagnostics_version': 'diag-4',
                         'plugin_version': 'plugin-5'},
             ['ft-sdk: agent-1', 'ft-native: native-2', 'ft-session-replay: replay-3',
              'ft-diagnostics: diag-4', 'ft-plugin: plugin-5']),
            ('ios', {'sdk_version': 'unified-4', 'session_replay_version': 'unified-4',
                     'diagnostics_version': 'unified-4'}, ['GuanceSDK: unified-4']),
            ('cocos', {'native_platform': 'android', 'creator_version': '2.4.9',
                       'sdk_versions': {'@cloudcare/cocos-sdk': 'wrapper-7',
                                        '@cloudcare/cocos-session-replay': 'wrapper-8'},
                       'native_sdk_versions': {'ft-sdk': 'agent-9', 'ft-native': 'native-10',
                                               'ft-session-replay': 'replay-11', 'extra-sdk': 'extra-12',
                                               'ft-plugin': 'plugin-13'}},
             ['@cloudcare/cocos-sdk: wrapper-7', '@cloudcare/cocos-session-replay: wrapper-8',
              'android / ft-sdk: agent-9', 'android / ft-native: native-10',
              'android / ft-session-replay: replay-11', 'android / extra-sdk: extra-12',
              'android / ft-plugin: plugin-13']),
        ]

    def test_single_and_matrix_environment_versions_in_both_languages(self):
        for platform, versions, expected in self.cases():
            path = self.run_fixture(platform, **versions)
            for lang in ('en', 'zh'):
                with self.subTest(platform=platform, lang=lang):
                    generate(path, lang=lang)
                    single = (path / 'report.html').read_text()
                    matrix = render(summarize([path]), lang=lang)
                    for document in (single, matrix):
                        environment = document.split('id="section-environment"', 1)[1].split('</section>', 1)[0]
                        for label in expected:
                            self.assertIn(html.escape(label), environment)
                        if platform == 'ios':
                            self.assertNotIn('GuanceSDK/', environment)
                        else:
                            self.assertIn('<br>', environment)
                    if platform == 'cocos':
                        environment = matrix.split('id="section-environment"', 1)[1].split('</section>', 1)[0]
                        self.assertIn('Cocos Creator: 2.4.9', environment)

    def test_creator_versions_keep_displayed_environment_cards_separate(self):
        groups = [{'conditions': {'platform': 'cocos', 'native_platform': 'android',
                                 'scenario': 'sdk_light', 'creator_version': version,
                                 'build_identity': 'fixture-build'}}
                  for version in ('2.4.9', '3.8.8', '2.4.9')]
        original = copy.deepcopy(groups)
        cards = matrix_environment_cards(groups)
        self.assertEqual(len(cards), 2)
        self.assertIn('Cocos Creator: 2.4.9', cards[0])
        self.assertIn('C1 sdk_light / C3 sdk_light', cards[0])
        self.assertIn('Cocos Creator: 3.8.8', cards[1])
        self.assertEqual(groups, original)

    def test_component_versions_keep_repetitions_separate(self):
        for platform, key in (('android', 'native_version'), ('ios', 'diagnostics_version')):
            paths = [self.fixture.run_fixture(f'{platform}-{version}', changes=lambda run, v=version: run.update(
                platform=platform, **{key: v})) for version in ('one', 'two')]
            summary = summarize(paths)
            self.assertEqual(len(summary['groups']), 2)
            self.assertEqual({g['conditions'][key] for g in summary['groups']}, {'one', 'two'})

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx unavailable')
    def test_word_versions_match_html_inventory(self):
        from docx import Document
        for platform, versions, expected in self.cases():
            path = self.run_fixture(platform, **versions)
            analysis = build_analysis([path])
            for lang in ('en', 'zh'):
                with self.subTest(platform=platform, lang=lang):
                    output = self.fixture.root / f'{platform}-{lang}.docx'
                    render_docx(analysis, output, lang=lang)
                    paragraphs = '\n'.join(p.text for p in Document(output).paragraphs)
                    for label in expected:
                        self.assertIn(label, paragraphs)
                    if platform == 'cocos':
                        self.assertIn('Cocos Creator: 2.4.9', paragraphs)
                    if platform == 'ios':
                        self.assertNotIn('GuanceSDK/', paragraphs)


if __name__ == '__main__':
    unittest.main()
