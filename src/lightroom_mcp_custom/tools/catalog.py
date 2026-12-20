"""Reports on the catalog, filters, keywords, notes, duplicates, GPS tracks, removal."""

from __future__ import annotations

import os
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Literal

from anyio import to_thread

from .. import gpx
from ..runtime import LONG_TIMEOUT_S, call, call_on, each_photo, targets, text, tool

_MAX_PAGES = 100
PREVIEW_BUILD_TIMEOUT_S = 1800.0


async def _rows(
    local_ids: list[int] | None = None, filters: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Return one row for each photo of the catalog, of a search, or of local_ids."""
    rows: list[dict[str, Any]] = []
    for _ in range(_MAX_PAGES):
        page = await call(
            "catalog.photo_rows",
            {"local_ids": local_ids, "filters": filters or None, "offset": len(rows)},
            LONG_TIMEOUT_S,
        )
        rows += page["rows"]
        if not page["has_more"] or not page["rows"]:
            break
    return rows


def _top(values: list[Any], limit: int = 15) -> dict[str, int]:
    return {str(name): count for name, count in Counter(values).most_common(limit)}


def _year(row: dict[str, Any]) -> str:
    return str(row["capture_time"])[:4] if row.get("capture_time") else "unknown"


@tool("organize")
async def catalog_report(filters: dict[str, Any] | None = None) -> dict[str, Any]:
    """Count photos by year, camera, lens, focal length, ISO, rating, flag and format.

    Covers the whole catalog, or what matches the filters of search_photos.
    """
    rows = await _rows(filters=filters)
    masters = [row for row in rows if not row.get("is_virtual_copy")]

    def band(value: float, steps: tuple[int, ...]) -> str:
        low = 0
        for step in steps:
            if value <= step:
                return f"{low}-{step}" if low else f"up to {step}"
            low = step + 1
        return f"above {steps[-1]}"

    return {
        "photos": len(rows),
        "virtual_copies": len(rows) - len(masters),
        "size_gb": round(sum(row.get("file_size") or 0 for row in masters) / 1e9, 2),
        "by_year": dict(sorted(_top([_year(row) for row in rows], 60).items())),
        "cameras": _top([row.get("camera") or "unknown" for row in rows]),
        "lenses": _top([row.get("lens") or "unknown" for row in rows]),
        "focal_lengths_mm": _top(
            [band(row["focal_length"], (24, 35, 50, 85, 135, 200, 400)) for row in rows if row.get("focal_length")]
        ),
        "iso": _top([band(row["iso"], (200, 800, 3200, 12800)) for row in rows if row.get("iso")]),
        "ratings": dict(sorted(_top([row["rating"] for row in rows]).items())),
        "flags": _top([{1: "picked", -1: "rejected"}.get(row["pick_status"], "none") for row in rows]),
        "formats": _top([row.get("file_format") or "unknown" for row in rows]),
        "with_gps": sum(bool(row.get("has_gps")) for row in rows),
    }


_MAX_SEARCHED = 300_000


def _search(folders: list[Path], wanted: set[str]) -> dict[str, list[Path]]:
    """Index the files of these folders whose lowercase name is wanted."""
    found: dict[str, list[Path]] = defaultdict(list)
    seen = 0
    for folder in folders:
        for directory, subfolders, names in os.walk(folder):
            subfolders[:] = [name for name in subfolders if not name.startswith(".")]
            for name in names:
                seen += 1
                if name.lower() in wanted:
                    found[name.lower()].append(Path(directory) / name)
            if seen > _MAX_SEARCHED:
                return found
    return found


def _same_size(path: Path, size: Any) -> bool:
    try:
        return not size or path.stat().st_size == size
    except OSError:
        return False


@tool("organize")
async def find_missing_files(
    filters: dict[str, Any] | None = None,
    limit: int = 200,
    search_folders: list[str] | None = None,
) -> dict[str, Any]:
    """Find photos whose original file is not where the catalog expects it. Changes nothing.

    A disk that is not plugged in is reported as a whole under offline. search_folders,
    full paths, are searched for each missing file by its name and size: found_at says
    where it is now, and moved_folders a whole folder that moved. Plugins cannot link a
    photo to its new place: in Lightroom, right-click the folder and choose Find Missing
    Folder, or click the photo's exclamation mark and Locate.
    """
    places = [Path(text(folder, "search_folders")).expanduser() for folder in search_folders or []]
    for place in places:
        if not place.is_absolute() or not place.is_dir():
            raise ValueError(f"{place} is not a folder given by its full path")
    rows = await _rows(filters=filters)

    def check() -> tuple[list[dict[str, Any]], dict[str, int]]:
        missing, offline, folders = [], Counter(), {}
        for row in rows:
            path = Path(row.get("path") or "")
            if not row.get("path") or path.exists():
                continue
            parts = path.parts
            volume = Path(*parts[:3]) if len(parts) > 3 and parts[1:2] == ("Volumes",) else Path(path.anchor)
            if volume not in folders:
                folders[volume] = volume.exists()
            if not folders[volume]:
                offline[str(volume)] += 1
            else:
                missing.append(
                    {"local_id": row["local_id"], "path": str(path), "size": row.get("file_size")}
                )
        return missing, dict(offline)

    missing, offline = await to_thread.run_sync(check)
    moved: dict[str, str] = {}
    if places and missing:
        found = await to_thread.run_sync(
            _search, places, {Path(photo["path"]).name.lower() for photo in missing}
        )
        targets_by_folder: dict[str, set[str]] = defaultdict(set)
        for photo in missing:
            name = Path(photo["path"]).name.lower()
            matches = [path for path in found.get(name, []) if _same_size(path, photo["size"])]
            if len(matches) == 1:
                photo["found_at"] = str(matches[0])
                targets_by_folder[str(Path(photo["path"]).parent)].add(str(matches[0].parent))
            elif matches:
                photo["found_at"] = [str(path) for path in matches[:5]]
        # A folder whose found files all sit in one other folder has moved there.
        moved = {old: new.pop() for old, new in targets_by_folder.items() if len(new) == 1}
    for photo in missing:
        photo.pop("size", None)
    result: dict[str, Any] = {
        "checked": len(rows),
        "missing_count": len(missing),
        "missing": missing[:limit],
        "offline": offline,
    }
    if places:
        result["found_count"] = sum("found_at" in photo for photo in missing)
        result["moved_folders"] = moved
    return result


@tool("organize")
async def find_duplicates(filters: dict[str, Any] | None = None, limit: int = 100) -> dict[str, Any]:
    """Find photos that are in the catalog twice. Changes nothing.

    same_file: same size, moment and camera, so most likely the same file copied. same_shot:
    same moment, camera and file name, in another format or size, such as RAW and JPEG.
    Virtual copies do not count. Show them to the user before removing anything.
    """
    files: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    shots: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for row in await _rows(filters=filters):
        if row.get("is_virtual_copy") or not row.get("capture_time"):
            continue
        shown = {
            key: row.get(key) for key in ("local_id", "path", "file_size", "file_format", "rating")
        }
        if row.get("file_size"):
            files[row["file_size"], row["capture_time"], row.get("camera")].append(shown)
        stem = Path(row.get("file_name") or "").stem.lower()
        shots[stem, row["capture_time"], row.get("camera")].append(shown)
    same_file = [group for group in files.values() if len(group) > 1]
    known = {frozenset(photo["local_id"] for photo in group) for group in same_file}
    same_shot = [
        group
        for group in shots.values()
        if len(group) > 1 and frozenset(photo["local_id"] for photo in group) not in known
    ]
    return {
        "same_file_count": len(same_file),
        "same_shot_count": len(same_shot),
        "same_file": same_file[:limit],
        "same_shot": same_shot[:limit],
    }


@tool("organize", write=True)
async def show_in_library(
    source: Literal["all", "quick", "previous_import", "target"] | None = None,
    collection_id: int | None = None,
    folder: str | None = None,
    filters: dict[str, Any] | None = None,
    clear_filter: bool = False,
) -> dict[str, Any]:
    """Show a source in the Library, with a filter over it, for the user to look at.

    Give one of source, collection_id or folder, or none to stay where Lightroom is.
    filters are those of search_photos. The filter stays until clear_filter=True.
    """
    if sum(value is not None for value in (source, collection_id, folder)) > 1:
        raise ValueError("give only one of source, collection_id and folder")
    if filters and clear_filter:
        raise ValueError("pass filters or clear_filter, not both")
    return await call(
        "view.show_in_library",
        {
            "source": source,
            "collection_id": collection_id,
            "folder": folder,
            "filters": filters or None,
            "clear_filter": clear_filter or None,
        },
    )


@tool("organize", write=True)
async def update_collection(
    collection_id: int,
    name: str | None = None,
    parent_id: int | None = None,
    to_top: bool = False,
    filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Rename a collection or a set, move it, or give a smart collection new rules.

    parent_id is the set to move it into; to_top=True takes it out of its set. filters
    replace all the rules and are those of search_photos.
    """
    if parent_id is not None and to_top:
        raise ValueError("pass parent_id or to_top, not both")
    return await call(
        "catalog.update_collection",
        {
            "collection_id": collection_id,
            "name": name,
            "parent_id": parent_id,
            "to_top": to_top or None,
            "filters": filters,
        },
    )


@tool("organize", write=True, destructive=True)
async def remove_from_catalog(local_ids: list[int], confirm: bool = False) -> dict[str, Any]:
    """Remove photos from the catalog. Their files stay on the disk.

    Their edits, ratings and collections are lost unless saved to XMP. At most 100 at a
    time. Needs confirm=true, after showing the user which photos go.
    """
    return await call_on(
        "catalog.remove_photos", local_ids, {"confirm": confirm}, LONG_TIMEOUT_S
    )


@tool("organize", write=True)
async def build_smart_previews(
    local_ids: list[int] | None = None, delete: bool = False
) -> dict[str, Any]:
    """Build smart previews, to edit with the disk unplugged, or delete them."""
    return await call_on(
        "catalog.smart_previews", local_ids, {"delete": delete or None}, PREVIEW_BUILD_TIMEOUT_S
    )


@tool("organize", write=True)
async def import_with_last_settings(path: str, confirm: bool = False) -> dict[str, Any]:
    """Import a file or folder with the settings of the user's last import in Lightroom.

    Those can copy or move files: ask the user, then pass confirm=true. It runs in the
    background. To add files where they are, use import_photos.
    """
    return await call(
        "catalog.import_with_last_settings", {"path": text(path, "path"), "confirm": confirm}
    )


@tool("organize")
async def list_metadata_presets() -> dict[str, Any]:
    """List the metadata presets saved in Lightroom, for import_photos."""
    return await call("catalog.list_metadata_presets")


# ── Keywords, notes and places ───────────────────────────────────


@tool("metadata")
async def get_keyword(keyword: str) -> dict[str, Any]:
    """Read one keyword by its path, such as "Place > France": synonyms, children, photos."""
    return await call("metadata.get_keyword", {"keyword": text(keyword, "keyword")}, 60.0)


@tool("metadata", write=True)
async def update_keyword(
    keyword: str,
    new_name: str | None = None,
    synonyms: list[str] | None = None,
    include_on_export: bool | None = None,
) -> dict[str, Any]:
    """Rename a keyword on every photo, or set its synonyms and whether exports hold it.

    keyword is its full path. synonyms replace the current ones.
    """
    return await call(
        "metadata.update_keyword",
        {
            "keyword": text(keyword, "keyword"),
            "new_name": new_name,
            "synonyms": synonyms,
            "include_on_export": include_on_export,
        },
        60.0,
    )


@tool("metadata", write=True)
async def set_private_notes(
    note: str | None = None, score: float | None = None, local_ids: list[int] | None = None
) -> dict[str, Any]:
    """Keep a note or a score on photos, for a selection to come back to.

    They stay in the catalog, in fields of this plugin: exports never hold them. An empty
    note removes it.
    """
    return await call_on("metadata.set_notes", local_ids, {"note": note, "score": score}, 120.0)


@tool("metadata")
async def get_private_notes(local_ids: list[int] | None = None) -> dict[str, Any]:
    """Read the notes and scores kept with set_private_notes."""
    return await call_on("metadata.get_notes", local_ids)


@tool("metadata", write=True)
async def copy_metadata(
    source_id: int, local_ids: list[int], include_keywords: bool = False, include_gps: bool = False
) -> dict[str, Any]:
    """Copy the text fields of one photo to others, with its keywords and position if asked.

    Title and caption are copied too. Fields empty on the source stay as they are.
    """
    found = await call("metadata.get_fields", {"local_ids": [source_id]})
    others = [photo for photo in await targets(local_ids) if photo != source_id]
    if not others:
        raise ValueError("there is no photo to copy to besides the source")
    done: dict[str, Any] = {}
    if found["fields"]:
        done["fields"] = await call_on(
            "metadata.set_fields", others, {"fields": found["fields"]}, 120.0
        )
    if include_keywords and found["keywords"]:
        done["keywords"] = await call_on(
            "metadata.add_keywords", others, {"keywords": found["keywords"]}, 120.0
        )
    if include_gps and found.get("gps"):
        done["gps"] = await call_on("metadata.set_gps", others, found["gps"], 120.0)
    if not done:
        raise ValueError("the source has nothing to copy")
    return {"copied": sorted(done), "results": done}


@tool("metadata", write=True)
async def geotag_from_track(
    gpx_file: str,
    camera_utc_offset_hours: float,
    camera_ahead_seconds: float = 0,
    max_gap_minutes: float = 10,
    overwrite: bool = False,
    dry_run: bool = False,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Place photos on the map from a GPX track, by the time they were taken.

    camera_utc_offset_hours is the time zone the camera was set to: 1 for Paris in winter, 2
    in summer. camera_ahead_seconds corrects a clock that was fast. Photos further than
    max_gap_minutes from the track, or that already have a position, are skipped.
    dry_run=True only says where they would go.
    """
    track = await to_thread.run_sync(gpx.read, Path(text(gpx_file, "gpx_file")).expanduser())
    rows = {row["local_id"]: row for row in await _rows(local_ids=await targets(local_ids))}
    placed: dict[int, dict[str, Any]] = {}
    skipped = []
    for local_id, row in rows.items():
        if row.get("has_gps") and not overwrite:
            skipped.append({"local_id": local_id, "reason": "already has a position"})
            continue
        if not row.get("capture_time"):
            skipped.append({"local_id": local_id, "reason": "has no capture time"})
            continue
        when = gpx.moment(row["capture_time"], camera_utc_offset_hours, camera_ahead_seconds)
        position = gpx.locate(track, when, max_gap_minutes * 60)
        if position is None:
            skipped.append({"local_id": local_id, "reason": "the track has no point near its time"})
            continue
        placed[local_id] = {
            "latitude": round(position[0], 6),
            "longitude": round(position[1], 6),
            "altitude": None if position[2] is None else round(position[2], 1),
        }
    if dry_run or not placed:
        return {"dry_run": dry_run, "positions": placed, "skipped": skipped}

    async def work(local_id: int) -> dict[str, Any]:
        await call_on("metadata.set_gps", [local_id], placed[local_id], 60.0)
        return placed[local_id]

    return {**await each_photo(list(placed), work), "skipped": skipped}
