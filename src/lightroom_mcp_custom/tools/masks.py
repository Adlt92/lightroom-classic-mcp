"""Masks and their local adjustments."""

from __future__ import annotations

import asyncio
import re
from typing import Any, Literal

from .. import masks
from ..previews import preview
from ..runtime import call, call_on, each_photo, targets, text, tool
from ..validators import validate_local_settings

MASK_TIMEOUT_S = 90.0
_ID_ATTEMPTS = 10
_ID_PAUSE_S = 1.0


async def _call(
    command: str, local_ids: list[int] | None, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    return await call_on(command, local_ids, params, MASK_TIMEOUT_S)


# Lightroom computes the AI parts, for up to two minutes a photo.
WRITE_TIMEOUT_S = 200.0


async def _photo(local_ids: list[int] | None) -> int:
    ids = await targets(local_ids)
    if len(ids) != 1:
        raise ValueError("this works on one photo: pass its ID alone in local_ids")
    return ids[0]


def _identified(stored: list[dict[str, Any]]) -> bool:
    return all(
        group.get("CorrectionID") and all(part.get("MaskID") for part in group["CorrectionMasks"])
        for group in stored
    )


async def _stored(local_id: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return the masks of a photo, each with its ID, and its settings.

    Lightroom gives new masks their IDs when it renders the photo, which it does not do by
    itself for a photo out of sight. A preview makes it.
    """
    for attempt in range(_ID_ATTEMPTS + 1):
        found = await call("develop.get_settings", {"local_ids": [local_id]})
        settings = found["settings"]
        stored = settings.get("MaskGroupBasedCorrections") or []
        if _identified(stored):
            return stored, settings
        if attempt == 0:
            await call("catalog.get_previews", {"local_ids": [local_id], "size": 1024}, MASK_TIMEOUT_S)
        await asyncio.sleep(_ID_PAUSE_S)
    raise RuntimeError(
        f"Lightroom has not finished with the masks of photo {local_id}. "
        "Show it in Lightroom, then try again. Nothing was changed."
    )


async def _frame(local_id: int, settings: dict[str, Any]) -> masks.Frame:
    """Return how the shown picture lies in the file."""
    found = await call("metadata.get_fields", {"local_ids": [local_id]})
    size = re.findall(r"\d+", str(found["photo"].get("dimensions") or ""))
    if len(size) != 2:
        raise RuntimeError(f"Lightroom gives no size for photo {local_id}")
    return masks.Frame.of(settings, (float(size[0]), float(size[1])))


async def _write(
    local_id: int, before: list[dict[str, Any]], after: list[dict[str, Any]], history: str
) -> list[dict[str, Any]]:
    """Give a photo these masks. Those of before that stay are named by ID, not sent back."""
    kept = {id(group) for group in before}
    done = await call(
        "masks.write",
        {
            "local_id": local_id,
            "expected_ids": [group["CorrectionID"] for group in before],
            "masks": [
                {"keep": group["CorrectionID"]} if id(group) in kept else group for group in after
            ],
            "history_name": history,
        },
        WRITE_TIMEOUT_S,
    )
    return done["masks"] or []


def _find(stored: list[dict[str, Any]], mask_id: str) -> int:
    for index, group in enumerate(stored):
        if group.get("CorrectionID") == mask_id:
            return index
    raise ValueError(f"no mask has the ID {mask_id}. Use list_masks.")


@tool("masks")
async def list_masks(local_ids: list[int] | None = None) -> dict[str, Any]:
    """Describe the masks of one photo: parts, sliders, curves, amount."""
    local_id = await _photo(local_ids)
    stored, _ = await _stored(local_id)
    return {
        "local_id": local_id,
        "count": len(stored),
        "masks": [masks.describe(group) for group in stored],
    }


_PARTS = """
    parts are placed on the photo as shown, crop included: x from 0 (left) to 1, y from 0
    (top) to 1. Look at a preview first. Types:
    - {"type": "linear", "start": [0.5, 0], "end": [0.5, 0.4]}: full effect at start
    - {"type": "radial", "center": [0.5, 0.4], "width": 0.5, "height": 0.6, "rotation": 0, "feather": 50}
    - {"type": "brush", "strokes": [{"points": [[0.2, 0.3], [0.4, 0.3]], "radius": 0.05,
      "feather": 100, "flow": 1, "density": 1, "erase": false}]}
    - {"type": "luminance", "min": 70, "max": 100, "falloff": 10}; "depth" is the same, and
      only works on photos with a depth map
    - {"type": "color", "at": [0.3, 0.6], "amount": 50}: the color found at this point
    - {"type": "subject"}, {"type": "sky"}, {"type": "background"}
    - {"type": "people", "part": "person"}: everyone in the photo. Or face_skin, body_skin,
      eyebrows, eye_whites, iris_and_pupil, lips, teeth, hair, facial_hair, clothes
    - {"type": "landscape", "part": "water"}: sky, water, vegetation, mountains,
      architecture, natural_ground, artificial_ground, snow
    Each part but the first may have "mode": "add", "subtract" or "intersect", and any part
    "invert": true. A sky with a gradient over it is sky, then linear with intersect."""


def _with_parts(function: Any) -> Any:
    """Add the description of parts to a tool's docstring."""
    function.__doc__ = (function.__doc__ or "").rstrip() + "\n" + _PARTS + "\n    "
    return function


@tool("masks", write=True)
@_with_parts
async def create_mask(
    parts: list[dict[str, Any]],
    settings: dict[str, float] | None = None,
    curves: dict[str, list[list[float]]] | None = None,
    name: str = "",
    amount: float = 100,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Create one mask on each photo, with its adjustments. Does not open Develop.

    settings are sliders from list_local_params, such as {"Exposure": 0.5, "Dehaze": 15}.
    curves hold all, red, green or blue, as in set_tone_curve. AI parts are found again in
    each photo, 5 to 15 seconds each. Photos not reached in four minutes are in
    remaining_ids.
    """
    fields = masks.look(settings or {}, curves)
    if not 0 <= amount <= 200:
        raise ValueError("amount goes from 0 to 200")

    async def work(local_id: int) -> dict[str, Any]:
        stored, current = await _stored(local_id)
        frame = await _frame(local_id, current)
        image = await preview(local_id) if masks.needs_preview(parts) else None
        made = masks.group(name, parts, frame, fields, image)
        made["CorrectionAmount"] = amount / 100
        return {"mask": masks.describe((await _write(local_id, stored, [*stored, made], "MCP Mask"))[-1])}

    return await each_photo(await targets(local_ids), work)


@tool("masks", write=True)
@_with_parts
async def add_mask_parts(
    mask_id: str, parts: list[dict[str, Any]], local_ids: list[int] | None = None
) -> dict[str, Any]:
    """Add parts to a mask of one photo: more area, less, or an intersection."""
    if not parts:
        raise ValueError("parts cannot be empty")
    local_id = await _photo(local_ids)
    stored, current = await _stored(local_id)
    index = _find(stored, text(mask_id, "mask_id"))
    frame = await _frame(local_id, current)
    image = await preview(local_id) if masks.needs_preview(parts) else None
    made = [masks.component(part, frame, first=False, preview=image) for part in parts]
    changed = {**stored[index], "CorrectionMasks": [*stored[index]["CorrectionMasks"], *made]}
    after = await _write(
        local_id, stored, [*stored[:index], changed, *stored[index + 1 :]], "MCP Mask Parts"
    )
    return {"local_id": local_id, "mask": masks.describe(after[index])}


@tool("masks", write=True)
async def update_mask(
    mask_id: str,
    settings: dict[str, float] | None = None,
    curves: dict[str, list[list[float]]] | None = None,
    name: str | None = None,
    amount: float | None = None,
    visible: bool | None = None,
    duplicate: bool = False,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Change a mask of one photo: sliders, curves, name, amount (0 to 200), visibility.

    Only the sliders given change. duplicate=True leaves the mask as it is and makes the
    changes on a copy.
    """
    local_id = await _photo(local_ids)
    stored, _ = await _stored(local_id)
    index = _find(stored, text(mask_id, "mask_id"))
    changed = {**stored[index], **masks.look(settings or {}, curves)}
    if name is not None:
        changed["CorrectionName"] = text(name, "name")
    if amount is not None:
        if not 0 <= amount <= 200:
            raise ValueError("amount goes from 0 to 200")
        changed["CorrectionAmount"] = amount / 100
    if visible is not None:
        changed["CorrectionActive"] = visible
    if duplicate:
        after = [*stored, masks.copied(changed)]
        index = len(stored)
    elif changed == stored[index]:
        raise ValueError("give at least one change")
    else:
        after = [*stored[:index], changed, *stored[index + 1 :]]
    written = await _write(local_id, stored, after, "MCP Change Mask")
    return {"local_id": local_id, "mask": masks.describe(written[index])}


@tool("masks", write=True)
async def copy_masks(
    source_id: int,
    local_ids: list[int],
    mask_ids: list[str] | None = None,
    replace: bool = False,
) -> dict[str, Any]:
    """Copy masks of one photo to others, all of them or only mask_ids.

    AI parts are found again in each photo. Gradients and brushes keep their place in the
    file. replace=True removes the masks the other photos had: ask the user first.
    """
    stored, _ = await _stored(source_id)
    if mask_ids is not None:
        stored = [stored[_find(stored, mask_id)] for mask_id in mask_ids]
    if not stored:
        raise ValueError(f"photo {source_id} has no mask")

    async def work(local_id: int) -> dict[str, Any]:
        before, _ = await _stored(local_id)
        after = [*([] if replace else before), *(masks.copied(group) for group in stored)]
        written = await _write(local_id, before, after, "MCP Copy Masks")
        return {"mask_ids": [group["CorrectionID"] for group in written[-len(stored) :]]}

    others = [photo for photo in await targets(local_ids) if photo != source_id]
    if not others:
        raise ValueError("there is no photo to copy to besides the source")
    return await each_photo(others, work)


@tool("masks", write=True, destructive=True)
async def delete_mask_part(
    mask_id: str, part_id: str, local_ids: list[int] | None = None, confirm: bool = False
) -> dict[str, Any]:
    """Delete one part of a mask. Needs confirm=true, after asking the user."""
    if not confirm:
        raise ValueError("Deleting a part of a mask needs confirm=true. Ask the user first.")
    local_id = await _photo(local_ids)
    stored, _ = await _stored(local_id)
    index = _find(stored, mask_id)
    parts = [part for part in stored[index]["CorrectionMasks"] if part.get("MaskID") != part_id]
    if len(parts) == len(stored[index]["CorrectionMasks"]):
        raise ValueError(f"no part has the ID {part_id}. Use list_masks.")
    if not parts:
        raise ValueError("this is the only part: use delete_mask")
    if parts[0].get("MaskBlendMode") == 1:
        raise ValueError("the first part left would only subtract: delete the others first")
    changed = {**stored[index], "CorrectionMasks": parts}
    after = await _write(
        local_id, stored, [*stored[:index], changed, *stored[index + 1 :]], "MCP Delete Mask Part"
    )
    return {"local_id": local_id, "mask": masks.describe(after[index])}


@tool("masks", write=True)
async def delete_empty_masks(local_ids: list[int] | None = None) -> dict[str, Any]:
    """Delete masks that select nothing, such as a sky mask on a photo without sky."""
    return await _call("masks.delete_empty", local_ids)


@tool("masks", write=True)
async def set_mask_point_color(
    mask_id: str,
    hue: float,
    saturation: float,
    luminance: float,
    hue_shift: float = 0,
    saturation_shift: float = 0,
    luminance_shift: float = 0,
    range_amount: float = 0.5,
    replace: bool = False,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Change one precise color inside a mask. Values are those of add_point_color.

    replace=True first removes the precise colors the mask already had.
    """
    if replace:
        await _call("masks.clear_point_colors", local_ids, {"mask_id": text(mask_id, "mask_id")})
    return await _call(
        "masks.add_point_color",
        local_ids,
        {
            "mask_id": text(mask_id, "mask_id"),
            "hue": hue,
            "saturation": saturation,
            "luminance": luminance,
            "hue_shift": hue_shift,
            "saturation_shift": saturation_shift,
            "luminance_shift": luminance_shift,
            "range": range_amount,
        },
    )


@tool("masks", write=True)
async def create_ai_mask(
    mask_type: Literal["subject", "sky", "background", "depth", "luminance", "color"],
    operation: Literal["new", "add", "subtract", "intersect"] = "new",
    mask_id: str | None = None,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Open Develop and make a mask with Lightroom's own tool. Prefer create_mask.

    Use it when create_mask refuses the photo or the version. depth, luminance and color
    only open the tool: the result says waiting_for_user, and the user clicks in the photo.
    """
    return await _call(
        "masks.create_ai_mask",
        local_ids,
        {"mask_type": mask_type, "operation": operation, "mask_id": mask_id},
    )


@tool("masks", write=True)
async def select_mask(mask_id: str, local_ids: list[int] | None = None) -> dict[str, Any]:
    """Select a mask, using an ID from list_masks."""
    return await _call("masks.select_mask", local_ids, {"mask_id": text(mask_id, "mask_id")})


@tool("masks", write=True, destructive=True)
async def delete_mask(
    mask_id: str, local_ids: list[int] | None = None, confirm: bool = False
) -> dict[str, Any]:
    """Delete a mask and its adjustments. Needs confirm=true, after asking the user."""
    return await _call(
        "masks.delete", local_ids, {"mask_id": text(mask_id, "mask_id"), "confirm": confirm}
    )


@tool("masks", write=True)
async def invert_mask(
    mask_id: str | None = None, local_ids: list[int] | None = None
) -> dict[str, Any]:
    """Invert a mask, the selected one by default."""
    return await _call("masks.toggle_invert", local_ids, {"mask_id": mask_id})


@tool("masks")
async def get_local_adjustment_settings(
    mask_id: str | None = None, local_ids: list[int] | None = None
) -> dict[str, Any]:
    """Read the local_* sliders of a mask, the selected one by default."""
    return await _call("masks.get_local_settings", local_ids, {"mask_id": mask_id})


@tool("masks", write=True)
async def apply_local_adjustment_settings(
    settings: dict[str, Any], mask_id: str | None = None, local_ids: list[int] | None = None
) -> dict[str, Any]:
    """Set local_* sliders of a mask open in Develop. Prefer update_mask, which stays out of it."""
    checked = validate_local_settings(settings)
    response = await _call(
        "masks.set_local_settings", local_ids, {"settings": checked.sanitized, "mask_id": mask_id}
    )
    return {**response, "validation_warnings": checked.warnings}


@tool("masks")
async def list_local_params() -> dict[str, Any]:
    """List the sliders of create_mask and update_mask, with their ranges."""
    ranges = {name: {"min": low, "max": high} for name, (_, _, low, high) in masks.SLIDERS.items()}
    return {"count": len(ranges), "parameters": ranges, "curves": list(masks.CURVES)}


@tool("masks", write=True)
async def toggle_mask_overlay() -> dict[str, Any]:
    """Show or hide the colored mask overlay in Lightroom."""
    return await call("masks.toggle_overlay")


@tool("masks", write=True)
async def select_mask_tool(
    tool: Literal[
        "loupe", "crop", "dust", "redeye", "masking", "upright",
        "point_color", "local_point_color", "depth_refinement",
    ],
) -> dict[str, Any]:
    """Open a tool of the Develop module for the user."""
    return await call("masks.select_tool", {"tool": tool}, MASK_TIMEOUT_S)
