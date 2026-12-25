# opi5max-memperf

English | [简体中文](README.md)

Memory subsystem patch overlay for **Orange Pi 5 Max (RK3588) `linux7.3.8` images**. It builds on Orange Pi's official build framework [`orangepi-xunlong/orangepi-build`](https://github.com/orangepi-xunlong/orangepi-build) (`next` branch), applying kernel patches, configuration, and BL31 firmware through upstream's native **`userpatches/` mechanism**, and writes Rockchip's official highest LPDDR5 parameter profile (`lp5_freq=2750`, actual PLL lock **2736 MHz**) after the image is built using Rockchip's official tool.

All settings stay within official frequency and voltage specifications (no overclocking). This repository does not store third-party source archives, cross toolchains, or firmware binaries; everything is fetched from upstream at build time and SHA256-verified against `manifest.json`.

---

## 1. What it fixes and how

The stock `1.0.6` (`BRANCH=next`) image leaves LPDDR5 below its official top profile for three reasons:

1. **BL31 lacks Rockchip's DDR SMC service.** Upstream `rockchip64_common.inc` sets `BL31_PATH` to mainline TF-A `v2.13.0` when `BRANCH == next`. That build does not implement Rockchip's `SIP_DRAM_CONFIG` (`0x82000008`) / `SIP_SHARE_MEM` (`0x82000009`) DDR SMC handlers or the DDR CM0 frequency-switch firmware.
2. **Kernel lacks the RK3588 DMC devfreq driver and device tree data.** `orange-pi-7.3` has no `rockchip_dmc.c`, no `dmc` node or OPP table in the board DTS, and the corresponding Kconfig options are disabled, so DDR frequency and voltage cannot be managed or scaled together by Linux.
3. **Conservative DDR initialization parameters.** Upstream's DDR blob (`v1.24`) ships with `lp5_freq=2400` (4800 MT/s) and `f1/f2/f3` of `534 / 1320 / 1968` MHz. Rockchip's official `ddrbin_tool.py` supports up to `lp5_freq=2750` for RK3588 LPDDR5 (5500 MT/s nominal tier, 2736 MHz actual PLL lock).

What the overlay changes:

| Component | Mechanism | Modifies upstream tracked files? |
|---|---|---|
| **BL31** | Fetches `rk3588_bl31_v1.56.elf` from `rockchip-linux/rkbin` (pinned commit + SHA256 check) `userpatches/lib.config` exports `BL31_PATH` and `BL31` and replaces the `BL31=` argument in `UBOOT_TARGET_MAP`. After `./build.sh` produces `.img`, `scripts/patch_bl31_image.py` (pure Python, stdlib + `fit_rk.py`) deterministically rewrites the FIT at sector 16384 with all `PT_LOAD` segments of the official BL31 ELF while keeping the original `uboot` and `fdt` image bytes and load addresses unchanged, recomputing SHA256 hashes and configuration fields — independent of U-Boot's legacy `python2` helper scripts. | No |
| **Kernel patches** | `patches/kernel/0001`: enables `&dfi`, adds `dmc` node and 4 OPPs (528 / 1068 / 1560 / 2750 MHz with official voltage triplets) in board DTS. `0002`: adds `drivers/devfreq/rockchip_dmc.c` (BL31 DDR SMC handshake, CM0 frequency switching, voltage coupling, `-EPROBE_DEFER` handling when `devfreq-event` is not ready) plus Kconfig/Makefile entries. Installed into `userpatches/kernel/<KERNELPATCHDIR>/` by `apply_overlay.py` and applied by upstream `advanced_patch`. | No |
| **Kernel config** | Merges only the 3 keys in `config/kernel.fragment` (`CONFIG_ARM_ROCKCHIP_DMC_DEVFREQ=y`, `CONFIG_DEVFREQ_GOV_PERFORMANCE=y`, `CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND=y`) into upstream `linux-rockchip-rk3588-next.config` and writes `userpatches/<LINUXCONFIG>.config`. | No |
| **DDR parameters** | After `./build.sh` produces `.img`, `scripts/patch_ddr_image.py` invokes Rockchip's official `ddrbin_tool.py` to set `lp5_freq=2750`, `lp5_f1_freq_mhz=528`, `lp5_f2_freq_mhz=1068`, `lp5_f3_freq_mhz=1560` inside `idbloader` (all other parameters unchanged), then recomputes RKNS entry SHA256 and header hashes and writes sector 64 (`0x8000`) back. | Post-processing only; blob code is untouched |

