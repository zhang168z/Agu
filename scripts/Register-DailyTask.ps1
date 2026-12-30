param(
    [string]$TaskName = "AguDailyOps",
    [string]$StartTime = "15:45",
    [switch]$SyncFqgate,
    [switch]$SyncReview,
    [switch]$Backup,
    [switch]$Apply
)

$ErrorActionPreference = "Stop"
$RunScript = Join-Path $PSScriptRoot "Run-DailyOps.ps1"
$ActionArgs = "-NoProfile -ExecutionPolicy Bypass -File `"$RunScript`""
if ($SyncFqgate) {
    $ActionArgs = "$ActionArgs -SyncFqgate"
}
if ($SyncReview) {
    $ActionArgs = "$ActionArgs -SyncReview"
}
if ($Backup) {
    $ActionArgs = "$ActionArgs -Backup"
}
$TaskCommand = "powershell.exe $ActionArgs"

$SchtasksArgs = @(
    "/Create",
    "/TN", $TaskName,
    "/SC", "WEEKLY",
    "/D", "MON,TUE,WED,THU,FRI",
    "/ST", $StartTime,
    "/TR", $TaskCommand,
    "/F"
)

if (-not $Apply) {
    Write-Output "[DryRun] Scheduled task NOT created. Pass -Apply to register."
    Write-Output ("schtasks " + ($SchtasksArgs -join " "))
    return
}

Write-Output "Registering Windows Scheduled Task '$TaskName' at $StartTime (Mon-Fri)..."
& schtasks @SchtasksArgs
