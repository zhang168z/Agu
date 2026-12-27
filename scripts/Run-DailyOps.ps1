param(
    [string]$TradeDate = (Get-Date -Format "yyyy-MM-dd"),
    [int]$TopN = 3,
    [string]$Benchmark = "000300.SH",
    [switch]$SyncFqgate,
    [switch]$Backup,
    [int]$KeepBackups = 14
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$EnvFile = Join-Path $RepoRoot ".env"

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
if (-not (Test-Path $VenvPython)) {
    throw "Python virtualenv not found at $VenvPython"
}

if ($SyncFqgate) {
    Write-Output "[DailyOps] Running incremental FQGate sync..."
    & (Join-Path $PSScriptRoot "Sync-Fqgate.ps1")
}

Write-Output "[DailyOps] Generating daily research report for $TradeDate (TopN=$TopN)..."
& $VenvPython (Join-Path $PSScriptRoot "daily_ops.py") `
    --trade-date $TradeDate `
    --top-n $TopN `
    --benchmark $Benchmark

if ($Backup) {
    Write-Output "[DailyOps] Running local DuckDB backup..."
    & (Join-Path $PSScriptRoot "Backup-Local.ps1")
    $DataDir = $env:AGU_DATA_DIR
    if ($DataDir) {
        $BackupDir = Join-Path $DataDir "backups"
        if (Test-Path $BackupDir) {
            $AllBackups = Get-ChildItem -Path $BackupDir -Filter "agu_*.duckdb" |
                Sort-Object LastWriteTime -Descending
            if ($AllBackups.Count -gt $KeepBackups) {
                $ToRemove = $AllBackups | Select-Object -Skip $KeepBackups
                foreach ($item in $ToRemove) {
                    Write-Output "[DailyOps] Pruning old backup: $($item.Name)"
                    Remove-Item -Path $item.FullName -Force
                }
            }
        }
    }
}

Write-Output "[DailyOps] Completed."
