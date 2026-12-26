"""Strict TDD tests for L6-D Task 1A: Multi-Modal GTFS / Schedule Isochrone Engine & TransitFeedStore."""
from __future__ import annotations

from hashlib import sha256
import io
import json
import math
import zipfile

import duckdb
import pytest
from shapely.geometry import Point

from desktop.backend.harness_health import (
    TRANSIT_ISOCHRONE_REV,
    TransitFeedStore,
    normalize_transit_network,
    parse_gtfs_zip_bytes,
    solve_multimodal_transit_isochrone,
)
from desktop.backend.harness_planning import build_analysis_plane
from desktop.backend.harness_sp1.store import StoreError, _DB_CONFIG, _db_path, _init_tables

# Chengdu metric anchor for deterministic geodesic coordinate generation
CD_LON = 104.0665
CD_LAT = 30.5728


def _plane_origin(lon0: float = CD_LON, lat0: float = CD_LAT):
    anchor = Point(lon0, lat0)
    plane = build_analysis_plane([anchor])
    origin_m = plane.project(anchor)
    return plane, origin_m


def _lonlat_at(dx_m: float, dy_m: float, lon0: float = CD_LON, lat0: float = CD_LAT) -> tuple[float, float]:
    plane, origin_m = _plane_origin(lon0, lat0)
    out = plane.output(Point(origin_m.x + dx_m, origin_m.y + dy_m))
    return float(out["coordinates"][0]), float(out["coordinates"][1])


def _point_wgs84(dx_m: float, dy_m: float) -> dict:
    lon, lat = _lonlat_at(dx_m, dy_m)
    return {"type": "Point", "coordinates": [lon, lat]}


def _rect_wgs84(x0: float, y0: float, x1: float, y1: float) -> dict:
    pts = [
        _lonlat_at(x0, y0),
        _lonlat_at(x1, y0),
        _lonlat_at(x1, y1),
        _lonlat_at(x0, y1),
        _lonlat_at(x0, y0),
    ]
    return {"type": "Polygon", "coordinates": [[[lon, lat] for lon, lat in pts]]}


def _line_wgs84(pts_m: list[tuple[float, float]]) -> dict:
    coords = []
    for x, y in pts_m:
        lon, lat = _lonlat_at(x, y)
        coords.append([lon, lat])
    return {"type": "LineString", "coordinates": coords}


def _fmt_gtfs_time(total_min: float) -> str:
    total_sec = int(round(total_min * 60))
    hh = total_sec // 3600
    mm = (total_sec % 3600) // 60
    ss = total_sec % 60
    return f"{hh:02d}:{mm:02d}:{ss:02d}"


def _build_gtfs_zip(files: dict[str, str | bytes], *, bom_files: set[str] | None = None) -> bytes:
    buf = io.BytesIO()
    bom_set = bom_files or set()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            if isinstance(content, bytes):
                raw = content
            else:
                prefix = "\ufeff" if name in bom_set else ""
                raw = (prefix + content).encode("utf-8")
            zf.writestr(name, raw)
    return buf.getvalue()


def _make_scheduled_gtfs_zip() -> bytes:
    """In-memory GTFS ZIP:
    - Rail Line M1: S0(0,0) -> S1(1200,0) -> S2(2400,0) -> S3(3600,0) -> S4(4800,0), 3 min/segment.
      AM peak 08:00..09:30 every 5 min; Night 21:00..22:30 every 25 min; plus 25:10:00 wrap trip.
    - Bus Line B1 (BRT tag): S2(2400,0) -> B_N1(2400,1000) -> B_N2(2400,2000), 4 min/segment.
      AM peak 08:00..09:30 every 5 min; Night 21:00..22:30 every 25 min.
    """
    stop_coords = {
        "S0": _lonlat_at(0.0, 0.0),
        "S1": _lonlat_at(1200.0, 0.0),
        "S2": _lonlat_at(2400.0, 0.0),
        "S3": _lonlat_at(3600.0, 0.0),
        "S4": _lonlat_at(4800.0, 0.0),
        "B_N1": _lonlat_at(2400.0, 1000.0),
        "B_N2": _lonlat_at(2400.0, 2000.0),
    }
    stops_lines = ["stop_id,stop_name,stop_lat,stop_lon"]
    for sid, (lon, lat) in stop_coords.items():
        stops_lines.append(f"{sid},Station {sid},{lat:.7f},{lon:.7f}")

    routes_csv = "\n".join([
        "route_id,route_short_name,route_long_name,route_type",
        "M1,Line 1,Metro Line 1,1",
        "B1,BRT-1,North BRT Express,3",
    ])

    trips_lines = ["route_id,service_id,trip_id,direction_id"]
    stop_times_lines = ["trip_id,arrival_time,departure_time,stop_id,stop_sequence"]

    m1_stops = ["S0", "S1", "S2", "S3", "S4"]
    b1_stops = ["S2", "B_N1", "B_N2"]

    def add_trip(route_id: str, trip_id: str, direction: int, stops: list[str], start_min: float, seg_min: float):
        trips_lines.append(f"{route_id},WKD,{trip_id},{direction}")
        for idx, sid in enumerate(stops):
            t_str = _fmt_gtfs_time(start_min + idx * seg_min)
            stop_times_lines.append(f"{trip_id},{t_str},{t_str},{sid},{idx + 1}")

    # AM Peak: 08:00 to 09:30 every 5 minutes
    for idx, dep in enumerate(range(8 * 60, 9 * 60 + 35, 5)):
        add_trip("M1", f"M1_AM_F_{idx}", 0, m1_stops, float(dep), 3.0)
        add_trip("M1", f"M1_AM_R_{idx}", 1, list(reversed(m1_stops)), float(dep), 3.0)
        add_trip("B1", f"B1_AM_F_{idx}", 0, b1_stops, float(dep), 4.0)

    # Night Off-Peak: 21:00 to 22:40 every 25 minutes
    for idx, dep in enumerate(range(21 * 60, 22 * 60 + 45, 25)):
        add_trip("M1", f"M1_PM_F_{idx}", 0, m1_stops, float(dep), 3.0)
        add_trip("M1", f"M1_PM_R_{idx}", 1, list(reversed(m1_stops)), float(dep), 3.0)
        add_trip("B1", f"B1_PM_F_{idx}", 0, b1_stops, float(dep), 4.0)

    # Post-midnight GTFS >24:00:00 wrap trip (25:10:00)
    add_trip("M1", "M1_LATE_WRAP", 0, m1_stops, 25 * 60 + 10.0, 3.0)

    return _build_gtfs_zip(
        {
            "stops.txt": "\n".join(stops_lines),
            "routes.txt": routes_csv,
            "trips.txt": "\n".join(trips_lines),
            "stop_times.txt": "\n".join(stop_times_lines),
        },
        bom_files={"stops.txt", "stop_times.txt"},
    )


