"""What several test files share: the MCP tools on top of the fake Lightroom."""

from __future__ import annotations

import io
import re
from typing import Any

import pytest
from lua_plugin import CATALOG, LuaPlugin
from PIL import Image

from lightroom_mcp_custom import runtime
from lightroom_mcp_custom.bridge import PINNED_CATALOG, BridgeCommandError
from lightroom_mcp_custom.server import mcp


class LuaBridge:
    """Stands in for the sockets: hands each command to the Lua plugin."""

    def __init__(self, plugin: LuaPlugin) -> None:
        self.plugin = plugin
        self.catalog = CATALOG

    async def send_command(self, command: str, params: Any = None, timeout_s: Any = None) -> Any:
        expected = PINNED_CATALOG.get() or self.catalog
        reply = self.plugin.raw(command, params, expected_catalog=expected)
        if not reply["success"]:
            raise BridgeCommandError(reply["error"]["message"])
        return reply["result"]


@pytest.fixture
def lr(monkeypatch: pytest.MonkeyPatch) -> LuaPlugin:
    plugin = LuaPlugin(photos=3)
    monkeypatch.setattr(runtime, "bridge", LuaBridge(plugin))
    return plugin


async def use(tool: str, /, **arguments: Any) -> Any:
    """Call a tool and return its structured result."""
    result = await mcp.call_tool(tool, arguments)
    return result[1] if isinstance(result, tuple) else result.structured_content


async def shown(tool: str, /, **arguments: Any) -> list[Any]:
    """Call a tool and return the texts and images it gives."""
    result = await mcp.call_tool(tool, arguments)
    return list(result if isinstance(result, (list, tuple)) else result.content)


def either(item: Any, name: str) -> Any:
    """Read a field that mcp 2 spells in snake case."""
    snake = re.sub("[A-Z]", lambda found: "_" + found[0].lower(), name)
    return getattr(item, snake) if hasattr(item, snake) else getattr(item, name)


def plain(color: Any, size: tuple[int, int] = (300, 200)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG", quality=95)
    return out.getvalue()
