# Windows 10/11 Setup Script for TuneDeck + Quick Control Deck
# - Syncs .venv via uv (preferred) or python -m pip with Qt6/PySide6 GUI extras
# - Generates multi-size assets\logo.ico from assets\logo.png for crisp Windows shortcuts
# - Installs CLI shims (tunedeck, tunedeck-gui, tunedeck-sidebar) into %USERPROFILE%\.local\bin & User PATH
# - Creates Start Menu + Desktop shortcuts (windowless pythonw + TuneDeck icon)
# - Registers Login Startup shortcut so Ctrl+Alt+J and tray Quick Deck work automatically
# - Creates starter %APPDATA%\tunedeck\init.lua (UTF-8 without BOM, preserves existing config)
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1
#   powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -NoStartup
#   powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -NoDesktop
#   powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -NoPath
#   powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -Uninstall

param(
    [switch]$Uninstall,
    [switch]$NoStartup,
    [switch]$NoDesktop,
    [switch]$NoPath
)

$ErrorActionPreference = "Stop"

function Invoke-Native {
    param(
        [Parameter(Mandatory = $true)][string]$Exe,
        [string[]]$Arguments = @()
    )
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Exe @Arguments
        return $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevPref
    }
}

$RepoDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$VenvDir = Join-Path $RepoDir ".venv"
$VenvScripts = Join-Path $VenvDir "Scripts"
$PythonExe = Join-Path $VenvScripts "python.exe"
$PythonWExe = Join-Path $VenvScripts "pythonw.exe"

$LocalBin = Join-Path $env:USERPROFILE ".local\bin"
$StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\TuneDeck"
$StartupDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup"
$DesktopDir = [Environment]::GetFolderPath("Desktop")

$AppShortcut = Join-Path $StartMenuDir "TuneDeck.lnk"
$DeckShortcut = Join-Path $StartMenuDir "TuneDeck Quick Deck.lnk"
$DesktopAppShortcut = Join-Path $DesktopDir "TuneDeck.lnk"
$DesktopDeckShortcut = Join-Path $DesktopDir "TuneDeck Quick Deck.lnk"
$StartupShortcut = Join-Path $StartupDir "TuneDeck Quick Deck.lnk"

$ConfigDir = Join-Path $env:APPDATA "tunedeck"
$LuaConfig = Join-Path $ConfigDir "init.lua"
$LogoPng = Join-Path $RepoDir "assets\logo.png"
$LogoIco = Join-Path $RepoDir "assets\logo.ico"

if ($Uninstall) {
    if (Test-Path $PythonExe) {
        $null = Invoke-Native -Exe $PythonExe -Arguments @("-m", "tunedeck_gui.sidebar_main", "--quit")
    }
    Remove-Item -Force -ErrorAction SilentlyContinue `
        $AppShortcut, $DeckShortcut, $DesktopAppShortcut, $DesktopDeckShortcut, $StartupShortcut, `
        (Join-Path $LocalBin "tunedeck.cmd"), `
        (Join-Path $LocalBin "tunedeck-gui.cmd"), `
        (Join-Path $LocalBin "tunedeck-sidebar.cmd"), `
        (Join-Path $env:TEMP "tunedeck-sidebar.port"), `
        (Join-Path $env:TEMP "jblpc\jblpc.lock")
    if (Test-Path $StartMenuDir) {
        Remove-Item -Force -Recurse -ErrorAction SilentlyContinue $StartMenuDir
    }
    Write-Host "Removed TuneDeck Windows shortcuts, CLI shims, lockfiles, and startup entry."
    exit 0
}

Write-Host "=== TuneDeck Windows Setup ===" -ForegroundColor Cyan

