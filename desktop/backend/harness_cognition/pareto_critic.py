"""L6-F Task 1B: Independent Spatial Morphology Critic, 5-Objective Constrained Pareto Massing
Frontier Optimizer & Isolated Read-Only-Safe DuckDB Store (`pareto_frontier_studies`).

Hard invariants:
- Pure CPU deterministic execution (0 outbound network calls, 0 LLM calls, 0 new runtime packages).
- `workspace.duckdb` and `project-materials.duckdb` are NEVER opened for writing.
- All persistent studies live exclusively inside `<project_dir>/harness-proposals.duckdb`
  (`pareto_frontier_studies`) using `_DB_LOCK` and `_DB_CONFIG`.
- All read methods on `ParetoFrontierStore` (`get_study`, `list_studies`, `get_latest_study`)
  guard on `path.exists()`, open DuckDB with `read_only=True`, and verify `_table_exists_ro`,
  guaranteeing 0-byte SHA-256 read immutability.
- L6-A locked planning conditions are resolved strictly read-only via
  `resolve_effective_planning_conditions` and hard-clamp looser bounds unconditionally.
- Active `human_design_locks` (`forbid_building_zone`, `preserve_open_corridor`,
  `keep_building_footprint`, `keep_building_height`) are treated as immovable hard constraints.
- Strict C3 honesty: empty/invalid building inputs emit `status="insufficient_data"` with
  `morphology_score_0_100=None` (NEVER fabricating scores); infeasible Pareto problems emit
  `status="blocked"` with `reason_code="NO_FEASIBLE_PARETO_CANDIDATE"` (NEVER violating redlines).
"""
from __future__ import annotations

from contextlib import closing
from decimal import Decimal
from itertools import permutations
import json
import math
from pathlib import Path
from typing import Any
from uuid import uuid4

import duckdb
import numpy as np
from pyproj import Transformer
from shapely import STRtree, affinity, force_2d, make_valid
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon, box, mapping
from shapely.geometry.base import BaseGeometry
from shapely.geometry.polygon import orient
from shapely.ops import nearest_points, unary_union

