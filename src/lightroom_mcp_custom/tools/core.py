"""Status, finding photos, looking at them, undo."""

from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
import os
import time
import unicodedata
from pathlib import Path
from typing import Any, Literal

from .. import images
from ..runtime import LONG_TIMEOUT_S, READ_ONLY, call, call_on, text, tool
from ..sdk import Image

PREVIEW_TIMEOUT_S = 60.0
# One preview call covers 12 photos, so this many photos take about 10 calls.
MAX_ANALYZED = 120


def normalize_photo_for_inspection(photo: dict[str, Any]) -> dict[str, Any]:
    """Add whether the original file can be opened from this computer."""
    path_value = photo.get("path")
    file_path = Path(path_value).expanduser() if isinstance(path_value, str) and path_value else None
    exists = bool(file_path and file_path.exists())
    readable = bool(exists and file_path and os.access(file_path, os.R_OK))
    file_size = None
    if readable and file_path is not None:
        try:
            file_size = file_path.stat().st_size
        except OSError:
            file_size = None
    return {
        **photo,
        "inspection": {
            "source": "lightroom-path",
            "path": str(file_path) if file_path else None,
            "file_exists": exists,
            "is_readable": readable,
            "is_inspectable": readable,
            "suffix": file_path.suffix.lower() if file_path else None,
            "mime_type": mimetypes.guess_type(str(file_path))[0] if file_path else None,
            "file_size_bytes": file_size,
        },
    }


@tool("core")
async def lightroom_ping() -> dict[str, Any]:
    """Check that Lightroom answers."""
    return await call("system.ping")


@tool("core")
async def lightroom_status() -> dict[str, Any]:
    """Get the Lightroom and plugin versions, the open catalog and the log file."""
    return {**await call("system.status"), "read_only": READ_ONLY}


@tool("core")
async def lightroom_list_commands() -> dict[str, Any]:
    """List the commands the plugin accepts, and which of them write."""
    return await call("system.list_commands")


@tool("core")
async def get_catalog_info() -> dict[str, Any]:
    """Get the open catalog's path and number of photos."""
    return await call("catalog.info")


@tool("core")
async def get_selected_photos(limit: int = 200, offset: int = 0) -> dict[str, Any]:
    """List the photos selected in Lightroom, with IDs and main metadata.

    Returns an empty list when nothing is selected.
    """
    return await call("catalog.get_selected_photos", {"limit": limit, "offset": offset})


@tool("core")
async def get_active_photo() -> dict[str, Any]:
    """Get the active photo, the most selected one in Lightroom."""
    return await call("catalog.get_active_photo")


@tool("core")
async def get_active_photo_file() -> dict[str, Any]:
    """Get the active photo, plus whether its original file can be opened here."""
    response = await get_active_photo()
    return {**response, "photo": normalize_photo_for_inspection(response["photo"])}


@tool("core")
async def get_selected_photo_files(limit: int = 200) -> dict[str, Any]:
    """List the selected photos, plus whether their original files can be opened here."""
    response = await get_selected_photos(limit=limit)
    photos = [normalize_photo_for_inspection(photo) for photo in response.get("photos") or []]
    return {**response, "photos": photos}


@tool("core")
async def find_photo_by_path(path: str) -> dict[str, Any]:
    """Find one photo of the catalog by the full path of its file."""
    text(path, "path")
    # macOS can store "é" as one character or two. The catalog holds one of them.
    spellings = {unicodedata.normalize(form, path) for form in ("NFC", "NFD")} - {path}
    return await call(
        "catalog.find_photo_by_path",
        {"path": path, "alternate_path": next(iter(spellings), None)},
    )


