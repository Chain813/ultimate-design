"""Project lifetime regression: real DuckDB and GIS engine, not the teaching workspace."""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from shapely.geometry import LineString, box, mapping

from desktop.backend.harness_r0.exports import read_gpkg_package
from desktop.backend.routers import diagnosis, harness_r0 as hr, system
from src.core import runtime_adapter, spatial_engine_v2 as spatial

PID = "qa_streets"
RUNS = "/api/v1/harness-r0/runs"
MAP = "/api/v1/diagnosis/analysis-map"


def _vector(path, items):
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": f"测试{i}"}, "geometry": mapping(g)}
        for i, g in enumerate(items)
    ]}
    path.write_text(json.dumps(fc, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("UD_SESSION_TOKEN", "qa-only")
    monkeypatch.setattr(runtime_adapter, "_PROJECT_STATES", {})
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)
    monkeypatch.setattr(runtime_adapter, "_get_st_session_state", lambda: None)
    monkeypatch.setattr(hr, "_runs", hr.OrderedDict())
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    monkeypatch.setattr(spatial, "_ENGINE_SINGLETON", engine)
    engine.create_project(PID, "测试工作区")
    engine.switch_project(PID)
    app = FastAPI()

    @app.middleware("http")
    async def active(request, call_next):
        with runtime_adapter.bind_project(runtime_adapter.get_active_project_id()):
            return await call_next(request)

    app.include_router(hr.router)
    app.include_router(diagnosis.router)
    try:
        with TestClient(app, headers={"X-UD-Token": "qa-only"}) as client:
            yield client, engine
    finally:
        for db in spatial.get_spatial_engine_v2()._connections.values():
            db.close()


def test_separate_registry_lifetime_from_syntax_evidence_and_readonly_history(project, tmp_path, monkeypatch):
    client, engine = project
    x, y = 104.07, 30.66
    geom = box(x - .001, y - .001, x + .011, y + .011)
    roads = []
    for i in range(6):
        for j in range(6):
            p = x + i * .002, y + j * .002
            if i < 5:
                roads.append(LineString([p, (x + (i+1)*.002, p[1])]))
            if j < 5:
                roads.append(LineString([p, (p[0], y + (j+1)*.002)]))
    engine.ingest_local_layers({"boundary": _vector(tmp_path/"b.geojson", [geom]),
                                "roads": _vector(tmp_path/"r.geojson", roads)}, PID)
    solve = client.post("/api/v1/diagnosis/spatial-syntax/run", json={"project_id": PID, "scope_mode": "boundary"})
    assert solve.status_code == 200, solve.text[:180]
    stamp = solve.json()["summary"]["diagnosis_stamp"]

    def snapshot():
        return client.get(MAP, params={"project_id": PID}).json()

    assert len(snapshot()["segments"]) == 60
    data = tmp_path / "samples.csv"
    data.write_text("ID,lon,lat,GVI\n" + "\n".join(
        f"{i+1},{g.centroid.x},{g.centroid.y},{i % 25}" for i, g in enumerate(roads[:-4])
    ), encoding="utf-8")
    engine.ingest_local_file("gvi", data, PID)
    current = snapshot()
    assert current["diagnosis_stamp"] != stamp
    assert len(current["segments"]) == 60 and len(current["points"]) == 56
    assert all(s["data_source"] == "user" for s in current["segments"])
    assert client.get(MAP+"/check", params={"project_id": PID, "diagnosis_stamp": stamp}).status_code == 409

    start = {"project_id": PID, "project_version": current["project_version"],
             "boundary_revision": engine.get_project_viewport(PID)["fit_revision"],
             "skill_id": "street_diagnosis", "mode": "manual", "confirm_brief": True,
             "brief": {"goal": "街道筛查"}}
    url = RUNS+"/"+client.post(RUNS, json=start).json()["run_ref"]
    result = client.post(url+"/preview", json={}).json()
    assert result["status"] == "ok" and result["metrics"]["unknown_count"] == 4
    receipt = {k: result[k] for k in ("artifact_ref", "action_set_sha256")}
    assert client.post(url+"/save", json={**receipt, "human_confirmed": False}).status_code == 409
    assert client.get(url+"/exports/gpkg").status_code == 409
    assert not client.get(RUNS+"/saved").json()["items"]
    for _ in range(2):
        assert client.post(url+"/save", json={**receipt, "human_confirmed": True}).json()["saved"]

    def verify_history():
        assert len(client.get(RUNS+"/saved").json()["items"]) == 1
        archived = client.get(url).json()
        assert archived["archive_only"] and not archived["feature_catalog"]
        assert archived["saved_artifact"]["artifact_ref"] == receipt["artifact_ref"]
        package = read_gpkg_package(client.get(url+"/exports/gpkg", params=receipt).content)
        assert package["manifest"]["artifact_ref"] == receipt["artifact_ref"]
        assert len(package["collections"]["D"]["features"]) == 60
        geo = client.get(url+"/exports/geojson", params=receipt).json()["features"]
        assert len(geo) == 61 and sum(f["properties"].get("priority", False) for f in geo) == 3
        assert client.get(url+"/exports/png", params=receipt).content.startswith(b"\x89PNG")
        assert client.get(url+"/exports/png", params={"artifact_ref": "other"}).status_code == 409

    engine.create_project("neighbor", "相邻项目")
    assert len(snapshot()["segments"]) == 60
    engine.switch_project("neighbor")
    assert not client.get(RUNS+"/saved").json()["items"]
    assert client.get(url).status_code == client.get(url+"/exports/png").status_code == 409
    engine.switch_project(PID)
    assert len(snapshot()["segments"]) == 60
    assert system._diagnosis_progress(engine.load_stage_bus_flat(PID), PID)["04"]["completed"]
    verify_history()

    # Same row count, changed output or road input: never re-bind a stale receipt.
    db = engine._get_connection(PID)
    for mutation in ("UPDATE road_syntax_v2 SET int_r800=int_r800+1", "UPDATE roads SET name='changed'",
                     "UPDATE boundary SET geom=ST_MakeEnvelope(105,31,105.01,31.01)"):
        db.execute("BEGIN")
        try:
            db.execute(mutation)
            assert not snapshot()["segments"]
        finally:
            db.execute("ROLLBACK")
    # Real restart path: new engine and empty in-memory task cache, same on-disk DB.
    for db in engine._connections.values():
        db.close()
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    monkeypatch.setattr(spatial, "_ENGINE_SINGLETON", engine)
    hr._runs.clear()
    engine.switch_project(PID)
    restored = snapshot()
    assert len(restored["segments"]) == 60
    assert client.get("/api/v1/diagnosis/spatial-syntax/summary").json()["summary"]["diagnosis_stamp"] == restored["diagnosis_stamp"]
    verify_history()

    unsaved = RUNS+"/"+client.post(RUNS, json={**start, "project_version": restored["project_version"]}).json()["run_ref"]
    engine.ingest_local_file("boundary", _vector(tmp_path/"moved.geojson", [box(x, y, x+.003, y+.003)]), PID)
    assert not snapshot()["segments"]
    assert client.get(unsaved).status_code == 409
    verify_history()
