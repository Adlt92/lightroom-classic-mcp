"""Builds the data Lightroom stores for masks. No Lightroom needed.

Adobe does not document this format. The shapes of gradients, brushes, ranges and AI
selections, and the brush feather table, follow what Automaat/lightroom-mcp worked out
(MIT, see THIRD_PARTY_NOTICES.md). The plugin checks every write by reading it back.

Callers place shapes on the photo as it is shown, crop included: x goes from 0 (left) to
1 (right), y from 0 (top) to 1 (bottom).
"""

from __future__ import annotations

import bisect
import copy
import io
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageCms

from .validators import validate_tone_curve

PEOPLE = {
    "person": (13, "Person"),
    "face_skin": (2, "Facial Skin"),
    "body_skin": (4, "Body Skin"),
    "eyebrows": (9, "Eyebrows"),
    "eye_whites": (8, "Eye Sclera"),
    "iris_and_pupil": (3, "Iris and Pupil"),
    "lips": (6, "Lips"),
    "teeth": (12, "Teeth"),
    "hair": (5, "Hair"),
    "facial_hair": (7, "Facial Hair"),
    "clothes": (11, "Clothes"),
}
LANDSCAPE = {
    "sky": (50006, "Sky"),
    "water": (50007, "Water"),
    "vegetation": (50005, "Vegetation"),
    "mountains": (50002, "Mountains"),
    "architecture": (50001, "Architecture"),
    "natural_ground": (50004, "Natural Ground"),
    "artificial_ground": (50003, "Artificial Ground"),
    "snow": (50008, "Snow"),
}
# type -> (MaskSubType, MaskSubCategoryID, name)
_AI = {"subject": (1, None, "Subject"), "sky": (2, None, "Sky"), "background": (0, 22, "Background")}
_PEOPLE_SUBTYPE = 3

PART_TYPES = (
    "linear", "radial", "brush", "luminance", "color", "depth",
    "subject", "sky", "background", "people", "landscape",
)  # fmt: skip
MODES = ("add", "subtract", "intersect")

# Slider -> (stored field, divisor, low, high)
_HUNDRED = 100
SLIDERS: dict[str, tuple[str, float, float, float]] = {
    "Exposure": ("LocalExposure2012", 4, -4, 4),
    "Contrast": ("LocalContrast2012", _HUNDRED, -100, 100),
    "Highlights": ("LocalHighlights2012", _HUNDRED, -100, 100),
    "Shadows": ("LocalShadows2012", _HUNDRED, -100, 100),
    "Whites": ("LocalWhites2012", _HUNDRED, -100, 100),
    "Blacks": ("LocalBlacks2012", _HUNDRED, -100, 100),
    "Texture": ("LocalTexture", _HUNDRED, -100, 100),
    "Clarity": ("LocalClarity2012", _HUNDRED, -100, 100),
    "Dehaze": ("LocalDehaze", _HUNDRED, -100, 100),
    "Temperature": ("LocalTemperature", _HUNDRED, -100, 100),
    "Tint": ("LocalTint", _HUNDRED, -100, 100),
    "Hue": ("LocalHue", 180, -180, 180),
    "Saturation": ("LocalSaturation", _HUNDRED, -100, 100),
    "ToningHue": ("LocalToningHue", 1, 0, 360),
    "ToningSaturation": ("LocalToningSaturation", _HUNDRED, 0, 100),
    "Sharpness": ("LocalSharpness", _HUNDRED, -100, 100),
    "LuminanceNoise": ("LocalLuminanceNoise", _HUNDRED, -100, 100),
    "Moire": ("LocalMoire", _HUNDRED, -100, 100),
    "Defringe": ("LocalDefringe", _HUNDRED, -100, 100),
    "Grain": ("LocalGrain", _HUNDRED, -100, 100),
    "Glow": ("LocalGlow", _HUNDRED, -100, 100),
    "RefineSaturation": ("LocalCurveRefineSaturation", 1, 0, 100),
    **{
        f"ColorGrade{zone}{name}": (f"LocalColorGrade{zone}{name}", 1, low, high)
        for zone in ("Shadow", "Midtone", "Highlight", "Global")
        for name, low, high in (("Hue", 0, 360), ("Sat", 0, 100), ("Lum", -100, 100))
    },
    "ColorGradeBlending": ("LocalColorGradeBlending", 1, 0, 100),
    "ColorGradeBalance": ("LocalColorGradeBalance", 1, -100, 100),
}
# Every other slider rests at 0.
RESTING = {"RefineSaturation": 100, "ColorGradeBlending": 50}
CURVES = {"all": "MainCurve", "red": "RedCurve", "green": "GreenCurve", "blue": "BlueCurve"}

