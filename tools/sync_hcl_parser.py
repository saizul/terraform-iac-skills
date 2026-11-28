#!/usr/bin/env python3
"""Keep the embedded HCL parser identical in every skill script that reads .tf files.

Each skill must stay copyable on its own, so the small HCL parser is embedded in every
script that needs it, between the markers "# --- hcl-parser start" and
"# --- hcl-parser end ---". The copy in the security scanner is the source of truth.

Usage:
  python tools/sync_hcl_parser.py           # copy the canonical parser into every script
  python tools/sync_hcl_parser.py --check   # exit 1 if any copy differs (used by tests/CI)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CANONICAL = ROOT / "skills" / "terraform-security-scan" / "scripts" / "hcl_security_scan.py"
START = "# --- hcl-parser start"
END = "# --- hcl-parser end ---\n"


def section(text: str) -> tuple[int, int]:
    a = text.index(START)
    b = text.index(END, a) + len(END)
    return a, b


def copies(root: Path | None = None) -> list[Path]:
    root = root or ROOT
    return sorted(p for p in (root / "skills").glob("*/scripts/*.py") if START in p.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--check", action="store_true", help="only report copies that differ")
    args = p.parse_args(argv)
    canon_text = CANONICAL.read_text(encoding="utf-8")
    a, b = section(canon_text)
    canon = canon_text[a:b]
    differ = []
    for path in copies(ROOT):
        text = path.read_text(encoding="utf-8")
        x, y = section(text)
        if text[x:y] != canon:
            differ.append(path)
            if not args.check:
                path.write_text(text[:x] + canon + text[y:], encoding="utf-8")
    for path in differ:
        print(f"{'DIFFERS' if args.check else 'updated'} {path}")
    if not differ:
        print("OK: all HCL parser copies are identical")
    return 1 if (differ and args.check) else 0


if __name__ == "__main__":
    sys.exit(main())
