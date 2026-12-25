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
    assert ext_rep["pack_count"] == 10
    assert ext_rep["tool_count"] == 58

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
    assert len(all_names) == 58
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
