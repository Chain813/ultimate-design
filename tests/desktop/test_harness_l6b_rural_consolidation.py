"""TDD engineering tests for L6-B Task 3: Comprehensive Rural Land Consolidation,
Flood/Geohazard Avoidance, Elastic Aging/Seasonal Facilities & Isolated DuckDB Store.

Covers:
  1. `analyze_farmland_consolidation`: before/after fragmentation metrics (patch_count,
     mean_patch_ha, largest_patch_ratio_pct, area-weighted perimeter-to-area compaction index),
     irrigation/tractor-road proximity coverage (<=250m; None/insufficient_data when absent),
     and quality-grade weighted requisition-compensation balance.
  2. `evaluate_homestead_reclamation`: hollow-village idle homestead polygons/areas,
     yield ratio [0.60, 0.95], transferable quota (`增减挂钩结余指标`), and rural industry
     point-supply (`点状供地`) overflow blocking.
  3. `check_rural_hazard_avoidance`: flood inundation, buffered geohazard, and >25° steep
     slope intersection (>0.1 m² -> blocked + red conflict GeoJSON polygons), plus C3
     strict missing-layer honesty (`MISSING_HAZARD_LAYERS`).
  4. `evaluate_elastic_rural_facilities`: missing/<=0 permanent population honesty,
     high-aging (>=20% 65+) clinic + canteen/daycare mandate, <=3.0 km township-sharing
     eligibility for primary school & cultural hall, and holiday-peak water/sewage/parking sizing.
  5. `solve_rural_consolidation` unified metric plane orchestration + `RuralConsolidationStore`
     roundtrip & strict 0-byte read-only immutability on `list_plans` / `get_plan`.
"""
from __future__ import annotations

from hashlib import sha256

import duckdb
import pytest
from shapely.geometry import Point, box

from desktop.backend.harness_planning import (
    RURAL_CONSOLIDATION_REV,
    RuralConsolidationStore,
    RuralVillagePlanStore,
    analyze_farmland_consolidation,
    check_rural_hazard_avoidance,
    evaluate_elastic_rural_facilities,
    evaluate_homestead_reclamation,
    solve_rural_consolidation,
    solve_rural_village_plan,
)
from desktop.backend.harness_r0 import spatial
from desktop.backend.harness_sp1.store import _DB_CONFIG

PID = "l6b_rural_site"
CD_LON, CD_LAT = 104.082, 30.669


def _rect_wgs84(lon0: float, lat0: float, x0: float, y0: float, x1: float, y1: float) -> dict:
    """Build a WGS-84 Polygon from local metric offsets (meters) around (lon0, lat0)."""
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin_m = plane.project(Point(lon0, lat0))
    rect_m = box(origin_m.x + x0, origin_m.y + y0, origin_m.x + x1, origin_m.y + y1)
    return plane.output(rect_m)


def _line_wgs84(lon0: float, lat0: float, pts_m: list[tuple[float, float]]) -> dict:
    """Build a WGS-84 LineString from local metric offsets (meters) around (lon0, lat0)."""
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin_m = plane.project(Point(lon0, lat0))
    coords = []
    for x, y in pts_m:
        out = plane.output(Point(origin_m.x + x, origin_m.y + y))
        coords.append([float(out["coordinates"][0]), float(out["coordinates"][1])])
    return {"type": "LineString", "coordinates": coords}


# ── 1. Farmland Consolidation & Quality-Graded Balance ──

