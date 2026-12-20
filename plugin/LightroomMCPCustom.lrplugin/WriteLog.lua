-- The outcome of recent writes, by request ID. When the reply to a write is lost, the
-- assistant can ask later whether it ran, instead of sending it again.
local WriteLog = {}

local KEPT = 100
local KEPT_SECONDS = 15 * 60

local entries, order = {}, {}

local function forgetOld()
    local now = os.time()
    while #order > 0 do
        local oldest = entries[order[1]]
        if #order <= KEPT and (oldest == nil or now - oldest.started < KEPT_SECONDS) then
            break
        end
        entries[table.remove(order, 1)] = nil
    end
end

function WriteLog.start(id, command)
    if type(id) ~= "string" or id == "" then return end
    entries[id] = { command = command, state = "running", started = os.time() }
    order[#order + 1] = id
    forgetOld()
end

function WriteLog.finish(id, reply)
    local entry = entries[id]
    if not entry then return end
    entry.state = reply.success and "done" or "failed"
    entry.result = reply.result
    entry.error = reply.error
    entry.seconds = os.time() - entry.started
end

function WriteLog.result(params)
    forgetOld()
    local entry = entries[params.request_id]
    if not entry then
        return {
            state = "unknown",
            note = "Lightroom has no trace of this request: it never arrived, it is older than 15 minutes, "
                .. "or Lightroom was restarted since. Read the current state before trying again.",
        }
    end
    return {
        state = entry.state, command = entry.command, result = entry.result, error = entry.error,
        seconds = entry.seconds or (os.time() - entry.started),
    }
end

return WriteLog
