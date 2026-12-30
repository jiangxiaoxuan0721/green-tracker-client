param(
    [string]$Version = "",
    [string]$PythonExe = "python"
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir "..\..")).Path
$AssetsDir = Join-Path $ScriptDir "assets"
$DistDir = Join-Path $RepoRoot "dist"
$ReleaseDir = Join-Path $DistDir "release"

if (-not $Version) {
    $Version = & $PythonExe -c "import sys; sys.path.insert(0, r'$RepoRoot'); import version; print(version.APP_VERSION)"
}
$Version = $Version.Trim().TrimStart("v", "V")

$Arch = if ([Environment]::Is64BitOperatingSystem) {
    if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "x64" }
} else {
    "x86"
}

Write-Host "==> Building GTClient $Version (windows-$Arch)"

New-Item -ItemType Directory -Force -Path $AssetsDir | Out-Null
New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null

& $PythonExe (Join-Path $ScriptDir "generate_icon.py") $AssetsDir
if ($LASTEXITCODE -ne 0) { throw "Icon generation failed" }

Push-Location $RepoRoot
try {
    & $PythonExe -m PyInstaller --noconfirm --clean `
        --distpath $DistDir `
        --workpath (Join-Path $RepoRoot "build\pyinstaller-win") `
        (Join-Path $ScriptDir "gtclient.spec")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }
} finally {
    Pop-Location
}

$AppOutDir = Join-Path $DistDir "GTClient"
if (-not (Test-Path (Join-Path $AppOutDir "GTClient.exe"))) {
    throw "GTClient.exe not found in $AppOutDir"
}

$PortableStageRoot = Join-Path $RepoRoot "build\portable-win"
$PortableStageDir = Join-Path $PortableStageRoot "GTClient"
if (Test-Path $PortableStageRoot) { Remove-Item -Recurse -Force $PortableStageRoot }
New-Item -ItemType Directory -Force -Path $PortableStageRoot | Out-Null
Copy-Item -Path $AppOutDir -Destination $PortableStageDir -Recurse -Force
Copy-Item -Path (Join-Path $ScriptDir "uninstall_windows.ps1") -Destination (Join-Path $PortableStageDir "uninstall.ps1") -Force

$PortableZip = Join-Path $ReleaseDir "GTClient-$Version-windows-$Arch.zip"
if (Test-Path $PortableZip) { Remove-Item -Force $PortableZip }
Compress-Archive -Path $PortableStageDir -DestinationPath $PortableZip -Force
Write-Host "==> Output: $PortableZip"

$IsccCandidates = @(
    "ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles}\Inno Setup 6\ISCC.exe"
)
$IsccPath = $null
foreach ($Candidate in $IsccCandidates) {
    if ($Candidate -eq "ISCC.exe") {
        $Cmd = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
        if ($Cmd) { $IsccPath = $Cmd.Source; break }
    } elseif (Test-Path $Candidate) {
        $IsccPath = $Candidate
        break
    }
}

if ($IsccPath) {
    $IssFile = Join-Path $ScriptDir "gtclient.iss"
    & $IsccPath `
        "/DAppVersion=$Version" `
        "/DAppArch=$Arch" `
        "/DSourceDir=$AppOutDir" `
        "/DOutputDir=$ReleaseDir" `
        "/DIconFile=$(Join-Path $AssetsDir 'gtclient.ico')" `
        $IssFile
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup compilation failed" }
    Write-Host "==> Output: $ReleaseDir\GTClient-$Version-windows-$Arch-setup.exe"
} else {
    Write-Host "==> Note: Inno Setup (ISCC.exe) not found; skipped installer .exe"
}

& $PythonExe (Join-Path $ScriptDir "set_version.py") --checksums $ReleaseDir
if ($LASTEXITCODE -ne 0) { throw "Checksum generation failed" }
Write-Host "==> Windows packaging complete."
