"""Runs the real plugin code in Lua 5.1 against the fake Lightroom of fake_sdk.lua."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from lupa.lua51 import LuaRuntime

PLUGIN_DIR = Path(__file__).parents[1] / "plugin" / "LightroomMCPCustom.lrplugin"
CATALOG = "/catalogs/2026.lrcat"

_LOADER = """
function(plugin_dir, sdk_path)
    world = dofile(sdk_path)
    local loaded = {}
    function import(name) return assert(world.sdk[name], "no fake for " .. name) end
    function require(name)
        if name == "Logger" then
            local quiet = function() end
            return { debug = quiet, info = quiet, warn = quiet, error = quiet, getPath = quiet }
        end
        if loaded[name] == nil then loaded[name] = dofile(plugin_dir .. "/" .. name .. ".lua") end
        return loaded[name]
    end
    _PLUGIN = {}
    LightroomMCPCustom = false
    WIN_ENV = false
    -- A misspelled name is an error here, instead of a silent nil.
    setmetatable(_G, {
        __index = function(_, name) error("undeclared name: " .. tostring(name), 2) end,
        __newindex = function(_, name) error("new global: " .. tostring(name), 2) end,
    })
    local real_time = os.time
    os.time = function(t) if t then return real_time(t) end return world.clock end
    return function(text)
        local JSON = require "JSON"
        return JSON.encode(require("CommandRouter").dispatch(JSON.decode(text)))
    end
end
"""


class LuaPlugin:
    """One fake Lightroom with the plugin loaded."""

    def __init__(self, photos: int = 0, windows: bool = False) -> None:
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        loader = _LOADER.replace("WIN_ENV = false", f"WIN_ENV = {str(windows).lower()}")
        self._dispatch = self.lua.eval(loader)(
            str(PLUGIN_DIR), str(Path(__file__).with_name("fake_sdk.lua"))
        )
        for number in range(1, photos + 1):
            self.run(f"world.addPhoto({number})")

    def run(self, code: str) -> Any:
        return self.lua.execute(code)

    def get(self, expression: str) -> Any:
        return self.lua.eval(expression)

    def select(self, *ids: int) -> None:
        self.run("world.select(" + ",".join(f"world.photos[{i}]" for i in ids) + ")")

    def raw(self, command: str, params: dict[str, Any] | None = None, **request: Any) -> dict[str, Any]:
        request.setdefault("expected_catalog", CATALOG)
        payload = {"id": "1", "command": command, "params": params or {}, **request}
        return json.loads(self._dispatch(json.dumps(payload)))

    def call(self, command: str, params: dict[str, Any] | None = None) -> Any:
        reply = self.raw(command, params)
        assert reply["success"], reply["error"]["message"]
        return reply["result"]

    def error(self, command: str, params: dict[str, Any] | None = None) -> str:
        reply = self.raw(command, params)
        assert not reply["success"], f"{command} should have failed: {reply}"
        return reply["error"]["message"]
