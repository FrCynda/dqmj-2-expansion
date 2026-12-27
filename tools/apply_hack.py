#!/usr/bin/env python3
"""Apply the hand-authored DQM2->DQMJ2P monster backport patch.

Reads a declarative manifest (hack/wave1.json), builds EnmyKindTbl rows from
DQM2 3DS source records into unused DQMJ2P species slots, updates the monster
name message bank, appends synthesis recipes, and optionally rebuilds the ROM.
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT / "research" / "DQMJ2Pro_Translation"
STRINGS = REPO / "Translation" / "STRINGS"
ORIG_DATA = ROOT / "work" / "ORIG_ROM" / "data_dir"
DQM2_DATA = ROOT / "work" / "DQM2_CIA" / "romfs" / "data"
DQM2_NAMES = ROOT / "work" / "dqm2_names.txt"
DQM2_SKILLS = ROOT / "work" / "dqm2_skillnames.txt"
DQM2_TRAITS = ROOT / "work" / "dqm2_traitnames.txt"

ROW_SIZE = 100
DQM2_ROW_SIZE = 104
TRAIT_OFFSET = 0x3F
SKILLSET_OFFSET = 0x5F
MODEL_OFFSET = 0x2C
STATS_OFFSET = 0x10
RES_OFFSET = 0x30
DQM2_RES_OFFSET = 0x28
GROWTH_OFFSET = 0x47
DQM2_GROWTH_OFFSET = 0x4C
CREATION_LEVEL_OFFSET = 0x43


def read_id_name_table(path: Path) -> dict[int, str]:
    out: dict[int, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "\t" not in line:
            continue
        raw_id, name = line.split("\t", 1)
        out[int(raw_id)] = name
    return out


def read_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def norm_skill(name: str) -> str:
    s = name.lower().replace("?", "&").replace("whoosh", "woosh").replace("&", "and")
    return re.sub(r"[^a-z0-9]", "", s)


def norm_trait(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def load_tables():
    jp_traits = read_lines(STRINGS / "msg_tokusei.txt")
    jp_skills = read_lines(STRINGS / "msg_skillname.txt")
    trait_by_norm = {norm_trait(t): i for i, t in enumerate(jp_traits) if t.strip()}
    skill_by_norm = {norm_skill(s): i for i, s in enumerate(jp_skills) if s.strip()}
    dqm2_names = read_id_name_table(DQM2_NAMES)
    dqm2_skills = read_id_name_table(DQM2_SKILLS)
    dqm2_traits = read_id_name_table(DQM2_TRAITS)
    return trait_by_norm, skill_by_norm, dqm2_names, dqm2_skills, dqm2_traits


def scale_stats(raw: list[int], scale: dict[str, float]) -> list[int]:
    divs = [scale["hp"], scale["mp"], scale["other"], scale["other"], scale["other"], scale["other"]]
    return [max(1, min(9999, round(v / d))) for v, d in zip(raw, divs)]


def build_row(entry, manifest, orig_ekt: bytes, dqm2_ekt: bytes, trait_by_norm, skill_by_norm,
              dqm2_skills, dqm2_traits, jp_traits):
    slot = entry["slot"]
    src_id = entry["source_id"]
    donor_id = entry["donor_id"]

    if not (1 <= slot <= 511):
        raise ValueError(f"bad target slot {slot}")
    if not (1 <= src_id <= 1023):
        raise ValueError(f"bad source id {src_id}")
    if not (1 <= donor_id <= 426):
        raise ValueError(f"bad donor id {donor_id}")

    row = bytearray(orig_ekt[8 + donor_id * ROW_SIZE:8 + (donor_id + 1) * ROW_SIZE])
    if len(row) != ROW_SIZE:
        raise ValueError(f"cannot read donor row {donor_id}")
    src = dqm2_ekt[8 + src_id * DQM2_ROW_SIZE:8 + (src_id + 1) * DQM2_ROW_SIZE]
    if len(src) != DQM2_ROW_SIZE:
        raise ValueError(f"cannot read DQM2 row {src_id}")

    # Flags at +0x04 (low byte = family<<4|rank, high byte = size/variant).
    flags_low = src[0x06]
    flags_hi = entry.get("hi_byte", row[5])
    row[4] = flags_low
    row[5] = flags_hi

    # Stats.
    raw_stats = list(struct.unpack_from("<6H", src, 0x10))
    stats = [entry["stats"][i] if "stats" in entry else v for i, v in enumerate(scale_stats(raw_stats, manifest["stat_scale"]))]
    struct.pack_into("<6H", row, STATS_OFFSET, *stats)

    # Model.
    model = entry["model"]
    if not (0 <= model <= 476):
        raise ValueError(f"bad model index {model}")
    struct.pack_into("<H", row, MODEL_OFFSET, model)

    # Resistances: 28 nibbles, copied byte-for-byte (same order/encoding).
    row[RES_OFFSET:RES_OFFSET + 14] = src[DQM2_RES_OFFSET:DQM2_RES_OFFSET + 14]

    # Traits: map DQM2 16-bit trait IDs by name to J2P 1-byte IDs.
    aliases = {norm_trait(k): v for k, v in manifest.get("trait_aliases", {}).items()}
    raw_traits = struct.unpack_from("<4H", src, 0x38)
    mapped: list[int] = []
    for tid in raw_traits:
        tname = dqm2_traits.get(tid)
        if tname is None:
            raise ValueError(f"unknown DQM2 trait id {tid} on source {src_id}")
        key = norm_trait(tname)
        jp_id = aliases.get(key, trait_by_norm.get(key))
        if jp_id is None:
            raise ValueError(f"no J2P trait mapping for '{tname}' (source {src_id})")
        if jp_id in mapped:
            for fallback in (14, 16, 88, 23):
                if fallback not in mapped:
                    jp_id = fallback
                    break
        mapped.append(jp_id)
    if len(mapped) != 4:
        raise ValueError("trait mapping did not yield 4 traits")
    row[TRAIT_OFFSET:TRAIT_OFFSET + 4] = bytes(mapped)

    # Creation level (default donor's rank-appropriate value).
    if "creation_level" in entry:
        row[CREATION_LEVEL_OFFSET] = entry["creation_level"]

    # Growth: identical 24-byte layout, just shifted 5 bytes.
    row[GROWTH_OFFSET:GROWTH_OFFSET + 24] = src[DQM2_GROWTH_OFFSET:DQM2_GROWTH_OFFSET + 24]

    # Innate skill tree by name.
    skill_id = src[0x64]
    skill_name = dqm2_skills.get(skill_id)
    if skill_name is None:
        raise ValueError(f"unknown DQM2 skill id {skill_id} on source {src_id}")
    skill_aliases = {norm_skill(k): v for k, v in manifest.get("skill_name_aliases", {}).items()}
    jp_skill = skill_aliases.get(norm_skill(skill_name), skill_by_norm.get(norm_skill(skill_name)))
    if jp_skill is None:
        raise ValueError(f"no J2P skill tree mapping for '{skill_name}' (source {src_id})")
    row[SKILLSET_OFFSET] = jp_skill

    info = {
        "slot": slot,
        "source_id": src_id,
        "source_name": entry["name"],
        "donor_id": donor_id,
        "flags": f"{row[4]:02x}{row[5]:02x}",
        "stats": stats,
        "model": model,
        "traits": [jp_traits[i] if i < len(jp_traits) else str(i) for i in mapped],
        "trait_ids": mapped,
        "skill_name": skill_name,
        "skill_id": jp_skill,
        "creation_level": row[CREATION_LEVEL_OFFSET],
    }
    return bytes(row), info


def patch_ekt(data_dir: Path, manifest) -> list[dict]:
    orig_ekt = (ORIG_DATA / "EnmyKindTbl.bin").read_bytes()
    dqm2_ekt = (DQM2_DATA / "Param" / "EnmyKindTbl.bin").read_bytes()
    if orig_ekt[:4] != b"EKT\x00" or dqm2_ekt[:4] != b"EKT\x00":
        raise ValueError("unexpected EnmyKindTbl header")
    if len(orig_ekt) != 8 + 512 * ROW_SIZE:
        raise ValueError(f"unexpected J2P EnmyKindTbl size {len(orig_ekt)}")
    if len(dqm2_ekt) != 8 + 1024 * DQM2_ROW_SIZE:
        raise ValueError(f"unexpected DQM2 EnmyKindTbl size {len(dqm2_ekt)}")

    trait_by_norm, skill_by_norm, _, dqm2_skills, dqm2_traits = load_tables()
    jp_traits = read_lines(STRINGS / "msg_tokusei.txt")
    ekt_path = data_dir / "EnmyKindTbl.bin"
    ekt = bytearray(orig_ekt)

    infos = []
    for entry in manifest["monsters"]:
        row, info = build_row(entry, manifest, orig_ekt, dqm2_ekt, trait_by_norm, skill_by_norm,
                              dqm2_skills, dqm2_traits, jp_traits)
        slot = entry["slot"]
        ekt[8 + slot * ROW_SIZE:8 + (slot + 1) * ROW_SIZE] = row
        infos.append(info)

    ekt_path.write_bytes(ekt)
    return infos


def patch_names(data_dir: Path, manifest) -> None:
    sys.path.insert(0, str(REPO / "Pro_Tools"))
    try:
        import msgtool
    finally:
        sys.path.pop(0)

    lines = read_lines(STRINGS / "msg_monstername.txt")
    if len(lines) <= 512:
        raise ValueError(f"unexpected msg_monstername line count {len(lines)}")
    for entry in manifest["monsters"]:
        lines[entry["slot"]] = entry["name"]

    encode = msgtool.build_encoder(msgtool.load_table())
    entries = []
    for line in lines:
        try:
            entries.append(encode(line))
        except ValueError as exc:
            raise ValueError(f"failed to encode monster name line {line!r}: {exc}") from exc
    payload = msgtool.join_entries(entries)
    header = (STRINGS / "msg_monstername.fpkhdr").read_bytes()
    (data_dir / "msg_monstername.binA").write_bytes(msgtool.fpk_wrap(header, payload))


def patch_kind_recipes(data_dir: Path, manifest) -> int:
    path = data_dir / "CombinationKindTbl.bin"
    data = path.read_bytes()
    records = []
    for off in range(0, len(data) - 5, 6):
        res, p1, p2 = struct.unpack_from("<3H", data, off)
        if res == 0xFFFF:
            break
        records.append((res, p1, p2))
    existing = {r[0] for r in records}
    added = 0
    for rec in manifest.get("recipes_kind", []):
        if rec["result"] in existing:
            continue
        p1, p2 = rec["parents"]
        records.append((rec["result"], p1, p2))
        existing.add(rec["result"])
        added += 1
    out = bytearray()
    for res, p1, p2 in records:
        out.extend(struct.pack("<3H", res, p1, p2))
    out.extend(struct.pack("<3H", 0xFFFF, 0xFFFF, 0xFFFF))
    path.write_bytes(out)
    return added


def patch_4g_recipes(data_dir: Path, manifest) -> int:
    path = data_dir / "Combination4GTbl.bin"
    data = path.read_bytes()
    records = []
    for off in range(0, len(data) - 9, 10):
        vals = struct.unpack_from("<5H", data, off)
        if vals[0] == 0xFFFF:
            break
        records.append(vals)
    existing = {r[0] for r in records}
    added = 0
    for rec in manifest.get("recipes_4g", []):
        if rec["result"] in existing:
            continue
        parents = rec["parents"]
        if len(parents) != 4:
            raise ValueError("4g recipe needs exactly 4 parents")
        records.append((rec["result"], *parents))
        existing.add(rec["result"])
        added += 1
    out = bytearray()
    for vals in records:
        out.extend(struct.pack("<5H", *vals))
    out.extend(struct.pack("<5H", 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF))
    path.write_bytes(out)
    return added


def rebuild_rom(pro_rom: Path, output: Path) -> None:
    ndstool = REPO / "ndstool.exe"
    if not ndstool.is_file():
        ndstool = REPO / "Database" / "ndstool.exe"
    if not ndstool.is_file():
        raise FileNotFoundError("ndstool.exe not found")
    cmd = [
        str(ndstool), "-c", str(output),
        "-7", str(pro_rom / "arm7.bin"),
        "-9", str(pro_rom / "arm9.bin"),
        "-d", str(pro_rom / "data_dir"),
        "-y", str(pro_rom / "overlay_dir"),
        "-t", str(pro_rom / "banner.bin"),
        "-h", str(pro_rom / "header.bin"),
        "-y7", str(pro_rom / "y7.bin"),
        "-y9", str(pro_rom / "y9.bin"),
        "-o", str(pro_rom / "logo.bin"),
    ]
    print("Rebuilding:", " ".join(cmd))
    subprocess.run(cmd, check=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", type=Path, default=ROOT / "hack" / "wave1.json")
    ap.add_argument("--pro-rom", type=Path, default=ROOT / "work" / "GUI_WORK" / "Pro_ROM")
    ap.add_argument("--output", type=Path, default=ROOT / "out" / "DQMJ2P_Wave1.nds")
    ap.add_argument("--no-rebuild", action="store_true")
    args = ap.parse_args()

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    pro_rom = args.pro_rom.resolve()
    data_dir = pro_rom / "data_dir"
    if not (data_dir / "EnmyKindTbl.bin").is_file():
        raise SystemExit(f"data_dir not found: {data_dir} (run tools/build_base.py first)")
    if not (REPO / "Pro_Tools" / "Pro_ARM9.bin").is_file():
        raise SystemExit("Pro_Tools/Pro_ARM9.bin missing; run tools/build_base.py first")

    infos = patch_ekt(data_dir, manifest)
    patch_names(data_dir, manifest)
    nk = patch_kind_recipes(data_dir, manifest)
    n4 = patch_4g_recipes(data_dir, manifest)

    print(f"Patched {len(infos)} monster slots from {args.manifest.name}")
    for info in infos:
        print(f"  slot {info['slot']:3d} <- DQM2 {info['source_id']} {info['source_name']}: "
              f"flags={info['flags']} model={info['model']} stats={info['stats']} "
              f"skill={info['skill_name']}->{info['skill_id']} traits={info['trait_ids']} clvl={info['creation_level']}")
    print(f"Added recipes: kind={nk}, 4g={n4}")
    print(f"Updated name bank: {data_dir / 'msg_monstername.binA'}")

    if not args.no_rebuild:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        rebuild_rom(pro_rom, args.output.resolve())
        print(f"Done: {args.output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
