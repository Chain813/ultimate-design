"""Verify application version is synchronized across Python, desktop manifests, and citation metadata."""

import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_versions_are_consistent_across_manifests():
    from src.__version__ import MIN_SHELL_VERSION, __version__

    pyproj = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    electron_pkg = json.loads((ROOT / "desktop/electron/package.json").read_text(encoding="utf-8"))
    electron_lock = json.loads((ROOT / "desktop/electron/package-lock.json").read_text(encoding="utf-8"))
    frontend_pkg = json.loads((ROOT / "desktop/frontend/package.json").read_text(encoding="utf-8"))
    citation_text = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    citation_match = re.search(r'^version:\s*"([^"]+)"', citation_text, flags=re.MULTILINE)

    assert pyproj["project"]["version"] == __version__
    assert electron_pkg["version"] == __version__
    assert electron_lock["version"] == __version__
    assert electron_lock["packages"][""]["version"] == __version__
    assert frontend_pkg["version"] == __version__
    assert citation_match is not None and citation_match.group(1) == __version__
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__) is not None
    assert re.fullmatch(r"\d+\.\d+\.\d+", MIN_SHELL_VERSION) is not None
    assert tuple(int(p) for p in MIN_SHELL_VERSION.split(".")) <= tuple(int(p) for p in __version__.split("."))


def test_release_workflow_enforces_pure_semver_without_hot_suffix():
    workflow_text = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "$SHELL_VERSION-hot." not in workflow_text
    assert '"$SHELL_VERSION"-hot.*' not in workflow_text
    assert 'if [ -z "$BVER" ]; then BVER="$SHELL_VERSION"; fi' in workflow_text
    assert '[[ "$BVER" =~ ^[0-9]+\\.[0-9]+\\.[0-9]+$ ]]' in workflow_text
    assert 'test "$BVER" = "$SHELL_VERSION"' in workflow_text
    assert "MIN_SHELL_VERSION" in workflow_text


def test_desktop_window_title_uses_dynamic_version_without_stale_v73():
    electron_main = (ROOT / "desktop/electron/main.cjs").read_text(encoding="utf-8")
    frontend_html = (ROOT / "desktop/frontend/index.html").read_text(encoding="utf-8")
    assert "UltimateDESIGN v7.3 Studio" not in electron_main
    assert "UltimateDESIGN v7.3 Studio" not in frontend_html
    assert "getStudioWindowTitle" in electron_main
