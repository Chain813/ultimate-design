"""GB 50180-2018 Residential Sunlight/Daylight & GB 50016-2014(2018) Fire Separation Solver.

Solar Geometry (GB 50180-2018):
- Exact spherical trigonometry for solar altitude `alpha` and clockwise-from-North azimuth `gamma`
  given site latitude `phi`, standard-day declination `delta` (`dahan` Jan 20 = -20.1 deg,
  `dongzhi` Dec 21 = -23.44 deg), and hour angle `omega = 15 * (t - 12)` at 15-min intervals
  across the statutory effective window (`08:00-16:00` dahan / `09:00-15:00` dongzhi).
- Casts exact swept directional shadow polygons in projected metric CRS along vector
  `(-H/tan(alpha) * sin(gamma), -H/tan(alpha) * cos(gamma))` for all steps with `alpha > 5 deg`.
- Samples south-facing facade points of target residential buildings to compute exact
  cumulative unobstructed sunshine hours and spacing ratio `L / H`.

Fire Separation & Fire Lane (GB 50016-2014/2018):
- Pairwise minimum polygon-to-polygon metric clearance:
  multi-story (<= 24m) to multi-story >= 6.0m;
  high-rise (> 24m) to multi-story >= 9.0m;
  high-rise to high-rise >= 13.0m.
- Perimeter fire lane clearance (>= 4.0m) and turning pad (12m x 12m, or 15m x 15m if > 24m).
"""
from __future__ import annotations

import math
from typing import Any

from shapely import STRtree, affinity
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import nearest_points, unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _num,
    _opt_float,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS

SUNLIGHT_FIRE_REV = "l4-sunlight-fire.v1"

# GB 50180-2018 solar declination (degrees) and effective true solar time window (hours)
STANDARD_DAYS: dict[str, dict[str, Any]] = {
    "dahan": {
        "label": "大寒日 (1月20日)",
        "declination_deg": -20.1,
        "window_start_h": 8.0,
        "window_end_h": 16.0,
        "default_required_hours": 2.0,
        "representative_times": [9.0, 12.0, 15.0],
    },
    "dongzhi": {
        "label": "冬至日 (12月21日)",
        "declination_deg": -23.44,
        "window_start_h": 9.0,
        "window_end_h": 15.0,
        "default_required_hours": 1.0,
        "representative_times": [9.5, 12.0, 14.5],
    },
}

# GB 50180-2018 Table 4.0.9 architectural climate-zone daylight defaults (large-city baseline)
CLIMATE_ZONE_DEFAULTS: dict[str, tuple[str, float]] = {
    "I": ("dahan", 2.0),
    "II": ("dahan", 2.0),
    "III": ("dahan", 2.0),
    "IV": ("dongzhi", 1.0),
    "V": ("dahan", 3.0),
    "VI": ("dahan", 2.0),
    "VII": ("dahan", 2.0),
}

MIN_SOLAR_ALTITUDE_DEG = 5.0
HIGH_RISE_THRESHOLD_M = 24.0
FIRE_LANE_MIN_WIDTH_M = 4.0


def solar_position(lat_deg: float, declination_deg: float, solar_time_h: float) -> tuple[float, float]:
    """Return `(solar_altitude_deg, solar_azimuth_deg)` (azimuth clockwise from True North).

    Spherical trigonometry in local ENU frame:
      sin(alpha) = sin(phi)*sin(delta) + cos(phi)*cos(delta)*cos(omega)
      u_east  = -cos(delta)*sin(omega)
      u_north =  cos(phi)*sin(delta) - sin(phi)*cos(delta)*cos(omega)
      azimuth = atan2(u_east, u_north) mod 360
    """
    phi = math.radians(float(lat_deg))
    delta = math.radians(float(declination_deg))
    omega = math.radians(15.0 * (float(solar_time_h) - 12.0))

    sin_alpha = math.sin(phi) * math.sin(delta) + math.cos(phi) * math.cos(delta) * math.cos(omega)
    sin_alpha = max(-1.0, min(1.0, sin_alpha))
    alpha_rad = math.asin(sin_alpha)

    u_east = -math.cos(delta) * math.sin(omega)
    u_north = math.cos(phi) * math.sin(delta) - math.sin(phi) * math.cos(delta) * math.cos(omega)
    az_deg = math.degrees(math.atan2(u_east, u_north)) % 360.0
    return math.degrees(alpha_rad), az_deg


