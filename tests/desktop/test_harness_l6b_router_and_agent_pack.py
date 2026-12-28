"""TDD integration & security tests for L6-B Task 4:
- `pack_district_economics_rural` (7 Agent Tools, ZERO planning_conditions_ledger or parcel_ownership_registry write tools)
- Registry catalog parity (`include_extensions=False`: 7/37, `include_extensions=True`: 11/65)
- All 6 HTTP endpoints (`/api/v1/harness-district/*` + `/api/v1/harness-planning/rural-consolidation`)
  with 401 auth, 422 `extra="forbid"`, L6-A locked `max_far` enforcement, and C3 missing-price honesty
- Full `ToolExecutionPipeline` guards (`balanced` ask on 2 `proposal_write` tools, auto on 5 `read_only` tools)
- Automatic 300 DPI PNG + SVG Figure Gallery capture for all 4 L6-B visual tools
- `DeliveryDossier` `district_economics_summary` read-only aggregation
- 0-byte SHA-256 immutability on `workspace.duckdb`, `project-materials.duckdb`, and read-only `harness-proposals.duckdb`.
"""
from __future__ import annotations

from hashlib import sha256
import io
import json
from pathlib import Path

from docx import Document
import duckdb
from fastapi.testclient import TestClient
import pytest
from shapely.geometry import LineString, Point, box

from desktop.backend import main as backend_main, project_materials as pm
from desktop.backend.harness_core.tool_packs import build_default_registry
from desktop.backend.harness_core.tool_pipeline import ToolExecutionPipeline
from desktop.backend.harness_core.tool_registry import (
    AgentToolRegistry,
    ToolContext,
    verify_tool_catalog,
)
from desktop.backend.harness_delivery.dossier import assemble_delivery_dossier
from desktop.backend.harness_district import (
    DistrictCapacityTransferStore,
    NetworkSubdivisionStore,
    ParcelOwnershipStore,
    RenewalProFormaStore,
)
from desktop.backend.harness_figures import FigureGalleryStore
from desktop.backend.harness_planning import (
    PlanningConditionsLedgerStore,
    RuralConsolidationStore,
)
from desktop.backend.harness_r0 import scope as r0_scope, spatial
from desktop.backend.harness_sp1.store import WorkingAnchorStore
from src.core import runtime_adapter, spatial_engine_v2 as spatial_v2

PID = "l6b_task4_site"
CD_LON, CD_LAT = 104.0825, 30.6695


def _rect_wgs84(lon0: float, lat0: float, x0: float, y0: float, x1: float, y1: float) -> dict:
    """Build a WGS-84 Polygon from local metric offsets (meters) around (lon0, lat0)."""
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin_m = plane.project(Point(lon0, lat0))
    rect_m = box(origin_m.x + x0, origin_m.y + y0, origin_m.x + x1, origin_m.y + y1)
    return plane.output(rect_m)


