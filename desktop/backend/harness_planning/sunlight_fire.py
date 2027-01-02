"""Global Multi-Day Sunlight/Daylight, Off-Site Non-Worsening & GB 50016 Fire Safety Solver.

Solar Geometry & Daylight Compliance (GB 50180-2018 & International Benchmarks):
- Exact spherical trigonometry for solar altitude `alpha` and clockwise-from-North azimuth `gamma`
  in `[0, 360)` across 5 global standard days (`dahan` -20.1 deg, `dongzhi` / `winter_solstice_north`
  -23.44 deg, `winter_solstice_south` +23.44 deg, and `equinox` 0.0 deg).
- Hemisphere-adaptive equatorward facade sampling (South-facing for `lat >= 0`, North-facing for
  `lat < 0`), optional low-latitude West-facade afternoon solar exposure (`|lat| <= 28 deg`,
  `13:00-17:00`), and articulated podium + recessed tower shadow casting in projected metric CRS.
- Two-pass per-point off-site sunlight non-worsening audit (baseline context-only vs post
  context+proposed) with building sensitivity tiers (`residential`, `special_sensitive` winter
  solstice >= 3.0h never relaxed, `commercial_exempt`), `untagged_context_policy`, and
  `is_old_city_renewal` (`dahan` 1.0h residential relaxation).

Fire Separation, Fire Lane & High-Rise Rescue Pads (GB 50016-2014/2018):
- Podium-tower differential pairwise metric fire separation clearance:
  multi-story (<= 24m) to multi-story >= 6.0m; high-rise (> 24m) to multi-story >= 9.0m;
  high-rise to high-rise >= 13.0m.
- Perimeter fire lane clearance (>= 4.0m), turning pad (12m / 15m), and GB 50016 §7.2
  high-rise fire rescue staging pad (15m/20m x 10m, 5-10m standoff, podium protrusion <= 4.0m).
"""
from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np
import shapely
from shapely import STRtree, affinity
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, mapping
from shapely.geometry.polygon import orient
from shapely.ops import nearest_points, unary_union

from desktop.backend.harness_core.rust_spatial_kernel import rust_sunlight_25d_dual_sweep
from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _num,
    _opt_float,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS, _xy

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
    if az_deg >= 360.0:
        az_deg = 0.0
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


def _is_nearly_convex_polygon(poly: Polygon) -> bool:
    if poly.interiors:
        return False
    hull = poly.convex_hull
    return hull.area > 0.0 and poly.area >= 0.985 * hull.area


def _is_nearly_convex_geom(geom: Polygon | MultiPolygon) -> bool:
    if isinstance(geom, Polygon):
        return _is_nearly_convex_polygon(geom)
    if isinstance(geom, MultiPolygon):
        return all(_is_nearly_convex_polygon(p) for p in geom.geoms)
    return False


def _sweep_single_polygon(
    poly: Polygon,
    dx: float,
    dy: float,
    *,
    is_convex: bool | None = None,
) -> Polygon | MultiPolygon:
    """Exact swept shadow of a Polygon (convex or concave) translated by `(dx, dy)`."""
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return poly
    translated = affinity.translate(poly, xoff=dx, yoff=dy)
    # Fast exact path for convex footprints without holes: swept volume == convex hull of base + top
    convex = _is_nearly_convex_polygon(poly) if is_convex is None else is_convex
    if convex:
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


def cast_shadow_polygon(
    geom: Polygon | MultiPolygon,
    height_m: float,
    altitude_deg: float,
    azimuth_deg: float,
    *,
    is_convex: bool | None = None,
):
    """Cast the exact directional shadow polygon of a building footprint in metric CRS."""
    dx, dy, _ = shadow_vector(height_m, altitude_deg, azimuth_deg)
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return geom
    if isinstance(geom, Polygon):
        return _sweep_single_polygon(geom, dx, dy, is_convex=is_convex)
    if isinstance(geom, MultiPolygon):
        return unary_union([_sweep_single_polygon(p, dx, dy, is_convex=is_convex) for p in geom.geoms])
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


