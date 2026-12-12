"""Composes exported photos into pages and slideshows. No Lightroom needed."""

from __future__ import annotations

import base64
import html
import itertools
import json
import mimetypes
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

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
        return self.px(max(self.width, self.height))

    @property
    def paper(self) -> str:
        return "#161616" if self.dark else "white"

    @property
    def ink(self) -> str:
        return "#e8e8e8" if self.dark else "#222222"

    def blank(self) -> Image.Image:
        return Image.new("RGB", (self.px(self.width), self.px(self.height)), self.paper)


Box = tuple[float, float, float, float]  # left, top, width, height


def _font(pixels: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in _FONTS:
        try:
            return ImageFont.truetype(name, pixels)
        except OSError:
            continue
    return ImageFont.load_default(pixels)


def _write(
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


def _place(canvas: Image.Image, photo: Photo, box: Box, page: Page, text_height: float) -> None:
    """Draw a whole photo in the box, never cropped, with its caption under it."""
    left, top, width, height = box
    room = height - text_height
    image = _open(photo.path, (round(width), round(room)))
    image = ImageOps.contain(image, (max(1, round(width)), max(1, round(room))))
    x = round(left + (width - image.width) / 2)
    y = round(top + (room - image.height) / 2)
    canvas.paste(image, (x, y))
    if photo.caption and text_height:
        line = (left, y + image.height + text_height * 0.2, width, text_height)
        _write(canvas, photo.caption, line, round(text_height * 0.6), page.ink)


def contact_sheets(
    photos: Sequence[Photo], page: Page, columns: int, rows: int, title: str = ""
) -> Iterator[Image.Image]:
    """Yield pages with the photos in a grid."""
    margin, gap = page.px(page.margin), page.px(page.gap)
    header = page.px(10) if title else 0
    text_height = page.px(4.5) if any(photo.caption for photo in photos) else 0
    per_page = columns * rows
    total = (len(photos) + per_page - 1) // per_page
    for number in range(total):
        canvas = page.blank()
        inside = canvas.width - 2 * margin
        if title:
            suffix = f"  ({number + 1}/{total})" if total > 1 else ""
            _write(canvas, title + suffix, (margin, margin, inside, header), page.px(5), page.ink)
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


def book(
    photos: Sequence[Photo],
    page: Page,
    pages: Iterable[Sequence[int]],
    *,
    title: str = "",
    subtitle: str = "",
    cover: Photo | None = None,
    page_numbers: bool = True,
) -> Iterator[Image.Image]:
    """Yield the cover, when there is a title, then one page per group of photos."""
    if title:
        canvas = page.blank()
        margin = page.px(page.margin)
        inside = canvas.width - 2 * margin
        picture = canvas.height * 0.72 if cover else canvas.height * 0.4
        if cover:
            box = (margin, margin, inside, picture - margin)
            _place(canvas, replace(cover, caption=""), box, page, 0)
        size = min(page.px(12), round(canvas.width / 12))
        top = picture + size * 0.7
        _write(canvas, title, (margin, top, inside, size), size, page.ink)
        if subtitle:
            under = (margin, top + size * 1.5, inside, size)
            _write(canvas, subtitle, under, round(size * 0.5), page.ink)
        yield canvas

    for number, indexes in enumerate(pages, start=1):
        canvas = page.blank()
        group = [photos[index] for index in indexes]
        ratios = []
        for photo in group:
            with Image.open(photo.path) as image:
                width, height = ImageOps.exif_transpose(image).size
                ratios.append(width / height)
        margin = page.px(page.margin)
        text = page.px(6) if any(photo.caption for photo in group) else 0
        area = (canvas.width - 2 * margin, canvas.height - 2 * margin)
        for photo, (left, top, width, height) in zip(
            group, arrange(ratios, *area, page.px(page.gap), text)
        ):
            _place(canvas, photo, (margin + left, margin + top, width, height), page, text)
        if page_numbers and page.margin >= 8:
            line = (margin, canvas.height - margin * 0.62, area[0], margin)
            _write(canvas, str(number), line, page.px(2.8), page.ink)
        yield canvas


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
        canvas.save(target, "JPEG", quality=92, dpi=(dpi, dpi))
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
