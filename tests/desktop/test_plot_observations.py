"""Synthetic DuckDB tests; no user projects, demo data or network."""
from pathlib import Path

import pandas as pd
import pytest

from desktop.backend.routers import diagnosis as api
from test_diagnosis_ownership import LOCK, PID, SCORE, scene  # noqa: F401


WEIGHTS = dict(far_gap=.25, urgency=.22, poi_vitality=.18, green_svf=.15, syntax_access=.2)


def complete(db):
    db.execute("""
        ALTER TABLE buildings ADD source_height DOUBLE;
        ALTER TABLE buildings ADD source_hist BOOLEAN;
        UPDATE buildings SET source_height=height_m, source_hist=is_historical;
        ALTER TABLE traffic ADD source_pair BOOLEAN DEFAULT true;
        UPDATE traffic SET volume=0;
        ALTER TABLE nlp ADD score_origin VARCHAR;
        INSERT INTO nlp SELECT 0,geom,'field' FROM poi;
        CREATE TABLE road_syntax_v2 AS SELECT
          ST_MakeLine(ST_Point(min_lon,min_lat),ST_Point(max_lon,max_lat)) geom, 0::DOUBLE int_rn FROM plots;
    """)


def test_zero_distinct_from_missing(scene):
    engine, db, _ = scene
    first = engine.get_fused_plots_geojson(PID)["features"][0]["properties"]
    assert (first["gvi_mean"], first["svf_mean"]) == (0, 0)
    assert first["mpi_score"] is None and first["rank"] is None
    db.execute("UPDATE gvi SET gvi=NULL WHERE lon<104.05; INSERT INTO poi SELECT * FROM poi")
    a, b = engine.get_diagnostic_plots(PID)
    assert a["poi_count"] == 2 and a["gvi_mean"] is None and a["svf_mean"] == 0
    assert b["gvi_mean"] == 30 and b["svf_mean"] == 40 and b["gvi_samples"] == 1
    db.execute("DELETE FROM gvi WHERE lon<104.05")
    result = engine.compute_ahp_mpi({"green_svf": 1}, {"0": {"gvi": .8}}, PID)
    assert not result["ranking"] and result["top_score"] is None
    a, b = result["incomplete"][0], result["eligible_scores"][0]
    assert a["plot_id"] == 0 and a["svf_samples"] == 0 and a["mpi_score"] is None
    assert b["plot_id"] == 1 and b["rank"] is None and b["mpi_score"] is not None
    db.execute("DELETE FROM gvi")
    assert all(x["gvi_mean"] is x["svf_mean"] is None for x in engine.get_diagnostic_plots(PID))


def test_five_controls_and_same_name(scene):
    engine, db, _ = scene
    db.execute("UPDATE plots SET name='duplicate'")
    complete(db)
    result = engine.compute_ahp_mpi(WEIGHTS, project_id=PID)
    assert set(result["radar_by_plot_id"]) == {"0", "1"} and not result["radar_by_plot"]
    canonical = ["far_gap", "bldg_density", "poi_vitality", "green_quality", "traffic_access"]
    assert result["weights"] == pytest.approx(dict(zip(canonical, WEIGHTS.values())))
    a = next(p for p in result["ranking"] if p["plot_id"] == 0)
    assert a["syntax_samples"] == a["traffic_samples"] == a["sentiment_samples"] == 1
    assert a["syntax_int_mean"] == a["traffic_load_mean"] == a["sentiment_mean"] == 0
    for slider, dim in zip(WEIGHTS, canonical):
        only = engine.compute_ahp_mpi({k: int(k == slider) for k in WEIGHTS}, project_id=PID)
        row = next(p for p in only["ranking"] if p["plot_id"] == 0)
        parts = row["component_scores"]
        expected = .65*parts[dim]+.35*parts["sentiment"] if dim == "traffic_access" else parts[dim]
        assert row["mpi_score"] == round(expected, 1)
        assert row["radar"] == a["radar"] and row["observation_id"] == a["observation_id"]
    db.execute("UPDATE road_syntax_v2 SET int_rn=1.8")
    changed = next(x for x in engine.compute_ahp_mpi(WEIGHTS)["ranking"] if x["plot_id"] == 0)
    assert [k for k, v in changed["component_scores"].items() if v != a["component_scores"][k]] == ["traffic_access"]


def test_legacy_no_proof(scene):
    engine, db, _ = scene
    db.execute("ALTER TABLE buildings DROP COLUMN source_floor; INSERT INTO nlp SELECT .62,geom FROM poi")
    row = engine.get_diagnostic_plots(PID)[0]
    assert row["far"] is row["existing_height_m"] is row["avg_floor"] is None
    assert row["traffic_load_mean"] is row["sentiment_mean"] is None
    assert row["provenance"]["floor"] == "unknown"
    assert not engine.compute_ahp_mpi({"far_gap": 1})["ranking"]
    assert db.execute("SELECT floor,height_m FROM buildings LIMIT 1").fetchone() == (3, 9)
    assert engine.get_datav_payload(PID)["avg_height"] is None


