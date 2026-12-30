"""Comprehensive tests for Nano Banana 3 Image Studio, Omni 1.2 Flash Video, and Real-Time Translation."""

from __future__ import annotations

import base64
from io import BytesIO
import json
from pathlib import Path
import time
from types import SimpleNamespace
from typing import Any

import pytest

from fastapi.testclient import TestClient
from PIL import Image

from desktop.backend.main import create_app
from src.config import user_settings
from src.engines.gemini_image_engine import (
    GeminiImageEngine,
    GeminiImageError,
    _extract_outputs_from_response,
    estimate_gemini_image_cost,
)
from src.engines.gemini_video_engine import (
    GeminiVideoEngine,
    GeminiVideoError,
    estimate_omni_video_cost,
)
from src.engines.prompt_translator import needs_english_translation, translate_prompt_to_english


def _png_bytes(size: tuple[int, int] = (64, 48), mode: str = "RGB", color: Any = (40, 120, 200)) -> bytes:
    img = Image.new(mode, size, color)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


class _FakeResp:
    def __init__(
        self,
        status_code: int = 200,
        json_data: dict[str, Any] | None = None,
        content: bytes = b"",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._json = json_data
        self.content = content or (json.dumps(json_data).encode("utf-8") if json_data is not None else b"")
        self.text = self.content.decode("utf-8", errors="replace")
        self.headers = headers or {}

    def json(self) -> Any:
        if self._json is None:
            raise ValueError("not json")
        return self._json

    def iter_content(self, chunk_size: int = 65536):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _wait_job(client: TestClient, job_id: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    deadline = time.time() + 8.0
    while time.time() < deadline:
        res = client.get(f"/api/v1/system/jobs/{job_id}", headers=headers or {})
        if res.status_code == 200:
            data = res.json()
            if data.get("status") in ("succeeded", "failed", "cancelled"):
                return data
        time.sleep(0.05)
    raise AssertionError(f"Job {job_id} did not finish in time")


def _setup_isolated_env(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    for k in ("GEMINI_API_KEY", "GEMINI_API_BASE_URL", "GEMINI_IMAGE_MODEL", "DEEPSEEK_API_KEY", "LLM_API_URL"):
        monkeypatch.delenv(k, raising=False)
    cfg_dir = tmp_path / ".ultimatedesign"
    monkeypatch.setattr(user_settings, "SETTINGS_DIR", cfg_dir)
    monkeypatch.setattr(user_settings, "SETTINGS_FILE", cfg_dir / "config.json")
    monkeypatch.setattr("src.config.paths.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.main.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.nano_banana.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.detail_aigc.get_writable_output_dir", lambda: tmp_path)
    from desktop.backend.routers import nano_banana as nb_router

    nb_router._clear_relay_pricing_cache()

    # Keep the app lifespan and the stage bus away from the user's workspace, including on reload.
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("src.core.spatial_engine_v2.get_writable_projects_dir", lambda: tmp_path / "projects")
    monkeypatch.setattr("src.workflow.stage_data_bus.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("src.core.runtime_adapter._PROJECT_STATES", {})
    monkeypatch.setattr("src.core.runtime_adapter._ACTIVE_PROJECT_ID", "changchun_default")
    plots = [{"plot_id": "P1", "name": "North"}, {"plot_id": "P2", "name": "South"}]
    stored = {}

    def save(stage, key, payload, project):
        stored.setdefault(project, {})[f"{stage}_{key}"] = payload

    engine = SimpleNamespace(
        get_active_project=lambda: {"project_id": "changchun_default"},
        build_fused_plots_table=lambda project_id: plots,
        save_stage_bus_item=save,
        load_stage_bus_flat=lambda project_id: dict(stored.get(project_id, {})),
    )
    monkeypatch.setattr("src.core.spatial_engine_v2.get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr("src.engines.site_diagnostic_engine.get_plot_diagnostics", lambda: plots)
    monkeypatch.setattr("src.engines.site_diagnostic_engine.get_site_config", lambda: {})


def test_pricing_estimators_match_official_dec_2026_rates() -> None:
    c_1k = estimate_gemini_image_cost("gemini-nano-banana-3", "1K")
    c_8k = estimate_gemini_image_cost("gemini-nano-banana-3", "8K")
    c_layers = estimate_gemini_image_cost("gemini-nano-banana-3", "2K", mode="layer_decompose", expected_layers=4)
    c_lite = estimate_gemini_image_cost("gemini-3.1-flash-lite-image", "1K")
    assert c_1k["usd"] == 0.0336
    assert c_8k["usd"] == 0.3402
    assert c_layers["usd"] == round(0.0504 * 4, 4)
    assert c_lite["usd"] == 0.0336

    v_360 = estimate_omni_video_cost("360p", 5)
    v_720 = estimate_omni_video_cost("720p", 10)
    v_4k = estimate_omni_video_cost("4k", 5)
    assert 0.11 <= v_360["usd"] <= 0.12
    assert 0.69 <= v_720["usd"] <= 0.70
    assert 1.04 <= v_4k["usd"] <= 1.05


def test_nb3_wire_rules_inpaint_upscale_svg_decompose_transparent(tmp_path: Path, monkeypatch) -> None:
    captured_payloads: list[dict[str, Any]] = []

    rgba_png = _png_bytes((120, 80), mode="RGBA", color=(20, 180, 90, 128))
    opaque_png = _png_bytes((120, 80), mode="RGB", color=(100, 120, 140))
    svg_text = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><g id="bg"><rect width="100" height="100"/></g></svg>'

    def _fake_post(url: str, headers: dict, json: dict, timeout: float):
        captured_payloads.append(json)
        task = ((json.get("generation_config") or {}).get("image_config") or {}).get("task")
        if task == "svg_layering":
            return _FakeResp(
                json_data={
                    "id": "inter_svg_1",
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [
                                {"type": "image", "mime_type": "image/svg+xml", "data": _b64(svg_text.encode("utf-8"))},
                                {"type": "image", "mime_type": "image/png", "data": _b64(opaque_png)},
                            ],
                        }
                    ],
                }
            )
        if json.get("response_format", {}).get("background") == "auto":
            return _FakeResp(
                json_data={
                    "id": "inter_layers_1",
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [
                                {"type": "image", "mime_type": "image/png", "data": _b64(opaque_png)},
                                {"type": "image", "mime_type": "image/png", "data": _b64(rgba_png)},
                                {"type": "image", "mime_type": "image/png", "data": _b64(rgba_png)},
                            ],
                        }
                    ],
                }
            )
        return _FakeResp(
            json_data={
                "id": "inter_std_1",
                "steps": [
                    {
                        "type": "google_search_result",
                        "results": [
                            {"title": "ArchDaily", "url": "https://www.archdaily.com/test"},
                            {"title": "XSS", "url": "javascript:alert(1)"},
                        ],
                    },
                    {
                        "type": "model_output",
                        "content": [{"type": "image", "mime_type": "image/png", "data": _b64(rgba_png)}],
                    },
                ],
            }
        )

    monkeypatch.setattr("src.engines.gemini_image_engine.requests.post", _fake_post)

    engine = GeminiImageEngine(api_key="sk-test-nb3", model="gemini-nano-banana-3")

    # 1. Hard Mask Inpaint: annotations + matching mask dimensions
    base_img = Image.new("RGB", (200, 120), (50, 60, 70))
    mask_img = Image.new("RGBA", (100, 60), (255, 0, 0, 255))  # intentionally different size -> must align
    res_inpaint = engine.generate(
        "Replace sky with golden sunset",
        reference_image=base_img,
        mask_image=mask_img,
        studio_mode="inpaint",
        image_size="2K",
    )
    p_inpaint = captured_payloads[-1]
    assert p_inpaint["response_modalities"] == ["text", "image"]
    assert p_inpaint["input"][0]["annotations"] == [{"type": "image_metadata", "reference_type": "base_image"}]
    assert p_inpaint["input"][1]["annotations"] == [{"type": "image_metadata", "reference_type": "mask"}]
    decoded_mask = Image.open(BytesIO(base64.b64decode(p_inpaint["input"][1]["data"])))
    assert decoded_mask.size == (200, 120)
    assert res_inpaint.interaction_id == "inter_std_1"

    # 2. Direct Upscale: image-only input (no text), omit aspect_ratio, reject 8K on 1K input
    try:
        engine.generate("ignored", reference_image=Image.new("RGB", (1024, 576)), studio_mode="upscale", image_size="8K")
        raise AssertionError("Expected 8K upscale on 1K image to fail")
    except GeminiImageError as exc:
        assert exc.code == "upscale_input_too_small"

    engine.generate("ignored", reference_image=Image.new("RGB", (2048, 1152)), studio_mode="upscale", image_size="8K")
    p_up = captured_payloads[-1]
    assert len(p_up["input"]) == 1 and p_up["input"][0]["type"] == "image"
    assert "aspect_ratio" not in p_up["response_format"]
    assert p_up["response_format"]["image_size"] == "8K"
    assert p_up["generation_config"]["image_config"] == {"task": "upscale"}

    # 3. Layered SVG: single-turn only (no previous_interaction_id) and no tools
    res_svg = engine.generate(
        "Minimalist urban masterplan diagram",
        studio_mode="svg_layering",
        previous_interaction_id="should_be_stripped",
        enable_search_grounding=True,
    )
    p_svg = captured_payloads[-1]
    assert "previous_interaction_id" not in p_svg
    assert "tools" not in p_svg
    assert p_svg["generation_config"]["image_config"] == {"task": "svg_layering"}
    assert res_svg.svg_content.startswith("<svg")

    # 4. Layer Decomposition: background=auto, thinking_level=high, returns all layers
    res_layers = engine.generate("Street perspective", studio_mode="layer_decompose", layer_count=3)
    p_lay = captured_payloads[-1]
    assert p_lay["response_format"]["background"] == "auto"
    assert p_lay["generation_config"]["thinking_level"] == "high"
    assert len(res_layers.extra_images) == 2
    assert res_layers.extra_images[0].mode == "RGBA"

    # 5. Transparent RGBA + Google Search Grounding
    res_alpha = engine.generate(
        "Isolated ginkgo tree",
        studio_mode="transparent",
        enable_search_grounding=True,
    )
    p_tr = captured_payloads[-1]
    assert p_tr["response_format"]["background"] == "transparent"
    assert p_tr["response_format"]["mime_type"] == "image/png"
    assert p_tr["tools"] == [{"type": "google_search", "search_types": ["web_search", "image_search"]}]
    assert res_alpha.has_alpha is True
    assert res_alpha.image.mode == "RGBA"
    assert res_alpha.citations == [{"title": "ArchDaily", "url": "https://www.archdaily.com/test"}]


def test_omni_video_engine_uri_download_and_interpolation_guards(tmp_path: Path, monkeypatch) -> None:
    posts: list[dict[str, Any]] = []
    gets: list[str] = []

    def _fake_post(url: str, headers: dict, json: dict, timeout: float):
        posts.append(json)
        return _FakeResp(
            json_data={
                "id": "inter_vid_uri_1",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [{"type": "video", "uri": "files/vid-abc-123"}],
                    }
                ],
            },
            headers={"X-UD-Charged-Yuan": "3.75", "X-UD-Balance-Yuan": "46.25"},
        )

    def _fake_get(url: str, headers: dict, **kwargs):
        gets.append(url)
        if ":download" in url:
            return _FakeResp(content=b"\x00\x00\x00\x18ftypmp42FAKE_MP4_STREAM")
        return _FakeResp(json_data={"state": "ACTIVE"})

    monkeypatch.setattr("src.engines.gemini_video_engine.requests.post", _fake_post)
    monkeypatch.setattr("src.engines.gemini_video_engine.requests.get", _fake_get)

    img1 = tmp_path / "f1.png"
    img2 = tmp_path / "f2.png"
    img1.write_bytes(_png_bytes((120, 68)))
    img2.write_bytes(_png_bytes((120, 68)))

    engine = GeminiVideoEngine(api_key="sk-test-omni")
    out_mp4 = tmp_path / "clip.mp4"
    res = engine.generate(
        "Smooth aerial sunrise to twilight transition",
        out_mp4,
        mode="first_last_frame",
        resolution="1080p",
        duration_sec=8,
        reference_images=[img1, img2],
    )
    assert out_mp4.exists() and out_mp4.read_bytes().startswith(b"\x00\x00\x00\x18ftypmp42")
    assert res.interaction_id == "inter_vid_uri_1"
    assert res.metadata["charged_yuan"] == "3.75"
    p = posts[-1]
    assert p["model"] == "gemini-omni-1.2-flash"
    assert p["response_format"]["delivery"] == "uri"
    assert p["response_format"]["resolution"] == "1080p"
    assert p["response_format"]["duration"] == "8s"
    assert "generation_config" not in p  # no rigid task lock on first_last_frame
    text_block = [b["text"] for b in p["input"] if b["type"] == "text"][0]
    assert "<FIRST_FRAME>" not in text_block
    assert any("/v1beta/files/vid-abc-123" in u for u in gets)
    assert any(":download?alt=media" in u for u in gets)