_MAX_STROKES = 50
_MAX_POINTS = 1000
_MAX_DABS = 2000
_DAB_SPACING = 0.5  # in radii

# feather 0..1 -> scale of the radius, weight of the centre
_FEATHER = (
    (0, 0.392053, 1), (0.02, 0.394077, 0.934595), (0.05, 0.397636, 0.843964),
    (0.1, 0.405332, 0.710941), (0.15, 0.415990, 0.597666), (0.2, 0.430693, 0.501304),
    (0.25, 0.450700, 0.419401), (0.3, 0.477400, 0.349837), (0.35, 0.512008, 0.290787),
    (0.4, 0.554709, 0.240684), (0.45, 0.603801, 0.198184), (0.5, 0.656012, 0.16214),
    (0.55, 0.707956, 0.131575), (0.6, 0.757206, 0.105656), (0.65, 0.802427, 0.083679),
    (0.7, 0.843085, 0.065044), (0.75, 0.879117, 0.049246), (0.8, 0.910729, 0.035858),
    (0.85, 0.938245, 0.024519), (0.9, 0.962042, 0.014927), (0.95, 0.982506, 0.006825),
    (1, 1, 0),
)  # fmt: skip

Point = tuple[float, float]

# The photo as shown -> the file as stored, for each orientation Lightroom names.
_ORIENTATIONS = {
    "AB": lambda u, v: (u, v),
    "BA": lambda u, v: (1 - u, v),
    "CD": lambda u, v: (1 - u, 1 - v),
    "DC": lambda u, v: (u, 1 - v),
    "CB": lambda u, v: (v, u),
    "BC": lambda u, v: (v, 1 - u),
    "AD": lambda u, v: (1 - v, 1 - u),
    "DA": lambda u, v: (1 - v, u),
}
_SWAPPED = frozenset({"CB", "BC", "AD", "DA"})


@dataclass(frozen=True)
class Frame:
    """Where the shown picture lies in the stored file, in pixels of the file."""

    width: float
    height: float
    orientation: str = "AB"
    crop: tuple[float, float, float, float] = (0, 0, 1, 1)  # left, top, right, bottom
    angle: float = 0

    @classmethod
    def of(cls, settings: dict[str, Any], shown_size: tuple[float, float]) -> Frame:
        """Read it from develop settings and the uncropped size as shown."""
        orientation = str(settings.get("orientation") or "AB")
        if orientation not in _ORIENTATIONS:
            raise ValueError(f"unknown orientation {orientation}: no mask was written")
        width, height = shown_size
        if orientation in _SWAPPED:
            width, height = height, width
        crop = tuple(
            float(settings.get(name, default))
            for name, default in (
                ("CropLeft", 0), ("CropTop", 0), ("CropRight", 1), ("CropBottom", 1),
            )  # fmt: skip
        )
        return cls(width, height, orientation, crop, float(settings.get("CropAngle") or 0))  # type: ignore[arg-type]

    def _axes(self) -> tuple[Point, Point, float, float]:
        """Return the two sides of the crop as unit vectors, with their lengths."""
        left, top, right, bottom = self.crop
        dx, dy = (right - left) * self.width, (bottom - top) * self.height
        turn = math.radians(self.angle)
        across = (math.cos(turn), math.sin(turn))
        down = (-across[1], across[0])
        return across, down, dx * across[0] + dy * across[1], dx * down[0] + dy * down[1]

    @property
    def shown(self) -> tuple[float, float]:
        """Size of the shown picture, in pixels."""
        _, _, width, height = self._axes()
        return (height, width) if self.orientation in _SWAPPED else (width, height)

    @property
    def long_edge(self) -> float:
        return max(self.width, self.height)

    def pixels(self, x: float, y: float) -> Point:
        """Return where a point of the shown picture is in the file, in pixels."""
        u, v = _ORIENTATIONS[self.orientation](x, y)
        across, down, width, height = self._axes()
        return (
            self.crop[0] * self.width + u * width * across[0] + v * height * down[0],
            self.crop[1] * self.height + u * width * across[1] + v * height * down[1],
        )

    def stored(self, x: float, y: float) -> Point:
        """Same as pixels, as fractions of the file."""
        px, py = self.pixels(x, y)
        return round(px / self.width, 6), round(py / self.height, 6)


def _number(value: Any, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a number")
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low:g} and {high:g}")
    return float(value)


def _point(value: Any, name: str, margin: float = 0) -> Point:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"{name} must be [x, y], from 0 to 1")
    low, high = -margin, 1 + margin
    return _number(value[0], f"{name} x", low, high), _number(value[1], f"{name} y", low, high)


def _linear(part: dict[str, Any], frame: Frame) -> dict[str, Any]:
    # A gradient may start or end outside the photo.
    start, end = _point(part.get("start"), "start", 1), _point(part.get("end"), "end", 1)
    if math.dist(start, end) < 0.001:
        raise ValueError("start and end of a linear gradient must be apart")
    full, zero = frame.stored(*start), frame.stored(*end)
    return {
        "What": "Mask/Gradient", "MaskName": "Linear Gradient",
        "FullX": full[0], "FullY": full[1], "ZeroX": zero[0], "ZeroY": zero[1],
    }  # fmt: skip


def _radial(part: dict[str, Any], frame: Frame) -> dict[str, Any]:
    x, y = _point(part.get("center"), "center", 1)
    shown_width, shown_height = frame.shown
    half_width = _number(part.get("width"), "width", 0.001, 4) * shown_width / 2
    half_height = _number(part.get("height"), "height", 0.001, 4) * shown_height / 2
    turn = math.radians(_number(part.get("rotation", 0), "rotation", -360, 360))

    def edge(length: float, angle: float) -> Point:
        return frame.pixels(
            x + length * math.cos(angle) / shown_width, y + length * math.sin(angle) / shown_height
        )

    center, side = frame.pixels(x, y), edge(half_width, turn)
    angle = math.degrees(math.atan2(side[1] - center[1], side[0] - center[0])) % 180
    # Lightroom keeps the angle within 45 degrees and swaps the axes beyond that.
    if angle > 135:
        angle -= 180
    elif angle > 45:
        angle -= 90
        half_width, half_height = half_height, half_width
    stored_turn = math.radians(angle)
    box_x = (half_width * math.cos(stored_turn) - half_height * math.sin(stored_turn)) / frame.width
    box_y = (half_width * math.sin(stored_turn) + half_height * math.cos(stored_turn)) / frame.height
    cx, cy = center[0] / frame.width, center[1] / frame.height
    return {
        "What": "Mask/CircularGradient", "MaskName": "Radial Gradient",
        "Left": cx - box_x, "Right": cx + box_x, "Top": cy - box_y, "Bottom": cy + box_y,
        "Angle": round(angle, 6), "Feather": _number(part.get("feather", 50), "feather", 0, 100),
        "Midpoint": 50, "Roundness": 0, "Version": 2,
    }  # fmt: skip


def _feather(value: float) -> tuple[float, float]:
    index = max(1, bisect.bisect_left(_FEATHER, (value,)))
    low, high = _FEATHER[index - 1], _FEATHER[min(index, len(_FEATHER) - 1)]
    share = (value - low[0]) / (high[0] - low[0]) if high[0] > low[0] else 0
    return low[1] + (high[1] - low[1]) * share, low[2] + (high[2] - low[2]) * share


