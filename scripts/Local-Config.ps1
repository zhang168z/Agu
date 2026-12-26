function Get-AguLocalConfig {
    param(
        [Parameter(Mandatory = $true)]
        [string]$RepoRoot
    )

    $EnvFile = Join-Path $RepoRoot ".env"
    if (-not (Test-Path $EnvFile)) {
        throw "Missing .env. Run scripts/Install-Local.ps1 first."
    }
    $Values = @{}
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
            $Values[$Name] = $Value
        }
    }

    if (-not $Values["AGU_DATA_DIR"]) {
        throw "AGU_DATA_DIR must be explicitly configured in .env."
    }
    $DataDirectory = $Values["AGU_DATA_DIR"]
    if (-not [IO.Path]::IsPathRooted($DataDirectory)) {
        $DataDirectory = Join-Path $RepoRoot $DataDirectory
    }
    $DataDirectory = [IO.Path]::GetFullPath($DataDirectory)
    [pscustomobject]@{
        DataDirectory = $DataDirectory
        DatabasePath = Join-Path $DataDirectory "agu.duckdb"
        PythonPath = Join-Path $RepoRoot ".venv\Scripts\python.exe"
        MinimumFreeDiskGB = if ($Values["AGU_MIN_FREE_DISK_GB"]) {
            [int]$Values["AGU_MIN_FREE_DISK_GB"]
        } else {
            10
        }
    }
}
