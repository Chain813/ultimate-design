"""L6-C Underground Space, Parking Efficiency, Soil-Cover Green Ratio Discount,
Civil Defense (人防) & TOD Concourse Evaluator and Read-Only DuckDB Store.

Strict architectural invariants:
- Pure deterministic metric-CRS computation reusing `build_analysis_plane` & `safe_geojson_output`.
- Inherits L6-A human-locked planning conditions via `resolve_effective_planning_conditions` ONCE
  (strictly read-only; never relaxes locked `min_green_ratio_pct` or `parking_per_100m2`).
- Grounded honesty (C3): never substitutes 0 for missing demand, green ratio targets, or civil
  defense parameters — emits explicit `status="insufficient_data"` and `missing_inputs`.
- All mutable persistence (`underground_space_studies`) lives exclusively inside
  `<project_dir>/harness-proposals.duckdb` using `_DB_LOCK` & `_DB_CONFIG`; `list_studies` and
  `get_study` open DuckDB strictly `read_only=True` with `_table_exists_ro` (0-byte SHA-256
  immutability on reads). NEVER opens `workspace.duckdb` or `project-materials.duckdb`.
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
from shapely import force_2d, get_coordinates, make_valid
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _now_iso,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_planning.conditions_ledger import (
    _safe_rollback,
    _table_exists_ro,
    resolve_effective_planning_conditions,
)
from desktop.backend.harness_sp1.store import (
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _digest,
    _encode,
    _init_tables,
)

UNDERGROUND_SPACE_REV = "l6c-underground-space.v1"

DEFAULT_BASEMENT_SETBACK_M = 5.0
DEFAULT_CORE_MEP_RATIO = 0.18
DEFAULT_MAX_BASEMENT_LEVELS = 3
MAX_ALLOWED_BASEMENT_LEVELS = 4
MIN_LINEAR_WATER_CUT_HALF_WIDTH_M = 0.5
DEFAULT_SOIL_COVER_DEPTH_M = 1.5
DEFAULT_GREEN_SHARE_NATURAL = 0.85
DEFAULT_GREEN_SHARE_OVER_SLAB = 0.80

STANDARD_STALL_AREA_M2 = 35.0
NARROW_STALL_AREA_M2 = 44.0
MIN_DOUBLE_LOADED_WIDTH_M = 16.5  # 5.3m stall + 6.0m aisle + 5.3m stall double-loaded module

TOD_MIN_CORRIDOR_WIDTH_M = 6.0
TOD_MIN_CLEAR_HEIGHT_M = 3.2

DEFAULT_SOIL_COVER_CREDIT_TABLE: tuple[tuple[float, float], ...] = (
    (3.0, 1.0),
    (1.5, 0.7),
    (0.6, 0.5),
    (0.0, 0.0),
)

_POLY_KINDS = ("Polygon", "MultiPolygon")
_WATER_KINDS = ("Polygon", "MultiPolygon", "LineString", "MultiLineString")
_CONCOURSE_KINDS = ("LineString", "MultiLineString", "Polygon", "MultiPolygon")
_STATION_KINDS = ("Point", "MultiPoint", "Polygon", "MultiPolygon")


def _normalize_analysis_crs(analysis_crs: Any) -> str | None:
    """Normalize None / blank / 'auto' (case-insensitive) -> None; reject non-strings."""
    if analysis_crs is None:
        return None
    if not isinstance(analysis_crs, str):
        raise ValueError("analysis_crs 必须为字符串或空。")
    cleaned = analysis_crs.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return cleaned


def _parse_float(
    val: Any,
    name: str,
    *,
    optional: bool = False,
    min_val: float | None = None,
    max_val: float | None = None,
    exclusive_max: float | None = None,
) -> float | None:
    if val is None:
        if optional:
            return None
        raise ValueError(f"{name} 不能为空。")
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        raise ValueError(f"{name} 必须为有限数值，不能为布尔值或非数值类型。")
    fv = float(val)
    if not math.isfinite(fv):
        raise ValueError(f"{name} 必须为有限数值。")
    if min_val is not None and fv < min_val:
        raise ValueError(f"{name} 不得小于 {min_val}: {fv}")
    if max_val is not None and fv > max_val:
        raise ValueError(f"{name} 不得大于 {max_val}: {fv}")
    if exclusive_max is not None and fv >= exclusive_max:
        raise ValueError(f"{name} 必须严格小于 {exclusive_max}: {fv}")
    return fv


def _parse_int(
    val: Any,
    name: str,
    *,
    min_val: int = 1,
    max_val: int | None = None,
) -> int:
    if isinstance(val, bool):
        raise ValueError(f"{name} 必须为整数，不能为布尔值。")
    if isinstance(val, int):
        iv = val
    elif isinstance(val, (float, Decimal)):
        fv = float(val)
        if not math.isfinite(fv) or not fv.is_integer():
            raise ValueError(f"{name} 必须为有限整数。")
        iv = int(fv)
    else:
        raise ValueError(f"{name} 必须为整数。")
    if iv < min_val:
        raise ValueError(f"{name} 不得小于 {min_val}: {iv}")
    if max_val is not None and iv > max_val:
        raise ValueError(f"{name} 不得大于 {max_val}: {iv}")
    return iv


def _normalize_soil_cover_credit_table(raw: Any) -> tuple[tuple[float, float], ...]:
    """Validate and sort soil-cover green credit schedule descending by min_depth_m.

    Enforces monotonic non-decreasing credits with increasing soil cover depth.
    """
    if raw is None:
        return DEFAULT_SOIL_COVER_CREDIT_TABLE
    if not isinstance(raw, (list, tuple)) or not raw:
        raise ValueError("soil_cover_credit_table 必须为非空列表。")

    seen_depths: set[float] = set()
    parsed: list[tuple[float, float]] = []
    for idx, entry in enumerate(raw):
        if isinstance(entry, dict):
            raw_depth = entry.get("min_depth_m")
            if raw_depth is None:
                raw_depth = entry.get("depth_m")
            if raw_depth is None:
                raw_depth = entry.get("min_soil_depth_m")
            raw_credit = entry.get("credit")
        elif isinstance(entry, (list, tuple)) and len(entry) == 2:
            raw_depth, raw_credit = entry[0], entry[1]
        else:
            raise ValueError(f"soil_cover_credit_table[{idx}] 格式无效。")

        depth = _parse_float(raw_depth, f"soil_cover_credit_table[{idx}].min_depth_m", min_val=0.0)
        credit = _parse_float(raw_credit, f"soil_cover_credit_table[{idx}].credit", min_val=0.0, max_val=1.0)
        assert depth is not None and credit is not None
        key = round(depth, 6)
        if key in seen_depths:
            raise ValueError(f"soil_cover_credit_table 存在重复覆土深度档位: {depth}")
        seen_depths.add(key)
        parsed.append((depth, credit))

    # Verify monotonicity in ascending depth order: deeper soil cover cannot have lower credit
    parsed_asc = sorted(parsed, key=lambda pair: pair[0])
    for idx in range(1, len(parsed_asc)):
        prev_depth, prev_credit = parsed_asc[idx - 1]
        cur_depth, cur_credit = parsed_asc[idx]
        if cur_credit < prev_credit - 1e-12:
            raise ValueError(
                f"soil_cover_credit_table 折算系数必须随覆土深度单调非递减: "
                f"depth={cur_depth}m (credit={cur_credit}) < depth={prev_depth}m (credit={prev_credit})"
            )

    parsed_asc.reverse()
    return tuple(parsed_asc)


def _lookup_soil_credit(depth_m: float, tiers_desc: tuple[tuple[float, float], ...]) -> float:
    for min_depth_m, credit in tiers_desc:
        if depth_m >= min_depth_m - 1e-12:
            return credit
    return 0.0


def _ensure_valid(geom: Any) -> Any:
    if geom is None or geom.is_empty:
        return geom
    if not geom.is_valid:
        return make_valid(geom)
    return geom


def _iter_polygons(geom: Any) -> list[Any]:
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    if geom.geom_type == "MultiPolygon":
        return [g for g in geom.geoms if not g.is_empty]
    if geom.geom_type == "GeometryCollection":
        out: list[Any] = []
        for sub in geom.geoms:
            out.extend(_iter_polygons(sub))
        return out
    return []


def _extract_polygonal(geom: Any) -> Any | None:
    """Keep only valid polygonal parts with strictly positive area, else None."""
    geom = _ensure_valid(geom)
    if geom is None or geom.is_empty:
        return None
    polys = [p for p in _iter_polygons(geom) if float(p.area) > 0.0]
    if not polys:
        return None
    return _ensure_valid(unary_union(polys)) if len(polys) > 1 else polys[0]


def _validate_direct_geom(geom: Any, name: str, *, required: bool) -> BaseGeometry | None:
    """Validate a direct Shapely geometry input (type, 2D projection, finite bounds/vertices)
    before passing to GEOS operations so NaN/Inf/bad types always raise deterministic ValueError."""
    if geom is None:
        if required:
            raise ValueError(f"{name} 不能为空。")
        return None
    if not isinstance(geom, BaseGeometry):
        raise ValueError(f"{name} 必须为有效的 Shapely 几何对象。")
    if geom.is_empty:
        if required:
            raise ValueError(f"{name} 不能为空几何。")
        return None
    g2d = force_2d(geom)
    bounds = g2d.bounds
    if not bounds or not all(math.isfinite(v) for v in bounds):
        raise ValueError(f"{name} 包含非有限坐标 (NaN/Inf)。")
    coords = get_coordinates(g2d)
    if coords.size == 0 or not all(math.isfinite(float(v)) for v in coords.ravel()):
        raise ValueError(f"{name} 包含非有限坐标 (NaN/Inf)。")
    return g2d


def _buffer_exclusion_geoms(geoms: list[BaseGeometry], linear_half_width_m: float) -> list[BaseGeometry]:
    """Convert exclusion geometries into 2D polygonal masks.

    Polygonal exclusions remain unchanged; linear watercourses (`LineString`/`MultiLineString`)
    are buffered by `linear_half_width_m` (`max(basement_setback_m, 0.5m)`) so that linear
    bluelines genuinely carve/split the underground basement envelope rather than acting as a
    zero-area 1D no-op under polygonal `difference()`.
    """
    out: list[BaseGeometry] = []
    for geom in geoms:
        if geom is None or geom.is_empty:
            continue
        gtype = geom.geom_type
        if gtype in ("Polygon", "MultiPolygon"):
            out.append(_ensure_valid(geom))
        elif gtype in ("LineString", "MultiLineString"):
            buffered = _ensure_valid(geom.buffer(linear_half_width_m))
            if buffered is not None and not buffered.is_empty:
                out.append(buffered)
        elif gtype == "GeometryCollection":
            out.extend(_buffer_exclusion_geoms(list(geom.geoms), linear_half_width_m))
    return out


def _extract_geoms_flexible(raw: Any, *, allowed_kinds: tuple[str, ...]) -> list[BaseGeometry]:
    """Extract valid 2D Shapely geometries from GeoJSON, Feature/FeatureCollection, dicts, or Shapely objects."""
    if raw is None:
        return []
    if isinstance(raw, BaseGeometry):
        g = _validate_direct_geom(raw, "geometry", required=True)
        assert g is not None
        if not g.is_valid:
            raise ValueError("INVALID_GEOMETRY")
        if g.geom_type not in allowed_kinds:
            raise ValueError("INVALID_GEOMETRY_TYPE")
        return [g]
    if isinstance(raw, (list, tuple)):
        out: list[BaseGeometry] = []
        for item in raw:
            out.extend(_extract_geoms_flexible(item, allowed_kinds=allowed_kinds))
        return out
    if isinstance(raw, dict):
        if raw.get("type") == "FeatureCollection":
            feats = raw.get("features")
            if not isinstance(feats, (list, tuple)):
                raise ValueError("INVALID_FEATURE_COLLECTION")
            out = []
            for feat in feats:
                out.extend(_extract_geoms_flexible(feat, allowed_kinds=allowed_kinds))
            return out
        if raw.get("type") != "Feature" and "geometry" in raw:
            if raw["geometry"] is None:
                return []
            return _extract_geoms_flexible(raw["geometry"], allowed_kinds=allowed_kinds)
        return extract_geometries(raw, allowed_kinds=allowed_kinds)
    raise ValueError("INVALID_GEOMETRY")


def _min_inscribed_width_m(basement_poly: Any) -> float:
    """Estimate maximum inscribed diameter (2 * r_max) via binary search on negative buffer."""
    if basement_poly is None or basement_poly.is_empty or float(basement_poly.area) <= 0.0:
        return 0.0
    minx, miny, maxx, maxy = basement_poly.bounds
    hi = min(maxx - minx, maxy - miny) / 2.0
    if not math.isfinite(hi) or hi <= 0.0:
        return 0.0
    if not basement_poly.buffer(-hi, quad_segs=16).is_empty:
        hi *= 1.05
    lo = 0.0
    for _ in range(36):
        if hi - lo <= 1e-5:
            break
        mid = 0.5 * (lo + hi)
        eroded = basement_poly.buffer(-mid, quad_segs=16)
        if not eroded.is_empty and float(eroded.area) > 1e-9:
            lo = mid
        else:
            hi = mid
    return 2.0 * (0.5 * (lo + hi))


def _dedup_list(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _compute_soil_cover_green_audit(
    parcel_geom: BaseGeometry,
    building_union_geom: BaseGeometry | None,
    basement_geom: BaseGeometry | None,
    *,
    soil_cover_depth_m: float = DEFAULT_SOIL_COVER_DEPTH_M,
    soil_cover_credit_table: Any = None,
    green_share_natural: float = DEFAULT_GREEN_SHARE_NATURAL,
    green_share_over_slab: float = DEFAULT_GREEN_SHARE_OVER_SLAB,
    min_green_ratio_pct: float | None = None,
) -> tuple[dict[str, Any], BaseGeometry | None, BaseGeometry | None]:
    depth_m = _parse_float(soil_cover_depth_m, "soil_cover_depth_m", min_val=0.0)
    g_nat = _parse_float(green_share_natural, "green_share_natural", min_val=0.0, max_val=1.0)
    g_slab = _parse_float(green_share_over_slab, "green_share_over_slab", min_val=0.0, max_val=1.0)
    target_pct = _parse_float(
        min_green_ratio_pct, "min_green_ratio_pct", optional=True, min_val=0.0, max_val=100.0
    )
    assert depth_m is not None and g_nat is not None and g_slab is not None
    tiers_desc = _normalize_soil_cover_credit_table(soil_cover_credit_table)

    valid_parcel = _validate_direct_geom(parcel_geom, "parcel_geom", required=True)
    valid_bldg = _validate_direct_geom(building_union_geom, "building_union_geom", required=False)
    valid_bsmt = _validate_direct_geom(basement_geom, "basement_geom", required=False)

    parcel_poly = _extract_polygonal(valid_parcel)
    if parcel_poly is None or float(parcel_poly.area) <= 0.0:
        raise ValueError("INVALID_PARCEL_BOUNDARY")
    parcel_area_m2 = float(parcel_poly.area)

    bldg_poly = _extract_polygonal(valid_bldg) if valid_bldg is not None else None
    bsmt_poly = _extract_polygonal(valid_bsmt) if valid_bsmt is not None else None

    if bldg_poly is not None:
        bldg_in_parcel = _extract_polygonal(parcel_poly.intersection(bldg_poly))
        bldg_area_m2 = float(bldg_in_parcel.area) if bldg_in_parcel is not None else 0.0
        open_geom = _extract_polygonal(parcel_poly.difference(bldg_poly))
    else:
        bldg_area_m2 = 0.0
        open_geom = parcel_poly

    open_area_m2 = float(open_geom.area) if open_geom is not None else 0.0

    if open_geom is None:
        natural_soil_geom = None
        over_slab_geom = None
    elif bsmt_poly is None:
        natural_soil_geom = open_geom
        over_slab_geom = None
    else:
        natural_soil_geom = _extract_polygonal(open_geom.difference(bsmt_poly))
        over_slab_geom = _extract_polygonal(open_geom.intersection(bsmt_poly))

    natural_soil_area_m2 = float(natural_soil_geom.area) if natural_soil_geom is not None else 0.0
    over_slab_area_m2 = float(over_slab_geom.area) if over_slab_geom is not None else 0.0

    credit = _lookup_soil_credit(depth_m, tiers_desc)
    natural_eff_green_m2 = natural_soil_area_m2 * g_nat
    over_slab_eff_green_m2 = over_slab_area_m2 * g_slab * credit
    raw_eff_green_m2 = natural_eff_green_m2 + over_slab_eff_green_m2
    raw_eff_green_ratio_pct = (raw_eff_green_m2 / parcel_area_m2) * 100.0

    missing_inputs: list[str] = []
    basement_shrink_m2_needed: float | None = None
    min_soil_depth_m_needed: float | None = None
    deficit_pct: float | None = None

    if target_pct is None:
        status = "insufficient_data"
        reason_code = "MISSING_MIN_GREEN_RATIO_TARGET"
        missing_inputs.append("min_green_ratio_pct")
    elif raw_eff_green_ratio_pct < target_pct - 1e-9:
        status = "blocked"
        reason_code = "UNDERGROUND_ERODED_GREEN_RATIO"
        raw_deficit_pct = target_pct - raw_eff_green_ratio_pct
        if raw_deficit_pct >= 0.01:
            deficit_pct = round(raw_deficit_pct, 2)
        elif raw_deficit_pct >= 0.0001:
            deficit_pct = round(raw_deficit_pct, 4)
        else:
            deficit_pct = round(math.ceil(raw_deficit_pct * 1e6) / 1e6, 6)
            if deficit_pct <= 0.0:
                deficit_pct = 1e-6

        target_green_m2 = parcel_area_m2 * (target_pct / 100.0)
        deficit_green_m2 = target_green_m2 - raw_eff_green_m2
        marginal_gain = g_nat - g_slab * credit
        max_after_shrink_pct = ((natural_soil_area_m2 + over_slab_area_m2) * g_nat / parcel_area_m2) * 100.0
        if over_slab_area_m2 > 0.0 and marginal_gain > 1e-12 and max_after_shrink_pct >= target_pct - 1e-9:
            raw_shrink = deficit_green_m2 / marginal_gain
            clamped_raw = min(over_slab_area_m2, max(0.0, raw_shrink))
            # Always ceil upward so shrinking by the reported area restores >= target_pct - 1e-9
            ceil_2 = round(math.ceil(clamped_raw * 100.0 - 1e-9) / 100.0, 2)
            if ceil_2 <= over_slab_area_m2 + 1e-12:
                basement_shrink_m2_needed = ceil_2
            else:
                ceil_4 = round(math.ceil(clamped_raw * 10000.0 - 1e-9) / 10000.0, 4)
                basement_shrink_m2_needed = (
                    ceil_4 if ceil_4 <= over_slab_area_m2 + 1e-12 else over_slab_area_m2
                )

        # Evaluate schedule tiers in ascending depth order to find minimum soil depth restoring target
        for tier_depth, tier_credit in sorted(tiers_desc, key=lambda pair: pair[0]):
            tier_eff_m2 = natural_eff_green_m2 + over_slab_area_m2 * g_slab * tier_credit
            tier_eff_pct = (tier_eff_m2 / parcel_area_m2) * 100.0
            if tier_eff_pct >= target_pct - 1e-9:
                rounded_depth = round(tier_depth, 3)
                # Never round downward below tier_depth (would fall into a lower credit tier)
                min_soil_depth_m_needed = (
                    rounded_depth
                    if rounded_depth >= tier_depth - 1e-12
                    else round(math.ceil(tier_depth * 1000.0 - 1e-9) / 1000.0, 3)
                )
                break
    else:
        status = "ok"
        reason_code = "OK"
        deficit_pct = 0.0

    audit = {
        "status": status,
        "reason_code": reason_code,
        "parcel_area_m2": round(parcel_area_m2, 2),
        "building_footprint_area_m2": round(bldg_area_m2, 2),
        "open_area_m2": round(open_area_m2, 2),
        "natural_soil_area_m2": round(natural_soil_area_m2, 2),
        "over_slab_area_m2": round(over_slab_area_m2, 2),
        "soil_cover_depth_m": round(depth_m, 3),
        "soil_cover_credit": round(credit, 4),
        "soil_cover_credit_schedule": [
            {"min_depth_m": round(d, 4), "credit": round(c, 4)} for d, c in tiers_desc
        ],
        "green_share_natural": round(g_nat, 4),
        "green_share_over_slab": round(g_slab, 4),
        "natural_soil_effective_green_m2": round(natural_eff_green_m2, 2),
        "over_slab_effective_green_m2": round(over_slab_eff_green_m2, 2),
        "effective_green_area_m2": round(raw_eff_green_m2, 2),
        "effective_green_ratio_pct": round(raw_eff_green_ratio_pct, 2),
        "target_min_green_ratio_pct": round(target_pct, 2) if target_pct is not None else None,
        "green_ratio_deficit_pct": deficit_pct,
        "basement_shrink_m2_needed": basement_shrink_m2_needed,
        "min_soil_depth_m_needed": min_soil_depth_m_needed,
        "missing_inputs": missing_inputs,
    }
    return audit, natural_soil_geom, over_slab_geom


def soil_cover_green_audit(
    parcel_geom: BaseGeometry,
    building_union_geom: BaseGeometry | None,
    basement_geom: BaseGeometry | None,
    *,
    soil_cover_depth_m: float = DEFAULT_SOIL_COVER_DEPTH_M,
    soil_cover_credit_table: Any = None,
    green_share_natural: float = DEFAULT_GREEN_SHARE_NATURAL,
    green_share_over_slab: float = DEFAULT_GREEN_SHARE_OVER_SLAB,
    min_green_ratio_pct: float | None = None,
) -> dict[str, Any]:
    """Compute metric soil-cover green ratio discount & exact remediation metrics."""
    audit, _, _ = _compute_soil_cover_green_audit(
        parcel_geom,
        building_union_geom,
        basement_geom,
        soil_cover_depth_m=soil_cover_depth_m,
        soil_cover_credit_table=soil_cover_credit_table,
        green_share_natural=green_share_natural,
        green_share_over_slab=green_share_over_slab,
        min_green_ratio_pct=min_green_ratio_pct,
    )
    return audit


def solve_underground_space(
    parcel_boundary: Any,
    building_footprints: Any = None,
    *,
    total_gfa_m2: float | None = None,
    required_parking_spaces: int | float | None = None,
    parking_per_100m2: float | None = None,
    basement_setback_m: float = DEFAULT_BASEMENT_SETBACK_M,
    basement_footprint: Any = None,
    protected_heritage_locks: Any = None,
    water_blueline: Any = None,
    core_mep_ratio: float = DEFAULT_CORE_MEP_RATIO,
    max_basement_levels: int = DEFAULT_MAX_BASEMENT_LEVELS,
    soil_cover_depth_m: float = DEFAULT_SOIL_COVER_DEPTH_M,
    soil_cover_credit_table: Any = None,
    green_share_natural: float = DEFAULT_GREEN_SHARE_NATURAL,
    green_share_over_slab: float = DEFAULT_GREEN_SHARE_OVER_SLAB,
    min_green_ratio_pct: float | None = None,
    civil_defense_ratio_pct: float | None = None,
    tod_concourse: dict[str, Any] | None = None,
    project_dir: Path | str | None = None,
    project_id: str | None = None,
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Evaluate underground garage envelope, parking levels, soil-cover green discount,
    civil defense area fit, and TOD concourse connectivity on a single metric plane."""
    # 1. Validate scalar inputs strictly (reject bool, NaN, inf, negative/out-of-range)
    norm_crs = _normalize_analysis_crs(analysis_crs)
    gfa_m2 = _parse_float(total_gfa_m2, "total_gfa_m2", optional=True, min_val=0.0)
    req_spaces_raw = _parse_float(required_parking_spaces, "required_parking_spaces", optional=True, min_val=0.0)
    caller_parking_rate = _parse_float(parking_per_100m2, "parking_per_100m2", optional=True, min_val=0.0)
    setback_m = _parse_float(basement_setback_m, "basement_setback_m", min_val=0.0)
    mep_ratio = _parse_float(core_mep_ratio, "core_mep_ratio", min_val=0.0, exclusive_max=1.0)
    max_levels = _parse_int(
        max_basement_levels,
        "max_basement_levels",
        min_val=1,
        max_val=MAX_ALLOWED_BASEMENT_LEVELS,
    )
    depth_m = _parse_float(soil_cover_depth_m, "soil_cover_depth_m", min_val=0.0)
    g_nat = _parse_float(green_share_natural, "green_share_natural", min_val=0.0, max_val=1.0)
    g_slab = _parse_float(green_share_over_slab, "green_share_over_slab", min_val=0.0, max_val=1.0)
    caller_min_green = _parse_float(
        min_green_ratio_pct, "min_green_ratio_pct", optional=True, min_val=0.0, max_val=100.0
    )
    cd_ratio_pct = _parse_float(
        civil_defense_ratio_pct, "civil_defense_ratio_pct", optional=True, min_val=0.0, max_val=100.0
    )
    assert setback_m is not None and mep_ratio is not None and depth_m is not None
    assert g_nat is not None and g_slab is not None
    _normalize_soil_cover_credit_table(soil_cover_credit_table)

    # Validate TOD concourse payload before geometry projection
    tod_geom_wgs: BaseGeometry | None = None
    tod_station_wgs: BaseGeometry | None = None
    tod_width_m: float | None = None
    tod_height_m: float | None = None
    if tod_concourse is not None:
        if not isinstance(tod_concourse, dict):
            raise ValueError("tod_concourse 必须为字典对象。")
        raw_tod_geom = tod_concourse.get("geometry")
        if raw_tod_geom is None:
            raise ValueError("tod_concourse.geometry 不能为空。")
        tod_geoms = _extract_geoms_flexible(raw_tod_geom, allowed_kinds=_CONCOURSE_KINDS)
        if not tod_geoms:
            raise ValueError("tod_concourse.geometry 无效。")
        tod_geom_wgs = unary_union(tod_geoms) if len(tod_geoms) > 1 else tod_geoms[0]
        tod_width_m = _parse_float(
            tod_concourse.get("corridor_width_m"), "tod_concourse.corridor_width_m", optional=True, min_val=0.0
        )
        tod_height_m = _parse_float(
            tod_concourse.get("clear_height_m"), "tod_concourse.clear_height_m", optional=True, min_val=0.0
        )
        raw_station = tod_concourse.get("station_point")
        if raw_station is not None:
            st_geoms = _extract_geoms_flexible(raw_station, allowed_kinds=_STATION_KINDS)
            if not st_geoms:
                raise ValueError("tod_concourse.station_point 无效。")
            tod_station_wgs = unary_union(st_geoms) if len(st_geoms) > 1 else st_geoms[0]

    # 2. Extract and project all geometries on a unified metric plane
    parcel_geoms = _extract_geoms_flexible(parcel_boundary, allowed_kinds=_POLY_KINDS)
    if not parcel_geoms:
        raise ValueError("parcel_boundary 不能为空。")
    parcel_wgs = _ensure_valid(unary_union(parcel_geoms)) if len(parcel_geoms) > 1 else parcel_geoms[0]

    bldg_wgs_list = _extract_geoms_flexible(building_footprints, allowed_kinds=_POLY_KINDS)
    bsmt_wgs_list = _extract_geoms_flexible(basement_footprint, allowed_kinds=_POLY_KINDS)
    heritage_wgs_list = _extract_geoms_flexible(protected_heritage_locks, allowed_kinds=_POLY_KINDS)
    water_wgs_list = _extract_geoms_flexible(water_blueline, allowed_kinds=_WATER_KINDS)

    geom_pool: list[BaseGeometry] = [parcel_wgs]
    geom_pool.extend(bldg_wgs_list)
    geom_pool.extend(bsmt_wgs_list)
    geom_pool.extend(heritage_wgs_list)
    geom_pool.extend(water_wgs_list)
    if tod_geom_wgs is not None:
        geom_pool.append(tod_geom_wgs)
    if tod_station_wgs is not None:
        geom_pool.append(tod_station_wgs)

    plane = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=norm_crs)
    parcel_proj = _extract_polygonal(_ensure_valid(plane.project(parcel_wgs)))
    if parcel_proj is None or float(parcel_proj.area) <= 0.0:
        raise ValueError("INVALID_PARCEL_BOUNDARY")

    bldg_proj_list = [_ensure_valid(plane.project(g)) for g in bldg_wgs_list]
    bldg_union = _extract_polygonal(unary_union(bldg_proj_list)) if bldg_proj_list else None

    heritage_proj = [_ensure_valid(plane.project(g)) for g in heritage_wgs_list]
    water_proj = [_ensure_valid(plane.project(g)) for g in water_wgs_list]
    water_linear_half_width_m = max(setback_m, MIN_LINEAR_WATER_CUT_HALF_WIDTH_M)
    water_exclusions = _buffer_exclusion_geoms(water_proj, water_linear_half_width_m)
    exclusion_parts = [g for g in (*heritage_proj, *water_exclusions) if g is not None and not g.is_empty]
    exclusion_union = _ensure_valid(unary_union(exclusion_parts)) if exclusion_parts else None

    # 3. Compute net underground basement envelope
    if bsmt_wgs_list:
        bsmt_proj_list = [_ensure_valid(plane.project(g)) for g in bsmt_wgs_list]
        raw_bsmt = _extract_polygonal(unary_union(bsmt_proj_list))
        raw_bsmt = _extract_polygonal(raw_bsmt.intersection(parcel_proj)) if raw_bsmt is not None else None
    else:
        raw_bsmt = _extract_polygonal(parcel_proj.buffer(-setback_m) if setback_m > 0.0 else parcel_proj)

    raw_bsmt_area = float(raw_bsmt.area) if raw_bsmt is not None else 0.0
    if raw_bsmt is not None and exclusion_union is not None:
        basement_poly = _extract_polygonal(raw_bsmt.difference(exclusion_union))
    else:
        basement_poly = raw_bsmt

    net_basement_area_m2 = float(basement_poly.area) if basement_poly is not None else 0.0
    excluded_area_m2 = max(0.0, raw_bsmt_area - net_basement_area_m2)

    # 4. Inherit L6-A human-locked planning conditions ONCE (strictly read-only).
    # When direct `required_parking_spaces` is supplied, omit `parking_per_100m2` from
    # `caller_conditions` so `effective_conditions.get("parking_per_100m2")` is present
    # IF AND ONLY IF the L6-A ledger actually locked `parking_per_100m2`.
    caller_conditions: dict[str, Any] = {}
    if caller_min_green is not None:
        caller_conditions["min_green_ratio_pct"] = caller_min_green
    if req_spaces_raw is None and caller_parking_rate is not None:
        caller_conditions["parking_per_100m2"] = caller_parking_rate

    effective_conditions, conditions_meta = resolve_effective_planning_conditions(
        project_dir,
        project_id,
        caller_conditions,
    )
    effective_min_green = effective_conditions.get("min_green_ratio_pct")
    locked_parking_rate = effective_conditions.get("parking_per_100m2") if req_spaces_raw is not None else None
    if req_spaces_raw is not None:
        if locked_parking_rate is not None and caller_parking_rate is not None:
            effective_parking_rate = max(locked_parking_rate, caller_parking_rate)
            if caller_parking_rate < locked_parking_rate - 1e-9:
                clamped = list(conditions_meta.get("clamped_fields") or [])
                if "parking_per_100m2" not in clamped:
                    clamped.append("parking_per_100m2")
                conditions_meta = {**conditions_meta, "clamped_fields": sorted(set(clamped))}
        elif locked_parking_rate is not None:
            effective_parking_rate = locked_parking_rate
        else:
            effective_parking_rate = caller_parking_rate
    else:
        effective_parking_rate = effective_conditions.get("parking_per_100m2")

    # 5. Per-part minimum inscribed width probe & parking layout efficiency
    basement_parts = _iter_polygons(basement_poly) if basement_poly is not None else []
    part_stats: list[dict[str, Any]] = []
    for part in basement_parts:
        part_area = float(part.area)
        if part_area <= 0.0:
            continue
        part_usable = part_area * (1.0 - mep_ratio)
        part_width = _min_inscribed_width_m(part)
        part_narrow = part_width < MIN_DOUBLE_LOADED_WIDTH_M - 1e-4
        part_stall_area = NARROW_STALL_AREA_M2 if part_narrow else STANDARD_STALL_AREA_M2
        part_stalls = int(math.floor(part_usable / part_stall_area + 1e-9))
        part_stats.append({
            "area_m2": part_area,
            "usable_area_m2": part_usable,
            "inscribed_width_m": part_width,
            "is_narrow": part_narrow,
            "stall_area_m2": part_stall_area,
            "stalls": part_stalls,
        })

    meaningful_parts = [
        p for p in part_stats if p["usable_area_m2"] >= NARROW_STALL_AREA_M2 - 1e-9 or p["stalls"] > 0
    ]
    if not meaningful_parts and part_stats:
        meaningful_parts = [max(part_stats, key=lambda p: p["area_m2"])]

    if meaningful_parts:
        inscribed_width_m = min(p["inscribed_width_m"] for p in meaningful_parts)
        is_narrow = any(p["is_narrow"] for p in meaningful_parts)
        total_meaningful_usable = sum(p["usable_area_m2"] for p in meaningful_parts)
        if total_meaningful_usable > 0.0:
            stall_area_m2 = round(
                sum(p["usable_area_m2"] * p["stall_area_m2"] for p in meaningful_parts)
                / total_meaningful_usable,
                2,
            )
        else:
            stall_area_m2 = NARROW_STALL_AREA_M2 if is_narrow else STANDARD_STALL_AREA_M2
    else:
        inscribed_width_m = 0.0
        is_narrow = True
        stall_area_m2 = NARROW_STALL_AREA_M2

    warnings: list[str] = []
    if meaningful_parts and is_narrow and net_basement_area_m2 > 0.0:
        warnings.append("NARROW_BASEMENT_LAYOUT_WARNING")

    usable_parking_area_per_floor = net_basement_area_m2 * (1.0 - mep_ratio)
    stalls_per_floor = sum(p["stalls"] for p in part_stats)

    # Resolve required parking stalls without fabricating 0 when inputs are missing
    parking_missing: list[str] = []
    required_stalls: int | None = None
    if req_spaces_raw is not None:
        caller_stalls = 0 if req_spaces_raw <= 0.0 else int(math.ceil(req_spaces_raw - 1e-9))
        if (
            conditions_meta["locked_active"]
            and locked_parking_rate is not None
            and gfa_m2 is not None
        ):
            locked_raw = gfa_m2 / 100.0 * locked_parking_rate
            locked_min_stalls = 0 if locked_raw <= 0.0 else int(math.ceil(locked_raw - 1e-9))
            if caller_stalls < locked_min_stalls:
                required_stalls = locked_min_stalls
                clamped = list(conditions_meta.get("clamped_fields") or [])
                if "required_parking_spaces" not in clamped:
                    clamped.append("required_parking_spaces")
                conditions_meta = {**conditions_meta, "clamped_fields": sorted(set(clamped))}
            else:
                required_stalls = caller_stalls
        else:
            required_stalls = caller_stalls
    elif gfa_m2 is not None and effective_parking_rate is not None:
        raw_stalls = gfa_m2 / 100.0 * effective_parking_rate
        required_stalls = 0 if raw_stalls <= 0.0 else int(math.ceil(raw_stalls - 1e-9))
    else:
        if gfa_m2 is None and effective_parking_rate is None:
            parking_missing.extend(["required_parking_spaces", "total_gfa_m2", "parking_per_100m2"])
        else:
            if gfa_m2 is None:
                parking_missing.append("total_gfa_m2")
            if effective_parking_rate is None:
                parking_missing.append("parking_per_100m2")

    required_levels: int | None = None
    violations: list[dict[str, Any]] = []

    if required_stalls is None:
        parking_status = "insufficient_data"
        parking_reason = "MISSING_PARKING_DEMAND_INPUTS"
    elif required_stalls == 0:
        required_levels = 0
        parking_status = "ok"
        parking_reason = "OK"
    elif stalls_per_floor == 0:
        parking_status = "blocked"
        parking_reason = "BASEMENT_ENVELOPE_TOO_SMALL"
        violations.append({
            "domain": "parking",
            "code": "BASEMENT_ENVELOPE_TOO_SMALL",
            "message": f"地下车库净面积 {net_basement_area_m2:.1f} m² 单层无法布置有效停车位（需 {required_stalls} 辆）。",
        })
    else:
        required_levels = int(math.ceil(required_stalls / stalls_per_floor))
        if required_levels > max_levels:
            parking_status = "blocked"
            parking_reason = "BASEMENT_LEVELS_EXCEEDED"
            violations.append({
                "domain": "parking",
                "code": "BASEMENT_LEVELS_EXCEEDED",
                "message": f"地下车库需开挖 {required_levels} 层，超出最大允许层数 {max_levels} 层。",
                "required_levels": required_levels,
                "max_basement_levels": max_levels,
            })
        else:
            parking_status = "ok"
            parking_reason = "OK"

    planned_levels = min(required_levels or 1, max_levels)
    total_net_basement_area_m2 = net_basement_area_m2 * planned_levels

    parking_audit = {
        "status": parking_status,
        "reason_code": parking_reason,
        "total_gfa_m2": round(gfa_m2, 2) if gfa_m2 is not None else None,
        "effective_parking_per_100m2": round(effective_parking_rate, 4) if effective_parking_rate is not None else None,
        "required_parking_spaces": required_stalls,
        "stall_area_m2": stall_area_m2,
        "stalls_per_floor": stalls_per_floor,
        "required_levels": required_levels,
        "max_basement_levels": max_levels,
        "planned_levels": planned_levels,
        "max_parking_capacity": stalls_per_floor * max_levels,
        "total_net_basement_area_m2": round(total_net_basement_area_m2, 2),
        "missing_inputs": parking_missing,
    }

    # 6. Soil-cover green ratio discount audit
    green_audit, natural_soil_geom, over_slab_geom = _compute_soil_cover_green_audit(
        parcel_proj,
        bldg_union,
        basement_poly,
        soil_cover_depth_m=depth_m,
        soil_cover_credit_table=soil_cover_credit_table,
        green_share_natural=g_nat,
        green_share_over_slab=g_slab,
        min_green_ratio_pct=effective_min_green,
    )
    if green_audit["status"] == "blocked":
        violations.append({
            "domain": "soil_cover_green",
            "code": "UNDERGROUND_ERODED_GREEN_RATIO",
            "message": (
                f"覆土折算后有效绿地率 {green_audit['effective_green_ratio_pct']:.2f}% 低于下限 "
                f"{green_audit['target_min_green_ratio_pct']:.2f}%。"
            ),
            "basement_shrink_m2_needed": green_audit["basement_shrink_m2_needed"],
            "min_soil_depth_m_needed": green_audit["min_soil_depth_m_needed"],
        })

    # 7. Civil defense (人防) audit
    cd_missing: list[str] = []
    req_cd_m2: float | None = None
    cd_deficit_m2: float | None = None
    cd_surplus_m2: float | None = None
    if cd_ratio_pct is None:
        cd_status = "insufficient_data"
        cd_reason = "MISSING_CIVIL_DEFENSE_INPUTS"
        cd_missing.append("civil_defense_ratio_pct")
    elif gfa_m2 is None:
        cd_status = "insufficient_data"
        cd_reason = "MISSING_CIVIL_DEFENSE_INPUTS"
        cd_missing.append("total_gfa_m2")
    else:
        req_cd_m2 = gfa_m2 * (cd_ratio_pct / 100.0)
        if req_cd_m2 > total_net_basement_area_m2 + 1e-9:
            cd_status = "blocked"
            cd_reason = "CIVIL_DEFENSE_AREA_DEFICIT"
            cd_deficit_m2 = round(req_cd_m2 - total_net_basement_area_m2, 2)
            cd_surplus_m2 = 0.0
            violations.append({
                "domain": "civil_defense",
                "code": "CIVIL_DEFENSE_AREA_DEFICIT",
                "message": (
                    f"人防配建面积需求 {req_cd_m2:.1f} m² 超出地下室净面积总和 "
                    f"{total_net_basement_area_m2:.1f} m²（缺口 {cd_deficit_m2:.1f} m²）。"
                ),
                "deficit_m2": cd_deficit_m2,
            })
        else:
            cd_status = "ok"
            cd_reason = "OK"
            cd_deficit_m2 = 0.0
            cd_surplus_m2 = round(total_net_basement_area_m2 - req_cd_m2, 2)

    civil_defense_audit = {
        "status": cd_status,
        "reason_code": cd_reason,
        "civil_defense_ratio_pct": round(cd_ratio_pct, 3) if cd_ratio_pct is not None else None,
        "total_gfa_m2": round(gfa_m2, 2) if gfa_m2 is not None else None,
        "required_civil_defense_m2": round(req_cd_m2, 2) if req_cd_m2 is not None else None,
        "total_net_basement_area_m2": round(total_net_basement_area_m2, 2),
        "planned_levels": planned_levels,
        "deficit_m2": cd_deficit_m2,
        "surplus_m2": cd_surplus_m2,
        "missing_inputs": cd_missing,
    }

    # 8. TOD concourse connectivity & clearance audit
    tod_proj: BaseGeometry | None = None
    if tod_concourse is None:
        tod_concourse_audit: dict[str, Any] = {
            "status": "not_applicable",
            "reason_code": "NOT_APPLICABLE",
            "corridor_width_m": None,
            "min_corridor_width_m": TOD_MIN_CORRIDOR_WIDTH_M,
            "width_compliant": None,
            "clear_height_m": None,
            "min_clear_height_m": TOD_MIN_CLEAR_HEIGHT_M,
            "height_compliant": None,
            "intersects_basement": None,
            "distance_to_basement_m": None,
            "station_distance_m": None,
            "issues": [],
            "missing_inputs": [],
        }
    else:
        assert tod_geom_wgs is not None
        tod_proj = _ensure_valid(plane.project(tod_geom_wgs))
        tod_station_proj = (
            _ensure_valid(plane.project(tod_station_wgs)) if tod_station_wgs is not None else None
        )

        intersects_basement = bool(
            basement_poly is not None and not basement_poly.is_empty and tod_proj.intersects(basement_poly)
        )
        dist_to_bsmt = (
            round(float(tod_proj.distance(basement_poly)), 2)
            if basement_poly is not None and not basement_poly.is_empty
            else None
        )
        station_dist = (
            round(float(tod_proj.distance(tod_station_proj)), 2)
            if tod_station_proj is not None
            else None
        )

        tod_missing: list[str] = []
        tod_issues: list[str] = []
        width_ok: bool | None = None
        height_ok: bool | None = None

        if tod_width_m is None:
            tod_missing.append("tod_concourse.corridor_width_m")
        else:
            width_ok = tod_width_m >= TOD_MIN_CORRIDOR_WIDTH_M - 1e-9
            if not width_ok:
                tod_issues.append("CORRIDOR_WIDTH_BELOW_6M")

        if tod_height_m is None:
            tod_missing.append("tod_concourse.clear_height_m")
        else:
            height_ok = tod_height_m >= TOD_MIN_CLEAR_HEIGHT_M - 1e-9
            if not height_ok:
                tod_issues.append("CLEAR_HEIGHT_BELOW_3_2M")

        if not intersects_basement:
            tod_issues.append("CONCOURSE_DISCONNECTED_FROM_BASEMENT")

        if tod_issues:
            tod_status = "blocked"
            tod_reason = "TOD_CONCOURSE_NONCOMPLIANT"
            violations.append({
                "domain": "tod_concourse",
                "code": "TOD_CONCOURSE_NONCOMPLIANT",
                "message": f"TOD 地下连通道不合规: {', '.join(tod_issues)}",
                "issues": list(tod_issues),
            })
        elif tod_missing:
            tod_status = "insufficient_data"
            tod_reason = "MISSING_TOD_CONCOURSE_DIMENSIONS"
        else:
            tod_status = "ok"
            tod_reason = "OK"

        tod_concourse_audit = {
            "status": tod_status,
            "reason_code": tod_reason,
            "corridor_width_m": round(tod_width_m, 2) if tod_width_m is not None else None,
            "min_corridor_width_m": TOD_MIN_CORRIDOR_WIDTH_M,
            "width_compliant": width_ok,
            "clear_height_m": round(tod_height_m, 2) if tod_height_m is not None else None,
            "min_clear_height_m": TOD_MIN_CLEAR_HEIGHT_M,
            "height_compliant": height_ok,
            "intersects_basement": intersects_basement,
            "distance_to_basement_m": dist_to_bsmt,
            "station_distance_m": station_dist,
            "issues": tod_issues,
            "missing_inputs": tod_missing,
        }

    # 9. Overall status rollup (precedence: blocked > active insufficient_data > ok).
    # Optional omitted civil_defense (`civil_defense_ratio_pct is None`) stays
    # `civil_defense_audit.status == "insufficient_data"` without downgrading an otherwise passing run,
    # whereas active audits (parking, soil_cover_green, supplied TOD concourse, and explicitly-requested
    # civil_defense) strictly require all inputs before overall status can be "ok".
    ordered_subs = (
        ("parking", parking_audit),
        ("soil_cover_green", green_audit),
        ("civil_defense", civil_defense_audit),
        ("tod_concourse", tod_concourse_audit),
    )
    active_subs: list[tuple[str, dict[str, Any]]] = [
        ("parking", parking_audit),
        ("soil_cover_green", green_audit),
    ]
    if cd_ratio_pct is not None:
        active_subs.append(("civil_defense", civil_defense_audit))
    if tod_concourse is not None:
        active_subs.append(("tod_concourse", tod_concourse_audit))

    blocked_subs = [sub for _, sub in ordered_subs if sub["status"] == "blocked"]
    active_insuff_subs = [sub for _, sub in active_subs if sub["status"] == "insufficient_data"]

    if blocked_subs:
        overall_status = "blocked"
        reason_code = str(blocked_subs[0]["reason_code"])
    elif active_insuff_subs:
        overall_status = "insufficient_data"
        reason_code = str(active_insuff_subs[0]["reason_code"])
    else:
        overall_status = "ok"
        reason_code = "OK"

    all_missing: list[str] = []
    for _, sub in ordered_subs:
        all_missing.extend(sub.get("missing_inputs") or [])

    # 10. Build overlay_geojson with all 4 layers
    overlay_features: list[dict[str, Any]] = []
    if basement_poly is not None:
        gj = safe_geojson_output(plane, basement_poly)
        if gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "basement_envelope",
                    "net_basement_area_m2": round(net_basement_area_m2, 2),
                    "inscribed_width_m": round(inscribed_width_m, 2),
                    "stall_area_m2": stall_area_m2,
                    "stalls_per_floor": stalls_per_floor,
                    "required_levels": required_levels,
                    "max_basement_levels": max_levels,
                    "status": parking_audit["status"],
                },
            })

    if over_slab_geom is not None:
        gj = safe_geojson_output(plane, over_slab_geom)
        if gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "over_slab_green_zone",
                    "area_m2": green_audit["over_slab_area_m2"],
                    "soil_cover_depth_m": green_audit["soil_cover_depth_m"],
                    "soil_cover_credit": green_audit["soil_cover_credit"],
                    "effective_green_area_m2": green_audit["over_slab_effective_green_m2"],
                    "status": green_audit["status"],
                },
            })

    if natural_soil_geom is not None:
        gj = safe_geojson_output(plane, natural_soil_geom)
        if gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "natural_soil_zone",
                    "area_m2": green_audit["natural_soil_area_m2"],
                    "soil_cover_credit": 1.0,
                    "effective_green_area_m2": green_audit["natural_soil_effective_green_m2"],
                },
            })

    if tod_proj is not None:
        gj = safe_geojson_output(plane, tod_proj)
        if gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "tod_concourse",
                    "corridor_width_m": tod_concourse_audit["corridor_width_m"],
                    "clear_height_m": tod_concourse_audit["clear_height_m"],
                    "intersects_basement": tod_concourse_audit["intersects_basement"],
                    "status": tod_concourse_audit["status"],
                },
            })

    return {
        "operator_rev": UNDERGROUND_SPACE_REV,
        "analysis_crs": plane.dst.to_string(),
        "status": overall_status,
        "overall_status": overall_status,
        "reason_code": reason_code,
        "sub_statuses": {name: sub["status"] for name, sub in ordered_subs},
        "envelope": {
            "parcel_area_m2": green_audit["parcel_area_m2"],
            "building_footprint_area_m2": green_audit["building_footprint_area_m2"],
            "basement_setback_m": round(setback_m, 2),
            "used_explicit_basement_footprint": bool(bsmt_wgs_list),
            "excluded_area_m2": round(excluded_area_m2, 2),
            "net_basement_area_m2": round(net_basement_area_m2, 2),
            "inscribed_width_m": round(inscribed_width_m, 2),
            "is_narrow_layout": is_narrow,
            "core_mep_ratio": round(mep_ratio, 4),
            "usable_parking_area_per_floor_m2": round(usable_parking_area_per_floor, 2),
        },
        "parking_audit": parking_audit,
        "green_audit": green_audit,
        "civil_defense_audit": civil_defense_audit,
        "tod_concourse_audit": tod_concourse_audit,
        "locked_conditions_meta": conditions_meta,
        "warnings": warnings,
        "violations": violations,
        "missing_inputs": _dedup_list(all_missing),
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


def _init_underground_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS underground_space_studies (
            project_id VARCHAR NOT NULL,
            study_id VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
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
            PRIMARY KEY (project_id, study_id)
        )
    """)


def _decode_json_dict(raw: Any) -> dict[str, Any]:
    """Decode a persisted JSON object column strictly into a dict or raise StoreError(500)."""
    if not isinstance(raw, str):
        raise StoreError("CORRUPT_STUDY_RECORD", status_code=500)
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise StoreError("CORRUPT_STUDY_RECORD", status_code=500) from exc
    if not isinstance(parsed, dict):
        raise StoreError("CORRUPT_STUDY_RECORD", status_code=500)
    return parsed


def _parse_store_limit(limit: Any) -> int:
    """Strictly validate list_studies limit: reject bool, non-int floats, NaN/Inf, bad strings, <= 0."""
    if isinstance(limit, bool):
        raise StoreError("INVALID_LIMIT", status_code=400)
    if isinstance(limit, int):
        iv = limit
    elif isinstance(limit, (float, Decimal)):
        fv = float(limit)
        if not math.isfinite(fv) or not fv.is_integer():
            raise StoreError("INVALID_LIMIT", status_code=400)
        iv = int(fv)
    elif isinstance(limit, str):
        s = limit.strip()
        if not s or not s.isdigit():
            raise StoreError("INVALID_LIMIT", status_code=400)
        iv = int(s)
    else:
        raise StoreError("INVALID_LIMIT", status_code=400)
    if iv <= 0:
        raise StoreError("INVALID_LIMIT", status_code=400)
    return min(100, iv)


class UndergroundSpaceStore:
    """Persists L6-C underground space studies strictly inside <project_dir>/harness-proposals.duckdb.

    Read methods (`list_studies`, `get_study`) open DuckDB with strictly `read_only=True` and guard
    table existence with `_table_exists_ro`, guaranteeing 0-byte SHA-256 immutability on reads.
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_summary(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "study_id": row[1],
            "title": row[2],
            "status": row[3],
            "reason_code": row[4],
            "operator_rev": row[5],
            "analysis_crs": row[6],
            "boundary_revision": row[7],
            "project_version": row[8],
            "note": row[9],
            "result": _decode_json_dict(row[10]),
            "result_digest": row[11],
            "created_at": row[12],
        }

    def save_study(
        self,
        *,
        request_payload: dict[str, Any],
        result: dict[str, Any],
        study_id: str | None = None,
        title: str | None = None,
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

        clean_study_id = (
            _check_ref(study_id, "INVALID_STUDY_ID") if study_id is not None else f"ugs_{uuid4().hex[:12]}"
        )
        raw_title = title if title is not None else request_payload.get("title")
        clean_title = (str(raw_title).strip()[:120] if raw_title is not None else "") or "地下空间与覆土绿地评估"
        status = str(result.get("overall_status") or result.get("status") or "insufficient_data")[:32]
        reason_code = str(result.get("reason_code") or "")[:64]
        op_rev = str(result.get("operator_rev") or UNDERGROUND_SPACE_REV)[:48]
        clean_note = (str(note).strip()[:500] or None) if note is not None else None
        req_json = _encode(request_payload)
        res_json = _encode(result)
        res_digest = _digest(result)
        now = _now_iso()

        with _DB_LOCK:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_underground_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    db.execute(
                        """
                        INSERT INTO underground_space_studies(
                            project_id, study_id, title, status, reason_code, operator_rev,
                            analysis_crs, boundary_revision, project_version, note,
                            request_json, result_json, result_digest, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            clean_study_id,
                            clean_title,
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
                    raise StoreError("DUPLICATE_STUDY_ID", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "project_id": self.project_id,
            "study_id": clean_study_id,
            "title": clean_title,
            "status": status,
            "reason_code": reason_code,
            "operator_rev": op_rev,
            "result_digest": res_digest,
            "created_at": now,
        }

    def list_studies(self, limit: int = 30) -> list[dict[str, Any]]:
        cap = _parse_store_limit(limit)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "underground_space_studies"):
                    return []
                rows = db.execute(
                    """
                    SELECT project_id, study_id, title, status, reason_code, operator_rev,
                           analysis_crs, boundary_revision, project_version, note,
                           result_json, result_digest, created_at
                    FROM underground_space_studies
                    WHERE project_id = ?
                    ORDER BY created_at DESC, study_id DESC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                summaries: list[dict[str, Any]] = []
                for row in rows:
                    try:
                        summaries.append(self._row_to_summary(row))
                    except StoreError:
                        continue
                return summaries

    def get_study(self, study_id: str) -> dict[str, Any] | None:
        clean_id = _check_ref(study_id, "INVALID_STUDY_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "underground_space_studies"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, study_id, title, status, reason_code, operator_rev,
                           analysis_crs, boundary_revision, project_version, note,
                           request_json, result_json, result_digest, created_at
                    FROM underground_space_studies
                    WHERE project_id = ? AND study_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                if row is None:
                    return None
                return {
                    "project_id": row[0],
                    "study_id": row[1],
                    "title": row[2],
                    "status": row[3],
                    "reason_code": row[4],
                    "operator_rev": row[5],
                    "analysis_crs": row[6],
                    "boundary_revision": row[7],
                    "project_version": row[8],
                    "note": row[9],
                    "request": _decode_json_dict(row[10]),
                    "result": _decode_json_dict(row[11]),
                    "result_digest": row[12],
                    "created_at": row[13],
                }
