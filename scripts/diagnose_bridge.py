#!/usr/bin/env python3
"""Check the link to Lightroom step by step. Reads only."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from lightroom_mcp_custom.bridge import (
    LEGACY_PORT_FILE,
    AsyncLightroomBridge,
    BridgeConfig,
    BridgeError,
)


def check_port_file(path: Path) -> bool:
    print(f"1. Port file: {path}")
    try:
        ports = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print("   MISSING. The plugin writes it when Lightroom loads the plugin.")
        if LEGACY_PORT_FILE.exists():
            print(f"   {LEGACY_PORT_FILE} exists: an older plugin is loaded.")
            print("   Run scripts/install_plugin.sh, then quit and reopen Lightroom Classic.")
        return False
    except ValueError as exc:
        print(f"   UNREADABLE: {exc}")
        return False
    # The token is a secret of this session, so it is not printed.
    token = "present" if ports.get("token") else "MISSING"
    print(f"   OK. plugin {ports.get('version')}, token {token}")
    return True


async def check_bridge(config: BridgeConfig) -> bool:
    bridge = AsyncLightroomBridge(config)
    try:
        for step, label in ((2, "Connection"), (3, "Connection after a disconnect")):
            print(f"{step}. {label}")
            status = await bridge.send_command("system.status")
            print(
                f"   OK. Lightroom {status.get('lightroom_version')}, "
                f"plugin {status.get('plugin_version')}, catalog {status.get('catalog')}"
            )
            await bridge.close()
        return True
    except BridgeError as exc:
        print(f"   FAILED: {exc}")
        return False
    finally:
        await bridge.close()


async def main() -> int:
    config = BridgeConfig()
    ok = check_port_file(config.port_file) and await check_bridge(config)
    print("Everything works." if ok else "Not working yet: see above.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
