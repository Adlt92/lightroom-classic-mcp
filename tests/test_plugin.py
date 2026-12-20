from __future__ import annotations

import json

import pytest
from lua_plugin import LuaPlugin

from lightroom_mcp_custom.bridge import READ_COMMANDS


@pytest.fixture
def lr() -> LuaPlugin:
    return LuaPlugin(photos=3)


# ── Which photos a command touches ──────────────────────────────────


def test_write_without_selection_touches_nothing(lr: LuaPlugin) -> None:
    assert "No photo is selected" in lr.error("metadata.set_rating", {"rating": 1})
    assert lr.get("world.photos[1].raw.rating") is None


def test_write_uses_the_selection(lr: LuaPlugin) -> None:
    lr.select(1, 3)
    assert lr.call("metadata.set_rating", {"rating": 4})["updated_ids"] == [1, 3]
    assert lr.get("world.photos[2].raw.rating") is None


def test_empty_ids_do_not_fall_back_to_the_selection(lr: LuaPlugin) -> None:
    lr.select(1)
    assert "local_ids is empty" in lr.error("metadata.set_rating", {"rating": 1, "local_ids": []})
    assert lr.get("world.photos[1].raw.rating") is None


def test_unknown_ids_are_reported(lr: LuaPlugin) -> None:
    result = lr.call("metadata.set_rating", {"rating": 2, "local_ids": [2, 99, 2]})
    assert (result["updated_ids"], result["missing_ids"]) == ([2], [99])
    assert "None of the local_ids" in lr.error("metadata.set_rating", {"rating": 2, "local_ids": [99]})


def test_selected_photos_is_empty_without_selection(lr: LuaPlugin) -> None:
    assert lr.call("catalog.get_selected_photos")["total_selected"] == 0


def test_busy_catalog_is_an_error(lr: LuaPlugin) -> None:
    lr.select(1)
    lr.run("world.busy = true")
    assert "Nothing was changed" in lr.error("metadata.rotate_left")


# ── Catalog guard ───────────────────────────────────────────────────


def test_write_by_id_is_refused_after_a_catalog_switch(lr: LuaPlugin) -> None:
    lr.run('world.catalog.path = "/catalogs/2025.lrcat"')
    reply = lr.raw("metadata.set_rating", {"rating": 1, "local_ids": [1]})
    assert reply["error"]["code"] == "CATALOG_CHANGED"
    assert lr.get("world.photos[1].raw.rating") is None


def test_write_by_id_needs_a_read_first(lr: LuaPlugin) -> None:
    reply = lr.raw("metadata.set_rating", {"rating": 1, "local_ids": [1]}, expected_catalog=None)
    assert reply["error"]["code"] == "CATALOG_CHANGED"


def test_selection_write_and_reads_ignore_the_catalog_guard(lr: LuaPlugin) -> None:
    lr.run('world.catalog.path = "/catalogs/2025.lrcat"')
    lr.select(1)
    assert lr.raw("metadata.set_rating", {"rating": 1})["success"]
    reply = lr.raw("develop.get_settings", {"local_ids": [1]})
    assert reply["success"] and reply["catalog"] == "/catalogs/2025.lrcat"


def test_read_commands_match_the_server_list(lr: LuaPlugin) -> None:
    listed = lr.call("system.list_commands")
    assert set(listed["commands"]) - set(listed["writes"]) == set(READ_COMMANDS)


# ── Develop settings ────────────────────────────────────────────────


def test_plain_names_reach_the_current_sliders(lr: LuaPlugin) -> None:
    lr.select(1)
    result = lr.call(
        "develop.apply_settings",
        {"settings": {"Exposure": 0.5, "Contrast": 12, "EnableProfileCorrections": True}},
    )
    assert result["updated"] == 1 and result["not_applied"] == []
    settings = "world.photos[1].settings."
    assert lr.get(settings + "Exposure2012") == 0.5
    assert lr.get(settings + "Exposure") == 0
    assert lr.get(settings + "Contrast2012") == 12
    assert lr.get(settings + "LensProfileEnable") == 1


