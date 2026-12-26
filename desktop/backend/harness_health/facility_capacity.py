"""L6-D Age-Structured Gaussian E2SFCA Public Facility Supply-Demand Engine
and Isolated Read-Only DuckDB Store (`health_check_assessments`).

Aligns UltimateDESIGN with GB 50180-2018 & China's 《国土空间规划城市体检评估规程》（2025 版）:
- Evaluates real numeric capacity matching (seats / beds / doctors / m²) across 6 statutory
  public-service categories (`kindergarten`, `primary_school`, `middle_school`, `elderly_care`,
  `community_health`, `park_green`) using real demographic age cohorts rather than guessing shares.
- Gaussian Enhanced Two-Step Floating Catchment Area (E2SFCA) on metric walking road graph
  (`networkx.Graph`, `network_mode="road_graph"`) or explicit Euclidean × 1.25 detour fallback
  (`network_mode="detour_fallback"`).
- Distinguishes "100% walking coverage yet severely OVERLOADED capacity" (`load_ratio > 1.15`)
  from true supply-demand adequacy (`adequacy_ratio >= 1.0`).
- Strict C3 honesty: missing zones, `pop_total`, age cohorts, facilities, or numeric capacities
  strictly return `status="insufficient_data"` (`MISSING_DEMOGRAPHIC_OR_CAPACITY_DATA`) and
  populate `missing_inputs` (NEVER substituting 0 or fabricating capacities/age shares).
- `HealthCheckAssessmentStore` persists exclusively inside `<project_dir>/harness-proposals.duckdb`
  (table `health_check_assessments`) via `_DB_LOCK` & `_DB_CONFIG`. All reads (`get_assessment`,
  `list_assessments`, `get_latest_assessment`) strictly open DuckDB `read_only=True` guarded by
  `path.exists()` and `_table_exists_ro` (0-byte SHA-256 read immutability). NEVER opens
  `workspace.duckdb` or `project-materials.duckdb`.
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
import networkx as nx
from shapely import STRtree, force_2d, get_coordinates, make_valid, union_all
from shapely.geometry import LineString, MultiLineString, Point
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _now_iso,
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
)

FACILITY_E2SFCA_REV = "l6d-facility-e2sfca.v1"

DEFAULT_DETOUR_FACTOR = 1.25
DEFAULT_SNAP_TOLERANCE_M = 200.0
DEFAULT_OVERLOAD_THRESHOLD = 1.15
DEFAULT_ELDERLY_BEDS_PER_1000_SENIORS = 35.0
KINDERGARTEN_PER_1000_SEATS = 45.0
COMMUNITY_HEALTH_DOCTORS_PER_CAPITA = 0.001  # 1.0 GP per 1,000 residents
COMMUNITY_HEALTH_AREA_M2_PER_CAPITA = 0.06
PARK_GREEN_M2_PER_CAPITA = 8.0

ALLOWED_BENCHMARK_MODES = frozenset({"age_cohort", "per_1000_pop"})
ALLOWED_ASSESSMENT_KINDS = frozenset({
    "transit_isochrone",
    "facility_e2sfca",
    "morphology_evolution",
    "health_scorecard",
})
_DEFAULT_ASSESSMENT_TITLES: dict[str, str] = {
    "transit_isochrone": "多模式公交与轨交等时圈体检",
    "facility_e2sfca": "公服设施E2SFCA容量体检",
    "morphology_evolution": "多期历史肌理演变体检",
    "health_scorecard": "城市体检综合评分卡",
}
_DISCRETE_UNITS = frozenset({"seats", "beds", "doctors"})
_POINT_OR_POLY_KINDS = ("Point", "MultiPoint", "Polygon", "MultiPolygon")
_LINE_KINDS = ("LineString", "MultiLineString")
_EXP_NEG_HALF = math.exp(-0.5)
_GAUSSIAN_DENOM = 1.0 - _EXP_NEG_HALF

CANONICAL_CATEGORIES: tuple[str, ...] = (
    "kindergarten",
    "primary_school",
    "middle_school",
    "elderly_care",
    "community_health",
    "park_green",
)

FACILITY_CATEGORY_SPECS: dict[str, dict[str, Any]] = {
    "kindergarten": {
        "d0_m": 500.0,
        "cohort": "age_0_6",
        "default_unit": "seats",
        "allowed_units": ("seats",),
        "threshold": 1.0,
        "benchmark_basis": "GB 50180 / 2025城市体检：学前教育学位按0-6岁适龄儿童1.0座/人（或45座/千人）",
    },
    "primary_school": {
        "d0_m": 800.0,
        "cohort": "age_7_15",
        "default_unit": "seats",
        "allowed_units": ("seats",),
        "threshold": 1.0,
        "benchmark_basis": "GB 50180 / 2025城市体检：小学800m服务半径，按7-12岁学龄人口1.0座/人",
    },
    "middle_school": {
        "d0_m": 1200.0,
        "cohort": "age_7_15",
        "default_unit": "seats",
        "allowed_units": ("seats",),
        "threshold": 1.0,
        "benchmark_basis": "GB 50180 / 2025城市体检：初中1200m服务半径，按13-15岁学龄人口1.0座/人",
    },
    "elderly_care": {
        "d0_m": 800.0,
        "cohort": "age_65_plus",
        "default_unit": "beds",
        "allowed_units": ("beds",),
        "threshold": DEFAULT_ELDERLY_BEDS_PER_1000_SENIORS / 1000.0,
        "benchmark_basis": "2025城市体检：养老机构床位按65岁及以上老年人口35张/千人（可配置）",
    },
    "community_health": {
        "d0_m": 800.0,
        "cohort": "pop_total",
        "default_unit": "doctors",
        "allowed_units": ("doctors", "area_m2"),
        "threshold": COMMUNITY_HEALTH_DOCTORS_PER_CAPITA,
        "benchmark_basis": "GB 50180 / 2025城市体检：社区卫生服务800m覆盖，1.0名全科医生/千人或0.06m²/人",
    },
    "park_green": {
        "d0_m": 500.0,
        "cohort": "pop_total",
        "default_unit": "area_m2",
        "allowed_units": ("area_m2",),
        "threshold": PARK_GREEN_M2_PER_CAPITA,
        "benchmark_basis": "GB 50180 / 2025城市体检：公园绿地500m步行覆盖且人均公园绿地面积>=8.0m²/人",
    },
}


def _dedup_list(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _normalize_analysis_crs(analysis_crs: Any) -> str | None:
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
    exclusive_min: float | None = None,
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
    if exclusive_min is not None and fv <= exclusive_min:
        raise ValueError(f"{name} 必须严格大于 {exclusive_min}: {fv}")
    if max_val is not None and fv > max_val:
        raise ValueError(f"{name} 不得大于 {max_val}: {fv}")
    return fv


def _ensure_valid(geom: Any) -> Any:
    if geom is None or geom.is_empty:
        return geom
    return make_valid(geom) if not geom.is_valid else geom


def _validate_finite_geom(geom: BaseGeometry, name: str) -> BaseGeometry:
    if geom.is_empty:
        raise ValueError(f"{name} 不能为空几何。")
    g2d = force_2d(geom)
    bounds = g2d.bounds
    if not bounds or not all(math.isfinite(v) for v in bounds):
        raise ValueError(f"{name} 包含非有限坐标 (NaN/Inf)。")
    coords = get_coordinates(g2d)
    if coords.size == 0 or not all(math.isfinite(float(v)) for v in coords.ravel()):
        raise ValueError(f"{name} 包含非有限坐标 (NaN/Inf)。")
    if not g2d.is_valid:
        raise ValueError(f"{name} 几何无效。")
    return g2d


def _extract_item_geometry(item: dict[str, Any], name: str, allowed_kinds: tuple[str, ...]) -> BaseGeometry:
    raw_geom = item.get("geometry") if "geometry" in item else item
    if raw_geom is None:
        raise ValueError(f"{name}.geometry 不能为空。")
    if isinstance(raw_geom, BaseGeometry):
        g = _validate_finite_geom(raw_geom, name)
        if g.geom_type not in allowed_kinds:
            raise ValueError(f"{name} 几何类型不受支持: {g.geom_type}")
        return g
    geoms = extract_geometries(raw_geom, allowed_kinds=allowed_kinds)
    if not geoms:
        raise ValueError(f"{name} 缺少有效几何。")
    cleaned = [_validate_finite_geom(g, name) for g in geoms]
    return _ensure_valid(unary_union(cleaned)) if len(cleaned) > 1 else cleaned[0]


def _extract_records(raw: Any, name: str) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        if raw.get("type") == "FeatureCollection":
            feats = raw.get("features")
            if not isinstance(feats, (list, tuple)):
                raise ValueError(f"{name} FeatureCollection.features 必须为列表。")
            out: list[dict[str, Any]] = []
            for idx, feat in enumerate(feats):
                if not isinstance(feat, dict):
                    raise ValueError(f"{name}[{idx}] 必须为对象。")
                out.append(feat)
            return out
        return [raw]
    if isinstance(raw, (list, tuple)):
        out = []
        for idx, item in enumerate(raw):
            if not isinstance(item, dict):
                raise ValueError(f"{name}[{idx}] 必须为对象。")
            out.append(item)
        return out
    raise ValueError(f"{name} 必须为对象列表或 GeoJSON FeatureCollection。")


def _prop_with_precedence(
    item: dict[str, Any],
    *keys: str,
    ignore_feature_type: bool = True,
) -> tuple[str | None, Any]:
    """Read field with strict top-level precedence over GeoJSON Feature `properties`."""
    is_feature = item.get("type") == "Feature"
    for k in keys:
        if ignore_feature_type and is_feature and k == "type":
            continue
        if k in item and item[k] is not None:
            return k, item[k]
    props = item.get("properties")
    if isinstance(props, dict):
        for k in keys:
            if k in props and props[k] is not None:
                return k, props[k]
    return None, None


def _extract_road_geometries(roads: Any) -> list[BaseGeometry]:
    if roads is None:
        return []
    if isinstance(roads, BaseGeometry):
        g = _validate_finite_geom(roads, "roads")
        if g.geom_type not in _LINE_KINDS:
            raise ValueError(f"roads 几何类型不受支持: {g.geom_type}")
        return [g]
    if isinstance(roads, dict):
        if roads.get("type") == "FeatureCollection":
            feats = roads.get("features")
            if not isinstance(feats, (list, tuple)):
                raise ValueError("roads FeatureCollection.features 必须为列表。")
            out: list[BaseGeometry] = []
            for idx, feat in enumerate(feats):
                out.extend(_extract_road_geometries(feat))
            return out
        if roads.get("type") == "Feature" or "geometry" in roads:
            return [_extract_item_geometry(roads, "roads", _LINE_KINDS)]
        geoms = extract_geometries(roads, allowed_kinds=_LINE_KINDS)
        return [_validate_finite_geom(g, "roads") for g in geoms]
    if isinstance(roads, (list, tuple)):
        out = []
        for idx, item in enumerate(roads):
            if item is None:
                continue
            if isinstance(item, BaseGeometry):
                g = _validate_finite_geom(item, f"roads[{idx}]")
                if g.geom_type not in _LINE_KINDS:
                    raise ValueError(f"roads[{idx}] 几何类型不受支持: {g.geom_type}")
                out.append(g)
            elif isinstance(item, dict):
                if item.get("type") == "FeatureCollection":
                    out.extend(_extract_road_geometries(item))
                elif item.get("type") == "Feature" or "geometry" in item:
                    out.append(_extract_item_geometry(item, f"roads[{idx}]", _LINE_KINDS))
                else:
                    geoms = extract_geometries(item, allowed_kinds=_LINE_KINDS)
                    out.extend(_validate_finite_geom(g, f"roads[{idx}]") for g in geoms)
            else:
                raise ValueError(f"roads[{idx}] 格式无效。")
        return out
    raise ValueError("roads 必须为折线列表或 GeoJSON FeatureCollection。")


def _iter_line_parts(geom: BaseGeometry | None, *, min_len: float = 1e-3) -> list[LineString]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom] if float(geom.length) > min_len else []
    if isinstance(geom, MultiLineString):
        return [g for g in geom.geoms if isinstance(g, LineString) and float(g.length) > min_len]
    if hasattr(geom, "geoms"):
        out: list[LineString] = []
        for sub in geom.geoms:
            out.extend(_iter_line_parts(sub, min_len=min_len))
        return out
    return []


def gaussian_decay_weight(distance_m: float, d0_m: float) -> float:
    """Compute Gaussian E2SFCA distance-decay weight W(d, d0) in [0, 1].

    W(d, d0) = (exp(-0.5 * (d / d0)^2) - exp(-0.5)) / (1 - exp(-0.5)) for 0 <= d <= d0, else 0.
    """
    d = _parse_float(distance_m, "distance_m", min_val=0.0)
    d0 = _parse_float(d0_m, "d0_m", exclusive_min=0.0)
    assert d is not None and d0 is not None
    if d >= d0:
        return 0.0
    ratio = d / d0
    val = (math.exp(-0.5 * ratio * ratio) - _EXP_NEG_HALF) / _GAUSSIAN_DENOM
    return max(0.0, min(1.0, val))


def _add_min_edge(graph: nx.Graph, u: Any, v: Any, weight: float) -> None:
    if u == v:
        return
    w = max(0.0, float(weight))
    if graph.has_edge(u, v):
        if w < float(graph[u][v]["weight"]):
            graph[u][v]["weight"] = w
    else:
        graph.add_edge(u, v, weight=w)


def _node_key(x: float, y: float) -> tuple[int, int]:
    """Quantize metric road intersection coordinates to 1 cm grid for O(1) topological merging."""
    return (int(round(x * 100.0)), int(round(y * 100.0)))


def _build_walking_road_graph(
    road_lines_proj: list[BaseGeometry],
    zone_pts: list[Point],
    fac_pts: list[Point],
    *,
    snap_tolerance_m: float,
) -> nx.Graph:
    """Build a metric noded walking `networkx.Graph`, splitting segments at intersections and
    at projected snap locations of demand zone centroids and facility points within `snap_tolerance_m`."""
    raw_lines: list[LineString] = []
    for geom in road_lines_proj:
        raw_lines.extend(_iter_line_parts(geom, min_len=1e-3))
    if not raw_lines:
        raise ValueError("INVALID_ROAD_GEOMETRY: roads 不包含有效长度的折线段。")

    noded = union_all(raw_lines, grid_size=0.01)
    seg_parts = _iter_line_parts(noded, min_len=1e-3)
    if not seg_parts:
        raise ValueError("INVALID_ROAD_GEOMETRY: 路网拓扑打断后无有效线段。")

    tree = STRtree(seg_parts)
    # seg_idx -> list[(offset_m, query_node_key, snap_dist_m)]
    snaps_by_seg: dict[int, list[tuple[float, tuple[str, int], float]]] = {}

    for zi, pt in enumerate(zone_pts):
        seg_idx = int(tree.nearest(pt))
        seg = seg_parts[seg_idx]
        snap_dist = float(pt.distance(seg))
        if snap_dist <= snap_tolerance_m + 1e-9:
            seg_len = float(seg.length)
            offset = max(0.0, min(seg_len, float(seg.project(pt))))
            snaps_by_seg.setdefault(seg_idx, []).append((offset, ("z", zi), snap_dist))

    for fi, pt in enumerate(fac_pts):
        seg_idx = int(tree.nearest(pt))
        seg = seg_parts[seg_idx]
        snap_dist = float(pt.distance(seg))
        if snap_dist <= snap_tolerance_m + 1e-9:
            seg_len = float(seg.length)
            offset = max(0.0, min(seg_len, float(seg.project(pt))))
            snaps_by_seg.setdefault(seg_idx, []).append((offset, ("f", fi), snap_dist))

    graph = nx.Graph()
    for seg_idx, seg in enumerate(seg_parts):
        coords = list(seg.coords)
        u = ("n", _node_key(coords[0][0], coords[0][1]))
        v = ("n", _node_key(coords[-1][0], coords[-1][1]))
        seg_len = float(seg.length)
        attached = snaps_by_seg.get(seg_idx)
        if not attached:
            _add_min_edge(graph, u, v, seg_len)
            continue

        attached.sort(key=lambda item: item[0])
        prev_node: Any = u
        prev_off = 0.0
        split_counter = 0

        idx = 0
        n_att = len(attached)
        while idx < n_att:
            off = attached[idx][0]
            group: list[tuple[tuple[str, int], float]] = [(attached[idx][1], attached[idx][2])]
            idx += 1
            while idx < n_att and abs(attached[idx][0] - off) <= 1e-3:
                group.append((attached[idx][1], attached[idx][2]))
                idx += 1

            if off <= 1e-3:
                curr_node = u
            elif off >= seg_len - 1e-3:
                curr_node = v
            else:
                split_counter += 1
                curr_node = ("s", seg_idx, split_counter)
                _add_min_edge(graph, prev_node, curr_node, off - prev_off)
                prev_node = curr_node
                prev_off = off

            for q_node, snap_dist in group:
                _add_min_edge(graph, q_node, curr_node, snap_dist)

        _add_min_edge(graph, prev_node, v, seg_len - prev_off)

    return graph


def _format_capacity_shortfall(raw_val: float, unit: str) -> int | float:
    if raw_val <= 1e-9:
        return 0 if unit in _DISCRETE_UNITS else 0.0
    if unit in _DISCRETE_UNITS:
        return int(math.ceil(raw_val - 1e-9))
    return round(raw_val, 2)


def _resolve_zone_cohort_pop(
    zone: dict[str, Any],
    category: str,
    *,
    benchmark_mode: str,
) -> tuple[float | None, str | None, str | None]:
    """Return `(target_pop, formula_label, missing_input_key)` without ever guessing missing age shares."""
    pop_total = zone["pop_total"]
    assert pop_total is not None
    if pop_total <= 1e-12:
        return 0.0, "zero_pop:pop_total == 0", None

    if category == "kindergarten":
        if benchmark_mode == "per_1000_pop":
            return pop_total, "per_1000_pop:45.0 seats / 1000 pop_total", None
        if zone["age_0_6_pop"] is not None:
            return zone["age_0_6_pop"], "direct:age_0_6_pop", None
        if zone["age_0_6_pct"] is not None:
            return pop_total * (zone["age_0_6_pct"] / 100.0), "direct:pop_total * age_0_6_pct / 100", None
        return None, None, "age_0_6_pct"

    if category == "primary_school":
        if zone["age_7_12_pop"] is not None:
            return zone["age_7_12_pop"], "direct:age_7_12_pop", None
        if zone["age_7_12_pct"] is not None:
            return pop_total * (zone["age_7_12_pct"] / 100.0), "direct:pop_total * age_7_12_pct / 100", None
        if zone["age_7_15_pop"] is not None:
            return zone["age_7_15_pop"] * (6.0 / 9.0), "derived:age_7_15_pop * 6/9", None
        if zone["age_7_15_pct"] is not None:
            return (
                pop_total * (zone["age_7_15_pct"] / 100.0) * (6.0 / 9.0),
                "derived:pop_total * age_7_15_pct / 100 * 6/9",
                None,
            )
        return None, None, "age_7_15_pct"

    if category == "middle_school":
        if zone["age_13_15_pop"] is not None:
            return zone["age_13_15_pop"], "direct:age_13_15_pop", None
        if zone["age_13_15_pct"] is not None:
            return pop_total * (zone["age_13_15_pct"] / 100.0), "direct:pop_total * age_13_15_pct / 100", None
        if zone["age_7_15_pop"] is not None:
            return zone["age_7_15_pop"] * (3.0 / 9.0), "derived:age_7_15_pop * 3/9", None
        if zone["age_7_15_pct"] is not None:
            return (
                pop_total * (zone["age_7_15_pct"] / 100.0) * (3.0 / 9.0),
                "derived:pop_total * age_7_15_pct / 100 * 3/9",
                None,
            )
        return None, None, "age_7_15_pct"

    if category == "elderly_care":
        if zone["age_65_plus_pop"] is not None:
            return zone["age_65_plus_pop"], "direct:age_65_plus_pop", None
        if zone["age_65_plus_pct"] is not None:
            return pop_total * (zone["age_65_plus_pct"] / 100.0), "direct:pop_total * age_65_plus_pct / 100", None
        return None, None, "age_65_plus_pct"

    # community_health & park_green use total resident population
    return pop_total, "direct:pop_total", None


def solve_facility_supply_demand_e2sfca(
    demand_zones: Any,
    facilities: Any,
    *,
    roads: Any = None,
    categories: list[str] | tuple[str, ...] | None = None,
    benchmark_mode: str = "age_cohort",
    elderly_beds_per_1000_seniors: float = DEFAULT_ELDERLY_BEDS_PER_1000_SENIORS,
    overload_threshold: float = DEFAULT_OVERLOAD_THRESHOLD,
    detour_factor: float = DEFAULT_DETOUR_FACTOR,
    snap_tolerance_m: float = DEFAULT_SNAP_TOLERANCE_M,
    catchment_overrides_m: dict[str, float] | None = None,
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Evaluate age-structured public facility supply-demand capacity using Gaussian E2SFCA."""
    # 1. Strictly validate scalar parameters
    norm_crs = _normalize_analysis_crs(analysis_crs)
    if not isinstance(benchmark_mode, str) or benchmark_mode.strip().lower() not in ALLOWED_BENCHMARK_MODES:
        raise ValueError(f"benchmark_mode 仅支持 {sorted(ALLOWED_BENCHMARK_MODES)}: {benchmark_mode!r}")
    norm_benchmark = benchmark_mode.strip().lower()

    elderly_rate = _parse_float(
        elderly_beds_per_1000_seniors, "elderly_beds_per_1000_seniors", exclusive_min=0.0
    )
    ov_thresh = _parse_float(overload_threshold, "overload_threshold", exclusive_min=0.0)
    detour = _parse_float(detour_factor, "detour_factor", min_val=1.0)
    snap_tol = _parse_float(snap_tolerance_m, "snap_tolerance_m", exclusive_min=0.0)
    assert elderly_rate is not None and ov_thresh is not None and detour is not None and snap_tol is not None

    requested_categories: list[str] | None = None
    if categories is not None:
        if isinstance(categories, (str, bytes)) or not isinstance(categories, (list, tuple, set)):
            raise ValueError("categories 必须为设施类别名称列表。")
        if len(categories) == 0:
            raise ValueError("categories 不能为空列表。")
        requested_categories = []
        for idx, raw_cat in enumerate(categories):
            if not isinstance(raw_cat, str):
                raise ValueError(f"categories[{idx}] 必须为字符串。")
            c = raw_cat.strip().lower()
            if c not in FACILITY_CATEGORY_SPECS:
                raise ValueError(f"不支持的设施类别: {raw_cat!r}")
            if c not in requested_categories:
                requested_categories.append(c)

    clean_d0_overrides: dict[str, float] = {}
    if catchment_overrides_m is not None:
        if not isinstance(catchment_overrides_m, dict):
            raise ValueError("catchment_overrides_m 必须为字典。")
        for raw_cat, raw_d0 in catchment_overrides_m.items():
            if not isinstance(raw_cat, str) or raw_cat.strip().lower() not in FACILITY_CATEGORY_SPECS:
                raise ValueError(f"catchment_overrides_m 包含未知设施类别: {raw_cat!r}")
            d0_val = _parse_float(raw_d0, f"catchment_overrides_m[{raw_cat}]", exclusive_min=0.0)
            assert d0_val is not None
            clean_d0_overrides[raw_cat.strip().lower()] = d0_val

    # 2. Parse and validate demand zones, facilities, and optional roads upfront
    raw_zones = _extract_records(demand_zones, "demand_zones")
    raw_facs = _extract_records(facilities, "facilities")
    road_wgs_geoms = _extract_road_geometries(roads)
    network_mode = "road_graph" if road_wgs_geoms else "detour_fallback"

    parsed_zones: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_zones):
        geom_wgs = _extract_item_geometry(item, f"demand_zones[{idx}]", _POINT_OR_POLY_KINDS)
        _, z_id_raw = _prop_with_precedence(item, "zone_id", "parcel_id", "parcel_ref")
        if z_id_raw is None:
            _, z_id_raw = _prop_with_precedence(item, "id")
        zone_id = str(z_id_raw).strip() if z_id_raw is not None and str(z_id_raw).strip() else f"zone_{idx + 1}"

        _, raw_pop = _prop_with_precedence(item, "pop_total", "population", "total_pop")
        pop_total = _parse_float(raw_pop, f"demand_zones[{idx}].pop_total", optional=True, min_val=0.0)

        _, raw_06_pop = _prop_with_precedence(item, "age_0_6_pop")
        _, raw_06_pct = _prop_with_precedence(item, "age_0_6_pct")
        _, raw_712_pop = _prop_with_precedence(item, "age_7_12_pop")
        _, raw_712_pct = _prop_with_precedence(item, "age_7_12_pct")
        _, raw_1315_pop = _prop_with_precedence(item, "age_13_15_pop")
        _, raw_1315_pct = _prop_with_precedence(item, "age_13_15_pct")
        _, raw_715_pop = _prop_with_precedence(item, "age_7_15_pop")
        _, raw_715_pct = _prop_with_precedence(item, "age_7_15_pct")
        _, raw_65_pop = _prop_with_precedence(item, "age_65_plus_pop")
        _, raw_65_pct = _prop_with_precedence(item, "age_65_plus_pct", "elderly_65_plus_pct")

        z_rec = {
            "global_idx": idx,
            "zone_id": zone_id,
            "wgs_geom": geom_wgs,
            "pop_total": pop_total,
            "age_0_6_pop": _parse_float(raw_06_pop, f"demand_zones[{idx}].age_0_6_pop", optional=True, min_val=0.0),
            "age_0_6_pct": _parse_float(
                raw_06_pct, f"demand_zones[{idx}].age_0_6_pct", optional=True, min_val=0.0, max_val=100.0
            ),
            "age_7_12_pop": _parse_float(raw_712_pop, f"demand_zones[{idx}].age_7_12_pop", optional=True, min_val=0.0),
            "age_7_12_pct": _parse_float(
                raw_712_pct, f"demand_zones[{idx}].age_7_12_pct", optional=True, min_val=0.0, max_val=100.0
            ),
            "age_13_15_pop": _parse_float(
                raw_1315_pop, f"demand_zones[{idx}].age_13_15_pop", optional=True, min_val=0.0
            ),
            "age_13_15_pct": _parse_float(
                raw_1315_pct, f"demand_zones[{idx}].age_13_15_pct", optional=True, min_val=0.0, max_val=100.0
            ),
            "age_7_15_pop": _parse_float(raw_715_pop, f"demand_zones[{idx}].age_7_15_pop", optional=True, min_val=0.0),
            "age_7_15_pct": _parse_float(
                raw_715_pct, f"demand_zones[{idx}].age_7_15_pct", optional=True, min_val=0.0, max_val=100.0
            ),
            "age_65_plus_pop": _parse_float(
                raw_65_pop, f"demand_zones[{idx}].age_65_plus_pop", optional=True, min_val=0.0
            ),
            "age_65_plus_pct": _parse_float(
                raw_65_pct, f"demand_zones[{idx}].age_65_plus_pct", optional=True, min_val=0.0, max_val=100.0
            ),
        }
        if pop_total is not None:
            for pop_field in ("age_0_6_pop", "age_7_12_pop", "age_13_15_pop", "age_7_15_pop", "age_65_plus_pop"):
                cohort_pop = z_rec[pop_field]
                if cohort_pop is not None and cohort_pop > pop_total + 1e-6:
                    raise ValueError(
                        f"demand_zones[{idx}].{pop_field} ({cohort_pop}) 不得大于 pop_total ({pop_total})。"
                    )
        parsed_zones.append(z_rec)

    parsed_facs: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_facs):
        geom_wgs = _extract_item_geometry(item, f"facilities[{idx}]", _POINT_OR_POLY_KINDS)
        _, f_id_raw = _prop_with_precedence(item, "facility_id", "poi_id")
        if f_id_raw is None:
            _, f_id_raw = _prop_with_precedence(item, "id")
        fac_id = str(f_id_raw).strip() if f_id_raw is not None and str(f_id_raw).strip() else f"fac_{idx + 1}"

        _, name_raw = _prop_with_precedence(item, "name", "title")
        fac_name = str(name_raw).strip()[:120] if name_raw is not None and str(name_raw).strip() else fac_id

        _, cat_raw = _prop_with_precedence(item, "category", "facility_type", "kind", "type")
        if not isinstance(cat_raw, str) or not cat_raw.strip():
            raise ValueError(f"facilities[{idx}].category 不能为空。")
        cat = cat_raw.strip().lower()
        if cat not in FACILITY_CATEGORY_SPECS:
            raise ValueError(f"facilities[{idx}] 设施类别不受支持: {cat_raw!r}")
        spec = FACILITY_CATEGORY_SPECS[cat]

        cap_key, cap_raw = _prop_with_precedence(
            item, "capacity_value", "capacity", *spec["allowed_units"]
        )
        cap_val = _parse_float(cap_raw, f"facilities[{idx}].capacity_value", optional=True, min_val=0.0)

        _, unit_raw = _prop_with_precedence(item, "capacity_unit", "unit")
        if unit_raw is not None:
            if not isinstance(unit_raw, str) or not unit_raw.strip():
                raise ValueError(f"facilities[{idx}].capacity_unit 必须为非空字符串。")
            unit = unit_raw.strip().lower()
            if cap_key in ("seats", "beds", "doctors", "area_m2") and cap_key != unit:
                raise ValueError(
                    f"facilities[{idx}] 显式单位 {unit!r} 与容量字段 {cap_key!r} 不一致。"
                )
        elif cap_key in ("seats", "beds", "doctors", "area_m2"):
            unit = cap_key
        else:
            unit = spec["default_unit"]

        if unit not in spec["allowed_units"]:
            raise ValueError(
                f"facilities[{idx}] 设施类别 {cat} 不支持容量单位 {unit!r}（仅支持 {spec['allowed_units']}）。"
            )

        parsed_facs.append({
            "global_idx": idx,
            "facility_id": fac_id,
            "name": fac_name,
            "category": cat,
            "wgs_geom": geom_wgs,
            "capacity_value": cap_val,
            "capacity_unit": unit,
        })

    # 3. Determine active categories and perform global C3 missing-data check
    if requested_categories is not None:
        eval_categories = list(requested_categories)
    else:
        present = {f["category"] for f in parsed_facs}
        eval_categories = [c for c in CANONICAL_CATEGORIES if c in present]

    global_missing: list[str] = []
    if not parsed_zones:
        global_missing.append("demand_zones")
    elif any(z["pop_total"] is None for z in parsed_zones):
        global_missing.append("pop_total")
    if not parsed_facs:
        global_missing.append("facilities")

    if global_missing:
        geom_pool = [z["wgs_geom"] for z in parsed_zones] + [f["wgs_geom"] for f in parsed_facs] + road_wgs_geoms
        crs_str: str | None = None
        if geom_pool:
            plane_tmp = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=norm_crs)
            crs_str = plane_tmp.dst.to_string()
        total_pop_opt = (
            round(sum(z["pop_total"] for z in parsed_zones if z["pop_total"] is not None), 2)
            if parsed_zones and all(z["pop_total"] is not None for z in parsed_zones)
            else None
        )
        return {
            "operator_rev": FACILITY_E2SFCA_REV,
            "analysis_crs": crs_str,
            "status": "insufficient_data",
            "overall_status": "insufficient_data",
            "reason_code": "MISSING_DEMOGRAPHIC_OR_CAPACITY_DATA",
            "network_mode": network_mode,
            "detour_factor": detour,
            "snap_tolerance_m": snap_tol,
            "overload_threshold": ov_thresh,
            "benchmark_mode": norm_benchmark,
            "evaluated_categories": eval_categories,
            "categories": {},
            "overloaded_facility_ids": [],
            "deficit_parcel_ids": [],
            "supply_demand_ratio": None,
            "additional_capacity_needed": None,
            "additional_capacity_by_category": {},
            "summary": {
                "demand_zone_count": len(parsed_zones),
                "facility_count": len(parsed_facs),
                "total_population": total_pop_opt,
                "categories_ok": 0,
                "categories_blocked": 0,
                "categories_insufficient_data": len(eval_categories),
                "overloaded_facility_count": 0,
                "deficit_parcel_count": 0,
            },
            "violations": [],
            "missing_inputs": _dedup_list(global_missing),
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    # 4. Build unified metric CRS plane & optional walking road graph
    geom_pool_all: list[BaseGeometry] = (
        [z["wgs_geom"] for z in parsed_zones] + [f["wgs_geom"] for f in parsed_facs] + road_wgs_geoms
    )
    plane = build_analysis_plane(geom_pool_all, crs="EPSG:4326", analysis_crs=norm_crs)

    zone_proj_geoms = [_ensure_valid(plane.project(z["wgs_geom"])) for z in parsed_zones]
    zone_pts = [g.centroid for g in zone_proj_geoms]
    fac_proj_geoms = [_ensure_valid(plane.project(f["wgs_geom"])) for f in parsed_facs]
    fac_pts = [g.centroid for g in fac_proj_geoms]

    road_graph: nx.Graph | None = None
    if network_mode == "road_graph":
        road_proj_geoms = [_ensure_valid(plane.project(g)) for g in road_wgs_geoms]
        road_graph = _build_walking_road_graph(
            road_proj_geoms,
            zone_pts,
            fac_pts,
            snap_tolerance_m=snap_tol,
        )

    # 5. Evaluate each category via Gaussian E2SFCA
    categories_out: dict[str, dict[str, Any]] = {}
    all_overloaded: list[str] = []
    all_deficits: list[str] = []
    all_missing: list[str] = []
    violations: list[dict[str, Any]] = []
    overlay_features: list[dict[str, Any]] = []
    additional_by_cat: dict[str, int | float | None] = {}

    for cat in eval_categories:
        spec = FACILITY_CATEGORY_SPECS[cat]
        d0_m = clean_d0_overrides.get(cat, float(spec["d0_m"]))
        cat_facs = [f for f in parsed_facs if f["category"] == cat]

        # Validate consistent capacity units within category (notably community_health doctors vs area_m2)
        if cat_facs:
            distinct_units = {f["capacity_unit"] for f in cat_facs}
            if len(distinct_units) > 1:
                raise ValueError(
                    f"MIXED_CAPACITY_UNITS: 设施类别 {cat} 内混用了不同容量单位 {sorted(distinct_units)}。"
                )
            cat_unit = next(iter(distinct_units))
        else:
            cat_unit = spec["default_unit"]

        # Resolve statutory threshold for this category
        if cat == "kindergarten":
            threshold = (
                KINDERGARTEN_PER_1000_SEATS / 1000.0 if norm_benchmark == "per_1000_pop" else 1.0
            )
            cohort_label = "pop_total" if norm_benchmark == "per_1000_pop" else "age_0_6"
        elif cat == "elderly_care":
            threshold = elderly_rate / 1000.0
            cohort_label = "age_65_plus"
        elif cat == "community_health":
            threshold = (
                COMMUNITY_HEALTH_AREA_M2_PER_CAPITA
                if cat_unit == "area_m2"
                else COMMUNITY_HEALTH_DOCTORS_PER_CAPITA
            )
            cohort_label = "pop_total"
        elif cat == "primary_school":
            threshold = 1.0
            cohort_label = "age_7_12"
        elif cat == "middle_school":
            threshold = 1.0
            cohort_label = "age_13_15"
        else:
            threshold = float(spec["threshold"])
            cohort_label = str(spec["cohort"])

        # Strict C3 check per category: missing facilities, missing capacities, or missing age cohort
        cat_missing: list[str] = []
        if not cat_facs:
            cat_missing.append(f"{cat}.facilities")
        if any(f["capacity_value"] is None for f in cat_facs):
            cat_missing.append(f"{cat}.capacity_value")

        zone_target_pops: list[float] = []
        formulas_used: list[str] = []
        for z in parsed_zones:
            t_pop, formula, miss_key = _resolve_zone_cohort_pop(z, cat, benchmark_mode=norm_benchmark)
            if miss_key is not None or t_pop is None:
                cat_missing.append(miss_key or f"{cat}.target_population")
            else:
                zone_target_pops.append(float(t_pop))
                if formula is not None and formula not in formulas_used:
                    formulas_used.append(formula)

        if cat_missing:
            dedup_cat_missing = _dedup_list(cat_missing)
            all_missing.extend(dedup_cat_missing)
            additional_by_cat[cat] = None
            categories_out[cat] = {
                "category": cat,
                "status": "insufficient_data",
                "reason_code": "MISSING_DEMOGRAPHIC_OR_CAPACITY_DATA",
                "d0_m": round(d0_m, 2),
                "target_cohort": cohort_label,
                "cohort_formula": " | ".join(formulas_used) if formulas_used else None,
                "capacity_unit": cat_unit,
                "statutory_threshold": round(threshold, 6),
                "benchmark_basis": spec["benchmark_basis"],
                "network_mode": network_mode,
                "facility_count": len(cat_facs),
                "total_target_population": None,
                "total_required_capacity": None,
                "total_supplied_capacity": None,
                "walking_coverage_pct": None,
                "supply_demand_ratio": None,
                "mean_accessibility_score": None,
                "mean_adequacy_ratio": None,
                "overloaded_facility_ids": [],
                "deficit_parcel_ids": [],
                "additional_capacity_needed": None,
                "system_shortfall_capacity": None,
                "uncovered_pocket_shortfall_capacity": None,
                "facilities": [],
                "zones": [],
                "missing_inputs": dedup_cat_missing,
            }
            continue

        # Build distance matrix d[zi][fj] and Gaussian decay weight matrix w[zi][fj]
        n_zones = len(parsed_zones)
        n_facs = len(cat_facs)
        dist_mat: list[list[float]] = [[math.inf] * n_facs for _ in range(n_zones)]
        weight_mat: list[list[float]] = [[0.0] * n_facs for _ in range(n_zones)]

        if network_mode == "road_graph":
            assert road_graph is not None
            diag_cutoff = max(d0_m * 5.0, 5000.0)
            for fj, fac in enumerate(cat_facs):
                f_node = ("f", fac["global_idx"])
                if f_node not in road_graph:
                    continue
                lengths = nx.single_source_dijkstra_path_length(
                    road_graph, f_node, cutoff=diag_cutoff, weight="weight"
                )
                for zi, z in enumerate(parsed_zones):
                    z_node = ("z", z["global_idx"])
                    if z_node in lengths:
                        d_ij = float(lengths[z_node])
                        dist_mat[zi][fj] = d_ij
                        if d_ij < d0_m - 1e-9:
                            weight_mat[zi][fj] = gaussian_decay_weight(d_ij, d0_m)
        else:
            for zi in range(n_zones):
                z_pt = zone_pts[zi]
                for fj, fac in enumerate(cat_facs):
                    f_pt = fac_pts[fac["global_idx"]]
                    d_ij = float(z_pt.distance(f_pt)) * detour
                    dist_mat[zi][fj] = d_ij
                    if d_ij < d0_m - 1e-9:
                        weight_mat[zi][fj] = gaussian_decay_weight(d_ij, d0_m)

        # Step 1: E2SFCA facility supply-to-demand ratio R_j and catchment-conserving load ratio
        capacities = [float(fac["capacity_value"]) for fac in cat_facs]
        weighted_demands: list[float] = [0.0] * n_facs
        r_ratios: list[float | None] = [None] * n_facs
        for fj in range(n_facs):
            d_j = sum(zone_target_pops[zi] * weight_mat[zi][fj] for zi in range(n_zones))
            weighted_demands[fj] = d_j
            if d_j > 1e-12:
                r_ratios[fj] = capacities[fj] / d_j

        # Supply-weighted Gaussian Huff allocation conserves total catchment population across
        # reachable facilities so a single overloaded facility at 400m (d0=500m) bears all 100%
        # of its captive catchment rather than losing demand to distance decay, while co-located
        # adequate facilities do not double-count the same residents.
        allocated_demands: list[float] = [0.0] * n_facs
        for zi in range(n_zones):
            p_i = zone_target_pops[zi]
            if p_i <= 1e-12:
                continue
            w_row = weight_mat[zi]
            w_sum = sum(w_row)
            if w_sum <= 1e-12:
                continue
            sw_sum = sum(capacities[fj] * w_row[fj] for fj in range(n_facs) if w_row[fj] > 0.0)
            for fj in range(n_facs):
                w_ij = w_row[fj]
                if w_ij <= 0.0:
                    continue
                share = (capacities[fj] * w_ij / sw_sum) if sw_sum > 1e-12 else (w_ij / w_sum)
                allocated_demands[fj] += p_i * share

        overloaded_ids: list[str] = []
        facility_records: list[dict[str, Any]] = []
        for fj, fac in enumerate(cat_facs):
            s_j = capacities[fj]
            eff_req_cap_j = allocated_demands[fj] * threshold
            if s_j > 1e-12:
                load_ratio_j: float | None = eff_req_cap_j / s_j
                is_overloaded = load_ratio_j > ov_thresh + 1e-9
            else:
                load_ratio_j = None
                is_overloaded = eff_req_cap_j > 1e-9

            if is_overloaded:
                overloaded_ids.append(fac["facility_id"])

            fac_rec = {
                "facility_id": fac["facility_id"],
                "name": fac["name"],
                "category": cat,
                "capacity_value": round(s_j, 4),
                "capacity_unit": cat_unit,
                "weighted_demand": round(weighted_demands[fj], 4),
                "allocated_demand": round(allocated_demands[fj], 4),
                "effective_demand_capacity": round(eff_req_cap_j, 4),
                "supply_demand_ratio_r_j": round(r_ratios[fj], 6) if r_ratios[fj] is not None else None,
                "load_ratio": round(load_ratio_j, 4) if load_ratio_j is not None else None,
                "is_overloaded": is_overloaded,
                "status": "OVERLOADED" if is_overloaded else "ADEQUATE",
            }
            facility_records.append(fac_rec)

            fac_gj = safe_geojson_output(plane, fac_proj_geoms[fac["global_idx"]])
            if fac_gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": fac_gj,
                    "properties": {
                        "layer": "facility_overloaded" if is_overloaded else "facility_adequate",
                        "facility_id": fac["facility_id"],
                        "name": fac["name"],
                        "category": cat,
                        "capacity_unit": cat_unit,
                        "capacity_value": round(s_j, 4),
                        "effective_demand_capacity": round(eff_req_cap_j, 4),
                        "load_ratio": round(load_ratio_j, 4) if load_ratio_j is not None else None,
                        "supply_demand_ratio_r_j": (
                            round(r_ratios[fj], 6) if r_ratios[fj] is not None else None
                        ),
                        "is_overloaded": is_overloaded,
                    },
                })

        # Step 2: Residential accessibility score A_i and zone adequacy
        deficit_ids: list[str] = []
        zone_records: list[dict[str, Any]] = []
        a_scores: list[float] = [0.0] * n_zones
        within_catchment_flags: list[bool] = [False] * n_zones
        deficit_shortfall_raw = 0.0
        uncovered_shortfall_raw = 0.0

        for zi, z in enumerate(parsed_zones):
            p_i = zone_target_pops[zi]
            a_i = sum(
                (r_ratios[fj] or 0.0) * weight_mat[zi][fj]
                for fj in range(n_facs)
                if r_ratios[fj] is not None and weight_mat[zi][fj] > 0.0
            )
            a_scores[zi] = a_i
            adequacy_i = a_i / threshold

            finite_dists = [dist_mat[zi][fj] for fj in range(n_facs) if math.isfinite(dist_mat[zi][fj])]
            nearest_d = min(finite_dists) if finite_dists else None
            within_cat = bool(sum(weight_mat[zi]) > 1e-12)
            within_catchment_flags[zi] = within_cat

            has_demand = p_i > 1e-9
            is_deficit = bool(has_demand and adequacy_i < 1.0 - 1e-6)
            raw_z_shortfall = max(0.0, (threshold - a_i) * p_i) if is_deficit else 0.0
            if is_deficit:
                deficit_ids.append(z["zone_id"])
                deficit_shortfall_raw += raw_z_shortfall
            if has_demand and not within_cat:
                uncovered_shortfall_raw += p_i * threshold

            z_shortfall_fmt = _format_capacity_shortfall(raw_z_shortfall, cat_unit)
            zone_records.append({
                "zone_id": z["zone_id"],
                "pop_total": round(float(z["pop_total"]), 2),
                "target_population": round(p_i, 4),
                "nearest_distance_m": round(nearest_d, 2) if nearest_d is not None else None,
                "within_catchment": within_cat,
                "accessibility_score": round(a_i, 6),
                "adequacy_ratio": round(adequacy_i, 4),
                "is_deficit": is_deficit,
                "shortfall_capacity": z_shortfall_fmt,
            })

            if is_deficit:
                z_gj = safe_geojson_output(plane, zone_proj_geoms[zi])
                if z_gj is not None:
                    overlay_features.append({
                        "type": "Feature",
                        "geometry": z_gj,
                        "properties": {
                            "layer": "e2sfca_deficit",
                            "zone_id": z["zone_id"],
                            "category": cat,
                            "capacity_unit": cat_unit,
                            "target_population": round(p_i, 2),
                            "nearest_distance_m": round(nearest_d, 2) if nearest_d is not None else None,
                            "within_catchment": within_cat,
                            "accessibility_score": round(a_i, 6),
                            "adequacy_ratio": round(adequacy_i, 4),
                            "shortfall_capacity": z_shortfall_fmt,
                        },
                    })

        # Category-level rollup metrics
        total_target_pop = sum(zone_target_pops)
        total_req_cap = total_target_pop * threshold
        total_sup_cap = sum(capacities)
        covered_pop = sum(zone_target_pops[zi] for zi in range(n_zones) if within_catchment_flags[zi])

        walking_cov_pct = (
            round((covered_pop / total_target_pop) * 100.0, 2) if total_target_pop > 1e-9 else None
        )
        sd_ratio = round(total_sup_cap / total_req_cap, 4) if total_req_cap > 1e-9 else None
        mean_acc = (
            round(sum(zone_target_pops[zi] * a_scores[zi] for zi in range(n_zones)) / total_target_pop, 6)
            if total_target_pop > 1e-9
            else None
        )
        mean_adeq = round(mean_acc / threshold, 4) if mean_acc is not None else None

        system_shortfall_raw = max(0.0, total_req_cap - total_sup_cap)
        system_shortfall_fmt = _format_capacity_shortfall(system_shortfall_raw, cat_unit)
        uncovered_shortfall_fmt = _format_capacity_shortfall(uncovered_shortfall_raw, cat_unit)
        additional_raw = max(system_shortfall_raw, uncovered_shortfall_raw, deficit_shortfall_raw)
        additional_needed = _format_capacity_shortfall(additional_raw, cat_unit)

        dedup_ov = _dedup_list(overloaded_ids)
        dedup_def = _dedup_list(deficit_ids)
        all_overloaded.extend(dedup_ov)
        all_deficits.extend(dedup_def)
        additional_by_cat[cat] = additional_needed

        if dedup_ov or dedup_def or additional_needed > 0:
            cat_status = "blocked"
            cat_reason = "FACILITY_CAPACITY_OVERLOADED" if dedup_ov else "FACILITY_ACCESSIBILITY_DEFICIT"
            violations.append({
                "domain": "facility_e2sfca",
                "category": cat,
                "code": cat_reason,
                "message": (
                    f"{cat} 存在供需失衡：过载设施 {len(dedup_ov)} 处，缺口居住区 {len(dedup_def)} 处，"
                    f"需新增容量 {additional_needed} {cat_unit}。"
                ),
                "overloaded_facility_ids": dedup_ov,
                "deficit_parcel_ids": dedup_def,
                "additional_capacity_needed": additional_needed,
                "capacity_unit": cat_unit,
            })
        else:
            cat_status = "ok"
            cat_reason = "OK"

        categories_out[cat] = {
            "category": cat,
            "status": cat_status,
            "reason_code": cat_reason,
            "d0_m": round(d0_m, 2),
            "target_cohort": cohort_label,
            "cohort_formula": " | ".join(formulas_used) if formulas_used else None,
            "capacity_unit": cat_unit,
            "statutory_threshold": round(threshold, 6),
            "benchmark_basis": spec["benchmark_basis"],
            "network_mode": network_mode,
            "facility_count": len(cat_facs),
            "total_target_population": round(total_target_pop, 4),
            "total_required_capacity": round(total_req_cap, 4),
            "total_supplied_capacity": round(total_sup_cap, 4),
            "walking_coverage_pct": walking_cov_pct,
            "supply_demand_ratio": sd_ratio,
            "mean_accessibility_score": mean_acc,
            "mean_adequacy_ratio": mean_adeq,
            "overloaded_facility_ids": dedup_ov,
            "deficit_parcel_ids": dedup_def,
            "additional_capacity_needed": additional_needed,
            "system_shortfall_capacity": system_shortfall_fmt,
            "uncovered_pocket_shortfall_capacity": uncovered_shortfall_fmt,
            "facilities": facility_records,
            "zones": zone_records,
            "missing_inputs": [],
        }

    # 6. Overall rollup (precedence: blocked > insufficient_data > ok)
    blocked_cats = [categories_out[c] for c in eval_categories if categories_out[c]["status"] == "blocked"]
    insuff_cats = [
        categories_out[c] for c in eval_categories if categories_out[c]["status"] == "insufficient_data"
    ]
    ok_cats = [categories_out[c] for c in eval_categories if categories_out[c]["status"] == "ok"]

    if blocked_cats:
        overall_status = "blocked"
        reason_code = (
            "FACILITY_CAPACITY_OVERLOADED"
            if any(c["reason_code"] == "FACILITY_CAPACITY_OVERLOADED" for c in blocked_cats)
            else "FACILITY_ACCESSIBILITY_DEFICIT"
        )
    elif insuff_cats or not eval_categories:
        overall_status = "insufficient_data"
        reason_code = "MISSING_DEMOGRAPHIC_OR_CAPACITY_DATA"
    else:
        overall_status = "ok"
        reason_code = "OK"

    valid_cats = [categories_out[c] for c in eval_categories if categories_out[c]["status"] != "insufficient_data"]
    valid_ratios = [c["supply_demand_ratio"] for c in valid_cats if c["supply_demand_ratio"] is not None]
    top_sd_ratio: float | None = None
    if len(valid_cats) == 1:
        top_sd_ratio = valid_cats[0]["supply_demand_ratio"]
    elif valid_ratios:
        top_sd_ratio = min(valid_ratios)

    top_additional: int | float | None = None
    if len(valid_cats) == 1:
        top_additional = valid_cats[0]["additional_capacity_needed"]
    elif len(valid_cats) > 1:
        needs = [c["additional_capacity_needed"] for c in valid_cats]
        units = {c["capacity_unit"] for c in valid_cats}
        if all(n == 0 for n in needs):
            top_additional = 0
        elif len(units) == 1:
            unit_single = next(iter(units))
            total_add = sum(float(n or 0.0) for n in needs)
            top_additional = int(round(total_add)) if unit_single in _DISCRETE_UNITS else round(total_add, 2)
        else:
            top_additional = None

    dedup_overloaded = _dedup_list(all_overloaded)
    dedup_deficits = _dedup_list(all_deficits)
    total_pop_all = round(sum(float(z["pop_total"]) for z in parsed_zones), 2)

    return {
        "operator_rev": FACILITY_E2SFCA_REV,
        "analysis_crs": plane.dst.to_string(),
        "status": overall_status,
        "overall_status": overall_status,
        "reason_code": reason_code,
        "network_mode": network_mode,
        "detour_factor": detour,
        "snap_tolerance_m": snap_tol,
        "overload_threshold": ov_thresh,
        "benchmark_mode": norm_benchmark,
        "evaluated_categories": eval_categories,
        "categories": categories_out,
        "overloaded_facility_ids": dedup_overloaded,
        "deficit_parcel_ids": dedup_deficits,
        "supply_demand_ratio": top_sd_ratio,
        "additional_capacity_needed": top_additional,
        "additional_capacity_by_category": additional_by_cat,
        "summary": {
            "demand_zone_count": len(parsed_zones),
            "facility_count": len(parsed_facs),
            "total_population": total_pop_all,
            "categories_ok": len(ok_cats),
            "categories_blocked": len(blocked_cats),
            "categories_insufficient_data": len(insuff_cats),
            "overloaded_facility_count": len(dedup_overloaded),
            "deficit_parcel_count": len(dedup_deficits),
        },
        "violations": violations,
        "missing_inputs": _dedup_list(all_missing),
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# DuckDB Persistence: HealthCheckAssessmentStore (<project_dir>/harness-proposals.duckdb)
# ---------------------------------------------------------------------------
def _safe_json_dict(raw: Any) -> dict[str, Any]:
    """Decode a persisted JSON object column safely into a dict, returning {} on corrupt/non-dict data."""
    if not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _parse_store_limit(limit: Any) -> int:
    """Strictly validate list_assessments limit: reject bool, non-int floats, NaN/Inf, bad strings, <= 0."""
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
        if not s or not (s.isascii() and s.isdigit()):
            raise StoreError("INVALID_LIMIT", status_code=400)
        iv = int(s)
    else:
        raise StoreError("INVALID_LIMIT", status_code=400)
    if iv <= 0:
        raise StoreError("INVALID_LIMIT", status_code=400)
    return min(100, iv)


def _validate_assessment_kind(kind: Any) -> str:
    if not isinstance(kind, str) or kind.strip().lower() not in ALLOWED_ASSESSMENT_KINDS:
        raise StoreError("INVALID_ASSESSMENT_KIND", status_code=400)
    return kind.strip().lower()


def _init_health_assessment_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS health_check_assessments (
            project_id VARCHAR NOT NULL,
            assessment_id VARCHAR NOT NULL,
            assessment_kind VARCHAR NOT NULL,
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
            seq_no BIGINT NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, assessment_id)
        )
    """)


class HealthCheckAssessmentStore:
    """Persists L6-D E2SFCA assessments and consolidated Urban Health Check scorecards strictly
    inside `<project_dir>/harness-proposals.duckdb` (`health_check_assessments`).

    All read methods (`get_assessment`, `list_assessments`, `get_latest_assessment`) strictly
    guard on `path.exists()`, open DuckDB with `read_only=True`, and verify `_table_exists_ro`,
    guaranteeing 0-byte SHA-256 read immutability.
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_summary(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "assessment_id": row[1],
            "assessment_kind": row[2],
            "title": row[3],
            "status": row[4],
            "reason_code": row[5],
            "operator_rev": row[6],
            "analysis_crs": row[7],
            "boundary_revision": row[8],
            "project_version": row[9],
            "note": row[10],
            "result": _safe_json_dict(row[11]),
            "result_digest": row[12],
            "created_at": row[13],
        }

    @staticmethod
    def _row_to_detail(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "assessment_id": row[1],
            "assessment_kind": row[2],
            "title": row[3],
            "status": row[4],
            "reason_code": row[5],
            "operator_rev": row[6],
            "analysis_crs": row[7],
            "boundary_revision": row[8],
            "project_version": row[9],
            "note": row[10],
            "request": _safe_json_dict(row[11]),
            "result": _safe_json_dict(row[12]),
            "result_digest": row[13],
            "created_at": row[14],
        }

    def save_assessment(
        self,
        *,
        assessment_kind: str = "facility_e2sfca",
        request_payload: dict[str, Any],
        result: dict[str, Any],
        assessment_id: str | None = None,
        title: str | None = None,
        boundary_revision: str | None = None,
        project_version: int | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        clean_kind = _validate_assessment_kind(assessment_kind)
        if not isinstance(request_payload, dict):
            raise StoreError("INVALID_REQUEST_PAYLOAD")
        if not isinstance(result, dict):
            raise StoreError("INVALID_RESULT_PAYLOAD")
        if project_version is not None and (
            isinstance(project_version, bool)
            or not isinstance(project_version, int)
            or project_version < 0
            or project_version > (2**63 - 1)
        ):
            raise StoreError("INVALID_PROJECT_VERSION", status_code=400)
        if boundary_revision is not None and not isinstance(boundary_revision, str):
            raise StoreError("INVALID_BOUNDARY_REVISION")

        clean_id = (
            _check_ref(assessment_id, "INVALID_ASSESSMENT_ID")
            if assessment_id is not None
            else f"hca_{uuid4().hex[:12]}"
        )
        default_title = _DEFAULT_ASSESSMENT_TITLES.get(clean_kind, "动态城乡体检评估")
        raw_title = title if title is not None else request_payload.get("title")
        clean_title = (str(raw_title).strip()[:120] if raw_title is not None else "") or default_title
        status = str(result.get("overall_status") or result.get("status") or "insufficient_data")[:32]
        reason_code = str(result.get("reason_code") or "")[:64]
        op_rev = str(result.get("operator_rev") or FACILITY_E2SFCA_REV)[:48]
        clean_note = (str(note).strip()[:500] or None) if note is not None else None
        raw_crs = result.get("analysis_crs")
        clean_crs = str(raw_crs).strip()[:64] if raw_crs is not None and str(raw_crs).strip() else None
        req_json = _encode(request_payload)
        res_json = _encode(result)
        res_digest = _digest(result)
        now = _now_iso()

        with _DB_LOCK:
            path = _db_path(self.folder)
            self.folder.mkdir(parents=True, exist_ok=True)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_health_assessment_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    seq_row = db.execute(
                        "SELECT COALESCE(MAX(seq_no), 0) + 1 FROM health_check_assessments WHERE project_id = ?",
                        [self.project_id],
                    ).fetchone()
                    next_seq = int(seq_row[0]) if seq_row and seq_row[0] is not None else 1
                    db.execute(
                        """
                        INSERT INTO health_check_assessments(
                            project_id, assessment_id, assessment_kind, title, status, reason_code,
                            operator_rev, analysis_crs, boundary_revision, project_version, note,
                            request_json, result_json, result_digest, seq_no, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            clean_id,
                            clean_kind,
                            clean_title,
                            status,
                            reason_code,
                            op_rev,
                            clean_crs,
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
                    raise StoreError("DUPLICATE_ASSESSMENT_ID", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "project_id": self.project_id,
            "assessment_id": clean_id,
            "assessment_kind": clean_kind,
            "title": clean_title,
            "status": status,
            "reason_code": reason_code,
            "operator_rev": op_rev,
            "result_digest": res_digest,
            "created_at": now,
        }

    def get_assessment(self, assessment_id: str) -> dict[str, Any] | None:
        clean_id = _check_ref(assessment_id, "INVALID_ASSESSMENT_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "health_check_assessments"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, assessment_id, assessment_kind, title, status, reason_code,
                           operator_rev, analysis_crs, boundary_revision, project_version, note,
                           request_json, result_json, result_digest, created_at
                    FROM health_check_assessments
                    WHERE project_id = ? AND assessment_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                if row is None:
                    return None
                return self._row_to_detail(row)

    def list_assessments(
        self,
        *,
        assessment_kind: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        cap = _parse_store_limit(limit)
        clean_kind = _validate_assessment_kind(assessment_kind) if assessment_kind is not None else None
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "health_check_assessments"):
                    return []
                if clean_kind is not None:
                    rows = db.execute(
                        """
                        SELECT project_id, assessment_id, assessment_kind, title, status, reason_code,
                               operator_rev, analysis_crs, boundary_revision, project_version, note,
                               result_json, result_digest, created_at
                        FROM health_check_assessments
                        WHERE project_id = ? AND assessment_kind = ?
                        ORDER BY created_at DESC, seq_no DESC, assessment_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, clean_kind, cap],
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT project_id, assessment_id, assessment_kind, title, status, reason_code,
                               operator_rev, analysis_crs, boundary_revision, project_version, note,
                               result_json, result_digest, created_at
                        FROM health_check_assessments
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, assessment_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, cap],
                    ).fetchall()
                return [self._row_to_summary(row) for row in rows]

    def get_latest_assessment(self, *, assessment_kind: str | None = None) -> dict[str, Any] | None:
        clean_kind = _validate_assessment_kind(assessment_kind) if assessment_kind is not None else None
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "health_check_assessments"):
                    return None
                if clean_kind is not None:
                    row = db.execute(
                        """
                        SELECT project_id, assessment_id, assessment_kind, title, status, reason_code,
                               operator_rev, analysis_crs, boundary_revision, project_version, note,
                               request_json, result_json, result_digest, created_at
                        FROM health_check_assessments
                        WHERE project_id = ? AND assessment_kind = ?
                        ORDER BY created_at DESC, seq_no DESC, assessment_id DESC
                        LIMIT 1
                        """,
                        [self.project_id, clean_kind],
                    ).fetchone()
                else:
                    row = db.execute(
                        """
                        SELECT project_id, assessment_id, assessment_kind, title, status, reason_code,
                               operator_rev, analysis_crs, boundary_revision, project_version, note,
                               request_json, result_json, result_digest, created_at
                        FROM health_check_assessments
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, assessment_id DESC
                        LIMIT 1
                        """,
                        [self.project_id],
                    ).fetchone()
                if row is None:
                    return None
                return self._row_to_detail(row)
