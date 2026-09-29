#!/usr/bin/env python3
"""Recompute a paired iOS network report from raw matrix runs, never edit reports."""
import argparse
import hashlib
import json
from pathlib import Path

from generate_matrix_report import summarize
from generate_report import load_run, table
from ios_report_presentation import chart
from measurement_contract import status_dimensions
from report_presentation import chart_grid, document, status_value, sdk_versions_text
from report_sections import assemble_sections


def localized(lang, en, zh):
    return zh if lang == 'zh' else en


def proxy_observations(paths, source_hashes):
    """Keep attributable proxy body bytes separate from whole-round SDK totals."""
    observations = []
    for path in paths:
        file = path / 'sdk_proxy_traffic.json'
        if not file.exists():
            continue
        source_hashes[f'{path.name}/{file.name}'] = hashlib.sha256(file.read_bytes()).hexdigest()
        evidence = json.loads(file.read_text())
        run = json.loads((path / 'run.json').read_text())
        if (evidence.get('schema_version') != 1 or evidence.get('source') != 'mitmproxy_external_forwarding_proxy'
                or evidence.get('run_id') != run.get('run_id')):
            raise ValueError(f'Proxy evidence does not match run identity: {path}')
        channels = evidence.get('by_channel') or {}
        if not isinstance(channels, dict):
            raise ValueError(f'Proxy evidence channel summary is invalid: {path}')
        if not channels:
            channels = {'unattributed_only': {}}
        for name, channel in sorted(channels.items()):
            if not isinstance(channel, dict):
                raise ValueError(f'Proxy evidence channel summary is invalid: {path}')
            observations.append({
                'run_id': evidence['run_id'], 'channel': name,
                'flows': channel.get('flows', 0),
                'tx_http_body_bytes': channel.get('tx_http_body_bytes'),
                'rx_http_body_bytes': channel.get('rx_http_body_bytes'),
                'tx_coverage': 'complete' if channel.get('tx_coverage_complete') else 'incomplete',
                'rx_coverage': 'complete' if channel.get('rx_coverage_complete') else 'incomplete',
                'unknown_flows': evidence.get('unattributed_flow_count'),
                'mixed_flows': evidence.get('mixed_run_flow_count'),
                'scope': 'partial_http_body_observation_not_whole_round_total',
            })
    return observations