def _stroke(stroke: Any, frame: Frame) -> dict[str, Any]:
    if not isinstance(stroke, dict):
        raise ValueError("each stroke is an object with points")
    if unknown := set(stroke) - {"points", "radius", "feather", "flow", "density", "erase"}:
        raise ValueError(f"unknown key in a stroke: {', '.join(sorted(unknown))}")
    points = stroke.get("points")
    if not isinstance(points, list) or not 1 <= len(points) <= _MAX_POINTS:
        raise ValueError(f"a stroke needs 1 to {_MAX_POINTS} points")
    path = [frame.pixels(*_point(point, "a point of a stroke")) for point in points]
    scale, weight = _feather(_number(stroke.get("feather", 100), "feather", 0, 100) / 100)
    # The caller's radius is a share of the long edge of the shown picture.
    size = _number(stroke.get("radius", 0.05), "radius", 0.001, 1) * max(frame.shown)
    radius = size * scale
    flow = round(_number(stroke.get("flow", 1), "flow", 0.01, 1), 4)

    dabs = [path[0]]
    for start, end in zip(path, path[1:]):
        steps = math.ceil(math.dist(start, end) / (radius * _DAB_SPACING) - 1e-9)
        if len(dabs) + steps > _MAX_DABS:
            raise ValueError("a stroke is too long for its radius: use a larger radius or split it")
        dabs += [
            (start[0] + (end[0] - start[0]) * n / steps, start[1] + (end[1] - start[1]) * n / steps)
            for n in range(1, steps + 1)
        ]

    def inside(value: float) -> float:
        return min(1.0, max(0.0, value))

    tokens = [f"d {inside(x / frame.width):.6f} {inside(y / frame.height):.6f}" for x, y in dabs]
    if 0 < weight < 1:
        tokens.insert(0, f"h {weight:.4f}")
    if flow < 1:
        tokens.insert(0, f"f {flow:.4f}")
    density = _number(stroke.get("density", 1), "density", 0.01, 1)
    return {
        "What": "Mask/Paint", "MaskActive": True, "MaskInverted": False, "MaskBlendMode": 0,
        "MaskValue": 0 if stroke.get("erase") else density,
        "Flow": flow, "Radius": round(radius / frame.long_edge, 6),
        "CenterWeight": round(weight, 6), "Dabs": tokens,
    }  # fmt: skip


def strokes_of(strokes: Any, frame: Frame) -> list[dict[str, Any]]:
    if not isinstance(strokes, list) or not 1 <= len(strokes) <= _MAX_STROKES:
        raise ValueError(f"a brush needs 1 to {_MAX_STROKES} strokes")
    return [_stroke(stroke, frame) for stroke in strokes]


def _brush(part: dict[str, Any], frame: Frame) -> dict[str, Any]:
    return {
        "What": "Mask/Aggregate",
        "MaskName": "Brush",
        "Masks": strokes_of(part.get("strokes"), frame),
    }


def _band(part: dict[str, Any]) -> str:
    low = _number(part.get("min", 0), "min", 0, 100) / 100
    high = _number(part.get("max", 100), "max", 0, 100) / 100
    fade = _number(part.get("falloff", 10), "falloff", 0, 100) / 100
    if high - low < 0.01:
        # Lightroom replaces a narrower range with its default.
        raise ValueError("max must be at least 1 above min")
    return f"{max(0, low - fade):.6f} {low:.6f} {high:.6f} {min(1, high + fade):.6f}"


def _range(part: dict[str, Any], name: str, kind: int, **values: Any) -> dict[str, Any]:
    return {
        "What": "Mask/RangeMask",
        "MaskName": name,
        "CorrectionRangeMask": {"Type": kind, "Version": 3, "SampleType": 0, **values},
    }


def _image(subtype: int, category: int | None, name: str) -> dict[str, Any]:
    component = {
        "What": "Mask/Image", "MaskName": name, "MaskVersion": 1, "MaskSubType": subtype,
        "ReferencePoint": "0.500000 0.500000", "ErrorReason": 0,
    }  # fmt: skip
    if category is not None:
        component["MaskSubCategoryID"] = category
    return component


def _pick(part: dict[str, Any], table: dict[str, tuple[int, str]]) -> tuple[int, str]:
    name = part.get("part")
    if name not in table:
        raise ValueError(f"{part['type']} needs a part: {', '.join(table)}")
    return table[name]


_FIELDS = {
    "linear": {"start", "end"},
    "radial": {"center", "width", "height", "rotation", "feather"},
    "brush": {"strokes"},
    "luminance": {"min", "max", "falloff"},
    "depth": {"min", "max", "falloff"},
    "color": {"at", "amount", "sample"},
    "people": {"part"},
    "landscape": {"part"},
}