def test_farmland_consolidation_contiguity_tractor_access_and_quality_balance_ok():
    # 4 fragmented 50m x 50m patches (2500 m2 each, total 10,000 m2 = 1.0 ha)
    existing = [
        {"id": "ef_1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 50, 50), "quality_grade_coeff": 1.0},
        {"id": "ef_2", "geometry": _rect_wgs84(CD_LON, CD_LAT, 60, 0, 110, 50), "quality_grade_coeff": 1.0},
        {"id": "ef_3", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 60, 50, 110), "quality_grade_coeff": 1.0},
        {"id": "ef_4", "geometry": _rect_wgs84(CD_LON, CD_LAT, 60, 60, 110, 110), "quality_grade_coeff": 1.0},
    ]
    # Consolidated into 1 contiguous 100m x 100m block (10,000 m2 = 1.0 ha)
    consolidated = [
        {"id": "cf_1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 100, 100), "quality_grade_coeff": 1.1},
    ]
    canal = _line_wgs84(CD_LON, CD_LAT, [(-10, 0), (-10, 100)])

    res = analyze_farmland_consolidation(
        existing_farmland_patches=existing,
        consolidated_farmland_patches=consolidated,
        agri_roads_or_canals=[canal],
        occupied_farmland_records=[{"area_m2": 1000.0, "quality_grade_coeff": 1.2}],
        supplemented_farmland_records=[{"area_m2": 1500.0, "quality_grade_coeff": 0.9}],
        tractor_access_radius_m=250.0,
    )

    assert res["status"] == "ok"
    assert res["reason_code"] == "OK"

    before = res["before"]
    after = res["after"]
    assert before["patch_count"] == 4
    assert before["mean_patch_ha"] == pytest.approx(0.25, rel=0.03)
    assert before["largest_patch_ratio_pct"] == pytest.approx(25.0, abs=1.0)
    assert before["compaction_index"] == pytest.approx(0.08, rel=0.03)

    assert after["patch_count"] == 1
    assert after["mean_patch_ha"] == pytest.approx(1.0, rel=0.03)
    assert after["largest_patch_ratio_pct"] == pytest.approx(100.0, abs=0.5)
    assert after["compaction_index"] == pytest.approx(0.04, rel=0.03)
    assert after["compaction_index"] < before["compaction_index"]

    delta = res["consolidation_delta"]
    assert delta["patch_count_delta"] == -3
    assert delta["mean_patch_ha_delta"] > 0.7
    assert delta["compaction_index_delta"] < -0.03
    assert delta["contiguity_improved"] is True

    ta = res["tractor_access"]
    assert ta["status"] == "ok"
    assert ta["coverage_ratio_pct"] == pytest.approx(100.0, abs=0.5)

    qb = res["quality_balance"]
    assert qb["status"] == "ok"
    assert qb["weighted_occupied_m2"] == pytest.approx(1200.0, abs=0.1)
    assert qb["weighted_supplemented_m2"] == pytest.approx(1350.0, abs=0.1)
    assert qb["weighted_net_balance_m2"] == pytest.approx(150.0, abs=0.1)

    # Partial tractor access when adding a second equal-area block 500m away (> 250m)
    partial_ta = analyze_farmland_consolidation(
        existing_farmland_patches=existing,
        consolidated_farmland_patches=[
            {"id": "cf_near", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 100, 100)},
            {"id": "cf_far", "geometry": _rect_wgs84(CD_LON, CD_LAT, 500, 0, 600, 100)},
        ],
        agri_roads_or_canals=[canal],
        occupied_farmland_records=[{"area_m2": 500.0, "quality_grade_coeff": 1.0}],
        supplemented_farmland_records=[{"area_m2": 500.0, "quality_grade_coeff": 1.0}],
        tractor_access_radius_m=250.0,
    )
    assert partial_ta["tractor_access"]["status"] == "ok"
    assert partial_ta["tractor_access"]["coverage_ratio_pct"] == pytest.approx(50.0, abs=2.0)


