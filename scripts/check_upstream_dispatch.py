#!/usr/bin/env python3
"""Dispatch a repository event when an upstream repository branch advances (no GitHub Actions cron).

GitHub Actions cannot natively subscribe to push events of an external repository.
This helper bridges external checks to repository_dispatch (`event_type=orangepi-build-updated`):

1. Queries `git ls-remote` for the upstream branch HEAD.
2. Compares it with the GitHub Actions repository variable ORANGEPI_BUILD_LAST_SHA
   (stored in a repository variable rather than committed back, avoiding trigger loops).
3. If unchanged: exits without triggering any workflow.
4. If changed: sends one repository_dispatch via `gh api` and updates the variable on success.

First run (variable missing): records the current upstream SHA as baseline without dispatching.

Usage:
  python3 scripts/check_upstream_dispatch.py --dry-run   # read-only check
  python3 scripts/check_upstream_dispatch.py             # dispatch only if changed
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request

VAR_NAME = "ORANGEPI_BUILD_LAST_SHA"
EVENT_TYPE = "orangepi-build-updated"


def run_cmd(args: list[str], retries: int = 3, proxy: str = "") -> subprocess.CompletedProcess:
    last = None
    for attempt in range(1, retries + 1):
        env = dict(os.environ)
        if proxy:
            env["http_proxy"] = proxy
            env["https_proxy"] = proxy
        try:
            r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, env=env)
            if r.returncode == 0:
                return r
            last = f"rc={r.returncode} stderr={r.stderr.strip()}"
        except Exception as e:
            last = str(e)
        if attempt < retries:
            time.sleep(2 * attempt)
    raise RuntimeError(f"Command failed after {retries} tries: {' '.join(args)}\n{last}")


def ls_remote(repo_url: str, branch: str, proxy: str = "") -> str:
    ref = branch if branch.startswith("refs/") else f"refs/heads/{branch}"
    r = run_cmd(["git", "ls-remote", repo_url, ref], proxy=proxy)
    lines = r.stdout.strip().splitlines()
    if not lines:
        raise RuntimeError(f"Branch {branch} not found at {repo_url}: {r.stdout}")
    return lines[0].split()[0]


def get_variable_sha(repo: str, proxy: str = "") -> str | None:
    env = dict(os.environ)
    if proxy:
        env["http_proxy"] = proxy
        env["https_proxy"] = proxy
    r = subprocess.run(
        ["gh", "api", f"repos/{repo}/actions/variables/{VAR_NAME}", "--jq", ".value"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, env=env,
    )
    if r.returncode != 0:
        # 404 (not found) -> None; other error also returns None but let caller distinguish via stderr print
        return None
    v = r.stdout.strip()
    return v or None


def set_variable_sha(repo: str, sha: str, proxy: str = "") -> None:
    run_cmd(["gh", "variable", "set", VAR_NAME, "--repo", repo, "--body", sha], proxy=proxy)


def send_dispatch(repo: str, upstream_repo: str, branch: str, sha: str, proxy: str = "") -> None:
    run_cmd([
        "gh", "api", "-X", "POST", f"repos/{repo}/dispatches",
        "-f", f"event_type={EVENT_TYPE}",
        "-F", f"client_payload[upstream_repo]={upstream_repo}",
        "-F", f"client_payload[upstream_branch]={branch}",
        "-F", f"client_payload[upstream_sha]={sha}",
    ], proxy=proxy)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY") or "yuunnn-w/opi5max-memperf")
    ap.add_argument("--upstream-repo", default="https://github.com/orangepi-xunlong/orangepi-build")
    ap.add_argument("--branch", default="next", help="Upstream branch to watch (default: next)")
    ap.add_argument("--proxy", default="", help="Optional HTTP(S) proxy for git/gh network calls (default: auto-detect from env / system proxy settings)")
    ap.add_argument("--dry-run", action="store_true", help="Read-only check; never writes variable or dispatches")
    args = ap.parse_args()

    proxy = args.proxy or os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or urllib.request.getproxies().get("https", "")
    upstream_sha = ls_remote(args.upstream_repo, args.branch, proxy)
    print(f"Upstream {args.upstream_repo} branch {args.branch} latest commit: {upstream_sha}")

    baseline = get_variable_sha(args.repo, proxy)
    print(f"Recorded baseline ({VAR_NAME}): {baseline or '(none — first run)'}")

    if baseline is None:
        if args.dry_run:
            print("[dry-run] Baseline does not exist; real run would record baseline and NOT trigger a build.")
            return 0
        set_variable_sha(args.repo, upstream_sha, proxy)
        print("Initialized baseline variable; no dispatch sent on first run.")
        return 0

    if baseline == upstream_sha:
        print("Upstream unchanged since last recorded baseline — nothing to do (0 CI resources triggered).")
        return 0

    print(f"Upstream CHANGED: {baseline[:12]} -> {upstream_sha[:12]}")
    if args.dry_run:
        print(f"[dry-run] Would send repository_dispatch ({EVENT_TYPE}) and update {VAR_NAME}.")
        return 0

    send_dispatch(args.repo, args.upstream_repo, args.branch, upstream_sha, proxy)
    print(f"Sent repository_dispatch event '{EVENT_TYPE}' to {args.repo}.")
    set_variable_sha(args.repo, upstream_sha, proxy)
    print("Updated baseline variable to new upstream commit.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
