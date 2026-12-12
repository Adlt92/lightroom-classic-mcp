-- What Lightroom shows: its modules and its own slideshow.
local LrApplicationView = import "LrApplicationView"
local LrDevelopController = import "LrDevelopController"
local LrShell = import "LrShell"
local LrSlideshow = import "LrSlideshow"

local ActionUtils = require "ActionUtils"
local CollectionActions = require "CollectionActions"
local LibraryActions = require "LibraryActions"
local SearchQuery = require "SearchQuery"
local DevelopSession = require "DevelopSession"

local ViewActions = {}

local MODULES = { library = true, develop = true, map = true, book = true, slideshow = true, print = true, web = true }
local SWITCH_SECONDS = 10
local SOURCES = { all = "kAllPhotos", quick = "kQuickCollectionIdentifier", previous_import = "kPreviousImport", target = "kTargetCollection" }
local OUTPUT_COLLECTION = "MCP Output"

function ViewActions.openModule(params)
    local name = ActionUtils.requireString(params, "module")
    if not MODULES[name] then
        ActionUtils.fail("module must be library, develop, map, book, slideshow, print or web")
    end
    local collection, missing
    if params.local_ids ~= nil then
        local photos
        photos, missing = ActionUtils.resolveTargets(params)
        LrApplicationView.switchToModule("library")
        collection = CollectionActions.showTogether(OUTPUT_COLLECTION, photos)
        LibraryActions.selectPhotos({ local_ids = ActionUtils.idsOf(photos) })
    end
    LrApplicationView.switchToModule(name)
    local opened = DevelopSession.waitFor(function()
        return LrApplicationView.getCurrentModuleName() == name
    end, SWITCH_SECONDS)
    if not opened then
        ActionUtils.fail("Lightroom did not open the " .. name .. " module. It may be hidden, or showing a dialog.")
    end
    return {
        module = name,
        collection = collection and collection:getName() or nil,
        missing_ids = missing,
    }
end

-- What the Library shows: a source, then a filter over it.
function ViewActions.showInLibrary(params)
    local catalog = ActionUtils.getCatalog()
    local source
    if params.source ~= nil then
        if not SOURCES[params.source] then
            ActionUtils.fail("source must be all, quick, previous_import or target")
        end
        source = catalog[SOURCES[params.source]]
    elseif params.collection_id ~= nil then
        source = CollectionActions.find(params.collection_id)
    elseif params.folder ~= nil then
        source = catalog:getFolderByPath(tostring(params.folder))
        if not source then
            ActionUtils.fail("This folder is not in the catalog: " .. tostring(params.folder))
        end
    end
    local query = type(params.filters) == "table" and SearchQuery.build(params.filters) or nil
    LrApplicationView.switchToModule("library")
    if source then
        catalog:setActiveSources({ source })
    end
    if query and #query > 0 then
        catalog:setViewFilter(query)
    elseif params.clear_filter == true or query then
        catalog:setViewFilter({})
    end
    return { shown = true, filtered = query ~= nil and #query > 0 }
end

-- Opens the photo in Photoshop the way Lightroom's own menu does: Photoshop saves a copy
-- that Lightroom adds next to the original.
function ViewActions.editInPhotoshop(params)
    DevelopSession.requireFunctions({ "editInPhotoshop" }, "13.3")
    local photo = ActionUtils.resolveOne(params)
    DevelopSession.open(photo)
    LrDevelopController.editInPhotoshop()
    return { opened = true, local_id = photo.localIdentifier }
end

function ViewActions.openFiles(params)
    if type(params.paths) ~= "table" or #params.paths == 0 then
        ActionUtils.fail("paths is required")
    end
    LrShell.openFilesInApp(params.paths, ActionUtils.requireString(params, "app"))
    return { opened = #params.paths }
end

-- The slideshow takes the whole screen until it is stopped or the user presses Esc.
function ViewActions.slideshow(params)
    if params.playing == false then
        LrSlideshow.stopSlideshow()
    else
        LrSlideshow.startSlideshow()
    end
    return { playing = params.playing ~= false }
end

return ViewActions
