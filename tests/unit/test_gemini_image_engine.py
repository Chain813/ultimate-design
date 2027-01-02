"""Unit tests for Google Gemini Native Image Generation Engine (Interactions API)."""

from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image
import pytest
import requests

from src.engines.gemini_image_engine import (
    API_REVISION_HEADER,
    DEFAULT_GEMINI_IMAGE_MODEL,
    GeminiImageEngine,
    GeminiImageError,
    is_gemini_image_configured,
    is_urban_draw_relay,
    normalize_gemini_interactions_url,
    probe_gemini_image_connection,
    resolve_gemini_image_model,
)


def _make_sample_png_b64(color: tuple[int, int, int] = (40, 120, 200), size: tuple[int, int] = (64, 48)) -> str:
    img = Image.new("RGB", size, color)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


class _DummyResponse:
    def __init__(
        self,
        status_code: int,
        json_data: dict[str, Any] | None = None,
        text: str = "",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._json_data = json_data
        self.text = text
        self.headers = headers or {}

    def json(self) -> dict[str, Any]:
        if self._json_data is None:
            raise ValueError("No JSON body")
        return self._json_data


def test_normalize_gemini_interactions_url_variants() -> None:
    assert (
        normalize_gemini_interactions_url("")
        == "https://generativelanguage.googleapis.com/v1beta/interactions"
    )
    assert (
        normalize_gemini_interactions_url("https://generativelanguage.googleapis.com/")
        == "https://generativelanguage.googleapis.com/v1beta/interactions"
    )
    assert (
        normalize_gemini_interactions_url("https://my-worker.example.dev")
        == "https://my-worker.example.dev/v1beta/interactions"
    )
    assert (
        normalize_gemini_interactions_url("https://my-worker.example.dev/v1")
        == "https://my-worker.example.dev/v1/interactions"
    )
    assert (
        normalize_gemini_interactions_url("https://my-worker.example.dev/v1beta/interactions")
        == "https://my-worker.example.dev/v1beta/interactions"
    )


def test_is_urban_draw_relay_host_and_key_detection() -> None:
    # Recognized official UrbanDraw relay hosts (case-insensitive, with or without path/port/scheme)
    assert is_urban_draw_relay("https://draw.239020.xyz") is True
    assert is_urban_draw_relay("https://draw.jiyan.ink") is True
    assert is_urban_draw_relay("https://DRAW.JIYAN.INK/v1beta/interactions") is True
    assert is_urban_draw_relay("https://draw.239020.xyz:443/v1beta") is True
    assert is_urban_draw_relay("https://draw.jiyan.ink./") is True
    assert is_urban_draw_relay("draw.jiyan.ink") is True

    # Recognized via personal ud_live_ key even on custom or default base URL
    assert is_urban_draw_relay("https://generativelanguage.googleapis.com", "ud_live_example_personal_key") is True
    assert is_urban_draw_relay("https://custom-mirror.example.org", "  ud_live_placeholder_token  ") is True
    assert is_urban_draw_relay("", api_key="ud_live_example_key") is True

    # Official Google Gemini endpoint & non-relay hosts must return False
    assert is_urban_draw_relay("https://generativelanguage.googleapis.com") is False
    assert is_urban_draw_relay("https://generativelanguage.googleapis.com", "AIzaSy_example_key") is False
    assert is_urban_draw_relay("") is False
    assert is_urban_draw_relay(None) is False

    # Spoofed hostnames, subdomains, userinfo, and path/query substring attacks must return False
    assert is_urban_draw_relay("https://draw.jiyan.ink.evil.com") is False
    assert is_urban_draw_relay("https://evil-draw.jiyan.ink.attacker.com") is False
    assert is_urban_draw_relay("https://draw.239020.xyz.evil.com") is False
    assert is_urban_draw_relay("https://sub.draw.jiyan.ink") is False
    assert is_urban_draw_relay("https://evil.com/draw.jiyan.ink") is False
    assert is_urban_draw_relay("https://evil.com?next=https://draw.239020.xyz") is False
    assert is_urban_draw_relay("https://draw.jiyan.ink@evil.com") is False
    assert is_urban_draw_relay("ftp://draw.jiyan.ink") is False
    assert is_urban_draw_relay("https://generativelanguage.googleapis.com", "not_ud_live_key") is False


def test_resolve_gemini_image_model_upgrades_deprecated_names() -> None:
    assert resolve_gemini_image_model(None) == DEFAULT_GEMINI_IMAGE_MODEL
    assert resolve_gemini_image_model("") == "gemini-nano-banana-3"
    assert resolve_gemini_image_model("gemini-nano-banana-3") == "gemini-nano-banana-3"
    assert resolve_gemini_image_model("gemini-3.1-flash-lite-image") == "gemini-3.1-flash-lite-image"
    # Deprecated & retired image models upgrade cleanly to gemini-nano-banana-3
    assert resolve_gemini_image_model("gemini-nano-banana-2.1") == "gemini-nano-banana-3"
    assert resolve_gemini_image_model("gemini-3-pro-image") == "gemini-nano-banana-3"
    assert resolve_gemini_image_model("gemini-3.1-flash-image") == "gemini-nano-banana-3"
    assert resolve_gemini_image_model("gemini-2.5-flash-image") == "gemini-nano-banana-3"
    assert resolve_gemini_image_model("gemini-2.0-flash") == "gemini-nano-banana-3"


def test_generate_text_only_sends_canonical_interactions_payload(monkeypatch) -> None:
    captured: dict[str, Any] = {}
    out_b64 = _make_sample_png_b64((80, 180, 120), (160, 90))

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        captured["timeout"] = timeout
        return _DummyResponse(
            200,
            {
                "id": "inter_urban_001",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {"type": "text", "text": "Rendered pedestrian historic street."},
                            {"type": "image", "mime_type": "image/png", "data": out_b64},
                        ],
                    }
                ],
            },
        )

    monkeypatch.setattr(requests, "post", _fake_post)
    engine = GeminiImageEngine(
        api_key="sk-test-unit-key",
        base_url="https://proxy.urban-test.local",
        model="gemini-nano-banana-3",
    )
    res = engine.generate(
        prompt="历史街区红砖骑楼微更新，首层咖啡馆与银杏步道",
        generation_mode="text_only",
        aspect_ratio="16:9",
        image_size="2K",
    )

    assert captured["url"] == "https://proxy.urban-test.local/v1beta/interactions"
    assert captured["headers"]["x-goog-api-key"] == "sk-test-unit-key"
    assert captured["headers"]["Api-Revision"] == API_REVISION_HEADER
    payload = captured["json"]
    assert payload["model"] == "gemini-nano-banana-3"
    assert len(payload["input"]) == 1
    assert payload["input"][0]["type"] == "text"
    assert "历史街区红砖骑楼微更新" in payload["input"][0]["text"]
    assert payload["response_format"] == {
        "type": "image",
        "mime_type": "image/png",
        "aspect_ratio": "16:9",
        "image_size": "2K",
    }
    assert res.image.size == (160, 90)
    assert res.interaction_id == "inter_urban_001"
    assert res.model == "gemini-nano-banana-3"
    assert res.generation_mode == "text_only"
    assert "pedestrian" in res.notes


