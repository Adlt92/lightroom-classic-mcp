-- Turns the names people use for develop sliders into the keys Lightroom stores.
--
-- Process Version 3 (2012) replaced Exposure with Exposure2012, and so on.
-- Recent photos still carry the old keys, so writing to them succeeds and
-- changes nothing.
local DevelopKeys = {}

local PV2012_KEYS = {
    Exposure = "Exposure2012",
    Contrast = "Contrast2012",
    Highlights = "Highlights2012",
    Shadows = "Shadows2012",
    Whites = "Whites2012",
    Blacks = "Blacks2012",
    Clarity = "Clarity2012",
    ToneCurveName = "ToneCurveName2012",
    ToneCurvePV = "ToneCurvePV2012",
    ToneCurvePVRed = "ToneCurvePV2012Red",
    ToneCurvePVGreen = "ToneCurvePV2012Green",
    ToneCurvePVBlue = "ToneCurvePV2012Blue",
}

-- Names that are wrong in every process version.
local ALIASES = {
    EnableProfileCorrections = "LensProfileEnable",
    RemoveChromaticAberration = "AutoLateralCA",
    Projection = "ReshapeAmount",
    -- Color Grading kept the Split Toning keys for these two ranges.
    ColorGradeShadowHue = "SplitToningShadowHue",
    ColorGradeShadowSat = "SplitToningShadowSaturation",
    ColorGradeHighlightHue = "SplitToningHighlightHue",
    ColorGradeHighlightSat = "SplitToningHighlightSaturation",
}

-- Stored as 0 or 1, not as true or false.
local NUMERIC_FLAGS = { LensProfileEnable = true, AutoLateralCA = true, HDREditMode = true }

-- Sliders with steps finer than one unit.
local FINE = {
    Exposure = true, Exposure2012 = true, SharpenRadius = true, HDRMaxValue = true,
    PerspectiveRotate = true, PerspectiveX = true, PerspectiveY = true, CropAngle = true,
}
local RATIO = { CropTop = true, CropLeft = true, CropBottom = true, CropRight = true }

-- Adobe's own profiles for raw files. A raw photo keeps its color profile when
-- ConvertToGrayscale is set alone, and then stays in color.
local MONOCHROME_LOOK = {
    Name = "Adobe Monochrome",
    UUID = "0CFE8F8AB5F63B2A73CE0B0077D20817",
    Amount = 1,
    SupportsAmount = false,
    Parameters = {
        ConvertToGrayscale = true,
        CameraProfile = "Adobe Standard",
        LookTable = "73ED6C18DDE909DD7EA2D771F5AC282D",
        Clarity2012 = 8,
        ToneCurvePV2012 = { 0, 0, 64, 56, 128, 128, 192, 197, 255, 255 },
    },
}
local COLOR_LOOK = {
    Name = "Adobe Color",
    UUID = "B952C231111CD8E0ECCF14B86BAA7077",
    Amount = 1,
    SupportsAmount = false,
    Parameters = {
        ConvertToGrayscale = false,
        CameraProfile = "Adobe Standard",
        LookTable = "E1095149FDB39D7A057BAB208837E2E1",
        ToneCurvePV2012 = { 0, 0, 22, 16, 40, 35, 127, 127, 224, 230, 240, 246, 255, 255 },
    },
}

-- The profile to write along with ConvertToGrayscale, or nil to leave it.
local function lookFor(grayscale, current)
    local look = current and current.Look
    if type(look) ~= "table" or not look.Name or look.Name == "" then
        return nil
    end
    local isMonochrome = type(look.Parameters) == "table" and look.Parameters.ConvertToGrayscale == true
    if grayscale == isMonochrome then
        return nil
    end
    return grayscale and MONOCHROME_LOOK or COLOR_LOOK
end

-- JPEG, TIFF and PNG have a relative balance, under its own keys. Writing the
-- kelvin key to them turns the photo blue.
local RELATIVE_KEYS = { Temperature = "IncrementalTemperature", Tint = "IncrementalTint" }

function DevelopKeys.hasRelativeBalance(current)
    return current ~= nil and current.IncrementalTemperature ~= nil
end

local function processNumber(current)
    return tonumber(current and current.ProcessVersion)
end

-- requested: name -> value as asked. current: the photo's develop settings.
-- Returns stored key -> value, and stored key -> the name that was asked for.
function DevelopKeys.translate(requested, current)
    local version = processNumber(current)
    local modern = version == nil or version >= 6
    local relative = DevelopKeys.hasRelativeBalance(current)
    local settings, askedAs = {}, {}

    for name, value in pairs(requested) do
        local key = ALIASES[name] or name
        if modern then
            key = PV2012_KEYS[key] or key
        end
        if relative and RELATIVE_KEYS[key] then
            key = RELATIVE_KEYS[key]
            if type(value) == "number" and math.abs(value) > 150 then
                error(name .. " goes from -100 to 100 on this photo, which is not a raw file.", 0)
            end
        end
        if NUMERIC_FLAGS[key] and type(value) == "boolean" then
            value = value and 1 or 0
        end
        -- An exact key wins over another name for the same slider.
        if settings[key] == nil or name == key then
            settings[key] = value
            askedAs[key] = name
        end
    end

    if type(settings.ConvertToGrayscale) == "boolean" and settings.Look == nil then
        settings.Look = lookFor(settings.ConvertToGrayscale, current)
    end

    -- Lightroom ignores Temperature and Tint unless the balance is Custom, and
    -- then needs both.
    local balance = settings.WhiteBalance
    if (settings.IncrementalTemperature ~= nil or settings.IncrementalTint ~= nil) and balance == nil then
        settings.WhiteBalance = "Custom"
    end
    if (settings.Temperature ~= nil or settings.Tint ~= nil) and (balance == nil or balance == "Custom") then
        settings.WhiteBalance = "Custom"
        if settings.Temperature == nil then
            settings.Temperature = current and current.Temperature
        end
        if settings.Tint == nil then
            settings.Tint = current and current.Tint
        end
    end

    return settings, askedAs
end

local function tolerance(key)
    if RATIO[key] then
        return 0.001
    end
    return FINE[key] and 0.011 or 0.51
end

function DevelopKeys.same(key, wanted, actual)
    -- Lightroom removes a setting that was emptied, such as the profile of a JPEG.
    if type(wanted) == "table" and next(wanted) == nil then
        return actual == nil or (type(actual) == "table" and next(actual) == nil)
    end
    if type(wanted) == "table" and type(actual) == "table" then
        for name, value in pairs(wanted) do
            if not DevelopKeys.same(name, value, actual[name]) then
                return false
            end
        end
        return #wanted == #actual
    end
    if type(wanted) == "boolean" and type(actual) == "number" then
        wanted = wanted and 1 or 0
    end
    if type(wanted) == "number" and type(actual) == "number" then
        return math.abs(wanted - actual) <= tolerance(key)
    end
    return wanted == actual
end

-- Compares what the photo holds with what was written. Keys are reported under
-- the name the caller used.
function DevelopKeys.compare(settings, askedAs, actual)
    local notApplied, matched = {}, 0
    for key, wanted in pairs(settings) do
        local name = askedAs[key]
        if name then
            if DevelopKeys.same(key, wanted, actual[key]) then
                matched = matched + 1
            else
                notApplied[#notApplied + 1] = {
                    parameter = name,
                    key = key,
                    wanted = wanted,
                    actual = actual[key],
                }
            end
        end
    end
    table.sort(notApplied, function(a, b) return a.parameter < b.parameter end)
    return notApplied, matched
end

return DevelopKeys
