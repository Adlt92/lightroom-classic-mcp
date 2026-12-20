"""Print layouts, photo books, slideshows, and Lightroom's own output modules."""

from __future__ import annotations

import re
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from anyio import to_thread

from .. import layouts
from ..layouts import Leaf, Page, Photo
from ..runtime import LONG_TIMEOUT_S, call, call_on, text, tool
from .organize import EXPORT_TIMEOUT_S

Paper = Literal["A3", "A4", "A5", "letter", "10x15", "13x18", "20x30", "square"]
Caption = Literal["none", "file_name", "title", "caption", "date"]
PrintPaper = Literal["none", "matte", "glossy"]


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
    icc_profile: str | None = None,
    print_sharpening: PrintPaper = "none",
) -> dict[str, Any]:
    """Make pages with photos in a grid, ready to print: a .pdf, or .jpg pages.

    Photos keep their edits and are never cropped. columns=1 and rows=1 make one print
    per page; margin_mm=0 removes the border. Lightroom is not asked to print: the
    user prints the file. icc_profile, a name or a path, converts the colors for a
    printer and paper: the user then prints without color management. print_sharpening
    sharpens each photo at its printed size, for matte or glossy paper.
    """
    if not (1 <= columns <= 12 and 1 <= rows <= 12):
        raise ValueError("columns and rows go from 1 to 12")
    page = replace(_page(paper, landscape, margin_mm, gap_mm, dpi, dark), sharpen=print_sharpening)
    target = _target(destination, (".pdf", ".jpg", ".jpeg"))
    edge = round(page.long_edge / min(columns, rows))
    _check_profile(icc_profile)
    with tempfile.TemporaryDirectory(prefix="lightroom-mcp-") as folder:
        ids, photos, rest = await _render(folder, local_ids, max(edge, 64), captions)
        sheets = _colors(
            layouts.contact_sheets(photos, page, columns, rows, title), icc_profile
        )
        if target.suffix.lower() == ".pdf":
            count = await to_thread.run_sync(layouts.save_pdf, sheets, target, dpi)
            files = [target]
        else:
            files = await to_thread.run_sync(layouts.save_jpegs, sheets, target, dpi)
            count = len(files)
    return {"files": [str(path) for path in files], "pages": count, "photos": len(ids), **rest}


def _check_profile(name: str | None) -> None:
    """Refuse an unknown profile before the photos are exported."""
    if name:
        layouts.find_profile(name)


def _colors(pages: Any, profile: str | None) -> Any:
    return layouts.to_profile(pages, layouts.find_profile(profile)) if profile else pages


def _page(
    paper: str, landscape: bool, margin_mm: float, gap_mm: float, dpi: int, dark: bool
) -> Page:
    if not 72 <= dpi <= 600:
        raise ValueError("dpi goes from 72 to 600")
    if not (0 <= margin_mm <= 50 and 0 <= gap_mm <= 50):
        raise ValueError("margin_mm and gap_mm go from 0 to 50")
    return Page.of(paper, landscape, margin=margin_mm, gap=gap_mm, dpi=dpi, dark=dark)


_LAYOUTS = {"arrange", "full", "spread"}


def _leaf(item: Any, number: int) -> Leaf:
    """Read one page as the caller wrote it: IDs, or an object. Its photos stay IDs."""
    wanted = {"photos": item} if isinstance(item, list) else item
    if not isinstance(wanted, dict) or set(wanted) - {"photos", "layout", "text", "focus"}:
        raise ValueError(f"page {number} must be a list of IDs, or hold photos, layout, text, focus")
    photos = wanted.get("photos") or []
    layout = wanted.get("layout", "arrange")
    if not isinstance(photos, list) or not all(type(i) is int for i in photos):
        raise ValueError(f"page {number}: photos must be a list of IDs")
    if layout not in _LAYOUTS:
        raise ValueError(f"page {number}: layout must be one of {', '.join(sorted(_LAYOUTS))}")
    if layout != "arrange" and (len(photos) != 1 or wanted.get("text")):
        raise ValueError(f"page {number}: {layout} takes one photo and no text")
    if len(photos) > layouts.MAX_PER_PAGE or (isinstance(item, list) and not photos):
        raise ValueError(f"page {number} holds 1 to {layouts.MAX_PER_PAGE} photos")
    focus = wanted.get("focus", [0.5, 0.5])
    if len(focus) != 2 or not all(0 <= value <= 1 for value in focus):
        raise ValueError(f"page {number}: focus must be [x, y], from 0 to 1")
    return Leaf(tuple(photos), layout, str(wanted.get("text") or ""), (focus[0], focus[1]))