def test_old_process_version_keeps_its_own_sliders(lr: LuaPlugin) -> None:
    lr.run('world.photos[1].settings.ProcessVersion = "5.7"')
    lr.select(1)
    lr.call("develop.apply_settings", {"settings": {"Exposure": 0.5}})
    assert lr.get("world.photos[1].settings.Exposure") == 0.5
    assert lr.get("world.photos[1].settings.Exposure2012") == 0


def test_ignored_setting_is_reported(lr: LuaPlugin) -> None:
    lr.select(1)
    result = lr.call("develop.apply_settings", {"settings": {"Exposure": 1, "Nonsense": 5}})
    assert result["updated"] == 0
    assert result["not_applied"][0]["not_applied"][0]["parameter"] == "Nonsense"
    assert "Lightroom kept none" in lr.error("develop.apply_settings", {"settings": {"Nonsense": 5}})


def test_an_emptied_setting_is_gone(lr: LuaPlugin) -> None:
    lr.run("world.photos[1].applyDevelopSettings = function(self) self.settings.Look = nil end")
    done = lr.call("develop.apply_settings", {"local_ids": [1], "settings": {"Look": []}})
    assert done["not_applied"] == []


def test_temperature_switches_the_balance_to_custom(lr: LuaPlugin) -> None:
    lr.select(1)
    lr.call("develop.apply_settings", {"settings": {"Temperature": 6000}})
    assert lr.get("world.photos[1].settings.WhiteBalance") == "Custom"
    assert lr.get("world.photos[1].settings.Tint") == 18


def test_balance_of_a_jpeg_uses_its_own_keys(lr: LuaPlugin) -> None:
    lr.run('world.addPhoto(4, { format = "JPG" })')
    result = lr.call("develop.apply_settings", {"settings": {"Temperature": 20}, "local_ids": [4]})
    assert result["not_applied"] == []
    assert lr.get("world.photos[4].settings.IncrementalTemperature") == 20
    assert lr.get("world.photos[4].settings.Temperature") is None
    kelvin = lr.call("develop.apply_settings", {"settings": {"Temperature": 5000}, "local_ids": [1, 4]})
    assert kelvin["updated_ids"] == [1]
    assert "not a raw file" in kelvin["failures"][0]["error"]


def test_black_and_white_changes_the_profile_of_a_raw(lr: LuaPlugin) -> None:
    lr.run('world.addPhoto(4, { format = "JPG" })')
    look = "world.photos[1].settings.Look.Name"
    lr.call("develop.apply_settings", {"settings": {"ConvertToGrayscale": True}, "local_ids": [1, 4]})
    assert lr.get(look) == "Adobe Monochrome"
    assert lr.get("world.photos[4].settings.Look") is None
    lr.call("develop.apply_settings", {"settings": {"ConvertToGrayscale": False}, "local_ids": [1]})
    assert lr.get(look) == "Adobe Color"


def test_copy_from_raw_to_jpeg_leaves_profile_and_balance(lr: LuaPlugin) -> None:
    lr.run('world.addPhoto(4, { format = "JPG" }); local s = world.photos[1].settings; s.WhiteBalance = "Custom"; s.Glow = 5')
    lr.call("develop.copy_settings", {"source_id": 1, "local_ids": [4]})
    assert lr.get("world.photos[4].settings.Glow") == 5
    assert lr.get("world.photos[4].settings.IncrementalTemperature") == 0
    assert lr.get("world.photos[4].settings.WhiteBalance") == "As Shot"


def test_photo_open_in_develop_still_gets_a_preview(lr: LuaPlugin) -> None:
    lr.select(1)
    lr.run('world.module = "develop"')
    assert "data" in lr.call("catalog.get_previews", {"local_ids": [1]})["previews"][0]
    assert lr.get("world.module") == "develop"


