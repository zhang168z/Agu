param(
    [switch]$SyncLifespans,
    [switch]$SeedRules,
    [switch]$SyncFinancials,
    [string]$Instruments,
    [string]$InstrumentsFile,
    [string]$Years = "2024,2025,2026",
    [switch]$SyncSectors,
    [int]$MaxSectors = 20,
    [string]$StartDate,
    [string]$EndDate,
    [switch]$NoSectorMembers,
    [string]$BatchIdPrefix
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PythonPath = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$EnvFile = Join-Path $RepoRoot ".env"

if (-not (Test-Path $PythonPath)) {
    throw "Project virtual environment is missing. Run scripts/Install-Local.ps1."
}

$Listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($Listener) {
    throw "Port 8000 is in use. Stop Agu before importing to avoid DuckDB file-lock conflicts."
}

if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $parts = $line.Split("=", 2)
            $key = $parts[0].Trim()
            $val = $parts[1].Trim()
            if ($key) {
                [Environment]::SetEnvironmentVariable($key, $val, "Process")
            }
        }
    }
}

$env:PYTHONPATH = Join-Path $RepoRoot "src"
# Domestic BaoStock/Eastmoney endpoints should connect directly without system proxy interference
$env:HTTP_PROXY = ""
$env:HTTPS_PROXY = ""

$ArgsList = @((Join-Path $PSScriptRoot "sync_free_data.py"))
if ($SyncLifespans) { $ArgsList += "--sync-lifespans" }
if ($SeedRules) { $ArgsList += "--seed-rules" }
if ($SyncFinancials) { $ArgsList += "--sync-financials" }
if ($Instruments) { $ArgsList += @("--instruments", $Instruments) }
if ($InstrumentsFile) { $ArgsList += @("--instruments-file", $InstrumentsFile) }
if ($Years) { $ArgsList += @("--years", $Years) }
if ($SyncSectors) { $ArgsList += "--sync-sectors" }
if ($MaxSectors) { $ArgsList += @("--max-sectors", [string]$MaxSectors) }
if ($StartDate) { $ArgsList += @("--start-date", $StartDate) }
if ($EndDate) { $ArgsList += @("--end-date", $EndDate) }
if ($NoSectorMembers) { $ArgsList += "--no-sector-members" }
if ($BatchIdPrefix) { $ArgsList += @("--batch-id-prefix", $BatchIdPrefix) }

Push-Location $RepoRoot
try {
    & $PythonPath @ArgsList
    if ($LASTEXITCODE -ne 0) {
        throw "Free data import failed. Check the reported error above."
    }
}
finally {
    Pop-Location
}