def test_prompt_translator_passthrough_and_real_time_translation(tmp_path: Path, monkeypatch) -> None:
    _setup_isolated_env(tmp_path, monkeypatch)
    assert needs_english_translation("Golden hour courtyard") is False
    assert needs_english_translation("夕阳下的红砖街区慢行道") is True

    same = translate_prompt_to_english("Golden hour courtyard", media_type="video")
    assert same["translated"] is False and same["english"] == "Golden hour courtyard"

    # Translate via Gemini 4 Hydrogen primary (LOW thinking) & strip thought parts
    monkeypatch.setenv("GEMINI_API_KEY", "live_gem_key")
    called_reqs: list[tuple[str, dict[str, Any]]] = []

    def _fake_translate_post(url: str, headers: dict, json: dict, timeout: float):
        called_reqs.append((url, json))
        return _FakeResp(
            json_data={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"thought": True, "text": "Internal reasoning should be stripped"},
                                {"text": 'Red-brick pedestrian street at golden hour with a wooden signboard reading "老茶馆".'},
                            ]
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr("src.engines.prompt_translator.requests.post", _fake_translate_post)
    tr = translate_prompt_to_english("夕阳下的红砖街区慢行道，挂着写有“老茶馆”的木招牌", media_type="video")
    assert tr["translated"] is True
    assert tr["provider"] == "gemini"
    assert tr["english"] == 'Red-brick pedestrian street at golden hour with a wooden signboard reading "老茶馆".'
    assert "/models/gemini-helium:generateContent" in called_reqs[0][0]
    assert called_reqs[0][1]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "LOW"}
    sys_txt = called_reqs[0][1]["systemInstruction"]["parts"][0]["text"]
    assert "老茶馆" in sys_txt and "8k" in sys_txt

    # HTTP 404 on Hydrogen falls back cleanly to gemini-3.5-flash-lite (MINIMAL thinking)
    fallback_reqs: list[tuple[str, dict[str, Any]]] = []

    def _fake_fallback_404(url: str, headers: dict, json: dict, timeout: float):
        fallback_reqs.append((url, json))
        if "gemini-helium" in url:
            return _FakeResp(
                status_code=404,
                json_data={"error": {"code": 404, "message": "model not mapped on relay"}},
            )
        return _FakeResp(
            json_data={"candidates": [{"content": {"parts": [{"text": "Historic courtyard plaza"}]}}]}
        )

    monkeypatch.setattr("src.engines.prompt_translator.requests.post", _fake_fallback_404)
    tr_fb = translate_prompt_to_english("历史庭院广场", media_type="image")
    assert tr_fb["translated"] is True
    assert tr_fb["english"] == "Historic courtyard plaza"
    assert len(fallback_reqs) == 2
    assert "gemini-3.5-flash-lite" in fallback_reqs[1][0]
    assert fallback_reqs[1][1]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "MINIMAL"}

    # When all models fail, warning surfaces diagnostic API error message
    monkeypatch.setattr(
        "src.engines.prompt_translator.requests.post",
        lambda url, headers, json, timeout: _FakeResp(
            status_code=404,
            json_data={"error": {"code": 404, "message": "This model is no longer available"}},
        ),
    )
    tr_err = translate_prompt_to_english("历史街区", media_type="image")
    assert tr_err["translated"] is False
    assert "no longer available" in tr_err["warning"]