def test_new_mask_starts_clean_and_is_selected_by_id(lr: LuaPlugin) -> None:
    lr.select(1)
    made = lr.call("masks.create_ai_mask", {"mask_type": "subject"})
    assert made["cleared_sliders"] == {"local_Highlights": -63}
    assert lr.get("world.values.local_Highlights") == 0
    lr.run("world.selectedMask = nil; world.tool = nil")
    assert lr.call("masks.select_mask", {"mask_id": made["mask"]["mask_id"]})["selected"]


def test_a_photo_without_label_says_none(lr: LuaPlugin) -> None:
    lr.run('world.photos[1].raw.colorNameForLabel = "gray"; world.photos[1].raw.dateTimeOriginalISO8601 = "2026-02-08T11:44:29"')
    photo = lr.call("metadata.get_fields", {"local_ids": [1]})["photo"]
    assert (photo["label"], photo["capture_time"]) == ("none", "2026-02-08T11:44:29")
    assert lr.call("metadata.set_label", {"label": "none", "local_ids": [1]})["updated"] == 1


def test_one_locked_photo_does_not_hide_the_others(lr: LuaPlugin) -> None:
    lr.run("world.photos[2].locked = true")
    result = lr.call("develop.apply_settings", {"settings": {"Glow": 20}, "local_ids": [1, 2]})
    assert result["updated_ids"] == [1]
    assert result["failures"][0]["local_id"] == 2


def test_copy_settings_leaves_crop_and_as_shot_balance(lr: LuaPlugin) -> None:
    lr.run("local s = world.photos[1].settings; s.Exposure2012 = 1; s.CropLeft = 0.2; s.Temperature = 4000")
    result = lr.call("develop.copy_settings", {"source_id": 1, "local_ids": [1, 2]})
    assert result["updated_ids"] == [2]
    settings = "world.photos[2].settings."
    assert lr.get(settings + "Exposure2012") == 1
    assert lr.get(settings + "CropLeft") == 0
    assert lr.get(settings + "Temperature") == 5200


def test_copy_only_the_named_settings(lr: LuaPlugin) -> None:
    lr.run("local s = world.photos[1].settings; s.Exposure2012 = 1; s.Glow = 30")
    lr.call("develop.copy_settings", {"source_id": 1, "local_ids": [2], "parameters": ["Exposure"]})
    assert lr.get("world.photos[2].settings.Exposure2012") == 1
    assert lr.get("world.photos[2].settings.Glow") == 0


def test_parameters_are_listed_from_the_photo(lr: LuaPlugin) -> None:
    lr.select(1)
    assert "Glow" in lr.call("develop.list_params")["parameters"]


def test_auto_tone_runs_on_each_photo_and_restores_the_view(lr: LuaPlugin) -> None:
    lr.select(3)
    result = lr.call("develop.auto_tone", {"local_ids": [1, 2]})
    assert result["succeeded"] == 2
    assert lr.get("world.photos[2].settings.Exposure2012") == 0.7
    assert lr.get("world.photos[3].settings.Exposure2012") == 0
    assert lr.get("world.module") == "library"
    assert lr.get("world.active.localIdentifier") == 3


def test_destructive_commands_need_confirmation(lr: LuaPlugin) -> None:
    lr.select(1)
    lr.run('world.photos[1].snapshots = {{snapshotID="S1", name="a"}}; world.addCollection(7, "Album")')
    lr.run("world.photos[1].settings.Exposure2012 = 2")
    for command, params in (
        ("develop.reset_current_photo", {}),
        ("develop.delete_snapshot", {"snapshot_id": "S1"}),
        ("catalog.delete_collection", {"collection_id": 7}),
        ("masks.delete", {"mask_id": "M1"}),
    ):
        assert "confirm=true" in lr.error(command, params)
    assert lr.get("world.photos[1].wasReset") is None
    assert lr.get("world.collections[7].deleted") is None
    # The first reset is lost, as in Lightroom, and tried again.
    assert lr.call("develop.reset_current_photo", {"confirm": True})["reset"]
    assert lr.get("world.photos[1].settings.Exposure2012") == 0
    assert lr.call("develop.reset_current_photo", {"confirm": True})["reset"] is False
    assert lr.call("develop.delete_snapshot", {"snapshot_id": "S1", "confirm": True})["deleted"]
    assert lr.call("catalog.delete_collection", {"collection_id": 7, "confirm": True})["deleted"]


