#!/usr/bin/env python3
import argparse
import html
import json
import pathlib
import re
import sys
from datetime import datetime


# Shared with the host-side adapters and bundled into the iOS app.
REPORT_STYLE = pathlib.Path(__file__).with_name("report.css").read_text(encoding="utf-8")

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[4] / "tools" / "perf"))
from sdk_traffic import (load_sdk_traffic, comparison_charts as sdk_traffic_comparison_charts,
                         render_html as sdk_traffic_html, render_overview as sdk_traffic_overview,
                         traffic_totals_chart)
from measurement_contract import android_resource_summary, contract, duration_statistics, GENERATOR_VERSION

RUN_MARKER_FILES = (
    "run.json",
    "summary.json",
    "stress.jsonl",
    "compatibility.jsonl",
    "resource_samples.jsonl",
    "resource_summary.json",
)

SUPPORTED_LANGS = ("en", "zh")

HTML_TEXT = {
    "en": {
        "unsupported": "unsupported",
        "stress_throughput_title": "Stress Throughput: Target vs Actual",
        "target_sample_rate": "Target sample/s",
        "actual_sample_rate": "Actual sample/s",
        "stress_throughput_note": "Directly compares target and actual rates to identify where throughput starts to diverge.",
        "stress_ratio_title": "Stress Completion Ratio",
        "actual_target_ratio": "Actual / target",
        "stress_ratio_note": "A ratio below target only means that throughput diverged; resource curves and log signals are needed for root cause analysis.",
        "api_tail_latency_title": "Sample Tail Duration (including HTTP)",
        "api_tail_latency_note": "Whole sample duration includes HTTP waiting and response reading; it cannot identify SDK API blocking.",
        "sdk_event_volume_title": "SDK Event Volume",
        "sdk_event_volume_note": "Counts by module help translate sample/s into the actual amount of SDK data processed.",
        "scenario_cpu_title": "Scenario CPU",
        "scenario_cpu_note": "Scenario-level process CPU as a percentage of all CPU cores.",
        "scenario_memory_title": "Scenario Memory",
        "scenario_memory_note": "PSS shows actual app memory usage at different stress levels.",
        "scenario_uid_network_title": "Scenario UID Network",
        "scenario_uid_network_note": "UID network traffic helps separate network transfer pressure from local CPU/cache pressure.",
        "threads_fds_title": "Threads and File Descriptors",
        "threads_fds_note": "Thread and FD counts show whether runtime handles grow with stress level.",
        "estimated_overhead_title": "Estimated Overhead vs Baseline",
        "estimated_overhead_note": "Baseline-relative deltas make concrete values easier to reuse in the Word report.",
        "handle_delta_title": "Runtime Handle Delta vs Baseline",
        "handle_delta_note": "Thread and FD deltas indicate whether SDK stress scenarios consume additional system handles.",
        "no_enabled_modules": "no enabled modules recorded",
        "data_note_label": "Scope: ",
        "data_note": "This HTML report is a data chart and evidence page. It shows run artifacts, trend charts, and raw tables only. Use {word_link} for analysis, integration parameters, and SDK configuration recommendations.",
        "card_run": "Run",
        "card_device": "Device",
        "card_sdk_modules": "SDK Modules",
        "card_stress_data": "Stress Data",
        "card_baseline_ratio": "Baseline Ratio",
        "card_sdk_ceiling": "SDK Ceiling",
        "card_resource_samples": "Resource Samples",
        "card_compatibility": "Compatibility",
        "status_duration": "status={status}, duration={duration}",
        "sdk_config_detail": "pageSize={page_size}, sleep={sleep_ms}ms, logSample={log_sample}, traceSample={trace_sample}",
        "stress_samples_value": "{count} samples",
        "completed_scenarios_detail": "{count} completed scenarios, records/sample≈{records_per_sample:.2f}",
        "baseline_detail": "actual={actual:.2f}/s, target={target:.0f}/s",
        "no_sdk_scenario": "no SDK scenario",
        "resource_detail": "CPU max={cpu_max}, PSS max={pss_max}",
        "compatibility_value": "{passed}/{total} passed",
        "compatibility_detail": "failed={failed}, unsupported={unsupported}, skipped={skipped}",
        "device_low": "Low-end/legacy device",
        "device_lower": "Lower-end device",
        "device_regular": "Standard device",
        "device_no_low_signals": "no obvious low-end signals",
        "cpu_usage_title": "CPU Usage",
        "memory_title": "Memory",
        "app_uid_network_title": "App UID Network",
        "device_network_title": "Device Network",
        "run_output_size_title": "Run Output Size",
        "sdk_inner_log_signals": "SDK Inner Log Signals",
        "signal": "Signal",
        "count": "Count",
        "evidence_scope": "Evidence scope",
        "sync_poll_ready_scope": "Sync polling task start signal",
        "log_cache_insert_scope": "Log cache write success signal",
        "log_batch_prepared_scope": "Log batch preparation signal",
        "upload_url_missing_scope": "Upload URL missing; sync was short-circuited in this run",
        "sync_upload_success_scope": "Real network sync success signal; blocked means it was short-circuited by a missing upload URL",
        "session_replay_start_stop_scope": "Session Replay recording start/stop signal",
        "session_replay_new_view_scope": "Session Replay segment/view record signal",
        "session_replay_upload_scope": "Session Replay real upload result; not observed means no upload result was observed in this run",
        "session_replay_invalid_context_scope": "Replay invalid RUM context signal",
        "cache_drop_scope": "Cache-limit discard signal",
        "file_lock_failed_scope": "File lock or write failure signal",
        "old_run_refs_scope": "Residual references to older run IDs",
        "resource_evidence": "Resource Evidence",
        "scenario_comparison": "Scenario Comparison",
        "estimated_overhead": "Estimated Overhead",
        "time_series": "Time Series",
        "summary": "Summary",
        "scenario_breakdown": "Scenario Breakdown",
        "overhead_vs_baseline": "Estimated SDK Monitoring Overhead vs Baseline",
        "samples": "Samples",
        "metric": "Metric",
        "value": "Value",
        "scenario": "Scenario",
        "cpu_avg": "CPU avg",
        "cpu_max": "CPU max",
        "pss_avg": "PSS avg",
        "pss_max": "PSS max",
        "uid_traffic": "UID traffic",
        "uid_traffic_avg": "UID traffic avg",
        "device_traffic": "Device traffic",
        "device_traffic_avg": "Device traffic avg",
        "run_dir": "Run dir",
        "threads_max": "Threads max",
        "fds_max": "FDs max",
        "cpu_avg_delta": "CPU avg delta",
        "single_core_cpu_avg_delta": "Single-core CPU avg delta",
        "pss_avg_delta": "PSS avg delta",
        "pss_max_delta": "PSS max delta",
        "java_heap_max_delta": "Java heap max delta",
        "native_heap_max_delta": "Native heap max delta",
        "uid_traffic_avg_delta": "UID traffic avg delta",
        "threads_max_delta": "Threads max delta",
        "fds_max_delta": "FDs max delta",
        "elapsed_since_start": "Elapsed since start",
        "cpu_total": "CPU total",
        "cpu_single_core": "CPU single core",
        "pss": "PSS",
        "java_heap": "Java heap",
        "native_heap": "Native heap",
        "usable_disk": "Usable disk",
        "uid_rx_s": "UID RX/s",
        "uid_tx_s": "UID TX/s",
        "device_rx_s": "Device RX/s",
        "device_tx_s": "Device TX/s",
        "threads": "Threads",
        "fds": "FDs",
        "resource_missing": "No resource metrics found. Generate a new run with an APK that writes resource_samples.jsonl and resource_summary.json.",
        "report_title": "FT Perf Data Report",
        "generated_from": "Generated from structured run artifacts under {run_dir}",
        "stress_evidence": "Stress Evidence",
        "compatibility": "Compatibility",
        "case": "Case",
        "status": "Status",
        "reason": "Reason",
        "raw_tables": "Raw Tables",
        "stress_raw_rows": "Stress Raw Rows",
        "phase": "Phase",
        "logs": "Logs",
        "rum_actions": "RUM actions",
        "rum_resources": "RUM resources",
        "rum_errors": "RUM errors",
        "errors": "Errors",
        "actual_per_s": "Actual /s",
        "p95_ns": "P95 ns",
        "p99_ns": "P99 ns",
        "raw_json": "Raw JSON",
        "run": "Run",
    },
    "zh": {
        "unsupported": "不支持",
        "stress_throughput_title": "压力吞吐：目标与实际",
        "target_sample_rate": "目标 sample/s",
        "actual_sample_rate": "实际 sample/s",
        "stress_throughput_note": "目标速率与实际完成速率的直接对照，用于判断哪一档开始出现吞吐偏离。",
        "stress_ratio_title": "压力达成率",
        "actual_target_ratio": "实际 / 目标",
        "stress_ratio_note": "达成率低于目标时，仅表示该场景出现吞吐偏离，具体原因需要结合资源曲线和日志信号。",
        "api_tail_latency_title": "Sample 长尾耗时（包含 HTTP）",
        "api_tail_latency_note": "整次 sample 包含 HTTP 等待和响应读取，不能据此判定 SDK API 阻塞。",
        "sdk_event_volume_title": "SDK 数据量",
        "sdk_event_volume_note": "不同模块产生的数据条数，用于把 sample/s 转换成 SDK 实际处理的数据量。",
        "scenario_cpu_title": "场景 CPU",
        "scenario_cpu_note": "按场景聚合的进程 CPU，占所有 CPU 核总量的百分比。",
        "scenario_memory_title": "场景内存",
        "scenario_memory_note": "PSS 用于观察 App 在不同压测档位下的实际内存占用。",
        "scenario_uid_network_title": "场景 UID 网络",
        "scenario_uid_network_note": "UID 网络流量用于区分网络传输压力与本地 CPU/缓存处理压力。",
        "threads_fds_title": "线程与文件描述符",
        "threads_fds_note": "线程数和 FD 数用于观察资源占用是否随压测档位同步增长。",
        "estimated_overhead_title": "相对 baseline 的估算开销",
        "estimated_overhead_note": "以 baseline 为参照的增量视图，便于 Word 报告引用具体差值。",
        "handle_delta_title": "相对 baseline 的运行时句柄增量",
        "handle_delta_note": "线程和 FD 增量用于确认 SDK 压测场景是否额外占用系统句柄。",
        "no_enabled_modules": "未记录启用模块",
        "data_note_label": "定位：",
        "data_note": "本 HTML 是数据图表与证据页，只展示 run 产物、趋势图和原始表格；具体分析、接入参数和 SDK 配置建议请以 {word_link} 为准。",
        "card_run": "Run",
        "card_device": "设备",
        "card_sdk_modules": "SDK 模块",
        "card_stress_data": "压力数据",
        "card_baseline_ratio": "Baseline 达成率",
        "card_sdk_ceiling": "SDK 天花板",
        "card_resource_samples": "资源采样",
        "card_compatibility": "兼容性",
        "status_duration": "状态={status}, 耗时={duration}",
        "sdk_config_detail": "pageSize={page_size}, sleep={sleep_ms}ms，Log采样={log_sample}，Trace采样={trace_sample}",
        "stress_samples_value": "{count} samples",
        "completed_scenarios_detail": "{count} 个完成场景，records/sample≈{records_per_sample:.2f}",
        "baseline_detail": "实际={actual:.2f}/s，目标={target:.0f}/s",
        "no_sdk_scenario": "未记录 SDK 场景",
        "resource_detail": "CPU 峰值={cpu_max}，PSS 峰值={pss_max}",
        "compatibility_value": "{passed}/{total} 通过",
        "compatibility_detail": "失败={failed}，不支持={unsupported}，跳过={skipped}",
        "device_low": "低性能/老旧设备",
        "device_lower": "偏低性能设备",
        "device_regular": "常规设备",
        "device_no_low_signals": "未命中明显低端信号",
        "cpu_usage_title": "CPU 使用率",
        "memory_title": "内存",
        "app_uid_network_title": "App UID 网络",
        "device_network_title": "设备网络",
        "run_output_size_title": "Run 输出大小",
        "sdk_inner_log_signals": "SDK 内部日志信号",
        "signal": "信号",
        "count": "观测",
        "evidence_scope": "影响判断",
        "sync_poll_ready_scope": "同步轮询任务启动信号",
        "log_cache_insert_scope": "日志缓存写入成功信号",
        "log_batch_prepared_scope": "日志批次准备发送信号",
        "upload_url_missing_scope": "上传地址缺失；本次同步被短路",
        "sync_upload_success_scope": "真实网络同步成功信号；blocked 表示已被上传地址缺失短路",
        "session_replay_start_stop_scope": "Session Replay 录制启停信号",
        "session_replay_new_view_scope": "Session Replay 片段/视图记录信号",
        "session_replay_upload_scope": "Session Replay 真实上传结果信号；not observed 表示本次未观察到上传结果",
        "session_replay_invalid_context_scope": "Replay 无有效 RUM context 信号",
        "cache_drop_scope": "缓存上限触发丢弃信号",
        "file_lock_failed_scope": "文件锁或写入失败相关信号",
        "old_run_refs_scope": "历史 run_id 残留引用",
        "resource_evidence": "资源证据",
        "scenario_comparison": "场景对比",
        "estimated_overhead": "估算开销",
        "time_series": "时序图",
        "summary": "汇总",
        "scenario_breakdown": "场景拆分",
        "overhead_vs_baseline": "相对 baseline 的 SDK 监测开销估算",
        "samples": "采样",
        "metric": "指标",
        "value": "值",
        "scenario": "场景",
        "cpu_avg": "CPU 均值",
        "cpu_max": "CPU 峰值",
        "pss_avg": "PSS 均值",
        "pss_max": "PSS 峰值",
        "uid_traffic": "UID 流量",
        "uid_traffic_avg": "UID 平均流量",
        "device_traffic": "设备流量",
        "device_traffic_avg": "设备平均流量",
        "run_dir": "Run 目录",
        "threads_max": "线程峰值",
        "fds_max": "FD 峰值",
        "cpu_avg_delta": "CPU 均值增量",
        "single_core_cpu_avg_delta": "单核 CPU 均值增量",
        "pss_avg_delta": "PSS 均值增量",
        "pss_max_delta": "PSS 峰值增量",
        "java_heap_max_delta": "Java heap 峰值增量",
        "native_heap_max_delta": "Native heap 峰值增量",
        "uid_traffic_avg_delta": "UID 平均流量增量",
        "threads_max_delta": "线程峰值增量",
        "fds_max_delta": "FD 峰值增量",
        "elapsed_since_start": "距离开始时间",
        "cpu_total": "CPU 总量",
        "cpu_single_core": "单核 CPU",
        "pss": "PSS",
        "java_heap": "Java heap",
        "native_heap": "Native heap",
        "usable_disk": "可用磁盘",
        "uid_rx_s": "UID RX/s",
        "uid_tx_s": "UID TX/s",
        "device_rx_s": "设备 RX/s",
        "device_tx_s": "设备 TX/s",
        "threads": "线程",
        "fds": "FD",
        "resource_missing": "未找到资源指标。请使用会写入 resource_samples.jsonl 和 resource_summary.json 的 APK 重新生成 run。",
        "report_title": "FT Perf 数据报告",
        "generated_from": "由结构化 run 产物生成：{run_dir}",
        "stress_evidence": "压力证据",
        "compatibility": "兼容性",
        "case": "用例",
        "status": "状态",
        "reason": "原因",
        "raw_tables": "原始表格",
        "stress_raw_rows": "压力原始行",
        "phase": "阶段",
        "logs": "Logs",
        "rum_actions": "RUM actions",
        "rum_resources": "RUM resources",
        "rum_errors": "RUM errors",
        "errors": "错误",
        "actual_per_s": "实际 /s",
        "p95_ns": "P95 ns",
        "p99_ns": "P99 ns",
        "raw_json": "原始 JSON",
        "run": "Run",
    },
}


