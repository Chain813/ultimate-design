"""Strict TDD integration & security tests for L6-E Task 3:
- `pack_planning_cartography` (5 Agent Tools: 4 proposal_write + 1 read_only)
- Registry catalog parity (`include_extensions=False`: 7/37, `include_extensions=True`: 14/82,
  `verify_tool_catalog` clean, ZERO tools mutating `planning_conditions_ledger` or `parcel_ownership_registry`)
- Full `ToolExecutionPipeline` guards (`balanced`: 4 compile_* ask, `list_cartography_artifacts` auto;
  `read_only`: denies all 4 writes; `SECTION_WIDTH_MISMATCH` never persists/registers figure;
  `RAW_COORDINATES_FORBIDDEN` hard-rejected)
- All 6 HTTP endpoints (`/api/v1/harness-cartography/*`) via `backend_main.create_app()` + `X-UD-Token`
  (401 auth, 422 `extra="forbid"`, 400 `RAW_COORDINATES_FORBIDDEN`, `SECTION_WIDTH_MISMATCH` non-persisted,
   409 duplicate IDs, happy-path Control Unit Sheet + Street Section + Streetscape Elevation + Structure Diagram,
   `GET /artifacts` read-only, `GET /artifacts/{id}/download` for `svg`/`png`/`dxf` with RFC 5987 headers,
   GB 45438-2025 header & PNG metadata, XML SVG validation, `ezdxf.read()` DXF roundtrip, 404/400 error handling)
- Direct precompiled SVG+PNG passthrough in `FigureGalleryStore` for all 4 L6-E tools (no duplicate renders) +
  all 12 L6-E `_semantic_style` cartographic rules in `renderer.py`
- `DeliveryDossier` `planning_cartography_summary` strictly read-only aggregation & deliverables inventory sync
- 0-byte SHA-256 immutability on `workspace.duckdb`, `project-materials.duckdb`, and read-only
  `harness-proposals.duckdb` (both missing and populated), plus 0-byte diff on `kernel.py`,
  `runner.py`, and `SpatialMap3D.tsx`.
"""
from __future__ import annotations

from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

from docx import Document
import duckdb
import ezdxf
from fastapi.testclient import TestClient
from PIL import Image
from shapely.geometry import LineString, Point, box

from desktop.backend import main as backend_main, project_materials as pm
from desktop.backend.harness_cartography import (
    CARTOGRAPHY_SUMMARY_REV,
    CONTROL_UNIT_SHEET_REV,
    PACK_ID,
    PACK_PLANNING_CARTOGRAPHY,
    STREET_SECTION_REV,
    STREETSCAPE_ELEVATION_REV,
    STRUCTURE_DIAGRAM_REV,
    ContractError,
    ControlUnitSheetStore,
    StreetSectionStore,
    StructureDiagramStore,
    assert_semantic_spec_no_raw_coords,
    compile_control_unit_sheet_bundle,
    compile_spatial_structure_diagram,
    compile_street_cross_section,
    compile_streetscape_elevation,
    list_cartography_artifacts_ro,
    resolve_cartography_artifact_download_ro,
)
from desktop.backend.harness_core.tool_packs import build_default_registry
from desktop.backend.harness_core.tool_pipeline import ToolExecutionPipeline
from desktop.backend.harness_core.tool_registry import (
    AgentToolRegistry,
    ToolContext,
    verify_tool_catalog,
)
from desktop.backend.harness_delivery.dossier import assemble_delivery_dossier
from desktop.backend.harness_figures import FigureGalleryStore
from desktop.backend.harness_figures.renderer import VISUAL_TOOL_SPECS, _semantic_style
from desktop.backend.harness_planning.conditions_ledger import PlanningConditionsLedgerStore
from desktop.backend.harness_r0 import scope as r0_scope, spatial
from desktop.backend.harness_s6.compliance import GB45438_STANDARD, read_png_gb45438_metadata
from desktop.backend.harness_sp1.store import WorkingAnchorStore
from src.core import runtime_adapter, spatial_engine_v2 as spatial_v2

PID = "l6e_task3_site"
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


def _point_wgs84(lon0: float, lat0: float, dx: float, dy: float) -> dict:
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin_m = plane.project(Point(lon0, lat0))
    return plane.output(Point(origin_m.x + dx, origin_m.y + dy))


def _make_docx(paragraphs: list[str]) -> bytes:
    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _sample_24m_zones() -> list[dict]:
    return [
        {"kind": "sidewalk", "width_m": 3.0, "label": "西侧人行道"},
        {"kind": "amenity_tree", "width_m": 1.5, "label": "西侧树池"},
        {"kind": "cycle_track", "width_m": 2.5, "label": "西侧慢行道"},
        {"kind": "motor_lane", "width_m": 3.5, "label": "北向机动车道"},
        {"kind": "bus_lane", "width_m": 3.5, "label": "公交专用道"},
        {"kind": "median", "width_m": 1.5, "label": "中央分隔带"},
        {"kind": "motor_lane", "width_m": 3.5, "label": "南向机动车道"},
        {"kind": "cycle_track", "width_m": 2.0, "label": "东侧慢行道"},
        {"kind": "sidewalk", "width_m": 3.0, "label": "东侧人行道"},
    ]  # sum = 24.0m