def test_generate_gis_guided_attaches_base64_reference_image(tmp_path: Path, monkeypatch) -> None:
    captured: dict[str, Any] = {}
    ref_path = tmp_path / "gis_white_model.png"
    Image.new("RGB", (320, 240), (200, 210, 220)).save(ref_path, "PNG")
    out_b64 = _make_sample_png_b64((210, 140, 90), (320, 240))

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float):
        captured["json"] = json
        return _DummyResponse(
            200,
            {
                "id": "inter_gis_002",
                "output_image": {"mime_type": "image/png", "data": out_b64},
            },
        )

    monkeypatch.setattr(requests, "post", _fake_post)
    engine = GeminiImageEngine(api_key="sk-test-unit-key", model="gemini-3.1-flash-lite-image")
    res = engine.generate(
        prompt="寒地历史商业街区鸟瞰图，严格控制建筑高度不超过18m",
        reference_image=ref_path,
        generation_mode="gis_guided",
        aspect_ratio="4:3",
        image_size="1K",
    )

    inp = captured["json"]["input"]
    assert len(inp) == 2
    assert inp[0]["type"] == "text"
    assert "GIS" in inp[0]["text"] or "红线" in inp[0]["text"]
    assert inp[1]["type"] == "image"
    assert inp[1]["mime_type"] == "image/png"
    assert len(inp[1]["data"]) > 40
    assert res.image.size == (320, 240)
    assert res.generation_mode == "gis_guided"


def test_error_handling_for_invalid_key_and_rate_limit(monkeypatch) -> None:
    def _fake_401(url: str, **kwargs):
        return _DummyResponse(403, {"error": {"message": "API key not valid"}}, "API key not valid")

    monkeypatch.setattr(requests, "post", _fake_401)
    engine = GeminiImageEngine(api_key="bad_key")
    with pytest.raises(GeminiImageError) as exc_info:
        engine.generate(prompt="测试场景")
    assert "密钥" in str(exc_info.value) or "权限" in str(exc_info.value)

    def _fake_402(url: str, **kwargs):
        return _DummyResponse(402, {"error": {"message": "账户余额不足，请前往中转站充值"}}, "Payment Required")

    monkeypatch.setattr(requests, "post", _fake_402)
    with pytest.raises(GeminiImageError) as exc_402:
        engine.generate(prompt="测试余额不足")
    assert exc_402.value.status_code == 402
    assert exc_402.value.code == "insufficient_balance"
    assert "余额不足" in str(exc_402.value)

    def _fake_429(url: str, **kwargs):
        return _DummyResponse(429, {}, "")

    monkeypatch.setattr(requests, "post", _fake_429)
    with pytest.raises(GeminiImageError) as exc_429:
        engine.generate(prompt="测试场景")
    assert "配额" in str(exc_429.value) or "频繁" in str(exc_429.value)
    assert "请稍后再试" in str(exc_429.value)
    assert "Flash Lite" not in str(exc_429.value)