def normalize_lang(lang):
    lang = (lang or "en").lower()
    if lang not in SUPPORTED_LANGS:
        raise ValueError(f"Unsupported language: {lang}. Supported languages: {', '.join(SUPPORTED_LANGS)}")
    return lang


def tr(lang, key):
    return HTML_TEXT[normalize_lang(lang)][key]


def local_text(lang, en, zh):
    return zh if normalize_lang(lang) == "zh" else en


def th_row(labels):
    return "<tr>" + "".join(f"<th>{html.escape(label)}</th>" for label in labels) + "</tr>"


def read_json(path):
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path):
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def fmt_float(value, digits=2):
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "N/A"


def fmt_percent(value):
    formatted = fmt_float(value)
    return f"{formatted}%" if formatted != "N/A" else "N/A"


def fmt_kb_as_mb(value):
    try:
        size = float(value)
    except (TypeError, ValueError):
        return "N/A"
    sign = "-" if size < 0 else ""
    return f"{sign}{abs(size) / 1024:.2f} MiB"


def fmt_bytes(value):
    try:
        size = float(value)
    except (TypeError, ValueError):
        return "N/A"
    if size < 0:
        return "unsupported"
    return fmt_signed_bytes(size)


def fmt_signed_bytes(value):
    try:
        size = float(value)
    except (TypeError, ValueError):
        return "N/A"
    sign = "-" if size < 0 else ""
    size = abs(size)
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    unit = 0
    while size >= 1024 and unit < len(units) - 1:
        size /= 1024
        unit += 1
    return f"{sign}{size:.2f} {units[unit]}"


def fmt_bytes_per_sec(value):
    try:
        size = float(value)
    except (TypeError, ValueError):
        return "N/A"
    if size < 0:
        return "unsupported"
    return f"{fmt_signed_bytes(size)}/s"


def fmt_signed_bytes_per_sec(value):
    formatted = fmt_signed_bytes(value)
    return f"{formatted}/s" if formatted != "N/A" else "N/A"


