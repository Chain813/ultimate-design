"""TDD tests for L6-D Task 2: Zero-PII Diurnal Vitality Tidal Diagnostics
and Multi-Epoch Historical Urban Morphology Evolution.

Imports strictly from `desktop.backend.harness_health.vitality_tidal` and
`desktop.backend.harness_health.morphology_evolution`.
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Any

import duckdb
import pytest

from desktop.backend.harness_health.morphology_evolution import (
    MORPHOLOGY_EVOLUTION_REV,
    MorphologyEpochStore,
    solve_morphology_evolution,
)
from desktop.backend.harness_health.vitality_tidal import (
    VITALITY_TIDAL_REV,
    VitalityTidalStore,
    assert_no_pii_payload,
    solve_vitality_tidal_diagnostics,
)
from desktop.backend.harness_sp1.store import StoreError, _DB_CONFIG, _db_path, _init_tables


# ---------------------------------------------------------------------------
# Metric-to-WGS84 Local Helper (Anchored at Changchun: 125.3235 E, 43.8171 N)
# ---------------------------------------------------------------------------
_ORIGIN_LON = 125.3235
_ORIGIN_LAT = 43.8171
_M_PER_DEG_LAT = 111_132.0
_M_PER_DEG_LON = 111_320.0 * math.cos(math.radians(_ORIGIN_LAT))


def _xy_to_lonlat(x_m: float, y_m: float) -> list[float]:
    return [
        round(_ORIGIN_LON + x_m / _M_PER_DEG_LON, 7),
        round(_ORIGIN_LAT + y_m / _M_PER_DEG_LAT, 7),
    ]


def _rect_poly(x0: float, y0: float, x1: float, y1: float) -> dict[str, Any]:
    return {
        "type": "Polygon",
        "coordinates": [[
            _xy_to_lonlat(x0, y0),
            _xy_to_lonlat(x1, y0),
            _xy_to_lonlat(x1, y1),
            _xy_to_lonlat(x0, y1),
            _xy_to_lonlat(x0, y0),
        ]],
    }


def _line_geom(coords_xy: list[tuple[float, float]]) -> dict[str, Any]:
    return {
        "type": "LineString",
        "coordinates": [_xy_to_lonlat(x, y) for x, y in coords_xy],
    }


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ===========================================================================
# Part 1: Zero-PII Diurnal Vitality Tidal Diagnostics
# ===========================================================================
def test_vitality_rejects_pii_columns_recursively_and_allows_aggregate_ids() -> None:
    pii_payloads = [
        [{"zone_id": "z1", "period": "midday", "count": 100, "phone": "13800000000"}],
        [{"zone_id": "z1", "period": "midday", "count": 100, "imsi": "4600012345"}],
        [{"zone_id": "z1", "period": "midday", "count": 100, "device_id": "dev-99"}],
        [{"zone_id": "z1", "period": "midday", "count": 100, "MAC-Address": "aa:bb:cc"}],
        [{"zone_id": "z1", "period": "midday", "count": 100, "User ID": "u42"}],
        [{"zone_id": "z1", "period": "midday", "count": 100, "email": "a@b.com"}],
        [{"zone_id": "z1", "period": "midday", "count": 100, "realName": "Zhang"}],
        [
            {
                "type": "Feature",
                "geometry": _rect_poly(0, 0, 50, 50),
                "properties": {
                    "zone_id": "z1",
                    "period": "midday",
                    "count": 100,
                    "nested": {"id_card": "220101199001011234"},
                },
            }
        ],
    ]
    for bad in pii_payloads:
        with pytest.raises(ValueError, match="PII_COLUMN_FORBIDDEN"):
            assert_no_pii_payload(bad)
        with pytest.raises(ValueError, match="PII_COLUMN_FORBIDDEN"):
            solve_vitality_tidal_diagnostics(bad)

    # PII in metadata column list or zones must also be rejected even with 1 period
    with pytest.raises(ValueError, match="PII_COLUMN_FORBIDDEN"):
        solve_vitality_tidal_diagnostics(
            [{"zone_id": "z1", "period": "midday", "count": 100}],
            metadata={"columns": ["zone_id", "phone", "count"]},
        )
    with pytest.raises(ValueError, match="PII_COLUMN_FORBIDDEN"):
        solve_vitality_tidal_diagnostics(
            [{"zone_id": "z1", "period": "midday", "count": 100}],
            zones=[{"zone_id": "z1", "openid": "wx_123", "geometry": _rect_poly(0, 0, 50, 50)}],
        )

    # Legitimate aggregate keys must NEVER false-positive
    safe_records = [
        {
            "zone_id": "z_core",
            "grid_id": "g_01",
            "parcel_id": "p_01",
            "record_id": "r_01",
            "profile_id": "prof_01",
            "period": "midday",
            "count": 500,
        },
        {
            "zone_id": "z_core",
            "grid_id": "g_01",
            "parcel_id": "p_01",
            "record_id": "r_02",
            "profile_id": "prof_01",
            "period": "night",
            "count": 400,
        },
    ]
    assert_no_pii_payload(safe_records)
    res = solve_vitality_tidal_diagnostics(safe_records)
    assert res["status"] == "ok"


def test_vitality_classifies_hollow_cbd_balanced_dormitory_and_inactive() -> None:
    records = [
        # Zone 1: Hollow CBD (daytime=1000, night=120 -> retention=12.0%)
        {"zone_id": "cbd_core", "geometry": _rect_poly(0, 0, 100, 100), "period": "morning_peak", "count": 1000},
        {"zone_id": "cbd_core", "geometry": _rect_poly(0, 0, 100, 100), "period": "midday", "count": 1000},
        {"zone_id": "cbd_core", "geometry": _rect_poly(0, 0, 100, 100), "period": "evening_peak", "count": 1000},
        {"zone_id": "cbd_core", "geometry": _rect_poly(0, 0, 100, 100), "period": "night", "count": 120},
        # Zone 2: Balanced all-day mixed-use (high entropy >= 0.80 & night retention >= 45%)
        {
            "type": "Feature",
            "geometry": _rect_poly(120, 0, 220, 100),
            "properties": {"zone_id": "mixed_center", "period": "morning_peak", "count": 480},
        },
        {
            "type": "Feature",
            "geometry": _rect_poly(120, 0, 220, 100),
            "properties": {"zone_id": "mixed_center", "period": "midday", "count": 520},
        },
        {
            "type": "Feature",
            "geometry": _rect_poly(120, 0, 220, 100),
            "properties": {"zone_id": "mixed_center", "period": "evening_peak", "count": 500},
        },
        {
            "type": "Feature",
            "geometry": _rect_poly(120, 0, 220, 100),
            "properties": {"zone_id": "mixed_center", "period": "night", "count": 380},
        },
        # Zone 3: Dormitory tidal outflow (midday < 45% of night)
        {"zone_id": "dorm_north", "geometry": _rect_poly(0, 120, 100, 220), "period": "morning_peak", "count": 500},
        {"zone_id": "dorm_north", "geometry": _rect_poly(0, 120, 100, 220), "period": "midday", "count": 180},
        {"zone_id": "dorm_north", "geometry": _rect_poly(0, 120, 100, 220), "period": "evening_peak", "count": 650},
        {"zone_id": "dorm_north", "geometry": _rect_poly(0, 120, 100, 220), "period": "night", "count": 900},
        # Zone 4: Chronically inactive (with 0 trough -> tidal_amplitude_ratio must be None, NEVER Inf!)
        {"zone_id": "vacant_lot", "geometry": _rect_poly(120, 120, 220, 220), "period": "morning_peak", "count": 2},
        {"zone_id": "vacant_lot", "geometry": _rect_poly(120, 120, 220, 220), "period": "midday", "count": 1},
        {"zone_id": "vacant_lot", "geometry": _rect_poly(120, 120, 220, 220), "period": "evening_peak", "count": 1},
        {"zone_id": "vacant_lot", "geometry": _rect_poly(120, 120, 220, 220), "period": "night", "count": 0},
    ]

    res = solve_vitality_tidal_diagnostics(records)
    assert res["operator_rev"] == VITALITY_TIDAL_REV
    assert res["status"] == "ok"
    assert res["reason_code"] == "OK"
    assert res["analysis_crs"] is not None
    assert res["zone_count"] == 4
    assert res["period_count"] == 4

    by_zone = {z["zone_id"]: z for z in res["zones"]}

    cbd = by_zone["cbd_core"]
    assert cbd["typology"] == "daytime_cbd_hollow_night"
    assert cbd["night_vitality_retention_pct"] == pytest.approx(12.0, abs=0.01)
    assert cbd["tidal_amplitude_ratio"] == pytest.approx(1000.0 / 120.0, abs=1e-3)
    assert cbd["zero_period_present"] is False
    assert "cbd_core" in res["hollow_night_zone_ids"]

    mixed = by_zone["mixed_center"]
    assert mixed["typology"] == "balanced_all_day"
    assert mixed["diurnal_shannon_entropy"] >= 0.80
    assert mixed["night_vitality_retention_pct"] >= 45.0

    dorm = by_zone["dorm_north"]
    assert dorm["typology"] == "dormitory_tidal_outflow"
    assert "dorm_north" in res["dormitory_zone_ids"]

    vacant = by_zone["vacant_lot"]
    assert vacant["typology"] == "chronically_inactive"
    assert vacant["tidal_amplitude_ratio"] is None
    assert vacant["zero_period_present"] is True
    assert "vacant_lot" in res["inactive_zone_ids"]

    assert "HOLLOW_NIGHT_CBD_DETECTED" in res["warnings"]
    assert "DORMITORY_TIDAL_OUTFLOW_DETECTED" in res["warnings"]
    assert "CHRONICALLY_INACTIVE_ZONES_DETECTED" in res["warnings"]

    feats = res["overlay_geojson"]["features"]
    assert len(feats) == 4
    for feat in feats:
        props = feat["properties"]
        assert props["layer"] == "vitality_tidal_zone"
        assert "zone_id" in props
        assert "typology" in props
        assert "night_vitality_retention_pct" in props
        assert "diurnal_shannon_entropy" in props
        assert "tidal_amplitude_ratio" in props


def test_vitality_single_cbd_district_typology_and_duplicate_period_aggregation() -> None:
    # Two sub-records for the same (zone_id, period) should cleanly sum (600 + 400 = 1000)
    records = [
        {"zone_id": "cbd_only", "period": "midday", "count": 600.0, "day_type": "weekday"},
        {"zone_id": "cbd_only", "period": "midday", "count": 400.0, "day_type": "weekday"},
        {"zone_id": "cbd_only", "period": "night", "count": 120.0, "day_type": "weekday"},
    ]
    res = solve_vitality_tidal_diagnostics(records)
    assert res["status"] == "ok"
    assert res["district_typology"] == "daytime_cbd_hollow_night"
    assert res["district_metrics"]["night_vitality_retention_pct"] == pytest.approx(12.0, abs=0.01)
    assert res["zones"][0]["period_counts"]["midday"] == pytest.approx(1000.0, abs=1e-6)
    assert res["overlay_geojson"] == {"type": "FeatureCollection", "features": []}

    # Transitional mixed typology + separate `zones` geometry lookup + weekend periods
    res_trans = solve_vitality_tidal_diagnostics(
        [
            {"zone_id": "z_mix", "period": "weekend_day", "count": 400.0},
            {"zone_id": "z_mix", "period": "weekend_night", "count": 140.0},
        ],
        zones=[{"zone_id": "z_mix", "geometry": _rect_poly(0, 0, 80, 80)}],
    )
    assert res_trans["status"] == "ok"
    assert res_trans["zones"][0]["typology"] == "transitional_mixed"
    assert res_trans["zones"][0]["night_vitality_retention_pct"] == pytest.approx(35.0, abs=0.01)
    assert len(res_trans["overlay_geojson"]["features"]) == 1
    assert res_trans["overlay_geojson"]["features"][0]["properties"]["layer"] == "vitality_tidal_zone"


def test_vitality_insufficient_periods_c3_honesty_and_validation_errors() -> None:
    # Single period -> insufficient_data
    res_single = solve_vitality_tidal_diagnostics([
        {"zone_id": "z1", "period": "midday", "count": 500},
        {"zone_id": "z2", "period": "midday", "count": 300},
    ])
    assert res_single["status"] == "insufficient_data"
    assert res_single["reason_code"] == "INSUFFICIENT_TIME_PERIODS"
    assert "at_least_two_time_periods" in res_single["missing_inputs"]
    assert res_single["district_typology"] is None
    assert res_single["district_metrics"]["diurnal_shannon_entropy"] is None
    assert res_single["district_metrics"]["night_vitality_retention_pct"] is None

    # Empty records -> insufficient_data
    res_empty = solve_vitality_tidal_diagnostics([])
    assert res_empty["status"] == "insufficient_data"
    assert res_empty["reason_code"] == "INSUFFICIENT_TIME_PERIODS"
    assert res_empty["district_metrics"]["total_count"] is None

    # Daytime-only 2 periods -> night_vitality_retention_pct must stay None (C3 honest!)
    res_day_only = solve_vitality_tidal_diagnostics([
        {"zone_id": "z1", "period": "morning_peak", "count": 400},
        {"zone_id": "z1", "period": "midday", "count": 450},
    ])
    assert res_day_only["status"] == "ok"
    assert res_day_only["zones"][0]["night_vitality_retention_pct"] is None
    assert res_day_only["district_metrics"]["night_vitality_retention_pct"] is None

    # Validation errors: negative count, bool count, NaN, Inf, unknown period
    for bad_record in (
        {"zone_id": "z1", "period": "midday", "count": -1},
        {"zone_id": "z1", "period": "midday", "count": True},
        {"zone_id": "z1", "period": "midday", "count": float("nan")},
        {"zone_id": "z1", "period": "midday", "count": float("inf")},
        {"zone_id": "z1", "period": "midnight_snack", "count": 100},
        {"zone_id": "z1", "period": "midday", "count": 100, "day_type": "holiday"},
    ):
        with pytest.raises(ValueError):
            solve_vitality_tidal_diagnostics([
                bad_record,
                {"zone_id": "z1", "period": "night", "count": 50},
            ])


# ===========================================================================
# Part 2: Multi-Epoch Historical Urban Morphology Evolution
# ===========================================================================
def test_morphology_evolution_detects_demolition_and_grain_coarsening() -> None:
    # 1995: 12 fine-grain courtyard houses (15m x 12m = 180 m² each) on a 4x3 grid
    bldgs_1995: list[dict[str, Any]] = []
    idx = 0
    for row in range(3):
        for col in range(4):
            idx += 1
            x0 = 10.0 + col * 24.0
            y0 = 10.0 + row * 24.0
            bldgs_1995.append({
                "id": f"h1995_{idx}",
                "geometry": _rect_poly(x0, y0, x0 + 15.0, y0 + 12.0),
                "height_m": 6.0,
            })

    # 2025: 3 preserved heritage courtyard houses (row 0, cols 0..2) + 2 mega-block slabs (70m x 20m = 1400 m² each)
    bldgs_2025: list[dict[str, Any]] = [
        {
            "id": "heritage_1",
            "geometry": _rect_poly(10.0, 10.0, 25.0, 22.0),
            "height_m": 6.0,
        },
        {
            "id": "heritage_2",
            "geometry": _rect_poly(34.0, 10.0, 49.0, 22.0),
            "height_m": 6.0,
        },
        {
            "id": "heritage_3",
            "geometry": _rect_poly(58.0, 10.0, 73.0, 22.0),
            "height_m": 6.0,
        },
        {
            "id": "mega_slab_1",
            "geometry": _rect_poly(10.0, 32.0, 80.0, 52.0),
            "height_m": 48.0,
        },
        {
            "id": "mega_slab_2",
            "geometry": _rect_poly(10.0, 58.0, 80.0, 78.0),
            "height_m": 54.0,
        },
    ]

    parcel = _rect_poly(0.0, 0.0, 120.0, 100.0)
    res = solve_morphology_evolution(
        [
            {"epoch_year": 1995, "label": "1995 传统院落肌理", "buildings": bldgs_1995},
            {"epoch_year": 2025, "label": "2025 大板楼改造", "buildings": bldgs_2025},
        ],
        parcel_boundary=parcel,
    )

    assert res["operator_rev"] == MORPHOLOGY_EVOLUTION_REV
    assert res["status"] == "ok"
    assert res["reason_code"] == "OK"
    assert res["analysis_crs"] is not None
    assert res["momepy_enriched"] is True
    assert res["epoch_years"] == [1995, 2025]
    assert len(res["transitions"]) == 1

    tr = res["baseline_to_latest"]
    assert tr["persisted_count"] == 3
    assert tr["modified_count"] == 0
    assert tr["demolished_count"] == 9
    assert tr["newly_built_count"] == 2

    assert res["historic_fabric_survival_pct"] == pytest.approx(25.0, abs=0.01)
    assert res["demolition_rate_pct"] == pytest.approx(75.0, abs=0.01)
    assert res["mean_footprint_coarsening_ratio"] > 3.0
    assert res["mean_footprint_coarsening_ratio"] == pytest.approx(668.0 / 180.0, rel=0.02)
    assert res["building_coverage_delta_pct"] is not None
    assert res["building_coverage_delta_pct"] > 0.0
    assert res["mean_height_drift_m"] is not None
    assert res["mean_height_drift_m"] > 15.0
    # Roads were omitted -> road_intersection_density_delta MUST be None (C3 honest!)
    assert res["road_intersection_density_delta"] is None

    assert "MEGA_BLOCK_GRAIN_COARSENING_DETECTED" in res["warnings"]
    assert "LOW_HISTORIC_FABRIC_SURVIVAL" in res["warnings"]

    overlay_feats = res["overlay_geojson"]["features"]
    layers = [f["properties"]["layer"] for f in overlay_feats]
    assert layers.count("epoch_persisted") == 3
    assert layers.count("epoch_demolished") == 9
    assert layers.count("epoch_newly_built") == 2
    for feat in overlay_feats:
        props = feat["properties"]
        assert props["from_epoch"] == 1995
        assert props["to_epoch"] == 2025
        assert "building_id" in props
        assert "iou" in props
        assert "area_m2" in props


def test_morphology_modified_building_and_one_to_one_matching_invariant() -> None:
    # Building A (10x10 = 100 m²) expands to 10x20 = 200 m² -> IoU = 100/200 = 0.50 (modified_expanded)
    # Building B1 (0..10) and B2 (12..22) BOTH overlap new wide building B_new (0..22),
    # with IoU(B1, B_new) = 10/22 = 0.4545 and IoU(B2, B_new) = 10/22 = 0.4545 -> ONLY ONE may match B_new!
    ep_prev = {
        "epoch_year": 2000,
        "buildings": [
            {"id": "a_old", "geometry": _rect_poly(0.0, 0.0, 10.0, 10.0)},
            {"id": "b1_old", "geometry": _rect_poly(50.0, 0.0, 60.0, 10.0)},
            {"id": "b2_old", "geometry": _rect_poly(62.0, 0.0, 72.0, 10.0)},
        ],
    }
    ep_curr = {
        "epoch_year": 2015,
        "buildings": [
            {"id": "a_expanded", "geometry": _rect_poly(0.0, 0.0, 10.0, 20.0)},
            {"id": "b_merged", "geometry": _rect_poly(50.0, 0.0, 72.0, 10.0)},
        ],
    }

    res = solve_morphology_evolution([ep_prev, ep_curr])
    assert res["status"] == "ok"
    tr = res["baseline_to_latest"]
    # 1-to-1 invariant: a_old -> a_expanded (modified), ONE of b1/b2 -> b_merged (modified), other is demolished!
    assert tr["persisted_count"] == 0
    assert tr["modified_count"] == 2
    assert tr["demolished_count"] == 1
    assert tr["newly_built_count"] == 0
    assert tr["persisted_count"] + tr["modified_count"] <= min(tr["prev_building_count"], tr["curr_building_count"])
    # No parcel_boundary or height provided -> C3 honest None!
    assert res["building_coverage_delta_pct"] is None
    assert res["mean_height_drift_m"] is None
    assert res["road_intersection_density_delta"] is None

    layers = {f["properties"]["layer"] for f in res["overlay_geojson"]["features"]}
    assert layers == {"epoch_modified", "epoch_demolished"}


def test_morphology_three_epoch_chain_unsorted_input_and_road_intersection_density_delta() -> None:
    parcel = _rect_poly(0.0, 0.0, 200.0, 200.0)
    # 1995: 2x2 grid -> 4 interior 4-way intersections
    roads_1995 = [
        _line_geom([(0, 60), (200, 60)]),
        _line_geom([(0, 140), (200, 140)]),
        _line_geom([(60, 0), (60, 200)]),
        _line_geom([(140, 0), (140, 200)]),
    ]
    # 2010: denser 3x3 fine alley grid -> 9 interior 4-way intersections
    roads_2010 = [
        _line_geom([(0, 50), (200, 50)]),
        _line_geom([(0, 100), (200, 100)]),
        _line_geom([(0, 150), (200, 150)]),
        _line_geom([(50, 0), (50, 200)]),
        _line_geom([(100, 0), (100, 200)]),
        _line_geom([(150, 0), (150, 200)]),
    ]
    # 2025: superblock street consolidation -> only 1 central 4-way intersection
    roads_2025 = [
        _line_geom([(0, 100), (200, 100)]),
        _line_geom([(100, 0), (100, 200)]),
    ]

    b1 = {"id": "b1", "geometry": _rect_poly(10, 10, 35, 35), "floors": 2}
    b2 = {"id": "b2", "geometry": _rect_poly(160, 10, 185, 35), "floors": 3}
    b3 = {"id": "b3", "geometry": _rect_poly(10, 160, 45, 190), "floors": 6}

    # Intentionally pass epochs out of chronological order
    res = solve_morphology_evolution(
        [
            {"epoch_year": 2025, "buildings": [b1, b3], "roads": roads_2025},
            {"epoch_year": 1995, "buildings": [b1, b2], "roads": roads_1995},
            {"epoch_year": 2010, "buildings": [b1, b2, b3], "roads": roads_2010},
        ],
        parcel_boundary=parcel,
    )

    assert res["status"] == "ok"
    assert res["epoch_years"] == [1995, 2010, 2025]
    assert len(res["transitions"]) == 2
    assert (res["transitions"][0]["from_epoch"], res["transitions"][0]["to_epoch"]) == (1995, 2010)
    assert (res["transitions"][1]["from_epoch"], res["transitions"][1]["to_epoch"]) == (2010, 2025)
    assert (res["baseline_to_latest"]["from_epoch"], res["baseline_to_latest"]["to_epoch"]) == (1995, 2025)

    # Intersection counts: 4 -> 9 -> 1 on 0.04 km² parcel (100 -> 225 -> 25 per km²)
    ep_map = {e["epoch_year"]: e for e in res["epochs_summary"]}
    assert ep_map[1995]["road_intersection_count"] == 4
    assert ep_map[2010]["road_intersection_count"] == 9
    assert ep_map[2025]["road_intersection_count"] == 1

    assert res["transitions"][0]["road_intersection_density_delta"] > 0.0
    assert res["transitions"][1]["road_intersection_density_delta"] < 0.0
    assert res["road_intersection_density_delta"] < 0.0
    assert "STREET_GRAIN_LOSS_DETECTED" in res["warnings"]


def test_morphology_single_epoch_insufficient_data_and_validation() -> None:
    res_one = solve_morphology_evolution([
        {"epoch_year": 2025, "buildings": [{"id": "b1", "geometry": _rect_poly(0, 0, 20, 20)}]}
    ])
    assert res_one["status"] == "insufficient_data"
    assert res_one["reason_code"] == "INSUFFICIENT_EPOCH_SNAPSHOTS"
    assert "at_least_two_epoch_snapshots" in res_one["missing_inputs"]
    assert res_one["historic_fabric_survival_pct"] is None
    assert res_one["mean_footprint_coarsening_ratio"] is None

    res_empty = solve_morphology_evolution([])
    assert res_empty["status"] == "insufficient_data"
    assert res_empty["reason_code"] == "INSUFFICIENT_EPOCH_SNAPSHOTS"

    # Duplicate epoch_year raises ValueError
    with pytest.raises(ValueError, match="DUPLICATE_EPOCH_YEAR"):
        solve_morphology_evolution([
            {"epoch_year": 2000, "buildings": [{"id": "b1", "geometry": _rect_poly(0, 0, 20, 20)}]},
            {"epoch_year": 2000, "buildings": [{"id": "b2", "geometry": _rect_poly(30, 0, 50, 20)}]},
        ])

    # Out-of-range or bool epoch_year raises ValueError
    for bad_year in (1799, 2101, True, "2020"):
        with pytest.raises(ValueError):
            solve_morphology_evolution([
                {"epoch_year": bad_year, "buildings": []},
                {"epoch_year": 2020, "buildings": []},
            ])

    # Greenfield 1995 (0 buildings) -> 2025 (2 newly built): C3 honest survival/coarsening = None
    res_greenfield = solve_morphology_evolution([
        {"epoch_year": 1995, "buildings": []},
        {
            "epoch_year": 2025,
            "buildings": [
                {"id": "new_1", "geometry": _rect_poly(0, 0, 20, 20)},
                {"id": "new_2", "geometry": _rect_poly(30, 0, 50, 20)},
            ],
        },
    ])
    assert res_greenfield["status"] == "ok"
    assert res_greenfield["historic_fabric_survival_pct"] is None
    assert res_greenfield["demolition_rate_pct"] is None
    assert res_greenfield["mean_footprint_coarsening_ratio"] is None
    assert res_greenfield["baseline_to_latest"]["newly_built_count"] == 2


# ===========================================================================
# Part 3: DuckDB Persistence, 409 Guards, Corrupt JSON, Limit & 0-Byte Immutability
# ===========================================================================
def test_vitality_tidal_store_crud_409_pii_corrupt_limit_and_ro_immutability(tmp_path: Path) -> None:
    store = VitalityTidalStore(tmp_path, "proj_l6d")
    db_file = _db_path(tmp_path)

    # 1. Read on non-existent DB does NOT create file
    assert store.list_profiles() == []
    assert store.get_profile("vtp_missing") is None
    assert not db_file.exists()

    # 2. Read on existing DB lacking vitality_tidal_profiles table -> 0-byte SHA-256 unchanged
    with duckdb.connect(str(db_file), config=_DB_CONFIG) as db:
        _init_tables(db)
    sha_before_table = _sha256_file(db_file)
    assert store.list_profiles() == []
    assert store.get_profile("vtp_missing") is None
    assert _sha256_file(db_file) == sha_before_table

    # 3. PII payload blocked even at store persistence layer
    with pytest.raises(ValueError, match="PII_COLUMN_FORBIDDEN"):
        store.save_profile(
            request_payload={"records": [{"zone_id": "z1", "phone": "13900000000", "period": "midday", "count": 10}]},
            result={"status": "ok"},
        )

    # 4. Save valid profile & verify 409 duplicate guard
    req = {
        "records": [
            {"zone_id": "z1", "period": "midday", "count": 1000},
            {"zone_id": "z1", "period": "night", "count": 120},
        ]
    }
    res = solve_vitality_tidal_diagnostics(req["records"])
    saved = store.save_profile(
        profile_id="vtp_001",
        request_payload=req,
        result=res,
        note="CBD 潮汐诊断",
    )
    assert saved["profile_id"] == "vtp_001"
    assert saved["district_typology"] == "daytime_cbd_hollow_night"

    with pytest.raises(StoreError) as dup_exc:
        store.save_profile(profile_id="vtp_001", request_payload=req, result=res)
    assert dup_exc.value.status_code == 409

    # 5. Read-only SHA-256 immutability on populated DB
    sha_after_save = _sha256_file(db_file)
    listed = store.list_profiles(limit=10)
    assert len(listed) == 1
    assert listed[0]["profile_id"] == "vtp_001"
    fetched = store.get_profile("vtp_001")
    assert fetched is not None
    assert fetched["result"]["district_typology"] == "daytime_cbd_hollow_night"
    assert _sha256_file(db_file) == sha_after_save

    # 6. Strict limit validation
    for bad_limit in (True, False, 0, -5, 1.5, float("nan"), "bad", None):
        with pytest.raises(StoreError) as lim_exc:
            store.list_profiles(limit=bad_limit)  # type: ignore[arg-type]
        assert lim_exc.value.status_code == 400

    # 7. Malformed JSON tolerance: corrupt row skipped in list, raises 500 in get
    with duckdb.connect(str(db_file), config=_DB_CONFIG) as db:
        db.execute(
            """
            INSERT INTO vitality_tidal_profiles(
                project_id, profile_id, status, reason_code, district_typology, operator_rev,
                analysis_crs, boundary_revision, project_version, note,
                request_json, result_json, result_digest, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, ?, ?, ?, ?)
            """,
            [
                "proj_l6d",
                "vtp_corrupt",
                "ok",
                "OK",
                "balanced_all_day",
                VITALITY_TIDAL_REV,
                "{bad json",
                "{bad json",
                "deadbeef",
                "2026-12-26T00:00:00+00:00",
            ],
        )
    valid_only = store.list_profiles(limit=10)
    assert [row["profile_id"] for row in valid_only] == ["vtp_001"]
    with pytest.raises(StoreError) as corrupt_exc:
        store.get_profile("vtp_corrupt")
    assert corrupt_exc.value.status_code == 500


def test_morphology_epoch_store_crud_409_corrupt_limit_and_ro_immutability(tmp_path: Path) -> None:
    store = MorphologyEpochStore(tmp_path, "proj_l6d")
    db_file = _db_path(tmp_path)

    # 1. Read on non-existent DB does NOT create file
    assert store.list_epochs() == []
    assert store.get_epoch("mep_missing") is None
    assert not db_file.exists()

    # 2. Read on existing DB lacking morphology_epoch_snapshots -> 0-byte SHA-256 unchanged
    with duckdb.connect(str(db_file), config=_DB_CONFIG) as db:
        _init_tables(db)
    sha_before = _sha256_file(db_file)
    assert store.list_epochs() == []
    assert store.get_epoch("mep_missing") is None
    assert _sha256_file(db_file) == sha_before

    # 3. Save 2 epochs & verify 409 duplicate (project_id, epoch_year) AND duplicate epoch_id
    b_1995 = [{"id": "b1", "geometry": _rect_poly(0, 0, 15, 12)}]
    b_2025 = [
        {"id": "b1_keep", "geometry": _rect_poly(0, 0, 15, 12)},
        {"id": "b2_new", "geometry": _rect_poly(30, 0, 70, 25)},
    ]
    s1 = store.save_epoch(epoch_id="ep_1995", epoch_year=1995, label="1995 基准", buildings=b_1995)
    s2 = store.save_epoch(epoch_id="ep_2025", epoch_year=2025, label="2025 现状", buildings=b_2025)
    assert s1["epoch_year"] == 1995
    assert s2["epoch_year"] == 2025

    # Duplicate epoch_year -> 409
    with pytest.raises(StoreError) as dup_yr:
        store.save_epoch(epoch_id="ep_1995_alt", epoch_year=1995, buildings=b_1995)
    assert dup_yr.value.status_code == 409
    assert dup_yr.value.code == "DUPLICATE_EPOCH_SNAPSHOT"

    # Duplicate epoch_id -> 409
    with pytest.raises(StoreError) as dup_id:
        store.save_epoch(epoch_id="ep_1995", epoch_year=2005, buildings=b_1995)
    assert dup_id.value.status_code == 409
    assert dup_id.value.code == "DUPLICATE_EPOCH_SNAPSHOT"

    # 4. Read-only SHA-256 immutability + store -> solver round-trip
    sha_after = _sha256_file(db_file)
    full_epochs = store.list_epochs(limit=10, include_geometries=True)
    assert [e["epoch_year"] for e in full_epochs] == [1995, 2025]
    got = store.get_epoch("ep_1995")
    assert got is not None
    assert got["label"] == "1995 基准"
    assert _sha256_file(db_file) == sha_after

    evo = solve_morphology_evolution(full_epochs)
    assert evo["status"] == "ok"
    assert evo["historic_fabric_survival_pct"] == pytest.approx(100.0, abs=0.01)
    assert evo["baseline_to_latest"]["newly_built_count"] == 1

    # 5. Strict limit validation
    for bad_limit in (True, 0, -2, 2.5, float("inf"), "nope"):
        with pytest.raises(StoreError) as lim_exc:
            store.list_epochs(limit=bad_limit)  # type: ignore[arg-type]
        assert lim_exc.value.status_code == 400

    # 6. Malformed JSON tolerance: corrupt row skipped in list, raises 500 in get
    with duckdb.connect(str(db_file), config=_DB_CONFIG) as db:
        db.execute(
            """
            INSERT INTO morphology_epoch_snapshots(
                epoch_id, project_id, epoch_year, label,
                buildings_json, roads_json, landuse_json, metrics_json, created_at
            ) VALUES (?, ?, ?, ?, ?, NULL, NULL, ?, ?)
            """,
            [
                "ep_corrupt",
                "proj_l6d",
                2010,
                "corrupt",
                "{broken",
                "{}",
                "2026-12-26T00:00:00+00:00",
            ],
        )
    cleaned_list = store.list_epochs(limit=10)
    assert [e["epoch_id"] for e in cleaned_list] == ["ep_1995", "ep_2025"]
    with pytest.raises(StoreError) as corrupt_exc:
        store.get_epoch("ep_corrupt")
    assert corrupt_exc.value.status_code == 500

    # 7. Cross-project isolation: different project_id can save the same epoch_year
    other_store = MorphologyEpochStore(tmp_path, "proj_other")
    s_other = other_store.save_epoch(epoch_id="ep_1995", epoch_year=1995, buildings=b_1995)
    assert s_other["project_id"] == "proj_other"
    assert len(other_store.list_epochs()) == 1
