param(
    [string]$TradeDate = (Get-Date -Format "yyyy-MM-dd"),
    [int]$TopN = 3,
    [string]$Benchmark = "000300.SH",
    [switch]$SyncFqgate,
    [switch]$SyncReview,
    [switch]$Backup,
    [int]$KeepBackups = 14
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot
. (Join-Path $PSScriptRoot "Local-Config.ps1")
$Config = Get-AguLocalConfig -RepoRoot $RepoRoot

$EnvFile = Join-Path $RepoRoot ".env"
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $parts = $line.Split("=", 2)
            $key = $parts[0].Trim()
            $val = $parts[1].Trim()
            if (($val.StartsWith('"') -and $val.EndsWith('"')) -or
                ($val.StartsWith("'") -and $val.EndsWith("'"))) {
                $val = $val.Substring(1, $val.Length - 2)
            }
            if ($key) {
                [Environment]::SetEnvironmentVariable($key, $val, "Process")
            }
        }
    }
}
$env:AGU_DATA_DIR = $Config.DataDirectory
$env:PYTHONPATH = Join-Path $RepoRoot "src"

if (-not (Test-Path $Config.PythonPath)) {
    throw "Python virtualenv not found at $($Config.PythonPath)"
}

if ($SyncFqgate) {
    $StartDate = (Get-Date $TradeDate).AddDays(-10).ToString("yyyy-MM-dd")
    Write-Output "[DailyOps] Running incremental FQGate sync ($StartDate ~ $TradeDate)..."
    & (Join-Path $PSScriptRoot "Sync-Fqgate.ps1") `
        -EnableFqgate `
        -SyncCalendar `
        -SyncInstruments `
        -Indices "000001.SH,000300.SH,399001.SZ,399006.SZ" `
        -StartDate $StartDate `
        -EndDate $TradeDate
    if ($LASTEXITCODE -ne 0) {
        throw "Sync-Fqgate.ps1 failed with exit code $LASTEXITCODE"
    }
}

if ($SyncReview) {
    Write-Output "[DailyOps] Running incremental review data sync..."
    & (Join-Path $PSScriptRoot "Sync-ReviewData.ps1") -TradeDate $TradeDate
    if ($LASTEXITCODE -ne 0) {
        throw "Sync-ReviewData.ps1 failed with exit code $LASTEXITCODE"
    }
}

Write-Output "[DailyOps] Generating daily research report for $TradeDate (TopN=$TopN)..."
& $Config.PythonPath (Join-Path $PSScriptRoot "daily_ops.py") `
    --trade-date $TradeDate `
    --top-n $TopN `
    --benchmark $Benchmark
if ($LASTEXITCODE -ne 0) {
    throw "daily_ops.py failed with exit code $LASTEXITCODE"
}

if ($Backup) {
    Write-Output "[DailyOps] Running local backup..."
    & (Join-Path $PSScriptRoot "Backup-Local.ps1")
    $BackupDir = Join-Path $Config.DataDirectory "backups"
    if (Test-Path $BackupDir) {
        # Match timestamped backup snapshots only; never prune pre_restore_* safety backups.
        $AllBackups = Get-ChildItem -Path $BackupDir |
            Where-Object { $_.Name -match "^agu_\d{8}_\d{6}(\.duckdb)?$" } |
            Sort-Object LastWriteTime -Descending
        if ($AllBackups.Count -gt $KeepBackups) {
            $ToRemove = $AllBackups | Select-Object -Skip $KeepBackups
            foreach ($item in $ToRemove) {
                Write-Output "[DailyOps] Pruning old backup: $($item.Name)"
                Remove-Item -LiteralPath $item.FullName -Recurse -Force
                $Sidecar = "$($item.FullName).sha256"
                if (Test-Path -LiteralPath $Sidecar) {
                    Remove-Item -LiteralPath $Sidecar -Force
                }
            }
        }
    }
}

Write-Output "[DailyOps] Completed."