def fmt_signed_percent(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "N/A"
    return f"{number:.2f} pp"


def metric_row(label, value):
    return f"<tr><td>{html.escape(label)}</td><td>{html.escape(str(value))}</td></tr>"


def resource_summary_rows_html(resource_summary, lang):
    rows = [
        (tr(lang, "samples"), resource_summary.get("sample_count", "")),
        (local_text(lang, "Aggregation", "统计方式"), resource_summary.get("aggregation", "legacy / unrecorded")),
        (local_text(lang, "Measured coverage (ms)", "Measured 覆盖时长（ms）"), resource_summary.get("coverage_ms", "N/A")),
        (local_text(lang, "CPU cores", "CPU 核数"), resource_summary.get("cpu_core_count", "")),
        (local_text(lang, "CPU avg (total device)", "CPU 均值（设备总量）"), fmt_percent(resource_summary.get("cpu_process_pct_total_avg"))),
        (local_text(lang, "CPU max (total device)", "CPU 峰值（设备总量）"), fmt_percent(resource_summary.get("cpu_process_pct_total_max"))),
        (local_text(lang, "CPU avg (single core)", "CPU 均值（单核）"), fmt_percent(resource_summary.get("cpu_process_pct_single_core_avg"))),
        (local_text(lang, "CPU max (single core)", "CPU 峰值（单核）"), fmt_percent(resource_summary.get("cpu_process_pct_single_core_max"))),
        (tr(lang, "pss_avg"), fmt_kb_as_mb(resource_summary.get("memory_pss_kb_avg"))),
        (tr(lang, "pss_max"), fmt_kb_as_mb(resource_summary.get("memory_pss_kb_max"))),
        (local_text(lang, "Private dirty max", "Private dirty 峰值"), fmt_kb_as_mb(resource_summary.get("memory_private_dirty_kb_max"))),
        (local_text(lang, "Java heap max", "Java heap 峰值"), fmt_bytes(resource_summary.get("memory_java_heap_used_bytes_max"))),
        (local_text(lang, "Native heap max", "Native heap 峰值"), fmt_bytes(resource_summary.get("memory_native_heap_allocated_bytes_max"))),
        (local_text(lang, "Run dir start", "Run 目录起始大小"), fmt_bytes(resource_summary.get("disk_run_dir_bytes_start"))),
        (local_text(lang, "Run dir end", "Run 目录结束大小"), fmt_bytes(resource_summary.get("disk_run_dir_bytes_end"))),
        (local_text(lang, "Run dir max", "Run 目录峰值"), fmt_bytes(resource_summary.get("disk_run_dir_bytes_max"))),
        (local_text(lang, "Min usable disk", "最低可用磁盘"), fmt_bytes(resource_summary.get("disk_usable_bytes_min"))),
        (local_text(lang, "UID network supported", "支持 UID 网络指标"), resource_summary.get("network_uid_supported", "")),
        (local_text(lang, "UID RX", "UID RX"), fmt_bytes(resource_summary.get("network_uid_rx_bytes_delta_sum"))),
        (local_text(lang, "UID TX", "UID TX"), fmt_bytes(resource_summary.get("network_uid_tx_bytes_delta_sum"))),
        (local_text(lang, "UID traffic total", "UID 总流量"), fmt_bytes(resource_summary.get("network_uid_total_bytes_delta_sum"))),
        (tr(lang, "uid_traffic_avg"), fmt_bytes_per_sec(resource_summary.get("network_uid_total_bytes_per_sec_avg"))),
        (local_text(lang, "UID traffic max", "UID 流量峰值"), fmt_bytes_per_sec(resource_summary.get("network_uid_total_bytes_per_sec_max"))),
        (local_text(lang, "Device network supported", "支持设备网络指标"), resource_summary.get("network_total_supported", "")),
        (local_text(lang, "Device RX", "设备 RX"), fmt_bytes(resource_summary.get("network_total_rx_bytes_delta_sum"))),
        (local_text(lang, "Device TX", "设备 TX"), fmt_bytes(resource_summary.get("network_total_tx_bytes_delta_sum"))),
        (local_text(lang, "Device traffic total", "设备总流量"), fmt_bytes(resource_summary.get("network_total_bytes_delta_sum"))),
        (tr(lang, "device_traffic_avg"), fmt_bytes_per_sec(resource_summary.get("network_total_bytes_per_sec_avg"))),
        (local_text(lang, "Device traffic max", "设备流量峰值"), fmt_bytes_per_sec(resource_summary.get("network_total_bytes_per_sec_max"))),
        (tr(lang, "threads_max"), resource_summary.get("thread_count_max", "")),
        (tr(lang, "fds_max"), resource_summary.get("fd_count_max", "")),
    ]
    return "\n".join(metric_row(label, value) for label, value in rows)


def numeric_value(row, key, scale=1.0):
    try:
        value = float(row.get(key))
    except (TypeError, ValueError):
        return None
    if value < 0:
        return None
    return value * scale


def fmt_seconds(value):
    try:
        return f"{float(value):.1f}s"
    except (TypeError, ValueError):
        return ""


def fmt_elapsed_ms(value):
    try:
        return f"{float(value) / 1000:.2f}s"
    except (TypeError, ValueError):
        return ""


def fmt_mb_value(value):
    try:
        return f"{float(value):.1f} MB"
    except (TypeError, ValueError):
        return ""


def fmt_memory_mb(value):
    try:
        return f"{float(value):.0f} MB"
    except (TypeError, ValueError):
        return ""


def fmt_count(value):
    try:
        return f"{float(value):.0f}"
    except (TypeError, ValueError):
        return ""


def svg_text(x, y, value, size=11, color="#5f6368", anchor="start"):
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{color}" '
        f'text-anchor="{anchor}">{html.escape(str(value))}</text>'
    )


def series_points(rows, key, scale):
    points = []
    for row in rows:
        x = numeric_value(row, "elapsed_ms", 0.001)
        y = numeric_value(row, key, scale)
        if x is None or y is None:
            continue
        points.append((x, y))
    return points


def scenario_bands(rows, x_min, x_max, left, top, plot_width, plot_height):
    if not rows or x_max <= x_min:
        return ""
    bands = []
    current = None
    start = None
    last = None
    for row in rows:
        scenario = str(row.get("scenario", "unknown"))
        elapsed = numeric_value(row, "elapsed_ms", 0.001)
        if elapsed is None:
            continue
        if current is None:
            current = scenario
            start = elapsed
        elif scenario != current:
            bands.append((current, start, last if last is not None else elapsed))
            current = scenario
            start = elapsed
        last = elapsed
    if current is not None and start is not None and last is not None:
        bands.append((current, start, last))

    palette = ["#f8fbff", "#fff8ed", "#f4fbf7", "#fff5f7", "#f8f7ff"]
    parts = []
    for index, (scenario, start_s, end_s) in enumerate(bands):
        start_s = max(x_min, start_s)
        end_s = min(x_max, max(end_s, start_s + 0.001))
        x = left + (start_s - x_min) / (x_max - x_min) * plot_width
        width = max(2, (end_s - start_s) / (x_max - x_min) * plot_width)
        fill = palette[index % len(palette)]
        label_x = x + min(width / 2, 58)
        parts.append(f'<rect x="{x:.1f}" y="{top:.1f}" width="{width:.1f}" height="{plot_height:.1f}" fill="{fill}"/>')
        if width > 42:
            parts.append(svg_text(label_x, top + 14, scenario, size=10, color="#7a8088", anchor="middle"))
    return "\n".join(parts)


def build_time_series_chart(title, rows, series, y_formatter, include_zero=True):
    all_points = []
    prepared = []
    for item in series:
        points = series_points(rows, item["key"], item.get("scale", 1.0))
        if points:
            prepared.append((item, points))
            all_points.extend(points)
    if not all_points:
        return ""

    width = 1040
    height = 300
    left = 72
    right = 24
    top = 34
    bottom = 44
    plot_width = width - left - right
    plot_height = height - top - bottom
    x_values = [point[0] for point in all_points]
    y_values = [point[1] for point in all_points]
    x_min = 0
    x_max = max(x_values)
    if x_max <= x_min:
        x_max = x_min + 1
    y_min = 0 if include_zero else min(y_values)
    y_max = max(y_values)
    if y_max <= y_min:
        y_max = y_min + 1
    padding = (y_max - y_min) * 0.08
    if not include_zero:
        y_min -= padding
    y_max += padding

    def x_pos(value):
        return left + (value - x_min) / (x_max - x_min) * plot_width

    def y_pos(value):
        return top + plot_height - (value - y_min) / (y_max - y_min) * plot_height

    parts = [
        '<div class="chart-card">',
        f'<h4>{html.escape(title)}</h4>',
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)} time series">',
        scenario_bands(rows, x_min, x_max, left, top, plot_width, plot_height),
    ]

    for i in range(5):
        value = y_min + (y_max - y_min) * i / 4
        y = y_pos(value)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" stroke="#edf0f3" stroke-width="1"/>')
        parts.append(svg_text(left - 8, y + 4, y_formatter(value), anchor="end"))
    for i in range(5):
        value = x_min + (x_max - x_min) * i / 4
        x = x_pos(value)
        parts.append(f'<line x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{top + plot_height}" stroke="#f3f4f6" stroke-width="1"/>')
        parts.append(svg_text(x, top + plot_height + 24, fmt_seconds(value), anchor="middle"))

    parts.append(f'<line x1="{left}" y1="{top + plot_height}" x2="{width - right}" y2="{top + plot_height}" stroke="#c9ced6" stroke-width="1"/>')
    parts.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + plot_height}" stroke="#c9ced6" stroke-width="1"/>')

    for item, points in prepared:
        coords = " ".join(f"{x_pos(x):.1f},{y_pos(y):.1f}" for x, y in points)
        color = item["color"]
        parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.3" stroke-linejoin="round" stroke-linecap="round" points="{coords}"/>')
        if points:
            x, y = points[-1]
            parts.append(f'<circle cx="{x_pos(x):.1f}" cy="{y_pos(y):.1f}" r="3.2" fill="{color}"/>')
    parts.append("</svg>")
    parts.append('<div class="legend">')
    for item, points in prepared:
        last_value = points[-1][1]
        parts.append(
            f'<span><i style="background:{item["color"]}"></i>'
            f'{html.escape(item["label"])} <strong>{html.escape(y_formatter(last_value))}</strong></span>'
        )
    parts.append("</div></div>")
    return "\n".join(parts)


