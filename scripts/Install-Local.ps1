param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$DataDirectory,
    [switch]$SkipFrontendBuild
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$RepoDriveName = [IO.Path]::GetPathRoot($RepoRoot).Substring(0, 1)
$RepoDrive = Get-PSDrive -Name $RepoDriveName -ErrorAction Stop
if ($RepoDrive.Free -lt 5GB) {
    throw "The code volume needs at least 5 GB free for the virtual environment and frontend dependencies."
}

if (-not [IO.Path]::IsPathRooted($DataDirectory)) {
    throw "DataDirectory must be an absolute path on a non-system drive, for example D:\AguData."
}
$ResolvedDataDirectory = [IO.Path]::GetFullPath($DataDirectory)
$DataDriveName = [IO.Path]::GetPathRoot($ResolvedDataDirectory).Substring(0, 1)
if ($DataDriveName -eq $env:SystemDrive.Substring(0, 1)) {
    throw "Persistent data must be placed on a non-system drive. Choose a data volume such as D: or E:."
}
$DataDrive = Get-PSDrive -Name $DataDriveName -ErrorAction Stop
$MinimumFreeGB = 10
if ($DataDrive.Free -lt ($MinimumFreeGB * 1GB)) {
    throw "Drive ${DataDriveName}: needs at least $MinimumFreeGB GB free before installation."
}

$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    $PythonLauncher = Get-Command py -ErrorAction SilentlyContinue
    $UvCommand = Get-Command uv -ErrorAction SilentlyContinue
    if ($PythonLauncher) {
        & py -3.13 --version
        if ($LASTEXITCODE -ne 0) {
            throw "Python 3.13 was not found by the py launcher."
        }
        & py -3.13 -m venv (Join-Path $RepoRoot ".venv")
        if ($LASTEXITCODE -ne 0) {
            throw "Python virtual environment creation failed."
        }
    }
    elseif ($UvCommand) {
        & uv venv --python 3.13 (Join-Path $RepoRoot ".venv")
        if ($LASTEXITCODE -ne 0) {
            throw "uv Python 3.13 virtual environment creation failed."
        }
    }
    else {
        throw "Python 3.13 (py launcher) or uv is required to create .venv."
    }
}
& $VenvPython -c "import struct, sys; raise SystemExit(0 if sys.version_info >= (3, 12) and struct.calcsize('P') == 8 else 1)"
if ($LASTEXITCODE -ne 0) {
    throw "The existing .venv must use 64-bit Python 3.12 or newer. Recreate it with Python 3.13 x64."
}

$NodeCommand = Get-Command node -ErrorAction SilentlyContinue
$NpmCommand = Get-Command npm -ErrorAction SilentlyContinue
if (-not $NodeCommand -or -not $NpmCommand) {
    throw "Node.js 22+ and npm are required. Install the supported Node.js LTS release first."
}
$NodeVersion = & node -p "process.versions.node"
if ([int]($NodeVersion.Split(".")[0]) -lt 22) {
    throw "Node.js 22 or newer is required; detected major version $NodeVersion."
}

$EnvFile = Join-Path $RepoRoot ".env"
if (-not (Test-Path $EnvFile)) {
    Copy-Item (Join-Path $RepoRoot ".env.example") $EnvFile
}
$EnvLines = [System.Collections.Generic.List[string]]::new()
Get-Content $EnvFile | ForEach-Object { [void]$EnvLines.Add($_) }
$Settings = [ordered]@{
    AGU_DATA_DIR = $ResolvedDataDirectory
    AGU_LOG_LEVEL = "INFO"
    AGU_MAX_WORKERS = "1"
    AGU_DUCKDB_MEMORY_LIMIT = "3GB"
    AGU_DUCKDB_THREADS = "2"
    AGU_MIN_FREE_DISK_GB = "10"
    AGU_WEB_DIST_DIR = "./frontend/dist"
}
foreach ($Name in $Settings.Keys) {
    $Found = $false
    for ($Index = 0; $Index -lt $EnvLines.Count; $Index++) {
        if ($EnvLines[$Index] -match "^\s*$Name\s*=") {
            $EnvLines[$Index] = "$Name=$($Settings[$Name])"
            $Found = $true
            break
        }
    }
    if (-not $Found) {
        [void]$EnvLines.Add("$Name=$($Settings[$Name])")
    }
}
[System.IO.File]::WriteAllLines(
    $EnvFile,
    $EnvLines,
    [System.Text.UTF8Encoding]::new($false)
)
New-Item -ItemType Directory -Force -Path $ResolvedDataDirectory | Out-Null

Push-Location $RepoRoot
try {
    & $VenvPython -c "import importlib.util; raise SystemExit(0 if importlib.util.find_spec('pip') else 1)"
    if ($LASTEXITCODE -eq 0) {
        & $VenvPython -m pip install --no-cache-dir --upgrade pip
        if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed." }
        & $VenvPython -m pip install --no-cache-dir -e $RepoRoot
        if ($LASTEXITCODE -ne 0) { throw "Agu Python dependency installation failed." }
    }
    else {
        $UvCommand = Get-Command uv -ErrorAction SilentlyContinue
        if (-not $UvCommand) {
            throw "Neither pip (in .venv) nor uv is available to install Agu dependencies."
        }
        if (-not $env:UV_CACHE_DIR) {
            $env:UV_CACHE_DIR = Join-Path $ResolvedDataDirectory ".uv-cache"
        }
        & uv pip install --python $VenvPython -e $RepoRoot
        if ($LASTEXITCODE -ne 0) { throw "uv Python dependency installation failed." }
    }
    & $VenvPython -c "import agu, duckdb, fastapi, uvicorn"
    if ($LASTEXITCODE -ne 0) { throw "Agu runtime dependency verification failed." }

    $env:npm_config_cache = Join-Path $ResolvedDataDirectory ".npm-cache"
    if (-not $SkipFrontendBuild) {
        & (Join-Path $PSScriptRoot "Build-Frontend.ps1")
    }
}
finally {
    Pop-Location
}

Write-Host ""
Write-Host "Agu installation completed."
Write-Host "Code directory: $RepoRoot"
Write-Host "Data directory: $ResolvedDataDirectory"
Write-Host "DuckDB memory limit: 3GB; worker threads: 2"
Write-Host "Database initialization was NOT performed."
Write-Host "Next: run scripts/Start-Local.ps1, then scripts/Check-Local.ps1."
Write-Host "Review the reported database path and disk reserve before running Initialize-Storage.ps1."
