# License scope notes for opi5max-memperf

1. **Original project code, scripts, CI workflows, overlay templates, and documentation**
   (including `scripts/`, `overlay/`, `.github/workflows/`, `bench/`,
   and `README*.md` / `docs/*.md` written for this project)
   are licensed under the **MIT + NO CLAUDE License (MITNC-1.0)**
   (`SPDX-License-Identifier: LicenseRef-MITNC-1.0`). The full license text is in the top-level
   `LICENSE` file and `LICENSES/LICENSE.MITNC-1.0`.
   Upstream license reference: <https://github.com/the-shop/mitnc> (verbatim Section 1, 2, 3 terms).

2. **Linux kernel patches** (`patches/kernel/*.patch` and `patches/npu-official/*.patch`, including the
   RK3588 `rockchip_dmc.c` and vendor `drivers/rknpu` adaptations and changes to
   `rk3588-orangepi-5-max.dts`, `Kconfig`, and `Makefile`):
   These modify or derive from Linux kernel / Rockchip BSP GPL-2.0 sources, so they remain licensed
   under **GPL-2.0 only** (`SPDX-License-Identifier: GPL-2.0`, text in `LICENSES/LICENSE.GPL-2.0`,
   `LINUX-syscall-note` terms apply to the resulting combined kernel source per upstream rules).
   GPL-2.0 works cannot be relicensed under MITNC-1.0; `patches/kernel/` therefore retains its
   upstream-compatible GPL-2.0 license.

3. **Third-party / official resources fetched from upstream** (never committed to git):
   - Rockchip `rkbin` BL31 ELF and `ddrbin_tool.py`: Rockchip `rkbin` license (`LICENSES/LICENSE.rkbin`).
   - `orangepi-build` / `linux-orangepi` / `u-boot-orangepi` / Rockchip BSP kernel source: GPL-2.0
     (or GPL-2.0 WITH Linux-syscall-note for Linux kernel).
   - `tinymembench` (fetched by `bench/run_bench.sh` on the board): `LICENSES/LICENSE.tinymembench`.
   - `librknnrt.so` (fetched from `airockchip/rknn-toolkit2` only in `official` NPU mode, never committed to
     git) and its LICENSE text: Rockchip proprietary license, verbatim text in `LICENSES/LICENSE.rknn-toolkit2`;
     installed into built images at `/usr/lib/librknnrt.so` with license at `/usr/share/licenses/librknnrt/LICENSE`.

See `THIRD_PARTY_NOTICES.md` and `manifest.json` for exact upstream repositories, commits and SHA256 hashes.
