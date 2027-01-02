"""Architectural purity gate: legacy Streamlit layer and dependencies are permanently retired."""

from pathlib import Path
import re
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[2]


def test_legacy_streamlit_files_and_core_dependencies_removed():
    for retired in ("app.py", "pages", ".streamlit", "src/ui", "src/stages"):
        assert not (ROOT / retired).exists(), f"Retired Streamlit path must not exist: {retired}"

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    core_pkgs = {
        re.split(r"[=<>~!\[;]", dep.strip())[0].strip().lower()
        for dep in pyproject["project"]["dependencies"]
    }
    forbidden = {"streamlit", "streamlit-folium", "folium", "pydeck", "plotly", "pywebview"}
    assert not (core_pkgs & forbidden), f"Retired web dependencies found in pyproject.toml: {core_pkgs & forbidden}"
    assert "pyarrow" in core_pkgs, "pyarrow must remain an explicit core dependency for GeoParquet & GBA engines"


def test_backend_import_and_runtime_do_not_pull_streamlit():
    code = """
import os
import sys
from fastapi.testclient import TestClient

os.environ.pop("UD_SESSION_TOKEN", None)

import desktop.backend.main as m
import desktop.backend.routers.copilot
import desktop.backend.routers.delivery_skills
import desktop.backend.routers.detail_aigc
import desktop.backend.routers.diagnosis
import desktop.backend.routers.site_assets
import desktop.backend.routers.strategy_plan
import desktop.backend.routers.system
from src.utils.runtime_flags import is_demo_mode

app = m.create_app()
assert is_demo_mode() is False, "UD_DESKTOP_MODE=1 must not enable offline demo mode"

client = TestClient(app)
for url in (
    "/api/v1/system/health",
    "/api/v1/system/engines",
    "/api/v1/system/projects",
    "/api/v1/strategy/stage06/state",
    "/api/v1/aigc/stage15/config",
    "/api/v1/delivery/stage12/state",
    "/api/v1/delivery/stage16/skills",
):
    resp = client.get(url)
    assert resp.status_code == 200, f"{url} returned {resp.status_code}: {resp.text}"

st_mods = [k for k in sys.modules if k == "streamlit" or k.startswith("streamlit.")]
assert not st_mods, f"streamlit pulled in by desktop backend: {st_mods[:5]}"
"""
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr or res.stdout
