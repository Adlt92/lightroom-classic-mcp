"""Gets previews for the tools that work from what a photo looks like."""

from __future__ import annotations

import asyncio
import base64
from typing import Any

from .runtime import call

_TIMEOUT_S = 60.0
_ATTEMPTS = 8


async def preview(local_id: int, size: int = 700, *, stale: bytes | None = None) -> bytes:
    """Return a JPEG of a photo.

    Right after a change, Lightroom has no preview for a moment or still gives the one
    from before. Pass that one as stale to wait for the next, for a few seconds.
    """
    data = b""
    problem: Any = None
    for attempt in range(_ATTEMPTS):
        if attempt or stale is not None:
            await asyncio.sleep(0.8)
        found = await call(
            "catalog.get_previews", {"local_ids": [local_id], "size": size}, _TIMEOUT_S
        )
        shown = found["previews"][0] if found["previews"] else {}
        if "data" in shown:
            data = base64.b64decode(shown["data"])
            if data != stale:
                return data
        problem = shown.get("error")
    if not data:
        raise RuntimeError(f"Lightroom gave no preview of photo {local_id}: {problem}")
    return data
