"""Only synthetic workspaces: real Stage11 requests, DuckDB, explicit scope and rollback."""
import json
from types import SimpleNamespace

import duckdb
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import pytest

from desktop.backend.deps import verify_session_token
from desktop.backend.routers import delivery_skills as api
from src.core import runtime_adapter as runtime, spatial_engine_v2 as spatial
from src.workflow.stage_data_bus import get_stage_bus

ENDPOINT = "/api/v1/delivery/stage11/phasing"
AUTH = {"X-UD-Token": "fixture"}
PID = "qa_phasing"
EDIT = {"plot_id": 0, "name": "同名", "investment_wan": 0}


@pytest.fixture()
def qa(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("UD_SESSION_TOKEN", "fixture")
    monkeypatch.setattr(runtime, "_ACTIVE_PROJECT_ID", PID)
    monkeypatch.setattr(runtime, "_PROJECT_STATES", {PID: {"stage_bus": {}}})
    monkeypatch.setattr(runtime, "_get_st_session_state", lambda: None)
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    registry = engine._ensure_registry()
    folder = engine.projects_root / PID
    folder.mkdir()
    registry["projects"][PID] = {"project_id": PID}
    registry["active_project_id"] = PID
    engine._write_registry(registry)
    db = duckdb.connect(str(folder / "workspace.duckdb"), config={"threads": 1, "enable_external_access": False})
    engine._connections[PID] = db
    db.execute("""
        CREATE TABLE plots(plot_id INTEGER,name VARCHAR);
        INSERT INTO plots VALUES (0,'同名'),(7,'同名');
        CREATE TABLE stage_bus(stage_code VARCHAR,key VARCHAR,payload_json VARCHAR,
                               updated_at DOUBLE,PRIMARY KEY(stage_code,key));
        INSERT INTO stage_bus VALUES ('11','region_phasing','"Keep independent notes"',1);
    """)
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(engine, "ensure_project_initialized", lambda *a, **k: {})
    monkeypatch.setattr(api, "_resolve_target_plot", lambda *a: pytest.fail("No fallback plot"))
    app = FastAPI()

    @app.middleware("http")
    async def project(request, call_next):
        with runtime.bind_project(PID):
            return await call_next(request)

    app.include_router(api.router, dependencies=[Depends(verify_session_token)])
    try:
        with TestClient(app) as client:
            yield SimpleNamespace(client=client, db=db, engine=engine, registry=registry)
    finally:
        db.close()


def target(qa, plot_id):
    data = {"plot_id": plot_id, "name": "同名", "project_id": PID}
    qa.db.execute("INSERT OR REPLACE INTO stage_bus VALUES ('04','target_plot',?,2)", [json.dumps(data)])


def fetch(qa):
    r = qa.client.get(ENDPOINT, params={"project_id": PID}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def put(qa, data=None, **changes):
    data = data or fetch(qa)
    body = {k: data[k] for k in ("project_id", "target_plot_id", "revision")}
    return qa.client.put(ENDPOINT, json={**body, "plots": [EDIT], **changes}, headers=AUTH)


def assert_clean(qa):
    assert qa.db.execute("SELECT key FROM stage_bus WHERE stage_code='11'").fetchall() == [("region_phasing",)]
    assert "11_phasing_payload" not in get_stage_bus()


def test_project_scope_missing_vs_zero_and_exact_units(qa):
    data = fetch(qa)
    assert data["target_plot_id"] is None
    assert data["investment_estimate"]["total_investment_yi_cny"] is None
    assert data["plots"][0]["start_year"] is None and data["plots"][0]["investment_wan"] is None
    assert [p["plot_id"] for p in data["plots"]] == ["0", "7"]
    r = put(qa, data)
    assert r.status_code == 200, r.text
    saved = r.json()
    assert saved == fetch(qa) and saved["revision"] != data["revision"]
    assert saved["plots"][0]["investment_wan"] == 0
    assert saved["investment_estimate"]["total_investment_wan"] is None
    assert put(qa, data).status_code == 409
    updated = put(qa, plots=[{**EDIT, "plot_id": "7", "investment_wan": 0.25}]).json()
    assert updated["investment_estimate"]["total_investment_wan"] == 0.25
    assert updated["investment_estimate"]["total_investment_yi_cny"] == 0.000025
    zero = put(qa, plots=[{**EDIT, "plot_id": 7}]).json()
    assert zero["investment_estimate"]["total_investment_yi_cny"] == 0
    cleared = put(qa, plots=[{**EDIT, "investment_wan": None}]).json()
    assert cleared["plots"][0]["investment_wan"] is None
    assert cleared["region_phasing"] == "Keep independent notes"


def test_old_dates_annotated_plans_and_independent_prose_survive_a_phase_edit(qa):
    previous = {"plots": [{"plot_id": 0, "name": "同名", "start_year": 2045, "duration_years": 11,
                           "investment_yi_cny": 0.000025, "notes": "keep"}],
                "phases": [{"name": "自定义分期"}], "region_phasing": "older", "external_notes": "author"}
    qa.db.execute("INSERT INTO stage_bus VALUES ('11','phasing_payload',?,2)", [json.dumps(previous)])
    target(qa, 0)
    assert fetch(qa)["target_plot_id"] == "0"
    r = put(qa, target_plot_id=0, plots=[{"plot_id": "0", "name": "同名", "phase": "中期"}])
    assert r.status_code == 200, r.text
    data = r.json()
    assert data == fetch(qa)
    row = data["plots"][0]
    assert (row["start_year"], row["duration_years"], row["investment_wan"]) == (2045, 11, 0.25)
    stored = qa.engine.load_stage_bus_flat(PID)
    assert stored["11_phasing_payload"]["phases"] == previous["phases"]
    assert stored["11_phasing_payload"]["plots"][0]["notes"] == "keep"
    assert stored["11_phasing_payload"]["external_notes"] == "author"
    assert stored["11_region_phasing"] == "Keep independent notes"


@pytest.mark.parametrize("patch,status", [
    ({"project_id": "other"}, 409), ({"target_plot_id": None}, 409), ({"target_plot_id": "7"}, 409),
    ({"target_plot_id": False}, 422), ({"revision": "b" * 64}, 409),
    ({"plots": []}, 422), ({"plots": [EDIT, EDIT]}, 409), ({"plots": [{**EDIT, "plot_id": 999}]}, 409),
    ({"plots": [{**EDIT, "name": "其他"}]}, 409), ({"plots": [{**EDIT, "start_year": 0}]}, 422),
    ({"plots": [{**EDIT, "duration_years": 0}]}, 422), ({"plots": [{**EDIT, "investment_wan": -1}]}, 422),
    ({"plots": [{**EDIT, "investment_wan": False}]}, 422), ({"region_phasing": ""}, 422),
])
def test_wrong_owner_bad_id_blank_overwrite_and_invalid_numbers_rejected(qa, patch, status):
    target(qa, 0)
    assert put(qa, **patch).status_code == status
    assert_clean(qa)


def test_no_implicit_save_demo_rejection_and_changed_same_name_lock(qa, monkeypatch):
    assert qa.client.get(ENDPOINT).status_code == 401
    assert qa.client.get(ENDPOINT, params={"project_id": "other"}, headers=AUTH).status_code == 409
    assert qa.client.put(ENDPOINT, json={}, headers=AUTH).status_code == 422
    target(qa, 0)
    initial = fetch(qa)
    target(qa, 7)
    assert put(qa, initial).status_code == 409
    assert_clean(qa)
    monkeypatch.setattr(api, "DEFAULT_PROJECT_ID", PID)
    assert put(qa, initial).status_code == 403
    assert_clean(qa)


@pytest.mark.parametrize("failure", ["no_write", "switch_after_write"])
def test_same_request_switch_or_missing_persistent_readback_rolls_back(qa, monkeypatch, failure):
    current = fetch(qa)
    original = api.save_stage_output

    def save(*args):
        if failure == "switch_after_write":
            original(*args)
            qa.registry["active_project_id"] = "not_current"
            qa.engine._write_registry(qa.registry)

    monkeypatch.setattr(api, "save_stage_output", save)
    assert put(qa, current).status_code == (503 if failure == "no_write" else 409)
    assert_clean(qa)
