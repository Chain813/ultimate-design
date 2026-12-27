"""DEM Vertical Grading, Road Longitudinal Slope, Cut-Fill Earthwork Balance & Read-Only Store (L6-C Task 1A).

Hard invariants:
- Strict C3 missing-terrain honesty: if neither a valid GeoTIFF DEM, nor valid elevation
  points/contours, nor a programmatic `dem_grid` covers the parcel, immediately return
  `status="insufficient_data"`, `reason_code="MISSING_DEM_OR_ELEVATION_SAMPLES"`,
  `missing_inputs=["dem_or_elevation_samples"]` (NEVER assumes flat `z = 0`).
- Reuses `src.engines.map_relief._read` for single-band GeoTIFF DEM ingestion with strict
  path-traversal, symlink, and missing-file guards.
- Pure metric-CRS computation reusing `build_analysis_plane` and `safe_geojson_output`
  (normalizing `analysis_crs="auto"` / blank -> `None`).
- All mutable grading plans persist strictly inside `<project_dir>/harness-proposals.duckdb`
  (`terrain_grading_plans`) via `_DB_LOCK`, `_DB_CONFIG`, `_safe_rollback`; read methods
  strictly open DuckDB with `read_only=True` and `_table_exists_ro` (0-byte SHA-256 unchanged).
- NEVER opens `workspace.duckdb` or `project-materials.duckdb` for writing.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal
import json
import math
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

import duckdb
import numpy as np
from PIL import Image
from pyproj import Transformer
from pyproj.exceptions import ProjError
from scipy.interpolate import griddata
from scipy.ndimage import map_coordinates
from scipy.spatial import QhullError
from shapely import contains_xy, force_2d, make_valid
from shapely.geometry import LineString, Point, box, shape
from shapely.ops import unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_planning.conditions_ledger import _safe_rollback, _table_exists_ro
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS, _Plane
from desktop.backend.harness_sp1.store import (
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _digest,
    _encode,
    _init_tables,
    _now_iso,
    parse_store_limit,
)
from src.engines.map_relief import _read as _read_dem_geotiff

VERTICAL_GRADING_REV = "l6c-vertical-grading.v1"

# Statutory longitudinal road grade caps (%) per CJJ 37 / GB 50180 / GB 50763
ROAD_MAX_GRADE_CAPS_PCT: dict[str, float] = {
    "arterial": 5.0,
    "collector": 6.0,
    "branch": 8.0,
    "accessible": 8.33,
}

_ROAD_CLASS_ALIASES: dict[str, str] = {
    "arterial": "arterial",
    "urban_arterial": "arterial",
    "primary": "arterial",
    "level 1": "arterial",
    "level_1": "arterial",
    "level1": "arterial",
    "l1": "arterial",
    "1": "arterial",
    "主干路": "arterial",
    "主干道": "arterial",
    "collector": "collector",
    "secondary": "collector",
    "level 2": "collector",
    "level_2": "collector",
    "level2": "collector",
    "l2": "collector",
    "2": "collector",
    "次干路": "collector",
    "次干道": "collector",
    "branch": "branch",
    "local": "branch",
    "tertiary": "branch",
    "residential": "branch",
    "level 3": "branch",
    "level_3": "branch",
    "level3": "branch",
    "level 4": "branch",
    "level_4": "branch",
    "level4": "branch",
    "level 3-4": "branch",
    "level_3_4": "branch",
    "l3": "branch",
    "l4": "branch",
    "3": "branch",
    "4": "branch",
    "支路": "branch",
    "街坊路": "branch",
    "accessible": "accessible",
    "walk": "accessible",
    "walkway": "accessible",
    "pedestrian": "accessible",
    "footway": "accessible",
    "ramp": "accessible",
    "无障碍": "accessible",
    "无障碍通道": "accessible",
    "人行道": "accessible",
    "步行道": "accessible",
}

MIN_DRAINAGE_GRADE_PCT = 0.3
STEEP_SLOPE_DEG_THRESHOLD = 25.0
DEFAULT_FLOOD_FREEBOARD_M = 0.5
DEFAULT_COMPACTION_FACTOR = 1.05
DEFAULT_MAX_RETAINING_WALL_M = 6.0
DEFAULT_ROAD_SAMPLE_STEP_M = 10.0
MAX_GRID_DIM = 128

_POLY_KINDS = ("Polygon", "MultiPolygon")
_LINE_KINDS = ("LineString", "MultiLineString")
_ELEV_KEYS = ("z_m", "elevation_m", "elev_m", "z")


@dataclass(frozen=True)
class TerrainGrid:
    """Canonical south-up metric elevation grid in the analysis CRS (`plane.dst`).

    Row `r` center: `origin_y_m + (r + 0.5) * cell_size_m` (increasing toward North).
    Col `c` center: `origin_x_m + (c + 0.5) * cell_size_m` (increasing toward East).
    """

    elevations_m: np.ndarray
    cell_size_m: float
    origin_x_m: float
    origin_y_m: float
    source: str

    @property
    def shape(self) -> tuple[int, int]:
        return int(self.elevations_m.shape[0]), int(self.elevations_m.shape[1])

    def cell_centers(self) -> tuple[np.ndarray, np.ndarray]:
        nrows, ncols = self.shape
        xs = self.origin_x_m + (np.arange(ncols, dtype=np.float64) + 0.5) * self.cell_size_m
        ys = self.origin_y_m + (np.arange(nrows, dtype=np.float64) + 0.5) * self.cell_size_m
        return np.meshgrid(xs, ys)

    def sample_xy(self, xs: np.ndarray | float, ys: np.ndarray | float) -> np.ndarray:
        """Bilinearly sample elevations at metric `(xs, ys)` coordinates; out-of-bounds -> NaN."""
        x_arr = np.asarray(xs, dtype=np.float64)
        y_arr = np.asarray(ys, dtype=np.float64)
        orig_shape = np.broadcast_shapes(x_arr.shape, y_arr.shape)
        x_b = np.broadcast_to(x_arr, orig_shape).ravel()
        y_b = np.broadcast_to(y_arr, orig_shape).ravel()

        nrows, ncols = self.shape
        fc = (x_b - self.origin_x_m) / self.cell_size_m - 0.5
        fr = (y_b - self.origin_y_m) / self.cell_size_m - 0.5
        in_bounds = (
            np.isfinite(fr)
            & np.isfinite(fc)
            & (fr >= -0.5)
            & (fr <= nrows - 0.5)
            & (fc >= -0.5)
            & (fc <= ncols - 0.5)
        )

        out = np.full(x_b.shape, np.nan, dtype=np.float64)
        if not np.any(in_bounds):
            return out.reshape(orig_shape)

        fr_in = np.clip(fr[in_bounds], 0.0, max(0.0, nrows - 1.0))
        fc_in = np.clip(fc[in_bounds], 0.0, max(0.0, ncols - 1.0))

        sampled = map_coordinates(
            self.elevations_m,
            [fr_in, fc_in],
            order=1,
            mode="nearest",
        )
        # If bilinear hit an adjacent NaN corner while the nearest pixel itself is finite, recover nearest.
        nan_local = ~np.isfinite(sampled)
        if np.any(nan_local):
            nr = np.clip(np.rint(fr_in[nan_local]).astype(np.int64), 0, nrows - 1)
            nc = np.clip(np.rint(fc_in[nan_local]).astype(np.int64), 0, ncols - 1)
            sampled[nan_local] = self.elevations_m[nr, nc]

        out[in_bounds] = sampled
        return out.reshape(orig_shape)


def _validate_float(
    val: Any,
    name: str,
    *,
    allow_none: bool = False,
    min_val: float | None = None,
    max_val: float | None = None,
    strict_min: bool = False,
) -> float | None:
    if val is None:
        if allow_none:
            return None
        raise ValueError(f"{name} 不能为空。")
    if isinstance(val, bool):
        raise ValueError(f"{name} 必须为有限数值，不能为布尔值。")
    if not isinstance(val, (int, float, Decimal, np.number)):
        raise ValueError(f"{name} 必须为有限数值。")
    fv = float(val)
    if not math.isfinite(fv):
        raise ValueError(f"{name} 必须为有限数值（禁止 NaN / Inf）。")
    if min_val is not None:
        if (strict_min and fv <= min_val) or (not strict_min and fv < min_val):
            op = ">" if strict_min else ">="
            raise ValueError(f"{name} 必须满足 {op} {min_val}，当前值: {fv}。")
    if max_val is not None and fv > max_val:
        raise ValueError(f"{name} 超出上限 {max_val}，当前值: {fv}。")
    return fv


def _normalize_analysis_crs(analysis_crs: Any) -> str | None:
    if analysis_crs is None:
        return None
    if not isinstance(analysis_crs, str):
        raise ValueError("analysis_crs 必须为字符串或空。")
    cleaned = analysis_crs.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return cleaned


def _normalize_road_class(raw: Any) -> tuple[str, float]:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return "branch", ROAD_MAX_GRADE_CAPS_PCT["branch"]
    if isinstance(raw, bool):
        raise ValueError("road_class / level 不能为布尔值。")
    key = str(raw).strip().lower()
    key_collapsed = " ".join(key.split())
    canonical = _ROAD_CLASS_ALIASES.get(key_collapsed) or _ROAD_CLASS_ALIASES.get(
        key_collapsed.replace("-", "_")
    )
    if canonical is None:
        canonical = "branch"
    return canonical, ROAD_MAX_GRADE_CAPS_PCT[canonical]


def _ensure_valid(geom: Any) -> Any:
    if geom is None or geom.is_empty:
        return geom
    if not geom.is_valid:
        return make_valid(geom)
    return geom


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


def _iter_linestrings(geom: Any) -> list[LineString]:
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "LineString":
        return [geom]
    if geom.geom_type == "MultiLineString":
        return [g for g in geom.geoms if not g.is_empty and g.geom_type == "LineString"]
    if geom.geom_type == "GeometryCollection":
        out: list[LineString] = []
        for sub in geom.geoms:
            out.extend(_iter_linestrings(sub))
        return out
    return []


def _first_present(item: dict[str, Any], props: dict[str, Any], keys: tuple[str, ...]) -> Any:
    """Look up the first non-empty key in top-level `item` before falling back to `props`."""
    for container in (item, props):
        for key in keys:
            if key in container:
                val = container[key]
                if val is None:
                    continue
                if isinstance(val, str) and not val.strip():
                    continue
                return val
    return None


def _safe_json_dict(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


_DRIVE_RELATIVE_RE = re.compile(r"^[A-Za-z]:(?![\\/])")


def _validate_dem_path_lexical(raw_str: str) -> Path:
    """Purely lexical DEM path guard run BEFORE any filesystem syscall (blocks UNC/SMB egress)."""
    if len(raw_str) >= 2 and raw_str[0] in ("\\", "/") and raw_str[1] in ("\\", "/"):
        raise ValueError("DEM_PATH_UNC_FORBIDDEN: 禁止读取 UNC 网络共享或 Windows 设备路径 DEM。")
    if _DRIVE_RELATIVE_RE.match(raw_str):
        raise ValueError("DEM_PATH_DRIVE_RELATIVE_FORBIDDEN: 禁止使用驱动器相对路径 DEM。")
    p = Path(raw_str)
    if (bool(p.drive) or bool(p.root)) and not p.is_absolute():
        raise ValueError("DEM_PATH_DRIVE_RELATIVE_FORBIDDEN: 禁止使用驱动器相对路径 DEM。")
    if ".." in p.parts:
        raise ValueError("DEM_PATH_TRAVERSAL: DEM 文件路径不允许包含上级跳转（..）。")
    return p


def _validate_dem_path(dem_path: str | Path, *, allowed_root: str | Path | None = None) -> Path:
    if isinstance(dem_path, bool) or not isinstance(dem_path, (str, Path)):
        raise ValueError("INVALID_DEM_PATH: dem_path 必须为有效文件路径。")
    raw_str = str(dem_path).strip()
    if not raw_str or "\x00" in raw_str:
        raise ValueError("INVALID_DEM_PATH: dem_path 包含空值或非法字符。")

    # Lexical UNC / device / drive-relative / traversal guard BEFORE any FS syscall
    p = _validate_dem_path_lexical(raw_str)
    for candidate in (p, *p.parents):
        if candidate.is_symlink() or candidate.is_junction():
            raise ValueError("DEM_PATH_SYMLINK_FORBIDDEN: 禁止读取符号链接或目录联接 DEM。")

    try:
        resolved = p.resolve()
    except OSError as exc:
        raise ValueError("INVALID_DEM_PATH: 无法解析 DEM 文件路径。") from exc

    if allowed_root is not None:
        root_resolved = Path(allowed_root).resolve()
        try:
            resolved.relative_to(root_resolved)
        except ValueError as exc:
            raise ValueError("DEM_PATH_TRAVERSAL: DEM 文件超出允许的项目根目录。") from exc

    if not resolved.exists() or not resolved.is_file():
        raise ValueError(f"DEM_FILE_NOT_FOUND: 高程文件不存在或不可读 ({p.name})。")
    try:
        st = resolved.stat()
    except OSError as exc:
        raise ValueError("INVALID_DEM_PATH: 无法读取 DEM 文件元数据。") from exc
    if st.st_nlink != 1:
        raise ValueError("DEM_PATH_HARDLINK_FORBIDDEN: 禁止读取硬链接 DEM 文件。")
    return resolved


def _compute_bounded_grid_frame(
    bounds_m: tuple[float, float, float, float],
    *,
    desired_cell_m: float,
    margin_cells: int = 2,
) -> tuple[float, float, float, int, int]:
    """Compute a padded metric grid frame strictly capped at `<= MAX_GRID_DIM x MAX_GRID_DIM`."""
    minx, miny, maxx, maxy = bounds_m
    span_x = max(maxx - minx, 1.0)
    span_y = max(maxy - miny, 1.0)

    inner_cap = max(1, MAX_GRID_DIM - 2 * margin_cells - 1)
    cell = max(
        float(desired_cell_m),
        0.5,
        span_x / inner_cap,
        span_y / inner_cap,
    )
    pad = margin_cells * cell
    origin_x = minx - pad
    origin_y = miny - pad
    ncols = min(MAX_GRID_DIM, max(3, int(math.ceil((maxx - minx + 2.0 * pad) / cell))))
    nrows = min(MAX_GRID_DIM, max(3, int(math.ceil((maxy - miny + 2.0 * pad) / cell))))
    return origin_x, origin_y, cell, nrows, ncols


def _load_geotiff_grid(
    dem_path: str | Path,
    plane: _Plane,
    study_bounds_m: tuple[float, float, float, float],
    *,
    grid_cell_size_m: float | None = None,
    allowed_root: str | Path | None = None,
) -> TerrainGrid | None:
    resolved = _validate_dem_path(dem_path, allowed_root=allowed_root)
    try:
        with resolved.open("rb") as fh:
            z_raw, dem_crs, cx, cy, dx, dy = _read_dem_geotiff(fh)
    except ValueError:
        raise
    except (OSError, ProjError, Image.DecompressionBombError) as exc:
        raise ValueError(f"INVALID_DEM_GEOTIFF: 无法读取高程 GeoTIFF ({resolved.name})。") from exc

    z_arr = np.asarray(z_raw, dtype=np.float64)
    if z_arr.ndim != 2 or z_arr.size == 0 or not np.any(np.isfinite(z_arr)):
        return None
    raw_h, raw_w = z_arr.shape

    minx, miny, maxx, maxy = study_bounds_m
    mid_x = 0.5 * (minx + maxx)
    mid_y = 0.5 * (miny + maxy)

    try:
        to_dem = Transformer.from_crs(plane.dst, dem_crs, always_xy=True)
        to_plane = Transformer.from_crs(dem_crs, plane.dst, always_xy=True)
        xd, yd = to_dem.transform(mid_x, mid_y, errcheck=True)
        px_e, py_e = to_plane.transform(xd + dx, yd, errcheck=True)
        px_s, py_s = to_plane.transform(xd, yd - dy, errcheck=True)
        mx = math.hypot(px_e - mid_x, py_e - mid_y)
        my = math.hypot(px_s - mid_x, py_s - mid_y)
    except ProjError as exc:
        raise ValueError("DEM_CRS_TRANSFORM_ERROR: 高程 GeoTIFF 坐标系转换失败。") from exc

    if not (math.isfinite(mx) and mx > 0.0 and math.isfinite(my) and my > 0.0):
        raise ValueError("DEM_INVALID_RESOLUTION: 无法确定高程 GeoTIFF 的米制像元间距。")

    span = max(maxx - minx, maxy - miny, 1.0)
    if grid_cell_size_m is not None:
        desired = float(grid_cell_size_m)
    else:
        native_m = min(mx, my)
        desired = min(native_m, max(1.0, span / 32.0))
        desired = max(desired, 0.5)

    origin_x, origin_y, cell, nrows, ncols = _compute_bounded_grid_frame(
        study_bounds_m,
        desired_cell_m=desired,
        margin_cells=2,
    )
    xs = origin_x + (np.arange(ncols, dtype=np.float64) + 0.5) * cell
    ys = origin_y + (np.arange(nrows, dtype=np.float64) + 0.5) * cell
    xx_m, yy_m = np.meshgrid(xs, ys)

    try:
        xx_d, yy_d = to_dem.transform(xx_m, yy_m, errcheck=True)
    except ProjError as exc:
        raise ValueError("DEM_CRS_TRANSFORM_ERROR: 高程重采样坐标转换失败。") from exc

    rr = (cy - yy_d) / dy
    cc = (xx_d - cx) / dx
    in_bounds = (
        np.isfinite(rr)
        & np.isfinite(cc)
        & (rr >= -0.5)
        & (rr <= raw_h - 0.5)
        & (cc >= -0.5)
        & (cc <= raw_w - 0.5)
    )
    elev = np.full((nrows, ncols), np.nan, dtype=np.float64)
    if not np.any(in_bounds):
        return None

    rr_c = np.clip(rr[in_bounds], 0.0, max(0.0, raw_h - 1.0))
    cc_c = np.clip(cc[in_bounds], 0.0, max(0.0, raw_w - 1.0))
    sampled = map_coordinates(z_arr, [rr_c, cc_c], order=1, mode="nearest")
    nan_local = ~np.isfinite(sampled)
    if np.any(nan_local):
        nr = np.clip(np.rint(rr_c[nan_local]).astype(np.int64), 0, raw_h - 1)
        nc = np.clip(np.rint(cc_c[nan_local]).astype(np.int64), 0, raw_w - 1)
        sampled[nan_local] = z_arr[nr, nc]

    elev[in_bounds] = sampled
    if not np.any(np.isfinite(elev)):
        return None

    return TerrainGrid(
        elevations_m=elev,
        cell_size_m=cell,
        origin_x_m=origin_x,
        origin_y_m=origin_y,
        source="geotiff_dem",
    )


def _extract_elev_value(obj: dict[str, Any], fallback_z: float | None = None) -> float:
    props = obj.get("properties") if isinstance(obj.get("properties"), dict) else {}
    for container in (props, obj):
        for key in _ELEV_KEYS:
            if key in container and container[key] is not None:
                return float(_validate_float(container[key], f"elevation_points.{key}"))
    if fallback_z is not None:
        return float(_validate_float(fallback_z, "elevation_points.z"))
    raise ValueError("elevation_points 要素缺少有效高程字段（z_m / elevation_m / elev_m）。")


def _extract_raw_z_from_coords(geom_dict: dict[str, Any]) -> float | None:
    coords = geom_dict.get("coordinates")
    gtype = geom_dict.get("type")
    if gtype == "Point" and isinstance(coords, (list, tuple)) and len(coords) >= 3:
        return coords[2]
    return None


def _load_elevation_points_grid(
    elevation_points: Any,
    plane: _Plane,
    study_bounds_m: tuple[float, float, float, float],
    *,
    grid_cell_size_m: float | None = None,
) -> TerrainGrid | None:
    if elevation_points is None:
        return None
    if isinstance(elevation_points, dict) and elevation_points.get("type") == "FeatureCollection":
        raw_items = elevation_points.get("features")
        if not isinstance(raw_items, (list, tuple)):
            raise ValueError("elevation_points FeatureCollection 格式无效。")
    elif isinstance(elevation_points, (list, tuple)):
        raw_items = elevation_points
    else:
        raise ValueError("elevation_points 必须为要素列表或 FeatureCollection。")

    if not raw_items:
        return None

    minx, miny, maxx, maxy = study_bounds_m
    span = max(maxx - minx, maxy - miny, 1.0)
    contour_step_m = max(2.0, min(10.0, span / 32.0))

    raw_xy: list[tuple[float, float]] = []
    raw_z: list[float] = []

    for item in raw_items:
        if not isinstance(item, dict):
            raise ValueError("elevation_points 每一项必须为对象字典。")

        # Case 1: plain coordinate dict {lon, lat, z_m} or {lng, lat, z_m}
        if "geometry" not in item and item.get("type") not in ("Point", "MultiPoint", "LineString", "MultiLineString"):
            lon_raw = item.get("lon") if "lon" in item else item.get("lng")
            lat_raw = item.get("lat")
            if lon_raw is None or lat_raw is None:
                raise ValueError("elevation_points 点对象缺少 lon/lat 或 geometry。")
            lon = float(_validate_float(lon_raw, "elevation_points.lon", min_val=-180.0, max_val=180.0))
            lat = float(_validate_float(lat_raw, "elevation_points.lat", min_val=-90.0, max_val=90.0))
            z_val = _extract_elev_value(item)
            pt_m = plane.project(Point(lon, lat))
            raw_xy.append((float(pt_m.x), float(pt_m.y)))
            raw_z.append(z_val)
            continue

        # Case 2: GeoJSON Feature / Geometry / {geometry, z_m}
        geom_dict = item.get("geometry") if "geometry" in item else item
        if not isinstance(geom_dict, dict):
            raise ValueError("elevation_points 要素缺少有效 geometry。")
        gtype = geom_dict.get("type")
        if gtype not in ("Point", "MultiPoint", "LineString", "MultiLineString"):
            raise ValueError(f"elevation_points 不支持的几何类型: {gtype}。")

        fallback_z = _extract_raw_z_from_coords(geom_dict)
        z_val = _extract_elev_value(item, fallback_z=fallback_z)
        try:
            geom_wgs = force_2d(shape(geom_dict))
            if geom_wgs.is_empty:
                continue
            geom_proj = plane.project(geom_wgs)
        except _GEOM_ERRORS as exc:
            raise ValueError("elevation_points 几何无效或超出坐标系范围。") from exc

        if geom_proj.geom_type == "Point":
            raw_xy.append((float(geom_proj.x), float(geom_proj.y)))
            raw_z.append(z_val)
        elif geom_proj.geom_type == "MultiPoint":
            for sub in geom_proj.geoms:
                raw_xy.append((float(sub.x), float(sub.y)))
                raw_z.append(z_val)
        elif geom_proj.geom_type in ("LineString", "MultiLineString"):
            for line in _iter_linestrings(geom_proj):
                line_len = float(line.length)
                if line_len <= 1e-6:
                    c0 = line.coords[0]
                    raw_xy.append((float(c0[0]), float(c0[1])))
                    raw_z.append(z_val)
                    continue
                n_seg = max(2, min(256, int(math.ceil(line_len / contour_step_m))))
                for dist in np.linspace(0.0, line_len, n_seg + 1):
                    pt = line.interpolate(float(dist))
                    raw_xy.append((float(pt.x), float(pt.y)))
                    raw_z.append(z_val)

    # Deduplicate coincident sample coordinates deterministically by averaging z_m
    accum: dict[tuple[float, float], list[float]] = {}
    for (x, y), z in zip(raw_xy, raw_z):
        key = (round(x, 4), round(y, 4))
        accum.setdefault(key, []).append(z)

    if len(accum) < 3:
        return None

    pts_xy = np.array(list(accum.keys()), dtype=np.float64)
    pts_z = np.array([sum(zs) / len(zs) for zs in accum.values()], dtype=np.float64)

    desired = float(grid_cell_size_m) if grid_cell_size_m is not None else max(2.0, span / 64.0)
    origin_x, origin_y, cell, nrows, ncols = _compute_bounded_grid_frame(
        study_bounds_m,
        desired_cell_m=desired,
        margin_cells=2,
    )
    xs = origin_x + (np.arange(ncols, dtype=np.float64) + 0.5) * cell
    ys = origin_y + (np.arange(nrows, dtype=np.float64) + 0.5) * cell
    xx_m, yy_m = np.meshgrid(xs, ys)

    try:
        z_lin = griddata(pts_xy, pts_z, (xx_m, yy_m), method="linear")
    except QhullError:
        z_lin = np.full((nrows, ncols), np.nan, dtype=np.float64)

    nan_mask = ~np.isfinite(z_lin)
    if np.any(nan_mask):
        z_near = griddata(pts_xy, pts_z, (xx_m, yy_m), method="nearest")
        z_lin = np.where(nan_mask, z_near, z_lin)

    return TerrainGrid(
        elevations_m=np.asarray(z_lin, dtype=np.float64),
        cell_size_m=cell,
        origin_x_m=origin_x,
        origin_y_m=origin_y,
        source="elevation_points",
    )


def _load_dem_grid_dict(
    dem_grid: dict[str, Any],
    study_bounds_m: tuple[float, float, float, float],
) -> TerrainGrid | None:
    if not isinstance(dem_grid, dict):
        raise ValueError("dem_grid 必须为字典对象。")
    if "elevations_m" not in dem_grid:
        raise ValueError("dem_grid 缺少 elevations_m 二维数组。")

    raw_elev = dem_grid["elevations_m"]
    if isinstance(raw_elev, np.ndarray):
        if raw_elev.dtype == np.bool_:
            raise ValueError("dem_grid.elevations_m 不能为布尔数组。")
        arr = raw_elev.astype(np.float64, copy=True)
    elif isinstance(raw_elev, (list, tuple)):
        rows_clean: list[list[float]] = []
        for row in raw_elev:
            if not isinstance(row, (list, tuple, np.ndarray)):
                raise ValueError("dem_grid.elevations_m 必须为二维数组。")
            r_vals: list[float] = []
            for v in row:
                if v is None:
                    r_vals.append(math.nan)
                elif isinstance(v, bool):
                    raise ValueError("dem_grid.elevations_m 不能包含布尔值。")
                elif isinstance(v, (int, float, Decimal, np.number)):
                    fv = float(v)
                    if math.isinf(fv):
                        raise ValueError("dem_grid.elevations_m 不能包含 Inf。")
                    r_vals.append(fv)
                else:
                    raise ValueError("dem_grid.elevations_m 必须包含有限数值或 NaN。")
            rows_clean.append(r_vals)
        try:
            arr = np.asarray(rows_clean, dtype=np.float64)
        except ValueError as exc:
            raise ValueError("dem_grid.elevations_m 行列长度不一致。") from exc
    else:
        raise ValueError("dem_grid.elevations_m 必须为二维数组。")

    if arr.ndim != 2 or arr.shape[0] < 1 or arr.shape[1] < 1:
        raise ValueError("dem_grid.elevations_m 必须为非空二维数组。")
    if np.any(np.isinf(arr)):
        raise ValueError("dem_grid.elevations_m 不能包含 Inf。")
    if not np.any(np.isfinite(arr)):
        return None

    cell = float(_validate_float(dem_grid.get("cell_size_m"), "dem_grid.cell_size_m", min_val=0.0, strict_min=True))
    ox = float(_validate_float(dem_grid.get("origin_x_m"), "dem_grid.origin_x_m"))
    oy = float(_validate_float(dem_grid.get("origin_y_m"), "dem_grid.origin_y_m"))

    minx, miny, maxx, maxy = study_bounds_m
    if dem_grid.get("origin_relative") is True:
        ox += minx
        oy += miny

    nrows, ncols = arr.shape
    raw_y_origin = dem_grid.get("y_origin")
    if raw_y_origin is not None:
        y_mode = str(raw_y_origin).strip().lower()
        if y_mode not in ("bottom", "south", "top", "north"):
            raise ValueError("dem_grid.y_origin 必须为 'bottom' 或 'top'。")
        top_down = y_mode in ("top", "north")
    else:
        # Default south-up (Cartesian); auto-detect north-down only if south-up misses parcel Y span while north-down hits.
        ov_bottom = min(oy + nrows * cell, maxy) - max(oy, miny)
        ov_top = min(oy, maxy) - max(oy - nrows * cell, miny)
        top_down = ov_bottom <= 0.0 and ov_top > 0.0

    if top_down:
        arr = np.flipud(arr)
        oy = oy - nrows * cell

    grid = TerrainGrid(
        elevations_m=arr,
        cell_size_m=cell,
        origin_x_m=ox,
        origin_y_m=oy,
        source="dem_grid",
    )

    if nrows > MAX_GRID_DIM or ncols > MAX_GRID_DIM:
        out_ox, out_oy, out_cell, out_r, out_c = _compute_bounded_grid_frame(
            study_bounds_m,
            desired_cell_m=cell,
            margin_cells=2,
        )
        xs = out_ox + (np.arange(out_c, dtype=np.float64) + 0.5) * out_cell
        ys = out_oy + (np.arange(out_r, dtype=np.float64) + 0.5) * out_cell
        xx_m, yy_m = np.meshgrid(xs, ys)
        resampled = grid.sample_xy(xx_m, yy_m)
        if not np.any(np.isfinite(resampled)):
            return None
        return TerrainGrid(
            elevations_m=resampled,
            cell_size_m=out_cell,
            origin_x_m=out_ox,
            origin_y_m=out_oy,
            source="dem_grid",
        )
    return grid


def load_terrain_grid(
    *,
    plane: _Plane,
    study_bounds_m: tuple[float, float, float, float],
    dem_path: str | Path | None = None,
    elevation_points: Any = None,
    dem_grid: dict[str, Any] | None = None,
    grid_cell_size_m: float | None = None,
    allowed_dem_root: str | Path | None = None,
) -> TerrainGrid | None:
    """Ingest terrain from GeoTIFF DEM, elevation points/contours, or programmatic `dem_grid`."""
    if dem_path is not None and not (isinstance(dem_path, str) and not dem_path.strip()):
        return _load_geotiff_grid(
            dem_path,
            plane,
            study_bounds_m,
            grid_cell_size_m=grid_cell_size_m,
            allowed_root=allowed_dem_root,
        )
    if dem_grid is not None:
        return _load_dem_grid_dict(dem_grid, study_bounds_m)
    if elevation_points is not None:
        return _load_elevation_points_grid(
            elevation_points,
            plane,
            study_bounds_m,
            grid_cell_size_m=grid_cell_size_m,
        )
    return None


def _pad_linear_extrapolate(arr: np.ndarray) -> np.ndarray:
    """Pad a 2D array by 1 cell on all sides via linear extrapolation (exact for planar ramps)."""
    nrows, ncols = arr.shape
    padded = np.empty((nrows + 2, ncols + 2), dtype=np.float64)
    padded[1:-1, 1:-1] = arr
    if nrows >= 2:
        padded[0, 1:-1] = 2.0 * arr[0, :] - arr[1, :]
        padded[-1, 1:-1] = 2.0 * arr[-1, :] - arr[-2, :]
    else:
        padded[0, 1:-1] = arr[0, :]
        padded[-1, 1:-1] = arr[0, :]
    if ncols >= 2:
        padded[:, 0] = 2.0 * padded[:, 1] - padded[:, 2]
        padded[:, -1] = 2.0 * padded[:, -2] - padded[:, -3]
    else:
        padded[:, 0] = padded[:, 1]
        padded[:, -1] = padded[:, 1]
    return padded


def compute_horn_slope_aspect(
    elevations_m: np.ndarray | list[list[float]],
    cell_size_m: float,
    *,
    mask: np.ndarray | None = None,
    y_increases_down: bool = False,
) -> dict[str, Any]:
    """Compute Horn 3x3 terrain gradient, slope (%), aspect (deg), and >25 deg steep area share.

    Parameters
    ----------
    elevations_m:
        2D elevation array in meters (`NaN` marks nodata).
    cell_size_m:
        Square grid spacing in meters (`> 0`).
    mask:
        Optional boolean 2D parcel mask matching `elevations_m.shape`.
    y_increases_down:
        `False` for south-up Cartesian grids (row 0 = South, default in `TerrainGrid`);
        `True` for north-down raster grids (row 0 = North).
    """
    cell = float(_validate_float(cell_size_m, "cell_size_m", min_val=0.0, strict_min=True))
    z = np.asarray(elevations_m, dtype=np.float64)
    if z.ndim != 2 or z.size == 0:
        raise ValueError("elevations_m 必须为非空二维数组。")

    if mask is not None:
        m = np.asarray(mask, dtype=bool)
        if m.shape != z.shape:
            raise ValueError("mask 形状必须与 elevations_m 一致。")
    else:
        m = np.ones(z.shape, dtype=bool)

    zp = _pad_linear_extrapolate(z)
    # Row 0..N-1 in zp[1:-1, 1:-1]
    if y_increases_down:
        nw, n, ne = zp[:-2, :-2], zp[:-2, 1:-1], zp[:-2, 2:]
        w, e = zp[1:-1, :-2], zp[1:-1, 2:]
        sw, s, se = zp[2:, :-2], zp[2:, 1:-1], zp[2:, 2:]
    else:
        sw, s, se = zp[:-2, :-2], zp[:-2, 1:-1], zp[:-2, 2:]
        w, e = zp[1:-1, :-2], zp[1:-1, 2:]
        nw, n, ne = zp[2:, :-2], zp[2:, 1:-1], zp[2:, 2:]

    dz_dx = ((ne + 2.0 * e + se) - (nw + 2.0 * w + sw)) / (8.0 * cell)
    dz_dy = ((nw + 2.0 * n + ne) - (sw + 2.0 * s + se)) / (8.0 * cell)

    # For valid finite cells bordering NaN (e.g. tightly-clipped small rasters),
    # fall back to finite centered or one-sided orthogonal axial differences.
    c = zp[1:-1, 1:-1]
    c_fin = np.isfinite(c)
    e_fin, w_fin = np.isfinite(e), np.isfinite(w)
    n_fin, s_fin = np.isfinite(n), np.isfinite(s)
    with np.errstate(invalid="ignore"):
        fb_dx = np.where(
            e_fin & w_fin,
            (e - w) / (2.0 * cell),
            np.where(
                e_fin & c_fin,
                (e - c) / cell,
                np.where(w_fin & c_fin, (c - w) / cell, np.nan),
            ),
        )
        fb_dy = np.where(
            n_fin & s_fin,
            (n - s) / (2.0 * cell),
            np.where(
                n_fin & c_fin,
                (n - c) / cell,
                np.where(s_fin & c_fin, (c - s) / cell, np.nan),
            ),
        )
    dz_dx = np.where(c_fin, np.where(np.isfinite(dz_dx), dz_dx, fb_dx), np.nan)
    dz_dy = np.where(c_fin, np.where(np.isfinite(dz_dy), dz_dy, fb_dy), np.nan)

    slope_ratio = np.hypot(dz_dx, dz_dy)
    slope_pct = slope_ratio * 100.0
    slope_deg = np.degrees(np.arctan(slope_ratio))

    # Aspect: compass azimuth of steepest downhill vector (-dz_dx, -dz_dy), 0=N, 90=E, 180=S, 270=W
    with np.errstate(invalid="ignore"):
        aspect_deg = (np.degrees(np.arctan2(-dz_dx, -dz_dy)) + 360.0) % 360.0
    aspect_deg = np.where(np.isfinite(slope_ratio) & (slope_ratio > 1e-12), aspect_deg, np.nan)

    valid_elev_mask = m & np.isfinite(z)
    valid_grad_mask = valid_elev_mask & np.isfinite(slope_pct) & np.isfinite(slope_deg)

    valid_elev = z[valid_elev_mask]
    valid_pct = slope_pct[valid_grad_mask]
    valid_deg = slope_deg[valid_grad_mask]

    n_elev = int(valid_elev.size)
    n_grad = int(valid_pct.size)

    return {
        "slope_pct_grid": slope_pct,
        "slope_deg_grid": slope_deg,
        "aspect_deg_grid": aspect_deg,
        "valid_cell_count": n_elev,
        "valid_gradient_cell_count": n_grad,
        "mean_slope_pct": round(float(np.mean(valid_pct)), 3) if n_grad > 0 else None,
        "max_slope_pct": round(float(np.max(valid_pct)), 3) if n_grad > 0 else None,
        "min_slope_pct": round(float(np.min(valid_pct)), 3) if n_grad > 0 else None,
        "mean_slope_deg": round(float(np.mean(valid_deg)), 3) if n_grad > 0 else None,
        "max_slope_deg": round(float(np.max(valid_deg)), 3) if n_grad > 0 else None,
        "min_elevation_m": round(float(np.min(valid_elev)), 3) if n_elev > 0 else None,
        "max_elevation_m": round(float(np.max(valid_elev)), 3) if n_elev > 0 else None,
        "mean_elevation_m": round(float(np.mean(valid_elev)), 3) if n_elev > 0 else None,
        "steep_area_gt25_pct": (
            round(float(np.mean(valid_deg > STEEP_SLOPE_DEG_THRESHOLD) * 100.0), 3)
            if n_grad > 0
            else None
        ),
    }


def _solve_balanced_z(z_samples: np.ndarray, compaction_factor: float) -> float:
    """Solve monotonic `sum(max(z_i - z, 0)) - k * sum(max(z - z_i, 0)) = 0` via exact bisection."""
    lo = float(np.min(z_samples))
    hi = float(np.max(z_samples))
    if hi - lo <= 1e-9:
        return 0.5 * (lo + hi)
    for _ in range(64):
        mid = 0.5 * (lo + hi)
        v_cut = float(np.sum(np.maximum(z_samples - mid, 0.0)))
        v_fill = float(np.sum(np.maximum(mid - z_samples, 0.0)))
        diff = v_cut - compaction_factor * v_fill
        if diff > 0.0:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _sample_pad_cells(
    pad_proj: Any,
    grid: TerrainGrid,
    grid_xx: np.ndarray,
    grid_yy: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float, int, int]:
    """Return `(x_pts, y_pts, z_pts, dx_cell, dy_cell, total_count, finite_count)` inside `pad_proj`."""
    in_pad_geom = contains_xy(pad_proj, grid_xx, grid_yy)
    total_coarse = int(np.count_nonzero(in_pad_geom))
    if total_coarse >= 16:
        in_pad_valid = in_pad_geom & np.isfinite(grid.elevations_m)
        finite_count = int(np.count_nonzero(in_pad_valid))
        return (
            grid_xx[in_pad_valid],
            grid_yy[in_pad_valid],
            grid.elevations_m[in_pad_valid],
            grid.cell_size_m,
            grid.cell_size_m,
            total_coarse,
            finite_count,
        )

    # Local fine sub-grid for small pads so cut-fill integration remains accurate
    minx, miny, maxx, maxy = pad_proj.bounds
    w = max(maxx - minx, 1e-3)
    h = max(maxy - miny, 1e-3)
    nx = max(12, min(24, int(math.ceil(w / max(grid.cell_size_m * 0.5, 1.0)))))
    ny = max(12, min(24, int(math.ceil(h / max(grid.cell_size_m * 0.5, 1.0)))))
    dx = w / nx
    dy = h / ny
    xs = minx + (np.arange(nx, dtype=np.float64) + 0.5) * dx
    ys = miny + (np.arange(ny, dtype=np.float64) + 0.5) * dy
    sx, sy = np.meshgrid(xs, ys)
    inside = contains_xy(pad_proj, sx, sy)
    total_fine = int(np.count_nonzero(inside))
    if total_fine == 0:
        c = pad_proj.representative_point()
        z_c = grid.sample_xy(float(c.x), float(c.y))
        if np.isfinite(z_c):
            return (
                np.array([float(c.x)], dtype=np.float64),
                np.array([float(c.y)], dtype=np.float64),
                np.array([float(z_c)], dtype=np.float64),
                w,
                h,
                1,
                1,
            )
        return np.empty(0), np.empty(0), np.empty(0), dx, dy, 1, 0

    sz = grid.sample_xy(sx[inside], sy[inside])
    finite = np.isfinite(sz)
    finite_count = int(np.count_nonzero(finite))
    return sx[inside][finite], sy[inside][finite], sz[finite], dx, dy, total_fine, finite_count


def _build_zone_polygon(
    pad_proj: Any,
    xs: np.ndarray,
    ys: np.ndarray,
    dx: float,
    dy: float,
) -> Any | None:
    if xs.size == 0:
        return None
    hx = 0.5 * dx
    hy = 0.5 * dy
    boxes = [box(float(x) - hx, float(y) - hy, float(x) + hx, float(y) + hy) for x, y in zip(xs, ys)]
    merged = unary_union(boxes)
    clipped = _extract_polygonal(merged.intersection(pad_proj))
    return clipped


def _evaluate_pad_perimeter_walls(
    pad_proj: Any,
    grid: TerrainGrid,
    z_pad: float,
    max_retaining_wall_m: float,
) -> tuple[float | None, list[LineString]]:
    """Sample natural ground along pad perimeter rings and extract segments exceeding wall cap."""
    rings: list[LineString] = []
    for poly in _iter_polygons(pad_proj):
        rings.append(LineString(poly.exterior.coords))
        for interior in poly.interiors:
            rings.append(LineString(interior.coords))

    max_wall: float | None = None
    violation_lines: list[LineString] = []

    for ring in rings:
        ring_len = float(ring.length)
        if ring_len <= 1e-6:
            continue
        step = max(1.0, min(grid.cell_size_m, 2.0, ring_len / 16.0))
        edge_step = max(step, ring_len / 256.0)
        coords = list(ring.coords)
        sample_pts: list[tuple[float, float]] = []
        for i in range(len(coords) - 1):
            x0, y0 = float(coords[i][0]), float(coords[i][1])
            x1, y1 = float(coords[i + 1][0]), float(coords[i + 1][1])
            seg_len = math.hypot(x1 - x0, y1 - y0)
            if seg_len <= 1e-9:
                continue
            sub_n = max(1, min(64, int(math.ceil(seg_len / edge_step))))
            if not sample_pts:
                sample_pts.append((x0, y0))
            for j in range(1, sub_n + 1):
                t = j / float(sub_n)
                sample_pts.append((x0 + t * (x1 - x0), y0 + t * (y1 - y0)))

        if len(sample_pts) < 2:
            continue
        n_seg = len(sample_pts) - 1
        xs = np.array([p[0] for p in sample_pts], dtype=np.float64)
        ys = np.array([p[1] for p in sample_pts], dtype=np.float64)
        zs = grid.sample_xy(xs, ys)

        walls = np.abs(z_pad - zs)
        finite_walls = walls[np.isfinite(walls)]
        if finite_walls.size > 0:
            ring_max = float(np.max(finite_walls))
            max_wall = ring_max if max_wall is None else max(max_wall, ring_max)

        # Group contiguous violating perimeter segments
        cur_coords: list[tuple[float, float]] = []
        for idx in range(n_seg):
            w0, w1 = walls[idx], walls[idx + 1]
            is_viol = (
                (math.isfinite(w0) and w0 > max_retaining_wall_m + 1e-6)
                or (math.isfinite(w1) and w1 > max_retaining_wall_m + 1e-6)
            )
            if is_viol:
                p0 = (float(xs[idx]), float(ys[idx]))
                p1 = (float(xs[idx + 1]), float(ys[idx + 1]))
                if not cur_coords:
                    cur_coords = [p0, p1]
                else:
                    cur_coords.append(p1)
            else:
                if len(cur_coords) >= 2:
                    violation_lines.append(LineString(cur_coords))
                cur_coords = []
        if len(cur_coords) >= 2:
            violation_lines.append(LineString(cur_coords))

    return max_wall, violation_lines


def _evaluate_road(
    road_item: dict[str, Any],
    idx: int,
    plane: _Plane,
    grid: TerrainGrid,
    road_sample_step_m: float,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Sample DEM along road polyline every `road_sample_step_m`, checking grade caps & flat drainage."""
    props = road_item.get("properties") if isinstance(road_item.get("properties"), dict) else {}
    raw_id = _first_present(road_item, props, ("id", "road_ref", "road_id"))
    road_id = str(raw_id).strip() if raw_id is not None and str(raw_id).strip() else f"road_{idx + 1}"
    raw_name = _first_present(road_item, props, ("name",))
    road_name = str(raw_name if raw_name is not None else road_id).strip()[:120]
    road_class, max_allowed_pct = _normalize_road_class(
        _first_present(road_item, props, ("road_class", "level"))
    )

    line_geoms_wgs = extract_geometries(road_item.get("geometry", road_item), allowed_kinds=_LINE_KINDS)
    lines_proj: list[LineString] = []
    for g in line_geoms_wgs:
        lines_proj.extend(_iter_linestrings(plane.project(g)))

    total_length_m = sum(float(ln.length) for ln in lines_proj)
    seg_grades: list[float] = []
    seg_lengths: list[float] = []
    total_eval_length_m = 0.0
    skipped_nan_segments = 0
    road_violations: list[dict[str, Any]] = []
    road_warnings: list[dict[str, Any]] = []
    overlay_feats: list[dict[str, Any]] = []

    station_offset = 0.0
    for ln in lines_proj:
        ln_len = float(ln.length)
        if ln_len <= 1e-6:
            continue
        n_segs = max(1, int(math.ceil(ln_len / road_sample_step_m)))
        dists = np.linspace(0.0, ln_len, n_segs + 1)
        pts = [ln.interpolate(float(d)) for d in dists]
        xs = np.array([float(p.x) for p in pts], dtype=np.float64)
        ys = np.array([float(p.y) for p in pts], dtype=np.float64)
        zs = grid.sample_xy(xs, ys)

        cur_viol_coords: list[tuple[float, float]] = []
        cur_viol_max_grade = 0.0

        def _flush_viol() -> None:
            nonlocal cur_viol_coords, cur_viol_max_grade
            if len(cur_viol_coords) >= 2:
                gj = safe_geojson_output(plane, LineString(cur_viol_coords))
                if gj is not None:
                    overlay_feats.append({
                        "type": "Feature",
                        "geometry": gj,
                        "properties": {
                            "layer": "steep_road_violation",
                            "road_id": road_id,
                            "road_name": road_name,
                            "road_class": road_class,
                            "max_grade_pct": round(cur_viol_max_grade, 3),
                            "max_allowed_grade_pct": max_allowed_pct,
                            "reason_code": "ROAD_LONGITUDINAL_SLOPE_EXCEEDED",
                        },
                    })
            cur_viol_coords = []
            cur_viol_max_grade = 0.0

        for k in range(n_segs):
            ds = float(dists[k + 1] - dists[k])
            if ds <= 1e-6:
                _flush_viol()
                continue
            total_eval_length_m += ds
            z0, z1 = float(zs[k]), float(zs[k + 1])
            if not (math.isfinite(z0) and math.isfinite(z1)):
                skipped_nan_segments += 1
                _flush_viol()
                continue
            dz = z1 - z0
            grade_pct = abs(dz) / ds * 100.0
            seg_grades.append(grade_pct)
            seg_lengths.append(ds)

            if grade_pct > max_allowed_pct + 1e-6:
                road_violations.append({
                    "code": "ROAD_LONGITUDINAL_SLOPE_EXCEEDED",
                    "severity": "blocked",
                    "road_id": road_id,
                    "road_name": road_name,
                    "road_class": road_class,
                    "start_station_m": round(station_offset + float(dists[k]), 2),
                    "end_station_m": round(station_offset + float(dists[k + 1]), 2),
                    "grade_pct": round(grade_pct, 3),
                    "max_allowed_grade_pct": max_allowed_pct,
                    "dz_m": round(dz, 3),
                    "ds_m": round(ds, 3),
                })
                p0 = (float(xs[k]), float(ys[k]))
                p1 = (float(xs[k + 1]), float(ys[k + 1]))
                if not cur_viol_coords:
                    cur_viol_coords = [p0, p1]
                else:
                    cur_viol_coords.append(p1)
                cur_viol_max_grade = max(cur_viol_max_grade, grade_pct)
            else:
                _flush_viol()

        _flush_viol()
        station_offset += ln_len

    if not seg_grades:
        summary = {
            "road_id": road_id,
            "name": road_name,
            "road_class": road_class,
            "max_allowed_grade_pct": max_allowed_pct,
            "length_m": round(total_length_m, 3),
            "sampled_segment_count": 0,
            "skipped_nan_segments": skipped_nan_segments,
            "dem_coverage_pct": 0.0,
            "partial_dem_coverage": False,
            "max_grade_pct": None,
            "min_grade_pct": None,
            "mean_grade_pct": None,
            "violation_segment_count": 0,
            "violations": [],
            "warnings": [],
            "status": "insufficient_data",
            "reason_code": "ROAD_OUTSIDE_DEM_COVERAGE",
        }
        return summary, [], [], overlay_feats

    max_grade = max(seg_grades)
    min_grade = min(seg_grades)
    total_sampled_len = sum(seg_lengths)
    mean_grade = (
        sum(g * s for g, s in zip(seg_grades, seg_lengths)) / total_sampled_len
        if total_sampled_len > 0.0
        else sum(seg_grades) / len(seg_grades)
    )
    dem_coverage_pct = (
        round((total_sampled_len / total_eval_length_m) * 100.0, 2)
        if total_eval_length_m > 0.0
        else 0.0
    )
    partial_dem_coverage = skipped_nan_segments > 0

    if min_grade < MIN_DRAINAGE_GRADE_PCT - 1e-9:
        road_warnings.append({
            "code": "DRAINAGE_SLOPE_TOO_FLAT",
            "severity": "warning",
            "road_id": road_id,
            "road_name": road_name,
            "road_class": road_class,
            "min_grade_pct": round(min_grade, 3),
            "min_required_pct": MIN_DRAINAGE_GRADE_PCT,
            "suggestion": "道路最小纵坡小于 0.3%，建议增设锯齿形偏沟或优化道路竖向纵坡以满足排水要求。",
        })

    if road_violations:
        status = "blocked"
        reason_code = "ROAD_LONGITUDINAL_SLOPE_EXCEEDED"
    elif partial_dem_coverage:
        status = "insufficient_data"
        reason_code = "PARTIAL_DEM_NODATA"
    else:
        status = "ok"
        reason_code = "OK"

    summary = {
        "road_id": road_id,
        "name": road_name,
        "road_class": road_class,
        "max_allowed_grade_pct": max_allowed_pct,
        "length_m": round(total_length_m, 3),
        "sampled_segment_count": len(seg_grades),
        "skipped_nan_segments": skipped_nan_segments,
        "dem_coverage_pct": dem_coverage_pct,
        "partial_dem_coverage": partial_dem_coverage,
        "max_grade_pct": round(max_grade, 3),
        "min_grade_pct": round(min_grade, 3),
        "mean_grade_pct": round(mean_grade, 3),
        "violation_segment_count": len(road_violations),
        "violations": road_violations,
        "warnings": road_warnings,
        "status": status,
        "reason_code": reason_code,
    }
    return summary, road_violations, road_warnings, overlay_feats


