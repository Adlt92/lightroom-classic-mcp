local LrFileUtils = import "LrFileUtils"
local LrPathUtils = import "LrPathUtils"

local Config = {
    NAME = "Lightroom MCP Custom",
    VERSION = "0.7.0",
    PORT_FILE_NAME = "lightroom_mcp_custom_ports.json",
    -- Where 0.4.0 wrote the port file. Anyone on the machine can write to /tmp.
    LEGACY_PORT_FILE = "/tmp/lightroom_mcp_custom_ports.json",
}

-- The user's own Lightroom folder. The server looks in the same place.
function Config.portFile()
    local folder = LrPathUtils.getStandardFilePath("home")
    local parts = WIN_ENV and { "AppData", "Roaming", "Adobe", "Lightroom" }
        or { "Library", "Application Support", "Adobe", "Lightroom" }
    for _, part in ipairs(parts) do
        folder = LrPathUtils.child(folder, part)
    end
    if not LrFileUtils.exists(folder) then
        LrFileUtils.createAllDirectories(folder)
    end
    return LrPathUtils.child(folder, Config.PORT_FILE_NAME)
end

return Config
