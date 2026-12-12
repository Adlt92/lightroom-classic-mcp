local LrDevelopController = import "LrDevelopController"
local LrTasks = import "LrTasks"

local ActionUtils = require "ActionUtils"
local DevelopSession = require "DevelopSession"
local EnhanceActions = require "EnhanceActions"

local MaskActions = {}

local fail = ActionUtils.fail
local waitFor = DevelopSession.waitFor

local MASK_FUNCTIONS = { "createNewMask", "getAllMasks", "getSelectedMask", "selectMask", "deleteMask", "invertMask" }
local MASK_VERSION = "11.4"
local MASK_READ_SECONDS = 5
local AI_DETECTION_SECONDS = 30
-- A range mask waits for a click in the photo, so there is no point waiting long.
local RANGE_MASK_SECONDS = 3
local WRITE_CONFIRM_SECONDS = 2

local LOCAL_PARAMS = {
    "local_Exposure", "local_Contrast", "local_Highlights", "local_Shadows", "local_Whites", "local_Blacks",
    "local_Texture", "local_Clarity", "local_Dehaze", "local_Temperature", "local_Tint", "local_Hue",
    "local_Saturation", "local_ToningHue", "local_ToningSaturation", "local_Sharpness",
    "local_LuminanceNoise", "local_Moire", "local_Defringe", "local_Grain", "local_RefineSaturation",
}

-- The only local slider that does not rest at 0.
local LOCAL_DEFAULTS = { local_RefineSaturation = 100 }

local TOOLS = {
    loupe = true, crop = true, dust = true, redeye = true, masking = true, upright = true,
    point_color = true, local_point_color = true, depth_refinement = true,
}

-- Names accepted from callers -> the SDK's mask type and subtype.
local MASK_TYPES = {
    subject = { "aiSelection", "subject" },
    sky = { "aiSelection", "sky" },
    background = { "aiSelection", "background" },
    depth = { "rangeMask", "depth" },
    luminance = { "rangeMask", "luminance" },
    color = { "rangeMask", "color" },
}
-- These open a menu or a tool in Lightroom and wait for the user, so no mask
-- would exist when the command returns.
local MANUAL_TYPES = {
    person = true, people = true, object = true, objects = true, landscape = true,
    brush = true, gradient = true, radialGradient = true,
}

local OPERATIONS = {
    new = "createNewMask",
    add = "addToCurrentMask",
    subtract = "subtractFromCurrentMask",
    intersect = "intersectWithCurrentMask",
}

-- Shows the photo in Develop and stays there: the selected mask is part of the
-- view, so restoring the view would lose it.
local function openPhoto(params)
    DevelopSession.requireFunctions(MASK_FUNCTIONS, MASK_VERSION)
    local photo = ActionUtils.resolveOne(params)
    DevelopSession.open(photo)
    return photo
end

local function readMasks()
    local masks
    local read = waitFor(function()
        local ok, result = LrTasks.pcall(LrDevelopController.getAllMasks)
        masks = ok and (result or {}) or nil
        return masks ~= nil
    end, MASK_READ_SECONDS)
    if not read then
        fail("Lightroom could not list the masks of this photo. Check Lightroom for an open dialog.")
    end
    return masks
end

-- Right after a photo opens, or after a detection that found nothing, Lightroom
-- can list no masks although the photo has some.
local function readSettledMasks(photo)
    local saved = (photo:getDevelopSettings() or {}).MaskGroupBasedCorrections
    local expected = type(saved) == "table" and #saved or 0
    local masks = readMasks()
    local function listed()
        masks = readMasks()
        return #masks > 0 or expected == 0
    end
    if not waitFor(listed, MASK_READ_SECONDS) then
        -- Opening the panel makes Lightroom read them again.
        LrDevelopController.selectTool("loupe")
        LrDevelopController.selectTool("masking")
        if not waitFor(listed, MASK_READ_SECONDS) then
            fail("Photo " .. photo.localIdentifier .. " has " .. expected .. " saved mask(s), but Lightroom does not "
                .. "list them yet. Nothing was changed. Check Lightroom for an open alert, then try again.")
        end
    end
    return masks
