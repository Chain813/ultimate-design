"""No live providers, account state or disk logs: run the real adapters against synthetic responses."""

import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from desktop.backend.routers import system
from src.config import user_settings
from src.core.runtime_adapter import bind_project
from src.engines import llm_engine as le
from src.utils import llm_monitor as monitor
from src.utils.provider_usage import parse_provider_usage

SECRET = None
USAGE = {"prompt_tokens": 1000, "completion_tokens": 40, "total_tokens": 1040,
         "prompt_tokens_details": {"cached_tokens": 600, "cache_write_tokens": 100}}


def sse(**body):
    return ("data: " + json.dumps(body)).encode()


TEXT = sse(choices=[{"delta": {"content": "规划"}}])
REPORT = sse(choices=[], usage=USAGE)
DONE = b"data: [DONE]"


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setitem(globals(), "SECRET", secrets.token_urlsafe(24))
    c = SimpleNamespace(url=le.URBANDRAW_LLM_ENDPOINT, code=200, lines=[], payloads=[],
                        body={"choices": [{"message": {"content": "规划"}}], "usage": USAGE})

    def fake(url, headers, json, **_):
        assert url == c.url
        c.payloads.append(json)
        return SimpleNamespace(status_code=c.code, json=lambda: c.body, text=SECRET,
                               iter_lines=lambda: iter(c.lines))

    monkeypatch.setenv("UD_LLM_MODEL", "")
    monkeypatch.setattr(le.requests, "post", fake)
    monkeypatch.setattr(le, "is_llm_configured", lambda: True)
    monkeypatch.setattr(le, "load_global_config", lambda: {})
    monkeypatch.setattr(le, "_augment_with_rag", lambda p, s: s)
    monkeypatch.setattr(le, "resolve_llm_api_key_for_url", lambda url: SECRET)
    monkeypatch.setattr(user_settings, "get_effective_setting",
                        lambda name, default="": c.url if name == "LLM_API_URL" else "")
    assert monitor._WINDOW.maxlen == 100
    monkeypatch.setattr(monitor, "_WINDOW", monitor.deque(maxlen=monitor._WINDOW.maxlen))
    with bind_project("fixture-project"):
        yield c


def summary():
    return system.read_llm_metrics()["usage_summary"]


def test_json_and_stream_same_content_no_request_change_no_duplicate_usage(ctx, monkeypatch):
    assert le.call_llm_engine(SECRET) == "规划"
    ctx.lines = [sse(choices=[{"delta": {"role": "assistant"}}]),
                 sse(choices=[{"delta": {"reasoning_content": SECRET}}]), TEXT, REPORT, REPORT, DONE]
    clock = iter([1.0, 1.017])
    monkeypatch.setattr(le, "time", SimpleNamespace(time=lambda: 1, monotonic=lambda: next(clock)))
    assert list(le.call_llm_engine_stream(SECRET)) == ["规划"]
    assert [p["stream"] for p in ctx.payloads] == [False, True]
    assert all(set(p) == {"model", "messages", "stream"} for p in ctx.payloads)
    assert ctx.payloads[0]["messages"] == ctx.payloads[1]["messages"]
    data = system.read_llm_metrics()
    assert data["token_basis"] == "estimated" and data["total_tokens"] != 2080
    assert SECRET not in json.dumps(data) and "fixture-project" not in json.dumps(data)
    u = data["usage_summary"]
    assert u["total_tokens"] == 2080 and u["input_tokens"] == 2000 and u["cache_hit_rate"] == 0.6
    assert (u["cache_read_tokens"], u["cache_write_tokens"], u["uncached_tokens"]) == (1200, 200, 600)
    assert u["derived_uncached_calls"] == 2 and u["observed_calls"] == 2 and u["paired_calls"] == 2
    assert u["avg_ttft_ms"] == 17 and u["ttft_samples"] == 1
    assert u["per_model"][0]["model"] == "deepseek-flash" and u["per_model"][0]["provider"] == "urbandraw"


def test_no_cache_guess_and_paired_denominator(ctx):
    ctx.body.pop("usage")
    le.call_llm_engine(SECRET)
    assert summary()["estimated_only_calls"] == 1 and summary()["cache_read_tokens"] is None
    for usage in ({"prompt_tokens": 700}, {"prompt_tokens": 100, "prompt_cache_hit_tokens": 0},
                  {"prompt_tokens": 300, "prompt_cache_hit_tokens": 120, "prompt_cache_miss_tokens": 180},
                  {"prompt_cache_hit_tokens": 88}):
        ctx.body["usage"] = usage
        le.call_llm_engine(SECRET, model="gemini-4-neon")
    u = summary()
    assert u["input_tokens"] == 1100 and u["cache_read_tokens"] == 208
    assert (u["paired_read_tokens"], u["paired_input_tokens"], u["cache_hit_rate"]) == (120, 400, 0.3)
    assert u["uncached_tokens"] == 180 and u["cache_write_tokens"] is None
    assert u["samples"]["cache_read_tokens"] == 3 and len(u["per_model"]) == 2


