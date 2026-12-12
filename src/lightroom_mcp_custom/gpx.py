"""Finds where a photo was taken from a GPS track."""

from __future__ import annotations

import bisect
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

MAX_FILE_BYTES = 64 * 1024 * 1024
Fix = tuple[float, float, float, float | None]  # time, latitude, longitude, altitude


def _time(value: str) -> datetime:
    # Before Python 3.11, fromisoformat reads neither Z, nor +0200, nor every fraction.
    plain = re.sub(r"[.,]\d+", "", value.strip()).replace("Z", "+00:00")
    return datetime.fromisoformat(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", plain))


def read(path: Path) -> list[Fix]:
    """Return the points of a .gpx file, in order of time."""
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("this track is too large")
    source = path.read_text(encoding="utf-8-sig")
    if "<!DOCTYPE" in source or "<!ENTITY" in source:
        raise ValueError("not a GPX file")
    try:
        root = ET.fromstring(source)
    except ET.ParseError as exc:
        raise ValueError(f"not a GPX file: {exc}") from exc
    fixes: list[Fix] = []
    for point in root.iter():
        if point.tag.rpartition("}")[2] not in {"trkpt", "wpt", "rtept"}:
            continue
        inside = {child.tag.rpartition("}")[2]: child.text for child in point}
        if not inside.get("time"):
            continue
        when = _time(str(inside["time"]))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        altitude = float(inside["ele"]) if inside.get("ele") else None  # type: ignore[arg-type]
        fixes.append((when.timestamp(), float(point.attrib["lat"]), float(point.attrib["lon"]), altitude))
    if not fixes:
        raise ValueError("this file has no point with a time")
    return sorted(fixes)


def moment(capture_time: str, camera_utc_offset_h: float, camera_ahead_s: float = 0) -> float:
    """Return when a photo was taken. Most cameras store the local time without its zone."""
    when = _time(capture_time)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone(timedelta(hours=camera_utc_offset_h)))
    return when.timestamp() - camera_ahead_s


def locate(fixes: list[Fix], when: float, max_gap_s: float) -> tuple[float, float, float | None] | None:
    """Return the position at a moment, between two points, or None when the track is too far."""
    index = bisect.bisect_left(fixes, (when,))
    after = fixes[index] if index < len(fixes) else None
    before = fixes[index - 1] if index else None
    if before and after and after[0] - before[0] <= max_gap_s and abs(after[2] - before[2]) < 180:
        share = (when - before[0]) / (after[0] - before[0]) if after[0] > before[0] else 0
        height = (
            before[3] + (after[3] - before[3]) * share
            if before[3] is not None and after[3] is not None
            else None
        )
        return (
            before[1] + (after[1] - before[1]) * share,
            before[2] + (after[2] - before[2]) * share,
            height,
        )
    near = min((fix for fix in (before, after) if fix), key=lambda fix: abs(fix[0] - when))
    return near[1:] if abs(near[0] - when) <= max_gap_s else None
