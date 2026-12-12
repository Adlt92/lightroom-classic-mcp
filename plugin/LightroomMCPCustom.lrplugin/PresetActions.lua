-- Develop presets: list, read, apply, and save a look as a new one.
--
-- Lightroom lets a plugin add presets of its own only. They work at once, but the
-- Develop panel does not show them.
local LrApplication = import "LrApplication"
local LrTasks = import "LrTasks"

local ActionUtils = require "ActionUtils"
local DevelopActions = require "DevelopActions"

local PresetActions = {}

local fail = ActionUtils.fail

local OWN_FOLDER = "Lightroom MCP"

-- Calls visit(preset, folderName, isOwn) for every preset until it returns true.
local function eachPreset(visit)
    for _, preset in ipairs(LrApplication.getDevelopPresetsForPlugin(_PLUGIN) or {}) do
        if visit(preset, OWN_FOLDER, true) then return end
    end
    for _, folder in ipairs(LrApplication.developPresetFolders() or {}) do
        local folderName = folder:getName()
        for _, preset in ipairs(folder:getDevelopPresets() or {}) do
            if visit(preset, folderName, false) then return end
        end
    end
end

-- developPresetByUuid does not know the plugin's own presets.
local function findPreset(uuid)
    for _, preset in ipairs(LrApplication.getDevelopPresetsForPlugin(_PLUGIN) or {}) do
        if preset:getUuid() == uuid then
            return preset, true
        end
    end
    local ok, preset = LrTasks.pcall(LrApplication.developPresetByUuid, uuid)
    if not ok or not preset then
        fail("No Lightroom preset has the UUID " .. uuid .. ". Use list_lightroom_presets.")
    end
    return preset, false
end

function PresetActions.list(params)
    local query = type(params.query) == "string" and params.query:lower() or ""
    local presets = {}
    eachPreset(function(preset, folder, own)
        local name = preset:getName()
        if query == "" or (folder .. "/" .. name):lower():find(query, 1, true) then
            presets[#presets + 1] = { uuid = preset:getUuid(), name = name, folder = folder, own = own }
        end
    end)
    return { count = #presets, presets = presets }
end

function PresetActions.get(params)
    local preset, own = findPreset(ActionUtils.requireString(params, "uuid"))
    local ok, settings = LrTasks.pcall(preset.getSetting, preset)
    if not ok or type(settings) ~= "table" then
        fail("Lightroom does not give the settings of preset " .. preset:getName() .. ".")
    end
    return { uuid = params.uuid, name = preset:getName(), own = own, settings = settings }
end

function PresetActions.apply(params)
    local uuid = ActionUtils.requireString(params, "uuid")
    local preset, own = findPreset(uuid)
    local amount = params.amount
    if amount ~= nil and (type(amount) ~= "number" or amount < 0 or amount > 200) then
        fail("amount must be between 0 and 200")
    end

    local photos, missing = ActionUtils.resolveTargets(params)
    local plugin = own and _PLUGIN or nil
    local applied, failures
    ActionUtils.write("MCP Apply LR Preset", function()
        applied, failures = ActionUtils.eachPhoto(photos, function(photo)
            if amount ~= nil or params.update_ai == true then
                photo:applyDevelopPreset(preset, plugin, amount, params.update_ai == true)
            else
                photo:applyDevelopPreset(preset, plugin)
            end
        end)
    end)
    if #applied == 0 then
        fail("The preset was not applied to any photo. " .. tostring(failures[1] and failures[1].error))
    end
    return {
        uuid = uuid,
        preset_name = preset:getName(),
        requested = #photos + #missing,
        applied = #applied,
        failures = failures,
        missing_ids = missing,
    }
end

-- The settings a preset made from this photo would hold.
function PresetActions.readLook(params)
    local photo = ActionUtils.resolveOne(params)
    return {
        local_id = photo.localIdentifier,
        settings = DevelopActions.lookOf(photo, params.parameters, params.include_white_balance == true),
    }
end

function PresetActions.create(params)
    local name = ActionUtils.requireString(params, "name")
    for _, preset in ipairs(LrApplication.getDevelopPresetsForPlugin(_PLUGIN) or {}) do
        if preset:getName() == name then
            fail("A preset is already called " .. name .. ". Choose another name, such as " .. name .. " 2.")
        end
    end
    local photo = ActionUtils.resolveOne(params)
    local settings = DevelopActions.lookOf(photo, params.parameters, params.include_white_balance == true)
    local preset = LrApplication.addDevelopPresetForPlugin(_PLUGIN, name, settings)
    if not preset then
        fail("Lightroom did not create the preset.")
    end
    local parameters = {}
    for key in pairs(settings) do
        parameters[#parameters + 1] = key
    end
    table.sort(parameters)
    local ok, file = LrTasks.pcall(function() return preset:getFile() end)
    return {
        created = true,
        uuid = preset:getUuid(),
        name = preset:getName(),
        source_id = photo.localIdentifier,
        parameters = parameters,
        file = ok and type(file) == "string" and file or nil,
    }
end

return PresetActions
