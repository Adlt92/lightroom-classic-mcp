"""Develop settings, presets, snapshots."""

from __future__ import annotations

from typing import Any, Literal

from ..matching import CURVES
from ..runtime import LONG_TIMEOUT_S, call, call_on, text, tool
from ..validators import validate_develop_settings, validate_tone_curve
from ..workflows import (
    get_group_parameters,
    list_group_descriptions,
    list_preset_descriptions,
    merge_preset_overrides,
    read_setting,
    validate_group_values,
)

# Each photo is read back after the write, for up to 3 seconds.
APPLY_TIMEOUT_S = 180.0


async def _apply(
    settings: dict[str, Any],
    *,
    local_ids: list[int] | None = None,
    strict: bool = False,
    clamp: bool = True,
    history_name: str | None = None,
) -> dict[str, Any]:
    checked = validate_develop_settings(settings, strict=strict, clamp=clamp)
    response = await call_on(
        "develop.apply_settings",
        local_ids,
        {"settings": checked.sanitized, "history_name": history_name},
        APPLY_TIMEOUT_S,
    )
    return {
        **response,
        "validation_warnings": checked.warnings,
        "requested_settings": checked.sanitized,
    }


@tool("develop")
async def get_develop_settings(local_ids: list[int] | None = None) -> dict[str, Any]:
    """Get every develop setting of the active photo, or of the first of local_ids.

    Recent photos hold the tone sliders under names ending in 2012. Exposure,
    Contrast and so on without 2012 are leftovers that no slider shows.
    """
    return await call_on("develop.get_settings", local_ids)


@tool("develop")
async def list_develop_parameters() -> dict[str, Any]:
    """List the develop settings stored on the active photo."""
    return await call("develop.list_params")


@tool("develop")
async def get_develop_param_range(parameter: str) -> dict[str, Any]:
    """Ask Lightroom for a slider's range. It answers -100 to 100 when it does not know."""
    return await call("develop.get_param_range", {"parameter": text(parameter, "parameter")})


@tool("develop")
async def list_develop_param_ranges(parameters: list[str] | None = None) -> dict[str, Any]:
    """Ask Lightroom for the range of several sliders. See get_develop_param_range."""
    return await call("develop.list_param_ranges", {"parameters": parameters or None})


@tool("develop", write=True)
async def apply_develop_settings(
    settings: dict[str, Any],
    local_ids: list[int] | None = None,
    strict: bool = False,
    clamp: bool = True,
    history_name: str | None = None,
) -> dict[str, Any]:
    """Change one or more develop settings, for example {"Exposure": 0.5, "Shadows": 20}.

    The result says what Lightroom really kept: not_applied lists the rest.
    strict=True refuses unknown names. clamp=False refuses values out of range
    instead of limiting them. history_name names the step in Lightroom's history.
    """
    return await _apply(
        settings, local_ids=local_ids, strict=strict, clamp=clamp, history_name=history_name
    )


@tool("develop", write=True)
async def set_develop_param(
    parameter: str,
    value: Any,
    local_ids: list[int] | None = None,
    strict: bool = False,
    clamp: bool = True,
    history_name: str | None = None,
) -> dict[str, Any]:
    """Change one develop setting. See apply_develop_settings."""
    return await _apply(
        {text(parameter, "parameter"): value},
        local_ids=local_ids,
        strict=strict,
        clamp=clamp,
        history_name=history_name,
    )


@tool("develop", write=True)
async def copy_develop_settings(
    source_id: int,
    local_ids: list[int] | None = None,
    parameters: list[str] | None = None,
) -> dict[str, Any]:
    """Copy the look of one photo to local_ids, or to the selected photos.

    Copies every setting except crop, masks, retouching, lens profile and lens blur.
    Pass parameters to copy only those. An "As Shot" white balance is not copied.
    """
    return await call_on(
        "develop.copy_settings",
        local_ids,
        {"source_id": source_id, "parameters": parameters or None},
        APPLY_TIMEOUT_S,
    )


