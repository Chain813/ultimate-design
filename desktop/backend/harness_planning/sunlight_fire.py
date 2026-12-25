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

SUNLIGHT_FIRE_REV = "l6a-sunlight-fire.v2"

VALID_SENSITIVITIES = frozenset({"residential", "special_sensitive", "commercial_exempt"})
VALID_UNTAGGED_POLICIES = frozenset({"conservative_residential", "require_verified_use"})

# Global solar declination (degrees) and effective true solar time window (hours)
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
    "winter_solstice_north": {
        "label": "北半球冬至日 (12月21日)",
        "declination_deg": -23.44,
        "window_start_h": 9.0,
        "window_end_h": 15.0,
        "default_required_hours": 1.0,
        "representative_times": [9.5, 12.0, 14.5],
    },
    "winter_solstice_south": {
        "label": "南半球冬至日 (6月21日)",
        "declination_deg": 23.44,
        "window_start_h": 9.0,
        "window_end_h": 15.0,
        "default_required_hours": 2.0,
        "representative_times": [9.5, 12.0, 14.5],
    },
    "equinox": {
        "label": "春/秋分日 (3月21日/9月23日)",
        "declination_deg": 0.0,
        "window_start_h": 8.0,
        "window_end_h": 16.0,
        "default_required_hours": 2.0,
        "representative_times": [9.0, 12.0, 15.0],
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


def _resolve_hemisphere(lat_deg: float) -> str:
    """Classify site latitude into `'equatorial'` (|lat|<=10), `'southern'` (<-10), or `'northern'` (>10)."""
    lat = float(lat_deg)
    if abs(lat) <= 10.0:
        return "equatorial"
    if lat < -10.0:
        return "southern"
    return "northern"


def _sample_equatorward_facade_points(
    geom: Polygon | MultiPolygon,
    *,
    lat_deg: float = 35.0,
) -> list[Point]:
    """Extract sampling points along equator-facing facades, nudged 0.05m outward.

    Northern/Equatorial (`lat_deg >= 0.0`): South-facing (`ny < -0.25`, fallback `miny - 0.05`).
    Southern (`lat_deg < 0.0`): North-facing (`ny > 0.25`, fallback `maxy + 0.05`).
    """
    polys = [geom] if isinstance(geom, Polygon) else list(geom.geoms)
    is_south_hem = float(lat_deg) < 0.0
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
            if (ny > 0.25) if is_south_hem else (ny < -0.25):
                n_pts = max(3, min(11, int(math.ceil(seg_len / 5.0)) + 1))
                for k in range(n_pts):
                    frac = (k + 0.5) / n_pts
                    px = x0 + frac * ex + 0.05 * nx
                    py = y0 + frac * ey + 0.05 * ny
                    samples.append(Point(px, py))
    if not samples:
        minx, miny, maxx, maxy = geom.bounds
        if is_south_hem:
            samples.append(Point((minx + maxx) / 2.0, maxy + 0.05))
        else:
            samples.append(Point((minx + maxx) / 2.0, miny - 0.05))
    return samples


def _sample_south_facade_points(geom: Polygon | MultiPolygon) -> list[Point]:
    """Backward-compatible wrapper sampling South-facing facade points (Northern Hemisphere)."""
    return _sample_equatorward_facade_points(geom, lat_deg=35.0)


def _sample_west_facade_points(geom: Polygon | MultiPolygon) -> list[Point]:
    """Extract sampling points along West-facing facades (`nx < -0.25`), nudged 0.05m outward."""
    polys = [geom] if isinstance(geom, Polygon) else list(geom.geoms)
    samples: list[Point] = []
    for raw_poly in polys:
        poly = orient(raw_poly, sign=1.0)
        coords = list(poly.exterior.coords)
        for i in range(len(coords) - 1):
            x0, y0 = coords[i][0], coords[i][1]
            x1, y1 = coords[i + 1][0], coords[i + 1][1]
            ex, ey = x1 - x0, y1 - y0
            seg_len = math.hypot(ex, ey)
            if seg_len < 0.5:
                continue
            nx, ny = ey / seg_len, -ex / seg_len
            if nx < -0.25:
                n_pts = max(3, min(11, int(math.ceil(seg_len / 5.0)) + 1))
                for k in range(n_pts):
                    frac = (k + 0.5) / n_pts
                    px = x0 + frac * ex + 0.05 * nx
                    py = y0 + frac * ey + 0.05 * ny
                    samples.append(Point(px, py))
    if not samples:
        minx, miny, _, maxy = geom.bounds
        samples.append(Point(minx - 0.05, (miny + maxy) / 2.0))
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

        sens_raw = item.get("sensitivity", props.get("sensitivity"))
        is_res_raw = item.get("is_residential", props.get("is_residential"))
        sens_norm = str(sens_raw).strip().lower() if sens_raw is not None else ""
        if sens_norm in VALID_SENSITIVITIES:
            sensitivity = sens_norm
        elif is_res_raw is False:
            sensitivity = "commercial_exempt"
        else:
            sensitivity = "residential"
        is_residential = sensitivity != "commercial_exempt"
        use_verified = bool(item.get("use_verified", props.get("use_verified", role == "proposed")))

        podium_h_raw = _opt_float(item.get("podium_height_m", props.get("podium_height_m")))
        podium_height_m = round(float(podium_h_raw), 3) if (podium_h_raw is not None and podium_h_raw > 0.0) else None
        tower_geom_raw = item.get("tower_geometry", props.get("tower_geometry"))
        tower_wgs_geom = None
        if tower_geom_raw is not None:
            try:
                t_geoms = extract_geometries(tower_geom_raw, allowed_kinds=("Polygon", "MultiPolygon"))
                if t_geoms:
                    tower_wgs_geom = t_geoms[0]
            except _GEOM_ERRORS:
                tower_wgs_geom = None

        parsed.append({
            "building_id": bid,
            "name": name,
            "role": role,
            "sensitivity": sensitivity,
            "is_residential": is_residential,
            "use_verified": use_verified,
            "height_m": round(float(height_m), 3),
            "podium_height_m": podium_height_m,
            "floors": int(round(floors)) if floors is not None and floors > 0 else max(1, int(round(height_m / 3.0))),
            "wgs_geom": geom,
            "tower_wgs_geom": tower_wgs_geom,
        })
    return parsed


def _evaluate_sunshine_window(
    *,
    caster_entries: list[tuple[int, list[tuple[Any, float]]]],
    target_indices: list[int],
    sample_points_by_idx: dict[int, list[Point]],
    site_lat_deg: float,
    decl_deg: float,
    start_h: float,
    end_h: float,
    step_min: int,
    sill_h: float,
) -> tuple[dict[int, list[int]], dict[int, dict[int, int]], int, float]:
    """Run vectorized STRtree directional shadow sweep across `[start_h, end_h]`."""
    dt_h = step_min / 60.0
    n_steps = max(1, int(round((end_h - start_h) / dt_h)))
    unobstructed_steps: dict[int, list[int]] = {
        ti: [0] * len(sample_points_by_idx[ti]) for ti in target_indices
    }
    blocker_hits: dict[int, dict[int, int]] = {ti: {} for ti in target_indices}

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
        shadows_at_step: list[Any] = []
        shadow_owners: list[int] = []
        for owner_idx, parts in caster_entries:
            for part_geom, part_h in parts:
                shadows_at_step.append(
                    cast_shadow_polygon(part_geom, max(0.0, part_h - sill_h), alt_deg, az_deg)
                )
                shadow_owners.append(owner_idx)
        blocked_by_pt: dict[int, int] = {}
        if shadows_at_step:
            shadow_tree = STRtree(shadows_at_step)
            pairs = shadow_tree.query(flat_pts, predicate="covered_by")
            for pt_idx_raw, sh_idx_raw in zip(pairs[0].tolist(), pairs[1].tolist()):
                if pt_idx_raw in blocked_by_pt:
                    continue
                ti_hit = flat_meta[pt_idx_raw][0]
                owner_idx = shadow_owners[sh_idx_raw]
                if owner_idx == ti_hit:
                    continue
                blocked_by_pt[pt_idx_raw] = owner_idx
        for pt_idx, (ti, pi) in enumerate(flat_meta):
            blocker = blocked_by_pt.get(pt_idx)
            if blocker is None:
                unobstructed_steps[ti][pi] += 1
            else:
                blocker_hits[ti][blocker] = blocker_hits[ti].get(blocker, 0) + 1

    return unobstructed_steps, blocker_hits, effective_step_count, dt_h


def _make_oriented_pad(
    mid_x: float,
    mid_y: float,
    tx: float,
    ty: float,
    nx: float,
    ny: float,
    *,
    length_m: float,
    width_m: float,
    standoff_m: float,
    tangent_offset_m: float = 0.0,
) -> Polygon:
    cx = mid_x + tangent_offset_m * tx
    cy = mid_y + tangent_offset_m * ty
    half_l = length_m * 0.5
    q0 = (cx - half_l * tx + standoff_m * nx, cy - half_l * ty + standoff_m * ny)
    q1 = (cx + half_l * tx + standoff_m * nx, cy + half_l * ty + standoff_m * ny)
    q2 = (cx + half_l * tx + (standoff_m + width_m) * nx, cy + half_l * ty + (standoff_m + width_m) * ny)
    q3 = (cx - half_l * tx + (standoff_m + width_m) * nx, cy - half_l * ty + (standoff_m + width_m) * ny)
    return Polygon([q0, q1, q2, q3, q0])


def _evaluate_fire_rescue_pads(
    *,
    proposed: list[dict[str, Any]],
    all_bldgs: list[dict[str, Any]],
    parcel_proj: Any | None,
    plane: Any,
    check_enabled: bool,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """GB 50016 §7.2 High-Rise Fire Rescue Staging Pad (15m/20m x 10m, 5-10m standoff, podium <= 4m)."""
    highrises = [b for b in proposed if b["height_m"] > HIGH_RISE_THRESHOLD_M]
    if not highrises:
        return (
            {
                "status": "ok",
                "applicable_highrise_count": 0,
                "passed_count": 0,
                "blocked_count": 0,
                "buildings": [],
                "pad_geojson": {"type": "FeatureCollection", "features": []},
            },
            [],
        )
    if not check_enabled:
        return (
            {
                "status": "insufficient_data",
                "applicable_highrise_count": len(highrises),
                "passed_count": 0,
                "blocked_count": 0,
                "buildings": [],
                "pad_geojson": {"type": "FeatureCollection", "features": []},
            },
            [],
        )

    all_parts_union = unary_union([pg for b in all_bldgs for pg, _ in b["parts_proj"]])
    parcel_cov = parcel_proj.buffer(0.05) if parcel_proj is not None else None

    pad_rows: list[dict[str, Any]] = []
    pad_features: list[dict[str, Any]] = []
    passed_count = 0
    blocked_count = 0
    insufficient_count = 0

    for b in highrises:
        req_len = 20.0 if b["height_m"] > 50.0 else 15.0
        req_w = 10.0
        tower_geom = b["tower_proj_geom"] if b["tower_proj_geom"] is not None else b["proj_geom"]
        podium_geom = b["proj_geom"]
        pod_polys = [podium_geom] if isinstance(podium_geom, Polygon) else list(podium_geom.geoms)
        pod_pts = [(float(c[0]), float(c[1])) for p in pod_polys for c in p.exterior.coords]

        mrr = tower_geom.minimum_rotated_rectangle
        long_edges: list[tuple[tuple[float, float], tuple[float, float]]] = []
        if isinstance(mrr, Polygon):
            mrr_ccw = orient(mrr, sign=1.0)
            mrr_coords = [(float(c[0]), float(c[1])) for c in list(mrr_ccw.exterior.coords)[:-1]]
            if len(mrr_coords) == 4:
                edges = [(mrr_coords[i], mrr_coords[(i + 1) % 4]) for i in range(4)]
                len0 = math.hypot(mrr_coords[1][0] - mrr_coords[0][0], mrr_coords[1][1] - mrr_coords[0][1])
                len1 = math.hypot(mrr_coords[2][0] - mrr_coords[1][0], mrr_coords[2][1] - mrr_coords[1][1])
                if abs(len0 - len1) < 1e-2:
                    long_edges = edges
                elif len0 > len1:
                    long_edges = [edges[0], edges[2]]
                else:
                    long_edges = [edges[1], edges[3]]

        valid_hit: tuple[Polygon, float, float] | None = None
        fallback_hit: tuple[Polygon, float, float] | None = None
        any_edge_protrusion_ok = False
        min_protrusion = math.inf

        for p0, p1 in long_edges:
            ex, ey = p1[0] - p0[0], p1[1] - p0[1]
            edge_len = math.hypot(ex, ey)
            if edge_len < 1e-4:
                continue
            tx, ty = ex / edge_len, ey / edge_len
            nx, ny = ty, -tx
            mid_x, mid_y = (p0[0] + p1[0]) * 0.5, (p0[1] + p1[1]) * 0.5
            protrusion = max(0.0, max((vx - p0[0]) * nx + (vy - p0[1]) * ny for vx, vy in pod_pts))
            if protrusion < min_protrusion:
                min_protrusion = protrusion

            if protrusion > 4.0 + 1e-3:
                if fallback_hit is None:
                    d_ref = min(10.0, max(5.0, protrusion + 0.1))
                    fallback_hit = (
                        _make_oriented_pad(mid_x, mid_y, tx, ty, nx, ny, length_m=req_len, width_m=req_w, standoff_m=d_ref),
                        d_ref,
                        protrusion,
                    )
                continue

            any_edge_protrusion_ok = True
            if parcel_cov is None:
                continue

            min_d = max(5.0, protrusion + 0.1)
            standoffs: list[float] = []
            for raw_d in (5.0, 6.5, 8.0, 9.5, 10.0):
                d_val = max(min_d, min(10.0, raw_d))
                if d_val <= 10.0 + 1e-6 and all(abs(d_val - prev) > 1e-4 for prev in standoffs):
                    standoffs.append(d_val)

            s_offsets = [0.0]
            if edge_len > req_len + 0.5:
                shift = (edge_len - req_len) * 0.5
                s_offsets.extend([-shift, shift])

            for d_val in standoffs:
                for s_off in s_offsets:
                    cand = _make_oriented_pad(
                        mid_x,
                        mid_y,
                        tx,
                        ty,
                        nx,
                        ny,
                        length_m=req_len,
                        width_m=req_w,
                        standoff_m=d_val,
                        tangent_offset_m=s_off,
                    )
                    if fallback_hit is None:
                        fallback_hit = (cand, d_val, protrusion)
                    if all_parts_union.intersection(cand).area <= 1e-3 and parcel_cov.covers(cand):
                        valid_hit = (cand, d_val, protrusion)
                        break
                if valid_hit is not None:
                    break
            if valid_hit is not None:
                break

        best_protrusion = round(min_protrusion, 3) if math.isfinite(min_protrusion) else 0.0
        if valid_hit is not None:
            pad_poly, chosen_d, chosen_prot = valid_hit
            b_status = "ok"
            b_reason = "OK"
            passed_count += 1
        elif not any_edge_protrusion_ok and long_edges:
            pad_poly, chosen_d, chosen_prot = fallback_hit if fallback_hit is not None else (None, None, best_protrusion)
            b_status = "blocked"
            b_reason = "PODIUM_PROTRUSION_EXCEEDS_4M"
            blocked_count += 1
        elif parcel_cov is None:
            pad_poly, chosen_d, chosen_prot = None, None, best_protrusion
            b_status = "insufficient_data"
            b_reason = "NO_PARCEL_BOUNDARY"
            insufficient_count += 1
        else:
            pad_poly, chosen_d, chosen_prot = fallback_hit if fallback_hit is not None else (None, None, best_protrusion)
            b_status = "blocked"
            b_reason = "NO_VALID_RESCUE_PAD_IN_PARCEL"
            blocked_count += 1

        row = {
            "building_id": b["building_id"],
            "name": b["name"],
            "height_m": b["height_m"],
            "required_length_m": req_len,
            "required_width_m": req_w,
            "standoff_m": round(chosen_d, 2) if chosen_d is not None else None,
            "podium_protrusion_m": round(chosen_prot, 3),
            "status": b_status,
            "reason_code": b_reason,
            "standard": "GB 50016-2014(2018) §7.2",
        }
        pad_rows.append(row)
        if pad_poly is not None:
            gj = safe_geojson_output(plane, pad_poly)
            if gj is not None:
                pad_features.append({
                    "type": "Feature",
                    "geometry": gj,
                    "properties": {
                        "layer": "fire_rescue_pad",
                        **row,
                    },
                })

    if blocked_count > 0:
        pad_status = "blocked"
    elif insufficient_count > 0:
        pad_status = "insufficient_data"
    else:
        pad_status = "ok"

    return (
        {
            "status": pad_status,
            "applicable_highrise_count": len(highrises),
            "passed_count": passed_count,
            "blocked_count": blocked_count,
            "buildings": pad_rows,
            "pad_geojson": {"type": "FeatureCollection", "features": pad_features},
        },
        pad_features,
    )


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
    untagged_context_policy: str = "conservative_residential",
    is_old_city_renewal: bool = False,
    check_offsite_impact: bool = True,
    check_fire_rescue_pad: bool = True,
    context_sensitivity_overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run deterministic global sunlight/daylight, off-site non-worsening, & GB 50016 fire analysis."""
    policy = str(untagged_context_policy or "conservative_residential").strip().lower()
    if policy not in VALID_UNTAGGED_POLICIES:
        raise ValueError(
            f"Unsupported untagged_context_policy: {untagged_context_policy!r} "
            f"(expected one of {sorted(VALID_UNTAGGED_POLICIES)})"
        )

    # Resolve standard day & required hours (explicit args override climate-zone defaults)
    explicit_required_hours = required_hours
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
        raise ValueError(
            f"Unsupported standard_day: {standard_day!r} (expected one of {sorted(STANDARD_DAYS)})"
        )

    day_cfg = STANDARD_DAYS[day_key]
    base_req_h = (
        float(required_hours)
        if _num(required_hours) and float(required_hours) >= 0.0
        else float(day_cfg["default_required_hours"])
    )
    old_city_relaxation_applied = False
    if bool(is_old_city_renewal) and day_key == "dahan" and explicit_required_hours is None:
        req_h = 1.0
        old_city_relaxation_applied = True
    else:
        req_h = base_req_h
    step_min = max(5, min(60, int(step_minutes)))
    sill_h = max(0.0, min(3.0, float(sill_height_m or 0.0)))

    parsed_primary = _parse_building_records(buildings, default_role="proposed")
    parsed_context = _parse_building_records(context_buildings or [], default_role="context")
    proposed = [b for b in parsed_primary if b["role"] == "proposed"] + [
        b for b in parsed_context if b["role"] == "proposed"
    ]
    context = [b for b in parsed_primary if b["role"] == "context"] + [
        b for b in parsed_context if b["role"] == "context"
    ]

    # Overlay explicit user-verified sensitivity overrides onto context buildings
    if isinstance(context_sensitivity_overrides, dict) and context_sensitivity_overrides:
        for b in context:
            ov = context_sensitivity_overrides.get(b["building_id"])
            if ov is None:
                continue
            if isinstance(ov, str):
                ov_sens = ov.strip().lower()
                ov_verified = True
            elif isinstance(ov, dict):
                ov_sens = str(ov.get("sensitivity") or b["sensitivity"]).strip().lower()
                ov_verified = bool(ov.get("use_verified", True))
            else:
                continue
            if ov_sens in VALID_SENSITIVITIES:
                b["sensitivity"] = ov_sens
                b["is_residential"] = ov_sens != "commercial_exempt"
                b["use_verified"] = ov_verified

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
            "hemisphere": None,
            "standard_day": day_key,
            "solar_declination_deg": day_cfg["declination_deg"],
            "effective_window": f"{_format_solar_time(day_cfg['window_start_h'])}-{_format_solar_time(day_cfg['window_end_h'])}",
            "required_hours": req_h,
            "old_city_relaxation_applied": old_city_relaxation_applied,
            "noon_solar_altitude_deg": None,
            "noon_shadow_factor": None,
            "sunlight": {
                "status": "insufficient_data",
                "passed_count": 0,
                "blocked_count": 0,
                "min_sunshine_hours": None,
                "west_facade_exposure_hours": None,
                "buildings": [],
                "shadow_geojson": {"type": "FeatureCollection", "features": []},
            },
            "offsite_sunlight": {
                "status": "insufficient_data",
                "policy": policy,
                "checked_count": 0,
                "impacted_count": 0,
                "blocked_count": 0,
                "unverified_impacted_building_ids": [],
                "buildings": [],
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
            "fire_rescue_pad": {
                "status": "insufficient_data",
                "applicable_highrise_count": 0,
                "passed_count": 0,
                "blocked_count": 0,
                "buildings": [],
                "pad_geojson": {"type": "FeatureCollection", "features": []},
            },
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    # Build unified metric CRS plane
    geom_pool = [b["wgs_geom"] for b in all_bldgs]
    for b in all_bldgs:
        if b["tower_wgs_geom"] is not None:
            geom_pool.append(b["tower_wgs_geom"])
    if parcel_wgs is not None:
        geom_pool.append(parcel_wgs)
    plane = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=analysis_crs)

    for b in all_bldgs:
        b["proj_geom"] = plane.project(b["wgs_geom"])
        b["tower_proj_geom"] = plane.project(b["tower_wgs_geom"]) if b["tower_wgs_geom"] is not None else None
        b["centroid_wgs"] = b["wgs_geom"].centroid
        if b["podium_height_m"] is not None and b["podium_height_m"] > 0.0 and b["tower_proj_geom"] is not None:
            b["parts_proj"] = [
                (b["proj_geom"], b["podium_height_m"]),
                (b["tower_proj_geom"], b["height_m"]),
            ]
            b["part_labels"] = ["podium", "tower"]
        else:
            b["parts_proj"] = [(b["proj_geom"], b["height_m"])]
            b["part_labels"] = ["body"]

    parcel_proj = plane.project(parcel_wgs) if parcel_wgs is not None else None

    # Site latitude & hemisphere from centroids of proposed buildings (or all buildings if proposed empty)
    lat_source = proposed if proposed else all_bldgs
    site_lat_deg = sum(float(b["centroid_wgs"].y) for b in lat_source) / len(lat_source)
    hemisphere = _resolve_hemisphere(site_lat_deg)
    decl_deg = float(day_cfg["declination_deg"])

    # Noon astronomical diagnostics (exact spherical trig solar altitude & shadow length ratio 1/tan(alpha))
    noon_alt_deg, noon_az_deg = solar_position(site_lat_deg, decl_deg, 12.0)
    noon_shadow_factor = round(1.0 / math.tan(math.radians(noon_alt_deg)), 4) if noon_alt_deg > 0.5 else None

    # ------------------------------------------------------------------
    # 1. Multi-Step Solar Shadow Integration (Hemisphere-Adaptive & Podium-Tower Parts)
    # ------------------------------------------------------------------
    start_h = float(day_cfg["window_start_h"])
    end_h = float(day_cfg["window_end_h"])
    ss_day_key = "dongzhi" if site_lat_deg >= 0.0 else "winter_solstice_south"

    # On-site sunlight focuses on proposed habitable buildings (or all residential if no proposed)
    if proposed:
        target_indices = [i for i, b in enumerate(all_bldgs) if b["role"] == "proposed" and b["is_residential"]]
    else:
        target_indices = [i for i, b in enumerate(all_bldgs) if b["is_residential"]]

    sample_points_by_idx: dict[int, list[Point]] = {
        i: _sample_equatorward_facade_points(all_bldgs[i]["proj_geom"], lat_deg=site_lat_deg)
        for i in target_indices
    }
    all_casters = [(i, b["parts_proj"]) for i, b in enumerate(all_bldgs)]

    # Group on-site targets by statutory evaluation day (`special_sensitive` -> winter solstice >= 3.0h, never relaxed)
    onsite_by_eval_day: dict[str, list[int]] = {}
    onsite_req_by_idx: dict[int, float] = {}
    onsite_day_by_idx: dict[int, str] = {}
    for ti in target_indices:
        if all_bldgs[ti]["sensitivity"] == "special_sensitive":
            ek = ss_day_key
            t_req = max(3.0, base_req_h)
        else:
            ek = day_key
            t_req = req_h
        onsite_by_eval_day.setdefault(ek, []).append(ti)
        onsite_req_by_idx[ti] = t_req
        onsite_day_by_idx[ti] = ek

    unobstructed_steps: dict[int, list[int]] = {}
    blocker_hits: dict[int, dict[int, int]] = {}
    dt_h = step_min / 60.0
    effective_step_count: int | None = None

    for ek, idxs in onsite_by_eval_day.items():
        ecfg = STANDARD_DAYS[ek]
        e_steps, e_hits, e_eff, e_dt = _evaluate_sunshine_window(
            caster_entries=all_casters,
            target_indices=idxs,
            sample_points_by_idx=sample_points_by_idx,
            site_lat_deg=site_lat_deg,
            decl_deg=float(ecfg["declination_deg"]),
            start_h=float(ecfg["window_start_h"]),
            end_h=float(ecfg["window_end_h"]),
            step_min=step_min,
            sill_h=sill_h,
        )
        unobstructed_steps.update(e_steps)
        blocker_hits.update(e_hits)
        dt_h = e_dt
        if ek == day_key:
            effective_step_count = e_eff

    if effective_step_count is None:
        n_req_steps = max(1, int(round((end_h - start_h) / dt_h)))
        effective_step_count = sum(
            1
            for k in range(n_req_steps)
            if solar_position(site_lat_deg, decl_deg, start_h + (k + 0.5) * dt_h)[0] > MIN_SOLAR_ALTITUDE_DEG
        )

    # Optional West-facade afternoon solar exposure (13:00-17:00, alpha > 5 deg) for low latitudes (|lat| <= 28)
    west_exposure_by_idx: dict[int, float | None] = {ti: None for ti in target_indices}
    if abs(site_lat_deg) <= 28.0 and target_indices:
        west_samples = {ti: _sample_west_facade_points(all_bldgs[ti]["proj_geom"]) for ti in target_indices}
        west_steps, _, _, west_dt = _evaluate_sunshine_window(
            caster_entries=all_casters,
            target_indices=target_indices,
            sample_points_by_idx=west_samples,
            site_lat_deg=site_lat_deg,
            decl_deg=decl_deg,
            start_h=13.0,
            end_h=17.0,
            step_min=step_min,
            sill_h=sill_h,
        )
        for ti in target_indices:
            w_hrs = [c * west_dt for c in west_steps[ti]]
            west_exposure_by_idx[ti] = round(sum(w_hrs) / len(w_hrs), 2) if w_hrs else 0.0

    # Representative shadow GeoJSON at key solar times (e.g. 09:00, 12:00, 15:00)
    shadow_features: list[dict[str, Any]] = []
    for rep_h in day_cfg["representative_times"]:
        alt_deg, az_deg = solar_position(site_lat_deg, decl_deg, rep_h)
        if alt_deg <= MIN_SOLAR_ALTITUDE_DEG:
            continue
        t_label = _format_solar_time(rep_h)
        for b in all_bldgs:
            _, _, sh_len = shadow_vector(b["height_m"], alt_deg, az_deg)
            if len(b["parts_proj"]) > 1:
                sh_poly = unary_union([
                    cast_shadow_polygon(pg, max(0.0, ph - sill_h), alt_deg, az_deg)
                    for pg, ph in b["parts_proj"]
                ])
            else:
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

    # Per-building on-site sunlight summary & spacing ratio L/H
    sunlight_rows: list[dict[str, Any]] = []
    passed_count = 0
    blocked_count = 0
    min_sun_hours: float | None = None
    west_vals: list[float] = []

    for i in target_indices:
        b = all_bldgs[i]
        pt_hours = [round(c * dt_h, 4) for c in unobstructed_steps[i]]
        sun_h = round(min(pt_hours), 2) if pt_hours else 0.0
        avg_h = round(sum(pt_hours) / len(pt_hours), 2) if pt_hours else 0.0
        max_h = round(max(pt_hours), 2) if pt_hours else 0.0

        # Identify dominant equatorward blocker (most shadow hits, fallback to closest equatorward building)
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
                ob_cy = float(ob["proj_geom"].centroid.y)
                is_eq = (ob_cy > b_cy + 1.0) if site_lat_deg < 0.0 else (ob_cy < b_cy - 1.0)
                if is_eq:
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

        target_req_h = onsite_req_by_idx[i]
        target_day_key = onsite_day_by_idx[i]
        b_status = "ok" if sun_h + 1e-6 >= target_req_h else "blocked"
        if b_status == "ok":
            passed_count += 1
        else:
            blocked_count += 1
        if min_sun_hours is None or sun_h < min_sun_hours:
            min_sun_hours = sun_h

        west_h = west_exposure_by_idx[i]
        if west_h is not None:
            west_vals.append(west_h)

        sunlight_rows.append({
            "building_id": b["building_id"],
            "name": b["name"],
            "role": b["role"],
            "sensitivity": b["sensitivity"],
            "height_m": b["height_m"],
            "is_residential": True,
            "standard_day_evaluated": target_day_key,
            "sunshine_hours": sun_h,
            "avg_sunshine_hours": avg_h,
            "max_sunshine_hours": max_h,
            "west_facade_exposure_hours": west_h,
            "sample_point_count": len(pt_hours),
            "required_hours": target_req_h,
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
    sunlight_west_max = round(max(west_vals), 2) if west_vals else None

    # ------------------------------------------------------------------
    # 1b. Two-Pass Off-Site Sunlight Non-Worsening (Baseline vs Post)
    # ------------------------------------------------------------------
    offsite_rows: list[dict[str, Any]] = []
    offsite_impacted_count = 0
    offsite_blocked_count = 0
    unverified_impacted_ids: list[str] = []

    if context and check_offsite_impact:
        non_exempt_ctx = [
            i for i, b in enumerate(all_bldgs)
            if b["role"] == "context" and b["sensitivity"] != "commercial_exempt"
        ]
        if non_exempt_ctx:
            ctx_samples = {
                i: _sample_equatorward_facade_points(all_bldgs[i]["proj_geom"], lat_deg=site_lat_deg)
                for i in non_exempt_ctx
            }
            ctx_casters = [(i, b["parts_proj"]) for i, b in enumerate(all_bldgs) if b["role"] == "context"]

            # Group non-exempt context buildings by their statutory evaluation standard day
            by_eval_day: dict[str, list[int]] = {}
            req_by_idx: dict[int, float] = {}
            day_by_idx: dict[int, str] = {}
            for ci in non_exempt_ctx:
                if all_bldgs[ci]["sensitivity"] == "special_sensitive":
                    ek = ss_day_key
                    t_req = max(3.0, base_req_h)
                else:
                    ek = day_key
                    t_req = req_h
                by_eval_day.setdefault(ek, []).append(ci)
                req_by_idx[ci] = t_req
                day_by_idx[ci] = ek

            base_hours_by_idx: dict[int, float] = {}
            post_hours_by_idx: dict[int, float] = {}
            for ek, idxs in by_eval_day.items():
                ecfg = STANDARD_DAYS[ek]
                e_decl = float(ecfg["declination_deg"])
                e_start = float(ecfg["window_start_h"])
                e_end = float(ecfg["window_end_h"])
                base_steps, _, _, e_dt = _evaluate_sunshine_window(
                    caster_entries=ctx_casters,
                    target_indices=idxs,
                    sample_points_by_idx=ctx_samples,
                    site_lat_deg=site_lat_deg,
                    decl_deg=e_decl,
                    start_h=e_start,
                    end_h=e_end,
                    step_min=step_min,
                    sill_h=sill_h,
                )
                post_steps, _, _, _ = _evaluate_sunshine_window(
                    caster_entries=all_casters,
                    target_indices=idxs,
                    sample_points_by_idx=ctx_samples,
                    site_lat_deg=site_lat_deg,
                    decl_deg=e_decl,
                    start_h=e_start,
                    end_h=e_end,
                    step_min=step_min,
                    sill_h=sill_h,
                )
                for ci in idxs:
                    b_pts = [c * e_dt for c in base_steps[ci]]
                    p_pts = [c * e_dt for c in post_steps[ci]]
                    base_hours_by_idx[ci] = round(min(b_pts), 2) if b_pts else 0.0
                    post_hours_by_idx[ci] = round(min(p_pts), 2) if p_pts else 0.0

            for ci in non_exempt_ctx:
                cb = all_bldgs[ci]
                base_h = base_hours_by_idx[ci]
                post_h = post_hours_by_idx[ci]
                delta_h = round(post_h - base_h, 2)
                target_req_h = req_by_idx[ci]
                if delta_h < -1e-6:
                    offsite_impacted_count += 1

                if policy == "require_verified_use" and not cb["use_verified"] and delta_h < -1e-6:
                    r_status = "insufficient_data"
                    v_type: str | None = "UNVERIFIED_IMPACTED_CONTEXT"
                    unverified_impacted_ids.append(cb["building_id"])
                elif base_h >= target_req_h - 1e-6 and post_h < target_req_h - 1e-6:
                    r_status = "blocked"
                    v_type = "NEWLY_SUBSTANDARD"
                    offsite_blocked_count += 1
                elif base_h < target_req_h - 1e-6 and post_h < base_h - 1e-6:
                    r_status = "blocked"
                    v_type = "WORSENED_EXISTING_SUBSTANDARD"
                    offsite_blocked_count += 1
                else:
                    r_status = "ok"
                    v_type = None

                offsite_rows.append({
                    "building_id": cb["building_id"],
                    "name": cb["name"],
                    "role": cb["role"],
                    "height_m": cb["height_m"],
                    "sensitivity": cb["sensitivity"],
                    "use_verified": cb["use_verified"],
                    "standard_day_evaluated": day_by_idx[ci],
                    "required_hours": target_req_h,
                    "baseline_hours": base_h,
                    "post_hours": post_h,
                    "delta_hours": delta_h,
                    "status": r_status,
                    "violation_type": v_type,
                })

    if offsite_blocked_count > 0:
        offsite_status = "blocked"
    elif unverified_impacted_ids:
        offsite_status = "insufficient_data"
    elif offsite_rows:
        offsite_status = "ok"
    else:
        offsite_status = "not_applicable"

    # ------------------------------------------------------------------
    # 2. GB 50016-2014(2018) Pairwise Fire Separation (Podium-Tower Differential, STRtree indexed)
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
        env_geoms = [
            unary_union([pg for pg, _ in b["parts_proj"]]) if len(b["parts_proj"]) > 1 else b["proj_geom"]
            for b in all_bldgs
        ]
        bldg_tree = STRtree(env_geoms)
        # Max GB 50016 separation threshold is 13.0m -> only pairs within 13.1m can ever violate
        near_pairs = bldg_tree.query(env_geoms, predicate="dwithin", distance=13.1)
        candidate_pairs = sorted({
            (min(a_i, b_i), max(a_i, b_i))
            for a_i, b_i in zip(near_pairs[0].tolist(), near_pairs[1].tolist())
            if a_i != b_i
        })
        for i, j in candidate_pairs:
            ba, bb = all_bldgs[i], all_bldgs[j]
            if not include_context_pairs and ba["role"] == "context" and bb["role"] == "context":
                continue
            worst_v: tuple[float, dict[str, Any], Any] | None = None
            for (ga, ha), la in zip(ba["parts_proj"], ba["part_labels"]):
                for (gb, hb), lb in zip(bb["parts_proj"], bb["part_labels"]):
                    req_sep, tier = _fire_separation_requirement(ha, hb)
                    dist_m = float(ga.distance(gb))
                    if dist_m + 1e-6 < req_sep:
                        deficit_m = round(req_sep - dist_m, 3)
                        if worst_v is None or deficit_m > worst_v[0]:
                            p_a, p_b = nearest_points(ga, gb)
                            if p_a.distance(p_b) < 1e-4:
                                c_a, c_b = ga.centroid, gb.centroid
                                seg = LineString([(c_a.x, c_a.y), (c_b.x, c_b.y)])
                            else:
                                seg = LineString([(p_a.x, p_a.y), (p_b.x, p_b.y)])
                            v_row = {
                                "building_a": ba["building_id"],
                                "building_b": bb["building_id"],
                                "part_a": la,
                                "part_b": lb,
                                "height_a_m": ha,
                                "height_b_m": hb,
                                "actual_clearance_m": round(dist_m, 3),
                                "required_clearance_m": req_sep,
                                "deficit_m": deficit_m,
                                "rule_tier": tier,
                                "standard": "GB 50016-2014(2018)",
                            }
                            worst_v = (deficit_m, v_row, seg)
            if worst_v is not None:
                _, v_row, seg = worst_v
                fire_violations.append(v_row)
                seg_gj = safe_geojson_output(plane, seg)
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

    # ------------------------------------------------------------------
    # 4. GB 50016 §7.2 High-Rise Fire Rescue Staging Pads
    # ------------------------------------------------------------------
    fire_rescue_pad, rescue_pad_features = _evaluate_fire_rescue_pads(
        proposed=proposed,
        all_bldgs=all_bldgs,
        parcel_proj=parcel_proj,
        plane=plane,
        check_enabled=bool(check_fire_rescue_pad),
    )

    # Overall status aggregation
    blocked_reasons: list[str] = []
    if sunlight_status == "blocked":
        blocked_reasons.append("SUNLIGHT_VIOLATION")
    if offsite_status == "blocked":
        blocked_reasons.append("OFFSITE_SUNLIGHT_WORSENED")
    if fire_sep_status == "blocked":
        blocked_reasons.append("FIRE_SEPARATION_VIOLATION")
    if fire_lane_status == "blocked":
        blocked_reasons.append(fire_lane_reason)
    if check_fire_rescue_pad and fire_rescue_pad["status"] == "blocked":
        blocked_reasons.append("FIRE_RESCUE_PAD_VIOLATION")

    if blocked_reasons:
        overall_status = "blocked"
        reason_code = blocked_reasons[0] if len(blocked_reasons) == 1 else "SUNLIGHT_AND_FIRE_VIOLATION"
    elif offsite_status == "insufficient_data":
        overall_status = "insufficient_data"
        reason_code = "UNVERIFIED_IMPACTED_CONTEXT"
    elif (
        sunlight_status == "ok"
        or offsite_status == "ok"
        or fire_sep_status == "ok"
        or fire_lane_status == "ok"
        or fire_rescue_pad["status"] == "ok"
    ):
        overall_status = "ok"
        reason_code = "OK"
    else:
        overall_status = "insufficient_data"
        reason_code = "INSUFFICIENT_DATA"

    # Build combined overlay GeoJSON (footprints + shadows + fire conflict lines + rescue pads)
    overlay_features: list[dict[str, Any]] = []
    sun_by_id = {r["building_id"]: r for r in sunlight_rows}
    off_by_id = {r["building_id"]: r for r in offsite_rows}
    for b in all_bldgs:
        sr = sun_by_id.get(b["building_id"])
        off_r = off_by_id.get(b["building_id"])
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
                    "sensitivity": b["sensitivity"],
                    "sunshine_hours": sr["sunshine_hours"] if sr else (off_r["post_hours"] if off_r else None),
                    "status": sr["status"] if sr else (off_r["status"] if off_r else "context"),
                },
            })
    overlay_features.extend(shadow_features)
    overlay_features.extend(conflict_features)
    overlay_features.extend(rescue_pad_features)

    return {
        "operator_rev": SUNLIGHT_FIRE_REV,
        "analysis_crs": plane.dst.to_string(),
        "status": overall_status,
        "reason_code": reason_code,
        "site_latitude_deg": round(site_lat_deg, 5),
        "hemisphere": hemisphere,
        "standard_day": day_key,
        "standard_day_label": day_cfg["label"],
        "solar_declination_deg": decl_deg,
        "effective_window": f"{_format_solar_time(start_h)}-{_format_solar_time(end_h)}",
        "step_minutes": step_min,
        "effective_steps": effective_step_count,
        "required_hours": req_h,
        "old_city_relaxation_applied": old_city_relaxation_applied,
        "noon_solar_altitude_deg": round(noon_alt_deg, 3),
        "noon_solar_azimuth_deg": round(noon_az_deg, 2),
        "noon_shadow_factor": noon_shadow_factor,
        "sunlight": {
            "status": sunlight_status,
            "passed_count": passed_count,
            "blocked_count": blocked_count,
            "min_sunshine_hours": min_sun_hours,
            "west_facade_exposure_hours": sunlight_west_max,
            "buildings": sunlight_rows,
            "shadow_geojson": {"type": "FeatureCollection", "features": shadow_features},
        },
        "offsite_sunlight": {
            "status": offsite_status,
            "policy": policy,
            "checked_count": len(offsite_rows),
            "impacted_count": offsite_impacted_count,
            "blocked_count": offsite_blocked_count,
            "unverified_impacted_building_ids": unverified_impacted_ids,
            "buildings": offsite_rows,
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
        "fire_rescue_pad": fire_rescue_pad,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }
