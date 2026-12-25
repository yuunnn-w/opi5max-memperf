#!/usr/bin/env bash
# Canonical opi5max-memperf full-image build entry point (Linux, run as root).
# Used both by local Linux/WSL builds and by .github/workflows/build-image.yml on GitHub Actions.
#
# What it does:
#   1. Fetches & SHA256-verifies official resources from upstream (Rockchip rkbin + Rockchip kernel develop-6.1)
#   2. Cross-checks our DMC driver's SMC protocol constants and share_params ABI against Rockchip's official source
#   3. Fetches upstream orangepi-xunlong/orangepi-build (branch next by default, or pinned commit)
#   4. Installs our overlay via native userpatches/ (zero tracked file modifications) + checks protocol again
#   5. Runs upstream ./build.sh non-interactively (kernel source pulled by orangepi-build itself from linux-orangepi)
#   6. Post-patches LPDDR5 parameters to official DDR 2750 tier via Rockchip's ddrbin_tool.py + RKNS SHA256 rehash
#   7. Verifies RKNS, FIT hashes, BL31 ELF segment match, and rootfs config/DTB/modules (read-only loop mount)
#   8. Writes .img, .img.sha256, and provenance.json into --dist-dir
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

REPO_ROOT="${DEFAULT_REPO_ROOT}"
WORK_DIR="/var/tmp/opi5max-memperf-work"
DIST_DIR=""
OB_REF="next"
RELEASE="resolute"
IMAGE_VARIANT="desktop"
BUILD_OPT="image"
DDR_MODE="2750"
NPU_DRIVER="official"
PIN_UPSTREAM="no"
PROXY=""
CLEAN_OB="no"
KERNEL_CONFIG="linux-rockchip-rk3588-next"
KERNEL_PATCH_DIR="rockchip-rk3588-next"

usage() {
  cat <<EOF
Usage: sudo bash scripts/build_upstream.sh [options]
  --repo-root PATH         Project root containing patches/, config/, overlay/, scripts/, manifest.json
  --work-dir PATH          Working directory for orangepi-build clone & build (native ext4, NO spaces).
                           Default: /var/tmp/opi5max-memperf-work (override on CI if needed)
  --dist-dir PATH          Output directory for final .img / .sha256 / provenance.json (default: <repo-root>/dist)
  --ob-ref REF             orangepi-build branch or commit SHA (default: next)
  --release NAME           resolute | trixie (default: resolute)
  --image-variant NAME     desktop | server | minimal (default: desktop)
  --build-opt MODE         image (full image, default) | rootfs (build rootfs .tar.lz4 cache only and exit 0)
  --ddr MODE               2750 (official highest LPDDR5 profile, default) | stock
  --npu-driver NAME        official (Rockchip vendor RKNPU driver + RKNN runtime, default) | mainline (open-source Rocket NPU driver)
  --pin-upstream yes|no    yes = also pin kernel source to manifest orangepi_kernel.pinned_ref (default: no = track branch HEAD)
  --proxy URL              Optional HTTP(S) proxy for upstream fetches (default: empty = direct)
  --clean yes|no           yes = remove existing orangepi-build checkout in work-dir first (default: no)
  --kernel-config NAME     Upstream kernel config basename without .config (default: linux-rockchip-rk3588-next)
  --kernel-patch-dir NAME  KERNELPATCHDIR name under userpatches/kernel/ (default: rockchip-rk3588-next)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo-root) REPO_ROOT="$2"; shift 2 ;;
    --work-dir) WORK_DIR="$2"; shift 2 ;;
    --dist-dir) DIST_DIR="$2"; shift 2 ;;
    --ob-ref) OB_REF="$2"; shift 2 ;;
    --release) RELEASE="$2"; shift 2 ;;
    --image-variant) IMAGE_VARIANT="$2"; shift 2 ;;
    --build-opt) BUILD_OPT="$2"; shift 2 ;;
    --ddr) DDR_MODE="$2"; shift 2 ;;
    --npu-driver) NPU_DRIVER="$2"; shift 2 ;;
    --pin-upstream) PIN_UPSTREAM="$2"; shift 2 ;;
    --proxy) PROXY="$2"; shift 2 ;;
    --clean) CLEAN_OB="$2"; shift 2 ;;
    --kernel-config) KERNEL_CONFIG="$2"; shift 2 ;;
    --kernel-patch-dir) KERNEL_PATCH_DIR="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

