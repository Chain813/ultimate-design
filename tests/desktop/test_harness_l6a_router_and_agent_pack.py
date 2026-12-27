"""TDD integration & security tests for L6-A Task 4:
- `pack_global_regulations` (5 Agent Tools, ZERO planning_conditions_ledger lock/mutate tools)
- Registry catalog parity (`include_extensions=False`: 7/37, `include_extensions=True`: 10/58)
- `statutory.py` override & locked-condition injection
- All 9 upgraded/new `/api/v1/harness-planning/*` HTTP endpoints
- Figure Gallery specs (`evaluate_global_zoning_envelope`, `compare_dual_track_sunlight_audit`)
- `DeliveryDossier` statutory sync (`locked_planning_conditions`, `global_regulations_receipt`, `offsite_sunlight`, `fire_rescue_pad`)
- 0-byte SHA-256 immutability on `workspace.duckdb` and `project-materials.duckdb`.
"""
from __future__ import annotations

from hashlib import sha256
import io
import json
from pathlib import Path
from unittest.mock import patch

from docx import Document
from fastapi.testclient import TestClient
import pytest
from shapely.geometry import Point, box

from desktop.backend import main as backend_main, project_materials as pm
from desktop.backend.harness_core.tool_packs import build_default_registry
from desktop.backend.harness_core.tool_pipeline import ToolExecutionPipeline
from desktop.backend.harness_core.tool_registry import (
    AgentToolRegistry,
    ToolContext,
    verify_tool_catalog,
)
from desktop.backend.harness_delivery.dossier import assemble_delivery_dossier
from desktop.backend.harness_figures import FigureGalleryStore
from desktop.backend.harness_modeling.scene_ir import (
    SceneIRStore,
    build_scene_ir_from_project,
)
from desktop.backend.harness_planning import (
    ContextBuildingOverrideStore,
    LocalRegulationProfileStore,
    PlanningConditionsLedgerStore,
)
from desktop.backend.harness_r0 import scope as r0_scope, spatial
from desktop.backend.harness_s4.engine import (
    MassingStudyStore,
    build_default_massing_variants,
    evaluate_massing_comparison,
)
from desktop.backend.harness_sp1.store import WorkingAnchorStore
from src.core import runtime_adapter, spatial_engine_v2 as spatial_v2

PID = "l6a_task4_site"
CD_LON, CD_LAT = 104.0825, 30.6695


def _rect_wgs84(lon0: float, lat0: float, x0: float, y0: float, x1: float, y1: float) -> dict:
    """Build a WGS-84 Polygon from local metric offsets (meters) around (lon0, lat0)."""
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin_m = plane.project(Point(lon0, lat0))
    rect_m = box(origin_m.x + x0, origin_m.y + y0, origin_m.x + x1, origin_m.y + y1)
    return plane.output(rect_m)


def _make_docx(paragraphs: list[str]) -> bytes:
    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _seed_workspace_project(tmp_path: Path, monkeypatch) -> tuple[spatial_v2.SpatialEngineV2, Path, Path, str]:
    monkeypatch.setenv("UD_SESSION_TOKEN", "test-token")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)
    monkeypatch.setattr(
        backend_main,
        "_warmup_spatial_engine_bg",
        lambda: backend_main._spatial_warmup_done.set(),
    )

    engine = spatial_v2.SpatialEngineV2(tmp_path / "projects")
    engine.create_project(PID, name="L6A全球法规与规划条件集成测试", city="成都", clone_default=False)
    engine.switch_project(PID)
    monkeypatch.setattr(spatial_v2, "_ENGINE_SINGLETON", engine)
    monkeypatch.setattr(spatial_v2, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)

    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)

    # Context residential building positioned directly north of proposed site so tall south tower casts shadow on it
    ctx_bldg_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, -12, 42, 12, 54))
    parcel_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, -45, -35, 45, 35))
    boundary_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, -120, -120, 120, 120))

    db.execute(
        """
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'L6A范围', 57600.0, 104.081, 30.668, 104.084, 30.671, ST_GeomFromGeoJSON(?));
        """,
        [boundary_gj],
    )
    db.execute(
        """
        INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (101, 'L6A核心地块', 6300.0, 104.082, 30.669, 104.083, 30.670, ST_GeomFromGeoJSON(?));
        """,
        [parcel_gj],
    )
    db.execute(
        """
        INSERT INTO buildings(
            bldg_id, floor, height_m, is_historical, prop_style, hist_name, hist_batch,
            footprint_m2, min_lon, min_lat, max_lon, max_lat, geom
        )
        VALUES (
            1, 6.0, 18.0, FALSE, 'normal', '', '',
            288.0, 104.0823, 30.6698, 104.0827, 30.6700, ST_GeomFromGeoJSON(?)
        );
        """,
        [ctx_bldg_gj],
    )
    db.execute(
        """
        INSERT INTO roads(road_id, osm_id, name, fclass, level, road_type, length_m, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (
            1, 'osm_l6a_1', '南侧城市主干道', 'primary', 1, '主干路', 240.0,
            104.0815, 30.6691, 104.0835, 30.6691,
            ST_GeomFromText('LINESTRING(104.0815 30.66915, 104.0835 30.66915)')
        );
        """
    )
    db.execute("CHECKPOINT")

    ws_path = folder / "workspace.duckdb"
    engine._connections.pop(PID).close()
    ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
    engine._get_connection(PID)
    return engine, folder, ws_path, ws_sha_before


def _close_engine(engine: spatial_v2.SpatialEngineV2) -> None:
    conn = engine._connections.pop(PID, None)
    if conn is not None:
        conn.close()


# ── 1. Catalog Parity (7/37 base, 10/58 extended) & Hard Security Invariant ──


def test_catalog_parity_and_zero_ledger_mutation_tools(tmp_path: Path, monkeypatch):
    base_reg = build_default_registry(include_extensions=False)
    base_rep = verify_tool_catalog(base_reg)
    assert base_rep["ok"] is True, base_rep["issues"]
    assert base_rep["pack_count"] == 7
    assert base_rep["tool_count"] == 37

    ext_reg = build_default_registry(include_extensions=True)
    ext_rep = verify_tool_catalog(ext_reg)
    assert ext_rep["ok"] is True, ext_rep["issues"]
    assert ext_rep["pack_count"] >= 10
    assert ext_rep["tool_count"] >= 58

    pack = ext_reg.get_pack("pack_global_regulations")
    assert pack is not None
    assert pack.title == "全球规划法系与上位条件解读"
    assert pack.default_loaded_for_modes == ()

    pack_tools = ext_reg.list_tools("pack_global_regulations")
    assert {t.name for t in pack_tools} == {
        "list_global_regulation_packs",
        "evaluate_global_zoning_envelope",
        "inspect_statutory_planning_conditions",
        "compare_dual_track_sunlight_audit",
        "tag_context_building_sensitivity",
    }

    by_name = {t.name: t for t in pack_tools}
    for ro_name in (
        "list_global_regulation_packs",
        "evaluate_global_zoning_envelope",
        "inspect_statutory_planning_conditions",
        "compare_dual_track_sunlight_audit",
    ):
        assert by_name[ro_name].risk_level == "read_only"
        assert by_name[ro_name].requires_approval_in_balanced is False
    assert by_name["tag_context_building_sensitivity"].risk_level == "proposal_write"
    assert by_name["tag_context_building_sensitivity"].requires_approval_in_balanced is True

    # HARD SECURITY PROOF: ZERO tool across all 58 tools may lock, unlock, set, or save planning_conditions_ledger
    forbidden_substrings = (
        "lock_planning_conditions",
        "unlock_planning_conditions",
        "set_planning_conditions",
        "save_planning_conditions",
        "extract_planning_conditions_draft",
    )
    all_names = [t.name for t in ext_reg.list_tools()]
    assert len(all_names) >= 58
    for name in all_names:
        low = name.lower()
        for bad in forbidden_substrings:
            assert bad not in low, f"Forbidden planning_conditions_ledger write tool registered: {name}"

    # Execute inspect_statutory_planning_conditions in auto_sandbox with include_material_preview=True:
    # MUST NOT create drafts, MUST NOT lock, and MUST leave project-materials.duckdb 0-byte unchanged!
    engine, folder, ws_path, ws_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    try:
        raw_docx = _make_docx([
            "成都市规划条件通知书（测试样本）",
            "用地代码：R21；容积率不大于 2.20；建筑密度不超过 30%；绿地率不低于 35%；建筑限高 24 米；建筑退规划道路红线不少于 8 米。",
            "本地块纳入旧区改建范围。",
        ])
        pm.access(engine, PID, upload=("规划条件通知书.docx", raw_docx))
        pm_path = folder / pm.DB
        pm_sha_before = sha256(pm_path.read_bytes()).hexdigest()

        pipeline = ToolExecutionPipeline(ext_reg)
        agent_tools = AgentToolRegistry(ext_reg, mode="parcel_massing")
        agent_tools.load_pack("pack_global_regulations")
        snap = agent_tools.capture_turn_snapshot()
        ctx = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="auto_sandbox",
            agent_tools=agent_tools,
        )

        res = pipeline.execute(
            "inspect_statutory_planning_conditions",
            {"include_material_preview": True},
            ctx,
            turn_snapshot=snap,
        )
        assert res["guard_decision"] == "approve"
        assert res["status"] == "ok"
        payload = res["result"]
        assert payload["outbound_bytes"] == 0
        assert payload["locked"] is None
        assert payload["latest_draft"] is None
        assert payload["material_preview"]["status"] == "ok"
        assert payload["material_preview"]["outbound_bytes"] == 0
        assert payload["material_preview"]["conditions"]["max_far"] == 2.2
        assert payload["material_preview"]["conditions"]["max_height_m"] == 24.0

        # Ledger MUST stay completely empty (no draft, no lock)!
        ledger = PlanningConditionsLedgerStore(folder, PID)
        assert ledger.get_locked() is None
        assert ledger.get_latest_draft() is None

        # 0-byte immutability on project-materials.duckdb and workspace.duckdb
        assert sha256(pm_path.read_bytes()).hexdigest() == pm_sha_before
        _close_engine(engine)
        assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
    finally:
        _close_engine(engine)