def _sample_mismatched_zones() -> list[dict]:
    return [
        {"kind": "sidewalk", "width_m": 3.0},
        {"kind": "motor_lane", "width_m": 3.5},
        {"kind": "motor_lane", "width_m": 3.5},
        {"kind": "sidewalk", "width_m": 3.0},
    ]  # sum = 13.0m != 24.0m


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
    engine.create_project(PID, name="L6E法定控规图则与参数化制图集成测试", city="成都", clone_default=False)
    engine.switch_project(PID)
    monkeypatch.setattr(spatial_v2, "_ENGINE_SINGLETON", engine)
    monkeypatch.setattr(spatial_v2, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)

    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)

    # Site boundary covering 0..240 x 0..160
    boundary_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, -20, -25, 240, 160))
    # Two adjacent parcels: plot 101 (0..120 x 0..100) and plot 102 (136..220 x 0..100)
    plot1_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 0, 0, 120, 100))
    plot2_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 136, 0, 220, 100))
    # South arterial (30m wide, centerline at y=-15) and East branch (16m wide, centerline at x=128)
    road1_gj = json.dumps(_line_wgs84(CD_LON, CD_LAT, [(-20, -15), (240, -15)]))
    road2_gj = json.dumps(_line_wgs84(CD_LON, CD_LAT, [(128, -35), (128, 150)]))
    # Buildings on north side of South arterial (within 35m corridor depth!)
    bldg1_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 12, 4, 42, 22))
    bldg2_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 54, 4, 88, 24))
    bldg3_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 150, 4, 188, 22))

    db.execute(
        """
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'L6E测试控规单元', 48100.0, 104.066, 30.572, 104.070, 30.575, ST_GeomFromGeoJSON(?));
        """,
        [boundary_gj],
    )
    db.execute(
        """
        INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (101, 'A-01 核心商住地块', 12000.0, 104.066, 30.572, 104.068, 30.574, ST_GeomFromGeoJSON(?)),
            (102, 'A-02 东侧配套地块', 8400.0, 104.068, 30.572, 104.070, 30.574, ST_GeomFromGeoJSON(?));
        """,
        [plot1_gj, plot2_gj],
    )
    db.execute(
        """
        INSERT INTO roads(road_id, osm_id, name, fclass, level, road_type, length_m, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (1, 'osm_cd_r1', '人民南主干道', 'primary', 1, '主干路', 260.0, 104.066, 30.572, 104.070, 30.573, ST_GeomFromGeoJSON(?)),
            (2, 'osm_cd_r2', '东侧支路', 'residential', 3, '支路', 185.0, 104.067, 30.572, 104.069, 30.575, ST_GeomFromGeoJSON(?));
        """,
        [road1_gj, road2_gj],
    )
    db.execute(
        """
        INSERT INTO buildings(bldg_id, floor, height_m, is_historical, hist_name, footprint_m2, geom)
        VALUES
            (201, 5.0, 18.0, FALSE, '沿街商业裙房1号', 540.0, ST_GeomFromGeoJSON(?)),
            (202, 12.0, 42.0, FALSE, '沿街办公主楼2号', 680.0, ST_GeomFromGeoJSON(?)),
            (203, 6.0, 21.0, TRUE, '东侧历史风貌建筑3号', 684.0, ST_GeomFromGeoJSON(?));
        """,
        [bldg1_gj, bldg2_gj, bldg3_gj],
    )
    db.execute("CHECKPOINT")

    pm.access(
        engine,
        PID,
        upload=("成都控规图则底稿说明.docx", _make_docx(["L6E只读资料样本，严禁改写底库。"])),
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


# ── 1. Catalog Parity (7/37 base vs 14/82 extended), Re-Exports, Renderer & Security ──


def test_l6e_catalog_parity_reexports_renderer_styles_and_zero_forbidden_writes():
    # All public re-exports from desktop.backend.harness_cartography
    for sym in (
        PACK_ID,
        PACK_PLANNING_CARTOGRAPHY,
        CARTOGRAPHY_SUMMARY_REV,
        CONTROL_UNIT_SHEET_REV,
        STREET_SECTION_REV,
        STREETSCAPE_ELEVATION_REV,
        STRUCTURE_DIAGRAM_REV,
        ControlUnitSheetStore,
        StreetSectionStore,
        StructureDiagramStore,
        ContractError,
        assert_semantic_spec_no_raw_coords,
        compile_control_unit_sheet_bundle,
        compile_street_cross_section,
        compile_streetscape_elevation,
        compile_spatial_structure_diagram,
        list_cartography_artifacts_ro,
        resolve_cartography_artifact_download_ro,
    ):
        assert sym is not None

    assert PACK_ID == "pack_planning_cartography"
    assert PACK_PLANNING_CARTOGRAPHY.title == "控规法定图则与参数化制图"
    assert PACK_PLANNING_CARTOGRAPHY.default_loaded_for_modes == ()

    # Base registry stays exact 7 packs / 37 tools
    base_reg = build_default_registry(include_extensions=False)
    base_rep = verify_tool_catalog(base_reg)
    assert base_rep["ok"] is True, base_rep["issues"]
    assert base_rep["pack_count"] == 7
    assert base_rep["tool_count"] == 37

    # Extended registry mounts pack_planning_cartography -> >= 14 packs / >= 82 tools
    ext_reg = build_default_registry(include_extensions=True)
    ext_rep = verify_tool_catalog(ext_reg)
    assert ext_rep["ok"] is True, ext_rep["issues"]
    assert ext_rep["pack_count"] >= 14
    assert ext_rep["tool_count"] >= 82

    pack = ext_reg.get_pack("pack_planning_cartography")
    assert pack is not None
    assert pack.title == "控规法定图则与参数化制图"

    pack_tools = ext_reg.list_tools("pack_planning_cartography")
    expected_names = {
        "compile_control_unit_sheet",
        "compile_street_cross_section",
        "compile_streetscape_elevation",
        "compile_spatial_structure_diagram",
        "list_cartography_artifacts",
    }
    assert {t.name for t in pack_tools} == expected_names

    by_name = {t.name: t for t in pack_tools}
    for write_name in (
        "compile_control_unit_sheet",
        "compile_street_cross_section",
        "compile_streetscape_elevation",
        "compile_spatial_structure_diagram",
    ):
        assert by_name[write_name].risk_level == "proposal_write"
        assert by_name[write_name].requires_approval_in_balanced is True
        assert write_name in VISUAL_TOOL_SPECS

    assert by_name["list_cartography_artifacts"].risk_level == "read_only"
    assert by_name["list_cartography_artifacts"].requires_approval_in_balanced is False

    # All 12 L6-E semantic overlay layers have dedicated non-default styles in renderer.py
    default_sentinel = "#123456"
    for layer_props in (
        {"layer": "control_redline"},
        {"layer": "control_setback"},
        {"layer": "control_no_access"},
        {"layer": "control_entry_arrow"},
        {"layer": "streetscape_corridor_axis"},
        {"layer": "streetscape_facade_building"},
        {"layer": "diagram_axis"},
        {"layer": "diagram_core"},
        {"layer": "diagram_cluster"},
        {"layer": "diagram_corridor"},
        {"layer": "diagram_gateway"},
        {"layer": "diagram_renewal_action"},
    ):
        edge, _face, _lw, _alpha, label = _semantic_style(layer_props, default_sentinel)
        assert edge != default_sentinel, f"Layer fell back to default style: {layer_props}"
        assert label != "分析图层要素", f"Layer fell back to generic legend: {layer_props}"

    # HARD SECURITY PROOF across ALL 82 tools:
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
    assert len(all_tools) >= 82
    for tool in all_tools:
        low = tool.name.lower()
        for bad in forbidden_substrings:
            assert bad not in low, f"Forbidden write tool registered: {tool.name}"
        if "ownership" in low:
            assert tool.risk_level == "read_only"


# ── 2. ToolExecutionPipeline Guards, Direct Precompiled Figures & Immutability ──


def test_pack_planning_cartography_pipeline_guards_figures_and_immutability(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before, pm_path, pm_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    try:
        prop_db_path = folder / "harness-proposals.duckdb"
        assert not prop_db_path.exists()

        reg = build_default_registry(include_extensions=True)
        pipeline = ToolExecutionPipeline(reg)
        agent_tools = AgentToolRegistry(reg, mode="general")
        agent_tools.load_pack("pack_planning_cartography")
        snap = agent_tools.capture_turn_snapshot()

        # 2a. `read_only` preset: `list_cartography_artifacts` auto-runs without creating DB;
        # ALL 4 compile_* tools are strictly DENIED!
        ctx_ro = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="read_only",
            agent_tools=agent_tools,
            extra={"skip_ledger_write": True},
        )
        list_ro = pipeline.execute("list_cartography_artifacts", {}, ctx_ro, turn_snapshot=snap)
        assert list_ro["guard_decision"] == "approve"
        assert list_ro["status"] == "ok"
        assert list_ro["result"]["total_count"] == 0
        assert not prop_db_path.exists()

        for tool_name, sample_args in (
            ("compile_control_unit_sheet", {"parcel_ref": "plot_101"}),
            (
                "compile_street_cross_section",
                {"street_name": "测试街", "road_class": "collector", "redline_width_m": 24.0, "zones": _sample_24m_zones()},
            ),
            ("compile_streetscape_elevation", {"street_name": "人民南主干道"}),
            (
                "compile_spatial_structure_diagram",
                {"diagram_kind": "spatial_structure", "title": "空间结构图", "spec": {"cores": [{"ref": "plot_101"}]}},
            ),
        ):
            deny_res = pipeline.execute(tool_name, sample_args, ctx_ro, turn_snapshot=snap)
            assert deny_res["guard_decision"] == "deny", tool_name
            assert deny_res["status"] == "blocked", tool_name
        assert not prop_db_path.exists()

        # 2b. `balanced` preset: ALL 4 compile_* tools require approval (`ask` -> `waiting_approval`),
        # while `list_cartography_artifacts` auto-approves!
        ctx_bal = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="balanced",
            agent_tools=agent_tools,
            extra={"skip_ledger_write": True},
        )
        list_bal = pipeline.execute("list_cartography_artifacts", {}, ctx_bal, turn_snapshot=snap)
        assert list_bal["guard_decision"] == "approve"
        assert list_bal["status"] == "ok"

        for tool_name, sample_args in (
            ("compile_control_unit_sheet", {"parcel_ref": "plot_101"}),
            (
                "compile_street_cross_section",
                {"street_name": "测试街", "road_class": "collector", "redline_width_m": 24.0, "zones": _sample_24m_zones()},
            ),
            ("compile_streetscape_elevation", {"street_name": "人民南主干道"}),
            (
                "compile_spatial_structure_diagram",
                {"diagram_kind": "spatial_structure", "title": "空间结构图", "spec": {"cores": [{"ref": "plot_101"}]}},
            ),
        ):
            ask_res = pipeline.execute(tool_name, sample_args, ctx_bal, turn_snapshot=snap)
            assert ask_res["guard_decision"] == "ask", tool_name
            assert ask_res["status"] == "waiting_approval", tool_name
        assert not prop_db_path.exists()

        # 2c. Seed L6-A locked planning conditions + WorkingAnchor so tools pull them strictly read-only
        PlanningConditionsLedgerStore(folder, PID).lock_conditions(
            conditions={
                "max_far": 2.4,
                "max_height_m": 36.0,
                "max_bcr_pct": 35.0,
                "min_green_ratio_pct": 30.0,
                "min_setback_m": 6.0,
                "required_facilities_m2": {"kindergarten_m2": 1800, "community_center_m2": 800},
            },
            note="L6E锁定规划条件",
        )
        WorkingAnchorStore(folder, PID).create(
            kind="gate",
            label="南门形象锚点",
            geometry=_point_wgs84(CD_LON, CD_LAT, 60.0, -5.0),
            properties={"name": "南门形象锚点"},
            anchor_id="anc_south_gate",
        )

        # 2d. `auto_sandbox` preset: test negative guards + all 4 happy-path compilers + figure registration
        ctx = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="auto_sandbox",
            agent_tools=agent_tools,
        )

        # Mismatched street section -> blocked, NOT persisted, ZERO figures registered!
        bad_sec = pipeline.execute(
            "compile_street_cross_section",
            {
                "street_name": "宽度不守恒街",
                "road_class": "collector",
                "redline_width_m": 24.0,
                "zones": _sample_mismatched_zones(),
            },
            ctx,
            turn_snapshot=snap,
        )
        assert bad_sec["status"] == "blocked"
        assert bad_sec["result"]["reason_code"] == "SECTION_WIDTH_MISMATCH"
        assert bad_sec["result"]["persisted"] is False
        assert bad_sec["result"].get("figure") is None
        assert StreetSectionStore(folder, PID).list_designs() == []
        assert FigureGalleryStore(folder, PID).list_figures() == []

        # Raw coordinate injection on structure diagram -> RAW_COORDINATES_FORBIDDEN, ZERO figures!
        bad_diag = pipeline.execute(
            "compile_spatial_structure_diagram",
            {
                "diagram_kind": "spatial_structure",
                "title": "非法手写坐标图",
                "spec": {"axes": [{"id": "AX1", "coordinates": [[104.06, 30.57], [104.07, 30.58]]}]},
            },
            ctx,
            turn_snapshot=snap,
        )
        assert bad_diag["status"] == "error"
        assert bad_diag["reason_code"] == "RAW_COORDINATES_FORBIDDEN"
        assert StructureDiagramStore(folder, PID).list_layouts() == []
        assert FigureGalleryStore(folder, PID).list_figures() == []

        # Tool 1: compile_control_unit_sheet (workspace plots/roads fallback + locked L6-A conditions)
        cus_res = pipeline.execute(
            "compile_control_unit_sheet",
            {"parcel_ref": "plot_101", "unit_code": "CD-01-A", "land_use_code": "R2"},
            ctx,
            turn_snapshot=snap,
        )
        assert cus_res["status"] == "ok", cus_res
        assert cus_res["result"]["persisted"] is True
        assert cus_res["result"]["locked_conditions_meta"]["locked_active"] is True
        assert cus_res["result"]["effective_conditions"]["max_height_m"] == 36.0
        assert cus_res["result"].get("figure") is not None
        assert cus_res["result"]["figure"]["has_svg"] is True
        assert len(FigureGalleryStore(folder, PID).list_figures()) == 1  # No duplicate render!

        # Tool 2: compile_street_cross_section (valid 24m collector -> no double-save 409!)
        sec_res = pipeline.execute(
            "compile_street_cross_section",
            {
                "street_name": "天府示范街",
                "road_class": "collector",
                "redline_width_m": 24.0,
                "left_setback_m": 5.0,
                "right_setback_m": 5.0,
                "left_building_h_m": 18.0,
                "right_building_h_m": 21.0,
                "zones": _sample_24m_zones(),
            },
            ctx,
            turn_snapshot=snap,
        )
        assert sec_res["status"] == "ok", sec_res
        assert sec_res["result"]["persisted"] is True
        assert sec_res["result"].get("figure") is not None
        assert sec_res["result"]["figure"]["has_svg"] is True
        assert len(FigureGalleryStore(folder, PID).list_figures()) == 2  # Exactly +1

        # Tool 3: compile_streetscape_elevation (workspace roads + buildings fallback + locked max_height_m=36!)
        elev_res = pipeline.execute(
            "compile_streetscape_elevation",
            {"street_name": "人民南主干道", "road_ref": "road_1", "side": "north"},
            ctx,
            turn_snapshot=snap,
        )
        assert elev_res["status"] == "ok", elev_res
        assert elev_res["result"]["persisted"] is True
        assert elev_res["result"]["locked_max_height_m"] == 36.0
        assert elev_res["result"]["height_limit_source"] == "locked_conditions_ledger"
        assert "bldg_202" in elev_res["result"]["height_limit_breach_ids"] or "202" in str(
            elev_res["result"]["height_limit_breach_ids"]
        )
        assert elev_res["result"].get("figure") is not None
        assert elev_res["result"]["figure"]["has_svg"] is True
        assert len(FigureGalleryStore(folder, PID).list_figures()) == 3  # Exactly +1

        # Tool 4: compile_spatial_structure_diagram (grounded workspace basemap + working anchor!)
        anchors = WorkingAnchorStore(folder, PID).list()["items"]
        anchor_id = anchors[0]["anchor_id"]
        diag_res = pipeline.execute(
            "compile_spatial_structure_diagram",
            {
                "diagram_kind": "spatial_structure",
                "title": "一轴两节点空间结构意向图",
                "spec": {
                    "axes": [{"id": "AX-1", "label": "城市发展主轴", "road_refs": ["road_1"]}],
                    "cores": [{"id": "CORE-1", "label": "核心商务极", "ref": "plot_101"}],
                    "gateways": [{"id": "GW-1", "label": "南侧门户", "anchor_id": anchor_id}],
                },
            },
            ctx,
            turn_snapshot=snap,
        )
        assert diag_res["status"] == "ok", diag_res
        assert diag_res["result"]["persisted"] is True
        assert "svg_content" not in diag_res["result"]
        assert "png_base64" not in diag_res["result"]
        assert diag_res["result"].get("figure") is not None
        assert diag_res["result"]["figure"]["has_svg"] is True
        assert len(FigureGalleryStore(folder, PID).list_figures()) == 4  # Exactly +1

        # Verify ALL 4 L6-E figures registered directly with precompiled SVG + 300 DPI GB45438 PNG
        # BYTE-FOR-BYTE identical to the compiled cartography files (zero matplotlib re-render)!
        figs = FigureGalleryStore(folder, PID).list_figures()
        assert {f["source_tool"] for f in figs} == {
            "compile_control_unit_sheet",
            "compile_street_cross_section",
            "compile_streetscape_elevation",
            "compile_spatial_structure_diagram",
        }
        expected_artifact_ids = {
            "compile_control_unit_sheet": cus_res["result"]["artifact_id"],
            "compile_street_cross_section": sec_res["result"]["artifact_id"],
            "compile_streetscape_elevation": elev_res["result"]["artifact_id"],
            "compile_spatial_structure_diagram": diag_res["result"]["artifact_id"],
        }
        carto_dir = folder / "harness_exports" / "cartography"
        fg_store = FigureGalleryStore(folder, PID)
        for f in figs:
            png_p, _ = fg_store.resolve_figure_file(f["figure_id"], "png")
            svg_p, _ = fg_store.resolve_figure_file(f["figure_id"], "svg")
            png_bytes = png_p.read_bytes()
            svg_bytes = svg_p.read_bytes()
            aid = expected_artifact_ids[f["source_tool"]]
            assert sha256(png_bytes).hexdigest() == sha256((carto_dir / f"{aid}.png").read_bytes()).hexdigest()
            assert sha256(svg_bytes).hexdigest() == sha256((carto_dir / f"{aid}.svg").read_bytes()).hexdigest()
            gb = read_png_gb45438_metadata(png_bytes)
            assert gb is not None, f"Missing GB45438 metadata on precompiled figure {f['source_tool']}"
            ET.fromstring(svg_bytes.decode("utf-8"))

        # Tool 5: list_cartography_artifacts (strictly read-only on populated DB!)
        ctx_list_ro = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="read_only",
            agent_tools=agent_tools,
            extra={"skip_ledger_write": True},
        )
        prop_sha_before_list = sha256(prop_db_path.read_bytes()).hexdigest()
        list_res = pipeline.execute("list_cartography_artifacts", {}, ctx_list_ro, turn_snapshot=snap)
        assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_before_list
        assert list_res["status"] == "ok"
        assert list_res["result"]["total_count"] == 4
        assert list_res["result"]["counts"] == {
            "control_unit_sheet": 1,
            "street_section": 1,
            "streetscape_elevation": 1,
            "structure_diagram": 1,
        }

        # 0-byte SHA-256 immutability on workspace.duckdb & project-materials.duckdb
        assert sha256(pm_path.read_bytes()).hexdigest() == pm_sha_before
        _close_engine(engine)
        assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
    finally:
        _close_engine(engine)


