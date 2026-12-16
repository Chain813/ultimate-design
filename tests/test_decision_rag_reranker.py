"""Strict TDD tests for Gemini Decision 2 client, RAG reranker, Copilot citations, and AIGC quality gate."""

from __future__ import annotations

import base64
from io import BytesIO
import json
from pathlib import Path
import sys
from typing import Any

from fastapi.testclient import TestClient
import httpx
from PIL import Image
import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from desktop.backend.main import create_app
from desktop.backend.routers import urban_draw
from src.config import user_settings


def _synth_token(prefix: str, tag: str) -> str:
    """Build synthetic credentials dynamically without triggering secret scanners."""
    return f"{prefix}_example_{tag}"


def _make_png_bytes(color: tuple[int, int, int] = (40, 110, 180), size: tuple[int, int] = (64, 48)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _parse_sse_events(raw_text: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in raw_text.splitlines():
        s = line.strip()
        if s.startswith("data:"):
            payload_str = s[len("data:") :].strip()
            if payload_str and payload_str != "[DONE]":
                try:
                    obj = json.loads(payload_str)
                    if isinstance(obj, dict):
                        events.append(obj)
                except Exception:
                    pass
    return events


@pytest.fixture(autouse=True)
def _clean_decision_env(tmp_path: Path, monkeypatch):
    urban_draw.clear_urban_draw_session(reset_orders=True)
    for var in (
        "UD_DECISION_GATEWAY_URL",
        "DECISION_GATEWAY_URL",
        "UD_DECISION_PROXY_SECRET",
        "UD_DECISION_API_KEY",
        "UD_DECISION_MODEL",
        "UD_DECISION_RAG_MODE",
        "UD_DECISION_AIGC_MODE",
        "GEMINI_API_KEY",
        "GEMINI_API_BASE_URL",
        "UD_SESSION_TOKEN",
    ):
        monkeypatch.delenv(var, raising=False)
    cfg_dir = tmp_path / ".ultimatedesign"
    monkeypatch.setattr(user_settings, "SETTINGS_DIR", cfg_dir)
    monkeypatch.setattr(user_settings, "SETTINGS_FILE", cfg_dir / "config.json")
    yield
    urban_draw.clear_urban_draw_session(reset_orders=True)


# ─────────────────────────────────────────────────────────────
# 1. DecisionClient Gateway Resolution, No-Redirect, No-Retry, Strict Validation
# ─────────────────────────────────────────────────────────────


def test_decision_client_explicit_gateway_headers_and_no_redirect(monkeypatch) -> None:
    from src.engines.decision_client import DecisionClient, DecisionClientError

    monkeypatch.setenv("UD_DECISION_GATEWAY_URL", "https://edge-relay.example.com")
    monkeypatch.setenv("UD_DECISION_PROXY_SECRET", _synth_token("relay", "secret_val"))
    monkeypatch.setenv("UD_DECISION_API_KEY", _synth_token("goog", "key_val"))

    captured: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "answers": {
                    "ok": {"type": "noul", "noul": 0.91, "confidence": 0.91},
                },
                "usage": {
                    "total_input_tokens": 88,
                    "total_output_tokens": 0,
                    "total_tokens": 88,
                    "input_tokens_by_modality": [{"modality": "text", "tokens": 88}],
                },
            },
        )

    client = DecisionClient(transport=httpx.MockTransport(_handler))
    resp = client.decide(
        input_data="Local planning regulation text.",
        questions={"ok": {"type": "noul", "instructions": "Is this compliant?"}},
    )
    assert len(captured) == 1
    req = captured[0]
    assert str(req.url) == "https://edge-relay.example.com/v1beta/decisions"
    assert req.headers["x-relay-secret"] == _synth_token("relay", "secret_val")
    assert req.headers["x-goog-api-key"] == _synth_token("goog", "key_val")
    assert "authorization" not in {k.lower() for k in req.headers.keys()}
    assert resp.answers["ok"]["noul"] == pytest.approx(0.91)
    assert resp.usage.input_tokens == 88
    assert resp.usage.output_tokens == 0

    # 3xx redirect MUST NOT be followed and must raise DecisionClientError
    redirect_calls = 0

    def _redirect_handler(request: httpx.Request) -> httpx.Response:
        nonlocal redirect_calls
        redirect_calls += 1
        return httpx.Response(302, headers={"Location": "https://evil.example.org/steal"})

    redirect_client = DecisionClient(transport=httpx.MockTransport(_redirect_handler))
    with pytest.raises(DecisionClientError) as exc_info:
        redirect_client.decide(
            input_data="Check redirect handling.",
            questions={"ok": {"type": "noul", "instructions": "Ok?"}},
        )
    assert exc_info.value.status_code == 302
    assert redirect_calls == 1


