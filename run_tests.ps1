# TuneDeck Automated Test Runner for Windows (PowerShell)
# Supports uv (preferred), pip, and python/python3/py -3 seamlessly.
# Runs protocol, CLI e2e, TUI headless, fault injection, and battery health tests.
# Runs 100% offline without physical Bluetooth hardware.
# Generates reports/exception_report.md and reports/exception_report.json.

$ErrorActionPreference = "Stop"

Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "TuneDeck Test Suite & Verification Runner (Windows)" -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor Cyan

$VenvDir = Join-Path $PSScriptRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$HasUv = [bool](Get-Command uv -ErrorAction SilentlyContinue)

if ($HasUv) {
    Write-Host "Using uv environment..." -ForegroundColor Cyan
    try {
        uv sync --extra gui --extra test
    } catch {
        Write-Host "Online sync failed; trying offline sync..." -ForegroundColor Yellow
        uv sync --offline --extra gui --extra test
    }
    $RunnerPython = $VenvPython
} else {
    $PyCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $PyCmd) { $PyCmd = Get-Command python3 -ErrorAction SilentlyContinue }
    if (-not $PyCmd) { $PyCmd = Get-Command py -ErrorAction SilentlyContinue }
    if (-not $PyCmd) {
        Write-Error "Neither uv nor python/python3/py was found in PATH."
        exit 1
    }

    if (-not (Test-Path $VenvPython)) {
        Write-Host "Creating virtual environment in .venv..." -ForegroundColor Yellow
        if ($PyCmd.Name -eq "py.exe" -or $PyCmd.Name -eq "py") {
            & $PyCmd.Source -3 -m venv "$VenvDir"
        } else {
            & $PyCmd.Source -m venv "$VenvDir"
        }
    }

    Write-Host "Verifying dependencies via pip..." -ForegroundColor Cyan
    & $VenvPython -m pip install --quiet --upgrade pip
    & $VenvPython -m pip install --quiet -r (Join-Path $PSScriptRoot "requirements.txt")
    & $VenvPython -m pip install --quiet -e "$PSScriptRoot[gui,test]"
    $RunnerPython = $VenvPython
}

Write-Host ""
Write-Host "Running pytest suite (-m 'not hardware')..." -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor Cyan
& $RunnerPython -m pytest -v --strict-markers -m "not hardware" @args
$PytestExit = $LASTEXITCODE

Write-Host ""
Write-Host "Generating exception and fault injection reports..." -ForegroundColor Cyan
& $RunnerPython (Join-Path $PSScriptRoot "scripts\generate_exception_report.py")

if ($PytestExit -eq 0) {
    Write-Host ""
    Write-Host "==================================================" -ForegroundColor Green
    Write-Host "All tests completed successfully!" -ForegroundColor Green
    Write-Host "Reports written to:" -ForegroundColor Green
    Write-Host "   - reports/exception_report.md" -ForegroundColor Green
    Write-Host "   - reports/exception_report.json" -ForegroundColor Green
    Write-Host "==================================================" -ForegroundColor Green
}

exit $PytestExit