The default DMC governor is `performance` (locks 2736 MHz with `center` = 875 mV / `mem` = 750 mV). Switching to `simple_ondemand` (`upthreshold=40`, `downdifferential=20`) is verified on hardware to perform real DVFS: idle down to 528 MHz after ~6 s, back to 2736 MHz within ~1 s under memory load.

### 1.1 NPU driver option (`--npu-driver official|mainline`, default `official`)

- **`official` (default)**: integrates Rockchip's vendor NPU kernel driver (`drivers/rknpu` v0.9.8 from `rockchip-linux/kernel` `develop-6.12`, ported to `orange-pi-7.3` in `patches/npu-official/0003`), disables open-source Rocket (`CONFIG_DRM_ACCEL_ROCKET` unset), sets `CONFIG_ROCKCHIP_RKNPU=m`, switches the board NPU DT nodes to the vendor binding, and auto-loads `rknpu` at boot. Through upstream `userpatches/customize-image.sh` and `userpatches/overlay/` it also installs the official RKNN runtime `librknnrt.so` (RKNN SDK V2.5.0, fetched at build time from `airockchip/rknn-toolkit2` at a pinned commit with SHA256 verification — **never committed to git**) together with its license text. Default devfreq governor is `performance`.
- **`mainline`**: uses the upstream/mainline open-source Rocket driver (`CONFIG_DRM_ACCEL_ROCKET=m`), applies only DMC patches `0001`/`0002` and `config/kernel.fragment`, keeps upstream `rknn_core_*` DT nodes and `rocket.ko`, and does not install `rknpu` or `librknnrt.so`.

Selection: pass `--npu-driver mainline` to `build_upstream.sh`, `build.py`, or `apply_overlay.py` (switching modes in the same checkout removes files from the previous mode automatically), or choose `npu_driver` in the `build-image` `workflow_dispatch` input. Automatic `push`/`repository_dispatch` runs default to `official`. Both modes keep all memory fixes and share the upstream rootfs `.tar.lz4` cache.

---

## 2. Repository layout

```text
opi5max-memperf/
├── .github/workflows/
│   ├── check-patches.yml         # Fast check: ABI check, patch application, driver & DTB cross-compile
│   └── build-image.yml           # Full image build, xz compression, release, keep latest 2 releases
├── patches/
│   ├── kernel/                   # 0001 DTS/OPP patch, 0002 DMC driver patch, series
│   └── orangepi-build/           # Notes on userpatches integration
├── overlay/                      # Templates for userpatches/lib.config and config-default.conf
├── config/
│   ├── kernel.fragment           # 3 kernel config overrides
│   └── ddr-2750.params           # 4 official DDR 2750 LPDDR5 parameters
├── bench/                        # On-board bandwidth and data-integrity stress tools
│   ├── bw_stress.c               # Non-temporal / libc memcpy bandwidth + 60s write-read verify
│   ├── run_bench.sh              # One-command board benchmark (builds tools, restores CPU governor)
│   └── run_with_perf.sh          # Runs a command with temporary CPU governor and restores on exit
├── scripts/                      # Upstream fetch, overlay install, DDR post-processing, verification, CI helpers
├── docs/
│   ├── ARCHITECTURE.md           # Image layout, BL31 differences, DMC driver protocol and integration design
│   ├── BENCHMARK.md              # Metric definitions, test procedure, measured results
│   └── REUSE_NEW_IMAGES.md       # How to rebuild and adapt to newer upstream releases
├── LICENSES/                     # License texts and scope notes
├── manifest.json                 # Upstream repos, pinned commits, URLs, SHA256 hashes
├── THIRD_PARTY_NOTICES.md        # Third-party / official resource provenance and licenses
└── LICENSE                       # MITNC-1.0 (kernel patches are GPL-2.0; see LICENSES/LICENSE-NOTES.md)
```

