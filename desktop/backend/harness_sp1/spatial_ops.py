"""Deterministic human-only spatial_ops operator library for Harness SP1.

All operators run in a verified local metric plane (WGS84 auto-UTM or CGCS2000 3-degree
Gauss-Kruger / declared projected CRS) reused from harness_r0.spatial. No model invocation,
no workspace.duckdb mutation, and no GCJ-02/BD-09 de-obfuscation are ever performed here.
"""
from __future__ import annotations

from collections import defaultdict
import math
from statistics import mean
from typing import Any

from shapely import STRtree, get_coordinates
from shapely.geometry import GeometryCollection, LineString, MultiPolygon, Polygon, mapping
from shapely.ops import split as shapely_split, unary_union

from desktop.backend.harness_r0.spatial import (
    TOLERANCE_M,
    _GEOM_ERRORS,
    _geometry,
    _id,
    _num,
    _plane,
    _result,
    check_layer_offset,
    shortest_walk,
)

SP1_OP_REV = "sp1.0"
_MAX_FEATURES = 2000
_MAX_BUFFER_M = 2000.0
_CAP_STYLES = {"round", "flat", "square"}
_OVERLAY_HOW = {"intersection", "union", "difference"}
_POLYS = ("Polygon", "MultiPolygon")


def _sp1_result(status: str, reason: str, plane=None, **data: Any) -> dict[str, Any]:
    out = _result(status, reason, plane, **data)
    out["operator_rev"] = SP1_OP_REV
    return out


def _as_list(raw: Any, *, max_items: int = _MAX_FEATURES) -> list[Any]:
    if not isinstance(raw, list) or not raw or len(raw) > max_items:
        raise ValueError("invalid_feature_list")
    return raw


def _flatten_non_empty(geom) -> list[Any]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, GeometryCollection):
        parts = []
        for sub in geom.geoms:
            parts.extend(_flatten_non_empty(sub))
        return parts
    return [geom]


def _extract_polygons(geom) -> list[Polygon]:
    out: list[Polygon] = []
    for part in _flatten_non_empty(geom):
        if isinstance(part, Polygon) and part.is_valid and not part.is_empty and part.area > 1e-6:
            out.append(part)
        elif isinstance(part, MultiPolygon):
            for poly in part.geoms:
                if poly.is_valid and not poly.is_empty and poly.area > 1e-6:
                    out.append(poly)
    return out


def _metrics_for(geom) -> dict[str, Any]:
    gtype = geom.geom_type
    area = float(geom.area) if gtype in ("Polygon", "MultiPolygon") else 0.0
    length = float(geom.length) if gtype in ("LineString", "MultiLineString", "Polygon", "MultiPolygon") else 0.0
    perimeter = length if gtype in ("Polygon", "MultiPolygon") else 0.0
    c = geom.centroid
    return {
        "geometry_type": gtype,
        "area_m2": round(area, 4),
        "length_m": round(length, 4),
        "perimeter_m": round(perimeter, 4),
        "centroid_xy_m": [round(float(c.x), 3), round(float(c.y), 3)],
    }


def _feature(geom_dict: dict[str, Any], props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "Feature", "geometry": geom_dict, "properties": props}


def op_measure(geometries: list[Any], crs: str = "EPSG:4326", *, analysis_crs: str | None = None) -> dict[str, Any]:
    """Compute exact planar metric area, perimeter, length and bounds for one or more geometries."""
    plane = None
    try:
        items = _as_list(geometries)
        parsed = [_geometry(item) for item in items]
        plane = _plane(crs, parsed[0], analysis_crs)
        projected = [plane.project(g) for g in parsed]
        rows = []
        total_area = 0.0
        total_length = 0.0
        for idx, (raw, proj) in enumerate(zip(items, projected)):
            ref = (raw.get("properties", {}) if isinstance(raw, dict) else {}).get("feature_ref") or f"item_{idx + 1}"
            m = _metrics_for(proj)
            total_area += m["area_m2"]
            total_length += m["length_m"]
            c_out = plane.output(proj.centroid)
            rows.append({
                "feature_ref": str(ref),
                **m,
                "centroid": c_out["coordinates"],
            })
        return _sp1_result(
            "ok",
            "ok",
            plane,
            op="measure",
            count=len(rows),
            total_area_m2=round(total_area, 4),
            total_length_m=round(total_length, 4),
            items=rows,
        )
    except _GEOM_ERRORS:
        return _sp1_result("insufficient_data", "invalid_geometry_or_crs", plane, op="measure", items=[])


