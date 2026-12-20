"""Crop, profiles, matching photos, comparing edits, preset files, usual values."""

from __future__ import annotations

import io
import math
import statistics
from collections import defaultdict
from contextlib import suppress
from pathlib import Path
from typing import Any, Literal

from PIL import Image

from .. import geometry, layouts, matching, xmp
from ..previews import preview
from ..runtime import LONG_TIMEOUT_S, call, each_photo, targets, text, tool
from ..sdk import Image as Picture
from ..validators import validate_develop_settings
from .develop import APPLY_TIMEOUT_S
from .masks import _frame

_NO_CROP = {"CropAngle": 0, "CropLeft": 0, "CropTop": 0, "CropRight": 1, "CropBottom": 1}


async def _settings(local_id: int) -> dict[str, Any]:
    found = await call("develop.get_settings", {"local_ids": [local_id]})
    return dict(found["settings"])


async def _apply(local_id: int, settings: dict[str, Any], history: str) -> dict[str, Any]:
    done = await call(
        "develop.apply_settings",
        {"local_ids": [local_id], "settings": settings, "history_name": history},
        APPLY_TIMEOUT_S,
    )
    return {"not_applied": done["not_applied"]} if done["not_applied"] else {}


# ── Crop and geometry ────────────────────────────────────────────