def build_resource_charts(resource_samples, lang):
    if not resource_samples:
        return ""
    charts = [
        build_time_series_chart(
            tr(lang, "cpu_usage_title"),
            resource_samples,
            [
                {"label": tr(lang, "cpu_total"), "key": "cpu_process_pct_total", "color": "#2563eb"},
                {"label": tr(lang, "cpu_single_core"), "key": "cpu_process_pct_single_core", "color": "#dc2626"},
            ],
            lambda value: f"{value:.0f}%",
            include_zero=True,
        ),
        build_time_series_chart(
            tr(lang, "memory_title"),
            resource_samples,
            [
                {"label": tr(lang, "pss"), "key": "memory_pss_kb", "scale": 1 / 1024, "color": "#059669"},
                {"label": tr(lang, "java_heap"), "key": "memory_java_heap_used_bytes", "scale": 1 / 1024 / 1024, "color": "#7c3aed"},
                {"label": tr(lang, "native_heap"), "key": "memory_native_heap_allocated_bytes", "scale": 1 / 1024 / 1024, "color": "#ea580c"},
            ],
            fmt_mb_value,
            include_zero=False,
        ),
        build_time_series_chart(
            tr(lang, "app_uid_network_title"),
            resource_samples,
            [
                {"label": tr(lang, "uid_rx_s"), "key": "network_uid_rx_bytes_per_sec", "color": "#0891b2"},
                {"label": tr(lang, "uid_tx_s"), "key": "network_uid_tx_bytes_per_sec", "color": "#be123c"},
            ],
            fmt_bytes_per_sec,
            include_zero=True,
        ),
        build_time_series_chart(
            tr(lang, "device_network_title"),
            resource_samples,
            [
                {"label": tr(lang, "device_rx_s"), "key": "network_total_rx_bytes_per_sec", "color": "#0f766e"},
                {"label": tr(lang, "device_tx_s"), "key": "network_total_tx_bytes_per_sec", "color": "#b45309"},
            ],
            fmt_bytes_per_sec,
            include_zero=True,
        ),
        build_time_series_chart(
            tr(lang, "run_output_size_title"),
            resource_samples,
            [
                {"label": tr(lang, "run_dir"), "key": "disk_run_dir_bytes", "color": "#475569"},
            ],
            fmt_bytes,
            include_zero=True,
        ),
        build_time_series_chart(
            tr(lang, "threads_fds_title"),
            resource_samples,
            [
                {"label": tr(lang, "threads"), "key": "thread_count", "color": "#1d4ed8"},
                {"label": tr(lang, "fds"), "key": "fd_count", "color": "#9333ea"},
            ],
            fmt_count,
            include_zero=True,
        ),
    ]
    charts = [chart for chart in charts if chart]
    if not charts:
        return ""
    return '<div class="chart-grid">' + "\n".join(charts) + "</div>"


def as_float(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def completed_stress_rows(stress_rows):
    return {
        str(row.get("case_id", row.get("scenario", ""))): row
        for row in stress_rows
        if row.get("metric") == "scenario.completed" and row.get("measurement_phase", "measured") == "measured"
    }


def stress_target(row):
    tags = row.get("tags") if isinstance(row.get("tags"), dict) else {}
    return as_float(tags.get("rate_per_sec"), 0.0) or 0.0


def stress_actual(row):
    return as_float(row.get("completed_rate_per_second", row.get("actual_rate_per_second")), 0.0) or 0.0


def load_evidence_table(stress_rows, lang):
    fields = [('sample_target_count', 'Planned'), ('sample_attempted_count', 'Issued'), ('sample_completed_count', 'Completed'), ('sample_failed_count', 'Failed'), ('sample_not_started_count', 'Not started'), ('sample_backpressure_count', 'Capacity rejected'), ('sample_inflight_count', 'In flight'), ('sample_inflight_peak', 'Peak in flight'), ('max_inflight_samples', 'In-flight limit'), ('issued_rate_per_second', 'Issued sample/s'), ('production_duration_ms', 'Production ms')]
    rows = list(completed_stress_rows(stress_rows).values())
    if not any('sample_target_count' in r for r in rows):
        return ''
    headers = ['Scenario'] + [label for _, label in fields]
    body = ''.join('<tr><td>' + html.escape(str(r.get('scenario', ''))) + '</td>' +
                   ''.join('<td>' + html.escape(fmt_float(r.get(key))) + '</td>' for key, _ in fields) + '</tr>' for r in rows)
    note = local_text(lang,
        'Issued rate uses the production window; completed rate includes in-flight completion. Not started includes capacity rejection, scheduler delay and early stop. These are not ingestion counts.',
        '发起速率按发压窗口计算；完成速率包含在途样本收尾时间。未发起量包含容量拒绝、调度延迟和提前停止，均不代表服务端入库量。')
    return '<p>' + html.escape(note) + '</p><div class="scroll"><table>' + th_row(headers) + body + '</table></div>'


def stress_ratio(row):
    target = stress_target(row)
    if target <= 0:
        return None
    return stress_actual(row) / target


def stress_record_count(row):
    return sum(
        as_float(row.get(key), 0.0) or 0.0
        for key in ("log_count", "rum_action_count", "rum_resource_count", "rum_error_count")
    )


def sdk_completed_rows(completed):
    rows = []
    for name, row in completed.items():
        if name == "baseline":
            continue
        if stress_record_count(row) > 0:
            rows.append((name, row))
    return sorted(rows, key=lambda item: (stress_target(item[1]), item[0]))


def estimate_records_per_sample(sdk_rows):
    total_records = 0.0
    total_samples = 0.0
    for _name, row in sdk_rows:
        samples = as_float(row.get("value"), 0.0) or 0.0
        records = stress_record_count(row)
        if samples > 0 and records > 0:
            total_samples += samples
            total_records += records
    if total_samples <= 0:
        return 3.0
    return total_records / total_samples


def first_stress_row_below(sdk_rows, threshold):
    for name, row in sdk_rows:
        ratio = stress_ratio(row)
        if ratio is not None and ratio < threshold:
            return name, row
    return None, None


def max_actual_stress_row(sdk_rows):
    if not sdk_rows:
        return None, None
    return max(sdk_rows, key=lambda item: stress_actual(item[1]))


def rounded_capacity(value, floor=1):
    if value <= 0:
        return floor, floor
    high = max(floor, int(round(value)))
    low = max(floor, int(round(value * 0.8)))
    if low >= high:
        low = max(floor, high - 1)
    return low, high


def fmt_range(values, unit):
    low, high = values
    if low == high:
        return f"{high} {unit}"
    return f"{low}-{high} {unit}"


def bool_text(value):
    return "true" if value else "false"


def ns_to_ms(value):
    try:
        return float(value) / 1_000_000
    except (TypeError, ValueError):
        return None


def sorted_completed_items(completed):
    return sorted(
        completed.items(),
        key=lambda item: (
            0 if item[0] == "baseline" else 1,
            stress_target(item[1]),
            item[0],
        ),
    )


def build_grouped_bar_chart(title, labels, series, y_formatter, note="", show_missing=False):
    prepared = []
    all_values = []
    for item in series:
        values = []
        for raw in item.get("values", []):
            value = as_float(raw)
            values.append(value)
            if value is not None:
                all_values.append(value)
        if show_missing or any(value is not None for value in values):
            prepared.append({**item, "values": values})
    if not labels or not prepared or not all_values:
        if show_missing:
            return (f'<div class="chart-card"><h4>{html.escape(title)}</h4><p>N/A</p>'
                    f'<p class="chart-note">{html.escape(note)}</p></div>')
        return ""

    width = max(1040, len(labels) * (300 if len(prepared) >= 4 else 190)) if show_missing else 1040
    height = 330
    left = 76
    right = 24
    top = 38
    bottom = 78
    plot_width = width - left - right
    plot_height = height - top - bottom
    y_min = min(0, min(all_values))
    y_max = max(all_values)
    if y_max <= y_min:
        y_max = y_min + 1
    padding = (y_max - y_min) * 0.08
    y_max += padding
    if y_min < 0:
        y_min -= padding

    def y_pos(value):
        return top + plot_height - (value - y_min) / (y_max - y_min) * plot_height

    parts = [
        '<div class="chart-card">',
        f'<h4>{html.escape(title)}</h4>',
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}"'
        + (f' style="min-width:{width}px"' if show_missing else '') + '>',
    ]
    for i in range(5):
        value = y_min + (y_max - y_min) * i / 4
        y = y_pos(value)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" stroke="#edf0f3" stroke-width="1"/>')
        parts.append(svg_text(left - 8, y + 4, y_formatter(value), anchor="end"))

    zero_y = y_pos(0)
    parts.append(f'<line x1="{left}" y1="{zero_y:.1f}" x2="{width - right}" y2="{zero_y:.1f}" stroke="#c9ced6" stroke-width="1"/>')
    parts.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + plot_height}" stroke="#c9ced6" stroke-width="1"/>')

    group_width = plot_width / len(labels)
    bar_gap = 22 if show_missing and len(prepared) >= 4 else 6
    bar_width = max(5, min(42 if show_missing else 30, (group_width - 18) / len(prepared) - bar_gap))
    total_bar_width = len(prepared) * bar_width + (len(prepared) - 1) * bar_gap

    for label_index, label in enumerate(labels):
        group_left = left + label_index * group_width + (group_width - total_bar_width) / 2
        center_x = left + label_index * group_width + group_width / 2
        for line_index, line in enumerate(str(label).split("\n")):
            parts.append(svg_text(center_x, top + plot_height + 20 + line_index*13, line, size=10, color="#3c4043", anchor="middle"))
        for series_index, item in enumerate(prepared):
            value = item["values"][label_index] if label_index < len(item["values"]) else None
            x = group_left + series_index * (bar_width + bar_gap)
            if value is None:
                parts.append(svg_text(x + bar_width / 2, zero_y - 7, "N/A", size=9, anchor="middle"))
                continue
            y = y_pos(max(value, 0))
            zero = y_pos(0)
            height_px = abs(zero - y_pos(value))
            if height_px < 1:
                height_px = 1
            if value < 0:
                y = zero
            partial = item.get('partial', [])
            value_text = ('≥ ' if label_index < len(partial) and partial[label_index] else '') + y_formatter(value)
            tooltip = f'{label} · {item["label"]}: {value_text}'
            parts.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_width:.1f}" height="{height_px:.1f}" '
                f'rx="2" fill="{item["color"]}"><title>{html.escape(tooltip)}</title></rect>'
            )
            if show_missing:
                caption = value_text
            else:
                caption = f"{value:.3g}" if abs(value) >= 10000 or 0 < abs(value) < 0.01 else f"{value:.2f}".rstrip("0").rstrip(".")
                if label_index < len(partial) and partial[label_index]:
                    caption = '≥ ' + caption
            parts.append(svg_text(x + bar_width / 2, y - 7 if value >= 0 else y + height_px + 12,
                                  caption, size=11 if show_missing else 9, anchor="middle"))

    parts.append("</svg>")
    parts.append('<div class="legend">')
    for item in prepared:
        parts.append(
            f'<span><i style="background:{item["color"]}"></i>'
            f'{html.escape(item["label"])}</span>'
        )
    parts.append("</div>")
    if note:
        parts.append(f'<p class="chart-note">{html.escape(note)}</p>')
    parts.append("</div>")
    return "\n".join(parts)


