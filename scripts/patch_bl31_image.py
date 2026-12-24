#!/usr/bin/env python3
"""Post-process a built Orange Pi RK3588 .img to write official BL31 segments into the U-Boot FIT.

Uses pure Python (stdlib + fit_rk.py) to build a Rockchip external-data FIT at sector 16384
containing the existing uboot/fdt image bytes unchanged and the PT_LOAD segments of the official
Rockchip BL31 ELF (atf-1..N), with SHA256 hash nodes and matching configuration loadables.
No python2, U-Boot helper script, or external mkimage binary is required.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import fit_rk  # noqa: E402

REPO_ROOT_DEFAULT = SCRIPT_DIR.parent

FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_END = 9
RSVMAP_ENTRY = b"\x00" * 16


def _align(x: int, n: int = 4) -> int:
    return (x + n - 1) & ~(n - 1)


def build_fdt(root_props: list[tuple[str, bytes]], root_children: list) -> bytes:
    strings = bytearray()
    str_offsets: dict[str, int] = {}

    def str_off(name: str) -> int:
        if name not in str_offsets:
            str_offsets[name] = len(strings)
            strings.extend(name.encode("utf-8") + b"\x00")
        return str_offsets[name]

    struct_buf = bytearray()

    def emit_node(name: str, props: list[tuple[str, bytes]], children: list) -> None:
        struct_buf.extend(struct.pack(">I", FDT_BEGIN_NODE))
        struct_buf.extend(name.encode("utf-8") + b"\x00")
        while len(struct_buf) % 4:
            struct_buf.append(0)
        for pname, val in props:
            struct_buf.extend(struct.pack(">III", FDT_PROP, len(val), str_off(pname)))
            struct_buf.extend(val)
            while len(struct_buf) % 4:
                struct_buf.append(0)
        for child in children:
            emit_node(*child)
        struct_buf.extend(struct.pack(">I", FDT_END_NODE))

    emit_node("", root_props, root_children)
    struct_buf.extend(struct.pack(">I", FDT_END))

    size_struct = len(struct_buf)
    size_strings = len(strings)
    off_rsvmap = 40
    off_struct = off_rsvmap + len(RSVMAP_ENTRY)
    off_strings = off_struct + size_struct
    totalsize = off_strings + size_strings

    header = struct.pack(
        ">10I",
        FDT_MAGIC,
        totalsize,
        off_struct,
        off_strings,
        off_rsvmap,
        17,
        16,
        0,
        size_strings,
        size_struct,
    )
    return header + RSVMAP_ENTRY + bytes(struct_buf) + bytes(strings)


def _cstr(s: str) -> bytes:
    return s.encode("utf-8") + b"\x00"


def _u32(v: int) -> bytes:
    return struct.pack(">I", v)


def build_fit_with_bl31(orig_fit_bytes: bytes, bl31_elf_bytes: bytes) -> tuple[bytes, dict]:
    orig_totalsize, orig_props, orig_order = fit_rk.parse_fdt(orig_fit_bytes)
    base_old = fit_rk.align512(orig_totalsize)

    def orig_image_bytes(path: str) -> bytes:
        off = fit_rk._u32(orig_props, path, "data-offset")
        pos = fit_rk._u32(orig_props, path, "data-position")
        sz = fit_rk._u32(orig_props, path, "data-size")
        phys = pos if pos is not None else base_old + off
        blob = bytes(orig_fit_bytes[phys:phys + sz])
        if len(blob) != sz:
            raise ValueError(f"Original FIT image {path} data truncated")
        return blob

    for required in ("/images/uboot", "/images/fdt"):
        if required not in orig_props:
            raise ValueError(f"Original FIT is missing {required}")

    uboot_blob = orig_image_bytes("/images/uboot")
    fdt_blob = orig_image_bytes("/images/fdt")
    e_entry, segs = fit_rk.elf_load_segments(bl31_elf_bytes)
    if not segs:
        raise ValueError("BL31 ELF has no non-empty PT_LOAD segments")
    if segs[0][0] != e_entry:
        raise ValueError(f"BL31 largest segment load {segs[0][0]:#x} does not match ELF entry {e_entry:#x}")

    images: list[tuple[str, dict, bytes]] = []

    uboot_props = {
        k: v for k, v in orig_props["/images/uboot"].items()
        if not k.startswith("data") and k not in ("digest",)
    }
    images.append(("uboot", uboot_props, uboot_blob))

    for idx, (paddr, seg_data) in enumerate(segs, 1):
        atf_props = {
            "description": _cstr("ARM Trusted Firmware"),
            "type": _cstr("firmware"),
            "arch": _cstr("arm64"),
            "os": _cstr("arm-trusted-firmware"),
            "compression": _cstr("none"),
            "load": _u32(paddr),
        }
        images.append((f"atf-{idx}", atf_props, seg_data))

    fdt_props = {
        k: v for k, v in orig_props["/images/fdt"].items()
        if not k.startswith("data") and k not in ("digest",)
    }
    images.append(("fdt", fdt_props, fdt_blob))

    offset = 0
    data_offsets: dict[str, int] = {}
    for name, _props, blob in images:
        offset = fit_rk.align512(offset)
        data_offsets[name] = offset
        offset += len(blob)
    last_end = offset

    atf_names = [name for name, _, _ in images if name.startswith("atf-")]
    loadables = b"uboot" + b"".join(b"\x00" + n.encode() for n in atf_names[1:]) + b"\x00"

    orig_conf = orig_props.get("/configurations/conf", {})
    conf_props = {
        k: v for k, v in orig_conf.items()
        if k not in ("firmware", "loadables", "fdt")
    }
    conf_props.setdefault("description", _cstr("rk3588-orangepi-5-max"))
    conf_props.setdefault("rollback-index", _u32(0))
    conf_props["firmware"] = _cstr("atf-1")
    conf_props["loadables"] = loadables
    conf_props["fdt"] = _cstr("fdt")

    orig_sig = orig_props.get("/configurations/conf/signature", {})
    sig_props = [
        ("algo", orig_sig.get("algo", _cstr("sha256,rsa2048"))),
        ("key-name-hint", orig_sig.get("key-name-hint", _cstr("dev"))),
        ("sign-images", orig_sig.get("sign-images", b"fdt\x00firmware\x00loadables\x00")),
    ]

    def serialize_with_total(root_total_prop: int) -> tuple[bytes, int]:
        r_props = [
            (k, v) for k, v in orig_props.get("/", {}).items()
            if k not in ("totalsize", "description", "#address-cells", "version")
        ]
        r_props.append(("description", _cstr("FIT Image with ATF/OP-TEE/U-Boot/MCU")))
        r_props.append(("#address-cells", _u32(1)))
        r_props.append(("version", _u32(0)))
        r_props.append(("totalsize", _u32(root_total_prop)))

        image_nodes = []
        for name, props, blob in images:
            p_list = list(props.items())
            p_list.append(("data-offset", _u32(data_offsets[name])))
            p_list.append(("data-size", _u32(len(blob))))
            hash_node = ("hash", [("algo", _cstr("sha256")), ("value", hashlib.sha256(blob).digest())], [])
            image_nodes.append((name, p_list, [hash_node]))

        children = [
            ("images", [], image_nodes),
            ("configurations", [("default", _cstr("conf"))], [
                ("conf", list(conf_props.items()), [("signature", sig_props, [])]),
            ]),
        ]
        fdt = build_fdt(r_props, children)
        base = fit_rk.align512(len(fdt))
        end = base + last_end
        total_region = fit_rk.align512(end)
        if root_total_prop != total_region:
            return serialize_with_total(total_region)
        return fdt, total_region

    fdt, total_region = serialize_with_total(0)
    base = fit_rk.align512(len(fdt))
    out = bytearray(total_region)
    out[0:len(fdt)] = fdt
    for name, _props, blob in images:
        start = base + data_offsets[name]
        out[start:start + len(blob)] = blob

    report = {
        "bl31_sha256": hashlib.sha256(bl31_elf_bytes).hexdigest(),
        "image_names": [name for name, _, _ in images],
        "fdt_size": len(fdt),
        "external_base": base,
        "fit_region_bytes": len(out),
        "images": [
            {
                "name": name,
                "load": struct.unpack(">I", props["load"])[0] if "load" in props else None,
                "size": len(blob),
                "data_offset": data_offsets[name],
                "sha256": hashlib.sha256(blob).digest().hex(),
            }
            for name, props, blob in images
        ],
        "loadables": loadables.replace(b"\x00", b",").decode().strip(","),
    }
    return bytes(out), report


def read_mbr_rootfs_offset(img: Path) -> tuple[int, int]:
    with open(img, "rb") as f:
        mbr = f.read(512)
    if mbr[510:512] != b"\x55\xaa":
        raise ValueError("Invalid MBR signature")
    for i in range(4):
        off = 446 + i * 16
        ptype = mbr[off + 4]
        lba, count = struct.unpack_from("<II", mbr, off + 8)
        if ptype == 0x83 and lba > 0:
            return lba * 512, lba
    raise ValueError("No Linux (0x83) MBR partition found")


def patch_image(image_path: str, bl31_elf_path: str, report_json: str | None = None) -> dict:
    img = Path(image_path).resolve()
    elf = Path(bl31_elf_path).resolve()
    if not img.is_file():
        raise FileNotFoundError(str(img))
    if not elf.is_file():
        raise FileNotFoundError(f"BL31 ELF not found: {elf}")

    rootfs_offset, rootfs_lba = read_mbr_rootfs_offset(img)
    fit_off = fit_rk.find_fit_offset(str(img))
    old_region = fit_rk.extract_fit_region(str(img), fit_off)
    orig = fit_rk.parse_fit_images(old_region)
    old_end = fit_off + len(old_region)

    itb_bytes, report = build_fit_with_bl31(old_region, elf.read_bytes())
    new_end = fit_off + len(itb_bytes)
    limit = max(old_end, new_end)
    if limit > rootfs_offset:
        raise RuntimeError(f"FIT region would exceed rootfs start: {limit} > {rootfs_offset}")

    with open(img, "rb") as f:
        f.seek(limit)
        remaining = rootfs_offset - limit
        while remaining > 0:
            chunk = f.read(min(remaining, 1024 * 1024))
            if not chunk:
                break
            if any(chunk):
                raise RuntimeError("Refusing to write FIT: non-zero data exists between FIT and rootfs partition")
            remaining -= len(chunk)

    with open(img, "r+b") as f:
        f.seek(fit_off)
        f.write(itb_bytes)
        if old_end > new_end:
            f.seek(new_end)
            f.write(b"\x00" * (old_end - new_end))
        f.flush()

    rb_region = fit_rk.extract_fit_region(str(img), fit_off)
    rb = fit_rk.parse_fit_images(rb_region)
    rb_names = sorted(rb["images"].keys())
    if rb["images"]["uboot"]["data"] != orig["images"]["uboot"]["data"]:
        raise RuntimeError("Post-write check failed: uboot data changed")
    if rb["images"]["fdt"]["data"] != orig["images"]["fdt"]["data"]:
        raise RuntimeError("Post-write check failed: fdt data changed")
    _entry, expected_segs = fit_rk.elf_load_segments(elf.read_bytes())
    for idx, (paddr, seg_data) in enumerate(expected_segs, 1):
        node = rb["images"].get(f"atf-{idx}")
        if node is None or node["load"] != paddr or node["data"] != seg_data:
            raise RuntimeError(f"Post-write check failed: atf-{idx} mismatch")
    conf = rb["props"].get("/configurations/conf", {})
    expected_loadables = b"uboot\x00" + b"".join(f"atf-{i}\x00".encode() for i in range(2, len(expected_segs) + 1))
    if conf.get("firmware") != _cstr("atf-1") or conf.get("loadables") != expected_loadables:
        raise RuntimeError(f"Post-write check failed: conf loadables mismatch {conf.get('loadables')!r}")

    report.update({
        "image": str(img),
        "fit_offset": fit_off,
        "fit_offset_sectors": fit_off // 512,
        "rootfs_offset": rootfs_offset,
        "rootfs_lba": rootfs_lba,
        "before_image_names": sorted(orig["images"].keys()),
        "after_image_names": rb_names,
        "uboot_sha256": hashlib.sha256(rb["images"]["uboot"]["data"]).hexdigest(),
        "pass": True,
    })
    if report_json:
        Path(report_json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"BL31 FIT post-process PASS: {fit_off:#x} images={rb_names}, atf-{1}..{len(expected_segs)} match official BL31 ELF segments")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image", help="Path to built .img (modified in place at sector 16384 FIT region)")
    ap.add_argument("--bl31-elf", default=str(REPO_ROOT_DEFAULT / ".cache/upstream/rkbin/rk3588_bl31_v1.56.elf"))
    ap.add_argument("--report-json", default=None)
    args = ap.parse_args()
    try:
        patch_image(args.image, args.bl31_elf, args.report_json)
    except Exception as exc:
        print(f"\npatch_bl31_image FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
