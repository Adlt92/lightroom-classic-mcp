"""Runs the tools in the real Lightroom, on a throwaway catalog.

    LIGHTROOM_LIVE_CATALOG=/path/to/test.lrcat pytest tests/test_live.py -v

Lightroom must be open on that very catalog: with any other one, nothing runs. The tests
work on virtual copies that they make and remove again, so the photos of the catalog stay
as they are. LIGHTROOM_LIVE_AI=1 adds the AI tools, which take a few minutes. None of them
uses generative credits.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from conftest import shown, use
from PIL import Image

from lightroom_mcp_custom import runtime
from lightroom_mcp_custom.bridge import PINNED_CATALOG

CATALOG = os.getenv("LIGHTROOM_LIVE_CATALOG")
NAME = "MCP live test"

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not CATALOG, reason="set LIGHTROOM_LIVE_CATALOG to a throwaway catalog"),
    pytest.mark.asyncio(loop_scope="module"),
]
slow = pytest.mark.skipif(os.getenv("LIGHTROOM_LIVE_AI") != "1", reason="set LIGHTROOM_LIVE_AI=1")

PLUGIN = Path(__file__).parents[1] / "plugin" / "LightroomMCPCustom.lrplugin"


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def copies() -> AsyncIterator[dict[str, int]]:
    """Virtual copies of one raw file and one JPEG, under "raw" and "jpeg"."""
    opened = (await use("get_catalog_info"))["catalog"]
    if Path(opened).resolve() != Path(CATALOG or "").expanduser().resolve():
        pytest.exit(f"Lightroom has {opened} open, not {CATALOG}. Nothing was run.", returncode=3)
    sources: dict[str, int] = {}
    for kind, file_type in (("raw", "RAW"), ("jpeg", "JPG")):
        found = (await use("search_photos", file_type=file_type, limit=50))["photos"]
        here = [p for p in found if not p["is_virtual_copy"] and Path(p["path"]).exists()]
        if not here:
            pytest.exit(f"the catalog needs a {file_type} photo whose file is there", returncode=3)
        sources[kind] = here[0]["local_id"]
    before = (await use("get_catalog_info"))["photo_count"]
    made = await use("create_virtual_copy", local_ids=list(sources.values()), copy_name=NAME)
    by_source = {item["source_id"]: item["local_id"] for item in made["copies"]}
    ids = {kind: by_source[source] for kind, source in sources.items()}
    try:
        yield ids
    finally:
        await use("remove_from_catalog", local_ids=list(by_source.values()), confirm=True)
        assert (await use("get_catalog_info"))["photo_count"] == before
        await runtime.bridge.close()


@pytest.fixture
def raw(copies: dict[str, int]) -> int:
    return copies["raw"]


@pytest.fixture
def jpeg(copies: dict[str, int]) -> int:
    return copies["jpeg"]


async def settings(photo: int) -> dict[str, Any]:
    return (await runtime.call("develop.get_settings", {"local_ids": [photo]}))["settings"]


async def test_the_plugin_is_the_one_of_this_folder(raw: int) -> None:
    version = (await use("lightroom_status"))["plugin_version"]
    assert f'VERSION = "{version}"' in (PLUGIN / "Config.lua").read_text()


async def test_another_catalog_is_refused(raw: int) -> None:
    token = PINNED_CATALOG.set("/somewhere/else.lrcat")
    try:
        with pytest.raises(Exception, match="another catalog open"):
            await use("set_rating", rating=1, local_ids=[raw])
    finally:
        PINNED_CATALOG.reset(token)


async def test_previews(raw: int, jpeg: int) -> None:
    items = await shown("get_photo_previews", local_ids=[raw, jpeg])
    assert [item.type for item in items].count("image") == 2


@pytest.mark.parametrize(
    "wanted",
    [
        {"Exposure": 0.7, "Highlights": -30, "Clarity": 12, "Vibrance": 15},
        {"Glow": 25, "ReshapeAmount": 10},
        {"HDREditMode": 1, "HDRMaxValue": 2},
        {"LensProfileEnable": 1, "AutoLateralCA": 1},
        {"SplitToningShadowHue": 220, "ColorGradeMidtoneHue": 40, "ColorGradeMidtoneSat": 20},
    ],
    ids=["tone", "effects of 16.0", "HDR", "lens profile", "color grading"],
)
async def test_settings_are_kept(raw: int, wanted: dict[str, float]) -> None:
    done = await use("apply_develop_settings", settings=wanted, local_ids=[raw])
    assert not done["not_applied"] and not done["failures"]


async def test_curve_crop_and_profile(raw: int, jpeg: int) -> None:
    for photo in (raw, jpeg):
        await use("set_tone_curve", shape="medium_contrast", local_ids=[photo])
        crop = (await use("crop_photos", aspect="1:1", angle=2, local_ids=[photo]))["photos"][0]
        assert "not_applied" not in crop
        done = await use("set_profile", name="Artistic 01", amount=80, local_ids=[photo])
        assert "not_applied" not in done["photos"][0]
        assert (await settings(photo))["Look"]["Name"] == "Artistic 01"


PARTS = [
    {"type": "linear", "start": [0.5, 0], "end": [0.5, 0.5]},
    {"type": "radial", "center": [0.5, 0.5], "width": 0.5, "height": 0.5, "mode": "subtract"},
    {"type": "brush", "strokes": [{"points": [[0.2, 0.5], [0.8, 0.5]], "radius": 0.05}]},
    {"type": "luminance", "min": 60, "max": 100, "mode": "intersect"},
]


async def test_masks(raw: int, jpeg: int) -> None:
    mask = (
        await use(
            "create_mask", parts=PARTS, name=NAME, local_ids=[raw],
            settings={"Exposure": -0.5, "ColorGradeShadowHue": 220, "ColorGradeShadowSat": 30},
        )
    )["photos"][0]["mask"]  # fmt: skip
    assert mask["mask_id"] and len(mask["parts"]) == 4
    assert (await use("list_masks", local_ids=[raw]))["masks"] == [mask]
    changed = await use(
        "update_mask", mask_id=mask["mask_id"], settings={"Dehaze": 10}, amount=80, local_ids=[raw]
    )
    assert changed["mask"]["settings"]["Dehaze"] == 10 and changed["mask"]["amount"] == 80
    assert (await use("copy_masks", source_id=raw, local_ids=[jpeg]))["updated"] == 1
    # With the photo open in Develop, Lightroom writes masks another way.
    await use("invert_mask", mask_id=mask["mask_id"], local_ids=[raw])
    await use("create_mask", parts=PARTS[:1], settings={"Exposure": 1}, local_ids=[raw])
    for photo in (raw, jpeg):
        for left in (await use("list_masks", local_ids=[photo]))["masks"]:
            await use("delete_mask", mask_id=left["mask_id"], confirm=True, local_ids=[photo])
        assert (await use("list_masks", local_ids=[photo]))["count"] == 0


async def test_an_edit_session_goes_back(jpeg: int) -> None:
    await use("start_edit_session", local_ids=[jpeg])
    await use("apply_develop_settings", settings={"Exposure": 1.5, "Saturation": -60}, local_ids=[jpeg])
    await use("crop_photos", aspect="4:5", local_ids=[jpeg])
    await use("create_mask", parts=PARTS[:1], settings={"Exposure": -1}, local_ids=[jpeg])
    items = await shown("show_edit_session")
    assert items[0].type == "image" and "MaskGroupBasedCorrections" in items[1].text
    done = await use("end_edit_session", keep=False)
    assert done["photos"] == [{"local_id": jpeg, "restored": True}]


async def test_comparing_changes_nothing(jpeg: int) -> None:
    before = await settings(jpeg)
    variants = [{"settings": {"Exposure": 1}}, {"profile": "B&W 01"}]
    items = await shown("compare_edits", variants=variants, local_id=jpeg)
    assert "back as it was" in items[-1].text
    after = await settings(jpeg)
    assert {key for key in before if before[key] != after.get(key)} == set()


async def test_metadata(raw: int) -> None:
    await use("set_rating", rating=3, local_ids=[raw])
    await use("set_title", title="Été à Bourges", local_ids=[raw])
    await use("set_gps", latitude=47.08, longitude=2.4, local_ids=[raw])
    await use("set_private_notes", note="à revoir", score=7, local_ids=[raw])
    found = await use("get_photo_metadata", local_ids=[raw])
    assert found["photo"]["rating"] == 3 and found["fields"]["title"] == "Été à Bourges"
    assert found["gps"]["latitude"] == pytest.approx(47.08)
    assert (await use("get_private_notes", local_ids=[raw]))["notes"][0]["note"] == "à revoir"


async def test_collections(raw: int) -> None:
    made = [
        (await use("create_collection_set", name=NAME))["collection_set"]["local_id"],
        (await use("create_collection", name=f"{NAME} 1"))["collection"]["local_id"],
        (await use("create_smart_collection", name=f"{NAME} 2", filters={"min_rating": 5}))[
            "collection"
        ]["local_id"],
    ]
    try:
        group, plain, smart = made
        await use("update_collection", collection_id=plain, name=f"{NAME} 3", parent_id=group)
        await use("add_to_collection", collection_id=plain, local_ids=[raw])
        photos = (await use("get_collection_photos", collection_id=plain))["photos"]
        assert [photo["local_id"] for photo in photos] == [raw]
        await use("update_collection", collection_id=smart, filters={"min_rating": 1})
    finally:
        for number in reversed(made):
            await use("delete_collection", collection_id=number, confirm=True)


async def test_exports_run_as_a_job(raw: int, jpeg: int, tmp_path: Path) -> None:
    arguments = {"destination": str(tmp_path), "long_edge": 800, "local_ids": [raw, jpeg]}
    job = await use("start_job", tool="export_photos", arguments=arguments, photos_per_step=1)
    done = await use("get_job", job_id=job["job_id"], wait_seconds=50)
    assert done["state"] == "done" and done["result"]["exported_count"] == 2
    for file in done["result"]["exported_files"]:
        with Image.open(file["path"]) as image:
            assert max(image.size) == 800


async def test_a_book_as_a_job(raw: int, jpeg: int, tmp_path: Path) -> None:
    arguments = {"destination": str(tmp_path / "book.pdf"), "local_ids": [raw, jpeg]}
    job = await use("start_job", tool="create_photo_book", arguments=arguments)
    done = await use("get_job", job_id=job["job_id"], wait_seconds=50)
    assert done["state"] == "done" and Path(done["result"]["file"]).stat().st_size > 10_000


async def test_tethered_shooting_answers(raw: int) -> None:
    # No camera is needed for this, and none is triggered.
    if (await use("get_tether_status"))["active"]:
        pytest.skip("a tethered shooting session is open")
    with pytest.raises(Exception, match="No tethered shooting session"):
        await use("capture_photo")
    assert (await use("stop_tethered_capture"))["already"]


# ── AI ───────────────────────────────────────────────────────────


@slow
async def test_ai_mask(raw: int) -> None:
    done = await use(
        "create_mask", parts=[{"type": "subject"}, {"type": "background"}],
        settings={"Exposure": -0.5}, local_ids=[raw],
    )  # fmt: skip
    mask = done["photos"][0]["mask"]
    assert [part["state"] for part in mask["parts"]] == ["computed", "computed"]
    await use("delete_mask", mask_id=mask["mask_id"], confirm=True, local_ids=[raw])


@slow
@pytest.mark.parametrize("kind", ["denoise", "raw_details", "super_resolution"])
async def test_enhance(raw: int, kind: str) -> None:
    done = await use("enhance_photos", kind=kind, local_ids=[raw])
    assert done["failed"] == 0, done["results"]
    # The photo is locked while Lightroom computes: this write has to wait for it.
    for _ in range(12):
        try:
            changed = await use("apply_develop_settings", settings={"Exposure": 0.1}, local_ids=[raw])
            break
        except Exception as exc:  # noqa: BLE001
            assert "still computing AI edits" in str(exc)
            await asyncio.sleep(1)
    assert changed["updated"] == 1
    off = await use("enhance_photos", kind=kind, enabled=False, local_ids=[raw])
    assert off["failed"] == 0, off["results"]


# ── Added in 0.8.0 ───────────────────────────────────────────────


async def test_a_write_tells_how_it_ended(raw: int, monkeypatch: pytest.MonkeyPatch) -> None:
    from lightroom_mcp_custom import bridge

    known = uuid.UUID("00000000-0000-4000-8000-000000000080")
    monkeypatch.setattr(bridge.uuid, "uuid4", lambda: known)
    await use("set_rating", rating=2, local_ids=[raw])
    monkeypatch.undo()
    found = await use("get_write_result", request_id=str(known))
    assert found["state"] == "done", found
    missing = await use("get_write_result", request_id=str(uuid.uuid4()))
    assert missing["state"] == "unknown"


async def test_upright_guides(raw: int) -> None:
    await use("set_upright", mode="off", local_ids=[raw])
    guides = [[[0.2, 0.1], [0.22, 0.9]], [[0.8, 0.1], [0.77, 0.9]]]
    done = await use("set_upright_guides", guides=guides, local_id=raw)
    assert done["status"] == "applied", done
    kept = await settings(raw)
    assert kept["PerspectiveUpright"] == 5 and kept.get("UprightTransform_5")
    again = await use("set_upright_guides", guides=guides, local_id=raw)
    assert again["status"] == "unchanged"
    await use("set_upright", mode="off", local_ids=[raw])


async def test_masks_out_of_sight(jpeg: int) -> None:
    empty = (await use("create_collection", name=f"{NAME} empty"))["collection"]["local_id"]
    try:
        await use("show_in_library", collection_id=empty)
        await asyncio.sleep(1)
        done = await use("create_mask", parts=PARTS[:1], settings={"Exposure": 1}, local_ids=[jpeg])
        mask = done["photos"][0]["mask"]["mask_id"]
        assert mask
        await use("delete_mask", mask_id=mask, confirm=True, local_ids=[jpeg])
    finally:
        await use("show_in_library", source="all")
        await use("delete_collection", collection_id=empty, confirm=True)


async def test_flaws_and_look_alikes(raw: int, jpeg: int) -> None:
    items = await shown("find_dust_spots", local_id=jpeg)
    assert items[0].type == "text" and "spots" in items[0].text
    tilt = await use("measure_tilt", local_id=raw)
    assert tilt["horizon_degrees"] is None or -10 <= tilt["horizon_degrees"] <= 10
    alike = await use("find_look_alikes", local_ids=[raw, jpeg])
    assert "groups" in alike


async def test_screens_answer(raw: int, jpeg: int) -> None:
    board = await use("show_culling_board", local_ids=[raw, jpeg])
    assert {photo["local_id"] for photo in board["photos"]} == {raw, jpeg}
    pictures = await use("get_screen_pictures", local_ids=[raw, jpeg])
    assert set(pictures["pictures"]) == {str(raw), str(jpeg)}
    check = await use("show_batch_check", local_ids=[raw, jpeg])
    assert check["checked"] == 2
    await use("save_culling_choices", choices=[{"local_id": raw, "rating": 4, "flag": "picked"}])
    found = await use("get_photo_metadata", local_ids=[raw])
    assert found["photo"]["rating"] == 4
