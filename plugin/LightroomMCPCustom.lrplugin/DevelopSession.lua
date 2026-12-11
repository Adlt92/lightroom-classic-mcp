-- Opens photos in the Develop module one at a time and puts the view back.
--
-- LrDevelopController only acts on the photo shown in Develop. A command that
-- needs it must first make the right photo active, and notice if another one
-- takes its place.
--
-- Adapted from Automaat/lightroom-mcp (MIT, see THIRD_PARTY_NOTICES.md).
local LrApplicationView = import "LrApplicationView"
local LrDevelopController = import "LrDevelopController"
local LrFileUtils = import "LrFileUtils"
local LrPathUtils = import "LrPathUtils"
local LrSelection = import "LrSelection"
local LrTasks = import "LrTasks"

local ActionUtils = require "ActionUtils"
local Logger = require "Logger"

local DevelopSession = {}

local SELECT_TIMEOUT_SECONDS = 10
local QUICK_SELECT_SECONDS = 3
local RESELECT_SECONDS = 1
local POLL_SECONDS = 0.1
local PHOTO_SETTLE_SECONDS = 0.5

local runningTool = nil

function DevelopSession.waitFor(predicate, timeoutSeconds)
    local waited = 0
    while waited < timeoutSeconds do
        if predicate() then
            return true
        end
        LrTasks.sleep(POLL_SECONDS)
        waited = waited + POLL_SECONDS
    end
    return predicate() and true or false
end

local waitFor = DevelopSession.waitFor

-- Stops early with a clear message when this Lightroom lacks a function.
function DevelopSession.requireFunctions(names, minimumVersion)
    for _, name in ipairs(names) do
        if type(LrDevelopController[name]) ~= "function" then
            ActionUtils.fail("This needs Lightroom Classic " .. minimumVersion
                .. " or later (" .. name .. " is missing).")
        end
    end
end

local function sameSelection(catalog, active, photos)
    if catalog:getTargetPhoto() ~= active then
        return false
    end
    local wanted, count = {}, 0
    for _, photo in ipairs(photos) do
        wanted[photo] = true
        count = count + 1
    end
    for _, photo in ipairs(catalog:getTargetPhotos() or {}) do
        if not wanted[photo] then
            return false
        end
        count = count - 1
    end
    return count == 0
end

-- Lightroom applies a selection later than it accepts it, and can drop one
-- made while it is busy, so the request is repeated until it shows.
local function select(catalog, active, photos, timeoutSeconds)
    local sinceRequest = RESELECT_SECONDS
    return waitFor(function()
        if sameSelection(catalog, active, photos) then
            return true
        end
        if sinceRequest >= RESELECT_SECONDS then
            catalog:setSelectedPhotos(active, photos)
            sinceRequest = 0
        end
        sinceRequest = sinceRequest + POLL_SECONDS
        return false
    end, timeoutSeconds)
end

-- A folder that is not mounted opens an alert that blocks the plugin, so only
-- a folder present on disk is used.
local function folderOf(catalog, photo)
    local ok, folder = LrTasks.pcall(function()
        local parent = LrPathUtils.parent(photo:getRawMetadata("path"))
        if LrFileUtils.exists(parent) ~= "directory" then
            return nil
        end
        return catalog:getFolderByPath(parent)
    end)
    return ok and folder or nil
end

-- Selects one photo alone: in the current source, then in its folder, then in
-- All Photographs, which is slow to load on a large catalog.
function DevelopSession.activate(photo, state)
    local catalog = ActionUtils.getCatalog()
    if select(catalog, photo, { photo }, state.allPhotos and SELECT_TIMEOUT_SECONDS or QUICK_SELECT_SECONDS) then
        return true
    end
    if state.allPhotos then
        return false
    end

    local folder = not state.switchedSource and folderOf(catalog, photo)
    state.switchedSource = true
    if folder then
        local switched = LrTasks.pcall(function()
            catalog:setActiveSources({ folder })
        end)
        if switched and select(catalog, photo, { photo }, SELECT_TIMEOUT_SECONDS) then
            return true
        end
    end

    state.allPhotos = true
    local switched = LrTasks.pcall(function()
        catalog:setActiveSources({ catalog.kAllPhotos })
    end)
    return switched and select(catalog, photo, { photo }, SELECT_TIMEOUT_SECONDS)
end

local function captureView()
    local catalog = ActionUtils.getCatalog()
    local active = catalog:getTargetPhoto()
    return {
        module = LrApplicationView.getCurrentModuleName(),
        sources = catalog:getActiveSources(),
        active = active,
        selection = active and catalog:getTargetPhotos() or nil,
    }
end