def _make_json_transit_network(*, bus_only: bool = False) -> dict:
    s0_lon, s0_lat = _lonlat_at(0.0, 0.0)
    s1_lon, s1_lat = _lonlat_at(1000.0, 0.0)
    s2_lon, s2_lat = _lonlat_at(2000.0, 0.0)
    s3_lon, s3_lat = _lonlat_at(3000.0, 0.0)
    b1_lon, b1_lat = _lonlat_at(1000.0, 900.0)

    primary_mode = "bus" if bus_only else "rail"
    return {
        "stops": [
            {"stop_id": "N0", "name": "West Hub", "lon": s0_lon, "lat": s0_lat},
            {"stop_id": "N1", "name": "Central Plaza", "geometry": {"type": "Point", "coordinates": [s1_lon, s1_lat]}},
            {"stop_id": "N2", "name": "East Park", "lon": s2_lon, "lat": s2_lat},
            {"stop_id": "N3", "name": "Tech Valley", "lon": s3_lon, "lat": s3_lat},
            {"stop_id": "NB1", "name": "North Market", "lon": b1_lon, "lat": b1_lat, "mode": "bus"},
        ],
        "lines": [
            {
                "line_id": "L1",
                "name": "East-West Trunk",
                "mode": primary_mode,
                "stop_sequence": ["N0", "N1", "N2", "N3"],
                "segment_minutes": [3.0, 3.0, 3.0],
                "peak_headway_min": 4.0,
                "offpeak_headway_min": 28.0,
            },
            {
                "line_id": "BUS2",
                "name": "North Feeder",
                "mode": "bus",
                "stop_sequence": ["N1", "NB1"],
                "segment_minutes": [4.0],
                "peak_headway_min": 6.0,
                "offpeak_headway_min": 30.0,
            },
        ],
    }


# ── 1. Strict C3 Missing-Data Honesty ───────────────────────────────────────


def test_missing_transit_feed_returns_strict_insufficient_data():
    """Missing or empty transit schedule MUST return insufficient_data (NEVER fabricate coverage)."""
    origin = _point_wgs84(100.0, 0.0)

    res_none = solve_multimodal_transit_isochrone(origins=[origin])
    assert res_none["operator_rev"] == TRANSIT_ISOCHRONE_REV
    assert res_none["status"] == "insufficient_data"
    assert res_none["reason_code"] == "MISSING_TRANSIT_SCHEDULE"
    assert res_none["missing_inputs"] == ["transit_feed_or_schedule"]
    assert res_none["commute_45min_job_or_area_coverage_pct"] is None
    assert res_none["peak_vs_offpeak_reach_ratio"] is None
    assert res_none["isochrone_areas_km2"] == {}
    assert res_none["overlay_geojson"]["features"] == []
    json.dumps(res_none, allow_nan=False)

    # Empty dict / zero-segment schedule also returns MISSING_TRANSIT_SCHEDULE
    res_empty = solve_multimodal_transit_isochrone(
        transit_network={"stops": [], "lines": []},
        origins=[origin],
    )
    assert res_empty["status"] == "insufficient_data"
    assert res_empty["reason_code"] == "MISSING_TRANSIT_SCHEDULE"

    s0_lon, s0_lat = _lonlat_at(0.0, 0.0)
    res_no_lines = solve_multimodal_transit_isochrone(
        transit_network={"stops": [{"stop_id": "S0", "name": "S0", "lon": s0_lon, "lat": s0_lat}], "lines": []},
        origins=[origin],
    )
    assert res_no_lines["status"] == "insufficient_data"
    assert res_no_lines["reason_code"] == "MISSING_TRANSIT_SCHEDULE"

    # Valid transit network with NO origins and NO parcels -> MISSING_ANALYSIS_ORIGINS
    res_no_orig = solve_multimodal_transit_isochrone(transit_network=_make_json_transit_network())
    assert res_no_orig["status"] == "insufficient_data"
    assert res_no_orig["reason_code"] == "MISSING_ANALYSIS_ORIGINS"
    assert "origins_or_parcels" in res_no_orig["missing_inputs"]


# ── 2. In-Memory GTFS ZIP + Exact Schedule Time-Dependent Dijkstra ──────────


