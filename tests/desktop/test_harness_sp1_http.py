"""HTTP end-to-end integration tests for /api/v1/harness-sp1 chained with R0 and R1."""
from __future__ import annotations

from collections import OrderedDict
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from desktop.backend.harness_r0 import scope as r0_scope
from desktop.backend.routers import harness_r0 as r0_api
from desktop.backend.routers import harness_r1 as r1_api
from desktop.backend.routers import harness_sp1 as sp1_api
from src.core import runtime_adapter, spatial_engine_v2 as spatial


PID = "sp1_http_site"


@pytest.fixture
def sp1_client(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "sp1-test-token")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    reg = engine._ensure_registry()
    reg["projects"][PID] = {"project_id": PID}
    reg["active_project_id"] = PID
    engine._write_registry(reg)
    engine._project_dir(PID)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)
    monkeypatch.setattr(r0_api, "_runs", OrderedDict())
    monkeypatch.setattr(r1_api, "_jobs", OrderedDict())

    db = engine._get_connection(PID)
    db.execute("""
        CREATE TABLE boundary AS
            SELECT 1 AS id, 'scope' AS name, ST_MakeEnvelope(104.080, 30.665, 104.090, 30.675) AS geom;
        CREATE TABLE buildings AS
            SELECT 1 AS bldg_id, FALSE AS is_historical, '存量公服楼' AS hist_name,
                   ST_MakeEnvelope(104.0820, 30.6710, 104.0830, 30.6720) AS geom
            UNION ALL
            SELECT 2 AS bldg_id, TRUE AS is_historical, '保护建筑' AS hist_name,
                   ST_MakeEnvelope(104.0865, 30.6710, 104.0875, 30.6720) AS geom;
        CREATE TABLE plots AS
            SELECT 10 AS plot_id, '街角空地' AS name,
                   ST_MakeEnvelope(104.0840, 30.6672, 104.0850, 30.6682) AS geom;
        CREATE TABLE roads AS
            SELECT 1 AS road_id, '北街' AS name,
                   ST_GeomFromText('LINESTRING(104.0815 30.6700, 104.0845 30.6700)') AS geom
            UNION ALL
            SELECT 2 AS road_id, '东街' AS name,
                   ST_GeomFromText('LINESTRING(104.0845 30.6700, 104.0875 30.6700)') AS geom
            UNION ALL
            SELECT 3 AS road_id, '南巷' AS name,
                   ST_GeomFromText('LINESTRING(104.0845 30.6700, 104.0845 30.6685)') AS geom;
        CREATE TABLE poi AS
            SELECT 1 AS poi_id, '社区中心' AS name, 'community' AS category,
                   ST_GeomFromText('POINT(104.0816 30.67005)') AS geom;
        CREATE TABLE stage_bus(stage_code VARCHAR, key VARCHAR, payload_json VARCHAR);
    """)
    rev = db.execute("SELECT md5(md5(ST_AsWKB(geom))) FROM boundary").fetchone()[0]
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_boundary',?)", [json.dumps(dict(origin="explicit_import", count=1, revision=rev))])
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_buildings',?)", [json.dumps(dict(origin="explicit_import", file="b.geojson", count=2))])
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_roads',?)", [json.dumps(dict(origin="explicit_import", file="r.geojson", count=3))])

    app = FastAPI()
    app.include_router(sp1_api.router)
    app.include_router(r0_api.router)
    app.include_router(r1_api.router)

    version = engine.get_project_version(PID)
    meta = {"project_id": PID, "project_version": version, "boundary_revision": rev}
    try:
        with TestClient(app, headers={"X-UD-Token": "sp1-test-token"}) as client:
            yield client, meta
    finally:
        db.close()