def test_generate_parses_billing_headers_and_sends_unique_idempotency_key(monkeypatch) -> None:
    seen_headers: list[dict[str, str]] = []
    out_b64 = _make_sample_png_b64((50, 140, 210), (128, 72))

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float):
        seen_headers.append(dict(headers))
        return _DummyResponse(
            200,
            {
                "id": f"inter_bill_{len(seen_headers)}",
                "output_image": {"mime_type": "image/png", "data": out_b64},
            },
            headers={
                "X-UD-Charged-Yuan": "0.3125",
                "X-UD-Balance-Yuan": "4.6875",
            },
        )

    monkeypatch.setattr(requests, "post", _fake_post)
    engine = GeminiImageEngine(
        api_key="sk-test-relay-key",
        base_url="https://relay.urban-test.local",
        model="gemini-nano-banana-3",
    )
    res1 = engine.generate(prompt="历史街区更新效果图一", generation_mode="text_only")
    res2 = engine.generate(prompt="历史街区更新效果图二", generation_mode="text_only")

    assert len(seen_headers) == 2
    key1 = seen_headers[0].get("Idempotency-Key", "")
    key2 = seen_headers[1].get("Idempotency-Key", "")
    assert key1.startswith("desk_") and len(key1) > len("desk_")
    assert key2.startswith("desk_") and len(key2) > len("desk_")
    assert key1 != key2
    assert res1.metadata["charged_yuan"] == "0.3125"
    assert res1.metadata["balance_yuan"] == "4.6875"
    assert res2.metadata["charged_yuan"] == "0.3125"
    assert res2.metadata["balance_yuan"] == "4.6875"


def test_probe_connection_and_configured_check(monkeypatch) -> None:
    monkeypatch.setattr("src.engines.gemini_image_engine.get_effective_setting", lambda k, fb="": "")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert is_gemini_image_configured() is False

    def _fake_get(url: str, *, headers: dict[str, str], timeout: float):
        assert "/v1beta/models/gemini-nano-banana-3" in url
        assert headers["x-goog-api-key"] == "sk-test-probe-key"
        return _DummyResponse(200, {"name": "models/gemini-nano-banana-3", "balance_yuan": "5.60"})

    monkeypatch.setattr(requests, "get", _fake_get)
    probe = probe_gemini_image_connection(
        api_key="sk-test-probe-key",
        base_url="https://generativelanguage.googleapis.com",
        model="gemini-nano-banana-3",
    )
    assert probe["ok"] is True
    assert probe["reachable"] is True
    assert probe["model"] == "gemini-nano-banana-3"
    assert probe["balance_yuan"] == "5.60"
    assert "¥5.60" in probe["message"]


def test_generate_verbatim_prompt_and_flexible_reference(tmp_path: Path, monkeypatch) -> None:
    payloads: list[dict[str, Any]] = []
    ref_path = tmp_path / "sketch.png"
    Image.new("RGB", (160, 120), (240, 240, 240)).save(ref_path, "PNG")
    out_b64 = _make_sample_png_b64((90, 130, 170), (120, 160))

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float):
        payloads.append(json)
        return _DummyResponse(200, {"id": f"inter_v_{len(payloads)}", "output_image": {"data": out_b64}})

    monkeypatch.setattr(requests, "post", _fake_post)
    engine = GeminiImageEngine(api_key="sk-test-unit-key", model="gemini-nano-banana-3")

    raw_prompt = "极简混凝土滨水书屋，水彩手绘表现，阴天柔和漫射光"
    # 1) Pure text verbatim passthrough (zero boilerplate prefix)
    engine.generate(
        prompt=raw_prompt,
        generation_mode="text_only",
        aspect_ratio="3:4",
        image_size="1K",
        verbatim_prompt=True,
    )
    assert payloads[0]["input"][0]["text"] == raw_prompt
    assert payloads[0]["response_format"]["aspect_ratio"] == "3:4"

    # 2) Reference image with strict_reference=False -> verbatim prompt + attached image
    engine.generate(
        prompt=raw_prompt,
        reference_image=ref_path,
        generation_mode="photo_guided",
        aspect_ratio="9:16",
        image_size="2K",
        verbatim_prompt=True,
        strict_reference=False,
    )
    assert payloads[1]["input"][0]["text"] == raw_prompt
    assert len(payloads[1]["input"]) == 2
    assert payloads[1]["response_format"]["aspect_ratio"] == "9:16"

    # 3) Reference image with strict_reference=True -> concise neutral anchor + exact prompt
    engine.generate(
        prompt=raw_prompt,
        reference_image=ref_path,
        generation_mode="gis_guided",
        verbatim_prompt=True,
        strict_reference=True,
    )
    assert payloads[2]["input"][0]["text"].endswith(raw_prompt)
    assert "违章超高" not in payloads[2]["input"][0]["text"]


