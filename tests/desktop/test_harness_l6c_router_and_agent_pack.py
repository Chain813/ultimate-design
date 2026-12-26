"""TDD integration & security tests for L6-C Task 3:
- `pack_terrain_underground_infra` (7 Agent Tools: 5 read_only + 2 proposal_write)
- Registry catalog parity (`include_extensions=False`: 7/37, `include_extensions=True`: 12/72,
  `verify_tool_catalog` clean, ZERO tools mutating `planning_conditions_ledger` or `parcel_ownership_registry`)
- All 5 HTTP endpoints (`/api/v1/harness-engineering/*`) via `backend_main.create_app()` + `X-UD-Token`
  (401 auth rejection, 422 `extra="forbid"`, 400 `dem_path` outside project dir, StoreError status preservation,
   L6-A locked `min_green_ratio_pct` enforcement on `/underground-space`, C3 missing-DEM/wind-rose
   `insufficient_data` returning `persisted=False`, happy-path persistence + automatic figure generation)
- Full `ToolExecutionPipeline` guards (`balanced` asks on `save_terrain_grading_plan` &
  `save_underground_space_study`, auto-runs the 5 `read_only` tools; `read_only` denies both writes)
- Automatic 300 DPI PNG + SVG Figure Gallery capture for all 5 L6-C visual tools
- `DeliveryDossier` `engineering_fields_summary` strictly read-only aggregation
- 0-byte SHA-256 immutability on `workspace.duckdb`, `project-materials.duckdb`, and read-only `harness-proposals.duckdb`;
  0-byte diff on `kernel.py`, `runner.py`, and `SpatialMap3D.tsx`.
"""
from __future__ import annotations

from hashlib import sha256
import io
import json
import math
from pathlib import Path
import subprocess

from docx import Document
import duckdb
from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
from PIL.TiffImagePlugin import ImageFileDirectory_v2
from pyproj import Transformer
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
from desktop.backend.harness_engineering import (
    MunicipalCapacityStore,
    SpatialFieldSimulationStore,
    TerrainGradingStore,
    UndergroundSpaceStore,
    audit_municipal_capacity,
    check_municipal_nimby_siting,
    soil_cover_green_audit,
    solve_municipal_capacity_and_nimby,
    solve_spatial_sponge_hydrology,
    solve_underground_space,
    solve_vertical_grading,
    solve_wind_ventilation_corridor,
)
from desktop.backend.harness_figures import FigureGalleryStore
from desktop.backend.harness_planning import PlanningConditionsLedgerStore
from desktop.backend.harness_r0 import scope as r0_scope, spatial
from desktop.backend.harness_sp1.store import StoreError, WorkingAnchorStore
from src.core import runtime_adapter, spatial_engine_v2 as spatial_v2

PID = "l6c_task3_site"
CC_LON, CC_LAT = 125.3235, 43.8171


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


def _point_wgs84(lon0: float, lat0: float, dx: float, dy: float) -> dict:
    """Build a WGS-84 Point from local metric offsets (meters) around (lon0, lat0)."""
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


def _write_synthetic_geotiff(target_path: Path, *, lon0: float = CC_LON, lat0: float = CC_LAT) -> Path:
    """Write a valid single-band float32 UTM 51N GeoTIFF DEM covering [-250m, +350m] around (lon0, lat0)."""
    to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32651", always_xy=True)
    cx, cy = to_utm.transform(lon0, lat0)
    x0, y0 = cx - 250.0, cy - 250.0
    x1, y1 = cx + 350.0, cy + 350.0
    nrows, ncols = 32, 32
    dx = (x1 - x0) / ncols
    dy = (y1 - y0) / nrows
    # Gentle 4% north-to-south slope (safe for roads & retaining walls, drains cleanly)
    z_arr = np.linspace(34.0, 10.0, nrows, dtype=np.float32)[:, None] * np.ones((1, ncols), dtype=np.float32)

    ifd = ImageFileDirectory_v2()
    ifd[33550] = (float(dx), float(dy), 0.0)
    ifd[33922] = (0.0, 0.0, 0.0, float(x0), float(y1), 0.0)
    ifd[34735] = (1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 1, 3072, 0, 1, 32651)
    Image.fromarray(z_arr).save(target_path, format="TIFF", tiffinfo=ifd)
    return target_path


def _sample_elevation_points() -> list[dict]:
    """Gentle 3% slope elevation samples covering [-50m, 250m] around Changchun anchor."""
    pts: list[dict] = []
    for x in (-40.0, 60.0, 160.0, 260.0):
        for y in (-40.0, 60.0, 160.0, 260.0):
            z = 20.0 + 0.025 * x + 0.015 * y
            pts.append({"geometry": _point_wgs84(CC_LON, CC_LAT, x, y), "z_m": round(z, 3)})
    return pts


