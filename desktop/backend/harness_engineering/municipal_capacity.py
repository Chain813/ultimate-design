"""Municipal Engineering Utilities Capacity Balance & NIMBY / Safety Facility Siting (L6-C).

Standards basis:
- Water supply unit GFA demand (GB 50282)
- Urban sewage discharge coefficient 0.85 (GB 50014)
- Urban electric load density & simultaneity factor (GB/T 50293)
- Northern district heating load density for Climate Zones I & II (CJJ/T 34)
- Municipal NIMBY separation buffers (110kV/220kV substations, waste transfer stations,
  sewage pump stations) & urban fire station coverage radius <= 2500m (GB 51080)

Hard invariants:
- C3 separation: deterministic computed `demands` are always returned; missing upstream
  `available_capacities` strictly mark `capacity_balance.status == "insufficient_data"`
  and populate `missing_inputs` (NEVER assuming unlimited supply or substituting 0).
- `MunicipalCapacityStore` persists `municipal_capacity_audits` exclusively inside
  `<project_dir>/harness-proposals.duckdb` using `_DB_LOCK`, `_DB_CONFIG`, and strictly
  `read_only=True` + `_table_exists_ro` on reads (0-byte read immutability).
"""
from __future__ import annotations

from contextlib import closing
import json
import math
from pathlib import Path
from typing import Any
from uuid import uuid4

import duckdb
from shapely import make_valid
from shapely.geometry import LineString
from shapely.ops import nearest_points, unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _now_iso,
    _num,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_planning.conditions_ledger import _safe_rollback, _table_exists_ro
from desktop.backend.harness_sp1.store import (
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _digest,
    _encode,
    _init_tables,
    parse_store_limit,
)

MUNICIPAL_CAPACITY_REV = "l6c-municipal-capacity.v1"

ALLOWED_PROGRAM_KEYS = ("residential", "commercial", "office", "public_service", "industrial")
ALLOWED_CLIMATE_ZONES = frozenset({"I", "II", "III", "IV", "V", "VI", "VII"})
HEATING_CLIMATE_ZONES = frozenset({"I", "II"})

# National engineering demand norms per square meter of GFA
WATER_M3_PER_M2_DAY: dict[str, float] = {
    "residential": 0.0055,
    "commercial": 0.0080,
    "office": 0.0040,
    "public_service": 0.0060,
    "industrial": 0.0070,
}
SEWAGE_DISCHARGE_RATIO = 0.85
ELECTRIC_W_PER_M2: dict[str, float] = {
    "residential": 45.0,
    "commercial": 90.0,
    "office": 70.0,
    "public_service": 65.0,
    "industrial": 80.0,
}
HEATING_W_PER_M2: dict[str, float] = {
    "residential": 42.0,
    "commercial": 65.0,
    "office": 65.0,
    "public_service": 55.0,
    "industrial": 50.0,
}

# NIMBY minimum separation distances (m) from sensitive receptors
NIMBY_FACILITY_KINDS = frozenset({
    "substation_110kv",
    "substation_220kv",
    "waste_transfer_station",
    "sewage_pump_station",
})
ALLOWED_FACILITY_KINDS = NIMBY_FACILITY_KINDS | {"fire_station"}
SENSITIVE_RECEPTOR_KINDS = frozenset({"residential", "kindergarten", "school", "hospital"})
DEFAULT_FIRE_COVERAGE_MAX_M = 2500.0
_ANY_GEOM_KINDS = ("Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon")


def _normalize_analysis_crs(analysis_crs: Any) -> str | None:
    if analysis_crs is None:
        return None
    if not isinstance(analysis_crs, str):
        raise ValueError("analysis_crs 必须为字符串或空。")
    cleaned = analysis_crs.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return cleaned


def _ensure_valid(geom: Any) -> Any:
    if geom is None or geom.is_empty:
        return geom
    return make_valid(geom) if not geom.is_valid else geom


