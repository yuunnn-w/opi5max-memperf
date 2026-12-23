# opi5max-memperf

**Memory bandwidth release patch project for Orange Pi 5 Max (RK3588) — built as a native `userpatches` overlay on top of upstream `orangepi-build`, with GitHub Actions CI.**

This project builds the latest system image directly from Orange Pi's official upstream build framework [`orangepi-xunlong/orangepi-build`](https://github.com/orangepi-xunlong/orangepi-build) (`next` branch). It applies our kernel patches, config fragment, and BL31 replacement through upstream's native **`userpatches/` mechanism** (zero modifications to upstream git-tracked files), then writes Rockchip's official highest LPDDR5 parameter profile (`lp5_freq=2750`, actual PLL lock **2736 MHz**) into the finished `.img` using Rockchip's official `ddrbin_tool.py`.

> **No third-party source tarballs, toolchain archives, or binary firmware blobs are stored in git.** Kernel, U-Boot, and build framework sources are pulled from their upstream repositories by `orangepi-build` itself. The Rockchip BL31 ELF and `ddrbin_tool.py` are fetched from Rockchip's official `rockchip-linux/rkbin` repo and SHA256-verified against `manifest.json`. Rockchip's official BSP kernel source (`rockchip-linux/kernel`, branch `develop-6.1`) is fetched as reference files to cross-check SMC ABI compatibility in CI.

---

## 1. What it fixes (and why)

The stock Orange Pi 5 Max `linux7.3.8` (`next` lineage) image leaves memory bandwidth on the table for three reasons:

1. **Mainline TF-A BL31 lacks Rockchip's proprietary DDR SMC service.** Upstream `rockchip64_common.inc` points `BL31_PATH` to `rk3588_bl31_tfa_v2.13.0.elf` only when `BRANCH == next` (the `current` branch uses `rk3588_bl31_v1.56.elf`). Mainline TF-A v2.13.0 on RK3588 does not implement Rockchip's `SIP_DRAM_CONFIG` (`0x82000008`) / `SIP_SHARE_MEM` SMC handlers or CM0 DDR frequency-change handshake.
2. **Missing DMC devfreq driver and device tree nodes.** The `orange-pi-7.3` kernel config disables `CONFIG_ARM_ROCKCHIP_DMC_DEVFREQ`, and `rk3588-orangepi-5-max.dts` has no `dmc` node / OPP table. DDR stays at its boot-default state without coupled frequency/voltage scaling.
3. **Conservative DDR blob frequency parameters.** Upstream `next`'s DDR blob (`v1.24`) ships with `lp5_freq=2400` and non-optimal `f1/f2/f3` parameters, whereas the official highest LPDDR5 tier for this board is `lp5_freq=2750` (actual PLL 2736 MHz) with `f1=528`, `f2=1068`, `f3=1560` and official voltage pairs (`center` 875 mV / `log` 750 mV).

**What the overlay changes (all official values, no overclocking beyond spec):**

