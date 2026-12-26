param(
    [string]$ConfirmToken
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "Local-Config.ps1")
$Config = Get-AguLocalConfig -RepoRoot $RepoRoot

$BaseUrl = "http://127.0.0.1:8000"
$Plan = Invoke-RestMethod -Uri "$BaseUrl/api/v1/system/storage/plan" -Method Get
Write-Host "Planned database: $($Plan.database_path)"
Write-Host "Data directory exists: $($Plan.data_dir_exists)"
Write-Host "Database already exists: $($Plan.database_exists)"
Write-Host "Free disk: $([math]::Round($Plan.free_disk_bytes / 1GB, 2)) GB"
Write-Host "Required reserve: $([math]::Round($Plan.required_free_disk_bytes / 1GB, 2)) GB"

if ($Plan.database_exists) {
    throw "Database already exists. Initialization is not required and will not be repeated."
}
if (-not $Plan.can_initialize) {
    throw "Storage plan does not permit initialization. Free space or configured path is insufficient."
}
if ([IO.Path]::GetFullPath($Plan.database_path) -ne [IO.Path]::GetFullPath($Config.DatabasePath)) {
    throw "The running API database path differs from the .env configuration. Stop and correct the configuration."
}

Write-Host ""
Write-Host "This creates the initial DuckDB database. It does not import market data."
if ($ConfirmToken) {
    $Confirmation = $ConfirmToken
}
else {
    $Confirmation = Read-Host "Type INITIALIZE to create the database at the path shown above"
}
if ($Confirmation -cne "INITIALIZE") {
    Write-Host "Initialization cancelled. No database was created."
    exit 0
}

$Result = Invoke-RestMethod -Uri "$BaseUrl/api/v1/system/storage/initialize" -Method Post
Write-Host "Storage status: $($Result.status)"
Write-Host "Database path: $($Result.database_path)"
Write-Host "Schema version: $($Result.schema_version)"
Write-Host "Created tables: $($Result.tables.Count)"
