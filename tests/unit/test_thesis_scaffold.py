"""Unit tests for the generic graduation thesis scaffold generator (P7.3)."""

from __future__ import annotations

import json
from pathlib import Path

from docx import Document

from scripts.generate_thesis_scaffold import SUBFOLDERS, generate_thesis_scaffold


def test_generate_thesis_scaffold_creates_clean_files_and_folders(tmp_path: Path):
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    (cfg_dir / "student_info.json").write_text(
        json.dumps(
            {
                "student_name": "王小明",
                "student_id": "20240099",
                "school": "示例建筑大学",
                "major": "城乡规划",
                "advisor": "张教授",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "my_thesis"
    created = generate_thesis_scaffold(
        city="南京市",
        site="老门东历史地段",
        out_dir=out_dir,
        config_dir=cfg_dir,
    )

    for folder in SUBFOLDERS:
        assert (out_dir / folder).is_dir()

    toc_text = created["toc"].read_text(encoding="utf-8")
    assert "南京市老门东历史地段" in toc_text
    assert "王小明" in toc_text
    assert "伪满皇宫" not in toc_text

    readme_text = created["readme"].read_text(encoding="utf-8")
    assert "01_原始数据_GIS与调研" in readme_text

    doc = Document(str(created["docx"]))
    doc_text = "\n".join(p.text for p in doc.paragraphs)
    assert "南京市老门东历史地段" in doc_text
    assert "第一章 绪论与基地概况" in doc_text
    assert "第六章 实施路径与城市设计导则" in doc_text
    assert "伪满皇宫" not in doc_text
    assert doc.tables[0].cell(1, 1).text == "王小明"


def test_generate_thesis_scaffold_falls_back_cleanly_without_student_info(tmp_path: Path):
    empty_cfg = tmp_path / "empty_cfg"
    empty_cfg.mkdir()
    out_dir = tmp_path / "fallback_thesis"

    created = generate_thesis_scaffold(
        city="成都市",
        site="猛追湾文创片区",
        out_dir=out_dir,
        config_dir=empty_cfg,
    )
    toc_text = created["toc"].read_text(encoding="utf-8")
    assert "成都市猛追湾文创片区" in toc_text
    assert "请填写姓名" in toc_text