def _classify_offsite_point_pairs(
    base_pts: Sequence[float],
    post_pts: Sequence[float],
    *,
    required_hours: float,
    policy: str = "conservative_residential",
    use_verified: bool = True,
) -> tuple[float, float, float, bool, str, str | None]:
    """Classify per-point baseline vs post sunshine hours for a single off-site building.

    Evaluates every paired facade sample point `(b_p, p_p, delta_p = p_p - b_p)` so an already-shaded
    corner cannot mask a newly-substandard or worsened wing.

    Returns `(baseline_hours, post_hours, delta_hours, impacted, status, violation_type)`.
    """
    pairs = [(float(b_p), float(p_p), float(p_p) - float(b_p)) for b_p, p_p in zip(base_pts, post_pts)]
    if not pairs:
        return 0.0, 0.0, 0.0, False, "ok", None

    req = float(required_hours)
    newly_pts = [t for t in pairs if t[0] >= req - 1e-6 and t[1] < req - 1e-6]
    worsened_pts = [t for t in pairs if t[0] < req - 1e-6 and t[1] < t[0] - 1e-6]
    impacted_pts = [t for t in pairs if t[2] < -1e-6]
    any_impacted = bool(impacted_pts)

    # Governing point priority:
    # NEWLY_SUBSTANDARD -> WORSENED_EXISTING_SUBSTANDARD -> largest negative delta_p -> building minimum
    if newly_pts:
        gov_b, gov_p, gov_d = min(newly_pts, key=lambda t: (t[1], t[2]))
    elif worsened_pts:
        gov_b, gov_p, gov_d = min(worsened_pts, key=lambda t: (t[2], t[1]))
    elif impacted_pts:
        gov_b, gov_p, gov_d = min(impacted_pts, key=lambda t: (t[2], t[1]))
    else:
        gov_b, gov_p, gov_d = min(pairs, key=lambda t: (t[1], t[0]))

    if policy == "require_verified_use" and not use_verified and any_impacted:
        r_status = "insufficient_data"
        v_type: str | None = "UNVERIFIED_IMPACTED_CONTEXT"
    elif newly_pts:
        r_status = "blocked"
        v_type = "NEWLY_SUBSTANDARD"
    elif worsened_pts:
        r_status = "blocked"
        v_type = "WORSENED_EXISTING_SUBSTANDARD"
    else:
        r_status = "ok"
        v_type = None

    return round(gov_b, 2), round(gov_p, 2), round(gov_d, 2), any_impacted, r_status, v_type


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

        def _field(*keys: str, _item: dict[str, Any] = item, _props: dict[str, Any] = props) -> Any:
            for k in keys:
                val = _item.get(k)
                if val is not None:
                    return val
            for k in keys:
                val = _props.get(k)
                if val is not None:
                    return val
            return None

        bid = str(
            item.get("building_id")
            or item.get("id")
            or props.get("building_id")
            or props.get("id")
            or f"{default_role}_{idx + 1}"
        ).strip()
        name = str(item.get("name") or props.get("name") or bid).strip()[:120]
        height_m = _opt_float(_field("height_m"))
        method = str(_field("height_method") or "input")
        if _field("height_estimated") is True or method == "default_fallback":
            method = "source_estimate"
        if method not in ("floors_x_3m", "floors_x_3.2m", "default_12m", "source_estimate"):
            method = "input"
        floors = _opt_float(_field("floors", "floor"))
        if height_m is None or height_m <= 0.0:
            if floors is not None and floors > 0.0:
                method = "floors_x_3m"
                height_m = round(floors * 3.0, 2)
            else:
                continue
        role = str(item.get("role") or props.get("role") or default_role).strip().lower()
        if role not in ("proposed", "context"):
            role = default_role

        sens_raw = _field("sensitivity")
        is_res_raw = _field("is_residential")
        sens_norm = str(sens_raw).strip().lower() if sens_raw is not None else ""
        if sens_norm in VALID_SENSITIVITIES:
            sensitivity = sens_norm
        elif is_res_raw is False:
            sensitivity = "commercial_exempt"
        else:
            sensitivity = "residential"
        is_residential = sensitivity != "commercial_exempt"
        use_verified_raw = _field("use_verified")
        use_verified = bool(use_verified_raw) if use_verified_raw is not None else (role == "proposed")

        height_val = round(float(height_m), 3)
        podium_h_raw = _opt_float(_field("podium_height_m"))
        podium_height_m = (
            round(float(podium_h_raw), 3)
            if (podium_h_raw is not None and 0.0 < float(podium_h_raw) < height_val)
            else None
        )
        tower_geom_raw = _field("tower_geometry")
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
            "height_m": height_val,
            "height_method": method,
            "podium_height_m": podium_height_m,
            "floors": int(round(floors)) if floors is not None and floors > 0 else max(1, int(round(height_val / 3.0))),
            "wgs_geom": geom,
            "tower_wgs_geom": tower_wgs_geom,
        })
    return parsed


def _batch_safe_geojson_output(plane: Any, geoms: Sequence[Any]) -> list[dict[str, Any] | None]:
    """Vectorized inverse-CRS projection + GeoJSON mapping matching `safe_geojson_output`."""
    n = len(geoms)
    if n == 0:
        return []
    out: list[dict[str, Any] | None] = [None] * n
    valid_idx: list[int] = []
    valid_geoms: list[Any] = []
    for idx, g in enumerate(geoms):
        if g is not None and not g.is_empty:
            valid_idx.append(idx)
            valid_geoms.append(g)
    if not valid_geoms:
        return out
    try:
        if plane.src != plane.dst:
            inv_fn = _xy(plane.dst, plane.src)
            geom_arr = np.empty(len(valid_geoms), dtype=object)
            geom_arr[:] = valid_geoms
            projected_back = shapely.transform(
                geom_arr,
                lambda xy: np.column_stack(inv_fn(xy[:, 0], xy[:, 1])),
            )
            for slot, g_out in zip(valid_idx, projected_back):
                out[slot] = mapping(g_out)
        else:
            for slot, g_in in zip(valid_idx, valid_geoms):
                out[slot] = mapping(g_in)
        return out
    except _GEOM_ERRORS:
        for slot, g_in in zip(valid_idx, valid_geoms):
            out[slot] = safe_geojson_output(plane, g_in)
        return out


