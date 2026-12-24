# Installs Nortlight for the current user, on Windows. There is also an installer with a window:
# https://github.com/MillerMora/Nortlight/releases/latest
#   From PowerShell, without downloading anything:
#     irm https://raw.githubusercontent.com/MillerMora/Nortlight/main/install.ps1 | iex
#   To remove it, delete the folder that this script names.
& {
    $ErrorActionPreference = "Stop"
    $ProgressPreference = "SilentlyContinue"
    $archive = if ($env:NORTLIGHT_ARCHIVE) { $env:NORTLIGHT_ARCHIVE } else { "https://github.com/MillerMora/Nortlight/releases/latest/download/nortlight.zip" }
    $settings = Join-Path $env:APPDATA "GIMP"
    $folders = @()
    if ($env:GIMP_PLUGINS) { $folders += $env:GIMP_PLUGINS }
    elseif (Test-Path $settings) {
        $folders += Get-ChildItem $settings -Directory | Where-Object { $_.Name -match '^3\.[2-9]$' } | ForEach-Object { Join-Path $_.FullName "plug-ins" }
    }
    if (-not $folders) { $folders = @(Join-Path $settings "3.2\plug-ins") }

    $temporary = Join-Path ([IO.Path]::GetTempPath()) ("nortlight-" + [Guid]::NewGuid())
    New-Item -ItemType Directory $temporary | Out-Null
    try {
        # Run from a copy of the repository (a clone, or a branch to try), it installs that copy instead of the release.
        $local = if ($PSScriptRoot -and -not $env:NORTLIGHT_ARCHIVE) { Join-Path $PSScriptRoot "nortlight" } else { "" }
        if ($local -and (Test-Path (Join-Path $local "nortlight.py"))) {
            Write-Host "Installing the copy in $local"
            $source = $local
        }
        else {
            $zip = Join-Path $temporary "nortlight.zip"
            if (Test-Path $archive) { Copy-Item $archive $zip }
            else {
                Write-Host "Downloading Nortlight..."
                Invoke-WebRequest $archive -OutFile $zip -UseBasicParsing
            }
            Expand-Archive $zip $temporary
            $source = Join-Path $temporary "nortlight"
        }
        if (-not (Test-Path (Join-Path $source "nortlight.py"))) { throw "The download is not complete." }
        foreach ($folder in $folders) {
            $target = Join-Path $folder "nortlight"
            if (Test-Path $target) { Remove-Item $target -Recurse -Force }
            New-Item -ItemType Directory $folder -Force | Out-Null
            Copy-Item $source $target -Recurse
            Write-Host "Installed in $target"
        }
    }
    finally { Remove-Item $temporary -Recurse -Force }
    Write-Host "Restart GIMP and look for the Nortlight menu."
}
