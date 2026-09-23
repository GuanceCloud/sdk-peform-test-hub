#!/usr/bin/env python3
"""Recompute a paired iOS network report from raw matrix runs, never edit reports."""
import argparse
import hashlib
import json
from pathlib import Path

from generate_matrix_report import summarize
from generate_report import load_run, table
from ios_report_presentation import chart
from report_presentation import document


def generate(matrix_path, output):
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
    source_hashes = {}
    for path in paths:
        for name in ('run.json', 'summary.json', 'resource_samples.jsonl', 'stress.jsonl', 'frame_samples.jsonl', 'compatibility.jsonl', 'replay_samples.jsonl', 'sdk_transport_receipts.jsonl', 'sdk-upload-errors.jsonl'):
            file = path / name
            if file.exists():
                source_hashes[f'{path.name}/{name}'] = hashlib.sha256(file.read_bytes()).hexdigest()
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
    result = {'schema_version': 1, 'source_matrix': str(matrix_path),
              'matrix_sha256': hashlib.sha256(matrix_path.read_bytes()).hexdigest(),
              'statistic': 'Median of per-run duration-weighted measured-phase means; delta is median of linked per-run differences',
              'rows': rows, 'pairs': pairs, 'excluded': summary['excluded'],
              'http_400_count': http400, 'source_hashes': source_hashes,
              'sdk_upload_availability': 'not_collected_in_source_runs',
              'device_network_scope': 'Host/interface context only; excluded from SDK comparisons'}
    sections = ['<h1>iOS 网络对比 · 修正版</h1>',
                '<p>由矩阵原始数据重新计算，未修改原始记录或原报告。模拟器 Debug 测试。</p>',
                '<div class="data-note">仅比较同负载的业务 HTTP 请求流量。Light 使用 20 次/秒基线，Medium 使用 80 次/秒基线；不将三者视为相同基础流量。宿主网络接口计数不用于 SDK 开销对比。</div>',
                '<h2>同负载配对结果</h2>',
                '<p>发送/接收速率：每轮采集阶段时长加权均值，再取重复轮次中位数。请求数与响应正文大小也是每轮的中位数。上传排空阶段不混入这些速率。</p>',
                table(rows, [('scenario', '场景'), ('rate', '请求/秒'), ('runs', '有效轮次'), ('http_requests', '每轮成功请求'),
                             ('response_body_bytes', '每轮响应正文'), ('tx_kib_s', '业务 TX KiB/s'), ('rx_kib_s', '业务 RX KiB/s')])]
    for rate in sorted({row['rate'] for row in rows}):
        selected = [row for row in rows if row['rate'] == rate]
        sections.append(chart({'title': f'同负载 {rate} 次/秒 · 业务请求流量', 'unit': ' B/s',
                               'series': [{'key': 'tx', 'label': '业务请求 TX', 'scale': 1, 'color': '#b45309'},
                                          {'key': 'rx', 'label': '业务请求 RX', 'scale': 1, 'color': '#0f766e'}],
                               'note': '独立请求的 URLSession 指标，包含请求/响应头与正文，不含 SDK 自身上传请求。'}, selected))
    sections += ['<h2>SDK 开启前后的业务请求差值</h2>',
                 table(pairs, [('scenario', '场景'), ('rate', '相同请求/秒'), ('pairs', '有效配对'),
                               ('independent_baselines', '独立基线'), ('business_tx_delta_kib_s', '业务 TX 增量 KiB/s')]),
                 '<p>业务请求 TX 增量与 SDK 添加 Trace 请求头相符；不能将它当作 Log、RUM、Replay 的上传流量。</p>',
                 '<h2>SDK 上传数据：本次未采集</h2>',
                 table(rows, [('scenario', '场景'), ('rate', '请求/秒'), ('sdk_upload_bytes', 'SDK 上传字节'),
                              ('combined_app_network_bytes', '业务＋SDK 总字节')]),
                 f'<p>SDK HTTP 400 记录数：{http400}。队列排空表明测试可以继续，但不能反推上传字节数。N/A 表示没有数据，不表示零流量。</p>',
                 '<p>要完成 SDK 上传总量对比，需要新增 SDK 请求字节采集并重跑，覆盖采集期与排空期。本报告没有用宿主流量、数据库大小或 HTTP 400 响应正文替代该指标。</p>',
                 '<h2>原 Device Network 图为何不用于比较</h2>',
                 '<p>该图来自 en*/pdp_ip* 接口总计数，混入 Mac 宿主其他进程流量，且排除了本地业务请求所用的回环接口。原图还仅展示轻负载基线，并拼接不同轮次的采集阶段。因此不能把基线高峰解释为业务负载，更不能与 Light/Medium 相减得到 SDK 流量。</p>',
                 '<h2>数据来源</h2>',
                 table([{'run_id': item['run']['run_id'], 'scenario': item['run']['scenario'],
                         'baseline': item['run'].get('baseline_run_id'), 'fixture': item['run'].get('http_workload_id'),
                         'status': item['summary']['status']} for item in data],
                       [('run_id', 'Run ID'), ('scenario', '场景'), ('baseline', '配对基线'), ('fixture', '负载标识'), ('status', '状态')]),
                 '<p><a href="network_summary.json">下载重算结果与来源文件 SHA-256</a></p>']
    output.mkdir(parents=True, exist_ok=True)
    (output / 'network_summary.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    report = output / 'network_report.html'
    report.write_text(document('iOS 网络对比 · 修正版', sections, lang='zh'))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--matrix', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    print(generate(args.matrix, args.output))
