-- Guided Upright: two to four lines that should be straight, the way the user draws
-- them in Develop. Lightroom keeps each one as UprightFourSegments_<n> = "x1,y1,x2,y2",
-- in the frame of the stored file before any crop, and computes the correction itself
-- (UprightTransform_5) only for the photo open in Develop, once Guided is chosen there.
-- How Lightroom stores them was found by Automaat/lightroom-mcp (MIT).

local LrDevelopController = import "LrDevelopController"
local LrTasks = import "LrTasks"

local ActionUtils = require "ActionUtils"
local DevelopSession = require "DevelopSession"

local UprightActions = {}

local fail = ActionUtils.fail
local waitFor = DevelopSession.waitFor

local GUIDED = 5
local MAX_GUIDES = 4
local TRANSFORM = "UprightTransform_5"
local SAVE_SECONDS = 3
local COMPUTE_SECONDS = 7
local BUDGET_SECONDS = 120
local TOLERANCE = 1e-6
-- Choosing Guided sets these to 0, as Lightroom's own buttons do. Kept to put them back.
local SLIDERS = {
    "PerspectiveVertical", "PerspectiveHorizontal", "PerspectiveRotate", "PerspectiveScale",
    "PerspectiveAspect", "PerspectiveX", "PerspectiveY",
}

local function segmentKey(index)
    return "UprightFourSegments_" .. (index - 1)
end

local function settingsOf(photo)
    return photo:getDevelopSettings() or {}
end

local function write(photo, settings, name)
    ActionUtils.getCatalog():withWriteAccessDo(name, function()
        photo:applyDevelopSettings(settings, name)
    end)
end

local function parseSegment(text)
    if type(text) ~= "string" then return nil end
    local values = {}
    for part in text:gmatch("[^,]+") do values[#values + 1] = tonumber(part) end
    return #values == 4 and values or nil
end

local function readGuides(params)
    local guides = params.guides
    if type(guides) ~= "table" or #guides < 2 or #guides > MAX_GUIDES then
        fail("guides must hold 2 to 4 lines")
    end
    local segments = {}
    for index, guide in ipairs(guides) do
        if type(guide) ~= "table" or #guide ~= 4 then
            fail("guide " .. index .. " must be [x1, y1, x2, y2]")
        end
        for _, value in ipairs(guide) do
            if type(value) ~= "number" or value ~= value or value < 0 or value > 1 then
                fail("guide " .. index .. " needs numbers from 0 to 1")
            end
        end
        segments[index] = guide
    end
    return segments
end

local function guidesKept(settings, segments)
    if settings.PerspectiveUpright ~= GUIDED or settings.UprightFourSegmentsCount ~= #segments then
        return false
    end
    for index, segment in ipairs(segments) do
        local kept = parseSegment(settings[segmentKey(index)])
        if not kept then return false end
        for k = 1, 4 do
            if math.abs(kept[k] - segment[k]) > TOLERANCE then return false end
        end
    end
    return true
end

local function snapshot(settings)
    local saved = {
        PerspectiveUpright = settings.PerspectiveUpright or 0,
        UprightFourSegmentsCount = settings.UprightFourSegmentsCount or 0,
        [TRANSFORM] = settings[TRANSFORM] or "",
    }
    for index = 1, MAX_GUIDES do saved[segmentKey(index)] = settings[segmentKey(index)] or "" end
    for _, key in ipairs(SLIDERS) do saved[key] = settings[key] end
    return saved
end

local function chooseGuided()
    return LrTasks.pcall(LrDevelopController.setValue, "PerspectiveUpright", GUIDED)
end

function UprightActions.setGuides(params)
    DevelopSession.requireFunctions({ "setValue" }, "13.3")
    local segments = readGuides(params)
    local photo = ActionUtils.resolveOne(params)
    local wanted = { PerspectiveUpright = GUIDED, UprightFourSegmentsCount = #segments, [TRANSFORM] = "" }
    for index, segment in ipairs(segments) do
        wanted[segmentKey(index)] = string.format("%.9f,%.9f,%.9f,%.9f", unpack(segment))
    end
    if params.constrain_crop ~= nil then
        wanted.CropConstrainToWarp = params.constrain_crop and 1 or 0
    end

    local result = DevelopSession.forEach("upright_guides", { photo }, BUDGET_SECONDS, function()
        local before = settingsOf(photo)
        if guidesKept(before, segments) and (before[TRANSFORM] or "") ~= "" then
            return { status = "unchanged", guide_count = #segments }
        end
        local saved = snapshot(before)
        write(photo, wanted, "MCP Upright guides")
        local failure
        if not waitFor(function() return guidesKept(settingsOf(photo), segments) end, SAVE_SECONDS) then
            failure = "Lightroom did not keep the guides"
        else
            local function computed()
                local settings = settingsOf(photo)
                return guidesKept(settings, segments) and (settings[TRANSFORM] or "") ~= ""
            end
            -- Lightroom can miss the first choice while the photo is still opening.
            local done = false
            for _ = 1, 2 do
                chooseGuided()
                if waitFor(computed, COMPUTE_SECONDS) then
                    done = true
                    break
                end
            end
            if not done then
                failure = "Lightroom did not compute the correction. It only works on the photo in front "
                    .. "in Develop: bring Lightroom to the front and try again"
            end
        end
        if failure then
            write(photo, saved, "MCP Upright guides (put back)")
            return { status = "failed", reason = failure .. ". The previous Upright settings were put back." }
        end
        return { status = "applied", guide_count = #segments }
    end)
    return result.results[1]
end

return UprightActions
