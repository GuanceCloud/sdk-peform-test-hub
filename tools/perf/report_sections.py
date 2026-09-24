"""Canonical section order and empty-state language for performance reports."""
import html
import json
from pathlib import Path

_catalog = json.loads((Path(__file__).parent / 'report_assets/sections.json').read_text())
SECTIONS = tuple((row['key'], row['en'], row['zh']) for row in _catalog)
if len(SECTIONS) != 8 or len({key for key, _, _ in SECTIONS}) != len(SECTIONS):
    raise ValueError('Shared report section catalog must contain eight unique sections')


def assemble_sections(groups, lang='en'):
    if lang not in ('en', 'zh'):
        raise ValueError('Language must be en or zh')
    unexpected = set(groups).difference(key for key, _, _ in SECTIONS)
    if unexpected:
        raise ValueError('Unknown report section: ' + ', '.join(sorted(unexpected)))
    output = []
    for key, en, zh in SECTIONS:
        title = zh if lang == 'zh' else en
        content = list(groups.get(key, ()))
        if not content:
            content = ['<p class="muted">' + ('N/A — 没有适用或可验证的数据。' if lang == 'zh'
                                             else 'N/A — no applicable or verified data.') + '</p>']
        output.append(f'<section class="report-section" id="section-{key}"><h2>{html.escape(title)}</h2>'
                      + '\n'.join(content) + '</section>')
    return output