def shadow_vector(height_m: float, altitude_deg: float, azimuth_deg: float) -> tuple[float, float, float]:
    """Return `(dx, dy, length_m)` of shadow cast in planar East(+x)/North(+y) meters."""
    if height_m <= 0.0 or altitude_deg <= 0.0:
        return 0.0, 0.0, 0.0
    alt_rad = math.radians(altitude_deg)
    az_rad = math.radians(azimuth_deg)
    length_m = float(height_m) / math.tan(alt_rad)
    dx = -length_m * math.sin(az_rad)
    dy = -length_m * math.cos(az_rad)
    return dx, dy, length_m


def _sweep_single_polygon(poly: Polygon, dx: float, dy: float) -> Polygon | MultiPolygon:
    """Exact swept shadow of a Polygon (convex or concave) translated by `(dx, dy)`."""
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return poly
    translated = affinity.translate(poly, xoff=dx, yoff=dy)
    # Fast exact path for convex footprints without holes: swept volume == convex hull of base + top
    if not poly.interiors:
        hull = poly.convex_hull
        if hull.area > 0.0 and poly.area >= 0.985 * hull.area:
            return MultiPolygon([poly, translated]).convex_hull
    parts: list[Any] = [poly, translated]

    def _add_ring_walls(coords) -> None:
        pts = list(coords)
        for i in range(len(pts) - 1):
            x0, y0 = pts[i][0], pts[i][1]
            x1, y1 = pts[i + 1][0], pts[i + 1][1]
            quad = Polygon([
                (x0, y0),
                (x1, y1),
                (x1 + dx, y1 + dy),
                (x0 + dx, y0 + dy),
                (x0, y0),
            ])
            if not quad.is_empty and quad.area > 1e-6:
                if not quad.is_valid:
                    quad = quad.buffer(0)
                if not quad.is_empty:
                    parts.append(quad)

    _add_ring_walls(poly.exterior.coords)
    for interior in poly.interiors:
        _add_ring_walls(interior.coords)

    merged = unary_union(parts)
    if merged.is_empty or not merged.is_valid:
        merged = unary_union([poly, translated]).convex_hull
    return merged


def cast_shadow_polygon(geom: Polygon | MultiPolygon, height_m: float, altitude_deg: float, azimuth_deg: float):
    """Cast the exact directional shadow polygon of a building footprint in metric CRS."""
    dx, dy, _ = shadow_vector(height_m, altitude_deg, azimuth_deg)
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return geom
    if isinstance(geom, Polygon):
        return _sweep_single_polygon(geom, dx, dy)
    if isinstance(geom, MultiPolygon):
        return unary_union([_sweep_single_polygon(p, dx, dy) for p in geom.geoms])
    return geom