end

local function describe(mask, selectedId)
    local tools = {}
    for _, tool in ipairs(type(mask.Tools) == "table" and mask.Tools or {}) do
        tools[#tools + 1] = { id = tool.ID, type = tool.Type, subtype = tool.Subtype, inverted = tool.Inverted == true }
    end
    return {
        mask_id = mask.ID,
        name = mask.Name,
        hidden = mask.Hidden == true,
        selected = mask.ID == selectedId,
        tools = tools,
    }
end

local function selectedMaskId()
    local ok, id = LrTasks.pcall(LrDevelopController.getSelectedMask)
    if ok and type(id) == "table" then
        id = id.ID
    end
    return ok and id or nil
end

local function findMask(masks, id)
    for _, mask in ipairs(masks) do
        if tostring(mask.ID) == tostring(id) then
            return mask
        end
    end
    return nil
end

-- The mask named by mask_id, selected; or the one already selected, or the only
-- one. Lightroom selects a mask only while the Masking panel is open.
local function useMask(photo, params)
    local masks = readSettledMasks(photo)
    if #masks == 0 then
        fail("Photo " .. photo.localIdentifier .. " has no mask. Create one first.")
    end
    local id = params.mask_id
    if id == nil then
        id = selectedMaskId() or (#masks == 1 and masks[1].ID or nil)
        if id == nil then
            fail("No mask is selected. Pass a mask_id from list_masks.")
        end
    end
    local mask = findMask(masks, id)
    if not mask then
        fail("Photo " .. photo.localIdentifier .. " has no mask " .. tostring(id) .. ". Use list_masks.")
    end
    if selectedMaskId() == mask.ID then
        return mask.ID
    end
    LrDevelopController.selectTool("masking")
    LrDevelopController.selectMask(mask.ID)
    if not waitFor(function() return selectedMaskId() == mask.ID end, WRITE_CONFIRM_SECONDS) then
        fail("Lightroom did not select mask " .. tostring(id) .. ".")
    end
    return mask.ID
end

function MaskActions.listMasks(params)
    local photo = openPhoto(params)
    local selected = selectedMaskId()
    local out = {}
    for _, mask in ipairs(readSettledMasks(photo)) do
        out[#out + 1] = describe(mask, selected)
    end
    return { local_id = photo.localIdentifier, count = #out, masks = out }
end

function MaskActions.selectTool(params)
    local tool = ActionUtils.requireString(params, "tool")
    if not TOOLS[tool] then
        local names = {}
        for name in pairs(TOOLS) do names[#names + 1] = name end
        table.sort(names)
        fail("Unknown tool " .. tool .. ". Lightroom has: " .. table.concat(names, ", "))
    end
    local photo = ActionUtils.resolveOne(params)
    DevelopSession.open(photo)
    LrDevelopController.selectTool(tool)
    return { tool = tool, selected = true, local_id = photo.localIdentifier }
end

-- A new mask starts with the sliders of the mask made before it, even one made
-- in another catalog. Returns what was cleared.
local function clearInherited()
    local cleared = {}
    for _, name in ipairs(LOCAL_PARAMS) do
        local resting = LOCAL_DEFAULTS[name] or 0
        local ok, value = LrTasks.pcall(LrDevelopController.getValue, name)
        if ok and type(value) == "number" and value ~= resting then
            cleared[name] = value
            LrDevelopController.setValue(name, resting)
        end
    end
    if next(cleared) ~= nil then
        DevelopSession.flush()
        return cleared
    end
    return nil
end

function MaskActions.createAIMask(params)
    local name = ActionUtils.requireString(params, "mask_type")
    local kind = MASK_TYPES[name]
    if not kind then
        if MANUAL_TYPES[name] then
            fail("A " .. name .. " mask needs a choice or a stroke made by hand in Lightroom, so a plugin "
                .. "cannot create it. Available: subject, sky, background, depth, luminance, color.")
        end
        fail("Unknown mask_type " .. name .. ". Available: subject, sky, background, depth, luminance, color.")
    end
    local operation = params.operation or "new"
    local functionName = OPERATIONS[operation]
    if not functionName then
        fail("Unknown operation " .. tostring(operation) .. ". Available: new, add, subtract, intersect.")
    end
    DevelopSession.requireFunctions({ functionName }, MASK_VERSION)

    local photo = openPhoto(params)
    local target = operation ~= "new" and useMask(photo, params) or nil
    local before = readSettledMasks(photo)
    local known, toolCount = {}, 0
    for _, mask in ipairs(before) do
        known[mask.ID] = true
        if mask.ID == target then
            toolCount = #(mask.Tools or {})
        end
    end

    LrDevelopController[functionName](kind[1], kind[2])

    local made
    waitFor(function()
        DevelopSession.assertActive(photo)
        for _, mask in ipairs(readMasks()) do
            local tools = #(mask.Tools or {})
            local isNew = operation == "new" and not known[mask.ID] and tools > 0
            if isNew or (mask.ID == target and tools > toolCount) then
                made = mask
                return true
            end
        end
        return false
    end, kind[1] == "aiSelection" and AI_DETECTION_SECONDS or RANGE_MASK_SECONDS)

    if not made then
        if kind[1] == "rangeMask" then
            return {
                created = false,
                waiting_for_user = true,
                local_id = photo.localIdentifier,
                message = "Lightroom opened the " .. name .. " range tool. Click in the photo to choose the range, "
                    .. "then use list_masks.",
            }
        end
        fail("Lightroom found no " .. name .. " in photo " .. photo.localIdentifier
            .. ". If it shows an alert, close it before the next command.")
    end
    local cleared
    if operation == "new" and selectedMaskId() == made.ID then
        cleared = clearInherited()
    end
    return {
        created = true,
        cleared_sliders = cleared,
        mask_type = name,
        operation = operation,
        local_id = photo.localIdentifier,
        mask = describe(made, selectedMaskId()),
    }
end

function MaskActions.selectMask(params)
    if params.mask_id == nil then
        fail("mask_id is required")
    end
    local photo = openPhoto(params)
    return { mask_id = useMask(photo, params), selected = true, local_id = photo.localIdentifier }
end

function MaskActions.deleteMask(params)
    ActionUtils.requireConfirm(params, "Deleting a mask")
    if params.mask_id == nil then
        fail("mask_id is required")
    end
    local photo = openPhoto(params)
    local id = useMask(photo, params)
    LrDevelopController.deleteMask(id)
    local gone = waitFor(function() return not findMask(readMasks(), id) end, MASK_READ_SECONDS)
    if not gone then
        fail("Lightroom did not delete mask " .. tostring(id) .. ".")
    end
    DevelopSession.flush()
    return { deleted = true, mask_id = id, local_id = photo.localIdentifier }
end

function MaskActions.toggleOverlay(_)
    DevelopSession.requireFunctions({ "toggleOverlay" }, MASK_VERSION)
    LrDevelopController.toggleOverlay()
    return { toggled = true }
end

local function invertedStates(mask)
    local states = {}
    for _, tool in ipairs(mask and mask.Tools or {}) do
        states[#states + 1] = tostring(tool.Type) .. ":" .. tostring(tool.Subtype) .. ":" .. tostring(tool.Inverted == true)
    end
    return table.concat(states, ",")
end

-- invertMask flips the whole mask. toggleInvertMaskTool, used before, only
-- flips one of its components.
function MaskActions.toggleInvert(params)
    local photo = openPhoto(params)
    local id = useMask(photo, params)
    local before = invertedStates(findMask(readMasks(), id))
    LrDevelopController.invertMask(id)
    local after
    local confirmed = waitFor(function()
        after = findMask(readMasks(), id)
        return after ~= nil and invertedStates(after) ~= before
    end, MASK_READ_SECONDS)
    DevelopSession.flush()
    return {
        mask_id = id,
        inverted = confirmed,
        local_id = photo.localIdentifier,
        mask = after and describe(after, selectedMaskId()) or nil,
    }
end

function MaskActions.getLocalSettings(params)
    local photo = openPhoto(params)
    local id = useMask(photo, params)
    local settings, unavailable = {}, {}
    for _, name in ipairs(LOCAL_PARAMS) do
        local ok, value = LrTasks.pcall(LrDevelopController.getValue, name)
        if ok and value ~= nil then
            settings[name] = value
        else
            unavailable[#unavailable + 1] = name
        end
    end
    return { local_id = photo.localIdentifier, mask_id = id, settings = settings, unavailable = unavailable }
end

function MaskActions.setLocalSettings(params)
    if type(params.settings) ~= "table" or next(params.settings) == nil then
        fail("settings must hold at least one local_* value")
    end
    local known = {}
    for _, name in ipairs(LOCAL_PARAMS) do
        known[name] = true
    end
    for name, value in pairs(params.settings) do
        if not known[name] then
            fail("Unknown local setting " .. tostring(name) .. ". Use list_local_params.")
        end
        if type(value) ~= "number" then
            fail(name .. " must be a number")
        end
    end

    local photo = openPhoto(params)
    local id = useMask(photo, params)
    for name, value in pairs(params.settings) do
        LrDevelopController.setValue(name, value)
    end
    DevelopSession.flush()

    local applied, notApplied
    waitFor(function()
        applied, notApplied = {}, {}
        for name, wanted in pairs(params.settings) do
            local ok, actual = LrTasks.pcall(LrDevelopController.getValue, name)
            local tolerance = name == "local_Exposure" and 0.011 or 0.51
            if ok and type(actual) == "number" and math.abs(actual - wanted) <= tolerance then
                applied[name] = actual
            else
                notApplied[#notApplied + 1] = { parameter = name, wanted = wanted, actual = ok and actual or nil }
            end
        end
        return #notApplied == 0
    end, WRITE_CONFIRM_SECONDS)
    if next(applied) == nil then
        fail("Lightroom kept none of these local settings on mask " .. tostring(id) .. ".")
    end
    return { local_id = photo.localIdentifier, mask_id = id, applied = applied, not_applied = notApplied }
end

-- Lightroom only takes the precise colors of a mask through its own panel: writing them in
-- the stored mask is refused.
function MaskActions.addPointColor(params)
    DevelopSession.requireFunctions({ "addPointColorSwatch" }, "13.2")
    local swatch = EnhanceActions.swatchFrom(params)
    local photo = openPhoto(params)
    local id = useMask(photo, params)
    local function count()
        for _, mask in ipairs((photo:getDevelopSettings() or {}).MaskGroupBasedCorrections or {}) do
            if mask.CorrectionID == id then
                return #(type(mask.LocalPointColors) == "table" and mask.LocalPointColors or {})
            end
        end
        return 0
    end
    local before = count()
    LrDevelopController.addPointColorSwatch(swatch, true)
    DevelopSession.flush()
    if not waitFor(function() return count() > before end, MASK_READ_SECONDS) then
        fail("Lightroom did not save the color in mask " .. tostring(id) .. ".")
    end
    return { status = "applied", local_id = photo.localIdentifier, mask_id = id, point_colors = count() }
end

function MaskActions.clearPointColors(params)
    DevelopSession.requireFunctions({ "deletePointColorSwatch" }, "13.2")
    local photo = openPhoto(params)
    local id = useMask(photo, params)
    LrDevelopController.deletePointColorSwatch(true, nil, true)
    DevelopSession.flush()
    return { status = "applied", local_id = photo.localIdentifier, mask_id = id }
end

function MaskActions.listLocalParams(_)
    return { parameters = LOCAL_PARAMS, count = #LOCAL_PARAMS }
end

return MaskActions
