"""Synthetic in-memory spatial data; no live workspace, credentials or model providers."""
from types import SimpleNamespace
import threading

import duckdb
from fastapi import HTTPException
import pytest

from desktop.backend.routers import diagnosis as api
from src.core import runtime_adapter as runtime
from src.core import spatial_engine_v2 as spatial


PID = "qa_diagnosis"
SCORE = {"project_id": PID, "weights": {"far_gap": 0.25}}
LOCK = {"project_id": PID, "plot_id": 0, "plot_name": "QA0"}


@pytest.fixture
def scene(monkeypatch):
    db = duckdb.connect(":memory:", config={
        "autoinstall_known_extensions": "false", "autoload_known_extensions": "false", "threads": "1",
    })
    db.execute("LOAD spatial")
    db.execute("SET geometry_always_xy=false; SET enable_external_access=false")
    db.execute("""
        CREATE TABLE plots AS SELECT id plot_id, concat('QA',id) AS name, 11000.0 shape_area,x min_lon,30.0 min_lat,x+.001 max_lon,30.001 max_lat,ST_MakeEnvelope(x,30,x+.001,30.001) geom FROM (VALUES (0,104.0),(1,104.1)) t(id,x);
        CREATE TABLE buildings AS SELECT plot_id bldg_id, 3 AS floor,9.0 height_m,false is_historical,min_lon,max_lon,min_lat,max_lat,ST_MakeEnvelope(min_lon,min_lat,min_lon+.0005,min_lat+.0005) geom FROM plots;
        ALTER TABLE buildings ADD source_floor DOUBLE;
        UPDATE buildings SET source_floor = floor;
        CREATE TABLE poi AS SELECT name,min_lon+.0005 lon,min_lat+.0005 lat,ST_Centroid(geom) geom FROM plots;
        CREATE TABLE traffic AS SELECT 20 AS volume,0 congestion,geom FROM poi;
        CREATE TABLE landuse(lu_type VARCHAR, geom GEOMETRY, min_lon DOUBLE,min_lat DOUBLE,max_lon DOUBLE,max_lat DOUBLE);
        CREATE TABLE nlp(sentiment DOUBLE, geom GEOMETRY);
        CREATE TABLE gvi(gvi DOUBLE,svf DOUBLE,clutter DOUBLE,enclosure DOUBLE,lon DOUBLE,lat DOUBLE,geom GEOMETRY);
        CREATE TABLE stage_bus(stage_code VARCHAR, key VARCHAR, payload_json VARCHAR,
                               updated_at DOUBLE, PRIMARY KEY(stage_code,key));
        INSERT INTO gvi SELECT CASE WHEN name='QA0' THEN 0 ELSE 30 END,
            CASE WHEN name='QA0' THEN 0 ELSE 40 END, 0, 0, lon, lat, geom FROM poi;
    """)
    registry = SimpleNamespace(id=PID, stamp=1)
    engine = object.__new__(spatial.SpatialEngineV2)
    engine._lock = threading.RLock()
    engine._project_locks = {}
    engine._resolve_project_id = lambda p=None: p or PID
    engine._get_connection = lambda p: db
    engine._normalize_geom_crs = lambda *a: None
    engine._enrich_fused_with_massing = lambda c, rows: rows
    engine.get_boundary_area_m2 = lambda p: 22000
    engine.get_project_version = lambda p: 1
    engine.ensure_project_initialized = lambda p=None: {"tables": {
        k: db.execute("SELECT count(*) FROM " + k).fetchone()[0] for k in ("buildings", "poi", "traffic", "plots", "gvi")
    }}
    engine.registry_path = SimpleNamespace(stat=lambda: SimpleNamespace(st_mtime_ns=registry.stamp))

    def active_dir(engine, pid):
        if registry.id != pid:
            raise api.LayerConflict("changed")

    monkeypatch.setattr(api, "_active_dir", active_dir, raising=False)
    monkeypatch.setattr(api, "infer_plot_diagnostics", lambda *a: [])
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(runtime, "_PROJECT_STATES", {PID: {"stage_bus": {}}})
    monkeypatch.setattr(runtime, "_get_st_session_state", lambda: None)
    with runtime.bind_project(PID):
        try:
            engine.build_fused_plots_table(force_rebuild=True)
            yield engine, db, registry
        finally:
            db.close()