def _check_spreads(pages: list[Leaf]) -> None:
    """A spread starts on a left page. Page 1 of a book is on the right."""
    number = 1
    for position, leaf in enumerate(pages, start=1):
        if leaf.layout == "spread":
            if number % 2:
                raise ValueError(
                    f"the spread at position {position} would start on page {number}, on the right."
                    " Put one page more, or one less, before it"
                )
            number += 1
        number += 1


def _placed(pages: list[Leaf], ids: list[int]) -> list[Leaf]:
    """Turn IDs into positions in ids. A photo that was not exported leaves its page."""
    where = {local_id: index for index, local_id in enumerate(ids)}
    out = []
    for leaf in pages:
        found = tuple(where[i] for i in leaf.photos if i in where)
        # A page that loses all its photos goes, unless facing pages would then shift.
        if leaf.photos and not found:
            blanks = 2 if leaf.layout == "spread" else 1
            if any(other.layout == "spread" for other in pages):
                out += [Leaf()] * blanks
            elif leaf.text:
                out.append(replace(leaf, photos=()))
            continue
        out.append(replace(leaf, photos=found))
    return out


@tool("output", write=True)
async def create_photo_book(
    destination: str,
    local_ids: list[int] | None = None,
    pages: list[Any] | None = None,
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
    bleed_mm: float = 0,
    crop_marks: bool = False,
    icc_profile: str | None = None,
    print_sharpening: PrintPaper = "none",
) -> dict[str, Any]:
    """Make a photo book as a .pdf, with a cover when there is a title.

    For a good book, look at the photos first and pass pages. A page is a list of 1 to 6
    local_ids, shown whole and arranged to fill the space, or an object:
    {"photos": [12], "layout": "full"} fills the page to its edges, {"photos": [12],
    "layout": "spread"} fills two facing pages, and both crop around "focus": [x, y];
    {"text": "..."} is a page of text; {"photos": [3, 4], "text": "..."} has both; {} is
    blank. Page 1 is on the right. Without pages, photos follow each other in order.

    For a printing company, use its bleed, often 3 mm, with crop_marks and icc_profile if it
    asks for them. print_sharpening sharpens each photo at its printed size, for matte or
    glossy paper. This is a file of this server, not a book of Lightroom's Book module,
    which plugins cannot fill.
    """
    if not 1 <= photos_per_page <= layouts.MAX_PER_PAGE:
        raise ValueError(f"photos_per_page goes from 1 to {layouts.MAX_PER_PAGE}")
    if not 0 <= bleed_mm <= 20:
        raise ValueError("bleed_mm goes from 0 to 20")
    leaves = None
    if pages is not None:
        if local_ids is not None:
            raise ValueError("pass pages or local_ids, not both")
        leaves = [_leaf(item, number) for number, item in enumerate(pages, start=1)]
        _check_spreads(leaves)
        local_ids = list(dict.fromkeys(i for leaf in leaves for i in leaf.photos))
        if not local_ids:
            raise ValueError("the book holds no photo")
    if cover_id is not None and not title:
        raise ValueError("cover_id needs a title: there is no cover without one")
    _check_profile(icc_profile)
    page = replace(
        _page(paper, landscape, margin_mm, gap_mm, dpi, dark),
        bleed=bleed_mm,
        marks=crop_marks,
        sharpen=print_sharpening,
    )
    target = _target(destination, (".pdf",))
    wanted = local_ids
    if cover_id is not None and local_ids is not None and cover_id not in local_ids:
        wanted = [*local_ids, cover_id]
    edge = page.long_edge
    if leaves and any(leaf.layout == "spread" for leaf in leaves):
        edge *= 2
    with tempfile.TemporaryDirectory(prefix="lightroom-mcp-") as folder:
        ids, photos, rest = await _render(folder, wanted, edge, captions)
        if not photos:
            raise RuntimeError(f"no photo could be exported: {rest['failed_files'][:3]}")
        if cover_id is not None and cover_id not in ids:
            raise ValueError("cover_id is not one of the photos of the book")
        cover = photos[ids.index(cover_id)] if cover_id is not None else photos[0]
        inside = ids if wanted is local_ids else ids[:-1]
        made = layouts.book(
            photos,
            page,
            layouts.paginate(len(inside), photos_per_page)
            if leaves is None
            else _placed(leaves, ids),
            title=title,
            subtitle=subtitle,
            cover=cover,
        )
        count = await to_thread.run_sync(layouts.save_pdf, _colors(made, icc_profile), target, dpi)
    return {"file": str(target), "pages": count, "photos": len(inside), **rest}


