"""Collections, virtual copies, import, export."""

from __future__ import annotations

from typing import Any, Literal

from .. import export_presets
from ..runtime import LONG_TIMEOUT_S, call, call_on, text, tool

EXPORT_TIMEOUT_S = 1800.0


@tool("organize")
async def list_collections() -> dict[str, Any]:
    """List collections and collection sets, with their IDs."""
    return await call("catalog.list_collections", timeout_s=90.0)


@tool("organize")
async def get_collection_photos(
    collection_id: int, limit: int = 100, offset: int = 0
) -> dict[str, Any]:
    """List the photos of a collection, smart collections included."""
    return await call(
        "catalog.get_collection_photos",
        {"collection_id": collection_id, "limit": limit, "offset": offset},
    )


@tool("organize", write=True)
async def create_collection(name: str, parent_id: int | None = None) -> dict[str, Any]:
    """Create a collection, or return the one that has this name. parent_id is a set."""
    return await call(
        "catalog.create_collection", {"name": text(name, "name"), "parent_id": parent_id}
    )


@tool("organize", write=True)
async def create_collection_set(name: str, parent_id: int | None = None) -> dict[str, Any]:
    """Create a collection set, a folder for collections."""
    return await call(
        "catalog.create_collection_set", {"name": text(name, "name"), "parent_id": parent_id}
    )


@tool("organize", write=True)
async def create_smart_collection(
    name: str, filters: dict[str, Any], parent_id: int | None = None
) -> dict[str, Any]:
    """Create a collection that fills itself. filters are those of search_photos.

    For example {"min_rating": 4, "keywords": ["concert"], "start_date": "2026-01-01"}.
    """
    if not filters:
        raise ValueError("filters cannot be empty")
    return await call(
        "catalog.create_smart_collection",
        {"name": text(name, "name"), "filters": filters, "parent_id": parent_id},
    )


@tool("organize", write=True)
async def add_to_collection(
    collection_id: int, local_ids: list[int] | None = None
) -> dict[str, Any]:
    """Add photos to a collection."""
    return await call_on("catalog.add_to_collection", local_ids, {"collection_id": collection_id})


@tool("organize", write=True)
async def remove_from_collection(
    collection_id: int, local_ids: list[int] | None = None
) -> dict[str, Any]:
    """Remove photos from a collection. They stay in the catalog."""
    return await call_on(
        "catalog.remove_from_collection", local_ids, {"collection_id": collection_id}
    )


@tool("organize", write=True, destructive=True)
async def delete_collection(collection_id: int, confirm: bool = False) -> dict[str, Any]:
    """Delete a collection or an empty set. Its photos stay in the catalog.

    Needs confirm=true, after asking the user.
    """
    return await call(
        "catalog.delete_collection", {"collection_id": collection_id, "confirm": confirm}
    )


@tool("organize", write=True)
async def create_virtual_copy(
    local_ids: list[int] | None = None, copy_name: str | None = None
) -> dict[str, Any]:
    """Create one virtual copy of each photo, 25 photos at most."""
    return await call_on(
        "catalog.create_virtual_copy", local_ids, {"copy_name": copy_name}, LONG_TIMEOUT_S
    )


@tool("organize", write=True)
async def import_photos(
    paths: list[str],
    collection_id: int | None = None,
    develop_preset_uuid: str | None = None,
    metadata_preset: str | None = None,
    stack_with: int | None = None,
) -> dict[str, Any]:
    """Add files to the catalog where they are. Nothing is copied or moved.

    develop_preset_uuid, from list_lightroom_presets, and metadata_preset, a name from
    list_metadata_presets, are applied to new photos. stack_with puts them on top of this
    photo, for a version retouched elsewhere.
    """
    if not paths:
        raise ValueError("paths cannot be empty")
    return await call(
        "catalog.import_photos",
        {
            "paths": paths,
            "collection_id": collection_id,
            "develop_preset_uuid": develop_preset_uuid,
            "metadata_preset": metadata_preset,
            "stack_with": stack_with,
        },
        LONG_TIMEOUT_S,
    )


@tool("organize")
async def list_export_presets() -> dict[str, Any]:
    """List the export presets saved in Lightroom, for export_photos."""
    presets, unreadable = export_presets.load()
    shown = ("name", "folder", "format", "destination", "usable")
    return {
        "count": len(presets),
        "presets": [{key: preset[key] for key in shown} for preset in presets],
        "unreadable": unreadable,
    }


@tool("organize", write=True, destructive=True)
async def export_photos(
    destination: str | None = None,
    local_ids: list[int] | None = None,
    preset: str | None = None,
    format: Literal["JPEG", "TIFF", "PNG", "PSD", "DNG", "AVIF", "JXL", "ORIGINAL"] | None = None,
    quality: int | None = None,
    long_edge: int | None = None,
    color_space: Literal["sRGB", "AdobeRGB", "ProPhotoRGB"] | None = None,
    sharpen: bool | None = None,
    remove_location: bool | None = None,
    watermark: str | None = None,
    on_conflict: Literal["rename", "skip", "overwrite"] = "rename",
) -> dict[str, Any]:
    """Export photos with their edits to a folder, created if needed.

    Defaults: JPEG at quality 85, full size, sRGB, sharpened for screen, location kept.
    preset is a name from list_export_presets: it sets the format, size, sharpening,
    watermark, file names and metadata, and what you pass here wins over it. destination
    can be left out when the preset has a folder. watermark is the name of a watermark
    saved in Lightroom, or copyright for its simple one. long_edge limits the size in pixels. A
    folder that holds the originals is refused. on_conflict="overwrite" replaces existing
    files: ask the user first.
    """
    saved = export_presets.find(preset) if preset else {"settings": None, "destination": None}
    settings = saved["settings"]
    if watermark:
        settings = {
            **(settings or {}),
            "LR_useWatermark": True,
            "LR_watermarking_id": export_presets.watermark(watermark),
        }
    return await call_on(
        "catalog.export_photos",
        local_ids,
        {
            "destination": text(destination or saved["destination"] or "", "destination"),
            "preset_settings": settings,
            "format": format,
            "quality": quality,
            "long_edge": long_edge,
            "color_space": color_space,
            "sharpen": sharpen,
            "remove_location": remove_location,
            "on_conflict": on_conflict,
        },
        EXPORT_TIMEOUT_S,
    )