def build_sdk_traffic_charts(model, lang):
    charts = []
    for chart in [traffic_totals_chart(model, lang), *sdk_traffic_comparison_charts(model, lang)[1:]]:
        formatter = fmt_bytes_per_sec if chart['unit'] == 'B/s' else fmt_bytes
        charts.append(build_grouped_bar_chart(chart['title'], chart['labels'], chart['series'],
                                              formatter, chart['note'], show_missing=True))
    return ('<section class="sdk-traffic-report">' + sdk_traffic_overview(model, lang)
            + '<div class="chart-grid sdk-traffic-charts">' + '\n'.join(charts) + '</div>'
            + sdk_traffic_html(model, lang) + '</section>')


def build_stress_charts(stress_rows, lang):
    completed = completed_stress_rows(stress_rows)
    items = sorted_completed_items(completed)
    if not items:
        return ""
    labels = [name for name, _row in items]
    target_values = [stress_target(row) for _name, row in items]
    actual_values = [stress_actual(row) for _name, row in items]
    ratio_values = [
        stress_ratio(row) * 100 if stress_ratio(row) is not None else None
        for _name, row in items
    ]
    p95_values = [ns_to_ms(row.get("sample_duration_p95_ns", row.get("api_call_p95_ns"))) for _name, row in items]
    p99_values = [ns_to_ms(row.get("sample_duration_p99_ns", row.get("api_call_p99_ns"))) for _name, row in items]
    log_values = [as_float(row.get("log_count"), 0.0) for _name, row in items]
    action_values = [as_float(row.get("rum_action_count"), 0.0) for _name, row in items]
    resource_values = [as_float(row.get("rum_resource_count"), 0.0) for _name, row in items]
    error_values = [as_float(row.get("rum_error_count"), 0.0) for _name, row in items]
    charts = [
        build_grouped_bar_chart(
            tr(lang, "stress_throughput_title"),
            labels,
            [
                {"label": tr(lang, "target_sample_rate"), "values": target_values, "color": "#64748b"},
                {"label": tr(lang, "actual_sample_rate"), "values": actual_values, "color": "#2563eb"},
            ],
            lambda value: f"{value:.0f}/s",
            tr(lang, "stress_throughput_note"),
        ),
        build_grouped_bar_chart(
            tr(lang, "stress_ratio_title"),
            labels,
            [
                {"label": tr(lang, "actual_target_ratio"), "values": ratio_values, "color": "#0f766e"},
            ],
            lambda value: f"{value:.0f}%",
            tr(lang, "stress_ratio_note"),
        ),
        build_grouped_bar_chart(
            tr(lang, "api_tail_latency_title"),
            labels,
            [
                {"label": "P95", "values": p95_values, "color": "#d97706"},
                {"label": "P99", "values": p99_values, "color": "#dc2626"},
            ],
            lambda value: f"{value:.0f} ms",
            tr(lang, "api_tail_latency_note"),
        ),
        build_grouped_bar_chart(
            tr(lang, "sdk_event_volume_title"),
            labels,
            [
                {"label": "Log", "values": log_values, "color": "#2563eb"},
                {"label": "RUM action", "values": action_values, "color": "#059669"},
                {"label": "RUM resource", "values": resource_values, "color": "#7c3aed"},
                {"label": "RUM error", "values": error_values, "color": "#be123c"},
            ],
            lambda value: f"{value:.0f}",
            tr(lang, "sdk_event_volume_note"),
        ),
    ]
    charts = [chart for chart in charts if chart]
    return '<div class="chart-grid">' + "\n".join(charts) + "</div>" if charts else ""


def stress_scenario_names(stress_rows):
    return [name for name, _row in sorted_completed_items(completed_stress_rows(stress_rows))]


def build_resource_comparison_charts(resource_summary, stress_rows, lang):
    scenarios = resource_summary.get("scenario_summaries", {}) if isinstance(resource_summary.get("scenario_summaries"), dict) else {}
    names = [name for name in stress_scenario_names(stress_rows) if isinstance(scenarios.get(name), dict)]
    if not names:
        return ""
    rows = [scenarios[name] for name in names]
    charts = [
        build_grouped_bar_chart(
            tr(lang, "scenario_cpu_title"),
            names,
            [
                {"label": tr(lang, "cpu_avg"), "values": [row.get("cpu_process_pct_total_avg") for row in rows], "color": "#2563eb"},
                {"label": tr(lang, "cpu_max"), "values": [row.get("cpu_process_pct_total_max") for row in rows], "color": "#dc2626"},
            ],
            lambda value: f"{value:.0f}%",
            tr(lang, "scenario_cpu_note"),
        ),
        build_grouped_bar_chart(
            tr(lang, "scenario_memory_title"),
            names,
            [
                {"label": tr(lang, "pss_avg"), "values": [(as_float(row.get("memory_pss_kb_avg"), 0.0) or 0.0) / 1024 for row in rows], "color": "#059669"},
                {"label": tr(lang, "pss_max"), "values": [(as_float(row.get("memory_pss_kb_max"), 0.0) or 0.0) / 1024 for row in rows], "color": "#7c3aed"},
            ],
            fmt_mb_value,
            tr(lang, "scenario_memory_note"),
        ),
        build_grouped_bar_chart(
            tr(lang, "scenario_uid_network_title"),
            names,
            [
                {"label": tr(lang, "uid_traffic_avg"), "values": [row.get("network_uid_total_bytes_per_sec_avg") for row in rows], "color": "#0891b2"},
                {"label": local_text(lang, "UID traffic max", "UID 流量峰值"), "values": [row.get("network_uid_total_bytes_per_sec_max") for row in rows], "color": "#be123c"},
            ],
            fmt_bytes_per_sec,
            tr(lang, "scenario_uid_network_note"),
        ),
        build_grouped_bar_chart(
            tr(lang, "threads_fds_title"),
            names,
            [
                {"label": tr(lang, "threads_max"), "values": [row.get("thread_count_max") for row in rows], "color": "#1d4ed8"},
                {"label": tr(lang, "fds_max"), "values": [row.get("fd_count_max") for row in rows], "color": "#9333ea"},
            ],
            fmt_count,
            tr(lang, "threads_fds_note"),
        ),
    ]
    charts = [chart for chart in charts if chart]
    return '<div class="chart-grid">' + "\n".join(charts) + "</div>" if charts else ""


def build_overhead_charts(resource_summary, stress_rows, lang):
    overhead = resource_summary.get("estimated_overhead_vs_baseline", {}) if isinstance(resource_summary.get("estimated_overhead_vs_baseline"), dict) else {}
    names = [name for name in stress_scenario_names(stress_rows) if name.startswith("sdk_") and isinstance(overhead.get(name), dict)]
    if not names:
        return ""
    rows = [overhead[name] for name in names]
    charts = [
        build_grouped_bar_chart(
            tr(lang, "estimated_overhead_title"),
            names,
            [
                {"label": tr(lang, "cpu_avg_delta"), "values": [row.get("cpu_process_pct_total_avg_delta") for row in rows], "color": "#dc2626"},
                {"label": local_text(lang, "PSS avg delta MB", "PSS 均值增量 MB"), "values": [(as_float(row.get("memory_pss_kb_avg_delta"), 0.0) or 0.0) / 1024 for row in rows], "color": "#7c3aed"},
            ],
            lambda value: f"{value:.0f}",
            tr(lang, "estimated_overhead_note"),
        ),
        build_grouped_bar_chart(
            tr(lang, "handle_delta_title"),
            names,
            [
                {"label": tr(lang, "threads_max_delta"), "values": [row.get("thread_count_max_delta") for row in rows], "color": "#1d4ed8"},
                {"label": tr(lang, "fds_max_delta"), "values": [row.get("fd_count_max_delta") for row in rows], "color": "#9333ea"},
            ],
            fmt_count,
            tr(lang, "handle_delta_note"),
        ),
    ]
    charts = [chart for chart in charts if chart]
    return '<div class="chart-grid">' + "\n".join(charts) + "</div>" if charts else ""


