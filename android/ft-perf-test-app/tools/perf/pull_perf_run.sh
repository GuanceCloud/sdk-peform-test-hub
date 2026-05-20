#!/usr/bin/env bash
if [ -z "${BASH_VERSION:-}" ]; then
  exec bash "$0" "$@"
fi

set -euo pipefail

PACKAGE_NAME="${PACKAGE_NAME:-com.ft.perftest}"
DEVICE_SERIAL=""
REMOTE_ROOT="/sdcard/Android/data/${PACKAGE_NAME}/files/ft-perf"

usage() {
  cat <<EOF
Usage: $0 [-s <device_serial>] [run_id] [out_dir]

Options:
  -s, --serial <device_serial>  Target adb device serial.
  -h, --help                   Show this help.
EOF
}

POSITIONAL=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    -s|--serial)
      if [[ $# -lt 2 || -z "${2:-}" ]]; then
        echo "Missing device serial for $1" >&2
        usage >&2
        exit 1
      fi
      DEVICE_SERIAL="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    --)
      shift
      POSITIONAL+=("$@")
      break
      ;;
    -*)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
    *)
      POSITIONAL+=("$1")
      shift
      ;;
  esac
done

if [[ "${#POSITIONAL[@]}" -gt 2 ]]; then
  echo "Too many arguments" >&2
  usage >&2
  exit 1
fi

RUN_ID="${POSITIONAL[0]:-}"
OUT_DIR="${POSITIONAL[1]:-./perf-results}"
ADB=(adb)
if [[ -n "${DEVICE_SERIAL}" ]]; then
  ADB+=("-s" "${DEVICE_SERIAL}")
fi

list_remote_runs() {
  "${ADB[@]}" shell "ls ${REMOTE_ROOT} 2>/dev/null" \
    | tr -d '\r' \
    | sed '/^[[:space:]]*$/d' \
    | sed '/\.zip$/d'
}

if [[ -z "${RUN_ID}" ]]; then
  RUN_ID="$(list_remote_runs | sort -r | head -n 1)"
fi

if [[ -z "${RUN_ID}" ]]; then
  echo "No perf run found under ${REMOTE_ROOT}" >&2
  exit 1
fi

mkdir -p "${OUT_DIR}"
"${ADB[@]}" pull "${REMOTE_ROOT}/${RUN_ID}" "${OUT_DIR}/"
echo "${OUT_DIR}/${RUN_ID}"