def _prepare_vectorized_caster_pack(
    caster_entries: list[tuple[int, bool, list[tuple[Any, float, bool, tuple[float, float, float, float]]]]],
    *,
    sill_h: float,
) -> dict[str, Any]:
    """Pre-pack building caster parts and convex exterior coordinates for C-vectorized shadow sweeping."""
    owners_list: list[int] = []
    is_ctx_list: list[bool] = []
    eff_h_list: list[float] = []
    bminx_list: list[float] = []
    bminy_list: list[float] = []
    bmaxx_list: list[float] = []
    bmaxy_list: list[float] = []
    geoms_list: list[Any] = []
    is_cvx_flag_list: list[bool] = []
    is_cvx_poly_list: list[bool] = []
    entry_slices: list[tuple[int, int]] = []

    cursor = 0
    for owner_idx, is_ctx, parts in caster_entries:
        start_p = cursor
        for part_geom, part_h, is_cvx, (bminx, bminy, bmaxx, bmaxy) in parts:
            owners_list.append(owner_idx)
            is_ctx_list.append(is_ctx)
            eff_h_list.append(max(0.0, float(part_h) - sill_h))
            bminx_list.append(float(bminx))
            bminy_list.append(float(bminy))
            bmaxx_list.append(float(bmaxx))
            bmaxy_list.append(float(bmaxy))
            geoms_list.append(part_geom)
            cvx_bool = bool(is_cvx)
            is_cvx_flag_list.append(cvx_bool)
            is_cvx_poly_list.append(cvx_bool and isinstance(part_geom, Polygon) and not part_geom.is_empty)
            cursor += 1
        entry_slices.append((start_p, cursor))

    n_parts = cursor
    geoms_arr = np.empty(n_parts, dtype=object)
    if n_parts > 0:
        geoms_arr[:] = geoms_list
    is_cvx_poly_arr = np.asarray(is_cvx_poly_list, dtype=bool)
    cvx_p_indices = np.flatnonzero(is_cvx_poly_arr)
    n_cvx_polys = len(cvx_p_indices)

    if n_cvx_polys > 0:
        cvx_geoms_sub = geoms_arr[cvx_p_indices]
        cvx_coords, cvx_local_idx = shapely.get_coordinates(cvx_geoms_sub, return_index=True)
        cvx_part_id = cvx_p_indices[cvx_local_idx]
        m_all = len(cvx_coords)
        cvx_xy2_buf = np.empty((2 * m_all, 2), dtype=np.float64)
        cvx_xy2_buf[0::2] = cvx_coords
        cvx_idx2_all = np.repeat(cvx_local_idx, 2)
    else:
        cvx_coords = np.empty((0, 2), dtype=np.float64)
        cvx_local_idx = np.empty(0, dtype=np.intp)
        cvx_part_id = np.empty(0, dtype=np.intp)
        cvx_xy2_buf = np.empty((0, 2), dtype=np.float64)
        cvx_idx2_all = np.empty(0, dtype=np.intp)

    # Compact CSR polygon rings for Rust 2.5D Minkowski-sum dual sunlight kernel
    all_rings: list[Any] = []
    part_ring_offsets: list[int] = [0]
    r_eff_h: list[float] = []
    r_owner: list[int] = []
    r_is_ctx: list[int] = []
    rust_ok = True
    for owner_idx, is_ctx, parts in caster_entries:
        ctx_flag = 1 if is_ctx else 0
        for part_geom, part_h, _, _ in parts:
            if part_geom is None or part_geom.is_empty:
                continue
            if isinstance(part_geom, Polygon):
                sub_polys: tuple[Any, ...] = (part_geom,)
            elif isinstance(part_geom, MultiPolygon):
                sub_polys = tuple(p for p in part_geom.geoms if isinstance(p, Polygon) and not p.is_empty)
            else:
                rust_ok = False
                break
            eff_h_val = max(0.0, float(part_h) - sill_h)
            for poly in sub_polys:
                ext = poly.exterior
                if ext is None or ext.is_empty:
                    continue
                all_rings.append(ext)
                for hole in poly.interiors:
                    if not hole.is_empty:
                        all_rings.append(hole)
                part_ring_offsets.append(len(all_rings))
                r_eff_h.append(eff_h_val)
                r_owner.append(int(owner_idx))
                r_is_ctx.append(ctx_flag)
        if not rust_ok:
            break

    rust_csr: dict[str, np.ndarray] | None
    if rust_ok:
        n_rings = len(all_rings)
        if n_rings > 0:
            rings_arr = np.empty(n_rings, dtype=object)
            rings_arr[:] = all_rings
            ring_xy_raw, ring_idx = shapely.get_coordinates(rings_arr, return_index=True)
            ring_counts = np.bincount(ring_idx, minlength=n_rings)
            ring_vert_offsets = np.empty(n_rings + 1, dtype=np.uint32)
            ring_vert_offsets[0] = 0
            np.cumsum(ring_counts, out=ring_vert_offsets[1:])
            ring_xy = np.ascontiguousarray(ring_xy_raw, dtype=np.float64)
        else:
            ring_vert_offsets = np.zeros(1, dtype=np.uint32)
            ring_xy = np.empty((0, 2), dtype=np.float64)
        rust_csr = {
            "part_ring_offsets": np.asarray(part_ring_offsets, dtype=np.uint32),
            "ring_vert_offsets": ring_vert_offsets,
            "ring_xy": ring_xy,
            "part_eff_h": np.asarray(r_eff_h, dtype=np.float64),
            "part_owner": np.asarray(r_owner, dtype=np.int32),
            "part_is_ctx": np.asarray(r_is_ctx, dtype=np.uint8),
        }
    else:
        rust_csr = None

    return {
        "n_parts": n_parts,
        "entry_slices": entry_slices,
        "owners": np.asarray(owners_list, dtype=np.intp),
        "is_ctx": np.asarray(is_ctx_list, dtype=bool),
        "eff_h": np.asarray(eff_h_list, dtype=np.float64),
        "bminx": np.asarray(bminx_list, dtype=np.float64),
        "bminy": np.asarray(bminy_list, dtype=np.float64),
        "bmaxx": np.asarray(bmaxx_list, dtype=np.float64),
        "bmaxy": np.asarray(bmaxy_list, dtype=np.float64),
        "geoms": geoms_arr,
        "is_cvx_flag": np.asarray(is_cvx_flag_list, dtype=bool),
        "is_cvx_poly": is_cvx_poly_arr,
        "n_cvx_polys": n_cvx_polys,
        "cvx_p_indices": cvx_p_indices,
        "cvx_coords": cvx_coords,
        "cvx_local_idx": cvx_local_idx,
        "cvx_part_id": cvx_part_id,
        "cvx_xy2_buf": cvx_xy2_buf,
        "cvx_idx2_all": cvx_idx2_all,
        "rust_csr": rust_csr,
    }


