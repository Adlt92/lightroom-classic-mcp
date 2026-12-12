local LrExportSession = import "LrExportSession"
local LrFileUtils = import "LrFileUtils"
local LrPathUtils = import "LrPathUtils"

local ActionUtils = require "ActionUtils"
local Logger = require "Logger"

local ExportActions = {}

local fail = ActionUtils.fail

local FORMATS = { JPEG = true, TIFF = true, PNG = true, PSD = true, DNG = true, AVIF = true, JXL = true, ORIGINAL = true }
local COLOR_SPACES = { sRGB = true, AdobeRGB = true, ProPhotoRGB = true }
local COLLISIONS = { rename = true, skip = true, overwrite = true }

local function choice(value, default, choices, name)
    if value == nil then
        return default
    end
    if not choices[value] then
        local names = {}
        for key in pairs(choices) do names[#names + 1] = key end
        table.sort(names)
        fail(name .. " must be one of: " .. table.concat(names, ", "))
    end
    return value
end

-- Same folder, whatever the trailing slash or the letter case: macOS and
-- Windows disks ignore case by default.
local function sameFolder(a, b)
    local function normal(path)
        return LrPathUtils.standardizePath(path):gsub("[/\\]+$", ""):lower()
    end
    return normal(a) == normal(b)
end

-- An export into the folder of an original could replace it, or mix exports
-- with originals. When replacing files, no photo of the catalog may be there.
local function refuseOriginalFolders(photos, destination, overwrite)
    local catalog = ActionUtils.getCatalog()
    local folder = overwrite and LrFileUtils.exists(destination) == "directory"
        and catalog:getFolderByPath(destination)
    if folder and #(folder:getPhotos(false) or {}) > 0 then
        fail("The destination holds photos of the catalog, and on_conflict=overwrite could replace them. "
            .. "Choose another folder. Nothing was exported.")
    end
    local raw = catalog:batchGetRawMetadata(photos, { "path" }) or {}
    for _, photo in ipairs(photos) do
        local path = raw[photo] and raw[photo].path
        if path and sameFolder(LrPathUtils.parent(path), destination) then
            fail("The destination holds the original of photo " .. photo.localIdentifier
                .. ". Choose another folder. Nothing was exported.")
        end
    end
end

-- What a saved export preset may decide. Where files go, what happens to existing
-- ones and what runs afterwards stay with the caller.
local PRESET_KEYS = {
    "^LR_format$", "^LR_jpeg_", "^LR_png_", "^LR_tiff_", "^LR_DNG_", "^LR_size_", "^LR_export_colorSpace$",
    "^LR_export_bitDepth$", "^LR_outputSharpening", "^LR_embeddedMetadataOption$", "^LR_metadata_",
    "^LR_remove%a+Metadata$", "^LR_useWatermark$", "^LR_watermarking_id$", "^LR_renamingTokensOn$",
    "^LR_token", "^LR_initialSequenceNumber$", "^LR_extensionCase$",
}

local function fromPreset(settings)
    local out = {}
    for key, value in pairs(type(settings) == "table" and settings or {}) do
        for _, pattern in ipairs(PRESET_KEYS) do
            if key:find(pattern) then
                out[key] = value
                break
            end
        end
    end
    return out
end

function ExportActions.exportPhotos(params)
    local destination = ActionUtils.requireString(params, "destination")
    if LrPathUtils.isRelative(destination) then
        fail("destination must be a full path")
    end
    local preset = fromPreset(params.preset_settings)
    local format = choice(params.format or preset.LR_format, "JPEG", FORMATS, "format")
    local collision = choice(params.on_conflict, "rename", COLLISIONS, "on_conflict")
    local longEdge = tonumber(params.long_edge)
    if params.long_edge ~= nil and (not longEdge or longEdge < 16 or longEdge > 65000) then
        fail("long_edge must be between 16 and 65000 pixels")
    end

    local photos, missing = ActionUtils.resolveTargets(params)
    refuseOriginalFolders(photos, destination, collision == "overwrite")

    local colorSpace = params.color_space and choice(params.color_space, nil, COLOR_SPACES, "color_space")
    local settings = {
        LR_export_destinationType = "specificFolder",
        LR_export_destinationPathPrefix = destination,
        LR_export_useSubfolder = false,
        LR_format = format,
        LR_jpeg_quality = 0.85,
        LR_jpeg_useLimitSize = false,
        LR_size_doConstrain = false,
        LR_export_colorSpace = "sRGB",
        LR_export_bitDepth = (format == "TIFF" or format == "PSD") and 16 or 8,
        LR_tiff_compressionMethod = "compressionMethod_LZW",
        LR_collisionHandling = collision,
        LR_export_postProcessing = "doNothing",
        LR_reimportExportedPhoto = false,
        LR_renamingTokensOn = false,
        LR_metadata_keywordOptions = "lightroomHierarchical",
        LR_embeddedMetadataOption = "all",
        LR_removeFaceMetadata = true,
        LR_removeLocationMetadata = false,
        LR_outputSharpeningOn = true,
        LR_outputSharpeningMedia = "screen",
        LR_outputSharpeningLevel = 2,
        LR_includeVideoFiles = false,
    }
    for key, value in pairs(preset) do
        settings[key] = value
    end
    settings.LR_format = format
    settings.LR_export_colorSpace = colorSpace or settings.LR_export_colorSpace
    if tonumber(params.quality) then
        settings.LR_jpeg_quality = math.min(100, math.max(1, tonumber(params.quality))) / 100
    end
    if params.sharpen ~= nil then
        settings.LR_outputSharpeningOn = params.sharpen == true
    end
    if params.remove_location ~= nil then
        settings.LR_removeLocationMetadata = params.remove_location == true
    end
    if longEdge then
        settings.LR_size_doConstrain = true
        settings.LR_size_resizeType = "longEdge"
        settings.LR_size_units = "pixels"
        settings.LR_size_maxWidth = longEdge
        settings.LR_size_maxHeight = longEdge
        settings.LR_size_doNotEnlarge = true
    end

    LrFileUtils.createAllDirectories(destination)
    Logger.info("Exporting " .. #photos .. " photos")
    local session = LrExportSession({ photosToExport = photos, exportSettings = settings })

    local exported, failed, skipped, seen = {}, {}, {}, {}
    for _, rendition in session:renditions() do
        local ok, pathOrMessage = rendition:waitForRender()
        seen[rendition.photo.localIdentifier] = true
        if ok and not LrFileUtils.exists(pathOrMessage) then
            ok, pathOrMessage = false, "Lightroom wrote no file"
        end
        if ok then
            exported[#exported + 1] = { local_id = rendition.photo.localIdentifier, path = pathOrMessage }
        else
            failed[#failed + 1] = { local_id = rendition.photo.localIdentifier, error = tostring(pathOrMessage) }
        end
    end
    for _, photo in ipairs(photos) do
        if not seen[photo.localIdentifier] then
            skipped[#skipped + 1] = photo.localIdentifier
        end
    end
    if #exported == 0 and collision ~= "skip" then
        fail("Nothing was exported. " .. tostring(failed[1] and failed[1].error or "Lightroom rendered no file."))
    end

    return {
        total_requested = #photos + #missing,
        exported_count = #exported,
        failed_count = #failed,
        exported_files = exported,
        failed_files = failed,
        skipped_ids = skipped,
        missing_ids = missing,
        destination = destination,
        format = format,
        on_conflict = collision,
    }
end

return ExportActions
