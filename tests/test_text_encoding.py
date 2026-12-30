"""Encoding and line-ending mistakes raise no error where they are made, so catch them here."""

import ast
import subprocess
from pathlib import Path

import pytest

from jblpc import setup_cmd

ROOT = Path(__file__).resolve().parent.parent
SOURCES = sorted([*ROOT.glob("jblpc/**/*.py"), *ROOT.glob("tunedeck_gui/**/*.py")])


def _relies_on_system_encoding(call: ast.Call) -> bool:
    keywords = {k.arg: k.value for k in call.keywords}
    if "encoding" in keywords:
        return False
    if "text" in keywords or "universal_newlines" in keywords:
        return True
    name = getattr(call.func, "attr", getattr(call.func, "id", ""))
    if name == "read_text":
        return not call.args  # importlib.metadata's read_text(filename) is always UTF-8
    if name == "write_text":
        return True
    if isinstance(call.func, ast.Name) and name == "open":
        mode = keywords.get("mode") or (call.args[1] if len(call.args) > 1 else None)
        return not (isinstance(mode, ast.Constant) and "b" in mode.value)
    return False


def test_text_io_always_names_its_encoding():
    bad = [
        f"{path.relative_to(ROOT)}:{node.lineno}"
        for path in SOURCES
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call) and _relies_on_system_encoding(node)
    ]
    assert bad == [], 'pass encoding="utf-8": the default differs on Windows'


def test_repo_text_files_are_lf_without_bom():
    if not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "-co", "--exclude-standard"], capture_output=True, check=True)
    bad = []
    for name in filter(None, listed.stdout.decode("utf-8").split("\0")):
        path = ROOT / name
        data = path.read_bytes() if path.is_file() else b""
        if b"\0" not in data and (b"\r\n" in data or data.startswith(b"\xef\xbb\xbf")):
            bad.append(name)
    assert bad == []


def test_windows_setup_reads_a_desktop_path_with_accents(tmp_path, monkeypatch):
    desktop = tmp_path / "José" / "Desktop"
    commands, shortcuts = [], []

    def fake_run(cmd, **kwargs):
        commands.append(cmd[-1])
        return subprocess.CompletedProcess(cmd, 0, stdout=str(desktop).encode("utf-8").decode(kwargs["encoding"]))

    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(setup_cmd, "detect_install_method", lambda: ("pip", None))
    monkeypatch.setattr(setup_cmd, "generate_windows_ico", lambda png, ico: False)
    monkeypatch.setattr(setup_cmd.subprocess, "run", fake_run)
    monkeypatch.setattr(setup_cmd, "_create_windows_shortcut", lambda path, *a: shortcuts.append(path))
    setup_cmd._setup_windows(startup=False, desktop=True, uninstall=False)
    assert commands[0].startswith(setup_cmd.PS_UTF8)
    assert desktop / "TuneDeck.lnk" in shortcuts
