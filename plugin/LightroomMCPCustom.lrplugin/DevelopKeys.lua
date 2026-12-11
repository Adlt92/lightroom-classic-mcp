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

local function processNumber(current)
    return tonumber(current and current.ProcessVersion)
end

-- requested: name -> value as asked. current: the photo's develop settings.
-- Returns stored key -> value, and stored key -> the name that was asked for.
function DevelopKeys.translate(requested, current)
    local version = processNumber(current)
    local modern = version == nil or version >= 6
    local settings, askedAs = {}, {}

    for name, value in pairs(requested) do
        local key = ALIASES[name] or name
        if modern then
            key = PV2012_KEYS[key] or key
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

    -- Lightroom ignores Temperature and Tint unless the balance is Custom, and
    -- then needs both.
    local balance = settings.WhiteBalance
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
