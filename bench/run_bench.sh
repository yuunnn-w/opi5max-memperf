#!/usr/bin/env bash
# Run memory bandwidth benchmarks and a 60s data-integrity stress test on Orange Pi 5 Max (as root).
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
BUILD_DIR="${BUILD_DIR:-/tmp/memperf_bench}"
mkdir -p "$BUILD_DIR"

echo "=== Board / kernel info ==="
uname -a
cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null || true

if [ -d /sys/class/devfreq/dmc ]; then
  dc=/sys/class/devfreq/dmc
  echo "DMC devfreq: gov=$(cat "$dc/governor" 2>/dev/null) cur_freq=$(cat "$dc/cur_freq" 2>/dev/null)"
  [ -f "$dc/available_frequencies" ] && echo "  available_frequencies: $(cat "$dc/available_frequencies")"
fi

if [ -r /sys/kernel/debug/clk/clk_summary ]; then
  echo "=== DDR clock ==="
  grep -E "scmi_clk_ddr" /sys/kernel/debug/clk/clk_summary || true
fi

echo "=== Building stress binary ==="
gcc -O3 -pthread -o "$BUILD_DIR/bw_stress" "$HERE/bw_stress.c"

# tinymembench: prefer explicit prebuilt binary, then system package, then fetch pinned upstream source
# from https://github.com/ssvb/tinymembench (commit a2cf6d7e382e3aea1eb39173174d9fa28cad15f3).
TMB_COMMIT="${TINYMEMPENCH_COMMIT:-a2cf6d7e382e3aea1eb39173174d9fa28cad15f3}"
if [ -n "${TINYMEMPREBUILT:-}" ] && [ -x "${TINYMEMPREBUILT:-}" ]; then
  cp -f "$TINYMEMPREBUILT" "$BUILD_DIR/tinymembench"
elif [ ! -x "$BUILD_DIR/tinymembench" ] && command -v tinymembench >/dev/null 2>&1; then
  cp -f "$(command -v tinymembench)" "$BUILD_DIR/tinymembench"
elif [ ! -x "$BUILD_DIR/tinymembench" ]; then
  TMB_TGZ="$BUILD_DIR/tinymembench-${TMB_COMMIT}.tar.gz"
  if [ ! -f "$TMB_TGZ" ]; then
    curl -fL --retry 4 --connect-timeout 20 -o "$TMB_TGZ" \
      "https://codeload.github.com/ssvb/tinymembench/tar.gz/${TMB_COMMIT}" || true
  fi
  if [ -f "$TMB_TGZ" ]; then
    rm -rf "$BUILD_DIR/tmb_src"
    mkdir -p "$BUILD_DIR/tmb_src"
    tar -xzf "$TMB_TGZ" -C "$BUILD_DIR/tmb_src" --strip-components=1
    make -C "$BUILD_DIR/tmb_src" -j4 >/dev/null 2>&1 || true
    if [ -f "$BUILD_DIR/tmb_src/tinymembench" ]; then
      cp -f "$BUILD_DIR/tmb_src/tinymembench" "$BUILD_DIR/tinymembench"
    fi
  fi
fi
if ! [ -x "$BUILD_DIR/tinymembench" ] && command -v tinymembench >/dev/null 2>&1; then
  cp -f "$(command -v tinymembench)" "$BUILD_DIR/tinymembench"
fi

declare -a SAVED_PATHS=()
declare -a SAVED_VALS=()
for g in /sys/devices/system/cpu/cpufreq/policy*/scaling_governor /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
  [ -f "$g" ] || continue
  SAVED_PATHS+=("$g")
  SAVED_VALS+=("$(cat "$g")")
done
restore_gov() {
  local i
  for ((i = 0; i < ${#SAVED_PATHS[@]}; i++)); do
    echo "${SAVED_VALS[$i]}" > "${SAVED_PATHS[$i]}" 2>/dev/null || true
  done
}
trap restore_gov EXIT HUP INT TERM

for g in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
  [ -w "$g" ] && echo performance > "$g" 2>/dev/null || true
done
sleep 2

echo "=== 1) bw_stress: bandwidth + 60s write-read verify stress ==="
"$BUILD_DIR/bw_stress" 2>&1 | tee "$BUILD_DIR/bw_stress_result.txt"

if [ -x "$BUILD_DIR/tinymembench" ]; then
  echo "=== 2) tinymembench: bandwidth section ==="
  : > "$BUILD_DIR/tinymembench_bw.txt"
  stdbuf -oL -eL "$BUILD_DIR/tinymembench" > "$BUILD_DIR/tinymembench_full.txt" 2>&1 &
  TP=$!
  for _ in $(seq 1 150); do
    if grep -q "ARM STNP fill" "$BUILD_DIR/tinymembench_full.txt" 2>/dev/null; then
      break
    fi
    if ! kill -0 "$TP" 2>/dev/null; then
      break
    fi
    sleep 1
  done
  kill "$TP" 2>/dev/null || true
  wait "$TP" 2>/dev/null || true
  sed -n '/Memory bandwidth tests/,/Memory latency test/p' "$BUILD_DIR/tinymembench_full.txt" | tee "$BUILD_DIR/tinymembench_bw.txt"
else
  echo "tinymembench not available (install with 'sudo apt install tinymembench' or set TINYMEMPREBUILT=/path/to/tinymembench)."
fi

echo "Bench results saved in $BUILD_DIR"
