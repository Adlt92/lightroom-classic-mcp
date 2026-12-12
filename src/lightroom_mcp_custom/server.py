"""Entry point of the MCP server. The tools live in the tools package."""

from __future__ import annotations

import logging
import os

from . import installer, tools  # noqa: F401  (registers the tools)
from .runtime import bridge, mcp
from .tools.core import get_active_photo_file, get_selected_photo_files
from .tools.core import normalize_photo_for_inspection as _normalize_photo_for_inspection

__all__ = [
    "_normalize_photo_for_inspection",
    "bridge",
    "get_active_photo_file",
    "get_selected_photo_files",
    "main",
    "mcp",
]


def main() -> None:
    transport = os.getenv("LIGHTROOM_MCP_TRANSPORT", "stdio")
    if transport not in {"stdio", "sse", "streamable-http"}:
        raise ValueError("LIGHTROOM_MCP_TRANSPORT must be stdio, sse, or streamable-http")
    if os.getenv("LIGHTROOM_INSTALL_PLUGIN") == "1":
        # A plugin that cannot be copied must not take the tools away with it.
        try:
            installer.main()
        except OSError as exc:
            logging.getLogger(__name__).error("The plugin was not installed: %s", exc)
    mcp.run(transport=transport)


if __name__ == "__main__":
    main()
