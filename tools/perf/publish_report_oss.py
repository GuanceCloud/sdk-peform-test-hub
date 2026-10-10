#!/usr/bin/env python3
"""Archive a complete SDK combination report directory on the OSS viewing site.

Native archives are stored under platform/run/revision; Cocos archives under
cocos/platform/creator-version/run/revision when the version is recorded.
Relative paths and original evidence bytes are retained. Completed publication
manifests select the final reports for the homepage.
"""

import argparse
import hashlib
import html
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from urllib.request import urlopen


REPORT_NAMES = {'matrix_report.html', 'report.html'}
MANIFEST_NAME = 'publication.json'
DISPLAY_NAMES = {'android': 'Android', 'ios': 'iOS', 'harmonyos': 'HarmonyOS',
                 'harmony-os': 'HarmonyOS', 'windows': 'Windows', 'macos': 'macOS',
                 'linux': 'Linux', 'native': 'Native', 'cocos': 'Cocos',
                 'flutter': 'Flutter', 'react-native': 'React Native', 'unity': 'Unity'}
PLATFORM_ORDER = ('android', 'ios', 'harmonyos', 'harmony-os', 'windows', 'macos', 'linux')
SAFE_SEGMENT = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$')
CREATOR_VERSION = re.compile(r'^\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?$')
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
        if owner.parent.name == 'perf-results':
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
    framework = segment(next(iter(frameworks)))
    fallback = (report.parent.name if report.name == 'matrix_report.html'
                else conditions[0].get('run_id') or report.parent.name)
    return framework, platform, publication_run_name(report, fallback)


def report_creator_version(conditions):
    versions = {item.get('creator_version') or None for item in conditions}
    if len(versions) != 1:
        raise ValueError('Report mixes Creator versions, or some version metadata is missing')
    version = next(iter(versions))
    if version is not None and not CREATOR_VERSION.fullmatch(str(version)):
        raise ValueError(f'Invalid Creator version: {version!r}')
    return version


class ReportLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = []

    def handle_starttag(self, tag, attrs):
        self.references.extend(value for name, value in attrs
                               if name in {'href', 'src', 'poster', 'data'} and value)


def check_links(report, root):
    """Final-page file references must resolve inside the retained archive."""
    root = root.resolve()
    parser = ReportLinks()
    parser.feed(report.read_text(encoding='utf-8'))
    for href in parser.references:
        if href.startswith(('#', 'data:')):
            continue
        parsed = urlsplit(href)
        if parsed.scheme in {'https', 'http', 'mailto'} or (parsed.netloc and not parsed.scheme):
            continue
        if parsed.scheme or parsed.netloc or parsed.path.startswith('/'):
            raise ValueError('Final report has an unsupported absolute file reference')
        if not parsed.path:
            continue
        path = (report.parent / unquote(parsed.path)).resolve()
        try:
            path.relative_to(root)
        except ValueError:
            raise ValueError('Final report references a file outside its archive') from None
        if not path.is_file():
            raise ValueError(f'Missing final-report file: {path.relative_to(root)}')


def archive_root(report):
    for owner in report.parents:
        if owner.parent.name == 'perf-results':
            relative = report.relative_to(owner)
            if len(relative.parts) < 2:
                raise ValueError('Report under perf-results must belong to a run directory')
            return owner / relative.parts[0]
    return report.parent


def select_input(source):
    source = source.resolve()
    if source.is_file():
        return archive_root(source), source
    if not source.is_dir():
        raise ValueError('Input must be an existing report directory or HTML file')
    matrices = [path for path in (source / 'matrix_report.html', source / 'compare/matrix_report.html')
                if path.is_file()]
    candidates = matrices or ([source / 'report.html'] if (source / 'report.html').is_file() else [])
    if len(candidates) != 1:
        raise ValueError('Cannot select one final report; pass its HTML path explicitly')
    return source, candidates[0]


