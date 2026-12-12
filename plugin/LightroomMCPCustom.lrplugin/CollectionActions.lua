local LrTasks = import "LrTasks"

local ActionUtils = require "ActionUtils"
local SearchQuery = require "SearchQuery"

local CollectionActions = {}

local fail = ActionUtils.fail

local MAX_DEPTH = 10

local function describe(collection)
    local ok, result = LrTasks.pcall(function()
        return {
            local_id = collection.localIdentifier,
            name = collection:getName(),
            is_smart = collection:isSmartCollection(),
            photo_count = #(collection:getPhotos() or {}),
        }
    end)
    if ok then
        return result
    end
    return { local_id = collection.localIdentifier, name = "(error reading collection)" }
end

local function walk(parent, depth, out)
    if depth > MAX_DEPTH then
        return out
    end
    for _, collection in ipairs(parent:getChildCollections() or {}) do
        local entry = describe(collection)
        entry.type = "collection"
        entry.depth = depth
        out[#out + 1] = entry
    end
    for _, set in ipairs(parent:getChildCollectionSets() or {}) do
        out[#out + 1] = {
            local_id = set.localIdentifier,
            name = set:getName(),
            type = "collection_set",
            depth = depth,
        }
        walk(set, depth + 1, out)
    end
    return out
end

-- getCollectionByLocalIdentifier finds collections and collection sets alike.
local function find(id, wantedType)
    local number = tonumber(id)
    if not number then
        fail("A collection ID must be a number, got " .. tostring(id))
    end
    local collection = ActionUtils.getCatalog():getCollectionByLocalIdentifier(number)
    if not collection then
        fail("Collection not found: " .. number)
    end
    local kind = collection:type()
    if wantedType and kind ~= wantedType then
        fail("ID " .. number .. " is a " .. tostring(kind) .. ", not a " .. wantedType .. ".")
    end
    return collection
end

local function parentOf(params)
    if params.parent_id == nil then
        return nil
    end
    return find(params.parent_id, "LrCollectionSet")
end

function CollectionActions.listCollections(_)
    local items = walk(ActionUtils.getCatalog(), 0, {})
    return { count = #items, collections = items, catalog = ActionUtils.catalogPath() }
end

function CollectionActions.getPhotos(params)
    local collection = find(params.collection_id, "LrCollection")
    local page = ActionUtils.page(collection:getPhotos() or {}, params, 100)
    page.collection = describe(collection)
    return page
end

local function named(siblings, name)
    for _, sibling in ipairs(siblings or {}) do
        if sibling:getName() == name then
            return true
        end
    end
    return false
end

-- A new collection only becomes readable once the write gate has closed.
local function create(actionName, make)
    local collection
    ActionUtils.write(actionName, function()
        collection = make(ActionUtils.getCatalog())
    end)
    if not collection then
        fail("Lightroom did not create it. One with this name may already exist there.")
    end
    return collection
end

function CollectionActions.createCollection(params)
    local name = ActionUtils.requireString(params, "name")
    local parent = parentOf(params)
    local existed = named((parent or ActionUtils.getCatalog()):getChildCollections(), name)
    local collection = create("MCP Create Collection", function(catalog)
        return catalog:createCollection(name, parent, true)
    end)
    return { created = not existed, collection = describe(collection) }
end

function CollectionActions.createSet(params)
    local name = ActionUtils.requireString(params, "name")
    local parent = parentOf(params)
    local existed = named((parent or ActionUtils.getCatalog()):getChildCollectionSets(), name)
    local set = create("MCP Create Collection Set", function(catalog)
        return catalog:createCollectionSet(name, parent, true)
    end)
    return { created = not existed, collection_set = { local_id = set.localIdentifier, name = set:getName() } }
end

function CollectionActions.createSmart(params)
    local name = ActionUtils.requireString(params, "name")
    local query = SearchQuery.build(params.filters or {})
    if #query == 0 then
        fail("A smart collection needs at least one filter.")
    end
    local parent = parentOf(params)
    local collection = create("MCP Create Smart Collection", function(catalog)
        return catalog:createSmartCollection(name, query, parent, false)
    end)
    return { created = true, collection = describe(collection) }
end

local function editable(params)
    local collection = find(params.collection_id, "LrCollection")
    if collection:isSmartCollection() then
        fail("\"" .. collection:getName() .. "\" is a smart collection: its rules choose the photos.")
    end
    return collection
end

local function changeMembers(actionName, params, change, shouldContain)
    local collection = editable(params)
    local photos, missing = ActionUtils.resolveTargets(params)
    ActionUtils.write(actionName, function()
        change(collection, photos)
    end)

    local inside = {}
    for _, photo in ipairs(collection:getPhotos() or {}) do
        inside[photo.localIdentifier] = true
    end
    local changed, unchanged = 0, {}
    for _, photo in ipairs(photos) do
        if (inside[photo.localIdentifier] == true) == shouldContain then
            changed = changed + 1
        else
            unchanged[#unchanged + 1] = photo.localIdentifier
        end
    end
    return collection, changed, unchanged, missing
end

function CollectionActions.addToCollection(params)
    local collection, added, failed, missing = changeMembers("MCP Add to Collection", params,
        function(target, photos) target:addPhotos(photos) end, true)
    return { collection = describe(collection), added = added, not_added = failed, missing_ids = missing }
end

function CollectionActions.removeFromCollection(params)
    local collection, removed, failed, missing = changeMembers("MCP Remove from Collection", params,
        function(target, photos) target:removePhotos(photos) end, false)
    return { collection = describe(collection), removed = removed, not_removed = failed, missing_ids = missing }
end

function CollectionActions.deleteCollection(params)
    ActionUtils.requireConfirm(params, "Deleting a collection")
    local collection = find(params.collection_id)
    local name = collection:getName()
    local kind = collection:type()
    if kind == "LrCollectionSet" then
        local inside = walk(collection, 0, {})
        if #inside > 0 then
            fail("\"" .. name .. "\" is a set holding " .. #inside .. " collections. Delete those first.")
        end
    end
    ActionUtils.write("MCP Delete Collection", function()
        collection:delete()
    end)
    return { deleted = true, collection_id = tonumber(params.collection_id), name = name }
end

-- Renames or moves a collection or a set, or gives a smart collection new rules.
function CollectionActions.update(params)
    local target = find(params.collection_id)
    local isSet = target:type() == "LrCollectionSet"
    local name = params.name ~= nil and ActionUtils.requireString(params, "name") or nil
    local rules
    if params.filters ~= nil then
        if isSet or not target:isSmartCollection() then
            fail("Only a smart collection has rules.")
        end
        rules = SearchQuery.build(params.filters)
        if #rules == 0 then
            fail("A smart collection needs at least one filter.")
        end
    end
    local parent = parentOf(params)
    local moves = parent ~= nil or params.to_top == true
    if not name and not rules and not moves then
        fail("Give a new name, a parent, or filters.")
    end
    local above = parent
    while above do
        if above.localIdentifier == target.localIdentifier then
            fail("A set cannot go inside itself.")
        end
        above = above:getParent()
    end
    ActionUtils.write("MCP Update Collection", function()
        if name then target:setName(name) end
        if moves then target:setParent(parent) end
        if rules then target:setSearchDescription(rules) end
    end)
    local current = target:getParent()
    if name and target:getName() ~= name then
        fail("Lightroom did not keep the name. Another collection may already have it there.")
    end
    if moves and (current and current.localIdentifier) ~= (parent and parent.localIdentifier) then
        fail("Lightroom did not move it.")
    end
    return {
        updated = true,
        parent_id = current and current.localIdentifier or nil,
        collection = isSet and { local_id = target.localIdentifier, name = target:getName() } or describe(target),
    }
end

-- A regular collection with exactly these photos, made at the top when it is missing.
-- Modules such as Print only show photos of the current source.
function CollectionActions.showTogether(name, photos)
    local catalog = ActionUtils.getCatalog()
    local collection = create("MCP Create Collection", function()
        return catalog:createCollection(name, nil, true)
    end)
    if collection:isSmartCollection() then
        fail("\"" .. name .. "\" is a smart collection of yours. Rename it, then try again.")
    end
    ActionUtils.write("MCP Fill Collection", function()
        collection:removeAllPhotos()
        collection:addPhotos(photos)
    end)
    catalog:setActiveSources({ collection })
    return collection
end

CollectionActions.find = find

return CollectionActions