def test_generate_multi_reference_images_and_refine_mode(tmp_path: Path, monkeypatch) -> None:
    payloads: list[dict[str, Any]] = []
    refs = []
    for idx in range(5):
        p = tmp_path / f"ref_{idx}.png"
        Image.new("RGB", (160, 120), (40 * idx, 80, 160)).save(p, "PNG")
        refs.append(p)
    out_b64 = _make_sample_png_b64((100, 150, 200), (160, 90))

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float):
        payloads.append(json)
        return _DummyResponse(200, {"id": f"inter_m_{len(payloads)}", "output_image": {"data": out_b64}})

    monkeypatch.setattr(requests, "post", _fake_post)
    engine = GeminiImageEngine(api_key="sk-test-unit-key", model="gemini-nano-banana-3")

    # 1) Multi-reference images (Nano Banana 3 accepts up to 14 refs)
    engine.generate(
        prompt="图1定构图，图2定木构材质",
        reference_image=refs[0],
        reference_images=refs[1:],
        generation_mode="photo_guided",
        verbatim_prompt=True,
        strict_reference=False,
    )
    img_blocks = [b for b in payloads[0]["input"] if b["type"] == "image"]
    assert len(img_blocks) == 5
    assert payloads[0]["input"][0]["text"] == "图1定构图，图2定木构材质"

    # 2) Stateless iterative refine mode attaches source image + targeted edit instruction
    engine.generate(
        prompt="把前景行道树换成银杏，天空改成雨后黄昏",
        reference_image=refs[0],
        generation_mode="text_only",
        refine_mode=True,
    )
    assert len(payloads[1]["input"]) == 2
    assert "微调" in payloads[1]["input"][0]["text"]
    assert "把前景行道树换成银杏" in payloads[1]["input"][0]["text"]


def test_extract_402_details_uses_10000_micro_yuan_scale(tmp_path: Path, monkeypatch) -> None:
    from src.engines.gemini_video_engine import GeminiVideoEngine, GeminiVideoError

    relay_engine = GeminiImageEngine(
        api_key="ud_live_example_key",
        base_url="https://draw.239020.xyz",
        model="gemini-nano-banana-3",
    )
    custom_engine = GeminiImageEngine(
        api_key="sk-test-custom-gateway",
        base_url="https://custom-proxy.example.org",
        model="gemini-nano-banana-3",
    )

    # 1) Relay scales prehold_micro & balance_micro using 10,000 micro_yuan = ¥1.00
    monkeypatch.setattr(
        requests,
        "post",
        lambda url, **kw: _DummyResponse(
            402,
            {
                "error": {
                    "code": "INSUFFICIENT_BALANCE",
                    "message": "余额不足",
                    "prehold_micro": 4500,
                    "balance_micro": 1200,
                }
            },
            "Payment Required",
        ),
    )
    with pytest.raises(GeminiImageError) as exc_info:
        relay_engine.generate(prompt="测试 prehold_micro 换算")
    assert exc_info.value.status_code == 402
    assert exc_info.value.code == "insufficient_balance"
    assert exc_info.value.details["required_prehold_yuan"] == "0.45"
    assert exc_info.value.details["balance_yuan"] == "0.12"
    assert exc_info.value.details["prehold_micro"] == 4500
    assert exc_info.value.details["balance_micro"] == 1200

    # 2) Non-relay third-party gateway MUST NOT assume 10,000 scale on micro fields
    with pytest.raises(GeminiImageError) as exc_custom:
        custom_engine.generate(prompt="测试第三方网关不误缩放")
    assert exc_custom.value.status_code == 402
    assert "required_prehold_yuan" not in exc_custom.value.details
    assert "balance_yuan" not in exc_custom.value.details

    # 3) required_micro alone converts accurately on relay
    monkeypatch.setattr(
        requests,
        "post",
        lambda url, **kw: _DummyResponse(
            402,
            {
                "error": {
                    "code": "INSUFFICIENT_BALANCE",
                    "message": "余额不足",
                    "required_micro": 12500,
                }
            },
            "Payment Required",
        ),
    )
    with pytest.raises(GeminiImageError) as exc_req:
        relay_engine.generate(prompt="测试 required_micro 换算")
    assert exc_req.value.status_code == 402
    assert exc_req.value.details["required_prehold_yuan"] == "1.25"

    # 4) Malformed / bool / negative / float / overflow prehold_micro falls back to valid required_micro
    for bad_prehold, good_req, expected_yuan in (
        (True, 12500, "1.25"),
        (False, "8000", "0.80"),
        (-4500, 4550, "0.46"),
        ("not-a-number", 9999, "1.00"),
        (4500.5, 500, "0.05"),
        (2**53, "0", "0.00"),
    ):
        monkeypatch.setattr(
            requests,
            "post",
            lambda url, _bp=bad_prehold, _gr=good_req, **kw: _DummyResponse(
                402,
                {
                    "error": {
                        "code": "INSUFFICIENT_BALANCE",
                        "message": "余额不足",
                        "prehold_micro": _bp,
                        "required_micro": _gr,
                        "balance_micro": True,
                    }
                },
                "Payment Required",
            ),
        )
        with pytest.raises(GeminiImageError) as exc_fb:
            relay_engine.generate(prompt="测试非法 prehold_micro 回退")
        assert exc_fb.value.details["required_prehold_yuan"] == expected_yuan
        assert "balance_yuan" not in exc_fb.value.details

    # 5) Empty-body 402 fallback copy is relay-scoped
    monkeypatch.setattr(requests, "post", lambda url, **kw: _DummyResponse(402, {}, ""))
    with pytest.raises(GeminiImageError) as exc_empty_relay:
        relay_engine.generate(prompt="测试空响应回退文案")
    assert str(exc_empty_relay.value) == "账户余额不足，请先在极研充值后重试。"

    with pytest.raises(GeminiImageError) as exc_empty_custom:
        custom_engine.generate(prompt="测试非中转空响应回退文案")
    assert str(exc_empty_custom.value) == "账户余额不足，请充值后重试。"

    # 6) Video engine passes on_relay cleanly for 10,000 scale + fallback copy
    monkeypatch.setattr(
        "src.engines.gemini_video_engine.requests.post",
        lambda url, **kw: _DummyResponse(
            402,
            {"error": {"code": "INSUFFICIENT_BALANCE", "prehold_micro": 65000, "balance_micro": 12000}},
            "",
        ),
    )
    relay_vid = GeminiVideoEngine(api_key="ud_live_example_key", base_url="https://draw.jiyan.ink")
    with pytest.raises(GeminiVideoError) as exc_vid_relay:
        relay_vid.generate("Aerial street walk", tmp_path / "v1.mp4")
    assert str(exc_vid_relay.value) == "账户余额不足，请先在极研充值后重试。"
    assert exc_vid_relay.value.details["required_prehold_yuan"] == "6.50"
    assert exc_vid_relay.value.details["balance_yuan"] == "1.20"

    custom_vid = GeminiVideoEngine(api_key="sk-test-custom-gateway", base_url="https://custom-proxy.example.org")
    with pytest.raises(GeminiVideoError) as exc_vid_custom:
        custom_vid.generate("Aerial street walk", tmp_path / "v2.mp4")
    assert str(exc_vid_custom.value) == "账户余额不足，请充值后重试。"
    assert "required_prehold_yuan" not in exc_vid_custom.value.details
    assert "balance_yuan" not in exc_vid_custom.value.details