@pytest.mark.parametrize("value", [True, -1, 5.1, "7", float("nan"), float("inf"), 2**54, 101])
def test_invalid_cache_is_not_a_measured_zero(ctx, value):
    ctx.body["usage"] = {"prompt_tokens": 100, "cached_tokens": value}
    le.call_llm_engine(SECRET)
    assert summary()["invalid_calls"] == 1 and summary()["cache_hit_rate"] is None
    assert summary()["cache_read_tokens"] is None


def test_reported_zero_is_distinct_from_absence_or_zero_denominator(ctx):
    ctx.body["usage"] = {"prompt_tokens": 0, "cached_tokens": 0}
    le.call_llm_engine(SECRET)
    assert summary()["cache_hit_rate"] is None and summary()["cache_read_tokens"] == 0
    ctx.body["usage"]["prompt_tokens"] = 100
    le.call_llm_engine(SECRET)
    assert summary()["cache_hit_rate"] == 0 and summary()["paired_coverage"] == 1
    assert summary()["cache_write_tokens"] is None


def test_conflicts_multimodal_and_missing_data():
    assert parse_provider_usage({"usage": {**USAGE, "prompt_cache_hit_tokens": 700}}).invalid
    assert parse_provider_usage({"usage": {**USAGE, "prompt_cache_miss_tokens": 500}}).invalid
    details = [{"modality": "TEXT", "tokenCount": 150}, {"modality": "IMAGE", "tokenCount": 450}]
    meta = {"promptTokenCount": 1000, "cachedContentTokenCount": 600, "cacheTokensDetails": details}
    u = parse_provider_usage({"usageMetadata": meta})
    assert u.cache_read_tokens == 600 and u.uncached_tokens is None and u.cache_write_tokens is None
    assert dict(u.cache_by_modality) == {"TEXT": 150, "IMAGE": 450}
    assert parse_provider_usage({"usageMetadata": {**meta, "cachedContentTokenCount": 500}}).invalid
    assert parse_provider_usage({"usageMetadata": {"cacheTokensDetails": details}}).cache_read_tokens is None
    assert parse_provider_usage({"usageMetadata": {"candidatesTokenCount": 100}}).cache_read_tokens is None


def test_incomplete_malformed_early_close_http_error_and_stale_middle_frame(ctx):
    for ctx.lines in ([TEXT, REPORT], [TEXT, b"data: invalid", REPORT, DONE], [REPORT, TEXT, DONE]):
        assert list(le.call_llm_engine_stream(SECRET)) == ["规划"]
    gen = le.call_llm_engine_stream(SECRET)
    assert next(gen) == "规划"
    gen.close()
    ctx.code = 402
    assert "余额不足" in le.call_llm_engine(SECRET)
    u = summary()
    assert (u["calls"], u["incomplete_calls"], u["error_calls"], u["observed_calls"]) == (5, 3, 1, 0)
    assert u["cache_hit_rate"] is None and SECRET not in json.dumps(system.read_llm_metrics())


def test_native_usage_and_late_result_stay_scoped(ctx):
    ctx.url = "http://127.0.0.1:11434/api/chat"
    ctx.lines = [json.dumps({"message": {"content": "规划"}}).encode(),
                 b'{"done":true,"prompt_eval_count":60,"eval_count":10}']
    gen = le.call_llm_engine_stream(SECRET, model=SECRET)
    with bind_project("other-fixture"):
        assert list(gen) == ["规划"] and summary()["calls"] == 0
    u = summary()
    assert u["input_tokens"] == 60 and u["output_tokens"] == 10 and u["cache_hit_rate"] is None
    assert u["per_model"][0]["model"] == "other" and SECRET not in json.dumps(system.read_llm_metrics())


def test_window_thread_safety_scope_and_route_guard(ctx, monkeypatch):
    owner = monitor.metrics_scope()

    def record(_):
        monitor.record_call(scope=owner, model=SECRET, provider=SECRET, streamed=False,
                            input_chars=10, output_chars=2, outcome="completed", latency=0.1)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(record, range(130)))
    assert summary()["calls"] == 100
    monkeypatch.setenv("UD_SESSION_TOKEN", SECRET)
    app = FastAPI()
    app.include_router(system.router)
    with TestClient(app) as client:
        path = "/api/v1/system/llm-metrics"
        assert client.get(path).status_code == 401
        res = client.get(path, headers={"X-UD-Session-Token": SECRET})
        assert res.status_code == 200 and SECRET not in res.text
        assert res.json()["usage_summary"]["calls"] == 100
