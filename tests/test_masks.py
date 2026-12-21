"""Masks: building them, writing them through the plugin, reading them back."""

from __future__ import annotations

import pytest
from conftest import plain, use
from lua_plugin import LuaPlugin

from lightroom_mcp_custom import masks
from lightroom_mcp_custom.tools import masks as tools

SKY = {"type": "sky"}
LINE = {"type": "linear", "start": [0.5, 0], "end": [0.5, 0.4], "mode": "intersect"}


async def made(**arguments: object) -> dict:
    result = await use("create_mask", **{"local_ids": [1], **arguments})
    return result["photos"][0]["mask"]


async def test_a_mask_is_written_and_read_back(lr: LuaPlugin) -> None:
    mask = await made(
        parts=[SKY, LINE], settings={"Exposure": -0.5, "Glow": 20}, name="Ciel", amount=80,
        curves={"all": [[0, 0], [128, 140], [255, 255]]},
    )  # fmt: skip
    assert (mask["name"], mask["amount"]) == ("Ciel", 80)
    assert mask["settings"] == {"Exposure": -0.5, "Glow": 20}
    assert mask["curves"] == {"all": [[0, 0], [128, 140], [255, 255]]}
    assert [(part["type"], part["mode"]) for part in mask["parts"]] == [
        ("sky", "add"), ("linear", "intersect"),
    ]  # fmt: skip
    assert mask["parts"][0]["state"] == "computed"
    listed = await use("list_masks", local_ids=[1])
    assert listed["masks"] == [mask]
    # Develop was not opened.
    assert lr.get("world.module") == "library"


async def test_sliders_that_lightroom_leaves_out_at_rest(lr: LuaPlugin) -> None:
    grading = {"ColorGradeShadowHue": 220, "ColorGradeShadowSat": 40, "ColorGradeBlending": 50}
    mask = await made(parts=[SKY], settings=grading)
    assert mask["mask_id"] and mask["parts"][0]["part_id"]
    assert mask["settings"] == {"ColorGradeShadowHue": 220, "ColorGradeShadowSat": 40}


async def test_nothing_found_puts_the_masks_back(lr: LuaPlugin) -> None:
    await made(parts=[{**LINE, "mode": "add"}], name="Keep")
    lr.run("world.nothingFound = true")
    with pytest.raises(Exception, match="found nothing for: Snow"):
        await made(parts=[{"type": "landscape", "part": "snow"}])
    assert [mask["name"] for mask in (await use("list_masks", local_ids=[1]))["masks"]] == ["Keep"]


async def test_refused_masks_are_reported(lr: LuaPlugin) -> None:
    lr.run("world.maskRefused = true")
    with pytest.raises(Exception, match="did not keep the masks"):
        await made(parts=[SKY])


async def test_changing_a_mask(lr: LuaPlugin) -> None:
    mask = await made(parts=[SKY], settings={"Exposure": 1})
    changed = await use(
        "update_mask", mask_id=mask["mask_id"], settings={"Dehaze": 10}, name="B", visible=False,
        local_ids=[1],
    )  # fmt: skip
    assert changed["mask"]["settings"] == {"Exposure": 1, "Dehaze": 10}
    assert changed["mask"]["hidden"] and changed["mask"]["name"] == "B"
    added = await use("add_mask_parts", mask_id=mask["mask_id"], parts=[LINE], local_ids=[1])
    part = added["mask"]["parts"][1]["part_id"]
    with pytest.raises(Exception, match="confirm=true"):
        await use("delete_mask_part", mask_id=mask["mask_id"], part_id=part, local_ids=[1])
    left = await use(
        "delete_mask_part", mask_id=mask["mask_id"], part_id=part, local_ids=[1], confirm=True
    )
    assert len(left["mask"]["parts"]) == 1
    copy = await use("update_mask", mask_id=mask["mask_id"], duplicate=True, local_ids=[1])
    assert copy["mask"]["mask_id"] != mask["mask_id"]
    with pytest.raises(Exception, match="no mask has the ID"):
        await use("update_mask", mask_id="nope", name="x", local_ids=[1])


async def test_copying_masks(lr: LuaPlugin) -> None:
    await made(parts=[SKY], name="A")
    await made(parts=[{**LINE, "mode": "add"}], name="B", local_ids=[2])
    copied = await use("copy_masks", source_id=1, local_ids=[1, 2, 3])
    assert copied["updated"] == 2
    names = [mask["name"] for mask in (await use("list_masks", local_ids=[2]))["masks"]]
    assert names == ["B", "A"]
    await use("copy_masks", source_id=1, local_ids=[2], replace=True)
    assert (await use("list_masks", local_ids=[2]))["count"] == 1


async def test_point_colors_of_a_mask(lr: LuaPlugin) -> None:
    mask = await made(parts=[SKY])
    lr.run(f"world.masks = {{{{ ID = '{mask['mask_id']}', Name = 'Sky', Tools = {{}} }}}}")
    color = {"hue": 200, "saturation": 0.5, "luminance": 0.5, "hue_shift": 0.1}
    done = await use("set_mask_point_color", mask_id=mask["mask_id"], local_ids=[1], **color)
    assert done["point_colors"] == 1
    done = await use(
        "set_mask_point_color", mask_id=mask["mask_id"], local_ids=[1], replace=True, **color
    )
    assert done["point_colors"] == 1