# ── Metadata ────────────────────────────────────────────────────────


def test_rating_zero_clears_the_stars(lr: LuaPlugin) -> None:
    lr.select(1)
    lr.call("metadata.set_rating", {"rating": 3})
    assert lr.call("metadata.set_rating", {"rating": 0})["updated"] == 1
    assert lr.get("world.photos[1].raw.rating") is None


def test_nested_keywords_are_removed(lr: LuaPlugin) -> None:
    lr.select(1)
    lr.call("metadata.add_keywords", {"keywords": ["Lieux > France > Lille", "mer"]})
    assert lr.call("metadata.get_fields")["keywords"] == ["Lieux > France > Lille", "mer"]
    result = lr.call("metadata.remove_keywords", {"keywords": ["lille", "absent"]})
    assert (result["removed"], result["not_found"]) == (1, ["absent"])
    assert lr.call("metadata.list_keywords", {"filter": "fra"})["total"] == 2


def test_rejected_field_is_an_error(lr: LuaPlugin) -> None:
    lr.select(1)
    lr.run("world.rejected = {city = true}")
    assert "Unknown key: city" in lr.error("metadata.set_fields", {"fields": {"city": "Lille"}})


def test_alt_text(lr: LuaPlugin) -> None:
    lr.select(1)
    lr.call("metadata.set_fields", {"fields": {"alt_text": "Une plage", "city": "Lille"}})
    assert lr.call("metadata.get_fields")["fields"] == {"alt_text": "Une plage", "city": "Lille"}


def test_gps(lr: LuaPlugin) -> None:
    lr.select(1)
    assert lr.call("metadata.set_gps", {"latitude": 50.6, "longitude": 3.06})["updated"] == 1
    assert lr.call("metadata.set_gps", {"clear": True})["updated"] == 1
    assert "latitude" in lr.error("metadata.set_gps", {"latitude": 99, "longitude": 3})


# ── Catalog ─────────────────────────────────────────────────────────


def test_virtual_copies_make_one_copy_per_photo(lr: LuaPlugin) -> None:
    lr.select(3)
    result = lr.call("catalog.create_virtual_copy", {"local_ids": [1, 2], "copy_name": "noir"})
    assert result["created"] == 2
    assert [copy["source_id"] for copy in result["copies"]] == [1, 2]
    assert lr.get("world.active.localIdentifier") == 3


def test_smart_collections_refuse_photos(lr: LuaPlugin) -> None:
    lr.select(1)
    lr.run('world.addCollection(7, "Album"); world.addCollection(8, "Auto", {smart=true})')
    assert lr.call("catalog.add_to_collection", {"collection_id": 7})["added"] == 1
    assert "smart collection" in lr.error("catalog.add_to_collection", {"collection_id": 8})


def test_search_builds_a_query(lr: LuaPlugin) -> None:
    result = lr.call("catalog.search", {"min_rating": 3, "start_date": "2026-01-01", "limit": 2})
    assert (result["total"], result["returned"], result["has_more"]) == (3, 2, True)
    assert lr.get("world.lastQuery[1].operation") == ">="
    assert lr.get("world.lastQuery[2].value") == "2025-12-31"
    assert "real date" in lr.error("catalog.search", {"start_date": "2026-02-31"})
    assert "at least one filter" in lr.error("catalog.search")


def test_import_skips_known_and_missing_files(lr: LuaPlugin) -> None:
    lr.run('world.files = {["/new/a.jpg"] = "file"}')
    result = lr.call(
        "catalog.import_photos", {"paths": ["/new/a.jpg", "/photos/1.dng", "/new/none.jpg"]}
    )
    assert [item["path"] for item in result["imported"]] == ["/new/a.jpg"]
    assert result["already_in_catalog"][0]["local_id"] == 1
    assert result["failures"][0]["error"] == "file not found"


