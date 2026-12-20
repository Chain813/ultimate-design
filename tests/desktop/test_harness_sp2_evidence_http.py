"""HTTP end-to-end integration tests for /api/v1/harness-sp2: diagnosis, rules/RAG, material jump, survey map PNG, and backfill staleness."""
from __future__ import annotations

from hashlib import sha256
import json
from unittest.mock import patch

import duckdb
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from desktop.backend import materials_parser as mp, project_materials as pm
from desktop.backend.harness_r0 import scope as r0_scope
from desktop.backend.routers import harness_sp1 as sp1_api
from desktop.backend.routers import harness_sp2 as sp2_api
from src.core import runtime_adapter, spatial_engine_v2 as spatial


PID = "sp2_http_site"


@pytest.fixture
def sp2_client(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "sp2-test-token")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    reg = engine._ensure_registry()
    reg["projects"][PID] = {"project_id": PID}
    reg["active_project_id"] = PID
    engine._write_registry(reg)
    folder = engine._project_dir(PID)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)

    db = engine._get_connection(PID)
    db.execute("""
        CREATE TABLE boundary AS
            SELECT 1 AS id, 'scope' AS name, ST_MakeEnvelope(104.080, 30.665, 104.090, 30.675) AS geom;
        CREATE TABLE buildings AS
            SELECT 1 AS bldg_id, ST_MakeEnvelope(104.082, 30.671, 104.083, 30.672) AS geom;
        CREATE TABLE roads AS
            SELECT 1 AS road_id, '中心步行街' AS name, ST_GeomFromText('LINESTRING(104.081 30.670, 104.087 30.670)') AS geom;
        CREATE TABLE road_syntax_v2 AS
            SELECT 1 AS road_id, '中心步行街' AS name, 'user' AS data_source, 9.2 AS int_r800, 0.85 AS choice_norm, 5.0 AS connectivity,
                   ST_GeomFromText('LINESTRING(104.081 30.670, 104.087 30.670)') AS geom;
        CREATE TABLE gvi AS
            SELECT 1 AS point_id, 9.0 AS gvi, 38.0 AS svf, ST_GeomFromText('POINT(104.084 30.67002)') AS geom;
        CREATE TABLE fused_plots AS
            SELECT 1 AS plot_id, '核心更新地块' AS name, 71.0 AS mpi_score,
                   ST_MakeEnvelope(104.082, 30.669, 104.085, 30.671) AS geom;
        CREATE TABLE stage_bus(stage_code VARCHAR, key VARCHAR, payload_json VARCHAR);
    """)
    rev = db.execute("SELECT md5(md5(ST_AsWKB(geom))) FROM boundary").fetchone()[0]
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_boundary',?)", [json.dumps(dict(origin="explicit_import", count=1, revision=rev))])
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_roads',?)", [json.dumps(dict(origin="explicit_import", file="r.geojson", count=1))])
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_gvi',?)", [json.dumps(dict(origin="explicit_import", file="g.geojson", count=1))])

    # Seed one real local project-materials.duckdb entry for paragraph jump testing
    raw_doc = b"fake-pdf-bytes-for-sp2-test"
    digest_hex = sha256(raw_doc).hexdigest()
    mat_id = "1" * 32
    blocks = [
        mp.Block(number=1, text="第一章 总则：本片区属于历史风貌协调区。"),
        mp.Block(number=2, text="第二章 高度管控：核心地块建筑限高不得超过24米，拆除讨论占比不超过20%。"),
    ]
    item = pm.Material(
        id=mat_id,
        name="片区控规条件摘录.pdf",
        kind="pdf",
        size_bytes=len(raw_doc),
        sha256=digest_hex,
        parse_status="parsed",
        total_units=2,
        processed_units=2,
        text_units=2,
        image_units=0,
        failed_units=0,
        character_count=sum(len(b.text) for b in blocks),
        truncated=False,
    )
    with duckdb.connect(str(folder / pm.DB)) as mdb:
        mdb.execute("""CREATE TABLE materials(
            owner VARCHAR NOT NULL, id VARCHAR PRIMARY KEY, digest VARCHAR NOT NULL UNIQUE,
            metadata VARCHAR NOT NULL, blocks VARCHAR NOT NULL, original BLOB NOT NULL,
            created TIMESTAMPTZ NOT NULL DEFAULT current_timestamp)""")
        mdb.execute(
            "INSERT INTO materials(owner,id,digest,metadata,blocks,original) VALUES (?,?,?,?,?,?)",
            [PID, mat_id, digest_hex, item.model_dump_json(), pm._TEXT.dump_json(blocks).decode("utf-8"), raw_doc],
        )

    app = FastAPI()
    app.include_router(sp1_api.router)
    app.include_router(sp2_api.router)
    meta = {"project_id": PID, "project_version": engine.get_project_version(PID), "boundary_revision": rev, "material_id": mat_id}
    try:
        with TestClient(app, headers={"X-UD-Token": "sp2-test-token"}) as client:
            yield client, meta
    finally:
        db.close()


