"""Crop, profiles, matching, comparing, preset files, usual values."""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any

import pytest
from conftest import plain, shown, use
from lua_plugin import LuaPlugin
from PIL import Image

from lightroom_mcp_custom import geometry, masks, matching, xmp
from lightroom_mcp_custom.tools import look


async def test_crop(lr: LuaPlugin) -> None:
    done = await use("crop_photos", aspect="1:1", local_ids=[1])
    crop = done["photos"][0]["crop"]
    # 6000 x 4000: a square is two thirds of the width.
    assert crop["CropRight"] - crop["CropLeft"] == pytest.approx(2 / 3, abs=0.001)
    assert (crop["CropTop"], crop["CropBottom"]) == pytest.approx((0, 1))
    assert "not_applied" not in done["photos"][0]
    await use("crop_photos", reset=True, local_ids=[1])
    assert lr.get("world.photos[1].settings.CropRight") == 1
    with pytest.raises(Exception, match="aspect must look like"):
        await use("crop_photos", aspect="wide", local_ids=[1])


@pytest.mark.parametrize("orientation", sorted(masks._ORIENTATIONS))
@pytest.mark.parametrize("angle", [-30, -3, 0, 8, 45])
def test_crops_stay_inside_with_the_right_shape(orientation: str, angle: float) -> None:
    frame = masks.Frame(6000, 4000, orientation)
    for aspect, ratio in (("4:5", 0.8), ("16:9", 16 / 9), ("original", None)):
        made = geometry.crop(frame, aspect=aspect, angle=angle, center=(0.9, 0.1), zoom=1.3)
        corners = (made["CropLeft"], made["CropTop"], made["CropRight"], made["CropBottom"])
        cut = masks.Frame(6000, 4000, orientation, corners, made["CropAngle"])
        if ratio:
            assert cut.shown[0] / cut.shown[1] == pytest.approx(ratio, rel=0.002)
        for x in (0, 1):
            for y in (0, 1):
                assert all(-0.001 <= value <= 1.001 for value in cut.stored(x, y))


async def test_upright(lr: LuaPlugin) -> None:
    await use("set_upright", mode="vertical", local_ids=[1, 2])
    assert lr.get("world.photos[2].settings.PerspectiveUpright") == 4


_PROFILE = """<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF
 xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description
 xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" crs:PresetType="Look" crs:UUID="AB1"
 crs:SupportsAmount="%s" crs:SupportsOutputReferred="False" crs:ConvertToGrayscale="True"
 crs:CameraProfile="Adobe Standard"><crs:Name><rdf:Alt><rdf:li xml:lang="x-default">%s</rdf:li>
 </rdf:Alt></crs:Name><crs:Group><rdf:Alt><rdf:li xml:lang="x-default">B&amp;W</rdf:li></rdf:Alt>
 </crs:Group></rdf:Description></rdf:RDF></x:xmpmeta>"""


