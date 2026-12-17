"""Deterministic operations on *local snapshot* geometries (no model geometry, no I/O).

Inputs are GeoJSON-shaped mappings in the declared source CRS, always x/y.
Only the caller can resolve snapshot-bound IDs and authorized evidence references.
Measurements are planar. Keep the same analysis_crs across a comparison.
"""
from __future__ import annotations

import heapq
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from statistics import median

from pyproj import CRS, Transformer
from pyproj.exceptions import ProjError
from shapely import STRtree, get_coordinates
from shapely.errors import ShapelyError
from shapely.geometry import LineString, Point, mapping, shape
from shapely.ops import transform, unary_union

SPATIAL_REV = "r0.2"
TOLERANCE_M = 0.01
# Local design blocks only. Never reinterpret a declared CRS or wrap a dateline.
_AUTO_SEAM_DEG = 0.05
_GEOM_ERRORS = (TypeError, KeyError, ValueError, IndexError, AttributeError, OverflowError, ShapelyError, ProjError)


def _result(status, reason, plane=None, **data):
    return {
        "status": status, "reason_code": reason, "operator_rev": SPATIAL_REV,
        "analysis_crs": plane.dst.to_string() if plane else None,
        "source_crs": plane.src.to_string() if plane else None,
        "tolerance_m": TOLERANCE_M, **data,
    }


def _missing(reason, plane=None, **data):
    return _result("insufficient_data", reason, plane, **data)


