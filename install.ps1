# TraceCask one-click installer for Windows (x64).
#
# Usage:
#   irm https://raw.githubusercontent.com/YoouC1/tracecask/main/install.ps1 | iex
#
# Environment overrides:
#   $env:TRACECASK_VERSION           Release version to install (default 0.4.0)
#   $env:TRACECASK_RELEASE_BASE_URL  Base URL hosting the release assets
$ErrorActionPreference = "Stop"

$Version = if ($env:TRACECASK_VERSION) { $env:TRACECASK_VERSION } else { "0.4.0" }
$ReleaseBaseUrl = if ($env:TRACECASK_RELEASE_BASE_URL) {
    $env:TRACECASK_RELEASE_BASE_URL.TrimEnd("/")
} else {
    "https://github.com/YoouC1/tracecask/releases/download/v$Version"
}

$Arch = switch ([System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture) {
    "X64" { "x86_64" }
    "Arm64" { "aarch64" }
    default { throw "Unsupported architecture: $([System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture)" }
}
if ($Arch -ne "x86_64") {
    throw "Windows releases are currently published for x86_64 only (detected $Arch)."
}

$ArchiveName = "tracecask-$Version-windows-x86_64.zip"
$ArchiveUrl = "$ReleaseBaseUrl/$ArchiveName"
$SumsUrl = "$ReleaseBaseUrl/SHA256SUMS.txt"
$InstallDir = Join-Path $env:LOCALAPPDATA "TraceCask\bin"

$WorkDir = Join-Path ([System.IO.Path]::GetTempPath()) ("tracecask-install-" + [System.Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $WorkDir -Force | Out-Null

try {
    Write-Host "TraceCask installer"
    Write-Host "  version:  $Version"
    Write-Host "  platform: windows-$Arch"
    Write-Host "  source:   $ReleaseBaseUrl"

    $ArchivePath = Join-Path $WorkDir $ArchiveName
    $SumsPath = Join-Path $WorkDir "SHA256SUMS.txt"
    Invoke-WebRequest -Uri $ArchiveUrl -OutFile $ArchivePath -UseBasicParsing
    Invoke-WebRequest -Uri $SumsUrl -OutFile $SumsPath -UseBasicParsing

    $Expected = $null
    foreach ($Line in Get-Content $SumsPath) {
        $Parts = $Line.Trim() -split "\s+"
        if ($Parts.Length -ge 2 -and $Parts[1] -eq $ArchiveName) {
            $Expected = $Parts[0].ToLowerInvariant()
            break
        }
    }
    if (-not $Expected) {
        throw "No SHA-256 entry for $ArchiveName in SHA256SUMS.txt"
    }

    $Actual = (Get-FileHash -Algorithm SHA256 -Path $ArchivePath).Hash.ToLowerInvariant()
    if ($Actual -ne $Expected) {
        throw "SHA-256 mismatch for ${ArchiveName}: expected $Expected, got $Actual"
    }
    Write-Host "  checksum: verified ($Actual)"

    $ExtractDir = Join-Path $WorkDir "extract"
    Expand-Archive -Path $ArchivePath -DestinationPath $ExtractDir -Force
    $Binary = Get-ChildItem -Path $ExtractDir -Recurse -Filter "tracecask.exe" | Select-Object -First 1
    if (-not $Binary) {
        throw "Archive did not contain tracecask.exe"
    }

    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    $Installed = Join-Path $InstallDir "tracecask.exe"
    Copy-Item -Path $Binary.FullName -Destination $Installed -Force

    $UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not $UserPath) { $UserPath = "" }
    if (($UserPath -split ";") -notcontains $InstallDir) {
        $NewPath = if ($UserPath.TrimEnd(";").Length -gt 0) { $UserPath.TrimEnd(";") + ";" + $InstallDir } else { $InstallDir }
        [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
        Write-Host ""
        Write-Host "Added $InstallDir to your user PATH (restart your terminal to pick it up)."
    }

    & $Installed version
    if ($LASTEXITCODE -ne 0) {
        throw "Installed binary failed its version check"
    }
    Write-Host ""
    Write-Host "TraceCask installed to $Installed"
} finally {
    if (Test-Path $WorkDir) {
        Remove-Item -Path $WorkDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
