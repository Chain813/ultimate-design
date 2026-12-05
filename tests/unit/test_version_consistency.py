"""Verify application version is synchronized across Python and desktop manifests."""

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_versions_are_consistent_across_manifests():
    from src.__version__ import __version__

    pyproj = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    electron_pkg = json.loads((ROOT / "desktop/electron/package.json").read_text(encoding="utf-8"))
    frontend_pkg = json.loads((ROOT / "desktop/frontend/package.json").read_text(encoding="utf-8"))

    assert pyproj["project"]["version"] == __version__
    assert electron_pkg["version"] == __version__
    assert frontend_pkg["version"] == __version__
