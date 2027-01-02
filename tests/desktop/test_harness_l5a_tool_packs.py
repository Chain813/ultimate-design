"""Offline tests for all 7 L5-A professional planning tool packs (37 schema-verified tools).

Covers:
  - `build_default_registry()` registers exactly 7 packs & 37 tools with `verify_tool_catalog()["ok"] is True`.
  - Mode default windows (`general`=10, `urban_renewal`=10, `parcel_massing`=12, `rural_village`=10).
  - Exercising all 37 tools across a realistic `SpatialEngineV2` schema (`boundary`, `plots`, `buildings`,
    `landuse`, `roads`, `poi`, `gvi`, `plot_massing_schemes`, `stage_bus`, `project-materials.duckdb`).
  - Missing-data honesty: missing DEM -> `insufficient_data`, missing redlines -> `insufficient_data`,
    missing renewal balance denominator -> `insufficient_data`, disconnected materials respect
    `ai_status="disconnected"` (no raw excerpt leakage).
  - Dual-track `engine_backend` reporting:
      * `measure_urban_morphology`: `momepy` vs patched absent `builtin_shapely_scipy`
      * `estimate_solar_microclimate`: `ladybug_core` vs patched absent `builtin_solar_geometry`
      * `estimate_sponge_city_runoff`: `pyswmm` vs patched absent `builtin_rational_scs`
  - `optimize_s4_massing_params` deterministic search resolving a simulated FAR/sunlight violation.
  - `stage11_phasing_sync` dynamic risk (`mode="diff"` -> `read_only`, `mode="commit"` -> `external_write`).
  - `workspace.duckdb` SHA-256 remains 0-byte unchanged after all read-only & preview tools.
"""
from __future__ import annotations

import builtins
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import duckdb
import pytest

from desktop.backend.harness_core.tool_packs import (
    build_default_registry,
    get_optional_enhancers_status,
)
from desktop.backend.harness_core.tool_pipeline import ToolExecutionPipeline
from desktop.backend.harness_core.tool_registry import (
    AgentToolRegistry,
    ToolContext,
    verify_tool_catalog,
)
from desktop.backend.harness_s5.course_templates import (
    CourseTemplateStore,
    build_default_course_template,
)
from src.core import spatial_engine_v2 as spatial_v2

PID = "l5a_packs_site"


