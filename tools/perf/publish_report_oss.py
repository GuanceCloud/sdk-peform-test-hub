#!/usr/bin/env python3
"""Publish a self-contained performance HTML report to the project OSS site.

The report is stored under SDK name/version/platform/run/revision. The stable
homepage is rebuilt from published report objects after each upload.
"""

import argparse
import hashlib
import html
import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit
from urllib.request import urlopen


REPORT_NAMES = {'matrix_report.html', 'report.html'}
SAFE_SEGMENT = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$')
SENSITIVE = re.compile(
    r'(?i)(?:"(?:client_token|access_key(?:_id|_secret)?|api_key|password|secret|'
    r'dataway_url|datakit_url)"\s*:\s*"(?!redacted|masked|example|placeholder)[^"\s]+"'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----|Bearer\s+[A-Za-z0-9._~+/=-]{12,})'
)


def segment(value):
    value = str(value or '')
    if not SAFE_SEGMENT.fullmatch(value) or value in {'.', '..'}:
        raise ValueError(f'Unsafe or missing path component: {value!r}')
    return value


@dataclass(frozen=True)
class Target:
    bucket: str
    prefix: str
    base_url: str


def target_from_env(env=None):
    env = os.environ if env is None else env
    names = ('FT_PERF_REPORT_OSS_BUCKET', 'FT_PERF_REPORT_OSS_PREFIX',
             'FT_PERF_REPORT_BASE_URL')
    missing = [name for name in names if not env.get(name)]
    if missing:
        raise ValueError('Missing report publishing environment: ' + ', '.join(missing))
    bucket = segment(env[names[0]])
    prefix = env[names[1]]
    if not prefix.endswith('/') or prefix.startswith('/'):
        raise ValueError('FT_PERF_REPORT_OSS_PREFIX must be a relative path ending in /')
    for part in prefix[:-1].split('/'):
        segment(part)
    base_url = env[names[2]]
    parsed = urlsplit(base_url)
    if (parsed.scheme != 'https' or not parsed.netloc or parsed.query or parsed.fragment
            or parsed.path.lstrip('/') != prefix or not base_url.endswith('/')):
        raise ValueError('FT_PERF_REPORT_BASE_URL must be an HTTPS URL ending in the OSS prefix')
    return Target(bucket, prefix, base_url)


def report_identity(report):
    if report.name not in REPORT_NAMES:
        raise ValueError('Expected matrix_report.html or report.html')
    if report.name == 'matrix_report.html':
        summary = json.loads((report.parent / 'matrix_summary.json').read_text())
        conditions = [group.get('conditions') or {} for group in summary.get('groups', [])]
        if not conditions:
            raise ValueError('Matrix has no groups with version metadata')
    else:
        conditions = [json.loads((report.parent / 'run.json').read_text())]
    platforms = {item.get('native_platform') or item.get('platform') for item in conditions}
    versions = {item.get('sdk_version') for item in conditions}
    if len(platforms) != 1 or len(versions) != 1 or None in platforms or None in versions:
        raise ValueError('Report mixes platforms or SDK versions, or metadata is missing')
    platform = segment(next(iter(platforms)))
    version = segment(next(iter(versions)))
    frameworks = {item.get('framework') for item in conditions}
    if len(frameworks) != 1:
        raise ValueError('Report mixes integration frameworks')
    sdk_name = ('cloudcare-cocos-sdk' if next(iter(frameworks)) == 'cocos'
                else {'android': 'ft-sdk', 'ios': 'GuanceSDK'}.get(platform))
    if sdk_name is None:
        raise ValueError(f'Unsupported primary SDK for platform {platform!r}')
    run_name = segment(report.parent.name if report.name == 'matrix_report.html'
                       else conditions[0].get('run_id') or report.parent.name)
    return sdk_name, version, platform, run_name


def report_key(report, contents, prefix):
    sdk, version, platform, run = report_identity(report)
    revision = hashlib.sha256(contents).hexdigest()[:12]
    return f'{prefix}{sdk}/{version}/{platform}/{run}/{revision}/{report.name}'


def check_report(contents):
    text = contents.decode('utf-8')
    if '<!doctype html' not in text[:200].lower():
        raise ValueError('Input is not an HTML report')
    if SENSITIVE.search(html.unescape(text)):
        raise ValueError('Report appears to contain a credential or private endpoint')
    for match in re.finditer(r'<(?:script|link|img|iframe)\b[^>]*\b(?:src|href)=["\']([^"\']+)', text, re.I):
        if not match.group(1).startswith(('#', 'data:')):
            raise ValueError(f'Report has an external resource: {match.group(1)!r}')


