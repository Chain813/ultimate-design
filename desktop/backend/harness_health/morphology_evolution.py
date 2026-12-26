"""Multi-Epoch Historical Urban Morphology Evolution Analyzer & Snapshot Store (L6-D).

Standards basis:
- China Urban Physical Examination Evaluation Regulations (《国土空间规划城市体检评估规程》2025)
  historic urban fabric preservation, building grain coarsening audit, and street-network grain tracking.

Hard invariants:
- Pure CPU deterministic computation on ONE shared metric `build_analysis_plane` using
  Shapely 2 `STRtree` exact 1-to-1 best-IoU building matching, NetworkX road intersection
  topology, and optional lazy `momepy` shape enrichment.
- Strict C3 missing-data honesty:
  - Fewer than 2 distinct `epoch_year` snapshots strictly returns `status="insufficient_data"`
    (`INSUFFICIENT_EPOCH_SNAPSHOTS`, `missing_inputs=["at_least_two_epoch_snapshots"]`).
    NEVER fabricates historical buildings.
  - Missing `parcel_boundary` -> `building_coverage_delta_pct=None`;
    missing building `height_m`/`floors` -> `mean_height_drift_m=None`;
    missing `roads` -> `road_intersection_density_delta=None`.
- `MorphologyEpochStore` persists `morphology_epoch_snapshots` exclusively inside
  `<project_dir>/harness-proposals.duckdb` using `_DB_LOCK`, `_DB_CONFIG`, `_safe_rollback`,
  409 duplicate `(project_id, epoch_year)` / `epoch_id` guards, and strictly `read_only=True`
  + `_table_exists_ro` on reads (0-byte SHA-256 read immutability).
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
import numpy as np
from shapely import GEOSException, STRtree, force_2d, make_valid, minimum_bounding_radius
from shapely.geometry import LineString, Point, shape
from shapely.ops import snap as shapely_snap, unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _now_iso,
    _num,
    build_analysis_plane,
    safe_geojson_output,
)
from desktop.backend.harness_planning.conditions_ledger import _safe_rollback, _table_exists_ro
from desktop.backend.harness_sp1.store import (
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _encode,
    _init_tables,
)

MORPHOLOGY_EVOLUTION_REV = "l6d-morphology-evolution.v1"

MIN_EPOCH_YEAR = 1800
MAX_EPOCH_YEAR = 2100
PERSISTED_IOU_THRESHOLD = 0.65
MODIFIED_IOU_THRESHOLD = 0.25
DEFAULT_FLOOR_HEIGHT_M = 3.0
ROAD_SNAP_TOLERANCE_M = 1.0

_POLY_KINDS = ("Polygon", "MultiPolygon")
_LINE_KINDS = ("LineString", "MultiLineString")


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
    geom = _ensure_valid(geom)
    if geom is None or geom.is_empty:
        return None
    polys = [p for p in _iter_polygons(geom) if float(p.area) > 0.0]
    if not polys:
        return None
    return _ensure_valid(unary_union(polys)) if len(polys) > 1 else polys[0]


def _iter_linestrings(geom: Any) -> list[Any]:
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "LineString":
        return [geom] if float(geom.length) > 1e-6 else []
    if geom.geom_type == "MultiLineString":
        return [g for g in geom.geoms if not g.is_empty and float(g.length) > 1e-6]
    if geom.geom_type == "GeometryCollection":
        out: list[Any] = []
        for sub in geom.geoms:
            out.extend(_iter_linestrings(sub))
        return out
    return []


def _check_finite_coords(coords: Any) -> None:
    """Recursively verify GeoJSON coordinates contain only finite numeric values (no bool/NaN/Inf)."""
    if not isinstance(coords, (list, tuple)) or not coords:
        raise ValueError("INVALID_GEOMETRY")
    first = coords[0]
    if isinstance(first, (list, tuple)):
        for sub in coords:
            _check_finite_coords(sub)
    else:
        if len(coords) < 2 or not all(_num(v) for v in coords[:2]):
            raise ValueError("NON_FINITE_COORDINATES")


def _parse_single_local_geom(
    raw: Any,
    *,
    allowed_kinds: tuple[str, ...],
    repair_polygons: bool,
) -> list[Any]:
    if not isinstance(raw, dict):
        raise ValueError("INVALID_GEOMETRY")
    geom_dict = raw.get("geometry") if raw.get("type") == "Feature" else raw
    if not isinstance(geom_dict, dict):
        raise ValueError("INVALID_GEOMETRY")
    gtype = geom_dict.get("type")
    if gtype not in allowed_kinds:
        raise ValueError("INVALID_GEOMETRY_TYPE")
    _check_finite_coords(geom_dict.get("coordinates"))
    if gtype in ("Polygon", "MultiPolygon"):
        coords = geom_dict.get("coordinates")
        parts = [coords] if gtype == "Polygon" else coords
        for part in parts:
            if not isinstance(part, (list, tuple)) or not part:
                raise ValueError("INVALID_GEOMETRY")
            for ring in part:
                if not isinstance(ring, (list, tuple)) or len(ring) < 4 or tuple(ring[0][:2]) != tuple(ring[-1][:2]):
                    raise ValueError("INVALID_POLYGON_RING")
    try:
        geom = force_2d(shape(geom_dict))
    except (TypeError, ValueError, KeyError, GEOSException) as exc:
        raise ValueError("INVALID_GEOMETRY") from exc

    if geom.is_empty:
        if repair_polygons:
            raise ValueError("INVALID_GEOMETRY")
        return []
    if not all(math.isfinite(v) for v in geom.bounds):
        raise ValueError("NON_FINITE_COORDINATES")

    if repair_polygons:
        repaired = _extract_polygonal(geom)
        if repaired is None:
            raise ValueError("INVALID_GEOMETRY")
        return [repaired]

    return _iter_linestrings(geom)


def _parse_local_geometries(
    raw: Any,
    *,
    allowed_kinds: tuple[str, ...],
    repair_polygons: bool,
) -> list[Any]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        out: list[Any] = []
        for item in raw:
            out.extend(
                _parse_local_geometries(
                    item,
                    allowed_kinds=allowed_kinds,
                    repair_polygons=repair_polygons,
                )
            )
        return out
    if isinstance(raw, dict) and raw.get("type") == "FeatureCollection":
        feats = raw.get("features")
        if not isinstance(feats, (list, tuple)):
            raise ValueError("INVALID_FEATURE_COLLECTION")
        out_fc: list[Any] = []
        for feat in feats:
            out_fc.extend(
                _parse_local_geometries(
                    feat,
                    allowed_kinds=allowed_kinds,
                    repair_polygons=repair_polygons,
                )
            )
        return out_fc
    return _parse_single_local_geom(
        raw,
        allowed_kinds=allowed_kinds,
        repair_polygons=repair_polygons,
    )


def _validate_epoch_year(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"INVALID_EPOCH_YEAR: epoch_year 必须为整数，收到 {raw!r}。")
    if not (MIN_EPOCH_YEAR <= raw <= MAX_EPOCH_YEAR):
        raise ValueError(
            f"INVALID_EPOCH_YEAR: epoch_year 必须位于 [{MIN_EPOCH_YEAR}, {MAX_EPOCH_YEAR}]，收到 {raw}。"
        )
    return raw


def _extract_building_height(merged: dict[str, Any], *, ctx: str) -> float | None:
    for hk in ("height_m", "height"):
        if hk in merged and merged[hk] is not None and merged[hk] != "":
            val = merged[hk]
            if not _num(val) or float(val) <= 0.0:
                raise ValueError(f"INVALID_BUILDING_HEIGHT: {ctx}.{hk} 必须为正有限数值。")
            return float(val)
    if "floors" in merged and merged["floors"] is not None and merged["floors"] != "":
        val = merged["floors"]
        if not _num(val) or float(val) <= 0.0:
            raise ValueError(f"INVALID_BUILDING_FLOORS: {ctx}.floors 必须为正有限数值。")
        return float(val) * DEFAULT_FLOOR_HEIGHT_M
    return None


def _parse_epoch_buildings(raw: Any, *, epoch_year: int) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, dict) and raw.get("type") == "FeatureCollection":
        feats = raw.get("features")
        if not isinstance(feats, (list, tuple)):
            raise ValueError(f"INVALID_BUILDINGS_COLLECTION: epoch {epoch_year}")
        records = list(feats)
    elif isinstance(raw, (list, tuple)):
        records = list(raw)
    elif isinstance(raw, dict):
        records = [raw]
    else:
        raise ValueError(f"INVALID_BUILDINGS_INPUT: epoch {epoch_year}")

    out: list[dict[str, Any]] = []
    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise ValueError(f"INVALID_BUILDING_RECORD: epoch {epoch_year} buildings[{idx}]")
        props = dict(rec.get("properties") or {}) if isinstance(rec.get("properties"), dict) else {}
        merged = {**rec, **props}
        if rec.get("type") == "Feature":
            if rec.get("geometry") is None:
                continue
            geoms = _parse_local_geometries(rec, allowed_kinds=_POLY_KINDS, repair_polygons=True)
        elif "geometry" in rec:
            if rec["geometry"] is None:
                continue
            geoms = _parse_local_geometries(rec["geometry"], allowed_kinds=_POLY_KINDS, repair_polygons=True)
        elif rec.get("type") in _POLY_KINDS:
            geoms = _parse_local_geometries(rec, allowed_kinds=_POLY_KINDS, repair_polygons=True)
        else:
            raise ValueError(f"INVALID_BUILDING_GEOMETRY: epoch {epoch_year} buildings[{idx}]")
        if not geoms:
            continue
        geom = _extract_polygonal(unary_union(geoms) if len(geoms) > 1 else geoms[0])
        if geom is None:
            continue
        raw_id = merged.get("building_id") or merged.get("id") or f"b_{epoch_year}_{idx + 1}"
        bid = str(raw_id).strip()[:96] or f"b_{epoch_year}_{idx + 1}"
        height_m = _extract_building_height(merged, ctx=f"epoch[{epoch_year}].buildings[{idx}]")
        out.append({"id": bid, "geom": geom, "height_m": height_m})
    return out


def _parse_epoch_roads(raw: Any, *, epoch_year: int) -> tuple[list[Any], bool]:
    if raw is None:
        return [], False
    if isinstance(raw, dict) and raw.get("type") == "FeatureCollection":
        feats = raw.get("features")
        if not isinstance(feats, (list, tuple)):
            raise ValueError(f"INVALID_ROADS_COLLECTION: epoch {epoch_year}")
        records = list(feats)
    elif isinstance(raw, (list, tuple)):
        records = list(raw)
    elif isinstance(raw, dict):
        records = [raw]
    else:
        raise ValueError(f"INVALID_ROADS_INPUT: epoch {epoch_year}")

    if not records:
        return [], False

    lines: list[Any] = []
    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise ValueError(f"INVALID_ROAD_RECORD: epoch {epoch_year} roads[{idx}]")
        if rec.get("type") == "Feature":
            if rec.get("geometry") is None:
                continue
            geoms = _parse_local_geometries(rec, allowed_kinds=_LINE_KINDS, repair_polygons=False)
        elif "geometry" in rec:
            if rec["geometry"] is None:
                continue
            geoms = _parse_local_geometries(rec["geometry"], allowed_kinds=_LINE_KINDS, repair_polygons=False)
        elif rec.get("type") in _LINE_KINDS:
            geoms = _parse_local_geometries(rec, allowed_kinds=_LINE_KINDS, repair_polygons=False)
        else:
            raise ValueError(f"INVALID_ROAD_GEOMETRY: epoch {epoch_year} roads[{idx}]")
        lines.extend(geoms)
    return lines, bool(lines)


def _cluster_points_union_find(points: list[Point], tol: float) -> tuple[list[int], dict[int, Point]]:
    """Cluster 2D Points within Euclidean distance `tol` via STRtree + Union-Find."""
    n = len(points)
    if n == 0:
        return [], {}
    parent = list(range(n))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    tree = STRtree(points)
    for i, pt in enumerate(points):
        for j_raw in tree.query(pt, predicate="dwithin", distance=tol):
            j = int(j_raw)
            if j > i and float(pt.distance(points[j])) <= tol + 1e-9:
                _union(i, j)

    roots = [_find(i) for i in range(n)]
    grouped: dict[int, list[Point]] = {}
    for idx, r in enumerate(roots):
        grouped.setdefault(r, []).append(points[idx])

    centroids: dict[int, Point] = {}
    for r, pts in grouped.items():
        cx = sum(float(p.x) for p in pts) / float(len(pts))
        cy = sum(float(p.y) for p in pts) / float(len(pts))
        centroids[r] = Point(cx, cy)
    return roots, centroids


def _replace_line_endpoint(line: LineString, end_pos: int, new_xy: tuple[float, float]) -> LineString:
    coords = list(line.coords)
    if len(coords) < 2:
        return line
    if end_pos == 0:
        coords[0] = new_xy
    else:
        coords[-1] = new_xy
    return LineString(coords)


def _count_road_intersections(
    lines_proj: list[Any],
    *,
    snap_tol_m: float = ROAD_SNAP_TOLERANCE_M,
    parcel_proj: Any | None = None,
) -> int:
    """Count degree >= 3 topological road intersections with tolerance-aware snapping & STRtree clustering."""
    work_lines: list[LineString] = [seg for g in lines_proj for seg in _iter_linestrings(g)]
    if not work_lines:
        return 0
    tol = max(1e-3, float(snap_tol_m))

    # 1. Snap nearby line endpoints within `tol` onto their cluster centroid
    raw_end_pts: list[Point] = []
    raw_end_refs: list[tuple[int, int]] = []
    for li, line in enumerate(work_lines):
        coords = list(line.coords)
        raw_end_pts.append(Point(coords[0][0], coords[0][1]))
        raw_end_refs.append((li, 0))
        raw_end_pts.append(Point(coords[-1][0], coords[-1][1]))
        raw_end_refs.append((li, 1))

    end_roots, end_centroids = _cluster_points_union_find(raw_end_pts, tol)
    cluster_members: dict[int, list[tuple[int, int]]] = {}
    for ref, root in zip(raw_end_refs, end_roots, strict=True):
        cluster_members.setdefault(root, []).append(ref)

    for root, members in cluster_members.items():
        if len(members) <= 1:
            continue
        c_pt = end_centroids[root]
        c_xy = (float(c_pt.x), float(c_pt.y))
        for li, end_pos in members:
            candidate = _replace_line_endpoint(work_lines[li], end_pos, c_xy)
            if float(candidate.length) > 1e-6:
                work_lines[li] = candidate

    # 2. Snap dangling endpoints (degree-1 loose ends) within `tol` onto nearby line interiors
    line_tree = STRtree(work_lines)
    interior_snap_targets: dict[int, list[Point]] = {}
    for root, members in cluster_members.items():
        if len(members) != 1:
            continue
        li, end_pos = members[0]
        coords = list(work_lines[li].coords)
        pt = Point(coords[0][0], coords[0][1]) if end_pos == 0 else Point(coords[-1][0], coords[-1][1])
        best_dist = tol + 1.0
        best_target: tuple[int, Point] | None = None
        for lj_raw in line_tree.query(pt, predicate="dwithin", distance=tol):
            lj = int(lj_raw)
            if lj == li:
                continue
            other = work_lines[lj]
            proj_pt = other.interpolate(other.project(pt))
            dist = float(pt.distance(proj_pt))
            if dist <= tol + 1e-9 and dist < best_dist:
                best_dist = dist
                best_target = (lj, proj_pt)
        if best_target is not None:
            lj, proj_pt = best_target
            candidate = _replace_line_endpoint(work_lines[li], end_pos, (float(proj_pt.x), float(proj_pt.y)))
            if float(candidate.length) > 1e-6:
                work_lines[li] = candidate
                interior_snap_targets.setdefault(lj, []).append(proj_pt)

    for lj, snap_pts in interior_snap_targets.items():
        updated = work_lines[lj]
        for sp in snap_pts:
            updated = shapely_snap(updated, sp, 1e-4)
        work_lines[lj] = updated

    # 3. Exact geometric noding via unary_union
    noded = unary_union(work_lines)
    segments = _iter_linestrings(noded)
    if not segments:
        return 0

    # 4. Cluster noded segment endpoints via STRtree + Union-Find (no grid-cell seam distortion)
    seg_end_pts: list[Point] = []
    for seg in segments:
        coords = list(seg.coords)
        seg_end_pts.append(Point(coords[0][0], coords[0][1]))
        seg_end_pts.append(Point(coords[-1][0], coords[-1][1]))

    seg_roots, node_points = _cluster_points_union_find(seg_end_pts, tol)

    # 5. Build MultiGraph preserving real closed loops / roundabouts (`length > 2 * tol`) as self-loops
    graph: nx.MultiGraph = nx.MultiGraph()
    edge_midpoints: dict[tuple[int, int], list[Point]] = {}

    for idx, seg in enumerate(segments):
        u = seg_roots[2 * idx]
        v = seg_roots[2 * idx + 1]
        seg_len = float(seg.length)
        mid = seg.interpolate(0.5, normalized=True)

        if u == v:
            if seg_len <= 2.0 * tol:
                continue
            key = (u, u)
        else:
            key = (u, v) if u < v else (v, u)

        existing_mids = edge_midpoints.setdefault(key, [])
        if any(float(mid.distance(em)) <= tol for em in existing_mids):
            continue
        existing_mids.append(mid)
        graph.add_edge(key[0], key[1])

    if parcel_proj is not None:
        clip_region = parcel_proj.buffer(tol)
        return sum(
            1
            for node, deg in graph.degree()
            if deg >= 3 and clip_region.covers(node_points[node])
        )
    return sum(1 for _, deg in graph.degree() if deg >= 3)


def _compute_shape_metrics(geoms_proj: list[Any]) -> tuple[float | None, float | None, bool]:
    """Compute mean circular compactness & elongation (lazy momepy when available + Shapely fallback)."""
    if not geoms_proj:
        return None, None, False
    try:
        import geopandas as gpd  # noqa: PLC0415
        import momepy  # noqa: PLC0415

        gdf = gpd.GeoDataFrame(geometry=geoms_proj)
        comp_vals = [float(v) for v in momepy.circular_compactness(gdf) if math.isfinite(float(v))]
        elong_vals = [float(v) for v in momepy.elongation(gdf) if math.isfinite(float(v))]
        mean_comp = round(sum(comp_vals) / len(comp_vals), 4) if comp_vals else None
        mean_elong = round(sum(elong_vals) / len(elong_vals), 4) if elong_vals else None
        return mean_comp, mean_elong, True
    except Exception:
        # Deterministic pure-Shapely fallback matching momepy.circular_compactness via minimum_bounding_radius
        comp_list: list[float] = []
        elong_list: list[float] = []
        for g in geoms_proj:
            area = float(g.area)
            radius = float(minimum_bounding_radius(g))
            if area > 0.0 and math.isfinite(radius) and radius > 0.0:
                comp_list.append(min(1.0, area / (math.pi * radius * radius)))
            mrr = g.minimum_rotated_rectangle
            if mrr.geom_type == "Polygon":
                ring = list(mrr.exterior.coords)
                if len(ring) >= 4:
                    e1 = math.hypot(ring[1][0] - ring[0][0], ring[1][1] - ring[0][1])
                    e2 = math.hypot(ring[2][0] - ring[1][0], ring[2][1] - ring[1][1])
                    hi = max(e1, e2)
                    lo = min(e1, e2)
                    if hi > 1e-6:
                        elong_list.append(lo / hi)
        mean_comp = round(sum(comp_list) / len(comp_list), 4) if comp_list else None
        mean_elong = round(sum(elong_list) / len(elong_list), 4) if elong_list else None
        return mean_comp, mean_elong, False


def _match_epoch_pair(
    prev_ep: dict[str, Any],
    curr_ep: dict[str, Any],
    *,
    plane: Any,
    persisted_iou_threshold: float,
    modified_iou_threshold: float,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Perform exact STRtree 1-to-1 best-IoU building matching between two projected epochs."""
    prev_bldgs: list[dict[str, Any]] = prev_ep["buildings_proj"]
    curr_bldgs: list[dict[str, Any]] = curr_ep["buildings_proj"]
    from_year = int(prev_ep["epoch_year"])
    to_year = int(curr_ep["epoch_year"])

    n_prev = len(prev_bldgs)
    n_curr = len(curr_bldgs)

    best_raw_iou: dict[int, float] = {}
    candidates: list[tuple[float, float, int, int]] = []

    if n_prev > 0 and n_curr > 0:
        curr_geoms = [b["geom_proj"] for b in curr_bldgs]
        tree = STRtree(curr_geoms)
        for i, pb in enumerate(prev_bldgs):
            pg = pb["geom_proj"]
            p_area = pb["area_m2"]
            best_i = 0.0
            for j_raw in tree.query(pg, predicate="intersects"):
                j = int(j_raw)
                cg = curr_bldgs[j]["geom_proj"]
                inter_area = float(pg.intersection(cg).area)
                if inter_area <= 1e-6:
                    continue
                union_area = max(inter_area, p_area + curr_bldgs[j]["area_m2"] - inter_area)
                iou = (inter_area / union_area) if union_area > 0.0 else 0.0
                if iou > best_i:
                    best_i = iou
                if iou >= modified_iou_threshold - 1e-9:
                    candidates.append((iou, inter_area, i, j))
            best_raw_iou[i] = best_i

    # Greedy 1-to-1 optimal assignment ordered by descending IoU (deterministic tie-break)
    candidates.sort(key=lambda item: (-item[0], -item[1], item[2], item[3]))
    matched_prev: set[int] = set()
    matched_curr: set[int] = set()
    persisted_pairs: list[tuple[int, int, float]] = []
    modified_pairs: list[tuple[int, int, float]] = []

    for iou, _, i, j in candidates:
        if i in matched_prev or j in matched_curr:
            continue
        matched_prev.add(i)
        matched_curr.add(j)
        if iou >= persisted_iou_threshold - 1e-9:
            persisted_pairs.append((i, j, iou))
        else:
            modified_pairs.append((i, j, iou))

    demolished_indices = [i for i in range(n_prev) if i not in matched_prev]
    newly_built_indices = [j for j in range(n_curr) if j not in matched_curr]

    persisted_count = len(persisted_pairs)
    modified_count = len(modified_pairs)
    demolished_count = len(demolished_indices)
    newly_built_count = len(newly_built_indices)

    survival_pct = round((persisted_count / float(n_prev)) * 100.0, 2) if n_prev > 0 else None
    demolition_pct = round((demolished_count / float(n_prev)) * 100.0, 2) if n_prev > 0 else None

    mean_prev = prev_ep["summary"]["mean_footprint_area_m2"]
    mean_curr = curr_ep["summary"]["mean_footprint_area_m2"]
    if mean_prev is not None and mean_prev > 0.0 and mean_curr is not None:
        coarsening_ratio: float | None = round(mean_curr / mean_prev, 4)
    else:
        coarsening_ratio = None

    bcr_prev = prev_ep["summary"]["building_coverage_pct"]
    bcr_curr = curr_ep["summary"]["building_coverage_pct"]
    bcr_delta = round(bcr_curr - bcr_prev, 2) if (bcr_prev is not None and bcr_curr is not None) else None

    h_prev = prev_ep["summary"]["mean_height_m"]
    h_curr = curr_ep["summary"]["mean_height_m"]
    height_drift = round(h_curr - h_prev, 2) if (h_prev is not None and h_curr is not None) else None

    rid_prev = prev_ep["summary"]["road_intersection_density_per_km2"]
    rid_curr = curr_ep["summary"]["road_intersection_density_per_km2"]
    rid_delta = round(rid_curr - rid_prev, 2) if (rid_prev is not None and rid_curr is not None) else None

    building_transitions: list[dict[str, Any]] = []
    overlay_features: list[dict[str, Any]] = []

    def _emit_feature(
        *,
        layer: str,
        transition: str,
        building_id: str,
        matched_id: str | None,
        iou_val: float,
        area_m2: float,
        geom_proj: Any,
    ) -> None:
        rec = {
            "building_id": building_id,
            "matched_building_id": matched_id,
            "transition": transition,
            "from_epoch": from_year,
            "to_epoch": to_year,
            "iou": round(iou_val, 4),
            "area_m2": round(area_m2, 2),
        }
        building_transitions.append(rec)
        geom_out = safe_geojson_output(plane, geom_proj)
        if geom_out is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": geom_out,
                "properties": {
                    "layer": layer,
                    "transition": transition,
                    "building_id": building_id,
                    "matched_building_id": matched_id,
                    "from_epoch": from_year,
                    "to_epoch": to_year,
                    "iou": round(iou_val, 4),
                    "area_m2": round(area_m2, 2),
                },
            })

    for i, j, iou in persisted_pairs:
        _emit_feature(
            layer="epoch_persisted",
            transition="persisted",
            building_id=curr_bldgs[j]["id"],
            matched_id=prev_bldgs[i]["id"],
            iou_val=iou,
            area_m2=curr_bldgs[j]["area_m2"],
            geom_proj=curr_bldgs[j]["geom_proj"],
        )
    for i, j, iou in modified_pairs:
        _emit_feature(
            layer="epoch_modified",
            transition="modified_expanded",
            building_id=curr_bldgs[j]["id"],
            matched_id=prev_bldgs[i]["id"],
            iou_val=iou,
            area_m2=curr_bldgs[j]["area_m2"],
            geom_proj=curr_bldgs[j]["geom_proj"],
        )
    for i in demolished_indices:
        _emit_feature(
            layer="epoch_demolished",
            transition="demolished",
            building_id=prev_bldgs[i]["id"],
            matched_id=None,
            iou_val=best_raw_iou.get(i, 0.0),
            area_m2=prev_bldgs[i]["area_m2"],
            geom_proj=prev_bldgs[i]["geom_proj"],
        )
    for j in newly_built_indices:
        _emit_feature(
            layer="epoch_newly_built",
            transition="newly_built",
            building_id=curr_bldgs[j]["id"],
            matched_id=None,
            iou_val=0.0,
            area_m2=curr_bldgs[j]["area_m2"],
            geom_proj=curr_bldgs[j]["geom_proj"],
        )

    summary = {
        "from_epoch": from_year,
        "to_epoch": to_year,
        "years_elapsed": to_year - from_year,
        "prev_building_count": n_prev,
        "curr_building_count": n_curr,
        "persisted_count": persisted_count,
        "modified_count": modified_count,
        "demolished_count": demolished_count,
        "newly_built_count": newly_built_count,
        "historic_fabric_survival_pct": survival_pct,
        "demolition_rate_pct": demolition_pct,
        "mean_footprint_coarsening_ratio": coarsening_ratio,
        "building_coverage_delta_pct": bcr_delta,
        "mean_height_drift_m": height_drift,
        "road_intersection_density_delta": rid_delta,
        "building_transitions": building_transitions,
    }
    return summary, overlay_features


