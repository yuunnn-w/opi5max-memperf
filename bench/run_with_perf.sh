#!/usr/bin/env bash
# Run a memory-bandwidth-sensitive command temporarily with CPU cpufreq governor set to performance
# (or a chosen governor), then restore the original governors on exit, error or signal.
#
# Usage on Orange Pi 5 Max (root or sudo):
#   sudo bash bench/run_with_perf.sh -- ./my_bandwidth_app arg1 arg2
#   sudo bash bench/run_with_perf.sh --cpus 4-7 -- taskset -c 4-7 ./my_app   # also pins to A76 cores
#   sudo bash bench/run_with_perf.sh --governor performance --cpus 4-7 -- ./my_app
#
# Why: on RK3588 cpufreq-dt, default `ondemand` drops clocks in idle gaps and degrades short/bursty memory
# bandwidth by ~45-60% (measured with fixed-work bursts). `schedutil` does not fix this. Sustained loops
# ramp up under ondemand and show no difference. This wrapper never modifies files permanently.
set -euo pipefail

GOV="performance"
CPUS=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    -g|--governor) GOV="$2"; shift 2 ;;
    -c|--cpus) CPUS="$2"; shift 2 ;;
    --) shift; break ;;
    -h|--help)
      sed -n '2,14p' "$0"
      exit 0 ;;
    *) break ;;
  esac
done
if [[ $# -lt 1 ]]; then
  echo "Usage: $0 [--governor performance] [--cpus 4-7] -- <command> [args...]" >&2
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

echo "[run_with_perf] set CPU governor=$GOV temporarily (cpus=${CPUS:-unchanged})" >&2
if [[ -n "$CPUS" ]]; then
  command -v taskset >/dev/null 2>&1 || { echo "taskset not found (install util-linux)" >&2; exit 1; }
  taskset -c "$CPUS" "$@"
else
  "$@"
fi
