param(
    [switch]$SkipFrontendBuild
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$EnvFile = Join-Path $RepoRoot ".env"
if (-not (Test-Path $EnvFile)) {
    throw "Missing .env. Copy .env.example to .env and configure AGU_DATA_DIR before starting."
}

Get-Content $EnvFile | ForEach-Object {
    $Line = $_.Trim()
    if ($Line -and -not $Line.StartsWith("#") -and $Line.Contains("=")) {
        $Parts = $Line -split "=", 2
        $Name = $Parts[0].Trim()
        $Value = $Parts[1].Trim()
        if (($Value.StartsWith('"') -and $Value.EndsWith('"')) -or
            ($Value.StartsWith("'") -and $Value.EndsWith("'"))) {
            $Value = $Value.Substring(1, $Value.Length - 2)
        }
        [Environment]::SetEnvironmentVariable($Name, $Value, "Process")
    }
}

if (-not $env:AGU_DATA_DIR) {
    throw "AGU_DATA_DIR must be set explicitly; the launcher will not default persistent data to ./data."
}
$DataDir = $env:AGU_DATA_DIR
if (-not [IO.Path]::IsPathRooted($DataDir)) {
    $DataDir = Join-Path $RepoRoot $DataDir
}
$DataDir = [IO.Path]::GetFullPath($DataDir)
$env:AGU_DATA_DIR = $DataDir
$DriveRoot = [IO.Path]::GetPathRoot($DataDir)
$DriveName = $DriveRoot.Substring(0, 1)
$Drive = Get-PSDrive -Name $DriveName -ErrorAction Stop
$MinimumFreeGB = 10
if ($env:AGU_MIN_FREE_DISK_GB) {
    $MinimumFreeGB = [int]$env:AGU_MIN_FREE_DISK_GB
}
if ($Drive.Free -lt ($MinimumFreeGB * 1GB)) {
    throw "Drive ${DriveName}: has less than $MinimumFreeGB GB free. Choose a volume with sufficient headroom."
}
if ($DriveName -eq "C" -and $env:AGU_ALLOW_SYSTEM_DRIVE -ne "true") {
    throw "AGU_DATA_DIR is on C:. Choose a non-system data volume or explicitly set AGU_ALLOW_SYSTEM_DRIVE=true."
}

if (-not $env:AGU_WEB_DIST_DIR) {
    $env:AGU_WEB_DIST_DIR = Join-Path $RepoRoot "frontend\dist"
}
elseif (-not [IO.Path]::IsPathRooted($env:AGU_WEB_DIST_DIR)) {
    $env:AGU_WEB_DIST_DIR = [IO.Path]::GetFullPath((Join-Path $RepoRoot $env:AGU_WEB_DIST_DIR))
}

$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    throw "Virtual environment not found. Create .venv with Python 3.13 and install the project with: python -m pip install -e '.[dev]'"
}
& $VenvPython -c "import agu, uvicorn"
if ($LASTEXITCODE -ne 0) {
    throw "Agu or Uvicorn is not installed in .venv. Run: python -m pip install -e '.[dev]'"
}

if (-not $SkipFrontendBuild) {
    & (Join-Path $PSScriptRoot "Build-Frontend.ps1")
}
if (-not (Test-Path (Join-Path $env:AGU_WEB_DIST_DIR "index.html"))) {
    throw "Frontend bundle is missing. Run scripts/Build-Frontend.ps1."
}

Write-Host "Data directory: $DataDir"
Write-Host "Free space on ${DriveName}: $([math]::Round($Drive.Free / 1GB, 1)) GB"
Write-Host "Starting Agu on http://127.0.0.1:8000"
Write-Host "The database is NOT initialized automatically. Review the storage plan first."
& $VenvPython -m uvicorn agu.main:app --host 127.0.0.1 --port 8000