def test_gtfs_zip_parsing_bom_wrap_times_and_peak_vs_offpeak_decay():
    """Valid GTFS ZIP with 5-min peak vs 25-min night departures, UTF-8 BOM, >24:00:00 wrap,
    800m rail coverage %, weighted 45-min job coverage %, and semantic overlay layers."""
    gtfs_bytes = _make_scheduled_gtfs_zip()
    parsed = parse_gtfs_zip_bytes(gtfs_bytes)

    assert parsed["source_format"] == "gtfs_zip"
    assert parsed["has_exact_schedule"] is True
    assert parsed["summary"]["stop_count"] == 7
    assert parsed["summary"]["rail_stop_count"] == 5
    assert parsed["summary"]["brt_stop_count"] >= 2

    # Verify >24:00:00 wrap departure (25:10:00 == 1510.0 min) was preserved
    m1_s0_edges = [
        e for e in parsed["scheduled_edges"]
        if e["from_stop_id"] == "S0" and e["to_stop_id"] == "S1"
    ]
    assert m1_s0_edges
    assert any(abs(dep - 1510.0) < 1e-6 for e in m1_s0_edges for dep in e["departures_min"])

    # Origin ~240m west of S0 -> detour walk = 240 * 1.25 = 300m -> 4.0 min walk.
    # At 08:00: arrives S0 at 08:04 -> catches 08:05 train (1 min wait) -> reaches S4 at 08:17!
    # At 21:00: arrives S0 at 21:04 -> misses 21:00, waits 21 min for 21:25 train -> reaches S1 at 21:28,
    # CANNOT reach S2 (21:31) within 30 min!
    origin_parcel = {
        "id": "P_NEAR",
        "geometry": _rect_wgs84(-290.0, -50.0, -190.0, 50.0),  # centroid (-240, 0), 240m from S0 (rail)
        "properties": {"pop_total": 300},
    }
    far_parcel = {
        "id": "P_FAR",
        "geometry": _rect_wgs84(-2000.0, -50.0, -1900.0, 50.0),  # centroid (-1950, 0), >800m from all rail
        "properties": {"pop_total": 100},
    }

    # Destinations: 600 jobs at S4 (4800, 0) reachable within 45 min at 08:00; 400 jobs at (15000, 0) unreachable
    destinations = [
        {"id": "JOB_EAST", "geometry": _point_wgs84(4850.0, 0.0), "jobs": 600},
        {"id": "JOB_REMOTE", "geometry": _point_wgs84(15000.0, 0.0), "jobs": 400},
    ]

    res_peak = solve_multimodal_transit_isochrone(
        transit_network=parsed,
        origins=[_point_wgs84(-240.0, 0.0)],
        parcels=[origin_parcel, far_parcel],
        destinations=destinations,
        departure_time_hhmm="08:00",
        peak_departure_hhmm="08:00",
        offpeak_departure_hhmm="21:00",
        thresholds_min=[15, 30, 45],
    )
    res_offpeak = solve_multimodal_transit_isochrone(
        transit_network=parsed,
        origins=[_point_wgs84(-240.0, 0.0)],
        parcels=[origin_parcel, far_parcel],
        destinations=destinations,
        departure_time_hhmm="21:00",
        peak_departure_hhmm="08:00",
        offpeak_departure_hhmm="21:00",
        thresholds_min=[15, 30, 45],
    )

    assert res_peak["status"] == "ok"
    assert res_peak["reason_code"] == "OK"
    assert res_peak["network_mode"] == "detour_fallback"
    assert res_peak["schedule_mode"] == "exact_schedule"

    # Monotonic isochrone areas: 15 <= 30 <= 45
    areas_peak = res_peak["isochrone_areas_km2"]
    areas_off = res_offpeak["isochrone_areas_km2"]
    assert areas_peak["15"] <= areas_peak["30"] <= areas_peak["45"]
    assert areas_off["15"] <= areas_off["30"] <= areas_off["45"]

    # Peak 08:00 30-min reach MUST strictly exceed off-peak 21:00 30-min reach
    assert areas_peak["30"] > areas_off["30"] * 1.5
    assert res_peak["peak_vs_offpeak_reach_ratio"] is not None
    assert 0.0 < res_peak["peak_vs_offpeak_reach_ratio"] < 0.70

    # Verify exact arrival times at S0..S4 in peak (walk=4.0 + wait=1.0 -> dep 08:05 -> S1=8, S2=11, S3=14, S4=17)
    peak_stop_times = {s["stop_id"]: s["reachable_min"] for s in res_peak["reachable_stops"]}
    assert peak_stop_times["S1"] == pytest.approx(8.0, abs=0.25)
    assert peak_stop_times["S4"] == pytest.approx(17.0, abs=0.25)
    # Transfer at S2 (arr 08:11) from rail M1 -> BRT B1 incurs 6.0 min transfer penalty (ready 08:17 -> catches 08:20 -> B_N1 at 08:24)
    assert peak_stop_times["B_N1"] == pytest.approx(24.0, abs=0.25)

    # Off-peak S1 arrives at 21:28 (elapsed 28 min); S2 at 21:31 (elapsed 31 min > 30 min!)
    off_stop_times = {s["stop_id"]: s["reachable_min"] for s in res_offpeak["reachable_stops"]}
    assert off_stop_times["S1"] == pytest.approx(28.0, abs=0.25)
    assert off_stop_times["S2"] == pytest.approx(31.0, abs=0.25)

    # Exact population-weighted 800m rail coverage: 300 / (300 + 100) = 75.0%
    assert res_peak["rail_stop_count"] == 5
    assert res_peak["rail_800m_weight_basis"] == "population"
    assert res_peak["rail_800m_population_or_plot_coverage_pct"] == pytest.approx(75.0, abs=0.01)

    # Exact 45-min weighted job coverage: 600 / (600 + 400) = 60.0%
    assert res_peak["commute_45min_metric_basis"] == "employment_nodes_weighted_pct"
    assert res_peak["commute_45min_job_or_area_coverage_pct"] == pytest.approx(60.0, abs=0.01)

    # Verify overlay_geojson semantic layers and required properties
    features = res_peak["overlay_geojson"]["features"]
    iso_feats = [f for f in features if f["properties"].get("layer") == "transit_isochrone"]
    stop_feats = [f for f in features if f["properties"].get("layer") == "transit_stop"]
    assert len(iso_feats) == 3
    assert {f["properties"]["threshold_min"] for f in iso_feats} == {15, 30, 45}
    for feat in iso_feats:
        assert feat["properties"]["departure_time_hhmm"] == "08:00"
        assert feat["properties"]["area_km2"] > 0.0
    assert len(stop_feats) == 7
    for feat in stop_feats:
        assert "stop_id" in feat["properties"]
        assert feat["properties"]["mode"] in {"rail", "brt", "bus"}
        assert "reachable_min" in feat["properties"]

    # Without destinations: commute_45min_job_or_area_coverage_pct MUST be None (C3 honest!)
    res_no_dest = solve_multimodal_transit_isochrone(
        gtfs_zip_bytes=gtfs_bytes,
        origins=[_point_wgs84(-240.0, 0.0)],
        parcels=[origin_parcel, far_parcel],
        departure_time_hhmm="08:00",
    )
    assert res_no_dest["commute_45min_job_or_area_coverage_pct"] is None
    assert res_no_dest["commute_45min_metric_basis"] == "reach_area_km2"
    assert res_no_dest["reach_area_45min_km2"] > 0.0

    # Strict JSON safety (no NaN / Inf)
    json.dumps(res_peak, allow_nan=False)

    # Late-night wrap query at 25:05 catches 25:10:00 wrap train!
    res_wrap = solve_multimodal_transit_isochrone(
        transit_network=parsed,
        origins=[_point_wgs84(-120.0, 0.0)],  # walk = 150m = 2.0 min -> arrives 25:07 -> catches 25:10
        departure_time_hhmm="25:05",
    )
    wrap_times = {s["stop_id"]: s["reachable_min"] for s in res_wrap["reachable_stops"]}
    assert wrap_times["S1"] == pytest.approx(8.0, abs=0.25)


