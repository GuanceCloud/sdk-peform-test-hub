#!/usr/bin/env bash
set -euo pipefail

PACKAGE_NAME="${PACKAGE_NAME:-com.ft.perftest}"
RUN_ID="${1:-manual}"
DURATION_SECONDS="${DURATION_SECONDS:-60}"
OUT_DIR="${2:-./perf-metrics/${RUN_ID}}"

mkdir -p "${OUT_DIR}"

PID="$(adb shell pidof "${PACKAGE_NAME}" | tr -d '\r' || true)"
if [[ -z "${PID}" ]]; then
  echo "Package ${PACKAGE_NAME} is not running" >&2
  exit 1
fi

adb logcat -c
adb logcat -v time > "${OUT_DIR}/logcat.txt" &
LOGCAT_PID=$!

adb shell "top -b -d 1 -p ${PID}" > "${OUT_DIR}/top.txt" &
TOP_PID=$!

end=$((SECONDS + DURATION_SECONDS))
while [[ "${SECONDS}" -lt "${end}" ]]; do
  ts="$(date +%s)"
  adb shell dumpsys meminfo "${PACKAGE_NAME}" > "${OUT_DIR}/meminfo-${ts}.txt" || true
  adb shell dumpsys gfxinfo "${PACKAGE_NAME}" framestats > "${OUT_DIR}/gfxinfo-${ts}.txt" || true
  sleep 5
done

kill "${LOGCAT_PID}" "${TOP_PID}" >/dev/null 2>&1 || true
echo "${OUT_DIR}"
