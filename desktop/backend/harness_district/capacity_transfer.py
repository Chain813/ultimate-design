"""Multi-Parcel Unit Capacity Transmission & Cross-Parcel FAR Transfer Solver (L6-B).

Hard invariants:
- Pure deterministic metric-CRS computation + constrained linear allocation (`scipy.optimize.linprog`
  with deterministic waterfall fallback).
- Strictly obeys L6-A human-locked planning conditions via `resolve_effective_planning_conditions()`
  so receiving parcels NEVER exceed locked `max_far` (even with `transit_tod_bonus_far`).
- Reuses `PEAK_HOUR_TRIP_RATES` and `FACILITY_PER_1000_M2` from `district_fabric.py`.
- Strict C3 honesty: when `population_per_100m2_res is None`, `facility_capacity` returns
  `status="insufficient_data"` with explicit `missing_inputs=["population_per_100m2_res"]`
  (NEVER fabricates population or substitutes 0).
- `solve_district_capacity_transfer` is read-only by default (never mutates `workspace.duckdb`
  or `harness-proposals.duckdb`); explicit persistence lives in `DistrictCapacityTransferStore`
  inside `<project_dir>/harness-proposals.duckdb` using `_DB_LOCK` & `_DB_CONFIG`, with strictly
  `read_only=True` + `_table_exists_ro` on all read methods.
"""
from __future__ import annotations

from contextlib import closing
from decimal import Decimal
import json
import math
from pathlib import Path
from typing import Any
from uuid import uuid4

import duckdb
import numpy as np
from scipy.optimize import linprog
from shapely.geometry import LineString
from shapely.ops import unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_planning.conditions_ledger import (
    _safe_rollback,
    _table_exists_ro,
    resolve_effective_planning_conditions,
)
from desktop.backend.harness_planning.district_fabric import (
    FACILITY_PER_1000_M2,
    PEAK_HOUR_TRIP_RATES,
    _category_weights_for_code,
)
from desktop.backend.harness_planning.three_lines import normalize_landuse_code
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS
from desktop.backend.harness_sp1.store import (
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _encode,
    _init_tables,
    _now_iso,
)

CAPACITY_TRANSFER_REV = "l6b-capacity-transfer.v1"

ALLOWED_ROLES = frozenset({"sending", "receiving", "fixed"})
ALLOWED_TRANSFER_POLICIES = frozenset({
    "tod_priority",
    "proportional_headroom",
    "min_height_impact",
})

DEFAULT_AUTO_MODE_SHARE = 0.30
DEFAULT_AVG_OCCUPANCY = 1.30

_LAYER_COLORS: dict[str, str] = {
    "far_transfer_sending": "#f59e0b",
    "far_transfer_receiving": "#2563eb",
    "far_transfer_fixed": "#64748b",
    "far_transfer_arc": "#06b6d4",
}


def _normalize_analysis_crs(analysis_crs: str | None) -> str | None:
    if analysis_crs is None:
        return None
    if isinstance(analysis_crs, str):
        cleaned = analysis_crs.strip()
        if not cleaned or cleaned.lower() == "auto":
            return None
        return cleaned
    raise ValueError("analysis_crs must be a CRS authority code string, 'auto', or None")


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_val: float | None = None,
    strictly_positive: bool = False,
    max_val: float | None = None,
    allow_none: bool = False,
) -> float | None:
    if value is None:
        if allow_none:
            return None
        raise ValueError(f"{name} is required and must be a finite number")
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{name} must be a finite number (bool is not allowed)")
    fv = float(value)
    if not math.isfinite(fv):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if strictly_positive and fv <= 0.0:
        raise ValueError(f"{name} must be > 0, got {fv}")
    if min_val is not None and fv < min_val:
        raise ValueError(f"{name} must be >= {min_val}, got {fv}")
    if max_val is not None and fv > max_val:
        raise ValueError(f"{name} must be <= {max_val}, got {fv}")
    return fv


def _pcu_per_m2_for_weights(
    weights: dict[str, float],
    *,
    auto_mode_share: float,
    avg_occupancy: float,
) -> float:
    trips_per_100m2 = sum(
        w * PEAK_HOUR_TRIP_RATES.get(cat, PEAK_HOUR_TRIP_RATES["other"])
        for cat, w in weights.items()
        if cat != "green"
    )
    return (trips_per_100m2 / 100.0) * auto_mode_share / avg_occupancy


def _solve_allocation_lp(
    *,
    headrooms: list[float],
    objective_weights: list[float],
    max_total_gfa: float,
    policy: str,
    pcu_rates: list[float] | None = None,
    max_extra_pcu: float | None = None,
) -> list[float]:
    """Allocate transfer GFA across receiving parcels using SciPy HiGHS LP with waterfall fallback."""
    n = len(headrooms)
    if n == 0 or max_total_gfa <= 1e-9 or sum(headrooms) <= 1e-9:
        return [0.0] * n
    if max_extra_pcu is not None and max_extra_pcu <= 1e-9:
        # Only zero-trip-rate parcels could absorb if max_extra_pcu == 0
        if pcu_rates is None or all(r > 1e-12 for r in pcu_rates):
            return [0.0] * n

    c = np.array([-float(w) for w in objective_weights], dtype=float)
    bounds = [(0.0, max(0.0, float(h))) for h in headrooms]

    a_ub_rows: list[list[float]] = [[1.0] * n]
    b_ub_vals: list[float] = [max(0.0, float(max_total_gfa))]
    if pcu_rates is not None and max_extra_pcu is not None:
        a_ub_rows.append([float(r) for r in pcu_rates])
        b_ub_vals.append(max(0.0, float(max_extra_pcu)))

    a_eq: np.ndarray | None = None
    b_eq: np.ndarray | None = None
    if policy == "proportional_headroom":
        active = [i for i, h in enumerate(headrooms) if h > 1e-9]
        if len(active) >= 2:
            eq_rows: list[list[float]] = []
            anchor = active[0]
            h0 = headrooms[anchor]
            for idx in active[1:]:
                hk = headrooms[idx]
                scale = max(h0, hk)
                row = [0.0] * n
                row[anchor] = hk / scale
                row[idx] = -h0 / scale
                eq_rows.append(row)
            a_eq = np.array(eq_rows, dtype=float)
            b_eq = np.zeros(len(eq_rows), dtype=float)

    try:
        if pcu_rates is not None and max_extra_pcu is not None and policy != "proportional_headroom":
            # Two-stage lexicographic LP:
            # Stage 1: maximize total absorbed GFA under headroom + unit cap + traffic cap
            res1 = linprog(
                c=-np.ones(n, dtype=float),
                A_ub=np.array(a_ub_rows, dtype=float),
                b_ub=np.array(b_ub_vals, dtype=float),
                bounds=bounds,
                method="highs",
            )
            if res1.success and res1.x is not None and len(res1.x) == n:
                sol1 = [min(headrooms[i], max(0.0, float(res1.x[i]))) for i in range(n)]
                if all(math.isfinite(v) for v in sol1):
                    g_star = sum(sol1)
                    # Stage 2: maximize policy priority while preserving max feasible absorbed GFA
                    stage2_a_ub = [*a_ub_rows, [-1.0] * n]
                    stage2_b_ub = [*b_ub_vals, -max(0.0, g_star - 1e-5)]
                    res2 = linprog(
                        c=c,
                        A_ub=np.array(stage2_a_ub, dtype=float),
                        b_ub=np.array(stage2_b_ub, dtype=float),
                        bounds=bounds,
                        method="highs",
                    )
                    if res2.success and res2.x is not None and len(res2.x) == n:
                        sol2 = [min(headrooms[i], max(0.0, float(res2.x[i]))) for i in range(n)]
                        if all(math.isfinite(v) for v in sol2):
                            return sol2
                    return sol1
        else:
            res = linprog(
                c=c,
                A_ub=np.array(a_ub_rows, dtype=float),
                b_ub=np.array(b_ub_vals, dtype=float),
                A_eq=a_eq,
                b_eq=b_eq,
                bounds=bounds,
                method="highs",
            )
            if res.success and res.x is not None and len(res.x) == n:
                sol = [min(headrooms[i], max(0.0, float(res.x[i]))) for i in range(n)]
                if all(math.isfinite(v) for v in sol):
                    return sol
    except Exception:
        pass

    return _solve_allocation_waterfall(
        headrooms=headrooms,
        objective_weights=objective_weights,
        max_total_gfa=max_total_gfa,
        policy=policy,
        pcu_rates=pcu_rates,
        max_extra_pcu=max_extra_pcu,
    )


def _solve_allocation_waterfall(
    *,
    headrooms: list[float],
    objective_weights: list[float],
    max_total_gfa: float,
    policy: str,
    pcu_rates: list[float] | None = None,
    max_extra_pcu: float | None = None,
) -> list[float]:
    n = len(headrooms)
    if policy == "proportional_headroom":
        total_h = sum(headrooms)
        if total_h <= 1e-9:
            return [0.0] * n
        lam = min(1.0, max_total_gfa / total_h)
        if pcu_rates is not None and max_extra_pcu is not None:
            full_pcu = sum(pcu_rates[i] * headrooms[i] for i in range(n))
            if full_pcu > 1e-12:
                lam = min(lam, max(0.0, max_extra_pcu) / full_pcu)
        return [max(0.0, headrooms[i] * lam) for i in range(n)]

    prio_order = sorted(range(n), key=lambda i: (-objective_weights[i], i))
    order = prio_order
    if pcu_rates is not None and max_extra_pcu is not None:
        # Check if max_extra_pcu is binding for the policy-priority allocation
        rem_check = max(0.0, max_total_gfa)
        prio_pcu_needed = 0.0
        for idx in prio_order:
            if rem_check <= 1e-9:
                break
            take_check = min(headrooms[idx], rem_check)
            prio_pcu_needed += take_check * pcu_rates[idx]
            rem_check -= take_check
        if prio_pcu_needed > max_extra_pcu + 1e-9:
            order = sorted(range(n), key=lambda i: (pcu_rates[i], -objective_weights[i], i))

    alloc = [0.0] * n
    rem_gfa = max(0.0, max_total_gfa)
    rem_pcu = max(0.0, max_extra_pcu) if max_extra_pcu is not None else None
    for idx in order:
        if rem_gfa <= 1e-9:
            break
        cap = min(headrooms[idx], rem_gfa)
        if rem_pcu is not None and pcu_rates is not None and pcu_rates[idx] > 1e-12:
            cap = min(cap, rem_pcu / pcu_rates[idx])
        take = max(0.0, cap)
        alloc[idx] = take
        rem_gfa -= take
        if rem_pcu is not None and pcu_rates is not None:
            rem_pcu = max(0.0, rem_pcu - take * pcu_rates[idx])
    return alloc


def solve_district_capacity_transfer(
    parcels: list[dict[str, Any]],
    unit_total_gfa_cap_m2: float,
    *,
    population_per_100m2_res: float | None = None,
    district_road_capacity_pcu_hr: float | None = None,
    supplied_facilities_m2: dict[str, float] | None = None,
    transfer_policy: str = "tod_priority",
    project_dir: Path | str | None = None,
    project_id: str | None = None,
    auto_mode_share: float = DEFAULT_AUTO_MODE_SHARE,
    avg_occupancy: float = DEFAULT_AVG_OCCUPANCY,
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Solve multi-parcel unit GFA conservation & cross-parcel FAR transfer."""
    cap_gfa = float(
        _require_finite_float(unit_total_gfa_cap_m2, "unit_total_gfa_cap_m2", strictly_positive=True)
    )
    policy = str(transfer_policy or "").strip().lower()
    if policy not in ALLOWED_TRANSFER_POLICIES:
        raise ValueError(
            f"Unsupported transfer_policy: {transfer_policy!r} "
            f"(expected one of {sorted(ALLOWED_TRANSFER_POLICIES)})"
        )
    pop_density = _require_finite_float(
        population_per_100m2_res,
        "population_per_100m2_res",
        strictly_positive=True,
        allow_none=True,
    )
    road_cap = _require_finite_float(
        district_road_capacity_pcu_hr,
        "district_road_capacity_pcu_hr",
        strictly_positive=True,
        allow_none=True,
    )
    mode_share = float(
        _require_finite_float(auto_mode_share, "auto_mode_share", min_val=0.05, max_val=0.95)
    )
    occ = float(
        _require_finite_float(avg_occupancy, "avg_occupancy", min_val=1.0, max_val=4.0)
    )
    crs_norm = _normalize_analysis_crs(analysis_crs)

    supplied_clean: dict[str, float] | None = None
    if supplied_facilities_m2 is not None:
        if not isinstance(supplied_facilities_m2, dict):
            raise ValueError("supplied_facilities_m2 must be a dictionary or None")
        supplied_clean = {}
        for k, v in supplied_facilities_m2.items():
            fv = _require_finite_float(v, f"supplied_facilities_m2.{k}", min_val=0.0)
            supplied_clean[str(k).strip()] = float(fv)

    if not isinstance(parcels, (list, tuple)) or not parcels:
        return {
            "operator_rev": CAPACITY_TRANSFER_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "reason_code": "NO_PARCELS",
            "transfer_policy": policy,
            "unit_total_gfa_cap_m2": round(cap_gfa, 2),
            "before_unit_gfa_m2": 0.0,
            "after_unit_gfa_m2": 0.0,
            "sending_deficit_gfa_m2": 0.0,
            "total_receiving_headroom_gfa_m2": 0.0,
            "total_transferred_gfa_m2": 0.0,
            "unabsorbed_gfa_m2": 0.0,
            "unit_balance_ok": False,
            "traffic_capacity_status": "insufficient_data",
            "traffic_analysis": None,
            "facility_capacity": {
                "status": "insufficient_data",
                "reason_code": "NO_PARCELS",
                "missing_inputs": ["parcels"],
                "estimated_population": None,
                "residential_gfa_m2": None,
                "requirements_m2": None,
                "supplied_m2": supplied_clean,
                "deficits_m2": None,
            },
            "locked_conditions_meta": {
                "locked_active": False,
                "locked_revision": None,
                "conditions_digest": None,
                "locked_condition_enforced": False,
                "locked_max_far": None,
                "locked_max_height_m": None,
                "clamped_fields": [],
                "clamped_parcels": [],
            },
            "parcels": [],
            "transfer_flows": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    # Parse & validate every parcel
    parsed: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    wgs_geoms: list[Any] = []
    for idx, item in enumerate(parcels):
        if not isinstance(item, dict):
            raise ValueError(f"parcels[{idx}] must be a dictionary")
        pid = str(item.get("parcel_id") or item.get("id") or f"parcel_{idx + 1}").strip()
        if not pid:
            raise ValueError(f"parcels[{idx}].parcel_id must be non-empty")
        if pid in seen_ids:
            raise ValueError(f"Duplicate parcel_id: {pid!r}")
        seen_ids.add(pid)

        role = str(item.get("role") or "fixed").strip().lower()
        if role not in ALLOWED_ROLES:
            raise ValueError(f"Parcel {pid}: invalid role {role!r} (expected {sorted(ALLOWED_ROLES)})")

        wgs_geom = None
        if item.get("geometry") is not None:
            try:
                geoms = extract_geometries(item["geometry"], allowed_kinds=("Polygon", "MultiPolygon"))
            except _GEOM_ERRORS as exc:
                raise ValueError(f"Parcel {pid}: invalid geometry") from exc
            if not geoms:
                raise ValueError(f"Parcel {pid}: empty geometry")
            wgs_geom = unary_union(geoms) if len(geoms) > 1 else geoms[0]
            wgs_geoms.append(wgs_geom)

        area_in = _require_finite_float(
            item.get("area_m2"),
            f"parcels[{pid}].area_m2",
            strictly_positive=True,
            allow_none=True,
        )
        if area_in is None and wgs_geom is None:
            raise ValueError(f"Parcel {pid}: requires either geometry or positive area_m2")

        base_far = float(
            _require_finite_float(item.get("base_far"), f"parcels[{pid}].base_far", min_val=0.0, max_val=30.0)
        )
        max_far_in = _require_finite_float(
            item.get("max_far"),
            f"parcels[{pid}].max_far",
            min_val=0.0,
            max_val=30.0,
            allow_none=True,
        )
        min_far_in = _require_finite_float(
            item.get("min_far"),
            f"parcels[{pid}].min_far",
            min_val=0.0,
            max_val=30.0,
            allow_none=True,
        )
        max_height_in = _require_finite_float(
            item.get("max_height_m"),
            f"parcels[{pid}].max_height_m",
            strictly_positive=True,
            max_val=650.0,
            allow_none=True,
        )
        achievable_in = _require_finite_float(
            item.get("achievable_gfa_m2"),
            f"parcels[{pid}].achievable_gfa_m2",
            min_val=0.0,
            allow_none=True,
        )
        tod_bonus = float(
            _require_finite_float(
                item.get("transit_tod_bonus_far", 0.0),
                f"parcels[{pid}].transit_tod_bonus_far",
                min_val=0.0,
                max_val=10.0,
            )
        )
        parcel_locked_far = _require_finite_float(
            item.get("locked_max_far"),
            f"parcels[{pid}].locked_max_far",
            strictly_positive=True,
            max_val=30.0,
            allow_none=True,
        )
        protected_heritage = item.get("protected_heritage", False)
        if not isinstance(protected_heritage, bool):
            raise ValueError(f"Parcel {pid}: protected_heritage must be boolean")

        lu_raw = str(item.get("landuse_code") or "").strip()
        lu_info = normalize_landuse_code(lu_raw)
        weights = _category_weights_for_code(lu_raw)

        parsed.append({
            "parcel_id": pid,
            "role": role,
            "wgs_geom": wgs_geom,
            "proj_geom": None,
            "area_in": area_in,
            "area_m2": 0.0,
            "landuse_raw": lu_raw,
            "landuse_code": lu_info["gb_code"] or lu_raw,
            "landuse_label": lu_info["label"],
            "weights": weights,
            "pcu_per_m2": _pcu_per_m2_for_weights(
                weights,
                auto_mode_share=mode_share,
                avg_occupancy=occ,
            ),
            "base_far": base_far,
            "max_far_in": max_far_in,
            "min_far_in": min_far_in,
            "max_height_in": max_height_in,
            "achievable_in": achievable_in,
            "tod_bonus": tod_bonus,
            "parcel_locked_far": parcel_locked_far,
            "protected_heritage": protected_heritage,
        })

    # Project geometries in a single metric plane
    plane = build_analysis_plane(wgs_geoms, crs="EPSG:4326", analysis_crs=crs_norm) if wgs_geoms else None
    for p in parsed:
        if plane is not None and p["wgs_geom"] is not None:
            p["proj_geom"] = plane.project(p["wgs_geom"])
            geom_area = float(p["proj_geom"].area)
            p["area_m2"] = float(p["area_in"]) if p["area_in"] is not None else geom_area
        else:
            p["area_m2"] = float(p["area_in"])
        if p["area_m2"] <= 0.0:
            raise ValueError(f"Parcel {p['parcel_id']}: computed area_m2 must be > 0")

    # Resolve base L6-A locked planning conditions ONCE (strictly read-only, zero N+1 DB opens)
    base_locked_cond, base_locked_meta = resolve_effective_planning_conditions(
        project_dir,
        project_id,
        caller_conditions={},
    )
    locked_active = bool(base_locked_meta.get("locked_active", False))
    locked_max_far: float | None = (
        float(base_locked_cond["max_far"])
        if locked_active and base_locked_cond.get("max_far") is not None
        else None
    )
    locked_max_height: float | None = (
        float(base_locked_cond["max_height_m"])
        if locked_active and base_locked_cond.get("max_height_m") is not None
        else None
    )
    locked_min_far: float | None = (
        float(base_locked_cond["min_far"])
        if locked_active and base_locked_cond.get("min_far") is not None
        else None
    )
    clamped_fields_all: set[str] = set(base_locked_meta.get("clamped_fields") or [])
    clamped_parcels: list[str] = []

    # 1. Baseline unit GFA, sending deficit, and receiving statutory headroom
    before_unit_gfa = 0.0
    sending_deficit_total = 0.0
    receiving_indices: list[int] = []
    sending_indices: list[int] = []

    for idx, p in enumerate(parsed):
        before_gfa = p["area_m2"] * p["base_far"]
        p["before_gfa_m2"] = before_gfa
        before_unit_gfa += before_gfa

        if p["role"] == "sending":
            sending_indices.append(idx)
            if p["achievable_in"] is not None:
                achievable_gfa = min(before_gfa, p["achievable_in"])
            elif p["max_far_in"] is not None and p["max_far_in"] < p["base_far"]:
                achievable_gfa = p["area_m2"] * p["max_far_in"]
            else:
                achievable_gfa = before_gfa
            deficit = max(0.0, before_gfa - achievable_gfa)
            p["achievable_gfa_m2"] = achievable_gfa
            p["sending_deficit_m2"] = deficit
            p["effective_max_far"] = round(achievable_gfa / p["area_m2"], 6)
            p["effective_max_height_m"] = p["max_height_in"]
            p["headroom_gfa_m2"] = 0.0
            p["locked_far_tighter"] = False
            sending_deficit_total += deficit

        elif p["role"] == "receiving":
            receiving_indices.append(idx)
            raw_max_far = p["max_far_in"] if p["max_far_in"] is not None else p["base_far"]
            candidate_far = raw_max_far + p["tod_bonus"]
            eff_max_far = candidate_far
            eff_max_height = p["max_height_in"]
            p_clamped: list[str] = []
            locked_far_tighter = False

            if locked_max_far is not None:
                if eff_max_far > locked_max_far + 1e-9:
                    eff_max_far = locked_max_far
                    p_clamped.append("max_far")
                    locked_far_tighter = True
                elif p["base_far"] > locked_max_far + 1e-5:
                    locked_far_tighter = True

            if locked_max_height is not None:
                if eff_max_height is None:
                    eff_max_height = locked_max_height
                elif eff_max_height > locked_max_height + 1e-9:
                    eff_max_height = locked_max_height
                    p_clamped.append("max_height_m")

            if (
                locked_min_far is not None
                and p["min_far_in"] is not None
                and p["min_far_in"] < locked_min_far - 1e-9
            ):
                p_clamped.append("min_far")

            if p["parcel_locked_far"] is not None:
                if eff_max_far > p["parcel_locked_far"] + 1e-9:
                    eff_max_far = float(p["parcel_locked_far"])
                    if "max_far" not in p_clamped:
                        p_clamped.append("max_far")
                    locked_far_tighter = True
                elif p["base_far"] > p["parcel_locked_far"] + 1e-5:
                    locked_far_tighter = True

            if p_clamped:
                clamped_fields_all.update(p_clamped)
                clamped_parcels.append(p["parcel_id"])

            p["effective_max_far"] = eff_max_far
            p["effective_max_height_m"] = eff_max_height
            p["headroom_gfa_m2"] = max(0.0, p["area_m2"] * eff_max_far - before_gfa)
            p["locked_far_tighter"] = locked_far_tighter
            p["sending_deficit_m2"] = 0.0

        else:  # fixed
            p["effective_max_far"] = p["max_far_in"] if p["max_far_in"] is not None else p["base_far"]
            p["effective_max_height_m"] = p["max_height_in"]
            p["headroom_gfa_m2"] = 0.0
            p["locked_far_tighter"] = False
            p["sending_deficit_m2"] = 0.0

    # Baseline floor GFA (sending parcels at achievable, others at baseline)
    gfa_floor = before_unit_gfa - sending_deficit_total
    unit_cap_exceeded_at_floor = gfa_floor > cap_gfa + 1e-4
    unit_cap_room = max(0.0, cap_gfa - gfa_floor)
    max_transfer_budget = min(sending_deficit_total, unit_cap_room)

    # Compute policy objective weights for receiving parcels (all strictly positive -> maximize absorbed GFA)
    recv_headrooms = [parsed[i]["headroom_gfa_m2"] for i in receiving_indices]
    recv_pcu_rates = [parsed[i]["pcu_per_m2"] for i in receiving_indices]
    total_receiving_headroom = sum(recv_headrooms)

    if policy == "tod_priority":
        obj_weights = [
            1.0
            + 0.5 * min(parsed[i]["tod_bonus"], 4.0)
            + 0.01 * min(parsed[i]["effective_max_far"], 20.0)
            - 1e-6 * rank
            for rank, i in enumerate(receiving_indices)
        ]
    elif policy == "min_height_impact":
        raw_impacts = [
            (1.0 / max(parsed[i]["area_m2"], 1.0))
            * (1.0 + parsed[i]["base_far"])
            / (1.0 + float(parsed[i]["effective_max_height_m"] or 50.0) / 50.0)
            for i in receiving_indices
        ]
        max_imp = max(raw_impacts) if raw_impacts else 1.0
        min_imp = min(raw_impacts) if raw_impacts else 0.0
        span = max(max_imp - min_imp, 1e-12)
        obj_weights = [
            1.5 - 0.5 * ((imp - min_imp) / span) - 1e-6 * rank
            for rank, imp in enumerate(raw_impacts)
        ]
    else:  # proportional_headroom
        obj_weights = [1.0] * len(receiving_indices)

    # Traffic baselines
    before_peak_pcu = sum(p["before_gfa_m2"] * p["pcu_per_m2"] for p in parsed)
    baseline_post_send_pcu = sum(
        (p["achievable_gfa_m2"] if p["role"] == "sending" else p["before_gfa_m2"]) * p["pcu_per_m2"]
        for p in parsed
    )

    # Step 2a: Solve statutory allocation without traffic cap first to evaluate unconstrained traffic demand
    demand_alloc = _solve_allocation_lp(
        headrooms=recv_headrooms,
        objective_weights=obj_weights,
        max_total_gfa=max_transfer_budget,
        policy=policy,
    )
    demand_transferred = sum(demand_alloc)
    unconstrained_post_pcu = baseline_post_send_pcu + sum(
        demand_alloc[k] * recv_pcu_rates[k] for k in range(len(receiving_indices))
    )

    # Step 2b: Apply district road capacity constraint if provided
    traffic_curtailed_gfa = 0.0
    overflow_pcu = 0.0
    baseline_overflow_pcu = max(0.0, baseline_post_send_pcu - road_cap) if road_cap is not None else 0.0
    if road_cap is None:
        final_alloc = demand_alloc
        post_transfer_pcu = unconstrained_post_pcu
        traffic_capacity_status = "insufficient_data"
    elif unconstrained_post_pcu <= road_cap + 1e-6:
        final_alloc = demand_alloc
        post_transfer_pcu = unconstrained_post_pcu
        traffic_capacity_status = "ok"
    elif baseline_post_send_pcu > road_cap + 1e-6:
        # Even zero transfer already exceeds road capacity
        final_alloc = [0.0] * len(receiving_indices)
        post_transfer_pcu = baseline_post_send_pcu
        overflow_pcu = max(0.0, unconstrained_post_pcu - road_cap)
        traffic_curtailed_gfa = demand_transferred
        traffic_capacity_status = "blocked"
    else:
        # Re-solve LP with linear peak-hour traffic cap
        extra_pcu_room = max(0.0, road_cap - baseline_post_send_pcu)
        safe_alloc = _solve_allocation_lp(
            headrooms=recv_headrooms,
            objective_weights=obj_weights,
            max_total_gfa=max_transfer_budget,
            policy=policy,
            pcu_rates=recv_pcu_rates,
            max_extra_pcu=extra_pcu_room,
        )
        safe_transferred = sum(safe_alloc)
        post_transfer_pcu = baseline_post_send_pcu + sum(
            safe_alloc[k] * recv_pcu_rates[k] for k in range(len(receiving_indices))
        )
        final_alloc = safe_alloc
        traffic_curtailed_gfa = max(0.0, demand_transferred - safe_transferred)
        if traffic_curtailed_gfa > 1e-2 or post_transfer_pcu > road_cap + 1e-3:
            overflow_pcu = max(0.0, unconstrained_post_pcu - road_cap)
            traffic_capacity_status = "blocked"
        else:
            traffic_capacity_status = "ok"

    # Assign final per-parcel post-transfer metrics
    alloc_by_idx = {receiving_indices[k]: final_alloc[k] for k in range(len(receiving_indices))}
    total_transferred = sum(final_alloc)
    unabsorbed_gfa = max(0.0, sending_deficit_total - total_transferred)
    after_unit_gfa = gfa_floor + total_transferred

    parcel_rows: list[dict[str, Any]] = []
    overlay_features: list[dict[str, Any]] = []
    all_receiving_within_cap = True
    any_receiving_exceeds_locked_far = False

    post_res_gfa = 0.0
    post_public_service_gfa = 0.0
    post_green_area = 0.0

    for idx, p in enumerate(parsed):
        if p["role"] == "sending":
            after_gfa = p["achievable_gfa_m2"]
            delta_gfa = -p["sending_deficit_m2"]
            layer_name = "far_transfer_sending"
        elif p["role"] == "receiving":
            gain = alloc_by_idx.get(idx, 0.0)
            after_gfa = p["before_gfa_m2"] + gain
            delta_gfa = gain
            layer_name = "far_transfer_receiving"
            if (after_gfa / p["area_m2"]) > p["effective_max_far"] + 1e-5:
                all_receiving_within_cap = False
                if p.get("locked_far_tighter"):
                    any_receiving_exceeds_locked_far = True
        else:
            after_gfa = p["before_gfa_m2"]
            delta_gfa = 0.0
            layer_name = "far_transfer_fixed"

        after_far = after_gfa / p["area_m2"]
        p["after_gfa_m2"] = after_gfa
        p["after_far"] = after_far
        p["transferred_gfa_m2"] = delta_gfa

        post_res_gfa += after_gfa * p["weights"].get("residential", 0.0)
        post_public_service_gfa += after_gfa * p["weights"].get("public_service", 0.0)
        post_green_area += p["area_m2"] * p["weights"].get("green", 0.0)

        row = {
            "parcel_id": p["parcel_id"],
            "role": p["role"],
            "landuse_code": p["landuse_code"],
            "landuse_label": p["landuse_label"],
            "area_m2": round(p["area_m2"], 2),
            "before_far": round(p["base_far"], 4),
            "after_far": round(after_far, 4),
            "effective_max_far": round(p["effective_max_far"], 4),
            "before_gfa_m2": round(p["before_gfa_m2"], 2),
            "after_gfa_m2": round(after_gfa, 2),
            "transferred_gfa_m2": round(delta_gfa, 2),
            "headroom_gfa_m2": round(p["headroom_gfa_m2"], 2),
            "protected_heritage": p["protected_heritage"],
        }
        parcel_rows.append(row)

        if plane is not None and p["proj_geom"] is not None:
            gj = safe_geojson_output(plane, p["proj_geom"])
            if gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": gj,
                    "properties": {
                        "layer": layer_name,
                        "color": _LAYER_COLORS[layer_name],
                        **row,
                    },
                })

    # Flow arcs from sending centroids to receiving centroids
    transfer_flows: list[dict[str, Any]] = []
    if sending_deficit_total > 1e-6 and total_transferred > 1e-6:
        for s_idx in sending_indices:
            sp = parsed[s_idx]
            if sp["sending_deficit_m2"] <= 1e-6:
                continue
            share = sp["sending_deficit_m2"] / sending_deficit_total
            for r_idx in receiving_indices:
                rp = parsed[r_idx]
                gain = alloc_by_idx.get(r_idx, 0.0)
                if gain <= 1e-6:
                    continue
                flow_m2 = gain * share
                flow_entry = {
                    "from_parcel_id": sp["parcel_id"],
                    "to_parcel_id": rp["parcel_id"],
                    "transferred_gfa_m2": round(flow_m2, 2),
                }
                transfer_flows.append(flow_entry)
                if (
                    plane is not None
                    and sp["proj_geom"] is not None
                    and rp["proj_geom"] is not None
                ):
                    c1 = sp["proj_geom"].centroid
                    c2 = rp["proj_geom"].centroid
                    if c1.distance(c2) > 1e-3:
                        arc_geom = LineString([(c1.x, c1.y), (c2.x, c2.y)])
                        arc_gj = safe_geojson_output(plane, arc_geom)
                        if arc_gj is not None:
                            overlay_features.append({
                                "type": "Feature",
                                "geometry": arc_gj,
                                "properties": {
                                    "layer": "far_transfer_arc",
                                    "color": _LAYER_COLORS["far_transfer_arc"],
                                    **flow_entry,
                                },
                            })

    # 3. GB 50180 Public Facility Capacity Check (strict C3 honesty)
    if pop_density is None:
        facility_capacity: dict[str, Any] = {
            "status": "insufficient_data",
            "reason_code": "MISSING_POPULATION_DENSITY",
            "missing_inputs": ["population_per_100m2_res"],
            "estimated_population": None,
            "residential_gfa_m2": round(post_res_gfa, 2),
            "requirements_m2": None,
            "supplied_m2": supplied_clean,
            "deficits_m2": None,
        }
    else:
        est_pop = (post_res_gfa / 100.0) * pop_density
        k_pop = est_pop / 1000.0
        reqs = {k: round(v * k_pop, 2) for k, v in FACILITY_PER_1000_M2.items()}
        supplied_eff: dict[str, float] = {
            "public_service_gfa_m2": round(post_public_service_gfa, 2),
            "public_green_m2": round(post_green_area, 2),
        }
        check_keys = ["public_service_gfa_m2", "public_green_m2"]
        if supplied_clean:
            for k, v in supplied_clean.items():
                supplied_eff[k] = round(v, 2)
                if k in reqs and k not in check_keys:
                    check_keys.append(k)

        deficits: dict[str, float] = {}
        for k in check_keys:
            req_val = reqs.get(k, 0.0)
            sup_val = supplied_eff.get(k, 0.0)
            gap = max(0.0, req_val - sup_val)
            deficits[k] = round(gap, 2)
        has_deficit = any(d > 1e-4 for d in deficits.values())
        facility_capacity = {
            "status": "blocked" if has_deficit else "ok",
            "reason_code": "FACILITY_CAPACITY_DEFICIT" if has_deficit else "OK",
            "missing_inputs": [],
            "estimated_population": round(est_pop, 1),
            "residential_gfa_m2": round(post_res_gfa, 2),
            "requirements_m2": reqs,
            "supplied_m2": supplied_eff,
            "deficits_m2": deficits,
        }

    # 4. Aggregate overall status & unit balance
    unit_gfa_within_cap = after_unit_gfa <= cap_gfa + 1e-3
    unit_balance_ok = (
        unit_gfa_within_cap
        and all_receiving_within_cap
        and (unabsorbed_gfa <= 0.05)
    )

    if unit_cap_exceeded_at_floor or not unit_gfa_within_cap:
        overall_status = "blocked"
        reason_code = "UNIT_GFA_CAP_EXCEEDED"
    elif not all_receiving_within_cap:
        overall_status = "blocked"
        reason_code = (
            "RECEIVING_PARCEL_EXCEEDS_LOCKED_FAR"
            if any_receiving_exceeds_locked_far
            else "RECEIVING_PARCEL_EXCEEDS_MAX_FAR"
        )
    elif traffic_capacity_status == "blocked":
        overall_status = "blocked"
        reason_code = "TRAFFIC_CAPACITY_OVERFLOW"
    elif facility_capacity["status"] == "blocked":
        overall_status = "blocked"
        reason_code = "FACILITY_CAPACITY_DEFICIT"
    elif unabsorbed_gfa > 0.05:
        overall_status = "ok"
        reason_code = "PARTIAL_TRANSFER_ABSORPTION"
    else:
        overall_status = "ok"
        reason_code = "OK"

    locked_conditions_meta = {
        "locked_active": bool(base_locked_meta.get("locked_active", False)),
        "locked_revision": base_locked_meta.get("locked_revision"),
        "conditions_digest": base_locked_meta.get("conditions_digest"),
        "locked_condition_enforced": bool(base_locked_meta.get("locked_condition_enforced", False)),
        "locked_max_far": base_locked_cond.get("max_far") if base_locked_meta.get("locked_active") else None,
        "locked_max_height_m": (
            base_locked_cond.get("max_height_m") if base_locked_meta.get("locked_active") else None
        ),
        "clamped_fields": sorted(clamped_fields_all),
        "clamped_parcels": clamped_parcels,
    }

    return {
        "operator_rev": CAPACITY_TRANSFER_REV,
        "analysis_crs": plane.dst.to_string() if plane is not None else None,
        "status": overall_status,
        "reason_code": reason_code,
        "transfer_policy": policy,
        "unit_total_gfa_cap_m2": round(cap_gfa, 2),
        "before_unit_gfa_m2": round(before_unit_gfa, 2),
        "after_unit_gfa_m2": round(after_unit_gfa, 2),
        "sending_deficit_gfa_m2": round(sending_deficit_total, 2),
        "total_receiving_headroom_gfa_m2": round(total_receiving_headroom, 2),
        "total_transferred_gfa_m2": round(total_transferred, 2),
        "unabsorbed_gfa_m2": round(unabsorbed_gfa, 2),
        "unit_balance_ok": unit_balance_ok,
        "traffic_capacity_status": traffic_capacity_status,
        "traffic_analysis": {
            "before_peak_hour_pcu_hr": round(before_peak_pcu, 2),
            "baseline_post_send_pcu_hr": round(baseline_post_send_pcu, 2),
            "unconstrained_post_transfer_pcu_hr": round(unconstrained_post_pcu, 2),
            "post_transfer_pcu_hr": round(post_transfer_pcu, 2),
            "district_road_capacity_pcu_hr": round(road_cap, 2) if road_cap is not None else None,
            "overflow_pcu_hr": round(overflow_pcu, 2),
            "baseline_overflow_pcu_hr": round(baseline_overflow_pcu, 2),
            "traffic_curtailed_gfa_m2": round(traffic_curtailed_gfa, 2),
            "assumptions": {
                "auto_mode_share": mode_share,
                "avg_occupancy": occ,
            },
        },
        "facility_capacity": facility_capacity,
        "locked_conditions_meta": locked_conditions_meta,
        "parcels": parcel_rows,
        "transfer_flows": transfer_flows,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


def _init_capacity_transfer_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS district_capacity_transfers (
            project_id VARCHAR NOT NULL,
            transfer_id VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            transfer_policy VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            unit_total_gfa_cap_m2 DOUBLE NOT NULL,
            total_transferred_gfa_m2 DOUBLE NOT NULL,
            unabsorbed_gfa_m2 DOUBLE NOT NULL,
            unit_balance_ok BOOLEAN NOT NULL,
            analysis_crs VARCHAR,
            request_json VARCHAR NOT NULL,
            result_json VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, transfer_id)
        )
    """)


class DistrictCapacityTransferStore:
    """Isolated DuckDB store for unit capacity transfer audits inside harness-proposals.duckdb."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_dict(row) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "transfer_id": row[1],
            "title": row[2],
            "transfer_policy": row[3],
            "status": row[4],
            "reason_code": row[5],
            "unit_total_gfa_cap_m2": float(row[6]),
            "total_transferred_gfa_m2": float(row[7]),
            "unabsorbed_gfa_m2": float(row[8]),
            "unit_balance_ok": bool(row[9]),
            "analysis_crs": row[10],
            "request": json.loads(row[11]),
            "result": json.loads(row[12]),
            "created_at": row[13],
        }

    def save_transfer(
        self,
        *,
        title: str,
        request_payload: dict[str, Any],
        result: dict[str, Any],
        transfer_id: str | None = None,
    ) -> dict[str, Any]:
        tid = (
            _check_ref(transfer_id, "INVALID_TRANSFER_ID")
            if transfer_id is not None
            else f"cap_{uuid4().hex[:12]}"
        )
        clean_title = str(title or "").strip()[:120] or f"capacity_transfer_{tid[-6:]}"
        now = _now_iso()
        req_json = _encode(request_payload if isinstance(request_payload, dict) else {})
        res_json = _encode(result if isinstance(result, dict) else {})

        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_capacity_transfer_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    exists = db.execute(
                        "SELECT 1 FROM district_capacity_transfers WHERE project_id = ? AND transfer_id = ?",
                        [self.project_id, tid],
                    ).fetchone()
                    if exists is not None:
                        raise StoreError("DUPLICATE_TRANSFER_ID", 409)
                    db.execute(
                        """
                        INSERT INTO district_capacity_transfers(
                            project_id, transfer_id, title, transfer_policy, status, reason_code,
                            unit_total_gfa_cap_m2, total_transferred_gfa_m2, unabsorbed_gfa_m2,
                            unit_balance_ok, analysis_crs, request_json, result_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            tid,
                            clean_title,
                            str(result.get("transfer_policy") or "tod_priority")[:40],
                            str(result.get("status") or "ok")[:32],
                            str(result.get("reason_code") or "OK")[:64],
                            float(result.get("unit_total_gfa_cap_m2") or 0.0),
                            float(result.get("total_transferred_gfa_m2") or 0.0),
                            float(result.get("unabsorbed_gfa_m2") or 0.0),
                            bool(result.get("unit_balance_ok", False)),
                            result.get("analysis_crs"),
                            req_json,
                            res_json,
                            now,
                        ],
                    )
                    db.execute("COMMIT")
                except Exception:
                    _safe_rollback(db)
                    raise
        return self.get_transfer(tid)

    def list_transfers(self, *, limit: int = 30) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise StoreError("INVALID_LIMIT")
        cap = max(1, min(100, limit))
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "district_capacity_transfers"):
                    return []
                rows = db.execute(
                    """
                    SELECT project_id, transfer_id, title, transfer_policy, status, reason_code,
                           unit_total_gfa_cap_m2, total_transferred_gfa_m2, unabsorbed_gfa_m2,
                           unit_balance_ok, analysis_crs, request_json, result_json, created_at
                    FROM district_capacity_transfers
                    WHERE project_id = ?
                    ORDER BY created_at DESC, transfer_id DESC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                return [self._row_to_dict(r) for r in rows]

    def get_transfer(self, transfer_id: str) -> dict[str, Any]:
        tid = _check_ref(transfer_id, "INVALID_TRANSFER_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                raise StoreError("TRANSFER_NOT_FOUND", 404)
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "district_capacity_transfers"):
                    raise StoreError("TRANSFER_NOT_FOUND", 404)
                row = db.execute(
                    """
                    SELECT project_id, transfer_id, title, transfer_policy, status, reason_code,
                           unit_total_gfa_cap_m2, total_transferred_gfa_m2, unabsorbed_gfa_m2,
                           unit_balance_ok, analysis_crs, request_json, result_json, created_at
                    FROM district_capacity_transfers
                    WHERE project_id = ? AND transfer_id = ?
                    """,
                    [self.project_id, tid],
                ).fetchone()
                if row is None:
                    raise StoreError("TRANSFER_NOT_FOUND", 404)
                return self._row_to_dict(row)