def test_gtfs_frequencies_and_nighttime_transit_desert_warning():
    """GTFS frequencies.txt with short AM peak headway and NO/very slow night service flags NIGHTTIME_TRANSIT_DESERT."""
    stops_csv = "\n".join([
        "stop_id,stop_name,stop_lat,stop_lon",
        f"R0,West,{_lonlat_at(0, 0)[1]:.7f},{_lonlat_at(0, 0)[0]:.7f}",
        f"R1,Mid1,{_lonlat_at(1200, 0)[1]:.7f},{_lonlat_at(1200, 0)[0]:.7f}",
        f"R2,Mid2,{_lonlat_at(2400, 0)[1]:.7f},{_lonlat_at(2400, 0)[0]:.7f}",
        f"R3,Mid3,{_lonlat_at(3600, 0)[1]:.7f},{_lonlat_at(3600, 0)[0]:.7f}",
        f"R4,East,{_lonlat_at(4800, 0)[1]:.7f},{_lonlat_at(4800, 0)[0]:.7f}",
    ])
    routes_csv = "route_id,route_short_name,route_type\nR_LINE,Metro R,2"
    trips_csv = "route_id,service_id,trip_id,direction_id\nR_LINE,WKD,T_FREQ,0"
    stop_times_csv = "\n".join([
        "trip_id,arrival_time,departure_time,stop_id,stop_sequence",
        "T_FREQ,06:00:00,06:00:00,R0,1",
        "T_FREQ,06:03:00,06:03:00,R1,2",
        "T_FREQ,06:06:00,06:06:00,R2,3",
        "T_FREQ,06:09:00,06:09:00,R3,4",
        "T_FREQ,06:12:00,06:12:00,R4,5",
    ])
    # Operates 07:00-09:30 every 4 min (240s), NOT operating at 21:00 -> severe nighttime desert!
    frequencies_csv = "\n".join([
        "trip_id,start_time,end_time,headway_secs",
        "T_FREQ,07:00:00,09:30:00,240",
    ])
    raw_zip = _build_gtfs_zip({
        "stops.txt": stops_csv,
        "routes.txt": routes_csv,
        "trips.txt": trips_csv,
        "stop_times.txt": stop_times_csv,
        "frequencies.txt": frequencies_csv,
    })

    res = solve_multimodal_transit_isochrone(
        gtfs_zip_bytes=raw_zip,
        origins=[_point_wgs84(0.0, 0.0)],
        departure_time_hhmm="08:00",
        peak_departure_hhmm="08:00",
        offpeak_departure_hhmm="21:00",
    )
    assert res["status"] == "ok"
    assert res["schedule_mode"] == "headway"
    assert res["peak_vs_offpeak_reach_ratio"] is not None
    assert res["peak_vs_offpeak_reach_ratio"] < 0.50
    warning_codes = [w["code"] for w in res["warnings"]]
    assert "NIGHTTIME_TRANSIT_DESERT" in warning_codes


