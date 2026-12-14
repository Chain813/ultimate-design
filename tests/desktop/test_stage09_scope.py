"""Stage 09: synthetic authenticated requests, real scoped DuckDB writes, no live model."""

import json
from types import SimpleNamespace

import duckdb
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import pytest

from desktop.backend.deps import verify_session_token
from desktop.backend.routers import delivery_skills as api
from src.core import runtime_adapter as runtime, spatial_engine_v2 as spatial

BASE = "/api/v1/delivery/stage09"
AUTH = {"X-UD-Token": "fixture"}
BODY = {"section": "traffic_system", "project_id": "north", "target_plot_id": "0", "target_plot_name": "甲地块"}


def point(qa, pid="north", parcel=0, name="甲地块"):
    db = qa.engine._connections[pid]
    db.execute("DELETE FROM stage_bus WHERE stage_code='04'")
    if parcel is not None:
        lock = json.dumps({"plot_id": parcel, "name": name}, ensure_ascii=False)
        db.execute("INSERT INTO stage_bus VALUES ('04','target_plot',?,0)", [lock])


def change(qa, pid):
    registry = qa.engine._ensure_registry()
    registry["active_project_id"] = pid
    qa.engine._write_registry(registry)
    runtime.set_active_project_id(pid, clear_cache=False)


