"""Masks and their local adjustments. These tools leave the photo open in Develop."""

from __future__ import annotations

from typing import Any, Literal

from ..develop_params import LOCAL_PARAMS
from ..runtime import call, call_on, text, tool
from ..validators import validate_local_settings

MASK_TIMEOUT_S = 90.0


async def _call(
    command: str, local_ids: list[int] | None, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    return await call_on(command, local_ids, params, MASK_TIMEOUT_S)


@tool("masks")
async def list_masks(local_ids: list[int] | None = None) -> dict[str, Any]:
    """List the masks of one photo, with their IDs and components."""
    return await _call("masks.list", local_ids)


@tool("masks", write=True)
async def create_ai_mask(
    mask_type: Literal["subject", "sky", "background", "depth", "luminance", "color"],
    operation: Literal["new", "add", "subtract", "intersect"] = "new",
    mask_id: str | None = None,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Create a mask on one photo, or change the mask mask_id.

    subject, sky and background are found by Lightroom. depth, luminance and color only
    open the tool: the result says waiting_for_user, and the user clicks in the photo.
    People, object, brush and gradient masks must be made by hand in Lightroom.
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
    """Set local_* sliders of a mask, for example {"local_Exposure": 0.7, "local_Clarity": 10}."""
    checked = validate_local_settings(settings)
    response = await _call(
        "masks.set_local_settings", local_ids, {"settings": checked.sanitized, "mask_id": mask_id}
    )
    return {**response, "validation_warnings": checked.warnings}


@tool("masks")
async def list_local_params() -> dict[str, Any]:
    """List the local_* sliders and their ranges."""
    ranges = {name: {"min": low, "max": high} for name, (low, high) in LOCAL_PARAMS.items()}
    return {"count": len(ranges), "parameters": ranges}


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