# ── 3. JSON Schedule + Road Graph vs Detour Fallback & Bus-Only Rail=0 ─────


def test_json_schedule_road_graph_vs_detour_fallback_and_zero_rail_coverage():
    """JSON transit schedule works in both `road_graph` and `detour_fallback` modes;
    bus-only network reports `rail_stop_count == 0` and `rail_800m_population_or_plot_coverage_pct == 0.0`."""
    net_rail = _make_json_transit_network(bus_only=False)
    origin = _point_wgs84(-200.0, 0.0)

    # Road grid along x-axis from -400m to +3400m + north branch to NB1 + detoured parcel road
    roads = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": _line_wgs84([(-400, 0), (3400, 0)]), "properties": {"id": "r_ew"}},
            {"type": "Feature", "geometry": _line_wgs84([(1000, -400), (1000, 1200)]), "properties": {"id": "r_ns"}},
            {"type": "Feature", "geometry": _line_wgs84([(0, -400), (0, 400)]), "properties": {"id": "r_s0"}},
            {"type": "Feature", "geometry": _line_wgs84([(2000, -400), (2000, 400)]), "properties": {"id": "r_s2"}},
            {"type": "Feature", "geometry": _line_wgs84([(3000, -400), (3000, 400)]), "properties": {"id": "r_s3"}},
        ],
    }

    parcels = [
        {"id": "PL1", "geometry": _rect_wgs84(-250, -50, -150, 50)},  # 200m from N0 along r_ew
        {"id": "PL2", "geometry": _rect_wgs84(950, 850, 1050, 950)},  # 900m north of N1 along r_ns (>800m!)
    ]

    res_road = solve_multimodal_transit_isochrone(
        transit_network=net_rail,
        origins=[origin],
        parcels=parcels,
        roads=roads,
        departure_time_hhmm="08:00",
    )
    res_fallback = solve_multimodal_transit_isochrone(
        transit_network=net_rail,
        origins=[origin],
        parcels=parcels,
        roads=None,
        departure_time_hhmm="08:00",
    )

    assert res_road["status"] == "ok"
    assert res_road["network_mode"] == "road_graph"
    assert res_road["rail_800m_method"] == "road_network_800m"
    assert res_road["rail_800m_weight_basis"] == "plot_area"
    assert res_road["rail_800m_population_or_plot_coverage_pct"] == pytest.approx(50.0, abs=0.5)
    assert res_road["peak_vs_offpeak_reach_ratio"] < 1.0

    assert res_fallback["status"] == "ok"
    assert res_fallback["network_mode"] == "detour_fallback"
    assert res_fallback["rail_800m_method"] == "euclidean_800m"
    assert res_fallback["rail_800m_population_or_plot_coverage_pct"] == pytest.approx(50.0, abs=0.5)
    assert res_fallback["isochrone_areas_km2"]["30"] != res_road["isochrone_areas_km2"]["30"]

    # Bus-only network: zero rail stops -> rail_800m == 0.0 and rail_stop_count == 0
    net_bus = _make_json_transit_network(bus_only=True)
    res_bus = solve_multimodal_transit_isochrone(
        transit_network=net_bus,
        parcels=parcels,
        departure_time_hhmm="08:00",
    )
    assert res_bus["status"] == "ok"
    assert res_bus["rail_stop_count"] == 0
    assert res_bus["rail_800m_population_or_plot_coverage_pct"] == 0.0


def test_json_schedule_strict_numeric_validation():
    """normalize_transit_network rejects bool, NaN/Inf, negative segment times/headways, invalid lat/lon."""
    s0_lon, s0_lat = _lonlat_at(0.0, 0.0)
    s1_lon, s1_lat = _lonlat_at(800.0, 0.0)

    # Boolean coordinate
    with pytest.raises(ValueError):
        normalize_transit_network({
            "stops": [{"stop_id": "S0", "lon": True, "lat": s0_lat}],
            "lines": [],
        })

    # Invalid latitude > 90
    with pytest.raises(ValueError):
        normalize_transit_network({
            "stops": [{"stop_id": "S0", "lon": s0_lon, "lat": 95.0}],
            "lines": [],
        })

    # NaN segment_minutes
    with pytest.raises(ValueError):
        normalize_transit_network({
            "stops": [
                {"stop_id": "S0", "lon": s0_lon, "lat": s0_lat},
                {"stop_id": "S1", "lon": s1_lon, "lat": s1_lat},
            ],
            "lines": [{
                "line_id": "L1",
                "mode": "rail",
                "stop_sequence": ["S0", "S1"],
                "segment_minutes": [math.nan],
                "peak_headway_min": 5.0,
                "offpeak_headway_min": 15.0,
            }],
        })

    # Negative segment time
    with pytest.raises(ValueError):
        normalize_transit_network({
            "stops": [
                {"stop_id": "S0", "lon": s0_lon, "lat": s0_lat},
                {"stop_id": "S1", "lon": s1_lon, "lat": s1_lat},
            ],
            "lines": [{
                "line_id": "L1",
                "mode": "rail",
                "stop_sequence": ["S0", "S1"],
                "segment_minutes": [-2.0],
                "peak_headway_min": 5.0,
                "offpeak_headway_min": 15.0,
            }],
        })

    # Negative or bool headway
    with pytest.raises(ValueError):
        normalize_transit_network({
            "stops": [
                {"stop_id": "S0", "lon": s0_lon, "lat": s0_lat},
                {"stop_id": "S1", "lon": s1_lon, "lat": s1_lat},
            ],
            "lines": [{
                "line_id": "L1",
                "mode": "bus",
                "stop_sequence": ["S0", "S1"],
                "segment_minutes": [3.0],
                "peak_headway_min": -5.0,
                "offpeak_headway_min": 15.0,
            }],
        })

    with pytest.raises(ValueError):
        normalize_transit_network({
            "stops": [
                {"stop_id": "S0", "lon": s0_lon, "lat": s0_lat},
                {"stop_id": "S1", "lon": s1_lon, "lat": s1_lat},
            ],
            "lines": [{
                "line_id": "L1",
                "mode": "bus",
                "stop_sequence": ["S0", "S1"],
                "segment_minutes": [3.0],
                "peak_headway_min": True,
                "offpeak_headway_min": 15.0,
            }],
        })