def test_sp1_requires_session_token_and_blocks_non_human_spatial_op(sp1_client):
    client, meta = sp1_client
    no_auth = TestClient(client.app)
    assert no_auth.get("/api/v1/harness-sp1/anchors", params={"project_id": PID}).status_code == 401

    bad = client.post("/api/v1/harness-sp1/spatial-ops/run", json={
        "project_id": PID,
        "op": "measure",
        "params": {"use_project_boundary": True},
        "triggered_by": "model",
    })
    assert bad.status_code == 403
    assert bad.json()["detail"] == "HUMAN_TRIGGER_REQUIRED"


def test_sp1_anchors_snap_spatial_ops_and_logs(sp1_client):
    client, meta = sp1_client
    # 1. Create working anchor
    r1 = client.post("/api/v1/harness-sp1/anchors", json={
        "project_id": PID,
        "kind": "courtyard",
        "label": "北侧小广场",
        "geometry": {"type": "Polygon", "coordinates": [[[104.0820, 30.6690], [104.0830, 30.6690], [104.0830, 30.6697], [104.0820, 30.6697], [104.0820, 30.6690]]]},
        "boundary_revision": meta["boundary_revision"],
        "project_version": meta["project_version"],
        "expected_revision": 0,
    })
    assert r1.status_code == 200, r1.text
    anc_id = r1.json()["anchor_id"]

    # 2. Snap a point onto project roads
    snapped = client.post("/api/v1/harness-sp1/anchors/snap", json={
        "project_id": PID,
        "geometry": {"type": "Point", "coordinates": [104.08451, 30.67001]},
        "snap_layers": ["roads"],
        "tolerance_m": 5.0,
    })
    assert snapped.status_code == 200
    assert snapped.json()["snapped_count"] == 1
    assert snapped.json()["details"][0]["layer"] == "roads"

    # 3. Run spatial_op buffer and save directly into working anchors
    buf = client.post("/api/v1/harness-sp1/spatial-ops/run", json={
        "project_id": PID,
        "op": "buffer",
        "params": {"geometries": [{"type": "Point", "coordinates": [104.0845, 30.6700]}], "distance_m": 15.0},
        "triggered_by": "human",
        "boundary_revision": meta["boundary_revision"],
        "project_version": meta["project_version"],
        "save_as_anchor": True,
        "save_anchor_label": "路口15m缓冲区",
    })
    assert buf.status_code == 200, buf.text
    assert buf.json()["status"] == "ok"
    assert buf.json()["saved_anchor_id"] is not None

    # 4. Undo removes the buffered anchor, redo restores it
    u = client.post("/api/v1/harness-sp1/anchors/undo", json={"project_id": PID, "expected_revision": 2})
    assert u.status_code == 200 and len(u.json()["items"]) == 1
    re_res = client.post("/api/v1/harness-sp1/anchors/redo", json={"project_id": PID, "expected_revision": 1})
    assert re_res.status_code == 200 and len(re_res.json()["items"]) == 2

    # 5. Logs contain the buffer run
    logs = client.get("/api/v1/harness-sp1/spatial-ops/logs", params={"project_id": PID})
    assert logs.status_code == 200 and len(logs.json()["items"]) == 1
    assert logs.json()["items"][0]["op_name"] == "buffer"
    assert anc_id != buf.json()["saved_anchor_id"]


