param(
    [string]$TradeDate = (Get-Date -Format "yyyy-MM-dd"),
    [switch]$Backfill,
    [int]$Days = 0,
    [switch]$Force,
    [int]$MaxConcepts = 0,
    [double]$Interval = 1.5,
    [switch]$UseFqgate,
    [switch]$SkipConcepts,
    [switch]$SkipSnapshots,
    [switch]$SkipPools
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot
. (Join-Path $PSScriptRoot "Local-Config.ps1")
$Config = Get-AguLocalConfig -RepoRoot $RepoRoot
$VenvPython = $Config.PythonPath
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
if (-not (Test-Path $VenvPython)) {
    throw "Python virtualenv not found at $VenvPython"
}

if ($UseFqgate) {
    $StartDate = if ($Backfill) {
        (Get-Date $TradeDate).AddDays(-370).ToString("yyyy-MM-dd")
    } else {
        (Get-Date $TradeDate).AddDays(-10).ToString("yyyy-MM-dd")
    }
    Write-Output "[ReviewSync] Syncing FQGate calendar, instruments, and indices ($StartDate ~ $TradeDate)..."
    & (Join-Path $PSScriptRoot "Sync-Fqgate.ps1") `
        -EnableFqgate `
        -SyncCalendar `
        -SyncInstruments `
        -Indices "000001.SH,000300.SH,399001.SZ,399006.SZ" `
        -StartDate $StartDate `
        -EndDate $TradeDate

    # Sync-Fqgate caps each run at 1000 instruments, so batch the whole market in chunks of 1000.
    $ListPy = @'
import os, duckdb
from pathlib import Path
db = Path(os.environ["AGU_DATA_DIR"]) / "agu.duckdb"
c = duckdb.connect(str(db), read_only=True)
print("\n".join(r[0] for r in c.execute("SELECT instrument_id FROM instrument_master WHERE LOWER(status) = 'active' ORDER BY 1").fetchall()))
c.close()
'@
    $AllIdsRaw = $ListPy | & $VenvPython -
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to read instrument_master from DuckDB."
    }
    $AllIds = @($AllIdsRaw -split "`r?`n" | Where-Object { $_.Trim() -ne "" })
    $BatchSize = 1000
    $Total = $AllIds.Count
    Write-Output "[ReviewSync] Syncing FQGate daily bars for $Total instruments in batches of $BatchSize..."
    $TempDir = Join-Path $env:AGU_DATA_DIR "tmp"
    New-Item -ItemType Directory -Force -Path $TempDir | Out-Null
    for ($Offset = 0; $Offset -lt $Total; $Offset += $BatchSize) {
        $EndIdx = [Math]::Min($Offset + $BatchSize - 1, $Total - 1)
        $BatchNum = [int]($Offset / $BatchSize) + 1
        $BatchCount = [int][Math]::Ceiling($Total / $BatchSize)
        $ChunkFile = Join-Path $TempDir "review_sync_batch_$BatchNum.txt"
        $AllIds[$Offset..$EndIdx] | Set-Content -Path $ChunkFile -Encoding UTF8
        Write-Output "[ReviewSync] Batch $BatchNum/$BatchCount ($($EndIdx - $Offset + 1) instruments)..."
        & (Join-Path $PSScriptRoot "Sync-Fqgate.ps1") `
            -EnableFqgate `
            -InstrumentsFile $ChunkFile `
            -StartDate $StartDate `
            -EndDate $TradeDate `
            -RepairGaps
        Remove-Item -Path $ChunkFile -Force -ErrorAction SilentlyContinue
    }
}

$PyArgs = @(
    (Join-Path $PSScriptRoot "sync_review_data.py"),
    "--trade-date", $TradeDate,
    "--max-concepts", $MaxConcepts,
    "--interval", $Interval
)
if (-not $UseFqgate) { $PyArgs += "--sync-tencent-bars" }
if ($Backfill) { $PyArgs += "--backfill" }
if ($Days -gt 0) { $PyArgs += @("--days", $Days) }
if ($Force) { $PyArgs += "--force" }
if ($SkipConcepts) { $PyArgs += "--skip-concepts" }
if ($SkipSnapshots) { $PyArgs += "--skip-snapshots" }
if ($SkipPools) { $PyArgs += "--skip-pools" }

Write-Output "[ReviewSync] Syncing daily bars (Tencent=$((-not $UseFqgate))), concepts, snapshots, and limit pools..."
& $VenvPython @PyArgs
if ($LASTEXITCODE -ne 0) {
    throw "sync_review_data.py failed with exit code $LASTEXITCODE"
}
Write-Output "[ReviewSync] Done."