def _batch_sweep_part_shadows(
    pack: dict[str, Any],
    kept_p: np.ndarray,
    *,
    ux: float,
    uy: float,
) -> np.ndarray:
    """Compute swept directional shadow geometries for `kept_p` parts in a single C-vectorized batch."""
    k_len = len(kept_p)
    if k_len == 0:
        return np.empty(0, dtype=object)

    dx_k = pack["eff_h"][kept_p] * ux
    dy_k = pack["eff_h"][kept_p] * uy
    step_shadows = np.empty(k_len, dtype=object)

    zero_mask = (np.abs(dx_k) < 1e-6) & (np.abs(dy_k) < 1e-6)
    if np.any(zero_mask):
        step_shadows[zero_mask] = pack["geoms"][kept_p[zero_mask]]

    non_zero = ~zero_mask
    if not np.any(non_zero):
        return step_shadows

    cvx_slot_mask = non_zero & pack["is_cvx_poly"][kept_p]
    if np.any(cvx_slot_mask):
        active_p = kept_p[cvx_slot_mask]
        dx_act = dx_k[cvx_slot_mask]
        dy_act = dy_k[cvx_slot_mask]
        n_act = len(active_p)
        if n_act == pack["n_cvx_polys"] and np.array_equal(active_p, pack["cvx_p_indices"]):
            xy2 = pack["cvx_xy2_buf"]
            base_xy = pack["cvx_coords"]
            loc_idx = pack["cvx_local_idx"]
            xy2[1::2, 0] = base_xy[:, 0] + dx_act[loc_idx]
            xy2[1::2, 1] = base_xy[:, 1] + dy_act[loc_idx]
            step_shadows[cvx_slot_mask] = shapely.convex_hull(
                shapely.multipoints(xy2, indices=pack["cvx_idx2_all"])
            )
        else:
            remap = np.full(pack["n_parts"], -1, dtype=np.intp)
            remap[active_p] = np.arange(n_act, dtype=np.intp)
            mapped = remap[pack["cvx_part_id"]]
            v_mask = mapped >= 0
            xy_sub = pack["cvx_coords"][v_mask]
            g_sub = mapped[v_mask]
            m_sub = len(xy_sub)
            xy2 = np.empty((2 * m_sub, 2), dtype=np.float64)
            xy2[0::2] = xy_sub
            xy2[1::2, 0] = xy_sub[:, 0] + dx_act[g_sub]
            xy2[1::2, 1] = xy_sub[:, 1] + dy_act[g_sub]
            step_shadows[cvx_slot_mask] = shapely.convex_hull(
                shapely.multipoints(xy2, indices=np.repeat(g_sub, 2))
            )

    fb_slot_mask = non_zero & (~pack["is_cvx_poly"][kept_p])
    if np.any(fb_slot_mask):
        geoms_arr = pack["geoms"]
        cvx_flags = pack["is_cvx_flag"]
        for slot in np.flatnonzero(fb_slot_mask).tolist():
            p_idx = int(kept_p[slot])
            pg = geoms_arr[p_idx]
            is_cvx = bool(cvx_flags[p_idx])
            dx_s = float(dx_k[slot])
            dy_s = float(dy_k[slot])
            if isinstance(pg, Polygon):
                step_shadows[slot] = _sweep_single_polygon(pg, dx_s, dy_s, is_convex=is_cvx)
            elif isinstance(pg, MultiPolygon):
                step_shadows[slot] = unary_union(
                    [_sweep_single_polygon(sub_p, dx_s, dy_s, is_convex=is_cvx) for sub_p in pg.geoms]
                )
            else:
                step_shadows[slot] = pg

    return step_shadows


