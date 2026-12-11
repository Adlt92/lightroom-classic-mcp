local LrApplication = import "LrApplication"
local LrApplicationView = import "LrApplicationView"
local LrDevelopController = import "LrDevelopController"
local LrTasks = import "LrTasks"
local hasLrUndo, LrUndo = pcall(import, "LrUndo")
if not hasLrUndo then
    LrUndo = nil
end

local ActionUtils = require "ActionUtils"
local DevelopKeys = require "DevelopKeys"
local DevelopSession = require "DevelopSession"

local DevelopActions = {}

local fail = ActionUtils.fail
local waitFor = DevelopSession.waitFor

local READ_BACK_SECONDS = 3
local SESSION_BUDGET_SECONDS = 240
local AUTO_SETTLE_SECONDS = 8

local AUTO_TONE_KEYS = {
    "Exposure2012", "Contrast2012", "Highlights2012", "Shadows2012", "Whites2012", "Blacks2012",
    "Vibrance", "Saturation",
}
local AUTO_WHITE_BALANCE_KEYS = {
    "WhiteBalance", "Temperature", "Tint", "IncrementalTemperature", "IncrementalTint",
}
-- Lightroom can ignore a command sent while the photo is still opening.
local CHANGE_ATTEMPTS = 3
local CHANGE_SECONDS = 3

local BALANCE_KEYS = { Temperature = true, Tint = true, IncrementalTemperature = true, IncrementalTint = true }
-- Raw files and rendered ones do not share profiles.
local PROFILE_KEYS = { Look = true, CameraProfile = true, CameraProfileDigest = true }

-- Never copied between photos: they describe one image, not a look.
local PER_PHOTO_KEYS = {
    "^Crop", "^Upright", "^Mask", "^Retouch", "^RedEye", "^orientation$", "^FilterList$", "^LensBlur$",
    "^AILook$", "^LensProfile", "^EnableMask", "^EnableRetouch$", "^EnableRedEye$", "^EnableDistraction",
    "^Auto[ECSB]",
}

local function settingsOf(photo)
    return photo:getDevelopSettings() or {}
end

function DevelopActions.getSettings(params)
    local photo = ActionUtils.resolveOne(params)
    return {
        local_id = photo.localIdentifier,
        file_format = photo:getRawMetadata("fileFormat"),
        settings = settingsOf(photo),
    }
end