Push-Location $RepoDir
try {
    $HasUv = [bool](Get-Command uv -ErrorAction SilentlyContinue)
    if ($HasUv) {
        Write-Host "Syncing TuneDeck [gui] environment via uv..."
        $rc = Invoke-Native -Exe "uv" -Arguments @("sync", "--frozen", "--extra", "gui")
        if ($rc -ne 0) {
            Write-Host "Online uv sync failed (exit $rc); retrying offline..." -ForegroundColor Yellow
            $rc = Invoke-Native -Exe "uv" -Arguments @("sync", "--frozen", "--offline", "--extra", "gui")
            if ($rc -ne 0) {
                throw "uv sync failed with exit code $rc."
            }
        }
    } else {
        if (-not (Test-Path $PythonExe)) {
            Write-Host "Creating Python virtual environment at .venv..."
            $PyCmd = Get-Command python -ErrorAction SilentlyContinue
            if (-not $PyCmd) { $PyCmd = Get-Command python3 -ErrorAction SilentlyContinue }
            if (-not $PyCmd) { $PyCmd = Get-Command py -ErrorAction SilentlyContinue }

            if ($PyCmd -and ($PyCmd.Name -eq "py.exe" -or $PyCmd.Name -eq "py")) {
                $rc = Invoke-Native -Exe $PyCmd.Source -Arguments @("-3", "-m", "venv", $VenvDir)
            } elseif ($PyCmd) {
                $rc = Invoke-Native -Exe $PyCmd.Source -Arguments @("-m", "venv", $VenvDir)
            } else {
                throw "Neither uv nor python/python3/py was found in PATH."
            }
            if ($rc -ne 0 -or -not (Test-Path $PythonExe)) {
                throw "Failed to create Python virtual environment at $VenvDir (exit $rc)."
            }
        }

        $NeedsInstall = -not (Test-Path (Join-Path $VenvScripts "tunedeck-sidebar.exe"))
        if (-not $NeedsInstall) {
            $checkRc = Invoke-Native -Exe $PythonExe -Arguments @("-c", "import PySide6, tunedeck_gui")
            if ($checkRc -ne 0) { $NeedsInstall = $true }
        }
        if ($NeedsInstall) {
            Write-Host "Installing TuneDeck [gui] into .venv via pip..."
            $rc = Invoke-Native -Exe $PythonExe -Arguments @("-m", "pip", "install", "-e", "${RepoDir}[gui]")
            if ($rc -ne 0) {
                throw "pip install failed with exit code $rc."
            }
        }
    }
} finally {
    Pop-Location
}

if (-not (Test-Path $PythonExe)) {
    throw "Expected virtual environment Python at $PythonExe, but it was not found."
}

if (-not (Test-Path $PythonWExe)) {
    $PythonWExe = $PythonExe
}

# Generate multi-resolution Windows .ico from assets\logo.png using Qt (zero extra deps)
if ((Test-Path $LogoPng) -and (-not (Test-Path $LogoIco))) {
    $IconScript = @'
import os, struct, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage

logo_png, logo_ico = sys.argv[1], sys.argv[2]
img = QImage(logo_png)
if not img.isNull():
    sizes = [16, 32, 48, 64, 128, 256]
    blobs = []
    for s in sizes:
        scaled = img.scaled(
            s, s,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        scaled.save(buf, "PNG")
        blobs.append((s, bytes(buf.data())))
    header = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries = bytearray()
    payload = bytearray()
    for s, data in blobs:
        dim = 0 if s >= 256 else s
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        payload += data
        offset += len(data)
    with open(logo_ico, "wb") as f:
        f.write(header + bytes(entries) + bytes(payload))
'@
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $IconScript | & $PythonExe - $LogoPng $LogoIco
        if ($LASTEXITCODE -eq 0 -and (Test-Path $LogoIco)) {
            Write-Host "Generated Windows icon at $LogoIco"
        } else {
            Write-Host "Note: Could not generate logo.ico; shortcuts will use default icon." -ForegroundColor Yellow
        }
    } finally {
        $ErrorActionPreference = $prevPref
    }
}

# Create starter init.lua anchored bottom-right above Windows system tray (UTF-8 without BOM)
New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
if (-not (Test-Path $LuaConfig)) {
    $DefaultLua = Join-Path $RepoDir "jblpc\lua_runtime\default_init.lua"
    if (Test-Path $DefaultLua) {
        $RawLua = Get-Content -Raw -Encoding UTF8 $DefaultLua
        $WinLua = $RawLua -replace 'anchor = "bottom-left"', 'anchor = "bottom-right"' -replace 'margin_left = 72', 'margin_left = 14'
        $Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($LuaConfig, $WinLua, $Utf8NoBom)
        Write-Host "Created starter Lua config at $LuaConfig"
    } else {
        Write-Host "Note: Default Lua template not found at $DefaultLua; skipping init.lua creation." -ForegroundColor Yellow
    }
} else {
    Write-Host "Keeping existing Lua config at $LuaConfig"
}

# Install lightweight CLI shims into %USERPROFILE%\.local\bin so commands work from any terminal or Win+R
New-Item -ItemType Directory -Force -Path $LocalBin | Out-Null
$Utf8NoBomShim = New-Object System.Text.UTF8Encoding($false)

$TuneDeckShim = "@echo off`r`n`"$PythonExe`" -m jblpc %*`r`n"
$GuiShim = "@echo off`r`nstart `"`" `"$PythonWExe`" -m tunedeck_gui %*`r`n"
$SidebarShim = @"
@echo off
setlocal
set "FIRST=%~1"
if /I "%FIRST%"=="--help" goto :console
if /I "%FIRST%"=="-h" goto :console
if /I "%FIRST%"=="--setup" goto :console
if /I "%FIRST%"=="--quit" goto :console
if /I "%FIRST%"=="--toggle" goto :console
if /I "%FIRST%"=="--show" goto :console
if /I "%FIRST%"=="--hide" goto :console
if /I "%FIRST%"=="--reload-lua" goto :console
start "" "$PythonWExe" -m tunedeck_gui.sidebar_main %*
exit /b %ERRORLEVEL%
:console
"$PythonExe" -m tunedeck_gui.sidebar_main %*
exit /b %ERRORLEVEL%
"@ -replace "`r?`n", "`r`n"

