"""
Self-update support for TuneDeck (CLI, Quick Deck tray, and Studio).

Supports:
- Git checkout / editable installs (`git pull --ff-only` + `uv sync` / `pip install -e .`)
- Global `uv tool` installs (`uv tool install --force git+https://github.com/KVLNK12305/TuneDeck.git`)
- Standard `pip` / `.venv` installs (`pip install --upgrade git+https://github.com/KVLNK12305/TuneDeck.git`)
- Arch package and Windows setup file: these follow GitHub releases and are never changed from here;
  the user is told how to update instead.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

REPO_OWNER = "KVLNK12305"
REPO_NAME = "TuneDeck"
REPO_URL = f"https://github.com/{REPO_OWNER}/{REPO_NAME}.git"
GIT_INSTALL_SPEC = f"git+{REPO_URL}"
GITHUB_COMMITS_API = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/commits/main"
GITHUB_RELEASE_API = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/releases/latest"
RELEASES_URL = f"https://github.com/{REPO_OWNER}/{REPO_NAME}/releases/latest"

# Installs that something else owns, and how the user updates them.
PACKAGED_UPDATE_HINTS = {
    "pacman": f"How to update the Arch package: https://github.com/{REPO_OWNER}/{REPO_NAME}#arch-linux",
    "windows_installer": f"Download the new setup file and run it: {RELEASES_URL}",
}


@dataclass
class UpdateStatus:
    """Result of checking whether a newer TuneDeck revision is available."""

    ok: bool
    available: bool
    method: str
    current_version: str
    current_commit: Optional[str] = None
    latest_commit: Optional[str] = None
    commits_behind: int = 0
    message: str = ""


@dataclass
class UpdateResult:
    """Result of running an in-place TuneDeck update."""

    ok: bool
    updated: bool
    method: str
    message: str
    restarted_daemon: bool = False


def _package_version() -> str:
    try:
        return importlib.metadata.version("tunedeck")
    except Exception:
        from . import __version__

        return __version__


def _find_git_root() -> Optional[Path]:
    here = Path(__file__).resolve().parent.parent
    if (here / ".git").exists():
        return here
    return None


def detect_install_method() -> tuple[str, Optional[Path]]:
    """Return `(method, repo_root)`: `'windows_installer'`, `'git'`, `'pacman'`, `'uv_tool'` or `'pip'`."""
    if getattr(sys, "frozen", False):
        return "windows_installer", None

    git_root = _find_git_root()
    if git_root is not None and shutil.which("git"):
        return "git", git_root

    try:
        # The PKGBUILD writes "pacman" into the standard INSTALLER file.
        if (importlib.metadata.distribution("tunedeck").read_text("INSTALLER") or "").strip() == "pacman":
            return "pacman", None
    except importlib.metadata.PackageNotFoundError:
        pass

    # Do not resolve(): a uv tool venv's python is a symlink to the base interpreter,
    # which would erase the "uv/tools" path segment.
    candidates = [Path(sys.executable), Path(sys.prefix)]
    for cand in candidates:
        parts = [p.lower() for p in cand.parts]
        if "uv" in parts and "tools" in parts and shutil.which("uv"):
            return "uv_tool", None

    return "pip", None


def get_installed_commit(method: Optional[str] = None, repo_root: Optional[Path] = None) -> Optional[str]:
    """Return the installed full commit SHA if known (git HEAD or PEP 610 direct_url.json)."""
    if method is None:
        method, repo_root = detect_install_method()

    if method == "git" and repo_root is not None:
        try:
            res = subprocess.run(
                ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
                capture_output=True,
                encoding="utf-8", errors="replace",
                timeout=5,
            )
            if res.returncode == 0:
                return res.stdout.strip() or None
        except Exception:
            pass

    try:
        dist = importlib.metadata.distribution("tunedeck")
        raw = dist.read_text("direct_url.json")
        if raw:
            info = json.loads(raw)
            vcs = info.get("vcs_info") or {}
            commit_id = vcs.get("commit_id")
            if isinstance(commit_id, str) and commit_id:
                return commit_id
    except Exception:
        pass
    return None


def _github_request(url: str) -> urllib.request.Request:
    return urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "TuneDeck-Updater",
        },
    )


def _fetch_latest_release(timeout: float = 5.0) -> Optional[dict]:
    """Fetch the latest published GitHub release."""
    try:
        with urllib.request.urlopen(_github_request(GITHUB_RELEASE_API), timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return data if isinstance(data, dict) else None
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None


def _version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def _check_packaged(method: str, timeout: float) -> UpdateStatus:
    """Compare the installed version with the latest release."""
    version = _package_version()
    hint = PACKAGED_UPDATE_HINTS[method]
    release = _fetch_latest_release(timeout)
    if release is None:
        return UpdateStatus(False, False, method, version, message=f"Could not reach GitHub to check for updates. {hint}")
    tag = str(release.get("tag_name") or "")
    newer = _version_tuple(tag) > _version_tuple(version)
    if newer and method == "windows_installer":
        # The setup file is attached some minutes after the release is published.
        newer = any(str(a.get("name", "")).endswith(".exe") for a in release.get("assets") or [])
    if newer:
        return UpdateStatus(True, True, method, version, message=f"TuneDeck {tag.lstrip('v')} is available (you have {version}). {hint}")
    return UpdateStatus(True, False, method, version, message=f"TuneDeck is up to date ({version}).")


def _fetch_latest_github_commit(timeout: float = 5.0) -> tuple[Optional[str], Optional[str]]:
    """Fetch `(sha, summary)` of `main` HEAD from GitHub API."""
    try:
        with urllib.request.urlopen(_github_request(GITHUB_COMMITS_API), timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        sha = data.get("sha")
        msg = ((data.get("commit") or {}).get("message") or "").splitlines()[0]
        return (sha if isinstance(sha, str) else None), (msg or None)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None, None


def check_for_updates(timeout: float = 5.0) -> UpdateStatus:
    """Check whether TuneDeck has upstream updates on `main` (packaged installs: a newer release)."""
    method, repo_root = detect_install_method()
    if method in PACKAGED_UPDATE_HINTS:
        return _check_packaged(method, timeout)
    version = _package_version()
    current_commit = get_installed_commit(method, repo_root)

    if method == "git" and repo_root is not None:
        try:
            fetch = subprocess.run(
                ["git", "-C", str(repo_root), "fetch", "origin", "--quiet"],
                capture_output=True,
                encoding="utf-8", errors="replace",
                timeout=max(5.0, timeout),
            )
            if fetch.returncode != 0:
                err = (fetch.stderr or fetch.stdout or "git fetch failed").strip()
                return UpdateStatus(
                    ok=False,
                    available=False,
                    method=method,
                    current_version=version,
                    current_commit=current_commit,
                    message=f"Could not check remote updates: {err}",
                )

            upstream = subprocess.run(
                ["git", "-C", str(repo_root), "rev-parse", "@{u}"],
                capture_output=True,
                encoding="utf-8", errors="replace",
                timeout=5,
            )
            target_ref = "@{u}" if upstream.returncode == 0 else "origin/main"
            latest_res = subprocess.run(
                ["git", "-C", str(repo_root), "rev-parse", target_ref],
                capture_output=True,
                encoding="utf-8", errors="replace",
                timeout=5,
            )
            latest_sha = latest_res.stdout.strip() if latest_res.returncode == 0 else None

            count_res = subprocess.run(
                ["git", "-C", str(repo_root), "rev-list", "--count", f"HEAD..{target_ref}"],
                capture_output=True,
                encoding="utf-8", errors="replace",
                timeout=5,
            )
            behind = int(count_res.stdout.strip()) if count_res.returncode == 0 and count_res.stdout.strip().isdigit() else 0

            if behind > 0:
                short_cur = (current_commit or "")[:7]
                short_lat = (latest_sha or "")[:7]
                return UpdateStatus(
                    ok=True,
                    available=True,
                    method=method,
                    current_version=version,
                    current_commit=current_commit,
                    latest_commit=latest_sha,
                    commits_behind=behind,
                    message=f"Update available: {behind} commit(s) behind ({short_cur} -> {short_lat}).",
                )
            return UpdateStatus(
                ok=True,
                available=False,
                method=method,
                current_version=version,
                current_commit=current_commit,
                latest_commit=latest_sha,
                commits_behind=0,
                message=f"TuneDeck is up to date ({version}, {(current_commit or 'HEAD')[:7]}).",
            )
        except Exception as exc:
            return UpdateStatus(
                ok=False,
                available=False,
                method=method,
                current_version=version,
                current_commit=current_commit,
                message=f"Update check failed: {exc}",
            )

    latest_sha, commit_msg = _fetch_latest_github_commit(timeout=timeout)
    if not latest_sha:
        return UpdateStatus(
            ok=False,
            available=False,
            method=method,
            current_version=version,
            current_commit=current_commit,
            message="Could not reach GitHub to check for updates.",
        )

    if current_commit and current_commit == latest_sha:
        return UpdateStatus(
            ok=True,
            available=False,
            method=method,
            current_version=version,
            current_commit=current_commit,
            latest_commit=latest_sha,
            message=f"TuneDeck is up to date ({version}, {latest_sha[:7]}).",
        )

    short_lat = latest_sha[:7]
    if current_commit:
        msg = f"Update available ({current_commit[:7]} -> {short_lat})"
    else:
        msg = f"Latest on main: {short_lat}"
    if commit_msg:
        msg = f"{msg}: {commit_msg}"
    return UpdateStatus(
        ok=True,
        available=True,
        method=method,
        current_version=version,
        current_commit=current_commit,
        latest_commit=latest_sha,
        commits_behind=1 if current_commit else 0,
        message=msg,
    )


def _systemd_daemon_active() -> bool:
    if not sys.platform.startswith("linux") or not shutil.which("systemctl"):
        return False
    try:
        res = subprocess.run(
            ["systemctl", "--user", "is-active", "tunedeck-sidebar.service"],
            capture_output=True,
            encoding="utf-8", errors="replace",
            timeout=3,
        )
        return res.returncode == 0 and res.stdout.strip() == "active"
    except Exception:
        return False


def _stop_running_daemon() -> bool:
    """Stop running `tunedeck-sidebar` IPC daemon so Windows/POSIX upgrades don't hit locked files."""
    try:
        from tunedeck_gui.sidebar_main import get_ipc_socket_path, send_ipc_command

        sock_path = get_ipc_socket_path()
        if not sock_path.exists():
            return False
        if send_ipc_command("quit", sock_path):
            deadline = time.monotonic() + 2.0
            while sock_path.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            time.sleep(0.25)
            return True
    except Exception:
        pass
    return False


