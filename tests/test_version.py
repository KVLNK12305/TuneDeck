"""The package version has a single source: jblpc.__version__."""

import re
import tomllib
from pathlib import Path

import jblpc
import tunedeck_gui
from jblpc import updater

ROOT = Path(__file__).resolve().parent.parent


def test_version_is_single_sourced():
    assert re.fullmatch(r"\d+\.\d+\.\d+", jblpc.__version__)
    assert tunedeck_gui.__version__ == jblpc.__version__
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert "version" not in project
    assert project["dynamic"] == ["version"]


def test_updater_fallback_uses_package_version(monkeypatch):
    def boom(_name):
        raise Exception("not installed")

    monkeypatch.setattr(updater.importlib.metadata, "version", boom)
    assert updater._package_version() == jblpc.__version__
