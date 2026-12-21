"""Real-Schema create_app() End-to-End Integration Test for UltimateDESIGN Harness (SP1 -> SP2 -> SP3 -> SP4 -> SP5).

Unlike synthetic unit fixtures that invent custom `fused_plots` tables with fake `geom`/`mpi_score` columns,
this suite constructs a genuine project through `SpatialEngineV2.create_project()` + real DDL tables
(`boundary`, `plots`, `buildings`, `roads`, `road_syntax_v2`, `gvi`, `plot_massing_schemes`, `stage_bus`)
and calls the REAL `SpatialEngineV2.build_fused_plots_table()`, mounted on REAL `desktop.backend.main.create_app()`.

Verifies the complete cross-stage chain with zero Binder Errors, zero DuckDB ConnectionExceptions,
and provable workspace.duckdb immutability during read-only operations:
  - SP1: extract draft -> working anchor -> human spatial_ops -> proposal tree
  - SP2: real S2 quantitative diagnosis (plots + stage_bus 05/mpi_ranking + 04/spatial_syntax + GVI)
         + YAML/RAG rules check + field evidence backfill invalidating prior proposal tree
  - SP3: real S4 massing on real plots + plot_massing_schemes defaults + 2.5D white-model PNG + save Variant B
  - SP4: real Stage 11 diff/commit honoring Variant B + /^[留改拆](?:$|[（(])/ taxonomy + #/delivery/phasing jump URL
         + CGCS2000 3-deg & 6-deg (real EPSG:4496/4498/4499 + easting bounds) + GB 45438 AIGC metadata + CORS headers
  - SP5: real negotiation matrix + teacher course template runtime 403 enforcement
         + BOTH in-process HTTP MCP and subprocess stdio MCP while workspace.duckdb is held open RW!
"""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image
import pyogrio
import pytest

from desktop.backend import main as backend_main, materials_parser as mp, project_materials as pm
from desktop.backend.harness_r0 import scope as r0_scope
from desktop.backend.harness_s5.course_templates import build_default_course_template, export_course_template
from desktop.backend.harness_s6.compliance import GB45438_STANDARD, read_png_gb45438_metadata
from desktop.backend.harness_sp1.store import ProposalTreeStore
from src.core import runtime_adapter, spatial_engine_v2 as spatial

PID = "real_p0_e2e_site"
ROOT = Path(__file__).resolve().parents[2]
STAGE11_MODE_RE = re.compile(r"^[留改拆](?:$|[（(])")


def _assert_aigc_metadata(meta: dict, *, expected_label: str = "1") -> None:
    aigc = meta.get("AIGC") if isinstance(meta.get("AIGC"), dict) else meta
    assert aigc.get("Label") == expected_label, f"Expected AIGC Label={expected_label!r}, got {meta}"
    assert isinstance(aigc.get("ContentProducer"), str) and aigc["ContentProducer"].strip()
    assert isinstance(aigc.get("ProduceID"), str) and aigc["ProduceID"].strip()


def _logical_workspace_sha256(db) -> str:
    """Compute a deterministic SHA-256 over every main.* table schema and sorted row contents."""
    h = sha256()
    tables = [
        str(r[0])
        for r in db.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main' ORDER BY table_name"
        ).fetchall()
    ]
    for tbl in tables:
        cols = [
            (str(r[0]), "GEOMETRY" if "GEOMETRY" in str(r[1]).upper() else str(r[1]))
            for r in db.execute(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = 'main' AND table_name = ? ORDER BY ordinal_position",
                [tbl],
            ).fetchall()
        ]
        h.update(f"TABLE:{tbl}:{cols}\n".encode("utf-8"))
        select_exprs = [
            f"COALESCE(ST_AsWKB(\"{col}\")::VARCHAR, 'NULL')" if "GEOMETRY" in dtype.upper()
            else f"COALESCE(CAST(\"{col}\" AS VARCHAR), 'NULL')"
            for col, dtype in cols
        ]
        if select_exprs:
            rows = db.execute(f"SELECT {', '.join(select_exprs)} FROM main.\"{tbl}\"").fetchall()
            for row in sorted(tuple(str(v) for v in r) for r in rows):
                h.update((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))
    return h.hexdigest()


