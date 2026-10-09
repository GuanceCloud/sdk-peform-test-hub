#!/usr/bin/env python3
"""Publish an SDK combination performance report and linked JSON to the OSS site.

Native reports are stored under platform/run/revision; framework reports under
framework/platform/run/revision. The stable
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
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlsplit
from urllib.request import urlopen


REPORT_NAMES = {'matrix_report.html', 'report.html'}
DOWNLOAD_NAMES = {'matrix_summary.json', 'report_summary.json', 'network_summary.json'}
SDK_VERSION_FIELDS = ('sdk_version', 'native_version', 'session_replay_version',
                      'diagnostics_version', 'plugin_version', 'sdk_versions', 'native_sdk_versions')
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


def publication_run_name(report, fallback):
    """Use the result batch, including when HTML lives in its compare directory."""
    for owner in report.parents:
        if owner.parent.name == 'perf-results' and owner.name in {'android', 'ios', 'cocos'}:
            relative = report.relative_to(owner)
            if len(relative.parts) < 2:
                raise ValueError('Report under perf-results must belong to a run directory')
            return segment(relative.parts[0])
    return segment(fallback)


def report_conditions(report):
    if report.name not in REPORT_NAMES:
        raise ValueError('Expected matrix_report.html or report.html')
    if report.name == 'matrix_report.html':
        summary = json.loads((report.parent / 'matrix_summary.json').read_text())
        conditions = [group.get('conditions') or {} for group in summary.get('groups', [])]
        if not conditions:
            raise ValueError('Matrix has no groups with target metadata')
    else:
        conditions = [json.loads((report.parent / 'run.json').read_text())]
    return conditions


def report_identity(report, conditions=None):
    conditions = report_conditions(report) if conditions is None else conditions
    platforms = {item.get('native_platform') or item.get('platform') for item in conditions}
    if len(platforms) != 1 or None in platforms:
        raise ValueError('Report mixes platforms, or platform metadata is missing')
    platform = segment(next(iter(platforms)))
    frameworks = {item.get('framework') or ('cocos' if item.get('platform') == 'cocos' else 'native')
                  for item in conditions}
    if len(frameworks) != 1:
        raise ValueError('Report mixes integration frameworks')
    framework = next(iter(frameworks))
    if framework not in {'native', 'cocos'} or platform not in {'android', 'ios'}:
        raise ValueError(f'Unsupported report target: {framework!r}/{platform!r}')
    fallback = (report.parent.name if report.name == 'matrix_report.html'
                else conditions[0].get('run_id') or report.parent.name)
    return framework, platform, publication_run_name(report, fallback)


def combination_versions(conditions):
    """Record all declared component versions without choosing a primary SDK."""
    combinations = {
        json.dumps({key: item[key] for key in SDK_VERSION_FIELDS
                    if item.get(key) is not None}, sort_keys=True, ensure_ascii=False)
        for item in conditions
    }
    return json.dumps(sorted(combinations), ensure_ascii=False).encode('utf-8')


class ReportLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.hrefs.extend(value for name, value in attrs if name == 'href' and value)


def linked_json(report, contents):
    """Read only supported report downloads, never whole raw run directories."""
    parser = ReportLinks()
    parser.feed(contents.decode('utf-8'))
    downloads = {}
    for href in parser.hrefs:
        if href.startswith('#'):
            continue
        parsed = urlsplit(href)
        if parsed.scheme in {'https', 'http', 'mailto'} or (parsed.netloc and not parsed.scheme):
            continue
        name = parsed.path.removeprefix('./')
        if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or name not in DOWNLOAD_NAMES:
            raise ValueError('Report has an unsupported local download link')
        path = report.parent / name
        if path.resolve().parent != report.parent.resolve():
            raise ValueError(f'Report download leaves the report directory: {name}')
        if not path.is_file():
            raise ValueError(f'Missing report download: {name}')
        content = path.read_bytes()
        data = json.loads(content)
        # Canonical decoding also catches credential values escaped in JSON.
        if SENSITIVE.search(json.dumps(data, ensure_ascii=False)):
            raise ValueError(f'Report download appears to contain a credential or private endpoint: {name}')
        downloads[name] = content
    return downloads


def report_key(report, contents, prefix, downloads=None):
    conditions = report_conditions(report)
    framework, platform, run = report_identity(report, conditions)
    downloads = linked_json(report, contents) if downloads is None else downloads
    digest = hashlib.sha256(contents)
    # Retain combination revisions even for legacy HTML without version details.
    digest.update(b'\0sdk-combination\0' + combination_versions(conditions) + b'\0')
    for name, content in sorted(downloads.items()):
        digest.update(b'\0report-json\0' + name.encode('utf-8') + b'\0')
        digest.update(str(len(content)).encode('ascii') + b'\0' + content)
    revision = digest.hexdigest()[:12]
    scope = platform if framework == 'native' else f'{framework}/{platform}'
    return f'{prefix}{scope}/{run}/{revision}/{report.name}'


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


def list_object_keys(target):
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
        keys.extend(item['Key'] for item in contents)
        if str(data.get('IsTruncated', 'false')).lower() != 'true':
            return sorted(set(keys), reverse=True)
        continuation = data.get('NextContinuationToken')
        if not continuation:
            raise RuntimeError('OSS listing was truncated without a continuation token')


def list_report_keys(target):
    return [key for key in list_object_keys(target) if key.endswith(tuple(REPORT_NAMES))]


def homepage(keys, target):
    items = []
    for key in keys:
        if not key.startswith(target.prefix):
            continue
        parts = key.removeprefix(target.prefix).split('/')
        if parts[-1] not in REPORT_NAMES:
            continue
        if len(parts) == 4 and parts[0] in {'android', 'ios'}:
            platform, run, revision, filename = parts
            label = f'{platform}/{run} · {revision}'
        elif len(parts) == 5 and parts[0] == 'cocos' and parts[1] in {'android', 'ios'}:
            framework, platform, run, revision, filename = parts
            label = f'{framework}/{platform}/{run} · {revision}'
        elif len(parts) == 6 and parts[0] in {'ft-sdk', 'GuanceSDK', 'cloudcare-cocos-sdk'}:
            # Retain links to previously published SDK/version paths.
            sdk, version, platform, run, revision, filename = parts
            scope = f'cocos/{platform}' if sdk == 'cloudcare-cocos-sdk' else platform
            label = f'{scope}/{run} · {revision}'
        else:
            continue
        href = target.base_url + '/'.join(quote(part) for part in parts)
        items.append(f'<li><a href="{html.escape(href, quote=True)}">{html.escape(label)}</a></li>')
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>SDK Combination Performance Reports</title><style>body{font:16px/1.6 system-ui,sans-serif;'
            'max-width:760px;margin:32px auto;padding:0 20px;color:#202124}'
            'a{color:#1565c0}li{margin:12px 0;overflow-wrap:anywhere}</style></head>'
            '<body><h1>SDK Combination Performance Reports</h1>'
            '<p>Performance tests of SDK combinations, organized by platform, framework, and run.</p>'
            '<ul>' + ''.join(items) + '</ul></body></html>')


def put_file(target, key, path, *, overwrite=False, content_type='text/html; charset=utf-8',
             content_disposition='inline'):
    args = ['api', 'put-object', '--bucket', target.bucket, '--key', key,
            '--body', 'file://' + str(path.resolve()), '--content-type', content_type,
            '--content-disposition', content_disposition, '--cache-control', 'no-cache']
    if not overwrite:
        args.append('--forbid-overwrite')
    run_oss(*args)


def verify(url, *, expected_text=None, expected_sha256=None, content_type='text/html',
           attachment=False):
    with urlopen(url, timeout=15) as response:
        actual_type = response.headers.get('Content-Type', '').split(';', 1)[0].strip().lower()
        if actual_type != content_type:
            raise RuntimeError(f'Not served as {content_type}: {url}')
        if attachment and response.headers.get('Content-Disposition', '').split(';', 1)[0].strip().lower() != 'attachment':
            raise RuntimeError(f'Not served as a download attachment: {url}')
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
    downloads = linked_json(report, contents)
    key = report_key(report, contents, target.prefix, downloads)
    url = target.base_url + quote(key.removeprefix(target.prefix), safe='/')
    print(f'Report: {report}')
    print(f'Object: oss://{target.bucket}/{key}')
    print(f'URL: {url}')
    for name in sorted(downloads):
        print(f'Download: oss://{target.bucket}/{key.rsplit("/", 1)[0]}/{name}')
    if not args.publish:
        print('Dry run only. Add --publish to upload.')
        return

    existing = list_object_keys(target)
    with tempfile.TemporaryDirectory(prefix='ft-perf-oss-') as directory:
        for name, content in sorted(downloads.items()):
            download_key = key.rsplit('/', 1)[0] + '/' + name
            path = Path(directory) / name
            path.write_bytes(content)
            if download_key not in existing:
                put_file(target, download_key, path, content_type='application/json; charset=utf-8',
                         content_disposition=f'attachment; filename="{name}"')
            download_url = target.base_url + quote(download_key.removeprefix(target.prefix), safe='/')
            verify(download_url, expected_sha256=hashlib.sha256(content).hexdigest(),
                   content_type='application/json', attachment=True)
        if key not in existing:
            path = Path(directory) / report.name
            path.write_bytes(contents)
            put_file(target, key, path)
    verify(url, expected_sha256=hashlib.sha256(contents).hexdigest())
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
    verify(target.base_url + '?version=' + key.split('/')[-2], expected_text=url)
    print(f'Homepage: {target.base_url}')


if __name__ == '__main__':
    main()
