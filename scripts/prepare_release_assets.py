#!/usr/bin/env python3
"""Prepare GitHub Release assets from a built dist/ directory.

- Compresses <name>_memperf.img with xz -T0 -2 into <name>_memperf.img.xz
- Splits the .xz into 1.9 GB parts if it exceeds GitHub Releases' 2 GiB per-asset limit
- Writes SHA256SUMS.txt (uploaded assets + raw .img), provenance.json, and RELEASE_NOTES.md
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

LIMIT_BYTES = 1_900_000_000  # 1.9 GB decimal < 2 GiB (2,147,483,648 bytes)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dist-dir", default="dist")
    ap.add_argument("--out-dir", default="release_assets")
    ap.add_argument("--no-compress", action="store_true", help="Skip xz recompression if .xz already exists (testing/resume only)")
    args = ap.parse_args()

    dist = Path(args.dist_dir)
    imgs = sorted(dist.glob("*_memperf.img"))
    if len(imgs) != 1:
        raise SystemExit(f"Expected exactly one *_memperf.img in {dist}, got {imgs}")
    img = imgs[0]
    prov = json.loads((dist / "provenance.json").read_text(encoding="utf-8"))

    assets = Path(args.out_dir)
    if assets.exists():
        shutil.rmtree(assets)
    assets.mkdir(parents=True)

    xz_name = img.name + ".xz"
    xz_path = assets / xz_name
    print(f"Compressing {img} -> {xz_path} (xz -T0 -2) ...", flush=True)
    with open(xz_path, "wb") as out_f:
        subprocess.run(["xz", "-T0", "-2", "-c", str(img)], check=True, stdout=out_f)
    subprocess.run(["sync"])

    raw_digest = sha256_file(img)
    size = xz_path.stat().st_size
    uploaded_parts = []
    if size > LIMIT_BYTES:
        print(f"{xz_name} is {size} bytes (> {LIMIT_BYTES}); splitting into parts")
        part_prefix = f"{xz_name}.part-"
        idx = 1
        with open(xz_path, "rb") as f:
            while True:
                chunk = f.read(LIMIT_BYTES)
                if not chunk:
                    break
                p = assets / f"{part_prefix}{idx:04d}"
                with open(p, "wb") as out_p:
                    out_p.write(chunk)
                uploaded_parts.append(p.name)
                idx += 1
        xz_path.unlink()
        (assets / "PARTS.txt").write_text("\n".join(uploaded_parts) + "\n", encoding="utf-8")
    else:
        uploaded_parts.append(xz_name)

    # SHA256SUMS.txt lists ONLY the uploaded archive assets so `sha256sum -c SHA256SUMS.txt` works right after download.
    asset_hash_lines = [f"{sha256_file(assets / name)}  {name}" for name in uploaded_parts]
    (assets / "SHA256SUMS.txt").write_text("\n".join(asset_hash_lines) + "\n", encoding="utf-8")
    (assets / "raw_image_sha256.txt").write_text(f"{raw_digest}  {img.name}\n", encoding="utf-8")

    (assets / "provenance.json").write_text(json.dumps(prov, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if len(uploaded_parts) > 1:
        reassemble = f"LC_ALL=C cat {img.name}.xz.part-* > {img.name}.xz\n   xz -d {img.name}.xz"
    else:
        reassemble = f"xz -d {img.name}.xz"

    ddr_mode = prov.get("options", {}).get("ddr_mode", "2750")
    ddr_desc = "Rockchip official LPDDR5 2750 parameter profile" if ddr_mode == "2750" else "upstream default DDR parameters"

    notes = f"""## opi5max-memperf Orange Pi 5 Max image

Built automatically from upstream `orangepi-xunlong/orangepi-build` with native `userpatches` overlay and Rockchip official BL31 ({ddr_desc}).

- Image variant: `{prov.get('options', {}).get('image_variant', 'desktop')}`
- Ubuntu release: `{prov.get('options', {}).get('release', 'resolute')}`
- NPU driver: `{prov.get('options', {}).get('npu_driver', 'official')}`

- Upstream `orangepi-build` commit: `{prov['orangepi_build']['resolved_head']}`
- Kernel tracking: `{prov['kernel_source']['tracking_mode']}` (branch `{prov['kernel_source']['upstream_branch']}`, manifest pinned ref `{prov['kernel_source']['manifest_pinned_ref'][:12]}`)
- Rockchip `rkbin` ref: `{prov['rockchip_upstream']['rkbin_ref'][:12]}` (BL31 sha256 `{prov['rockchip_upstream']['bl31_elf_sha256'][:16]}...`)
- DDR LPDDR5 parameters: before `{prov['outputs']['ddr_before']}` -> after `{prov['outputs']['ddr_after']}`
- Raw `.img` SHA256: `{raw_digest}`
- Image size (uncompressed): {prov['outputs']['image_size_bytes']} bytes
- Protocol cross-check vs Rockchip develop-6.1: **{'PASS' if prov['outputs']['protocol_check_pass'] else 'FAIL'}**
- Image static verification (RKNS / FIT / BL31 / rootfs config & DTB): **{'PASS' if prov['outputs']['verify_image_pass'] else 'FAIL'}**

### How to verify and flash

1. Download the image archive (`{xz_name}` or all `.part-*` files) plus `SHA256SUMS.txt` and `raw_image_sha256.txt`.
2. Verify downloaded archive integrity (run in the download directory): `sha256sum -c SHA256SUMS.txt`
3. Decompress (reassemble parts first if split, then verify the raw `.img` hash with `sha256sum -c raw_image_sha256.txt`):

   ```bash
   {reassemble}
   sha256sum -c raw_image_sha256.txt
   ```

4. Flash to eMMC (e.g. RKDevTool in MaskROM/Loader mode) or microSD card, boot Orange Pi 5 Max, then verify (as root):

   ```bash
   cat /sys/class/devfreq/dmc/cur_freq
   grep scmi_clk_ddr /sys/kernel/debug/clk/clk_summary
   ```

   Expected with the default `performance` governor: `2736000000` Hz (2.736 GHz). Under `simple_ondemand`, frequency scales between 528 MHz and 2736 MHz with load.
"""
    (assets / "RELEASE_NOTES.md").write_text(notes, encoding="utf-8")

    print(notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
