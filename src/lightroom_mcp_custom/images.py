"""Measures previews and groups near-identical photos. No Lightroom needed."""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageChops, ImageFilter, ImageStat

# Every photo is measured at the same size: sharpness depends on it.
_MEASURE_EDGE = 768
_HASH_BITS = 64


@dataclass(frozen=True)
class PhotoStats:
    """Measurements of one preview."""

    brightness: float
    contrast: float
    shadows_clipped_pct: float
    highlights_clipped_pct: float
    sharpness: float
    fingerprint: int

    def as_dict(self) -> dict[str, float]:
        return {
            "brightness": self.brightness,
            "contrast": self.contrast,
            "shadows_clipped_pct": self.shadows_clipped_pct,
            "highlights_clipped_pct": self.highlights_clipped_pct,
            "sharpness": self.sharpness,
        }


def fit(jpeg: bytes, edge: int) -> bytes:
    """Scale a JPEG down so its long edge is at most edge pixels."""
    with Image.open(io.BytesIO(jpeg)) as image:
        if max(image.size) <= edge:
            return jpeg
        image.draft("RGB", (edge, edge))
        scaled = image.convert("RGB")
        scaled.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        scaled.save(out, "JPEG", quality=88, icc_profile=image.info.get("icc_profile"))
    return out.getvalue()


def _fingerprint(gray: Image.Image) -> int:
    """Hash which neighbours are brighter, so similar photos get close values."""
    small = gray.resize((9, 8), Image.Resampling.LANCZOS).tobytes()
    bits = 0
    for row in range(8):
        for column in range(8):
            left = small[row * 9 + column]
            bits = bits << 1 | (left > small[row * 9 + column + 1])
    return bits


def _sharpness(gray: Image.Image) -> float:
    """Return the fine detail of the sharpest part of the image.

    The sharpest ninth counts, not the average: a portrait in focus on a
    blurred background is a sharp photo.
    """
    detail = ImageChops.difference(gray, gray.filter(ImageFilter.GaussianBlur(1.5)))
    width, height = detail.size
    best = 0.0
    for row in range(3):
        for column in range(3):
            box = (
                column * width // 3,
                row * height // 3,
                (column + 1) * width // 3,
                (row + 1) * height // 3,
            )
            best = max(best, ImageStat.Stat(detail.crop(box)).rms[0])
    return best


def measure(jpeg: bytes) -> PhotoStats:
    """Measure one JPEG preview."""
    with Image.open(io.BytesIO(jpeg)) as image:
        image = image.convert("RGB")
        image.thumbnail((_MEASURE_EDGE, _MEASURE_EDGE))
        gray = image.convert("L")
        histogram = image.histogram()
    pixels = gray.width * gray.height
    stat = ImageStat.Stat(gray)
    # Worst channel: a red dress can lose all detail while the photo is not bright.
    dark = max(sum(histogram[c * 256 : c * 256 + 3]) for c in range(3))
    bright = max(sum(histogram[c * 256 + 253 : c * 256 + 256]) for c in range(3))
    return PhotoStats(
        brightness=round(stat.mean[0], 1),
        contrast=round(stat.stddev[0], 1),
        shadows_clipped_pct=round(100 * dark / pixels, 2),
        highlights_clipped_pct=round(100 * bright / pixels, 2),
        sharpness=round(_sharpness(gray), 2),
        fingerprint=_fingerprint(gray),
    )


def similarity(a: PhotoStats, b: PhotoStats) -> float:
    """Return 1.0 for the same picture, about 0.5 for unrelated ones."""
    return 1 - (a.fingerprint ^ b.fingerprint).bit_count() / _HASH_BITS


