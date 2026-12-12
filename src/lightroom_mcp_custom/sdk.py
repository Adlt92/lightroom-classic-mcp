"""The parts of the mcp package this server uses, under one name for versions 1 and 2."""

from __future__ import annotations

try:
    from mcp.server.mcpserver import Image
    from mcp.server.mcpserver import MCPServer as Server
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    from mcp.server.fastmcp import FastMCP as Server  # type: ignore[assignment]
    from mcp.server.fastmcp import Image  # type: ignore[assignment]
    from mcp.server.fastmcp.exceptions import ToolError  # type: ignore[assignment]

from mcp.types import ToolAnnotations

__all__ = ["Image", "Server", "ToolAnnotations", "ToolError"]