def check_artifact(path, relative):
    """Scan retained text without modifying original evidence, including partial logs."""
    try:
        text = path.read_text(encoding='utf-8')
    except UnicodeDecodeError:
        return
    if SENSITIVE.search(html.unescape(text)):
        raise ValueError(f'Archive appears to contain a credential or private endpoint: {relative}')
    if path.suffix in {'.json', '.jsonl'}:
        rows = [text] if path.suffix == '.json' else text.splitlines()
        for row in rows:
            try:
                data = json.loads(row)
            except ValueError:
                continue  # Preserve incomplete raw evidence as recorded.
            if SENSITIVE.search(json.dumps(data, ensure_ascii=False)):
                raise ValueError(f'Archive appears to contain a credential or private endpoint: {relative}')


def prepare_archive(source, snapshot):
    root, report = select_input(source)
    files = []
    for path in sorted(root.rglob('*')):
        if path.name == '.DS_Store':
            continue
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            raise ValueError(f'Archive contains a symbolic link: {relative}')
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f'Archive contains a non-regular file: {relative}')
        if relative == MANIFEST_NAME:
            raise ValueError(f'{MANIFEST_NAME} is reserved for archive publication metadata')
        destination = snapshot / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
        check_artifact(destination, relative)
        digest = hashlib.sha256()
        with destination.open('rb') as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
        files.append({'path': relative, 'size_bytes': destination.stat().st_size, 'sha256': digest.hexdigest()})
    entry = report.relative_to(root).as_posix()
    conditions = report_conditions(snapshot / entry)
    framework, platform, _ = report_identity(snapshot / entry, conditions)
    fallback = (report.parent.name if report.name == 'matrix_report.html'
                else conditions[0].get('run_id') or report.parent.name)
    run = segment(root.name) if source.is_dir() else publication_run_name(report, fallback)
    check_report((snapshot / entry).read_bytes())
    check_links(snapshot / entry, snapshot)
    inventory = json.dumps({'entry_point': entry, 'files': files}, sort_keys=True).encode('utf-8')
    revision = 'archive-' + hashlib.sha256(inventory).hexdigest()[:12]
    manifest = {'schema_version': 1, 'kind': 'ft-perf-directory-archive',
                'framework': framework, 'platform': platform, 'run': run,
                'revision': revision, 'entry_point': entry, 'files': files}
    if framework == 'cocos':
        creator_version = report_creator_version(conditions)
        if creator_version is not None:
            manifest['creator_version'] = creator_version
    return root, manifest


def publication_prefix(target, manifest):
    framework, platform = segment(manifest['framework']), segment(manifest['platform'])
    scope = platform if framework == 'native' else f'{framework}/{platform}'
    if framework == 'cocos' and manifest.get('creator_version'):
        version = report_creator_version([manifest])
        scope += '/' + segment(version)
    return f'{target.prefix}{scope}/{segment(manifest["run"])}/{segment(manifest["revision"])}/'


def object_url(target, key):
    return target.base_url + quote(key.removeprefix(target.prefix), safe='/')


def artifact_headers(relative):
    content_type = ({'.json': 'application/json', '.jsonl': 'application/x-ndjson',
                     '.log': 'text/plain'}.get(Path(relative).suffix.lower())
                    or mimetypes.guess_type(relative)[0] or 'application/octet-stream')
    inline = (content_type in {'text/html', 'text/css', 'text/javascript', 'application/javascript'}
              or content_type.startswith('image/'))
    disposition = 'inline' if inline else "attachment; filename*=UTF-8''" + quote(Path(relative).name, safe='')
    charset = '; charset=utf-8' if content_type.startswith('text/') or content_type in {'application/json', 'application/x-ndjson'} else ''
    return content_type + charset, disposition


def check_report(contents):
    text = contents.decode('utf-8')
    if '<!doctype html' not in text[:200].lower():
        raise ValueError('Input is not an HTML report')
    if SENSITIVE.search(html.unescape(text)):
        raise ValueError('Report appears to contain a credential or private endpoint')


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


