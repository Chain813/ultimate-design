"""TDD tests for L6-B Task 1: Multi-parcel unit capacity transmission (FAR transfer)
and semantic road-network / parcel subdivision operators.
"""
from __future__ import annotations

from hashlib import sha256
import math

import pytest

from desktop.backend.harness_district import (
    DistrictCapacityTransferStore,
    NetworkSubdivisionStore,
    apply_intersection_sight_chamfer,
    connect_dead_end_road,
    solve_district_capacity_transfer,
    subdivide_or_merge_parcels,
    widen_road_and_deduct_parcels,
)
from desktop.backend.harness_planning.conditions_ledger import PlanningConditionsLedgerStore
from desktop.backend.harness_sp1.store import StoreError

PID = "l6b_district_site"

# Approximate local WGS-84 helpers near Chengdu (104.08E, 30.67N)
# At lat=30.67N: 1 deg lat ≈ 110,860 m, 1 deg lon ≈ 95,700 m
_LON0 = 104.0800
_LAT0 = 30.6700
_M_PER_LON = 95700.0
_M_PER_LAT = 110860.0


def _pt(x_m: float, y_m: float) -> list[float]:
    return [round(_LON0 + x_m / _M_PER_LON, 7), round(_LAT0 + y_m / _M_PER_LAT, 7)]


def _rect(x0: float, y0: float, x1: float, y1: float) -> dict:
    return {
        "type": "Polygon",
        "coordinates": [[
            _pt(x0, y0),
            _pt(x1, y0),
            _pt(x1, y1),
            _pt(x0, y1),
            _pt(x0, y0),
        ]],
    }


def _line(*pts_m: tuple[float, float]) -> dict:
    return {
        "type": "LineString",
        "coordinates": [_pt(x, y) for x, y in pts_m],
    }


@pytest.fixture
def project_dir_with_sentinel(tmp_path):
    folder = tmp_path / PID
    folder.mkdir(parents=True, exist_ok=True)
    ws = folder / "workspace.duckdb"
    ws.write_bytes(b"workspace-immutable-sentinel-l6b")
    ws_sha = sha256(ws.read_bytes()).hexdigest()
    yield folder
    assert sha256(ws.read_bytes()).hexdigest() == ws_sha


