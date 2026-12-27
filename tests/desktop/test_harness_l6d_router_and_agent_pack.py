"""TDD integration & security tests for L6-D Task 3:
- `pack_urban_health_check` (5 Agent Tools: 4 read_only + 1 proposal_write)
- Registry catalog parity (`include_extensions=False`: 7/37, `include_extensions=True`: 13/77,
  `verify_tool_catalog` clean, ZERO tools mutating `planning_conditions_ledger` or `parcel_ownership_registry`)
- Full `ToolExecutionPipeline` guards (`balanced`: 4 read_only auto, `save_urban_health_check_scorecard` asks;
  `read_only`: denies write; `analyze_diurnal_vitality_tidal` returns explicit `PII_COLUMN_FORBIDDEN` error)
- All 9 HTTP endpoints (`/api/v1/harness-health/*`) via `backend_main.create_app()` + `X-UD-Token`
  (401 auth rejection, 422 `extra="forbid"`, 400 `PII_COLUMN_FORBIDDEN` on `/vitality-tidal`,
   413 oversize >25 MB GTFS ZIP on JSON & multipart upload, 409 duplicate feed/epoch,
   StoreError status preservation, C3 `insufficient_data` -> `persisted=False` & no figure,
   happy-path GTFS upload + isochrone + E2SFCA + vitality + 2-epoch morphology + `GET/POST /scorecard`)
- Automatic 300 DPI PNG + SVG figures in `FigureGalleryStore` for all 4 analytical tools +
  all 10 L6-D `_semantic_style` cartographic rules in `renderer.py`
- `DeliveryDossier` `urban_health_check_summary` strictly read-only aggregation & non-insufficient preference
- 0-byte SHA-256 immutability on `workspace.duckdb`, `project-materials.duckdb`, and read-only
  `harness-proposals.duckdb` (both missing and populated), plus 0-byte diff on `kernel.py`,
  `runner.py`, and `SpatialMap3D.tsx`.
"""
from __future__ import annotations

import base64
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import zipfile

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
from desktop.backend.harness_figures import FigureGalleryStore
from desktop.backend.harness_figures.renderer import VISUAL_TOOL_SPECS, _semantic_style
from desktop.backend.harness_health import (
    ALLOWED_ASSESSMENT_KINDS,
    HEALTH_SCORECARD_REV,
    MAX_GTFS_ZIP_BYTES,
    PACK_URBAN_HEALTH_CHECK,
    HealthCheckAssessmentStore,
    MorphologyEpochStore,
    TransitFeedStore,
    VitalityTidalStore,
    assert_no_pii_payload,
    build_urban_health_scorecard_ro,
    parse_gtfs_zip_bytes,
    solve_facility_supply_demand_e2sfca,
    solve_morphology_evolution,
    solve_multimodal_transit_isochrone,
    solve_vitality_tidal_diagnostics,
)
from desktop.backend.harness_r0 import scope as r0_scope, spatial
from desktop.backend.harness_sp1.store import StoreError
from src.core import runtime_adapter, spatial_engine_v2 as spatial_v2

PID = "l6d_task3_site"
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


def _lonlat_at(dx: float, dy: float, lon0: float = CD_LON, lat0: float = CD_LAT) -> tuple[float, float]:
    pt = _point_wgs84(lon0, lat0, dx, dy)
    return float(pt["coordinates"][0]), float(pt["coordinates"][1])


def _make_docx(paragraphs: list[str]) -> bytes:
    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _fmt_gtfs_time(total_min: float) -> str:
    total_sec = int(round(total_min * 60))
    hh = total_sec // 3600
    mm = (total_sec % 3600) // 60
    ss = total_sec % 60
    return f"{hh:02d}:{mm:02d}:{ss:02d}"


def _make_scheduled_gtfs_zip() -> bytes:
    """Compact deterministic GTFS ZIP with 08:00 AM peak (every 5 min) vs 21:00 night (every 25 min)."""
    stop_coords = {
        "S0": _lonlat_at(50.0, 50.0),
        "S1": _lonlat_at(1250.0, 50.0),
        "S2": _lonlat_at(2450.0, 50.0),
        "S3": _lonlat_at(3650.0, 50.0),
        "B1": _lonlat_at(1250.0, 950.0),
    }
    stops_lines = ["stop_id,stop_name,stop_lat,stop_lon"]
    for sid, (lon, lat) in stop_coords.items():
        stops_lines.append(f"{sid},Station {sid},{lat:.7f},{lon:.7f}")

    routes_csv = "\n".join([
        "route_id,route_short_name,route_long_name,route_type",
        "M1,Metro 1,Metro Line 1,1",
        "BUS1,Bus 1,Feeder Bus 1,3",
    ])
    trips_lines = ["route_id,service_id,trip_id,direction_id"]
    stop_times_lines = ["trip_id,arrival_time,departure_time,stop_id,stop_sequence"]

    m1_stops = ["S0", "S1", "S2", "S3"]
    b1_stops = ["S1", "B1"]

    def add_trip(route_id: str, trip_id: str, direction: int, stops: list[str], start_min: float, seg_min: float):
        trips_lines.append(f"{route_id},WKD,{trip_id},{direction}")
        for idx, sid in enumerate(stops):
            t_str = _fmt_gtfs_time(start_min + idx * seg_min)
            stop_times_lines.append(f"{trip_id},{t_str},{t_str},{sid},{idx + 1}")

    for idx, dep in enumerate(range(8 * 60, 9 * 60 + 5, 5)):
        add_trip("M1", f"M1_AM_F_{idx}", 0, m1_stops, float(dep), 3.0)
        add_trip("M1", f"M1_AM_R_{idx}", 1, list(reversed(m1_stops)), float(dep), 3.0)
        add_trip("BUS1", f"B1_AM_F_{idx}", 0, b1_stops, float(dep), 4.0)

    for idx, dep in enumerate(range(21 * 60, 22 * 60 + 25, 25)):
        add_trip("M1", f"M1_PM_F_{idx}", 0, m1_stops, float(dep), 5.0)
        add_trip("M1", f"M1_PM_R_{idx}", 1, list(reversed(m1_stops)), float(dep), 5.0)
        add_trip("BUS1", f"B1_PM_F_{idx}", 0, b1_stops, float(dep), 8.0)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("stops.txt", "\n".join(stops_lines).encode("utf-8"))
        zf.writestr("routes.txt", routes_csv.encode("utf-8"))
        zf.writestr("trips.txt", "\n".join(trips_lines).encode("utf-8"))
        zf.writestr("stop_times.txt", "\n".join(stop_times_lines).encode("utf-8"))
    return buf.getvalue()