def test_nb3_timeout_bumps_and_xml_prolog_svg_parser(monkeypatch) -> None:
    captured_timeouts: list[float] = []
    rgba_png = _png_bytes((64, 64), mode="RGBA", color=(10, 20, 30, 128))

    def _fake_post(url: str, headers: dict, json: dict, timeout: float):
        captured_timeouts.append(timeout)
        return _FakeResp(
            json_data={
                "id": "inter_timeout_test",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [{"type": "image", "mime_type": "image/png", "data": _b64(rgba_png)}],
                    }
                ],
            }
        )

    monkeypatch.setattr("src.engines.gemini_image_engine.requests.post", _fake_post)

    engine = GeminiImageEngine(api_key="sk-test-nb3", model="gemini-nano-banana-3")
    assert engine.timeout >= 180.0

    engine.generate("Isolated tree", studio_mode="transparent", image_size="1K")
    assert captured_timeouts[-1] >= 240.0

    engine.generate("Cutout tree", studio_mode="segment", image_size="1K")
    assert captured_timeouts[-1] >= 240.0

    engine.generate("Detailed street", studio_mode="generate", image_size="2K")
    assert captured_timeouts[-1] >= 240.0

    # XML-prolog SVG detected in both image block (omitted mime_type) and text block
    xml_svg = '<?xml version="1.0" encoding="UTF-8"?><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>'
    imgs_a, svg_a, notes_a, _, _ = _extract_outputs_from_response(
        {
            "steps": [
                {
                    "type": "model_output",
                    "content": [
                        {"type": "image", "data": _b64(xml_svg.encode("utf-8"))},
                        {"type": "image", "mime_type": "image/png", "data": _b64(rgba_png)},
                    ],
                }
            ]
        }
    )
    assert len(imgs_a) == 1
    assert svg_a.startswith("<?xml") and "<svg" in svg_a
    assert notes_a == ""

    _, svg_b, notes_b, _, _ = _extract_outputs_from_response(
        {
            "steps": [
                {
                    "type": "model_output",
                    "content": [{"type": "text", "text": xml_svg}],
                }
            ]
        }
    )
    assert svg_b == xml_svg
    assert notes_b == ""