def _focus(value: list[float] | None) -> tuple[float, float]:
    focus = [0.5, 0.5] if value is None else value
    if len(focus) != 2 or not all(0 <= number <= 1 for number in focus):
        raise ValueError("focus must be [x, y], from 0 to 1")
    return focus[0], focus[1]


@tool("output", write=True)
async def create_book_cover(
    destination: str,
    front_id: int,
    back_id: int | None = None,
    title: str = "",
    subtitle: str = "",
    spine_text: str = "",
    back_text: str = "",
    spine_mm: float | None = None,
    page_count: int | None = None,
    sheet_mm: float = 0.1,
    paper: Paper = "A4",
    landscape: bool = True,
    wrap: bool = False,
    focus: list[float] | None = None,
    spine_upward: bool = False,
    bleed_mm: float = 3,
    crop_marks: bool = True,
    dark: bool = False,
    dpi: int = 300,
    icc_profile: str | None = None,
    print_sharpening: PrintPaper = "none",
) -> dict[str, Any]:
    """Make the cover of a printed book as one .pdf sheet: back, spine and front.

    paper and landscape are the size of one page of the book, as in create_photo_book.
    Give the spine width the printing company asks for in spine_mm, or page_count and the
    thickness of one sheet of its paper (sheet_mm, often 0.1): two pages make one sheet.
    front_id fills the front; with wrap it runs over the spine and the back too, cropped
    around focus [x, y]. back_id fills the back; back_text writes on it. spine_upward writes
    the spine from bottom to top, as many French books do. Without a printing company's
    rules, bleed_mm 3 and crop marks are usual.
    """
    if (spine_mm is None) == (page_count is None):
        raise ValueError("give spine_mm or page_count, not both")
    if page_count is not None:
        if not (4 <= page_count <= 1000 and 0.03 <= sheet_mm <= 0.5):
            raise ValueError("page_count goes from 4 to 1000, and sheet_mm from 0.03 to 0.5")
        spine_mm = round(page_count / 2 * sheet_mm, 2)
    assert spine_mm is not None
    if not 0 <= spine_mm <= 100:
        raise ValueError("spine_mm goes from 0 to 100")
    if not 0 <= bleed_mm <= 20:
        raise ValueError("bleed_mm goes from 0 to 20")
    if wrap and back_id is not None:
        raise ValueError("with wrap, the front photo covers the back: leave back_id out")
    _check_profile(icc_profile)
    page = replace(
        _page(paper, landscape, 12, 4, dpi, dark),
        bleed=bleed_mm,
        marks=crop_marks,
        sharpen=print_sharpening,
    )
    target = _target(destination, (".pdf",))
    wanted = [front_id] if back_id is None else [front_id, back_id]
    edge = page.px(2 * page.width + spine_mm + 2 * bleed_mm) if wrap else page.long_edge
    with tempfile.TemporaryDirectory(prefix="lightroom-mcp-") as folder:
        ids, photos, rest = await _render(folder, wanted, edge, "none")
        if front_id not in ids:
            raise RuntimeError(f"the front photo could not be exported: {rest['failed_files'][:1]}")
        front = photos[ids.index(front_id)]
        back = photos[ids.index(back_id)] if back_id in ids else None
        sheet = layouts.book_cover(
            page, spine_mm, front, back, title=title, subtitle=subtitle, spine_text=spine_text,
            back_text=back_text, wrap=wrap, focus=_focus(focus), upward=spine_upward,
        )  # fmt: skip
        await to_thread.run_sync(layouts.save_pdf, _colors([sheet], icc_profile), target, dpi)
    width = round(2 * page.width + spine_mm + 2 * bleed_mm, 1)
    return {
        "file": str(target), "spine_mm": spine_mm,
        "sheet_mm": [width, round(page.height + 2 * bleed_mm, 1)], **rest,
    }  # fmt: skip


