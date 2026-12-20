"""What every tool module shares: the server, the bridge and the tool decorator."""

from __future__ import annotations

import functools
import logging
import os
import time
from collections.abc import Callable
from typing import Any

from .bridge import AsyncLightroomBridge, BridgeConfig, BridgeError
from .sdk import Server, ToolAnnotations, ToolError
from .validators import validate_local_ids

LOG_LEVEL = os.getenv("LIGHTROOM_MCP_LOG_LEVEL", "INFO").upper()
logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO))

TOOLSETS = ("core", "develop", "metadata", "organize", "masks", "ai", "output", "capture")

# The plugin gives itself 240 s for work that opens photos one by one, and the
# last photo may run over.
LONG_TIMEOUT_S = 330.0


def _read_only() -> bool:
    return os.getenv("LIGHTROOM_MCP_READ_ONLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def _enabled_toolsets() -> frozenset[str]:
    raw = os.getenv("LIGHTROOM_MCP_TOOLSETS", "all")
    names = {name.strip().lower() for name in raw.split(",") if name.strip()}
    if not names or "all" in names:
        return frozenset(TOOLSETS)
    unknown = names - set(TOOLSETS)
    if unknown:
        raise ValueError(
            f"LIGHTROOM_MCP_TOOLSETS: unknown {', '.join(sorted(unknown))}. "
            f"Available: all, {', '.join(TOOLSETS)}"
        )
    return frozenset(names | {"core"})


READ_ONLY = _read_only()
ENABLED_TOOLSETS = _enabled_toolsets()

INSTRUCTIONS = """\
Controls Adobe Lightroom Classic through a plugin on this computer.

## Which photos
- Without local_ids, a tool acts on the photos selected in Lightroom. With nothing
  selected, it changes nothing and says so.
- IDs only mean something in the catalog they were read from. After a catalog switch,
  read the photos again.
- Results list what was really changed: check not_applied, failures and missing_ids.

## Editing
1. Look first: get_photo_previews shows photos as Lightroom renders them, RAW included.
2. Read get_develop_settings, then change several sliders in one apply_develop_settings.
3. Look again with get_photo_previews to judge the result.
Plain names (Exposure, Highlights, Clarity...) work for every photo: they are translated
to the keys of its process version. Use list_develop_groups for names and ranges.
- Temperature is in kelvin for raw files (1500 to 50000) but -100 to 100 for JPEG, TIFF
  and PNG.
- Glow, Projection (ReshapeAmount) and HDR are ordinary develop settings.
- Before a large change, create_snapshot gives the user a way back.
- Asked what to change, use review_photos: it shows the photo, measures it and lists
  starting points. Judge with the image, propose, and write once the user agrees.
- For work in several steps, start_edit_session keeps the photo as it is, show_edit_session
  puts before and now side by side, and end_edit_session keeps the result or goes back.
- compare_edits shows several edits or presets of a photo side by side and changes nothing:
  use it to let the user choose.
- analyze_editing_style gives the user's usual values. Propose edits close to them.
- create_lightroom_preset saves the look of an edited photo, to apply to others.
- For local changes, create_mask takes gradients, brushes, ranges, people and landscape
  parts in one call. Place them from a preview, then look at the result.

## Catalog
- To write keywords or captions from what you see, look at the previews, propose them as a
  list, and write once the user agrees. Use list_keywords to reuse the user's own words.
- set_private_notes keeps the reasons of a selection without touching ratings.

## Output
Books, contact sheets and slideshows are files made by this server. In Lightroom's own
Book, Print and Slideshow modules, open_lightroom_module prepares the photos and the
user does the rest.

## Long work
start_job runs an export, AI work or a book in the background, for many photos. get_job tells
how far it is, and cancel_job stops it. Tell the user, and do something else meanwhile.

## Care
- Ask the user before any call that needs confirm=true, and before remove_distracting_people
  with apply=true: it can use their Adobe generative credits.
- suggest_culling only proposes. Let the user agree before writing ratings or flags.
- When a write reports that its outcome is unknown, get_write_result tells how it ended. Never send it again blindly.
- AI tools, point colors and Auto open the photo in Develop, so the user sees Lightroom move.
"""

mcp = Server(name="lightroom-classic-mcp", instructions=INSTRUCTIONS)
bridge = AsyncLightroomBridge(BridgeConfig(read_only=READ_ONLY))
# Every tool by name, for jobs.
FUNCTIONS: dict[str, Callable[..., Any]] = {}


def _refuse_unknown_arguments(name: str) -> None:
    """Make a misspelled argument an error.

    The mcp package drops it without a word, so a wrong spelling of local_ids would change
    the selected photos instead.
    """
    registered = mcp._tool_manager.get_tool(name)
    if registered is None:
        raise RuntimeError(f"tool {name} was not registered")
    model = registered.fn_metadata.arg_model
    model.model_config["extra"] = "forbid"
    model.model_rebuild(force=True)
    registered.parameters["additionalProperties"] = False


def _with_clear_errors(function: Callable[..., Any]) -> Callable[..., Any]:
    """Let the client read why a tool failed: mcp 2 hides every other error."""

    @functools.wraps(function)
    async def run(*args: Any, **kwargs: Any) -> Any:
        try:
            return await function(*args, **kwargs)
        except (RuntimeError, ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    return run


def tool(
    toolset: str, *, write: bool = False, destructive: bool = False, **options: Any
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a tool, unless its toolset is off or it writes in read-only mode."""
    if toolset not in TOOLSETS:
        raise ValueError(f"unknown toolset: {toolset}")

    def decorate(function: Callable[..., Any]) -> Callable[..., Any]:
        FUNCTIONS[function.__name__] = function
        if toolset in ENABLED_TOOLSETS and not (write and READ_ONLY):
            annotations = ToolAnnotations(
                readOnlyHint=not write, destructiveHint=destructive, openWorldHint=False
            )
            mcp.tool(annotations=annotations, **options)(_with_clear_errors(function))
            _refuse_unknown_arguments(function.__name__)
        return function

    return decorate


async def open_catalog() -> str:
    """Return the catalog that the IDs in use come from, for work that goes on later."""
    found = await call("catalog.info")
    return str(bridge.catalog or found["catalog"])


async def call(
    command: str,
    params: dict[str, Any] | None = None,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """Send one command, leaving out the parameters that are None."""
    payload = {key: value for key, value in (params or {}).items() if value is not None}
    try:
        return await bridge.send_command(command, params=payload, timeout_s=timeout_s)
    except BridgeError as exc:
        raise RuntimeError(str(exc)) from exc


async def call_on(
    command: str,
    local_ids: list[int] | None,
    params: dict[str, Any] | None = None,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """Send a command that acts on local_ids, or on the selection when it is None."""
    return await call(
        command, {**(params or {}), "local_ids": validate_local_ids(local_ids)}, timeout_s
    )


def merge(results: list[dict[str, Any]], failures: list[dict[str, Any]]) -> dict[str, Any]:
    """Sum up work done photo by photo, and fail when none of it worked."""
    if not results and failures:
        raise RuntimeError(f"No photo was changed. {failures[0]['error']}")
    return {"updated": len(results), "photos": results, "failures": failures}


async def each_photo(
    local_ids: list[int], work: Callable[[int], Any], budget_s: float = 240
) -> dict[str, Any]:
    """Run work(local_id) on each photo. What the time allows not is in remaining_ids."""
    started = time.monotonic()
    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    ids = list(dict.fromkeys(local_ids))
    remaining: list[int] = []
    for index, local_id in enumerate(ids):
        if index and time.monotonic() - started > budget_s:
            remaining = ids[index:]
            break
        try:
            results.append({"local_id": local_id, **await work(local_id)})
        except (RuntimeError, ValueError) as exc:
            failures.append({"local_id": local_id, "error": str(exc)})
    return {**merge(results, failures), "remaining_ids": remaining}


async def targets(local_ids: list[int] | None) -> list[int]:
    """Return local_ids, or the photos selected in Lightroom."""
    if local_ids is not None:
        return validate_local_ids(local_ids) or []
    found = await call("catalog.get_selected_photos", {"limit": 500})
    ids = [photo["local_id"] for photo in found["photos"]]
    if not ids:
        raise ValueError("No photo is selected in Lightroom. Select one, or pass local_ids.")
    if found.get("has_more"):
        raise ValueError("More than 500 photos are selected. Pass local_ids.")
    return ids


def text(value: str, name: str) -> str:
    """Require a non-empty string."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is required")
    return value