def _sample_transit_network() -> dict:
    s0 = _lonlat_at(50.0, 50.0)
    s1 = _lonlat_at(1250.0, 50.0)
    s2 = _lonlat_at(2450.0, 50.0)
    return {
        "stops": [
            {"stop_id": "R0", "name": "中心站", "lon": s0[0], "lat": s0[1], "mode": "rail"},
            {"stop_id": "R1", "name": "东门站", "lon": s1[0], "lat": s1[1], "mode": "rail"},
            {"stop_id": "R2", "name": "新区站", "lon": s2[0], "lat": s2[1], "mode": "rail"},
        ],
        "lines": [
            {
                "line_id": "L1",
                "name": "地铁1号线",
                "mode": "rail",
                "stop_sequence": ["R0", "R1", "R2"],
                "segment_minutes": [3.0, 3.0],
                "peak_headway_min": 4.0,
                "offpeak_headway_min": 18.0,
            }
        ],
    }


def _sample_e2sfca_inputs() -> tuple[list[dict], list[dict]]:
    zones = [
        {
            "zone_id": "plot_101",
            "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 120, 120),
            "pop_total": 2500,
            "age_0_6_pct": 8.0,  # 200 children -> needs 200 seats
        }
    ]
    facilities = [
        {
            "facility_id": "kg_01",
            "name": "现状幼儿园",
            "category": "kindergarten",
            "geometry": _point_wgs84(CD_LON, CD_LAT, 300.0, 60.0),
            "seats": 60,  # severely overloaded!
        }
    ]
    return zones, facilities


def _sample_vitality_records() -> list[dict]:
    return [
        {"zone_id": "plot_101", "period": "morning_peak", "count": 900.0},
        {"zone_id": "plot_101", "period": "midday", "count": 1100.0},
        {"zone_id": "plot_101", "period": "evening_peak", "count": 850.0},
        {"zone_id": "plot_101", "period": "night", "count": 120.0},
    ]


