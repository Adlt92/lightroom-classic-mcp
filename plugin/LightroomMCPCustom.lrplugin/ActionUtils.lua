local LrApplication = import "LrApplication"
local LrFileUtils = import "LrFileUtils"
local LrTasks = import "LrTasks"

local ActionUtils = {}

local WRITE_TIMEOUT_SECONDS = 20
local LOCK_TIMEOUT_SECONDS = 20

local RAW_SUMMARY_KEYS = {
    "path", "uuid", "rating", "colorNameForLabel", "pickStatus", "fileFormat", "isVirtualCopy",
    "dateTimeOriginalISO8601",
}
local FORMATTED_SUMMARY_KEYS = {
    "fileName", "focalLength", "aperture", "shutterSpeed",
    "isoSpeedRating", "cameraModel", "lens", "dimensions", "copyName",
}

-- Errors meant for the person reading them carry no file name or line number.
function ActionUtils.fail(message)
    error(message, 0)
end

local fail = ActionUtils.fail

function ActionUtils.getCatalog()
    return LrApplication.activeCatalog()
end

-- The .lrcat path. Photo, collection and snapshot IDs only mean something in
-- the catalog they were read from.
function ActionUtils.catalogPath()
    local ok, path = pcall(function()
        return LrApplication.activeCatalog():getPath()
    end)
    if ok and type(path) == "string" then
        return path
    end
    return nil
end

function ActionUtils.requireConfirm(params, what)
    if not params or params.confirm ~= true then
        fail(what .. " needs confirm=true. Ask the user before doing this.")
    end
end

function ActionUtils.requireString(params, name)
    local value = params and params[name]
    if type(value) ~= "string" or value == "" then
        fail(name .. " is required")
    end
    return value
end

-- On Windows, Lightroom 16.0 finds a file written with / but refuses to import it. Found by
-- Automaat/lightroom-mcp (MIT).
function ActionUtils.nativePath(path)
    if WIN_ENV and type(path) == "string" then
        return (path:gsub("/", "\\"))
    end
    return path
end

-- Waits for the catalog instead of failing at once when Lightroom is busy.
function ActionUtils.write(actionName, fn)
    local catalog = ActionUtils.getCatalog()
    local status = catalog:withWriteAccessDo(actionName, fn, { timeout = WRITE_TIMEOUT_SECONDS })
    if status ~= nil and status ~= "executed" then
        fail("Lightroom did not give write access within " .. WRITE_TIMEOUT_SECONDS
            .. "s (" .. tostring(status) .. "). Nothing was changed. Check Lightroom for an open dialog.")
    end
end

-- getPhotoByLocalId can return an object for an ID that does not exist, so a
-- photo only counts once the catalog gives it a uuid.
local function existing(catalog, candidates)
    if #candidates == 0 then
        return {}
    end
    local raw = catalog:batchGetRawMetadata(candidates, { "uuid" }) or {}
    local found = {}
    for _, photo in ipairs(candidates) do
        if raw[photo] and raw[photo].uuid ~= nil then
            found[photo] = true
        end
    end
    return found
end

