local LrApplication = import "LrApplication"
local LrTasks = import "LrTasks"

local ActionUtils = require "ActionUtils"
local Config = require "Config"
local Logger = require "Logger"
local CatalogActions = require "CatalogActions"
local CollectionActions = require "CollectionActions"
local DevelopActions = require "DevelopActions"
local MetadataActions = require "MetadataActions"
local MaskActions = require "MaskActions"
local ExportActions = require "ExportActions"
local EnhanceActions = require "EnhanceActions"
local LibraryActions = require "LibraryActions"
local PreviewActions = require "PreviewActions"
local PresetActions = require "PresetActions"
local ViewActions = require "ViewActions"
local CatalogManage = require "CatalogManage"
local MaskWrite = require "MaskWrite"
local PublishActions = require "PublishActions"
local TetherActions = require "TetherActions"
local UprightActions = require "UprightActions"
local WriteLog = require "WriteLog"

local CommandRouter = {
    handlers = {},
    -- Commands that change the catalog, the photos or what Lightroom shows.
    writes = {},
}

-- Parameters holding an ID that only means something in one catalog.
local CATALOG_IDS = { "local_ids", "local_id", "source_id", "collection_id", "parent_id", "snapshot_id", "stack_with" }

local function read(name, handler)
    CommandRouter.handlers[name] = handler
end

local function write(name, handler)
    CommandRouter.handlers[name] = handler
    CommandRouter.writes[name] = true
end

local function countHandlers()
    local count = 0
    for _ in pairs(CommandRouter.handlers) do
        count = count + 1
    end
    return count
end

read("system.ping", function(_)
    return {
        pong = true,
        plugin = Config.NAME,
        version = Config.VERSION,
        now = os.time(),
    }
end)

read("system.status", function(_)
    local state = _G.LightroomMCPCustom or {}
    local version = LrApplication.versionTable()
    return {
        running = state.running == true,
        started_at = state.startedAt,
        commands_registered = countHandlers(),
        plugin_version = Config.VERSION,
        lightroom_version = string.format("%d.%d.%d", version.major or 0, version.minor or 0, version.revision or 0),
        catalog = ActionUtils.catalogPath(),
        port_file = state.portFile,
        log_file = state.logFile,
    }
end)