def component(
    part: Any, frame: Frame, *, first: bool, preview: bytes | None = None
) -> dict[str, Any]:
    """Turn one part, as the caller describes it, into the component Lightroom stores."""
    if not isinstance(part, dict) or part.get("type") not in PART_TYPES:
        raise ValueError(f"each part needs a type: {', '.join(PART_TYPES)}")
    kind = part["type"]
    if unknown := set(part) - {"type", "mode", "invert"} - _FIELDS.get(kind, set()):
        raise ValueError(f"{kind} does not take {', '.join(sorted(unknown))}")
    mode = part.get("mode", "add")
    if mode not in MODES:
        raise ValueError("mode must be add, subtract or intersect")
    if first and mode != "add":
        raise ValueError("the first part of a mask must have mode add")

    if kind == "linear":
        made = _linear(part, frame)
    elif kind == "radial":
        made = _radial(part, frame)
    elif kind == "brush":
        made = _brush(part, frame)
    elif kind == "luminance":
        made = _range(part, "Luminance Range", 2, LumRange=_band(part))
    elif kind == "depth":
        made = _range(part, "Depth Range", -1, DepthRange=_band(part))
    elif kind == "color":
        x, y = _point(part.get("at"), "at")
        sample = part.get("sample")
        if sample is None:
            if preview is None:
                raise ValueError("no preview to read the color from")
            sample = color_rank(preview, x, y)
        sx, sy = frame.stored(x, y)
        # One sample only: Lightroom crashes on two, then again at each start.
        model = " ".join(f"{value:.6f}" for value in (*sample, sx, sy)) + " 0"
        amount = _number(part.get("amount", 50), "amount", 1, 100) / 100
        made = _range(part, "Color Range", 1, ColorAmount=amount, PointModels=[model])
    elif kind == "people":
        category, name = _pick(part, PEOPLE)
        made = _image(_PEOPLE_SUBTYPE, category, f"People - {name}")
    elif kind == "landscape":
        category, name = _pick(part, LANDSCAPE)
        made = _image(0, category, name)
    else:
        made = _image(*_AI[kind])

    invert = bool(part.get("invert", False))
    return {
        **made,
        "MaskActive": True,
        # Intersecting with a part is the same as removing everything outside it.
        "MaskInverted": invert != (mode == "intersect"),
        "MaskBlendMode": 0 if mode == "add" else 1,
        "MaskValue": 1 if mode == "add" else 0,
    }


def needs_preview(parts: Sequence[Any]) -> bool:
    return any(
        isinstance(part, dict) and part.get("type") == "color" and part.get("sample") is None
        for part in parts
    )