---

## 3. Building locally

### 3.1 Native Linux (or inside a WSL2 shell)

Requires root (loop mounts, chroot, debootstrap). Work directory must be on a Linux-native filesystem, contain no whitespace, and have 60 GB+ free disk space.

```bash
sudo bash scripts/build_upstream.sh \
  --release resolute \
  --image-variant desktop \
  --ddr 2750 \
  --work-dir /var/tmp/opi5max-memperf-work \
  --dist-dir "$PWD/dist"
```

Common options: `--release resolute|trixie`, `--image-variant desktop|server|minimal`, `--ddr 2750|stock`, `--npu-driver official|mainline` (default `official`), `--pin-upstream yes|no`, `--proxy <url>`, `--clean yes`, `--kernel-config <LINUXCONFIG>`, `--kernel-patch-dir <KERNELPATCHDIR>`. Full list: `sudo bash scripts/build_upstream.sh --help`.

The output directory (`--dist-dir`) contains:
- `*_memperf.img` and `.img.sha256`: final flashable image and checksum;
- `provenance.json`: build provenance (upstream commit, BL31/tool SHA256, patch hashes, before/after DDR parameters, verification results);
- `verify_report.json`, `ddr_patch_report.json`, `protocol_check.json`, `orangepi-build.log`.

### 3.2 From Windows with WSL2

Prerequisites: WSL2 with an Ubuntu distribution (default name `Ubuntu`, configurable via `--wsl-distro`) running as root, 60 GB+ free disk.

```powershell
# Default: latest upstream next + orange-pi-7.3, DDR 2750, resolute desktop image
python scripts/build.py

# Custom proxy and image variant
python scripts/build.py --proxy http://127.0.0.1:7890 --image-variant desktop

# Pin to manifest.json commits and clean work directory
python scripts/build.py --pin-upstream yes --clean yes
```

`build.py` copies the required project files into a pure-ASCII staging directory (default `D:\opi5memperf_stage`) and builds inside WSL native ext4 (`/root/opi5memperf-src`, `/root/opi5memperf-work`) so chroot/mknod do not run on `/mnt/...` (DrvFS). The final image is written to a Windows output directory (default `<stage-dir>\dist`). Non-ASCII repository paths on Windows are handled automatically.

### 3.3 Applying manually to an existing `orangepi-build` checkout

```bash
python3 scripts/fetch_upstreams.py
python3 scripts/apply_overlay.py --orangepi-build-dir /path/to/orangepi-build --image-variant desktop
cd /path/to/orangepi-build
sudo ./build.sh
python3 /path/to/opi5max-memperf/scripts/patch_ddr_image.py /path/to/output/images/<built>.img
python3 /path/to/opi5max-memperf/scripts/verify_built_image.py /path/to/output/images/<built>.img
```

---

## 4. CI and Release policy

### 4.1 Triggers and concurrency

Neither workflow uses `schedule` or `pull_request` triggers. Automatic triggers are only:
- `push` to the `main` branch of this repository;
- `repository_dispatch` with `event_type: orangepi-build-updated` (upstream `orangepi-build` change notification).

Manual `workflow_dispatch` is also available. `build-image` uses `concurrency: group: build-image, cancel-in-progress: true`, so at most one image build runs at a time and newer triggers cancel superseded in-progress builds.

### 4.2 `check-patches` (fast compatibility check)

