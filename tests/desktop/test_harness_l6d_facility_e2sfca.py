"""TDD unit tests for L6-D Age-Structured Gaussian E2SFCA Public Facility Supply-Demand Engine
and Read-Only HealthCheckAssessmentStore."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import duckdb
from pyproj import Transformer
import pytest
from shapely.geometry import LineString, Point, Polygon, mapping
from shapely.ops import transform

from desktop.backend.harness_health.facility_capacity import (
    DEFAULT_DETOUR_FACTOR,
    DEFAULT_ELDERLY_BEDS_PER_1000_SENIORS,
    DEFAULT_OVERLOAD_THRESHOLD,
    DEFAULT_SNAP_TOLERANCE_M,
    FACILITY_E2SFCA_REV,
    HealthCheckAssessmentStore,
    gaussian_decay_weight,
    solve_facility_supply_demand_e2sfca,
)
from desktop.backend.harness_sp1.store import StoreError

# Deterministic UTM 50N (Beijing) -> WGS84 converter for exact metric test geometries
_UTM_TO_WGS = Transformer.from_crs("EPSG:32650", "EPSG:4326", always_xy=True).transform
_ORIGIN_X = 445000.0
_ORIGIN_Y = 4420000.0


def _pt_wgs(x: float, y: float) -> dict:
    return mapping(transform(_UTM_TO_WGS, Point(_ORIGIN_X + x, _ORIGIN_Y + y)))


def _rect_wgs(x0: float, y0: float, x1: float, y1: float) -> dict:
    poly_m = Polygon([
        (_ORIGIN_X + x0, _ORIGIN_Y + y0),
        (_ORIGIN_X + x1, _ORIGIN_Y + y0),
        (_ORIGIN_X + x1, _ORIGIN_Y + y1),
        (_ORIGIN_X + x0, _ORIGIN_Y + y1),
        (_ORIGIN_X + x0, _ORIGIN_Y + y0),
    ])
    return mapping(transform(_UTM_TO_WGS, poly_m))


def _line_wgs(pts: list[tuple[float, float]]) -> dict:
    line_m = LineString([(_ORIGIN_X + x, _ORIGIN_Y + y) for x, y in pts])
    return mapping(transform(_UTM_TO_WGS, line_m))


def _file_sha256(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def test_gaussian_decay_kernel_properties():
    """Gaussian E2SFCA kernel equals 1.0 at d=0, 0.0 at d>=d0, and decays smoothly in (0, d0)."""
    assert gaussian_decay_weight(0.0, 500.0) == pytest.approx(1.0, abs=1e-12)
    assert gaussian_decay_weight(500.0, 500.0) == pytest.approx(0.0, abs=1e-12)
    assert gaussian_decay_weight(650.0, 500.0) == 0.0
    w200 = gaussian_decay_weight(200.0, 500.0)
    w400 = gaussian_decay_weight(400.0, 500.0)
    assert 0.0 < w400 < w200 < 1.0
    assert w400 == pytest.approx(0.3040094, abs=1e-5)

    with pytest.raises(ValueError):
        gaussian_decay_weight(-1.0, 500.0)
    with pytest.raises(ValueError):
        gaussian_decay_weight(100.0, 0.0)
    with pytest.raises(ValueError):
        gaussian_decay_weight(float("nan"), 500.0)


def test_classic_overcrowded_reachable_kindergarten_blocked():
    """Classic E2SFCA showcase: 60-seat kindergarten serving 200 age-0-6 children at 400m
    (100% walking coverage!) is STILL flagged OVERLOADED & blocked with ratio=0.3 and shortfall=140."""
    # Zone centroid at (0, 0), kindergarten at (400, 0), connected by a straight 400m road.
    zone = {
        "zone_id": "parcel_res_01",
        "geometry": _rect_wgs(-25, -25, 25, 25),
        "pop_total": 2500,
        "age_0_6_pct": 8.0,  # 2500 * 8% = 200 children
    }
    kg = {
        "facility_id": "kg_01",
        "name": "阳光幼儿园",
        "category": "kindergarten",
        "geometry": _pt_wgs(400, 0),
        "seats": 60,
    }
    road = {"type": "Feature", "geometry": _line_wgs([(0, 0), (400, 0)]), "properties": {"id": "r1"}}

    res = solve_facility_supply_demand_e2sfca(
        [zone],
        [kg],
        roads=[road],
        analysis_crs="EPSG:32650",
    )

    assert res["operator_rev"] == FACILITY_E2SFCA_REV
    assert res["network_mode"] == "road_graph"
    assert res["status"] == "blocked"
    assert res["overall_status"] == "blocked"
    assert res["reason_code"] == "FACILITY_CAPACITY_OVERLOADED"
    assert res["overloaded_facility_ids"] == ["kg_01"]
    assert res["deficit_parcel_ids"] == ["parcel_res_01"]
    assert res["supply_demand_ratio"] == pytest.approx(0.3, abs=1e-4)
    assert res["additional_capacity_needed"] == 140

    cat = res["categories"]["kindergarten"]
    assert cat["status"] == "blocked"
    assert cat["d0_m"] == 500.0
    assert cat["capacity_unit"] == "seats"
    assert cat["walking_coverage_pct"] == pytest.approx(100.0, abs=1e-4)
    assert cat["total_target_population"] == pytest.approx(200.0, abs=1e-4)
    assert cat["total_supplied_capacity"] == pytest.approx(60.0, abs=1e-4)
    assert cat["supply_demand_ratio"] == pytest.approx(0.3, abs=1e-4)
    assert cat["overloaded_facility_ids"] == ["kg_01"]
    assert cat["deficit_parcel_ids"] == ["parcel_res_01"]
    assert cat["additional_capacity_needed"] == 140
    assert cat["facilities"][0]["load_ratio"] > DEFAULT_OVERLOAD_THRESHOLD
    assert cat["facilities"][0]["is_overloaded"] is True
    assert cat["zones"][0]["accessibility_score"] == pytest.approx(0.3, abs=1e-4)
    assert cat["zones"][0]["adequacy_ratio"] == pytest.approx(0.3, abs=1e-4)
    assert cat["zones"][0]["is_deficit"] is True

    # Verify overlay_geojson semantic layers and required properties
    layers = [f["properties"]["layer"] for f in res["overlay_geojson"]["features"]]
    assert "e2sfca_deficit" in layers
    assert "facility_overloaded" in layers
    assert "facility_adequate" not in layers

    deficit_feat = next(
        f for f in res["overlay_geojson"]["features"] if f["properties"]["layer"] == "e2sfca_deficit"
    )
    assert deficit_feat["properties"]["zone_id"] == "parcel_res_01"
    assert deficit_feat["properties"]["category"] == "kindergarten"
    assert deficit_feat["properties"]["accessibility_score"] == pytest.approx(0.3, abs=1e-4)
    assert deficit_feat["properties"]["adequacy_ratio"] == pytest.approx(0.3, abs=1e-4)
    assert deficit_feat["properties"]["shortfall_capacity"] == 140

    ov_feat = next(
        f for f in res["overlay_geojson"]["features"] if f["properties"]["layer"] == "facility_overloaded"
    )
    assert ov_feat["properties"]["facility_id"] == "kg_01"
    assert ov_feat["properties"]["category"] == "kindergarten"
    assert ov_feat["properties"]["load_ratio"] > DEFAULT_OVERLOAD_THRESHOLD
    assert ov_feat["properties"]["capacity_value"] == 60.0
    assert ov_feat["properties"]["effective_demand_capacity"] == pytest.approx(200.0, abs=1e-2)

    # Also verify detour_fallback (no roads) at 320m Euclidean -> 320 * 1.25 = 400m walking distance
    kg_detour = {
        "facility_id": "kg_01",
        "category": "kindergarten",
        "geometry": _pt_wgs(320, 0),
        "capacity_value": 60,
    }
    res_detour = solve_facility_supply_demand_e2sfca([zone], [kg_detour], analysis_crs="EPSG:32650")
    assert res_detour["network_mode"] == "detour_fallback"
    assert res_detour["detour_factor"] == DEFAULT_DETOUR_FACTOR
    assert res_detour["status"] == "blocked"
    assert res_detour["overloaded_facility_ids"] == ["kg_01"]
    assert res_detour["supply_demand_ratio"] == pytest.approx(0.3, abs=1e-4)
    assert res_detour["additional_capacity_needed"] == 140


def test_well_supplied_multi_category_kindergarten_elderly_park_ok():
    """Well-supplied kindergarten + elderly_care + park_green all pass with status='ok',
    and raising elderly_beds_per_1000_seniors triggers an exact shortfall."""
    zone = {
        "zone_id": "zone_healthy",
        "geometry": _rect_wgs(-20, -20, 20, 20),
        "pop_total": 1000,
        "age_0_6_pct": 8.0,        # 80 children -> 80 seats required
        "age_65_plus_pct": 20.0,   # 200 seniors -> 7 beds required @ 35/1000
    }
    facilities = [
        {
            "facility_id": "kg_ok",
            "category": "kindergarten",
            "geometry": _pt_wgs(200, 0),
            "seats": 100,
        },
        {
            "facility_id": "elder_ok",
            "category": "elderly_care",
            "geometry": _pt_wgs(0, 300),
            "beds": 8,  # 8 >= 200 * 0.035 = 7.0
        },
        {
            "facility_id": "park_ok",
            "category": "park_green",
            "geometry": _rect_wgs(150, 100, 250, 200),
            "area_m2": 9500.0,  # 9500 >= 1000 * 8.0 = 8000.0
        },
    ]

    res = solve_facility_supply_demand_e2sfca([zone], facilities, analysis_crs="EPSG:32650")
    assert res["status"] == "ok"
    assert res["overall_status"] == "ok"
    assert res["reason_code"] == "OK"
    assert res["overloaded_facility_ids"] == []
    assert res["deficit_parcel_ids"] == []
    assert res["additional_capacity_needed"] == 0
    assert set(res["evaluated_categories"]) == {"kindergarten", "elderly_care", "park_green"}
    assert res["categories"]["kindergarten"]["status"] == "ok"
    assert res["categories"]["elderly_care"]["status"] == "ok"
    assert res["categories"]["elderly_care"]["statutory_threshold"] == pytest.approx(
        DEFAULT_ELDERLY_BEDS_PER_1000_SENIORS / 1000.0
    )
    assert res["categories"]["park_green"]["status"] == "ok"
    assert res["categories"]["park_green"]["supply_demand_ratio"] == pytest.approx(9500.0 / 8000.0, abs=1e-4)

    layers = [f["properties"]["layer"] for f in res["overlay_geojson"]["features"]]
    assert layers.count("facility_adequate") == 3
    assert "facility_overloaded" not in layers
    assert "e2sfca_deficit" not in layers

    # Higher statutory standard: 50 beds / 1000 seniors -> 200 * 0.05 = 10 beds required > 8 supplied
    res_strict = solve_facility_supply_demand_e2sfca(
        [zone],
        facilities,
        elderly_beds_per_1000_seniors=50.0,
        analysis_crs="EPSG:32650",
    )
    assert res_strict["status"] == "blocked"
    assert res_strict["categories"]["elderly_care"]["status"] == "blocked"
    assert res_strict["categories"]["elderly_care"]["additional_capacity_needed"] == 2
    assert res_strict["categories"]["elderly_care"]["overloaded_facility_ids"] == ["elder_ok"]


def test_primary_middle_school_community_health_and_kindergarten_per_1000_mode():
    """Verify primary_school (6/9 split & direct age_7_12_pct), middle_school (3/9 split & direct
    age_13_15_pct), community_health (doctors vs area_m2), and kindergarten per_1000_pop mode."""
    # 1. Derived 6/9 & 3/9 from age_7_15_pct
    zone_derived = {
        "zone_id": "z_school",
        "geometry": _pt_wgs(0, 0),
        "pop_total": 3000,
        "age_7_15_pct": 9.0,  # 270 total: 180 primary (6/9), 90 middle (3/9)
    }
    schools = [
        {"facility_id": "ps_1", "category": "primary_school", "geometry": _pt_wgs(400, 0), "seats": 180},
        {"facility_id": "ms_1", "category": "middle_school", "geometry": _pt_wgs(600, 0), "seats": 90},
    ]
    res_derived = solve_facility_supply_demand_e2sfca([zone_derived], schools, analysis_crs="EPSG:32650")
    assert res_derived["status"] == "ok"
    assert res_derived["categories"]["primary_school"]["d0_m"] == 800.0
    assert res_derived["categories"]["primary_school"]["total_target_population"] == pytest.approx(180.0)
    assert "6/9" in res_derived["categories"]["primary_school"]["cohort_formula"]
    assert res_derived["categories"]["middle_school"]["d0_m"] == 1200.0
    assert res_derived["categories"]["middle_school"]["total_target_population"] == pytest.approx(90.0)
    assert "3/9" in res_derived["categories"]["middle_school"]["cohort_formula"]

    # 2. Direct age_7_12_pct & age_13_15_pct override 6/9 & 3/9
    zone_direct = {
        "zone_id": "z_direct",
        "geometry": _pt_wgs(0, 0),
        "pop_total": 1000,
        "age_7_12_pct": 10.0,  # 100 pupils
        "age_13_15_pct": 5.0,  # 50 pupils
    }
    schools_small = [
        {"facility_id": "ps_2", "category": "primary_school", "geometry": _pt_wgs(300, 0), "seats": 100},
        {"facility_id": "ms_2", "category": "middle_school", "geometry": _pt_wgs(500, 0), "seats": 50},
    ]
    res_direct = solve_facility_supply_demand_e2sfca([zone_direct], schools_small, analysis_crs="EPSG:32650")
    assert res_direct["status"] == "ok"
    assert res_direct["categories"]["primary_school"]["total_target_population"] == pytest.approx(100.0)
    assert "age_7_12_pct" in res_direct["categories"]["primary_school"]["cohort_formula"]
    assert res_direct["categories"]["middle_school"]["total_target_population"] == pytest.approx(50.0)
    assert "age_13_15_pct" in res_direct["categories"]["middle_school"]["cohort_formula"]

    # 3. community_health: doctors (0.001/cap) and area_m2 (0.06 m2/cap)
    z_health = {"zone_id": "z_h", "geometry": _pt_wgs(0, 0), "pop_total": 5000}
    res_doc = solve_facility_supply_demand_e2sfca(
        [z_health],
        [{"facility_id": "ch_doc", "category": "community_health", "geometry": _pt_wgs(300, 0), "doctors": 5}],
        analysis_crs="EPSG:32650",
    )
    assert res_doc["status"] == "ok"
    assert res_doc["categories"]["community_health"]["capacity_unit"] == "doctors"
    assert res_doc["categories"]["community_health"]["statutory_threshold"] == pytest.approx(0.001)

    res_area = solve_facility_supply_demand_e2sfca(
        [z_health],
        [{"facility_id": "ch_area", "category": "community_health", "geometry": _pt_wgs(300, 0), "area_m2": 300.0}],
        analysis_crs="EPSG:32650",
    )
    assert res_area["status"] == "ok"
    assert res_area["categories"]["community_health"]["capacity_unit"] == "area_m2"
    assert res_area["categories"]["community_health"]["statutory_threshold"] == pytest.approx(0.06)

    # Mixed units in community_health raise ValueError
    with pytest.raises(ValueError):
        solve_facility_supply_demand_e2sfca(
            [z_health],
            [
                {"facility_id": "ch_1", "category": "community_health", "geometry": _pt_wgs(200, 0), "doctors": 5},
                {"facility_id": "ch_2", "category": "community_health", "geometry": _pt_wgs(300, 0), "area_m2": 300.0},
            ],
            analysis_crs="EPSG:32650",
        )

    # 4. kindergarten benchmark_mode='per_1000_pop' works without age_0_6_pct (45 seats / 1000 pop)
    z_no_age = {"zone_id": "z_no_age", "geometry": _pt_wgs(0, 0), "pop_total": 2000}
    kg_90 = {"facility_id": "kg_90", "category": "kindergarten", "geometry": _pt_wgs(200, 0), "seats": 90}
    res_default = solve_facility_supply_demand_e2sfca([z_no_age], [kg_90], analysis_crs="EPSG:32650")
    assert res_default["status"] == "insufficient_data"
    assert "age_0_6_pct" in res_default["missing_inputs"]

    res_per1000 = solve_facility_supply_demand_e2sfca(
        [z_no_age],
        [kg_90],
        benchmark_mode="per_1000_pop",
        analysis_crs="EPSG:32650",
    )
    assert res_per1000["status"] == "ok"
    assert res_per1000["categories"]["kindergarten"]["statutory_threshold"] == pytest.approx(0.045)
    assert res_per1000["categories"]["kindergarten"]["total_required_capacity"] == pytest.approx(90.0)


def test_road_graph_network_detour_snap_tolerance_and_uncovered_pocket():
    """Road graph routes through real intersections (detecting barrier detour > d0 even when
    Euclidean*1.25 < d0), adds snap access distance within 200m, and reports uncovered-pocket shortfall."""
    # Zone at (0, 0), kindergarten at (350, 0):
    # - Without roads: Euclidean=350m, detour=437.5m < 500m => REACHABLE (ok with 100 seats for 80 kids)
    # - With U-shaped road going north 250m, east 350m, south 250m (total 850m > 500m) => UNREACHABLE!
    zone = {"zone_id": "z_west", "geometry": _pt_wgs(0, 0), "pop_total": 1000, "age_0_6_pct": 8.0}
    kg = {"facility_id": "kg_east", "category": "kindergarten", "geometry": _pt_wgs(350, 0), "seats": 100}

    res_fallback = solve_facility_supply_demand_e2sfca([zone], [kg], analysis_crs="EPSG:32650")
    assert res_fallback["network_mode"] == "detour_fallback"
    assert res_fallback["status"] == "ok"
    assert res_fallback["categories"]["kindergarten"]["walking_coverage_pct"] == pytest.approx(100.0)

    # Intersecting U-shaped road polylines (split at intersections via unary_union)
    roads_u = [
        _line_wgs([(0, -50), (0, 250)]),
        _line_wgs([(-50, 250), (400, 250)]),
        _line_wgs([(350, 250), (350, -50)]),
    ]
    res_road = solve_facility_supply_demand_e2sfca(
        [zone],
        [kg],
        roads=roads_u,
        snap_tolerance_m=DEFAULT_SNAP_TOLERANCE_M,
        analysis_crs="EPSG:32650",
    )
    assert res_road["network_mode"] == "road_graph"
    assert res_road["status"] == "blocked"
    assert res_road["reason_code"] == "FACILITY_ACCESSIBILITY_DEFICIT"
    assert res_road["deficit_parcel_ids"] == ["z_west"]
    cat_u = res_road["categories"]["kindergarten"]
    assert cat_u["walking_coverage_pct"] == pytest.approx(0.0)
    assert cat_u["zones"][0]["nearest_distance_m"] == pytest.approx(850.0, abs=1.0)
    assert cat_u["uncovered_pocket_shortfall_capacity"] == 80
    assert cat_u["additional_capacity_needed"] == 80

    # Snap access distance test: straight east-west road at y=100; zone at (0, 0) (snap=100m),
    # facility at (250, 0) (snap=100m) => total road walk = 100 + 250 + 100 = 450m < 500m (reachable!)
    road_offset = [_line_wgs([(-50, 100), (300, 100)])]
    kg_near = {"facility_id": "kg_near", "category": "kindergarten", "geometry": _pt_wgs(250, 0), "seats": 100}
    res_snap_ok = solve_facility_supply_demand_e2sfca(
        [zone], [kg_near], roads=road_offset, analysis_crs="EPSG:32650"
    )
    assert res_snap_ok["status"] == "ok"
    assert res_snap_ok["categories"]["kindergarten"]["zones"][0]["nearest_distance_m"] == pytest.approx(
        450.0, abs=1.0
    )

    # Beyond snap_tolerance_m (250m from road > 200m tolerance) => unreachable on road_graph
    road_far = [_line_wgs([(-50, 250), (300, 250)])]
    res_snap_far = solve_facility_supply_demand_e2sfca(
        [zone], [kg_near], roads=road_far, analysis_crs="EPSG:32650"
    )
    assert res_snap_far["status"] == "blocked"
    assert res_snap_far["categories"]["kindergarten"]["walking_coverage_pct"] == pytest.approx(0.0)

    # Uncovered pocket shortfall when another corner has huge surplus
    zone_surplus = {"zone_id": "z_north", "geometry": _pt_wgs(0, 0), "pop_total": 1000, "age_0_6_pct": 5.0}
    zone_isolated = {"zone_id": "z_south", "geometry": _pt_wgs(2000, 0), "pop_total": 1000, "age_0_6_pct": 10.0}
    kg_huge = {"facility_id": "kg_huge", "category": "kindergarten", "geometry": _pt_wgs(50, 0), "seats": 500}
    res_pocket = solve_facility_supply_demand_e2sfca(
        [zone_surplus, zone_isolated], [kg_huge], analysis_crs="EPSG:32650"
    )
    assert res_pocket["status"] == "blocked"
    assert res_pocket["deficit_parcel_ids"] == ["z_south"]
    assert res_pocket["categories"]["kindergarten"]["system_shortfall_capacity"] == 0
    assert res_pocket["categories"]["kindergarten"]["uncovered_pocket_shortfall_capacity"] == 100
    assert res_pocket["additional_capacity_needed"] == 100


def test_c3_missing_data_honesty_and_partial_category_precedence():
    """Strict C3: missing zones/pop_total/facilities/capacity_value/age shares return
    insufficient_data (MISSING_DEMOGRAPHIC_OR_CAPACITY_DATA); overall precedence blocked > insufficient_data > ok."""
    # 1. Empty demand zones
    kg = {"facility_id": "kg_1", "category": "kindergarten", "geometry": _pt_wgs(0, 0), "seats": 100}
    res_no_zones = solve_facility_supply_demand_e2sfca([], [kg], analysis_crs="EPSG:32650")
    assert res_no_zones["status"] == "insufficient_data"
    assert res_no_zones["reason_code"] == "MISSING_DEMOGRAPHIC_OR_CAPACITY_DATA"
    assert "demand_zones" in res_no_zones["missing_inputs"]

    # 2. Missing pop_total
    z_no_pop = {"zone_id": "z1", "geometry": _pt_wgs(0, 0), "age_0_6_pct": 8.0}
    res_no_pop = solve_facility_supply_demand_e2sfca([z_no_pop], [kg], analysis_crs="EPSG:32650")
    assert res_no_pop["status"] == "insufficient_data"
    assert res_no_pop["reason_code"] == "MISSING_DEMOGRAPHIC_OR_CAPACITY_DATA"
    assert "pop_total" in res_no_pop["missing_inputs"]

    # 3. Empty facilities
    z_ok = {"zone_id": "z1", "geometry": _pt_wgs(0, 0), "pop_total": 1000, "age_0_6_pct": 8.0}
    res_no_fac = solve_facility_supply_demand_e2sfca([z_ok], [], analysis_crs="EPSG:32650")
    assert res_no_fac["status"] == "insufficient_data"
    assert res_no_fac["reason_code"] == "MISSING_DEMOGRAPHIC_OR_CAPACITY_DATA"
    assert "facilities" in res_no_fac["missing_inputs"]

    # 4. Missing capacity_value on facility
    kg_no_cap = {"facility_id": "kg_missing", "category": "kindergarten", "geometry": _pt_wgs(100, 0)}
    res_no_cap = solve_facility_supply_demand_e2sfca([z_ok], [kg_no_cap], analysis_crs="EPSG:32650")
    assert res_no_cap["status"] == "insufficient_data"
    assert res_no_cap["reason_code"] == "MISSING_DEMOGRAPHIC_OR_CAPACITY_DATA"
    assert "kindergarten.capacity_value" in res_no_cap["missing_inputs"]

    # 5. Partial categories: valid kindergarten (ok) + elderly_care missing age_65_plus_pct => insufficient_data
    elder = {"facility_id": "ec_1", "category": "elderly_care", "geometry": _pt_wgs(100, 0), "beds": 30}
    res_partial_insuff = solve_facility_supply_demand_e2sfca(
        [z_ok], [kg, elder], analysis_crs="EPSG:32650"
    )
    assert res_partial_insuff["categories"]["kindergarten"]["status"] == "ok"
    assert res_partial_insuff["categories"]["elderly_care"]["status"] == "insufficient_data"
    assert "age_65_plus_pct" in res_partial_insuff["categories"]["elderly_care"]["missing_inputs"]
    assert res_partial_insuff["status"] == "insufficient_data"
    assert res_partial_insuff["reason_code"] == "MISSING_DEMOGRAPHIC_OR_CAPACITY_DATA"

    # 6. Precedence: blocked kindergarten + insufficient_data elderly_care => overall blocked
    kg_overloaded = {"facility_id": "kg_ov", "category": "kindergarten", "geometry": _pt_wgs(100, 0), "seats": 20}
    res_partial_blocked = solve_facility_supply_demand_e2sfca(
        [z_ok], [kg_overloaded, elder], analysis_crs="EPSG:32650"
    )
    assert res_partial_blocked["categories"]["kindergarten"]["status"] == "blocked"
    assert res_partial_blocked["categories"]["elderly_care"]["status"] == "insufficient_data"
    assert res_partial_blocked["status"] == "blocked"
    assert res_partial_blocked["reason_code"] == "FACILITY_CAPACITY_OVERLOADED"


def test_geojson_feature_properties_precedence_and_invalid_input_rejection():
    """GeoJSON Feature properties are read with top-level precedence; invalid/NaN/negative inputs raise ValueError."""
    # Top-level pop_total=2000 overrides properties pop_total=99999; age_0_6_pct read from properties.
    # Top-level seats=200 overrides properties seats=10.
    zones_fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "zone_id": "z_top_win",
                "pop_total": 2000,
                "geometry": _rect_wgs(-20, -20, 20, 20),
                "properties": {
                    "zone_id": "z_prop_lose",
                    "pop_total": 99999,
                    "age_0_6_pct": 10.0,  # 2000 * 10% = 200 children
                },
            }
        ],
    }
    facs_fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "facility_id": "kg_top_win",
                "seats": 200,
                "geometry": _pt_wgs(150, 0),
                "properties": {
                    "facility_id": "kg_prop_lose",
                    "category": "kindergarten",
                    "seats": 10,
                },
            }
        ],
    }
    roads_fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": _line_wgs([(0, 0), (150, 0)]), "properties": {}}
        ],
    }

    res = solve_facility_supply_demand_e2sfca(zones_fc, facs_fc, roads=roads_fc, analysis_crs="EPSG:32650")
    assert res["status"] == "ok"
    assert res["network_mode"] == "road_graph"
    assert res["categories"]["kindergarten"]["zones"][0]["zone_id"] == "z_top_win"
    assert res["categories"]["kindergarten"]["facilities"][0]["facility_id"] == "kg_top_win"
    assert res["categories"]["kindergarten"]["total_target_population"] == pytest.approx(200.0)
    assert res["categories"]["kindergarten"]["total_supplied_capacity"] == pytest.approx(200.0)

    valid_zone = {"zone_id": "z1", "geometry": _pt_wgs(0, 0), "pop_total": 1000, "age_0_6_pct": 8.0}
    valid_kg = {"facility_id": "kg1", "category": "kindergarten", "geometry": _pt_wgs(100, 0), "seats": 100}

    # Negative / NaN / Inf / bool / out-of-range inputs must raise ValueError
    bad_cases = [
        ([{"zone_id": "z1", "geometry": _pt_wgs(0, 0), "pop_total": -10, "age_0_6_pct": 8.0}], [valid_kg], {}),
        ([{"zone_id": "z1", "geometry": _pt_wgs(0, 0), "pop_total": float("nan"), "age_0_6_pct": 8.0}], [valid_kg], {}),
        ([{"zone_id": "z1", "geometry": _pt_wgs(0, 0), "pop_total": True, "age_0_6_pct": 8.0}], [valid_kg], {}),
        ([{"zone_id": "z1", "geometry": _pt_wgs(0, 0), "pop_total": 1000, "age_0_6_pct": 120.0}], [valid_kg], {}),
        ([{"zone_id": "z1", "geometry": _pt_wgs(0, 0), "pop_total": 1000, "age_0_6_pct": -1.0}], [valid_kg], {}),
        ([valid_zone], [{"facility_id": "k", "category": "kindergarten", "geometry": _pt_wgs(0, 0), "seats": -5}], {}),
        ([valid_zone], [{"facility_id": "k", "category": "kindergarten", "geometry": _pt_wgs(0, 0), "seats": float("inf")}], {}),
        ([valid_zone], [{"facility_id": "k", "category": "spaceship_port", "geometry": _pt_wgs(0, 0), "seats": 10}], {}),
        ([{"zone_id": "z1", "geometry": {"type": "Point", "coordinates": [float("nan"), 39.9]}, "pop_total": 1000}], [valid_kg], {}),
        ([valid_zone], [valid_kg], {"benchmark_mode": "made_up_mode"}),
        ([valid_zone], [valid_kg], {"detour_factor": 0.5}),
        ([valid_zone], [valid_kg], {"overload_threshold": -1.0}),
        ([valid_zone], [valid_kg], {"elderly_beds_per_1000_seniors": 0.0}),
        ([valid_zone], [valid_kg], {"snap_tolerance_m": 0.0}),
        ([valid_zone], [valid_kg], {"analysis_crs": 12345}),
        ([valid_zone], [valid_kg], {"categories": []}),
        ([{"zone_id": "z1", "geometry": _pt_wgs(0, 0), "pop_total": 100, "age_0_6_pop": 150}], [valid_kg], {}),
    ]
    for z_arg, f_arg, kwargs in bad_cases:
        with pytest.raises(ValueError):
            solve_facility_supply_demand_e2sfca(z_arg, f_arg, **kwargs)


def test_multizone_conservation_direct_age_pop_and_zero_boundary_cases():
    """Verify multi-zone/multi-facility E2SFCA conservation (sum P_i*A_i == sum S_j),
    direct age_0_6_pop support, zero-capacity facility overload without NaN/Inf, and zero-demand zone."""
    # 1. Symmetric 2-zone, 2-facility E2SFCA conservation with direct age_0_6_pop
    zones = [
        {"zone_id": "z_a", "geometry": _pt_wgs(0, 0), "pop_total": 1200, "age_0_6_pop": 100},
        {"zone_id": "z_b", "geometry": _pt_wgs(200, 0), "pop_total": 1200, "age_0_6_pop": 100},
    ]
    facs = [
        {"facility_id": "kg_a", "category": "kindergarten", "geometry": _pt_wgs(0, 80), "seats": 100},
        {"facility_id": "kg_b", "category": "kindergarten", "geometry": _pt_wgs(200, 80), "seats": 100},
    ]
    res = solve_facility_supply_demand_e2sfca(zones, facs, analysis_crs="EPSG:32650")
    assert res["status"] == "ok"
    cat = res["categories"]["kindergarten"]
    total_weighted_access = sum(z["target_population"] * z["accessibility_score"] for z in cat["zones"])
    assert total_weighted_access == pytest.approx(200.0, abs=1e-2)
    assert cat["overloaded_facility_ids"] == []
    assert cat["deficit_parcel_ids"] == []

    # 2. Zero-capacity facility serving 100 children -> overloaded without ZeroDivisionError or Inf
    res_zero_cap = solve_facility_supply_demand_e2sfca(
        [zones[0]],
        [{"facility_id": "kg_closed", "category": "kindergarten", "geometry": _pt_wgs(50, 0), "seats": 0}],
        analysis_crs="EPSG:32650",
    )
    assert res_zero_cap["status"] == "blocked"
    assert res_zero_cap["overloaded_facility_ids"] == ["kg_closed"]
    assert res_zero_cap["categories"]["kindergarten"]["facilities"][0]["load_ratio"] is None
    assert res_zero_cap["additional_capacity_needed"] == 100

    # 3. Zero target cohort demand (age_0_6_pct == 0.0) -> status ok, supply_demand_ratio is None (no /0)
    res_zero_dem = solve_facility_supply_demand_e2sfca(
        [{"zone_id": "z_adult", "geometry": _pt_wgs(0, 0), "pop_total": 1000, "age_0_6_pct": 0.0}],
        [facs[0]],
        analysis_crs="EPSG:32650",
    )
    assert res_zero_dem["status"] == "ok"
    assert res_zero_dem["supply_demand_ratio"] is None
    assert res_zero_dem["additional_capacity_needed"] == 0


def test_health_check_assessment_store_crud_duplicate_corrupt_limit_and_ro_immutability(tmp_path: Path):
    """HealthCheckAssessmentStore persists strictly in harness-proposals.duckdb, handles duplicates (409),
    malformed JSON safely, strict limit validation (400), and guarantees 0-byte SHA-256 read immutability."""
    project_id = "proj_l6d_health"
    store = HealthCheckAssessmentStore(tmp_path, project_id)
    db_file = tmp_path / "harness-proposals.duckdb"
    ws_file = tmp_path / "workspace.duckdb"

    # 1. Reads before DB exists must return empty/None and NOT create any file
    assert store.list_assessments() == []
    assert store.get_assessment("hca_missing") is None
    assert store.get_latest_assessment() is None
    assert not db_file.exists()
    assert not ws_file.exists()

    # 2. Save E2SFCA assessment and consolidated scorecard
    zone = {"zone_id": "z1", "geometry": _pt_wgs(0, 0), "pop_total": 2500, "age_0_6_pct": 8.0}
    kg = {"facility_id": "kg_01", "category": "kindergarten", "geometry": _pt_wgs(300, 0), "seats": 60}
    e2_res = solve_facility_supply_demand_e2sfca([zone], [kg], analysis_crs="EPSG:32650")

    rec1 = store.save_assessment(
        assessment_id="hca_e2sfca_01",
        assessment_kind="facility_e2sfca",
        title="学前教育E2SFCA评估",
        request_payload={"categories": ["kindergarten"]},
        result=e2_res,
        project_version=3,
        note="基准现状体检",
    )
    assert rec1["assessment_id"] == "hca_e2sfca_01"
    assert rec1["assessment_kind"] == "facility_e2sfca"
    assert rec1["status"] == "blocked"
    assert db_file.exists()
    assert not ws_file.exists()

    scorecard_res = {
        "operator_rev": "l6d-health-scorecard.v1",
        "status": "blocked",
        "overall_status": "blocked",
        "reason_code": "FACILITY_CAPACITY_OVERLOADED",
        "dimensions": {"facility_e2sfca": {"status": "blocked", "supply_demand_ratio": 0.3}},
    }
    rec2 = store.save_assessment(
        assessment_id="hca_scorecard_01",
        assessment_kind="health_scorecard",
        title="2025年度城市体检综合评分卡",
        request_payload={"year": 2025},
        result=scorecard_res,
    )
    assert rec2["assessment_kind"] == "health_scorecard"

    # 3. Duplicate assessment_id raises StoreError(..., 409)
    with pytest.raises(StoreError) as exc_dup:
        store.save_assessment(
            assessment_id="hca_e2sfca_01",
            assessment_kind="facility_e2sfca",
            request_payload={},
            result=e2_res,
        )
    assert exc_dup.value.status_code == 409

    # Invalid assessment_kind rejected
    with pytest.raises(StoreError):
        store.save_assessment(
            assessment_kind="unknown_kind",
            request_payload={},
            result=e2_res,
        )

    # 4. Read-only immutability check: SHA-256 unchanged across get/list/get_latest
    before_sha = _file_sha256(db_file)

    got = store.get_assessment("hca_e2sfca_01")
    assert got is not None
    assert got["assessment_id"] == "hca_e2sfca_01"
    assert got["request"] == {"categories": ["kindergarten"]}
    assert got["result"]["supply_demand_ratio"] == pytest.approx(0.3, abs=1e-4)

    all_items = store.list_assessments(limit=10)
    assert len(all_items) == 2
    e2_only = store.list_assessments(assessment_kind="facility_e2sfca", limit=10)
    assert [r["assessment_id"] for r in e2_only] == ["hca_e2sfca_01"]

    latest_all = store.get_latest_assessment()
    assert latest_all is not None
    assert latest_all["assessment_id"] == "hca_scorecard_01"
    latest_e2 = store.get_latest_assessment(assessment_kind="facility_e2sfca")
    assert latest_e2 is not None
    assert latest_e2["assessment_id"] == "hca_e2sfca_01"

    assert _file_sha256(db_file) == before_sha

    # 5. Corrupt JSON in DuckDB safely decoded via _safe_json_dict without crashing
    con = duckdb.connect(str(db_file))
    try:
        con.execute(
            "UPDATE health_check_assessments SET result_json = '{corrupt', request_json = '[not-a-dict]' "
            "WHERE assessment_id = 'hca_e2sfca_01'"
        )
    finally:
        con.close()

    corrupt_sha = _file_sha256(db_file)
    got_corrupt = store.get_assessment("hca_e2sfca_01")
    assert got_corrupt is not None
    assert got_corrupt["result"] == {}
    assert got_corrupt["request"] == {}
    listed_after_corrupt = store.list_assessments(limit=10)
    assert len(listed_after_corrupt) == 2
    assert _file_sha256(db_file) == corrupt_sha

    # 6. Strict limit validation rejects non-integers / NaN / Inf / bool / <= 0 with 400
    for bad_limit in (float("nan"), float("inf"), "abc", 1.5, True, False, 0, -3, None):
        with pytest.raises(StoreError) as exc_lim:
            store.list_assessments(limit=bad_limit)  # type: ignore[arg-type]
        assert exc_lim.value.code == "INVALID_LIMIT"
        assert exc_lim.value.status_code == 400

    # 7. Project isolation inside shared folder & pre-existing DB without table stays 0-byte unchanged
    isolated_store = HealthCheckAssessmentStore(tmp_path, "proj_other_same_dir")
    iso_sha = _file_sha256(db_file)
    assert isolated_store.list_assessments() == []
    assert isolated_store.get_assessment("hca_e2sfca_01") is None
    assert isolated_store.get_latest_assessment() is None
    assert _file_sha256(db_file) == iso_sha

    other_dir = tmp_path / "other_proj"
    other_dir.mkdir()
    other_db = other_dir / "harness-proposals.duckdb"
    con2 = duckdb.connect(str(other_db))
    try:
        con2.execute("CREATE TABLE dummy_tbl (id INT)")
    finally:
        con2.close()
    other_sha = _file_sha256(other_db)
    other_store = HealthCheckAssessmentStore(other_dir, "proj_other")
    assert other_store.list_assessments() == []
    assert other_store.get_assessment("hca_any") is None
    assert other_store.get_latest_assessment() is None
    assert _file_sha256(other_db) == other_sha


def test_important1_capacity_alias_scoped_to_allowed_units_and_unit_conflict():
    """IMPORTANT-1: Unrelated GIS capacity fields (e.g. area_m2 on kindergarten, seats on park_green)
    must never crash or mask missing/valid allowed-unit fields; conflicting explicit unit raises ValueError."""
    zone = {"zone_id": "z1", "geometry": _pt_wgs(0, 0), "pop_total": 1000, "age_0_6_pct": 8.0}

    # (a) Real GIS kindergarten polygon carrying area_m2 (footprint area) but no seats -> C3 insufficient_data
    kg_gis_area_only = {
        "type": "Feature",
        "geometry": _rect_wgs(100, 0, 140, 40),
        "properties": {"facility_id": "kg_gis", "category": "kindergarten", "area_m2": 1600.0},
    }
    res_a = solve_facility_supply_demand_e2sfca([zone], [kg_gis_area_only], analysis_crs="EPSG:32650")
    assert res_a["status"] == "insufficient_data"
    assert res_a["reason_code"] == "MISSING_DEMOGRAPHIC_OR_CAPACITY_DATA"
    assert "kindergarten.capacity_value" in res_a["missing_inputs"]

    # (b) Kindergarten GeoJSON Feature with top-level area_m2 and properties.seats=100 uses seats=100
    kg_feat_top_area = {
        "type": "Feature",
        "area_m2": 1600.0,
        "geometry": _rect_wgs(100, 0, 140, 40),
        "properties": {"facility_id": "kg_prop_seats", "category": "kindergarten", "seats": 100},
    }
    res_b = solve_facility_supply_demand_e2sfca([zone], [kg_feat_top_area], analysis_crs="EPSG:32650")
    assert res_b["status"] == "ok"
    assert res_b["categories"]["kindergarten"]["capacity_unit"] == "seats"
    assert res_b["categories"]["kindergarten"]["total_supplied_capacity"] == pytest.approx(100.0)

    # (c) park_green carrying both seats=20 and area_m2=10000.0 succeeds using area_m2=10000.0
    park_with_benches = {
        "facility_id": "park_bench",
        "category": "park_green",
        "geometry": _rect_wgs(100, 0, 200, 100),
        "seats": 20,
        "area_m2": 10000.0,
    }
    res_c = solve_facility_supply_demand_e2sfca([zone], [park_with_benches], analysis_crs="EPSG:32650")
    assert res_c["status"] == "ok"
    assert res_c["categories"]["park_green"]["capacity_unit"] == "area_m2"
    assert res_c["categories"]["park_green"]["total_supplied_capacity"] == pytest.approx(10000.0)

    # (d) Conflicting explicit unit="doctors" with area_m2 on community_health raises ValueError
    clinic_conflict = {
        "facility_id": "ch_conflict",
        "category": "community_health",
        "geometry": _pt_wgs(150, 0),
        "unit": "doctors",
        "area_m2": 300.0,
    }
    with pytest.raises(ValueError):
        solve_facility_supply_demand_e2sfca([zone], [clinic_conflict], analysis_crs="EPSG:32650")


def test_important2_save_assessment_validates_path_before_mkdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """IMPORTANT-2: save_assessment must validate _db_path before mkdir so invalid/relative paths
    raise ValueError without creating any stray directory on disk."""
    monkeypatch.chdir(tmp_path)
    rel_dir = Path("stray_rel_dir_must_not_exist")
    assert not rel_dir.exists()

    store = HealthCheckAssessmentStore(rel_dir, "proj_rel")
    with pytest.raises(ValueError):
        store.save_assessment(
            assessment_id="hca_rel_01",
            assessment_kind="facility_e2sfca",
            request_payload={},
            result={"status": "ok", "reason_code": "OK"},
        )
    assert not rel_dir.exists()


def test_important3_multicategory_reason_code_prioritizes_overload_deterministically():
    """IMPORTANT-3: Multi-category overall reason_code must return FACILITY_CAPACITY_OVERLOADED
    whenever any category is overloaded, even if an earlier category has FACILITY_ACCESSIBILITY_DEFICIT."""
    zone = {
        "zone_id": "z_multi",
        "geometry": _pt_wgs(0, 0),
        "pop_total": 2000,
        "age_0_6_pct": 8.0,      # 160 kids
        "age_65_plus_pct": 25.0,  # 500 seniors -> 17.5 beds required
    }
    # kindergarten is far away (2000m > 500m) -> FACILITY_ACCESSIBILITY_DEFICIT (not overloaded)
    # elderly_care is nearby (200m < 800m) with only 5 beds -> FACILITY_CAPACITY_OVERLOADED
    facs = [
        {"facility_id": "kg_far", "category": "kindergarten", "geometry": _pt_wgs(2000, 0), "seats": 200},
        {"facility_id": "ec_ov", "category": "elderly_care", "geometry": _pt_wgs(200, 0), "beds": 5},
    ]
    res = solve_facility_supply_demand_e2sfca([zone], facs, analysis_crs="EPSG:32650")
    assert res["categories"]["kindergarten"]["reason_code"] == "FACILITY_ACCESSIBILITY_DEFICIT"
    assert res["categories"]["elderly_care"]["reason_code"] == "FACILITY_CAPACITY_OVERLOADED"
    assert res["status"] == "blocked"
    assert res["overloaded_facility_ids"] == ["ec_ov"]
    assert res["reason_code"] == "FACILITY_CAPACITY_OVERLOADED"


def test_important4_reachable_zero_capacity_vs_exact_d0_boundary_consistency():
    """IMPORTANT-4: Reachable seats=0 facility reports 100% walking coverage & 0 uncovered_pocket shortfall;
    exact d == d0 boundary has mutually consistent within_catchment, walking_coverage_pct, and uncovered shortfall."""
    zone = {"zone_id": "z_bdy", "geometry": _pt_wgs(0, 0), "pop_total": 1000, "age_0_6_pct": 10.0}  # 100 children

    # (a) Reachable 50m seats=0 kindergarten -> within catchment (100% walk coverage), 0 uncovered pocket shortfall
    kg_zero = {"facility_id": "kg_zero", "category": "kindergarten", "geometry": _pt_wgs(50, 0), "seats": 0}
    res_zero = solve_facility_supply_demand_e2sfca([zone], [kg_zero], analysis_crs="EPSG:32650")
    cat_z = res_zero["categories"]["kindergarten"]
    assert cat_z["walking_coverage_pct"] == pytest.approx(100.0)
    assert cat_z["zones"][0]["within_catchment"] is True
    assert cat_z["uncovered_pocket_shortfall_capacity"] == 0
    assert cat_z["system_shortfall_capacity"] == 100
    assert cat_z["additional_capacity_needed"] == 100

    # (b) Exact d == d0 boundary (500.0m straight road, d0=500.0m, 1000 seats):
    # W(500, 500) == 0.0 -> strictly outside Gaussian catchment support, so within_catchment,
    # walking_coverage_pct, accessibility_score, and uncovered_pocket_shortfall_capacity are mutually consistent!
    kg_exact_d0 = {"facility_id": "kg_d0", "category": "kindergarten", "geometry": _pt_wgs(500, 0), "seats": 1000}
    road_500 = [_line_wgs([(0, 0), (500, 0)])]
    res_d0 = solve_facility_supply_demand_e2sfca(
        [zone], [kg_exact_d0], roads=road_500, analysis_crs="EPSG:32650"
    )
    cat_d0 = res_d0["categories"]["kindergarten"]
    assert cat_d0["zones"][0]["nearest_distance_m"] == pytest.approx(500.0, abs=0.05)
    assert cat_d0["zones"][0]["accessibility_score"] == pytest.approx(0.0)
    assert cat_d0["zones"][0]["within_catchment"] is False
    assert cat_d0["walking_coverage_pct"] == pytest.approx(0.0)
    assert cat_d0["uncovered_pocket_shortfall_capacity"] == 100
    assert cat_d0["system_shortfall_capacity"] == 0
    assert cat_d0["additional_capacity_needed"] == 100


def test_minor_1_2_3_unicode_limit_project_version_bounds_and_zero_pop_plot(tmp_path: Path):
    """MINOR-1: non-ASCII unicode digits like '²' rejected with StoreError(INVALID_LIMIT, 400).
    MINOR-2: negative or > INT64_MAX project_version rejected with StoreError(INVALID_PROJECT_VERSION, 400).
    MINOR-3: pop_total=0 commercial plot without age_*_pct does not force insufficient_data."""
    store = HealthCheckAssessmentStore(tmp_path, "proj_minor")

    # MINOR-1: Unicode superscript digit '²' & Arabic-Indic digit '٣'
    for bad_unicode_limit in ("²", "٣", "①"):
        with pytest.raises(StoreError) as exc_lim:
            store.list_assessments(limit=bad_unicode_limit)  # type: ignore[arg-type]
        assert exc_lim.value.code == "INVALID_LIMIT"
        assert exc_lim.value.status_code == 400

    # MINOR-2: project_version bounds [0, 2**63 - 1]
    for bad_pv in (-1, 2**63, -999999):
        with pytest.raises(StoreError) as exc_pv:
            store.save_assessment(
                assessment_id=f"hca_pv_{abs(bad_pv)}",
                assessment_kind="facility_e2sfca",
                request_payload={},
                result={"status": "ok", "reason_code": "OK"},
                project_version=bad_pv,
            )
        assert exc_pv.value.code == "INVALID_PROJECT_VERSION"
        assert exc_pv.value.status_code == 400

    # Boundary valid project_version=0 and 2**63 - 1 succeed
    rec_zero = store.save_assessment(
        assessment_id="hca_pv_zero",
        assessment_kind="facility_e2sfca",
        request_payload={},
        result={"status": "ok", "reason_code": "OK"},
        project_version=0,
    )
    assert rec_zero["assessment_id"] == "hca_pv_zero"
    rec_max = store.save_assessment(
        assessment_id="hca_pv_max",
        assessment_kind="facility_e2sfca",
        request_payload={},
        result={"status": "ok", "reason_code": "OK"},
        project_version=2**63 - 1,
    )
    assert rec_max["assessment_id"] == "hca_pv_max"

    # MINOR-3: Commercial plot with pop_total=0 and no age_*_pct alongside residential plot with age_0_6_pct
    zones_mixed = [
        {"zone_id": "z_res", "geometry": _pt_wgs(0, 0), "pop_total": 1000, "age_0_6_pct": 8.0},
        {"zone_id": "z_comm", "geometry": _pt_wgs(100, 0), "pop_total": 0},
    ]
    kg = {"facility_id": "kg_ok", "category": "kindergarten", "geometry": _pt_wgs(150, 0), "seats": 100}
    res_mixed = solve_facility_supply_demand_e2sfca(zones_mixed, [kg], analysis_crs="EPSG:32650")
    assert res_mixed["status"] == "ok"
    assert res_mixed["categories"]["kindergarten"]["total_target_population"] == pytest.approx(80.0)
    comm_rec = next(z for z in res_mixed["categories"]["kindergarten"]["zones"] if z["zone_id"] == "z_comm")
    assert comm_rec["target_population"] == 0.0
    assert comm_rec["is_deficit"] is False

    # Contradictory positive age_0_6_pop on pop_total=0 still raises ValueError
    with pytest.raises(ValueError):
        solve_facility_supply_demand_e2sfca(
            [{"zone_id": "z_bad", "geometry": _pt_wgs(0, 0), "pop_total": 0, "age_0_6_pop": 5}],
            [kg],
            analysis_crs="EPSG:32650",
        )

