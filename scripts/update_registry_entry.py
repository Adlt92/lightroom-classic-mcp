#!/usr/bin/env python3
"""Point the MCP Registry entry, server.json, to the .mcpb file of a published release.

    python3 scripts/update_registry_entry.py dist/lightroom-classic-mcp-X.Y.Z.mcpb

Then publish it with the registry's own tool: mcp-publisher login github, mcp-publisher publish.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ENTRY = Path(__file__).resolve().parent.parent / "server.json"
RELEASES = "https://github.com/Adlt92/lightroom-classic-mcp/releases/download"


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: update_registry_entry.py <path to the .mcpb file>", file=sys.stderr)
        return 1
    bundle = Path(sys.argv[1])
    found = re.fullmatch(r"lightroom-classic-mcp-(\d+\.\d+\.\d+)\.mcpb", bundle.name)
    if not found or not bundle.is_file():
        print(f"{bundle} is not a lightroom-classic-mcp-X.Y.Z.mcpb file", file=sys.stderr)
        return 1
    version = found[1]
    entry = json.loads(ENTRY.read_text(encoding="utf-8"))
    entry["version"] = version
    (package,) = entry["packages"]
    package["identifier"] = f"{RELEASES}/v{version}/{bundle.name}"
    package["fileSha256"] = hashlib.sha256(bundle.read_bytes()).hexdigest()
    ENTRY.write_text(json.dumps(entry, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Updated {ENTRY} for {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
