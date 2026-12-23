#!/usr/bin/env bash
# Run on the Orange Pi 5 Max board itself (as root or with sudo). Does NOT touch /dev/mem.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
BUILD_DIR="${BUILD_DIR:-/tmp/memperf_bench}"
mkdir -p "$BUILD_DIR"

echo "=== Board / kernel info ==="
uname -a
cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null || true

for dc in /sys/class/devfreq/*; do
  [ -d "$dc" ] || continue
  echo "devfreq $(basename "$dc"): gov=$(cat "$dc/governor" 2>/dev/null) cur_freq=$(cat "$dc/cur_freq" 2>/dev/null)"
  [ -f "$dc/available_frequencies" ] && echo "  available_frequencies: $(cat "$dc/available_frequencies")"
done

if [ -r /sys/kernel/debug/clk/clk_summary ]; then
  echo "=== Relevant clocks ==="
  grep -E "sclk_dsu|aclkm_dsu|aclk_center_root|scmi_clk_ddr|scmi_clk_npu" /sys/kernel/debug/clk/clk_summary || true
fi

echo "=== Building stress / benchmark binaries ==="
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

SAVED_GOV=""
if [ -w /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor ]; then
  SAVED_GOV=$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor)
fi
restore_gov() {
  if [ -n "$SAVED_GOV" ]; then
    for g in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do echo "$SAVED_GOV" > "$g" 2>/dev/null || true; done
  fi
}
trap restore_gov EXIT

for g in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do echo performance > "$g" 2>/dev/null || true; done
sleep 2

echo "=== 1) bw_stress: multi-core NT/memcpy bandwidth + 60s write-read verify stress ==="
"$BUILD_DIR/bw_stress" 2>&1 | tee "$BUILD_DIR/bw_stress_result.txt"

if [ -x "$BUILD_DIR/tinymembench" ]; then
  echo "=== 2) tinymembench: bandwidth section (stops cleanly after bandwidth table completes) ==="
  : > "$BUILD_DIR/tinymembench_bw.txt"
  stdbuf -oL -eL "$BUILD_DIR/tinymembench" > "$BUILD_DIR/tinymembench_full.txt" 2>&1 &
  TP=$!
  for _ in $(seq 1 150); do
    if grep -q "ARM STNP fill" "$BUILD_DIR/tinymembench_full.txt" 2>/dev/null; then
      break
    fi
    sleep 1
  done
  kill "$TP" 2>/dev/null || true
  sleep 1
  pkill -x tinymembench 2>/dev/null || true
  sed -n '/Memory bandwidth tests/,/Memory latency test/p' "$BUILD_DIR/tinymembench_full.txt" | tee "$BUILD_DIR/tinymembench_bw.txt"
else
  echo "tinymembench not available (install with 'sudo apt install tinymembench' or set TINYMEMPREBUILT=/path/to/tinymembench)."
fi

echo "Bench results saved in $BUILD_DIR"
