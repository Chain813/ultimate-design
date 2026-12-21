"""Multi-Parcel District Urban Design Fabric, Street-Wall, 3D View Corridor & Capacity Solver.

Evaluates N parcels simultaneously in projected metric CRS:
1. District total site area, union site area, total GFA, weighted FAR, weighted building density,
   land-use mix shares & Shannon diversity entropy.
2. Street-wall continuity ratio along abutting roads: fraction of road frontage occupied by
   building facades within the `[3.0m, 15.0m]` setback corridor.
3. 3D View Corridor / Skyline sightline check from `viewpoint [lon, lat, eye_h]` to
   `landmark [lon, lat, target_h]` across corridor width, flagging exact height intrusion `> 0m`.
4. Vehicular parking demand (`spaces_required` per 100 m² GFA by land-use mix), peak-hour
   person-trips & pcu/hr generation, and GB 50180 per-1000-residents public facility capacity
   adequacy (STRICTLY `insufficient_data` when `population is None`!).
"""
from __future__ import annotations

import math
from typing import Any

from shapely.geometry import LineString, MultiLineString, Point
from shapely.ops import unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _num,
    _opt_float,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_planning.three_lines import normalize_landuse_code
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS

DISTRICT_FABRIC_REV = "l4-district-fabric.v1"

STREET_WALL_MIN_M = 3.0
STREET_WALL_MAX_M = 15.0

# Default vehicular parking rates (spaces per 100 m² GFA)
DEFAULT_PARKING_RATES: dict[str, float] = {
    "residential": 1.0,
    "commercial": 0.8,
    "office": 0.7,
    "public_service": 0.5,
    "industrial": 0.3,
    "other": 0.5,
}

# Peak-hour person-trip generation rates (person-trips / 100 m² GFA / peak hr)
PEAK_HOUR_TRIP_RATES: dict[str, float] = {
    "residential": 0.65,
    "commercial": 2.20,
    "office": 1.40,
    "public_service": 1.10,
    "industrial": 0.50,
    "other": 0.60,
}

# GB 50180-2018 community facility indicators per 1000 residents (m² / 1000 people)
FACILITY_PER_1000_M2: dict[str, float] = {
    "kindergarten_m2": 300.0,
    "health_elderly_m2": 250.0,
    "culture_sports_m2": 350.0,
    "public_service_gfa_m2": 900.0,
    "public_green_m2": 2000.0,
}


def _category_weights_for_code(raw_code: Any) -> dict[str, float]:
    """Map GB/catalog land-use code to program share weights summing to 1.0."""
    raw = str(raw_code or "").strip().upper()
    if raw == "MIX":
        return {"residential": 0.5, "commercial": 0.3, "office": 0.2}
    if raw == "B1B2":
        return {"commercial": 0.5, "office": 0.5}
    info = normalize_landuse_code(raw)
    major = info["major_code"]
    gb = info["gb_code"]
    if gb == "0902" or raw == "B2":
        return {"office": 1.0}
    if major == "07":
        return {"residential": 1.0}
    if major == "08":
        return {"public_service": 1.0}
    if major == "09":
        return {"commercial": 1.0}
    if major in ("10", "11"):
        return {"industrial": 1.0}
    if major == "14":
        return {"green": 1.0}
    return {"other": 1.0}


def _merge_intervals(intervals: list[tuple[float, float]]) -> float:
    if not intervals:
        return 0.0
    ordered = sorted((min(a, b), max(a, b)) for a, b in intervals if abs(b - a) > 1e-6)
    if not ordered:
        return 0.0
    merged: list[list[float]] = [[ordered[0][0], ordered[0][1]]]
    for lo, hi in ordered[1:]:
        if lo <= merged[-1][1] + 1e-6:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    return sum(hi - lo for lo, hi in merged)


def _iter_line_parts(geom) -> list[LineString]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom] if geom.length > 0.5 else []
    if isinstance(geom, MultiLineString):
        return [g for g in geom.geoms if isinstance(g, LineString) and g.length > 0.5]
    if hasattr(geom, "geoms"):
        out: list[LineString] = []
        for sub in geom.geoms:
            out.extend(_iter_line_parts(sub))
        return out
    return []