def test_nano_banana_router_end_to_end_sessions_image_video_handoff_and_guards(tmp_path: Path, monkeypatch) -> None:
    _setup_isolated_env(tmp_path, monkeypatch)
    monkeypatch.setenv("UD_SESSION_TOKEN", "placeholder-nb-tok")
    monkeypatch.setenv("GEMINI_API_KEY", "sk-test-nb-key")
    auth = {"X-UD-Token": "placeholder-nb-tok"}

    rgba_png = _png_bytes((160, 90), mode="RGBA", color=(30, 160, 220, 200))
    mp4_bytes = b"\x00\x00\x00\x18ftypmp42TESTVIDEO"

    def _fake_interactions_post(url: str, headers: dict, json: dict, timeout: float):
        if json.get("model") == "gemini-omni-1.2-flash":
            return _FakeResp(
                json_data={
                    "id": "inter_omni_e2e",
                    "steps": [{"type": "model_output", "content": [{"type": "video", "mime_type": "video/mp4", "data": _b64(mp4_bytes)}]}],
                }
            )
        return _FakeResp(
            json_data={
                "id": "inter_nb_e2e",
                "steps": [{"type": "model_output", "content": [{"type": "image", "mime_type": "image/png", "data": _b64(rgba_png)}]}],
            },
            headers={"X-UD-Charged-Yuan": "0.36", "X-UD-Balance-Yuan": "19.64"},
        )

    monkeypatch.setattr("requests.post", _fake_interactions_post)
    monkeypatch.setattr(
        "desktop.backend.routers.nano_banana.translate_prompt_to_english",
        lambda text, media_type="image": {
            "translated": True,
            "original": text,
            "english": "Slow drone orbit over brick cultural plaza at dusk",
            "provider": "gemini",
            "warning": "",
        },
    )

    app = create_app()
    with TestClient(app) as client:
        # 1. Token enforcement
        assert client.get("/api/v1/nano-banana/catalog").status_code == 401

        # 2. Catalog reports 2 active image models + Omni 1.2 Flash
        cat = client.get("/api/v1/nano-banana/catalog", headers=auth)
        assert cat.status_code == 200
        cat_data = cat.json()
        assert [m["id"] for m in cat_data["image_models"]] == [
            "gemini-nano-banana-3",
            "gemini-3.1-flash-lite-image",
        ]
        assert [m["short_label"] for m in cat_data["image_models"]] == [
            "Nano Banana 3",
            "Nano Banana 2 Lite",
        ]
        assert cat_data["video_model"]["id"] == "gemini-omni-1.2-flash"

        # 2b. Stage 10/15 default asset URLs must use mounted /legacy-assets or /static (never /assets)
        ba_res = client.get("/api/v1/aigc/stage10/before-after", headers=auth)
        assert ba_res.status_code == 200
        ba_data = ba_res.json()
        assert not str(ba_data.get("before_url") or "").startswith("/assets/")
        assert not str(ba_data.get("after_url") or "").startswith("/assets/")
        if str(ba_data.get("after_url") or "").startswith("/legacy-assets/"):
            assert client.get(ba_data["after_url"]).status_code == 200

        # 3. Session CRUD
        s_create = client.post("/api/v1/nano-banana/sessions", json={"title": "街区更新"}, headers=auth)
        assert s_create.status_code == 200
        sid = s_create.json()["session"]["id"]
        assert client.patch(f"/api/v1/nano-banana/sessions/{sid}", json={"title": "水产市场夜景"}, headers=auth).status_code == 200

        # 4. Upload validation & corrupt cleanup (PNG + spoofed MP4)
        bad_up = client.post(
            "/api/v1/nano-banana/upload",
            files={"file": ("corrupt.png", b"not-a-real-png", "image/png")},
            headers=auth,
        )
        assert bad_up.status_code == 400
        bad_detail = str(bad_up.json().get("detail") or "")
        assert bad_detail == "无效或损坏的图像文件"
        assert "uploads" not in bad_detail and "img_" not in bad_detail and "\\" not in bad_detail
        bad_mp4 = client.post(
            "/api/v1/nano-banana/upload",
            files={"file": ("spoof.mp4", b"<html>not an mp4</html>", "video/mp4")},
            headers=auth,
        )
        assert bad_mp4.status_code == 400
        assert list((tmp_path / "nano_banana" / "uploads").glob("*")) == []

        good_up = client.post(
            "/api/v1/nano-banana/upload",
            files={"file": ("ref.png", _png_bytes((256, 144)), "image/png")},
            headers=auth,
        )
        assert good_up.status_code == 200
        ref_path = good_up.json()["path"]

        # 5. Path traversal & SSRF/URI guards
        bad_path_res = client.post(
            "/api/v1/nano-banana/generate-image",
            json={"prompt": "test", "reference_paths": [str(Path("C:/Windows/win.ini"))]},
            headers=auth,
        )
        assert bad_path_res.status_code == 400
        bad_uri_res = client.post(
            "/api/v1/nano-banana/generate-video",
            json={"mode": "edit", "prompt": "test", "source_video_uri": "https://evil.example.com/files/../../etc"},
            headers=auth,
        )
        assert bad_uri_res.status_code == 400

        # 6. Preflight 422 guards (upscale 8K on tiny image, unsupported capability on Lite, video > 10s first/last)
        assert client.post(
            "/api/v1/nano-banana/generate-image",
            json={"model": "gemini-nano-banana-3", "studio_mode": "upscale", "image_size": "8K", "reference_paths": [ref_path]},
            headers=auth,
        ).status_code == 422
        assert client.post(
            "/api/v1/nano-banana/generate-image",
            json={"model": "gemini-3.1-flash-lite-image", "studio_mode": "svg_layering", "prompt": "diagram"},
            headers=auth,
        ).status_code == 422
        assert client.post(
            "/api/v1/nano-banana/generate-video",
            json={"mode": "first_last_frame", "duration_sec": 12, "prompt": "transition", "reference_paths": [ref_path, ref_path]},
            headers=auth,
        ).status_code == 422

        # 7. Generate NB3 transparent RGBA image & verify persistence
        gen_img = client.post(
            "/api/v1/nano-banana/generate-image",
            json={
                "session_id": sid,
                "model": "gemini-nano-banana-3",
                "studio_mode": "transparent",
                "image_size": "2K",
                "prompt": "银杏树透明素材",
            },
            headers=auth,
        )
        assert gen_img.status_code == 200
        job_img = _wait_job(client, gen_img.json()["job_id"], headers=auth)
        assert job_img["status"] == "succeeded", job_img
        img_turn = job_img["result"]["turn"]
        assert img_turn["has_alpha"] is True
        assert img_turn["charged_yuan"] == "0.36"
        with Image.open(img_turn["image_path"]) as saved:
            assert saved.mode == "RGBA"

        # 8. Generate Omni 1.2 Flash video with real-time Chinese -> English translation
        gen_vid = client.post(
            "/api/v1/nano-banana/generate-video",
            json={
                "session_id": sid,
                "mode": "image_to_video",
                "resolution": "360p",
                "duration_sec": 5,
                "reference_paths": [img_turn["image_path"]],
                "prompt": "黄昏无人机环绕红砖文创广场",
                "auto_translate_en": True,
            },
            headers=auth,
        )
        assert gen_vid.status_code == 200
        job_vid = _wait_job(client, gen_vid.json()["job_id"], headers=auth)
        assert job_vid["status"] == "succeeded", job_vid
        vid_turn = job_vid["result"]["turn"]
        assert vid_turn["was_translated"] is True
        assert vid_turn["translated_prompt"] == "Slow drone orbit over brick cultural plaza at dusk"
        assert Path(vid_turn["video_path"]).read_bytes() == mp4_bytes

        # 9. Session holds both turns
        sess_list = client.get("/api/v1/nano-banana/sessions", headers=auth).json()["sessions"]
        cur_sess = next(s for s in sess_list if s["id"] == sid)
        assert len(cur_sess["turns"]) == 2

        # 10. Handoff to the explicitly locked Stage 10 plot, never the top candidate.
        from tests.desktop.test_before_after_ownership import comparison_workspace
        from src.workflow.stage_data_bus import save_stage_output

        comparison_workspace(tmp_path, monkeypatch)
        save_stage_output("04", "target_plot", {"plot_id": "P1", "name": "North"})
        handoff = client.post(
            "/api/v1/nano-banana/send-to-stage10",
            json={"image_path": img_turn["image_path"], "slot": "after",
                  "project_id": "changchun_default", "plot_id": "P1", "plot_name": "North"},
            headers=auth,
        )
        assert handoff.status_code == 200
        assert handoff.json()["before_after"]["after_url"].startswith("/output/aigc/nb_handoff_")
        assert img_turn["project_id"] == "changchun_default"
        assert handoff.json()["before_after"]["after_source"] == "studio"

        # 11. Delete session cleanly
        assert client.delete(f"/api/v1/nano-banana/sessions/{sid}", headers=auth).status_code == 200


def test_urbandraw_relay_guards_skip_translate_force_uri_and_cap_video_size(tmp_path: Path, monkeypatch) -> None:
    _setup_isolated_env(tmp_path, monkeypatch)
    monkeypatch.setenv("UD_SESSION_TOKEN", "placeholder-relay-tok")
    monkeypatch.setenv("GEMINI_API_KEY", "ud_live_example_relay_key")
    monkeypatch.setenv("GEMINI_API_BASE_URL", "https://draw.239020.xyz")
    auth = {"X-UD-Token": "placeholder-relay-tok"}

    # 1. Prompt translator skips 4x 404 Gemini generateContent calls when targeting draw.239020.xyz
    http_calls: list[str] = []
    monkeypatch.setattr(
        "src.engines.prompt_translator.requests.post",
        lambda url, **kw: (http_calls.append(url), _FakeResp(status_code=404))[1],
    )
    tr = translate_prompt_to_english("长春历史红砖步行街黄昏", media_type="video")
    assert tr["translated"] is False
    assert tr["english"] == "长春历史红砖步行街黄昏"
    assert http_calls == []

    # 2. Catalog reports translation_available=False on relay without DeepSeek, and rejects 8K layer_decompose
    monkeypatch.setattr(
        "desktop.backend.routers.nano_banana._fetch_relay_products_http",
        lambda *a, **kw: _FakeResp(status_code=503, json_data={"error": "offline"}),
    )
    app = create_app()
    with TestClient(app) as client:
        cat = client.get("/api/v1/nano-banana/catalog", headers=auth)
        assert cat.status_code == 200
        assert cat.json()["translation_available"] is False

        r_8k_dec = client.post(
            "/api/v1/nano-banana/generate-image",
            json={
                "model": "gemini-nano-banana-3",
                "studio_mode": "layer_decompose",
                "image_size": "8K",
                "prompt": "拆层测试",
            },
            headers=auth,
        )
        assert r_8k_dec.status_code == 422

    # 3. Video engine targeting draw.239020.xyz defaults to delivery='uri' even on 360p 5s, and caps local MP4 at 10 MB
    posts: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "src.engines.gemini_video_engine.requests.post",
        lambda url, headers, json, timeout: (
            posts.append(json),
            _FakeResp(
                json_data={
                    "id": "inter_relay_360",
                    "steps": [{"type": "model_output", "content": [{"type": "video", "uri": "files/vid_relay_360"}]}],
                }
            ),
        )[1],
    )
    monkeypatch.setattr(
        "src.engines.gemini_video_engine.requests.get",
        lambda url, headers, **kw: _FakeResp(content=b"\x00\x00\x00\x18ftypmp42OK")
        if ":download" in url
        else _FakeResp(json_data={"state": "ACTIVE"}),
    )
    v_eng = GeminiVideoEngine(api_key="ud_live_example_relay_key", base_url="https://draw.239020.xyz")
    out_mp4 = tmp_path / "relay_360.mp4"
    v_eng.generate("Aerial street walk", out_mp4, mode="text_to_video", resolution="360p", duration_sec=5)
    assert posts[-1]["response_format"]["delivery"] == "uri"
    assert posts[-1]["store"] is True

    big_mp4 = tmp_path / "too_big.mp4"
    big_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * (11 * 1024 * 1024))
    try:
        v_eng.generate("Edit big clip", tmp_path / "out_big.mp4", mode="edit", source_video_path=big_mp4)
        raise AssertionError("Expected >10 MB MP4 on relay to raise GeminiVideoError")
    except GeminiVideoError as exc:
        assert exc.code == "video_too_large"