def _seed_real_schema_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Build a real SpatialEngineV2 project using real table DDLs and real build_fused_plots_table()."""
    monkeypatch.setenv("UD_SESSION_TOKEN", "test-token")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))

    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    engine.create_project(PID, name="成都真实架构联调片区", city="成都", clone_default=False)
    engine.switch_project(PID)

    monkeypatch.setattr(spatial, "_ENGINE_SINGLETON", engine)
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)

    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)

    # 1. Real boundary (Chengdu 104.08E, 30.67N — distinct from default demo boundary)
    db.execute("""
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (
            1, '成都更新联调红线', 960000.0,
            104.080, 30.665, 104.090, 30.675,
            ST_MakeEnvelope(104.080, 30.665, 104.090, 30.675)
        )
    """)

    # 2. Real plots table (geometry lives HERE, NOT in fused_plots!)
    db.execute("""
        INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (101, '核心商住更新地块', 11500.0, 104.0820, 30.6690, 104.0832, 30.6699,
             ST_MakeEnvelope(104.0820, 30.6690, 104.0832, 30.6699)),
            (102, '现状保留居住地块', 11500.0, 104.0850, 30.6690, 104.0862, 30.6699,
             ST_MakeEnvelope(104.0850, 30.6690, 104.0862, 30.6699))
    """)

    # 3. Real plot_massing_schemes (regulatory defaults live HERE!)
    db.execute("""
        INSERT INTO plot_massing_schemes(
            plot_id, landuse_code, landuse_label, renewal_mode,
            height_m, height_limit_m, podium_height_m, tower_coverage_ratio,
            target_far, target_bcr, target_green_ratio, setback_m, floor_height_m, notes, updated_at
        ) VALUES (
            101, 'RB', '商住混合', '改（现状方案）',
            21.0, 27.0, 7.2, 0.28,
            2.15, 0.34, 0.32, 7.0, 3.6, '来自控规条件库', 0.0
        )
    """)

    # 4. Real buildings (one historical lock on corner of plot 101 + one normal building)
    db.execute("""
        INSERT INTO buildings(
            bldg_id, floor, height_m, is_historical, prop_style, hist_name, hist_batch,
            footprint_m2, min_lon, min_lat, max_lon, max_lat, geom
        ) VALUES
            (1, 2.0, 8.0, TRUE, 'historical', '民国老茶馆', 'B1', 180.0,
             104.08295, 30.66968, 104.08312, 30.66985,
             ST_MakeEnvelope(104.08295, 30.66968, 104.08312, 30.66985)),
            (2, 4.0, 13.5, FALSE, 'normal', '旧办公楼', '', 420.0,
             104.08520, 30.66920, 104.08580, 30.66960,
             ST_MakeEnvelope(104.08520, 30.66920, 104.08580, 30.66960))
    """)

    # 5. Real roads + road_syntax_v2 (including an osm_context segment to test stage_bus 04/spatial_syntax)
    db.execute("""
        INSERT INTO roads(road_id, osm_id, name, fclass, level, road_type, length_m, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (1, 'osm_1', '高整合低绿主街', 'primary', 1, '主干路', 400.0,
             104.081, 30.670, 104.085, 30.670,
             ST_GeomFromText('LINESTRING(104.081 30.670, 104.085 30.670)')),
            (2, 'osm_2', '缺样点背街小巷', 'residential', 3, '支路', 400.0,
             104.081, 30.668, 104.085, 30.668,
             ST_GeomFromText('LINESTRING(104.081 30.668, 104.085 30.668)'))
    """)
    db.execute("""
        CREATE TABLE road_syntax_v2 AS
        SELECT 1 AS road_id, 1 AS source_road_id, 'osm_1' AS osm_id, '高整合低绿主街' AS name, 'primary' AS fclass,
               8.2 AS int_r400, 9.6 AS int_r800, 1.45 AS int_rn, 0.89 AS choice_norm, 6.0 AS connectivity, 4 AS degree,
               'user' AS data_source,
               104.081 AS min_lon, 30.670 AS min_lat, 104.085 AS max_lon, 30.670 AS max_lat,
               ST_GeomFromText('LINESTRING(104.081 30.670, 104.085 30.670)') AS geom
        UNION ALL
        SELECT 2 AS road_id, 2 AS source_road_id, 'osm_2' AS osm_id, '缺样点背街小巷' AS name, 'residential' AS fclass,
               5.4 AS int_r400, 6.5 AS int_r800, 1.05 AS int_rn, 0.45 AS choice_norm, 3.0 AS connectivity, 2 AS degree,
               'user' AS data_source,
               104.081 AS min_lon, 30.668 AS min_lat, 104.085 AS max_lon, 30.668 AS max_lat,
               ST_GeomFromText('LINESTRING(104.081 30.668, 104.085 30.668)') AS geom
        UNION ALL
        SELECT 3 AS road_id, 3 AS source_road_id, 'osm_ctx_3' AS osm_id, 'OSM联通支街' AS name, 'secondary' AS fclass,
               7.0 AS int_r400, 8.1 AS int_r800, 1.28 AS int_rn, 0.72 AS choice_norm, 5.0 AS connectivity, 3 AS degree,
               'osm_context' AS data_source,
               104.081 AS min_lon, 30.672 AS min_lat, 104.085 AS max_lon, 30.672 AS max_lat,
               ST_GeomFromText('LINESTRING(104.081 30.672, 104.085 30.672)') AS geom
    """)

    # 6. Real gvi sample points (road 1 low GVI 8.2%, road 3 high GVI 29.0%, road 2 intentionally unmeasured!)
    db.execute("""
        INSERT INTO gvi(point_id, gvi, svf, enclosure, clutter, bvi, lon, lat, geom)
        VALUES
            (1, 8.2, 40.0, 22.0, 8.0, 18.0, 104.083, 30.67002, ST_GeomFromText('POINT(104.083 30.67002)')),
            (2, 29.0, 26.0, 30.0, 5.0, 14.0, 104.083, 30.67202, ST_GeomFromText('POINT(104.083 30.67202)'))
    """)

    # 7. Call REAL build_fused_plots_table() — produces scalar fused_plots WITHOUT geom/mpi_score/height_limit_m!
    fused = engine.build_fused_plots_table(PID)
    assert len(fused) == 2
    fused_cols = {
        str(r[0]) for r in db.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'fused_plots'"
        ).fetchall()
    }
    assert "geom" not in fused_cols, "Real build_fused_plots_table() produces scalar fused_plots without geom"
    assert "mpi_score" not in fused_cols, "Real build_fused_plots_table() does not store mpi_score"

    # 8. Real stage_bus entries: 00/layer_source_*, 04/spatial_syntax, 03/spatial_syntax, 05/mpi_ranking, 11/phasing_payload
    rev = db.execute("SELECT md5(md5(ST_AsWKB(geom))) FROM boundary").fetchone()[0]
    stage_bus_rows = [
        ("00", "layer_source_boundary", {"origin": "explicit_import", "count": 1, "revision": rev}),
        ("00", "layer_source_roads", {"origin": "explicit_import", "file": "roads.geojson", "count": 2}),
        ("00", "layer_source_gvi", {"origin": "explicit_import", "file": "gvi.geojson", "count": 2}),
        ("04", "spatial_syntax", {"include_osm_context": True, "total_segments": 3}),
        ("03", "spatial_syntax", {"include_osm_context": True, "total_segments": 3}),
        # Only plot 101 has a computed MPI score; plot 102 is omitted/uncomputed -> must stay None!
        ("05", "mpi_ranking", [{"plot_id": 101, "name": "核心商住更新地块", "mpi_score": 78.4, "rank": 1}]),
        ("11", "phasing_payload", {
            "project_id": PID,
            "plots": [{"plot_id": "102", "name": "现状保留居住地块", "renewal_mode": "留（人工保留现状）", "phase": "远期"}],
        }),
    ]
    for sc, key, payload in stage_bus_rows:
        db.execute(
            "INSERT OR REPLACE INTO stage_bus(stage_code, key, payload_json, updated_at) VALUES (?, ?, ?, 0.0)",
            [sc, key, json.dumps(payload, ensure_ascii=False)],
        )

    # 9. Seed local project-materials.duckdb for RAG + MCP tests (ai_status="disconnected" private document)
    raw_doc = b"PRIVATE-LOCAL-PDF-BYTES-DO-NOT-LEAK"
    doc_sha = sha256(raw_doc).hexdigest()
    mat_id = "4" * 32
    blocks = [mp.Block(number=1, text="片区控规导则：核心商住更新地块建筑限高不得超过27米，鼓励底层公共开放。")]
    mat_item = pm.Material(
        id=mat_id,
        name="片区控规导则.pdf",
        kind="pdf",
        size_bytes=len(raw_doc),
        sha256=doc_sha,
        parse_status="parsed",
        total_units=1,
        processed_units=1,
        text_units=1,
        image_units=0,
        failed_units=0,
        character_count=len(blocks[0].text),
        truncated=False,
    )
    import duckdb
    with duckdb.connect(str(folder / pm.DB)) as mdb:
        mdb.execute(
            "CREATE TABLE materials(owner VARCHAR NOT NULL, id VARCHAR PRIMARY KEY, digest VARCHAR NOT NULL UNIQUE, "
            "metadata VARCHAR NOT NULL, blocks VARCHAR NOT NULL, original BLOB NOT NULL, "
            "created TIMESTAMPTZ NOT NULL DEFAULT current_timestamp)"
        )
        mdb.execute(
            "INSERT INTO materials(owner, id, digest, metadata, blocks, original) VALUES (?, ?, ?, ?, ?, ?)",
            [PID, mat_id, doc_sha, mat_item.model_dump_json(), pm._TEXT.dump_json(blocks).decode("utf-8"), raw_doc],
        )

    engine.get_project_viewport(PID)
    db.execute("CHECKPOINT")
    ws_logical_before = _logical_workspace_sha256(db)
    ws_path = folder / "workspace.duckdb"
    # Close briefly to leave a clean checkpointed file, then reopen RW to mirror running Desktop sidecar!
    engine._connections.pop(PID).close()
    engine._get_connection(PID)

    return engine, folder, ws_path, ws_logical_before, rev, mat_id


def test_real_schema_create_app_full_sp1_to_sp5_e2e(tmp_path, monkeypatch):
    engine, folder, ws_path, ws_logical_before, rev, mat_id = _seed_real_schema_project(tmp_path, monkeypatch)
    app = backend_main.create_app()
    headers = {"X-UD-Token": "test-token", "Origin": "http://127.0.0.1:5173"}

    try:
        with TestClient(app, headers=headers) as client:
            ver = engine.get_project_version(PID)

            # ── SP1: Real-project draft extract + working anchor + human spatial_ops ──
            draft_res = client.post("/api/v1/harness-sp1/draft/extract", json={
                "project_id": PID,
                "project_version": ver,
                "boundary_revision": rev,
            })
            assert draft_res.status_code == 200, draft_res.text
            draft = draft_res.json()
            assert draft["status"] == "ok"
            assert len(draft["r0_draft"]["buildings"]) == 2
            assert all(b["verified"] is False for b in draft["r0_draft"]["buildings"])

            anc_res = client.post("/api/v1/harness-sp1/anchors", json={
                "project_id": PID,
                "kind": "gate",
                "label": "北侧共享入口",
                "geometry": {"type": "Point", "coordinates": [104.0826, 30.6699]},
                "properties": {"origin": "human", "access": "open", "verified": False},
                "boundary_revision": rev,
                "project_version": ver,
            })
            assert anc_res.status_code == 200, anc_res.text
            anchor_id = anc_res.json()["items"][0]["anchor_id"]

            op_res = client.post("/api/v1/harness-sp1/spatial-ops/run", json={
                "project_id": PID,
                "op": "measure",
                "triggered_by": "human",
                "params": {"geometries": [{"type": "Feature", "geometry": draft["boundary"], "properties": {"feature_ref": "boundary_1"}}]},
            })
            assert op_res.status_code == 200 and op_res.json()["status"] == "ok"
            assert op_res.json()["total_area_m2"] > 100_000

            # ── SP2: Real S2 quantitative diagnosis (real fused_plots without geom + stage_bus 05/mpi_ranking + 04/spatial_syntax) ──
            diag_res = client.post("/api/v1/harness-sp2/diagnosis/run", json={
                "project_id": PID,
                "project_version": ver,
                "boundary_revision": rev,
                "buffer_m": 0.0,
                "top_pct": 40.0,
                "low_gvi_pct": 15.0,
            })
            assert diag_res.status_code == 200, diag_res.text
            diag = diag_res.json()
            assert diag["status"] == "ok"
            # Road 3 is `osm_context` -> MUST be recognized as measured because stage_bus 04/spatial_syntax has include_osm_context=True!
            roads_by_label = {r["label"]: r for r in diag["roads"]}
            assert roads_by_label["高整合低绿主街"]["priority"] is True
            assert roads_by_label["缺样点背街小巷"]["gvi_pct"] is None
            assert roads_by_label["OSM联通支街"]["r800"] == 8.1
            # Plots come from real `plots` geom joined with `stage_bus` 05/mpi_ranking (NO Binder Error on scalar fused_plots!)
            assert diag["metrics"]["plot_count"] == 2
            assert diag["metrics"]["mpi_measured_count"] == 1
            assert diag["metrics"]["mpi_uncomputed_count"] == 1
            assert diag["metrics"]["mean_mpi_score"] == 78.4
            plots_by_id = {p["plot_id"]: p for p in diag["plot_diagnostics"]}
            assert plots_by_id["101"]["mpi_score"] == 78.4
            assert plots_by_id["102"]["mpi_score"] is None

            # Real YAML rules + RAG (both local project material & national planning KB)
            rules_res = client.post("/api/v1/harness-sp2/rules/check", json={
                "project_id": PID,
                "skill_id": "massing_study",
                "metrics": {"far": 1.9, "height_m": 28.5, "building_density_pct": 30.0, "green_ratio_pct": 35.0},
                "planning_conditions": {"max_far": 2.15, "max_height_m": 27.0, "max_density_pct": 34.0, "min_green_ratio_pct": 30.0},
                "rag_query": "建筑限高 27米",
                "top_k": 5,
            })
            assert rules_res.status_code == 200, rules_res.text
            rules_data = rules_res.json()
            assert rules_data["status"] == "blocked"
            assert any(c.get("material_id") == mat_id for c in rules_data["retrieved_clauses"])

            # Verify 100% logical workspace immutability after SP1/SP2, then snapshot raw workspace.duckdb
            # byte SHA-256 so we prove 0-byte change across SP3 (S4) + SP4 (exports) + SP5 (in-process & stdio MCP)!
            assert _logical_workspace_sha256(engine._get_connection(PID)) == ws_logical_before
            engine._connections.pop(PID).close()
            ws_raw_sha_post_sp2 = sha256(ws_path.read_bytes()).hexdigest()
            engine._get_connection(PID)

            # ── SP3: Real S4 massing on real plots + plot_massing_schemes defaults + white model + save Variant B ──
            parcels_res = client.get("/api/v1/harness-s4/parcels", params={"project_id": PID})
            assert parcels_res.status_code == 200, parcels_res.text
            pdata = parcels_res.json()
            p101 = next(p for p in pdata["parcels"] if p["parcel_ref"] == "plot_101")
            # Regulatory defaults MUST come from real `plot_massing_schemes`!
            assert p101["defaults"]["max_height_m"] == 27.0
            assert p101["defaults"]["min_setback_m"] == 7.0
            assert p101["defaults"]["max_far"] == 2.15
            assert p101["defaults"]["max_density_pct"] == 34.0
            assert pdata["protected_lock_count"] >= 1

            with patch("src.engines.rag_engine.retrieve_rag_context", return_value=[(0.9, "GB 50180 控规条款", "GB 50180-2018")]):
                ev_res = client.post("/api/v1/harness-s4/evaluate", json={
                    "project_id": PID,
                    "parcel_ref": "plot_101",
                    "conditions": {
                        "max_far": 2.15,
                        "max_density_pct": 34.0,
                        "min_green_ratio_pct": 30.0,
                        "max_height_m": 27.0,
                        "min_setback_m": 7.0,
                    },
                    "variant_a": {
                        "layout_type": "courtyard", "orientation_deg": 0, "setback_m": 7.0,
                        "podium_floors": 0, "main_floors": 4, "stepped_high_floors": 5,
                        "floor_height_m": 3.6, "coverage_target_pct": 28.0, "green_open_ratio_pct": 36.0,
                    },
                    "variant_b": {
                        "layout_type": "point_towers", "orientation_deg": 15, "setback_m": 7.5,
                        "podium_floors": 1, "main_floors": 5, "stepped_high_floors": 6,
                        "floor_height_m": 3.6, "coverage_target_pct": 26.0, "green_open_ratio_pct": 40.0,
                    },
                    "auto_repair": True,
                    "max_repair_rounds": 2,
                })
            assert ev_res.status_code == 200, ev_res.text
            comp = ev_res.json()
            assert comp["variant_a"]["status"] == "ok" and comp["variant_b"]["status"] == "ok"
            assert comp["variant_b"]["metrics"]["demolition_ratio_pct"] is None

            wm_res = client.post("/api/v1/harness-s4/white-model-preview", json={
                "project_id": PID,
                "parcel_ref": "plot_101",
                "massing_fc": comp["variant_b"]["features"],
                "mode": "white_model",
                "view_preset": "birdseye_sw",
                "width": 640,
                "height": 420,
            })
            assert wm_res.status_code == 200, wm_res.text
            assert wm_res.headers["content-type"].startswith("image/png")
            assert wm_res.content[:8] == b"\x89PNG\r\n\x1a\n" and len(wm_res.content) > 4000

            # Register an earlier tree node, then run SP2 field backfill -> verify staleness cascade!
            old_node = ProposalTreeStore(folder, PID).register_node(
                skill_id="renewal_variants", run_ref="old_r0_1", title="补调研前旧方案", snapshot_digest="e" * 32,
            )
            bf_res = client.post("/api/v1/harness-sp2/evidence/backfill", json={
                "project_id": PID,
                "target_ref": "plot_101",
                "verification_status": "field_verified",
                "notes": "现场核验完成，补充历史茶馆退线实测。",
                "boundary_revision": rev,
                "project_version": ver,
            })
            assert bf_res.status_code == 200, bf_res.text
            assert old_node["node_id"] in bf_res.json()["invalidated_tree_node_ids"]

            # Save Variant B as the chosen S4 massing study!
            save_res = client.post("/api/v1/harness-s4/save", json={
                "project_id": PID,
                "parcel_ref": "plot_101",
                "parcel_name": "核心商住更新地块",
                "origin": "human",
                "selected_variant": "B",
                "boundary_revision": rev,
                "project_version": ver,
                "conditions": comp["conditions"],
                "comparison": comp,
                "register_tree": True,
            })
            assert save_res.status_code == 200, save_res.text

            # ── Verify workspace.duckdb is STILL 100% UNCHANGED before Stage 11 explicit commit! ──
            # (Checkpoint/close/reopen check is deferred until after SP5 read-only MCP tests too,
            # so first test all read-only SP4 exports & SP5 MCP while workspace.duckdb is held open RW!)

            # ── SP4 (Read-Only Exports): CGCS2000 3-deg & 6-deg + GB 45438 AIGC + CORS headers ──
            board_res = client.post("/api/v1/harness-s6/cartography/export", json={
                "project_id": PID,
                "title": "真实工程方案 B 专题板",
                "panels": [
                    {"title": "地块边界", "features": {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"kind": "boundary"}, "geometry": p101["geometry"]}]}},
                    {"title": "方案 B 体块", "features": comp["variant_b"]["features"]},
                ],
                "format": "png",
                "width_px": 900,
                "height_px": 500,
                "dpi": 120,
                "origin": "ai",
            })
            assert board_res.status_code == 200, board_res.text
            assert board_res.headers.get("x-ud-gb45438-standard") == GB45438_STANDARD
            expose_hdr = board_res.headers.get("access-control-expose-headers", "").lower()
            assert "x-ud-gb45438-standard" in expose_hdr, f"Missing CORS expose header: {dict(board_res.headers)}"
            png_meta = read_png_gb45438_metadata(board_res.content)
            assert png_meta is not None and png_meta["ai_generated"] is True
            _assert_aigc_metadata(png_meta, expected_label="1")
            with Image.open(BytesIO(board_res.content)) as img:
                assert "AIGC" in (img.info or {})

            # CGCS2000 3-deg export (binary GPKG download, return_receipt_only=False)
            vec3_res = client.post("/api/v1/harness-s6/vector/export", json={
                "project_id": PID,
                "features": comp["variant_b"]["features"],
                "format": "gpkg",
                "crs_mode": "cgcs2000_3deg",
                "origin": "human",
                "return_receipt_only": False,
            })
            assert vec3_res.status_code == 200, vec3_res.text
            assert vec3_res.headers.get("x-ud-target-crs") == "EPSG:4544"
            assert vec3_res.headers.get("x-ud-roundtrip-passed") == "true"
            assert "x-ud-target-crs" in vec3_res.headers.get("access-control-expose-headers", "").lower()

            # CGCS2000 3-deg DXF bundle export (GB/T 5-layer AC1021 UTF-8 + real .prj ZIP!)
            dxf_res = client.post("/api/v1/harness-s6/vector/export", json={
                "project_id": PID,
                "features": comp["variant_b"]["features"],
                "format": "dxf",
                "crs_mode": "cgcs2000_3deg",
                "origin": "human",
                "return_receipt_only": False,
            })
            assert dxf_res.status_code == 200, dxf_res.text
            assert dxf_res.headers.get("x-ud-target-crs") == "EPSG:4544"
            assert dxf_res.headers.get("content-type", "").startswith("application/zip")
            import zipfile
            with zipfile.ZipFile(BytesIO(dxf_res.content)) as zf:
                znames = set(zf.namelist())
                assert any(n.endswith(".dxf") for n in znames) and any(n.endswith(".prj") for n in znames)
                assert "LICENSE_AND_PROVENANCE.json" in znames

            # CGCS2000 6-deg export (real Chengdu EPSG:4496 + real easting check!)
            vec6_res = client.post("/api/v1/harness-s6/vector/export", json={
                "project_id": PID,
                "features": comp["variant_b"]["features"],
                "format": "gpkg",
                "crs_mode": "cgcs2000_6deg",
                "origin": "human",
                "return_receipt_only": False,
            })
            assert vec6_res.status_code == 200, vec6_res.text
            assert vec6_res.headers.get("x-ud-target-crs") == "EPSG:4496"
            with tempfile.TemporaryDirectory(prefix="p0_e2e_6deg_") as td:
                gpkg6 = Path(td) / "out_6deg.gpkg"
                gpkg6.write_bytes(vec6_res.content)
                gdf6 = pyogrio.read_dataframe(str(gpkg6))
                cx6 = float(gdf6.geometry.union_all().centroid.x)
                assert 18_200_000 < cx6 < 18_800_000, f"Chengdu 6-deg easting out of bounds: {cx6}"

            # ── SP5: Real negotiation + course template policy enforcement 403 + in-process & stdio MCP under live RW lock! ──
            dem_res = client.post("/api/v1/harness-s5/demands", json={
                "project_id": PID,
                "stakeholder_group": "resident",
                "stakeholder_label": "片区居民代表",
                "target_stable_uid": anchor_id,
                "priority": "must",
                "intent": "open_access",
                "summary": "北侧入口需保持步行开放。",
            })
            assert dem_res.status_code == 200, dem_res.text
            neg_res = client.post("/api/v1/harness-s5/negotiation/evaluate", json={
                "project_id": PID,
                "title": "真实联调协商轮次",
                "variant_a_actions": [{"action_ref": "a_1", "target_stable_uid": anchor_id, "op": "close_gate"}],
                "variant_b_actions": [{"action_ref": "b_1", "target_stable_uid": anchor_id, "op": "open_gate"}],
                "save_round": True,
                "register_tree": True,
            })
            assert neg_res.status_code == 200, neg_res.text
            assert neg_res.json()["variant_a"]["status"] == "blocked"
            assert neg_res.json()["variant_b"]["summary"]["satisfaction_rate_pct"] == 100.0

            # Course template runtime policy enforcement: manual_only MUST block remote AI endpoints with 403!
            strict_tpl = build_default_course_template("2026 严格手工课程")
            strict_tpl["allowed_ai_modes"] = ["manual_only"]
            imp_res = client.post("/api/v1/harness-s5/course-template/import", json={
                "project_id": PID,
                "format": "yaml",
                "content": export_course_template(strict_tpl, fmt="yaml"),
            })
            assert imp_res.status_code == 200, imp_res.text

            blocked_v5 = client.post("/api/v1/harness-s6/narrative/verify", json={
                "project_id": PID,
                "template_text": "容积率 {{far_b}}。",
                "metric_receipt": {"far_b": comp["variant_b"]["metrics"]["far"]},
                "use_deepseek_draft": True,
                "allow_remote_summary": True,
                "public_data_confirmed": True,
            })
            assert blocked_v5.status_code == 403, f"Expected 403 COURSE_POLICY_VIOLATION, got {blocked_v5.status_code}: {blocked_v5.text}"

            blocked_s4_ai = client.post("/api/v1/harness-s4/propose-ai", json={
                "project_id": PID,
                "parcel_ref": "plot_101",
                "conditions": comp["conditions"],
                "design_goal": "测试课程策略拦截",
                "allow_remote_summary": True,
                "public_data_confirmed": True,
            })
            assert blocked_s4_ai.status_code == 403, f"Expected 403 COURSE_POLICY_VIOLATION, got {blocked_s4_ai.status_code}: {blocked_s4_ai.text}"

            # In-process HTTP MCP while SpatialEngineV2 holds workspace.duckdb open RW (ZERO DuckDB ConnectionException!)
            assert PID in engine._connections, "workspace.duckdb must be held open RW during MCP check"
            for tool_name, extra_args in [
                ("get_authorized_project_meta", {}),
                ("get_diagnosis_summary", {}),
                ("get_adopted_proposals", {}),
                ("search_project_materials_summary", {"query": "27米", "include_excerpts": True}),
            ]:
                mcp_ok = client.post("/api/v1/harness-s5/mcp/rpc", json={
                    "project_id": PID,
                    "rpc": {
                        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": tool_name, "arguments": {"project_id": PID, **extra_args}},
                    },
                })
                assert mcp_ok.status_code == 200, mcp_ok.text
                body = mcp_ok.json()
                assert "error" not in body, f"In-process MCP {tool_name} failed under live RW connection: {body}"
                sc = body["result"]["structuredContent"]
                if tool_name == "get_authorized_project_meta":
                    assert sc.get("workspace_source") == "engine_cursor"
                if tool_name == "get_diagnosis_summary":
                    assert sc["plot_count"] == 2
                    assert sc["mpi_measured_count"] == 1
                    assert sc["mean_mpi_score"] == 78.4
                if tool_name == "search_project_materials_summary":
                    assert sc["hit_count"] == 1
                    assert sc["hits"][0]["excerpt"] is None and sc["hits"][0]["excerpt_redacted"] is True
                    assert "PRIVATE-LOCAL-PDF-BYTES" not in json.dumps(body)

            mcp_write_deny = client.post("/api/v1/harness-s5/mcp/rpc", json={
                "project_id": PID,
                "rpc": {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "execute_sql", "arguments": {"sql": "DROP TABLE plots"}}},
            })
            assert mcp_write_deny.status_code == 200 and mcp_write_deny.json()["error"]["code"] == -32601

            # Subprocess stdio MCP while SpatialEngineV2 STILL holds workspace.duckdb open RW!
            rpc_batch = "\n".join(json.dumps(r) for r in [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_authorized_project_meta", "arguments": {"project_id": PID}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_diagnosis_summary", "arguments": {"project_id": PID}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "execute_sql", "arguments": {"sql": "DELETE FROM plots"}}},
            ]) + "\n"
            proc = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "harness_mcp_readonly.py"), "--project-dir", str(folder), "--project-id", PID],
                input=rpc_batch,
                text=True,
                capture_output=True,
                timeout=30,
                check=True,
            )
            stdio_replies = {r["id"]: r for r in (json.loads(line) for line in proc.stdout.strip().splitlines())}
            assert "error" not in stdio_replies[1], f"stdio MCP meta failed under RW lock: {stdio_replies[1]}"
            assert "error" not in stdio_replies[2], f"stdio MCP diag failed under RW lock: {stdio_replies[2]}"
            stdio_diag = stdio_replies[2]["result"]["structuredContent"]
            # Under Windows exclusive DuckDB file lock, stdio MCP gracefully degrades (temp_snapshot_ro / parquet_cache_ro / locked_by_active_writer) with exit 0!
            assert stdio_diag["status"] in ("ok", "insufficient_data")
            if stdio_diag["status"] == "ok":
                assert stdio_diag["mean_mpi_score"] in (78.4, None)
            else:
                assert stdio_diag.get("reason_code") == "WORKSPACE_LOCKED_BY_ACTIVE_WRITER"
                assert stdio_diag.get("mean_mpi_score") is None
            assert stdio_replies[3]["error"]["code"] == -32601

            # Confirm BOTH 100% logical workspace SHA-256 immutability (SP1..SP5) AND 0-byte raw file SHA-256
            # immutability across SP3 (S4) + SP4 (exports) + SP5 (negotiation + in-process & stdio MCP)!
            assert _logical_workspace_sha256(engine._get_connection(PID)) == ws_logical_before
            engine._connections.pop(PID).close()
            assert sha256(ws_path.read_bytes()).hexdigest() == ws_raw_sha_post_sp2
            engine._get_connection(PID)

            # ── SP4 (Explicit Stage 11 Sync): Honors saved Variant B + /^[留改拆]/ taxonomy + #/delivery/phasing jump URL ──
            diff_res = client.get("/api/v1/harness-s6/stage11/diff", params={"project_id": PID})
            assert diff_res.status_code == 200, diff_res.text
            diff = diff_res.json()
            assert diff["stage11_url"] == "#/delivery/phasing"
            row_101 = next(r for r in diff["rows"] if r["plot_id"] == "101")
            sug_101 = row_101["harness_suggestion"]
            assert sug_101 is not None
            # Must reflect saved Variant B (point_towers), NOT hardcoded Variant A (courtyard)!
            assert "point_towers" in sug_101["macro_role"], f"Stage 11 ignored selected Variant B: {sug_101}"
            assert STAGE11_MODE_RE.match(sug_101["renewal_mode"]), f"Stage 11 renewal_mode breaks donut chart regex: {sug_101['renewal_mode']}"
            assert row_101["stage11_jump_url"] == "#/delivery/phasing?highlight_plot=101"

            commit_res = client.post("/api/v1/harness-s6/stage11/commit", json={
                "project_id": PID,
                "revision": diff["revision"],
                "target_plot_id": diff["target_plot_id"],
                "accepted_edits": [{
                    "plot_id": "101",
                    "name": row_101["name"],
                    "renewal_mode": sug_101["renewal_mode"],
                    "phase": sug_101["phase"],
                    "macro_role": sug_101["macro_role"],
                }],
                "human_reviewed": True,
                "preserve_unselected_manual": True,
                "confirm_write_stage11": True,
            })
            assert commit_res.status_code == 200, commit_res.text
            assert commit_res.json()["stage11_jump_url"] == "#/delivery/phasing?highlight_plot=101"

            after_diff = client.get("/api/v1/harness-s6/stage11/diff", params={"project_id": PID}).json()
            by_pid = {r["plot_id"]: r["ledger_current"] for r in after_diff["rows"]}
            assert by_pid["101"]["renewal_mode"] == sug_101["renewal_mode"]
            assert by_pid["102"]["renewal_mode"] == "留（人工保留现状）"
    finally:
        c = engine._connections.pop(PID, None)
        if c is not None:
            c.close()
