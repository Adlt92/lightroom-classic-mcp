-- Writes masks in the format Lightroom stores them, which Adobe does not document.
--
-- The server builds the masks. Here they are written, read back, and removed again when
-- Lightroom did not keep them as sent. The order of steps and the fields Lightroom
-- rewrites by itself follow Automaat/lightroom-mcp (MIT, see THIRD_PARTY_NOTICES.md).
local LrApplication = import "LrApplication"
local LrDate = import "LrDate"
local LrTasks = import "LrTasks"

local ActionUtils = require "ActionUtils"
local DevelopSession = require "DevelopSession"

local MaskWrite = {}

local fail = ActionUtils.fail
local waitFor = DevelopSession.waitFor

local KEY = "MaskGroupBasedCorrections"
-- The versions where writing masks was checked on a throwaway catalog. Adobe does not document
-- the format, and a later version may store masks another way.
local FIRST_TESTED = { 15, 0 }
local LAST_TESTED = { 16, 1 }
local TESTED_PROCESS = { ["15.4"] = true }
local READ_BACK_SECONDS = 4
-- Busy with other photos, Lightroom has taken twelve seconds to give a new mask its ID.
local ID_SECONDS = 20
local RENDER_SECONDS = 5
local RENDER_EDGE = 1024
local COMPUTE_SECONDS = 120
local TOLERANCE = 0.0001

-- Lightroom fills or rewrites these.
local DERIVED = {
    MaskID = true, MaskSyncID = true, CorrectionID = true, CorrectionSyncID = true, MaskValue = true,
    CorrectionReferenceX = true, CorrectionReferenceY = true, Dabs = true, Flipped = true, MaskName = true,
}
-- Sliders that do not rest at 0. Lightroom leaves them out then, once the photo is in Develop.
local AT_REST = { LocalColorGradeBlending = 50, LocalCurveRefineSaturation = 100 }
-- Values that Lightroom stores as text.
local TEXT_NUMBERS = { LumRange = true, DepthRange = true, PointModels = true }

local function masksOf(photo)
    local settings = photo:getDevelopSettings() or {}
    local groups = settings[KEY]
    return type(groups) == "table" and groups or {}, tostring(settings.ProcessVersion)
end

local function checkVersions(process)
    local version = LrApplication.versionTable()
    local number = (version.major or 0) * 100 + (version.minor or 0)
    if number < FIRST_TESTED[1] * 100 + FIRST_TESTED[2] or number > LAST_TESTED[1] * 100 + LAST_TESTED[2] then
        fail("Masks are only written in Lightroom Classic " .. table.concat(FIRST_TESTED, ".") .. " to "
            .. table.concat(LAST_TESTED, ".") .. ", where this plugin was tested. This is version "
            .. tostring(version.major) .. "." .. tostring(version.minor) .. ". Reading masks still works. "
            .. "Nothing was changed.")
    end
    if not TESTED_PROCESS[process] then
        fail("This photo uses process version " .. process .. ". Update it to the current one first "
            .. "(update_process_version). Nothing was changed.")
    end
end

local function idsOf(groups)
    local ids = {}
    for index, group in ipairs(groups) do
        ids[index] = tostring(group.CorrectionID)
    end
    return ids
end

-- Writing a color range with more than one sample crashes Lightroom, then again each time
-- it opens the catalog. The user can make one by hand, and it must then be left alone.
function MaskWrite.refuseManySamples(groups)
    for _, group in ipairs(type(groups) == "table" and groups or {}) do
        for _, component in ipairs(group.CorrectionMasks or {}) do
            local range = component.CorrectionRangeMask
            if type(range) == "table" and type(range.PointModels) == "table" and #range.PointModels > 1 then
                fail("The mask \"" .. tostring(group.CorrectionName) .. "\" has a color range with several "
                    .. "samples, and Lightroom crashes when a plugin writes one. Nothing was changed.")
            end
        end
    end
end

