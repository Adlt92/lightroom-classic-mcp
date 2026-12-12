"""Background jobs, edit sessions, locked photos, tethered shooting."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from conftest import plain, shown, use
from lua_plugin import LuaPlugin

from lightroom_mcp_custom import runtime
from lightroom_mcp_custom.tools import jobs, session


@pytest.fixture(autouse=True)
def fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jobs, "_jobs", {})
    monkeypatch.setattr(jobs, "_turn", asyncio.Lock())
    monkeypatch.setattr(session, "_current", None)


# ── Jobs ─────────────────────────────────────────────────────────


@pytest.fixture
def steps(lr: LuaPlugin, monkeypatch: pytest.MonkeyPatch) -> list[list[int]]:
    """Replace export_photos by one that waits a little, and fails on photo 9."""
    seen: list[list[int]] = []

    async def export(local_ids: list[int], **_: Any) -> dict[str, Any]:
        seen.append(local_ids)
        await asyncio.sleep(0.05)
        if 9 in local_ids:
            raise RuntimeError("disk full")
        return {"exported_count": len(local_ids), "exported_files": list(local_ids), "format": "JPEG"}

    monkeypatch.setitem(runtime.FUNCTIONS, "export_photos", export)
    return seen


async def start(**arguments: Any) -> str:
    made = await use(
        "start_job", tool="export_photos", arguments={"destination": "/tmp/x", **arguments}
    )
    assert made["state"] == "waiting"
    return made["job_id"]


async def test_a_job_goes_step_by_step_and_adds_up(steps: list[list[int]]) -> None:
    job = await start(local_ids=[1, 2, 3, 4, 5, 6, 7])
    done = await use("get_job", job_id=job, wait_seconds=10)
    assert (done["state"], done["photos_done"]) == ("done", 7)
    assert steps == [[1, 2, 3, 4, 5], [6, 7]]
    assert done["result"] == {
        "exported_count": 7, "exported_files": [1, 2, 3, 4, 5, 6, 7], "format": "JPEG"
    }
    assert (await use("get_job"))["jobs"][0]["job_id"] == job


async def test_a_job_stops_between_two_steps(steps: list[list[int]]) -> None:
    job = await start(local_ids=list(range(10, 40)))
    await asyncio.sleep(0.02)
    ended = await use("cancel_job", job_id=job)
    assert ended["state"] == "cancelled" and ended["photos_done"] == 5
    assert ended["not_done_ids"] == list(range(15, 40))
    assert len(steps) == 1


async def test_a_failed_step_does_not_stop_the_others(steps: list[list[int]]) -> None:
    job = await start(local_ids=[6, 7, 8, 9, 10, 11])
    done = await use("get_job", job_id=job, wait_seconds=10)
    assert done["state"] == "done" and done["result"]["exported_count"] == 1
    assert done["failures"] == [{"local_ids": [6, 7, 8, 9, 10], "error": "disk full"}]


async def test_a_job_gives_up_after_the_same_trouble(
    steps: list[list[int]], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(**_: Any) -> dict[str, Any]:
        raise RuntimeError("Lightroom is closed")

    monkeypatch.setitem(runtime.FUNCTIONS, "export_photos", broken)
    done = await use("get_job", job_id=await start(local_ids=list(range(1, 60))), wait_seconds=10)
    assert done["state"] == "failed" and len(done["not_done_ids"]) == 49
    assert "Lightroom is closed" in done["failures"][-1]["error"]


async def test_photos_left_over_come_back(lr: LuaPlugin, monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow(local_ids: list[int], **_: Any) -> dict[str, Any]:
        return {"updated": 1, "remaining_ids": local_ids[1:]}

    monkeypatch.setitem(runtime.FUNCTIONS, "set_profile", slow)
    made = await use("start_job", tool="set_profile", arguments={"name": "x", "local_ids": [1, 2, 3]})
    done = await use("get_job", job_id=made["job_id"], wait_seconds=10)
    assert (done["state"], done["photos_done"], done["result"]) == ("done", 3, {"updated": 3})


async def test_jobs_refuse_what_they_cannot_do(lr: LuaPlugin) -> None:
    with pytest.raises(Exception, match="cannot run as a job"):
        await use("start_job", tool="remove_from_catalog", arguments={"local_ids": [1]})
    with pytest.raises(Exception, match="colour"):
        await use("start_job", tool="set_profile", arguments={"colour": "x", "local_ids": [1]})


async def test_a_job_stays_in_its_catalog(lr: LuaPlugin) -> None:
    made = await use(
        "start_job", tool="apply_develop_settings",
        arguments={"settings": {"Exposure": 1}, "local_ids": [1]},
    )  # fmt: skip
    # The user opens another catalog, and the assistant reads photos there.
    lr.run("world.catalog.path = '/catalogs/other.lrcat'")
    runtime.bridge.catalog = "/catalogs/other.lrcat"
    done = await use("get_job", job_id=made["job_id"], wait_seconds=10)
    assert "another catalog open" in done["failures"][0]["error"]
    assert lr.get("world.photos[1].settings.Exposure2012") == 0


# ── Edit sessions ────────────────────────────────────────────────


@pytest.fixture
def eyes(monkeypatch: pytest.MonkeyPatch) -> None:
    async def preview(local_id: int, size: int = 700, *, stale: bytes | None = None) -> bytes:
        return plain((90, 90, 90))

    monkeypatch.setattr(session, "preview", preview)


async def test_a_session_can_go_back(lr: LuaPlugin, eyes: None) -> None:
    lr.run("world.photos[1].settings.Exposure2012 = 0.5")
    await use("start_edit_session", local_ids=[1, 2])
    with pytest.raises(Exception, match="still open"):
        await use("start_edit_session", local_ids=[3])
    await use("apply_develop_settings", settings={"Exposure": 2, "Contrast": 10}, local_ids=[1])
    items = await shown("show_edit_session")
    assert [item.type for item in items] == ["image", "text", "text"]
    assert "Contrast2012" in items[1].text and "changed: nothing" in items[2].text
    done = await use("end_edit_session", keep=False)
    assert all(photo["restored"] for photo in done["photos"]) and not done["still_open"]
    assert lr.get("world.photos[1].settings.Exposure2012") == 0.5
    with pytest.raises(Exception, match="no edit session"):
        await use("end_edit_session", keep=True)


async def test_a_session_can_be_kept_for_some_photos(lr: LuaPlugin, eyes: None) -> None:
    await use("start_edit_session", local_ids=[1, 2])
    await use("apply_develop_settings", settings={"Exposure": 1}, local_ids=[1, 2])
    kept = await use("end_edit_session", keep=True, local_ids=[1], save_as="Final")
    assert kept["still_open"] == [2] and kept["saved_as"] == "Final"
    await use("end_edit_session", keep=False)
    assert lr.get("world.photos[1].settings.Exposure2012") == 1
    assert lr.get("world.photos[2].settings.Exposure2012") == 0


# ── Locked photos ────────────────────────────────────────────────


async def test_a_locked_photo_is_waited_for(lr: LuaPlugin) -> None:
    lr.run("world.photos[1].raw.path = '/out/1.dng'")
    lr.run("world.lockedFor = 5")
    assert (await use("apply_develop_settings", settings={"Exposure": 1}, local_ids=[1]))["updated"] == 1
    assert lr.get("world.lockedFor") <= 0
    lr.run("world.lockedFor = 500")
    with pytest.raises(Exception, match="still computing AI edits"):
        await use("apply_develop_settings", settings={"Exposure": 2}, local_ids=[1])
    assert lr.get("world.photos[1].settings.Exposure2012") == 1
    # Without its file, a photo can look locked for good.
    lr.run("world.photos[1].raw.path = '/gone/1.dng'")
    assert (await use("apply_develop_settings", settings={"Exposure": 2}, local_ids=[1]))["updated"] == 1


# ── Tethered shooting ────────────────────────────────────────────


async def test_tethered_shooting(lr: LuaPlugin) -> None:
    with pytest.raises(Exception, match="No tethered shooting session"):
        await use("capture_photo")
    await use("start_tethered_capture")
    assert (await use("get_tether_status"))["active"]
    taken = await use("capture_photo")
    assert [photo["local_id"] for photo in taken["photos"]] == [4]
    assert not (await use("stop_tethered_capture"))["active"]
