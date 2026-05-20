#!/usr/bin/env python3
import argparse
import json
import pathlib
import re
import sys
from datetime import datetime


TIMESTAMP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}):(\d{3})")
LOG_BATCH_RE = re.compile(r"TrackLogManager Sending log batch,\s*size:\s*(\d+)")
SYNC_COUNT_RE = re.compile(r"Sync Data Count:(\d+)")
RUM_WRITE_RE = re.compile(r"FTTrackInner syncDataBackground:")
RUM_INSERT_RE = re.compile(r"FTTrackInner syncDataBackground:[^\n]*insert=true")
RUM_UPDATE_RE = re.compile(r"FTTrackInner syncDataBackground:[^\n]*\bupdate\b")
RUM_DROP_RE = re.compile(r"drop by Cache limit")


def resolve_log_path(path_arg):
    path = pathlib.Path(path_arg).expanduser()
    if path.is_file():
        return path
    if path.is_dir():
        candidate = path / "sdk-inner.log"
        if candidate.exists():
            return candidate
    raise ValueError(f"No sdk-inner.log found at {path}")


def parse_timestamp(line):
    match = TIMESTAMP_RE.match(line)
    if not match:
        return None
    base, millis = match.groups()
    return datetime.strptime(f"{base}.{millis}", "%Y-%m-%d %H:%M:%S.%f").timestamp()


def percentile(values, pct):
    if not values:
        return 0.0
    ordered = sorted(values)
    index = int(round((pct / 100.0) * (len(ordered) - 1)))
    return ordered[max(0, min(len(ordered) - 1, index))]


def add_event(buckets, started_at, timestamp, window_sec, count):
    if timestamp is None or started_at is None or count <= 0:
        return
    index = int((timestamp - started_at) // window_sec)
    buckets[index] = buckets.get(index, 0) + count


def analyze_log(path, window_sec):
    first_ts = None
    last_ts = None
    bucket_counts = {}
    totals = {
        "log_batch_count": 0,
        "log_record_count": 0,
        "rum_write_signals": 0,
        "rum_insert_signals": 0,
        "rum_update_signals": 0,
        "rum_drop_signals": 0,
        "sync_data_count_lines": 0,
        "sync_data_item_sum": 0,
    }

    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        ts = parse_timestamp(line)
        if ts is not None:
            if first_ts is None:
                first_ts = ts
            last_ts = ts

        log_batch = LOG_BATCH_RE.search(line)
        if log_batch:
            count = int(log_batch.group(1))
            totals["log_batch_count"] += 1
            totals["log_record_count"] += count
            add_event(bucket_counts, first_ts, ts, window_sec, count)

        if RUM_WRITE_RE.search(line):
            totals["rum_write_signals"] += 1
            add_event(bucket_counts, first_ts, ts, window_sec, 1)
        if RUM_INSERT_RE.search(line):
            totals["rum_insert_signals"] += 1
        if RUM_UPDATE_RE.search(line):
            totals["rum_update_signals"] += 1
        if RUM_DROP_RE.search(line):
            totals["rum_drop_signals"] += 1

        sync_count = SYNC_COUNT_RE.search(line)
        if sync_count:
            totals["sync_data_count_lines"] += 1
            totals["sync_data_item_sum"] += int(sync_count.group(1))

    duration_sec = 0.0
    if first_ts is not None and last_ts is not None:
        duration_sec = max(0.001, last_ts - first_ts)

    total_records = totals["log_record_count"] + totals["rum_write_signals"]
    rates = [count / window_sec for count in bucket_counts.values()]
    return {
        "source": str(path),
        "window_sec": window_sec,
        "duration_sec": duration_sec,
        "total_records": total_records,
        "average_records_per_sec": total_records / duration_sec if duration_sec > 0 else 0.0,
        "p50_records_per_sec": percentile(rates, 50),
        "p95_records_per_sec": percentile(rates, 95),
        "peak_records_per_sec": max(rates) if rates else 0.0,
        "totals": totals,
        "note": (
            "log_record_count is summed from TrackLogManager batch sizes; "
            "rum_write_signals counts syncDataBackground lines. "
            "Use this as real-scene rate evidence, not byte-level disk write volume."
        ),
    }


def fmt_float(value):
    return f"{float(value):.2f}"


def print_text(result):
    totals = result["totals"]
    print(f"Source: {result['source']}")
    print(f"Window: {result['window_sec']}s")
    print(f"Duration: {fmt_float(result['duration_sec'])}s")
    print()
    print("Real-scene SDK data rate")
    print(f"  total records: {result['total_records']}")
    print(f"  average records/s: {fmt_float(result['average_records_per_sec'])}")
    print(f"  p50 records/s: {fmt_float(result['p50_records_per_sec'])}")
    print(f"  p95 records/s: {fmt_float(result['p95_records_per_sec'])}")
    print(f"  peak records/s: {fmt_float(result['peak_records_per_sec'])}")
    print()
    print("Breakdown")
    print(f"  log records from batches: {totals['log_record_count']}")
    print(f"  log batches: {totals['log_batch_count']}")
    print(f"  rum write signals: {totals['rum_write_signals']}")
    print(f"  rum inserts: {totals['rum_insert_signals']}")
    print(f"  rum updates: {totals['rum_update_signals']}")
    print(f"  cache drops: {totals['rum_drop_signals']}")
    print(f"  sync data count lines: {totals['sync_data_count_lines']}")
    print(f"  sync data item sum: {totals['sync_data_item_sum']}")
    print()
    print(result["note"])


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Calculate real-scene SDK data rate from sdk-inner.log."
    )
    parser.add_argument("path", help="sdk-inner.log file or a run directory containing sdk-inner.log")
    parser.add_argument(
        "--window-sec",
        type=float,
        default=10.0,
        help="Aggregation window in seconds. Default: 10",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.window_sec <= 0:
        print("--window-sec must be > 0", file=sys.stderr)
        return 1
    try:
        path = resolve_log_path(args.path)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1

    result = analyze_log(path, args.window_sec)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print_text(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
