"""Tethered shooting: a camera connected to the computer."""

from __future__ import annotations

from typing import Any

from ..runtime import call, tool


@tool("capture")
async def get_tether_status() -> dict[str, Any]:
    """Say whether a tethered shooting session is open in Lightroom."""
    return await call("tether.status")


@tool("capture", write=True)
async def start_tethered_capture() -> dict[str, Any]:
    """Start a tethered shooting session, as File > Tethered Capture does.

    Lightroom opens its window, where the user names the session and picks a folder. It
    answers nothing else until they confirm. The camera must be connected and turned on.
    """
    return await call("tether.start")


@tool("capture", write=True)
async def capture_photo(wait_seconds: int = 20) -> dict[str, Any]:
    """Take a picture with the connected camera, and return the photo once it has arrived.

    Needs an open session. Only trigger the camera when the user asks. Look at the result
    with get_photo_previews.
    """
    if not 0 <= wait_seconds <= 60:
        raise ValueError("wait_seconds goes from 0 to 60")
    return await call("tether.capture", {"wait_seconds": wait_seconds}, wait_seconds + 60.0)


@tool("capture", write=True)
async def stop_tethered_capture() -> dict[str, Any]:
    """End the tethered shooting session. The photos taken stay in the catalog."""
    return await call("tether.stop")
