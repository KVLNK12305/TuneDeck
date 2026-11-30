# Windows 10/11 Setup Script for TuneDeck + Quick Control Deck
# - Ensures .venv and installs TuneDeck with Qt6/PySide6 GUI extras
# - Creates Start Menu shortcuts (TuneDeck App + TuneDeck Quick Deck, windowless pythonw)
# - Registers Login Startup shortcut so the tray Quick Deck runs until PC shutdown
# - Creates starter %APPDATA%\tunedeck\init.lua (preserves existing user config)
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1
#   powershell -ExecutionPolicy Bypass -File .\scripts\install-windows.ps1 -Uninstall

param(
    [switch]$Uninstall,
    [switch]$NoStartup
)

$ErrorActionPreference = "Stop"

$RepoDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$VenvDir = Join-Path $RepoDir ".venv"
$VenvScripts = Join-Path $VenvDir "Scripts"
$PythonExe = Join-Path $VenvScripts "python.exe"
$PythonWExe = Join-Path $VenvScripts "pythonw.exe"

$StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\TuneDeck"
$StartupDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup"
$AppShortcut = Join-Path $StartMenuDir "TuneDeck.lnk"
$DeckShortcut = Join-Path $StartMenuDir "TuneDeck Quick Deck.lnk"
$StartupShortcut = Join-Path $StartupDir "TuneDeck Quick Deck.lnk"

$ConfigDir = Join-Path $env:APPDATA "tunedeck"
$LuaConfig = Join-Path $ConfigDir "init.lua"
$LogoIco = Join-Path $RepoDir "assets\logo.png"

if ($Uninstall) {
    Remove-Item -Force -ErrorAction SilentlyContinue $AppShortcut, $DeckShortcut, $StartupShortcut
    if (Test-Path $StartMenuDir) { Remove-Item -Force -Recurse -ErrorAction SilentlyContinue $StartMenuDir }
    Write-Host "Removed TuneDeck Windows shortcuts and startup entry."
    exit 0
}

Write-Host "=== TuneDeck Windows Setup ===" -ForegroundColor Cyan

if (-not (Test-Path $PythonExe)) {
    Write-Host "Creating Python virtual environment at .venv..."
    python -m venv $VenvDir
}

if (-not (Test-Path (Join-Path $VenvScripts "tunedeck-sidebar.exe"))) {
    Write-Host "Installing TuneDeck [gui] into .venv..."
    & $PythonExe -m pip install -e "$RepoDir[gui]"
}

if (-not (Test-Path $PythonWExe)) {
    $PythonWExe = $PythonExe
}

# Create starter init.lua anchored bottom-right above Windows system tray
New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
if (-not (Test-Path $LuaConfig)) {
    $DefaultLua = Join-Path $RepoDir "jblpc\lua_runtime\default_init.lua"
    $RawLua = Get-Content -Raw -Encoding UTF8 $DefaultLua
    $WinLua = $RawLua -replace 'anchor = "bottom-left"', 'anchor = "bottom-right"' -replace 'margin_left = 72', 'margin_left = 14'
    Set-Content -Encoding UTF8 -Path $LuaConfig -Value $WinLua
    Write-Host "Created starter Lua config at $LuaConfig"
} else {
    Write-Host "Keeping existing Lua config at $LuaConfig"
}

$Wsh = New-Object -ComObject WScript.Shell
New-Item -ItemType Directory -Force -Path $StartMenuDir | Out-Null

function New-TuneDeckShortcut([string]$Path, [string]$Args, [string]$Desc) {
    $Sc = $Wsh.CreateShortcut($Path)
    $Sc.TargetPath = $PythonWExe
    $Sc.Arguments = $Args
    $Sc.WorkingDirectory = $RepoDir
    $Sc.Description = $Desc
    $Sc.Save()
}

New-TuneDeckShortcut $AppShortcut "-m tunedeck_gui" "TuneDeck — Full JBL Audio Controller"
New-TuneDeckShortcut $DeckShortcut "-m tunedeck_gui.sidebar_main --toggle" "Toggle TuneDeck Quick Control Deck"
Write-Host "Created Start Menu shortcuts in $StartMenuDir"

if (-not $NoStartup) {
    New-TuneDeckShortcut $StartupShortcut "-m tunedeck_gui.sidebar_main --daemon" "TuneDeck Persistent System Tray Quick Deck"
    Write-Host "Enabled Windows Login Startup: $StartupShortcut"
}

$HasLua = (Get-Command luajit -ErrorAction SilentlyContinue) -or (Get-Command lua -ErrorAction SilentlyContinue)
if (-not $HasLua) {
    Write-Host "Note: No LuaJIT/Lua found in PATH — Quick Deck runs cleanly with built-in controls." -ForegroundColor Yellow
    Write-Host "      Install Lua for full init.lua customization: winget install DEVCOM.Lua"
}

Write-Host ""
Write-Host "Starting TuneDeck Quick Deck in system tray..." -ForegroundColor Green
Start-Process -FilePath $PythonWExe -ArgumentList "-m tunedeck_gui.sidebar_main --daemon" -WorkingDirectory $RepoDir
Write-Host "Done! Look for the TuneDeck headphone icon in your bottom-right system tray (or chevron ^)."
