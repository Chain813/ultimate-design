"""Local FastAPI evidence regressions; no catalogue, profile, network or generation calls."""
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from desktop.backend.routers import delivery_skills as delivery, strategy_plan as strategy
from src.core import spatial_engine_v2 as spatial
from src.engines import rag_engine as rag


def _events(response):
    assert response.status_code == 200, response.text
    return [json.loads(s[5:]) for s in response.text.splitlines() if s.startswith("data:")]


def _offline(*args, **kwargs):
    raise RuntimeError("offline")


def test_lookup_missing_error_and_incomplete_never_inject_evidence(monkeypatch):
    for lookup in (_offline, lambda *a, **k: [], lambda *a, **k: [
        (0.7, " ", "空段落"), (0.8, "正文", None), {"content": "无源"}, {"source": "无文"},
    ]):
        monkeypatch.setattr(rag, "retrieve_rag_context", lookup)
        assert strategy._retrieve_role_rag_citations("模拟") == []


def test_retrieval_preserves_supported_sources_and_no_fabricated_scores(monkeypatch):
    hits = [(0, "一", "材料甲"), {"source": "材料乙", "content": "二"},
            (float("nan"), "三", "材料丙"), (False, "四", "材料丁")]
    monkeypatch.setattr(rag, "retrieve_rag_context", lambda *a, **kw: hits)
    rows = strategy._retrieve_role_rag_citations("模拟", 4)
    assert [(r["source"], r["clause"], r.get("score")) for r in rows] == [
        ("材料甲", "一", 0), ("材料乙", "二", None), ("材料丙", "三", None), ("材料丁", "四", None)]
    json.dumps(rows, allow_nan=False)


def test_matrix_no_policy_or_goal_as_evidence():
    text = strategy._rows_to_markdown_matrix([{}, {"goal": "目标不是法规"}, {"policy": "原始来源"}])
    assert [r["policy"] for r in strategy._parse_markdown_matrix(text)] == ["待核实", "待核实", "原始来源"]


def test_empty_retrieval_not_a_single_citation_in_prompt_or_saved_stage07(monkeypatch):
    prompts, saved = [], {}
    monkeypatch.setattr(rag, "retrieve_rag_context", _offline)
    monkeypatch.setattr(strategy, "is_llm_configured", lambda: True)
    plot = {"name": "甲", "plot_id": 1}
    engine = SimpleNamespace(
        build_fused_plots_table=lambda pid: [plot],
        load_stage_bus_flat=lambda pid: {"04_target_plot": plot, **{"07_" + key: v for key, v in saved.items()}},
    )
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(strategy, "get_active_project_id", lambda: "hearing")
    monkeypatch.setattr(strategy, "resolve_project_plot", lambda *a: (plot, [plot]))
    for name in ("get_site_city", "get_site_name", "get_default_plot_name"):
        monkeypatch.setattr(strategy, name, lambda: "本地")
    def respond(**kw):
        if kw["model"] == "deepseek-v4-pro":
            return '{"design_brief":"模拟纲要"}'
        prompts.append(kw["prompt"])
        return "模拟意见"

    monkeypatch.setattr(strategy, "call_llm_engine", respond)
    monkeypatch.setattr(strategy, "save_stage_output", lambda stage, key, value: saved.update({key: value}))
    app = FastAPI()
    app.include_router(strategy.router)
    with TestClient(app) as client:
        events = _events(client.post("/api/v1/strategy/stage07/negotiate/stream", json={"rounds": 1}))
    assert events[-1]["rag_clauses_count"] == 0
    assert len(prompts) == 3 and all("必须引用" not in p and "GB50180" not in p for p in prompts)
    assert all(not d["rag_citations"] for d in saved["negotiation_dialogues"])
    assert all(r["政策依据"] == "待核实" for r in saved["strategy_matrix_rows"])


@pytest.fixture
def run(monkeypatch):
    plot = {"plot_id": 1, "name": "同名地块"}
    ctx = SimpleNamespace(
        pid="alpha", lock=plot, plots=[plot, {**plot, "plot_id": 2}], calls=[],
        hits=[(0.75, "有效摘要", "真实命中")], answer={
            "dialogue": [{"role": r, "text": "原文", "satisfaction": s}
                         for r, s in zip(("居民", "运营方", "规划师"), (70, 80, 90), strict=True)],
            "reasoning": "模型原文",
        },
    )
    engine = SimpleNamespace(
        build_fused_plots_table=lambda pid: ctx.plots,
        load_stage_bus_flat=lambda pid: {"04_target_plot": ctx.lock},
    )
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(delivery, "is_llm_configured", lambda: True)
    monkeypatch.setattr(delivery, "_resolve_target_plot", lambda *a, **k: plot)
    monkeypatch.setattr(delivery, "get_active_project_id", lambda: ctx.pid)
    monkeypatch.setattr(delivery, "get_site_name", lambda: "测试场地")
    monkeypatch.setattr(delivery, "get_site_city", lambda: "测试市")
    monkeypatch.setattr(delivery, "load_stage_output", lambda *a, **kw: ctx.lock)
    monkeypatch.setattr(rag, "retrieve_rag_context", lambda *a, **kw: ctx.hits)
    monkeypatch.setattr(delivery, "call_llm_engine", lambda **kw: ctx.calls.append(kw) or json.dumps(ctx.answer))
    app = FastAPI()
    app.include_router(delivery.router)
    with TestClient(app) as client:
        body = {"project_id": "alpha", "target_plot_id": "1", "target_plot_name": "同名地块",
                "scenario_key": "停车模拟", "custom_conflict": "慢行与停车"}
        ctx.post = lambda **changes: client.post("/api/v1/delivery/stage16/hearing/stream", json={**body, **changes})
        yield ctx


