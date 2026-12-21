-- A small Lightroom: one catalog, photos, a selection, masks. It copies the
-- behaviours that caused bugs, such as ignoring unknown develop keys.
local world = { clock = 1000, photos = {}, selection = {}, active = nil, module = "library", log = {}, gate = nil }

local function copy(value)
    if type(value) ~= "table" then return value end
    local out = {}
    for k, v in pairs(value) do out[k] = copy(v) end
    return out
end
world.copy = copy

local Photo = {}
Photo.__index = Photo

function Photo:requireGate() assert(world.gate, "write access required") end
function Photo:getRawMetadata(key)
    assert(key ~= "fileName", "Unknown key: fileName")
    return self.raw[key]
end
function Photo:getFormattedMetadata(key)
    assert(key ~= "altTextAccessibility", "Unknown key: " .. key)
    return self.formatted[key]
end
function Photo:setRawMetadata(key, value)
    self:requireGate()
    if self.locked then error("photo is locked") end
    if key == "rating" then assert(value == nil or (value >= 1 and value <= 5), "invalid rating") end
    if world.rejected and world.rejected[key] then error("Unknown key: " .. key) end
    self.raw[key] = value
    self.formatted[key] = value
end
function Photo:isAvailableForEditing() return not (world.lockedFor and world.lockedFor > 0) end
function Photo:getDevelopSettings() return copy(self.settings) end
function Photo:applyDevelopSettings(settings, history)
    self:requireGate()
    if self.locked then error("photo is locked") end
    self.history = history
    for key, value in pairs(settings) do
        -- Lightroom keeps what it knows and drops the rest without an error.
        if key == "MaskGroupBasedCorrections" then
            self.settings[key] = world.storeMasks(value)
        elseif self.settings[key] ~= nil then self.settings[key] = copy(value) end
    end
end
-- Lightroom first repeats what was sent. A moment later it gives IDs and leaves out sliders
-- at rest. It drops a mask it dislikes.
local unsettled = {}
local function settleMasks(rendered)
    -- Out of sight, a photo is only rendered when a preview is asked for.
    if world.outOfSight and not rendered then return end
    for _, group in ipairs(unsettled) do
        world.ids = (world.ids or 0) + 1
        group.CorrectionID = group.CorrectionID or ("C" .. world.ids)
        if group.LocalColorGradeBlending == 50 then group.LocalColorGradeBlending = nil end
        if group.LocalCurveRefineSaturation == 100 then group.LocalCurveRefineSaturation = nil end
        for _, part in ipairs(group.CorrectionMasks) do
            world.ids = world.ids + 1
            part.MaskID = part.MaskID or ("P" .. world.ids)
        end
    end
    unsettled = {}
