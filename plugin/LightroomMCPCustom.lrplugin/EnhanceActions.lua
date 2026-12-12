-- Lightroom's AI features. All of them work on the photo shown in Develop.
-- Denoise and Lens Blur follow the steps Automaat/lightroom-mcp worked out
-- (MIT, see THIRD_PARTY_NOTICES.md).
local LrDevelopController = import "LrDevelopController"
local LrTasks = import "LrTasks"

local ActionUtils = require "ActionUtils"
local DevelopSession = require "DevelopSession"

local EnhanceActions = {}

local fail = ActionUtils.fail
local waitFor = DevelopSession.waitFor

local BUDGET_SECONDS = 240
local PANEL_SECONDS = 8
local SAVE_SECONDS = 10
local DETECT_SECONDS = 60
-- Seen to take more than a minute on a 24-megapixel raw file.
local REFLECTION_SECONDS = 200

local function settingsOf(photo)
    return photo:getDevelopSettings() or {}
end

-- What Lightroom saved for its AI filters. It changes when an enhancement is
-- added, removed or adjusted.
local function filterState(photo)
    local list = settingsOf(photo).FilterList
    local filters = type(list) == "table" and list.Filters or {}
    local parts = {}
    for _, filter in ipairs(type(filters) == "table" and filters or {}) do
        parts[#parts + 1] = tostring(filter.Name) .. "=" .. tostring(filter.CompressedSettings or "")
    end
    return table.concat(parts, "|")
end

local function simple(value)
    local kind = type(value)
    if kind == "table" then
        local out = {}
        for key, child in pairs(value) do
            out[tostring(key)] = simple(child)
        end
        return out
    end
    if kind == "string" or kind == "number" or kind == "boolean" then
        return value
    end
    return nil
end

-- ── Denoise, Raw Details, Super Resolution ────────────────────────

local ENHANCEMENTS = {
    denoise = { enabled = "denoiseEnabled", state = "denoiseState" },
    raw_details = { sdk = "rawDetails", enabled = "rawDetailsEnabled", state = "rawDetailsState" },
    super_resolution = { sdk = "superRes", enabled = "superResEnabled", state = "superResState" },
}

local function enhance(photo, kind, enabled, amount)
    local spec = ENHANCEMENTS[kind]
    local panel
    local available = waitFor(function()
        local ok, current = LrTasks.pcall(LrDevelopController.getEnhancePanelState)
        panel = ok and type(current) == "table" and current or nil
        return panel ~= nil and panel[spec.enabled] ~= false
    end, PANEL_SECONDS)
    if not available then
        return { status = "skipped", reason = kind .. " is not available for this photo", panel = simple(panel) }
    end

    local before = filterState(photo)
    DevelopSession.assertActive(photo)
    LrDevelopController.setEnhance(spec.sdk or kind, enabled, amount)
    local saved = waitFor(function()
        DevelopSession.assertActive(photo)
        return filterState(photo) ~= before
    end, SAVE_SECONDS)
    local ok, after = LrTasks.pcall(LrDevelopController.getEnhancePanelState)
    return {
        status = saved and "applied" or "unchanged",
        reason = not saved and "Lightroom saved no change. The photo may already have this setting, "
            .. "or Lightroom may still be computing the previous one." or nil,
        panel = ok and simple(after) or nil,
    }
end

function EnhanceActions.setEnhance(params)
    DevelopSession.requireFunctions({ "setEnhance", "getEnhancePanelState" }, "15.3")
    local kind = params.kind
    if not ENHANCEMENTS[kind] then
        fail("kind must be denoise, raw_details or super_resolution")
    end
    local enabled = params.enabled ~= false
    local amount
    if kind == "denoise" and enabled then
        amount = tonumber(params.amount) or 50
        if amount % 1 ~= 0 or amount < 1 or amount > 100 then
            fail("amount must be a whole number from 1 to 100")
        end
    end
    local photos, missing = ActionUtils.resolveTargets(params)
    local result = DevelopSession.forEach("enhance", photos, BUDGET_SECONDS, function(photo)
        return enhance(photo, kind, enabled, amount)
    end)
    result.missing_ids = missing
    return result
end

-- ── Reflections ───────────────────────────────────────────────────

-- Reflections and people belong to the Remove tool, and only answer while it is open.
local function openRemoveTool(feature)
    LrDevelopController.goToRemove(nil, feature)
    LrTasks.sleep(0.5)
end

local QUALITIES = { preview = true, standard = true, best = true }

function EnhanceActions.setReflectionRemoval(params)
    DevelopSession.requireFunctions({ "toggleReflectionRemoval", "getReflectionRemovalPanelState",
        "changeReflectionRemovalAmount", "changeReflectionRemovalQuality" }, "14.5")
    local enabled = params.enabled ~= false
    local amount = params.amount ~= nil and tonumber(params.amount) or nil
    if params.amount ~= nil and (not amount or amount < -100 or amount > 100) then
        fail("amount must be between -100 and 100")
    end
    if params.quality ~= nil and not QUALITIES[params.quality] then
        fail("quality must be preview, standard or best")
    end

    local photo = ActionUtils.resolveOne(params)
    local result = DevelopSession.forEach("reflection_removal", { photo }, BUDGET_SECONDS, function()
        openRemoveTool("reflectionRemoval")
        local function state()
            local ok, current = LrTasks.pcall(LrDevelopController.getReflectionRemovalPanelState)
            return ok and type(current) == "table" and current or {}
        end
        waitFor(function() return next(state()) ~= nil end, PANEL_SECONDS)
        if state().isSupported == false then
            return { status = "failed", reason = "Lightroom cannot remove reflections from this photo" }
        end
        local active = state().checkboxState == true
        if active ~= enabled then
            LrDevelopController.toggleReflectionRemoval(enabled and amount or nil, enabled and (params.quality or "standard") or nil)
        elseif enabled then
            if amount then
                LrDevelopController.changeReflectionRemovalAmount(amount)
            end
            if params.quality then
                LrDevelopController.changeReflectionRemovalQuality(params.quality)
            end
        end
        local confirmed = waitFor(function()
            DevelopSession.assertActive(photo)
            return (state().checkboxState == true) == enabled
        end, REFLECTION_SECONDS)
        if not confirmed then
            return {
                status = "failed",
                reason = enabled and "Lightroom has not turned reflection removal on. It may still be working: look at the photo before trying again."
                    or "Lightroom left reflection removal on.",
                panel = simple(state()),
            }
        end
        return { status = "applied", panel = simple(state()) }
    end)
    return result.results[1]
end

-- ── Distracting people ────────────────────────────────────────────

local function spotCount()
    local ok, count = LrTasks.pcall(LrDevelopController.countAllSpots, "distractingPeopleRemoval")
    return ok and tonumber(count) or nil
end

-- Detection is local. The removal that follows can use generative credits, so
-- it only runs when the caller says so.
function EnhanceActions.removePeople(params)
    DevelopSession.requireFunctions({ "detectDistractingPeople", "applyRemovalOnDetectedDistractingPeople" }, "14.5")
    local apply = params.apply == true
    if apply and params.allow_generative_credits ~= true then
        fail("Removing people can use the user's Adobe generative credits. Ask the user, then pass "
            .. "allow_generative_credits=true.")
    end
    local photo = ActionUtils.resolveOne(params)
    local result = DevelopSession.forEach("remove_people", { photo }, BUDGET_SECONDS, function()
        openRemoveTool("distractingPeopleRemoval")
        local before = filterState(photo)
        LrDevelopController.detectDistractingPeople()
        waitFor(function()
            DevelopSession.assertActive(photo)
            return filterState(photo) ~= before or (spotCount() or 0) > 0
        end, DETECT_SECONDS)
        local found = spotCount()
        if not apply then
            return { status = "detected", people_found = found }
        end
        LrDevelopController.applyRemovalOnDetectedDistractingPeople()
        local detected = filterState(photo)
        local saved = waitFor(function()
            DevelopSession.assertActive(photo)
            return filterState(photo) ~= detected
        end, DETECT_SECONDS)
        return {
            status = saved and "applied" or "unconfirmed",
            people_found = found,
            reason = not saved and "Lightroom may still be working. Check the photo before trying again." or nil,
        }
    end)
    return result.results[1]
end

-- ── Update AI settings ────────────────────────────────────────────

-- Recomputes AI masks and filters after settings were copied from another photo.
function EnhanceActions.updateAiSettings(params)
    local photos, missing = ActionUtils.resolveTargets(params)
    if type(photos[1].updateAISettings) ~= "function" then
        fail("This needs Lightroom Classic 13.3 or later.")
    end
    local done, failures
    ActionUtils.write("MCP Update AI Settings", function()
        done, failures = ActionUtils.eachPhoto(photos, function(photo)
            photo:updateAISettings()
        end)
    end)
    if #done == 0 then
        fail("No photo was updated. " .. tostring(failures[1] and failures[1].error))
    end
    return { updated_ids = ActionUtils.idsOf(done), failures = failures, missing_ids = missing }
end

-- ── Lens Blur ─────────────────────────────────────────────────────

local BOKEH = { Circle = true, SoapBubble = true, Blade = true, Ring = true, Anamorphic = true }
local BLUR_SLIDERS = {
    { name = "amount", parameter = "LensBlurAmount" },
    { name = "cat_eye", parameter = "LensBlurCatEye" },
    { name = "highlights_boost", parameter = "LensBlurHighlightsBoost" },
}

local function blurState()
    local state = {
        enabled = LrDevelopController.getValue("LensBlurActive") == true,
        focal_range = LrDevelopController.getValue("LensBlurFocalRange"),
        bokeh = LrDevelopController.getSelectedLensBlurBokeh(),
    }
    for _, slider in ipairs(BLUR_SLIDERS) do
        state[slider.name] = LrDevelopController.getValue(slider.parameter)
    end
    return state
end

function EnhanceActions.setLensBlur(params)
    DevelopSession.requireFunctions({ "setLensBlurBokeh", "getSelectedLensBlurBokeh" }, "13.3")
    if params.bokeh ~= nil and not BOKEH[params.bokeh] then
        fail("bokeh must be Circle, SoapBubble, Blade, Ring or Anamorphic")
    end
    for _, slider in ipairs(BLUR_SLIDERS) do
        local value = params[slider.name]
        if value ~= nil and (type(value) ~= "number" or value < 0 or value > 100) then
            fail(slider.name .. " must be between 0 and 100")
        end
    end
    local near, far = params.focus_near, params.focus_far
    if (near ~= nil or far ~= nil)
        and (type(near) ~= "number" or type(far) ~= "number" or near < 0 or far > 100 or near > far) then
        fail("focus_near and focus_far go together, from 0 (near) to 100 (far)")
    end

    local photo = ActionUtils.resolveOne(params)
    local result = DevelopSession.forEach("lens_blur", { photo }, BUDGET_SECONDS, function()
        local enabled = params.enabled ~= false
        if blurState().enabled ~= enabled then
            LrDevelopController.setValue("LensBlurActive", enabled)
            local switched = waitFor(function()
                DevelopSession.assertActive(photo)
                return blurState().enabled == enabled
            end, DETECT_SECONDS)
            if not switched then
                return { status = "failed", reason = "Lightroom did not switch Lens Blur" }
            end
        end
        if not enabled then
            DevelopSession.flush()
            return { status = "applied", lens_blur = blurState() }
        end

        for _, slider in ipairs(BLUR_SLIDERS) do
            if params[slider.name] ~= nil then
                LrDevelopController.setValue(slider.parameter, params[slider.name])
            end
        end
        if near then
            -- Four depths: where the blur ends, the sharp range, where it starts again.
            LrDevelopController.setValue("LensBlurFocalRange",
                string.format("%.10g %.10g %.10g %.10g", near - 80, near, far, far + 80))
        end
        if params.bokeh then
            LrDevelopController.setLensBlurBokeh(params.bokeh)
        end
        LrTasks.pcall(LrDevelopController.stopTracking, false)
        LrTasks.sleep(1)

        local state, notApplied = blurState(), {}
        for _, slider in ipairs(BLUR_SLIDERS) do
            local wanted = params[slider.name]
            if wanted ~= nil and math.abs((tonumber(state[slider.name]) or -1) - wanted) > 0.51 then
                notApplied[#notApplied + 1] = slider.name
            end
        end
        if params.bokeh and state.bokeh ~= params.bokeh then
            notApplied[#notApplied + 1] = "bokeh"
        end
        return { status = #notApplied == 0 and "applied" or "partial", not_applied = notApplied, lens_blur = state }
    end)
    return result.results[1]
end

function EnhanceActions.toggleDepthView(_)
    DevelopSession.requireFunctions({ "toggleLensBlurDepthVisualization" }, "13.3")
    LrDevelopController.toggleLensBlurDepthVisualization()
    return { toggled = true }
end

-- ── Point Color ───────────────────────────────────────────────────

function EnhanceActions.swatchFrom(params)
    local function ratio(name, low, high, required)
        local value = params[name]
        if value == nil and not required then
            return nil
        end
        if type(value) ~= "number" or value < low or value > high then
            fail(name .. " must be between " .. low .. " and " .. high)
        end
        return value
    end
    -- Callers give hue in degrees; Lightroom counts six sectors.
    return {
        SrcHue = ratio("hue", 0, 360, true) / 60,
        SrcSat = ratio("saturation", 0, 1, true),
        SrcLum = ratio("luminance", 0, 1, true),
        HueShift = ratio("hue_shift", -1, 1) or 0,
        SatScale = ratio("saturation_shift", -1, 1) or 0,
        LumScale = ratio("luminance_shift", -1, 1) or 0,
        RangeAmount = ratio("range", 0, 1) or 0.5,
    }
end

function EnhanceActions.addPointColor(params)
    DevelopSession.requireFunctions({ "addPointColorSwatch" }, "13.2")
    local swatch = EnhanceActions.swatchFrom(params)
    local photo = ActionUtils.resolveOne(params)
    local function count()
        local colors = settingsOf(photo).PointColors
        return type(colors) == "table" and #colors or 0
    end
    local result = DevelopSession.forEach("point_color", { photo }, BUDGET_SECONDS, function()
        local before = count()
        LrDevelopController.addPointColorSwatch(swatch, false)
        DevelopSession.flush()
        local saved = waitFor(function() return count() > before end, SAVE_SECONDS)
        if not saved then
            return { status = "failed", reason = "Lightroom did not save the color sample" }
        end
        return { status = "applied", point_colors = count() }
    end)
    return result.results[1]
end

-- ── Retouching spots ──────────────────────────────────────────────

function EnhanceActions.listSpots(params)
    DevelopSession.requireFunctions({ "getAllSpots" }, "14.1")
    local photo = ActionUtils.resolveOne(params)
    local spots = {}
    DevelopSession.run("list_spots", function(state)
        DevelopSession.open(photo, state)
        for index, spot in ipairs(LrDevelopController.getAllSpots() or {}) do
            spots[index] = { index = index, details = simple(spot) }
        end
    end)
    return { local_id = photo.localIdentifier, count = #spots, spots = spots }
end

-- Runs body(index, count) with one spot of the Remove panel selected, then closes the panel.
-- The steps follow Automaat/lightroom-mcp (MIT, see THIRD_PARTY_NOTICES.md).
local function withSpot(toolName, params, body)
    DevelopSession.requireFunctions({ "getAllSpots", "goToRemove", "setSelectedSpotIndex",
        "getSelectedSpotIndex", "getSelectedSpotParams", "setSelectedSpotParams", "deleteSelectedSpot" }, "14.1")
    local index = tonumber(params.index)
    local photo = ActionUtils.resolveOne(params)
    local result = DevelopSession.forEach(toolName, { photo }, BUDGET_SECONDS, function()
        local before = LrDevelopController.getSelectedTool()
        LrDevelopController.goToRemove()
        waitFor(function() return LrDevelopController.getSelectedTool() == "dust" end, PANEL_SECONDS)
        local ok, outcome = LrTasks.pcall(function()
            local count = #(LrDevelopController.getAllSpots() or {})
            if not index or index % 1 ~= 0 or index < 1 or index > count then
                fail("This photo has " .. count .. " spots. Use list_retouch_spots for their index.")
            end
            LrDevelopController.setSelectedSpotIndex(index)
            if not waitFor(function() return LrDevelopController.getSelectedSpotIndex() == index end, PANEL_SECONDS) then
                fail("Lightroom did not select spot " .. index .. ". Nothing was changed.")
            end
            return body(index, count)
        end)
        LrTasks.pcall(LrDevelopController.selectTool, before or "loupe")
        if not ok then error(outcome, 0) end
        return outcome
    end)
    if result.failed > 0 then
        fail(result.results[1].reason)
    end
    return result.results[1]
end

function EnhanceActions.updateSpot(params)
    local opacity = tonumber(params.opacity)
    if not opacity or opacity < 0 or opacity > 100 then
        fail("opacity must be between 0 and 100")
    end
    return withSpot("update_spot", params, function()
        local spot = simple(LrDevelopController.getSelectedSpotParams())
        if type(spot) ~= "table" or type(spot.Opacity) ~= "number" then
            fail("Lightroom gives no opacity for this spot. Nothing was changed.")
        end
        spot.Opacity = opacity / 100
        LrDevelopController.setSelectedSpotParams(spot)
        local kept = waitFor(function()
            local now = LrDevelopController.getSelectedSpotParams()
            return type(now) == "table" and math.abs((now.Opacity or -1) - opacity / 100) < 0.01
        end, SAVE_SECONDS)
        if not kept then fail("Lightroom did not keep the opacity.") end
        return { status = "applied", opacity = opacity }
    end)
end

function EnhanceActions.deleteSpot(params)
    ActionUtils.requireConfirm(params, "Deleting a retouching spot")
    return withSpot("delete_spot", params, function(_, count)
        LrDevelopController.deleteSelectedSpot()
        local gone = waitFor(function()
            return #(LrDevelopController.getAllSpots() or {}) == count - 1
        end, SAVE_SECONDS)
        if not gone then fail("Lightroom did not delete the spot. List the spots before trying again.") end
        return { status = "deleted", spots_left = count - 1 }
    end)
end

return EnhanceActions