def _sample_sloped_dem_grid(nrows: int = 16, ncols: int = 16) -> dict:
    grid = [[round(22.0 - 0.30 * r + 0.02 * c, 3) for c in range(ncols)] for r in range(nrows)]
    return {"z": grid, "origin": "north_up"}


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
    engine.create_project(PID, name="L6C竖向地下市政物理场集成测试", city="长春", clone_default=False)
    engine.switch_project(PID)
    monkeypatch.setattr(spatial_v2, "_ENGINE_SINGLETON", engine)
    monkeypatch.setattr(spatial_v2, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)

    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)

    boundary_gj = json.dumps(_rect_wgs84(CC_LON, CC_LAT, 0, 0, 120, 120))
    plot_gj = json.dumps(_rect_wgs84(CC_LON, CC_LAT, 0, 0, 120, 120))
    bldg1_gj = json.dumps(_rect_wgs84(CC_LON, CC_LAT, 20, 20, 50, 45))
    bldg2_gj = json.dumps(_rect_wgs84(CC_LON, CC_LAT, 70, 70, 100, 95))
    road1_gj = json.dumps(_line_wgs84(CC_LON, CC_LAT, [(5, 58), (115, 58)]))

    db.execute(
        """
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'L6C测试基地红线', 14400.0, 125.323, 43.817, 125.326, 43.819, ST_GeomFromGeoJSON(?));
        """,
        [boundary_gj],
    )
    db.execute(
        """
        INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (101, '核心地块A', 14400.0, 125.323, 43.817, 125.326, 43.819, ST_GeomFromGeoJSON(?));
        """,
        [plot_gj],
    )
    db.execute(
        """
        INSERT INTO buildings(
            bldg_id, floor, height_m, is_historical, prop_style, hist_name, hist_batch,
            footprint_m2, min_lon, min_lat, max_lon, max_lat, geom
        )
        VALUES
            (1, 6.0, 18.0, FALSE, 'normal', '', '', 750.0, 125.323, 43.817, 125.324, 43.818, ST_GeomFromGeoJSON(?)),
            (2, 6.0, 18.0, FALSE, 'normal', '', '', 750.0, 125.324, 43.817, 125.325, 43.818, ST_GeomFromGeoJSON(?));
        """,
        [bldg1_gj, bldg2_gj],
    )
    db.execute(
        """
        INSERT INTO roads(road_id, osm_id, name, fclass, level, road_type, length_m, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (1, 'osm_cc_r1', '基地中轴支路', 'residential', 3, '支路', 110.0, 125.323, 43.817, 125.325, 43.818, ST_GeomFromGeoJSON(?));
        """,
        [road1_gj],
    )
    db.execute("CHECKPOINT")

    pm.access(
        engine,
        PID,
        upload=("长春地勘及竖向资料.docx", _make_docx(["L6C只读资料样本，严禁改写底库。"])),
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


# ── 1. Catalog Parity (7/37 base vs 12/72 extended), Re-Exports & Security Invariants ──


def test_catalog_parity_reexports_and_zero_forbidden_write_tools():
    # Re-exports from desktop.backend.harness_engineering.__init__
    for sym in (
        solve_vertical_grading,
        TerrainGradingStore,
        solve_underground_space,
        soil_cover_green_audit,
        UndergroundSpaceStore,
        solve_spatial_sponge_hydrology,
        solve_wind_ventilation_corridor,
        SpatialFieldSimulationStore,
        audit_municipal_capacity,
        check_municipal_nimby_siting,
        solve_municipal_capacity_and_nimby,
        MunicipalCapacityStore,
    ):
        assert sym is not None

    base_reg = build_default_registry(include_extensions=False)
    base_rep = verify_tool_catalog(base_reg)
    assert base_rep["ok"] is True, base_rep["issues"]
    assert base_rep["pack_count"] == 7
    assert base_rep["tool_count"] == 37

    ext_reg = build_default_registry(include_extensions=True)
    ext_rep = verify_tool_catalog(ext_reg)
    assert ext_rep["ok"] is True, ext_rep["issues"]
    assert ext_rep["pack_count"] == 12
    assert ext_rep["tool_count"] == 72

    pack = ext_reg.get_pack("pack_terrain_underground_infra")
    assert pack is not None
    assert pack.default_loaded_for_modes == ()

    pack_tools = ext_reg.list_tools("pack_terrain_underground_infra")
    expected_names = {
        "evaluate_terrain_vertical_grading",
        "save_terrain_grading_plan",
        "evaluate_underground_space_and_green_discount",
        "save_underground_space_study",
        "simulate_spatial_sponge_inundation",
        "simulate_wind_ventilation_fai",
        "audit_municipal_capacity_and_nimby",
    }
    assert {t.name for t in pack_tools} == expected_names

    by_name = {t.name: t for t in pack_tools}
    for ro_name in (
        "evaluate_terrain_vertical_grading",
        "evaluate_underground_space_and_green_discount",
        "simulate_spatial_sponge_inundation",
        "simulate_wind_ventilation_fai",
        "audit_municipal_capacity_and_nimby",
    ):
        assert by_name[ro_name].risk_level == "read_only"
        assert by_name[ro_name].requires_approval_in_balanced is False

    for wr_name in ("save_terrain_grading_plan", "save_underground_space_study"):
        assert by_name[wr_name].risk_level == "proposal_write"
        assert by_name[wr_name].requires_approval_in_balanced is True

    # HARD SECURITY PROOF across ALL 72 tools:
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
    assert len(all_tools) == 72
    for tool in all_tools:
        low = tool.name.lower()
        for bad in forbidden_substrings:
            assert bad not in low, f"Forbidden write tool registered: {tool.name}"
        if "ownership" in low:
            assert tool.risk_level == "read_only"


# ── 2. Full ToolExecutionPipeline Guards, Auto-Figures & 0-Byte Immutability ──


def test_pack_terrain_underground_infra_pipeline_guards_figures_and_immutability(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before, pm_path, pm_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    try:
        WorkingAnchorStore(folder, PID).create(
            kind="gate",
            label="基地现状主入口",
            geometry={"type": "Point", "coordinates": [CC_LON, CC_LAT]},
        )
        # Seed L6-A locked min_green_ratio_pct = 35.0 & parking_per_100m2 = 1.0
        PlanningConditionsLedgerStore(folder, PID).lock_conditions(
            conditions={
                "landuse_code": "R21",
                "min_green_ratio_pct": 35.0,
                "parking_per_100m2": 1.0,
            },
            note="L6C联动测试：强制绿地率>=35%",
            locked_by="human_ui",
        )
        prop_db_path = folder / "harness-proposals.duckdb"
        prop_sha_before_ro = sha256(prop_db_path.read_bytes()).hexdigest()

        reg = build_default_registry(include_extensions=True)
        pipeline = ToolExecutionPipeline(reg)
        agent_tools = AgentToolRegistry(reg, mode="general")
        agent_tools.load_pack("pack_terrain_underground_infra")
        snap = agent_tools.capture_turn_snapshot()

        # 2a. `read_only` preset: missing DEM returns insufficient_data without touching harness-proposals.duckdb,
        # and BOTH proposal_write tools are strictly denied!
        ctx_ro = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="read_only",
            agent_tools=agent_tools,
            extra={"skip_ledger_write": True},
        )
        insuff_dem = pipeline.execute("evaluate_terrain_vertical_grading", {}, ctx_ro, turn_snapshot=snap)
        assert insuff_dem["guard_decision"] == "approve"
        assert insuff_dem["status"] == "insufficient_data"
        assert insuff_dem["result"]["reason_code"] == "MISSING_DEM_OR_ELEVATION_SAMPLES"
        assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_before_ro

        for wr_tool, wr_args in (
            ("save_terrain_grading_plan", {"elevation_points": _sample_elevation_points()}),
            ("save_underground_space_study", {"total_gfa_m2": 20_000.0, "soil_cover_depth_m": 2.0}),
        ):
            ro_deny = pipeline.execute(wr_tool, wr_args, ctx_ro, turn_snapshot=snap)
            assert ro_deny["guard_decision"] == "deny"
            assert ro_deny["status"] == "blocked"
        assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_before_ro

        # 2b. `balanced` preset MUST ask on BOTH proposal_write tools & auto-approve all 5 read_only tools
        ctx_bal = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="balanced",
            agent_tools=agent_tools,
        )
        ask_grade = pipeline.execute(
            "save_terrain_grading_plan",
            {"elevation_points": _sample_elevation_points()},
            ctx_bal,
            turn_snapshot=snap,
        )
        assert ask_grade["guard_decision"] == "ask"
        assert TerrainGradingStore(folder, PID).list_plans() == []

        ask_ug = pipeline.execute(
            "save_underground_space_study",
            {"total_gfa_m2": 20_000.0, "soil_cover_depth_m": 2.0},
            ctx_bal,
            turn_snapshot=snap,
        )
        assert ask_ug["guard_decision"] == "ask"
        assert UndergroundSpaceStore(folder, PID).list_studies() == []

        # Balanced auto-runs read_only tools (e.g. wind ventilation missing wind rose -> insufficient_data, not ask)
        bal_wind = pipeline.execute("simulate_wind_ventilation_fai", {}, ctx_bal, turn_snapshot=snap)
        assert bal_wind["guard_decision"] == "approve"
        assert bal_wind["status"] == "insufficient_data"

        # 2c. External DEM path outside project_dir MUST be rejected on Agent tools!
        outside_dem = _write_synthetic_geotiff(tmp_path / "outside_secret.tif")
        ctx = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="auto_sandbox",
            agent_tools=agent_tools,
        )
        ext_grade_err = pipeline.execute(
            "evaluate_terrain_vertical_grading",
            {"dem_path": str(outside_dem)},
            ctx,
            turn_snapshot=snap,
        )
        assert ext_grade_err["status"] == "error", ext_grade_err
        assert "DEM_PATH_TRAVERSAL" in str(ext_grade_err["result"].get("message", ""))

        ext_hydro_err = pipeline.execute(
            "simulate_spatial_sponge_inundation",
            {"dem_path": str(outside_dem)},
            ctx,
            turn_snapshot=snap,
        )
        assert ext_hydro_err["status"] == "error", ext_hydro_err
        assert "DEM_PATH_TRAVERSAL" in str(ext_hydro_err["result"].get("message", ""))

        # 2d. Execute all 7 tools under `auto_sandbox` with workspace read-only fallbacks + auto PNG/SVG figures
        # Tool 1: evaluate_terrain_vertical_grading
        grade_res = pipeline.execute(
            "evaluate_terrain_vertical_grading",
            {"elevation_points": _sample_elevation_points()},
            ctx,
            turn_snapshot=snap,
        )
        assert grade_res["status"] == "ok", grade_res
        assert len(grade_res["result"]["pads"]) == 2
        assert len(grade_res["result"]["road_slopes"]) == 1
        assert grade_res["result"].get("figure") is not None
        assert grade_res["result"]["figure"]["has_svg"] is True
        assert TerrainGradingStore(folder, PID).list_plans() == []

        # Tool 2: save_terrain_grading_plan (persists plan & scene_ir_elevation_patch in TerrainGradingStore)
        grade_save = pipeline.execute(
            "save_terrain_grading_plan",
            {"elevation_points": _sample_elevation_points(), "title": "长春基地平衡土方竖向方案"},
            ctx,
            turn_snapshot=snap,
        )
        assert grade_save["status"] == "ok", grade_save
        assert grade_save["result"]["persisted"] is True
        assert grade_save["result"]["plan_id"].startswith("tgp_")
        assert len(grade_save["result"]["scene_ir_elevation_patch"]) == 2
        assert len(TerrainGradingStore(folder, PID).list_plans()) == 1

        # Tool 3: evaluate_underground_space_and_green_discount (0.5m shallow cover violates L6-A locked 35% green floor)
        ug_res = pipeline.execute(
            "evaluate_underground_space_and_green_discount",
            {
                "total_gfa_m2": 20_000.0,
                "basement_setback_m": 3.0,
                "soil_cover_depth_m": 0.5,
                "min_green_ratio_pct": 10.0,  # Locked 35% MUST override!
            },
            ctx,
            turn_snapshot=snap,
        )
        assert ug_res["status"] == "blocked", ug_res
        assert ug_res["result"]["reason_code"] == "UNDERGROUND_ERODED_GREEN_RATIO"
        assert ug_res["result"]["locked_conditions_meta"]["locked_active"] is True
        assert ug_res["result"]["green_audit"]["target_min_green_ratio_pct"] == 35.0
        assert ug_res["result"].get("figure") is not None
        assert ug_res["result"]["figure"]["has_svg"] is True
        assert UndergroundSpaceStore(folder, PID).list_studies() == []

        # Tool 4: save_underground_space_study (2.0m cover restores ok & persists in UndergroundSpaceStore)
        ug_save = pipeline.execute(
            "save_underground_space_study",
            {
                "total_gfa_m2": 20_000.0,
                "basement_setback_m": 5.0,
                "soil_cover_depth_m": 2.0,
                "title": "覆土2m地下车库方案",
            },
            ctx,
            turn_snapshot=snap,
        )
        assert ug_save["status"] == "ok", ug_save
        assert ug_save["result"]["persisted"] is True
        assert ug_save["result"]["study_id"].startswith("ugs_")
        assert len(UndergroundSpaceStore(folder, PID).list_studies()) == 1

        # Tool 5: simulate_spatial_sponge_inundation (workspace parcel/buildings/roads + sloped DEM)
        hydro_res = pipeline.execute(
            "simulate_spatial_sponge_inundation",
            {
                "dem_grid": _sample_sloped_dem_grid(),
                "lid_ratios": {"bioretention_pct": 25.0, "permeable_paving_pct": 40.0, "green_roof_pct": 40.0},
            },
            ctx,
            turn_snapshot=snap,
        )
        assert hydro_res["status"] in ("ok", "blocked"), hydro_res
        assert hydro_res["result"]["subcatchment_count"] >= 2
        assert hydro_res["result"].get("figure") is not None
        assert hydro_res["result"]["figure"]["has_svg"] is True
        assert SpatialFieldSimulationStore(folder, PID).list_simulations() == []

        # Tool 6: simulate_wind_ventilation_fai (workspace boundary + buildings + wind rose)
        wind_res = pipeline.execute(
            "simulate_wind_ventilation_fai",
            {
                "wind_rose": [{"dir_deg": 180.0, "freq_pct": 70.0}, {"dir_deg": 202.5, "freq_pct": 30.0}],
                "cell_size_m": 40.0,
            },
            ctx,
            turn_snapshot=snap,
        )
        assert wind_res["status"] == "ok", wind_res
        assert wind_res["result"]["mean_fai"] is not None
        assert wind_res["result"].get("figure") is not None
        assert wind_res["result"]["figure"]["has_svg"] is True
        assert SpatialFieldSimulationStore(folder, PID).list_simulations() == []

        # Tool 7: audit_municipal_capacity_and_nimby (Changchun Zone I + fire station auto-reading workspace parcels)
        muni_res = pipeline.execute(
            "audit_municipal_capacity_and_nimby",
            {
                "program_gfa_m2": {"residential": 40_000.0, "commercial": 10_000.0},
                "climate_zone": "I",
                "available_capacities": {
                    "water_m3_day": 1_000.0,
                    "sewage_m3_day": 900.0,
                    "electric_kw": 5_000.0,
                    "heating_mw": 6.0,
                },
                "facilities": [
                    {"id": "fs_1", "kind": "fire_station", "geometry": _point_wgs84(CC_LON, CC_LAT, 500.0, 0.0)},
                ],
            },
            ctx,
            turn_snapshot=snap,
        )
        assert muni_res["status"] == "ok", muni_res
        assert muni_res["result"]["demands"]["district_heating_load_mw"] > 0.0
        assert muni_res["result"]["nimby_siting"]["fire_station_coverage"]["status"] == "ok"
        assert muni_res["result"].get("figure") is not None
        assert muni_res["result"]["figure"]["has_svg"] is True
        assert MunicipalCapacityStore(folder, PID).list_audits() == []

        # Verify ALL 5 L6-C visual tools recorded PNG + SVG figures in FigureGalleryStore!
        figs = FigureGalleryStore(folder, PID).list_figures()
        fig_tools = {f["source_tool"] for f in figs}
        assert {
            "evaluate_terrain_vertical_grading",
            "evaluate_underground_space_and_green_discount",
            "simulate_spatial_sponge_inundation",
            "simulate_wind_ventilation_fai",
            "audit_municipal_capacity_and_nimby",
        } <= fig_tools

        # Verify 0-byte SHA-256 immutability on workspace.duckdb & project-materials.duckdb
        assert sha256(pm_path.read_bytes()).hexdigest() == pm_sha_before
        _close_engine(engine)
        assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
    finally:
        _close_engine(engine)


