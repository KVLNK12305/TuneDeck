"""Tests for `jblpc.updater` self-update detection, checking, and upgrade paths."""

from __future__ import annotations

import subprocess
from pathlib import Path

from jblpc import updater


def test_detect_install_method_uv_tool(monkeypatch):
    monkeypatch.setattr(updater, "_find_git_root", lambda: None)
    monkeypatch.setattr(updater.sys, "executable", str(Path("/home/user/.local/share/uv/tools/tunedeck/bin/python")))
    monkeypatch.setattr(updater.shutil, "which", lambda cmd: "/usr/bin/uv" if cmd == "uv" else None)

    method, root = updater.detect_install_method()
    assert method == "uv_tool"
    assert root is None


def test_check_for_updates_uv_tool_detects_new_commit(monkeypatch):
    monkeypatch.setattr(updater, "detect_install_method", lambda: ("uv_tool", None))
    monkeypatch.setattr(updater, "get_installed_commit", lambda *_a: "1111111abcdef")
    monkeypatch.setattr(updater, "_fetch_latest_github_commit", lambda timeout=5.0: ("2222222abcdef", "fix: linux bar"))

    status = updater.check_for_updates()
    assert status.ok is True
    assert status.available is True
    assert status.method == "uv_tool"
    assert "1111111 -> 2222222" in status.message

    monkeypatch.setattr(updater, "get_installed_commit", lambda *_a: "2222222abcdef")
    up_to_date = updater.check_for_updates()
    assert up_to_date.ok is True
    assert up_to_date.available is False


def test_run_update_refuses_dirty_git_repo(monkeypatch, tmp_path):
    monkeypatch.setattr(updater, "detect_install_method", lambda: ("git", tmp_path))
    monkeypatch.setattr(updater, "_stop_running_daemon", lambda: False)

    def fake_run(cmd, **_kwargs):
        if "--porcelain" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=" M jblpc/cli.py\n", stderr="")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr(updater.subprocess, "run", fake_run)
    res = updater.run_update(check_only=False, restart_daemon=True)
    assert res.ok is False
    assert res.updated is False
    assert "uncommitted changes" in res.message.lower()


def test_run_update_uv_tool_stops_upgrades_and_restarts_daemon(monkeypatch):
    calls = []
    restarted = []

    monkeypatch.setattr(updater, "detect_install_method", lambda: ("uv_tool", None))
    monkeypatch.setattr(updater, "_stop_running_daemon", lambda: True)
    monkeypatch.setattr(updater, "_restart_daemon", lambda: restarted.append(True) or True)

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="Installed tunedeck", stderr="")

    monkeypatch.setattr(updater.subprocess, "run", fake_run)
    res = updater.run_update(check_only=False, restart_daemon=True)
    assert res.ok is True
    assert res.updated is True
    assert res.restarted_daemon is True
    assert calls == [["uv", "tool", "install", "--force", updater.GIT_INSTALL_SPEC]]
    assert restarted == [True]


def test_run_update_cli_check_only(monkeypatch):
    monkeypatch.setattr(
        updater,
        "run_update",
        lambda check_only=False, restart_daemon=True: updater.UpdateResult(
            ok=True,
            updated=False,
            method="pip",
            message="TuneDeck is up to date",
        ),
    )
    assert updater.run_update_cli(["--check"]) == 0


def test_detect_install_method_uv_tool_symlinked_python(monkeypatch, tmp_path):
    """uv tool venvs symlink python to the base interpreter; detection must not resolve it."""
    base = tmp_path / "usr" / "bin" / "python3"
    base.parent.mkdir(parents=True)
    base.write_text("")
    venv = tmp_path / "home" / ".local" / "share" / "uv" / "tools" / "tunedeck"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").symlink_to(base)
    monkeypatch.setattr(updater, "_find_git_root", lambda: None)
    monkeypatch.setattr(updater.sys, "executable", str(venv / "bin" / "python"))
    monkeypatch.setattr(updater.sys, "prefix", str(venv))
    monkeypatch.setattr(updater.shutil, "which", lambda cmd: "/usr/bin/uv" if cmd == "uv" else None)
    assert updater.detect_install_method() == ("uv_tool", None)


def test_run_update_restarts_daemon_when_update_fails(monkeypatch, tmp_path):
    restarted = []
    monkeypatch.setattr(updater, "detect_install_method", lambda: ("git", tmp_path))
    monkeypatch.setattr(updater, "_stop_running_daemon", lambda: True)
    monkeypatch.setattr(updater, "_restart_daemon", lambda: restarted.append(True) or True)
    monkeypatch.setattr(
        updater.subprocess,
        "run",
        lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, stdout=" M x.py\n", stderr=""),
    )
    res = updater.run_update(check_only=False, restart_daemon=True)
    assert res.ok is False
    assert restarted == [True]


def test_run_update_ignores_untracked_files(monkeypatch, tmp_path):
    """The Windows installer generates untracked assets/logo.ico; it must not block updates."""
    monkeypatch.setattr(updater, "detect_install_method", lambda: ("git", tmp_path))
    monkeypatch.setattr(updater, "_stop_running_daemon", lambda: False)
    monkeypatch.setattr(updater, "get_installed_commit", lambda *a, **k: "abc1234")
    monkeypatch.setattr(updater.shutil, "which", lambda cmd: None)
    seen = []

    def fake_run(cmd, **_kwargs):
        seen.append(cmd)
        if "--porcelain" in cmd:
            assert "--untracked-files=no" in cmd
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(updater.subprocess, "run", fake_run)
    res = updater.run_update(check_only=False, restart_daemon=False)
    assert res.ok is True
    assert any(c[-2:] == ["pull", "--ff-only"] for c in seen)


def test_find_venv_script_uses_unresolved_executable_dir(monkeypatch, tmp_path):
    scripts = tmp_path / "venv" / "bin"
    scripts.mkdir(parents=True)
    (scripts / "tunedeck-sidebar").write_text("")
    monkeypatch.setattr(updater.sys, "platform", "linux")
    monkeypatch.setattr(updater.sys, "executable", str(scripts / "python"))
    monkeypatch.setattr(updater.sys, "prefix", str(tmp_path / "elsewhere"))
    assert updater._find_venv_script("tunedeck-sidebar") == str(scripts / "tunedeck-sidebar")
    assert updater._find_venv_script("missing") is None