def test_previews(lr: LuaPlugin) -> None:
    lr.run("world.photos[2].noPreview = true")
    previews = lr.call("catalog.get_previews", {"local_ids": [1, 2], "size": 300})["previews"]
    assert previews[0]["data"] == "b64:JPEG300"
    assert "offline" in previews[1]["error"]


# ── Export ──────────────────────────────────────────────────────────


def test_export_renames_by_default(lr: LuaPlugin) -> None:
    lr.select(1)
    result = lr.call("catalog.export_photos", {"destination": "/out", "long_edge": 2048})
    assert result["exported_count"] == 1
    settings = "world.export.exportSettings."
    assert lr.get(settings + "LR_collisionHandling") == "rename"
    assert lr.get(settings + "LR_size_maxWidth") == 2048


def test_export_preset_never_decides_where_files_go(lr: LuaPlugin) -> None:
    lr.select(1)
    preset = {
        "LR_format": "TIFF",
        "LR_outputSharpeningMedia": "glossy",
        "LR_export_colorSpace": "AdobeRGB",
        "LR_jpeg_quality": 1,
        "LR_collisionHandling": "overwrite",
        "LR_export_postProcessing": "launch",
        "LR_export_destinationPathPrefix": "/photos",
        "LR_reimportExportedPhoto": True,
    }
    params = {"destination": "/out", "preset_settings": preset, "color_space": "sRGB"}
    assert lr.call("catalog.export_photos", params)["format"] == "TIFF"
    used = {key: lr.get(f"world.export.exportSettings.{key}") for key in preset}
    assert used == {
        "LR_format": "TIFF",
        "LR_outputSharpeningMedia": "glossy",
        "LR_export_colorSpace": "sRGB",
        "LR_jpeg_quality": 1,
        "LR_collisionHandling": "rename",
        "LR_export_postProcessing": "doNothing",
        "LR_export_destinationPathPrefix": "/out",
        "LR_reimportExportedPhoto": False,
    }


@pytest.mark.parametrize("folder", ["/photos", "/Photos/"])
def test_export_refuses_the_folder_of_the_originals(lr: LuaPlugin, folder: str) -> None:
    lr.select(1)
    assert "original" in lr.error("catalog.export_photos", {"destination": folder})
    assert lr.get("world.export") is None


def test_overwriting_export_refuses_any_folder_of_the_catalog(lr: LuaPlugin) -> None:
    lr.run('world.addPhoto(4, {path = "/others/4.jpg"}); world.files = {["/others"] = "directory"}')
    params = {"destination": "/others", "local_ids": [1]}
    assert "could replace them" in lr.error(
        "catalog.export_photos", {**params, "on_conflict": "overwrite"}
    )
    assert lr.call("catalog.export_photos", params)["exported_count"] == 1


# ── Masks ───────────────────────────────────────────────────────────


def test_mask_life_cycle(lr: LuaPlugin) -> None:
    lr.select(1)
    first = lr.call("masks.create_ai_mask", {"mask_type": "subject"})["mask"]
    second = lr.call("masks.create_ai_mask", {"mask_type": "sky"})["mask"]
    assert first["mask_id"] != second["mask_id"]
    lr.call("masks.create_ai_mask", {"mask_type": "background", "operation": "add", "mask_id": "M1"})
    assert [len(mask["tools"]) for mask in lr.call("masks.list")["masks"]] == [2, 1]
    assert lr.call("masks.toggle_invert", {"mask_id": "M2"})["inverted"]
    applied = lr.call("masks.set_local_settings", {"mask_id": "M2", "settings": {"local_Exposure": 1.5}})
    assert applied["applied"] == {"local_Exposure": 1.5}
    assert lr.call("masks.delete", {"mask_id": "M2", "confirm": True})["deleted"]
    assert lr.call("masks.list")["count"] == 1


