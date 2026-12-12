"""What several test files share: the MCP tools on top of the fake Lightroom."""

from __future__ import annotations

import io
from typing import Any

import pytest
from lua_plugin import LuaPlugin
from PIL import Image

from lightroom_mcp_custom import runtime
from lightroom_mcp_custom.bridge import BridgeCommandError
from lightroom_mcp_custom.server import mcp


class LuaBridge:
    """Stands in for the sockets: hands each command to the Lua plugin."""

    def __init__(self, plugin: LuaPlugin) -> None:
        self.plugin = plugin

    async def send_command(self, command: str, params: Any = None, timeout_s: Any = None) -> Any:
        reply = self.plugin.raw(command, params)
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
    return (await mcp.call_tool(tool, arguments))[1]


def plain(color: Any, size: tuple[int, int] = (300, 200)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG", quality=95)
    return out.getvalue()