@pytest.fixture
def profiles(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    (tmp_path / "a.xmp").write_text(_PROFILE % ("True", "Mono 1"))
    (tmp_path / "b.xmp").write_text(_PROFILE % ("False", "Fixed"))
    (tmp_path / "bad.xmp").write_text('<!DOCTYPE x [<!ENTITY a "b">]><x/>')
    monkeypatch.setattr(xmp, "_profile_folders", lambda: [tmp_path])
    xmp.profiles.cache_clear()
    yield
    xmp.profiles.cache_clear()


async def test_profiles(lr: LuaPlugin, profiles: None) -> None:
    listed = await use("list_profiles", query="mono")
    assert [item["name"] for item in listed["profiles"]] == ["Mono 1"]
    await use("set_profile", name="mono 1", amount=150, local_ids=[1])
    assert lr.get("world.photos[1].settings.Look.Amount") == 1.5
    assert lr.get("world.photos[1].settings.Look.Parameters.ConvertToGrayscale") is True
    with pytest.raises(Exception, match="cannot change"):
        await use("set_profile", name="Fixed", amount=50, local_ids=[1])
    with pytest.raises(Exception, match="list_profiles"):
        await use("set_profile", name="Nope", local_ids=[1])


async def test_point_colors(lr: LuaPlugin) -> None:
    lr.run("world.photos[1].settings.PointColors = {{SrcHue = 2, HueShift = 0.1, Variance = 0}}")
    colors = (await use("list_point_colors", local_ids=[1]))["point_colors"]
    assert colors == [{"index": 1, "hue": 120, "hue_shift": 0.1, "variance": 0}]
    await use("change_point_color", index=1, hue_shift=-0.4, local_ids=[1])
    assert lr.get("world.photos[1].settings.PointColors[1].HueShift") == -0.4
    assert lr.get("world.photos[1].settings.PointColors[1].SrcHue") == 2
    await use("change_point_color", index=1, remove=True, local_ids=[1])
    assert (await use("list_point_colors", local_ids=[1]))["point_colors"] == []


def render(settings: dict[str, Any]) -> bytes:
    """Draw what Lightroom would show: a warm grey that follows the sliders."""
    light = 0.12 * 2 ** (0.9 * settings["Exposure2012"])
    warm = 2 ** (0.5 * 0.01 * (1e6 / 5200 - 1e6 / settings["Temperature"]))
    green = 2 ** (-0.006 * (settings["Tint"] - 18))
    linear = (light * warm, light * green, light / warm)
    return plain(tuple(round(255 * min(1, max(0, v)) ** (1 / 2.2)) for v in linear))


@pytest.fixture
def eyes(lr: LuaPlugin, monkeypatch: pytest.MonkeyPatch) -> None:
    async def preview(local_id: int, size: int = 700, *, stale: bytes | None = None) -> bytes:
        return render(await look._settings(local_id))

    monkeypatch.setattr(look, "preview", preview)


async def test_matching_finds_the_sliders_of_the_reference(lr: LuaPlugin, eyes: None) -> None:
    lr.run("local s = world.photos[1].settings; s.Exposure2012, s.Temperature, s.Tint = 1, 6500, 30")
    done = await use(
        "match_photos", local_ids=[1, 2], reference_id=1, white_balance=True, passes=5
    )
    assert done["updated"] == 1
    assert lr.get("world.photos[2].settings.Exposure2012") == pytest.approx(1, abs=0.1)
    assert lr.get("world.photos[2].settings.Temperature") == pytest.approx(6500, abs=300)
    assert lr.get("world.photos[2].settings.Tint") == pytest.approx(30, abs=7)


async def test_matching_leaves_the_balance_of_black_and_white(lr: LuaPlugin, eyes: None) -> None:
    lr.run("world.photos[1].settings.Temperature = 3500")
    lr.run("world.photos[2].settings.ConvertToGrayscale = true")
    done = await use("match_photos", local_ids=[2], reference_id=1, white_balance=True)
    assert "Temperature" not in done["photos"][0]["settings"]


async def test_matching_a_series_goes_to_its_middle(lr: LuaPlugin, eyes: None) -> None:
    for number, value in enumerate((-1, 0.5, 0.6), start=1):
        lr.run(f"world.photos[{number}].settings.Exposure2012 = {value}")
    await use("match_photos", local_ids=[1, 2, 3])
    assert lr.get("world.photos[1].settings.Exposure2012") == pytest.approx(0.5, abs=0.1)
    with pytest.raises(Exception, match="two photos"):
        await use("match_photos", local_ids=[1])


def render_contrast(settings: dict[str, Any]) -> bytes:
    """Two halves whose gap follows Contrast, tinted as much as Saturation says."""
    gap = 30 * 2 ** (0.006 * float(settings.get("Contrast2012") or 0))
    tint = 20 * 2 ** (0.012 * float(settings.get("Saturation") or 0))
    picture = Image.new("RGB", (200, 100))
    for left, grey in ((0, 128 - gap), (100, 128 + gap)):
        color = tuple(round(min(255, max(0, v))) for v in (grey + tint, grey, grey - tint))
        picture.paste(color, (left, 0, left + 100, 100))
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


async def test_matching_contrast_and_saturation(
    lr: LuaPlugin, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def preview(local_id: int, size: int = 700, *, stale: bytes | None = None) -> bytes:
        return render_contrast(await look._settings(local_id))

    monkeypatch.setattr(look, "preview", preview)
    lr.run("local s = world.photos[1].settings; s.Contrast2012, s.Saturation = 40, -30")
    done = await use(
        "match_photos", local_ids=[2], reference_id=1, exposure=False, contrast=True,
        saturation=True, passes=5,
    )  # fmt: skip
    photo = done["photos"][0]
    assert abs(photo["contrast_gap"]["after"]) < 0.06 < abs(photo["contrast_gap"]["before"])
    assert abs(photo["saturation_gap"]["after"]) < 0.06
    assert lr.get("world.photos[2].settings.Contrast2012") == pytest.approx(40, abs=8)
    assert lr.get("world.photos[2].settings.Saturation") == pytest.approx(-30, abs=8)
    assert "Exposure" not in photo["settings"]


async def test_comparing_puts_the_photo_back(
    lr: LuaPlugin, eyes: None, profiles: None
) -> None:
    content = await shown(
        "compare_edits",
        local_id=1,
        variants=[
            {"label": "Bright", "settings": {"Exposure": 1}},
            {"profile": "Mono 1"},
            {"label": "Gone", "preset_uuid": "nope"},
        ],
    )
    with Image.open(io.BytesIO(base64.b64decode(content[0].data))) as sheet:
        assert sheet.width > 900  # the photo as it is, and the two that worked
    assert content[1].text.startswith("Gone:")
    assert "back as it was" in content[-1].text
    assert lr.get("world.photos[1].settings.Exposure2012") == 0
    assert lr.get("world.photos[1].settings.Look.Name") == "Adobe Color"
    assert not lr.get("world.photos[1].settings.ConvertToGrayscale")


async def test_preset_files(lr: LuaPlugin, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    folder = tmp_path / "Settings"
    monkeypatch.setattr(xmp, "presets_folder", lambda: folder)
    lr.run("world.photos[1].settings.Exposure2012 = 0.35")
    lr.run("world.photos[1].settings.ToneCurvePV2012 = {0, 10, 255, 245}")
    made = await use("create_preset_file", name="Été & <soir>", local_id=1)
    found = xmp.read(Path(made["file"]))
    assert found["about"]["Name"] == "Été & <soir>" and found["about"]["UUID"]
    # Lightroom gives the preset another UUID: this one would not work.
    assert "uuid" not in made
    assert found["settings"]["Exposure2012"] == 0.35
    assert "CropLeft" not in found["settings"] and "Temperature" not in found["settings"]
    assert "0, 10" in Path(made["file"]).read_text()
    again = await use("install_preset_files", paths=[made["file"], str(tmp_path / "no.xmp")])
    assert not again["installed"] and len(again["failures"]) == 2
    copy = tmp_path / "other.xmp"
    copy.write_text(Path(made["file"]).read_text().replace("0.35", "0.5"))
    assert (await use("install_preset_files", paths=[str(copy)]))["restart_needed"]


async def test_style_is_learnt_by_camera(lr: LuaPlugin) -> None:
    for number in range(4, 9):
        lr.run(f"world.addPhoto({number}, {{ camera = 'A7' }})")
        lr.run(f"world.photos[{number}].settings.Shadows2012 = {number * 10}")
        lr.run(f"world.photos[{number}].raw.isoSpeedRating = 800")
    found = await use("analyze_editing_style", local_ids=list(range(1, 9)))
    assert found["by_camera"]["A7"]["Shadows"]["median"] == 60
    assert found["by_iso"]["up to ISO 1600"]["photos"] == 5
    assert (await use("analyze_editing_style", filters={"min_rating": 3}))["photos"] == 8


async def test_ready_curves(lr: LuaPlugin) -> None:
    await use("set_tone_curve", shape="matte", local_ids=[1])
    assert lr.get("world.photos[1].settings.ToneCurvePV2012[2]") == 28
    for wrong in ({}, {"shape": "wavy"}, {"shape": "matte", "points": [[0, 0], [255, 255]]}):
        with pytest.raises(Exception, match="shape"):
            await use("set_tone_curve", local_ids=[1], **wrong)


def test_tone_is_in_stops() -> None:
    dark, light = matching.tone(plain((60, 60, 60))), matching.tone(plain((84, 84, 84)))
    assert light.light - dark.light == pytest.approx(1, abs=0.08)
    assert matching.tone(plain((120, 100, 80))).warmth > 0.5


UPRIGHT_KEYS = (
    "PerspectiveUpright = 0, UprightFourSegmentsCount = 0, UprightTransform_5 = '', "
    "UprightFourSegments_0 = '', UprightFourSegments_1 = '', UprightFourSegments_2 = '', "
    "UprightFourSegments_3 = '', PerspectiveVertical = 12, CropConstrainToWarp = 0"
)


async def test_upright_guides(lr: LuaPlugin) -> None:
    lr.run(f"for k, v in pairs({{ {UPRIGHT_KEYS} }}) do world.photos[1].settings[k] = v end")
    lr.run("world.photos[1].settings.orientation = 'BC'")
    guides = [[[0.1, 0.1], [0.1, 0.9]], [[0.9, 0.1], [0.9, 0.9]]]
    done = await use("set_upright_guides", guides=guides, local_id=1)
    assert done["status"] == "applied" and done["guide_count"] == 2
    settings = dict(lr.get("world.photos[1].settings").items())
    assert settings["PerspectiveUpright"] == 5 and settings["UprightFourSegmentsCount"] == 2
    # Turned a quarter: a line of the picture as shown runs across the stored file.
    first = [float(value) for value in settings["UprightFourSegments_0"].split(",")]
    assert first == pytest.approx([0.1, 0.9, 0.9, 0.9])
    assert settings["UprightTransform_5"].startswith("matrix of")
    assert settings["CropConstrainToWarp"] == 1
    again = await use("set_upright_guides", guides=guides, local_id=1)
    assert again["status"] == "unchanged"


async def test_upright_guides_put_back_what_was_there(lr: LuaPlugin) -> None:
    lr.run(f"for k, v in pairs({{ {UPRIGHT_KEYS} }}) do world.photos[1].settings[k] = v end")
    lr.run("world.photos[1].settings.PerspectiveUpright = 3; world.noUprightCompute = true")
    guides = [[[0.1, 0.1], [0.1, 0.9]], [[0.9, 0.1], [0.9, 0.9]]]
    with pytest.raises(Exception, match="put back"):
        await use("set_upright_guides", guides=guides, local_id=1)
    assert lr.get("world.photos[1].settings.PerspectiveUpright") == 3
    assert lr.get("world.photos[1].settings.UprightFourSegmentsCount") == 0
    assert lr.get("world.photos[1].settings.PerspectiveVertical") == 12
    with pytest.raises(Exception, match="too short"):
        await use("set_upright_guides", guides=[[[0.1, 0.1], [0.1, 0.11]]] * 2, local_id=1)
