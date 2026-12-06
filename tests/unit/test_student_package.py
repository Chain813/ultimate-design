"""Tests for scripts/package_skeleton.py --student whitelist exporter."""

from pathlib import Path

import pytest

from scripts import package_skeleton as ps


def _seed_mini_repo(root: Path) -> None:
    files = {
        ".env": "DEEPSEEK_API_KEY=sk-real-secret-value-1234567890\n",
        ".env.example": "DEEPSEEK_API_KEY=YOUR_DEEPSEEK_API_KEY\n",
        ".gitignore": "*.pyc\n",
        "LICENSE": "CC BY-NC 4.0\n",
        "README.md": "# UltimateDESIGN\n",
        "pyproject.toml": '[project]\nname = "ultimatedesign"\n',
        "start.bat": "@echo off\r\n",
        "AUDIT.md": "internal audit\n",
        ".github/workflows/ci.yml": "name: CI\n",
        "config/config.yaml": "engines: {}\n",
        "config/project.example.yaml": "project: {}\n",
        "config/project.yaml": "author:\n  name: Private\n",
        "config/student_info.example.json": '{"name": "示例"}\n',
        "config/student_info.json": '{"name": "真实姓名"}\n',
        "config/author.json": '{"name": "Private", "id": "999"}\n',
        "src/__version__.py": '__version__ = "7.1.0"\n',
        "desktop/backend/main.py": "# backend\n",
        "desktop/frontend/src/App.tsx": "export default function App() { return null; }\n",
        "desktop/frontend/node_modules/pkg/index.js": "// huge\n",
        "desktop/electron/bundled/runtime/python/python.exe": "binary",
        "data/gis/Boundary_Scope.geojson": '{"type":"FeatureCollection","features":[]}\n',
        "data/gis/raw/road_network.json": "huge raw\n",
        "data/streetview/001.jpg": "img",
        "data/rag_knowledge.json": "{}\n",
        "data/projects/changchun_default/demo_outputs.json": '{"01_project_info":"demo"}\n',
        "data/projects/changchun_default/cache_geoparquet/boundary.parquet": "pq",
        "data/projects/changchun_default/workspace.duckdb": "db",
        "docs/handover/GETTING_STARTED.md": "# Guide\n",
        "docs/essays/paper.pdf": "pdf",
        "docs/academic/thesis.pdf": "pdf",
        "docs/planning_materials/plan.pdf": "pdf",
        "docs/regulations/reg.pdf": "pdf",
        "static/water.geojson": '{"type":"FeatureCollection","features":[]}\n',
        "static/buildings.geojson": "dup\n",
        "static/building_shadows.geojson": "retired\n",
        "tools/secret_scan.py": "# scanner\n",
        "tools/realesrgan-ncnn-vulkan/realesrgan.exe": "bin",
        "scripts/setup_dev.ps1": "# setup\n",
        "tests/unit/test_ok.py": "def test_ok(): assert True\n",
    }
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")


def test_student_export_keeps_whitelist_and_drops_private_assets(tmp_path):
    src = tmp_path / "src_repo"
    out = tmp_path / "urban-planning-system"
    _seed_mini_repo(src)

    report = ps.export_student_repo(src, out, run_secret_gate=True)

    # Must keep
    for must_keep in (
        ".github/workflows/ci.yml",
        "LICENSE",
        "README.md",
        "start.bat",
        ".env.example",
        "config/config.yaml",
        "config/project.example.yaml",
        "config/student_info.example.json",
        "src/__version__.py",
        "desktop/backend/main.py",
        "desktop/frontend/src/App.tsx",
        "data/gis/Boundary_Scope.geojson",
        "data/rag_knowledge.json",
        "data/projects/changchun_default/demo_outputs.json",
        "data/projects/changchun_default/cache_geoparquet/boundary.parquet",
        "docs/handover/GETTING_STARTED.md",
        "static/water.geojson",
        "scripts/setup_dev.ps1",
        "tests/unit/test_ok.py",
    ):
        assert (out / must_keep).exists(), f"Missing expected student file: {must_keep}"

    # Must drop
    for must_drop in (
        ".env",
        "AUDIT.md",
        "config/project.yaml",
        "config/student_info.json",
        "config/author.json",
        "desktop/frontend/node_modules/pkg/index.js",
        "desktop/electron/bundled/runtime/python/python.exe",
        "data/gis/raw/road_network.json",
        "data/streetview/001.jpg",
        "data/projects/changchun_default/workspace.duckdb",
        "docs/essays/paper.pdf",
        "docs/academic/thesis.pdf",
        "docs/planning_materials/plan.pdf",
        "docs/regulations/reg.pdf",
        "static/buildings.geojson",
        "static/building_shadows.geojson",
        "tools/realesrgan-ncnn-vulkan/realesrgan.exe",
    ):
        assert not (out / must_drop).exists(), f"Leaked forbidden file: {must_drop}"

    assert report["file_count"] >= 19
    assert report["total_mb"] < 1.0


def test_student_export_gate_rejects_leaked_secret_in_source(tmp_path):
    src = tmp_path / "src_repo"
    out = tmp_path / "out_repo"
    _seed_mini_repo(src)
    fake_secret = "sk-" + "9" * 24
    (src / "src" / "leak.py").write_text(f'API_KEY = "{fake_secret}"\n', encoding="utf-8")

    with pytest.raises(RuntimeError, match="security gate"):
        ps.export_student_repo(src, out, run_secret_gate=True)