def test_masks_a_plugin_cannot_make(lr: LuaPlugin) -> None:
    lr.select(1)
    assert "by hand" in lr.error("masks.create_ai_mask", {"mask_type": "person"})
    assert lr.call("masks.create_ai_mask", {"mask_type": "luminance"})["waiting_for_user"]
    lr.run("world.nothingFound = true")
    assert "found no sky" in lr.error("masks.create_ai_mask", {"mask_type": "sky"})


def test_local_settings_are_read_back(lr: LuaPlugin) -> None:
    lr.select(1)
    lr.call("masks.create_ai_mask", {"mask_type": "subject"})
    lr.run('world.stubborn = "local_Tint"')
    result = lr.call("masks.set_local_settings", {"settings": {"local_Tint": 9, "local_Dehaze": 5}})
    assert result["not_applied"][0]["parameter"] == "local_Tint"
    assert "Unknown local setting" in lr.error("masks.set_local_settings", {"settings": {"local_Vibrance": 1}})


def test_unknown_tool_lists_the_real_ones(lr: LuaPlugin) -> None:
    lr.select(1)
    assert "masking" in lr.error("masks.select_tool", {"tool": "radial-filter"})
    assert lr.call("masks.select_tool", {"tool": "masking"})["selected"]


# ── AI ──────────────────────────────────────────────────────────────


def test_denoise(lr: LuaPlugin) -> None:
    lr.select(1)
    result = lr.call("ai.set_enhance", {"kind": "denoise", "amount": 40})
    assert result["results"][0]["status"] == "applied"


def test_people_removal_needs_agreement_on_credits(lr: LuaPlugin) -> None:
    lr.select(1)
    assert "generative credits" in lr.error("ai.remove_people", {"apply": True})
    assert lr.call("ai.remove_people")["status"] == "detected"
    assert lr.get("world.peopleRemoved") is None


def test_lens_blur(lr: LuaPlugin) -> None:
    lr.select(1)
    result = lr.call(
        "ai.set_lens_blur", {"amount": 40, "bokeh": "Ring", "focus_near": 20, "focus_far": 45.5}
    )
    assert (result["status"], result["lens_blur"]["amount"]) == ("applied", 40)
    assert lr.get("world.values.LensBlurFocalRange") == "-60 20 45.5 125.5"
    lr.run('world.stubborn = "LensBlurCatEye"')
    assert lr.call("ai.set_lens_blur", {"cat_eye": 30})["not_applied"] == ["cat_eye"]
    assert lr.call("ai.set_lens_blur", {"enabled": False})["lens_blur"]["enabled"] is False
    assert "go together" in lr.error("ai.set_lens_blur", {"focus_near": 20})


def test_reflections(lr: LuaPlugin) -> None:
    lr.select(1)
    on = lr.call("ai.set_reflection_removal", {"amount": 60, "quality": "best"})
    assert (on["status"], on["panel"]["amount"]) == ("applied", 60)
    assert lr.call("ai.set_reflection_removal", {"enabled": False})["status"] == "applied"
    assert lr.get("world.dereflect") is False


def test_point_color_converts_degrees(lr: LuaPlugin) -> None:
    lr.select(1)
    params = {"hue": 120, "saturation": 0.5, "luminance": 0.4, "hue_shift": 0.2}
    assert lr.call("ai.add_point_color", params)["status"] == "applied"
    assert lr.get("world.photos[1].settings.PointColors[1].SrcHue") == 2


def test_spots_and_ai_update(lr: LuaPlugin) -> None:
    lr.select(1)
    assert lr.call("ai.list_spots")["spots"][1]["details"]["SpotType"] == "clone"
    assert lr.call("ai.update_settings")["updated_ids"] == [1]
    assert lr.call("ai.toggle_depth_view")["toggled"]
    assert lr.call("masks.toggle_overlay")["toggled"]