# ── 4. GTFS ZIP Security Guards (Bomb, Oversize, Corrupt, Zip-Slip) ─────────


def test_gtfs_zip_security_guards():
    """ZIP bomb, oversized compressed payload, corrupt bytes, zip-slip, and member caps MUST raise ValueError."""
    # 1) Corrupt / non-ZIP bytes
    with pytest.raises(ValueError, match="CORRUPT_GTFS_ZIP"):
        parse_gtfs_zip_bytes(b"not a valid zip payload at all")

    # 2) Oversized compressed ZIP
    valid_zip = _make_scheduled_gtfs_zip()
    with pytest.raises(ValueError, match="GTFS_ZIP_TOO_LARGE"):
        parse_gtfs_zip_bytes(valid_zip, max_zip_bytes=128)

    # 3) ZIP bomb (small compressed repetitive payload expanding beyond max_decompressed_bytes)
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("stops.txt", "0" * (2 * 1024 * 1024))  # compresses to ~2 KB, expands to 2 MB
        zf.writestr("routes.txt", "route_id,route_type\nR1,1\n")
        zf.writestr("trips.txt", "route_id,trip_id\nR1,T1\n")
        zf.writestr("stop_times.txt", "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n")
    bomb_bytes = bomb_buf.getvalue()
    assert len(bomb_bytes) < 20_000
    with pytest.raises(ValueError, match="GTFS_ZIP_BOMB"):
        parse_gtfs_zip_bytes(bomb_bytes, max_decompressed_bytes=512 * 1024)

    # 4) Zip-slip traversal & absolute paths
    for bad_name in ("../stops.txt", "sub/../../evil.txt", "/etc/passwd", "C:\\Windows\\evil.txt"):
        slip_bytes = _build_gtfs_zip({bad_name: "evil"})
        with pytest.raises(ValueError, match="GTFS_ZIP_UNSAFE_PATH"):
            parse_gtfs_zip_bytes(slip_bytes)

    # 5) Too many members
    many_files = {f"f_{i}.txt": "x" for i in range(12)}
    many_bytes = _build_gtfs_zip(many_files)
    with pytest.raises(ValueError, match="GTFS_ZIP_TOO_MANY_MEMBERS"):
        parse_gtfs_zip_bytes(many_bytes, max_members=5)

    # 6) Missing required GTFS table
    incomplete_zip = _build_gtfs_zip({
        "stops.txt": "stop_id,stop_lat,stop_lon\nS0,30.5,104.0\n",
        "routes.txt": "route_id,route_type\nR1,1\n",
    })
    with pytest.raises(ValueError, match="MISSING_GTFS_REQUIRED_TABLE"):
        parse_gtfs_zip_bytes(incomplete_zip)


# ── 5. TransitFeedStore: CRUD, 409 Duplicate, Malformed JSON, 0-Byte RO ─────