def _num(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def _id(value):
    return isinstance(value, str) and bool(value.strip())


def _geometry(record, kinds=None):
    if not isinstance(record, dict):
        raise ValueError("invalid_geometry")
    geo = record.get("geometry", record)
    if not isinstance(geo, dict) or geo.get("type") not in {
        "Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon",
    }:
        raise ValueError("invalid_geometry")
    if kinds and geo["type"] not in kinds:
        raise ValueError("invalid_geometry")
    # Shapely can auto-close an open polygon; never silently repair source features.
    if geo["type"] in ("Polygon", "MultiPolygon"):
        parts = [geo["coordinates"]] if geo["type"] == "Polygon" else geo["coordinates"]
        for part in parts:
            for ring in part:
                if len(ring) < 4 or ring[0] != ring[-1]:
                    raise ValueError("invalid_geometry")
    geom = shape(geo)
    if (geom.is_empty or not geom.is_valid or geom.has_z or
            not all(math.isfinite(v) for xy in get_coordinates(geom) for v in xy)):
        raise ValueError("invalid_geometry")
    if geom.geom_type in ("LineString", "MultiLineString") and not geom.is_simple:
        raise ValueError("invalid_geometry")
    return geom


@lru_cache(maxsize=32)
def _crs(name):
    # Only declared authority codes; no PROJ strings, supplied paths or network resources.
    if isinstance(name, int):
        name = f"EPSG:{name}"
    if not isinstance(name, str) or not re.fullmatch(r"(?i)(EPSG:[0-9]{4,6}|OGC:CRS84)", name):
        raise ValueError("invalid_crs")
    return CRS.from_user_input(name)


@lru_cache(maxsize=64)
def _xy(src, dst):
    return Transformer.from_crs(src, dst, always_xy=True, allow_ballpark=False).transform


@dataclass(frozen=True)
class _Plane:
    src: CRS
    dst: CRS
    auto_utm: tuple[float, float] | None = None

    def project(self, geom):
        geographic = self.src.is_geographic
        lonlat_bounds = geographic or self.auto_utm is not None or self.src.to_epsg() == 3857
        if lonlat_bounds:
            x0, y0, x1, y1 = geom.bounds
            if not geographic:  # Web Mercator (monotone axes)
                if max(abs(x0), abs(x1)) > 20037508.343:
                    raise ValueError("invalid_coordinates")
                invert = _xy(self.src, _crs(4326))
                x0, y0 = invert(x0, y0)
                x1, y1 = invert(x1, y1)
            if not (-180 <= x0 <= x1 <= 180 and x1 - x0 <= 180 and -90 <= y0 <= y1 <= 90):
                raise ValueError("invalid_coordinates")
        if lonlat_bounds and (self.auto_utm or self.dst.utm_zone):
            west, south, east, north = self.dst.area_of_use.bounds
            if not (west <= x0 <= x1 <= east and south <= y0 <= y1 <= north):
                # One UTM plane for the whole block, even across the equator.
                # Bound *all* vertices, not just the centroid of a long feature.
                if not self.auto_utm:
                    raise ValueError("outside_crs_area")
                lon, lat = self.auto_utm
                if not (-80 <= y0 <= y1 <= 84 and
                        max(abs(x0 - lon), abs(x1 - lon), abs(y0 - lat), abs(y1 - lat)) <= _AUTO_SEAM_DEG):
                    raise ValueError("outside_crs_area")
        projected = geom if self.src == self.dst else transform(_xy(self.src, self.dst), geom)
        if projected.is_empty or not projected.is_valid or not all(map(math.isfinite, projected.bounds)):
            raise ValueError("invalid_coordinates")
        # Wrong projection belt/axis must not contaminate even a single edge.
        if not self.auto_utm and self.dst.area_of_use:
            p = projected.centroid
            lon, lat = _xy(self.dst, self.dst.geodetic_crs)(p.x, p.y)
            west, south, east, north = self.dst.area_of_use.bounds
            if not (south <= lat <= north and (west <= lon <= east if west <= east else lon >= west or lon <= east)):
                raise ValueError("outside_crs_area")
        return projected

    def output(self, geom):
        if self.src != self.dst:
            geom = transform(_xy(self.dst, self.src), geom)
        return mapping(geom)


def _plane(crs, anchor, analysis_crs=None):
    src = _crs(crs)
    code = src.to_epsg()
    if not (src.is_projected or code in (4326, 4490) or src.to_string() == "OGC:CRS84"):
        raise ValueError("invalid_crs")
    auto_utm = None
    if analysis_crs is not None:
        dst = _crs(analysis_crs)
    elif src.is_projected and code != 3857:
        dst = src
    else:
        center = anchor.centroid
        lon, lat = center.x, center.y
        if code == 3857:
            lon, lat = _xy(src, _crs(4326))(lon, lat)
        if not (-180 <= lon <= 180 and -80 <= lat <= 84):
            raise ValueError("invalid_coordinates")
        if code == 4490:
            # CGCS2000, 3-degree Gauss-Krüger CM 75E through CM 135E.
            if not (73.5 <= lon <= 136.5 and 0 <= lat <= 55):
                raise ValueError("invalid_coordinates")
            dst = _crs(4534 + min(20, math.floor((lon - 73.5) / 3)))
        else:
            auto_utm = (lon, lat)
            zone = min(60, math.floor((lon + 180) / 6) + 1)
            dst = _crs((32600 if lat >= 0 else 32700) + zone)
    if (not dst.is_projected or dst.to_epsg() == 3857 or len(dst.axis_info) != 2 or
            any(axis.unit_conversion_factor != 1.0 for axis in dst.axis_info)):
        raise ValueError("invalid_crs")
    plane = _Plane(src, dst, auto_utm)
    plane.project(anchor)
    return plane


_POLYGONS = ("Polygon", "MultiPolygon")
_LINES = ("LineString", "MultiLineString")


def validate_geometry(geometry, allowed_scope, locked_features, crs, *, width_m=0.0, analysis_crs=None,
                      projection_anchor=None):
    """Require the entire intervention (including route width) to fit, without clipping.

    A locked feature touching the footprint is a conflict; touching only the redline is
    allowed. Use flat end caps: width means full width between existing anchors.
    """
    plane = None
    try:
        if not _num(width_m) or width_m < 0:
            return _result("blocked", "invalid_width", area_m2=None, length_m=None)
        scope = _geometry(allowed_scope, _POLYGONS)
        anchor = scope if projection_anchor is None else _geometry(projection_anchor, _POLYGONS)
        plane = _plane(crs, anchor, analysis_crs)
        area = plane.project(scope)
        geom = plane.project(_geometry(geometry))
        if width_m and geom.geom_type not in _LINES:
            return _result("blocked", "width_requires_line", plane, area_m2=None, length_m=None)
        footprint = geom.buffer(width_m / 2, cap_style="flat") if width_m else geom
        if footprint.is_empty or not footprint.is_valid:
            raise ValueError("invalid_geometry")
        if not area.covers(footprint):
            return _result("blocked", "outside_scope", plane, area_m2=None, length_m=None)
        for locked in locked_features:
            if footprint.intersects(plane.project(_geometry(locked))):
                return _result("blocked", "locked_conflict", plane, area_m2=None, length_m=None,
                               conflict_ref=locked.get("feature_ref") or locked.get("stable_uid"))
        return _result("ok", "ok", plane, geometry=plane.output(geom), footprint=plane.output(footprint),
                       width_m=width_m, area_m2=footprint.area, length_m=geom.length)
    except _GEOM_ERRORS:
        return _missing("invalid_geometry_or_crs", plane, area_m2=None, length_m=None)


def union_area(geometries, crs, *, analysis_crs=None):
    """Measure a proposed public-space union once, preserving holes and disjoint parts."""
    plane = None
    try:
        if not geometries:
            return _missing("no_polygons", area_m2=None)
        parts = [_geometry(item, _POLYGONS) for item in geometries]
        plane = _plane(crs, parts[0], analysis_crs)
        merged = unary_union([plane.project(g) for g in parts])
        return _result("ok", "ok", plane, area_m2=merged.area, geometry=plane.output(merged), input_count=len(parts))
    except _GEOM_ERRORS:
        return _missing("invalid_geometry_or_crs", plane, area_m2=None)


def spatial_join_nearest(points, roads, crs, max_distance_m=20, *, analysis_crs=None):
    """Attach each sample to one unambiguous road; no arbitrary tie or forced match."""
    plane = None
    empty = {"matched": [], "excluded": [], "coverage": {"total": 0, "matched": 0, "excluded": 0}}
    try:
        if not _num(max_distance_m) or max_distance_m < 0:
            return _result("blocked", "invalid_distance", **empty)
        if not roads:
            return _missing("no_roads", **empty)
        for items, key in ((roads, "road_ref"), (points, "point_ref")):
            if (not all(_id(item.get(key)) for item in items) or
                    len({item[key] for item in items}) != len(items)):
                return _missing("invalid_or_duplicate_ref", **empty)
        plane = _plane(crs, _geometry(roads[0], _LINES), analysis_crs)
        lines = [plane.project(_geometry(r, _LINES)) for r in roads]
        tree = STRtree(lines)
        matched, excluded = [], []
        for item in points:
            ref = item["point_ref"]
            try:
                sample = plane.project(_geometry(item, ("Point",)))
            except _GEOM_ERRORS:
                excluded.append({"point_ref": ref, "reason_code": "invalid_geometry"})
                continue
            candidates = tree.query(sample.buffer(max_distance_m + TOLERANCE_M).envelope)
            distances = sorted((sample.distance(lines[i]), roads[i]["road_ref"]) for i in candidates)
            if not distances or distances[0][0] > max_distance_m:
                excluded.append({"point_ref": ref, "reason_code": "outside_tolerance"})
            elif len(distances) > 1 and distances[1][0] - distances[0][0] <= TOLERANCE_M:
                excluded.append({"point_ref": ref, "reason_code": "ambiguous"})
            else:
                dist, road = distances[0]
                matched.append({"point_ref": ref, "road_ref": road, "distance_m": dist})
        return _result("ok" if matched else "insufficient_data", "ok" if matched else "no_matches", plane,
                       matched=matched, excluded=excluded, max_distance_m=max_distance_m,
                       coverage={"total": len(points), "matched": len(matched), "excluded": len(excluded)})
    except _GEOM_ERRORS:
        return _missing("invalid_road_or_crs", plane, **empty)

def _time_minutes(text):
    if not isinstance(text, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", text):
        raise ValueError("invalid_time")
    return int(text[:2]) * 60 + int(text[3:])


def _open_now(conditions, minute):
    """Daily local wall time, half-open intervals; overnight schedules wrap midnight."""
    if conditions == "always":
        return True
    if not isinstance(conditions, list) or not conditions or minute is None:
        return None
    hit = False
    for interval in conditions:
        if not isinstance(interval, str) or len(interval) != 11 or interval[5] != "-":
            return None
        try:
            start = _time_minutes(interval[:5])
            end = 1440 if interval[6:] == "24:00" else _time_minutes(interval[6:])
        except ValueError:
            return None
        if start == end:
            return None
        hit |= start <= minute < end if start < end else minute >= start or minute < end
    return hit


def is_open_at(conditions, local_time):
    """Evaluate one local time. Unknown schedules are neither closed nor open."""
    try:
        return _open_now(conditions, _time_minutes(local_time))
    except ValueError:
        return None


def _edge_reason(edge, nodes, line, barriers, minute, group):
    a, b = nodes[edge["from_ref"]], nodes[edge["to_ref"]]
    if not isinstance(edge.get("bidirectional"), bool):
        return "direction_unknown"
    if not (_num(edge.get("level")) or _id(edge.get("level"))):
        return "level_unknown"
    if a[1] is None or b[1] is None:
        return "level_unknown"
    if a[1] != edge["level"] or b[1] != edge["level"]:
        return "grade_separation"
    if (line.length <= 0 or a[0].distance(Point(line.coords[0])) > TOLERANCE_M or
            b[0].distance(Point(line.coords[-1])) > TOLERANCE_M):
        return "endpoint_mismatch"
    if any(line.intersects(g) for g in barriers):
        return "barrier"
    if edge.get("access_status") in ("closed", "forbidden", "private"):
        return "access_blocked"
    allowed = edge.get("allowed_groups", ["pedestrian"])
    if not isinstance(allowed, list) or group not in allowed:
        return "group_restricted"
    opening = _open_now(edge.get("open_conditions"), minute)
    if opening is None:
        return "hours_unknown"
    if not opening:
        return "closed_at_time"
    if edge.get("stitched") or edge.get("inferred"):
        return "unverified_connection"
    if edge.get("access_status") != "verified":
        return "unverified_access"
    refs = edge.get("evidence_refs")
    if not isinstance(refs, list) or not refs or not all(_id(ref) for ref in refs):
        return "missing_evidence"
    return None


def _route(adjacency, start, end, *, allow_candidates):
    """Positive weights only. Sort adjacency and node refs for repeatable tie breaks."""
    best, previous = {start: 0.0}, {}
    heap = [(0.0, start)]
    while heap:
        distance, node = heapq.heappop(heap)
        if node == end:
            edges, nodes = [], [end]
            while node != start:
                node, ref, reverse = previous[node]
                edges.append((ref, reverse))
                nodes.append(node)
            return distance, list(reversed(edges)), list(reversed(nodes))
        if distance > best[node]:
            continue
        for target, ref, length, reverse, candidate in sorted(adjacency[node]):
            if candidate and not allow_candidates:
                continue
            total = distance + length
            if total < best.get(target, math.inf):
                previous[target] = node, ref, reverse
                best[target] = total
                heapq.heappush(heap, (total, target))
    return None


def shortest_walk(network, start_ref, end_ref, profile):
    """Route only on explicitly connected, admitted and sourced pedestrian edges.

    Network: crs, optional analysis_crs, nodes (node_ref, Point, level), edges
    (edge_ref, from_ref, to_ref, LineString, level, bidirectional, access_status,
    evidence_refs, open_conditions), optional barriers (local GeoJSON geometries).
    The snapshot authorizes evidence and IDs; no nearest-node snapping or road
    synthesis is performed. The supplied length_m is deliberately NOT authoritative.
    Travel profile: user_group defaults to pedestrian; time HH:MM is local time.
    """
    plane = None
    data = dict(distance_m=None, conditional_distance_m=None, edge_refs=[], node_refs=[],
                conditional_edge_refs=[], geometry=None, evidence_refs=[], excluded=[])
    try:
        raw_nodes, raw_edges = network["nodes"], network["edges"]
        if not raw_nodes:
            return _missing("missing_walk_nodes", **data)
        if network.get("offset_status", "ok") != "ok":
            return _missing("offset_review_required", **data)
        plane = _plane(network["crs"], _geometry(raw_nodes[0], ("Point",)), network.get("analysis_crs"))
        nodes = {}
        for node in raw_nodes:
            ref = node["node_ref"]
            if not _id(ref) or ref in nodes:
                return _missing("invalid_or_duplicate_node", plane, **data)
            nodes[ref] = plane.project(_geometry(node, ("Point",))), node.get("level")
        if start_ref not in nodes or end_ref not in nodes:
            return _missing("missing_endpoint", plane, **data)
        group = profile.get("user_group", "pedestrian")
        minute = _time_minutes(profile["time"]) if profile.get("time") is not None else None
        barriers = [plane.project(_geometry(item)) for item in network.get("barriers", [])]
        arcs = {ref: [] for ref in nodes}
        lines, provenance, seen = {}, {}, set()
        for edge in raw_edges:
            ref = edge["edge_ref"]
            if not _id(ref) or ref in seen:
                return _missing("invalid_or_duplicate_edge", plane, **data)
            seen.add(ref)
            a, b = edge.get("from_ref"), edge.get("to_ref")
            if a not in nodes or b not in nodes or a == b:
                data["excluded"].append({"edge_ref": ref, "reason_code": "invalid_endpoints"})
                continue
            try:
                line = plane.project(_geometry(edge, ("LineString",)))
                reason = _edge_reason(edge, nodes, line, barriers, minute, group)
            except _GEOM_ERRORS:
                reason = "invalid_edge"
            if reason is not None:
                data["excluded"].append({"edge_ref": ref, "reason_code": reason})
                if reason != "unverified_access" or edge.get("access_status") not in ("proposed", "unverified", "unknown"):
                    continue
            arcs[a].append((b, ref, line.length, False, reason is not None))
            if edge["bidirectional"]:
                arcs[b].append((a, ref, line.length, True, reason is not None))
            lines[ref] = line
            provenance[ref] = edge.get("evidence_refs", [])
        data["excluded"].sort(key=lambda e: e["edge_ref"])
        data.update(unit="m", parameters={"start_ref": start_ref, "end_ref": end_ref,
                                        "time": profile.get("time"), "user_group": group},
                    network_rev=network.get("network_rev"), input_edge_count=len(raw_edges),
                    verified_edge_count=len(lines) - sum(1 for e in data["excluded"] if e["edge_ref"] in lines))
        verified = _route(arcs, start_ref, end_ref, allow_candidates=False)
        candidate = _route(arcs, start_ref, end_ref, allow_candidates=True)
        if candidate and (not verified or candidate[0] < verified[0]):
            data.update(conditional_distance_m=candidate[0],
                        conditional_edge_refs=[ref for ref, _ in candidate[1]])
        if not verified:
            return _missing("no_verified_path", plane, **data)
        distance, edges, refs = verified
        path = []
        for ref, reverse in edges:
            coords = list(lines[ref].coords)
            if reverse:
                coords.reverse()
            path.extend(coords[1:] if path and path[-1] == coords[0] else coords)
        # There is no arbitrary zero for disconnected endpoints. The only zero path
        # is the well-defined identity from a known node to the same node.
        data.update(distance_m=distance, node_refs=refs, edge_refs=[ref for ref, _ in edges],
                    evidence_refs=sorted({ev for ref, _ in edges for ev in provenance[ref]}),
                    geometry=plane.output(LineString(path) if path else nodes[start_ref][0]))
        return _result("ok", "ok", plane, **data)
    except _GEOM_ERRORS:
        return _missing("invalid_network_or_crs", plane, **data)

def check_layer_offset(control_pairs, crs, *, analysis_crs=None, alert_m=30.0, spread_m=10.0):
    """Screen *paired* control points against an authorized surveyed reference.

    No automated lineage inference or coordinate correction. A consistent offset
    blocks measurement; a noisy sample is insufficient, not evidence of accuracy.
    The tolerance is a task parameter, not a statutory accuracy requirement.
    """
    plane = None
    try:
        if not (_num(alert_m) and _num(spread_m) and 0 < spread_m < alert_m):
            return _result("blocked", "invalid_offset_limits")
        if len(control_pairs) < 3:
            return _missing("too_few_controls")
        plane = _plane(crs, _geometry(control_pairs[0]["reference"], ("Point",)), analysis_crs)
        delta = []
        seen = set()
        for pair in control_pairs:
            if not _id(pair.get("evidence_ref")):
                return _missing("missing_control_evidence", plane)
            source = plane.project(_geometry(pair["sample"], ("Point",)))
            target = plane.project(_geometry(pair["reference"], ("Point",)))
            if target.coords[0] in seen:
                return _missing("duplicate_control", plane)
            seen.add(target.coords[0])
            delta.append((source.x - target.x, source.y - target.y))
        dx, dy = (median(axis) for axis in zip(*delta))
        consistent = sum(math.hypot(x - dx, y - dy) <= spread_m for x, y in delta)
        shift = math.hypot(dx, dy)
        audit = dict(control_count=len(delta), consistent_count=consistent, median_shift_m=shift,
                     alert_m=alert_m, spread_m=spread_m, evidence_refs=sorted({p["evidence_ref"] for p in control_pairs}))
        if consistent < 0.8 * len(delta):
            return _missing("inconsistent_controls", plane, **audit)
        if shift >= alert_m:
            return _result("blocked", "suspected_offset", plane, **audit)
        if any(math.hypot(x, y) >= alert_m for x, y in delta):
            return _missing("outlier_control", plane, **audit)
        return _result("ok", "ok", plane, **audit)
    except _GEOM_ERRORS:
        return _missing("invalid_controls_or_crs", plane)