def test_urbandraw_relay_guards_apply_to_draw_jiyan_ink_and_ud_live_keys(tmp_path: Path, monkeypatch) -> None:
    """Verify https://draw.jiyan.ink and ud_live_ keys trigger all relay guards, while spoofed hosts do not."""
    for idx, (base_url, api_key) in enumerate(
        [
            ("https://draw.jiyan.ink", "sk-non-ud-key-for-host-check"),
            ("https://custom-mirror.example.org", "ud_live_example_personal_key"),
        ]
    ):
        sub_dir = tmp_path / f"case_{idx}"
        sub_dir.mkdir(parents=True, exist_ok=True)
        _setup_isolated_env(sub_dir, monkeypatch)
        monkeypatch.setenv("UD_SESSION_TOKEN", "placeholder-jiyan-tok")
        monkeypatch.setenv("GEMINI_API_KEY", api_key)
        monkeypatch.setenv("GEMINI_API_BASE_URL", base_url)
        auth = {"X-UD-Token": "placeholder-jiyan-tok"}

        # 1. Prompt translator skips Gemini :generateContent calls
        http_calls: list[str] = []
        monkeypatch.setattr(
            "src.engines.prompt_translator.requests.post",
            lambda url, **kw: (http_calls.append(url), _FakeResp(status_code=404))[1],
        )
        tr = translate_prompt_to_english("长春历史红砖街区夜景", media_type="image")
        assert tr["translated"] is False
        assert tr["english"] == "长春历史红砖街区夜景"
        assert http_calls == []

        # 2. Catalog detects UrbanDraw relay & disables Gemini translation; 8K layer_decompose rejected with 422
        monkeypatch.setattr(
            "desktop.backend.routers.nano_banana._fetch_relay_products_http",
            lambda *a, **kw: _FakeResp(status_code=503, json_data={"error": "offline"}),
        )
        app = create_app()
        with TestClient(app) as client:
            cat = client.get("/api/v1/nano-banana/catalog", headers=auth)
            assert cat.status_code == 200
            cat_body = cat.json()
            assert cat_body["gateway_label"] == "极研云端"
            assert cat_body["is_relay"] is True
            assert cat_body["translation_available"] is False

            r_8k_dec = client.post(
                "/api/v1/nano-banana/generate-image",
                json={
                    "model": "gemini-nano-banana-3",
                    "studio_mode": "layer_decompose",
                    "image_size": "8K",
                    "prompt": "拆层测试",
                },
                headers=auth,
            )
            assert r_8k_dec.status_code == 422

        # 3. Video engine defaults to delivery='uri' on 360p 5s and enforces 10 MB source MP4 cap
        posts: list[dict[str, Any]] = []
        monkeypatch.setattr(
            "src.engines.gemini_video_engine.requests.post",
            lambda url, headers, json, timeout: (
                posts.append(json),
                _FakeResp(
                    json_data={
                        "id": f"inter_relay_case_{idx}",
                        "steps": [{"type": "model_output", "content": [{"type": "video", "uri": f"files/vid_case_{idx}"}]}],
                    }
                ),
            )[1],
        )
        monkeypatch.setattr(
            "src.engines.gemini_video_engine.requests.get",
            lambda url, headers, **kw: _FakeResp(content=b"\x00\x00\x00\x18ftypmp42OK")
            if ":download" in url
            else _FakeResp(json_data={"state": "ACTIVE"}),
        )
        v_eng = GeminiVideoEngine(api_key=api_key, base_url=base_url)
        v_eng.generate("Aerial street walk", sub_dir / "relay.mp4", mode="text_to_video", resolution="360p", duration_sec=5)
        assert posts[-1]["response_format"]["delivery"] == "uri"

        big_mp4 = sub_dir / "too_big.mp4"
        big_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * (11 * 1024 * 1024))
        try:
            v_eng.generate("Edit big clip", sub_dir / "out_big.mp4", mode="edit", source_video_path=big_mp4)
            raise AssertionError("Expected >10 MB MP4 on relay to raise GeminiVideoError")
        except GeminiVideoError as exc:
            assert exc.code == "video_too_large"

    # Spoofed hostname with non-ud_live_ key must NOT be classified as UrbanDraw relay
    spoof_dir = tmp_path / "spoof_case"
    spoof_dir.mkdir(parents=True, exist_ok=True)
    _setup_isolated_env(spoof_dir, monkeypatch)
    monkeypatch.setenv("UD_SESSION_TOKEN", "placeholder-spoof-tok")
    monkeypatch.setenv("GEMINI_API_KEY", "sk-test-non-ud-key")
    monkeypatch.setenv("GEMINI_API_BASE_URL", "https://draw.jiyan.ink.evil.com")
    app = create_app()
    with TestClient(app) as client:
        cat = client.get("/api/v1/nano-banana/catalog", headers={"X-UD-Token": "placeholder-spoof-tok"})
        assert cat.status_code == 200
        assert cat.json()["gateway_label"] == "https://draw.jiyan.ink.evil.com"
        assert cat.json()["translation_available"] is True


def _offline_studio(tmp_path: Path, monkeypatch) -> TestClient:
    """Never use local account configuration or contact a live provider."""
    _setup_isolated_env(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "desktop.backend.routers.nano_banana._resolve_studio_gemini_credentials",
        lambda: ("https://example.invalid", "mock-key"),
    )

    def _reject(*args, **kwargs):
        raise AssertionError("Unexpected network request")

    monkeypatch.setattr("requests.sessions.Session.request", _reject)
    return TestClient(create_app())