def solve_morphology_evolution(
    epochs: list[dict[str, Any]] | None,
    *,
    parcel_boundary: dict[str, Any] | list[dict[str, Any]] | None = None,
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
    persisted_iou_threshold: float = PERSISTED_IOU_THRESHOLD,
    modified_iou_threshold: float = MODIFIED_IOU_THRESHOLD,
) -> dict[str, Any]:
    """Analyze multi-epoch urban morphology survival, demolition, grain coarsening, and street evolution."""
    norm_crs = _normalize_analysis_crs(analysis_crs)
    if not _num(persisted_iou_threshold) or not _num(modified_iou_threshold):
        raise ValueError("IoU 阈值必须为有限数值。")
    p_thresh = float(persisted_iou_threshold)
    m_thresh = float(modified_iou_threshold)
    if not (0.0 < m_thresh < p_thresh <= 1.0):
        raise ValueError("IoU 阈值必须满足 0 < modified_iou_threshold < persisted_iou_threshold <= 1。")

    if epochs is None:
        raw_epochs: list[Any] = []
    elif isinstance(epochs, (list, tuple)):
        raw_epochs = list(epochs)
    else:
        raise ValueError("INVALID_EPOCHS_PAYLOAD: epochs 必须为纪元快照列表。")

    parsed_epochs: list[dict[str, Any]] = []
    seen_years: set[int] = set()
    for idx, ep in enumerate(raw_epochs):
        if not isinstance(ep, dict):
            raise ValueError(f"INVALID_EPOCH_RECORD: epochs[{idx}] 必须为字典。")
        year = _validate_epoch_year(ep.get("epoch_year"))
        if year in seen_years:
            raise ValueError(f"DUPLICATE_EPOCH_YEAR: 重复的历史时期年份 {year}。")
        seen_years.add(year)
        raw_label = ep.get("label")
        label = (str(raw_label).strip()[:120] if raw_label is not None else "") or str(year)
        bldgs = _parse_epoch_buildings(ep.get("buildings"), epoch_year=year)
        roads, has_roads = _parse_epoch_roads(ep.get("roads"), epoch_year=year)
        parsed_epochs.append({
            "epoch_year": year,
            "label": label,
            "buildings": bldgs,
            "roads": roads,
            "has_roads": has_roads,
        })

    parsed_epochs.sort(key=lambda e: e["epoch_year"])
    epoch_years = [e["epoch_year"] for e in parsed_epochs]

    # C3 Honesty: fewer than 2 distinct epoch snapshots -> insufficient_data
    if len(parsed_epochs) < 2:
        return {
            "operator_rev": MORPHOLOGY_EVOLUTION_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "reason_code": "INSUFFICIENT_EPOCH_SNAPSHOTS",
            "missing_inputs": ["at_least_two_epoch_snapshots"],
            "epoch_years": epoch_years,
            "epoch_count": len(parsed_epochs),
            "epochs_summary": [],
            "transitions": [],
            "baseline_to_latest": None,
            "historic_fabric_survival_pct": None,
            "demolition_rate_pct": None,
            "mean_footprint_coarsening_ratio": None,
            "building_coverage_delta_pct": None,
            "mean_height_drift_m": None,
            "road_intersection_density_delta": None,
            "momepy_enriched": False,
            "warnings": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    parcel_raw_geom: Any | None = None
    if parcel_boundary is not None:
        p_geoms = _parse_local_geometries(parcel_boundary, allowed_kinds=_POLY_KINDS, repair_polygons=True)
        if not p_geoms:
            raise ValueError("INVALID_PARCEL_BOUNDARY")
        parcel_raw_geom = _extract_polygonal(unary_union(p_geoms) if len(p_geoms) > 1 else p_geoms[0])
        if parcel_raw_geom is None:
            raise ValueError("INVALID_PARCEL_BOUNDARY")

    # C3 Honesty (I1): gate MISSING_EPOCH_GEOMETRIES strictly on epoch geometries BEFORE adding parcel_boundary
    if not any(ep["buildings"] or ep["roads"] for ep in parsed_epochs):
        return {
            "operator_rev": MORPHOLOGY_EVOLUTION_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "reason_code": "MISSING_EPOCH_GEOMETRIES",
            "missing_inputs": ["epoch_building_geometries"],
            "epoch_years": epoch_years,
            "epoch_count": len(parsed_epochs),
            "epochs_summary": [],
            "transitions": [],
            "baseline_to_latest": None,
            "historic_fabric_survival_pct": None,
            "demolition_rate_pct": None,
            "mean_footprint_coarsening_ratio": None,
            "building_coverage_delta_pct": None,
            "mean_height_drift_m": None,
            "road_intersection_density_delta": None,
            "momepy_enriched": False,
            "warnings": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    all_raw_geoms: list[Any] = []
    if parcel_raw_geom is not None:
        all_raw_geoms.append(parcel_raw_geom)
    for ep in parsed_epochs:
        all_raw_geoms.extend(b["geom"] for b in ep["buildings"])
        all_raw_geoms.extend(ep["roads"])

    # Project all epochs + optional parcel boundary onto ONE shared metric plane
    plane = build_analysis_plane(all_raw_geoms, crs=crs, analysis_crs=norm_crs)
    analysis_crs_str = plane.dst.to_string()

    parcel_proj: Any | None = None
    if parcel_raw_geom is not None:
        raw_p_proj = plane.project(parcel_raw_geom)
        if not raw_p_proj.is_empty and all(math.isfinite(v) for v in raw_p_proj.bounds):
            parcel_proj = _extract_polygonal(raw_p_proj)
    parcel_area_m2 = float(parcel_proj.area) if parcel_proj is not None and float(parcel_proj.area) > 0.0 else None

    all_proj_for_envelope: list[Any] = []
    if parcel_proj is not None:
        all_proj_for_envelope.append(parcel_proj)

    for ep in parsed_epochs:
        b_proj_list: list[dict[str, Any]] = []
        for b in ep["buildings"]:
            raw_gp = plane.project(b["geom"])
            if raw_gp.is_empty or not all(math.isfinite(v) for v in raw_gp.bounds):
                continue
            gp = _extract_polygonal(raw_gp)
            if gp is None or float(gp.area) <= 0.0:
                continue
            b_proj_list.append({
                "id": b["id"],
                "geom_proj": gp,
                "area_m2": float(gp.area),
                "height_m": b["height_m"],
            })
            all_proj_for_envelope.append(gp)

        r_proj_list: list[Any] = []
        for r in ep["roads"]:
            raw_rp = plane.project(r)
            if raw_rp.is_empty or not all(math.isfinite(v) for v in raw_rp.bounds):
                continue
            rp = _ensure_valid(raw_rp)
            segs = _iter_linestrings(rp)
            r_proj_list.extend(segs)
            all_proj_for_envelope.extend(segs)

        ep["buildings_proj"] = b_proj_list
        ep["roads_proj"] = r_proj_list

    # Shared study area (km²) for apples-to-apples road intersection density across epochs
    if parcel_area_m2 is not None:
        ref_area_km2: float | None = parcel_area_m2 / 1_000_000.0
    elif all_proj_for_envelope:
        env = unary_union(all_proj_for_envelope).envelope
        env_area = float(env.area)
        ref_area_km2 = (env_area / 1_000_000.0) if env_area > 1.0 else None
    else:
        ref_area_km2 = None

    # Per-epoch morphology summary
    any_momepy = False
    epochs_summary: list[dict[str, Any]] = []
    for ep in parsed_epochs:
        bldgs = ep["buildings_proj"]
        areas = [b["area_m2"] for b in bldgs]
        total_area = sum(areas)
        mean_area = round(total_area / len(areas), 2) if areas else None
        median_area = round(float(np.median(areas)), 2) if areas else None

        bcr_pct: float | None = None
        if parcel_proj is not None and parcel_area_m2 is not None:
            if bldgs:
                b_union = unary_union([b["geom_proj"] for b in bldgs])
                covered = float(b_union.intersection(parcel_proj).area)
                bcr_pct = round((covered / parcel_area_m2) * 100.0, 2)
            else:
                bcr_pct = 0.0

        heights = [b["height_m"] for b in bldgs if b["height_m"] is not None]
        mean_height = round(sum(heights) / len(heights), 2) if heights else None
        height_cov_pct = round((len(heights) / float(len(bldgs))) * 100.0, 2) if bldgs else None

        if ep["has_roads"] and ep["roads_proj"]:
            inter_cnt: int | None = _count_road_intersections(
                ep["roads_proj"],
                parcel_proj=parcel_proj,
            )
            inter_density: float | None = (
                round(inter_cnt / ref_area_km2, 2) if (ref_area_km2 is not None and ref_area_km2 > 0.0) else None
            )
        else:
            inter_cnt = None
            inter_density = None

        mean_comp, mean_elong, used_momepy = _compute_shape_metrics([b["geom_proj"] for b in bldgs])
        any_momepy = any_momepy or used_momepy

        ep_summary = {
            "epoch_year": ep["epoch_year"],
            "label": ep["label"],
            "building_count": len(bldgs),
            "total_footprint_area_m2": round(total_area, 2),
            "mean_footprint_area_m2": mean_area,
            "median_footprint_area_m2": median_area,
            "building_coverage_pct": bcr_pct,
            "mean_height_m": mean_height,
            "height_coverage_pct": height_cov_pct,
            "road_intersection_count": inter_cnt,
            "road_intersection_density_per_km2": inter_density,
            "mean_circular_compactness": mean_comp,
            "mean_elongation": mean_elong,
        }
        ep["summary"] = ep_summary
        epochs_summary.append(ep_summary)

    # Consecutive transitions (t_0 -> t_1, t_1 -> t_2, ...)
    transitions: list[dict[str, Any]] = []
    baseline_overlay_features: list[dict[str, Any]] = []
    for k in range(len(parsed_epochs) - 1):
        tr_summary, tr_features = _match_epoch_pair(
            parsed_epochs[k],
            parsed_epochs[k + 1],
            plane=plane,
            persisted_iou_threshold=p_thresh,
            modified_iou_threshold=m_thresh,
        )
        transitions.append(tr_summary)
        if len(parsed_epochs) == 2:
            baseline_overlay_features = tr_features

    # Overall baseline -> latest comparison (t_first -> t_last)
    if len(parsed_epochs) == 2:
        baseline_to_latest = transitions[0]
    else:
        baseline_to_latest, baseline_overlay_features = _match_epoch_pair(
            parsed_epochs[0],
            parsed_epochs[-1],
            plane=plane,
            persisted_iou_threshold=p_thresh,
            modified_iou_threshold=m_thresh,
        )

    warnings: list[str] = []
    coarsening = baseline_to_latest["mean_footprint_coarsening_ratio"]
    survival = baseline_to_latest["historic_fabric_survival_pct"]
    rid_delta = baseline_to_latest["road_intersection_density_delta"]
    if coarsening is not None and coarsening >= 2.0:
        warnings.append("MEGA_BLOCK_GRAIN_COARSENING_DETECTED")
    if survival is not None and survival < 40.0:
        warnings.append("LOW_HISTORIC_FABRIC_SURVIVAL")
    if rid_delta is not None and rid_delta < 0.0:
        warnings.append("STREET_GRAIN_LOSS_DETECTED")

    return {
        "operator_rev": MORPHOLOGY_EVOLUTION_REV,
        "analysis_crs": analysis_crs_str,
        "status": "ok",
        "reason_code": "OK",
        "missing_inputs": [],
        "epoch_years": epoch_years,
        "epoch_count": len(parsed_epochs),
        "epochs_summary": epochs_summary,
        "transitions": transitions,
        "baseline_to_latest": baseline_to_latest,
        "historic_fabric_survival_pct": baseline_to_latest["historic_fabric_survival_pct"],
        "demolition_rate_pct": baseline_to_latest["demolition_rate_pct"],
        "mean_footprint_coarsening_ratio": baseline_to_latest["mean_footprint_coarsening_ratio"],
        "building_coverage_delta_pct": baseline_to_latest["building_coverage_delta_pct"],
        "mean_height_drift_m": baseline_to_latest["mean_height_drift_m"],
        "road_intersection_density_delta": baseline_to_latest["road_intersection_density_delta"],
        "momepy_enriched": any_momepy,
        "warnings": _dedup_list(warnings),
        "overlay_geojson": {"type": "FeatureCollection", "features": baseline_overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# DuckDB Persistence: MorphologyEpochStore (harness-proposals.duckdb)
# ---------------------------------------------------------------------------
def _init_morphology_epoch_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS morphology_epoch_snapshots (
            epoch_id VARCHAR NOT NULL,
            project_id VARCHAR NOT NULL,
            epoch_year INTEGER NOT NULL,
            label VARCHAR NOT NULL,
            buildings_json VARCHAR NOT NULL,
            roads_json VARCHAR,
            landuse_json VARCHAR,
            metrics_json VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, epoch_id),
            UNIQUE (project_id, epoch_year)
        )
    """)


def _decode_json_value(raw: Any, *, allow_none: bool = False) -> Any:
    if raw is None:
        if allow_none:
            return None
        raise StoreError("CORRUPT_EPOCH_SNAPSHOT", status_code=500)
    if not isinstance(raw, str):
        raise StoreError("CORRUPT_EPOCH_SNAPSHOT", status_code=500)
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise StoreError("CORRUPT_EPOCH_SNAPSHOT", status_code=500) from exc
    if parsed is None:
        if allow_none:
            return None
        raise StoreError("CORRUPT_EPOCH_SNAPSHOT", status_code=500)
    if not isinstance(parsed, (list, dict)):
        raise StoreError("CORRUPT_EPOCH_SNAPSHOT", status_code=500)
    return parsed


def _decode_json_dict(raw: Any) -> dict[str, Any]:
    parsed = _decode_json_value(raw, allow_none=False)
    if not isinstance(parsed, dict):
        raise StoreError("CORRUPT_EPOCH_SNAPSHOT", status_code=500)
    return parsed


def _parse_store_limit(limit: Any) -> int:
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


def _count_collection_items(payload: Any) -> int | None:
    if isinstance(payload, list):
        return sum(
            1
            for item in payload
            if not (isinstance(item, dict) and "geometry" in item and item["geometry"] is None)
        )
    if isinstance(payload, dict):
        if payload.get("type") == "FeatureCollection":
            feats = payload.get("features")
            if isinstance(feats, list):
                return sum(
                    1
                    for feat in feats
                    if not (isinstance(feat, dict) and feat.get("geometry") is None)
                )
            return None
        if payload.get("type") == "Feature":
            return 0 if payload.get("geometry") is None else 1
        if payload.get("type") in _POLY_KINDS:
            return 1
    return None


class MorphologyEpochStore:
    """Persists labeled multi-epoch urban morphology snapshots in <project_dir>/harness-proposals.duckdb.

    Enforces uniqueness on both `(project_id, epoch_id)` and `(project_id, epoch_year)` via
    409 `DUPLICATE_EPOCH_SNAPSHOT`, and strictly opens DuckDB with `read_only=True` +
    `_table_exists_ro` on reads (0-byte SHA-256 read immutability).
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    def save_epoch(
        self,
        *,
        epoch_year: int,
        buildings: Any,
        label: str | None = None,
        roads: Any = None,
        landuse: Any = None,
        metrics: dict[str, Any] | None = None,
        epoch_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            clean_year = _validate_epoch_year(epoch_year)
        except ValueError as exc:
            raise StoreError("INVALID_EPOCH_YEAR") from exc

        if buildings is None or not isinstance(buildings, (list, dict)):
            raise StoreError("INVALID_BUILDINGS_PAYLOAD")
        if roads is not None and not isinstance(roads, (list, dict)):
            raise StoreError("INVALID_ROADS_PAYLOAD")
        if landuse is not None and not isinstance(landuse, (list, dict)):
            raise StoreError("INVALID_LANDUSE_PAYLOAD")
        if label is not None and not isinstance(label, str):
            raise StoreError("INVALID_EPOCH_LABEL")
        if metrics is not None and not isinstance(metrics, dict):
            raise StoreError("INVALID_METRICS_PAYLOAD")

        try:
            parsed_buildings = _parse_epoch_buildings(buildings, epoch_year=clean_year)
        except ValueError as exc:
            raise StoreError("INVALID_BUILDINGS_PAYLOAD", status_code=422) from exc
        if roads is not None:
            try:
                _parse_epoch_roads(roads, epoch_year=clean_year)
            except ValueError as exc:
                raise StoreError("INVALID_ROADS_PAYLOAD", status_code=422) from exc

        clean_id = (
            _check_ref(epoch_id, "INVALID_EPOCH_ID")
            if epoch_id is not None
            else f"mep_{clean_year}_{uuid4().hex[:8]}"
        )
        clean_label = (str(label).strip()[:120] if label is not None else "") or str(clean_year)
        bldgs_json = _encode(buildings)
        roads_json = _encode(roads) if roads is not None else None
        landuse_json = _encode(landuse) if landuse is not None else None
        metrics_json = _encode(metrics or {})
        now = _now_iso()

        with _DB_LOCK:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_morphology_epoch_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    db.execute(
                        """
                        INSERT INTO morphology_epoch_snapshots(
                            epoch_id, project_id, epoch_year, label,
                            buildings_json, roads_json, landuse_json, metrics_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            clean_id,
                            self.project_id,
                            clean_year,
                            clean_label,
                            bldgs_json,
                            roads_json,
                            landuse_json,
                            metrics_json,
                            now,
                        ],
                    )
                    db.execute("COMMIT")
                except duckdb.ConstraintException as exc:
                    _safe_rollback(db)
                    raise StoreError("DUPLICATE_EPOCH_SNAPSHOT", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "epoch_id": clean_id,
            "project_id": self.project_id,
            "epoch_year": clean_year,
            "label": clean_label,
            "building_count": len(parsed_buildings),
            "created_at": now,
        }

    def get_epoch(self, epoch_id: str) -> dict[str, Any] | None:
        clean_id = _check_ref(epoch_id, "INVALID_EPOCH_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "morphology_epoch_snapshots"):
                    return None
                row = db.execute(
                    """
                    SELECT epoch_id, project_id, epoch_year, label,
                           buildings_json, roads_json, landuse_json, metrics_json, created_at
                    FROM morphology_epoch_snapshots
                    WHERE project_id = ? AND epoch_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                if row is None:
                    return None
                buildings = _decode_json_value(row[4], allow_none=False)
                roads = _decode_json_value(row[5], allow_none=True)
                landuse = _decode_json_value(row[6], allow_none=True)
                metrics = _decode_json_dict(row[7])
                return {
                    "epoch_id": row[0],
                    "project_id": row[1],
                    "epoch_year": int(row[2]),
                    "label": row[3],
                    "buildings": buildings,
                    "roads": roads,
                    "landuse": landuse,
                    "metrics": metrics,
                    "created_at": row[8],
                }

    def list_epochs(
        self,
        limit: int = 30,
        *,
        include_geometries: bool = False,
    ) -> list[dict[str, Any]]:
        cap = _parse_store_limit(limit)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "morphology_epoch_snapshots"):
                    return []
                rows = db.execute(
                    """
                    SELECT epoch_id, project_id, epoch_year, label,
                           buildings_json, roads_json, landuse_json, metrics_json, created_at
                    FROM morphology_epoch_snapshots
                    WHERE project_id = ?
                    ORDER BY epoch_year ASC, created_at ASC, epoch_id ASC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                items: list[dict[str, Any]] = []
                for row in rows:
                    try:
                        buildings = _decode_json_value(row[4], allow_none=False)
                        roads = _decode_json_value(row[5], allow_none=True)
                        landuse = _decode_json_value(row[6], allow_none=True)
                        metrics = _decode_json_dict(row[7])
                    except StoreError:
                        continue
                    entry: dict[str, Any] = {
                        "epoch_id": row[0],
                        "project_id": row[1],
                        "epoch_year": int(row[2]),
                        "label": row[3],
                        "building_count": _count_collection_items(buildings),
                        "has_roads": roads is not None,
                        "has_landuse": landuse is not None,
                        "metrics": metrics,
                        "created_at": row[8],
                    }
                    if include_geometries:
                        entry["buildings"] = buildings
                        entry["roads"] = roads
                        entry["landuse"] = landuse
                    items.append(entry)
                return items
