"""Stage 06/07 project and evidence isolation. All data and model effects are local fakes."""
import asyncio
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from desktop.backend.routers import strategy_plan as api
from src.core import runtime_adapter as runtime, spatial_engine_v2 as spatial
from src.engines import spatial_data_injector as injector


@pytest.fixture
def scene(monkeypatch):
    a = {"name": "同名", "plot_id": 1}
    b = {"name": "同名", "plot_id": 2}
    c = SimpleNamespace(pid="A", plot=a, other=b, plots=[a, b], calls=[], writes=[], bus={},
                        brief='{"design_brief":"本次生成"}', reply="【正式回复】讨论意见")
    c.scope = lambda: {"project_id": c.pid, "target_plot_id": str(c.plot["plot_id"]),
                       "target_plot_name": c.plot["name"]}

    def table(pid):
        return c.bus.setdefault(pid, {})

    def read(stage, key, default=None):
        return table(c.pid).get(f"{stage}_{key}", default)

    def write(stage, key, value):
        c.writes.append((c.pid, stage, key))
        table(c.pid)[f"{stage}_{key}"] = value

    def chat(**kw):
        c.calls.append(kw)
        return c.brief if kw["model"] == "deepseek-v4-pro" else c.reply

    engine = SimpleNamespace(
        build_fused_plots_table=lambda pid: c.plots,
        load_stage_bus_flat=lambda pid: {**table(pid), "04_target_plot": c.plot},
    )
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(runtime, "get_active_project_id", lambda: c.pid)
    monkeypatch.setattr(api, "get_active_project_id", lambda: c.pid, raising=False)
    monkeypatch.setattr(api, "_resolve_target_plot", lambda: c.plot)
    monkeypatch.setattr(api, "resolve_project_plot", lambda *a, **kw: (c.plot, c.plots))
    monkeypatch.setattr(api, "get_site_config", lambda: {})
    for name in ("get_site_city", "get_site_name", "get_default_plot_name"):
        monkeypatch.setattr(api, name, lambda: "本地")
    monkeypatch.setattr(api, "is_llm_configured", lambda: True)
    monkeypatch.setattr(api, "load_stage_output", read)
    monkeypatch.setattr(api, "save_stage_output", write)
    monkeypatch.setattr(api, "build_design_context", SimpleNamespace, raising=False)
    monkeypatch.setattr(api, "synthesize_design_brief", lambda *a: c.calls.append("implicit") or "假稿", raising=False)
    monkeypatch.setattr(api, "call_llm_engine", chat)
    monkeypatch.setattr(api, "call_llm_engine_stream", lambda **kw: c.calls.append(kw) or iter(["本次", "定位"]))
    monkeypatch.setattr(api, "_retrieve_role_rag_citations", lambda *a, **kw: [])
    monkeypatch.setattr(injector, "get_full_spatial_context", lambda: "")
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app) as client:
        prefix = "/api/v1/strategy/"
        c.read = lambda route: client.get(prefix + route, params=c.scope()).json()
        c.save = lambda **body: client.put(prefix + "stage07/matrix", json={**c.scope(), **body})
        c.run = lambda route, **body: client.post(prefix + route, json={**c.scope(), **body})
        yield c


def events(response):
    assert response.status_code == 200, response.text
    return [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]


def test_legacy_not_retagged_after_relock_or_empty_read(scene):
    c = scene
    c.bus["A"] = {"06_case_benchmark": "旧文本", "07_design_brief": "旧文本",
                  "07_strategy_matrix_rows": [{"problem": "旧文本"}], "07_target_plot": c.plot,
                  "07_negotiation_dialogues": [{"speech": "旧文本"}]}
    for route in ("stage06/state", "stage07/state", "stage07/matrix"):
        data = c.read(route)
        assert data["evidence_status"] == "unbound"
        assert "旧文本" not in str(data)
    assert not c.writes and c.bus["A"]["06_case_benchmark"] == "旧文本"
    c.pid = "B"
    assert c.read("stage07/state")["evidence_status"] == "empty"