def test_far_transfer_conserves_unit_gfa_and_respects_l6a_locked_ceiling(project_dir_with_sentinel):
    folder = project_dir_with_sentinel

    # Lock L6-A planning condition max_far = 3.5 so receiving TOD bonus cannot breach statutory cap
    ledger = PlanningConditionsLedgerStore(folder, PID)
    ledger.lock_conditions(
        conditions={"max_far": 3.5, "max_height_m": 80.0},
        note="Statutory unit ceiling",
        locked_by="human_ui",
    )
    proposals_db = folder / "harness-proposals.duckdb"
    db_sha_before = sha256(proposals_db.read_bytes()).hexdigest()

    parcels = [
        {
            "parcel_id": "P_HIST",
            "geometry": _rect(0, 0, 100, 100),
            "area_m2": 10000.0,
            "landuse_code": "R2",
            "base_far": 2.0,
            "max_far": 1.0,
            "min_far": 0.8,
            "max_height_m": 18.0,
            "role": "sending",
            "achievable_gfa_m2": 10000.0,
            "protected_heritage": True,
        },
        {
            "parcel_id": "P_TOD_1",
            "geometry": _rect(120, 0, 180, 100),
            "area_m2": 6000.0,
            "landuse_code": "R2",
            "base_far": 2.5,
            "max_far": 3.2,
            "min_far": 1.5,
            "max_height_m": 80.0,
            "role": "receiving",
            "transit_tod_bonus_far": 0.8,  # 3.2 + 0.8 = 4.0 -> MUST hard-clamp to locked 3.5
        },
        {
            "parcel_id": "P_TOD_2",
            "geometry": _rect(200, 0, 300, 100),
            "area_m2": 10000.0,
            "landuse_code": "R2",
            "base_far": 2.0,
            "max_far": 3.0,
            "min_far": 1.2,
            "max_height_m": 60.0,
            "role": "receiving",
            "transit_tod_bonus_far": 0.2,  # 3.2 <= locked 3.5 -> preserved
        },
    ]

    # Baseline unit GFA = 20,000 + 15,000 + 20,000 = 55,000 m²
    res = solve_district_capacity_transfer(
        parcels=parcels,
        unit_total_gfa_cap_m2=55000.0,
        transfer_policy="tod_priority",
        project_dir=folder,
        project_id=PID,
        analysis_crs="auto",
    )

    # Read-only solver call must not mutate harness-proposals.duckdb
    assert sha256(proposals_db.read_bytes()).hexdigest() == db_sha_before

    assert res["status"] == "ok"
    assert res["unit_balance_ok"] is True
    assert res["sending_deficit_gfa_m2"] == pytest.approx(10000.0, abs=0.05)
    assert res["total_transferred_gfa_m2"] == pytest.approx(10000.0, abs=0.05)
    assert res["unabsorbed_gfa_m2"] == pytest.approx(0.0, abs=0.05)
    assert res["before_unit_gfa_m2"] == pytest.approx(55000.0, abs=0.05)
    assert res["after_unit_gfa_m2"] == pytest.approx(55000.0, abs=0.05)
    assert res["after_unit_gfa_m2"] <= 55000.0 + 1e-4

    by_id = {p["parcel_id"]: p for p in res["parcels"]}
    assert by_id["P_HIST"]["before_far"] == pytest.approx(2.0, abs=1e-4)
    assert by_id["P_HIST"]["after_far"] == pytest.approx(1.0, abs=1e-4)
    assert by_id["P_HIST"]["transferred_gfa_m2"] == pytest.approx(-10000.0, abs=0.05)

    # P_TOD_1 clamped at locked max_far=3.5 -> max headroom = 6000*(3.5-2.5) = 6,000 m²
    assert by_id["P_TOD_1"]["effective_max_far"] == pytest.approx(3.5, abs=1e-4)
    assert by_id["P_TOD_1"]["after_far"] <= 3.5 + 1e-6
    assert by_id["P_TOD_1"]["transferred_gfa_m2"] == pytest.approx(6000.0, abs=0.05)

    # Remaining 4,000 m² spills over to P_TOD_2 (3.2 ceiling -> after_far = 2.4)
    assert by_id["P_TOD_2"]["transferred_gfa_m2"] == pytest.approx(4000.0, abs=0.05)
    assert by_id["P_TOD_2"]["after_far"] == pytest.approx(2.4, abs=1e-4)

    # L6-A locked metadata present
    meta = res["locked_conditions_meta"]
    assert meta["locked_active"] is True
    assert meta["locked_condition_enforced"] is True
    assert "max_far" in meta["clamped_fields"]
    assert "P_TOD_1" in meta["clamped_parcels"]

    # Overlay layers: sending (amber), receiving (blue), flow arcs (cyan)
    layers = [f["properties"]["layer"] for f in res["overlay_geojson"]["features"]]
    assert "far_transfer_sending" in layers
    assert "far_transfer_receiving" in layers
    assert "far_transfer_arc" in layers
    arcs = [f for f in res["overlay_geojson"]["features"] if f["properties"]["layer"] == "far_transfer_arc"]
    assert all(a["geometry"]["type"] == "LineString" for a in arcs)
    assert len(arcs) == 2

    # Check proportional_headroom and min_height_impact policies also conserve GFA cleanly
    res_prop = solve_district_capacity_transfer(
        parcels=parcels,
        unit_total_gfa_cap_m2=55000.0,
        transfer_policy="proportional_headroom",
        project_dir=folder,
        project_id=PID,
    )
    assert res_prop["status"] == "ok"
    assert res_prop["total_transferred_gfa_m2"] == pytest.approx(10000.0, abs=0.05)
    prop_by_id = {p["parcel_id"]: p for p in res_prop["parcels"]}
    # Headrooms: P_TOD_1 = 6,000 (1/3), P_TOD_2 = 12,000 (2/3)
    assert prop_by_id["P_TOD_1"]["transferred_gfa_m2"] == pytest.approx(10000.0 / 3.0, abs=1.0)
    assert prop_by_id["P_TOD_2"]["transferred_gfa_m2"] == pytest.approx(20000.0 / 3.0, abs=1.0)

    res_mh = solve_district_capacity_transfer(
        parcels=parcels,
        unit_total_gfa_cap_m2=55000.0,
        transfer_policy="min_height_impact",
        project_dir=folder,
        project_id=PID,
    )
    assert res_mh["status"] == "ok"
    assert res_mh["total_transferred_gfa_m2"] == pytest.approx(10000.0, abs=0.05)


