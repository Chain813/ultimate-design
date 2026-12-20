"""Offline tests for SP1 isolated DuckDB stores (working anchors, snap, proposal tree) and real-project draft compiler."""
from __future__ import annotations

from hashlib import sha256
import json

import pytest

from desktop.backend.harness_r0 import field_data, scope as r0_scope
from desktop.backend.harness_r1 import gis_tools as r1_gis
from desktop.backend.harness_sp1.drafts import (
    compile_verified_r0_site_data,
    compile_verified_r1_survey,
    extract_project_draft,
)
from desktop.backend.harness_sp1.store import (
    ProposalTreeStore,
    SpatialOpLogStore,
    StoreError,
    WorkingAnchorStore,
    snap_geometry,
)
from src.core import runtime_adapter, spatial_engine_v2 as spatial


def _build_real_project(tmp_path, monkeypatch):
    pid = "sp1_real_site"
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    reg = engine._ensure_registry()
    reg["projects"][pid] = {"project_id": pid}
    reg["active_project_id"] = pid
    engine._write_registry(reg)
    folder = engine._project_dir(pid)
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", pid)
    db = engine._get_connection(pid)
    db.execute("""
        CREATE TABLE boundary AS
            SELECT 1 AS id, 'scope' AS name, ST_MakeEnvelope(104.080, 30.665, 104.090, 30.675) AS geom;
        CREATE TABLE buildings AS
            SELECT 1 AS bldg_id, FALSE AS is_historical, '北侧市场楼' AS hist_name,
                   ST_MakeEnvelope(104.0820, 30.6710, 104.0830, 30.6720) AS geom
            UNION ALL
            SELECT 2 AS bldg_id, TRUE AS is_historical, '历史牌坊' AS hist_name,
                   ST_MakeEnvelope(104.0865, 30.6710, 104.0875, 30.6720) AS geom;
        CREATE TABLE plots AS
            SELECT 10 AS plot_id, '南侧空地' AS name,
                   ST_MakeEnvelope(104.0840, 30.6672, 104.0850, 30.6682) AS geom;
        CREATE TABLE roads AS
            SELECT 1 AS road_id, '主街北段' AS name,
                   ST_GeomFromText('LINESTRING(104.0815 30.6700, 104.0845 30.6700)') AS geom
            UNION ALL
            SELECT 2 AS road_id, '主街东段' AS name,
                   ST_GeomFromText('LINESTRING(104.0845 30.6700, 104.0875 30.6700)') AS geom
            UNION ALL
            SELECT 3 AS road_id, '支巷南段' AS name,
                   ST_GeomFromText('LINESTRING(104.0845 30.6700, 104.0845 30.6685)') AS geom;
        CREATE TABLE poi AS
            SELECT 1 AS poi_id, '社区卫生站' AS name, 'medical' AS category,
                   ST_GeomFromText('POINT(104.0816 30.67005)') AS geom;
        CREATE TABLE stage_bus(stage_code VARCHAR, key VARCHAR, payload_json VARCHAR);
    """)
    rev = db.execute("SELECT md5(md5(ST_AsWKB(geom))) FROM boundary").fetchone()[0]
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_boundary',?)", [json.dumps(dict(origin="explicit_import", count=1, revision=rev))])
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_buildings',?)", [json.dumps(dict(origin="explicit_import", file="b.geojson", count=2))])
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_roads',?)", [json.dumps(dict(origin="explicit_import", file="r.geojson", count=3))])
    return engine, pid, folder, rev, db