def _extract_coords_2d(geom) -> list[tuple[float, float]]:
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Point":
        return [(float(geom.x), float(geom.y))]
    if geom.geom_type in ("LineString", "LinearRing"):
        return [(float(c[0]), float(c[1])) for c in geom.coords]
    if geom.geom_type == "Polygon":
        pts = [(float(c[0]), float(c[1])) for c in geom.exterior.coords]
        for r in geom.interiors:
            pts.extend((float(c[0]), float(c[1])) for c in r.coords)
        return pts
    if hasattr(geom, "geoms"):
        pts = []
        for sub in geom.geoms:
            pts.extend(_extract_coords_2d(sub))
        return pts
    return []


def _parse_3d_point(raw: Any, default_h: float) -> tuple[float, float, float]:
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        lon, lat = float(raw[0]), float(raw[1])
        h = float(raw[2]) if len(raw) >= 3 and _num(raw[2]) else default_h
        return lon, lat, h
    if isinstance(raw, dict):
        if "coordinates" in raw and isinstance(raw["coordinates"], (list, tuple)):
            return _parse_3d_point(raw["coordinates"], default_h)
        lon = _opt_float(raw.get("lon", raw.get("x")))
        lat = _opt_float(raw.get("lat", raw.get("y")))
        h = _opt_float(raw.get("height_m", raw.get("z", raw.get("elevation_m"))))
        if lon is not None and lat is not None:
            return lon, lat, h if h is not None else default_h
    raise ValueError("INVALID_VIEW_CORRIDOR_POINT")


