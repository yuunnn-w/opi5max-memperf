# Patches against `orangepi-build` itself (currently intentionally empty)

This project integrates with upstream `orangepi-xunlong/orangepi-build` **without modifying any
upstream git-tracked files**. All customization goes through upstream's native `userpatches/`
mechanism (installed by `scripts/apply_overlay.py`):

- `userpatches/config-default.conf` + `userpatches/config-example.conf`: non-interactive defaults
  (`BOARD=orangepi5max`, `BRANCH=next`, `BUILD_OPT=image`, `EXIT_PATCHING_ERROR=yes`, ...). CLI `KEY=VALUE`
  arguments still override them because `build.sh` sources config files before parsing CLI arguments.
- `userpatches/lib.config`: exports `BL31_PATH` and `BL31` (read by U-Boot `decode_bl31.py` from the
  process environment) and overrides the `BL31=` token of `UBOOT_TARGET_MAP` to point to Rockchip's
  official `rk3588_bl31_v1.56.elf` (fetched from `rockchip-linux/rkbin`). On `next`, upstream otherwise
  selects mainline TF-A v2.13.0, which lacks Rockchip's proprietary DDR SMC service (`SIP_DRAM_CONFIG` /
  `SIP_SHARE_MEM`) used for reliable DDR DVFS.
- `userpatches/linux-rockchip-rk3588-next.config`: upstream kernel config merged with
  `config/kernel.fragment` (3 config keys only). All other config lines follow upstream verbatim.
- `userpatches/kernel/rockchip-rk3588-next/*.patch`: kernel patches from `patches/kernel/`, applied by
  upstream `advanced_patch` (`lsdiff` cleanup + `patch --batch -p1 -N`).
- `DDR 2750` LPDDR5 timing/frequency parameters: applied **post-build** on the produced `.img` via
  Rockchip's official `ddrbin_tool.py` plus RKNS SHA256 re-hashing (`scripts/patch_ddr_image.py`), so no
  binary blob patching is needed inside the U-Boot build tree.

Why `.ignore_changes` and `config-example.conf` are also created in the build checkout:

- `.ignore_changes` (untracked file in the `orangepi-build` working root) prevents `build.sh`'s
  `update_src()` from attempting `git pull`/`git checkout` during a pinned build.
- `build.sh` lines 212–228 run `ln -fs config-example.conf userpatches/config-default.conf` if
  `userpatches/config-example.conf` does not exist yet. Pre-creating `config-example.conf` prevents
  upstream from replacing our `config-default.conf` with a symlink to the stock example template.

If a future upstream change genuinely requires a source patch against `orangepi-build` itself, place
`*.patch` files in this directory and document why `userpatches/` cannot express the change. Verify them
with `git -C <orangepi-build> apply --check` in CI before use (note: applying tracked-file patches makes
`update_src()` complain unless `.ignore_changes` exists).
