#!/usr/bin/env python3
"""Prune GitHub Releases so only the newest N published project releases remain.

Safety rules:
- Only considers non-draft releases whose tag starts with --tag-prefix (default "memperf-").
  Drafts and unrelated manually created releases are never touched.
- --keep-tag (the release just published by this CI run) is ALWAYS kept even if GitHub's
  createdAt ordering is momentarily inconsistent.
- Deletes Release entries (and thus their multi-GB binary assets) via `gh release delete --yes`
  WITHOUT --cleanup-tag: git tags and commit history are left untouched, while GitHub Release
  asset storage is freed immediately.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone


def _ts(r: dict) -> float:
    s = str(r.get("createdAt") or "")
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def plan_prune(releases: list[dict], keep: int = 2, keep_tag: str = "", tag_prefix: str = "memperf-") -> tuple[list[str], list[str]]:
    if keep < 1:
        raise ValueError("keep must be >= 1")
    candidates = [
        r for r in releases
        if not r.get("isDraft", False) and str(r.get("tagName", "")).startswith(tag_prefix)
    ]
    # Newest first
    ordered = sorted(candidates, key=_ts, reverse=True)
    # Force keep_tag to the front so it is always protected and counts as slot 1
    if keep_tag:
        forced = [r for r in ordered if r.get("tagName") == keep_tag]
        rest = [r for r in ordered if r.get("tagName") != keep_tag]
        ordered = forced + rest

    keep_tags = [str(r["tagName"]) for r in ordered[:keep]]
    delete_tags = [str(r["tagName"]) for r in ordered[keep:]]
    return keep_tags, delete_tags


def run_gh(args: list[str], retries: int = 3) -> str:
    last_err = ""
    for attempt in range(1, retries + 1):
        r = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        if r.returncode == 0:
            return r.stdout
        last_err = r.stderr.strip()
        if attempt < retries:
            time.sleep(3 * attempt)
    raise RuntimeError(f"gh {' '.join(args)} failed after {retries} attempts: {last_err}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "yuunnn-w/opi5max-memperf"))
    ap.add_argument("--keep", type=int, default=2, help="Number of newest published releases to keep (default: 2)")
    ap.add_argument("--keep-tag", default="", help="Tag of the release just created; always protected")
    ap.add_argument("--tag-prefix", default="memperf-", help="Only prune releases with this tag prefix (default: memperf-)")
    ap.add_argument("--dry-run", action="store_true", help="Print what would be deleted without deleting")
    args = ap.parse_args()

    out = run_gh(["release", "list", "--repo", args.repo, "--limit", "100", "--json", "tagName,createdAt,isDraft"])
    releases = json.loads(out) if out.strip() else []
    keep_tags, delete_tags = plan_prune(releases, keep=args.keep, keep_tag=args.keep_tag, tag_prefix=args.tag_prefix)

    print(f"Total releases on GitHub: {len(releases)} (candidates with prefix '{args.tag_prefix}': "
          f"{sum(1 for r in releases if not r.get('isDraft') and str(r.get('tagName', '')).startswith(args.tag_prefix))})")
    print(f"Keeping ({len(keep_tags)}): {keep_tags}")
    print(f"Deleting ({len(delete_tags)}): {delete_tags}")

    for tag in delete_tags:
        if args.dry_run:
            print(f"[dry-run] would run: gh release delete {tag} --repo {args.repo} --yes")
            continue
        print(f"Deleting old release (assets) for tag: {tag}", flush=True)
        run_gh(["release", "delete", tag, "--repo", args.repo, "--yes"])
    print("Release pruning complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
