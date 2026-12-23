"""Pure-Python Rockchip FIT (FDT) image and ELF PT_LOAD segment parser.

No external mkimage binary or subprocess is required. Used by verify_built_image.py
to verify the U-Boot FIT written by upstream orangepi-build.
"""

from __future__ import annotations

import hashlib
import struct

FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9
IMAGE_ALIGN_SIZE = 512
DEFAULT_FIT_OFFSET = 16384 * 512  # sector 16384 (8 MiB) for RK3588 spl-blobs layout


def align512(x: int) -> int:
    return (x + IMAGE_ALIGN_SIZE - 1) & ~(IMAGE_ALIGN_SIZE - 1)


def parse_fdt(data: bytes):
    magic, totalsize, off_struct, off_strings = struct.unpack_from(">4I", data, 0)
    if magic != FDT_MAGIC:
        raise ValueError(f"Bad FDT magic {magic:#x}")
    size_strings = struct.unpack_from(">I", data, 32)[0]
    strings = data[off_strings:off_strings + size_strings]
    pos = off_struct
    end = off_struct + struct.unpack_from(">I", data, 36)[0]
    stack: list[str] = []
    props: dict[str, dict[str, bytes]] = {}
    order: list[str] = []

    while pos < end:
        tok = struct.unpack_from(">I", data, pos)[0]
        pos += 4
        if tok == FDT_BEGIN_NODE:
            z = data.index(b"\x00", pos)
            name = data[pos:z].decode("utf-8", "replace")
            pos = (z + 4) & ~3
            cur = ("/" + name) if not stack else (stack[-1].rstrip("/") + "/" + name)
            stack.append(cur)
            props[cur] = {}
            order.append(cur)
        elif tok == FDT_PROP:
            plen, poff = struct.unpack_from(">II", data, pos)
            pos += 8
            val = data[pos:pos + plen]
            pos = (pos + plen + 3) & ~3
            s_end = strings.index(b"\x00", poff)
            pname = strings[poff:s_end].decode("utf-8", "replace")
            props[stack[-1]][pname] = val
        elif tok == FDT_END_NODE:
            if stack:
                stack.pop()
        elif tok == FDT_NOP:
            continue
        elif tok == FDT_END:
            break
        else:
            raise ValueError(f"Unknown FDT token {tok} at {pos - 4}")
    return totalsize, props, order


def _u32(props, path, key, default=None):
    v = props.get(path, {}).get(key)
    if v is None:
        return default
    return struct.unpack(">I", v[:4])[0]


def _s(props, path, key, default=None):
    v = props.get(path, {}).get(key)
    if v is None:
        return default
    return v.split(b"\x00")[0].decode("utf-8", "replace")


def find_fit_offset(image_path: str, expected_sector: int = 16384) -> int:
    expected_off = expected_sector * 512
    with open(image_path, "rb") as f:
        f.seek(expected_off)
        if f.read(4) == b"\xd0\x0d\xfe\xed":
            return expected_off
        # Fallback: scan the pre-rootfs 64 MiB region on 512-byte boundaries
        for off in range(0x10000, 64 * 1024 * 1024, 512):
            f.seek(off)
            if f.read(4) != b"\xd0\x0d\xfe\xed":
                continue
            f.seek(off)
            head = f.read(65536)
            if len(head) < 64:
                continue
            try:
                _, props, _ = parse_fdt(head)
            except Exception:
                continue
            if "/images/uboot" in props and "/configurations" in props:
                return off
    raise RuntimeError(f"No U-Boot FIT image found in {image_path}")


def extract_fit_region(image_path: str, fit_off: int) -> bytes:
    with open(image_path, "rb") as f:
        f.seek(fit_off)
        hdr = f.read(64)
        totalsize = struct.unpack_from(">I", hdr, 4)[0]
        f.seek(fit_off)
        chunk = f.read(align512(totalsize) + 0x1000)
    _, props, _ = parse_fdt(chunk)
    base = align512(totalsize)
    max_end = base
    for path in props:
        if path.startswith("/images/") and path.count("/") == 2:
            off = _u32(props, path, "data-offset")
            pos = _u32(props, path, "data-position")
            sz = _u32(props, path, "data-size")
            phys = (pos if pos is not None else base + off)
            max_end = max(max_end, phys + align512(sz))
    end_off = align512(max_end)
    with open(image_path, "rb") as f:
        f.seek(fit_off)
        data = f.read(end_off)
    return data


def parse_fit_images(fit_bytes: bytes) -> dict:
    totalsize, props, order = parse_fdt(fit_bytes)
    base = align512(totalsize)
    images = {}
    for path in order:
        if not path.startswith("/images/") or path.count("/") != 2:
            continue
        name = path.split("/")[-1]
        off = _u32(props, path, "data-offset")
        pos = _u32(props, path, "data-position")
        sz = _u32(props, path, "data-size")
        phys = pos if pos is not None else base + off
        blob = bytes(fit_bytes[phys:phys + sz])
        if len(blob) != sz:
            raise RuntimeError(f"FIT image {name} truncated")
        hash_verified = None
        hnode = path + "/hash"
        if hnode in props and "value" in props[hnode]:
            algo = _s(props, hnode, "algo")
            if algo != "sha256":
                raise RuntimeError(f"FIT image {name} hash algo {algo} not supported (expected sha256)")
            hash_verified = (hashlib.sha256(blob).digest() == props[hnode]["value"])
            if not hash_verified:
                raise RuntimeError(f"FIT image {name} embedded SHA256 mismatch")
        images[name] = {
            "data": blob,
            "size": sz,
            "load": _u32(props, path, "load"),
            "desc": _s(props, path, "description", name),
            "type": _s(props, path, "type", "standalone"),
            "hash_verified": hash_verified,
        }
    return {
        "totalsize_hdr": totalsize,
        "base": base,
        "images": images,
        "props": props,
        "description": _s(props, "/", "description", ""),
    }


def elf_load_segments(elf_bytes: bytes) -> tuple[int, list[tuple[int, bytes]]]:
    if elf_bytes[:7] != b"\x7fELF\x02\x01\x01":
        raise ValueError("BL31 file is not a 64-bit little-endian ELF")
    e_entry, e_phoff = struct.unpack_from("<2Q", elf_bytes, 0x18)
    e_phentsize, e_phnum = struct.unpack_from("<2H", elf_bytes, 0x36)
    segs = []
    for i in range(e_phnum):
        off = e_phoff + e_phentsize * i
        p_type, _p_flags, p_offset, _p_vaddr, p_paddr, p_filesz, _p_memsz, _p_align = struct.unpack_from("<II6Q", elf_bytes, off)
        if p_type == 1 and p_filesz > 0:
            data = elf_bytes[p_offset:p_offset + p_filesz]
            if len(data) != p_filesz:
                raise ValueError("ELF segment truncated")
            segs.append((p_paddr, data))
    segs.sort(key=lambda item: (-len(item[1]), item[0]))
    return e_entry, segs
