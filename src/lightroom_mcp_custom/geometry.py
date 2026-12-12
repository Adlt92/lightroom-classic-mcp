"""Places a crop in the form Lightroom stores: two opposite corners of a turned rectangle."""

from __future__ import annotations

import math
import re
from dataclasses import replace
from typing import Any

from .masks import _ORIENTATIONS, _SWAPPED, Frame

_MIRRORED = frozenset({"BA", "DC", "CB", "AD"})


def ratio_of(aspect: str, frame: Frame) -> float:
    """Turn "4:5", "original" or "current" into a width to height ratio, as shown."""
    if aspect == "original":
        size = replace(frame, crop=(0, 0, 1, 1), angle=0).shown
    elif aspect == "current":
        size = frame.shown
    else:
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[:x/]\s*(\d+(?:\.\d+)?)\s*", aspect)
        if not match or not float(match[1]) or not float(match[2]):
            raise ValueError("aspect must look like 4:5, or be original or current")
        size = float(match[1]), float(match[2])
    return size[0] / size[1]


def crop(
    frame: Frame, *, aspect: str, angle: float | None, center: tuple[float, float] | None,
    zoom: float = 1,
) -> dict[str, Any]:  # fmt: skip
    """Return the largest crop of this shape, its middle as close to center as it fits.

    angle turns the picture clockwise. center is a point of the uncropped photo as shown.
    """
    if not 1 <= zoom <= 20:
        raise ValueError("zoom goes from 1 to 20")
    if angle is not None and not -45 <= angle <= 45:
        raise ValueError("angle goes from -45 to 45")
    ratio = ratio_of(aspect, frame)
    mirrored = frame.orientation in _MIRRORED
    # Lightroom turns the frame, which goes the other way than the picture inside it.
    turn = frame.angle if angle is None else (angle if mirrored else -angle)
    if frame.orientation in _SWAPPED:
        ratio = 1 / ratio
    cos, sin = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    width_share = ratio * abs(cos) + abs(sin)
    height_share = ratio * abs(sin) + abs(cos)
    height = min(frame.width / width_share, frame.height / height_share) / zoom
    half_x, half_y = height * width_share / 2, height * height_share / 2

    if center is not None:
        x, y = _ORIENTATIONS[frame.orientation](*center)
        x, y = x * frame.width, y * frame.height
    else:
        x, y = frame.pixels(0.5, 0.5)
    x = min(frame.width - half_x, max(half_x, x))
    y = min(frame.height - half_y, max(half_y, y))

    width = height * ratio
    dx, dy = (width * cos - height * sin) / 2, (width * sin + height * cos) / 2

    def inside(value: float) -> float:
        return round(min(1.0, max(0.0, value)), 6)

    return {
        "CropAngle": round(turn, 4),
        "CropLeft": inside((x - dx) / frame.width), "CropTop": inside((y - dy) / frame.height),
        "CropRight": inside((x + dx) / frame.width), "CropBottom": inside((y + dy) / frame.height),
    }  # fmt: skip