def test_far_transfer_blocks_on_traffic_capacity_overflow_and_reports_missing_population():
    parcels = [
        {
            "parcel_id": "S1",
            "geometry": _rect(0, 0, 100, 100),
            "area_m2": 10000.0,
            "landuse_code": "R2",
            "base_far": 2.0,
            "max_far": 1.0,
            "role": "sending",
            "achievable_gfa_m2": 10000.0,
        },
        {
            "parcel_id": "R_COMM",
            "geometry": _rect(120, 0, 220, 100),
            "area_m2": 10000.0,
            "landuse_code": "B1",
            "base_far": 2.0,
            "max_far": 4.0,
            "role": "receiving",
            "transit_tod_bonus_far": 0.5,
        },
    ]

    # Commercial generates 2.20 person-trips / 100 m2 -> baseline_post_send pcu ≈ 15 + 101.54 = 116.54,
    # full transfer pcu ≈ 15 + 152.31 = 167.31 pcu/hr. Cap at 130.0 pcu/hr triggers traffic overflow!
    res = solve_district_capacity_transfer(
        parcels=parcels,
        unit_total_gfa_cap_m2=40000.0,
        population_per_100m2_res=None,
        district_road_capacity_pcu_hr=130.0,
    )
    assert res["traffic_capacity_status"] == "blocked"
    assert res["status"] == "blocked"
    assert res["reason_code"] == "TRAFFIC_CAPACITY_OVERFLOW"
    assert res["traffic_analysis"]["unconstrained_post_transfer_pcu_hr"] > 130.0
    assert res["traffic_analysis"]["post_transfer_pcu_hr"] <= 130.0 + 1e-3

    # C3 honesty: missing population_per_100m2_res strictly returns insufficient_data
    fc = res["facility_capacity"]
    assert fc["status"] == "insufficient_data"
    assert "population_per_100m2_res" in fc["missing_inputs"]
    assert fc["estimated_population"] is None

    # Baseline already above road capacity -> blocked with overflow even at 0 transfer
    res_base_over = solve_district_capacity_transfer(
        parcels=parcels,
        unit_total_gfa_cap_m2=40000.0,
        population_per_100m2_res=3.0,
        district_road_capacity_pcu_hr=50.0,
        supplied_facilities_m2={"public_service_gfa_m2": 5000.0, "public_green_m2": 5000.0},
    )
    assert res_base_over["traffic_capacity_status"] == "blocked"
    assert res_base_over["status"] == "blocked"
    assert res_base_over["reason_code"] == "TRAFFIC_CAPACITY_OVERFLOW"
    assert res_base_over["traffic_analysis"]["post_transfer_pcu_hr"] > 50.0
    assert res_base_over["facility_capacity"]["status"] == "ok"