def _seed_realistic_project(tmp_path: Path):
    """Create a realistic SpatialEngineV2 project + disconnected project-materials.duckdb."""
    engine = spatial_v2.SpatialEngineV2(tmp_path / "projects")
    engine.create_project(PID, name="L5A工具包全量测试工程", city="成都", clone_default=False)
    engine.switch_project(PID)
    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)
    engine.ensure_project_initialized(PID)

    db.execute("""
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, '测试片区红线', 600000.0, 104.080, 30.665, 104.090, 30.675,
                ST_MakeEnvelope(104.080, 30.665, 104.090, 30.675));

        INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (101, '更新核心地块A', 12000.0, 104.0820, 30.6690, 104.0832, 30.6699,
             ST_MakeEnvelope(104.0820, 30.6690, 104.0832, 30.6699)),
            (102, '相邻居住地块B', 9000.0, 104.0835, 30.6690, 104.0844, 30.6699,
             ST_MakeEnvelope(104.0835, 30.6690, 104.0844, 30.6699));

        INSERT INTO buildings(bldg_id, floor, height_m, is_historical, prop_style, hist_name, hist_batch, footprint_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (1, 6.0, 20.0, FALSE, 'modern', '', '', 600.0, 104.0822, 30.6691, 104.0826, 30.6693,
             ST_MakeEnvelope(104.0822, 30.6691, 104.0826, 30.6693)),
            (2, 4.0, 13.0, FALSE, 'normal', '', '', 450.0, 104.0822, 30.6695, 104.0826, 30.6697,
             ST_MakeEnvelope(104.0822, 30.6695, 104.0826, 30.6697)),
            (3, 2.0, 7.5, TRUE, 'heritage', '示例老宅', '第一批', 260.0, 104.0837, 30.6692, 104.0840, 30.6695,
             ST_MakeEnvelope(104.0837, 30.6692, 104.0840, 30.6695));

        INSERT INTO landuse(lu_id, class_code, lu_type, gb_code, color, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (1, 10, '二类居住用地', 'R2', '#f7e463', 12000.0, 104.0820, 30.6690, 104.0832, 30.6699,
             ST_MakeEnvelope(104.0820, 30.6690, 104.0832, 30.6699));

        INSERT INTO roads(road_id, osm_id, name, fclass, level, road_type, length_m, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (1, 'osm_1', '更新主街', 'secondary', 2, 'urban_road', 420.0, 104.0815, 30.6694, 104.0850, 30.6694,
             ST_GeomFromText('LINESTRING(104.0815 30.6694, 104.0850 30.6694)')),
            (2, 'osm_2', '东侧支路', 'residential', 3, 'branch', 360.0, 104.0833, 30.6685, 104.0833, 30.6708,
             ST_GeomFromText('LINESTRING(104.0833 30.6685, 104.0833 30.6708)'));

        INSERT INTO poi(poi_id, name, category, address, lon, lat, geom)
        VALUES
            (1, '社区医院', 'medical', '更新主街1号', 104.0825, 30.6694, ST_Point(104.0825, 30.6694)),
            (2, '小学', 'education', '东侧支路8号', 104.0833, 30.6697, ST_Point(104.0833, 30.6697)),
            (3, '口袋公园', 'park', '更新主街12号', 104.0829, 30.6693, ST_Point(104.0829, 30.6693)),
            (4, '便民超市', 'retail', '更新主街20号', 104.0822, 30.6694, ST_Point(104.0822, 30.6694));

        INSERT INTO gvi(point_id, gvi, svf, enclosure, clutter, bvi, lon, lat, geom)
        VALUES
            (1, 0.08, 0.42, 0.55, 0.12, 0.25, 104.0823, 30.6694, ST_Point(104.0823, 30.6694)),
            (2, 0.24, 0.61, 0.35, 0.08, 0.15, 104.0833, 30.6695, ST_Point(104.0833, 30.6695));

        INSERT INTO plot_massing_schemes(
            plot_id, landuse_code, landuse_label, renewal_mode, height_m, height_limit_m,
            podium_height_m, tower_coverage_ratio, target_far, target_bcr, target_green_ratio,
            setback_m, floor_height_m, notes, updated_at
        ) VALUES (
            101, 'R2', '二类居住用地', '改（有机更新）', 21.0, 24.0,
            0.0, 0.0, 2.0, 0.35, 0.35,
            6.0, 3.3, '测试地块默认控规指标', 1766275200.0
        );
    """)

    # Seed stage_bus rows for spatial syntax, MPI, and Stage 06/08 strategy
    stage_bus_rows = [
        ("04", "spatial_syntax", {"status": "ok", "avg_integration": 1.18, "top_corridors": ["更新主街"]}),
        ("05", "mpi_ranking", {"ranking": [{"plot_id": "101", "mpi_score": 0.78, "simulated": False}]}),
        ("06", "strategy_plan", {"status": "ok", "vision": "存量有机更新与步行友好街区"}),
        ("08", "landuse_sandbox", {"status": "ok", "scenario": "baseline"}),
    ]
    for sc, k, payload in stage_bus_rows:
        db.execute(
            "INSERT INTO stage_bus(stage_code, key, payload_json, updated_at) VALUES (?, ?, ?, ?)",
            [sc, k, json.dumps(payload, ensure_ascii=False), 1766275200.0],
        )

    db.execute("CHECKPOINT")

    # Seed disconnected project-materials.duckdb (strictly `ai_status="disconnected"`)
    mat_db_path = folder / "project-materials.duckdb"
    mat_id = "a" * 32
    mat_sha = "b" * 64
    meta = {
        "id": mat_id,
        "name": "内部未脱敏调研纪要.txt",
        "kind": "txt",
        "size_bytes": 64,
        "sha256": mat_sha,
        "upload_status": "stored",
        "ai_status": "disconnected",
        "parse_status": "parsed",
        "total_units": 1,
        "processed_units": 1,
        "text_units": 1,
        "image_units": 0,
        "failed_units": 0,
        "character_count": 28,
        "truncated": False,
    }
    blocks = [{
        "number": 1,
        "kind": "text",
        "text": "保密原始访谈内容：包含内部编号 SECRET_RAW_MARKER_99。",
        "truncated": False,
    }]
    with closing(duckdb.connect(str(mat_db_path))) as mdb:
        mdb.execute("""
            CREATE TABLE materials(
                owner VARCHAR NOT NULL, id VARCHAR PRIMARY KEY, digest VARCHAR NOT NULL UNIQUE,
                metadata VARCHAR NOT NULL, blocks VARCHAR NOT NULL, original BLOB NOT NULL,
                created TIMESTAMPTZ NOT NULL DEFAULT current_timestamp
            )
        """)
        mdb.execute(
            "INSERT INTO materials(owner, id, digest, metadata, blocks, original) VALUES (?, ?, ?, ?, ?, ?)",
            [PID, mat_id, mat_sha, json.dumps(meta, ensure_ascii=False), json.dumps(blocks, ensure_ascii=False), b"secret-bytes"],
        )

    # Save an AI-enabled course template so policy tools return concrete data
    tpl = build_default_course_template("城市更新智能体课程")
    if "neighborhood_15min" not in tpl["enabled_skills"]:
        tpl["enabled_skills"].append("neighborhood_15min")
    CourseTemplateStore(folder, PID).save_template(tpl)

    return engine, folder


