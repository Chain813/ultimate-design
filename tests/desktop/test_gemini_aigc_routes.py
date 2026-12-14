"""Integration tests for Gemini image settings, connectivity test, upload, and Stage 15 rendering."""

from __future__ import annotations

import base64
from io import BytesIO
import json
from pathlib import Path
import time

from fastapi.testclient import TestClient
from PIL import Image

from desktop.backend.main import create_app
from src.config import user_settings
from src.engines.gemini_image_engine import GeminiImageError, GeminiImageResult


def _isolate_gemini_env(monkeypatch) -> None:
    """Ensure Gemini env vars start unset and are restored/removed after test teardown."""
    for key in ("GEMINI_API_KEY", "GEMINI_API_BASE_URL", "GEMINI_IMAGE_MODEL", "IMAGE_PROVIDER"):
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key, raising=False)


def _png_data_url(color: tuple[int, int, int] = (120, 90, 60), size: tuple[int, int] = (120, 90)) -> str:
    img = Image.new("RGB", size, color)
    buf = BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def test_system_settings_mask_and_test_image_endpoint(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    _isolate_gemini_env(monkeypatch)
    cfg_dir = tmp_path / ".ultimatedesign"
    monkeypatch.setattr(user_settings, "SETTINGS_DIR", cfg_dir)
    monkeypatch.setattr(user_settings, "SETTINGS_FILE", cfg_dir / "config.json")

    app = create_app()
    with TestClient(app) as client:
        put_res = client.put(
            "/api/v1/system/settings",
            json={
                "image_provider": "gemini",
                "gemini_api_key": "sk-test-gemini-9999",
                "gemini_base_url": "https://custom-gemini.example.org",
                "gemini_image_model": "gemini-3.1-flash-lite-image",
            },
        )
        assert put_res.status_code == 200, put_res.text
        body = put_res.json()
        assert body["image_provider"] == "gemini"
        assert body["has_gemini_key"] is True
        assert body["gemini_api_key_masked"] == "sk-t****9999"
        assert body["gemini_base_url"] == "https://custom-gemini.example.org"
        assert body["gemini_image_model"] == "gemini-3.1-flash-lite-image"

        # Updating other fields without resending gemini_api_key must keep existing secret
        put_res_2 = client.put(
            "/api/v1/system/settings",
            json={"student_name": "李同学", "gemini_api_key": "sk-t****9999"},
        )
        assert put_res_2.status_code == 200
        assert put_res_2.json()["has_gemini_key"] is True
        assert put_res_2.json()["gemini_api_key_masked"] == "sk-t****9999"

        # Simulate restart where .env injects default official URL into os.environ
        monkeypatch.setenv("GEMINI_API_BASE_URL", user_settings.DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
        get_res = client.get("/api/v1/system/settings")
        assert get_res.status_code == 200
        assert get_res.json()["gemini_base_url"] == "https://custom-gemini.example.org"

        hud = client.get("/api/v1/system/engines").json()
        assert hud["image_provider"] == "gemini"
        assert hud["gemini_image_configured"] is True
        assert hud["image"]["gemini_base_url"] == "https://custom-gemini.example.org"

        captured_probe: dict = {}

        def _fake_probe(**kwargs):
            captured_probe.update(kwargs)
            return {
                "status": "ok",
                "ok": True,
                "reachable": True,
                "provider": "gemini",
                "model": kwargs.get("model") or "gemini-3.1-flash-lite-image",
                "latency_ms": 88,
                "message": "连接成功",
            }

        monkeypatch.setattr("desktop.backend.routers.system.probe_gemini_image_connection", _fake_probe)
        probe_res = client.post("/api/v1/system/settings/test-image", json={})
        assert probe_res.status_code == 200, probe_res.text
        assert probe_res.json()["ok"] is True
        assert captured_probe["base_url"] == "https://custom-gemini.example.org"


def test_stage15_upload_reference_and_gemini_render_pipeline(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    from tests.desktop.test_before_after_ownership import comparison_workspace
    from src.workflow.stage_data_bus import save_stage_output

    comparison_workspace(tmp_path, monkeypatch)
    _isolate_gemini_env(monkeypatch)
    cfg_dir = tmp_path / ".ultimatedesign"
    monkeypatch.setattr(user_settings, "SETTINGS_DIR", cfg_dir)
    monkeypatch.setattr(user_settings, "SETTINGS_FILE", cfg_dir / "config.json")
    monkeypatch.setenv("GEMINI_API_KEY", "test_live_gemini_key_1234")

    monkeypatch.setattr("src.config.paths.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.main.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.detail_aigc.get_writable_output_dir", lambda: tmp_path)

    captured_call: dict = {}

    def _fake_generate(self, prompt: str, **kwargs):
        captured_call["prompt"] = prompt
        captured_call.update(kwargs)
        return GeminiImageResult(
            image=Image.new("RGB", (192, 108), (34, 197, 94)),
            model=self.model,
            interaction_id="inter_test_stage15",
            generation_mode=kwargs.get("generation_mode", "gis_guided"),
            aspect_ratio=kwargs.get("aspect_ratio", "16:9"),
            image_size=kwargs.get("image_size", "1K"),
            latency_ms=210,
            notes="ok",
            metadata={"charged_yuan": "0.3100", "balance_yuan": "9.6900"},
        )

    monkeypatch.setattr("src.engines.gemini_image_engine.GeminiImageEngine.generate", _fake_generate)

    app = create_app()
    with TestClient(app) as client:
        # 1. Upload streetview reference photo
        up_res = client.post(
            "/api/v1/aigc/stage15/upload-reference",
            json={
                "project_id": "changchun_default",
                "filename": "street_before.png",
                "data_base64": _png_data_url((100, 110, 120), (240, 160)),
            },
        )
        assert up_res.status_code == 200, up_res.text
        up_json = up_res.json()
        assert Path(up_json["file_path"]).exists()
        assert up_json["image_url"].startswith("/output/aigc/uploads/")

        # 2. Dispatch Stage 15 render with photo_guided Gemini
        rd_res = client.post(
            "/api/v1/aigc/stage15/render",
            json={
                "target_plot_name": "测试历史街坊",
                "style_preset": "历史街区修缮",
                "provider": "gemini",
                "generation_mode": "photo_guided",
                "gemini_model": "gemini-nano-banana-3",
                "aspect_ratio": "16:9",
                "image_size": "2K",
                "base_image_path": up_json["file_path"],
                "prompt": "保留青砖灰瓦立面，首层改造为社区书店与林荫外摆",
            },
        )
        assert rd_res.status_code == 200, rd_res.text
        rd_json = rd_res.json()
        job_id = rd_json["job_id"]
        out_path = Path(rd_json["output_path"])

        # Wait briefly for background worker to finish
        deadline = time.time() + 5.0
        job_data = {}
        while time.time() < deadline:
            jobs = client.get("/api/v1/system/jobs").json().get("jobs", [])
            matched = next((j for j in jobs if j.get("job_id") == job_id or j.get("id") == job_id), None)
            if matched and matched.get("status") in ("succeeded", "failed"):
                job_data = matched
                break
            time.sleep(0.05)

        assert job_data.get("status") == "succeeded", job_data
        result_data = job_data.get("result", {})
        assert result_data.get("engine") == "gemini"
        assert result_data.get("charged_yuan") == "0.3100"
        assert result_data.get("balance_yuan") == "9.6900"
        assert captured_call["generation_mode"] == "photo_guided"
        assert captured_call["aspect_ratio"] == "16:9"
        assert captured_call["image_size"] == "2K"
        assert Path(captured_call["reference_image"]) == Path(up_json["file_path"])

        sidecar_meta = json.loads(out_path.with_suffix(".json").read_text(encoding="utf-8"))
        assert sidecar_meta["charged_yuan"] == "0.3100"
        assert sidecar_meta["balance_yuan"] == "9.6900"

        with Image.open(out_path) as saved_im:
            assert saved_im.size == (192, 108)

        # 3. Verify Stage 15 config reports provider status and gallery metadata
        cfg_res = client.get("/api/v1/aigc/stage15/config")
        assert cfg_res.status_code == 200
        cfg_json = cfg_res.json()
        assert cfg_json["image_provider_status"]["gemini_configured"] is True
        assert len(cfg_json["gallery"]) >= 1
        top_gal = cfg_json["gallery"][0]
        assert top_gal["image_url"].startswith("/output/aigc/")
        assert top_gal["engine_label"] == "Nano Banana 3"

        # 4. Only an explicitly locked parcel can receive the generated and uploaded photos.
        save_stage_output("04", "target_plot", {"plot_id": "P1", "name": "North"})
        ba_res = client.post(
            "/api/v1/aigc/stage10/before-after",
            json={"project_id": "changchun_default", "plot_id": "P1", "plot_name": "North",
                  "before_url": up_json["image_url"], "after_url": rd_json["image_url"]},
        )
        assert ba_res.status_code == 200
        ba_json = ba_res.json()
        assert ba_json["after_url"] == rd_json["image_url"]
        assert ba_json["after_image_url"] == rd_json["image_url"]
        assert ba_json["before_image_url"] == up_json["image_url"]


def test_stage15_render_fails_honestly_on_402_without_offline_fallback(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    _isolate_gemini_env(monkeypatch)
    cfg_dir = tmp_path / ".ultimatedesign"
    monkeypatch.setattr(user_settings, "SETTINGS_DIR", cfg_dir)
    monkeypatch.setattr(user_settings, "SETTINGS_FILE", cfg_dir / "config.json")
    monkeypatch.setenv("GEMINI_API_KEY", "test_live_gemini_key_402")

    monkeypatch.setattr("src.config.paths.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.main.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.detail_aigc.get_writable_output_dir", lambda: tmp_path)

    def _raise_402(self, prompt: str, **kwargs):
        raise GeminiImageError(
            "账户余额不足（当前 ¥0.12，本次预冻结需 ¥0.45）",
            status_code=402,
            code="insufficient_balance",
            details={"required_prehold_yuan": "0.45", "balance_yuan": "0.12"},
        )

    monkeypatch.setattr("src.engines.gemini_image_engine.GeminiImageEngine.generate", _raise_402)

    app = create_app()
    with TestClient(app) as client:
        # Offline provider is permanently rejected with HTTP 400
        off_res = client.post(
            "/api/v1/aigc/stage15/render",
            json={"provider": "offline", "prompt": "禁止离线概念合成"},
        )
        assert off_res.status_code == 400

        rd_res = client.post(
            "/api/v1/aigc/stage15/render",
            json={
                "target_plot_name": "测试历史街坊",
                "style_preset": "历史街区修缮",
                "provider": "gemini",
                "generation_mode": "text_only",
                "prompt": "历史街区微更新测试",
            },
        )
        assert rd_res.status_code == 200, rd_res.text
        rd_json = rd_res.json()
        job_id = rd_json["job_id"]
        out_path = Path(rd_json["output_path"])

        deadline = time.time() + 5.0
        job_data = {}
        while time.time() < deadline:
            jobs = client.get("/api/v1/system/jobs").json().get("jobs", [])
            matched = next((j for j in jobs if j.get("job_id") == job_id or j.get("id") == job_id), None)
            if matched and matched.get("status") in ("succeeded", "failed"):
                job_data = matched
                break
            time.sleep(0.05)

        assert job_data.get("status") == "failed", job_data
        assert job_data.get("error_status") == 402
        assert job_data.get("error_code") == "insufficient_balance"
        assert "余额不足" in str(job_data.get("error", ""))
        assert not out_path.exists(), "Must NEVER generate a fake offline PNG on 402!"
        assert not out_path.with_suffix(".json").exists()


def test_stage15_render_forwards_verbatim_and_flexible_reference_options(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    _isolate_gemini_env(monkeypatch)
    cfg_dir = tmp_path / ".ultimatedesign"
    monkeypatch.setattr(user_settings, "SETTINGS_DIR", cfg_dir)
    monkeypatch.setattr(user_settings, "SETTINGS_FILE", cfg_dir / "config.json")
    monkeypatch.setenv("GEMINI_API_KEY", "test_live_gemini_key_custom")

    monkeypatch.setattr("src.config.paths.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.main.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.detail_aigc.get_writable_output_dir", lambda: tmp_path)

    captured: dict = {}

    def _fake_generate(self, prompt: str, **kwargs):
        captured["model"] = self.model
        captured["prompt"] = prompt
        captured.update(kwargs)
        return GeminiImageResult(
            image=Image.new("RGB", (108, 192), (50, 90, 140)),
            model=self.model,
            interaction_id="inter_custom_916",
            generation_mode=kwargs.get("generation_mode", "text_only"),
            aspect_ratio=kwargs.get("aspect_ratio", "9:16"),
            image_size=kwargs.get("image_size", "2K"),
        )

    monkeypatch.setattr("src.engines.gemini_image_engine.GeminiImageEngine.generate", _fake_generate)

    app = create_app()
    with TestClient(app) as client:
        rd_res = client.post(
            "/api/v1/aigc/stage15/render",
            json={
                "provider": "gemini",
                "generation_mode": "text_only",
                "verbatim_prompt": True,
                "strict_reference": False,
                "gemini_model": "gemini-nano-banana-3",
                "aspect_ratio": "9:16",
                "image_size": "2K",
                "prompt": "雨后黄昏的极简木构美术馆中庭，建筑摄影质感",
            },
        )
        assert rd_res.status_code == 200, rd_res.text
        job_id = rd_res.json()["job_id"]

        deadline = time.time() + 5.0
        job_data = {}
        while time.time() < deadline:
            jobs = client.get("/api/v1/system/jobs").json().get("jobs", [])
            matched = next((j for j in jobs if j.get("job_id") == job_id or j.get("id") == job_id), None)
            if matched and matched.get("status") in ("succeeded", "failed"):
                job_data = matched
                break
            time.sleep(0.05)

        assert job_data.get("status") == "succeeded", job_data
        assert captured["model"] == "gemini-nano-banana-3"
        assert captured["verbatim_prompt"] is True
        assert captured["strict_reference"] is False
        assert captured["aspect_ratio"] == "9:16"
        assert captured["image_size"] == "2K"
        assert captured["prompt"] == "雨后黄昏的极简木构美术馆中庭，建筑摄影质感"


def test_cross_origin_gemini_host_change_does_not_leak_old_key(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    _isolate_gemini_env(monkeypatch)
    cfg_dir = tmp_path / ".ultimatedesign"
    monkeypatch.setattr(user_settings, "SETTINGS_DIR", cfg_dir)
    monkeypatch.setattr(user_settings, "SETTINGS_FILE", cfg_dir / "config.json")

    probe_called = False

    def _forbid_probe(**kwargs):
        nonlocal probe_called
        probe_called = True
        return {"status": "ok", "ok": True}

    monkeypatch.setattr("desktop.backend.routers.system.probe_gemini_image_connection", _forbid_probe)

    app = create_app()
    with TestClient(app) as client:
        # 1. Save key bound to host A
        r1 = client.put(
            "/api/v1/system/settings",
            json={
                "gemini_api_key": "ud_live_placeholder_host_a",
                "gemini_base_url": "https://host-a.example.org",
            },
        )
        assert r1.status_code == 200
        assert r1.json()["has_gemini_key"] is True

        # 2. Probing host B without supplying a new key MUST refuse without calling probe
        r_probe = client.post(
            "/api/v1/system/settings/test-image",
            json={"gemini_base_url": "https://host-b.example.org", "gemini_api_key": ""},
        )
        assert r_probe.status_code == 200
        assert r_probe.json()["ok"] is False
        assert probe_called is False

        # 3. Saving host B without supplying a new key MUST clear stored key (never pair old key with new host)
        r2 = client.put(
            "/api/v1/system/settings",
            json={"gemini_base_url": "https://host-b.example.org"},
        )
        assert r2.status_code == 200
        assert r2.json()["gemini_base_url"] == "https://host-b.example.org"
        assert r2.json()["has_gemini_key"] is False


def test_deliverable_filename_path_traversal_and_stage15_missing_refs_rejected(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    _isolate_gemini_env(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "test_live_gemini_key_refs")
    monkeypatch.setattr("src.config.paths.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.main.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.delivery_skills.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.detail_aigc.get_writable_output_dir", lambda: tmp_path)

    app = create_app()
    with TestClient(app) as client:
        # Path traversal rejected on DXF & Stage 12 Word export
        for endpoint, bad_name in [
            ("/api/v1/delivery/stage13/export-dxf", "../escape.dxf"),
            ("/api/v1/delivery/stage12/export-docx", "..\\escape.docx"),
        ]:
            resp = client.post(endpoint, json={"filename": bad_name})
            assert resp.status_code == 400, f"{endpoint} accepted {bad_name}: {resp.text}"

        # Missing refine source rejected (no silent fallback to normal render)
        r_ref = client.post(
            "/api/v1/aigc/stage15/render",
            json={
                "provider": "gemini",
                "generation_mode": "gis_guided",
                "refine_source_path": str(tmp_path / "does_not_exist.png"),
                "prompt": "把树换成银杏",
            },
        )
        assert r_ref.status_code == 400, r_ref.text

        # photo_guided with no existing image rejected (no silent text_only downgrade)
        r_photo = client.post(
            "/api/v1/aigc/stage15/render",
            json={
                "provider": "gemini",
                "generation_mode": "photo_guided",
                "reference_image_paths": [],
                "prompt": "测试无图",
            },
        )
        assert r_photo.status_code == 400, r_photo.text


def test_stage07_08_10_12_schema_contracts() -> None:
    from desktop.backend.routers.delivery_skills import Stage12StreamRequest
    from desktop.backend.routers.detail_aigc import Stage10StreamRequest
    from desktop.backend.routers.strategy_plan import (
        LanduseSandboxRequest,
        Stage07MatrixUpdateRequest,
        Stage07NegotiateRequest,
    )

    neg = Stage07NegotiateRequest(weights={"government": 40, "resident": 35, "developer": 25})
    assert neg.weights.resolved() == (40.0, 35.0, 25.0)

    mat = Stage07MatrixUpdateRequest(strategy_matrix=[{"problem": "缺绿地", "goal": "补口袋公园"}])
    assert isinstance(mat.strategy_matrix, list)

    sb = LanduseSandboxRequest(
        commercial_pct=25,
        residential_pct=35,
        green_pct=20,
        public_pct=12,
        culture_pct=8,
        target_far=1.35,
    )
    assert sb.commercial_pct == 25 and sb.residential_pct == 35 and sb.culture_pct == 8

    s10 = Stage10StreamRequest(topic="personas")
    assert s10.topic == "personas"

    s12 = Stage12StreamRequest(chapter_id="2", target_plot_id="1", target_plot_name="农贸水产市场")
    assert s12.target_plot_id == "1" and s12.target_plot_name == "农贸水产市场"


def test_stage15_depth_preview_duckdb_white_model_plan_and_bbox(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    monkeypatch.setattr("src.config.paths.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.main.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.detail_aigc.get_writable_output_dir", lambda: tmp_path)

    app = create_app()
    with TestClient(app) as client:
        ctx = client.get("/api/v1/aigc/stage15/plan-context").json()
        assert ctx["total_buildings"] > 0 and ctx["plots"]
        assert Path(ctx["file_path"]).exists()

        counts = {}
        for mode in ("white_model", "plan_white", "canny"):
            r = client.post("/api/v1/aigc/stage15/depth-preview", json={"mode": mode, "scope": "all"})
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["bldg_count"] > 100
            with Image.open(body["file_path"]) as im:
                assert len(set(im.convert("L").resize((64, 48)).getdata())) > 5
            counts[mode] = body["bldg_count"]

        plot = ctx["plots"][0]
        rp = client.post(
            "/api/v1/aigc/stage15/depth-preview",
            json={"mode": "white_model", "scope": "plot", "plot_name": plot["name"]},
        )
        assert rp.json()["selected_plot_name"] == plot["name"]
        assert 0 < rp.json()["bldg_count"] < counts["white_model"]

        bb = plot["bbox"]
        rb = client.post(
            "/api/v1/aigc/stage15/depth-preview",
            json={"mode": "plan_white", "scope": "bbox", "bbox": bb},
        )
        assert rb.status_code == 200 and rb.json()["scope"] == "bbox"
        assert rb.json()["focused_bldg_count"] > 0