| Layer | Mechanism | Touches upstream tracked files? |
|---|---|---|
| **BL31** | Official `rk3588_bl31_v1.56.elf` fetched from `rockchip-linux/rkbin` (SHA256 `2864c2fc...`), injected via `userpatches/lib.config` by setting `BL31_PATH` and replacing the `BL31=` token in `UBOOT_TARGET_MAP`. U-Boot's own Makefile / `decode_bl31.py` packs its ELF segments into `u-boot.itb`. | No |
| **Kernel driver + DTB** | Two patches in `patches/kernel/` installed to `userpatches/kernel/rockchip-rk3588-next/`: `0001` adds `&dfi`, `dmc` node and 4 OPPs (528 / 1068 / 1560 / 2750 MHz, official `opp-microvolt` triplets); `0002` adds `drivers/devfreq/rockchip_dmc.c` (Rockchip BL31 DDR SMC handshake, CM0 frequency switching, `-EPROBE_DEFER` probe retry fix) and Kconfig/Makefile entries. Applied by upstream `advanced_patch` (`lsdiff` + `patch --batch -p1 -N`). | No |
| **Kernel config** | Upstream `linux-rockchip-rk3588-next.config` merged with only the 4 keys in `config/kernel.fragment` (`ARM_ROCKCHIP_DMC_DEVFREQ=y`, `DEVFREQ_GOV_PERFORMANCE=y`, `DEVFREQ_GOV_SIMPLE_ONDEMAND=y`, `INTERCONNECT=y`), written to `userpatches/<LINUXCONFIG>.config` (upstream's native config override path). | No |
| **DDR parameters** | Post-build on `.img`: `ddr_rkns.py` + official `ddrbin_tool.py` patch `lp5_freq` and `lp5_f1/f2/f3_freq_mhz` in `config/ddr-2750.params`, recompute RKNS per-entry SHA256 and header hash, and write back to sector 64 (`0x8000`). | No binary editing of blobs; official tool does the edit |
| **NPU clock** | **Intentionally not in this project.** The stock image already includes NPU devfreq (`/sys/class/devfreq/fdab0000.npu`, max official OPP **1.0 GHz / 850 mV**). Lock it at runtime after boot if desired (see section 6). | N/A |

Default DMC governor is `performance` (max frequency immediately). Switching to `simple_ondemand` is verified on hardware to perform real DVFS (idle down to **528 MHz**, load ramps back to **2736 MHz** within ~1s).

---

## 2. Using the CI (GitHub Actions)

### `check-patches.yml` — fast compatibility & compile smoke (<15 min)
- Triggers (no schedules and no PR triggers, per user request): `push` to `main`, `repository_dispatch` (`event_type: orangepi-build-updated`), and manual `workflow_dispatch` (inputs `pin_upstream` and `ob_ref`) as an on-demand fallback. Concurrency cancels superseded runs on the same branch.
- Fetches official Rockchip resources + Orange Pi kernel tarball, verifies SHA256, cross-checks SMC constants and `share_params` ABI against Rockchip's official `develop-6.1` source.
- Clones upstream `orangepi-build`, runs `apply_overlay.py` (asserts `git diff --name-only` is empty), applies kernel patches via upstream's exact `lsdiff`/`patch -p1 -N` pipeline, runs `make olddefconfig` (asserts the 4 config keys remain `=y`), and cross-compiles `drivers/devfreq/rockchip_dmc.o` and `rk3588-orangepi-5-max.dtb` (`dtc` check for `rockchip,rk3588-dmc`).

### `build-image.yml` — full patched OS image build (Ubuntu desktop by default)
- Defaults are set for desktop distribution: `image_variant` = **`desktop`** (Ubuntu desktop GNOME image; `server`/`minimal` still selectable manually), `ddr` = **`'2750'`**, `release` = `resolute` (or `trixie`), and `publish_release` = **`true`**. Triggers (no `schedule` cron): `push` to `main`, `repository_dispatch` (`orangepi-build-updated`), and manual `workflow_dispatch`. `concurrency` uses `cancel-in-progress: true` so at most ONE build runs at a time (a newer push/dispatch cancels a superseded in-progress build instead of queueing stale multi-hour builds). On success, `push` and `repository_dispatch` runs always publish a Release and prune to the latest 2 (manual `workflow_dispatch` honors the `publish_release` checkbox).
- **Compressed images only in Releases**: `prepare_release_assets.py` compresses the built `.img` with `xz -T0 -2`. If the `.xz` exceeds GitHub's hard 2 GiB per-asset limit, it is automatically split into 1.9 GB chunks (`*.part-0001`, etc.) so every file is directly downloadable. `release_assets/` never contains uncompressed `.img` files. Each release also gets `SHA256SUMS.txt`, `raw_image_sha256.txt`, `provenance.json`, and `RELEASE_NOTES.md` with exact reassembly/decompress/verify commands (`LC_ALL=C cat ...part-* > image.img.xz`, `xz -d`, `sha256sum -c`).
- **Publish flow & keeping only the latest 2 releases**: each successful run creates a unique tag `memperf-<UTC-timestamp>-r<run_number>` as a draft, uploads all compressed assets, then marks it published with `--draft=false --latest` (so nobody downloads a half-uploaded release). Immediately afterwards, `scripts/prune_releases.py` lists published releases and **keeps only the newest 2 `memperf-` releases** (deleting older release entries and their binary assets via `gh release delete --yes` without `--cleanup-tag`, so git tags/commits are untouched). It never deletes drafts or non-`memperf-` releases, and always protects `--keep-tag` (the just-published release).
- **Storage savings**: Actions Artifacts only upload small build reports (`provenance.json`, verification reports, `.sha256`, 7-day retention) — raw 9 GB images are not duplicated into Artifacts.
- **How upstream `orangepi-build` changes trigger CI without GitHub cron**: GitHub Actions cannot natively subscribe to `push` events of another repository. Our workflows listen for `repository_dispatch` events (`types: [orangepi-build-updated]`). The helper `scripts/check_upstream_dispatch.py` checks `git ls-remote` of `orangepi-xunlong/orangepi-build` `next`, compares against a GitHub Actions repository variable (`ORANGEPI_BUILD_LAST_SHA`), and sends a `repository_dispatch` via `gh api` **only when the upstream commit actually changed** (first run only records baseline; `--dry-run` is read-only; auto-detects system proxy). Run it manually or from a scheduler on your own machine — each check costs zero GitHub Actions minutes.
- Runs `sudo bash scripts/build_upstream.sh` on `ubuntu-24.04` with `EXIT_PATCHING_ERROR=yes`, `NO_APT_CACHER=yes`, non-interactive `userpatches/config-default.conf`, and pre-step runner disk cleanup. `timeout-minutes: 360` (GitHub 6h cap; desktop builds take ~1.5–3 h on hosted runners).

---

## 3. Local builds

### From Windows (automates WSL2, safe with non-ASCII repo paths)
```powershell
# Default: latest upstream next + orange-pi-7.3, DDR 2750, resolute desktop image
python scripts/build.py

# With local proxy and desktop variant
python scripts/build.py --proxy http://127.0.0.1:7890 --image-variant desktop

# Pin to manifest commits and clean work dir
python scripts/build.py --pin-upstream yes --clean yes
```
`build.py` stages a pure-ASCII copy of repo scripts/patches/config into an ASCII staging directory (default `D:\opi5memperf_stage`), invokes `wsl.exe -d Ubuntu -u root` via native Windows Python (no MSYS `/` path mangling, no Chinese strings passed to bash), builds inside **WSL native ext4** (`/root/opi5memperf-work`, never DrvFS), and writes the final image directly to a Windows output folder (default `D:\opi5memperf_stage\dist`).

### On native Linux / inside a WSL shell
```bash
sudo bash scripts/build_upstream.sh --release resolute --image-variant desktop --ddr 2750 \
  --work-dir /var/tmp/opi5max-memperf-work --dist-dir "$PWD/dist"
```

### Output verification (`scripts/verify_built_image.py`)
Read-only checks (loop-mounted `ro,noload`, always unmounted in `finally`):
- Valid MBR rootfs offset; RKNS container at `0x8000` with all entry/header SHA256 hashes valid and DDR `lp5_freq=2750`, `f1/f2/f3` matching `config/ddr-2750.params`.
- FIT at sector 16384 with all embedded SHA256 hashes valid, and **every BL31 `PT_LOAD` segment byte-identical and load-address-identical** to the official `rk3588_bl31_v1.56.elf` (proves Rockchip BL31 was packed, not mainline TF-A).
- As root on Linux: `/boot/config-*` contains all 4 required `=y` options, board DTB contains `rockchip,rk3588-dmc`, and `rockchip_dmc` is present in `/lib/modules`.

---

## 4. Runtime NPU overclocking-free max frequency (not part of this overlay)

Stock image already supports NPU devfreq (official max OPP 1000 MHz @ 850 mV):
```bash
echo performance | sudo tee /sys/class/devfreq/fdab0000.npu/governor
cat /sys/class/devfreq/fdab0000.npu/cur_freq   # 1000000000
```
To restore dynamic scaling: `echo simple_ondemand | sudo tee /sys/class/devfreq/fdab0000.npu/governor` (or `simple_ondemand` for DMC in `/sys/class/devfreq/dmc/governor`). A sample `systemd` one-shot unit for automatic NPU `performance` lock on boot is documented in `README.md` section 7.

---

## 5. Measured results and pushing toward the 43.78 GB/s theoretical limit

Verified on hardware with this exact component combination (Rockchip BL31 v1.56 + DDR 2750 params + patched 7.3.8 kernel with `rockchip_dmc`):
- `tinymembench` (same native GCC build): `C copy backwards` **9,526 → 12,422 MB/s (+30.4%)**, `standard memcpy` **10,160 → 13,141 MB/s (+29.3%)**, `standard memset` **23,329 → 29,949 MB/s (+28.4%)**.
- 60s non-temporal write/readback stress: **5,433 iterations, 0 errors** (+28.7% effective throughput vs stock).
- Real DMC DVFS verified via SCMI clock readback and `trans_stat`.

Can we push closer to the theoretical pin limit (`5472 MT/s × 8 B = 43.78 GB/s`)?
- **Pin limit vs real bandwidth, and unit caveat:** `tinymembench` `copy` prints *copied bytes per second* (multiply by 2 for DRAM R+W bus traffic). `bw_stress` `libc-memcpy`/`NT-Copy` already prints *R+W combined traffic*. A `28.08 GB/s` R+W non-temporal copy equals **14.04 GB/s copy rate**.
- **Measured platform ceilings** (CPU `performance`, DMC `performance`):
  - Pure write (`stnp`): **~29.1 GB/s even on a single A76** (29.95 GB/s memset) — bottleneck is downstream controller/DRAM write path, not core count.
  - Pure read (`ldnp`): **~26.8 GB/s** on 2–4 A76 cores (19.0 GB/s on 1).
  - Non-temporal copy (`ldnp`/`stnp`): best at **2×A76 → 28.08 GB/s R+W**; concurrent R/W mixes converge to ~27–29 GB/s.
  - 8 cores including A55 efficiency cores **drops** throughput to ~23.9–24.4 GB/s. THP toggling and binding IRQs to little cores showed **no meaningful gain**.
  - Single-thread C copy (~12.4 GB/s copy rate) is bounded by per-core MSHR outstanding-request depth (Little's Law), not DDR pin speed.
- **Zero-risk ways to get the most today:** `performance` governor on DMC/CPU (and NPU if running inference), pin memory threads to **2–4 A76 cores (`taskset -c 4-7`)** (try **2 cores** for NT copies), and use **non-temporal `ldnp`/`stnp`** in code.
- **Experimental headroom with hang/hard-reset risk (not enabled by default):**
  1. **MSCH read-latency (`SET_MSCH_RL = 0x0a`) and NoC `qos@` priority/outstanding-depth tuning** — most promising for read bandwidth and R/W contention; wrong QoS values can deadlock the bus. Should be prototyped as an opt-in kernel debug module (never `/dev/mem`), tested one parameter at a time on-site.
  2. **Raising DSU clock `sclk_dsu` (currently 1188 MHz → `aclkm_dsu` fixed at `/2` = 594 MHz)** via TF-A's DSU PVTPLL SCMI path — could lift `aclkm_dsu` to ~700 MHz and raise the A76 cluster's memory interface ceiling, but wrong voltage/frequency pair freezes the CPU cluster immediately (hard power-cycle required).
  3. **Overclocking DDR beyond 2750:** not recommended — 2750 is the official max tier, and 3200 MHz crashed under load in testing.

**Follow-up PMU-verified results (using kernel's built-in `rockchip_ddr` perf PMU for exact DRAM byte counts):** hardware DRAM traffic ceilings are ~26 GB/s pure read, ~27.6 GB/s pure write, and ~27.9 GB/s R+W for copy (14.1 GB/s copy rate) — `libc memcpy` on 2 A76 cores matches custom NT assembly within 0.4%. Source review also showed `SET_MSCH_RL` in BSP is only for rk3399/rk3528 display VOP underrun protection (not RK3588 CPU bandwidth), RK3588 has no separate SLC cache IP (only DSU 3 MB L3), and `sclk_dsu` feeds timer clocks so writing it is unsafe. **Two big safe wins found:** (a) **CPU `ondemand` governor cuts bursty memory throughput by 45–60%** (4×A76 burst read drops from ~25.3 GB/s under `performance` to ~16.0 GB/s; `schedutil` does not fix it; note RK3588 has three policies `policy0`/`policy4`/`policy6` and setting `policy0` to `performance` alone already recovers ~24.7 GB/s multi-thread bursts); (b) **L2 cache blocking/tiling into ≤384 KB per A76 core yields 42.1 GB/s single-core read with cached `ldp`** (64% faster than `ldnp` at L2-resident sizes, and >111 GB/s in L1). Single-thread DRAM reads also gain +15.5% (15.43 → 17.82 GB/s DRAM PMU) from `prfm pldl1keep` 512–1024B ahead.

See [`docs/PUSHING_LIMITS.md`](docs/PUSHING_LIMITS.md) (Chinese, detailed tables and analysis) and [`docs/BENCHMARK.md`](docs/BENCHMARK.md).

---

## 6. Verification status (honest boundary)

**Verified by running locally:**
- Upstream fetch & SHA256 checks (`fetch_upstreams.py`, `verify_resources.py`) from official `rockchip-linux/rkbin` and `rockchip-linux/kernel` `develop-6.1` (blob extraction via `git show` avoids Windows NTFS `aux.c` filename issues).
- Protocol cross-check against Rockchip official source: all 11 macros/enum values and `share_params` layout (15 declarations, 80 bytes) match.
- `apply_overlay.py` on a fresh upstream `orangepi-build` checkout: zero tracked modifications, bash self-test of `lib.config` and real family `prepare_boot_configuration()` `UBOOT_TARGET_MAP` replacement pass.
- Clean `orange-pi-7.3` source patched via upstream's **`advanced_patch()` function itself** and exact `lsdiff`/`patch` commands; `olddefconfig` keeps all 4 config keys; `rockchip_dmc.o` and board DTB cross-compile cleanly with Arm GCC 11.2 (and DTB contains the DMC compatible and all 4 OPP frequencies), and `rockchip_dmc.o` also compiles with Ubuntu 24.04 `gcc-aarch64-linux-gnu` (**GCC 13.3.0**, same compiler as `check-patches.yml`) with **zero compiler warnings**.
- DDR param round-trip (`2400 ↔ 2750`) via `ddr_rkns.py` / `patch_ddr_image.py` with RKNS hash verification; `verify_built_image.py` full checks (including loop-mounted rootfs with verified automatic unmount on a synthetic image), and 3 negative controls confirmed to fail with non-zero exit (tampered BL31 `PT_LOAD` segment bytes, wrong `--ddr-expected`, tampered FIT embedded SHA256).
- `prepare_release_assets.py` tested for both single `.xz` and a forced **308-part** split: simulated user download verified using the exact commands from `RELEASE_NOTES.md` (`sha256sum -c SHA256SUMS.txt` → `LC_ALL=C cat ...part-*` → `xz -d` → `sha256sum -c raw_image_sha256.txt`) reproduces a byte-identical image.
- Real bugs caught and fixed during this self-testing: greedy glob swallowing `UBOOT_TARGET_MAP` suffix, `pipefail` aborting `lsdiff|grep` on patches with no new files, `--ddr-expected` not used in comparison, and 2-digit part numbering breaking lexicographic order past 99 parts.
- Both workflow YAML files parsed with PyYAML, all `run:` blocks pass `bash -n`, embedded Python compiles, and `build.py`'s WSL launcher script passes `bash -n`.

**GitHub Actions status:**
- **`check-patches.yml` has passed on GitHub-hosted `ubuntu-24.04` runners on its first run (`success`)**: fetched upstream `orangepi-build` (`ac0392d9`) and `linux-orangepi` `orange-pi-7.3` (`1859415f`, kernel 7.3.8), verified Rockchip protocol ABI, zero tracked modifications, upstream `lsdiff`/`patch` application, `olddefconfig` flags, and cross-compiled both `rockchip_dmc.o` and `rk3588-orangepi-5-max.dtb`.
- **`build-image.yml`** (multi-hour full OS image build): all its components (same kernel patches, same official BL31 ELF, same `ddr_rkns.py` DDR 2750 post-processing) were verified on the board earlier via a manually assembled build. Check the repository's Actions tab for status and artifacts of full image runs (duration/disk on free GitHub runners depends on `image_variant`; `server`/`minimal` recommended).

---

## 7. Provenance and licenses

- Full list of third-party/official repositories, branches, pinned commits, raw URLs, SHA256 hashes, and licenses: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and [`manifest.json`](manifest.json).
- Re-fetch everything from upstream into `.cache/upstream/`: `python3 scripts/fetch_upstreams.py` (add `--latest` to resolve current branch HEADs and update `manifest.json`).
- Compliance with Rockchip `rkbin` license: BL31 binary is never disassembled or modified (linked as-is via U-Boot); `ddrbin_tool.py` is only executed normally through its published CLI to edit published parameter keys; license text is kept in `LICENSES/LICENSE.rkbin` and distributed with cached tools.
- Original project scripts, templates, benchmarks and docs: **MITNC-1.0 (MIT + NO CLAUDE, `LicenseRef-MITNC-1.0`)** (see [`LICENSE`](LICENSE) and [`LICENSES/LICENSE.MITNC-1.0`](LICENSES/LICENSE.MITNC-1.0)). Kernel patches in `patches/kernel/` are derived from GPL-2.0 Linux/BSP code and therefore remain **GPL-2.0** (`LICENSES/LICENSE.GPL-2.0`); GPL-2.0 derivatives cannot be relicensed under MITNC-1.0. Scope details: [`LICENSES/LICENSE-NOTES.md`](LICENSES/LICENSE-NOTES.md).
