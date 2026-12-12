-- Lightroom runs this when it quits. It waits for doneFunction, and warns about
-- the plugin if that never comes.
local LrTasks = import "LrTasks"

local Logger = require "Logger"
local SocketBridge = require "SocketBridge"

local STEP_SECONDS = 0.1
local MAX_STEPS = 20

return {
    LrShutdownFunction = function(doneFunction, progressFunction)
        Logger.info("AppShutdown invoked")
        local ok, err = LrTasks.pcall(function()
            SocketBridge.stop()
            -- The socket task notices the stop within a fraction of a second.
            local step = 0
            while not SocketBridge.isFinished() and step < MAX_STEPS and LrTasks.canYield() do
                step = step + 1
                progressFunction(step / MAX_STEPS, "Closing the Lightroom MCP bridge")
                LrTasks.sleep(STEP_SECONDS)
            end
        end)
        if not ok then
            Logger.error("AppShutdown failed: " .. tostring(err))
        end
        doneFunction()
    end,
}