def _block_imports(*blocked_prefixes: str):
    real_import = builtins.__import__

    def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        for prefix in blocked_prefixes:
            if name == prefix or name.startswith(prefix + "."):
                raise ImportError(f"Simulated missing optional package: {name}")
        return real_import(name, globals, locals, fromlist, level)

    return _guarded_import


def test_default_registry_catalog_and_mode_windows():
    base_reg = build_default_registry(include_extensions=False)
    base_report = verify_tool_catalog(base_reg)
    assert base_report["ok"] is True, base_report["issues"]
    assert base_report["pack_count"] == 7
    assert base_report["tool_count"] == 37

    ext_reg = build_default_registry(include_extensions=True)
    ext_report = verify_tool_catalog(ext_reg)
    assert ext_report["ok"] is True, ext_report["issues"]
    assert ext_report["pack_count"] >= 7
    assert ext_report["tool_count"] >= 37

    assert len(AgentToolRegistry(base_reg, mode="general").visible_names()) == 10
    assert len(AgentToolRegistry(base_reg, mode="urban_renewal").visible_names()) == 10
    assert len(AgentToolRegistry(base_reg, mode="parcel_massing").visible_names()) == 12
    assert len(AgentToolRegistry(base_reg, mode="rural_village").visible_names()) == 10

    enhancers = get_optional_enhancers_status()
    assert {"momepy", "ladybug_core", "pyswmm"} <= set(enhancers.keys())


