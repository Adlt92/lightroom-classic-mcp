# Install the plugin and the server on Windows, and register the server with Claude Code
# and Codex when they are there.
#
#   powershell -ExecutionPolicy Bypass -File scripts\install_windows.ps1
#
# Claude Desktop needs none of this: open the .mcpb file of the release instead.
param(
    [ValidateSet("both", "claude", "codex", "none")]
    [string]$Client = "both"
)
$ErrorActionPreference = "Stop"

$Project = Split-Path -Parent $PSScriptRoot
$Venv = if ($env:LIGHTROOM_VENV_DIR) { $env:LIGHTROOM_VENV_DIR } else { Join-Path $Project ".venv" }
$Python = Join-Path $Venv "Scripts\python.exe"

# Windows PowerShell does not stop by itself when a program fails.
function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed with code $LASTEXITCODE" }
}

if (-not (Test-Path $Python)) {
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        Invoke-Checked "uv" @("venv", "--quiet", "--seed", "--python", "3.12", $Venv)
    } elseif (Get-Command py -ErrorAction SilentlyContinue) {
        Invoke-Checked "py" @("-3", "-m", "venv", $Venv)
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        Invoke-Checked "python" @("-m", "venv", $Venv)
    } else {
        throw "Python 3.10 or later is needed. Install it with: winget install Python.Python.3.12"
    }
}
Invoke-Checked $Python @("-c", "import sys; sys.exit(sys.version_info < (3, 10))")
Invoke-Checked $Python @("-m", "pip", "install", "--quiet", "-e", $Project)
# It writes to stderr, which must not look like a failure.
$ErrorActionPreference = "Continue"
& $Python -m lightroom_mcp_custom.installer
if ($LASTEXITCODE -ne 0) { throw "The plugin was not installed." }
$ErrorActionPreference = "Stop"

foreach ($Name in @("claude", "codex")) {
    if ($Client -notin @("both", $Name)) { continue }
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        Write-Host "Skipped ${Name}: the command was not found."
        continue
    }
    Invoke-Checked $Name @("mcp", "add", "lightroom-classic", "--", $Python, "-m", "lightroom_mcp_custom.server")
}

$Config = @{ mcpServers = @{ "lightroom-classic" = @{ command = $Python; args = @("-m", "lightroom_mcp_custom.server") } } }
Write-Host "For any other client:"
Write-Host ($Config | ConvertTo-Json -Depth 5)