read("system.list_commands", function(_)
    local out, writes = {}, {}
    for name, _ in pairs(CommandRouter.handlers) do
        out[#out + 1] = name
        if CommandRouter.writes[name] then
            writes[#writes + 1] = name
        end
    end
    table.sort(out)
    table.sort(writes)
    return {
        commands = out,
        writes = writes,
        count = #out,
    }
end)

read("catalog.get_selected_photos", CatalogActions.getSelectedPhotos)
read("catalog.get_active_photo", CatalogActions.getActivePhoto)
read("catalog.find_photo_by_path", CatalogActions.findPhotoByPath)
read("catalog.list_collections", CollectionActions.listCollections)
read("catalog.get_previews", PreviewActions.getPreviews)
read("catalog.info", LibraryActions.info)
read("catalog.search", LibraryActions.search)
read("catalog.list_folders", LibraryActions.listFolders)
read("catalog.get_folder_photos", LibraryActions.getFolderPhotos)
read("catalog.get_collection_photos", CollectionActions.getPhotos)
write("catalog.select_photos", LibraryActions.selectPhotos)
write("catalog.import_photos", LibraryActions.importPhotos)
write("catalog.create_collection_set", CollectionActions.createSet)
write("catalog.create_smart_collection", CollectionActions.createSmart)
write("catalog.create_collection", CollectionActions.createCollection)
write("catalog.add_to_collection", CollectionActions.addToCollection)
write("catalog.remove_from_collection", CollectionActions.removeFromCollection)
write("catalog.delete_collection", CollectionActions.deleteCollection)
write("catalog.update_collection", CollectionActions.update)
read("catalog.photo_rows", CatalogManage.photoRows)
read("catalog.list_metadata_presets", LibraryActions.listMetadataPresets)
write("catalog.remove_photos", CatalogManage.removePhotos)
write("catalog.smart_previews", CatalogManage.smartPreviews)
write("catalog.import_with_last_settings", CatalogManage.importWithLastSettings)
write("catalog.create_virtual_copy", CatalogActions.createVirtualCopy)
write("catalog.export_photos", ExportActions.exportPhotos)

read("develop.get_settings", DevelopActions.getSettings)
read("develop.get_many", DevelopActions.getMany)
read("develop.get_param_range", DevelopActions.getParamRange)
read("develop.list_params", DevelopActions.listParams)
read("develop.list_param_ranges", DevelopActions.listParamRanges)
read("develop.list_snapshots", DevelopActions.listSnapshots)
read("develop.list_lr_presets", PresetActions.list)
read("develop.get_lr_preset", PresetActions.get)
read("develop.read_look", PresetActions.readLook)
write("develop.apply_settings", DevelopActions.applySettings)
write("develop.set_param", DevelopActions.setParam)
write("develop.auto_white_balance", DevelopActions.autoWhiteBalance)
write("develop.auto_tone", DevelopActions.autoTone)
write("develop.upright_guides", UprightActions.setGuides)
write("develop.reset_current_photo", DevelopActions.resetCurrentPhoto)
write("develop.create_snapshot", DevelopActions.createSnapshot)
write("develop.apply_snapshot", DevelopActions.applySnapshot)
write("develop.delete_snapshot", DevelopActions.deleteSnapshot)
write("develop.apply_lr_preset", PresetActions.apply)
write("develop.create_lr_preset", PresetActions.create)
write("develop.copy_settings", DevelopActions.copySettings)

read("metadata.get_fields", MetadataActions.getFields)
read("metadata.list_keywords", MetadataActions.listKeywords)
read("metadata.get_keyword", CatalogManage.getKeyword)
read("metadata.get_notes", CatalogManage.getNotes)
write("metadata.update_keyword", CatalogManage.updateKeyword)
write("metadata.set_notes", CatalogManage.setNotes)
write("metadata.set_fields", MetadataActions.setFields)
write("metadata.set_gps", MetadataActions.setGps)
write("metadata.set_rating", MetadataActions.setRating)
write("metadata.set_label", MetadataActions.setLabel)
write("metadata.set_pick_status", MetadataActions.setPickStatus)
write("metadata.set_title", MetadataActions.setTitle)
write("metadata.set_caption", MetadataActions.setCaption)
write("metadata.add_keywords", MetadataActions.addKeywords)
write("metadata.remove_keywords", MetadataActions.removeKeywords)
write("metadata.rotate_left", MetadataActions.rotateLeft)
write("metadata.rotate_right", MetadataActions.rotateRight)

read("ai.list_spots", EnhanceActions.listSpots)
write("ai.update_spot", EnhanceActions.updateSpot)
write("ai.delete_spot", EnhanceActions.deleteSpot)
write("ai.set_enhance", EnhanceActions.setEnhance)
write("ai.set_reflection_removal", EnhanceActions.setReflectionRemoval)
write("ai.remove_people", EnhanceActions.removePeople)
write("ai.update_settings", EnhanceActions.updateAiSettings)
write("ai.set_lens_blur", EnhanceActions.setLensBlur)
write("ai.toggle_depth_view", EnhanceActions.toggleDepthView)
write("ai.add_point_color", EnhanceActions.addPointColor)

-- These two open the photo in Develop to read it, but change nothing in it.
read("masks.list", MaskActions.listMasks)
read("masks.get_local_settings", MaskActions.getLocalSettings)
read("masks.list_local_params", MaskActions.listLocalParams)
write("masks.write", MaskWrite.write)
write("masks.delete_empty", MaskWrite.deleteEmpty)
write("masks.add_point_color", MaskActions.addPointColor)
write("masks.clear_point_colors", MaskActions.clearPointColors)
write("masks.select_tool", MaskActions.selectTool)
write("masks.create_ai_mask", MaskActions.createAIMask)
write("masks.select_mask", MaskActions.selectMask)
write("masks.delete", MaskActions.deleteMask)
write("masks.toggle_overlay", MaskActions.toggleOverlay)
write("masks.toggle_invert", MaskActions.toggleInvert)
write("masks.set_local_settings", MaskActions.setLocalSettings)

write("view.open_module", ViewActions.openModule)
write("view.slideshow", ViewActions.slideshow)
write("view.show_in_library", ViewActions.showInLibrary)
write("view.edit_in_photoshop", ViewActions.editInPhotoshop)
write("view.open_files", ViewActions.openFiles)

read("publish.list", PublishActions.list)
write("publish.create_collection", PublishActions.createCollection)
write("publish.add_photos", PublishActions.addPhotos)
write("publish.publish_now", PublishActions.publishNow)

read("system.write_result", WriteLog.result)
read("tether.status", TetherActions.status)
write("tether.start", TetherActions.start)
write("tether.capture", TetherActions.capture)
write("tether.stop", TetherActions.stop)

read("system.can_undo", DevelopActions.canUndo)
write("system.undo", DevelopActions.undo)
write("system.redo", DevelopActions.redo)

-- Writes to the edits of photos, which Lightroom locks while it computes AI work.
local function waitForPhotos(command, params)
    if not CommandRouter.writes[command] or not (command:match("^develop%.") or command:match("^masks%.")
        or command:match("^ai%.")) then
        return
    end
    -- The command itself explains what is wrong with its photos.
    local ok, photos = LrTasks.pcall(function()
        return params.local_id ~= nil and { ActionUtils.resolveOne(params) } or (ActionUtils.resolveTargets(params))
    end)
    if ok then ActionUtils.waitUntilFree(photos) end
end

local function failure(requestId, code, message)
    return {
        id = requestId,
        success = false,
        error = { code = code, message = message },
    }
end

-- IDs read in one catalog can name other photos in the next one, so a write by
-- ID needs the catalog it was read from to still be the open one.
local function catalogProblem(command, params, expected)
    if not CommandRouter.writes[command] then
        return nil
    end
    local usesId = false
    for _, name in ipairs(CATALOG_IDS) do
        usesId = usesId or params[name] ~= nil
    end
    if not usesId then
        return nil
    end
    local open = ActionUtils.catalogPath()
    if expected == nil then
        return "Read the photos first (for example get_selected_photos): IDs are only valid in the "
            .. "catalog they come from. Nothing was changed."
    end
    if open ~= expected then
        return "Lightroom now has another catalog open (" .. tostring(open) .. "). The IDs come from "
            .. tostring(expected) .. ". Read the photos again before writing. Nothing was changed."
    end
    return nil
end

function CommandRouter.dispatch(request)
    local requestId = request.id
    local command = request.command
    local params = type(request.params) == "table" and request.params or {}

    if type(command) ~= "string" or command == "" then
        return failure(requestId, "INVALID_REQUEST", "command is required")
    end

    local handler = CommandRouter.handlers[command]
    if not handler then
        return failure(requestId, "UNKNOWN_COMMAND", "No handler for command: " .. command)
    end

    local problem = catalogProblem(command, params, request.expected_catalog)
    if problem then
        return failure(requestId, "CATALOG_CHANGED", problem)
    end

    Logger.debug("Dispatching command: " .. command)
    local logged = CommandRouter.writes[command]
    if logged then WriteLog.start(requestId, command) end
    local ok, result = LrTasks.pcall(function()
        waitForPhotos(command, params)
        return handler(params)
    end)

    local reply
    if ok then
        reply = { id = requestId, success = true, catalog = ActionUtils.catalogPath(), result = result }
    else
        Logger.error("Command failed: " .. command .. " -> " .. tostring(result))
        reply = failure(requestId, "COMMAND_FAILED", tostring(result))
    end
    if logged then WriteLog.finish(requestId, reply) end
    return reply
end

return CommandRouter