def test_studio_handoff_replaces_scoped_image_and_rejects_stale_locks(tmp_path: Path, monkeypatch) -> None:
    from src.core.runtime_adapter import set_state
    from src.workflow.stage_data_bus import save_stage_output
    from tests.desktop.test_before_after_ownership import comparison_workspace

    compare = "/api/v1/aigc/stage10/before-after"
    send = "/api/v1/nano-banana/send-to-stage10"
    plot = {"plot_id": "P1", "name": "North"}
    with _offline_studio(tmp_path, monkeypatch) as client:
        engine = comparison_workspace(tmp_path, monkeypatch)
        for project in ("qa_east", "qa_west"):
            engine.switch(project)
            save_stage_output("04", "target_plot", plot)
            gallery = tmp_path / "aigc" / project
            (gallery / "uploads").mkdir(parents=True)
            (gallery / "uploads" / "ref_1_before.png").write_bytes(_png_bytes())
            (gallery / "A.png").write_bytes(_png_bytes())
            owner = {"project_id": project, "plot_id": "P1", "plot_name": "North"}
            # This is the same route used by Stage 15's comparison handoff.
            assert client.post(compare, json={
                **owner, "before_url": f"/output/aigc/{project}/uploads/ref_1_before.png",
                "after_url": f"/output/aigc/{project}/A.png", "far_before": 1.2,
            }).status_code == 200
            saved = client.get(compare, params=owner).json()
            assert saved["after_url"] == f"/output/aigc/{project}/A.png"
        from desktop.backend.routers.nano_banana import _ensure_session_and_append_turn

        def journal(name, **fields):
            file = tmp_path / "nano_banana" / "outputs" / (name + ".png")
            file.write_bytes(_png_bytes())
            _ensure_session_and_append_turn("test_session", {
                "id": name, "kind": "image", "image_path": str(file), **fields,
            }, default_title="offline")
            return file

        src = journal("legacy")
        args = dict(project_id="qa_west", plot_id="P1", plot_name="North", image_path=str(src), slot="after",
                    turn_id="legacy", allow_legacy_import=True)
        foreign = journal("foreign", project_id="qa_east")
        pending = journal("pending", project_id="qa_west", status="pending")
        unknown = src.with_name("unknown.png")
        unknown.write_bytes(_png_bytes())
        # Reject before copying anything, including a valid file from a different gallery.
        for bad in ({"image_path": str(foreign), "turn_id": "foreign"},
                    {"image_path": str(pending), "turn_id": "pending"},
                    {"image_path": str(unknown), "turn_id": "unknown"},
                    {"image_path": str(tmp_path / "aigc" / "qa_east" / "A.png")},
                    {"turn_id": "different"}, {"turn_id": None}, {"allow_legacy_import": False}):
            assert client.post(send, json={**args, **bad}).status_code in (409, 422)
        assert not list((tmp_path / "aigc").rglob("nb_handoff_*"))
        handoff = client.post(send, json=args)
        assert handoff.status_code == 200, handoff.text
        url = handoff.json()["image_url"]
        # Rehydrate from the project store, not the response or an in-memory copy.
        set_state("stage_bus", engine.load_stage_bus_flat("qa_west"))
        updated = client.get(compare, params=owner).json()
        assert updated["after_url"] == url, "stale scoped image after Nano handoff"
        assert updated["before_url"] == "/output/aigc/qa_west/uploads/ref_1_before.png"
        assert updated["before_metrics"]["far"] == 1.2
        assert url.startswith("/output/aigc/qa_west/nb_handoff_") and "?" not in url
        assert client.get(url).content == src.read_bytes()
        assert updated["after_source"] == "studio_legacy"
        modern = journal("modern", project_id="qa_west")
        journal_path = tmp_path / "nano_banana" / "sessions.json"
        original_journal = journal_path.read_bytes()
        before = client.post(send, json={
            **args, "turn_id": "modern", "image_path": str(modern), "slot": "before", "allow_legacy_import": False,
        })
        assert before.status_code == 200, before.text
        updated = before.json()["before_after"]
        assert updated["before_source"] == "studio" and updated["after_source"] == "studio_legacy"
        assert updated["before_metrics"] == {} and updated["after_url"] == url
        assert client.get(updated["before_url"]).content == modern.read_bytes()
        assert journal_path.read_bytes() == original_journal
        south = {**owner, "plot_id": "P2", "plot_name": "South"}
        assert client.get(compare, params=south).json()["after_url"] is None
        files = set((tmp_path / "aigc").rglob("*.png"))
        for invalid in ({"project_id": "qa_east"}, {"plot_id": "P2"}, {"plot_name": "South"}, {"plot_id": ""}):
            assert client.post(send, json={**args, **invalid}).status_code == 409
        assert client.post(send, json={"image_path": str(src)}).status_code == 409
        plots = engine.build_fused_plots_table("qa_west")
        plots.append({"plot_id": "P3", "name": "North"})
        engine.sync("qa_west")
        assert client.post(send, json=args).status_code == 409
        plots.pop()
        engine.sync("qa_west")
        for lock in ({"plot_id": "P2", "name": "South"}, None):
            save_stage_output("04", "target_plot", lock)
            assert client.post(send, json=args).status_code == 409
        assert set((tmp_path / "aigc").rglob("*.png")) == files
        assert client.get(compare, params=owner).json() == updated
        engine.switch("qa_east")
        set_state("stage_bus", engine.load_stage_bus_flat("qa_east"))
        east = {**owner, "project_id": "qa_east"}
        assert client.get(compare, params=east).json()["after_url"] == "/output/aigc/qa_east/A.png"


def test_studio_requires_images_before_queueing(tmp_path: Path, monkeypatch) -> None:
    """A missing source must not start a job, including paid prompt translation."""
    from desktop.backend.routers import nano_banana as nb

    queued = []

    def record(session, turn, *args, **kwargs):
        queued.append(turn["mode"])
        return {"status": "accepted"}

    with _offline_studio(tmp_path, monkeypatch) as client:
        monkeypatch.setattr(nb, "_queue_turn", record)
        image = "/api/v1/nano-banana/generate-image"
        video = "/api/v1/nano-banana/generate-video"
        required = [
            (image, {"studio_mode": "segment"}),
            (video, {"mode": "reference_to_video"}),
            (video, {"mode": "image_to_video"}),
            (video, {"mode": "first_last_frame"}),
        ]
        responses = [
            client.post(url, json={**mode, "prompt": "试镜", "auto_translate_en": True})
            for url, mode in required
        ]
        assert not queued, "missing reference queued: " + repr(queued)
        assert all(r.status_code == 422 for r in responses)
        upload = client.post("/api/v1/nano-banana/upload", files={"file": ("a.png", _png_bytes(), "image/png")})
        assert upload.status_code == 200
        ref = upload.json()["path"]
        for url, mode in required[:2]:
            response = client.post(url, json={**mode, "prompt": "test", "reference_paths": [ref]})
            assert response.status_code == 200
        assert client.post(image, json={"studio_mode": "transparent", "prompt": "icon"}).status_code == 200
        assert queued == ["segment", "reference_to_video", "transparent"]