def _find_venv_script(name: str) -> Optional[str]:
    """Locate a console script next to the running interpreter.

    The directory is derived once from the *unresolved* interpreter path: in a venv
    `python` may be a symlink/redirector to the base install, and resolving it would
    point at the wrong `Scripts`/`bin` dir. `sys.prefix` is checked as a fallback.
    """
    is_win = sys.platform.startswith("win")
    filename = f"{name}.exe" if is_win else name
    scripts_dirs = [Path(sys.executable).parent, Path(sys.prefix) / ("Scripts" if is_win else "bin")]
    for scripts_dir in scripts_dirs:
        cand = scripts_dir / filename
        if cand.exists():
            return str(cand)
    return None


def _restart_daemon() -> bool:
    if _systemd_daemon_active():
        try:
            res = subprocess.run(
                ["systemctl", "--user", "restart", "tunedeck-sidebar.service"],
                capture_output=True,
                timeout=8,
            )
            if res.returncode == 0:
                return True
        except Exception:
            pass

    exe = shutil.which("tunedeck-sidebar") or _find_venv_script("tunedeck-sidebar")
    if not exe:
        return False

    try:
        popen_kwargs: dict = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "stdin": subprocess.DEVNULL,
        }
        if sys.platform.startswith("win"):
            flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            popen_kwargs["creationflags"] = flags
        else:
            popen_kwargs["start_new_session"] = True
        subprocess.Popen([exe, "--daemon"], **popen_kwargs)
        return True
    except Exception:
        return False