def test_transit_feed_store_crud_guards_and_zero_byte_ro_immutability(tmp_path):
    """TransitFeedStore persists strictly in harness-proposals.duckdb, guards duplicates/limit/malformed JSON,
    and guarantees 0-byte SHA-256 read-only immutability on non-existent and existing DBs."""
    proj_dir = tmp_path / "project_l6d"
    store = TransitFeedStore(proj_dir, "proj_l6d_01")

    # 1) Non-existent folder & DB: reads MUST NOT create folder or DB file!
    assert store.list_feeds() == []
    assert store.get_feed("tf_missing") is None
    assert store.get_latest_feed() is None
    assert not proj_dir.exists()

    # Create sibling workspace.duckdb to verify 0-byte immutability
    proj_dir.mkdir(parents=True)
    ws_path = proj_dir / "workspace.duckdb"
    ws_path.write_bytes(b"immutable-workspace-sentinel-v1")
    ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()

    # 2) Existing harness-proposals.duckdb WITHOUT gtfs_transit_feeds table -> 0-byte SHA-256 unchanged on reads
    db_file = _db_path(proj_dir)
    con = duckdb.connect(str(db_file), config=_DB_CONFIG)
    try:
        _init_tables(con)
    finally:
        con.close()
    sha_pre_read = sha256(db_file.read_bytes()).hexdigest()

    assert store.list_feeds() == []
    assert store.get_feed("tf_missing") is None
    assert store.get_latest_feed() is None
    assert sha256(db_file.read_bytes()).hexdigest() == sha_pre_read

    # 3) Invalid limit raises StoreError("INVALID_LIMIT", 400)
    for bad_limit in (0, -5, True, "10", 500):
        with pytest.raises(StoreError) as exc_lim:
            store.list_feeds(limit=bad_limit)  # type: ignore[arg-type]
        assert exc_lim.value.code == "INVALID_LIMIT"
        assert exc_lim.value.status_code == 400

    # 4) Save GTFS ZIP feed and JSON feed
    saved_gtfs = store.save_feed(
        gtfs_zip_bytes=_make_scheduled_gtfs_zip(),
        feed_id="tf_gtfs_001",
        title="成都示范区 GTFS 时刻表",
        note="AM peak vs night test",
    )
    assert saved_gtfs["feed_id"] == "tf_gtfs_001"
    assert saved_gtfs["source_format"] == "gtfs_zip"
    assert saved_gtfs["has_exact_schedule"] is True
    assert saved_gtfs["stop_count"] == 7
    assert saved_gtfs["rail_stop_count"] == 5

    # Duplicate feed_id -> StoreError("DUPLICATE_TRANSIT_FEED_ID", 409)
    with pytest.raises(StoreError) as exc_dup:
        store.save_feed(
            network=_make_json_transit_network(),
            feed_id="tf_gtfs_001",
        )
    assert exc_dup.value.code == "DUPLICATE_TRANSIT_FEED_ID"
    assert exc_dup.value.status_code == 409

    saved_json = store.save_feed(
        network=_make_json_transit_network(),
        feed_id="tf_json_002",
        title="JSON 线网发车间隔",
    )
    assert saved_json["source_format"] == "json_schedule"
    assert saved_json["stop_count"] == 5

    # 5) 0-byte SHA-256 immutability on reads with populated DB
    sha_after_save = sha256(db_file.read_bytes()).hexdigest()
    listed = store.list_feeds(limit=10)
    assert len(listed) == 2
    fetched = store.get_feed("tf_gtfs_001")
    assert fetched is not None
    assert fetched["feed_digest"] == saved_gtfs["feed_digest"]
    assert fetched["network"]["summary"]["rail_stop_count"] == 5
    latest = store.get_latest_feed()
    assert latest is not None
    assert latest["feed_id"] in {"tf_gtfs_001", "tf_json_002"}
    assert sha256(db_file.read_bytes()).hexdigest() == sha_after_save

    # 6) Malformed JSON row tolerance via _safe_json_dict
    con_corrupt = duckdb.connect(str(db_file), config=_DB_CONFIG)
    try:
        con_corrupt.execute(
            """
            INSERT INTO gtfs_transit_feeds(
                project_id, feed_id, title, source_format, has_exact_schedule,
                stop_count, rail_stop_count, line_count, network_json, summary_json,
                feed_digest, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                "proj_l6d_01",
                "tf_corrupt_json",
                "Malformed JSON Row",
                "json_schedule",
                False,
                0,
                0,
                0,
                "{not valid json",
                "[not a dict]",
                "deadbeef",
                None,
                "2020-01-01T00:00:00+00:00",
            ],
        )
    finally:
        con_corrupt.close()

    corrupt_row = store.get_feed("tf_corrupt_json")
    assert corrupt_row is not None
    assert corrupt_row["network"] == {}
    assert corrupt_row["summary"] == {}
    listed_all = store.list_feeds(limit=10)
    assert len(listed_all) == 3

    # 7) Sibling workspace.duckdb remains 0-byte unchanged
    assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before


# ── 6. Transfer Penalties, JSON departures_hhmm, Road Barrier & Nested ZIP ──


def test_transfer_penalties_rail_to_rail_vs_rail_to_bus_and_no_chained_walk_hops():
    """Verify exact 4.0 min rail-to-rail vs 6.0 min rail-to-bus transfer penalties,
    and ensure walking transfers cannot chain beyond max_walk_access_m without riding transit."""
    net = {
        "stops": [
            {"stop_id": "A0", "lon": _lonlat_at(0, 0)[0], "lat": _lonlat_at(0, 0)[1]},
            {"stop_id": "A1", "lon": _lonlat_at(1000, 0)[0], "lat": _lonlat_at(1000, 0)[1]},
            {"stop_id": "R2_END", "lon": _lonlat_at(1000, 1200)[0], "lat": _lonlat_at(1000, 1200)[1]},
            {"stop_id": "B2_END", "lon": _lonlat_at(1000, -1200)[0], "lat": _lonlat_at(1000, -1200)[1]},
            # Two nearby orphan stops 500m apart east of A1 to verify no chained walk hops:
            # A1(1000,0) -> W1(1500,0) [detour 625m <= 800m OK], W1 -> W2(2000,0) [total 1250m > 800m FORBIDDEN!]
            {"stop_id": "W1", "lon": _lonlat_at(1500, 0)[0], "lat": _lonlat_at(1500, 0)[1], "mode": "bus"},
            {"stop_id": "W2", "lon": _lonlat_at(2000, 0)[0], "lat": _lonlat_at(2000, 0)[1], "mode": "bus"},
        ],
        "lines": [
            {
                "line_id": "RAIL_1",
                "mode": "rail",
                "stop_sequence": ["A0", "A1"],
                "segment_minutes": [4.0],
                "peak_headway_min": 4.0,
                "offpeak_headway_min": 10.0,
            },
            {
                "line_id": "RAIL_2",
                "mode": "rail",
                "stop_sequence": ["A1", "R2_END"],
                "segment_minutes": [5.0],
                "peak_headway_min": 4.0,
                "offpeak_headway_min": 10.0,
            },
            {
                "line_id": "BUS_2",
                "mode": "bus",
                "stop_sequence": ["A1", "B2_END"],
                "segment_minutes": [5.0],
                "peak_headway_min": 4.0,
                "offpeak_headway_min": 10.0,
            },
        ],
    }

    res = solve_multimodal_transit_isochrone(
        transit_network=net,
        origins=[_point_wgs84(0.0, 0.0)],  # directly at A0 (0 walk)
        departure_time_hhmm="08:00",
    )
    assert res["status"] == "ok"
    times = {s["stop_id"]: s["reachable_min"] for s in res["reachable_stops"]}

    # A0 -> A1 on RAIL_1: 0.5*4 (wait=2) + 4 (ride) = 6.0 min
    assert times["A1"] == pytest.approx(6.0, abs=0.05)
    # A1 -> R2_END on RAIL_2 (rail->rail): 6.0 + 4.0 (penalty) + 2.0 (wait) + 5.0 (ride) = 17.0 min
    assert times["R2_END"] == pytest.approx(17.0, abs=0.05)
    # A1 -> B2_END on BUS_2 (rail->bus): 6.0 + 6.0 (penalty) + 2.0 (wait) + 5.0 (ride) = 19.0 min
    assert times["B2_END"] == pytest.approx(19.0, abs=0.05)
    assert times["B2_END"] - times["R2_END"] == pytest.approx(2.0, abs=0.05)

    # Single walk hop A1 -> W1 (625m = 8.33 min) is reachable (~14.33 min),
    # but chaining W1 -> W2 without boarding transit MUST NOT happen!
    assert "W1" in times
    assert "W2" not in times


def test_json_departures_hhmm_and_road_river_barrier_800m_coverage():
    """JSON `departures_hhmm` triggers exact schedule Dijkstra, and a detoured river bridge road
    distinguishes `road_network_800m` from `euclidean_800m` accurately."""
    net = {
        "stops": [
            {"stop_id": "M0", "lon": _lonlat_at(0, 0)[0], "lat": _lonlat_at(0, 0)[1]},
            {"stop_id": "M1", "lon": _lonlat_at(1500, 0)[0], "lat": _lonlat_at(1500, 0)[1]},
            {"stop_id": "M2", "lon": _lonlat_at(3000, 0)[0], "lat": _lonlat_at(3000, 0)[1]},
        ],
        "lines": [
            {
                "line_id": "METRO_EXACT",
                "mode": "rail",
                "stop_sequence": ["M0", "M1", "M2"],
                "segment_minutes": [4.0, 4.0],
                "departures_hhmm": ["08:00", "08:05", "08:10", "08:15", "21:00", "21:25"],
            }
        ],
    }

    # Parcel P_BRIDGE is only 350m north of M0 straight-line (Euclidean <= 800m!),
    # but the only bridge is at x=-500m so walking road path is 500 + 350 + 500 = 1350m (> 800m!).
    roads = [
        _line_wgs84([(-500, 0), (3000, 0)]),
        _line_wgs84([(-500, 0), (-500, 350), (0, 350)]),
    ]
    parcels = [
        {"id": "P_BRIDGE", "geometry": _rect_wgs84(-40, 310, 40, 390), "pop_total": 500},
    ]

    res_road = solve_multimodal_transit_isochrone(
        transit_network=net,
        origins=[_point_wgs84(-150.0, 0.0)],  # 150m along road -> 2.0 min walk -> arrives 08:02 -> catches 08:05
        parcels=parcels,
        roads=roads,
        departure_time_hhmm="08:00",
        max_walk_access_m=500.0,  # intentionally != 800m to test independent 800m rail radius!
    )
    res_euclid = solve_multimodal_transit_isochrone(
        transit_network=net,
        origins=[_point_wgs84(-150.0, 0.0)],
        parcels=parcels,
        roads=None,
        departure_time_hhmm="08:00",
        max_walk_access_m=500.0,
    )

    assert res_road["schedule_mode"] == "exact_schedule"
    assert res_road["network_mode"] == "road_graph"
    assert res_road["rail_800m_method"] == "road_network_800m"
    assert res_road["rail_800m_population_or_plot_coverage_pct"] == 0.0
    assert res_road["peak_vs_offpeak_reach_ratio"] < 1.0

    assert res_euclid["network_mode"] == "detour_fallback"
    assert res_euclid["rail_800m_method"] == "euclidean_800m"
    assert res_euclid["rail_800m_population_or_plot_coverage_pct"] == 100.0


def test_gtfs_nested_safe_subfolder_and_latest_feed_deterministic_order(tmp_path):
    """GTFS ZIP inside a safe nested folder parses cleanly; same-second saves order deterministically."""
    s0 = _lonlat_at(0, 0)
    s1 = _lonlat_at(1000, 0)
    nested_zip = _build_gtfs_zip({
        "gtfs_city/stops.txt": f"stop_id,stop_name,stop_lat,stop_lon\nS0,West,{s0[1]:.7f},{s0[0]:.7f}\nS1,East,{s1[1]:.7f},{s1[0]:.7f}\n",
        "gtfs_city/routes.txt": "route_id,route_type\nR1,0\n",
        "gtfs_city/trips.txt": "route_id,trip_id\nR1,T1\n",
        "gtfs_city/stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\nT1,08:00:00,08:00:00,S0,1\nT1,08:05:00,08:05:00,S1,2\n",
        "__MACOSX/._stops.txt": "ignored-mac-metadata",
    })
    parsed = parse_gtfs_zip_bytes(nested_zip)
    assert parsed["summary"]["rail_stop_count"] == 2
    assert parsed["has_exact_schedule"] is True

    store = TransitFeedStore(tmp_path / "proj_order", "proj_order")
    store.save_feed(network=parsed, feed_id="tf_zzz_first")
    store.save_feed(network=parsed, feed_id="tf_aaa_second")
    latest = store.get_latest_feed()
    assert latest is not None
    assert latest["feed_id"] == "tf_aaa_second"