REPO_ROOT="$(realpath -m "${REPO_ROOT}")"
WORK_DIR="$(realpath -m "${WORK_DIR}")"
if [[ -z "${DIST_DIR}" ]]; then
  DIST_DIR="${REPO_ROOT}/dist"
fi
DIST_DIR="$(realpath -m "${DIST_DIR}")"

if [[ "$(uname -s)" != "Linux" ]]; then
  echo "build_upstream.sh must run inside Linux (native Linux or WSL2 Ubuntu). Use scripts/build.py from Windows." >&2
  exit 1
fi
if [[ "${EUID}" -ne 0 ]]; then
  echo "orangepi-build requires root (loop mounts, chroot, debootstrap). Re-run with sudo/root." >&2
  exit 1
fi
for p in "${REPO_ROOT}" "${WORK_DIR}" "${DIST_DIR}"; do
  if [[ "${p}" =~ [[:space:]] ]]; then
    echo "Path contains whitespace (upstream build.sh also forbids this): ${p}" >&2
    exit 1
  fi
done
if [[ "${NPU_DRIVER}" != "official" && "${NPU_DRIVER}" != "mainline" ]]; then
  echo "Invalid --npu-driver value: ${NPU_DRIVER} (expected official or mainline)" >&2
  exit 2
fi
if [[ "${BUILD_OPT}" != "image" && "${BUILD_OPT}" != "rootfs" ]]; then
  echo "Invalid --build-opt value: ${BUILD_OPT} (expected image or rootfs)" >&2
  exit 2