@tool("develop", write=True)
async def set_tone_curve(
    points: list[list[float]] | None = None,
    shape: str | None = None,
    channel: Literal["all", "red", "green", "blue"] = "all",
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Set the point curve, as [input, output] pairs from 0 to 255.

    A straight line is [[0, 0], [255, 255]]. Or pass a ready shape: linear, soft_contrast,
    medium_contrast, strong_contrast, matte, faded_film, bright, dark or negative. The
    parametric curve is made of ordinary settings, such as ParametricShadows.
    """
    if (points is None) == (shape is None):
        raise ValueError("pass points or a shape")
    if shape is not None:
        if shape not in CURVES:
            raise ValueError(f"unknown shape. Available: {', '.join(CURVES)}")
        points = CURVES[shape]
    assert points is not None
    suffix = "" if channel == "all" else channel.capitalize()
    return await _apply(
        {f"ToneCurvePV2012{suffix}": validate_tone_curve(points)},
        local_ids=local_ids,
        history_name="MCP Tone Curve",
    )


@tool("develop")
async def list_develop_groups() -> dict[str, Any]:
    """List develop settings by panel, with their ranges."""
    groups = list_group_descriptions()
    return {"count": len(groups), "groups": groups}


@tool("develop")
async def get_develop_group_settings(
    group: str, local_ids: list[int] | None = None
) -> dict[str, Any]:
    """Get only the settings of one group from list_develop_groups."""
    canonical, parameters = get_group_parameters(group)
    response = await get_develop_settings(local_ids=local_ids)
    stored = response["settings"]
    values = {name: read_setting(stored, name) for name in parameters}
    return {
        "group": canonical,
        "local_id": response.get("local_id"),
        "settings": {name: value for name, value in values.items() if value is not None},
        "missing_parameters": [name for name, value in values.items() if value is None],
    }


@tool("develop", write=True)
async def set_develop_group(
    group: str,
    values: dict[str, Any],
    local_ids: list[int] | None = None,
    clamp: bool = True,
    history_name: str | None = None,
) -> dict[str, Any]:
    """Change settings of one group, refusing any name outside it."""
    canonical, scoped = validate_group_values(group, values)
    response = await _apply(
        scoped,
        local_ids=local_ids,
        clamp=clamp,
        history_name=history_name or f"MCP Group: {canonical}",
    )
    return {**response, "group": canonical}


@tool("develop")
async def list_develop_presets() -> dict[str, Any]:
    """List this server's own starting points. See also list_lightroom_presets."""
    presets = list_preset_descriptions()
    return {"count": len(presets), "presets": presets}


@tool("develop", write=True)
async def apply_develop_preset(
    preset: str,
    local_ids: list[int] | None = None,
    overrides: dict[str, Any] | None = None,
    history_name: str | None = None,
) -> dict[str, Any]:
    """Apply one of list_develop_presets, with optional changes to its values."""
    name, settings = merge_preset_overrides(preset, overrides)
    response = await _apply(
        settings, local_ids=local_ids, history_name=history_name or f"MCP Preset: {name}"
    )
    return {**response, "preset": name}


_OPERATION_KEYS = frozenset(
    "preset overrides parameter value settings group values local_ids history_name".split()
)


def resolve_batch_operation(operation: Any) -> dict[str, Any]:
    """Return the settings of one batch operation."""
    if not isinstance(operation, dict):
        raise ValueError("operation must be an object")
    unknown = set(operation) - _OPERATION_KEYS
    if unknown:
        raise ValueError(f"unknown key in operation: {', '.join(sorted(map(str, unknown)))}")
    if "preset" in operation:
        return merge_preset_overrides(str(operation["preset"]), operation.get("overrides"))[1]
    if "parameter" in operation:
        if "value" not in operation:
            raise ValueError("a parameter operation needs a value")
        return {text(operation["parameter"], "parameter"): operation["value"]}
    if "settings" in operation:
        return operation["settings"]
    if "group" in operation:
        return validate_group_values(str(operation["group"]), operation.get("values") or {})[1]
    raise ValueError("operation needs one of: preset, settings, parameter, group")


@tool("develop", write=True)
async def batch_apply_develop_operations(
    operations: list[dict[str, Any]],
    default_local_ids: list[int] | None = None,
    strict: bool = False,
    clamp: bool = True,
    stop_on_error: bool = False,
) -> dict[str, Any]:
    """Run several develop changes in order, each on its own photos.

    Each operation holds one of preset, settings, parameter (with value) or group
    (with values), and may have its own local_ids and history_name:
    [{"preset": "portrait_clean", "local_ids": [1]}, {"settings": {"Exposure": 0.3}}]
    """
    if not operations:
        raise ValueError("operations must be a non-empty list")
    results: list[dict[str, Any]] = []
    for index, operation in enumerate(operations):
        try:
            settings = resolve_batch_operation(operation)
            response = await _apply(
                settings,
                local_ids=operation.get("local_ids", default_local_ids),
                strict=strict,
                clamp=clamp,
                history_name=operation.get("history_name"),
            )
            results.append({"index": index, "success": True, "result": response})
        except (RuntimeError, TypeError, ValueError) as exc:
            results.append({"index": index, "success": False, "error": str(exc)})
            if stop_on_error:
                break
    succeeded = sum(result["success"] for result in results)
    return {
        "requested": len(operations),
        "succeeded": succeeded,
        "failed": len(results) - succeeded,
        "not_run": len(operations) - len(results),
        "results": results,
    }


@tool("develop", write=True)
async def auto_tone(local_ids: list[int] | None = None) -> dict[str, Any]:
    """Let Lightroom set the tone sliders, as the Auto button does.

    Opens each photo in Develop, then restores the view. Photos not reached in four
    minutes are listed as remaining_ids.
    """
    return await call_on("develop.auto_tone", local_ids, timeout_s=LONG_TIMEOUT_S)


@tool("develop", write=True)
async def auto_white_balance(local_ids: list[int] | None = None) -> dict[str, Any]:
    """Let Lightroom set the white balance. Works like auto_tone."""
    return await call_on("develop.auto_white_balance", local_ids, timeout_s=LONG_TIMEOUT_S)


@tool("develop", write=True, destructive=True)
async def reset_current_photo(confirm: bool = False) -> dict[str, Any]:
    """Remove every edit of the active photo. Needs confirm=true, after asking the user."""
    return await call("develop.reset_current_photo", {"confirm": confirm}, LONG_TIMEOUT_S)


@tool("develop")
async def list_lightroom_presets(query: str | None = None) -> dict[str, Any]:
    """List the presets installed in Lightroom, with their UUIDs.

    query keeps those with this text in their name or folder. own=True marks the ones
    made by create_lightroom_preset.
    """
    return await call("develop.list_lr_presets", {"query": query})


@tool("develop")
async def get_lightroom_preset(preset_uuid: str) -> dict[str, Any]:
    """Read the settings a Lightroom preset applies."""
    return await call("develop.get_lr_preset", {"uuid": text(preset_uuid, "preset_uuid")})


@tool("develop", write=True)
async def create_lightroom_preset(
    name: str,
    local_id: int | None = None,
    parameters: list[str] | None = None,
    include_white_balance: bool = False,
) -> dict[str, Any]:
    """Save the look of one photo as a preset: local_id, or the active photo.

    Leaves out crop, masks, retouching and, unless asked, white balance. Pass
    parameters, such as ["Exposure", "Contrast"], to save only those. The preset works
    at once with apply_lightroom_preset, but Lightroom hides presets made by plugins
    from its Presets panel.
    """
    return await call_on(
        "develop.create_lr_preset",
        None if local_id is None else [local_id],
        {
            "name": text(name, "name"),
            "parameters": parameters or None,
            "include_white_balance": include_white_balance,
        },
    )


@tool("develop", write=True)
async def apply_lightroom_preset(
    preset_uuid: str,
    local_ids: list[int] | None = None,
    amount: float | None = None,
    update_ai: bool = False,
) -> dict[str, Any]:
    """Apply a Lightroom preset by UUID.

    amount goes from 0 to 200 (100 is the preset as saved). update_ai=True computes
    the preset's AI masks for each photo, which takes longer.
    """
    return await call_on(
        "develop.apply_lr_preset",
        local_ids,
        {"uuid": text(preset_uuid, "preset_uuid"), "amount": amount, "update_ai": update_ai},
        LONG_TIMEOUT_S,
    )


@tool("develop", write=True)
async def create_snapshot(name: str, local_ids: list[int] | None = None) -> dict[str, Any]:
    """Save the current edits of each photo under a name."""
    return await call_on("develop.create_snapshot", local_ids, {"name": text(name, "name")}, 60.0)


@tool("develop")
async def list_snapshots(local_ids: list[int] | None = None) -> dict[str, Any]:
    """List the snapshots of the active photo, or of the first of local_ids."""
    return await call_on("develop.list_snapshots", local_ids)


@tool("develop", write=True)
async def apply_snapshot(snapshot_id: str, local_ids: list[int] | None = None) -> dict[str, Any]:
    """Return a photo to one of its snapshots."""
    return await call_on(
        "develop.apply_snapshot",
        local_ids,
        {"snapshot_id": text(snapshot_id, "snapshot_id")},
        LONG_TIMEOUT_S,
    )


@tool("develop", write=True, destructive=True)
async def delete_snapshot(
    snapshot_id: str, local_ids: list[int] | None = None, confirm: bool = False
) -> dict[str, Any]:
    """Delete a snapshot. Needs confirm=true, after asking the user."""
    return await call_on(
        "develop.delete_snapshot",
        local_ids,
        {"snapshot_id": text(snapshot_id, "snapshot_id"), "confirm": confirm},
        LONG_TIMEOUT_S,
    )