def test_relay_image_generate_strips_previous_interaction_id(monkeypatch) -> None:
    payloads: list[dict[str, Any]] = []
    out_b64 = _make_sample_png_b64((70, 140, 190), (128, 72))

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float):
        payloads.append(json)
        return _DummyResponse(
            200,
            {
                "id": f"inter_out_{len(payloads)}",
                "output_image": {"mime_type": "image/png", "data": out_b64},
            },
        )

    monkeypatch.setattr(requests, "post", _fake_post)

    base_img = Image.new("RGB", (128, 72), (100, 110, 120))
    mask_img = Image.new("RGB", (128, 72), (255, 255, 255))

    # 1) Relay target (draw.239020.xyz + ud_live_test_key) MUST strip previous_interaction_id in all modes
    relay_engine = GeminiImageEngine(
        api_key="ud_live_example_key",
        base_url="https://draw.239020.xyz",
        model="gemini-nano-banana-3",
    )
    relay_engine.generate(
        prompt="历史街区微更新",
        generation_mode="text_only",
        previous_interaction_id="inter_prev_123",
    )
    assert "previous_interaction_id" not in payloads[-1]

    relay_engine.generate(
        prompt="重绘天空",
        reference_image=base_img,
        mask_image=mask_img,
        studio_mode="inpaint",
        previous_interaction_id="inter_prev_123",
    )
    assert "previous_interaction_id" not in payloads[-1]

    relay_engine.generate(
        prompt="拆分前景建筑与背景",
        studio_mode="layer_decompose",
        layer_count=3,
        previous_interaction_id="inter_prev_123",
    )
    assert "previous_interaction_id" not in payloads[-1]

    # 2) Single-condition relay detection (draw.jiyan.ink + ud_dev_, host-only, key-only) MUST strip
    for base_url, api_key in (
        ("https://draw.jiyan.ink", "ud_dev_test_key"),
        ("https://draw.jiyan.ink", "AIzaSy_test"),
        ("https://custom-mirror.example.org", "ud_live_test_key"),
        ("https://custom-mirror.example.org", "ud_dev_test_key"),
    ):
        eng = GeminiImageEngine(api_key=api_key, base_url=base_url, model="gemini-nano-banana-3")
        eng.generate(
            prompt="单条件中转剥离测试",
            generation_mode="text_only",
            previous_interaction_id="inter_prev_single",
        )
        assert "previous_interaction_id" not in payloads[-1], (base_url, api_key)

    # 3) Direct Google API (generativelanguage.googleapis.com + AIzaSy_test) MUST preserve previous_interaction_id
    direct_engine = GeminiImageEngine(
        api_key="AIzaSy_test",
        base_url="https://generativelanguage.googleapis.com",
        model="gemini-nano-banana-3",
    )
    direct_engine.generate(
        prompt="历史街区微更新",
        generation_mode="text_only",
        previous_interaction_id="inter_prev_123",
    )
    assert payloads[-1]["previous_interaction_id"] == "inter_prev_123"

    direct_engine.generate(
        prompt="重绘天空",
        reference_image=base_img,
        mask_image=mask_img,
        studio_mode="inpaint",
        previous_interaction_id="inter_prev_123",
    )
    assert payloads[-1]["previous_interaction_id"] == "inter_prev_123"

    direct_engine.generate(
        prompt="拆分前景建筑与背景",
        studio_mode="layer_decompose",
        layer_count=3,
        previous_interaction_id="inter_prev_123",
    )
    assert payloads[-1]["previous_interaction_id"] == "inter_prev_123"

    # 4) Custom non-relay third-party gateway MUST preserve previous_interaction_id
    custom_engine = GeminiImageEngine(
        api_key="sk-test-third-party",
        base_url="https://custom-proxy.example.org",
        model="gemini-nano-banana-3",
    )
    custom_engine.generate(
        prompt="第三方网关保留链式调用",
        generation_mode="text_only",
        previous_interaction_id="inter_prev_custom",
    )
    assert payloads[-1]["previous_interaction_id"] == "inter_prev_custom"