# ── 3. All 6 HTTP Endpoints, Downloads (SVG/PNG/DXF), Security & DeliveryDossier Sync ──


def test_harness_cartography_http_routes_downloads_security_and_dossier_sync(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before, pm_path, pm_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    app = backend_main.create_app()
    prop_db_path = folder / "harness-proposals.duckdb"
    assert not prop_db_path.exists()

    try:
        # 1. Unauthorized requests MUST be rejected with 401/403 across ALL 6 endpoints
        with TestClient(app) as anon:
            for ep in (
                "/api/v1/harness-cartography/control-unit-sheet",
                "/api/v1/harness-cartography/street-section",
                "/api/v1/harness-cartography/streetscape-elevation",
                "/api/v1/harness-cartography/structure-diagram",
            ):
                assert anon.post(ep, json={"project_id": PID}).status_code in (401, 403), ep
            assert anon.get(f"/api/v1/harness-cartography/artifacts?project_id={PID}").status_code in (401, 403)
            assert anon.get(
                f"/api/v1/harness-cartography/artifacts/cus_fake/download?project_id={PID}&fmt=svg"
            ).status_code in (401, 403)

        with TestClient(app, headers={"X-UD-Token": "test-token"}) as client:
            backend_main._spatial_warmup_done.wait(10.0)
            _close_engine(engine)
            ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
            engine._get_connection(PID)

            # 2. Strict extra="forbid" -> HTTP 422 on unknown fields across all 4 POST routes
            for ep in (
                "/api/v1/harness-cartography/control-unit-sheet",
                "/api/v1/harness-cartography/street-section",
                "/api/v1/harness-cartography/streetscape-elevation",
                "/api/v1/harness-cartography/structure-diagram",
            ):
                r_bad = client.post(ep, json={"project_id": PID, "unexpected_extra_key": 1})
                assert r_bad.status_code == 422, f"{ep}: {r_bad.status_code} {r_bad.text}"

            # Negative width schema rejection -> 422
            r_neg_w = client.post(
                "/api/v1/harness-cartography/street-section",
                json={
                    "project_id": PID,
                    "street_name": "非法路宽",
                    "road_class": "collector",
                    "redline_width_m": -10.0,
                    "zones": _sample_24m_zones(),
                },
            )
            assert r_neg_w.status_code == 422

            # 3. GET /artifacts when harness-proposals.duckdb does NOT exist -> strictly RO (no file created!)
            r_art0 = client.get("/api/v1/harness-cartography/artifacts", params={"project_id": PID})
            assert r_art0.status_code == 200, r_art0.text
            art0 = r_art0.json()
            assert art0["project_id"] == PID
            assert art0["total_count"] == 0
            assert art0["counts"] == {
                "control_unit_sheet": 0,
                "street_section": 0,
                "streetscape_elevation": 0,
                "structure_diagram": 0,
            }
            assert art0["items"] == []
            assert "disclaimer" in art0
            assert not prop_db_path.exists()

            # 4. POST /structure-diagram with raw coordinates -> HTTP 400 RAW_COORDINATES_FORBIDDEN!
            r_raw = client.post(
                "/api/v1/harness-cartography/structure-diagram",
                json={
                    "project_id": PID,
                    "diagram_kind": "spatial_structure",
                    "title": "手写坐标攻击测试",
                    "spec": {"axes": [{"id": "AX", "coordinates": [[104.066, 30.572], [104.070, 30.574]]}]},
                },
            )
            assert r_raw.status_code == 400, r_raw.text
            assert "RAW_COORDINATES_FORBIDDEN" in str(r_raw.json().get("detail", ""))
            assert not prop_db_path.exists()

            # 5. POST /street-section width mismatch -> HTTP 200 status="blocked", non-persisted, no DB created!
            r_mis = client.post(
                "/api/v1/harness-cartography/street-section",
                json={
                    "project_id": PID,
                    "street_name": "宽度冲突街",
                    "road_class": "collector",
                    "redline_width_m": 24.0,
                    "zones": _sample_mismatched_zones(),
                    "persist": True,
                },
            )
            assert r_mis.status_code == 200, r_mis.text
            mis_data = r_mis.json()
            assert mis_data["status"] == "blocked"
            assert mis_data["reason_code"] == "SECTION_WIDTH_MISMATCH"
            assert mis_data["persisted"] is False
            assert mis_data["figure"] is None
            assert mis_data["available_formats"] == []
            assert not prop_db_path.exists()

            # 6. POST /streetscape-elevation with empty corridor buildings -> insufficient_data, non-persisted!
            r_elev_empty = client.post(
                "/api/v1/harness-cartography/streetscape-elevation",
                json={
                    "project_id": PID,
                    "street_name": "无人街",
                    "road_ref": "road_1",
                    "buildings": [],
                    "side": "north",
                    "persist": True,
                },
            )
            assert r_elev_empty.status_code == 200, r_elev_empty.text
            elev_empty = r_elev_empty.json()
            assert elev_empty["status"] == "insufficient_data"
            assert elev_empty["persisted"] is False
            assert elev_empty["figure"] is None
            assert elev_empty["available_formats"] == []
            assert not prop_db_path.exists()

            # Verify persist=False across all 4 POST routes compiles cleanly with 0 DB writes!
            assert not prop_db_path.exists()
            r_dry_cus = client.post(
                "/api/v1/harness-cartography/control-unit-sheet",
                json={"project_id": PID, "parcel_ref": "plot_101", "persist": False},
            )
            assert r_dry_cus.status_code == 200 and r_dry_cus.json()["persisted"] is False
            r_dry_sec = client.post(
                "/api/v1/harness-cartography/street-section",
                json={
                    "project_id": PID,
                    "street_name": "预览断面",
                    "road_class": "collector",
                    "redline_width_m": 24.0,
                    "zones": _sample_24m_zones(),
                    "persist": False,
                },
            )
            assert r_dry_sec.status_code == 200 and r_dry_sec.json()["persisted"] is False
            r_dry_elev = client.post(
                "/api/v1/harness-cartography/streetscape-elevation",
                json={"project_id": PID, "street_name": "预览立面", "road_ref": "road_1", "persist": False},
            )
            assert r_dry_elev.status_code == 200 and r_dry_elev.json()["persisted"] is False
            r_dry_diag = client.post(
                "/api/v1/harness-cartography/structure-diagram",
                json={
                    "project_id": PID,
                    "diagram_kind": "spatial_structure",
                    "title": "预览意向图",
                    "spec": {"cores": [{"ref": "plot_101"}]},
                    "persist": False,
                },
            )
            assert r_dry_diag.status_code == 200 and r_dry_diag.json()["persisted"] is False
            assert not prop_db_path.exists()

            # Seed L6-A locked planning conditions for statutory verification
            PlanningConditionsLedgerStore(folder, PID).lock_conditions(
                conditions={
                    "max_far": 2.5,
                    "max_height_m": 36.0,
                    "max_bcr_pct": 32.0,
                    "min_green_ratio_pct": 35.0,
                    "min_setback_m": 5.0,
                    "required_facilities_m2": {"kindergarten_m2": 1600},
                },
                note="HTTP测试锁定控规条件",
            )

            # 7. Happy-path POST /control-unit-sheet (workspace fallback + duplicate 409!)
            r_cus = client.post(
                "/api/v1/harness-cartography/control-unit-sheet",
                json={
                    "project_id": PID,
                    "parcel_ref": "plot_101",
                    "unit_code": "CD-UNIT-01",
                    "parcel_name": "核心商住地块A",
                    "land_use_code": "R2",
                    "land_use_name": "二类居住用地",
                    "sheet_id": "cus_http_01",
                    "origin": "human",
                    "persist": True,
                },
            )
            assert r_cus.status_code == 200, r_cus.text
            cus = r_cus.json()
            assert cus["status"] == "ok"
            assert cus["project_id"] == PID
            assert cus["artifact_id"] == "cus_http_01"
            assert cus["artifact_kind"] == "control_unit_sheet"
            assert cus["persisted"] is True
            assert cus["figure"] is not None and cus["figure"]["has_svg"] is True
            assert cus["available_formats"] == ["svg", "png", "dxf"]
            assert set(cus["download_urls"].keys()) == {"svg", "png", "dxf"}
            assert cus["effective_conditions"]["max_far"] == 2.5

            # Duplicate sheet_id -> HTTP 409!
            r_cus_dup = client.post(
                "/api/v1/harness-cartography/control-unit-sheet",
                json={"project_id": PID, "parcel_ref": "plot_101", "sheet_id": "cus_http_01", "persist": True},
            )
            assert r_cus_dup.status_code == 409, r_cus_dup.text

            # 8. Happy-path POST /street-section (plus duplicate 409!)
            r_sec = client.post(
                "/api/v1/harness-cartography/street-section",
                json={
                    "project_id": PID,
                    "street_name": "人民南次干路断面",
                    "road_class": "collector",
                    "redline_width_m": 24.0,
                    "left_setback_m": 4.0,
                    "right_setback_m": 4.0,
                    "left_building_h_m": 18.0,
                    "right_building_h_m": 24.0,
                    "zones": _sample_24m_zones(),
                    "underground_pipes": [
                        {"kind": "water", "depth_m": 1.2, "offset_m": 2.0},
                        {"kind": "power", "depth_m": 1.0, "offset_m": 21.0},
                    ],
                    "design_id": "sec_http_01",
                    "origin": "human",
                    "persist": True,
                },
            )
            assert r_sec.status_code == 200, r_sec.text
            sec = r_sec.json()
            assert sec["status"] == "ok"
            assert sec["artifact_id"] == "sec_http_01"
            assert sec["artifact_kind"] == "street_section"
            assert sec["persisted"] is True
            assert sec["figure"] is not None and sec["figure"]["has_svg"] is True
            assert sec["available_formats"] == ["svg", "png", "dxf"]
            assert set(sec["download_urls"].keys()) == {"svg", "png", "dxf"}

            # Duplicate design_id -> HTTP 409!
            r_sec_dup = client.post(
                "/api/v1/harness-cartography/street-section",
                json={
                    "project_id": PID,
                    "street_name": "重复断面",
                    "road_class": "collector",
                    "redline_width_m": 24.0,
                    "zones": _sample_24m_zones(),
                    "design_id": "sec_http_01",
                    "persist": True,
                },
            )
            assert r_sec_dup.status_code == 409, r_sec_dup.text

            # 9. Happy-path POST /streetscape-elevation (workspace fallback + locked 36m max height)
            r_elev = client.post(
                "/api/v1/harness-cartography/streetscape-elevation",
                json={
                    "project_id": PID,
                    "street_name": "人民南主干道北侧立面",
                    "road_ref": "road_1",
                    "side": "north",
                    "corridor_depth_m": 35.0,
                    "design_id": "elev_http_01",
                    "origin": "human",
                    "persist": True,
                },
            )
            assert r_elev.status_code == 200, r_elev.text
            elev = r_elev.json()
            assert elev["status"] == "ok"
            assert elev["artifact_id"] == "elev_http_01"
            assert elev["artifact_kind"] == "streetscape_elevation"
            assert elev["persisted"] is True
            assert elev["locked_max_height_m"] == 36.0
            assert elev["figure"] is not None and elev["figure"]["has_svg"] is True
            assert elev["available_formats"] == ["svg", "png"]
            assert set(elev["download_urls"].keys()) == {"svg", "png"}

            # 10. Happy-path POST /structure-diagram (lean JSON response + duplicate 409!)
            r_diag = client.post(
                "/api/v1/harness-cartography/structure-diagram",
                json={
                    "project_id": PID,
                    "diagram_kind": "spatial_structure",
                    "title": "一轴两节点空间结构意向图",
                    "spec": {
                        "axes": [{"id": "AX-1", "label": "城市发展主轴", "road_refs": ["road_1"]}],
                        "cores": [
                            {"id": "C-1", "label": "核心极核", "ref": "plot_101"},
                            {"id": "C-2", "label": "东侧次中心", "ref": "plot_102", "tier": "secondary"},
                        ],
                        "clusters": [{"id": "CL-1", "label": "示范组团", "member_refs": ["plot_101", "plot_102"]}],
                    },
                    "layout_id": "sdiag_http_01",
                    "origin": "human",
                    "note": "HTTP端到端测试",
                    "persist": True,
                },
            )
            assert r_diag.status_code == 200, r_diag.text
            diag = r_diag.json()
            assert diag["status"] == "ok"
            assert diag["artifact_id"] == "sdiag_http_01"
            assert diag["artifact_kind"] == "structure_diagram"
            assert diag["persisted"] is True
            assert "svg_content" not in diag
            assert "png_base64" not in diag
            assert diag["figure"] is not None and diag["figure"]["has_svg"] is True
            assert diag["available_formats"] == ["svg", "png"]
            assert set(diag["download_urls"].keys()) == {"svg", "png"}

            # Duplicate layout_id -> HTTP 409!
            r_diag_dup = client.post(
                "/api/v1/harness-cartography/structure-diagram",
                json={
                    "project_id": PID,
                    "diagram_kind": "spatial_structure",
                    "title": "重复结构图",
                    "spec": {"cores": [{"ref": "plot_101"}]},
                    "layout_id": "sdiag_http_01",
                    "persist": True,
                },
            )
            assert r_diag_dup.status_code == 409, r_diag_dup.text

            # 11. GET /artifacts on POPULATED DB -> strictly 0-byte SHA-256 unchanged!
            prop_sha_before_ro = sha256(prop_db_path.read_bytes()).hexdigest()
            r_art4 = client.get("/api/v1/harness-cartography/artifacts", params={"project_id": PID})
            assert r_art4.status_code == 200, r_art4.text
            assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_before_ro
            art4 = r_art4.json()
            assert art4["total_count"] == 4
            assert art4["counts"] == {
                "control_unit_sheet": 1,
                "street_section": 1,
                "streetscape_elevation": 1,
                "structure_diagram": 1,
            }
            for item in art4["items"]:
                assert {
                    "artifact_id",
                    "artifact_kind",
                    "title",
                    "subtitle",
                    "status",
                    "reason_code",
                    "created_at",
                    "available_formats",
                    "download_urls",
                    "metrics",
                } <= set(item.keys())

            # 12. GET /artifacts/{id}/download across ALL formats (SVG, PNG, DXF) + header/content verification
            for aid, fmts in (
                ("cus_http_01", ("svg", "png", "dxf")),
                ("sec_http_01", ("svg", "png", "dxf")),
                ("elev_http_01", ("svg", "png")),
                ("sdiag_http_01", ("svg", "png")),
            ):
                for fmt in fmts:
                    r_dl = client.get(
                        f"/api/v1/harness-cartography/artifacts/{aid}/download",
                        params={"project_id": PID, "fmt": fmt},
                    )
                    assert r_dl.status_code == 200, f"{aid}.{fmt}: {r_dl.status_code} {r_dl.text}"
                    assert r_dl.headers.get("X-UD-GB45438-Standard") == GB45438_STANDARD
                    assert r_dl.headers.get("X-Content-Type-Options") == "nosniff"
                    cd = r_dl.headers.get("Content-Disposition", "")
                    assert "attachment;" in cd and "filename*=" in cd
                    payload = r_dl.content
                    if fmt == "svg":
                        root = ET.fromstring(payload.decode("utf-8"))
                        assert root.tag.endswith("svg")
                    elif fmt == "png":
                        with Image.open(io.BytesIO(payload)) as im:
                            assert im.format == "PNG"
                            assert im.width >= 1000 and im.height >= 600
                        gb = read_png_gb45438_metadata(payload)
                        assert gb is not None, f"Missing GB 45438 metadata on {aid}.png"
                    elif fmt == "dxf":
                        doc_back = ezdxf.read(io.StringIO(payload.decode("utf-8")))
                        assert doc_back.dxfversion == "AC1024"
                        assert int(doc_back.header.get("$INSUNITS", 0)) == 6

            # Download error handling: 404 unknown ID, 404 unavailable DXF on elevation/diagram, 400 bad fmt & traversal
            assert client.get(
                "/api/v1/harness-cartography/artifacts/cus_missing_999/download",
                params={"project_id": PID, "fmt": "svg"},
            ).status_code == 404
            assert client.get(
                "/api/v1/harness-cartography/artifacts/elev_http_01/download",
                params={"project_id": PID, "fmt": "dxf"},
            ).status_code == 404
            assert client.get(
                "/api/v1/harness-cartography/artifacts/sdiag_http_01/download",
                params={"project_id": PID, "fmt": "dxf"},
            ).status_code == 404
            assert client.get(
                "/api/v1/harness-cartography/artifacts/cus_http_01/download",
                params={"project_id": PID, "fmt": "exe"},
            ).status_code == 400
            for bad_id in ("con", "bad:ads", "a..b"):
                assert client.get(
                    f"/api/v1/harness-cartography/artifacts/{bad_id}/download",
                    params={"project_id": PID, "fmt": "svg"},
                ).status_code == 400, bad_id

            # Verify ALL GET /artifacts & GET /download left harness-proposals.duckdb 0-byte unchanged!
            assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_before_ro

            # 13. DeliveryDossier `planning_cartography_summary` strictly read-only (0-byte DB mutation!)
            prop_sha_pre_dossier = sha256(prop_db_path.read_bytes()).hexdigest()
            dossier = assemble_delivery_dossier(engine, folder, PID, generate_figures=False)
            assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_pre_dossier

            pcs = dossier["planning_cartography_summary"]
            assert pcs["operator_rev"] == CARTOGRAPHY_SUMMARY_REV
            assert pcs["status"] == "ok"
            assert pcs["total_count"] == 4
            assert pcs["counts"] == {
                "control_unit_sheet": 1,
                "street_section": 1,
                "streetscape_elevation": 1,
                "structure_diagram": 1,
            }
            assert pcs["latest_control_unit_sheet"]["sheet_id"] == "cus_http_01"
            assert pcs["latest_street_section"]["design_id"] == "sec_http_01"
            assert pcs["latest_streetscape_elevation"]["design_id"] == "elev_http_01"
            assert pcs["latest_structure_diagram"]["layout_id"] == "sdiag_http_01"
            assert isinstance(pcs.get("markdown_summary"), str) and len(pcs["markdown_summary"]) > 30
            assert "控规" in pcs["markdown_summary"]

            inv_sources = {item.get("source") for item in dossier["deliverables_inventory"]}
            assert "planning_cartography" in inv_sources

            # Verify Word report appendix embeds compiled cartography inventory with 0 contradictions
            from desktop.backend.harness_delivery.report_docx import generate_full_report_docx

            docx_bytes, docx_meta = generate_full_report_docx(dossier, mode="deterministic", origin="human")
            assert docx_meta["audit"]["contradiction_count"] == 0
            parsed_doc = Document(io.BytesIO(docx_bytes))
            all_table_text = "\n".join(
                cell.text for tbl in parsed_doc.tables for row in tbl.rows for cell in row.cells
            )
            assert "cus_http_01" in all_table_text
            assert "sec_http_01" in all_table_text
            assert "elev_http_01" in all_table_text
            assert "sdiag_http_01" in all_table_text

            # Verify dossier skips newer blocked / insufficient_data cartography rows!
            with duckdb.connect(str(prop_db_path)) as pdb:
                pdb.execute(
                    """
                    INSERT INTO control_unit_sheets VALUES (
                        ?, 'cus_blocked_newer', 'plot_101', NULL, 'blocked', 'blocked',
                        'SETBACK_COLLAPSED_ENVELOPE', 'l6e-control-unit-sheet.v1', NULL, 1000, 'human',
                        NULL, NULL, NULL, '{"status":"blocked"}', 'dig_blk', 999, '2099-01-01T00:00:00+00:00'
                    )
                    """,
                    [PID],
                )
                pdb.execute(
                    """
                    INSERT INTO structure_diagram_layouts VALUES (
                        ?, 'sdiag_insuff_newer', 'spatial_structure', 'empty', 'insufficient_data',
                        'EMPTY_DIAGRAM_SPEC', 'l6e-structure-diagram.v1', NULL, NULL, NULL, NULL,
                        NULL, NULL, NULL, '{}', '{"status":"insufficient_data"}', 'dig_ins', 999,
                        '2099-01-01T00:00:00+00:00'
                    )
                    """,
                    [PID],
                )
            prop_sha_pre_dossier2 = sha256(prop_db_path.read_bytes()).hexdigest()
            dossier2 = assemble_delivery_dossier(engine, folder, PID, generate_figures=False)
            assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_pre_dossier2
            pcs2 = dossier2["planning_cartography_summary"]
            assert pcs2["latest_control_unit_sheet"]["sheet_id"] == "cus_http_01"
            assert pcs2["latest_structure_diagram"]["layout_id"] == "sdiag_http_01"

            # Final 0-byte SHA-256 verification on workspace.duckdb & project-materials.duckdb
            assert sha256(pm_path.read_bytes()).hexdigest() == pm_sha_before
            _close_engine(engine)
            assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
    finally:
        _close_engine(engine)


def test_l6e_review_hardening_unmatched_refs_floor_mapping_and_download_filename(
    tmp_path: Path, monkeypatch
):
    """Regression suite for Task 3 & 4 review findings:
    - Unmatched explicit parcel_ref raises 422 PARCEL_REF_NOT_FOUND instead of substituting plots[0]
    - Unmatched explicit road_ref returns insufficient_data ROAD_REF_NOT_FOUND instead of substituting longest road
    - Invalid design_id on missing road returns 400 upfront
    - Workspace `buildings.floor` maps to `floors` for streetscape elevation
    - Tampered DuckDB artifact path pointing to a different filename returns 400 UNSAFE_ARTIFACT_PATH
    """
    engine, folder, _ws_path, _ws_sha, _pm_path, _pm_sha = _seed_workspace_project(tmp_path, monkeypatch)
    # Replace buildings with a single floor-only building (`height_m=NULL`, `floor=5.0`) on north side of road_1
    db = engine._get_connection(PID)
    b_floor_poly = _rect_wgs84(CD_LON, CD_LAT, 15.0, 4.0, 45.0, 22.0)
    db.execute("DELETE FROM buildings")
    db.execute(
        """
        INSERT INTO buildings(bldg_id, floor, height_m, is_historical, hist_name, footprint_m2, geom)
        VALUES (301, 5.0, NULL, FALSE, '五层商住楼', 540.0, ST_GeomFromGeoJSON(?))
        """,
        [json.dumps(b_floor_poly)],
    )
    db.execute("CHECKPOINT")
    try:
        app = backend_main.create_app()
        with TestClient(app) as client:
            headers = {"X-UD-Token": "test-token"}

            # 1. Unmatched explicit parcel_ref -> 422 PARCEL_REF_NOT_FOUND (never borrows plot_101!)
            r_bad_parcel = client.post(
                "/api/v1/harness-cartography/control-unit-sheet",
                headers=headers,
                json={"project_id": PID, "parcel_ref": "plot_does_not_exist_999"},
            )
            assert r_bad_parcel.status_code == 422
            assert "PARCEL_REF_NOT_FOUND" in str(r_bad_parcel.json())

            # 2. Unmatched explicit road_ref -> 200 insufficient_data ROAD_REF_NOT_FOUND (persisted=False)
            r_bad_road = client.post(
                "/api/v1/harness-cartography/streetscape-elevation",
                headers=headers,
                json={"project_id": PID, "street_name": "不存在道路", "road_ref": "road_nonexistent_999"},
            )
            assert r_bad_road.status_code == 200
            bad_road_body = r_bad_road.json()
            assert bad_road_body["status"] == "insufficient_data"
            assert bad_road_body["reason_code"] == "ROAD_REF_NOT_FOUND"
            assert bad_road_body["persisted"] is False

            # 3. Invalid design_id on missing road still rejected upfront with 400
            r_bad_did = client.post(
                "/api/v1/harness-cartography/streetscape-elevation",
                headers=headers,
                json={
                    "project_id": PID,
                    "street_name": "非法ID测试",
                    "road_ref": "road_nonexistent_999",
                    "design_id": "CON",
                },
            )
            assert r_bad_did.status_code == 400

            # 4. Floor-only workspace building (`floor=5.0`, `height_m=NULL`) maps cleanly to `floors=5`
            r_floor_elev = client.post(
                "/api/v1/harness-cartography/streetscape-elevation",
                headers=headers,
                json={
                    "project_id": PID,
                    "street_name": "人民南主干道",
                    "road_ref": "road_1",
                    "side": "north",
                    "design_id": "elev_floor_01",
                },
            )
            assert r_floor_elev.status_code == 200, r_floor_elev.text
            floor_body = r_floor_elev.json()
            assert floor_body["status"] == "ok"
            assert floor_body["projected_building_count"] == 1
            assert floor_body["max_facade_height_m"] is not None and floor_body["max_facade_height_m"] > 14.0

            # 5. Tampered DB row redirecting download to another filename in cartography/ -> 400 UNSAFE_ARTIFACT_PATH
            carto_dir = folder / "harness_exports" / "cartography"
            decoy_svg = carto_dir / "other_artifact.svg"
            decoy_svg.write_text("<svg/>", encoding="utf-8")
            prop_db_path = folder / "harness-proposals.duckdb"
            with duckdb.connect(str(prop_db_path)) as pdb:
                pdb.execute(
                    """
                    UPDATE street_section_designs
                    SET artifacts_json = ?
                    WHERE project_id = ? AND design_id = ?
                    """,
                    [json.dumps({"svg": {"path": str(decoy_svg)}}), PID, "elev_floor_01"],
                )
            r_tamper = client.get(
                "/api/v1/harness-cartography/artifacts/elev_floor_01/download",
                headers=headers,
                params={"project_id": PID, "fmt": "svg"},
            )
            assert r_tamper.status_code == 400
            assert "UNSAFE_ARTIFACT_PATH" in str(r_tamper.json())
    finally:
        _close_engine(engine)


# ── 4. Hard Architectural Invariant: 0-Byte Diff on Kernel, Runner & SpatialMap3D ──


def test_zero_byte_diff_on_frozen_core_files():
    repo_root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [
            "git",
            "diff",
            "--",
            "desktop/backend/harness_r0/kernel.py",
            "desktop/backend/harness_r1/runner.py",
            "desktop/frontend/src/components/SpatialMap3D.tsx",
        ],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout == "", f"Frozen core files were modified:\n{proc.stdout}"