@tool("core")
async def search_photos(
    text: str | None = None,
    filename: str | None = None,
    keywords: list[str] | None = None,
    min_rating: int | None = None,
    max_rating: int | None = None,
    flag: Literal["pick", "reject", "none"] | None = None,
    label: Literal["red", "yellow", "green", "blue", "purple", "none"] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    camera: str | None = None,
    lens: str | None = None,
    min_iso: int | None = None,
    max_iso: int | None = None,
    min_focal_length: float | None = None,
    max_focal_length: float | None = None,
    folder: str | None = None,
    collection: str | None = None,
    file_type: Literal["RAW", "DNG", "JPG", "TIFF", "PNG", "PSD", "PSB", "VIDEO", "AVIF", "JXL"]
    | None = None,
    edited: bool | None = None,
    sort: Literal["captureTime", "fileName", "extension"] = "captureTime",
    ascending: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Search the whole catalog. All given filters must match.

    text looks in every searchable field. Dates are YYYY-MM-DD and both ends are
    included. camera and lens must be the full name as Lightroom shows it.
    """
    # Every argument is a filter or an option with the same name in the plugin.
    return await call("catalog.search", dict(locals()), timeout_s=90.0)


@tool("core")
async def list_folders(max_depth: int = 3, with_counts: bool = False) -> dict[str, Any]:
    """List the catalog's folders. with_counts is slower on a large catalog."""
    return await call(
        "catalog.list_folders", {"max_depth": max_depth, "with_counts": with_counts}, 90.0
    )


@tool("core")
async def get_folder_photos(
    path: str, include_subfolders: bool = False, limit: int = 50, offset: int = 0
) -> dict[str, Any]:
    """List the photos of one folder of the catalog."""
    return await call(
        "catalog.get_folder_photos",
        {
            "path": text(path, "path"),
            "include_subfolders": include_subfolders,
            "limit": limit,
            "offset": offset,
        },
    )


@tool("core", write=True)
async def select_photos(local_ids: list[int], show_all_photos: bool = False) -> dict[str, Any]:
    """Select photos in Lightroom, to show them to the user.

    A photo outside the folder or collection on screen cannot be selected:
    show_all_photos=True switches the view to the whole catalog first.
    """
    return await call_on("catalog.select_photos", local_ids, {"show_all_photos": show_all_photos})


@tool("core", structured_output=False)
async def get_photo_previews(
    local_ids: list[int] | None = None, all_selected: bool = False, size: int | None = None
) -> list[Any]:
    """Show photos as Lightroom renders them, edits included. Works for RAW files.

    Shows the active photo by default. Pass local_ids, or all_selected=True, for
    several photos: at most 12 per call, the rest is listed as remaining_ids.
    size is the long edge in pixels, 64 to 2048 (default 1024, or 512 for several).
    """
    response = await call_on(
        "catalog.get_previews",
        local_ids,
        {"all_selected": all_selected, "size": size},
        PREVIEW_TIMEOUT_S,
    )
    several = all_selected or len(local_ids or []) > 1
    edge = max(64, min(2048, size or (512 if several else 1024)))
    out: list[Any] = []
    for preview in response["previews"]:
        title = f"local_id {preview['local_id']} - {preview.get('file_name')}"
        if "data" in preview:
            jpeg = images.fit(base64.b64decode(preview["data"]), edge)
            out += [title, Image(data=jpeg, format="jpeg")]
        else:
            out.append(f"{title}: no preview ({preview.get('error')})")
    for name in ("remaining_ids", "missing_ids"):
        if response.get(name):
            out.append(f"{name}: {response[name]}")
    return out


async def _measured(
    local_ids: list[int] | None, most: int = MAX_ANALYZED, size: int = 1024
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Measure photos through their previews, and list those that could not be."""
    measured: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    missing: list[int] = []
    waiting = local_ids
    selection = local_ids is None
    while True:
        response = await call_on(
            "catalog.get_previews",
            waiting,
            {"all_selected": selection, "size": size},
            PREVIEW_TIMEOUT_S,
        )
        missing += response.get("missing_ids") or []
        for preview in response["previews"]:
            if "data" not in preview:
                failures.append({"local_id": preview["local_id"], "error": preview.get("error")})
                continue
            measured.append(
                {
                    "local_id": preview["local_id"],
                    "file_name": preview.get("file_name"),
                    "capture_time": preview.get("capture_time"),
                    "stats": images.measure(base64.b64decode(preview["data"])),
                }
            )
        waiting, selection = response.get("remaining_ids") or [], False
        if not waiting or not response["previews"] or len(measured) + len(failures) >= most:
            break
    return measured, {"failures": failures, "missing_ids": missing, "remaining_ids": waiting}


@tool("core")
async def get_photo_stats(local_ids: list[int] | None = None) -> dict[str, Any]:
    """Measure brightness, contrast, clipped areas and sharpness, edits included.

    brightness goes from 0 to 255. sharpness only compares photos of one scene: a
    plain wall scores low even in focus.
    """
    measured, rest = await _measured(local_ids)
    photos = [
        {
            "local_id": photo["local_id"],
            "file_name": photo["file_name"],
            **photo["stats"].as_dict(),
        }
        for photo in measured
    ]
    return {"count": len(photos), "photos": photos, **rest}


# The sliders that matter to judge an edit.
_REVIEWED = (
    "Temperature Tint WhiteBalance Exposure2012 Contrast2012 Highlights2012 Shadows2012 "
    "Whites2012 Blacks2012 Texture Clarity2012 Dehaze Vibrance Saturation CameraProfile "
    "ConvertToGrayscale LensProfileEnable AutoLateralCA HasCrop"
).split()


@tool("core", structured_output=False)
async def review_photos(local_ids: list[int] | None = None) -> list[Any]:
    """Gather what is needed to propose edits: image, measurements, main sliders.

    Up to 6 photos: the active one by default. Changes nothing. starting_points are
    computed from brightness alone: look at the image, keep those that suit the
    subject, and add your own.
    """
    if local_ids is not None and len(local_ids) > 6:
        raise ValueError("review at most 6 photos at a time")
    response = await call_on(
        "catalog.get_previews", local_ids, {"all_selected": False, "size": 1024}, PREVIEW_TIMEOUT_S
    )
    out: list[Any] = []
    for preview in response["previews"]:
        photo_id = preview["local_id"]
        if "data" not in preview:
            out.append(f"local_id {photo_id}: no preview ({preview.get('error')})")
            continue
        jpeg = base64.b64decode(preview["data"])
        stats = images.measure(jpeg)
        found = await call("develop.get_settings", {"local_ids": [photo_id]})
        settings = found["settings"]
        report = {
            "local_id": photo_id,
            "file_name": preview.get("file_name"),
            "measured": stats.as_dict(),
            "settings": {key: settings[key] for key in _REVIEWED if key in settings},
            "masks": len(settings.get("MaskGroupBasedCorrections") or []),
            "starting_points": images.starting_points(stats, settings),
        }
        out += [json.dumps(report, ensure_ascii=False), Image(data=jpeg, format="jpeg")]
    for name in ("remaining_ids", "missing_ids"):
        if response.get(name):
            out.append(f"{name}: {response[name]}")
    return out


@tool("core")
async def suggest_culling(
    local_ids: list[int] | None = None, keep_per_burst: int = 1, max_gap_seconds: float = 3.0
) -> dict[str, Any]:
    """Find bursts of near-identical photos and propose which to keep. Changes nothing.

    Ranks each burst by sharpness and clipped areas. It does not see closed eyes or
    expressions: look at the previews, then let the user decide before set_pick_status
    or set_rating.
    """
    if keep_per_burst < 1:
        raise ValueError("keep_per_burst must be at least 1")
    measured, rest = await _measured(local_ids)
    bursts = images.suggest_culling(
        measured, keep_per_burst=keep_per_burst, max_gap_s=max_gap_seconds
    )
    return {"analyzed": len(measured), "burst_count": len(bursts), "bursts": bursts, **rest}


@tool("core")
async def find_look_alikes(
    local_ids: list[int] | None = None, min_similarity: float = 0.9, limit: int = 50
) -> dict[str, Any]:
    """Find photos that look the same, whatever their file, size or date. Changes nothing.

    Catches what find_duplicates cannot: an edited export brought back into the catalog,
    a copy with another name, the same scene shot twice. Compares up to 500 photos as
    Lightroom renders them; a strong crop or turn hides a look-alike. min_similarity goes
    from 0.8, loose, to 1, the same picture. Show the groups to the user before removing
    anything: best is only the sharpest.
    """
    if not 0.8 <= min_similarity <= 1:
        raise ValueError("min_similarity goes from 0.8 to 1")
    measured, rest = await _measured(local_ids, most=500, size=512)
    groups = images.group_look_alikes(measured, min_similarity)
    shown = []
    for group in groups[:limit]:
        ranked = sorted(group, key=lambda photo: images.keeper_score(photo["stats"]), reverse=True)
        shown.append(
            {
                "best": ranked[0]["local_id"],
                "photos": [
                    {
                        "local_id": photo["local_id"],
                        "file_name": photo.get("file_name"),
                        "capture_time": photo.get("capture_time"),
                        "similarity": round(images.similarity(ranked[0]["stats"], photo["stats"]), 2),
                    }
                    for photo in ranked
                ],
            }
        )
    return {"analyzed": len(measured), "group_count": len(groups), "groups": shown, **rest}


@tool("core", write=True)
async def undo() -> dict[str, Any]:
    """Undo the last action in Lightroom, including one made by the user."""
    return await call("system.undo")


@tool("core", write=True)
async def redo() -> dict[str, Any]:
    """Redo the last undone action in Lightroom."""
    return await call("system.redo")


@tool("core")
async def get_write_result(request_id: str, wait_seconds: float = 0) -> dict[str, Any]:
    """Say how a change ended when its reply was lost: running, done, failed or unknown.

    request_id comes from the error that said the outcome was unknown. wait_seconds, up to
    50, waits for a change that is still running. Lightroom keeps this for 15 minutes.
    """
    deadline = time.monotonic() + min(max(wait_seconds, 0), 50)
    while True:
        found = await call("system.write_result", {"request_id": text(request_id, "request_id")})
        if found["state"] != "running" or time.monotonic() >= deadline:
            return found
        await asyncio.sleep(1)


@tool("core")
async def can_undo() -> dict[str, Any]:
    """Check whether undo and redo are available."""
    return await call("system.can_undo")


@tool("core", write=True, destructive=True)
async def send_raw_lightroom_command(
    command: str, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Send a command straight to the plugin, for debugging. Prefer the other tools."""
    return await call(text(command, "command"), params, LONG_TIMEOUT_S)
