"""TDD unit tests for L6-C Underground Space, Parking Efficiency, Soil-Cover Green Discount,
Civil Defense, TOD Concourse & Read-Only UndergroundSpaceStore."""
from __future__ import annotations

from hashlib import sha256
import math
from pathlib import Path

import duckdb
from pyproj import Transformer
import pytest
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, mapping
from shapely.ops import transform

from desktop.backend.harness_engineering.underground_space import (
    MAX_ALLOWED_BASEMENT_LEVELS,
    UndergroundSpaceStore,
    soil_cover_green_audit,
    solve_underground_space,
)
from desktop.backend.harness_planning.conditions_ledger import PlanningConditionsLedgerStore
from desktop.backend.harness_sp1.store import StoreError

# Deterministic UTM 50N (Beijing) -> WGS84 converter for exact metric test polygons
_UTM_TO_WGS = Transformer.from_crs("EPSG:32650", "EPSG:4326", always_xy=True).transform
_ORIGIN_X = 445000.0
_ORIGIN_Y = 4420000.0


def _rect_wgs(x0: float, y0: float, x1: float, y1: float) -> dict:
    poly_m = Polygon([
        (_ORIGIN_X + x0, _ORIGIN_Y + y0),
        (_ORIGIN_X + x1, _ORIGIN_Y + y0),
        (_ORIGIN_X + x1, _ORIGIN_Y + y1),
        (_ORIGIN_X + x0, _ORIGIN_Y + y1),
        (_ORIGIN_X + x0, _ORIGIN_Y + y0),
    ])
    return mapping(transform(_UTM_TO_WGS, poly_m))


def _rect_wgs_shapely(x0: float, y0: float, x1: float, y1: float) -> Polygon:
    poly_m = Polygon([
        (_ORIGIN_X + x0, _ORIGIN_Y + y0),
        (_ORIGIN_X + x1, _ORIGIN_Y + y0),
        (_ORIGIN_X + x1, _ORIGIN_Y + y1),
        (_ORIGIN_X + x0, _ORIGIN_Y + y1),
        (_ORIGIN_X + x0, _ORIGIN_Y + y0),
    ])
    return transform(_UTM_TO_WGS, poly_m)


def _line_wgs(pts: list[tuple[float, float]]) -> dict:
    line_m = LineString([(_ORIGIN_X + x, _ORIGIN_Y + y) for x, y in pts])
    return mapping(transform(_UTM_TO_WGS, line_m))


def _point_wgs(x: float, y: float) -> dict:
    pt_m = Point(_ORIGIN_X + x, _ORIGIN_Y + y)
    return mapping(transform(_UTM_TO_WGS, pt_m))