def _evaluate_sunshine_window_dual(
    *,
    caster_entries: list[tuple[int, bool, list[tuple[Any, float, bool, tuple[float, float, float, float]]]]],
    target_indices: list[int],
    sample_points_by_idx: dict[int, list[Point]],
    need_baseline_set: set[int],
    need_blockers_set: set[int],
    site_lat_deg: float,
    decl_deg: float,
    start_h: float,
    end_h: float,
    step_min: int,
    sill_h: float,
    caster_pack: dict[str, Any] | None = None,
) -> tuple[dict[int, list[int]], dict[int, list[int]], dict[int, dict[int, int]], int, float]:
    """Single-pass vectorized STRtree directional shadow sweep tracking BOTH post (all) & baseline (context-only)."""
    dt_h = step_min / 60.0
    n_steps = max(1, int(round((end_h - start_h) / dt_h)))
    post_steps: dict[int, list[int]] = {
        ti: [0] * len(sample_points_by_idx[ti]) for ti in target_indices
    }
    base_steps: dict[int, list[int]] = {
        ti: [0] * len(sample_points_by_idx[ti]) for ti in target_indices if ti in need_baseline_set
    }
    blocker_hits: dict[int, dict[int, int]] = {
        ti: {} for ti in target_indices if ti in need_blockers_set
    }

    flat_pts: list[Point] = []
    flat_xy_list: list[tuple[float, float]] = []
    flat_ti_list: list[int] = []
    flat_need_k_list: list[bool] = []
    target_slices: list[tuple[int, int, int, bool]] = []
    pts_minx = math.inf
    pts_miny = math.inf
    pts_maxx = -math.inf
    pts_maxy = -math.inf
    pt_cursor = 0
    for ti in target_indices:
        need_b = ti in need_baseline_set
        need_k = ti in need_blockers_set
        t_pts = sample_points_by_idx[ti]
        s0 = pt_cursor
        for pt in t_pts:
            flat_pts.append(pt)
            flat_ti_list.append(ti)
            flat_need_k_list.append(need_k)
            px, py = pt.x, pt.y
            flat_xy_list.append((px, py))
            if px < pts_minx:
                pts_minx = px
            if px > pts_maxx:
                pts_maxx = px
            if py < pts_miny:
                pts_miny = py
            if py > pts_maxy:
                pts_maxy = py
            pt_cursor += 1
        target_slices.append((ti, s0, pt_cursor, need_b))

    n_flat = len(flat_pts)
    flat_ti_arr = np.asarray(flat_ti_list, dtype=np.intp)
    flat_need_k_arr = np.asarray(flat_need_k_list, dtype=bool)
    any_baseline = bool(need_baseline_set) and n_flat > 0
    any_blockers = bool(need_blockers_set) and n_flat > 0

    eff_steps: list[tuple[float, float]] = []
    for k in range(n_steps):
        t_h = start_h + (k + 0.5) * dt_h
        alt_deg, az_deg = solar_position(site_lat_deg, decl_deg, t_h)
        if alt_deg <= MIN_SOLAR_ALTITUDE_DEG:
            continue
        alt_rad = math.radians(alt_deg)
        az_rad = math.radians(az_deg)
        inv_tan_alt = 1.0 / math.tan(alt_rad)
        eff_steps.append((-inv_tan_alt * math.sin(az_rad), -inv_tan_alt * math.cos(az_rad)))
    effective_step_count = len(eff_steps)

    if n_flat == 0 or effective_step_count == 0:
        return post_steps, base_steps, blocker_hits, effective_step_count, dt_h

    pack = caster_pack if caster_pack is not None else _prepare_vectorized_caster_pack(caster_entries, sill_h=sill_h)

    # Fast Rust 2.5D Minkowski-sum dual sweep (single FFI call across all effective solar steps)
    rust_csr = pack.get("rust_csr")
    if rust_csr is not None:
        rust_res = rust_sunlight_25d_dual_sweep(
            part_ring_offsets=rust_csr["part_ring_offsets"],
            ring_vert_offsets=rust_csr["ring_vert_offsets"],
            ring_xy=rust_csr["ring_xy"],
            part_eff_h=rust_csr["part_eff_h"],
            part_owner=rust_csr["part_owner"],
            part_is_ctx=rust_csr["part_is_ctx"],
            pt_xy=np.asarray(flat_xy_list, dtype=np.float64),
            pt_owner=flat_ti_arr.astype(np.int32, copy=False),
            step_ux=np.asarray([u for u, _ in eff_steps], dtype=np.float64),
            step_uy=np.asarray([v for _, v in eff_steps], dtype=np.float64),
            need_baseline=any_baseline,
            pt_need_blocker=flat_need_k_arr.astype(np.uint8, copy=False),
            need_blockers=any_blockers,
        )
        if rust_res is not None:
            r_post, r_base, r_blk = rust_res
            post_list = r_post.tolist()
            base_list = r_base.tolist() if (any_baseline and r_base is not None) else []
            for ti, s0, s1, need_b in target_slices:
                post_steps[ti] = post_list[s0:s1]
                if need_b:
                    base_steps[ti] = base_list[s0:s1]
            if any_blockers and r_blk is not None:
                valid_mask = r_blk >= 0
                if np.any(valid_mask):
                    _, pt_cols = np.nonzero(valid_mask)
                    hit_owners_flat = r_blk[valid_mask]
                    hit_targets_flat = flat_ti_arr[pt_cols]
                    for ti_k, own_i in zip(hit_targets_flat.tolist(), hit_owners_flat.tolist()):
                        hits = blocker_hits[ti_k]
                        hits[own_i] = hits.get(own_i, 0) + 1
            return post_steps, base_steps, blocker_hits, effective_step_count, dt_h

    # Automatic pure-Python Shapely STRtree fallback
    flat_pts_arr = np.empty(n_flat, dtype=object)
    flat_pts_arr[:] = flat_pts
    post_cnt = np.zeros(n_flat, dtype=np.int32)
    base_cnt = np.zeros(n_flat, dtype=np.int32)
    eff_h_arr = pack["eff_h"]
    bminx_arr = pack["bminx"]
    bminy_arr = pack["bminy"]
    bmaxx_arr = pack["bmaxx"]
    bmaxy_arr = pack["bmaxy"]
    owners_arr = pack["owners"]
    is_ctx_arr = pack["is_ctx"]

    for ux, uy in eff_steps:
        if pack["n_parts"] == 0:
            post_cnt += 1
            if any_baseline:
                base_cnt += 1
            continue

        dx_all = eff_h_arr * ux
        dy_all = eff_h_arr * uy
        s_minx = bminx_arr + np.minimum(dx_all, 0.0)
        s_maxx = bmaxx_arr + np.maximum(dx_all, 0.0)
        s_miny = bminy_arr + np.minimum(dy_all, 0.0)
        s_maxy = bmaxy_arr + np.maximum(dy_all, 0.0)
        keep_mask = (
            (s_maxx >= pts_minx)
            & (s_minx <= pts_maxx)
            & (s_maxy >= pts_miny)
            & (s_miny <= pts_maxy)
        )
        kept_p = np.flatnonzero(keep_mask)
        if len(kept_p) == 0:
            post_cnt += 1
            if any_baseline:
                base_cnt += 1
            continue

        shadows_at_step = _batch_sweep_part_shadows(pack, kept_p, ux=ux, uy=uy)
        step_owners = owners_arr[kept_p]
        step_is_ctx = is_ctx_arr[kept_p]

        shadow_tree = STRtree(shadows_at_step)
        pairs = shadow_tree.query(flat_pts_arr, predicate="covered_by")
        p_idx = pairs[0]
        s_idx = pairs[1]
        if len(p_idx) > 0:
            hit_owners = step_owners[s_idx]
            non_self = hit_owners != flat_ti_arr[p_idx]
            p_idx = p_idx[non_self]
            s_idx = s_idx[non_self]
            hit_owners = hit_owners[non_self]

        if len(p_idx) == 0:
            post_cnt += 1
            if any_baseline:
                base_cnt += 1
            continue

        blocked_any_mask = np.zeros(n_flat, dtype=bool)
        blocked_any_mask[p_idx] = True
        post_cnt += ~blocked_any_mask

        if any_baseline:
            blocked_ctx_mask = np.zeros(n_flat, dtype=bool)
            ctx_hits = step_is_ctx[s_idx]
            if np.any(ctx_hits):
                blocked_ctx_mask[p_idx[ctx_hits]] = True
            base_cnt += ~blocked_ctx_mask

        if any_blockers:
            k_hits = flat_need_k_arr[p_idx]
            if np.any(k_hits):
                seen_pts: set[int] = set()
                for pt_i, own_i in zip(p_idx[k_hits].tolist(), hit_owners[k_hits].tolist()):
                    if pt_i not in seen_pts:
                        seen_pts.add(pt_i)
                        ti_k = int(flat_ti_arr[pt_i])
                        hits = blocker_hits[ti_k]
                        hits[own_i] = hits.get(own_i, 0) + 1

    if n_flat > 0:
        post_list = post_cnt.tolist()
        base_list = base_cnt.tolist() if any_baseline else []
        for ti, s0, s1, need_b in target_slices:
            post_steps[ti] = post_list[s0:s1]
            if need_b:
                base_steps[ti] = base_list[s0:s1]

    return post_steps, base_steps, blocker_hits, effective_step_count, dt_h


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

    part_geoms = [pg for b in all_bldgs for pg, _ in b["parts_proj"]]
    parts_tree = STRtree(part_geoms) if part_geoms else None
    parcel_cov = parcel_proj.buffer(0.05) if parcel_proj is not None else None

    def _pad_is_clear(cand: Polygon) -> bool:
        if parts_tree is None:
            return True
        hit_idxs = parts_tree.query(cand, predicate="intersects")
        for h_idx in hit_idxs.tolist():
            if part_geoms[h_idx].intersection(cand).area > 1e-3:
                return False
        return True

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
                max_shift = (edge_len - req_len) * 0.5
                if edge_len > 2.0 * req_len:
                    n_half = max(2, min(6, int(math.ceil(max_shift / (req_len * 0.5)))))
                    for step_i in range(1, n_half + 1):
                        sh = max_shift * (step_i / n_half)
                        s_offsets.append(-sh)
                        s_offsets.append(sh)
                else:
                    s_offsets.extend([-max_shift, max_shift])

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
                    if _pad_is_clear(cand) and parcel_cov.covers(cand):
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
        if (
            b["podium_height_m"] is not None
            and 0.0 < b["podium_height_m"] < b["height_m"]
            and b["tower_proj_geom"] is not None
        ):
            b["parts_proj"] = [
                (b["proj_geom"], b["podium_height_m"]),
                (b["tower_proj_geom"], b["height_m"]),
            ]
            b["part_labels"] = ["podium", "tower"]
        else:
            b["parts_proj"] = [(b["proj_geom"], b["height_m"])]
            b["part_labels"] = ["body"]
        b["parts_proj_meta"] = [
            (pg, ph, _is_nearly_convex_geom(pg), pg.bounds)
            for pg, ph in b["parts_proj"]
        ]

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
    # 1. Unified Multi-Step Solar Shadow Integration (On-Site + Two-Pass Off-Site in 1 Pass/Day)
    # ------------------------------------------------------------------
    start_h = float(day_cfg["window_start_h"])
    end_h = float(day_cfg["window_end_h"])
    if site_lat_deg >= 0.0:
        ss_day_key = "winter_solstice_north" if day_key == "winter_solstice_north" else "dongzhi"
    else:
        ss_day_key = "winter_solstice_south"

    # On-site sunlight focuses on proposed habitable buildings (or all residential if no proposed)
    if proposed:
        target_indices = [i for i, b in enumerate(all_bldgs) if b["role"] == "proposed" and b["is_residential"]]
    else:
        target_indices = [i for i, b in enumerate(all_bldgs) if b["is_residential"]]

    non_exempt_ctx = (
        [
            i for i, b in enumerate(all_bldgs)
            if b["role"] == "context" and b["sensitivity"] != "commercial_exempt"
        ]
        if (context and check_offsite_impact)
        else []
    )

    all_target_union = list(dict.fromkeys(target_indices + non_exempt_ctx))
    sample_points_by_idx: dict[int, list[Point]] = {
        i: _sample_equatorward_facade_points(all_bldgs[i]["proj_geom"], lat_deg=site_lat_deg)
        for i in all_target_union
    }
    all_casters = [
        (i, b["role"] == "context", b["parts_proj_meta"])
        for i, b in enumerate(all_bldgs)
    ]
    shared_caster_pack = _prepare_vectorized_caster_pack(all_casters, sill_h=sill_h)

    # Group on-site & off-site targets by unique solar window `(decl_deg, start_h, end_h)` for 1x shadow pass
    onsite_req_by_idx: dict[int, float] = {}
    onsite_day_by_idx: dict[int, str] = {}
    offsite_req_by_idx: dict[int, float] = {}
    offsite_day_by_idx: dict[int, str] = {}

    # Keyed by (decl_deg, start_h, end_h) -> {onsite: [...], offsite: [...], keys: set[str]}
    window_groups: dict[tuple[float, float, float], dict[str, Any]] = {}

    def _register_target(ti: int, ek: str, is_onsite: bool) -> None:
        ecfg = STANDARD_DAYS[ek]
        w_key = (float(ecfg["declination_deg"]), float(ecfg["window_start_h"]), float(ecfg["window_end_h"]))
        grp = window_groups.setdefault(w_key, {"onsite": [], "offsite": [], "keys": set()})
        grp["keys"].add(ek)
        if is_onsite:
            grp["onsite"].append(ti)
        else:
            grp["offsite"].append(ti)

    for ti in target_indices:
        if all_bldgs[ti]["sensitivity"] == "special_sensitive":
            ek = ss_day_key
            t_req = max(3.0, base_req_h)
        else:
            ek = day_key
            t_req = req_h
        onsite_req_by_idx[ti] = t_req
        onsite_day_by_idx[ti] = ek
        _register_target(ti, ek, is_onsite=True)

    for ci in non_exempt_ctx:
        if all_bldgs[ci]["sensitivity"] == "special_sensitive":
            ek = ss_day_key
            t_req = max(3.0, base_req_h)
        else:
            ek = day_key
            t_req = req_h
        offsite_req_by_idx[ci] = t_req
        offsite_day_by_idx[ci] = ek
        _register_target(ci, ek, is_onsite=False)

    unobstructed_steps: dict[int, list[int]] = {}
    blocker_hits: dict[int, dict[int, int]] = {}
    offsite_base_steps: dict[int, list[int]] = {}
    offsite_post_steps: dict[int, list[int]] = {}
    dt_h = step_min / 60.0
    effective_step_count: int | None = None
    primary_w_key = (decl_deg, start_h, end_h)
    polar_low_by_day_key: dict[str, bool] = {}

    for (w_decl, w_start, w_end), grp in window_groups.items():
        grp_onsite: list[int] = grp["onsite"]
        grp_offsite: list[int] = grp["offsite"]
        grp_targets = list(dict.fromkeys(grp_onsite + grp_offsite))
        p_steps, b_steps, b_hits, e_eff, e_dt = _evaluate_sunshine_window_dual(
            caster_entries=all_casters,
            target_indices=grp_targets,
            sample_points_by_idx=sample_points_by_idx,
            need_baseline_set=set(grp_offsite),
            need_blockers_set=set(grp_onsite),
            site_lat_deg=site_lat_deg,
            decl_deg=w_decl,
            start_h=w_start,
            end_h=w_end,
            step_min=step_min,
            sill_h=sill_h,
            caster_pack=shared_caster_pack,
        )
        w_noon_alt, _ = solar_position(site_lat_deg, w_decl, 12.0)
        w_polar_low = (e_eff == 0 and w_noon_alt <= MIN_SOLAR_ALTITUDE_DEG)
        for ek in grp["keys"]:
            polar_low_by_day_key[ek] = w_polar_low
        for ti in grp_onsite:
            unobstructed_steps[ti] = p_steps[ti]
            blocker_hits[ti] = b_hits[ti]
        for ci in grp_offsite:
            offsite_base_steps[ci] = b_steps[ci]
            offsite_post_steps[ci] = p_steps[ci]
        dt_h = e_dt
        if (w_decl, w_start, w_end) == primary_w_key:
            effective_step_count = e_eff

    if effective_step_count is None:
        n_req_steps = max(1, int(round((end_h - start_h) / dt_h)))
        effective_step_count = sum(
            1
            for k in range(n_req_steps)
            if solar_position(site_lat_deg, decl_deg, start_h + (k + 0.5) * dt_h)[0] > MIN_SOLAR_ALTITUDE_DEG
        )

    primary_polar_low_solar = (effective_step_count == 0 and noon_alt_deg <= MIN_SOLAR_ALTITUDE_DEG)
    polar_low_by_day_key.setdefault(day_key, primary_polar_low_solar)

    # Optional West-facade afternoon solar exposure (13:00-17:00, alpha > 5 deg) for low latitudes (|lat| <= 28)
    west_exposure_by_idx: dict[int, float | None] = {ti: None for ti in target_indices}
    if abs(site_lat_deg) <= 28.0 and target_indices:
        west_samples = {ti: _sample_west_facade_points(all_bldgs[ti]["proj_geom"]) for ti in target_indices}
        west_steps, _, _, _, west_dt = _evaluate_sunshine_window_dual(
            caster_entries=all_casters,
            target_indices=target_indices,
            sample_points_by_idx=west_samples,
            need_baseline_set=set(),
            need_blockers_set=set(),
            site_lat_deg=site_lat_deg,
            decl_deg=decl_deg,
            start_h=13.0,
            end_h=17.0,
            step_min=step_min,
            sill_h=sill_h,
            caster_pack=shared_caster_pack,
        )
        for ti in target_indices:
            w_hrs = [c * west_dt for c in west_steps[ti]]
            west_exposure_by_idx[ti] = round(sum(w_hrs) / len(w_hrs), 2) if w_hrs else 0.0

    # Representative shadow GeoJSON at key solar times (e.g. 09:00, 12:00, 15:00)
    shadow_features: list[dict[str, Any]] = []
    pending_sh_polys: list[Any] = []
    pending_sh_props: list[dict[str, Any]] = []
    all_part_indices = np.arange(shared_caster_pack["n_parts"], dtype=np.intp)
    entry_slices = shared_caster_pack["entry_slices"]
    for rep_h in day_cfg["representative_times"]:
        alt_deg, az_deg = solar_position(site_lat_deg, decl_deg, rep_h)
        if alt_deg <= MIN_SOLAR_ALTITUDE_DEG:
            continue
        t_label = _format_solar_time(rep_h)
        alt_rad = math.radians(alt_deg)
        az_rad = math.radians(az_deg)
        tan_alt = math.tan(alt_rad)
        inv_tan_alt = 1.0 / tan_alt
        ux = -inv_tan_alt * math.sin(az_rad)
        uy = -inv_tan_alt * math.cos(az_rad)
        swept_parts = _batch_sweep_part_shadows(shared_caster_pack, all_part_indices, ux=ux, uy=uy)
        alt_round = round(alt_deg, 2)
        az_round = round(az_deg, 2)
        for bi, b in enumerate(all_bldgs):
            sh_len = float(b["height_m"]) / tan_alt if b["height_m"] > 0.0 else 0.0
            p0, p1 = entry_slices[bi]
            sh_poly = swept_parts[p0] if (p1 - p0) == 1 else unary_union(swept_parts[p0:p1].tolist())
            pending_sh_polys.append(sh_poly)
            pending_sh_props.append({
                "layer": "sunlight_shadow",
                "building_id": b["building_id"],
                "name": b["name"],
                "role": b["role"],
                "height_m": b["height_m"],
                "solar_time": t_label,
                "solar_altitude_deg": alt_round,
                "solar_azimuth_deg": az_round,
                "shadow_length_m": round(sh_len, 2),
            })

    if pending_sh_polys:
        for gj, props in zip(_batch_safe_geojson_output(plane, pending_sh_polys), pending_sh_props):
            if gj is not None:
                shadow_features.append({
                    "type": "Feature",
                    "geometry": gj,
                    "properties": props,
                })

    # Per-building on-site sunlight summary & spacing ratio L/H
    sunlight_rows: list[dict[str, Any]] = []
    passed_count = 0
    blocked_count = 0
    polar_insuff_count = 0
    min_sun_hours: float | None = None
    west_vals: list[float] = []

    for i in target_indices:
        b = all_bldgs[i]
        target_req_h = onsite_req_by_idx[i]
        target_day_key = onsite_day_by_idx[i]
        is_polar_low = bool(polar_low_by_day_key.get(target_day_key, primary_polar_low_solar))
        pt_hours = [round(c * dt_h, 4) for c in unobstructed_steps[i]]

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

        west_h = west_exposure_by_idx[i]
        if west_h is not None:
            west_vals.append(west_h)

        if is_polar_low:
            polar_insuff_count += 1
            row_out: dict[str, Any] = {
                "building_id": b["building_id"],
                "name": b["name"],
                "role": b["role"],
                "sensitivity": b["sensitivity"],
                "height_m": b["height_m"],
                "is_residential": True,
                "standard_day_evaluated": target_day_key,
                "sunshine_hours": None,
                "avg_sunshine_hours": None,
                "max_sunshine_hours": None,
                "west_facade_exposure_hours": west_h,
                "sample_point_count": len(pt_hours),
                "required_hours": target_req_h,
                "spacing_ratio": spacing_ratio,
                "dominant_blocker_id": dom_id,
                "status": "insufficient_data",
                "reason_code": "POLAR_LOW_SOLAR_ALTITUDE",
            }
            sunlight_rows.append(row_out)
            continue

        sun_h = round(min(pt_hours), 2) if pt_hours else 0.0
        avg_h = round(sum(pt_hours) / len(pt_hours), 2) if pt_hours else 0.0
        max_h = round(max(pt_hours), 2) if pt_hours else 0.0

        b_status = "ok" if sun_h + 1e-6 >= target_req_h else "blocked"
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
    elif polar_insuff_count > 0:
        sunlight_status = "insufficient_data"
    else:
        sunlight_status = "ok"
    sunlight_west_max = round(max(west_vals), 2) if west_vals else None

    # ------------------------------------------------------------------
    # 1b. Two-Pass Per-Point Off-Site Sunlight Non-Worsening (Baseline vs Post)
    # ------------------------------------------------------------------
    offsite_rows: list[dict[str, Any]] = []
    offsite_impacted_count = 0
    offsite_blocked_count = 0
    offsite_polar_insuff_count = 0
    unverified_impacted_ids: list[str] = []

    for ci in non_exempt_ctx:
        cb = all_bldgs[ci]
        target_req_h = offsite_req_by_idx[ci]
        target_day_key = offsite_day_by_idx[ci]
        if polar_low_by_day_key.get(target_day_key, primary_polar_low_solar):
            offsite_polar_insuff_count += 1
            offsite_rows.append({
                "building_id": cb["building_id"],
                "name": cb["name"],
                "role": cb["role"],
                "height_m": cb["height_m"],
                "sensitivity": cb["sensitivity"],
                "use_verified": cb["use_verified"],
                "standard_day_evaluated": target_day_key,
                "required_hours": target_req_h,
                "baseline_hours": None,
                "post_hours": None,
                "delta_hours": None,
                "status": "insufficient_data",
                "violation_type": "POLAR_LOW_SOLAR_ALTITUDE",
            })
            continue
        b_pts = [c * dt_h for c in offsite_base_steps[ci]]
        p_pts = [c * dt_h for c in offsite_post_steps[ci]]
        base_h, post_h, delta_h, impacted, r_status, v_type = _classify_offsite_point_pairs(
            b_pts,
            p_pts,
            required_hours=target_req_h,
            policy=policy,
            use_verified=cb["use_verified"],
        )
        if impacted:
            offsite_impacted_count += 1
        if r_status == "blocked":
            offsite_blocked_count += 1
        elif v_type == "UNVERIFIED_IMPACTED_CONTEXT":
            unverified_impacted_ids.append(cb["building_id"])

        offsite_rows.append({
            "building_id": cb["building_id"],
            "name": cb["name"],
            "role": cb["role"],
            "height_m": cb["height_m"],
            "sensitivity": cb["sensitivity"],
            "use_verified": cb["use_verified"],
            "standard_day_evaluated": target_day_key,
            "required_hours": target_req_h,
            "baseline_hours": base_h,
            "post_hours": post_h,
            "delta_hours": delta_h,
            "status": r_status,
            "violation_type": v_type,
        })

    if offsite_blocked_count > 0:
        offsite_status = "blocked"
    elif unverified_impacted_ids or offsite_polar_insuff_count > 0:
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
    elif primary_polar_low_solar or polar_insuff_count > 0 or offsite_polar_insuff_count > 0:
        overall_status = "insufficient_data"
        reason_code = "POLAR_LOW_SOLAR_ALTITUDE"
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
        gj = mapping(b["wgs_geom"]) if b.get("wgs_geom") is not None else safe_geojson_output(plane, b["proj_geom"])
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
        "assumptions": {
            "scope": "方案比选。输入高度未独立核实，日照按时间步长采样，间距按高度简化分档，须专项复核。",
            "estimated_heights": [
                {"building_id": b["building_id"], "method": b["height_method"], "height_m": b["height_m"]}
                for b in proposed + context if b["height_method"] != "input"
            ],
            "excluded_record_count": len(buildings) + len(context_buildings or []) - len(parsed_primary) - len(parsed_context),
            "sill_height_m": sill_h,
            "high_rise_above_m": HIGH_RISE_THRESHOLD_M,
            "standard_day": day_key,
            "step_minutes": step_min,
        },
        "step_minutes": step_min,
        "effective_steps": effective_step_count,
        "required_hours": req_h,
        "old_city_relaxation_applied": old_city_relaxation_applied,
        "noon_solar_altitude_deg": round(noon_alt_deg, 3),
        "noon_solar_azimuth_deg": round(noon_az_deg, 2),
        "noon_shadow_factor": noon_shadow_factor,
        "sunlight": {
            "status": sunlight_status,
            **(
                {"reason_code": "POLAR_LOW_SOLAR_ALTITUDE"}
                if (primary_polar_low_solar or polar_insuff_count > 0)
                else {}
            ),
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