def run_oss(*args):
    result = subprocess.run(['ossutil', *args], capture_output=True, text=True, check=False)
    if result.returncode:
        raise RuntimeError(f'ossutil failed: {result.stderr.strip() or result.stdout.strip()}')
    return result.stdout


def list_report_keys(target):
    keys = []
    continuation = None
    while True:
        command = ['api', 'list-objects-v2', '--bucket', target.bucket, '--prefix', target.prefix,
                   '--max-keys', '1000', '--output-format', 'json']
        if continuation:
            command += ['--continuation-token', continuation]
        # ossutil appends an elapsed-time line even with JSON output.
        data, _ = json.JSONDecoder().raw_decode(run_oss(*command).lstrip())
        contents = data.get('Contents') or []
        if isinstance(contents, dict):
            contents = [contents]
        keys.extend(item['Key'] for item in contents if item['Key'].endswith(tuple(REPORT_NAMES)))
        if str(data.get('IsTruncated', 'false')).lower() != 'true':
            return sorted(set(keys), reverse=True)
        continuation = data.get('NextContinuationToken')
        if not continuation:
            raise RuntimeError('OSS listing was truncated without a continuation token')


def homepage(keys, target):
    items = []
    for key in keys:
        parts = key.removeprefix(target.prefix).split('/')
        if len(parts) != 6 or key == target.prefix or key == target.prefix + 'index.html':
            continue
        sdk, version, platform, run, revision, filename = parts
        if filename not in REPORT_NAMES:
            continue
        label = f'{sdk} {version} · {platform} · {run} · {revision}'
        href = target.base_url + '/'.join(quote(part) for part in parts)
        items.append(f'<li><a href="{html.escape(href, quote=True)}">{html.escape(label)}</a></li>')
    return ('<!doctype html><html lang="zh"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>SDK 性能报告</title><style>body{font:16px/1.6 system-ui,sans-serif;'
            'max-width:760px;margin:32px auto;padding:0 20px;color:#202124}'
            'a{color:#1565c0}li{margin:12px 0;overflow-wrap:anywhere}</style></head>'
            '<body><h1>SDK 性能报告</h1><p>按 SDK 版本和运行记录查看报告。</p>'
            '<ul>' + ''.join(items) + '</ul></body></html>')


def put_file(target, key, path, *, overwrite=False):
    args = ['api', 'put-object', '--bucket', target.bucket, '--key', key,
            '--body', 'file://' + str(path.resolve()), '--content-type', 'text/html; charset=utf-8',
            '--content-disposition', 'inline', '--cache-control', 'no-cache']
    if not overwrite:
        args.append('--forbid-overwrite')
    run_oss(*args)


def verify(url, *, expected_text=None, expected_sha256=None):
    with urlopen(url, timeout=15) as response:
        if not response.headers.get('Content-Type', '').lower().startswith('text/html'):
            raise RuntimeError(f'Not served as HTML: {url}')
        body = response.read()
        if expected_sha256 and hashlib.sha256(body).hexdigest() != expected_sha256:
            raise RuntimeError(f'Published report differs from local file: {url}')
        if expected_text and expected_text not in body.decode('utf-8'):
            raise RuntimeError(f'Published page does not contain expected report link: {url}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path)
    parser.add_argument('--publish', action='store_true', help='Upload to the configured production OSS bucket')
    args = parser.parse_args()
    target = target_from_env()
    report = args.report.resolve()
    contents = report.read_bytes()
    check_report(contents)
    key = report_key(report, contents, target.prefix)
    url = target.base_url + quote(key.removeprefix(target.prefix), safe='/')
    print(f'Report: {report}')
    print(f'Object: oss://{target.bucket}/{key}')
    print(f'URL: {url}')
    if not args.publish:
        print('Dry run only. Add --publish to upload.')
        return

    existing = list_report_keys(target)
    if key not in existing:
        put_file(target, key, report)
    all_keys = list_report_keys(target)
    if key not in all_keys:
        raise RuntimeError('Uploaded report is absent from OSS listing')
    page = homepage(all_keys, target)
    with tempfile.TemporaryDirectory(prefix='ft-perf-oss-') as directory:
        index = Path(directory) / 'index.html'
        index.write_text(page, encoding='utf-8')
        put_file(target, target.prefix + 'index.html', index, overwrite=True)
        # The requested URL already resolves to a zero-byte folder marker. Replace
        # that marker so the exact trailing-slash URL displays this landing page.
        put_file(target, target.prefix, index, overwrite=True)
    verify(url, expected_sha256=hashlib.sha256(contents).hexdigest())
    verify(target.base_url + '?version=' + key.split('/')[-2], expected_text=url)
    print(f'Homepage: {target.base_url}')


if __name__ == '__main__':
    main()
