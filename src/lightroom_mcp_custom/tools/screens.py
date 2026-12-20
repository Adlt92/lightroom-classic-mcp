"""Screens shown inside the conversation, in assistants that support MCP Apps.

One HTML page, screen.html, draws three screens: a culling board, a before and after slider,
and a check of a series. The tools also return plain data, so that an assistant without
screens still gets the answer. Pictures go to the page through get_screen_pictures, which only
the page calls, so they do not fill the conversation.
"""

from __future__ import annotations

import base64
import statistics
from collections import defaultdict
from importlib import resources
from typing import Any

from .. import images
from ..runtime import READ_ONLY, call_on, mcp, targets, tool
from . import session
from .catalog import _rows
from .core import _measured

SCREEN = "ui://lightroom-classic/screen.html"
MIME = "text/html;profile=mcp-app"
_SHOWN = {"ui": {"resourceUri": SCREEN}, "ui/resourceUri": SCREEN}
# Called by the page only: hosts with screens keep them out of the assistant's list.
_PAGE_ONLY = {"ui": {"resourceUri": SCREEN, "visibility": ["app"]}}
_MAX_BOARD = 60


def screen() -> str:
    """The page that draws the culling board, the before and after slider and the check."""
    return resources.files("lightroom_mcp_custom").joinpath("screen.html").read_text("utf-8")


try:
    mcp.resource(SCREEN, name="Lightroom screen", mime_type=MIME)(screen)
except ValueError:
    # mcp before 1.24 refuses a type with a profile: the screens then stay out, the tools work.
    mcp.resource(SCREEN, name="Lightroom screen", mime_type="text/html")(screen)


def _flag(pick: Any) -> str:
    return {1: "picked", -1: "rejected"}.get(pick, "none")


@tool("core", meta=_SHOWN)
async def show_culling_board(local_ids: list[int] | None = None) -> dict[str, Any]:
    """Show photos as a board where the user sets stars and flags, and saves them at once.

    Up to 60 photos. Bursts are grouped and their sharpest photo marked as the one to keep.
    Nothing is written until the user presses Save on the board. Where the assistant cannot
    show screens, it gets the same list: propose from it, then use set_rating and
    set_pick_status once the user agrees.
    """
    ids = (await targets(local_ids))[:_MAX_BOARD]
    rows = {row["local_id"]: row for row in await _rows(local_ids=ids)}
    measured, rest = await _measured(ids, most=_MAX_BOARD, size=512)
    keep, burst_of = set(), {}
    for number, burst in enumerate(images.suggest_culling(measured), start=1):
        keep.update(burst["keep"])
        for photo in burst["photos"]:
            burst_of[photo["local_id"]] = number
    scores = {photo["local_id"]: images.keeper_score(photo["stats"]) for photo in measured}
    photos = []
    for local_id in ids:
        row = rows.get(local_id, {})
        photos.append(
            {
                "local_id": local_id,
                "file_name": row.get("file_name"),
                "rating": row.get("rating") or 0,
                "flag": _flag(row.get("pick_status")),
                "burst": burst_of.get(local_id),
                "suggested_keep": local_id in keep,
                "sharpness": round(scores[local_id], 1) if local_id in scores else None,
            }
        )
    return {"screen": "culling", "read_only": READ_ONLY, "photos": photos, **rest}


@tool("core", meta=_SHOWN)
async def show_before_after(local_id: int) -> dict[str, Any]:
    """Show a photo of the edit session before and now, with a slider between the two.

    Needs start_edit_session first: it keeps the picture from before of the first photos.
    """
    current = session._current
    if current is None or local_id not in current.pictures:
        raise ValueError(
            "start_edit_session with this photo first: the picture from before comes from it"
        )
    changed = session._changed(current.before[local_id], await session._settings(local_id))
    return {"screen": "compare", "local_id": local_id, "changed": changed}


