"""Works out how to bring photos to the same brightness and color. No Lightroom needed."""

from __future__ import annotations

import io
import math
import statistics
from dataclasses import dataclass

from PIL import Image

_EDGE = 256
_LINEAR = tuple(
    (v / 255 / 12.92) if v <= 10 else ((v / 255 + 0.055) / 1.055) ** 2.4 for v in range(256)
)


@dataclass(frozen=True)
class Tone:
    """Brightness in stops, warmth as log2(red/blue), green as log2(green/mean of the two).

    contrast is log2 of the spread of the grey values, colors log2 of how colorful the
    picture is (Hasler and Süsstrunk): one more means twice as much.
    """

    light: float
    warmth: float
    green: float
    contrast: float = 0
    colors: float = 0


def tone(jpeg: bytes) -> Tone:
    """Measure a preview. Clipped and black areas say nothing of color, so they are left out."""
    with Image.open(io.BytesIO(jpeg)) as image:
        picture = image.convert("RGB")
    picture.thumbnail((_EDGE, _EDGE))
    data = picture.tobytes()
    lights = []
    sums = [0.0, 0.0, 0.0]
    # Sums and squares of grey, red against green, yellow against blue.
    moments = [0.0] * 6
    for index in range(0, len(data), 3):
        red, green, blue = data[index], data[index + 1], data[index + 2]
        grey, rg, yb = 0.299 * red + 0.587 * green + 0.114 * blue, red - green, (red + green) / 2 - blue
        moments[0] += grey
        moments[1] += grey * grey
        moments[2] += rg
        moments[3] += rg * rg
        moments[4] += yb
        moments[5] += yb * yb
        values = _LINEAR[red], _LINEAR[green], _LINEAR[blue]
        lights.append(0.2126 * values[0] + 0.7152 * values[1] + 0.0722 * values[2])
        if max(red, green, blue) < 250 and min(red, green, blue) > 8:
            for band in range(3):
                sums[band] += values[band]
    # The middle of the picture counts: neither a window nor a black suit decides alone.
    lights.sort()
    middle = lights[len(lights) // 4 : max(len(lights) * 3 // 4, len(lights) // 4 + 1)]
    light = math.log2(max(sum(middle) / len(middle), 1e-4))
    count = len(data) // 3

    def spread(total: float, squares: float) -> tuple[float, float]:
        mean = total / count
        return mean, math.sqrt(max(squares / count - mean * mean, 0))

    _, grey_spread = spread(moments[0], moments[1])
    (rg_mean, rg_spread), (yb_mean, yb_spread) = spread(*moments[2:4]), spread(*moments[4:6])
    colorful = math.hypot(rg_spread, yb_spread) + 0.3 * math.hypot(rg_mean, yb_mean)
    contrast, colors = math.log2(grey_spread + 1), math.log2(colorful + 1)
    if min(sums) <= 0:
        return Tone(light, 0, 0, contrast, colors)
    red, green, blue = sums
    return Tone(
        light, math.log2(red / blue), math.log2(green / math.sqrt(red * blue)), contrast, colors
    )


def middle(tones: list[Tone]) -> Tone:
    """Return the typical tone of a series."""
    return Tone(*(statistics.median(getattr(item, key) for item in tones) for key in _KEYS))


_KEYS = ("light", "warmth", "green", "contrast", "colors")


class Slider:
    """Finds the value of one slider that brings a measure to its goal, try after try."""

    def __init__(self, value: float, slope: float, low: float, high: float, step: float) -> None:
        self.value = value
        self.slope = slope  # change of the measure for one unit of the slider
        self.low, self.high, self.step = low, high, step
        self._last: tuple[float, float] | None = None

    def towards(self, measured: float, goal: float) -> float:
        """Return the next value to try."""
        if self._last is not None:
            moved = self.value - self._last[0]
            seen = (measured - self._last[1]) / moved if moved else 0
            # Trust what was seen, unless it is noise or goes the wrong way.
            if seen and 0.25 < seen / self.slope < 4:
                self.slope = seen
        self._last = (self.value, measured)
        by = max(-self.step, min(self.step, (goal - measured) / self.slope))
        self.value = max(self.low, min(self.high, self.value + by))
        return self.value


CURVES: dict[str, list[list[float]]] = {
    "linear": [[0, 0], [255, 255]],
    "soft_contrast": [[0, 0], [64, 58], [192, 198], [255, 255]],
    "medium_contrast": [[0, 0], [32, 22], [64, 56], [128, 128], [192, 196], [255, 255]],
    "strong_contrast": [[0, 0], [32, 16], [64, 50], [128, 128], [192, 202], [255, 255]],
    "matte": [[0, 28], [48, 52], [128, 128], [208, 206], [255, 240]],
    "faded_film": [[0, 40], [64, 70], [128, 130], [192, 190], [255, 226]],
    "bright": [[0, 0], [64, 78], [128, 148], [192, 208], [255, 255]],
    "dark": [[0, 0], [64, 50], [128, 108], [192, 176], [255, 255]],
    "negative": [[0, 255], [255, 0]],
}
