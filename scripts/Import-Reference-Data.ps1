param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("instrument_master", "trade_calendar", "adjustment_factors", "instrument_classifications")]
    [string]$Dataset,
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$FilePath,
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$Source,
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$BatchId,
    [ValidateRange(1, 50000)]
    [int]$BatchSize = 5000
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "Local-Config.ps1")
$Config = Get-AguLocalConfig -RepoRoot $RepoRoot
$DatabasePath = $Config.DatabasePath
if (-not (Test-Path $DatabasePath)) {
    throw "Database not found: $DatabasePath. Initialize storage before importing."
}

$Listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($Listener) {
    throw "A process is listening on port 8000. Stop Agu before importing to avoid DuckDB file-lock conflicts."
}
$ResolvedFile = (Resolve-Path -LiteralPath $FilePath).Path
$PythonPath = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonPath)) {
    throw "Project virtual environment is missing. Run scripts/Install-Local.ps1."
}
$ImportScript = Join-Path $PSScriptRoot "import_reference_data.py"
Push-Location $RepoRoot
try {
    & $PythonPath $ImportScript --dataset $Dataset --file $ResolvedFile --source $Source --batch-id $BatchId --batch-size $BatchSize
    if ($LASTEXITCODE -ne 0) {
        throw "Reference-data import failed. Check the reported validation or batch error."
    }
}
finally {
    Pop-Location
}
