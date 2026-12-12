"""Print layouts, photo books, slideshows, and Lightroom's own output modules."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Literal

from anyio import to_thread

from .. import layouts
from ..layouts import Page, Photo
from ..runtime import call, call_on, text, tool
from .organize import EXPORT_TIMEOUT_S

Paper = Literal["A3", "A4", "A5", "letter", "10x15", "13x18", "20x30", "square"]
Caption = Literal["none", "file_name", "title", "caption", "date"]


def _target(destination: str, suffixes: tuple[str, ...]) -> Path:
    """Return a free path: an existing file is never replaced."""
    path = Path(text(destination, "destination")).expanduser()
    if not path.is_absolute():
        raise ValueError("destination must be a full path")
    if path.suffix.lower() not in suffixes:
        raise ValueError(f"destination must end with {' or '.join(suffixes)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    free, number = path, 2
    while free.exists():
        free = path.with_name(f"{path.stem} {number}{path.suffix}")
        number += 1
    return free


async def _caption(local_id: int, kind: Caption) -> str:
    if kind == "none":
        return ""
    found = await call("metadata.get_fields", {"local_ids": [local_id]})
    if kind == "file_name":
        return str(found["photo"].get("file_name") or "")
    if kind == "date":
        return "/".join(reversed(str(found["photo"].get("capture_time") or "")[:10].split("-")))
    return str(found["fields"].get(kind) or "")


async def _render(
    folder: str, local_ids: list[int] | None, long_edge: int, captions: Caption
) -> tuple[list[int], list[Photo], dict[str, Any]]:
    """Export the photos with their edits to a temporary folder, in the order asked."""
    done = await call_on(
        "catalog.export_photos",
        local_ids,
        {
            "destination": folder,
            "format": "JPEG",
            "quality": 92,
            "long_edge": long_edge,
            "color_space": "sRGB",
            "remove_location": True,
        },
        EXPORT_TIMEOUT_S,
    )
    files = {item["local_id"]: Path(item["path"]) for item in done["exported_files"]}
    ids = [i for i in dict.fromkeys(local_ids or files) if i in files]
    photos = [Photo(files[i], await _caption(i, captions)) for i in ids]
    rest = {
        "failed_files": done["failed_files"],
        "skipped_ids": done["skipped_ids"],
        "missing_ids": done["missing_ids"],
    }
    return ids, photos, rest


@tool("output", write=True)
async def create_contact_sheet(
    destination: str,
    local_ids: list[int] | None = None,
    columns: int = 4,
    rows: int = 5,
    paper: Paper = "A4",
    landscape: bool = False,
    title: str = "",
    captions: Caption = "file_name",
    margin_mm: float = 10,
    gap_mm: float = 4,
    dpi: int = 300,
    dark: bool = False,
) -> dict[str, Any]:
    """Make pages with photos in a grid, ready to print: a .pdf, or .jpg pages.

    Photos keep their edits and are never cropped. columns=1 and rows=1 make one print
    per page; margin_mm=0 removes the border. Lightroom is not asked to print: the
    user prints the file.
    """
    if not (1 <= columns <= 12 and 1 <= rows <= 12):
        raise ValueError("columns and rows go from 1 to 12")
    page = _page(paper, landscape, margin_mm, gap_mm, dpi, dark)
    target = _target(destination, (".pdf", ".jpg", ".jpeg"))
    edge = round(page.long_edge / min(columns, rows))
    with tempfile.TemporaryDirectory(prefix="lightroom-mcp-") as folder:
        ids, photos, rest = await _render(folder, local_ids, max(edge, 64), captions)
        sheets = layouts.contact_sheets(photos, page, columns, rows, title)
        if target.suffix.lower() == ".pdf":
            count = await to_thread.run_sync(layouts.save_pdf, sheets, target, dpi)
            files = [target]
        else:
            files = await to_thread.run_sync(layouts.save_jpegs, sheets, target, dpi)
            count = len(files)
    return {"files": [str(path) for path in files], "pages": count, "photos": len(ids), **rest}


def _page(
    paper: str, landscape: bool, margin_mm: float, gap_mm: float, dpi: int, dark: bool
) -> Page:
    if not 72 <= dpi <= 600:
        raise ValueError("dpi goes from 72 to 600")
    if not (0 <= margin_mm <= 50 and 0 <= gap_mm <= 50):
        raise ValueError("margin_mm and gap_mm go from 0 to 50")
    return Page.of(paper, landscape, margin=margin_mm, gap=gap_mm, dpi=dpi, dark=dark)


def _pages(pages: list[list[int]] | None, ids: list[int], per_page: int) -> list[list[int]]:
    """Return the pages as positions in ids."""
    if pages is None:
        return layouts.paginate(len(ids), per_page)
    where = {local_id: index for index, local_id in enumerate(ids)}
    # A photo that could not be exported is in the result, not on a page.
    found = [[where[i] for i in group if i in where] for group in pages]
    return [group for group in found if group]


@tool("output", write=True)
async def create_photo_book(
    destination: str,
    local_ids: list[int] | None = None,
    pages: list[list[int]] | None = None,
    title: str = "",
    subtitle: str = "",
    cover_id: int | None = None,
    photos_per_page: int = 3,
    paper: Paper = "A4",
    landscape: bool = True,
    captions: Caption = "none",
    margin_mm: float = 12,
    gap_mm: float = 4,
    dpi: int = 300,
    dark: bool = False,
) -> dict[str, Any]:
    """Make a photo book as a .pdf, with a cover when there is a title.

    For a good book, look at the photos first and pass pages: one list of local_ids
    per page, 1 to 6 photos each, such as [[12], [15, 16], [20, 21, 22]]. Without it,
    photos follow each other in order. Every photo is shown whole and each page is
    arranged to fill the space. This is a file of this server, not a book of
    Lightroom's Book module, which plugins cannot fill.
    """
    if not 1 <= photos_per_page <= layouts.MAX_PER_PAGE:
        raise ValueError(f"photos_per_page goes from 1 to {layouts.MAX_PER_PAGE}")
    if pages is not None:
        if local_ids is not None:
            raise ValueError("pass pages or local_ids, not both")
        if not pages or any(not 1 <= len(group) <= layouts.MAX_PER_PAGE for group in pages):
            raise ValueError(f"each page holds 1 to {layouts.MAX_PER_PAGE} photos")
        local_ids = list(dict.fromkeys(i for group in pages for i in group))
    if cover_id is not None and not title:
        raise ValueError("cover_id needs a title: there is no cover without one")
    page = _page(paper, landscape, margin_mm, gap_mm, dpi, dark)
    target = _target(destination, (".pdf",))
    wanted = local_ids
    if cover_id is not None and local_ids is not None and cover_id not in local_ids:
        wanted = [*local_ids, cover_id]
    with tempfile.TemporaryDirectory(prefix="lightroom-mcp-") as folder:
        ids, photos, rest = await _render(folder, wanted, page.long_edge, captions)
        if cover_id is not None and cover_id not in ids:
            raise ValueError("cover_id is not one of the photos of the book")
        cover = photos[ids.index(cover_id)] if cover_id is not None else photos[0]
        inside = ids if wanted is local_ids else ids[:-1]
        made = layouts.book(
            photos,
            page,
            _pages(pages, inside, photos_per_page),
            title=title,
            subtitle=subtitle,
            cover=cover,
        )
        count = await to_thread.run_sync(layouts.save_pdf, made, target, dpi)
    return {"file": str(target), "pages": count, "photos": len(inside), **rest}


@tool("output", write=True)
async def create_slideshow(
    destination: str,
    local_ids: list[int] | None = None,
    title: str = "Slideshow",
    seconds_per_photo: float = 5,
    fade_seconds: float = 1,
    captions: Caption = "none",
    music: str | None = None,
    long_edge: int = 1920,
) -> dict[str, Any]:
    """Make a slideshow as one .html file that plays in any browser, offline.

    music is the full path of an audio file, copied into the slideshow. Arrow keys
    change photo and the space bar pauses.
    """
    if not (1 <= seconds_per_photo <= 120 and 0 <= fade_seconds <= seconds_per_photo):
        raise ValueError("seconds_per_photo goes from 1 to 120, and fade_seconds is shorter")
    if not 640 <= long_edge <= 3840:
        raise ValueError("long_edge goes from 640 to 3840")
    track = Path(music).expanduser() if music else None
    if track and not track.is_file():
        raise ValueError(f"no such file: {music}")
    target = _target(destination, (".html",))
    with tempfile.TemporaryDirectory(prefix="lightroom-mcp-") as folder:
        ids, photos, rest = await _render(folder, local_ids, long_edge, captions)
        content = layouts.slideshow(
            photos, title=title, seconds=seconds_per_photo, fade=fade_seconds, music=track
        )
        target.write_text(content, encoding="utf-8")
    return {
        "file": str(target),
        "photos": len(ids),
        "size_mb": round(target.stat().st_size / 1e6, 1),
        "duration_s": round(len(ids) * seconds_per_photo),
        **rest,
    }


@tool("output", write=True)
async def open_lightroom_module(
    module: Literal["library", "develop", "map", "book", "slideshow", "print", "web"],
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Show a Lightroom module, with local_ids selected first when given.

    Use it to prepare a print, book, slideshow or web gallery that the user finishes by
    hand: plugins cannot change the layout there, print or order.
    """
    if local_ids is not None:
        await call_on("catalog.select_photos", local_ids, {"show_all_photos": False})
    return await call("view.open_module", {"module": module})


@tool("output", write=True)
async def play_lightroom_slideshow(playing: bool = True) -> dict[str, Any]:
    """Start Lightroom's own full-screen slideshow of the current photos, or stop it."""
    return await call("view.slideshow", {"playing": playing})