def test_ingest_keeps_null_and_render_estimates(scene, monkeypatch):
    engine, db, _ = scene
    source = Path(__file__)  # only existence is checked; input is in memory
    def create(conn, table, _pq, sql, *_):
        conn.execute(sql.replace("CREATE TABLE", "CREATE OR REPLACE TABLE").replace("ST_Read(?)", "raw_b"))
        return engine._table_count(conn, table)
    monkeypatch.setattr(engine, "_try_load_cached_table", lambda *_: 0)
    monkeypatch.setattr(engine, "_load_or_create_table_from_parquet", create)
    data = dict(lon=[104.0, 104.1], lat=[30, 30], score=[0, "bad"], volume=[0, -1], congestion=[0, None])
    monkeypatch.setattr(pd, "read_csv", lambda *a, **kw: pd.DataFrame(data))
    engine._ingest_traffic(db, source, source)
    engine._ingest_nlp(db, source, source)
    assert db.execute("SELECT volume,congestion,source_pair FROM traffic ORDER BY node_id").fetchall() == [
        (0, 0, True), (None, None, False)]
    assert db.execute("SELECT sentiment,score_origin FROM nlp ORDER BY doc_id").fetchall() == [
        (0, "field"), (None, "missing")]
    data.pop("score")
    data.pop("volume")
    data["text"] = ["满意", ""]
    engine._ingest_traffic(db, source, source)
    engine._ingest_nlp(db, source, source)
    assert db.execute("SELECT COUNT(volume) FROM traffic").fetchone() == (0,)
    assert db.execute("SELECT score_origin FROM nlp ORDER BY doc_id").fetchall() == [
        ("text_estimate",), ("missing",)]
    db.execute("CREATE TABLE raw_b AS SELECT geom, CASE WHEN bldg_id=0 THEN 3 END AS floor FROM buildings")
    monkeypatch.setattr(engine, "_st_read_col_map", lambda *_: {"floor": "floor", "geom": "geom"})
    engine._ingest_buildings(db, source, source)
    assert db.execute("SELECT floor,source_floor,source_height FROM buildings ORDER BY floor").fetchall() == [
        (2, None, None), (3, 3, None)]


def client_for(scene, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    engine, _, _ = scene
    monkeypatch.setattr(api, "load_stage_output", lambda _s, _k, d=None: d)
    monkeypatch.setattr(api, "get_site_name", lambda: "synthetic")
    monkeypatch.setattr(api, "get_site_city", lambda: "synthetic")
    monkeypatch.setattr(api, "get_map_viewport", lambda: {}, raising=False)
    monkeypatch.setattr(engine, "get_project_viewport", lambda p=PID: {"project_id": p})
    monkeypatch.setattr(engine, "get_layer_geojson", lambda *a, **kw: {"features": []})
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.verify_session_token] = lambda: True
    return TestClient(app, base_url="http://isolated.test/api/v1/diagnosis/")


def test_routes_no_implicit_ranking(scene, monkeypatch):
    engine, db, _ = scene
    complete(db)
    before = db.execute("SELECT ST_AsWKB(geom) FROM plots ORDER BY plot_id").fetchall()
    def forbidden(*args, **kwargs):
        raise AssertionError("Read should never run or fabricate a score or syntax")
    monkeypatch.setattr(engine, "compute_ahp_mpi", forbidden)
    monkeypatch.setattr(engine, "get_spatial_syntax_summary", forbidden)
    monkeypatch.setattr(engine, "analyze_full_network_syntax", forbidden)
    with client_for(scene, monkeypatch) as c:
        f = c.get("fused-plots").json()
        d = c.get("datav/payload").json()
        assert not d["mpi_ranking"] and not d["radar_data"] and not d["target_plot"]
        assert f["project_id"] == d["project_id"] == PID
        assert f["project_version"] == d["project_version"] == 1
        assert f["diagnosis_stamp"] == d["diagnosis_stamp"] == "1:1"
        assert f["plots"] == d["fused_plots"]
        assert not any(x["mpi_score"] is not None for x in f["plots"])
        assert f["geojson"]["features"][0]["properties"]["gvi_mean"] == 0
        assert d["fused_plots"][1]["gvi_mean"] == 30
        db.execute("UPDATE gvi SET svf=NULL WHERE lon<104.05")
        changed = c.get("datav/payload").json()["fused_plots"][0]
        assert changed["gvi_mean"] == 0 and changed["svf_mean"] is None
        assert changed["svf_samples"] == 0 and changed["gvi_samples"] == 1
        assert engine.load_stage_bus_flat(PID) == {}
        assert db.execute("SELECT ST_AsWKB(geom) FROM plots ORDER BY plot_id").fetchall() == before