def _sample_south_facade_points(geom: Polygon | MultiPolygon) -> list[Point]:
    """Extract sampling points along south-facing facades (outward normal n_y < -0.25), nudged 0.05m outward."""
    polys = [geom] if isinstance(geom, Polygon) else list(geom.geoms)
    samples: list[Point] = []
    for raw_poly in polys:
        poly = orient(raw_poly, sign=1.0)  # CCW exterior -> outward normal of (ex, ey) is (ey, -ex)
        coords = list(poly.exterior.coords)
        for i in range(len(coords) - 1):
            x0, y0 = coords[i][0], coords[i][1]
            x1, y1 = coords[i + 1][0], coords[i + 1][1]
            ex, ey = x1 - x0, y1 - y0
            seg_len = math.hypot(ex, ey)
            if seg_len < 0.5:
                continue
            nx, ny = ey / seg_len, -ex / seg_len
            if ny < -0.25:  # South-facing (SE through SW)
                n_pts = max(3, min(11, int(math.ceil(seg_len / 5.0)) + 1))
                for k in range(n_pts):
                    frac = (k + 0.5) / n_pts
                    px = x0 + frac * ex + 0.05 * nx
                    py = y0 + frac * ey + 0.05 * ny
                    samples.append(Point(px, py))
    if not samples:
        minx, miny, maxx, _ = geom.bounds
        samples.append(Point((minx + maxx) / 2.0, miny - 0.05))
    return samples


def _fire_separation_requirement(h_a: float, h_b: float) -> tuple[float, str]:
    """GB 50016-2014(2018) pairwise fire separation clearance between two civil buildings."""
    a_high = h_a > HIGH_RISE_THRESHOLD_M
    b_high = h_b > HIGH_RISE_THRESHOLD_M
    if a_high and b_high:
        return 13.0, "high_to_high"
    if a_high or b_high:
        return 9.0, "high_to_multi"
    return 6.0, "multi_to_multi"


def _format_solar_time(hours: float) -> str:
    total_min = int(round(hours * 60.0))
    return f"{total_min // 60:02d}:{total_min % 60:02d}"


def _parse_building_records(
    raw_buildings: list[dict[str, Any]],
    *,
    default_role: str = "proposed",
) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_buildings or []):
        if not isinstance(item, dict):
            continue
        geom_raw = item.get("geometry", item)
        try:
            geoms = extract_geometries(geom_raw, allowed_kinds=("Polygon", "MultiPolygon"))
        except _GEOM_ERRORS:
            continue
        if not geoms:
            continue
        geom = geoms[0]
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        bid = str(
            item.get("building_id")
            or item.get("id")
            or props.get("building_id")
            or props.get("id")
            or f"{default_role}_{idx + 1}"
        ).strip()
        name = str(item.get("name") or props.get("name") or bid).strip()[:120]
        height_m = _opt_float(item.get("height_m", props.get("height_m")))
        floors = _opt_float(item.get("floors", props.get("floors", props.get("floor"))))
        if height_m is None or height_m <= 0.0:
            if floors is not None and floors > 0.0:
                height_m = round(floors * 3.0, 2)
            else:
                continue
        role = str(item.get("role") or props.get("role") or default_role).strip().lower()
        if role not in ("proposed", "context"):
            role = default_role
        is_res_raw = item.get("is_residential", props.get("is_residential"))
        is_residential = bool(is_res_raw) if is_res_raw is not None else (role == "proposed")
        parsed.append({
            "building_id": bid,
            "name": name,
            "role": role,
            "is_residential": is_residential,
            "height_m": round(float(height_m), 3),
            "floors": int(round(floors)) if floors is not None and floors > 0 else max(1, int(round(height_m / 3.0))),
            "wgs_geom": geom,
        })
    return parsed


def solve_sunlight_and_fire(
    buildings: list[dict[str, Any]],
    *,
    context_buildings: list[dict[str, Any]] | None = None,
    parcel_boundary: dict[str, Any] | None = None,
    standard_day: str | None = None,
    climate_zone: str | None = None,
    required_hours: float | None = None,
    step_minutes: int = 15,
    sill_height_m: float = 0.0,
    fire_lane_width_m: float | None = None,
    analysis_crs: str | None = None,
    include_context_pairs: bool = False,
) -> dict[str, Any]:
    """Run deterministic GB 50180-2018 sunlight & GB 50016-2014(2018) fire separation analysis."""
    # Resolve standard day & required hours (explicit args override climate-zone defaults)
    day_key = str(standard_day).strip().lower() if standard_day is not None else ""
    if climate_zone and str(climate_zone).strip().upper() in CLIMATE_ZONE_DEFAULTS:
        cz_day, cz_hours = CLIMATE_ZONE_DEFAULTS[str(climate_zone).strip().upper()]
        if not day_key:
            day_key = cz_day
        if required_hours is None:
            required_hours = cz_hours
    if not day_key:
        day_key = "dahan"
    if day_key not in STANDARD_DAYS:
        raise ValueError(f"Unsupported standard_day: {standard_day!r} (expected 'dahan' or 'dongzhi')")

    day_cfg = STANDARD_DAYS[day_key]
    req_h = float(required_hours) if _num(required_hours) and float(required_hours) >= 0.0 else float(day_cfg["default_required_hours"])
    step_min = max(5, min(60, int(step_minutes)))
    sill_h = max(0.0, min(3.0, float(sill_height_m or 0.0)))

    proposed = _parse_building_records(buildings, default_role="proposed")
    context = _parse_building_records(context_buildings or [], default_role="context")
    all_bldgs = proposed + context

    parcel_wgs = None
    if parcel_boundary is not None:
        try:
            p_list = extract_geometries(parcel_boundary, allowed_kinds=("Polygon", "MultiPolygon"))
            if p_list:
                parcel_wgs = unary_union(p_list)
        except _GEOM_ERRORS as exc:
            raise ValueError("INVALID_PARCEL_BOUNDARY") from exc

    if not all_bldgs:
        return {
            "operator_rev": SUNLIGHT_FIRE_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "reason_code": "NO_VALID_BUILDINGS",
            "site_latitude_deg": None,
            "standard_day": day_key,
            "solar_declination_deg": day_cfg["declination_deg"],
            "effective_window": f"{_format_solar_time(day_cfg['window_start_h'])}-{_format_solar_time(day_cfg['window_end_h'])}",
            "required_hours": req_h,
            "noon_solar_altitude_deg": None,
            "noon_shadow_factor": None,
            "sunlight": {
                "status": "insufficient_data",
                "passed_count": 0,
                "blocked_count": 0,
                "min_sunshine_hours": None,
                "buildings": [],
                "shadow_geojson": {"type": "FeatureCollection", "features": []},
            },
            "fire_separation": {
                "status": "insufficient_data",
                "checked_pairs": 0,
                "violation_count": 0,
                "violations": [],
                "conflict_geojson": {"type": "FeatureCollection", "features": []},
            },
            "fire_lane": {
                "status": "insufficient_data",
                "min_perimeter_clearance_m": None,
                "required_width_m": FIRE_LANE_MIN_WIDTH_M,
                "turning_pad_required_m": 12.0,
                "turning_pad_ok": None,
            },
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    # Build unified metric CRS plane
    geom_pool = [b["wgs_geom"] for b in all_bldgs]
    if parcel_wgs is not None:
        geom_pool.append(parcel_wgs)
    plane = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=analysis_crs)

    for b in all_bldgs:
        b["proj_geom"] = plane.project(b["wgs_geom"])
        b["centroid_wgs"] = b["wgs_geom"].centroid

    parcel_proj = plane.project(parcel_wgs) if parcel_wgs is not None else None

    # Site latitude from centroids of proposed buildings (or all buildings if proposed empty)
    lat_source = proposed if proposed else all_bldgs
    site_lat_deg = sum(float(b["centroid_wgs"].y) for b in lat_source) / len(lat_source)
    decl_deg = float(day_cfg["declination_deg"])

    # Noon astronomical diagnostics (exact GB 50180 solar altitude & shadow length ratio 1/tan(alpha))
    noon_alt_deg, noon_az_deg = solar_position(site_lat_deg, decl_deg, 12.0)
    noon_shadow_factor = round(1.0 / math.tan(math.radians(noon_alt_deg)), 4) if noon_alt_deg > 0.5 else None

    # ------------------------------------------------------------------
    # 1. GB 50180-2018 Multi-Step Solar Shadow Integration
    # ------------------------------------------------------------------
    start_h = float(day_cfg["window_start_h"])
    end_h = float(day_cfg["window_end_h"])
    dt_h = step_min / 60.0
    n_steps = max(1, int(round((end_h - start_h) / dt_h)))

    # Pre-sample south facade points for target residential buildings
    target_indices = [i for i, b in enumerate(all_bldgs) if b["is_residential"]]
    sample_points_by_idx: dict[int, list[Point]] = {
        i: _sample_south_facade_points(all_bldgs[i]["proj_geom"]) for i in target_indices
    }
    unobstructed_steps: dict[int, list[int]] = {
        i: [0] * len(sample_points_by_idx[i]) for i in target_indices
    }
    blocker_hits: dict[int, dict[int, int]] = {i: {} for i in target_indices}

    # Pre-flatten all south facade sample points for vectorized C-level STRtree shadow queries
    flat_pts: list[Point] = []
    flat_meta: list[tuple[int, int]] = []
    for ti in target_indices:
        for pi, pt in enumerate(sample_points_by_idx[ti]):
            flat_pts.append(pt)
            flat_meta.append((ti, pi))

    effective_step_count = 0
    for k in range(n_steps):
        t_h = start_h + (k + 0.5) * dt_h
        alt_deg, az_deg = solar_position(site_lat_deg, decl_deg, t_h)
        if alt_deg <= MIN_SOLAR_ALTITUDE_DEG:
            continue
        effective_step_count += 1
        if not flat_pts:
            continue
        shadows_at_step = [
            cast_shadow_polygon(b["proj_geom"], max(0.0, b["height_m"] - sill_h), alt_deg, az_deg)
            for b in all_bldgs
        ]
        shadow_tree = STRtree(shadows_at_step)
        # query(flat_pts, predicate="covered_by") is the exact dual of shadow.covers(pt)
        pairs = shadow_tree.query(flat_pts, predicate="covered_by")
        blocked_by_pt: dict[int, int] = {}
        for pt_idx_raw, sh_idx_raw in zip(pairs[0].tolist(), pairs[1].tolist()):
            if pt_idx_raw in blocked_by_pt:
                continue
            ti_hit = flat_meta[pt_idx_raw][0]
            if sh_idx_raw == ti_hit:
                continue
            blocked_by_pt[pt_idx_raw] = sh_idx_raw
        for pt_idx, (ti, pi) in enumerate(flat_meta):
            blocker = blocked_by_pt.get(pt_idx)
            if blocker is None:
                unobstructed_steps[ti][pi] += 1
            else:
                blocker_hits[ti][blocker] = blocker_hits[ti].get(blocker, 0) + 1

    # Representative shadow GeoJSON at key solar times (e.g. 09:00, 12:00, 15:00)
    shadow_features: list[dict[str, Any]] = []
    for rep_h in day_cfg["representative_times"]:
        alt_deg, az_deg = solar_position(site_lat_deg, decl_deg, rep_h)
        if alt_deg <= MIN_SOLAR_ALTITUDE_DEG:
            continue
        t_label = _format_solar_time(rep_h)
        for b in all_bldgs:
            _, _, sh_len = shadow_vector(b["height_m"], alt_deg, az_deg)
            sh_poly = cast_shadow_polygon(b["proj_geom"], max(0.0, b["height_m"] - sill_h), alt_deg, az_deg)
            gj = safe_geojson_output(plane, sh_poly)
            if gj is not None:
                shadow_features.append({
                    "type": "Feature",
                    "geometry": gj,
                    "properties": {
                        "layer": "sunlight_shadow",
                        "building_id": b["building_id"],
                        "name": b["name"],
                        "role": b["role"],
                        "height_m": b["height_m"],
                        "solar_time": t_label,
                        "solar_altitude_deg": round(alt_deg, 2),
                        "solar_azimuth_deg": round(az_deg, 2),
                        "shadow_length_m": round(sh_len, 2),
                    },
                })

    # Per-building sunlight summary & spacing ratio L/H
    sunlight_rows: list[dict[str, Any]] = []
    passed_count = 0
    blocked_count = 0
    min_sun_hours: float | None = None

    for i, b in enumerate(all_bldgs):
        if not b["is_residential"]:
            continue
        pt_hours = [round(c * dt_h, 4) for c in unobstructed_steps[i]]
        sun_h = round(min(pt_hours), 2) if pt_hours else 0.0
        avg_h = round(sum(pt_hours) / len(pt_hours), 2) if pt_hours else 0.0
        max_h = round(max(pt_hours), 2) if pt_hours else 0.0

        # Identify dominant southern blocker (most shadow hits, fallback to closest building directly south)
        hits = blocker_hits[i]
        dom_idx: int | None = None
        if hits:
            dom_idx = max(hits.items(), key=lambda kv: kv[1])[0]
        else:
            b_cy = float(b["proj_geom"].centroid.y)
            b_minx, _, b_maxx, _ = b["proj_geom"].bounds
            best_d = math.inf
            for oi, ob in enumerate(all_bldgs):
                if oi == i:
                    continue
                if float(ob["proj_geom"].centroid.y) < b_cy - 1.0:
                    ominx, _, omaxx, _ = ob["proj_geom"].bounds
                    if omaxx >= b_minx - 10.0 and ominx <= b_maxx + 10.0:
                        d = float(b["proj_geom"].distance(ob["proj_geom"]))
                        if d < best_d:
                            best_d = d
                            dom_idx = oi

        spacing_ratio: float | None = None
        dom_id: str | None = None
        if dom_idx is not None:
            dom_b = all_bldgs[dom_idx]
            dom_id = dom_b["building_id"]
            dist_l = float(b["proj_geom"].distance(dom_b["proj_geom"]))
            if dom_b["height_m"] > 0.0:
                spacing_ratio = round(dist_l / dom_b["height_m"], 3)

        b_status = "ok" if sun_h + 1e-6 >= req_h else "blocked"
        if b_status == "ok":
            passed_count += 1
        else:
            blocked_count += 1
        if min_sun_hours is None or sun_h < min_sun_hours:
            min_sun_hours = sun_h

        sunlight_rows.append({
            "building_id": b["building_id"],
            "name": b["name"],
            "role": b["role"],
            "height_m": b["height_m"],
            "is_residential": True,
            "sunshine_hours": sun_h,
            "avg_sunshine_hours": avg_h,
            "max_sunshine_hours": max_h,
            "sample_point_count": len(pt_hours),
            "required_hours": req_h,
            "spacing_ratio": spacing_ratio,
            "dominant_blocker_id": dom_id,
            "status": b_status,
        })

    if not sunlight_rows:
        sunlight_status = "insufficient_data"
    elif blocked_count > 0:
        sunlight_status = "blocked"
    else:
        sunlight_status = "ok"

    # ------------------------------------------------------------------
    # 2. GB 50016-2014(2018) Pairwise Fire Separation (STRtree indexed)
    # ------------------------------------------------------------------
    fire_violations: list[dict[str, Any]] = []
    conflict_features: list[dict[str, Any]] = []
    n_all = len(all_bldgs)
    if include_context_pairs:
        checked_pairs = n_all * (n_all - 1) // 2
    else:
        n_prop = sum(1 for b in all_bldgs if b["role"] != "context")
        n_ctx = n_all - n_prop
        checked_pairs = n_prop * (n_prop - 1) // 2 + n_prop * n_ctx

    if n_all >= 2:
        proj_geoms = [b["proj_geom"] for b in all_bldgs]
        bldg_tree = STRtree(proj_geoms)
        # Max GB 50016 separation threshold is 13.0m -> only pairs within 13.1m can ever violate
        near_pairs = bldg_tree.query(proj_geoms, predicate="dwithin", distance=13.1)
        candidate_pairs = sorted({
            (min(a_i, b_i), max(a_i, b_i))
            for a_i, b_i in zip(near_pairs[0].tolist(), near_pairs[1].tolist())
            if a_i != b_i
        })
        for i, j in candidate_pairs:
            ba, bb = all_bldgs[i], all_bldgs[j]
            if not include_context_pairs and ba["role"] == "context" and bb["role"] == "context":
                continue
            req_sep, tier = _fire_separation_requirement(ba["height_m"], bb["height_m"])
            dist_m = float(ba["proj_geom"].distance(bb["proj_geom"]))
            if dist_m + 1e-6 < req_sep:
                deficit_m = round(req_sep - dist_m, 3)
                p_a, p_b = nearest_points(ba["proj_geom"], bb["proj_geom"])
                if p_a.distance(p_b) < 1e-4:
                    c_a, c_b = ba["proj_geom"].centroid, bb["proj_geom"].centroid
                    seg = LineString([(c_a.x, c_a.y), (c_b.x, c_b.y)])
                else:
                    seg = LineString([(p_a.x, p_a.y), (p_b.x, p_b.y)])
                seg_gj = safe_geojson_output(plane, seg)
                v_row = {
                    "building_a": ba["building_id"],
                    "building_b": bb["building_id"],
                    "height_a_m": ba["height_m"],
                    "height_b_m": bb["height_m"],
                    "actual_clearance_m": round(dist_m, 3),
                    "required_clearance_m": req_sep,
                    "deficit_m": deficit_m,
                    "rule_tier": tier,
                    "standard": "GB 50016-2014(2018)",
                }
                fire_violations.append(v_row)
                if seg_gj is not None:
                    conflict_features.append({
                        "type": "Feature",
                        "geometry": seg_gj,
                        "properties": {
                            "layer": "fire_conflict",
                            **v_row,
                        },
                    })

    if checked_pairs == 0:
        fire_sep_status = "ok" if len(all_bldgs) == 1 else "insufficient_data"
    elif fire_violations:
        fire_sep_status = "blocked"
    else:
        fire_sep_status = "ok"

    # ------------------------------------------------------------------
    # 3. Fire Lane Clearance (>= 4.0m) & Turning Pad (12m / 15m)
    # ------------------------------------------------------------------
    prop_for_lane = proposed if proposed else all_bldgs
    has_high_rise = any(b["height_m"] > HIGH_RISE_THRESHOLD_M for b in prop_for_lane)
    turning_pad_req = 15.0 if has_high_rise else 12.0
    min_perim_clearance: float | None = None
    turning_pad_ok: bool | None = None
    fire_lane_reason = "NO_PARCEL_BOUNDARY_OR_LANE"

    if parcel_proj is not None:
        prop_union = unary_union([b["proj_geom"] for b in prop_for_lane])
        clearances = [
            float(b["proj_geom"].distance(parcel_proj.boundary)) if parcel_proj.covers(b["proj_geom"]) else 0.0
            for b in prop_for_lane
        ]
        min_perim_clearance = round(min(clearances), 3) if clearances else None
        open_space = parcel_proj.difference(prop_union)
        eroded = open_space.buffer(-(turning_pad_req / 2.0 - 0.05))
        turning_pad_ok = bool(not eroded.is_empty and eroded.area > 0.01)

        if min_perim_clearance is not None and min_perim_clearance + 1e-6 < FIRE_LANE_MIN_WIDTH_M:
            fire_lane_status = "blocked"
            fire_lane_reason = "FIRE_LANE_WIDTH_BELOW_4M"
        elif not turning_pad_ok:
            fire_lane_status = "blocked"
            fire_lane_reason = "TURNING_PAD_INSUFFICIENT"
        else:
            fire_lane_status = "ok"
            fire_lane_reason = "OK"
    elif _num(fire_lane_width_m):
        min_perim_clearance = round(float(fire_lane_width_m), 3)
        if min_perim_clearance + 1e-6 < FIRE_LANE_MIN_WIDTH_M:
            fire_lane_status = "blocked"
            fire_lane_reason = "FIRE_LANE_WIDTH_BELOW_4M"
        else:
            fire_lane_status = "ok"
            fire_lane_reason = "OK"
    else:
        fire_lane_status = "insufficient_data"

    # Overall status aggregation
    blocked_reasons: list[str] = []
    if sunlight_status == "blocked":
        blocked_reasons.append("SUNLIGHT_VIOLATION")
    if fire_sep_status == "blocked":
        blocked_reasons.append("FIRE_SEPARATION_VIOLATION")
    if fire_lane_status == "blocked":
        blocked_reasons.append(fire_lane_reason)

    if blocked_reasons:
        overall_status = "blocked"
        reason_code = blocked_reasons[0] if len(blocked_reasons) == 1 else "SUNLIGHT_AND_FIRE_VIOLATION"
    elif sunlight_status == "ok" or fire_sep_status == "ok" or fire_lane_status == "ok":
        overall_status = "ok"
        reason_code = "OK"
    else:
        overall_status = "insufficient_data"
        reason_code = "INSUFFICIENT_DATA"

    # Build combined overlay GeoJSON (noon shadows + fire conflict lines + building status outlines)
    overlay_features: list[dict[str, Any]] = []
    sun_by_id = {r["building_id"]: r for r in sunlight_rows}
    for b in all_bldgs:
        sr = sun_by_id.get(b["building_id"])
        gj = safe_geojson_output(plane, b["proj_geom"])
        if gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "building_footprint",
                    "building_id": b["building_id"],
                    "name": b["name"],
                    "height_m": b["height_m"],
                    "role": b["role"],
                    "sunshine_hours": sr["sunshine_hours"] if sr else None,
                    "status": sr["status"] if sr else "context",
                },
            })
    overlay_features.extend(shadow_features)
    overlay_features.extend(conflict_features)

    return {
        "operator_rev": SUNLIGHT_FIRE_REV,
        "analysis_crs": plane.dst.to_string(),
        "status": overall_status,
        "reason_code": reason_code,
        "site_latitude_deg": round(site_lat_deg, 5),
        "standard_day": day_key,
        "standard_day_label": day_cfg["label"],
        "solar_declination_deg": decl_deg,
        "effective_window": f"{_format_solar_time(start_h)}-{_format_solar_time(end_h)}",
        "step_minutes": step_min,
        "effective_steps": effective_step_count,
        "required_hours": req_h,
        "noon_solar_altitude_deg": round(noon_alt_deg, 3),
        "noon_solar_azimuth_deg": round(noon_az_deg, 2),
        "noon_shadow_factor": noon_shadow_factor,
        "sunlight": {
            "status": sunlight_status,
            "passed_count": passed_count,
            "blocked_count": blocked_count,
            "min_sunshine_hours": min_sun_hours,
            "buildings": sunlight_rows,
            "shadow_geojson": {"type": "FeatureCollection", "features": shadow_features},
        },
        "fire_separation": {
            "status": fire_sep_status,
            "checked_pairs": checked_pairs,
            "violation_count": len(fire_violations),
            "violations": fire_violations,
            "conflict_geojson": {"type": "FeatureCollection", "features": conflict_features},
        },
        "fire_lane": {
            "status": fire_lane_status,
            "reason_code": fire_lane_reason,
            "min_perimeter_clearance_m": min_perim_clearance,
            "required_width_m": FIRE_LANE_MIN_WIDTH_M,
            "turning_pad_required_m": turning_pad_req,
            "turning_pad_ok": turning_pad_ok,
        },
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }
