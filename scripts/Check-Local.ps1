$ErrorActionPreference = "Stop"
$BaseUrl = "http://127.0.0.1:8000"

$Health = Invoke-RestMethod -Uri "$BaseUrl/healthz" -Method Get
$Plan = Invoke-RestMethod -Uri "$BaseUrl/api/v1/system/storage/plan" -Method Get

Write-Host "API status: $($Health.status)"
Write-Host "Data directory: $($Health.data_dir)"
Write-Host "Data directory exists: $($Health.data_dir_exists)"
Write-Host "Free disk bytes: $($Health.free_disk_bytes)"
Write-Host "Planned database path: $($Plan.database_path)"
Write-Host "Database exists: $($Plan.database_exists)"
Write-Host "Can initialize: $($Plan.can_initialize)"

if (-not $Plan.database_exists -and -not $Plan.can_initialize) {
    throw "Storage plan reports insufficient free disk space. Do not initialize."
}
if ($Plan.database_exists) {
    Write-Host "Database is already initialized; no initialization action is needed."
}
else {
    Write-Host "Review the path and free-space reserve before calling scripts/Initialize-Storage.ps1."
}
