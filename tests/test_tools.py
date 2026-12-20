"""Calls the MCP tools with the real plugin code behind them, on a fake Lightroom."""

from __future__ import annotations

import base64
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import either, shown, use
from lua_plugin import LuaPlugin
from PIL import Image, ImageDraw, ImageFilter

from lightroom_mcp_custom import images, runtime
from lightroom_mcp_custom.develop_params import LOCAL_PARAMS
from lightroom_mcp_custom.server import mcp
from lightroom_mcp_custom.tools import core, develop
from lightroom_mcp_custom.validators import validate_develop_settings, validate_tone_curve

SOURCES = Path(runtime.__file__).parent


def picture(*, blur: float = 0, shift: int = 0, background: str = "gray") -> bytes:
    image = Image.new("RGB", (900, 600), background)
    draw = ImageDraw.Draw(image)
    for i in range(12):
        box = (40 + 70 * i + shift, 60 + 30 * i, 90 + 70 * i + shift, 200 + 30 * i)
        draw.rectangle(box, fill=(20 * i, 250 - 20 * i, 90))
    out = io.BytesIO()
    image.filter(ImageFilter.GaussianBlur(blur)).save(out, "JPEG", quality=92)
    return out.getvalue()


async def test_tools_only_use_commands_the_plugin_has(lr: LuaPlugin) -> None:
    known = set(lr.call("system.list_commands")["commands"])
    used = set()
    for path in (SOURCES / "tools").glob("*.py"):
        prefixes = r"system|catalog|develop|metadata|masks|ai|view|publish|tether"
        used |= set(re.findall(rf'"((?:{prefixes})\.[a-z_]+)"', path.read_text()))
    assert used <= known
    # Kept for raw use: the tools do the same work another way.
    assert known - used == {"develop.set_param", "masks.list", "masks.list_local_params"}


async def test_every_tool_says_whether_it_writes(lr: LuaPlugin) -> None:
    writes = set(lr.call("system.list_commands")["writes"])
    for tool in await mcp.list_tools():
        assert tool.description, tool.name
        assert tool.annotations is not None
    readers = {t.name for t in await mcp.list_tools() if either(t.annotations, "readOnlyHint")}
    for path in (SOURCES / "tools").glob("*.py"):
        for body in path.read_text().split("@tool(")[1:]:
            name = re.search(r"async def (\w+)", body).group(1)
            commands = set(re.findall(r'"([a-z]+\.[a-z_]+)"', body.split("\n@tool(")[0]))
            if name in readers:
                assert not commands & writes, f"{name} is marked read-only"


async def test_local_sliders_match_the_plugin(lr: LuaPlugin) -> None:
    assert set(lr.call("masks.list_local_params")["parameters"]) == set(LOCAL_PARAMS)


async def test_edit_then_read_a_group(lr: LuaPlugin) -> None:
    lr.select(1)
    result = await use("set_develop_group", group="basic", values={"Exposure": 0.5, "Shadows": 300})
    assert result["updated"] == 1
    assert "clamped Shadows" in result["validation_warnings"][0]
    group = await use("get_develop_group_settings", group="basic_tone")
    assert (group["settings"]["Exposure"], group["settings"]["Shadows"]) == (0.5, 100)
    # The old Contrast key holds 25, but the slider is at 0.
    assert group["settings"]["Contrast"] == 0


async def test_batch_continues_after_an_error(lr: LuaPlugin) -> None:
    result = await use(
        "batch_apply_develop_operations",
        operations=[
            {"parameter": "Vibrance"},
            {"settings": {"Vibrance": 5}, "local_ids": []},
            {"parameter": "Vibrance", "value": 9, "local_ids": [2]},
        ],
    )
    assert (result["succeeded"], result["failed"], result["not_run"]) == (1, 2, 0)
    assert lr.get("world.photos[2].settings.Vibrance") == 9
    assert lr.get("world.photos[1].settings.Vibrance") == 0


async def test_empty_ids_are_refused(lr: LuaPlugin) -> None:
    lr.select(1)
    with pytest.raises(Exception, match="local_ids is empty"):
        await use("rotate_left", local_ids=[])
    assert lr.get("world.photos[1].rotation") is None


async def test_tone_curve(lr: LuaPlugin) -> None:
    lr.select(1)
    await use("set_tone_curve", points=[[0, 0], [64, 54], [255, 255]])
    assert list(lr.get("world.photos[1].settings.ToneCurvePV2012").values()) == [0, 0, 64, 54, 255, 255]
    for bad in ([[0, 0]], [[9, 0], [9, 5]], [[0, 0], [300, 5]]):
        with pytest.raises(ValueError):
            validate_tone_curve(bad)


async def test_lens_blur_sliders_point_to_their_tool() -> None:
    with pytest.raises(ValueError, match="set_lens_blur"):
        validate_develop_settings({"LensBlurAmount": 50})


async def test_search_passes_every_filter(lr: LuaPlugin) -> None:
    result = await use("search_photos", text="mer", flag="pick", label="red", edited=True, limit=1)
    assert result["returned"] == 1
    query = [lr.get(f"world.lastQuery[{i}].criteria") for i in range(1, 5)]
    assert query == ["all", "pick", "labelColor", "hasAdjustments"]