# ── Presets, snapshots, browsing ────────────────────────────────────


def test_lightroom_preset_amount(lr: LuaPlugin) -> None:
    lr.select(1)
    preset = lr.call("develop.list_lr_presets")["presets"][0]
    result = lr.call("develop.apply_lr_preset", {"uuid": preset["uuid"], "amount": 50})
    assert (result["applied"], lr.get("world.photos[1].preset.amount")) == (1, 50)
    assert "No Lightroom preset" in lr.error("develop.apply_lr_preset", {"uuid": "nope"})


def test_presets_made_by_the_plugin(lr: LuaPlugin) -> None:
    lr.select(1)
    lr.run("world.photos[1].settings.Vibrance = 12; world.photos[1].settings.CropTop = 0.2")
    made = lr.call("develop.create_lr_preset", {"name": "Doux"})
    assert "Vibrance" in made["parameters"]
    assert not {"CropTop", "Temperature", "Tint", "WhiteBalance"} & set(made["parameters"])
    assert "already called" in lr.error("develop.create_lr_preset", {"name": "Doux"})
    assert [item["own"] for item in lr.call("develop.list_lr_presets")["presets"]] == [True, False]
    assert lr.call("develop.list_lr_presets", {"query": "dou"})["count"] == 1
    assert lr.call("develop.get_lr_preset", {"uuid": made["uuid"]})["settings"]["Vibrance"] == 12
    # Lightroom only finds a plugin's preset when the plugin is named.
    lr.call("develop.apply_lr_preset", {"uuid": made["uuid"], "local_ids": [2]})
    assert lr.get("world.photos[2].preset.plugin == _PLUGIN")
    one = lr.call("develop.create_lr_preset", {"name": "Un", "parameters": ["Vibrance"]})
    assert one["parameters"] == ["Vibrance"]


def test_modules_and_slideshow(lr: LuaPlugin) -> None:
    assert lr.call("view.open_module", {"module": "print"}) == {"module": "print"}
    assert lr.get("world.module") == "print"
    assert "module must be" in lr.error("view.open_module", {"module": "cuisine"})
    lr.call("view.slideshow")
    assert lr.get("world.playing")
    lr.call("view.slideshow", {"playing": False})
    assert not lr.get("world.playing")


def test_snapshots(lr: LuaPlugin) -> None:
    lr.select(1)
    made = lr.call("develop.create_snapshot", {"name": "avant", "local_ids": [1, 2]})
    assert (made["created"], [item["local_id"] for item in made["snapshots"]]) == (2, [1, 2])
    snapshot = {"snapshot_id": made["snapshots"][0]["snapshot_id"]}
    assert lr.call("develop.list_snapshots")["snapshots"] == [
        {"id": snapshot["snapshot_id"], "name": "avant"}
    ]
    lr.call("develop.apply_settings", {"settings": {"Exposure": 2}})
    assert lr.call("develop.apply_snapshot", snapshot)["applied"]
    assert lr.get("world.photos[1].settings.Exposure2012") == 0
    assert lr.get("world.module") == "library"
    again = lr.call("develop.apply_snapshot", snapshot)
    assert again["applied"] is False and "already" in again["note"]
    assert "no snapshot" in lr.error("develop.apply_snapshot", {"snapshot_id": "S9"})


