param(
    [switch]$CheckHealth,
    [string]$BaseUrl,
    [string]$Quote,
    [string]$Search,
    [switch]$SyncInstruments,
    [string]$Catalogs,
    [switch]$SyncCalendar,
    [string]$Exchanges,
    [string]$Instruments,
    [string]$InstrumentsFile,
    [switch]$FromMaster,
    [ValidateRange(1, 1000)]
    [int]$MaxInstruments = 200,
    [string]$Indices,
    [string]$StartDate,
    [string]$EndDate,
    [switch]$RepairGaps,
    [switch]$CoverageReport,
    [switch]$RecheckCheckpointDate,
    [switch]$EnableFqgate,
    [string]$BatchIdPrefix
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PythonPath = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonPath)) {
    throw "Project virtual environment is missing. Run scripts/Install-Local.ps1."
}

$NeedsWrite = [bool](
    $SyncInstruments -or $SyncCalendar -or $Instruments -or $InstrumentsFile -or $FromMaster -or $Indices
)
$NeedsDatabase = [bool]($NeedsWrite -or $CoverageReport)

if ($NeedsDatabase) {
    . (Join-Path $PSScriptRoot "Local-Config.ps1")
    $Config = Get-AguLocalConfig -RepoRoot $RepoRoot
    if (-not (Test-Path $Config.DatabasePath)) {
        throw "Database not found: $($Config.DatabasePath). Initialize storage before syncing."
    }
    if ($NeedsWrite) {
        $Listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
        if ($Listener) {
            throw "Port 8000 is in use. Stop Agu before syncing to avoid DuckDB file-lock conflicts."
        }
    }
}

$ArgsList = @((Join-Path $PSScriptRoot "sync_fqgate.py"))
if ($CheckHealth) { $ArgsList += "--check-health" }
if ($BaseUrl) { $ArgsList += @("--base-url", $BaseUrl) }
if ($Quote) { $ArgsList += @("--quote", $Quote) }
if ($Search) { $ArgsList += @("--search", $Search) }
if ($SyncInstruments) { $ArgsList += "--sync-instruments" }
if ($Catalogs) { $ArgsList += @("--catalogs", $Catalogs) }
if ($SyncCalendar) { $ArgsList += "--sync-calendar" }
if ($Exchanges) { $ArgsList += @("--exchanges", $Exchanges) }
if ($Instruments) { $ArgsList += @("--instruments", $Instruments) }
if ($InstrumentsFile) { $ArgsList += @("--instruments-file", $InstrumentsFile) }
if ($FromMaster) { $ArgsList += "--from-master" }
if ($MaxInstruments) { $ArgsList += @("--max-instruments", [string]$MaxInstruments) }
if ($Indices) { $ArgsList += @("--indices", $Indices) }
if ($StartDate) { $ArgsList += @("--start-date", $StartDate) }
if ($EndDate) { $ArgsList += @("--end-date", $EndDate) }
if ($RepairGaps) { $ArgsList += "--repair-gaps" }
if ($CoverageReport) { $ArgsList += "--coverage-report" }
if ($RecheckCheckpointDate) { $ArgsList += "--recheck-checkpoint-date" }
if ($EnableFqgate) { $ArgsList += "--enable-fqgate" }
if ($BatchIdPrefix) { $ArgsList += @("--batch-id-prefix", $BatchIdPrefix) }

Push-Location $RepoRoot
try {
    & $PythonPath @ArgsList
    if ($LASTEXITCODE -ne 0) {
        throw "FQGate sync command failed. Check the reported error above."
    }
}
finally {
    Pop-Location
}