def test_hearing_preserves_valid_simulated_result_and_real_context(run):
    events = _events(run.post())
    assert events[0]["type"] == "hearing_start" and events[-1]["type"] == "hearing_verdict"
    assert all((e.get("project_id"), str(e.get("target_plot_id")), e.get("target_plot"), e["scenario_key"]) ==
               ("alpha", "1", "同名地块", "停车模拟") for e in events)
    assert "有效摘要" in run.calls[0]["prompt"] and "停车模拟" in run.calls[0]["prompt"]
    assert events[-1]["rag_citations"][0]["source"] == "真实命中"
    assert events[-1]["consensus_index"] == 80 and events[-1]["passed"] is True
    assert events[-1]["reasoning"] == "模型原文"
    run.answer["dialogue"][0]["satisfaction"] = 0
    decision = _events(run.post())[-1]
    assert decision["consensus_index"] == 56.7 and decision["passed"] is False


def test_hearing_never_defaults_scores_or_reasoning(run):
    for value in (None, "", "NaN", -1, True, 101):
        run.answer["dialogue"][0]["satisfaction"] = value
        events = _events(run.post())
        assert events[1]["satisfaction"] is None
        assert events[-1]["consensus_index"] is None and events[-1]["passed"] is None
    run.answer["dialogue"][0].pop("satisfaction")
    run.answer.pop("reasoning")
    result = _events(run.post())[-1]
    assert result["passed"] is None and not result["reasoning"]


def test_hearing_without_evidence_or_complete_dialogue_cannot_pass(run):
    run.hits = []
    result = _events(run.post())[-1]
    assert result["rag_citations"] == [] and result["passed"] is None
    run.hits = [("not a score", "真实原文", "命中")]
    run.answer["dialogue"].pop()
    result = _events(run.post())[-1]
    assert result["rag_citations"][0].get("score") is None and result["passed"] is None


def test_invalid_scope_or_no_plot_stops_before_model(run):
    for overrides in ({"project_id": "beta"}, {"target_plot_id": "2"}, {"target_plot_name": "不存在"}):
        assert run.post(**overrides).status_code in (409, 422)
    run.plots = []
    assert run.post().status_code in (409, 422)
    assert not run.calls


def test_lookup_outage_and_model_error_stay_errors(run, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(rag, "retrieve_rag_context", _offline)
        assert run.post().status_code == 503 and not run.calls
    monkeypatch.setattr(delivery, "call_llm_engine", _offline)
    events = _events(run.post())
    assert events[-1]["type"] == "error" and not any(e["type"] == "hearing_verdict" for e in events)


def test_late_project_or_lock_change_suppresses_verdict(run, monkeypatch):
    def side_effect(**kwargs):
        run.lock = run.plots[1]
        return json.dumps(run.answer)
    monkeypatch.setattr(delivery, "call_llm_engine", side_effect)
    events = _events(run.post())
    assert events[-1]["type"] == "error" and not any(e["type"] == "hearing_verdict" for e in events)


def test_foreground_change_inside_project_pinned_request_drops_result(run, monkeypatch):
    from contextvars import ContextVar

    pinned = ContextVar("request_project", default=None)

    def switch(**kwargs):
        run.pid = "beta"
        return json.dumps(run.answer)

    monkeypatch.setattr(delivery, "get_active_project_id", lambda: pinned.get() or run.pid)
    monkeypatch.setattr(delivery, "call_llm_engine", switch)
    token = pinned.set("alpha")
    try:
        events = _events(run.post())
    finally:
        pinned.reset(token)
    assert events[-1]["type"] == "error" and not any(e["type"] == "hearing_verdict" for e in events)


def test_legacy_request_uses_only_current_valid_lock(run):
    legacy = {"project_id": None, "target_plot_id": None, "target_plot_name": None}
    assert _events(run.post(**legacy))[-1]["passed"] is True
    run.lock = None
    assert run.post(**legacy).status_code in (409, 422)
    assert len(run.calls) == 1


@pytest.mark.parametrize("change", ["lock", "replace", "before_verdict"])
def test_scope_change_between_frames_stops_provider_or_drops_verdict(run, monkeypatch, change):
    import asyncio

    writes = []
    monkeypatch.setattr(delivery, "save_stage_output", lambda *args: writes.append(args))

    async def frames():
        request = delivery.Stage16HearingRequest(
            project_id="alpha", target_plot_id="1", target_plot_name="同名地块",
            scenario_key="停车模拟", custom_conflict="慢行与停车",
        )
        stream = delivery.post_stage16_hearing_stream(request).body_iterator
        assert "hearing_start" in await anext(stream)
        if change == "before_verdict":
            for _ in range(3):
                assert "speaker_statement" in await anext(stream)
        if change == "lock":
            run.lock = run.plots[1]
        else:
            run.plots = run.plots[1:]  # Same name but the original ID no longer exists.
        return [json.loads(s.split("data: ")[1])["type"] async for s in stream]

    terminal = asyncio.run(frames())
    assert len(run.calls) == (1 if change == "before_verdict" else 0)
    assert terminal == ["error"] and not writes