Runs on `ubuntu-24.04` (~3–5 minutes):
1. Fetches Rockchip `rkbin`, Rockchip `develop-6.1` reference sources, and the Orange Pi `orange-pi-7.3` kernel tarball, verifying SHA256 against `manifest.json`.
2. Runs `check_protocol_against_rockchip.py` to compare 11 SMC macros and the 80-byte `share_params` struct layout.
3. Applies the overlay to `orangepi-build` via `apply_overlay.py` and asserts `git diff --name-only` is empty (zero tracked file modifications).
4. Applies kernel patches with upstream's `lsdiff` + `patch --batch -p1 -N` flow, runs `make olddefconfig`, and asserts the 3 config keys remain `=y`.
5. Cross-compiles `drivers/devfreq/rockchip_dmc.o` and `rockchip/rk3588-orangepi-5-max.dtb` and checks with `dtc` for `rockchip,rk3588-dmc`.

Manual inputs: `pin_upstream` (pin to `manifest.json` commits) and `ob_ref` (`orangepi-build` branch or commit).

### 4.3 `build-image` (full image build and release)

Defaults: `image_variant=desktop` (Ubuntu GNOME desktop), `release=resolute`, `ddr=2750`. `push` and `repository_dispatch` runs publish a Release on success; manual `workflow_dispatch` honors `publish_release` and allows `ddr=stock` (keep upstream DDR parameters, apply only BL31 and kernel patches).

- **Compressed images only**: `scripts/prepare_release_assets.py` compresses the `.img` with `xz -T0 -2`. If the `.xz` exceeds 1.9 GB (GitHub Releases hard limit is 2 GiB per asset), it is split into `*.part-0001` chunks. Release assets contain the compressed image (or its parts), `SHA256SUMS.txt`, `raw_image_sha256.txt`, `provenance.json`, and `RELEASE_NOTES.md` (with reassembly/verification commands) — never an uncompressed `.img`.
- **Draft-first publishing**: creates a draft release (`memperf-<UTC-timestamp>-r<run_number>`), uploads all assets, then marks it published with `--latest`.
- **Keeps only the latest 2 releases**: after publishing, runs `scripts/prune_releases.py --keep 2 --keep-tag <current-tag>` to keep the newest 2 published `memperf-` releases and delete older releases and their binary assets. It does not pass `--cleanup-tag` (git tags and commits stay intact), never deletes draft or non-`memperf-` releases, and always protects `--keep-tag`.
- **Minimal Actions Artifacts**: uploads only `provenance.json`, JSON verification reports, and `.img.sha256` (7-day retention) — raw multi-GB images are not duplicated into Artifacts.
- **Default locale setting**: `config-default.conf` sets `DEST_LANG="en_US.UTF-8"` explicitly (for resolute GNOME, upstream also generates `zh_CN.UTF-8` alongside it). Upstream `configuration.sh` does not provide a fallback default for `DEST_LANG`; leaving it empty makes `locale-gen` receive an empty first argument and generate all system locales under QEMU.
- **Two-stage build and explicit caches**: CI runs Stage 1 (`build_upstream.sh --build-opt rootfs`, passing upstream `BUILD_OPT=rootfs` and `ROOT_FS_CREATE_ONLY=yes`) to build the rootfs and upstream's native `.tar.lz4` cache archive (including GNOME desktop packages and Snap seed), makes cache files readable, and then **immediately saves it with `actions/cache/save@v4`** (explicit step, not a post-job hook — later stage failures never discard this completed rootfs). Stage 2 (`--build-opt image`) compiles kernel and U-Boot (using `ccache` in `/var/tmp/opi5max-memperf-ccache`, capped at 3 GB), unpacks the restored `.tar.lz4` rootfs when hashes match (skipping the entire QEMU desktop install), installs local packages, assembles the image, writes DDR parameters, and verifies it. `ccache` is saved explicitly after Stage 2.
- **Hosted runner limits**: a pre-step removes unused preinstalled SDKs (Android SDK, dotnet, GHC, CodeQL, etc.) to free disk space. `timeout-minutes` is 360, which is also GitHub's hard maximum for hosted runners. Cross-building the arm64 GNOME desktop rootfs under QEMU on x86_64 runners takes roughly 4.5 hours on a completely cold cache and about 1.5–2.5 hours once the rootfs archive is cached.

