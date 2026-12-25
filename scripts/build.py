#!/usr/bin/env python3
"""Cross-platform entry point for building a patched Orange Pi 5 Max image from upstream.

- On Linux (native or inside WSL): runs scripts/build_upstream.sh directly (must be root).
- On Windows: runs the build inside WSL (`Ubuntu` by default):
  * Stages project files into an ASCII directory so non-ASCII repo paths are not passed to bash or wsl.exe.
  * Stages a clean ASCII copy of the repo scripts/config/patches/overlay/manifest into an ASCII staging dir.
  * Copies that small repo snapshot into WSL native ext4 (/root/opi5memperf-src) for the build, and uses a
    WSL native ext4 work-dir for orangepi-build compilation (DrvFS /mnt/... is unsuitable for chroot/mknod).
  * Passes final images to a Windows-accessible output directory via /mnt/<drive>/... so the multi-GB .img
    does not need an extra cross-filesystem copy at the end.

Example (Windows):
  python scripts/build.py --release resolute --image-variant desktop
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent

TRACKED_SUBSET = ["scripts", "patches", "overlay", "config", "LICENSES"]


def win_to_wsl_path(p: Path) -> str:
    s = str(p.resolve()).replace("\\", "/")
    if len(s) >= 2 and s[1] == ":":
        drive = s[0].lower()
        rest = s[2:]
        return f"/mnt/{drive}{rest}"
    raise ValueError(f"Cannot convert Windows path to WSL /mnt path: {p}")


def run(cmd: list[str]) -> int:
    print("RUN:", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.call([str(c) for c in cmd])


def stage_repo_ascii(stage_dir: Path) -> Path:
    stage_dir = stage_dir.resolve()
    for part in str(stage_dir).split("\\"):
        if any(ord(ch) > 127 for ch in part):
            raise ValueError(f"Stage directory must be pure ASCII: {stage_dir}")
    stage_repo = stage_dir / "repo"
    if stage_repo.exists():
        shutil.rmtree(stage_repo)
    stage_repo.mkdir(parents=True)

    for name in TRACKED_SUBSET:
        src = REPO_ROOT / name
        if src.exists():
            shutil.copytree(src, stage_repo / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy2(REPO_ROOT / "manifest.json", stage_repo / "manifest.json")

    # Pre-populate .cache/upstream cache via hardlinks (same volume) or copy so WSL can reuse local cache offline.
    cache_src = REPO_ROOT / ".cache" / "upstream"
    if cache_src.is_dir():
        for p in cache_src.rglob("*"):
            rel = p.relative_to(cache_src)
            dst = stage_repo / ".cache" / "upstream" / rel
            if p.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
            elif p.is_file():
                if dst.exists():
                    continue
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.link(p, dst)
                except OSError:
                    shutil.copy2(p, dst)
    return stage_repo


def build_on_windows(args) -> int:
    stage_dir = Path(args.stage_dir)
    if any(ord(ch) > 127 for ch in str(stage_dir)):
        raise SystemExit(f"--stage-dir must be pure ASCII (no non-ASCII characters): {stage_dir}")
    stage_dir.mkdir(parents=True, exist_ok=True)
    stage_repo = stage_repo_ascii(stage_dir)
    print(f"Staged ASCII repo copy at: {stage_repo}")

    out_win = Path(args.output_dir).resolve() if args.output_dir else (stage_dir / "dist").resolve()
    out_win.mkdir(parents=True, exist_ok=True)

    wsl_stage_repo = win_to_wsl_path(stage_repo)
    wsl_out_dir = win_to_wsl_path(out_win)
    wsl_work_dir = args.wsl_work_dir

    # Write the WSL driver script into the pure-ASCII staging dir (LF endings).
    # Invoke wsl.exe via Windows Python subprocess (no MSYS path conversion).
    bs = chr(92)
    script_lines = [
        "#!/usr/bin/env bash",
        "set -euo pipefail",
        f"SRC_EXT4='{args.wsl_repo_root}'",
        'rm -rf "${SRC_EXT4}"',
        'mkdir -p "${SRC_EXT4}"',
        f"cp -a '{wsl_stage_repo}/.' \"${{SRC_EXT4}}/\"",
        'chmod +x "${SRC_EXT4}/scripts/build_upstream.sh"',
    ]
    build_args = [
        f'bash "${{SRC_EXT4}}/scripts/build_upstream.sh"',
        f'  --repo-root "${{SRC_EXT4}}"',
        f"  --work-dir '{wsl_work_dir}'",
        f"  --dist-dir '{wsl_out_dir}'",
        f"  --ob-ref '{args.ob_ref}'",
        f"  --release '{args.release}'",
        f"  --image-variant '{args.image_variant}'",
        f"  --ddr '{args.ddr}'",
        f"  --npu-driver '{args.npu_driver}'",
        f"  --pin-upstream '{args.pin_upstream}'",
        f"  --clean '{args.clean}'",
    ]
    if args.proxy:
        build_args.append(f"  --proxy '{args.proxy}'")
    script_lines.append(f" {bs}\n".join(build_args))

    runner_win = stage_dir / "run_in_wsl.sh"
    runner_win.write_text("\n".join(script_lines) + "\n", encoding="utf-8", newline="\n")
    wsl_runner = win_to_wsl_path(runner_win)
    print(f"Launching WSL distro={args.wsl_distro} as root; WSL runner={wsl_runner}")
    rc = run(["wsl.exe", "-d", args.wsl_distro, "-u", "root", "--", "bash", wsl_runner])
    if rc == 0:
        print(f"\nWindows output directory: {out_win}")
        for p in sorted(out_win.glob("*_memperf.img")):
            print(f"  Image:  {p}")
            sha = Path(str(p) + ".sha256")
            if sha.exists():
                print(f"  SHA256: {sha.read_text().strip()}")
    return rc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ob-ref", default="next")
    ap.add_argument("--release", default="resolute", choices=["resolute", "trixie"])
    ap.add_argument("--image-variant", default="desktop", choices=["desktop", "server", "minimal"])
    ap.add_argument("--ddr", default="2750", choices=["2750", "stock"])
    ap.add_argument("--npu-driver", default="official", choices=["official", "mainline"], help="NPU driver: official Rockchip RKNPU (default) or mainline Rocket")
    ap.add_argument("--pin-upstream", default="no", choices=["yes", "no"])
    ap.add_argument("--proxy", default="", help="HTTP(S) proxy URL for downloads (e.g. http://127.0.0.1:7890)")
    ap.add_argument("--clean", default="no", choices=["yes", "no"])
    ap.add_argument("--work-dir", default="/var/tmp/opi5max-memperf-work", help="Linux build work-dir (Linux mode)")
    ap.add_argument("--dist-dir", default="", help="Linux output dir (Linux mode; default <repo>/dist)")

    # Windows / WSL specific options
    ap.add_argument("--wsl-distro", default="Ubuntu")
    ap.add_argument("--stage-dir", default="D:\\opi5memperf_stage", help="Pure-ASCII Windows dir for WSL staging and default output")
    ap.add_argument("--wsl-work-dir", default="/root/opi5memperf-work", help="WSL native ext4 build directory (must NOT be under /mnt)")
    ap.add_argument("--wsl-repo-root", default="/root/opi5memperf-src", help="WSL native ext4 copy of this repo's scripts/patches/config")
    ap.add_argument("--output-dir", default="", help="Windows output directory for final .img/.sha256 (default <stage-dir>/dist)")
    args = ap.parse_args()

    if os.name == "nt":
        return build_on_windows(args)

    if not shutil.which("bash"):
        raise SystemExit("bash is required")
    cmd = [
        "bash", str(SCRIPT_DIR / "build_upstream.sh"),
        "--repo-root", str(REPO_ROOT),
        "--work-dir", args.work_dir,
        "--ob-ref", args.ob_ref,
        "--release", args.release,
        "--image-variant", args.image_variant,
        "--ddr", args.ddr,
        "--npu-driver", args.npu_driver,
        "--pin-upstream", args.pin_upstream,
        "--clean", args.clean,
    ]
    if args.dist_dir:
        cmd += ["--dist-dir", args.dist_dir]
    if args.proxy:
        cmd += ["--proxy", args.proxy]
    return run(cmd)


if __name__ == "__main__":
    sys.exit(main())