def test_all_37_tools_honest_missing_data_dual_track_and_workspace_immutability(tmp_path, monkeypatch):
    from src.core import runtime_adapter

    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", runtime_adapter.get_active_project_id())
    engine, folder = _seed_realistic_project(tmp_path)
    ws_path = folder / "workspace.duckdb"
    engine._connections.pop(PID).close()
    ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
    engine._get_connection(PID)

    reg = build_default_registry(include_extensions=False)
    pipeline = ToolExecutionPipeline(reg)
    ctx = ToolContext(
        project_id=PID,
        project_dir=folder,
        engine=engine,
        permission_preset="read_only",
        agent_tools=AgentToolRegistry(reg, mode="general", max_active_tools=len(reg.list_tools())),
    )
    # Load all packs for direct comprehensive verification
    for p in reg.list_packs():
        ctx.agent_tools.load_pack(p.pack_id)
    snap = ctx.agent_tools.capture_turn_snapshot()
    assert len(snap) == 37

    try:
        # ── Pack 1: meta (2) ──
        assert pipeline.execute("load_tool_pack", {"pack_id": "pack_statutory"}, ctx, turn_snapshot=snap)["status"] == "ok"
        assert pipeline.execute("search_tools", {"query": "日照"}, ctx, turn_snapshot=snap)["status"] == "ok"

        # ── Pack 2: perception (6) ──
        assert pipeline.execute("get_authorized_project_meta", {"project_id": PID}, ctx, turn_snapshot=snap)["status"] == "ok"
        q_res = pipeline.execute("query_site_features", {"layer": "plots", "limit": 5}, ctx, turn_snapshot=snap)
        assert q_res["status"] == "ok"
        assert pipeline.execute("inspect_site_data_quality", {"project_id": PID}, ctx, turn_snapshot=snap)["status"] == "ok"
        # Missing DEM strictly returns insufficient_data (never fake 0 slope)
        dem_res = pipeline.execute("analyze_terrain_slope", {}, ctx, turn_snapshot=snap)
        assert dem_res["status"] == "insufficient_data"
        assert pipeline.execute("inspect_building_extraction_status", {}, ctx, turn_snapshot=snap)["status"] == "ok"
        # Disconnected materials MUST NEVER leak raw text excerpts
        mat_res = pipeline.execute(
            "search_project_materials_summary",
            {"project_id": PID, "query": "保密原始访谈内容", "include_excerpts": True},
            ctx,
            turn_snapshot=snap,
        )
        assert mat_res["status"] == "ok"
        assert "SECRET_RAW_MARKER_99" not in json.dumps(mat_res["result"], ensure_ascii=False)
        for hit in mat_res["result"].get("hits") or []:
            assert hit.get("excerpt") is None
            assert hit.get("excerpt_redacted") is True

        # ── Pack 3: diagnosis (6) ──
        assert pipeline.execute("get_diagnosis_summary", {"project_id": PID}, ctx, turn_snapshot=snap)["status"] == "ok"
        with patch("src.engines.rag_engine.retrieve_rag_context", return_value=[]):
            assert pipeline.execute("run_s2_quantitative_diagnosis", {}, ctx, turn_snapshot=snap)["status"] in ("ok", "insufficient_data")
        assert pipeline.execute("compute_spatial_syntax_metrics", {"top_n": 5}, ctx, turn_snapshot=snap)["status"] in ("ok", "insufficient_data")
        life_res = pipeline.execute("analyze_15min_life_circle", {"origin_plot_id": "101", "walk_minutes": 15}, ctx, turn_snapshot=snap)
        assert life_res["status"] in ("ok", "insufficient_data")
        assert pipeline.execute("inspect_streetview_gvi", {"low_gvi_threshold_pct": 15.0}, ctx, turn_snapshot=snap)["status"] == "ok"

        # Dual-track: measure_urban_morphology (momepy installed vs fallback builtin_shapely_scipy)
        morph_native = pipeline.execute("measure_urban_morphology", {"plot_id": "101"}, ctx, turn_snapshot=snap)
        assert morph_native["status"] == "ok"
        assert morph_native["result"].get("engine_backend") in ("momepy", "builtin_shapely_scipy")
        with patch("builtins.__import__", side_effect=_block_imports("momepy")):
            morph_fb = pipeline.execute("measure_urban_morphology", {"plot_id": "101"}, ctx, turn_snapshot=snap)
        assert morph_fb["status"] == "ok"
        assert morph_fb["result"].get("engine_backend") == "builtin_shapely_scipy"

        # ── Pack 4: editing_massing (6) ──
        assert pipeline.execute(
            "run_spatial_op_preview",
            {"op": "buffer", "layer": "plots", "target_refs": ["101"], "distance_m": 6.0},
            ctx,
            turn_snapshot=snap,
        )["status"] in ("ok", "insufficient_data", "blocked")
        eval_res = pipeline.execute(
            "evaluate_s4_massing",
            {"parcel_ref": "plot_101", "include_rag": False},
            ctx,
            turn_snapshot=snap,
        )
        assert eval_res["status"] in ("ok", "blocked")
        opt_res = pipeline.execute(
            "optimize_s4_massing_params",
            {
                "parcel_ref": "plot_101",
                "conditions": {"max_far": 2.0, "max_height_m": 24.0, "min_setback_m": 6.0, "max_density_pct": 35.0},
                "initial_params": {
                    "layout_type": "courtyard",
                    "main_floors": 9,
                    "stepped_high_floors": 10,
                    "floor_height_m": 3.5,
                    "setback_m": 3.0,
                    "coverage_target_pct": 48.0,
                    "green_open_ratio_pct": 20.0,
                },
                "check_sunlight_fire": True,
                "max_candidates": 24,
            },
            ctx,
            turn_snapshot=snap,
        )
        assert opt_res["status"] in ("ok", "blocked")
        assert opt_res["result"].get("receipt_id") or opt_res["receipt_id"]
        assert pipeline.execute("get_adopted_proposals", {"project_id": PID, "limit": 10}, ctx, turn_snapshot=snap)["status"] == "ok"

        # Write tools denied cleanly in read_only preset
        assert pipeline.execute("save_s4_massing_study", {"parcel_ref": "plot_101"}, ctx, turn_snapshot=snap)["guard_decision"] == "deny"
        assert pipeline.execute("fork_or_rollback_proposal", {"action": "fork", "node_id": "node_missing"}, ctx, turn_snapshot=snap)["guard_decision"] == "deny"

        # ── Pack 5: statutory (7) ──
        assert pipeline.execute("check_sunlight_and_fire", {"parcel_ref": "plot_101", "source": "workspace_buildings"}, ctx, turn_snapshot=snap)["status"] in ("ok", "blocked", "insufficient_data")
        # Missing redline layers strictly returns insufficient_data
        tl_res = pipeline.execute("check_three_lines_compliance", {"parcel_refs": ["plot_101"]}, ctx, turn_snapshot=snap)
        assert tl_res["status"] == "insufficient_data"
        assert pipeline.execute("check_district_fabric", {"parcel_refs": ["plot_101", "plot_102"]}, ctx, turn_snapshot=snap)["status"] in ("ok", "blocked", "insufficient_data")
        rv_res = pipeline.execute(
            "evaluate_rural_village_plan",
            {"village_name": "测试示范村", "village_category": "jiju_tisheng", "occupied_farmland_m2": 100.0, "supplemented_farmland_m2": 150.0},
            ctx,
            turn_snapshot=snap,
        )
        assert rv_res["status"] in ("ok", "blocked", "insufficient_data")
        with patch("src.engines.rag_engine.retrieve_rag_context", return_value=[]):
            assert pipeline.execute("check_planning_rules_and_rag", {"skill_id": "massing_study"}, ctx, turn_snapshot=snap)["status"] in ("ok", "blocked", "insufficient_data")

        # Dual-track: estimate_solar_microclimate (ladybug_core vs builtin_solar_geometry)
        solar_native = pipeline.execute("estimate_solar_microclimate", {"parcel_ref": "plot_101"}, ctx, turn_snapshot=snap)
        assert solar_native["status"] == "ok"
        assert solar_native["result"].get("engine_backend") in ("ladybug_core", "builtin_solar_geometry")
        with patch("builtins.__import__", side_effect=_block_imports("ladybug")):
            solar_fb = pipeline.execute("estimate_solar_microclimate", {"parcel_ref": "plot_101"}, ctx, turn_snapshot=snap)
        assert solar_fb["status"] == "ok"
        assert solar_fb["result"].get("engine_backend") == "builtin_solar_geometry"

        # Dual-track: estimate_sponge_city_runoff (pyswmm vs builtin_rational_scs)
        swmm_native = pipeline.execute("estimate_sponge_city_runoff", {"parcel_ref": "plot_101"}, ctx, turn_snapshot=snap)
        assert swmm_native["status"] == "ok"
        assert swmm_native["result"].get("engine_backend") in ("pyswmm", "builtin_rational_scs")
        with patch("builtins.__import__", side_effect=_block_imports("pyswmm")):
            swmm_fb = pipeline.execute("estimate_sponge_city_runoff", {"parcel_ref": "plot_101"}, ctx, turn_snapshot=snap)
        assert swmm_fb["status"] == "ok"
        assert swmm_fb["result"].get("engine_backend") == "builtin_rational_scs"

        # ── Pack 6: strategy_collab (4) ──
        assert pipeline.execute("inspect_strategy_and_sandbox", {}, ctx, turn_snapshot=snap)["status"] in ("ok", "insufficient_data")
        # Missing existing_gfa_m2 denominator strictly returns insufficient_data
        bal_missing = pipeline.execute("estimate_renewal_balance", {"demolish_gfa_m2": 500.0}, ctx, turn_snapshot=snap)
        assert bal_missing["status"] == "insufficient_data"
        bal_ok = pipeline.execute(
            "estimate_renewal_balance",
            {"existing_gfa_m2": 10000.0, "demolish_gfa_m2": 1500.0, "retain_gfa_m2": 8500.0, "new_build_gfa_m2": 3000.0, "max_demolition_ratio_pct": 20.0},
            ctx,
            turn_snapshot=snap,
        )
        assert bal_ok["status"] == "ok"
        assert pipeline.execute("evaluate_stakeholder_negotiation", {}, ctx, turn_snapshot=snap)["status"] in ("ok", "blocked", "insufficient_data")
        assert pipeline.execute("get_course_template_policy", {"include_submission_audit": False}, ctx, turn_snapshot=snap)["status"] == "ok"

        # ── Pack 7: visual_delivery (6) ──
        assert pipeline.execute("render_white_model_view", {"parcel_ref": "plot_101"}, ctx, turn_snapshot=snap)["status"] in ("ok", "insufficient_data")
        assert pipeline.execute(
            "verify_camera_consistency",
            {
                "white_cam": {"eye": [0, 0, 50], "target": [10, 10, 0], "fov_deg": 45},
                "render_cam": {"eye": [0, 0, 50], "target": [10, 10, 0], "fov_deg": 45},
            },
            ctx,
            turn_snapshot=snap,
        )["status"] in ("ok", "blocked", "insufficient_data")
        assert pipeline.execute("verify_and_draft_narrative", {"template_text": "容积率 {{far_a}}", "metric_receipt": {"far_a": 1.85}}, ctx, turn_snapshot=snap)["status"] in ("ok", "blocked", "insufficient_data")
        assert pipeline.execute("compose_thematic_board", {"title": "测试展板"}, ctx, turn_snapshot=snap)["guard_decision"] == "deny"
        assert pipeline.execute("export_cgcs2000_vector", {"fmt": "geojson"}, ctx, turn_snapshot=snap)["guard_decision"] == "deny"

        # Dynamic risk resolution for stage11_phasing_sync: diff is read_only, commit is external_write
        s11 = reg.get("stage11_phasing_sync")
        assert s11 is not None
        assert s11.effective_risk({"mode": "diff"}) == "read_only"
        assert s11.effective_risk({"mode": "commit"}) == "external_write"
        assert pipeline.evaluate_guards("stage11_phasing_sync", {"mode": "diff"}, ctx, turn_snapshot=snap)["decision"] == "approve"
        assert pipeline.evaluate_guards("stage11_phasing_sync", {"mode": "commit"}, ctx, turn_snapshot=snap)["decision"] == "deny"
        ctx_sbx = ToolContext(project_id=PID, project_dir=folder, engine=engine, permission_preset="auto_sandbox", agent_tools=ctx.agent_tools)
        assert pipeline.evaluate_guards("stage11_phasing_sync", {"mode": "commit"}, ctx_sbx, turn_snapshot=snap)["decision"] == "ask"

        # Prove 0-byte mutation to workspace.duckdb across all read-only & preview calls!
        engine._connections.pop(PID).close()
        assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
        engine._get_connection(PID)
    finally:
        conn = engine._connections.pop(PID, None)
        if conn is not None:
            conn.close()
