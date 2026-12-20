"""Finds dust spots and tilted horizons on a preview. No Lightroom needed."""

from __future__ import annotations

import io
import math
from array import array
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw, ImageFilter

# Dust: darker than its surroundings by this much, in grey levels, on a smooth area.
_DUST_DEPTH = 7
# Areas busier than this, in mean grey levels of detail, hide dust and fake it.
_SMOOTH = 2.5
_MIN_AREA, _MAX_AREA = 3, 400
_MAX_SPOTS = 60


@dataclass(frozen=True)
class Spot:
    """A dark speck, as fractions of the picture: middle, radius and how dark it is."""

    x: float
    y: float
    radius: float
    depth: float


def _grey(jpeg: bytes, edge: int) -> Image.Image:
    with Image.open(io.BytesIO(jpeg)) as image:
        picture = image.convert("L")
    picture.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    return picture


def _blobs(mask: Image.Image) -> list[list[int]]:
    """Return the pixels of each group of touching white pixels, as indices."""
    width = mask.width
    data = bytearray(mask.tobytes())
    blobs = []
    start = data.find(255)
    while start != -1:
        blob, stack = [], [start]
        data[start] = 0
        while stack:
            index = stack.pop()
            blob.append(index)
            x = index % width
            for near in (
                index - width,
                index + width,
                index - 1 if x else -1,
                index + 1 if x + 1 < width else -1,
            ):
                if 0 <= near < len(data) and data[near] == 255:
                    data[near] = 0
                    stack.append(near)
        blobs.append(blob)
        start = data.find(255, start + 1)
    return blobs


def _alone(grey: Image.Image, x: float, y: float, reach: float) -> bool:
    """Whether a speck sits on an even area: the ring around it is all one shade.

    A dark rock in the mist or a leaf against the sky has light on one side and dark on
    the other; dust has the same sky all around, a little lighter than its middle.
    """
    ring = []
    for step in range(16):
        turn = step * math.pi / 8
        px, py = round(x + reach * math.cos(turn)), round(y + reach * math.sin(turn))
        if not (0 <= px < grey.width and 0 <= py < grey.height):
            return False
        ring.append(grey.getpixel((px, py)))
    centre = grey.getpixel((round(x), round(y)))
    spread, below = max(ring) - min(ring), min(ring) - centre
    return below > 0 and spread < max(3, 0.5 * below)


def find_dust(jpeg: bytes, edge: int = 2048, sensitivity: float = 1) -> list[Spot]:
    """Find small dark specks on smooth areas, such as sensor dust on a sky.

    sensitivity 2 finds fainter specks, and more false ones.
    """
    grey = _grey(jpeg, edge)
    radius = max(2, round(max(grey.size) / 300))
    around = grey.filter(ImageFilter.MedianFilter(9)).filter(ImageFilter.GaussianBlur(radius))
    darker = ImageChops.subtract(around, grey)
    # How busy the surroundings are: the mean detail over a wide area, where one speck
    # weighs little and leaves or grass weigh a lot.
    detail = ImageChops.difference(grey, grey.filter(ImageFilter.GaussianBlur(radius)))
    busy = detail.point(lambda v: min(255, v * 4)).filter(ImageFilter.BoxBlur(8 * radius))
    depth = _DUST_DEPTH / sensitivity
    deep = darker.point(lambda v: 255 if v >= depth else 0)
    calm = busy.point(lambda v: 255 if v <= 4 * _SMOOTH * sensitivity else 0)
    candidates = ImageChops.multiply(deep, calm)
    # Not at the very edge, where vignetting and borders look like specks.
    border = max(3, radius * 2)
    inside = Image.new("L", grey.size, 0)
    ImageDraw.Draw(inside).rectangle(
        (border, border, grey.width - border - 1, grey.height - border - 1), fill=255
    )
    candidates = ImageChops.multiply(candidates, inside)
    width, height = grey.size
    found = []
    shade = darker.tobytes()
    soft = grey.filter(ImageFilter.GaussianBlur(1))
    for blob in _blobs(candidates):
        if not _MIN_AREA <= len(blob) <= _MAX_AREA:
            continue
        xs, ys = [i % width for i in blob], [i // width for i in blob]
        wide, tall = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
        # Dust is round: a thin line is a wire, a branch, an edge.
        if max(wide, tall) > 2.5 * min(wide, tall) or len(blob) < 0.4 * wide * tall:
            continue
        middle_x, middle_y = sum(xs) / len(xs), sum(ys) / len(ys)
        if not _alone(soft, middle_x, middle_y, max(wide, tall) / 2 + radius + 2):
            continue
        found.append(
            Spot(
                x=round(sum(xs) / len(xs) / width, 4),
                y=round(sum(ys) / len(ys) / height, 4),
                radius=round(max(wide, tall) / 2 / max(width, height), 4),
                depth=float(max(shade[i] for i in blob)),
            )
        )
    found.sort(key=lambda spot: spot.depth, reverse=True)
    return found[:_MAX_SPOTS]


def mark_spots(jpeg: bytes, spots: list[Spot], edge: int = 1400) -> bytes:
    """Draw a numbered circle around each spot, to show the user."""
    with Image.open(io.BytesIO(jpeg)) as image:
        picture = image.convert("RGB")
    picture.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(picture)
    long_side = max(picture.size)
    for number, spot in enumerate(spots, start=1):
        x, y = spot.x * picture.width, spot.y * picture.height
        r = max(8, spot.radius * long_side * 3)
        draw.ellipse((x - r, y - r, x + r, y + r), outline="#ff3030", width=2)
        draw.text((x + r + 2, y - r), str(number), fill="#ff3030")
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=88)
    return out.getvalue()


