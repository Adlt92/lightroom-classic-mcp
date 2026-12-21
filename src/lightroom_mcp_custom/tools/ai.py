"""Lightroom's AI features, lens blur and point color. They open photos in Develop."""

from __future__ import annotations

from typing import Any, Literal

from ..runtime import LONG_TIMEOUT_S, call, call_on, tool


async def _call(
    command: str, local_ids: list[int] | None, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    return await call_on(command, local_ids, params, LONG_TIMEOUT_S)


@tool("ai", write=True)
async def enhance_photos(
    kind: Literal["denoise", "raw_details", "super_resolution"],
    enabled: bool = True,
    amount: int = 50,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Turn Denoise, Raw Details or Super Resolution on or off.

    Raw Details needs a raw file. Denoise also works on JPEG from Lightroom 16.1. A photo
    that cannot have it is skipped, with the reason.

    amount, 1 to 100, is for denoise only. Lightroom computes the result in the
    background. Photos not reached in four minutes are listed as remaining_ids.
    """
    return await _call(
        "ai.set_enhance", local_ids, {"kind": kind, "enabled": enabled, "amount": amount}
    )


@tool("ai", write=True)
async def set_reflection_removal(
    enabled: bool = True,
    amount: int | None = None,
    quality: Literal["preview", "standard", "best"] | None = None,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Remove window reflections from one photo, or bring them back. amount: -100 to 100."""
    return await _call(
        "ai.set_reflection_removal",
        local_ids,
        {"enabled": enabled, "amount": amount, "quality": quality},
    )


@tool("ai", write=True, destructive=True)
async def remove_distracting_people(
    apply: bool = False,
    allow_generative_credits: bool = False,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Find passers-by in the background of one photo, and remove them with apply=True.

    Removal can use the user's Adobe generative credits. Ask them first, then pass
    allow_generative_credits=True.
    """
    return await _call(
        "ai.remove_people",
        local_ids,
        {"apply": apply, "allow_generative_credits": allow_generative_credits},
    )


@tool("ai", write=True)
async def update_ai_settings(local_ids: list[int] | None = None) -> dict[str, Any]:
    """Recompute AI masks and filters, after a preset or copied settings."""
    return await _call("ai.update_settings", local_ids)


@tool("ai", write=True)
async def set_lens_blur(
    enabled: bool = True,
    amount: int | None = None,
    bokeh: Literal["Circle", "SoapBubble", "Blade", "Ring", "Anamorphic"] | None = None,
    cat_eye: int | None = None,
    highlights_boost: int | None = None,
    focus_near: int | None = None,
    focus_far: int | None = None,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Blur the background of one photo. Values go from 0 to 100.

    focus_near and focus_far, given together, bound the depths that stay sharp
    (0 is closest to the camera).
    """
    return await _call(
        "ai.set_lens_blur",
        local_ids,
        {
            "enabled": enabled,
            "amount": amount,
            "bokeh": bokeh,
            "cat_eye": cat_eye,
            "highlights_boost": highlights_boost,
            "focus_near": focus_near,
            "focus_far": focus_far,
        },
    )


@tool("ai", write=True)
async def toggle_lens_blur_depth_viz() -> dict[str, Any]:
    """Show or hide the lens blur depth map in Lightroom."""
    return await call("ai.toggle_depth_view")


@tool("ai", write=True)
async def add_point_color(
    hue: float,
    saturation: float,
    luminance: float,
    hue_shift: float = 0,
    saturation_shift: float = 0,
    luminance_shift: float = 0,
    range_amount: float = 0.5,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Change one precise color of a photo.

    The color to change: hue 0 to 360, saturation and luminance 0 to 1. The shifts go
    from -1 to 1. range_amount, 0 to 1, sets how close a color must be to change.
    """
    return await _call(
        "ai.add_point_color",
        local_ids,
        {
            "hue": hue,
            "saturation": saturation,
            "luminance": luminance,
            "hue_shift": hue_shift,
            "saturation_shift": saturation_shift,
            "luminance_shift": luminance_shift,
            "range": range_amount,
        },
    )


@tool("ai")
async def list_retouch_spots(local_ids: list[int] | None = None) -> dict[str, Any]:
    """List the retouching spots of one photo."""
    return await _call("ai.list_spots", local_ids)


@tool("ai", write=True)
async def set_retouch_spot_opacity(
    index: int, opacity: float, local_ids: list[int] | None = None
) -> dict[str, Any]:
    """Change the opacity, 0 to 100, of one spot from list_retouch_spots."""
    return await _call("ai.update_spot", local_ids, {"index": index, "opacity": opacity})


@tool("ai", write=True, destructive=True)
async def delete_retouch_spot(
    index: int, local_ids: list[int] | None = None, confirm: bool = False
) -> dict[str, Any]:
    """Delete one spot from list_retouch_spots. Needs confirm=true, after asking the user.

    The others get new indexes: list them again before the next one.
    """
    return await _call("ai.delete_spot", local_ids, {"index": index, "confirm": confirm})
