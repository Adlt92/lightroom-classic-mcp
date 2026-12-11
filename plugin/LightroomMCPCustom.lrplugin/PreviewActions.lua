-- JPEG previews as Lightroom renders them, with the edits applied.
-- Adapted from Automaat/lightroom-mcp (MIT, see THIRD_PARTY_NOTICES.md).
local LrDate = import "LrDate"
local LrStringUtils = import "LrStringUtils"
local LrTasks = import "LrTasks"

local ActionUtils = require "ActionUtils"
local DevelopSession = require "DevelopSession"

local PreviewActions = {}

local fail = ActionUtils.fail

local MIN_EDGE, MAX_EDGE, DEFAULT_EDGE = 64, 2048, 1024
local TIMEOUT_SECONDS = 25
local POLL_SECONDS = 0.05
local MAX_PHOTOS = 12
-- Base64 adds a third, and the server accepts replies up to 16 MiB.
local MAX_TOTAL_BYTES = 8 * 1024 * 1024
local MAX_IMAGE_BYTES = 3.5 * 1024 * 1024

local function render(photo, edge, deadline)
    local done, data, problem = false, nil, nil
    -- Lightroom cancels the request when its object is no longer referenced.
    local request = photo:requestJpegThumbnail(edge, edge, function(jpeg, message)
        if not done then
            done, data, problem = true, jpeg, message
        end
    end)
    while request and not done and LrDate.currentTime() < deadline do
        LrTasks.sleep(POLL_SECONDS)
    end
    if not done then
        fail("the preview was not ready in time")
    end
    if not data then
        fail("Lightroom returned no preview: " .. tostring(problem))
    end
    return data
end

local function edgeOf(params, default)
    local edge = tonumber(params.size) or default
    return math.floor(math.min(MAX_EDGE, math.max(MIN_EDGE, edge)))
end

-- Lightroom answers with a cached preview at least as large as asked, which can
-- be far larger. The server scales it down.
local function renderWithin(photo, edge, deadline)
    local wanted = edge
    local data = render(photo, wanted, deadline)
    while #data > MAX_IMAGE_BYTES and wanted > MIN_EDGE do
        wanted = math.max(MIN_EDGE, math.floor(wanted / 2))
        data = render(photo, wanted, deadline)
    end
    return data
end

function PreviewActions.getPreviews(params)
    local photos, missing
    if params.local_ids == nil and params.all_selected ~= true then
        photos, missing = { ActionUtils.resolveOne(nil) }, {}
    else
        photos, missing = ActionUtils.resolveTargets(params)
    end
    local edge = edgeOf(params, #photos > 1 and 512 or DEFAULT_EDGE)
    local deadline = LrDate.currentTime() + TIMEOUT_SECONDS
    local previews, remaining, total = {}, {}, 0

    for index, photo in ipairs(photos) do
        if index > MAX_PHOTOS or total >= MAX_TOTAL_BYTES or LrDate.currentTime() >= deadline then
            remaining[#remaining + 1] = photo.localIdentifier
        else
            local ok, jpeg = LrTasks.pcall(function()
                if DevelopSession.isOpen(photo) then
                    return DevelopSession.outsideDevelop("preview", function()
                        return renderWithin(photo, edge, deadline)
                    end)
                end
                return renderWithin(photo, edge, deadline)
            end)
            local entry = {
                local_id = photo.localIdentifier,
                file_name = photo:getFormattedMetadata("fileName"),
            }
            if ok then
                total = total + #jpeg
                entry.mime_type = "image/jpeg"
                entry.data = LrStringUtils.encodeBase64(jpeg)
                entry.capture_time = photo:getRawMetadata("dateTimeOriginal")
            else
                entry.error = tostring(jpeg)
            end
            previews[#previews + 1] = entry
        end
    end
    return { previews = previews, remaining_ids = remaining, missing_ids = missing }
end

return PreviewActions
