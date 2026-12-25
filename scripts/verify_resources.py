#!/usr/bin/env python3
"""Verify SHA256 / size / presence of upstream resources in .cache/upstream/ against manifest.json."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT_DEFAULT = Path(__file__).resolve().parent.parent


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo-root", default=str(REPO_ROOT_DEFAULT))
    ap.add_argument("--require-tarball", action="store_true", help="Also require the optional kernel tarball to be present and valid")
    ap.add_argument("--npu-driver", default="official", choices=["official", "mainline"], help="NPU driver mode being verified (default official)")
    args = ap.parse_args()

    repo_root = Path(args.repo_root).resolve()
    manifest = json.loads((repo_root / "manifest.json").read_text(encoding="utf-8"))
    failures = []
    checked = 0

    for res in manifest["resources"]:
        kind = res["kind"]
        modes = res.get("npu_driver_modes")
        if modes and args.npu_driver not in modes:
            print(f"  [skip] {res['id']} (not used for npu_driver={args.npu_driver})")
            continue
        if kind == "raw_file":
            p = repo_root / res["local_cache"]
            if not p.is_file():
                failures.append(f"{res['id']}: missing {res['local_cache']} (run python scripts/fetch_upstreams.py)")
                continue
            digest = sha256_file(p)
            if digest != res["sha256"]:
                failures.append(f"{res['id']}: sha256 mismatch got {digest} expected {res['sha256']}")
                continue
            if res.get("size_bytes") and p.stat().st_size != res["size_bytes"]:
                failures.append(f"{res['id']}: size mismatch {p.stat().st_size} != {res['size_bytes']}")
                continue
            checked += 1
            print(f"  [ok] {res['local_cache']} sha256={digest[:16]}...")
        elif kind == "git_sparse_ref":
            cdir = repo_root / res["cache_dir"]
            if not cdir.is_dir():
                failures.append(f"{res['id']}: missing cache dir {res['cache_dir']} (run fetch_upstreams.py)")
                continue
            missing = [s for s in res["sparse_paths"] if not (cdir / s).is_file() or (cdir / s).stat().st_size == 0]
            if missing:
                failures.append(f"{res['id']}: missing sparse files {missing}")
                continue
            meta_file = cdir / ".upstream-meta.json"
            if meta_file.exists():
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                resolved = meta.get("resolved_commit", "")
                if len(res["pinned_ref"]) == 40 and resolved != res["pinned_ref"]:
                    failures.append(f"{res['id']}: resolved commit {resolved} != manifest pinned_ref {res['pinned_ref']}")
                    continue
                file_hashes = meta.get("file_sha256") or {}
                bad = [s for s in res["sparse_paths"] if s in file_hashes and sha256_file(cdir / s) != file_hashes[s]]
                if bad:
                    failures.append(f"{res['id']}: cached reference files failed sha256 check: {bad}")
                    continue
            checked += 1
            print(f"  [ok] {res['cache_dir']} ({len(res['sparse_paths'])} files, pinned {res['pinned_ref'][:12]})")
        elif kind == "optional_kernel_tarball":
            p = repo_root / res["local_cache"]
            sidecar = p.with_suffix(p.suffix + ".meta.json")
            if not p.is_file():
                if args.require_tarball:
                    failures.append(f"{res['id']}: missing {res['local_cache']} (pass --with-kernel-tarball to fetch_upstreams.py)")
                else:
                    print(f"  [skip] {res['local_cache']} not present (optional)")
                continue
            digest = sha256_file(p)
            if sidecar.exists():
                meta_s = json.loads(sidecar.read_text(encoding="utf-8"))
                if meta_s.get("sha256") != digest:
                    failures.append(f"{res['id']}: tarball sha256 mismatch vs sidecar metadata")
                    continue
                ref_label = meta_s.get("ref", "unknown")
            else:
                if digest != res.get("sha256"):
                    failures.append(f"{res['id']}: tarball sha256 mismatch got {digest} expected {res.get('sha256')}")
                    continue
                ref_label = res.get("pinned_ref", "")
            checked += 1
            print(f"  [ok] {res['local_cache']} ({p.stat().st_size} bytes, ref {str(ref_label)[:12]})")

    rkbin_cache_lic = repo_root / ".cache/upstream/rkbin/LICENSE"
    repo_lic = repo_root / "LICENSES/LICENSE.rkbin"
    if rkbin_cache_lic.is_file() and repo_lic.is_file() and rkbin_cache_lic.read_bytes() != repo_lic.read_bytes():
        failures.append("LICENSES/LICENSE.rkbin differs from cached official rkbin LICENSE")

    if failures:
        print("\nResource verification FAILED:", file=sys.stderr)
        for f in failures:
            print("  - " + f, file=sys.stderr)
        return 1

    print(f"=== verify_resources: PASS ({checked} resources verified against manifest.json) ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