def test_matrix_manual_save_no_model_explicit_receipt_and_own_scope_readback(scene):
    c = scene
    rows = [{"problem": "A原文", "goal": "补公园", "strategy": "使用原有空间", "indicator": "待定",
             "stakeholder": "各方", "policy": "原始来源"}]
    receipt = c.save(rows=rows, design_brief="用户纲要").json()
    assert not c.calls
    assert receipt["saved"] is True and receipt["rows"] == rows and receipt["design_brief"] == "用户纲要"
    assert all(receipt[k] == v for k, v in c.scope().items())
    assert "原始来源" in receipt["strategy_matrix"]
    c.plot, c.other = c.other, c.plot
    assert c.read("stage07/matrix")["rows"] == []
    c.save(rows=[{"problem": "另一地块"}])
    c.plot = c.other
    assert c.read("stage07/state")["matrix_rows"] == rows
    assert c.save(rows=rows).json()["design_brief"] == "用户纲要"
    c.pid = "B"
    assert c.read("stage07/matrix")["rows"] == []
    assert not c.calls


def test_foreign_invalid_and_empty_requests_cannot_write_or_call_provider(scene):
    c = scene
    for wrong in ({"project_id": "B"}, {"target_plot_id": "2"}, {"target_plot_name": "其他"}):
        assert c.save(rows=[{"problem": "内容"}], **wrong).status_code in (409, 422)
        for route in ("stage06/generate/stream", "stage07/negotiate/stream"):
            assert c.run(route, **wrong).status_code in (409, 422)
    for rows in ([], [{}], [{"id": "sm-1", "goal": " "}] ):
        assert c.save(rows=rows).status_code == 422
    c.plots = []
    assert c.save(rows=[{"problem": "内容"}]).status_code in (409, 422)
    assert not c.calls and not c.writes


def test_no_false_receipt_on_silent_storage_failure(scene, monkeypatch):
    monkeypatch.setattr(api, "save_stage_output", lambda *a, **kw: None)
    assert scene.save(rows=[{"problem": "内容"}]).status_code >= 400
    assert not scene.calls


def test_successful_streams_real_data_remains_bound_to_exact_parcel(scene):
    c = scene
    for route, last, extra in (("stage06/generate/stream", "done", {"section": "case_benchmark"}),
                               ("stage07/negotiate/stream", "final_summary", {"rounds": 1})):
        frames = events(c.run(route, **extra))
        assert frames[-1]["type"] == last
        assert all(e.get(k) == v for e in frames for k, v in c.scope().items())
    assert len(c.calls) == 5
    assert c.read("stage06/state")["case_benchmark"] == "本次定位"
    data = c.read("stage07/state")
    assert data["evidence_status"] == "owned"
    assert data["design_brief"] == "本次生成" and len(data["dialogues"]) == 3
    assert not data["consensus_radar"] and not data["voting_scores"]
    c.plot = c.other
    assert c.read("stage06/state")["case_benchmark"] == ""
    assert c.read("stage07/state")["dialogues"] == []


@pytest.mark.parametrize("brief", ["", "截断的提纲", '{"design_brief":"截断', '{"design_brief":" "}'])
def test_invalid_synthesis_never_becomes_a_brief_or_score(scene, brief):
    scene.brief = brief
    last = events(scene.run("stage07/negotiate/stream", rounds=1))[-1]
    assert last["type"] == "final_summary" and last["brief_status"] == "unavailable"
    assert not last["consensus_radar"] and not last["design_brief"]
    assert len(last["matrix_rows"]) == 3 and not scene.read("stage07/state")["design_brief"]


def test_empty_and_incomplete_provider_outputs_never_saved(scene, monkeypatch):
    scene.reply = "【分析依据】讨论中【正式回复】  "
    monkeypatch.setattr(api, "call_llm_engine_stream", lambda **kw: iter([]))
    for route in ("stage06/generate/stream", "stage07/negotiate/stream"):
        assert events(scene.run(route))[-1]["type"] == "error"
    assert not scene.writes


@pytest.mark.parametrize("stage", ["06", "07"])
def test_lock_change_after_first_frame_stops_before_provider(scene, stage):
    async def collect():
        if stage == "06":
            source = api.post_stage06_generate_stream(api.Stage06StreamRequest(**scene.scope()))
        else:
            source = api.post_stage07_negotiate_stream(api.Stage07NegotiateRequest(**scene.scope(), rounds=1))
        it = source.body_iterator
        await anext(it)
        scene.plot = scene.other
        return [json.loads(s.split("data: ")[1])["type"] async for s in it]

    assert asyncio.run(collect()) == ["error"]
    assert not scene.calls and not scene.writes


def test_changed_project_during_model_call_drops_all_writes(scene, monkeypatch):
    def switch(**kw):
        scene.pid = "B"
        return "前一个工程结果"

    monkeypatch.setattr(api, "call_llm_engine", switch)
    assert events(scene.run("stage07/negotiate/stream", rounds=1))[-1]["type"] == "error"
    assert not scene.writes