def test_farmland_consolidation_quality_grade_deficit_blocks():
    # Equal raw area (1000 vs 1000 m2), but replacing superior grade (1.2) with poor grade (0.7) -> deficit!
    res = analyze_farmland_consolidation(
        existing_farmland_patches=[{"id": "ef_1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 80, 80)}],
        consolidated_farmland_patches=[{"id": "cf_1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 80, 80)}],
        agri_roads_or_canals=[_line_wgs84(CD_LON, CD_LAT, [(-5, 0), (-5, 80)])],
        occupied_farmland_records=[{"area_m2": 1000.0, "quality_grade_coeff": 1.2}],
        supplemented_farmland_records=[{"area_m2": 1000.0, "quality_grade_coeff": 0.7}],
    )
    assert res["status"] == "blocked"
    assert res["reason_code"] == "FARMLAND_QUALITY_BALANCE_DEFICIT"
    assert res["quality_balance"]["status"] == "blocked"
    assert res["quality_balance"]["raw_net_balance_m2"] == pytest.approx(0.0, abs=0.1)
    assert res["quality_balance"]["weighted_net_balance_m2"] == pytest.approx(-500.0, abs=0.1)

    # Small weighted shortfall (0.003 m2 > 1e-6) must NOT be hidden by 2-decimal display rounding
    tiny_deficit = analyze_farmland_consolidation(
        existing_farmland_patches=[{"id": "ef_1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 50, 50)}],
        consolidated_farmland_patches=[{"id": "cf_1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 50, 50)}],
        agri_roads_or_canals=[_line_wgs84(CD_LON, CD_LAT, [(-5, 0), (-5, 50)])],
        occupied_farmland_records=[{"area_m2": 100.0, "quality_grade_coeff": 1.00004}],
        supplemented_farmland_records=[{"area_m2": 100.0, "quality_grade_coeff": 1.00001}],
    )
    assert tiny_deficit["status"] == "blocked"
    assert tiny_deficit["reason_code"] == "FARMLAND_QUALITY_BALANCE_DEFICIT"


def test_farmland_consolidation_missing_roads_or_balance_is_insufficient_data():
    # Missing agricultural roads/canals -> coverage must be None & insufficient_data (NEVER 0)
    res_no_road = analyze_farmland_consolidation(
        existing_farmland_patches=[{"id": "ef_1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 60, 60)}],
        consolidated_farmland_patches=[{"id": "cf_1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 60, 60)}],
        agri_roads_or_canals=None,
        occupied_farmland_records=[{"area_m2": 500.0, "quality_grade_coeff": 1.0}],
        supplemented_farmland_records=[{"area_m2": 600.0, "quality_grade_coeff": 1.0}],
    )
    assert res_no_road["tractor_access"]["status"] == "insufficient_data"
    assert res_no_road["tractor_access"]["coverage_ratio_pct"] is None
    assert "agri_roads_or_canals" in res_no_road["missing_inputs"]
    assert res_no_road["status"] == "insufficient_data"

    # Missing balance records -> quality_balance must be None & insufficient_data
    res_no_bal = analyze_farmland_consolidation(
        existing_farmland_patches=[{"id": "ef_1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 60, 60)}],
        consolidated_farmland_patches=[{"id": "cf_1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 60, 60)}],
        agri_roads_or_canals=[_line_wgs84(CD_LON, CD_LAT, [(-5, 0), (-5, 60)])],
        occupied_farmland_records=None,
        supplemented_farmland_records=None,
    )
    assert res_no_bal["quality_balance"]["status"] == "insufficient_data"
    assert res_no_bal["quality_balance"]["weighted_occupied_m2"] is None
    assert res_no_bal["quality_balance"]["weighted_supplemented_m2"] is None
    assert res_no_bal["status"] == "insufficient_data"


# ── 2. Hollow-Village Idle Homestead Reclamation & Point Supply Quota ──

def test_homestead_reclamation_yield_and_point_supply_ok_and_overflow():
    idle_homesteads = [
        {"id": "ih_poly", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 50, 40)},  # ~2000 m2
        {"id": "ih_area", "area_m2": 3000.0},
    ]

    # Compliant point-supply allocation: 3200 m2 <= 5000 * 0.80 = 4000 m2
    ok = evaluate_homestead_reclamation(
        idle_homesteads=idle_homesteads,
        reclamation_yield_ratio=0.80,
        point_supply_allocations=[
            {"id": "ps_1", "name": "乡村民宿点状供地", "area_m2": 2000.0},
            {
                "id": "ps_2",
                "name": "农产品冷链驿站",
                "area_m2": 1200.0,
                "geometry": _rect_wgs84(CD_LON, CD_LAT, 100, 0, 140, 30),
            },
        ],
    )
    assert ok["status"] == "ok"
    assert ok["reason_code"] == "OK"
    assert ok["total_idle_area_m2"] == pytest.approx(5000.0, rel=0.02)
    assert ok["reclaimed_farmland_m2"] == pytest.approx(4000.0, rel=0.02)
    assert ok["transferable_quota_m2"] == pytest.approx(4000.0, rel=0.02)
    assert ok["point_supply_total_m2"] == pytest.approx(3200.0, abs=0.1)
    assert ok["remaining_quota_m2"] == pytest.approx(800.0, rel=0.05)

    # Overflowing point-supply allocation: 4500 m2 > 4000 m2 -> blocked
    overflow = evaluate_homestead_reclamation(
        idle_homesteads=idle_homesteads,
        reclamation_yield_ratio=0.80,
        point_supply_allocations=[
            {"id": "ps_big", "name": "超额文旅综合体", "area_m2": 4500.0},
        ],
    )
    assert overflow["status"] == "blocked"
    assert overflow["reason_code"] == "POINT_SUPPLY_QUOTA_OVERFLOW"
    assert overflow["remaining_quota_m2"] < 0.0
    assert overflow["overflow_m2"] == pytest.approx(500.0, rel=0.05)


def test_homestead_reclamation_validates_yield_bounds_and_missing_idle_honesty():
    with pytest.raises(ValueError):
        evaluate_homestead_reclamation(idle_homesteads=[{"id": "ih1", "area_m2": 500.0}], reclamation_yield_ratio=0.55)
    with pytest.raises(ValueError):
        evaluate_homestead_reclamation(idle_homesteads=[{"id": "ih1", "area_m2": 500.0}], reclamation_yield_ratio=0.98)

    missing = evaluate_homestead_reclamation(
        idle_homesteads=None,
        reclamation_yield_ratio=0.80,
        point_supply_allocations=[{"id": "ps1", "name": "农旅驿站", "area_m2": 600.0}],
    )
    assert missing["status"] == "insufficient_data"
    assert missing["reason_code"] == "MISSING_IDLE_HOMESTEADS"
    assert "idle_homesteads" in missing["missing_inputs"]
    assert missing["total_idle_area_m2"] is None
    assert missing["transferable_quota_m2"] is None


# ── 3. Natural Hazard Redline Avoidance (C3 Strict Honesty) ──

def test_hazard_avoidance_all_missing_and_partial_missing_strict_c3():
    sites = [{"id": "site_1", "kind": "homestead", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 20, 20)}]

    # All 3 layers missing -> strictly insufficient_data (NEVER assumes hazard-free!)
    none_res = check_rural_hazard_avoidance(
        proposed_sites=sites,
        flood_inundation_zones=None,
        geohazard_zones=None,
        steep_slope_gt25_zones=None,
    )
    assert none_res["status"] == "insufficient_data"
    assert none_res["reason_code"] == "MISSING_HAZARD_LAYERS"
    assert set(none_res["missing_inputs"]) == {
        "flood_inundation_zones",
        "geohazard_zones",
        "steep_slope_gt25_zones",
    }

    # Empty lists must also be treated as absent layers, never hazard-free
    empty_res = check_rural_hazard_avoidance(
        proposed_sites=sites,
        flood_inundation_zones=[],
        geohazard_zones=[],
        steep_slope_gt25_zones=[],
    )
    assert empty_res["status"] == "insufficient_data"
    assert empty_res["reason_code"] == "MISSING_HAZARD_LAYERS"

    # Partial layers (only flood supplied & clear) -> reports absent layers honestly
    partial = check_rural_hazard_avoidance(
        proposed_sites=sites,
        flood_inundation_zones=[_rect_wgs84(CD_LON, CD_LAT, 300, 300, 400, 400)],
        geohazard_zones=None,
        steep_slope_gt25_zones=None,
    )
    assert partial["status"] == "insufficient_data"
    assert partial["checks"]["flood_inundation"]["status"] == "ok"
    assert partial["checks"]["geohazard"]["status"] == "insufficient_data"
    assert partial["checks"]["steep_slope_gt25"]["status"] == "insufficient_data"
    assert set(partial["missing_inputs"]) == {"geohazard_zones", "steep_slope_gt25_zones"}


def test_hazard_avoidance_blocks_flood_geohazard_buffer_and_steep_slope_with_red_polygons():
    site = [{"id": "site_hs1", "name": "新建宅基地1号", "kind": "homestead", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 20, 20)}]
    safe_flood = [_rect_wgs84(CD_LON, CD_LAT, -300, -300, -200, -200)]
    safe_geo = [_rect_wgs84(CD_LON, CD_LAT, 400, 400, 450, 450)]
    safe_steep = [_rect_wgs84(CD_LON, CD_LAT, -300, 300, -200, 400)]

    # 1. All 3 provided & clear -> ok
    ok = check_rural_hazard_avoidance(
        proposed_sites=site,
        flood_inundation_zones=safe_flood,
        geohazard_zones=safe_geo,
        geohazard_buffer_m=30.0,
        steep_slope_gt25_zones=safe_steep,
    )
    assert ok["status"] == "ok"
    assert ok["reason_code"] == "OK"
    assert ok["missing_inputs"] == []
    assert not [f for f in ok["overlay_geojson"]["features"] if f["properties"].get("layer") == "hazard_zone_intrusion"]

    # 2. Flood inundation intrusion (10m x 20m = 200 m2 overlap) -> blocked + red conflict polygon
    flood_hit = check_rural_hazard_avoidance(
        proposed_sites=site,
        flood_inundation_zones=[_rect_wgs84(CD_LON, CD_LAT, 10, 0, 50, 20)],
        geohazard_zones=safe_geo,
        geohazard_buffer_m=30.0,
        steep_slope_gt25_zones=safe_steep,
    )
    assert flood_hit["status"] == "blocked"
    assert flood_hit["reason_code"] == "HAZARD_ZONE_INTRUSION"
    assert flood_hit["checks"]["flood_inundation"]["status"] == "blocked"
    assert flood_hit["checks"]["flood_inundation"]["overlap_area_m2"] == pytest.approx(200.0, rel=0.05)
    red_feats = [
        f for f in flood_hit["overlay_geojson"]["features"]
        if f["properties"].get("layer") == "hazard_zone_intrusion"
    ]
    assert len(red_feats) >= 1
    assert red_feats[0]["geometry"]["type"] in ("Polygon", "MultiPolygon")

    # 3. Geohazard safety buffer intrusion: raw landslide zone is 15m away, within 30m buffer -> blocked!
    geo_buf_hit = check_rural_hazard_avoidance(
        proposed_sites=site,
        flood_inundation_zones=safe_flood,
        geohazard_zones=[_rect_wgs84(CD_LON, CD_LAT, 35, 0, 65, 20)],
        geohazard_buffer_m=30.0,
        steep_slope_gt25_zones=safe_steep,
    )
    assert geo_buf_hit["status"] == "blocked"
    assert geo_buf_hit["reason_code"] == "HAZARD_ZONE_INTRUSION"
    assert geo_buf_hit["checks"]["geohazard"]["status"] == "blocked"
    assert geo_buf_hit["checks"]["geohazard"]["overlap_area_m2"] > 100.0
    assert any(
        f["properties"].get("layer") == "hazard_zone_intrusion"
        for f in geo_buf_hit["overlay_geojson"]["features"]
    )

    # 4. Steep slope (>25°) intrusion -> blocked even when other layers absent
    steep_hit = check_rural_hazard_avoidance(
        proposed_sites=site,
        flood_inundation_zones=None,
        geohazard_zones=None,
        steep_slope_gt25_zones=[_rect_wgs84(CD_LON, CD_LAT, 0, 10, 20, 40)],
    )
    assert steep_hit["status"] == "blocked"
    assert steep_hit["reason_code"] == "HAZARD_ZONE_INTRUSION"
    assert steep_hit["checks"]["steep_slope_gt25"]["overlap_area_m2"] == pytest.approx(200.0, rel=0.05)
    assert set(steep_hit["missing_inputs"]) == {"flood_inundation_zones", "geohazard_zones"}

    # 5. Zero-buffer Point geohazard directly inside proposed site -> still blocked (never ignored!)
    pt_inside = _line_wgs84(CD_LON, CD_LAT, [(10, 10)])["coordinates"][0]
    zero_buf_pt = check_rural_hazard_avoidance(
        proposed_sites=site,
        flood_inundation_zones=safe_flood,
        geohazard_zones=[{"type": "Point", "coordinates": pt_inside}],
        geohazard_buffer_m=0.0,
        steep_slope_gt25_zones=safe_steep,
    )
    assert zero_buf_pt["status"] == "blocked"
    assert zero_buf_pt["reason_code"] == "HAZARD_ZONE_INTRUSION"
    assert zero_buf_pt["checks"]["geohazard"]["status"] == "blocked"


# ── 4. Aging & Seasonal-Migration Elastic Rural Facilities ──

def test_elastic_facilities_missing_or_nonpositive_population_is_insufficient_data():
    for bad_pop in (None, 0, -50):
        res = evaluate_elastic_rural_facilities(
            permanent_population=bad_pop,
            elderly_65_plus_pct=25.0,
            holiday_peak_population=1500,
            distance_to_township_km=2.0,
            provided_facilities={"clinic": True, "elderly_canteen": True},
        )
        assert res["status"] == "insufficient_data"
        assert "permanent_population" in res["missing_inputs"]
        assert res["design_peak_population"] is None
        assert res["seasonal_infrastructure"]["required_water_m3_day"] is None


def test_elastic_facilities_high_aging_township_sharing_and_holiday_peak_sizing():
    # High-aging (28% >= 20%), holiday peak 2.5x (2500 vs 1000), close to township (2.0 km <= 3.0 km)
    # 1. Missing elderly_canteen/daycare -> blocked AGING_FACILITY_DEFICIT
    aging_missing_canteen = evaluate_elastic_rural_facilities(
        permanent_population=1000,
        elderly_65_plus_pct=28.0,
        holiday_peak_population=2500,
        distance_to_township_km=2.0,
        provided_facilities={
            "clinic": True,
            "elderly_canteen": False,
            "daycare": False,
            "primary_school": False,
            "cultural_hall": False,
            "water_capacity_m3_day": 350.0,
            "sewage_capacity_m3_day": 280.0,
            "parking_spaces": 150,
        },
    )
    assert aging_missing_canteen["status"] == "blocked"
    assert aging_missing_canteen["reason_code"] == "AGING_FACILITY_DEFICIT"
    assert aging_missing_canteen["township_shared_eligible"] is True

    # 2. Missing clinic -> blocked AGING_FACILITY_DEFICIT
    aging_missing_clinic = evaluate_elastic_rural_facilities(
        permanent_population=1000,
        elderly_65_plus_pct=28.0,
        holiday_peak_population=2500,
        distance_to_township_km=2.0,
        provided_facilities={
            "clinic": False,
            "elderly_canteen": True,
            "water_capacity_m3_day": 350.0,
            "sewage_capacity_m3_day": 280.0,
            "parking_spaces": 150,
        },
    )
    assert aging_missing_clinic["status"] == "blocked"
    assert aging_missing_clinic["reason_code"] == "AGING_FACILITY_DEFICIT"

    # 3. Sized only for permanent pop (1000), insufficient for 2.5x holiday peak (2500) -> blocked!
    peak_shortfall = evaluate_elastic_rural_facilities(
        permanent_population=1000,
        elderly_65_plus_pct=28.0,
        holiday_peak_population=2500,
        distance_to_township_km=2.0,
        provided_facilities={
            "clinic": True,
            "elderly_canteen": True,
            "primary_school": False,
            "cultural_hall": False,
            "water_capacity_m3_day": 140.0,
            "sewage_capacity_m3_day": 110.0,
            "parking_spaces": 60,
        },
    )
    assert peak_shortfall["design_peak_population"] == 2500
    assert peak_shortfall["township_shared_eligible"] is True
    assert peak_shortfall["township_service_tier"]["status"] == "ok"
    assert peak_shortfall["aging_care"]["status"] == "ok"
    assert peak_shortfall["seasonal_infrastructure"]["status"] == "blocked"
    assert peak_shortfall["seasonal_infrastructure"]["required_water_m3_day"] > 140.0
    assert peak_shortfall["seasonal_infrastructure"]["required_sewage_m3_day"] > 110.0
    assert peak_shortfall["seasonal_infrastructure"]["required_parking_spaces"] > 60
    assert peak_shortfall["status"] == "blocked"

    # 4. Fully compliant elastic village (shares school & cultural hall with township <= 3km, sized for holiday peak)
    ok = evaluate_elastic_rural_facilities(
        permanent_population=1000,
        elderly_65_plus_pct=28.0,
        holiday_peak_population=2500,
        distance_to_township_km=2.0,
        provided_facilities={
            "clinic": True,
            "daycare": True,
            "primary_school": False,
            "cultural_hall": False,
            "water_capacity_m3_day": 320.0,
            "sewage_capacity_m3_day": 260.0,
            "parking_spaces": 130,
        },
    )
    assert ok["status"] == "ok"
    assert ok["reason_code"] == "OK"
    assert ok["township_shared_eligible"] is True
    assert ok["design_peak_population"] == 2500

    # 5. Remote village (> 3.0 km from township) without primary school or cultural hall -> blocked!
    remote_deficit = evaluate_elastic_rural_facilities(
        permanent_population=1000,
        elderly_65_plus_pct=28.0,
        holiday_peak_population=2500,
        distance_to_township_km=6.5,
        provided_facilities={
            "clinic": True,
            "elderly_canteen": True,
            "primary_school": False,
            "cultural_hall": False,
            "water_capacity_m3_day": 320.0,
            "sewage_capacity_m3_day": 260.0,
            "parking_spaces": 130,
        },
    )
    assert remote_deficit["township_shared_eligible"] is False
    assert remote_deficit["status"] == "blocked"
    assert remote_deficit["reason_code"] == "REMOTE_VILLAGE_SERVICE_DEFICIT"


# ── 5. Unified Orchestrator & Read-Only Immutable DuckDB Store ──

def _compliant_consolidation_kwargs() -> dict:
    return {
        "village_name": "川西全域整治示范村",
        "existing_farmland_patches": [
            {"id": "ef_1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 50, 50)},
            {"id": "ef_2", "geometry": _rect_wgs84(CD_LON, CD_LAT, 60, 0, 110, 50)},
        ],
        "consolidated_farmland_patches": [
            {"id": "cf_1", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 100, 50)},
        ],
        "agri_roads_or_canals": [_line_wgs84(CD_LON, CD_LAT, [(-5, 0), (-5, 50)])],
        "occupied_farmland_records": [{"area_m2": 800.0, "quality_grade_coeff": 1.0}],
        "supplemented_farmland_records": [{"area_m2": 900.0, "quality_grade_coeff": 1.0}],
        "idle_homesteads": [{"id": "ih_1", "area_m2": 2500.0}],
        "reclamation_yield_ratio": 0.80,
        "point_supply_allocations": [{"id": "ps_1", "name": "乡村工坊", "area_m2": 1500.0}],
        "proposed_sites": [
            {"id": "site_1", "kind": "homestead", "geometry": _rect_wgs84(CD_LON, CD_LAT, 150, 0, 170, 20)},
        ],
        "flood_inundation_zones": [_rect_wgs84(CD_LON, CD_LAT, -300, -300, -200, -200)],
        "geohazard_zones": [_rect_wgs84(CD_LON, CD_LAT, 500, 500, 550, 550)],
        "geohazard_buffer_m": 30.0,
        "steep_slope_gt25_zones": [_rect_wgs84(CD_LON, CD_LAT, -300, 300, -200, 400)],
        "permanent_population": 800,
        "elderly_65_plus_pct": 24.0,
        "holiday_peak_population": 2000,
        "distance_to_township_km": 2.2,
        "provided_facilities": {
            "clinic": True,
            "elderly_canteen": True,
            "primary_school": False,
            "cultural_hall": False,
            "water_capacity_m3_day": 260.0,
            "sewage_capacity_m3_day": 210.0,
            "parking_spaces": 110,
        },
    }


def test_solve_rural_consolidation_unified_plane_precedence_and_outputs():
    # 1. Compliant end-to-end run
    ok = solve_rural_consolidation(**_compliant_consolidation_kwargs())
    assert ok["operator_rev"] == RURAL_CONSOLIDATION_REV == "l6b-rural-consolidation.v1"
    assert ok["overall_status"] == "ok"
    assert ok["status"] == "ok"
    assert ok["reason_code"] == "OK"
    assert ok["analysis_crs"]
    assert ok["disclaimer"]
    assert ok["overlay_geojson"]["type"] == "FeatureCollection"
    assert len(ok["overlay_geojson"]["features"]) >= 4

    # 2. Precedence: blocked outranks insufficient_data
    mixed = _compliant_consolidation_kwargs()
    mixed["agri_roads_or_canals"] = None  # insufficient_data in farmland
    mixed["flood_inundation_zones"] = [_rect_wgs84(CD_LON, CD_LAT, 155, 0, 180, 20)]  # blocked in hazard!
    res_mixed = solve_rural_consolidation(**mixed)
    assert res_mixed["farmland_consolidation"]["status"] == "insufficient_data"
    assert res_mixed["hazard_avoidance"]["status"] == "blocked"
    assert res_mixed["overall_status"] == "blocked"
    assert res_mixed["status"] == "blocked"
    assert res_mixed["reason_code"] == "HAZARD_ZONE_INTRUSION"

    # 3. Precedence: insufficient_data outranks ok
    insuff = _compliant_consolidation_kwargs()
    insuff["flood_inundation_zones"] = None
    insuff["geohazard_zones"] = None
    insuff["steep_slope_gt25_zones"] = None
    res_insuff = solve_rural_consolidation(**insuff)
    assert res_insuff["overall_status"] == "insufficient_data"
    assert res_insuff["status"] == "insufficient_data"
    assert res_insuff["reason_code"] == "MISSING_HAZARD_LAYERS"


def test_rural_consolidation_store_roundtrip_and_readonly_zero_byte_immutability(tmp_path):
    store = RuralConsolidationStore(tmp_path, PID)
    proposals_db = tmp_path / "harness-proposals.duckdb"
    workspace_db = tmp_path / "workspace.duckdb"

    # 1. Reads on non-existent DB must return empty/None and MUST NOT create DB file
    assert store.list_plans() == []
    assert store.get_plan("rcp_missing001") is None
    assert not proposals_db.exists()
    assert not workspace_db.exists()

    # 2. Pre-existing harness-proposals.duckdb WITHOUT rural_consolidation_plans table:
    #    reads MUST NOT mutate a single byte (0-byte SHA-256 unchanged!)
    l4_store = RuralVillagePlanStore(tmp_path, PID)
    l4_res = solve_rural_village_plan(
        village_name="L4向后兼容村",
        village_category="jiju_tisheng",
        homesteads=[{"homestead_id": "h1", "household_id": "hh_1", "footprint_m2": 130.0, "floors": 2, "height_m": 7.5}],
        occupied_farmland_m2=100.0,
        supplemented_farmland_m2=120.0,
    )
    assert l4_res["status"] == "ok"
    l4_store.save_plan(request_payload={"village_name": "L4向后兼容村"}, result=l4_res)
    assert proposals_db.is_file()

    # Checkpoint before capturing raw file hash
    with duckdb.connect(str(proposals_db), config=_DB_CONFIG) as db:
        db.execute("CHECKPOINT")
    sha_before_reads = sha256(proposals_db.read_bytes()).hexdigest()

    assert store.list_plans() == []
    assert store.get_plan("rcp_missing001") is None
    assert sha256(proposals_db.read_bytes()).hexdigest() == sha_before_reads

    # 3. Save a consolidation plan and verify roundtrip + 0-byte read-only immutability on subsequent reads
    req = _compliant_consolidation_kwargs()
    solved = solve_rural_consolidation(**req)
    saved = store.save_plan(
        request_payload={"village_name": req["village_name"]},
        result=solved,
        boundary_revision="rev_l6b_1",
        project_version=3,
        note="L6-B 全域土地综合整治首版",
    )
    plan_id = saved["plan_id"]
    assert plan_id.startswith("rcp_")
    assert not workspace_db.exists()

    with duckdb.connect(str(proposals_db), config=_DB_CONFIG) as db:
        db.execute("CHECKPOINT")
    sha_after_save = sha256(proposals_db.read_bytes()).hexdigest()

    listed = store.list_plans(limit=10)
    assert len(listed) == 1
    assert listed[0]["plan_id"] == plan_id
    assert listed[0]["village_name"] == "川西全域整治示范村"
    assert listed[0]["status"] == "ok"
    assert listed[0]["operator_rev"] == RURAL_CONSOLIDATION_REV

    fetched = store.get_plan(plan_id)
    assert fetched is not None
    assert fetched["plan_id"] == plan_id
    assert fetched["result"]["overall_status"] == "ok"
    assert fetched["note"] == "L6-B 全域土地综合整治首版"
    assert fetched["boundary_revision"] == "rev_l6b_1"
    assert fetched["project_version"] == 3

    # Verify list_plans + get_plan were strictly read-only (0-byte SHA-256 unchanged)
    assert sha256(proposals_db.read_bytes()).hexdigest() == sha_after_save

    # Non-existent folder read must never create directories or DB files
    missing_dir = tmp_path / "never_created_project"
    missing_store = RuralConsolidationStore(missing_dir, PID)
    assert missing_store.list_plans() == []
    assert missing_store.get_plan("rcp_missing002") is None
    assert not missing_dir.exists()