# ── 3. All 5 HTTP Endpoints, Auth, Security, L6-A Lock Cascade & DeliveryDossier Sync ──


def test_harness_engineering_http_routes_security_locks_and_dossier_sync(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before, pm_path, pm_sha_before = _seed_workspace_project(tmp_path, monkeypatch)

    # Seed L6-A locked min_green_ratio_pct = 35.0 & parking_per_100m2 = 1.0
    PlanningConditionsLedgerStore(folder, PID).lock_conditions(
        conditions={"landuse_code": "R21", "min_green_ratio_pct": 35.0, "parking_per_100m2": 1.0},
        note="L6C联调锁定绿地率下限",
        locked_by="human_ui",
    )
    # Write a real GeoTIFF inside project_dir AND an external one outside project_dir
    inside_dem = _write_synthetic_geotiff(folder / "site_dem.tif")
    outside_dem = _write_synthetic_geotiff(tmp_path / "external_escape.tif")

    app = backend_main.create_app()
    try:
        # 1. Unauthorized requests MUST be rejected with 401/403 across all 5 endpoints
        with TestClient(app) as anon:
            for ep in (
                "/api/v1/harness-engineering/vertical-grading",
                "/api/v1/harness-engineering/underground-space",
                "/api/v1/harness-engineering/spatial-hydrology",
                "/api/v1/harness-engineering/wind-ventilation",
                "/api/v1/harness-engineering/municipal-capacity",
            ):
                assert anon.post(ep, json={"project_id": PID}).status_code in (401, 403), ep

        with TestClient(app, headers={"X-UD-Token": "test-token"}) as client:
            backend_main._spatial_warmup_done.wait(10.0)
            _close_engine(engine)
            ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
            engine._get_connection(PID)

            # 2. Strict extra="forbid" -> HTTP 422 on unknown fields across all 5 POST routes
            for ep in (
                "/api/v1/harness-engineering/vertical-grading",
                "/api/v1/harness-engineering/underground-space",
                "/api/v1/harness-engineering/spatial-hydrology",
                "/api/v1/harness-engineering/wind-ventilation",
                "/api/v1/harness-engineering/municipal-capacity",
            ):
                r_bad = client.post(ep, json={"project_id": PID, "unexpected_field": 123})
                assert r_bad.status_code == 422, f"{ep}: {r_bad.status_code} {r_bad.text}"

            # 3. `dem_path` outside project dir MUST be rejected with HTTP 400!
            for ep in (
                "/api/v1/harness-engineering/vertical-grading",
                "/api/v1/harness-engineering/spatial-hydrology",
            ):
                r_ext = client.post(ep, json={"project_id": PID, "dem_path": str(outside_dem), "persist": False})
                assert r_ext.status_code == 400, f"{ep} outside dem_path got {r_ext.status_code}: {r_ext.text}"
                r_trav = client.post(ep, json={"project_id": PID, "dem_path": "../escape.tif", "persist": False})
                assert r_trav.status_code == 400, f"{ep} traversal dem_path got {r_trav.status_code}: {r_trav.text}"

            # 4. C3 missing-DEM / missing-wind-rose -> `insufficient_data` & `persisted=False` & 0-byte DB unchanged!
            prop_db_path = folder / "harness-proposals.duckdb"
            prop_sha_before_insuff = sha256(prop_db_path.read_bytes()).hexdigest()

            r_vg_miss = client.post(
                "/api/v1/harness-engineering/vertical-grading",
                json={"project_id": PID, "persist": True},
            )
            assert r_vg_miss.status_code == 200, r_vg_miss.text
            vg_miss = r_vg_miss.json()
            assert vg_miss["status"] == "insufficient_data"
            assert vg_miss["plan_id"] is None
            assert vg_miss["persisted"] is False
            assert vg_miss["figure"] is None

            r_hy_miss = client.post(
                "/api/v1/harness-engineering/spatial-hydrology",
                json={"project_id": PID, "persist": True},
            )
            assert r_hy_miss.status_code == 200, r_hy_miss.text
            hy_miss = r_hy_miss.json()
            assert hy_miss["status"] == "insufficient_data"
            assert hy_miss["simulation_id"] is None
            assert hy_miss["persisted"] is False
            assert hy_miss["figure"] is None

            r_wi_miss = client.post(
                "/api/v1/harness-engineering/wind-ventilation",
                json={"project_id": PID, "persist": True},
            )
            assert r_wi_miss.status_code == 200, r_wi_miss.text
            wi_miss = r_wi_miss.json()
            assert wi_miss["status"] == "insufficient_data"
            assert wi_miss["simulation_id"] is None
            assert wi_miss["persisted"] is False
            assert wi_miss["figure"] is None

            assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_before_insuff

            # 5. StoreError status code (e.g. 409) preserved and NOT swallowed by `except ValueError`!
            with monkeypatch.context() as mp:
                mp.setattr(
                    TerrainGradingStore,
                    "save_plan",
                    lambda *_a, **_kw: (_ for _ in ()).throw(StoreError("DUPLICATE_GRADING_PLAN_ID", 409)),
                )
                r_409 = client.post(
                    "/api/v1/harness-engineering/vertical-grading",
                    json={"project_id": PID, "dem_path": str(inside_dem), "persist": True},
                )
                assert r_409.status_code == 409, r_409.text
                assert r_409.json()["detail"] == "DUPLICATE_GRADING_PLAN_ID"

            # 6. Happy-path + workspace RO fallback + persistence + auto-figure on ALL 5 endpoints!
            # 6a. POST /vertical-grading (using inside_dem + explicit nulls on defaulted fields)
            r_vg = client.post(
                "/api/v1/harness-engineering/vertical-grading",
                json={
                    "project_id": PID,
                    "dem_path": str(inside_dem),
                    "flood_freeboard_m": None,
                    "compaction_factor": None,
                    "max_retaining_wall_m": None,
                    "road_sample_step_m": None,
                    "title": "实测GeoTIFF竖向规划",
                    "persist": True,
                },
            )
            assert r_vg.status_code == 200, r_vg.text
            vg_data = r_vg.json()
            assert vg_data["project_id"] == PID
            assert vg_data["status"] == "ok"
            assert vg_data["terrain_source"] == "geotiff_dem"
            assert vg_data["plan_id"].startswith("tgp_")
            assert vg_data["persisted"] is True
            assert vg_data["figure"] is not None and vg_data["figure"]["has_svg"] is True

            # 6b. POST /underground-space:
            # First verify L6-A locked `min_green_ratio_pct=35.0` overrides caller's relaxed `10.0`!
            r_ug_blk = client.post(
                "/api/v1/harness-engineering/underground-space",
                json={
                    "project_id": PID,
                    "total_gfa_m2": 20_000.0,
                    "basement_setback_m": 3.0,
                    "soil_cover_depth_m": 0.5,
                    "min_green_ratio_pct": 10.0,
                    "persist": False,
                },
            )
            assert r_ug_blk.status_code == 200, r_ug_blk.text
            ug_blk = r_ug_blk.json()
            assert ug_blk["status"] == "blocked"
            assert ug_blk["reason_code"] == "UNDERGROUND_ERODED_GREEN_RATIO"
            assert ug_blk["green_audit"]["target_min_green_ratio_pct"] == 35.0
            assert ug_blk["locked_conditions_meta"]["locked_active"] is True
            assert ug_blk["study_id"] is None and ug_blk["persisted"] is False

            # Now pass 2.0m soil cover + explicit nulls on defaulted fields + persist=True
            r_ug_ok = client.post(
                "/api/v1/harness-engineering/underground-space",
                json={
                    "project_id": PID,
                    "total_gfa_m2": 20_000.0,
                    "basement_setback_m": None,
                    "core_mep_ratio": None,
                    "max_basement_levels": None,
                    "soil_cover_depth_m": 2.0,
                    "green_share_natural": None,
                    "green_share_over_slab": None,
                    "title": "覆土2m合规地库方案",
                    "persist": True,
                },
            )
            assert r_ug_ok.status_code == 200, r_ug_ok.text
            ug_ok = r_ug_ok.json()
            assert ug_ok["project_id"] == PID
            assert ug_ok["status"] == "ok"
            assert ug_ok["study_id"].startswith("ugs_")
            assert ug_ok["persisted"] is True
            assert ug_ok["figure"] is not None and ug_ok["figure"]["has_svg"] is True

            # 6c. POST /spatial-hydrology (inside project DEM + LID + explicit nulls)
            r_hy = client.post(
                "/api/v1/harness-engineering/spatial-hydrology",
                json={
                    "project_id": PID,
                    "dem_path": str(inside_dem),
                    "lid_ratios": {"bioretention_pct": 25.0, "permeable_paving_pct": 40.0, "green_roof_pct": 40.0},
                    "design_storm_mm": None,
                    "storm_duration_hr": None,
                    "target_control_rate_pct": None,
                    "persist": True,
                },
            )
            assert r_hy.status_code == 200, r_hy.text
            hy_data = r_hy.json()
            assert hy_data["project_id"] == PID
            assert hy_data["status"] == "ok"
            assert hy_data["terrain_source"] == "dem_geotiff"
            assert hy_data["simulation_id"].startswith("sfs_")
            assert hy_data["persisted"] is True
            assert hy_data["figure"] is not None and hy_data["figure"]["has_svg"] is True

            # 6d. POST /wind-ventilation (workspace fallback + wind rose + explicit null cell_size_m)
            r_wi = client.post(
                "/api/v1/harness-engineering/wind-ventilation",
                json={
                    "project_id": PID,
                    "wind_rose": [{"dir_deg": 180.0, "freq_pct": 75.0}, {"dir_deg": 202.5, "freq_pct": 25.0}],
                    "cell_size_m": None,
                    "persist": True,
                },
            )
            assert r_wi.status_code == 200, r_wi.text
            wi_data = r_wi.json()
            assert wi_data["project_id"] == PID
            assert wi_data["status"] == "ok"
            assert wi_data["simulation_id"].startswith("sfs_")
            assert wi_data["persisted"] is True
            assert wi_data["figure"] is not None and wi_data["figure"]["has_svg"] is True

            # 6e. POST /municipal-capacity (Changchun Zone I + fire station auto-reading workspace plots)
            r_mc = client.post(
                "/api/v1/harness-engineering/municipal-capacity",
                json={
                    "project_id": PID,
                    "program_gfa_m2": {"residential": 45_000.0, "commercial": 10_000.0},
                    "climate_zone": "I",
                    "available_capacities": {
                        "water_m3_day": 1_000.0,
                        "sewage_m3_day": 900.0,
                        "electric_kw": 5_000.0,
                        "heating_mw": 6.0,
                    },
                    "simultaneity_factor": None,
                    "facilities": [
                        {"id": "fs_1", "kind": "fire_station", "geometry": _point_wgs84(CC_LON, CC_LAT, 600.0, 0.0)},
                    ],
                    "fire_coverage_max_m": None,
                    "persist": True,
                },
            )
            assert r_mc.status_code == 200, r_mc.text
            mc_data = r_mc.json()
            assert mc_data["project_id"] == PID
            assert mc_data["status"] == "ok"
            assert mc_data["demands"]["district_heating_load_mw"] > 0.0
            assert mc_data["nimby_siting"]["fire_station_coverage"]["status"] == "ok"
            assert mc_data["audit_id"].startswith("mca_")
            assert mc_data["persisted"] is True
            assert mc_data["figure"] is not None and mc_data["figure"]["has_svg"] is True

            # 7. DeliveryDossier `engineering_fields_summary` strictly read-only (0-byte DB mutation!)
            prop_sha_pre_dossier = sha256(prop_db_path.read_bytes()).hexdigest()
            dossier = assemble_delivery_dossier(engine, folder, PID, generate_figures=False)
            assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_pre_dossier

            ef = dossier["engineering_fields_summary"]
            assert ef["latest_terrain_grading"]["plan_id"] == vg_data["plan_id"]
            assert ef["latest_underground_space"]["study_id"] == ug_ok["study_id"]
            assert ef["latest_spatial_hydrology"]["simulation_id"] == hy_data["simulation_id"]
            assert ef["latest_wind_ventilation"]["simulation_id"] == wi_data["simulation_id"]
            assert ef["latest_municipal_capacity"]["audit_id"] == mc_data["audit_id"]
            assert isinstance(ef.get("markdown_summary"), str) and len(ef["markdown_summary"]) > 20

            # Verify dossier prefers non-insufficient_data rows over newer insufficient_data rows!
            with duckdb.connect(str(prop_db_path)) as pdb:
                pdb.execute(
                    """
                    INSERT INTO terrain_grading_plans VALUES (
                        ?, 'tgp_insuff_newer', 'empty', 'insufficient_data', 'MISSING_DEM_OR_ELEVATION_SAMPLES',
                        'l6c-vertical-grading.v1', NULL, NULL, NULL, NULL,
                        '{}', '{"status":"insufficient_data"}', '{}', 'dig_ins', '2099-01-01T00:00:00+00:00'
                    )
                    """,
                    [PID],
                )
                pdb.execute(
                    """
                    INSERT INTO municipal_capacity_audits VALUES (
                        ?, 'mca_insuff_newer', 'insufficient_data', 'MISSING_PROGRAM_GFA',
                        'l6c-municipal-capacity.v1', NULL, NULL, NULL, NULL,
                        '{}', '["corrupt_not_dict"]', 'dig_bad', '2099-01-01T00:00:00+00:00'
                    )
                    """,
                    [PID],
                )
            prop_sha_pre_dossier2 = sha256(prop_db_path.read_bytes()).hexdigest()
            dossier2 = assemble_delivery_dossier(engine, folder, PID, generate_figures=False)
            assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_pre_dossier2
            assert dossier2["engineering_fields_summary"]["latest_terrain_grading"]["plan_id"] == vg_data["plan_id"]
            assert dossier2["engineering_fields_summary"]["latest_municipal_capacity"]["audit_id"] == mc_data["audit_id"]

            # Final 0-byte SHA-256 verification on workspace.duckdb & project-materials.duckdb
            assert sha256(pm_path.read_bytes()).hexdigest() == pm_sha_before
            _close_engine(engine)
            assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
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