def _file_sha256(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def test_narrow_basement_penalty_and_levels_exceeded():
    """Basement inscribed width < 16.5m degrades stall efficiency 35 -> 44 m2/stall,
    emits NARROW_BASEMENT_LAYOUT_WARNING, and blocks when required_levels > max_basement_levels."""
    # 25m x 100m parcel with 5m setback => 15m x 90m basement (inscribed_width = 15.0m < 16.5m)
    narrow_parcel = _rect_wgs(0, 0, 25, 100)
    bldg = _rect_wgs(5, 10, 20, 40)

    res = solve_underground_space(
        narrow_parcel,
        [bldg],
        required_parking_spaces=100,
        basement_setback_m=5.0,
        core_mep_ratio=0.18,
        max_basement_levels=3,
        soil_cover_depth_m=2.0,
        min_green_ratio_pct=20.0,
        analysis_crs="EPSG:32650",
    )

    assert res["envelope"]["inscribed_width_m"] == pytest.approx(15.0, abs=0.05)
    assert res["envelope"]["is_narrow_layout"] is True
    assert "NARROW_BASEMENT_LAYOUT_WARNING" in res["warnings"]
    assert res["parking_audit"]["stall_area_m2"] == 44.0
    # net_basement = 15 * 90 = 1350 m2; usable = 1350 * 0.82 = 1107 m2; floor(1107 / 44) = 25
    assert res["parking_audit"]["stalls_per_floor"] == 25
    # ceil(100 / 25) = 4 > max_basement_levels (3)
    assert res["parking_audit"]["required_levels"] == 4
    assert res["parking_audit"]["status"] == "blocked"
    assert res["parking_audit"]["reason_code"] == "BASEMENT_LEVELS_EXCEEDED"
    assert res["status"] == "blocked"
    assert res["reason_code"] == "BASEMENT_LEVELS_EXCEEDED"

    # Wide parcel (100m x 100m -> 90m x 90m basement) uses standard 35.0 m2/stall and no narrow warning
    wide_parcel = _rect_wgs(0, 0, 100, 100)
    res_wide = solve_underground_space(
        wide_parcel,
        [_rect_wgs(20, 20, 70, 50)],
        required_parking_spaces=200,
        basement_setback_m=5.0,
        core_mep_ratio=0.18,
        max_basement_levels=3,
        soil_cover_depth_m=2.0,
        min_green_ratio_pct=30.0,
        analysis_crs="auto",
    )
    assert res_wide["envelope"]["inscribed_width_m"] == pytest.approx(90.0, abs=0.2)
    assert res_wide["envelope"]["is_narrow_layout"] is False
    assert "NARROW_BASEMENT_LAYOUT_WARNING" not in res_wide["warnings"]
    assert res_wide["parking_audit"]["stall_area_m2"] == 35.0
    # floor(8100 * 0.82 / 35) = floor(189.77) = 189; ceil(200 / 189) = 2 <= 3
    assert res_wide["parking_audit"]["stalls_per_floor"] == 189
    assert res_wide["parking_audit"]["required_levels"] == 2
    assert res_wide["status"] == "ok"


def test_basement_envelope_too_small_blocked():
    """Zero single-floor stall capacity with positive demand returns blocked (BASEMENT_ENVELOPE_TOO_SMALL)."""
    tiny_parcel = _rect_wgs(0, 0, 12, 12)
    res = solve_underground_space(
        tiny_parcel,
        [],
        required_parking_spaces=5,
        basement_setback_m=5.0,
        analysis_crs="EPSG:32650",
    )
    assert res["parking_audit"]["stalls_per_floor"] == 0
    assert res["parking_audit"]["status"] == "blocked"
    assert res["parking_audit"]["reason_code"] == "BASEMENT_ENVELOPE_TOO_SMALL"
    assert res["status"] == "blocked"
    assert res["reason_code"] == "BASEMENT_ENVELOPE_TOO_SMALL"

    # Completely eroded empty basement envelope
    res_empty = solve_underground_space(
        tiny_parcel,
        [],
        required_parking_spaces=5,
        basement_setback_m=10.0,
        analysis_crs="EPSG:32650",
    )
    assert res_empty["envelope"]["net_basement_area_m2"] == 0.0
    assert res_empty["parking_audit"]["status"] == "blocked"
    assert res_empty["parking_audit"]["reason_code"] == "BASEMENT_ENVELOPE_TOO_SMALL"


def test_locked_conditions_soil_cover_green_discount_and_remedies(tmp_path: Path):
    """Real L6-A PlanningConditionsLedgerStore lock enforces min_green_ratio_pct=35.0 & parking_per_100m2=1.0.
    Shallow 0.5m soil cover (credit=0.0) triggers UNDERGROUND_ERODED_GREEN_RATIO with exact
    basement_shrink_m2_needed and min_soil_depth_m_needed; raising soil_cover_depth_m=2.0 (credit=0.7)
    restores status='ok'."""
    project_id = "proj_l6c_ug"
    ledger = PlanningConditionsLedgerStore(tmp_path, project_id)
    ledger.lock_conditions(
        conditions={
            "min_green_ratio_pct": 35.0,
            "parking_per_100m2": 1.0,
        },
        locked_by="chief_planner",
        note="法定规划条件锁定",
    )

    # 100m x 100m parcel (10,000 m2); building 70m x 50m = 3,500 m2 inside the 90m x 90m basement.
    # Open area = 6,500 m2; natural_soil (5m setback strip) = 1,900 m2; over_slab = 4,600 m2.
    parcel = _rect_wgs(0, 0, 100, 100)
    bldg = _rect_wgs(15, 25, 85, 75)

    # Attempt to pass looser caller conditions (min_green_ratio_pct=15.0, parking_per_100m2=0.4)
    # -> must be hard-clamped by locked conditions!
    res_shallow = solve_underground_space(
        parcel,
        [bldg],
        total_gfa_m2=20000.0,
        parking_per_100m2=0.4,
        min_green_ratio_pct=15.0,
        basement_setback_m=5.0,
        soil_cover_depth_m=0.5,
        project_dir=tmp_path,
        project_id=project_id,
        analysis_crs="EPSG:32650",
    )

    meta = res_shallow["locked_conditions_meta"]
    assert meta["locked_active"] is True
    assert "min_green_ratio_pct" in meta["clamped_fields"]
    assert "parking_per_100m2" in meta["clamped_fields"]

    # Parking inherits locked 1.0 / 100m2 => 200 stalls
    assert res_shallow["parking_audit"]["effective_parking_per_100m2"] == pytest.approx(1.0)
    assert res_shallow["parking_audit"]["required_parking_spaces"] == 200
    assert res_shallow["parking_audit"]["status"] == "ok"

    # Soil-cover green audit:
    # natural_soil = 1900 m2 * 0.85 = 1615 m2; over_slab = 4600 m2 * 0.80 * 0.0 = 0
    # effective_green_ratio_pct = 16.15% < 35.0%
    ga = res_shallow["green_audit"]
    assert ga["status"] == "blocked"
    assert ga["reason_code"] == "UNDERGROUND_ERODED_GREEN_RATIO"
    assert ga["soil_cover_credit"] == 0.0
    assert ga["natural_soil_area_m2"] == pytest.approx(1900.0, abs=1.0)
    assert ga["over_slab_area_m2"] == pytest.approx(4600.0, abs=1.0)
    assert ga["effective_green_ratio_pct"] == pytest.approx(16.15, abs=0.05)
    assert ga["target_min_green_ratio_pct"] == pytest.approx(35.0)
    # Exact basement shrink needed: (3500 - 1615) / (0.85 - 0.80 * 0.0) = 1885 / 0.85 = 2217.65 m2
    assert ga["basement_shrink_m2_needed"] == pytest.approx(1885.0 / 0.85, abs=1.0)
    # At 0.6m (credit=0.5): 1615 + 4600*0.8*0.5 = 3455 m2 (34.55% < 35%)
    # At 1.5m (credit=0.7): 1615 + 4600*0.8*0.7 = 4191 m2 (41.91% >= 35%) => min_soil_depth_m_needed == 1.5
    assert ga["min_soil_depth_m_needed"] == 1.5
    assert res_shallow["status"] == "blocked"
    assert res_shallow["reason_code"] == "UNDERGROUND_ERODED_GREEN_RATIO"

    # Raise soil_cover_depth_m to 2.0m (credit = 0.7) -> restores status='ok'
    res_deep = solve_underground_space(
        parcel,
        [bldg],
        total_gfa_m2=20000.0,
        basement_setback_m=5.0,
        soil_cover_depth_m=2.0,
        project_dir=tmp_path,
        project_id=project_id,
        analysis_crs="EPSG:32650",
    )
    assert res_deep["green_audit"]["soil_cover_credit"] == 0.7
    assert res_deep["green_audit"]["effective_green_ratio_pct"] == pytest.approx(41.91, abs=0.05)
    assert res_deep["green_audit"]["status"] == "ok"
    assert res_deep["status"] == "ok"
    assert res_deep["reason_code"] == "OK"

    # Impossible target even if shrinking all over-slab basement & raising soil depth to 3.0m
    dense_bldg = _rect_wgs(10, 10, 90, 95)  # 80 * 85 = 6800 m2 -> open = 3200 m2 -> max green = 2720 (27.2% < 35%)
    res_impossible = solve_underground_space(
        parcel,
        [dense_bldg],
        total_gfa_m2=20000.0,
        basement_setback_m=5.0,
        soil_cover_depth_m=0.5,
        project_dir=tmp_path,
        project_id=project_id,
        analysis_crs="EPSG:32650",
    )
    assert res_impossible["green_audit"]["status"] == "blocked"
    assert res_impossible["green_audit"]["basement_shrink_m2_needed"] is None
    assert res_impossible["green_audit"]["min_soil_depth_m_needed"] is None


def test_civil_defense_deficit_ok_and_missing_honesty():
    """Civil defense checks area deficit, compliance, and missing-input C3 honesty."""
    parcel = _rect_wgs(0, 0, 100, 100)
    bldg = _rect_wgs(20, 20, 70, 50)

    # Missing civil_defense_ratio_pct -> insufficient_data with explicit missing_inputs
    res_missing = solve_underground_space(
        parcel,
        [bldg],
        total_gfa_m2=15000.0,
        parking_per_100m2=1.0,
        min_green_ratio_pct=30.0,
        soil_cover_depth_m=2.0,
        civil_defense_ratio_pct=None,
        analysis_crs="EPSG:32650",
    )
    assert res_missing["civil_defense_audit"]["status"] == "insufficient_data"
    assert res_missing["civil_defense_audit"]["missing_inputs"] == ["civil_defense_ratio_pct"]
    assert res_missing["civil_defense_audit"]["required_civil_defense_m2"] is None
    assert res_missing["status"] == "ok"

    # Deficit: net_basement = 8100 m2, 1 floor needed for 150 stalls -> total_net_basement_area = 8100 m2
    # 10% of 100,000 m2 GFA = 10,000 m2 > 8,100 m2 -> CIVIL_DEFENSE_AREA_DEFICIT
    res_deficit = solve_underground_space(
        parcel,
        [bldg],
        total_gfa_m2=100000.0,
        required_parking_spaces=150,
        min_green_ratio_pct=30.0,
        soil_cover_depth_m=2.0,
        civil_defense_ratio_pct=10.0,
        analysis_crs="EPSG:32650",
    )
    cd = res_deficit["civil_defense_audit"]
    assert cd["status"] == "blocked"
    assert cd["reason_code"] == "CIVIL_DEFENSE_AREA_DEFICIT"
    assert cd["required_civil_defense_m2"] == pytest.approx(10000.0, abs=0.5)
    assert cd["total_net_basement_area_m2"] == pytest.approx(8100.0, abs=2.0)
    assert cd["deficit_m2"] == pytest.approx(1900.0, abs=2.0)
    assert res_deficit["status"] == "blocked"
    assert res_deficit["reason_code"] == "CIVIL_DEFENSE_AREA_DEFICIT"

    # Passing civil defense: 6% of 100,000 = 6,000 m2 <= 8,100 m2
    res_ok = solve_underground_space(
        parcel,
        [bldg],
        total_gfa_m2=100000.0,
        required_parking_spaces=150,
        min_green_ratio_pct=30.0,
        soil_cover_depth_m=2.0,
        civil_defense_ratio_pct=6.0,
        analysis_crs="EPSG:32650",
    )
    assert res_ok["civil_defense_audit"]["status"] == "ok"
    assert res_ok["status"] == "ok"


def test_tod_concourse_checks_and_overlays():
    """TOD concourse enforces corridor_width >= 6.0m, clear_height >= 3.2m, and basement intersection;
    emits all 4 required overlay layers."""
    parcel = _rect_wgs(0, 0, 100, 100)
    bldg = _rect_wgs(20, 20, 70, 50)
    connected_line = _line_wgs([(-20, 50), (30, 50)])
    disconnected_line = _line_wgs([(-30, 50), (-5, 50)])
    station = _point_wgs(-25, 50)

    base_kwargs = dict(
        required_parking_spaces=150,
        min_green_ratio_pct=30.0,
        soil_cover_depth_m=2.0,
        analysis_crs="EPSG:32650",
    )

    # 1. Width < 6.0m -> blocked
    r_narrow = solve_underground_space(
        parcel,
        [bldg],
        tod_concourse={"geometry": connected_line, "corridor_width_m": 5.5, "clear_height_m": 3.5},
        **base_kwargs,
    )
    assert r_narrow["tod_concourse_audit"]["status"] == "blocked"
    assert r_narrow["tod_concourse_audit"]["reason_code"] == "TOD_CONCOURSE_NONCOMPLIANT"
    assert r_narrow["status"] == "blocked"
    assert r_narrow["reason_code"] == "TOD_CONCOURSE_NONCOMPLIANT"

    # 2. Clear height < 3.2m -> blocked
    r_low = solve_underground_space(
        parcel,
        [bldg],
        tod_concourse={"geometry": connected_line, "corridor_width_m": 6.5, "clear_height_m": 3.0},
        **base_kwargs,
    )
    assert r_low["tod_concourse_audit"]["status"] == "blocked"
    assert r_low["tod_concourse_audit"]["reason_code"] == "TOD_CONCOURSE_NONCOMPLIANT"

    # 3. Disconnected from basement -> blocked
    r_disc = solve_underground_space(
        parcel,
        [bldg],
        tod_concourse={"geometry": disconnected_line, "corridor_width_m": 7.0, "clear_height_m": 3.6},
        **base_kwargs,
    )
    assert r_disc["tod_concourse_audit"]["status"] == "blocked"
    assert r_disc["tod_concourse_audit"]["intersects_basement"] is False
    assert r_disc["tod_concourse_audit"]["reason_code"] == "TOD_CONCOURSE_NONCOMPLIANT"

    # 4. Valid TOD concourse with station_point -> ok + all 4 overlay layers present
    r_ok = solve_underground_space(
        parcel,
        [bldg],
        tod_concourse={
            "geometry": connected_line,
            "corridor_width_m": 7.0,
            "clear_height_m": 3.5,
            "station_point": station,
        },
        **base_kwargs,
    )
    assert r_ok["tod_concourse_audit"]["status"] == "ok"
    assert r_ok["tod_concourse_audit"]["intersects_basement"] is True
    assert r_ok["tod_concourse_audit"]["station_distance_m"] == pytest.approx(5.0, abs=0.1)
    assert r_ok["status"] == "ok"

    layers = {f["properties"]["layer"] for f in r_ok["overlay_geojson"]["features"]}
    assert layers == {
        "basement_envelope",
        "over_slab_green_zone",
        "natural_soil_zone",
        "tod_concourse",
    }

    # 5. Omitted TOD concourse -> not_applicable
    r_none = solve_underground_space(parcel, [bldg], **base_kwargs)
    assert r_none["tod_concourse_audit"]["status"] == "not_applicable"


def test_missing_demand_and_green_target_c3_honesty_and_exclusions():
    """Never fabricates 0 for missing demand/green targets; subtracts heritage & water exclusions;
    supports custom soil_cover_credit_table and Shapely Polygon footprints."""
    parcel = _rect_wgs(0, 0, 100, 100)
    bldg_shapely = _rect_wgs_shapely(20, 20, 60, 50)
    heritage = _rect_wgs(5, 5, 25, 25)  # 20x20 = 400 m2 inside 90x90 basement
    water = _rect_wgs(85, 5, 95, 95)    # 10x90 = 900 m2 inside 90x90 basement

    res = solve_underground_space(
        parcel,
        [bldg_shapely],
        protected_heritage_locks=[heritage],
        water_blueline=[water],
        soil_cover_depth_m=1.2,
        soil_cover_credit_table=[
            {"min_depth_m": 2.5, "credit": 1.0},
            {"min_depth_m": 1.0, "credit": 0.6},
            {"min_depth_m": 0.0, "credit": 0.0},
        ],
        analysis_crs="EPSG:32650",
    )
    assert res["status"] == "insufficient_data"
    assert res["parking_audit"]["status"] == "insufficient_data"
    assert res["parking_audit"]["required_parking_spaces"] is None
    assert res["green_audit"]["status"] == "insufficient_data"
    assert res["green_audit"]["missing_inputs"] == ["min_green_ratio_pct"]
    assert res["green_audit"]["soil_cover_credit"] == 0.6
    assert res["green_audit"]["effective_green_ratio_pct"] is not None
    # 8100 - 400 - 900 = 6800 m2
    assert res["envelope"]["net_basement_area_m2"] == pytest.approx(6800.0, abs=2.0)
    assert res["envelope"]["excluded_area_m2"] == pytest.approx(1300.0, abs=2.0)

    # Explicit basement_footprint overrides setback
    explicit_bsmt = _rect_wgs(10, 10, 60, 60)  # 50x50 = 2500 m2
    res_exp = solve_underground_space(
        parcel,
        [bldg_shapely],
        basement_footprint=explicit_bsmt,
        required_parking_spaces=50,
        min_green_ratio_pct=30.0,
        analysis_crs="EPSG:32650",
    )
    assert res_exp["envelope"]["used_explicit_basement_footprint"] is True
    assert res_exp["envelope"]["net_basement_area_m2"] == pytest.approx(2500.0, abs=1.0)
    assert res_exp["status"] == "ok"

    # Direct metric call to soil_cover_green_audit helper
    direct = soil_cover_green_audit(
        Polygon([(0, 0), (100, 0), (100, 100), (0, 100)]),
        Polygon([(10, 10), (50, 10), (50, 50), (10, 50)]),
        Polygon([(5, 5), (95, 5), (95, 95), (5, 95)]),
        soil_cover_depth_m=3.2,
        min_green_ratio_pct=35.0,
    )
    assert direct["soil_cover_credit"] == 1.0
    assert direct["status"] == "ok"


@pytest.mark.parametrize(
    "bad_kwargs",
    [
        {"total_gfa_m2": True},
        {"total_gfa_m2": -100.0},
        {"total_gfa_m2": float("nan")},
        {"required_parking_spaces": False},
        {"required_parking_spaces": -5},
        {"parking_per_100m2": float("inf")},
        {"basement_setback_m": -1.0},
        {"core_mep_ratio": 1.0},
        {"core_mep_ratio": -0.1},
        {"max_basement_levels": 0},
        {"max_basement_levels": True},
        {"soil_cover_depth_m": -0.5},
        {"green_share_natural": 1.5},
        {"green_share_over_slab": -0.1},
        {"min_green_ratio_pct": 105.0},
        {"civil_defense_ratio_pct": -2.0},
        {"analysis_crs": 32650},
    ],
)
def test_invalid_numeric_and_bool_inputs_raise_value_error(bad_kwargs: dict):
    parcel = _rect_wgs(0, 0, 100, 100)
    with pytest.raises(ValueError):
        solve_underground_space(parcel, [], **bad_kwargs)


def test_underground_space_store_persistence_duplicate_409_and_readonly_sha256(tmp_path: Path):
    """UndergroundSpaceStore persists in harness-proposals.duckdb, guards duplicate study_id with 409,
    and guarantees 0-byte SHA-256 immutability on list_studies / get_study reads."""
    project_id = "proj_l6c_store"
    store = UndergroundSpaceStore(tmp_path, project_id)
    db_file = tmp_path / "harness-proposals.duckdb"

    # 1. Reads on empty dir create no file
    assert store.list_studies() == []
    assert store.get_study("ugs_missing") is None
    assert not db_file.exists()

    # 2. Existing DuckDB without underground_space_studies table: reads keep SHA-256 0-byte unchanged
    PlanningConditionsLedgerStore(tmp_path, project_id).save_draft(
        conditions={"min_green_ratio_pct": 30.0},
        note="seed db",
    )
    assert db_file.exists()
    sha_before_missing_table = _file_sha256(db_file)
    assert store.list_studies() == []
    assert store.get_study("ugs_missing") is None
    assert _file_sha256(db_file) == sha_before_missing_table

    # 3. Save real underground study
    parcel = _rect_wgs(0, 0, 100, 100)
    result = solve_underground_space(
        parcel,
        [_rect_wgs(20, 20, 70, 50)],
        required_parking_spaces=150,
        min_green_ratio_pct=30.0,
        soil_cover_depth_m=2.0,
        analysis_crs="EPSG:32650",
    )
    saved = store.save_study(
        study_id="ugs_study_001",
        title="方案A地下车库评估",
        request_payload={"required_parking_spaces": 150, "soil_cover_depth_m": 2.0},
        result=result,
        note="初稿存档",
    )
    assert saved["study_id"] == "ugs_study_001"
    assert saved["status"] == "ok"

    # 4. Duplicate study_id -> StoreError 409 DUPLICATE_STUDY_ID
    with pytest.raises(StoreError) as exc_info:
        store.save_study(
            study_id="ugs_study_001",
            request_payload={"required_parking_spaces": 150},
            result=result,
        )
    assert exc_info.value.code == "DUPLICATE_STUDY_ID"
    assert exc_info.value.status_code == 409

    # 5. Read-only SHA-256 immutability after save
    sha_after_save = _file_sha256(db_file)
    listed = store.list_studies()
    assert len(listed) == 1
    assert listed[0]["study_id"] == "ugs_study_001"
    fetched = store.get_study("ugs_study_001")
    assert fetched is not None
    assert fetched["result"]["status"] == "ok"
    assert fetched["request"]["soil_cover_depth_m"] == 2.0
    assert _file_sha256(db_file) == sha_after_save
    assert not math.isnan(fetched["result"]["green_audit"]["effective_green_ratio_pct"])

    # 6. Project isolation in shared folder
    other_store = UndergroundSpaceStore(tmp_path, "proj_l6c_other")
    assert other_store.list_studies() == []
    assert other_store.get_study("ugs_study_001") is None


def test_unrounded_green_boundary_locked_direct_parking_clamp_and_edge_cases(tmp_path: Path):
    """Unrounded green ratio 34.996% < 35.0% must still block; locked parking_per_100m2 clamps
    looser direct required_parking_spaces; civil_defense with missing total_gfa_m2 returns insufficient_data;
    TOD concourse rejects invalid dims and marks missing dims insufficient_data."""
    # Unrounded comparison: parcel 100x100 = 10,000 m2, no basement, natural_soil = open_area.
    # Want natural_soil * 0.85 / 10000 * 100 = 34.996% => natural_soil = 4117.176 m2 => bldg = 5882.824 m2
    # Rectangle 100 x 58.82824 => open = 4117.176 => raw green = 34.996% (rounds to 35.00%!)
    unrounded_audit = soil_cover_green_audit(
        Polygon([(0, 0), (100, 0), (100, 100), (0, 100)]),
        Polygon([(0, 0), (100, 0), (100, 58.82824), (0, 58.82824)]),
        None,
        min_green_ratio_pct=35.0,
    )
    assert unrounded_audit["status"] == "blocked"
    assert unrounded_audit["reason_code"] == "UNDERGROUND_ERODED_GREEN_RATIO"
    assert unrounded_audit["green_ratio_deficit_pct"] > 0.0

    # Locked parking_per_100m2 hard-clamps looser direct required_parking_spaces when total_gfa_m2 is present
    pid = "proj_l6c_clamp"
    PlanningConditionsLedgerStore(tmp_path, pid).lock_conditions(
        conditions={"parking_per_100m2": 1.0},
        locked_by="human_ui",
    )
    parcel = _rect_wgs(0, 0, 100, 100)
    res_clamped = solve_underground_space(
        parcel,
        [],
        total_gfa_m2=20000.0,
        required_parking_spaces=50,  # looser than locked 200
        min_green_ratio_pct=30.0,
        soil_cover_depth_m=2.0,
        project_dir=tmp_path,
        project_id=pid,
        analysis_crs="EPSG:32650",
    )
    assert res_clamped["parking_audit"]["required_parking_spaces"] == 200
    assert "required_parking_spaces" in res_clamped["locked_conditions_meta"]["clamped_fields"]

    # Civil defense ratio given without total_gfa_m2 -> insufficient_data (missing total_gfa_m2)
    res_cd_no_gfa = solve_underground_space(
        parcel,
        [],
        required_parking_spaces=100,
        min_green_ratio_pct=30.0,
        soil_cover_depth_m=2.0,
        civil_defense_ratio_pct=6.0,
        analysis_crs="EPSG:32650",
    )
    assert res_cd_no_gfa["civil_defense_audit"]["status"] == "insufficient_data"
    assert res_cd_no_gfa["civil_defense_audit"]["missing_inputs"] == ["total_gfa_m2"]
    assert res_cd_no_gfa["status"] == "insufficient_data"
    assert res_cd_no_gfa["overall_status"] == "insufficient_data"
    assert res_cd_no_gfa["reason_code"] == "MISSING_CIVIL_DEFENSE_INPUTS"

    # TOD concourse missing clear_height_m -> insufficient_data; negative corridor_width_m -> ValueError
    connected = _line_wgs([(-20, 50), (30, 50)])
    res_tod_missing = solve_underground_space(
        parcel,
        [],
        required_parking_spaces=100,
        min_green_ratio_pct=30.0,
        soil_cover_depth_m=2.0,
        tod_concourse={"geometry": connected, "corridor_width_m": 7.0},
        analysis_crs="EPSG:32650",
    )
    assert res_tod_missing["tod_concourse_audit"]["status"] == "insufficient_data"
    assert res_tod_missing["tod_concourse_audit"]["missing_inputs"] == ["tod_concourse.clear_height_m"]
    assert res_tod_missing["status"] == "insufficient_data"
    assert res_tod_missing["overall_status"] == "insufficient_data"
    assert res_tod_missing["reason_code"] == "MISSING_TOD_CONCOURSE_DIMENSIONS"

    with pytest.raises(ValueError):
        solve_underground_space(
            parcel,
            [],
            tod_concourse={"geometry": connected, "corridor_width_m": -1.0, "clear_height_m": 3.5},
        )


def test_c3_overall_status_rollup_partial_missing_active_audits():
    """Issue #1: Missing parking demand, missing green target, active civil defense with missing GFA,
    or supplied TOD concourse with missing dims must NOT roll up to overall 'ok'."""
    parcel = _rect_wgs(0, 0, 100, 100)
    bldg = _rect_wgs(20, 20, 70, 50)

    # 1. Partial missing parking (green passes, parking insufficient_data) -> overall insufficient_data
    res_no_parking = solve_underground_space(
        parcel,
        [bldg],
        min_green_ratio_pct=30.0,
        soil_cover_depth_m=2.0,
        analysis_crs="EPSG:32650",
    )
    assert res_no_parking["green_audit"]["status"] == "ok"
    assert res_no_parking["parking_audit"]["status"] == "insufficient_data"
    assert res_no_parking["status"] == "insufficient_data"
    assert res_no_parking["overall_status"] == "insufficient_data"
    assert res_no_parking["reason_code"] == "MISSING_PARKING_DEMAND_INPUTS"

    # 2. Partial missing green target (parking passes, green insufficient_data) -> overall insufficient_data
    res_no_green = solve_underground_space(
        parcel,
        [bldg],
        required_parking_spaces=120,
        soil_cover_depth_m=2.0,
        analysis_crs="EPSG:32650",
    )
    assert res_no_green["parking_audit"]["status"] == "ok"
    assert res_no_green["green_audit"]["status"] == "insufficient_data"
    assert res_no_green["status"] == "insufficient_data"
    assert res_no_green["overall_status"] == "insufficient_data"
    assert res_no_green["reason_code"] == "MISSING_MIN_GREEN_RATIO_TARGET"

    # 3. Blocked takes precedence over active insufficient_data
    res_blocked_over_insuff = solve_underground_space(
        parcel,
        [bldg],
        required_parking_spaces=1000,  # exceeds max_basement_levels=3
        soil_cover_depth_m=2.0,        # min_green_ratio_pct missing -> insufficient_data
        analysis_crs="EPSG:32650",
    )
    assert res_blocked_over_insuff["parking_audit"]["status"] == "blocked"
    assert res_blocked_over_insuff["green_audit"]["status"] == "insufficient_data"
    assert res_blocked_over_insuff["status"] == "blocked"
    assert res_blocked_over_insuff["reason_code"] == "BASEMENT_LEVELS_EXCEEDED"


def test_soil_cover_remedy_ceil_roundtrip_tiny_deficit_and_nonpositive_gain():
    """Issue #2: basement_shrink_m2_needed rounds UP so analytical roundtrip always restores target;
    tiny blocked deficits stay strictly > 0; custom min_soil_depth_m_needed never rounds downward;
    green_share_natural <= green_share_over_slab * credit cleanly returns basement_shrink_m2_needed=None."""
    parcel = Polygon([(0, 0), (100, 0), (100, 100), (0, 100)])  # 10,000 m2
    bldg = Polygon([(15, 25), (85, 25), (85, 75), (15, 75)])    # 3,500 m2
    bsmt = Polygon([(5, 5), (95, 5), (95, 95), (5, 95)])        # 8,100 m2; nat=1900, over_slab=4600

    # 1. Construct case where raw_shrink = 100.004 m2 -> round(raw, 2) would round DOWN to 100.00!
    # At depth=0.5m (credit=0.0), natural_eff = 1900*0.85 = 1615.0; marginal_gain = 0.85
    # target_green_m2 = 1615.0 + 100.004 * 0.85 = 1700.0034 => target_pct = 17.000034%
    target_pct = (1615.0 + 100.004 * 0.85) / 10000.0 * 100.0
    audit = soil_cover_green_audit(
        parcel,
        bldg,
        bsmt,
        soil_cover_depth_m=0.5,
        min_green_ratio_pct=target_pct,
    )
    assert audit["status"] == "blocked"
    shrink = audit["basement_shrink_m2_needed"]
    assert shrink is not None
    assert shrink == pytest.approx(100.01, abs=1e-9)
    # Analytical roundtrip using reported shrink MUST satisfy >= target_pct - 1e-9
    restored_eff_pct = (
        ((audit["natural_soil_area_m2"] + shrink) * 0.85 + (audit["over_slab_area_m2"] - shrink) * 0.80 * 0.0)
        / audit["parcel_area_m2"]
        * 100.0
    )
    assert restored_eff_pct >= target_pct - 1e-9

    # 2. Tiny blocked deficit (1e-5%) must still report green_ratio_deficit_pct > 0.0
    tiny_target_pct = 16.15 + 1e-5
    tiny_audit = soil_cover_green_audit(
        parcel,
        bldg,
        bsmt,
        soil_cover_depth_m=0.5,
        min_green_ratio_pct=tiny_target_pct,
    )
    assert tiny_audit["status"] == "blocked"
    assert tiny_audit["green_ratio_deficit_pct"] is not None
    assert tiny_audit["green_ratio_deficit_pct"] > 0.0

    # 3. Custom tier depth 1.2344 must NOT round downward to 1.234 (which would fail tier lookup)
    custom_table = [
        {"min_depth_m": 0.0, "credit": 0.0},
        {"min_depth_m": 1.2344, "credit": 0.75},
    ]
    tier_audit = soil_cover_green_audit(
        parcel,
        bldg,
        bsmt,
        soil_cover_depth_m=0.5,
        soil_cover_credit_table=custom_table,
        min_green_ratio_pct=35.0,
    )
    assert tier_audit["status"] == "blocked"
    needed_depth = tier_audit["min_soil_depth_m_needed"]
    assert needed_depth is not None
    assert needed_depth >= 1.2344
    # Re-evaluating at needed_depth MUST restore status == "ok"
    restored_depth_audit = soil_cover_green_audit(
        parcel,
        bldg,
        bsmt,
        soil_cover_depth_m=needed_depth,
        soil_cover_credit_table=custom_table,
        min_green_ratio_pct=35.0,
    )
    assert restored_depth_audit["status"] == "ok"

    # 4. Non-positive marginal gain (green_share_natural <= green_share_over_slab * credit) -> shrink is None
    no_gain_audit = soil_cover_green_audit(
        parcel,
        bldg,
        bsmt,
        soil_cover_depth_m=3.0,  # credit = 1.0
        green_share_natural=0.70,
        green_share_over_slab=0.80,  # 0.70 <= 0.80 * 1.0 -> shrinking basement loses green area
        min_green_ratio_pct=60.0,
    )
    assert no_gain_audit["status"] == "blocked"
    assert no_gain_audit["basement_shrink_m2_needed"] is None


def test_max_basement_levels_b1_to_b4_bounds():
    """Issue #3: Enforce B1..B4 upper bound (MAX_ALLOWED_BASEMENT_LEVELS == 4)."""
    assert MAX_ALLOWED_BASEMENT_LEVELS == 4
    parcel = _rect_wgs(0, 0, 100, 100)

    # max_basement_levels=4 succeeds
    res4 = solve_underground_space(
        parcel,
        [],
        required_parking_spaces=700,
        max_basement_levels=4,
        min_green_ratio_pct=30.0,
        soil_cover_depth_m=2.0,
        analysis_crs="EPSG:32650",
    )
    assert res4["parking_audit"]["max_basement_levels"] == 4
    assert res4["parking_audit"]["required_levels"] == 4
    assert res4["status"] == "ok"

    # max_basement_levels=5 raises ValueError
    with pytest.raises(ValueError):
        solve_underground_space(
            parcel,
            [],
            required_parking_spaces=100,
            max_basement_levels=5,
            analysis_crs="EPSG:32650",
        )


def test_multipolygon_per_part_inscribed_width_and_linear_water_blueline():
    """Issue #4: MultiPolygon computes per-part width & stall efficiency (wide 20x20 + narrow 12x200 wing);
    LineString water_blueline genuinely carves/splits basement instead of being a 1D no-op."""
    # 1. MultiPolygon explicit basement: Part A = 20x20m (wide, 400m2 -> usable 328m2 -> floor(328/35)=9)
    #    Part B = 12x200m (narrow, 2400m2 -> usable 1968m2 -> floor(1968/44)=44); total = 53 stalls
    parcel = _rect_wgs(0, 0, 260, 220)
    wide_part = _rect_wgs_shapely(10, 10, 30, 30)     # 20m x 20m
    narrow_wing = _rect_wgs_shapely(40, 10, 52, 210)  # 12m x 200m
    multi_bsmt = mapping(MultiPolygon([wide_part, narrow_wing]))

    res_mp = solve_underground_space(
        parcel,
        [],
        basement_footprint=multi_bsmt,
        required_parking_spaces=50,
        core_mep_ratio=0.18,
        min_green_ratio_pct=30.0,
        soil_cover_depth_m=2.0,
        analysis_crs="EPSG:32650",
    )
    assert res_mp["envelope"]["inscribed_width_m"] == pytest.approx(12.0, abs=0.1)
    assert res_mp["envelope"]["is_narrow_layout"] is True
    assert "NARROW_BASEMENT_LAYOUT_WARNING" in res_mp["warnings"]
    assert res_mp["parking_audit"]["stalls_per_floor"] == 9 + 44

    # 2. LineString water_blueline bisecting a 50m x 100m parcel along x=25:
    #    With basement_setback_m=5.0, raw basement is 40m x 90m (x in [5, 45]).
    #    Water centerline at x=25 buffered by 5.0m removes a 10m x 90m strip (x in [20, 30]),
    #    leaving two 15m x 90m narrow halves (inscribed_width=15m < 16.5m, excluded=900 m2)!
    bisected_parcel = _rect_wgs(0, 0, 50, 100)
    river_line = _line_wgs([(25, -10), (25, 110)])
    res_river = solve_underground_space(
        bisected_parcel,
        [],
        water_blueline=river_line,
        basement_setback_m=5.0,
        required_parking_spaces=40,
        min_green_ratio_pct=30.0,
        soil_cover_depth_m=2.0,
        analysis_crs="EPSG:32650",
    )
    assert res_river["envelope"]["excluded_area_m2"] == pytest.approx(900.0, abs=5.0)
    assert res_river["envelope"]["net_basement_area_m2"] == pytest.approx(2700.0, abs=5.0)
    assert res_river["envelope"]["inscribed_width_m"] == pytest.approx(15.0, abs=0.15)
    assert res_river["envelope"]["is_narrow_layout"] is True
    assert "NARROW_BASEMENT_LAYOUT_WARNING" in res_river["warnings"]


def test_store_corrupt_json_and_strict_limit_validation(tmp_path: Path):
    """Issue #5: Corrupt JSON in DuckDB raises StoreError(500) in get_study and is skipped cleanly
    in list_studies; invalid limits raise StoreError('INVALID_LIMIT', status_code=400)."""
    project_id = "proj_l6c_corrupt"
    store = UndergroundSpaceStore(tmp_path, project_id)
    parcel = _rect_wgs(0, 0, 100, 100)
    valid_res = solve_underground_space(
        parcel,
        [],
        required_parking_spaces=100,
        min_green_ratio_pct=30.0,
        soil_cover_depth_m=2.0,
        analysis_crs="EPSG:32650",
    )
    store.save_study(
        study_id="ugs_good_01",
        request_payload={"required_parking_spaces": 100},
        result=valid_res,
    )
    store.save_study(
        study_id="ugs_bad_01",
        request_payload={"required_parking_spaces": 100},
        result=valid_res,
    )

    # Corrupt one row directly in harness-proposals.duckdb
    db_file = tmp_path / "harness-proposals.duckdb"
    con = duckdb.connect(str(db_file))
    try:
        con.execute(
            "UPDATE underground_space_studies SET result_json = '{not-valid-json' WHERE study_id = 'ugs_bad_01'"
        )
    finally:
        con.close()

    # list_studies skips the corrupt row without crashing and keeps the valid row
    listed = store.list_studies(limit=10)
    assert [row["study_id"] for row in listed] == ["ugs_good_01"]

    # get_study on corrupt row raises deterministic StoreError(CORRUPT_STUDY_RECORD, 500)
    with pytest.raises(StoreError) as exc_corrupt:
        store.get_study("ugs_bad_01")
    assert exc_corrupt.value.code == "CORRUPT_STUDY_RECORD"
    assert exc_corrupt.value.status_code == 500

    # Strict limit validation
    for bad_limit in (float("nan"), float("inf"), "abc", 1.5, True, False, 0, -3, None):
        with pytest.raises(StoreError) as exc_lim:
            store.list_studies(limit=bad_limit)  # type: ignore[arg-type]
        assert exc_lim.value.code == "INVALID_LIMIT"
        assert exc_lim.value.status_code == 400


def test_locked_only_green_does_not_falsely_clamp_direct_parking_spaces(tmp_path: Path):
    """Issue #6: Locking ONLY min_green_ratio_pct must NOT falsely clamp explicit
    required_parking_spaces using caller's unlocked parking_per_100m2."""
    pid = "proj_l6c_green_only_lock"
    PlanningConditionsLedgerStore(tmp_path, pid).lock_conditions(
        conditions={"min_green_ratio_pct": 25.0},
        locked_by="human_ui",
    )
    parcel = _rect_wgs(0, 0, 100, 100)
    res = solve_underground_space(
        parcel,
        [],
        total_gfa_m2=20000.0,
        parking_per_100m2=1.0,
        required_parking_spaces=50,
        soil_cover_depth_m=2.0,
        project_dir=tmp_path,
        project_id=pid,
        analysis_crs="EPSG:32650",
    )
    assert res["locked_conditions_meta"]["locked_active"] is True
    assert res["parking_audit"]["required_parking_spaces"] == 50
    assert "required_parking_spaces" not in res["locked_conditions_meta"]["clamped_fields"]
    assert res["status"] == "ok"


def test_direct_soil_cover_nan_geometry_and_non_monotonic_credit_table_raise_value_error():
    """Minor #7 & #8: NaN/non-geometry inputs to soil_cover_green_audit raise ValueError (not GEOSException);
    non-monotonic custom soil_cover_credit_table raises ValueError."""
    valid_parcel = Polygon([(0, 0), (100, 0), (100, 100), (0, 100)])
    nan_poly = Polygon([(0, 0), (100, 0), (100, float("nan")), (0, 100), (0, 0)])

    with pytest.raises(ValueError):
        soil_cover_green_audit(nan_poly, None, None, min_green_ratio_pct=30.0)

    with pytest.raises(ValueError):
        soil_cover_green_audit(valid_parcel, nan_poly, None, min_green_ratio_pct=30.0)

    with pytest.raises(ValueError):
        soil_cover_green_audit("not_a_geometry", None, None)  # type: ignore[arg-type]

    # Non-monotonic schedule: deeper 2.0m has lower credit (0.4) than shallower 0.6m (0.6)
    non_monotonic = [
        {"min_depth_m": 0.6, "credit": 0.6},
        {"min_depth_m": 2.0, "credit": 0.4},
    ]
    with pytest.raises(ValueError):
        soil_cover_green_audit(
            valid_parcel,
            None,
            None,
            soil_cover_depth_m=1.5,
            soil_cover_credit_table=non_monotonic,
            min_green_ratio_pct=30.0,
        )

    with pytest.raises(ValueError):
        solve_underground_space(
            _rect_wgs(0, 0, 100, 100),
            [],
            soil_cover_credit_table=non_monotonic,
            analysis_crs="EPSG:32650",
        )


