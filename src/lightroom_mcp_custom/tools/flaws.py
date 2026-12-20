"""Dust spots and tilted lines, found on the photo as Lightroom renders it."""

from __future__ import annotations

import json
from typing import Any

from anyio import to_thread

from .. import flaws
from ..geometry import _MIRRORED
from ..previews import preview
from ..runtime import call, tool
from ..sdk import Image


@tool("develop", structured_output=False)
async def find_dust_spots(local_id: int, sensitivity: float = 1) -> list[Any]:
    """Find specks of sensor dust on smooth areas such as a sky, and show them circled.

    Changes nothing: plugins cannot add healing spots. Tell the user which numbers to heal
    in Lightroom, where Visualize Spots in the Spot Removal tool shows them too. Gives each
    spot as [x, y] from 0 to 1 on the photo as shown. sensitivity 2 finds fainter specks,
    and more that are not dust: judge with the circled picture.
    """
    if not 0.5 <= sensitivity <= 3:
        raise ValueError("sensitivity goes from 0.5 to 3")
    jpeg = await preview(local_id, 2048)
    spots = await to_thread.run_sync(lambda: flaws.find_dust(jpeg, sensitivity=sensitivity))
    report = {
        "local_id": local_id,
        "spot_count": len(spots),
        "spots": [
            {"number": n, "at": [s.x, s.y], "radius": s.radius, "darker_by": s.depth}
            for n, s in enumerate(spots, start=1)
        ],
    }
    if not spots:
        return [json.dumps(report)]
    marked = await to_thread.run_sync(flaws.mark_spots, jpeg, spots)
    return [json.dumps(report), Image(data=marked, format="jpeg")]


@tool("develop")
async def measure_tilt(local_id: int) -> dict[str, Any]:
    """Measure how much a horizon, or the walls of a building, lean. Changes nothing.

    Measures the photo as shown, crop included. horizon_degrees is positive when the line
    rises to the right. straighten gives the crop_photos angle that levels it; a low
    confidence means the photo has no clear line, so look before using it. For leaning
    walls, set_upright(mode="vertical") or set_upright_guides suit better.
    """
    jpeg = await preview(local_id, 900)
    tilt = await to_thread.run_sync(flaws.measure_tilt, jpeg)
    result: dict[str, Any] = {
        "local_id": local_id,
        "horizon_degrees": tilt.horizontal,
        "horizon_confidence": tilt.horizontal_confidence,
        "verticals_degrees": tilt.vertical,
        "verticals_confidence": tilt.vertical_confidence,
    }
    if tilt.horizontal is not None and abs(tilt.horizontal) >= 0.1:
        values = (await call("develop.get_settings", {"local_ids": [local_id]}))["settings"]
        angle = float(values.get("CropAngle") or 0)
        # crop_photos turns the picture clockwise; Lightroom stores the turn of the frame.
        now = angle if values.get("orientation") in _MIRRORED else -angle
        result["straighten"] = {"tool": "crop_photos", "angle": round(now + tilt.horizontal, 2)}
    return result
