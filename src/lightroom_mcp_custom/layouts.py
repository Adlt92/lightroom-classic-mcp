"""Composes exported photos into pages and slideshows. No Lightroom needed."""

from __future__ import annotations

import base64
import html
import itertools
import json
import mimetypes
import os
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image, ImageCms, ImageDraw, ImageFilter, ImageFont, ImageOps

# Width and height in millimetres, portrait.
PAPERS = {
    "A3": (297, 420),
    "A4": (210, 297),
    "A5": (148, 210),
    "letter": (216, 279),
    "10x15": (100, 150),
    "13x18": (130, 180),
    "20x30": (200, 300),
    "square": (210, 210),
}
MAX_PER_PAGE = 6

_FONTS = (
    "/System/Library/Fonts/Helvetica.ttc",
    "C:/Windows/Fonts/arial.ttf",
    "DejaVuSans.ttf",
)


@dataclass(frozen=True)
class Photo:
    """One exported file, and the text to print with it."""

    path: Path
    caption: str = ""


@dataclass(frozen=True)
class Page:
    """Size and look of the pages. Lengths are in millimetres."""

    width: float
    height: float
    margin: float = 10
    gap: float = 4
    dpi: int = 300
    dark: bool = False
    # What the printer cuts off around the page, and marks that show where.
    bleed: float = 0
    marks: bool = False
    # Paper the photos are sharpened for, at their final size: none, matte or glossy.
    sharpen: str = "none"

    @classmethod
    def of(cls, paper: str, landscape: bool, **look: float | int | bool) -> Page:
        width, height = PAPERS[paper]
        if landscape:
            width, height = height, width
        return cls(width, height, **look)  # type: ignore[arg-type]

    def px(self, millimetres: float) -> int:
        return round(millimetres * self.dpi / 25.4)

    @property
    def long_edge(self) -> int:
        """Pixels a photo needs to fill the page."""
        return self.px(max(self.width, self.height) + 2 * self.bleed)

    @property
    def inset(self) -> int:
        """Pixels between the edge of the canvas and what is inside the margins."""
        return self.px(self.margin + self.bleed)

    @property
    def paper(self) -> str:
        return "#161616" if self.dark else "white"

    @property
    def ink(self) -> str:
        return "#e8e8e8" if self.dark else "#222222"

    def blank(self) -> Image.Image:
        size = self.px(self.width + 2 * self.bleed), self.px(self.height + 2 * self.bleed)
        return Image.new("RGB", size, self.paper)


Box = tuple[float, float, float, float]  # left, top, width, height


