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
$IsDirBackup = Test-Path -LiteralPath $BackupPath -PathType Container
if ($IsDirBackup) {
    $SourceDuck = Join-Path $BackupPath "agu.duckdb"
    if (-not (Test-Path -LiteralPath $SourceDuck -PathType Leaf)) {
        throw "Backup directory does not contain agu.duckdb: $BackupPath"
    }
}
elseif (Test-Path -LiteralPath $BackupPath -PathType Leaf) {
    $SourceDuck = $BackupPath
}
else {
    throw "Backup path not found: $BackupPath"
}

if ($SourceDuck -eq [IO.Path]::GetFullPath($Config.DatabasePath)) {
    throw "BackupPath cannot be the active database file."
}
$Listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($Listener) {
    throw "A process is listening on port 8000. Stop Agu before restoring DuckDB."
}
$BusySync = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object {
        $_.CommandLine -and
        $_.CommandLine -match "(sync_fqgate|sync_free_data|sync_review_data|import_|daily_ops)\.py"
    }
if ($BusySync) {
    throw "An Agu sync/import Python process is still running. Stop it before restoring."
}

$BackupHash = (Get-FileHash -LiteralPath $SourceDuck -Algorithm SHA256).Hash
if ($IsDirBackup) {
    $ManifestPath = Join-Path $BackupPath "manifest.sha256"
    if (Test-Path -LiteralPath $ManifestPath -PathType Leaf) {
        Get-Content $ManifestPath | ForEach-Object {
            $Line = $_.Trim()
            if ($Line) {
                $Parts = $Line -split "\s+", 2
                $Expected = $Parts[0]
                $RelPath = $Parts[1]
                $TargetFile = Join-Path $BackupPath ($RelPath -replace "/", "\")
                if (-not (Test-Path -LiteralPath $TargetFile -PathType Leaf)) {
                    throw "Backup manifest file missing: $RelPath"
                }
                $Actual = (Get-FileHash -LiteralPath $TargetFile -Algorithm SHA256).Hash
                if ($Actual -ne $Expected) {
                    throw "Backup SHA-256 verification failed for $RelPath. Restore aborted."
                }
            }
        }
    }
}
else {
    $HashFile = "$SourceDuck.sha256"
    if (Test-Path -LiteralPath $HashFile -PathType Leaf) {
        $ExpectedHash = ((Get-Content $HashFile -TotalCount 1).Trim() -split "\s+")[0]
        if ($ExpectedHash -ne $BackupHash) {
            throw "Backup SHA-256 verification failed. Restore was not started."
        }
    }
    else {
        Write-Warning "No SHA-256 sidecar found; proceeding with hash calculated now."
    }
}

$BackupSize = (Get-Item -LiteralPath $SourceDuck).Length
$Root = [IO.Path]::GetPathRoot($Config.DataDirectory)
if ($Root -match "^[A-Za-z]:\\") {
    $DataDrive = Get-PSDrive -Name $Root.Substring(0, 1) -ErrorAction Stop
    if ($DataDrive.Free -lt ($BackupSize + 1GB)) {
        throw "Restore destination needs the backup size plus a 1 GB free-space reserve."
    }
}

New-Item -ItemType Directory -Force -Path $Config.DataDirectory | Out-Null
$RestoreTemp = Join-Path $Config.DataDirectory "agu.restore.tmp"
if (Test-Path -LiteralPath $RestoreTemp) {
    throw "Temporary restore file already exists: $RestoreTemp. Inspect it before retrying."
}
try {
    Copy-Item -LiteralPath $SourceDuck -Destination $RestoreTemp
    $RestoreHash = (Get-FileHash -LiteralPath $RestoreTemp -Algorithm SHA256).Hash
    if ($RestoreHash -ne $BackupHash) {
        throw "Copied restore file failed SHA-256 verification."
    }
}
catch {
    Remove-Item -LiteralPath $RestoreTemp -Force -ErrorAction SilentlyContinue
    throw
}

$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$SafetyDir = Join-Path (Join-Path $Config.DataDirectory "backups") "pre_restore_$Stamp"
New-Item -ItemType Directory -Force -Path $SafetyDir | Out-Null
$SafetyBackup = $null
if (Test-Path -LiteralPath $Config.DatabasePath) {
    $SafetyBackup = Join-Path $SafetyDir "agu.duckdb"
    Move-Item -LiteralPath $Config.DatabasePath -Destination $SafetyBackup
}
# Move away any stale DuckDB WAL file so it cannot replay onto the restored database.
$ActiveWal = "$($Config.DatabasePath).wal"
$SafetyWal = $null
if (Test-Path -LiteralPath $ActiveWal) {
    $SafetyWal = Join-Path $SafetyDir "agu.duckdb.wal"
    Move-Item -LiteralPath $ActiveWal -Destination $SafetyWal
}

try {
    Move-Item -LiteralPath $RestoreTemp -Destination $Config.DatabasePath
    & $Config.PythonPath -c "import duckdb, sys; c=duckdb.connect(sys.argv[1], read_only=True); v=c.execute('SELECT MAX(version) FROM agu_schema_migrations').fetchone()[0]; c.close(); assert v is not None" $Config.DatabasePath
    if ($LASTEXITCODE -ne 0) {
        throw "Restored DuckDB failed schema sanity check."
    }
}
catch {
    if (Test-Path -LiteralPath $Config.DatabasePath) {
        Remove-Item -LiteralPath $Config.DatabasePath -Force -ErrorAction SilentlyContinue
    }
    if ($SafetyBackup -and (Test-Path -LiteralPath $SafetyBackup)) {
        Move-Item -LiteralPath $SafetyBackup -Destination $Config.DatabasePath
    }
    if ($SafetyWal -and (Test-Path -LiteralPath $SafetyWal)) {
        Move-Item -LiteralPath $SafetyWal -Destination $ActiveWal
    }
    Remove-Item -LiteralPath $RestoreTemp -Force -ErrorAction SilentlyContinue
    throw
}

if ($IsDirBackup) {
    $BackupSqlite = Join-Path $BackupPath "agu_meta.sqlite3"
    if (Test-Path -LiteralPath $BackupSqlite -PathType Leaf) {
        $ActiveSqlite = Join-Path $Config.DataDirectory "agu_meta.sqlite3"
        foreach ($Sidecar in @("", "-wal", "-shm")) {
            $P = "$ActiveSqlite$Sidecar"
            if (Test-Path -LiteralPath $P) {
                Move-Item -LiteralPath $P -Destination (Join-Path $SafetyDir ("agu_meta.sqlite3" + $Sidecar))
            }
        }
        Copy-Item -LiteralPath $BackupSqlite -Destination $ActiveSqlite
    }
    foreach ($SubDir in @("reports", "prompts", "archives")) {
        $SrcSub = Join-Path $BackupPath $SubDir
        if (Test-Path -LiteralPath $SrcSub -PathType Container) {
            $DstSub = Join-Path $Config.DataDirectory $SubDir
            New-Item -ItemType Directory -Force -Path $DstSub | Out-Null
            Copy-Item -Path (Join-Path $SrcSub "*") -Destination $DstSub -Recurse -Force
        }
    }
}

Write-Host "Restore completed: $($Config.DatabasePath)"
Write-Host "Restored SHA-256: $RestoreHash"
Write-Host "Pre-restore state preserved at: $SafetyDir"
Write-Host "Start Agu and run scripts/Check-Local.ps1 to verify the restored database."
