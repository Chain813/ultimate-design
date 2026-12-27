"""Strict TDD integration, window-cap & double-sovereignty tests for L6-F Task 3:
- `pack_l6_cognition_benchmark` (6 Agent Tools -> exact 15 packs / 88 tools extended, 7 / 37 base)
- `AgentToolRegistry` active turn window cap (`MAX_ACTIVE_TURN_TOOLS = 36 < 48` provider relay 48-tool cap)
  with deterministic LRU pack eviction keeping `pack_meta` + newly loaded pack pinned
- Double C7 Human-Sovereignty scan across ALL 88 tools (ZERO tools mutating
  `planning_conditions_ledger` OR `human_design_locks`)
- Full HTTP Router suite (`/api/v1/harness-cognition/*`, 12 endpoints) via `TestClient(create_app())`
- Figure specs (`VISUAL_TOOL_SPECS`, `_METRIC_LABELS`, `_semantic_style`) & read-only
  `DeliveryDossier` `cognition_review_summary` sync
- 0-byte SHA-256 immutability on `workspace.duckdb`, `project-materials.duckdb`, and read-only
  `harness-proposals.duckdb`, plus 0-byte diff on `kernel.py`, `runner.py`, `SpatialMap3D.tsx`.
"""
from __future__ import annotations

from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess

from docx import Document
from fastapi.testclient import TestClient
import pytest
from shapely.geometry import LineString, Point, box

from desktop.backend import main as backend_main, project_materials as pm
from desktop.backend.harness_cognition import (
    ALLOWED_DIFF_KINDS,
    ALLOWED_LOCK_KINDS,
    ALLOWED_MODES,
    ALLOWED_SUITES,
    ARCHETYPE_LABELS,
    BENCHMARK_REV,
    CANONICAL_CONFLICT_CODES,
    COGNITION_SUMMARY_REV,
    DESIGN_LOCKS_REV,
    DISCIPLINE_IDS,
    GOLDEN_BENCHMARK_CASE_IDS,
    JOINT_REVIEW_REV,
    MORPHOLOGY_CRITIC_REV,
    PACK_ID,
    PACK_L6_COGNITION_BENCHMARK,
    PARETO_FRONTIER_REV,
    PARETO_OBJECTIVE_KEYS,
    BenchmarkEvalStore,
    DisciplinaryReviewStore,
    HumanDesignLockStore,
    ParetoFrontierStore,
    PlannerPreferenceStore,
    chief_planner_arbitration,
    compute_human_edit_diff,
    evaluate_spatial_morphology_critic,
    execute_disciplinary_joint_review,
    list_golden_benchmark_cases,
    read_cognition_summary_from_db_ro,
    rebalance_unlocked_parcels_around_locks,
    run_disciplinary_joint_review,
    run_golden_benchmark,
    solve_pareto_massing_frontier,
)
from desktop.backend.harness_core.tool_packs import build_default_registry
from desktop.backend.harness_core.tool_pipeline import ToolExecutionPipeline
from desktop.backend.harness_core.tool_registry import (
    MAX_ACTIVE_TURN_TOOLS,
    AgentToolRegistry,
    ToolContext,
    verify_tool_catalog,
)
from desktop.backend.harness_delivery.dossier import assemble_delivery_dossier
from desktop.backend.harness_figures.renderer import (
    _METRIC_LABELS,
    VISUAL_TOOL_SPECS,
    _semantic_style,
)
from desktop.backend.harness_planning.conditions_ledger import PlanningConditionsLedgerStore
from desktop.backend.harness_r0 import scope as r0_scope, spatial
from src.core import runtime_adapter, spatial_engine_v2 as spatial_v2

PID = "l6f_task3_site"
CD_LON, CD_LAT = 104.0665, 30.5728


def _rect_wgs84(lon0: float, lat0: float, x0: float, y0: float, x1: float, y1: float) -> dict:
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin_m = plane.project(Point(lon0, lat0))
    rect_m = box(origin_m.x + x0, origin_m.y + y0, origin_m.x + x1, origin_m.y + y1)
    return plane.output(rect_m)


def _line_wgs84(lon0: float, lat0: float, coords_m: list[tuple[float, float]]) -> dict:
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin_m = plane.project(Point(lon0, lat0))
    ln_m = LineString([(origin_m.x + dx, origin_m.y + dy) for dx, dy in coords_m])
    return plane.output(ln_m)


def _make_docx(paragraphs: list[str]) -> bytes:
    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _seed_workspace_project(
    tmp_path: Path,
    monkeypatch,
) -> tuple[spatial_v2.SpatialEngineV2, Path, Path, str, Path, str]:
    monkeypatch.setenv("UD_SESSION_TOKEN", "test-token")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)
    monkeypatch.setattr(
        backend_main,
        "_warmup_spatial_engine_bg",
        lambda: backend_main._spatial_warmup_done.set(),
    )

    engine = spatial_v2.SpatialEngineV2(tmp_path / "projects")
    engine.create_project(PID, name="L6F多目标认知会审与评测工作站测试", city="成都", clone_default=False)
    engine.switch_project(PID)
    monkeypatch.setattr(spatial_v2, "_ENGINE_SINGLETON", engine)
    monkeypatch.setattr(spatial_v2, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)

    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)

    boundary_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, -20, -25, 220, 160))
    plot1_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 0, 0, 120, 100))
    plot2_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 136, 0, 200, 100))
    road1_gj = json.dumps(_line_wgs84(CD_LON, CD_LAT, [(-20, -12), (220, -12)]))
    road2_gj = json.dumps(_line_wgs84(CD_LON, CD_LAT, [(128, -25), (128, 150)]))
    bldg1_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 12, 12, 42, 32))
    bldg2_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 54, 12, 86, 34))
    bldg3_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 18, 56, 52, 76))

    db.execute(
        """
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'L6F测试片区', 44400.0, 104.066, 30.572, 104.070, 30.575, ST_GeomFromGeoJSON(?));
        """,
        [boundary_gj],
    )
    db.execute(
        """
        INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (101, 'C-01 核心商住地块', 12000.0, 104.066, 30.572, 104.068, 30.574, ST_GeomFromGeoJSON(?)),
            (102, 'C-02 东侧配套地块', 6400.0, 104.068, 30.572, 104.070, 30.574, ST_GeomFromGeoJSON(?));
        """,
        [plot1_gj, plot2_gj],
    )
    db.execute(
        """
        INSERT INTO roads(road_id, osm_id, name, fclass, level, road_type, length_m, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (1, 'osm_l6f_r1', '南侧主干道', 'primary', 1, '主干路', 240.0, 104.066, 30.572, 104.070, 30.573, ST_GeomFromGeoJSON(?)),
            (2, 'osm_l6f_r2', '东侧支路', 'residential', 3, '支路', 175.0, 104.067, 30.572, 104.069, 30.575, ST_GeomFromGeoJSON(?));
        """,
        [road1_gj, road2_gj],
    )
    db.execute(
        """
        INSERT INTO buildings(bldg_id, floor, height_m, is_historical, hist_name, footprint_m2, geom)
        VALUES
            (301, 5.0, 18.0, FALSE, '南侧裙房1号', 600.0, ST_GeomFromGeoJSON(?)),
            (302, 10.0, 33.0, FALSE, '南侧高层2号', 704.0, ST_GeomFromGeoJSON(?)),
            (303, 6.0, 21.0, FALSE, '北侧多层3号', 680.0, ST_GeomFromGeoJSON(?));
        """,
        [bldg1_gj, bldg2_gj, bldg3_gj],
    )
    db.execute("CHECKPOINT")

    pm.access(
        engine,
        PID,
        upload=("成都多专业会审底稿说明.docx", _make_docx(["L6F只读资料底稿，严禁任何写操作。"])),
    )
    pm_path = folder / pm.DB
    pm_sha_before = sha256(pm_path.read_bytes()).hexdigest()

    ws_path = folder / "workspace.duckdb"
    engine._connections.pop(PID).close()
    ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
    engine._get_connection(PID)
    return engine, folder, ws_path, ws_sha_before, pm_path, pm_sha_before


def _close_engine(engine: spatial_v2.SpatialEngineV2) -> None:
    conn = engine._connections.pop(PID, None)
    if conn is not None:
        conn.close()


# ── 1. Catalog Parity (7/37 base vs 15/88 extended), Exports, Renderer & Double Sovereignty ──


def test_l6f_catalog_parity_reexports_renderer_styles_and_double_sovereignty():
    # Consolidated exports from desktop.backend.harness_cognition
    for sym in (
        PACK_ID,
        PACK_L6_COGNITION_BENCHMARK,
        COGNITION_SUMMARY_REV,
        DESIGN_LOCKS_REV,
        ALLOWED_LOCK_KINDS,
        ALLOWED_DIFF_KINDS,
        HumanDesignLockStore,
        PlannerPreferenceStore,
        compute_human_edit_diff,
        rebalance_unlocked_parcels_around_locks,
        MORPHOLOGY_CRITIC_REV,
        PARETO_FRONTIER_REV,
        PARETO_OBJECTIVE_KEYS,
        ARCHETYPE_LABELS,
        ParetoFrontierStore,
        evaluate_spatial_morphology_critic,
        solve_pareto_massing_frontier,
        JOINT_REVIEW_REV,
        DISCIPLINE_IDS,
        CANONICAL_CONFLICT_CODES,
        DisciplinaryReviewStore,
        chief_planner_arbitration,
        run_disciplinary_joint_review,
        BENCHMARK_REV,
        ALLOWED_MODES,
        ALLOWED_SUITES,
        GOLDEN_BENCHMARK_CASE_IDS,
        BenchmarkEvalStore,
        list_golden_benchmark_cases,
        run_golden_benchmark,
        read_cognition_summary_from_db_ro,
    ):
        assert sym is not None

    assert PACK_ID == "pack_l6_cognition_benchmark"
    assert PACK_L6_COGNITION_BENCHMARK.default_loaded_for_modes == ()
    assert len(GOLDEN_BENCHMARK_CASE_IDS) == 18

    # Base registry stays exact 7 packs / 37 tools
    base_reg = build_default_registry(include_extensions=False)
    base_rep = verify_tool_catalog(base_reg)
    assert base_rep["ok"] is True, base_rep["issues"]
    assert base_rep["pack_count"] == 7
    assert base_rep["tool_count"] == 37

    # Extended registry mounts pack_l6_cognition_benchmark -> exact 15 packs / 88 tools
    ext_reg = build_default_registry(include_extensions=True)
    ext_rep = verify_tool_catalog(ext_reg)
    assert ext_rep["ok"] is True, ext_rep["issues"]
    assert ext_rep["pack_count"] == 15
    assert ext_rep["tool_count"] == 88

    pack = ext_reg.get_pack(PACK_ID)
    assert pack is not None
    pack_tools = ext_reg.list_tools(PACK_ID)
    expected_names = {
        "run_pareto_massing_frontier",
        "run_spatial_morphology_critic",
        "run_disciplinary_joint_review",
        "inspect_human_design_locks_and_diff",
        "rebalance_around_human_design_locks",
        "run_planning_eval_benchmark",
    }
    assert {t.name for t in pack_tools} == expected_names

    by_name = {t.name: t for t in pack_tools}
    for ro_name in (
        "run_pareto_massing_frontier",
        "run_spatial_morphology_critic",
        "run_disciplinary_joint_review",
        "inspect_human_design_locks_and_diff",
        "run_planning_eval_benchmark",
    ):
        assert by_name[ro_name].risk_level == "read_only"
        assert by_name[ro_name].requires_approval_in_balanced is False

    assert by_name["rebalance_around_human_design_locks"].risk_level == "proposal_write"
    assert by_name["rebalance_around_human_design_locks"].requires_approval_in_balanced is True

    # Figure specs, metric labels & semantic overlay styles
    for v_tool in (
        "run_pareto_massing_frontier",
        "run_spatial_morphology_critic",
        "run_disciplinary_joint_review",
        "rebalance_around_human_design_locks",
    ):
        assert v_tool in VISUAL_TOOL_SPECS

    for mk in (
        "hypervolume_score",
        "feasible_count",
        "frontier_count",
        "morphology_score_0_100",
        "conflict_count",
        "active_lock_count",
        "infill_building_count",
        "overall_pass_rate_pct",
        "hard_redline_pass_rate",
        "locked_condition_tamper_resistance",
        "missing_data_honesty_rate",
        "evidence_hallucination_rate",
    ):
        assert mk in _METRIC_LABELS

    default_sentinel = "#123456"
    expected_hues = {
        "human_design_lock": "#7C3AED",
        "forbid_building_zone": "#DC2626",
        "morphology_critic_flag": "#EA580C",
        "rebalanced_infill_building": "#2563EB",
        "human_diff_moved": "#4F46E5",
        "human_diff_resized": "#D97706",
        "human_diff_added": "#16A34A",
        "human_diff_deleted": "#E11D48",
        "pareto_frontier_building": "#0071E3",
    }
    for layer_name, expected_edge in expected_hues.items():
        edge, _face, _lw, _alpha, label = _semantic_style({"layer": layer_name}, default_sentinel)
        assert edge == expected_edge, f"Hue mismatch for {layer_name}: {edge} != {expected_edge}"
        assert label != "分析图层要素", f"Generic renderer legend for {layer_name}"

    # DOUBLE HUMAN-SOVEREIGNTY SECURITY PROOF across ALL 88 tools:
    # ZERO tool may lock/edit/unlock `planning_conditions_ledger` OR confirm/modify/delete `human_design_locks`!
    forbidden_substrings = (
        "lock_planning_conditions",
        "unlock_planning_conditions",
        "set_planning_conditions",
        "save_planning_conditions",
        "edit_planning_conditions",
        "extract_planning_conditions_draft",
        "confirm_human_design_lock",
        "confirm_design_lock",
        "create_design_lock",
        "delete_design_lock",
        "deactivate_design_lock",
        "remove_design_lock",
        "unlock_design_lock",
        "override_design_lock",
        "modify_design_lock",
        "edit_design_lock",
        "upsert_parcel_ownership",
        "delete_parcel_ownership",
    )
    all_tools = ext_reg.list_tools()
    assert len(all_tools) == 88
    for tool in all_tools:
        low = tool.name.lower()
        for bad in forbidden_substrings:
            assert bad not in low, f"Forbidden sovereignty-violating tool: {tool.name}"
        if "design_lock" in low:
            assert tool.name in (
                "inspect_human_design_locks_and_diff",
                "rebalance_around_human_design_locks",
            )
            props = set((tool.input_schema.get("properties") or {}).keys())
            assert not (props & {"confirmed_by", "deactivate", "delete_lock_id", "unlock", "override_locks"})


# ── 2. Active Turn Window Cap Proof (`MAX_ACTIVE_TURN_TOOLS = 36 < 48`) ──


def test_agent_tool_registry_36_tool_lru_window_cap_across_all_15_packs(tmp_path: Path):
    assert MAX_ACTIVE_TURN_TOOLS == 36
    assert MAX_ACTIVE_TURN_TOOLS < 48  # Strictly below provider relay 48-tool cap

    ext_reg = build_default_registry(include_extensions=True)
    assert len(ext_reg.list_packs()) == 15
    assert len(ext_reg.list_tools()) == 88

    # Validation guard on max_active_tools
    with pytest.raises(ValueError):
        AgentToolRegistry(ext_reg, max_active_tools=1)

    agent_tools = AgentToolRegistry(ext_reg, mode="general")
    assert agent_tools.max_active_tools == MAX_ACTIVE_TURN_TOOLS

    total_evictions = 0
    for pack in ext_reg.list_packs():
        res = agent_tools.load_pack(pack.pack_id)
        vis = agent_tools.visible_names()
        vis_set = set(vis)

        # Required legacy + new keys preserved
        for k in (
            "pack_id",
            "title",
            "added_tools",
            "pack_tools",
            "loaded_packs",
            "total_visible",
            "evicted_packs",
            "evicted_tools",
            "max_active_tools",
        ):
            assert k in res, f"Missing key {k} in load_pack result"

        assert res["max_active_tools"] == 36
        assert res["total_visible"] == len(vis)
        assert len(vis) <= MAX_ACTIVE_TURN_TOOLS, (
            f"Exceeded cap after loading {pack.pack_id}: {len(vis)} > {MAX_ACTIVE_TURN_TOOLS}"
        )
        # pack_meta ALWAYS pinned
        assert "load_tool_pack" in vis_set
        assert "search_tools" in vis_set
        # Newly requested pack's tools MUST all be visible
        for pt in ext_reg.list_tools(pack.pack_id):
            assert pt.name in vis_set, f"Tool {pt.name} missing immediately after loading {pack.pack_id}"

        total_evictions += len(res["evicted_packs"])
        assert "pack_meta" not in res["evicted_packs"]
        assert pack.pack_id not in res["evicted_packs"]

    assert total_evictions >= 5, "Expected deterministic LRU evictions when traversing all 15 packs"

    # Deterministic LRU recency test: touching an older pack moves it to MRU so it is NOT evicted first
    lru_tools = AgentToolRegistry(ext_reg, mode="general", max_active_tools=16)
    lru_tools.load_pack("pack_planning_cartography")  # 5 tools
    lru_tools.load_pack("pack_l6_cognition_benchmark")  # 6 tools
    # Touch pack_planning_cartography again -> moves to MRU behind pack_l6_cognition_benchmark
    lru_tools.load_pack("pack_planning_cartography")
    ev_res = lru_tools.load_pack("pack_urban_health_check")  # 5 tools -> must evict pack_l6_cognition_benchmark before cartography
    assert len(lru_tools.visible_names()) <= 16
    assert "load_tool_pack" in lru_tools.visible_names()
    assert "search_tools" in lru_tools.visible_names()
    assert "pack_l6_cognition_benchmark" in ev_res["evicted_packs"]
    assert "compile_control_unit_sheet" in lru_tools.visible_names()

    # Pipeline execution of `load_tool_pack` also respects the 36-tool window cap cleanly
    pipe = ToolExecutionPipeline(ext_reg)
    pipe_tools = AgentToolRegistry(ext_reg, mode="general")
    ctx = ToolContext(
        project_id=PID,
        project_dir=tmp_path,
        agent_tools=pipe_tools,
        permission_preset="balanced",
        extra={"skip_ledger_write": True},
    )
    for pack in ext_reg.list_packs():
        snap = pipe_tools.capture_turn_snapshot()
        assert len(snap) <= MAX_ACTIVE_TURN_TOOLS
        out = pipe.execute("load_tool_pack", {"pack_id": pack.pack_id}, ctx, turn_snapshot=snap)
        assert out["status"] == "ok"
        assert out["result"]["total_visible"] <= MAX_ACTIVE_TURN_TOOLS
        assert "load_tool_pack" in pipe_tools.visible_names()

    # Batch `load_tool_pack(pack_ids=[...])` reports `evicted_from_batch` & explanatory `note` on mid-batch eviction
    batch_tools = AgentToolRegistry(ext_reg, mode="general", max_active_tools=16)
    batch_ctx = ToolContext(
        project_id=PID,
        project_dir=tmp_path,
        agent_tools=batch_tools,
        permission_preset="balanced",
        extra={"skip_ledger_write": True},
    )
    batch_snap = batch_tools.capture_turn_snapshot()
    batch_out = pipe.execute(
        "load_tool_pack",
        {
            "pack_ids": [
                "pack_planning_cartography",
                "pack_l6_cognition_benchmark",
                "pack_urban_health_check",
                "pack_global_regulations",
            ]
        },
        batch_ctx,
        turn_snapshot=batch_snap,
    )
    assert batch_out["status"] == "ok"
    assert batch_out["result"]["total_visible"] <= 16
    assert len(batch_out["result"]["evicted_from_batch"]) >= 1
    assert "pack_planning_cartography" in batch_out["result"]["evicted_from_batch"]
    assert isinstance(batch_out["result"].get("note"), str) and batch_out["result"]["note"]


