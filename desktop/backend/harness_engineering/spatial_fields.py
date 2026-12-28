"""True Spatial-Field Multi-Subcatchment Hydrology (D8 + PySWMM5) and Prevailing-Wind
Frontal Area Index (FAI) + Least-Cost Path (LCP) Ventilation Corridors (L6-C).

Hard invariants:
- Pure CPU deterministic computation using `numpy`, `scipy`, `shapely`, `pyproj`,
  `networkx`, and lazy-imported `pyswmm` (with exact multi-subcatchment SCS-CN +
  Rational routing fallback).
- Strict C3 missing-data honesty:
  - Missing DEM/elevation inputs AND missing explicit subcatchment slopes strictly
    returns `status="insufficient_data"` (`MISSING_DEM_OR_SUBCATCHMENTS`), NEVER
    substituting flat z=0.
  - Missing `wind_rose` AND missing `prevailing_wind_dir_deg` strictly returns
    `status="insufficient_data"` (`MISSING_WIND_ROSE`), NEVER guessing wind direction.
- `SpatialFieldSimulationStore` persists `spatial_field_simulations` exclusively inside
  `<project_dir>/harness-proposals.duckdb` using `_DB_LOCK`, `_DB_CONFIG`, and
  strictly `read_only=True` + `_table_exists_ro` on reads (0-byte read immutability).
"""
from __future__ import annotations

from collections import deque
from contextlib import closing
from datetime import datetime, timedelta
from functools import lru_cache
import heapq
import json
import math
from pathlib import Path
import tempfile
from typing import Any
from uuid import uuid4

import duckdb
import networkx as nx
import numpy as np
from PIL import Image
from pyproj import Transformer
from pyproj.exceptions import ProjError
from scipy.interpolate import griddata
from scipy.ndimage import map_coordinates, zoom
from scipy.spatial import QhullError
from shapely import clip_by_rect, contains_xy, make_valid, transform as shapely_transform
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union
from shapely.prepared import prep

from desktop.backend.harness_core.rust_spatial_kernel import (
    rust_d8_flow_routing,
    rust_grid_lcp_corridors,
    rust_priority_flood_pond_depth,
)
from desktop.backend.harness_engineering.vertical_grading import _validate_dem_path
from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _now_iso,
    _num,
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
    parse_store_limit,
)

SPATIAL_HYDROLOGY_REV = "l6c-spatial-hydrology.v1"
WIND_VENTILATION_REV = "l6c-wind-ventilation.v1"

MAX_DEM_GRID_DIM = 96
MAX_FAI_GRID_DIM = 40
MIN_SUBCATCHMENTS = 2
MAX_SUBCATCHMENTS = 16
ALLOWED_SIMULATION_KINDS = frozenset({"spatial_hydrology", "wind_ventilation"})

_POLY_KINDS = ("Polygon", "MultiPolygon")
_ANY_GEOM_KINDS = ("Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon")
_D8_OFFSETS: tuple[tuple[int, int], ...] = (
    (-1, 0),
    (-1, 1),
    (0, 1),
    (1, 1),
    (1, 0),
    (1, -1),
    (0, -1),
    (-1, -1),
)


def _ensure_valid(geom: Any) -> Any:
    if geom is None or geom.is_empty:
        return geom
    return make_valid(geom) if not geom.is_valid else geom


def _normalize_analysis_crs(analysis_crs: Any) -> str | None:
    if analysis_crs is None:
        return None
    if not isinstance(analysis_crs, str):
        raise ValueError("analysis_crs 必须为字符串或空。")
    cleaned = analysis_crs.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return cleaned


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


def _extract_feature_items(
    raw: Any,
    *,
    allowed_kinds: tuple[str, ...],
    default_prefix: str = "item",
) -> list[dict[str, Any]]:
    """Normalize GeoJSON FeatureCollection, Feature, Geometry, or list of dicts into [{id, geom, props}]."""
    if raw is None:
        return []
    records: list[Any]
    if isinstance(raw, dict) and raw.get("type") == "FeatureCollection":
        feats = raw.get("features")
        if not isinstance(feats, (list, tuple)):
            raise ValueError("INVALID_FEATURE_COLLECTION")
        records = list(feats)
    elif isinstance(raw, (list, tuple)):
        records = list(raw)
    elif isinstance(raw, dict):
        records = [raw]
    else:
        raise ValueError("INVALID_GEOMETRY_INPUT")

    out: list[dict[str, Any]] = []
    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise ValueError("INVALID_GEOMETRY_RECORD")
        props = dict(rec.get("properties") or {}) if isinstance(rec.get("properties"), dict) else {}
        merged_props = {**rec, **props}
        if rec.get("type") == "Feature":
            if rec.get("geometry") is None:
                continue
            geoms = extract_geometries(rec, allowed_kinds=allowed_kinds)
        elif "geometry" in rec:
            if rec["geometry"] is None:
                continue
            geoms = extract_geometries(rec["geometry"], allowed_kinds=allowed_kinds)
        elif rec.get("type") in allowed_kinds:
            geoms = extract_geometries(rec, allowed_kinds=allowed_kinds)
        else:
            raise ValueError("INVALID_GEOMETRY")
        if not geoms:
            continue
        geom = _ensure_valid(unary_union(geoms)) if len(geoms) > 1 else geoms[0]
        raw_id = merged_props.get("id") or rec.get("id") or f"{default_prefix}_{idx + 1}"
        out.append({"id": str(raw_id).strip()[:96] or f"{default_prefix}_{idx + 1}", "geom": geom, "props": merged_props})
    return out


def _parse_bounded_float(val: Any, name: str, lo: float, hi: float, *, default: float | None = None) -> float:
    if val is None:
        if default is not None:
            return float(default)
        raise ValueError(f"{name} 不能为空。")
    if not _num(val):
        raise ValueError(f"{name} 必须为有限数值。")
    fv = float(val)
    if not (lo <= fv <= hi):
        raise ValueError(f"{name} 超出有效范围 [{lo}, {hi}]: {fv}")
    return fv


