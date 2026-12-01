<#
.SYNOPSIS
    Creates a Desktop shortcut (.lnk) for VDM pointing to dist\VDM\VDM.exe.
#>
[CmdletBinding()]
param(
    [string]$ExePath = "",
    [string]$IconPath = ""
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
if (-not $ExePath) {
    $ExePath = Join-Path $RepoRoot "dist\VDM\VDM.exe"
}
if (-not $IconPath) {
    $IconPath = Join-Path $RepoRoot "assets\vdm.ico"
}

if (-not (Test-Path $ExePath)) {
    throw "VDM.exe not found at: $ExePath. Run PyInstaller first."
}

$DesktopDir = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $DesktopDir "VDM.lnk"

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = (Resolve-Path $ExePath).Path
$Shortcut.WorkingDirectory = Split-Path -Parent $Shortcut.TargetPath
$Shortcut.Description = "VDM — High-Speed Download Manager"
if (Test-Path $IconPath) {
    $Shortcut.IconLocation = (Resolve-Path $IconPath).Path
}
$Shortcut.Save()

Write-Host "Desktop shortcut created: $ShortcutPath"
