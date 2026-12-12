-- The publish services the user has set up in Lightroom.
local ActionUtils = require "ActionUtils"
local DevelopSession = require "DevelopSession"

local PublishActions = {}

local fail = ActionUtils.fail

local PUBLISH_SECONDS = 240

local function services()
    return ActionUtils.getCatalog():getPublishServices(nil) or {}
end

local function walk(parent, out)
    for _, collection in ipairs(parent:getChildCollections() or {}) do
        local toPublish = 0
        local published = collection:getPublishedPhotos() or {}
        for _, item in ipairs(published) do
            if item:getEditedFlag() then toPublish = toPublish + 1 end
        end
        out[#out + 1] = {
            local_id = collection.localIdentifier,
            name = collection:getName(),
            is_smart = collection:isSmartCollection(),
            photo_count = #(collection:getPhotos() or {}),
            published = #published,
            modified_since = toPublish,
        }
    end
    for _, set in ipairs(parent:getChildCollectionSets() or {}) do
        walk(set, out)
    end
    return out
end

function PublishActions.list(_)
    local out = {}
    for index, service in ipairs(services()) do
        out[index] = {
            service_id = service.localIdentifier,
            name = service:getName(),
            plugin = service:getPluginId(),
            collections = walk(service, {}),
        }
    end
    return { count = #out, services = out }
end

local function collectionFrom(params)
    local id = tonumber(params.collection_id)
    local collection = id and ActionUtils.getCatalog():getPublishedCollectionByLocalIdentifier(id)
    if not collection then
        fail("No published collection has this ID. Use list_publish_services.")
    end
    return collection
end

function PublishActions.createCollection(params)
    local name = ActionUtils.requireString(params, "name")
    for _, service in ipairs(services()) do
        if service.localIdentifier == tonumber(params.service_id) then
            local made
            ActionUtils.write("MCP Create Published Collection", function()
                made = service:createPublishedCollection(name, nil, true)
            end)
            if not made then fail("Lightroom did not create it.") end
            return { created = true, local_id = made.localIdentifier, name = made:getName() }
        end
    end
    fail("No publish service has this ID. Use list_publish_services.")
end

function PublishActions.addPhotos(params)
    local collection = collectionFrom(params)
    if collection:isSmartCollection() then fail("The rules of a smart collection choose its photos.") end
    local photos, missing = ActionUtils.resolveTargets(params)
    ActionUtils.write("MCP Add to Published Collection", function()
        collection:addPhotos(photos)
    end)
    return { photo_count = #(collection:getPhotos() or {}), added = #photos, missing_ids = missing }
end

function PublishActions.publishNow(params)
    ActionUtils.requireConfirm(params, "Publishing photos to " .. tostring(collectionFrom(params):getName()))
    local collection = collectionFrom(params)
    local done = false
    collection:publishNow(function() done = true end)
    DevelopSession.waitFor(function() return done end, PUBLISH_SECONDS)
    return { finished = done, name = collection:getName(), published = #(collection:getPublishedPhotos() or {}) }
end

return PublishActions
