"""Regression tests for React frontend <-> FastAPI backend payload & response field contracts."""

from __future__ import annotations

from pathlib import Path
import re
import time

from docx import Document
from fastapi.testclient import TestClient
from PIL import Image

from desktop.backend.main import create_app
from src.engines.gemini_image_engine import GeminiImageResult


def test_stage15_and_stage12_stage13_frontend_contracts(tmp_path: Path, monkeypatch):
    from src.workflow import stage_data_bus

    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test_contract_gemini_key")
    monkeypatch.setattr("src.config.paths.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.main.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.detail_aigc.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.delivery_skills.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "src.engines.gemini_image_engine.GeminiImageEngine.generate",
        lambda self, prompt, **kwargs: GeminiImageResult(
            image=Image.new("RGB", (128, 96), (90, 120, 150)),
            model=self.model,
            interaction_id="inter_contract_1",
            generation_mode=kwargs.get("generation_mode", "gis_guided"),
            aspect_ratio=kwargs.get("aspect_ratio", "16:9"),
            image_size=kwargs.get("image_size", "1K"),
        ),
    )

    app = create_app()
    with TestClient(app) as client:
        # 1. Stage 15 depth-preview using frontend's exact payload (`control_mode: "canny"`)
        dp = client.post(
            "/api/v1/aigc/stage15/depth-preview",
            json={"target_plot_id": "1", "control_mode": "canny", "width": 512, "height": 384},
        )
        assert dp.status_code == 200, dp.text
        dp_json = dp.json()
        assert dp_json["project_id"] == "changchun_default"
        assert str(dp_json["plot_id"]) == "1" and dp_json["plot_name"]
        # Pin an in-memory demo lock to the actual preview without updating the saved lock.
        parcel = {"plot_id": dp_json["plot_id"], "name": dp_json["plot_name"]}
        bus = {"04_target_plot": parcel}
        monkeypatch.setattr(stage_data_bus, "_bus", lambda: bus)
        monkeypatch.setattr(stage_data_bus, "set_state", lambda key, value: value)
        monkeypatch.setattr(stage_data_bus, "_save_cache_to_disk", lambda *args: None)
        owner = {"project_id": dp_json["project_id"], "target_plot_id": str(dp_json["plot_id"])}
        assert dp_json["preview_url"].endswith(".png")
        assert dp_json["control_mode"] == dp_json["mode"] == "canny"
        assert re.fullmatch(r"/output/aigc/previews/cn_[0-9a-f]{32}\.png", dp_json["preview_url"])
        preview = Path(dp_json["output_path"])
        assert preview.is_file() and preview.name == dp_json["preview_url"].rsplit("/", 1)[-1]
        with Image.open(preview) as image:
            assert image.format == "PNG" and image.size == (512, 384)
            image.verify()

        # 2. Stage 15 polish-prompt using frontend's exact payload (`style_preset`, `raw_prompt`)
        pp = client.post(
            "/api/v1/aigc/stage15/polish-prompt",
            json={
                **owner,
                "target_plot_name": dp_json["plot_name"],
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
                **owner,
                "target_plot_name": dp_json["plot_name"],
                "style_preset": "工业遗产文创园",
                "base_plot_id": owner["target_plot_id"],
                "control_mode": "depth",
                "base_image_path": dp_json["output_path"],
                "prompt": pp_json["polished_prompt"],
                "negative_prompt": pp_json["negative_prompt"],
                "width": 512,
                "height": 384,
                "seed": 42,
            },
        )
        assert rd.status_code == 200, rd.text
        rd_json = rd.json()
        job_id = rd_json["job_id"]
        deadline = time.time() + 15.0
        job_status = ""
        last_job = None
        while time.time() < deadline:
            jobs = client.get("/api/v1/system/jobs").json().get("jobs", [])
            matched = next((j for j in jobs if j.get("job_id") == job_id or j.get("id") == job_id), None)
            last_job = matched
            if matched and matched.get("status") in ("succeeded", "failed"):
                job_status = matched["status"]
                break
            time.sleep(0.05)
        assert job_status == "succeeded", last_job
        assert Path(rd_json["output_path"]).exists()
        assert "工业遗产文创园" in rd_json["job"]["name"]

        # 4. Stage 12 export-docx with frontend `chapters` list + verify `output_path` / `docx_path`
        dx = client.post(
            "/api/v1/delivery/stage12/export-docx",
            json={
                **owner,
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
            json={"drawing_type": "dr_051", "code": "dr_051", **owner},
        )
        assert a3.status_code == 200, a3.text
        a3_json = a3.json()
        assert a3_json["drawing_number"].upper().replace("_", "-") == "DR-051"
        assert a3_json["a3_url"].endswith(".png")
        assert Path(a3_json["output_path"]).exists()

        # 6. Stage 13 export-dxf -> verify `output_path` & `dxf_path` returned for UI "Open in Explorer"
        dxf = client.post(
            "/api/v1/delivery/stage13/export-dxf",
            json={**owner, "max_buildings": 60},
        )
        assert dxf.status_code == 200, dxf.text
        dxf_json = dxf.json()
        assert dxf_json["output_path"] == dxf_json["dxf_path"] == dxf_json["file_path"]
        assert Path(dxf_json["dxf_path"]).exists()