local function restoreView(view, state)
    local catalog = ActionUtils.getCatalog()
    if view.module and view.module ~= LrApplicationView.getCurrentModuleName() then
        LrApplicationView.switchToModule(view.module)
    end
    if state.switchedSource and view.sources then
        catalog:setActiveSources(view.sources)
    end
    if not view.active then
        LrSelection.selectNone()
    elseif not select(catalog, view.active, view.selection, SELECT_TIMEOUT_SECONDS) then
        Logger.warn("Could not restore the previous selection")
    end
end

-- Runs body(state) alone, then restores module, source and selection.
function DevelopSession.run(toolName, body)
    if runningTool then
        ActionUtils.fail(runningTool .. " is still running in Lightroom. Wait for it, then try again.")
    end
    runningTool = toolName
    local state, view = {}, nil
    local ok, result = LrTasks.pcall(function()
        view = captureView()
        return body(state)
    end)
    if view then
        local restored, problem = LrTasks.pcall(restoreView, view, state)
        if not restored then
            Logger.warn(toolName .. " could not restore the view: " .. tostring(problem))
        end
    end
    runningTool = nil
    if not ok then
        error(result, 0)
    end
    return result
end

local function inDevelop()
    return LrApplicationView.getCurrentModuleName() == "develop"
end

-- Commits slider changes Lightroom has not saved yet.
function DevelopSession.flush()
    if type(LrDevelopController.stopTracking) == "function" then
        LrTasks.pcall(LrDevelopController.stopTracking, true)
    end
end

function DevelopSession.assertActive(photo)
    if ActionUtils.getCatalog():getTargetPhoto() ~= photo then
        ActionUtils.fail("Another photo became active in Lightroom while this was running. "
            .. "Check photo " .. tostring(photo.localIdentifier) .. " before trying again.")
    end
end

-- Leaves Develop while body() runs. Lightroom gives no fresh preview of a photo
-- that is open there.
function DevelopSession.outsideDevelop(toolName, body)
    return DevelopSession.run(toolName, function()
        DevelopSession.flush()
        LrApplicationView.switchToModule("library")
        waitFor(function() return not inDevelop() end, SELECT_TIMEOUT_SECONDS)
        LrTasks.sleep(PHOTO_SETTLE_SECONDS)
        return body()
    end)
end

function DevelopSession.isOpen(photo)
    return inDevelop() and ActionUtils.getCatalog():getTargetPhoto() == photo
end

-- Shows the photo in Develop and leaves it there. Mask work needs this: the
-- selected mask is lost as soon as the view changes.
function DevelopSession.open(photo, state)
    local catalog = ActionUtils.getCatalog()
    if inDevelop() and catalog:getTargetPhoto() == photo then
        DevelopSession.flush()
        return
    end
    -- The photo is selected first, so Develop opens one photo and not two. Other
    -- plugins, MIDI2LR for one, fail when they read a photo that is still loading.
    if not inDevelop() then
        if catalog:getTargetPhoto() ~= photo then
            DevelopSession.activate(photo, state or {})
        end
        LrApplicationView.switchToModule("develop")
        if not waitFor(inDevelop, SELECT_TIMEOUT_SECONDS) then
            ActionUtils.fail("Lightroom did not open the Develop module.")
        end
    end
    if catalog:getTargetPhoto() ~= photo and not DevelopSession.activate(photo, state or {}) then
        ActionUtils.fail("Could not open photo " .. tostring(photo.localIdentifier) .. " in Develop.")
    end
    LrTasks.sleep(PHOTO_SETTLE_SECONDS)
    DevelopSession.assertActive(photo)
end

-- Opens each photo in turn and runs fn(photo). Stops starting new photos once
-- the time budget is spent, and returns the rest as remaining_ids.
function DevelopSession.forEach(toolName, photos, budgetSeconds, fn)
    local startedAt = os.time()
    return DevelopSession.run(toolName, function(state)
        local results, remaining, failed = {}, {}, 0
        for _, photo in ipairs(photos) do
            if os.time() - startedAt >= budgetSeconds then
                remaining[#remaining + 1] = photo.localIdentifier
            else
                local ok, outcome = LrTasks.pcall(function()
                    DevelopSession.open(photo, state)
                    return fn(photo) or {}
                end)
                if not ok then
                    outcome = { status = "failed", reason = tostring(outcome) }
                end
                if outcome.status == "failed" then
                    failed = failed + 1
                end
                outcome.local_id = photo.localIdentifier
                results[#results + 1] = outcome
            end
        end
        return {
            requested = #photos,
            succeeded = #results - failed,
            failed = failed,
            results = results,
            remaining_ids = remaining,
        }
    end)
end

return DevelopSession