def _decode_input_image(block: dict[str, Any]) -> Image.Image:
    raw = base64.b64decode(block["data"])
    with Image.open(BytesIO(raw)) as im:
        return im.convert("RGB").copy()


def test_generate_with_style_anchor_and_gis_base_orders_refs_and_injects_directive(
    tmp_path: Path, monkeypatch
) -> None:
    payloads: list[dict[str, Any]] = []
    gis_wm_path = tmp_path / "gis_white_model.png"
    anchor_path = tmp_path / "style_anchor.png"
    extra_ref_path = tmp_path / "extra_detail.png"
    Image.new("RGB", (160, 120), (220, 220, 220)).save(gis_wm_path, "PNG")
    Image.new("RGB", (120, 90), (180, 90, 40)).save(anchor_path, "PNG")
    Image.new("RGB", (100, 80), (40, 140, 100)).save(extra_ref_path, "PNG")
    out_b64 = _make_sample_png_b64((90, 150, 200), (160, 90))

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float):
        payloads.append(json)
        return _DummyResponse(
            200,
            {"id": f"inter_anchor_{len(payloads)}", "output_image": {"mime_type": "image/png", "data": out_b64}},
        )

    monkeypatch.setattr(requests, "post", _fake_post)
    engine = GeminiImageEngine(api_key="sk-test-unit-key", model="gemini-nano-banana-3")

    user_prompt = "商业街区滨水广场人视视角，保留原有红砖与玻璃幕墙语言"
    res = engine.generate(
        prompt=user_prompt,
        reference_image=gis_wm_path,
        style_anchor_image=anchor_path,
        generation_mode="gis_guided",
        verbatim_prompt=True,
        strict_reference=True,
    )

    inp = payloads[0]["input"]
    assert len(inp) == 3
    assert inp[0]["type"] == "text"
    assert inp[1]["type"] == "image"
    assert inp[2]["type"] == "image"

    img1 = _decode_input_image(inp[1])
    img2 = _decode_input_image(inp[2])
    assert img1.size == (160, 120)
    assert img1.getpixel((80, 60)) == (220, 220, 220)
    assert img2.size == (120, 90)
    assert img2.getpixel((60, 45)) == (180, 90, 40)

    prompt_text = inp[0]["text"]
    assert "第 1 张" in prompt_text
    assert "空间透视" in prompt_text and "建筑体量" in prompt_text
    assert "第 2 张" in prompt_text
    assert "风格锚点" in prompt_text
    assert "材质" in prompt_text and "光影" in prompt_text
    assert prompt_text.endswith(user_prompt)
    assert "严格保持所附参考底图的建筑位置" not in prompt_text
    assert res.metadata["has_style_anchor"] is True

    # Additional refs follow after Image 1 (GIS base) and Image 2 (Style Anchor)
    res_multi = engine.generate(
        prompt=user_prompt,
        reference_image=gis_wm_path,
        reference_images=[extra_ref_path],
        style_anchor_image=anchor_path,
        generation_mode="gis_guided",
        verbatim_prompt=True,
        strict_reference=True,
    )
    inp_multi = payloads[1]["input"]
    assert len(inp_multi) == 4
    assert _decode_input_image(inp_multi[1]).size == (160, 120)
    assert _decode_input_image(inp_multi[2]).size == (120, 90)
    assert _decode_input_image(inp_multi[3]).size == (100, 80)
    assert res_multi.metadata["has_style_anchor"] is True

    # refine_mode takes precedence over style anchor directive and must not upload anchor
    res_refine = engine.generate(
        prompt="把天空调整为黄昏暖光",
        reference_image=gis_wm_path,
        style_anchor_image=anchor_path,
        generation_mode="gis_guided",
        refine_mode=True,
    )
    assert len(payloads[2]["input"]) == 2
    assert payloads[2]["input"][1]["type"] == "image"
    assert _decode_input_image(payloads[2]["input"][1]).size == (160, 120)
    assert "微调" in payloads[2]["input"][0]["text"]
    assert "把天空调整为黄昏暖光" in payloads[2]["input"][0]["text"]
    assert res_refine.metadata["has_style_anchor"] is False


