param(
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
$DatabasePath = Join-Path (Join-Path $RepoRoot ".") "data\agu.duckdb"
$EnvFile = Join-Path $RepoRoot ".env"
if (-not (Test-Path $EnvFile)) {
    throw "Missing .env. Run scripts/Install-Local.ps1 first."
}
$DataLine = Get-Content $EnvFile | Where-Object { $_ -match "^\s*AGU_DATA_DIR\s*=" } | Select-Object -First 1
if (-not $DataLine) {
    throw "AGU_DATA_DIR is not configured in .env."
}
$DataDirectory = ($DataLine -split "=", 2)[1].Trim().Trim('"').Trim("'")
if (-not [IO.Path]::IsPathRooted($DataDirectory)) {
    $DataDirectory = Join-Path $RepoRoot $DataDirectory
}
$DatabasePath = Join-Path ([IO.Path]::GetFullPath($DataDirectory)) "agu.duckdb"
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
$ImportScript = Join-Path $PSScriptRoot "import_daily_bars.py"
& $PythonPath $ImportScript --file $ResolvedFile --source $Source --batch-id $BatchId --batch-size $BatchSize
if ($LASTEXITCODE -ne 0) {
    throw "Daily-bar file import failed. Check the reported validation or batch error."
}