def _size(value: str) -> tuple[float, float]:
    """Read a print size in centimetres, such as 10x15, as millimetres."""
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)\s*", value)
    if not match or not (1 <= float(match[1]) <= 100 and 1 <= float(match[2]) <= 100):
        raise ValueError(f"{value} is not a size in centimetres, such as 10x15 or 3.5x4.5")
    return float(match[1]) * 10, float(match[2]) * 10


@tool("output", write=True)
async def create_print_package(
    destination: str,
    sizes: list[str],
    local_ids: list[int] | None = None,
    paper: Paper = "A4",
    margin_mm: float = 8,
    gap_mm: float = 3,
    cut_marks: bool = True,
    dpi: int = 300,
    icc_profile: str | None = None,
    print_sharpening: PrintPaper = "none",
) -> dict[str, Any]:
    """Lay out each photo at exact sizes to cut out, on as few pages as it can.

    sizes are in centimetres and repeat for copies: ["10x15", "5x7.5", "5x7.5"], or eight
    times "3.5x4.5" for identity photos. Photos are cropped around their middle to fill
    each size: crop them in Lightroom first when the framing matters. Writes a .pdf or .jpg
    pages. The user prints at 100 %, without fitting to the page. print_sharpening sharpens
    each print at its size, for matte or glossy paper.
    """
    if not 1 <= len(sizes) <= 100:
        raise ValueError("give 1 to 100 sizes")
    wanted = [_size(value) for value in sizes]
    page = replace(_page(paper, False, margin_mm, gap_mm, dpi, False), sharpen=print_sharpening)
    _check_profile(icc_profile)
    target = _target(destination, (".pdf", ".jpg", ".jpeg"))
    # Twice the long side, so that a crop to another shape stays sharp.
    edge = min(page.px(max(max(size) for size in wanted)) * 2, 20000)
    with tempfile.TemporaryDirectory(prefix="lightroom-mcp-") as folder:
        ids, photos, rest = await _render(folder, local_ids, edge, "none")
        prints = [(photo, *size) for photo in photos for size in wanted]
        made = _colors(layouts.print_package(prints, page, cut_marks), icc_profile)
        if target.suffix.lower() == ".pdf":
            count, files = await to_thread.run_sync(layouts.save_pdf, made, target, dpi), [target]
        else:
            files = await to_thread.run_sync(layouts.save_jpegs, made, target, dpi)
            count = len(files)
    return {
        "files": [str(path) for path in files],
        "pages": count,
        "photos": len(ids),
        "prints": len(prints),
        **rest,
    }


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
    """Show a Lightroom module, with only local_ids in it when given.

    The photos go in a collection called MCP Output, emptied each time, because these
    modules show the current collection. Use it to prepare a print, book, slideshow or web
    gallery that the user finishes by hand: plugins cannot change the layout there, print
    or order.
    """
    return await call_on("view.open_module", local_ids, {"module": module}, LONG_TIMEOUT_S)


@tool("output", write=True)
async def play_lightroom_slideshow(playing: bool = True) -> dict[str, Any]:
    """Start Lightroom's own full-screen slideshow of the current photos, or stop it."""
    return await call("view.slideshow", {"playing": playing})
