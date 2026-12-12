"""Web gallery, video, several exports at once, publish services, other applications."""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Literal

from anyio import to_thread

from .. import export_presets, gallery, video
from ..runtime import LONG_TIMEOUT_S, call, call_on, targets, text, tool
from .organize import EXPORT_TIMEOUT_S, export_photos
from .output import Caption, _render, _target


def _new_folder(destination: str) -> Path:
    """Return a folder that does not exist yet, or is empty."""
    path = Path(text(destination, "destination")).expanduser()
    if not path.is_absolute():
        raise ValueError("destination must be a full path")
    free, number = path, 2
    while free.exists() and (not free.is_dir() or any(free.iterdir())):
        free = path.with_name(f"{path.name} {number}")
        number += 1
    return free


@tool("output", write=True)
async def create_web_gallery(
    destination: str,
    local_ids: list[int] | None = None,
    title: str = "Gallery",
    about: str = "",
    captions: Caption = "none",
    long_edge: int = 2048,
    dark: bool = True,
) -> dict[str, Any]:
    """Make a web gallery: a folder with index.html, to open or to put on any web server.

    The page has a grid and a full-screen view, works on a phone and loads nothing from
    elsewhere. The position of photos is left out. Nothing is put online.
    """
    if not 640 <= long_edge <= 8000:
        raise ValueError("long_edge goes from 640 to 8000")
    folder = _new_folder(destination)
    with tempfile.TemporaryDirectory(prefix="lightroom-mcp-") as exported:
        ids, photos, rest = await _render(exported, local_ids, long_edge, captions)
        size = await to_thread.run_sync(
            lambda: gallery.write(photos, folder, title=title, about=about, dark=dark)
        )
    return {
        "file": str(folder / "index.html"),
        "photos": len(ids),
        "size_mb": round(size / 1e6, 1),
        **rest,
    }


@tool("output", write=True)
async def create_video_slideshow(
    destination: str,
    local_ids: list[int] | None = None,
    size: Literal["1080p", "4K", "square", "vertical"] = "1080p",
    seconds_per_photo: float = 4,
    fade_seconds: float = 1,
    motion: bool = False,
    captions: Caption = "none",
    music: str | None = None,
) -> dict[str, Any]:
    """Make an .mp4 video of photos with fades, and music if given. Needs ffmpeg.

    vertical is for phones. motion=True zooms slowly. Photos are shown whole, with black
    around them when their shape differs: crop them first to fill the screen. Takes about
    as long as the video, and longer in 4K or with motion.
    """
    if not (1 <= seconds_per_photo <= 60 and 0 <= fade_seconds < seconds_per_photo):
        raise ValueError("seconds_per_photo goes from 1 to 60, and fade_seconds is shorter")
    track = Path(music).expanduser() if music else None
    if track and not track.is_file():
        raise ValueError(f"no such file: {music}")
    video.ffmpeg()
    target = _target(destination, (".mp4",))
    with tempfile.TemporaryDirectory(prefix="lightroom-mcp-") as exported:
        ids, photos, rest = await _render(exported, local_ids, max(video.SIZES[size]), captions)
        if not photos:
            raise RuntimeError(f"no photo could be exported: {rest['failed_files'][:3]}")
        duration = await to_thread.run_sync(
            lambda: video.make(
                photos, target, size=size, seconds=seconds_per_photo, fade=fade_seconds,
                motion=motion, music=track,
            )
        )  # fmt: skip
    return {
        "file": str(target),
        "photos": len(ids),
        "duration_s": round(duration, 1),
        "size_mb": round(target.stat().st_size / 1e6, 1),
        **rest,
    }


# ── Exports ──────────────────────────────────────────────────────

_VERSION_KEYS = {
    "name", "preset", "format", "quality", "long_edge", "color_space", "sharpen",
    "remove_location", "watermark",
}  # fmt: skip


@tool("output", write=True)
async def export_versions(
    destination: str, versions: list[dict[str, Any]], local_ids: list[int] | None = None
) -> dict[str, Any]:
    """Export the same photos several ways at once, each in its own subfolder.

    Each version has a name, which is its subfolder, and options of export_photos:
    [{"name": "Web", "long_edge": 2048, "watermark": "copyright"},
    {"name": "Print", "format": "TIFF", "color_space": "AdobeRGB"}].
    """
    names = []
    for version in versions:
        if unknown := set(version) - _VERSION_KEYS:
            raise ValueError(f"unknown option {', '.join(sorted(unknown))}")
        name = str(version.get("name") or "")
        if not re.fullmatch(r"[^/\\:.][^/\\:]*", name):
            raise ValueError("each version needs a name that can be a folder")
        names.append(name.lower())
    if not names or len(set(names)) != len(names) or len(names) > 10:
        raise ValueError("give 1 to 10 versions with different names")
    # The selection can change between two exports.
    ids = await targets(local_ids)
    done, failures = [], []
    for version in versions:
        options = {key: value for key, value in version.items() if key != "name"}
        folder = str(Path(text(destination, "destination")).expanduser() / version["name"])
        try:
            made = await export_photos(destination=folder, local_ids=ids, **options)
        except (RuntimeError, ValueError) as exc:
            failures.append({"name": version["name"], "error": str(exc)})
            continue
        done.append(
            {
                "name": version["name"],
                "folder": folder,
                "exported": len(made["exported_files"]),
                "failed_files": made["failed_files"],
            }
        )
    if not done:
        raise RuntimeError(f"Nothing was exported. {failures[0]['error']}")
    return {"photos": len(ids), "versions": done, "failures": failures}


