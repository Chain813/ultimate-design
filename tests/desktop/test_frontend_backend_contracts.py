"""Regression tests for React frontend <-> FastAPI backend payload & response field contracts."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from fastapi.testclient import TestClient

from desktop.backend.main import create_app


def test_stage15_and_stage12_stage13_frontend_contracts(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    monkeypatch.setattr("src.config.paths.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.main.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.detail_aigc.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.delivery_skills.get_writable_output_dir", lambda: tmp_path)

    app = create_app()
    with TestClient(app) as client:
        # 1. Stage 15 depth-preview using frontend's exact payload (`control_mode: "canny"`)
        dp = client.post(
            "/api/v1/aigc/stage15/depth-preview",
            json={"target_plot_id": "1", "control_mode": "canny", "width": 512, "height": 384},
        )
        assert dp.status_code == 200, dp.text
        dp_json = dp.json()
        assert dp_json["preview_url"].endswith(".png")
        assert "canny" in dp_json["preview_url"]
        assert Path(dp_json["output_path"]).exists()

        # 2. Stage 15 polish-prompt using frontend's exact payload (`style_preset`, `raw_prompt`)
        pp = client.post(
            "/api/v1/aigc/stage15/polish-prompt",
            json={
                "target_plot_id": "1",
                "target_plot_name": "测试文化节点",
                "style_preset": "生态海绵绿轴",
                "raw_prompt": "打造滨水生态雨水花园与慢行步道",
                "far": 1.2,
            },
        )
        assert pp.status_code == 200, pp.text
        pp_json = pp.json()
        assert "生态海绵绿轴" in pp_json["strategy_styles"]
        assert pp_json["polished_prompt"]
        assert "打造滨水生态雨水花园" in pp_json["prompt_zh"]

        # 3. Stage 15 render using frontend's exact payload (`style_preset`, `control_mode`)
        rd = client.post(
            "/api/v1/aigc/stage15/render",
            json={
                "target_plot_id": "1",
                "target_plot_name": "测试文化节点",
                "style_preset": "工业遗产文创园",
                "control_mode": "depth",
                "prompt": pp_json["polished_prompt"],
                "negative_prompt": pp_json["negative_prompt"],
                "width": 512,
                "height": 384,
                "seed": 42,
            },
        )
        assert rd.status_code == 200, rd.text
        rd_json = rd.json()
        assert Path(rd_json["output_path"]).exists()
        assert "工业遗产文创园" in rd_json["job"]["name"]

        # 4. Stage 12 export-docx with frontend `chapters` list + verify `output_path` / `docx_path`
        dx = client.post(
            "/api/v1/delivery/stage12/export-docx",
            json={
                "target_plot_id": "1",
                "chapters": [
                    {"title": "第一章 自定义总则", "content": "本章节用于校验前端编辑后的导则内容透传导出。"}
                ],
            },
        )
        assert dx.status_code == 200, dx.text
        dx_json = dx.json()
        assert dx_json["output_path"] == dx_json["docx_path"] == dx_json["file_path"]
        doc = Document(dx_json["output_path"])
        doc_text = "\n".join(p.text for p in doc.paragraphs)
        assert "自定义总则" in doc_text

        # 5. Stage 13 compose-a3 with `code: "dr_051"` -> must resolve DR-051 instead of DR-004
        a3 = client.post(
            "/api/v1/delivery/stage13/compose-a3",
            json={"drawing_type": "dr_051", "code": "dr_051", "target_plot_id": "1"},
        )
        assert a3.status_code == 200, a3.text
        a3_json = a3.json()
        assert a3_json["drawing_number"].upper().replace("_", "-") == "DR-051"
        assert a3_json["a3_url"].endswith(".png")
        assert Path(a3_json["output_path"]).exists()

        # 6. Stage 13 export-dxf -> verify `output_path` & `dxf_path` returned for UI "Open in Explorer"
        dxf = client.post(
            "/api/v1/delivery/stage13/export-dxf",
            json={"target_plot_id": "1", "max_buildings": 60},
        )
        assert dxf.status_code == 200, dxf.text
        dxf_json = dxf.json()
        assert dxf_json["output_path"] == dxf_json["dxf_path"] == dxf_json["file_path"]
        assert Path(dxf_json["dxf_path"]).exists()