def metric_card(label, value, detail=""):
    return (
        '<div class="metric-card">'
        f'<div class="metric-label">{html.escape(label)}</div>'
        f'<div class="metric-value">{html.escape(str(value))}</div>'
        f'<div class="metric-detail">{html.escape(str(detail))}</div>'
        '</div>'
    )


def device_overview_text(device, lang):
    lang = normalize_lang(lang)
    memory_parts = []
    total_mem = fmt_memory_mb(device.get("total_mem_mb"))
    avail_mem = fmt_memory_mb(device.get("avail_mem_mb"))
    memory_class = fmt_memory_mb(device.get("memory_class_mb"))
    cpu_cores = fmt_count(device.get("cpu_core_count"))
    if total_mem:
        memory_parts.append(local_text(lang, f"RAM {total_mem}", f"RAM {total_mem}"))
    if avail_mem:
        memory_parts.append(local_text(lang, f"available {avail_mem}", f"可用 {avail_mem}"))
    if memory_class:
        memory_parts.append(local_text(lang, f"memoryClass {memory_class}", f"memoryClass {memory_class}"))
    if cpu_cores:
        memory_parts.append(local_text(lang, f"CPU {cpu_cores} cores", f"CPU {cpu_cores} 核"))
    return ("; " if lang != "zh" else "；").join(memory_parts)


def build_data_overview_html(run, summary, compat_rows, stress_rows, resource_summary, run_dir, lang):
    config = run.get("config", {}) if isinstance(run.get("config"), dict) else {}
    device = run.get("device", {}) if isinstance(run.get("device"), dict) else {}
    completed = completed_stress_rows(stress_rows)
    sdk_rows = sdk_completed_rows(completed)
    records_per_sample = estimate_records_per_sample(sdk_rows)
    baseline = completed.get("baseline", next((row for row in completed.values() if row.get("scenario") == "baseline"), {}))
    baseline_ratio = stress_ratio(baseline)
    ceiling_name, ceiling_row = max_actual_stress_row(sdk_rows)
    tier, tier_reason = device_tier(device, lang)
    device_detail = device_overview_text(device, lang)
    if tier_reason:
        device_detail = f"{device_detail} ({tier}: {tier_reason})" if device_detail else f"{tier}: {tier_reason}"
    feature_labels = []
    for label, key in (("Log", "enable_log"), ("RUM", "enable_rum"), ("Trace", "enable_trace"), ("Session Replay", "enable_session_replay")):
        if config.get(key):
            feature_labels.append(label)
    feature_text = " / ".join(feature_labels) if feature_labels else tr(lang, "no_enabled_modules")
    run_id = str(run.get("run_id") or summary.get("run_id") or run_dir.name)
    word_report = run_dir / "performance-bottleneck-report.docx"
    word_link = (
        '<a href="performance-bottleneck-report.docx">performance-bottleneck-report.docx</a>'
        if word_report.exists()
        else "performance-bottleneck-report.docx"
    )
    status_detail = tr(lang, "status_duration").format(
        status=summary.get("status", ""),
        duration=fmt_elapsed_ms(summary.get("duration_ms")),
    )
    sdk_config_detail = tr(lang, "sdk_config_detail").format(
        page_size=config.get("page_size", ""),
        sleep_ms=config.get("sync_sleep_time_ms", ""),
        log_sample=config.get("log_sampling_rate", "1.0"),
        trace_sample=config.get("trace_sampling_rate", "1.0"),
    )
    stress_data_value = tr(lang, "stress_samples_value").format(
        count=summary.get("stress_generated_count", "")
    )
    stress_data_detail = tr(lang, "completed_scenarios_detail").format(
        count=len(completed),
        records_per_sample=records_per_sample,
    )
    baseline_detail = (
        tr(lang, "baseline_detail").format(
            actual=stress_actual(baseline),
            target=stress_target(baseline),
        )
        if baseline
        else ""
    )
    resource_detail = tr(lang, "resource_detail").format(
        cpu_max=fmt_percent(resource_summary.get("cpu_process_pct_total_max")),
        pss_max=fmt_kb_as_mb(resource_summary.get("memory_pss_kb_max")),
    )
    compatibility_value = tr(lang, "compatibility_value").format(
        passed=summary.get("compatibility_passed", 0),
        total=summary.get("compatibility_total", len(compat_rows)),
    )
    compatibility_detail = tr(lang, "compatibility_detail").format(
        failed=summary.get("compatibility_failed", 0),
        unsupported=summary.get("compatibility_unsupported", 0),
        skipped=summary.get("compatibility_skipped", 0),
    )
    cards = [
        metric_card(tr(lang, "card_run"), run_id, status_detail),
        metric_card(
            tr(lang, "card_device"),
            f"{device.get('model', '')} / API {device.get('api_level', '')}",
            device_detail,
        ),
        metric_card(tr(lang, "card_sdk_modules"), feature_text, sdk_config_detail),
        metric_card(
            tr(lang, "card_stress_data"),
            stress_data_value,
            stress_data_detail,
        ),
        metric_card(tr(lang, "card_baseline_ratio"), pct_text(baseline_ratio), baseline_detail),
        metric_card(tr(lang, "card_sdk_ceiling"), f"{stress_actual(ceiling_row):.2f}/s" if ceiling_row else "", ceiling_name or tr(lang, "no_sdk_scenario")),
        metric_card(
            tr(lang, "card_resource_samples"),
            resource_summary.get("sample_count", ""),
            resource_detail,
        ),
        metric_card(
            tr(lang, "card_compatibility"),
            compatibility_value,
            compatibility_detail,
        ),
    ]
    return f"""
  <section class="data-note">
    <strong>{html.escape(tr(lang, "data_note_label"))}</strong>{html.escape(tr(lang, "data_note")).format(word_link=word_link)}
  </section>
  <section class="metric-grid">
    {"".join(cards)}
  </section>
"""


def build_log_signal_html(run, summary, run_dir, lang):
    run_id = str(run.get("run_id") or summary.get("run_id") or run_dir.name)
    signals = count_log_signals(run_dir, run_id)
    upload_blocked = signals["upload_url_missing"] > 0 and signals["sync_success"] == 0
    sync_upload_count = "0 (blocked)" if upload_blocked else signals["sync_success"]
    replay_upload_missing = (
        signals["upload_url_missing"] > 0
        and signals["session_replay_success"] == 0
        and signals["session_replay_failed"] == 0
    )
    replay_upload_count = (
        "0 / 0 (not observed)"
        if replay_upload_missing
        else f"{signals['session_replay_success']} / {signals['session_replay_failed']}"
    )
    rows = [
        ("Sync poll ready", signals["sync_poll_ready"], tr(lang, "sync_poll_ready_scope")),
        (
            "RUM data write signals",
            signals["rum_data_write"],
            f"syncDataBackground；insert={signals['rum_data_insert']}，update={signals['rum_data_update']}，drop={signals['cache_drop']}",
        ),
        ("Log cache insert success", signals["log_cache_insert"], tr(lang, "log_cache_insert_scope")),
        ("Log batch prepared", signals["log_batch_prepared"], tr(lang, "log_batch_prepared_scope")),
        ("Upload URL not configured", signals["upload_url_missing"], tr(lang, "upload_url_missing_scope")),
        (
            "Sync upload success",
            sync_upload_count,
            tr(lang, "sync_upload_success_scope"),
        ),
        (
            "Session Replay start / stop",
            f"{signals['session_replay_start']} / {signals['session_replay_stop']}",
            tr(lang, "session_replay_start_stop_scope"),
        ),
        ("Session Replay new view", signals["session_replay_new_view"], tr(lang, "session_replay_new_view_scope")),
        (
            "Session Replay upload success / failed",
            replay_upload_count,
            tr(lang, "session_replay_upload_scope"),
        ),
        ("Session Replay invalid context", signals["session_replay_invalid_context"], tr(lang, "session_replay_invalid_context_scope")),
        ("drop by Cache limit", signals["cache_drop"], tr(lang, "cache_drop_scope")),
        ("File lock / failed", signals["file_lock_or_failed"], tr(lang, "file_lock_failed_scope")),
        ("Old run references", signals["old_run_refs"], tr(lang, "old_run_refs_scope")),
    ]
    body = "\n".join(
        "<tr>"
        f"<td>{html.escape(label)}</td>"
        f"<td>{html.escape(str(count))}</td>"
        f"<td>{html.escape(scope)}</td>"
        "</tr>"
        for label, count, scope in rows
    )
    return f"""
  <h3>{html.escape(tr(lang, "sdk_inner_log_signals"))}</h3>
  <table>{th_row([tr(lang, "signal"), tr(lang, "count"), tr(lang, "evidence_scope")])}{body}</table>
"""