def test_studio_recover_local_png_no_resubmit(tmp_path: Path, monkeypatch) -> None:
    import threading

    from desktop.backend.routers import nano_banana as nb

    journal = tmp_path / "nano_banana" / "sessions.json"
    raw = BytesIO()
    Image.new("RGBA", (2048, 1152), (30, 160, 220, 127)).save(raw, format="PNG", compress_level=1)
    png = raw.getvalue()
    calls = []
    ready = threading.Event()
    release = threading.Event()

    def provider(url, headers, json, timeout):
        calls.append(headers["Idempotency-Key"])
        ready.set()
        assert release.wait(timeout=6)
        return _FakeResp(json_data={
            "id": "inter_1",
            "steps": [{"type": "model_output", "content": [
                {"type": "image", "mime_type": "image/png", "data": _b64(png)}
            ]}],
        })

    endpoint = "/api/v1/nano-banana/generate-image"
    payload = {"prompt": "test", "request_id": "11223344556677889900aabbccddeeff"}
    with _offline_studio(tmp_path, monkeypatch) as client:
        monkeypatch.setattr("requests.post", provider)
        first = client.post(endpoint, json=payload).json()
        try:
            assert ready.wait(timeout=5)
            saved = json.loads(journal.read_text(encoding="utf-8"))
            pending = saved[0]["turns"][0]
            assert pending["job_id"] == first["job_id"] and pending["status"] == "pending"
            assert pending["request_id"] == payload["request_id"]
            assert calls == ["desk_" + payload["request_id"]]
            assert client.post(endpoint, json=payload).status_code == 409
            assert client.delete("/api/v1/nano-banana/sessions/" + saved[0]["id"]).status_code == 409
        finally:
            release.set()
        job = _wait_job(client, first["job_id"])
        assert job["status"] == "succeeded", job
        turn = job["result"]["turn"]
        assert Path(turn["image_path"]).read_bytes() == png
        # The final file was atomically renamed, but the app died before updating sessions.json.
        journal.write_text(json.dumps(saved), encoding="utf-8")
        monkeypatch.setattr(nb.get_job_manager(), "get_job", lambda _: None)
        recovered = client.get("/api/v1/nano-banana/sessions").json()["sessions"][0]["turns"][0]
        assert recovered["image_url"] == turn["image_url"]
        assert (recovered["width"], recovered["height"]) == (2048, 1152)
        assert recovered["has_alpha"] and not recovered.get("status")
        assert client.post(endpoint, json=payload).status_code == 409
        assert len(calls) == 1
        assert "mock-key" not in journal.read_text(encoding="utf-8")


def test_studio_recover_timeout_and_partial_are_not_retried(tmp_path: Path, monkeypatch) -> None:
    import requests

    calls = []

    def timeout(*args, **kwargs):
        calls.append("submit")
        raise requests.Timeout()

    with _offline_studio(tmp_path, monkeypatch) as client:
        monkeypatch.setattr("requests.post", timeout)
        endpoint = "/api/v1/nano-banana/generate-image"
        data = {"prompt": "test", "request_id": "aa223344556677889900aabbccddeeff"}
        first = client.post(endpoint, json=data).json()
        assert _wait_job(client, first["job_id"])["status"] == "failed"
        session = client.get("/api/v1/nano-banana/sessions").json()["sessions"][0]
        turn = session["turns"][0]
        assert turn["status"] == "interrupted" and not turn.get("image_url")
        assert not turn.get("video_uri")
        assert client.post(endpoint, json=data).status_code == 409
        retry = f"/api/v1/nano-banana/sessions/{session['id']}/turns/{turn['id']}/recover"
        assert client.post(retry).status_code == 409
        # A legacy process might have left a non-atomic, truncated file on disk.
        Path(first["output_path"]).write_bytes(_png_bytes()[:35])
        turn.update(status="pending", created_at="2026-01-01T00:00:00+00:00")
        (tmp_path / "nano_banana" / "sessions.json").write_text(json.dumps([session]), encoding="utf-8")
        partial = client.get("/api/v1/nano-banana/sessions").json()["sessions"][0]["turns"][0]
        assert partial["status"] == "interrupted" and not partial.get("image_url")
        assert calls == ["submit"]


@pytest.mark.parametrize("status", [401, 403, 429])
def test_studio_rejected_video_has_no_recoverable_file(tmp_path: Path, monkeypatch, status) -> None:
    with _offline_studio(tmp_path, monkeypatch) as client:
        monkeypatch.setattr("requests.post", lambda *a, **kw: _FakeResp(status_code=status, json_data={}))
        job = client.post("/api/v1/nano-banana/generate-video", json={
            "prompt": "clip", "auto_translate_en": False
        }).json()
        assert _wait_job(client, job["job_id"])["status"] == "failed"
        session = client.get("/api/v1/nano-banana/sessions").json()["sessions"][0]
        turn = session["turns"][0]
        assert turn["status"] == "failed" and not turn.get("video_uri")
        retry = f"/api/v1/nano-banana/sessions/{session['id']}/turns/{turn['id']}/recover"
        assert client.post(retry).status_code == 409


@pytest.mark.parametrize("failed_get,status", [
    (1, None), (1, 401), (1, 403), (1, 429), (2, 401), (2, 403), (2, 429),
])
def test_studio_recover_video_is_get_only(tmp_path: Path, monkeypatch, failed_get, status) -> None:
    import requests

    posts, gets = [], []
    mp4 = b"\x00\x00\x00\x18ftypmp42offline-video"

    def generate(url, headers, json, timeout):
        posts.append(url)
        return _FakeResp(json_data={
            "id": "inter_clip",
            "steps": [{"type": "model_output", "content": [
                {"type": "video", "mime_type": "video/mp4", "uri": "files/safe-id"}
            ]}],
        })

    def read_only(url, **kwargs):
        gets.append(url)
        if len(gets) == failed_get:
            if status:
                return _FakeResp(status_code=status, json_data={"error": {"message": "mock GET failed"}})
            raise requests.Timeout("file retrieval interrupted")
        if ":download" in url:
            return _FakeResp(content=mp4)
        return _FakeResp(json_data={"state": "ACTIVE"})

    with _offline_studio(tmp_path, monkeypatch) as client:
        monkeypatch.setattr("requests.post", generate)
        monkeypatch.setattr("requests.get", read_only)
        job = client.post("/api/v1/nano-banana/generate-video", json={
            "prompt": "video", "resolution": "1080p", "auto_translate_en": False
        }).json()
        assert _wait_job(client, job["job_id"])["status"] == "failed"
        session = client.get("/api/v1/nano-banana/sessions").json()["sessions"][0]
        turn = session["turns"][0]
        assert turn["status"] == "interrupted" and turn["video_uri"] == "files/safe-id"
        assert turn["interaction_id"] == "inter_clip"
        assert len(posts) == 1 and len(gets) == failed_get  # No automatic replay.
        retry = f"/api/v1/nano-banana/sessions/{session['id']}/turns/{turn['id']}/recover"
        with monkeypatch.context() as different:
            different.setattr("desktop.backend.routers.nano_banana._resolve_studio_gemini_credentials",
                              lambda: ("https://other.invalid", "mock-key"))
            assert client.post(retry).status_code == 409
        resume = client.post(retry)
        assert resume.status_code == 200, resume.text
        done = _wait_job(client, resume.json()["job_id"])
        assert done["status"] == "succeeded", done
        assert Path(done["result"]["turn"]["video_path"]).read_bytes() == mp4
        assert client.post(retry).status_code == 409
        assert len(posts) == 1
        assert len(gets) == failed_get + 2 and all("/v1beta/files/safe-id" in u for u in gets)
        assert len(client.get("/api/v1/nano-banana/sessions").json()["sessions"][0]["turns"]) == 1