def test_decision_client_urbandraw_relay_bearer_and_host_isolation(monkeypatch) -> None:
    from src.engines.decision_client import DecisionClient, DecisionConfigError, is_decision_configured

    dev_tok = _synth_token("ud_dev", "decision_token_01")
    live_tok = _synth_token("ud_live", "decision_live_02")
    manual_key = _synth_token("AIzaExample", "manual_key_03")

    # Connect in-memory UrbanDraw device session
    app = create_app()
    with TestClient(app) as api_client:
        res = api_client.post(
            "/api/urban-draw/session",
            json={"device_token": dev_tok, "device_id": "dev_dec_1", "email_masked": "u***@jiyan.ink"},
        )
        assert res.status_code == 200

        # Non-relay host MUST NOT receive ud_dev_ token
        monkeypatch.setenv("GEMINI_API_BASE_URL", "https://generativelanguage.googleapis.com")
        assert is_decision_configured() is False
        google_client = DecisionClient(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json={}))
        )
        with pytest.raises(DecisionConfigError):
            google_client.decide(
                input_data="test",
                questions={"q": {"type": "noul", "instructions": "Yes or no?"}},
            )

        # UrbanDraw relay host uses Bearer {ud_dev_} with NO x-goog-api-key
        monkeypatch.setenv("GEMINI_API_BASE_URL", "https://draw.239020.xyz")
        assert is_decision_configured() is True
        seen: list[httpx.Request] = []

        def _relay_ok(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(
                200,
                json={
                    "answers": {
                        "q": {
                            "type": "choice",
                            "choice": "local_applicable",
                            "probabilities": {"local_applicable": 0.9, "irrelevant": 0.1},
                            "confidence": 0.9,
                        }
                    },
                    "usage": {"total_input_tokens": 42, "total_output_tokens": 0},
                },
            )

        relay_client = DecisionClient(transport=httpx.MockTransport(_relay_ok))
        relay_client.decide(
            input_data="test",
            questions={
                "q": {
                    "type": "choice",
                    "instructions": "Classify",
                    "criteria": {"local_applicable": "Matches", "irrelevant": "Does not match"},
                }
            },
        )
        assert len(seen) == 1
        assert str(seen[0].url) == "https://draw.239020.xyz/v1beta/decisions"
        assert seen[0].headers["authorization"] == f"Bearer {dev_tok}"
        assert "x-goog-api-key" not in {k.lower() for k in seen[0].headers.keys()}

        # Disconnect device session -> manual ud_live_ token on relay still uses Bearer
        api_client.delete("/api/urban-draw/session")
        monkeypatch.setenv("GEMINI_API_KEY", live_tok)
        relay_client.decide(
            input_data="test live",
            questions={
                "q": {
                    "type": "choice",
                    "instructions": "Classify",
                    "criteria": {"local_applicable": "Matches", "irrelevant": "Does not match"},
                }
            },
        )
        assert seen[-1].headers["authorization"] == f"Bearer {live_tok}"
        assert "x-goog-api-key" not in {k.lower() for k in seen[-1].headers.keys()}

        # Fallback to official Google Gemini endpoint with manual GEMINI_API_KEY -> x-goog-api-key
        monkeypatch.setenv("GEMINI_API_BASE_URL", "https://generativelanguage.googleapis.com")
        monkeypatch.setenv("GEMINI_API_KEY", manual_key)
        relay_client.decide(
            input_data="test google",
            questions={
                "q": {
                    "type": "choice",
                    "instructions": "Classify",
                    "criteria": {"local_applicable": "Matches", "irrelevant": "Does not match"},
                }
            },
        )
        assert str(seen[-1].url) == "https://generativelanguage.googleapis.com/v1beta/decisions"
        assert seen[-1].headers["x-goog-api-key"] == manual_key
        assert "authorization" not in {k.lower() for k in seen[-1].headers.keys()}


def test_decision_client_no_auto_retry_and_strict_validation(monkeypatch) -> None:
    from src.engines.decision_client import (
        DecisionClient,
        DecisionClientError,
        DecisionValidationError,
    )

    monkeypatch.setenv("UD_DECISION_GATEWAY_URL", "https://dec.example.org")
    monkeypatch.setenv("UD_DECISION_API_KEY", _synth_token("test", "k123456"))

    # 1. HTTP 500 must NOT retry
    calls = 0

    def _err_500(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500, json={"error": {"message": "upstream failure"}})

    c500 = DecisionClient(transport=httpx.MockTransport(_err_500))
    with pytest.raises(DecisionClientError) as exc500:
        c500.decide(input_data="x", questions={"q": {"type": "noul", "instructions": "Q?"}})
    assert exc500.value.status_code == 500
    assert calls == 1

    # 2. Strict validation cases
    questions = {
        "c1": {
            "type": "choice",
            "instructions": "Pick one",
            "criteria": {"a": "A", "b": "B"},
        },
        "n1": {"type": "noul", "instructions": "Yes or no?"},
        "s1": {"type": "score", "instructions": "Rate", "criteria": ["bad", "ok", "good"]},
    }
    valid_answers = {
        "c1": {"type": "choice", "choice": "a", "probabilities": {"a": 0.8, "b": 0.2}, "confidence": 0.8},
        "n1": {"type": "noul", "noul": 0.7, "confidence": 0.7},
        "s1": {
            "type": "score",
            "score": 1.75,
            "probabilities": {"0": 0.05, "1": 0.15, "2": 0.80},
            "confidence": 0.80,
        },
    }

    bad_payloads = [
        # Missing expected question ID
        {"answers": {"c1": valid_answers["c1"], "n1": valid_answers["n1"]}},
        # Unexpected extra question ID
        {"answers": {**valid_answers, "extra": {"type": "noul", "noul": 0.5, "confidence": 0.5}}},
        # Invalid enum in choice
        {
            "answers": {
                **valid_answers,
                "c1": {"type": "choice", "choice": "bogus", "probabilities": {"a": 0.8, "b": 0.2}, "confidence": 0.8},
            }
        },
        # Probabilities do not sum to ~1.0
        {
            "answers": {
                **valid_answers,
                "c1": {"type": "choice", "choice": "a", "probabilities": {"a": 0.3, "b": 0.2}, "confidence": 0.8},
            }
        },
        # Bool disguised as float in noul
        {"answers": {**valid_answers, "n1": {"type": "noul", "noul": True, "confidence": 0.7}}},
        # Confidence out of [0, 1]
        {"answers": {**valid_answers, "n1": {"type": "noul", "noul": 0.7, "confidence": 1.2}}},
        # Score out of bounds [0, 2]
        {
            "answers": {
                **valid_answers,
                "s1": {
                    "type": "score",
                    "score": 3.5,
                    "probabilities": {"0": 0.0, "1": 0.2, "2": 0.8},
                    "confidence": 0.8,
                },
            }
        },
        # Missing probability level in score
        {
            "answers": {
                **valid_answers,
                "s1": {
                    "type": "score",
                    "score": 1.5,
                    "probabilities": {"0": 0.2, "1": 0.8},
                    "confidence": 0.8,
                },
            }
        },
    ]

    for bad_body in bad_payloads:
        bad_client = DecisionClient(
            transport=httpx.MockTransport(lambda req, b=bad_body: httpx.Response(200, json=b))
        )
        with pytest.raises(DecisionValidationError):
            bad_client.decide(input_data="x", questions=questions)


# ─────────────────────────────────────────────────────────────
# 2. Decision RAG Reranker & rag_engine.py Integration
# ─────────────────────────────────────────────────────────────


def _build_rag_fixture() -> dict[str, dict[str, Any]]:
    long_filler = "本条款详细规定了历史文化街区建筑风貌保护与公共空间微更新的规划管控原则。" * 30
    return {
        "c_irrel_high_kw": {
            "source": "某市地下综合管廊施工规范.pdf",
            "content": "容积率 限高 历史文化街区 地下管廊电力舱电缆支架间距与防水等级要求。" + long_filler,
            "coordinates": [125.32, 43.89],
            "geometry": {"type": "Polygon", "coordinates": [[[125.3, 43.8], [125.35, 43.85]]]},
            "dxf_path": "E:/private_secret_project/site_layout.dxf",
            "project_file": "secret_masterplan.gpkg",
        },
        "c_cross_city": {
            "source": "伪满皇宫保护规划.pdf",
            "content": "伪满皇宫历史文化街区核心保护区限高9米，建设控制地带限高18米，容积率控制1.4。",
        },
        "c_local_nat": {
            "source": "中共中央办公厅国务院办公厅关于持续推进城市更新行动的意见.pdf",
            "content": "推进历史文化街区保护与有机更新，科学确定容积率与建筑限高控制要求。",
        },
    }


def test_rag_reranker_off_shadow_active_privacy_and_fallback(monkeypatch) -> None:
    from src.engines import decision_rag_reranker as drr
    from src.engines.decision_client import DecisionClient
    from src.engines.rag_engine import get_decision_verdicts_for_query, retrieve_rag_context

    fake_db = _build_rag_fixture()
    monkeypatch.setattr("src.engines.rag_engine.load_rag_knowledge", lambda: fake_db)
    monkeypatch.setattr("src.engines.rag_engine.load_custom_rag_knowledge", lambda: {})
    monkeypatch.setattr("src.engines.rag_engine.get_cached_db_embeddings", lambda: ({}, fake_db))
    monkeypatch.setattr("src.config.site.get_site_city", lambda: "苏州市")
    monkeypatch.setattr("src.config.site.get_site_name", lambda: "平江历史文化街区")

    # A. OFF mode (default): zero HTTP calls
    monkeypatch.setenv("UD_DECISION_RAG_MODE", "off")
    retrieve_rag_context.clear()
    off_results = retrieve_rag_context("历史文化街区 容积率 限高", top_k=3)
    assert len(off_results) == 3

    # B. Prepare mocked DecisionClient transport
    monkeypatch.setenv("UD_DECISION_GATEWAY_URL", "https://dec.example.org")
    monkeypatch.setenv("UD_DECISION_API_KEY", _synth_token("dec", "rag_key_1"))

    sent_payloads: list[dict[str, Any]] = []

    def _rag_decision_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        sent_payloads.append(body)
        q_keys = list(body["questions"].keys())
        answers: dict[str, Any] = {}
        input_text = body["input"] if isinstance(body["input"], str) else json.dumps(body["input"], ensure_ascii=False)
        for qk in q_keys:
            instr = body["questions"][qk]["instructions"]
            if "地下综合管廊" in instr:
                answers[qk] = {
                    "type": "choice",
                    "choice": "irrelevant",
                    "probabilities": {
                        "local_applicable": 0.04,
                        "cross_region_reference": 0.06,
                        "irrelevant": 0.90,
                    },
                    "confidence": 0.90,
                }
            elif "伪满皇宫" in instr:
                answers[qk] = {
                    "type": "choice",
                    "choice": "cross_region_reference",
                    "probabilities": {
                        "local_applicable": 0.08,
                        "cross_region_reference": 0.84,
                        "irrelevant": 0.08,
                    },
                    "confidence": 0.84,
                }
            else:
                answers[qk] = {
                    "type": "choice",
                    "choice": "local_applicable",
                    "probabilities": {
                        "local_applicable": 0.92,
                        "cross_region_reference": 0.05,
                        "irrelevant": 0.03,
                    },
                    "confidence": 0.92,
                }
        return httpx.Response(
            200,
            json={"answers": answers, "usage": {"total_input_tokens": 320, "total_output_tokens": 0}},
        )

    mock_client = DecisionClient(transport=httpx.MockTransport(_rag_decision_handler))
    monkeypatch.setattr(drr, "create_decision_client", lambda: mock_client)

    # C. SHADOW mode: preserves EXACT original ranking & scores while recording metadata
    monkeypatch.setenv("UD_DECISION_RAG_MODE", "shadow")
    retrieve_rag_context.clear()
    shadow_results = retrieve_rag_context("历史文化街区 容积率 限高", top_k=3)
    assert shadow_results == off_results
    assert len(sent_payloads) == 1

    # Privacy check: NO coordinates, geometry, DXF path, project_file, and snippet <= 600 chars
    raw_sent = json.dumps(sent_payloads[0], ensure_ascii=False)
    assert "125.32" not in raw_sent
    assert "43.89" not in raw_sent
    assert "site_layout.dxf" not in raw_sent
    assert "secret_masterplan.gpkg" not in raw_sent
    assert "Polygon" not in raw_sent
    assert fake_db["c_irrel_high_kw"]["content"][-600:] not in raw_sent
    assert all(len(q["instructions"]) <= 600 for q in sent_payloads[0]["questions"].values())

    shadow_verdicts = get_decision_verdicts_for_query("历史文化街区 容积率 限高", top_k=3)
    assert len(shadow_verdicts) == 3
    assert any(v["verdict"] == "irrelevant" and v["mode"] == "shadow" and v["applied"] is False for v in shadow_verdicts.values())

    # D. ACTIVE mode: boosts local_applicable to rank #1 and demotes irrelevant
    monkeypatch.setenv("UD_DECISION_RAG_MODE", "active")
    retrieve_rag_context.clear()
    active_results = retrieve_rag_context("历史文化街区 容积率 限高", top_k=3)
    assert active_results[0][2] == "中共中央办公厅国务院办公厅关于持续推进城市更新行动的意见.pdf"
    # Irrelevant chunk had high keyword match in off mode, now must be demoted below local & cross-region
    active_sources = [r[2] for r in active_results]
    assert active_sources.index("中共中央办公厅国务院办公厅关于持续推进城市更新行动的意见.pdf") < active_sources.index(
        "某市地下综合管廊施工规范.pdf"
    )

    # E. Confidence < 0.75 must NOT boost or demote
    def _low_conf_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        answers = {
            qk: {
                "type": "choice",
                "choice": "irrelevant",
                "probabilities": {"local_applicable": 0.25, "cross_region_reference": 0.20, "irrelevant": 0.55},
                "confidence": 0.55,
            }
            for qk in body["questions"]
        }
        return httpx.Response(200, json={"answers": answers, "usage": {"total_input_tokens": 100, "total_output_tokens": 0}})

    monkeypatch.setattr(drr, "create_decision_client", lambda: DecisionClient(transport=httpx.MockTransport(_low_conf_handler)))
    retrieve_rag_context.clear()
    low_conf_results = retrieve_rag_context("历史文化街区 容积率 限高", top_k=3)
    assert low_conf_results == off_results

    # F. Error fallback: DecisionClient HTTP 500 falls back cleanly to exact baseline RRF order
    monkeypatch.setattr(
        drr,
        "create_decision_client",
        lambda: DecisionClient(transport=httpx.MockTransport(lambda req: httpx.Response(500, json={"error": "boom"}))),
    )
    retrieve_rag_context.clear()
    fallback_results = retrieve_rag_context("历史文化街区 容积率 限高", top_k=3)
    assert fallback_results == off_results


def test_rag_reranker_caps_candidates_at_10(monkeypatch) -> None:
    from src.engines import decision_rag_reranker as drr
    from src.engines.decision_client import DecisionClient
    from src.engines.rag_engine import retrieve_rag_context

    fake_db = {
        f"c_{i:02d}": {
            "source": f"城市更新规范_{i:02d}.pdf",
            "content": f"第{i}条 历史文化街区容积率与限高管控标准测试内容。",
        }
        for i in range(16)
    }
    monkeypatch.setattr("src.engines.rag_engine.load_rag_knowledge", lambda: fake_db)
    monkeypatch.setattr("src.engines.rag_engine.load_custom_rag_knowledge", lambda: {})
    monkeypatch.setattr("src.engines.rag_engine.get_cached_db_embeddings", lambda: ({}, fake_db))
    monkeypatch.setenv("UD_DECISION_RAG_MODE", "active")
    monkeypatch.setenv("UD_DECISION_GATEWAY_URL", "https://dec.example.org")
    monkeypatch.setenv("UD_DECISION_API_KEY", _synth_token("dec", "cap10_key"))

    question_counts: list[int] = []

    def _cap_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        question_counts.append(len(body["questions"]))
        answers = {
            qk: {
                "type": "choice",
                "choice": "local_applicable",
                "probabilities": {"local_applicable": 0.85, "cross_region_reference": 0.10, "irrelevant": 0.05},
                "confidence": 0.85,
            }
            for qk in body["questions"]
        }
        return httpx.Response(200, json={"answers": answers, "usage": {"total_input_tokens": 200, "total_output_tokens": 0}})

    monkeypatch.setattr(drr, "create_decision_client", lambda: DecisionClient(transport=httpx.MockTransport(_cap_handler)))
    retrieve_rag_context.clear()
    res = retrieve_rag_context("历史文化街区 容积率 限高", top_k=5)
    assert len(res) == 5
    assert question_counts == [10]


# ─────────────────────────────────────────────────────────────
# 3. Copilot SSE Citations Backward Compatibility & Decision Verdict
# ─────────────────────────────────────────────────────────────


def test_copilot_stream_preserves_citations_and_attaches_decision_verdict(monkeypatch) -> None:
    from desktop.backend.routers import copilot
    from src.engines import decision_rag_reranker as drr
    from src.engines.decision_client import DecisionClient
    from src.engines.rag_engine import retrieve_rag_context

    fake_db = _build_rag_fixture()
    monkeypatch.setattr("src.engines.rag_engine.load_rag_knowledge", lambda: fake_db)
    monkeypatch.setattr("src.engines.rag_engine.load_custom_rag_knowledge", lambda: {})
    monkeypatch.setattr("src.engines.rag_engine.get_cached_db_embeddings", lambda: ({}, fake_db))
    monkeypatch.setattr("src.config.site.get_site_city", lambda: "苏州市")
    monkeypatch.setattr("src.config.site.get_site_name", lambda: "平江历史文化街区")
    monkeypatch.setattr(copilot, "is_llm_configured", lambda: True)
    monkeypatch.setattr(
        copilot,
        "call_llm_engine_stream",
        lambda **kwargs: iter(["结合现行法规，建议优先依据国家城市更新指导意见推进有机更新。"]),
    )

    monkeypatch.setenv("UD_DECISION_RAG_MODE", "active")
    monkeypatch.setenv("UD_DECISION_GATEWAY_URL", "https://dec.example.org")
    monkeypatch.setenv("UD_DECISION_API_KEY", _synth_token("dec", "cop_key"))

    def _cop_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        answers = {
            qk: {
                "type": "choice",
                "choice": "local_applicable" if "持续推进城市更新" in body["questions"][qk]["instructions"] else "cross_region_reference",
                "probabilities": (
                    {"local_applicable": 0.90, "cross_region_reference": 0.06, "irrelevant": 0.04}
                    if "持续推进城市更新" in body["questions"][qk]["instructions"]
                    else {"local_applicable": 0.10, "cross_region_reference": 0.82, "irrelevant": 0.08}
                ),
                "confidence": 0.90 if "持续推进城市更新" in body["questions"][qk]["instructions"] else 0.82,
            }
            for qk in body["questions"]
        }
        return httpx.Response(200, json={"answers": answers, "usage": {"total_input_tokens": 180, "total_output_tokens": 0}})

    monkeypatch.setattr(drr, "create_decision_client", lambda: DecisionClient(transport=httpx.MockTransport(_cop_handler)))
    retrieve_rag_context.clear()

    app = create_app()
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/copilot/chat/stream",
            json={"message": "历史文化街区 容积率 限高", "active_stage": "07"},
        )
        assert resp.status_code == 200
        events = _parse_sse_events(resp.text)
        cit_ev = next(e for e in events if e.get("type") == "citations")
        assert len(cit_ev["citations"]) >= 1
        first = cit_ev["citations"][0]
        assert {"score", "content", "source"} <= set(first.keys())
        assert "decision_verdict" in first
        assert first["decision_verdict"]["verdict"] == "local_applicable"
        assert first["decision_verdict"]["mode"] == "active"