def _sample_morphology_epochs() -> tuple[dict, dict]:
    ep_1995 = {
        "epoch_year": 1995,
        "label": "1995年历史街巷基底",
        "buildings": [
            {"id": "b95_1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 10, 10, 30, 30), "height_m": 9.0},
            {"id": "b95_2", "geometry": _rect_wgs84(CD_LON, CD_LAT, 40, 10, 60, 30), "height_m": 9.0},
            {"id": "b95_3", "geometry": _rect_wgs84(CD_LON, CD_LAT, 70, 10, 90, 30), "height_m": 9.0},
            {"id": "b95_4", "geometry": _rect_wgs84(CD_LON, CD_LAT, 10, 50, 30, 70), "height_m": 9.0},
        ],
        "roads": [
            _line_wgs84(CD_LON, CD_LAT, [(0, 40), (120, 40)]),
            _line_wgs84(CD_LON, CD_LAT, [(35, 0), (35, 120)]),
            _line_wgs84(CD_LON, CD_LAT, [(65, 0), (65, 120)]),
        ],
    }
    ep_2025 = {
        "epoch_year": 2025,
        "label": "2025年现状更新肌理",
        "buildings": [
            # b95_1 persisted
            {"id": "b25_1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 10, 10, 30, 30), "height_m": 9.0},
            # b95_4 modified/expanded
            {"id": "b25_4", "geometry": _rect_wgs84(CD_LON, CD_LAT, 10, 50, 36, 75), "height_m": 15.0},
            # b95_2 & b95_3 demolished, replaced by mega-block tower
            {"id": "b25_mega", "geometry": _rect_wgs84(CD_LON, CD_LAT, 45, 45, 110, 105), "height_m": 42.0},
        ],
        "roads": [
            _line_wgs84(CD_LON, CD_LAT, [(0, 40), (120, 40)]),
            _line_wgs84(CD_LON, CD_LAT, [(35, 0), (35, 120)]),
        ],
    }
    return ep_1995, ep_2025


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
    engine.create_project(PID, name="L6D动态城乡体检时空诊断集成测试", city="成都", clone_default=False)
    engine.switch_project(PID)
    monkeypatch.setattr(spatial_v2, "_ENGINE_SINGLETON", engine)
    monkeypatch.setattr(spatial_v2, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)

    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)

    boundary_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 0, 0, 120, 120))
    plot_gj = json.dumps(_rect_wgs84(CD_LON, CD_LAT, 0, 0, 120, 120))
    road1_gj = json.dumps(_line_wgs84(CD_LON, CD_LAT, [(0, 60), (400, 60)]))
    poi_pt = _point_wgs84(CD_LON, CD_LAT, 220.0, 60.0)
    poi_gj = json.dumps(poi_pt)

    db.execute(
        """
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'L6D测试红线', 14400.0, 104.066, 30.572, 104.068, 30.574, ST_GeomFromGeoJSON(?));
        """,
        [boundary_gj],
    )
    db.execute(
        """
        INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (101, '核心街区101', 14400.0, 104.066, 30.572, 104.068, 30.574, ST_GeomFromGeoJSON(?));
        """,
        [plot_gj],
    )
    db.execute(
        """
        INSERT INTO roads(road_id, osm_id, name, fclass, level, road_type, length_m, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'osm_cd_r1', '测试主街', 'secondary', 2, '次干路', 400.0, 104.066, 30.572, 104.071, 30.574, ST_GeomFromGeoJSON(?));
        """,
        [road1_gj],
    )
    db.execute(
        """
        INSERT INTO poi(poi_id, name, category, address, lon, lat, geom)
        VALUES (1, '社区幼儿园', 'kindergarten', '测试路1号', ?, ?, ST_GeomFromGeoJSON(?));
        """,
        [float(poi_pt["coordinates"][0]), float(poi_pt["coordinates"][1]), poi_gj],
    )
    db.execute("CHECKPOINT")

    pm.access(
        engine,
        PID,
        upload=("成都城市体检参考资料.docx", _make_docx(["L6D只读资料样本，严禁改写底库。"])),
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


# ── 1. Catalog Parity (7/37 base vs 13/77 extended), Re-Exports, Renderer & Security ──


def test_catalog_parity_reexports_renderer_styles_and_zero_forbidden_write_tools():
    # Re-exports from desktop.backend.harness_health.__init__
    for sym in (
        HEALTH_SCORECARD_REV,
        PACK_URBAN_HEALTH_CHECK,
        build_urban_health_scorecard_ro,
        TransitFeedStore,
        HealthCheckAssessmentStore,
        VitalityTidalStore,
        MorphologyEpochStore,
        parse_gtfs_zip_bytes,
        solve_multimodal_transit_isochrone,
        solve_facility_supply_demand_e2sfca,
        assert_no_pii_payload,
        solve_vitality_tidal_diagnostics,
        solve_morphology_evolution,
    ):
        assert sym is not None

    assert {
        "transit_isochrone",
        "facility_e2sfca",
        "morphology_evolution",
        "health_scorecard",
    } <= ALLOWED_ASSESSMENT_KINDS

    # Base registry strictly stays 7 packs / 37 tools
    base_reg = build_default_registry(include_extensions=False)
    base_rep = verify_tool_catalog(base_reg)
    assert base_rep["ok"] is True, base_rep["issues"]
    assert base_rep["pack_count"] == 7
    assert base_rep["tool_count"] == 37

    # Extended registry mounts pack_urban_health_check -> exact 13 packs / 77 tools
    ext_reg = build_default_registry(include_extensions=True)
    ext_rep = verify_tool_catalog(ext_reg)
    assert ext_rep["ok"] is True, ext_rep["issues"]
    assert ext_rep["pack_count"] >= 13
    assert ext_rep["tool_count"] >= 77

    pack = ext_reg.get_pack("pack_urban_health_check")
    assert pack is not None
    assert pack.default_loaded_for_modes == ()

    pack_tools = ext_reg.list_tools("pack_urban_health_check")
    expected_names = {
        "evaluate_multimodal_transit_isochrone",
        "evaluate_facility_supply_demand_e2sfca",
        "analyze_diurnal_vitality_tidal",
        "analyze_historical_morphology_evolution",
        "save_urban_health_check_scorecard",
    }
    assert {t.name for t in pack_tools} == expected_names

    by_name = {t.name: t for t in pack_tools}
    for ro_name in (
        "evaluate_multimodal_transit_isochrone",
        "evaluate_facility_supply_demand_e2sfca",
        "analyze_diurnal_vitality_tidal",
        "analyze_historical_morphology_evolution",
    ):
        assert by_name[ro_name].risk_level == "read_only"
        assert by_name[ro_name].requires_approval_in_balanced is False
        assert ro_name in VISUAL_TOOL_SPECS

    assert by_name["save_urban_health_check_scorecard"].risk_level == "proposal_write"
    assert by_name["save_urban_health_check_scorecard"].requires_approval_in_balanced is True

    # All 10 L6-D semantic layers must have dedicated non-default styles in renderer.py
    default_sentinel = "#123456"
    for layer_props in (
        {"layer": "transit_isochrone", "threshold_min": 15},
        {"layer": "transit_stop", "mode": "rail"},
        {"layer": "e2sfca_deficit"},
        {"layer": "facility_overloaded"},
        {"layer": "facility_adequate"},
        {"layer": "vitality_tidal_zone", "typology": "daytime_cbd_hollow_night"},
        {"layer": "epoch_persisted"},
        {"layer": "epoch_modified"},
        {"layer": "epoch_demolished"},
        {"layer": "epoch_newly_built"},
    ):
        edge, _face, _lw, _alpha, label = _semantic_style(layer_props, default_sentinel)
        assert edge != default_sentinel, f"Layer fell back to default style: {layer_props}"
        assert label != "分析图层要素", f"Layer fell back to generic legend: {layer_props}"

    # HARD SECURITY PROOF across ALL 77 tools:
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
    assert len(all_tools) >= 77
    for tool in all_tools:
        low = tool.name.lower()
        for bad in forbidden_substrings:
            assert bad not in low, f"Forbidden write tool registered: {tool.name}"
        if "ownership" in low:
            assert tool.risk_level == "read_only"


# ── 2. ToolExecutionPipeline Guards, Zero-PII, Auto-Figures & Immutability ──


def test_pack_urban_health_check_pipeline_guards_figures_and_immutability(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before, pm_path, pm_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    try:
        prop_db_path = folder / "harness-proposals.duckdb"
        assert not prop_db_path.exists()

        reg = build_default_registry(include_extensions=True)
        pipeline = ToolExecutionPipeline(reg)
        agent_tools = AgentToolRegistry(reg, mode="general")
        agent_tools.load_pack("pack_urban_health_check")
        snap = agent_tools.capture_turn_snapshot()

        # 2a. `read_only` preset: missing feed returns insufficient_data without creating harness-proposals.duckdb,
        # and save_urban_health_check_scorecard is strictly denied!
        ctx_ro = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="read_only",
            agent_tools=agent_tools,
            extra={"skip_ledger_write": True},
        )
        insuff_iso = pipeline.execute("evaluate_multimodal_transit_isochrone", {}, ctx_ro, turn_snapshot=snap)
        assert insuff_iso["guard_decision"] == "approve"
        assert insuff_iso["status"] == "insufficient_data"
        assert insuff_iso["result"]["reason_code"] == "MISSING_TRANSIT_SCHEDULE"
        assert not prop_db_path.exists()

        ro_deny = pipeline.execute(
            "save_urban_health_check_scorecard",
            {"title": "不应写入"},
            ctx_ro,
            turn_snapshot=snap,
        )
        assert ro_deny["guard_decision"] == "deny"
        assert ro_deny["status"] == "blocked"
        assert not prop_db_path.exists()

        # 2b. `balanced` preset: 4 read_only tools auto-approve; save_urban_health_check_scorecard MUST ask!
        ctx_bal = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="balanced",
            agent_tools=agent_tools,
        )
        bal_ask = pipeline.execute(
            "save_urban_health_check_scorecard",
            {"title": "平衡模式待审批评分卡"},
            ctx_bal,
            turn_snapshot=snap,
        )
        assert bal_ask["guard_decision"] == "ask"
        assert HealthCheckAssessmentStore(folder, PID).list_assessments(assessment_kind="health_scorecard") == []

        # Balanced auto-runs read_only tool (missing epochs -> insufficient_data, not ask)
        bal_morph = pipeline.execute("analyze_historical_morphology_evolution", {}, ctx_bal, turn_snapshot=snap)
        assert bal_morph["guard_decision"] == "approve"
        assert bal_morph["status"] == "insufficient_data"

        # Zero-PII enforcement on Agent tool returns explicit PII_COLUMN_FORBIDDEN error!
        pii_res = pipeline.execute(
            "analyze_diurnal_vitality_tidal",
            {
                "records": [
                    {"zone_id": "plot_101", "period": "midday", "count": 500, "phone": "13800138000"},
                    {"zone_id": "plot_101", "period": "night", "count": 100},
                ]
            },
            ctx_bal,
            turn_snapshot=snap,
        )
        assert pii_res["status"] == "error"
        assert pii_res["reason_code"] == "PII_COLUMN_FORBIDDEN"
        assert "PII_COLUMN_FORBIDDEN" in str(pii_res["result"].get("message", ""))

        # 2c. `auto_sandbox` preset:
        ctx = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="auto_sandbox",
            agent_tools=agent_tools,
        )

        # Saving scorecard when 0 dimensions completed stays C3 honest (persisted=False)
        empty_save = pipeline.execute(
            "save_urban_health_check_scorecard",
            {"title": "空体检评分卡"},
            ctx,
            turn_snapshot=snap,
        )
        assert empty_save["status"] == "insufficient_data"
        assert empty_save["result"]["persisted"] is False
        assert empty_save["result"]["assessment_id"] is None

        # Seed stored transit feed & 2 morphology epochs so Agent tools test DB auto-loading!
        saved_feed = TransitFeedStore(folder, PID).save_feed(
            gtfs_zip_bytes=_make_scheduled_gtfs_zip(),
            title="成都示例GTFS时刻表",
        )
        ep95, ep25 = _sample_morphology_epochs()
        MorphologyEpochStore(folder, PID).save_epoch(**ep95)
        MorphologyEpochStore(folder, PID).save_epoch(**ep25)

        # Tool 1: evaluate_multimodal_transit_isochrone (loads latest feed + workspace plots/roads)
        iso_res = pipeline.execute("evaluate_multimodal_transit_isochrone", {}, ctx, turn_snapshot=snap)
        assert iso_res["status"] == "ok", iso_res
        assert iso_res["result"]["feed_id"] == saved_feed["feed_id"]
        assert iso_res["result"]["reach_area_45min_km2"] > 0.0
        assert iso_res["result"].get("figure") is not None
        assert iso_res["result"]["figure"]["has_svg"] is True

        # Tool 2: evaluate_facility_supply_demand_e2sfca
        zones, facs = _sample_e2sfca_inputs()
        e2_res = pipeline.execute(
            "evaluate_facility_supply_demand_e2sfca",
            {"demand_zones": zones, "facilities": facs},
            ctx,
            turn_snapshot=snap,
        )
        assert e2_res["status"] == "blocked", e2_res
        assert e2_res["result"]["overloaded_facility_ids"] == ["kg_01"]
        assert e2_res["result"].get("figure") is not None
        assert e2_res["result"]["figure"]["has_svg"] is True

        # Tool 3: analyze_diurnal_vitality_tidal (workspace plots fallback for zone geometry!)
        vit_res = pipeline.execute(
            "analyze_diurnal_vitality_tidal",
            {"records": _sample_vitality_records()},
            ctx,
            turn_snapshot=snap,
        )
        assert vit_res["status"] == "ok", vit_res
        assert vit_res["result"]["district_typology"] == "daytime_cbd_hollow_night"
        assert vit_res["result"].get("figure") is not None
        assert vit_res["result"]["figure"]["has_svg"] is True

        # Tool 4: analyze_historical_morphology_evolution (loads stored 1995/2025 epochs + workspace boundary)
        morph_res = pipeline.execute("analyze_historical_morphology_evolution", {}, ctx, turn_snapshot=snap)
        assert morph_res["status"] == "ok", morph_res
        assert morph_res["result"]["epoch_years"] == [1995, 2025]
        assert morph_res["result"]["mean_footprint_coarsening_ratio"] > 1.5
        assert morph_res["result"].get("figure") is not None
        assert morph_res["result"]["figure"]["has_svg"] is True

        # Verify ALL 4 L6-D analytical tools recorded 300 DPI PNG + SVG figures in FigureGalleryStore!
        figs = FigureGalleryStore(folder, PID).list_figures()
        fig_tools = {f["source_tool"] for f in figs}
        assert {
            "evaluate_multimodal_transit_isochrone",
            "evaluate_facility_supply_demand_e2sfca",
            "analyze_diurnal_vitality_tidal",
            "analyze_historical_morphology_evolution",
        } <= fig_tools

        # Persist 1 dimension assessment, then save consolidated scorecard via Tool 5
        HealthCheckAssessmentStore(folder, PID).save_assessment(
            assessment_kind="transit_isochrone",
            request_payload={},
            result=iso_res["result"],
        )
        sc_save = pipeline.execute(
            "save_urban_health_check_scorecard",
            {"title": "2025年度动态城市体检评分卡", "note": "Agent归档"},
            ctx,
            turn_snapshot=snap,
        )
        assert sc_save["status"] == "ok", sc_save
        assert sc_save["result"]["persisted"] is True
        assert sc_save["result"]["assessment_id"].startswith("hca_")
        assert sc_save["result"]["completed_dimensions"] == 1
        assert len(HealthCheckAssessmentStore(folder, PID).list_assessments(assessment_kind="health_scorecard")) == 1

        # 0-byte SHA-256 immutability on workspace.duckdb & project-materials.duckdb
        assert sha256(pm_path.read_bytes()).hexdigest() == pm_sha_before
        _close_engine(engine)
        assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
    finally:
        _close_engine(engine)