async def test_several_color_samples_never_reach_lightroom(lr: LuaPlugin) -> None:
    models = [{"CorrectionMasks": [{"CorrectionRangeMask": {"PointModels": ["1 2", "3 4"]}}]}]
    lr.select(1)
    assert "crashes" in lr.error(
        "develop.apply_settings", {"settings": {"MaskGroupBasedCorrections": models}}
    )


async def test_empty_masks_go(lr: LuaPlugin) -> None:
    await made(parts=[SKY])
    lr.run("world.photos[1].settings.MaskGroupBasedCorrections[1].empty = true")
    done = await use("delete_empty_masks", local_ids=[1, 2])
    assert done["photos"] == [{"local_id": 1, "removed": 1}]


@pytest.mark.parametrize("major, minor", [(14, 5), (16, 2), (17, 0)])
async def test_untested_lightroom_versions_are_refused(lr: LuaPlugin, major: int, minor: int) -> None:
    lr.run(f"world.version = {{ major = {major}, minor = {minor}, revision = 0 }}")
    with pytest.raises(Exception, match=f"This is version {major}.{minor}"):
        await made(parts=[SKY], settings={"Exposure": -0.5})
    assert (await use("list_masks", local_ids=[1]))["count"] == 0
    lr.run("world.version = { major = 15, minor = 4, revision = 0 }")
    assert (await made(parts=[SKY], settings={"Exposure": -0.5}))["mask_id"]


async def test_old_process_version_is_refused(lr: LuaPlugin) -> None:
    lr.run('world.photos[1].settings.ProcessVersion = "11.0"')
    with pytest.raises(Exception, match="update_process_version"):
        await made(parts=[SKY])
    await use("update_process_version", local_ids=[1])
    assert await made(parts=[SKY])


async def test_color_range_looks_at_the_photo(
    lr: LuaPlugin, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def preview(*_: object, **__: object) -> bytes:
        return plain((200, 40, 40))

    monkeypatch.setattr(tools, "preview", preview)
    mask = await made(parts=[{"type": "color", "at": [0.5, 0.5]}])
    assert mask["parts"][0]["type"] == "color"


@pytest.mark.parametrize(
    "parts",
    [
        [],
        [{"type": "cloud"}],
        [{"type": "people", "part": "nose"}],
        [{"type": "linear", "start": [0, 0]}],
        [{"type": "radial", "center": [0.5, 0.5], "width": 0.5, "height": 0.5, "typo": 1}],
        [{**LINE, "mode": "subtract"}],
        [{"type": "brush", "strokes": []}],
        [{"type": "luminance", "min": 80, "max": 20}],
    ],
)
def test_bad_parts_are_refused(parts: list) -> None:
    with pytest.raises(ValueError):
        masks.group("", parts, masks.Frame(6000, 4000), {})


def test_unknown_sliders_are_refused() -> None:
    with pytest.raises(ValueError, match="unknown mask slider"):
        masks.look({"Vibrance": 5})
    with pytest.raises(ValueError):
        masks.look({"Exposure": 9})


def test_a_turned_photo_keeps_its_points_in_place() -> None:
    # The four corners as shown must be the four corners of the file, in any orientation.
    for orientation in masks._ORIENTATIONS:
        frame = masks.Frame(6000, 4000, orientation)
        corners = {frame.stored(x, y) for x in (0, 1) for y in (0, 1)}
        assert corners == {(0, 0), (0, 1), (1, 0), (1, 1)}
    half = masks.Frame(6000, 4000, crop=(0.5, 0, 1, 1))
    assert half.stored(0, 0) == pytest.approx((0.5, 0))
    turned = masks.Frame(6000, 4000, crop=(0.2, 0.2, 0.8, 0.8), angle=10)
    assert turned.stored(0.5, 0.5) == pytest.approx((0.5, 0.5))


async def test_a_photo_out_of_sight_still_gets_mask_ids(lr: LuaPlugin) -> None:
    lr.run("world.outOfSight = true")
    first = await made(parts=[{**LINE, "mode": "add"}])
    second = await made(parts=[{**LINE, "mode": "add"}])
    assert first["mask_id"] and second["mask_id"] and first["mask_id"] != second["mask_id"]


async def test_masks_without_ids_are_never_built_upon(
    lr: LuaPlugin, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tools, "_ID_PAUSE_S", 0)
    lr.run("world.outOfSight = true; world.rendersNothing = true")
    await made(parts=[{**LINE, "mode": "add"}])
    with pytest.raises(Exception, match="has not finished with the masks of photo 1"):
        await made(parts=[{**LINE, "mode": "add"}])
    # Once Lightroom renders the photo, reading the masks is enough to go on.
    lr.run("world.rendersNothing = nil")
    assert (await use("list_masks", local_ids=[1]))["masks"][0]["mask_id"]