def op_buffer(
    geometries: list[Any],
    distance_m: float,
    crs: str = "EPSG:4326",
    *,
    cap_style: str = "round",
    dissolve: bool = False,
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    """Buffer geometries in metres on a verified local metric plane."""
    plane = None
    try:
        if not _num(distance_m) or not (0.0 < float(distance_m) <= _MAX_BUFFER_M):
            return _sp1_result("blocked", "invalid_buffer_distance", op="buffer")
        if cap_style not in _CAP_STYLES:
            return _sp1_result("blocked", "invalid_cap_style", op="buffer")
        items = _as_list(geometries)
        parsed = [_geometry(item) for item in items]
        plane = _plane(crs, parsed[0], analysis_crs)
        buffered = [plane.project(g).buffer(float(distance_m), cap_style=cap_style) for g in parsed]
        if any(b.is_empty or not b.is_valid for b in buffered):
            raise ValueError("invalid_buffer_output")
        if dissolve:
            merged = unary_union(buffered)
            out_geoms = _flatten_non_empty(merged)
        else:
            out_geoms = buffered
        features = []
        total_area = 0.0
        for idx, g in enumerate(out_geoms):
            total_area += float(g.area)
            features.append(_feature(
                plane.output(g),
                {
                    "feature_ref": f"buffer_{idx + 1}",
                    "kind": "work_polygon",
                    "area_m2": round(float(g.area), 4),
                    "distance_m": float(distance_m),
                    "origin": "human",
                },
            ))
        return _sp1_result(
            "ok",
            "ok",
            plane,
            op="buffer",
            distance_m=float(distance_m),
            dissolve=bool(dissolve),
            total_area_m2=round(total_area, 4),
            features={"type": "FeatureCollection", "features": features},
        )
    except _GEOM_ERRORS:
        return _sp1_result("insufficient_data", "invalid_geometry_or_crs", plane, op="buffer")


def op_clip(
    geometries: list[Any],
    mask_geometry: Any,
    crs: str = "EPSG:4326",
    *,
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    """Clip input geometries against a mask polygon in local metric coordinates."""
    plane = None
    try:
        items = _as_list(geometries)
        mask = _geometry(mask_geometry, _POLYS)
        parsed = [_geometry(item) for item in items]
        plane = _plane(crs, mask, analysis_crs)
        mask_proj = plane.project(mask)
        features = []
        total_area = 0.0
        total_length = 0.0
        for idx, (raw, g) in enumerate(zip(items, parsed)):
            clipped = plane.project(g).intersection(mask_proj)
            parts = _flatten_non_empty(clipped)
            if not parts:
                continue
            ref = (raw.get("properties", {}) if isinstance(raw, dict) else {}).get("feature_ref") or f"clip_{idx + 1}"
            for sub_i, part in enumerate(parts):
                m = _metrics_for(part)
                total_area += m["area_m2"]
                total_length += m["length_m"]
                features.append(_feature(
                    plane.output(part),
                    {
                        "feature_ref": f"{ref}_c{sub_i + 1}" if len(parts) > 1 else str(ref),
                        "source_ref": str(ref),
                        "area_m2": m["area_m2"],
                        "length_m": m["length_m"],
                        "origin": "human",
                    },
                ))
        status = "ok" if features else "insufficient_data"
        reason = "ok" if features else "empty_clip_result"
        return _sp1_result(
            status,
            reason,
            plane,
            op="clip",
            input_count=len(items),
            output_count=len(features),
            total_area_m2=round(total_area, 4),
            total_length_m=round(total_length, 4),
            features={"type": "FeatureCollection", "features": features},
        )
    except _GEOM_ERRORS:
        return _sp1_result("insufficient_data", "invalid_geometry_or_crs", plane, op="clip")


def op_overlay(
    left_geometries: list[Any],
    right_geometries: list[Any],
    how: str = "intersection",
    crs: str = "EPSG:4326",
    *,
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    """Perform deterministic planar overlay (intersection / union / difference)."""
    plane = None
    try:
        if how not in _OVERLAY_HOW:
            return _sp1_result("blocked", "invalid_overlay_mode", op="overlay")
        left_raw = _as_list(left_geometries)
        right_raw = _as_list(right_geometries)
        left_g = [_geometry(x) for x in left_raw]
        right_g = [_geometry(x) for x in right_raw]
        plane = _plane(crs, left_g[0], analysis_crs)
        left_u = unary_union([plane.project(g) for g in left_g])
        right_u = unary_union([plane.project(g) for g in right_g])
        if how == "intersection":
            res = left_u.intersection(right_u)
        elif how == "union":
            res = left_u.union(right_u)
        else:
            res = left_u.difference(right_u)
        parts = _flatten_non_empty(res)
        features = []
        total_area = 0.0
        total_length = 0.0
        for idx, part in enumerate(parts):
            m = _metrics_for(part)
            total_area += m["area_m2"]
            total_length += m["length_m"]
            features.append(_feature(
                plane.output(part),
                {
                    "feature_ref": f"overlay_{how}_{idx + 1}",
                    "overlay_how": how,
                    "area_m2": m["area_m2"],
                    "length_m": m["length_m"],
                    "origin": "human",
                },
            ))
        status = "ok" if features else "insufficient_data"
        reason = "ok" if features else "empty_overlay_result"
        return _sp1_result(
            status,
            reason,
            plane,
            op="overlay",
            how=how,
            output_count=len(features),
            total_area_m2=round(total_area, 4),
            total_length_m=round(total_length, 4),
            features={"type": "FeatureCollection", "features": features},
        )
    except _GEOM_ERRORS:
        return _sp1_result("insufficient_data", "invalid_geometry_or_crs", plane, op="overlay")


def op_dissolve(
    features: list[Any],
    by_field: str | None = None,
    crs: str = "EPSG:4326",
    *,
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    """Dissolve geometries globally or grouped by an attribute field."""
    plane = None
    try:
        items = _as_list(features)
        parsed = [_geometry(item) for item in items]
        plane = _plane(crs, parsed[0], analysis_crs)
        groups: dict[str, list[Any]] = defaultdict(list)
        for item, geom in zip(items, parsed):
            props = item.get("properties", {}) if isinstance(item, dict) else {}
            if by_field:
                val = props.get(by_field)
                key = "__missing__" if val is None or val == "" else str(val)
            else:
                key = "__all__"
            groups[key].append(plane.project(geom))
        out_features = []
        total_area = 0.0
        for key in sorted(groups):
            merged = unary_union(groups[key])
            if merged.is_empty or not merged.is_valid:
                continue
            m = _metrics_for(merged)
            total_area += m["area_m2"]
            props: dict[str, Any] = {
                "feature_ref": f"dissolve_{key}",
                "source_count": len(groups[key]),
                "area_m2": m["area_m2"],
                "length_m": m["length_m"],
                "origin": "human",
            }
            if by_field:
                props[by_field] = None if key == "__missing__" else key
            out_features.append(_feature(plane.output(merged), props))
        return _sp1_result(
            "ok" if out_features else "insufficient_data",
            "ok" if out_features else "empty_dissolve_result",
            plane,
            op="dissolve",
            by_field=by_field,
            group_count=len(out_features),
            total_area_m2=round(total_area, 4),
            features={"type": "FeatureCollection", "features": out_features},
        )
    except _GEOM_ERRORS:
        return _sp1_result("insufficient_data", "invalid_geometry_or_crs", plane, op="dissolve")


def op_spatial_join_nearest(
    sources: list[Any],
    targets: list[Any],
    crs: str = "EPSG:4326",
    *,
    max_distance_m: float = 50.0,
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    """Nearest-neighbor spatial join supporting any valid 2D GeoJSON geometry types."""
    plane = None
    empty = {"matched": [], "excluded": [], "coverage": {"total": 0, "matched": 0, "excluded": 0}}
    try:
        if not _num(max_distance_m) or float(max_distance_m) < 0:
            return _sp1_result("blocked", "invalid_distance", op="spatial_join_nearest", **empty)
        src_list = _as_list(sources)
        tgt_list = _as_list(targets)
        src_refs, tgt_refs = [], []
        for idx, item in enumerate(src_list):
            ref = (item.get("properties", {}) if isinstance(item, dict) else {}).get("feature_ref") or item.get("feature_ref") or f"src_{idx + 1}"
            if not _id(ref) or ref in src_refs:
                return _sp1_result("insufficient_data", "invalid_or_duplicate_ref", op="spatial_join_nearest", **empty)
            src_refs.append(ref)
        for idx, item in enumerate(tgt_list):
            ref = (item.get("properties", {}) if isinstance(item, dict) else {}).get("feature_ref") or item.get("feature_ref") or f"tgt_{idx + 1}"
            if not _id(ref) or ref in tgt_refs:
                return _sp1_result("insufficient_data", "invalid_or_duplicate_ref", op="spatial_join_nearest", **empty)
            tgt_refs.append(ref)
        tgt_geoms_raw = [_geometry(t) for t in tgt_list]
        plane = _plane(crs, tgt_geoms_raw[0], analysis_crs)
        tgt_proj = [plane.project(g) for g in tgt_geoms_raw]
        tree = STRtree(tgt_proj)
        matched, excluded = [], []
        limit = float(max_distance_m)
        for ref, raw in zip(src_refs, src_list):
            try:
                sg = plane.project(_geometry(raw))
            except _GEOM_ERRORS:
                excluded.append({"source_ref": ref, "reason_code": "invalid_geometry"})
                continue
            cands = tree.query(sg.buffer(limit + TOLERANCE_M).envelope)
            dists = sorted((float(sg.distance(tgt_proj[i])), tgt_refs[i]) for i in cands)
            if not dists or dists[0][0] > limit + 1e-9:
                excluded.append({"source_ref": ref, "reason_code": "outside_tolerance"})
            elif len(dists) > 1 and dists[1][0] - dists[0][0] <= TOLERANCE_M:
                excluded.append({"source_ref": ref, "reason_code": "ambiguous"})
            else:
                matched.append({
                    "source_ref": ref,
                    "target_ref": dists[0][1],
                    "distance_m": round(dists[0][0], 4),
                })
        return _sp1_result(
            "ok" if matched else "insufficient_data",
            "ok" if matched else "no_matches",
            plane,
            op="spatial_join_nearest",
            max_distance_m=limit,
            matched=matched,
            excluded=excluded,
            coverage={"total": len(src_list), "matched": len(matched), "excluded": len(excluded)},
        )
    except _GEOM_ERRORS:
        return _sp1_result("insufficient_data", "invalid_geometry_or_crs", plane, op="spatial_join_nearest", **empty)


def op_aggregate_stats(
    zones: list[Any],
    features: list[Any],
    numeric_field: str | None = None,
    crs: str = "EPSG:4326",
    *,
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    """Aggregate counts and numeric summary statistics per zone without substituting 0 for missing values."""
    plane = None
    try:
        zone_list = _as_list(zones)
        feat_list = _as_list(features) if isinstance(features, list) and features else []
        zone_geoms = [_geometry(z, _POLYS) for z in zone_list]
        plane = _plane(crs, zone_geoms[0], analysis_crs)
        zone_proj = [plane.project(g) for g in zone_geoms]
        feat_proj = []
        for idx, item in enumerate(feat_list):
            g = plane.project(_geometry(item))
            props = item.get("properties", {}) if isinstance(item, dict) else {}
            feat_proj.append((g, props))
        tree = STRtree([g for g, _ in feat_proj]) if feat_proj else None
        rows = []
        for idx, (raw_zone, zg) in enumerate(zip(zone_list, zone_proj)):
            zprops = raw_zone.get("properties", {}) if isinstance(raw_zone, dict) else {}
            zref = zprops.get("feature_ref") or raw_zone.get("feature_ref") or f"zone_{idx + 1}"
            hit_indices = list(tree.query(zg, predicate="intersects")) if tree is not None else []
            known_vals: list[float] = []
            missing_count = 0
            if numeric_field:
                for fi in hit_indices:
                    val = feat_proj[fi][1].get(numeric_field)
                    if _num(val):
                        known_vals.append(float(val))
                    else:
                        missing_count += 1
            row: dict[str, Any] = {
                "zone_ref": str(zref),
                "zone_area_m2": round(float(zg.area), 4),
                "feature_count": len(hit_indices),
            }
            if numeric_field:
                row["numeric_field"] = numeric_field
                row["known_count"] = len(known_vals)
                row["missing_count"] = missing_count
                row["sum"] = round(sum(known_vals), 4) if known_vals else None
                row["mean"] = round(mean(known_vals), 4) if known_vals else None
                row["min"] = round(min(known_vals), 4) if known_vals else None
                row["max"] = round(max(known_vals), 4) if known_vals else None
            rows.append(row)
        return _sp1_result(
            "ok",
            "ok",
            plane,
            op="aggregate_stats",
            numeric_field=numeric_field,
            zone_count=len(rows),
            zones=rows,
        )
    except _GEOM_ERRORS:
        return _sp1_result("insufficient_data", "invalid_geometry_or_crs", plane, op="aggregate_stats", zones=[])


def op_split_polygon(
    polygon: Any,
    split_line: Any,
    crs: str = "EPSG:4326",
    *,
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    """Split a polygon along a user-drawn cutting LineString with area-conservation verification."""
    plane = None
    try:
        poly = _geometry(polygon, _POLYS)
        blade = _geometry(split_line, ("LineString",))
        plane = _plane(crs, poly, analysis_crs)
        poly_p = plane.project(poly)
        blade_p = plane.project(blade)
        if not poly_p.intersects(blade_p):
            return _sp1_result("blocked", "split_line_does_not_intersect", plane, op="split_polygon")
        pieces = _extract_polygons(shapely_split(poly_p, blade_p))
        if len(pieces) < 2:
            return _sp1_result("blocked", "split_did_not_divide_polygon", plane, op="split_polygon")
        before_area = float(poly_p.area)
        after_area = sum(float(p.area) for p in pieces)
        features = [
            _feature(
                plane.output(p),
                {
                    "feature_ref": f"split_part_{idx + 1}",
                    "kind": "work_polygon",
                    "area_m2": round(float(p.area), 4),
                    "origin": "human",
                },
            )
            for idx, p in enumerate(pieces)
        ]
        return _sp1_result(
            "ok",
            "ok",
            plane,
            op="split_polygon",
            before_area_m2=round(before_area, 4),
            after_area_m2=round(after_area, 4),
            area_delta_m2=round(abs(after_area - before_area), 6),
            part_count=len(features),
            features={"type": "FeatureCollection", "features": features},
        )
    except _GEOM_ERRORS:
        return _sp1_result("insufficient_data", "invalid_geometry_or_crs", plane, op="split_polygon")


def op_merge_polygons(
    polygons: list[Any],
    crs: str = "EPSG:4326",
    *,
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    """Merge 2 or more polygons into one dissolved footprint, preserving holes and disjoint parts."""
    plane = None
    try:
        items = _as_list(polygons)
        if len(items) < 2:
            return _sp1_result("blocked", "at_least_two_polygons_required", op="merge_polygons")
        parsed = [_geometry(item, _POLYS) for item in items]
        plane = _plane(crs, parsed[0], analysis_crs)
        projected = [plane.project(g) for g in parsed]
        merged = unary_union(projected)
        if merged.is_empty or not merged.is_valid:
            raise ValueError("invalid_merge_output")
        return _sp1_result(
            "ok",
            "ok",
            plane,
            op="merge_polygons",
            input_count=len(projected),
            input_area_sum_m2=round(sum(float(g.area) for g in projected), 4),
            merged_area_m2=round(float(merged.area), 4),
            geometry=plane.output(merged),
            features={
                "type": "FeatureCollection",
                "features": [
                    _feature(
                        plane.output(merged),
                        {
                            "feature_ref": "merged_polygon",
                            "kind": "work_polygon",
                            "area_m2": round(float(merged.area), 4),
                            "origin": "human",
                        },
                    )
                ],
            },
        )
    except _GEOM_ERRORS:
        return _sp1_result("insufficient_data", "invalid_geometry_or_crs", plane, op="merge_polygons")


def screen_layer_crs_sanity(
    features: list[Any],
    crs: str = "EPSG:4326",
) -> dict[str, Any]:
    """Screen layer coordinates for axis swaps, out-of-range WGS84/CGCS2000 bounds, or invalid geometry.

    Never applies GCJ-02/BD-09 de-obfuscation or silent coordinate repair.
    """
    issues: list[str] = []
    valid_count = 0
    invalid_count = 0
    min_x, min_y, max_x, max_y = math.inf, math.inf, -math.inf, -math.inf
    is_geo = str(crs).upper() in ("EPSG:4326", "OGC:CRS84", "EPSG:4490")
    for idx, item in enumerate(features[:_MAX_FEATURES]):
        try:
            g = _geometry(item)
            coords = get_coordinates(g)
            xs = coords[:, 0]
            ys = coords[:, 1]
            x0, x1, y0, y1 = float(xs.min()), float(xs.max()), float(ys.min()), float(ys.max())
            if is_geo:
                # Common China lat/lon axis swap detection (lat in [15, 56], lon in [70, 140])
                if 15.0 <= x0 <= 56.0 and 70.0 <= y0 <= 140.0 and 15.0 <= x1 <= 56.0 and 70.0 <= y1 <= 140.0:
                    invalid_count += 1
                    if "SUSPECTED_AXIS_SWAP" not in issues:
                        issues.append("SUSPECTED_AXIS_SWAP")
                    continue
                if abs(x0) > 180 or abs(x1) > 180 or abs(y0) > 90 or abs(y1) > 90:
                    invalid_count += 1
                    if "COORDINATES_OUT_OF_GEOGRAPHIC_RANGE" not in issues:
                        issues.append("COORDINATES_OUT_OF_GEOGRAPHIC_RANGE")
                    continue
            min_x = min(min_x, x0)
            min_y = min(min_y, y0)
            max_x = max(max_x, x1)
            max_y = max(max_y, y1)
            valid_count += 1
        except _GEOM_ERRORS:
            invalid_count += 1
            if "INVALID_FEATURE_GEOMETRY" not in issues:
                issues.append("INVALID_FEATURE_GEOMETRY")
    status = "blocked" if ("COORDINATES_OUT_OF_GEOGRAPHIC_RANGE" in issues or "SUSPECTED_AXIS_SWAP" in issues) else (
        "insufficient_data" if (valid_count == 0 or invalid_count > 0) else "ok"
    )
    return {
        "status": status,
        "reason_code": issues[0] if issues else ("EMPTY_LAYER" if valid_count == 0 else "OK"),
        "crs": crs,
        "valid_count": valid_count,
        "invalid_count": invalid_count,
        "issues": issues,
        "bbox": [round(min_x, 6), round(min_y, 6), round(max_x, 6), round(max_y, 6)] if valid_count > 0 else None,
        "notice": "仅执行坐标合法性与偏移告警检查，不内置任何加密坐标系逆向纠偏算法。",
    }


def run_spatial_op(op: str, params: dict[str, Any], *, triggered_by: str) -> dict[str, Any]:
    """Unified human-only dispatch entrypoint for SP1 spatial_ops toolbox."""
    if triggered_by != "human":
        return _sp1_result("blocked", "HUMAN_TRIGGER_REQUIRED", op=op)
    if not isinstance(params, dict):
        return _sp1_result("blocked", "INVALID_PARAMS", op=op)
    crs = params.get("crs", "EPSG:4326")
    analysis_crs = params.get("analysis_crs")
    if op == "measure":
        return op_measure(params.get("geometries", []), crs, analysis_crs=analysis_crs)
    if op == "buffer":
        return op_buffer(
            params.get("geometries", []),
            params.get("distance_m"),
            crs,
            cap_style=params.get("cap_style", "round"),
            dissolve=bool(params.get("dissolve", False)),
            analysis_crs=analysis_crs,
        )
    if op == "clip":
        return op_clip(params.get("geometries", []), params.get("mask_geometry"), crs, analysis_crs=analysis_crs)
    if op == "overlay":
        return op_overlay(
            params.get("left_geometries", []),
            params.get("right_geometries", []),
            params.get("how", "intersection"),
            crs,
            analysis_crs=analysis_crs,
        )
    if op == "dissolve":
        return op_dissolve(
            params.get("features", []),
            by_field=params.get("by_field"),
            crs=crs,
            analysis_crs=analysis_crs,
        )
    if op == "spatial_join_nearest":
        return op_spatial_join_nearest(
            params.get("sources", []),
            params.get("targets", []),
            crs,
            max_distance_m=params.get("max_distance_m", 50.0),
            analysis_crs=analysis_crs,
        )
    if op == "aggregate_stats":
        return op_aggregate_stats(
            params.get("zones", []),
            params.get("features", []),
            numeric_field=params.get("numeric_field"),
            crs=crs,
            analysis_crs=analysis_crs,
        )
    if op == "split_polygon":
        return op_split_polygon(
            params.get("polygon"),
            params.get("split_line"),
            crs,
            analysis_crs=analysis_crs,
        )
    if op == "merge_polygons":
        return op_merge_polygons(params.get("polygons", []), crs, analysis_crs=analysis_crs)
    if op == "check_offset":
        res = check_layer_offset(
            params.get("control_pairs", []),
            crs,
            analysis_crs=analysis_crs,
            alert_m=params.get("alert_m", 30.0),
            spread_m=params.get("spread_m", 10.0),
        )
        res["op"] = "check_offset"
        res["operator_rev"] = SP1_OP_REV
        return res
    if op == "shortest_walk":
        res = shortest_walk(
            params.get("network") or {},
            params.get("start_ref"),
            params.get("end_ref"),
            params.get("profile") or {},
        )
        res["op"] = "shortest_walk"
        res["operator_rev"] = SP1_OP_REV
        return res
    if op == "screen_crs":
        res = screen_layer_crs_sanity(params.get("features", []), crs=crs)
        res["op"] = "screen_crs"
        res["operator_rev"] = SP1_OP_REV
        return res
    return _sp1_result("blocked", "UNSUPPORTED_SPATIAL_OP", op=op)
