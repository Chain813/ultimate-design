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
                "gemini_image_model": "gemini-3-pro-image",
            },
        )
        assert put_res.status_code == 200, put_res.text
        body = put_res.json()
        assert body["image_provider"] == "gemini"
        assert body["has_gemini_key"] is True
        assert body["gemini_api_key_masked"] == "sk-t****9999"
        assert body["gemini_base_url"] == "https://custom-gemini.example.org"
        assert body["gemini_image_model"] == "gemini-3-pro-image"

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
                "model": kwargs.get("model") or "gemini-3-pro-image",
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
                "gemini_model": "gemini-nano-banana-2.1",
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
        assert "Gemini" in top_gal["engine_label"]

        # 4. Verify Stage 10 Before/After accepts the new image URL and returns both alias keys
        ba_res = client.post(
            "/api/v1/aigc/stage10/before-after",
            json={"before_url": up_json["image_url"], "after_url": rd_json["image_url"]},
        )
        assert ba_res.status_code == 200
        ba_json = ba_res.json()
        assert ba_json["after_url"] == rd_json["image_url"]
        assert ba_json["after_image_url"] == rd_json["image_url"]
        assert ba_json["before_image_url"] == up_json["image_url"]


def test_stage15_render_propagates_insufficient_balance_fallback_code(tmp_path: Path, monkeypatch) -> None:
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
        )

    monkeypatch.setattr("src.engines.gemini_image_engine.GeminiImageEngine.generate", _raise_402)

    app = create_app()
    with TestClient(app) as client:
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

        assert job_data.get("status") == "succeeded", job_data
        result_data = job_data.get("result", {})
        assert result_data.get("engine") == "deterministic_concept_synthesis"
        assert result_data.get("fallback_code") == "insufficient_balance"
        assert "余额不足" in str(result_data.get("fallback_reason", ""))

        sidecar_meta = json.loads(out_path.with_suffix(".json").read_text(encoding="utf-8"))
        assert sidecar_meta["fallback_code"] == "insufficient_balance"
        assert "余额不足" in sidecar_meta["fallback_reason"]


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
                "gemini_model": "gemini-3-pro-image",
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
        assert captured["model"] == "gemini-3-pro-image"
        assert captured["verbatim_prompt"] is True
        assert captured["strict_reference"] is False
        assert captured["aspect_ratio"] == "9:16"
        assert captured["image_size"] == "2K"
        assert captured["prompt"] == "雨后黄昏的极简木构美术馆中庭，建筑摄影质感"
