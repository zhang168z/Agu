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

$BusySync = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object {
        $_.CommandLine -and
        $_.CommandLine -match "(sync_fqgate|sync_free_data|sync_review_data|import_|daily_ops)\.py"
    }
if ($BusySync) {
    throw "An Agu sync/import Python process is still running. Stop it before backing up."
}

if (-not $BackupDirectory) {
    $BackupDirectory = Join-Path $Config.DataDirectory "backups"
}
elseif (-not [IO.Path]::IsPathRooted($BackupDirectory)) {
    $BackupDirectory = Join-Path $RepoRoot $BackupDirectory
}
$BackupDirectory = [IO.Path]::GetFullPath($BackupDirectory)
$Root = [IO.Path]::GetPathRoot($BackupDirectory)
$DatabaseSize = (Get-Item $Config.DatabasePath).Length
if ($Root -match "^[A-Za-z]:\\") {
    $BackupDrive = Get-PSDrive -Name $Root.Substring(0, 1) -ErrorAction Stop
    $RequiredBytes = $DatabaseSize + 1GB
    if ($BackupDrive.Free -lt $RequiredBytes) {
        throw "Backup destination needs the database size plus a 1 GB free-space reserve."
    }
}

& $Config.PythonPath -c "import duckdb, sys; db = duckdb.connect(sys.argv[1]); db.execute('CHECKPOINT'); db.close()" $Config.DatabasePath
if ($LASTEXITCODE -ne 0) {
    throw "DuckDB checkpoint failed. No backup was copied."
}

New-Item -ItemType Directory -Force -Path $BackupDirectory | Out-Null
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$SnapshotDir = Join-Path $BackupDirectory "agu_$Stamp"
New-Item -ItemType Directory -Force -Path $SnapshotDir | Out-Null

$BackupDuck = Join-Path $SnapshotDir "agu.duckdb"
Copy-Item -LiteralPath $Config.DatabasePath -Destination $BackupDuck

# Safely snapshot SQLite WAL database using sqlite3 online backup API if present.
$MetaSqlite = Join-Path $Config.DataDirectory "agu_meta.sqlite3"
if (Test-Path -LiteralPath $MetaSqlite -PathType Leaf) {
    $BackupSqlite = Join-Path $SnapshotDir "agu_meta.sqlite3"
    & $Config.PythonPath -c "import sqlite3, sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()" $MetaSqlite $BackupSqlite
    if ($LASTEXITCODE -ne 0) {
        throw "SQLite online backup failed."
    }
}

foreach ($SubDir in @("reports", "prompts", "archives")) {
    $SrcDir = Join-Path $Config.DataDirectory $SubDir
    if (Test-Path -LiteralPath $SrcDir -PathType Container) {
        Copy-Item -LiteralPath $SrcDir -Destination (Join-Path $SnapshotDir $SubDir) -Recurse
    }
}

$ManifestLines = Get-ChildItem -Path $SnapshotDir -File -Recurse | Sort-Object FullName | ForEach-Object {
    $Rel = $_.FullName.Substring($SnapshotDir.Length + 1).Replace("\", "/")
    $FileHash = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash
    "$FileHash  $Rel"
}
$ManifestPath = Join-Path $SnapshotDir "manifest.sha256"
Set-Content -Path $ManifestPath -Value $ManifestLines -Encoding ASCII

$DuckHash = (Get-FileHash -LiteralPath $BackupDuck -Algorithm SHA256).Hash
Write-Host "Backup completed: $SnapshotDir"
Write-Host "DuckDB SHA-256: $DuckHash"