def count_log_signals(run_dir, run_id):
    def count_pattern(text, pattern):
        return len(re.findall(pattern, text))

    path = run_dir / "sdk-inner.log"
    if not path.exists():
        return {
            "sync_data_count": 0,
            "sync_poll_ready": 0,
            "rum_data_write": 0,
            "rum_data_insert": 0,
            "rum_data_update": 0,
            "log_cache_insert": 0,
            "log_batch_prepared": 0,
            "sync_success": 0,
            "session_replay_failed": 0,
            "session_replay_success": 0,
            "session_replay_start": 0,
            "session_replay_stop": 0,
            "session_replay_new_view": 0,
            "session_replay_invalid_context": 0,
            "upload_url_missing": 0,
            "cache_drop": 0,
            "file_lock_or_failed": 0,
            "old_run_refs": 0,
        }
    text = path.read_text(encoding="utf-8", errors="replace")
    old_run_refs = 0
    old_run_pattern = re.compile(r"run_id=([0-9]{8}-[0-9]{6}-[0-9a-fA-F]+)")
    for match in old_run_pattern.finditer(text):
        if match.group(1) != run_id:
            old_run_refs += 1
    rum_data_write = count_pattern(text, r"FTTrackInner syncDataBackground:")
    log_cache_insert = count_pattern(text, r"judgeLogCachePolicy:insert-result=true")
    return {
        "sync_data_count": text.count("Sync Data Count") + rum_data_write + log_cache_insert,
        "sync_poll_ready": count_pattern(text, r"Sync Poll Ready"),
        "rum_data_write": rum_data_write,
        "rum_data_insert": count_pattern(text, r"FTTrackInner syncDataBackground:[^\n]*insert=true"),
        "rum_data_update": count_pattern(text, r"FTTrackInner syncDataBackground:[^\n]*\bupdate\b"),
        "log_cache_insert": log_cache_insert,
        "log_batch_prepared": count_pattern(text, r"TrackLogManager Sending log batch"),
        "sync_success": text.count("Sync Success"),
        "session_replay_failed": text.count("Session Upload Failed"),
        "session_replay_success": text.count("Session Upload Success"),
        "session_replay_start": count_pattern(text, r"SessionReplayFeature start record"),
        "session_replay_stop": count_pattern(text, r"SessionReplayFeature stopRecording"),
        "session_replay_new_view": count_pattern(text, r"SessionReplayRecordWriter SR forceNew"),
        "session_replay_invalid_context": count_pattern(text, r"RumContextDataHandler SR RumContextDataHandler: Invalid RUM context"),
        "upload_url_missing": text.count("Upload URL not configured"),
        "cache_drop": text.count("drop by Cache limit"),
        "file_lock_or_failed": text.count("FileLockInterruptionException") + text.count("failed: null"),
        "old_run_refs": old_run_refs,
    }


def device_tier(device, lang="en"):
    lang = normalize_lang(lang)
    memory_class = as_float(device.get("memory_class_mb"), 0.0) or 0.0
    total_mem = as_float(device.get("total_mem_mb"), 0.0) or 0.0
    cpu_cores = as_float(device.get("cpu_core_count"), 0.0) or 0.0
    api_level = as_float(device.get("api_level"), 0.0) or 0.0
    abi = str(device.get("abi", ""))
    low_signals = []
    if device.get("low_ram"):
        low_signals.append("low_ram")
    if memory_class and memory_class <= 128:
        low_signals.append(f"memoryClass {memory_class:.0f} MB")
    if total_mem and total_mem <= 1536:
        low_signals.append(f"RAM {total_mem:.0f} MB")
    if cpu_cores and cpu_cores <= 4:
        low_signals.append(local_text(lang, f"{cpu_cores:.0f} cores", f"{cpu_cores:.0f} 核"))
    if api_level and api_level < 26:
        low_signals.append(f"API {api_level:.0f}")
    if "armeabi-v7a" in abi:
        low_signals.append("32-bit ABI")
    if len(low_signals) >= 2:
        return tr(lang, "device_low"), ("、" if lang == "zh" else ", ").join(low_signals)
    if low_signals:
        return tr(lang, "device_lower"), ("、" if lang == "zh" else ", ").join(low_signals)
    return tr(lang, "device_regular"), tr(lang, "device_no_low_signals")


def pct_text(value):
    if value is None:
        return ""
    return f"{value * 100:.1f}%"


def is_run_dir(path):
    return path.is_dir() and any((path / name).exists() for name in RUN_MARKER_FILES)


def run_sort_key(path):
    try:
        summary = read_json(path / "summary.json")
        end_time_ms = summary.get("end_time_ms")
        if isinstance(end_time_ms, (int, float)):
            return float(end_time_ms)
    except Exception:
        pass
    try:
        run = read_json(path / "run.json")
        start_time_ms = run.get("start_time_ms")
        if isinstance(start_time_ms, (int, float)):
            return float(start_time_ms)
    except Exception:
        pass
    try:
        return datetime.strptime(path.name[:15], "%Y%m%d-%H%M%S").timestamp() * 1000
    except Exception:
        return path.stat().st_mtime * 1000


def latest_run_dir(parent):
    if not parent.exists() or not parent.is_dir():
        return None
    runs = [child for child in parent.iterdir() if is_run_dir(child)]
    if not runs:
        return None
    return max(runs, key=run_sort_key)


def default_result_roots():
    script_dir = pathlib.Path(__file__).resolve().parent
    roots = [
        pathlib.Path.cwd() / "perf-results",
        script_dir / "perf-results",
    ]
    unique = []
    seen = set()
    for root in roots:
        resolved = root.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(root)
    return unique