-- Writes settings to photos, then reads them back. Lightroom accepts unknown
-- and unsuitable keys without a word, so only the read-back tells the truth.
-- plan(photo, current) returns the settings to write and the names asked for.
local function writeAndVerify(photos, missing, params, plan)
    local historyName = type(params.history_name) == "string" and params.history_name ~= ""
        and params.history_name or nil
    local plans, ready, unsuitable = {}, {}, {}
    for _, photo in ipairs(photos) do
        local ok, settings, askedAs = LrTasks.pcall(plan, photo, settingsOf(photo))
        if ok then
            plans[photo] = { settings = settings, askedAs = askedAs }
            ready[#ready + 1] = photo
        else
            unsuitable[#unsuitable + 1] = { local_id = photo.localIdentifier, error = tostring(settings) }
        end
    end

    local written, failures = {}, {}
    if #ready > 0 then
        ActionUtils.write("MCP Apply Develop Settings", function()
            written, failures = ActionUtils.eachPhoto(ready, function(photo)
                photo:applyDevelopSettings(plans[photo].settings, historyName, params.flatten_auto_now == true)
            end)
        end)
    end
    for _, failure in ipairs(unsuitable) do
        failures[#failures + 1] = failure
    end

    local updated, incomplete, anythingApplied = {}, {}, false
    for _, photo in ipairs(written) do
        local entry = plans[photo]
        local notApplied, matched
        waitFor(function()
            notApplied, matched = DevelopKeys.compare(entry.settings, entry.askedAs, settingsOf(photo))
            return #notApplied == 0
        end, READ_BACK_SECONDS)
        anythingApplied = anythingApplied or matched > 0
        if #notApplied == 0 then
            updated[#updated + 1] = photo.localIdentifier
        else
            incomplete[#incomplete + 1] = { local_id = photo.localIdentifier, not_applied = notApplied }
        end
    end

    if not anythingApplied then
        local reason = failures[1] and failures[1].error
        if not reason and not incomplete[1] then
            reason = "There was no setting to write."
        elseif not reason then
            local names = {}
            for _, item in ipairs(incomplete[1].not_applied) do
                names[#names + 1] = item.parameter
            end
            reason = "Lightroom kept none of these settings: " .. table.concat(names, ", ")
        end
        fail("No photo was changed. " .. reason)
    end

    return {
        requested = #photos + #missing,
        updated = #updated,
        updated_ids = updated,
        not_applied = incomplete,
        failures = failures,
        missing_ids = missing,
    }
end

function DevelopActions.applySettings(params)
    if type(params.settings) ~= "table" or next(params.settings) == nil then
        fail("settings must hold at least one develop setting")
    end
    local photos, missing = ActionUtils.resolveTargets(params)
    return writeAndVerify(photos, missing, params, function(_, current)
        return DevelopKeys.translate(params.settings, current)
    end)
end

function DevelopActions.setParam(params)
    local parameter = ActionUtils.requireString(params, "parameter")
    if params.value == nil then
        fail("value is required")
    end
    params.settings = { [parameter] = params.value }
    return DevelopActions.applySettings(params)
end

local function isPerPhoto(key)
    for _, pattern in ipairs(PER_PHOTO_KEYS) do
        if key:find(pattern) then
            return true
        end
    end
    return false
end

local function isRendered(photo)
    local format = photo:getRawMetadata("fileFormat")
    return format ~= "RAW" and format ~= "DNG"
end

-- Copies the look of one photo to others. Crop, masks, retouching and lens
-- data stay with the photo they belong to.
function DevelopActions.copySettings(params)
    if params.source_id == nil then
        fail("source_id is required")
    end
    local source = ActionUtils.resolveTargets({ local_ids = { params.source_id } })[1]
    local photos, missing = ActionUtils.resolveTargets(params)
    local targets = {}
    for _, photo in ipairs(photos) do
        if photo ~= source then
            targets[#targets + 1] = photo
        end
    end
    if #targets == 0 then
        fail("There is no photo to copy to besides the source.")
    end

    local from = settingsOf(source)
    local chosen = {}
    if type(params.parameters) == "table" and #params.parameters > 0 then
        local wanted = {}
        for _, name in ipairs(params.parameters) do
            wanted[name] = true
        end
        local keys = DevelopKeys.translate(wanted, from)
        for key in pairs(keys) do
            chosen[key] = from[key]
        end
    else
        for key, value in pairs(from) do
            if not isPerPhoto(key) then
                chosen[key] = value
            end
        end
    end
    if next(chosen) == nil then
        fail("The source photo has none of the requested settings.")
    end

    params.history_name = params.history_name or "MCP Copy Settings"
    local result = writeAndVerify(targets, missing, params, function(photo)
        local settings, askedAs = {}, {}
        -- "As Shot" means each photo's own balance, and raw files do not share
        -- a temperature scale with rendered ones.
        local otherKind = isRendered(source) ~= isRendered(photo)
        local skipBalance = from.WhiteBalance == "As Shot" or otherKind
        for key, value in pairs(chosen) do
            local isBalance = BALANCE_KEYS[key]
            if not (skipBalance and (isBalance or (key == "WhiteBalance" and value ~= "As Shot")))
                and not (otherKind and PROFILE_KEYS[key]) then
                settings[key] = value
                askedAs[key] = key
            end
        end
        return settings, askedAs
    end)
    result.source_id = source.localIdentifier
    return result
end

-- LrDevelopController uses the plain slider names in every process version.
local function readRange(parameter)
    local name = parameter:gsub("2012$", "")
    local ok, low, high = LrTasks.pcall(LrDevelopController.getRange, name)
    if ok and type(low) == "number" and type(high) == "number" then
        return low, high
    end
    if not ok then
        return nil, nil, tostring(low)
    end
    if LrApplicationView.getCurrentModuleName() ~= "develop" then
        return nil, nil, "Lightroom only gives ranges while a photo is open in Develop. Use list_develop_groups."
    end
    return nil, nil, "Lightroom reports no range"
end

function DevelopActions.getParamRange(params)
    local parameter = ActionUtils.requireString(params, "parameter")
    local low, high, problem = readRange(parameter)
    if not low then
        fail("No range for " .. parameter .. ": " .. problem)
    end
    return { parameter = parameter, min = low, max = high }
end

local function knownParameters(params)
    local names = {}
    for key in pairs(settingsOf(ActionUtils.resolveOne(params))) do
        names[#names + 1] = key
    end
    table.sort(names)
    return names
end

function DevelopActions.listParams(params)
    local names = knownParameters(params)
    return { count = #names, source = "settings stored on the photo", parameters = names }
end

function DevelopActions.listParamRanges(params)
    local names = params.parameters
    if type(names) ~= "table" or #names == 0 then
        names = knownParameters({})
    end
    local ranges, unavailable, count = {}, {}, 0
    for _, parameter in ipairs(names) do
        local low, high, problem = readRange(tostring(parameter))
        if low then
            ranges[parameter] = { min = low, max = high }
            count = count + 1
        else
            unavailable[#unavailable + 1] = { parameter = parameter, error = problem }
        end
    end
    return { requested = #names, ranged = ranges, ranged_count = count, unavailable = unavailable }
end

-- ── Auto and reset ────────────────────────────────────────────────

local function valuesOf(photo, keys)
    local current, values = settingsOf(photo), {}
    for _, key in ipairs(keys) do
        values[key] = current[key]
    end
    return values
end

local function equal(a, b, keys)
    for _, key in ipairs(keys) do
        if a[key] ~= b[key] then
            return false
        end
    end
    return true
end

-- Auto finishes in the background. Its values count once they moved and then
-- held still for a second.
-- Adapted from Automaat/lightroom-mcp (MIT, see THIRD_PARTY_NOTICES.md).
local function runAuto(photo, keys, apply)
    local before = valuesOf(photo, keys)
    apply()
    DevelopSession.flush()
    local previous, still = before, 0
    local changed = waitFor(function()
        DevelopSession.assertActive(photo)
        local current = valuesOf(photo, keys)
        still = equal(previous, current, keys) and still + 1 or 0
        previous = current
        return still >= 10 and not equal(before, current, keys)
    end, AUTO_SETTLE_SECONDS)
    if still < 10 then
        return { status = "failed", reason = "Auto was still changing the photo after " .. AUTO_SETTLE_SECONDS .. "s" }
    end
    return { status = changed and "applied" or "unchanged", settings = previous }
end

local function autoCommand(toolName, controllerFunction, keys)
    return function(params)
        DevelopSession.requireFunctions({ controllerFunction }, "7.4")
        local photos, missing = ActionUtils.resolveTargets(params)
        local result = DevelopSession.forEach(toolName, photos, SESSION_BUDGET_SECONDS, function(photo)
            return runAuto(photo, keys, LrDevelopController[controllerFunction])
        end)
        result.missing_ids = missing
        return result
    end
end

DevelopActions.autoTone = autoCommand("auto_tone", "setAutoTone", AUTO_TONE_KEYS)
DevelopActions.autoWhiteBalance = autoCommand("auto_white_balance", "setAutoWhiteBalance", AUTO_WHITE_BALANCE_KEYS)

-- Runs change() on a photo open in Develop until its settings differ. Returns
-- false when they never moved, which is right if there was nothing to change.
local function changeOpenPhoto(toolName, photo, change)
    local changed = false
    local result = DevelopSession.forEach(toolName, { photo }, SESSION_BUDGET_SECONDS, function()
        local before = settingsOf(photo)
        for _ = 1, CHANGE_ATTEMPTS do
            DevelopSession.assertActive(photo)
            change()
            DevelopSession.flush()
            changed = waitFor(function()
                return not DevelopKeys.same(nil, before, settingsOf(photo))
            end, CHANGE_SECONDS)
            if changed then
                break
            end
        end
        return { status = "applied" }
    end)
    if result.failed > 0 then
        fail(result.results[1].reason)
    end
    return changed
end

local UNCHANGED_NOTE = "The settings did not move. They may already have been like this: check the photo."

function DevelopActions.resetCurrentPhoto(params)
    ActionUtils.requireConfirm(params, "Resetting all develop adjustments")
    local photo = ActionUtils.resolveOne(params)
    local changed = changeOpenPhoto("reset", photo, function()
        LrDevelopController.resetAllDevelopAdjustments()
    end)
    return { reset = changed, note = not changed and UNCHANGED_NOTE or nil, local_id = photo.localIdentifier }
end

-- ── Undo / Redo ───────────────────────────────────────────────────

function DevelopActions.undo(_)
    if not LrUndo then
        error("LrUndo is not available in this Lightroom version")
    end

    local ok, err = pcall(function()
        LrUndo.undo()
    end)

    if not ok then
        error("undo failed: " .. tostring(err))
    end

    return { undone = true }
end

function DevelopActions.redo(_)
    if not LrUndo then
        error("LrUndo is not available in this Lightroom version")
    end

    local ok, err = pcall(function()
        LrUndo.redo()
    end)

    if not ok then
        error("redo failed: " .. tostring(err))
    end

    return { redone = true }
end

function DevelopActions.canUndo(_)
    if not LrUndo then
        return { can_undo = false, can_redo = false, note = "LrUndo not available" }
    end

    local canUndoResult = false
    local canRedoResult = false

    pcall(function()
        canUndoResult = LrUndo.canUndo()
    end)
    pcall(function()
        canRedoResult = LrUndo.canRedo()
    end)

    return {
        can_undo = canUndoResult == true,
        can_redo = canRedoResult == true,
    }
end

-- ── Snapshots ─────────────────────────────────────────────────────

local function snapshotsOf(photo)
    local out = {}
    for _, snapshot in ipairs(photo:getDevelopSnapshots() or {}) do
        out[#out + 1] = { id = snapshot.snapshotID, name = snapshot.name }
    end
    return out
end

local function requireSnapshot(photo, params)
    local id = params.snapshot_id
    if id == nil then
        fail("snapshot_id is required")
    end
    for _, snapshot in ipairs(snapshotsOf(photo)) do
        if tostring(snapshot.id) == tostring(id) then
            return snapshot
        end
    end
    fail("Photo " .. photo.localIdentifier .. " has no snapshot " .. tostring(id) .. ". Use list_snapshots.")
end

function DevelopActions.createSnapshot(params)
    local name = ActionUtils.requireString(params, "name")
    local photos, missing = ActionUtils.resolveTargets(params)
    local known = {}
    for _, photo in ipairs(photos) do
        for _, snapshot in ipairs(snapshotsOf(photo)) do
            known[tostring(snapshot.id)] = true
        end
    end
    local done, failures
    ActionUtils.write("MCP Create Snapshot", function()
        done, failures = ActionUtils.eachPhoto(photos, function(photo)
            photo:createDevelopSnapshot(name)
        end)
    end)
    local made = {}
    for _, photo in ipairs(done) do
        local id
        waitFor(function()
            for _, snapshot in ipairs(snapshotsOf(photo)) do
                if not known[tostring(snapshot.id)] then
                    id = snapshot.id
                end
            end
            return id ~= nil
        end, READ_BACK_SECONDS)
        if id then
            made[#made + 1] = { local_id = photo.localIdentifier, snapshot_id = id }
        else
            failures[#failures + 1] = { local_id = photo.localIdentifier, error = "Lightroom shows no new snapshot" }
        end
    end
    if #made == 0 then
        fail("No snapshot was created. " .. tostring(failures[1] and failures[1].error))
    end
    return { created = #made, snapshot_name = name, snapshots = made, failures = failures, missing_ids = missing }
end

function DevelopActions.listSnapshots(params)
    local photo = ActionUtils.resolveOne(params)
    local snapshots = snapshotsOf(photo)
    return { local_id = photo.localIdentifier, count = #snapshots, snapshots = snapshots }
end

function DevelopActions.applySnapshot(params)
    local photo = ActionUtils.resolveOne(params)
    local snapshot = requireSnapshot(photo, params)
    -- Outside Develop, Lightroom ignores this call and the deletion below.
    local changed = changeOpenPhoto("apply_snapshot", photo, function()
        ActionUtils.write("MCP Apply Snapshot", function()
            photo:applyDevelopSnapshot(snapshot.id)
        end)
    end)
    return { applied = changed, note = not changed and UNCHANGED_NOTE or nil, snapshot_id = snapshot.id, snapshot_name = snapshot.name, local_id = photo.localIdentifier }
end

function DevelopActions.deleteSnapshot(params)
    ActionUtils.requireConfirm(params, "Deleting a snapshot")
    local photo = ActionUtils.resolveOne(params)
    local snapshot = requireSnapshot(photo, params)
    local function isGone()
        for _, left in ipairs(snapshotsOf(photo)) do
            if left.id == snapshot.id then
                return false
            end
        end
        return true
    end
    local result = DevelopSession.forEach("delete_snapshot", { photo }, SESSION_BUDGET_SECONDS, function()
        ActionUtils.write("MCP Delete Snapshot", function()
            photo:deleteDevelopSnapshot(snapshot.id)
        end)
        waitFor(isGone, READ_BACK_SECONDS)
        return { status = "applied" }
    end)
    if result.failed > 0 then
        fail(result.results[1].reason)
    end
    if not isGone() then
        fail("Lightroom did not delete snapshot " .. tostring(snapshot.name) .. ".")
    end
    return { deleted = true, snapshot_id = snapshot.id, snapshot_name = snapshot.name, local_id = photo.localIdentifier }
end

-- ── Lightroom Presets ─────────────────────────────────────────────

function DevelopActions.listLrPresets(_)
    local presets = {}

    local ok, err = pcall(function()
        local folders = LrApplication.developPresetFolders()
        if folders then
            for _, folder in ipairs(folders) do
                local folderName = folder:getName()
                local folderPresets = folder:getDevelopPresets() or {}
                for _, preset in ipairs(folderPresets) do
                    presets[#presets + 1] = {
                        uuid = preset:getUuid(),
                        name = preset:getName(),
                        folder = folderName,
                    }
                end
            end
        end
    end)

    if not ok then
        error("listLrPresets failed: " .. tostring(err))
    end

    return {
        count = #presets,
        presets = presets,
    }
end

function DevelopActions.applyLrPreset(params)
    local uuid = ActionUtils.requireString(params, "uuid")
    local ok, preset = LrTasks.pcall(LrApplication.developPresetByUuid, uuid)
    if not ok or not preset then
        fail("No Lightroom preset has the UUID " .. uuid .. ". Use list_lightroom_presets.")
    end
    local amount = params.amount
    if amount ~= nil and (type(amount) ~= "number" or amount < 0 or amount > 200) then
        fail("amount must be between 0 and 200")
    end

    local photos, missing = ActionUtils.resolveTargets(params)
    local applied, failures
    ActionUtils.write("MCP Apply LR Preset", function()
        applied, failures = ActionUtils.eachPhoto(photos, function(photo)
            if amount ~= nil or params.update_ai == true then
                photo:applyDevelopPreset(preset, nil, amount, params.update_ai == true)
            else
                photo:applyDevelopPreset(preset)
            end
        end)
    end)
    if #applied == 0 then
        fail("The preset was not applied to any photo. " .. tostring(failures[1] and failures[1].error))
    end
    return {
        uuid = uuid,
        preset_name = preset:getName(),
        requested = #photos + #missing,
        applied = #applied,
        failures = failures,
        missing_ids = missing,
    }
end

return DevelopActions