def test_generate_with_style_anchor_text_only_attaches_anchor_as_image_1(
    tmp_path: Path, monkeypatch
) -> None:
    captured: dict[str, Any] = {}
    anchor_path = tmp_path / "anchor_only.png"
    Image.new("RGB", (140, 100), (170, 110, 60)).save(anchor_path, "PNG")
    out_b64 = _make_sample_png_b64((120, 160, 210), (160, 90))

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float):
        captured["json"] = json
        return _DummyResponse(
            200,
            {"id": "inter_anchor_text_only", "output_image": {"mime_type": "image/png", "data": out_b64}},
        )

    monkeypatch.setattr(requests, "post", _fake_post)
    engine = GeminiImageEngine(api_key="sk-test-unit-key", model="gemini-nano-banana-3")

    user_prompt = "同方案东侧入口广场人视透视图，清晨柔和阳光"
    res = engine.generate(
        prompt=user_prompt,
        reference_image=None,
        style_anchor_image=anchor_path,
        generation_mode="text_only",
        verbatim_prompt=True,
    )

    inp = captured["json"]["input"]
    assert len(inp) == 2
    assert inp[0]["type"] == "text"
    assert inp[1]["type"] == "image"
    img1 = _decode_input_image(inp[1])
    assert img1.size == (140, 100)
    assert img1.getpixel((70, 50)) == (170, 110, 60)

    prompt_text = inp[0]["text"]
    assert "风格锚点" in prompt_text
    assert "材质" in prompt_text and "光影" in prompt_text
    assert "第 2 张" not in prompt_text
    assert "Generate a high-resolution" not in prompt_text
    assert prompt_text.endswith(user_prompt)
    assert res.metadata["has_style_anchor"] is True
    assert res.generation_mode == "text_only"


def test_generate_with_style_anchor_deduplicates_same_path_and_ignores_in_upscale(
    tmp_path: Path, monkeypatch
) -> None:
    payloads: list[dict[str, Any]] = []
    gis_wm_path = tmp_path / "same_base.png"
    anchor_path = tmp_path / "distinct_anchor.png"
    Image.new("RGB", (180, 120), (200, 205, 210)).save(gis_wm_path, "PNG")
    Image.new("RGB", (120, 90), (190, 80, 50)).save(anchor_path, "PNG")
    out_b64 = _make_sample_png_b64((100, 180, 140), (360, 240))

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float):
        payloads.append(json)
        return _DummyResponse(
            200,
            {"id": f"inter_dedup_{len(payloads)}", "output_image": {"mime_type": "image/png", "data": out_b64}},
        )

    monkeypatch.setattr(requests, "post", _fake_post)
    engine = GeminiImageEngine(api_key="sk-test-unit-key", model="gemini-nano-banana-3")

    # 1) Same file path for reference_image and style_anchor_image MUST NOT duplicate image blocks
    res_same = engine.generate(
        prompt="同一张底图不重复发送",
        reference_image=gis_wm_path,
        style_anchor_image=str(gis_wm_path),
        generation_mode="gis_guided",
        verbatim_prompt=True,
        strict_reference=True,
    )
    inp_same = payloads[0]["input"]
    img_blocks_same = [b for b in inp_same if b["type"] == "image"]
    assert len(inp_same) == 2
    assert len(img_blocks_same) == 1
    assert "第 2 张" not in inp_same[0]["text"]
    assert res_same.metadata["has_style_anchor"] is False

    # 2) In studio_mode="upscale", style_anchor_image MUST be ignored (single image only, no text)
    res_up = engine.generate(
        prompt="无损超分",
        reference_image=gis_wm_path,
        style_anchor_image=anchor_path,
        studio_mode="upscale",
        image_size="2K",
    )
    inp_up = payloads[1]["input"]
    assert len(inp_up) == 1
    assert inp_up[0]["type"] == "image"
    assert _decode_input_image(inp_up[0]).size == (180, 120)
    assert res_up.metadata["has_style_anchor"] is False