def _insufficient_result(
    *,
    reason_code: str,
    missing_inputs: list[str],
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    return {
        "operator_rev": VERTICAL_GRADING_REV,
        "analysis_crs": analysis_crs,
        "status": "insufficient_data",
        "reason_code": reason_code,
        "missing_inputs": missing_inputs,
        "terrain_source": None,
        "terrain_summary": None,
        "earthwork_summary": None,
        "pads": [],
        "road_slopes": [],
        "scene_ir_elevation_patch": {},
        "violations": [],
        "warnings": [],
        "overlay_geojson": {"type": "FeatureCollection", "features": []},
        "disclaimer": LEGAL_DISCLAIMER,
    }


def solve_vertical_grading(
    parcel_boundary: Any,
    pads: list[dict[str, Any]] | None = None,
    roads: list[dict[str, Any]] | None = None,
    *,
    dem_path: str | Path | None = None,
    elevation_points: Any = None,
    dem_grid: dict[str, Any] | None = None,
    design_flood_level_m: float | None = None,
    flood_freeboard_m: float = DEFAULT_FLOOD_FREEBOARD_M,
    compaction_factor: float = DEFAULT_COMPACTION_FACTOR,
    max_retaining_wall_m: float = DEFAULT_MAX_RETAINING_WALL_M,
    road_sample_step_m: float = DEFAULT_ROAD_SAMPLE_STEP_M,
    analysis_crs: str | None = "auto",
    grid_cell_size_m: float | None = None,
    allowed_dem_root: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate terrain slope, flood-safe balanced pad elevations, cut-fill balance & road slopes."""
    # 1. Validate scalar engineering parameters upfront (reject bool / NaN / Inf / negative)
    norm_crs = _normalize_analysis_crs(analysis_crs)
    k_compact = float(_validate_float(compaction_factor, "compaction_factor", min_val=0.0, strict_min=True, max_val=5.0))
    wall_limit = float(_validate_float(max_retaining_wall_m, "max_retaining_wall_m", min_val=0.0, max_val=100.0))
    freeboard = float(_validate_float(flood_freeboard_m, "flood_freeboard_m", min_val=0.0, max_val=50.0))
    flood_level = _validate_float(design_flood_level_m, "design_flood_level_m", allow_none=True)
    road_step = float(_validate_float(road_sample_step_m, "road_sample_step_m", min_val=0.0, strict_min=True, max_val=500.0))
    cell_override = _validate_float(grid_cell_size_m, "grid_cell_size_m", allow_none=True, min_val=0.25, max_val=500.0)
    flood_floor_m = (flood_level + freeboard) if flood_level is not None else None

    if pads is not None and not isinstance(pads, (list, tuple)):
        raise ValueError("pads 必须为对象列表或空。")
    if roads is not None and not isinstance(roads, (list, tuple)):
        raise ValueError("roads 必须为对象列表或空。")

    # 2. Extract parcel boundary (C3 honesty if absent)
    parcel_geoms = extract_geometries(parcel_boundary, allowed_kinds=_POLY_KINDS) if parcel_boundary is not None else []
    if not parcel_geoms:
        return _insufficient_result(
            reason_code="MISSING_PARCEL_BOUNDARY",
            missing_inputs=["parcel_boundary"],
        )
    parcel_wgs = unary_union(parcel_geoms)

    # Collect geometries for unified metric CRS plane
    geom_pool: list[Any] = [parcel_wgs]
    pad_items = list(pads or [])
    road_items = list(roads or [])

    parsed_pads: list[dict[str, Any]] = []
    seen_pad_ids: set[str] = set()
    for idx, p_item in enumerate(pad_items):
        if not isinstance(p_item, dict):
            raise ValueError("pads 每一项必须为对象字典。")
        p_props = p_item.get("properties") if isinstance(p_item.get("properties"), dict) else {}
        raw_id = _first_present(p_item, p_props, ("id", "building_id", "pad_id"))
        pad_id = str(raw_id).strip() if raw_id is not None and str(raw_id).strip() else f"pad_{idx + 1}"
        if pad_id in seen_pad_ids:
            raise ValueError(f"DUPLICATE_PAD_ID: 检测到重复台地标识 ({pad_id})。")
        seen_pad_ids.add(pad_id)
        raw_name = _first_present(p_item, p_props, ("name",))
        pad_name = str(raw_name if raw_name is not None else pad_id).strip()[:120]
        p_geoms = extract_geometries(p_item.get("geometry", p_item), allowed_kinds=_POLY_KINDS)
        if not p_geoms:
            raise ValueError(f"台地 {pad_id} 缺少有效多边形 geometry。")
        p_wgs = unary_union(p_geoms)
        raw_z = p_item["design_z_m"] if p_item.get("design_z_m") is not None else p_props.get("design_z_m")
        caller_z = _validate_float(raw_z, f"pads[{pad_id}].design_z_m", allow_none=True)
        geom_pool.append(p_wgs)
        parsed_pads.append({
            "pad_id": pad_id,
            "name": pad_name,
            "wgs_geom": p_wgs,
            "caller_design_z_m": caller_z,
        })

    for idx, r_item in enumerate(road_items):
        if not isinstance(r_item, dict):
            raise ValueError("roads 每一项必须为对象字典。")
        r_props = r_item.get("properties") if isinstance(r_item.get("properties"), dict) else {}
        raw_rid = _first_present(r_item, r_props, ("id", "road_ref", "road_id"))
        road_id = str(raw_rid).strip() if raw_rid is not None and str(raw_rid).strip() else f"road_{idx + 1}"
        r_geoms = extract_geometries(r_item.get("geometry", r_item), allowed_kinds=_LINE_KINDS)
        if not r_geoms:
            raise ValueError(f"道路 {road_id} 缺少有效线几何 geometry。")
        geom_pool.extend(r_geoms)

    plane = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=norm_crs)
    crs_str = plane.dst.to_string()

    parcel_proj = _extract_polygonal(plane.project(parcel_wgs))
    if parcel_proj is None:
        return _insufficient_result(
            reason_code="MISSING_PARCEL_BOUNDARY",
            missing_inputs=["parcel_boundary"],
            analysis_crs=crs_str,
        )

    study_geoms_proj = [parcel_proj]
    for p in parsed_pads:
        proj_geom = _extract_polygonal(plane.project(p["wgs_geom"]))
        if proj_geom is None:
            raise ValueError(f"台地 {p['pad_id']} 投影后无有效多边形面积。")
        p["proj_geom"] = proj_geom
        study_geoms_proj.append(proj_geom)
    for r_item in road_items:
        for g in extract_geometries(r_item.get("geometry", r_item), allowed_kinds=_LINE_KINDS):
            study_geoms_proj.append(plane.project(g))

    all_bounds = [g.bounds for g in study_geoms_proj if g is not None and not g.is_empty]
    study_bounds_m = (
        min(b[0] for b in all_bounds),
        min(b[1] for b in all_bounds),
        max(b[2] for b in all_bounds),
        max(b[3] for b in all_bounds),
    )

    # 3. Load terrain grid (strict C3 honesty if absent or no coverage over parcel)
    grid = load_terrain_grid(
        plane=plane,
        study_bounds_m=study_bounds_m,
        dem_path=dem_path,
        elevation_points=elevation_points,
        dem_grid=dem_grid,
        grid_cell_size_m=cell_override,
        allowed_dem_root=allowed_dem_root,
    )
    if grid is None:
        return _insufficient_result(
            reason_code="MISSING_DEM_OR_ELEVATION_SAMPLES",
            missing_inputs=["dem_or_elevation_samples"],
            analysis_crs=crs_str,
        )

    grid_xx, grid_yy = grid.cell_centers()
    parcel_mask = contains_xy(parcel_proj, grid_xx, grid_yy)
    # Fallback for tiny parcel falling between cell centers: mark nearest center to centroid
    if not np.any(parcel_mask & np.isfinite(grid.elevations_m)):
        c = parcel_proj.representative_point()
        z_c = grid.sample_xy(float(c.x), float(c.y))
        if not np.isfinite(z_c):
            return _insufficient_result(
                reason_code="MISSING_DEM_OR_ELEVATION_SAMPLES",
                missing_inputs=["dem_or_elevation_samples"],
                analysis_crs=crs_str,
            )
        r_idx = int(np.clip(round((float(c.y) - grid.origin_y_m) / grid.cell_size_m - 0.5), 0, grid.shape[0] - 1))
        c_idx = int(np.clip(round((float(c.x) - grid.origin_x_m) / grid.cell_size_m - 0.5), 0, grid.shape[1] - 1))
        parcel_mask[r_idx, c_idx] = True

    # 4. Horn 3x3 terrain slope & aspect over parcel-masked cells
    horn = compute_horn_slope_aspect(
        grid.elevations_m,
        cell_size_m=grid.cell_size_m,
        mask=parcel_mask,
        y_increases_down=False,
    )
    if horn["valid_cell_count"] == 0:
        return _insufficient_result(
            reason_code="MISSING_DEM_OR_ELEVATION_SAMPLES",
            missing_inputs=["dem_or_elevation_samples"],
            analysis_crs=crs_str,
        )

    parcel_cell_count = int(np.count_nonzero(parcel_mask))
    parcel_dem_coverage_pct = (
        round((float(horn["valid_cell_count"]) / float(parcel_cell_count)) * 100.0, 2)
        if parcel_cell_count > 0
        else 0.0
    )

    terrain_summary = {
        "mean_slope_pct": horn["mean_slope_pct"],
        "max_slope_pct": horn["max_slope_pct"],
        "min_slope_pct": horn["min_slope_pct"],
        "mean_slope_deg": horn["mean_slope_deg"],
        "max_slope_deg": horn["max_slope_deg"],
        "min_elevation_m": horn["min_elevation_m"],
        "max_elevation_m": horn["max_elevation_m"],
        "mean_elevation_m": horn["mean_elevation_m"],
        "steep_area_gt25_pct": horn["steep_area_gt25_pct"],
        "cell_size_m": round(grid.cell_size_m, 3),
        "grid_shape": [grid.shape[0], grid.shape[1]],
        "valid_cell_count": horn["valid_cell_count"],
        "dem_coverage_pct": parcel_dem_coverage_pct,
    }

    # 5. Balanced Pad Elevations, Cut-Fill Earthwork & Retaining Wall Check
    pad_results: list[dict[str, Any]] = []
    scene_ir_patch: dict[str, float] = {}
    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    overlay_features: list[dict[str, Any]] = []
    missing_inputs: list[str] = []

    def _add_missing(ref: str) -> None:
        if ref not in missing_inputs:
            missing_inputs.append(ref)

    total_cut = 0.0
    total_fill = 0.0
    max_wall_site: float | None = None
    partial_missing = False
    if parcel_cell_count > 0 and parcel_dem_coverage_pct < 95.0:
        partial_missing = True
        _add_missing("dem_coverage")

    for p in parsed_pads:
        pad_id = p["pad_id"]
        pad_name = p["name"]
        pad_proj = p["proj_geom"]
        caller_z = p["caller_design_z_m"]
        pad_area_m2 = float(pad_proj.area)

        xs_p, ys_p, zs_p, dx_p, dy_p, total_p, finite_p = _sample_pad_cells(
            pad_proj, grid, grid_xx, grid_yy
        )
        coverage_ratio = (float(finite_p) / float(total_p)) if total_p > 0 else 0.0
        pad_dem_coverage_pct = round(coverage_ratio * 100.0, 2)
        covered_area_m2 = pad_area_m2 * coverage_ratio

        if zs_p.size == 0:
            partial_missing = True
            _add_missing("dem_coverage")
            _add_missing(f"pad:{pad_id}")
            pad_results.append({
                "pad_id": pad_id,
                "name": pad_name,
                "area_m2": round(pad_area_m2, 3),
                "covered_area_m2": 0.0,
                "dem_coverage_pct": 0.0,
                "partial_dem_coverage": False,
                "natural_z_min_m": None,
                "natural_z_mean_m": None,
                "natural_z_max_m": None,
                "balanced_z_m": None,
                "design_z_m": round(caller_z, 3) if caller_z is not None else None,
                "elevation_source": "caller_design_z" if caller_z is not None else None,
                "flood_clamped": False,
                "flood_violation": False,
                "cut_volume_m3": None,
                "fill_volume_m3": None,
                "compacted_fill_volume_m3": None,
                "net_earthwork_m3": None,
                "balance_imbalance_pct": None,
                "max_retaining_wall_m_actual": None,
                "retaining_wall_exceeded": False,
                "status": "insufficient_data",
                "reason_code": "PAD_OUTSIDE_DEM_COVERAGE",
            })
            continue

        pad_partial_dem = finite_p < total_p
        if pad_partial_dem:
            partial_missing = True
            _add_missing("dem_coverage")
            _add_missing(f"pad:{pad_id}")

        z_min = float(np.min(zs_p))
        z_mean = float(np.mean(zs_p))
        z_max = float(np.max(zs_p))
        z_balanced = _solve_balanced_z(zs_p, k_compact)

        flood_clamped = False
        flood_violation = False
        if caller_z is not None:
            z_pad = float(caller_z)
            elev_src = "caller_design_z"
            if flood_floor_m is not None and z_pad < flood_floor_m - 1e-6:
                flood_violation = True
                violations.append({
                    "code": "PAD_BELOW_FLOOD_SAFETY_FLOOR",
                    "severity": "blocked",
                    "pad_id": pad_id,
                    "pad_name": pad_name,
                    "design_z_m": round(z_pad, 3),
                    "flood_safety_floor_m": round(flood_floor_m, 3),
                    "shortfall_m": round(flood_floor_m - z_pad, 3),
                })
        else:
            z_pad = z_balanced
            elev_src = "balanced_cut_fill"
            if flood_floor_m is not None and z_pad < flood_floor_m:
                z_pad = flood_floor_m
                flood_clamped = True
                elev_src = "flood_floor_clamped"

        # Integrate earthwork strictly over DEM-covered area (never extrapolate missing nodata to 100%)
        d_area = covered_area_m2 / float(zs_p.size)
        cut_depths = np.maximum(zs_p - z_pad, 0.0)
        fill_depths = np.maximum(z_pad - zs_p, 0.0)
        cut_vol = float(np.sum(cut_depths) * d_area)
        fill_vol = float(np.sum(fill_depths) * d_area)
        compacted_fill = k_compact * fill_vol
        net_ew = cut_vol - compacted_fill
        denom = cut_vol + fill_vol
        imbalance_pct = 0.0 if denom < 1e-9 else abs(net_ew) / max(denom, 1e-6) * 100.0

        total_cut += cut_vol
        total_fill += fill_vol

        # Cut & fill semantic overlay polygons clipped to pad boundary
        cut_mask = cut_depths > 0.05
        if np.any(cut_mask):
            cut_poly = _build_zone_polygon(pad_proj, xs_p[cut_mask], ys_p[cut_mask], dx_p, dy_p)
            cut_gj = safe_geojson_output(plane, cut_poly)
            if cut_gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": cut_gj,
                    "properties": {
                        "layer": "cut_zone",
                        "pad_id": pad_id,
                        "pad_name": pad_name,
                        "design_z_m": round(z_pad, 3),
                        "cut_volume_m3": round(cut_vol, 3),
                        "max_cut_depth_m": round(float(np.max(cut_depths)), 3),
                    },
                })

        fill_mask = fill_depths > 0.05
        if np.any(fill_mask):
            fill_poly = _build_zone_polygon(pad_proj, xs_p[fill_mask], ys_p[fill_mask], dx_p, dy_p)
            fill_gj = safe_geojson_output(plane, fill_poly)
            if fill_gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": fill_gj,
                    "properties": {
                        "layer": "fill_zone",
                        "pad_id": pad_id,
                        "pad_name": pad_name,
                        "design_z_m": round(z_pad, 3),
                        "fill_volume_m3": round(fill_vol, 3),
                        "max_fill_depth_m": round(float(np.max(fill_depths)), 3),
                    },
                })

        # Perimeter retaining wall step height check
        max_wall_actual, wall_lines = _evaluate_pad_perimeter_walls(pad_proj, grid, z_pad, wall_limit)
        if max_wall_actual is not None:
            max_wall_site = max_wall_actual if max_wall_site is None else max(max_wall_site, max_wall_actual)
        wall_exceeded = max_wall_actual is not None and max_wall_actual > wall_limit + 1e-6
        if wall_exceeded:
            violations.append({
                "code": "RETAINING_WALL_HEIGHT_EXCEEDED",
                "severity": "blocked",
                "pad_id": pad_id,
                "pad_name": pad_name,
                "max_retaining_wall_m_actual": round(max_wall_actual, 3),
                "max_retaining_wall_m_limit": round(wall_limit, 3),
                "excess_m": round(max_wall_actual - wall_limit, 3),
            })
            for wl in wall_lines:
                wl_gj = safe_geojson_output(plane, wl)
                if wl_gj is not None:
                    overlay_features.append({
                        "type": "Feature",
                        "geometry": wl_gj,
                        "properties": {
                            "layer": "high_retaining_wall",
                            "pad_id": pad_id,
                            "pad_name": pad_name,
                            "max_wall_height_m": round(max_wall_actual, 3),
                            "limit_m": round(wall_limit, 3),
                            "reason_code": "RETAINING_WALL_HEIGHT_EXCEEDED",
                        },
                    })

        if flood_violation:
            pad_status = "blocked"
            pad_reason = "PAD_BELOW_FLOOD_SAFETY_FLOOR"
        elif wall_exceeded:
            pad_status = "blocked"
            pad_reason = "RETAINING_WALL_HEIGHT_EXCEEDED"
        elif pad_partial_dem:
            pad_status = "insufficient_data"
            pad_reason = "PARTIAL_DEM_NODATA"
        else:
            pad_status = "ok"
            pad_reason = "OK"

        z_pad_rounded = round(z_pad, 3)
        if pad_status != "insufficient_data":
            scene_ir_patch[pad_id] = z_pad_rounded

        pad_results.append({
            "pad_id": pad_id,
            "name": pad_name,
            "area_m2": round(pad_area_m2, 3),
            "covered_area_m2": round(covered_area_m2, 3),
            "dem_coverage_pct": pad_dem_coverage_pct,
            "partial_dem_coverage": pad_partial_dem,
            "natural_z_min_m": round(z_min, 3),
            "natural_z_mean_m": round(z_mean, 3),
            "natural_z_max_m": round(z_max, 3),
            "balanced_z_m": round(z_balanced, 3),
            "design_z_m": z_pad_rounded,
            "elevation_source": elev_src,
            "flood_clamped": flood_clamped,
            "flood_violation": flood_violation,
            "cut_volume_m3": round(cut_vol, 3),
            "fill_volume_m3": round(fill_vol, 3),
            "compacted_fill_volume_m3": round(compacted_fill, 3),
            "net_earthwork_m3": round(net_ew, 3),
            "balance_imbalance_pct": round(imbalance_pct, 3),
            "max_retaining_wall_m_actual": round(max_wall_actual, 3) if max_wall_actual is not None else None,
            "retaining_wall_exceeded": wall_exceeded,
            "status": pad_status,
            "reason_code": pad_reason,
        })

    # 6. Road Longitudinal Slope Audit
    road_results: list[dict[str, Any]] = []
    for idx, r_item in enumerate(road_items):
        r_summary, r_viols, r_warns, r_overlays = _evaluate_road(r_item, idx, plane, grid, road_step)
        if r_summary["status"] == "insufficient_data" or r_summary.get("partial_dem_coverage"):
            partial_missing = True
            _add_missing("dem_coverage")
            _add_missing(f"road:{r_summary['road_id']}")
        road_results.append(r_summary)
        violations.extend(r_viols)
        warnings.extend(r_warns)
        overlay_features.extend(r_overlays)

    # 7. Site-wide Earthwork Summary & Overall Verdict
    total_compacted_fill = k_compact * total_fill
    site_net = total_cut - total_compacted_fill
    site_denom = total_cut + total_fill
    site_imbalance = 0.0 if site_denom < 1e-9 else abs(site_net) / max(site_denom, 1e-6) * 100.0

    earthwork_summary = {
        "total_cut_volume_m3": round(total_cut, 3),
        "total_fill_volume_m3": round(total_fill, 3),
        "total_compacted_fill_volume_m3": round(total_compacted_fill, 3),
        "net_earthwork_m3": round(site_net, 3),
        "balance_imbalance_pct": round(site_imbalance, 3),
        "compaction_factor": round(k_compact, 4),
        "design_flood_level_m": round(flood_level, 3) if flood_level is not None else None,
        "flood_freeboard_m": round(freeboard, 3),
        "flood_safety_floor_m": round(flood_floor_m, 3) if flood_floor_m is not None else None,
        "max_retaining_wall_m_limit": round(wall_limit, 3),
        "max_retaining_wall_m_actual": round(max_wall_site, 3) if max_wall_site is not None else None,
        "partial_dem_coverage": any(p.get("partial_dem_coverage") for p in pad_results),
    }

    if violations:
        overall_status = "blocked"
        overall_reason = str(violations[0]["code"])
    elif partial_missing:
        overall_status = "insufficient_data"
        overall_reason = "PARTIAL_DEM_COVERAGE"
        if not missing_inputs:
            missing_inputs.append("dem_coverage")
    else:
        overall_status = "ok"
        overall_reason = "OK"

    return {
        "operator_rev": VERTICAL_GRADING_REV,
        "analysis_crs": crs_str,
        "status": overall_status,
        "reason_code": overall_reason,
        "missing_inputs": missing_inputs,
        "terrain_source": grid.source,
        "terrain_summary": terrain_summary,
        "earthwork_summary": earthwork_summary,
        "pads": pad_results,
        "road_slopes": road_results,
        "scene_ir_elevation_patch": scene_ir_patch,
        "violations": violations,
        "warnings": warnings,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


def _init_terrain_grading_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS terrain_grading_plans (
            project_id VARCHAR NOT NULL,
            plan_id VARCHAR NOT NULL,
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
            scene_ir_patch_json VARCHAR NOT NULL,
            result_digest VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, plan_id)
        )
    """)


class TerrainGradingStore:
    """Isolated DuckDB persistence for L6-C terrain vertical grading plans.

    All writes go strictly to `<project_dir>/harness-proposals.duckdb` (`terrain_grading_plans`).
    Read methods (`list_plans`, `get_plan`) strictly open DuckDB with `read_only=True` and
    `_table_exists_ro`, guaranteeing 0-byte SHA-256 immutability on reads.
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_summary(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "plan_id": row[1],
            "title": row[2],
            "status": row[3],
            "reason_code": row[4],
            "operator_rev": row[5],
            "analysis_crs": row[6],
            "boundary_revision": row[7],
            "project_version": row[8],
            "note": row[9],
            "result": _safe_json_dict(row[10]),
            "scene_ir_elevation_patch": _safe_json_dict(row[11]),
            "result_digest": row[12],
            "created_at": row[13],
        }

    def save_plan(
        self,
        *,
        request_payload: dict[str, Any],
        result: dict[str, Any],
        plan_id: str | None = None,
        title: str | None = None,
        boundary_revision: str | None = None,
        project_version: int | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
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

        clean_plan_id = (
            _check_ref(plan_id, "INVALID_GRADING_PLAN_ID")
            if plan_id is not None
            else f"tgp_{uuid4().hex[:12]}"
        )
        now = _now_iso()
        clean_title = str(title or result.get("title") or "竖向标高与土方平衡方案").strip()[:120]
        status = str(result.get("status") or "insufficient_data")[:32]
        reason_code = str(result.get("reason_code") or "")[:64]
        op_rev = str(result.get("operator_rev") or VERTICAL_GRADING_REV)[:48]
        clean_note = (str(note).strip()[:500] or None) if note is not None else None
        raw_patch = result.get("scene_ir_elevation_patch")
        patch_dict = dict(raw_patch) if isinstance(raw_patch, dict) else {}

        req_json = _encode(request_payload)
        res_json = _encode(result)
        patch_json = _encode(patch_dict)
        res_digest = _digest(result)

        with _DB_LOCK:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_terrain_grading_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    db.execute(
                        """
                        INSERT INTO terrain_grading_plans(
                            project_id, plan_id, title, status, reason_code, operator_rev,
                            analysis_crs, boundary_revision, project_version, note,
                            request_json, result_json, scene_ir_patch_json, result_digest, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            clean_plan_id,
                            clean_title,
                            status,
                            reason_code,
                            op_rev,
                            result.get("analysis_crs"),
                            boundary_revision,
                            project_version,
                            clean_note,
                            req_json,
                            res_json,
                            patch_json,
                            res_digest,
                            now,
                        ],
                    )
                    db.execute("COMMIT")
                except duckdb.ConstraintException as exc:
                    _safe_rollback(db)
                    raise StoreError("DUPLICATE_GRADING_PLAN_ID", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "project_id": self.project_id,
            "plan_id": clean_plan_id,
            "title": clean_title,
            "status": status,
            "reason_code": reason_code,
            "operator_rev": op_rev,
            "scene_ir_elevation_patch": patch_dict,
            "result_digest": res_digest,
            "created_at": now,
        }

    def list_plans(self, limit: int = 30) -> list[dict[str, Any]]:
        cap = parse_store_limit(limit, default=None)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "terrain_grading_plans"):
                    return []
                rows = db.execute(
                    """
                    SELECT project_id, plan_id, title, status, reason_code, operator_rev,
                           analysis_crs, boundary_revision, project_version, note,
                           result_json, scene_ir_patch_json, result_digest, created_at
                    FROM terrain_grading_plans
                    WHERE project_id = ?
                    ORDER BY created_at DESC, plan_id DESC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                return [self._row_to_summary(r) for r in rows]

    def get_plan(self, plan_id: str) -> dict[str, Any] | None:
        clean_id = _check_ref(plan_id, "INVALID_GRADING_PLAN_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "terrain_grading_plans"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, plan_id, title, status, reason_code, operator_rev,
                           analysis_crs, boundary_revision, project_version, note,
                           request_json, result_json, scene_ir_patch_json, result_digest, created_at
                    FROM terrain_grading_plans
                    WHERE project_id = ? AND plan_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                if row is None:
                    return None
                return {
                    "project_id": row[0],
                    "plan_id": row[1],
                    "title": row[2],
                    "status": row[3],
                    "reason_code": row[4],
                    "operator_rev": row[5],
                    "analysis_crs": row[6],
                    "boundary_revision": row[7],
                    "project_version": row[8],
                    "note": row[9],
                    "request": _safe_json_dict(row[10]),
                    "result": _safe_json_dict(row[11]),
                    "scene_ir_elevation_patch": _safe_json_dict(row[12]),
                    "result_digest": row[13],
                    "created_at": row[14],
                }
