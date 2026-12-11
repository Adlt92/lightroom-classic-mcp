-- Builds the search description used by findPhotos and by smart collections.
-- Criteria names follow Automaat/lightroom-mcp (MIT, see THIRD_PARTY_NOTICES.md).
local ActionUtils = require "ActionUtils"

local SearchQuery = {}

local fail = ActionUtils.fail

local FLAGS = { pick = 1, reject = -1, none = 0 }
local LABELS = { red = 1, yellow = 2, green = 3, blue = 4, purple = 5, none = "none" }
local FILE_TYPES = {
    DNG = true, RAW = true, JPG = true, TIFF = true, PNG = true, PSD = true, PSB = true,
    VIDEO = true, AVIF = true, JXL = true,
}

local function choice(value, choices, name)
    if type(value) ~= "string" or choices[value] == nil then
        local names = {}
        for key in pairs(choices) do names[#names + 1] = key end
        table.sort(names)
        fail(name .. " must be one of: " .. table.concat(names, ", "))
    end
    return choices[value]
end

-- A calendar date, as text and as the noon timestamp of that day.
local function date(value, name)
    local year, month, day = tostring(value):match("^(%d%d%d%d)%-(%d%d)%-(%d%d)$")
    if not year then
        fail(name .. " must look like 2026-12-31")
    end
    local stamp = os.time({ year = tonumber(year), month = tonumber(month), day = tonumber(day), hour = 12 })
    if os.date("%Y-%m-%d", stamp) ~= value then
        fail(name .. " is not a real date: " .. value)
    end
    return value, stamp
end

local function shiftDays(stamp, days)
    return os.date("%Y-%m-%d", stamp + days * 86400)
end

function SearchQuery.build(params)
    local query = { combine = "intersect" }
    local function add(criteria, operation, value, value2)
        query[#query + 1] = { criteria = criteria, operation = operation, value = value, value2 = value2 }
    end
    local function text(name, criteria, operation)
        if params[name] ~= nil then
            add(criteria, operation, ActionUtils.requireString(params, name))
        end
    end
    local function range(low, high, criteria)
        if params[low] ~= nil and params[high] ~= nil then
            add(criteria, "in", params[low], params[high])
        elseif params[low] ~= nil then
            add(criteria, ">=", params[low])
        elseif params[high] ~= nil then
            add(criteria, "<=", params[high])
        end
    end

    text("filename", "filename", "any")
    text("text", "all", "all")
    text("camera", "camera", "==")
    text("lens", "lens", "==")
    text("folder", "folder", "all")
    text("collection", "collection", "all")
    for _, keyword in ipairs(params.keywords or {}) do
        add("keywords", "all", tostring(keyword))
    end
    range("min_rating", "max_rating", "rating")
    range("min_iso", "max_iso", "isoSpeedRating")
    range("min_focal_length", "max_focal_length", "focalLength")

    if params.start_date and params.end_date then
        local first, firstStamp = date(params.start_date, "start_date")
        local last, lastStamp = date(params.end_date, "end_date")
        if firstStamp > lastStamp then
            fail("start_date must not be after end_date")
        end
        add("captureTime", "in", first, last)
    elseif params.start_date then
        local _, stamp = date(params.start_date, "start_date")
        add("captureTime", ">", shiftDays(stamp, -1))
    elseif params.end_date then
        local _, stamp = date(params.end_date, "end_date")
        add("captureTime", "<", shiftDays(stamp, 1))
    end

    if params.flag ~= nil then
        add("pick", "==", choice(params.flag, FLAGS, "flag"))
    end
    if params.label ~= nil then
        add("labelColor", "==", choice(params.label, LABELS, "label"))
    end
    if params.file_type ~= nil then
        choice(params.file_type, FILE_TYPES, "file_type")
        add("fileFormat", "==", params.file_type)
    end
    if params.edited ~= nil then
        add("hasAdjustments", params.edited and "isTrue" or "isFalse", params.edited == true)
    end

    return query
end

return SearchQuery