# ---------------------------------------------------------------------------
# Terrain Grid Ingestion & D8 Hydrology / Priority-Flood Depression Analysis
# ---------------------------------------------------------------------------
def _compute_parcel_dem_mask(
    z: np.ndarray,
    minx: float,
    maxy: float,
    dx: float,
    dy: float,
    parcel_proj: Any,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Compute boolean mask of finite DEM cells overlapping `parcel_proj` (NEVER falls back outside parcel)."""
    nrows, ncols = z.shape
    xs = minx + (np.arange(ncols, dtype=np.float64) + 0.5) * dx
    ys = maxy - (np.arange(nrows, dtype=np.float64) + 0.5) * dy
    xx, yy = np.meshgrid(xs, ys)
    finite_mask = np.isfinite(z)
    parcel_mask = np.zeros((nrows, ncols), dtype=bool)
    if not finite_mask.any():
        return xs, ys, xx, yy, parcel_mask

    p_minx, p_miny, p_maxx, p_maxy = (float(v) for v in parcel_proj.bounds)
    g_maxx = minx + ncols * dx
    g_miny = maxy - nrows * dy
    if p_maxx <= minx or p_minx >= g_maxx or p_maxy <= g_miny or p_miny >= maxy:
        return xs, ys, xx, yy, parcel_mask

    parcel_mask = finite_mask & contains_xy(parcel_proj, xx, yy)
    if not parcel_mask.any():
        # Narrow parcel inside DEM bounds may miss cell centers; check positive-area overlap with cell boxes
        c0 = max(0, int(math.floor((p_minx - minx) / dx)))
        c1 = min(ncols - 1, int(math.floor((p_maxx - minx) / dx)))
        r0 = max(0, int(math.floor((maxy - p_maxy) / dy)))
        r1 = min(nrows - 1, int(math.floor((maxy - p_miny) / dy)))
        prep_parcel = prep(parcel_proj)
        for r in range(r0, r1 + 1):
            y1 = maxy - r * dy
            y0 = y1 - dy
            for c in range(c0, c1 + 1):
                if finite_mask[r, c]:
                    x0 = minx + c * dx
                    cell_box = box(x0, y0, x0 + dx, y1)
                    if prep_parcel.intersects(cell_box) and float(cell_box.intersection(parcel_proj).area) > 1e-6:
                        parcel_mask[r, c] = True
    return xs, ys, xx, yy, parcel_mask


def _build_metric_dem_grid(
    parcel_proj: Any,
    plane: Any,
    *,
    dem_path: str | Path | None = None,
    elevation_points: list[dict[str, Any]] | dict[str, Any] | None = None,
    dem_grid: dict[str, Any] | None = None,
    allowed_root: str | Path | None = None,
) -> dict[str, Any] | None:
    """Build a bounded north-up metric DEM grid (`<= 96x96`) covering `parcel_proj`."""
    minx, miny, maxx, maxy = (float(v) for v in parcel_proj.bounds)
    span_x = max(1.0, maxx - minx)
    span_y = max(1.0, maxy - miny)

    # Priority 1: Explicit dem_grid
    if isinstance(dem_grid, dict):
        raw_z = dem_grid.get("z")
        if raw_z is None:
            raw_z = dem_grid.get("elevations")
        if raw_z is None:
            raw_z = dem_grid.get("values")
        if raw_z is not None:
            arr = np.asarray(raw_z, dtype=np.float64)
            if arr.ndim != 2 or arr.shape[0] < 3 or arr.shape[1] < 3:
                raise ValueError("dem_grid.z 必须为至少 3x3 的二维高程数组。")
            if not np.isfinite(arr).any():
                raise ValueError("dem_grid.z 不含有效有限高程值。")
            origin = str(dem_grid.get("origin") or "north_up").strip().lower()
            if origin == "south_up":
                arr = np.flipud(arr)
            elif origin != "north_up":
                raise ValueError("dem_grid.origin 仅支持 'north_up' 或 'south_up'。")

            g_minx, g_miny, g_maxx, g_maxy = minx, miny, maxx, maxy
            raw_bounds = dem_grid.get("bounds")
            if raw_bounds is not None:
                if not isinstance(raw_bounds, (list, tuple)) or len(raw_bounds) != 4:
                    raise ValueError("dem_grid.bounds 必须为 4 元数值列表。")
                if not all(_num(v) for v in raw_bounds):
                    raise ValueError("dem_grid.bounds 必须为有限数值（不能为布尔值）。")
                bx0, by0, bx1, by1 = (float(v) for v in raw_bounds)
                if bx1 <= bx0 or by1 <= by0:
                    raise ValueError("dem_grid.bounds 无效。")
                grid_crs = str(dem_grid.get("crs") or "").strip().lower()
                if grid_crs != "metric" and plane.src.is_geographic and (-180.0 <= bx0 <= bx1 <= 180.0 and -90.0 <= by0 <= by1 <= 90.0):
                    p0 = plane.project(Point(bx0, by0))
                    p1 = plane.project(Point(bx1, by1))
                    g_minx, g_miny, g_maxx, g_maxy = float(p0.x), float(p0.y), float(p1.x), float(p1.y)
                else:
                    g_minx, g_miny, g_maxx, g_maxy = bx0, by0, bx1, by1

            nrows, ncols = arr.shape
            if max(nrows, ncols) > MAX_DEM_GRID_DIM:
                scale = MAX_DEM_GRID_DIM / float(max(nrows, ncols))
                target_r = max(3, int(round(nrows * scale)))
                target_c = max(3, int(round(ncols * scale)))
                finite_mask = np.isfinite(arr)
                zoom_factors = (target_r / nrows, target_c / ncols)
                weighted = np.where(finite_mask, arr, 0.0)
                z_num = zoom(weighted, zoom_factors, order=1)
                z_den = zoom(finite_mask.astype(np.float64), zoom_factors, order=1)
                valid_zoom = z_den >= 0.5
                arr = np.where(valid_zoom, z_num / np.where(valid_zoom, z_den, 1.0), np.nan)
                nrows, ncols = arr.shape

            dx = (g_maxx - g_minx) / float(ncols)
            dy = (g_maxy - g_miny) / float(nrows)
            _, _, _, _, parcel_mask = _compute_parcel_dem_mask(arr, g_minx, g_maxy, dx, dy, parcel_proj)
            if not parcel_mask.any():
                return None
            return {
                "z": arr,
                "minx": g_minx,
                "miny": g_miny,
                "maxx": g_maxx,
                "maxy": g_maxy,
                "dx": dx,
                "dy": dy,
                "source": "dem_grid",
            }

    # Priority 2: GeoTIFF DEM via src.engines.map_relief._read (with path-traversal / root guard)
    if dem_path is not None and not (isinstance(dem_path, str) and not dem_path.strip()):
        resolved = _validate_dem_path(dem_path, allowed_root=allowed_root)
        from src.engines.map_relief import _read as read_dem_tiff

        try:
            with resolved.open("rb") as fh:
                elev_raw, dem_crs, x0, y0, r_dx, r_dy = read_dem_tiff(fh)
        except ValueError:
            raise
        except (OSError, ProjError, Image.DecompressionBombError) as exc:
            raise ValueError(f"INVALID_DEM_GEOTIFF: 无法读取高程 GeoTIFF ({resolved.name})。") from exc

        target_cell = max(2.0, max(span_x, span_y) / 64.0)
        ncols = max(6, min(MAX_DEM_GRID_DIM, int(math.ceil(span_x / target_cell))))
        nrows = max(6, min(MAX_DEM_GRID_DIM, int(math.ceil(span_y / target_cell))))
        dx = span_x / float(ncols)
        dy = span_y / float(nrows)

        xs = minx + (np.arange(ncols) + 0.5) * dx
        ys = maxy - (np.arange(nrows) + 0.5) * dy
        xx, yy = np.meshgrid(xs, ys)
        try:
            to_dem = Transformer.from_crs(plane.dst, dem_crs, always_xy=True)
            dx_coords, dy_coords = to_dem.transform(xx, yy, errcheck=True)
        except ProjError as exc:
            raise ValueError("DEM_CRS_TRANSFORM_ERROR: 高程 GeoTIFF 坐标系转换失败。") from exc

        sampled = map_coordinates(
            elev_raw.astype(np.float64),
            [(y0 - dy_coords) / r_dy, (dx_coords - x0) / r_dx],
            order=1,
            mode="constant",
            cval=np.nan,
        )
        _, _, _, _, parcel_mask = _compute_parcel_dem_mask(sampled, minx, maxy, dx, dy, parcel_proj)
        if not parcel_mask.any():
            return None
        return {
            "z": sampled,
            "minx": minx,
            "miny": miny,
            "maxx": maxx,
            "maxy": maxy,
            "dx": dx,
            "dy": dy,
            "source": "dem_geotiff",
        }

    # Priority 3: Scattered elevation points interpolated via scipy.interpolate.griddata
    if elevation_points is not None:
        raw_pts: list[Any]
        if isinstance(elevation_points, dict) and elevation_points.get("type") == "FeatureCollection":
            raw_pts = list(elevation_points.get("features") or [])
        elif isinstance(elevation_points, (list, tuple)):
            raw_pts = list(elevation_points)
        else:
            raise ValueError("elevation_points 必须为高程点列表或 FeatureCollection。")

        pts_xy: list[tuple[float, float]] = []
        pts_z: list[float] = []
        for item in raw_pts:
            if not isinstance(item, dict):
                continue
            props = dict(item.get("properties") or {}) if isinstance(item.get("properties"), dict) else {}
            merged = {**props, **{k: v for k, v in item.items() if v is not None}}
            z_raw = None
            for zk in ("z_m", "z", "elevation_m", "elevation", "elev_m"):
                if zk in merged and merged[zk] is not None:
                    z_raw = merged[zk]
                    break
            if not _num(z_raw):
                continue
            z_val = float(z_raw)
            pt_geom: Any = None
            if item.get("type") == "Feature":
                if item.get("geometry") is not None:
                    glist = extract_geometries(item, allowed_kinds=("Point",))
                    if glist:
                        pt_geom = plane.project(glist[0])
            elif "geometry" in item and item["geometry"] is not None:
                glist = extract_geometries(item["geometry"], allowed_kinds=("Point",))
                if glist:
                    pt_geom = plane.project(glist[0])
            elif _num(merged.get("lon")) and _num(merged.get("lat")):
                pt_geom = plane.project(Point(float(merged["lon"]), float(merged["lat"])))
            elif _num(merged.get("x")) and _num(merged.get("y")):
                pt_geom = plane.project(Point(float(merged["x"]), float(merged["y"])))
            if pt_geom is not None:
                pts_xy.append((float(pt_geom.x), float(pt_geom.y)))
                pts_z.append(z_val)

        # Deduplicate coincident (x, y) coordinates (averaging z_m) to prevent QhullError
        grouped_pts: dict[tuple[float, float], list[float]] = {}
        for (px, py), zv in zip(pts_xy, pts_z, strict=True):
            grouped_pts.setdefault((round(px, 6), round(py, 6)), []).append(zv)
        if len(grouped_pts) < 3:
            return None

        uniq_xy = list(grouped_pts.keys())
        uniq_z = [sum(zs) / float(len(zs)) for zs in grouped_pts.values()]

        target_cell = max(2.0, max(span_x, span_y) / 36.0)
        ncols = max(8, min(MAX_DEM_GRID_DIM, int(math.ceil(span_x / target_cell))))
        nrows = max(8, min(MAX_DEM_GRID_DIM, int(math.ceil(span_y / target_cell))))
        dx = span_x / float(ncols)
        dy = span_y / float(nrows)
        xs = minx + (np.arange(ncols) + 0.5) * dx
        ys = maxy - (np.arange(nrows) + 0.5) * dy
        xx, yy = np.meshgrid(xs, ys)

        xy_arr = np.asarray(uniq_xy, dtype=np.float64)
        z_arr = np.asarray(uniq_z, dtype=np.float64)
        z_near = griddata(xy_arr, z_arr, (xx, yy), method="nearest")
        try:
            z_lin = griddata(xy_arr, z_arr, (xx, yy), method="linear")
            z_interp = np.where(np.isfinite(z_lin), z_lin, z_near)
        except QhullError:
            z_interp = z_near
        arr = z_interp.astype(np.float64)
        _, _, _, _, parcel_mask = _compute_parcel_dem_mask(arr, minx, maxy, dx, dy, parcel_proj)
        if not parcel_mask.any():
            return None
        return {
            "z": arr,
            "minx": minx,
            "miny": miny,
            "maxx": maxx,
            "maxy": maxy,
            "dx": dx,
            "dy": dy,
            "source": "elevation_points",
        }

    return None


def _compute_horn_slope_pct(z: np.ndarray, dx: float, dy: float) -> np.ndarray:
    """Compute Horn 3x3 terrain slope (%) across a 2D elevation array with edge padding."""
    finite = np.isfinite(z)
    fill_val = float(np.nanmedian(z)) if finite.any() else 0.0
    zp = np.pad(np.where(finite, z, fill_val), 1, mode="edge")
    nw, n, ne = zp[:-2, :-2], zp[:-2, 1:-1], zp[:-2, 2:]
    w, e = zp[1:-1, :-2], zp[1:-1, 2:]
    sw, s, se = zp[2:, :-2], zp[2:, 1:-1], zp[2:, 2:]
    dz_dx = ((ne + 2.0 * e + se) - (nw + 2.0 * w + sw)) / (8.0 * max(1e-6, dx))
    dz_dy = ((sw + 2.0 * s + se) - (nw + 2.0 * n + ne)) / (8.0 * max(1e-6, dy))
    slope = np.hypot(dz_dx, dz_dy) * 100.0
    return np.where(finite, slope, np.nan)


def _priority_flood_pond_depth(z: np.ndarray, valid_mask: np.ndarray) -> np.ndarray:
    """Exact Barnes Priority-Flood depression filling returning ponding depth (m) per cell."""
    rust_pond = rust_priority_flood_pond_depth(z, valid_mask)
    if rust_pond is not None:
        return rust_pond

    nrows, ncols = z.shape
    filled = np.full_like(z, np.nan, dtype=np.float64)
    visited = np.zeros((nrows, ncols), dtype=bool)
    heap: list[tuple[float, int, int]] = []

    for r in range(nrows):
        for c in range(ncols):
            if not valid_mask[r, c]:
                continue
            on_border = r == 0 or r == nrows - 1 or c == 0 or c == ncols - 1
            if not on_border:
                for dr, dc in _D8_OFFSETS:
                    if not valid_mask[r + dr, c + dc]:
                        on_border = True
                        break
            if on_border:
                elev = float(z[r, c])
                filled[r, c] = elev
                visited[r, c] = True
                heapq.heappush(heap, (elev, r, c))

    while heap:
        elev, r, c = heapq.heappop(heap)
        for dr, dc in _D8_OFFSETS:
            nr, nc = r + dr, c + dc
            if 0 <= nr < nrows and 0 <= nc < ncols and valid_mask[nr, nc] and not visited[nr, nc]:
                visited[nr, nc] = True
                n_elev = max(float(z[nr, nc]), elev)
                filled[nr, nc] = n_elev
                heapq.heappush(heap, (n_elev, nr, nc))

    pond = np.where(valid_mask & np.isfinite(filled), np.maximum(0.0, filled - z), 0.0)
    return pond


def _analyze_d8_surface(
    dem: dict[str, Any],
    parcel_proj: Any,
    imperv_union: Any | None,
    plane: Any,
) -> dict[str, Any]:
    """Run D8 steepest-descent flow routing, flow accumulation, and sink inundation detection."""
    z: np.ndarray = dem["z"]
    nrows, ncols = z.shape
    minx, maxy = float(dem["minx"]), float(dem["maxy"])
    dx, dy = float(dem["dx"]), float(dem["dy"])
    cell_area = dx * dy

    xs, ys, xx, yy, parcel_mask = _compute_parcel_dem_mask(z, minx, maxy, dx, dy, parcel_proj)
    finite_mask = np.isfinite(z)
    if not parcel_mask.any():
        raise ValueError("DEM 栅格未覆盖当前地块范围。")

    imperv_mask = (
        parcel_mask & contains_xy(imperv_union, xx, yy)
        if imperv_union is not None and not imperv_union.is_empty
        else np.zeros((nrows, ncols), dtype=bool)
    )

    slope_pct_grid = _compute_horn_slope_pct(z, dx, dy)
    pond_depth = _priority_flood_pond_depth(z, finite_mask)

    # Collect parcel cells sorted descending by elevation (reused for runoff flow path tracing)
    pr_rows, pr_cols = np.nonzero(parcel_mask)
    active_coords = [
        (float(z[r, c]), r, c)
        for r, c in zip(pr_rows.tolist(), pr_cols.tolist(), strict=True)
    ]
    active_coords.sort(key=lambda t: (-t[0], t[1], t[2]))

    # 1 & 2. D8 steepest-descent receiver + O(N log N) flow accumulation (Rust fast path + Python fallback)
    rust_d8 = rust_d8_flow_routing(z, finite_mask, parcel_mask, dx, dy)
    if rust_d8 is not None:
        rec_r, rec_c, flow_acc = rust_d8
    else:
        step_dists = [math.hypot(dr * dy, dc * dx) for dr, dc in _D8_OFFSETS]
        rec_r = np.full((nrows, ncols), -1, dtype=np.int32)
        rec_c = np.full((nrows, ncols), -1, dtype=np.int32)

        for r in range(nrows):
            for c in range(ncols):
                if not finite_mask[r, c]:
                    continue
                zc = float(z[r, c])
                best_slope = 0.0
                br, bc = -1, -1
                for (dr, dc), dstep in zip(_D8_OFFSETS, step_dists, strict=True):
                    nr, nc = r + dr, c + dc
                    if 0 <= nr < nrows and 0 <= nc < ncols and finite_mask[nr, nc]:
                        dz = zc - float(z[nr, nc])
                        if dz > 1e-9:
                            slp = dz / dstep
                            if slp > best_slope:
                                best_slope = slp
                                br, bc = nr, nc
                rec_r[r, c] = br
                rec_c[r, c] = bc

        flow_acc = np.where(parcel_mask, 1.0, 0.0)
        for _, r, c in active_coords:
            nr, nc = int(rec_r[r, c]), int(rec_c[r, c])
            if nr >= 0 and nc >= 0:
                flow_acc[nr, nc] += flow_acc[r, c]

    n_parcel_cells = max(1, int(parcel_mask.sum()))
    parcel_z_vals = z[parcel_mask]
    low_z_q20 = float(np.percentile(parcel_z_vals, 20.0))

    # 3. Inundation hotspots: topographic depressions (pond_depth >= 0.05m, incl. flat-bottom centers)
    #    OR low impermeable high-acc pockets
    sink_mask = parcel_mask & (pond_depth >= 0.05)
    high_acc_thresh = max(5.0, 0.08 * n_parcel_cells)
    pocket_mask = (
        parcel_mask
        & imperv_mask
        & (z <= low_z_q20 + 0.05)
        & (flow_acc >= high_acc_thresh)
        & (rec_r < 0)
    )
    hotspot_mask = sink_mask | pocket_mask

    # Connected components (8-connected BFS) for clean hotspot polygons
    visited_hs = np.zeros((nrows, ncols), dtype=bool)
    raw_hotspots: list[dict[str, Any]] = []
    parcel_area_m2 = float(parcel_proj.area)

    for r in range(nrows):
        for c in range(ncols):
            if not hotspot_mask[r, c] or visited_hs[r, c]:
                continue
            comp: list[tuple[int, int]] = []
            q: deque[tuple[int, int]] = deque([(r, c)])
            visited_hs[r, c] = True
            while q:
                cr, cc = q.popleft()
                comp.append((cr, cc))
                for dr, dc in _D8_OFFSETS:
                    nr, nc = cr + dr, cc + dc
                    if 0 <= nr < nrows and 0 <= nc < ncols and hotspot_mask[nr, nc] and not visited_hs[nr, nc]:
                        visited_hs[nr, nc] = True
                        q.append((nr, nc))

            cell_boxes = [
                box(minx + cc * dx, maxy - (cr + 1) * dy, minx + (cc + 1) * dx, maxy - cr * dy)
                for cr, cc in comp
            ]
            poly = _extract_polygonal(unary_union(cell_boxes).intersection(parcel_proj))
            if poly is None:
                poly = unary_union(cell_boxes)

            max_depth = max(float(pond_depth[cr, cc]) for cr, cc in comp)
            pond_vol = sum(float(pond_depth[cr, cc]) * cell_area for cr, cc in comp)
            max_acc = max(float(flow_acc[cr, cc]) for cr, cc in comp)
            drainage_area = max_acc * cell_area
            imp_ratio = sum(1 for cr, cc in comp if imperv_mask[cr, cc]) / float(len(comp))
            mean_z = sum(float(z[cr, cc]) for cr, cc in comp) / float(len(comp))
            kind = "topographic_sink" if max_depth >= 0.05 else "impermeable_accumulation_pocket"

            if max_depth >= 0.30 or (drainage_area >= 0.25 * parcel_area_m2 and imp_ratio >= 0.5):
                severity = "high"
            elif max_depth >= 0.10 or max_acc >= high_acc_thresh:
                severity = "medium"
            else:
                severity = "low"

            raw_hotspots.append({
                "kind": kind,
                "severity": severity,
                "max_pond_depth_m": round(max_depth, 3),
                "pond_volume_m3": round(pond_vol, 2),
                "area_m2": round(float(poly.area), 2),
                "drainage_area_m2": round(drainage_area, 2),
                "impervious_ratio": round(imp_ratio, 3),
                "mean_elevation_m": round(mean_z, 3),
                "geom_proj": poly,
            })

    raw_hotspots.sort(key=lambda h: (-h["pond_volume_m3"], -h["max_pond_depth_m"], -h["drainage_area_m2"]))
    hotspots: list[dict[str, Any]] = []
    for idx, hs in enumerate(raw_hotspots[:12], start=1):
        geom_out = safe_geojson_output(plane, hs["geom_proj"])
        hotspots.append({
            "hotspot_id": f"hs_{idx}",
            "kind": hs["kind"],
            "severity": hs["severity"],
            "max_pond_depth_m": hs["max_pond_depth_m"],
            "pond_volume_m3": hs["pond_volume_m3"],
            "area_m2": hs["area_m2"],
            "drainage_area_m2": hs["drainage_area_m2"],
            "impervious_ratio": hs["impervious_ratio"],
            "mean_elevation_m": hs["mean_elevation_m"],
            "geometry": geom_out,
        })

    # 4. Trace top D8 runoff flow paths (LineStrings) from upper ridge headwaters
    flow_paths: list[dict[str, Any]] = []
    used_starts: set[tuple[int, int]] = set()
    # Select evenly spaced high-elevation parcel cells that flow downstream >= 2 steps
    stride = max(1, len(active_coords) // 24)
    candidate_starts = active_coords[::stride][:24]
    seen_traces: set[tuple[tuple[int, int], tuple[int, int]]] = set()

    for _, sr, sc in candidate_starts:
        if (sr, sc) in used_starts or rec_r[sr, sc] < 0:
            continue
        path_cells: list[tuple[int, int]] = [(sr, sc)]
        visited_path = {(sr, sc)}
        cr, cc = sr, sc
        while len(path_cells) < nrows * ncols:
            nr, nc = int(rec_r[cr, cc]), int(rec_c[cr, cc])
            if nr < 0 or nc < 0 or (nr, nc) in visited_path:
                break
            visited_path.add((nr, nc))
            path_cells.append((nr, nc))
            cr, cc = nr, nc
        if len(path_cells) < 3:
            continue
        sig = (path_cells[0], path_cells[-1])
        if sig in seen_traces:
            continue
        seen_traces.add(sig)
        used_starts.update(path_cells[:2])

        pts = [(float(xs[cc]), float(ys[cr])) for cr, cc in path_cells]
        line = LineString(pts)
        drop_m = max(0.0, float(z[path_cells[0][0], path_cells[0][1]]) - float(z[path_cells[-1][0], path_cells[-1][1]]))
        peak_acc = max(float(flow_acc[cr, cc]) for cr, cc in path_cells)
        flow_paths.append({
            "length_m": round(float(line.length), 2),
            "drop_m": round(drop_m, 3),
            "peak_accumulation_cells": round(peak_acc, 1),
            "geom_proj": line,
        })

    flow_paths.sort(key=lambda fp: (-fp["peak_accumulation_cells"], -fp["length_m"]))
    flow_path_out: list[dict[str, Any]] = []
    for idx, fp in enumerate(flow_paths[:8], start=1):
        geom_out = safe_geojson_output(plane, fp["geom_proj"])
        if geom_out is not None:
            flow_path_out.append({
                "path_id": f"fp_{idx}",
                "length_m": fp["length_m"],
                "drop_m": fp["drop_m"],
                "peak_accumulation_cells": fp["peak_accumulation_cells"],
                "geometry": geom_out,
            })

    return {
        "xs": xs,
        "ys": ys,
        "xx": xx,
        "yy": yy,
        "z": z,
        "slope_pct_grid": slope_pct_grid,
        "parcel_mask": parcel_mask,
        "hotspots": hotspots,
        "flow_paths": flow_path_out,
        "mean_slope_pct": round(float(np.nanmean(slope_pct_grid[parcel_mask])), 3),
        "mean_elevation_m": round(float(np.nanmean(parcel_z_vals)), 3),
    }


def _normalize_explicit_subcatchments(
    subcatchments: list[dict[str, Any]] | dict[str, Any] | None,
) -> list[dict[str, Any]] | None:
    """Normalize explicit subcatchments (dicts or GeoJSON Features/FeatureCollection) enforcing <= 16."""
    if subcatchments is None:
        return None
    if isinstance(subcatchments, dict) and subcatchments.get("type") == "FeatureCollection":
        raw_list = list(subcatchments.get("features") or [])
    elif isinstance(subcatchments, (list, tuple)):
        raw_list = list(subcatchments)
    else:
        raise ValueError("subcatchments 必须为列表或 FeatureCollection。")

    if not raw_list:
        return None
    if len(raw_list) > MAX_SUBCATCHMENTS:
        raise ValueError(f"TOO_MANY_SUBCATCHMENTS: 显式子汇水区数量 ({len(raw_list)}) 超过上限 {MAX_SUBCATCHMENTS}。")

    normalized: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_list, start=1):
        if not isinstance(raw, dict):
            raise ValueError("subcatchments 元素必须为对象字典。")
        props = raw.get("properties") if isinstance(raw.get("properties"), dict) else {}
        # Top-level fields take precedence over GeoJSON properties
        merged = {**props, **{k: v for k, v in raw.items() if k != "properties" and v is not None}}
        raw_geom = raw if raw.get("type") == "Feature" else (raw["geometry"] if "geometry" in raw else raw)
        geoms = extract_geometries(raw_geom, allowed_kinds=_POLY_KINDS)
        if not geoms:
            raise ValueError(f"subcatchments[{idx - 1}] 缺少有效面几何。")
        geom = _ensure_valid(unary_union(geoms)) if len(geoms) > 1 else geoms[0]

        sid = str(merged.get("id") or f"sub_{idx}").strip()[:48] or f"sub_{idx}"
        slope_raw = merged.get("slope_pct")
        imperv_raw = merged.get("imperv_pct")
        lid_overrides: dict[str, float] = {}
        for lid_key in ("bioretention_pct", "permeable_paving_pct", "green_roof_pct"):
            if merged.get(lid_key) is not None:
                lid_overrides[lid_key] = _parse_bounded_float(merged.get(lid_key), f"subcatchment.{lid_key}", 0.0, 100.0)

        normalized.append({
            "id": sid,
            "geom": geom,
            "explicit_slope_pct": float(slope_raw) if _num(slope_raw) and float(slope_raw) > 0.0 else None,
            "explicit_imperv_pct": float(imperv_raw) if _num(imperv_raw) and 0.0 <= float(imperv_raw) <= 100.0 else None,
            "lid_overrides": lid_overrides,
        })
    return normalized


def _partition_subcatchments(
    parcel_proj: Any,
    *,
    explicit_subcatchments: list[dict[str, Any]] | None,
    plane: Any,
    bldg_union: Any | None,
    road_union: Any | None,
    dem_analysis: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Build K in [2, 16] metric subcatchment descriptors with slope, elevation, and imperviousness."""
    parcel_area = float(parcel_proj.area)
    items: list[dict[str, Any]] = []

    if explicit_subcatchments:
        for raw in explicit_subcatchments:
            poly_proj = _extract_polygonal(plane.project(raw["geom"]))
            if poly_proj is None or float(poly_proj.area) <= 1.0:
                continue
            items.append({
                "id": raw["id"],
                "poly": poly_proj,
                "explicit_slope_pct": raw["explicit_slope_pct"],
                "explicit_imperv_pct": raw["explicit_imperv_pct"],
                "lid_overrides": dict(raw.get("lid_overrides") or {}),
            })
        # Enforce K in [2, 16]: split a single explicit polygon into 2 balanced halves preserving attributes
        if len(items) == 1:
            only = items[0]
            s_minx, s_miny, s_maxx, s_maxy = (float(v) for v in only["poly"].bounds)
            scx, scy = float(only["poly"].centroid.x), float(only["poly"].centroid.y)
            if (s_maxx - s_minx) >= (s_maxy - s_miny):
                halves = [box(s_minx, s_miny, scx, s_maxy), box(scx, s_miny, s_maxx, s_maxy)]
            else:
                halves = [box(s_minx, s_miny, s_maxx, scy), box(s_minx, scy, s_maxx, s_maxy)]
            split_items: list[dict[str, Any]] = []
            for h_idx, half in enumerate(halves, start=1):
                clipped = _extract_polygonal(only["poly"].intersection(half))
                if clipped is not None and float(clipped.area) > 1.0:
                    split_items.append({
                        "id": f"{only['id']}_{h_idx}",
                        "poly": clipped,
                        "explicit_slope_pct": only["explicit_slope_pct"],
                        "explicit_imperv_pct": only["explicit_imperv_pct"],
                        "lid_overrides": dict(only["lid_overrides"]),
                    })
            if len(split_items) >= MIN_SUBCATCHMENTS:
                items = split_items
    else:
        minx, miny, maxx, maxy = (float(v) for v in parcel_proj.bounds)
        span_x = max(1.0, maxx - minx)
        span_y = max(1.0, maxy - miny)
        aspect = span_x / span_y
        if parcel_area > 100_000.0:
            nx_div, ny_div = 3, 3
        elif aspect > 2.4:
            nx_div, ny_div = 4, 1
        elif aspect < 1.0 / 2.4:
            nx_div, ny_div = 1, 4
        else:
            nx_div, ny_div = 2, 2

        dx = span_x / float(nx_div)
        dy = span_y / float(ny_div)
        idx = 1
        for iy in range(ny_div):
            for ix in range(nx_div):
                tile = box(minx + ix * dx, miny + iy * dy, minx + (ix + 1) * dx, miny + (iy + 1) * dy)
                clipped = _extract_polygonal(parcel_proj.intersection(tile))
                if clipped is not None and float(clipped.area) >= max(25.0, 0.01 * parcel_area):
                    items.append({
                        "id": f"sub_{idx}",
                        "poly": clipped,
                        "explicit_slope_pct": None,
                        "explicit_imperv_pct": None,
                        "lid_overrides": {},
                    })
                    idx += 1

        # Guarantee at least 2 subcatchments for valid polygons
        if len(items) < MIN_SUBCATCHMENTS:
            items = []
            cx, cy = float(parcel_proj.centroid.x), float(parcel_proj.centroid.y)
            if span_x >= span_y:
                halves = [box(minx, miny, cx, maxy), box(cx, miny, maxx, maxy)]
            else:
                halves = [box(minx, miny, maxx, cy), box(minx, cy, maxx, maxy)]
            for idx, half in enumerate(halves, start=1):
                clipped = _extract_polygonal(parcel_proj.intersection(half))
                if clipped is not None and float(clipped.area) > 1.0:
                    items.append({
                        "id": f"sub_{idx}",
                        "poly": clipped,
                        "explicit_slope_pct": None,
                        "explicit_imperv_pct": None,
                        "lid_overrides": {},
                    })

    if not items:
        raise ValueError("无法从地块边界生成有效子汇水区。")

    # Enrich each subcatchment with exact imperviousness, slope, and elevation
    enriched: list[dict[str, Any]] = []
    for item in items:
        poly = item["poly"]
        area_m2 = float(poly.area)

        bldg_area = float(poly.intersection(bldg_union).area) if bldg_union is not None else 0.0
        if road_union is not None:
            road_only = road_union.difference(bldg_union) if bldg_union is not None else road_union
            road_area = float(poly.intersection(road_only).area) if not road_only.is_empty else 0.0
        else:
            road_area = 0.0

        bldg_frac = min(1.0, max(0.0, bldg_area / area_m2))
        road_frac = min(1.0 - bldg_frac, max(0.0, road_area / area_m2))

        if item["explicit_imperv_pct"] is not None:
            raw_imperv_pct = item["explicit_imperv_pct"]
            # Apportion building fraction conservatively when explicit imperv_pct is given
            if bldg_frac == 0.0 and road_frac == 0.0:
                bldg_frac = min(0.55, (raw_imperv_pct / 100.0) * 0.6)
        else:
            raw_imperv_pct = min(99.0, max(0.0, (bldg_frac + road_frac) * 100.0))

        mean_elev: float | None = None
        slope_pct = item["explicit_slope_pct"]
        if dem_analysis is not None:
            sub_mask = dem_analysis["parcel_mask"] & contains_xy(poly, dem_analysis["xx"], dem_analysis["yy"])
            if sub_mask.any():
                mean_elev = float(np.nanmean(dem_analysis["z"][sub_mask]))
                if slope_pct is None:
                    slope_pct = float(np.nanmean(dem_analysis["slope_pct_grid"][sub_mask]))
            else:
                mean_elev = float(dem_analysis["mean_elevation_m"])
                if slope_pct is None:
                    slope_pct = float(dem_analysis["mean_slope_pct"])

        if slope_pct is None or not math.isfinite(slope_pct):
            slope_pct = 0.5
        slope_pct = max(0.1, min(60.0, slope_pct))

        enriched.append({
            "id": item["id"],
            "poly": poly,
            "centroid": poly.centroid,
            "area_m2": area_m2,
            "area_ha": area_m2 / 10_000.0,
            "bldg_frac": bldg_frac,
            "road_frac": road_frac,
            "raw_imperv_pct": raw_imperv_pct,
            "slope_pct": slope_pct,
            "mean_elevation_m": mean_elev,
            "lid_overrides": item.get("lid_overrides") or {},
        })

    # Order upstream -> downstream by descending elevation (deterministic tie-break by id)
    enriched.sort(
        key=lambda s: (
            -(s["mean_elevation_m"] if s["mean_elevation_m"] is not None else 0.0),
            s["id"],
        )
    )
    return enriched


def _apply_lid_to_subcatchment(
    sub: dict[str, Any],
    *,
    bioretention_pct: float,
    permeable_paving_pct: float,
    green_roof_pct: float,
) -> dict[str, float]:
    """Compute effective imperviousness, SWMM depression storage, and LID retention volume."""
    raw_imperv = sub["raw_imperv_pct"] / 100.0
    bldg_frac = sub["bldg_frac"]
    open_frac = max(0.0, 1.0 - bldg_frac)

    bio = min(1.0, max(0.0, bioretention_pct / 100.0))
    perm = min(1.0, max(0.0, permeable_paving_pct / 100.0))
    green = min(1.0, max(0.0, green_roof_pct / 100.0))
    if bio + perm > 1.0:
        scale = 1.0 / (bio + perm)
        bio *= scale
        perm *= scale

    roof_reduction = bldg_frac * 0.55 * green
    ground_reduction = min(max(0.0, raw_imperv - roof_reduction), (0.75 * bio + 0.50 * perm) * max(open_frac, 0.25))
    eff_imperv = max(0.02, min(0.98, raw_imperv - roof_reduction - ground_reduction))

    # Physical retention capacity (m3): bioretention 220mm, permeable paving 80mm, green roof 45mm
    lid_storage_m3 = sub["area_m2"] * (
        bio * max(open_frac, 0.20) * 0.22
        + perm * max(open_frac, 0.20) * 0.08
        + green * max(bldg_frac, 0.10) * 0.045
    )

    dstore_imperv_mm = 1.5 + 8.0 * green * max(bldg_frac, 0.15)
    dstore_perv_mm = 4.5 + 35.0 * bio + 15.0 * perm
    pct_routed_perv = min(85.0, (bio * 220.0 + perm * 85.0))

    return {
        "eff_imperv_pct": round(eff_imperv * 100.0, 2),
        "lid_storage_m3": lid_storage_m3,
        "dstore_imperv_mm": round(dstore_imperv_mm, 2),
        "dstore_perv_mm": round(dstore_perv_mm, 2),
        "pct_routed_perv": round(pct_routed_perv, 1),
    }


def _build_design_hyetograph(design_storm_mm: float, storm_duration_hr: float) -> list[tuple[str, float]]:
    """Build a 15-minute triangular design storm hyetograph summing exactly to `design_storm_mm`."""
    dt_min = 15
    n_steps = max(2, int(math.ceil(storm_duration_hr * 60.0 / dt_min)))
    dt_hr = dt_min / 60.0
    peak_idx = max(0, min(n_steps - 1, int(round(0.4 * (n_steps - 1)))))
    weights: list[float] = []
    for i in range(n_steps):
        if i <= peak_idx:
            w = (i + 1) / float(peak_idx + 1)
        else:
            w = (n_steps - i) / float(max(1, n_steps - peak_idx))
        weights.append(max(0.15, w))
    w_sum = sum(weights)
    series: list[tuple[str, float]] = []
    for i, w in enumerate(weights):
        total_min = i * dt_min
        hh, mm = divmod(total_min, 60)
        intensity_mm_hr = (design_storm_mm * (w / w_sum)) / dt_hr
        series.append((f"{hh}:{mm:02d}", round(intensity_mm_hr, 3)))
    end_min = n_steps * dt_min
    eh, em = divmod(end_min, 60)
    series.append((f"{eh}:{em:02d}", 0.0))
    return series


def _run_pyswmm_multi_subcatchment(
    sub_models: list[dict[str, Any]],
    *,
    design_storm_mm: float,
    storm_duration_hr: float,
) -> dict[str, Any]:
    """Compile a 3-branch (PRE / POST / LID) multi-subcatchment SWMM5 network and execute via pyswmm."""
    import pyswmm

    start_dt = datetime(2026, 6, 1, 0, 0, 0)
    sim_hours = min(46.0, max(3.0, storm_duration_hr + 2.0))
    end_dt = start_dt + timedelta(hours=sim_hours)
    hyetograph = _build_design_hyetograph(design_storm_mm, storm_duration_hr)

    lines: list[str] = [
        "[TITLE]",
        "UltimateDESIGN L6-C Multi-Subcatchment Spatial Hydrology",
        "",
        "[OPTIONS]",
        "FLOW_UNITS           CMS",
        "INFILTRATION         HORTON",
        "FLOW_ROUTING         KINWAVE",
        f"START_DATE           {start_dt.strftime('%m/%d/%Y')}",
        f"START_TIME           {start_dt.strftime('%H:%M:%S')}",
        f"REPORT_START_DATE    {start_dt.strftime('%m/%d/%Y')}",
        f"REPORT_START_TIME    {start_dt.strftime('%H:%M:%S')}",
        f"END_DATE             {end_dt.strftime('%m/%d/%Y')}",
        f"END_TIME             {end_dt.strftime('%H:%M:%S')}",
        "WET_STEP             00:02:00",
        "DRY_STEP             00:10:00",
        "ROUTING_STEP         00:01:00",
        "",
        "[RAINGAGES]",
        "RG1              INTENSITY 0:15     1.0      TIMESERIES TS1",
        "",
    ]

    sub_lines: list[str] = ["[SUBCATCHMENTS]"]
    subarea_lines: list[str] = ["[SUBAREAS]"]
    infil_lines: list[str] = ["[INFILTRATION]"]
    junc_lines: list[str] = ["[JUNCTIONS]"]
    out_lines: list[str] = ["[OUTFALLS]"]
    cond_lines: list[str] = ["[CONDUITS]"]
    xsec_lines: list[str] = ["[XSECTIONS]"]

    n_subs = len(sub_models)
    total_area_ha = sum(max(0.05, sm["area_ha"]) for sm in sub_models)
    conduit_diam_m = max(1.5, min(6.0, math.sqrt(max(total_area_ha, 0.01)) * 0.6))
    junc_max_depth_m = max(4.0, round(conduit_diam_m + 1.5, 2))
    inv_step_m = max(1.2, round(conduit_diam_m * 0.4, 2))
    branches = ("PRE", "POST", "LID")

    for br in branches:
        out_name = f"O_{br}"
        out_lines.append(f"{out_name:<16} 0.00       FREE")
        for idx, sm in enumerate(sub_models):
            s_name = f"{br}_S{idx + 1}"
            j_name = f"{br}_J{idx + 1}"
            inv_elev = round((n_subs - idx) * inv_step_m, 2)
            junc_lines.append(f"{j_name:<16} {inv_elev:<10.2f} {junc_max_depth_m:<10.2f} 0          0          0")

            area_ha = max(0.05, sm["area_ha"])
            width_m = max(10.0, math.sqrt(sm["area_m2"]))
            slope_pct = max(0.2, sm["slope_pct"])

            if br == "PRE":
                imp = 5.0
                d_imp, d_perv = 1.5, 5.0
                route_tail = "OUTLET"
            elif br == "POST":
                imp = max(1.0, min(99.0, sm["raw_imperv_pct"]))
                d_imp, d_perv = 1.5, 4.5
                route_tail = "OUTLET"
            else:
                imp = max(1.0, min(99.0, sm["eff_imperv_pct"]))
                d_imp = sm["dstore_imperv_mm"]
                d_perv = sm["dstore_perv_mm"]
                if sm["pct_routed_perv"] >= 1.0:
                    route_tail = f"PERVIOUS   {sm['pct_routed_perv']:.1f}"
                else:
                    route_tail = "OUTLET"

            sub_lines.append(
                f"{s_name:<16} RG1              {j_name:<16} {area_ha:<8.4f} {imp:<7.2f} {width_m:<8.2f} {slope_pct:<7.3f} 0"
            )
            subarea_lines.append(
                f"{s_name:<16} 0.015      0.15       {d_imp:<8.2f} {d_perv:<8.2f} 25         {route_tail}"
            )
            infil_lines.append(f"{s_name:<16} 55.0       6.0        4.0        7          0")

            to_node = f"{br}_J{idx + 2}" if idx < n_subs - 1 else out_name
            if idx < n_subs - 1:
                c_len = max(25.0, float(sm["centroid"].distance(sub_models[idx + 1]["centroid"])))
            else:
                c_len = 35.0
            c_name = f"{br}_C{idx + 1}"
            cond_lines.append(
                f"{c_name:<16} {j_name:<16} {to_node:<16} {c_len:<8.2f} 0.013      0          0          0          0"
            )
            xsec_lines.append(f"{c_name:<16} CIRCULAR         {conduit_diam_m:<10.2f} 0          0          0          1")

    ts_lines = ["[TIMESERIES]"]
    for t_str, val in hyetograph:
        ts_lines.append(f"TS1              {t_str:<10} {val:.3f}")

    inp_text = "\n".join([
        *lines,
        *sub_lines,
        "",
        *subarea_lines,
        "",
        *infil_lines,
        "",
        *junc_lines,
        "",
        *out_lines,
        "",
        *cond_lines,
        "",
        *xsec_lines,
        "",
        *ts_lines,
        "",
    ])

    peaks = {"PRE": 0.0, "POST": 0.0, "LID": 0.0}
    runoff_vol_m3 = {"PRE": 0.0, "POST": 0.0, "LID": 0.0}
    per_sub_post_peak: list[float] = [0.0] * n_subs
    per_sub_lid_peak: list[float] = [0.0] * n_subs

    with tempfile.TemporaryDirectory(prefix="ud_l6c_swmm_") as td:
        inp_path = Path(td) / "l6c_multi_subcatchment.inp"
        inp_path.write_text(inp_text, encoding="utf-8")
        with pyswmm.Simulation(str(inp_path)) as sim:
            nodes = pyswmm.Nodes(sim)
            subs = pyswmm.Subcatchments(sim)
            outfalls = {br: nodes[f"O_{br}"] for br in branches}
            post_subs = [subs[f"POST_S{i + 1}"] for i in range(n_subs)]
            lid_subs = [subs[f"LID_S{i + 1}"] for i in range(n_subs)]

            prev_time: datetime | None = None
            for _step in sim:
                cur_time = sim.current_time
                dt_s = (cur_time - prev_time).total_seconds() if prev_time is not None else 0.0
                prev_time = cur_time
                for br in branches:
                    q = max(0.0, float(outfalls[br].total_inflow))
                    if q > peaks[br]:
                        peaks[br] = q
                    if dt_s > 0.0:
                        runoff_vol_m3[br] += q * dt_s
                for i in range(n_subs):
                    q_post = max(0.0, float(post_subs[i].runoff))
                    q_lid = max(0.0, float(lid_subs[i].runoff))
                    if q_post > per_sub_post_peak[i]:
                        per_sub_post_peak[i] = q_post
                    if q_lid > per_sub_lid_peak[i]:
                        per_sub_lid_peak[i] = q_lid

    return {
        "pre_dev_peak_m3_s": peaks["PRE"],
        "post_dev_peak_m3_s": peaks["POST"],
        "lid_mitigated_peak_m3_s": peaks["LID"],
        "pre_dev_runoff_m3": runoff_vol_m3["PRE"],
        "post_dev_runoff_m3": runoff_vol_m3["POST"],
        "lid_mitigated_runoff_m3": runoff_vol_m3["LID"],
        "per_sub_post_peak_m3_s": per_sub_post_peak,
        "per_sub_lid_peak_m3_s": per_sub_lid_peak,
    }


def _run_scs_cn_rational_fallback(
    sub_models: list[dict[str, Any]],
    *,
    design_storm_mm: float,
    storm_duration_hr: float,
) -> dict[str, Any]:
    """Deterministic multi-subcatchment SCS-CN + Rational routing fallback when pyswmm fails."""
    peak_intensity_mm_hr = (design_storm_mm / max(0.25, storm_duration_hr)) * 1.65

    def _eval_branch(mode: str) -> tuple[float, float, list[float]]:
        total_runoff = 0.0
        sub_peaks: list[float] = []
        for idx, sm in enumerate(sub_models):
            if mode == "PRE":
                f_imp = 0.05
                extra_abs = 0.0
            elif mode == "POST":
                f_imp = sm["raw_imperv_pct"] / 100.0
                extra_abs = 0.0
            else:
                f_imp = sm["eff_imperv_pct"] / 100.0
                extra_abs = sm["lid_storage_m3"] / max(1.0, sm["area_m2"]) * 1000.0 * 0.35

            cn = 98.0 * f_imp + 68.0 * (1.0 - f_imp)
            s_mm = max(1.0, 25400.0 / cn - 254.0)
            ia_mm = 0.2 * s_mm + extra_abs
            if design_storm_mm > ia_mm:
                q_mm = ((design_storm_mm - ia_mm) ** 2) / (design_storm_mm - ia_mm + s_mm)
            else:
                q_mm = 0.0
            total_runoff += (q_mm / 1000.0) * sm["area_m2"]

            # Rational peak with slight routing attenuation factor for upstream subcatchments
            c_runoff = max(0.10, min(0.92, 0.85 * f_imp + 0.15 * (1.0 - f_imp)))
            if mode == "LID":
                c_runoff *= max(0.35, 1.0 - min(0.55, extra_abs / max(10.0, design_storm_mm)))
            lag_atten = max(0.75, 1.0 - 0.03 * idx)
            qp = c_runoff * peak_intensity_mm_hr * sm["area_m2"] / 3_600_000.0 * lag_atten
            sub_peaks.append(qp)
        return sum(sub_peaks), total_runoff, sub_peaks

    pre_p, pre_v, _ = _eval_branch("PRE")
    post_p, post_v, post_subs = _eval_branch("POST")
    lid_p, lid_v, lid_subs = _eval_branch("LID")

    return {
        "pre_dev_peak_m3_s": pre_p,
        "post_dev_peak_m3_s": post_p,
        "lid_mitigated_peak_m3_s": lid_p,
        "pre_dev_runoff_m3": pre_v,
        "post_dev_runoff_m3": post_v,
        "lid_mitigated_runoff_m3": lid_v,
        "per_sub_post_peak_m3_s": post_subs,
        "per_sub_lid_peak_m3_s": lid_subs,
    }


def solve_spatial_sponge_hydrology(
    parcel_boundary: Any,
    *,
    buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
    roads: list[dict[str, Any]] | dict[str, Any] | None = None,
    dem_path: str | Path | None = None,
    elevation_points: list[dict[str, Any]] | dict[str, Any] | None = None,
    dem_grid: dict[str, Any] | None = None,
    subcatchments: list[dict[str, Any]] | dict[str, Any] | None = None,
    lid_ratios: dict[str, Any] | None = None,
    design_storm_mm: float = 80.0,
    storm_duration_hr: float = 2.0,
    target_control_rate_pct: float = 75.0,
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
    allowed_root: str | Path | None = None,
) -> dict[str, Any]:
    """Multi-subcatchment DEM D8 hydrology, sink inundation hotspots, and PySWMM5 runoff routing."""
    storm_mm = _parse_bounded_float(design_storm_mm, "design_storm_mm", 1.0, 2000.0)
    duration_hr = _parse_bounded_float(storm_duration_hr, "storm_duration_hr", 0.25, 46.0)
    target_pct = _parse_bounded_float(target_control_rate_pct, "target_control_rate_pct", 1.0, 99.0)
    norm_crs = _normalize_analysis_crs(analysis_crs)

    lid_src = lid_ratios if isinstance(lid_ratios, dict) else {}
    bio_pct = _parse_bounded_float(lid_src.get("bioretention_pct"), "bioretention_pct", 0.0, 100.0, default=0.0)
    perm_pct = _parse_bounded_float(lid_src.get("permeable_paving_pct"), "permeable_paving_pct", 0.0, 100.0, default=0.0)
    green_pct = _parse_bounded_float(lid_src.get("green_roof_pct"), "green_roof_pct", 0.0, 100.0, default=0.0)

    if parcel_boundary is None:
        return {
            "operator_rev": SPATIAL_HYDROLOGY_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "reason_code": "MISSING_PARCEL_BOUNDARY",
            "missing_inputs": ["parcel_boundary"],
            "engine_backend": None,
            "subcatchment_count": 0,
            "subcatchments": [],
            "annual_runoff_control_rate_pct": None,
            "target_control_rate_pct": round(target_pct, 2),
            "pre_dev_peak_discharge_m3_s": None,
            "post_dev_peak_discharge_m3_s": None,
            "lid_mitigated_peak_discharge_m3_s": None,
            "required_detention_storage_m3": None,
            "inundation_hotspots": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    raw_parcel = (
        parcel_boundary["geometry"]
        if isinstance(parcel_boundary, dict)
        and parcel_boundary.get("type") != "Feature"
        and "geometry" in parcel_boundary
        else parcel_boundary
    )
    parcel_geoms = extract_geometries(raw_parcel, allowed_kinds=_POLY_KINDS)
    parcel_raw = _extract_polygonal(unary_union(parcel_geoms))
    if parcel_raw is None:
        raise ValueError("INVALID_PARCEL_BOUNDARY")

    bldg_items = _extract_feature_items(buildings, allowed_kinds=_POLY_KINDS, default_prefix="bldg")
    road_items = _extract_feature_items(
        roads,
        allowed_kinds=("LineString", "MultiLineString", "Polygon", "MultiPolygon"),
        default_prefix="road",
    )
    norm_subcatchments = _normalize_explicit_subcatchments(subcatchments)

    plane_geoms = [
        parcel_raw,
        *(b["geom"] for b in bldg_items),
        *(r["geom"] for r in road_items),
        *((sc["geom"] for sc in norm_subcatchments) if norm_subcatchments else ()),
    ]
    plane = build_analysis_plane(plane_geoms, crs=crs, analysis_crs=norm_crs)
    crs_str = plane.dst.to_string()
    parcel_proj = _extract_polygonal(plane.project(parcel_raw))
    if parcel_proj is None or float(parcel_proj.area) <= 1.0:
        raise ValueError("INVALID_PARCEL_BOUNDARY")

    # Build metric DEM if provided (validates parcel overlap, path traversal, and NaN holes)
    dem = _build_metric_dem_grid(
        parcel_proj,
        plane,
        dem_path=dem_path,
        elevation_points=elevation_points,
        dem_grid=dem_grid,
        allowed_root=allowed_root,
    )

    has_explicit_slopes = bool(
        norm_subcatchments
        and all(sc["explicit_slope_pct"] is not None for sc in norm_subcatchments)
    )

    # Strict C3 honesty: no terrain AND no explicit subcatchment slopes -> insufficient_data
    if dem is None and not has_explicit_slopes:
        return {
            "operator_rev": SPATIAL_HYDROLOGY_REV,
            "analysis_crs": crs_str,
            "status": "insufficient_data",
            "reason_code": "MISSING_DEM_OR_SUBCATCHMENTS",
            "missing_inputs": ["dem_or_subcatchment_slopes"],
            "engine_backend": None,
            "subcatchment_count": 0,
            "subcatchments": [],
            "annual_runoff_control_rate_pct": None,
            "target_control_rate_pct": round(target_pct, 2),
            "pre_dev_peak_discharge_m3_s": None,
            "post_dev_peak_discharge_m3_s": None,
            "lid_mitigated_peak_discharge_m3_s": None,
            "required_detention_storage_m3": None,
            "inundation_hotspots": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    # Project buildings & roads (buffer line roads to 6m half-width carriageway)
    bldg_polys = [p for b in bldg_items if (p := _extract_polygonal(plane.project(b["geom"]))) is not None]
    bldg_union = _extract_polygonal(unary_union(bldg_polys)) if bldg_polys else None

    road_polys: list[Any] = []
    for r in road_items:
        rg = plane.project(r["geom"])
        if rg.geom_type in ("LineString", "MultiLineString"):
            rw = float(r["props"].get("width_m")) if _num(r["props"].get("width_m")) else 10.0
            rg = rg.buffer(max(2.0, rw * 0.5))
        rp = _extract_polygonal(rg)
        if rp is not None:
            road_polys.append(rp)
    road_union = _extract_polygonal(unary_union(road_polys)) if road_polys else None

    imperv_parts = [g for g in (bldg_union, road_union) if g is not None]
    imperv_union = _extract_polygonal(unary_union(imperv_parts)) if imperv_parts else None

    # D8 terrain hydrology (when DEM is available)
    dem_analysis = _analyze_d8_surface(dem, parcel_proj, imperv_union, plane) if dem is not None else None

    # Spatial subcatchments + LID parameters
    sub_models = _partition_subcatchments(
        parcel_proj,
        explicit_subcatchments=norm_subcatchments,
        plane=plane,
        bldg_union=bldg_union,
        road_union=road_union,
        dem_analysis=dem_analysis,
    )
    for sm in sub_models:
        ov = sm.get("lid_overrides") or {}
        lid_info = _apply_lid_to_subcatchment(
            sm,
            bioretention_pct=float(ov.get("bioretention_pct", bio_pct)),
            permeable_paving_pct=float(ov.get("permeable_paving_pct", perm_pct)),
            green_roof_pct=float(ov.get("green_roof_pct", green_pct)),
        )
        sm.update(lid_info)

    # Execute real PySWMM5 multi-subcatchment simulation with deterministic SCS-CN fallback
    engine_backend = "pyswmm_multi_subcatchment"
    fallback_reason: str | None = None
    try:
        sim_out = _run_pyswmm_multi_subcatchment(
            sub_models,
            design_storm_mm=storm_mm,
            storm_duration_hr=duration_hr,
        )
    except Exception as exc:
        engine_backend = "builtin_scs_cn_routing"
        fallback_reason = str(exc)[:240]
        sim_out = _run_scs_cn_rational_fallback(
            sub_models,
            design_storm_mm=storm_mm,
            storm_duration_hr=duration_hr,
        )

    # GB/T 51345 annual total runoff volume control rate & detention volume
    total_area_m2 = sum(sm["area_m2"] for sm in sub_models)
    control_rain_mm = min(storm_mm, 32.0)
    control_rain_vol_m3 = total_area_m2 * (control_rain_mm / 1000.0)
    total_lid_storage_m3 = sum(sm["lid_storage_m3"] for sm in sub_models)

    weighted_eff_imperv = sum(sm["area_m2"] * (sm["eff_imperv_pct"] / 100.0) for sm in sub_models) / max(1.0, total_area_m2)
    weighted_raw_imperv = sum(sm["area_m2"] * (sm["raw_imperv_pct"] / 100.0) for sm in sub_models) / max(1.0, total_area_m2)
    psi_lid = max(0.10, min(0.92, 0.85 * weighted_eff_imperv + 0.15 * (1.0 - weighted_eff_imperv)))

    # Volume balance on design annual-capture rainfall incorporating LID retention
    direct_runoff_ctrl_m3 = control_rain_vol_m3 * psi_lid
    # Realistic interception fraction (up to 78% of surface runoff routed into LID storage cells)
    lid_captured_extra_m3 = min(direct_runoff_ctrl_m3 * 0.78, total_lid_storage_m3)
    net_ctrl_runoff_m3 = max(0.0, direct_runoff_ctrl_m3 - lid_captured_extra_m3)
    control_rate_pct = round(
        max(0.0, min(98.5, ((control_rain_vol_m3 - net_ctrl_runoff_m3) / max(1e-6, control_rain_vol_m3)) * 100.0)),
        2,
    )

    # Required supplementary detention tank volume (to satisfy control target + storm peak shaving)
    target_allowed_runoff_m3 = control_rain_vol_m3 * (1.0 - target_pct / 100.0)
    control_deficit_m3 = max(0.0, net_ctrl_runoff_m3 - target_allowed_runoff_m3)
    storm_excess_m3 = max(0.0, sim_out["lid_mitigated_runoff_m3"] - sim_out["pre_dev_runoff_m3"])
    required_detention_m3 = round(max(control_deficit_m3, 0.35 * storm_excess_m3), 2)

    # Evaluate inundation hotspots & LID mitigation coverage
    hotspots: list[dict[str, Any]] = []
    if dem_analysis is not None:
        total_pond_vol = sum(h["pond_volume_m3"] for h in dem_analysis["hotspots"])
        for h in dem_analysis["hotspots"]:
            mitigated_flag = bool(
                bio_pct >= 15.0 and total_lid_storage_m3 >= max(total_pond_vol, 1.0) and h["max_pond_depth_m"] < 0.35
            )
            hotspots.append({**h, "mitigated_by_lid": mitigated_flag})

    unmitigated_severe_hotspots = [h for h in hotspots if h["severity"] == "high" and not h["mitigated_by_lid"]]

    if control_rate_pct < target_pct - 1e-6:
        status = "blocked"
        reason_code = "RUNOFF_CONTROL_BELOW_TARGET"
    elif unmitigated_severe_hotspots:
        status = "blocked"
        reason_code = "INUNDATION_HOTSPOT_RISK"
    else:
        status = "ok"
        reason_code = "OK"

    # Build overlay GeoJSON (`inundation_hotspot` + `runoff_flow_path`)
    overlay_features: list[dict[str, Any]] = []
    for hs in hotspots:
        if hs.get("geometry") is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": hs["geometry"],
                "properties": {
                    "layer": "inundation_hotspot",
                    "hotspot_id": hs["hotspot_id"],
                    "kind": hs["kind"],
                    "severity": hs["severity"],
                    "max_pond_depth_m": hs["max_pond_depth_m"],
                    "pond_volume_m3": hs["pond_volume_m3"],
                    "drainage_area_m2": hs["drainage_area_m2"],
                    "mitigated_by_lid": hs["mitigated_by_lid"],
                },
            })
    if dem_analysis is not None:
        for fp in dem_analysis["flow_paths"]:
            overlay_features.append({
                "type": "Feature",
                "geometry": fp["geometry"],
                "properties": {
                    "layer": "runoff_flow_path",
                    "path_id": fp["path_id"],
                    "length_m": fp["length_m"],
                    "drop_m": fp["drop_m"],
                    "peak_accumulation_cells": fp["peak_accumulation_cells"],
                },
            })

    subcatchment_summary = [
        {
            "id": sm["id"],
            "area_m2": round(sm["area_m2"], 2),
            "area_ha": round(sm["area_ha"], 4),
            "slope_pct": round(sm["slope_pct"], 3),
            "mean_elevation_m": round(sm["mean_elevation_m"], 3) if sm["mean_elevation_m"] is not None else None,
            "raw_imperv_pct": round(sm["raw_imperv_pct"], 2),
            "effective_imperv_pct": round(sm["eff_imperv_pct"], 2),
            "lid_storage_m3": round(sm["lid_storage_m3"], 2),
            "post_dev_peak_m3_s": round(sim_out["per_sub_post_peak_m3_s"][idx], 5),
            "lid_mitigated_peak_m3_s": round(sim_out["per_sub_lid_peak_m3_s"][idx], 5),
        }
        for idx, sm in enumerate(sub_models)
    ]

    return {
        "operator_rev": SPATIAL_HYDROLOGY_REV,
        "analysis_crs": crs_str,
        "status": status,
        "reason_code": reason_code,
        "missing_inputs": [],
        "engine_backend": engine_backend,
        "fallback_reason": fallback_reason,
        "terrain_source": dem["source"] if dem is not None else "explicit_subcatchment_slopes",
        "site_area_m2": round(total_area_m2, 2),
        "design_storm_mm": round(storm_mm, 2),
        "storm_duration_hr": round(duration_hr, 2),
        "raw_impervious_pct": round(weighted_raw_imperv * 100.0, 2),
        "effective_impervious_pct": round(weighted_eff_imperv * 100.0, 2),
        "lid_storage_capacity_m3": round(total_lid_storage_m3, 2),
        "subcatchment_count": len(sub_models),
        "subcatchments": subcatchment_summary,
        "annual_runoff_control_rate_pct": control_rate_pct,
        "target_control_rate_pct": round(target_pct, 2),
        "pre_dev_peak_discharge_m3_s": round(sim_out["pre_dev_peak_m3_s"], 5),
        "post_dev_peak_discharge_m3_s": round(sim_out["post_dev_peak_m3_s"], 5),
        "lid_mitigated_peak_discharge_m3_s": round(sim_out["lid_mitigated_peak_m3_s"], 5),
        "pre_dev_runoff_m3": round(sim_out["pre_dev_runoff_m3"], 2),
        "post_dev_runoff_m3": round(sim_out["post_dev_runoff_m3"], 2),
        "lid_mitigated_runoff_m3": round(sim_out["lid_mitigated_runoff_m3"], 2),
        "required_detention_storage_m3": required_detention_m3,
        "inundation_hotspots": hotspots,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# Prevailing-Wind Frontal Area Index (FAI) & LCP Ventilation Corridors
# ---------------------------------------------------------------------------
def _parse_wind_sectors(
    wind_rose: list[dict[str, Any]] | None,
    prevailing_wind_dir_deg: float | None,
) -> list[tuple[float, float]]:
    """Normalize meteorological wind-rose sectors into [(dir_deg, weight)] summing to 1.0."""
    sectors: list[tuple[float, float]] = []
    if isinstance(wind_rose, (list, tuple)) and len(wind_rose) > 0:
        for item in wind_rose:
            if not isinstance(item, dict):
                raise ValueError("wind_rose 项必须为包含 dir_deg 与 freq_pct 的字典。")
            d_raw = item.get("dir_deg")
            f_raw = item.get("freq_pct")
            if not _num(d_raw) or not _num(f_raw):
                raise ValueError("wind_rose 的 dir_deg 与 freq_pct 必须为有限数值。")
            fv = float(f_raw)
            if fv < 0.0:
                raise ValueError("wind_rose.freq_pct 不能为负数。")
            if fv > 0.0:
                sectors.append((float(d_raw) % 360.0, fv))
        total = sum(w for _, w in sectors)
        if total > 0.0:
            return [(deg, w / total) for deg, w in sectors]

    if prevailing_wind_dir_deg is not None:
        if not _num(prevailing_wind_dir_deg):
            raise ValueError("prevailing_wind_dir_deg 必须为有限数值。")
        return [(float(prevailing_wind_dir_deg) % 360.0, 1.0)]

    return []


def _projected_windward_width(poly_geom: Any, theta_rad: float) -> float:
    """Compute exact projected frontal span W_perp(b, theta) perpendicular to wind vector."""
    # Meteorological wind FROM theta -> unit vector u=(sin(theta), cos(theta)); perp p=(cos(theta), -sin(theta))
    px = math.cos(theta_rad)
    py = -math.sin(theta_rad)
    intervals: list[tuple[float, float]] = []
    for part in _iter_polygons(poly_geom):
        coords = list(part.exterior.coords)
        if not coords:
            continue
        vals = [float(x) * px + float(y) * py for x, y in coords]
        lo, hi = min(vals), max(vals)
        if hi > lo:
            intervals.append((lo, hi))
    if not intervals:
        return 0.0
    intervals.sort()
    merged: list[tuple[float, float]] = [intervals[0]]
    for lo, hi in intervals[1:]:
        p_lo, p_hi = merged[-1]
        if lo <= p_hi:
            merged[-1] = (p_lo, max(p_hi, hi))
        else:
            merged.append((lo, hi))
    return sum(hi - lo for lo, hi in merged)


def _extract_building_height_m(props: dict[str, Any]) -> float:
    for key in ("height_m", "height", "building_height_m"):
        if _num(props.get(key)) and float(props[key]) > 0.0:
            return float(props[key])
    for fkey in ("floors", "levels", "stories"):
        if _num(props.get(fkey)) and float(props[fkey]) > 0.0:
            return float(props[fkey]) * 3.0
    raise ValueError("建筑缺少有效的 height_m（或 floors）高度属性。")


def _classify_fai_tier(fai: float) -> str:
    if fai <= 0.35 + 1e-9:
        return "smooth"
    if fai <= 0.50 + 1e-9:
        return "moderate"
    return "wind_blocking"


@lru_cache(maxsize=32)
def _cached_transformer(src_crs: str, dst_crs: str) -> Transformer:
    return Transformer.from_crs(src_crs, dst_crs, always_xy=True)


def solve_wind_ventilation_corridor(
    buildings: list[dict[str, Any]] | dict[str, Any] | None,
    *,
    parcel_boundary: Any = None,
    wind_rose: list[dict[str, Any]] | None = None,
    prevailing_wind_dir_deg: float | None = None,
    cell_size_m: float = 50.0,
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Compute grid-based Frontal Area Index (FAI, QX/T 437-2018) and Dijkstra LCP ventilation corridors."""
    norm_crs = _normalize_analysis_crs(analysis_crs)
    req_cell_size = _parse_bounded_float(cell_size_m, "cell_size_m", 5.0, 500.0)

    # Strict C3 honesty: NEVER guess prevailing wind direction
    sectors = _parse_wind_sectors(wind_rose, prevailing_wind_dir_deg)
    if not sectors:
        return {
            "operator_rev": WIND_VENTILATION_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "reason_code": "MISSING_WIND_ROSE",
            "missing_inputs": ["wind_rose_or_prevailing_wind_dir_deg"],
            "mean_fai": None,
            "max_fai": None,
            "stagnation_cell_count": None,
            "ventilation_tier": None,
            "wind_blocking_building_ids": [],
            "corridors": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    bldg_items = _extract_feature_items(buildings, allowed_kinds=_POLY_KINDS, default_prefix="bldg")
    raw_parcel = (
        parcel_boundary["geometry"]
        if isinstance(parcel_boundary, dict)
        and parcel_boundary.get("type") != "Feature"
        and "geometry" in parcel_boundary
        else parcel_boundary
    )
    parcel_geoms = extract_geometries(raw_parcel, allowed_kinds=_POLY_KINDS) if raw_parcel is not None else []
    parcel_raw = _extract_polygonal(unary_union(parcel_geoms)) if parcel_geoms else None

    if not bldg_items and parcel_raw is None:
        return {
            "operator_rev": WIND_VENTILATION_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "reason_code": "MISSING_BUILDINGS_OR_STUDY_EXTENT",
            "missing_inputs": ["buildings_or_parcel_boundary"],
            "mean_fai": None,
            "max_fai": None,
            "stagnation_cell_count": None,
            "ventilation_tier": None,
            "wind_blocking_building_ids": [],
            "corridors": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    plane_geoms = [*(b["geom"] for b in bldg_items)]
    if parcel_raw is not None:
        plane_geoms.append(parcel_raw)
    plane = build_analysis_plane(plane_geoms, crs=crs, analysis_crs=norm_crs)
    crs_str = plane.dst.to_string()

    parcel_proj = _extract_polygonal(plane.project(parcel_raw)) if parcel_raw is not None else None
    projected_buildings: list[dict[str, Any]] = []
    if bldg_items:
        raw_b_geoms = [item["geom"] for item in bldg_items]
        if parcel_proj is None:
            # Validate CRS/seam bounds via r0.spatial plane on anchor building when parcel is omitted
            _ = plane.project(raw_b_geoms[0])
        if plane.src == plane.dst:
            proj_b_geoms = raw_b_geoms
        else:
            fwd_tf = _cached_transformer(plane.src.to_string(), plane.dst.to_string())

            def _tf_xy(coords: np.ndarray) -> np.ndarray:
                tx, ty = fwd_tf.transform(coords[:, 0], coords[:, 1])
                return np.column_stack((tx, ty))

            proj_b_geoms = shapely_transform(raw_b_geoms, _tf_xy).tolist()

        for item, pg in zip(bldg_items, proj_b_geoms, strict=True):
            bp = _extract_polygonal(pg)
            if bp is None or float(bp.area) <= 0.1:
                continue
            h_m = _extract_building_height_m(item["props"])
            projected_buildings.append({
                "id": item["id"],
                "geom": bp,
                "area_m2": float(bp.area),
                "height_m": h_m,
            })

    # Determine metric study extent: anchor strictly on parcel_proj when supplied
    # so distant out-of-parcel context buildings cannot inflate grid resolution
    if parcel_proj is not None:
        minx, miny, maxx, maxy = (float(v) for v in parcel_proj.bounds)
    else:
        extent_union = unary_union([b["geom"] for b in projected_buildings])
        minx, miny, maxx, maxy = (float(v) for v in extent_union.bounds)
        pad = max(20.0, req_cell_size * 0.5)
        minx -= pad
        miny -= pad
        maxx += pad
        maxy += pad

    span_x = max(10.0, maxx - minx)
    span_y = max(10.0, maxy - miny)

    # Auto-clamp cell size so grid stays <= 40 x 40 cells (fast < 80 ms)
    eff_cell = max(req_cell_size, span_x / float(MAX_FAI_GRID_DIM), span_y / float(MAX_FAI_GRID_DIM))
    nx_cells = max(3, min(MAX_FAI_GRID_DIM, int(math.ceil(span_x / eff_cell))))
    ny_cells = max(3, min(MAX_FAI_GRID_DIM, int(math.ceil(span_y / eff_cell))))
    dx = span_x / float(nx_cells)
    dy = span_y / float(ny_cells)
    cell_area = dx * dy

    # Precompute each building's frequency-weighted total frontal area sum_theta p(theta) * W_perp(b, theta) * H_b
    sector_rads = [(math.radians(deg), weight) for deg, weight in sectors]
    bldg_weighted_af: list[float] = []
    for b in projected_buildings:
        weighted_af = sum(
            weight * _projected_windward_width(b["geom"], theta) * b["height_m"]
            for theta, weight in sector_rads
        )
        bldg_weighted_af.append(weighted_af)

    # Build grid centers & corners + fast vectorized active mask (north-up indexing: row 0 = northmost)
    x_edges = minx + np.arange(nx_cells + 1, dtype=np.float64) * dx
    y_edges = maxy - np.arange(ny_cells + 1, dtype=np.float64) * dy
    ex_grid, ey_grid = np.meshgrid(x_edges, y_edges)
    cx_arr = x_edges[:-1] + 0.5 * dx
    cy_arr = y_edges[:-1] - 0.5 * dy
    cx_grid, cy_grid = np.meshgrid(cx_arr, cy_arr)

    bbox_area = span_x * span_y
    if parcel_proj is None or abs(float(parcel_proj.area) - bbox_area) <= 1e-3 * bbox_area:
        active_mask = np.ones((ny_cells, nx_cells), dtype=bool)
    else:
        center_in = contains_xy(parcel_proj, cx_grid, cy_grid)
        corner_in = contains_xy(parcel_proj, ex_grid, ey_grid)
        active_mask = (
            center_in
            | corner_in[:-1, :-1]
            | corner_in[:-1, 1:]
            | corner_in[1:, :-1]
            | corner_in[1:, 1:]
        )
        if not active_mask.any():
            active_mask = np.ones((ny_cells, nx_cells), dtype=bool)

    fai_grid = np.zeros((ny_cells, nx_cells), dtype=np.float64)

    # Apportion building frontal area directly over each building's overlapping cell index window
    # using GEOS clip_by_rect (zero box() allocations, preserves exact total frontal area without double-counting)
    cell_bldg_contribs: dict[tuple[int, int], list[tuple[str, float]]] = {}
    for bi, b in enumerate(projected_buildings):
        bx0, by0, bx1, by1 = (float(v) for v in b["geom"].bounds)
        if bx1 <= minx or bx0 >= maxx or by1 <= miny or by0 >= maxy:
            continue
        c0 = max(0, int(math.floor((bx0 - minx) / dx)))
        c1 = min(nx_cells - 1, int(math.floor((bx1 - minx - 1e-9) / dx)))
        r0 = max(0, int(math.floor((maxy - by1) / dy)))
        r1 = min(ny_cells - 1, int(math.floor((maxy - by0 - 1e-9) / dy)))
        if c1 < c0 or r1 < r0:
            continue

        af_total = bldg_weighted_af[bi]
        if c0 == c1 and r0 == r1 and bx0 >= minx and bx1 <= maxx and by0 >= miny and by1 <= maxy:
            if active_mask[r0, c0]:
                delta_fai = af_total / cell_area
                fai_grid[r0, c0] += delta_fai
                cell_bldg_contribs.setdefault((r0, c0), []).append((b["id"], delta_fai))
            continue

        b_geom = b["geom"]
        b_area = b["area_m2"]
        for r in range(r0, r1 + 1):
            y1 = float(y_edges[r])
            y0 = float(y_edges[r + 1])
            for c in range(c0, c1 + 1):
                if not active_mask[r, c]:
                    continue
                x0 = float(x_edges[c])
                x1 = float(x_edges[c + 1])
                clipped = clip_by_rect(b_geom, x0, y0, x1, y1)
                inter_area = float(clipped.area)
                if inter_area <= 1e-6:
                    continue
                share = min(1.0, inter_area / b_area)
                delta_fai = (af_total * share) / cell_area
                fai_grid[r, c] += delta_fai
                cell_bldg_contribs.setdefault((r, c), []).append((b["id"], delta_fai))

    active_rows, active_cols = np.nonzero(active_mask)
    active_cells = list(zip(active_rows.tolist(), active_cols.tolist(), strict=True))
    active_fais = fai_grid[active_mask]
    mean_fai = round(float(active_fais.mean()) if active_fais.size > 0 else 0.0, 4)
    max_fai = round(float(active_fais.max()) if active_fais.size > 0 else 0.0, 4)
    stagnation_cells = [(r, c) for r, c in active_cells if float(fai_grid[r, c]) > 0.50 + 1e-9]
    stagnation_count = len(stagnation_cells)

    # Align QX/T 437-2018 tiers strictly with _classify_fai_tier (<=0.35 smooth, 0.35-0.50 moderate, >0.50 wind_blocking)
    if max_fai > 0.50 + 1e-9:
        ventilation_tier = "wind_blocking"
        status = "blocked"
        reason_code = "WIND_VENTILATION_BLOCKED"
    elif mean_fai > 0.35 + 1e-9:
        ventilation_tier = "moderate"
        status = "ok"
        reason_code = "OK"
    else:
        ventilation_tier = "smooth"
        status = "ok"
        reason_code = "OK"

    # Rank top wind-blocking buildings contributing to >0.50 stagnation cells
    blocker_scores: dict[str, float] = {}
    for rc in stagnation_cells:
        for bid, contrib in cell_bldg_contribs.get(rc, ()):
            blocker_scores[bid] = blocker_scores.get(bid, 0.0) + contrib
    wind_blocking_ids = [
        bid
        for bid, _ in sorted(blocker_scores.items(), key=lambda kv: (-kv[1], kv[0]))[:20]
    ]

    # Select upwind/downwind boundary terminals cleanly without diagonal corner-cutting
    dom_deg = max(sectors, key=lambda s: s[1])[0]
    dom_rad = math.radians(dom_deg)
    ux, uy = math.sin(dom_rad), math.cos(dom_rad)

    upwind_nodes: list[tuple[int, int]] = []
    downwind_nodes: list[tuple[int, int]] = []
    if min(abs(ux), abs(uy)) <= 0.25:
        # Near-cardinal wind: single opposing upwind vs downwind edge of active cells
        if abs(uy) >= abs(ux):
            up_r = 0 if uy > 0.0 else ny_cells - 1
            dn_r = ny_cells - 1 if uy > 0.0 else 0
            upwind_nodes = [(up_r, c) for c in range(nx_cells) if active_mask[up_r, c]]
            downwind_nodes = [(dn_r, c) for c in range(nx_cells) if active_mask[dn_r, c]]
        else:
            up_c = nx_cells - 1 if ux > 0.0 else 0
            dn_c = 0 if ux > 0.0 else nx_cells - 1
            upwind_nodes = [(r, up_c) for r in range(ny_cells) if active_mask[r, up_c]]
            downwind_nodes = [(r, dn_c) for r in range(ny_cells) if active_mask[r, dn_c]]

    # Diagonal winds OR irregular parcel masks: select opposite extreme active boundary cells along projection p
    if not upwind_nodes or not downwind_nodes:
        boundary_cells: list[tuple[int, int]] = []
        for r, c in active_cells:
            if (
                r == 0
                or r == ny_cells - 1
                or c == 0
                or c == nx_cells - 1
                or not active_mask[r - 1, c]
                or not active_mask[r + 1, c]
                or not active_mask[r, c - 1]
                or not active_mask[r, c + 1]
            ):
                boundary_cells.append((r, c))
        if not boundary_cells:
            boundary_cells = active_cells

        cx_l = cx_arr.tolist()
        cy_l = cy_arr.tolist()
        b_projs = [((cx_l[c] * ux + cy_l[r] * uy), (r, c)) for r, c in boundary_cells]
        b_projs.sort(key=lambda t: t[0])
        if len(b_projs) >= 2:
            p_min = b_projs[0][0]
            p_max = b_projs[-1][0]
            p_span = max(0.0, p_max - p_min)
            up_thresh = p_max - 0.15 * p_span
            dn_thresh = p_min + 0.15 * p_span
            upwind_nodes = [rc for pv, rc in b_projs if pv >= up_thresh - 1e-9]
            up_set = set(upwind_nodes)
            downwind_nodes = [rc for pv, rc in b_projs if pv <= dn_thresh + 1e-9 and rc not in up_set]
            if not downwind_nodes:
                downwind_nodes = [rc for _, rc in b_projs if rc not in up_set][:1]

    corridors: list[dict[str, Any]] = []
    if upwind_nodes and downwind_nodes:
        up_flat = np.asarray([r * nx_cells + c for r, c in upwind_nodes], dtype=np.int32)
        dn_flat = np.asarray([r * nx_cells + c for r, c in downwind_nodes], dtype=np.int32)
        rust_lcp = rust_grid_lcp_corridors(fai_grid, active_mask, dx, dy, up_flat, dn_flat)
        if rust_lcp is not None:
            primary_ids, primary_cost, sec_ids, sec_cost = rust_lcp
            if len(primary_ids) >= 2:
                corridors.append(
                    _format_corridor(
                        "primary_corridor",
                        1,
                        primary_ids,
                        nx_cells,
                        None,
                        fai_grid,
                        cx_arr,
                        cy_arr,
                        plane,
                        total_cost=primary_cost,
                    )
                )
            if len(sec_ids) >= 2:
                corridors.append(
                    _format_corridor(
                        "secondary_corridor",
                        2,
                        sec_ids,
                        nx_cells,
                        None,
                        fai_grid,
                        cx_arr,
                        cy_arr,
                        plane,
                        total_cost=sec_cost,
                    )
                )
        else:
            # Pure-Python fallback: build 8-connected NetworkX graph using flat integer node IDs
            up_id, dn_id = -1, -2
            c_flat = (0.05 + fai_grid * fai_grid).ravel().tolist()
            act_flat = active_mask.ravel().tolist()
            diag_dist = math.hypot(dx, dy)
            edges: list[tuple[int, int, float]] = []
            for r, c in active_cells:
                u = r * nx_cells + c
                cu = c_flat[u]
                if c + 1 < nx_cells and act_flat[u + 1]:
                    edges.append((u, u + 1, 0.5 * (cu + c_flat[u + 1]) * dx))
                if r + 1 < ny_cells:
                    d = u + nx_cells
                    if act_flat[d]:
                        edges.append((u, d, 0.5 * (cu + c_flat[d]) * dy))
                    if c > 0 and act_flat[d - 1]:
                        edges.append((u, d - 1, 0.5 * (cu + c_flat[d - 1]) * diag_dist))
                    if c + 1 < nx_cells and act_flat[d + 1]:
                        edges.append((u, d + 1, 0.5 * (cu + c_flat[d + 1]) * diag_dist))
            for r, c in upwind_nodes:
                edges.append((up_id, r * nx_cells + c, 0.0))
            for r, c in downwind_nodes:
                edges.append((dn_id, r * nx_cells + c, 0.0))

            G = nx.Graph()
            G.add_weighted_edges_from(edges)

            try:
                primary_raw = nx.dijkstra_path(G, up_id, dn_id, weight="weight")
            except nx.NetworkXNoPath:
                primary_raw = []
            primary_ids = [n for n in primary_raw if n >= 0]
            if len(primary_ids) >= 2:
                corridors.append(
                    _format_corridor("primary_corridor", 1, primary_ids, nx_cells, G, fai_grid, cx_arr, cy_arr, plane)
                )

                # Secondary corridor: scale weights in-place (avoids O(V+E) G.copy()), run Dijkstra, then restore
                primary_set = set(primary_ids)
                modified_edges: list[tuple[int, int, float]] = []
                seen_mod: set[tuple[int, int]] = set()
                for p_node in primary_set:
                    for nbr, edata in G[p_node].items():
                        ekey = (p_node, nbr) if p_node <= nbr else (nbr, p_node)
                        if ekey in seen_mod:
                            continue
                        seen_mod.add(ekey)
                        old_w = float(edata["weight"])
                        modified_edges.append((p_node, nbr, old_w))
                        edata["weight"] = old_w * 5.0
                try:
                    sec_raw = nx.dijkstra_path(G, up_id, dn_id, weight="weight")
                except nx.NetworkXNoPath:
                    sec_raw = []
                finally:
                    for u_n, v_n, old_w in modified_edges:
                        G[u_n][v_n]["weight"] = old_w

                sec_ids = [n for n in sec_raw if n >= 0]
                if len(sec_ids) >= 2:
                    distinct_ratio = len(set(sec_ids) - primary_set) / float(len(sec_ids))
                    if distinct_ratio >= 0.40:
                        corridors.append(
                            _format_corridor(
                                "secondary_corridor", 2, sec_ids, nx_cells, G, fai_grid, cx_arr, cy_arr, plane
                            )
                        )

    # Vectorized single-pass inverse projection + NumPy rounding for all grid cell corners (< 2 ms at 40x40)
    if plane.dst == plane.src:
        out_x, out_y = ex_grid, ey_grid
    else:
        inv_tf = _cached_transformer(plane.dst.to_string(), plane.src.to_string())
        out_x, out_y = inv_tf.transform(ex_grid, ey_grid)

    ox_l = np.round(out_x, 7).tolist()
    oy_l = np.round(out_y, 7).tolist()
    fai_l = np.round(fai_grid, 4).tolist()
    cell_area_r = round(cell_area, 2)

    overlay_features: list[dict[str, Any]] = []
    for r, c in active_cells:
        fai_val = fai_l[r][c]
        p00 = [ox_l[r + 1][c], oy_l[r + 1][c]]
        p10 = [ox_l[r + 1][c + 1], oy_l[r + 1][c + 1]]
        p11 = [ox_l[r][c + 1], oy_l[r][c + 1]]
        p01 = [ox_l[r][c], oy_l[r][c]]
        overlay_features.append({
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[p00, p10, p11, p01, p00]]},
            "properties": {
                "layer": "fai_wind_cell",
                "cell_id": f"c_{r}_{c}",
                "row": r,
                "col": c,
                "fai": fai_val,
                "tier": _classify_fai_tier(fai_val),
                "cell_area_m2": cell_area_r,
            },
        })
    for corr in corridors:
        if corr.get("geometry") is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": corr["geometry"],
                "properties": {
                    "layer": "ventilation_corridor",
                    "corridor_id": corr["corridor_id"],
                    "rank": corr["rank"],
                    "mean_fai": corr["mean_fai"],
                    "max_fai": corr["max_fai"],
                    "length_m": corr["length_m"],
                },
            })

    return {
        "operator_rev": WIND_VENTILATION_REV,
        "analysis_crs": crs_str,
        "status": status,
        "reason_code": reason_code,
        "missing_inputs": [],
        "dominant_wind_dir_deg": round(dom_deg, 2),
        "wind_sector_count": len(sectors),
        "grid_shape": [ny_cells, nx_cells],
        "cell_size_m": round(eff_cell, 2),
        "cell_area_m2": round(cell_area, 2),
        "active_cell_count": len(active_cells),
        "mean_fai": mean_fai,
        "max_fai": max_fai,
        "stagnation_cell_count": stagnation_count,
        "ventilation_tier": ventilation_tier,
        "wind_blocking_building_ids": wind_blocking_ids,
        "corridors": corridors,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


def _format_corridor(
    corridor_id: str,
    rank: int,
    node_ids: list[int],
    nx_cells: int,
    graph: nx.Graph | None,
    fai_grid: np.ndarray,
    cx_arr: np.ndarray,
    cy_arr: np.ndarray,
    plane: Any,
    *,
    total_cost: float | None = None,
) -> dict[str, Any]:
    coords = [(float(cx_arr[nid % nx_cells]), float(cy_arr[nid // nx_cells])) for nid in node_ids]
    line = LineString(coords)
    fais = [float(fai_grid[nid // nx_cells, nid % nx_cells]) for nid in node_ids]
    if total_cost is not None:
        cost = float(total_cost)
    elif graph is not None:
        cost = sum(float(graph[node_ids[i]][node_ids[i + 1]]["weight"]) for i in range(len(node_ids) - 1))
    else:
        cost = 0.0
        for i in range(len(node_ids) - 1):
            c0 = 0.05 + fais[i] * fais[i]
            c1 = 0.05 + fais[i + 1] * fais[i + 1]
            step_d = math.hypot(coords[i + 1][0] - coords[i][0], coords[i + 1][1] - coords[i][1])
            cost += 0.5 * (c0 + c1) * step_d
    return {
        "corridor_id": corridor_id,
        "rank": rank,
        "cell_count": len(node_ids),
        "length_m": round(float(line.length), 2),
        "mean_fai": round(sum(fais) / float(len(fais)), 4),
        "max_fai": round(max(fais), 4),
        "total_resistance_cost": round(cost, 3),
        "geometry": safe_geojson_output(plane, line),
    }


# ---------------------------------------------------------------------------
# DuckDB Persistence: SpatialFieldSimulationStore (harness-proposals.duckdb)
# ---------------------------------------------------------------------------
def _init_spatial_field_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS spatial_field_simulations (
            project_id VARCHAR NOT NULL,
            simulation_id VARCHAR NOT NULL,
            simulation_kind VARCHAR NOT NULL,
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
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, simulation_id)
        )
    """)


class SpatialFieldSimulationStore:
    """Persists spatial hydrology & wind FAI simulations strictly inside <project_dir>/harness-proposals.duckdb.

    Read methods (`list_simulations`, `get_simulation`) strictly open DuckDB with `read_only=True`
    and check `_table_exists_ro`, guaranteeing 0-byte file immutability on reads.
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_summary(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "simulation_id": row[1],
            "simulation_kind": row[2],
            "status": row[3],
            "reason_code": row[4],
            "operator_rev": row[5],
            "analysis_crs": row[6],
            "boundary_revision": row[7],
            "project_version": row[8],
            "note": row[9],
            "result": json.loads(row[10]),
            "result_digest": row[11],
            "created_at": row[12],
        }

    def save_simulation(
        self,
        *,
        simulation_kind: str,
        request_payload: dict[str, Any],
        result: dict[str, Any],
        simulation_id: str | None = None,
        boundary_revision: str | None = None,
        project_version: int | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        if simulation_kind not in ALLOWED_SIMULATION_KINDS:
            raise StoreError("INVALID_SIMULATION_KIND")
        if not isinstance(request_payload, dict):
            raise StoreError("INVALID_REQUEST_PAYLOAD")
        if not isinstance(result, dict):
            raise StoreError("INVALID_RESULT_PAYLOAD")
        if project_version is not None and (
            isinstance(project_version, bool) or not isinstance(project_version, int)
        ):
            raise StoreError("INVALID_PROJECT_VERSION")
        if boundary_revision is not None and not isinstance(boundary_revision, str):
            raise StoreError("INVALID_BOUNDARY_REVISION")

        clean_id = (
            _check_ref(simulation_id, "INVALID_SIMULATION_ID")
            if simulation_id is not None
            else f"sfs_{uuid4().hex[:12]}"
        )
        now = _now_iso()
        status = str(result.get("status") or "insufficient_data")[:32]
        reason_code = str(result.get("reason_code") or "")[:64]
        default_rev = SPATIAL_HYDROLOGY_REV if simulation_kind == "spatial_hydrology" else WIND_VENTILATION_REV
        op_rev = str(result.get("operator_rev") or default_rev)[:48]
        clean_note = (str(note).strip()[:500] or None) if note is not None else None
        req_json = _encode(request_payload)
        res_json = _encode(result)
        res_digest = _digest(result)

        with _DB_LOCK:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_spatial_field_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    db.execute(
                        """
                        INSERT INTO spatial_field_simulations(
                            project_id, simulation_id, simulation_kind, status, reason_code, operator_rev,
                            analysis_crs, boundary_revision, project_version, note,
                            request_json, result_json, result_digest, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            clean_id,
                            simulation_kind,
                            status,
                            reason_code,
                            op_rev,
                            result.get("analysis_crs"),
                            boundary_revision,
                            project_version,
                            clean_note,
                            req_json,
                            res_json,
                            res_digest,
                            now,
                        ],
                    )
                    db.execute("COMMIT")
                except duckdb.ConstraintException as exc:
                    _safe_rollback(db)
                    raise StoreError("DUPLICATE_SIMULATION_ID", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "project_id": self.project_id,
            "simulation_id": clean_id,
            "simulation_kind": simulation_kind,
            "status": status,
            "reason_code": reason_code,
            "operator_rev": op_rev,
            "result_digest": res_digest,
            "created_at": now,
        }

    def list_simulations(
        self,
        *,
        simulation_kind: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        if simulation_kind is not None and simulation_kind not in ALLOWED_SIMULATION_KINDS:
            raise StoreError("INVALID_SIMULATION_KIND")
        cap = parse_store_limit(limit, default=None)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "spatial_field_simulations"):
                    return []
                if simulation_kind:
                    rows = db.execute(
                        """
                        SELECT project_id, simulation_id, simulation_kind, status, reason_code, operator_rev,
                               analysis_crs, boundary_revision, project_version, note,
                               result_json, result_digest, created_at
                        FROM spatial_field_simulations
                        WHERE project_id = ? AND simulation_kind = ?
                        ORDER BY created_at DESC, simulation_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, simulation_kind, cap],
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT project_id, simulation_id, simulation_kind, status, reason_code, operator_rev,
                               analysis_crs, boundary_revision, project_version, note,
                               result_json, result_digest, created_at
                        FROM spatial_field_simulations
                        WHERE project_id = ?
                        ORDER BY created_at DESC, simulation_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, cap],
                    ).fetchall()
                return [self._row_to_summary(r) for r in rows]

    def get_simulation(self, simulation_id: str) -> dict[str, Any] | None:
        clean_id = _check_ref(simulation_id, "INVALID_SIMULATION_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "spatial_field_simulations"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, simulation_id, simulation_kind, status, reason_code, operator_rev,
                           analysis_crs, boundary_revision, project_version, note,
                           request_json, result_json, result_digest, created_at
                    FROM spatial_field_simulations
                    WHERE project_id = ? AND simulation_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                if row is None:
                    return None
                return {
                    "project_id": row[0],
                    "simulation_id": row[1],
                    "simulation_kind": row[2],
                    "status": row[3],
                    "reason_code": row[4],
                    "operator_rev": row[5],
                    "analysis_crs": row[6],
                    "boundary_revision": row[7],
                    "project_version": row[8],
                    "note": row[9],
                    "request": json.loads(row[10]),
                    "result": json.loads(row[11]),
                    "result_digest": row[12],
                    "created_at": row[13],
                }
