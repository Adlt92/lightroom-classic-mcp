local LrFileUtils = import "LrFileUtils"
local LrFunctionContext = import "LrFunctionContext"
local LrSocket = import "LrSocket"
local LrTasks = import "LrTasks"
local LrUUID = import "LrUUID"

local Config = require "Config"
local Logger = require "Logger"
local JSON = require "JSON"
local CommandRouter = require "CommandRouter"

local SocketBridge = {}

local state = {
    running = false,
    senderSocket = nil,
    receiverSocket = nil,
    senderPort = nil,
    receiverPort = nil,
    senderConnected = false,
    receiverConnected = false,
    senderConnectedAt = nil,
    receiveBuffer = "",
    sessionId = nil,
    startedAt = nil,
    token = nil,
    needsRestart = false,
    -- Grows at each stop, so that a restart still waiting knows it was cancelled.
    stops = 0,
    openLoops = 0,
}

local PORT_FILE = Config.portFile()
local MAX_REQUEST_BYTES = 16 * 1024 * 1024

local function cleanupPortFile()
    for _, path in ipairs({ PORT_FILE, Config.LEGACY_PORT_FILE }) do
        if LrFileUtils.exists(path) then
            LrFileUtils.delete(path)
        end
    end
end

local function writePortFileIfReady()
    if state.senderPort and state.receiverPort then
        local payload = JSON.encode({
            send_port = state.senderPort,
            receive_port = state.receiverPort,
            session_id = state.sessionId,
            token = state.token,
            started_at = state.startedAt,
            plugin = Config.NAME,
            version = Config.VERSION,
        })
        local file = io.open(PORT_FILE, "w")
        if file then
            file:write(payload)
            file:write("\n")
            file:close()
            Logger.debug("Wrote port file " .. PORT_FILE)
        else
            Logger.error("Failed to write port file " .. PORT_FILE)
        end
    end
end

local function socketKey(socketObj)
    if not socketObj then
        return nil
    end
    local ok, key = pcall(function()
        return tostring(socketObj)
    end)
    if ok then
        return key
    end
    return nil
end

local function sendLine(socketObj, line)
    local ok, sent, err, partial = pcall(function()
        return socketObj:send(line)
    end)
    if not ok then
        return false, "send threw: " .. tostring(sent)
    end

    if sent == nil then
        -- LrSocket:send may return no values on success; treat that as success.
        if err == nil and partial == nil then
            return true, "sent"
        end
        return false, tostring(err or "send failed")
    end

    if sent == false then
        return false, tostring(err or "send failed")
    end

    if type(sent) == "number" then
        local n = #line
        if sent < n then
            local progressed = partial
            if type(progressed) ~= "number" then
                progressed = err
            end
            return false, string.format(
                "partial send (%s/%s), err=%s",
                tostring(progressed or sent),
                tostring(n),
                tostring(err)
            )
        end
    end

    return true, tostring(sent)
end