# ─────────────────────────────────────────────────────────────
# 4. AIGC Quality Gate (Multimodal score + noul)
# ─────────────────────────────────────────────────────────────


def test_decision_aigc_gate_off_shadow_active_and_fallback(monkeypatch) -> None:
    from src.engines.decision_aigc_gate import evaluate_render_quality
    from src.engines.decision_client import DecisionClient

    render_png = _make_png_bytes((120, 150, 180), (96, 72))
    control_png = _make_png_bytes((210, 210, 210), (96, 72))

    # 1. OFF mode: no network call, passed=True, should_block=False
    monkeypatch.setenv("UD_DECISION_AIGC_MODE", "off")
    off_res = evaluate_render_quality("Modern brick courtyard", render_png, control_png)
    assert off_res["enabled"] is False
    assert off_res["mode"] == "off"
    assert off_res["passed"] is True
    assert off_res["should_block"] is False

    # 2. SHADOW mode: sends multimodal text + 2 images, evaluates score + noul, NEVER blocks
    monkeypatch.setenv("UD_DECISION_GATEWAY_URL", "https://dec.example.org")
    monkeypatch.setenv("UD_DECISION_API_KEY", _synth_token("dec", "aigc_key"))

    captured_reqs: list[dict[str, Any]] = []

    def _bad_render_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_reqs.append(body)
        return httpx.Response(
            200,
            json={
                "answers": {
                    "quality_score": {
                        "type": "score",
                        "score": 0.9,
                        "probabilities": {"0": 0.35, "1": 0.45, "2": 0.15, "3": 0.04, "4": 0.01},
                        "confidence": 0.85,
                    },
                    "has_distortion": {"type": "noul", "noul": 0.92, "confidence": 0.92},
                    "prompt_adherence": {"type": "noul", "noul": 0.40, "confidence": 0.60},
                    "control_adherence": {"type": "noul", "noul": 0.25, "confidence": 0.80},
                },
                "usage": {"total_input_tokens": 560, "total_output_tokens": 0},
            },
        )

    bad_client = DecisionClient(transport=httpx.MockTransport(_bad_render_handler))
    shadow_res = evaluate_render_quality(
        "Historic gray brick street",
        render_png,
        control_image_bytes=control_png,
        client=bad_client,
        mode="shadow",
    )
    assert len(captured_reqs) == 1
    req_body = captured_reqs[0]
    img_blocks = [b for b in req_body["input"] if isinstance(b, dict) and b.get("type") == "image"]
    assert len(img_blocks) == 2
    assert img_blocks[0]["data"] == base64.b64encode(render_png).decode("ascii")
    assert img_blocks[0]["mime_type"] == "image/png"
    assert req_body["questions"]["quality_score"]["type"] == "score"
    assert req_body["questions"]["has_distortion"]["type"] == "noul"
    assert shadow_res["mode"] == "shadow"
    assert shadow_res["passed"] is False
    assert shadow_res["should_block"] is False

    # 3. ACTIVE mode with distorted render -> should_block=True
    active_bad = evaluate_render_quality(
        "Historic gray brick street",
        render_png,
        control_image_bytes=control_png,
        client=bad_client,
        mode="active",
    )
    assert active_bad["mode"] == "active"
    assert active_bad["passed"] is False
    assert active_bad["should_block"] is True

    # 4. ACTIVE mode with clean render -> passed=True, should_block=False
    def _good_render_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "answers": {
                    "quality_score": {
                        "type": "score",
                        "score": 3.6,
                        "probabilities": {"0": 0.0, "1": 0.02, "2": 0.08, "3": 0.28, "4": 0.62},
                        "confidence": 0.90,
                    },
                    "has_distortion": {"type": "noul", "noul": 0.05, "confidence": 0.95},
                    "prompt_adherence": {"type": "noul", "noul": 0.91, "confidence": 0.91},
                },
                "usage": {"total_input_tokens": 350, "total_output_tokens": 0},
            },
        )

    good_res = evaluate_render_quality(
        "Historic gray brick street",
        render_png,
        client=DecisionClient(transport=httpx.MockTransport(_good_render_handler)),
        mode="active",
    )
    assert good_res["passed"] is True
    assert good_res["should_block"] is False
    assert good_res["score"] == pytest.approx(3.6)

    # 5. Error fallback in active mode never raises and never blocks
    err_client = DecisionClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(503, json={"error": "unavailable"}))
    )
    err_res = evaluate_render_quality("Historic street", render_png, client=err_client, mode="active")
    assert err_res["status"] == "error"
    assert err_res["passed"] is True
    assert err_res["should_block"] is False