### 4.4 Triggering on upstream `orangepi-build` changes without GitHub cron

GitHub Actions cannot natively subscribe to `push` events in an external repository (`orangepi-xunlong/orangepi-build`). Without `schedule`, an external check sends a `repository_dispatch` notification.

`scripts/check_upstream_dispatch.py`:
1. Queries `git ls-remote` for upstream `next` HEAD and compares it with the GitHub Actions repository variable `ORANGEPI_BUILD_LAST_SHA` (stored as a variable rather than committed back to git, avoiding trigger loops).
2. If unchanged, exits without triggering CI.
3. If changed, sends `repository_dispatch` (`event_type=orangepi-build-updated`) via `gh api` and updates the stored SHA on success. On first run (variable missing), it only records the baseline without triggering.

Usage (requires `gh` installed and authenticated with repository access):

```bash
# Read-only check: no variable writes, no dispatch
python3 scripts/check_upstream_dispatch.py --dry-run

# Check once; dispatch only if upstream changed
python3 scripts/check_upstream_dispatch.py
```

To track upstream continuously without GitHub cron, run the second command from a scheduler on your own machine or server (e.g. Linux cron every 30–60 minutes or Windows Task Scheduler). Each check performs one lightweight `git ls-remote` (uses no GitHub Actions runner time) and only wakes CI when upstream actually changes. `--proxy <url>` can specify a proxy. Alternatively, any webhook relay can call `POST /repos/<owner>/<repo>/dispatches` with `{"event_type": "orangepi-build-updated"}`.

---

## 5. Image verification and provenance

`scripts/verify_built_image.py` performs read-only checks on the final `.img`:
- Valid MBR and rootfs partition offset;
- RKNS `idbloader` at sector 64 (`0x8000`): all embedded SHA256 and header hashes valid, and LPDDR5 `lp5_freq` / `f1` / `f2` / `f3` match the expected profile (`config/ddr-2750.params`);
- U-Boot FIT at sector 16384 (`0x800000`): all embedded SHA256 hashes valid, and every `atf-*` node's load address and bytes match the `PT_LOAD` segments of official `rk3588_bl31_v1.56.elf` exactly (confirming Rockchip BL31, not mainline TF-A, was packed);
- On Linux as root, mounts rootfs read-only (`mount -o ro,noload,loop`, unmounted in `finally`) and checks `/boot/config-*` for the 3 required `=y` options, board DTB for `rockchip,rk3588-dmc`, and `/lib/modules` for built-in or modular `rockchip_dmc`.

`provenance.json` records the `orangepi-build` commit, kernel tracking mode and pinned commit, Rockchip `rkbin` commit, BL31 and `ddrbin_tool.py` SHA256 hashes, patch and config hashes, before/after DDR parameters, and verification results.

---

## 6. Flashing and post-boot verification

1. Use **RKDevTool** following the official Orange Pi 5 Max user manual to flash eMMC in Loader or MaskROM mode. Flash the full image to eMMC (DDR blob and BL31 live in the first 30 MB of the image; replacing only `/boot` is insufficient).
2. After booting, verify the DMC device and frequency state (root required for debugfs):

```bash
cat /sys/firmware/devicetree/base/model; echo
cat /sys/class/devfreq/dmc/governor                 # performance
cat /sys/class/devfreq/dmc/cur_freq                 # 2736000000
cat /sys/class/devfreq/dmc/available_frequencies    # 528000000 1068000000 1560000000 2736000000
grep scmi_clk_ddr /sys/kernel/debug/clk/clk_summary # 2736000000
dmesg | grep -iE "bl31|dmc|ddr" | head -n 30
```