def load_publications(keys, target):
    publications = []
    for key in keys:
        if not key.startswith(target.prefix) or not re.search(r'/archive-[0-9a-f]{12}/publication\.json$', key):
            continue
        parts = key.removeprefix(target.prefix).split('/')
        if len(parts) not in {4, 5} and not (len(parts) == 6 and parts[0] == 'cocos'
                                           and CREATOR_VERSION.fullmatch(parts[2])):
            continue
        with urlopen(object_url(target, key), timeout=15) as response:
            content = response.read(4 * 1024 * 1024 + 1)
        if len(content) > 4 * 1024 * 1024:
            raise ValueError('Archive publication manifest exceeds 4 MiB')
        manifest = json.loads(content)
        entry = manifest.get('entry_point', '')
        if (manifest.get('schema_version') != 1 or manifest.get('kind') != 'ft-perf-directory-archive'
                or not entry or entry.startswith('/') or '\\' in entry
                or any(part in {'', '.', '..'} for part in entry.split('/'))
                or Path(entry).name not in REPORT_NAMES
                or not any(info.get('path') == entry for info in manifest.get('files', []))
                or publication_prefix(target, manifest) + MANIFEST_NAME != key):
            raise ValueError('Invalid archive publication manifest')
        publications.append(manifest)
    return publications


def display_name(value):
    """Labels are optional polish; safe unknown OS/framework IDs still work."""
    key = value.lower().replace('_', '-')
    return DISPLAY_NAMES.get(key, value.replace('_', ' ').replace('-', ' ').title())


