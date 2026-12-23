#!/usr/bin/env python3
"""Post-process a built Orange Pi RK3588 .img to apply official LPDDR5 parameters (DDR 2750 profile).

Uses Rockchip's official ddrbin_tool.py (fetched from rockchip-linux/rkbin) to modify the DDR blob
parameters, then re-computes RKNS entry SHA256 and header signature hashes before writing idbloader
back into sector 64 (offset 0x8000) of the .img. Pure Python + stdlib, works on Linux and Windows.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import ddr_rkns  # noqa: E402

REPO_ROOT_DEFAULT = SCRIPT_DIR.parent


def load_params(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if "=" not in s:
            raise ValueError(f"Invalid params line: {line}")
        k, v = s.split("=", 1)
        out[k.strip()] = v.strip()
    if not out:
        raise ValueError(f"No parameters loaded from {path}")
    return out


def sha256_of_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image", help="Path to the built .img file (modified in place)")
    ap.add_argument("--ddrbin-tool", default=str(REPO_ROOT_DEFAULT / ".cache/upstream/rkbin-tools/ddrbin_tool.py"))
    ap.add_argument("--params-file", default=str(REPO_ROOT_DEFAULT / "config/ddr-2750.params"))
    ap.add_argument("--chip", default="rk3588")
    ap.add_argument("--stock", action="store_true", help="Do not modify DDR parameters (only report them and compute sha256)")
    ap.add_argument("--update-timestamp", action="store_true")
    ap.add_argument("--sha256-out", default=None, help="Path for .sha256 file (default: <image>.sha256)")
    ap.add_argument("--report-json", default=None)
    args = ap.parse_args()

    img = Path(args.image).resolve()
    if not img.is_file():
        raise FileNotFoundError(f"Image not found: {img}")
    tool = Path(args.ddrbin_tool).resolve()
    if not tool.is_file():
        raise FileNotFoundError(f"ddrbin_tool.py not found: {tool}. Run python scripts/fetch_upstreams.py first.")

    idb, entries = ddr_rkns.read_idb_from_image(str(img))
    old_info = ddr_rkns.find_lp5_info(idb, entries)
    print(f"Before: lp5_freq={old_info['lp5_freq']} MHz, f1={old_info['f1']}, f2={old_info['f2']}, f3={old_info['f3']} MHz")

    report = {
        "image": str(img),
        "image_size_bytes": img.stat().st_size,
        "stock_mode": args.stock,
        "before": {k: old_info[k] for k in ("lp5_freq", "f1", "f2", "f3")},
        "patched_at_utc": datetime.now(timezone.utc).isoformat(),
    }

    if not args.stock:
        overrides = load_params(Path(args.params_file).resolve())
        new_idb, _old, new_info, changes = ddr_rkns.build_patched_idb(
            idb, str(tool), args.chip, overrides, preserve_version=not args.update_timestamp
        )
        for a, b in changes:
            print(f"  {a}  ->  {b}")
        ddr_rkns.write_idb_to_image(str(img), new_idb)
        print(f"After:  lp5_freq={new_info['lp5_freq']} MHz, f1={new_info['f1']}, f2={new_info['f2']}, f3={new_info['f3']} MHz (written and read-back verified)")
        report["after"] = {k: new_info[k] for k in ("lp5_freq", "f1", "f2", "f3")}
        report["param_changes"] = [{"before": a, "after": b} for a, b in changes]
    else:
        report["after"] = report["before"]

    digest = sha256_of_file(img)
    sha_path = Path(args.sha256_out).resolve() if args.sha256_out else img.with_suffix(img.suffix + ".sha256")
    sha_path.write_text(f"{digest}  {img.name}\n", encoding="utf-8", newline="\n")
    report["sha256"] = digest
    report["sha256_file"] = str(sha_path)
    print(f"SHA256: {digest}  ({sha_path})")

    if args.report_json:
        Path(args.report_json).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    main()