@pytest.fixture()
def qa(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("UD_SESSION_TOKEN", "fixture")
    monkeypatch.setattr(runtime, "_ACTIVE_PROJECT_ID", "north")
    monkeypatch.setattr(runtime, "_PROJECT_STATES", {name: {"stage_bus": {}} for name in ("north", "south")})
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    registry = engine._ensure_registry()
    state = SimpleNamespace(engine=engine, calls=[], writes=[], targets=[], during=None, provider_error=False)
    for pid in ("north", "south"):
        folder = engine.projects_root / pid
        folder.mkdir()
        registry["projects"][pid] = {"project_id": pid}
        db = duckdb.connect(str(folder / "workspace.duckdb"))
        engine._connections[pid] = db
        db.execute("CREATE TABLE plots(plot_id INTEGER,name VARCHAR)")
        db.execute("INSERT INTO plots VALUES (0,'甲地块'),(7,'甲地块'),(8,'乙地块')")
        db.execute("""CREATE TABLE stage_bus(stage_code VARCHAR,key VARCHAR,payload_json VARCHAR,updated_at DOUBLE,
                    PRIMARY KEY(stage_code,key))""")
        point(state, pid)
    registry["active_project_id"] = "north"
    engine._write_registry(registry)
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(engine, "ensure_project_initialized", lambda *args, **kwargs: {})
    monkeypatch.setattr(engine, "build_fused_plots_table", lambda *a, **kw: pytest.fail("No implicit ranking"))
    monkeypatch.setattr(api, "is_llm_configured", lambda: True)
    real_save = api.save_stage_output

    def target(target_plot_id=None, target_plot_name=None):
        state.targets.append((target_plot_id, target_plot_name))
        return {"plot_id": target_plot_id, "name": target_plot_name, "far_max": 1.5, "height_max": 12, "green_min": 30}

    def stream(**kwargs):
        state.calls.append(kwargs)
        yield "规划"
        if state.during:
            state.during()
        if state.provider_error:
            raise RuntimeError("synthetic failure")
        yield "建议"

    def save(stage, key, value):
        state.writes.append((runtime.get_active_project_id(), stage, key, value))
        real_save(stage, key, value)

    monkeypatch.setattr(api, "_resolve_target_plot", target)
    monkeypatch.setattr(api, "call_llm_engine_stream", stream)
    monkeypatch.setattr(api, "save_stage_output", save)
    app = FastAPI()

    @app.middleware("http")
    async def project(request, call_next):
        with runtime.bind_project(runtime.get_active_project_id()):
            return await call_next(request)

    app.include_router(api.router, dependencies=[Depends(verify_session_token)])
    try:
        with TestClient(app) as state.client:
            yield state
    finally:
        for db in engine._connections.values():
            db.close()


def generate(qa, body=BODY, endpoint="generate"):
    return qa.client.post(BASE + "/" + endpoint + "/stream", json=body, headers=AUTH)


def frames(response):
    assert response.status_code == 200
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def no_saved(qa):
    assert not qa.writes
    for db in qa.engine._connections.values():
        assert not db.execute("SELECT 1 FROM stage_bus WHERE stage_code='09'").fetchall()


def test_memory_fallback_from_locked_workspace_cannot_publish_or_read(qa, monkeypatch):
    assert qa.client.get(BASE + "/state", headers=AUTH).status_code == 200
    # Reproduce the engine's fallback when the persistent project is held by another process.
    with duckdb.connect(":memory:") as fallback, monkeypatch.context() as scoped:
        scoped.setitem(qa.engine._connections, "north", fallback)
        assert qa.client.get(BASE + "/state", headers=AUTH).status_code == 409
        assert generate(qa).status_code == 409
        assert not qa.calls and not qa.targets and not qa.writes
    assert qa.client.get(BASE + "/state", headers=AUTH).status_code == 200
    no_saved(qa)


def test_wrong_project_before_dispatch_rejected_without_model_or_writes(qa):
    change(qa, "south")
    assert generate(qa).status_code == 409
    assert not qa.calls and not qa.targets
    no_saved(qa)


def test_legacy_read_only_empty_lock_and_project_identity(qa, monkeypatch):
    assert qa.client.get(BASE + "/state").status_code == 401
    assert qa.client.get(BASE + "/state?project_id=south", headers=AUTH).status_code == 409
    point(qa, parcel=None)
    data = qa.client.get(BASE + "/state", headers=AUTH).json()
    assert data["project_id"] == "north" and not data["target_plot"] and not data["traffic_system"]
    assert generate(qa).status_code == 409
    assert generate(qa, {"section": "traffic_system"}).status_code == 409
    monkeypatch.setattr(api, "is_llm_configured", lambda: False)
    assert generate(qa, {"section": "traffic_system"}).status_code == 400
    assert not qa.calls and not qa.targets
    no_saved(qa)


@pytest.mark.parametrize(
    ("key", "val", "status"),
    [
        ("project_id", None, 409),
        ("target_plot_name", "乙地块", 409),
        ("target_plot_id", 7, 409),
        ("target_plot_id", "", 409),
        ("target_plot_id", False, 422),
        ("section", "bogus", 422),
    ],
)
def test_crossed_same_name_missing_or_malformed_request_cannot_fall_back(qa, key, val, status):
    assert generate(qa, {**BODY, key: val}, "systems").status_code == status
    assert not qa.calls
    no_saved(qa)


def test_missing_ambiguous_or_moved_parcel_produces_no_calls(qa):
    db = qa.engine._connections["north"]
    db.execute("INSERT INTO plots VALUES (0,'乙地块')")
    assert generate(qa).status_code == 409
    db.execute("DELETE FROM plots WHERE plot_id=0")
    assert generate(qa).status_code == 409
    assert not qa.calls
    no_saved(qa)


@pytest.mark.parametrize(
    "section", ["traffic_system", "public_space", "building_form", "landscape_style", "industry_planning"]
)
def test_scoped_receipt_zero_id_and_actual_durable_section(qa, section):
    data = qa.client.get(BASE + "/state?project_id=north", headers=AUTH).json()
    assert str(data["target_plot"]["plot_id"]) == "0" and data["target_plot"]["name"] == "甲地块"
    events = frames(generate(qa, {**BODY, "target_plot_id": 0, "section": section}))
    assert [e["type"] for e in events] == ["start", "chunk", "chunk", "done"]
    for event in events:
        for key, value in {**BODY, "section": section}.items():
            assert event[key] == value
    assert events[-1]["content"] == "规划建议" and events[-1]["length"] == 4
    assert len(qa.calls) == len(qa.writes) == 1 and qa.targets == [("0", "甲地块")]
    assert qa.writes[0][0] == "north" and qa.writes[0][1] == "09"
    row = qa.engine._connections["north"].execute("SELECT payload_json FROM stage_bus WHERE stage_code='09'").fetchone()
    assert json.loads(row[0]) == "规划建议"
    assert qa.client.get(BASE + "/state", headers=AUTH).json()[section] == "规划建议"
    change(qa, "south")
    assert not qa.client.get(BASE + "/state", headers=AUTH).json()[section]


@pytest.mark.parametrize(
    "scenario", ["before_model", "before_lock", "before_registry", "during_project", "during_lock", "provider"]
)
def test_switches_and_interrupted_provider_cannot_save_or_report_done(qa, monkeypatch, scenario):
    if scenario.startswith("before"):
        original = api._sse_event

        def switched(kind, payload):
            if kind == "start":
                if scenario == "before_model":
                    change(qa, "south")
                elif scenario == "before_lock":
                    point(qa, parcel=7)
                else:
                    reg = qa.engine._ensure_registry()
                    reg["active_project_id"] = "south"
                    qa.engine._write_registry(reg)
            return original(kind, payload)

        monkeypatch.setattr(api, "_sse_event", switched)
    elif scenario == "during_project":
        qa.during = lambda: change(qa, "south")
    elif scenario == "during_lock":
        qa.during = lambda: point(qa, parcel=7)
    else:
        qa.provider_error = True
    events = frames(generate(qa))
    assert events[-1]["type"] == "error" and not any(e["type"] == "done" for e in events)
    assert len(qa.calls) == (0 if scenario.startswith("before") else 1)
    no_saved(qa)
