#!/usr/bin/env bash
#
# TuneDeck automated test suite runner (Linux / macOS)
# Supports uv (preferred), pip, and python3 seamlessly.
# Runs all protocol, CLI e2e, TUI headless, fault injection, and battery health tests.
# Runs 100% offline in CI without physical Bluetooth hardware.
# Generates reports/exception_report.md and reports/exception_report.json.
#

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "=================================================="
echo "TuneDeck Test Suite & Verification Runner"
echo "=================================================="

VENV_PY="$SCRIPT_DIR/.venv/bin/python3"
if [ ! -x "$VENV_PY" ]; then
    VENV_PY="$SCRIPT_DIR/.venv/bin/python"
fi

if command -v uv >/dev/null 2>&1; then
    echo "Using uv environment..."
    if ! uv sync --extra gui --extra test; then
        echo "Online sync failed; trying offline sync..."
        uv sync --offline --extra gui --extra test
    fi
    VENV_PY="$SCRIPT_DIR/.venv/bin/python"
else
    if [ ! -d ".venv" ]; then
        echo "Creating virtual environment in .venv..."
        python3 -m venv .venv
    fi
    VENV_PY="$SCRIPT_DIR/.venv/bin/python"
    echo "Installing/verifying dependencies via pip..."
    "$VENV_PY" -m pip install --quiet --upgrade pip
    "$VENV_PY" -m pip install --quiet -r requirements.txt
    "$VENV_PY" -m pip install --quiet -e ".[gui,test]"
fi

echo ""
echo "Running pytest suite (-m 'not hardware')..."
echo "=================================================="
"$VENV_PY" -m pytest -v --strict-markers -m "not hardware" "$@"
PYTEST_EXIT=$?

echo ""
echo "Generating exception and fault injection reports..."
"$VENV_PY" scripts/generate_exception_report.py

if [ "$PYTEST_EXIT" -eq 0 ]; then
    echo ""
    echo "=================================================="
    echo "All tests completed successfully!"
    echo "Reports written to:"
    echo "   - reports/exception_report.md"
    echo "   - reports/exception_report.json"
    echo "=================================================="
fi

exit "$PYTEST_EXIT"