# ── 2. ToolExecutionPipeline Execution of All Pack Tools + `statutory.py` Injection ──


def test_pack_global_regulations_pipeline_figures_and_statutory_injection(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    try:
        reg = build_default_registry(include_extensions=True)
        pipeline = ToolExecutionPipeline(reg)
        agent_tools = AgentToolRegistry(reg, mode="parcel_massing")
        agent_tools.load_pack("pack_global_regulations")
        snap = agent_tools.capture_turn_snapshot()

        # Seed a human-locked statutory planning condition & SceneIR for Track-2
        PlanningConditionsLedgerStore(folder, PID).lock_conditions(
            conditions={
                "landuse_code": "R21",
                "max_far": 2.0,
                "max_height_m": 24.0,
                "min_setback_m": 10.0,
                "is_old_city_renewal": True,
            },
            note="人工锁定控规上限",
            locked_by="human_ui",
        )
        LocalRegulationProfileStore(folder, PID).save_profile("cn_southwest_mountain")

        ir = build_scene_ir_from_project(engine, folder, PID, variant="A", title="L6A双轨对比场景")
        ir_dict = ir.to_dict() if hasattr(ir, "to_dict") else ir
        saved_ir = SceneIRStore(folder, PID).save_scene(ir_dict)
        scene_id = saved_ir.get("scene_id") or ir_dict.get("scene_id")

        # Put a proposed massing building into ctx.extra["last_massing_eval"]
        prop_poly = _rect_wgs84(CD_LON, CD_LAT, -18, 0, 18, 16)
        parcel_poly = _rect_wgs84(CD_LON, CD_LAT, -45, -35, 45, 35)
        last_massing_eval = {
            "parcel_geometry": parcel_poly,
            "comparison": {
                "variant_a": {
                    "features": {
                        "type": "FeatureCollection",
                        "features": [{
                            "type": "Feature",
                            "geometry": prop_poly,
                            "properties": {
                                "op": "massing",
                                "feature_ref": "prop_tower_1",
                                "height_m": 36.0,
                                "floors": 12,
                            },
                        }],
                    },
                    "metrics": {
                        "far": 2.6,
                        "max_height_m": 36.0,
                    },
                },
            },
        }

        # 2a. Balanced preset MUST ask before `tag_context_building_sensitivity`
        ctx_bal = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="balanced",
            agent_tools=agent_tools,
            extra={"last_massing_eval": last_massing_eval, "last_scene_id": scene_id},
        )
        ask_res = pipeline.execute(
            "tag_context_building_sensitivity",
            {"overrides": [{"building_id": "ws_bldg_1", "sensitivity": "commercial_exempt", "note": "临街商业"}]},
            ctx_bal,
            turn_snapshot=snap,
        )
        assert ask_res["guard_decision"] == "ask"
        assert ContextBuildingOverrideStore(folder, PID).list_overrides() == []

        # 2b. Execute all 4 read_only + 1 proposal_write tools in auto_sandbox
        ctx = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="auto_sandbox",
            agent_tools=agent_tools,
            extra={"last_massing_eval": last_massing_eval, "last_scene_id": scene_id},
        )

        # Tool 1: list_global_regulation_packs
        list_res = pipeline.execute("list_global_regulation_packs", {}, ctx, turn_snapshot=snap)
        assert list_res["status"] == "ok", list_res
        assert len(list_res["result"]["packs"]) == 12
        assert list_res["result"]["active_pack_id"] == "cn_southwest_mountain"
        assert list_res["result"]["recommended_pack_id"] == "cn_southwest_mountain"

        # Tool 2: evaluate_global_zoning_envelope (honors locked conditions + auto-records PNG+SVG figure)
        eval_res = pipeline.execute(
            "evaluate_global_zoning_envelope",
            {"front_road_width_m": 24.0},
            ctx,
            turn_snapshot=snap,
        )
        assert eval_res["status"] in ("ok", "blocked"), eval_res
        assert eval_res["result"]["pack_id"] == "cn_southwest_mountain"
        assert len(eval_res["result"]["operator_results"]) == 9
        assert eval_res["result"]["locked_conditions_meta"]["locked_active"] is True
        assert eval_res["result"].get("figure") is not None
        assert eval_res["result"]["figure"]["has_svg"] is True

        # Tool 5: tag_context_building_sensitivity (writes ONLY to context_building_overrides)
        tag_res = pipeline.execute(
            "tag_context_building_sensitivity",
            {"overrides": [{"building_id": "ws_bldg_1", "sensitivity": "special_sensitive", "note": "托幼建筑"}]},
            ctx,
            turn_snapshot=snap,
        )
        assert tag_res["status"] == "ok", tag_res
        saved_ov = ContextBuildingOverrideStore(folder, PID).get_overrides_map()
        assert saved_ov["ws_bldg_1"]["sensitivity"] == "special_sensitive"
        assert saved_ov["ws_bldg_1"]["verified_by"] == "agent_proposal_approved"
        # Ledger untouched (still locked at revision 1 by human_ui)
        assert PlanningConditionsLedgerStore(folder, PID).get_locked()["revision"] == 1
        assert PlanningConditionsLedgerStore(folder, PID).get_locked()["locked_by"] == "human_ui"

        # Tool 4: compare_dual_track_sunlight_audit (Track-1 + Track-2 + process figure)
        cmp_res = pipeline.execute(
            "compare_dual_track_sunlight_audit",
            {"scene_id": scene_id, "step_minutes": 30},
            ctx,
            turn_snapshot=snap,
        )
        assert cmp_res["status"] in ("ok", "blocked"), cmp_res
        assert cmp_res["result"]["track1_25d"]["old_city_relaxation_applied"] is True
        assert cmp_res["result"]["track2_3d"] is not None
        assert cmp_res["result"]["comparison"] is not None
        assert cmp_res["result"]["comparison"]["matched_building_count"] >= 1, cmp_res["result"]["comparison"]
        assert cmp_res["result"]["comparison"]["status"] != "insufficient_data", cmp_res["result"]["comparison"]
        assert cmp_res["result"].get("figure") is not None

        # Verify both figures exist in FigureGalleryStore with PNG + SVG
        figs = FigureGalleryStore(folder, PID).list_figures()
        fig_tools = {f["source_tool"] for f in figs}
        assert "evaluate_global_zoning_envelope" in fig_tools
        assert "compare_dual_track_sunlight_audit" in fig_tools

        # Statutory pack injection: check_sunlight_and_fire & check_planning_rules_and_rag
        sf_tool = pipeline.execute("check_sunlight_and_fire", {"source": "last_massing"}, ctx, turn_snapshot=snap)
        assert sf_tool["status"] in ("ok", "blocked"), sf_tool
        assert sf_tool["result"]["old_city_relaxation_applied"] is True
        assert sf_tool["result"]["locked_conditions_meta"]["locked_active"] is True
        offsite_rows = (sf_tool["result"].get("offsite_sunlight") or {}).get("buildings") or []
        assert any(
            r["building_id"] == "ws_bldg_1" and r["sensitivity"] == "special_sensitive"
            for r in offsite_rows
        ), offsite_rows

        rag_tool = pipeline.execute(
            "check_planning_rules_and_rag",
            {
                "skill_id": "massing_study",
                "metrics": {"height_m": 36.0, "far": 2.6},
                "planning_conditions": {"max_height_m": 80.0, "max_far": 5.0},
            },
            ctx,
            turn_snapshot=snap,
        )
        assert rag_tool["status"] == "blocked", rag_tool
        assert rag_tool["result"]["locked_conditions_meta"]["locked_active"] is True
        assert "max_height_m" in rag_tool["result"]["locked_conditions_meta"]["clamped_fields"]
        assert "max_far" in rag_tool["result"]["locked_conditions_meta"]["clamped_fields"]

        _close_engine(engine)
        assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
    finally:
        _close_engine(engine)