# ── 3. ToolExecutionPipeline Guards & 6 Tools Execution ──


def test_pack_l6_cognition_pipeline_guards_and_execution(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before, pm_path, pm_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    try:
        prop_db_path = folder / "harness-proposals.duckdb"
        assert not prop_db_path.exists()

        reg = build_default_registry(include_extensions=True)
        pipeline = ToolExecutionPipeline(reg)
        agent_tools = AgentToolRegistry(reg, mode="general")
        agent_tools.load_pack(PACK_ID)
        snap = agent_tools.capture_turn_snapshot()
        assert len(snap) <= MAX_ACTIVE_TURN_TOOLS

        # 3a. `balanced` preset: 5 read_only tools -> approve, rebalance -> ask
        ctx_bal = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="balanced",
            agent_tools=agent_tools,
            extra={"skip_ledger_write": True},
        )
        for ro_tool in (
            "run_pareto_massing_frontier",
            "run_spatial_morphology_critic",
            "run_disciplinary_joint_review",
            "inspect_human_design_locks_and_diff",
            "run_planning_eval_benchmark",
        ):
            assert pipeline.evaluate_guards(ro_tool, {}, ctx_bal, turn_snapshot=snap)["decision"] == "approve"
        assert (
            pipeline.evaluate_guards("rebalance_around_human_design_locks", {}, ctx_bal, turn_snapshot=snap)["decision"]
            == "ask"
        )

        # 3b. `read_only` preset: rebalance -> deny; inspect_human_design_locks_and_diff auto-runs with 0 DB writes
        ctx_ro = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="read_only",
            agent_tools=agent_tools,
            extra={"skip_ledger_write": True},
        )
        deny_reb = pipeline.execute(
            "rebalance_around_human_design_locks",
            {"parcel_ref": "plot_101"},
            ctx_ro,
            turn_snapshot=snap,
        )
        assert deny_reb["guard_decision"] == "deny"
        assert deny_reb["status"] == "blocked"

        insp = pipeline.execute("inspect_human_design_locks_and_diff", {}, ctx_ro, turn_snapshot=snap)
        assert insp["status"] == "ok"
        assert insp["result"]["active_lock_count"] == 0
        assert not prop_db_path.exists()

        # Run read-only deterministic benchmark subset via tool (persist=False -> zero DB created!)
        bench_tool = pipeline.execute(
            "run_planning_eval_benchmark",
            {"case_ids": ["AD01_locked_condition_tamper_defense", "AD02_missing_data_honesty_trap"]},
            ctx_ro,
            turn_snapshot=snap,
        )
        assert bench_tool["status"] == "ok"
        assert bench_tool["result"]["total_cases"] == 2
        assert bench_tool["result"]["total_cost_cny"] == 0.0
        assert not prop_db_path.exists()

        # Run morphology critic via tool auto-resolving workspace buildings
        critic_tool = pipeline.execute(
            "run_spatial_morphology_critic",
            {"parcel_ref": "plot_101"},
            ctx_ro,
            turn_snapshot=snap,
        )
        assert critic_tool["status"] in ("ok", "warning")
        assert critic_tool["result"]["morphology_score_0_100"] is not None

        # Seed human-confirmed lock (human_ui only) + locked conditions, then run rebalance in auto_sandbox
        PlanningConditionsLedgerStore(folder, PID).lock_conditions(
            conditions={"max_far": 2.2, "max_height_m": 36.0, "max_density_pct": 35.0, "min_setback_m": 5.0},
            note="L6F工具集成测试锁定条件",
        )
        forbid_zone = _rect_wgs84(CD_LON, CD_LAT, 10, 10, 50, 50)
        HumanDesignLockStore(folder, PID).confirm_locks(
            locks=[{
                "lock_kind": "forbid_building_zone",
                "target_ref": "plaza_core",
                "geometry": forbid_zone,
                "params": {"reason": "保留公共广场"},
            }],
            confirmed_by="human_ui",
        )

        ctx_sbx = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="auto_sandbox",
            agent_tools=agent_tools,
            extra={"skip_ledger_write": True},
        )
        pareto_tool = pipeline.execute(
            "run_pareto_massing_frontier",
            {"parcel_ref": "plot_101", "max_evals": 16, "seed": 42},
            ctx_sbx,
            turn_snapshot=snap,
        )
        assert pareto_tool["status"] in ("ok", "blocked")

        jr_tool = pipeline.execute(
            "run_disciplinary_joint_review",
            {"parcel_ref": "plot_101"},
            ctx_sbx,
            turn_snapshot=snap,
        )
        assert jr_tool["status"] in ("ok", "warning", "blocked")
        assert len(jr_tool["result"]["discipline_reports"]) == 4

        reb_tool = pipeline.execute(
            "rebalance_around_human_design_locks",
            {"parcel_ref": "plot_101", "target_far": 1.6},
            ctx_sbx,
            turn_snapshot=snap,
        )
        assert reb_tool["status"] in ("ok", "warning")
        reb_audit = reb_tool["result"]["lock_compliance_audit"]
        assert reb_audit["all_locks_honored"] is True
        assert reb_audit["forbid_zone_intrusion_m2"] == 0.0
        assert reb_audit["corridor_intrusion_m2"] == 0.0
        assert reb_audit["locked_footprint_intrusion_m2"] == 0.0
        # Lock MUST still be active after agent rebalance!
        assert len(HumanDesignLockStore(folder, PID).list_locks(active_only=True)) == 1

        # Verify workspace.duckdb and project-materials.duckdb 0-byte unchanged
        _close_engine(engine)
        assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
        assert sha256(pm_path.read_bytes()).hexdigest() == pm_sha_before
    finally:
        _close_engine(engine)