def _dedup_list(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _required_nimby_buffer_m(kind: str, scale: str | None) -> float:
    if kind == "substation_110kv":
        return 15.0
    if kind == "substation_220kv":
        return 30.0
    if kind == "sewage_pump_station":
        return 20.0
    if kind == "waste_transfer_station":
        if scale is None:
            return 15.0
        if not isinstance(scale, str):
            raise ValueError(f"waste_transfer_station.scale 必须为 small/medium/large: {scale!r}")
        norm_scale = scale.strip().lower()
        if norm_scale in ("", "small"):
            return 15.0
        if norm_scale in ("medium", "large"):
            return 30.0
        raise ValueError(f"不支持的垃圾转运站规模 scale: {scale!r}（仅支持 small / medium / large）。")
    raise ValueError(f"不支持的邻避设施类型: {kind}")


def _has_geo_entries(raw: Any) -> bool:
    """Return True iff raw carries at least one non-empty geographic feature/record."""
    if raw is None:
        return False
    if isinstance(raw, dict) and raw.get("type") == "FeatureCollection":
        feats = raw.get("features")
        return bool(isinstance(feats, (list, tuple)) and len(feats) > 0)
    if isinstance(raw, (list, tuple)):
        return len(raw) > 0
    return True


# ---------------------------------------------------------------------------
# 1. Municipal Engineering Demand & Upstream Capacity Balance
# ---------------------------------------------------------------------------
def audit_municipal_capacity(
    program_gfa_m2: dict[str, Any] | None,
    *,
    climate_zone: str | None = None,
    include_heating: bool | None = None,
    available_capacities: dict[str, Any] | None = None,
    simultaneity_factor: float = 0.75,
) -> dict[str, Any]:
    """Compute water, sewage, electric, and northern heating demands and audit against upstream supply."""
    if not _num(simultaneity_factor) or not (0.1 <= float(simultaneity_factor) <= 1.0):
        raise ValueError("simultaneity_factor 必须位于 [0.1, 1.0] 区间内。")
    sim_factor = float(simultaneity_factor)

    norm_zone: str | None = None
    if climate_zone is not None and str(climate_zone).strip():
        norm_zone = str(climate_zone).strip().upper()
        if norm_zone not in ALLOWED_CLIMATE_ZONES:
            raise ValueError(f"climate_zone 必须为 I..VII 之一: {climate_zone!r}")

    if include_heating is not None and not isinstance(include_heating, bool):
        raise ValueError("include_heating 必须为布尔值或空。")
    heating_applicable = include_heating if include_heating is not None else (norm_zone in HEATING_CLIMATE_ZONES)

    if program_gfa_m2 is None:
        return {
            "operator_rev": MUNICIPAL_CAPACITY_REV,
            "status": "insufficient_data",
            "reason_code": "MISSING_PROGRAM_GFA",
            "climate_zone": norm_zone,
            "heating_applicable": heating_applicable,
            "simultaneity_factor": sim_factor,
            "total_gfa_m2": None,
            "program_breakdown": {},
            "demands": {
                "water_demand_m3_day": None,
                "sewage_discharge_m3_day": None,
                "electric_load_kw": None,
                "district_heating_load_mw": None,
            },
            "capacity_balance": {"status": "insufficient_data"},
            "missing_inputs": ["program_gfa_m2"],
            "violations": [],
            "disclaimer": LEGAL_DISCLAIMER,
        }

    if not isinstance(program_gfa_m2, dict):
        raise ValueError("program_gfa_m2 必须为业态建筑面积字典。")

    gfa_clean: dict[str, float] = {}
    for k, v in program_gfa_m2.items():
        if v is None:
            continue
        k_norm = str(k).strip().lower()
        if k_norm not in ALLOWED_PROGRAM_KEYS:
            raise ValueError(f"不支持的业态类型键名: {k}")
        if not _num(v) or float(v) < 0.0:
            raise ValueError(f"program_gfa_m2.{k_norm} 必须为非负有限数值。")
        gfa_clean[k_norm] = float(v)

    total_gfa = sum(gfa_clean.values())
    if total_gfa <= 0.0:
        return {
            "operator_rev": MUNICIPAL_CAPACITY_REV,
            "status": "insufficient_data",
            "reason_code": "MISSING_PROGRAM_GFA",
            "climate_zone": norm_zone,
            "heating_applicable": heating_applicable,
            "simultaneity_factor": sim_factor,
            "total_gfa_m2": 0.0,
            "program_breakdown": {},
            "demands": {
                "water_demand_m3_day": None,
                "sewage_discharge_m3_day": None,
                "electric_load_kw": None,
                "district_heating_load_mw": None,
            },
            "capacity_balance": {"status": "insufficient_data"},
            "missing_inputs": ["program_gfa_m2"],
            "violations": [],
            "disclaimer": LEGAL_DISCLAIMER,
        }

    water_total = 0.0
    elec_raw_w = 0.0
    heat_raw_w = 0.0
    breakdown: dict[str, dict[str, Any]] = {}

    for prog in ALLOWED_PROGRAM_KEYS:
        area = gfa_clean.get(prog, 0.0)
        if area <= 0.0:
            continue
        w_d = area * WATER_M3_PER_M2_DAY[prog]
        s_d = w_d * SEWAGE_DISCHARGE_RATIO
        e_kw = (area * ELECTRIC_W_PER_M2[prog] / 1000.0) * sim_factor
        h_mw = (area * HEATING_W_PER_M2[prog] / 1_000_000.0) if heating_applicable else None
        water_total += w_d
        elec_raw_w += area * ELECTRIC_W_PER_M2[prog]
        if heating_applicable:
            heat_raw_w += area * HEATING_W_PER_M2[prog]
        breakdown[prog] = {
            "gfa_m2": round(area, 2),
            "water_demand_m3_day": round(w_d, 3),
            "sewage_discharge_m3_day": round(s_d, 3),
            "electric_load_kw": round(e_kw, 3),
            "district_heating_load_mw": round(h_mw, 4) if h_mw is not None else None,
        }

    sewage_total = water_total * SEWAGE_DISCHARGE_RATIO
    electric_total_kw = (elec_raw_w / 1000.0) * sim_factor
    heating_total_mw = (heat_raw_w / 1_000_000.0) if heating_applicable else None

    demands = {
        "water_demand_m3_day": round(water_total, 3),
        "sewage_discharge_m3_day": round(sewage_total, 3),
        "electric_load_kw": round(electric_total_kw, 3),
        "district_heating_load_mw": round(heating_total_mw, 4) if heating_total_mw is not None else None,
    }

    # Parse optional upstream available capacities
    avail_src: dict[str, Any] = {}
    if available_capacities is not None:
        if not isinstance(available_capacities, dict):
            raise ValueError("available_capacities 必须为字典或空。")
        avail_src = available_capacities

    def _opt_nonneg(key: str) -> float | None:
        val = avail_src.get(key)
        if val is None or val == "":
            return None
        if not _num(val) or float(val) < 0.0:
            raise ValueError(f"available_capacities.{key} 必须为非负有限数值。")
        return float(val)

    utility_specs = (
        ("water", "water_m3_day", demands["water_demand_m3_day"], "m3/day", True),
        ("sewage", "sewage_m3_day", demands["sewage_discharge_m3_day"], "m3/day", True),
        ("electric", "electric_kw", demands["electric_load_kw"], "kW", True),
        ("heating", "heating_mw", demands["district_heating_load_mw"], "MW", heating_applicable),
    )

    balance: dict[str, Any] = {}
    missing_inputs: list[str] = []
    violations: list[dict[str, Any]] = []
    any_blocked = False
    any_insuff = False

    for util_name, avail_key, demand_val, unit, applicable in utility_specs:
        avail_val = _opt_nonneg(avail_key)
        if not applicable:
            balance[util_name] = {
                "status": "not_applicable",
                "reason_code": "NOT_APPLICABLE",
                "demand": None,
                "available": avail_val,
                "utilization_pct": None,
                "surplus": None,
                "deficit": None,
                "unit": unit,
            }
            continue

        assert demand_val is not None
        if avail_val is None:
            any_insuff = True
            missing_inputs.append(f"available_capacities.{avail_key}")
            balance[util_name] = {
                "status": "insufficient_data",
                "reason_code": "MISSING_UPSTREAM_CAPACITY",
                "demand": demand_val,
                "available": None,
                "utilization_pct": None,
                "surplus": None,
                "deficit": None,
                "unit": unit,
            }
            continue

        deficit = max(0.0, demand_val - avail_val)
        surplus = max(0.0, avail_val - demand_val)
        util_pct = round((demand_val / avail_val) * 100.0, 2) if avail_val > 0.0 else None
        if demand_val > avail_val + 1e-6:
            any_blocked = True
            balance[util_name] = {
                "status": "blocked",
                "reason_code": "UTILITY_CAPACITY_EXCEEDED",
                "demand": demand_val,
                "available": round(avail_val, 4),
                "utilization_pct": util_pct,
                "surplus": 0.0,
                "deficit": round(deficit, 4),
                "unit": unit,
            }
            violations.append({
                "code": "UTILITY_CAPACITY_EXCEEDED",
                "utility": util_name,
                "demand": demand_val,
                "available": round(avail_val, 4),
                "deficit": round(deficit, 4),
                "unit": unit,
            })
        else:
            balance[util_name] = {
                "status": "ok",
                "reason_code": "OK",
                "demand": demand_val,
                "available": round(avail_val, 4),
                "utilization_pct": util_pct,
                "surplus": round(surplus, 4),
                "deficit": 0.0,
                "unit": unit,
            }

    if any_blocked:
        bal_status = "blocked"
        reason_code = "UTILITY_CAPACITY_EXCEEDED"
    elif any_insuff:
        bal_status = "insufficient_data"
        reason_code = "MISSING_UPSTREAM_UTILITY_CAPACITY"
    else:
        bal_status = "ok"
        reason_code = "OK"

    balance["status"] = bal_status

    return {
        "operator_rev": MUNICIPAL_CAPACITY_REV,
        "status": bal_status,
        "reason_code": reason_code,
        "climate_zone": norm_zone,
        "heating_applicable": heating_applicable,
        "simultaneity_factor": sim_factor,
        "total_gfa_m2": round(total_gfa, 2),
        "program_breakdown": breakdown,
        "demands": demands,
        "capacity_balance": balance,
        "missing_inputs": missing_inputs,
        "violations": violations,
        "disclaimer": LEGAL_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# 2. NIMBY & Safety Facility Siting Check
# ---------------------------------------------------------------------------
def _parse_geo_records(
    raw: Any,
    *,
    default_prefix: str,
    allowed_kinds_set: frozenset[str] | None = None,
    require_kind: bool = True,
) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, dict) and raw.get("type") == "FeatureCollection":
        items = list(raw.get("features") or [])
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    elif isinstance(raw, dict):
        items = [raw]
    else:
        raise ValueError(f"{default_prefix} 列表格式无效。")

    out: list[dict[str, Any]] = []
    for idx, rec in enumerate(items):
        if not isinstance(rec, dict):
            raise ValueError(f"{default_prefix} 条目必须为字典。")
        props = dict(rec.get("properties") or {}) if isinstance(rec.get("properties"), dict) else {}
        merged = {**rec, **props}
        if rec.get("type") == "Feature":
            if rec.get("geometry") is None:
                continue
            raw_geom = rec
        elif "geometry" in rec:
            if rec["geometry"] is None:
                continue
            raw_geom = rec["geometry"]
        else:
            raw_geom = rec
        geoms = extract_geometries(raw_geom, allowed_kinds=_ANY_GEOM_KINDS)
        if not geoms:
            continue
        geom = _ensure_valid(unary_union(geoms)) if len(geoms) > 1 else geoms[0]
        kind_val = str(merged.get("kind") or "").strip().lower()
        if require_kind:
            if not kind_val:
                raise ValueError(f"{default_prefix}[{idx}] 缺少 kind 字段。")
            if allowed_kinds_set is not None and kind_val not in allowed_kinds_set:
                raise ValueError(f"不支持的 {default_prefix} 类型: {kind_val!r}")
        item_id = str(merged.get("id") or f"{default_prefix}_{idx + 1}").strip()[:96] or f"{default_prefix}_{idx + 1}"
        name = str(merged.get("name") or item_id).strip()[:120]
        out.append({
            "id": item_id,
            "kind": kind_val or default_prefix,
            "name": name,
            "scale": merged.get("scale"),
            "geom": geom,
        })
    return out


def check_municipal_nimby_siting(
    facilities: list[dict[str, Any]] | None,
    receptors: list[dict[str, Any]] | None = None,
    *,
    parcels: list[dict[str, Any]] | dict[str, Any] | None = None,
    fire_coverage_max_m: float = DEFAULT_FIRE_COVERAGE_MAX_M,
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Audit pairwise metric NIMBY clearances and fire station coverage distance."""
    norm_crs = _normalize_analysis_crs(analysis_crs)
    if not _num(fire_coverage_max_m) or float(fire_coverage_max_m) <= 0.0:
        raise ValueError("fire_coverage_max_m 必须为正有限数值。")
    max_fire_m = float(fire_coverage_max_m)

    fac_items = _parse_geo_records(
        facilities,
        default_prefix="facility",
        allowed_kinds_set=ALLOWED_FACILITY_KINDS,
        require_kind=True,
    )
    if not fac_items:
        return {
            "operator_rev": MUNICIPAL_CAPACITY_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "reason_code": "MISSING_MUNICIPAL_FACILITIES",
            "missing_inputs": ["facilities"],
            "checked_nimby_pairs": 0,
            "fire_station_coverage": None,
            "violations": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    rec_items = _parse_geo_records(
        receptors,
        default_prefix="receptor",
        allowed_kinds_set=SENSITIVE_RECEPTOR_KINDS,
        require_kind=True,
    )
    parcel_items = _parse_geo_records(parcels, default_prefix="parcel", allowed_kinds_set=None, require_kind=False)

    nimby_facs = [f for f in fac_items if f["kind"] in NIMBY_FACILITY_KINDS]
    fire_facs = [f for f in fac_items if f["kind"] == "fire_station"]

    all_raw_geoms = [*(f["geom"] for f in fac_items), *(r["geom"] for r in rec_items), *(p["geom"] for p in parcel_items)]
    plane = build_analysis_plane(all_raw_geoms, crs=crs, analysis_crs=norm_crs)
    crs_str = plane.dst.to_string()

    for group in (fac_items, rec_items, parcel_items):
        for item in group:
            item["geom_proj"] = _ensure_valid(plane.project(item["geom"]))

    missing_inputs: list[str] = []
    violations: list[dict[str, Any]] = []
    overlay_features: list[dict[str, Any]] = []
    checked_pairs = 0

    # 1. Pairwise NIMBY clearance checks
    if nimby_facs and not rec_items:
        missing_inputs.append("receptors")
    else:
        for fac in nimby_facs:
            req_m = _required_nimby_buffer_m(fac["kind"], fac.get("scale"))
            fg = fac["geom_proj"]
            for rec in rec_items:
                checked_pairs += 1
                rg = rec["geom_proj"]
                dist_m = float(fg.distance(rg))
                if dist_m < req_m - 1e-6:
                    deficit = req_m - dist_m
                    violations.append({
                        "code": "NIMBY_BUFFER_VIOLATION",
                        "facility_id": fac["id"],
                        "facility_kind": fac["kind"],
                        "facility_name": fac["name"],
                        "receptor_id": rec["id"],
                        "receptor_kind": rec["kind"],
                        "receptor_name": rec["name"],
                        "distance_m": round(dist_m, 3),
                        "required_m": round(req_m, 3),
                        "deficit_m": round(deficit, 3),
                    })
                    # Emit conflict LineString or overlap Polygon on layer="nimby_buffer_conflict"
                    conflict_geom: Any = None
                    if dist_m > 1e-3:
                        p_fac, p_rec = nearest_points(fg, rg)
                        conflict_geom = LineString([(float(p_fac.x), float(p_fac.y)), (float(p_rec.x), float(p_rec.y))])
                    else:
                        overlap = _ensure_valid(fg.buffer(req_m).intersection(rg))
                        conflict_geom = overlap if not overlap.is_empty else fg.buffer(req_m)
                    geom_out = safe_geojson_output(plane, conflict_geom)
                    if geom_out is not None:
                        overlay_features.append({
                            "type": "Feature",
                            "geometry": geom_out,
                            "properties": {
                                "layer": "nimby_buffer_conflict",
                                "facility_id": fac["id"],
                                "facility_kind": fac["kind"],
                                "receptor_id": rec["id"],
                                "receptor_kind": rec["kind"],
                                "distance_m": round(dist_m, 3),
                                "required_m": round(req_m, 3),
                                "deficit_m": round(deficit, 3),
                            },
                        })

    # 2. Fire station coverage check (<= 2500m)
    fire_coverage_summary: dict[str, Any] | None = None
    if fire_facs:
        targets = parcel_items if parcel_items else rec_items
        if not targets:
            missing_inputs.append("parcels_or_receptors_for_fire_coverage")
            fire_coverage_summary = {
                "status": "insufficient_data",
                "fire_station_count": len(fire_facs),
                "max_allowed_m": round(max_fire_m, 2),
                "farthest_target_id": None,
                "farthest_distance_m": None,
                "uncovered_target_ids": [],
            }
        else:
            farthest_id = ""
            farthest_dist = -1.0
            uncovered_ids: list[str] = []
            for tgt in targets:
                tgt_pt = tgt["geom_proj"].centroid
                best_dist = float("inf")
                best_fs = fire_facs[0]
                for fs in fire_facs:
                    d = float(tgt_pt.distance(fs["geom_proj"]))
                    if d < best_dist:
                        best_dist = d
                        best_fs = fs
                if best_dist > farthest_dist:
                    farthest_dist = best_dist
                    farthest_id = tgt["id"]
                if best_dist > max_fire_m + 1e-6:
                    uncovered_ids.append(tgt["id"])
                    violations.append({
                        "code": "FIRE_STATION_COVERAGE_GAP",
                        "facility_id": best_fs["id"],
                        "facility_kind": "fire_station",
                        "target_id": tgt["id"],
                        "distance_m": round(best_dist, 2),
                        "max_allowed_m": round(max_fire_m, 2),
                        "excess_m": round(best_dist - max_fire_m, 2),
                    })
                    fs_pt = best_fs["geom_proj"].centroid
                    gap_line = LineString([(float(fs_pt.x), float(fs_pt.y)), (float(tgt_pt.x), float(tgt_pt.y))])
                    geom_out = safe_geojson_output(plane, gap_line)
                    if geom_out is not None:
                        overlay_features.append({
                            "type": "Feature",
                            "geometry": geom_out,
                            "properties": {
                                "layer": "nimby_buffer_conflict",
                                "conflict_kind": "fire_station_coverage_gap",
                                "facility_id": best_fs["id"],
                                "target_id": tgt["id"],
                                "distance_m": round(best_dist, 2),
                                "max_allowed_m": round(max_fire_m, 2),
                            },
                        })
            fire_coverage_summary = {
                "status": "blocked" if uncovered_ids else "ok",
                "fire_station_count": len(fire_facs),
                "max_allowed_m": round(max_fire_m, 2),
                "farthest_target_id": farthest_id,
                "farthest_distance_m": round(farthest_dist, 2),
                "uncovered_target_ids": uncovered_ids,
            }

    nimby_viols = [v for v in violations if v["code"] == "NIMBY_BUFFER_VIOLATION"]
    fire_viols = [v for v in violations if v["code"] == "FIRE_STATION_COVERAGE_GAP"]

    if nimby_viols:
        status = "blocked"
        reason_code = "NIMBY_BUFFER_VIOLATION"
    elif fire_viols:
        status = "blocked"
        reason_code = "FIRE_STATION_COVERAGE_GAP"
    elif missing_inputs:
        status = "insufficient_data"
        reason_code = "MISSING_SENSITIVE_RECEPTORS" if "receptors" in missing_inputs else "MISSING_FIRE_COVERAGE_TARGETS"
    else:
        status = "ok"
        reason_code = "OK"

    return {
        "operator_rev": MUNICIPAL_CAPACITY_REV,
        "analysis_crs": crs_str,
        "status": status,
        "reason_code": reason_code,
        "missing_inputs": _dedup_list(missing_inputs),
        "checked_nimby_pairs": checked_pairs,
        "fire_station_coverage": fire_coverage_summary,
        "violations": violations,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# 3. Unified Municipal Capacity + NIMBY Orchestrator
# ---------------------------------------------------------------------------
def solve_municipal_capacity_and_nimby(
    program_gfa_m2: dict[str, Any] | None = None,
    *,
    climate_zone: str | None = None,
    include_heating: bool | None = None,
    available_capacities: dict[str, Any] | None = None,
    simultaneity_factor: float = 0.75,
    facilities: list[dict[str, Any]] | None = None,
    receptors: list[dict[str, Any]] | None = None,
    parcels: list[dict[str, Any]] | dict[str, Any] | None = None,
    fire_coverage_max_m: float = DEFAULT_FIRE_COVERAGE_MAX_M,
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Run unified municipal engineering demand/capacity audit and NIMBY facility siting audit."""
    capacity_res = audit_municipal_capacity(
        program_gfa_m2,
        climate_zone=climate_zone,
        include_heating=include_heating,
        available_capacities=available_capacities,
        simultaneity_factor=simultaneity_factor,
    )

    if _has_geo_entries(facilities) or _has_geo_entries(receptors):
        nimby_res = check_municipal_nimby_siting(
            facilities,
            receptors,
            parcels=parcels,
            fire_coverage_max_m=fire_coverage_max_m,
            crs=crs,
            analysis_crs=analysis_crs,
        )
    else:
        nimby_res = {
            "operator_rev": MUNICIPAL_CAPACITY_REV,
            "analysis_crs": None,
            "status": "not_evaluated",
            "reason_code": "NOT_EVALUATED",
            "missing_inputs": [],
            "checked_nimby_pairs": 0,
            "fire_station_coverage": None,
            "violations": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    evaluated = [capacity_res]
    if nimby_res["status"] != "not_evaluated":
        evaluated.append(nimby_res)

    blocked = [r for r in evaluated if r["status"] == "blocked"]
    insuff = [r for r in evaluated if r["status"] == "insufficient_data"]

    if blocked:
        overall_status = "blocked"
        reason_code = str(blocked[0]["reason_code"])
    elif insuff:
        overall_status = "insufficient_data"
        reason_code = str(insuff[0]["reason_code"])
    else:
        overall_status = "ok"
        reason_code = "OK"

    all_missing = _dedup_list([
        *(capacity_res.get("missing_inputs") or []),
        *(nimby_res.get("missing_inputs") or []),
    ])
    all_violations = [
        *(capacity_res.get("violations") or []),
        *(nimby_res.get("violations") or []),
    ]

    return {
        "operator_rev": MUNICIPAL_CAPACITY_REV,
        "analysis_crs": nimby_res.get("analysis_crs"),
        "status": overall_status,
        "overall_status": overall_status,
        "reason_code": reason_code,
        "demands": capacity_res["demands"],
        "capacity_balance": capacity_res["capacity_balance"],
        "capacity_audit": capacity_res,
        "nimby_siting": nimby_res,
        "missing_inputs": all_missing,
        "violations": all_violations,
        "overlay_geojson": nimby_res.get("overlay_geojson") or {"type": "FeatureCollection", "features": []},
        "disclaimer": LEGAL_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# 4. DuckDB Persistence: MunicipalCapacityStore (harness-proposals.duckdb)
# ---------------------------------------------------------------------------
def _init_municipal_capacity_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS municipal_capacity_audits (
            project_id VARCHAR NOT NULL,
            audit_id VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            operator_rev VARCHAR NOT NULL,
            analysis_crs VARCHAR,
            boundary_revision VARCHAR,
            project_version BIGINT,
            note VARCHAR,
            request_json VARCHAR NOT NULL,
            result_json VARCHAR NOT NULL,
            result_digest VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, audit_id)
        )
    """)


class MunicipalCapacityStore:
    """Persists municipal utility capacity & NIMBY audits strictly inside <project_dir>/harness-proposals.duckdb.

    Read methods (`list_audits`, `get_audit`) strictly open DuckDB with `read_only=True` and check
    `_table_exists_ro`, guaranteeing 0-byte file immutability on reads.
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_summary(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "audit_id": row[1],
            "status": row[2],
            "reason_code": row[3],
            "operator_rev": row[4],
            "analysis_crs": row[5],
            "boundary_revision": row[6],
            "project_version": row[7],
            "note": row[8],
            "result": json.loads(row[9]),
            "result_digest": row[10],
            "created_at": row[11],
        }

    def save_audit(
        self,
        *,
        request_payload: dict[str, Any],
        result: dict[str, Any],
        audit_id: str | None = None,
        boundary_revision: str | None = None,
        project_version: int | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(request_payload, dict):
            raise StoreError("INVALID_REQUEST_PAYLOAD")
        if not isinstance(result, dict):
            raise StoreError("INVALID_RESULT_PAYLOAD")
        if project_version is not None and (
            isinstance(project_version, bool) or not isinstance(project_version, int)
        ):
            raise StoreError("INVALID_PROJECT_VERSION")
        if boundary_revision is not None and not isinstance(boundary_revision, str):
            raise StoreError("INVALID_BOUNDARY_REVISION")

        clean_id = (
            _check_ref(audit_id, "INVALID_AUDIT_ID")
            if audit_id is not None
            else f"mca_{uuid4().hex[:12]}"
        )
        now = _now_iso()
        status = str(result.get("overall_status") or result.get("status") or "insufficient_data")[:32]
        reason_code = str(result.get("reason_code") or "")[:64]
        op_rev = str(result.get("operator_rev") or MUNICIPAL_CAPACITY_REV)[:48]
        clean_note = (str(note).strip()[:500] or None) if note is not None else None
        req_json = _encode(request_payload)
        res_json = _encode(result)
        res_digest = _digest(result)

        with _DB_LOCK:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_municipal_capacity_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    db.execute(
                        """
                        INSERT INTO municipal_capacity_audits(
                            project_id, audit_id, status, reason_code, operator_rev,
                            analysis_crs, boundary_revision, project_version, note,
                            request_json, result_json, result_digest, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            clean_id,
                            status,
                            reason_code,
                            op_rev,
                            result.get("analysis_crs"),
                            boundary_revision,
                            project_version,
                            clean_note,
                            req_json,
                            res_json,
                            res_digest,
                            now,
                        ],
                    )
                    db.execute("COMMIT")
                except duckdb.ConstraintException as exc:
                    _safe_rollback(db)
                    raise StoreError("DUPLICATE_AUDIT_ID", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "project_id": self.project_id,
            "audit_id": clean_id,
            "status": status,
            "reason_code": reason_code,
            "operator_rev": op_rev,
            "result_digest": res_digest,
            "created_at": now,
        }

    def list_audits(self, limit: int = 30) -> list[dict[str, Any]]:
        cap = parse_store_limit(limit, default=None)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "municipal_capacity_audits"):
                    return []
                rows = db.execute(
                    """
                    SELECT project_id, audit_id, status, reason_code, operator_rev,
                           analysis_crs, boundary_revision, project_version, note,
                           result_json, result_digest, created_at
                    FROM municipal_capacity_audits
                    WHERE project_id = ?
                    ORDER BY created_at DESC, audit_id DESC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                return [self._row_to_summary(r) for r in rows]

    def get_audit(self, audit_id: str) -> dict[str, Any] | None:
        clean_id = _check_ref(audit_id, "INVALID_AUDIT_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "municipal_capacity_audits"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, audit_id, status, reason_code, operator_rev,
                           analysis_crs, boundary_revision, project_version, note,
                           request_json, result_json, result_digest, created_at
                    FROM municipal_capacity_audits
                    WHERE project_id = ? AND audit_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                if row is None:
                    return None
                return {
                    "project_id": row[0],
                    "audit_id": row[1],
                    "status": row[2],
                    "reason_code": row[3],
                    "operator_rev": row[4],
                    "analysis_crs": row[5],
                    "boundary_revision": row[6],
                    "project_version": row[7],
                    "note": row[8],
                    "request": json.loads(row[9]),
                    "result": json.loads(row[10]),
                    "result_digest": row[11],
                    "created_at": row[12],
                }