end
function world.storeMasks(groups)
    local kept = {}
    for _, group in ipairs(copy(groups)) do
        assert(#(group.CorrectionMasks or {}) > 0, "Lightroom crashes on a mask without parts")
        if not world.maskRefused then
            table.insert(kept, group)
            table.insert(unsettled, group)
        end
    end
    return kept
end
function Photo:addKeyword(k) self:requireGate(); table.insert(self.raw.keywords, k) end
function Photo:removeKeyword(k)
    self:requireGate()
    for i, v in ipairs(self.raw.keywords) do
        if v == k then table.remove(self.raw.keywords, i) return end
    end
end
function Photo:rotateLeft() self:requireGate(); self.rotation = (self.rotation or 0) - 90 end
function Photo:rotateRight() self:requireGate(); self.rotation = (self.rotation or 0) + 90 end
function Photo:getDevelopSnapshots() return copy(self.snapshots) end
function Photo:createDevelopSnapshot(name)
    self:requireGate()
    local id = "S" .. (#self.snapshots + 1)
    table.insert(self.snapshots, { snapshotID = id, name = name, settings = self:getDevelopSettings() })
    return true
end
-- Outside Develop, Lightroom ignores both of these without an error.
function Photo:applyDevelopSnapshot(id)
    self:requireGate()
    if world.module ~= "develop" then return end
    for _, v in ipairs(self.snapshots) do if v.snapshotID == id then self.settings = copy(v.settings) end end
end
function Photo:deleteDevelopSnapshot(id)
    self:requireGate()
    if world.module ~= "develop" then return end
    for i, v in ipairs(self.snapshots) do
        if v.snapshotID == id then table.remove(self.snapshots, i) return end
    end
end
function Photo:requestJpegThumbnail(w, _, callback)
    if world.module == "develop" and world.active == self then
        callback(nil, "error loading thumb")
    elseif self.noPreview then callback(nil, "offline")
    else
        if not world.rendersNothing then settleMasks(true) end
        callback("JPEG" .. w)
    end
    return {}
end

function world.addPhoto(id, options)
    options = options or {}
    local photo = setmetatable({
        localIdentifier = id,
        raw = { path = options.path or ("/photos/" .. id .. ".dng"), uuid = "U" .. id, fileFormat = options.format or "DNG",
            keywords = {}, pickStatus = 0 },
        formatted = { fileName = id .. ".dng", dimensions = "6000 x 4000", cameraModel = options.camera },
        snapshots = {},
        settings = {
            ProcessVersion = options.process or "15.4", WhiteBalance = "As Shot", Temperature = 5200, Tint = 18,
            Exposure = 0, Exposure2012 = 0, Contrast = 25, Contrast2012 = 0, Highlights2012 = 0,
            Shadows = 5, Shadows2012 = 0, Whites2012 = 0, Blacks2012 = 0, Vibrance = 0, Saturation = 0,
            LensProfileEnable = 0, AutoLateralCA = 0,
            CropLeft = 0, CropTop = 0, CropRight = 1, CropBottom = 1, CropAngle = 0, orientation = "AB",
            PerspectiveUpright = 0, CropConstrainToWarp = 0, PointColors = {}, MaskGroupBasedCorrections = {}, Glow = 0, ReshapeAmount = 0,
            ToneCurvePV2012 = { 0, 0, 255, 255 }, SplitToningShadowHue = 0,
        },
    }, Photo)
    if photo.raw.fileFormat == "JPG" then
        -- Not a raw file: a relative balance, and no profile.
        photo.settings.Temperature, photo.settings.Tint = nil, nil
        photo.settings.IncrementalTemperature, photo.settings.IncrementalTint = 0, 0
    else
        photo.settings.Look = { Name = "Adobe Color", UUID = "C", Parameters = { ConvertToGrayscale = false } }
    end
    photo.settings.ConvertToGrayscale = false
    table.insert(world.photos, photo)
    return photo
end

function world.select(...)
    world.selection = {}
    for i = 1, select("#", ...) do table.insert(world.selection, (select(i, ...))) end
    world.active = world.selection[1]
end

-- Keywords
local Keyword = {}
Keyword.__index = Keyword
function Keyword:getName() return self.name end
function Keyword:getParent() return self.parent end
function Keyword:getChildren() return self.children end
function Keyword:getSynonyms() return self.synonyms or {} end
function Keyword:getPhotos() return {} end
function Keyword:getAttributes() return { keywordName = self.name, includeOnExport = self.includeOnExport ~= false } end
function Keyword:setAttributes(values)
    assert(world.gate, "write access required")
    -- Lightroom ignores a change of letter case alone.
    if values.keywordName and values.keywordName:lower() ~= self.name:lower() then self.name = values.keywordName end
    if values.synonyms then self.synonyms = values.synonyms end
    if values.includeOnExport ~= nil then self.includeOnExport = values.includeOnExport end
    return true
end
world.keywords = {}

-- Collections
local Collection = {}
Collection.__index = Collection
function Collection:getName() return self.name end
function Collection:type() return self.isSet and "LrCollectionSet" or "LrCollection" end
function Collection:isSmartCollection() return self.smart == true end
function Collection:getPhotos() return self.photos end
function Collection:getChildCollections() return {} end
function Collection:getChildCollectionSets() return {} end
function Collection:addPhotos(photos) for _, p in ipairs(photos) do table.insert(self.photos, p) end end
function Collection:removePhotos(photos)
    for _, p in ipairs(photos) do
        for i, v in ipairs(self.photos) do if v == p then table.remove(self.photos, i) break end end
    end
end
function Collection:delete() self.deleted = true end
function Collection:getParent() return self.parent end
function Collection:setName(name) assert(world.gate, "write access required"); self.name = name end
function Collection:setParent(parent) assert(world.gate, "write access required"); self.parent = parent end
function Collection:setSearchDescription(query) assert(world.gate, "write access required"); self.query = query end
function Collection:removeAllPhotos() assert(world.gate, "write access required"); self.photos = {} end
function Collection:getPublishedPhotos() return self.publishedPhotos or {} end
function Collection:publishNow(done) world.published = self.name; done() end
world.collections = {}
function world.addCollection(id, name, options)
    local c = setmetatable({ localIdentifier = id, name = name, photos = {} }, Collection)
    for k, v in pairs(options or {}) do c[k] = v end
    world.collections[id] = c
    return c
end

local catalog = { kAllPhotos = "ALL", kPreviousImport = "PREVIOUS", kTargetCollection = "TARGET",
    kQuickCollectionIdentifier = "QUICK", path = "/catalogs/2026.lrcat", sources = { "folder" } }
world.catalog = catalog
function catalog:getPath() return self.path end
function catalog:getTargetPhoto() return world.active end
function catalog:getTargetPhotos()
    -- The trap: with no selection Lightroom returns the whole filmstrip.
    return copy(nil) or (#world.selection > 0 and { unpack(world.selection) } or { unpack(world.photos) })
end
function catalog:getAllPhotos() return { unpack(world.photos) } end
function catalog:getPhotoByLocalId(id)
    for _, p in ipairs(world.photos) do if p.localIdentifier == id then return p end end
    -- The other trap: an object for an ID that does not exist.
    return setmetatable({ localIdentifier = id, raw = {}, formatted = {} }, Photo)
end
function catalog:batchGetRawMetadata(photos, keys)
    local out = {}
    for _, p in ipairs(photos) do out[p] = {}; for _, k in ipairs(keys) do out[p][k] = p.raw[k] end end
    return out
end
function catalog:batchGetFormattedMetadata(photos, keys)
    local out = {}
    for _, p in ipairs(photos) do out[p] = {}; for _, k in ipairs(keys) do out[p][k] = p.formatted[k] end end
    return out
end
function catalog:withWriteAccessDo(name, fn)
    if world.busy then return "aborted" end
    assert(not world.gate, "nested write gate")
    world.gate = name
    table.insert(world.log, name)
    local ok, err = pcall(fn)
    world.gate = nil
    if not ok then error(err, 0) end
    return "executed"
end
function catalog:setSelectedPhotos(active, photos) world.active = active; world.selection = { unpack(photos) } end
function catalog:getActiveSources() return self.sources end
function catalog:setActiveSources(s) self.sources = s end
function catalog:getFolderByPath(path)
    local inside = {}
    for _, p in ipairs(world.photos) do
        if p.raw.path:match("^(.*)/[^/]+$") == path then table.insert(inside, p) end
    end
    return #inside > 0 and { getPhotos = function() return inside end } or nil
end
function catalog:createVirtualCopies(name)
    local made = {}
    for _, source in ipairs(self:getTargetPhotos()) do
        local copyPhoto = world.addPhoto(1000 + #world.photos, { path = source.raw.path })
        copyPhoto.raw.isVirtualCopy = true
        copyPhoto.copyName = name
        table.insert(made, copyPhoto)
    end
    world.select(unpack(made))
    return made
end
function catalog:createKeyword(name, _, _, parent, returnExisting)
    assert(world.gate, "write access required")
    local siblings = parent and parent.children or world.keywords
    for _, k in ipairs(siblings) do if k.name == name then return returnExisting and k or false end end
    world.ids = (world.ids or 0) + 1
    local k = setmetatable({ localIdentifier = world.ids, name = name, parent = parent, children = {} }, Keyword)
    table.insert(siblings, k)
    return k
end
function catalog:getFolders()
    local leaf = { getName = function() return "2026" end, getPath = function() return "/photos/2026" end,
        getChildren = function() return {} end, getPhotos = function() return world.photos end }
    return { { getName = function() return "photos" end, getPath = function() return "/photos" end,
        getChildren = function() return { leaf } end, getPhotos = function() return {} end } }
end
function catalog:getChildCollections()
    local out = {}
    for _, c in pairs(world.collections) do if not c.isSet then table.insert(out, c) end end
    return out
end
function catalog:getChildCollectionSets() return {} end
function catalog:setViewFilter(query) world.filter = query end
function catalog:deleteAllEmptyMasks(photos)
    assert(world.gate, "write access required")
    for _, photo in ipairs(photos) do
        local left = {}
        for _, group in ipairs(photo.settings.MaskGroupBasedCorrections) do
            if not group.empty then table.insert(left, group) end
        end
        photo.settings.MaskGroupBasedCorrections = left
    end
end
function catalog:buildSmartPreviews(photos) return { created = photos, existed = {}, failed = {} } end
function catalog:triggerImportFromPathWithPreviousSettings(path) world.imported = path end
function catalog:getPublishServices() return { world.service } end
function catalog:getPublishedCollectionByLocalIdentifier(id)
    for _, c in ipairs(world.service and world.service.children or {}) do if c.localIdentifier == id then return c end end
end
world.service = { localIdentifier = 60, children = {}, getName = function() return "Flickr" end,
    getPluginId = function() return "com.flickr" end, getChildCollectionSets = function() return {} end }
function world.service:getChildCollections() return self.children end
function world.service:createPublishedCollection(name)
    local c = world.addCollection(61 + #self.children, name)
    world.collections[c.localIdentifier] = nil
    table.insert(self.children, c)
    return c
end
function catalog:createCollection(name) return world.addCollection(700, name) end
function catalog:createCollectionSet(name) return world.addCollection(800, name, { isSet = true }) end
function catalog:getKeywords() return world.keywords end
function catalog:getCollectionByLocalIdentifier(id) return world.collections[id] end
function catalog:createSmartCollection(name, query) world.lastQuery = query; return world.addCollection(900, name, { smart = true }) end
function catalog:findPhotos(args) world.lastQuery = args.searchDesc; return world.photos end
function catalog:findPhotoByPath(path)
    for _, p in ipairs(world.photos) do if p.raw.path == path then return p end end
end
function catalog:addPhoto(path, stackWith, position, metadata, develop)
    world.importedWith = { stack = stackWith and stackWith.localIdentifier, position = position, metadata = metadata, develop = develop }
    return world.addPhoto(500 + #world.photos, { path = path })
end

-- Develop controller: acts on the active photo only.
local controller = {}
world.controller = controller
world.masks, world.selectedMask, world.values = {}, nil, {}
world.ownPresets = {}
local function inDevelop() assert(world.module == "develop", "not in Develop") end
function controller.getRange(name) if name == "Exposure" then return -5, 5 end return nil end
function controller.setAutoTone() inDevelop(); world.active.settings.Exposure2012 = 0.7 end
function controller.setAutoWhiteBalance() inDevelop(); world.active.settings.WhiteBalance = "Auto" end
function controller.resetAllDevelopAdjustments() 
    inDevelop()
    -- Lightroom drops a reset sent while the photo is still opening.
    world.resets = (world.resets or 0) + 1
    if world.resets == 1 then return end
    world.active.wasReset = true
    world.active.settings.Exposure2012 = 0
end
function controller.stopTracking() end
function controller.selectTool(name)
    world.tool = name
    if name == "masking" then world.masksHidden = nil end
end
function controller.goToRemove(_, feature) world.tool, world.feature = "dust", feature end
function controller.getAllMasks() inDevelop(); if world.masksHidden then return {} end return copy(world.masks) end
function controller.getSelectedMask() return world.selectedMask end
function controller.selectMask(id) assert(type(id) == "string", "mask id must be a string"); if world.tool == "masking" then world.selectedMask = id end end
function controller.createNewMask(kind, subtype)
    inDevelop()
    if kind == "rangeMask" or world.nothingFound then return end
    local id = "M" .. (#world.masks + 1)
    table.insert(world.masks, { ID = id, Name = "Mask", Tools = { { ID = "T1", Type = kind, Subtype = subtype, Inverted = false } } })
    world.selectedMask = id
    -- Sliders left over from the mask made before.
    world.values.local_Highlights = -63
    world.values.local_RefineSaturation = 100
end
function controller.addToCurrentMask(kind, subtype)
    for _, m in ipairs(world.masks) do
        if m.ID == world.selectedMask then table.insert(m.Tools, { ID = "T" .. #m.Tools + 1, Type = kind, Subtype = subtype }) end
    end
end
function controller.deleteMask(id)
    for i, m in ipairs(world.masks) do if m.ID == id then table.remove(world.masks, i) return end end
end
function controller.invertMask(id)
    for _, m in ipairs(world.masks) do
        if m.ID == id then for _, t in ipairs(m.Tools) do t.Inverted = not t.Inverted end end
    end
end
function controller.setValue(name, value)
    if name == world.stubborn then return end
    world.values[name] = value
    -- Guided Upright: Lightroom computes the correction from the guides of the active photo.
    local photo = world.active
    if name == "PerspectiveUpright" and value == 5 and photo and not world.noUprightCompute
        and (photo.settings.UprightFourSegmentsCount or 0) >= 2 then
        photo.settings.UprightTransform_5 = "matrix of " .. photo.settings.UprightFourSegments_0
        photo.settings.PerspectiveVertical = 0
    end
end
function controller.getValue(name) return world.values[name] or 0 end
function controller.detectDistractingPeople()
    assert(world.feature == "distractingPeopleRemoval", "only when Remove-tool is opened in Develop module")
    world.detected = true
end
function controller.applyRemovalOnDetectedDistractingPeople() world.peopleRemoved = true end
function controller.getEnhancePanelState() return { denoiseEnabled = true } end
function controller.setEnhance(name, value, amount)
    world.active.settings.FilterList = { Filters = { { Name = "Enhance", CompressedSettings = name .. tostring(value) .. tostring(amount) } } }
end

function controller.getReflectionRemovalPanelState()
    if world.feature ~= "reflectionRemoval" then return {} end
    return { isSupported = true, enabled = true, checkboxState = world.dereflect == true, amount = world.dereflectAmount }
end
function controller.toggleReflectionRemoval(amount) inDevelop(); world.dereflect = not world.dereflect; world.dereflectAmount = amount end
function controller.changeReflectionRemovalAmount(amount) world.dereflectAmount = amount end
function controller.changeReflectionRemovalQuality(quality) world.dereflectQuality = quality end
function controller.setLensBlurBokeh(name) world.bokeh = name end
function controller.getSelectedLensBlurBokeh() return world.bokeh or "Circle" end
function controller.toggleLensBlurDepthVisualization() world.depthView = not world.depthView end
function controller.addPointColorSwatch(swatch) world.active.settings.PointColors = { swatch } end
-- The panel of the mask being edited keeps its own colors.
local globalSwatch = controller.addPointColorSwatch
function controller.addPointColorSwatch(swatch, isLocal)
    if not isLocal then return globalSwatch(swatch) end
    for _, group in ipairs(world.active.settings.MaskGroupBasedCorrections) do
        if group.CorrectionID == world.selectedMask then
            group.LocalPointColors = group.LocalPointColors or {}
            table.insert(group.LocalPointColors, swatch)
        end
    end
end
function controller.deletePointColorSwatch() 
    for _, group in ipairs(world.active.settings.MaskGroupBasedCorrections) do
        if group.CorrectionID == world.selectedMask then group.LocalPointColors = nil end
    end
end
function controller.editInPhotoshop() inDevelop(); world.photoshop = world.active.localIdentifier end
function controller.getSelectedTool() return world.tool end
world.spots = { { SpotType = "heal", Opacity = 1 }, { SpotType = "clone", Opacity = 0.5 } }
function controller.setSelectedSpotIndex(index) assert(world.tool == "dust", "Remove is not open"); world.spot = index end
function controller.getSelectedSpotIndex() return world.spot end
function controller.getSelectedSpotParams() return copy(world.spots[world.spot]) end
function controller.setSelectedSpotParams(values) world.spots[world.spot] = copy(values) end
function controller.deleteSelectedSpot() table.remove(world.spots, world.spot) end
function controller.countAllSpots() return 2 end
function controller.getAllSpots() return copy(world.spots) end
function controller.toggleOverlay() world.overlay = not world.overlay end
function Photo:applyDevelopPreset(preset, plugin, amount, updateAI)
    self:requireGate()
    self.preset = { name = preset:getName(), plugin = plugin, amount = amount, updateAI = updateAI }
end
function Photo:updateAISettings()
    self:requireGate()
    self.aiUpdated = true
    for _, group in ipairs(self.settings.MaskGroupBasedCorrections) do
        for _, part in ipairs(group.CorrectionMasks) do
            if part.What == "Mask/Image" and not part.MaskDigest then
                if world.nothingFound then part.ErrorReason = 3 else part.MaskDigest = "D" end
            end
        end
    end
end
function Photo:setPropertyForPlugin(_, key, value) self:requireGate(); self.notes = self.notes or {}; self.notes[key] = value end
function Photo:getPropertyForPlugin(_, key) return self.notes and self.notes[key] end
function Photo:deleteSmartPreview() self:requireGate(); self.smart = false end

local function join(a, b) return a:gsub("/$", "") .. "/" .. b end
local function tick(seconds)
    world.clock = world.clock + (seconds or 0)
    settleMasks()
    if world.arriving then
        world.arriving = world.arriving - 1
        if world.arriving == 0 then
            world.arriving = nil
            world.addPhoto(#world.photos + 1)
        end
    end
    if world.lockedFor then world.lockedFor = world.lockedFor - (seconds or 0) end
end

world.sdk = {
    LrApplication = {
        activeCatalog = function() return catalog end,
        versionTable = function() return world.version or { major = 16, minor = 0, revision = 1 } end,
        metadataPresets = function() return { Studio = "META1" } end,
        developPresetByUuid = function(uuid)
            if uuid == "P1" then return { getName = function() return "Preset" end } end
        end,
        developPresetFolders = function()
            local preset = { getName = function() return "Preset" end, getUuid = function() return "P1" end }
            return { { getName = function() return "Folder" end, getDevelopPresets = function() return { preset } end } }
        end,
        getDevelopPresetsForPlugin = function() return world.ownPresets end,
        addDevelopPresetForPlugin = function(_, name, settings)
            local uuid = "OWN" .. (#world.ownPresets + 1)
            local preset = { getName = function() return name end, getUuid = function() return uuid end,
                getFile = function() return "/presets/" .. uuid .. ".lrtemplate" end,
                getSetting = function() return copy(settings) end }
            table.insert(world.ownPresets, preset)
            return preset
        end,
    },
    LrTasks = { pcall = pcall, sleep = tick, yield = function() end, startAsyncTask = function(fn) fn() end },
    LrDate = { currentTime = function() return world.clock end },
    LrStringUtils = { encodeBase64 = function(text) return "b64:" .. text end },
    LrDevelopController = controller,
    LrApplicationView = {
        getCurrentModuleName = function() return world.module end,
        switchToModule = function(name) world.module = name end,
        gridView = function() end,
    },
    LrShell = { openFilesInApp = function(paths, app) world.opened = { paths = paths, app = app } end },
    LrSlideshow = {
        startSlideshow = function() world.playing = true end,
        stopSlideshow = function() world.playing = false end,
    },
    LrTether = {
        isTetherActive = function() return world.tethered == true end,
        startTether = function() world.tethered = true end,
        stopTether = function() world.tethered = false end,
        triggerCapture = function() world.arriving = 3 end,
    },
    LrSelection = { removeFromCatalog = function()
        for _, gone in ipairs(world.selection) do
            for i, p in ipairs(world.photos) do if p == gone then table.remove(world.photos, i) break end end
            gone.raw = {}
        end
        world.selection, world.active = {}, nil
    end, selectNone = function() world.selection = {}; world.active = nil end },
    LrPathUtils = {
        child = join,
        parent = function(path) return path:match("^(.*)/[^/]+$") end,
        leafName = function(path) return path:match("[^/]+$") end,
        isRelative = function(path) return path:sub(1, 1) ~= "/" end,
        standardizePath = function(path) return path end,
        getStandardFilePath = function(name) return (world.home or "/nowhere") .. (name == "home" and "" or "/" .. name) end,
    },
    LrFileUtils = {
        exists = function(path)
            if path:sub(1, 5) == "/out/" then return "file" end
            return world.files and world.files[path] or false
        end,
        createAllDirectories = function(path) world.createdFolder = path end,
        delete = function() end,
    },
    LrLogger = function() return { enable = function() end, trace = function() end } end,
    LrUndo = { undo = function() end, redo = function() end, canUndo = function() return true end, canRedo = function() return false end },
    LrExportSession = function(args)
        world.export = args
        return { renditions = function()
            local i = 0
            return function()
                i = i + 1
                local photo = args.photosToExport[i]
                if photo then
                    return i, { photo = photo, waitForRender = function() return true, "/out/" .. photo.localIdentifier .. ".jpg" end }
                end
            end
        end }
    end,
    LrUUID = { generateUUID = function() return "TOKEN" end },
    LrSocket = {}, LrFunctionContext = {}, LrDialogs = {},
}

return world
