$ErrorActionPreference = "Stop"
$Url = "http://127.0.0.1:8000"
$Existing = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($Existing) {
    Start-Process $Url
    exit 0
}
Start-Job -ScriptBlock {
    param($Target)
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 500
        if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) {
            Start-Process $Target
            break
        }
    }
} -ArgumentList $Url | Out-Null
& (Join-Path $PSScriptRoot "Start-Local.ps1") -SkipFrontendBuild
