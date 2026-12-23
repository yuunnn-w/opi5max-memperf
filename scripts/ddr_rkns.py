"""Rockchip RKNS idbloader parsing and official ddrbin_tool.py parameter patching."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile

IDB_OFFSET = 0x8000
RKNS_MAGIC = b"RKNS"
SDRAM_MAGIC = b"\x78\x56\x34\x12"
ENTRY_TABLE_OFF = 120
ENTRY_SIZE = 88
ENTRY_COUNT_MAX = 4
HDR_SIGN_OFF = 1536
HDR_SIGN_SIZE = 512
ENTRY_HASH_SIZE = 64
HEADER_SIZE = 2048


def sha256_padded(data: bytes, out_size: int) -> bytes:
    digest = hashlib.sha256(data).digest()
    return digest + b"\x00" * (out_size - len(digest))


def parse_rkns_idb(idb: bytes) -> list[tuple[int, int, int]]:
    if len(idb) < HEADER_SIZE or idb[:4] != RKNS_MAGIC:
        raise RuntimeError("No RKNS boot header found at idbloader start")
    flags = struct.unpack_from("<I", idb, 12)[0]
    if (flags & 0xF) != 1:
        raise RuntimeError(f"Unsupported RKNS hash flags={flags:#x} (expected SHA256)")

    entries = []
    for i in range(ENTRY_COUNT_MAX):
        epos = ENTRY_TABLE_OFF + i * ENTRY_SIZE
        off_s, blocks_s, _addr, _flag, counter = struct.unpack_from("<HHIII", idb, epos)
        if counter == 0 or blocks_s == 0:
            continue
        if (off_s + blocks_s) * 512 > len(idb):
            raise RuntimeError(f"RKNS entry {i} exceeds idbloader buffer size")
        entries.append((epos, off_s, blocks_s))
    if not entries:
        raise RuntimeError("No valid RKNS entries found")

    for epos, off_s, blocks_s in entries:
        blob = bytes(idb[off_s * 512:(off_s + blocks_s) * 512])
        if sha256_padded(blob, ENTRY_HASH_SIZE) != bytes(idb[epos + 24:epos + 24 + ENTRY_HASH_SIZE]):
            raise RuntimeError(f"RKNS entry at {epos} SHA256 check failed before patching")
    if sha256_padded(bytes(idb[:HDR_SIGN_OFF]), HDR_SIGN_SIZE) != bytes(idb[HDR_SIGN_OFF:HDR_SIGN_OFF + HDR_SIGN_SIZE]):
        raise RuntimeError("RKNS header signature hash check failed before patching")
    return entries


def read_idb_from_image(image_path: str) -> tuple[bytes, list[tuple[int, int, int]]]:
    with open(image_path, "rb") as f:
        f.seek(IDB_OFFSET)
        hdr = f.read(HEADER_SIZE)
        if len(hdr) < HEADER_SIZE or hdr[:4] != RKNS_MAGIC:
            raise RuntimeError(f"{image_path}: no RKNS header at {IDB_OFFSET:#x}")
        max_end = HEADER_SIZE
        for i in range(ENTRY_COUNT_MAX):
            epos = ENTRY_TABLE_OFF + i * ENTRY_SIZE
            off_s, blocks_s, _addr, _flag, counter = struct.unpack_from("<HHIII", hdr, epos)
            if counter and blocks_s:
                max_end = max(max_end, (off_s + blocks_s) * 512)
        f.seek(IDB_OFFSET)
        idb = f.read(max_end)
    entries = parse_rkns_idb(idb)
    return idb, entries


def find_lp5_info(idb: bytes, entries: list[tuple[int, int, int]]) -> dict:
    for epos, off_s, blocks_s in entries:
        blob_start = off_s * 512
        blob = idb[blob_start:blob_start + blocks_s * 512]
        mpos = blob.find(SDRAM_MAGIC)
        if mpos == -1:
            continue
        lp5_pos_rel = mpos + blob[mpos + 0x1A] * 4
        w0, w1 = struct.unpack_from("<II", blob, lp5_pos_rel)
        return {
            "entry_epos": epos,
            "off_s": off_s,
            "blocks_s": blocks_s,
            "blob_start": blob_start,
            "blob_size": blocks_s * 512,
            "lp5_freq": w0 & 0xFFF,
            "f1": (w0 >> 12) & 0xFFF,
            "f2": w1 & 0xFFF,
            "f3": (w1 >> 12) & 0xFFF,
        }
    raise RuntimeError("LPDDR5 parameter block (0x12345678 magic) not found in RKNS entries")


def get_ddr_blob_from_idb(idb: bytes, entries: list[tuple[int, int, int]]) -> bytes:
    info = find_lp5_info(idb, entries)
    return bytes(idb[info["blob_start"]:info["blob_start"] + info["blob_size"]])


def _dump_params(ddrbin_tool: str, chip: str, blob_bytes: bytes, cwd: str, out_txt: str) -> list[str]:
    with open(os.path.join(cwd, "probe_in.bin"), "wb") as f:
        f.write(blob_bytes)
    r = subprocess.run(
        [sys.executable, ddrbin_tool, chip, "-g", out_txt, "probe_in.bin"],
        cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    if r.returncode != 0 or not os.path.exists(os.path.join(cwd, out_txt)):
        raise RuntimeError(f"ddrbin_tool.py -g failed (rc={r.returncode}):\n{r.stdout}\n{r.stderr}")
    with open(os.path.join(cwd, out_txt), encoding="utf-8") as f:
        return f.read().splitlines()


def patch_ddr_blob(blob_bytes: bytes, ddrbin_tool: str, chip: str, overrides: dict[str, str],
                   preserve_version: bool = True, keep_workdir: str | None = None) -> tuple[bytes, list[tuple[str, str]]]:
    ddrbin_tool = os.path.abspath(ddrbin_tool)
    tmpdir = keep_workdir or tempfile.mkdtemp(prefix="ddr_rkns_")
    os.makedirs(tmpdir, exist_ok=True)
    try:
        work = os.path.join(tmpdir, "work")
        os.makedirs(work, exist_ok=True)
        in_name = "ddr_in.bin"
        with open(os.path.join(work, in_name), "wb") as f:
            f.write(blob_bytes)

        lines = _dump_params(ddrbin_tool, chip, blob_bytes, work, "gen_full.txt")
        changes = []
        seen = set()
        new_lines = []
        for line in lines:
            s = line.strip()
            if "=" in line and s and not s.startswith("/*") and not s.startswith("#"):
                key = line.split("=", 1)[0].strip()
                if key in overrides:
                    new_val = str(overrides[key])
                    new_line = f"{key}={new_val}"
                    changes.append((line.strip(), new_line))
                    seen.add(key)
                    line = new_line
            new_lines.append(line)
        missing = set(overrides) - seen
        if missing:
            raise RuntimeError(f"Parameter keys not present in {chip} ddrbin param dump: {sorted(missing)}")

        param_file = os.path.join(work, "param_patch.txt")
        with open(param_file, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(new_lines) + "\n")

        cmd = [sys.executable, ddrbin_tool, chip, "param_patch.txt", in_name]
        if preserve_version:
            cmd.append("--ver_edit= ")
        r = subprocess.run(cmd, cwd=work, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        if r.returncode != 0:
            raise RuntimeError(f"ddrbin_tool.py modify failed (rc={r.returncode}):\n{r.stdout}\n{r.stderr}")
        if preserve_version and "retains the original version information." not in r.stdout:
            raise RuntimeError(f"ddrbin_tool.py did not confirm version retention:\n{r.stdout[-1000:]}")

        out_path = os.path.join(work, in_name)
        with open(out_path, "rb") as f:
            new_blob = f.read()
        if len(new_blob) != len(blob_bytes):
            raise RuntimeError(f"DDR blob size changed unexpectedly: {len(blob_bytes)} -> {len(new_blob)}")

        verify_lines = _dump_params(ddrbin_tool, chip, new_blob, work, "verify_gen.txt")
        verify_map = {}
        for line in verify_lines:
            if "=" in line and line.strip() and not line.strip().startswith("/*"):
                k, v = line.split("=", 1)
                verify_map[k.strip()] = v.strip()
        for k, v in overrides.items():
            if verify_map.get(k) != str(v).strip():
                raise RuntimeError(f"Post-patch verification failed for {k}: expected {v}, got {verify_map.get(k)}")
        return new_blob, changes
    finally:
        if keep_workdir is None:
            shutil.rmtree(tmpdir, ignore_errors=True)


def build_patched_idb(idb_bytes: bytes, ddrbin_tool: str, chip: str, overrides: dict[str, str],
                      preserve_version: bool = True) -> tuple[bytes, dict, dict, list[tuple[str, str]]]:
    entries = parse_rkns_idb(idb_bytes)
    old_info = find_lp5_info(idb_bytes, entries)
    old_blob = get_ddr_blob_from_idb(idb_bytes, entries)
    new_blob, changes = patch_ddr_blob(old_blob, ddrbin_tool, chip, overrides, preserve_version=preserve_version)

    idb_out = bytearray(idb_bytes)
    s = old_info["blob_start"]
    e = s + old_info["blob_size"]
    idb_out[s:e] = new_blob
    epos = old_info["entry_epos"]
    idb_out[epos + 24:epos + 24 + ENTRY_HASH_SIZE] = sha256_padded(new_blob, ENTRY_HASH_SIZE)
    idb_out[HDR_SIGN_OFF:HDR_SIGN_OFF + HDR_SIGN_SIZE] = sha256_padded(bytes(idb_out[:HDR_SIGN_OFF]), HDR_SIGN_SIZE)
    new_entries = parse_rkns_idb(bytes(idb_out))
    new_info = find_lp5_info(bytes(idb_out), new_entries)
    return bytes(idb_out), old_info, new_info, changes


def write_idb_to_image(image_path: str, idb_bytes: bytes) -> None:
    with open(image_path, "r+b") as f:
        f.seek(IDB_OFFSET)
        f.write(idb_bytes)
        f.flush()
        os.fsync(f.fileno())
    with open(image_path, "rb") as f:
        read_back, entries = read_idb_from_image(image_path)
    parse_rkns_idb(read_back)
    if read_back != idb_bytes:
        raise RuntimeError("Read-back verification of written idbloader failed")


def main() -> None:
    ap = argparse.ArgumentParser(description="Patch LPDDR5 DDR blob parameters in Orange Pi RK3588 image via official ddrbin_tool.py")
    ap.add_argument("image", help="Image .img to inspect or patch")
    ap.add_argument("--info", action="store_true", help="Only print current LPDDR5 parameters")
    ap.add_argument("--freq", type=int, default=None, help="Convenience: set lp5_freq (MHz)")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="Set ddrbin parameter (repeatable)")
    ap.add_argument("--chip", default="rk3588")
    ap.add_argument("--ddrbin-tool", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                         ".cache", "upstream", "rkbin-tools", "ddrbin_tool.py"))
    ap.add_argument("--update-timestamp", action="store_true", help="Let ddrbin_tool.py update version timestamp (default keeps original)")
    ap.add_argument("--write", action="store_true", help="Write changes into image (default is dry-run)")
    ap.add_argument("--backup-idb", default=None, help="Optional path to save original idbloader backup")
    args = ap.parse_args()

    idb, entries = read_idb_from_image(args.image)
    info = find_lp5_info(idb, entries)
    print(f"Current LPDDR5: lp5_freq={info['lp5_freq']} MHz, f1={info['f1']}, f2={info['f2']}, f3={info['f3']} MHz")
    if args.info:
        return

    overrides = {}
    for item in args.set:
        if "=" not in item:
            ap.error(f"--set expects KEY=VALUE, got {item!r}")
        k, v = item.split("=", 1)
        overrides[k.strip()] = v.strip()
    if args.freq is not None:
        overrides["lp5_freq"] = str(args.freq)
    if not overrides:
        ap.error("Specify --freq or at least one --set KEY=VALUE (or use --info)")

    new_idb, _old, new_info, changes = build_patched_idb(
        idb, args.ddrbin_tool, args.chip, overrides, preserve_version=not args.update_timestamp
    )
    for a, b in changes:
        print(f"  {a}  ->  {b}")
    print(f"New LPDDR5: lp5_freq={new_info['lp5_freq']} MHz, f1={new_info['f1']}, f2={new_info['f2']}, f3={new_info['f3']} MHz")
    if args.write:
        if args.backup_idb and not os.path.exists(args.backup_idb):
            os.makedirs(os.path.dirname(os.path.abspath(args.backup_idb)), exist_ok=True)
            with open(args.backup_idb, "wb") as bf:
                bf.write(idb)
        write_idb_to_image(args.image, new_idb)
        print("Written and verified.")
    else:
        print("Dry-run only; pass --write to modify image.")


if __name__ == "__main__":
    main()