def resolve_run_dir(path_arg):
    if path_arg:
        selected = pathlib.Path(path_arg).expanduser()
        if is_run_dir(selected):
            return selected
        latest = latest_run_dir(selected)
        if latest is not None:
            print(f"Selected latest run under {selected}: {latest.name}", file=sys.stderr)
            return latest
        raise ValueError(f"No perf run found under {selected}")

    checked = []
    for root in default_result_roots():
        checked.append(str(root))
        latest = latest_run_dir(root)
        if latest is not None:
            print(f"Selected latest run under {root}: {latest.name}", file=sys.stderr)
            return latest
    raise ValueError("No perf run found. Checked:\n  " + "\n  ".join(checked))


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Generate an HTML performance data report from a perf run directory.",
    )
    parser.add_argument("run_dir", nargs="?", help="Perf run directory or perf-results directory. Defaults to the latest known run.")
    parser.add_argument("out_html", nargs="?", help="Output HTML path. Defaults to <run_dir>/report.html.")
    parser.add_argument("--lang", choices=SUPPORTED_LANGS, default="en", help="Report language. Default: en.")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv or sys.argv[1:])
    lang = normalize_lang(args.lang)
    try:
        run_dir = resolve_run_dir(args.run_dir)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    out = pathlib.Path(args.out_html).expanduser() if args.out_html else run_dir / "report.html"
    run = read_json(run_dir / "run.json")
    summary = read_json(run_dir / "summary.json")
    compat = read_jsonl(run_dir / "compatibility.jsonl")
    stress = read_jsonl(run_dir / "stress.jsonl")
    resource_summary = read_json(run_dir / "resource_summary.json")
    resource_samples = read_jsonl(run_dir / "resource_samples.jsonl")
    resource_summary = android_resource_summary(resource_samples, resource_summary, run)
    measurement = {"generator_version": GENERATOR_VERSION, "measurement_contract": contract(run),
                   "comparison": resource_summary["comparison_eligibility"],
                   "duration_statistics": [{"scenario": row.get("scenario"), "case_id": row.get("case_id", row.get("scenario")),
                                            "repetition": row.get("repetition"), **duration_statistics(row, "android")}
                                           for row in stress if row.get("phase") == "complete"]}
    sdk_traffic = load_sdk_traffic(run_dir, stress)
    measurement["sdk_traffic"] = sdk_traffic
    (out.parent / "report_measurement.json").write_text(json.dumps(measurement, ensure_ascii=False, indent=2) + "\n")
    measurement_note = local_text(lang,
        "CPU uses all recorded cores; CPU deltas use pp. V1 resource means use measured interval weights; legacy data retains its recorded aggregation. Missing SDK-only timings are N/A. Sequential scenarios do not prove isolated SDK overhead.",
        "CPU 以记录的全部核数归一化，差值单位为 pp。V1 资源均值按 measured 时段时长加权；旧数据保留原统计口径。缺失的独立 SDK 耗时为 N/A。顺序场景不能证明 SDK 净开销。")
    overview_html = build_data_overview_html(run, summary, compat, stress, resource_summary, run_dir, lang)
    stress_charts = build_stress_charts(stress, lang)
    resource_compare_charts = build_resource_comparison_charts(resource_summary, stress, lang)
    overhead_charts = build_overhead_charts(resource_summary, stress, lang)
    log_signal_html = build_log_signal_html(run, summary, run_dir, lang)
    compat_rows = "\n".join(
        f"<tr><td>{html.escape(row.get('case_id', ''))}</td><td>{html.escape(row.get('status', ''))}</td><td>{html.escape(row.get('reason', ''))}</td></tr>"
        for row in compat
    )
    stress_rows = "\n".join(
        "<tr>"
        f"<td>{html.escape(row.get('case_id', row.get('scenario', '')))}</td>"
        f"<td>{html.escape(row.get('phase', ''))}</td>"
        f"<td>{html.escape(row.get('metric', ''))}</td>"
        f"<td>{html.escape(str(row.get('value', '')))}</td>"
        f"<td>{html.escape(fmt_count(row.get('log_count')))}</td>"
        f"<td>{html.escape(fmt_count(row.get('rum_action_count')))}</td>"
        f"<td>{html.escape(fmt_count(row.get('rum_resource_count')))}</td>"
        f"<td>{html.escape(fmt_count(row.get('rum_error_count')))}</td>"
        f"<td>{html.escape(fmt_count(row.get('error_count')))}</td>"
        f"<td>{html.escape(fmt_float(stress_actual(row)))}</td>"
        f"<td>{html.escape(fmt_count(row.get('api_call_p95_ns')))}</td>"
        f"<td>{html.escape(fmt_count(row.get('api_call_p99_ns')))}</td>"
        "</tr>"
        for row in stress
    )
    resource_summary_rows = ""
    resource_sample_rows = ""
    scenario_rows = ""
    overhead_rows = ""
    resource_charts = build_resource_charts(resource_samples, lang)
    if resource_summary:
        resource_summary_rows = resource_summary_rows_html(resource_summary, lang)
        scenarios = resource_summary.get("scenario_summaries", {})
        if isinstance(scenarios, dict):
            scenario_rows = "\n".join(
                "<tr>"
                f"<td>{html.escape(name)}</td>"
                f"<td>{html.escape(str(values.get('sample_count', '')))}</td>"
                f"<td>{html.escape(fmt_percent(values.get('cpu_process_pct_total_avg')))}</td>"
                f"<td>{html.escape(fmt_percent(values.get('cpu_process_pct_total_max')))}</td>"
                f"<td>{html.escape(fmt_kb_as_mb(values.get('memory_pss_kb_avg')))}</td>"
                f"<td>{html.escape(fmt_kb_as_mb(values.get('memory_pss_kb_max')))}</td>"
                f"<td>{html.escape(fmt_bytes(values.get('network_uid_total_bytes_delta_sum')))}</td>"
                f"<td>{html.escape(fmt_bytes_per_sec(values.get('network_uid_total_bytes_per_sec_avg')))}</td>"
                f"<td>{html.escape(fmt_bytes(values.get('network_total_bytes_delta_sum')))}</td>"
                f"<td>{html.escape(fmt_bytes_per_sec(values.get('network_total_bytes_per_sec_avg')))}</td>"
                f"<td>{html.escape(fmt_bytes(values.get('disk_run_dir_bytes_end')))}</td>"
                f"<td>{html.escape(str(values.get('thread_count_max', '')))}</td>"
                f"<td>{html.escape(str(values.get('fd_count_max', '')))}</td>"
                "</tr>"
                for name, values in scenarios.items()
                if isinstance(values, dict)
            )
        overhead = resource_summary.get("estimated_overhead_vs_baseline", {})
        if isinstance(overhead, dict):
            overhead_rows = "\n".join(
                "<tr>"
                f"<td>{html.escape(name)}</td>"
                f"<td>{html.escape(fmt_signed_percent(values.get('cpu_process_pct_total_avg_delta')))}</td>"
                f"<td>{html.escape(fmt_signed_percent(values.get('cpu_process_pct_single_core_avg_delta')))}</td>"
                f"<td>{html.escape(fmt_kb_as_mb(values.get('memory_pss_kb_avg_delta')))}</td>"
                f"<td>{html.escape(fmt_kb_as_mb(values.get('memory_pss_kb_max_delta')))}</td>"
                f"<td>{html.escape(fmt_signed_bytes(values.get('memory_java_heap_used_bytes_max_delta')))}</td>"
                f"<td>{html.escape(fmt_signed_bytes(values.get('memory_native_heap_allocated_bytes_max_delta')))}</td>"
                f"<td>{html.escape(fmt_signed_bytes_per_sec(values.get('network_uid_total_bytes_per_sec_avg_delta')))}</td>"
                f"<td>{html.escape(str(values.get('thread_count_max_delta', '')))}</td>"
                f"<td>{html.escape(str(values.get('fd_count_max_delta', '')))}</td>"
                "</tr>"
                for name, values in overhead.items()
                if isinstance(values, dict)
            )
    if resource_samples:
        resource_sample_rows = "\n".join(
            "<tr>"
            f"<td>{html.escape(str(row.get('scenario', '')))}</td>"
            f"<td>{html.escape(fmt_elapsed_ms(row.get('elapsed_ms')))}</td>"
            f"<td>{html.escape(fmt_percent(row.get('cpu_process_pct_total')))}</td>"
            f"<td>{html.escape(fmt_percent(row.get('cpu_process_pct_single_core')))}</td>"
            f"<td>{html.escape(fmt_kb_as_mb(row.get('memory_pss_kb')))}</td>"
            f"<td>{html.escape(fmt_bytes(row.get('memory_java_heap_used_bytes')))}</td>"
            f"<td>{html.escape(fmt_bytes(row.get('memory_native_heap_allocated_bytes')))}</td>"
            f"<td>{html.escape(fmt_bytes(row.get('disk_run_dir_bytes')))}</td>"
            f"<td>{html.escape(fmt_bytes(row.get('disk_usable_bytes')))}</td>"
            f"<td>{html.escape(fmt_bytes_per_sec(row.get('network_uid_rx_bytes_per_sec')))}</td>"
            f"<td>{html.escape(fmt_bytes_per_sec(row.get('network_uid_tx_bytes_per_sec')))}</td>"
            f"<td>{html.escape(fmt_bytes_per_sec(row.get('network_total_rx_bytes_per_sec')))}</td>"
            f"<td>{html.escape(fmt_bytes_per_sec(row.get('network_total_tx_bytes_per_sec')))}</td>"
            f"<td>{html.escape(str(row.get('thread_count', '')))}</td>"
            f"<td>{html.escape(str(row.get('fd_count', '')))}</td>"
            "</tr>"
            for row in resource_samples
        )
    resource_html = (
        f"""
  <h2>{html.escape(tr(lang, "resource_evidence"))}</h2>
  <h3>{html.escape(tr(lang, "scenario_comparison"))}</h3>
  {resource_compare_charts}
  {build_sdk_traffic_charts(sdk_traffic, lang)}
  <h3>{html.escape(tr(lang, "estimated_overhead"))}</h3>
  {overhead_charts}
  <h3>{html.escape(tr(lang, "time_series"))}</h3>
  {resource_charts}
  {log_signal_html}
  <h3>{html.escape(tr(lang, "summary"))}</h3>
  <table>{th_row([tr(lang, "metric"), tr(lang, "value")])}{resource_summary_rows}</table>
  <h3>{html.escape(tr(lang, "scenario_breakdown"))}</h3>
  <table>{th_row([tr(lang, "scenario"), tr(lang, "samples"), tr(lang, "cpu_avg"), tr(lang, "cpu_max"), tr(lang, "pss_avg"), tr(lang, "pss_max"), tr(lang, "uid_traffic"), tr(lang, "uid_traffic_avg"), tr(lang, "device_traffic"), tr(lang, "device_traffic_avg"), tr(lang, "run_dir"), tr(lang, "threads_max"), tr(lang, "fds_max")])}{scenario_rows}</table>
  <h3>{html.escape(tr(lang, "overhead_vs_baseline"))}</h3>
  <table>{th_row([tr(lang, "scenario"), tr(lang, "cpu_avg_delta"), tr(lang, "single_core_cpu_avg_delta"), tr(lang, "pss_avg_delta"), tr(lang, "pss_max_delta"), tr(lang, "java_heap_max_delta"), tr(lang, "native_heap_max_delta"), tr(lang, "uid_traffic_avg_delta"), tr(lang, "threads_max_delta"), tr(lang, "fds_max_delta")])}{overhead_rows}</table>
  <h3>{html.escape(tr(lang, "samples"))}</h3>
  <table>{th_row([tr(lang, "scenario"), tr(lang, "elapsed_since_start"), tr(lang, "cpu_total"), tr(lang, "cpu_single_core"), tr(lang, "pss"), tr(lang, "java_heap"), tr(lang, "native_heap"), tr(lang, "run_dir"), tr(lang, "usable_disk"), tr(lang, "uid_rx_s"), tr(lang, "uid_tx_s"), tr(lang, "device_rx_s"), tr(lang, "device_tx_s"), tr(lang, "threads"), tr(lang, "fds")])}{resource_sample_rows}</table>
"""
        if resource_summary or resource_samples
        else """
  <h2>{}</h2>
  <p>{}</p>
""".format(html.escape(tr(lang, "resource_evidence")), html.escape(tr(lang, "resource_missing")))
    )
    out.write_text(
        f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>{html.escape(tr(lang, "report_title"))} {html.escape(run.get('run_id', ''))}</title>
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <style>{REPORT_STYLE}</style>
</head>
<body>
<main>
  <h1>{html.escape(tr(lang, "report_title"))}</h1>
  <p class="muted">{html.escape(tr(lang, "generated_from").format(run_dir=str(run_dir)))}</p>
  {overview_html}
  <section class="data-note">{html.escape(measurement_note)}</section>
  <details><summary>Measurement contract / 指标口径</summary><pre>{html.escape(json.dumps(measurement, ensure_ascii=False, indent=2))}</pre></details>
  <h2>{html.escape(tr(lang, "stress_evidence"))}</h2>
  {stress_charts}
  {load_evidence_table(stress, lang)}
  {resource_html}
  <h2>{html.escape(tr(lang, "compatibility"))}</h2>
  <table>{th_row([tr(lang, "case"), tr(lang, "status"), tr(lang, "reason")])}{compat_rows}</table>
  <h2>{html.escape(tr(lang, "raw_tables"))}</h2>
  <h3>{html.escape(tr(lang, "stress_raw_rows"))}</h3>
  <table>{th_row([tr(lang, "scenario"), tr(lang, "phase"), tr(lang, "metric"), tr(lang, "value"), tr(lang, "logs"), tr(lang, "rum_actions"), tr(lang, "rum_resources"), tr(lang, "rum_errors"), tr(lang, "errors"), tr(lang, "actual_per_s"), tr(lang, "p95_ns"), tr(lang, "p99_ns")])}{stress_rows}</table>
  <h2>{html.escape(tr(lang, "raw_json"))}</h2>
  <h3>{html.escape(tr(lang, "summary"))}</h3>
  <pre>{html.escape(json.dumps(summary, ensure_ascii=False, indent=2))}</pre>
  <h3>{html.escape(tr(lang, "run"))}</h3>
  <pre>{html.escape(json.dumps(run, ensure_ascii=False, indent=2))}</pre>
</main>
</body>
</html>
""",
        encoding="utf-8",
    )
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
