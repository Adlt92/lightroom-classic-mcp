local LrTasks = import "LrTasks"

local ActionUtils = require "ActionUtils"
local DevelopSession = require "DevelopSession"

local CatalogActions = {}

local fail = ActionUtils.fail

local MAX_VIRTUAL_COPIES = 25

function CatalogActions.getSelectedPhotos(params)
    local catalog = ActionUtils.getCatalog()
    if not catalog:getTargetPhoto() then
        return {
            total_selected = 0,
            returned = 0,
            photos = {},
            catalog = catalog:getPath(),
            note = "Nothing is selected in Lightroom.",
        }
    end
    local page = ActionUtils.page(catalog:getTargetPhotos() or {}, params, 200)
    return {
        total_selected = page.total,
        returned = page.returned,
        offset = page.offset,
        has_more = page.has_more,
        photos = page.photos,
        catalog = catalog:getPath(),
    }
end

function CatalogActions.getActivePhoto(_)
    local photo = ActionUtils.resolveOne(nil)
    return { photo = ActionUtils.summaries({ photo })[1], catalog = ActionUtils.catalogPath() }
end

function CatalogActions.findPhotoByPath(params)
    local path = ActionUtils.nativePath(ActionUtils.requireString(params, "path"))
    local catalog = ActionUtils.getCatalog()
    -- macOS stores accents in two ways. The server sends the second spelling
    -- when there is one.
    for _, candidate in ipairs({ path, ActionUtils.nativePath(params.alternate_path) }) do
        local photo = catalog:findPhotoByPath(candidate)
        if photo then
            return { found = true, photo = ActionUtils.summaries({ photo })[1] }
        end
    end
    return { found = false, path = path }
end

-- createVirtualCopies copies the whole selection, so each photo is selected
-- alone first. Adapted from Automaat/lightroom-mcp (MIT, see
-- THIRD_PARTY_NOTICES.md).
function CatalogActions.createVirtualCopy(params)
    local photos, missing = ActionUtils.resolveTargets(params)
    if #photos > MAX_VIRTUAL_COPIES then
        fail("At most " .. MAX_VIRTUAL_COPIES .. " photos per call, got " .. #photos .. ".")
    end
    local copyName = params.copy_name
    if copyName ~= nil and (type(copyName) ~= "string" or copyName == "") then
        fail("copy_name must be text")
    end

    local catalog = ActionUtils.getCatalog()
    local copies, failures = {}, {}
    DevelopSession.run("create_virtual_copy", function(state)
        for _, photo in ipairs(photos) do
            local ok, problem = LrTasks.pcall(function()
                if not DevelopSession.activate(photo, state) then
                    fail("Could not select the photo.")
                end
                local created = catalog:createVirtualCopies(copyName) or {}
                for _, copy in ipairs(created) do
                    copies[#copies + 1] = { local_id = copy.localIdentifier, source_id = photo.localIdentifier }
                end
                if #created ~= 1 then
                    fail("Lightroom made " .. #created .. " copies instead of 1.")
                end
            end)
            if not ok then
                failures[#failures + 1] = { local_id = photo.localIdentifier, error = tostring(problem) }
            end
        end
    end)
    if #copies == 0 then
        fail("No virtual copy was created. " .. tostring(failures[1] and failures[1].error))
    end
    return {
        requested = #photos + #missing,
        created = #copies,
        copies = copies,
        failures = failures,
        missing_ids = missing,
    }
end

return CatalogActions