# ── 3. All 9 `/api/v1/harness-planning/*` HTTP Routes + Immutability + DeliveryDossier ──


def test_harness_planning_l6a_http_endpoints_and_delivery_dossier_sync(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before = _seed_workspace_project(tmp_path, monkeypatch)

    raw_docx = _make_docx([
        "自然资源和规划局 规划条件通知书",
        "一、用地代码：R21。",
        "二、容积率不大于 2.20，建筑密度不超过 30%，绿地率不低于 35%。",
        "三、建筑限高 24 米，建筑退规划道路红线不少于 8 米。",
        "四、本地块属于城市更新旧改及旧区改建项目。",
    ])
    pm.access(engine, PID, upload=("规划条件通知书.docx", raw_docx))
    pm_path = folder / pm.DB
    pm_sha_before = sha256(pm_path.read_bytes()).hexdigest()

    app = backend_main.create_app()
    try:
        # Unauthorized requests MUST be rejected with 401/403
        with TestClient(app) as anon:
            assert anon.get("/api/v1/harness-planning/regulations/packs", params={"project_id": PID}).status_code in (401, 403)
            assert anon.get("/api/v1/harness-planning/conditions", params={"project_id": PID}).status_code in (401, 403)
            assert anon.post("/api/v1/harness-planning/conditions/lock", json={"project_id": PID, "conditions": {}}).status_code in (401, 403)

        with TestClient(app, headers={"X-UD-Token": "test-token"}) as client:
            backend_main._spatial_warmup_done.wait(10.0)
            _close_engine(engine)
            ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
            engine._get_connection(PID)

            # 1. GET /regulations/packs
            r_packs = client.get("/api/v1/harness-planning/regulations/packs", params={"project_id": PID})
            assert r_packs.status_code == 200, r_packs.text
            packs_data = r_packs.json()
            assert packs_data["project_id"] == PID
            assert len(packs_data["packs"]) == 12
            assert packs_data["recommended_pack_id"] == "cn_southwest_mountain"
            assert packs_data["active_pack_id"] == "cn_southwest_mountain"
            assert packs_data["hemisphere"] == "northern"
            assert packs_data["site_latitude_deg"] == pytest.approx(CD_LAT, abs=0.05)

            # 2. POST /regulations/profile
            r_prof = client.post(
                "/api/v1/harness-planning/regulations/profile",
                json={
                    "project_id": PID,
                    "pack_id": "jp_bsa_slant_shadow",
                    "custom_overrides": {"setback_lot_b0_m": 6.0},
                },
            )
            assert r_prof.status_code == 200, r_prof.text
            prof_data = r_prof.json()
            assert prof_data["project_id"] == PID
            assert prof_data["profile"]["pack_id"] == "jp_bsa_slant_shadow"
            assert prof_data["effective_pack"]["parameters"]["setback_lot_b0_m"] == 6.0

            # Confirm GET /regulations/packs reflects saved profile
            r_packs2 = client.get("/api/v1/harness-planning/regulations/packs", params={"project_id": PID})
            assert r_packs2.status_code == 200
            assert r_packs2.json()["active_pack_id"] == "jp_bsa_slant_shadow"

            # 3. GET /conditions (initially empty)
            r_cond0 = client.get("/api/v1/harness-planning/conditions", params={"project_id": PID})
            assert r_cond0.status_code == 200, r_cond0.text
            c0 = r_cond0.json()
            assert c0["locked"] is None
            assert c0["latest_draft"] is None
            assert c0["history_count"] == 0
            assert c0["context_overrides"] == []

            # 4. POST /conditions/extract (saves draft ONLY, NEVER locks!)
            r_ext = client.post(
                "/api/v1/harness-planning/conditions/extract",
                json={"project_id": PID, "save_draft": True},
            )
            assert r_ext.status_code == 200, r_ext.text
            ext_data = r_ext.json()
            assert ext_data["status"] == "ok"
            assert ext_data["outbound_bytes"] == 0
            assert ext_data["scanned_materials"] == 1
            assert ext_data["matched_field_count"] >= 6
            assert ext_data["conditions"]["max_far"] == 2.2
            assert ext_data["conditions"]["max_height_m"] == 24.0
            assert ext_data["conditions"]["is_old_city_renewal"] is True
            assert ext_data["draft"]["status"] == "draft"

            r_cond1 = client.get("/api/v1/harness-planning/conditions", params={"project_id": PID}).json()
            assert r_cond1["locked"] is None
            assert r_cond1["latest_draft"]["revision"] == 1

            # 5. POST /conditions/lock (Human UI action)
            r_lock = client.post(
                "/api/v1/harness-planning/conditions/lock",
                json={
                    "project_id": PID,
                    "conditions": ext_data["conditions"],
                    "provenance": ext_data["provenance"],
                    "note": "规划师已逐条核对规划条件通知书",
                },
            )
            assert r_lock.status_code == 200, r_lock.text
            lock_data = r_lock.json()
            assert lock_data["locked"]["status"] == "locked"
            assert lock_data["locked"]["revision"] == 2
            assert lock_data["locked"]["locked_by"] == "human_ui"
            assert lock_data["history_count"] == 2

            # 6. POST /regulations/evaluate (strict GlobalRegulationEvaluateRequest contract!)
            prop_bldg = {
                "id": "prop_highrise_1",
                "name": "拟建高层1号楼",
                "geometry": _rect_wgs84(CD_LON, CD_LAT, -18, 0, 18, 16),
                "height_m": 42.0,
                "floors": 14,
                "is_residential": True,
            }
            parcel_poly = _rect_wgs84(CD_LON, CD_LAT, -45, -35, 45, 35)
            # Confirm extra fields (e.g. legacy `parcels` / `include_workspace_context`) are strictly rejected with 422
            bad_eval = client.post(
                "/api/v1/harness-planning/regulations/evaluate",
                json={
                    "project_id": PID,
                    "parcels": [{"parcel_id": "plot_101", "geometry": parcel_poly}],
                    "include_workspace_context": True,
                },
            )
            assert bad_eval.status_code == 422

            r_eval = client.post(
                "/api/v1/harness-planning/regulations/evaluate",
                json={
                    "project_id": PID,
                    "buildings": [prop_bldg],
                    "parcel_boundary": parcel_poly,
                    "front_road_width_m": 24.0,
                    "persist": True,
                },
            )
            assert r_eval.status_code == 200, r_eval.text
            eval_data = r_eval.json()
            assert eval_data["pack_id"] == "jp_bsa_slant_shadow"
            assert eval_data["summary"]["total_operators"] == 9
            assert eval_data["summary"]["total"] == 9
            assert "ok_count" in eval_data["summary"] and "ok" in eval_data["summary"]
            assert "blocked_count" in eval_data["summary"] and "blocked" in eval_data["summary"]
            assert "insufficient_data_count" in eval_data["summary"] and "insufficient_data" in eval_data["summary"]
            assert len(eval_data["operator_results"]) == 9
            assert eval_data["locked_conditions_meta"]["locked_active"] is True
            assert eval_data["locked_conditions_meta"]["locked_revision"] == 2
            assert eval_data["receipt_id"]
            assert eval_data.get("figure") is not None

            # 7. POST /context-buildings/override
            r_ov = client.post(
                "/api/v1/harness-planning/context-buildings/override",
                json={
                    "project_id": PID,
                    "overrides": [
                        {"building_id": "ws_bldg_1", "sensitivity": "special_sensitive", "note": "周边托幼园"}
                    ],
                },
            )
            assert r_ov.status_code == 200, r_ov.text
            ov_data = r_ov.json()
            assert ov_data["updated_count"] == 1
            assert any(
                item["building_id"] == "ws_bldg_1" and item["sensitivity"] == "special_sensitive"
                for item in ov_data["context_overrides"]
            )

            # 8. POST /sunlight-fire (upgraded with off-site non-worsening + fire rescue pad + locked conditions)
            r_sf = client.post(
                "/api/v1/harness-planning/sunlight-fire",
                json={
                    "project_id": PID,
                    "buildings": [prop_bldg],
                    "parcel_boundary": parcel_poly,
                    "include_workspace_buildings": True,
                    "standard_day": "dahan",
                    "untagged_context_policy": "conservative_residential",
                    "is_old_city_renewal": False,  # Locked is_old_city_renewal=True MUST override!
                    "check_offsite_impact": True,
                    "check_fire_rescue_pad": True,
                    "persist": True,
                },
            )
            assert r_sf.status_code == 200, r_sf.text
            sf_data = r_sf.json()
            assert sf_data["old_city_relaxation_applied"] is True
            assert sf_data["locked_conditions_meta"]["locked_active"] is True
            assert "is_old_city_renewal" in sf_data["locked_conditions_meta"]["clamped_fields"]
            assert sf_data["offsite_sunlight"] is not None
            assert sf_data["offsite_sunlight"]["checked_count"] >= 1
            assert any(
                b["building_id"] == "ws_bldg_1" and b["sensitivity"] == "special_sensitive"
                for b in sf_data["offsite_sunlight"]["buildings"]
            )
            assert sf_data["fire_rescue_pad"] is not None
            assert sf_data["fire_rescue_pad"]["applicable_highrise_count"] == 1

            # Verify DeliveryDossier surfaces locked_planning_conditions + L6-A statutory summaries!
            dossier = assemble_delivery_dossier(engine, folder, PID, generate_figures=False)
            stat_sum = dossier["statutory_summary"]
            assert stat_sum["locked_planning_conditions"] is not None
            assert stat_sum["locked_planning_conditions"]["max_far"] == 2.2
            assert stat_sum["locked_planning_conditions"]["max_height_m"] == 24.0
            assert stat_sum["locked_conditions_revision"] == 2
            assert stat_sum["global_regulations_receipt"] is not None
            assert stat_sum["global_regulations_receipt"]["summary"]["pack_id"] == "jp_bsa_slant_shadow"
            assert stat_sum["offsite_sunlight"] is not None
            assert stat_sum["fire_rescue_pad"] is not None

            # 9. POST /conditions/unlock
            r_unlock = client.post(
                "/api/v1/harness-planning/conditions/unlock",
                json={"project_id": PID, "note": "人工解除锁定以便对比探索"},
            )
            assert r_unlock.status_code == 200, r_unlock.text
            unlock_data = r_unlock.json()
            assert unlock_data["locked"] is None
            assert unlock_data["unlocked"]["status"] == "unlocked"
            assert unlock_data["history_count"] == 3

            # Verify 0-byte SHA-256 immutability on BOTH workspace.duckdb AND project-materials.duckdb
            assert sha256(pm_path.read_bytes()).hexdigest() == pm_sha_before
            _close_engine(engine)
            assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
            engine._get_connection(PID)
    finally:
        _close_engine(engine)


# ── 4. Spec Gap 1: Real MassingStudy + SceneIR Dual-Track ID Alignment & Override Injection ──


def test_dual_track_sunlight_real_study_id_alignment_and_override_injection(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    try:
        parcel_poly = _rect_wgs84(CD_LON, CD_LAT, -45, -35, 45, 35)
        cond = {"max_far": 2.4, "max_height_m": 24.0, "min_setback_m": 6.0, "max_density_pct": 35.0}
        defaults = build_default_massing_variants(cond)
        comp = evaluate_massing_comparison(
            engine,
            PID,
            parcel_poly,
            "plot_101",
            "L6A核心地块",
            cond,
            defaults["variant_a"],
            defaults["variant_b"],
            origin="human",
            include_rag=False,
            project_dir=folder,
        )
        saved_study = MassingStudyStore(folder, PID).save_study(
            parcel_ref="plot_101",
            parcel_name="L6A核心地块",
            origin="human",
            conditions=comp["conditions"],
            comparison=comp,
            register_tree=False,
            selected_variant="A",
        )
        study_id = saved_study["study_id"]

        # Build real SceneIR from saved MassingStudy (`prop_<ref>`) + workspace buildings (`ex_1`)
        ir = build_scene_ir_from_project(engine, folder, PID, variant="A", massing_study_id=study_id, title="真实双轨对齐场景")
        ir_dict = ir.to_dict() if hasattr(ir, "to_dict") else ir
        saved_ir = SceneIRStore(folder, PID).save_scene(ir_dict)
        scene_id = saved_ir.get("scene_id") or ir_dict.get("scene_id")
        scene_before = SceneIRStore(folder, PID).get_scene(scene_id)

        # Case A: default residential context -> both proposed (`prop_mass_*` <-> `mass_*`) AND context (`ex_1` <-> `ws_bldg_1`) match!
        reg = build_default_registry(include_extensions=True)
        pipeline = ToolExecutionPipeline(reg)
        agent_tools = AgentToolRegistry(reg, mode="parcel_massing")
        agent_tools.load_pack("pack_global_regulations")
        snap = agent_tools.capture_turn_snapshot()
        ctx = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="auto_sandbox",
            agent_tools=agent_tools,
        )

        cmp_all = pipeline.execute(
            "compare_dual_track_sunlight_audit",
            {"source": "saved_study", "study_id": study_id, "scene_id": scene_id, "step_minutes": 30},
            ctx,
            turn_snapshot=snap,
        )
        assert cmp_all["status"] in ("ok", "blocked"), cmp_all
        comparison = cmp_all["result"]["comparison"]
        assert comparison["matched_building_count"] >= 2, comparison
        assert comparison["status"] != "insufficient_data", comparison

        # Case B: mark `ws_bldg_1` as `commercial_exempt` -> Track-2 MUST honor override in-memory without mutating stored SceneIR!
        ContextBuildingOverrideStore(folder, PID).upsert_overrides(
            [{"building_id": "ws_bldg_1", "sensitivity": "commercial_exempt", "note": "商业豁免"}],
            verified_by="human_ui",
        )
        cmp_exempt = pipeline.execute(
            "compare_dual_track_sunlight_audit",
            {"source": "saved_study", "study_id": study_id, "scene_id": scene_id, "step_minutes": 30},
            ctx,
            turn_snapshot=snap,
        )
        assert cmp_exempt["status"] in ("ok", "blocked"), cmp_exempt
        assert cmp_exempt["result"]["comparison"]["matched_building_count"] >= 1, cmp_exempt["result"]["comparison"]
        assert cmp_exempt["result"]["comparison"]["status"] != "insufficient_data"
        t2_offsite_rows = (cmp_exempt["result"]["track2_3d"].get("offsite_sunlight_3d") or {}).get("buildings") or []
        assert all(r["building_id"] not in ("ws_bldg_1", "ex_1", "1") for r in t2_offsite_rows), t2_offsite_rows

        # Persisted SceneIR MUST remain unmodified
        assert SceneIRStore(folder, PID).get_scene(scene_id) == scene_before

        _close_engine(engine)
        assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
    finally:
        _close_engine(engine)


# ── 5. Spec Gap 2: Locked Planning Conditions Enforced in S4 Tools (`editing_massing.py`) & `routers/harness_s4.py` ──


def test_locked_planning_conditions_enforced_in_s4_tools_and_router(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    try:
        PlanningConditionsLedgerStore(folder, PID).lock_conditions(
            conditions={
                "landuse_code": "R21",
                "max_far": 1.2,
                "max_height_m": 18.0,
                "min_setback_m": 10.0,
                "is_old_city_renewal": True,
            },
            note="严控上限回归测试",
            locked_by="human_ui",
        )

        reg = build_default_registry(include_extensions=True)
        pipeline = ToolExecutionPipeline(reg)
        agent_tools = AgentToolRegistry(reg, mode="parcel_massing")
        snap = agent_tools.capture_turn_snapshot()

        # 5a. `optimize_s4_massing_params` with relaxed LLM conditions MUST enforce locked bounds!
        ctx = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="auto_sandbox",
            agent_tools=agent_tools,
        )
        opt_res = pipeline.execute(
            "optimize_s4_massing_params",
            {
                "parcel_ref": "plot_101",
                "conditions": {"max_far": 5.0, "max_height_m": 90.0, "min_setback_m": 2.0},
                "initial_params": {
                    "layout_type": "courtyard",
                    "main_floors": 10,
                    "stepped_high_floors": 12,
                    "floor_height_m": 3.5,
                    "setback_m": 3.0,
                    "coverage_target_pct": 42.0,
                    "green_open_ratio_pct": 25.0,
                },
                "check_sunlight_fire": True,
                "max_candidates": 24,
            },
            ctx,
            turn_snapshot=snap,
        )
        assert opt_res["status"] in ("ok", "blocked"), opt_res
        opt_payload = opt_res["result"]
        lmeta = opt_payload.get("locked_conditions_meta") or {}
        assert lmeta.get("locked_active") is True, opt_payload
        assert lmeta.get("locked_condition_enforced") is True, opt_payload
        assert {"max_far", "max_height_m", "min_setback_m"} <= set(lmeta.get("clamped_fields") or [])
        best_m = opt_payload.get("best_metrics") or {}
        if opt_res["status"] == "ok":
            assert best_m["far"] <= 1.2 + 1e-6
            assert best_m["max_height_m"] <= 18.0 + 1e-6
            assert best_m["actual_min_setback_m"] >= 10.0 - 1e-6
        else:
            # Even if blocked, a candidate exceeding locked bounds must have violations > 0
            if best_m.get("far", 0) > 1.2 or best_m.get("max_height_m", 0) > 18.0:
                assert opt_payload["after"]["mass_violations"] >= 1

        # 5b. `evaluate_s4_massing` with `ctx.engine=None` MUST STILL enforce locked bounds via `project_dir`!
        _close_engine(engine)  # Ensure read-only workspace access cleanly works with engine=None
        ctx_no_engine = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=None,
            permission_preset="auto_sandbox",
            agent_tools=agent_tools,
        )
        eval_res = pipeline.execute(
            "evaluate_s4_massing",
            {
                "parcel_ref": "plot_101",
                "conditions": {"max_far": 5.0, "max_height_m": 90.0, "min_setback_m": 2.0},
                "variant_a": {
                    "layout_type": "courtyard",
                    "main_floors": 9,
                    "stepped_high_floors": 9,
                    "floor_height_m": 3.5,
                    "setback_m": 3.0,
                    "coverage_target_pct": 35.0,
                },
                "include_rag": False,
            },
            ctx_no_engine,
            turn_snapshot=snap,
        )
        assert eval_res["status"] == "blocked", eval_res
        eval_payload = eval_res["result"]
        assert (eval_payload.get("locked_conditions_meta") or {}).get("locked_condition_enforced") is True
        assert "max_height_m" in (eval_payload.get("locked_conditions_meta") or {}).get("clamped_fields", [])
        assert eval_payload["conditions"]["max_far"] == 1.2
        assert eval_payload["conditions"]["max_height_m"] == 18.0
        assert eval_payload["conditions"]["min_setback_m"] == 10.0

        # 5c. `save_s4_massing_study` with `ctx.engine=None` enforces locked conditions and exposes meta
        save_res = pipeline.execute(
            "save_s4_massing_study",
            {
                "parcel_ref": "plot_101",
                "conditions": {"max_far": 5.0, "max_height_m": 90.0, "min_setback_m": 2.0},
                "variant_a": {
                    "layout_type": "courtyard",
                    "main_floors": 3,
                    "stepped_high_floors": 3,
                    "floor_height_m": 3.2,
                    "setback_m": 10.0,
                    "coverage_target_pct": 25.0,
                },
                "register_tree": False,
            },
            ctx_no_engine,
            turn_snapshot=snap,
        )
        assert save_res["status"] == "ok", save_res
        assert (save_res["result"].get("locked_conditions_meta") or {}).get("locked_condition_enforced") is True

        # Re-open engine connection for HTTP router checks
        engine._get_connection(PID)
        app = backend_main.create_app()
        with TestClient(app, headers={"X-UD-Token": "test-token"}) as client:
            backend_main._spatial_warmup_done.wait(10.0)

            # 5d. POST /api/v1/harness-s4/evaluate clamps defaults & enforces locked bounds
            r_s4_eval = client.post(
                "/api/v1/harness-s4/evaluate",
                json={
                    "project_id": PID,
                    "parcel_ref": "plot_101",
                    "conditions": {"max_far": 5.0, "max_height_m": 90.0, "min_setback_m": 2.0},
                    "auto_repair": False,
                },
            )
            assert r_s4_eval.status_code == 200, r_s4_eval.text
            s4_eval_data = r_s4_eval.json()
            assert s4_eval_data["locked_conditions_meta"]["locked_condition_enforced"] is True
            assert s4_eval_data["conditions"]["max_far"] == 1.2
            assert s4_eval_data["conditions"]["max_height_m"] == 18.0
            assert s4_eval_data["conditions"]["min_setback_m"] == 10.0
            assert s4_eval_data["variant_a"]["metrics"]["max_height_m"] <= 18.0 + 1e-6

            # 5e. POST /api/v1/harness-s4/propose-ai enforces locked bounds in BOTH LLM prompt AND evaluation!
            monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-l6a-key")
            with patch("http.client.HTTPSConnection") as https:
                resp = https.return_value.getresponse.return_value
                resp.status = 200
                resp.read.return_value = json.dumps({
                    "model": "deepseek-chat",
                    "usage": {"prompt_tokens": 120, "completion_tokens": 90, "total_tokens": 210},
                    "choices": [{
                        "message": {
                            "content": json.dumps({
                                "variant_a": {
                                    "layout_type": "courtyard",
                                    "orientation_deg": 0,
                                    "setback_m": 3.0,
                                    "podium_floors": 2,
                                    "main_floors": 9,
                                    "stepped_high_floors": 10,
                                    "floor_height_m": 3.5,
                                    "coverage_target_pct": 38.0,
                                    "green_open_ratio_pct": 35.0,
                                    "program_mix": {"residential_pct": 50, "commercial_pct": 30, "public_service_pct": 20},
                                    "rationale": "围合院落组织公共绿院。",
                                },
                                "variant_b": {
                                    "layout_type": "point_towers",
                                    "orientation_deg": 15,
                                    "setback_m": 10.5,
                                    "podium_floors": 1,
                                    "main_floors": 3,
                                    "stepped_high_floors": 4,
                                    "floor_height_m": 3.2,
                                    "coverage_target_pct": 24.0,
                                    "green_open_ratio_pct": 40.0,
                                    "program_mix": {"residential_pct": 60, "commercial_pct": 20, "public_service_pct": 20},
                                    "rationale": "点式布局打通南北通风廊道。",
                                },
                            }, ensure_ascii=False)
                        }
                    }],
                }).encode("utf-8")

                r_ai = client.post(
                    "/api/v1/harness-s4/propose-ai",
                    json={
                        "project_id": PID,
                        "parcel_ref": "plot_101",
                        "conditions": {"max_far": 5.0, "max_height_m": 90.0, "min_setback_m": 2.0},
                        "design_goal": "测试锁定上限",
                        "auto_repair": False,
                        "allow_remote_summary": True,
                        "public_data_confirmed": True,
                    },
                )
                assert r_ai.status_code == 200, r_ai.text
                ai_data = r_ai.json()
                assert ai_data["locked_conditions_meta"]["locked_condition_enforced"] is True
                assert ai_data["conditions"]["max_far"] == 1.2
                assert ai_data["conditions"]["max_height_m"] == 18.0
                assert ai_data["conditions"]["min_setback_m"] == 10.0
                # Variant A (10 floors = 35.0m > 18m, setback 3m < 10m) MUST be blocked!
                assert ai_data["variant_a"]["status"] == "blocked"
                # Wire payload sent to DeepSeek MUST contain clamped planning_conditions (18.0 / 1.2 / 10.0), NOT 90.0 / 5.0 / 2.0!
                sent_req = json.loads(https.return_value.request.call_args[0][2].decode("utf-8"))
                sent_user = json.loads(sent_req["messages"][1]["content"])
                assert sent_user["planning_conditions"]["max_far"] == 1.2
                assert sent_user["planning_conditions"]["max_height_m"] == 18.0
                assert sent_user["planning_conditions"]["min_setback_m"] == 10.0

                # With auto_repair=True, Variant A is bounded-repaired strictly inside locked limits
                r_ai_repaired = client.post(
                    "/api/v1/harness-s4/propose-ai",
                    json={
                        "project_id": PID,
                        "parcel_ref": "plot_101",
                        "conditions": {"max_far": 5.0, "max_height_m": 90.0, "min_setback_m": 2.0},
                        "design_goal": "测试锁定上限自动收敛",
                        "auto_repair": True,
                        "allow_remote_summary": True,
                        "public_data_confirmed": True,
                    },
                )
                assert r_ai_repaired.status_code == 200, r_ai_repaired.text
                ai_rep_data = r_ai_repaired.json()
                assert ai_rep_data["locked_conditions_meta"]["locked_condition_enforced"] is True
                assert ai_rep_data["variant_a"]["metrics"]["max_height_m"] <= 18.0 + 1e-6
                assert ai_rep_data["variant_a"]["metrics"]["actual_min_setback_m"] >= 10.0 - 1e-6
                assert ai_rep_data["variant_a"]["metrics"]["far"] <= 1.2 + 1e-6

        _close_engine(engine)
        assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
    finally:
        _close_engine(engine)