def color_rank(preview: bytes, x: float, y: float) -> tuple[float, float, float]:
    """Return how the color at a point ranks in the photo: lightness, green-red, blue-yellow.

    Lightroom stores a sampled color that way, from 0 to 1, and not as RGB.
    """
    with Image.open(io.BytesIO(preview)) as image:
        picture = image.convert("RGB")
    picture.thumbnail((512, 512))
    profile = ImageCms.createProfile("sRGB")
    lab = ImageCms.profileToProfile(
        picture, profile, ImageCms.createProfile("LAB"), outputMode="LAB"
    )
    assert lab is not None
    column = min(lab.width - 1, int(x * lab.width))
    row = min(lab.height - 1, int(y * lab.height))
    ranks = []
    for band in lab.split():
        values = sorted(band.tobytes())
        box = band.crop((max(0, column - 1), max(0, row - 1), column + 2, row + 2)).tobytes()
        middle = sorted(box)[len(box) // 2]
        low, high = bisect.bisect_left(values, middle), bisect.bisect_right(values, middle)
        ranks.append(round((low + high) / 2 / len(values), 6))
    return ranks[0], ranks[1], ranks[2]


def look(settings: dict[str, Any], curves: dict[str, Any] | None = None) -> dict[str, Any]:
    """Turn slider names and values, with or without local_, into the stored fields."""
    fields: dict[str, Any] = {}
    for name, value in settings.items():
        plain = name.removeprefix("local_")
        if plain not in SLIDERS:
            raise ValueError(f"unknown mask slider {name}. Available: {', '.join(SLIDERS)}")
        field, divisor, low, high = SLIDERS[plain]
        fields[field] = round(_number(value, name, low, high) / divisor, 6)
    for channel, points in (curves or {}).items():
        if channel not in CURVES:
            raise ValueError(f"unknown curve {channel}. Available: {', '.join(CURVES)}")
        flat = validate_tone_curve(points)
        fields[CURVES[channel]] = [f"{x},{y}" for x, y in zip(flat[::2], flat[1::2])]
    return fields


def group(
    name: str, parts: Sequence[Any], frame: Frame, fields: dict[str, Any],
    preview: bytes | None = None,
) -> dict[str, Any]:  # fmt: skip
    """Return a new mask."""
    if not parts:
        raise ValueError("a mask needs at least one part")
    made = [
        component(part, frame, first=index == 0, preview=preview)
        for index, part in enumerate(parts)
    ]
    # Lightroom writes no color grading when there is none.
    resting = {
        field: RESTING.get(slider, 0)
        for slider, (field, *_) in SLIDERS.items()
        if not slider.startswith("ColorGrade")
    }
    return {
        "What": "Correction", "CorrectionActive": True, "CorrectionAmount": 1,
        "CorrectionName": name or made[0]["MaskName"], "CorrectionMasks": made,
        **resting, **fields,
    }  # fmt: skip


_COMPUTED = ("MaskDigest", "InputDigest", "LocalInputDigest", "Origin", "FullMaskSize",
             "WholeImageArea", "ModelVersion", "InputDigestVersion", "LocalInputDigestVersion")  # fmt: skip


def copied(stored: dict[str, Any]) -> dict[str, Any]:
    """Return a mask ready for another photo: no IDs, AI parts to be computed again."""
    made = copy.deepcopy(stored)
    for key in ("CorrectionID", "CorrectionSyncID", "CorrectionReferenceX", "CorrectionReferenceY"):
        made.pop(key, None)
    for item in made["CorrectionMasks"]:
        for key in ("MaskID", "MaskSyncID"):
            item.pop(key, None)
        if item["What"] == "Mask/Image":
            for key in _COMPUTED:
                item.pop(key, None)
            item["ErrorReason"] = 0
    return made


def is_ai(stored: dict[str, Any]) -> bool:
    return any(item.get("What") == "Mask/Image" for item in stored["CorrectionMasks"])


_KINDS = {
    "Mask/Gradient": "linear", "Mask/CircularGradient": "radial",
    "Mask/Aggregate": "brush", "Mask/Paint": "brush",
}  # fmt: skip
_RANGES = {1: "color", 2: "luminance", -1: "depth"}


def describe_part(item: dict[str, Any]) -> dict[str, Any]:
    """Describe a stored component with the words used to create one."""
    what = item.get("What")
    out: dict[str, Any] = {"part_id": item.get("MaskID"), "type": _KINDS.get(str(what), str(what))}
    inverted = item.get("MaskInverted") is True
    mode = "add"
    if item.get("MaskBlendMode") == 1:
        mode, inverted = ("intersect", False) if inverted else ("subtract", False)
    out |= {"mode": mode, "invert": inverted, "name": item.get("MaskName")}
    if what == "Mask/Image":
        subtype, category = item.get("MaskSubType"), item.get("MaskSubCategoryID")
        out["type"] = {1: "subject", 2: "sky", 3: "people"}.get(subtype, "object")  # type: ignore[arg-type]
        if subtype == 0 and category == 22:
            out["type"] = "background"
        for kind, table in (("people", PEOPLE), ("landscape", LANDSCAPE)):
            for name, (number, _) in table.items():
                if number == category and (subtype == 3) == (kind == "people"):
                    out |= {"type": kind, "part": name}
        reason = item.get("ErrorReason") or 0
        out["state"] = "failed" if reason else "computed" if item.get("MaskDigest") else "pending"
    elif what == "Mask/RangeMask":
        values = item.get("CorrectionRangeMask") or {}
        out["type"] = _RANGES.get(values.get("Type"), "range")
        band = values.get("LumRange") or values.get("DepthRange")
        if band:
            low, start, end, high = (round(float(value) * 100, 1) for value in band.split())
            out |= {"min": start, "max": end, "falloff": [round(start - low, 1), round(high - end, 1)]}
    elif what == "Mask/Aggregate":
        out["strokes"] = len(item.get("Masks") or [])
    return out


def describe(stored: dict[str, Any]) -> dict[str, Any]:
    """Describe a stored mask: its parts and the sliders that are not at rest."""
    settings = {}
    for name, (field, divisor, _, _) in SLIDERS.items():
        value = stored.get(field)
        resting = RESTING.get(name, 0)
        if isinstance(value, (int, float)) and abs(value * divisor - resting) > 0.004:
            settings[name] = round(value * divisor, 2)
    return {
        "mask_id": stored.get("CorrectionID"),
        "name": stored.get("CorrectionName"),
        "hidden": stored.get("CorrectionActive") is False,
        "amount": round(float(stored.get("CorrectionAmount", 1)) * 100),
        "settings": settings,
        "curves": {
            name: [[int(float(v)) for v in point.split(",")] for point in stored[field]]
            for name, field in CURVES.items()
            if stored.get(field)
        },
        "point_colors": len(stored.get("LocalPointColors") or []),
        "parts": [describe_part(item) for item in stored.get("CorrectionMasks") or []],
    }