def test_browsing(lr: LuaPlugin) -> None:
    folders = lr.call("catalog.list_folders", {"with_counts": True})["folders"]
    assert [(folder["path"], folder["photo_count"]) for folder in folders] == [
        ("/photos", 0),
        ("/photos/2026", 3),
    ]
    assert lr.call("catalog.get_folder_photos", {"path": "/photos"})["total"] == 3
    assert "not in the catalog" in lr.error("catalog.get_folder_photos", {"path": "/nope"})
    made = lr.call("catalog.create_collection", {"name": "Concerts"})["collection"]
    assert lr.call("catalog.create_collection", {"name": "Concerts"})["created"] is False
    lr.call("catalog.add_to_collection", {"collection_id": made["local_id"], "local_ids": [1, 2]})
    lr.call("catalog.remove_from_collection", {"collection_id": made["local_id"], "local_ids": [1]})
    photos = lr.call("catalog.get_collection_photos", {"collection_id": made["local_id"]})["photos"]
    assert [photo["local_id"] for photo in photos] == [2]
    assert lr.call("catalog.list_collections")["collections"][0]["photo_count"] == 1
    assert lr.call("catalog.create_collection_set", {"name": "Set"})["created"]
    smart = {"name": "Best", "filters": {"min_rating": 4}}
    assert lr.call("catalog.create_smart_collection", smart)["collection"]["is_smart"]
    assert lr.call("catalog.info")["photo_count"] == 3


def test_selecting_and_finding(lr: LuaPlugin) -> None:
    assert lr.call("catalog.select_photos", {"local_ids": [2, 3]})["selected"] == 2
    assert lr.call("catalog.get_active_photo")["photo"]["local_id"] == 2
    found = lr.call("catalog.find_photo_by_path", {"path": "/x", "alternate_path": "/photos/1.dng"})
    assert found["photo"]["local_id"] == 1
    assert lr.call("catalog.find_photo_by_path", {"path": "/x"})["found"] is False


def test_remaining_commands(lr: LuaPlugin) -> None:
    lr.select(1)
    assert lr.call("system.status")["lightroom_version"] == "16.0.1"
    assert lr.call("system.can_undo") == {"can_undo": True, "can_redo": False}
    assert lr.call("system.undo")["undone"] and lr.call("system.redo")["redone"]
    assert lr.call("develop.auto_white_balance")["succeeded"] == 1
    assert lr.call("develop.set_param", {"parameter": "Glow", "value": 9})["updated"] == 1
    assert lr.call("develop.get_param_range", {"parameter": "Exposure2012"})["max"] == 5
    assert lr.call("develop.list_param_ranges")["ranged_count"] == 2
    assert lr.call("metadata.set_label", {"label": "red"})["updated"] == 1
    assert lr.call("metadata.set_pick_status", {"status": 1})["updated"] == 1
    assert lr.call("metadata.set_caption", {"caption": ""})["updated"] == 1
    assert lr.call("metadata.rotate_left")["rotated"] == 1


# ── JSON ────────────────────────────────────────────────────────────


def test_accents_and_emoji_survive(lr: LuaPlugin) -> None:
    lr.select(1)
    title = "Chœur d'été 🎶"
    lr.call("metadata.set_title", {"title": title})
    assert lr.call("metadata.get_fields")["fields"]["title"] == title


def test_json_never_loses_a_whole_reply(lr: LuaPlugin) -> None:
    encoded = lr.get('require("JSON").encode({n = 0/0, f = print, [5] = 1})')
    assert json.loads(encoded)["n"] is None


def test_masks_lightroom_forgot_to_list_are_read_again(lr: LuaPlugin) -> None:
    lr.select(1)
    lr.call("masks.create_ai_mask", {"mask_type": "sky"})
    lr.run("world.photos[1].settings.MaskGroupBasedCorrections = { {} }; world.masksHidden = true")
    assert lr.call("masks.list")["count"] == 1


def test_the_outcome_of_a_write_is_kept() -> None:
    lr = LuaPlugin(photos=1)
    lr.select(1)
    assert lr.call("system.write_result", {"request_id": "w1"})["state"] == "unknown"
    lr.raw("metadata.set_rating", {"rating": 3}, id="w1")
    found = lr.call("system.write_result", {"request_id": "w1"})
    assert (found["state"], found["command"]) == ("done", "metadata.set_rating")
    lr.raw("metadata.set_rating", {"rating": 9}, id="w2")
    assert lr.call("system.write_result", {"request_id": "w2"})["state"] == "failed"
    # Reads are not kept.
    lr.raw("system.status", id="r1")
    assert lr.call("system.write_result", {"request_id": "r1"})["state"] == "unknown"