def test_sp1_draft_to_r0_and_r1_and_proposal_tree_end_to_end(sp1_client):
    client, meta = sp1_client
    ext = client.post("/api/v1/harness-sp1/draft/extract", json=meta)
    assert ext.status_code == 200, ext.text
    draft = ext.json()

    # Compile R0 site_data and start real R0 run!
    r0_b = draft["r0_draft"]["buildings"][0]
    r0_edges = [{"edge_ref": e["edge_ref"], "access_status": "verified", "open_conditions": "always"} for e in draft["r0_draft"]["walk_network"]["edges"]]
    r0_anchors = [{"feature_ref": a["feature_ref"], "include": True, "verified": True, "access": "open", "open_conditions": "always"} for a in draft["r0_draft"]["anchors"]]
    c_r0 = client.post("/api/v1/harness-sp1/draft/compile-r0", json={
        **meta,
        "review": {
            "human_verified": True,
            "source_ref": "现场复核2026-12",
            "buildings": [{"feature_ref": r0_b["feature_ref"], "verified": True, "protection_status": "clear", "evidence_source": "现场确认"}],
            "anchors": r0_anchors,
            "edges": r0_edges,
            "include_walk_network": True,
        },
    })
    assert c_r0.status_code == 200, c_r0.text
    assert c_r0.json()["validated_against_live_scope"] is True

    # Feed compiled site_data directly into /api/v1/harness-r0/runs
    run_res = client.post("/api/v1/harness-r0/runs", json={
        **meta,
        "skill_id": "renewal_variants",
        "mode": "manual",
        "confirm_brief": True,
        "brief": {"goal": "核验真实片区拆改留双方案"},
        "site_data": c_r0.json()["site_data"],
    })
    assert run_res.status_code == 200, run_res.text
    run_obj = run_res.json()

    # Compile R1 survey and verify with /api/v1/harness-r1/survey!
    c_r1 = client.post("/api/v1/harness-sp1/draft/compile-r1", json={
        **meta,
        "review": {
            "human_verified": True,
            "source_label": "片区生活圈踏勘",
            "source_date": "2026-12-20",
            "edges": r0_edges,
            "facilities": [{"ref": f["ref"], "verified": True, "open_conditions": "always"} for f in draft["r1_draft"]["facilities"]],
            "origins": [{"ref": o["ref"], "verified": True} for o in draft["r1_draft"]["origins"]],
            "candidates": [{"ref": c["ref"], "mode": c["mode"], "allowed": True} for c in draft["r1_draft"]["candidates"]],
        },
    })
    assert c_r1.status_code == 200, c_r1.text
    assert c_r1.json()["inventory"]["status"] == "ok"
    assert c_r1.json()["inventory"]["eligible_candidates"] >= 2

    r1_survey_check = client.post("/api/v1/harness-r1/survey", json={
        **meta,
        "survey": c_r1.json()["survey"],
        "survey_confirmed": True,
    })
    assert r1_survey_check.status_code == 200, r1_survey_check.text
    assert r1_survey_check.json()["inventory"]["status"] == "ok"

    # Register R0 run into Proposal Tree, fork, compare, rollback
    reg1 = client.post("/api/v1/harness-sp1/tree/register", json={
        "project_id": PID,
        "skill_id": "renewal_variants",
        "run_ref": run_obj["run_ref"],
        "title": "主方案 V1",
        "snapshot_digest": run_obj["snapshot_ref"],
        "boundary_revision": meta["boundary_revision"],
        "project_version": meta["project_version"],
        "origin": "human",
        "metrics": {"walk_distance_m": 150.0},
        "payload": {"actions": [{"op": "repair", "feature_ref": r0_b["feature_ref"]}]},
    })
    assert reg1.status_code == 200, reg1.text
    n1 = reg1.json()["node_id"]

    forked = client.post(f"/api/v1/harness-sp1/tree/{n1}/fork", json={
        "project_id": PID,
        "title": "步行优化分支",
        "metrics_override": {"walk_distance_m": 110.0},
    })
    assert forked.status_code == 200
    n2 = forked.json()["node_id"]

    cmp_r = client.post("/api/v1/harness-sp1/tree/compare", json={
        "project_id": PID,
        "left_node_id": n1,
        "right_node_id": n2,
    })
    assert cmp_r.status_code == 200
    assert cmp_r.json()["metric_diffs"][0]["delta"] == -40.0

    rb = client.post(f"/api/v1/harness-sp1/tree/{n1}/rollback", json={"project_id": PID})
    assert rb.status_code == 200 and rb.json()["status"] == "rolled_back"
    listed = client.get("/api/v1/harness-sp1/tree", params={"project_id": PID})
    assert listed.status_code == 200 and len(listed.json()["items"]) == 3
