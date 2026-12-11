local LrTasks = import "LrTasks"

local ActionUtils = require "ActionUtils"

local MetadataActions = {}

local fail = ActionUtils.fail

local COLORS = { red = true, yellow = true, green = true, blue = true, purple = true, none = true }

-- Argument name -> Lightroom field.
local TEXT_FIELDS = {
    title = "title",
    caption = "caption",
    headline = "headline",
    creator = "creator",
    copyright = "copyright",
    alt_text = "altTextAccessibility",
    sublocation = "location",
    city = "city",
    state_province = "stateProvince",
    country = "country",
    iso_country_code = "isoCountryCode",
    instructions = "instructions",
    job_identifier = "jobIdentifier",
    source = "source",
}

-- Lightroom only gives the alt text through the raw call.
local function readText(photo, key)
    if key == "altTextAccessibility" then
        return photo:getRawMetadata(key) or ""
    end
    return photo:getFormattedMetadata(key) or ""
end

-- Writes to each photo, then reads back: Lightroom can accept a value and not
-- keep it. check(photo) returns true when the photo holds the new value.
local function writeAndCheck(params, change, check)
    local photos, missing = ActionUtils.resolveTargets(params)
    local done, failures
    ActionUtils.write("MCP Set Metadata", function()
        done, failures = ActionUtils.eachPhoto(photos, change)
    end)
    local updated = {}
    for _, photo in ipairs(done) do
        if check(photo) then
            updated[#updated + 1] = photo.localIdentifier
        else
            failures[#failures + 1] = {
                local_id = photo.localIdentifier,
                error = "Lightroom did not keep the new value",
            }
        end
    end
    if #updated == 0 then
        fail("No photo was changed. " .. tostring(failures[1] and failures[1].error))
    end
    return {
        requested = #photos + #missing,
        updated = #updated,
        updated_ids = updated,
        failures = failures,
        missing_ids = missing,
    }
end

local function wholeNumber(params, name, low, high)
    local value = tonumber(params[name])
    if not value or value % 1 ~= 0 or value < low or value > high then
        fail(name .. " must be a whole number from " .. low .. " to " .. high)
    end
    return value
end

function MetadataActions.setRating(params)
    local rating = wholeNumber(params, "rating", 0, 5)
    -- Lightroom refuses 0: a photo without stars has no rating at all.
    local stored = rating > 0 and rating or nil
    local result = writeAndCheck(params,
        function(photo) photo:setRawMetadata("rating", stored) end,
        function(photo) return (photo:getRawMetadata("rating") or 0) == rating end)
    result.rating = rating
    return result
end

function MetadataActions.setLabel(params)
    if type(params.label) ~= "string" then
        fail("label is required")
    end
    local color = params.label:lower()
    if color == "" then
        color = "none"
    end
    local result
    if COLORS[color] then
        result = writeAndCheck(params,
            function(photo) photo:setRawMetadata("colorNameForLabel", color) end,
            function(photo) return ActionUtils.labelOf(photo:getRawMetadata("colorNameForLabel")) == color end)
    else
        -- A label text from the user's own label set.
        result = writeAndCheck(params,
            function(photo) photo:setRawMetadata("label", params.label) end,
            function(photo) return photo:getFormattedMetadata("label") == params.label end)
    end
    result.label = params.label
    return result
end

function MetadataActions.setPickStatus(params)
    local status = wholeNumber(params, "status", -1, 1)
    local result = writeAndCheck(params,
        function(photo) photo:setRawMetadata("pickStatus", status) end,
        function(photo) return (photo:getRawMetadata("pickStatus") or 0) == status end)
    result.status = status
    return result
end

local function setText(params, fields)
    local keys = {}
    for name, value in pairs(fields) do
        local key = TEXT_FIELDS[name]
        if not key then
            local names = {}
            for known in pairs(TEXT_FIELDS) do names[#names + 1] = known end
            table.sort(names)
            fail("Unknown field " .. tostring(name) .. ". Available: " .. table.concat(names, ", "))
        end
        if type(value) ~= "string" then
            fail(name .. " must be text")
        end
        keys[key] = value
    end
    if next(keys) == nil then
        fail("Give at least one field to set.")
    end
    return writeAndCheck(params, function(photo)
        for key, value in pairs(keys) do
            photo:setRawMetadata(key, value)
        end
    end, function(photo)
        for key, value in pairs(keys) do
            if readText(photo, key) ~= value then
                return false
            end
        end
        return true
    end)
end

function MetadataActions.setTitle(params)
    return setText(params, { title = params.title or fail("title is required") })
end

function MetadataActions.setCaption(params)
    return setText(params, { caption = params.caption or fail("caption is required") })
end

function MetadataActions.setFields(params)
    return setText(params, type(params.fields) == "table" and params.fields or {})
end

function MetadataActions.getFields(params)
    local photo = ActionUtils.resolveOne(params)
    local fields = {}
    for name, key in pairs(TEXT_FIELDS) do
        local ok, value = LrTasks.pcall(readText, photo, key)
        if ok and value ~= "" then
            fields[name] = value
        end
    end
    local gps = photo:getRawMetadata("gps")
    return {
        photo = ActionUtils.summaries({ photo })[1],
        fields = fields,
        keywords = MetadataActions.keywordPaths(photo),
        gps = gps and {
            latitude = gps.latitude,
            longitude = gps.longitude,
            altitude = photo:getRawMetadata("gpsAltitude"),
        } or nil,
    }
end

function MetadataActions.setGps(params)
    local clear = params.clear == true
    local latitude, longitude, altitude = tonumber(params.latitude), tonumber(params.longitude), tonumber(params.altitude)
    if not clear and (not latitude or not longitude or math.abs(latitude) > 90 or math.abs(longitude) > 180) then
        fail("latitude must be between -90 and 90, and longitude between -180 and 180")
    end
    return writeAndCheck(params, function(photo)
        if clear then
            photo:setRawMetadata("gps", nil)
            return
        end
        photo:setRawMetadata("gps", { latitude = latitude, longitude = longitude })
        if altitude then
            photo:setRawMetadata("gpsAltitude", altitude)
        end
    end, function(photo)
        local gps = photo:getRawMetadata("gps")
        if clear then
            return gps == nil
        end
        return gps ~= nil and math.abs(gps.latitude - latitude) < 0.0001 and math.abs(gps.longitude - longitude) < 0.0001
    end)
end

-- ── Keywords ──────────────────────────────────────────────────────

local function splitPath(path)
    local parts = {}
    for raw in tostring(path):gmatch("[^>]+") do
        local part = raw:gsub("^%s+", ""):gsub("%s+$", "")
        if part ~= "" then
            parts[#parts + 1] = part
        end
    end
    return parts
end

local function pathOf(keyword)
    local names = {}
    while keyword do
        table.insert(names, 1, keyword:getName())
        keyword = keyword:getParent()
    end
    return table.concat(names, " > ")
end

function MetadataActions.keywordPaths(photo)
    local paths = {}
    for _, keyword in ipairs(photo:getRawMetadata("keywords") or {}) do
        paths[#paths + 1] = pathOf(keyword)
    end
    table.sort(paths)
    return paths
end

local function requireKeywords(params)
    if type(params.keywords) ~= "table" or #params.keywords == 0 then
        fail("keywords must hold at least one keyword")
    end
    return params.keywords
end

-- Each level gets its own write gate: a keyword is not usable as a parent
-- until the gate that created it has closed.
local function ensureKeyword(path)
    local parts = splitPath(path)
    if #parts == 0 then
        fail("\"" .. tostring(path) .. "\" is not a keyword")
    end
    local keyword
    for _, name in ipairs(parts) do
        local parent = keyword
        ActionUtils.write("MCP Create Keyword", function()
            keyword = ActionUtils.getCatalog():createKeyword(name, {}, true, parent, true)
        end)
        if not keyword then
            fail("Lightroom did not create the keyword " .. name)
        end
    end
    return keyword
end

function MetadataActions.addKeywords(params)
    local requested = requireKeywords(params)
    local photos, missing = ActionUtils.resolveTargets(params)
    local keywords = {}
    for i, path in ipairs(requested) do
        keywords[i] = ensureKeyword(path)
    end
    local done, failures
    ActionUtils.write("MCP Add Keywords", function()
        done, failures = ActionUtils.eachPhoto(photos, function(photo)
            for _, keyword in ipairs(keywords) do
                photo:addKeyword(keyword)
            end
        end)
    end)
    if #done == 0 then
        fail("No photo was changed. " .. tostring(failures[1] and failures[1].error))
    end
    return {
        photo_count = #done,
        keyword_count = #keywords,
        updated_ids = ActionUtils.idsOf(done),
        failures = failures,
        missing_ids = missing,
    }
end

-- Looks at the keywords the photos carry, so nested ones are found too. A
-- plain name matches at any level; "A > B" matches that exact path.
function MetadataActions.removeKeywords(params)
    local requested = requireKeywords(params)
    local photos, missing = ActionUtils.resolveTargets(params)
    local wanted, unmatched = {}, {}
    for _, path in ipairs(requested) do
        local key = table.concat(splitPath(path), " > "):lower()
        wanted[key] = true
        unmatched[key] = path
    end

    local removed, done, failures = 0, nil, nil
    ActionUtils.write("MCP Remove Keywords", function()
        done, failures = ActionUtils.eachPhoto(photos, function(photo)
            for _, keyword in ipairs(photo:getRawMetadata("keywords") or {}) do
                local path, name = pathOf(keyword):lower(), keyword:getName():lower()
                local key = wanted[path] and path or (wanted[name] and name)
                if key then
                    photo:removeKeyword(keyword)
                    removed = removed + 1
                    unmatched[key] = nil
                end
            end
        end)
    end)
    local notFound = {}
    for _, path in pairs(unmatched) do
        notFound[#notFound + 1] = path
    end
    return {
        photo_count = #done,
        removed = removed,
        not_found = notFound,
        failures = failures,
        missing_ids = missing,
    }
end

function MetadataActions.listKeywords(params)
    local filter = type(params.filter) == "string" and params.filter:lower() or nil
    local limit = math.max(1, math.floor(tonumber(params.limit) or 500))
    local out, total = {}, 0
    local function walk(keywords, prefix)
        for _, keyword in ipairs(keywords or {}) do
            local path = prefix .. keyword:getName()
            if not filter or path:lower():find(filter, 1, true) then
                total = total + 1
                if #out < limit then
                    out[#out + 1] = path
                end
            end
            walk(keyword:getChildren(), path .. " > ")
        end
    end
    walk(ActionUtils.getCatalog():getKeywords(), "")
    return { total = total, returned = #out, keywords = out }
end

-- ── Rotation ──────────────────────────────────────────────────────

local function rotate(direction, method)
    return function(params)
        local photos, missing = ActionUtils.resolveTargets(params)
        local done, failures
        ActionUtils.write("MCP Rotate", function()
            done, failures = ActionUtils.eachPhoto(photos, function(photo)
                photo[method](photo)
            end)
        end)
        if #done == 0 then
            fail("No photo was rotated. " .. tostring(failures[1] and failures[1].error))
        end
        return { rotated = #done, direction = direction, failures = failures, missing_ids = missing }
    end
end

MetadataActions.rotateLeft = rotate("left", "rotateLeft")
MetadataActions.rotateRight = rotate("right", "rotateRight")

return MetadataActions
