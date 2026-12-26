param(
    [string]$BackupDirectory
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "Local-Config.ps1")
$Config = Get-AguLocalConfig -RepoRoot $RepoRoot

if (-not (Test-Path $Config.DatabasePath)) {
    throw "Database not found: $($Config.DatabasePath)"
}
$Listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($Listener) {
    throw "A process is listening on port 8000. Stop Agu first so DuckDB can checkpoint safely."
}
if (-not (Test-Path $Config.PythonPath)) {
    throw "Project virtual environment is missing. Run scripts/Install-Local.ps1."
}

if (-not $BackupDirectory) {
    $BackupDirectory = Join-Path $Config.DataDirectory "backups"
}
elseif (-not [IO.Path]::IsPathRooted($BackupDirectory)) {
    $BackupDirectory = Join-Path $RepoRoot $BackupDirectory
}
$BackupDirectory = [IO.Path]::GetFullPath($BackupDirectory)
$BackupDriveName = [IO.Path]::GetPathRoot($BackupDirectory).Substring(0, 1)
$BackupDrive = Get-PSDrive -Name $BackupDriveName -ErrorAction Stop
$DatabaseSize = (Get-Item $Config.DatabasePath).Length
$RequiredBytes = $DatabaseSize + 1GB
if ($BackupDrive.Free -lt $RequiredBytes) {
    throw "Backup destination needs the database size plus a 1 GB free-space reserve."
}

& $Config.PythonPath -c "import duckdb, sys; db = duckdb.connect(sys.argv[1]); db.execute('CHECKPOINT'); db.close()" $Config.DatabasePath
if ($LASTEXITCODE -ne 0) {
    throw "DuckDB checkpoint failed. No backup was copied."
}

New-Item -ItemType Directory -Force -Path $BackupDirectory | Out-Null
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$BackupPath = Join-Path $BackupDirectory "agu_$Stamp.duckdb"
Copy-Item -LiteralPath $Config.DatabasePath -Destination $BackupPath
$Hash = (Get-FileHash -LiteralPath $BackupPath -Algorithm SHA256).Hash
Set-Content -Path "$BackupPath.sha256" -Value "$Hash  $(Split-Path -Leaf $BackupPath)" -Encoding ASCII

Write-Host "Backup completed: $BackupPath"
Write-Host "SHA-256: $Hash"
