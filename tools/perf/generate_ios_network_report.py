#!/usr/bin/env python3
"""Recompute a paired iOS network report from raw matrix runs, never edit reports."""
import argparse
import hashlib
import json
from pathlib import Path

from generate_matrix_report import summarize, traffic_repetition_groups
from generate_report import load_run, table
from measurement_contract import status_dimensions
from report_presentation import assessment_card, document, status_value, sdk_versions_text
from report_sections import assemble_sections
from sdk_traffic import matrix_traffic_presentation, render_matrix_report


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
        for name in ('run.json', 'summary.json', 'resource_samples.jsonl', 'stress.jsonl', 'frame_samples.jsonl', 'compatibility.jsonl', 'replay_samples.jsonl', 'sdk_transport_receipts.jsonl', 'sdk-upload-errors.jsonl', 'sdk_diagnostics.json', 'process-network/samples.jsonl', 'process-network/metadata.json'):
            file = path / name
            if file.exists():
                source_hashes[f'{path.name}/{name}'] = hashlib.sha256(file.read_bytes()).hexdigest()
    proxy_rows = proxy_observations(paths, source_hashes)
    traffic_records = summary.get('sdk_traffic', [])
    traffic_groups = traffic_repetition_groups(summary['groups']) if traffic_records else []
    traffic_pairs = {row['run_id']: row.get('pair', {}) for row in summary.get('runs', [])}
    traffic_view = matrix_traffic_presentation(traffic_records, lang,
                                              baseline_pairs=traffic_pairs, repetition_groups=traffic_groups)
    traffic_cases = {row['case_id']: row for row in (traffic_view or {}).get('cases', [])}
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
        observed = traffic_cases.get(group.get('group_id'), {}).get('metrics', {})
        sdk_body, total = observed.get('sdk_http_body', {}), observed.get('uid', {})
        # Compatibility alias covers SDK HTTP bodies (TX + RX), not wire bytes.
        # A partial observation has a subtotal but cannot supply a complete total.
        sdk_complete = (sdk_body.get('status') == 'complete'
                        and sdk_body.get('statistics', {}).get('count') == len(group['run_ids']))
        row['sdk_upload_bytes'] = sdk_body.get('value') if sdk_complete else None
        row['sdk_http_body_observation'] = sdk_body
        row['combined_app_network_bytes'] = (total.get('value') if total.get('status') == 'complete'
                                             and total.get('scope') in ('process', 'application_uid') else None)
        row['total_network_observation'] = total
        rows.append(row)
        if scenario != 'baseline':
            delta = group['paired_deltas'].get('network_workload_tx_bytes_per_sec_delta', {}).get('median')
            pairs.append({'scenario': scenario, 'rate': rate, 'pairs': group['paired_repetitions'],
                          'independent_baselines': group['independent_baselines'],
                          'business_tx_delta_kib_s': delta / 1024 if delta is not None else None,
                          'sdk_upload_bytes': row['sdk_upload_bytes'], 'concerns': group['concerns']})
    rows.sort(key=lambda row: (row['rate'], row['scenario'] != 'baseline'))
    http400 = sum(item['summary'].get('upload_completion', {}).get('http_400_count', 0) for item in data)
    if not proxy_rows:
        proxy_availability = 'not_collected_in_source_runs'
    elif any(row['channel'] != 'unattributed_only' for row in proxy_rows):
        proxy_availability = 'partial_http_body_observation'
    else:
        proxy_availability = 'capture_without_attributed_flows'
    sdk_cases = [row for row in rows if str(row['scenario']).startswith('sdk_')]
    sdk_statuses = [('complete' if row['sdk_upload_bytes'] is not None else 'partial')
                    if row['sdk_http_body_observation'].get('status') == 'complete'
                    else row['sdk_http_body_observation'].get('status') for row in sdk_cases]
    sdk_availability = ('complete_http_body_observation' if sdk_statuses and all(status == 'complete' for status in sdk_statuses)
                        else 'partial_http_body_observation' if any(status in ('complete', 'partial') for status in sdk_statuses)
                        else proxy_availability)
    result = {'schema_version': 1, 'source_matrix': str(matrix_path),
              'matrix_sha256': hashlib.sha256(matrix_path.read_bytes()).hexdigest(),
              'statistic': 'Median of per-run duration-weighted measured-phase means; delta is median of linked per-run differences',
              'rows': rows, 'pairs': pairs, 'excluded': summary['excluded'],
              'http_400_count': http400, 'source_hashes': source_hashes,
              'proxy_observations': proxy_rows,
              'sdk_upload_availability': sdk_availability, 'proxy_availability': proxy_availability,
              'sdk_upload_bytes_scope': 'SDK HTTP bodies TX + RX; recorded measured or measurement-through-drain window',
              'traffic_evidence': traffic_records,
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
    groups = {
        'summary': [
            '<h1>' + t('iOS Network Comparison · Recomputed', 'iOS 网络对比 · 修正版') + '</h1>',
            assessment_card(result['report_status'], lang),
            *(['<div class="data-note">' + t('Synthetic preview; not performance acceptance.',
                                               '合成数据预览；不可用于性能验收。') + '</div>']
              if any(item['run'].get('synthetic') is True for item in data) else []),
            '<p>' + t('Recomputed from matrix raw data; original records are preserved. Performance assessment uses the shared matrix analysis.',
                      '由矩阵原始数据重新计算，保留原始记录。性能评估沿用共享矩阵分析结果。') + '</p>',
            '<div class="data-note">' + t(
                'Network comparison shows application total traffic, SDK HTTP bodies and bandwidth. Detailed transport observations remain in network_summary.json.',
                '网络对比展示应用总流量、SDK HTTP 正文与带宽；传输细项保留在 network_summary.json。') + '</div>',
        ],
        'environment': [table(environment_rows, [
            ('run_id', 'Run ID'), ('device', t('Device', '设备')), ('build', t('Build', '构建')),
            ('sdk_versions', t('SDK versions', 'SDK 版本')), ('collector', t('Measurement contract', '采集契约'))])],
        'cases': [table(source_rows, [
            ('run_id', 'Run ID'), ('scenario', t('Scenario', '场景')),
            ('baseline', t('Linked baseline', '配对基线')), ('fixture', t('Workload fixture', '负载标识'))])],
        'performance': [render_matrix_report(traffic_records, lang, baseline_pairs=traffic_pairs,
                                             repetition_groups=traffic_groups)],
        'comparisons': [],
        'specialized': [],
        'correctness': [
            table(source_rows, [('run_id', 'Run ID'), ('execution', t('Execution', '执行')),
                                ('measurement', t('Measurement', '测量')),
                                ('delivery', t('Delivery', '上传')), ('verdict', t('Verdict', '结论'))]),
            '<p>' + t(f'SDK HTTP 400 count: {http400}. A transiently empty queue does not prove whole-round delivery. '
                       'N/A means unavailable, not zero traffic.',
                       f'SDK HTTP 400 记录数：{http400}。队列暂时为空不能证明整轮数据已送达。N/A 表示没有数据，不表示零流量。') + '</p>',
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