@tool("develop", write=True)
async def crop_photos(
    aspect: str = "current",
    angle: float | None = None,
    center: list[float] | None = None,
    zoom: float = 1,
    reset: bool = False,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Crop to a shape and straighten, without opening Develop.

    aspect is width:height as shown, such as 4:5, 1:1 or 16:9, or original, or current.
    angle turns the picture clockwise by -45 to 45 degrees; left out, the angle stays. The
    crop is the largest that fits. center is the point to keep in the middle, as [x, y]
    from 0 to 1 on the uncropped photo; zoom=2 crops twice as tight. reset=True removes the
    crop and the angle. A horizon is best straightened with set_upright(mode="level").
    """
    if center is not None and (len(center) != 2 or not all(0 <= v <= 1 for v in center)):
        raise ValueError("center must be [x, y], from 0 to 1")

    async def work(local_id: int) -> dict[str, Any]:
        if reset:
            return await _apply(local_id, dict(_NO_CROP), "MCP Reset Crop")
        frame = await _frame(local_id, await _settings(local_id))
        point = (center[0], center[1]) if center else None
        wanted = geometry.crop(frame, aspect=aspect, angle=angle, center=point, zoom=zoom)
        return {"crop": wanted, **await _apply(local_id, wanted, "MCP Crop")}

    return await each_photo(await targets(local_ids), work)


_UPRIGHT = {"off": 0, "auto": 1, "full": 2, "level": 3, "vertical": 4}


@tool("develop", write=True)
async def set_upright(
    mode: Literal["off", "auto", "full", "level", "vertical"],
    constrain_crop: bool = True,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Straighten perspective: level for a horizon, vertical for buildings, auto, or full.

    constrain_crop trims the empty corners this leaves. Check the result on a preview.
    """
    wanted = {"PerspectiveUpright": _UPRIGHT[mode], "CropConstrainToWarp": int(constrain_crop)}
    return await each_photo(
        await targets(local_ids), lambda photo: _apply(photo, dict(wanted), f"MCP Upright: {mode}")
    )


@tool("develop", write=True)
async def set_upright_guides(
    guides: list[list[list[float]]], local_id: int, constrain_crop: bool = True
) -> dict[str, Any]:
    """Straighten with two to four lines that should be straight, as Guided Upright does.

    Each guide is [[x1, y1], [x2, y2]], two points from 0 to 1 on the photo as shown, crop
    included: along a wall, a door frame, a horizon. Two upright lines straighten the
    verticals; add two level ones for the horizontals. Pick them on a preview taken with
    Upright and Transform off (set_upright(mode="off")), then look at the result. Opens the
    photo in Develop, where Lightroom computes the correction, and puts the previous
    Upright back if it does not.
    """
    if not 2 <= len(guides) <= 4:
        raise ValueError("give 2 to 4 guides")
    frame = await _frame(local_id, await _settings(local_id))
    stored = []
    for number, guide in enumerate(guides, start=1):
        if len(guide) != 2 or any(
            len(point) != 2 or not all(0 <= value <= 1 for value in point) for point in guide
        ):
            raise ValueError(f"guide {number} must be [[x1, y1], [x2, y2]], from 0 to 1")
        start, end = frame.stored(*guide[0]), frame.stored(*guide[1])
        if math.dist(start, end) < 0.02:
            raise ValueError(f"guide {number} is too short: draw it along a longer edge")
        stored.append([*start, *end])
    done = await call(
        "develop.upright_guides",
        {"local_ids": [local_id], "guides": stored, "constrain_crop": constrain_crop},
        LONG_TIMEOUT_S,
    )
    if done.get("status") == "failed":
        raise RuntimeError(done.get("reason") or "Lightroom did not apply the guides")
    return done


# ── Profiles and process version ─────────────────────────────────


@tool("develop")
async def list_profiles(query: str = "", limit: int = 100) -> dict[str, Any]:
    """List the color profiles installed: Adobe, camera, artistic, black and white.

    query keeps names and groups with this text. supports_amount says whether set_profile
    can change the strength. raw_only profiles do nothing good on a JPEG.
    """
    found = {}
    for item in xmp.profiles():
        if query.lower() in f"{item['group']}/{item['name']}".lower():
            found[item["group"], item["name"]] = {
                key: item[key] for key in ("name", "group", "supports_amount", "raw_only")
            }
    return {"count": len(found), "profiles": list(found.values())[:limit]}


@tool("develop", write=True)
async def set_profile(
    name: str, amount: float = 100, local_ids: list[int] | None = None
) -> dict[str, Any]:
    """Give photos a color profile from list_profiles, at a strength of 0 to 200."""
    if not 0 <= amount <= 200:
        raise ValueError("amount goes from 0 to 200")

    async def work(local_id: int) -> dict[str, Any]:
        found = await call("metadata.get_fields", {"local_ids": [local_id]})
        photo = found["photo"]
        chosen = xmp.profile(name, photo.get("camera_model"))
        if chosen["raw_only"] and photo.get("file_format") not in {"RAW", "DNG"}:
            raise ValueError(f"{chosen['name']} is for raw files only")
        if amount != 100 and not chosen["supports_amount"]:
            raise ValueError(f"the strength of {chosen['name']} cannot change")
        settings: dict[str, Any] = {
            "Look": xmp.look(chosen, amount / 100),
            "ConvertToGrayscale": chosen["settings"].get("ConvertToGrayscale") is True,
        }
        if camera := chosen["settings"].get("CameraProfile"):
            settings["CameraProfile"] = camera
        return await _apply(local_id, settings, f"MCP Profile: {chosen['name']}")

    return await each_photo(await targets(local_ids), work)


@tool("develop", write=True)
async def update_process_version(local_ids: list[int] | None = None) -> dict[str, Any]:
    """Bring old photos to the current process version. Their look can change a little."""

    async def work(local_id: int) -> dict[str, Any]:
        before = str((await _settings(local_id)).get("ProcessVersion"))
        if before == "15.4":
            return {"process_version": before, "changed": False}
        rest = await _apply(local_id, {"ProcessVersion": "15.4"}, "MCP Process Version")
        return {"process_version": "15.4", "before": before, "changed": True, **rest}

    return await each_photo(await targets(local_ids), work)


# ── Point colors ─────────────────────────────────────────────────

_SWATCH = {
    "hue": ("SrcHue", 60), "saturation": ("SrcSat", 1), "luminance": ("SrcLum", 1),
    "hue_shift": ("HueShift", 1), "saturation_shift": ("SatScale", 1),
    "luminance_shift": ("LumScale", 1), "range_amount": ("RangeAmount", 1),
    "variance": ("Variance", 1),
}  # fmt: skip


@tool("develop")
async def list_point_colors(local_ids: list[int] | None = None) -> dict[str, Any]:
    """List the precise colors changed on one photo with add_point_color."""
    photo = (await targets(local_ids))[0]
    colors = (await _settings(photo)).get("PointColors") or []
    return {
        "local_id": photo,
        "point_colors": [
            {
                "index": index,
                **{
                    name: round(color[key] * factor, 3)
                    for name, (key, factor) in _SWATCH.items()
                    if key in color
                },
            }
            for index, color in enumerate(colors, start=1)
        ],
    }


@tool("develop", write=True)
async def change_point_color(
    index: int,
    hue_shift: float | None = None,
    saturation_shift: float | None = None,
    luminance_shift: float | None = None,
    range_amount: float | None = None,
    variance: float | None = None,
    remove: bool = False,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Change or remove one precise color of a photo, by its index in list_point_colors.

    Shifts and variance go from -1 to 1, range_amount from 0 to 1.
    """
    photo = (await targets(local_ids))[0]
    colors = [dict(color) for color in (await _settings(photo)).get("PointColors") or []]
    if not 1 <= index <= len(colors):
        raise ValueError(f"this photo has {len(colors)} point colors")
    if remove:
        del colors[index - 1]
    else:
        given = {
            "hue_shift": hue_shift, "saturation_shift": saturation_shift,
            "luminance_shift": luminance_shift, "range_amount": range_amount,
            "variance": variance,
        }  # fmt: skip
        for name, value in given.items():
            if value is None:
                continue
            if not (0 if name == "range_amount" else -1) <= value <= 1:
                raise ValueError(f"{name} is out of range")
            colors[index - 1][_SWATCH[name][0]] = value
    rest = await _apply(photo, {"PointColors": colors}, "MCP Point Color")
    return {"local_id": photo, "point_colors": len(colors), **rest}


# ── Matching ─────────────────────────────────────────────────────


@tool("develop", write=True)
async def match_photos(
    local_ids: list[int],
    reference_id: int | None = None,
    exposure: bool = True,
    white_balance: bool = False,
    contrast: bool = False,
    saturation: bool = False,
    strength: float = 100,
    passes: int = 3,
) -> dict[str, Any]:
    """Bring photos to the same brightness, and the same color balance, contrast and
    saturation if asked.

    The goal is reference_id, or the middle of the series when it is left out, which evens
    out a burst or a timelapse. Measures previews and moves Exposure, Temperature and Tint,
    Contrast and Saturation, a few seconds a photo. Meant for photos of the same scene: it compares averages and does
    not know the subject. strength=50 goes half of the way. For the whole look of a photo,
    use copy_develop_settings first.
    """
    if not (exposure or white_balance or contrast or saturation):
        raise ValueError("choose at least one of exposure, white_balance, contrast, saturation")
    if not (1 <= passes <= 5 and 0 < strength <= 100):
        raise ValueError("passes goes from 1 to 5, and strength up to 100")
    ids = await targets(local_ids)
    if reference_id is not None:
        goal = matching.tone(await preview(reference_id))
        ids = [photo for photo in ids if photo != reference_id]
    elif len(ids) < 2:
        raise ValueError("a series needs at least two photos, or pass reference_id")
    else:
        if len(ids) > 60:
            raise ValueError("pass at most 60 photos, or a reference_id")
        goal = matching.middle([matching.tone(await preview(photo)) for photo in ids])
    if not ids:
        raise ValueError("there is no photo to match besides the reference")

    async def work(local_id: int) -> dict[str, Any]:
        settings = await _settings(local_id)
        # Raw files count in kelvin, which is even in mired: a million over kelvin.
        kelvin = isinstance(settings.get("Temperature"), (int, float)) and settings["Temperature"] > 1000
        image = await preview(local_id)
        first = now = matching.tone(image)
        share = strength / 100
        wanted = matching.Tone(
            *(getattr(now, key) + (getattr(goal, key) - getattr(now, key)) * share
              for key in ("light", "warmth", "green", "contrast", "colors"))
        )  # fmt: skip
        light = matching.Slider(float(settings.get("Exposure2012") or 0), 1.1, -5, 5, 2)
        warm = tint = None
        # A black and white picture has no color balance to measure.
        balanced = white_balance and not settings.get("ConvertToGrayscale")
        if balanced:
            balance = float(settings["Temperature"]) if kelvin else float(
                settings.get("IncrementalTemperature") or 0
            )
            warm = (
                matching.Slider(1e6 / balance, -0.014, 20, 500, 80)
                if kelvin
                else matching.Slider(balance, 0.015, -100, 100, 40)
            )
            start = settings.get("Tint" if kelvin else "IncrementalTint") or 0
            tint = matching.Slider(float(start), -0.008, -150 if kelvin else -100, 150 if kelvin else 100, 40)
        # Contrast and Saturation, with what they do to the measures at first.
        spread = matching.Slider(float(settings.get("Contrast2012") or 0), 0.005, -100, 100, 40)
        colorful = not settings.get("ConvertToGrayscale") and saturation
        vivid = matching.Slider(float(settings.get("Saturation") or 0), 0.01, -100, 100, 40)
        written: dict[str, Any] = {}
        for _ in range(passes):
            gaps = [abs(wanted.light - now.light)] if exposure else []
            if balanced:
                gaps += [abs(wanted.warmth - now.warmth), abs(wanted.green - now.green)]
            if contrast:
                gaps.append(abs(wanted.contrast - now.contrast))
            if colorful:
                gaps.append(abs(wanted.colors - now.colors))
            if max(gaps, default=0) < 0.04:
                break
            written = {}
            if exposure:
                written["Exposure"] = round(light.towards(now.light, wanted.light), 2)
            if contrast:
                written["Contrast"] = round(spread.towards(now.contrast, wanted.contrast))
            if colorful:
                written["Saturation"] = round(vivid.towards(now.colors, wanted.colors))
            if warm and tint:
                value = warm.towards(now.warmth, wanted.warmth)
                written["WhiteBalance"] = "Custom"
                written["Temperature"] = round(1e6 / value) if kelvin else round(value)
                written["Tint"] = round(tint.towards(now.green, wanted.green))
            await _apply(local_id, written, "MCP Match")
            image = await preview(local_id, stale=image)
            now = matching.tone(image)
        return {
            "settings": written,
            "brightness_gap_stops": {
                "before": round(first.light - goal.light, 2), "after": round(now.light - goal.light, 2),
            },
            **({"contrast_gap": {
                "before": round(first.contrast - goal.contrast, 2),
                "after": round(now.contrast - goal.contrast, 2),
            }} if contrast else {}),
            **({"saturation_gap": {
                "before": round(first.colors - goal.colors, 2),
                "after": round(now.colors - goal.colors, 2),
            }} if colorful else {}),
        }  # fmt: skip

    return await each_photo(ids, work)


# ── Comparing ────────────────────────────────────────────────────


def _sheet(shown: list[tuple[str, bytes]]) -> bytes:
    """Put labelled pictures side by side."""
    columns = min(len(shown), 3 if len(shown) != 4 else 2)
    rows = math.ceil(len(shown) / columns)
    pictures = []
    for _, data in shown:
        with Image.open(io.BytesIO(data)) as image:
            picture = image.convert("RGB")
            picture.thumbnail((620, 620))
            pictures.append(picture)
    width, height = max(p.width for p in pictures), max(p.height for p in pictures)
    label = 26
    canvas = Image.new("RGB", (columns * (width + 6), rows * (height + label + 6)), "#1c1c1c")
    for index, ((name, _), picture) in enumerate(zip(shown, pictures)):
        row, column = divmod(index, columns)
        left, top = column * (width + 6) + 3, row * (height + label + 6) + 3
        layouts.write_line(canvas, name, (left, top + 3, width, label), 17, "white")
        canvas.paste(picture, (left + (width - picture.width) // 2, top + label))
    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=88)
    return out.getvalue()


@tool("develop", write=True, structured_output=False)
async def compare_edits(variants: list[dict[str, Any]], local_id: int | None = None) -> list[Any]:
    """Show one photo with several edits side by side, then put it back as it was.

    Each variant has a label and one of: settings, as in apply_develop_settings;
    preset_uuid, from list_lightroom_presets, with an amount; or profile, from
    list_profiles. At most 8. The first picture is the photo as it is now. The photo keeps
    its settings; its history gets a few steps.
    Example: [{"label": "Warm", "settings": {"Temperature": 6500}}, {"profile": "B&W 01"}]
    """
    if not 1 <= len(variants) <= 8:
        raise ValueError("give 1 to 8 variants")
    photo = (await targets(None if local_id is None else [local_id]))[0]
    prepared = []
    for number, variant in enumerate(variants, start=1):
        kinds = {"settings", "preset_uuid", "profile"} & set(variant)
        if len(kinds) != 1 or set(variant) - kinds - {"label", "amount"}:
            raise ValueError(f"variant {number} needs one of settings, preset_uuid or profile")
        if "settings" in variant:
            validate_develop_settings(variant["settings"])
        elif "profile" in variant:
            xmp.profile(variant["profile"])
        label = variant.get("label") or variant.get("profile") or f"Variant {number}"
        prepared.append((str(label), variant))

    before = await _settings(photo)
    image = await preview(photo)
    shown, problems = [("Now", image)], []
    try:
        for label, variant in prepared:
            try:
                if "settings" in variant:
                    checked = validate_develop_settings(variant["settings"]).sanitized
                    await _apply(photo, checked, "MCP Compare")
                elif "profile" in variant:
                    await set_profile(variant["profile"], variant.get("amount", 100), [photo])
                else:
                    await call(
                        "develop.apply_lr_preset",
                        {
                            "local_ids": [photo],
                            "uuid": variant["preset_uuid"],
                            "amount": variant.get("amount"),
                        },
                        LONG_TIMEOUT_S,
                    )
                shown.append((label, await preview(photo, stale=shown[-1][1])))
            except (RuntimeError, ValueError) as exc:
                problems.append(f"{label}: {exc}")
            await _restore(photo, before)
    finally:
        left = await _restore(photo, before)
    out: list[Any] = [Picture(data=_sheet(shown), format="jpeg"), *problems]
    out.append(f"NOT restored: {', '.join(left)}" if left else f"Photo {photo} is back as it was.")
    return out


async def _restore(photo: int, before: dict[str, Any]) -> list[str]:
    """Write back what differs from before. Returns the settings that still do."""

    def changed(now: dict[str, Any]) -> dict[str, Any]:
        out = {}
        for key in set(now) | set(before):
            if now.get(key) == before.get(key) or key.startswith("Auto"):
                continue
            if key in before:
                out[key] = before[key]
            elif isinstance(now[key], (list, dict)) and now[key]:
                out[key] = []
            elif isinstance(now[key], (int, float)) and not isinstance(now[key], bool) and now[key]:
                out[key] = 0
        return out

    for _ in range(2):
        wanted = changed(await _settings(photo))
        if not wanted:
            return []
        # What could not be written shows in the settings read next.
        with suppress(RuntimeError):
            await _apply(photo, wanted, "MCP Put Back")
    return sorted(changed(await _settings(photo)))


# ── Preset files ─────────────────────────────────────────────────


@tool("develop", write=True)
async def create_preset_file(
    name: str,
    group: str = "MCP",
    local_id: int | None = None,
    parameters: list[str] | None = None,
    include_white_balance: bool = False,
    folder: str | None = None,
) -> dict[str, Any]:
    """Save the look of a photo as an .xmp preset that Lightroom shows in its Presets panel.

    It appears after Lightroom restarts, then list_lightroom_presets gives its UUID, which
    Lightroom chooses itself. Leaves out crop, masks and retouching. folder
    writes the file elsewhere, to share it. For a preset usable at once, see
    create_lightroom_preset.
    """
    photo = (await targets(None if local_id is None else [local_id]))[0]
    made = await call(
        "develop.read_look",
        {
            "local_id": photo,
            "parameters": parameters or None,
            "include_white_balance": include_white_balance,
        },
    )
    content, left_out = xmp.write(text(name, "name"), group, made["settings"])
    where = Path(folder).expanduser() if folder else xmp.presets_folder()
    if not where.is_absolute():
        raise ValueError("folder must be a full path")
    where.mkdir(parents=True, exist_ok=True)
    path = xmp.free_path(where, name)
    path.write_text(content, encoding="utf-8")
    return {
        "file": str(path),
        "settings": len(made["settings"]) - len(left_out),
        "left_out": left_out,
        "restart_needed": folder is None,
    }


@tool("develop", write=True)
async def install_preset_files(paths: list[str]) -> dict[str, Any]:
    """Add .xmp develop presets to Lightroom. They appear after it restarts."""
    folder = xmp.presets_folder()
    installed, failures = [], []
    folder.mkdir(parents=True, exist_ok=True)
    known = {item.read_bytes() for item in folder.glob("*.xmp") if item.stat().st_size < xmp.MAX_FILE_BYTES}
    for raw in paths:
        source = Path(raw).expanduser()
        try:
            about = xmp.read(source)["about"]
            content = source.read_bytes()
            if content in known:
                raise ValueError("already installed")
            target = xmp.free_path(folder, source.stem)
            target.write_bytes(content)
            known.add(content)
            installed.append({"name": about.get("Name"), "file": str(target)})
        except (OSError, ValueError) as exc:
            failures.append({"path": raw, "error": str(exc)})
    return {"installed": installed, "failures": failures, "restart_needed": bool(installed)}


# ── Usual values ─────────────────────────────────────────────────

_STUDIED = (
    "Exposure2012 Contrast2012 Highlights2012 Shadows2012 Whites2012 Blacks2012 Texture "
    "Clarity2012 Dehaze Vibrance Saturation Temperature Tint Sharpness LuminanceSmoothing "
    "ColorNoiseReduction GrainAmount PostCropVignetteAmount"
).split()


@tool("develop")
async def analyze_editing_style(
    filters: dict[str, Any] | None = None, local_ids: list[int] | None = None, limit: int = 400
) -> dict[str, Any]:
    """Learn the user's usual slider values, by camera and by ISO. Changes nothing.

    Reads edited photos: local_ids, or those matching the filters of search_photos, such as
    {"min_rating": 4}. Each slider gives its median, the range that holds half of the
    photos, and how often it is used. Propose edits close to these.
    """
    if local_ids is None:
        wanted = {**(filters or {}), "edited": True, "limit": max(1, min(limit, 1000))}
        found = await call("catalog.search", wanted, 90.0)
        local_ids = [photo["local_id"] for photo in found["photos"]]
        if not local_ids:
            raise ValueError("no edited photo matches")
    rows = (
        await call("develop.get_many", {"local_ids": local_ids, "parameters": _STUDIED}, 180.0)
    )["photos"]

    def usual(photos: list[dict[str, Any]]) -> dict[str, Any]:
        out = {}
        for name in _STUDIED:
            values = [
                float(photo["settings"][name])
                for photo in photos
                if isinstance(photo["settings"].get(name), (int, float))
            ]
            used = [value for value in values if value]
            if len(used) < 2:
                continue
            low, middle, high = statistics.quantiles(values, n=4)
            out[name.removesuffix("2012")] = {
                "median": round(middle, 2), "half_between": [round(low, 2), round(high, 2)],
                "used_pct": round(100 * len(used) / len(values)),
            }  # fmt: skip
        return out

    cameras: dict[str, list[Any]] = defaultdict(list)
    speeds: dict[str, list[Any]] = defaultdict(list)
    for row in rows:
        cameras[str(row.get("camera") or "unknown")].append(row)
        iso = row.get("iso")
        if iso:
            step = next((top for top in (400, 1600, 6400) if iso <= top), None)
            speeds[f"up to ISO {step}" if step else "above ISO 6400"].append(row)
    return {
        "photos": len(rows),
        "all": usual(rows),
        "by_camera": {k: {"photos": len(v), **usual(v)} for k, v in cameras.items() if len(v) > 3},
        "by_iso": {k: {"photos": len(v), **usual(v)} for k, v in speeds.items() if len(v) > 3},
    }