[System.IO.File]::WriteAllText((Join-Path $LocalBin "tunedeck.cmd"), $TuneDeckShim, $Utf8NoBomShim)
[System.IO.File]::WriteAllText((Join-Path $LocalBin "tunedeck-gui.cmd"), $GuiShim, $Utf8NoBomShim)
[System.IO.File]::WriteAllText((Join-Path $LocalBin "tunedeck-sidebar.cmd"), $SidebarShim, $Utf8NoBomShim)
Write-Host "Installed global CLI shims in $LocalBin (tunedeck, tunedeck-gui, tunedeck-sidebar)"

if (-not $NoPath) {
    $NormalizedLocalBin = $LocalBin.TrimEnd("\")
    $UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $PathParts = if ($UserPath) { $UserPath -split ";" | Where-Object { $_ -ne "" } } else { @() }
    $AlreadyInPath = $PathParts | Where-Object { $_.TrimEnd("\") -ieq $NormalizedLocalBin }
    if (-not $AlreadyInPath) {
        $NewPath = (($PathParts + $LocalBin) -join ";")
        [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
        $SessionParts = ($env:Path -split ";") | Where-Object { $_.TrimEnd("\") -ieq $NormalizedLocalBin }
        if (-not $SessionParts) {
            $env:Path = "$env:Path;$LocalBin"
        }
        Write-Host "Added $LocalBin to User PATH (new terminals & Win+R can run tunedeck directly)" -ForegroundColor Green
    }
}

$Wsh = New-Object -ComObject WScript.Shell
New-Item -ItemType Directory -Force -Path $StartMenuDir | Out-Null

function New-TuneDeckShortcut {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Arguments,
        [Parameter(Mandatory = $true)][string]$Desc
    )
    $Sc = $Wsh.CreateShortcut($Path)
    $Sc.TargetPath = $PythonWExe
    $Sc.Arguments = $Arguments
    $Sc.WorkingDirectory = $RepoDir
    $Sc.Description = $Desc
    if (Test-Path $LogoIco) {
        $Sc.IconLocation = "$LogoIco,0"
    }
    $Sc.Save()
}

New-TuneDeckShortcut -Path $AppShortcut -Arguments "-m tunedeck_gui" -Desc "TuneDeck - Full JBL Audio Controller"
New-TuneDeckShortcut -Path $DeckShortcut -Arguments "-m tunedeck_gui.sidebar_main --toggle" -Desc "Toggle TuneDeck Quick Control Deck (Ctrl+Alt+J)"
Write-Host "Created Start Menu shortcuts in $StartMenuDir"

if (-not $NoDesktop -and $DesktopDir -and (Test-Path $DesktopDir)) {
    New-TuneDeckShortcut -Path $DesktopAppShortcut -Arguments "-m tunedeck_gui" -Desc "TuneDeck - Full JBL Audio Controller"
    New-TuneDeckShortcut -Path $DesktopDeckShortcut -Arguments "-m tunedeck_gui.sidebar_main --toggle" -Desc "Toggle TuneDeck Quick Control Deck (Ctrl+Alt+J)"
    Write-Host "Created Desktop shortcuts in $DesktopDir"
}

if (-not $NoStartup) {
    New-TuneDeckShortcut -Path $StartupShortcut -Arguments "-m tunedeck_gui.sidebar_main --daemon" -Desc "TuneDeck Persistent System Tray Quick Deck"
    Write-Host "Enabled Windows Login Startup: $StartupShortcut"
}

$HasLua = (Get-Command luajit -ErrorAction SilentlyContinue) -or (Get-Command lua -ErrorAction SilentlyContinue)
if (-not $HasLua) {
    Write-Host "Note: No LuaJIT/Lua found in PATH - Quick Deck runs cleanly with built-in controls." -ForegroundColor Yellow
    Write-Host "      Install Lua for full init.lua customization: winget install DEVCOM.Lua"
}

Write-Host ""
Write-Host "Starting TuneDeck Quick Deck in system tray..." -ForegroundColor Green
Start-Process -FilePath $PythonWExe -ArgumentList @("-m", "tunedeck_gui.sidebar_main", "--daemon", "--replace") -WorkingDirectory $RepoDir
Write-Host "Done! Global hotkey: Ctrl+Alt+J  |  System tray icon: bottom-right (or chevron ^)." -ForegroundColor Cyan
