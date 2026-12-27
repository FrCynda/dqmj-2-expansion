#!/usr/bin/env python3
"""Build the English-translated DQMJ2 Professional base ROM from a clean JP dump.

Wraps Saneezore/DQMJ2Pro_Translation's GUI backend so the build is reproducible:

    python tools/build_base.py
    python tools/build_base.py --new-synths --keep-work

The extracted tree is kept at work/GUI_WORK/Pro_ROM so our own tools can read
and patch data_dir, overlay_dir and arm9.bin directly.
"""
from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT / "research" / "DQMJ2Pro_Translation"
BACKEND = REPO / "Database" / "GUI_Patcher" / "GUI" / "gui_backend.py"
EXPECTED_SHA1 = "602d6271c9993072cdcfb2d60958cb7b5f534b2a"
EXPECTED_SIZE = 175_959_612


def sha1(path: Path) -> str:
    h = hashlib.sha1()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rom", type=Path, default=ROOT / "roms" / "DQMJ2P.nds")
    ap.add_argument("--output", type=Path, default=ROOT / "out" / "DQMJ2P_EN_base.nds")
    ap.add_argument("--work", type=Path, default=ROOT / "work" / "GUI_WORK")
    ap.add_argument("--new-synths", action="store_true", help="also apply the unobtainable-monster synthesis recipes")
    ap.add_argument("--xvariant-suffix", action="store_true", help="move X/XY suffix to the end of names")
    ap.add_argument("--gender-icons", action="store_true", help="use +/- polarity icons instead of gender icons")
    ap.add_argument("--xp-mult", type=float, default=None, help="XP multiplier")
    ap.add_argument("--anti-piracy", action="store_true", help="apply AP patches for original hardware")
    ap.add_argument("--force", action="store_true", help="continue even if ROM hash/size does not match the clean JP dump")
    args = ap.parse_args()

    rom = args.rom.resolve()
    output = args.output.resolve()
    work = args.work.resolve()

    if not rom.is_file():
        print(f"error: ROM not found at {rom}", file=sys.stderr)
        print("Place a clean Japanese DQMJ2 Professional dump there (see README).", file=sys.stderr)
        return 2

    digest, size = sha1(rom), rom.stat().st_size
    print(f"ROM:  {rom}")
    print(f"size: {size:,} bytes")
    print(f"sha1: {digest}")
    if digest != EXPECTED_SHA1 or size != EXPECTED_SIZE:
        msg = (
            "warning: this does not match the clean Japanese DQMJ2P dump "
            f"(expected sha1 {EXPECTED_SHA1}, {EXPECTED_SIZE:,} bytes)."
        )
        if not args.force:
            print(msg, file=sys.stderr)
            print("Re-run with --force if you are sure this is the right ROM.", file=sys.stderr)
            return 3
        print(msg)

    if not BACKEND.is_file():
        print(f"error: translation toolkit missing at {BACKEND}", file=sys.stderr)
        return 4

    output.parent.mkdir(parents=True, exist_ok=True)
    work.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable,
        str(BACKEND),
        "--rom", str(rom),
        "--output", str(output),
        "--work", str(work),
        "--keep-work",
        "--repo", str(REPO),
    ]
    if args.new_synths:
        cmd.append("--new-synths")
    if args.xvariant_suffix:
        cmd.append("--xvariant-suffix")
    if args.gender_icons:
        cmd.append("--gender-icons")
    if args.xp_mult is not None:
        cmd += ["--xp-mult", str(args.xp_mult)]
    if args.anti_piracy:
        cmd.append("--anti-piracy")

    print("Running:", " ".join(cmd))
    import os

    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    return subprocess.call(cmd, cwd=str(ROOT), env=env)


if __name__ == "__main__":
    raise SystemExit(main())
