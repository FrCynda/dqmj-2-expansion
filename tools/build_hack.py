#!/usr/bin/env python3
"""Rebuild the translated base ROM, apply the monster backport hack, and repack.

Equivalent to running:
    python tools/build_base.py --force
    python tools/apply_hack.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    base = [sys.executable, str(ROOT / "tools" / "build_base.py"), "--force"]
    if subprocess.call(base, cwd=str(ROOT)) != 0:
        return 1
    hack = [sys.executable, str(ROOT / "tools" / "apply_hack.py")]
    return subprocess.call(hack, cwd=str(ROOT))


if __name__ == "__main__":
    raise SystemExit(main())