-- The masks the server worked from must still be the ones on the photo.
local function checkUnchanged(groups, expected)
    local ids = idsOf(groups)
    if table.concat(ids, ",") ~= table.concat(expected or {}, ",") then
        fail("The masks of this photo changed in the meantime. Read them again. Nothing was changed.")
    end
end

local function numbersIn(text)
    local numbers = {}
    for token in tostring(text):gmatch("[%d%.%-]+") do
        numbers[#numbers + 1] = tonumber(token)
    end
    return numbers
end

local function different(wanted, actual, name)
    if type(wanted) == "number" and type(actual) == "number" then
        return math.abs(wanted - actual) > TOLERANCE * math.max(1, math.abs(wanted))
    end
    if TEXT_NUMBERS[name] and type(wanted) == "string" then
        local a, b = numbersIn(wanted), numbersIn(actual)
        for index, value in ipairs(a) do
            if b[index] == nil or math.abs(value - b[index]) > TOLERANCE then return true end
        end
        return false
    end
    -- Lightroom leaves out what is at rest.
    if actual == nil then
        return not (wanted == false or wanted == (AT_REST[name] or 0))
    end
    return wanted ~= actual
end

local function dabCount(dabs)
    local count = 0
    for _, dab in ipairs(dabs or {}) do
        if tostring(dab):sub(1, 1) == "d" then count = count + 1 end
    end
    return count
end

-- Adds to problems what differs between a value sent and the one read back.
local function compare(wanted, actual, where, problems)
    for name, value in pairs(wanted) do
        local at = where .. "." .. tostring(name)
        if name == "Dabs" then
            if dabCount(value) ~= dabCount(actual.Dabs) then
                problems[#problems + 1] = at
            end
        elseif not DERIVED[name] then
            if type(value) == "table" then
                if type(actual[name]) ~= "table" or #value ~= #actual[name] then
                    problems[#problems + 1] = at
                elseif name == "PointModels" then
                    if different(value[1], actual[name][1], name) then problems[#problems + 1] = at end
                elseif value.What == "Mask/Image" then
                    if actual[name].What ~= value.What or actual[name].MaskSubType ~= value.MaskSubType then
                        problems[#problems + 1] = at
                    end
                else
                    compare(value, actual[name], at, problems)
                end
            elseif different(value, actual[name], name) then
                problems[#problems + 1] = at
            end
        end
    end
    return problems
end

local function store(photo, groups, historyName)
    ActionUtils.write(historyName, function()
        photo:applyDevelopSettings({ [KEY] = groups }, historyName)
    end)
end

-- Until Lightroom has given IDs, it only repeats what was sent.
local function identified(groups)
    for _, group in ipairs(groups) do
        if not group.CorrectionID then return false end
        for _, component in ipairs(group.CorrectionMasks or {}) do
            if not component.MaskID then return false end
        end
    end
    return true
end

-- Lightroom gives the IDs when it renders the photo, and by itself it only renders what is on
-- screen. Asking for a preview makes it render the others.
local function waitForIds(photo)
    local request -- Lightroom cancels a request whose object is no longer referenced.
    local deadline = LrDate.currentTime() + ID_SECONDS
    repeat
        if not DevelopSession.isOpen(photo) then
            local ok, made = LrTasks.pcall(function()
                return photo:requestJpegThumbnail(RENDER_EDGE, RENDER_EDGE, function() end)
            end)
            request = ok and made or request
        end
        if waitFor(function() return identified((masksOf(photo))) end, RENDER_SECONDS) then
            return true
        end
    until LrDate.currentTime() >= deadline
    return false
end

local function kept(photo, groups)
    waitForIds(photo)
    local problems
    waitFor(function()
        local now = masksOf(photo)
        problems = #now == #groups and compare(groups, now, "masks", {}) or { "number of masks" }
        return #problems == 0
    end, READ_BACK_SECONDS)
    return #problems == 0, problems
end

local function putBack(photo, before, reason)
    store(photo, before, "MCP Put Masks Back")
    if kept(photo, before) then
        fail(reason .. " The masks were put back as they were.")
    end
    fail(reason .. " Lightroom did not confirm that the previous masks are back: check this photo.")
end

-- computed, failed or pending, for one AI component.
local function stateOf(component)
    if type(component.ErrorReason) == "number" and component.ErrorReason ~= 0 then
        return "failed"
    end
    if type(component.MaskDigest) == "string" and component.MaskDigest ~= "" then
        return "computed"
    end
    return "pending"
end

local function aiParts(groups)
    local pending, failed = 0, {}
    for _, group in ipairs(groups) do
        for _, component in ipairs(group.CorrectionMasks or {}) do
            if component.What == "Mask/Image" then
                local state = stateOf(component)
                if state == "pending" then
                    pending = pending + 1
                elseif state == "failed" then
                    failed[#failed + 1] = tostring(component.MaskName)
                end
            end
        end
    end
    return pending, failed
end

-- params.masks: the masks the photo must have, in order. Each is { keep = mask_id } for
-- one that does not change, or a whole mask. params.expected_ids: those read before.
function MaskWrite.write(params)
    local photo = ActionUtils.resolveOne(params)
    if type(params.masks) ~= "table" then
        fail("masks is required")
    end
    local before, process = masksOf(photo)
    checkVersions(process)
    checkUnchanged(before, params.expected_ids)

    local byId = {}
    for _, group in ipairs(before) do
        byId[tostring(group.CorrectionID)] = group
    end
    local groups = {}
    for index, item in ipairs(params.masks) do
        groups[index] = item.keep and byId[tostring(item.keep)] or item
        if item.keep and not byId[tostring(item.keep)] then
            fail("This photo has no mask " .. tostring(item.keep) .. ". Nothing was changed.")
        end
    end

    MaskWrite.refuseManySamples(groups)

    local historyName = type(params.history_name) == "string" and params.history_name or "MCP Masks"
    local _, failedBefore = aiParts(before)
    store(photo, groups, historyName)
    local ok, problems = kept(photo, groups)
    if not ok then
        putBack(photo, before, "Lightroom did not keep the masks as sent (" .. table.concat(problems, ", ", 1,
            math.min(#problems, 4)) .. ").")
    end

    local pending = aiParts(masksOf(photo))
    if pending > 0 then
        if type(photo.updateAISettings) ~= "function" then
            putBack(photo, before, "This Lightroom cannot compute AI masks.")
        end
        ActionUtils.write("MCP Compute Masks", function() photo:updateAISettings() end)
        local failed
        local done = waitFor(function()
            pending, failed = aiParts(masksOf(photo))
            return pending == 0
        end, COMPUTE_SECONDS)
        if done and #failed > #failedBefore then
            putBack(photo, before, "Lightroom found nothing for: " .. table.concat(failed, ", ") .. ".")
        end
        -- Writing while Lightroom still computes can freeze it, so a slow mask stays.
    end
    return {
        local_id = photo.localIdentifier,
        pending = pending,
        masks = masksOf(photo),
    }
end

function MaskWrite.deleteEmpty(params)
    local catalog = ActionUtils.getCatalog()
    if type(catalog.deleteAllEmptyMasks) ~= "function" then
        fail("This needs Lightroom Classic 14.0 or later.")
    end
    local photos, missing = ActionUtils.resolveTargets(params)
    local before, removed = {}, {}
    for _, photo in ipairs(photos) do
        before[photo] = #masksOf(photo)
    end
    ActionUtils.write("MCP Delete Empty Masks", function()
        catalog:deleteAllEmptyMasks(photos)
    end)
    waitFor(function()
        removed = {}
        for _, photo in ipairs(photos) do
            local count = before[photo] - #masksOf(photo)
            if count > 0 then
                removed[#removed + 1] = { local_id = photo.localIdentifier, removed = count }
            end
        end
        return #removed > 0
    end, READ_BACK_SECONDS)
    return { checked = #photos, photos = removed, missing_ids = missing }
end

return MaskWrite