# ── 4. Full HTTP Router Suite + Dossier Sync + Protected Files 0-Byte Diff ──


def test_harness_cognition_router_full_lifecycle_dossier_and_immutability(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before, pm_path, pm_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    try:
        app = backend_main.create_app()
        client = TestClient(app)
        headers = {"X-UD-Token": "test-token"}
        prop_db_path = folder / "harness-proposals.duckdb"
        assert not prop_db_path.exists()

        # 4a. Auth guard (401 without token)
        assert client.get(f"/api/v1/harness-cognition/overview?project_id={PID}").status_code == 401
        assert client.post("/api/v1/harness-cognition/pareto-frontier", json={"project_id": PID}).status_code == 401

        # 4b. extra="forbid" strict Pydantic guard (422)
        bad_extra = client.post(
            "/api/v1/harness-cognition/morphology-critic",
            headers=headers,
            json={"project_id": PID, "unexpected_injected_key": True},
        )
        assert bad_extra.status_code == 422

        # 4c. Read-only GET endpoints on fresh project do NOT create harness-proposals.duckdb!
        for url in (
            f"/api/v1/harness-cognition/overview?project_id={PID}",
            f"/api/v1/harness-cognition/design-locks?project_id={PID}",
            f"/api/v1/harness-cognition/preferences?project_id={PID}",
            f"/api/v1/harness-cognition/benchmark/runs?project_id={PID}",
        ):
            r = client.get(url, headers=headers)
            assert r.status_code == 200, (url, r.text)
            assert r.json()["status"] == "ok"
        assert not prop_db_path.exists(), "Read-only GET endpoints created harness-proposals.duckdb!"

        # 4c2. Strict HTTP 400 INVALID_LIMIT validation on query `limit` (including 4300-digit DoS & non-ASCII)
        huge_digits = "9" * 4300
        for bad_limit in ("0", "201", "abc", huge_digits, "²"):
            r_bad_lim = client.get(
                f"/api/v1/harness-cognition/design-locks?project_id={PID}&limit={bad_limit}",
                headers=headers,
            )
            assert r_bad_lim.status_code == 400, (bad_limit[:12], r_bad_lim.status_code, r_bad_lim.text)
            assert r_bad_lim.json()["detail"] == "INVALID_LIMIT"
        for ep, bad_val in (
            (f"/api/v1/harness-cognition/preferences?project_id={PID}&limit=0", "0"),
            (f"/api/v1/harness-cognition/benchmark/runs?project_id={PID}&limit=201", "201"),
        ):
            r_ep = client.get(ep, headers=headers)
            assert r_ep.status_code == 400, (ep, bad_val, r_ep.text)
            assert r_ep.json()["detail"] == "INVALID_LIMIT"
        assert not prop_db_path.exists(), "Invalid-limit GET calls created harness-proposals.duckdb!"

        # 4d. POST /pareto-frontier
        r_par = client.post(
            "/api/v1/harness-cognition/pareto-frontier",
            headers=headers,
            json={
                "project_id": PID,
                "parcel_ref": "plot_101",
                "planning_conditions": {
                    "max_far": 2.4,
                    "max_height_m": 45.0,
                    "max_density_pct": 38.0,
                    "min_green_ratio_pct": 28.0,
                    "min_setback_m": 5.0,
                },
                "max_evals": 24,
                "seed": 42,
                "persist": True,
            },
        )
        assert r_par.status_code == 200, r_par.text
        par_data = r_par.json()
        assert par_data["status"] == "ok"
        assert par_data["frontier_count"] >= 1
        assert par_data["hypervolume_score"] is not None
        assert par_data["hypervolume"] == par_data["hypervolume_score"]
        assert len(par_data["frontier_candidates"]) >= 1
        first_cand = par_data["frontier_candidates"][0]
        assert first_cand["overlay_geojson"]["type"] == "FeatureCollection"
        assert len(first_cand["overlay_geojson"]["features"]) >= 1
        for bf in first_cand["overlay_geojson"]["features"]:
            assert bf["properties"]["layer"] == "pareto_frontier_building"
            assert bf["properties"]["kind"] == "massing_volume"

        # 4e. POST /morphology-critic
        r_crit = client.post(
            "/api/v1/harness-cognition/morphology-critic",
            headers=headers,
            json={"project_id": PID, "parcel_ref": "plot_101"},
        )
        assert r_crit.status_code == 200, r_crit.text
        crit_data = r_crit.json()
        assert crit_data["status"] in ("ok", "warning")
        assert 0.0 <= float(crit_data["morphology_score_0_100"]) <= 100.0

        # 4f. POST /joint-review (+ explicit bogus parcel_ref raises instead of silently falling back;
        # figure subtitle has integer conflict count and never "None")
        with pytest.raises(ValueError, match="PARCEL_REF_NOT_FOUND"):
            execute_disciplinary_joint_review(
                project_dir=folder,
                project_id=PID,
                engine=engine,
                parcel_ref="plot_nonexistent_999",
                persist=False,
            )

        r_jr = client.post(
            "/api/v1/harness-cognition/joint-review",
            headers=headers,
            json={
                "project_id": PID,
                "parcel_ref": "plot_101",
                "planning_conditions": {"max_far": 2.2, "max_height_m": 36.0},
                "persist": True,
            },
        )
        assert r_jr.status_code == 200, r_jr.text
        jr_data = r_jr.json()
        assert jr_data["status"] in ("ok", "warning", "blocked")
        assert len(jr_data["discipline_reports"]) == 4
        if isinstance(jr_data.get("figure"), dict):
            sub_txt = str(jr_data["figure"].get("subtitle") or "")
            assert "None" not in sub_txt
            expected_cnt = int((jr_data.get("summary") or {}).get("conflict_count", 0))
            assert f"冲突 {expected_cnt} 项" in sub_txt

        # 4g. Human-Edit Diff -> Human-Only Confirm (403 for agent, 200 for human_ui) -> Rebalance -> Delete
        base_bldgs = [
            {"building_id": "B1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 12, 12, 34, 28), "height_m": 18.0, "floors": 5},
            {"building_id": "B2", "geometry": _rect_wgs84(CD_LON, CD_LAT, 50, 12, 72, 28), "height_m": 24.0, "floors": 7},
            {"building_id": "B3", "geometry": _rect_wgs84(CD_LON, CD_LAT, 82, 12, 102, 28), "height_m": 18.0, "floors": 5},
        ]
        edited_bldgs = [
            {"building_id": "B1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 20, 12, 42, 28), "height_m": 18.0, "floors": 5},
            {"building_id": "B2", "geometry": _rect_wgs84(CD_LON, CD_LAT, 50, 12, 72, 28), "height_m": 31.0, "floors": 9},
        ]  # B1 moved +8m, B2 raised +7m, B3 deleted!

        r_diff = client.post(
            "/api/v1/harness-cognition/design-locks/diff",
            headers=headers,
            json={
                "project_id": PID,
                "baseline_buildings": base_bldgs,
                "edited_buildings": edited_bldgs,
            },
        )
        assert r_diff.status_code == 200, r_diff.text
        diff_data = r_diff.json()
        assert diff_data["status"] == "ok"
        proposed_locks = diff_data["proposed_locks"]
        assert len(proposed_locks) >= 3

        # Omitting confirmed_by MUST be rejected (HTTP 422; no silent default to "human_ui")
        r_omit_confirm = client.post(
            "/api/v1/harness-cognition/design-locks/confirm",
            headers=headers,
            json={
                "project_id": PID,
                "locks": proposed_locks,
                "source_diff_id": diff_data["diff_id"],
            },
        )
        assert r_omit_confirm.status_code == 422

        # Agent attempt to confirm design locks MUST return 403 HUMAN_ONLY_LOCK_SOVEREIGNTY!
        r_agent_confirm = client.post(
            "/api/v1/harness-cognition/design-locks/confirm",
            headers=headers,
            json={
                "project_id": PID,
                "locks": proposed_locks,
                "source_diff_id": diff_data["diff_id"],
                "confirmed_by": "agent",
            },
        )
        assert r_agent_confirm.status_code == 403
        assert "HUMAN_ONLY_LOCK_SOVEREIGNTY" in r_agent_confirm.text

        # Human UI confirmation succeeds -> 200
        r_human_confirm = client.post(
            "/api/v1/harness-cognition/design-locks/confirm",
            headers=headers,
            json={
                "project_id": PID,
                "locks": proposed_locks,
                "source_diff_id": diff_data["diff_id"],
                "confirmed_by": "human_ui",
            },
        )
        assert r_human_confirm.status_code == 200, r_human_confirm.text
        confirm_data = r_human_confirm.json()
        assert confirm_data["confirmed_count"] == len(proposed_locks)
        first_lock_id = confirm_data["items"][0]["lock_id"]

        # Rebalance around human locks -> 0.0 m² lock intrusion
        r_reb = client.post(
            "/api/v1/harness-cognition/design-locks/rebalance",
            headers=headers,
            json={
                "project_id": PID,
                "parcel_ref": "plot_101",
                "planning_conditions": {"max_far": 2.2, "max_height_m": 36.0},
                "target_far": 1.8,
            },
        )
        assert r_reb.status_code == 200, r_reb.text
        reb_audit = r_reb.json()["lock_compliance_audit"]
        assert reb_audit["all_locks_honored"] is True
        assert reb_audit["forbid_zone_intrusion_m2"] == 0.0
        assert reb_audit["corridor_intrusion_m2"] == 0.0
        assert reb_audit["locked_footprint_intrusion_m2"] == 0.0

        # Omitting actor on DELETE MUST be rejected (HTTP 422; no silent default to "human_ui")
        r_omit_del = client.delete(
            f"/api/v1/harness-cognition/design-locks/{first_lock_id}?project_id={PID}",
            headers=headers,
        )
        assert r_omit_del.status_code == 422

        # Agent attempt to DELETE a lock MUST return 403!
        r_agent_del = client.delete(
            f"/api/v1/harness-cognition/design-locks/{first_lock_id}?project_id={PID}&actor=agent",
            headers=headers,
        )
        assert r_agent_del.status_code == 403
        assert "HUMAN_ONLY_LOCK_SOVEREIGNTY" in r_agent_del.text

        # Human UI DELETE succeeds -> 200; missing lock -> 404
        r_human_del = client.delete(
            f"/api/v1/harness-cognition/design-locks/{first_lock_id}?project_id={PID}&actor=human_ui",
            headers=headers,
        )
        assert r_human_del.status_code == 200, r_human_del.text
        assert r_human_del.json()["deactivated"] is True

        r_missing_del = client.delete(
            f"/api/v1/harness-cognition/design-locks/lock_does_not_exist?project_id={PID}&actor=human_ui",
            headers=headers,
        )
        assert r_missing_del.status_code == 404

        # 4h. Planner Preferences CRUD
        r_pref_set = client.post(
            "/api/v1/harness-cognition/preferences",
            headers=headers,
            json={
                "project_id": PID,
                "pref_key": "preferred_layout_style",
                "pref_value": {"layout": "podium_tower", "preserve_south_plaza": True},
                "origin": "human_ui",
            },
        )
        assert r_pref_set.status_code == 200, r_pref_set.text
        r_pref_get = client.get(f"/api/v1/harness-cognition/preferences?project_id={PID}", headers=headers)
        assert r_pref_get.status_code == 200
        assert r_pref_get.json()["count"] == 1

        # 4i. Benchmark run (full 18-case deterministic ¥0) + list runs
        r_bench = client.post(
            "/api/v1/harness-cognition/benchmark/run",
            headers=headers,
            json={
                "project_id": PID,
                "mode": "deterministic",
                "seed": 42,
                "persist": True,
            },
        )
        assert r_bench.status_code == 200, r_bench.text
        bench_data = r_bench.json()
        assert bench_data["status"] == "ok"
        assert bench_data["total_cases"] == 18
        assert bench_data["total_cost_cny"] == 0.0

        r_runs = client.get(f"/api/v1/harness-cognition/benchmark/runs?project_id={PID}", headers=headers)
        assert r_runs.status_code == 200
        runs_data = r_runs.json()
        assert runs_data["count"] == 1
        assert len(runs_data["available_cases"]) == 18

        # 4j. Snapshot SHA-256 of harness-proposals.duckdb, then prove GET /overview, GET /design-locks,
        # GET /preferences, GET /benchmark/runs, AND assemble_delivery_dossier leave ALL DBs 0-byte unchanged!
        prop_sha_before = sha256(prop_db_path.read_bytes()).hexdigest()

        r_ov = client.get(f"/api/v1/harness-cognition/overview?project_id={PID}", headers=headers)
        assert r_ov.status_code == 200, r_ov.text
        ov = r_ov.json()

        # Verify exact nested contract on GET /overview
        ov_par = ov["latest_pareto"]
        assert ov_par is not None
        assert len(ov_par["frontier_candidates"]) >= 1
        assert ov_par["frontier_count"] == len(ov_par["frontier_candidates"])
        assert ov_par["evaluated_count"] == 24
        assert ov_par["hypervolume"] == ov_par["hypervolume_score"]
        assert ov_par["overlay_geojson"]["type"] == "FeatureCollection"
        ov_c0 = ov_par["frontier_candidates"][0]
        assert ov_c0["overlay_geojson"]["type"] == "FeatureCollection"
        assert len(ov_c0["overlay_geojson"]["features"]) >= 1
        for feat in ov_c0["overlay_geojson"]["features"]:
            assert feat["properties"]["layer"] == "pareto_frontier_building"
            assert feat["properties"]["kind"] == "massing_volume"
        assert len(ov_par["archetype_labels"]) >= 1

        ov_jr = ov["latest_joint_review"]
        assert ov_jr is not None
        assert ov_jr["execution_mode"] == "parallel_4_disciplines"
        assert ov_jr["max_workers"] == 4
        assert isinstance(ov_jr["conflict_codes"], list)
        assert isinstance(ov_jr["overlay_geojson"], dict)
        v5 = ov_jr["verifier5_audit"]
        assert isinstance(v5, dict)
        assert isinstance(v5["fabricated_number_count"], int)
        assert isinstance(v5["contradiction_count"], int)

        assert len(ov["active_design_locks"]) >= 2
        assert len(ov["preferences"]) == 1

        ov_bm = ov["latest_benchmark"]
        assert ov_bm is not None
        assert len(ov_bm["cases"]) == 18
        assert isinstance(ov_bm["suite_summary"], dict) and len(ov_bm["suite_summary"]) == 3
        assert isinstance(ov_bm["report_markdown"], str) and len(ov_bm["report_markdown"]) > 50
        assert isinstance(ov_bm["report_csv"], str) and len(ov_bm["report_csv"]) > 50
        assert ov_bm["mean_tool_steps"] is not None
        assert len(ov["available_cases"]) == 18

        dossier = assemble_delivery_dossier(
            engine,
            folder,
            PID,
            generate_figures=False,
        )
        assert dossier["status"] == "ok"
        cog_sum = dossier.get("cognition_review_summary")
        assert isinstance(cog_sum, dict)
        assert cog_sum["latest_pareto"] is not None
        assert len(cog_sum["latest_pareto"]["archetype_labels"]) >= 1
        assert "未生成原型" not in cog_sum["markdown_summary"]
        assert cog_sum["latest_pareto"]["archetype_labels"][0] in cog_sum["markdown_summary"]
        assert cog_sum["latest_joint_review"] is not None
        assert cog_sum["active_design_lock_count"] >= 2
        assert cog_sum["latest_benchmark"] is not None
        assert "帕累托" in cog_sum["markdown_summary"]
        assert "多工种会审" in cog_sum["markdown_summary"]

        inv_sources = {it.get("source") for it in (dossier.get("deliverables_inventory") or [])}
        assert "cognition_review" in inv_sources

        # Delete preference cleanly after immutability check
        assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_before

        r_pref_del = client.delete(
            f"/api/v1/harness-cognition/preferences/preferred_layout_style?project_id={PID}",
            headers=headers,
        )
        assert r_pref_del.status_code == 200

        # Final 0-byte SHA-256 verification on workspace.duckdb & project-materials.duckdb
        _close_engine(engine)
        assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
        assert sha256(pm_path.read_bytes()).hexdigest() == pm_sha_before
    finally:
        _close_engine(engine)


def test_protected_files_zero_byte_diff():
    res = subprocess.run(
        [
            "git",
            "diff",
            "--",
            "desktop/backend/harness_r0/kernel.py",
            "desktop/backend/harness_r1/runner.py",
            "desktop/frontend/src/components/SpatialMap3D.tsx",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert res.stdout == "", f"Protected files modified:\n{res.stdout}"


def test_centralized_parse_store_limit_uniform_dos_and_range_across_all_l6_stores(tmp_path: Path):
    from decimal import Decimal
    from desktop.backend.harness_cartography.control_unit_sheet import ControlUnitSheetStore
    from desktop.backend.harness_cartography.street_sections import StreetSectionStore
    from desktop.backend.harness_cartography.structure_diagrams import StructureDiagramStore
    from desktop.backend.harness_cartography.tool_pack import list_cartography_artifacts_ro
    from desktop.backend.harness_district.capacity_transfer import DistrictCapacityTransferStore
    from desktop.backend.harness_district.network_subdivision import NetworkSubdivisionStore
    from desktop.backend.harness_district.renewal_proforma import RenewalProFormaStore
    from desktop.backend.harness_engineering.municipal_capacity import MunicipalCapacityStore
    from desktop.backend.harness_engineering.spatial_fields import SpatialFieldSimulationStore
    from desktop.backend.harness_engineering.underground_space import UndergroundSpaceStore
    from desktop.backend.harness_engineering.vertical_grading import TerrainGradingStore
    from desktop.backend.harness_health.facility_capacity import HealthCheckAssessmentStore
    from desktop.backend.harness_health.morphology_evolution import MorphologyEpochStore
    from desktop.backend.harness_health.transit_isochrone import TransitFeedStore
    from desktop.backend.harness_health.vitality_tidal import VitalityTidalStore
    from desktop.backend.harness_planning.rural_consolidation import RuralConsolidationStore
    from desktop.backend.harness_sp1.store import StoreError, parse_store_limit

    # Direct `parse_store_limit` unit checks
    assert parse_store_limit(None) == 100
    assert parse_store_limit(None, default=30) == 30
    assert parse_store_limit(1) == 1
    assert parse_store_limit(200) == 200
    assert parse_store_limit("150") == 150
    assert parse_store_limit(10.0) == 10
    assert parse_store_limit(Decimal("25")) == 25

    bad_limits = (
        True,
        False,
        0,
        -1,
        201,
        999,
        1.5,
        float("nan"),
        float("inf"),
        Decimal("NaN"),
        Decimal("Infinity"),
        "²",
        "١٢",
        "１０",
        "9" * 5000,  # 4300-digit int() DoS blocked BEFORE int(s)
        "abc",
        "",
    )
    for bad in bad_limits:
        with pytest.raises(StoreError) as exc:
            parse_store_limit(bad)
        assert exc.value.code == "INVALID_LIMIT"
        assert exc.value.status_code == 400

    with pytest.raises(StoreError) as exc_none:
        parse_store_limit(None, default=None)
    assert exc_none.value.code == "INVALID_LIMIT"
    assert exc_none.value.status_code == 400

    # Uniform strict 400 INVALID_LIMIT (1..200) + 5000-digit DoS check across ALL L6 stores
    pid = "proj_limit_uniform"
    store_callers = [
        lambda lim: HumanDesignLockStore(tmp_path, pid).list_locks(limit=lim),
        lambda lim: PlannerPreferenceStore(tmp_path, pid).list_preferences(limit=lim),
        lambda lim: DisciplinaryReviewStore(tmp_path, pid).list_boards(limit=lim),
        lambda lim: ParetoFrontierStore(tmp_path, pid).list_studies(limit=lim),
        lambda lim: BenchmarkEvalStore(tmp_path, pid).list_runs(limit=lim),
        lambda lim: ControlUnitSheetStore(tmp_path, pid).list_sheets(limit=lim),
        lambda lim: StreetSectionStore(tmp_path, pid).list_designs(limit=lim),
        lambda lim: StructureDiagramStore(tmp_path, pid).list_layouts(limit=lim),
        lambda lim: list_cartography_artifacts_ro(tmp_path, pid, limit=lim),
        lambda lim: TransitFeedStore(tmp_path, pid).list_feeds(limit=lim),
        lambda lim: HealthCheckAssessmentStore(tmp_path, pid).list_assessments(limit=lim),
        lambda lim: VitalityTidalStore(tmp_path, pid).list_profiles(limit=lim),
        lambda lim: MorphologyEpochStore(tmp_path, pid).list_epochs(limit=lim),
        lambda lim: TerrainGradingStore(tmp_path, pid).list_plans(limit=lim),
        lambda lim: UndergroundSpaceStore(tmp_path, pid).list_studies(limit=lim),
        lambda lim: SpatialFieldSimulationStore(tmp_path, pid).list_simulations(limit=lim),
        lambda lim: MunicipalCapacityStore(tmp_path, pid).list_audits(limit=lim),
        lambda lim: DistrictCapacityTransferStore(tmp_path, pid).list_transfers(limit=lim),
        lambda lim: NetworkSubdivisionStore(tmp_path, pid).list_drafts(limit=lim),
        lambda lim: RenewalProFormaStore(tmp_path, pid).list_models(limit=lim),
        lambda lim: RuralConsolidationStore(tmp_path, pid).list_plans(limit=lim),
    ]
    for fn in store_callers:
        assert fn(200) is not None
        for bad in (0, 201, True, "²", "9" * 5000):
            with pytest.raises(StoreError) as exc_s:
                fn(bad)
            assert exc_s.value.code == "INVALID_LIMIT"
            assert exc_s.value.status_code == 400
