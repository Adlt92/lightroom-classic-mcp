local LrApplication = import "LrApplication"
local LrFileUtils = import "LrFileUtils"
local LrTasks = import "LrTasks"

local ActionUtils = require "ActionUtils"
local SearchQuery = require "SearchQuery"

local LibraryActions = {}

local fail = ActionUtils.fail

local MAX_IMPORT = 200
local SORTS = { captureTime = true, fileName = true, extension = true }

-- findPhotos waits inside Lightroom, so it must not run in a catalog gate.
function LibraryActions.search(params)
    local query = SearchQuery.build(params)
    if #query == 0 then
        fail("Give at least one filter.")
    end
    local sort = params.sort or "captureTime"
    if not SORTS[sort] then
        fail("sort must be captureTime, fileName or extension")
    end
    local catalog = ActionUtils.getCatalog()
    local photos = catalog:findPhotos({
        sort = sort,
        ascending = params.ascending == true,
        searchDesc = query,
    }) or {}
    local page = ActionUtils.page(photos, params, 50)
    page.catalog = catalog:getPath()
    return page
end

function LibraryActions.listFolders(params)
    local maxDepth = math.max(0, math.floor(tonumber(params.max_depth) or 3))
    local withCounts = params.with_counts == true
    local out = {}
    local function walk(folders, depth)
        for _, folder in ipairs(folders or {}) do
            local children = folder:getChildren() or {}
            out[#out + 1] = {
                name = folder:getName(),
                path = folder:getPath(),
                depth = depth,
                subfolders = #children,
                photo_count = withCounts and #(folder:getPhotos(false) or {}) or nil,
            }
            if depth < maxDepth then
                walk(children, depth + 1)
            end
        end
    end
    walk(ActionUtils.getCatalog():getFolders(), 0)
    return { count = #out, folders = out, catalog = ActionUtils.catalogPath() }
end

function LibraryActions.getFolderPhotos(params)
    local path = ActionUtils.requireString(params, "path")
    local folder = ActionUtils.getCatalog():getFolderByPath(path)
    if not folder then
        fail("This folder is not in the catalog: " .. path .. ". Use list_folders.")
    end
    return ActionUtils.page(folder:getPhotos(params.include_subfolders == true) or {}, params, 50)
end

function LibraryActions.selectPhotos(params)
    if params.local_ids == nil then
        fail("local_ids is required")
    end
    local photos, missing = ActionUtils.resolveTargets(params)
    local catalog = ActionUtils.getCatalog()
    if params.show_all_photos == true then
        catalog:setActiveSources({ catalog.kAllPhotos })
    end
    local wanted = {}
    for _, photo in ipairs(photos) do
        wanted[photo] = true
    end
    local selected = 0
    for _ = 1, 10 do
        catalog:setSelectedPhotos(photos[1], photos)
        LrTasks.sleep(0.3)
        selected = 0
        if catalog:getTargetPhoto() then
            for _, photo in ipairs(catalog:getTargetPhotos() or {}) do
                selected = selected + (wanted[photo] and 1 or 0)
            end
        end
        if selected == #photos then
            break
        end
    end
    if selected == 0 then
        fail("These photos are not visible in the current folder, collection or filter. "
            .. "Try show_all_photos=true.")
    end
    return { selected = selected, requested = #photos + #missing, missing_ids = missing }
end

-- Adds files to the catalog where they are. Nothing is copied or moved.
function LibraryActions.importPhotos(params)
    local paths = params.paths
    if type(paths) ~= "table" or #paths == 0 or #paths > MAX_IMPORT then
        fail("paths must hold 1 to " .. MAX_IMPORT .. " files")
    end
    local catalog = ActionUtils.getCatalog()
    local collection
    if params.collection_id ~= nil then
        collection = catalog:getCollectionByLocalIdentifier(tonumber(params.collection_id) or 0)
        if not collection or collection:type() ~= "LrCollection" or collection:isSmartCollection() then
            fail("collection_id is not a regular collection")
        end
    end

    local imported, already, failures, added = {}, {}, {}, {}
    for _, path in ipairs(paths) do
        path = tostring(path)
        local known = catalog:findPhotoByPath(path)
        if known then
            already[#already + 1] = { path = path, local_id = known.localIdentifier }
        elseif LrFileUtils.exists(path) ~= "file" then
            failures[#failures + 1] = { path = path, error = "file not found" }
        else
            local photo
            local ok, problem = LrTasks.pcall(ActionUtils.write, "MCP Import Photo", function()
                photo = catalog:addPhoto(path)
            end)
            if ok and photo then
                imported[#imported + 1] = { path = path, local_id = photo.localIdentifier }
                added[#added + 1] = photo
            else
                failures[#failures + 1] = { path = path, error = tostring(problem or "Lightroom did not import it") }
            end
        end
    end
    if collection and #added > 0 then
        ActionUtils.write("MCP Add Imported Photos", function()
            collection:addPhotos(added)
        end)
    end
    if #imported == 0 and #already == 0 then
        fail("Nothing was imported. " .. tostring(failures[1].path) .. ": " .. tostring(failures[1].error))
    end
    return { imported = imported, already_in_catalog = already, failures = failures }
end

function LibraryActions.info(_)
    local version = LrApplication.versionTable()
    return {
        catalog = ActionUtils.catalogPath(),
        photo_count = #(ActionUtils.getCatalog():getAllPhotos() or {}),
        lightroom_version = string.format("%d.%d.%d", version.major or 0, version.minor or 0, version.revision or 0),
    }
end

return LibraryActions
