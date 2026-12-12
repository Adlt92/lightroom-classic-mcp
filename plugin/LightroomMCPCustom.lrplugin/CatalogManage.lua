-- Keywords, notes, smart previews, removal from the catalog, and bulk reading for reports.
local LrApplication = import "LrApplication"
local LrApplicationView = import "LrApplicationView"
local LrFileUtils = import "LrFileUtils"
local LrSelection = import "LrSelection"
local LrTasks = import "LrTasks"

local ActionUtils = require "ActionUtils"
local DevelopSession = require "DevelopSession"
local SearchQuery = require "SearchQuery"

local CatalogManage = {}

local fail = ActionUtils.fail
local waitFor = DevelopSession.waitFor

local MAX_ROWS = 2000
local MAX_REMOVED = 100
local SETTLE_SECONDS = 10

-- ── Bulk reading ──────────────────────────────────────────────────

local RAW_KEYS = {
    "path", "fileSize", "fileFormat", "isVirtualCopy", "rating", "pickStatus", "colorNameForLabel",
    "dateTimeOriginalISO8601", "isoSpeedRating", "focalLength", "aperture", "width", "height", "gps",
}
local FORMATTED_KEYS = { "fileName", "cameraModel", "lens" }

-- One compact row per photo: the whole catalog, a search, or given photos.
function CatalogManage.photoRows(params)
    local catalog = ActionUtils.getCatalog()
    local photos
    if params.local_ids ~= nil then
        photos = ActionUtils.resolveTargets(params)
    elseif type(params.filters) == "table" and next(params.filters) ~= nil then
        photos = catalog:findPhotos({ sort = "captureTime", ascending = true, searchDesc = SearchQuery.build(params.filters) }) or {}
    else
        photos = catalog:getAllPhotos() or {}
    end
    local offset = math.max(0, math.floor(tonumber(params.offset) or 0))
    local slice = {}
    for index = offset + 1, math.min(offset + MAX_ROWS, #photos) do
        slice[#slice + 1] = photos[index]
    end
    local raw = #slice > 0 and catalog:batchGetRawMetadata(slice, RAW_KEYS) or {}
    local formatted = #slice > 0 and catalog:batchGetFormattedMetadata(slice, FORMATTED_KEYS) or {}
    local rows = {}
    for index, photo in ipairs(slice) do
        local r, f = raw[photo] or {}, formatted[photo] or {}
        rows[index] = {
            local_id = photo.localIdentifier, path = r.path, file_name = f.fileName, file_size = r.fileSize,
            file_format = r.fileFormat, is_virtual_copy = r.isVirtualCopy, rating = r.rating or 0,
            pick_status = r.pickStatus or 0, label = ActionUtils.labelOf(r.colorNameForLabel),
            capture_time = r.dateTimeOriginalISO8601, iso = r.isoSpeedRating, focal_length = r.focalLength,
            aperture = r.aperture, width = r.width, height = r.height, has_gps = r.gps ~= nil,
            camera = f.cameraModel, lens = f.lens,
        }
    end
    return { total = #photos, offset = offset, has_more = offset + #slice < #photos, rows = rows,
        catalog = ActionUtils.catalogPath() }
end

-- ── Keywords ──────────────────────────────────────────────────────

local function split(path)
    local parts = {}
    for raw in tostring(path):gmatch("[^>]+") do
        local part = raw:gsub("^%s+", ""):gsub("%s+$", "")
        if part ~= "" then parts[#parts + 1] = part end
    end
    return parts
end

local function child(siblings, name)
    for _, keyword in ipairs(siblings or {}) do
        if keyword:getName():lower() == name:lower() then return keyword end
    end
    return nil
end

local function findKeyword(path)
    local parts = split(path)
    local level, keyword = ActionUtils.getCatalog():getKeywords(), nil
    for _, name in ipairs(parts) do
        keyword = child(level, name)
        if not keyword then
            fail("No keyword \"" .. tostring(path) .. "\". Give its full path, such as Place > France. Use list_keywords.")
        end
        level = keyword:getChildren()
    end
    if not keyword then fail("keyword is required") end
    return keyword
end

local function describeKeyword(keyword)
    local attributes = keyword:getAttributes() or {}
    local children = {}
    for index, item in ipairs(keyword:getChildren() or {}) do children[index] = item:getName() end
    return {
        name = keyword:getName(),
        synonyms = keyword:getSynonyms() or {},
        include_on_export = attributes.includeOnExport,
        is_person = attributes.keywordType == "person",
        photo_count = #(keyword:getPhotos() or {}),
        children = children,
    }
end

function CatalogManage.getKeyword(params)
    return describeKeyword(findKeyword(ActionUtils.requireString(params, "keyword")))
end

function CatalogManage.updateKeyword(params)
    local keyword = findKeyword(ActionUtils.requireString(params, "keyword"))
    local name = params.new_name ~= nil and ActionUtils.requireString(params, "new_name") or nil
    if name and name:find(">", 1, true) then
        fail("new_name is one keyword, not a path.")
    end
    if name then
        local parent = keyword:getParent()
        local other = child(parent and parent:getChildren() or ActionUtils.getCatalog():getKeywords(), name)
        if other and other.localIdentifier ~= keyword.localIdentifier then
            fail("A keyword is already called " .. name .. " there, and Lightroom cannot merge two keywords.")
        end
        -- Lightroom ignores a rename that only changes the letter case.
        if name ~= keyword:getName() and name:lower() == keyword:getName():lower() then
            ActionUtils.write("MCP Rename Keyword", function()
                keyword:setAttributes({ keywordName = name .. " (renaming)" })
            end)
        end
    end
    local attributes = { keywordName = name }
    if type(params.synonyms) == "table" then attributes.synonyms = params.synonyms end
    if params.include_on_export ~= nil then attributes.includeOnExport = params.include_on_export == true end
    if next(attributes) == nil then
        fail("Give new_name, synonyms or include_on_export.")
    end
    local accepted
    ActionUtils.write("MCP Update Keyword", function()
        accepted = keyword:setAttributes(attributes)
    end)
    if accepted == false or (name and keyword:getName() ~= name) then
        fail("Lightroom refused the change.")
    end
    return describeKeyword(keyword)
end

-- ── Notes ─────────────────────────────────────────────────────────

function CatalogManage.setNotes(params)
    local photos, missing = ActionUtils.resolveTargets(params)
    if params.note == nil and params.score == nil then fail("Give a note or a score.") end
    local done, failures
    ActionUtils.write("MCP Notes", function()
        done, failures = ActionUtils.eachPhoto(photos, function(photo)
            if params.note ~= nil then
                photo:setPropertyForPlugin(_PLUGIN, "mcpNote", params.note ~= "" and tostring(params.note) or nil)
            end
            if params.score ~= nil then
                photo:setPropertyForPlugin(_PLUGIN, "mcpScore", tostring(params.score))
            end
        end)
    end)
    if #done == 0 then fail("No note was saved. " .. tostring(failures[1] and failures[1].error)) end
    return { updated_ids = ActionUtils.idsOf(done), failures = failures, missing_ids = missing }
end

function CatalogManage.getNotes(params)
    local photos, missing = ActionUtils.resolveTargets(params)
    local out = {}
    for _, photo in ipairs(photos) do
        local note = photo:getPropertyForPlugin(_PLUGIN, "mcpNote")
        local score = photo:getPropertyForPlugin(_PLUGIN, "mcpScore")
        if note or score then
            out[#out + 1] = { local_id = photo.localIdentifier, note = note, score = tonumber(score) }
        end
    end
    return { count = #out, notes = out, missing_ids = missing }
end

-- ── Smart previews ────────────────────────────────────────────────

function CatalogManage.smartPreviews(params)
    local photos, missing = ActionUtils.resolveTargets(params)
    if params.delete == true then
        local done, failures
        ActionUtils.write("MCP Delete Smart Previews", function()
            done, failures = ActionUtils.eachPhoto(photos, function(photo) photo:deleteSmartPreview() end)
        end)
        return { deleted = #done, failures = failures, missing_ids = missing }
    end
    local built = ActionUtils.getCatalog():buildSmartPreviews(photos) or {}
    local function count(value) return type(value) == "table" and #value or value end
    return { created = count(built.created), existed = count(built.existed), failed = count(built.failed),
        missing_ids = missing }
end

-- ── Import with the settings used last ────────────────────────────

function CatalogManage.importWithLastSettings(params)
    ActionUtils.requireConfirm(params, "Importing with the settings used last, which can copy or move files,")
    local path = ActionUtils.requireString(params, "path")
    if not LrFileUtils.exists(path) then fail("No such file or folder: " .. path) end
    ActionUtils.getCatalog():triggerImportFromPathWithPreviousSettings(path)
    return { started = true, path = path }
end

-- ── Removal from the catalog ──────────────────────────────────────

local function alive(catalog, photos)
    local raw = catalog:batchGetRawMetadata(photos, { "uuid" }) or {}
    local left = {}
    for _, photo in ipairs(photos) do
        if raw[photo] and raw[photo].uuid then left[#left + 1] = photo end
    end
    return left
end

-- Lightroom removes what is selected, so the selection is checked to the photo just before.
-- The order of steps follows Automaat/lightroom-mcp (MIT, see THIRD_PARTY_NOTICES.md).
function CatalogManage.removePhotos(params)
    ActionUtils.requireConfirm(params, "Removing photos from the catalog, with their edits,")
    if type(LrSelection.removeFromCatalog) ~= "function" then
        fail("This needs Lightroom Classic 14.3 or later.")
    end
    if params.local_ids == nil then fail("local_ids is required") end
    local photos, missing = ActionUtils.resolveTargets(params)
    if #photos > MAX_REMOVED then fail("Remove at most " .. MAX_REMOVED .. " photos at a time.") end
    if #missing > 0 then
        fail("Not in the catalog: " .. table.concat(missing, ", ") .. ". Nothing was removed.")
    end
    local catalog = ActionUtils.getCatalog()
    local wanted = {}
    for _, photo in ipairs(photos) do wanted[photo.localIdentifier] = true end
    for _, photo in ipairs(photos) do
        for _, copy in ipairs(photo:getRawMetadata("virtualCopies") or {}) do
            if not wanted[copy.localIdentifier] then
                fail("Photo " .. photo.localIdentifier .. " has the virtual copy " .. copy.localIdentifier
                    .. ", which would go with it. Add it to local_ids. Nothing was removed.")
            end
        end
    end

    local function selectedExactly()
        if not catalog:getTargetPhoto() then return false end
        local selected = catalog:getTargetPhotos() or {}
        if #selected ~= #photos then return false end
        for _, photo in ipairs(selected) do
            if not wanted[photo.localIdentifier] then return false end
        end
        return true
    end
    local sources = catalog:getActiveSources()
    LrApplicationView.switchToModule("library")
    catalog:setActiveSources({ catalog.kAllPhotos })
    LrApplicationView.gridView()
    waitFor(function()
        catalog:setSelectedPhotos(photos[1], photos)
        LrTasks.sleep(0.5)
        return selectedExactly()
    end, 3)
    if not selectedExactly() or LrApplicationView.getCurrentModuleName() ~= "library" then
        catalog:setActiveSources(sources)
        fail("Lightroom did not select exactly these photos, for example because a library filter hides some. "
            .. "Nothing was removed.")
    end
    LrSelection.removeFromCatalog()
    waitFor(function() return #alive(catalog, photos) == 0 end, SETTLE_SECONDS)
    local left = alive(catalog, photos)
    LrTasks.pcall(function() catalog:setActiveSources(sources) end)
    if #left > 0 then
        fail(#left .. " photos are still in the catalog. Check Lightroom for an open dialog.")
    end
    return { removed = #photos, files_kept_on_disk = true }
end

return CatalogManage