def test_catalog_syncs_jiyan_rmb_pricing_and_strict_unavailable(tmp_path: Path, monkeypatch) -> None:
    """Catalog syncs live pure-RMB pricing & strict unavailability from draw.jiyan.ink and fails closed."""
    from desktop.backend.routers import nano_banana as nb

    _setup_isolated_env(tmp_path, monkeypatch)
    monkeypatch.setenv("UD_SESSION_TOKEN", "placeholder-catalog-tok")
    monkeypatch.setenv("GEMINI_API_BASE_URL", "https://draw.239020.xyz")
    monkeypatch.setenv("GEMINI_API_KEY", "ud_live_fake_catalog_key")
    auth = {"X-UD-Token": "placeholder-catalog-tok"}

    if hasattr(nb, "_RELAY_PRICE_CACHE"):
        nb._RELAY_PRICE_CACHE["ts"] = 0.0
        nb._RELAY_PRICE_CACHE["data"] = None

    calls: list[dict[str, Any]] = []

    def _fake_products_ok(url: str, *, headers: dict[str, str] | None = None, timeout: float = 4.0, follow_redirects: bool = False):
        calls.append({"url": url, "headers": headers, "timeout": timeout, "follow_redirects": follow_redirects})
        return _FakeResp(
            status_code=200,
            json_data={
                "status": "ok",
                "models": [
                    {
                        "id": "gemini-nano-banana-3",
                        "available": True,
                        "allowed_sizes": ["1K", "2K", "4K", "8K"],
                        "estimated_yuan": {"1K": "0.30", "2K": "0.45", "4K": "1.00", "8K": "2.97"},
                        "prehold_micro": {"1K": 4500, "2K": 6000, "4K": 13500, "8K": 36000},
                    },
                    {
                        "id": "gemini-3.1-flash-lite-image",
                        "available": False,
                        "unavailable_code": "IMAGE_COST_UNVERIFIED",
                        "allowed_sizes": [],
                        "estimated_yuan": {},
                        "prehold_micro": {},
                    },
                    {
                        "id": "gemini-omni-1.2-flash",
                        "media_type": "video",
                        "available": True,
                        "allowed_sizes": ["360p", "720p", "1080p", "4k"],
                        "estimated_yuan": {"360p": "1.01", "720p": "3.03", "1080p": "4.54", "4k": "9.08"},
                    },
                ],
            },
        )

    monkeypatch.setattr(nb, "_fetch_relay_products_http", _fake_products_ok)

    app = create_app()
    with TestClient(app) as client:
        # 1. Valid relay response: pure RMB + strict unavailability synced & cached for 60s
        res = client.get("/api/v1/nano-banana/catalog", headers=auth)
        assert res.status_code == 200
        body = res.json()
        assert body["is_relay"] is True
        assert body["gateway_label"] == "极研云端"
        assert body["relay_pricing_verified"] is True

        models_by_id = {m["id"]: m for m in body["image_models"]}
        nb3 = models_by_id["gemini-nano-banana-3"]
        lite = models_by_id["gemini-3.1-flash-lite-image"]
        assert nb3["available"] is True
        assert nb3["relay_allowed_sizes"] == ["1K", "2K", "4K", "8K"]
        assert nb3["relay_estimated_yuan"]["1K"] == "0.30"
        assert nb3["relay_estimated_yuan"]["8K"] == "2.97"
        assert nb3["relay_prehold_micro"]["1K"] == 4500
        assert nb3["relay_prehold_micro"]["8K"] == 36000
        assert nb3["resolutions"] == ["1K", "2K", "4K", "8K"]

        assert lite["available"] is False
        assert lite["relay_allowed_sizes"] == []
        assert lite["relay_estimated_yuan"] == {}
        assert lite["relay_prehold_micro"] == {}
        assert lite["resolutions"] == ["1K"]

        assert body["video_model"]["relay_estimated_yuan"]["360p"] == "1.01"
        assert body["video_model"]["relay_estimated_yuan"]["4k"] == "9.08"

        assert len(calls) == 1
        assert calls[0]["url"] == "https://draw.jiyan.ink/api/payment/products"
        assert calls[0]["timeout"] == 4.0
        assert calls[0]["follow_redirects"] is False

        # Second call within TTL hits cache without another HTTP request
        res2 = client.get("/api/v1/nano-banana/catalog", headers=auth)
        assert res2.status_code == 200
        assert len(calls) == 1

        # 2. Malformed / bool prehold or non-positive decimal string fails closed per model
        nb._RELAY_PRICE_CACHE["ts"] = 0.0
        nb._RELAY_PRICE_CACHE["data"] = None
        monkeypatch.setattr(
            nb,
            "_fetch_relay_products_http",
            lambda *a, **kw: _FakeResp(
                status_code=200,
                json_data={
                    "models": [
                        {
                            "id": "gemini-nano-banana-3",
                            "allowed_sizes": ["1K", "2K"],
                            "estimated_yuan": {"1K": "0.30", "2K": "0.45"},
                            "prehold_micro": {"1K": 4500, "2K": True},  # bool must be rejected
                        },
                        {
                            "id": "gemini-3.1-flash-lite-image",
                            # Omitted `available` (live jiyan shape when verified) with valid quote
                            "allowed_sizes": ["1K"],
                            "estimated_yuan": {"1K": "0.28"},
                            "prehold_micro": {"1K": 4000},
                        },
                    ]
                },
            ),
        )
        res_mixed = client.get("/api/v1/nano-banana/catalog", headers=auth)
        assert res_mixed.status_code == 200
        mixed_models = {m["id"]: m for m in res_mixed.json()["image_models"]}
        assert mixed_models["gemini-nano-banana-3"]["available"] is False
        assert mixed_models["gemini-nano-banana-3"]["relay_estimated_yuan"] == {}
        assert mixed_models["gemini-3.1-flash-lite-image"]["available"] is True
        assert mixed_models["gemini-3.1-flash-lite-image"]["relay_estimated_yuan"] == {"1K": "0.28"}

        # 3. Fail-closed on HTTP 503 and on 302 redirect (never fabricate RMB prices)
        for bad_status in (503, 302):
            nb._RELAY_PRICE_CACHE["ts"] = 0.0
            nb._RELAY_PRICE_CACHE["data"] = None
            monkeypatch.setattr(
                nb,
                "_fetch_relay_products_http",
                lambda *a, _st=bad_status, **kw: _FakeResp(status_code=_st, json_data={"error": "unavailable"}),
            )
            res_fail = client.get("/api/v1/nano-banana/catalog", headers=auth)
            assert res_fail.status_code == 200
            fail_body = res_fail.json()
            assert fail_body["is_relay"] is True
            assert fail_body["gateway_label"] == "极研云端"
            assert fail_body["relay_pricing_verified"] is False
            for m in fail_body["image_models"]:
                assert m["available"] is False
                assert m["relay_allowed_sizes"] == []
                assert m["relay_estimated_yuan"] == {}
                assert m["relay_prehold_micro"] == {}
            assert fail_body["video_model"].get("relay_estimated_yuan") == {}

        # 4. Non-relay Google official API: never fetches relay products, image models stay available
        monkeypatch.setenv("GEMINI_API_KEY", "AIzaSy_test")
        monkeypatch.delenv("GEMINI_API_BASE_URL", raising=False)
        nb._RELAY_PRICE_CACHE["ts"] = 0.0
        nb._RELAY_PRICE_CACHE["data"] = None

        def _must_not_call(*a, **kw):
            raise AssertionError("Non-relay Google official API must not fetch relay products")

        monkeypatch.setattr(nb, "_fetch_relay_products_http", _must_not_call)
        res_google = client.get("/api/v1/nano-banana/catalog", headers=auth)
        assert res_google.status_code == 200
        g_body = res_google.json()
        assert g_body["is_relay"] is False
        assert g_body["gateway_label"] == "Google 官方 API"
        assert g_body["relay_pricing_verified"] is True
        assert all(m["available"] is True for m in g_body["image_models"])
