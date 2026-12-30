# Uninstall GTClient (Windows standalone / portable)
# Removes the application, shortcuts, and update temp files.
# User configuration and collected data are kept by default.
#
# NOTE: Keep this file strictly ASCII for Windows PowerShell 5.1 compatibility.
#
#   .\uninstall.ps1
#   .\uninstall.ps1 -Purge
#   .\uninstall.ps1 -PurgeData
#   .\uninstall.ps1 -DryRun
param(
    [string]$InstallDir = "",
    [string]$ConfigDir = "$env:APPDATA\GTClient",
    [string]$DataDir = "$env:USERPROFILE\green_tracker_data",
    [switch]$Purge,
    [switch]$PurgeData,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

if (-not $InstallDir) {
    if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot "GTClient.exe"))) {
        $InstallDir = $PSScriptRoot
    } else {
        $InstallDir = "$env:LOCALAPPDATA\Programs\GTClient"
    }
}

$InstallDir = [System.IO.Path]::GetFullPath($InstallDir)

function Remove-Target([string]$Path) {
    if (Test-Path -LiteralPath $Path) {
        if ($DryRun) {
            Write-Host "[DryRun] Would remove: $Path"
        } else {
            Remove-Item -LiteralPath $Path -Recurse -Force
            Write-Host "==> Removed: $Path" -ForegroundColor Yellow
        }
    }
}

$UninsExe = Join-Path $InstallDir "unins000.exe"
if (Test-Path -LiteralPath $UninsExe) {
    Write-Host "==> Note: Inno Setup uninstaller found at $UninsExe (you can also uninstall from Windows Apps & Features)." -ForegroundColor Cyan
}

if ($DryRun) {
    Write-Host "[DryRun] Would stop running GTClient processes (if any)."
} else {
    Get-Process -Name "GTClient" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
}

# Remove shortcuts
Remove-Target (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\GTClient")
Remove-Target (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\GTClient.lnk")
try {
    $ws = New-Object -ComObject WScript.Shell
    $desktopDir = $ws.SpecialFolders("Desktop")
    if ($desktopDir) {
        Remove-Target (Join-Path $desktopDir "GTClient.lnk")
    }
} catch {
    # Ignore shortcut lookup errors in headless environments
}

# Remove updater temporary directories
if ($env:TEMP -and (Test-Path -LiteralPath $env:TEMP)) {
    Get-ChildItem -LiteralPath $env:TEMP -Directory -Filter "gtclient-update-*" -ErrorAction SilentlyContinue | ForEach-Object {
        Remove-Target $_.FullName
    }
}

# Remove install directory (handle self-deletion when script lives inside InstallDir)
if (Test-Path -LiteralPath $InstallDir) {
    $SelfDir = if ($PSScriptRoot) { [System.IO.Path]::GetFullPath($PSScriptRoot) } else { "" }
    $SelfFile = if ($MyInvocation.MyCommand.Path) { [System.IO.Path]::GetFullPath($MyInvocation.MyCommand.Path) } else { "" }
    $InsideInstall = $SelfDir -and ($SelfDir.TrimEnd("\") -ieq $InstallDir.TrimEnd("\"))

    if ($DryRun) {
        Write-Host "[DryRun] Would remove: $InstallDir"
    } elseif ($InsideInstall) {
        Get-ChildItem -LiteralPath $InstallDir -Force | Where-Object {
            -not ($SelfFile -and ($_.FullName -ieq $SelfFile))
        } | ForEach-Object {
            Remove-Item -LiteralPath $_.FullName -Recurse -Force
        }
        $cmdLine = "/c ping -n 2 127.0.0.1 >nul & rmdir /s /q `"$InstallDir`""
        Start-Process -FilePath "cmd.exe" -ArgumentList $cmdLine -WindowStyle Hidden | Out-Null
        Write-Host "==> Scheduled removal of: $InstallDir" -ForegroundColor Yellow
    } else {
        Remove-Item -LiteralPath $InstallDir -Recurse -Force
        Write-Host "==> Removed: $InstallDir" -ForegroundColor Yellow
    }
}

if ($Purge) {
    Remove-Target $ConfigDir
} else {
    Write-Host "==> Config kept: $ConfigDir (use -Purge to delete it)" -ForegroundColor Yellow
}

if ($PurgeData) {
    Remove-Target $DataDir
} else {
    Write-Host "==> Collected data kept: $DataDir (use -PurgeData to delete it)" -ForegroundColor Yellow
}

Write-Host "Uninstall complete." -ForegroundColor Green