# ── 6. Spec Gap 3: Strictly 0-Byte Immutable `harness-proposals.duckdb` on All Read Methods & `inspect` Tool ──


def test_readonly_stores_and_inspect_tool_zero_byte_proposals_db_immutability(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    try:
        # Upload a material so project-materials.duckdb exists
        raw_docx = _make_docx([
            "规划条件通知书（只读测试）",
            "用地代码：R21；容积率不大于 2.0；建筑限高 24 米。",
        ])
        pm.access(engine, PID, upload=("只读规划条件.docx", raw_docx))
        pm_path = folder / pm.DB
        pm_sha_before = sha256(pm_path.read_bytes()).hexdigest()

        # Pre-create `harness-proposals.duckdb` WITHOUT `planning_conditions_ledger`,
        # `context_building_overrides`, or `local_regulation_profiles` tables!
        WorkingAnchorStore(folder, PID).create(
            kind="gate",
            label="现状入口点",
            geometry={"type": "Point", "coordinates": [CD_LON, CD_LAT]},
        )
        prop_db_path = folder / "harness-proposals.duckdb"
        assert prop_db_path.is_file()
        prop_sha_before = sha256(prop_db_path.read_bytes()).hexdigest()

        # 1. Direct store read methods MUST NOT run DDL or mutate `harness-proposals.duckdb`!
        ledger = PlanningConditionsLedgerStore(folder, PID)
        assert ledger.get_locked() is None
        assert ledger.get_latest_draft() is None
        assert ledger.get_state() == {
            "project_id": PID,
            "locked": None,
            "latest_draft": None,
            "history_count": 0,
        }
        assert ContextBuildingOverrideStore(folder, PID).list_overrides() == []
        assert LocalRegulationProfileStore(folder, PID).get_profile() is None
        assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_before

        # 2. `inspect_statutory_planning_conditions` tool (with skip_ledger_write=True isolating tool handler)
        reg = build_default_registry(include_extensions=True)
        pipeline = ToolExecutionPipeline(reg)
        agent_tools = AgentToolRegistry(reg, mode="parcel_massing")
        agent_tools.load_pack("pack_global_regulations")
        snap = agent_tools.capture_turn_snapshot()
        ctx = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="auto_sandbox",
            agent_tools=agent_tools,
            extra={"skip_ledger_write": True},
        )
        ins_res = pipeline.execute(
            "inspect_statutory_planning_conditions",
            {"include_material_preview": True},
            ctx,
            turn_snapshot=snap,
        )
        assert ins_res["status"] == "ok", ins_res
        assert ins_res["result"]["outbound_bytes"] == 0
        assert ins_res["result"]["material_preview"]["conditions"]["max_far"] == 2.0
        assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_before

        # 3. HTTP GET /conditions & GET /regulations/packs MUST keep all 3 DBs 0-byte unchanged!
        app = backend_main.create_app()
        with TestClient(app, headers={"X-UD-Token": "test-token"}) as client:
            backend_main._spatial_warmup_done.wait(10.0)
            _close_engine(engine)
            ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
            engine._get_connection(PID)

            assert client.get("/api/v1/harness-planning/conditions", params={"project_id": PID}).status_code == 200
            assert client.get("/api/v1/harness-planning/regulations/packs", params={"project_id": PID}).status_code == 200

            assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_before
            assert sha256(pm_path.read_bytes()).hexdigest() == pm_sha_before
            _close_engine(engine)
            assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
    finally:
        _close_engine(engine)


