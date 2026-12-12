-- What Lightroom shows: its modules and its own slideshow.
local LrApplicationView = import "LrApplicationView"
local LrSlideshow = import "LrSlideshow"

local ActionUtils = require "ActionUtils"
local DevelopSession = require "DevelopSession"

local ViewActions = {}

local MODULES = { library = true, develop = true, map = true, book = true, slideshow = true, print = true, web = true }
local SWITCH_SECONDS = 10

function ViewActions.openModule(params)
    local name = ActionUtils.requireString(params, "module")
    if not MODULES[name] then
        ActionUtils.fail("module must be library, develop, map, book, slideshow, print or web")
    end
    LrApplicationView.switchToModule(name)
    local opened = DevelopSession.waitFor(function()
        return LrApplicationView.getCurrentModuleName() == name
    end, SWITCH_SECONDS)
    if not opened then
        ActionUtils.fail("Lightroom did not open the " .. name .. " module. It may be hidden, or showing a dialog.")
    end
    return { module = name }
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