@tool("core", meta=_SHOWN)
async def show_batch_check(local_ids: list[int] | None = None) -> dict[str, Any]:
    """Check a series before export: photos much darker or brighter than the others,
    clipped highlights or shadows, and soft ones. Shows them on a screen, and changes nothing.
    """
    measured, rest = await _measured(local_ids, most=120, size=512)
    if not measured:
        raise RuntimeError("no photo could be measured")
    middle = statistics.median(photo["stats"].brightness for photo in measured)
    sharp = statistics.median(photo["stats"].sharpness for photo in measured)
    photos = []
    for photo in measured:
        stats, problems = photo["stats"], []
        if stats.brightness < middle - 30:
            problems.append("darker than the others")
        elif stats.brightness > middle + 30:
            problems.append("brighter than the others")
        if stats.highlights_clipped_pct > 1:
            problems.append(f"{stats.highlights_clipped_pct} % of highlights clipped")
        if stats.shadows_clipped_pct > 2:
            problems.append(f"{stats.shadows_clipped_pct} % of shadows clipped")
        if len(measured) > 2 and stats.sharpness < 0.5 * sharp:
            problems.append("softer than the others")
        photos.append(
            {
                "local_id": photo["local_id"],
                "file_name": photo.get("file_name"),
                "problems": problems,
                **stats.as_dict(),
            }
        )
    flagged = sum(bool(photo["problems"]) for photo in photos)
    return {"screen": "check", "checked": len(photos), "flagged": flagged, "photos": photos, **rest}


def _data_url(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()


@tool("core", meta=_PAGE_ONLY)
async def get_screen_pictures(
    local_ids: list[int], size: int = 360, before: bool = False
) -> dict[str, Any]:
    """Pictures for the screens of show_culling_board, show_before_after and
    show_batch_check. Only those screens call it."""
    if not 1 <= len(local_ids) <= _MAX_BOARD or not 120 <= size <= 1600:
        raise ValueError("give 1 to 60 photos, at 120 to 1600 pixels")
    pictures: dict[str, str] = {}
    if before:
        current = session._current
        for local_id in local_ids:
            if current is not None and local_id in current.pictures:
                pictures[str(local_id)] = _data_url(current.pictures[local_id])
        return {"pictures": pictures}
    found = await call_on("catalog.get_previews", local_ids, {"size": size})
    for item in found["previews"]:
        if "data" in item:
            pictures[str(item["local_id"])] = "data:image/jpeg;base64," + item["data"]
    return {"pictures": pictures, "remaining_ids": found.get("remaining_ids") or []}


@tool("metadata", write=True, meta=_PAGE_ONLY)
async def save_culling_choices(choices: list[dict[str, Any]]) -> dict[str, Any]:
    """Write the stars and flags the user set on the culling board. Only the board calls it,
    when the user presses Save. Each choice is {"local_id": 12, "rating": 4, "flag": "picked"}.
    """
    if not 1 <= len(choices) <= _MAX_BOARD:
        raise ValueError("give 1 to 60 choices")
    codes = {"picked": 1, "none": 0, "rejected": -1}
    ratings: dict[int, list[int]] = defaultdict(list)
    flags: dict[int, list[int]] = defaultdict(list)
    for choice in choices:
        local_id = int(choice["local_id"])
        if "rating" in choice:
            rating = int(choice["rating"])
            if not 0 <= rating <= 5:
                raise ValueError("ratings go from 0 to 5")
            ratings[rating].append(local_id)
        if "flag" in choice:
            if choice["flag"] not in codes:
                raise ValueError("flag is picked, none or rejected")
            flags[codes[choice["flag"]]].append(local_id)
    written = 0
    for rating, ids in ratings.items():
        done = await call_on("metadata.set_rating", ids, {"rating": rating})
        written += int(done.get("updated") or 0)
    for status, ids in flags.items():
        done = await call_on("metadata.set_pick_status", ids, {"status": status})
        written += int(done.get("updated") or 0)
    return {"saved": len(choices), "changes": written}
