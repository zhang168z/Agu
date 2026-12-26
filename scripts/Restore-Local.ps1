param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$BackupPath
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "Local-Config.ps1")
$Config = Get-AguLocalConfig -RepoRoot $RepoRoot

if (-not [IO.Path]::IsPathRooted($BackupPath)) {
    $BackupPath = Join-Path $RepoRoot $BackupPath
}
$BackupPath = [IO.Path]::GetFullPath($BackupPath)
if (-not (Test-Path -LiteralPath $BackupPath -PathType Leaf)) {
    throw "Backup file not found: $BackupPath"
}
if ($BackupPath -eq [IO.Path]::GetFullPath($Config.DatabasePath)) {
    throw "BackupPath cannot be the active database file."
}
$Listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($Listener) {
    throw "A process is listening on port 8000. Stop Agu before restoring DuckDB."
}

$BackupHash = (Get-FileHash -LiteralPath $BackupPath -Algorithm SHA256).Hash
$HashFile = "$BackupPath.sha256"
if (Test-Path $HashFile) {
    $ExpectedHash = ((Get-Content $HashFile -TotalCount 1).Trim() -split "\s+")[0]
    if ($ExpectedHash -ne $BackupHash) {
        throw "Backup SHA-256 verification failed. Restore was not started."
    }
}
else {
    Write-Warning "No SHA-256 sidecar found; proceeding with a file-integrity hash calculated now."
}

$BackupSize = (Get-Item -LiteralPath $BackupPath).Length
$DataDriveName = [IO.Path]::GetPathRoot($Config.DataDirectory).Substring(0, 1)
$DataDrive = Get-PSDrive -Name $DataDriveName -ErrorAction Stop
if ($DataDrive.Free -lt ($BackupSize + 1GB)) {
    throw "Restore destination needs the backup size plus a 1 GB free-space reserve."
}

New-Item -ItemType Directory -Force -Path $Config.DataDirectory | Out-Null
$RestoreTemp = Join-Path $Config.DataDirectory "agu.restore.tmp"
if (Test-Path $RestoreTemp) {
    throw "Temporary restore file already exists: $RestoreTemp. Inspect it before retrying."
}
Copy-Item -LiteralPath $BackupPath -Destination $RestoreTemp
$RestoreHash = (Get-FileHash -LiteralPath $RestoreTemp -Algorithm SHA256).Hash
if ($RestoreHash -ne $BackupHash) {
    Remove-Item -LiteralPath $RestoreTemp -Force
    throw "Copied restore file failed SHA-256 verification."
}

$SafetyBackup = $null
if (Test-Path $Config.DatabasePath) {
    $BackupDirectory = Join-Path $Config.DataDirectory "backups"
    New-Item -ItemType Directory -Force -Path $BackupDirectory | Out-Null
    $Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
    $SafetyBackup = Join-Path $BackupDirectory "agu_pre_restore_$Stamp.duckdb"
    Move-Item -LiteralPath $Config.DatabasePath -Destination $SafetyBackup
}
try {
    Move-Item -LiteralPath $RestoreTemp -Destination $Config.DatabasePath
}
catch {
    if ($SafetyBackup -and (Test-Path $SafetyBackup) -and
        -not (Test-Path $Config.DatabasePath)) {
        Move-Item -LiteralPath $SafetyBackup -Destination $Config.DatabasePath
    }
    throw
}

Write-Host "Restore completed: $($Config.DatabasePath)"
Write-Host "Restored SHA-256: $RestoreHash"
if ($SafetyBackup) {
    Write-Host "Pre-restore database preserved at: $SafetyBackup"
}
Write-Host "Start Agu and run scripts/Check-Local.ps1 to verify the restored database."