def generate(matrix_path, output, lang='zh'):
    if lang not in ('en', 'zh'):
        raise ValueError('Language must be en or zh')
    matrix_path = matrix_path.resolve()
    matrix = json.loads(matrix_path.read_text())
    paths = []
    for case in matrix['cases']:
        if not case.get('run_dir'):
            continue
        path = Path(case['run_dir'])
        paths.append(path if path.is_absolute() else matrix_path.parent / path)
    if not paths:
        raise ValueError('Matrix has no recorded runs')
    data = [load_run(path) for path in paths]
    if any(item['run'].get('platform') != 'ios' for item in data):
        raise ValueError('This report requires native iOS runs')
    summary = summarize(paths)
    analyzed_statuses = {row['run_id']: row['status_dimensions'] for row in summary.get('runs', [])}
    analyzed_statuses.update({row['run_id']: row['status_dimensions'] for row in summary.get('excluded', [])
                              if row.get('run_id') and row.get('status_dimensions')})
    source_hashes = {}
    for path in paths:
        for name in ('run.json', 'summary.json', 'resource_samples.jsonl', 'stress.jsonl', 'frame_samples.jsonl', 'compatibility.jsonl', 'replay_samples.jsonl', 'sdk_transport_receipts.jsonl', 'sdk-upload-errors.jsonl'):
            file = path / name
            if file.exists():
                source_hashes[f'{path.name}/{name}'] = hashlib.sha256(file.read_bytes()).hexdigest()
    proxy_rows = proxy_observations(paths, source_hashes)
    rows, pairs = [], []
    for group in summary['groups']:
        condition, metrics = group['conditions'], group['metrics']
        rate, scenario = condition['config']['rate_per_second'], condition['scenario']
        row = {'scenario': scenario, 'rate': rate, 'runs': group['valid_repetitions'],
               'chart_id': f'{scenario} · {rate}/s', 'run_ids': group['run_ids']}
        for short, metric in (('tx', 'network_workload_tx_bytes_per_sec'), ('rx', 'network_workload_rx_bytes_per_sec')):
            row[short] = metrics.get(metric, {}).get('median')
            row[short + '_kib_s'] = row[short] / 1024 if row[short] is not None else None
        row['http_requests'] = metrics.get('http_success_count', {}).get('median')
        row['response_body_bytes'] = metrics.get('http_response_body_bytes', {}).get('median')
        # Historical runs did not observe SDK request bytes. Do not infer them
        # from device counters, response bodies or database file sizes.
        row['sdk_upload_bytes'] = None
        row['combined_app_network_bytes'] = None
        rows.append(row)
        if scenario != 'baseline':
            delta = group['paired_deltas'].get('network_workload_tx_bytes_per_sec_delta', {}).get('median')
            pairs.append({'scenario': scenario, 'rate': rate, 'pairs': group['paired_repetitions'],
                          'independent_baselines': group['independent_baselines'],
                          'business_tx_delta_kib_s': delta / 1024 if delta is not None else None,
                          'sdk_upload_bytes': None, 'concerns': group['concerns']})
    rows.sort(key=lambda row: (row['rate'], row['scenario'] != 'baseline'))
    http400 = sum(item['summary'].get('upload_completion', {}).get('http_400_count', 0) for item in data)
    if not proxy_rows:
        proxy_availability = 'not_collected_in_source_runs'
    elif any(row['channel'] != 'unattributed_only' for row in proxy_rows):
        proxy_availability = 'partial_http_body_observation'
    else:
        proxy_availability = 'capture_without_attributed_flows'
    result = {'schema_version': 1, 'source_matrix': str(matrix_path),
              'matrix_sha256': hashlib.sha256(matrix_path.read_bytes()).hexdigest(),
              'statistic': 'Median of per-run duration-weighted measured-phase means; delta is median of linked per-run differences',
              'rows': rows, 'pairs': pairs, 'excluded': summary['excluded'],
              'http_400_count': http400, 'source_hashes': source_hashes,
              'proxy_observations': proxy_rows,
              'sdk_upload_availability': proxy_availability,
              'device_network_scope': 'Host/interface context only; excluded from SDK comparisons'}
    source_rows = []
    environment_rows = []
    for item in data:
        run, run_summary = item['run'], item['summary']
        dimensions = analyzed_statuses.get(run['run_id']) or status_dimensions(run, run_summary)
        source_rows.append({'run_id': run['run_id'], 'scenario': run.get('scenario'),
                            'baseline': run.get('baseline_run_id'), 'fixture': run.get('http_workload_id'),
                            **{key: status_value(dimensions[key], lang)
                               for key in ('execution', 'measurement', 'delivery', 'verdict')}})
        environment_rows.append({'run_id': run['run_id'], 'device': run.get('device'),
                                 'build': run.get('build_identity') or run.get('build_type'),
                                 'sdk_versions': sdk_versions_text(run), 'collector': run.get('measurement_contract')})
    result['status_dimensions_by_run'] = {
        item['run']['run_id']: analyzed_statuses.get(item['run']['run_id']) or
        status_dimensions(item['run'], item['summary']) for item in data}
    result['report_status'] = summary.get('report_status')
    t = lambda en, zh: localized(lang, en, zh)
    display_proxy_rows = [{**row,
                           'tx_coverage': t('Complete', '完整') if row['tx_coverage'] == 'complete' else t('Incomplete', '不完整'),
                           'rx_coverage': t('Complete', '完整') if row['rx_coverage'] == 'complete' else t('Incomplete', '不完整')}
                          for row in proxy_rows]
    groups = {
        'summary': [
            '<h1>' + t('iOS Network Comparison · Recomputed', 'iOS 网络对比 · 修正版') + '</h1>',
            *(['<div class="data-note">' + t('Synthetic preview; not performance acceptance.',
                                               '合成数据预览；不可用于性能验收。') + '</div>']
              if any(item['run'].get('synthetic') is True for item in data) else []),
            '<p>' + t('Recomputed from matrix raw data; original records are preserved. This report does not evaluate performance acceptance.',
                      '由矩阵原始数据重新计算，保留原始记录。此报告未评估性能验收。') + '</p>',
            '<div class="data-note">' + t(
                'Only matched-load business HTTP traffic is compared. Host interface counters are excluded from SDK overhead. '
                'mitmproxy shows partial HTTP body observations for attributable requests, not a whole-round SDK upload total.',
                '仅比较同负载的业务 HTTP 请求流量；宿主网络接口计数不用于 SDK 开销对比。'
                'mitmproxy 结果仅是可归属请求的部分 HTTP 正文观测，不是 SDK 整轮上传总量。') + '</div>',
        ],
        'environment': [table(environment_rows, [
            ('run_id', 'Run ID'), ('device', t('Device', '设备')), ('build', t('Build', '构建')),
            ('sdk_versions', t('SDK versions', 'SDK 版本')), ('collector', t('Measurement contract', '采集契约'))])],
        'cases': [table(source_rows, [
            ('run_id', 'Run ID'), ('scenario', t('Scenario', '场景')),
            ('baseline', t('Linked baseline', '配对基线')), ('fixture', t('Workload fixture', '负载标识'))])],
        'performance': [
            '<p>' + t('TX/RX rates are duration-weighted measured-phase means per run, then medians across runs. '
                       'Request counts and response-body bytes are per-run medians. Upload drain is excluded from these rates.',
                       '发送/接收速率：每轮采集阶段时长加权均值，再取重复轮次中位数。请求数与响应正文大小也是每轮的中位数。上传排空阶段不混入这些速率。') + '</p>',
            table(rows, [('scenario', t('Scenario', '场景')), ('rate', t('Requests/s', '请求/秒')),
                         ('runs', t('Valid runs', '有效轮次')),
                         ('http_requests', t('Successful requests/run', '每轮成功请求')),
                         ('response_body_bytes', t('Response body/run', '每轮响应正文')),
                         ('tx_kib_s', t('Business TX KiB/s', '业务 TX KiB/s')),
                         ('rx_kib_s', t('Business RX KiB/s', '业务 RX KiB/s'))]),
        ],
        'comparisons': [
            table(pairs, [('scenario', t('Scenario', '场景')), ('rate', t('Matched requests/s', '相同请求/秒')),
                          ('pairs', t('Analytical pairs', '分析配对')),
                          ('independent_baselines', t('Independent baselines', '独立基线')),
                          ('business_tx_delta_kib_s', t('Business TX delta KiB/s', '业务 TX 增量 KiB/s'))]),
            '<p>' + t('The business-request TX delta is not Log, RUM or Replay upload traffic. '
                       'Without whole-round delivery evidence it cannot establish strict SDK network overhead.',
                       '业务请求 TX 差值不等于 Log、RUM、Replay 的上传流量；缺少整轮送达证据，不能给出严格 SDK 流量开销结论。') + '</p>',
        ],
        'specialized': [
            '<h3>' + t('External proxy observations', '外部代理观测') + '</h3>',
            table(display_proxy_rows, [('run_id', 'Run ID'), ('channel', t('Endpoint', '端点类型')),
                                       ('flows', t('Attributed requests', '可归属请求')),
                                       ('tx_http_body_bytes', t('TX HTTP body bytes', 'TX HTTP 正文字节')),
                                       ('rx_http_body_bytes', t('RX HTTP body bytes', 'RX HTTP 正文字节')),
                                       ('tx_coverage', t('TX coverage', 'TX 覆盖')),
                                       ('rx_coverage', t('RX coverage', 'RX 覆盖')),
                                       ('unknown_flows', t('Unattributed', '无法归属')),
                                       ('mixed_flows', t('Mixed attribution', '混合归属'))])
            if proxy_rows else '<p class="muted">' + t('N/A — source runs have no mitmproxy observations.',
                                                        'N/A — 源运行没有 mitmproxy 观测。') + '</p>',
            '<p>' + t('Proxy observations omit HTTP headers, TLS/TCP overhead and bypassed traffic. '
                       'Automatic events and Replay may be unattributed. An HTTP response is not a backend ingestion receipt.',
                       '代理观测不含 HTTP 头部、TLS/TCP 开销或绕过代理的流量；自动事件与 Replay 可能无法归属。HTTP 响应也不是后端入库回执。') + '</p>',
            '<h3>' + t('Scope of the original Device Network chart', '原 Device Network 图的范围') + '</h3>',
            '<p>' + t('en*/pdp_ip* interface counters include unrelated host traffic and exclude loopback business requests. '
                       'They cannot be subtracted from a baseline to derive SDK traffic.',
                       'en*/pdp_ip* 接口总计数混入宿主进程流量，且排除了本地业务请求使用的回环接口；不能与基线相减得到 SDK 流量。') + '</p>',
        ],
        'correctness': [
            table(source_rows, [('run_id', 'Run ID'), ('execution', t('Execution', '执行')),
                                ('measurement', t('Measurement', '测量')),
                                ('delivery', t('Delivery', '上传')), ('verdict', t('Verdict', '结论'))]),
            '<p>' + t(f'SDK HTTP 400 count: {http400}. A transiently empty queue does not prove whole-round delivery. '
                       'N/A means unavailable, not zero traffic.',
                       f'SDK HTTP 400 记录数：{http400}。队列暂时为空不能证明整轮数据已送达。N/A 表示没有数据，不表示零流量。') + '</p>',
            table(rows, [('scenario', t('Scenario', '场景')), ('rate', t('Requests/s', '请求/秒')),
                         ('sdk_upload_bytes', t('Whole-round SDK upload bytes', 'SDK 整轮上传字节')),
                         ('combined_app_network_bytes', t('Business + SDK total bytes', '业务＋SDK 总字节'))]),
        ],
        'evidence': [
            '<p>' + t('The report retains per-run statuses, links and input SHA-256 hashes, including imported proxy evidence. '
                       'A whole-round conclusion still requires every SDK channel, retries and a verified final delivery boundary.',
                       '报告保留每轮状态、配对标识和输入文件 SHA-256；代理观测源文件也计入散列。'
                       '要得出整轮上传结论，仍需覆盖所有 SDK 通道、重试和最后送达边界的证据。') + '</p>',
            '<p><a href="network_summary.json">' + t('Download recomputed results and source SHA-256 hashes',
                                                       '下载重算结果与来源文件 SHA-256') + '</a></p>',
        ],
    }
    charts = []
    for rate in sorted({row['rate'] for row in rows}):
        selected = [row for row in rows if row['rate'] == rate]
        charts.append(chart({'title': t(f'Matched load {rate} requests/s · business traffic',
                                                       f'同负载 {rate} 次/秒 · 业务请求流量'), 'unit': ' B/s',
                                            'series': [{'key': 'tx', 'label': t('Business TX', '业务请求 TX'), 'scale': 1, 'color': '#b45309'},
                                                       {'key': 'rx', 'label': t('Business RX', '业务请求 RX'), 'scale': 1, 'color': '#0f766e'}],
                                            'note': t('Independent URLSession request metrics; excludes SDK upload requests.',
                                                      '独立请求的 URLSession 指标；不含 SDK 自身上传请求。')}, selected))
    if charts:
        groups['performance'].append(chart_grid(charts))
    output.mkdir(parents=True, exist_ok=True)
    (output / 'network_summary.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    report = output / 'network_report.html'
    report.write_text(document(t('iOS Network Comparison · Recomputed', 'iOS 网络对比 · 修正版'),
                               assemble_sections(groups, lang), lang=lang, language_switch=False))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--matrix', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--lang', choices=('en', 'zh'), default='zh')
    args = parser.parse_args()
    print(generate(args.matrix, args.output, lang=args.lang))
