"""Screens for assistants that support MCP Apps: the data they get and what they write."""

from __future__ import annotations

import base64
from typing import Any

import pytest
from conftest import either, use
from lua_plugin import LuaPlugin
from test_tools import picture

from lightroom_mcp_custom.server import mcp
from lightroom_mcp_custom.tools import core, screens, session


@pytest.fixture
def previews(lr: LuaPlugin, monkeypatch: pytest.MonkeyPatch) -> None:
    """Previews as real pictures: photos 1 and 2 are one burst, 1 the sharper."""
    pictures = {1: picture(), 2: picture(blur=4), 3: picture(background="white")}
    original = core.call_on

    async def call_on(command: str, ids: Any, params: Any = None, *rest: Any) -> Any:
        if command != "catalog.get_previews":
            return await original(command, ids, params, *rest)
        shown = [
            {"local_id": n, "data": base64.b64encode(pictures[n]).decode(),
             "capture_time": 100 + n, "file_name": f"{n}.dng"}
            for n in ids
        ]  # fmt: skip
        return {"previews": shown, "remaining_ids": []}

    monkeypatch.setattr(core, "call_on", call_on)
    monkeypatch.setattr(screens, "call_on", call_on)


async def test_the_page_is_served_as_an_app() -> None:
    (resource,) = await mcp.list_resources()
    assert str(resource.uri) == screens.SCREEN
    # mcp before 1.24 only takes a plain type: the server still starts.
    assert either(resource, "mimeType") in (screens.MIME, "text/html")
    contents = list(await mcp.read_resource(screens.SCREEN))
    assert "ui/initialize" in contents[0].content
    tools = {item.name: item for item in await mcp.list_tools()}
    assert tools["show_culling_board"].meta["ui"]["resourceUri"] == screens.SCREEN
    assert tools["save_culling_choices"].meta["ui"]["visibility"] == ["app"]


async def test_culling_board_and_saving(lr: LuaPlugin, previews: None) -> None:
    lr.run("world.photos[3].raw.rating = 2")
    board = await use("show_culling_board", local_ids=[1, 2, 3])
    photos = {photo["local_id"]: photo for photo in board["photos"]}
    assert board["screen"] == "culling" and set(photos) == {1, 2, 3}
    assert photos[1]["suggested_keep"] and not photos[2]["suggested_keep"]
    assert photos[1]["burst"] == photos[2]["burst"] == 1
    assert photos[3]["rating"] == 2
    pictures = await use("get_screen_pictures", local_ids=[1, 3])
    assert set(pictures["pictures"]) == {"1", "3"}
    assert pictures["pictures"]["1"].startswith("data:image/jpeg;base64,")
    saved = await use(
        "save_culling_choices",
        choices=[{"local_id": 1, "rating": 5, "flag": "picked"}, {"local_id": 2, "flag": "rejected"}],
    )
    assert saved["saved"] == 2
    assert lr.get("world.photos[1].raw.rating") == 5
    assert lr.get("world.photos[1].raw.pickStatus") == 1
    assert lr.get("world.photos[2].raw.pickStatus") == -1
    with pytest.raises(Exception, match="picked, none or rejected"):
        await use("save_culling_choices", choices=[{"local_id": 1, "flag": "maybe"}])


async def test_batch_check_flags_the_odd_one(lr: LuaPlugin, previews: None) -> None:
    checked = await use("show_batch_check", local_ids=[1, 2, 3])
    problems = {photo["local_id"]: photo["problems"] for photo in checked["photos"]}
    assert any("highlights clipped" in problem for problem in problems[3])
    assert checked["flagged"] >= 1


async def test_before_after_needs_a_session(
    lr: LuaPlugin, previews: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(Exception, match="start_edit_session"):
        await use("show_before_after", local_id=1)

    async def preview(local_id: int, *_: Any, **__: Any) -> bytes:
        return picture()

    monkeypatch.setattr(session, "preview", preview)
    await use("start_edit_session", local_ids=[1])
    lr.run("world.photos[1].settings.Exposure2012 = 1")
    shown = await use("show_before_after", local_id=1)
    assert shown["screen"] == "compare" and "Exposure2012" in shown["changed"]
    before = await use("get_screen_pictures", local_ids=[1], before=True)
    assert before["pictures"]["1"].startswith("data:image/jpeg;base64,")
    await use("end_edit_session", keep=True)