async def test_previews_are_images(lr: LuaPlugin, monkeypatch: pytest.MonkeyPatch) -> None:
    jpeg = picture()

    async def previews(*_: Any, **__: Any) -> dict[str, Any]:
        photo = {"local_id": 1, "file_name": "a.dng", "data": base64.b64encode(jpeg).decode()}
        return {"previews": [photo, {"local_id": 2, "error": "offline"}], "remaining_ids": [3]}

    monkeypatch.setattr(core, "call_on", previews)
    content = await shown("get_photo_previews", local_ids=[1, 2, 3])
    assert [item.type for item in content] == ["text", "image", "text", "text"]
    with Image.open(io.BytesIO(base64.b64decode(content[1].data))) as image:
        assert max(image.size) == 512
    assert "offline" in content[2].text and "[3]" in content[3].text


def test_measures() -> None:
    sharp, soft = images.measure(picture()), images.measure(picture(blur=4))
    assert sharp.sharpness > 2 * soft.sharpness
    assert images.measure(picture(background="white")).highlights_clipped_pct > 40
    assert sharp.highlights_clipped_pct < 5


def test_culling_keeps_the_sharpest_of_each_burst() -> None:
    other = Image.linear_gradient("L").convert("RGB")
    out = io.BytesIO()
    other.save(out, "JPEG")

    def photo(number: int, seconds: float | None, jpeg: bytes) -> dict[str, Any]:
        return {"local_id": number, "capture_time": seconds, "stats": images.measure(jpeg)}

    photos = [
        photo(1, 10, picture(blur=3)),
        photo(2, 11, picture(shift=3)),
        photo(3, 12, picture(blur=5)),
        photo(4, 13, out.getvalue()),  # another subject, right after
        photo(5, 900, picture()),  # same subject, much later
        photo(6, None, picture()),
    ]
    (burst,) = images.suggest_culling(photos)
    assert burst["keep"] == [2]
    assert set(burst["reject_candidates"]) == {1, 3}


def test_look_alikes_are_found_whenever_they_were_taken() -> None:
    other = Image.linear_gradient("L").convert("RGB")
    out = io.BytesIO()
    other.save(out, "JPEG")

    def photo(number: int, jpeg: bytes) -> dict[str, Any]:
        return {"local_id": number, "stats": images.measure(jpeg)}

    photos = [
        photo(1, picture()),
        photo(2, out.getvalue()),
        photo(3, picture(blur=2)),  # the same, softer: an export brought back
        photo(4, picture(shift=2)),
    ]
    (group,) = images.group_look_alikes(photos)
    assert sorted(item["local_id"] for item in group) == [1, 3, 4]
    assert images.group_look_alikes(photos[:2]) == []


def tool_names(**env: str) -> set[str]:
    code = (
        "import asyncio, json; from lightroom_mcp_custom.server import mcp; "
        "print(json.dumps([t.name for t in asyncio.run(mcp.list_tools())]))"
    )
    environment = {**os.environ, "PYTHONPATH": str(SOURCES.parent), **env}
    done = subprocess.run(
        [sys.executable, "-c", code], env=environment, capture_output=True, text=True, check=True
    )
    return set(json.loads(done.stdout))


def test_read_only_mode_and_toolsets() -> None:
    everything = tool_names()
    readers = tool_names(LIGHTROOM_MCP_READ_ONLY="1")
    assert {"get_photo_previews", "search_photos", "list_masks"} <= readers
    assert not {"set_rating", "export_photos", "undo", "send_raw_lightroom_command"} & readers
    masks = tool_names(LIGHTROOM_MCP_TOOLSETS="masks")
    assert {"list_masks", "get_selected_photos"} <= masks < everything
    assert "set_rating" not in masks


async def test_misspelled_argument_is_refused() -> None:
    with pytest.raises(Exception, match="local_id"):
        await mcp.call_tool("set_rating", {"rating": 3, "local_id": [1]})
    for tool in await mcp.list_tools():
        assert either(tool, "inputSchema")["additionalProperties"] is False, tool.name


async def test_misspelled_batch_key_is_refused() -> None:
    with pytest.raises(ValueError, match="photo_ids"):
        develop.resolve_batch_operation({"settings": {"Glow": 1}, "photo_ids": [1]})


async def test_the_result_of_a_lost_write(lr: LuaPlugin) -> None:
    lr.select(1)
    lr.raw("metadata.set_rating", {"rating": 4}, id="lost")
    found = await use("get_write_result", request_id="lost")
    assert found["state"] == "done" and found["result"]["updated"] == 1
    assert (await use("get_write_result", request_id="never"))["state"] == "unknown"


async def test_find_look_alikes_reads_previews(
    lr: LuaPlugin, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = [base64.b64encode(jpeg).decode() for jpeg in (picture(), picture(shift=2))]
    asked: list[Any] = []

    async def previews(command: str, ids: Any, params: dict[str, Any], *_: Any) -> dict[str, Any]:
        asked.append(params["size"])
        shown = [{"local_id": n, "data": d} for n, d in zip((1, 2), data)]
        return {"previews": shown, "remaining_ids": []}

    monkeypatch.setattr(core, "call_on", previews)
    found = await use("find_look_alikes", local_ids=[1, 2])
    assert (found["analyzed"], found["group_count"], asked) == (2, 1, [512])
    assert {photo["local_id"] for photo in found["groups"][0]["photos"]} == {1, 2}
    with pytest.raises(Exception, match="0.8 to 1"):
        await use("find_look_alikes", local_ids=[1], min_similarity=0.5)