@pytest.mark.parametrize("route, body, status", [
    ("mpi", {}, 422),
    ("mpi", {"project_id": PID}, 422),
    ("mpi", {**SCORE, "project_id": "other"}, 409),
    ("mpi", {**SCORE, "weights": {}}, 422),
    ("mpi", {**SCORE, "overrides": {"0": {"plot_id": 1}}}, 422),
    ("mpi", {**SCORE, "overrides": {"absent": {"far": 3}}}, 422),
    ("lock", {}, 422),
    ("lock", {"project_id": PID, "plot_name": "QA0"}, 422),
    ("lock", {**LOCK, "project_id": "other"}, 409),
    ("lock", {**LOCK, "plot_id": " "}, 422),
    ("lock", {**LOCK, "plot_id": 72}, 422),
    ("lock", {**LOCK, "plot": {"plot_id": 1}}, 422),
    ("lock", {**LOCK, "plot": {"name": "QA1"}}, 422),
    ("lock", {**LOCK, "plot": {"project_id": "other"}}, 422),
])
def test_reject_before_stage_writes(scene, route, body, status):
    engine, _, _ = scene
    fn = api.compute_ahp_mpi if route == "mpi" else api.lock_target_plot
    with pytest.raises(HTTPException) as exc:
        fn(body)
    assert exc.value.status_code == status
    assert engine.load_stage_bus_flat(PID) == {}
    assert runtime.get_state("stage_bus") == {}


@pytest.mark.parametrize("route", ["lock", "mpi"])
def test_switch_or_return_during_read_prevents_publication(scene, monkeypatch, route):
    engine, _, registry = scene
    attr = "get_plot_observations" if route == "lock" else "compute_ahp_mpi"
    original = getattr(engine, attr)

    def delay(*args, **kwargs):
        value = original(*args, **kwargs)
        if route == "lock":
            registry.id = "other"
        else:
            registry.stamp += 1
        return value

    monkeypatch.setattr(engine, attr, delay)
    with pytest.raises(HTTPException) as exc:
        api.lock_target_plot(LOCK) if route == "lock" else api.compute_ahp_mpi(SCORE)
    assert exc.value.status_code == 409
    assert engine.load_stage_bus_flat(PID) == {}
    assert runtime.get_state("stage_bus") == {}


@pytest.mark.parametrize("route", ["lock", "mpi"])
def test_partial_database_failure_restores_old_target_and_does_not_change_geometry(scene, monkeypatch, route):
    engine, db, _ = scene
    api.lock_target_plot({"project_id": PID, "plot_id": 1})
    before = engine.load_stage_bus_flat(PID)
    original = api.save_stage_output
    geometry = db.execute("SELECT plot_id, ST_AsText(geom) FROM plots ORDER BY plot_id").fetchall()
    calls = []

    def fail(stage, key, value):
        original(stage, key, value)
        calls.append(key)
        if len(calls) == 3:
            raise RuntimeError("deliberate failure")

    monkeypatch.setattr(api, "save_stage_output", fail)
    with pytest.raises(RuntimeError, match="deliberate failure"):
        api.lock_target_plot(LOCK) if route == "lock" else api.compute_ahp_mpi(SCORE)
    assert len(calls) == 3
    assert engine.load_stage_bus_flat(PID) == before
    assert runtime.get_state("stage_bus") == before
    assert db.execute("SELECT plot_id, ST_AsText(geom) FROM plots ORDER BY plot_id").fetchall() == geometry


def test_real_zero_id_uses_verified_score_and_real_observations(scene):
    engine, _, registry = scene
    computed = api.compute_ahp_mpi(SCORE)
    assert computed["status"] == "ok" and computed["project_id"] == PID
    assert len(engine.load_stage_bus_flat(PID)) == 6
    matched = next(item for item in computed["ranking"] if item["plot_id"] == 0)
    locked = api.lock_target_plot({**LOCK, "mpi_score": 99.9})
    target = locked["target_plot"]
    assert locked["project_id"] == target["project_id"] == PID
    assert target["plot_id"] == 0 and target["name"] == "QA0"
    assert target["metrics"]["gvi"] == target["metrics"]["svf"] == 0
    assert target["mpi_score"] == matched["mpi_score"] != 99.9
    assert api.get_target_plot()["target_plot"] == target
    registry.stamp += 1
    assert api.lock_target_plot(LOCK)["target_plot"]["mpi_score"] is None


def test_no_score_does_not_synthesize_a_lock_or_default_rank(scene):
    engine, db, _ = scene
    db.execute("DELETE FROM gvi")
    result = api.compute_ahp_mpi(SCORE)
    assert result["status"] == "missing_data"
    assert result["ranking"] == [] and result["top_score"] is None
    assert engine.load_stage_bus_flat(PID) == {}
    assert api.get_target_plot()["target_plot"] is None
    assert api.lock_target_plot(LOCK)["target_plot"]["mpi_score"] is None
