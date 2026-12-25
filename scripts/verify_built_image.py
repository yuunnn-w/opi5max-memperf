#!/usr/bin/env python3
"""Read-only verification of a patched Orange Pi 5 Max .img.

Checks (pure Python, cross-platform, never modifies the image):
  - MBR partition table and rootfs partition offset
  - RKNS idbloader at sector 64 (0x8000): all embedded SHA256 hashes + DDR lp5 parameter values
  - U-Boot FIT at sector 16384: every embedded SHA256 hash, and BL31 segment bytes/load addresses
    matching the official Rockchip BL31 ELF exactly
  - Rootfs (when run as root on Linux via mount -o ro,noload,loop, unmounted in finally):
    kernel .config DMC/devfreq flags =y, board DTB containing rockchip,rk3588-dmc,
    and rockchip_dmc built-in/module present in /lib/modules.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import ddr_rkns  # noqa: E402
import fit_rk  # noqa: E402

REPO_ROOT_DEFAULT = SCRIPT_DIR.parent


def find_rootfs_offset(image_path: Path) -> tuple[int, str]:
    with open(image_path, "rb") as f:
        mbr = f.read(512)
        if mbr[510:512] != b"\x55\xaa":
            raise RuntimeError("Invalid MBR signature 0x55AA")
        candidates = []
        for i in range(4):
            e = mbr[446 + 16 * i:446 + 16 * (i + 1)]
            ptype = e[4]
            lba, cnt = struct.unpack_from("<II", e, 8)
            if ptype != 0 and lba > 32768 and cnt > 0:
                candidates.append((lba * 512, cnt * 512, f"mbr_part{i}_type_{ptype:#x}"))
        if candidates:
            candidates.sort(key=lambda x: x[0])
            return candidates[0][0], candidates[0][2]
        f.seek(512)
        gpt = f.read(512)
        if gpt[:8] == b"EFI PART":
            part_lba = struct.unpack_from("<Q", gpt, 72)[0]
            num, esz = struct.unpack_from("<II", gpt, 80)
            f.seek(part_lba * 512)
            ents = f.read(num * esz)
            for i in range(num):
                e = ents[i * esz:(i + 1) * esz]
                if any(e[:16]):
                    first_lba, last_lba = struct.unpack_from("<QQ", e, 32)
                    if first_lba * 512 > 16384 * 512:
                        return first_lba * 512, f"gpt_part{i}"
    raise RuntimeError("No rootfs partition found in MBR or GPT")


@contextlib.contextmanager
def mounted_ro(image_path: Path, offset: int):
    if os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() != 0:
        raise RuntimeError("Loop mounting requires root on Linux")
    mnt = tempfile.mkdtemp(prefix="opi5_verify_mnt_")
    mounted = False
    try:
        subprocess.run(["mount", "-o", f"ro,noload,loop,offset={offset}", str(image_path), mnt], check=True)
        mounted = True
        yield Path(mnt)
    finally:
        if mounted:
            subprocess.run(["umount", mnt], check=False)
        shutil.rmtree(mnt, ignore_errors=True)


def verify_rootfs(image_path: Path, rootfs_offset: int, npu_driver: str = "official") -> dict:
    res = {}
    with mounted_ro(image_path, rootfs_offset) as mnt:
        boot = mnt / "boot"
        cfg_files = sorted(boot.glob("config-*"))
        wanted_cfg = {
            "CONFIG_ARM_ROCKCHIP_DMC_DEVFREQ": "y",
            "CONFIG_DEVFREQ_GOV_PERFORMANCE": "y",
            "CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND": "y",
        }
        cfg_hits = []
        cfg_vals_by_file = {}
        for cf in cfg_files:
            vals = {}
            for line in cf.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("CONFIG_") and "=" in line:
                    k, v = line.split("=", 1)
                    vals[k] = v
                elif line.startswith("# CONFIG_") and line.endswith(" is not set"):
                    k = line[2:].split(" ", 1)[0]
                    vals[k] = "n"
            if all(vals.get(k) == v for k, v in wanted_cfg.items()):
                cfg_hits.append(cf.name)
            cfg_vals_by_file[cf.name] = vals
        res["kernel_config_files_checked"] = [f.name for f in cfg_files]
        res["kernel_config_dmc_pass"] = bool(cfg_hits)
        res["kernel_config_dmc_matching"] = cfg_hits

        dtbs = sorted(boot.rglob("rk3588-orangepi-5-max.dtb"))
        dtb_hits = []
        for dtb in dtbs:
            raw = dtb.read_bytes()
            if b"rockchip,rk3588-dmc" in raw:
                dtb_hits.append(str(dtb.relative_to(mnt)))
        res["dtb_files_found"] = [str(d.relative_to(mnt)) for d in dtbs]
        res["dtb_dmc_pass"] = bool(dtb_hits)
        res["dtb_dmc_matching"] = dtb_hits

        builtin_hits = []
        mod_ko_hits = []
        for moddir in sorted((mnt / "lib" / "modules").iterdir()) if (mnt / "lib" / "modules").is_dir() else []:
            if not moddir.is_dir():
                continue
            for mname in ("modules.builtin", "modules.order"):
                mf = moddir / mname
                if mf.is_file():
                    txt = mf.read_text(encoding="utf-8", errors="ignore")
                    if "rockchip_dmc" in txt:
                        builtin_hits.append(f"{moddir.name}/{mname}")
            for ko in moddir.rglob("rockchip_dmc.ko*"):
                mod_ko_hits.append(str(ko.relative_to(mnt)))
        res["dmc_builtin_or_module_files"] = builtin_hits + mod_ko_hits
        res["dmc_module_presence_pass"] = bool(builtin_hits or mod_ko_hits)

        npu_cfg_ok = False
        for cf_name in res["kernel_config_dmc_matching"]:
            vals = cfg_vals_by_file.get(cf_name, {})
            if npu_driver == "official":
                npu_cfg_ok |= (vals.get("CONFIG_ROCKCHIP_RKNPU") in ("m", "y") and vals.get("CONFIG_DRM_ACCEL_ROCKET") in (None, "n"))
            else:
                npu_cfg_ok |= (vals.get("CONFIG_DRM_ACCEL_ROCKET") in ("m", "y") and vals.get("CONFIG_ROCKCHIP_RKNPU") not in ("m", "y"))
        res["npu_kernel_config_pass"] = bool(npu_cfg_ok)

        dtb_npu_str = False
        dtb_rocket_str = False
        for rel in res["dtb_dmc_matching"]:
            raw = (mnt / rel).read_bytes()
            if b"rockchip,rk3588-rknpu" in raw:
                dtb_npu_str = True
            if b"rockchip,rk3588-rknn-core" in raw:
                dtb_rocket_str = True
        rknpu_ko_hits = []
        rocket_ko_hits = []
        for moddir in sorted((mnt / "lib" / "modules").iterdir()) if (mnt / "lib" / "modules").is_dir() else []:
            if not moddir.is_dir():
                continue
            for ko in moddir.rglob("rknpu.ko*"):
                rknpu_ko_hits.append(str(ko.relative_to(mnt)))
            for ko in moddir.rglob("rocket.ko*"):
                rocket_ko_hits.append(str(ko.relative_to(mnt)))
        runtime_so = (mnt / "usr/lib/librknnrt.so").is_file() or (mnt / "lib/librknnrt.so").is_file()
        res["npu_driver_mode"] = npu_driver
        res["npu_rknpu_ko_files"] = rknpu_ko_hits
        res["npu_rocket_ko_files"] = rocket_ko_hits
        res["npu_librknnrt_so_present"] = bool(runtime_so)
        if npu_driver == "official":
            res["npu_dtb_pass"] = dtb_npu_str
            res["npu_module_pass"] = bool(rknpu_ko_hits)
            res["npu_runtime_pass"] = bool(runtime_so)
        else:
            res["npu_dtb_pass"] = dtb_rocket_str
            res["npu_module_pass"] = bool(rocket_ko_hits) and not rknpu_ko_hits
            res["npu_runtime_pass"] = True
        res["npu_pass"] = bool(res["npu_kernel_config_pass"] and res["npu_dtb_pass"] and res["npu_module_pass"] and res["npu_runtime_pass"])

    res["pass"] = bool(res["kernel_config_dmc_pass"] and res["dtb_dmc_pass"] and res["dmc_module_presence_pass"] and res.get("npu_pass", False))
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image", help="Path to .img to verify (read-only)")
    ap.add_argument("--ddr-expected", type=int, default=2750, help="Expected lp5_freq MHz (0 = only print, do not assert)")
    ap.add_argument("--params-file", default=str(REPO_ROOT_DEFAULT / "config/ddr-2750.params"), help="Expected DDR param key=value file")
    ap.add_argument("--bl31-elf", default=str(REPO_ROOT_DEFAULT / ".cache/upstream/rkbin/rk3588_bl31_v1.56.elf"))
    ap.add_argument("--skip-bl31-check", action="store_true")
    ap.add_argument("--skip-rootfs-check", action="store_true")
    ap.add_argument("--report-json", default=None)
    ap.add_argument("--npu-driver", default="official", choices=["official", "mainline"], help="Expected NPU driver in built image (default official)")
    args = ap.parse_args()

    img = Path(args.image).resolve()
    if not img.is_file():
        raise FileNotFoundError(str(img))

    failures = []
    report = {"image": str(img), "image_size_bytes": img.stat().st_size}

    print("=== 1) MBR + RKNS idbloader + DDR parameters ===")
    rootfs_offset, part_desc = find_rootfs_offset(img)
    report["rootfs_offset"] = rootfs_offset
    report["rootfs_partition"] = part_desc
    print(f"  rootfs partition: {part_desc} at byte offset {rootfs_offset} ({rootfs_offset / 1024 / 1024:.1f} MiB)")

    idb, idb_entries = ddr_rkns.read_idb_from_image(str(img))
    info = ddr_rkns.find_lp5_info(idb, idb_entries)
    ddr_params = {k: info[k] for k in ("lp5_freq", "f1", "f2", "f3")}
    report["ddr_lp5"] = ddr_params
    print(f"  RKNS hashes valid; LPDDR5: lp5_freq={info['lp5_freq']}, f1={info['f1']}, f2={info['f2']}, f3={info['f3']}")

    if args.ddr_expected:
        expected_map = {"lp5_freq": int(args.ddr_expected)}
        for line in Path(args.params_file).read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                if k.strip() != "lp5_freq":
                    expected_map[k.strip()] = int(v.strip())
        mapping = {"lp5_freq": "lp5_freq", "lp5_f1_freq_mhz": "f1", "lp5_f2_freq_mhz": "f2", "lp5_f3_freq_mhz": "f3"}
        for pk, rk in mapping.items():
            if pk in expected_map and ddr_params[rk] != expected_map[pk]:
                failures.append(f"DDR param {pk}: image={ddr_params[rk]} expected={expected_map[pk]}")

    print("=== 2) U-Boot FIT and BL31 ELF segment match ===")
    fit_off = fit_rk.find_fit_offset(str(img))
    fit_bytes = fit_rk.extract_fit_region(str(img), fit_off)
    meta = fit_rk.parse_fit_images(fit_bytes)
    fit_images = meta["images"]
    report["fit_offset"] = fit_off
    report["fit_images"] = {k: {"size": v["size"], "load": v["load"], "hash_ok": v["hash_verified"]} for k, v in fit_images.items()}
    print(f"  FIT at offset {fit_off} (sector {fit_off // 512}), images: {sorted(fit_images)} (all embedded sha256 verified)")

    if not args.skip_bl31_check:
        elf_bytes = Path(args.bl31_elf).resolve().read_bytes()
        entry, segs = fit_rk.elf_load_segments(elf_bytes)
        matched = []
        for paddr, data in segs:
            found = None
            for name, im in fit_images.items():
                if im["load"] == paddr and im["data"] == data:
                    found = name
                    break
            if found is None:
                failures.append(f"BL31 ELF segment at load={paddr:#x} ({len(data)} bytes) NOT found byte-identical in FIT")
            else:
                matched.append({"node": found, "load": paddr, "size": len(data)})
        report["bl31_segments_matched"] = matched
        print(f"  BL31 ELF PT_LOAD segments matched byte-for-byte in FIT: {len(matched)}/{len(segs)} (entry {entry:#x})")

    print("=== 3) Rootfs kernel config / DTB / modules ===")
    can_loop = (os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0 and shutil.which("mount") and shutil.which("umount"))
    if args.skip_rootfs_check:
        report["rootfs"] = {"skipped": "flag"}
        print("  [skip] --skip-rootfs-check")
    elif not can_loop:
        report["rootfs"] = {"skipped": "requires root on Linux for loop read-only mount"}
        print("  [skip] rootfs loop mount requires root on Linux (re-run with sudo/root to enable rootfs checks)")
    else:
        rres = verify_rootfs(img, rootfs_offset, args.npu_driver)
        report["rootfs"] = rres
        print(f"  kernel config DMC flags OK: {rres['kernel_config_dmc_pass']} {rres['kernel_config_dmc_matching']}")
        print(f"  DTB rockchip,rk3588-dmc OK: {rres['dtb_dmc_pass']} {rres['dtb_dmc_matching']}")
        print(f"  rockchip_dmc in modules: {rres['dmc_module_presence_pass']} ({rres['dmc_builtin_or_module_files'][:3]})")
        if not rres["pass"]:
            failures.append("Rootfs checks failed (config / DTB / rockchip_dmc module)")

    report["failures"] = failures
    report["pass"] = not failures
    if args.report_json:
        Path(args.report_json).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if failures:
        print("\n=== verify_built_image FAILED ===", file=sys.stderr)
        for f in failures:
            print("  - " + f, file=sys.stderr)
        return 1
    print("\n=== verify_built_image PASS ===")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"\n=== verify_built_image ERROR: {exc} ===", file=sys.stderr)
        sys.exit(2)
