#!/usr/bin/env bash
# Run a command temporarily with a chosen CPU cpufreq governor (default: performance) and restore on exit.
set -euo pipefail

GOV="performance"
CPUS=""

usage() {
  cat >&2 <<EOF
Usage: $0 [--governor GOV] [--cpus LIST] -- <command> [args...]

Options:
  -g, --governor GOV  CPU governor to apply temporarily (default: performance)
  -c, --cpus LIST     CPU list to pass to taskset, e.g. 4-7 for the A76 cores (default: no pinning)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -g|--governor) GOV="$2"; shift 2 ;;
    -c|--cpus) CPUS="$2"; shift 2 ;;
    --) shift; break ;;
    -h|--help) usage; exit 0 ;;
    *) break ;;
  esac
done
if [[ $# -lt 1 ]]; then
  usage
  exit 2
fi

declare -a SAVED_PATHS=()
declare -a SAVED_VALS=()
for p in /sys/devices/system/cpu/cpufreq/policy*/scaling_governor; do
  [[ -f "$p" ]] || continue
  SAVED_PATHS+=("$p")
  SAVED_VALS+=("$(cat "$p")")
done
if [[ "${#SAVED_PATHS[@]}" -eq 0 ]]; then
  for p in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
    [[ -f "$p" ]] || continue
    SAVED_PATHS+=("$p")
    SAVED_VALS+=("$(cat "$p")")
  done
fi

restore_gov() {
  local i
  for ((i = 0; i < ${#SAVED_PATHS[@]}; i++)); do
    echo "${SAVED_VALS[$i]}" > "${SAVED_PATHS[$i]}" 2>/dev/null || true
  done
}
trap restore_gov EXIT HUP INT TERM

for p in "${SAVED_PATHS[@]}"; do
  if [[ -w "$p" ]]; then
    echo "$GOV" > "$p"
  else
    echo "ERROR: cannot write $p (run as root / sudo)" >&2
    exit 1
  fi
done

echo "[run_with_perf] CPU governor=$GOV, cpus=${CPUS:-unchanged}" >&2
if [[ -n "$CPUS" ]]; then
  command -v taskset >/dev/null 2>&1 || { echo "taskset not found (install util-linux)" >&2; exit 1; }
  taskset -c "$CPUS" "$@"
else
  "$@"
fi