def test_generate_with_style_anchor_edge_cases_dedup_max_refs_and_other_modes(
    tmp_path: Path, monkeypatch
) -> None:
    payloads: list[dict[str, Any]] = []
    out_b64 = _make_sample_png_b64((95, 145, 195), (160, 90))

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float):
        payloads.append(json)
        return _DummyResponse(
            200,
            {"id": f"inter_edge_{len(payloads)}", "output_image": {"mime_type": "image/png", "data": out_b64}},
        )

    monkeypatch.setattr(requests, "post", _fake_post)
    engine = GeminiImageEngine(api_key="sk-test-unit-key", model="gemini-nano-banana-3")

    # 1) PIL.Image identity dedup & bytes/bytearray value dedup & empty bytes treated as unset
    pil_base = Image.new("RGB", (110, 90), (150, 160, 170))
    res_pil_same = engine.generate(
        prompt="同 PIL 实例不重复",
        reference_image=pil_base,
        style_anchor_image=pil_base,
        generation_mode="gis_guided",
        verbatim_prompt=True,
    )
    assert len(payloads[-1]["input"]) == 2
    assert res_pil_same.metadata["has_style_anchor"] is False

    buf = BytesIO()
    pil_base.save(buf, format="PNG")
    raw_bytes = buf.getvalue()
    res_bytes_same = engine.generate(
        prompt="同 bytes/bytearray 不重复",
        reference_image=raw_bytes,
        style_anchor_image=bytearray(raw_bytes),
        generation_mode="gis_guided",
        verbatim_prompt=True,
    )
    assert len(payloads[-1]["input"]) == 2
    assert res_bytes_same.metadata["has_style_anchor"] is False

    res_empty_bytes = engine.generate(
        prompt="空字节锚点视作未设置",
        reference_image=None,
        style_anchor_image=b"",
        generation_mode="text_only",
        verbatim_prompt=True,
    )
    assert len(payloads[-1]["input"]) == 1
    assert res_empty_bytes.metadata["has_style_anchor"] is False

    res_empty_ba = engine.generate(
        prompt="空 bytearray 锚点视作未设置",
        reference_image=None,
        style_anchor_image=bytearray(),
        generation_mode="text_only",
        verbatim_prompt=True,
    )
    assert len(payloads[-1]["input"]) == 1
    assert res_empty_ba.metadata["has_style_anchor"] is False

    # 2) max_refs=14 boundary: 14 distinct refs + distinct anchor -> capped at 14 images with anchor at index 1
    ref_paths: list[Path] = []
    for idx in range(14):
        p = tmp_path / f"ref14_{idx}.png"
        Image.new("RGB", (80 + idx, 60), (idx * 15, 100, 180)).save(p, "PNG")
        ref_paths.append(p)
    anchor_14 = tmp_path / "anchor_14.png"
    Image.new("RGB", (123, 77), (210, 70, 30)).save(anchor_14, "PNG")

    res_max = engine.generate(
        prompt="满额 14 参考图时锚点置入图 2 且总数截断至 14",
        reference_image=ref_paths[0],
        reference_images=ref_paths[1:],
        style_anchor_image=anchor_14,
        generation_mode="gis_guided",
        verbatim_prompt=True,
    )
    img_blocks_max = [b for b in payloads[-1]["input"] if b["type"] == "image"]
    assert len(img_blocks_max) == 14
    assert _decode_input_image(img_blocks_max[0]).size == (80, 60)
    assert _decode_input_image(img_blocks_max[1]).size == (123, 77)
    assert _decode_input_image(img_blocks_max[2]).size == (81, 60)
    assert res_max.metadata["has_style_anchor"] is True

    # 3) Non-generate studio modes must ignore style_anchor_image and report has_style_anchor is False
    base_path = ref_paths[0]
    mask_img = Image.new("RGB", (80, 60), (255, 255, 255))

    res_inpaint = engine.generate(
        prompt="仅重绘局部天空",
        reference_image=base_path,
        mask_image=mask_img,
        style_anchor_image=anchor_14,
        studio_mode="inpaint",
    )
    assert len([b for b in payloads[-1]["input"] if b["type"] == "image"]) == 2
    assert res_inpaint.metadata["has_style_anchor"] is False

    for mode_name in ("transparent", "segment", "layer_decompose", "svg_layering"):
        res_mode = engine.generate(
            prompt=f"测试 {mode_name} 模式忽略风格锚点",
            reference_image=base_path,
            style_anchor_image=anchor_14,
            studio_mode=mode_name,
        )
        img_blocks_mode = [b for b in payloads[-1]["input"] if b["type"] == "image"]
        assert len(img_blocks_mode) == 1, mode_name
        assert _decode_input_image(img_blocks_mode[0]).size == (80, 60), mode_name
        assert res_mode.metadata["has_style_anchor"] is False, mode_name
