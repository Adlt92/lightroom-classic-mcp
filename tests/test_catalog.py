"""Reports, duplicates, keywords, notes, places, removal, publish services."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import LuaBridge, use
from lua_plugin import LuaPlugin

from lightroom_mcp_custom import gpx, runtime
from lightroom_mcp_custom.tools import sharing


def shoot(lr: LuaPlugin, number: int, time: str, **raw: object) -> None:
    fields = {"dateTimeOriginalISO8601": time, **raw}
    for key, value in fields.items():
        shown = f"'{value}'" if isinstance(value, str) else value
        lr.run(f"world.photos[{number}].raw.{key} = {shown}")


async def test_report(lr: LuaPlugin) -> None:
    shoot(lr, 1, "2025-05-01T10:00:00", rating=4, fileSize=2_000_000_000, focalLength=50.5)
    shoot(lr, 2, "2026-05-01T10:00:00", isoSpeedRating=1600)
    report = await use("catalog_report")
    assert report["photos"] == 3 and report["size_gb"] == 2
    assert report["by_year"] == {"2025": 1, "2026": 1, "unknown": 1}
    assert report["ratings"] == {"0": 2, "4": 1}
    assert report["iso"] == {"801-3200": 1}


async def test_duplicates(lr: LuaPlugin) -> None:
    for number in (1, 2):
        shoot(lr, number, "2026-05-01T10:00:00", fileSize=500)
    lr.run("world.addPhoto(4); world.photos[4].formatted.fileName = '3.JPG'")
    for number in (3, 4):
        shoot(lr, number, "2026-06-01T10:00:00", fileSize=number)
    found = await use("find_duplicates")
    assert [photo["local_id"] for photo in found["same_file"][0]] == [1, 2]
    assert [photo["local_id"] for photo in found["same_shot"][0]] == [3, 4]


async def test_missing_files(lr: LuaPlugin, tmp_path: Path) -> None:
    here = tmp_path / "a.dng"
    here.touch()
    lr.run(f"world.photos[1].raw.path = '{here.as_posix()}'")
    lr.run("world.photos[2].raw.path = '/Volumes/No Such Disk 42/b.dng'")
    found = await use("find_missing_files")
    assert [photo["local_id"] for photo in found["missing"]] == [3]
    assert found["offline"] == {str(Path("/Volumes/No Such Disk 42")): 1}


async def test_keywords(lr: LuaPlugin) -> None:
    await use("add_keywords", keywords=["Place > france", "Place > Spain"], local_ids=[1])
    # Letter case alone.
    changed = await use(
        "update_keyword", keyword="Place > france", new_name="France", synonyms=["FR"],
        include_on_export=False,
    )  # fmt: skip
    assert changed["name"] == "France" and changed["synonyms"] == ["FR"]
    assert changed["include_on_export"] is False
    assert (await use("get_keyword", keyword="place"))["children"] == ["France", "Spain"]
    with pytest.raises(Exception, match="already called"):
        await use("update_keyword", keyword="Place > Spain", new_name="France")
    with pytest.raises(Exception, match="No keyword"):
        await use("get_keyword", keyword="Place > Italy")


async def test_notes(lr: LuaPlugin) -> None:
    await use("set_private_notes", note="cover?", score=8.5, local_ids=[1, 2])
    await use("set_private_notes", note="", local_ids=[2])
    notes = (await use("get_private_notes", local_ids=[1, 2, 3]))["notes"]
    assert notes == [
        {"local_id": 1, "note": "cover?", "score": 8.5}, {"local_id": 2, "score": 8.5},
    ]  # fmt: skip


async def test_copying_metadata(lr: LuaPlugin) -> None:
    await use("set_photo_metadata", fields={"title": "Yeu"}, local_ids=[1])
    await use("add_keywords", keywords=["sea"], local_ids=[1])
    done = await use("copy_metadata", source_id=1, local_ids=[1, 2], include_keywords=True)
    assert done["copied"] == ["fields", "keywords"]
    assert lr.get("world.photos[2].raw.title") == "Yeu"
    with pytest.raises(Exception, match="nothing to copy"):
        await use("copy_metadata", source_id=3, local_ids=[2])


TRACK = """<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>
<trkpt lat="46.0" lon="-2.0"><ele>10</ele><time>2026-07-01T08:00:00Z</time></trkpt>
<trkpt lat="46.2" lon="-2.4"><ele>30</ele><time>2026-07-01T08:10:00.5Z</time></trkpt>
</trkseg></trk></gpx>"""


async def test_geotagging(lr: LuaPlugin, tmp_path: Path) -> None:
    track = tmp_path / "walk.gpx"
    track.write_text(TRACK)
    shoot(lr, 1, "2026-07-01T10:05:00")  # local time, two hours ahead
    shoot(lr, 2, "2026-07-01T14:00:00")
    asked = {"gpx_file": str(track), "camera_utc_offset_hours": 2, "local_ids": [1, 2, 3]}
    planned = await use("geotag_from_track", dry_run=True, **asked)
    assert planned["positions"]["1"] == {"latitude": 46.1, "longitude": -2.2, "altitude": 20.0}
    assert lr.get("world.photos[1].raw.gps") is None
    done = await use("geotag_from_track", **asked)
    assert done["updated"] == 1 and len(done["skipped"]) == 2
    assert lr.get("world.photos[1].raw.gps.latitude") == 46.1
    assert "already" in (await use("geotag_from_track", **asked))["skipped"][0]["reason"]


def test_tracks_are_read_safely(tmp_path: Path) -> None:
    bad = tmp_path / "bad.gpx"
    for content in ('<!DOCTYPE g [<!ENTITY a "b">]><gpx/>', "<gpx>", "<gpx/>"):
        bad.write_text(content)
        with pytest.raises(ValueError):
            gpx.read(bad)
    assert gpx.moment("2026-07-01T10:00:00+0200", 5) == gpx.moment("2026-07-01T08:00:00", 0)


async def test_removing_photos(lr: LuaPlugin) -> None:
    with pytest.raises(Exception, match="confirm"):
        await use("remove_from_catalog", local_ids=[2])
    lr.select(1)
    done = await use("remove_from_catalog", local_ids=[2], confirm=True)
    assert done["removed"] == 1
    assert [photo.localIdentifier for photo in lr.get("world.photos").values()] == [1, 3]


async def test_removing_stops_when_the_selection_is_wrong(lr: LuaPlugin) -> None:
    # As with a library filter that hides the photo.
    lr.run("function world.catalog:setSelectedPhotos() world.select(world.photos[3]) end")
    with pytest.raises(Exception, match="Nothing was removed"):
        await use("remove_from_catalog", local_ids=[2], confirm=True)
    assert lr.get("#world.photos") == 3


async def test_a_virtual_copy_is_not_removed_unseen(lr: LuaPlugin) -> None:
    lr.run("world.photos[1].raw.virtualCopies = { world.photos[2] }")
    with pytest.raises(Exception, match="virtual copy 2"):
        await use("remove_from_catalog", local_ids=[1], confirm=True)


async def test_collections_and_library(lr: LuaPlugin) -> None:
    lr.run("world.addCollection(5, 'Old')")
    lr.run("world.addCollection(6, 'Set', { isSet = true })")
    lr.run("world.addCollection(7, 'Smart', { smart = true })")
    done = await use("update_collection", collection_id=5, name="New", parent_id=6)
    assert (done["collection"]["name"], done["parent_id"]) == ("New", 6)
    await use("update_collection", collection_id=7, filters={"min_rating": 4})
    assert lr.get("world.collections[7].query[1].criteria") == "rating"
    for wrong in ({"filters": {"min_rating": 4}}, {}, {"parent_id": 5}):
        with pytest.raises(Exception):  # noqa: B017
            await use("update_collection", collection_id=5, **wrong)
    with pytest.raises(Exception, match="inside itself"):
        await use("update_collection", collection_id=6, parent_id=6)
    await use("show_in_library", collection_id=5, filters={"flag": "pick"})
    assert lr.get("world.filter[1].criteria") == "pick"
    await use("show_in_library", source="all", clear_filter=True)
    assert lr.get("world.catalog.sources[1]") == "ALL" and lr.get("#world.filter") == 0


async def test_imports(lr: LuaPlugin) -> None:
    lr.run("world.files = { ['/new/a.tif'] = 'file' }")
    with pytest.raises(Exception, match="No metadata preset"):
        await use("import_photos", paths=["/new/a.tif"], metadata_preset="None")
    await use(
        "import_photos", paths=["/new/a.tif"], metadata_preset="studio", stack_with=1,
        develop_preset_uuid="P1",
    )  # fmt: skip
    used = dict(lr.get("world.importedWith").items())
    assert used == {"stack": 1, "position": "above", "metadata": "META1", "develop": "P1"}
    assert (await use("list_metadata_presets"))["count"] == 1
    with pytest.raises(Exception, match="confirm"):
        await use("import_with_last_settings", path="/new/a.tif")
    assert (await use("build_smart_previews", local_ids=[1, 2]))["created"] == 2
    assert (await use("build_smart_previews", local_ids=[1], delete=True))["deleted"] == 1


async def test_windows_paths_use_backslashes(monkeypatch: pytest.MonkeyPatch) -> None:
    windows = LuaPlugin(photos=1, windows=True)
    monkeypatch.setattr(runtime, "bridge", LuaBridge(windows))
    windows.run(r"world.files = { ['C:\\new\\a.tif'] = 'file' }")
    made = await use("import_photos", paths=["C:/new/a.tif"])
    assert windows.get("world.photos[2].raw.path") == "C:\\new\\a.tif"
    assert [photo["path"] for photo in made["imported"]] == ["C:\\new\\a.tif"]
    windows.run(r"world.photos[1].raw.path = 'C:\\old\\1.dng'")
    assert (await use("find_photo_by_path", path="C:/old/1.dng"))["found"]


async def test_publishing(lr: LuaPlugin) -> None:
    made = await use("create_published_collection", service_id=60, name="Trip")
    await use("add_to_published_collection", collection_id=made["local_id"], local_ids=[1, 2])
    (service,) = (await use("list_publish_services"))["services"]
    assert service["collections"][0]["photo_count"] == 2
    with pytest.raises(Exception, match="confirm"):
        await use("publish_collection", collection_id=made["local_id"])
    assert lr.get("rawget(world, 'published')") is None
    assert (await use("publish_collection", collection_id=made["local_id"], confirm=True))["finished"]


async def test_spots(lr: LuaPlugin) -> None:
    assert (await use("set_retouch_spot_opacity", index=2, opacity=80, local_ids=[1]))["opacity"] == 80
    assert lr.get("world.spots[2].Opacity") == 0.8
    with pytest.raises(Exception, match="has 2 spots"):
        await use("set_retouch_spot_opacity", index=3, opacity=80, local_ids=[1])
    with pytest.raises(Exception, match="confirm"):
        await use("delete_retouch_spot", index=1, local_ids=[1])
    assert (await use("delete_retouch_spot", index=1, local_ids=[1], confirm=True))["spots_left"] == 1


async def test_modules_show_only_the_photos_asked(
    lr: LuaPlugin, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sharing, "_photoshop_missing", lambda: False)
    for ids in ([1, 2], [3]):
        done = await use("open_lightroom_module", module="print", local_ids=ids)
        assert done["collection"] == "MCP Output"
    assert lr.get("#world.catalog.sources[1].photos") == 1
    assert lr.get("world.module") == "print"
    await use("edit_in_photoshop", local_id=2)
    assert lr.get("world.photoshop") == 2


async def test_photoshop_must_be_there(lr: LuaPlugin, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sharing, "_photoshop_missing", lambda: True)
    with pytest.raises(Exception, match="not installed"):
        await use("edit_in_photoshop", local_id=1)


async def test_missing_files_are_found_in_their_new_folder(lr: LuaPlugin, tmp_path: Path) -> None:
    old, new = tmp_path / "2024", tmp_path / "Archive" / "2024"
    new.mkdir(parents=True)
    for number in (1, 2):
        (new / f"IMG_{number}.dng").write_bytes(b"x" * 10)
        lr.run(f"world.photos[{number}].raw.path = '{(old / f'IMG_{number}.dng').as_posix()}'")
    (tmp_path / "Archive" / "other").mkdir()
    lr.run(f"world.photos[3].raw.path = '{(old / 'gone.dng').as_posix()}'")
    found = await use("find_missing_files", search_folders=[str(tmp_path / "Archive")])
    where = {photo["local_id"]: photo.get("found_at") for photo in found["missing"]}
    assert where == {1: str(new / "IMG_1.dng"), 2: str(new / "IMG_2.dng"), 3: None}
    assert found["found_count"] == 2
    assert found["moved_folders"] == {str(old): str(new)}
    with pytest.raises(Exception, match="full path"):
        await use("find_missing_files", search_folders=["Archive"])
