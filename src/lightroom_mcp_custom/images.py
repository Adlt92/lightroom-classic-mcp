"""Measures previews and groups near-identical photos. No Lightroom needed."""

from __future__ import annotations

import io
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
