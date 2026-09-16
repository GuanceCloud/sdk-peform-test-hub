#!/usr/bin/env python3
"""Compare App and desktop statistics from a disposable exported XCTest fixture."""
import argparse
import json
import math
from pathlib import Path

from generate_report import generate, load_run
from generate_matrix_report import run_statistics


def verify(directory):
    report = json.loads((directory / 'comparison_summary.json').read_text())
    if not report.get('cases'):
        raise ValueError('Fixture contains no cases to compare')
    checked = 0
    for case in report['cases']:
        path = (directory / case['path']).resolve()
        if not path.is_relative_to((directory / 'runs').resolve()):
            raise ValueError('Case path escapes fixture runs')
        generate(path, lang='zh')
        desktop = run_statistics(load_run(path))
        if not desktop['valid']:
            raise AssertionError(desktop['reasons'])
        mapping = {'cpu_pct': 'cpu_process_pct_total', 'cpu_peak': 'cpu_process_pct_total_max',
                   'footprint_bytes': 'memory_phys_footprint_bytes', 'footprint_peak': 'memory_phys_footprint_bytes_max',
                   'threads': 'thread_count', 'threads_peak': 'thread_count_max',
                   'fds': 'fd_count', 'actual_rate': 'actual_rate_per_second', 'samples': 'sample_count'}
        for key in ('disk_run_dir_bytes_start', 'disk_run_dir_bytes_end', 'disk_run_dir_bytes_growth',
                    'disk_usable_bytes_min', 'disk_observation_span_ms', 'disk_sample_count',
                    'network_process_rx_bytes_end', 'network_process_tx_bytes_end', 'throughput_ratio',
                    'log_count', 'rum_action_count', 'rum_resource_count', 'rum_error_count'):
            mapping[key] = key
        for prefix in ('sample_duration', 'sdk_api_duration', 'http_duration'):
            for q in ('p95', 'p99'):
                mapping[f'{prefix}_{q}_ms'] = f'{prefix}_{q}_ms'
        for native, key in mapping.items():
            a, b = case[native], desktop['metrics'][key]
            equal = a is None and b is None or (type(a) in (int, float) and type(b) in (int, float)
                                               and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9))
            if not equal:
                raise AssertionError(f'{case["case_id"]}: {native}: App={a}, desktop={b}')
            checked += 1
    return {'cases': len(report['cases']), 'checked_metrics': checked, 'status': 'passed'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fixture', type=Path)
    print(json.dumps(verify(parser.parse_args().fixture.resolve())))