def _line_wgs84(lon0: float, lat0: float, coords_m: list[tuple[float, float]]) -> dict:
    """Build a WGS-84 LineString from local metric offsets (meters) around (lon0, lat0)."""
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
    engine.create_project(PID, name="L6B片区统筹与更新算账测试", city="成都", clone_default=False)
    engine.switch_project(PID)
    monkeypatch.setattr(spatial_v2, "_ENGINE_SINGLETON", engine)
    monkeypatch.setattr(spatial_v2, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)

    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)

    boundary_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, -200, -200, 200, 200))
    plot_a_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 0, 0, 100, 100))
    plot_b_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 100, 0, 200, 100))
    bldg_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 15, 15, 45, 40))

    # Planar road network with a degree-1 dead-end spur (`road_4`)
    road_1_gj = json.dumps(_line_wgs84(CD_LON, CD_LAT, [(0, 0), (200, 0)]))
    road_2_gj = json.dumps(_line_wgs84(CD_LON, CD_LAT, [(0, 120), (200, 120)]))
    road_3_gj = json.dumps(_line_wgs84(CD_LON, CD_LAT, [(0, 0), (0, 120)]))
    road_4_gj = json.dumps(_line_wgs84(CD_LON, CD_LAT, [(100, 0), (100, 75)]))

    db.execute(
        """
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'L6B片区红线', 160000.0, 104.080, 30.667, 104.085, 30.672, ST_GeomFromGeoJSON(?));
        """,
        [boundary_gj],
    )
    db.execute(
        """
        INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (101, '历史风貌地块A', 10000.0, 104.082, 30.669, 104.083, 30.670, ST_GeomFromGeoJSON(?)),
            (102, 'TOD枢纽地块B', 10000.0, 104.083, 30.669, 104.084, 30.670, ST_GeomFromGeoJSON(?));
        """,
        [plot_a_gj, plot_b_gj],
    )
    db.execute(
        """
        INSERT INTO plot_massing_schemes(
            plot_id, landuse_code, landuse_label, renewal_mode, height_m, height_limit_m,
            podium_height_m, tower_coverage_ratio, target_far, target_bcr, target_green_ratio,
            setback_m, floor_height_m, notes, updated_at
        ) VALUES
            (101, 'R21', '二类居住用地', '留改结合', 18.0, 24.0, 0.0, 0.0, 1.8, 0.30, 0.35, 6.0, 3.0, '地块A', 1766275200.0),
            (102, 'B1', '商业商务用地', '综合更新', 45.0, 60.0, 10.0, 0.3, 2.2, 0.40, 0.25, 8.0, 4.0, '地块B', 1766275200.0);
        """
    )
    db.execute(
        """
        INSERT INTO buildings(
            bldg_id, floor, height_m, is_historical, prop_style, hist_name, hist_batch,
            footprint_m2, min_lon, min_lat, max_lon, max_lat, geom
        )
        VALUES (
            1, 4.0, 12.0, FALSE, 'normal', '', '',
            750.0, 104.0825, 30.6695, 104.0830, 30.6699, ST_GeomFromGeoJSON(?)
        );
        """,
        [bldg_gj],
    )
    db.execute(
        """
        INSERT INTO roads(road_id, osm_id, name, fclass, level, road_type, length_m, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (1, 'osm_r1', '南侧干路', 'primary', 1, '主干路', 200.0, 104.082, 30.669, 104.085, 30.669, ST_GeomFromGeoJSON(?)),
            (2, 'osm_r2', '北侧干路', 'primary', 1, '主干路', 200.0, 104.082, 30.670, 104.085, 30.670, ST_GeomFromGeoJSON(?)),
            (3, 'osm_r3', '西侧支路', 'secondary', 2, '次干路', 120.0, 104.082, 30.669, 104.082, 30.670, ST_GeomFromGeoJSON(?)),
            (4, 'osm_r4', '中段断头路', 'residential', 3, '支路', 75.0, 104.083, 30.669, 104.083, 30.670, ST_GeomFromGeoJSON(?));
        """,
        [road_1_gj, road_2_gj, road_3_gj, road_4_gj],
    )
    db.execute("CHECKPOINT")

    # Seed project-materials.duckdb so we verify 0-byte immutability on BOTH DBs
    pm.access(
        engine,
        PID,
        upload=("片区权属踏勘笔记.docx", _make_docx(["L6B测试资料，严禁写入底库。"])),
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


def _sample_capacity_parcels() -> list[dict]:
    return [
        {
            "parcel_id": "p_hist",
            "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 100, 100),
            "area_m2": 10_000.0,
            "landuse_code": "R21",
            "base_far": 2.0,
            "max_far": 1.0,
            "achievable_gfa_m2": 10_000.0,
            "role": "sending",
            "protected_heritage": True,
        },
        {
            "parcel_id": "p_tod",
            "geometry": _rect_wgs84(CD_LON, CD_LAT, 120, 0, 220, 100),
            "area_m2": 10_000.0,
            "landuse_code": "B1",
            "base_far": 1.8,
            "max_far": 3.0,
            "transit_tod_bonus_far": 0.5,
            "role": "receiving",
        },
        {
            "parcel_id": "p_res2",
            "geometry": _rect_wgs84(CD_LON, CD_LAT, 240, 0, 340, 100),
            "area_m2": 10_000.0,
            "landuse_code": "R21",
            "base_far": 1.6,
            "max_far": 2.8,
            "role": "receiving",
        },
    ]


def _sample_proforma_inputs() -> dict:
    return {
        "site_area_m2": 10_000.0,
        "demolish_gfa_m2": 8_000.0,
        "retain_renovate_gfa_m2": 2_000.0,
        "new_build_gfa_m2": 22_000.0,
        "resettlement_return_gfa_m2": 4_000.0,
        "public_handover_gfa_m2": 1_000.0,
        "self_held_operating_gfa_m2": 2_000.0,
        "underground_gfa_m2": 4_000.0,
        "relocation_cost_per_m2": 8_000.0,
        "renovation_cost_per_m2": 2_500.0,
        "new_build_cost_per_m2": 5_000.0,
        "underground_cost_per_m2": 3_500.0,
        "sale_price_per_m2": 22_000.0,
        "annual_rent_per_m2": 600.0,
        "discount_rate_pct": 8.0,
        "horizon_years": 6,
        "min_target_irr_pct": 10.0,
        "government_subsidy_cny": 5_000_000.0,
        "debt_ratio_pct": 40.0,
        "debt_interest_rate_pct": 4.5,
    }


def _sample_rural_payload(*, intrude_flood: bool = False) -> dict:
    site_geom = (
        _rect_wgs84(CD_LON, CD_LAT, 300, 0, 340, 40)
        if intrude_flood
        else _rect_wgs84(CD_LON, CD_LAT, 500, 0, 540, 40)
    )
    return {
        "village_name": "清溪示范村",
        "existing_farmland_patches": [
            {"id": "ef1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 60, 60), "quality_grade_coeff": 1.0},
            {"id": "ef2", "geometry": _rect_wgs84(CD_LON, CD_LAT, 70, 0, 130, 60), "quality_grade_coeff": 1.0},
        ],
        "consolidated_farmland_patches": [
            {"id": "cf1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 120, 60), "quality_grade_coeff": 1.05},
        ],
        "agri_roads_or_canals": [_line_wgs84(CD_LON, CD_LAT, [(-10, -5), (140, -5)])],
        "occupied_farmland_records": [{"area_m2": 1000.0, "quality_grade_coeff": 1.0}],
        "supplemented_farmland_records": [{"area_m2": 1100.0, "quality_grade_coeff": 1.05}],
        "idle_homesteads": [
            {"id": "ih1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 160, 0, 180, 20), "area_m2": 400.0},
            {"id": "ih2", "geometry": _rect_wgs84(CD_LON, CD_LAT, 190, 0, 210, 30), "area_m2": 600.0},
        ],
        "reclamation_yield_ratio": 0.80,
        "village_self_retained_quota_m2": 200.0,
        "point_supply_allocations": [{"id": "ps1", "name": "农旅驿站", "area_m2": 400.0}],
        "proposed_sites": [{"id": "site_1", "name": "村民活动中心", "kind": "facility", "geometry": site_geom}],
        "flood_inundation_zones": [_rect_wgs84(CD_LON, CD_LAT, 290, -10, 350, 50)],
        "geohazard_zones": [_rect_wgs84(CD_LON, CD_LAT, 700, 700, 740, 740)],
        "geohazard_buffer_m": 30.0,
        "steep_slope_gt25_zones": [_rect_wgs84(CD_LON, CD_LAT, 800, 800, 860, 860)],
        "permanent_population": 400,
        "elderly_65_plus_pct": 26.0,
        "holiday_peak_population": 900,
        "distance_to_township_km": 2.2,
        "provided_facilities": {
            "clinic": True,
            "elderly_canteen": True,
            "primary_school": False,
            "cultural_hall": False,
            "water_capacity_m3_day": 120.0,
            "sewage_capacity_m3_day": 100.0,
            "parking_spaces": 50,
        },
    }


# ── 1. Catalog Parity (7/37 base vs 11/65 extended) & Hard Security Invariants ──


def test_catalog_parity_and_zero_ledger_or_ownership_write_tools():
    base_reg = build_default_registry(include_extensions=False)
    base_rep = verify_tool_catalog(base_reg)
    assert base_rep["ok"] is True, base_rep["issues"]
    assert base_rep["pack_count"] == 7
    assert base_rep["tool_count"] == 37

    ext_reg = build_default_registry(include_extensions=True)
    ext_rep = verify_tool_catalog(ext_reg)
    assert ext_rep["ok"] is True, ext_rep["issues"]
    assert ext_rep["pack_count"] >= 11
    assert ext_rep["tool_count"] >= 65

    pack = ext_reg.get_pack("pack_district_economics_rural")
    assert pack is not None
    assert pack.default_loaded_for_modes == ()

    pack_tools = ext_reg.list_tools("pack_district_economics_rural")
    expected_names = {
        "solve_district_capacity_transfer",
        "preview_network_and_parcel_subdivision",
        "save_network_subdivision_draft",
        "inspect_parcel_ownership_fragmentation",
        "evaluate_renewal_financial_proforma",
        "evaluate_rural_consolidation_and_hazards",
        "save_rural_consolidation_plan",
    }
    assert {t.name for t in pack_tools} == expected_names

    by_name = {t.name: t for t in pack_tools}
    for ro_name in (
        "solve_district_capacity_transfer",
        "preview_network_and_parcel_subdivision",
        "inspect_parcel_ownership_fragmentation",
        "evaluate_renewal_financial_proforma",
        "evaluate_rural_consolidation_and_hazards",
    ):
        assert by_name[ro_name].risk_level == "read_only"
        assert by_name[ro_name].requires_approval_in_balanced is False

    for wr_name in ("save_network_subdivision_draft", "save_rural_consolidation_plan"):
        assert by_name[wr_name].risk_level == "proposal_write"
        assert by_name[wr_name].requires_approval_in_balanced is True

    # HARD SECURITY PROOF across ALL 65 tools:
    # ZERO tool may lock/edit/unlock planning_conditions_ledger OR mutate parcel_ownership_registry!
    forbidden_substrings = (
        "lock_planning_conditions",
        "unlock_planning_conditions",
        "set_planning_conditions",
        "save_planning_conditions",
        "extract_planning_conditions_draft",
        "upsert_parcel_ownership",
        "save_parcel_ownership",
        "edit_parcel_ownership",
        "write_parcel_ownership",
        "update_parcel_ownership",
        "delete_parcel_ownership",
        "set_parcel_ownership",
    )
    all_tools = ext_reg.list_tools()
    assert len(all_tools) >= 65
    for tool in all_tools:
        low = tool.name.lower()
        for bad in forbidden_substrings:
            assert bad not in low, f"Forbidden security-sensitive write tool registered: {tool.name}"
        if "ownership" in low:
            assert tool.risk_level == "read_only", f"Ownership tool must be strictly read_only: {tool.name}"


# ── 2. Full ToolExecutionPipeline Guards, Auto-Figures & 0-Byte Immutability ──


def test_pack_district_economics_rural_pipeline_guards_figures_and_immutability(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before, pm_path, pm_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    try:
        # Pre-create harness-proposals.duckdb with an anchor & L6-A locked max_far=2.5 (NO L6-B tables yet!)
        WorkingAnchorStore(folder, PID).create(
            kind="gate",
            label="现状入口",
            geometry={"type": "Point", "coordinates": [CD_LON, CD_LAT]},
        )
        PlanningConditionsLedgerStore(folder, PID).lock_conditions(
            conditions={"landuse_code": "R21", "max_far": 2.5, "max_height_m": 60.0},
            note="片区控规上位锁定",
            locked_by="human_ui",
        )
        prop_db_path = folder / "harness-proposals.duckdb"
        prop_sha_before_inspect = sha256(prop_db_path.read_bytes()).hexdigest()

        reg = build_default_registry(include_extensions=True)
        pipeline = ToolExecutionPipeline(reg)
        agent_tools = AgentToolRegistry(reg, mode="general")
        agent_tools.load_pack("pack_district_economics_rural")
        snap = agent_tools.capture_turn_snapshot()

        # 2a. Strictly read-only ownership inspection leaves harness-proposals.duckdb 0-byte unchanged!
        ctx_ro_check = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="read_only",
            agent_tools=agent_tools,
            extra={"skip_ledger_write": True},
        )
        own_res = pipeline.execute("inspect_parcel_ownership_fragmentation", {}, ctx_ro_check, turn_snapshot=snap)
        assert own_res["guard_decision"] == "approve"
        assert own_res["status"] == "insufficient_data"
        assert own_res["result"]["read_only_enforced"] is True
        assert own_res["result"]["fragmentation"]["reason_code"] == "MISSING_OWNERSHIP_REGISTRY"
        assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_before_inspect

        # `read_only` preset MUST deny both proposal_write tools!
        for wr_tool, wr_args in (
            ("save_network_subdivision_draft", {"op": "connect_dead_end", "target_road_ref": "road_4"}),
            ("save_rural_consolidation_plan", _sample_rural_payload()),
        ):
            ro_deny = pipeline.execute(wr_tool, wr_args, ctx_ro_check, turn_snapshot=snap)
            assert ro_deny["guard_decision"] == "deny"
            assert ro_deny["status"] == "blocked"
        assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_before_inspect

        # 2b. `balanced` preset MUST ask on BOTH proposal_write tools & auto-approve all 5 read_only tools
        ctx_bal = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="balanced",
            agent_tools=agent_tools,
        )
        ask_net = pipeline.execute(
            "save_network_subdivision_draft",
            {"op": "connect_dead_end", "target_road_ref": "road_4", "connect_to_road_ref": "road_2"},
            ctx_bal,
            turn_snapshot=snap,
        )
        assert ask_net["guard_decision"] == "ask"
        assert NetworkSubdivisionStore(folder, PID).list_drafts() == []

        ask_rural = pipeline.execute(
            "save_rural_consolidation_plan",
            _sample_rural_payload(),
            ctx_bal,
            turn_snapshot=snap,
        )
        assert ask_rural["guard_decision"] == "ask"
        assert RuralConsolidationStore(folder, PID).list_plans() == []

        # 2c. Execute all 7 tools under `auto_sandbox`
        ctx = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="auto_sandbox",
            agent_tools=agent_tools,
        )

        # Tool 1: solve_district_capacity_transfer (honors L6-A locked max_far=2.5 + auto 300 DPI figure)
        cap_res = pipeline.execute(
            "solve_district_capacity_transfer",
            {
                "unit_total_gfa_cap_m2": 60_000.0,
                "parcels": _sample_capacity_parcels(),
                "transfer_policy": "tod_priority",
            },
            ctx,
            turn_snapshot=snap,
        )
        assert cap_res["status"] == "ok", cap_res
        cap_payload = cap_res["result"]
        assert cap_payload["locked_conditions_meta"]["locked_active"] is True
        assert "max_far" in cap_payload["locked_conditions_meta"]["clamped_fields"]
        for row in cap_payload["parcels"]:
            if row["role"] == "receiving":
                assert row["after_far"] <= 2.5 + 1e-6
        assert cap_payload.get("figure") is not None
        assert cap_payload["figure"]["has_svg"] is True
        # Tool is strictly read_only -> must NOT persist to district_capacity_transfers
        assert DistrictCapacityTransferStore(folder, PID).list_transfers() == []

        # Tool 2: preview_network_and_parcel_subdivision (workspace RO roads fallback + auto figure + no DB write)
        net_prev = pipeline.execute(
            "preview_network_and_parcel_subdivision",
            {"op": "connect_dead_end", "target_road_ref": "road_4", "connect_to_road_ref": "road_2"},
            ctx,
            turn_snapshot=snap,
        )
        assert net_prev["status"] == "ok", net_prev
        assert net_prev["result"]["delta"]["dead_end_delta"] == -1
        assert net_prev["result"].get("figure") is not None
        assert net_prev["result"]["figure"]["has_svg"] is True
        assert NetworkSubdivisionStore(folder, PID).list_drafts() == []

        # Tool 3: save_network_subdivision_draft (persists verified split_by_ratio draft in harness-proposals.duckdb)
        net_save = pipeline.execute(
            "save_network_subdivision_draft",
            {
                "op": "split_by_ratio",
                "parcel_refs": ["plot_101"],
                "split_axis": "along_major_axis",
                "split_ratios": [0.4, 0.6],
                "internal_road_width_m": 8.0,
                "title": "地块A分宗支路方案",
            },
            ctx,
            turn_snapshot=snap,
        )
        assert net_save["status"] == "ok", net_save
        assert net_save["result"]["area_conservation_error_m2"] <= 0.05
        assert net_save["result"]["draft_id"].startswith("net_")
        assert len(NetworkSubdivisionStore(folder, PID).list_drafts()) == 1

        # Tool 5: evaluate_renewal_financial_proforma (C3 missing price -> insufficient_data; full -> locked_max_far=2.5 + figure)
        pf_missing = _sample_proforma_inputs()
        pf_missing.pop("sale_price_per_m2")
        pf_insuff = pipeline.execute("evaluate_renewal_financial_proforma", pf_missing, ctx, turn_snapshot=snap)
        assert pf_insuff["status"] == "insufficient_data", pf_insuff
        assert "sale_price_per_m2" in pf_insuff["result"]["missing_inputs"]

        pf_ok = pipeline.execute(
            "evaluate_renewal_financial_proforma",
            _sample_proforma_inputs(),
            ctx,
            turn_snapshot=snap,
        )
        assert pf_ok["status"] in ("ok", "blocked"), pf_ok
        assert pf_ok["result"]["locked_max_far"] == 2.5
        assert pf_ok["result"]["planning_conditions_meta"]["locked_active"] is True
        assert pf_ok["result"].get("figure") is not None
        assert pf_ok["result"]["figure"]["has_svg"] is True
        assert RenewalProFormaStore(folder, PID).list_models() == []

        # Tool 6: evaluate_rural_consolidation_and_hazards (flood intrusion -> blocked + auto figure + no DB write)
        rc_blocked = pipeline.execute(
            "evaluate_rural_consolidation_and_hazards",
            _sample_rural_payload(intrude_flood=True),
            ctx,
            turn_snapshot=snap,
        )
        assert rc_blocked["status"] == "blocked", rc_blocked
        assert rc_blocked["result"]["reason_code"] == "HAZARD_ZONE_INTRUSION"
        assert rc_blocked["result"].get("figure") is not None
        assert rc_blocked["result"]["figure"]["has_svg"] is True
        assert RuralConsolidationStore(folder, PID).list_plans() == []

        # Tool 7: save_rural_consolidation_plan (clean site -> persists to rural_consolidation_plans)
        rc_save = pipeline.execute(
            "save_rural_consolidation_plan",
            _sample_rural_payload(intrude_flood=False),
            ctx,
            turn_snapshot=snap,
        )
        assert rc_save["status"] == "ok", rc_save
        assert rc_save["result"]["plan_id"].startswith("rcp_")
        assert len(RuralConsolidationStore(folder, PID).list_plans()) == 1

        # Verify all 4 L6-B visual tools recorded PNG + SVG figures in FigureGalleryStore
        figs = FigureGalleryStore(folder, PID).list_figures()
        fig_tools = {f["source_tool"] for f in figs}
        assert {
            "solve_district_capacity_transfer",
            "preview_network_and_parcel_subdivision",
            "evaluate_renewal_financial_proforma",
            "evaluate_rural_consolidation_and_hazards",
        } <= fig_tools

        # Verify 0-byte SHA-256 immutability on workspace.duckdb & project-materials.duckdb
        assert sha256(pm_path.read_bytes()).hexdigest() == pm_sha_before
        _close_engine(engine)
        assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
    finally:
        _close_engine(engine)


# ── 3. All 6 HTTP Routes + Auth + Strict Validation + DeliveryDossier Sync ──


def test_harness_district_and_rural_http_routes_auth_strict_and_dossier_sync(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before, pm_path, pm_sha_before = _seed_workspace_project(tmp_path, monkeypatch)

    # Seed L6-A locked max_far=2.2 so both capacity transfer & renewal proforma honor it
    PlanningConditionsLedgerStore(folder, PID).lock_conditions(
        conditions={"landuse_code": "R21", "max_far": 2.2, "max_height_m": 45.0},
        note="L6B联调锁定容积率上限",
        locked_by="human_ui",
    )

    app = backend_main.create_app()
    try:
        # 1. Unauthorized requests MUST be rejected with 401/403
        with TestClient(app) as anon:
            assert anon.post("/api/v1/harness-district/capacity-transfer", json={"project_id": PID, "unit_total_gfa_cap_m2": 50000}).status_code in (401, 403)
            assert anon.post("/api/v1/harness-district/network-subdivision", json={"project_id": PID, "op": "connect_dead_end"}).status_code in (401, 403)
            assert anon.get("/api/v1/harness-district/ownership", params={"project_id": PID}).status_code in (401, 403)
            assert anon.post("/api/v1/harness-district/ownership", json={"project_id": PID, "records": []}).status_code in (401, 403)
            assert anon.post("/api/v1/harness-district/renewal-proforma", json={"project_id": PID}).status_code in (401, 403)
            assert anon.post("/api/v1/harness-planning/rural-consolidation", json={"project_id": PID}).status_code in (401, 403)

        with TestClient(app, headers={"X-UD-Token": "test-token"}) as client:
            backend_main._spatial_warmup_done.wait(10.0)
            _close_engine(engine)
            ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
            engine._get_connection(PID)

            # 2. Strict extra="forbid" -> HTTP 422 on unknown fields across all POST routes
            assert client.post(
                "/api/v1/harness-district/capacity-transfer",
                json={"project_id": PID, "unit_total_gfa_cap_m2": 50000.0, "unknown_key": 1},
            ).status_code == 422
            assert client.post(
                "/api/v1/harness-district/network-subdivision",
                json={"project_id": PID, "op": "connect_dead_end", "bogus": True},
            ).status_code == 422
            assert client.post(
                "/api/v1/harness-district/ownership",
                json={"project_id": PID, "records": [], "verified_by": "spoof_agent"},
            ).status_code == 422
            assert client.post(
                "/api/v1/harness-district/renewal-proforma",
                json={"project_id": PID, "fake_price": 123},
            ).status_code == 422
            assert client.post(
                "/api/v1/harness-planning/rural-consolidation",
                json={"project_id": PID, "village_name": "测试村", "extra_nope": 1},
            ).status_code == 422

            # 3. GET /ownership strictly read-only (0-byte unchanged harness-proposals.duckdb!)
            prop_db_path = folder / "harness-proposals.duckdb"
            prop_sha_before = sha256(prop_db_path.read_bytes()).hexdigest()
            r_own0 = client.get("/api/v1/harness-district/ownership", params={"project_id": PID})
            assert r_own0.status_code == 200, r_own0.text
            own0 = r_own0.json()
            assert own0["project_id"] == PID
            assert own0["records"] == []
            assert own0["fragmentation"]["status"] == "insufficient_data"
            assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_before

            # Duplicate parcel_id triggers StoreError -> returns clean detail="DUPLICATE_PARCEL_ID"
            r_own_dup = client.post(
                "/api/v1/harness-district/ownership",
                json={
                    "project_id": PID,
                    "records": [
                        {"parcel_id": "plot_101", "ownership_class": "state_owned_granted", "area_m2": 5000.0},
                        {"parcel_id": "plot_101", "ownership_class": "state_owned_granted", "area_m2": 5000.0},
                    ],
                },
            )
            assert r_own_dup.status_code == 422, r_own_dup.text
            assert r_own_dup.json()["detail"] == "DUPLICATE_PARCEL_ID"

            # Verify non-422 StoreError status_code (e.g. 409) is preserved and NOT swallowed by `except ValueError`!
            from desktop.backend.harness_sp1.store import StoreError as _StoreError

            with monkeypatch.context() as mp:
                mp.setattr(
                    ParcelOwnershipStore,
                    "upsert_records",
                    lambda *_a, **_kw: (_ for _ in ()).throw(_StoreError("OWNERSHIP_CONFLICT", 409)),
                )
                r_conflict = client.post(
                    "/api/v1/harness-district/ownership",
                    json={
                        "project_id": PID,
                        "records": [
                            {"parcel_id": "plot_101", "ownership_class": "state_owned_granted", "area_m2": 5000.0},
                        ],
                    },
                )
                assert r_conflict.status_code == 409, r_conflict.text
                assert r_conflict.json()["detail"] == "OWNERSHIP_CONFLICT"

            # 4. POST /ownership (human_ui audited upsert) + GET /ownership roundtrip
            r_own_up = client.post(
                "/api/v1/harness-district/ownership",
                json={
                    "project_id": PID,
                    "renewal_mode": "organic_mixed",
                    "records": [
                        {
                            "parcel_id": "plot_101",
                            "ownership_class": "private_residential_strata",
                            "area_m2": 10_000.0,
                            "household_count": 120,
                            "owner_count": 115,
                            "consent_rate_pct": 72.0,
                            "source_ref": "入户核验表V1",
                        },
                        {
                            "parcel_id": "plot_102",
                            "ownership_class": "state_owned_granted",
                            "area_m2": 10_000.0,
                            "household_count": 0,
                            "consent_rate_pct": 100.0,
                        },
                    ],
                },
            )
            assert r_own_up.status_code == 200, r_own_up.text
            own_up = r_own_up.json()
            assert own_up["saved_count"] == 2
            assert all(rec["verified_by"] == "human_ui" for rec in own_up["records"])
            assert own_up["fragmentation"]["status"] == "ok"
            assert own_up["fragmentation"]["weighted_consent_rate_pct"] == pytest.approx(86.0, abs=1e-2)

            r_own1 = client.get(
                "/api/v1/harness-district/ownership",
                params={"project_id": PID, "renewal_mode": "full_demolition"},
            )
            assert r_own1.status_code == 200, r_own1.text
            assert r_own1.json()["fragmentation"]["status"] == "blocked"
            assert r_own1.json()["fragmentation"]["reason_code"] == "CRITICAL_HOLDOUT_RISK"

            # 5. POST /capacity-transfer (enforces locked max_far=2.2 + persists + records figure)
            r_cap = client.post(
                "/api/v1/harness-district/capacity-transfer",
                json={
                    "project_id": PID,
                    "unit_total_gfa_cap_m2": 60_000.0,
                    "parcels": _sample_capacity_parcels(),
                    "transfer_policy": "tod_priority",
                    "persist": True,
                },
            )
            assert r_cap.status_code == 200, r_cap.text
            cap_data = r_cap.json()
            assert cap_data["status"] == "ok"
            assert cap_data["transfer_id"].startswith("cap_")
            assert cap_data["locked_conditions_meta"]["locked_active"] is True
            assert cap_data["locked_conditions_meta"]["locked_max_far"] == 2.2
            for row in cap_data["parcels"]:
                if row["role"] == "receiving":
                    assert row["after_far"] <= 2.2 + 1e-6
            assert cap_data.get("figure") is not None

            # Also verify workspace fallback when parcels=[]
            r_cap_ws = client.post(
                "/api/v1/harness-district/capacity-transfer",
                json={
                    "project_id": PID,
                    "unit_total_gfa_cap_m2": 60_000.0,
                    "parcels": [],
                    "persist": False,
                },
            )
            assert r_cap_ws.status_code == 200, r_cap_ws.text
            assert len(r_cap_ws.json()["parcels"]) == 2

            # 6. POST /network-subdivision (all 5 ops including workspace RO fallback + persist + figure)
            r_net_conn = client.post(
                "/api/v1/harness-district/network-subdivision",
                json={
                    "project_id": PID,
                    "op": "connect_dead_end",
                    "target_road_ref": "road_4",
                    "connect_to_road_ref": "road_2",
                    "new_width_m": 12.0,
                    "persist": True,
                },
            )
            assert r_net_conn.status_code == 200, r_net_conn.text
            net_conn = r_net_conn.json()
            assert net_conn["status"] == "ok"
            assert net_conn["draft_id"].startswith("net_")
            assert net_conn["delta"]["dead_end_delta"] == -1
            assert net_conn.get("figure") is not None

            r_net_widen = client.post(
                "/api/v1/harness-district/network-subdivision",
                json={
                    "project_id": PID,
                    "op": "widen_road",
                    "target_road_ref": "road_1",
                    "parcel_refs": ["plot_101"],
                    "existing_width_m": 10.0,
                    "proposed_width_m": 20.0,
                    "persist": False,
                },
            )
            assert r_net_widen.status_code == 200, r_net_widen.text
            assert r_net_widen.json()["status"] == "ok"

            r_net_chamfer = client.post(
                "/api/v1/harness-district/network-subdivision",
                json={
                    "project_id": PID,
                    "op": "sight_chamfer",
                    "parcel_refs": ["plot_101"],
                    "chamfer_m": 5.0,
                    "persist": False,
                },
            )
            assert r_net_chamfer.status_code == 200, r_net_chamfer.text
            assert r_net_chamfer.json()["status"] == "ok"
            assert r_net_chamfer.json()["chamfered_corner_count"] >= 1

            r_net_merge = client.post(
                "/api/v1/harness-district/network-subdivision",
                json={
                    "project_id": PID,
                    "op": "merge",
                    "parcel_refs": ["plot_101", "plot_102"],
                    "persist": False,
                },
            )
            assert r_net_merge.status_code == 200, r_net_merge.text
            assert r_net_merge.json()["status"] == "ok"

            # 7. POST /renewal-proforma (C3 missing price -> insufficient_data; complete -> locked max_far=2.2 + persist + figure)
            pf_miss = _sample_proforma_inputs()
            pf_miss.pop("relocation_cost_per_m2")
            r_pf_miss = client.post(
                "/api/v1/harness-district/renewal-proforma",
                json={"project_id": PID, **pf_miss, "persist": False},
            )
            assert r_pf_miss.status_code == 200, r_pf_miss.text
            assert r_pf_miss.json()["status"] == "insufficient_data"
            assert "relocation_cost_per_m2" in r_pf_miss.json()["missing_inputs"]

            r_pf = client.post(
                "/api/v1/harness-district/renewal-proforma",
                json={"project_id": PID, **_sample_proforma_inputs(), "locked_max_far": 5.0, "persist": True},
            )
            assert r_pf.status_code == 200, r_pf.text
            pf_data = r_pf.json()
            assert pf_data["model_id"].startswith("pf_")
            # L6-A locked max_far=2.2 MUST clamp caller's relaxed locked_max_far=5.0!
            assert pf_data["locked_max_far"] == 2.2
            assert pf_data["planning_conditions_meta"]["locked_active"] is True
            assert pf_data.get("figure") is not None

            # 8. POST /api/v1/harness-planning/rural-consolidation (persist + figure)
            r_rc = client.post(
                "/api/v1/harness-planning/rural-consolidation",
                json={"project_id": PID, **_sample_rural_payload(intrude_flood=False), "persist": True},
            )
            assert r_rc.status_code == 200, r_rc.text
            rc_data = r_rc.json()
            assert rc_data["status"] == "ok"
            assert rc_data["plan_id"].startswith("rcp_")
            assert rc_data.get("figure") is not None

            # 9. DeliveryDossier exposes `district_economics_summary` strictly read-only (0-byte DB mutation!)
            prop_sha_pre_dossier = sha256(prop_db_path.read_bytes()).hexdigest()
            dossier = assemble_delivery_dossier(engine, folder, PID, generate_figures=False)
            assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_pre_dossier

            de = dossier["district_economics_summary"]
            assert de["latest_capacity_transfer"] is not None
            assert de["latest_capacity_transfer"]["transfer_id"] == cap_data["transfer_id"]
            assert de["latest_renewal_proforma"] is not None
            assert de["latest_renewal_proforma"]["model_id"] == pf_data["model_id"]
            assert de["latest_renewal_proforma"]["locked_max_far"] == 2.2
            assert de["latest_rural_consolidation"] is not None
            assert de["latest_rural_consolidation"]["plan_id"] == rc_data["plan_id"]
            assert de["latest_rural_consolidation"]["village_name"] == "清溪示范村"

            # Defensive check: non-dict JSON in L6-B tables must never crash assemble_delivery_dossier
            with duckdb.connect(str(prop_db_path)) as db:
                db.execute(
                    """
                    INSERT INTO renewal_proforma_models VALUES (
                        ?, 'pf_corrupt_1', 'bad', 'ok', 'OK', '{}', '["not_a_dict"]',
                        'dig', 'human_ui', NULL, '2099-01-01T00:00:00+00:00'
                    )
                    """,
                    [PID],
                )
            dossier_safe = assemble_delivery_dossier(engine, folder, PID, generate_figures=False)
            assert dossier_safe["district_economics_summary"]["latest_renewal_proforma"]["model_id"] == "pf_corrupt_1"
            assert dossier_safe["district_economics_summary"]["latest_renewal_proforma"]["npv_cny"] is None

            # Final 0-byte SHA-256 verification on workspace.duckdb and project-materials.duckdb
            assert sha256(pm_path.read_bytes()).hexdigest() == pm_sha_before
            _close_engine(engine)
            assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
    finally:
        _close_engine(engine)


# ── 4. Audit Regression Tests (Partial Missing FAR, Extreme 1e200 Bounds, Explicit Null Coalescing, Metrics) ──


def test_audit_regressions_partial_far_bounds_null_coalescing_and_dossier_protection(
    tmp_path: Path,
    monkeypatch,
):
    from desktop.backend.harness_district import solve_renewal_proforma
    from desktop.backend.harness_figures.renderer import _extract_flat_metrics

    # 4a. `_extract_flat_metrics` MUST prioritize `_METRIC_LABELS` keys so Pro Forma KPIs are never truncated
    pf_raw = solve_renewal_proforma(**_sample_proforma_inputs())
    flat = _extract_flat_metrics(pf_raw)
    assert "dynamic_payback_years" in flat, flat
    assert "peak_funding_gap_cny" in flat, flat
    assert "break_even_far" in flat, flat
    assert "npv_cny" in flat and "irr_pct" in flat, flat

    engine, folder, ws_path, _ws_sha, pm_path, pm_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    try:
        # Remove `plot_massing_schemes` row for plot 102 ONLY (partial missing target_far: 1 of 2 plots!)
        db = engine._get_connection(PID)
        db.execute("DELETE FROM plot_massing_schemes WHERE plot_id = 102")
        db.execute("CHECKPOINT")
        _close_engine(engine)
        ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
        engine._get_connection(PID)

        # 4b. Tool pack `solve_district_capacity_transfer` MUST return insufficient_data on partial missing target_far
        reg = build_default_registry(include_extensions=True)
        pipeline = ToolExecutionPipeline(reg)
        agent_tools = AgentToolRegistry(reg, mode="general")
        agent_tools.load_pack("pack_district_economics_rural")
        snap = agent_tools.capture_turn_snapshot()
        ctx = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="auto_sandbox",
            agent_tools=agent_tools,
        )
        tool_cap = pipeline.execute(
            "solve_district_capacity_transfer",
            {"unit_total_gfa_cap_m2": 50_000.0},
            ctx,
            turn_snapshot=snap,
        )
        assert tool_cap["status"] == "insufficient_data", tool_cap
        assert tool_cap["result"]["reason_code"] == "MISSING_PARCEL_BASE_FAR"
        assert any("plot_102" in m for m in tool_cap["result"]["missing_inputs"]), tool_cap["result"]

        app = backend_main.create_app()
        with TestClient(app, headers={"X-UD-Token": "test-token"}, raise_server_exceptions=False) as client:
            backend_main._spatial_warmup_done.wait(10.0)
            _close_engine(engine)
            ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
            engine._get_connection(PID)

            # 4c. HTTP POST /capacity-transfer with partial missing workspace target_far -> full CapacityTransferResponse
            r_partial = client.post(
                "/api/v1/harness-district/capacity-transfer",
                json={"project_id": PID, "unit_total_gfa_cap_m2": 50_000.0, "parcels": [], "persist": False},
            )
            assert r_partial.status_code == 200, r_partial.text
            pdata = r_partial.json()
            assert pdata["status"] == "insufficient_data"
            assert pdata["reason_code"] == "MISSING_PARCEL_BASE_FAR"
            assert any("plot_102" in m for m in pdata["missing_inputs"]), pdata
            assert pdata["parcels"] == []
            assert pdata["unit_total_gfa_cap_m2"] == 50_000.0
            assert pdata["before_unit_gfa_m2"] is None
            assert pdata["after_unit_gfa_m2"] is None
            assert pdata["total_transferred_gfa_m2"] is None
            assert pdata["unabsorbed_gfa_m2"] is None
            assert pdata["unit_balance_ok"] is None
            assert pdata["traffic_capacity_status"] == "insufficient_data"
            assert pdata.get("disclaimer")

            # 4d. `RenewalProFormaBody` with extreme 1e200 MUST return HTTP 422 (NOT 500!)
            for extreme_field in ("site_area_m2", "sale_price_per_m2", "government_subsidy_cny", "infra_share_cny"):
                r_ext = client.post(
                    "/api/v1/harness-district/renewal-proforma",
                    json={"project_id": PID, **_sample_proforma_inputs(), extreme_field: 1e200, "persist": False},
                )
                assert r_ext.status_code == 422, f"{extreme_field}=1e200 got {r_ext.status_code}: {r_ext.text}"

            # 4e. `post_renewal_proforma` exposes operator_rev, disclaimer, planning_conditions_meta & locked_conditions_meta
            r_pf_valid = client.post(
                "/api/v1/harness-district/renewal-proforma",
                json={"project_id": PID, **_sample_proforma_inputs(), "persist": True},
            )
            assert r_pf_valid.status_code == 200, r_pf_valid.text
            pf_valid = r_pf_valid.json()
            assert pf_valid.get("operator_rev")
            assert pf_valid.get("disclaimer")
            assert isinstance(pf_valid.get("planning_conditions_meta"), dict)
            assert pf_valid.get("locked_conditions_meta") == pf_valid["planning_conditions_meta"]
            valid_model_id = pf_valid["model_id"]

            # Follow-up insufficient_data run with persist=True MUST NOT persist or clobber dossier summary!
            pf_empty_price = _sample_proforma_inputs()
            pf_empty_price.pop("sale_price_per_m2")
            r_pf_insuff = client.post(
                "/api/v1/harness-district/renewal-proforma",
                json={"project_id": PID, **pf_empty_price, "persist": True},
            )
            assert r_pf_insuff.status_code == 200, r_pf_insuff.text
            pf_insuff_data = r_pf_insuff.json()
            assert pf_insuff_data["status"] == "insufficient_data"
            assert "model_id" not in pf_insuff_data
            assert pf_insuff_data.get("operator_rev")
            assert pf_insuff_data.get("disclaimer")
            assert pf_insuff_data.get("locked_conditions_meta") == pf_insuff_data.get("planning_conditions_meta")

            # Also verify dossier prefers valid row even if an insufficient_data row exists directly in DuckDB!
            prop_db_path = folder / "harness-proposals.duckdb"
            with duckdb.connect(str(prop_db_path)) as pdb:
                pdb.execute(
                    """
                    INSERT INTO renewal_proforma_models VALUES (
                        ?, 'pf_insuff_newer', 'empty', 'insufficient_data', 'MISSING_PROFORMA_INPUTS',
                        '{}', '{"status":"insufficient_data"}', 'dig_ins', 'human_ui', NULL, '2099-01-01T00:00:00+00:00'
                    )
                    """,
                    [PID],
                )
            dos = assemble_delivery_dossier(engine, folder, PID, generate_figures=False)
            assert dos["district_economics_summary"]["latest_renewal_proforma"]["model_id"] == valid_model_id

            # Also verify district_capacity_transfers prefers valid row over newer insufficient_data row
            r_cap_valid = client.post(
                "/api/v1/harness-district/capacity-transfer",
                json={
                    "project_id": PID,
                    "unit_total_gfa_cap_m2": 60_000.0,
                    "parcels": _sample_capacity_parcels(),
                    "persist": True,
                },
            )
            assert r_cap_valid.status_code == 200, r_cap_valid.text
            valid_tid = r_cap_valid.json()["transfer_id"]
            with duckdb.connect(str(prop_db_path)) as pdb:
                pdb.execute(
                    """
                    INSERT INTO district_capacity_transfers VALUES (
                        ?, 'cap_insuff_newer', 'empty', 'tod_priority', 'insufficient_data', 'NO_PARCELS',
                        50000.0, 0.0, 0.0, FALSE, NULL, '{}', '{"status":"insufficient_data"}',
                        '2099-01-01T00:00:00+00:00'
                    )
                    """,
                    [PID],
                )
            dos2 = assemble_delivery_dossier(engine, folder, PID, generate_figures=False)
            assert dos2["district_economics_summary"]["latest_capacity_transfer"]["transfer_id"] == valid_tid

            # 4f. Explicit `null` on optional defaulted fields across all 3 bodies -> HTTP 200 (NOT 422!)
            r_net_null = client.post(
                "/api/v1/harness-district/network-subdivision",
                json={
                    "project_id": PID,
                    "op": "widen_road",
                    "target_road_ref": "road_1",
                    "parcel_refs": ["plot_101"],
                    "existing_width_m": 10.0,
                    "proposed_width_m": 18.0,
                    "new_width_m": None,
                    "min_buildable_area_m2": None,
                    "chamfer_m": None,
                    "split_axis": None,
                    "internal_road_width_m": None,
                    "persist": False,
                },
            )
            assert r_net_null.status_code == 200, r_net_null.text
            widen_data = r_net_null.json()
            assert widen_data["status"] == "ok"
            assert "deducted_area_m2" in widen_data
            assert widen_data["deducted_area_m2"] == widen_data["total_deducted_area_m2"]

            r_own_null = client.post(
                "/api/v1/harness-district/ownership",
                json={
                    "project_id": PID,
                    "renewal_mode": None,
                    "records": [
                        {
                            "parcel_id": "plot_101",
                            "ownership_class": "state_owned_granted",
                            "area_m2": 10_000.0,
                            "household_count": None,
                            "consent_rate_pct": 100.0,
                        }
                    ],
                },
            )
            assert r_own_null.status_code == 200, r_own_null.text
            assert r_own_null.json()["records"][0]["household_count"] == 0

            r_pf_null = client.post(
                "/api/v1/harness-district/renewal-proforma",
                json={
                    "project_id": PID,
                    **_sample_proforma_inputs(),
                    "resettlement_return_gfa_m2": None,
                    "public_handover_gfa_m2": None,
                    "self_held_operating_gfa_m2": None,
                    "underground_gfa_m2": None,
                    "government_subsidy_cny": None,
                    "debt_ratio_pct": None,
                    "debt_interest_rate_pct": None,
                    "persist": False,
                },
            )
            assert r_pf_null.status_code == 200, r_pf_null.text
            assert r_pf_null.json()["status"] in ("ok", "blocked")

            r_rc_null = client.post(
                "/api/v1/harness-planning/rural-consolidation",
                json={
                    "project_id": PID,
                    **_sample_rural_payload(intrude_flood=False),
                    "village_name": None,
                    "reclamation_yield_ratio": None,
                    "village_self_retained_quota_m2": None,
                    "geohazard_buffer_m": None,
                    "persist": False,
                },
            )
            assert r_rc_null.status_code == 200, r_rc_null.text
            assert r_rc_null.json()["status"] == "ok"

            assert sha256(pm_path.read_bytes()).hexdigest() == pm_sha_before
            _close_engine(engine)
            assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
    finally:
        _close_engine(engine)


def test_connect_dead_end_t_junction_noding_survives_sub_ulp_and_reprojection_drift():
    """Regression for cross-OS / GEOS 3.14 / PROJ 3.8 floating-point T-junction noding:
    - Reprojected WGS-84 roads with ~1e-10 m ULP drift at T-junctions MUST still node
      cleanly in `_build_planar_road_graph` (both `before` and `after`).
    - `connect_dead_end_road` across slanted / rotated networks (where `nearest_points`
      rounds +/-1 ULP across the destination line) MUST deterministically yield
      `dead_end_delta == -1` and `intersection_delta == 1`.
    - Gaps strictly exceeding `_VERTEX_SNAP_TOL_M` (0.05 m), e.g. 0.08 m, MUST NOT snap.
    """
    import math

    from desktop.backend.harness_district.network_subdivision import (
        _build_planar_road_graph,
        connect_dead_end_road,
    )

    # 1. Exact workspace-seeded network round-tripped through WGS-84
    roads = [
        {"road_ref": "road_1", "geometry": _line_wgs84(CD_LON, CD_LAT, [(0, 0), (200, 0)])},
        {"road_ref": "road_2", "geometry": _line_wgs84(CD_LON, CD_LAT, [(0, 120), (200, 120)])},
        {"road_ref": "road_3", "geometry": _line_wgs84(CD_LON, CD_LAT, [(0, 0), (0, 120)])},
        {"road_ref": "road_4", "geometry": _line_wgs84(CD_LON, CD_LAT, [(100, 0), (100, 75)])},
    ]
    res = connect_dead_end_road(roads, target_road_ref="road_4", connect_to_road_ref="road_2")
    assert res["status"] == "ok"
    assert res["before"]["intersection_count"] == 1
    assert res["before"]["dead_end_count"] == 3
    assert res["after"]["intersection_count"] == 2
    assert res["after"]["dead_end_count"] == 2
    assert res["delta"]["dead_end_delta"] == -1
    assert res["delta"]["intersection_delta"] == 1

    # 2. Direct 1-ULP short T-junction at UTM scale (~3.39e6 m) MUST node cleanly
    y_utm = 3393454.150099553
    x_utm = 412107.44599811244
    road_top = LineString([(x_utm, y_utm), (x_utm + 200.0, y_utm)])
    road_bot = LineString([(x_utm, y_utm - 120.0), (x_utm + 200.0, y_utm - 120.0)])
    road_west = LineString([(x_utm, y_utm - 120.0), (x_utm, y_utm)])
    # Stop 1 ULP short of road_top and 1 ULP short of road_bot
    spur_1ulp = LineString([
        (x_utm + 100.0, math.nextafter(y_utm - 120.0, math.inf)),
        (x_utm + 100.0, math.nextafter(y_utm, -math.inf)),
    ])
    g_1ulp, _, _ = _build_planar_road_graph([road_top, road_bot, road_west, spur_1ulp])
    assert sum(1 for _, deg in g_1ulp.degree() if deg == 1) == 2
    assert sum(1 for _, deg in g_1ulp.degree() if deg >= 3) == 2

    # 3. 0.08 m gap (> 0.05 m tolerance) MUST NOT snap
    spur_far = LineString([(x_utm + 100.0, y_utm - 120.0 + 0.08), (x_utm + 100.0, y_utm - 45.0)])
    g_far, _, _ = _build_planar_road_graph([road_top, road_bot, road_west, spur_far])
    assert sum(1 for _, deg in g_far.degree() if deg >= 3) == 0
    assert sum(1 for _, deg in g_far.degree() if deg == 1) == 4

    # 4. Slanted / rotated networks where nearest_points hits +/-1 ULP rounding
    for deg in (13, 29, 47, 61, 79, 113, 137, 163):
        rad = math.radians(deg)
        c, s = math.cos(rad), math.sin(rad)

        def _rot(x: float, y: float) -> tuple[float, float]:
            return (x * c - y * s, x * s + y * c)

        rot_roads = [
            {"road_ref": "road_1", "geometry": _line_wgs84(CD_LON, CD_LAT, [_rot(0, 0), _rot(200, 0)])},
            {"road_ref": "road_2", "geometry": _line_wgs84(CD_LON, CD_LAT, [_rot(0, 120), _rot(200, 120)])},
            {"road_ref": "road_3", "geometry": _line_wgs84(CD_LON, CD_LAT, [_rot(0, 0), _rot(0, 120)])},
            {"road_ref": "road_4", "geometry": _line_wgs84(CD_LON, CD_LAT, [_rot(100, 0), _rot(100, 75)])},
        ]
        rot_res = connect_dead_end_road(rot_roads, target_road_ref="road_4", connect_to_road_ref="road_2")
        assert rot_res["status"] == "ok", f"angle={deg}: {rot_res}"
        assert rot_res["delta"]["dead_end_delta"] == -1, f"angle={deg}: {rot_res['delta']}"
        assert rot_res["delta"]["intersection_delta"] == 1, f"angle={deg}: {rot_res['delta']}"