def solve_district_fabric(
    parcels: list[dict[str, Any]],
    *,
    buildings: list[dict[str, Any]] | None = None,
    roads: list[Any] | None = None,
    view_corridor: dict[str, Any] | None = None,
    population: float | None = None,
    provided_facilities: dict[str, Any] | None = None,
    proposed_parking_spaces: int | None = None,
    parking_rates: dict[str, float] | None = None,
    auto_mode_share: float = 0.30,
    avg_occupancy: float = 1.30,
    floor_height_m: float = 3.3,
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    """Compute multi-parcel district fabric, street-wall continuity, 3D view corridor, and capacity."""
    parsed_parcels: list[dict[str, Any]] = []
    parsed_buildings: list[dict[str, Any]] = []

    for idx, item in enumerate(parcels or []):
        if not isinstance(item, dict):
            continue
        geom_raw = item.get("geometry", item)
        try:
            geoms = extract_geometries(geom_raw, allowed_kinds=("Polygon", "MultiPolygon"))
        except _GEOM_ERRORS:
            continue
        if not geoms:
            continue
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        pid = str(
            item.get("parcel_id")
            or item.get("parcel_ref")
            or item.get("id")
            or props.get("parcel_id")
            or f"parcel_{idx + 1}"
        ).strip()
        name = str(item.get("name") or props.get("name") or pid).strip()[:120]
        raw_lu = item.get("landuse_code") or props.get("landuse_code") or props.get("gb_code") or ""
        lu_info = normalize_landuse_code(raw_lu)
        p_bldgs: list[dict[str, Any]] = []
        for bidx, bi in enumerate(item.get("buildings") or []):
            if not isinstance(bi, dict):
                continue
            try:
                bgeoms = extract_geometries(bi.get("geometry", bi), allowed_kinds=("Polygon", "MultiPolygon"))
            except _GEOM_ERRORS:
                continue
            if not bgeoms:
                continue
            bprops = bi.get("properties") if isinstance(bi.get("properties"), dict) else {}
            bh = _opt_float(bi.get("height_m", bprops.get("height_m")))
            bf = _opt_float(bi.get("floors", bprops.get("floors", bprops.get("floor"))))
            if bh is None and bf is not None and bf > 0:
                bh = round(bf * floor_height_m, 2)
            if bf is None and bh is not None and bh > 0:
                bf = max(1, int(round(bh / floor_height_m)))
            bid = str(bi.get("building_id") or bi.get("id") or f"{pid}_b{bidx + 1}").strip()
            rec = {
                "building_id": bid,
                "parcel_id": pid,
                "height_m": bh if (bh is not None and bh > 0) else 0.0,
                "floors": int(round(bf)) if (bf is not None and bf > 0) else 1,
                "base_elevation_m": float(_opt_float(bi.get("base_elevation_m")) or 0.0),
                "wgs_geom": bgeoms[0],
            }
            p_bldgs.append(rec)
            parsed_buildings.append(rec)

        parsed_parcels.append({
            "parcel_id": pid,
            "name": name,
            "landuse_raw": str(raw_lu or "").strip(),
            "landuse": lu_info,
            "far_in": _opt_float(item.get("far", props.get("far"))),
            "gfa_in": _opt_float(item.get("gfa_m2", props.get("gfa_m2"))),
            "footprint_in": _opt_float(item.get("footprint_m2", props.get("footprint_m2"))),
            "density_in": _opt_float(item.get("building_density_pct", props.get("building_density_pct"))),
            "height_in": _opt_float(item.get("height_m", props.get("height_m"))),
            "floors_in": _opt_float(item.get("floors", props.get("floors"))),
            "buildings": p_bldgs,
            "wgs_geom": unary_union(geoms) if len(geoms) > 1 else geoms[0],
        })

    # Top-level standalone buildings
    for bidx, bi in enumerate(buildings or []):
        if not isinstance(bi, dict):
            continue
        try:
            bgeoms = extract_geometries(bi.get("geometry", bi), allowed_kinds=("Polygon", "MultiPolygon"))
        except _GEOM_ERRORS:
            continue
        if not bgeoms:
            continue
        bprops = bi.get("properties") if isinstance(bi.get("properties"), dict) else {}
        bh = _opt_float(bi.get("height_m", bprops.get("height_m")))
        bf = _opt_float(bi.get("floors", bprops.get("floors", bprops.get("floor"))))
        if bh is None and bf is not None and bf > 0:
            bh = round(bf * floor_height_m, 2)
        if bf is None and bh is not None and bh > 0:
            bf = max(1, int(round(bh / floor_height_m)))
        bid = str(bi.get("building_id") or bi.get("id") or f"bldg_{bidx + 1}").strip()
        parsed_buildings.append({
            "building_id": bid,
            "parcel_id": str(bi.get("parcel_id") or ""),
            "height_m": bh if (bh is not None and bh > 0) else 0.0,
            "floors": int(round(bf)) if (bf is not None and bf > 0) else 1,
            "base_elevation_m": float(_opt_float(bi.get("base_elevation_m")) or 0.0),
            "wgs_geom": bgeoms[0],
        })

    road_wgs_list: list[Any] = []
    for raw_r in (roads or []):
        try:
            road_wgs_list.extend(extract_geometries(raw_r, allowed_kinds=("LineString", "MultiLineString")))
        except _GEOM_ERRORS:
            continue

    if not parsed_parcels and not parsed_buildings:
        return {
            "operator_rev": DISTRICT_FABRIC_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "reason_code": "NO_PARCELS_OR_BUILDINGS",
            "sub_statuses": {
                "fabric": "insufficient_data",
                "street_wall": "insufficient_data",
                "view_corridor": "insufficient_data",
                "parking": "insufficient_data",
                "public_facilities": "insufficient_data",
            },
            "summary": {
                "parcel_count": 0,
                "total_site_area_m2": 0.0,
                "union_site_area_m2": 0.0,
                "total_gfa_m2": 0.0,
                "total_footprint_m2": 0.0,
                "weighted_far": None,
                "weighted_building_density_pct": None,
                "landuse_mix": {},
                "landuse_mix_entropy": None,
            },
            "parcels": [],
            "street_wall": {
                "status": "insufficient_data",
                "continuity_ratio": None,
                "occupied_frontage_m": 0.0,
                "total_frontage_m": 0.0,
                "corridor_range_m": [STREET_WALL_MIN_M, STREET_WALL_MAX_M],
                "road_count": 0,
            },
            "view_corridor": {
                "status": "insufficient_data",
                "intrusion_count": 0,
                "max_intrusion_m": 0.0,
                "intrusions": [],
                "corridor_geojson": {"type": "FeatureCollection", "features": []},
            },
            "transport": {
                "spaces_required": 0,
                "by_category": {},
                "proposed_parking_spaces": proposed_parking_spaces,
                "parking_deficit": None,
                "peak_hour_person_trips": 0.0,
                "peak_hour_pcu": 0.0,
            },
            "public_facilities": {
                "status": "insufficient_data",
                "reason_code": "MISSING_POPULATION_DATA",
                "population": None,
                "requirements": None,
                "adequacy": None,
            },
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    # Build unified metric CRS plane
    geom_pool = [p["wgs_geom"] for p in parsed_parcels] + [b["wgs_geom"] for b in parsed_buildings]
    vc_pts: tuple[tuple[float, float, float], tuple[float, float, float], float] | None = None
    if isinstance(view_corridor, dict) and view_corridor.get("viewpoint") is not None and view_corridor.get("landmark") is not None:
        vp = _parse_3d_point(view_corridor["viewpoint"], 1.6)
        lm = _parse_3d_point(view_corridor["landmark"], 50.0)
        cw = float(_opt_float(view_corridor.get("corridor_width_m")) or 30.0)
        if cw <= 0.0:
            raise ValueError("INVALID_CORRIDOR_WIDTH")
        vc_pts = (vp, lm, cw)
        geom_pool.extend([Point(vp[0], vp[1]), Point(lm[0], lm[1])])

    plane = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=analysis_crs)

    for p in parsed_parcels:
        p["proj_geom"] = plane.project(p["wgs_geom"])
        p["site_area_m2"] = float(p["proj_geom"].area)
    for b in parsed_buildings:
        b["proj_geom"] = plane.project(b["wgs_geom"])
        b["footprint_m2"] = float(b["proj_geom"].area)

    # ------------------------------------------------------------------
    # 1. Multi-Parcel District Indicators & Land-Use Mix
    # ------------------------------------------------------------------
    parcel_rows: list[dict[str, Any]] = []
    total_site_area = 0.0
    total_gfa = 0.0
    total_footprint = 0.0
    area_by_cat: dict[str, float] = {}
    gfa_by_cat: dict[str, float] = {}
    overlay_features: list[dict[str, Any]] = []

    for p in parsed_parcels:
        s_area = p["site_area_m2"]
        total_site_area += s_area

        # Footprint & GFA priority: explicit buildings > explicit gfa_m2/footprint_m2 > far/density
        if p["buildings"]:
            b_union = unary_union([b["proj_geom"] for b in p["buildings"]])
            fp = p["footprint_in"] if p["footprint_in"] is not None else float(b_union.area)
            gfa_from_b = sum(b["footprint_m2"] * b["floors"] for b in p["buildings"])
            gfa = p["gfa_in"] if p["gfa_in"] is not None else gfa_from_b
        else:
            if p["footprint_in"] is not None:
                fp = p["footprint_in"]
            elif p["density_in"] is not None:
                fp = (p["density_in"] / 100.0) * s_area
            else:
                fp = 0.0

            if p["gfa_in"] is not None:
                gfa = p["gfa_in"]
            elif p["far_in"] is not None:
                gfa = p["far_in"] * s_area
            elif fp > 0.0 and (p["floors_in"] or p["height_in"]):
                fl = p["floors_in"] if p["floors_in"] else max(1.0, round(float(p["height_in"]) / floor_height_m))
                gfa = fp * fl
            else:
                gfa = 0.0

        far = round(gfa / s_area, 4) if s_area > 0 else 0.0
        density_pct = round((fp / s_area) * 100.0, 2) if s_area > 0 else 0.0
        total_gfa += gfa
        total_footprint += fp

        weights = _category_weights_for_code(p["landuse_raw"])
        for cat, w in weights.items():
            area_by_cat[cat] = area_by_cat.get(cat, 0.0) + s_area * w
            gfa_by_cat[cat] = gfa_by_cat.get(cat, 0.0) + gfa * w

        parcel_rows.append({
            "parcel_id": p["parcel_id"],
            "name": p["name"],
            "landuse_code": p["landuse"]["gb_code"] or p["landuse_raw"],
            "landuse_label": p["landuse"]["label"],
            "site_area_m2": round(s_area, 2),
            "gfa_m2": round(gfa, 2),
            "footprint_m2": round(fp, 2),
            "far": far,
            "building_density_pct": density_pct,
            "building_count": len(p["buildings"]),
        })
        gj = safe_geojson_output(plane, p["proj_geom"])
        if gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "district_parcel",
                    "parcel_id": p["parcel_id"],
                    "name": p["name"],
                    "far": far,
                    "gfa_m2": round(gfa, 2),
                    "landuse_code": p["landuse"]["gb_code"] or p["landuse_raw"],
                },
            })

    union_site_area = float(unary_union([p["proj_geom"] for p in parsed_parcels]).area) if parsed_parcels else 0.0
    weighted_far = round(total_gfa / total_site_area, 4) if total_site_area > 0 else None
    weighted_density = round((total_footprint / total_site_area) * 100.0, 2) if total_site_area > 0 else None

    landuse_mix: dict[str, dict[str, Any]] = {}
    entropy = 0.0
    for cat, a_val in sorted(area_by_cat.items()):
        share_area = (a_val / total_site_area) if total_site_area > 0 else 0.0
        g_val = gfa_by_cat.get(cat, 0.0)
        share_gfa = (g_val / total_gfa) if total_gfa > 0 else 0.0
        landuse_mix[cat] = {
            "area_m2": round(a_val, 2),
            "area_share_pct": round(share_area * 100.0, 2),
            "gfa_m2": round(g_val, 2),
            "gfa_share_pct": round(share_gfa * 100.0, 2),
        }
        if share_area > 1e-9:
            entropy -= share_area * math.log(share_area)
    norm_entropy = round(entropy / math.log(len(landuse_mix)), 4) if len(landuse_mix) > 1 else (0.0 if landuse_mix else None)

    # ------------------------------------------------------------------
    # 2. Street-Wall Continuity Ratio along Abutting Roads ([3m, 15m])
    # ------------------------------------------------------------------
    district_geom = unary_union(
        [p["proj_geom"] for p in parsed_parcels] + [b["proj_geom"] for b in parsed_buildings]
    )
    proj_roads: list[LineString] = []
    if road_wgs_list:
        clip_zone = district_geom.buffer(20.0)
        for rg in road_wgs_list:
            try:
                rp = plane.project(rg)
            except _GEOM_ERRORS:
                continue
            clipped = rp.intersection(clip_zone)
            proj_roads.extend(_iter_line_parts(clipped))

    if not proj_roads or not parsed_buildings:
        street_wall: dict[str, Any] = {
            "status": "insufficient_data",
            "reason_code": "MISSING_ROADS_OR_BUILDINGS",
            "continuity_ratio": None,
            "occupied_frontage_m": 0.0,
            "total_frontage_m": round(sum(r.length for r in proj_roads), 2),
            "corridor_range_m": [STREET_WALL_MIN_M, STREET_WALL_MAX_M],
            "road_count": len(proj_roads),
        }
    else:
        total_frontage = 0.0
        occupied_frontage = 0.0
        bldg_geoms = [b["proj_geom"] for b in parsed_buildings]
        for road_line in proj_roads:
            coords = list(road_line.coords)
            for si in range(len(coords) - 1):
                seg = LineString([coords[si], coords[si + 1]])
                if seg.length < 0.5:
                    continue
                total_frontage += seg.length
                outer_buf = seg.buffer(STREET_WALL_MAX_M, cap_style="flat")
                inner_buf = seg.buffer(STREET_WALL_MIN_M, cap_style="flat")
                annulus = outer_buf.difference(inner_buf)
                intervals: list[tuple[float, float]] = []
                for bg in bldg_geoms:
                    if not bg.intersects(outer_buf):
                        continue
                    facade = bg.boundary.intersection(annulus)
                    if facade.is_empty:
                        facade = bg.intersection(annulus)
                    if facade.is_empty:
                        continue
                    pts = _extract_coords_2d(facade)
                    if len(pts) >= 2:
                        projs = [float(seg.project(Point(x, y))) for x, y in pts]
                        s_lo, s_hi = min(projs), max(projs)
                        if s_hi - s_lo > 0.25:
                            intervals.append((max(0.0, s_lo), min(seg.length, s_hi)))
                occupied_frontage += _merge_intervals(intervals)

        ratio = round(min(1.0, occupied_frontage / total_frontage), 4) if total_frontage > 0 else 0.0
        street_wall = {
            "status": "ok",
            "reason_code": "OK",
            "continuity_ratio": ratio,
            "occupied_frontage_m": round(occupied_frontage, 2),
            "total_frontage_m": round(total_frontage, 2),
            "corridor_range_m": [STREET_WALL_MIN_M, STREET_WALL_MAX_M],
            "road_count": len(proj_roads),
        }

    # ------------------------------------------------------------------
    # 3. 3D View Corridor / Skyline Sightline Check
    # ------------------------------------------------------------------
    corridor_features: list[dict[str, Any]] = []
    intrusions: list[dict[str, Any]] = []
    max_intrusion_m = 0.0

    if vc_pts is None:
        vc_result: dict[str, Any] = {
            "status": "insufficient_data",
            "reason_code": "NO_VIEW_CORRIDOR_SPECIFIED",
            "intrusion_count": 0,
            "max_intrusion_m": 0.0,
            "intrusions": [],
            "corridor_geojson": {"type": "FeatureCollection", "features": []},
        }
    else:
        (v_lon, v_lat, v_h), (l_lon, l_lat, l_h), c_width = vc_pts
        vp_proj = plane.project(Point(v_lon, v_lat))
        lm_proj = plane.project(Point(l_lon, l_lat))
        sightline = LineString([(vp_proj.x, vp_proj.y), (lm_proj.x, lm_proj.y)])
        total_dist = float(sightline.length)
        if total_dist < 1.0:
            raise ValueError("VIEWPOINT_AND_LANDMARK_COINCIDENT")
        corridor_poly = sightline.buffer(c_width / 2.0, cap_style="flat")

        sl_gj = safe_geojson_output(plane, sightline)
        cp_gj = safe_geojson_output(plane, corridor_poly)
        if sl_gj is not None:
            corridor_features.append({
                "type": "Feature",
                "geometry": sl_gj,
                "properties": {
                    "layer": "view_corridor_sightline",
                    "eye_height_m": v_h,
                    "landmark_height_m": l_h,
                    "length_m": round(total_dist, 2),
                },
            })
        if cp_gj is not None:
            corridor_features.append({
                "type": "Feature",
                "geometry": cp_gj,
                "properties": {
                    "layer": "view_corridor_zone",
                    "corridor_width_m": c_width,
                },
            })

        # Screen every building (plus parcels with explicit height_m if they have no buildings)
        volumes: list[dict[str, Any]] = [
            {
                "id": b["building_id"],
                "geom": b["proj_geom"],
                "top_m": b["base_elevation_m"] + b["height_m"],
            }
            for b in parsed_buildings
            if b["height_m"] > 0.0
        ]
        for p in parsed_parcels:
            if not p["buildings"] and p["height_in"] is not None and p["height_in"] > 0.0:
                volumes.append({
                    "id": p["parcel_id"],
                    "geom": p["proj_geom"],
                    "top_m": float(p["height_in"]),
                })

        for vol in volumes:
            if not vol["geom"].intersects(corridor_poly):
                continue
            inter = vol["geom"].intersection(corridor_poly)
            if inter.is_empty:
                continue
            pts = _extract_coords_2d(inter)
            c_pt = inter.centroid
            if not c_pt.is_empty:
                pts.append((float(c_pt.x), float(c_pt.y)))

            worst_intrusion = -math.inf
            worst_d = 0.0
            worst_allowed = 0.0
            for px, py in pts:
                d = float(sightline.project(Point(px, py)))
                if d <= 0.5 or d >= total_dist - 1.0:
                    continue
                allowed_h = v_h + (d / total_dist) * (l_h - v_h)
                intr = vol["top_m"] - allowed_h
                if intr > worst_intrusion:
                    worst_intrusion = intr
                    worst_d = d
                    worst_allowed = allowed_h

            if worst_intrusion > 1e-6:
                intr_rounded = round(worst_intrusion, 3)
                max_intrusion_m = max(max_intrusion_m, intr_rounded)
                row = {
                    "building_id": vol["id"],
                    "distance_from_viewpoint_m": round(worst_d, 2),
                    "building_height_m": round(vol["top_m"], 2),
                    "allowed_height_m": round(worst_allowed, 2),
                    "intrusion_m": intr_rounded,
                }
                intrusions.append(row)
                igj = safe_geojson_output(plane, inter)
                if igj is not None:
                    corridor_features.append({
                        "type": "Feature",
                        "geometry": igj,
                        "properties": {
                            "layer": "view_corridor_intrusion",
                            **row,
                        },
                    })

        vc_result = {
            "status": "blocked" if intrusions else "ok",
            "reason_code": "VIEW_CORRIDOR_INTRUSION" if intrusions else "OK",
            "sightline_length_m": round(total_dist, 2),
            "corridor_width_m": c_width,
            "eye_height_m": v_h,
            "landmark_height_m": l_h,
            "intrusion_count": len(intrusions),
            "max_intrusion_m": round(max_intrusion_m, 3),
            "intrusions": intrusions,
            "corridor_geojson": {"type": "FeatureCollection", "features": corridor_features},
        }
        overlay_features.extend(corridor_features)

    # ------------------------------------------------------------------
    # 4. Vehicular Parking & Peak-Hour Trip Generation
    # ------------------------------------------------------------------
    rates = {**DEFAULT_PARKING_RATES, **{k: float(v) for k, v in (parking_rates or {}).items() if _num(v) and float(v) >= 0}}
    spaces_by_cat: dict[str, int] = {}
    raw_spaces_total = 0.0
    person_trips_total = 0.0
    for cat, g_val in sorted(gfa_by_cat.items()):
        if cat == "green" or g_val <= 0.0:
            continue
        p_rate = rates.get(cat, rates["other"])
        sp = (g_val / 100.0) * p_rate
        spaces_by_cat[cat] = int(math.ceil(sp))
        raw_spaces_total += sp
        t_rate = PEAK_HOUR_TRIP_RATES.get(cat, PEAK_HOUR_TRIP_RATES["other"])
        person_trips_total += (g_val / 100.0) * t_rate

    spaces_required = int(math.ceil(raw_spaces_total)) if raw_spaces_total > 0 else 0
    parking_deficit: int | None = None
    parking_status = "ok"
    if proposed_parking_spaces is not None:
        parking_deficit = max(0, spaces_required - int(proposed_parking_spaces))
        if parking_deficit > 0:
            parking_status = "blocked"

    mode_share = max(0.05, min(0.95, float(auto_mode_share)))
    occ = max(1.0, min(4.0, float(avg_occupancy)))
    peak_hour_pcu = round((person_trips_total * mode_share) / occ, 2)

    transport = {
        "status": parking_status,
        "spaces_required": spaces_required,
        "by_category": spaces_by_cat,
        "proposed_parking_spaces": int(proposed_parking_spaces) if proposed_parking_spaces is not None else None,
        "parking_deficit": parking_deficit,
        "peak_hour_person_trips": round(person_trips_total, 2),
        "peak_hour_pcu": peak_hour_pcu,
        "assumptions": {
            "auto_mode_share": mode_share,
            "avg_occupancy": occ,
        },
    }

    # ------------------------------------------------------------------
    # 5. Public Facility Capacity Adequacy (STRICTLY insufficient_data if population is None!)
    # ------------------------------------------------------------------
    if population is None or not _num(population) or float(population) <= 0.0:
        public_facilities: dict[str, Any] = {
            "status": "insufficient_data",
            "reason_code": "MISSING_POPULATION_DATA",
            "population": None,
            "requirements": None,
            "adequacy": None,
        }
    else:
        pop = float(population)
        k_pop = pop / 1000.0
        reqs = {k: round(v * k_pop, 2) for k, v in FACILITY_PER_1000_M2.items()}
        prov_in = provided_facilities if isinstance(provided_facilities, dict) else {}
        prov_ps = _opt_float(prov_in.get("public_service_gfa_m2"))
        if prov_ps is None:
            prov_ps = round(gfa_by_cat.get("public_service", 0.0), 2)
        prov_green = _opt_float(prov_in.get("public_green_m2"))
        if prov_green is None:
            prov_green = round(area_by_cat.get("green", 0.0), 2)

        ps_ratio = round(prov_ps / reqs["public_service_gfa_m2"], 3) if reqs["public_service_gfa_m2"] > 0 else 1.0
        green_ratio = round(prov_green / reqs["public_green_m2"], 3) if reqs["public_green_m2"] > 0 else 1.0
        pf_ok = (prov_ps + 1e-6 >= reqs["public_service_gfa_m2"]) and (prov_green + 1e-6 >= reqs["public_green_m2"])
        public_facilities = {
            "status": "ok" if pf_ok else "blocked",
            "reason_code": "OK" if pf_ok else "FACILITY_CAPACITY_DEFICIT",
            "population": round(pop, 1),
            "requirements": reqs,
            "adequacy": {
                "public_service_gfa_provided_m2": round(prov_ps, 2),
                "public_service_gfa_required_m2": reqs["public_service_gfa_m2"],
                "public_service_adequacy_ratio": ps_ratio,
                "public_green_provided_m2": round(prov_green, 2),
                "public_green_required_m2": reqs["public_green_m2"],
                "public_green_adequacy_ratio": green_ratio,
            },
        }

    # Overall status aggregation
    sub_statuses = {
        "fabric": "ok" if parsed_parcels else "insufficient_data",
        "street_wall": street_wall["status"],
        "view_corridor": vc_result["status"],
        "parking": parking_status,
        "public_facilities": public_facilities["status"],
    }
    if vc_result["status"] == "blocked":
        overall_status = "blocked"
        reason_code = "VIEW_CORRIDOR_INTRUSION"
    elif parking_status == "blocked":
        overall_status = "blocked"
        reason_code = "PARKING_CAPACITY_DEFICIT"
    elif public_facilities["status"] == "blocked":
        overall_status = "blocked"
        reason_code = "FACILITY_CAPACITY_DEFICIT"
    else:
        overall_status = "ok"
        reason_code = "OK"

    return {
        "operator_rev": DISTRICT_FABRIC_REV,
        "analysis_crs": plane.dst.to_string(),
        "status": overall_status,
        "reason_code": reason_code,
        "sub_statuses": sub_statuses,
        "summary": {
            "parcel_count": len(parsed_parcels),
            "building_count": len(parsed_buildings),
            "total_site_area_m2": round(total_site_area, 2),
            "union_site_area_m2": round(union_site_area, 2),
            "parcel_overlap_m2": round(max(0.0, total_site_area - union_site_area), 2),
            "total_gfa_m2": round(total_gfa, 2),
            "total_footprint_m2": round(total_footprint, 2),
            "weighted_far": weighted_far,
            "weighted_building_density_pct": weighted_density,
            "landuse_mix": landuse_mix,
            "landuse_mix_entropy": norm_entropy,
        },
        "parcels": parcel_rows,
        "street_wall": street_wall,
        "view_corridor": vc_result,
        "transport": transport,
        "public_facilities": public_facilities,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }
