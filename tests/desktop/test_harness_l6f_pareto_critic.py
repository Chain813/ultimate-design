"""Strict TDD suite for L6-F Task 1B:
- Independent Spatial Morphology Critic (`evaluate_spatial_morphology_critic`)
- 5-Objective Constrained Pareto Massing Frontier Optimizer (`solve_pareto_massing_frontier`)
- Isolated Read-Only-Safe DuckDB Store (`ParetoFrontierStore`)
"""
from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import time
from typing import Any

import duckdb
import pytest
from shapely.geometry import shape

from desktop.backend.harness_cognition import pareto_critic as pareto_mod
from desktop.backend.harness_cognition.design_locks import HumanDesignLockStore
from desktop.backend.harness_cognition.pareto_critic import (
    MORPHOLOGY_CRITIC_REV,
    PARETO_FRONTIER_REV,
    ParetoFrontierStore,
    compute_5d_hypervolume,
    evaluate_spatial_morphology_critic,
    solve_pareto_massing_frontier,
)
from desktop.backend.harness_modeling.scene_ir import build_scene_ir_from_geometries
from desktop.backend.harness_planning import build_analysis_plane
from desktop.backend.harness_planning.conditions_ledger import PlanningConditionsLedgerStore
from desktop.backend.harness_planning.sunlight_fire import solve_sunlight_and_fire
from desktop.backend.harness_s4.engine import evaluate_massing_variant
from desktop.backend.harness_sp1.store import StoreError, _DB_CONFIG, _db_path


# ---------------------------------------------------------------------------
# Deterministic metric-to-WGS84 geometry helpers (anchored near Changchun / Beijing)
# ---------------------------------------------------------------------------
_ORIGIN_LON = 116.4000
_ORIGIN_LAT = 39.9000
_M_PER_DEG_LAT = 111_030.0
_M_PER_DEG_LON = 85_390.0  # cos(39.9 deg) * 111320


def _rect_wgs84(x0_m: float, y0_m: float, x1_m: float, y1_m: float) -> dict[str, Any]:
    lon0 = _ORIGIN_LON + x0_m / _M_PER_DEG_LON
    lon1 = _ORIGIN_LON + x1_m / _M_PER_DEG_LON
    lat0 = _ORIGIN_LAT + y0_m / _M_PER_DEG_LAT
    lat1 = _ORIGIN_LAT + y1_m / _M_PER_DEG_LAT
    return {
        "type": "Polygon",
        "coordinates": [[[lon0, lat0], [lon1, lat0], [lon1, lat1], [lon0, lat1], [lon0, lat0]]],
    }


def _hollow_rect_wgs84(
    outer: tuple[float, float, float, float],
    inner: tuple[float, float, float, float],
) -> dict[str, Any]:
    def _ring(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
        lon0 = _ORIGIN_LON + x0 / _M_PER_DEG_LON
        lon1 = _ORIGIN_LON + x1 / _M_PER_DEG_LON
        lat0 = _ORIGIN_LAT + y0 / _M_PER_DEG_LAT
        lat1 = _ORIGIN_LAT + y1 / _M_PER_DEG_LAT
        return [[lon0, lat0], [lon1, lat0], [lon1, lat1], [lon0, lat1], [lon0, lat0]]

    return {
        "type": "Polygon",
        "coordinates": [
            _ring(*outer),
            list(reversed(_ring(*inner))),
        ],
    }


def _line_wgs84(x0_m: float, y0_m: float, x1_m: float, y1_m: float) -> dict[str, Any]:
    return {
        "type": "LineString",
        "coordinates": [
            [_ORIGIN_LON + x0_m / _M_PER_DEG_LON, _ORIGIN_LAT + y0_m / _M_PER_DEG_LAT],
            [_ORIGIN_LON + x1_m / _M_PER_DEG_LON, _ORIGIN_LAT + y1_m / _M_PER_DEG_LAT],
        ],
    }


def _sha256_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


# ===========================================================================
# 1. Independent Spatial Morphology Critic Tests
# ===========================================================================
def test_morphology_critic_insufficient_data_honesty():
    res_empty = evaluate_spatial_morphology_critic(buildings=[])
    assert res_empty["operator_rev"] == MORPHOLOGY_CRITIC_REV
    assert res_empty["status"] == "insufficient_data"
    assert res_empty["reason_code"] == "MISSING_BUILDING_MASSING"
    assert res_empty["morphology_score_0_100"] is None
    assert res_empty["building_count"] == 0
    assert res_empty["missing_inputs"] == ["buildings"]
    assert all(v is None for v in res_empty["subscores"].values())

    res_bad = evaluate_spatial_morphology_critic(
        buildings=[{"building_id": "b1", "height_m": 18.0}],
    )
    assert res_bad["status"] == "insufficient_data"
    assert res_bad["reason_code"] == "MISSING_BUILDING_MASSING"
    assert res_bad["morphology_score_0_100"] is None


def test_morphology_critic_flags_barracks_monotony_on_six_identical_slabs():
    parcel = _rect_wgs84(0.0, 0.0, 120.0, 160.0)
    # 6 identical East-West parallel slabs (44m x 12m, identical 24m height, identical bearing 0 deg)
    slabs = [
        {
            "building_id": f"slab_{i + 1}",
            "height_m": 24.0,
            "floors": 8,
            "geometry": _rect_wgs84(38.0, 10.0 + i * 24.0, 82.0, 22.0 + i * 24.0),
        }
        for i in range(6)
    ]

    res = evaluate_spatial_morphology_critic(
        buildings=slabs,
        parcel_boundary=parcel,
        btz_setback_m=6.0,
    )
    assert res["operator_rev"] == MORPHOLOGY_CRITIC_REV
    assert res["building_count"] == 6
    assert res["status"] == "warning"
    assert res["morphology_score_0_100"] is not None
    assert res["morphology_score_0_100"] < 60.0
    assert res["subscores"]["barracks_monotony_score"] <= 25.0
    assert res["metrics"]["height_cv"] < 0.05
    assert res["metrics"]["orientation_entropy"] < 0.15

    finding_codes = {f["code"]: f for f in res["findings"]}
    assert "BARRACKS_MONOTONY_WARNING" in finding_codes
    assert finding_codes["BARRACKS_MONOTONY_WARNING"]["severity"] == "high"
    assert len(finding_codes["BARRACKS_MONOTONY_WARNING"]["target_refs"]) == 6

    flag_feats = res["overlay_geojson"]["features"]
    assert any(
        f["properties"].get("layer") == "morphology_critic_flag"
        and f["properties"].get("finding_code") == "BARRACKS_MONOTONY_WARNING"
        for f in flag_feats
    )


def test_morphology_critic_flags_dark_lightwell_risk_for_narrow_gap_and_deep_well():
    # Case A: Two 36m tall towers separated by only 10m -> width/h = 10/36 = 0.278 < 0.50
    narrow_pair = [
        {"building_id": "t1", "height_m": 36.0, "geometry": _rect_wgs84(10.0, 10.0, 35.0, 30.0)},
        {"building_id": "t2", "height_m": 36.0, "geometry": _rect_wgs84(10.0, 40.0, 35.0, 60.0)},
    ]
    res_pair = evaluate_spatial_morphology_critic(buildings=narrow_pair)
    codes_pair = {f["code"]: f for f in res_pair["findings"]}
    assert "DARK_LIGHTWELL_RISK" in codes_pair
    assert codes_pair["DARK_LIGHTWELL_RISK"]["severity"] == "high"
    assert res_pair["metrics"]["min_courtyard_aspect_ratio"] < 0.50
    assert any(
        f["properties"].get("layer") == "morphology_critic_flag"
        and f["properties"].get("finding_code") == "DARK_LIGHTWELL_RISK"
        for f in res_pair["overlay_geojson"]["features"]
    )

    # Case B: Deep hollow courtyard well (inner 10m x 20m surrounded by 30m walls -> 10/30 = 0.333 < 0.50)
    deep_well = [
        {
            "building_id": "cw_deep",
            "height_m": 30.0,
            "geometry": _hollow_rect_wgs84((0.0, 0.0, 42.0, 52.0), (16.0, 16.0, 26.0, 36.0)),
        }
    ]
    res_well = evaluate_spatial_morphology_critic(buildings=deep_well)
    codes_well = {f["code"]: f for f in res_well["findings"]}
    assert "DARK_LIGHTWELL_RISK" in codes_well
    assert codes_well["DARK_LIGHTWELL_RISK"]["severity"] == "high"
    assert res_well["metrics"]["min_courtyard_aspect_ratio"] < 0.50


def test_morphology_critic_flags_mega_facade_wall():
    mega_slab = [
        {"building_id": "wall_1", "height_m": 24.0, "geometry": _rect_wgs84(10.0, 10.0, 95.0, 26.0)},
    ]
    res = evaluate_spatial_morphology_critic(buildings=mega_slab)
    assert res["metrics"]["max_facade_length_m"] > 60.0
    codes = {f["code"] for f in res["findings"]}
    assert "MEGA_FACADE_WALL_WARNING" in codes


def test_morphology_critic_scores_varied_podium_tower_courtyard_high():
    parcel = _rect_wgs84(0.0, 0.0, 100.0, 90.0)
    roads = [
        _line_wgs84(-5.0, -5.0, 105.0, -5.0),
        _line_wgs84(-5.0, -5.0, -5.0, 95.0),
    ]
    # 4 varied corner-framing wings around a bright central courtyard (width ~40m vs mean h ~19m -> ratio ~2.1)
    # Orthogonal bearings (0 deg & 90 deg), podium-tower articulation, facade lengths <= 40m
    courtyard_bldgs = [
        {
            "building_id": "south_podium_tower",
            "height_m": 30.0,
            "podium_height_m": 10.0,
            "podium_floors": 3,
            "tower_floors": 6,
            "geometry": _rect_wgs84(6.0, 6.0, 46.0, 22.0),
            "tower_geometry": _rect_wgs84(10.0, 8.0, 30.0, 20.0),
        },
        {
            "building_id": "west_wing",
            "height_m": 14.0,
            "floors": 4,
            "geometry": _rect_wgs84(6.0, 36.0, 20.0, 84.0),
        },
        {
            "building_id": "north_wing",
            "height_m": 22.0,
            "podium_height_m": 8.0,
            "podium_floors": 2,
            "tower_floors": 4,
            "geometry": _rect_wgs84(36.0, 70.0, 94.0, 84.0),
            "tower_geometry": _rect_wgs84(44.0, 72.0, 76.0, 82.0),
        },
        {
            "building_id": "east_wing",
            "height_m": 11.0,
            "floors": 3,
            "geometry": _rect_wgs84(78.0, 6.0, 94.0, 50.0),
        },
    ]

    res = evaluate_spatial_morphology_critic(
        buildings=courtyard_bldgs,
        parcel_boundary=parcel,
        abutting_roads=roads,
        btz_setback_m=6.0,
    )
    assert res["status"] == "ok"
    assert res["morphology_score_0_100"] is not None
    assert res["morphology_score_0_100"] >= 75.0
    assert not any(f["severity"] == "high" for f in res["findings"])
    # Ensure strict JSON serializability
    json.dumps(res, allow_nan=False)


def test_morphology_critic_accepts_s4_variant_and_scene_ir():
    parcel = _rect_wgs84(0.0, 0.0, 100.0, 80.0)
    s4_var = evaluate_massing_variant(
        parcel,
        {
            "layout_type": "podium_tower",
            "orientation_deg": 0.0,
            "setback_m": 6.0,
            "podium_floors": 2,
            "main_floors": 5,
            "stepped_high_floors": 8,
            "floor_height_m": 3.5,
            "coverage_target_pct": 32.0,
            "green_open_ratio_pct": 35.0,
        },
        {"max_far": 3.0, "max_height_m": 35.0, "max_density_pct": 40.0, "min_setback_m": 6.0},
    )
    res_s4 = evaluate_spatial_morphology_critic(buildings=s4_var, parcel_boundary=parcel)
    assert res_s4["status"] in ("ok", "warning")
    assert res_s4["building_count"] >= 1
    assert res_s4["morphology_score_0_100"] is not None

    scene_ir = {
        "type": "CityJSON",
        "version": "2.0",
        "metadata": {"referenceSystem": "LOCAL_METRIC"},
        "transform": {"scale": [1.0, 1.0, 1.0], "translate": [0.0, 0.0, 0.0]},
        "parcels": [
            {
                "parcel_id": "p1",
                "footprint_local_m": [[0, 0], [90, 0], [90, 80], [0, 80], [0, 0]],
            }
        ],
        "buildings": [
            {
                "building_id": "sb1",
                "footprint_local_m": [[6, 6], [42, 6], [42, 20], [6, 20], [6, 6]],
                "podium_floors": 2,
                "podium_height_m": 8.0,
                "tower_floors": 5,
                "tower_height_m": 17.5,
                "total_height_m": 25.5,
            },
            {
                "building_id": "sb2",
                "footprint_local_m": [[6, 36], [22, 36], [22, 74], [6, 74], [6, 36]],
                "podium_floors": 4,
                "podium_height_m": 14.0,
                "tower_floors": 0,
                "tower_height_m": 0.0,
                "total_height_m": 14.0,
            },
        ],
    }
    res_scene = evaluate_spatial_morphology_critic(buildings=scene_ir)
    assert res_scene["building_count"] == 2
    assert res_scene["morphology_score_0_100"] is not None
    assert 0.0 <= res_scene["morphology_score_0_100"] <= 100.0


def test_morphology_critic_validates_scalar_inputs():
    with pytest.raises(ValueError):
        evaluate_spatial_morphology_critic(buildings=[], btz_setback_m=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        evaluate_spatial_morphology_critic(buildings=[], btz_setback_m=-2.0)


# ===========================================================================
# 2. 5-Objective Constrained Pareto Massing Frontier Optimizer Tests
# ===========================================================================
def _is_dominated(a: dict[str, float], b: dict[str, float]) -> bool:
    """Return True if candidate `b` strictly Pareto-dominates `a` across all 5 objectives."""
    keys = (
        "obj_far_attainment",
        "obj_sunlight_margin",
        "obj_open_green_svf",
        "obj_economic_balance",
        "obj_morphology_quality",
    )
    return all(b[k] >= a[k] for k in keys) and any(b[k] > a[k] for k in keys)


def test_pareto_frontier_obeys_l6a_locked_conditions_human_locks_and_non_dominance(tmp_path: Path):
    proj_dir = tmp_path / "proj_l6f"
    proj_dir.mkdir(parents=True, exist_ok=True)
    pid = "proj_l6f"

    # Seed L6-A human-locked planning conditions
    ledger = PlanningConditionsLedgerStore(proj_dir, pid)
    ledger.lock_conditions(
        conditions={
            "max_far": 2.0,
            "max_height_m": 30.0,
            "max_density_pct": 35.0,
            "min_green_ratio_pct": 30.0,
            "min_setback_m": 6.0,
        },
        locked_by="human_ui",
        note="L6-F Pareto redline test",
    )

    parcel = _rect_wgs84(0.0, 0.0, 120.0, 100.0)
    # Human design lock 1: forbid building zone in central-south plaza (40..80, 6..36)
    forbid_poly_gj = _rect_wgs84(40.0, 6.0, 80.0, 36.0)
    forbid_shape = shape(forbid_poly_gj)
    # Human design lock 2: keep an existing corner building footprint + height (8..26, 8..24, h=14.4m)
    keep_poly_gj = _rect_wgs84(8.0, 8.0, 26.0, 24.0)
    keep_shape = shape(keep_poly_gj)

    human_locks = [
        {
            "lock_id": "hlock_plaza",
            "lock_kind": "forbid_building_zone",
            "target_ref": "plaza_zone",
            "geometry": forbid_poly_gj,
            "active": True,
        },
        {
            "lock_id": "hlock_keep_fp",
            "lock_kind": "keep_building_footprint",
            "target_ref": "human_corner_1",
            "geometry": keep_poly_gj,
            "params": {"height_m": 14.4, "floors": 4},
            "active": True,
        },
        {
            "lock_id": "hlock_keep_h",
            "lock_kind": "keep_building_height",
            "target_ref": "human_corner_1",
            "geometry": keep_poly_gj,
            "params": {"height_m": 14.4, "floors": 4},
            "active": True,
        },
    ]

    # Caller intentionally tries to pass LOOSER bounds than L6-A locked ledger!
    res = solve_pareto_massing_frontier(
        parcel_ref="plot_1",
        parcel_geometry=parcel,
        planning_conditions={
            "max_far": 5.5,
            "max_height_m": 80.0,
            "max_density_pct": 65.0,
            "min_green_ratio_pct": 10.0,
            "min_setback_m": 2.0,
        },
        human_design_locks=human_locks,
        project_dir=proj_dir,
        project_id=pid,
        max_evals=36,
        seed=42,
        persist=True,
    )

    assert res["operator_rev"] == PARETO_FRONTIER_REV
    assert res["status"] == "ok"
    assert res["reason_code"] == "OK"
    assert res["locked_conditions_meta"]["locked_condition_enforced"] is True
    assert "max_far" in res["locked_conditions_meta"]["clamped_fields"]
    assert "max_height_m" in res["locked_conditions_meta"]["clamped_fields"]
    assert "max_density_pct" in res["locked_conditions_meta"]["clamped_fields"]
    assert res["effective_conditions"]["max_far"] == 2.0
    assert res["effective_conditions"]["max_height_m"] == 30.0
    assert res["effective_conditions"]["max_density_pct"] == 35.0
    assert res["effective_conditions"]["min_green_ratio_pct"] == 30.0
    assert res["effective_conditions"]["min_setback_m"] == 6.0

    frontier = res["frontier_candidates"]
    assert 1 <= len(frontier) <= 5
    assert res["hypervolume_score"] > 0.0
    assert res["hypervolume_score"] <= 1.0
    assert res["persisted"] is True

    # Distinct archetype labels
    labels = [c["archetype_label"] for c in frontier]
    assert len(labels) == len(set(labels))

    # Strict redline compliance & human design lock compliance on EVERY frontier candidate
    for cand in frontier:
        m = cand["metrics"]
        assert m["far"] <= 2.0 + 1e-6
        assert m["max_height_m"] <= 30.0 + 1e-6
        assert m["building_density_pct"] <= 35.0 + 1e-6
        assert m["green_ratio_pct"] >= 30.0 - 1e-6
        assert m["actual_min_setback_m"] >= 5.95

        # Objectives strictly in [0, 1] and morphology objective synced with critic
        objs = cand["objectives"]
        for val in objs.values():
            assert 0.0 <= val <= 1.0
        assert abs(objs["obj_morphology_quality"] - m["morphology_score_0_100"] / 100.0) < 1e-3

        # Zero overlap with forbid_building_zone + kept building preserved verbatim
        kept_found = False
        for b in cand["buildings"]:
            b_poly = shape(b["geometry"])
            assert b_poly.intersection(forbid_shape).area < 1e-9
            if b.get("building_id") == "human_corner_1" or b.get("locked"):
                if b_poly.symmetric_difference(keep_shape).area < 1e-8:
                    assert abs(float(b["height_m"]) - 14.4) < 0.05
                    kept_found = True
        assert kept_found, f"Kept human-locked building missing in candidate {cand['candidate_id']}"

    # Exact strict Pareto non-dominance across ALL returned frontier candidates
    for i, ca in enumerate(frontier):
        for j, cb in enumerate(frontier):
            if i == j:
                continue
            assert not _is_dominated(ca["objectives"], cb["objectives"]), (
                f"Candidate {ca['candidate_id']} is dominated by {cb['candidate_id']}: "
                f"{ca['objectives']} vs {cb['objectives']}"
            )

    # Independent L6-A sunlight/fire cross-verification on every frontier candidate
    for cand in frontier:
        sf = solve_sunlight_and_fire(cand["buildings"], parcel_boundary=parcel)
        assert sf["fire_separation"]["status"] == "ok", f"Fire sep failed on {cand['candidate_id']}: {sf['fire_separation']}"
        assert sf["fire_rescue_pad"]["status"] == "ok", f"Rescue pad failed on {cand['candidate_id']}: {sf['fire_rescue_pad']}"
        recheck = evaluate_spatial_morphology_critic(
            buildings=cand["buildings"],
            parcel_boundary=parcel,
            btz_setback_m=6.0,
        )
        assert abs(recheck["morphology_score_0_100"] - cand["metrics"]["morphology_score_0_100"]) < 0.1

    # Strict JSON serializability (no NaN / Infinity)
    json.dumps(res, allow_nan=False)

    # Persisted study readable via ParetoFrontierStore
    store = ParetoFrontierStore(proj_dir, pid)
    saved = store.get_study(res["study_id"])
    assert saved is not None
    assert saved["study_id"] == res["study_id"]
    assert saved["result"]["hypervolume_score"] == res["hypervolume_score"]


def test_pareto_frontier_deterministic_repeatability_and_runtime():
    parcel = _rect_wgs84(0.0, 0.0, 120.0, 100.0)
    conds = {
        "max_far": 2.4,
        "max_height_m": 36.0,
        "max_density_pct": 38.0,
        "min_green_ratio_pct": 30.0,
        "min_setback_m": 6.0,
    }
    t0 = time.perf_counter()
    res1 = solve_pareto_massing_frontier(
        parcel_ref="plot_perf",
        parcel_geometry=parcel,
        planning_conditions=conds,
        max_evals=48,
        seed=42,
    )
    elapsed = time.perf_counter() - t0
    res2 = solve_pareto_massing_frontier(
        parcel_ref="plot_perf",
        parcel_geometry=parcel,
        planning_conditions=conds,
        max_evals=48,
        seed=42,
    )

    assert res1["status"] == "ok"
    assert elapsed < 4.0  # fast pure-CPU execution (target < 2.5s)
    assert res1["hypervolume_score"] == res2["hypervolume_score"]
    assert res1["feasible_count"] == res2["feasible_count"]
    assert [c["objectives"] for c in res1["frontier_candidates"]] == [
        c["objectives"] for c in res2["frontier_candidates"]
    ]
    assert len(res1["frontier_candidates"]) >= 2


def test_pareto_frontier_integrates_proforma_and_offsite_context():
    parcel = _rect_wgs84(0.0, 0.0, 120.0, 100.0)
    # Close sensitive residential neighbor 8m north of parcel so tall blocks worsen its sunlight
    context_bldgs = [
        {
            "building_id": "ctx_north_res",
            "role": "context",
            "sensitivity": "residential",
            "height_m": 15.0,
            "geometry": _rect_wgs84(25.0, 108.0, 95.0, 120.0),
        }
    ]
    proforma = {
        "demolish_gfa_m2": 2000.0,
        "retain_renovate_gfa_m2": 0.0,
        "relocation_cost_per_m2": 4500.0,
        "renovation_cost_per_m2": 1800.0,
        "new_build_cost_per_m2": 5200.0,
        "sale_price_per_m2": 18000.0,
        "annual_rent_per_m2": 600.0,
        "discount_rate_pct": 8.0,
        "horizon_years": 5,
    }
    res = solve_pareto_massing_frontier(
        parcel_ref="plot_proforma",
        parcel_geometry=parcel,
        planning_conditions={
            "max_far": 2.5,
            "max_height_m": 48.0,
            "max_density_pct": 40.0,
            "min_green_ratio_pct": 25.0,
            "min_setback_m": 6.0,
        },
        context_buildings=context_bldgs,
        proforma_assumptions=proforma,
        max_evals=36,
        seed=42,
    )
    assert res["status"] == "ok"
    assert len(res["frontier_candidates"]) >= 1
    assert res["infeasible_breakdown"].get("offsite_sunlight_worsened", 0) >= 1
    for cand in res["frontier_candidates"]:
        assert cand["metrics"]["economic_mode"] == "renewal_proforma"
        assert cand["metrics"]["proforma_npv_cny"] is not None


def test_pareto_frontier_enforces_corridor_and_protected_locks_and_hv_monotonicity():
    parcel = _rect_wgs84(0.0, 0.0, 120.0, 100.0)
    corridor_gj = _rect_wgs84(50.0, 0.0, 70.0, 100.0)
    protected_gj = _rect_wgs84(10.0, 70.0, 30.0, 90.0)
    corridor_shape = shape(corridor_gj)
    protected_shape = shape(protected_gj)

    res = solve_pareto_massing_frontier(
        parcel_ref="plot_locks",
        parcel_geometry=parcel,
        planning_conditions={"max_far": 2.2, "max_height_m": 28.0, "max_density_pct": 35.0, "min_setback_m": 6.0},
        human_design_locks=[
            {
                "lock_id": "hlock_corridor",
                "lock_kind": "preserve_open_corridor",
                "target_ref": "central_axis",
                "geometry": corridor_gj,
                "active": True,
            }
        ],
        protected_locks=[{"ref": "heritage_1", "geometry": protected_gj}],
        max_evals=24,
        seed=11,
    )
    assert res["status"] == "ok"
    for cand in res["frontier_candidates"]:
        for b in cand["buildings"]:
            bp = shape(b["geometry"])
            assert bp.intersection(corridor_shape).area < 1e-9
            assert bp.intersection(protected_shape).area < 1e-9

    # Exact 5D hypervolume analytical accuracy & strict dominance monotonicity
    hv_a = compute_5d_hypervolume([(0.6, 0.7, 0.5, 0.8, 0.9)])
    assert abs(hv_a - (0.6 * 0.7 * 0.5 * 0.8 * 0.9)) < 1e-6
    hv_ab = compute_5d_hypervolume([(0.6, 0.7, 0.5, 0.8, 0.9), (0.8, 0.5, 0.6, 0.7, 0.85)])
    assert hv_ab > hv_a
    hv_dom = compute_5d_hypervolume([(0.6, 0.7, 0.5, 0.8, 0.9), (0.5, 0.6, 0.4, 0.7, 0.8)])
    assert abs(hv_dom - hv_a) < 1e-6


def test_pareto_frontier_blocked_honestly_on_impossible_redlines():
    parcel = _rect_wgs84(0.0, 0.0, 80.0, 80.0)
    # Impossible: max_height_m=6.0 (<=2 floors) & max_density=20% => max possible FAR <= 0.4, yet min_far=4.0!
    res = solve_pareto_massing_frontier(
        parcel_ref="plot_impossible",
        parcel_geometry=parcel,
        planning_conditions={
            "min_far": 4.0,
            "max_far": 5.0,
            "max_height_m": 6.0,
            "max_density_pct": 20.0,
            "min_setback_m": 6.0,
        },
        max_evals=16,
        seed=42,
    )
    assert res["status"] == "blocked"
    assert res["reason_code"] == "NO_FEASIBLE_PARETO_CANDIDATE"
    assert res["frontier_candidates"] == []
    assert res["hypervolume_score"] == 0.0
    assert res["feasible_count"] == 0
    assert sum(res["infeasible_breakdown"].values()) > 0

    # Also impossible when forbid_building_zone covers entire parcel
    res_forbid = solve_pareto_massing_frontier(
        parcel_ref="plot_forbid_all",
        parcel_geometry=parcel,
        planning_conditions={"max_far": 2.5, "max_height_m": 30.0},
        human_design_locks=[
            {
                "lock_id": "hlock_all",
                "lock_kind": "forbid_building_zone",
                "target_ref": "all",
                "geometry": parcel,
                "active": True,
            }
        ],
        max_evals=12,
        seed=42,
    )
    assert res_forbid["status"] == "blocked"
    assert res_forbid["reason_code"] == "NO_FEASIBLE_PARETO_CANDIDATE"
    assert res_forbid["frontier_candidates"] == []
    assert res_forbid["hypervolume_score"] == 0.0


def test_pareto_frontier_validates_max_evals_and_seed():
    parcel = _rect_wgs84(0.0, 0.0, 80.0, 80.0)
    for bad_evals in (True, False, 11, 97, 0, -5, 24.5):
        with pytest.raises(ValueError):
            solve_pareto_massing_frontier(
                parcel_ref="p1",
                parcel_geometry=parcel,
                max_evals=bad_evals,  # type: ignore[arg-type]
            )
    for bad_seed in (True, False, 1.5, "42"):
        with pytest.raises(ValueError):
            solve_pareto_massing_frontier(
                parcel_ref="p1",
                parcel_geometry=parcel,
                max_evals=16,
                seed=bad_seed,  # type: ignore[arg-type]
            )


# ===========================================================================
# 3. ParetoFrontierStore DuckDB Persistence & Read-Only Immutability Tests
# ===========================================================================
def test_pareto_store_crud_409_400_corrupt_json_and_ro_sha256(tmp_path: Path):
    proj_dir = tmp_path / "proj_store_ro"
    pid = "proj_store_ro"
    store = ParetoFrontierStore(proj_dir, pid)

    # Read on non-existent folder MUST return empty/None and NOT create folder or DB
    assert store.get_study("study_missing") is None
    assert store.list_studies() == []
    assert store.get_latest_study() is None
    assert not proj_dir.exists()

    # Save first study
    rec1 = store.save_study(
        study_id="pareto_001",
        parcel_ref="plot_1",
        title="方案前沿 A",
        request_payload={"parcel_ref": "plot_1", "max_evals": 24, "seed": 42},
        result={
            "operator_rev": PARETO_FRONTIER_REV,
            "status": "ok",
            "reason_code": "OK",
            "analysis_crs": "EPSG:32650",
            "hypervolume_score": 0.4123,
            "feasible_count": 18,
            "frontier_count": 4,
            "frontier_candidates": [],
        },
    )
    assert rec1["study_id"] == "pareto_001"
    assert rec1["status"] == "ok"

    # Duplicate study_id -> 409 DUPLICATE_STUDY_ID
    with pytest.raises(StoreError) as exc_dup:
        store.save_study(
            study_id="pareto_001",
            parcel_ref="plot_1",
            request_payload={"parcel_ref": "plot_1"},
            result={"status": "ok", "reason_code": "OK"},
        )
    assert exc_dup.value.status_code == 409
    assert exc_dup.value.code == "DUPLICATE_STUDY_ID"

    # Save second study
    store.save_study(
        study_id="pareto_002",
        parcel_ref="plot_2",
        request_payload={"parcel_ref": "plot_2", "max_evals": 36, "seed": 7},
        result={
            "operator_rev": PARETO_FRONTIER_REV,
            "status": "ok",
            "reason_code": "OK",
            "hypervolume_score": 0.525,
            "feasible_count": 22,
            "frontier_count": 5,
            "frontier_candidates": [],
        },
    )

    # Invalid limits -> 400 INVALID_LIMIT (including non-ASCII digits & bool)
    for bad_lim in (True, False, 0, -3, 2.5, float("nan"), "١٢", "abc", ""):
        with pytest.raises(StoreError) as exc_lim:
            store.list_studies(limit=bad_lim)  # type: ignore[arg-type]
        assert exc_lim.value.status_code == 400
        assert exc_lim.value.code == "INVALID_LIMIT"

    # 0-byte SHA-256 read-only immutability proof
    db_file = _db_path(proj_dir)
    assert db_file.exists()
    sha_before = _sha256_file(db_file)

    got = store.get_study("pareto_001")
    assert got is not None and got["study_id"] == "pareto_001"
    listed = store.list_studies(limit="10")  # type: ignore[arg-type]
    assert len(listed) == 2
    assert listed[0]["study_id"] == "pareto_002"
    latest = store.get_latest_study()
    assert latest is not None and latest["study_id"] == "pareto_002"
    latest_p1 = store.get_latest_study(parcel_ref="plot_1")
    assert latest_p1 is not None and latest_p1["study_id"] == "pareto_001"

    sha_after = _sha256_file(db_file)
    assert sha_after == sha_before

    # Corrupt JSON safety: corrupt result_json & request_json directly and verify reads don't crash
    with closing(duckdb.connect(str(db_file), config=_DB_CONFIG)) as db:
        db.execute(
            "UPDATE pareto_frontier_studies SET request_json = '{bad', result_json = '[not-a-dict' "
            "WHERE project_id = ? AND study_id = ?",
            [pid, "pareto_001"],
        )
    corrupted = store.get_study("pareto_001")
    assert corrupted is not None
    assert corrupted["request"] == {}
    assert corrupted["result"] == {}
    listed_corrupt = store.list_studies(parcel_ref="plot_1")
    assert len(listed_corrupt) == 1
    assert listed_corrupt[0]["result"] == {}


# ===========================================================================
# 4. Adversarial Review Regression Suite (B1, B4, B5, B6, B7, I2, I5, M1, M2)
# ===========================================================================
def _rect_metric(x0: float, y0: float, x1: float, y1: float) -> dict[str, Any]:
    return {
        "type": "Polygon",
        "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]],
    }


def test_b1_persisted_duckdb_locks_immune_to_empty_or_spoofed_inline_locks(tmp_path: Path):
    proj_dir = tmp_path / "proj_b1_sov"
    proj_dir.mkdir(parents=True, exist_ok=True)
    pid = "proj_b1_sov"

    parcel = _rect_wgs84(0.0, 0.0, 120.0, 100.0)
    forbid_gj = _rect_wgs84(40.0, 6.0, 80.0, 50.0)
    keep_gj = _rect_wgs84(8.0, 8.0, 26.0, 24.0)
    forbid_shape = shape(forbid_gj)
    keep_shape = shape(keep_gj)

    lock_store = HumanDesignLockStore(proj_dir, pid)
    lock_store.confirm_locks(
        locks=[
            {
                "lock_id": "plock_forbid_1",
                "lock_kind": "forbid_building_zone",
                "target_ref": "plaza_persisted",
                "geometry": forbid_gj,
            },
            {
                "lock_id": "plock_fp_1",
                "lock_kind": "keep_building_footprint",
                "target_ref": "persisted_corner",
                "geometry": keep_gj,
                "params": {"height_m": 14.4, "floors": 4},
            },
            {
                "lock_id": "plock_ht_1",
                "lock_kind": "keep_building_height",
                "target_ref": "persisted_corner",
                "geometry": keep_gj,
                "params": {"height_m": 14.4, "floors": 4},
            },
        ],
        confirmed_by="human_ui",
    )

    # 1. Caller passes human_design_locks=[] -> MUST STILL enforce all 3 persisted locks!
    res_empty = solve_pareto_massing_frontier(
        parcel_ref="plot_b1",
        parcel_geometry=parcel,
        planning_conditions={"max_far": 2.4, "max_height_m": 32.0, "max_density_pct": 38.0, "min_setback_m": 6.0},
        human_design_locks=[],
        project_dir=proj_dir,
        project_id=pid,
        max_evals=24,
        seed=42,
    )
    assert res_empty["status"] == "ok"
    assert res_empty["active_human_lock_count"] >= 3
    for cand in res_empty["frontier_candidates"]:
        kept_ok = False
        for b in cand["buildings"]:
            bp = shape(b["geometry"])
            assert bp.intersection(forbid_shape).area < 1e-9
            if b["building_id"] == "persisted_corner":
                assert bp.symmetric_difference(keep_shape).area < 1e-8
                assert abs(float(b["height_m"]) - 14.4) < 0.05
                kept_ok = True
        assert kept_ok

    # 2. Caller attempts to deactivate persisted lock_id & spoof persisted target_ref height/footprint
    spoof_gj = _rect_wgs84(90.0, 70.0, 110.0, 90.0)
    res_spoof = solve_pareto_massing_frontier(
        parcel_ref="plot_b1_spoof",
        parcel_geometry=parcel,
        planning_conditions={"max_far": 2.4, "max_height_m": 60.0, "max_density_pct": 38.0, "min_setback_m": 6.0},
        human_design_locks=[
            {
                "lock_id": "plock_forbid_1",
                "lock_kind": "forbid_building_zone",
                "target_ref": "plaza_persisted",
                "geometry": forbid_gj,
                "active": False,
            },
            {
                "lock_id": "spoof_fp",
                "lock_kind": "keep_building_footprint",
                "target_ref": "persisted_corner",
                "geometry": spoof_gj,
                "params": {"height_m": 45.0, "floors": 12},
                "active": True,
            },
            {
                "lock_id": "spoof_ht",
                "lock_kind": "keep_building_height",
                "target_ref": "persisted_corner",
                "geometry": spoof_gj,
                "params": {"height_m": 45.0, "floors": 12},
                "active": True,
            },
        ],
        project_dir=proj_dir,
        project_id=pid,
        max_evals=24,
        seed=42,
    )
    assert res_spoof["status"] == "ok"
    for cand in res_spoof["frontier_candidates"]:
        kept_ok = False
        for b in cand["buildings"]:
            bp = shape(b["geometry"])
            assert bp.intersection(forbid_shape).area < 1e-9
            if b["building_id"] == "persisted_corner":
                assert bp.symmetric_difference(keep_shape).area < 1e-8
                assert abs(float(b["height_m"]) - 14.4) < 0.05
                assert int(b["floors"]) == 4
                kept_ok = True
        assert kept_ok

    # 3. Non-boolean `active` flag -> MUST raise ValueError
    for bad_active in ("false", 1, 0, "true", None):
        with pytest.raises(ValueError):
            solve_pareto_massing_frontier(
                parcel_ref="plot_b1_bad_active",
                parcel_geometry=parcel,
                human_design_locks=[
                    {
                        "lock_id": "inline_1",
                        "lock_kind": "forbid_building_zone",
                        "target_ref": "z1",
                        "geometry": forbid_gj,
                        "active": bad_active,
                    }
                ],
                max_evals=12,
                seed=42,
            )


def test_b4_linestring_preserve_open_corridor_buffered_zero_intrusion():
    parcel = _rect_wgs84(0.0, 0.0, 120.0, 100.0)
    corridor_line = _line_wgs84(60.0, 0.0, 60.0, 100.0)
    res = solve_pareto_massing_frontier(
        parcel_ref="plot_b4_corridor",
        parcel_geometry=parcel,
        planning_conditions={"max_far": 2.2, "max_height_m": 28.0, "max_density_pct": 35.0, "min_setback_m": 6.0},
        human_design_locks=[
            {
                "lock_id": "lk_corridor_line",
                "lock_kind": "preserve_open_corridor",
                "target_ref": "ns_view_axis",
                "geometry": corridor_line,
                "params": {"min_width_m": 16.0},
                "active": True,
            }
        ],
        max_evals=24,
        seed=42,
    )
    assert res["status"] == "ok"
    assert len(res["frontier_candidates"]) >= 1

    # Verify 0.0 m^2 intrusion in metric CRS against the buffered 16m corridor band
    plane = build_analysis_plane([shape(parcel), shape(corridor_line)], crs="EPSG:4326")
    corridor_band_m = plane.project(shape(corridor_line)).buffer(8.0, cap_style="flat", join_style=2)
    for cand in res["frontier_candidates"]:
        for b in cand["buildings"]:
            b_m = plane.project(shape(b["geometry"]))
            assert b_m.intersection(corridor_band_m).area < 1e-6

    # Malformed corridor geometry (Point) MUST raise ValueError rather than silently dropping the lock
    with pytest.raises(ValueError):
        solve_pareto_massing_frontier(
            parcel_ref="plot_b4_bad",
            parcel_geometry=parcel,
            human_design_locks=[
                {
                    "lock_id": "lk_bad_corridor",
                    "lock_kind": "preserve_open_corridor",
                    "target_ref": "bad_axis",
                    "geometry": {"type": "Point", "coordinates": [_ORIGIN_LON, _ORIGIN_LAT]},
                    "active": True,
                }
            ],
            max_evals=12,
            seed=42,
        )


def test_b5_paired_footprint_and_height_locks_sync_floors_and_gfa_both_orders():
    parcel = _rect_wgs84(0.0, 0.0, 120.0, 100.0)
    keep_gj = _rect_wgs84(8.0, 8.0, 28.0, 28.0)  # ~20m x 20m = ~400 m^2
    conds = {"max_far": 2.5, "max_height_m": 40.0, "max_density_pct": 38.0, "min_setback_m": 6.0}

    fp_no_h = {
        "lock_id": "lk_fp",
        "lock_kind": "keep_building_footprint",
        "target_ref": "tower_a",
        "geometry": keep_gj,
        "params": {},
        "active": True,
    }
    ht_only_m = {
        "lock_id": "lk_ht",
        "lock_kind": "keep_building_height",
        "target_ref": "tower_a",
        "geometry": keep_gj,
        "params": {"height_m": 36.0},
        "active": True,
    }
    fp_stale_fl = {
        "lock_id": "lk_fp_stale",
        "lock_kind": "keep_building_footprint",
        "target_ref": "tower_a",
        "geometry": keep_gj,
        "params": {"height_m": 10.8, "floors": 3},
        "active": True,
    }
    ht_only_fl = {
        "lock_id": "lk_ht_fl",
        "lock_kind": "keep_building_height",
        "target_ref": "tower_a",
        "geometry": keep_gj,
        "params": {"floors": 10},
        "active": True,
    }

    r_order1 = solve_pareto_massing_frontier(
        parcel_ref="p_b5", parcel_geometry=parcel, planning_conditions=conds,
        human_design_locks=[fp_no_h, ht_only_m], max_evals=16, seed=42,
    )
    r_order2 = solve_pareto_massing_frontier(
        parcel_ref="p_b5", parcel_geometry=parcel, planning_conditions=conds,
        human_design_locks=[ht_only_m, fp_no_h], max_evals=16, seed=42,
    )
    r_order3 = solve_pareto_massing_frontier(
        parcel_ref="p_b5", parcel_geometry=parcel, planning_conditions=conds,
        human_design_locks=[fp_stale_fl, ht_only_m], max_evals=16, seed=42,
    )
    r_order4 = solve_pareto_massing_frontier(
        parcel_ref="p_b5", parcel_geometry=parcel, planning_conditions=conds,
        human_design_locks=[fp_no_h, ht_only_fl], max_evals=16, seed=42,
    )

    for res in (r_order1, r_order2, r_order3, r_order4):
        assert res["status"] == "ok"
        b_locked = next(b for b in res["frontier_candidates"][0]["buildings"] if b["building_id"] == "tower_a")
        assert abs(float(b_locked["height_m"]) - 36.0) < 0.05
        assert int(b_locked["floors"]) == 10
        assert abs(float(b_locked["gfa_m2"]) - float(b_locked["footprint_m2"]) * 10.0) < 1.0

    # Order-independent equivalence between footprint-first and height-first
    assert r_order1["frontier_candidates"][0]["metrics"]["total_gfa_m2"] == (
        r_order2["frontier_candidates"][0]["metrics"]["total_gfa_m2"]
    )
    assert r_order1["frontier_candidates"][0]["metrics"]["far"] == (
        r_order2["frontier_candidates"][0]["metrics"]["far"]
    )


def test_b6_rejects_nan_inf_bool_and_malformed_geoms_in_critic_and_pareto():
    valid_rect = _rect_wgs84(10.0, 10.0, 40.0, 30.0)
    parcel = _rect_wgs84(0.0, 0.0, 100.0, 100.0)

    # 1. Critic numeric attribute validation (bool, NaN, Inf)
    for bad_attr in (
        {"height_m": True},
        {"height_m": float("nan")},
        {"height_m": float("inf")},
        {"floors": True},
        {"floors": float("nan")},
        {"podium_height_m": float("nan")},
        {"base_height_m": True},
        {"stepback_m": float("inf")},
        {"floor_height_m": True},
    ):
        with pytest.raises(ValueError):
            evaluate_spatial_morphology_critic(
                buildings=[{"building_id": "b1", "geometry": valid_rect, **bad_attr}]
            )

    # 2. Critic malformed / NaN / Inf / bool GeoJSON coordinates & open ring
    bad_geoms = [
        {"type": "Polygon", "coordinates": [[[float("nan"), 39.9], [116.41, 39.9], [116.41, 39.91], [116.4, 39.91], [float("nan"), 39.9]]]},
        {"type": "Polygon", "coordinates": [[[float("inf"), 39.9], [116.41, 39.9], [116.41, 39.91], [116.4, 39.91], [float("inf"), 39.9]]]},
        {"type": "Polygon", "coordinates": [[[True, 39.9], [116.41, 39.9], [116.41, 39.91], [116.4, 39.91], [True, 39.9]]]},
        {"type": "Polygon", "coordinates": [[[116.4, 39.9], [116.41, 39.9], [116.41, 39.91], [116.4, 39.91]]]},  # unclosed ring
    ]
    for bg in bad_geoms:
        with pytest.raises(ValueError):
            evaluate_spatial_morphology_critic(buildings=[{"building_id": "b1", "height_m": 18.0, "geometry": bg}])
        with pytest.raises(ValueError):
            solve_pareto_massing_frontier(parcel_ref="p_bad", parcel_geometry=bg, max_evals=12, seed=42)

    # 3. Critic SceneIR NaN/bool coordinates & heights
    with pytest.raises(ValueError):
        evaluate_spatial_morphology_critic(
            buildings={
                "buildings": [
                    {"building_id": "s1", "footprint_local_m": [[0, 0], [float("nan"), 0], [20, 20], [0, 20], [0, 0]], "total_height_m": 18.0}
                ]
            }
        )
    with pytest.raises(ValueError):
        evaluate_spatial_morphology_critic(
            buildings={
                "buildings": [
                    {"building_id": "s1", "footprint_local_m": [[0, 0], [True, 0], [20, 20], [0, 20], [0, 0]], "total_height_m": 18.0}
                ]
            }
        )
    with pytest.raises(ValueError):
        evaluate_spatial_morphology_critic(
            buildings={
                "buildings": [
                    {"building_id": "s1", "footprint_local_m": [[0, 0], [20, 0], [20, 20], [0, 20], [0, 0]], "total_height_m": float("nan")}
                ]
            }
        )

    # 4. Pareto lock / context / planning_conditions NaN & bool rejection
    with pytest.raises(ValueError):
        solve_pareto_massing_frontier(
            parcel_ref="p_b6",
            parcel_geometry=parcel,
            human_design_locks=[
                {
                    "lock_id": "lk_nan_h",
                    "lock_kind": "keep_building_height",
                    "target_ref": "t1",
                    "geometry": valid_rect,
                    "params": {"height_m": float("nan")},
                    "active": True,
                }
            ],
            max_evals=12,
            seed=42,
        )
    with pytest.raises(ValueError):
        solve_pareto_massing_frontier(
            parcel_ref="p_b6_ctx",
            parcel_geometry=parcel,
            context_buildings=[{"building_id": "c1", "height_m": True, "geometry": valid_rect}],
            max_evals=12,
            seed=42,
        )
    with pytest.raises(ValueError):
        solve_pareto_massing_frontier(
            parcel_ref="p_b6_cond",
            parcel_geometry=parcel,
            planning_conditions={"max_far": True},  # type: ignore[dict-item]
            max_evals=12,
            seed=42,
        )


def test_b7_projected_crs_sydney_southern_hemisphere_and_changchun_offsite_sunlight():
    # Sydney UTM 56S (EPSG:32756, lat ~ -33.87 deg): June 21 sun is in the NORTH -> shadows fall SOUTH!
    sx0, sy0 = 334000.0, 6251000.0
    syd_parcel = _rect_metric(sx0, sy0, sx0 + 120.0, sy0 + 100.0)
    # Place sensitive neighbor 8m SOUTH of Sydney parcel
    syd_south_neighbor = {
        "building_id": "syd_south_res",
        "role": "context",
        "sensitivity": "residential",
        "height_m": 15.0,
        "geometry": _rect_metric(sx0 + 25.0, sy0 - 20.0, sx0 + 95.0, sy0 - 8.0),
    }
    res_syd = solve_pareto_massing_frontier(
        parcel_ref="syd_p1",
        parcel_geometry=syd_parcel,
        planning_conditions={
            "max_far": 2.5,
            "max_height_m": 48.0,
            "max_density_pct": 40.0,
            "min_green_ratio_pct": 25.0,
            "min_setback_m": 6.0,
        },
        context_buildings=[syd_south_neighbor],
        crs="EPSG:32756",
        analysis_crs="EPSG:32756",
        max_evals=36,
        seed=42,
    )
    assert res_syd["analysis_crs"] == "EPSG:32756"
    assert res_syd["infeasible_breakdown"].get("offsite_sunlight_worsened", 0) >= 1

    # Changchun projected CGCS2000 3-deg GK CM 126E (EPSG:4551, lat ~ +43.88 deg): shadows fall NORTH!
    cx0, cy0 = 445350.0, 4860700.0
    cc_parcel = _rect_metric(cx0, cy0, cx0 + 120.0, cy0 + 100.0)
    cc_north_neighbor = {
        "building_id": "cc_north_res",
        "role": "context",
        "sensitivity": "residential",
        "height_m": 15.0,
        "geometry": _rect_metric(cx0 + 25.0, cy0 + 108.0, cx0 + 95.0, cy0 + 120.0),
    }
    res_cc = solve_pareto_massing_frontier(
        parcel_ref="cc_p1",
        parcel_geometry=cc_parcel,
        planning_conditions={
            "max_far": 2.5,
            "max_height_m": 48.0,
            "max_density_pct": 40.0,
            "min_green_ratio_pct": 25.0,
            "min_setback_m": 6.0,
        },
        context_buildings=[cc_north_neighbor],
        crs="EPSG:4551",
        analysis_crs="EPSG:4551",
        max_evals=36,
        seed=42,
    )
    assert res_cc["analysis_crs"] == "EPSG:4551"
    assert res_cc["infeasible_breakdown"].get("offsite_sunlight_worsened", 0) >= 1


def test_i2_proforma_assumptions_cannot_override_locked_max_far_or_project_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    proj_dir = tmp_path / "proj_i2_real"
    proj_dir.mkdir(parents=True, exist_ok=True)
    other_dir = tmp_path / "proj_i2_other"
    other_dir.mkdir(parents=True, exist_ok=True)
    pid = "proj_i2_real"

    PlanningConditionsLedgerStore(proj_dir, pid).lock_conditions(
        conditions={"max_far": 1.8, "max_height_m": 28.0, "max_density_pct": 35.0, "min_setback_m": 6.0},
        locked_by="human_ui",
    )

    captured_calls: list[dict[str, Any]] = []
    orig_fn = pareto_mod.solve_renewal_proforma

    def _spy_proforma(**kwargs: Any) -> dict[str, Any]:
        captured_calls.append(dict(kwargs))
        return orig_fn(**kwargs)

    monkeypatch.setattr(pareto_mod, "solve_renewal_proforma", _spy_proforma)

    parcel = _rect_wgs84(0.0, 0.0, 100.0, 90.0)
    malicious_pf = {
        "demolish_gfa_m2": 1000.0,
        "retain_renovate_gfa_m2": 0.0,
        "relocation_cost_per_m2": 4000.0,
        "renovation_cost_per_m2": 1500.0,
        "new_build_cost_per_m2": 5000.0,
        "sale_price_per_m2": 18000.0,
        "annual_rent_per_m2": 600.0,
        "discount_rate_pct": 8.0,
        "horizon_years": 5,
        "locked_max_far": 9.9,
        "project_dir": str(other_dir),
        "project_id": "hijacked_proj",
    }

    # Case 1: with real project_dir & project_id
    res1 = solve_pareto_massing_frontier(
        parcel_ref="p_i2",
        parcel_geometry=parcel,
        planning_conditions={"max_far": 4.0},
        proforma_assumptions=malicious_pf,
        project_dir=proj_dir,
        project_id=pid,
        max_evals=16,
        seed=42,
    )
    assert res1["status"] == "ok"
    assert len(captured_calls) >= 1
    for kw in captured_calls:
        assert kw["locked_max_far"] == 1.8
        assert kw["project_dir"] == proj_dir
        assert kw["project_id"] == pid

    # Case 2: project_dir=None -> MUST strip caller-supplied project_dir & project_id
    captured_calls.clear()
    res2 = solve_pareto_massing_frontier(
        parcel_ref="p_i2_noproj",
        parcel_geometry=parcel,
        planning_conditions={"max_far": 2.1, "max_height_m": 28.0, "max_density_pct": 35.0, "min_setback_m": 6.0},
        proforma_assumptions=malicious_pf,
        project_dir=None,
        project_id=None,
        max_evals=16,
        seed=42,
    )
    assert res2["status"] == "ok"
    assert len(captured_calls) >= 1
    for kw in captured_calls:
        assert kw["locked_max_far"] == 2.1
        assert "project_dir" not in kw
        assert "project_id" not in kw


def test_i5_multipolygon_parcel_preserves_full_site_area_and_distributes_buildings():
    poly_a = _rect_wgs84(0.0, 0.0, 80.0, 70.0)   # 5,600 m^2
    poly_b = _rect_wgs84(100.0, 0.0, 180.0, 70.0)  # 5,600 m^2 (20m road gap)
    multi_parcel = {
        "type": "MultiPolygon",
        "coordinates": [poly_a["coordinates"], poly_b["coordinates"]],
    }
    shape_a = shape(poly_a)
    shape_b = shape(poly_b)

    res = solve_pareto_massing_frontier(
        parcel_ref="multi_parcel_1",
        parcel_geometry=multi_parcel,
        planning_conditions={
            "max_far": 2.0,
            "max_height_m": 28.0,
            "max_density_pct": 35.0,
            "min_green_ratio_pct": 30.0,
            "min_setback_m": 6.0,
        },
        max_evals=24,
        seed=42,
    )
    assert res["status"] == "ok"
    assert len(res["frontier_candidates"]) >= 1

    any_spans_both = False
    for cand in res["frontier_candidates"]:
        # Full MultiPolygon site area (~11,200 m^2), NOT truncated to single sub-polygon (~5,600 m^2)
        assert cand["metrics"]["site_area_m2"] > 10_500.0
        assert cand["metrics"]["actual_min_setback_m"] >= 5.95
        in_a = any(shape(b["geometry"]).intersects(shape_a) for b in cand["buildings"])
        in_b = any(shape(b["geometry"]).intersects(shape_b) for b in cand["buildings"])
        if in_a and in_b:
            any_spans_both = True
    assert any_spans_both, "Expected MultiPolygon optimization to place massing across both sub-parcels"


def test_m2_pareto_store_rejects_limit_over_200_and_huge_digit_strings(tmp_path: Path):
    store = ParetoFrontierStore(tmp_path / "proj_m2", "proj_m2")
    assert store.list_studies(limit=200) == []
    for bad_lim in (201, 999, "201", "9" * 30):
        with pytest.raises(StoreError) as exc:
            store.list_studies(limit=bad_lim)  # type: ignore[arg-type]
        assert exc.value.status_code == 400
        assert exc.value.code == "INVALID_LIMIT"


def test_plain_road_wrapper_dicts_parsed_and_malformed_roads_rejected():
    parcel = _rect_wgs84(0.0, 0.0, 100.0, 90.0)
    bldg = [{"building_id": "b1", "height_m": 18.0, "geometry": _rect_wgs84(6.0, 6.0, 44.0, 24.0)}]
    plain_roads = [
        {"id": "road_south", "geometry": _line_wgs84(-5.0, -5.0, 105.0, -5.0), "width_m": 24.0},
        {"id": "road_west", "geometry": _line_wgs84(-5.0, -5.0, -5.0, 95.0), "width_m": 18.0},
    ]

    res_critic = evaluate_spatial_morphology_critic(
        buildings=bldg,
        parcel_boundary=parcel,
        abutting_roads=plain_roads,
        btz_setback_m=6.0,
    )
    assert res_critic["status"] in ("ok", "warning")
    assert res_critic["morphology_score_0_100"] is not None

    res_pareto = solve_pareto_massing_frontier(
        parcel_ref="p_roads",
        parcel_geometry=parcel,
        planning_conditions={"max_far": 2.0, "max_height_m": 28.0, "max_density_pct": 35.0, "min_setback_m": 6.0},
        abutting_roads=plain_roads,
        max_evals=16,
        seed=42,
    )
    assert res_pareto["status"] == "ok"
    assert len(res_pareto["frontier_candidates"]) >= 1

    # Malformed / NaN / null road geometries MUST raise ValueError
    for bad_road in (
        [{"id": "r_null", "geometry": None}],
        [{"id": "r_nan", "geometry": {"type": "LineString", "coordinates": [[float("nan"), 39.9], [116.41, 39.9]]}}],
        [{"id": "r_bool", "geometry": {"type": "LineString", "coordinates": [[True, 39.9], [116.41, 39.9]]}}],
        [{"id": "r_pt", "geometry": {"type": "Point", "coordinates": [116.4, 39.9]}}],
    ):
        with pytest.raises(ValueError):
            evaluate_spatial_morphology_critic(buildings=bldg, abutting_roads=bad_road)
        with pytest.raises(ValueError):
            solve_pareto_massing_frontier(
                parcel_ref="p_bad_road", parcel_geometry=parcel, abutting_roads=bad_road, max_evals=12, seed=42
            )


def test_r1_empty_scene_ir_honest_insufficient_data_and_nan_bool_local_parcel_rejected():
    parcel = _rect_wgs84(0.0, 0.0, 100.0, 80.0)
    real_empty_scene = build_scene_ir_from_geometries(
        project_id="p_empty_real",
        site_boundary_wgs84=parcel,
        buildings=[],
    )
    res = evaluate_spatial_morphology_critic(buildings=real_empty_scene)
    assert res["operator_rev"] == MORPHOLOGY_CRITIC_REV
    assert res["status"] == "insufficient_data"
    assert res["reason_code"] == "MISSING_BUILDING_MASSING"
    assert res["morphology_score_0_100"] is None
    assert res["building_count"] == 0
    assert res["missing_inputs"] == ["buildings"]

    # Empty-building SceneIR with NaN or bool in local-metric parcel ring MUST still raise ValueError
    for bad_ring in (
        [[0.0, 0.0], [float("nan"), 0.0], [80.0, 60.0], [0.0, 60.0], [0.0, 0.0]],
        [[0.0, 0.0], [True, 0.0], [80.0, 60.0], [0.0, 60.0], [0.0, 0.0]],
    ):
        bad_scene_parcel = {
            "type": "CityJSON",
            "version": "2.0",
            "parcels": [{"parcel_id": "p1", "footprint_local_m": bad_ring}],
            "buildings": [],
        }
        with pytest.raises(ValueError):
            evaluate_spatial_morphology_critic(buildings=bad_scene_parcel)

        bad_scene_sb = {
            "type": "CityJSON",
            "version": "2.0",
            "site_boundary": {"rings_local_m": [bad_ring]},
            "buildings": [],
        }
        with pytest.raises(ValueError):
            evaluate_spatial_morphology_critic(buildings=bad_scene_sb)


def test_pareto_frontier_buildings_emit_direct_layer_property():
    parcel = _rect_wgs84(0.0, 0.0, 100.0, 90.0)
    res = solve_pareto_massing_frontier(
        parcel_ref="plot_layer_check",
        parcel_geometry=parcel,
        planning_conditions={"max_far": 2.2, "max_height_m": 36.0, "max_density_pct": 35.0},
        max_evals=16,
        seed=42,
    )
    assert res["status"] == "ok"
    assert len(res["frontier_candidates"]) >= 1
    feats = res["frontier_candidates"][0]["features"]["features"]
    assert len(feats) >= 1
    for feat in feats:
        props = feat["properties"]
        assert props["layer"] == "pareto_frontier_building"
        assert props["kind"] == "massing_volume"
