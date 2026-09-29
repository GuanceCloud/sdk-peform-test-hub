#!/usr/bin/env python3
import argparse
import json
import math
import pathlib
import re
import sys
import zipfile
from datetime import datetime
from html import escape

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[4] / "tools/perf"))
from sdk_traffic import load_sdk_traffic, presentation as sdk_traffic_presentation


RUN_MARKER_FILES = (
    "run.json",
    "summary.json",
    "stress.jsonl",
    "compatibility.jsonl",
    "resource_samples.jsonl",
    "resource_summary.json",
)

SUPPORTED_LANGS = ("en", "zh")
DEFAULT_ZH_TEMPLATE = pathlib.Path(__file__).resolve().parent / "templates" / "android-performance-bottleneck-report-template.docx"
DEFAULT_EN_TEMPLATE = pathlib.Path(__file__).resolve().parent / "templates" / "android-performance-bottleneck-report-template.en.docx"
DEFAULT_TEMPLATE = DEFAULT_EN_TEMPLATE
DEFAULT_RECORDS_PER_SAMPLE = 3.02
SDK_TARGET_RATIO = 0.95
BASELINE_USABLE_RATIO = 0.90
MIN_BASELINE_SAMPLES = 30
MIN_TRUSTED_WALL_TIME_MS = 946684800000  # 2000-01-01 00:00:00 UTC


def normalize_lang(lang):
    lang = (lang or "en").lower()
    if lang not in SUPPORTED_LANGS:
        raise ValueError(f"Unsupported language: {lang}. Supported languages: {', '.join(SUPPORTED_LANGS)}")
    return lang


def localized(lang, en, zh):
    return zh if normalize_lang(lang) == "zh" else en


def default_template_for_lang(lang):
    return DEFAULT_ZH_TEMPLATE if normalize_lang(lang) == "zh" else DEFAULT_EN_TEMPLATE


def join_localized(lang, items):
    return ("、" if normalize_lang(lang) == "zh" else ", ").join(items)


def count_word(lang):
    return "次" if normalize_lang(lang) == "zh" else "times"


def sdk_records_range(lang, values, records_per_sample):
    low, high = values
    if normalize_lang(lang) == "zh":
        return f"约 {low * records_per_sample:.0f}-{high * records_per_sample:.0f} 条 SDK 数据/s"
    return f"about {low * records_per_sample:.0f}-{high * records_per_sample:.0f} SDK records/s"


def sdk_records_value(lang, value, records_per_sample):
    if not value:
        return ""
    if normalize_lang(lang) == "zh":
        return f"约 {value * records_per_sample:.0f} 条 SDK 数据/s"
    return f"about {value * records_per_sample:.0f} SDK records/s"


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


def is_run_dir(path):
    return path.is_dir() and any((path / name).exists() for name in RUN_MARKER_FILES)


def run_sort_key(path):
    summary = read_json(path / "summary.json")
    if isinstance(summary.get("end_time_ms"), (int, float)):
        return float(summary["end_time_ms"])
    run = read_json(path / "run.json")
    if isinstance(run.get("start_time_ms"), (int, float)):
        return float(run["start_time_ms"])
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


def as_float(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def fmt_float(value, digits=2):
    number = as_float(value)
    if number is None:
        return ""
    return f"{number:.{digits}f}"


def fmt_count(value):
    number = as_float(value)
    if number is None:
        return ""
    return f"{number:.0f}"


def fmt_percent(value, digits=1):
    number = as_float(value)
    if number is None:
        return ""
    return f"{number:.{digits}f}%"


def fmt_kb_as_mb(value):
    number = as_float(value)
    if number is None:
        return ""
    return f"{number / 1024:.1f} MB"


def fmt_memory_mb(value):
    number = as_float(value)
    if number is None:
        return ""
    return f"{number:.0f} MB"


def fmt_bytes_as_mb(value):
    number = as_float(value)
    if number is None:
        return ""
    return f"{number / 1024 / 1024:.1f} MB"


def fmt_bytes_per_sec(value):
    number = as_float(value)
    if number is None:
        return ""
    if number >= 1024:
        return f"{number / 1024:.1f} KB/s"
    return f"{number:.0f} B/s"


def fmt_ns_as_ms(value):
    number = as_float(value)
    if number is None:
        return ""
    return f"{number / 1_000_000:.1f} ms"


def scenario_target(row):
    tags = row.get("tags") if isinstance(row.get("tags"), dict) else {}
    return as_float(tags.get("rate_per_sec"), 0.0) or 0.0


def scenario_actual(row):
    return as_float(row.get("completed_rate_per_second", row.get("actual_rate_per_second")), 0.0) or 0.0


def scenario_ratio(row):
    target = scenario_target(row)
    if target <= 0:
        return None
    return scenario_actual(row) / target


def scenario_errors(row):
    return as_float(row.get("error_count"), 0.0) or 0.0


def scenario_samples(row):
    return as_float(row.get("value"), 0.0) or 0.0


def baseline_assessment(row, lang):
    if not row:
        return False, localized(lang, "missing", "缺失"), localized(lang, "baseline is missing", "baseline 缺失")
    ratio = scenario_ratio(row)
    errors = scenario_errors(row)
    samples = scenario_samples(row)
    if errors > 0:
        return False, localized(lang, "invalid", "无效"), localized(
            lang,
            f"baseline request errors: {fmt_count(errors)}",
            f"baseline 请求错误 {fmt_count(errors)} 次",
        )
    if samples < MIN_BASELINE_SAMPLES:
        return False, localized(lang, "insufficient samples", "样本不足"), localized(
            lang,
            f"baseline has only {fmt_count(samples)} samples",
            f"baseline 样本仅 {fmt_count(samples)} 条",
        )
    if ratio is None:
        return False, localized(lang, "missing target", "目标缺失"), localized(lang, "baseline target throughput is missing", "baseline 缺少目标吞吐")
    ratio_text = fmt_percent(ratio * 100)
    if ratio < BASELINE_USABLE_RATIO:
        return False, localized(lang, "low throughput", "吞吐不足"), localized(lang, f"baseline completion ratio {ratio_text}", f"baseline 达成率 {ratio_text}")
    if ratio < SDK_TARGET_RATIO:
        return True, localized(lang, "near target", "接近目标"), localized(
            lang,
            f"baseline completion ratio {ratio_text}, no request errors, {fmt_count(samples)} samples",
            f"baseline 达成率 {ratio_text}，无请求错误，样本 {fmt_count(samples)} 条",
        )
    return True, localized(lang, "meets target", "可打满"), localized(
        lang,
        f"baseline completion ratio {ratio_text}, no request errors, {fmt_count(samples)} samples",
        f"baseline 达成率 {ratio_text}，无请求错误，样本 {fmt_count(samples)} 条",
    )


def completed_stress_rows(stress_rows):
    return {
        str(row.get("scenario", "")): row
        for row in stress_rows
        if row.get("metric") == "scenario.completed"
    }


def sdk_stress_rows(completed):
    rows = []
    for name, row in completed.items():
        if name == "baseline":
            continue
        if any(as_float(row.get(key), 0) for key in ("log_count", "rum_action_count", "rum_resource_count", "rum_error_count")):
            rows.append((name, row))
    return sorted(rows, key=lambda item: (scenario_target(item[1]), item[0]))


def estimate_records_per_sample(sdk_rows):
    total_records = 0.0
    total_samples = 0.0
    for _name, row in sdk_rows:
        samples = as_float(row.get("value"), 0) or 0
        records = sum(as_float(row.get(key), 0) or 0 for key in ("log_count", "rum_action_count", "rum_resource_count", "rum_error_count"))
        if samples > 0 and records > 0:
            total_samples += samples
            total_records += records
    if total_samples <= 0:
        return DEFAULT_RECORDS_PER_SAMPLE
    return total_records / total_samples


def rounded_range(max_value):
    max_value = max(1, int(round(max_value)))
    min_value = max(1, int(round(max_value * 0.8)))
    if min_value >= max_value:
        min_value = max(1, max_value - 1)
    return min_value, max_value


def format_range(values, unit):
    low, high = values
    if low == high:
        return f"{high} {unit}"
    return f"{low}-{high} {unit}"


def trusted_wall_time_ms(value):
    number = as_float(value, 0.0) or 0.0
    return number if number >= MIN_TRUSTED_WALL_TIME_MS else None


def report_datetime(run, summary, run_dir):
    for source in (run, summary):
        for key in ("start_wall_time_ms", "end_wall_time_ms", "created_at_ms", "start_time_ms", "end_time_ms"):
            trusted = trusted_wall_time_ms(source.get(key)) if isinstance(source, dict) else None
            if trusted:
                return datetime.fromtimestamp(trusted / 1000)
    fallback_mtime = max(
        path.stat().st_mtime
        for path in (run_dir, run_dir / "run.json", run_dir / "summary.json")
        if path.exists()
    )
    return datetime.fromtimestamp(fallback_mtime)


def display_run_id(run_id, lang):
    match = re.match(r"^19700101-\d{6}-([0-9a-fA-F]+)$", run_id)
    if match:
        return localized(lang, f"Run {match.group(1)} (device time not calibrated)", f"Run {match.group(1)}（设备时间未校准）")
    return run_id


def bool_text(value):
    return "true" if value else "false"


def device_tier(device, lang):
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
        low_signals.append(localized(lang, f"{cpu_cores:.0f} cores", f"{cpu_cores:.0f} 核"))
    if api_level and api_level < 26:
        low_signals.append(f"API {api_level:.0f}")
    if "armeabi-v7a" in abi:
        low_signals.append("32-bit ABI")
    if len(low_signals) >= 2:
        return localized(lang, "Low-end/legacy device", "低性能/老旧设备"), join_localized(lang, low_signals)
    if low_signals:
        return localized(lang, "Lower-end device", "偏低性能设备"), join_localized(lang, low_signals)
    return localized(lang, "Standard device", "常规设备"), localized(lang, "no obvious low-end signals", "未命中明显低端信号")


def build_integration_advice(config, device, baseline_ok, failing_name, failing_row,
                             ceiling_row, records_per_sample, log_signals,
                             max_sdk_p99_ms, max_sdk_cpu_avg, max_sdk_cpu, max_sdk_uid_bps,
                             comfort, burst, lang):
    tier, tier_reason = device_tier(device, lang)
    sdk_fails = failing_row is not None
    low_tier = tier == localized(lang, "Low-end/legacy device", "低性能/老旧设备")
    pressure_signals = [
        max_sdk_p99_ms >= 1000,
        max_sdk_cpu >= 80,
        max_sdk_cpu_avg >= 55,
        log_signals["cache_drop"] > 0,
        log_signals["file_lock_or_failed"] > 0,
        log_signals["session_replay_failed"] > 0,
    ]
    pressure_count = sum(1 for signal in pressure_signals if signal)
    if pressure_count >= 2 or max_sdk_p99_ms >= 1000 or (low_tier and sdk_fails):
        preset = localized(lang, "Conservative low-end profile", "低端保守档")
        page_size = 5
        sync_sleep = 1000
        log_sample = "0.1f"
        rum_sample = "0.2f"
        trace_sample = "0.1f"
        replay_sample = "0.03f"
        risk_level = localized(lang, "High", "高")
    elif sdk_fails or max_sdk_cpu_avg >= 45 or tier != localized(lang, "Standard device", "常规设备"):
        preset = localized(lang, "Balanced reduced-load profile", "均衡降载档")
        page_size = 10
        sync_sleep = 500
        log_sample = "0.3f"
        rum_sample = "0.3f"
        trace_sample = "0.2f"
        replay_sample = "0.05f"
        risk_level = localized(lang, "Medium", "中")
    else:
        preset = localized(lang, "Balanced profile", "均衡档")
        page_size = 10
        sync_sleep = 200
        log_sample = "0.5f"
        rum_sample = "0.5f"
        trace_sample = "0.3f"
        replay_sample = "0.1f"
        risk_level = localized(lang, "Low", "低")

    current_sync = (
        f"autoSync={bool_text(config.get('auto_sync'))}, pageSize={config.get('page_size', '')}, "
        f"syncSleepTime={config.get('sync_sleep_time_ms', '')}ms, compress={bool_text(config.get('compress'))}, "
        f"storage={'FileDataStore' if config.get('use_file_datastore') else 'SQLite'}"
    )
    comfort_sample_range = format_range(comfort, "sample/s")
    comfort_sdk_range = sdk_records_range(lang, comfort, records_per_sample)
    burst_sample_range = format_range(burst, "sample/s")
    burst_sdk_range = sdk_records_range(lang, burst, records_per_sample)
    caveat = (
        localized(lang, "The baseline helps rule out the producer threads as the primary bottleneck, so this recommendation can be used as an initial integration profile for this device tier.", "baseline 可用于排除压测生产线程是主要瓶颈，本次建议可作为该设备档位的初始接入参数。")
        if baseline_ok
        else localized(lang, "The baseline itself did not meet target, so capacity conclusions are conservative. Confirm the HTTP target, network, and test threads, then retest on the same device.", "baseline 本身未打满，容量结论偏保守；建议先确认 HTTP 目标、网络和测试线程，再用同一设备复测。")
    )
    sdk_drop = (
        localized(lang, f"{failing_name} starts dropping below target at {scenario_target(failing_row):.0f} sample/s", f"{failing_name} 从 {scenario_target(failing_row):.0f} sample/s 档开始掉速")
        if failing_row
        else localized(lang, "No obvious throughput drop was observed in the tested SDK tiers", "已测 SDK 档位未出现明显吞吐掉速")
    )
    ceiling_actual = scenario_actual(ceiling_row) if ceiling_row else 0.0
    compress_recommendation = localized(lang, "keep true", "保持 true")
    if max_sdk_cpu_avg >= 55 and max_sdk_uid_bps < 64 * 1024:
        compress_recommendation = localized(lang, "keep true by default; if CPU remains high and upload traffic is acceptable, A/B retest false separately", "默认保持 true；若 CPU 仍高且上传流量可接受，单独 A/B 复测 false")

    cpu_score = 10 + min(24, max_sdk_cpu_avg / 3)
    if max_sdk_cpu >= 80:
        cpu_score += 10
    if sdk_fails:
        cpu_score += 8
    if low_tier:
        cpu_score += 8

    sync_score = 8 + min(12, log_signals["cache_drop"] * 3) + min(10, log_signals["file_lock_or_failed"] * 4)
    if log_signals["sync_poll_ready"]:
        sync_score += 4
    if log_signals["upload_url_missing"]:
        sync_score += 5

    log_score = (10 if config.get("enable_log") else 0) + min(
        20,
        log_signals["log_cache_insert"] / 4 + log_signals["log_batch_prepared"] / 4,
    )
    if log_signals["cache_drop"]:
        log_score += 4

    rum_score = (10 if config.get("enable_rum") else 0) + min(20, log_signals["rum_data_write"] / 5)
    if log_signals["rum_data_update"]:
        rum_score += 3
    if max_sdk_p99_ms >= 100:
        rum_score += 4

    trace_score = 8 if config.get("enable_trace") else 0
    if max_sdk_uid_bps:
        trace_score += min(10, max_sdk_uid_bps / (64 * 1024) * 4)
    if max_sdk_p99_ms >= 100:
        trace_score += 3

    replay_score = 8 if config.get("enable_session_replay") else 0
    replay_score += min(12, log_signals["session_replay_start"] * 3 + log_signals["session_replay_new_view"] * 2)
    replay_score += min(10, log_signals["session_replay_failed"] * 5 + log_signals["session_replay_invalid_context"] * 2)
    if config.get("enable_session_replay") and max_sdk_cpu_avg >= 45:
        replay_score += 5

    impact_items = [
        {
            "name": localized(lang, "Device headroom / CPU tail latency", "设备余量 / CPU 长尾"),
            "score": cpu_score,
            "evidence": localized(
                lang,
                f"{tier}: {tier_reason}; SDK CPU avg max {max_sdk_cpu_avg:.1f}%, peak {max_sdk_cpu:.1f}%; API p99 max {max_sdk_p99_ms:.1f} ms.",
                f"{tier}：{tier_reason}；SDK CPU 平均最高 {max_sdk_cpu_avg:.1f}%，峰值 {max_sdk_cpu:.1f}%；API p99 最高 {max_sdk_p99_ms:.1f} ms。",
            ),
            "direction": localized(lang, "Reduce high-frequency collection and concentrated background sync first; avoid stacking SDK background work on app startup or business peaks.", "优先减少高频采集与后台同步集中度，避免启动页或业务高峰叠加 SDK 后台处理。"),
            "business": localized(lang, "Trade-offs are required among realtime behavior, coverage, and diagnostic granularity.", "实时性、覆盖率或诊断颗粒度需要做取舍。"),
        },
        {
            "name": localized(lang, "Sync / cache / retry", "同步 / 缓存 / 重试"),
            "score": sync_score,
            "evidence": localized(
                lang,
                f"sync poll {log_signals['sync_poll_ready']} times; cache drops {log_signals['cache_drop']}; file lock/write failures {log_signals['file_lock_or_failed']}; missing upload URL {log_signals['upload_url_missing']}.",
                f"同步轮询 {log_signals['sync_poll_ready']} 次；缓存丢弃 {log_signals['cache_drop']} 次；文件锁/写入失败 {log_signals['file_lock_or_failed']} 次；上传地址缺失 {log_signals['upload_url_missing']} 次。",
            ),
            "direction": localized(lang, "Reduce per-sync pressure, control failed retries and cache backlog, and clear old cache before retesting.", "降低单轮同步压力，控制失败重试和缓存堆积，复测前清理旧缓存。"),
            "business": localized(lang, "Reporting latency, short-window delivery rate, or offline retention can change.", "数据上报延迟、短时送达率或离线缓存保留量会变化。"),
        },
        {
            "name": "Log",
            "score": log_score,
            "evidence": localized(
                lang,
                f"log cache writes {log_signals['log_cache_insert']}; log batches prepared {log_signals['log_batch_prepared']}; cache drops {log_signals['cache_drop']}.",
                f"日志缓存写入 {log_signals['log_cache_insert']} 次；日志批次准备 {log_signals['log_batch_prepared']} 次；缓存丢弃 {log_signals['cache_drop']} 次。",
            ),
            "direction": localized(lang, "Reduce low-value log collection, filter lower log levels, and control console capture scope.", "减少低价值日志采集，过滤低等级日志，控制 console 捕获范围。"),
            "business": localized(lang, "Coverage for info/debug-level troubleshooting will decrease.", "info/debug 级问题排查覆盖会下降。"),
        },
        {
            "name": "RUM",
            "score": rum_score,
            "evidence": localized(
                lang,
                f"RUM write signals {log_signals['rum_data_write']} (insert {log_signals['rum_data_insert']} / update {log_signals['rum_data_update']} / drop {log_signals['cache_drop']}).",
                f"RUM 写入信号 {log_signals['rum_data_write']} 次（insert {log_signals['rum_data_insert']} / update {log_signals['rum_data_update']} / drop {log_signals['cache_drop']}）。",
            ),
            "direction": localized(lang, "Lower ordinary session sampling while preserving error sessions, key Views, and key Resources first.", "降低普通会话采样，优先保留错误会话、关键 View 和关键 Resource。"),
            "business": localized(lang, "Ordinary session statistical coverage decreases, but error analysis should be preserved as much as possible.", "普通会话统计覆盖率下降，但错误分析能力应尽量保留。"),
        },
        {
            "name": localized(lang, "Trace / Resource correlation", "Trace / Resource 关联"),
            "score": trace_score,
            "evidence": localized(
                lang,
                f"Trace enabled {bool_text(config.get('enable_trace'))}; UID network avg max {fmt_bytes_per_sec(max_sdk_uid_bps)}; Trace adds Resource and distributed context processing.",
                f"Trace 开关 {bool_text(config.get('enable_trace'))}；UID 网络均值最高 {fmt_bytes_per_sec(max_sdk_uid_bps)}；Trace 会叠加 Resource 和链路上下文处理。",
            ),
            "direction": localized(lang, "Inject trace context only for key network requests and filter high-frequency low-value requests.", "只对关键网络请求注入链路信息，过滤高频低价值请求。"),
            "business": localized(lang, "End-to-end trace completeness decreases, and some requests cannot be linked to backend traces.", "端到端链路完整性下降，部分请求无法串联后端链路。"),
        },
        {
            "name": "Session Replay",
            "score": replay_score,
            "evidence": localized(
                lang,
                f"recording starts {log_signals['session_replay_start']}; new views {log_signals['session_replay_new_view']}; upload success/failure {log_signals['session_replay_success']} / {log_signals['session_replay_failed']}; invalid RUM context {log_signals['session_replay_invalid_context']}.",
                f"录制启动 {log_signals['session_replay_start']} 次；新 view 记录 {log_signals['session_replay_new_view']} 次；上传成功/失败 {log_signals['session_replay_success']} / {log_signals['session_replay_failed']}；无效 RUM context {log_signals['session_replay_invalid_context']} 次。",
            ),
            "direction": localized(lang, "Enable only for key flows, error sessions, or gray-release cohorts, and delay initialization where possible.", "仅在关键流程、错误会话或灰度人群开启，并尽量延后初始化。"),
            "business": localized(lang, "Replay samples for ordinary sessions decrease, reducing reproduction material coverage.", "普通会话回放样本减少，问题复现材料覆盖下降。"),
        },
    ]

    total_score = sum(max(0.0, item["score"]) for item in impact_items) or 1.0
    running_percent = 0
    sorted_impact_items = sorted(impact_items, key=lambda item: item["score"], reverse=True)
    for index, item in enumerate(sorted_impact_items):
        if index == len(sorted_impact_items) - 1:
            percent = max(0, 100 - running_percent)
        else:
            percent = round(max(0.0, item["score"]) / total_score * 100)
            running_percent += percent
        if percent >= 25:
            level = localized(lang, "High", "高")
        elif percent >= 15:
            level = localized(lang, "Medium", "中")
        else:
            level = localized(lang, "Low", "低")
        item["weight"] = localized(lang, f"{level} / about {percent}%", f"{level} / 约 {percent}%")

    top_impact = join_localized(lang, [item["name"] for item in sorted_impact_items[:2]])
    impact_advice = "\n".join(
        localized(
            lang,
            f"{item['name']}: {item['weight']}. Evidence: {item['evidence']} Tuning direction: {item['direction']} Business impact: {item['business']}",
            f"{item['name']}: {item['weight']}。证据：{item['evidence']} 调优方向：{item['direction']} 业务影响：{item['business']}",
        )
        for item in sorted_impact_items
    )

    return {
        "recommend_risk_level": risk_level,
        "recommend_headline": localized(
            lang,
            f"This chapter does not output fixed recommended configuration values. It shows the main performance-impact weights and tuning priority for this run. Primary impact items: {top_impact}.",
            f"本章不输出固定推荐配置值，只展示本次压测下影响性能的主要权重和调优优先级；主要影响项为：{top_impact}。",
        ),
        "recommend_caveat": localized(
            lang,
            "Weights are rule-based scores from a single stress run, not true cost shares from module ablation. For true shares, retest with Log, RUM, Trace, Replay, sync, and cache disabled one at a time.",
            "权重为基于本次单次压测证据的规则评分，不等同模块消融实验的真实耗时占比；如需真实占比，应按 Log、RUM、Trace、Replay、同步/缓存逐项关闭复测。",
        ),
        "recommend_device_tier": tier,
        "recommend_device_reason": tier_reason,
        "recommend_baseline": localized(lang, "baseline meets target", "baseline 可打满") if baseline_ok else localized(lang, "baseline did not meet target or has insufficient samples", "baseline 未打满或样本不足"),
        "recommend_sdk_drop": sdk_drop,
        "recommend_ceiling": localized(lang, f"highest actual {ceiling_actual:.2f} sample/s", f"最高实际 {ceiling_actual:.2f} sample/s") if ceiling_row else localized(lang, "no SDK scenario recorded", "未记录 SDK 场景"),
        "recommend_cpu": localized(lang, f"SDK CPU avg max {max_sdk_cpu_avg:.1f}%, peak {max_sdk_cpu:.1f}%", f"SDK CPU 平均最高 {max_sdk_cpu_avg:.1f}%，峰值 {max_sdk_cpu:.1f}%"),
        "recommend_p99": localized(lang, f"API p99 max {max_sdk_p99_ms:.1f} ms", f"API p99 最高 {max_sdk_p99_ms:.1f} ms"),
        "recommend_log_signal": (
            localized(
                lang,
                f"cache drops {log_signals['cache_drop']}, Replay failures {log_signals['session_replay_failed']}, file lock/write failure signals {log_signals['file_lock_or_failed']}",
                f"缓存丢弃 {log_signals['cache_drop']} 次，Replay 失败 {log_signals['session_replay_failed']} 次，文件锁/写入失败信号 {log_signals['file_lock_or_failed']} 次",
            )
        ),
        "sync_current": localized(lang, f"sync polls {log_signals['sync_poll_ready']}; cache drops {log_signals['cache_drop']}; file lock/write failures {log_signals['file_lock_or_failed']}.", f"同步轮询 {log_signals['sync_poll_ready']} 次；缓存丢弃 {log_signals['cache_drop']} 次；文件锁/写入失败 {log_signals['file_lock_or_failed']} 次。"),
        "sync_setting": localized(lang, "Reduce per-sync pressure, control failed retries and cache backlog, and prioritize sync/cache ablation retests.", "降低单轮同步压力，控制失败重试和缓存堆积，优先做同步/缓存消融复测。"),
        "sync_setting_reason": localized(lang, "Reduces background processing peaks; product usage must accept changes in reporting latency, delivery rate, or offline retention.", "降低后台处理峰值；业务侧需要接受上报延迟、送达率或离线保留量变化。"),
        "cache_current": f"useFileDataStore={bool_text(config.get('use_file_datastore'))}",
        "cache_setting": localized(lang, "Compare cache strategy with same-device A/B tests; focus on CPU, PSS, p99, and discard signals instead of prescribing fixed cache values.", "按同设备 A/B 对比缓存策略，关注 CPU、PSS、p99 和丢弃信号，而不是直接给固定缓存参数。"),
        "cache_setting_reason": localized(lang, "Cache strategy affects disk usage, abnormal backlog, and offline retention.", "缓存策略会影响磁盘占用、异常堆积和离线保留能力。"),
        "log_current": f"enable={bool_text(config.get('enable_log'))}",
        "log_setting": localized(lang, "Reduce low-value log collection, filter lower log levels, and control console capture scope.", "减少低价值日志采集，过滤低等级日志，控制 console 捕获范围。"),
        "log_setting_reason": localized(lang, "Log is a high-frequency entry point; reducing cost lowers lower-level log coverage.", "Log 是高频入口，降低开销会减少低等级日志覆盖。"),
        "rum_current": f"enable={bool_text(config.get('enable_rum'))}",
        "rum_setting": localized(lang, "Reduce ordinary session collection density while preserving error sessions, key Views, and key Resources first.", "降低普通会话采集密度，优先保留错误会话、关键 View 和关键 Resource。"),
        "rum_setting_reason": localized(lang, "Ordinary session statistical coverage decreases, but error analysis should be preserved as much as possible.", "普通会话统计覆盖会下降，但错误分析能力应尽量保留。"),
        "trace_current": f"enable={bool_text(config.get('enable_trace'))}",
        "trace_setting": localized(lang, "Keep trace correlation only for key network requests and filter high-frequency low-value requests.", "仅对关键网络请求保留链路关联，过滤高频低价值请求。"),
        "trace_setting_reason": localized(lang, "Trace completeness decreases, so use it according to business-critical paths.", "链路完整性会下降，适合按业务关键路径取舍。"),
        "replay_current": f"enable={bool_text(config.get('enable_session_replay'))}",
        "replay_setting": localized(lang, "Enable only for key flows, error sessions, or gray-release cohorts, and delay initialization where possible.", "只在关键流程、错误会话或灰度人群开启，并尽量延后初始化。"),
        "replay_setting_reason": localized(lang, "Replay samples decrease, but UI recording, serialization, and upload pressure can drop clearly.", "回放样本会减少，但可明显降低 UI 录制、序列化和上传压力。"),
        "preset_low_config": localized(lang, "High-weight item", "高权重项"),
        "preset_low_use": localized(lang, "Prioritize first: usually indicates dominant CPU/tail-latency, cache/sync, Replay, or high-frequency write signals. Start with single-item ablation and gradual rollout.", "优先处理：通常对应 CPU/长尾、缓存/同步、Replay 或高频数据写入等主导信号；建议先做单项消融和灰度收敛。"),
        "preset_balanced_config": localized(lang, "Medium-weight item", "中权重项"),
        "preset_balanced_use": localized(lang, "Treat as second priority and decide whether to lower collection density or filter low-value data according to business value.", "作为第二优先级处理：结合业务价值决定是否降低采集密度或过滤低价值数据。"),
        "preset_full_config": localized(lang, "Low-weight item", "低权重项"),
        "preset_full_use": localized(lang, "Do not optimize first unless the business scenario depends on it or later retests increase its weight.", "暂不作为首要优化目标，除非业务场景明确依赖该能力或后续复测权重升高。"),
        "performance_parameter_advice": impact_advice,
        "performance_impact_items": sorted_impact_items,
        "recommend_preset": top_impact,
    }


def first_failing_sdk_row(sdk_rows, threshold=SDK_TARGET_RATIO):
    for name, row in sdk_rows:
        ratio = scenario_ratio(row)
        if ratio is not None and ratio < threshold:
            return name, row
    return None, None


def max_sdk_actual_row(sdk_rows):
    if not sdk_rows:
        return None, None
    return max(sdk_rows, key=lambda item: scenario_actual(item[1]))


def count_log_signals(log_text, run_id):
    def count_pattern(pattern):
        return len(re.findall(pattern, log_text))

    old_run_pattern = re.compile(r"run_id=([0-9]{8}-[0-9]{6}-[0-9a-fA-F]+)")
    old_run_refs = 0
    for match in old_run_pattern.finditer(log_text):
        if match.group(1) != run_id:
            old_run_refs += 1
    rum_data_write = count_pattern(r"FTTrackInner syncDataBackground:")
    log_cache_insert = count_pattern(r"judgeLogCachePolicy:insert-result=true")
    return {
        "sync_data_count": log_text.count("Sync Data Count") + rum_data_write + log_cache_insert,
        "sync_poll_ready": count_pattern(r"Sync Poll Ready"),
        "rum_data_write": rum_data_write,
        "rum_data_insert": count_pattern(r"FTTrackInner syncDataBackground:[^\n]*insert=true"),
        "rum_data_update": count_pattern(r"FTTrackInner syncDataBackground:[^\n]*\bupdate\b"),
        "log_cache_insert": log_cache_insert,
        "log_batch_prepared": count_pattern(r"TrackLogManager Sending log batch"),
        "sync_success": log_text.count("Sync Success"),
        "session_replay_failed": log_text.count("Session Upload Failed"),
        "session_replay_success": log_text.count("Session Upload Success"),
        "session_replay_start": count_pattern(r"SessionReplayFeature start record"),
        "session_replay_stop": count_pattern(r"SessionReplayFeature stopRecording"),
        "session_replay_new_view": count_pattern(r"SessionReplayRecordWriter SR forceNew"),
        "session_replay_invalid_context": count_pattern(r"RumContextDataHandler SR RumContextDataHandler: Invalid RUM context"),
        "upload_url_missing": log_text.count("Upload URL not configured"),
        "cache_drop": log_text.count("drop by Cache limit"),
        "file_lock_or_failed": log_text.count("FileLockInterruptionException") + log_text.count("failed: null"),
        "old_run_refs": old_run_refs,
    }


def build_analysis(run, summary, completed, resource_summary, log_signals, run_dir, lang):
    config = run.get("config", {}) if isinstance(run.get("config"), dict) else {}
    device = run.get("device", {}) if isinstance(run.get("device"), dict) else {}
    sdk_rows = sdk_stress_rows(completed)
    records_per_sample = estimate_records_per_sample(sdk_rows)
    failing_name, failing_row = first_failing_sdk_row(sdk_rows)
    ceiling_name, ceiling_row = max_sdk_actual_row(sdk_rows)
    ceiling_sample = scenario_actual(ceiling_row) if ceiling_row else 0.0
    reference_row = failing_row or ceiling_row
    reference_sample = scenario_actual(reference_row) if reference_row else ceiling_sample
    if reference_sample <= 0:
        reference_sample = scenario_actual(completed.get("baseline", {}))
    comfort = rounded_range(reference_sample * 0.65 if reference_sample > 0 else 1)
    burst = rounded_range(reference_sample * 0.9 if reference_sample > 0 else comfort[1])
    if burst[0] <= comfort[1]:
        burst = (comfort[1] + 2, max(comfort[1] + 2, burst[1]))

    failing_target = scenario_target(failing_row) if failing_row else None
    avoid_sample = f">= {failing_target:.0f} sample/s" if failing_target else f">= {math.ceil(max(ceiling_sample * 1.2, 1))} sample/s"
    avoid_sdk = ""
    if failing_target:
        avoid_sdk = localized(lang, f">= {failing_target * records_per_sample:.0f} SDK records/s", f">= {failing_target * records_per_sample:.0f} 条 SDK 数据/s")

    max_sdk_p99_ms = max((as_float(row.get("api_call_p99_ns"), 0) or 0) / 1_000_000 for _name, row in sdk_rows) if sdk_rows else 0
    scenarios = resource_summary.get("scenario_summaries", {}) if isinstance(resource_summary.get("scenario_summaries"), dict) else {}
    sdk_resource_summaries = [values for name, values in scenarios.items() if name.startswith("sdk_")]
    max_sdk_cpu_avg = max((as_float(values.get("cpu_process_pct_total_avg"), 0) or 0) for values in sdk_resource_summaries) if sdk_resource_summaries else 0
    max_sdk_cpu = max((as_float(values.get("cpu_process_pct_total_max"), 0) or 0) for values in sdk_resource_summaries) if sdk_resource_summaries else 0
    max_sdk_uid_bps = max((as_float(values.get("network_uid_total_bytes_per_sec_avg"), 0) or 0) for values in sdk_resource_summaries) if sdk_resource_summaries else 0

    baseline_row = completed.get("baseline", {})
    baseline_ratio = scenario_ratio(baseline_row)
    baseline_ok, baseline_status, baseline_reason = baseline_assessment(baseline_row, lang)
    sdk_fails = failing_row is not None
    log_pressure = log_signals["cache_drop"] > 0 or log_signals["file_lock_or_failed"] > 0 or log_signals["session_replay_failed"] > 0

    if baseline_ok and sdk_fails:
        bottleneck_type = localized(lang, "SDK local processing path composite bottleneck (CPU / file persistence / sync scheduling)", "SDK 本地处理链路复合瓶颈（CPU / 文件落盘 / 同步调度）")
        overall_verdict = localized(lang, "SDK-side bottleneck", "SDK 侧瓶颈")
    elif not baseline_ok:
        bottleneck_type = localized(lang, "Device or stress framework throughput bottlenecks before the SDK", "设备或压测框架整体吞吐先于 SDK 达到瓶颈")
        overall_verdict = localized(lang, "Invalid baseline", "基线无效") if baseline_status == localized(lang, "invalid", "无效") else localized(lang, "Insufficient baseline", "基线不足")
    else:
        bottleneck_type = localized(lang, "No obvious bottleneck observed", "未观察到明显瓶颈")
        overall_verdict = localized(lang, "No bottleneck observed", "未见瓶颈")

    if max_sdk_p99_ms >= 1000 or (sdk_fails and log_pressure) or max_sdk_cpu >= 80:
        risk_level = localized(lang, "High", "高")
    elif max_sdk_cpu_avg >= 50 or sdk_fails:
        risk_level = localized(lang, "Medium", "中")
    else:
        risk_level = localized(lang, "Low", "低")

    one_line_reason = (
        localized(lang, f"{baseline_reason}; SDK ceiling about {ceiling_sample:.2f} sample/s", f"{baseline_reason}；SDK 上限约 {ceiling_sample:.2f} sample/s")
    )
    risk_driver = localized(lang, f"API p99 max {max_sdk_p99_ms:.1f} ms, CPU peak {max_sdk_cpu:.1f}%", f"API p99 最高 {max_sdk_p99_ms:.1f} ms，CPU 峰值 {max_sdk_cpu:.1f}%")
    comfort_sample_range = format_range(comfort, "sample/s")
    comfort_sdk_range = sdk_records_range(lang, comfort, records_per_sample)
    burst_sample_range = format_range(burst, "sample/s")
    burst_sdk_range = sdk_records_range(lang, burst, records_per_sample)
    ceiling_sample_value = f"{ceiling_sample:.2f} sample/s" if ceiling_sample else ""
    ceiling_sdk_value = sdk_records_value(lang, ceiling_sample, records_per_sample)

    enabled = []
    for label, key in (("Log", "enable_log"), ("RUM", "enable_rum"), ("Trace", "enable_trace"), ("Session Replay", "enable_session_replay")):
        if config.get(key):
            enabled.append(label)
    feature_switches = " / ".join(enabled) if enabled else localized(lang, "not recorded", "未记录")
    sync_policy = (
        f"autoSync={config.get('auto_sync')}, pageSize={config.get('page_size')}, "
        f"sleep={config.get('sync_sleep_time_ms')}ms, compress={config.get('compress')}, "
        f"logSample={config.get('log_sampling_rate', '1.0')}, traceSample={config.get('trace_sampling_rate', '1.0')}"
    )
    device_snapshot_parts = []
    model = device.get("model")
    api_level = device.get("api_level")
    abi = device.get("abi")
    total_memory = fmt_memory_mb(device.get("total_mem_mb"))
    cpu_cores = fmt_count(device.get("cpu_core_count"))
    memory_class = fmt_memory_mb(device.get("memory_class_mb"))
    if model:
        device_snapshot_parts.append(str(model))
    if api_level not in (None, ""):
        device_snapshot_parts.append(f"API {api_level}")
    if abi:
        device_snapshot_parts.append(str(abi))
    if total_memory:
        device_snapshot_parts.append(f"RAM={total_memory}")
    if cpu_cores:
        device_snapshot_parts.append(f"CPU={cpu_cores} {localized(lang, 'cores', '核')}")
    if "low_ram" in device:
        device_snapshot_parts.append(f"low_ram={device.get('low_ram')}")
    if memory_class:
        device_snapshot_parts.append(f"memoryClass={memory_class}")
    device_snapshot = " / ".join(device_snapshot_parts)
    sdk_versions = (
        f"agent {run.get('sdk_version', '')}, native {run.get('native_version', '')}, "
        f"session replay {run.get('session_replay_version', '')}"
    )
    conversion_formula = localized(
        lang,
        f"1 sample ~= {records_per_sample:.2f} SDK records (estimated from this run's log/action/resource/error counts)",
        f"1 sample ~= {records_per_sample:.2f} 条 SDK 数据（按本次 log/action/resource/error 计数估算）",
    )

    target_text = localized(lang, f"{failing_target:.0f} sample/s tier", f"{failing_target:.0f} sample/s 档") if failing_target else localized(lang, "the highest tested tier", "已测最高档")
    core_conclusion = (
        localized(
            lang,
            f"This stress run is assessed as {bottleneck_type}. Throughput begins falling short at {target_text}. "
            f"Observed ceiling is about {ceiling_sample:.2f} sample/s ({ceiling_sdk_value}). "
            f"Recommended comfortable continuous consumption is {comfort_sample_range}, or {comfort_sdk_range}.",
            f"本次压测判断为{bottleneck_type}。{target_text}开始出现吞吐不足，"
            f"观测上限约 {ceiling_sample:.2f} sample/s（{ceiling_sdk_value}）。"
            f"舒适连续消费量建议控制在 {comfort_sample_range}，即 {comfort_sdk_range}。",
        )
    )
    throughput_interpretation = (
        localized(
            lang,
            f"{baseline_reason}; "
            f"{'it helps rule out the stress producer threads as the primary bottleneck' if baseline_ok else 'stress producer threads or overall device load should be reviewed first'}. "
            f"In SDK scenarios, {target_text} did not meet target stably; highest actual throughput was {ceiling_sample:.2f} sample/s.",
            f"{baseline_reason}，"
            f"{'可用于排除压测生产线程本身是主要瓶颈' if baseline_ok else '需要先复核压测生产线程或设备整体负载'}。"
            f"SDK 场景中，{target_text}未能稳定打满，最高实际吞吐为 {ceiling_sample:.2f} sample/s。",
        )
    )
    resource_interpretation = (
        localized(
            lang,
            f"SDK scenario CPU avg max was {max_sdk_cpu_avg:.1f}%, peak max was {max_sdk_cpu:.1f}%. "
            f"UID network avg max was {fmt_bytes_per_sec(max_sdk_uid_bps)}. If this is far below total device traffic and CPU pressure, "
            "local processing, cache, or sync scheduling pressure is usually the first diagnosis.",
            f"SDK 场景 CPU 平均最高 {max_sdk_cpu_avg:.1f}%，峰值最高 {max_sdk_cpu:.1f}%。"
            f"UID 网络均值最高 {fmt_bytes_per_sec(max_sdk_uid_bps)}，如果该值远低于设备总流量和 CPU 压力，"
            "通常优先判断为本地处理、缓存或同步调度压力。",
        )
    )
    bottleneck_paragraph = (
        localized(
            lang,
            f"{bottleneck_type}. Main evidence: {throughput_interpretation} Also, {resource_interpretation} "
            f"SDK internal logs show Session Replay upload failures {log_signals['session_replay_failed']}, "
            f"cache drops {log_signals['cache_drop']}, and file lock/write failure signals {log_signals['file_lock_or_failed']}.",
            f"{bottleneck_type}。主要证据是：{throughput_interpretation}"
            f"同时 {resource_interpretation}"
            f"SDK 内部日志中 Session Replay 上传失败 {log_signals['session_replay_failed']} 次、"
            f"缓存丢弃 {log_signals['cache_drop']} 次、文件锁或写入失败信号 {log_signals['file_lock_or_failed']} 次。",
        )
    )

    external_statement = (
        localized(
            lang,
            f"On {device.get('model', 'target')} with {feature_switches} enabled, keep continuous SDK data consumption within {comfort_sdk_range}; "
            f"short bursts should not stay above {burst_sdk_range} for long.",
            f"在 {feature_switches} 开启、{device.get('model', '目标')} 设备上，"
            f"建议连续 SDK 数据消费量控制在 {comfort_sdk_range} 以内；"
            f"短时峰值建议不长期超过 {burst_sdk_range}。",
        )
    )
    integration_advice = build_integration_advice(
        config,
        device,
        baseline_ok,
        failing_name,
        failing_row,
        ceiling_row,
        records_per_sample,
        log_signals,
        max_sdk_p99_ms,
        max_sdk_cpu_avg,
        max_sdk_cpu,
        max_sdk_uid_bps,
        comfort,
        burst,
        lang,
    )

    return {
        "records_per_sample": records_per_sample,
        "feature_switches": feature_switches,
        "sync_policy": sync_policy,
        "device_snapshot": device_snapshot,
        "sdk_versions": sdk_versions,
        "sync_config": sync_policy,
        "conversion_formula": conversion_formula,
        "overall_verdict": overall_verdict,
        "one_line_reason": one_line_reason,
        "comfort_rps": comfort_sample_range,
        "comfort_sdk_rps": comfort_sdk_range,
        "ceiling_rps": ceiling_sample_value,
        "ceiling_sdk_rps": ceiling_sdk_value,
        "risk_level": risk_level,
        "risk_driver": risk_driver,
        "core_conclusion": core_conclusion,
        "bottleneck_type": bottleneck_type,
        "bottleneck_evidence": "stress.jsonl + resource_summary.json + sdk-inner.log",
        "comfort_range": localized(lang, f"{comfort_sample_range}, {comfort_sdk_range}", f"{comfort_sample_range}，{comfort_sdk_range}"),
        "comfort_evidence": localized(lang, "throughput completion ratio, CPU, API p99, log anomalies", "吞吐达成率、CPU、API p99、日志异常"),
        "avoid_range": localized(lang, f"{avoid_sample}, {avoid_sdk}", f"{avoid_sample}，{avoid_sdk}") if avoid_sdk else avoid_sample,
        "avoid_evidence": localized(lang, "target miss, tail latency, cache/retry anomalies", "无法打满、长尾调用、缓存/重试异常"),
        "applicable_assumptions": localized(lang, f"{feature_switches}; {sync_policy}", f"{feature_switches}；{sync_policy}"),
        "assumptions_source": "run.json",
        "throughput_interpretation": throughput_interpretation,
        "resource_interpretation": resource_interpretation,
        "sync_observation": (
            localized(
                lang,
                f"sync polls {log_signals['sync_poll_ready']}; RUM write signals {log_signals['rum_data_write']} "
                f"(insert {log_signals['rum_data_insert']} / update {log_signals['rum_data_update']} / drop {log_signals['cache_drop']}); "
                f"log cache writes {log_signals['log_cache_insert']}; missing upload URL {log_signals['upload_url_missing']}; "
                f"real upload success {log_signals['sync_success']}"
                + (" (short-circuited by missing upload URL in this run)" if log_signals["upload_url_missing"] and not log_signals["sync_success"] else ""),
                f"同步轮询 {log_signals['sync_poll_ready']} 次；RUM 写入信号 {log_signals['rum_data_write']} 次"
                f"（insert {log_signals['rum_data_insert']} / update {log_signals['rum_data_update']} / drop {log_signals['cache_drop']}）；"
                f"日志缓存写入 {log_signals['log_cache_insert']} 次；上传地址缺失 {log_signals['upload_url_missing']} 次；"
                f"真实上传成功 {log_signals['sync_success']} 次"
                + ("（本次被上传地址缺失短路）" if log_signals["upload_url_missing"] and not log_signals["sync_success"] else ""),
            )
        ),
        "sync_impact": (
            localized(lang, "This run had local writes and batch preparation, but the missing upload URL prevents using upload success rate to judge path performance.", "本次有本地数据写入与批次准备，但由于上传地址缺失，无法用上传成功率判断链路性能")
            if log_signals["upload_url_missing"]
            else localized(lang, "Used to judge whether background sync is active and whether it may amplify local queue pressure.", "用于判断后台同步是否活跃，以及是否可能放大本地队列压力")
        ),
        "sync_recommendation": localized(lang, "Retest with pageSize, syncSleep, and autoSync adjusted separately.", "复测时分别调整 pageSize、syncSleep 和 autoSync"),
        "file_cache_observation": localized(lang, f"cache drops {log_signals['cache_drop']}, file lock/write failure signals {log_signals['file_lock_or_failed']}", f"缓存丢弃 {log_signals['cache_drop']} 次，文件锁/写入失败信号 {log_signals['file_lock_or_failed']} 次"),
        "file_cache_impact": localized(lang, "Signals suggest local persistence, file lock contention, or cache queue pressure.", "存在本地落盘、文件锁竞争或缓存队列压力迹象") if log_signals["cache_drop"] or log_signals["file_lock_or_failed"] else localized(lang, "No obvious local cache anomaly was observed.", "未观察到明显本地缓存异常"),
        "file_cache_recommendation": localized(lang, "Preserve unconfirmed SDK data; retest FileDataStore configurations only in a verified isolated environment.", "保留上传未确认的 SDK 数据；仅在确认隔离的环境中复测 FileDataStore 配置。"),
        "replay_observation": (
            localized(
                lang,
                f"Session Replay recording started {log_signals['session_replay_start']} times and stopped {log_signals['session_replay_stop']} times; "
                f"new views {log_signals['session_replay_new_view']}; upload success {log_signals['session_replay_success']}, "
                f"failures {log_signals['session_replay_failed']}"
                + (
                    " (no Replay upload result observed in this run)"
                    if log_signals["upload_url_missing"]
                    and not log_signals["session_replay_success"]
                    and not log_signals["session_replay_failed"]
                    else ""
                )
                + f"; invalid RUM context {log_signals['session_replay_invalid_context']}",
                f"Session Replay 录制启动 {log_signals['session_replay_start']} 次、停止 {log_signals['session_replay_stop']} 次，"
                f"新 view 记录 {log_signals['session_replay_new_view']} 次；上传成功 {log_signals['session_replay_success']} 次，"
                f"失败 {log_signals['session_replay_failed']} 次"
                + (
                    "（本次未观察到 Replay 上传结果）"
                    if log_signals["upload_url_missing"]
                    and not log_signals["session_replay_success"]
                    and not log_signals["session_replay_failed"]
                    else ""
                )
                + f"；无效 RUM context {log_signals['session_replay_invalid_context']} 次",
            )
        ),
        "replay_impact": (
            localized(lang, "Replay recording and segment records were observed, but a missing upload URL prevents upload success/failure signals.", "本次观察到 Replay 录制与片段记录，但上传地址缺失时不会产生上传成功/失败信号")
            if log_signals["session_replay_start"] or log_signals["session_replay_new_view"]
            else localized(lang, "No obvious Replay recording or upload-failure pressure was observed.", "未观察到明显 Replay 录制或上传失败压力")
        ),
        "replay_recommendation": localized(lang, "Disable Session Replay or fix the upload environment, then run ablation retests.", "关闭 Session Replay 或修复上传环境后做消融复测"),
        "history_observation": localized(lang, f"old run_id references {log_signals['old_run_refs']}", f"旧 run_id 引用 {log_signals['old_run_refs']} 次"),
        "history_impact": localized(lang, "Historical cache sync may be interfering.", "可能存在历史缓存同步干扰") if log_signals["old_run_refs"] else localized(lang, "No obvious historical run interference was observed.", "未观察到历史 run 明显干扰"),
        "history_recommendation": localized(lang, "Preserve unconfirmed SDK data and verify round isolation before retesting.", "保留上传未确认的 SDK 数据，并在复测前验证轮次隔离。"),
        "framework_judgement": (
            localized(lang, "baseline meets target, so the stress framework is not the primary bottleneck", "baseline 可打满，压测框架不是主要瓶颈")
            if baseline_status == localized(lang, "meets target", "可打满")
            else localized(lang, "baseline is near target with no request errors, so data can be used for this SDK bottleneck analysis", "baseline 接近目标且无请求错误，数据可用于本次 SDK 瓶颈分析")
            if baseline_ok
            else localized(lang, f"{baseline_reason}; review the stress framework or overall device load first", f"{baseline_reason}，应先复核压测框架或设备整体负载")
        ),
        "framework_evidence": "baseline actual/target + API p99",
        "cpu_judgement": localized(lang, f"SDK scenario CPU avg max {max_sdk_cpu_avg:.1f}%, API p99 max {max_sdk_p99_ms:.1f} ms", f"SDK 场景 CPU 平均最高 {max_sdk_cpu_avg:.1f}%，API p99 最高 {max_sdk_p99_ms:.1f} ms"),
        "cpu_evidence": "resource_summary.json + stress.jsonl",
        "memory_judgement": localized(lang, "Memory trend and heap peak are auxiliary risk signals; this script does not classify memory alone as the primary bottleneck.", "以内存趋势和 heap 峰值为辅助风险，当前脚本不单独判定为主瓶颈"),
        "memory_evidence": "resource_summary.json / resource_samples.jsonl",
        "network_judgement": localized(lang, f"UID network avg max {fmt_bytes_per_sec(max_sdk_uid_bps)}; network bandwidth is not the first bottleneck diagnosis.", f"UID 网络均值最高 {fmt_bytes_per_sec(max_sdk_uid_bps)}，未优先判定为网络带宽瓶颈"),
        "network_evidence": "resource_summary.json + sdk-inner.log",
        "cache_judgement": localized(lang, "cache/persistence anomaly signals observed", "存在缓存/落盘异常信号") if log_pressure else localized(lang, "no obvious cache/persistence anomaly signal observed", "未观察到明显缓存/落盘异常信号"),
        "cache_evidence": "sdk-inner.log",
        "bottleneck_paragraph": bottleneck_paragraph,
        "comfort_sample_range": comfort_sample_range,
        "comfort_sdk_range": comfort_sdk_range,
        "comfort_description": localized(lang, "Suitable for long-term operation while preserving CPU, GC, sync, and business-thread headroom.", "适合长期运行，保留 CPU、GC、同步和业务线程余量"),
        "burst_sample_range": burst_sample_range,
        "burst_sdk_range": burst_sdk_range,
        "burst_description": localized(lang, "Acceptable for short bursts; monitor API p99, CPU, and cache growth.", "可承受短时峰值，需要监控 API p99、CPU 和缓存增长"),
        "avoid_sample_range": avoid_sample,
        "avoid_sdk_range": avoid_sdk,
        "avoid_description": localized(lang, "Throughput shortfall, tail latency, or resource pressure has appeared; do not sustain this range.", "已出现吞吐不足、长尾调用或资源压力，不建议长期保持"),
        "ceiling_sample_value": ceiling_sample_value,
        "ceiling_sdk_value": ceiling_sdk_value,
        "ceiling_description": localized(lang, "Observed stress-test ceiling, not comfortable capacity.", "压测观测上限，不等同舒适容量"),
        "external_statement": external_statement,
        **integration_advice,
    }


def fill_scenario_values(values, completed, records_per_sample, scenario, prefix, is_sdk, lang):
    row = completed.get(scenario, {})
    target = scenario_target(row)
    actual = scenario_actual(row)
    ratio = scenario_ratio(row)
    values[f"{prefix}_target"] = f"{target:.0f}" if target else ""
    values[f"{prefix}_actual"] = f"{actual:.2f}" if actual else ""
    values[f"{prefix}_ratio"] = fmt_percent((ratio or 0) * 100) if ratio is not None else ""
    values[f"{prefix}_count"] = fmt_count(row.get("value"))
    values[f"{prefix}_p95"] = fmt_ns_as_ms(row.get("api_call_p95_ns"))
    values[f"{prefix}_p99"] = fmt_ns_as_ms(row.get("api_call_p99_ns"))
    values[f"{prefix}_sdk_rps"] = f"{actual * records_per_sample:.1f}" if is_sdk and actual else ""
    notes = {
        "baseline": localized(lang, "Stress producer baseline", "压测线程自身基线"),
        "sdk_light": localized(lang, "Light SDK stress scenario", "轻压力 SDK 场景"),
        "sdk_medium": localized(lang, "Medium SDK stress scenario", "中压力 SDK 场景"),
    }
    values[f"{prefix}_note"] = notes.get(scenario, localized(lang, "Extended scenario", "扩展场景"))


def fill_resource_values(values, resource_summary, scenario, prefix):
    scenarios = resource_summary.get("scenario_summaries", {}) if isinstance(resource_summary.get("scenario_summaries"), dict) else {}
    row = scenarios.get(scenario, {})
    values[f"{prefix}_cpu_avg"] = fmt_percent(row.get("cpu_process_pct_total_avg"))
    values[f"{prefix}_cpu_max"] = fmt_percent(row.get("cpu_process_pct_total_max"))
    values[f"{prefix}_pss_avg"] = fmt_kb_as_mb(row.get("memory_pss_kb_avg"))
    values[f"{prefix}_pss_max"] = fmt_kb_as_mb(row.get("memory_pss_kb_max"))
    values[f"{prefix}_heap_max"] = fmt_bytes_as_mb(row.get("memory_java_heap_used_bytes_max"))
    values[f"{prefix}_uid_bps"] = fmt_bytes_per_sec(row.get("network_uid_total_bytes_per_sec_avg"))
    values[f"{prefix}_threads"] = fmt_count(row.get("thread_count_max"))
    values[f"{prefix}_fds"] = fmt_count(row.get("fd_count_max"))


def build_placeholder_values(run_dir, lang):
    run = read_json(run_dir / "run.json")
    if (run.get("process_boundary") or {}).get("policy") == "forced_preserved_process_v1":
        raise ValueError("The legacy Word template cannot represent forced carryover; use the shared Word report without --legacy-layout or --template")
    if run.get("mode") == "compare":
        raise ValueError("The legacy Word template supports three-scenario runs only. Use report.html for paired/repeated compare runs.")
    summary = read_json(run_dir / "summary.json")
    if summary.get("delivery_status") == "pending":
        raise ValueError("SDK delivery is pending; the legacy Word template cannot represent partial traffic or an inconclusive verdict. Use report.html and raw artifacts.")
    stress = read_jsonl(run_dir / "stress.jsonl")
    resource_summary = read_json(run_dir / "resource_summary.json")
    log_text = (run_dir / "sdk-inner.log").read_text(encoding="utf-8", errors="replace") if (run_dir / "sdk-inner.log").exists() else ""
    completed = completed_stress_rows(stress)
    run_id = str(run.get("run_id") or summary.get("run_id") or run_dir.name)
    log_signals = count_log_signals(log_text, run_id)
    analysis = build_analysis(run, summary, completed, resource_summary, log_signals, run_dir, lang)

    device = run.get("device", {}) if isinstance(run.get("device"), dict) else {}
    config = run.get("config", {}) if isinstance(run.get("config"), dict) else {}
    report_date = report_datetime(run, summary, run_dir).strftime("%Y-%m-%d")

    values = {
        "running_header": localized(lang, "Android SDK Performance Stress Report", "Android SDK 性能压测报告"),
        "running_footer": "Performance Report",
        "document_kicker": "PERFORMANCE REPORT",
        "intro_note_title": localized(lang, "Report Generation Notes", "报告生成说明"),
        "intro_note_body": localized(
            lang,
            "This report is generated by generate_perf_word_report.py from structured stress-test data and fixed threshold rules. To extend fields, update template placeholders and script mapping rules first.",
            "本报告由 generate_perf_word_report.py 基于结构化压测数据和固定阈值规则生成。若要扩展字段，请优先扩展模板占位符和脚本映射规则。",
        ),
        "run_id": display_run_id(run_id, lang),
        "report_date": report_date,
        "device_manufacturer": str(device.get("manufacturer", "")),
        "device_model": str(device.get("model", "")),
        "android_release": str(device.get("release", "")),
        "api_level": str(device.get("api_level", "")),
        "device_total_memory": fmt_memory_mb(device.get("total_mem_mb")),
        "device_available_memory": fmt_memory_mb(device.get("avail_mem_mb")),
        "device_memory_class": fmt_memory_mb(device.get("memory_class_mb")),
        "device_cpu_cores": fmt_count(device.get("cpu_core_count")),
        "log_sampling_rate": str(config.get("log_sampling_rate", "1.0")),
        "trace_sampling_rate": str(config.get("trace_sampling_rate", "1.0")),
        "sdk_version": str(run.get("sdk_version", "")),
        "native_version": str(run.get("native_version", "")),
        "session_replay_version": str(run.get("session_replay_version", "")),
        "data_store_mode": "FileDataStore" if config.get("use_file_datastore") else "default",
        "duration_seconds": str(config.get("duration_seconds", "")),
        "thread_count": str(config.get("thread_count", "")),
        "run_dir": str(run_dir),
        "report_status": "generated",
        "impact_col_item": localized(lang, "Impact item", "影响项"),
        "impact_col_weight": localized(lang, "Current weight", "本次影响权重"),
        "impact_col_evidence": localized(lang, "Evidence", "证据"),
        "impact_col_direction": localized(lang, "Cost-reduction direction", "降低开销方向"),
        "impact_col_business": localized(lang, "Business impact", "业务影响"),
        **analysis,
    }

    fill_scenario_values(values, completed, analysis["records_per_sample"], "baseline", "baseline", False, lang)
    fill_scenario_values(values, completed, analysis["records_per_sample"], "sdk_light", "sdk_light", True, lang)
    fill_scenario_values(values, completed, analysis["records_per_sample"], "sdk_medium", "sdk_medium", True, lang)

    extra = [name for name in completed.keys() if name not in ("baseline", "sdk_light", "sdk_medium")]
    if extra:
        extra_name = sorted(extra)[0]
        values["extra_scenario"] = extra_name
        fill_scenario_values(values, completed, analysis["records_per_sample"], extra_name, "extra", extra_name != "baseline", lang)
    else:
        for key in ("extra_scenario", "extra_target", "extra_actual", "extra_ratio", "extra_sdk_rps", "extra_count", "extra_p95", "extra_p99", "extra_note"):
            values[key] = ""

    fill_resource_values(values, resource_summary, "baseline", "baseline")
    fill_resource_values(values, resource_summary, "sdk_light", "sdk_light")
    fill_resource_values(values, resource_summary, "sdk_medium", "sdk_medium")
    values["extra_resource_scenario"] = ""
    for key in ("cpu_avg", "cpu_max", "pss_avg", "pss_max", "heap_max", "uid_bps", "threads", "fds"):
        values[f"extra_{key}"] = ""

    # The template intentionally contains a few future-expansion placeholders.
    # Unknown placeholders are removed at render time so generated reports are clean.
    return values


def render_docx_template(template_path, out_path, values):
    if not template_path.exists():
        raise FileNotFoundError(f"Template not found: {template_path}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    def escape_ooxml_text(value):
        return escape(str(value), quote=False).replace("\n", "</w:t><w:br/><w:t>")

    def paragraph_xml(text, bold=False, color="000000", size=18, align=None, after=0, keep_next=False):
        align_xml = f'<w:jc w:val="{align}"/>' if align else ""
        if keep_next:
            align_xml += "<w:keepNext/>"
        bold_xml = "<w:b/>" if bold else ""
        return (
            f'<w:p><w:pPr><w:spacing w:before="0" w:after="{after}" w:line="264" w:lineRule="auto"/>'
            f"{align_xml}</w:pPr><w:r><w:rPr>"
            f'<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Microsoft YaHei"/>'
            f'{bold_xml}<w:color w:val="{color}"/><w:sz w:val="{size}"/></w:rPr>'
            f"<w:t>{escape(str(text), quote=False)}</w:t></w:r></w:p>"
        )

    def table_cell_xml(text, width, fill=None, bold=False, color="000000", size=18, align=None, keep_next=False):
        fill_xml = f'<w:shd w:fill="{fill}"/>' if fill else ""
        return (
            f"<w:tc><w:tcPr><w:tcW w:type=\"dxa\" w:w=\"{width}\"/>"
            '<w:tcMar><w:top w:w="90" w:type="dxa"/><w:bottom w:w="90" w:type="dxa"/>'
            '<w:start w:w="120" w:type="dxa"/><w:end w:w="120" w:type="dxa"/></w:tcMar>'
            f"{fill_xml}"
            '<w:tcBorders><w:top w:val="single" w:sz="6" w:space="0" w:color="D9DEE7"/>'
            '<w:left w:val="single" w:sz="6" w:space="0" w:color="D9DEE7"/>'
            '<w:bottom w:val="single" w:sz="6" w:space="0" w:color="D9DEE7"/>'
            '<w:right w:val="single" w:sz="6" w:space="0" w:color="D9DEE7"/></w:tcBorders>'
            '<w:vAlign w:val="center"/></w:tcPr>'
            f'{paragraph_xml(text, bold=bold, color=color, size=size, align=align, keep_next=keep_next)}</w:tc>'
        )

    def table_row_xml(cells, fill=None, header=False):
        widths = (1450, 1250, 2550, 2350, 1400)
        return "<w:tr>" + "".join(
            table_cell_xml(
                text,
                width,
                fill=fill,
                bold=header,
                color="0B2545" if header else "000000",
                size=18,
                align="center" if index in (0, 1) else None,
            )
            for index, (text, width) in enumerate(zip(cells, widths))
        ) + "</w:tr>"

    def impact_table_xml(items):
        if not items:
            return paragraph_xml(values.get("performance_parameter_advice", ""))
        rows = [table_row_xml((
            values.get("impact_col_item", "Impact item"),
            values.get("impact_col_weight", "Weight"),
            values.get("impact_col_evidence", "Evidence"),
            values.get("impact_col_direction", "Tuning direction"),
            values.get("impact_col_business", "Business impact"),
        ), fill="F2F4F7", header=True)]
        for item in items:
            rows.append(table_row_xml((
                item.get("name", ""),
                item.get("weight", ""),
                item.get("evidence", ""),
                item.get("direction", ""),
                item.get("business", ""),
            )))
        return (
            '<w:tbl><w:tblPr><w:tblW w:type="dxa" w:w="9000"/><w:jc w:val="left"/>'
            '<w:tblLayout w:type="fixed"/><w:tblLook w:firstColumn="1" w:firstRow="1" '
            'w:lastColumn="0" w:lastRow="0" w:noHBand="0" w:noVBand="1" w:val="04A0"/>'
            '<w:tblInd w:w="0" w:type="dxa"/></w:tblPr>'
            '<w:tblGrid><w:gridCol w:w="1450"/><w:gridCol w:w="1250"/><w:gridCol w:w="2550"/><w:gridCol w:w="2350"/><w:gridCol w:w="1400"/></w:tblGrid>'
            + "".join(rows)
            + "</w:tbl>"
        )

    def replace_parameter_advice_block(text):
        fragment = impact_table_xml(values.get("performance_impact_items", []))
        pattern = re.compile(
            r"<w:p\b[^>]*>(?:(?!</w:p>).)*\{\{performance_parameter_advice\}\}(?:(?!</w:p>).)*</w:p>",
            re.S,
        )
        return pattern.sub(fragment, text)

    def insert_sdk_traffic(text):
        view = values.get("sdk_traffic_view")
        if not view:
            return text
        fragment = paragraph_xml(view['title'], bold=True, size=24, after=120, keep_next=True) + paragraph_xml(view['note'], after=120)
        comparison = view['comparison']
        fragment += paragraph_xml(comparison['title'], bold=True, after=80, keep_next=True)
        fragment += '<w:tbl><w:tblPr><w:tblW w:type="dxa" w:w="9000"/><w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>' + '<w:gridCol w:w="1800"/>' * 5 + '</w:tblGrid>'
        for index, cells in enumerate([comparison['headers']] + comparison['rows']):
            fragment += '<w:tr><w:trPr><w:cantSplit/>' + ('<w:tblHeader/>' if index == 0 else '') + '</w:trPr>'
            fragment += ''.join(table_cell_xml(cell, 1800, bold=index == 0, fill="F2F4F7" if index == 0 else None) for cell in cells) + '</w:tr>'
        fragment += '</w:tbl>' + paragraph_xml(comparison['note'], after=120)
        for window in view['windows']:
            fragment += (paragraph_xml(window['label'], bold=True, after=80, keep_next=True)
                         + paragraph_xml(window['overview'], bold=True, after=80, keep_next=True)
                         + paragraph_xml(window['status'], after=80, keep_next=True))
            widths = (1200, 2300, 2300, 1400, 1800)
            rows = []
            for index, cells in enumerate([view['headers']] + window['rows']):
                rows.append('<w:tr><w:trPr><w:cantSplit/>' + ('<w:tblHeader/>' if index == 0 else '') + '</w:trPr>' + ''.join(table_cell_xml(cell, width, bold=index == 0, fill="F2F4F7" if index == 0 else None, keep_next=index < len(window['rows'])) for cell, width in zip(cells, widths)) + '</w:tr>')
            fragment += '<w:tbl><w:tblPr><w:tblW w:type="dxa" w:w="9000"/><w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>' + ''.join(f'<w:gridCol w:w="{width}"/>' for width in widths) + '</w:tblGrid>' + ''.join(rows) + '</w:tbl>'
            fragment += paragraph_xml(window['reasons'], after=120)
        pattern = re.compile(r"<w:p\b[^>]*>(?:(?!</w:p>).)*\{\{resource_interpretation\}\}(?:(?!</w:p>).)*</w:p>", re.S)
        if pattern.search(text):
            return pattern.sub(lambda match: match.group(0) + fragment, text, count=1)
        # Custom templates without the standard resource anchor retain the section.
        return re.sub(r'(<w:sectPr\b(?:(?!</w:sectPr>).)*</w:sectPr>\s*)?</w:body>',
                      lambda match: fragment + match.group(0), text, count=1, flags=re.S)

    replacements = {
        f"{{{{{key}}}}}": escape_ooxml_text(value)
        for key, value in values.items()
        if not isinstance(value, (list, tuple, dict))
    }
    placeholder_re = re.compile(r"\{\{[^{}]+\}\}")
    with zipfile.ZipFile(template_path, "r") as zin:
        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename.endswith(".xml"):
                    text = data.decode("utf-8")
                    if item.filename == "word/document.xml":
                        text = insert_sdk_traffic(replace_parameter_advice_block(text))
                    for placeholder, value in replacements.items():
                        text = text.replace(placeholder, value)
                    text = placeholder_re.sub("", text)
                    data = text.encode("utf-8")
                zout.writestr(item, data)


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Generate a shared DOCX report for a current Android run, or the historical fixed-template report.",
    )
    parser.add_argument("run_dir", nargs="?", help="Perf run directory or perf-results directory. Defaults to latest known run.")
    parser.add_argument("out_docx", nargs="?", help="Output DOCX path. Defaults to <run_dir>/performance-bottleneck-report.docx.")
    parser.add_argument("--lang", choices=SUPPORTED_LANGS, default="en", help="Report language. Default: en.")
    parser.add_argument("--template", help="Custom historical DOCX template; selects the legacy renderer.")
    parser.add_argument("--legacy-layout", action="store_true",
                        help="Use the historical fixed-template Android Word renderer.")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv or sys.argv[1:])
    try:
        lang = normalize_lang(args.lang)
        run_dir = resolve_run_dir(args.run_dir)
        out_docx = pathlib.Path(args.out_docx).expanduser() if args.out_docx else run_dir / "performance-bottleneck-report.docx"
        run = read_json(run_dir / "run.json")
        if not isinstance(run, dict):
            raise ValueError("run.json must contain an object")
        if run.get("platform") not in (None, "android"):
            raise ValueError("This command only accepts Android runs")
        if run.get("platform") == "android" and not (args.legacy_layout or args.template):
            from generate_word_report import main as shared_main
            return shared_main([str(run_dir), "--output", str(out_docx), "--lang", lang])
        template = pathlib.Path(args.template).expanduser() if args.template else default_template_for_lang(lang)
        values = build_placeholder_values(run_dir, lang)
        traffic = load_sdk_traffic(run_dir, read_jsonl(run_dir / "stress.jsonl"))
        values["sdk_traffic_view"] = sdk_traffic_presentation(traffic, lang)
        render_docx_template(template, out_docx, values)
        out_docx.with_suffix(".sdk-traffic.json").write_text(json.dumps(traffic, ensure_ascii=False, indent=2) + "\n")
    except Exception as exc:
        print(f"generate_perf_word_report.py: {exc}", file=sys.stderr)
        return 1
    print(out_docx)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
