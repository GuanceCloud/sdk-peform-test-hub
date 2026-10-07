"""Verified review annotations; never alter measured facts or acceptance gates."""
import copy
import hashlib
import html
import json
from pathlib import Path
import re

from report_sections import SECTIONS

def review_text(value, lang='en'):
    return value[lang] if isinstance(value, dict) else value

def _label(value):
    if isinstance(value, str) and len(value) <= 4096:
        return
    if isinstance(value, dict) and set(value) == {'en', 'zh'}:
        if all(isinstance(v, str) and len(v) <= 4096 for v in value.values()):
            return
    raise ValueError('Review labels must be text or an en/zh text pair')

def attach_review_context(summary, path=None):
    if path is None:
        return summary
    path = Path(path)
    raw = path.read_bytes()
    if len(raw) > 262144:
        raise ValueError('Review context exceeds 256 KiB')
    context = json.loads(raw)
    if not isinstance(context, dict) or set(context) != {'schema_version', 'report_run_ids', 'sources', 'blocks'} or context['schema_version'] != 1:
        raise ValueError('Review context must use the schema_version 1 contract')
    identifiers = context['report_run_ids']
    if not isinstance(identifiers, list) or not identifiers or any(not isinstance(x, str) for x in identifiers) or len(set(identifiers)) != len(identifiers):
        raise ValueError('Review report_run_ids must be unique strings')
    expected = {r['run_id'] for key in ('runs', 'excluded') for r in summary.get(key, []) if r.get('run_id')}
    if set(identifiers) != expected:
        raise ValueError('Review context belongs to different report run IDs')
    sources = context['sources']
    if not isinstance(sources, list) or not sources or len(sources) > 64:
        raise ValueError('Review requires 1–64 source identities')
    seen = set()
    for source in sources:
        if not isinstance(source, dict) or set(source) != {'source_id', 'path', 'sha256'}:
            raise ValueError('Review sources require source_id, path and sha256')
        if not isinstance(source['source_id'], str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', source['source_id']) or source['source_id'] in seen:
            raise ValueError('Review source IDs must be unique safe identifiers')
        seen.add(source['source_id'])
        if not isinstance(source['path'], str) or not source['path'] or not isinstance(source['sha256'], str) or not re.fullmatch(r'[a-f0-9]{64}', source['sha256']):
            raise ValueError('Review source path/hash is invalid')
        source_path = Path(source['path'])
        if not source_path.is_absolute():
            source_path = path.parent / source_path
        with source_path.open('rb') as stream:
            actual = hashlib.file_digest(stream, 'sha256').hexdigest()
        if actual != source['sha256']:
            raise ValueError('Review source changed: ' + source['source_id'])
    blocks = context['blocks']
    if not isinstance(blocks, list) or not blocks or len(blocks) > 16:
        raise ValueError('Review requires 1–16 blocks')
    for block in blocks:
        if not isinstance(block, dict) or set(block) != {'section', 'title', 'note', 'columns', 'rows', 'source_ids'}:
            raise ValueError('Review block fields do not match the contract')
        if block['section'] not in {key for key, _, _ in SECTIONS}:
            raise ValueError('Unknown review report section')
        if not isinstance(block['source_ids'], list) or not block['source_ids'] or not set(block['source_ids']) <= seen:
            raise ValueError('Review block references an unknown source')
        _label(block['title']); _label(block['note'])
        columns = block['columns']
        if not isinstance(columns, list) or not 1 <= len(columns) <= 5:
            raise ValueError('Review tables require 1–5 columns')
        keys = []
        for column in columns:
            if not isinstance(column, dict) or set(column) != {'key', 'label'} or not isinstance(column['key'], str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,31}', column['key']):
                raise ValueError('Review column is invalid')
            keys.append(column['key']); _label(column['label'])
        if len(set(keys)) != len(keys):
            raise ValueError('Review column keys must be unique')
        if not isinstance(block['rows'], list) or not 1 <= len(block['rows']) <= 100:
            raise ValueError('Review tables require 1–100 rows')
        for row in block['rows']:
            if not isinstance(row, dict) or set(row) != set(keys):
                raise ValueError('Review row does not match its columns')
            for value in row.values(): _label(value)
    result = copy.deepcopy(context)
    result.update(context_sha256=hashlib.sha256(raw).hexdigest(), source_hashes_verified=True,
                  evidence_role='review_annotations_only; source hashes and run identity verified; no metric or verdict override')
    summary['review_context'] = result
    return summary

def _html_label(value, lang):
    if not isinstance(value, dict):
        return html.escape(value)
    return ('<span data-no-i18n data-review-en="' + html.escape(value['en'], quote=True)
            + '" data-review-zh="' + html.escape(value['zh'], quote=True) + '">'
            + html.escape(value[lang]) + '</span>')

def review_html(context, lang='en'):
    result = {key: [] for key, _, _ in SECTIONS}
    if not context:
        return result
    for index, block in enumerate(context['blocks'], 1):
        columns = block['columns']
        head = ''.join('<th>' + _html_label(c['label'], lang) + '</th>' for c in columns)
        rows = ''.join('<tr>' + ''.join('<td>' + _html_label(row[c['key']], lang) + '</td>' for c in columns) + '</tr>' for row in block['rows'])
        result[block['section']].append('<div class="review-evidence-block" id="review-block-' + str(index) + '"><h3>'
            + _html_label(block['title'], lang) + '</h3><p class="data-note">' + _html_label(block['note'], lang)
            + '</p><div class="scroll"><table><thead><tr>' + head + '</tr></thead><tbody>' + rows
            + '</tbody></table></div><p data-no-i18n>' + html.escape('Sources: ' + ', '.join(block['source_ids'])) + '</p></div>')
    return result