@dataclass(frozen=True)
class Tilt:
    """How far lines lean, in degrees counterclockwise, and how sure the measure is (0 to 1)."""

    horizontal: float | None
    horizontal_confidence: float
    vertical: float | None
    vertical_confidence: float


_SOBEL_X = (-1, 0, 1, -2, 0, 2, -1, 0, 1)
_SOBEL_Y = (-1, -2, -1, 0, 0, 0, 1, 2, 1)
_RANGE = 10.0


def _edges(grey: Image.Image, kernel: tuple[int, ...]) -> Image.Image:
    """Return how strongly brightness changes in one direction, as a float image."""
    signed = grey.filter(ImageFilter.Kernel((3, 3), kernel, scale=8, offset=128))
    # Pillow leaves the outer pixels as they were: they are not edges.
    signed = signed.crop((2, 2, signed.width - 2, signed.height - 2))
    return signed.point(lambda v: abs(v - 128) * 2).convert("F")


def _alignment(edges: Image.Image, angle: float, across: bool) -> float:
    """How well edges line up with rows (or columns) once turned by angle."""
    turned = edges.rotate(angle, resample=Image.Resampling.BILINEAR)
    size = (1, turned.height) if across else (turned.width, 1)
    profile = array("f", turned.resize(size, Image.Resampling.BOX).tobytes())
    mean = sum(profile) / len(profile)
    return sum((value - mean) ** 2 for value in profile) / len(profile)


def _best_angle(edges: Image.Image, across: bool) -> tuple[float | None, float]:
    """Find the turn that lines the edges up best: coarse, then fine."""
    coarse = {
        step / 2: _alignment(edges, step / 2, across)
        for step in range(int(-2 * _RANGE), int(2 * _RANGE) + 1)
    }
    best = max(coarse, key=coarse.__getitem__)
    fine = {
        best + step / 20: _alignment(edges, best + step / 20, across)
        for step in range(-10, 11)
        if abs(best + step / 20) <= _RANGE
    }
    found = max(fine, key=fine.__getitem__)
    values = sorted(coarse.values())
    typical, peak = values[len(values) // 2], fine[found]
    if peak <= 0:
        return None, 0.0
    # A clear line stands far above the other angles; a picture without lines does not.
    return round(-found, 2), round(max(0.0, 1 - typical / peak), 2)


def measure_tilt(jpeg: bytes, edge: int = 700) -> Tilt:
    """Measure how much the near-level and near-upright lines of a picture lean.

    Turns the picture by up to 10 degrees each way and keeps the angle where its edges
    line up best. A horizon, a shoreline, a roof or a wall gives a clear answer, with a
    high confidence; a landscape without lines does not.
    """
    grey = _grey(jpeg, edge).filter(ImageFilter.GaussianBlur(1))
    horizontal, horizontal_share = _best_angle(_edges(grey, _SOBEL_Y), across=True)
    vertical, vertical_share = _best_angle(_edges(grey, _SOBEL_X), across=False)
    return Tilt(horizontal, horizontal_share, vertical, vertical_share)
