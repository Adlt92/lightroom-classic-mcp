"""Starts, restarts and stops the real SocketBridge.lua with fake sockets and a fake clock."""
from __future__ import annotations

import pytest

from lua_plugin import LuaPlugin

_CLOCK = """
local now, tasks = 0, {}
local sdk = world.sdk
local function resume(task)
    local ok, seconds = coroutine.resume(task.thread)
    if not ok then seconds = 0 end -- Lightroom logs a failed task and goes on.
    task.wake = now + (seconds or 0)
end
sdk.LrTasks = {
    -- Lua 5.1 cannot yield across its own pcall. Lightroom's LrTasks.pcall can.
    pcall = function(fn) return true, fn() end,
    canYield = function() return coroutine.running() ~= nil end,
    sleep = function(seconds) coroutine.yield(seconds) end,
    startAsyncTask = function(fn) tasks[#tasks + 1] = { thread = coroutine.create(fn), wake = now } end,
}
sdk.LrFunctionContext = { callWithContext = function(_, fn)
    local cleanup = {}
    local thread = coroutine.create(fn)
    local ok, value = coroutine.resume(thread, { addCleanupHandler = function(_, f) cleanup[#cleanup + 1] = f end })
    while ok and coroutine.status(thread) ~= "dead" do
        coroutine.yield(value)
        ok, value = coroutine.resume(thread)
    end
    for _, f in ipairs(cleanup) do f() end
    if not ok then error(value, 0) end
end }
world.sockets = {}
sdk.LrSocket = { bind = function(options)
    if world.bindFails then error("no port") end
    local socket = { options = options, open = true }
    function socket:close() self.open = false end
    function socket:reconnect() end
    world.sockets[#world.sockets + 1] = socket
    return socket
end }
function world.openSockets()
    local count = 0
    for _, socket in ipairs(world.sockets) do if socket.open then count = count + 1 end end
    return count
end
function world.pass(seconds)
    local stop = now + seconds
    while now < stop do
        now = now + 0.05
        for _, task in ipairs(tasks) do
            if task.wake <= now and coroutine.status(task.thread) ~= "dead" then resume(task) end
        end
    end
end
world.bridge = require("SocketBridge")
"""


@pytest.fixture
def lr() -> LuaPlugin:
    plugin = LuaPlugin()
    plugin.run(_CLOCK)
    return plugin


def _start(lr: LuaPlugin) -> None:
    lr.run("world.bridge.start(); world.pass(1)")
    assert lr.get("world.openSockets()") == 2


def _quit(lr: LuaPlugin) -> None:
    lr.run("""
        world.done = 0
        local shutdown = require("AppShutdown").LrShutdownFunction
        world.sdk.LrTasks.startAsyncTask(function()
            shutdown(function()
                world.done = world.done + 1
                world.finishedWhenDone = world.bridge.isFinished()
            end, function() end)
        end)
    """)


def test_quitting_reports_done_after_the_bridge_is_closed(lr: LuaPlugin) -> None:
    _start(lr)
    _quit(lr)
    lr.run("world.pass(1)")
    assert lr.get("world.done") == 1
    assert lr.get("world.finishedWhenDone") is True
    assert lr.get("world.openSockets()") == 0


def test_quitting_where_waiting_is_impossible_still_reports_done(lr: LuaPlugin) -> None:
    _start(lr)
    lr.run("""
        require("AppShutdown").LrShutdownFunction(function() world.done = true end, function() end)
    """)
    assert lr.get("world.done") is True
    assert lr.get("world.openSockets()") == 0


def test_a_lost_client_restarts_the_bridge(lr: LuaPlugin) -> None:
    _start(lr)
    lr.run("world.sockets[1].options.onClosed(); world.sockets[2].options.onClosed(); world.pass(3)")
    assert lr.get("#world.sockets") == 4
    assert lr.get("world.openSockets()") == 2
    assert lr.get("world.bridge.status().needs_restart") is False


@pytest.mark.parametrize("delay", [0.5, 1.2])
def test_quitting_cancels_a_waiting_restart(lr: LuaPlugin, delay: float) -> None:
    """1.2 s is after the old sockets closed and before the new ones open."""
    _start(lr)
    lr.run(f"world.sockets[1].options.onClosed(); world.pass({delay})")
    _quit(lr)
    lr.run("world.pass(5)")
    assert lr.get("world.done") == 1
    assert lr.get("world.openSockets()") == 0
    assert lr.get("world.bridge.status().running") is False


def test_a_bridge_that_cannot_open_can_be_started_again(lr: LuaPlugin) -> None:
    lr.run("world.bindFails = true; world.bridge.start(); world.pass(1)")
    assert lr.get("world.bridge.status().running") is False
    lr.run("world.bindFails = false")
    _start(lr)


def test_lightroom_is_told_which_script_to_run_when_it_quits(lr: LuaPlugin) -> None:
    assert lr.get('require("Info").LrShutdownApp') == "AppShutdown.lua"