def test_capacity_transfer_input_validation_and_readonly_store(project_dir_with_sentinel):
    folder = project_dir_with_sentinel
    valid_parcel = {
        "parcel_id": "P1",
        "geometry": _rect(0, 0, 100, 100),
        "area_m2": 10000.0,
        "landuse_code": "R2",
        "base_far": 2.0,
        "max_far": 3.0,
        "role": "receiving",
    }

    with pytest.raises(ValueError):
        solve_district_capacity_transfer([valid_parcel], unit_total_gfa_cap_m2=float("nan"))
    with pytest.raises(ValueError):
        solve_district_capacity_transfer([valid_parcel], unit_total_gfa_cap_m2=float("inf"))
    with pytest.raises(ValueError):
        solve_district_capacity_transfer([valid_parcel], unit_total_gfa_cap_m2=-100.0)
    with pytest.raises(ValueError):
        solve_district_capacity_transfer([valid_parcel], unit_total_gfa_cap_m2=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        solve_district_capacity_transfer(
            [{**valid_parcel, "area_m2": False}],  # type: ignore[dict-item]
            unit_total_gfa_cap_m2=30000.0,
        )
    with pytest.raises(ValueError):
        solve_district_capacity_transfer([valid_parcel], unit_total_gfa_cap_m2=30000.0, transfer_policy="bogus")

    # Store read-only preservation when DB does not exist yet
    store = DistrictCapacityTransferStore(folder, PID)
    db_path = folder / "harness-proposals.duckdb"
    assert not db_path.exists()
    assert store.list_transfers() == []
    with pytest.raises(StoreError):
        store.get_transfer("nonexistent_id")
    assert not db_path.exists()

    # Read-only preservation when DB exists without district_capacity_transfers table
    PlanningConditionsLedgerStore(folder, PID).save_draft(conditions={"max_far": 3.0})
    sha_before = sha256(db_path.read_bytes()).hexdigest()
    assert store.list_transfers() == []
    with pytest.raises(StoreError):
        store.get_transfer("missing_tx")
    assert sha256(db_path.read_bytes()).hexdigest() == sha_before

    # Write + round-trip read
    res = solve_district_capacity_transfer([valid_parcel], unit_total_gfa_cap_m2=30000.0)
    saved = store.save_transfer(
        title="TOD Unit Capacity Transfer Draft",
        request_payload={"unit_total_gfa_cap_m2": 30000.0},
        result=res,
    )
    assert saved["transfer_id"].startswith("cap_")
    listed = store.list_transfers()
    assert len(listed) == 1
    assert listed[0]["transfer_id"] == saved["transfer_id"]
    fetched = store.get_transfer(saved["transfer_id"])
    assert fetched["result"]["status"] == "ok"


def test_dead_end_road_connector_improves_meshedness_and_blocks_heritage_collision():
    # U-shape perimeter (West, North, East) + dead-end stub branching east from West midpoint
    roads = [
        {"road_ref": "R_WEST", "geometry": _line((0, 0), (0, 200))},
        {"road_ref": "R_NORTH", "geometry": _line((0, 200), (200, 200))},
        {"road_ref": "R_EAST", "geometry": _line((200, 0), (200, 200))},
        {"road_ref": "R_STUB", "geometry": _line((0, 100), (120, 100))},
    ]

    res = connect_dead_end_road(
        roads=roads,
        target_road_ref="R_STUB",
        connect_to_road_ref="R_EAST",
        new_width_m=12.0,
        analysis_crs="auto",
    )
    assert res["status"] == "ok"
    assert res["reason_code"] == "OK"
    assert res["operator_rev"]
    assert res["after"]["dead_end_count"] == res["before"]["dead_end_count"] - 1
    assert res["after"]["intersection_count"] == res["before"]["intersection_count"] + 1
    assert res["after"]["meshedness_alpha"] is not None
    assert res["before"]["meshedness_alpha"] is not None
    assert res["after"]["meshedness_alpha"] > res["before"]["meshedness_alpha"]
    assert res["after"]["road_density_km_per_km2"] > res["before"]["road_density_km_per_km2"]
    assert res["delta"]["road_length_added_m"] == pytest.approx(80.0, abs=1.0)
    assert any(
        f["properties"]["layer"] == "dead_end_connector"
        for f in res["overlay_geojson"]["features"]
    )

    # Heritage protected lock directly across the connector path (x ∈ [145, 175], y ∈ [85, 115])
    heritage_lock = {
        "lock_ref": "HERITAGE_COURTYARD_01",
        "geometry": _rect(145, 85, 175, 115),
    }
    blocked = connect_dead_end_road(
        roads=roads,
        target_road_ref="R_STUB",
        connect_to_road_ref="R_EAST",
        new_width_m=12.0,
        protected_locks=[heritage_lock],
    )
    assert blocked["status"] == "blocked"
    assert blocked["reason_code"] == "PROTECTED_LOCK_COLLISION"
    assert len(blocked["collisions"]) == 1
    assert blocked["collisions"][0]["lock_ref"] == "HERITAGE_COURTYARD_01"

    # Degenerate small graph where 2V - 5 <= 0 (1 straight road -> V=2, 2V-5=-1)
    tiny_roads = [
        {"road_ref": "R1", "geometry": _line((0, 0), (50, 0))},
    ]
    tiny_res = connect_dead_end_road(tiny_roads, target_road_ref="R1")
    assert tiny_res["before"]["meshedness_alpha"] is None
    assert tiny_res["status"] == "insufficient_data"


def test_road_widening_chamfer_and_area_conserving_parcel_split_merge():
    # 1. Road widening & parcel deduction
    road = _line((0, 0), (150, 0))
    parcels = [
        {"parcel_id": "NORTH_LOT", "geometry": _rect(20, 6, 120, 86)},   # 100m x 80m = 8000 m²
        {"parcel_id": "SOUTH_LOT", "geometry": _rect(20, -66, 120, -6)},  # 100m x 60m = 6000 m²
    ]
    widen_res = widen_road_and_deduct_parcels(
        road_geom=road,
        parcels=parcels,
        existing_width_m=12.0,
        proposed_width_m=24.0,
        min_buildable_area_m2=400.0,
    )
    assert widen_res["status"] == "ok"
    assert widen_res["area_conservation_error_m2"] <= 0.01
    for p in widen_res["parcels"]:
        assert p["deducted_area_m2"] == pytest.approx(600.0, abs=5.0)
        assert abs(p["before_area_m2"] - (p["remaining_area_m2"] + p["deducted_area_m2"])) <= 0.01

    # Widening pushes a tiny parcel below min_buildable_area_m2 -> blocked
    tiny_parcel = [{"parcel_id": "TINY_LOT", "geometry": _rect(20, 6, 40, 26)}]  # ~400 m² before widening
    widen_blocked = widen_road_and_deduct_parcels(
        road_geom=road,
        parcels=tiny_parcel,
        existing_width_m=12.0,
        proposed_width_m=24.0,
        min_buildable_area_m2=400.0,
    )
    assert widen_blocked["status"] == "blocked"
    assert widen_blocked["reason_code"] == "BELOW_MIN_BUILDABLE_AREA"

    with pytest.raises(ValueError):
        widen_road_and_deduct_parcels(road, parcels, existing_width_m=20.0, proposed_width_m=15.0)
    with pytest.raises(ValueError):
        widen_road_and_deduct_parcels(road, parcels, existing_width_m=float("nan"), proposed_width_m=24.0)

    # 2. Intersection sight chamfer (5m symmetric chamfer at SW street corner -> 12.5 m² triangle)
    corner_parcel = _rect(0, 0, 80, 60)
    corner_roads = [
        _line((-30, 0), (100, 0)),   # South E-W road
        _line((0, -30), (0, 80)),    # West N-S road
    ]
    chamfer_res = apply_intersection_sight_chamfer(
        parcel_geom=corner_parcel,
        road_geoms=corner_roads,
        chamfer_m=5.0,
    )
    assert chamfer_res["status"] == "ok"
    assert chamfer_res["chamfered_corner_count"] == 1
    assert chamfer_res["deducted_area_m2"] == pytest.approx(12.5, abs=0.25)
    assert chamfer_res["area_conservation_error_m2"] <= 0.01
    assert chamfer_res["chamfered_parcel_geojson"]["type"] == "Polygon"

    # 3. Area-conserving parcel split_by_ratio([0.4, 0.6], internal_road_width_m=10.0)
    big_parcel = [{"parcel_id": "BLOCK_A", "geometry": _rect(0, 0, 200, 100)}]
    split_res = subdivide_or_merge_parcels(
        parcels=big_parcel,
        op="split_by_ratio",
        split_axis="major",
        split_ratios=[0.4, 0.6],
        internal_road_width_m=10.0,
    )
    assert split_res["status"] == "ok"
    assert len(split_res["children"]) == 2
    assert split_res["area_conservation_error_m2"] <= 0.05
    child_sum = sum(c["area_m2"] for c in split_res["children"])
    road_sum = sum(r["area_m2"] for r in split_res["internal_roads"])
    assert road_sum == pytest.approx(1000.0, abs=15.0)
    assert abs(child_sum + road_sum - split_res["parent_area_m2"]) <= 0.05
    assert split_res["children"][0]["actual_ratio"] == pytest.approx(0.4, abs=0.002)
    assert split_res["children"][1]["actual_ratio"] == pytest.approx(0.6, abs=0.002)

    # Also test split_axis="by_road_ref"
    split_road_res = subdivide_or_merge_parcels(
        parcels=big_parcel,
        op="split_by_ratio",
        split_axis="by_road_ref",
        split_ratios=[0.5, 0.5],
        split_line_road_ref="R_AXIS",
        road_geoms=[{"road_ref": "R_AXIS", "geometry": _line((0, -20), (0, 120))}],
        internal_road_width_m=0.0,
    )
    assert split_road_res["status"] == "ok"
    assert split_road_res["area_conservation_error_m2"] <= 0.05
    assert split_road_res["children"][0]["actual_ratio"] == pytest.approx(0.5, abs=0.002)

    # 4. Contiguous parcel merge (合宗) & non-contiguous merge block
    abutting = [
        {"parcel_id": "LOT_L", "geometry": _rect(0, 0, 60, 80)},
        {"parcel_id": "LOT_R", "geometry": _rect(60, 0, 120, 80)},
    ]
    merge_res = subdivide_or_merge_parcels(parcels=abutting, op="merge")
    assert merge_res["status"] == "ok"
    assert merge_res["merged_parcel"]["geometry"]["type"] == "Polygon"
    assert abs(merge_res["merged_parcel"]["area_m2"] - merge_res["sum_input_area_m2"]) <= 0.05

    non_contiguous = [
        {"parcel_id": "LOT_1", "geometry": _rect(0, 0, 50, 50)},
        {"parcel_id": "LOT_2", "geometry": _rect(80, 0, 130, 50)},
    ]
    merge_blocked = subdivide_or_merge_parcels(parcels=non_contiguous, op="merge")
    assert merge_blocked["status"] == "blocked"
    assert merge_blocked["reason_code"] == "NON_CONTIGUOUS_PARCELS"


def test_network_subdivision_store_readonly_and_roundtrip(project_dir_with_sentinel):
    folder = project_dir_with_sentinel
    store = NetworkSubdivisionStore(folder, PID)
    db_path = folder / "harness-proposals.duckdb"

    assert not db_path.exists()
    assert store.list_drafts() == []
    with pytest.raises(StoreError):
        store.get_draft("missing_draft")
    assert not db_path.exists()

    # Existing DB without network_subdivision_drafts table must remain 0-byte unchanged on read
    PlanningConditionsLedgerStore(folder, PID).save_draft(conditions={"max_height_m": 50.0})
    sha_before = sha256(db_path.read_bytes()).hexdigest()
    assert store.list_drafts() == []
    with pytest.raises(StoreError):
        store.get_draft("missing_draft")
    assert sha256(db_path.read_bytes()).hexdigest() == sha_before

    # Save + read back
    split_res = subdivide_or_merge_parcels(
        [{"parcel_id": "B1", "geometry": _rect(0, 0, 100, 80)}],
        op="split_by_ratio",
        split_ratios=[0.3, 0.7],
    )
    saved = store.save_draft(
        op_kind="split_by_ratio",
        title="Block B1 30/70 Split",
        request_payload={"op": "split_by_ratio", "split_ratios": [0.3, 0.7]},
        result=split_res,
    )
    assert saved["draft_id"].startswith("net_")
    listed = store.list_drafts(op_kind="split_by_ratio")
    assert len(listed) == 1
    assert listed[0]["draft_id"] == saved["draft_id"]
    fetched = store.get_draft(saved["draft_id"])
    assert fetched["result"]["status"] == "ok"
    assert math.isfinite(fetched["result"]["area_conservation_error_m2"])
    with pytest.raises(StoreError) as exc_dup:
        store.save_draft(
            op_kind="split_by_ratio",
            title="Duplicate ID check",
            request_payload={},
            result=split_res,
            draft_id=saved["draft_id"],
        )
    assert exc_dup.value.status_code == 409
    with pytest.raises(StoreError):
        store.list_drafts(limit=True)  # type: ignore[arg-type]


def test_capacity_transfer_lp_traffic_reroute_unit_cap_and_facility_deficit():
    # Sending 10,000 m² residential; R_COMM (B1, higher TOD bonus) generates high traffic,
    # while R_RES (R2, lower TOD bonus) generates much lower traffic.
    parcels = [
        {
            "parcel_id": "S1",
            "geometry": _rect(0, 0, 100, 100),
            "area_m2": 10000.0,
            "landuse_code": "R2",
            "base_far": 2.0,
            "max_far": 1.0,
            "role": "sending",
            "achievable_gfa_m2": 10000.0,
        },
        {
            "parcel_id": "R_COMM",
            "geometry": _rect(120, 0, 220, 100),
            "area_m2": 10000.0,
            "landuse_code": "B1",
            "base_far": 1.0,
            "max_far": 3.0,
            "role": "receiving",
            "transit_tod_bonus_far": 0.6,
        },
        {
            "parcel_id": "R_RES",
            "geometry": _rect(240, 0, 340, 100),
            "area_m2": 10000.0,
            "landuse_code": "R2",
            "base_far": 1.0,
            "max_far": 3.0,
            "role": "receiving",
            "transit_tod_bonus_far": 0.1,
        },
    ]
    # Baseline post-send pcu = 15 (S1) + 50.77 (R_COMM) + 15 (R_RES) = 80.77 pcu/hr.
    # Full transfer into R_COMM adds +50.77 -> 131.54 pcu/hr.
    # Full transfer into R_RES adds +15.0 -> 95.77 pcu/hr.
    # Cap at 105.0 pcu/hr: LP reroutes enough GFA to R_RES to absorb ALL 10,000 m² within 105 pcu/hr!
    res = solve_district_capacity_transfer(
        parcels=parcels,
        unit_total_gfa_cap_m2=40000.0,
        district_road_capacity_pcu_hr=105.0,
    )
    assert res["status"] == "ok"
    assert res["traffic_capacity_status"] == "ok"
    assert res["total_transferred_gfa_m2"] == pytest.approx(10000.0, abs=0.1)
    assert res["traffic_analysis"]["post_transfer_pcu_hr"] <= 105.0 + 1e-3

    # Facility capacity deficit when population is provided without public service/green supply
    res_fac = solve_district_capacity_transfer(
        parcels=parcels,
        unit_total_gfa_cap_m2=40000.0,
        population_per_100m2_res=3.0,
    )
    assert res_fac["status"] == "blocked"
    assert res_fac["reason_code"] == "FACILITY_CAPACITY_DEFICIT"
    assert res_fac["facility_capacity"]["status"] == "blocked"
    assert res_fac["facility_capacity"]["deficits_m2"]["public_service_gfa_m2"] > 0.0

    # Unit GFA cap exceeded even before receiving transfer
    res_cap = solve_district_capacity_transfer(
        parcels=parcels,
        unit_total_gfa_cap_m2=25000.0,
    )
    assert res_cap["status"] == "blocked"
    assert res_cap["reason_code"] == "UNIT_GFA_CAP_EXCEEDED"
    assert res_cap["unit_balance_ok"] is False


def test_network_edge_cases_short_stub_non_incident_and_trapezoid_three_way_split():
    # Short dead-end stub (20m) attached to R_WEST: auto-connect MUST pick nearest non-incident
    # road (R_NORTH at 100m), NEVER doubling back 20m onto incident R_WEST!
    roads = [
        {"road_ref": "R_WEST", "geometry": _line((0, 0), (0, 200))},
        {"road_ref": "R_NORTH", "geometry": _line((0, 200), (200, 200))},
        {"road_ref": "R_EAST", "geometry": _line((200, 0), (200, 200))},
        {"road_ref": "R_SHORT_STUB", "geometry": _line((0, 100), (20, 100))},
    ]
    res = connect_dead_end_road(roads=roads, target_road_ref="R_SHORT_STUB")
    assert res["status"] == "ok"
    assert res["connect_to_road_ref"] == "R_NORTH"
    assert res["after"]["dead_end_count"] == res["before"]["dead_end_count"] - 1
    assert res["after"]["meshedness_alpha"] > res["before"]["meshedness_alpha"]

    # Full 4-corner city block surrounded by 4 roads -> 4 sight chamfers (4 * 12.5 = 50 m²)
    block = _rect(0, 0, 100, 80)
    ring_roads = [
        _line((-20, 0), (120, 0)),
        _line((-20, 80), (120, 80)),
        _line((0, -20), (0, 100)),
        _line((100, -20), (100, 100)),
    ]
    chamfer4 = apply_intersection_sight_chamfer(block, ring_roads, chamfer_m=5.0)
    assert chamfer4["status"] == "ok"
    assert chamfer4["chamfered_corner_count"] == 4
    assert chamfer4["deducted_area_m2"] == pytest.approx(50.0, abs=0.5)
    assert chamfer4["area_conservation_error_m2"] <= 0.01

    # Non-rectangular trapezoid 3-way split [0.25, 0.35, 0.40] with 8m internal branch roads
    trapezoid = {
        "parcel_id": "TRAP_BLOCK",
        "geometry": {
            "type": "Polygon",
            "coordinates": [[
                _pt(0, 0),
                _pt(220, 0),
                _pt(180, 110),
                _pt(20, 110),
                _pt(0, 0),
            ]],
        },
    }
    split3 = subdivide_or_merge_parcels(
        [trapezoid],
        op="split_by_ratio",
        split_axis="major",
        split_ratios=[0.25, 0.35, 0.40],
        internal_road_width_m=8.0,
    )
    assert split3["status"] == "ok"
    assert len(split3["children"]) == 3
    assert len(split3["internal_roads"]) == 2
    assert split3["area_conservation_error_m2"] <= 0.05
    assert split3["children"][0]["actual_ratio"] == pytest.approx(0.25, abs=0.002)
    assert split3["children"][1]["actual_ratio"] == pytest.approx(0.35, abs=0.002)
    assert split3["children"][2]["actual_ratio"] == pytest.approx(0.40, abs=0.002)

    # Internal road wider than parcel -> blocked
    split_over = subdivide_or_merge_parcels(
        [{"parcel_id": "NARROW", "geometry": _rect(0, 0, 30, 80)}],
        op="split_by_ratio",
        split_axis="minor",
        split_ratios=[0.5, 0.5],
        internal_road_width_m=40.0,
    )
    assert split_over["status"] == "blocked"
    assert split_over["reason_code"] == "INTERNAL_ROAD_EXCEEDS_PARCEL_WIDTH"