Expected key `dmesg` lines:

```text
rk3588-dmc-freq dmc: Rockchip BL31 DDR SMC version 0x100
rk3588-dmc-freq dmc: DMC OPP 3: 2736000000 Hz (center 875000 uV, mem 750000 uV)
rk3588-dmc-freq dmc: RK3588 DMC devfreq ready: governor=performance cur_freq=2736000000 Hz
```

3. Inspect or change the DMC governor:

```bash
cat /sys/class/devfreq/dmc/trans_stat
echo simple_ondemand > /sys/class/devfreq/dmc/governor   # dynamic scaling (528 MHz idle -> 2736 MHz load)
echo performance > /sys/class/devfreq/dmc/governor       # lock max OPP
```

---

## 7. Measured results summary

Tested on Orange Pi 5 Max (16 GB LPDDR5, 64-bit bus), full image flashed to eMMC. `tinymembench` was the same native binary (GCC 15.2 `-O2`). Baseline: DDR 2750 parameters (2736 MHz actual PLL) without DMC driver or coupled voltage scaling (`center` at default 850 mV). Patched: Rockchip BL31 v1.56 + DMC `performance` (2736 MHz, `center` 875 mV / `mem` 750 mV).

| `tinymembench` metric | Baseline (DMC disabled) | Full patch | Change |
|---|---|---|---|
| `C copy backwards` | 9,526.3 MB/s | 12,422.2 MB/s | +30.4% |
| `standard memcpy` | 10,160.2 MB/s | 13,140.5 MB/s | +29.3% |
| `standard memset` | 23,328.9 MB/s | 29,948.9 MB/s | +28.4% |
| `C copy prefetched (64 bytes step)` | 10,171.7 MB/s | 13,670.5 MB/s | +34.4% |

Same-binary `bw_stress` comparison (baseline on BL31 v1.56 + DDR 2750 parameters without DMC driver; R+W combined traffic figures): 2×A76 `libc-memcpy` R+W traffic improved from 20.68 GB/s to **28.44 GB/s (+37.5%)**; completed 60s write-verify passes increased from 4,224 to **5,433 (+28.7%)**, both with **0 data errors**.

Compared with the stock image's `lp5_freq=2400` (4800 MT/s, 38.40 GB/s pin theoretical peak), the official 2750 profile (PLL 2736 MHz, 5472 MT/s) raises the pin theoretical peak to **43.78 GB/s (+14.0%)**.

`tinymembench` `copy` figures report copied bytes per second (roughly half of DRAM R+W traffic). Full methodology, unit conversions, multi-core and non-temporal results are in [`docs/BENCHMARK.md`](docs/BENCHMARK.md) (Chinese).

---

## 8. Upstream updates, references, and licenses

- Rebuilding for new upstream releases, pinning versions (`pin_upstream`), resolving patch conflicts: [`docs/REUSE_NEW_IMAGES.md`](docs/REUSE_NEW_IMAGES.md) (Chinese).
- Firmware layout and DMC driver protocol details: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) (Chinese).
- Third-party/official repositories, pinned commits, URLs, SHA256 hashes and licenses: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and `manifest.json`. Maintainers can run `python3 scripts/fetch_upstreams.py --latest --with-kernel-tarball` to resolve upstream HEADs and update `manifest.json`.

### Licenses

- Original project scripts, templates, CI configs, test tools, and docs: **MITNC-1.0 (MIT + NO CLAUDE, `LicenseRef-MITNC-1.0`)** — see `LICENSE` and `LICENSES/LICENSE.MITNC-1.0`.
- Kernel patches under `patches/kernel/` derive from GPL-2.0 Linux / Rockchip BSP code and remain **GPL-2.0** (`LICENSES/LICENSE.GPL-2.0`).
- Scope details: [`LICENSES/LICENSE-NOTES.md`](LICENSES/LICENSE-NOTES.md).
