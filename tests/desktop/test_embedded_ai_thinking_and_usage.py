"""Tests for UrbanDraw text-model catalog, per-model official thinking depth, Copilot SSE metadata, and Agent thinking forwarding."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx
import pytest

from desktop.backend import main as backend_main
from desktop.backend.harness_core.agent_loop import AutonomousAgentRuntime
from desktop.backend.harness_core.gateway import call_tool_chat_turn
from desktop.backend.harness_r0 import provider as r0_provider
from desktop.backend.routers import copilot, urban_draw
from desktop.backend.routers.urban_draw_chat_sync import (
    cloud_messages_to_copilot_history,
    sanitize_copilot_session_for_cloud,
)
from src.config import user_settings
from src.core import runtime_adapter, spatial_engine_v2 as spatial_v2
from src.engines import llm_engine


def _make_demo_token(prefix: str, tag: str) -> str:
    return f"{prefix}_example_{tag}"


def _parse_sse_frames(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    cur_event = "message"
    for line in raw_text.splitlines():
        s = line.strip()
        if not s:
            cur_event = "message"
            continue
        if s.startswith("event:"):
            cur_event = s[6:].strip()
        elif s.startswith("data:"):
            data_str = s[5:].strip()
            if data_str == "[DONE]":
                break
            frames.append((cur_event, json.loads(data_str)))
    return frames


def _fake_httpx_response(
    status_code: int = 200,
    json_data: dict[str, Any] | None = None,
    url: str = "https://draw.jiyan.ink/api/payment/products",
) -> httpx.Response:
    content = json.dumps(json_data, ensure_ascii=False).encode("utf-8") if json_data is not None else b""
    req = httpx.Request("GET", url)
    return httpx.Response(
        status_code=status_code,
        content=content,
        headers={"content-type": "application/json"},
        request=req,
    )


@pytest.fixture(autouse=True)
def _reset_caches():
    urban_draw.clear_text_models_cache()
    urban_draw.clear_urban_draw_session(reset_orders=True)
    yield
    urban_draw.clear_text_models_cache()
    urban_draw.clear_urban_draw_session(reset_orders=True)


def test_text_models_endpoint_fallback_and_live_cache(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    monkeypatch.setattr(backend_main, "_warmup_spatial_engine_bg", lambda: None)
    monkeypatch.setattr(urban_draw, "_upstream_request", lambda *a, **kw: (_ for _ in ()).throw(httpx.ConnectError("offline")))

    app = backend_main.create_app()
    client = TestClient(app)

    res = client.get("/api/urban-draw/text-models")
    assert res.status_code == 200
    body = res.json()
    assert body["source"] == "fallback"
    models = {m["id"]: m for m in body["text_models"]}
    assert len(models) == 11

    # Verify exact official per-model tier counts & defaults (zero fabricated tiers)
    assert [t["value"] for t in models["gemini-helium"]["thinking_levels"]] == [
        "minimal", "low", "medium", "high", "xhigh",
    ]
    assert models["gemini-helium"]["default_thinking_level"] == "high"
    assert models["gemini-helium"]["thinking_control"] == "level"

    assert [t["value"] for t in models["gemini-4-neon"]["thinking_levels"]] == [
        "low", "medium", "high", "xhigh",
    ]
    assert models["gemini-4-neon"]["default_thinking_level"] == "high"

    for m_id, expected_default in (
        ("gemini-4-carbon", "medium"),
        ("gemini-3.8-flash", "medium"),
        ("gemini-3.1-pro-preview", "high"),
    ):
        assert [t["value"] for t in models[m_id]["thinking_levels"]] == ["low", "medium", "high"]
        assert models[m_id]["default_thinking_level"] == expected_default

    for m_id, expected_default in (
        ("gemini-3.6-flash", "medium"),
        ("gemini-3.5-flash-lite", "minimal"),
        ("gemini-3.1-flash-lite", "minimal"),
        ("gemini-3-flash-preview", "high"),
    ):
        assert [t["value"] for t in models[m_id]["thinking_levels"]] == ["minimal", "low", "medium", "high"]
        assert models[m_id]["default_thinking_level"] == expected_default

    assert models["gemini-2.5-flash-lite"]["thinking_control"] == "budget"
    assert models["gemini-2.5-flash-lite"]["default_thinking_level"] == "off"
    assert [(t["value"], t["wire_key"], t["wire_value"], t["include_thoughts"]) for t in models["gemini-2.5-flash-lite"]["thinking_levels"]] == [
        ("off", "thinkingBudget", 0, False),
        ("dynamic", "thinkingBudget", -1, True),
    ]

    assert models["deepseek-flash"]["thinking_control"] == "effort"
    assert models["deepseek-flash"]["default_thinking_level"] == "high"
    assert [t["value"] for t in models["deepseek-flash"]["thinking_levels"]] == [
        "none", "low", "high", "max",
    ]

    # Live fetch populates short TTL cache and avoids duplicate upstream calls
    live_calls = 0

    def _fake_live(method: str, path: str, **kwargs):
        nonlocal live_calls
        live_calls += 1
        assert method == "GET" and path == "/api/payment/products"
        return _fake_httpx_response(
            200,
            {
                "status": "ok",
                "text_models": [
                    {
                        "id": "gemini-4-neon",
                        "shortLabel": "Gemini 4 Neon Live",
                        "label": "Gemini 4 Neon Live",
                        "provider": "gemini",
                        "recommended": True,
                        "thinking_control": "level",
                        "default_thinking_level": "high",
                        "thinking_levels": [
                            {"value": "low", "label": "Low", "desc": "low", "wire_key": "thinkingLevel", "wire_value": "low", "include_thoughts": True, "is_default": False},
                            {"value": "medium", "label": "Medium", "desc": "med", "wire_key": "thinkingLevel", "wire_value": "medium", "include_thoughts": True, "is_default": False},
                            {"value": "high", "label": "High", "desc": "high", "wire_key": "thinkingLevel", "wire_value": "high", "include_thoughts": True, "is_default": True},
                            {"value": "xhigh", "label": "X-High", "desc": "xhigh", "wire_key": "thinkingLevel", "wire_value": "xhigh", "include_thoughts": True, "is_default": False},
                        ],
                    }
                ],
            },
        )

    monkeypatch.setattr(urban_draw, "_upstream_request", _fake_live)
    r_live_1 = client.get("/api/urban-draw/text-models")
    r_live_2 = client.get("/api/urban-draw/text-models")
    assert r_live_1.status_code == 200 and r_live_2.status_code == 200
    assert r_live_1.json()["source"] == "live"
    assert r_live_1.json()["text_models"][0]["short_label"] == "Gemini 4 Neon Live"
    assert live_calls == 1


def test_thinking_effort_wire_mapping_and_model_whitelists() -> None:
    fn = urban_draw.normalize_text_model_thinking_effort

    # Helium: 5 tiers including minimal & xhigh (alias x-high normalized)
    assert fn("gemini-helium", "minimal", "urbandraw_relay") == "minimal"
    assert fn("gemini-helium", "xhigh", "urbandraw_relay") == "xhigh"
    assert fn("gemini-4-hydrogen", "x-high", "urbandraw_relay") == "xhigh"
    assert fn("gemini-helium", "max", "urbandraw_relay") is None

    # Neon: 4 tiers (low/medium/high/xhigh); minimal rejected -> None (omit)
    assert fn("gemini-4-neon", "low", "urbandraw_relay") == "low"
    assert fn("gemini-4-neon", "xhigh", "urbandraw_relay") == "xhigh"
    assert fn("gemini-4-neon", "minimal", "urbandraw_relay") is None

    # Carbon / 3.8 Flash / 3.1 Pro: 3 tiers only (no minimal, no xhigh)
    for model_id in ("gemini-4-carbon", "gemini-3.8-flash", "gemini-3.1-pro-preview"):
        assert fn(model_id, "low", "urbandraw_relay") == "low"
        assert fn(model_id, "medium", "urbandraw_relay") == "medium"
        assert fn(model_id, "high", "urbandraw_relay") == "high"
        assert fn(model_id, "minimal", "urbandraw_relay") is None
        assert fn(model_id, "xhigh", "urbandraw_relay") is None

    # 2.5 Flash-Lite: budget modes map off -> none, dynamic -> medium; xhigh/max rejected
    assert fn("gemini-2.5-flash-lite", "off", "urbandraw_relay") == "none"
    assert fn("gemini-2.5-flash-lite", "dynamic", "urbandraw_relay") == "medium"
    assert fn("gemini-2.5-flash-lite", "xhigh", "urbandraw_relay") is None
    assert fn("gemini-2.5-flash-lite", "max", "urbandraw_relay") is None

    # DeepSeek Flash: effort modes on BOTH UrbanDraw relay and direct DeepSeek API
    for prov in ("urbandraw_relay", "deepseek"):
        assert fn("deepseek-flash", "none", prov) == "none"
        assert fn("deepseek-flash", "low", prov) == "low"
        assert fn("deepseek-flash", "high", prov) == "high"
        assert fn("deepseek-flash", "max", prov) == "max"
        assert fn("deepseek-flash", "xhigh", prov) is None

    # Non-UrbanDraw / direct non-Gemini providers omit reasoning_effort cleanly
    assert fn("gemini-4-neon", "xhigh", "ollama") is None
    assert fn("gemini-4-neon", "xhigh", "custom_openai") is None
    assert fn("deepseek-flash", "high", "ollama") is None
    assert fn("deepseek-flash", "high", "custom_openai") is None
    assert fn("deepseek-chat", "high", "deepseek") is None

    # Expanded whitelists include all 11 official models
    for expected_id in (
        "deepseek-flash",
        "gemini-helium",
        "gemini-4-neon",
        "gemini-4-carbon",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3.1-pro-preview",
        "gemini-3-flash-preview",
        "gemini-2.5-flash-lite",
    ):
        assert expected_id in llm_engine.URBANDRAW_TEXT_MODELS
        assert expected_id in r0_provider._RELAY_MODELS
        assert llm_engine._resolve_api_model("https://draw.239020.xyz/v1/chat/completions", expected_id) == expected_id


def test_copilot_stream_forwards_model_thinking_thought_usage_and_temp_chat(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    monkeypatch.setattr(backend_main, "_warmup_spatial_engine_bg", lambda: None)
    monkeypatch.setattr(copilot, "get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr(copilot, "is_llm_configured", lambda: True)
    monkeypatch.setattr(llm_engine, "is_llm_configured", lambda: True)
    monkeypatch.setattr(llm_engine, "_augment_with_rag", lambda prompt, sys_p: sys_p)
    monkeypatch.setattr(llm_engine, "load_global_config", lambda: {})
    monkeypatch.setattr(
        user_settings,
        "get_effective_setting",
        lambda key, default="": llm_engine.URBANDRAW_LLM_ENDPOINT if key == "LLM_API_URL" else default,
    )
    monkeypatch.setattr(
        llm_engine,
        "resolve_llm_api_key_for_url",
        lambda url=None: _make_demo_token("ud_dev", "copilot_stream_tok"),
    )

    captured: list[dict[str, Any]] = []

    class _FakeStreamResp:
        status_code = 200
        headers = {"X-UD-Charged-Yuan": "0.0124"}

        def iter_lines(self):
            return iter([
                b'data: {"model":"gemini-4-neon","choices":[{"delta":{"reasoning_content":"\xe5\x85\x88\xe6\xa0\xb8\xe6\x9f\xa5\xe6\x97\xa5\xe7\x85\xa7\xe9\x97\xb4\xe8\xb7\x9d"}}]}',
                b'data: {"model":"gemini-4-neon","choices":[{"delta":{"content":"\xe6\x97\xa5\xe7\x85\xa7\xe6\xbb\xa1\xe8\xb6\xb3 2 \xe5\xb0\x8f\xe6\x97\xb6\xe3\x80\x82"}}]}',
                b'data: {"model":"gemini-4-neon","choices":[],"usage":{"prompt_tokens":238,"completion_tokens":82,"total_tokens":320,"completion_tokens_details":{"reasoning_tokens":63}}}',
                b"data: [DONE]",
            ])

    def _fake_post(url: str, headers: dict[str, str], json: dict[str, Any], timeout: Any, stream: bool = False):
        captured.append({"url": url, "json": dict(json), "stream": stream})
        return _FakeStreamResp()

    monkeypatch.setattr(llm_engine.requests, "post", _fake_post)

    app = backend_main.create_app()
    client = TestClient(app)

    with runtime_adapter.bind_project("copilot_think_proj"):
        # 1. Persistent turn with model + thinking_level="xhigh"
        r1 = client.post(
            "/api/v1/copilot/chat/stream",
            json={
                "message": "核查日照规范",
                "model": "gemini-4-neon",
                "thinking_level": "xhigh",
                "temp_chat": False,
            },
        )
        assert r1.status_code == 200
        assert captured[-1]["json"]["model"] == "gemini-4-neon"
        assert captured[-1]["json"]["reasoning_effort"] == "xhigh"
        assert captured[-1]["json"]["stream_options"] == {"include_usage": True}

        frames = _parse_sse_frames(r1.text)
        types = [d.get("type") for _, d in frames]
        assert "thought" in types
        assert "token" in types
        done_ev = [d for _, d in frames if d.get("type") == "done"][-1]
        assert done_ev["model"] == "gemini-4-neon"
        assert done_ev["thinking_level"] == "xhigh"
        assert done_ev["charged_yuan"] == "0.0124"
        assert done_ev["thought"] == "先核查日照间距"
        assert done_ev["usage"] == {
            "input_tokens": 238,
            "thought_tokens": 63,
            "output_tokens": 82,
            "total_tokens": 320,
        }
        # Missing cache_read_tokens must NOT be fabricated as 0
        assert "cache_read_tokens" not in done_ev["usage"]

        hist = client.get("/api/v1/copilot/history").json()["history"]
        assert len(hist) == 2
        ast_entry = hist[1]
        assert ast_entry["model"] == "gemini-4-neon"
        assert ast_entry["thinking_level"] == "xhigh"
        assert ast_entry["thought"] == "先核查日照间距"
        assert ast_entry["usage"]["thought_tokens"] == 63
        assert ast_entry["charged_yuan"] == "0.0124"

        # Cloud sync roundtrip preserves thought/usage/charged_yuan/model cleanly
        cloud_payload = sanitize_copilot_session_for_cloud("copilot_think_proj", hist)
        assert cloud_payload["model"] == "gemini-4-neon"
        assert cloud_payload["messages"][1]["thought"] == "先核查日照间距"
        assert cloud_payload["messages"][1]["usage"]["thought_tokens"] == 63
        assert cloud_payload["messages"][1]["charged_yuan"] == "0.0124"
        restored = cloud_messages_to_copilot_history(cloud_payload["messages"])
        assert restored[1]["thought"] == "先核查日照间距"
        assert restored[1]["usage"]["input_tokens"] == 238
        assert restored[1]["charged_yuan"] == "0.0124"

        # 2. Ephemeral temp_chat skips disk persistence & cloud sync, and rejects unsupported xhigh on carbon
        r2 = client.post(
            "/api/v1/copilot/chat/stream",
            json={
                "message": "临时提问不落盘",
                "model": "gemini-4-carbon",
                "thinking_level": "xhigh",
                "temp_chat": True,
            },
        )
        assert r2.status_code == 200
        assert captured[-1]["json"]["model"] == "gemini-4-carbon"
        assert "reasoning_effort" not in captured[-1]["json"]
        done_temp = [d for _, d in _parse_sse_frames(r2.text) if d.get("type") == "done"][-1]
        assert done_temp["temp_chat"] is True
        # History remains unchanged at 2 messages
        assert len(client.get("/api/v1/copilot/history").json()["history"]) == 2


def test_agent_gateway_and_loop_forward_thinking_level_thought_and_breakdown(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    monkeypatch.setattr(backend_main, "_warmup_spatial_engine_bg", lambda: None)
    dev_tok = _make_demo_token("ud_dev", "agent_thinking_tok")
    urban_draw.post_urban_draw_session(
        urban_draw.UrbanDrawSessionPayload(
            device_token=dev_tok,
            device_id="dev_think_01",
            api_base_url="https://draw.239020.xyz",
            web_base_url="https://draw.jiyan.ink",
        )
    )

    sent_payloads: list[dict[str, Any]] = []

    def _make_conn_class():
        class _FakeConn:
            def __init__(self, host, port, timeout=None):
                self.host = host
                self.port = port

            def request(self, method, path, body, headers):
                sent_payloads.append(json.loads(body.decode("utf-8")))

            def getresponse(self):
                raw = json.dumps(
                    {
                        "model": sent_payloads[-1]["model"],
                        "usage": {
                            "prompt_tokens": 310,
                            "completion_tokens": 140,
                            "total_tokens": 450,
                            "prompt_tokens_details": {"cached_tokens": 120},
                            "completion_tokens_details": {"reasoning_tokens": 95},
                        },
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "reasoning_content": "先检查地块容积率与控规边界。",
                                    "content": "已完成体块与法规初步研判。",
                                },
                                "finish_reason": "stop",
                            }
                        ],
                    },
                    ensure_ascii=False,
                ).encode("utf-8")

                class _Resp:
                    status = 200

                    def read(self, _n: int = -1) -> bytes:
                        return raw

                    def getheader(self, name: str, default=None):
                        if name.lower() == "x-ud-charged-yuan":
                            return "0.0085"
                        return default

                return _Resp()

            def close(self):
                pass

        return _FakeConn

    # 1. Direct call_tool_chat_turn forwards reasoning_effort, extracts thought_tokens & reasoning_content
    with patch("http.client.HTTPSConnection", _make_conn_class()):
        res = call_tool_chat_turn(
            messages=[{"role": "user", "content": "评估容积率"}],
            provider_mode="urbandraw_relay",
            model="gemini-4-neon",
            thinking_level="xhigh",
            opt_in=True,
            public_data=True,
        )
    assert sent_payloads[-1]["model"] == "gemini-4-neon"
    assert sent_payloads[-1]["reasoning_effort"] == "xhigh"
    assert res["reasoning_content"] == "先检查地块容积率与控规边界。"
    assert res["usage"] == {
        "input_tokens": 310,
        "output_tokens": 140,
        "cache_read_tokens": 120,
        "thought_tokens": 95,
        "total_tokens": 450,
    }
    assert res["actual_cost_yuan"] == 0.0085

    # 2. AutonomousAgentRuntime persists thinking_level, supports mid-session model/thinking override,
    # emits `thought` SSE event, and includes `usage` + `token_breakdown` + `actual_cost_yuan`
    engine = spatial_v2.SpatialEngineV2(tmp_path / "projects")
    pid = "agent_think_site"
    engine.create_project(pid, name="思考深度测试工程", city="成都", clone_default=False)
    folder = engine._project_dir(pid)

    runtime = AutonomousAgentRuntime(folder, pid, engine=engine)
    sess = runtime.create_session(
        mode="general",
        provider_mode="urbandraw_relay",
        model="gemini-4-neon",
        thinking_level="xhigh",
        allow_remote_summary=True,
        public_data_confirmed=True,
    )
    assert sess["model"] == "gemini-4-neon"
    assert sess["thinking_level"] == "xhigh"

    with patch("http.client.HTTPSConnection", _make_conn_class()):
        events1 = list(runtime.run_turn_events(sess["session_id"], message="第一轮深度推演"))

    ev_names = [e["event"] for e in events1]
    assert "thought" in ev_names
    thought_ev = next(e["data"] for e in events1 if e["event"] == "thought")
    assert thought_ev["thought"] == "先检查地块容积率与控规边界。"
    done1 = next(e["data"] for e in events1 if e["event"] == "turn_complete")
    assert done1["usage"] == {
        "input_tokens": 310,
        "cache_read_tokens": 120,
        "thought_tokens": 95,
        "output_tokens": 140,
        "total_tokens": 450,
    }
    assert done1["token_breakdown"] == done1["usage"]
    assert done1["actual_cost_yuan"] == 0.0085

    # Mid-session switch to gemini-2.5-flash-lite with dynamic -> maps to reasoning_effort="medium"
    with patch("http.client.HTTPSConnection", _make_conn_class()):
        events2 = list(
            runtime.run_turn_events(
                sess["session_id"],
                message="第二轮轻量复核",
                model="gemini-2.5-flash-lite",
                thinking_level="dynamic",
            )
        )
    assert sent_payloads[-1]["model"] == "gemini-2.5-flash-lite"
    assert sent_payloads[-1]["reasoning_effort"] == "medium"
    done2 = next(e["data"] for e in events2 if e["event"] == "turn_complete")
    assert done2["token_breakdown"]["thought_tokens"] == 190
    assert done2["token_breakdown"]["input_tokens"] == 620
    assert done2["actual_cost_yuan"] == 0.017


def test_nano_banana_catalog_forwards_per_thinking_pricing_and_prehold_maps(monkeypatch) -> None:
    from desktop.backend.routers import nano_banana

    nano_banana._clear_relay_pricing_cache()
    monkeypatch.setattr(
        nano_banana,
        "_resolve_studio_gemini_credentials",
        lambda: ("https://draw.239020.xyz", _make_demo_token("ud_dev", "nb_price_tok")),
    )

    class _FakeResp:
        status_code = 200

        @staticmethod
        def json() -> dict[str, Any]:
            return {
                "models": [
                    {
                        "id": "gemini-nano-banana-3",
                        "media_type": "image",
                        "available": True,
                        "allowed_sizes": ["1K", "2K"],
                        "default_thinking_level": "medium",
                        "estimated_yuan": {"1K": "0.31", "2K": "0.45"},
                        "prehold_micro": {"1K": 4500, "2K": 6500},
                        "estimated_yuan_by_thinking": {
                            "1K": {"minimal": "0.31", "medium": "0.70", "high": "0.99", "bogus": "1.23"},
                            "2K": {"minimal": "0.45", "medium": "0.84", "high": "bad"},
                        },
                        "prehold_micro_by_thinking": {
                            "1K": {"minimal": 4500, "medium": 8500, "high": 11500},
                        },
                        "prehold_micro_by_thinking_auto": {
                            "1K": {"minimal": 4500, "medium": 8500, "high": 28000, "extreme": 99999},
                            "2K": {"high": -5},
                        },
                    }
                ]
            }

    monkeypatch.setattr(nano_banana, "_fetch_relay_products_http", lambda *a, **kw: _FakeResp())
    try:
        cat = nano_banana.get_nano_banana_catalog()
        nb3 = next(m for m in cat["image_models"] if m["id"] == "gemini-nano-banana-3")
        assert cat["is_relay"] is True
        assert nb3["default_thinking_level"] == "medium"
        assert nb3["relay_estimated_yuan_by_thinking"] == {
            "1K": {"minimal": "0.31", "medium": "0.70", "high": "0.99"},
            "2K": {"minimal": "0.45", "medium": "0.84"},
        }
        assert nb3["relay_prehold_micro_by_thinking"] == {
            "1K": {"minimal": 4500, "medium": 8500, "high": 11500},
        }
        assert nb3["relay_prehold_micro_by_thinking_auto"] == {
            "1K": {"minimal": 4500, "medium": 8500, "high": 28000},
        }
    finally:
        nano_banana._clear_relay_pricing_cache()


def test_test_llm_and_test_image_never_leak_direct_keys_to_urbandraw_relay(monkeypatch) -> None:
    from desktop.backend.routers import system as sys_router
    import requests

    monkeypatch.setenv("DEEPSEEK_API_KEY", _make_demo_token("ds_env", "secret_key"))
    monkeypatch.setenv("GEMINI_API_KEY", _make_demo_token("AIza_env", "google_key"))
    monkeypatch.setattr(sys_router, "load_user_settings", lambda: {})

    calls: list[dict[str, Any]] = []

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict[str, Any], headers: dict[str, str] | None = None):
            self.status_code = status_code
            self._payload = payload
            self.headers = headers or {}

        def json(self) -> dict[str, Any]:
            return self._payload

    def _fake_get(url: str, headers: dict[str, str] | None = None, timeout: Any = None):
        calls.append({"method": "GET", "url": url, "headers": dict(headers or {})})
        return _FakeResp(200, {"balance_yuan": "12.34"}, {"X-UD-Balance-Yuan": "12.34"})

    def _fake_post(url: str, headers: dict[str, str] | None = None, json: dict[str, Any] | None = None, timeout: Any = None):
        calls.append({"method": "POST", "url": url, "headers": dict(headers or {}), "json": dict(json or {})})
        if (json or {}).get("model") == "bad-model":
            return _FakeResp(400, {"error": {"message": "Model Not Exist"}})
        return _FakeResp(200, {"choices": [{"message": {"content": "pong"}}]})

    monkeypatch.setattr(requests, "get", _fake_get)
    monkeypatch.setattr(requests, "post", _fake_post)

    # 1. UrbanDraw relay NOT logged in + DEEPSEEK_API_KEY present in env -> MUST fail closed (never send DEEPSEEK_API_KEY)
    r_unauth = sys_router.test_llm_connectivity(
        {"base_url": "https://draw.239020.xyz/v1/chat/completions", "model": "deepseek-flash", "api_key": ""}
    )
    assert r_unauth["ok"] is False
    assert r_unauth["status"] == "unconfigured"
    assert calls == []

    # 2. UrbanDraw relay logged in + DEEPSEEK_API_KEY present in env -> MUST send ud_dev_ device token
    dev_tok = _make_demo_token("ud_dev", "relay_probe_tok")
    urban_draw.post_urban_draw_session(
        urban_draw.UrbanDrawSessionPayload(
            device_token=dev_tok,
            device_id="dev_probe_01",
            api_base_url="https://draw.239020.xyz",
            web_base_url="https://draw.jiyan.ink",
        )
    )
    r_ok = sys_router.test_llm_connectivity(
        {"base_url": "https://draw.239020.xyz/v1/chat/completions", "model": "deepseek-flash", "api_key": ""}
    )
    assert r_ok["ok"] is True
    assert r_ok["balance_yuan"] == "12.34"
    assert calls[-1]["url"] == "https://draw.239020.xyz/v1/models"
    assert calls[-1]["headers"]["Authorization"] == f"Bearer {dev_tok}"

    # 3. Direct DeepSeek probe for deepseek-flash sends reasoning_effort="none" + thinking disabled
    r_ds = sys_router.test_llm_connectivity(
        {"base_url": "https://api.deepseek.com/chat/completions", "model": "deepseek-flash", "api_key": ""}
    )
    assert r_ds["ok"] is True
    assert calls[-1]["json"]["model"] == "deepseek-flash"
    assert calls[-1]["json"]["reasoning_effort"] == "none"
    assert calls[-1]["json"]["thinking"] == {"type": "disabled"}

    # 4. Direct DeepSeek error surfaces concise safe diagnostic message
    r_bad = sys_router.test_llm_connectivity(
        {"base_url": "https://api.deepseek.com/chat/completions", "model": "bad-model", "api_key": ""}
    )
    assert r_bad["ok"] is False
    assert "Model Not Exist" in r_bad["message"]

    # 5. test_image_connectivity MUST NOT leak AIza... GEMINI_API_KEY to UrbanDraw relay
    urban_draw.clear_urban_draw_session(reset_orders=True)
    monkeypatch.setattr(sys_router, "get_configured_gemini_api_key", lambda: _make_demo_token("AIza_env", "google_key"))
    monkeypatch.setattr(sys_router, "get_effective_setting", lambda k, d="": "https://draw.239020.xyz" if k == "GEMINI_API_BASE_URL" else d)
    r_img = sys_router.test_image_connectivity(
        {"image_provider": "gemini", "gemini_base_url": "https://draw.239020.xyz"}
    )
    assert r_img["ok"] is False
    assert r_img["status"] == "unconfigured"
    r_img_exp = sys_router.test_image_connectivity(
        {"image_provider": "gemini", "gemini_base_url": "https://draw.239020.xyz", "gemini_api_key": _make_demo_token("AIza", "manual")}
    )
    assert r_img_exp["ok"] is False
    assert "Google API Key" in r_img_exp["message"]


def test_deepseek_routing_in_copilot_and_agent_auto_mode(monkeypatch) -> None:
    from desktop.backend.harness_core import gateway

    monkeypatch.setattr(gateway, "_gemini_direct_is_configured", lambda: True)
    monkeypatch.setattr(gateway, "_relay_is_configured", lambda: False)
    monkeypatch.setattr(gateway, "_deepseek_is_configured", lambda: True)
    monkeypatch.setattr(gateway, "_deepseek_profile", lambda: ("api.deepseek.com", "deepseek-chat", "ds_key_synthetic_123456"))

    # auto + deepseek-flash MUST route to deepseek, NOT gemini_direct!
    prov, _tpl, _lb = gateway.resolve_agent_provider("auto", model="deepseek-flash")
    assert prov == "deepseek"

    # auto + gemini-helium with only deepseek configured falls back cleanly to deepseek-chat (no HTTP 400!)
    monkeypatch.setattr(gateway, "_gemini_direct_is_configured", lambda: False)
    captured_bodies: list[dict[str, Any]] = []

    class _FakeConn:
        def __init__(self, host, port, timeout=None):
            self.host = host

        def request(self, method, path, body, headers):
            captured_bodies.append(json.loads(body.decode("utf-8")))

        def getresponse(self):
            raw = json.dumps(
                {
                    "model": captured_bodies[-1]["model"],
                    "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                }
            ).encode("utf-8")

            class _Resp:
                status = 200

                def read(self, _n: int = -1) -> bytes:
                    return raw

                def getheader(self, _name: str, default=None):
                    return default

            return _Resp()

        def close(self):
            pass

    with patch("http.client.HTTPSConnection", _FakeConn):
        res_gem = gateway.call_tool_chat_turn(
            messages=[{"role": "user", "content": "hi"}],
            provider_mode="auto",
            model="gemini-helium",
            opt_in=True,
            public_data=True,
        )
        assert res_gem["provider"] == "deepseek"
        assert captured_bodies[-1]["model"] == "deepseek-chat"
        assert "reasoning_effort" not in captured_bodies[-1]

        res_ds = gateway.call_tool_chat_turn(
            messages=[{"role": "user", "content": "hi"}],
            provider_mode="auto",
            model="deepseek-flash",
            thinking_level="none",
            opt_in=True,
            public_data=True,
        )
        assert res_ds["provider"] == "deepseek"
        assert captured_bodies[-1]["model"] == "deepseek-flash"
        assert captured_bodies[-1]["reasoning_effort"] == "none"
        assert captured_bodies[-1]["thinking"] == {"type": "disabled"}

    # _resolve_api_model prevents sending gemini-* to api.deepseek.com in Copilot RAG stream
    assert llm_engine._resolve_api_model("https://api.deepseek.com/chat/completions", "gemini-helium") == "deepseek-chat"
    assert llm_engine._resolve_api_model("https://api.deepseek.com/chat/completions", "deepseek-flash") == "deepseek-flash"