def homepage(keys, target, publications=()):
    entries = []
    for manifest in publications:
        href = object_url(target, publication_prefix(target, manifest) + manifest['entry_point'])
        entries.append((manifest['platform'], manifest['framework'],
                        manifest.get('creator_version'), manifest['run'], href))
    for key in keys:
        if not key.startswith(target.prefix):
            continue
        parts = key.removeprefix(target.prefix).split('/')
        if parts[-1] not in REPORT_NAMES:
            continue
        if any(part.startswith('archive-') for part in parts[:-1]):
            continue  # Archive entries require a completed publication manifest.
        creator_version = None
        if (len(parts) in {5, 6} and parts[0] == 'cocos'
                and CREATOR_VERSION.fullmatch(parts[2])):
            framework, platform, creator_version, run = parts[:4]
        elif len(parts) == 3 or (len(parts) == 4 and (parts[0] in PLATFORM_ORDER or parts[2] == 'compare')):
            platform, run = parts[:2]
            framework = 'native'
        elif len(parts) in {4, 5} and (len(parts) == 5 or parts[1] in PLATFORM_ORDER
                                     or parts[0] in {'cocos', 'flutter', 'react-native', 'react_native', 'unity'}):
            framework, platform, run = parts[:3]
        elif len(parts) == 6 and parts[0] in {'ft-sdk', 'GuanceSDK', 'cloudcare-cocos-sdk'}:
            # Retain links to previously published SDK/version paths.
            sdk, version, platform, run, revision, filename = parts
            framework = 'cocos' if sdk == 'cloudcare-cocos-sdk' else 'native'
        else:
            continue
        try:
            segment(platform)
            segment(framework)
        except ValueError:
            continue
        entries.append((platform, framework, creator_version, run, object_url(target, key)))

    def order(entry):
        # Batch creation time remains readable even for historical name formats.
        match = re.search(r'(\d{8})-(\d{6})(?:-|$)', entry[3])
        return (''.join(match.groups()) if match else '', entry[3], entry[4])

    cocos_reports = [entry for entry in entries if entry[1] == 'cocos']
    platform_names = {entry[0] for entry in entries} | ({'android', 'ios'} if cocos_reports else set())
    platforms = sorted(platform_names,
                       key=lambda name: (PLATFORM_ORDER.index(name) if name in PLATFORM_ORDER else len(PLATFORM_ORDER), name))
    frameworks = sorted({entry[1] for entry in entries}, key=display_name)

    def report_rows(reports):
        rows = []
        for platform, framework, creator_version, run, href in sorted(reports, key=order, reverse=True):
            scope = platform if framework == 'native' else framework + '/' + platform
            if creator_version:
                scope += '/' + creator_version
            label = html.escape(f'{scope}/{run}')
            framework_label = html.escape(display_name(framework))
            version_badge = (f'<span class="creator-version">Creator {html.escape(creator_version)}</span>'
                             if creator_version else '')
            match = re.search(r'(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})(?:-|$)', run)
            timestamp = ''
            if match:
                year, month, day, hour, minute, second = match.groups()
                timestamp = (f'<time datetime="{year}-{month}-{day}T{hour}:{minute}:{second}">'
                             f'{year}-{month}-{day} · {hour}:{minute}:{second}</time>')
            rows.append(f'<li><div class="report-main" data-framework="{html.escape(framework, quote=True)}">'
                        f'<a class="report-link" href="{html.escape(href, quote=True)}">{label}</a>'
                        f'<div class="report-meta"><span class="framework">{framework_label}</span>'
                        f'{version_badge}{timestamp}</div></div>'
                        '<span class="open-mark" aria-hidden="true">↗</span></li>')
        return '<ul>' + ''.join(rows) + '</ul>'

    navigation, sections = [], []
    for platform in platforms:
        title = html.escape(display_name(platform))
        reports = [entry for entry in entries if entry[0] == platform and entry[1] != 'cocos']
        if not reports:
            continue
        navigation.append(f'<a href="#platform-{platform}">{title}<span>{len(reports)}</span></a>')
        noun = 'report' if len(reports) == 1 else 'reports'
        sections.append(f'<section class="platform {platform}" data-platform="{platform}" '
                        f'id="platform-{platform}" '
                        f'aria-labelledby="heading-{platform}"><header>'
                        f'<h2 id="heading-{platform}">{title}</h2><span>{len(reports)} {noun}</span>'
                        '</header>' + report_rows(reports) + '</section>')
    if cocos_reports:
        navigation.append(f'<a href="#framework-cocos">Cocos<span>{len(cocos_reports)}</span></a>')
        cocos_platforms = []
        cocos_platform_names = sorted({'android', 'ios'} | {entry[0] for entry in cocos_reports},
                                      key=lambda name: (PLATFORM_ORDER.index(name) if name in PLATFORM_ORDER
                                                        else len(PLATFORM_ORDER), name))
        for platform in cocos_platform_names:
            title = html.escape(display_name(platform))
            reports = [entry for entry in cocos_reports if entry[0] == platform]
            versions = sorted({entry[2] for entry in reports if entry[2]},
                              key=lambda version: tuple(int(part) for part in version.split('-')[0].split('.')),
                              reverse=True)
            if any(entry[2] is None for entry in reports):
                versions.append(None)
            groups = []
            for version in versions:
                heading = 'Creator ' + html.escape(version) if version else 'Version not recorded'
                groups.append('<div class="version-group"><h4>' + heading + '</h4>'
                              + report_rows([entry for entry in reports if entry[2] == version]) + '</div>')
            noun = 'report' if len(reports) == 1 else 'reports'
            cocos_platforms.append(f'<article class="platform cocos-platform" data-platform="{platform}" '
                             f'data-framework="cocos" id="platform-cocos-{platform}" '
                             f'aria-labelledby="heading-cocos-{platform}"><header>'
                             f'<h3 id="heading-cocos-{platform}">{title}</h3>'
                             f'<span>{len(reports)} {noun}</span></header>'
                             + (''.join(groups) or '<p class="pending">No published reports yet.</p>')
                             + '</article>')
        noun = 'report' if len(cocos_reports) == 1 else 'reports'
        sections.append('<section class="framework-group" id="framework-cocos" '
                        'aria-labelledby="heading-cocos"><header><h2 id="heading-cocos">Cocos</h2>'
                        f'<span>{len(cocos_reports)} {noun}</span></header><div class="cocos-platforms">'
                        + ''.join(cocos_platforms) + '</div></section>')
    content = ''.join(sections) or '<p class="empty">No published reports yet.</p>'
    options = ''.join(f'<option value="{html.escape(name, quote=True)}">{html.escape(display_name(name))}</option>'
                      for name in frameworks)
    styles = """
        *{box-sizing:border-box}[hidden]{display:none!important}
        body{margin:0;background:#f5f7fb;color:#17243b;
        font:14px/1.5 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
        main{max-width:1600px;margin:28px auto;padding:0 32px 32px}
        h1{font-size:clamp(24px,2.3vw,32px);line-height:1.2;letter-spacing:-.025em;margin:0 0 8px}
        .intro{color:#52627a;margin:0;font-size:14px}.toolbar{display:flex;flex-wrap:wrap;
        align-items:center;justify-content:space-between;gap:12px;margin:20px 0 18px}
        nav{display:flex;flex-wrap:wrap;gap:8px}nav a{display:flex;align-items:center;gap:8px;
        padding:6px 12px;border:1px solid #dbe3ee;border-radius:7px;background:white;
        color:#253d60;text-decoration:none;font-weight:600}nav span{font-size:12px;color:#64748b}
        .filters{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
        .search-field{position:relative}input,select{font:inherit;height:36px;border:1px solid #cbd5e1;
        border-radius:7px;background:white;color:#253d60;padding:6px 10px}
        input{width:240px}select{max-width:190px}.sr-only{position:absolute;width:1px;height:1px;
        padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
        .catalog,.cocos-platforms{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,380px),1fr));
        gap:18px;align-items:start}.platform{min-width:0;background:#fff;border:1px solid #dbe3ee;
        border-top:3px solid #3b82f6;border-radius:10px;overflow:hidden;scroll-margin-top:20px}
        .platform:nth-child(2n){border-top-color:#8b5cf6}.platform:nth-child(3n){border-top-color:#0d9488}
        .platform.cocos-platform{border-top-color:#0d9488}
        .platform header,.framework-group>header{display:flex;align-items:center;
        justify-content:space-between;gap:12px;padding:13px 16px;background:#f8faff;
        border-bottom:1px solid #e6ecf4}.framework-group{grid-column:1/-1;scroll-margin-top:20px}
        .framework-group>header{padding:0 0 12px;margin-bottom:18px;background:none}
        h2,h3{font-size:19px;line-height:1.3;margin:0}
        .platform header>span,.framework-group>header>span{color:#64748b;font-size:12px}
        h4{font-size:14px;margin:0;padding:10px 16px;background:#f1f8f7;color:#236158}
        .version-group+.version-group{border-top:1px solid #e6ecf4}
        ul{list-style:none;padding:0;margin:0}li{display:flex;align-items:center;gap:12px;
        padding:13px 16px}li+li{border-top:1px solid #e6ecf4}li:hover{background:#fafcff}
        .report-main{min-width:0;flex:1}.report-link{color:#1d4ed8;font-weight:600;font-size:13px;
        text-decoration:none;overflow-wrap:anywhere}.report-link:hover{text-decoration:underline}
        a:focus-visible,input:focus-visible,select:focus-visible{outline:3px solid #2563eb;outline-offset:3px}
        .report-meta{display:flex;align-items:center;flex-wrap:wrap;gap:10px;margin-top:5px;
        color:#64748b;font-size:12px}.framework,.creator-version{border-radius:4px;background:#edf2f8;
        padding:1px 6px;color:#435570}.creator-version{background:#e5f4ee;color:#236158}
        .open-mark{color:#94a3b8;font-size:18px}.pending{padding:16px;margin:0;color:#64748b}
        .empty{padding:20px;background:#fff;border:1px solid #dbe3ee;border-radius:10px}
        .result-count{color:#64748b;font-size:12px;margin:16px 0 0}
        @media(max-width:600px){main{margin:20px auto;padding:0 14px 24px}
        .toolbar{align-items:stretch;margin:16px 0;gap:12px}.filters{width:100%}
        .search-field{width:100%}input{width:100%}select{flex:1;min-width:0;max-width:none}
        .catalog,.cocos-platforms{grid-template-columns:minmax(0,1fr);gap:14px}
        .platform header,li{padding:12px 14px}.report-link{font-size:14px}
        .open-mark{display:none}nav a{min-height:36px}}
    """
    script = """
        (() => {
            const search = document.getElementById('report-search');
            const framework = document.getElementById('framework-filter');
            const platform = document.getElementById('platform-filter');
            const sections = [...document.querySelectorAll('.platform')];
            const cocos = document.getElementById('framework-cocos');
            const result = document.getElementById('result-count');
            const empty = document.getElementById('no-matches');
            function update() {
                const query = search.value.trim().toLowerCase();
                let total = 0, cocosTotal = 0;
                sections.forEach(section => {
                    const matchesPlatform = !platform.value || section.dataset.platform === platform.value;
                    let count = 0;
                    section.querySelectorAll('li').forEach(row => {
                        const matchesFramework = !framework.value
                            || row.querySelector('.report-main').dataset.framework === framework.value;
                        row.hidden = !matchesPlatform || !matchesFramework
                            || !row.textContent.toLowerCase().includes(query);
                        if (!row.hidden) count++;
                    });
                    section.querySelectorAll('.version-group').forEach(group => {
                        group.hidden = ![...group.querySelectorAll('li')].some(row => !row.hidden);
                    });
                    const matchesFramework = !framework.value || section.dataset.framework === framework.value;
                    section.hidden = count === 0
                        && !(matchesPlatform && matchesFramework && !query && section.querySelector('.pending'));
                    section.querySelector('header > span').textContent = count + (count === 1 ? ' report' : ' reports');
                    total += count;
                    if (section.dataset.framework === 'cocos') cocosTotal += count;
                });
                if (cocos) {
                    cocos.hidden = [...cocos.querySelectorAll('.platform')].every(section => section.hidden);
                    cocos.querySelector('header > span').textContent = cocosTotal + (cocosTotal === 1 ? ' report' : ' reports');
                }
                empty.hidden = total !== 0 || sections.length === 0;
                result.textContent = total + (total === 1 ? ' report shown' : ' reports shown');
            }
            document.querySelector('.filters').hidden = false;
            search.addEventListener('input', update);
            framework.addEventListener('change', update);
            platform.addEventListener('change', update);
            document.querySelectorAll('nav a').forEach(link => link.addEventListener('click', () => {
                const isCocos = link.hash === '#framework-cocos';
                framework.value = isCocos ? 'cocos' : '';
                platform.value = isCocos ? '' : link.hash.replace('#platform-', '');
                update();
            }));
            update();
        })();
    """
    platform_options = ''.join(f'<option value="{html.escape(name, quote=True)}">{html.escape(display_name(name))}</option>'
                               for name in platforms)
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>SDK Combination Performance Reports</title><style>' + styles + '</style></head>'
            '<body><main><h1>SDK Combination Performance Reports</h1>'
            '<p class="intro">Performance tests of SDK combinations, organized by operating system, '
            'integration framework, and Creator version.</p><div class="toolbar">'
            '<nav aria-label="Report categories">' + ''.join(navigation) + '</nav>'
            '<div class="filters" hidden><div class="search-field">'
            '<label class="sr-only" for="report-search">Search reports</label>'
            '<input type="search" id="report-search" placeholder="Search reports…"></div>'
            '<label class="sr-only" for="platform-filter">Operating system</label>'
            '<select id="platform-filter"><option value="">All operating systems</option>' + platform_options + '</select>'
            '<label class="sr-only" for="framework-filter">Integration framework</label>'
            '<select id="framework-filter"><option value="">All frameworks</option>' + options + '</select>'
            '</div></div><div class="catalog">' + content + '</div>'
            '<p class="empty" id="no-matches" hidden>No reports match your filters.</p>'
            '<p class="result-count" id="result-count" role="status" aria-live="polite"></p>'
            '</main><script>' + script + '</script></body></html>')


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
        if expected_sha256:
            digest = hashlib.sha256()
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
            if digest.hexdigest() != expected_sha256:
                raise RuntimeError(f'Published file differs from local snapshot: {url}')
        elif expected_text and expected_text not in response.read().decode('utf-8'):
            raise RuntimeError(f'Published page does not contain expected report link: {url}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path, help='Report batch directory or final HTML path')
    parser.add_argument('--publish', action='store_true', help='Upload to the configured production OSS bucket')
    args = parser.parse_args()
    target = target_from_env()
    with tempfile.TemporaryDirectory(prefix='ft-perf-oss-') as directory:
        snapshot = Path(directory) / 'snapshot'
        snapshot.mkdir()
        root, manifest = prepare_archive(args.report, snapshot)
        prefix = publication_prefix(target, manifest)
        key = prefix + manifest['entry_point']
        url = object_url(target, key)
        print(f'Archive: {root}')
        print(f'Files: {len(manifest["files"])}; bytes: {sum(info["size_bytes"] for info in manifest["files"])}')
        print(f'Object prefix: oss://{target.bucket}/{prefix}')
        print(f'URL: {url}')
        if not args.publish:
            print('Dry run only. Add --publish to upload.')
            return
        existing = set(list_object_keys(target))
        ordered = sorted(manifest['files'], key=lambda info: (info['path'] == manifest['entry_point'], info['path']))
        for index, info in enumerate(ordered, 1):
            file_key = prefix + info['path']
            content_type, disposition = artifact_headers(info['path'])
            if file_key not in existing:
                put_file(target, file_key, snapshot / info['path'], content_type=content_type,
                         content_disposition=disposition)
            verify(object_url(target, file_key), expected_sha256=info['sha256'],
                   content_type=content_type.split(';')[0], attachment=disposition.startswith('attachment'))
            print(f'[{index}/{len(ordered)}] Verified {info["path"]}', flush=True)
        # The completion manifest is written last; only it makes an archive discoverable.
        metadata = Path(directory) / MANIFEST_NAME
        metadata.write_text(json.dumps(manifest, sort_keys=True, indent=2) + '\n', encoding='utf-8')
        manifest_key = prefix + MANIFEST_NAME
        if manifest_key not in existing:
            content_type, disposition = artifact_headers(MANIFEST_NAME)
            put_file(target, manifest_key, metadata, content_type=content_type, content_disposition=disposition)
        verify(object_url(target, manifest_key), expected_sha256=hashlib.sha256(metadata.read_bytes()).hexdigest(),
               content_type='application/json', attachment=True)
        all_keys = list_object_keys(target)
        if manifest_key not in all_keys:
            raise RuntimeError('Completed archive is absent from OSS listing')
        page = homepage(all_keys, target, load_publications(all_keys, target))
        index = Path(directory) / 'index.html'
        index.write_text(page, encoding='utf-8')
        put_file(target, target.prefix + 'index.html', index, overwrite=True)
        # The requested URL already resolves to a zero-byte folder marker. Replace
        # that marker so the exact trailing-slash URL displays this landing page.
        put_file(target, target.prefix, index, overwrite=True)
    verify(target.base_url + '?version=' + manifest['revision'], expected_text=url)
    print(f'Homepage: {target.base_url}')


if __name__ == '__main__':
    main()
