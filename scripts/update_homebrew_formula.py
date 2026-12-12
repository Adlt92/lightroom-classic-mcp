#!/usr/bin/env python3
"""Point the Homebrew formula to a published source archive."""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

FORMULA = Path(__file__).resolve().parent.parent / "Formula" / "lightroom-classic-mcp.rb"


def main() -> int:
    if len(sys.argv) != 3:
        print("Usage: update_homebrew_formula.py <release-url> <source-zip-path>", file=sys.stderr)
        return 1
    url, archive = sys.argv[1], Path(sys.argv[2])
    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    text = FORMULA.read_text(encoding="utf-8")
    text, urls = re.subn(r'^  url ".*"$', f'  url "{url}"', text, flags=re.M)
    text, sums = re.subn(r'^  sha256 ".*"$', f'  sha256 "{checksum}"', text, flags=re.M)
    if (urls, sums) != (1, 1):
        print(f"{FORMULA} does not have one url and one sha256", file=sys.stderr)
        return 1
    FORMULA.write_text(text, encoding="utf-8")
    print(f"Updated {FORMULA}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