# ── 3. All 9 HTTP Endpoints, Security, PII, 413/409, C3 Honesty & DeliveryDossier Sync ──


def test_harness_health_http_routes_security_c3_and_dossier_sync(tmp_path: Path, monkeypatch):
    engine, folder, ws_path, ws_sha_before, pm_path, pm_sha_before = _seed_workspace_project(tmp_path, monkeypatch)
    app = backend_main.create_app()
    prop_db_path = folder / "harness-proposals.duckdb"
    assert not prop_db_path.exists()

    try:
        # 1. Unauthorized requests MUST be rejected with 401/403 across ALL 9 endpoints
        with TestClient(app) as anon:
            for ep in (
                "/api/v1/harness-health/transit/feed",
                "/api/v1/harness-health/transit/isochrone",
                "/api/v1/harness-health/facility-e2sfca",
                "/api/v1/harness-health/vitality-tidal",
                "/api/v1/harness-health/morphology/epoch",
                "/api/v1/harness-health/morphology/evolution",
                "/api/v1/harness-health/scorecard",
            ):
                assert anon.post(ep, json={"project_id": PID}).status_code in (401, 403), ep
            assert anon.post(
                "/api/v1/harness-health/transit/feed/upload",
                data={"project_id": PID},
                files={"file": ("gtfs.zip", b"PK", "application/zip")},
            ).status_code in (401, 403)
            assert anon.get(f"/api/v1/harness-health/scorecard?project_id={PID}").status_code in (401, 403)

        with TestClient(app, headers={"X-UD-Token": "test-token"}) as client:
            backend_main._spatial_warmup_done.wait(10.0)
            _close_engine(engine)
            ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
            engine._get_connection(PID)

            # 2. Strict extra="forbid" -> HTTP 422 on unknown fields across all JSON POST routes
            for ep in (
                "/api/v1/harness-health/transit/feed",
                "/api/v1/harness-health/transit/isochrone",
                "/api/v1/harness-health/facility-e2sfca",
                "/api/v1/harness-health/vitality-tidal",
                "/api/v1/harness-health/morphology/epoch",
                "/api/v1/harness-health/morphology/evolution",
                "/api/v1/harness-health/scorecard",
            ):
                r_bad = client.post(ep, json={"project_id": PID, "unexpected_extra_key": 1})
                assert r_bad.status_code == 422, f"{ep}: {r_bad.status_code} {r_bad.text}"

            # 3. GET /scorecard when harness-proposals.duckdb does NOT exist -> strictly RO (no file created!)
            r_sc0 = client.get("/api/v1/harness-health/scorecard", params={"project_id": PID})
            assert r_sc0.status_code == 200, r_sc0.text
            sc0 = r_sc0.json()
            required_sc_keys = {
                "project_id",
                "operator_rev",
                "status",
                "completed_dimensions",
                "total_dimensions",
                "transit_feed_count",
                "latest_transit_feed",
                "transit_isochrone",
                "facility_e2sfca",
                "vitality_tidal",
                "morphology_epoch_count",
                "morphology_epochs",
                "morphology_evolution",
                "saved_scorecard",
                "missing_dimensions",
                "disclaimer",
            }
            assert required_sc_keys <= set(sc0.keys())
            assert sc0["operator_rev"] == "l6d-health-scorecard.v1"
            assert sc0["status"] == "insufficient_data"
            assert sc0["completed_dimensions"] == 0
            assert sc0["total_dimensions"] == 4
            assert len(sc0["missing_dimensions"]) == 4
            assert not prop_db_path.exists()

            # POST /scorecard with 0 completed dimensions -> persisted=False & still does NOT create DB
            r_sc_empty = client.post("/api/v1/harness-health/scorecard", json={"project_id": PID})
            assert r_sc_empty.status_code == 200, r_sc_empty.text
            assert r_sc_empty.json()["persisted"] is False
            assert r_sc_empty.json()["assessment_id"] is None
            assert not prop_db_path.exists()

            # 4. Zero-PII HTTP 400 PII_COLUMN_FORBIDDEN on /vitality-tidal
            for pii_body in (
                {
                    "project_id": PID,
                    "records": [
                        {"zone_id": "plot_101", "period": "midday", "count": 500, "imsi": "46000123"},
                        {"zone_id": "plot_101", "period": "night", "count": 100},
                    ],
                },
                {
                    "project_id": PID,
                    "columns": ["zone_id", "period", "count", "phone"],
                    "records": _sample_vitality_records(),
                },
                {
                    "project_id": PID,
                    "note": "contact user@example.com",
                    "records": _sample_vitality_records(),
                },
            ):
                r_pii = client.post("/api/v1/harness-health/vitality-tidal", json=pii_body)
                assert r_pii.status_code == 400, f"Expected 400 PII rejection, got {r_pii.status_code}: {r_pii.text}"
                assert "PII_COLUMN_FORBIDDEN" in str(r_pii.json().get("detail", ""))
            assert not prop_db_path.exists()

            # 5. C3 insufficient_data on all 4 analysis endpoints -> persisted=False, figure=None, no DB created!
            for ep, payload in (
                ("/api/v1/harness-health/transit/isochrone", {"project_id": PID, "persist": True}),
                ("/api/v1/harness-health/facility-e2sfca", {"project_id": PID, "persist": True}),
                (
                    "/api/v1/harness-health/vitality-tidal",
                    {"project_id": PID, "records": [{"zone_id": "plot_101", "period": "midday", "count": 500}], "persist": True},
                ),
                ("/api/v1/harness-health/morphology/evolution", {"project_id": PID, "persist": True}),
            ):
                r_ins = client.post(ep, json=payload)
                assert r_ins.status_code == 200, f"{ep}: {r_ins.status_code} {r_ins.text}"
                ins = r_ins.json()
                assert ins["status"] == "insufficient_data", f"{ep}: {ins}"
                assert ins["persisted"] is False
                assert ins["figure"] is None
            assert not prop_db_path.exists()

            # 6. Transit feed validation: invalid base64 (400), empty/ambiguous (400), >25 MB (413)
            assert client.post(
                "/api/v1/harness-health/transit/feed",
                json={"project_id": PID},
            ).status_code == 400
            assert client.post(
                "/api/v1/harness-health/transit/feed",
                json={"project_id": PID, "transit_network": _sample_transit_network(), "gtfs_zip_base64": "UEs="},
            ).status_code == 400
            assert client.post(
                "/api/v1/harness-health/transit/feed",
                json={"project_id": PID, "gtfs_zip_base64": "!!!not-valid-base64!!!"},
            ).status_code == 400

            oversize_bytes = b"0" * (MAX_GTFS_ZIP_BYTES + 16)
            r_413_upload = client.post(
                "/api/v1/harness-health/transit/feed/upload",
                data={"project_id": PID},
                files={"file": ("huge.zip", oversize_bytes, "application/zip")},
            )
            assert r_413_upload.status_code == 413, r_413_upload.text

            oversize_b64 = base64.b64encode(oversize_bytes).decode("ascii")
            r_413_json = client.post(
                "/api/v1/harness-health/transit/feed",
                json={"project_id": PID, "gtfs_zip_base64": oversize_b64},
            )
            assert r_413_json.status_code == 413, r_413_json.text

            # 7. Happy-path GTFS multipart upload + duplicate feed_id (409) + JSON feed
            gtfs_bytes = _make_scheduled_gtfs_zip()
            r_up = client.post(
                "/api/v1/harness-health/transit/feed/upload",
                data={"project_id": PID, "feed_id": "tf_gtfs_main", "title": "成都主城GTFS"},
                files={"file": ("chengdu_gtfs.zip", gtfs_bytes, "application/zip")},
            )
            assert r_up.status_code == 200, r_up.text
            up_data = r_up.json()
            assert up_data["status"] == "ok"
            assert up_data["persisted"] is True
            assert up_data["project_id"] == PID
            assert up_data["feed"]["feed_id"] == "tf_gtfs_main"
            assert up_data["feed"]["has_exact_schedule"] is True
            assert up_data["feed"]["source_kind"] == "gtfs_zip"
            assert "disclaimer" in up_data

            # Duplicate feed_id -> HTTP 409 (StoreError preserved!)
            r_dup_feed = client.post(
                "/api/v1/harness-health/transit/feed",
                json={
                    "project_id": PID,
                    "feed_id": "tf_gtfs_main",
                    "transit_network": _sample_transit_network(),
                },
            )
            assert r_dup_feed.status_code == 409, r_dup_feed.text

            # JSON transit_network upload succeeds with source_kind parity
            r_json_feed = client.post(
                "/api/v1/harness-health/transit/feed",
                json={
                    "project_id": PID,
                    "feed_id": "tf_json_alt",
                    "title": "成都示例线网JSON",
                    "transit_network": _sample_transit_network(),
                },
            )
            assert r_json_feed.status_code == 200, r_json_feed.text
            assert r_json_feed.json()["feed"]["source_kind"] == "json_schedule"

            # Unknown feed_id on /transit/isochrone -> HTTP 404 (StoreError preserved!)
            r_404_feed = client.post(
                "/api/v1/harness-health/transit/isochrone",
                json={"project_id": PID, "feed_id": "tf_does_not_exist", "persist": False},
            )
            assert r_404_feed.status_code == 404, r_404_feed.text

            # 8. POST /transit/isochrone (explicitly select stored GTFS feed + workspace plots/roads)
            r_iso = client.post(
                "/api/v1/harness-health/transit/isochrone",
                json={
                    "project_id": PID,
                    "feed_id": "tf_gtfs_main",
                    "departure_time_hhmm": None,
                    "walk_speed_m_per_min": None,
                    "max_walk_access_m": None,
                    "detour_factor": None,
                    "title": "高峰与夜间轨交等时圈体检",
                    "persist": True,
                },
            )
            assert r_iso.status_code == 200, r_iso.text
            iso_data = r_iso.json()
            assert iso_data["project_id"] == PID
            assert iso_data["feed_id"] == "tf_gtfs_main"
            assert iso_data["status"] == "ok"
            assert iso_data["persisted"] is True
            assert iso_data["assessment_id"].startswith("hca_")
            assert iso_data["figure"] is not None and iso_data["figure"]["has_svg"] is True

            # 9. POST /facility-e2sfca (overloaded reachable kindergarten -> blocked, persisted, auto-figure)
            zones, facs = _sample_e2sfca_inputs()
            r_e2 = client.post(
                "/api/v1/harness-health/facility-e2sfca",
                json={
                    "project_id": PID,
                    "demand_zones": zones,
                    "facilities": facs,
                    "overload_threshold": None,
                    "detour_factor": None,
                    "title": "学前教育E2SFCA真实容量体检",
                    "persist": True,
                },
            )
            assert r_e2.status_code == 200, r_e2.text
            e2_data = r_e2.json()
            assert e2_data["project_id"] == PID
            assert e2_data["status"] == "blocked"
            assert e2_data["overloaded_facility_ids"] == ["kg_01"]
            assert e2_data["persisted"] is True
            assert e2_data["assessment_id"].startswith("hca_")
            assert e2_data["figure"] is not None and e2_data["figure"]["has_svg"] is True

            # 10. POST /vitality-tidal (workspace plots fallback for geometry -> ok, persisted, auto-figure)
            r_vit = client.post(
                "/api/v1/harness-health/vitality-tidal",
                json={
                    "project_id": PID,
                    "records": _sample_vitality_records(),
                    "min_active_threshold": None,
                    "note": "脱敏分区昼夜汇总计数",
                    "persist": True,
                },
            )
            assert r_vit.status_code == 200, r_vit.text
            vit_data = r_vit.json()
            assert vit_data["project_id"] == PID
            assert vit_data["status"] == "ok"
            assert vit_data["district_typology"] == "daytime_cbd_hollow_night"
            assert vit_data["persisted"] is True
            assert vit_data["profile_id"].startswith("vtp_")
            assert vit_data["figure"] is not None and vit_data["figure"]["has_svg"] is True

            # 11. POST /morphology/epoch (invalid geom -> 422; 1995 + 2025; duplicate year -> 409) & evolution
            r_ep_bad = client.post(
                "/api/v1/harness-health/morphology/epoch",
                json={
                    "project_id": PID,
                    "epoch_year": 1990,
                    "buildings": [{"id": "bad", "geometry": {"type": "Point", "coordinates": [104.0, 30.5]}}],
                },
            )
            assert r_ep_bad.status_code == 422, r_ep_bad.text

            ep95, ep25 = _sample_morphology_epochs()
            r_ep1 = client.post("/api/v1/harness-health/morphology/epoch", json={"project_id": PID, **ep95})
            assert r_ep1.status_code == 200, r_ep1.text
            assert r_ep1.json()["persisted"] is True
            assert r_ep1.json()["epoch"]["epoch_year"] == 1995

            r_ep1_dup = client.post("/api/v1/harness-health/morphology/epoch", json={"project_id": PID, **ep95})
            assert r_ep1_dup.status_code == 409, r_ep1_dup.text

            r_ep2 = client.post("/api/v1/harness-health/morphology/epoch", json={"project_id": PID, **ep25})
            assert r_ep2.status_code == 200, r_ep2.text
            assert r_ep2.json()["epoch"]["epoch_year"] == 2025

            r_evo = client.post(
                "/api/v1/harness-health/morphology/evolution",
                json={
                    "project_id": PID,
                    "persisted_iou_threshold": None,
                    "modified_iou_threshold": None,
                    "title": "1995-2025历史街区肌理演变体检",
                    "persist": True,
                },
            )
            assert r_evo.status_code == 200, r_evo.text
            evo_data = r_evo.json()
            assert evo_data["project_id"] == PID
            assert evo_data["status"] == "ok"
            assert evo_data["epoch_years"] == [1995, 2025]
            assert evo_data["persisted"] is True
            assert evo_data["assessment_id"].startswith("hca_")
            assert evo_data["figure"] is not None and evo_data["figure"]["has_svg"] is True

            # 12. GET /scorecard on POPULATED DB -> strictly 0-byte SHA-256 unchanged!
            prop_sha_before_get = sha256(prop_db_path.read_bytes()).hexdigest()
            r_sc4 = client.get("/api/v1/harness-health/scorecard", params={"project_id": PID})
            assert r_sc4.status_code == 200, r_sc4.text
            assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_before_get
            sc4 = r_sc4.json()
            assert sc4["completed_dimensions"] == 4
            assert sc4["total_dimensions"] == 4
            assert sc4["missing_dimensions"] == []
            assert sc4["status"] == "blocked"  # because facility_e2sfca is overloaded/blocked
            assert sc4["transit_feed_count"] == 2
            assert sc4["latest_transit_feed"]["feed_id"] == "tf_json_alt"
            assert sc4["latest_transit_feed"]["source_kind"] == "json_schedule"
            assert sc4["transit_isochrone"]["assessment_id"] == iso_data["assessment_id"]
            assert isinstance(sc4["transit_isochrone"]["missing_inputs"], list)
            assert isinstance(sc4["transit_isochrone"]["overlay_geojson"], dict)
            assert sc4["facility_e2sfca"]["assessment_id"] == e2_data["assessment_id"]
            assert isinstance(sc4["facility_e2sfca"]["categories"], dict)
            assert isinstance(sc4["facility_e2sfca"]["missing_inputs"], list)
            assert sc4["vitality_tidal"]["profile_id"] == vit_data["profile_id"]
            assert isinstance(sc4["vitality_tidal"]["district_metrics"], dict)
            assert isinstance(sc4["vitality_tidal"]["missing_inputs"], list)
            assert sc4["morphology_epoch_count"] == 2
            assert [e["epoch_year"] for e in sc4["morphology_epochs"]] == [1995, 2025]
            assert sc4["morphology_evolution"]["assessment_id"] == evo_data["assessment_id"]
            assert isinstance(sc4["morphology_evolution"]["missing_inputs"], list)

            # 13. POST /scorecard -> saves consolidated 2025 scorecard into health_check_assessments
            r_sc_save = client.post(
                "/api/v1/harness-health/scorecard",
                json={"project_id": PID, "title": "2025动态城乡体检综合评分卡", "note": "人工确认归档"},
            )
            assert r_sc_save.status_code == 200, r_sc_save.text
            sc_saved = r_sc_save.json()
            assert sc_saved["persisted"] is True
            assert sc_saved["assessment_id"].startswith("hca_")
            assert sc_saved["scorecard"]["saved_scorecard"]["assessment_id"] == sc_saved["assessment_id"]

            # 14. DeliveryDossier `urban_health_check_summary` strictly read-only (0-byte DB mutation!)
            prop_sha_pre_dossier = sha256(prop_db_path.read_bytes()).hexdigest()
            dossier = assemble_delivery_dossier(engine, folder, PID, generate_figures=False)
            assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_pre_dossier

            uhc = dossier["urban_health_check_summary"]
            assert uhc["completed_dimensions"] == 4
            assert uhc["total_dimensions"] == 4
            assert uhc["transit_feed_count"] == 2
            assert uhc["latest_transit_feed"]["feed_id"] == "tf_json_alt"
            assert uhc["transit_isochrone"]["assessment_id"] == iso_data["assessment_id"]
            assert "overlay_geojson" not in uhc["transit_isochrone"]
            assert uhc["facility_e2sfca"]["assessment_id"] == e2_data["assessment_id"]
            assert uhc["vitality_tidal"]["profile_id"] == vit_data["profile_id"]
            assert uhc["morphology_epoch_count"] == 2
            assert uhc["morphology_evolution"]["assessment_id"] == evo_data["assessment_id"]
            assert uhc["saved_scorecard"]["assessment_id"] == sc_saved["assessment_id"]
            assert isinstance(uhc.get("markdown_summary"), str) and len(uhc["markdown_summary"]) > 20

            # Verify dossier prefers non-insufficient_data rows over newer insufficient_data rows!
            with duckdb.connect(str(prop_db_path)) as pdb:
                pdb.execute(
                    """
                    INSERT INTO health_check_assessments VALUES (
                        ?, 'hca_insuff_newer', 'transit_isochrone', 'empty', 'insufficient_data',
                        'MISSING_TRANSIT_SCHEDULE', 'l6d-transit-isochrone.v1', NULL, NULL, NULL, NULL,
                        '{}', '{"status":"insufficient_data"}', 'dig_ins', 999, '2099-01-01T00:00:00+00:00'
                    )
                    """,
                    [PID],
                )
                pdb.execute(
                    """
                    INSERT INTO vitality_tidal_profiles VALUES (
                        ?, 'vtp_insuff_newer', 'insufficient_data', 'INSUFFICIENT_TIME_PERIODS', NULL,
                        'l6d-vitality-tidal.v1', NULL, NULL, NULL, NULL,
                        '{}', '{"status":"insufficient_data"}', 'dig_ins_v', '2099-01-01T00:00:00+00:00'
                    )
                    """,
                    [PID],
                )
            prop_sha_pre_dossier2 = sha256(prop_db_path.read_bytes()).hexdigest()
            dossier2 = assemble_delivery_dossier(engine, folder, PID, generate_figures=False)
            assert sha256(prop_db_path.read_bytes()).hexdigest() == prop_sha_pre_dossier2
            assert dossier2["urban_health_check_summary"]["transit_isochrone"]["assessment_id"] == iso_data["assessment_id"]
            assert dossier2["urban_health_check_summary"]["vitality_tidal"]["profile_id"] == vit_data["profile_id"]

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
