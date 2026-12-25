#!/usr/bin/env python3
"""Install the opi5max-memperf overlay into a checkout of upstream orangepi-build via userpatches/.

Guarantees zero modifications to git-tracked files in the orangepi-build repository.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT_DEFAULT = Path(__file__).resolve().parent.parent


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    return sha256_bytes(p.read_bytes())


def parse_fragment(fragment_text: str) -> dict[str, str]:
    out = {}
    for line in fragment_text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") and "is not set" not in s:
            continue
        if "=" in s and s.startswith("CONFIG_"):
            k = s.split("=", 1)[0].strip()
            out[k] = s
        elif s.startswith("# CONFIG_") and s.endswith(" is not set"):
            k = s[2:].split(" ", 1)[0]
            out[k] = s
    return out


def merge_kernel_config(upstream_text: str, fragment_text: str) -> tuple[str, dict]:
    overrides = parse_fragment(fragment_text)
    if not overrides:
        raise ValueError("kernel fragment contains no CONFIG_ entries")
    seen = set()
    out_lines = []
    replaced = 0
    for line in upstream_text.splitlines():
        key = None
        m1 = re.match(r"^(CONFIG_[A-Z0-9_]+)=", line)
        m2 = re.match(r"^# (CONFIG_[A-Z0-9_]+) is not set", line)
        if m1:
            key = m1.group(1)
        elif m2:
            key = m2.group(1)
        if key and key in overrides:
            out_lines.append(overrides[key])
            seen.add(key)
            replaced += 1
        else:
            out_lines.append(line)
    appended = []
    for k, v in overrides.items():
        if k not in seen:
            out_lines.append(v)
            appended.append(k)
    merged = "\n".join(out_lines) + "\n"

    merged_map = {}
    for line in merged.splitlines():
        m1 = re.match(r"^(CONFIG_[A-Z0-9_]+)=(.*)$", line)
        m2 = re.match(r"^# (CONFIG_[A-Z0-9_]+) is not set", line)
        if m1:
            merged_map[m1.group(1)] = m1.group(2)
        elif m2:
            merged_map[m2.group(1)] = "n"
    for line in fragment_text.splitlines():
        s = line.strip()
        if s.startswith("CONFIG_") and "=" in s:
            k, v = s.split("=", 1)
            if merged_map.get(k) != v:
                raise RuntimeError(f"Merged kernel config failed to set {k}={v} (got {merged_map.get(k)})")

    return merged, {"overridden_existing": replaced, "appended_new": appended, "override_keys": sorted(overrides)}


def posix_abs_no_space(p: Path) -> str:
    s = str(p.resolve()).replace("\\", "/")
    if not s.isascii() or re.search(r"[\s'\"$`\\]", s):
        raise ValueError(
            f"Path must be pure ASCII without whitespace or shell metacharacters for UBOOT_TARGET_MAP: {s}\n"
            "Place the checkout and BL31 in an ASCII path without spaces (e.g. /root/opi5-memperf or /tmp/...), "
            "or use scripts/build.py which stages automatically into an ASCII directory."
        )
    return s


def run(cmd: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(cmd)}\n{r.stdout}\n{r.stderr}")
    return r


def render_template(text: str, mapping: dict[str, str]) -> str:
    for k, v in mapping.items():
        text = text.replace("{{" + k + "}}", v)
    leftover = re.findall(r"\{\{[A-Z0-9_]+\}\}", text)
    if leftover:
        raise RuntimeError(f"Unfilled template placeholders: {leftover}")
    return text


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--orangepi-build-dir", required=True, help="Path to a git checkout of orangepi-xunlong/orangepi-build")
    ap.add_argument("--repo-root", default=str(REPO_ROOT_DEFAULT))
    ap.add_argument("--bl31-elf", default=None, help="Path to Rockchip BL31 ELF (default: .cache/upstream/rkbin/rk3588_bl31_v1.56.elf)")
    ap.add_argument("--kernel-commit", default="", help="Optional full commit SHA to pin KERNELBRANCH=commit:<sha>; default follows upstream branch")
    ap.add_argument("--kernel-config", default="linux-rockchip-rk3588-next", help="Upstream kernel config basename (without .config)")
    ap.add_argument("--kernel-patch-dir", default="rockchip-rk3588-next", help="userpatches/kernel/<dir> patch directory name (KERNELPATCHDIR)")
    ap.add_argument("--release", default="resolute", choices=["resolute", "trixie", "noble", "jammy"])
    ap.add_argument("--image-variant", default="desktop", choices=["server", "minimal", "desktop"])
    ap.add_argument("--use-ccache", default="yes", choices=["yes", "no"])
    ap.add_argument("--npu-driver", default="official", choices=["official", "mainline"],
                    help="NPU driver to integrate: official Rockchip RKNPU (default) or mainline open-source Rocket")
    args = ap.parse_args()

    repo_root = Path(args.repo_root).resolve()
    ob = Path(args.orangepi_build_dir).resolve()
    if not (ob / "build.sh").is_file() or not (ob / ".git").exists():
        raise RuntimeError(f"{ob} is not an orangepi-build git checkout (missing build.sh or .git)")

    kernel_config_rel = f"external/config/kernel/{args.kernel_config}.config"
    upstream_kcfg = ob / kernel_config_rel
    if not upstream_kcfg.is_file():
        raise RuntimeError(f"Upstream kernel config not found: {upstream_kcfg}")

    bl31_path = Path(args.bl31_elf).resolve() if args.bl31_elf else (repo_root / ".cache/upstream/rkbin/rk3588_bl31_v1.56.elf").resolve()
    if not bl31_path.is_file():
        raise RuntimeError(f"BL31 ELF not found: {bl31_path}. Run python scripts/fetch_upstreams.py first.")
    bl31_posix = posix_abs_no_space(bl31_path)

    kernel_commit = args.kernel_commit.strip()
    if kernel_commit and not re.fullmatch(r"[0-9a-fA-F]{7,40}", kernel_commit):
        raise ValueError(f"--kernel-commit must be a hex commit SHA, got {kernel_commit!r}")

    build_desktop = "yes" if args.image_variant == "desktop" else "no"
    build_minimal = "yes" if args.image_variant == "minimal" else "no"

    # Refuse to trample on pre-existing tracked modifications in orangepi-build
    diff_names = run(["git", "-C", str(ob), "diff", "--name-only"]).stdout.strip()
    if diff_names:
        raise RuntimeError(f"orangepi-build checkout already has tracked modifications (refusing to touch):\n{diff_names}")

    up = ob / "userpatches"
    up.mkdir(parents=True, exist_ok=True)

    # 1. Kernel config merged with shared fragment + NPU mode fragment
    fragment_text = (repo_root / "config/kernel.fragment").read_text(encoding="utf-8")
    npu_frag_name = "npu-official.fragment" if args.npu_driver == "official" else "npu-mainline.fragment"
    fragment_text += "\n" + (repo_root / "config" / npu_frag_name).read_text(encoding="utf-8")
    merged_cfg, merge_info = merge_kernel_config(upstream_kcfg.read_text(encoding="utf-8"), fragment_text)
    user_kcfg_path = up / f"{args.kernel_config}.config"
    user_kcfg_path.write_text(merged_cfg, encoding="utf-8", newline="\n")

    # 2. Kernel patches -> userpatches/kernel/<KERNELPATCHDIR>/
    patch_target_dir = up / "kernel" / args.kernel_patch_dir
    patch_target_dir.mkdir(parents=True, exist_ok=True)
    state_file = up / ".opi5max-memperf-applied.json"
    old_state = {}
    if state_file.exists():
        try:
            old_state = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            old_state = {}
    for old_rel in old_state.get("copied_patches", []):
        old_p = up / old_rel
        if old_p.is_file():
            old_p.unlink()

    src_patches = sorted((repo_root / "patches/kernel").glob("*.patch"))
    if args.npu_driver == "official":
        src_patches += sorted((repo_root / "patches/npu-official").glob("*.patch"))
        src_patches = sorted(set(src_patches), key=lambda p: p.name)
    if not src_patches:
        raise RuntimeError(f"No kernel patches found in {repo_root / 'patches/kernel'}")
    copied_patches = []
    for sp in src_patches:
        rel = f"kernel/{args.kernel_patch_dir}/{sp.name}"
        shutil.copyfile(sp, up / rel)
        copied_patches.append(rel)

    # 2b. Rootfs overlay payload and customize-image.sh for selected NPU driver mode.
    # Uses upstream native customize_image() (runs after .tar.lz4 rootfs cache unpack in Stage 2),
    # so upstream rootfs cache stays shared across NPU modes and switching leaves no stale files.
    up_overlay = up / "overlay"
    up_overlay.mkdir(parents=True, exist_ok=True)
    for old_rel in old_state.get("copied_overlay_files", []):
        old_f = up_overlay / old_rel
        if old_f.is_file() or old_f.is_symlink():
            old_f.unlink()
    for d in sorted(up_overlay.rglob("*"), key=lambda x: len(x.parts), reverse=True):
        if d.is_dir():
            try:
                d.rmdir()
            except OSError:
                pass
    customize_image_sh = up / "customize-image.sh"
    if old_state.get("customize_image_managed") and customize_image_sh.is_file():
        customize_image_sh.unlink()

    copied_overlay_files = []
    customize_image_managed = False
    if args.npu_driver == "official":
        manifest = json.loads((repo_root / "manifest.json").read_text(encoding="utf-8"))
        rt_res = next(r for r in manifest["resources"] if r["id"] == "rknn-librknnrt-so")
        lic_res = next(r for r in manifest["resources"] if r["id"] == "rknn-runtime-license")
        rt_cache = repo_root / rt_res["local_cache"]
        lic_cache = repo_root / lic_res["local_cache"]
        if not rt_cache.is_file() or sha256_file(rt_cache) != rt_res["sha256"]:
            raise RuntimeError(f"librknnrt.so missing or SHA256 mismatch at {rt_cache}; run scripts/fetch_upstreams.py first")
        if not lic_cache.is_file() or sha256_file(lic_cache) != lic_res["sha256"]:
            raise RuntimeError(f"RKNN runtime LICENSE missing or SHA256 mismatch at {lic_cache}")

        static_overlay_root = repo_root / "overlay/rootfs-official"
        for sp in sorted(static_overlay_root.rglob("*")):
            if sp.is_file():
                rel = sp.relative_to(static_overlay_root).as_posix()
                dst = up_overlay / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(sp, dst)
                copied_overlay_files.append(rel)

        for src_f, rel_dst in ((rt_cache, "usr/lib/librknnrt.so"), (lic_cache, "usr/share/licenses/librknnrt/LICENSE")):
            dst = up_overlay / rel_dst
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_f, dst)
            if rel_dst.endswith(".so"):
                dst.chmod(0o755)
            copied_overlay_files.append(rel_dst)

        ci_tpl = repo_root / "overlay/customize-image-rknpu.sh.template"
        ci_text = ci_tpl.read_text(encoding="utf-8")
        customize_image_sh.write_text(ci_text, encoding="utf-8", newline="\n")
        customize_image_sh.chmod(0o755)
        customize_image_managed = True
        bash_for_check = shutil.which("bash")
        if bash_for_check:
            run([bash_for_check, "-n", str(customize_image_sh)])
        print(f"[overlay] npu_driver=official: wrote {len(copied_overlay_files)} overlay files and customize-image.sh")

    # 3. lib.config + bash functional self-test
    lib_template = (repo_root / "overlay/lib.config.template").read_text(encoding="utf-8")
    lib_text = render_template(lib_template, {"MEMPERF_BL31_ELF": bl31_posix, "MEMPERF_KERNEL_COMMIT": kernel_commit})
    lib_path = up / "lib.config"
    lib_path.write_text(lib_text, encoding="utf-8", newline="\n")

    bash_bin = shutil.which("bash")
    if bash_bin:
        run([bash_bin, "-n", str(lib_path)])
        stub_map = "BL31=/old/stock_bl31.elf spl/u-boot-spl.bin u-boot.dtb u-boot.itb;;idbloader.img u-boot.itb rkspi_loader.img"
        test_script = (
            'set -euo pipefail; '
            'BRANCH="next"; KERNELBRANCH="branch:orange-pi-7.3"; '
            f'UBOOT_TARGET_MAP="{stub_map}"; '
            'source "$1"; '
            'child_bl31=$(bash -c "printf %s \\"$BL31\\"") || true; '
            'printf "%s\\n%s\\n%s\\n%s\\n" "$UBOOT_TARGET_MAP" "$KERNELBRANCH" "$BL31_PATH" "$child_bl31"'
        )
        r = run([bash_bin, "-c", test_script, "_", str(lib_path)])
        lines_out = r.stdout.splitlines()
        expected_map = f"BL31={bl31_posix} spl/u-boot-spl.bin u-boot.dtb u-boot.itb;;idbloader.img u-boot.itb rkspi_loader.img"
        expected_kb = f"commit:{kernel_commit}" if kernel_commit else "branch:orange-pi-7.3"
        assert lines_out[0] == expected_map, f"UBOOT_TARGET_MAP substitution mismatch:\n got: {lines_out[0]}\n exp: {expected_map}"
        assert lines_out[1] == expected_kb, f"KERNELBRANCH mismatch: got {lines_out[1]} expected {expected_kb}"
        assert lines_out[2] == bl31_posix, f"BL31_PATH mismatch: {lines_out[2]}"
        assert len(lines_out) >= 4 and lines_out[3] == bl31_posix, (
            f"BL31 not exported to child processes (decode_bl31.py reads env BL31): got {lines_out[3:]!r}"
        )
        print("[self-test] lib.config BL31 env export, UBOOT_TARGET_MAP replacement, KERNELBRANCH verified in bash")

    # 4. config-default.conf AND config-example.conf (prevent build.sh from replacing config-default.conf via ln -fs)
    conf_template = (repo_root / "overlay/config-default.conf.template").read_text(encoding="utf-8")
    conf_text = render_template(conf_template, {
        "RELEASE": args.release,
        "BUILD_DESKTOP": build_desktop,
        "BUILD_MINIMAL": build_minimal,
        "USE_CCACHE": args.use_ccache,
    })
    (up / "config-default.conf").write_text(conf_text, encoding="utf-8", newline="\n")
    (up / "config-example.conf").write_text(conf_text, encoding="utf-8", newline="\n")
    if bash_bin:
        run([bash_bin, "-n", str(up / "config-default.conf")])

    # 5. Prevent build.sh update_src() from running git checkout/pull (untracked marker file)
    ignore_changes = ob / ".ignore_changes"
    if not ignore_changes.exists():
        ignore_changes.write_text("", encoding="utf-8")

    # 6. Verify zero tracked modifications and gitignore coverage of userpatches
    diff_after = run(["git", "-C", str(ob), "diff", "--name-only"]).stdout.strip()
    status_tracked = run(["git", "-C", str(ob), "status", "--porcelain", "--untracked-files=no"]).stdout.strip()
    if diff_after or status_tracked:
        raise RuntimeError(f"Tracked files were modified unexpectedly:\n{diff_after}\n{status_tracked}")

    ob_head = run(["git", "-C", str(ob), "rev-parse", "HEAD"]).stdout.strip()
    ob_branch = run(["git", "-C", str(ob), "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()

    state = {
        "applied_at_utc": datetime.now(timezone.utc).isoformat(),
        "orangepi_build_head": ob_head,
        "orangepi_build_branch": ob_branch,
        "tracked_files_modified": False,
        "kernel_config": f"userpatches/{args.kernel_config}.config",
        "kernel_config_sha256": sha256_file(user_kcfg_path),
        "kernel_config_merge": merge_info,
        "kernel_patch_dir": args.kernel_patch_dir,
        "copied_patches": copied_patches,
        "copied_patch_sha256": {rel: sha256_file(up / rel) for rel in copied_patches},
        "bl31_elf_posix": bl31_posix,
        "bl31_elf_sha256": sha256_file(bl31_path),
        "kernel_commit_pin": kernel_commit or None,
        "release": args.release,
        "image_variant": args.image_variant,
        "npu_driver": args.npu_driver,
        "copied_overlay_files": copied_overlay_files,
        "customize_image_managed": customize_image_managed,
    }
    state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    print(f"=== apply_overlay PASS ===")
    print(f"  orangepi-build HEAD: {ob_head} ({ob_branch}); tracked modifications: 0")
    print(f"  userpatches written under: {up}")
    print(f"  BL31 ELF: {bl31_posix}")
    print(f"  kernel config overrides: {merge_info['override_keys']}")
    print(f"  kernel patches: {[p.name for p in src_patches]} -> userpatches/kernel/{args.kernel_patch_dir}/")
    print(f"  npu_driver: {args.npu_driver}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