def test_scores_bound_to_observations_and_project(scene, monkeypatch):
    engine, db, registry = scene
    complete(db)
    payload = {"project_id": PID, "weights": WEIGHTS}
    with client_for(scene, monkeypatch) as c:
        sim = c.post("mpi/compute", json={**payload, "overrides": {"0": {"gvi": 0.1}}}).json()
        assert sim["simulated"] and not sim["comparable"] and engine.load_stage_bus_flat(PID) == {}
        assert c.post("mpi/compute", json={**payload, "weights": {"bogus": 1}}).status_code == 422
        full = c.post("mpi/compute", json=payload).json()
        assert full["status"] == "ok" and full["comparable"]
        assert full["ranking"][0]["plot_id"] == 0 and len(full["ranking"][0]["radar"]) == 6
        r = c.get("datav/payload").json()
        assert r["mpi_ranking"] == full["ranking"] and r["radar_data"]["plot_id"] == 0
        assert not r["target_plot"]
        g = c.get("fused-plots").json()["geojson"]["features"][0]["properties"]
        assert g["mpi_score"] == full["ranking"][0]["mpi_score"] and g["rank"] == 1
        lock = c.post("target-plot", json={**LOCK, "metrics": {"gvi": 99}}).json()["target_plot"]
        assert lock["mpi_score"] == g["mpi_score"] and lock["metrics"]["gvi"] == 0
        registry.stamp += 1
        assert not c.get("datav/payload").json()["mpi_ranking"]
        assert c.get("target-plot").json()["target_plot"]["mpi_score"] is None
        registry.stamp -= 1
        db.execute("UPDATE gvi SET gvi=12 WHERE lon>104.05")
        assert not c.get("datav/payload").json()["mpi_ranking"]
        db.execute("UPDATE gvi SET gvi=30 WHERE lon>104.05")
        monkeypatch.setattr(engine, "get_project_version", lambda *_: 2)
        assert not c.get("datav/payload").json()["mpi_ranking"]
        registry.id = "other"
        assert c.get("fused-plots").status_code == 409
        assert c.get("datav/payload").status_code == 409


def test_partial_never_ranks_or_locks(scene, monkeypatch):
    engine, db, _ = scene
    complete(db)
    db.execute("DELETE FROM gvi WHERE lon<104.05")
    with client_for(scene, monkeypatch) as c:
        result = c.post("mpi/compute", json={**SCORE, "weights": WEIGHTS}).json()
        assert result["status"] == "missing_data" and not result["ranking"] and result["top_score"] is None
        assert result["incomplete"][0]["missing_metrics"] == ["gvi_mean", "svf_mean"]
        assert result["eligible_scores"][0]["rank"] is None
        assert not c.get("target-plot").json()["target_plot"] and not engine.load_stage_bus_flat(PID)


def test_corrupt_or_foreign_ranking_rejected(scene, monkeypatch):
    engine, _, _ = scene
    result = api.compute_ahp_mpi(SCORE)
    ranking = result["ranking"]
    assert ranking and ranking[0]["comparable"]
    bus = engine.load_stage_bus_flat(PID)
    monkeypatch.setattr(engine, "load_stage_bus_flat", lambda *_: bus)
    monkeypatch.setattr(engine, "get_project_viewport", lambda p: {})
    monkeypatch.setattr(api, "get_site_city", lambda: "")
    monkeypatch.setattr(api, "get_site_name", lambda: "")
    for change in ({"project_id": "other"}, {"plot_id": 1}, {"rank": 2},
                   {"missing_metrics": ["gvi_mean"]}, {"observation_id": None}):
        bus[f"05_{api.SK.MPI_RANKING}"] = [{**ranking[0], **change}, ranking[1]]
        assert not api.get_datav_dashboard_payload()["mpi_ranking"]


def test_stale_snapshot_and_syntax_receipt(scene, monkeypatch):
    engine, _, registry = scene
    monkeypatch.setattr(engine, "analyze_full_network_syntax",
                        lambda **kw: {"summary": {"total_segments": 3, "project_version": 1}})
    with client_for(scene, monkeypatch) as c:
        result = c.post("spatial-syntax/run", json={}).json()
        assert result["summary"]["diagnosis_stamp"] == "1:1"
        assert c.get("datav/payload").json()["spatial_syntax"]["total_segments"] == 3
        registry.stamp += 1
        assert not c.get("datav/payload").json()["spatial_syntax"]
        def switch(*_):
            registry.stamp += 1
            return {}
        monkeypatch.setattr(engine, "get_project_viewport", switch)
        assert c.get("fused-plots").status_code == 409
        assert c.get("datav/payload").status_code == 409