local function lookUp(catalog, ids)
    local byId = {}
    if type(catalog.getPhotoByLocalId) == "function" then
        local candidates, idOf = {}, {}
        for _, id in ipairs(ids) do
            local ok, photo = LrTasks.pcall(function()
                return catalog:getPhotoByLocalId(id)
            end)
            if ok and photo then
                candidates[#candidates + 1] = photo
                idOf[photo] = id
            end
        end
        for photo in pairs(existing(catalog, candidates)) do
            byId[idOf[photo]] = photo
        end
        return byId
    end

    local wanted = {}
    for _, id in ipairs(ids) do
        wanted[id] = true
    end
    for _, photo in ipairs(catalog:getAllPhotos()) do
        if wanted[photo.localIdentifier] then
            byId[photo.localIdentifier] = photo
        end
    end
    return byId
end

-- Photos from explicit IDs. Returns the photos found and the IDs that were not.
function ActionUtils.photosByIds(rawIds)
    if type(rawIds) ~= "table" or #rawIds == 0 then
        fail("local_ids is empty. Pass at least one photo ID, or leave it out to use the selection.")
    end

    local ids, seen = {}, {}
    for _, raw in ipairs(rawIds) do
        local id = tonumber(raw)
        if not id or id % 1 ~= 0 or id <= 0 then
            fail("local_ids must contain positive whole numbers, got " .. tostring(raw))
        end
        if not seen[id] then
            seen[id] = true
            ids[#ids + 1] = id
        end
    end

    local byId = lookUp(ActionUtils.getCatalog(), ids)
    local photos, missing = {}, {}
    for _, id in ipairs(ids) do
        if byId[id] then
            photos[#photos + 1] = byId[id]
        else
            missing[#missing + 1] = id
        end
    end
    return photos, missing
end

-- The photos a command acts on. Without IDs, only a real selection counts:
-- when nothing is selected, catalog:getTargetPhotos() returns every photo in
-- the filmstrip, and a write would hit all of them.
function ActionUtils.resolveTargets(params)
    if params and params.local_ids ~= nil then
        local photos, missing = ActionUtils.photosByIds(params.local_ids)
        if #photos == 0 then
            fail("None of the local_ids exist in the open catalog: " .. table.concat(missing, ", "))
        end
        return photos, missing
    end

    local catalog = ActionUtils.getCatalog()
    if not catalog:getTargetPhoto() then
        fail("No photo is selected in Lightroom. Select one, or pass local_ids.")
    end
    return catalog:getTargetPhotos() or {}, {}
end

-- One photo: the given ID, or the active photo of the selection.
function ActionUtils.resolveOne(params)
    if params and params.local_id ~= nil then
        return ActionUtils.resolveTargets({ local_ids = { params.local_id } })[1]
    end
    if params and params.local_ids ~= nil then
        return ActionUtils.resolveTargets(params)[1]
    end
    local photo = ActionUtils.getCatalog():getTargetPhoto()
    if not photo then
        fail("No photo is selected in Lightroom. Select one, or pass a photo ID.")
    end
    return photo
end

-- A photo whose file is away can look locked for another reason, and is left to the caller.
local function isLocked(photo)
    if type(photo.isAvailableForEditing) ~= "function" then
        return false
    end
    local ok, locked = LrTasks.pcall(function()
        return photo:isAvailableForEditing() == false
            and LrFileUtils.exists(photo:getRawMetadata("path")) ~= false
    end)
    return ok and locked
end

-- Lightroom locks a photo while it computes AI work for it in the background. What is
-- written meanwhile can be lost, so wait for the end (Lightroom 15.3 and later).
function ActionUtils.waitUntilFree(photos)
    local waited = 0
    while true do
        local locked = {}
        for _, photo in ipairs(photos) do
            if isLocked(photo) then locked[#locked + 1] = photo.localIdentifier end
        end
        if #locked == 0 then return end
        if waited >= LOCK_TIMEOUT_SECONDS then
            fail("Lightroom is still computing AI edits in the background for photo "
                .. table.concat(locked, ", ") .. ". Nothing was changed. Try again in a moment.")
        end
        LrTasks.sleep(0.5)
        waited = waited + 0.5
    end
end

-- Runs fn on each photo inside the open write gate, one failure at a time.
function ActionUtils.eachPhoto(photos, fn)
    local done, failures = {}, {}
    for _, photo in ipairs(photos) do
        local ok, err = LrTasks.pcall(fn, photo)
        if ok then
            done[#done + 1] = photo
        else
            failures[#failures + 1] = { local_id = photo.localIdentifier, error = tostring(err) }
        end
    end
    return done, failures
end

function ActionUtils.idsOf(photos)
    local ids = {}
    for i, photo in ipairs(photos) do
        ids[i] = photo.localIdentifier
    end
    return ids
end

-- Lightroom calls a photo without a color label "gray".
function ActionUtils.labelOf(colorName)
    return (colorName == nil or colorName == "" or colorName == "gray") and "none" or colorName
end

local function summaryFrom(photo, raw, formatted)
    return {
        local_id = photo.localIdentifier,
        path = raw.path,
        file_name = formatted.fileName,
        file_format = raw.fileFormat,
        rating = raw.rating or 0,
        label = ActionUtils.labelOf(raw.colorNameForLabel),
        pick_status = raw.pickStatus,
        capture_time = raw.dateTimeOriginalISO8601,
        focal_length = formatted.focalLength,
        aperture = formatted.aperture,
        shutter_speed = formatted.shutterSpeed,
        iso = formatted.isoSpeedRating,
        camera_model = formatted.cameraModel,
        lens = formatted.lens,
        dimensions = formatted.dimensions,
        is_virtual_copy = raw.isVirtualCopy,
        copy_name = formatted.copyName,
    }
end

function ActionUtils.summaries(photos)
    if #photos == 0 then
        return {}
    end
    local catalog = ActionUtils.getCatalog()
    local raw = catalog:batchGetRawMetadata(photos, RAW_SUMMARY_KEYS) or {}
    local formatted = catalog:batchGetFormattedMetadata(photos, FORMATTED_SUMMARY_KEYS) or {}
    local out = {}
    for i, photo in ipairs(photos) do
        out[i] = summaryFrom(photo, raw[photo] or {}, formatted[photo] or {})
    end
    return out
end

-- One page of a photo list, with what a caller needs to ask for the next.
function ActionUtils.page(photos, params, defaultLimit)
    local limit = math.max(1, math.floor(tonumber(params and params.limit) or defaultLimit or 100))
    local offset = math.max(0, math.floor(tonumber(params and params.offset) or 0))
    local slice = {}
    for i = offset + 1, math.min(offset + limit, #photos) do
        slice[#slice + 1] = photos[i]
    end
    return {
        total = #photos,
        offset = offset,
        returned = #slice,
        has_more = offset + #slice < #photos,
        photos = ActionUtils.summaries(slice),
    }
end

return ActionUtils