local function sendResponse(response, preferredSocket)
    local ok, encoded = pcall(function()
        return JSON.encode(response)
    end)
    if not ok then
        Logger.error("JSON encode failure for response: " .. tostring(encoded))
        return false
    end

    local originalLength = #encoded
    encoded = string.gsub(encoded, "\r", "")
    encoded = string.gsub(encoded, "\n", "")
    if #encoded ~= originalLength then
        Logger.debug("Normalized JSON response length from " .. tostring(originalLength) .. " to " .. tostring(#encoded))
    end

    local responseLine = encoded .. "\n"
    local candidates = {}
    local seen = {}

    local function enqueueCandidate(name, socketObj, connected)
        if not socketObj or not connected then
            return
        end
        local key = socketKey(socketObj)
        if key and seen[key] then
            return
        end
        if key then
            seen[key] = true
        end
        candidates[#candidates + 1] = {
            name = name,
            socket = socketObj,
        }
    end

    -- Sender-first has been the most reliable delivery path in Lightroom.
    enqueueCandidate("sender", state.senderSocket, state.senderConnected)
    enqueueCandidate("receiver", state.receiverSocket, state.receiverConnected)

    for _, candidate in ipairs(candidates) do
        local sendOk, detail = sendLine(candidate.socket, responseLine)
        if sendOk then
            Logger.debug("Sent response via " .. candidate.name .. " socket (" .. tostring(detail) .. ")")
            return true
        end
        Logger.warn("Socket send via " .. candidate.name .. " failed: " .. tostring(detail))
        if candidate.name == "sender" then
            state.senderConnected = false
        elseif candidate.name == "receiver" then
            state.receiverConnected = false
        end
    end

    -- Last resort: try whichever sockets exist even if connection state looked stale.
    local emergency = {
        { name = "sender-emergency", socket = state.senderSocket },
        { name = "receiver-emergency", socket = state.receiverSocket },
    }
    for _, candidate in ipairs(emergency) do
        local key = socketKey(candidate.socket)
        if candidate.socket and (not key or not seen[key]) then
            local sendOk, detail = sendLine(candidate.socket, responseLine)
            if sendOk then
                Logger.warn("Sent response via " .. candidate.name .. " fallback")
                return true
            end
            Logger.warn("Fallback send via " .. candidate.name .. " failed: " .. tostring(detail))
        end
    end

    Logger.warn("Cannot send response: no connected socket accepted payload")
    return false
end

-- Returns false when the text is not a complete JSON request.
local function handleMessageLine(line, sourceSocket)
    if line == nil or line:match("^%s*$") then
        return true
    end

    local ok, request = pcall(JSON.decode, line)
    if not ok then
        return false, tostring(request)
    end

    -- A web page can reach a local port too. Only a client that could read the
    -- port file knows this session's token.
    if type(request) ~= "table" or request.token ~= state.token then
        Logger.warn("Refused a request without this session's token")
        sendResponse({
            id = type(request) == "table" and request.id or nil,
            success = false,
            error = { code = "UNAUTHORIZED", message = "wrong or missing session token" },
        }, sourceSocket)
        return true
    end

    LrTasks.startAsyncTask(function()
        sendResponse(CommandRouter.dispatch(request), sourceSocket)
    end)
    return true
end

local function processChunk(chunk, sourceSocket)
    if type(chunk) ~= "string" or chunk == "" then
        return
    end

    state.receiveBuffer = state.receiveBuffer .. chunk

    while true do
        local nl = string.find(state.receiveBuffer, "\n", 1, true)
        if not nl then
            break
        end

        local line = string.sub(state.receiveBuffer, 1, nl - 1)
        state.receiveBuffer = string.sub(state.receiveBuffer, nl + 1)

        local handled, problem = handleMessageLine(line, sourceSocket)
        if not handled then
            Logger.error("Invalid JSON request: " .. problem)
        end
    end

    -- LrSocket may deliver a whole request without its newline, or only the
    -- first part of a long one. Keep the part until the rest arrives.
    if state.receiveBuffer ~= "" and handleMessageLine(state.receiveBuffer, sourceSocket) then
        state.receiveBuffer = ""
    elseif #state.receiveBuffer > MAX_REQUEST_BYTES then
        Logger.error("Dropped an unfinished request over " .. MAX_REQUEST_BYTES .. " bytes")
        state.receiveBuffer = ""
    end
end

local function closeBridge()
    if not state.running then
        return
    end
    state.running = false

    for _, socket in ipairs({ state.senderSocket or false, state.receiverSocket or false }) do
        if socket then
            pcall(function()
                socket:close()
            end)
        end
    end

    cleanupPortFile()
end

local function scheduleRestart()
    if state.needsRestart then
        return
    end

    state.needsRestart = true
    local stops = state.stops
    Logger.info("Scheduling bridge restart...")

    LrTasks.startAsyncTask(function()
        LrTasks.sleep(1.0)
        -- A stop during either wait, such as Lightroom quitting, wins.
        if state.stops ~= stops then
            return
        end

        Logger.info("Executing deferred bridge restart")
        closeBridge()
        LrTasks.sleep(0.5)
        if state.stops == stops then
            SocketBridge.start()
        end
    end)
end

function SocketBridge.start()
    if state.running then
        Logger.info("SocketBridge.start called while already running")
        return
    end

    state.running = true
    state.receiveBuffer = ""
    state.senderPort = nil
    state.receiverPort = nil
    state.senderConnected = false
    state.receiverConnected = false
    state.needsRestart = false
    state.startedAt = os.time()
    math.randomseed(state.startedAt)
    state.sessionId = tostring(state.startedAt) .. "-" .. tostring(math.random(100000, 999999))
    state.token = LrUUID.generateUUID()
    local session = state.token
    -- Callbacks of a socket from a previous session can still fire. They must
    -- not restart the current one.
    local function isCurrent()
        return state.running and state.token == session
    end
    cleanupPortFile()

    Logger.info("Starting Lightroom MCP socket bridge")

    LrTasks.startAsyncTask(function()
        LrFunctionContext.callWithContext("LightroomMCPCustomBridge", function(context)
            state.openLoops = state.openLoops + 1
            context:addCleanupHandler(function()
                state.openLoops = state.openLoops - 1
                -- Only true when the sockets could not open or Lightroom ended this task.
                if isCurrent() then
                    Logger.error("The bridge ended on its own")
                    closeBridge()
                end
            end)

            state.senderSocket = LrSocket.bind {
                functionContext = context,
                plugin = _PLUGIN,
                address = "localhost",
                port = 0,
                mode = "send",

                onConnecting = function(_, port)
                    state.senderPort = port
                    Logger.debug("Sender socket listening on port " .. tostring(port))
                    writePortFileIfReady()
                end,

                onConnected = function(_, _)
                    state.senderConnected = true
                    state.senderConnectedAt = os.time()
                    Logger.info("Sender socket connected")
                end,

                onClosed = function(socket)
                    state.senderConnected = false
                    state.senderConnectedAt = nil
                    Logger.warn("Sender socket closed")

                    -- A full restart: reconnect alone does not reliably bring
                    -- both sockets back.
                    if isCurrent() then
                        scheduleRestart()
                    end
                end,

                onError = function(socket, err)
                    if err ~= "timeout" then
                        Logger.error("Sender socket error: " .. tostring(err))
                        if isCurrent() then
                            scheduleRestart()
                        end
                    else
                        Logger.debug("Sender socket timeout")
                        -- Timeout means no client connected yet; keep listening.
                        if isCurrent() then
                            socket:reconnect()
                        end
                    end
                end,
            }

            state.receiverSocket = LrSocket.bind {
                functionContext = context,
                plugin = _PLUGIN,
                address = "localhost",
                port = 0,
                mode = "receive",

                onConnecting = function(_, port)
                    state.receiverPort = port
                    Logger.debug("Receiver socket listening on port " .. tostring(port))
                    writePortFileIfReady()
                end,

                onConnected = function(_, _)
                    state.receiverConnected = true
                    Logger.info("Receiver socket connected")
                end,

                onMessage = function(socketObj, message)
                    Logger.debug("Receiver socket message chunk length: " .. tostring(#(message or "")))
                    processChunk(message, socketObj)
                end,

                onClosed = function(socket)
                    state.receiverConnected = false
                    Logger.warn("Receiver socket closed")

                    if isCurrent() then
                        scheduleRestart()
                    end
                end,

                onError = function(socket, err)
                    if err ~= "timeout" then
                        Logger.error("Receiver socket error: " .. tostring(err))
                        if isCurrent() then
                            scheduleRestart()
                        end
                    else
                        Logger.debug("Receiver socket timeout")
                        -- Timeout means no client connected yet; keep listening.
                        if isCurrent() then
                            socket:reconnect()
                        end
                    end
                end,
            }

            while isCurrent() do
                LrTasks.sleep(0.2)
            end

            -- closeBridge() closed the sockets and removed the port file.
            Logger.info("Socket bridge async loop ended")
        end)
    end)
end

function SocketBridge.stop()
    state.stops = state.stops + 1
    state.needsRestart = false
    if state.running then
        Logger.info("Stopping Lightroom MCP socket bridge")
        closeBridge()
    end
end

-- True once no background task of the bridge is left.
function SocketBridge.isFinished()
    return not state.running and state.openLoops == 0
end

function SocketBridge.status()
    return {
        running = state.running,
        sender_connected = state.senderConnected,
        receiver_connected = state.receiverConnected,
        sender_port = state.senderPort,
        receiver_port = state.receiverPort,
        port_file = PORT_FILE,
        needs_restart = state.needsRestart,
    }
end

return SocketBridge