fi
if [[ "${WORK_DIR}" == /mnt/* ]]; then
  echo "WARNING: WORK_DIR=${WORK_DIR} is on DrvFS (/mnt/...). Kernel/rootfs builds on DrvFS are very slow and can fail on chown/mknod/chroot." >&2
  echo "         Use WSL native ext4 path like /root/opi5memperf-work or /var/tmp/opi5max-memperf-work instead." >&2
fi

export DEBIAN_FRONTEND=noninteractive
export TZ=Etc/UTC
export CCACHE_DIR="${CCACHE_DIR:-/var/tmp/opi5max-memperf-ccache}"
mkdir -p "${CCACHE_DIR}"
if command -v ccache >/dev/null 2>&1; then
  ccache -d "${CCACHE_DIR}" -M 3G >/dev/null 2>&1 || true
fi
if [[ -n "${PROXY}" ]]; then
  export http_proxy="${PROXY}" https_proxy="${PROXY}" HTTP_PROXY="${PROXY}" HTTPS_PROXY="${PROXY}"
fi

for tool in git python3 curl make gcc patch; do
  if ! command -v "${tool}" >/dev/null 2>&1; then
    echo "Missing required host tool: ${tool}. Install git, python3, curl, build-essential, patch, patchutils first." >&2
    exit 1
  fi
done

mkdir -p "${WORK_DIR}" "${DIST_DIR}"
cd "${REPO_ROOT}"

echo "=== [1/7] Fetch and verify Rockchip upstream resources ==="
FETCH_ARGS=()
if [[ -n "${PROXY}" ]]; then
  FETCH_ARGS+=(--proxy "${PROXY}")
fi
python3 scripts/fetch_upstreams.py --npu-driver "${NPU_DRIVER}" "${FETCH_ARGS[@]}"
python3 scripts/verify_resources.py --npu-driver "${NPU_DRIVER}"

echo "=== [2/7] Cross-check SMC protocol & share_params ABI against Rockchip official kernel source ==="
python3 scripts/check_protocol_against_rockchip.py --report-json "${DIST_DIR}/protocol_check.json"

echo "=== [3/7] Fetch upstream orangepi-build (${OB_REF}) ==="
if [[ "${PIN_UPSTREAM}" == "yes" ]]; then
  OB_PINNED="$(python3 -c "import json; print(json.load(open('manifest.json'))['upstream_repos']['orangepi_build']['pinned_ref'])")"
  OB_REF="${OB_PINNED}"
  echo "Pinning orangepi-build to manifest commit: ${OB_REF}"
fi

OB_DIR="${WORK_DIR}/orangepi-build"
if [[ "${CLEAN_OB}" == "yes" && -d "${OB_DIR}" ]]; then
  rm -rf "${OB_DIR}"
fi
if [[ ! -d "${OB_DIR}/.git" ]]; then
  rm -rf "${OB_DIR}"
  mkdir -p "${OB_DIR}"
  git -C "${OB_DIR}" init -q
  git -C "${OB_DIR}" remote add origin https://github.com/orangepi-xunlong/orangepi-build.git
fi
git -C "${OB_DIR}" fetch --depth 1 origin "${OB_REF}"
git -C "${OB_DIR}" checkout -q -B memperf-build FETCH_HEAD
OB_HEAD="$(git -C "${OB_DIR}" rev-parse HEAD)"
echo "orangepi-build resolved HEAD: ${OB_HEAD}"

echo "=== [4/7] Apply userpatches overlay (zero tracked modifications) ==="
APPLY_ARGS=(
  --orangepi-build-dir "${OB_DIR}"
  --repo-root "${REPO_ROOT}"
  --kernel-config "${KERNEL_CONFIG}"
  --kernel-patch-dir "${KERNEL_PATCH_DIR}"
  --release "${RELEASE}"
  --image-variant "${IMAGE_VARIANT}"
)
if [[ "${PIN_UPSTREAM}" == "yes" ]]; then
  K_COMMIT="$(python3 -c "import json; print(json.load(open('manifest.json'))['upstream_repos']['orangepi_kernel']['pinned_ref'])")"
  APPLY_ARGS+=(--kernel-commit "${K_COMMIT}")
fi
APPLY_ARGS+=(--npu-driver "${NPU_DRIVER}")
python3 scripts/apply_overlay.py "${APPLY_ARGS[@]}"

echo "=== [5/7] Run upstream ./build.sh (non-interactive) ==="
BUILD_DESKTOP="no"
BUILD_MINIMAL="no"
if [[ "${IMAGE_VARIANT}" == "desktop" ]]; then
  BUILD_DESKTOP="yes"
elif [[ "${IMAGE_VARIANT}" == "minimal" ]]; then
  BUILD_MINIMAL="yes"
fi

BUILD_OPT_ARGS=("BUILD_OPT=${BUILD_OPT}")
if [[ "${BUILD_OPT}" == "rootfs" ]]; then
  BUILD_OPT_ARGS+=("ROOT_FS_CREATE_ONLY=yes")
fi

MARKER="${WORK_DIR}/.build_start_$(date +%s)"
touch "${MARKER}"
BUILD_LOG="${DIST_DIR}/orangepi-build.log"
START_TS=$(date -u +%Y-%m-%dT%H:%M:%SZ)

(
  cd "${OB_DIR}"
  ./build.sh \
    "CONFIG=userpatches/config-default.conf" \
    "USERPATCHES_PATH=${OB_DIR}/userpatches" \
    "BOARD=orangepi5max" \
    "BRANCH=next" \
    "${BUILD_OPT_ARGS[@]}" \
    "RELEASE=${RELEASE}" \
    "DEST_LANG=en_US.UTF-8" \
    "BUILD_DESKTOP=${BUILD_DESKTOP}" \
    "BUILD_MINIMAL=${BUILD_MINIMAL}" \
    "KERNEL_CONFIGURE=no" \
    "KERNEL_KEEP_CONFIG=no" \
    "EXIT_PATCHING_ERROR=yes" \
    "COMPRESS_OUTPUTIMAGE=no" \
    "NO_APT_CACHER=yes" \
    "GITEE_SERVER=no" \
    "DESKTOP_ENVIRONMENT=gnome" \
    "DESKTOP_ENVIRONMENT_CONFIG_NAME=config_base" \
    "DESKTOP_APPGROUPS_SELECTED=" \
    "USE_CCACHE=yes"
) 2>&1 | tee "${BUILD_LOG}"

if [[ "${BUILD_OPT}" == "rootfs" ]]; then
  echo "=== Rootfs cache stage finished cleanly (BUILD_OPT=rootfs, ROOT_FS_CREATE_ONLY=yes) ==="
  ls -lh "${OB_DIR}/external/cache/rootfs/"
  exit 0
fi

echo "=== [6/7] Locate produced .img and apply BL31 FIT + DDR post-processing ==="
mapfile -t IMG_CANDIDATES < <(find "${OB_DIR}" -type f -name "*.img" -path "*/output/images/*" -newer "${MARKER}" ! -name "*_memperf*" | sort)
if [[ "${#IMG_CANDIDATES[@]}" -eq 0 ]]; then
  echo "ERROR: No built .img found under ${OB_DIR}/output/images newer than build start marker." >&2
  exit 1
fi
BUILT_IMG="${IMG_CANDIDATES[${#IMG_CANDIDATES[@]}-1]}"
BASE_NAME="$(basename "${BUILT_IMG}" .img)"
FINAL_IMG="${DIST_DIR}/${BASE_NAME}_memperf.img"

echo "Built image: ${BUILT_IMG}"
echo "Staging final image to: ${FINAL_IMG}"
rm -f "${FINAL_IMG}" "${FINAL_IMG}.sha256"
# Rename in place when on the same filesystem; otherwise copy with sparse awareness.
if ! mv "${BUILT_IMG}" "${FINAL_IMG}" 2>/dev/null; then
  cp --sparse=always "${BUILT_IMG}" "${FINAL_IMG}" || cp "${BUILT_IMG}" "${FINAL_IMG}"
fi
sync

BL31_REPORT="${DIST_DIR}/bl31_fit_report.json"
python3 scripts/patch_bl31_image.py "${FINAL_IMG}" --report-json "${BL31_REPORT}"

DDR_REPORT="${DIST_DIR}/ddr_patch_report.json"
VERIFY_REPORT="${DIST_DIR}/verify_report.json"
if [[ "${DDR_MODE}" == "2750" ]]; then
  python3 scripts/patch_ddr_image.py "${FINAL_IMG}" --report-json "${DDR_REPORT}"
  DDR_EXPECTED="2750"
elif [[ "${DDR_MODE}" == "stock" ]]; then
  python3 scripts/patch_ddr_image.py "${FINAL_IMG}" --stock --report-json "${DDR_REPORT}"
  DDR_EXPECTED="0"
else
  echo "Invalid --ddr value: ${DDR_MODE} (expected 2750 or stock)" >&2
  exit 2
fi

echo "=== [7/7] Verify final image (read-only) ==="
python3 scripts/verify_built_image.py "${FINAL_IMG}" --ddr-expected "${DDR_EXPECTED}" --npu-driver "${NPU_DRIVER}" --report-json "${VERIFY_REPORT}"

END_TS=$(date -u +%Y-%m-%dT%H:%M:%SZ)
export FINAL_IMG OB_HEAD OB_REF START_TS END_TS KERNEL_CONFIG KERNEL_PATCH_DIR DDR_MODE NPU_DRIVER PIN_UPSTREAM RELEASE IMAGE_VARIANT REPO_ROOT OB_DIR
python3 - <<'PY'
import hashlib, json, os, subprocess
from pathlib import Path

repo_root = Path(os.environ["REPO_ROOT"])
ob_dir = Path(os.environ["OB_DIR"])
final_img = Path(os.environ["FINAL_IMG"])
manifest = json.loads((repo_root / "manifest.json").read_text(encoding="utf-8"))

def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

kernel_git_repos = []
for git_dir in ob_dir.rglob(".git"):
    if not git_dir.is_dir():
        continue
    repo_dir = git_dir.parent
    try:
        url = subprocess.check_output(["git", "-C", str(repo_dir), "config", "--get", "remote.origin.url"], text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        continue
    if "linux-orangepi" in url or "rockchip" in url and "kernel" in url:
        head = subprocess.check_output(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True).strip()
        branch = subprocess.check_output(["git", "-C", str(repo_dir), "rev-parse", "--abbrev-ref", "HEAD"], text=True).strip()
        kernel_git_repos.append({"dir": str(repo_dir), "remote": url, "head": head, "branch": branch})

ddr_report = json.loads(Path(str(final_img.parent / "ddr_patch_report.json")).read_text(encoding="utf-8"))
verify_report = json.loads(Path(str(final_img.parent / "verify_report.json")).read_text(encoding="utf-8"))
proto_report = json.loads(Path(str(final_img.parent / "protocol_check.json")).read_text(encoding="utf-8"))

prov = {
    "project": "opi5max-memperf",
    "build_started_utc": os.environ["START_TS"],
    "build_finished_utc": os.environ["END_TS"],
    "orangepi_build": {
        "repo": "https://github.com/orangepi-xunlong/orangepi-build",
        "requested_ref": os.environ["OB_REF"],
        "resolved_head": os.environ["OB_HEAD"],
    },
    "kernel_source": {
        "tracking_mode": "pinned_commit" if os.environ["PIN_UPSTREAM"] == "yes" else "branch_head",
        "upstream_repo": manifest["upstream_repos"]["orangepi_kernel"]["repo"],
        "upstream_branch": manifest["upstream_repos"]["orangepi_kernel"]["branch"],
        "manifest_pinned_ref": manifest["upstream_repos"]["orangepi_kernel"]["pinned_ref"],
        "git_checkouts_observed_during_build": kernel_git_repos,
    },
    "rockchip_upstream": {
        "rkbin_repo": manifest["upstream_repos"]["rockchip_rkbin"]["repo"],
        "rkbin_ref": manifest["upstream_repos"]["rockchip_rkbin"]["pinned_ref"],
        "bl31_elf_sha256": next(r["sha256"] for r in manifest["resources"] if r["id"] == "bl31-rockchip-v1.56"),
        "ddrbin_tool_sha256": next(r["sha256"] for r in manifest["resources"] if r["id"] == "ddrbin-tool"),
        "rockchip_kernel_repo": manifest["upstream_repos"]["rockchip_kernel"]["repo"],
        "rockchip_kernel_branch": manifest["upstream_repos"]["rockchip_kernel"]["branch"],
        "rockchip_kernel_ref": manifest["upstream_repos"]["rockchip_kernel"]["pinned_ref"],
    },
    "patch_hashes": {
        str(p.relative_to(repo_root)).replace(chr(92), "/"): sha256_file(p)
        for d in ([repo_root / "patches/kernel", repo_root / "patches/npu-official"] if os.environ["NPU_DRIVER"] == "official" else [repo_root / "patches/kernel"])
        for p in sorted(d.glob("*.patch"))
    },
    "config_hashes": {
        "config/kernel.fragment": sha256_file(repo_root / "config/kernel.fragment"),
        "config/npu-official.fragment": sha256_file(repo_root / "config/npu-official.fragment"),
        "config/npu-mainline.fragment": sha256_file(repo_root / "config/npu-mainline.fragment"),
        "config/ddr-2750.params": sha256_file(repo_root / "config/ddr-2750.params"),
    },
    "options": {
        "release": os.environ["RELEASE"],
        "image_variant": os.environ["IMAGE_VARIANT"],
        "ddr_mode": os.environ["DDR_MODE"],
        "npu_driver": os.environ["NPU_DRIVER"],
        "kernel_config": os.environ["KERNEL_CONFIG"],
        "kernel_patch_dir": os.environ["KERNEL_PATCH_DIR"],
    },
    "outputs": {
        "image_name": final_img.name,
        "image_size_bytes": final_img.stat().st_size,
        "image_sha256": verify_report.get("image_sha256") or ddr_report["sha256"],
        "ddr_before": ddr_report["before"],
        "ddr_after": ddr_report["after"],
        "protocol_check_pass": proto_report["pass"],
        "verify_image_pass": verify_report["pass"],
    },
}
out_path = final_img.parent / "provenance.json"
out_path.write_text(json.dumps(prov, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"Wrote provenance: {out_path}")
PY

echo ""
echo "=== BUILD COMPLETE ==="
echo "Image:     ${FINAL_IMG}"
echo "SHA256:    ${FINAL_IMG}.sha256"
echo "Provenance: ${DIST_DIR}/provenance.json"