def test_working_anchors_crud_optimistic_lock_undo_redo_and_snap(tmp_path):
    store = WorkingAnchorStore(tmp_path, "proj_a")
    empty = store.list()
    assert empty["revision"] == 0 and not empty["can_undo"] and not empty["can_redo"]

    c1 = store.create(
        kind="gate",
        label="东入口",
        geometry={"type": "Point", "coordinates": [104.082, 30.670]},
        properties={"access": "open", "open_conditions": "always"},
        expected_revision=0,
    )
    assert c1["revision"] == 1 and c1["can_undo"] and not c1["can_redo"]
    aid = c1["anchor_id"]

    # Optimistic concurrency conflict check
    with pytest.raises(StoreError) as exc:
        store.update(aid, label="冲突写入", expected_revision=0)
    assert exc.value.status_code == 409

    # Self-intersecting polygon rejected
    bowtie = {"type": "Polygon", "coordinates": [[[104.08, 30.67], [104.082, 30.672], [104.082, 30.67], [104.08, 30.672], [104.08, 30.67]]]}
    with pytest.raises(StoreError):
        store.create(kind="courtyard", label="坏面", geometry=bowtie, expected_revision=1)

    c2 = store.update(aid, label="东入口-核实", properties={"verified": True}, expected_revision=1)
    assert c2["revision"] == 2
    assert c2["items"][0]["label"] == "东入口-核实"

    u1 = store.undo(expected_revision=2)
    assert u1["revision"] == 1 and u1["can_redo"]
    assert u1["items"][0]["label"] == "东入口"

    r1 = store.redo(expected_revision=1)
    assert r1["revision"] == 2 and not r1["can_redo"]
    assert r1["items"][0]["label"] == "东入口-核实"

    d1 = store.delete(aid, expected_revision=2)
    assert d1["revision"] == 3 and len(d1["items"]) == 0

    # Snap point within 5m of target road vertex
    snapped = snap_geometry(
        {"type": "Point", "coordinates": [104.08201, 30.67001]},
        [{"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[104.082, 30.670], [104.085, 30.670]]}, "properties": {"layer": "roads"}}],
        tolerance_m=5.0,
    )
    assert snapped["status"] == "ok"
    assert snapped["snapped_count"] == 1
    assert snapped["details"][0]["mode"] == "vertex"
    assert abs(snapped["geometry"]["coordinates"][0] - 104.082) < 1e-6


def test_proposal_tree_register_fork_same_baseline_compare_and_rollback(tmp_path):
    tree = ProposalTreeStore(tmp_path, "proj_a")
    n1 = tree.register_node(
        skill_id="renewal_variants",
        run_ref="run_001",
        title="拆改留初版",
        snapshot_digest="digest_same_001",
        boundary_revision="a" * 32,
        project_version=2,
        origin="ai",
        metrics={"walk_distance_m": 160.0, "public_space_m2": 300.0},
        payload={"actions": [{"op": "repair", "feature_ref": "b1"}]},
    )
    n2 = tree.fork_node(
        n1["node_id"],
        title="人工微调版",
        notes="新增院落整治",
        metrics_override={"walk_distance_m": 115.0, "public_space_m2": 450.0},
        payload_patch={"actions": [{"op": "repair", "feature_ref": "b1"}, {"op": "organize_courtyard", "feature_ref": "c1"}]},
    )
    assert n2["parent_node_id"] == n1["node_id"]
    assert n2["origin"] == "ai_edited"

    cmp_res = tree.compare_nodes(n1["node_id"], n2["node_id"])
    assert cmp_res["comparable"] is True
    deltas = {m["metric"]: m["delta"] for m in cmp_res["metric_diffs"]}
    assert deltas["walk_distance_m"] == -45.0
    assert deltas["public_space_m2"] == 150.0
    assert cmp_res["action_summary"]["shared_exact_count"] == 1

    # Different baseline must be rejected with 409 BASELINE_MISMATCH
    n3 = tree.register_node(
        skill_id="renewal_variants",
        run_ref="run_002",
        title="新红线版本",
        snapshot_digest="digest_other_999",
        boundary_revision="b" * 32,
        project_version=3,
        origin="human",
        metrics={"walk_distance_m": 100.0},
    )
    with pytest.raises(StoreError) as exc:
        tree.compare_nodes(n1["node_id"], n3["node_id"])
    assert exc.value.code == "BASELINE_MISMATCH"
    assert exc.value.status_code == 409

    # Non-destructive rollback creates a new node and preserves full history
    rb = tree.rollback_node(n1["node_id"])
    assert rb["status"] == "rolled_back"
    assert rb["payload"]["rolled_back_from"] == n1["node_id"]
    listed = tree.list_nodes(current_boundary_revision="b" * 32, current_project_version=3)
    assert len(listed) == 4
    by_id = {x["node_id"]: x for x in listed}
    assert by_id[n1["node_id"]]["stale"] is True
    assert by_id[n3["node_id"]]["stale"] is False


def test_extract_draft_keeps_everything_unverified_and_compiles_valid_r0_and_r1(tmp_path, monkeypatch):
    engine, pid, folder, rev, db = _build_real_project(tmp_path, monkeypatch)
    try:
        # Add a user-drawn working anchor courtyard in isolated harness-proposals.duckdb
        WorkingAnchorStore(folder, pid).create(
            kind="courtyard",
            label="手绘街角院落",
            geometry={"type": "Polygon", "coordinates": [[[104.0822, 30.6690], [104.0830, 30.6690], [104.0830, 30.6697], [104.0822, 30.6697], [104.0822, 30.6690]]]},
            boundary_revision=rev,
            project_version=engine.get_project_version(pid),
        )
        # Snapshot workspace.duckdb bytes before extraction
        b_hash_before = sha256(
            json.dumps(db.execute("SELECT bldg_id, ST_AsGeoJSON(geom) FROM buildings ORDER BY bldg_id").fetchall()).encode()
        ).hexdigest()

        draft = extract_project_draft(engine, pid, rev, engine.get_project_version(pid), folder)
        assert draft["status"] == "ok"
        assert draft["crs_screen"]["status"] == "ok"
        assert len(draft["r0_draft"]["buildings"]) == 2
        assert all(b["verified"] is False and b["protection_status"] == "unknown" for b in draft["r0_draft"]["buildings"])
        assert all(e["access_status"] == "unknown" for e in draft["r0_draft"]["walk_network"]["edges"])
        assert all(c["allowed"] is False and c["verified"] is False for c in draft["r1_draft"]["candidates"])
        assert all("population" not in o for o in draft["r1_draft"]["origins"])
        assert any(a["source_layer"] == "working_anchors" for a in draft["r0_draft"]["anchors"])

        # Compile R0 site_data with explicit human verification -> must pass real R0 with_field_data!
        r0_b = draft["r0_draft"]["buildings"][0]
        r0_edges = [{"edge_ref": e["edge_ref"], "access_status": "verified", "open_conditions": "always"} for e in draft["r0_draft"]["walk_network"]["edges"]]
        r0_anchors = [{"feature_ref": a["feature_ref"], "include": True, "verified": True, "access": "open", "open_conditions": "always"} for a in draft["r0_draft"]["anchors"]]
        site_data = compile_verified_r0_site_data(draft, {
            "human_verified": True,
            "source_ref": "2026-12现场踏勘记录",
            "buildings": [{"feature_ref": r0_b["feature_ref"], "verified": True, "protection_status": "clear", "evidence_source": "规划局名录"}],
            "anchors": r0_anchors,
            "edges": r0_edges,
            "include_walk_network": True,
        })
        live_scope = r0_scope._scope_build(engine, pid, rev, engine.get_project_version(pid), "renewal_variants")
        merged = field_data.with_field_data(live_scope, site_data)
        assert merged["field_ref"].startswith("ev_field_")
        assert len(merged["walk_network"]["edges"]) == len(r0_edges)

        # Compile R1 survey with explicit human verification -> must pass gis_tools.inventory with >= 2 eligible candidates!
        cands = draft["r1_draft"]["candidates"]
        assert any(c["mode"] == "reuse" for c in cands) and any(c["mode"] == "new" for c in cands)
        survey = compile_verified_r1_survey(draft, {
            "human_verified": True,
            "source_label": "2026-12片区生活圈踏勘",
            "source_date": "2026-12-20",
            "edges": r0_edges,
            "facilities": [{"ref": f["ref"], "verified": True, "open_conditions": "always"} for f in draft["r1_draft"]["facilities"]],
            "origins": [{"ref": o["ref"], "verified": True} for o in draft["r1_draft"]["origins"]],
            "candidates": [{"ref": c["ref"], "mode": c["mode"], "allowed": True} for c in cands],
        })
        inv = r1_gis.inventory({"crs": "EPSG:4326", "scope_ref": "s_real", "boundary": draft["boundary"], **survey})
        assert inv["status"] == "ok", inv
        assert inv["eligible_candidates"] >= 2

        # Verify workspace.duckdb remained 100% read-only / unmodified
        b_hash_after = sha256(
            json.dumps(db.execute("SELECT bldg_id, ST_AsGeoJSON(geom) FROM buildings ORDER BY bldg_id").fetchall()).encode()
        ).hexdigest()
        assert b_hash_before == b_hash_after

        # Verify SpatialOpLogStore appends cleanly
        log_store = SpatialOpLogStore(folder, pid)
        op_id = log_store.append(op_name="measure", params={"crs": "EPSG:4326"}, result={"status": "ok", "reason_code": "ok", "analysis_crs": "EPSG:32648", "operator_rev": "sp1.0", "total_area_m2": 100.0})
        logs = log_store.list()
        assert len(logs) == 1 and logs[0]["op_id"] == op_id
    finally:
        db.close()
