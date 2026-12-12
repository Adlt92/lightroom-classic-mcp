-- Tethered shooting with the camera connected to this computer.
local LrTasks = import "LrTasks"

local ActionUtils = require "ActionUtils"
local DevelopSession = require "DevelopSession"

local TetherActions = {}

local fail = ActionUtils.fail

local function tether()
    local ok, module = pcall(import, "LrTether")
    if not ok or type(module) ~= "table" then
        fail("This Lightroom has no tethered shooting for plugins.")
    end
    return module
end

function TetherActions.status()
    return { active = tether().isTetherActive() == true }
end

-- Lightroom shows a window and waits for the user, so this does not wait for it.
function TetherActions.start()
    local module = tether()
    if module.isTetherActive() then
        return { active = true, already = true }
    end
    LrTasks.startAsyncTask(function() module.startTether() end)
    return {
        active = false,
        note = "Lightroom opens its tethered shooting window. The user names the session and confirms. "
            .. "Then get_tether_status says whether it started.",
    }
end

function TetherActions.stop()
    local module = tether()
    if not module.isTetherActive() then
        return { active = false, already = true }
    end
    module.stopTether()
    DevelopSession.waitFor(function() return not module.isTetherActive() end, 5)
    return { active = module.isTetherActive() == true }
end

function TetherActions.capture(params)
    local module = tether()
    if not module.isTetherActive() then
        fail("No tethered shooting session is open. Use start_tethered_capture first.")
    end
    local catalog = ActionUtils.getCatalog()
    local known, before = {}, catalog:getAllPhotos()
    for _, photo in ipairs(before) do
        known[photo.localIdentifier] = true
    end
    module.triggerCapture()
    local arrived = {}
    for _ = 1, math.min(math.max(tonumber(params.wait_seconds) or 20, 0), 60) do
        LrTasks.sleep(1)
        local now = catalog:getAllPhotos()
        if #now > #before then
            for _, photo in ipairs(now) do
                if not known[photo.localIdentifier] then arrived[#arrived + 1] = photo end
            end
            break
        end
    end
    return {
        triggered = true,
        photos = ActionUtils.summaries(arrived),
        note = #arrived == 0 and "The photo is not in the catalog yet. Check the camera." or nil,
    }
end

return TetherActions
