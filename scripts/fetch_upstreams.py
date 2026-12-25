#!/usr/bin/env python3
"""Fetch all third-party/official upstream resources into .cache/upstream/ (never committed to git).

Sources:
  - Rockchip official rkbin repo (github.com/rockchip-linux/rkbin): BL31 v1.56 ELF, ddrbin_tool.py, LICENSE
  - Rockchip official BSP kernel repo (github.com/rockchip-linux/kernel.git, branch develop-6.1):
    sparse partial git fetch of SIP headers and rockchip_dmc driver source for protocol cross-checks
  - Orange Pi linux-orangepi orange-pi-7.3 tarball (only with --with-kernel-tarball, for fast patch/compile checks;
    full image builds fetch kernel source directly through orangepi-build's own fetch_from_repo).

Usage:
  python scripts/fetch_upstreams.py [--proxy <url>] [--with-kernel-tarball]
  python scripts/fetch_upstreams.py --latest --with-kernel-tarball   # resolve branch HEADs and update manifest.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT_DEFAULT = Path(__file__).resolve().parent.parent


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def make_opener(proxy: str | None):
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def git_env(proxy: str | None) -> dict:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if proxy:
        env["http_proxy"] = proxy
        env["https_proxy"] = proxy
        env["HTTP_PROXY"] = proxy
        env["HTTPS_PROXY"] = proxy
    return env


def run_cmd(cmd: list[str], cwd: Path | None = None, env: dict | None = None, timeout: int = 600) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=env, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"Command failed (rc={r.returncode}): {' '.join(cmd)}\nSTDOUT:\n{r.stdout[-2000:]}\nSTDERR:\n{r.stderr[-3000:]}")
    return r


def ls_remote(repo: str, branch: str, proxy: str | None) -> str:
    ref = branch if branch.startswith("refs/") else f"refs/heads/{branch}"
    r = run_cmd(["git", "ls-remote", repo, ref], env=git_env(proxy), timeout=120)
    line = r.stdout.strip().splitlines()[0]
    return line.split()[0]


def http_download(opener, url: str, dest: Path, retries: int = 5, timeout: int = 180, expected_sha256: str | None = None) -> str:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + f".part.{os.getpid()}")
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            h = hashlib.sha256()
            with opener.open(url, timeout=timeout) as resp, open(tmp, "wb") as out:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    h.update(chunk)
            digest = h.hexdigest()
            if expected_sha256 and digest != expected_sha256:
                raise RuntimeError(f"SHA256 mismatch for {url}: got {digest}, expected {expected_sha256}")
            os.replace(tmp, dest)
            return digest
        except Exception as e:
            last_err = e
            if tmp.exists():
                tmp.unlink()
            if attempt < retries:
                wait = min(2 ** attempt, 20)
                print(f"  retry {attempt}/{retries} for {url} after error: {e} (sleep {wait}s)", flush=True)
                time.sleep(wait)
    raise RuntimeError(f"Failed to download {url} after {retries} attempts: {last_err}")


def fetch_git_sparse(cache_dir: Path, repo_url: str, ref: str, branch: str, sparse_paths: list[str],
                     proxy: str | None, force: bool = False) -> dict:
    meta_file = cache_dir / ".upstream-meta.json"
    if not force and meta_file.exists() and cache_dir.exists():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            files_ok = True
            for p in sparse_paths:
                fp = cache_dir / p
                if not fp.is_file() or fp.stat().st_size == 0:
                    files_ok = False
                    break
                expected_h = (meta.get("file_sha256") or {}).get(p)
                if expected_h and sha256_file(fp) != expected_h:
                    files_ok = False
                    break
            if meta.get("resolved_commit") == ref and files_ok:
                print(f"  [cache hit] {cache_dir} @ {ref[:12]}")
                return meta
        except Exception:
            pass

    cache_dir.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = cache_dir.parent / f".{cache_dir.name}.tmp.{os.getpid()}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)
    try:
        env = git_env(proxy)
        # Fetch commit/tree metadata with blob:none filter, then lazily fetch ONLY the requested blobs via `git show`.
        # This avoids `git checkout` materializing Linux-only filenames (e.g. aux.c/aux.h) that NTFS rejects on Windows.
        run_cmd(["git", "init", "-q"], cwd=tmp_dir, env=env)
        run_cmd(["git", "remote", "add", "origin", repo_url], cwd=tmp_dir, env=env)
        run_cmd(["git", "fetch", "--depth", "1", "--filter=blob:none", "--no-tags", "origin", ref], cwd=tmp_dir, env=env, timeout=600)
        resolved = run_cmd(["git", "rev-parse", "FETCH_HEAD"], cwd=tmp_dir, env=env).stdout.strip()

        file_hashes = {}
        for p in sparse_paths:
            r = subprocess.run(["git", "show", f"{resolved}:{p}"], cwd=str(tmp_dir), env=env, capture_output=True, timeout=300)
            if r.returncode != 0:
                raise RuntimeError(f"git show {resolved}:{p} failed:\n{r.stderr.decode('utf-8', 'replace')}")
            data = r.stdout
            if not data:
                raise RuntimeError(f"Empty blob for {p}")
            fp = tmp_dir / p
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_bytes(data)
            file_hashes[p] = hashlib.sha256(data).hexdigest()

        # Drop temporary .git object dir so cache_dir contains only the clean reference files + metadata
        shutil.rmtree(tmp_dir / ".git", ignore_errors=True)

        meta = {
            "upstream_repo": repo_url,
            "upstream_branch": branch,
            "requested_ref": ref,
            "resolved_commit": resolved,
            "sparse_paths": sparse_paths,
            "file_sha256": file_hashes,
            "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        (tmp_dir / ".upstream-meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if cache_dir.exists():
            shutil.rmtree(cache_dir)
        shutil.move(str(tmp_dir), str(cache_dir))
        print(f"  [fetched] rockchip kernel files {repo_url} {branch} @ {resolved[:12]} ({len(sparse_paths)} files)")
        return meta
    finally:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo-root", default=str(REPO_ROOT_DEFAULT))
    ap.add_argument("--proxy", default=os.environ.get("MEM_PERF_PROXY") or os.environ.get("UPSTREAM_PROXY") or "")
    ap.add_argument("--with-kernel-tarball", action="store_true", help="Also download orange-pi-7.3 kernel tarball for fast patch/compile checks")
    ap.add_argument("--kernel-ref", default="", help="Override tarball commit SHA for this fetch only (does NOT modify manifest.json; useful for CI tracking branch HEAD)")
    ap.add_argument("--latest", action="store_true", help="Resolve current branch HEADs via git ls-remote, fetch them, and update manifest.json")
    ap.add_argument("--force", action="store_true", help="Re-download even if cached SHA256 matches")
    ap.add_argument("--retries", type=int, default=5)
    ap.add_argument("--npu-driver", default="official", choices=["official", "mainline"], help="Fetch resources needed for this NPU driver mode (default official)")
    args = ap.parse_args()

    proxy = args.proxy.strip() or None
    repo_root = Path(args.repo_root).resolve()
    manifest_path = repo_root / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    opener = make_opener(proxy)

    if proxy:
        print(f"Using proxy for downloads: {proxy}")

    repos = manifest["upstream_repos"]
    if args.latest:
        print("=== Resolving latest upstream branch HEADs ===")
        for key in ["orangepi_build", "orangepi_kernel", "rockchip_kernel", "rockchip_rkbin", "tinymembench", "rknn_toolkit2", "rockchip_rknpu_driver_kernel"]:
            info = repos[key]
            new_ref = ls_remote(info["repo"], info["branch"], proxy)
            print(f"  {key} ({info['branch']}): {info['pinned_ref'][:12]} -> {new_ref[:12]}")
            info["pinned_ref"] = new_ref

    results = {"fetched_at_utc": datetime.now(timezone.utc).isoformat(), "resources": {}}

    print("=== Fetching resources from upstream ===")
    for res in manifest["resources"]:
        kind = res["kind"]
        modes = res.get("npu_driver_modes")
        if modes and args.npu_driver not in modes:
            print(f"  [skip] {res['id']} (requires npu_driver in {modes}, current {args.npu_driver})")
            continue
        if kind == "optional_kernel_tarball" and not args.with_kernel_tarball:
            print(f"  [skip] {res['id']} (pass --with-kernel-tarball to fetch)")
            continue

        if args.latest:
            branch_key = None
            if res["upstream_repo"].endswith("rkbin"):
                branch_key = "rockchip_rkbin"
            elif kind == "git_sparse_ref":
                branch_key = "rockchip_kernel"
            elif kind == "optional_kernel_tarball":
                branch_key = "orangepi_kernel"
            elif "rknn-toolkit2" in res["upstream_repo"]:
                branch_key = "rknn_toolkit2"
            if branch_key:
                res["pinned_ref"] = repos[branch_key]["pinned_ref"]
                ref = res["pinned_ref"]
                if kind == "raw_file":
                    base = res["upstream_repo"].removesuffix(".git")
                    res["url"] = f"{base.replace('https://github.com/', 'https://raw.githubusercontent.com/')}/{ref}/{res['upstream_path']}"
                elif kind == "optional_kernel_tarball":
                    res["url"] = f"https://codeload.github.com/orangepi-xunlong/linux-orangepi/tar.gz/{ref}"
                elif kind == "git_sparse_ref":
                    res["cache_dir"] = f".cache/upstream/rockchip-kernel-{res['upstream_branch'].replace('/', '-')}"
                    cache_p = repo_root / res["cache_dir"]
                    if cache_p.exists():
                        shutil.rmtree(cache_p)

        if kind == "raw_file":
            dest = repo_root / res["local_cache"]
            expected = None if args.latest or args.force else res.get("sha256")
            if not args.force and not args.latest and dest.is_file() and expected and sha256_file(dest) == expected:
                print(f"  [cache hit] {res['local_cache']} (sha256 ok)")
                digest = expected
            else:
                print(f"  [download] {res['url']}")
                digest = http_download(opener, res["url"], dest, retries=args.retries, expected_sha256=expected)
            actual_sha = sha256_file(dest)
            if not args.latest and res.get("sha256") and actual_sha != res["sha256"]:
                raise RuntimeError(f"{res['id']}: sha256 mismatch {actual_sha} != {res['sha256']}")
            size = dest.stat().st_size
            if args.latest:
                res["sha256"] = actual_sha
                res["size_bytes"] = size
            elif res.get("size_bytes") and size != res["size_bytes"]:
                raise RuntimeError(f"{res['id']}: size mismatch {size} != {res['size_bytes']}")
            results["resources"][res["id"]] = {"path": res["local_cache"], "sha256": actual_sha, "size_bytes": size}

        elif kind == "git_sparse_ref":
            cdir = repo_root / res["cache_dir"]
            meta = fetch_git_sparse(cdir, res["upstream_repo"], res["pinned_ref"], res["upstream_branch"],
                                    res["sparse_paths"], proxy, force=args.force or args.latest)
            results["resources"][res["id"]] = {"cache_dir": res["cache_dir"], "resolved_commit": meta["resolved_commit"]}

        elif kind == "optional_kernel_tarball":
            dest = repo_root / res["local_cache"]
            sidecar = dest.with_suffix(dest.suffix + ".meta.json")
            target_ref = args.kernel_ref.strip() or res["pinned_ref"]
            url = f"https://codeload.github.com/orangepi-xunlong/linux-orangepi/tar.gz/{target_ref}"
            strict_sha = None
            if not args.latest and not args.kernel_ref and res.get("sha256"):
                strict_sha = res["sha256"]

            use_cache = False
            if not args.force and not args.latest and dest.is_file():
                try:
                    meta_s = json.loads(sidecar.read_text(encoding="utf-8")) if sidecar.exists() else {}
                    actual_h = sha256_file(dest)
                    if meta_s.get("ref") == target_ref and meta_s.get("sha256") == actual_h:
                        if strict_sha is None or actual_h == strict_sha:
                            use_cache = True
                except Exception:
                    use_cache = False

            if use_cache:
                print(f"  [cache hit] {res['local_cache']} @ {target_ref[:12]}")
            else:
                print(f"  [download] {url} (large, ~270 MB)")
                actual_h = http_download(opener, url, dest, retries=args.retries, timeout=900, expected_sha256=strict_sha)

            import tarfile
            with tarfile.open(dest, "r:gz") as tf:
                root_names = set()
                for i, m in enumerate(tf):
                    root_names.add(m.name.split("/")[0])
                    if i >= 50:
                        break
            if not root_names:
                raise RuntimeError(f"Downloaded tarball appears invalid: {dest}")
            actual_sha = sha256_file(dest)
            sidecar.write_text(json.dumps({"ref": target_ref, "sha256": actual_sha, "size_bytes": dest.stat().st_size}, indent=2) + "\n", encoding="utf-8")
            if args.latest:
                res["sha256"] = actual_sha
                res["size_bytes"] = dest.stat().st_size
                res["url"] = url
                res["pinned_ref"] = target_ref
            results["resources"][res["id"]] = {"path": res["local_cache"], "ref": target_ref, "sha256": actual_sha, "size_bytes": dest.stat().st_size}
        else:
            raise RuntimeError(f"Unsupported resource kind: {kind}")

    # Keep repo's LICENSES/LICENSE.rkbin in sync with fetched official rkbin LICENSE
    rkbin_lic_cache = repo_root / ".cache/upstream/rkbin/LICENSE"
    repo_rkbin_lic = repo_root / "LICENSES/LICENSE.rkbin"
    if rkbin_lic_cache.exists() and repo_rkbin_lic.exists():
        if rkbin_lic_cache.read_bytes() != repo_rkbin_lic.read_bytes():
            if args.latest:
                repo_rkbin_lic.write_bytes(rkbin_lic_cache.read_bytes())
                print("  Updated LICENSES/LICENSE.rkbin from fetched official rkbin LICENSE")
            else:
                raise RuntimeError("LICENSES/LICENSE.rkbin differs from fetched upstream rkbin LICENSE; run with --latest to sync")

    rknn_cache_lic = repo_root / ".cache/upstream/rknn-runtime/LICENSE"
    repo_rknn_lic = repo_root / "LICENSES/LICENSE.rknn-toolkit2"
    if rknn_cache_lic.is_file() and rknn_cache_lic.stat().st_size > 0:
        upstream_lic = rknn_cache_lic.read_bytes().replace(b"\r\n", b"\n")
        local_lic = repo_rknn_lic.read_bytes().replace(b"\r\n", b"\n") if repo_rknn_lic.exists() else None
        if local_lic != upstream_lic:
            if args.latest:
                repo_rknn_lic.write_bytes(rknn_cache_lic.read_bytes())
            else:
                raise RuntimeError("LICENSES/LICENSE.rknn-toolkit2 differs from fetched upstream license")

    if args.latest:
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"Updated {manifest_path}")

    report_dir = repo_root / ".cache/upstream"
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "fetch-report.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("=== All requested upstream resources fetched and verified ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
