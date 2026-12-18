$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$FrontendDir = Join-Path $RepoRoot "frontend"

$NodeCommand = Get-Command node -ErrorAction SilentlyContinue
$NpmCommand = Get-Command npm -ErrorAction SilentlyContinue
if (-not $NodeCommand -or -not $NpmCommand) {
    throw "Node.js 22+ and npm are required. Install the supported Node.js LTS release first."
}
$NodeVersion = & node -p "process.versions.node"
$NodeMajor = [int]($NodeVersion.Split(".")[0])
if ($NodeMajor -lt 22) {
    throw "Node.js 22 or newer is required; detected major version $NodeMajor."
}

Push-Location $FrontendDir
try {
    if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
        npm install --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw "npm install failed with exit code $LASTEXITCODE." }
    }
    npm run build
    if ($LASTEXITCODE -ne 0) { throw "Frontend build failed with exit code $LASTEXITCODE." }
    if (-not (Test-Path (Join-Path $FrontendDir "dist\index.html"))) {
        throw "Build completed without frontend/dist/index.html."
    }
    Write-Host "Frontend build ready: $(Join-Path $FrontendDir 'dist')"
}
finally {
    Pop-Location
}