from desktop.backend.harness_district.renewal_proforma import solve_renewal_proforma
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
from desktop.backend.harness_planning.sunlight_fire import (
    HIGH_RISE_THRESHOLD_M,
    MIN_SOLAR_ALTITUDE_DEG,
    STANDARD_DAYS,
    _fire_separation_requirement,
    _make_oriented_pad,
    _sample_equatorward_facade_points,
    cast_shadow_polygon,
    solar_position,
)
from desktop.backend.harness_s4.engine import (
    PROTECTED_CLEARANCE_M,
    _extract_polygons,
    _scale_polygon_to_area,
    _synthesize_volumes_metric,
    sanitize_massing_params,
    sanitize_planning_conditions,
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

MORPHOLOGY_CRITIC_REV = "l6f-morphology-critic.v1"
PARETO_FRONTIER_REV = "l6f-pareto-frontier.v1"

PARETO_OBJECTIVE_KEYS: tuple[str, ...] = (
    "obj_far_attainment",
    "obj_sunlight_margin",
    "obj_open_green_svf",
    "obj_economic_balance",
    "obj_morphology_quality",
)

ARCHETYPE_LABELS: tuple[str, ...] = (
    "高容开发型",
    "日照宜居型",
    "风貌退台型",
    "经济平衡型",
    "形态均衡型",
)

_LAYOUT_ORDER: tuple[str, ...] = (
    "courtyard",
    "podium_tower",
    "point_towers",
    "row_bars",
)

ALLOWED_LOCK_KINDS = frozenset({
    "keep_building_footprint",
    "keep_building_height",
    "forbid_building_zone",
    "preserve_open_corridor",
})

_NON_BUILDING_KINDS = frozenset({"envelope", "parcel_boundary", "setback"})
_NON_BUILDING_LAYERS = frozenset({
    "sunlight_shadow",
    "fire_conflict",
    "fire_rescue_pad",
    "morphology_critic_flag",
    "parcel_boundary",
    "human_design_lock",
    "forbid_building_zone",
})

_HALTON_PRIMES: tuple[int, ...] = (2, 3, 5, 7, 11, 13, 17, 19)


# ---------------------------------------------------------------------------
# Scalar & Geometry Normalization Helpers
# ---------------------------------------------------------------------------
def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def _parse_finite_float(
    val: Any,
    name: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    exclusive_min: float | None = None,
) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        raise ValueError(f"{name} 必须为有限数值，不能为布尔值或非数值类型。")
    fv = float(val)
    if not math.isfinite(fv):
        raise ValueError(f"{name} 必须为有限数值。")
    if min_val is not None and fv < min_val:
        raise ValueError(f"{name} 不得小于 {min_val}: {fv}")
    if exclusive_min is not None and fv <= exclusive_min:
        raise ValueError(f"{name} 必须严格大于 {exclusive_min}: {fv}")
    if max_val is not None and fv > max_val:
        raise ValueError(f"{name} 不得大于 {max_val}: {fv}")
    return fv


def _parse_opt_finite_float(
    val: Any,
    name: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    exclusive_min: float | None = None,
) -> float | None:
    """Strictly parse optional numeric attribute: rejects bool, non-numeric, NaN, and Inf."""
    if val is None or val == "":
        return None
    return _parse_finite_float(
        val,
        name,
        min_val=min_val,
        max_val=max_val,
        exclusive_min=exclusive_min,
    )


def _parse_opt_int_attr(
    val: Any,
    name: str,
    *,
    min_val: int = 1,
    max_val: int = 300,
) -> int | None:
    """Strictly parse optional integer attribute: rejects bool, non-numeric, NaN/Inf, non-integers."""
    if val is None or val == "":
        return None
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        raise ValueError(f"{name} 必须为有限整数，不能为布尔值或非数值类型。")
    fv = float(val)
    if not math.isfinite(fv) or not fv.is_integer():
        raise ValueError(f"{name} 必须为有限整数: {val!r}")
    iv = int(fv)
    if iv < min_val or iv > max_val:
        raise ValueError(f"{name} 超出合法区间 [{min_val}, {max_val}]: {iv}")
    return iv


def _check_raw_coords(coords: Any, name: str) -> None:
    """Recursively reject bools, non-numeric coordinates, and NaN/Inf before Shapely parsing."""
    if not isinstance(coords, (list, tuple)) or not coords:
        raise ValueError(f"{name} 坐标为空或格式无效。")
    first = coords[0]
    if isinstance(first, (list, tuple)):
        for sub in coords:
            _check_raw_coords(sub, name)
        return
    if len(coords) < 2:
        raise ValueError(f"{name} 坐标点至少需要 2 个数值。")
    for v in coords:
        if isinstance(v, bool) or not isinstance(v, (int, float, Decimal)):
            raise ValueError(f"{name} 坐标必须为有限数值（拒绝布尔值/非数值）。")
        if not math.isfinite(float(v)):
            raise ValueError(f"{name} 坐标包含非有限数值 (NaN/Inf)。")


def _validate_raw_geojson_coords(raw: Any, name: str) -> None:
    """Recursively inspect raw GeoJSON structures for bool / non-numeric / NaN / Inf coordinates."""
    if raw is None:
        return
    if isinstance(raw, (list, tuple)):
        for idx, item in enumerate(raw):
            _validate_raw_geojson_coords(item, f"{name}[{idx}]")
        return
    if not isinstance(raw, dict):
        raise ValueError(f"{name} 必须为 GeoJSON 字典。")
    gtype = raw.get("type")
    if gtype == "FeatureCollection":
        feats = raw.get("features")
        if not isinstance(feats, (list, tuple)):
            raise ValueError(f"{name}.features 必须为列表。")
        for idx, feat in enumerate(feats):
            _validate_raw_geojson_coords(feat, f"{name}.features[{idx}]")
        return
    if gtype == "Feature":
        geom = raw.get("geometry")
        if geom is None:
            raise ValueError(f"{name}.geometry 不能为空。")
        _validate_raw_geojson_coords(geom, f"{name}.geometry")
        return
    if "geometry" in raw and isinstance(raw.get("geometry"), dict):
        _validate_raw_geojson_coords(raw["geometry"], f"{name}.geometry")
        return
    if gtype == "GeometryCollection":
        geoms = raw.get("geometries")
        if not isinstance(geoms, (list, tuple)):
            raise ValueError(f"{name}.geometries 必须为列表。")
        for idx, g in enumerate(geoms):
            _validate_raw_geojson_coords(g, f"{name}.geometries[{idx}]")
        return
    if "coordinates" in raw:
        _check_raw_coords(raw["coordinates"], name)


def _validate_planning_conditions_strict(raw: Any) -> None:
    """Reject bool / NaN / Inf / non-numeric planning condition bounds before clamp & sanitize."""
    if raw is None:
        return
    if not isinstance(raw, dict):
        raise ValueError("planning_conditions 必须为对象字典。")
    numeric_keys = (
        "max_far",
        "min_far",
        "max_density_pct",
        "min_green_ratio_pct",
        "max_height_m",
        "min_setback_m",
        "max_demolition_ratio_pct",
        "site_total_existing_gfa_m2",
        "existing_parcel_gfa_m2",
        "parking_per_100m2",
    )
    for key in numeric_keys:
        if key in raw and raw[key] is not None and raw[key] != "":
            _parse_finite_float(raw[key], f"planning_conditions.{key}")


def _opt_float(val: Any) -> float | None:
    if val is None or val == "" or isinstance(val, bool):
        return None
    if isinstance(val, (int, float, Decimal)):
        fv = float(val)
        return fv if math.isfinite(fv) else None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            fv = float(s)
        except ValueError:
            return None
        return fv if math.isfinite(fv) else None
    return None


def _parse_strict_int(
    val: Any,
    name: str,
    *,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{name} 必须为整数，不能为布尔值或浮点数。")
    if min_val is not None and val < min_val:
        raise ValueError(f"{name} 不得小于 {min_val}: {val}")
    if max_val is not None and val > max_val:
        raise ValueError(f"{name} 不得大于 {max_val}: {val}")
    return int(val)


def _normalize_analysis_crs(analysis_crs: Any) -> str | None:
    if analysis_crs is None:
        return None
    if not isinstance(analysis_crs, str):
        raise ValueError("analysis_crs 必须为字符串或空。")
    cleaned = analysis_crs.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return cleaned


def _ensure_valid_poly(
    geom: BaseGeometry | None,
    *,
    min_area: float = 0.0,
) -> Polygon | MultiPolygon | None:
    if geom is None or geom.is_empty:
        return None
    g = force_2d(geom)
    if not g.is_valid:
        g = make_valid(g)
    if g.is_empty:
        return None
    if isinstance(g, (Polygon, MultiPolygon)):
        return g if g.area > min_area else None
    if hasattr(g, "geoms"):
        polys = [p for p in g.geoms if isinstance(p, (Polygon, MultiPolygon)) and not p.is_empty and p.area > min_area]
        if not polys:
            return None
        merged = unary_union(polys)
        return merged if isinstance(merged, (Polygon, MultiPolygon)) and merged.area > min_area else None
    return None


def _ring_to_polygon(
    ring: Any,
    holes: Any = None,
    *,
    name: str = "footprint_local_m",
) -> Polygon | None:
    if ring is None:
        return None
    _check_raw_coords(ring, name)
    if not isinstance(ring, (list, tuple)) or len(ring) < 3:
        raise ValueError(f"{name} 至少需要 3 个顶点。")
    pts: list[tuple[float, float]] = [(float(pt[0]), float(pt[1])) for pt in ring]
    if pts[0] != pts[-1]:
        pts.append(pts[0])
    if len(pts) < 4:
        raise ValueError(f"{name} 无法构成闭合多边形。")

    clean_holes: list[list[tuple[float, float]]] = []
    if holes is not None:
        if not isinstance(holes, (list, tuple)):
            raise ValueError(f"{name}.holes 必须为列表。")
        for h_idx, h in enumerate(holes):
            _check_raw_coords(h, f"{name}.holes[{h_idx}]")
            if len(h) < 3:
                raise ValueError(f"{name}.holes[{h_idx}] 至少需要 3 个顶点。")
            h_pts = [(float(pt[0]), float(pt[1])) for pt in h]
            if h_pts[0] != h_pts[-1]:
                h_pts.append(h_pts[0])
            if len(h_pts) < 4:
                raise ValueError(f"{name}.holes[{h_idx}] 无法构成闭合孔洞。")
            clean_holes.append(h_pts)

    poly = Polygon(pts, clean_holes if clean_holes else None)
    checked = _ensure_valid_poly(poly, min_area=1e-4)
    if isinstance(checked, Polygon):
        return checked
    if isinstance(checked, MultiPolygon):
        return max(checked.geoms, key=lambda p: p.area)
    raise ValueError(f"{name} 多边形面积为零或几何无效。")


def _ring_to_linestring(coords: Any, *, name: str = "centerline_local_m") -> LineString | None:
    if coords is None:
        return None
    _check_raw_coords(coords, name)
    if not isinstance(coords, (list, tuple)) or len(coords) < 2:
        raise ValueError(f"{name} 至少需要 2 个顶点。")
    pts: list[tuple[float, float]] = [(float(pt[0]), float(pt[1])) for pt in coords]
    line = LineString(pts)
    if line.is_empty or line.length <= 0.0:
        raise ValueError(f"{name} 折线长度必须大于 0。")
    return line


def _prop_get(item: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in item and item[k] is not None:
            return item[k]
    props = item.get("properties")
    if isinstance(props, dict):
        for k in keys:
            if k in props and props[k] is not None:
                return props[k]
    return None


def _prop_get_validated_float(
    item: dict[str, Any],
    keys: tuple[str, ...],
    prefix: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    exclusive_min: float | None = None,
) -> float | None:
    """Validate ALL present non-None alias keys against bool/NaN/Inf and return first by priority."""
    props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
    chosen: float | None = None
    for k in keys:
        if k in item and item[k] is not None and item[k] != "":
            fv = _parse_finite_float(
                item[k],
                f"{prefix}.{k}",
                min_val=min_val,
                max_val=max_val,
                exclusive_min=exclusive_min,
            )
            if chosen is None:
                chosen = fv
    for k in keys:
        if k in props and props[k] is not None and props[k] != "":
            fv = _parse_finite_float(
                props[k],
                f"{prefix}.properties.{k}",
                min_val=min_val,
                max_val=max_val,
                exclusive_min=exclusive_min,
            )
            if chosen is None:
                chosen = fv
    return chosen


def _extract_road_lines(raw_roads: Any) -> list[LineString]:
    if raw_roads is None:
        return []
    items: list[Any]
    if isinstance(raw_roads, dict):
        if raw_roads.get("type") == "FeatureCollection":
            feats = raw_roads.get("features")
            if not isinstance(feats, (list, tuple)):
                raise ValueError("abutting_roads.features 必须为列表。")
            items = list(feats)
        else:
            items = [raw_roads]
    elif isinstance(raw_roads, (list, tuple)):
        items = list(raw_roads)
    else:
        raise ValueError("abutting_roads 必须为折线列表或 GeoJSON FeatureCollection。")

    lines: list[LineString] = []
    for idx, item in enumerate(items):
        if isinstance(item, LineString):
            if not item.is_empty and item.length > 0.0:
                lines.append(force_2d(item))
            continue
        if isinstance(item, MultiLineString):
            for sub in item.geoms:
                if not sub.is_empty and sub.length > 0.0:
                    lines.append(force_2d(sub))
            continue
        if not isinstance(item, dict):
            raise ValueError(f"abutting_roads[{idx}] 必须为字典或折线几何。")
        if "centerline_local_m" in item:
            ln = _ring_to_linestring(
                item.get("centerline_local_m"),
                name=f"abutting_roads[{idx}].centerline_local_m",
            )
            if ln is not None:
                lines.append(ln)
            continue
        if "geometry" in item and item.get("type") not in ("Feature", "FeatureCollection"):
            geom_raw = item["geometry"]
            if geom_raw is None:
                raise ValueError(f"abutting_roads[{idx}].geometry 不能为空。")
        else:
            geom_raw = item
        _validate_raw_geojson_coords(geom_raw, f"abutting_roads[{idx}]")
        geoms = extract_geometries(
            geom_raw,
            allowed_kinds=("LineString", "MultiLineString", "Polygon", "MultiPolygon"),
        )
        for g in geoms:
            if isinstance(g, LineString) and g.length > 0.0:
                lines.append(g)
            elif isinstance(g, MultiLineString):
                lines.extend(s for s in g.geoms if s.length > 0.0)
            elif isinstance(g, (Polygon, MultiPolygon)) and not g.is_empty:
                b = g.boundary
                if isinstance(b, LineString) and b.length > 0.0:
                    lines.append(b)
                elif isinstance(b, MultiLineString):
                    lines.extend(s for s in b.geoms if s.length > 0.0)
    return lines


def _halton(index: int, base: int) -> float:
    f = 1.0
    r = 0.0
    i = index
    while i > 0:
        f /= float(base)
        r += f * (i % base)
        i //= base
    return r


# ---------------------------------------------------------------------------
# 1. Independent Spatial Morphology Critic
# ---------------------------------------------------------------------------
def _longest_continuous_facade_m(geom: Polygon | MultiPolygon) -> float:
    """Compute longest continuous straight/near-collinear exterior facade edge in meters."""
    polys = [geom] if isinstance(geom, Polygon) else list(geom.geoms)
    max_len = 0.0
    cos_thresh = math.cos(math.radians(10.0))

    for poly in polys:
        coords = list(poly.exterior.coords)
        if len(coords) < 4:
            continue
        segs: list[tuple[float, float, float]] = []  # (ux, uy, length)
        for i in range(len(coords) - 1):
            dx = float(coords[i + 1][0]) - float(coords[i][0])
            dy = float(coords[i + 1][1]) - float(coords[i][1])
            seg_len = math.hypot(dx, dy)
            if seg_len < 0.25:
                continue
            segs.append((dx / seg_len, dy / seg_len, seg_len))
        if not segs:
            continue
        # Merge consecutive collinear segments including wrap-around across ring start/end
        runs: list[tuple[float, float, float]] = []
        for ux, uy, slen in segs:
            if runs and (runs[-1][0] * ux + runs[-1][1] * uy) >= cos_thresh:
                px, py, plen = runs[-1]
                tot = plen + slen
                nx = (px * plen + ux * slen) / tot
                ny = (py * plen + uy * slen) / tot
                nmag = math.hypot(nx, ny) or 1.0
                runs[-1] = (nx / nmag, ny / nmag, tot)
            else:
                runs.append((ux, uy, slen))
        if len(runs) > 1 and (runs[0][0] * runs[-1][0] + runs[0][1] * runs[-1][1]) >= cos_thresh:
            runs[0] = (runs[0][0], runs[0][1], runs[0][2] + runs[-1][2])
            runs.pop()
        for _, _, rlen in runs:
            if rlen > max_len:
                max_len = rlen
    return max_len


def _footprint_orientation_and_dims(geom: Polygon | MultiPolygon) -> tuple[float, float, float]:
    """Return `(principal_orientation_deg_mod_180, long_side_m, short_side_m)` via MRR."""
    mrr = geom.minimum_rotated_rectangle
    if isinstance(mrr, Polygon):
        coords = list(mrr.exterior.coords)
        if len(coords) >= 5:
            vx0 = float(coords[1][0]) - float(coords[0][0])
            vy0 = float(coords[1][1]) - float(coords[0][1])
            vx1 = float(coords[2][0]) - float(coords[1][0])
            vy1 = float(coords[2][1]) - float(coords[1][1])
            len0 = math.hypot(vx0, vy0)
            len1 = math.hypot(vx1, vy1)
            if len0 >= len1:
                angle = math.degrees(math.atan2(vy0, vx0)) % 180.0
                return angle, len0, len1
            angle = math.degrees(math.atan2(vy1, vx1)) % 180.0
            return angle, len1, len0
    minx, miny, maxx, maxy = geom.bounds
    dx = max(0.1, maxx - minx)
    dy = max(0.1, maxy - miny)
    return (0.0 if dx >= dy else 90.0), max(dx, dy), min(dx, dy)


def _orientation_entropy(angles_deg: list[float]) -> float:
    """Normalized Shannon entropy in [0, 1] of principal bearings mod 180 deg (circular-variance guarded)."""
    n = len(angles_deg)
    if n < 2:
        return 0.0
    # Circular dispersion on doubled angles (axis periodicity 180 deg) avoids bin-boundary artifacts
    doubled = [math.radians(2.0 * a) for a in angles_deg]
    mean_cos = sum(math.cos(t) for t in doubled) / n
    mean_sin = sum(math.sin(t) for t in doubled) / n
    resultant = math.hypot(mean_cos, mean_sin)
    if 1.0 - resultant < 0.01:
        return 0.0

    bins: dict[int, int] = {}
    for a in angles_deg:
        b = int(((a + 7.5) % 180.0) // 15.0)
        bins[b] = bins.get(b, 0) + 1
    if len(bins) <= 1:
        return 0.0
    entropy = 0.0
    for cnt in bins.values():
        p = cnt / n
        entropy -= p * math.log(p)
    max_ent = math.log(min(12, n))
    return _clamp(entropy / max_ent, 0.0, 1.0) if max_ent > 1e-9 else 0.0


def _sample_points_along_line(line: LineString, spacing_m: float = 3.0) -> list[Point]:
    length = float(line.length)
    if length < 0.5:
        return []
    n_pts = max(2, min(80, int(math.ceil(length / spacing_m))))
    return [line.interpolate((i + 0.5) / n_pts, normalized=True) for i in range(n_pts)]


def _extract_corner_points(poly: Polygon, *, angle_thresh_deg: float = 35.0) -> list[Point]:
    """Extract salient exterior corners of a parcel polygon."""
    simp = poly.simplify(0.5, preserve_topology=True)
    if not isinstance(simp, Polygon) or simp.is_empty:
        simp = poly
    coords = list(simp.exterior.coords)[:-1]
    if len(coords) < 3:
        mrr = poly.minimum_rotated_rectangle
        if isinstance(mrr, Polygon):
            return [Point(c[0], c[1]) for c in list(mrr.exterior.coords)[:-1]]
        return []
    corners: list[Point] = []
    n = len(coords)
    for i in range(n):
        p_prev = coords[(i - 1) % n]
        p_curr = coords[i]
        p_next = coords[(i + 1) % n]
        v1x, v1y = p_curr[0] - p_prev[0], p_curr[1] - p_prev[1]
        v2x, v2y = p_next[0] - p_curr[0], p_next[1] - p_curr[1]
        l1, l2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
        if l1 < 1.0 or l2 < 1.0:
            continue
        dot = _clamp((v1x * v2x + v1y * v2y) / (l1 * l2), -1.0, 1.0)
        turn_deg = math.degrees(math.acos(dot))
        if turn_deg >= angle_thresh_deg:
            corners.append(Point(p_curr[0], p_curr[1]))
    if len(corners) < 3:
        mrr = poly.minimum_rotated_rectangle
        if isinstance(mrr, Polygon):
            return [Point(c[0], c[1]) for c in list(mrr.exterior.coords)[:-1]]
    return corners[:12]


def _group_metric_building_units(raw_units: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pair elevated tower volumes (S4 stacked podium+tower) onto their supporting ground podium."""
    ground: list[dict[str, Any]] = []
    elevated: list[dict[str, Any]] = []
    for u in raw_units:
        if u["base_height_m"] > 0.05:
            elevated.append(u)
        else:
            ground.append(dict(u))

    orphan_elevated: list[dict[str, Any]] = []
    for ev in elevated:
        attached = False
        ev_area = max(ev["geom"].area, 1e-6)
        for gr in ground:
            inter_area = gr["geom"].intersection(ev["geom"]).area
            if inter_area >= 0.45 * ev_area:
                gr["has_podium_tower"] = True
                gr["podium_height_m"] = (
                    gr["podium_height_m"] if gr["podium_height_m"] is not None else gr["height_m"]
                )
                gr["height_m"] = max(gr["height_m"], ev["height_m"])
                gr["tower_geom"] = ev["geom"]
                gr["stepback_m"] = max(
                    gr.get("stepback_m") or 0.0,
                    float(ev["geom"].boundary.distance(gr["geom"].boundary)),
                )
                attached = True
                break
        if not attached:
            orphan_elevated.append(dict(ev))

    return ground + orphan_elevated


def _evaluate_spatial_morphology_metric(
    *,
    units: list[dict[str, Any]],
    parcel_m: Polygon | MultiPolygon | None = None,
    roads_m: list[LineString] | None = None,
    btz_setback_m: float = 6.0,
    analysis_crs_str: str | None = None,
    emit_geom_fn=None,
) -> dict[str, Any]:
    """Pure-metric spatial morphology evaluation shared by critic API and Pareto inner loop."""
    grouped = _group_metric_building_units(units)
    n_bldgs = len(grouped)
    if n_bldgs == 0:
        return {
            "operator_rev": MORPHOLOGY_CRITIC_REV,
            "status": "insufficient_data",
            "reason_code": "MISSING_BUILDING_MASSING",
            "analysis_crs": analysis_crs_str,
            "building_count": 0,
            "morphology_score_0_100": None,
            "subscores": {
                "barracks_monotony_score": None,
                "corner_enclosure_score": None,
                "stepback_rhythm_score": None,
                "courtyard_aspect_score": None,
            },
            "metrics": {
                "orientation_entropy": None,
                "height_cv": None,
                "max_facade_length_m": None,
                "min_courtyard_aspect_ratio": None,
                "mean_height_m": None,
            },
            "findings": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "missing_inputs": ["buildings"],
            "disclaimer": LEGAL_DISCLAIMER,
        }

    if emit_geom_fn is None:
        emit_geom_fn = lambda g: mapping(g) if g is not None and not g.is_empty else None  # noqa: E731

    findings: list[dict[str, Any]] = []
    overlay_features: list[dict[str, Any]] = []

    heights = [float(u["height_m"]) for u in grouped]
    areas = [float(u["geom"].area) for u in grouped]
    mean_h = sum(heights) / n_bldgs
    std_h = math.sqrt(sum((h - mean_h) ** 2 for h in heights) / n_bldgs)
    height_cv = (std_h / mean_h) if mean_h > 1e-6 else 0.0

    mean_a = sum(areas) / n_bldgs
    std_a = math.sqrt(sum((a - mean_a) ** 2 for a in areas) / n_bldgs)
    area_cv = (std_a / mean_a) if mean_a > 1e-6 else 0.0

    angles: list[float] = []
    facade_lengths: list[float] = []
    for u in grouped:
        ang, _, _ = _footprint_orientation_and_dims(u["geom"])
        angles.append(ang)
        fl = _longest_continuous_facade_m(u["geom"])
        u["max_facade_m"] = fl
        facade_lengths.append(fl)

    orient_ent = _orientation_entropy(angles)
    max_facade_m = max(facade_lengths) if facade_lengths else 0.0

    # Centroid nearest-neighbor spacing CV
    spacing_cv = 0.0
    if n_bldgs >= 3:
        centroids = [u["geom"].centroid for u in grouped]
        nn_dists: list[float] = []
        for i in range(n_bldgs):
            d_min = min(
                float(centroids[i].distance(centroids[j]))
                for j in range(n_bldgs)
                if j != i
            )
            nn_dists.append(d_min)
        mean_nn = sum(nn_dists) / len(nn_dists)
        if mean_nn > 1e-6:
            std_nn = math.sqrt(sum((d - mean_nn) ** 2 for d in nn_dists) / len(nn_dists))
            spacing_cv = std_nn / mean_nn

    # ------------------------------------------------------------------
    # Subscore 1: Anti-Barracks Diversity (weight 0.30)
    # ------------------------------------------------------------------
    has_any_podium_tower = any(u.get("has_podium_tower") for u in grouped)
    has_hollow_courtyard = any(
        isinstance(u["geom"], Polygon) and bool(u["geom"].interiors)
        for u in grouped
    )
    barracks_triggered = (
        n_bldgs >= 4
        and height_cv < 0.05
        and orient_ent < 0.15
    )

    if barracks_triggered:
        barracks_score = min(
            25.0,
            5.0
            + 10.0 * min(1.0, area_cv / 0.25)
            + 10.0 * min(1.0, spacing_cv / 0.25),
        )
        all_ids = [u["building_id"] for u in grouped]
        findings.append({
            "code": "BARRACKS_MONOTONY_WARNING",
            "severity": "high",
            "message": (
                f"检测到 {n_bldgs} 栋高度与朝向高度趋同的行列兵营式布局"
                f"（height_cv={height_cv:.3f} < 0.05，orientation_entropy={orient_ent:.3f} < 0.15），"
                "建议引入高低错落、转角围合或裙房退台变化。"
            ),
            "target_refs": all_ids,
        })
        for u in grouped:
            gj = emit_geom_fn(u["geom"])
            if gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": gj,
                    "properties": {
                        "layer": "morphology_critic_flag",
                        "finding_code": "BARRACKS_MONOTONY_WARNING",
                        "severity": "high",
                        "building_id": u["building_id"],
                        "height_m": round(float(u["height_m"]), 2),
                    },
                })
    elif n_bldgs >= 2:
        orient_part = min(1.0, orient_ent / 0.45)
        height_part = min(1.0, height_cv / 0.22)
        if has_any_podium_tower and height_part < 0.75:
            height_part = max(height_part, 0.75)
        area_part = min(1.0, area_cv / 0.25)
        spacing_part = min(1.0, spacing_cv / 0.20) if n_bldgs >= 3 else 0.75
        barracks_score = 30.0 + 28.0 * orient_part + 24.0 * height_part + 10.0 * area_part + 8.0 * spacing_part
    else:
        if has_any_podium_tower:
            barracks_score = 80.0
        elif has_hollow_courtyard:
            barracks_score = 76.0
        else:
            barracks_score = 58.0
    barracks_score = round(_clamp(barracks_score, 0.0, 100.0), 2)

    # ------------------------------------------------------------------
    # Subscore 2: Street-Corner Framing & Active Enclosure (weight 0.25)
    # ------------------------------------------------------------------
    bldg_union = unary_union([u["geom"] for u in grouped])
    roads_list = roads_m or []

    parcel_polys: list[Polygon] = []
    if isinstance(parcel_m, Polygon):
        parcel_polys = [parcel_m]
    elif isinstance(parcel_m, MultiPolygon) and parcel_m.geoms:
        parcel_polys = [p for p in parcel_m.geoms if not p.is_empty and p.area > 1e-4]

    frontage_edges: list[LineString] = []
    corner_pts: list[Point] = []
    edge_band_m = btz_setback_m + 8.0
    corner_band_m = math.sqrt(2.0) * btz_setback_m + 8.5

    if parcel_polys:
        parcel_segs: list[LineString] = []
        all_corners: list[Point] = []
        for p_sub in parcel_polys:
            ext_coords = list(p_sub.exterior.coords)
            for i in range(len(ext_coords) - 1):
                seg = LineString([ext_coords[i], ext_coords[i + 1]])
                if seg.length >= 2.0:
                    parcel_segs.append(seg)
            all_corners.extend(_extract_corner_points(p_sub))
        if roads_list:
            road_union = unary_union(roads_list)
            road_facing = [s for s in parcel_segs if float(s.distance(road_union)) <= 25.0]
            frontage_edges = road_facing if road_facing else parcel_segs
            road_corners = [c for c in all_corners if float(c.distance(road_union)) <= 25.0]
            corner_pts = road_corners if road_corners else all_corners
        else:
            frontage_edges = parcel_segs
            corner_pts = all_corners
    elif roads_list:
        bldg_hull = bldg_union.convex_hull.buffer(btz_setback_m + 25.0)
        for rd in roads_list:
            clipped = rd.intersection(bldg_hull)
            if isinstance(clipped, LineString) and clipped.length >= 2.0:
                frontage_edges.append(clipped)
            elif isinstance(clipped, MultiLineString):
                frontage_edges.extend(s for s in clipped.geoms if s.length >= 2.0)
        edge_band_m = btz_setback_m + 14.0
        corner_band_m = math.sqrt(2.0) * btz_setback_m + 14.0
        # Road intersections as corners
        for i in range(len(roads_list)):
            for j in range(i + 1, len(roads_list)):
                inter = roads_list[i].intersection(roads_list[j])
                if isinstance(inter, Point) and not inter.is_empty:
                    corner_pts.append(inter)
        if not corner_pts:
            mrr = bldg_union.minimum_rotated_rectangle
            if isinstance(mrr, Polygon):
                corner_pts = [Point(c[0], c[1]) for c in list(mrr.exterior.coords)[:-1]]
    else:
        frame = bldg_union.minimum_rotated_rectangle.buffer(btz_setback_m, join_style=2)
        if isinstance(frame, Polygon):
            ext_coords = list(frame.exterior.coords)
            for i in range(len(ext_coords) - 1):
                seg = LineString([ext_coords[i], ext_coords[i + 1]])
                if seg.length >= 2.0:
                    frontage_edges.append(seg)
            corner_pts = _extract_corner_points(frame)

    sample_pts: list[Point] = []
    for seg in frontage_edges:
        sample_pts.extend(_sample_points_along_line(seg, spacing_m=3.0))

    if sample_pts:
        framed_cnt = sum(1 for pt in sample_pts if float(pt.distance(bldg_union)) <= edge_band_m)
        frontage_ratio = framed_cnt / len(sample_pts)
    else:
        frontage_ratio = 0.5

    if corner_pts:
        corner_hits = 0.0
        for cpt in corner_pts:
            d_c = float(cpt.distance(bldg_union))
            if d_c <= corner_band_m:
                corner_hits += 1.0
            elif d_c <= corner_band_m + 10.0:
                corner_hits += 0.45 * (1.0 - (d_c - corner_band_m) / 10.0)
        corner_ratio = corner_hits / len(corner_pts)
    else:
        corner_ratio = 0.5

    # Penalize oversized setback voids when all buildings sit very far back from frontage
    excess_penalty = 0.0
    if frontage_edges:
        frontage_union = unary_union(frontage_edges)
        min_front_dist = float(bldg_union.distance(frontage_union))
        if min_front_dist > edge_band_m + 4.0:
            excess_penalty = min(35.0, (min_front_dist - (edge_band_m + 4.0)) * 2.0)

    frontage_score = 100.0 * min(1.0, frontage_ratio / 0.60)
    corner_score = 100.0 * min(1.0, corner_ratio)
    corner_enclosure_score = round(
        _clamp(0.55 * frontage_score + 0.45 * corner_score - excess_penalty, 0.0, 100.0),
        2,
    )
    if corner_enclosure_score < 45.0:
        findings.append({
            "code": "WEAK_CORNER_ENCLOSURE",
            "severity": "medium",
            "message": (
                f"街角与沿街贴线围合偏弱（frontage_ratio={frontage_ratio:.2f}，"
                f"corner_ratio={corner_ratio:.2f}），建议在转角布置近人尺度裙房或强化沿街连续界面。"
            ),
            "target_refs": [u["building_id"] for u in grouped[:6]],
        })

    # ------------------------------------------------------------------
    # Subscore 3: Human-Scale Stepback & Facade Rhythm (weight 0.25)
    # ------------------------------------------------------------------
    podium_count = sum(1 for u in grouped if u.get("has_podium_tower"))
    low_human_count = sum(
        1 for u in grouped if float(u.get("podium_height_m") or u["height_m"]) <= 24.0
    )
    max_h = max(heights)

    if podium_count > 0:
        podium_share = podium_count / n_bldgs
        articulation_score = 88.0 + 12.0 * min(1.0, podium_share * 2.0)
    elif height_cv >= 0.15 and low_human_count > 0:
        articulation_score = 80.0 + min(18.0, height_cv * 45.0)
    elif height_cv >= 0.08:
        articulation_score = 68.0 + min(14.0, height_cv * 60.0)
    elif n_bldgs >= 4 and height_cv < 0.05:
        # Uniform height across >=4 slabs: zero vertical rhythm
        articulation_score = 20.0
    elif max_h <= 18.0:
        articulation_score = 64.0
    else:
        articulation_score = 35.0

    mega_wall_ids: list[str] = []
    if max_facade_m <= 45.0:
        facade_score = 100.0
    elif max_facade_m <= 60.0:
        facade_score = 100.0 - (max_facade_m - 45.0) / 15.0 * 20.0
    else:
        facade_score = max(10.0, 68.0 - (max_facade_m - 60.0) * 1.4)
        mega_wall_ids = [u["building_id"] for u in grouped if u["max_facade_m"] > 60.0]
        sev = "high" if max_facade_m > 80.0 else "medium"
        findings.append({
            "code": "MEGA_FACADE_WALL_WARNING",
            "severity": sev,
            "message": (
                f"存在超长连续建筑立面 {max_facade_m:.1f}m（> 60m 阈值），"
                "易形成板楼屏风效应，建议分段脱开或增加立面进退韵律。"
            ),
            "target_refs": mega_wall_ids,
        })
        for u in grouped:
            if u["max_facade_m"] > 60.0:
                gj = emit_geom_fn(u["geom"])
                if gj is not None:
                    overlay_features.append({
                        "type": "Feature",
                        "geometry": gj,
                        "properties": {
                            "layer": "morphology_critic_flag",
                            "finding_code": "MEGA_FACADE_WALL_WARNING",
                            "severity": sev,
                            "building_id": u["building_id"],
                            "max_facade_length_m": round(float(u["max_facade_m"]), 2),
                        },
                    })

    if roads_list:
        road_union = unary_union(roads_list)
        canyon_ratios: list[float] = []
        for u in grouped:
            d_rd = float(u["geom"].distance(road_union))
            if d_rd <= 35.0:
                street_h = float(u.get("podium_height_m") or u["height_m"])
                # Approximate street canyon width D = 2 * distance to road centerline
                d_canyon = max(4.0, 2.0 * d_rd)
                canyon_ratios.append(d_canyon / max(street_h, 1.0))
        if canyon_ratios:
            mean_dh = sum(canyon_ratios) / len(canyon_ratios)
            if 0.8 <= mean_dh <= 2.8:
                canyon_score = 95.0
            elif mean_dh < 0.8:
                canyon_score = max(25.0, 95.0 * (mean_dh / 0.8))
            else:
                canyon_score = max(65.0, 95.0 - (mean_dh - 2.8) * 6.0)
            stepback_rhythm_score = 0.45 * articulation_score + 0.35 * facade_score + 0.20 * canyon_score
        else:
            stepback_rhythm_score = 0.60 * articulation_score + 0.40 * facade_score
    else:
        stepback_rhythm_score = 0.60 * articulation_score + 0.40 * facade_score
    stepback_rhythm_score = round(_clamp(stepback_rhythm_score, 0.0, 100.0), 2)

    # ------------------------------------------------------------------
    # Subscore 4: Courtyard Lightwell Quality (weight 0.20)
    # ------------------------------------------------------------------
    aspect_candidates: list[tuple[float, str, list[str], BaseGeometry]] = []

    # (a) Interior courtyard holes inside hollow polygons
    for u in grouped:
        polys = [u["geom"]] if isinstance(u["geom"], Polygon) else list(u["geom"].geoms)
        for p in polys:
            for hole_ring in p.interiors:
                hole_poly = Polygon(hole_ring)
                if hole_poly.is_empty or hole_poly.area < 4.0:
                    continue
                _, _, hole_short = _footprint_orientation_and_dims(hole_poly)
                aspect = hole_short / max(float(u["height_m"]), 1.0)
                aspect_candidates.append((aspect, "interior_hole", [u["building_id"]], hole_poly))

    # (b) Inter-building clear gaps between distinct non-overlapping ground buildings
    if n_bldgs >= 2:
        for i in range(n_bldgs):
            gi = grouped[i]["geom"]
            hi = float(grouped[i]["height_m"])
            nearest_j: int | None = None
            nearest_dist = math.inf
            for j in range(n_bldgs):
                if i == j:
                    continue
                gj = grouped[j]["geom"]
                if gi.intersection(gj).area > 1e-2:
                    continue
                d_ij = float(gi.distance(gj))
                if d_ij < 0.05:
                    # Abutting L-corner wings touching at edge/vertex
                    continue
                if d_ij < nearest_dist:
                    nearest_dist = d_ij
                    nearest_j = j
                if j > i and d_ij <= max(45.0, 2.0 * max(hi, float(grouped[j]["height_m"]))):
                    local_h = 0.5 * (hi + float(grouped[j]["height_m"]))
                    aspect = d_ij / max(local_h, 1.0)
                    p_a, p_b = nearest_points(gi, gj)
                    gap_geom = LineString([(p_a.x, p_a.y), (p_b.x, p_b.y)]).buffer(1.0)
                    aspect_candidates.append(
                        (aspect, "inter_building_gap", [grouped[i]["building_id"], grouped[j]["building_id"]], gap_geom)
                    )
            if nearest_j is not None and nearest_j > i and nearest_dist > max(45.0, 2.0 * max(hi, float(grouped[nearest_j]["height_m"]))):
                local_h = 0.5 * (hi + float(grouped[nearest_j]["height_m"]))
                aspect = nearest_dist / max(local_h, 1.0)
                p_a, p_b = nearest_points(gi, grouped[nearest_j]["geom"])
                gap_geom = LineString([(p_a.x, p_a.y), (p_b.x, p_b.y)]).buffer(1.0)
                aspect_candidates.append(
                    (aspect, "inter_building_gap", [grouped[i]["building_id"], grouped[nearest_j]["building_id"]], gap_geom)
                )

    min_aspect: float | None = None
    if aspect_candidates:
        min_aspect = min(c[0] for c in aspect_candidates)
        dark_wells = [c for c in aspect_candidates if c[0] < 0.50]
        if dark_wells:
            target_refs: list[str] = []
            for asp, kind, refs, g_void in dark_wells:
                for r in refs:
                    if r not in target_refs:
                        target_refs.append(r)
                gj = emit_geom_fn(g_void)
                if gj is not None:
                    overlay_features.append({
                        "type": "Feature",
                        "geometry": gj,
                        "properties": {
                            "layer": "morphology_critic_flag",
                            "finding_code": "DARK_LIGHTWELL_RISK",
                            "severity": "high",
                            "void_kind": kind,
                            "aspect_ratio": round(asp, 3),
                            "target_refs": refs,
                        },
                    })
            findings.append({
                "code": "DARK_LIGHTWELL_RISK",
                "severity": "high",
                "message": (
                    f"检测到 {len(dark_wells)} 处深天井/过窄院落高宽比风险"
                    f"（最小 width/mean_h={min_aspect:.3f} < 0.50），采光通风条件恶劣。"
                ),
                "target_refs": target_refs,
            })

        if min_aspect < 0.50:
            courtyard_score = max(5.0, min(42.0, (min_aspect / 0.50) * 42.0))
        elif min_aspect < 1.0:
            courtyard_score = 65.0 + ((min_aspect - 0.50) / 0.50) * 25.0
        elif min_aspect <= 2.5:
            courtyard_score = 90.0 + min(10.0, ((min_aspect - 1.0) / 0.5) * 10.0)
        else:
            courtyard_score = max(78.0, 100.0 - (min_aspect - 2.5) * 4.0)
    elif parcel_polys:
        tot_parcel_area = sum(float(p.area) for p in parcel_polys)
        tot_parcel_perim = sum(float(p.exterior.length) for p in parcel_polys)
        open_area = max(0.0, tot_parcel_area - float(bldg_union.area))
        eff_yard_w = open_area / max(tot_parcel_perim, 1.0) * 2.0
        min_aspect = eff_yard_w / max(mean_h, 1.0)
        if min_aspect < 0.50:
            courtyard_score = max(35.0, min(62.0, 35.0 + (min_aspect / 0.50) * 27.0))
        else:
            courtyard_score = min(92.0, 72.0 + min(20.0, (min_aspect - 0.50) * 15.0))
    else:
        courtyard_score = 75.0
    courtyard_score = round(_clamp(courtyard_score, 0.0, 100.0), 2)

    # Weighted overall score (0.30 / 0.25 / 0.25 / 0.20)
    weighted_score = (
        0.30 * barracks_score
        + 0.25 * corner_enclosure_score
        + 0.25 * stepback_rhythm_score
        + 0.20 * courtyard_score
    )
    if barracks_triggered:
        # Severe barracks monotony cannot pass as good urban morphology (< 60)
        weighted_score = min(weighted_score, 55.0)
    morphology_score = round(_clamp(weighted_score, 0.0, 100.0), 2)

    high_findings = [f for f in findings if f["severity"] == "high"]
    if high_findings or morphology_score < 60.0:
        status = "warning"
        reason_code = high_findings[0]["code"] if high_findings else "LOW_MORPHOLOGY_SCORE"
    else:
        status = "ok"
        reason_code = "OK"

    return {
        "operator_rev": MORPHOLOGY_CRITIC_REV,
        "status": status,
        "reason_code": reason_code,
        "analysis_crs": analysis_crs_str,
        "building_count": n_bldgs,
        "morphology_score_0_100": morphology_score,
        "subscores": {
            "barracks_monotony_score": barracks_score,
            "corner_enclosure_score": corner_enclosure_score,
            "stepback_rhythm_score": stepback_rhythm_score,
            "courtyard_aspect_score": courtyard_score,
        },
        "metrics": {
            "orientation_entropy": round(orient_ent, 4),
            "height_cv": round(height_cv, 4),
            "max_facade_length_m": round(max_facade_m, 2),
            "min_courtyard_aspect_ratio": round(min_aspect, 4) if min_aspect is not None else None,
            "mean_height_m": round(mean_h, 2),
        },
        "findings": findings,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "missing_inputs": [],
        "disclaimer": LEGAL_DISCLAIMER,
    }


def _parse_building_inputs_for_critic(
    buildings: Any,
    parcel_boundary: dict[str, Any] | None,
    abutting_roads: Any,
) -> tuple[str, list[dict[str, Any]], Any, Any, str | None]:
    """Normalize plain list / FeatureCollection / S4 variant / UrbanDesignSceneIR into uniform records.

    Returns `(mode, parsed_records, effective_parcel, effective_roads, scene_ref_crs)` where
    `mode` is `"local_metric"` for SceneIR local-meter records or `"geographic"` for GeoJSON records.
    """
    if hasattr(buildings, "data") and isinstance(getattr(buildings, "data"), dict):
        buildings = buildings.data

    if buildings is None:
        return "geographic", [], parcel_boundary, abutting_roads, None
    if not isinstance(buildings, (list, tuple, dict)):
        raise ValueError("buildings 必须为列表、GeoJSON FeatureCollection、S4 方案字典或 SceneIR 字典。")

    raw_items: list[dict[str, Any]] = []
    eff_parcel = parcel_boundary
    eff_roads = abutting_roads
    scene_ref_crs: str | None = None

    if isinstance(buildings, dict):
        if buildings.get("type") == "FeatureCollection":
            raw_items = [f for f in (buildings.get("features") or []) if isinstance(f, dict)]
        elif "features" in buildings and isinstance(buildings["features"], dict):
            # S4 variant dict (`variant["features"]`)
            fc = buildings["features"]
            raw_items = [f for f in (fc.get("features") or []) if isinstance(f, dict)]
            if eff_parcel is None and isinstance(buildings.get("parcel_geometry"), dict):
                eff_parcel = buildings["parcel_geometry"]
        elif "buildings" in buildings and isinstance(buildings["buildings"], list):
            # UrbanDesignSceneIR or Pareto candidate dict
            raw_items = [b for b in buildings["buildings"] if isinstance(b, dict)]
            meta = buildings.get("metadata") if isinstance(buildings.get("metadata"), dict) else {}
            ref_sys = meta.get("referenceSystem")
            if isinstance(ref_sys, str) and ref_sys.strip():
                scene_ref_crs = ref_sys.strip()
            if eff_parcel is None:
                parcels = buildings.get("parcels")
                sb = buildings.get("site_boundary")
                if isinstance(parcels, list) and parcels and isinstance(parcels[0], dict):
                    eff_parcel = parcels[0]
                elif isinstance(sb, dict) and sb.get("rings_local_m"):
                    eff_parcel = sb
            if eff_roads is None and isinstance(buildings.get("roads"), list) and buildings["roads"]:
                eff_roads = buildings["roads"]
        elif buildings.get("type") == "Feature" or "geometry" in buildings or "footprint_local_m" in buildings:
            raw_items = [buildings]
        else:
            raw_items = []
    else:
        raw_items = [b for b in buildings if isinstance(b, dict)]

    # Detect local-metric SceneIR mode vs GeoJSON mode
    has_local = (
        any("footprint_local_m" in item for item in raw_items)
        or (isinstance(eff_parcel, dict) and ("footprint_local_m" in eff_parcel or "rings_local_m" in eff_parcel))
        or (isinstance(eff_roads, list) and any(isinstance(r, dict) and "centerline_local_m" in r for r in eff_roads))
    )
    mode = "local_metric" if has_local else "geographic"

    parsed: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_items):
        kind = str(_prop_get(item, "kind") or "").strip().lower()
        layer = str(_prop_get(item, "layer") or "").strip().lower()
        if kind in _NON_BUILDING_KINDS or layer in _NON_BUILDING_LAYERS:
            continue

        bid = str(
            _prop_get(item, "building_id", "feature_ref", "id") or f"bldg_{idx + 1}"
        ).strip()
        prefix = f"buildings[{idx}]"

        raw_h = _prop_get_validated_float(
            item, ("total_height_m", "height_m", "height"), prefix, min_val=0.0, max_val=1000.0
        )
        floors = _prop_get_validated_float(
            item, ("total_floors", "top_floors", "floors"), prefix, min_val=0.0, max_val=300.0
        )
        fl_h_opt = _prop_get_validated_float(
            item, ("floor_height_m",), prefix, exclusive_min=0.0, max_val=20.0
        )
        fl_h = fl_h_opt if fl_h_opt is not None else 3.2
        if raw_h is None or raw_h <= 0.0:
            if floors is not None and floors > 0.0:
                raw_h = floors * fl_h
            else:
                raw_h = 12.0  # geometric fallback when height attribute omitted on a valid footprint

        base_h_opt = _prop_get_validated_float(
            item, ("base_height_m",), prefix, min_val=0.0, max_val=1000.0
        )
        base_h = base_h_opt if base_h_opt is not None else 0.0
        podium_h = _prop_get_validated_float(
            item, ("podium_height_m",), prefix, min_val=0.0, max_val=1000.0
        )
        podium_fl = _prop_get_validated_float(
            item, ("podium_floors",), prefix, min_val=0.0, max_val=300.0
        )
        tower_fl = _prop_get_validated_float(
            item, ("tower_floors",), prefix, min_val=0.0, max_val=300.0
        )
        stepback_opt = _prop_get_validated_float(
            item, ("stepback_m",), prefix, min_val=0.0, max_val=200.0
        )
        stepback_m = stepback_opt if stepback_opt is not None else 0.0

        tower_geom_raw = _prop_get(item, "tower_geometry")
        if tower_geom_raw is not None:
            _validate_raw_geojson_coords(tower_geom_raw, f"{prefix}.tower_geometry")
        tower_local_raw = _prop_get(item, "tower_footprint_local_m")
        if tower_local_raw is not None:
            _check_raw_coords(tower_local_raw, f"{prefix}.tower_footprint_local_m")

        has_podium_tower = bool(
            (podium_h is not None and 0.0 < podium_h < raw_h - 0.5)
            or (podium_fl is not None and podium_fl > 0 and tower_fl is not None and tower_fl > 0)
            or tower_geom_raw is not None
            or tower_local_raw is not None
        )

        if mode == "local_metric":
            if item.get("footprint_local_m") is None:
                continue
            poly = _ring_to_polygon(
                item.get("footprint_local_m"),
                item.get("holes_local_m"),
                name=f"{prefix}.footprint_local_m",
            )
            if poly is None:
                continue
            parsed.append({
                "building_id": bid,
                "geom": poly,
                "height_m": float(raw_h),
                "base_height_m": max(0.0, float(base_h)),
                "podium_height_m": float(podium_h) if (podium_h is not None and 0.0 < podium_h < raw_h) else None,
                "has_podium_tower": has_podium_tower,
                "stepback_m": max(0.0, float(stepback_m)),
            })
        else:
            if "geometry" in item:
                geom_raw = item["geometry"]
                if geom_raw is None:
                    continue
            elif "coordinates" in item or item.get("type") in (
                "Polygon",
                "MultiPolygon",
                "Feature",
                "FeatureCollection",
            ):
                geom_raw = item
            else:
                continue
            if not isinstance(geom_raw, dict):
                raise ValueError(f"{prefix}.geometry 必须为 GeoJSON 字典。")
            _validate_raw_geojson_coords(geom_raw, f"{prefix}.geometry")
            geoms = extract_geometries(geom_raw, allowed_kinds=("Polygon", "MultiPolygon"))
            if not geoms:
                raise ValueError(f"{prefix}.geometry 缺少有效多边形几何。")
            g = _ensure_valid_poly(unary_union(geoms) if len(geoms) > 1 else geoms[0])
            if g is None:
                raise ValueError(f"{prefix}.geometry 面积为零或无效。")
            parsed.append({
                "building_id": bid,
                "wgs_geom": g,
                "height_m": float(raw_h),
                "base_height_m": max(0.0, float(base_h)),
                "podium_height_m": float(podium_h) if (podium_h is not None and 0.0 < podium_h < raw_h) else None,
                "has_podium_tower": has_podium_tower,
                "stepback_m": max(0.0, float(stepback_m)),
            })

    return mode, parsed, eff_parcel, eff_roads, scene_ref_crs


def evaluate_spatial_morphology_critic(
    *,
    buildings: list[dict[str, Any]] | dict[str, Any],
    parcel_boundary: dict[str, Any] | None = None,
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None,
    btz_setback_m: float = 6.0,
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Independent deterministic geometric Spatial Morphology Critic (0 API cost).

    Evaluates 4 subscores in a unified local metric CRS:
    - `barracks_monotony_score` (0.30)
    - `corner_enclosure_score` (0.25)
    - `stepback_rhythm_score` (0.25)
    - `courtyard_aspect_score` (0.20)
    """
    btz = _parse_finite_float(btz_setback_m, "btz_setback_m", min_val=0.0, max_val=100.0)
    norm_crs = _normalize_analysis_crs(analysis_crs)
    if not isinstance(crs, str) or not crs.strip():
        raise ValueError("crs 必须为有效坐标系字符串。")

    mode, parsed, eff_parcel, eff_roads, scene_ref_crs = _parse_building_inputs_for_critic(
        buildings, parcel_boundary, abutting_roads
    )
    if not parsed:
        # Still validate caller-supplied parcel_boundary / abutting_roads so NaN/Inf/bool never silently pass
        if eff_parcel is not None:
            if mode == "local_metric":
                if isinstance(eff_parcel, dict):
                    if "footprint_local_m" in eff_parcel:
                        _ring_to_polygon(
                            eff_parcel.get("footprint_local_m"),
                            eff_parcel.get("holes_local_m"),
                            name="parcel_boundary.footprint_local_m",
                        )
                    elif "rings_local_m" in eff_parcel and eff_parcel["rings_local_m"]:
                        rings = eff_parcel["rings_local_m"]
                        _ring_to_polygon(
                            rings[0],
                            rings[1:] or None,
                            name="parcel_boundary.rings_local_m",
                        )
                    else:
                        _validate_raw_geojson_coords(eff_parcel, "parcel_boundary")
                        extract_geometries(eff_parcel, allowed_kinds=("Polygon", "MultiPolygon"))
                else:
                    raise ValueError("INVALID_PARCEL_BOUNDARY")
            else:
                _validate_raw_geojson_coords(eff_parcel, "parcel_boundary")
                extract_geometries(eff_parcel, allowed_kinds=("Polygon", "MultiPolygon"))
        if eff_roads is not None:
            _extract_road_lines(eff_roads)
        return _evaluate_spatial_morphology_metric(
            units=[],
            parcel_m=None,
            roads_m=None,
            btz_setback_m=btz,
            analysis_crs_str=None,
        )

    if mode == "local_metric":
        parcel_m: Polygon | MultiPolygon | None = None
        if isinstance(eff_parcel, dict):
            if "footprint_local_m" in eff_parcel:
                parcel_m = _ring_to_polygon(
                    eff_parcel.get("footprint_local_m"),
                    eff_parcel.get("holes_local_m"),
                    name="parcel_boundary.footprint_local_m",
                )
            elif "rings_local_m" in eff_parcel and eff_parcel["rings_local_m"]:
                rings = eff_parcel["rings_local_m"]
                parcel_m = _ring_to_polygon(
                    rings[0],
                    rings[1:] or None,
                    name="parcel_boundary.rings_local_m",
                )
        roads_m = _extract_road_lines(eff_roads)
        return _evaluate_spatial_morphology_metric(
            units=parsed,
            parcel_m=parcel_m,
            roads_m=roads_m,
            btz_setback_m=btz,
            analysis_crs_str=scene_ref_crs or "LOCAL_METRIC",
            emit_geom_fn=lambda g: mapping(g) if g is not None and not g.is_empty else None,
        )

    # Geographic / GeoJSON CRS mode -> project onto ONE unified metric plane
    parcel_wgs: Polygon | MultiPolygon | None = None
    if eff_parcel is not None:
        _validate_raw_geojson_coords(eff_parcel, "parcel_boundary")
        p_geoms = extract_geometries(eff_parcel, allowed_kinds=("Polygon", "MultiPolygon"))
        if not p_geoms:
            raise ValueError("INVALID_PARCEL_BOUNDARY")
        parcel_wgs = _ensure_valid_poly(unary_union(p_geoms) if len(p_geoms) > 1 else p_geoms[0])
        if parcel_wgs is None:
            raise ValueError("INVALID_PARCEL_BOUNDARY")
    roads_wgs = _extract_road_lines(eff_roads)

    geom_pool: list[BaseGeometry] = [u["wgs_geom"] for u in parsed]
    if parcel_wgs is not None:
        geom_pool.append(parcel_wgs)
    geom_pool.extend(roads_wgs)

    plane = build_analysis_plane(geom_pool, crs=crs.strip(), analysis_crs=norm_crs)
    metric_units: list[dict[str, Any]] = []
    for u in parsed:
        pg = _ensure_valid_poly(plane.project(u["wgs_geom"]))
        if pg is None:
            continue
        metric_units.append({
            "building_id": u["building_id"],
            "geom": pg,
            "height_m": u["height_m"],
            "base_height_m": u["base_height_m"],
            "podium_height_m": u["podium_height_m"],
            "has_podium_tower": u["has_podium_tower"],
            "stepback_m": u["stepback_m"],
        })

    parcel_proj = _ensure_valid_poly(plane.project(parcel_wgs)) if parcel_wgs is not None else None
    roads_proj: list[LineString] = []
    for rd in roads_wgs:
        pr = plane.project(rd)
        if isinstance(pr, LineString) and pr.length > 0.1:
            roads_proj.append(pr)
        elif isinstance(pr, MultiLineString):
            roads_proj.extend(s for s in pr.geoms if s.length > 0.1)

    return _evaluate_spatial_morphology_metric(
        units=metric_units,
        parcel_m=parcel_proj,
        roads_m=roads_proj,
        btz_setback_m=btz,
        analysis_crs_str=plane.dst.to_string(),
        emit_geom_fn=lambda g: safe_geojson_output(plane, g),
    )


# ---------------------------------------------------------------------------
# 2. 5-Objective Constrained Pareto Massing Frontier Optimizer
# ---------------------------------------------------------------------------
def _load_active_human_locks_ro(folder: Path | str | None, project_id: str | None) -> list[dict[str, Any]]:
    """Read confirmed active `human_design_locks` strictly read-only if the table exists."""
    if not isinstance(folder, (str, Path)) or not project_id:
        return []
    try:
        clean_pid = _check_ref(project_id, "INVALID_PROJECT_ID")
    except StoreError:
        return []
    folder_path = Path(folder)
    if not folder_path.is_dir():
        return []
    with _DB_LOCK:
        path = _db_path(folder_path)
        if not path.exists():
            return []
        try:
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "human_design_locks"):
                    return []
                rows = db.execute(
                    """
                    SELECT lock_id, lock_kind, target_ref, geometry_json, params_json, active
                    FROM human_design_locks
                    WHERE project_id = ? AND COALESCE(active, TRUE) = TRUE
                    ORDER BY created_at ASC, lock_id ASC
                    """,
                    [clean_pid],
                ).fetchall()
        except Exception:
            return []
    out: list[dict[str, Any]] = []
    for r in rows:
        geom_obj = _safe_json_dict(r[3])
        params_obj = _safe_json_dict(r[4])
        out.append({
            "lock_id": str(r[0]),
            "lock_kind": str(r[1]),
            "target_ref": str(r[2]) if r[2] is not None else "",
            "geometry": geom_obj if geom_obj else None,
            "params": params_obj,
            "active": bool(r[5]),
        })
    return out


def _synthesize_pareto_volumes_for_zone(
    parcel_poly_ref: Polygon,
    main_zone: Polygon,
    buildable_m: BaseGeometry,
    params: dict[str, Any],
    conditions: dict[str, Any],
    *,
    target_zone_fp_m2: float,
) -> list[dict[str, Any]]:
    """Synthesize articulated, fire-code-aware 3D massing volumes strictly inside a single `main_zone`."""
    layout = params["layout_type"]
    orient_deg = float(params["orientation_deg"])
    podium_fl = int(params["podium_floors"])
    main_fl = int(params["main_floors"])
    high_fl = int(params["stepped_high_floors"])
    fl_h = float(params["floor_height_m"])

    max_h = high_fl * fl_h
    main_h = main_fl * fl_h
    sep_req = 13.5 if max_h > HIGH_RISE_THRESHOLD_M else (9.5 if main_h > HIGH_RISE_THRESHOLD_M else 6.5)

    cx, cy = main_zone.centroid.x, main_zone.centroid.y
    rot_zone = affinity.rotate(main_zone, -orient_deg, origin=(cx, cy)) if orient_deg else main_zone
    minx, miny, maxx, maxy = rot_zone.bounds
    span_x = max(maxx - minx, 1.0)
    span_y = max(maxy - miny, 1.0)

    raw_vols: list[tuple[Polygon, str, int, int]] = []  # (poly_m, tier, base_fl, top_fl)

    if layout == "courtyard" and span_x >= 46.0 and span_y >= 46.0:
        # Align courtyard wings to buildable zone principal axis so wings frame corners without oblique corner clipping
        z_ang, _, _ = _footprint_orientation_and_dims(main_zone)
        eff_orient = z_ang if abs(((orient_deg - z_ang + 90.0) % 180.0) - 90.0) > 12.0 else orient_deg
        c_zone = affinity.rotate(main_zone, -eff_orient, origin=(cx, cy)) if eff_orient else main_zone
        cminx, cminy, cmaxx, cmaxy = c_zone.bounds
        cspan_x = max(cmaxx - cminx, 1.0)
        cspan_y = max(cmaxy - cminy, 1.0)

        depth = max(10.0, min(16.0, min(cspan_x, cspan_y) * 0.22))
        gap = max(sep_req, 8.0)
        south_len = min(48.0, max(16.0, cspan_x * 0.46))
        north_len = min(48.0, max(16.0, cspan_x * 0.50))
        west_len = min(48.0, max(16.0, cspan_y - depth - gap))
        east_len = min(48.0, max(16.0, cspan_y - depth - gap))

        wings = [
            # SW / South wing (lower human-scale for solar penetration)
            (box(cminx, cminy, cminx + south_len, cminy + depth), "courtyard_wing", 0, max(1, min(main_fl, max(2, main_fl - 1)))),
            # NW / West wing
            (box(cminx, cminy + depth + gap, cminx + depth, min(cmaxy, cminy + depth + gap + west_len)), "courtyard_wing", 0, main_fl),
            # NE / North wing (taller stepped anchor)
            (box(cmaxx - north_len, cmaxy - depth, cmaxx, cmaxy), "courtyard_wing", 0, high_fl),
            # SE / East wing
            (box(cmaxx - depth, cminy, cmaxx, min(cmaxy - depth - gap, cminy + east_len)), "courtyard_wing", 0, max(1, (main_fl + high_fl) // 2)),
        ]
        for w_box, tier, bfl, tfl in wings:
            if w_box.area < 40.0:
                continue
            clipped = w_box.intersection(c_zone)
            if eff_orient:
                clipped = affinity.rotate(clipped, eff_orient, origin=(cx, cy))
            clipped = clipped.intersection(main_zone)
            c_polys = _extract_polygons(clipped)
            if c_polys:
                raw_vols.append((max(c_polys, key=lambda p: p.area), tier, bfl, tfl))
    elif layout == "podium_tower":
        # Articulated podium + edge-aligned recessed tower (ensures <= 3.5m protrusion for GB 50016 §7.2 rescue pad)
        podium_poly = _scale_polygon_to_area(main_zone, target_zone_fp_m2).intersection(main_zone)
        p_parts = _extract_polygons(podium_poly)
        if p_parts:
            p0 = max(p_parts, key=lambda p: p.area)
            # Keep podium continuous facade reasonable (<= 56m)
            pmrr = p0.minimum_rotated_rectangle
            if isinstance(pmrr, Polygon):
                _, p_long, _ = _footprint_orientation_and_dims(p0)
                if p_long > 56.0:
                    p0 = _scale_polygon_to_area(p0, p0.area * (54.0 / p_long) ** 2).intersection(main_zone)
                    p_parts2 = _extract_polygons(p0)
                    p0 = max(p_parts2, key=lambda p: p.area) if p_parts2 else p0
            if isinstance(p0, Polygon) and p0.area >= 36.0:
                eff_pod_fl = max(1, min(podium_fl if podium_fl > 0 else 2, max(1, high_fl - 1)))
                raw_vols.append((p0, "podium", 0, eff_pod_fl))
                # Place recessed tower aligned within <= 2.5m of one long edge of podium for rescue access
                p_ang, _, _ = _footprint_orientation_and_dims(p0)
                pcx, pcy = p0.centroid.x, p0.centroid.y
                p_rot = affinity.rotate(p0, -p_ang, origin=(pcx, pcy)) if p_ang else p0
                px0, py0, px1, py1 = p_rot.bounds
                pw, ph = max(px1 - px0, 1.0), max(py1 - py0, 1.0)
                tw = max(10.0, min(pw * 0.65, 34.0))
                th = max(10.0, min(ph * 0.65, 22.0))
                tx0 = px0 + (pw - tw) * 0.5
                ty0 = py0 + min(2.0, max(0.5, (ph - th) * 0.15))
                t_rot = box(tx0, ty0, tx0 + tw, ty0 + th).intersection(p_rot)
                t_poly = affinity.rotate(t_rot, p_ang, origin=(pcx, pcy)) if p_ang else t_rot
                t_poly = t_poly.intersection(p0)
                t_parts = _extract_polygons(t_poly)
                if t_parts:
                    t0 = max(t_parts, key=lambda p: p.area)
                    top_fl = max(eff_pod_fl + 1, high_fl)
                    raw_vols.append((t0, "tower", eff_pod_fl, top_fl))
    elif layout == "point_towers":
        side = max(12.0, min(22.0, math.sqrt(max(target_zone_fp_m2, 144.0) / 3.0)))
        gap = max(sep_req + 0.5, side * 0.65)
        nx = max(1, min(3, int((span_x + gap) // (side + gap)) or 1))
        ny = max(1, min(3, int((span_y + gap) // (side + gap)) or 1))
        xs = [minx + (i + 0.5) * span_x / nx for i in range(nx)]
        ys = [miny + (j + 0.5) * span_y / ny for j in range(ny)]
        for j, py in enumerate(ys):
            for i, px in enumerate(xs):
                w_var = side * (1.08 if (i + j) % 2 == 0 else 0.90)
                h_var = side * (0.90 if (i + j) % 2 == 0 else 1.08)
                t_box = box(px - w_var / 2.0, py - h_var / 2.0, px + w_var / 2.0, py + h_var / 2.0)
                clipped = t_box.intersection(rot_zone)
                if orient_deg:
                    clipped = affinity.rotate(clipped, orient_deg, origin=(cx, cy))
                clipped = clipped.intersection(main_zone)
                c_polys = _extract_polygons(clipped)
                if c_polys:
                    fl = high_fl if (j == ny - 1 and high_fl > main_fl) else (
                        max(1, main_fl - 1) if (j == 0 and ny > 1 and main_fl > 2) else main_fl
                    )
                    raw_vols.append((max(c_polys, key=lambda p: p.area), "point_tower", 0, fl))
    elif layout == "row_bars":
        bar_depth = max(10.0, min(15.0, span_y * 0.24))
        spacing = max(sep_req + 0.8, bar_depth * 1.15, main_h * 0.85)
        n_bars = max(1, min(3, int((span_y + spacing) // (bar_depth + spacing)) or 1))
        total_span_needed = n_bars * bar_depth + (n_bars - 1) * spacing
        y_start = miny + max(0.0, (span_y - total_span_needed) * 0.5)
        for i in range(n_bars):
            y0 = y_start + i * (bar_depth + spacing)
            y1 = min(maxy, y0 + bar_depth)
            if y1 - y0 < 8.0:
                continue
            if span_x > 54.0:
                breezeway = max(sep_req + 0.5, 10.0)
                half_x = (span_x - breezeway) * 0.5
                x_ranges = [(minx, minx + half_x), (maxx - half_x, maxx)]
            else:
                x_ranges = [(minx, maxx)]
            fl = high_fl if (i == n_bars - 1 and high_fl > main_fl) else (
                max(1, main_fl - 1) if (i == 0 and n_bars > 1 and main_fl > 2) else main_fl
            )
            for rx0, rx1 in x_ranges:
                slab = box(rx0, y0, rx1, y1).intersection(rot_zone)
                if orient_deg:
                    slab = affinity.rotate(slab, orient_deg, origin=(cx, cy))
                slab = slab.intersection(main_zone)
                c_polys = _extract_polygons(slab)
                if c_polys:
                    raw_vols.append((max(c_polys, key=lambda p: p.area), "bar", 0, fl))

    ground_vols_check = [v for v in raw_vols if v[2] == 0]
    ground_area_check = sum(v[0].area for v in ground_vols_check)
    if not raw_vols or ground_area_check < max(48.0, 0.30 * target_zone_fp_m2):
        fallback = _synthesize_volumes_metric(parcel_poly_ref, main_zone, params, conditions)
        if fallback and sum(v["footprint_m2"] for v in fallback if v["base_floors"] == 0) > ground_area_check:
            return fallback
        if not raw_vols:
            return fallback

    # Cap total new ground footprint to target_zone_fp_m2 while preserving buildable_m containment
    ground_vols = [v for v in raw_vols if v[2] == 0]
    ground_area = sum(v[0].area for v in ground_vols)
    if ground_area > target_zone_fp_m2 * 1.02 and ground_area > 1e-3:
        ratio = target_zone_fp_m2 / ground_area
        adjusted: list[tuple[Polygon, str, int, int]] = []
        for poly, tier, bfl, tfl in raw_vols:
            scaled = _scale_polygon_to_area(poly, poly.area * ratio).intersection(main_zone)
            sp = _extract_polygons(scaled)
            if sp:
                adjusted.append((max(sp, key=lambda x: x.area), tier, bfl, tfl))
        raw_vols = adjusted

    volumes: list[dict[str, Any]] = []
    for idx, (poly, tier, bfl, tfl) in enumerate(raw_vols, 1):
        eff_floors = max(1, tfl - bfl)
        base_h = round(bfl * fl_h, 2)
        top_h = round(tfl * fl_h, 2)
        volumes.append({
            "index": idx,
            "tier": tier,
            "polygon_m": poly,
            "footprint_m2": round(float(poly.area), 2),
            "base_floors": bfl,
            "top_floors": tfl,
            "floors": eff_floors,
            "base_height_m": base_h,
            "height_m": top_h,
            "gfa_m2": round(float(poly.area) * eff_floors, 2),
            "height_limit_m": conditions.get("max_height_m"),
            "locked": False,
        })
    return volumes


def _synthesize_pareto_volumes(
    parcel_m: Polygon | MultiPolygon,
    buildable_m: BaseGeometry,
    params: dict[str, Any],
    conditions: dict[str, Any],
    *,
    target_new_fp_m2: float,
) -> list[dict[str, Any]]:
    """Synthesize articulated, fire-code-aware 3D massing volumes across ALL buildable sub-polygons."""
    parts = sorted(
        (p for p in _extract_polygons(buildable_m) if p.area >= 36.0),
        key=lambda p: p.area,
        reverse=True,
    )[:6]
    if not parts:
        return []

    parcel_poly_ref = (
        max(parcel_m.geoms, key=lambda p: p.area)
        if isinstance(parcel_m, MultiPolygon)
        else parcel_m
    )
    if len(parts) == 1:
        return _synthesize_pareto_volumes_for_zone(
            parcel_poly_ref,
            parts[0],
            buildable_m,
            params,
            conditions,
            target_zone_fp_m2=target_new_fp_m2,
        )

    total_parts_area = sum(p.area for p in parts)
    combined: list[dict[str, Any]] = []
    for part in parts:
        zone_target = target_new_fp_m2 * (part.area / max(total_parts_area, 1.0))
        if zone_target < 36.0:
            continue
        zone_vols = _synthesize_pareto_volumes_for_zone(
            parcel_poly_ref,
            part,
            buildable_m,
            params,
            conditions,
            target_zone_fp_m2=zone_target,
        )
        combined.extend(zone_vols)

    for idx, vol in enumerate(combined, 1):
        vol["index"] = idx
    return combined


def _check_fire_separation_and_rescue_pad_fast(
    units: list[dict[str, Any]],
    parcel_m: Polygon | MultiPolygon,
) -> tuple[bool, bool, float | None]:
    """Fast metric GB 50016 pairwise fire separation + §7.2 high-rise rescue pad verification.

    Returns `(fire_sep_ok, rescue_pad_ok, min_clearance_m)`.
    """
    n = len(units)
    min_clearance: float | None = None
    fire_sep_ok = True

    for i in range(n):
        gi = units[i]["geom"]
        hi = float(units[i]["height_m"])
        for j in range(i + 1, n):
            gj = units[j]["geom"]
            hj = float(units[j]["height_m"])
            if gi.intersection(gj).area > 1e-2:
                fire_sep_ok = False
                min_clearance = 0.0
                break
            d_m = float(gi.distance(gj))
            if min_clearance is None or d_m < min_clearance:
                min_clearance = d_m
            req_sep, _ = _fire_separation_requirement(hi, hj)
            if d_m + 1e-6 < req_sep:
                fire_sep_ok = False
                break
        if not fire_sep_ok:
            break

    if not fire_sep_ok:
        return False, True, min_clearance

    # GB 50016 §7.2 high-rise rescue pad (> 24m)
    highrises = [u for u in units if float(u["height_m"]) > HIGH_RISE_THRESHOLD_M]
    if not highrises:
        return True, True, min_clearance

    all_geoms = [u["geom"] for u in units]
    parcel_cov = parcel_m.buffer(0.05)

    for u in highrises:
        req_len = 20.0 if float(u["height_m"]) > 50.0 else 15.0
        req_w = 10.0
        tower_g = u.get("tower_geom") if u.get("tower_geom") is not None else u["geom"]
        podium_g = u["geom"]
        pod_polys = [podium_g] if isinstance(podium_g, Polygon) else list(podium_g.geoms)
        pod_pts = [(float(c[0]), float(c[1])) for p in pod_polys for c in p.exterior.coords]

        mrr = tower_g.minimum_rotated_rectangle
        if not isinstance(mrr, Polygon):
            return True, False, min_clearance
        mrr_ccw = orient(mrr, sign=1.0)
        coords = [(float(c[0]), float(c[1])) for c in list(mrr_ccw.exterior.coords)[:-1]]
        if len(coords) != 4:
            return True, False, min_clearance
        edges = [(coords[k], coords[(k + 1) % 4]) for k in range(4)]
        len0 = math.hypot(coords[1][0] - coords[0][0], coords[1][1] - coords[0][1])
        len1 = math.hypot(coords[2][0] - coords[1][0], coords[2][1] - coords[1][1])
        if abs(len0 - len1) < 1e-2:
            long_edges = edges
        elif len0 > len1:
            long_edges = [edges[0], edges[2]]
        else:
            long_edges = [edges[1], edges[3]]

        pad_ok = False
        for p0, p1 in long_edges:
            ex, ey = p1[0] - p0[0], p1[1] - p0[1]
            elen = math.hypot(ex, ey)
            if elen < 1e-4:
                continue
            tx, ty = ex / elen, ey / elen
            nx, ny = ty, -tx
            protrusion = max(0.0, max((vx - p0[0]) * nx + (vy - p0[1]) * ny for vx, vy in pod_pts))
            if protrusion > 4.0 + 1e-3:
                continue
            mid_x, mid_y = 0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1])
            for standoff in (max(5.0, protrusion + 0.1), 7.5, 9.8):
                if standoff > 10.0 + 1e-6:
                    continue
                cand = _make_oriented_pad(
                    mid_x, mid_y, tx, ty, nx, ny,
                    length_m=req_len, width_m=req_w, standoff_m=standoff,
                )
                if parcel_cov.covers(cand) and all(g.intersection(cand).area <= 1e-3 for g in all_geoms):
                    pad_ok = True
                    break
            if pad_ok:
                break
        if not pad_ok:
            return True, False, min_clearance

    return True, True, min_clearance


def _precompute_solar_vectors(lat_deg: float) -> tuple[list[tuple[float, float]], float]:
    """Precompute `(alt_deg, az_deg)` at 30-min steps over the hemisphere's standard solar window."""
    day_key = "dahan" if lat_deg >= 0.0 else "winter_solstice_south"
    cfg = STANDARD_DAYS[day_key]
    decl = float(cfg["declination_deg"])
    start_h = float(cfg["window_start_h"])
    end_h = float(cfg["window_end_h"])
    dt_h = 0.5
    n_steps = max(1, int(round((end_h - start_h) / dt_h)))
    steps: list[tuple[float, float]] = []
    for k in range(n_steps):
        t_h = start_h + (k + 0.5) * dt_h
        alt, az = solar_position(lat_deg, decl, t_h)
        if alt > MIN_SOLAR_ALTITUDE_DEG:
            steps.append((alt, az))
    return steps, dt_h


def _evaluate_fast_sunlight_and_offsite(
    *,
    proposed_units: list[dict[str, Any]],
    context_units: list[dict[str, Any]],
    context_baseline_hours: list[list[float]],
    solar_steps: list[tuple[float, float]],
    dt_h: float,
    lat_deg: float,
    required_hours: float = 2.0,
) -> tuple[bool, float, float]:
    """Fast deterministic metric sunlight check: returns `(offsite_ok, min_onsite_h, obj_sunlight_margin)`."""
    if not solar_steps or not proposed_units:
        return True, 0.0, 0.5

    total_eff_h = len(solar_steps) * dt_h

    # Sample equatorward facade points for proposed buildings (3 points per building for speed)
    prop_pts: list[list[Point]] = []
    for u in proposed_units:
        pts = _sample_equatorward_facade_points(u["geom"], lat_deg=lat_deg)
        if len(pts) > 5:
            step = max(1, len(pts) // 5)
            pts = pts[::step][:5]
        prop_pts.append(pts)

    prop_unblocked = [[0] * len(pts) for pts in prop_pts]
    ctx_unblocked = [[0] * len(c["sample_pts"]) for c in context_units]

    for alt, az in solar_steps:
        prop_shadows = [
            cast_shadow_polygon(u["geom"], float(u["height_m"]), alt, az)
            for u in proposed_units
        ]
        ctx_shadows = [
            cast_shadow_polygon(c["geom"], float(c["height_m"]), alt, az)
            for c in context_units
        ]
        all_shadows = prop_shadows + ctx_shadows
        tree = STRtree(all_shadows)

        # On-site proposed buildings
        for idx, pts in enumerate(prop_pts):
            for p_i, pt in enumerate(pts):
                hits = tree.query(pt, predicate="covered_by")
                if not any(int(h) != idx for h in hits.tolist()):
                    prop_unblocked[idx][p_i] += 1

        # Off-site sensitive context buildings
        if context_units:
            prop_tree = STRtree(prop_shadows)
            ctx_offset = len(prop_shadows)
            for ci, c in enumerate(context_units):
                for p_i, pt in enumerate(c["sample_pts"]):
                    # Check if blocked by any proposed shadow OR any other context shadow
                    hit_prop = prop_tree.query(pt, predicate="covered_by")
                    if len(hit_prop) > 0:
                        continue
                    hits_all = tree.query(pt, predicate="covered_by")
                    if not any(int(h) != (ctx_offset + ci) for h in hits_all.tolist()):
                        ctx_unblocked[ci][p_i] += 1

    # Check off-site non-worsening strictly per point
    for ci, c in enumerate(context_units):
        req_c = 3.0 if c["sensitivity"] == "special_sensitive" else required_hours
        base_pts = context_baseline_hours[ci]
        for p_i, b_h in enumerate(base_pts):
            post_h = ctx_unblocked[ci][p_i] * dt_h
            if b_h >= req_c - 1e-6 and post_h < req_c - 1e-6:
                return False, 0.0, 0.0
            if b_h < req_c - 1e-6 and post_h < b_h - 1e-6:
                return False, 0.0, 0.0

    # Compute on-site sunlight objective in [0, 1]
    bldg_min_hs: list[float] = []
    bldg_mean_hs: list[float] = []
    for counts in prop_unblocked:
        hrs = [c * dt_h for c in counts]
        if hrs:
            bldg_min_hs.append(min(hrs))
            bldg_mean_hs.append(sum(hrs) / len(hrs))
    min_h = min(bldg_min_hs) if bldg_min_hs else total_eff_h
    mean_h = (sum(bldg_mean_hs) / len(bldg_mean_hs)) if bldg_mean_hs else total_eff_h

    # Add solar spacing bonus across distinct ground blocks
    spacing_ratios: list[float] = []
    for i in range(len(proposed_units)):
        for j in range(i + 1, len(proposed_units)):
            d = float(proposed_units[i]["geom"].distance(proposed_units[j]["geom"]))
            h_ref = max(float(proposed_units[i]["height_m"]), float(proposed_units[j]["height_m"]), 1.0)
            spacing_ratios.append(d / h_ref)
    spacing_bonus = (
        min(1.0, (min(spacing_ratios) / 1.4)) if spacing_ratios else 0.85
    )

    obj_sun = _clamp(
        0.60 * (min_h / max(total_eff_h, 1.0))
        + 0.25 * (mean_h / max(total_eff_h, 1.0))
        + 0.15 * spacing_bonus,
        0.0,
        1.0,
    )
    return True, round(min_h, 2), obj_sun


def _pareto_dominates(a: tuple[float, ...], b: tuple[float, ...]) -> bool:
    """Return True iff `a` strictly Pareto-dominates `b` (maximizing all objectives)."""
    return all(av >= bv for av, bv in zip(a, b)) and any(av > bv for av, bv in zip(a, b))


def _extract_pareto_rank1(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extract exact non-dominated Rank-1 candidates using rounded 6-decimal objective tuples."""
    # Deduplicate identical objective tuples deterministically (first wins)
    deduped: list[tuple[tuple[float, ...], dict[str, Any]]] = []
    seen_vecs: set[tuple[float, ...]] = set()
    for cand in candidates:
        vec = tuple(float(cand["objectives"][k]) for k in PARETO_OBJECTIVE_KEYS)
        if vec in seen_vecs:
            continue
        seen_vecs.add(vec)
        deduped.append((vec, cand))

    rank1: list[dict[str, Any]] = []
    for i, (va, ca) in enumerate(deduped):
        dominated = False
        for j, (vb, _) in enumerate(deduped):
            if i != j and _pareto_dominates(vb, va):
                dominated = True
                break
        if not dominated:
            rank1.append(ca)
    return rank1


def _compute_crowding_distances(rank1: list[dict[str, Any]]) -> dict[str, float]:
    """Compute finite NSGA-II crowding distances on Pareto Rank-1 candidates."""
    n = len(rank1)
    if n == 0:
        return {}
    if n <= 2:
        return {c["candidate_id"]: 100.0 for c in rank1}

    dists: dict[str, float] = {c["candidate_id"]: 0.0 for c in rank1}
    for key in PARETO_OBJECTIVE_KEYS:
        ordered = sorted(rank1, key=lambda c: (float(c["objectives"][key]), c["candidate_id"]))
        lo_val = float(ordered[0]["objectives"][key])
        hi_val = float(ordered[-1]["objectives"][key])
        dists[ordered[0]["candidate_id"]] += 10.0
        dists[ordered[-1]["candidate_id"]] += 10.0
        span = hi_val - lo_val
        if span <= 1e-12:
            continue
        for idx in range(1, n - 1):
            prev_v = float(ordered[idx - 1]["objectives"][key])
            next_v = float(ordered[idx + 1]["objectives"][key])
            dists[ordered[idx]["candidate_id"]] += (next_v - prev_v) / span

    return {cid: round(min(999.0, val), 4) for cid, val in dists.items()}


def _select_representative_archetypes(
    rank1: list[dict[str, Any]],
    crowding: dict[str, float],
    *,
    max_representatives: int = 5,
) -> list[dict[str, Any]]:
    """Select 3-5 representative non-dominated archetypes and assign distinct archetype labels."""
    if not rank1:
        return []
    if len(rank1) <= max_representatives:
        selected = list(rank1)
    else:
        picked_ids: list[str] = []
        picked_set: set[str] = set()
        # 1. Pick unique specialist peaks across the 5 objectives
        peak_order = (
            "obj_far_attainment",
            "obj_sunlight_margin",
            "obj_morphology_quality",
            "obj_open_green_svf",
            "obj_economic_balance",
        )
        for key in peak_order:
            if len(picked_ids) >= max_representatives:
                break
            best = max(
                (c for c in rank1 if c["candidate_id"] not in picked_set),
                key=lambda c: (float(c["objectives"][key]), crowding.get(c["candidate_id"], 0.0), c["candidate_id"]),
                default=None,
            )
            if best is not None:
                picked_ids.append(best["candidate_id"])
                picked_set.add(best["candidate_id"])

        # 2. Fill remaining slots by highest crowding distance
        if len(picked_ids) < max_representatives:
            remaining = sorted(
                (c for c in rank1 if c["candidate_id"] not in picked_set),
                key=lambda c: (
                    -crowding.get(c["candidate_id"], 0.0),
                    -sum(float(c["objectives"][k]) for k in PARETO_OBJECTIVE_KEYS),
                    c["candidate_id"],
                ),
            )
            for c in remaining:
                if len(picked_ids) >= max_representatives:
                    break
                picked_ids.append(c["candidate_id"])
                picked_set.add(c["candidate_id"])

        by_id = {c["candidate_id"]: c for c in rank1}
        selected = [by_id[cid] for cid in picked_ids]

    # Optimal 1-to-1 assignment of distinct Chinese archetype labels (<= 5! = 120 permutations)
    m = len(selected)
    # Standardize each objective across selected set so specialist advantages align cleanly
    means = {
        k: sum(float(c["objectives"][k]) for c in selected) / m
        for k in PARETO_OBJECTIVE_KEYS
    }
    stds = {
        k: math.sqrt(sum((float(c["objectives"][k]) - means[k]) ** 2 for c in selected) / m) or 1.0
        for k in PARETO_OBJECTIVE_KEYS
    }
    label_to_obj = [
        ("高容开发型", "obj_far_attainment"),
        ("日照宜居型", "obj_sunlight_margin"),
        ("风貌退台型", "obj_open_green_svf"),
        ("经济平衡型", "obj_economic_balance"),
        ("形态均衡型", "obj_morphology_quality"),
    ]

    best_score = -math.inf
    best_perm: tuple[int, ...] = tuple(range(m))
    for perm in permutations(range(len(label_to_obj)), m):
        sc = 0.0
        for cand_i, lbl_i in enumerate(perm):
            obj_k = label_to_obj[lbl_i][1]
            z_val = (float(selected[cand_i]["objectives"][obj_k]) - means[obj_k]) / stds[obj_k]
            sc += z_val + 0.25 * float(selected[cand_i]["objectives"][obj_k])
        if sc > best_score:
            best_score = sc
            best_perm = perm

    for cand_i, lbl_i in enumerate(best_perm):
        selected[cand_i]["archetype_label"] = label_to_obj[lbl_i][0]
        selected[cand_i]["crowding_distance"] = crowding.get(selected[cand_i]["candidate_id"], 0.0)

    # Order deterministically by highest mean objective (balanced showcase first)
    selected.sort(
        key=lambda c: (
            -sum(float(c["objectives"][k]) for k in PARETO_OBJECTIVE_KEYS),
            c["candidate_id"],
        )
    )
    return selected


def _exact_hypervolume_nd(points: list[tuple[float, ...]], dim: int) -> float:
    """Exact analytical Hypervolume in [0, 1]^dim relative to origin 0^dim via HSO slicing."""
    if not points:
        return 0.0
    if dim == 1:
        return max(p[0] for p in points)
    if dim == 2:
        vol = 0.0
        max_y = 0.0
        for x, y in sorted(points, key=lambda p: (-p[0], -p[1])):
            if y > max_y:
                vol += x * (y - max_y)
                max_y = y
        return vol

    ordered = sorted(points, key=lambda p: -p[dim - 1])
    vol = 0.0
    active: list[tuple[float, ...]] = []
    n = len(ordered)
    for i, pt in enumerate(ordered):
        proj = pt[: dim - 1]
        # Incremental non-dominated projection maintenance in (dim - 1) dimensions
        if not any(all(a[k] >= proj[k] for k in range(dim - 1)) for a in active):
            active = [a for a in active if not all(proj[k] >= a[k] for k in range(dim - 1))]
            active.append(proj)
        z_hi = pt[dim - 1]
        z_lo = ordered[i + 1][dim - 1] if i + 1 < n else 0.0
        if z_hi > z_lo:
            vol += (z_hi - z_lo) * _exact_hypervolume_nd(active, dim - 1)
    return vol


def compute_5d_hypervolume(
    rank1_objectives: list[tuple[float, float, float, float, float]],
    *,
    seed: int = 42,
) -> float:
    """Compute deterministic 5D normalized Hypervolume indicator in [0, 1].

    Uses exact analytical HSO slicing for <= 64 Rank-1 points (strictly monotone),
    and deterministic stratified Monte Carlo (`N=4096`) when a front exceeds 64 points.
    """
    pts = [
        tuple(_clamp(v, 0.0, 1.0) for v in p)
        for p in rank1_objectives
        if all(v > 0.0 for v in p)
    ]
    if not pts:
        return 0.0
    if len(pts) <= 64:
        return round(_clamp(_exact_hypervolume_nd(pts, 5), 0.0, 1.0), 6)

    # Stratified Latin-Hypercube deterministic Monte Carlo (N = 4096) in [0, 1]^5
    n_samples = 4096
    rng = np.random.default_rng(seed)
    samples = np.empty((n_samples, 5), dtype=np.float64)
    for d in range(5):
        strata = (np.arange(n_samples, dtype=np.float64) + rng.random(n_samples)) / n_samples
        rng.shuffle(strata)
        samples[:, d] = strata
    frontier_arr = np.asarray(pts, dtype=np.float64)
    # Chunked comparison to keep peak memory tiny
    dominated_cnt = 0
    chunk = 512
    for start in range(0, n_samples, chunk):
        sub = samples[start : start + chunk, None, :]
        dom = np.any(np.all(sub <= frontier_arr[None, :, :], axis=2), axis=1)
        dominated_cnt += int(np.count_nonzero(dom))
    return round(_clamp(dominated_cnt / n_samples, 0.0, 1.0), 6)


def solve_pareto_massing_frontier(
    *,
    parcel_ref: str,
    parcel_geometry: dict[str, Any],
    planning_conditions: dict[str, Any] | None = None,
    human_design_locks: list[dict[str, Any]] | None = None,
    protected_locks: list[dict[str, Any]] | dict[str, Any] | None = None,
    context_buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None,
    proforma_assumptions: dict[str, Any] | None = None,
    project_dir: Path | str | None = None,
    project_id: str | None = None,
    max_evals: int = 48,
    seed: int = 42,
    study_id: str | None = None,
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
    persist: bool = False,
) -> dict[str, Any]:
    """5-Objective Constrained Pareto Massing Frontier Optimizer obeying L6-A & L6-F locks."""
    if not isinstance(parcel_ref, str) or not parcel_ref.strip():
        raise ValueError("parcel_ref 必须为非空字符串。")
    clean_parcel_ref = parcel_ref.strip()[:128]
    eval_budget = _parse_strict_int(max_evals, "max_evals", min_val=12, max_val=96)
    clean_seed = _parse_strict_int(seed, "seed", min_val=-(2**31), max_val=(2**31) - 1)
    norm_crs = _normalize_analysis_crs(analysis_crs)
    if not isinstance(crs, str) or not crs.strip():
        raise ValueError("crs 必须为有效坐标系字符串。")
    clean_study_id = (
        _check_ref(study_id, "INVALID_STUDY_ID")
        if study_id is not None
        else f"pareto_{uuid4().hex[:12]}"
    )

    # 1. Validate caller planning_conditions & resolve L6-A human-locked planning conditions strictly read-only
    _validate_planning_conditions_strict(planning_conditions)
    eff_cond_raw, locked_meta = resolve_effective_planning_conditions(
        project_dir, project_id, planning_conditions
    )
    eff_cond = sanitize_planning_conditions(eff_cond_raw)

    # 2. Parse parcel geometry, locks, context buildings & roads onto ONE unified metric CRS plane
    _validate_raw_geojson_coords(parcel_geometry, "parcel_geometry")
    try:
        parcel_geoms = extract_geometries(parcel_geometry, allowed_kinds=("Polygon", "MultiPolygon"))
    except Exception as exc:
        raise ValueError("INVALID_PARCEL_GEOMETRY") from exc
    if not parcel_geoms:
        raise ValueError("INVALID_PARCEL_GEOMETRY")
    parcel_wgs = _ensure_valid_poly(unary_union(parcel_geoms) if len(parcel_geoms) > 1 else parcel_geoms[0])
    if parcel_wgs is None:
        raise ValueError("INVALID_PARCEL_GEOMETRY")

    # Protected heritage locks (strict geometry validation, never silently swallowed)
    prot_wgs_list: list[BaseGeometry] = []
    if protected_locks is not None:
        prot_items = protected_locks if isinstance(protected_locks, (list, tuple)) else [protected_locks]
        for idx, item in enumerate(prot_items):
            raw_g = item.get("geometry", item) if isinstance(item, dict) else item
            _validate_raw_geojson_coords(raw_g, f"protected_locks[{idx}]")
            gs = extract_geometries(raw_g, allowed_kinds=("Polygon", "MultiPolygon"))
            if not gs:
                raise ValueError(f"protected_locks[{idx}] 缺少有效多边形几何。")
            prot_wgs_list.extend(gs)

    # Human design locks — C7 Sovereignty: ALWAYS load persisted DuckDB locks first and merge inline additively!
    persisted_locks = _load_active_human_locks_ro(project_dir, project_id)
    persisted_lock_ids = {str(lk["lock_id"]) for lk in persisted_locks if lk.get("lock_id")}
    merged_locks: list[dict[str, Any]] = [dict(lk, _persisted=True) for lk in persisted_locks]

    if human_design_locks is not None:
        if not isinstance(human_design_locks, (list, tuple)):
            raise ValueError("human_design_locks 必须为锁定对象列表。")
        for idx, lk in enumerate(human_design_locks):
            if not isinstance(lk, dict):
                raise ValueError(f"human_design_locks[{idx}] 必须为字典。")
            active_raw = lk.get("active", True)
            if not isinstance(active_raw, bool):
                raise ValueError(f"human_design_locks[{idx}].active 必须为布尔值。")
            if not active_raw:
                # Never allow inline active=False to suppress or deactivate persisted DuckDB locks
                continue
            lkind = str(lk.get("lock_kind") or "").strip().lower()
            if lkind not in ALLOWED_LOCK_KINDS:
                raise ValueError(f"human_design_locks[{idx}].lock_kind 无效: {lkind!r}")
            lid = lk.get("lock_id")
            if lid is not None and str(lid) in persisted_lock_ids:
                # Persisted lock wins unconditionally over spoofed inline lock_id
                continue
            merged_locks.append(dict(lk, _persisted=False))

    active_locks = merged_locks

    forbid_wgs_list: list[BaseGeometry] = []
    corridor_wgs_items: list[tuple[BaseGeometry, float]] = []
    kept_specs: dict[str, dict[str, Any]] = {}  # keyed by target_ref

    for idx, lk in enumerate(active_locks):
        is_persisted = bool(lk.get("_persisted", False))
        kind = str(lk.get("lock_kind") or "").strip().lower()
        tref = str(lk.get("target_ref") or lk.get("lock_id") or f"hlock_{idx + 1}").strip()
        params_lk = lk.get("params") if isinstance(lk.get("params"), dict) else {}
        geom_raw = lk.get("geometry")
        lk_prefix = f"human_design_locks[{tref}]"

        if kind == "forbid_building_zone":
            if geom_raw is None:
                raise ValueError(f"{lk_prefix}.geometry 不能为空。")
            _validate_raw_geojson_coords(geom_raw, f"{lk_prefix}.geometry")
            gs = extract_geometries(geom_raw, allowed_kinds=("Polygon", "MultiPolygon"))
            if not gs:
                raise ValueError(f"{lk_prefix}.geometry 缺少有效多边形几何。")
            forbid_wgs_list.extend(gs)
        elif kind == "preserve_open_corridor":
            if geom_raw is None:
                raise ValueError(f"{lk_prefix}.geometry 不能为空。")
            _validate_raw_geojson_coords(geom_raw, f"{lk_prefix}.geometry")
            gs = extract_geometries(geom_raw, allowed_kinds=("Polygon", "MultiPolygon", "LineString"))
            if not gs:
                raise ValueError(f"{lk_prefix}.geometry 缺少有效几何。")
            raw_w = params_lk.get("min_width_m") if params_lk.get("min_width_m") is not None else params_lk.get("width_m")
            width_opt = _parse_opt_finite_float(
                raw_w, f"{lk_prefix}.min_width_m", exclusive_min=0.0, max_val=500.0
            )
            width_m = width_opt if width_opt is not None else 12.0
            for g_c in gs:
                corridor_wgs_items.append((g_c, width_m))
        elif kind in ("keep_building_footprint", "keep_building_height"):
            p_h = _parse_opt_finite_float(
                params_lk.get("height_m"), f"{lk_prefix}.height_m", exclusive_min=0.0, max_val=1000.0
            )
            p_fl = _parse_opt_int_attr(
                params_lk.get("floors"), f"{lk_prefix}.floors", min_val=1, max_val=300
            )
            p_fl_h = _parse_opt_finite_float(
                params_lk.get("floor_height_m"), f"{lk_prefix}.floor_height_m", min_val=2.0, max_val=10.0
            )

            g_wgs: Polygon | MultiPolygon | None = None
            orig_gj: dict[str, Any] | None = None
            if geom_raw is not None:
                _validate_raw_geojson_coords(geom_raw, f"{lk_prefix}.geometry")
                gs = extract_geometries(geom_raw, allowed_kinds=("Polygon", "MultiPolygon"))
                if not gs:
                    raise ValueError(f"{lk_prefix}.geometry 缺少有效多边形几何。")
                g_wgs = _ensure_valid_poly(unary_union(gs) if len(gs) > 1 else gs[0])
                if g_wgs is None:
                    raise ValueError(f"{lk_prefix}.geometry 多边形面积为零或无效。")
                orig_gj = geom_raw.get("geometry", geom_raw) if isinstance(geom_raw, dict) else mapping(g_wgs)
            elif kind == "keep_building_footprint":
                raise ValueError(f"{lk_prefix}.geometry 不能为空。")

            spec = kept_specs.setdefault(
                tref,
                {
                    "building_id": tref,
                    "wgs_geom": None,
                    "orig_geojson": None,
                    "fp_persisted": False,
                    "ht_persisted": False,
                    "locked_height_m": None,
                    "locked_floors": None,
                    "locked_floor_h": None,
                    "fallback_height_m": None,
                    "fallback_floors": None,
                    "fallback_floor_h": None,
                },
            )
            if kind == "keep_building_footprint":
                # Persisted footprint lock cannot be overwritten by an inline lock
                if is_persisted or not spec["fp_persisted"]:
                    spec["wgs_geom"] = g_wgs
                    spec["orig_geojson"] = orig_gj
                    if is_persisted:
                        spec["fp_persisted"] = True
                    if p_h is not None:
                        spec["fallback_height_m"] = float(p_h)
                    if p_fl is not None:
                        spec["fallback_floors"] = int(p_fl)
                    if p_fl_h is not None:
                        spec["fallback_floor_h"] = float(p_fl_h)
            else:  # keep_building_height
                if g_wgs is not None and spec["wgs_geom"] is None:
                    spec["wgs_geom"] = g_wgs
                    spec["orig_geojson"] = orig_gj
                    if is_persisted:
                        spec["fp_persisted"] = True
                # Persisted height OR persisted footprint's explicit height cannot be spoofed by inline locks
                persisted_has_height = spec["ht_persisted"] or (
                    spec["fp_persisted"]
                    and (spec["fallback_height_m"] is not None or spec["fallback_floors"] is not None)
                )
                if is_persisted or not persisted_has_height:
                    if is_persisted:
                        spec["ht_persisted"] = True
                    if p_h is not None:
                        spec["locked_height_m"] = float(p_h)
                    if p_fl is not None:
                        spec["locked_floors"] = int(p_fl)
                    if p_fl_h is not None:
                        spec["locked_floor_h"] = float(p_fl_h)

    # Order-independent final resolution of height_m & floors for every kept locked building
    resolved_kept_specs: list[dict[str, Any]] = []
    for tref, spec in kept_specs.items():
        if spec["wgs_geom"] is None:
            continue
        fl_h_ref = spec["locked_floor_h"] or spec["fallback_floor_h"] or 3.6
        if spec["locked_height_m"] is not None or spec["locked_floors"] is not None:
            h_final = spec["locked_height_m"]
            fl_final = spec["locked_floors"]
        else:
            h_final = spec["fallback_height_m"]
            fl_final = spec["fallback_floors"]

        if h_final is None and fl_final is not None:
            h_final = round(fl_final * fl_h_ref, 2)
        elif fl_final is None and h_final is not None:
            fl_final = max(1, int(round(h_final / fl_h_ref)))
        elif h_final is None and fl_final is None:
            h_final = 12.0
            fl_final = max(1, int(round(12.0 / fl_h_ref)))

        resolved_kept_specs.append({
            "building_id": tref,
            "wgs_geom": spec["wgs_geom"],
            "orig_geojson": spec["orig_geojson"],
            "height_m": round(float(h_final), 3),
            "floors": int(fl_final),
        })

    # Context buildings (off-site sunlight non-worsening; strict validation, never swallowed)
    ctx_wgs_records: list[dict[str, Any]] = []
    if context_buildings is not None:
        raw_ctx = (
            list(context_buildings.get("features") or [])
            if isinstance(context_buildings, dict) and context_buildings.get("type") == "FeatureCollection"
            else (list(context_buildings) if isinstance(context_buildings, (list, tuple)) else [context_buildings])
        )
        for idx, item in enumerate(raw_ctx):
            if not isinstance(item, dict):
                raise ValueError(f"context_buildings[{idx}] 必须为字典。")
            sens = str(_prop_get(item, "sensitivity") or "residential").strip().lower()
            prefix = f"context_buildings[{idx}]"
            raw_h = _prop_get_validated_float(
                item, ("height_m", "total_height_m", "height"), prefix, min_val=0.0, max_val=1000.0
            )
            fl = _prop_get_validated_float(
                item, ("floors", "total_floors"), prefix, min_val=0.0, max_val=300.0
            )
            geom_raw = item.get("geometry", item)
            _validate_raw_geojson_coords(geom_raw, f"{prefix}.geometry")
            gs = extract_geometries(geom_raw, allowed_kinds=("Polygon", "MultiPolygon"))
            if not gs:
                raise ValueError(f"{prefix}.geometry 缺少有效多边形几何。")
            g_wgs = _ensure_valid_poly(unary_union(gs) if len(gs) > 1 else gs[0])
            if g_wgs is None:
                raise ValueError(f"{prefix}.geometry 多边形面积为零或无效。")
            if sens == "commercial_exempt":
                continue
            h_m = raw_h if (raw_h is not None and raw_h > 0) else ((fl * 3.0) if (fl is not None and fl > 0) else 15.0)
            ctx_wgs_records.append({
                "building_id": str(_prop_get(item, "building_id", "id") or f"ctx_{idx + 1}"),
                "sensitivity": sens,
                "height_m": float(h_m),
                "wgs_geom": g_wgs,
            })

    roads_wgs = _extract_road_lines(abutting_roads)

    geom_pool: list[BaseGeometry] = (
        [parcel_wgs]
        + prot_wgs_list
        + forbid_wgs_list
        + [g_c for g_c, _ in corridor_wgs_items]
        + roads_wgs
    )
    geom_pool.extend(k["wgs_geom"] for k in resolved_kept_specs)
    geom_pool.extend(c["wgs_geom"] for c in ctx_wgs_records)

    plane = build_analysis_plane(geom_pool, crs=crs.strip(), analysis_crs=norm_crs)
    parcel_proj_raw = _ensure_valid_poly(plane.project(parcel_wgs), min_area=1e-4)
    if parcel_proj_raw is None:
        raise ValueError("INVALID_PARCEL_GEOMETRY")
    # Preserve FULL MultiPolygon parcel (never truncate secondary sub-polygons)
    parcel_m: Polygon | MultiPolygon = parcel_proj_raw
    site_area_m2 = round(float(parcel_m.area), 2)

    # Exact hemisphere & latitude derivation for BOTH geographic and projected CRS (e.g. Sydney EPSG:32756, Changchun EPSG:4544)
    if plane.src.is_geographic:
        site_lat_deg = float(parcel_wgs.centroid.y)
    else:
        _, lat_wgs = Transformer.from_crs(
            plane.dst, "EPSG:4326", always_xy=True
        ).transform(float(parcel_m.centroid.x), float(parcel_m.centroid.y))
        if not math.isfinite(lat_wgs):
            raise ValueError("INVALID_PROJECTED_LATITUDE")
        site_lat_deg = float(lat_wgs)

    prot_union_m = unary_union([plane.project(g) for g in prot_wgs_list]) if prot_wgs_list else None
    forbid_polys_m: list[BaseGeometry] = [plane.project(g) for g in forbid_wgs_list]
    for g_c, width_m in corridor_wgs_items:
        gm = plane.project(g_c)
        if gm.geom_type == "LineString":
            gm = gm.buffer(max(1.0, width_m * 0.5), cap_style="flat", join_style=2)
        forbid_polys_m.append(gm)
    forbid_union_m = unary_union(forbid_polys_m) if forbid_polys_m else None

    roads_m: list[LineString] = []
    for rd in roads_wgs:
        pr = plane.project(rd)
        if isinstance(pr, LineString) and pr.length > 0.1:
            roads_m.append(pr)
        elif isinstance(pr, MultiLineString):
            roads_m.extend(s for s in pr.geoms if s.length > 0.1)

    kept_units_m: list[dict[str, Any]] = []
    for k in resolved_kept_specs:
        kg = _ensure_valid_poly(plane.project(k["wgs_geom"]), min_area=1e-4)
        if kg is None:
            continue
        kept_units_m.append({
            "building_id": k["building_id"],
            "geom": kg,
            "orig_geojson": k["orig_geojson"],
            "height_m": float(k["height_m"]),
            "floors": int(k["floors"]),
            "footprint_m2": round(float(kg.area), 2),
            "gfa_m2": round(float(kg.area) * int(k["floors"]), 2),
            "base_height_m": 0.0,
            "podium_height_m": None,
            "has_podium_tower": False,
            "stepback_m": 0.0,
            "locked": True,
        })

    # Precompute solar vectors & off-site baseline sunshine once
    solar_steps, solar_dt_h = _precompute_solar_vectors(site_lat_deg)
    context_units_m: list[dict[str, Any]] = []
    for c in ctx_wgs_records:
        cg = _ensure_valid_poly(plane.project(c["wgs_geom"]), min_area=1e-4)
        if cg is None:
            continue
        spts = _sample_equatorward_facade_points(cg, lat_deg=site_lat_deg)
        if len(spts) > 5:
            spts = spts[:: max(1, len(spts) // 5)][:5]
        context_units_m.append({
            "building_id": c["building_id"],
            "sensitivity": c["sensitivity"],
            "height_m": c["height_m"],
            "geom": cg,
            "sample_pts": spts,
        })

    context_baseline_hours: list[list[float]] = []
    if context_units_m:
        base_counts = [[0] * len(c["sample_pts"]) for c in context_units_m]
        for alt, az in solar_steps:
            c_sh = [cast_shadow_polygon(c["geom"], float(c["height_m"]), alt, az) for c in context_units_m]
            c_tree = STRtree(c_sh)
            for ci, c in enumerate(context_units_m):
                for pi, pt in enumerate(c["sample_pts"]):
                    hits = c_tree.query(pt, predicate="covered_by")
                    if not any(int(h) != ci for h in hits.tolist()):
                        base_counts[ci][pi] += 1
        context_baseline_hours = [[cnt * solar_dt_h for cnt in row] for row in base_counts]

    # 3. Build deterministic stratified parameter grid across all 4 layout archetypes
    rng = np.random.default_rng(clean_seed)
    primary_parcel_poly = (
        max(parcel_m.geoms, key=lambda p: p.area)
        if isinstance(parcel_m, MultiPolygon)
        else parcel_m
    )
    parcel_angle, parcel_long, parcel_short = _footprint_orientation_and_dims(primary_parcel_poly)
    min_sb = max(4.0, float(eff_cond["min_setback_m"] or 5.0))
    max_sb = min(max(min_sb + 1.0, parcel_short * 0.20), min_sb + 10.0)
    max_h_cap = float(eff_cond["max_height_m"]) if eff_cond["max_height_m"] is not None else 60.0
    max_den_cap = float(eff_cond["max_density_pct"]) if eff_cond["max_density_pct"] is not None else 45.0
    min_grn_req = float(eff_cond["min_green_ratio_pct"]) if eff_cond["min_green_ratio_pct"] is not None else 25.0
    max_cov_feasible = min(max_den_cap, max(8.0, 90.0 - min_grn_req))
    min_cov_feasible = max(8.0, min(14.0, max_cov_feasible * 0.45))

    kept_fp_area = sum(k["footprint_m2"] for k in kept_units_m)
    kept_gfa_total = sum(k["gfa_m2"] for k in kept_units_m)

    infeasible_breakdown: dict[str, int] = {}

    def _bump(reason: str) -> None:
        infeasible_breakdown[reason] = infeasible_breakdown.get(reason, 0) + 1

    feasible_candidates: list[dict[str, Any]] = []
    orientation_choices = [
        round(parcel_angle % 180.0, 2),
        round((parcel_angle + 90.0) % 180.0, 2),
        0.0,
        15.0,
        30.0,
    ]

    for eval_idx in range(eval_budget):
        layout = _LAYOUT_ORDER[eval_idx % len(_LAYOUT_ORDER)]
        h_idx = eval_idx + 1
        u0 = (_halton(h_idx, _HALTON_PRIMES[0]) + float(rng.random()) * 0.08) % 1.0
        u1 = (_halton(h_idx, _HALTON_PRIMES[1]) + float(rng.random()) * 0.08) % 1.0
        u2 = (_halton(h_idx, _HALTON_PRIMES[2]) + float(rng.random()) * 0.08) % 1.0
        u3 = (_halton(h_idx, _HALTON_PRIMES[3]) + float(rng.random()) * 0.08) % 1.0
        u4 = (_halton(h_idx, _HALTON_PRIMES[4]) + float(rng.random()) * 0.08) % 1.0
        u5 = (_halton(h_idx, _HALTON_PRIMES[5]) + float(rng.random()) * 0.08) % 1.0

        fl_h = 3.2 if u0 < 0.35 else (3.6 if u0 < 0.75 else 4.0)
        max_fl_allowed = int(math.floor((max_h_cap + 1e-6) / fl_h))
        if max_fl_allowed < 1:
            _bump("max_height_exceeded")
            continue
        max_fl_search = min(max_fl_allowed, 20)

        # Span low, medium, and high intensity cleanly across the budget
        min_high_fl = 2 if max_fl_search >= 3 else 1
        high_fl = max(min_high_fl, min(max_fl_search, int(round(min_high_fl + u1 * max(0, max_fl_search - min_high_fl)))))
        min_main_fl = 2 if high_fl >= 3 else 1
        main_fl = max(min_main_fl, min(high_fl, int(round(min_main_fl + u2 * max(0, high_fl - min_main_fl)))))
        podium_fl = max(0, min(3, max(0, high_fl - 1), int(round(1 + u3 * 2)))) if layout == "podium_tower" else 0

        sb_m = round(min_sb + (max_sb - min_sb) * (u3 ** 1.4), 2)
        cov_pct = round(min_cov_feasible + (max_cov_feasible - min_cov_feasible) * u4, 2)
        grn_target = round(max(min_grn_req, min(75.0, (100.0 - cov_pct) - 10.0 * (1.0 - 0.5 * u5))), 2)
        orient_deg = orientation_choices[int(u5 * len(orientation_choices)) % len(orientation_choices)]

        cand_params = sanitize_massing_params(
            {
                "layout_type": layout,
                "orientation_deg": orient_deg,
                "setback_m": sb_m,
                "podium_floors": podium_fl,
                "main_floors": main_fl,
                "stepped_high_floors": high_fl,
                "floor_height_m": fl_h,
                "coverage_target_pct": cov_pct,
                "green_open_ratio_pct": grn_target,
                "program_mix": {"residential_pct": 50, "commercial_pct": 30, "public_service_pct": 20},
                "rationale": "",
            },
            strict_no_coords=True,
        )

        # Compute buildable zone for NEW volumes = parcel inset minus protected, forbid, and kept clearance
        inset = parcel_m.buffer(-sb_m) if sb_m > 0 else parcel_m
        if inset.is_empty or inset.area < 25.0:
            _bump("buildable_envelope_exhausted")
            continue

        excl_parts: list[BaseGeometry] = []
        if prot_union_m is not None and not prot_union_m.is_empty:
            excl_parts.append(prot_union_m.buffer(PROTECTED_CLEARANCE_M))
        if forbid_union_m is not None and not forbid_union_m.is_empty:
            excl_parts.append(forbid_union_m.buffer(0.05))
        if kept_units_m:
            cand_max_h = high_fl * fl_h
            for ku in kept_units_m:
                req_k_sep, _ = _fire_separation_requirement(cand_max_h, float(ku["height_m"]))
                excl_parts.append(ku["geom"].buffer(req_k_sep + 0.3))

        buildable_new = inset.difference(unary_union(excl_parts)) if excl_parts else inset

        remaining_fp_target = max(0.0, site_area_m2 * (cov_pct / 100.0) - kept_fp_area)
        new_vols: list[dict[str, Any]] = []
        if remaining_fp_target >= 36.0 and not buildable_new.is_empty and buildable_new.area >= 36.0:
            new_vols = _synthesize_pareto_volumes(
                parcel_m,
                buildable_new,
                cand_params,
                eff_cond,
                target_new_fp_m2=remaining_fp_target,
            )

        if not new_vols and not kept_units_m:
            _bump("buildable_envelope_exhausted")
            continue

        # Assemble combined building records (new + kept human-locked buildings verbatim)
        all_metric_units: list[dict[str, Any]] = []
        for ku in kept_units_m:
            all_metric_units.append(dict(ku))
        for v in new_vols:
            all_metric_units.append({
                "building_id": f"c{eval_idx + 1}_v{v['index']}",
                "geom": v["polygon_m"],
                "height_m": float(v["height_m"]),
                "base_height_m": float(v["base_height_m"]),
                "floors": int(v["floors"]),
                "tier": v["tier"],
                "footprint_m2": float(v["footprint_m2"]),
                "gfa_m2": float(v["gfa_m2"]),
                "podium_height_m": None,
                "has_podium_tower": False,
                "stepback_m": 0.0,
                "locked": False,
            })

        grouped_units = _group_metric_building_units(all_metric_units)
        ground_union = unary_union([u["geom"] for u in grouped_units])
        footprint_area_m2 = round(float(ground_union.area), 2)
        total_gfa_m2 = round(kept_gfa_total + sum(float(v["gfa_m2"]) for v in new_vols), 2)
        far = round(total_gfa_m2 / site_area_m2, 4)
        density_pct = round(footprint_area_m2 / site_area_m2 * 100.0, 2)
        max_possible_green = max(0.0, round((1.0 - footprint_area_m2 / site_area_m2) * 100.0 - 10.0, 2))
        green_ratio_pct = round(min(float(cand_params["green_open_ratio_pct"]), max_possible_green), 2)
        max_height_m = round(max(float(u["height_m"]) for u in grouped_units), 2)
        actual_min_setback_m = (
            round(float(ground_union.distance(parcel_m.boundary)), 2)
            if parcel_m.buffer(0.05).covers(ground_union)
            else 0.0
        )

        # ---- HARD REDLINE GATE ----
        if eff_cond["max_far"] is not None and far > eff_cond["max_far"] + 1e-6:
            _bump("max_far_exceeded")
            continue
        if eff_cond["min_far"] is not None and far + 1e-6 < eff_cond["min_far"]:
            _bump("min_far_not_met")
            continue
        if eff_cond["max_height_m"] is not None and max_height_m > eff_cond["max_height_m"] + 1e-6:
            _bump("max_height_exceeded")
            continue
        if eff_cond["max_density_pct"] is not None and density_pct > eff_cond["max_density_pct"] + 1e-6:
            _bump("max_density_exceeded")
            continue
        if eff_cond["min_green_ratio_pct"] is not None and green_ratio_pct + 1e-6 < eff_cond["min_green_ratio_pct"]:
            _bump("min_green_ratio_not_met")
            continue
        if eff_cond["min_setback_m"] is not None and actual_min_setback_m + 0.05 < eff_cond["min_setback_m"]:
            _bump("min_setback_violated")
            continue

        # Protected locks check (0 overlap)
        if prot_union_m is not None and not prot_union_m.is_empty:
            if any(u["geom"].intersection(prot_union_m).area > 1e-3 for u in grouped_units):
                _bump("protected_lock_violated")
                continue

        # Human forbid_building_zone / preserve_open_corridor check (0.0 m^2 overlap on any new building)
        if forbid_union_m is not None and not forbid_union_m.is_empty:
            if any(
                (not u.get("locked")) and u["geom"].intersection(forbid_union_m).area > 1e-9
                for u in grouped_units
            ):
                _bump("human_design_lock_violated")
                continue

        # GB 50016 fire separation + high-rise rescue pad
        fire_sep_ok, rescue_pad_ok, min_clear_m = _check_fire_separation_and_rescue_pad_fast(
            grouped_units, parcel_m
        )
        if not fire_sep_ok:
            _bump("fire_separation_violated")
            continue
        if not rescue_pad_ok:
            _bump("fire_rescue_pad_violated")
            continue

        # Sunlight margin + off-site non-worsening check
        offsite_ok, min_sun_h, obj_sun = _evaluate_fast_sunlight_and_offsite(
            proposed_units=grouped_units,
            context_units=context_units_m,
            context_baseline_hours=context_baseline_hours,
            solar_steps=solar_steps,
            dt_h=solar_dt_h,
            lat_deg=site_lat_deg,
        )
        if not offsite_ok:
            _bump("offsite_sunlight_worsened")
            continue

        # ---- 5 NORMALIZED [0, 1] OBJECTIVES ----
        far_ref = float(eff_cond["max_far"]) if eff_cond["max_far"] is not None else 4.0
        obj_far = _clamp(far / max(far_ref, 0.1), 0.0, 1.0)

        open_area_m2 = max(0.0, site_area_m2 - footprint_area_m2)
        mean_open_span = math.sqrt(open_area_m2) if open_area_m2 > 0 else 1.0
        mean_h_cand = sum(float(u["height_m"]) for u in grouped_units) / len(grouped_units)
        svf_proxy = 1.0 / (1.0 + 0.35 * (mean_h_cand / max(mean_open_span, 1.0)))
        obj_green_svf = _clamp(
            0.45 * _clamp((100.0 - density_pct) / 85.0, 0.0, 1.0)
            + 0.35 * _clamp(green_ratio_pct / 55.0, 0.0, 1.0)
            + 0.20 * svf_proxy,
            0.0,
            1.0,
        )

        # Economic balance (L6-B Pro Forma if supplied, else structural GFA-to-envelope efficiency)
        economic_mode = "structural_efficiency"
        proforma_npv: float | None = None
        proforma_irr: float | None = None
        if isinstance(proforma_assumptions, dict) and proforma_assumptions:
            pf_kwargs = dict(proforma_assumptions)
            pf_kwargs["site_area_m2"] = site_area_m2
            pf_kwargs["new_build_gfa_m2"] = total_gfa_m2
            if eff_cond["max_far"] is not None:
                pf_kwargs["locked_max_far"] = eff_cond["max_far"]
            if project_dir is not None and project_id is not None:
                pf_kwargs["project_dir"] = project_dir
                pf_kwargs["project_id"] = project_id
            else:
                pf_kwargs.pop("project_dir", None)
                pf_kwargs.pop("project_id", None)
            try:
                pf_res = solve_renewal_proforma(**pf_kwargs)
            except Exception:
                pf_res = None
            if (
                isinstance(pf_res, dict)
                and pf_res.get("npv_cny") is not None
                and pf_res.get("total_capex_cny") is not None
            ):
                economic_mode = "renewal_proforma"
                proforma_npv = float(pf_res["npv_cny"])
                proforma_irr = float(pf_res["irr_pct"]) if pf_res.get("irr_pct") is not None else None
                margin = proforma_npv / max(float(pf_res["total_capex_cny"]), 1.0)
                obj_econ = _clamp(0.5 + 0.5 * math.tanh(margin * 3.0), 0.0, 1.0)
            else:
                economic_mode = "structural_efficiency_fallback"
                obj_econ = _structural_economic_score(grouped_units, total_gfa_m2, max_height_m, obj_far)
        else:
            obj_econ = _structural_economic_score(grouped_units, total_gfa_m2, max_height_m, obj_far)

        # Independent Spatial Morphology Critic (pure metric fast path)
        critic_metric = _evaluate_spatial_morphology_metric(
            units=all_metric_units,
            parcel_m=parcel_m,
            roads_m=roads_m,
            btz_setback_m=min_sb,
            analysis_crs_str=plane.dst.to_string(),
            emit_geom_fn=lambda g: None,  # Defer WGS84 projection to selected frontier only
        )
        morph_score = float(critic_metric["morphology_score_0_100"] or 0.0)
        obj_morph = _clamp(morph_score / 100.0, 0.0, 1.0)

        feasible_candidates.append({
            "candidate_id": f"cand_{eval_idx + 1:02d}",
            "layout_type": layout,
            "params": cand_params,
            "objectives": {
                "obj_far_attainment": round(obj_far, 6),
                "obj_sunlight_margin": round(obj_sun, 6),
                "obj_open_green_svf": round(obj_green_svf, 6),
                "obj_economic_balance": round(obj_econ, 6),
                "obj_morphology_quality": round(obj_morph, 6),
            },
            "metrics": {
                "site_area_m2": site_area_m2,
                "buildable_area_m2": round(float(buildable_new.area), 2) if not buildable_new.is_empty else 0.0,
                "footprint_area_m2": footprint_area_m2,
                "total_gfa_m2": total_gfa_m2,
                "far": far,
                "building_density_pct": density_pct,
                "green_ratio_pct": green_ratio_pct,
                "max_height_m": max_height_m,
                "actual_min_setback_m": actual_min_setback_m,
                "min_inter_building_clearance_m": round(min_clear_m, 2) if min_clear_m is not None else None,
                "min_sunshine_hours": min_sun_h,
                "morphology_score_0_100": round(morph_score, 2),
                "economic_mode": economic_mode,
                "proforma_npv_cny": proforma_npv,
                "proforma_irr_pct": proforma_irr,
                "volume_count": len(all_metric_units),
            },
            "_all_metric_units": all_metric_units,
            "_new_vols": new_vols,
        })

    # 4. Handle Blocked / Zero-Feasible Outcome Honestly
    if not feasible_candidates:
        result_blocked = {
            "operator_rev": PARETO_FRONTIER_REV,
            "status": "blocked",
            "reason_code": "NO_FEASIBLE_PARETO_CANDIDATE",
            "study_id": clean_study_id,
            "parcel_ref": clean_parcel_ref,
            "analysis_crs": plane.dst.to_string(),
            "seed": clean_seed,
            "max_evals": eval_budget,
            "evaluated_count": eval_budget,
            "feasible_count": 0,
            "pareto_rank1_count": 0,
            "frontier_count": 0,
            "hypervolume_score": 0.0,
            "effective_conditions": eff_cond,
            "locked_conditions_meta": locked_meta,
            "active_human_lock_count": len(active_locks),
            "frontier_candidates": [],
            "infeasible_breakdown": infeasible_breakdown,
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "persisted": False,
            "disclaimer": LEGAL_DISCLAIMER,
        }
        if persist and project_dir is not None and project_id is not None:
            ParetoFrontierStore(project_dir, project_id).save_study(
                study_id=clean_study_id,
                parcel_ref=clean_parcel_ref,
                request_payload={
                    "parcel_ref": clean_parcel_ref,
                    "max_evals": eval_budget,
                    "seed": clean_seed,
                    "planning_conditions": eff_cond,
                },
                result=result_blocked,
            )
            result_blocked["persisted"] = True
        return result_blocked

    # 5. Exact Pareto Rank-1 Extraction, 5D Hypervolume & 3-5 Archetype Selection
    rank1 = _extract_pareto_rank1(feasible_candidates)
    rank1_vecs = [
        tuple(float(c["objectives"][k]) for k in PARETO_OBJECTIVE_KEYS)
        for c in rank1
    ]
    hypervolume_score = compute_5d_hypervolume(rank1_vecs, seed=clean_seed)
    crowding = _compute_crowding_distances(rank1)
    selected = _select_representative_archetypes(rank1, crowding, max_representatives=5)

    # 6. Materialize GeoJSON outputs & full Morphology Critic overlays ONLY for selected frontier (3-5 items)
    frontier_out: list[dict[str, Any]] = []
    for cand in selected:
        all_units = cand.pop("_all_metric_units")
        new_vols = cand.pop("_new_vols")

        critic_full = _evaluate_spatial_morphology_metric(
            units=all_units,
            parcel_m=parcel_m,
            roads_m=roads_m,
            btz_setback_m=min_sb,
            analysis_crs_str=plane.dst.to_string(),
            emit_geom_fn=lambda g: safe_geojson_output(plane, g),
        )

        buildings_out: list[dict[str, Any]] = []
        fc_features: list[dict[str, Any]] = []
        for ku in kept_units_m:
            b_rec = {
                "building_id": ku["building_id"],
                "name": ku["building_id"],
                "tier": "human_locked",
                "floors": ku["floors"],
                "base_height_m": 0.0,
                "height_m": ku["height_m"],
                "podium_height_m": None,
                "footprint_m2": ku["footprint_m2"],
                "gfa_m2": ku["gfa_m2"],
                "locked": True,
                "geometry": ku["orig_geojson"],
            }
            buildings_out.append(b_rec)
            fc_features.append({
                "type": "Feature",
                "id": ku["building_id"],
                "properties": {k: v for k, v in b_rec.items() if k != "geometry"} | {"kind": "massing_volume"},
                "geometry": ku["orig_geojson"],
            })

        # Materialize `buildings` with podium+tower merged cleanly (compatible with both critic & sunlight_fire)
        # while `features` keeps separate 3D podium/tower extrusion volumes for MapLibre/DeckGL
        new_units_grouped = _group_metric_building_units([
            {
                "building_id": f"{cand['candidate_id']}_v{v['index']}",
                "geom": v["polygon_m"],
                "height_m": float(v["height_m"]),
                "base_height_m": float(v["base_height_m"]),
                "floors": int(v["floors"]),
                "top_floors": int(v["top_floors"]),
                "base_floors": int(v["base_floors"]),
                "tier": v["tier"],
                "footprint_m2": float(v["footprint_m2"]),
                "gfa_m2": float(v["gfa_m2"]),
                "podium_height_m": None,
                "has_podium_tower": False,
                "stepback_m": 0.0,
            }
            for v in new_vols
        ])
        for gu in new_units_grouped:
            gj = safe_geojson_output(plane, gu["geom"])
            if gj is None:
                continue
            tower_gj = (
                safe_geojson_output(plane, gu["tower_geom"])
                if gu.get("tower_geom") is not None
                else None
            )
            # Recompute combined GFA if tower volume was paired onto podium
            if tower_gj is not None:
                tot_gfa_u = sum(
                    float(v["gfa_m2"])
                    for v in new_vols
                    if v["polygon_m"].intersects(gu["geom"])
                )
            else:
                tot_gfa_u = float(gu["gfa_m2"])
            b_rec: dict[str, Any] = {
                "building_id": gu["building_id"],
                "name": gu["building_id"],
                "tier": "podium_tower" if tower_gj is not None else gu["tier"],
                "floors": int(round(gu["height_m"] / float(cand["params"]["floor_height_m"]))),
                "base_height_m": 0.0,
                "height_m": round(float(gu["height_m"]), 2),
                "podium_height_m": round(float(gu["podium_height_m"]), 2) if gu.get("podium_height_m") is not None else None,
                "footprint_m2": round(float(gu["geom"].area), 2),
                "gfa_m2": round(tot_gfa_u, 2),
                "locked": False,
                "geometry": gj,
            }
            if tower_gj is not None:
                b_rec["tower_geometry"] = tower_gj
            buildings_out.append(b_rec)

        for v in new_vols:
            gj = safe_geojson_output(plane, v["polygon_m"])
            if gj is None:
                continue
            bid = f"{cand['candidate_id']}_v{v['index']}"
            fc_features.append({
                "type": "Feature",
                "id": bid,
                "properties": {
                    "building_id": bid,
                    "name": bid,
                    "kind": "massing_volume",
                    "tier": v["tier"],
                    "floors": v["floors"],
                    "base_height_m": v["base_height_m"],
                    "height_m": v["height_m"],
                    "footprint_m2": v["footprint_m2"],
                    "gfa_m2": v["gfa_m2"],
                    "locked": False,
                },
                "geometry": gj,
            })

        cand["morphology_critic"] = critic_full
        cand["buildings"] = buildings_out
        cand["features"] = {"type": "FeatureCollection", "features": fc_features}
        frontier_out.append(cand)

    # Clean internal temporary keys on non-selected candidates (just in case)
    top_overlay_feats = list(frontier_out[0]["features"]["features"]) + list(
        frontier_out[0]["morphology_critic"]["overlay_geojson"]["features"]
    )

    result: dict[str, Any] = {
        "operator_rev": PARETO_FRONTIER_REV,
        "status": "ok",
        "reason_code": "OK",
        "study_id": clean_study_id,
        "parcel_ref": clean_parcel_ref,
        "analysis_crs": plane.dst.to_string(),
        "seed": clean_seed,
        "max_evals": eval_budget,
        "evaluated_count": eval_budget,
        "feasible_count": len(feasible_candidates),
        "pareto_rank1_count": len(rank1),
        "frontier_count": len(frontier_out),
        "hypervolume_score": hypervolume_score,
        "effective_conditions": eff_cond,
        "locked_conditions_meta": locked_meta,
        "active_human_lock_count": len(active_locks),
        "frontier_candidates": frontier_out,
        "infeasible_breakdown": infeasible_breakdown,
        "overlay_geojson": {"type": "FeatureCollection", "features": top_overlay_feats},
        "persisted": False,
        "disclaimer": LEGAL_DISCLAIMER,
    }

    if persist and project_dir is not None and project_id is not None:
        ParetoFrontierStore(project_dir, project_id).save_study(
            study_id=clean_study_id,
            parcel_ref=clean_parcel_ref,
            request_payload={
                "parcel_ref": clean_parcel_ref,
                "max_evals": eval_budget,
                "seed": clean_seed,
                "planning_conditions": eff_cond,
            },
            result=result,
        )
        result["persisted"] = True

    return result


def _structural_economic_score(
    grouped_units: list[dict[str, Any]],
    total_gfa_m2: float,
    max_height_m: float,
    obj_far: float,
) -> float:
    """Deterministic GFA-to-envelope structural & height-tier cost efficiency score in [0, 1]."""
    envelope_m2 = sum(
        float(u["geom"].length) * float(u["height_m"])
        for u in grouped_units
    )
    wall_to_gfa = envelope_m2 / max(total_gfa_m2, 1.0)
    compactness_eff = _clamp(1.0 - max(0.0, wall_to_gfa - 0.30) / 1.10, 0.0, 1.0)
    if max_height_m <= 24.0:
        height_cost_eff = 1.0
    elif max_height_m <= 50.0:
        height_cost_eff = 0.88
    else:
        height_cost_eff = max(0.55, 0.88 - (max_height_m - 50.0) * 0.004)
    return _clamp(0.45 * compactness_eff + 0.30 * height_cost_eff + 0.25 * obj_far, 0.0, 1.0)


# ---------------------------------------------------------------------------
# 3. Isolated Read-Only-Safe DuckDB Store: ParetoFrontierStore
# ---------------------------------------------------------------------------
def _safe_json_dict(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _parse_store_limit(limit: Any) -> int:
    """Strictly validate list_studies limit: reject bool, non-int float, NaN/Inf, non-ASCII digits, <= 0, > 200."""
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
        if not s or len(s) > 18 or not (s.isascii() and s.isdigit()):
            raise StoreError("INVALID_LIMIT", status_code=400)
        iv = int(s)
    else:
        raise StoreError("INVALID_LIMIT", status_code=400)
    if iv <= 0 or iv > 200:
        raise StoreError("INVALID_LIMIT", status_code=400)
    return iv


def _init_pareto_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS pareto_frontier_studies (
            project_id VARCHAR NOT NULL,
            study_id VARCHAR NOT NULL,
            parcel_ref VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            operator_rev VARCHAR NOT NULL,
            analysis_crs VARCHAR,
            hypervolume_score DOUBLE,
            feasible_count BIGINT NOT NULL,
            frontier_count BIGINT NOT NULL,
            boundary_revision VARCHAR,
            project_version BIGINT,
            note VARCHAR,
            request_json VARCHAR NOT NULL,
            result_json VARCHAR NOT NULL,
            result_digest VARCHAR NOT NULL,
            seq_no BIGINT NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, study_id)
        )
    """)


class ParetoFrontierStore:
    """Persists L6-F Pareto massing frontier studies strictly inside
    `<project_dir>/harness-proposals.duckdb` (`pareto_frontier_studies`).

    All read methods (`get_study`, `list_studies`, `get_latest_study`) strictly guard on
    `path.exists()`, open DuckDB with `read_only=True`, and verify `_table_exists_ro`,
    guaranteeing 0-byte SHA-256 read immutability.
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_summary(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "study_id": row[1],
            "parcel_ref": row[2],
            "title": row[3],
            "status": row[4],
            "reason_code": row[5],
            "operator_rev": row[6],
            "analysis_crs": row[7],
            "hypervolume_score": float(row[8]) if row[8] is not None else None,
            "feasible_count": int(row[9]),
            "frontier_count": int(row[10]),
            "boundary_revision": row[11],
            "project_version": row[12],
            "note": row[13],
            "result": _safe_json_dict(row[14]),
            "result_digest": row[15],
            "created_at": row[16],
        }

    @staticmethod
    def _row_to_detail(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "study_id": row[1],
            "parcel_ref": row[2],
            "title": row[3],
            "status": row[4],
            "reason_code": row[5],
            "operator_rev": row[6],
            "analysis_crs": row[7],
            "hypervolume_score": float(row[8]) if row[8] is not None else None,
            "feasible_count": int(row[9]),
            "frontier_count": int(row[10]),
            "boundary_revision": row[11],
            "project_version": row[12],
            "note": row[13],
            "request": _safe_json_dict(row[14]),
            "result": _safe_json_dict(row[15]),
            "result_digest": row[16],
            "created_at": row[17],
        }

    def save_study(
        self,
        *,
        parcel_ref: str,
        request_payload: dict[str, Any],
        result: dict[str, Any],
        study_id: str | None = None,
        title: str | None = None,
        boundary_revision: str | None = None,
        project_version: int | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(parcel_ref, str) or not parcel_ref.strip():
            raise StoreError("INVALID_PARCEL_REF", status_code=400)
        if not isinstance(request_payload, dict):
            raise StoreError("INVALID_REQUEST_PAYLOAD", status_code=400)
        if not isinstance(result, dict):
            raise StoreError("INVALID_RESULT_PAYLOAD", status_code=400)
        if project_version is not None and (
            isinstance(project_version, bool)
            or not isinstance(project_version, int)
            or project_version < 0
            or project_version > (2**63 - 1)
        ):
            raise StoreError("INVALID_PROJECT_VERSION", status_code=400)
        if boundary_revision is not None and not isinstance(boundary_revision, str):
            raise StoreError("INVALID_BOUNDARY_REVISION", status_code=400)

        clean_parcel_ref = parcel_ref.strip()[:128]
        clean_id = (
            _check_ref(study_id, "INVALID_STUDY_ID")
            if study_id is not None
            else f"pareto_{uuid4().hex[:12]}"
        )
        raw_title = title if title is not None else request_payload.get("title")
        clean_title = (
            (str(raw_title).strip()[:120] if raw_title is not None else "")
            or f"{clean_parcel_ref} 帕累托体量前沿"
        )
        status = str(result.get("status") or "blocked")[:32]
        reason_code = str(result.get("reason_code") or "")[:64]
        op_rev = str(result.get("operator_rev") or PARETO_FRONTIER_REV)[:48]
        raw_crs = result.get("analysis_crs")
        clean_crs = str(raw_crs).strip()[:64] if raw_crs is not None and str(raw_crs).strip() else None
        hv_raw = _opt_float(result.get("hypervolume_score"))
        hv_val = round(hv_raw, 6) if hv_raw is not None else None
        feas_raw = result.get("feasible_count")
        feas_cnt = int(feas_raw) if isinstance(feas_raw, int) and not isinstance(feas_raw, bool) and feas_raw >= 0 else 0
        front_raw = result.get("frontier_count")
        front_cnt = (
            int(front_raw)
            if isinstance(front_raw, int) and not isinstance(front_raw, bool) and front_raw >= 0
            else len(result.get("frontier_candidates") or [])
        )
        clean_note = (str(note).strip()[:500] or None) if note is not None else None
        req_json = _encode(request_payload)
        res_json = _encode(result)
        res_digest = _digest(result)
        now = _now_iso()

        with _DB_LOCK:
            path = _db_path(self.folder)
            self.folder.mkdir(parents=True, exist_ok=True)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_pareto_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    seq_row = db.execute(
                        "SELECT COALESCE(MAX(seq_no), 0) + 1 FROM pareto_frontier_studies WHERE project_id = ?",
                        [self.project_id],
                    ).fetchone()
                    next_seq = int(seq_row[0]) if seq_row and seq_row[0] is not None else 1
                    db.execute(
                        """
                        INSERT INTO pareto_frontier_studies(
                            project_id, study_id, parcel_ref, title, status, reason_code,
                            operator_rev, analysis_crs, hypervolume_score, feasible_count,
                            frontier_count, boundary_revision, project_version, note,
                            request_json, result_json, result_digest, seq_no, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            clean_id,
                            clean_parcel_ref,
                            clean_title,
                            status,
                            reason_code,
                            op_rev,
                            clean_crs,
                            hv_val,
                            feas_cnt,
                            front_cnt,
                            boundary_revision,
                            project_version,
                            clean_note,
                            req_json,
                            res_json,
                            res_digest,
                            next_seq,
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
            "study_id": clean_id,
            "parcel_ref": clean_parcel_ref,
            "title": clean_title,
            "status": status,
            "reason_code": reason_code,
            "operator_rev": op_rev,
            "hypervolume_score": hv_val,
            "feasible_count": feas_cnt,
            "frontier_count": front_cnt,
            "result_digest": res_digest,
            "created_at": now,
        }

    def get_study(self, study_id: str) -> dict[str, Any] | None:
        clean_id = _check_ref(study_id, "INVALID_STUDY_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "pareto_frontier_studies"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, study_id, parcel_ref, title, status, reason_code,
                           operator_rev, analysis_crs, hypervolume_score, feasible_count,
                           frontier_count, boundary_revision, project_version, note,
                           request_json, result_json, result_digest, created_at
                    FROM pareto_frontier_studies
                    WHERE project_id = ? AND study_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                if row is None:
                    return None
                return self._row_to_detail(row)

    def list_studies(
        self,
        *,
        parcel_ref: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        cap = _parse_store_limit(limit)
        clean_pref: str | None = None
        if parcel_ref is not None:
            if not isinstance(parcel_ref, str) or not parcel_ref.strip():
                raise StoreError("INVALID_PARCEL_REF", status_code=400)
            clean_pref = parcel_ref.strip()[:128]
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "pareto_frontier_studies"):
                    return []
                if clean_pref is not None:
                    rows = db.execute(
                        """
                        SELECT project_id, study_id, parcel_ref, title, status, reason_code,
                               operator_rev, analysis_crs, hypervolume_score, feasible_count,
                               frontier_count, boundary_revision, project_version, note,
                               result_json, result_digest, created_at
                        FROM pareto_frontier_studies
                        WHERE project_id = ? AND parcel_ref = ?
                        ORDER BY created_at DESC, seq_no DESC, study_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, clean_pref, cap],
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT project_id, study_id, parcel_ref, title, status, reason_code,
                               operator_rev, analysis_crs, hypervolume_score, feasible_count,
                               frontier_count, boundary_revision, project_version, note,
                               result_json, result_digest, created_at
                        FROM pareto_frontier_studies
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, study_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, cap],
                    ).fetchall()
                return [self._row_to_summary(row) for row in rows]

    def get_latest_study(self, *, parcel_ref: str | None = None) -> dict[str, Any] | None:
        clean_pref: str | None = None
        if parcel_ref is not None:
            if not isinstance(parcel_ref, str) or not parcel_ref.strip():
                raise StoreError("INVALID_PARCEL_REF", status_code=400)
            clean_pref = parcel_ref.strip()[:128]
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "pareto_frontier_studies"):
                    return None
                if clean_pref is not None:
                    row = db.execute(
                        """
                        SELECT project_id, study_id, parcel_ref, title, status, reason_code,
                               operator_rev, analysis_crs, hypervolume_score, feasible_count,
                               frontier_count, boundary_revision, project_version, note,
                               request_json, result_json, result_digest, created_at
                        FROM pareto_frontier_studies
                        WHERE project_id = ? AND parcel_ref = ?
                        ORDER BY created_at DESC, seq_no DESC, study_id DESC
                        LIMIT 1
                        """,
                        [self.project_id, clean_pref],
                    ).fetchone()
                else:
                    row = db.execute(
                        """
                        SELECT project_id, study_id, parcel_ref, title, status, reason_code,
                               operator_rev, analysis_crs, hypervolume_score, feasible_count,
                               frontier_count, boundary_revision, project_version, note,
                               request_json, result_json, result_digest, created_at
                        FROM pareto_frontier_studies
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, study_id DESC
                        LIMIT 1
                        """,
                        [self.project_id],
                    ).fetchone()
                if row is None:
                    return None
                return self._row_to_detail(row)