# ── 7. Spec Gap 4: `POST /regulations/evaluate` `source="last_massing"` & Building Centroid Fallback ──


def test_regulations_evaluate_last_massing_and_building_centroid_fallback(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    try:
        # Save a massing study with a distinctive multi-building layout (`point_towers` -> >= 2 buildings vs 1 workspace building)
        parcel_poly = _rect_wgs84(CD_LON, CD_LAT, -45, -35, 45, 35)
        cond = {"max_far": 2.0, "max_height_m": 24.0, "min_setback_m": 6.0}
        defaults = build_default_massing_variants(cond)
        va_multi = {**defaults["variant_a"], "layout_type": "point_towers", "main_floors": 5, "stepped_high_floors": 6}
        comp = evaluate_massing_comparison(
            engine,
            PID,
            parcel_poly,
            "plot_101",
            "L6A核心地块",
            cond,
            va_multi,
            defaults["variant_b"],
            origin="human",
            include_rag=False,
            project_dir=folder,
        )
        MassingStudyStore(folder, PID).save_study(
            parcel_ref="plot_101",
            parcel_name="L6A核心地块",
            origin="human",
            conditions=comp["conditions"],
            comparison=comp,
            register_tree=False,
            selected_variant="A",
        )

        # Create a second empty-workspace project (no boundary/plots/buildings/profile) for Tokyo centroid test
        empty_pid = "l6a_tokyo_empty"
        engine.create_project(empty_pid, name="东京无底图测试", city="Tokyo", clone_default=False)

        app = backend_main.create_app()
        with TestClient(app, headers={"X-UD-Token": "test-token"}) as client:
            backend_main._spatial_warmup_done.wait(10.0)

            # 7a. `source="last_massing"` loads the saved massing study buildings (not just workspace fallback)
            r_last = client.post(
                "/api/v1/harness-planning/regulations/evaluate",
                json={
                    "project_id": PID,
                    "source": "last_massing",
                    "persist": False,
                },
            )
            assert r_last.status_code == 200, r_last.text
            last_data = r_last.json()
            expected_mass_count = sum(
                1
                for f in ((comp["variant_a"].get("features") or {}).get("features") or [])
                if (f.get("properties") or {}).get("op") == "massing"
            )
            assert expected_mass_count >= 2
            assert last_data["summary"]["building_count"] == expected_mass_count

            # 7b. Omitted `parcel_boundary` & empty workspace -> pack auto-recommended from `buildings` centroid (Tokyo -> jp_bsa_slant_shadow)!
            monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", empty_pid)
            engine.switch_project(empty_pid)
            tokyo_bldg = {
                "id": "tokyo_b1",
                "geometry": _rect_wgs84(139.75, 35.68, -10, -10, 10, 10),
                "height_m": 24.0,
                "floors": 8,
            }
            r_tokyo = client.post(
                "/api/v1/harness-planning/regulations/evaluate",
                json={
                    "project_id": empty_pid,
                    "buildings": [tokyo_bldg],
                    "persist": False,
                },
            )
            assert r_tokyo.status_code == 200, r_tokyo.text
            assert r_tokyo.json()["pack_id"] == "jp_bsa_slant_shadow"

            engine.switch_project(PID)
    finally:
        for pid_k in (PID, "l6a_tokyo_empty"):
            c = engine._connections.pop(pid_k, None)
            if c is not None:
                c.close()


# ── 8. Stage 2 Review Regressions: HTTP 422 Bounds, Symmetric Cache Invalidation & Cross-Scope 3D Isolation ──


def test_stage2_http422_cache_invalidation_and_cross_scope_isolation(tmp_path: Path, monkeypatch):
    from desktop.backend.harness_planning.tool_pack import _canonicalize_track2_for_compare
    from desktop.backend.harness_s5.course_templates import (
        CourseTemplateStore,
        build_student_submission_audit,
    )

    engine, folder, ws_path, ws_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    app = backend_main.create_app()
    try:
        with TestClient(app, headers={"X-UD-Token": "test-token"}, raise_server_exceptions=False) as client:
            backend_main._spatial_warmup_done.wait(10.0)

            # 1. POST /regulations/evaluate without pack_id & with unprojected CGCS2000 meters -> HTTP 422 (NOT 500)
            cgcs_parcel = {
                "type": "Polygon",
                "coordinates": [[
                    [500000.0, 3390000.0],
                    [500090.0, 3390000.0],
                    [500090.0, 3390070.0],
                    [500000.0, 3390070.0],
                    [500000.0, 3390000.0],
                ]],
            }
            cgcs_bldg = {
                "id": "cgcs_b1",
                "height_m": 18.0,
                "floors": 6,
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[
                        [500010.0, 3390010.0],
                        [500040.0, 3390010.0],
                        [500040.0, 3390030.0],
                        [500010.0, 3390030.0],
                        [500010.0, 3390010.0],
                    ]],
                },
            }
            r_cgcs = client.post(
                "/api/v1/harness-planning/regulations/evaluate",
                json={
                    "project_id": PID,
                    "parcel_boundary": cgcs_parcel,
                    "buildings": [cgcs_bldg],
                    "persist": False,
                },
            )
            assert r_cgcs.status_code == 422, f"Expected 422, got {r_cgcs.status_code}: {r_cgcs.text}"

            # Tightened Pydantic bounds (Minor #5)
            r_bad_mid = client.post(
                "/api/v1/harness-planning/conditions/extract",
                json={"project_id": PID, "material_ids": [""]},
            )
            assert r_bad_mid.status_code == 422
            r_bad_gfa = client.post(
                "/api/v1/harness-planning/regulations/evaluate",
                json={"project_id": PID, "pack_id": "cn_east_yangtze", "exempt_gfa_m2": 20_000_000.0, "persist": False},
            )
            assert r_bad_gfa.status_code == 422

            # 2. POST /harness-s4/evaluate (unlocked) with invalid conditions={"max_far": -1.0} -> HTTP 422 (NOT 500)
            r_bad_s4 = client.post(
                "/api/v1/harness-s4/evaluate",
                json={
                    "project_id": PID,
                    "parcel_ref": "plot_101",
                    "conditions": {"max_far": -1.0},
                    "auto_repair": False,
                },
            )
            assert r_bad_s4.status_code == 422, f"Expected 422, got {r_bad_s4.status_code}: {r_bad_s4.text}"

        # 3. evaluate_s4_massing under locked conditions -> unlock_conditions() -> save_s4_massing_study invalidates cache!
        ledger = PlanningConditionsLedgerStore(folder, PID)
        ledger.lock_conditions(
            conditions={"landuse_code": "R21", "max_far": 1.2, "max_height_m": 18.0, "min_setback_m": 10.0},
            note="对称缓存失效测试锁定",
            locked_by="human_ui",
        )
        reg = build_default_registry(include_extensions=True)
        pipeline = ToolExecutionPipeline(reg)
        agent_tools = AgentToolRegistry(reg, mode="parcel_massing")
        agent_tools.load_pack("pack_global_regulations")
        snap = agent_tools.capture_turn_snapshot()
        ctx = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="auto_sandbox",
            agent_tools=agent_tools,
        )

        ev_locked = pipeline.execute(
            "evaluate_s4_massing",
            {"parcel_ref": "plot_101", "include_rag": False},
            ctx,
            turn_snapshot=snap,
        )
        assert ev_locked["status"] in ("ok", "blocked"), ev_locked
        assert ev_locked["result"]["locked_conditions_meta"]["locked_active"] is True

        ledger.unlock_conditions(note="解除锁定验证缓存失效", locked_by="human_ui")
        save_unlocked = pipeline.execute(
            "save_s4_massing_study",
            {"parcel_ref": "plot_101", "register_tree": False},
            ctx,
            turn_snapshot=snap,
        )
        assert save_unlocked["status"] == "ok", save_unlocked
        assert save_unlocked["result"]["locked_conditions_meta"]["locked_active"] is False
        study_id = save_unlocked["result"]["study_id"]

        # 4. compare_dual_track_sunlight_audit(source="workspace_buildings") against SceneIR with prop_* + ex_1
        # MUST NOT cross-match 3D off-site ex_1 onto 2.5D on-site workspace building 1 / ws_bldg_1!
        ir = build_scene_ir_from_project(
            engine,
            folder,
            PID,
            variant="A",
            massing_study_id=study_id,
            title="跨作用域隔离测试场景",
        )
        ir_dict = ir.to_dict() if hasattr(ir, "to_dict") else ir
        scene_roles = {b["building_id"]: b["role"] for b in ir_dict["buildings"]}
        assert any(bid.startswith("prop_") and role == "proposed" for bid, role in scene_roles.items())
        assert scene_roles.get("ex_1") == "existing"
        saved_ir = SceneIRStore(folder, PID).save_scene(ir_dict)
        scene_id = saved_ir.get("scene_id") or ir_dict.get("scene_id")

        cmp_ws = pipeline.execute(
            "compare_dual_track_sunlight_audit",
            {"source": "workspace_buildings", "scene_id": scene_id, "step_minutes": 30},
            ctx,
            turn_snapshot=snap,
        )
        assert cmp_ws["status"] in ("ok", "blocked"), cmp_ws
        comp_ws_data = cmp_ws["result"]["comparison"]
        assert comp_ws_data["matched_building_count"] == 0, comp_ws_data
        assert comp_ws_data["status"] == "insufficient_data", comp_ws_data
        off3d_ids = [
            r["building_id"]
            for r in ((cmp_ws["result"]["track2_3d"].get("offsite_sunlight_3d") or {}).get("buildings") or [])
        ]
        assert "1" not in off3d_ids and "ws_bldg_1" not in off3d_ids, off3d_ids

        # Direct disambiguation & dedup check on _canonicalize_track2_for_compare (even if t1_onsite_ids has "ex_1")
        canon_check = _canonicalize_track2_for_compare(
            track1={
                "sunlight": {"buildings": [{"building_id": "ex_1", "sunshine_hours": 4.0, "status": "ok"}]},
                "offsite_sunlight": {"buildings": [{"building_id": "ws_bldg_2", "post_hours": 3.0, "status": "ok"}]},
            },
            track2_raw={
                "status": "ok",
                "reason_code": "OK",
                "sunlight_3d": {"buildings": [{"building_id": "prop_x", "sunshine_hours": 3.5, "status": "ok"}]},
                "offsite_sunlight_3d": {
                    "buildings": [
                        {"building_id": "ex_1", "post_hours": 1.0, "delta_hours": False, "status": "blocked"},
                        {"building_id": "ex_2", "post_hours": 3.0, "delta_hours": 0.0, "status": "ok"},
                        {"building_id": "ws_bldg_2", "post_hours": 2.5, "delta_hours": -0.5, "status": "ok"},
                        {"building_id": "ex_99", "post_hours": 0.5, "delta_hours": -1.5, "status": "blocked"},
                    ]
                },
            },
            exempt_scene_bids={"ex_99"},
        )
        canon_off_ids = [r["building_id"] for r in canon_check["offsite_sunlight_3d"]["buildings"]]
        assert "ex_1" not in canon_off_ids, canon_off_ids
        assert canon_off_ids.count("ws_bldg_2") == 1, canon_off_ids
        assert len(set(canon_off_ids)) == len(canon_off_ids), canon_off_ids
        # bool delta_hours=False MUST NOT be counted as numeric < -1e-6 (only ws_bldg_2 has delta_hours=-0.5)
        assert canon_check["offsite_sunlight_3d"]["impacted_count"] == 1

        # Defensive course_templates check against null notes / malformed JSON (Minor #4)
        import duckdb

        prop_db = folder / "harness-proposals.duckdb"
        with duckdb.connect(str(prop_db)) as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS course_brief_templates (
                    project_id VARCHAR PRIMARY KEY,
                    template_id VARCHAR NOT NULL,
                    template_json VARCHAR NOT NULL,
                    updated_at VARCHAR NOT NULL
                )
                """
            )
            db.execute(
                "INSERT OR REPLACE INTO course_brief_templates VALUES (?, 'bad_tpl', '[\"not_a_dict\"]', '2026-01-01T00:00:00Z')",
                [PID],
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS field_survey_records (
                    project_id VARCHAR NOT NULL,
                    record_id VARCHAR NOT NULL,
                    target_ref VARCHAR NOT NULL,
                    verification_status VARCHAR NOT NULL,
                    notes VARCHAR,
                    created_at VARCHAR NOT NULL
                )
                """
            )
            db.execute(
                "INSERT INTO field_survey_records VALUES (?, 'rec_null_note', 'plot_101', 'verified', NULL, '2026-01-01T00:00:00Z')",
                [PID],
            )
        assert CourseTemplateStore(folder, PID).get_template() is None
        audit_res = build_student_submission_audit(folder, PID)
        assert audit_res["status"] == "ok"
        assert audit_res["field_evidence_count"] == 1

        # Verify optimize_s4_massing_params passes off-parcel context buildings & overrides to solve_sunlight_and_fire
        ContextBuildingOverrideStore(folder, PID).upsert_overrides(
            [{"building_id": "1", "sensitivity": "special_sensitive", "note": "北侧托幼"}],
            verified_by="human_ui",
        )
        opt_ctx_res = pipeline.execute(
            "optimize_s4_massing_params",
            {"parcel_ref": "plot_101", "max_candidates": 4, "check_sunlight_fire": True},
            ctx,
            turn_snapshot=snap,
        )
        assert opt_ctx_res["status"] in ("ok", "blocked"), opt_ctx_res

        # Defensive dossier.py check against non-dict JSON in planning_solver_receipts & planning_conditions_ledger
        with duckdb.connect(str(prop_db)) as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS planning_solver_receipts (
                    project_id VARCHAR NOT NULL,
                    receipt_id VARCHAR NOT NULL,
                    solver_kind VARCHAR NOT NULL,
                    operator_rev VARCHAR NOT NULL,
                    status VARCHAR NOT NULL,
                    reason_code VARCHAR NOT NULL,
                    analysis_crs VARCHAR,
                    summary_json VARCHAR NOT NULL,
                    created_at VARCHAR NOT NULL,
                    PRIMARY KEY (project_id, receipt_id)
                )
                """
            )
            db.execute(
                "INSERT INTO planning_solver_receipts VALUES (?, 'bad_rec_1', 'global_regulations', 'rev1', 'ok', 'OK', 'EPSG:4544', '[\"bad\"]', '2026-12-31T00:00:00Z')",
                [PID],
            )
            db.execute(
                "INSERT INTO planning_conditions_ledger VALUES (?, 99, 'locked', '[\"not_a_dict\"]', '[]', 'dig99', 'human_ui', 'bad', '2026-12-31T00:00:00Z')",
                [PID],
            )
        dossier_safe = assemble_delivery_dossier(engine, folder, PID, generate_figures=False)
        assert dossier_safe["statutory_summary"]["locked_planning_conditions"] is None
        assert dossier_safe["statutory_summary"]["global_regulations_receipt"]["summary"] == {}
    finally:
        _close_engine(engine)


def test_global_zoning_tool_passes_workspace_open_spaces_and_slope_geoms_and_router_strict_limits(
    tmp_path: Path,
    monkeypatch,
):
    """Verify:
    1) `evaluate_global_zoning_envelope` reads workspace `open_spaces` & `slope_geoms` matching router parity.
    2) GET `/api/v1/harness-planning/rural-village/plans` & `/api/v1/harness-cartography/artifacts`
       enforce strict HTTP 400 `INVALID_LIMIT` (1..200 + 4300-digit DoS guard).
    3) Strict Pydantic `StrictInt` & `allow_inf_nan=False` reject bool/float/NaN on planning & district routes."""
    import duckdb

    engine, folder, ws_path, _ws_sha = _seed_workspace_project(tmp_path, monkeypatch)
    try:
        # Seed optional `open_spaces` and `slope_geoms` tables in workspace.duckdb
        _close_engine(engine)
        with duckdb.connect(str(ws_path)) as db:
            db.execute("INSTALL spatial; LOAD spatial;")
            db.execute("CREATE TABLE open_spaces (id VARCHAR, geom GEOMETRY);")
            db.execute(
                "INSERT INTO open_spaces VALUES ('os_1', ST_GeomFromText('POLYGON((104.0820 30.6690, 104.0828 30.6690, 104.0828 30.6698, 104.0820 30.6698, 104.0820 30.6690))'))"
            )
            db.execute("CREATE TABLE slope_geoms (id VARCHAR, slope_height_m DOUBLE, geom GEOMETRY);")
            db.execute(
                "INSERT INTO slope_geoms VALUES ('sl_1', 12.0, ST_GeomFromText('LINESTRING(104.0835 30.6690, 104.0835 30.6700)'))"
            )
        engine._get_connection(PID)

        ext_reg = build_default_registry(include_extensions=True)
        agent_tools = AgentToolRegistry(ext_reg, mode="general")
        agent_tools.load_pack("pack_global_regulations")
        snap = agent_tools.capture_turn_snapshot()
        ctx = ToolContext(
            project_dir=folder,
            project_id=PID,
            engine=engine,
            permission_preset="balanced",
        )
        pipeline = ToolExecutionPipeline(ext_reg)
        res = pipeline.execute(
            "evaluate_global_zoning_envelope",
            {"pack_id": "cn_southwest_mountain", "source": "workspace_buildings"},
            ctx,
            turn_snapshot=snap,
        )
        assert res["status"] in ("ok", "blocked"), res
        op_map = {op["operator_id"]: op for op in res["result"]["operator_results"]}
        # With workspace slope_geoms (and slope_height_m=12.0), OP9 MUST NOT report missing slope_geoms!
        assert "slope_geoms" not in (op_map["OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY"].get("missing_inputs") or [])

        # HTTP router checks: strict 400 INVALID_LIMIT + StrictInt rejection
        app = backend_main.create_app()
        headers = {"X-UD-Token": "test-token"}
        with TestClient(app) as client:
            for ep in (
                f"/api/v1/harness-planning/rural-village/plans?project_id={PID}",
                f"/api/v1/harness-cartography/artifacts?project_id={PID}",
            ):
                for bad_lim in ("0", "201", "²", "9" * 5000):
                    r_bad = client.get(f"{ep}&limit={bad_lim}", headers=headers)
                    assert r_bad.status_code == 400, f"{ep}&limit={bad_lim[:16]}: {r_bad.status_code} {r_bad.text}"
                    assert r_bad.json()["detail"] == "INVALID_LIMIT"
                r_ok = client.get(f"{ep}&limit=200", headers=headers)
                assert r_ok.status_code == 200, r_ok.text

            # StrictInt rejects bool/float strings on planning & district routes (422)
            r_bool_step = client.post(
                "/api/v1/harness-planning/sunlight-fire",
                headers=headers,
                json={"project_id": PID, "step_minutes": True, "persist": False},
            )
            assert r_bool_step.status_code == 422

            r_bool_hh = client.post(
                "/api/v1/harness-district/ownership",
                headers=headers,
                json={
                    "project_id": PID,
                    "records": [{
                        "parcel_id": "P1",
                        "ownership_class": "state_owned_granted",
                        "area_m2": 1000.0,
                        "household_count": True,
                    }],
                },
            )
            assert r_bool_hh.status_code == 422

            r_bool_hy = client.post(
                "/api/v1/harness-district/renewal-proforma",
                headers=headers,
                json={"project_id": PID, "horizon_years": True, "persist": False},
            )
            assert r_bool_hy.status_code == 422
    finally:
        _close_engine(engine)