def _font(pixels: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    pixels = max(pixels, 8)  # FreeType fails on Helvetica below that
    for name in _FONTS:
        try:
            return ImageFont.truetype(name, pixels)
        except OSError:
            continue
    return ImageFont.load_default(pixels)


def write_line(
    canvas: Image.Image, text: str, box: Box, pixels: int, color: str, anchor: str = "ma"
) -> None:
    """Write one centred line, cut short when it is wider than the box."""
    left, top, width, _ = box
    draw, font = ImageDraw.Draw(canvas), _font(pixels)
    line = " ".join(text.split())
    if draw.textlength(line, font=font) > width:
        while line and draw.textlength(line + "…", font=font) > width:
            line = line[:-1]
        line = line.rstrip() + "…"
    draw.text((left + width / 2, top), line, font=font, fill=color, anchor=anchor)


def _open(path: Path, size: tuple[int, int]) -> Image.Image:
    with Image.open(path) as image:
        image.draft("RGB", size)
        return ImageOps.exif_transpose(image).convert("RGB")


# Unsharp mask at 300 dpi, scaled with the resolution. Ink spreads more on matte paper.
_SHARPENING = {"matte": (1.0, 110, 2), "glossy": (0.8, 80, 2)}


def sharpened(image: Image.Image, page: Page) -> Image.Image:
    """Sharpen a photo at its final size, for the paper of the page."""
    if page.sharpen not in _SHARPENING:
        return image
    radius, percent, threshold = _SHARPENING[page.sharpen]
    return image.filter(ImageFilter.UnsharpMask(radius * page.dpi / 300, percent, threshold))


def _place(canvas: Image.Image, photo: Photo, box: Box, page: Page, text_height: float) -> None:
    """Draw a whole photo in the box, never cropped, with its caption under it."""
    left, top, width, height = box
    room = height - text_height
    image = _open(photo.path, (round(width), round(room)))
    image = sharpened(ImageOps.contain(image, (max(1, round(width)), max(1, round(room)))), page)
    x = round(left + (width - image.width) / 2)
    y = round(top + (room - image.height) / 2)
    canvas.paste(image, (x, y))
    if photo.caption and text_height:
        line = (left, y + image.height + text_height * 0.2, width, text_height)
        write_line(canvas, photo.caption, line, round(text_height * 0.6), page.ink)


def contact_sheets(
    photos: Sequence[Photo], page: Page, columns: int, rows: int, title: str = ""
) -> Iterator[Image.Image]:
    """Yield pages with the photos in a grid."""
    margin, gap = page.inset, page.px(page.gap)
    header = page.px(10) if title else 0
    text_height = page.px(4.5) if any(photo.caption for photo in photos) else 0
    per_page = columns * rows
    total = (len(photos) + per_page - 1) // per_page
    for number in range(total):
        canvas = page.blank()
        inside = canvas.width - 2 * margin
        if title:
            suffix = f"  ({number + 1}/{total})" if total > 1 else ""
            write_line(canvas, title + suffix, (margin, margin, inside, header), page.px(5), page.ink)
        width = (inside - gap * (columns - 1)) / columns
        height = (canvas.height - 2 * margin - header - gap * (rows - 1)) / rows
        if width < 8 or height - text_height < 8:
            raise ValueError("the cells are too small: use fewer columns or rows, or larger paper")
        for index, photo in enumerate(photos[number * per_page : (number + 1) * per_page]):
            row, column = divmod(index, columns)
            box = (
                margin + column * (width + gap),
                margin + header + row * (height + gap),
                width,
                height,
            )
            _place(canvas, photo, box, page, text_height)
        yield canvas


def _rows(ratios: Sequence[float], width: float, height: float, gap: float, text: float) -> tuple[
    float, list[Box]
]:
    """Return the best arrangement in rows as (area covered, boxes)."""
    count = len(ratios)
    best: tuple[float, list[Box]] = (0.0, [])
    for breaks in itertools.product((False, True), repeat=count - 1):
        groups = [[0]]
        for index, starts_row in enumerate(breaks, start=1):
            if starts_row:
                groups.append([index])
            else:
                groups[-1].append(index)
        # Each row is as high as it can be, then all shrink until they fit.
        heights = [
            (width - gap * (len(g) - 1)) / sum(ratios[i] for i in g) for g in groups
        ]
        room = height - gap * (len(groups) - 1) - text * len(groups)
        if room <= 0 or min(heights) <= 0:
            continue
        scale = min(1.0, room / sum(heights))
        heights = [value * scale for value in heights]
        area = sum(ratios[i] * h * h for g, h in zip(groups, heights) for i in g)
        if area <= best[0]:
            continue
        top = (height - sum(heights) - text * len(groups) - gap * (len(groups) - 1)) / 2
        boxes: list[Box] = []
        for group, h in zip(groups, heights):
            used = sum(ratios[i] * h for i in group) + gap * (len(group) - 1)
            left = (width - used) / 2
            for i in group:
                boxes.append((left, top, ratios[i] * h, h + text))
                left += ratios[i] * h + gap
            top += h + text + gap
        best = (area, boxes)
    return best


def _columns(ratios: Sequence[float], width: float, height: float, gap: float) -> tuple[
    float, list[Box]
]:
    """Same as _rows with the page turned: photos stacked in columns."""
    area, boxes = _rows([1 / ratio for ratio in ratios], height, width, gap, 0)
    return area, [(top, left, h, w) for left, top, w, h in boxes]


def arrange(
    ratios: Sequence[float], width: float, height: float, gap: float, text: float = 0
) -> list[Box]:
    """Place uncropped photos of these width/height ratios so they fill the page best."""
    rows = _rows(ratios, width, height, gap, text)
    if text or len(ratios) < 3:
        return rows[1]
    return max(rows, _columns(ratios, width, height, gap), key=lambda found: found[0])[1]


def paginate(count: int, per_page: int) -> list[list[int]]:
    """Share photos between pages: one alone first, then a steady rhythm."""
    if per_page < 2 or count <= 2:
        return [[index] for index in range(count)]
    pages, index = [[0]], 1
    # Full pages, with a photo on its own after every third one.
    while index < count:
        size = 1 if len(pages) % 4 == 0 else per_page
        pages.append(list(range(index, min(index + size, count))))
        index += size
    return pages


@dataclass(frozen=True)
class Leaf:
    """What one page of a book holds. A spread is one photo over two facing pages."""

    photos: tuple[int, ...] = ()
    layout: str = "arrange"  # or full, or spread
    text: str = ""
    focus: tuple[float, float] = (0.5, 0.5)


def _fill(
    photo: Photo, width: int, height: int, focus: tuple[float, float], page: Page
) -> Image.Image:
    """Return the photo cropped to this size, around its focus, sharpened for the paper."""
    image = ImageOps.fit(_open(photo.path, (width, height)), (width, height), centering=focus)
    return sharpened(image, page)


def wrap(canvas: Image.Image, text: str, width: float, pixels: int) -> list[str]:
    """Cut a text into lines that fit. Line breaks in it are kept."""
    draw, font = ImageDraw.Draw(canvas), _font(pixels)
    lines = []
    for paragraph in text.splitlines():
        line = ""
        for word in paragraph.split():
            longer = f"{line} {word}".strip()
            if line and draw.textlength(longer, font=font) > width:
                lines.append(line)
                line = word
            else:
                line = longer
        lines.append(line)
    return lines


def _write_text(canvas: Image.Image, text: str, box: Box, page: Page) -> None:
    """Write paragraphs in the middle of the box, smaller when they are long."""
    left, top, width, height = box
    pixels = page.px(5)
    while True:
        lines = wrap(canvas, text, width, pixels)
        step = pixels * 1.5
        if len(lines) * step <= height:
            break
        pixels = round(pixels * 0.9)
        if pixels < page.px(2):
            raise ValueError("a text is too long for its page")
    start = top + (height - len(lines) * step) / 2
    for number, line in enumerate(lines):
        write_line(canvas, line, (left, start + number * step, width, step), pixels, page.ink)


def finished(canvas: Image.Image, page: Page) -> Image.Image:
    """Add crop marks around the page, outside of the bleed."""
    if not page.marks:
        return canvas
    edge, bleed, length = page.px(9), page.px(page.bleed), page.px(5)
    sheet = Image.new("RGB", (canvas.width + 2 * edge, canvas.height + 2 * edge), "white")
    sheet.paste(canvas, (edge, edge))
    draw, thin = ImageDraw.Draw(sheet), max(1, page.px(0.1))
    for x in (edge + bleed, sheet.width - edge - bleed):
        for y in (edge - page.px(2), sheet.height - edge + page.px(2)):
            draw.line([(x, y), (x, y - length if y < edge else y + length)], "black", thin)
    for y in (edge + bleed, sheet.height - edge - bleed):
        for x in (edge - page.px(2), sheet.width - edge + page.px(2)):
            draw.line([(x, y), (x - length if x < edge else x + length, y)], "black", thin)
    return sheet


def _cover(page: Page, title: str, subtitle: str, cover: Photo | None) -> Image.Image:
    canvas = page.blank()
    margin = page.inset
    inside = canvas.width - 2 * margin
    picture = canvas.height * 0.72 if cover else canvas.height * 0.4
    if cover:
        box = (margin, margin, inside, picture - margin)
        _place(canvas, replace(cover, caption=""), box, page, 0)
    size = min(page.px(12), round(canvas.width / 12))
    top = picture + size * 0.7
    write_line(canvas, title, (margin, top, inside, size), size, page.ink)
    if subtitle:
        under = (margin, top + size * 1.5, inside, size)
        write_line(canvas, subtitle, under, round(size * 0.5), page.ink)
    return canvas


def _leaf(leaf: Leaf, photos: Sequence[Photo], page: Page) -> Image.Image:
    """Draw a page with whole photos, a text, or both."""
    canvas = page.blank()
    margin = page.inset
    width, height = canvas.width - 2 * margin, canvas.height - 2 * margin
    if not leaf.photos:
        if leaf.text:
            _write_text(canvas, leaf.text, (margin + width * 0.1, margin, width * 0.8, height), page)
        return canvas
    group = [photos[index] for index in leaf.photos]
    if leaf.text:
        room = round(height * 0.2)
        height -= room
        _write_text(canvas, leaf.text, (margin, margin + height, width, room), page)
    ratios = []
    for photo in group:
        with Image.open(photo.path) as image:
            size = ImageOps.exif_transpose(image).size
            ratios.append(size[0] / size[1])
    line = page.px(6) if any(photo.caption for photo in group) else 0
    boxes = arrange(ratios, width, height, page.px(page.gap), line)
    for photo, (left, top, wide, high) in zip(group, boxes):
        _place(canvas, photo, (margin + left, margin + top, wide, high), page, line)
    return canvas


def book(
    photos: Sequence[Photo],
    page: Page,
    pages: Iterable[Leaf | Sequence[int]],
    *,
    title: str = "",
    subtitle: str = "",
    cover: Photo | None = None,
    page_numbers: bool = True,
) -> Iterator[Image.Image]:
    """Yield the cover, when there is a title, then the pages."""
    if title:
        yield finished(_cover(page, title, subtitle, cover), page)
    number = 0
    for item in pages:
        leaf = item if isinstance(item, Leaf) else Leaf(tuple(item))
        blank = page.blank()
        if leaf.layout == "spread":
            # Each half goes over the fold by the bleed, as printers ask.
            bleed = page.px(page.bleed)
            whole = _fill(
                photos[leaf.photos[0]], 2 * (blank.width - bleed), blank.height, leaf.focus, page
            )
            half = blank.width - 2 * bleed
            for left in (0, half):
                number += 1
                yield finished(whole.crop((left, 0, left + blank.width, blank.height)), page)
            continue
        number += 1
        if leaf.layout == "full":
            photo = photos[leaf.photos[0]]
            yield finished(_fill(photo, blank.width, blank.height, leaf.focus, page), page)
            continue
        canvas = _leaf(leaf, photos, page)
        if page_numbers and page.margin >= 8 and (leaf.photos or leaf.text):
            margin, outside = page.inset, page.px(page.margin) * 0.62 + page.px(page.bleed)
            line = (margin, canvas.height - outside, canvas.width - 2 * margin, margin)
            write_line(canvas, str(number), line, page.px(2.8), page.ink)
        yield finished(canvas, page)


# ── Prints of exact sizes ────────────────────────────────────────


def pack(
    sizes: Sequence[tuple[int, int]], width: int, height: int, gap: int
) -> list[list[tuple[int, int, int, int, int]]]:
    """Share rectangles between pages, in rows. Returns (index, left, top, width, height).

    Rectangles may be turned. The big ones go first.
    """
    pages: list[list[tuple[int, int, int, int, int]]] = []
    rows: list[list[list[int]]] = []  # for each page: top, height, width used
    for index in sorted(range(len(sizes)), key=lambda i: -max(sizes[i])):
        wide, high = max(sizes[index]), min(sizes[index])
        ways = [way for way in ((wide, high), (high, wide)) if way[0] <= width and way[1] <= height]
        if not ways:
            raise ValueError("one of the sizes is larger than the paper inside its margins")
        spot = None
        for number, shelves in enumerate(rows):
            for w, h in ways:
                for shelf in shelves:
                    if h <= shelf[1] and shelf[2] + w <= width:
                        spot = (number, shelf, w, h)
                        break
                if spot:
                    break
                below = shelves[-1][0] + shelves[-1][1] + gap
                if below + h <= height:
                    shelves.append([below, h, 0])
                    spot = (number, shelves[-1], w, h)
                    break
            if spot:
                break
        if not spot:
            w, h = ways[0]
            pages.append([])
            rows.append([[0, h, 0]])
            spot = (len(rows) - 1, rows[-1][0], w, h)
        number, shelf, w, h = spot
        pages[number].append((index, shelf[2], shelf[0], w, h))
        shelf[2] += w + gap
    return pages


def print_package(
    prints: Sequence[tuple[Photo, float, float]], page: Page, cut_marks: bool = True
) -> Iterator[Image.Image]:
    """Yield pages with photos at exact sizes in millimetres, cropped to fill them."""
    blank = page.blank()
    margin = page.inset
    sizes = [(page.px(width), page.px(height)) for _, width, height in prints]
    room = blank.width - 2 * margin, blank.height - 2 * margin
    for placed in pack(sizes, *room, page.px(page.gap)):
        canvas = page.blank()
        draw = ImageDraw.Draw(canvas)
        for index, left, top, width, height in placed:
            photo = prints[index][0]
            with Image.open(photo.path) as image:
                size = ImageOps.exif_transpose(image).size
            turned = (size[0] > size[1]) != (width > height) and width != height
            picture = _fill(
                photo, *((height, width) if turned else (width, height)), (0.5, 0.5), page
            )
            if turned:
                picture = picture.transpose(Image.Transpose.ROTATE_90)
            canvas.paste(picture, (margin + left, margin + top))
            if cut_marks:
                box = (margin + left, margin + top, margin + left + width, margin + top + height)
                draw.rectangle(box, outline="#bbbbbb", width=max(1, page.px(0.1)))
        yield canvas


# ── Color profiles ───────────────────────────────────────────────

_PROFILE_FOLDERS = (
    "~/Library/ColorSync/Profiles",
    "/Library/ColorSync/Profiles",
    "/System/Library/ColorSync/Profiles",
    "/Library/Printers",
    "/Library/Application Support/Adobe/Color/Profiles",
    "C:/Windows/System32/spool/drivers/color",
)


def find_profile(name: str) -> Path:
    """Return the file of a color profile, from its path or its name."""
    path = Path(name).expanduser()
    if path.is_absolute():
        if not path.is_file():
            raise ValueError(f"no such file: {name}")
        return path
    known = []
    for folder in _PROFILE_FOLDERS:
        for parent, _, files in os.walk(Path(folder).expanduser()):
            for file in files:
                if file.lower().endswith((".icc", ".icm")):
                    if Path(file).stem.lower() == path.stem.lower() or file.lower() == name.lower():
                        return Path(parent) / file
                    known.append(Path(file).stem)
    raise ValueError(f"no color profile is called {name}. Installed: {', '.join(sorted(set(known)))}")


def to_profile(pages: Iterable[Image.Image], profile: Path) -> Iterator[Image.Image]:
    """Convert sRGB pages to the colors of a printer and its paper."""
    source = ImageCms.createProfile("sRGB")
    try:
        target = ImageCms.getOpenProfile(str(profile))
        mode = {"RGB": "RGB", "CMYK": "CMYK", "GRAY": "L"}[target.profile.xcolor_space.strip()]
        change = ImageCms.buildTransform(
            source, target, "RGB", mode, ImageCms.Intent.RELATIVE_COLORIMETRIC,
            ImageCms.Flags.BLACKPOINTCOMPENSATION,
        )  # fmt: skip
    except (ImageCms.PyCMSError, KeyError, OSError) as exc:
        raise ValueError(f"{profile.name} cannot be used to print") from exc
    for canvas in pages:
        out = ImageCms.applyTransform(canvas, change)
        assert out is not None
        out.info["icc_profile"] = profile.read_bytes()
        yield out


def book_cover(
    page: Page,
    spine: float,
    front: Photo | None,
    back: Photo | None = None,
    *,
    title: str = "",
    subtitle: str = "",
    spine_text: str = "",
    back_text: str = "",
    wrap: bool = False,
    focus: tuple[float, float] = (0.5, 0.5),
    upward: bool = False,
) -> Image.Image:
    """Draw a whole cover on one sheet: back, spine and front, with the bleed around.

    page is one side of the book. spine is in millimetres. With wrap, the front photo runs
    over the back and the spine too. upward writes the spine from bottom to top.
    """
    bleed, side, ridge = page.px(page.bleed), page.px(page.width), page.px(spine)
    height = page.px(page.height) + 2 * bleed
    canvas = Image.new("RGB", (2 * side + ridge + 2 * bleed, height), page.paper)
    front_left = bleed + side + ridge
    if wrap and front:
        canvas.paste(_fill(front, canvas.width, height, focus, page), (0, 0))
    else:
        if front:
            canvas.paste(_fill(front, side + bleed, height, focus, page), (front_left, 0))
        if back:
            canvas.paste(_fill(back, side + bleed, height, (0.5, 0.5), page), (0, 0))
    ink = page.ink
    size = min(page.px(12), round(side / 12))
    if title:
        top = bleed + page.px(page.height) * 0.68
        if front:
            # A band behind the title, so it reads over any photo.
            tall = round(size * (3.4 if subtitle else 2.2))
            band = Image.new("RGBA", (side + bleed, tall), (0, 0, 0, 110))
            canvas.paste(band, (front_left, round(top - size * 0.6)), band)
            ink = "#f2f2f2"
        write_line(canvas, title, (front_left, top, side, size), size, ink)
        if subtitle:
            under = (front_left, top + size * 1.5, side, size)
            write_line(canvas, subtitle, under, round(size * 0.5), ink)
    if back_text:
        inset = page.px(max(page.margin, 15))
        box = (bleed + inset, bleed + inset, side - 2 * inset, page.px(page.height) - 2 * inset)
        # Light letters over a photo.
        _write_text(canvas, back_text, box, replace(page, dark=page.dark or bool(back or wrap)))
    if spine_text and ridge >= page.px(4):
        # Written along the spine, at most 70 % of its width high.
        strip = Image.new("RGBA", (page.px(page.height), ridge), (0, 0, 0, 0))
        letters = min(round(ridge * 0.7), page.px(9))
        box = (page.px(10), (ridge - letters) / 2, strip.width - page.px(20), letters)
        color = "#f2f2f2" if wrap and front else page.ink
        write_line(strip, spine_text, box, letters, color)
        turned = strip.rotate(90 if upward else -90, expand=True)
        canvas.paste(turned, (bleed + side, bleed), turned)
    if not page.marks:
        return canvas
    marked = finished(canvas, replace(page, width=2 * page.width + spine))
    # Fold marks above and below each edge of the spine.
    draw, edge = ImageDraw.Draw(marked), page.px(9)
    thin, length = max(1, page.px(0.1)), page.px(5)
    for x in (edge + bleed + side, edge + bleed + side + ridge):
        draw.line([(x, edge - page.px(2)), (x, edge - page.px(2) - length)], "black", thin)
        bottom = marked.height - edge + page.px(2)
        draw.line([(x, bottom), (x, bottom + length)], "black", thin)
    return marked


def save_pdf(pages: Iterable[Image.Image], path: Path, dpi: int) -> int:
    """Write the pages one at a time, so a long book does not fill the memory."""
    count = 0
    for canvas in pages:
        canvas.save(path, "PDF", resolution=dpi, quality=92, append=count > 0)
        count += 1
    return count


def save_jpegs(pages: Iterable[Image.Image], path: Path, dpi: int) -> list[Path]:
    """Write one numbered JPEG per page."""
    written = []
    for number, canvas in enumerate(pages, start=1):
        target = path if number == 1 else path.with_name(f"{path.stem}-{number}{path.suffix}")
        profile = canvas.info.get("icc_profile")
        canvas.save(target, "JPEG", quality=92, dpi=(dpi, dpi), icc_profile=profile)
        written.append(target)
    return written


_SLIDESHOW = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>%(title)s</title><style>
html,body{margin:0;height:100%%;background:#000;color:#eee;overflow:hidden;
 font-family:-apple-system,"Helvetica Neue",Arial,sans-serif}
figure{position:absolute;inset:0;margin:0;opacity:0;transition:opacity %(fade)ss}
figure.on{opacity:1}
img{width:100%%;height:100%%;object-fit:contain}
figcaption{position:absolute;bottom:3vh;width:100%%;text-align:center;font-size:2.2vh;
 text-shadow:0 0 6px #000}
#start{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;
 justify-content:center;gap:2vh;cursor:pointer;background:#000;z-index:2;
 border:0;color:inherit;font:inherit;width:100%%}
#start b{font-size:6vh;font-weight:300}#start span{opacity:.6}
</style></head><body>
<button id="start"><b>%(title)s</b><span>&#9654;</span></button>
%(slides)s
%(audio)s
<script>
const seconds=%(seconds)s, slides=[...document.querySelectorAll("figure")];
const audio=document.querySelector("audio");let at=0,timer=null;
function show(n){slides[at].classList.remove("on");at=(n+slides.length)%%slides.length;
 slides[at].classList.add("on")}
function play(){clearInterval(timer);timer=setInterval(()=>show(at+1),seconds*1000);
 if(audio)audio.play()}
function pause(){clearInterval(timer);timer=null;if(audio)audio.pause()}
document.getElementById("start").onclick=e=>{e.currentTarget.remove();
 if(document.documentElement.requestFullscreen)
  document.documentElement.requestFullscreen().catch(()=>{});show(0);play()};
addEventListener("keydown",e=>{const start=document.getElementById("start");if(start)return;
 if(e.key==="ArrowRight")show(at+1);else if(e.key==="ArrowLeft")show(at-1);
 else if(e.key===" ")return timer?pause():play();else return;if(timer)play()});
</script></body></html>
"""


def _data_uri(path: Path, kind: str) -> str:
    return f"data:{kind};base64,{base64.b64encode(path.read_bytes()).decode()}"


def slideshow(
    photos: Sequence[Photo], *, title: str, seconds: float, fade: float, music: Path | None = None
) -> str:
    """Return a web page that plays the photos, with everything inside it."""
    slides = []
    for photo in photos:
        caption = f"<figcaption>{html.escape(photo.caption)}</figcaption>" if photo.caption else ""
        slides.append(
            f'<figure><img alt="" src="{_data_uri(photo.path, "image/jpeg")}">{caption}</figure>'
        )
    audio = ""
    if music:
        kind = mimetypes.guess_type(music.name)[0] or ""
        if not kind.startswith("audio/"):
            raise ValueError("music must be an audio file, such as .mp3 or .m4a")
        audio = f'<audio loop src="{_data_uri(music, kind)}"></audio>'
    return _SLIDESHOW % {
        "title": html.escape(title),
        "fade": json.dumps(fade),
        "seconds": json.dumps(seconds),
        "slides": "\n".join(slides),
        "audio": audio,
    }
