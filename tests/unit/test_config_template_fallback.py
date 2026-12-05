"""Verify personal config templates exist and loaders fall back safely without personal files."""

import json
from pathlib import Path

import yaml

from src.config import site as site_mod
from src.engines import document_composer as dc

ROOT = Path(__file__).resolve().parents[2]


def test_example_config_templates_exist_and_parse():
    proj_tpl = ROOT / "config" / "project.example.yaml"
    stu_tpl = ROOT / "config" / "student_info.example.json"

    assert proj_tpl.exists()
    assert stu_tpl.exists()

    proj_data = yaml.safe_load(proj_tpl.read_text(encoding="utf-8"))
    stu_data = json.loads(stu_tpl.read_text(encoding="utf-8"))

    assert "site" in proj_data and "project" in proj_data
    for key in ("name", "student_id", "advisor", "college", "major", "date"):
        assert key in stu_data


def test_load_author_info_falls_back_to_example_when_personal_missing(monkeypatch, tmp_path):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "student_info.example.json").write_text(
        json.dumps(
            {
                "name": "模板学生",
                "student_id": "000001",
                "advisor": "示例导师",
                "college": "示例学院",
                "major": "城乡规划",
                "date": "2026年6月",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "src.config.runtime.resolve_path",
        lambda rel: tmp_path / rel,
    )

    info = dc.load_author_info_json()
    assert info.name == "模板学生"
    assert info.student_id == "000001"
    assert info.college == "示例学院"


def test_site_config_falls_back_cleanly_when_project_yaml_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(site_mod, "PROJECT_YAML", tmp_path / "missing_project.yaml")
    assert site_mod._load_project_yaml() == {}
    cfg = site_mod.get_site_config()
    assert isinstance(cfg, dict)