@tool("output", write=True)
async def create_export_preset(
    name: str,
    format: Literal["JPEG", "TIFF", "PNG", "PSD", "DNG", "AVIF", "JXL", "ORIGINAL"] = "JPEG",
    quality: int = 85,
    long_edge: int | None = None,
    color_space: Literal["sRGB", "AdobeRGB", "ProPhotoRGB"] = "sRGB",
    sharpen_for: Literal["none", "screen", "matte", "glossy"] = "screen",
    remove_location: bool = False,
    watermark: str | None = None,
    folder: str | None = None,
) -> dict[str, Any]:
    """Save an export preset in Lightroom's Export window. It appears after a restart.

    export_photos can use it at once. folder is where its files go, or else the window asks.
    """
    if not 1 <= quality <= 100:
        raise ValueError("quality goes from 1 to 100")
    if long_edge is not None and not 16 <= long_edge <= 65000:
        raise ValueError("long_edge goes from 16 to 65000")
    if folder and not Path(folder).expanduser().is_absolute():
        raise ValueError("folder must be a full path")
    settings: dict[str, Any] = {
        "format": format, "jpeg_quality": quality / 100, "jpeg_useLimitSize": False,
        "export_colorSpace": color_space, "export_bitDepth": 16 if format in {"TIFF", "PSD"} else 8,
        "export_destinationType": "specificFolder" if folder else "chooseLater",
        "export_useSubfolder": False, "collisionHandling": "ask", "export_postProcessing": "doNothing",
        "size_doConstrain": long_edge is not None, "outputSharpeningOn": sharpen_for != "none",
        "outputSharpeningMedia": "screen" if sharpen_for == "none" else sharpen_for,
        "outputSharpeningLevel": 2, "embeddedMetadataOption": "all",
        "removeLocationMetadata": remove_location, "useWatermark": watermark is not None,
        "renamingTokensOn": False,
    }  # fmt: skip
    if folder:
        settings["export_destinationPathPrefix"] = str(Path(folder).expanduser())
    if long_edge is not None:
        settings |= {
            "size_resizeType": "longEdge", "size_units": "pixels", "size_maxWidth": long_edge,
            "size_maxHeight": long_edge, "size_doNotEnlarge": True,
        }  # fmt: skip
    if watermark:
        settings["watermarking_id"] = export_presets.watermark(watermark)
    path = export_presets.save(text(name, "name"), settings)
    return {"name": name, "file": str(path), "restart_needed_to_see_it": True}


# ── Publish services ─────────────────────────────────────────────


@tool("output")
async def list_publish_services() -> dict[str, Any]:
    """List the publish services set up in Lightroom, with their collections."""
    return await call("publish.list", None, 60.0)


@tool("output", write=True)
async def create_published_collection(service_id: int, name: str) -> dict[str, Any]:
    """Create a collection in a publish service. Nothing is published yet."""
    return await call(
        "publish.create_collection", {"service_id": service_id, "name": text(name, "name")}
    )


@tool("output", write=True)
async def add_to_published_collection(
    collection_id: int, local_ids: list[int] | None = None
) -> dict[str, Any]:
    """Add photos to a collection of a publish service. They wait there to be published."""
    return await call_on("publish.add_photos", local_ids, {"collection_id": collection_id}, 60.0)


@tool("output", write=True, destructive=True)
async def publish_collection(collection_id: int, confirm: bool = False) -> dict[str, Any]:
    """Publish what waits in a collection: this can put photos online.

    Needs confirm=true, after telling the user which photos go and where.
    """
    return await call(
        "publish.publish_now", {"collection_id": collection_id, "confirm": confirm}, LONG_TIMEOUT_S
    )


# ── Other applications ───────────────────────────────────────────


def _photoshop_missing() -> bool:
    """Say whether this Mac has no Photoshop. Elsewhere there is no simple way to know."""
    if sys.platform != "darwin":
        return False
    found = subprocess.run(
        ["/usr/bin/mdfind", "kMDItemCFBundleIdentifier == 'com.adobe.Photoshop*'"],
        capture_output=True, text=True, timeout=20, check=False,
    )  # fmt: skip
    return found.returncode == 0 and not found.stdout.strip()


@tool("output", write=True)
async def edit_in_photoshop(local_id: int | None = None) -> dict[str, Any]:
    """Open one photo in Photoshop with its edits, as Lightroom's own menu does.

    Saving in Photoshop adds the result to the catalog, next to the original.
    """
    # Lightroom says nothing when there is no Photoshop.
    if await to_thread.run_sync(_photoshop_missing):
        raise RuntimeError("Photoshop is not installed on this Mac. For another editor, use open_in_app.")
    return await call_on("view.edit_in_photoshop", None if local_id is None else [local_id])


@tool("output", write=True)
async def open_in_app(
    app: str,
    destination: str,
    local_ids: list[int] | None = None,
    format: Literal["TIFF", "JPEG", "PNG", "PSD"] = "TIFF",
) -> dict[str, Any]:
    """Export photos to a folder and open the copies in another application.

    app is its full path, such as /Applications/Affinity Photo 2.app. Once the user has
    saved there, import_photos with stack_with brings the result next to the original.
    """
    path = Path(text(app, "app")).expanduser()
    if not path.is_absolute() or not path.exists():
        raise ValueError(f"no such application: {app}")
    made = await call_on(
        "catalog.export_photos",
        local_ids,
        {
            "destination": text(destination, "destination"),
            "format": format,
            "quality": 100,
            "color_space": "ProPhotoRGB" if format in {"TIFF", "PSD"} else "sRGB",
            "sharpen": False,
        },
        EXPORT_TIMEOUT_S,
    )
    files = [item["path"] for item in made["exported_files"]]
    if not files:
        raise RuntimeError(f"no photo could be exported: {made['failed_files'][:3]}")
    await call("view.open_files", {"paths": files, "app": str(path)})
    return made