def test_sp2_diagnosis_survey_map_png_and_material_paragraph_jump(sp2_client):
    client, meta = sp2_client
    # 1. Quantitative S2 diagnosis
    diag = client.post("/api/v1/harness-sp2/diagnosis/run", json={
        "project_id": PID,
        "project_version": meta["project_version"],
        "boundary_revision": meta["boundary_revision"],
    })
    assert diag.status_code == 200, diag.text
    d = diag.json()
    assert d["status"] == "ok"
    assert d["metrics"]["priority_road_count"] == 1
    assert d["metrics"]["high_mpi_count"] == 1
    assert len(d["survey_items"]) == 2

    # 2. Export numbered field survey map PNG
    png_res = client.post("/api/v1/harness-sp2/evidence/survey-map", json={
        "project_id": PID,
        "project_version": meta["project_version"],
        "boundary_revision": meta["boundary_revision"],
        "survey_items": d["survey_items"],
        "format": "png",
    })
    assert png_res.status_code == 200
    assert png_res.headers["content-type"].startswith("image/png")
    assert png_res.content[:8] == b"\x89PNG\r\n\x1a\n"

    # 3. Search local project-materials.duckdb and jump to exact paragraph + offset!
    sr = client.post("/api/v1/harness-sp2/evidence/materials/search", json={"project_id": PID, "query": "限高"})
    assert sr.status_code == 200, sr.text
    hits = sr.json()["hits"]
    assert len(hits) == 1
    assert hits[0]["material_id"] == meta["material_id"]
    assert hits[0]["number"] == 2

    jump = client.get(
        f"/api/v1/harness-sp2/evidence/materials/{meta['material_id']}/jump",
        params={"project_id": PID, "block_number": 2, "start": 8, "end": 18},
    )
    assert jump.status_code == 200, jump.text
    j = jump.json()
    assert j["block"]["number"] == 2
    assert "24米" in j["block"]["text"]
    assert j["highlight"]["match"] == j["block"]["text"][8:18]

    # 4. Rules check integrates local project-materials.duckdb hit + YAML rules
    with patch("src.engines.rag_engine.retrieve_rag_context", return_value=[]):
        rc = client.post("/api/v1/harness-sp2/rules/check", json={
            "project_id": PID,
            "skill_id": "renewal_variants",
            "metrics": {"height_m": 26.0},
            "planning_conditions": {"max_height_m": 24.0},
            "rag_query": "限高",
        })
    assert rc.status_code == 200, rc.text
    rc_data = rc.json()
    assert rc_data["status"] == "blocked"
    assert any(c["origin_type"] == "project_material" and c["material_id"] == meta["material_id"] for c in rc_data["retrieved_clauses"])


def test_sp2_field_backfill_updates_anchor_and_marks_old_proposal_tree_nodes_stale(sp2_client):
    client, meta = sp2_client
    # 1. Create a working anchor and register a saved proposal in Proposal Tree
    anc = client.post("/api/v1/harness-sp1/anchors", json={
        "project_id": PID,
        "kind": "gate",
        "label": "西侧通道口",
        "geometry": {"type": "Point", "coordinates": [104.083, 30.670]},
        "boundary_revision": meta["boundary_revision"],
        "project_version": meta["project_version"],
    })
    assert anc.status_code == 200
    anchor_id = anc.json()["anchor_id"]

    reg = client.post("/api/v1/harness-sp1/tree/register", json={
        "project_id": PID,
        "skill_id": "renewal_variants",
        "run_ref": "run_old_1",
        "title": "旧版方案 V1",
        "snapshot_digest": "snap_digest_001",
        "boundary_revision": meta["boundary_revision"],
        "project_version": meta["project_version"],
        "origin": "human",
        "metrics": {"walk_distance_m": 150.0},
    })
    assert reg.status_code == 200
    node_id = reg.json()["node_id"]

    # Confirm node starts NOT stale
    before_tree = client.get("/api/v1/harness-sp1/tree", params={"project_id": PID}).json()["items"]
    assert before_tree[0]["stale"] is False

    # 2. Submit field survey backfill with photo SHA-256 + material citation link!
    bf = client.post("/api/v1/harness-sp2/evidence/backfill", json={
        "project_id": PID,
        "target_ref": anchor_id,
        "anchor_id": anchor_id,
        "verification_status": "field_verified",
        "access": "open",
        "open_conditions": "07:00-22:00",
        "photo_name": "gate_west_20261220.jpg",
        "photo_sha256": "a" * 64,
        "photo_size_bytes": 245120,
        "material_id": meta["material_id"],
        "material_block": 2,
        "notes": "现场拍照确认西侧通道白天开放，宽约3米。",
        "boundary_revision": meta["boundary_revision"],
        "project_version": meta["project_version"],
    })
    assert bf.status_code == 200, bf.text
    bf_data = bf.json()
    assert bf_data["anchor_updated"] is True
    assert bf_data["invalidated_count"] == 1
    assert node_id in bf_data["invalidated_tree_node_ids"]

    # 3. Verify anchor is now verified AND old proposal tree node is automatically stale!
    anc_after = client.get("/api/v1/harness-sp1/anchors", params={"project_id": PID}).json()["items"]
    assert anc_after[0]["properties"]["verified"] is True
    assert anc_after[0]["properties"]["access"] == "open"

    after_tree = client.get("/api/v1/harness-sp1/tree", params={"project_id": PID}).json()["items"]
    assert after_tree[0]["status"] == "stale_needs_recompute"
    assert after_tree[0]["stale"] is True
    assert after_tree[0]["payload"]["stale_reason"] == "FIELD_EVIDENCE_UPDATED"

    recs = client.get("/api/v1/harness-sp2/evidence/records", params={"project_id": PID}).json()
    assert recs["evidence_revision"] == 1
    assert len(recs["items"]) == 1
    assert recs["items"][0]["photo_name"] == "gate_west_20261220.jpg"
