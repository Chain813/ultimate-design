"""Semantic Road-Network Topology & Area-Conserving Parcel Subdivision Operators (L6-B).

Pure metric-plane geometric operators (zero LLM hand-written coordinates):
1. `connect_dead_end_road`: planar `networkx.Graph` dead-end connector with protected-lock
   collision blocking and exact before/after road density, intersection density, dead-end
   count, and meshedness coefficient `alpha = (E - V + 1) / (2V - 5)` (`None` when `2V - 5 <= 0`).
2. `widen_road_and_deduct_parcels`: exact widening strip deduction from abutting parcels with
   `<= 0.01 m²` area conservation and `min_buildable_area_m2` blocking.
3. `apply_intersection_sight_chamfer`: detects street-corner vertices (`45° <= angle <= 135°`)
   facing road intersections and clips symmetric `chamfer_m` sight triangles (`切角`).
4. `subdivide_or_merge_parcels`: OBB/road-aligned area-preserving bisection (`split_by_ratio`)
   with optional internal branch road strip (`<= 0.05 m²` conservation) and contiguity-checked
   parcel merging (`merge` / `合宗`).

Persistence: `NetworkSubdivisionStore` writes strictly to `network_subdivision_drafts` in
`<project_dir>/harness-proposals.duckdb` using `_DB_LOCK` & `_DB_CONFIG`, with strictly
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
import networkx as nx
from shapely.affinity import rotate
from shapely.geometry import (
    LineString,
    MultiLineString,
    MultiPolygon,
    Point,
    Polygon,
    box,
)
from shapely.ops import linemerge, nearest_points, unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_planning.conditions_ledger import (
    _safe_rollback,
    _table_exists_ro,
)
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
    parse_store_limit,
)

NETWORK_SUBDIVISION_REV = "l6b-network-subdivision.v1"

_VERTEX_SNAP_TOL_M = 0.05
_CONTIGUITY_TOL_M = 0.5
_STUDY_BUFFER_M = 25.0

_ALLOWED_SPLIT_AXES = {
    "major": "major",
    "along_major_axis": "major",
    "minor": "minor",
    "along_minor_axis": "minor",
    "by_road_ref": "by_road_ref",
}
_ALLOWED_SUBDIVIDE_OPS = frozenset({"split_by_ratio", "merge"})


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
) -> float:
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


def _iter_line_parts(geom, *, min_len: float = 1e-3) -> list[LineString]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom] if geom.length > min_len else []
    if isinstance(geom, MultiLineString):
        return [g for g in geom.geoms if isinstance(g, LineString) and g.length > min_len]
    if hasattr(geom, "geoms"):
        parts: list[LineString] = []
        for sub in geom.geoms:
            parts.extend(_iter_line_parts(sub, min_len=min_len))
        return parts
    return []


def _extract_polygonal(geom) -> Polygon | MultiPolygon | None:
    """Keep only 2D polygonal parts, discarding degenerate 0D/1D sliver artifacts."""
    if geom is None or geom.is_empty:
        return None
    if isinstance(geom, Polygon):
        return geom if geom.area > 1e-7 else None
    if isinstance(geom, MultiPolygon):
        polys = [g for g in geom.geoms if isinstance(g, Polygon) and g.area > 1e-7]
        if not polys:
            return None
        return polys[0] if len(polys) == 1 else MultiPolygon(polys)
    if hasattr(geom, "geoms"):
        polys = []
        for sub in geom.geoms:
            p = _extract_polygonal(sub)
            if isinstance(p, Polygon):
                polys.append(p)
            elif isinstance(p, MultiPolygon):
                polys.extend(list(p.geoms))
        if not polys:
            return None
        return polys[0] if len(polys) == 1 else unary_union(polys)
    return None


def _extract_points(geom) -> list[tuple[float, float]]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Point):
        return [(float(geom.x), float(geom.y))]
    if isinstance(geom, LineString):
        coords = list(geom.coords)
        if not coords:
            return []
        return [(float(coords[0][0]), float(coords[0][1])), (float(coords[-1][0]), float(coords[-1][1]))]
    if hasattr(geom, "geoms"):
        pts: list[tuple[float, float]] = []
        for sub in geom.geoms:
            pts.extend(_extract_points(sub))
        return pts
    return []


class _VertexCluster:
    """Deterministic coordinate cluster snapping vertices within tolerance."""

    def __init__(self, tol_m: float = _VERTEX_SNAP_TOL_M):
        self.tol = tol_m
        self.nodes: list[tuple[float, float]] = []

    def get_or_add(self, x: float, y: float) -> int:
        for idx, (nx_, ny_) in enumerate(self.nodes):
            if math.hypot(x - nx_, y - ny_) <= self.tol:
                return idx
        idx = len(self.nodes)
        self.nodes.append((float(x), float(y)))
        return idx


def _node_t_junction_endpoints(
    lines: list[LineString],
    tol_m: float = _VERTEX_SNAP_TOL_M,
) -> list[LineString]:
    """Split lines where another line's endpoint touches their interior within `tol_m`.

    GEOS `unary_union` relies on exact floating-point segment intersections, so a T-junction
    endpoint (e.g. from WGS-84/UTM round-tripping or `nearest_points`) that lands even 1 ULP
    (~5e-10 m at UTM northings) short of a road interior is NOT noded and turns into a phantom
    degree-1 dead end. Splitting target segments directly at near-touching endpoints before
    `unary_union` guarantees deterministic bit-identical junction vertices across OS/GEOS/PROJ.
    """
    if len(lines) < 2:
        return lines

    endpoints: list[tuple[int, float, float]] = []
    for idx, ln in enumerate(lines):
        coords = list(ln.coords)
        if len(coords) < 2:
            continue
        endpoints.append((idx, float(coords[0][0]), float(coords[0][1])))
        endpoints.append((idx, float(coords[-1][0]), float(coords[-1][1])))

    result: list[LineString] = []
    for line_idx, ln in enumerate(lines):
        raw_coords = [(float(c[0]), float(c[1])) for c in ln.coords]
        if len(raw_coords) < 2:
            continue
        v_start = raw_coords[0]
        v_end = raw_coords[-1]
        minx, miny, maxx, maxy = ln.bounds

        splits: list[tuple[int, float, float, float]] = []
        for src_idx, px, py in endpoints:
            if src_idx == line_idx:
                continue
            if px < minx - tol_m or px > maxx + tol_m or py < miny - tol_m or py > maxy + tol_m:
                continue
            if math.hypot(px - v_start[0], py - v_start[1]) <= tol_m:
                continue
            if math.hypot(px - v_end[0], py - v_end[1]) <= tol_m:
                continue

            best_dist = tol_m + 1e-12
            best_hit: tuple[int, float] | None = None
            for seg_idx in range(len(raw_coords) - 1):
                ax, ay = raw_coords[seg_idx]
                bx, by = raw_coords[seg_idx + 1]
                if (
                    px < min(ax, bx) - tol_m
                    or px > max(ax, bx) + tol_m
                    or py < min(ay, by) - tol_m
                    or py > max(ay, by) + tol_m
                ):
                    continue
                dx = bx - ax
                dy = by - ay
                len2 = dx * dx + dy * dy
                if len2 <= 1e-18:
                    continue
                t = ((px - ax) * dx + (py - ay) * dy) / len2
                t_c = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
                cx = ax + t_c * dx
                cy = ay + t_c * dy
                dist = math.hypot(px - cx, py - cy)
                if dist < best_dist:
                    best_dist = dist
                    best_hit = (seg_idx, t_c)

            if best_hit is not None:
                splits.append((best_hit[0], best_hit[1], px, py))

        if not splits:
            result.append(ln)
            continue

        splits.sort(key=lambda s: (s[0], s[1]))
        dedup_splits: list[tuple[int, float, float, float]] = []
        for sp in splits:
            if dedup_splits and math.hypot(sp[2] - dedup_splits[-1][2], sp[3] - dedup_splits[-1][3]) <= tol_m:
                continue
            dedup_splits.append(sp)

        splits_by_seg: dict[int, list[tuple[float, float]]] = {}
        for seg_idx, _t, px, py in dedup_splits:
            splits_by_seg.setdefault(seg_idx, []).append((px, py))

        cur_coords: list[tuple[float, float]] = [raw_coords[0]]
        last_seg_idx = len(raw_coords) - 2
        for seg_idx in range(len(raw_coords) - 1):
            for px, py in splits_by_seg.get(seg_idx, ()):
                d_prev = math.hypot(px - cur_coords[-1][0], py - cur_coords[-1][1])
                if d_prev <= tol_m and len(cur_coords) >= 2:
                    cur_coords[-1] = (px, py)
                elif d_prev > 1e-9:
                    cur_coords.append((px, py))
                if len(cur_coords) >= 2:
                    part = LineString(cur_coords)
                    if part.length > 1e-3:
                        result.append(part)
                cur_coords = [(px, py)]
            nxt = raw_coords[seg_idx + 1]
            d_nxt = math.hypot(nxt[0] - cur_coords[-1][0], nxt[1] - cur_coords[-1][1])
            if d_nxt > tol_m or seg_idx == last_seg_idx:
                if d_nxt > 1e-9:
                    cur_coords.append(nxt)
        if len(cur_coords) >= 2:
            part = LineString(cur_coords)
            if part.length > 1e-3:
                result.append(part)

    return result


def _build_planar_road_graph(lines: list[LineString]) -> tuple[nx.Graph, _VertexCluster, list[LineString]]:
    """Build planar `networkx.Graph` from noded road LineStrings."""
    clean_lines: list[LineString] = []
    for ln in lines:
        clean_lines.extend(_iter_line_parts(ln, min_len=1e-3))

    cluster = _VertexCluster(_VERTEX_SNAP_TOL_M)
    graph = nx.Graph()
    if not clean_lines:
        return graph, cluster, []

    snapped_lines = _node_t_junction_endpoints(clean_lines, _VERTEX_SNAP_TOL_M)
    noded = unary_union(snapped_lines)
    seg_parts = _iter_line_parts(noded, min_len=1e-3)

    for seg in seg_parts:
        coords = list(seg.coords)
        u = cluster.get_or_add(coords[0][0], coords[0][1])
        v = cluster.get_or_add(coords[-1][0], coords[-1][1])
        if u not in graph:
            graph.add_node(u, xy=cluster.nodes[u])
        if v not in graph:
            graph.add_node(v, xy=cluster.nodes[v])
        if u == v:
            # Closed loop without junctions: split at 1/3 and 2/3 into a 3-node cycle
            # so every vertex has degree 2 (0 fake dead ends) and preserves loop topology.
            p1 = seg.interpolate(1.0 / 3.0, normalized=True)
            p2 = seg.interpolate(2.0 / 3.0, normalized=True)
            m1 = cluster.get_or_add(p1.x, p1.y)
            m2 = cluster.get_or_add(p2.x, p2.y)
            for nid in (m1, m2):
                if nid not in graph:
                    graph.add_node(nid, xy=cluster.nodes[nid])
            if len({u, m1, m2}) == 3:
                third_len = float(seg.length) / 3.0
                graph.add_edge(u, m1, length_m=third_len)
                graph.add_edge(m1, m2, length_m=third_len)
                graph.add_edge(m2, u, length_m=third_len)
            continue
        if graph.has_edge(u, v):
            # Parallel arc (e.g. D-loop): split the additional arc at its midpoint so
            # intersections and meshedness_alpha are preserved accurately.
            m: int | None = None
            for frac in (0.5, 0.35, 0.65, 0.25, 0.75):
                pt_m = seg.interpolate(frac, normalized=True)
                cand = cluster.get_or_add(pt_m.x, pt_m.y)
                if cand not in (u, v) and not graph.has_edge(u, cand) and not graph.has_edge(cand, v):
                    m = cand
                    break
            if m is not None:
                if m not in graph:
                    graph.add_node(m, xy=cluster.nodes[m])
                half_len = float(seg.length) / 2.0
                graph.add_edge(u, m, length_m=half_len)
                graph.add_edge(m, v, length_m=half_len)
        else:
            graph.add_edge(u, v, length_m=float(seg.length))

    return graph, cluster, seg_parts


def _compute_network_metrics(
    graph: nx.Graph,
    seg_parts: list[LineString],
    study_area_km2: float,
) -> dict[str, Any]:
    v_cnt = int(graph.number_of_nodes())
    e_cnt = int(graph.number_of_edges())
    total_len_m = float(sum(s.length for s in seg_parts))
    dead_ends = sum(1 for _, deg in graph.degree() if deg == 1)
    intersections = sum(1 for _, deg in graph.degree() if deg >= 3)

    denom = 2 * v_cnt - 5
    meshedness = round((e_cnt - v_cnt + 1) / denom, 6) if denom > 0 else None

    if study_area_km2 > 1e-12:
        road_density = round((total_len_m / 1000.0) / study_area_km2, 4)
        intersection_density = round(intersections / study_area_km2, 4)
    else:
        road_density = None
        intersection_density = None

    return {
        "node_count": v_cnt,
        "edge_count": e_cnt,
        "total_road_length_m": round(total_len_m, 2),
        "road_density_km_per_km2": road_density,
        "intersection_count": intersections,
        "intersection_density_per_km2": intersection_density,
        "dead_end_count": dead_ends,
        "meshedness_alpha": meshedness,
    }


def _parse_named_roads(roads: list[Any]) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(roads or []):
        if isinstance(item, dict):
            props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
            raw_ref = (
                item.get("road_ref")
                or item.get("id")
                or props.get("road_ref")
                or props.get("id")
                or f"road_{idx + 1}"
            )
            ref = str(raw_ref).strip()
            geom_src = item.get("geometry", item)
        else:
            raise ValueError(f"roads[{idx}] must be a GeoJSON object or road dict")
        if not ref:
            raise ValueError(f"roads[{idx}] has empty road_ref")
        if ref in seen:
            raise ValueError(f"Duplicate road_ref: {ref!r}")
        seen.add(ref)
        try:
            geoms = extract_geometries(geom_src, allowed_kinds=("LineString", "MultiLineString"))
        except _GEOM_ERRORS as exc:
            raise ValueError(f"Road {ref}: invalid line geometry") from exc
        if not geoms:
            raise ValueError(f"Road {ref}: empty geometry")
        wgs_geom = unary_union(geoms) if len(geoms) > 1 else geoms[0]
        parsed.append({"road_ref": ref, "wgs_geom": wgs_geom})
    return parsed


def _parse_named_parcels(parcels: list[Any]) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(parcels or []):
        if not isinstance(item, dict):
            raise ValueError(f"parcels[{idx}] must be a GeoJSON object or parcel dict")
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        raw_id = (
            item.get("parcel_id")
            or item.get("parcel_ref")
            or item.get("id")
            or props.get("parcel_id")
            or f"parcel_{idx + 1}"
        )
        pid = str(raw_id).strip()
        if not pid:
            raise ValueError(f"parcels[{idx}] has empty parcel_id")
        if pid in seen:
            raise ValueError(f"Duplicate parcel_id: {pid!r}")
        seen.add(pid)
        geom_src = item.get("geometry", item)
        try:
            geoms = extract_geometries(geom_src, allowed_kinds=("Polygon", "MultiPolygon"))
        except _GEOM_ERRORS as exc:
            raise ValueError(f"Parcel {pid}: invalid polygon geometry") from exc
        if not geoms:
            raise ValueError(f"Parcel {pid}: empty geometry")
        wgs_geom = unary_union(geoms) if len(geoms) > 1 else geoms[0]
        parsed.append({"parcel_id": pid, "wgs_geom": wgs_geom})
    return parsed


# ---------------------------------------------------------------------------
# Operator 1: Dead-End Road Connector & Connectivity Delta
# ---------------------------------------------------------------------------

def connect_dead_end_road(
    roads: list[dict[str, Any]],
    target_road_ref: str,
    *,
    connect_to_road_ref: str | None = None,
    new_width_m: float = 12.0,
    protected_locks: list[Any] | None = None,
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Connect a degree-1 dead-end road vertex to another road and quantify connectivity gain."""
    width_m = _require_finite_float(new_width_m, "new_width_m", strictly_positive=True, max_val=120.0)
    if not isinstance(target_road_ref, str) or not target_road_ref.strip():
        raise ValueError("target_road_ref must be a non-empty string")
    target_ref = target_road_ref.strip()
    dest_ref = connect_to_road_ref.strip() if isinstance(connect_to_road_ref, str) and connect_to_road_ref.strip() else None
    crs_norm = _normalize_analysis_crs(analysis_crs)

    if not roads:
        return {
            "operator_rev": NETWORK_SUBDIVISION_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "reason_code": "NO_ROADS",
            "target_road_ref": target_ref,
            "connect_to_road_ref": dest_ref,
            "new_width_m": width_m,
            "before": None,
            "after": None,
            "delta": None,
            "collisions": [],
            "connector_geojson": None,
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    parsed_roads = _parse_named_roads(roads)
    roads_by_ref = {r["road_ref"]: r for r in parsed_roads}
    if target_ref not in roads_by_ref:
        raise ValueError(f"target_road_ref not found: {target_ref!r}")
    if dest_ref is not None:
        if dest_ref == target_ref:
            raise ValueError("connect_to_road_ref must differ from target_road_ref")
        if dest_ref not in roads_by_ref:
            raise ValueError(f"connect_to_road_ref not found: {dest_ref!r}")

    parsed_locks: list[dict[str, Any]] = []
    for idx, lk in enumerate(protected_locks or []):
        if not isinstance(lk, dict):
            raise ValueError(f"protected_locks[{idx}] must be a dictionary")
        lprops = lk.get("properties") if isinstance(lk.get("properties"), dict) else {}
        lref = str(lk.get("lock_ref") or lk.get("id") or lprops.get("lock_ref") or f"lock_{idx + 1}").strip()
        try:
            lgeoms = extract_geometries(lk.get("geometry", lk), allowed_kinds=("Polygon", "MultiPolygon"))
        except _GEOM_ERRORS as exc:
            raise ValueError(f"protected_locks[{lref}]: invalid polygon geometry") from exc
        if lgeoms:
            parsed_locks.append({
                "lock_ref": lref,
                "wgs_geom": unary_union(lgeoms) if len(lgeoms) > 1 else lgeoms[0],
            })

    geom_pool = [r["wgs_geom"] for r in parsed_roads] + [lk["wgs_geom"] for lk in parsed_locks]
    plane = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=crs_norm)

    for r in parsed_roads:
        r["proj_geom"] = plane.project(r["wgs_geom"])
    for lk in parsed_locks:
        lk["proj_geom"] = plane.project(lk["wgs_geom"])

    before_lines = [part for r in parsed_roads for part in _iter_line_parts(r["proj_geom"])]
    net_union = unary_union(before_lines)
    study_area_m2 = float(net_union.convex_hull.buffer(_STUDY_BUFFER_M).area)
    study_area_km2 = study_area_m2 / 1_000_000.0

    g_before, cluster_before, segs_before = _build_planar_road_graph(before_lines)
    before_metrics = _compute_network_metrics(g_before, segs_before, study_area_km2)

    overlay_features: list[dict[str, Any]] = []
    for r in parsed_roads:
        gj = safe_geojson_output(plane, r["proj_geom"])
        if gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {"layer": "existing_road", "road_ref": r["road_ref"]},
            })
    for lk in parsed_locks:
        gj = safe_geojson_output(plane, lk["proj_geom"])
        if gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {"layer": "protected_lock", "lock_ref": lk["lock_ref"]},
            })

    target_geom = roads_by_ref[target_ref]["proj_geom"]
    target_endpoints: list[tuple[float, float]] = []
    for part in _iter_line_parts(target_geom):
        coords = list(part.coords)
        if coords:
            target_endpoints.append((float(coords[0][0]), float(coords[0][1])))
            target_endpoints.append((float(coords[-1][0]), float(coords[-1][1])))

    dead_end_nodes = [
        (node_id, cluster_before.nodes[node_id])
        for node_id, deg in g_before.degree()
        if deg == 1
        and any(
            math.hypot(cluster_before.nodes[node_id][0] - ex, cluster_before.nodes[node_id][1] - ey)
            <= _VERTEX_SNAP_TOL_M + 1e-9
            for ex, ey in target_endpoints
        )
    ]

    if not dead_end_nodes:
        return {
            "operator_rev": NETWORK_SUBDIVISION_REV,
            "analysis_crs": plane.dst.to_string(),
            "status": "blocked",
            "reason_code": "NO_DEAD_END_ON_TARGET_ROAD",
            "target_road_ref": target_ref,
            "connect_to_road_ref": dest_ref,
            "new_width_m": width_m,
            "before": before_metrics,
            "after": before_metrics,
            "delta": None,
            "collisions": [],
            "connector_geojson": None,
            "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    if dest_ref is not None:
        candidates = [roads_by_ref[dest_ref]]
    else:
        other_roads = [r for r in parsed_roads if r["road_ref"] != target_ref]
        non_incident = [r for r in other_roads if float(r["proj_geom"].distance(target_geom)) > 0.15]
        candidates = non_incident if non_incident else other_roads

    if not candidates:
        return {
            "operator_rev": NETWORK_SUBDIVISION_REV,
            "analysis_crs": plane.dst.to_string(),
            "status": "insufficient_data",
            "reason_code": "NO_TARGET_ROAD_TO_CONNECT",
            "target_road_ref": target_ref,
            "connect_to_road_ref": dest_ref,
            "new_width_m": width_m,
            "before": before_metrics,
            "after": None,
            "delta": None,
            "collisions": [],
            "connector_geojson": None,
            "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    best_choice: tuple[float, tuple[float, float], Point, str] | None = None
    for _nid, xy in dead_end_nodes:
        u_pt = Point(xy)
        for cand in candidates:
            _, q_pt = nearest_points(u_pt, cand["proj_geom"])
            dist = float(u_pt.distance(q_pt))
            if dist <= 0.1:
                continue
            cand_line = LineString([xy, (float(q_pt.x), float(q_pt.y))])
            # Reject connectors that fold back along the target road itself
            if float(cand_line.intersection(target_geom).length) > 0.2:
                continue
            if best_choice is None or dist < best_choice[0]:
                best_choice = (dist, xy, q_pt, cand["road_ref"])

    if best_choice is None:
        return {
            "operator_rev": NETWORK_SUBDIVISION_REV,
            "analysis_crs": plane.dst.to_string(),
            "status": "blocked",
            "reason_code": "NO_VALID_CONNECTOR_PATH",
            "target_road_ref": target_ref,
            "connect_to_road_ref": dest_ref,
            "new_width_m": width_m,
            "before": before_metrics,
            "after": before_metrics,
            "delta": None,
            "collisions": [],
            "connector_geojson": None,
            "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    conn_dist, u_xy, q_pt, chosen_dest_ref = best_choice
    connector_line = LineString([u_xy, (float(q_pt.x), float(q_pt.y))])
    connector_corridor = connector_line.buffer(width_m / 2.0, cap_style="flat")

    # Protected lock collision detection
    collisions: list[dict[str, Any]] = []
    for lk in parsed_locks:
        if connector_corridor.intersects(lk["proj_geom"]) or connector_line.intersects(lk["proj_geom"]):
            inter = connector_corridor.intersection(lk["proj_geom"])
            overlap_area = float(inter.area) if not inter.is_empty else 0.0
            collisions.append({
                "lock_ref": lk["lock_ref"],
                "overlap_area_m2": round(overlap_area, 2),
            })
            igj = safe_geojson_output(plane, inter if not inter.is_empty else lk["proj_geom"])
            if igj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": igj,
                    "properties": {
                        "layer": "protected_lock_collision",
                        "lock_ref": lk["lock_ref"],
                        "overlap_area_m2": round(overlap_area, 2),
                    },
                })

    conn_gj = safe_geojson_output(plane, connector_line)
    corr_gj = safe_geojson_output(plane, connector_corridor)
    if conn_gj is not None:
        overlay_features.append({
            "type": "Feature",
            "geometry": conn_gj,
            "properties": {
                "layer": "dead_end_connector",
                "target_road_ref": target_ref,
                "connect_to_road_ref": chosen_dest_ref,
                "length_m": round(conn_dist, 2),
                "width_m": width_m,
                "blocked": bool(collisions),
            },
        })
    if corr_gj is not None:
        overlay_features.append({
            "type": "Feature",
            "geometry": corr_gj,
            "properties": {
                "layer": "dead_end_connector_corridor",
                "width_m": width_m,
                "blocked": bool(collisions),
            },
        })

    if collisions:
        return {
            "operator_rev": NETWORK_SUBDIVISION_REV,
            "analysis_crs": plane.dst.to_string(),
            "status": "blocked",
            "reason_code": "PROTECTED_LOCK_COLLISION",
            "target_road_ref": target_ref,
            "connect_to_road_ref": chosen_dest_ref,
            "new_width_m": width_m,
            "connector_length_m": round(conn_dist, 2),
            "before": before_metrics,
            "after": None,
            "delta": None,
            "collisions": collisions,
            "connector_geojson": conn_gj,
            "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    # Build after-graph: extend target_road seamlessly with connector so the former dead-end
    # becomes an inline bend rather than an artificial split vertex.
    merged_target = linemerge(_iter_line_parts(target_geom) + [connector_line])
    after_lines = [
        part
        for r in parsed_roads
        if r["road_ref"] != target_ref
        for part in _iter_line_parts(r["proj_geom"])
    ] + _iter_line_parts(merged_target)

    g_after, _cluster_after, segs_after = _build_planar_road_graph(after_lines)
    after_metrics = _compute_network_metrics(g_after, segs_after, study_area_km2)

    alpha_delta = (
        round(after_metrics["meshedness_alpha"] - before_metrics["meshedness_alpha"], 6)
        if before_metrics["meshedness_alpha"] is not None and after_metrics["meshedness_alpha"] is not None
        else None
    )
    density_delta = (
        round(after_metrics["road_density_km_per_km2"] - before_metrics["road_density_km_per_km2"], 4)
        if before_metrics["road_density_km_per_km2"] is not None
        and after_metrics["road_density_km_per_km2"] is not None
        else None
    )

    return {
        "operator_rev": NETWORK_SUBDIVISION_REV,
        "analysis_crs": plane.dst.to_string(),
        "status": "ok",
        "reason_code": "OK",
        "target_road_ref": target_ref,
        "connect_to_road_ref": chosen_dest_ref,
        "new_width_m": width_m,
        "connector_length_m": round(conn_dist, 2),
        "before": before_metrics,
        "after": after_metrics,
        "delta": {
            "dead_end_delta": after_metrics["dead_end_count"] - before_metrics["dead_end_count"],
            "intersection_delta": after_metrics["intersection_count"] - before_metrics["intersection_count"],
            "road_length_added_m": round(conn_dist, 2),
            "road_density_delta_km_per_km2": density_delta,
            "meshedness_alpha_delta": alpha_delta,
        },
        "collisions": [],
        "connector_geojson": conn_gj,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# Operator 2: Road Widening Redline Deduction
# ---------------------------------------------------------------------------

def widen_road_and_deduct_parcels(
    road_geom: dict[str, Any],
    parcels: list[dict[str, Any]],
    *,
    existing_width_m: float,
    proposed_width_m: float,
    min_buildable_area_m2: float = 400.0,
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Compute exact widening strip and deduct from abutting parcels with area conservation."""
    w_old = _require_finite_float(existing_width_m, "existing_width_m", strictly_positive=True, max_val=200.0)
    w_new = _require_finite_float(proposed_width_m, "proposed_width_m", strictly_positive=True, max_val=300.0)
    if w_new <= w_old:
        raise ValueError(
            f"proposed_width_m ({w_new}) must be strictly greater than existing_width_m ({w_old})"
        )
    min_area = _require_finite_float(min_buildable_area_m2, "min_buildable_area_m2", min_val=0.0)
    crs_norm = _normalize_analysis_crs(analysis_crs)

    try:
        road_geoms = extract_geometries(road_geom, allowed_kinds=("LineString", "MultiLineString"))
    except _GEOM_ERRORS as exc:
        raise ValueError("Invalid road_geom") from exc
    if not road_geoms:
        raise ValueError("road_geom is empty")
    road_wgs = unary_union(road_geoms) if len(road_geoms) > 1 else road_geoms[0]

    if not parcels:
        return {
            "operator_rev": NETWORK_SUBDIVISION_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "reason_code": "NO_PARCELS",
            "existing_width_m": w_old,
            "proposed_width_m": w_new,
            "min_buildable_area_m2": min_area,
            "widening_strip_area_m2": 0.0,
            "total_deducted_area_m2": 0.0,
            "area_conservation_error_m2": 0.0,
            "parcels": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    parsed_parcels = _parse_named_parcels(parcels)
    plane = build_analysis_plane(
        [road_wgs, *[p["wgs_geom"] for p in parsed_parcels]],
        crs="EPSG:4326",
        analysis_crs=crs_norm,
    )

    road_proj = plane.project(road_wgs)
    old_corridor = road_proj.buffer(w_old / 2.0, cap_style="flat")
    new_corridor = road_proj.buffer(w_new / 2.0, cap_style="flat")
    widening_strip = new_corridor.difference(old_corridor)

    overlay_features: list[dict[str, Any]] = []
    ws_gj = safe_geojson_output(plane, widening_strip)
    if ws_gj is not None:
        overlay_features.append({
            "type": "Feature",
            "geometry": ws_gj,
            "properties": {
                "layer": "road_widening_strip",
                "existing_width_m": w_old,
                "proposed_width_m": w_new,
                "area_m2": round(float(widening_strip.area), 2),
            },
        })

    parcel_rows: list[dict[str, Any]] = []
    max_cons_err = 0.0
    total_deducted = 0.0
    blocked_parcels: list[str] = []

    for p in parsed_parcels:
        p_proj = plane.project(p["wgs_geom"])
        before_area = float(p_proj.area)
        deducted_geom = _extract_polygonal(p_proj.intersection(widening_strip))
        remaining_geom = _extract_polygonal(p_proj.difference(widening_strip))
        deducted_area = float(deducted_geom.area) if deducted_geom is not None else 0.0
        remaining_area = float(remaining_geom.area) if remaining_geom is not None else 0.0
        cons_err = abs(before_area - (remaining_area + deducted_area))
        max_cons_err = max(max_cons_err, cons_err)
        total_deducted += deducted_area

        below_min = (deducted_area > 1e-4) and (remaining_area < min_area - 1e-6)
        if below_min:
            blocked_parcels.append(p["parcel_id"])

        rem_gj = safe_geojson_output(plane, remaining_geom) if remaining_geom is not None else None
        ded_gj = safe_geojson_output(plane, deducted_geom) if deducted_geom is not None else None

        row = {
            "parcel_id": p["parcel_id"],
            "before_area_m2": round(before_area, 4),
            "deducted_area_m2": round(deducted_area, 4),
            "remaining_area_m2": round(remaining_area, 4),
            "area_conservation_error_m2": round(cons_err, 6),
            "below_min_buildable_area": below_min,
            "remaining_geometry": rem_gj,
        }
        parcel_rows.append(row)

        if rem_gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": rem_gj,
                "properties": {
                    "layer": "parcel_remaining",
                    "parcel_id": p["parcel_id"],
                    "remaining_area_m2": round(remaining_area, 2),
                    "below_min_buildable_area": below_min,
                },
            })
        if ded_gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": ded_gj,
                "properties": {
                    "layer": "parcel_deducted_strip",
                    "parcel_id": p["parcel_id"],
                    "deducted_area_m2": round(deducted_area, 2),
                },
            })

    if max_cons_err > 0.01:
        overall_status = "blocked"
        reason_code = "AREA_CONSERVATION_VIOLATION"
    elif blocked_parcels:
        overall_status = "blocked"
        reason_code = "BELOW_MIN_BUILDABLE_AREA"
    else:
        overall_status = "ok"
        reason_code = "OK"

    return {
        "operator_rev": NETWORK_SUBDIVISION_REV,
        "analysis_crs": plane.dst.to_string(),
        "status": overall_status,
        "reason_code": reason_code,
        "existing_width_m": w_old,
        "proposed_width_m": w_new,
        "min_buildable_area_m2": min_area,
        "widening_strip_area_m2": round(float(widening_strip.area), 4),
        "total_deducted_area_m2": round(total_deducted, 4),
        "area_conservation_error_m2": round(max_cons_err, 6),
        "blocked_parcel_ids": blocked_parcels,
        "parcels": parcel_rows,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# Operator 3: Intersection Corner Sight Chamfer (切角)
# ---------------------------------------------------------------------------

def _clean_ring_corners(ring_coords: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Deduplicate consecutive points and strip near-collinear interior vertices."""
    raw = [(float(c[0]), float(c[1])) for c in ring_coords[:-1]]
    dedup: list[tuple[float, float]] = []
    for pt in raw:
        if not dedup or math.hypot(pt[0] - dedup[-1][0], pt[1] - dedup[-1][1]) > 1e-4:
            dedup.append(pt)
    if len(dedup) >= 2 and math.hypot(dedup[0][0] - dedup[-1][0], dedup[0][1] - dedup[-1][1]) <= 1e-4:
        dedup.pop()
    if len(dedup) < 3:
        return dedup

    corners: list[tuple[float, float]] = []
    n = len(dedup)
    for i in range(n):
        prev_pt = dedup[(i - 1) % n]
        cur_pt = dedup[i]
        next_pt = dedup[(i + 1) % n]
        v1 = (prev_pt[0] - cur_pt[0], prev_pt[1] - cur_pt[1])
        v2 = (next_pt[0] - cur_pt[0], next_pt[1] - cur_pt[1])
        l1 = math.hypot(*v1)
        l2 = math.hypot(*v2)
        if l1 <= 1e-6 or l2 <= 1e-6:
            continue
        cos_a = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
        angle_deg = math.degrees(math.acos(cos_a))
        if angle_deg < 179.5:
            corners.append(cur_pt)
    return corners


def _find_road_intersections(road_lines: list[LineString]) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    n = len(road_lines)
    for i in range(n):
        for j in range(i + 1, n):
            inter = road_lines[i].intersection(road_lines[j])
            if not inter.is_empty:
                pts.extend(_extract_points(inter))

    # Deduplicate within 0.1 m
    cluster = _VertexCluster(0.1)
    for x, y in pts:
        cluster.get_or_add(x, y)
    return cluster.nodes


def apply_intersection_sight_chamfer(
    parcel_geom: dict[str, Any],
    road_geoms: list[Any],
    *,
    chamfer_m: float = 5.0,
    proximity_tolerance_m: float = 25.0,
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Detect street-corner vertices adjacent to road intersections and clip symmetric sight triangles."""
    ch = _require_finite_float(chamfer_m, "chamfer_m", strictly_positive=True, max_val=50.0)
    prox = _require_finite_float(
        proximity_tolerance_m,
        "proximity_tolerance_m",
        strictly_positive=True,
        max_val=200.0,
    )
    crs_norm = _normalize_analysis_crs(analysis_crs)

    try:
        p_geoms = extract_geometries(parcel_geom, allowed_kinds=("Polygon", "MultiPolygon"))
    except _GEOM_ERRORS as exc:
        raise ValueError("Invalid parcel_geom") from exc
    if not p_geoms:
        raise ValueError("parcel_geom is empty")
    parcel_wgs = unary_union(p_geoms) if len(p_geoms) > 1 else p_geoms[0]

    road_wgs_list: list[Any] = []
    for idx, rg in enumerate(road_geoms or []):
        try:
            g_src = rg.get("geometry", rg) if isinstance(rg, dict) else rg
            road_wgs_list.extend(extract_geometries(g_src, allowed_kinds=("LineString", "MultiLineString")))
        except _GEOM_ERRORS as exc:
            raise ValueError(f"road_geoms[{idx}]: invalid line geometry") from exc

    if not road_wgs_list:
        return {
            "operator_rev": NETWORK_SUBDIVISION_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "reason_code": "NO_ROADS",
            "chamfer_m": ch,
            "chamfered_corner_count": 0,
            "before_area_m2": None,
            "after_area_m2": None,
            "deducted_area_m2": 0.0,
            "area_conservation_error_m2": 0.0,
            "chamfered_parcel_geojson": None,
            "corners": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    plane = build_analysis_plane([parcel_wgs, *road_wgs_list], crs="EPSG:4326", analysis_crs=crs_norm)
    parcel_proj = plane.project(parcel_wgs)
    if not isinstance(parcel_proj, Polygon):
        # Select largest exterior polygon part if MultiPolygon
        parcel_proj = max(parcel_proj.geoms, key=lambda g: g.area)

    road_projs = [part for rg in road_wgs_list for part in _iter_line_parts(plane.project(rg))]
    intersections = _find_road_intersections(road_projs)

    before_area = float(parcel_proj.area)
    ring_corners = _clean_ring_corners(list(parcel_proj.exterior.coords))
    m = len(ring_corners)

    # Pre-evaluate every exterior vertex's angle, edge vectors, and convexity
    vertex_info: list[dict[str, Any]] = []
    for i in range(m):
        prev_pt = ring_corners[(i - 1) % m]
        cur_pt = ring_corners[i]
        next_pt = ring_corners[(i + 1) % m]
        e1 = (prev_pt[0] - cur_pt[0], prev_pt[1] - cur_pt[1])
        e2 = (next_pt[0] - cur_pt[0], next_pt[1] - cur_pt[1])
        l1 = math.hypot(*e1)
        l2 = math.hypot(*e2)
        if l1 <= 1e-6 or l2 <= 1e-6:
            continue
        u1 = (e1[0] / l1, e1[1] / l1)
        u2 = (e2[0] / l2, e2[1] / l2)
        cos_a = max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))
        angle_deg = math.degrees(math.acos(cos_a))
        probe_d = min(0.25, l1 * 0.25, l2 * 0.25)
        probe_pt = Point(
            cur_pt[0] + (u1[0] + u2[0]) * 0.5 * probe_d,
            cur_pt[1] + (u1[1] + u2[1]) * 0.5 * probe_d,
        )
        is_convex = bool(parcel_proj.covers(probe_pt))
        vertex_info.append({
            "idx": i,
            "xy": cur_pt,
            "u1": u1,
            "u2": u2,
            "l1": l1,
            "l2": l2,
            "angle_deg": angle_deg,
            "is_convex": is_convex,
        })

    # Match each road intersection to its single nearest visible exterior corner within proximity
    selected_by_idx: dict[int, tuple[dict[str, Any], float]] = {}
    for ix, iy in intersections:
        ipt = Point(ix, iy)
        best_v: tuple[float, dict[str, Any]] | None = None
        for v in vertex_info:
            if not v["is_convex"]:
                continue
            if not (45.0 <= v["angle_deg"] <= 135.0):
                continue
            vpt = Point(v["xy"])
            d = float(vpt.distance(ipt))
            if d > prox:
                continue
            if d > 0.1:
                ray = LineString([v["xy"], (ix, iy)])
                if ray.intersection(parcel_proj).length > 0.2:
                    continue
            if best_v is None or d < best_v[0]:
                best_v = (d, v)
        if best_v is not None:
            d, v = best_v
            prev_match = selected_by_idx.get(v["idx"])
            if prev_match is None or d < prev_match[1]:
                selected_by_idx[v["idx"]] = (v, d)

    triangles: list[Polygon] = []
    corner_records: list[dict[str, Any]] = []
    edge_too_short = False

    # Check adjacent selected corners sharing an edge for sight-chamfer overlap (2 * chamfer_m)
    for v_idx in sorted(selected_by_idx):
        next_idx = (v_idx + 1) % m
        if next_idx in selected_by_idx:
            p_cur = ring_corners[v_idx]
            p_next = ring_corners[next_idx]
            shared_len = math.hypot(p_next[0] - p_cur[0], p_next[1] - p_cur[1])
            if shared_len <= 2.0 * ch + 1e-4:
                edge_too_short = True

    for v_idx in sorted(selected_by_idx):
        v, dist_m = selected_by_idx[v_idx]
        if v["l1"] <= ch + 1e-4 or v["l2"] <= ch + 1e-4:
            edge_too_short = True
            continue
        cx, cy = v["xy"]
        p1 = (cx + v["u1"][0] * ch, cy + v["u1"][1] * ch)
        p2 = (cx + v["u2"][0] * ch, cy + v["u2"][1] * ch)
        tri = Polygon([v["xy"], p1, p2, v["xy"]])
        if not tri.is_valid or tri.is_empty:
            continue
        clipped_tri = _extract_polygonal(tri.intersection(parcel_proj))
        if clipped_tri is None:
            continue
        triangles.append(clipped_tri)
        corner_records.append({
            "vertex_index": v_idx,
            "angle_deg": round(v["angle_deg"], 2),
            "intersection_distance_m": round(dist_m, 2),
            "deducted_area_m2": round(float(clipped_tri.area), 4),
        })

    if not edge_too_short and len(triangles) >= 2:
        for i_t in range(len(triangles)):
            for j_t in range(i_t + 1, len(triangles)):
                if float(triangles[i_t].intersection(triangles[j_t]).area) > 1e-6:
                    edge_too_short = True
                    break
            if edge_too_short:
                break

    if triangles:
        tri_union = unary_union(triangles)
        chamfered_geom = _extract_polygonal(parcel_proj.difference(tri_union))
        deducted_area = float(parcel_proj.intersection(tri_union).area)
    else:
        chamfered_geom = parcel_proj
        deducted_area = 0.0

    after_area = float(chamfered_geom.area) if chamfered_geom is not None else 0.0
    cons_err = abs(before_area - (after_area + deducted_area))

    chamfered_gj = safe_geojson_output(plane, chamfered_geom) if chamfered_geom is not None else None
    overlay_features: list[dict[str, Any]] = []
    for rp in road_projs:
        rgj = safe_geojson_output(plane, rp)
        if rgj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": rgj,
                "properties": {"layer": "road_reference"},
            })
    if chamfered_gj is not None:
        overlay_features.append({
            "type": "Feature",
            "geometry": chamfered_gj,
            "properties": {
                "layer": "chamfered_parcel",
                "chamfer_m": ch,
                "chamfered_corner_count": len(corner_records),
                "after_area_m2": round(after_area, 2),
            },
        })
    for idx_t, tri in enumerate(triangles):
        tgj = safe_geojson_output(plane, tri)
        if tgj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": tgj,
                "properties": {
                    "layer": "sight_chamfer_triangle",
                    "corner_order": idx_t + 1,
                    "deducted_area_m2": round(float(tri.area), 4),
                },
            })

    if edge_too_short or chamfered_geom is None:
        status = "blocked"
        reason_code = "CHAMFER_EXCEEDS_EDGE_LENGTH"
    elif cons_err > 0.01:
        status = "blocked"
        reason_code = "AREA_CONSERVATION_VIOLATION"
    else:
        status = "ok"
        reason_code = "OK"

    return {
        "operator_rev": NETWORK_SUBDIVISION_REV,
        "analysis_crs": plane.dst.to_string(),
        "status": status,
        "reason_code": reason_code,
        "chamfer_m": ch,
        "chamfered_corner_count": len(corner_records),
        "before_area_m2": round(before_area, 4),
        "after_area_m2": round(after_area, 4),
        "deducted_area_m2": round(deducted_area, 4),
        "area_conservation_error_m2": round(cons_err, 6),
        "chamfered_parcel_geojson": chamfered_gj,
        "corners": corner_records,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# Operator 4: Area-Conserving Parcel Split / Merge (分宗 / 合宗)
# ---------------------------------------------------------------------------

def _obb_axes(poly: Polygon | MultiPolygon) -> tuple[tuple[float, float], tuple[float, float]]:
    """Return unit vectors (u_major, u_minor) of the parcel's minimum rotated rectangle."""
    mrr = poly.minimum_rotated_rectangle
    if isinstance(mrr, Polygon):
        coords = list(mrr.exterior.coords)
        if len(coords) >= 4:
            v1 = (coords[1][0] - coords[0][0], coords[1][1] - coords[0][1])
            v2 = (coords[2][0] - coords[1][0], coords[2][1] - coords[1][1])
            l1 = math.hypot(*v1)
            l2 = math.hypot(*v2)
            if l1 > 1e-6 and l2 > 1e-6:
                u1 = (v1[0] / l1, v1[1] / l1)
                u2 = (v2[0] / l2, v2[1] / l2)
                return (u1, u2) if l1 >= l2 else (u2, u1)
    return ((1.0, 0.0), (0.0, 1.0))


def _bisect_slab_x(
    poly_rot,
    x_start: float,
    x_max: float,
    y_lo: float,
    y_hi: float,
    target_area: float,
) -> float | None:
    """Find x_cut in [x_start, x_max] where area(poly_rot ∩ [x_start, x_cut]) == target_area."""
    if x_start >= x_max - 1e-9:
        return None
    full_rem = float(poly_rot.intersection(box(x_start, y_lo, x_max, y_hi)).area)
    if full_rem + 1e-6 < target_area:
        return None
    lo, hi = x_start, x_max
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        a_mid = float(poly_rot.intersection(box(x_start, y_lo, mid, y_hi)).area)
        if a_mid < target_area:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _solve_split_cuts(
    poly_rot,
    norm_ratios: list[float],
    road_width_m: float,
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]] | None:
    """Solve exact child x-intervals and internal road x-intervals in rotated OBB frame."""
    xmin, ymin, xmax, ymax = poly_rot.bounds
    pad = max(xmax - xmin, ymax - ymin, 10.0) + 100.0
    y_lo, y_hi = ymin - pad, ymax + pad
    k = len(norm_ratios)
    parent_area = float(poly_rot.area)

    if road_width_m <= 1e-9:
        child_spans: list[tuple[float, float]] = []
        cur_x = xmin
        for i in range(k - 1):
            x_cut = _bisect_slab_x(poly_rot, cur_x, xmax, y_lo, y_hi, norm_ratios[i] * parent_area)
            if x_cut is None:
                return None
            child_spans.append((cur_x, x_cut))
            cur_x = x_cut
        child_spans.append((cur_x, xmax))
        return child_spans, []

    if (k - 1) * road_width_m >= (xmax - xmin) - 1e-3:
        return None

    def _eval_net_area(s_trial: float) -> tuple[float, list[tuple[float, float]], list[tuple[float, float]]] | None:
        c_spans: list[tuple[float, float]] = []
        r_spans: list[tuple[float, float]] = []
        cur_x = xmin
        for i in range(k - 1):
            x_cut = _bisect_slab_x(poly_rot, cur_x, xmax, y_lo, y_hi, norm_ratios[i] * s_trial)
            if x_cut is None:
                return None
            c_spans.append((cur_x, x_cut))
            r_end = x_cut + road_width_m
            if r_end >= xmax - 1e-9:
                return None
            r_spans.append((x_cut, r_end))
            cur_x = r_end
        c_spans.append((cur_x, xmax))
        last_area = float(poly_rot.intersection(box(cur_x, y_lo, xmax, y_hi)).area)
        residual = last_area - norm_ratios[-1] * s_trial
        return residual, c_spans, r_spans

    lo_s, hi_s = 0.0, parent_area
    best_spans: tuple[list[tuple[float, float]], list[tuple[float, float]]] | None = None
    for _ in range(55):
        mid_s = 0.5 * (lo_s + hi_s)
        ev = _eval_net_area(mid_s)
        if ev is None:
            hi_s = mid_s
            continue
        residual, c_spans, r_spans = ev
        best_spans = (c_spans, r_spans)
        if residual > 0.0:
            lo_s = mid_s
        else:
            hi_s = mid_s
    return best_spans


def subdivide_or_merge_parcels(
    parcels: list[dict[str, Any]],
    *,
    op: str,
    split_axis: str = "minor",
    split_ratios: list[float] | None = None,
    split_line_road_ref: str | None = None,
    road_geoms: list[dict[str, Any]] | None = None,
    internal_road_width_m: float = 0.0,
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Perform area-conserving parcel split (`split_by_ratio`) or contiguity-checked merge (`merge`)."""
    op_clean = str(op or "").strip().lower()
    if op_clean not in _ALLOWED_SUBDIVIDE_OPS:
        raise ValueError(f"Unsupported op: {op!r} (expected one of {sorted(_ALLOWED_SUBDIVIDE_OPS)})")
    crs_norm = _normalize_analysis_crs(analysis_crs)

    if not parcels:
        return {
            "operator_rev": NETWORK_SUBDIVISION_REV,
            "analysis_crs": None,
            "op": op_clean,
            "status": "insufficient_data",
            "reason_code": "NO_PARCELS",
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    parsed_parcels = _parse_named_parcels(parcels)

    if op_clean == "merge":
        if len(parsed_parcels) < 2:
            raise ValueError("merge requires at least 2 parcels")
        plane = build_analysis_plane(
            [p["wgs_geom"] for p in parsed_parcels],
            crs="EPSG:4326",
            analysis_crs=crs_norm,
        )
        proj_list = [plane.project(p["wgs_geom"]) for p in parsed_parcels]
        sum_input_area = float(sum(g.area for g in proj_list))

        # Contiguity graph: edge if distance <= 0.5 m
        cg = nx.Graph()
        n = len(proj_list)
        for i in range(n):
            cg.add_node(i)
        for i in range(n):
            for j in range(i + 1, n):
                d = float(proj_list[i].distance(proj_list[j]))
                if d <= _CONTIGUITY_TOL_M + 1e-9:
                    cg.add_edge(i, j, distance_m=d)

        overlay_features: list[dict[str, Any]] = []
        for p, g in zip(parsed_parcels, proj_list, strict=True):
            gj = safe_geojson_output(plane, g)
            if gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": gj,
                    "properties": {
                        "layer": "source_parcel",
                        "parcel_id": p["parcel_id"],
                        "area_m2": round(float(g.area), 2),
                    },
                })

        if not nx.is_connected(cg):
            comps = list(nx.connected_components(cg))
            inter_comp_gap = math.inf
            for c_idx in range(len(comps)):
                for d_idx in range(c_idx + 1, len(comps)):
                    for i in comps[c_idx]:
                        for j in comps[d_idx]:
                            inter_comp_gap = min(
                                inter_comp_gap,
                                float(proj_list[i].distance(proj_list[j])),
                            )
            return {
                "operator_rev": NETWORK_SUBDIVISION_REV,
                "analysis_crs": plane.dst.to_string(),
                "op": "merge",
                "status": "blocked",
                "reason_code": "NON_CONTIGUOUS_PARCELS",
                "component_count": len(comps),
                "min_gap_m": round(inter_comp_gap, 3) if math.isfinite(inter_comp_gap) else None,
                "sum_input_area_m2": round(sum_input_area, 4),
                "merged_parcel": None,
                "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
                "disclaimer": LEGAL_DISCLAIMER,
            }

        raw_union = unary_union(proj_list)
        union_area = float(raw_union.area)
        merged_geom = raw_union
        if not isinstance(merged_geom, Polygon):
            # Bridge tiny <= 0.5 m digitization slivers so merged result is a single Polygon
            eps = 0.26
            closed = _extract_polygonal(merged_geom.buffer(eps, join_style="mitre").buffer(-eps, join_style="mitre"))
            if isinstance(closed, Polygon):
                merged_geom = closed

        merged_area = float(merged_geom.area)
        merge_cons_err = abs(merged_area - union_area)
        if not isinstance(merged_geom, Polygon) or merge_cons_err > 0.05:
            return {
                "operator_rev": NETWORK_SUBDIVISION_REV,
                "analysis_crs": plane.dst.to_string(),
                "op": "merge",
                "status": "blocked",
                "reason_code": "AREA_CONSERVATION_VIOLATION",
                "sum_input_area_m2": round(sum_input_area, 4),
                "union_area_m2": round(union_area, 4),
                "overlap_area_m2": round(max(0.0, sum_input_area - union_area), 4),
                "area_conservation_error_m2": round(merge_cons_err, 6),
                "merged_parcel": None,
                "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
                "disclaimer": LEGAL_DISCLAIMER,
            }

        merged_gj = safe_geojson_output(plane, merged_geom)
        source_ids = [p["parcel_id"] for p in parsed_parcels]
        merged_id = f"merged_{'_'.join(source_ids[:3])}"[:80]

        if merged_gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": merged_gj,
                "properties": {
                    "layer": "merged_parcel",
                    "parcel_id": merged_id,
                    "source_parcel_ids": source_ids,
                    "area_m2": round(merged_area, 2),
                },
            })

        return {
            "operator_rev": NETWORK_SUBDIVISION_REV,
            "analysis_crs": plane.dst.to_string(),
            "op": "merge",
            "status": "ok",
            "reason_code": "OK",
            "sum_input_area_m2": round(sum_input_area, 4),
            "union_area_m2": round(union_area, 4),
            "overlap_area_m2": round(max(0.0, sum_input_area - union_area), 4),
            "area_conservation_error_m2": round(merge_cons_err, 6),
            "merged_parcel": {
                "parcel_id": merged_id,
                "source_parcel_ids": source_ids,
                "area_m2": round(merged_area, 4),
                "geometry": merged_gj,
            },
            "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    # op == "split_by_ratio"
    if len(parsed_parcels) != 1:
        raise ValueError("split_by_ratio requires exactly 1 parcel")

    axis_key = str(split_axis or "minor").strip().lower()
    if axis_key not in _ALLOWED_SPLIT_AXES:
        raise ValueError(
            f"Unsupported split_axis: {split_axis!r} (expected one of {sorted(_ALLOWED_SPLIT_AXES)})"
        )
    axis_mode = _ALLOWED_SPLIT_AXES[axis_key]

    road_w = _require_finite_float(internal_road_width_m, "internal_road_width_m", min_val=0.0, max_val=100.0)

    raw_ratios = [0.5, 0.5] if split_ratios is None else list(split_ratios)
    if len(raw_ratios) < 2:
        raise ValueError("split_ratios must contain at least 2 positive numbers")
    clean_ratios = [
        _require_finite_float(r, f"split_ratios[{i}]", strictly_positive=True)
        for i, r in enumerate(raw_ratios)
    ]
    ratio_sum = sum(clean_ratios)
    norm_ratios = [r / ratio_sum for r in clean_ratios]

    parsed_roads: list[dict[str, Any]] = []
    if axis_mode == "by_road_ref":
        if not isinstance(split_line_road_ref, str) or not split_line_road_ref.strip():
            raise ValueError("split_line_road_ref is required when split_axis='by_road_ref'")
        if not road_geoms:
            raise ValueError("road_geoms is required when split_axis='by_road_ref'")
        parsed_roads = _parse_named_roads(road_geoms)
        if split_line_road_ref.strip() not in {r["road_ref"] for r in parsed_roads}:
            raise ValueError(f"split_line_road_ref not found in road_geoms: {split_line_road_ref!r}")
    elif road_geoms:
        parsed_roads = _parse_named_roads(road_geoms)

    geom_pool = [parsed_parcels[0]["wgs_geom"], *[r["wgs_geom"] for r in parsed_roads]]
    plane = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=crs_norm)

    parent_id = parsed_parcels[0]["parcel_id"]
    parent_proj = plane.project(parsed_parcels[0]["wgs_geom"])
    parent_area = float(parent_proj.area)

    if axis_mode == "by_road_ref":
        ref_road = next(r for r in parsed_roads if r["road_ref"] == split_line_road_ref.strip())
        road_proj = plane.project(ref_road["wgs_geom"])
        parts = _iter_line_parts(road_proj)
        if not parts:
            raise ValueError("Reference road has zero span")
        longest = max(parts, key=lambda ln: ln.length)
        c0 = longest.coords[0]
        c1 = longest.coords[-1]
        dx, dy = c1[0] - c0[0], c1[1] - c0[1]
        dlen = math.hypot(dx, dy)
        if dlen <= 1e-6:
            raise ValueError("Reference road has zero span")
        # Cuts run parallel to the reference road -> advance vector is perpendicular to road
        u_adv = (-dy / dlen, dx / dlen)
    else:
        u_major, u_minor = _obb_axes(parent_proj)
        u_adv = u_major if axis_mode == "major" else u_minor

    origin = parent_proj.centroid
    angle_deg = math.degrees(math.atan2(u_adv[1], u_adv[0]))
    poly_rot = rotate(parent_proj, -angle_deg, origin=(origin.x, origin.y), use_radians=False)

    solved = _solve_split_cuts(poly_rot, norm_ratios, road_w)
    if solved is None:
        return {
            "operator_rev": NETWORK_SUBDIVISION_REV,
            "analysis_crs": plane.dst.to_string(),
            "op": "split_by_ratio",
            "status": "blocked",
            "reason_code": "INTERNAL_ROAD_EXCEEDS_PARCEL_WIDTH",
            "parent_parcel_id": parent_id,
            "parent_area_m2": round(parent_area, 4),
            "children": [],
            "internal_roads": [],
            "area_conservation_error_m2": None,
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    child_spans, road_spans = solved
    xmin, ymin, xmax, ymax = poly_rot.bounds
    pad = max(xmax - xmin, ymax - ymin, 10.0) + 100.0
    y_lo, y_hi = ymin - pad, ymax + pad

    child_geoms_proj: list[Any] = []
    for x0, x1 in child_spans:
        sliced = _extract_polygonal(poly_rot.intersection(box(x0, y_lo, x1, y_hi)))
        if sliced is None:
            continue
        restored = rotate(sliced, angle_deg, origin=(origin.x, origin.y), use_radians=False)
        child_geoms_proj.append(restored)

    road_geoms_proj: list[Any] = []
    for x0, x1 in road_spans:
        sliced = _extract_polygonal(poly_rot.intersection(box(x0, y_lo, x1, y_hi)))
        if sliced is None:
            continue
        restored = rotate(sliced, angle_deg, origin=(origin.x, origin.y), use_radians=False)
        road_geoms_proj.append(restored)

    total_child_area = float(sum(g.area for g in child_geoms_proj))
    total_road_area = float(sum(g.area for g in road_geoms_proj))
    cons_err = abs(total_child_area + total_road_area - parent_area)

    if len(child_geoms_proj) != len(norm_ratios) or cons_err > 0.05:
        return {
            "operator_rev": NETWORK_SUBDIVISION_REV,
            "analysis_crs": plane.dst.to_string(),
            "op": "split_by_ratio",
            "status": "blocked",
            "reason_code": "DEGENERATE_SPLIT_RESULT",
            "split_axis": axis_mode,
            "parent_parcel_id": parent_id,
            "parent_area_m2": round(parent_area, 4),
            "total_children_area_m2": round(total_child_area, 4),
            "total_internal_road_area_m2": round(total_road_area, 4),
            "area_conservation_error_m2": round(cons_err, 6),
            "children": [],
            "internal_roads": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    overlay_features = []
    children_out: list[dict[str, Any]] = []
    for idx_c, g in enumerate(child_geoms_proj):
        cid = f"{parent_id}_p{idx_c + 1}"
        area_c = float(g.area)
        actual_ratio = (area_c / total_child_area) if total_child_area > 1e-9 else 0.0
        gj = safe_geojson_output(plane, g)
        row = {
            "parcel_id": cid,
            "target_ratio": round(norm_ratios[idx_c], 6),
            "actual_ratio": round(actual_ratio, 6),
            "area_m2": round(area_c, 4),
            "geometry": gj,
        }
        children_out.append(row)
        if gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "subdivided_parcel",
                    "parcel_id": cid,
                    "area_m2": round(area_c, 2),
                    "actual_ratio": round(actual_ratio, 4),
                },
            })

    roads_out: list[dict[str, Any]] = []
    for idx_r, g in enumerate(road_geoms_proj):
        rid = f"{parent_id}_road_{idx_r + 1}"
        area_r = float(g.area)
        gj = safe_geojson_output(plane, g)
        row = {
            "road_id": rid,
            "width_m": road_w,
            "area_m2": round(area_r, 4),
            "geometry": gj,
        }
        roads_out.append(row)
        if gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "internal_branch_road",
                    "road_id": rid,
                    "width_m": road_w,
                    "area_m2": round(area_r, 2),
                },
            })

    return {
        "operator_rev": NETWORK_SUBDIVISION_REV,
        "analysis_crs": plane.dst.to_string(),
        "op": "split_by_ratio",
        "status": "ok",
        "reason_code": "OK",
        "split_axis": axis_mode,
        "parent_parcel_id": parent_id,
        "parent_area_m2": round(parent_area, 4),
        "total_children_area_m2": round(total_child_area, 4),
        "total_internal_road_area_m2": round(total_road_area, 4),
        "area_conservation_error_m2": round(cons_err, 6),
        "children": children_out,
        "internal_roads": roads_out,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# Isolated DuckDB Draft Store (`network_subdivision_drafts`)
# ---------------------------------------------------------------------------

def _init_network_subdivision_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS network_subdivision_drafts (
            project_id VARCHAR NOT NULL,
            draft_id VARCHAR NOT NULL,
            op_kind VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            operator_rev VARCHAR NOT NULL,
            analysis_crs VARCHAR,
            request_json VARCHAR NOT NULL,
            result_json VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, draft_id)
        )
    """)


class NetworkSubdivisionStore:
    """Isolated DuckDB store for road/parcel subdivision drafts in harness-proposals.duckdb."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_dict(row) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "draft_id": row[1],
            "op_kind": row[2],
            "title": row[3],
            "status": row[4],
            "reason_code": row[5],
            "operator_rev": row[6],
            "analysis_crs": row[7],
            "request": json.loads(row[8]),
            "result": json.loads(row[9]),
            "created_at": row[10],
        }

    def save_draft(
        self,
        *,
        op_kind: str,
        title: str,
        request_payload: dict[str, Any],
        result: dict[str, Any],
        draft_id: str | None = None,
    ) -> dict[str, Any]:
        did = (
            _check_ref(draft_id, "INVALID_DRAFT_ID")
            if draft_id is not None
            else f"net_{uuid4().hex[:12]}"
        )
        clean_op = str(op_kind or "").strip()[:40]
        if not clean_op:
            raise StoreError("INVALID_OP_KIND")
        clean_title = str(title or "").strip()[:120] or f"{clean_op}_{did[-6:]}"
        now = _now_iso()
        req_json = _encode(request_payload if isinstance(request_payload, dict) else {})
        res_json = _encode(result if isinstance(result, dict) else {})

        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_network_subdivision_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    exists = db.execute(
                        "SELECT 1 FROM network_subdivision_drafts WHERE project_id = ? AND draft_id = ?",
                        [self.project_id, did],
                    ).fetchone()
                    if exists is not None:
                        raise StoreError("DUPLICATE_DRAFT_ID", 409)
                    db.execute(
                        """
                        INSERT INTO network_subdivision_drafts(
                            project_id, draft_id, op_kind, title, status, reason_code,
                            operator_rev, analysis_crs, request_json, result_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            did,
                            clean_op,
                            clean_title,
                            str(result.get("status") or "ok")[:32],
                            str(result.get("reason_code") or "OK")[:64],
                            str(result.get("operator_rev") or NETWORK_SUBDIVISION_REV)[:40],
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
        return self.get_draft(did)

    def list_drafts(self, *, op_kind: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        cap = parse_store_limit(limit, default=None)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "network_subdivision_drafts"):
                    return []
                op_filter = str(op_kind).strip() if op_kind is not None else ""
                if op_filter:
                    rows = db.execute(
                        """
                        SELECT project_id, draft_id, op_kind, title, status, reason_code,
                               operator_rev, analysis_crs, request_json, result_json, created_at
                        FROM network_subdivision_drafts
                        WHERE project_id = ? AND op_kind = ?
                        ORDER BY created_at DESC, draft_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, op_filter, cap],
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT project_id, draft_id, op_kind, title, status, reason_code,
                               operator_rev, analysis_crs, request_json, result_json, created_at
                        FROM network_subdivision_drafts
                        WHERE project_id = ?
                        ORDER BY created_at DESC, draft_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, cap],
                    ).fetchall()
                return [self._row_to_dict(r) for r in rows]

    def get_draft(self, draft_id: str) -> dict[str, Any]:
        did = _check_ref(draft_id, "INVALID_DRAFT_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                raise StoreError("DRAFT_NOT_FOUND", 404)
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "network_subdivision_drafts"):
                    raise StoreError("DRAFT_NOT_FOUND", 404)
                row = db.execute(
                    """
                    SELECT project_id, draft_id, op_kind, title, status, reason_code,
                           operator_rev, analysis_crs, request_json, result_json, created_at
                    FROM network_subdivision_drafts
                    WHERE project_id = ? AND draft_id = ?
                    """,
                    [self.project_id, did],
                ).fetchone()
                if row is None:
                    raise StoreError("DRAFT_NOT_FOUND", 404)
                return self._row_to_dict(row)
