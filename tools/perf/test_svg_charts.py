"""Cartesian layout regressions, including preserved Cocos presentation."""
import copy
import re
import unittest
import xml.etree.ElementTree as ET
from report_assets.svg_charts import build_grouped_bar_chart, build_traffic_chart, cocos_bar_layout, comparison_bar_groups


def large_panels(markup):
    """Select one responsive representation, avoiding hidden duplicate SVGs."""
    return ''.join(re.findall(r'<div class="bar-panels bar-panels-large">(.*?)</div>\s*<div class="bar-panels bar-panels-medium">', markup, re.S))


class BarLayoutTests(unittest.TestCase):
    def test_responsive_rows_preserve_baseline_families_and_share_one_scale(self):
        labels = ['C1 baseline', 'C3 sdk_light', 'C4 sdk_light', 'C2 baseline', 'C5 sdk_medium']
        families = dict(zip(labels, ['C1 baseline'] * 3 + ['C2 baseline'] * 2))
        series = [
            {'label': 'Total', 'color': '#64748b', 'values': [178470, 1580000, 479550, 2940000, 5910000]},
            {'label': 'Delta', 'color': '#ea580c', 'values': [None, 1400000, 301080, None, 2960000],
             'signed': True, 'not_applicable': [True, False, False, True, False]},
            {'label': 'RUM', 'color': '#0891b2', 'values': [None, 220030, 212090, None, 1190000],
             'not_applicable': [True, False, False, True, False]},
            {'label': 'Log', 'color': '#059669', 'values': [None, 28570, 27870, None, 23340],
             'not_applicable': [True, False, False, True, False]},
            {'label': 'Replay', 'color': '#7c3aed', 'values': [None, 1060000, None, None, 1060000],
             'not_applicable': [True, False, False, True, False]},
        ]
        from report_presentation import traffic_byte_label
        original = copy.deepcopy((families, series))
        with comparison_bar_groups(families):
            output = build_traffic_chart('Traffic', labels, series, traffic_byte_label, 'note', 'Bytes')
        scales = set()
        for layout in ('large', 'medium', 'compact', 'small'):
            block = re.split(r'<div class="bar-panels bar-panels-(?:large|medium|compact|small)">', output)
            block = block[('large', 'medium', 'compact', 'small').index(layout) + 1]
            sections = re.split(r'<div class="bar-comparison-group" data-comparison-group="([^"]*)">', block)
            self.assertEqual(sections[1::2], ['C1 baseline', 'C2 baseline'])
            for family, content, expected in zip(sections[1::2], sections[2::2], (labels[:3], labels[3:])):
                svgs = [ET.fromstring(svg) for svg in re.findall(r'<svg.*?</svg>', content, re.S)]
                cases = [rect.attrib['data-case'] for svg in svgs for rect in svg.findall('rect')]
                self.assertEqual(list(dict.fromkeys(cases)), expected)
                for svg in svgs:
                    self.assertTrue(all(families[rect.attrib['data-case']] == family for rect in svg.findall('rect')))
                    scales.add((svg.attrib['data-y-min'], svg.attrib['data-y-max']))
        desktop = [ET.fromstring(svg) for svg in re.findall(r'<svg.*?</svg>', large_panels(output), re.S)]
        self.assertEqual([list(dict.fromkeys(rect.attrib['data-case'] for rect in svg.findall('rect')))
                          for svg in desktop], [labels[:3], labels[3:]])
        self.assertEqual(len(scales), 1)
        self.assertEqual((families, series), original)
        # Context is scoped to one report; independent charts retain their layout.
        plain = build_traffic_chart('Traffic', labels, series, traffic_byte_label, 'note', 'Bytes')
        self.assertNotIn('data-comparison-group=', plain)

    def test_replay_comparison_stays_in_one_plot_at_every_width(self):
        labels = ['C1 baseline', 'C2 sdk_light', 'C3 sdk_light']
        output = build_grouped_bar_chart('Bandwidth', labels, [
            {'label': 'Mean', 'color': '#0891b2', 'values': [3037.49, 3571.11, 5552.98]},
            {'label': 'Peak', 'color': '#be123c', 'values': [20007, 18122, 23249]}],
            lambda value: f'{value / 1000:.2f} KB/s', show_missing=True, wide=True)
        for layout in ('large', 'medium', 'compact', 'small'):
            block = output.split(f'bar-panels-{layout}">', 1)[1].split('</div>\n</div>', 1)[0]
            svgs = re.findall(r'<svg.*?</svg>', block, re.S)
            self.assertEqual(len(svgs), 1, layout)
            svg = ET.fromstring(svgs[0])
            self.assertEqual([rect.attrib['data-case'] for rect in svg.findall('rect')],
                             [label for label in labels for _ in range(2)])
            self.assertEqual(len([text for text in svg.findall('text')
                                  if text.attrib.get('class') == 'bar-caption']), 6)
            if layout == 'small':
                self.assertIn('>C3</text>', svgs[0])
                self.assertIn('>sdk_light</text>', svgs[0])

    def test_sparse_cards_can_share_a_row_but_dense_comparisons_need_full_width(self):
        def chart(groups, channels=2, formatter=lambda value: f'{value:.2f}'):
            return build_grouped_bar_chart('Comparison', [f'C{i} sdk_light' for i in range(groups)],
                [{'label': f'Channel {i}', 'color': '#2563eb', 'values': [100]*groups}
                 for i in range(channels)], formatter, show_missing=True, wide=True)
        self.assertIn('chart-card-compact', chart(2))
        self.assertIn('chart-card-compact', chart(3, channels=1))
        self.assertIn('chart-card-wide', chart(4, channels=1))
        self.assertIn('chart-card-wide', chart(2, channels=5, formatter=lambda value: f'{value:.2f} KB/s'))
        self.assertIn('bar-panels-compact', chart(2))

    def test_every_case_is_retained_in_each_layout_with_one_shared_scale(self):
        labels = [f'C{i} sdk_light' for i in range(1,13)]
        series = [{'label':'CPU','color':'#2563eb','values':list(range(12))}]
        original=copy.deepcopy(series)
        output=build_grouped_bar_chart('CPU',labels,series,lambda value:f'{value:.2f}%')
        self.assertNotIn('min-width:',output)
        self.assertIn('data-bar-chart',output)
        scales=set()
        for layout in ('large','medium','compact','small'):
            block=output.split(f'bar-panels-{layout}">',1)[1].split('</div>\n</div>',1)[0]
            svgs=[ET.fromstring(s) for s in re.findall(r'<svg.*?</svg>',block,re.S)]
            values=[rect.attrib['data-value'] for svg in svgs for rect in svg.findall('rect')]
            self.assertEqual(values,[str(i) for i in range(12)])
            scales.update((svg.attrib['data-y-min'],svg.attrib['data-y-max']) for svg in svgs)
            for svg in svgs:
                self.assertLessEqual(float(svg.attrib['viewBox'].split()[2]),1100)
                self.assertGreaterEqual(len(svg.findall('line')),4)
        self.assertEqual(len(scales),1)
        self.assertEqual(series,original)

    def test_signed_zero_missing_and_inapplicable_channels_are_not_conflated(self):
        series=[{'label':'Total','color':'#64748b','values':[0,100]},
                {'label':'Delta','color':'#ea580c','values':[None,-10],'signed':True,'not_applicable':[True,False]},
                {'label':'Replay','color':'#7c3aed','values':[None,None],'not_applicable':[True,False]}]
        output=build_traffic_chart('Traffic',['baseline','sdk'],series,lambda v:f'{v:.2f} B','note','B')
        svg=ET.fromstring(re.search(r'<svg.*?</svg>',large_panels(output),re.S).group())
        bars=svg.findall('rect')
        self.assertEqual([(r.attrib['data-case'],r.attrib['data-series'],r.attrib['data-value']) for r in bars],
                         [('baseline','Total','0'),('sdk','Total','100'),('sdk','Delta','-10')])
        self.assertLess(float(svg.attrib['data-y-min']),0)
        self.assertEqual(sum(t.text=='N/A' for t in svg.findall('text')),1)

    def test_missing_cases_keep_axis_slots_without_zero_bars(self):
        output=build_grouped_bar_chart('Memory',['C1','C2'],[{'label':'PSS','color':'#2563eb','values':[None,None]}],
                                       lambda v:f'{v:.2f} MiB',show_missing=True,empty_axes=True)
        panel=large_panels(output)
        self.assertNotIn('<rect',panel)
        self.assertEqual(panel.count('>N/A</text>'),2)
        self.assertIn('>C1</text>',panel)
        self.assertIn('>C2</text>',panel)

    def test_caption_boxes_stay_inside_the_svg_and_do_not_overlap(self):
        output=build_grouped_bar_chart('Dense',['C1'],[
            {'label':f'Channel {i}','color':'#2563eb','values':[100+i*.001],
             'annotations':['Δ +123.45 MiB']} for i in range(5)],lambda v:f'{v:.2f} KB/s',show_missing=True)
        for raw in re.findall(r'<svg.*?</svg>',output,re.S):
            svg=ET.fromstring(raw)
            width,height=map(float,svg.attrib['viewBox'].split()[2:])
            captions=[t for t in svg.findall('text') if t.attrib.get('class')=='bar-caption']
            boxes=[]
            for text in captions:
                x,y,size=map(float,(text.attrib['x'],text.attrib['y'],text.attrib['font-size']))
                extent=sum(size if ord(c)>255 else size*.56 for c in text.text)
                box=(x-extent/2,y-size,x+extent/2,y+3)
                self.assertGreaterEqual(box[0],0)
                self.assertLessEqual(box[2],width)
                self.assertGreaterEqual(box[1],0)
                self.assertLessEqual(box[3],height)
                self.assertFalse(any(box[0]<p[2] and box[2]>p[0] and box[1]<p[3] and box[3]>p[1] for p in boxes))
                boxes.append(box)

    def test_cocos_retains_existing_geometry_and_context_resets(self):
        args=('Traffic',[f'C{i}' for i in range(6)],[{'label':'RUM','color':'#0891b2','values':[100]*6}],lambda v:f'{v:.2f} B')
        with cocos_bar_layout():
            legacy=build_grouped_bar_chart(*args,show_missing=True)
        adaptive=build_grouped_bar_chart(*args,show_missing=True)
        self.assertIn('min-width:',legacy)
        self.assertNotIn('data-bar-chart',legacy)
        self.assertNotIn('min-width:',adaptive)
        self.assertIn('data-bar-chart',adaptive)