def group_bursts(
    photos: list[dict[str, Any]], *, max_gap_s: float = 3.0, min_similarity: float = 0.8
) -> list[list[dict[str, Any]]]:
    """Group photos taken in quick succession that look alike.

    Each photo needs "stats" (PhotoStats) and "capture_time" (seconds or None).
    A photo without a capture time stays alone.
    """
    timed = sorted(
        (photo for photo in photos if photo["capture_time"] is not None),
        key=lambda photo: photo["capture_time"],
    )
    groups: list[list[dict[str, Any]]] = []
    for photo in timed:
        previous = groups[-1][-1] if groups else None
        if (
            previous is not None
            and photo["capture_time"] - previous["capture_time"] <= max_gap_s
            and similarity(photo["stats"], previous["stats"]) >= min_similarity
        ):
            groups[-1].append(photo)
        else:
            groups.append([photo])
    groups.extend([photo] for photo in photos if photo["capture_time"] is None)
    return groups


def group_look_alikes(
    photos: list[dict[str, Any]], min_similarity: float = 0.9
) -> list[list[dict[str, Any]]]:
    """Group photos that look alike, whenever they were taken. Each needs "stats"."""
    parent = list(range(len(photos)))

    def root(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for first, a in enumerate(photos):
        for second in range(first + 1, len(photos)):
            if similarity(a["stats"], photos[second]["stats"]) >= min_similarity:
                parent[root(second)] = root(first)
    groups: dict[int, list[dict[str, Any]]] = {}
    for index, photo in enumerate(photos):
        groups.setdefault(root(index), []).append(photo)
    return [group for group in groups.values() if len(group) > 1]


def keeper_score(stats: PhotoStats) -> float:
    """Rank photos of one burst: sharp first, clipped areas cost points."""
    clipped = stats.shadows_clipped_pct + stats.highlights_clipped_pct
    return stats.sharpness * (1 - min(clipped, 50) / 100)


def suggest_culling(
    photos: list[dict[str, Any]], *, keep_per_burst: int = 1, max_gap_s: float = 3.0
) -> list[dict[str, Any]]:
    """Propose which photos of each burst to keep. Single photos are left alone."""
    suggestions = []
    for group in group_bursts(photos, max_gap_s=max_gap_s):
        if len(group) < 2:
            continue
        ranked = sorted(group, key=lambda photo: keeper_score(photo["stats"]), reverse=True)
        suggestions.append(
            {
                "keep": [photo["local_id"] for photo in ranked[:keep_per_burst]],
                "reject_candidates": [photo["local_id"] for photo in ranked[keep_per_burst:]],
                "photos": [
                    {
                        "local_id": photo["local_id"],
                        "file_name": photo.get("file_name"),
                        "score": round(keeper_score(photo["stats"]), 2),
                        **photo["stats"].as_dict(),
                    }
                    for photo in ranked
                ],
            }
        )
    return suggestions


def starting_points(stats: PhotoStats, settings: dict[str, Any]) -> list[dict[str, Any]]:
    """Turn measurements into slider changes worth trying. Values replace the current ones.

    They know nothing of the subject: a silhouette is dark on purpose.
    """

    def moved(name: str, by: float, low: float = -100, high: float = 100) -> float:
        now = settings.get(f"{name}2012", settings.get(name)) or 0
        return round(max(low, min(high, float(now) + by)), 2)

    out: list[dict[str, Any]] = []

    def add(why: str, **values: float) -> None:
        out.append({"why": why, "settings": values})

    if stats.highlights_clipped_pct > 1:
        add("bright areas have lost detail", Highlights=moved("Highlights", -40))
    if stats.shadows_clipped_pct > 2:
        add("dark areas have lost detail", Shadows=moved("Shadows", 25), Blacks=moved("Blacks", 10))
    if stats.brightness < 80 or stats.brightness > 175:
        target = 105 if stats.brightness < 80 else 150
        # Half of the way there, as previews are not linear in exposure.
        stops = 1.1 * math.log2(target / max(stats.brightness, 4))
        side = "dark" if stops > 0 else "bright"
        add(
            f"the photo is {side} overall",
            Exposure=moved("Exposure", max(-1.0, min(1.0, stops)), -5, 5),
        )
    if stats.contrast < 35:
        add("the photo is flat", Contrast=moved("Contrast", 15), Dehaze=moved("Dehaze", 8))
    return out