def _git(repo_root: Path, *args: str, timeout: float = 10) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo_root), *args], capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)


def _install_checkout(repo_root: Path) -> Optional[str]:
    """Install the checkout's dependencies into the environment; returns an error or None."""
    if shutil.which("uv") and (repo_root / "uv.lock").exists():
        # --frozen: install what uv.lock says and never rewrite it. A rewritten
        # lock is a local change, which would block the next update.
        cmd, label = ["uv", "sync", "--frozen"], "uv sync"
        if importlib.util.find_spec("PySide6") is not None:
            # Plain `uv sync` is exact and would uninstall the GUI extra.
            cmd += ["--extra", "gui"]
    else:
        cmd, label = [sys.executable, "-m", "pip", "install", "-e", str(repo_root)], "pip update"
    try:
        res = subprocess.run(cmd, cwd=str(repo_root), capture_output=True, encoding="utf-8", errors="replace", timeout=600)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"{label} failed: {exc}"
    if res.returncode != 0:
        return f"{label} failed: {(res.stderr or res.stdout or 'unknown error').strip()}"
    return None


def run_update(*, check_only: bool = False, restart_daemon: bool = True) -> UpdateResult:
    """Check for and install the latest TuneDeck revision from GitHub `main`."""
    if check_only:
        status = check_for_updates()
        return UpdateResult(
            ok=status.ok,
            updated=False,
            method=status.method,
            message=status.message,
        )

    method, repo_root = detect_install_method()
    if method in PACKAGED_UPDATE_HINTS:
        status = check_for_updates()
        if status.available and method == "windows_installer":
            webbrowser.open(RELEASES_URL)
        return UpdateResult(ok=status.ok, updated=False, method=method, message=status.message)

    was_running = False
    if restart_daemon:
        was_running = _stop_running_daemon()

    def _fail(message: str) -> UpdateResult:
        # The daemon was stopped before updating; bring it back even when the update fails.
        if restart_daemon and was_running:
            _restart_daemon()
        return UpdateResult(ok=False, updated=False, method=method, message=message)

    try:
        if method == "git" and repo_root is not None:
            # Untracked files (e.g. the installer-generated assets/logo.ico) cannot block a
            # fast-forward pull, so only tracked modifications count as "dirty".
            dirty = _git(repo_root, "status", "--porcelain", "--untracked-files=no")
            files = [line[3:] for line in dirty.stdout.splitlines() if line[3:]] if dirty.returncode == 0 else []
            if files == ["uv.lock"]:
                # uv rewrites its lock file by itself; that is not the user's work.
                _git(repo_root, "checkout", "HEAD", "--", "uv.lock")
                files = []
            if files:
                return _fail(
                    f"Local uncommitted changes detected in git repo ({', '.join(files[:5])}); "
                    "commit or stash them before updating."
                )

            before = get_installed_commit(method, repo_root)
            pull = _git(repo_root, "pull", "--ff-only", timeout=120)
            if pull.returncode != 0:
                err = (pull.stderr or pull.stdout or "git pull failed").strip()
                return _fail(f"git pull failed: {err}")

            after = get_installed_commit(method, repo_root)
            error = _install_checkout(repo_root)
            if error:
                # Don't leave new code running on old dependencies.
                if before and before != after and _git(repo_root, "reset", "--keep", before).returncode == 0:
                    error += f"\nRolled back to the previous version ({before[:7]})."
                return _fail(error)

            changed = before != after
            msg = (
                f"Updated git checkout ({(before or '')[:7]} -> {(after or '')[:7]})."
                if changed
                else "TuneDeck git checkout is already up to date."
            )
            restarted = _restart_daemon() if (restart_daemon and was_running) else False
            return UpdateResult(ok=True, updated=changed, method=method, message=msg, restarted_daemon=restarted)

        if method == "uv_tool":
            res = subprocess.run(
                ["uv", "tool", "install", "--force", GIT_INSTALL_SPEC],
                capture_output=True,
                encoding="utf-8", errors="replace",
                timeout=180,
            )
            if res.returncode != 0:
                err = (res.stderr or res.stdout or "uv tool install failed").strip()
                return _fail(f"uv tool update failed: {err}")
            restarted = _restart_daemon() if (restart_daemon and was_running) else False
            return UpdateResult(
                ok=True,
                updated=True,
                method=method,
                message="Updated TuneDeck via uv tool from GitHub main.",
                restarted_daemon=restarted,
            )

        res = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--upgrade", GIT_INSTALL_SPEC],
            capture_output=True,
            encoding="utf-8", errors="replace",
            timeout=180,
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "pip install --upgrade failed").strip()
            return _fail(f"pip update failed: {err}")
        restarted = _restart_daemon() if (restart_daemon and was_running) else False
        return UpdateResult(
            ok=True,
            updated=True,
            method=method,
            message="Updated TuneDeck via pip from GitHub main.",
            restarted_daemon=restarted,
        )
    except Exception as exc:
        return _fail(f"Update failed: {exc}")


def run_update_cli(args: list[str]) -> int:
    """CLI handler for `tunedeck update [--check] [--no-restart]`."""
    from rich.console import Console

    console = Console()
    check_only = "--check" in args
    restart = "--no-restart" not in args

    if check_only:
        console.print("[dim]Checking for TuneDeck updates...[/]")
        res = run_update(check_only=True, restart_daemon=False)
    else:
        console.print("[bold #FF6600]Updating TuneDeck...[/]")
        res = run_update(check_only=False, restart_daemon=restart)

    if res.ok:
        console.print(f"[green]✓[/] {res.message}")
        if res.restarted_daemon:
            console.print("[dim]Restarted Quick Deck daemon.[/]")
        return 0
    console.print(f"[red]✗[/] {res.message}")
    return 1
