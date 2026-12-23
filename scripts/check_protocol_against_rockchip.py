#!/usr/bin/env python3
"""Cross-check our rk3588 DMC driver's Rockchip SMC protocol constants and share_params ABI layout
against Rockchip's official BSP kernel source (rockchip-linux/kernel, develop-6.1).

This catches silent upstream/ABI drift (e.g. changed SIP subcommand IDs or struct layout changes)
using source files pulled directly from Rockchip's own repository, not Orange Pi's fork.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT_DEFAULT = Path(__file__).resolve().parent.parent


def reconstruct_driver_from_patch(patch_text: str, target_suffix: str) -> str:
    lines = patch_text.splitlines()
    in_target = False
    out = []
    for line in lines:
        if line.startswith("diff --git "):
            in_target = line.endswith(" b/" + target_suffix) or line.split()[-1].endswith("/" + target_suffix)
            continue
        if not in_target:
            continue
        if line.startswith("+++"):
            continue
        if line.startswith("+"):
            out.append(line[1:])
    return "\n".join(out) + "\n"


def strip_c_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    return text


def parse_int_expr(expr: str) -> int:
    s = expr.strip()
    s = re.sub(r"(?<=\d)(ULL|LL|UL|U|L)\b", "", s)
    s = s.strip("() \t")
    # Only allow arithmetic/parens/hex/dec tokens
    if not re.fullmatch(r"[0-9a-fA-FxX+\-*/()% \t]+", s):
        raise ValueError(f"Unsupported numeric expression: {expr!r}")
    return int(eval(s, {"__builtins__": {}}, {}))


def parse_defines(text: str) -> dict[str, int]:
    result = {}
    for m in re.finditer(r"^\s*#define\s+([A-Z0-9_]+)\s+([^\n]+)$", text, flags=re.M):
        name, raw = m.group(1), m.group(2).strip()
        if name.endswith("_H") or raw.startswith("(") and not re.match(r"^\([-0-9xX]", raw):
            continue
        try:
            result[name] = parse_int_expr(raw)
        except Exception:
            pass
    return result


def parse_enum_values(text: str, enum_member: str) -> int:
    clean = strip_c_comments(text)
    m = re.search(r"(?:typedef\s+)?enum\s*\{(.*?)\}\s*\w*\s*;", clean, flags=re.S)
    for em in re.finditer(r"enum\s*\{(.*?)\}\s*\w*\s*;|typedef\s+enum\s*\{(.*?)\}\s*\w+\s*;", clean, flags=re.S):
        body = em.group(1) if em.group(1) is not None else em.group(2)
        if enum_member not in body:
            continue
        val = -1
        for item in body.split(","):
            item = item.strip()
            if not item:
                continue
            if "=" in item:
                k, v = item.split("=", 1)
                val = parse_int_expr(v)
            else:
                val += 1
            if item.split("=")[0].strip() == enum_member:
                return val
    raise ValueError(f"Enum member {enum_member} not found")


def parse_struct_fields(text: str, struct_name: str) -> list[tuple[str, str, int]]:
    clean = strip_c_comments(text)
    m = re.search(r"struct\s+" + re.escape(struct_name) + r"\s*\{(.*?)\}\s*;", clean, flags=re.S)
    if not m:
        raise ValueError(f"struct {struct_name} not found")
    body = m.group(1)
    fields = []
    for decl in body.split(";"):
        decl = decl.strip()
        if not decl:
            continue
        fm = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s*\[\s*([A-Za-z0-9_]+)\s*\])?", decl)
        if not fm:
            raise ValueError(f"Unparsed struct field declaration: {decl!r}")
        ftype, fname, dim = fm.group(1), fm.group(2), fm.group(3)
        fields.append((ftype, fname, int(dim) if dim and dim.isdigit() else (-1 if dim is None else dim)))
    return fields


def normalize_fields(fields: list, defines: dict[str, int]) -> list[tuple[str, str, int]]:
    out = []
    for ftype, fname, dim in fields:
        if isinstance(dim, str):
            if dim not in defines:
                raise ValueError(f"Unknown array dimension macro {dim}")
            dim = defines[dim]
        out.append((ftype, fname, dim))
    return out


def field_size_u32(fields: list[tuple[str, str, int]]) -> int:
    total = 0
    for ftype, fname, dim in fields:
        if ftype != "u32":
            raise ValueError(f"Non-u32 field {ftype} {fname} — verify packing manually")
        n = 1 if dim in (-1, None) else dim
        total += n
    return total * 4


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo-root", default=str(REPO_ROOT_DEFAULT))
    ap.add_argument("--rockchip-src", default=None, help="Path to sparse Rockchip kernel checkout (default: manifest cache_dir)")
    ap.add_argument("--report-json", default=None)
    args = ap.parse_args()

    repo_root = Path(args.repo_root).resolve()
    manifest = json.loads((repo_root / "manifest.json").read_text(encoding="utf-8"))
    rk_res = next(r for r in manifest["resources"] if r["kind"] == "git_sparse_ref")
    rk_src = Path(args.rockchip_src).resolve() if args.rockchip_src else (repo_root / rk_res["cache_dir"])

    required_files = [
        "include/linux/rockchip/rockchip_sip.h",
        "include/soc/rockchip/rockchip_sip.h",
        "drivers/devfreq/rockchip_dmc.c",
    ]
    for rel in required_files:
        if not (rk_src / rel).is_file():
            print(f"ERROR: Rockchip source file missing: {rk_src / rel}\nRun: python scripts/fetch_upstreams.py", file=sys.stderr)
            return 2

    patch_dir = repo_root / "patches/kernel"
    driver_src = None
    for p in sorted(patch_dir.glob("*.patch")):
        cand = reconstruct_driver_from_patch(p.read_text(encoding="utf-8"), "drivers/devfreq/rockchip_dmc.c")
        if "struct share_params {" in cand:
            driver_src = cand
            print(f"Driver source reconstructed from {p.name} ({len(cand)} bytes)")
            break
    if driver_src is None:
        print("ERROR: Could not find rockchip_dmc.c definition in patches/kernel/*.patch", file=sys.stderr)
        return 2

    linux_sip = (rk_src / "include/linux/rockchip/rockchip_sip.h").read_text(encoding="utf-8")
    soc_sip = (rk_src / "include/soc/rockchip/rockchip_sip.h").read_text(encoding="utf-8")
    rk_dmc = (rk_src / "drivers/devfreq/rockchip_dmc.c").read_text(encoding="utf-8")

    upstream_defines = {}
    for txt in (linux_sip, soc_sip, rk_dmc):
        upstream_defines.update(parse_defines(txt))

    our_defines = parse_defines(driver_src)

    macro_names = [
        "SIP_DRAM_CONFIG",
        "SIP_SHARE_MEM",
        "SHARE_PAGE_TYPE_DDR",
        "SIP_RET_SET_RATE_TIMEOUT",
        "ROCKCHIP_SIP_CONFIG_DRAM_INIT",
        "ROCKCHIP_SIP_CONFIG_DRAM_SET_RATE",
        "ROCKCHIP_SIP_CONFIG_DRAM_GET_STALL_TIME",
        "ROCKCHIP_SIP_CONFIG_MCU_START",
        "ROCKCHIP_SIP_CONFIG_DRAM_GET_VERSION",
        "ROCKCHIP_SIP_CONFIG_DRAM_POST_SET_RATE",
        "ROCKCHIP_SIP_CONFIG_DRAM_GET_FREQ_INFO",
    ]

    our_norm = dict(our_defines)
    our_norm["SHARE_PAGE_TYPE_DDR"] = our_defines.get("SHARE_PAGE_TYPE_DDR")
    rk_norm = dict(upstream_defines)
    rk_norm["SHARE_PAGE_TYPE_DDR"] = parse_enum_values(linux_sip, "SHARE_PAGE_TYPE_DDR")

    mismatches = []
    macro_report = {}
    for name in macro_names:
        ours = our_norm.get(name)
        theirs = rk_norm.get(name)
        macro_report[name] = {"ours": ours, "rockchip": theirs}
        status = "OK" if (ours is not None and ours == theirs) else "MISMATCH"
        print(f"  [{status:8}] {name:38} ours={ours} rockchip={theirs}")
        if status != "OK":
            mismatches.append(name)

    our_fields = normalize_fields(parse_struct_fields(driver_src, "share_params"), our_defines)
    rk_fields = normalize_fields(parse_struct_fields(rk_dmc, "share_params"), upstream_defines)
    our_size = field_size_u32(our_fields)
    rk_size = field_size_u32(rk_fields)

    print(f"\nshare_params fields: ours={len(our_fields)} entries ({our_size} bytes), rockchip={len(rk_fields)} entries ({rk_size} bytes)")
    struct_ok = (our_fields == rk_fields)
    if struct_ok:
        print("  [OK      ] share_params field-by-field (type, name, array dimension) order matches Rockchip BSP exactly")
    else:
        print("  [MISMATCH] share_params layout differs!")
        for i, (a, b) in enumerate(zip(our_fields, rk_fields)):
            if a != b:
                print(f"    field[{i}]: ours={a} rockchip={b}")
        if len(our_fields) != len(rk_fields):
            print(f"    length differs: {len(our_fields)} vs {len(rk_fields)}")
        mismatches.append("share_params")

    # Also check rockchip_sip.h MAX_FREQ_COUNT if present
    report = {
        "rockchip_source_dir": str(rk_src),
        "rockchip_pinned_ref": rk_res["pinned_ref"],
        "macros": macro_report,
        "share_params_bytes_ours": our_size,
        "share_params_bytes_rockchip": rk_size,
        "share_params_match": struct_ok,
        "pass": not mismatches,
    }
    if args.report_json:
        Path(args.report_json).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if mismatches:
        print(f"\n=== Protocol check FAILED: {mismatches} ===", file=sys.stderr)
        print("Our driver no longer matches Rockchip official develop-6.1 SIP ABI. Do NOT build/flash until reviewed.", file=sys.stderr)
        return 1

    print("\n=== Protocol check PASS: all SMC constants and share_params ABI match Rockchip official kernel ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
