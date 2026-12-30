"""Tests for `jblpc.updater` self-update detection, checking, and upgrade paths."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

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


# ─── Real git: what a user's checkout actually goes through ─────────────────


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """(user clone, publish()) with a stubbed dependency install."""
    for var, val in {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull, "GIT_AUTHOR_NAME": "t",
                     "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}.items():
        monkeypatch.setenv(var, val)
    origin, user = tmp_path / "origin", tmp_path / "user"

    def git(*args, cwd):
        return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    def publish(text):
        (origin / "app.py").write_text(text)
        (origin / "uv.lock").write_text(f"lock for {text}")
        git("add", "-A", cwd=origin)
        git("commit", "-qm", text, cwd=origin)

    origin.mkdir()
    git("init", "-q", "-b", "main", cwd=origin)
    publish("v1")
    git("clone", "-q", str(origin), str(user), cwd=tmp_path)
    monkeypatch.setattr(updater, "detect_install_method", lambda: ("git", user))
    monkeypatch.setattr(updater, "_install_checkout", lambda root: None)
    return user, publish


def test_update_survives_a_lock_file_rewritten_by_uv(checkout):
    user, publish = checkout
    publish("v2")
    (user / "uv.lock").write_text("rewritten by uv")
    res = updater.run_update(restart_daemon=False)
    assert res.ok and res.updated, res.message
    assert (user / "app.py").read_text() == "v2"
    assert (user / "uv.lock").read_text() == "lock for v2"


def test_update_never_discards_the_users_own_changes(checkout):
    user, publish = checkout
    publish("v2")
    (user / "uv.lock").write_text("mine")
    (user / "app.py").write_text("my edit")
    res = updater.run_update(restart_daemon=False)
    assert not res.ok and "app.py" in res.message
    assert (user / "app.py").read_text() == "my edit"
    assert (user / "uv.lock").read_text() == "mine"


def test_failed_install_rolls_back(checkout, monkeypatch):
    user, publish = checkout
    publish("v2")
    monkeypatch.setattr(updater, "_install_checkout", lambda root: "uv sync failed: no network")
    res = updater.run_update(restart_daemon=False)
    assert not res.ok and "Rolled back" in res.message
    assert (user / "app.py").read_text() == "v1"


@pytest.mark.parametrize("method", ["pacman", "windows_installer"])
def test_packaged_installs_follow_releases_and_are_never_changed(monkeypatch, method):
    release = {"tag_name": "v0.10.0", "assets": [{"name": "TuneDeck-Setup-0.10.0.exe"}]}
    opened = []
    monkeypatch.setattr(updater, "detect_install_method", lambda: (method, None))
    monkeypatch.setattr(updater, "_package_version", lambda: "0.9.0")
    monkeypatch.setattr(updater, "_fetch_latest_release", lambda timeout=5.0: release)
    monkeypatch.setattr(updater.webbrowser, "open", opened.append)
    monkeypatch.setattr(updater, "_stop_running_daemon", lambda: pytest.fail("must leave the deck running"))
    monkeypatch.setattr(updater.subprocess, "run", lambda *a, **k: pytest.fail("must not install anything"))

    status = updater.check_for_updates()
    assert status.available and "0.10.0" in status.message
    assert updater.PACKAGED_UPDATE_HINTS[method] in status.message
    assert opened == []  # checking alone never opens a browser

    res = updater.run_update()
    assert res.ok and not res.updated
    assert opened == ([updater.RELEASES_URL] if method == "windows_installer" else [])

    release["tag_name"] = "v0.9.0"
    assert not updater.check_for_updates().available


def test_windows_update_waits_for_the_setup_file(monkeypatch):
    monkeypatch.setattr(updater, "detect_install_method", lambda: ("windows_installer", None))
    monkeypatch.setattr(updater, "_package_version", lambda: "0.9.0")
    monkeypatch.setattr(updater, "_fetch_latest_release", lambda timeout=5.0: {"tag_name": "v0.10.0", "assets": []})
    assert not updater.check_for_updates().available


def test_detect_packaged_installs(monkeypatch):
    class Dist:
        def read_text(self, name):
            return "pacman\n" if name == "INSTALLER" else None

    monkeypatch.setattr(updater, "_find_git_root", lambda: None)
    monkeypatch.setattr(updater.importlib.metadata, "distribution", lambda name: Dist())
    assert updater.detect_install_method() == ("pacman", None)
    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)
    assert updater.detect_install_method() == ("windows_installer", None)
