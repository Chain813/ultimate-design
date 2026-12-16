"""Engine C: Single-Image Remote-Sensing / Aerial Building Footprint & Height Extraction.

Zero new third-party dependencies (uses bundled `PIL`, `numpy`, `scipy`, `shapely`, `pyproj`,
and `torch` + `transformers` already in WinPython; no `rasterio` or `cv2` required).

Two transparent, peer-reviewed building extraction pipelines:
  1. Footprint Segmentation:
     - `segformer`: Pretrained remote-sensing SegFormer-B0 (`mipedro1/segformer-buildings-segmentation`,
       ~15 MB safetensors downloaded on demand into `UD_USER_DATA_DIR/models/`, auto-fallback to
       `hf-mirror.com` in China) with 512x512 overlapping Hanning-blended tiled inference.
     - `mbi`: Offline pure-CPU Morphological Building Index (Huang & Zhang, 2011, IEEE JSTARS)
       via multi-scale, 4-direction white top-hat morphological profiles + vegetation/shadow suppression.
  2. Height & Floor Inversion:
     - Shadow-Length Photogrammetry: H = L_shadow * tan(sun_altitude), scanning anti-solar rays from
       shadow-casting perimeter pixels using exact GSD and astronomical solar angles.
     - Optional GlobalBuildingAtlas 2025 (Zhu et al., ESSD 2025) height prior calibration for cloudy
       or occluded buildings.
"""

from __future__ import annotations

from collections.abc import Callable
import ctypes
from datetime import datetime, timezone
import json
import logging
import math
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any
import uuid

import numpy as np
from PIL import Image
from pyproj import Transformer
from scipy import ndimage
from shapely.geometry import MultiPoint, Polygon, mapping as shapely_mapping, shape as shapely_shape
from shapely.strtree import STRtree

from src.config.paths import ROOT_DIR, get_writable_gis_downloads_dir, get_writable_user_data_dir

logger = logging.getLogger("ultimateDESIGN.rs_imagery_extractor")

# Allow reasonably large drone/satellite orthophotos while capping working array dimensions below
Image.MAX_IMAGE_PIXELS = 200_000_000

DEFAULT_SEGFORMER_MODELS: tuple[str, ...] = (
    "mipedro1/segformer-buildings-segmentation",
    "songhieng/segformer-b0-building-footprints",
)
HF_CHINA_MIRROR = "https://hf-mirror.com"

MBI_CITATION = (
    "Huang, X., & Zhang, L. (2011). A Multidirectional and Multiscale Morphological Index for "
    "Automatic Building Extraction from Multispectral GeoEye-1 Imagery. PE&RS / IEEE JSTARS."
)
SEGFORMER_CITATION = (
    "Xie et al. (2021) SegFormer (NeurIPS) + Remote-Sensing Building Footprints Checkpoint "
    "(mipedro1/segformer-buildings-segmentation) + Shadow-Length Photogrammetry (H = L * tan(alpha))."
)

_SEGFORMER_CACHE: dict[str, tuple[Any, Any, str]] = {}
_SEGFORMER_LOCK = threading.Lock()
_RUST_KERNEL_LOCK = threading.Lock()
_RUST_KERNEL_LOADED: bool = False
_RUST_KERNEL_LIB: ctypes.CDLL | None = None
_RUST_KERNEL_PATH: str | None = None
_RUST_KERNEL_VERSION: int | None = None
_EXPECTED_RUST_ABI_VERSION = 100


def _candidate_rust_dll_paths() -> list[Path]:
    lib_name = (
        "rs_building_kernel.dll"
        if os.name == "nt"
        else ("librs_building_kernel.dylib" if sys.platform == "darwin" else "librs_building_kernel.so")
    )
    raw_cands: list[Path] = []
    env_override = os.environ.get("UD_RS_KERNEL_PATH", "").strip()
    if env_override:
        raw_cands.append(Path(env_override))
    module_root = Path(__file__).resolve().parents[2]
    raw_cands.extend([
        module_root / "native" / "rs_building_kernel" / "bin" / lib_name,
        ROOT_DIR / "native" / "rs_building_kernel" / "bin" / lib_name,
        ROOT_DIR / "native" / "rs_building_kernel" / "target" / "release" / lib_name,
        get_writable_user_data_dir() / "native" / lib_name,
    ])
    cands: list[Path] = []
    seen: set[str] = set()
    for cand in raw_cands:
        try:
            key = os.path.normcase(str(cand.resolve()))
        except OSError:
            key = os.path.normcase(str(cand))
        if key not in seen:
            seen.add(key)
            cands.append(cand)
    return cands


def _load_rust_kernel() -> ctypes.CDLL | None:
    """Load the optional pure-std Rust C-ABI acceleration DLL once (thread-safe), with Python fallback."""
    global _RUST_KERNEL_LOADED, _RUST_KERNEL_LIB, _RUST_KERNEL_PATH, _RUST_KERNEL_VERSION
    if _RUST_KERNEL_LOADED:
        return _RUST_KERNEL_LIB

    with _RUST_KERNEL_LOCK:
        if _RUST_KERNEL_LOADED:
            return _RUST_KERNEL_LIB
        try:
            for dll_path in _candidate_rust_dll_paths():
                if not dll_path.is_file():
                    continue
                try:
                    lib = ctypes.CDLL(str(dll_path))
                    lib.rs_kernel_version.argtypes = []
                    lib.rs_kernel_version.restype = ctypes.c_int32
                    ver = int(lib.rs_kernel_version())
                    if ver != _EXPECTED_RUST_ABI_VERSION:
                        logger.warning(
                            "Rust kernel ABI mismatch at %s: got %s, expected %s",
                            dll_path,
                            ver,
                            _EXPECTED_RUST_ABI_VERSION,
                        )
                        continue

                    lib.rs_compute_mbi.argtypes = [
                        ctypes.c_void_p,
                        ctypes.c_size_t,
                        ctypes.c_size_t,
                        ctypes.c_void_p,
                        ctypes.c_size_t,
                        ctypes.c_void_p,
                    ]
                    lib.rs_compute_mbi.restype = ctypes.c_int32

                    lib.rs_trace_moore_contour.argtypes = [
                        ctypes.c_void_p,
                        ctypes.c_size_t,
                        ctypes.c_size_t,
                        ctypes.c_int32,
                        ctypes.c_int32,
                        ctypes.c_void_p,
                        ctypes.c_size_t,
                    ]
                    lib.rs_trace_moore_contour.restype = ctypes.c_int32

                    lib.rs_measure_shadows_batch.argtypes = [
                        ctypes.c_void_p,
                        ctypes.c_void_p,
                        ctypes.c_void_p,
                        ctypes.c_size_t,
                        ctypes.c_size_t,
                        ctypes.c_void_p,
                        ctypes.c_void_p,
                        ctypes.c_size_t,
                        ctypes.c_double,
                        ctypes.c_double,
                        ctypes.c_int32,
                        ctypes.c_void_p,
                        ctypes.c_void_p,
                    ]
                    lib.rs_measure_shadows_batch.restype = ctypes.c_int32

                    _RUST_KERNEL_LIB = lib
                    _RUST_KERNEL_PATH = str(dll_path)
                    _RUST_KERNEL_VERSION = ver
                    logger.info("Loaded pure-std Rust building extraction kernel v%d from %s", ver, dll_path)
                    return lib
                except Exception as exc:
                    logger.warning("Failed to load Rust kernel from %s (falling back to Python): %s", dll_path, exc)
            return None
        finally:
            _RUST_KERNEL_LOADED = True


def get_rs_kernel_status() -> dict[str, Any]:
    """Report whether the optional Rust native acceleration DLL is loaded and active."""
    lib = _load_rust_kernel()
    return {
        "rust_available": lib is not None,
        "mode": "rust_cdylib" if lib is not None else "python_fallback",
        "version": _RUST_KERNEL_VERSION,
        "dll_path": _RUST_KERNEL_PATH,
    }


def _rust_compute_mbi(brightness: np.ndarray, scales_px: list[int]) -> np.ndarray | None:
    lib = _load_rust_kernel()
    if lib is None or brightness.ndim != 2 or not scales_px:
        return None
    h, w = brightness.shape
    br_c = np.ascontiguousarray(brightness, dtype=np.float32)
    sc_c = np.ascontiguousarray(scales_px, dtype=np.int32)
    out = np.empty((h, w), dtype=np.float32)
    rc = int(
        lib.rs_compute_mbi(
            br_c.ctypes.data_as(ctypes.c_void_p),
            ctypes.c_size_t(h),
            ctypes.c_size_t(w),
            sc_c.ctypes.data_as(ctypes.c_void_p),
            ctypes.c_size_t(len(scales_px)),
            out.ctypes.data_as(ctypes.c_void_p),
        )
    )
    return out if rc == 0 else None


def _rust_trace_moore_contour(comp_mask: np.ndarray, r0: int, c0: int) -> list[tuple[float, float]] | None:
    lib = _load_rust_kernel()
    if lib is None or comp_mask.ndim != 2:
        return None
    ch, cw = comp_mask.shape
    mask_u8 = np.ascontiguousarray(comp_mask, dtype=np.uint8)
    fg = int(mask_u8.sum())
    if fg < 3:
        return []
    max_pts = min(65536, max(64, fg * 6 + 64))
    for _attempt in range(2):
        out_xy = np.empty(max_pts * 2, dtype=np.float64)
        n = int(
            lib.rs_trace_moore_contour(
                mask_u8.ctypes.data_as(ctypes.c_void_p),
                ctypes.c_size_t(ch),
                ctypes.c_size_t(cw),
                ctypes.c_int32(r0),
                ctypes.c_int32(c0),
                out_xy.ctypes.data_as(ctypes.c_void_p),
                ctypes.c_size_t(max_pts),
            )
        )
        if n == -2 and max_pts < 1_000_000:
            # Buffer too small for unusually complex perimeter; expand and retry without silent truncation
            max_pts = min(1_000_000, max(max_pts * 4, fg * 8 + 128))
            continue
        if n < 0:
            return None
        if n == 0:
            return []
        xs = out_xy[0 : 2 * n : 2].tolist()
        ys = out_xy[1 : 2 * n : 2].tolist()
        return list(zip(xs, ys))
    return None


def _rust_measure_shadows_batch(
    labeled: np.ndarray,
    shadow_mask: np.ndarray,
    bldg_mask: np.ndarray,
    comp_ids: list[int],
    bboxes: list[tuple[int, int, int, int]],
    dcol: float,
    drow: float,
    max_ray_px: int,
) -> tuple[np.ndarray, np.ndarray] | None:
    lib = _load_rust_kernel()
    n_comps = len(comp_ids)
    if lib is None or n_comps == 0 or len(bboxes) != n_comps:
        return None
    if labeled.ndim != 2 or shadow_mask.shape != labeled.shape or bldg_mask.shape != labeled.shape:
        return None
    if not (math.isfinite(dcol) and math.isfinite(drow)) or max_ray_px < 0:
        return None
    h, w = labeled.shape
    labels_i32 = np.ascontiguousarray(labeled, dtype=np.int32)
    shadow_u8 = np.ascontiguousarray(shadow_mask, dtype=np.uint8)
    bldg_u8 = np.ascontiguousarray(bldg_mask, dtype=np.uint8)
    ids_i32 = np.ascontiguousarray(comp_ids, dtype=np.int32)
    boxes_i32 = np.ascontiguousarray(bboxes, dtype=np.int32).reshape(-1)
    if boxes_i32.size != n_comps * 4:
        return None
    out_len = np.zeros(n_comps, dtype=np.float64)
    out_conf = np.zeros(n_comps, dtype=np.float64)
    rc = int(
        lib.rs_measure_shadows_batch(
            labels_i32.ctypes.data_as(ctypes.c_void_p),
            shadow_u8.ctypes.data_as(ctypes.c_void_p),
            bldg_u8.ctypes.data_as(ctypes.c_void_p),
            ctypes.c_size_t(h),
            ctypes.c_size_t(w),
            ids_i32.ctypes.data_as(ctypes.c_void_p),
            boxes_i32.ctypes.data_as(ctypes.c_void_p),
            ctypes.c_size_t(n_comps),
            ctypes.c_double(dcol),
            ctypes.c_double(drow),
            ctypes.c_int32(max_ray_px),
            out_len.ctypes.data_as(ctypes.c_void_p),
            out_conf.ctypes.data_as(ctypes.c_void_p),
        )
    )
    return (out_len, out_conf) if rc == 0 else None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _meters_per_deg(lat_deg: float) -> tuple[float, float]:
    clamped = max(-85.0, min(85.0, float(lat_deg)))
    lat_m = 111132.95
    lon_m = 111319.49 * max(0.05, math.cos(math.radians(clamped)))
    return lon_m, lat_m


def _parse_geokey_info(tag_v2: Any) -> tuple[int | None, int]:
    """Parse `(epsg, raster_type)` from TIFF GeoKeyDirectoryTag (34735) without rasterio/GDAL.

    `raster_type`: 1 = RasterPixelIsArea (default), 2 = RasterPixelIsPoint.
    """
    raw = tag_v2.get(34735)
    if not raw or len(raw) < 4:
        return None, 1
    try:
        vals = [int(v) for v in raw]
        num_keys = vals[3]
        proj_epsg: int | None = None
        geo_epsg: int | None = None
        raster_type = 1
        for k in range(num_keys):
            base = 4 + k * 4
            if base + 3 >= len(vals):
                break
            key_id, loc, _cnt, val_off = vals[base : base + 4]
            if loc == 0:
                if key_id == 1025 and val_off in (1, 2):
                    raster_type = val_off
                elif key_id == 3072 and 1024 <= val_off <= 32766:
                    proj_epsg = val_off
                elif key_id == 2048 and 1024 <= val_off <= 32766:
                    geo_epsg = val_off
        return (proj_epsg or geo_epsg), raster_type
    except Exception:
        return None, 1


def _read_worldfile(img_path: Path) -> tuple[float, float, float, float, float, float] | None:
    """Read ESRI worldfile (.tfw/.tifw/.jgw/.pgw/.wld) returning (a, d, b, e, tx, ty)."""
    suf = img_path.suffix.lower()
    cand_exts = [".wld"]
    if suf in (".tif", ".tiff"):
        cand_exts = [".tfw", ".tifw", ".wld"]
    elif suf in (".jpg", ".jpeg"):
        cand_exts = [".jgw", ".jpgw", ".wld"]
    elif suf == ".png":
        cand_exts = [".pgw", ".pngw", ".wld"]

    for ext in cand_exts:
        wf = img_path.with_suffix(ext)
        if wf.is_file():
            try:
                lines = [ln.strip() for ln in wf.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
                if len(lines) >= 6:
                    a, d, b, e, cx, cy = (float(lines[i]) for i in range(6))
                    # Worldfile defines center of top-left pixel; shift half-pixel to outer corner
                    return (a, d, b, e, cx - 0.5 * a - 0.5 * b, cy - 0.5 * d - 0.5 * e)
            except Exception:
                continue
    return None


def _inspect_rs_imagery_internal(
    image_path: str | Path,
    *,
    fallback_bbox: tuple[float, float, float, float] | None = None,
) -> tuple[dict[str, Any], tuple[float, float, float, float, float, float] | None, Any]:
    """Inspect GeoTIFF/PNG/JPG and preserve exact `(affine, crs_spec)` for zero-drift pixel mapping."""
    path = Path(image_path)
    if not path.is_file():
        raise FileNotFoundError(f"遥感影像文件不存在：{path}")

    with Image.open(path) as img:
        width, height = img.size
        fmt = str(img.format or path.suffix.lstrip(".").upper())
        bands = len(img.getbands())
        tag_v2 = getattr(img, "tag_v2", None)

        affine: tuple[float, float, float, float, float, float] | None = None
        epsg: int | None = None
        raster_type = 1

        if tag_v2 is not None:
            epsg, raster_type = _parse_geokey_info(tag_v2)
            # Tag 34264: ModelTransformationTag (4x4 row-major affine)
            mt = tag_v2.get(34264)
            if mt and len(mt) >= 8:
                a, b, _, tx, d, e, _, ty = (float(mt[i]) for i in range(8))
                # Determinant test accepts arbitrary rotations including exact 90-degree transforms
                if abs(a * e - b * d) > 1e-18:
                    if raster_type == 2:
                        tx -= 0.5 * a + 0.5 * b
                        ty -= 0.5 * d + 0.5 * e
                    affine = (a, d, b, e, tx, ty)
            if affine is None:
                scale = tag_v2.get(33550)
                tie = tag_v2.get(33922)
                if scale and len(scale) >= 2 and tie and len(tie) >= 6:
                    sx, sy = float(scale[0]), float(scale[1])
                    ti, tj, _, tx, ty, _ = (float(tie[i]) for i in range(6))
                    if sx > 0 and sy > 0:
                        origin_x = tx - ti * sx - (0.5 * sx if raster_type == 2 else 0.0)
                        origin_y = ty + tj * sy + (0.5 * sy if raster_type == 2 else 0.0)
                        affine = (sx, 0.0, 0.0, -sy, origin_x, origin_y)

    if affine is None:
        affine = _read_worldfile(path)

    # Check companion .prj if EPSG not found in TIFF tags
    crs_spec: Any = f"EPSG:{epsg}" if epsg else None
    prj_file = path.with_suffix(".prj")
    if crs_spec is None and prj_file.is_file():
        prj_txt = prj_file.read_text(encoding="utf-8-sig", errors="replace").strip()
        if prj_txt:
            crs_spec = prj_txt

    georeferenced = False
    resolved_crs: Any = None
    wgs84_bbox: list[float] | None = None
    gsd_m: float | None = None
    crs_label = f"EPSG:{epsg}" if epsg else ("PRJ" if crs_spec else "UNKNOWN")

    if affine is not None:
        a, d, b, e, tx, ty = affine
        corners_src = [
            (tx, ty),
            (tx + a * width, ty + d * width),
            (tx + b * height, ty + e * height),
            (tx + a * width + b * height, ty + d * width + e * height),
        ]
        xs = [c[0] for c in corners_src]
        ys = [c[1] for c in corners_src]
        looks_deg = all(-180.5 <= x <= 180.5 for x in xs) and all(-90.5 <= y <= 90.5 for y in ys)
        if looks_deg and (epsg is None or epsg in (4326, 4490, 4269)):
            wgs84_bbox = [min(xs), min(ys), max(xs), max(ys)]
            crs_label = f"EPSG:{epsg}" if epsg else "EPSG:4326"
            resolved_crs = crs_label
            georeferenced = True
        elif crs_spec is not None:
            try:
                tr = Transformer.from_crs(crs_spec, "EPSG:4326", always_xy=True)
                corners_wgs = [tr.transform(x, y) for x, y in corners_src]
                wxs = [c[0] for c in corners_wgs]
                wys = [c[1] for c in corners_wgs]
                if all(math.isfinite(v) for v in (*wxs, *wys)):
                    wgs84_bbox = [min(wxs), min(wys), max(wxs), max(wys)]
                    resolved_crs = crs_spec
                    georeferenced = True
            except Exception as exc:
                logger.warning("GeoTIFF CRS reprojection failed (%s): %s", crs_label, exc)

    if wgs84_bbox is None and fallback_bbox is not None:
        wgs84_bbox = [float(v) for v in fallback_bbox]

    if wgs84_bbox is not None and len(wgs84_bbox) == 4:
        min_lon, min_lat, max_lon, max_lat = wgs84_bbox
        mid_lat = 0.5 * (min_lat + max_lat)
        lon_m, lat_m = _meters_per_deg(mid_lat)
        gsd_x = abs(max_lon - min_lon) * lon_m / max(1, width)
        gsd_y = abs(max_lat - min_lat) * lat_m / max(1, height)
        gsd_m = round(0.5 * (gsd_x + gsd_y), 4)

    public_info = {
        "status": "ok",
        "image_path": str(path),
        "file_name": path.name,
        "format": fmt,
        "width": int(width),
        "height": int(height),
        "bands": int(bands),
        "georeferenced": georeferenced,
        "crs": crs_label if georeferenced else "UNGEOREFERENCED",
        "bbox": [round(v, 7) for v in wgs84_bbox] if wgs84_bbox else None,
        "gsd_m_per_px": gsd_m,
    }
    return public_info, (affine if georeferenced else None), (resolved_crs if georeferenced else None)


def inspect_rs_imagery(
    image_path: str | Path,
    *,
    fallback_bbox: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    """Inspect an aerial/satellite image (GeoTIFF, PNG, JPG) and resolve WGS-84 bounds & GSD."""
    public_info, _affine, _crs = _inspect_rs_imagery_internal(image_path, fallback_bbox=fallback_bbox)
    return public_info


def compute_solar_angles(
    lat_deg: float,
    lon_deg: float,
    capture_datetime: str = "2025-06-15T10:30:00",
    utc_offset_hours: float = 8.0,
) -> tuple[float, float]:
    """Compute astronomical solar altitude and clockwise-from-North azimuth (degrees).

    Uses NOAA solar position approximation. Respects explicit timezone offsets (including `Z`/UTC);
    naive timestamps default to China Standard Time (UTC+8).
    """
    try:
        dt = datetime.fromisoformat(str(capture_datetime).replace("Z", "+00:00"))
    except Exception:
        dt = datetime(2025, 6, 15, 10, 30, 0)

    eff_offset = float(utc_offset_hours)
    if dt.tzinfo is not None:
        tz_off = dt.utcoffset()
        if tz_off is not None:
            eff_offset = tz_off.total_seconds() / 3600.0

    doy = dt.timetuple().tm_yday
    local_hour = dt.hour + dt.minute / 60.0 + dt.second / 3600.0
    utc_hour = local_hour - eff_offset
    # Fractional year gamma (radians) evaluated at exact UTC instant so CST & UTC timestamps match identically
    gamma = 2.0 * math.pi / 365.0 * (doy - 1 + (utc_hour - 12.0) / 24.0)
    # Equation of time (minutes) & solar declination (radians)
    eqtime = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2.0 * gamma)
        - 0.040849 * math.sin(2.0 * gamma)
    )
    decl = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2.0 * gamma)
        + 0.000907 * math.sin(2.0 * gamma)
        - 0.002697 * math.cos(3.0 * gamma)
        + 0.00148 * math.sin(3.0 * gamma)
    )
    time_offset = eqtime + 4.0 * float(lon_deg) - 60.0 * eff_offset
    tst = (local_hour * 60.0 + time_offset) % 1440.0
    ha_deg = tst / 4.0 - 180.0
    ha = math.radians(ha_deg)
    lat_r = math.radians(float(lat_deg))

    sin_alt = math.sin(lat_r) * math.sin(decl) + math.cos(lat_r) * math.cos(decl) * math.cos(ha)
    sin_alt = max(-1.0, min(1.0, sin_alt))
    alt_r = math.asin(sin_alt)
    alt_deg = math.degrees(alt_r)

    cos_az = (math.sin(decl) - math.sin(lat_r) * sin_alt) / max(1e-6, math.cos(lat_r) * math.cos(alt_r))
    cos_az = max(-1.0, min(1.0, cos_az))
    az_deg = math.degrees(math.acos(cos_az))
    if ha_deg > 0:
        az_deg = 360.0 - az_deg
    return round(alt_deg, 2), round(az_deg % 360.0, 2)


def _line_struct(length: int, angle_deg: int) -> np.ndarray:
    """Create a 2D boolean linear structuring element for directional MBI white top-hat."""
    L = max(3, int(length) | 1)
    half = L // 2
    st = np.zeros((L, L), dtype=bool)
    if angle_deg == 0:
        st[half, :] = True
    elif angle_deg == 90:
        st[:, half] = True
    elif angle_deg == 45:
        for i in range(L):
            st[L - 1 - i, i] = True
    else:  # 135
        for i in range(L):
            st[i, i] = True
    return st


def segment_buildings_mbi(
    rgb: np.ndarray,
    gsd_m: float,
    *,
    use_rust: bool = True,
    valid_mask: np.ndarray | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Extract building probability & binary mask via Morphological Building Index (Huang & Zhang, 2011).

    Automatically uses the pure-std Rust O(1) monotone-deque 4-thread kernel when available,
    falling back seamlessly to pure numpy + scipy.ndimage otherwise.
    """
    rust_active = bool(use_rust and _load_rust_kernel() is not None)
    if progress_cb:
        tag = "Rust 原生并行加速" if rust_active else "Python 形态学"
        progress_cb(25, f"正在运行形态学建筑指数 (MBI, Huang & Zhang 2011 · {tag}) 多尺度屋顶提取…")

    arr = rgb.astype(np.float32) / 255.0
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    brightness = np.maximum(np.maximum(r, g), b)
    exg = 2.0 * g - r - b  # Excess Green vegetation suppression
    veg_mask = (exg > 0.08) & (g > r) & (g > b)
    dark_mask = brightness < 0.24
    nodata_mask = (~valid_mask) if (valid_mask is not None and valid_mask.shape == brightness.shape) else None

    # Scale linear structuring elements up to ~48m so solid building roof interiors (not just edges)
    # respond uniformly across all 4 orientations (Huang & Zhang, 2011).
    # For ultra-high-res UAV imagery (<0.4m/px), allow larger Rust O(1) windows (up to 129px) so roofs never hollow out.
    eff_gsd = max(0.10, float(gsd_m))
    px_per_m = 1.0 / eff_gsd
    base_scales_m = (6.0, 12.0, 20.0, 32.0, 48.0)
    win_cap = 129 if (rust_active and eff_gsd < 0.45) else 49
    scales_px = sorted({max(5, min(win_cap, int(round(s * px_per_m)) | 1)) for s in base_scales_m})
    if len(scales_px) < 2:
        scales_px = [5, 13, 25, 41]

    mbi: np.ndarray | None = _rust_compute_mbi(brightness, scales_px) if rust_active else None
    if mbi is None:
        mbi_acc = np.zeros_like(brightness, dtype=np.float32)
        dir_count = 0
        for angle in (0, 45, 90, 135):
            prev_wth: np.ndarray | None = None
            for s_px in scales_px:
                if check_cancelled:
                    check_cancelled()
                se = _line_struct(s_px, angle)
                opened = ndimage.grey_opening(brightness, footprint=se)
                wth = np.maximum(0.0, brightness - opened)
                if prev_wth is not None:
                    mbi_acc += np.abs(wth - prev_wth)
                    dir_count += 1
                else:
                    mbi_acc += 0.5 * wth
                    dir_count += 1
                prev_wth = wth
        mbi = mbi_acc / max(1, dir_count)
    # Suppress vegetation, dark shadows, and transparent/nodata borders cleanly
    suppress = veg_mask | dark_mask
    if nodata_mask is not None:
        suppress = suppress | nodata_mask
    mbi = np.where(suppress, 0.0, mbi)
    # Normalize to [0, 1] using 99th percentile
    p99 = float(np.percentile(mbi[mbi > 0], 99)) if np.any(mbi > 0) else 1.0
    prob = np.clip(mbi / max(1e-5, p99), 0.0, 1.0)

    # Adaptive threshold preserving solid uniform rooftop interiors without edge-only hollowing
    pos_vals = prob[prob > 0.05]
    if pos_vals.size > 50:
        thresh = max(0.22, min(0.45, float(np.percentile(pos_vals, 35))))
    else:
        thresh = 0.30

    mask = (prob >= thresh) & (brightness >= 0.30) & (~suppress)
    # Clean salt-and-pepper noise & fill interior rooftop holes
    mask = ndimage.binary_opening(mask, structure=np.ones((3, 3), dtype=bool))
    mask = ndimage.binary_closing(mask, structure=np.ones((3, 3), dtype=bool))
    mask = ndimage.binary_fill_holes(mask)
    if nodata_mask is not None:
        mask = mask & (~nodata_mask)
    return mask, prob


def _load_segformer_model(
    model_id: str | None = None,
    *,
    progress_cb: Callable[[int, str], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> tuple[Any, Any, str, str]:
    """Load pretrained remote-sensing SegFormer-B0 with explicit per-request `hf-mirror.com` fallback.

    Uses `huggingface_hub.snapshot_download(..., endpoint=ep)` directly instead of mutating
    process-global `os.environ["HF_ENDPOINT"]` (which `huggingface_hub.constants` ignores after import).
    """
    from huggingface_hub import snapshot_download
    import torch
    from transformers import AutoImageProcessor, AutoModelForSemanticSegmentation

    candidates = [model_id] if model_id else list(DEFAULT_SEGFORMER_MODELS)
    cache_dir = get_writable_user_data_dir() / "models" / "rs_segformer"
    cache_dir.mkdir(parents=True, exist_ok=True)

    with _SEGFORMER_LOCK:
        for cid in candidates:
            if cid in _SEGFORMER_CACHE:
                proc, mdl, dev = _SEGFORMER_CACHE[cid]
                return proc, mdl, dev, cid

        env_ep = os.environ.get("HF_ENDPOINT", "").strip()
        endpoints = list(dict.fromkeys([ep for ep in (env_ep, "https://huggingface.co", HF_CHINA_MIRROR) if ep]))
        last_err: Exception | None = None

        for cid in candidates:
            # First try already-cached local files instantly (offline-friendly!)
            try:
                local_dir = snapshot_download(repo_id=cid, cache_dir=str(cache_dir), local_files_only=True)
                processor = AutoImageProcessor.from_pretrained(local_dir, local_files_only=True)
                model = AutoModelForSemanticSegmentation.from_pretrained(local_dir, local_files_only=True)
                device = "cuda" if torch.cuda.is_available() else "cpu"
                model = model.to(device)
                model.eval()
                _SEGFORMER_CACHE[cid] = (processor, model, device)
                return processor, model, device, cid
            except Exception:
                pass

            for ep in endpoints:
                if check_cancelled:
                    check_cancelled()
                try:
                    if progress_cb:
                        ep_label = "国内镜像 hf-mirror" if "hf-mirror" in ep else "HuggingFace"
                        progress_cb(18, f"正在下载预训练遥感建筑分割模型 {cid} ({ep_label})…")
                    local_dir = snapshot_download(
                        repo_id=cid,
                        cache_dir=str(cache_dir),
                        endpoint=ep,
                    )
                    processor = AutoImageProcessor.from_pretrained(local_dir, local_files_only=True)
                    model = AutoModelForSemanticSegmentation.from_pretrained(local_dir, local_files_only=True)
                    device = "cuda" if torch.cuda.is_available() else "cpu"
                    model = model.to(device)
                    model.eval()
                    _SEGFORMER_CACHE[cid] = (processor, model, device)
                    return processor, model, device, cid
                except Exception as exc:
                    if exc.__class__.__name__ == "JobCancelledError":
                        raise
                    last_err = exc
                    logger.warning("SegFormer load failed for %s via %s: %s", cid, ep, exc)

    raise RuntimeError(f"未能加载 SegFormer 预训练权重：{last_err}")


def segment_buildings_segformer(
    rgb: np.ndarray,
    *,
    model_id: str | None = None,
    tile_size: int = 512,
    stride: int = 384,
    prob_threshold: float = 0.45,
    valid_mask: np.ndarray | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> tuple[np.ndarray, np.ndarray, str]:
    """Run overlapping tiled SegFormer-B0 inference over an RGB satellite/drone image."""
    import torch
    import torch.nn.functional as F

    processor, model, device, used_model = _load_segformer_model(
        model_id=model_id,
        progress_cb=progress_cb,
        check_cancelled=check_cancelled,
    )

    H, W, _ = rgb.shape
    prob_sum = np.zeros((H, W), dtype=np.float32)
    weight_sum = np.zeros((H, W), dtype=np.float32)

    # Smooth 2D cosine window so overlapping tiles blend with zero seam artifacts
    w1d = np.hanning(tile_size).astype(np.float32)
    w1d = np.maximum(w1d, 0.15)
    win2d = np.outer(w1d, w1d)

    ys = list(range(0, max(1, H - tile_size + 1), stride))
    xs = list(range(0, max(1, W - tile_size + 1), stride))
    if ys[-1] + tile_size < H:
        ys.append(max(0, H - tile_size))
    if xs[-1] + tile_size < W:
        xs.append(max(0, W - tile_size))

    # Determine building class index from model id2label
    id2label = getattr(model.config, "id2label", {}) or {}
    bldg_idx = 1
    for k, v in id2label.items():
        if "build" in str(v).lower():
            bldg_idx = int(k)
            break

    tiles: list[tuple[int, int, int, int, int, int]] = []
    for y0 in ys:
        y1 = min(H, y0 + tile_size)
        ph = y1 - y0
        for x0 in xs:
            x1 = min(W, x0 + tile_size)
            pw = x1 - x0
            tiles.append((y0, x0, y1, x1, ph, pw))

    total_tiles = len(tiles)
    batch_size = 8 if device == "cuda" else 4
    done = 0
    with torch.inference_mode():
        for start in range(0, total_tiles, batch_size):
            if check_cancelled:
                check_cancelled()
            batch_meta = tiles[start : start + batch_size]
            batch_imgs: list[Image.Image] = []
            for y0, x0, y1, x1, ph, pw in batch_meta:
                patch = rgb[y0:y1, x0:x1]
                if ph < tile_size or pw < tile_size:
                    padded = np.zeros((tile_size, tile_size, 3), dtype=np.uint8)
                    padded[:ph, :pw] = patch
                    batch_imgs.append(Image.fromarray(padded))
                else:
                    batch_imgs.append(Image.fromarray(patch))

            inputs = processor(images=batch_imgs, return_tensors="pt")
            inputs = {k: v.to(device) for k, v in inputs.items()}
            logits = model(**inputs).logits
            up = F.interpolate(logits, size=(tile_size, tile_size), mode="bilinear", align_corners=False)
            batch_probs = torch.softmax(up, dim=1)[:, bldg_idx].detach().cpu().numpy()

            for bi, (y0, x0, y1, x1, ph, pw) in enumerate(batch_meta):
                prob_sum[y0:y1, x0:x1] += batch_probs[bi, :ph, :pw] * win2d[:ph, :pw]
                weight_sum[y0:y1, x0:x1] += win2d[:ph, :pw]

            done += len(batch_meta)
            if progress_cb:
                pct = 25 + int((done / max(1, total_tiles)) * 45)
                progress_cb(pct, f"SegFormer-B0 深度学习分割推理中（切片 {done}/{total_tiles}，设备 {device}）…")

    prob = prob_sum / np.maximum(weight_sum, 1e-6)
    mask = prob >= float(prob_threshold)
    if valid_mask is not None and valid_mask.shape == mask.shape:
        mask = mask & valid_mask
    mask = ndimage.binary_opening(mask, structure=np.ones((3, 3), dtype=bool))
    mask = ndimage.binary_fill_holes(mask)
    if valid_mask is not None and valid_mask.shape == mask.shape:
        mask = mask & valid_mask
    return mask, prob, used_model


def _trace_component_polygon_px(comp_mask: np.ndarray, r0: int, c0: int) -> list[tuple[float, float]]:
    """Trace an ordered outer boundary polygon (col, row) via Moore-neighbor + Jacob's stopping criterion."""
    padded = np.pad(comp_mask, 1, mode="constant", constant_values=False)
    # Find top-leftmost foreground pixel
    ys, xs = np.nonzero(padded)
    if len(ys) < 3:
        return []
    start = (int(ys[0]), int(xs[0]))

    # 8-connected clockwise neighbors starting from West
    dirs = [(0, -1), (-1, -1), (-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1)]
    cur = start
    back_dir = 0  # came from West (guaranteed background because start is leftmost on topmost row)
    contour: list[tuple[float, float]] = [(float(cur[1] - 1 + c0), float(cur[0] - 1 + r0))]

    first_step: tuple[int, int] | None = None
    max_steps = int(padded.sum()) * 8 + 64
    for _ in range(max_steps):
        prev = cur
        found_next = False
        for step in range(1, 9):
            d_idx = (back_dir + step) % 8
            nr = cur[0] + dirs[d_idx][0]
            nc = cur[1] + dirs[d_idx][1]
            if padded[nr, nc]:
                cur = (nr, nc)
                back_dir = (d_idx + 4) % 8
                found_next = True
                break
        if not found_next:
            break
        if first_step is not None:
            if prev == start and cur == first_step:
                contour.pop()
                break
        else:
            first_step = cur
        contour.append((float(cur[1] - 1 + c0), float(cur[0] - 1 + r0)))

    return contour


def _estimate_shadow_mask(
    rgb: np.ndarray,
    building_mask: np.ndarray,
    *,
    valid_mask: np.ndarray | None = None,
) -> np.ndarray:
    """Detect cast shadow pixels outside buildings via adaptive luminance & vegetation suppression."""
    arr = rgb.astype(np.float32) / 255.0
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    exg = 2.0 * g - r - b
    non_bldg = ~building_mask
    if valid_mask is not None and valid_mask.shape == building_mask.shape:
        non_bldg = non_bldg & valid_mask
    bg_lums = lum[non_bldg]
    if bg_lums.size < 20:
        return np.zeros_like(building_mask, dtype=bool)
    p22 = float(np.percentile(bg_lums, 22))
    med = float(np.median(bg_lums))
    # Shadow must be darker than both absolute dark ceiling and 65% of local ground median
    thresh = min(0.36, max(0.14, min(p22 + 0.04, med * 0.65)))
    shadow = non_bldg & (lum <= thresh) & (exg < 0.12)
    shadow = ndimage.binary_closing(shadow, structure=np.ones((2, 2), dtype=bool))
    if valid_mask is not None and valid_mask.shape == shadow.shape:
        shadow = shadow & valid_mask
    return shadow


def _measure_building_shadow_length_px(
    comp_mask: np.ndarray,
    r0: int,
    c0: int,
    shadow_mask: np.ndarray,
    building_mask: np.ndarray,
    dcol: float,
    drow: float,
    max_ray_px: int,
) -> tuple[float, float]:
    """Cast rays along anti-solar vector from shadow-casting building perimeter; return (length_px, confidence)."""
    H, W = shadow_mask.shape
    ys, xs = np.nonzero(comp_mask)
    if len(ys) == 0:
        return 0.0, 0.0

    # Identify leading edge pixels whose immediate step along (dcol, drow) exits this building
    edge_pts: list[tuple[int, int]] = []
    step_c = int(round(dcol))
    step_r = int(round(drow))
    if step_c == 0 and step_r == 0:
        step_r = -1
    ch, cw = comp_mask.shape
    for ly, lx in zip(ys, xs):
        ny = int(ly) + step_r
        nx = int(lx) + step_c
        if ny < 0 or ny >= ch or nx < 0 or nx >= cw or not comp_mask[ny, nx]:
            edge_pts.append((int(ly) + r0, int(lx) + c0))

    if not edge_pts:
        return 0.0, 0.0

    # Sample up to 15 evenly spaced rays across the shadow-casting facade
    if len(edge_pts) > 15:
        idxs = np.linspace(0, len(edge_pts) - 1, 15).astype(int)
        edge_pts = [edge_pts[i] for i in idxs]

    ray_lengths: list[float] = []
    for er, ec in edge_pts:
        started = False
        gap = 0
        last_shadow_step = 0
        for s in range(1, max_ray_px + 1):
            rr = int(round(er + drow * s))
            cc = int(round(ec + dcol * s))
            if rr < 0 or rr >= H or cc < 0 or cc >= W:
                break
            if building_mask[rr, cc]:
                # Shadow occluded by neighboring building
                break
            if shadow_mask[rr, cc]:
                started = True
                gap = 0
                last_shadow_step = s
            else:
                gap += 1
                # Allow 1-px antialiasing transition right off the roof edge
                if (not started and gap > 2) or (started and gap > 1):
                    break
        if last_shadow_step >= 2:
            ray_lengths.append(float(last_shadow_step))

    if not ray_lengths:
        return 0.0, 0.0

    hit_ratio = len(ray_lengths) / max(1, len(edge_pts))
    arr_l = np.asarray(ray_lengths, dtype=np.float64)
    # 75th percentile resists corner tapering while avoiding single-ray outlier spikes
    est_px = float(np.percentile(arr_l, 75))
    iqr = float(np.percentile(arr_l, 75) - np.percentile(arr_l, 25)) if len(arr_l) >= 3 else 0.0
    consistency = max(0.0, 1.0 - iqr / max(3.0, est_px))
    conf = round(max(0.30, min(0.92, 0.35 + 0.35 * hit_ratio + 0.25 * consistency)), 3)
    return est_px, conf


def _load_rgb_and_valid_mask(
    image_path: str | Path,
    max_dim_px: int,
) -> tuple[np.ndarray, np.ndarray | None, int, int, float]:
    """Load 8-bit/16-bit/float/RGBA imagery cleanly into uint8 RGB + optional valid (alpha>0) mask."""
    with Image.open(image_path) as img:
        orig_w, orig_h = img.size
        valid_img: Image.Image | None = None
        if img.mode in ("RGBA", "LA") or ("A" in img.getbands()):
            rgba = img.convert("RGBA")
            valid_img = rgba.getchannel("A")
            rgb_img = rgba.convert("RGB")
        elif img.mode.startswith("I") or img.mode == "F":
            # 16-bit or float satellite TIFF: percentile stretch [2%, 98%] to avoid clipping >255 to pure white
            raw = np.asarray(img, dtype=np.float32)
            finite = raw[np.isfinite(raw)]
            if finite.size > 0:
                lo = float(np.percentile(finite, 2))
                hi = float(np.percentile(finite, 98))
                scaled = np.clip((raw - lo) / max(1e-5, hi - lo), 0.0, 1.0) * 255.0
            else:
                scaled = np.zeros_like(raw)
            u8 = scaled.astype(np.uint8)
            rgb_arr = np.stack([u8, u8, u8], axis=-1) if u8.ndim == 2 else u8[:, :, :3]
            rgb_img = Image.fromarray(rgb_arr)
        else:
            rgb_img = img.convert("RGB")

        scale = 1.0
        if max(orig_w, orig_h) > max_dim_px:
            scale = max_dim_px / float(max(orig_w, orig_h))
            new_w = max(64, int(round(orig_w * scale)))
            new_h = max(64, int(round(orig_h * scale)))
            rgb_img = rgb_img.resize((new_w, new_h), Image.Resampling.BILINEAR)
            if valid_img is not None:
                valid_img = valid_img.resize((new_w, new_h), Image.Resampling.NEAREST)

        rgb = np.asarray(rgb_img, dtype=np.uint8)
        valid_mask = (np.asarray(valid_img, dtype=np.uint8) > 0) if valid_img is not None else None
        return rgb, valid_mask, orig_w, orig_h, scale


def extract_buildings_from_imagery(
    image_path: str | Path,
    *,
    bbox: tuple[float, float, float, float] | None = None,
    method: str = "auto",
    model_id: str | None = None,
    capture_datetime: str = "2025-06-15T10:30:00",
    sun_altitude_deg: float | None = None,
    sun_azimuth_deg: float | None = None,
    floor_height_m: float = 3.2,
    min_area_m2: float = 20.0,
    max_area_m2: float = 60000.0,
    fuse_gba_prior: bool = True,
    use_rust: bool = True,
    max_dim_px: int = 2048,
    download_root: Path | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Extract vectorized building footprints + heights/floors from a single GeoTIFF/RGB aerial image.

    Returns `{status, summary, output_path, geojson}` in EPSG:4326 WGS-84.
    """
    t0 = time.monotonic()
    info, exact_affine, exact_crs = _inspect_rs_imagery_internal(image_path, fallback_bbox=bbox)
    eff_bbox = info.get("bbox")
    if not eff_bbox or len(eff_bbox) != 4:
        raise ValueError("该影像未包含 GeoTIFF 地理坐标信息，请填写四至经纬度范围（或确保当前项目已导入红线）。")

    min_lon, min_lat, max_lon, max_lat = (float(v) for v in eff_bbox)
    if min_lon >= max_lon or min_lat >= max_lat:
        raise ValueError("影像地理范围无效（min_lon 须小于 max_lon，min_lat 须小于 max_lat）。")

    if progress_cb:
        progress_cb(8, f"正在读取影像 {info['file_name']} ({info['width']}×{info['height']})…")

    rgb, valid_mask, orig_w, orig_h, _scale = _load_rgb_and_valid_mask(image_path, max_dim_px)
    H, W, _ = rgb.shape
    scale_x = float(orig_w) / float(max(1, W))
    scale_y = float(orig_h) / float(max(1, H))

    # Build exact pixel-center (cx, cy) -> WGS-84 (lon, lat) mapper (eliminates UTM grid-convergence & rotation drift!)
    geo_transformer: Transformer | None = None
    if exact_affine is not None and exact_crs is not None:
        crs_str = str(exact_crs).upper()
        if crs_str not in ("EPSG:4326", "EPSG:4490", "EPSG:4269"):
            try:
                geo_transformer = Transformer.from_crs(exact_crs, "EPSG:4326", always_xy=True)
            except Exception:
                geo_transformer = None

    def _px_to_wgs84(cx: float, cy: float) -> tuple[float, float]:
        if exact_affine is not None:
            a, d, b, e, tx, ty = exact_affine
            ox = (cx + 0.5) * scale_x
            oy = (cy + 0.5) * scale_y
            sx = tx + a * ox + b * oy
            sy = ty + d * ox + e * oy
            if geo_transformer is not None:
                lon, lat = geo_transformer.transform(sx, sy)
                return float(lon), float(lat)
            return float(sx), float(sy)
        return (
            min_lon + ((cx + 0.5) / float(W)) * (max_lon - min_lon),
            max_lat - ((cy + 0.5) / float(H)) * (max_lat - min_lat),
        )

    mid_lat = 0.5 * (min_lat + max_lat)
    mid_lon = 0.5 * (min_lon + max_lon)
    lon_m_deg, lat_m_deg = _meters_per_deg(mid_lat)
    # Compute exact local pixel ground widths (handles both projected and anisotropic EPSG:4326 rasters)
    c_lon, c_lat = _px_to_wgs84(W * 0.5, H * 0.5)
    e_lon, e_lat = _px_to_wgs84(W * 0.5 + 1.0, H * 0.5)
    s_lon, s_lat = _px_to_wgs84(W * 0.5, H * 0.5 + 1.0)
    gsd_x = max(0.05, math.hypot((e_lon - c_lon) * lon_m_deg, (e_lat - c_lat) * lat_m_deg))
    gsd_y = max(0.05, math.hypot((s_lon - c_lon) * lon_m_deg, (s_lat - c_lat) * lat_m_deg))
    gsd_m = max(0.05, 0.5 * (gsd_x + gsd_y))

    # 1. Footprint segmentation (SegFormer-B0 AI vs offline MBI)
    clean_method = (method or "auto").strip().lower()
    rust_ready = bool(use_rust and _load_rust_kernel() is not None)
    rust_used = False
    used_backend = "mbi"
    used_model_name = "MBI (Huang & Zhang, 2011)"
    fallback_note = ""

    if clean_method in ("auto", "segformer"):
        try:
            bldg_mask, prob_map, loaded_id = segment_buildings_segformer(
                rgb,
                model_id=model_id,
                valid_mask=valid_mask,
                progress_cb=progress_cb,
                check_cancelled=check_cancelled,
            )
            used_backend = "segformer"
            used_model_name = loaded_id
        except Exception as exc:
            if exc.__class__.__name__ == "JobCancelledError":
                raise
            if clean_method == "segformer":
                raise
            fallback_note = f"SegFormer 权重暂不可用（{exc}），已自动回退至离线形态学建筑指数 (MBI)。"
            logger.info("SegFormer fallback to MBI: %s", exc)
            bldg_mask, prob_map = segment_buildings_mbi(
                rgb,
                gsd_m,
                use_rust=rust_ready,
                valid_mask=valid_mask,
                progress_cb=progress_cb,
                check_cancelled=check_cancelled,
            )
            rust_used = rust_used or rust_ready
    else:
        bldg_mask, prob_map = segment_buildings_mbi(
            rgb,
            gsd_m,
            use_rust=rust_ready,
            valid_mask=valid_mask,
            progress_cb=progress_cb,
            check_cancelled=check_cancelled,
        )
        rust_used = rust_used or rust_ready

    if check_cancelled:
        check_cancelled()

    # 2. Solar geometry & shadow mask (accounts for anisotropic pixel sizes gsd_x vs gsd_y!)
    if sun_altitude_deg is not None and sun_azimuth_deg is not None:
        sun_alt = max(8.0, min(82.0, float(sun_altitude_deg)))
        sun_az = float(sun_azimuth_deg) % 360.0
    else:
        calc_alt, calc_az = compute_solar_angles(mid_lat, mid_lon, capture_datetime)
        sun_alt = max(12.0, min(80.0, calc_alt if calc_alt > 10.0 else 45.0))
        sun_az = calc_az

    shadow_az_rad = math.radians((sun_az + 180.0) % 360.0)
    raw_dcol = math.sin(shadow_az_rad) / gsd_x
    raw_drow = -math.cos(shadow_az_rad) / gsd_y
    ray_norm = max(1e-9, math.hypot(raw_dcol, raw_drow))
    dcol = raw_dcol / ray_norm
    drow = raw_drow / ray_norm
    step_m_per_px = math.hypot(dcol * gsd_x, drow * gsd_y)
    tan_alt = math.tan(math.radians(sun_alt))

    if progress_cb:
        progress_cb(75, f"正在沿背阳方向（太阳高度角 {sun_alt:.1f}° / 方位角 {sun_az:.1f}°）反演阴影层高…")
    shadow_mask = _estimate_shadow_mask(rgb, bldg_mask, valid_mask=valid_mask)

    # 3. Optional GlobalBuildingAtlas 2025 prior for occluded/shadowless buildings
    gba_geoms: list[Any] = []
    gba_heights: list[float] = []
    gba_tree: STRtree | None = None
    gba_prior_used = False
    if fuse_gba_prior:
        try:
            from src.engines.gba_buildings import query_gba_buildings_for_bbox

            if progress_cb:
                progress_cb(80, "正在叠加 GlobalBuildingAtlas 2025 先验高度校准遮挡建筑…")
            gba_res = query_gba_buildings_for_bbox(
                (min_lon, min_lat, max_lon, max_lat),
                floor_height_m=floor_height_m,
                max_buildings=15000,
                check_cancelled=check_cancelled,
            )
            for ft in gba_res["geojson"]["features"]:
                if not ft["properties"].get("height_estimated"):
                    g = shapely_shape(ft["geometry"])
                    if not g.is_empty:
                        gba_geoms.append(g)
                        gba_heights.append(float(ft["properties"]["height_m"]))
            if gba_geoms:
                gba_tree = STRtree(gba_geoms)
                gba_prior_used = True
        except Exception as exc:
            if exc.__class__.__name__ == "JobCancelledError":
                raise
            logger.info("Optional GBA 2025 prior calibration skipped: %s", exc)

    # 4a. Vectorize surviving building components (Rust Moore-neighbor contour or Python fallback)
    labeled, n_comp = ndimage.label(bldg_mask)
    slices = ndimage.find_objects(labeled)
    px_area_m2 = gsd_x * gsd_y
    fh = max(2.4, min(5.0, float(floor_height_m or 3.2)))
    max_ray_px = max(12, min(220, int(round(120.0 / max(0.2, gsd_m * tan_alt)))))
    simp_deg = max(1e-6, (0.75 * gsd_m) / max(1.0, 0.5 * (lon_m_deg + lat_m_deg)))

    candidates: list[dict[str, Any]] = []
    for comp_id in range(1, n_comp + 1):
        sl = slices[comp_id - 1]
        if sl is None:
            continue
        r0, r1 = sl[0].start, sl[0].stop
        c0, c1 = sl[1].start, sl[1].stop
        comp_mask = labeled[r0:r1, c0:c1] == comp_id
        area_px = int(comp_mask.sum())
        area_m2 = area_px * px_area_m2
        if area_m2 < float(min_area_m2) or area_m2 > float(max_area_m2):
            continue

        contour_px = _rust_trace_moore_contour(comp_mask, r0, c0) if rust_ready else None
        if contour_px is not None:
            rust_used = True
        else:
            contour_px = _trace_component_polygon_px(comp_mask, r0, c0)
        if len(contour_px) < 3:
            continue

        # Convert pixel (col, row) -> exact WGS-84 (lon, lat) via affine+CRS (or bbox fallback)
        coords_wgs = [_px_to_wgs84(cx, cy) for cx, cy in contour_px]
        if coords_wgs[0] != coords_wgs[-1]:
            coords_wgs.append(coords_wgs[0])
        poly = Polygon(coords_wgs).buffer(0)
        if poly.is_empty or poly.geom_type not in ("Polygon", "MultiPolygon"):
            ys_c, xs_c = np.nonzero(comp_mask)
            pts_wgs = [_px_to_wgs84(int(x) + c0, int(y) + r0) for y, x in zip(ys_c, xs_c)]
            poly = MultiPoint(pts_wgs).convex_hull
        if poly.is_empty or poly.geom_type not in ("Polygon", "MultiPolygon"):
            continue
        poly = poly.simplify(simp_deg, preserve_topology=True)
        if poly.is_empty:
            continue

        # Orthogonalize crisp small/medium rectangular buildings (rectangularity >= 0.86)
        if poly.geom_type == "Polygon":
            mrr = poly.minimum_rotated_rectangle
            if mrr.area > 0 and (poly.area / mrr.area) >= 0.86:
                poly = mrr

        seg_score = round(float(prob_map[r0:r1, c0:c1][comp_mask].mean()), 3)
        candidates.append({
            "comp_id": comp_id,
            "bbox_px": (r0, r1, c0, c1),
            "comp_mask": comp_mask,
            "area_m2": area_m2,
            "poly": poly,
            "seg_score": seg_score,
        })

    # 4b. Parallel batch shadow-length photogrammetry (single Rust FFI call or Python fallback)
    rust_shadows = (
        _rust_measure_shadows_batch(
            labeled,
            shadow_mask,
            bldg_mask,
            [c["comp_id"] for c in candidates],
            [c["bbox_px"] for c in candidates],
            dcol,
            drow,
            max_ray_px,
        )
        if (rust_ready and candidates)
        else None
    )
    if rust_shadows is not None:
        rust_used = True

    # 4c. Assemble heights, floors, optional GBA prior calibration & GeoJSON features
    features: list[dict[str, Any]] = []
    method_counts: dict[str, int] = {"shadow_geometry": 0, "shadow_gba_fused": 0, "gba_2025_prior": 0, "estimated": 0}

    for idx, cand in enumerate(candidates):
        r0, _r1, c0, _c1 = cand["bbox_px"]
        area_m2 = cand["area_m2"]
        poly = cand["poly"]
        if rust_shadows is not None:
            shadow_px = float(rust_shadows[0][idx])
            shadow_conf = float(rust_shadows[1][idx])
        else:
            shadow_px, shadow_conf = _measure_building_shadow_length_px(
                cand["comp_mask"], r0, c0, shadow_mask, bldg_mask, dcol, drow, max_ray_px
            )
        shadow_m = shadow_px * step_m_per_px
        shadow_h = max(3.0, min(220.0, shadow_m * tan_alt)) if shadow_px >= 2.0 else None

        # Optional GBA 2025 height lookup (guarded against GEOSException on malformed prior polygons)
        gba_h: float | None = None
        if gba_tree is not None:
            hits = gba_tree.query(poly)
            best_ov = 0.0
            for hi in hits:
                cand_g = gba_geoms[int(hi)]
                try:
                    if cand_g.intersects(poly):
                        ov = cand_g.intersection(poly).area
                        if ov > best_ov:
                            best_ov = ov
                            gba_h = gba_heights[int(hi)]
                except Exception:
                    continue

        if shadow_h is not None and gba_h is not None:
            h_final = round(0.60 * shadow_h + 0.40 * gba_h, 2)
            h_method = "shadow_gba_fused"
            h_conf = round(min(0.95, shadow_conf + 0.12), 3)
        elif shadow_h is not None:
            h_final = round(shadow_h, 2)
            h_method = "shadow_geometry"
            h_conf = shadow_conf
        elif gba_h is not None:
            h_final = round(gba_h, 2)
            h_method = "gba_2025_prior"
            h_conf = 0.72
        else:
            # Conservative footprint-area heuristic only when neither shadow nor GBA prior exists
            h_final = round(18.0 if area_m2 >= 900 else (12.0 if area_m2 >= 250 else 6.4), 2)
            h_method = "estimated"
            h_conf = 0.35

        method_counts[h_method] += 1
        flr_final = max(1, int(round(h_final / fh)))
        seg_score = cand["seg_score"]

        features.append({
            "type": "Feature",
            "properties": {
                "bldg_id": len(features) + 1,
                "height_m": h_final,
                "floor": flr_final,
                "footprint_m2": round(float(area_m2), 1),
                "shadow_length_m": round(float(shadow_m), 2) if shadow_px >= 2.0 else 0.0,
                "height_estimated": h_method == "estimated",
                "floor_estimated": True,
                "height_method": h_method,
                "height_confidence": h_conf,
                "height_source": f"rs_imagery_{used_backend}",
                "seg_confidence": seg_score,
                "seg_backend": used_backend,
                "data_source": f"rs_imagery_{used_backend}",
                "data_year": str(capture_datetime)[:4] if capture_datetime else "2026",
                "source_citation": SEGFORMER_CITATION if used_backend == "segformer" else MBI_CITATION,
            },
            "geometry": shapely_mapping(poly),
        })

    observed_features = [f for f in features if not f["properties"]["height_estimated"]]
    observed_heights = [float(f["properties"]["height_m"]) for f in observed_features]
    observed_floors = [int(f["properties"]["floor"]) for f in observed_features]
    valid_h_cnt = len(observed_features)
    est_h_cnt = len(features) - valid_h_cnt
    summary = {
        "building_count": len(features),
        "valid_height_count": valid_h_cnt,
        "estimated_height_count": est_h_cnt,
        "derived_floor_count": valid_h_cnt,
        "mean_height_m": round(sum(observed_heights) / len(observed_heights), 2) if observed_heights else None,
        "max_height_m": round(max(observed_heights), 2) if observed_heights else None,
        "mean_floor": round(sum(observed_floors) / len(observed_floors), 2) if observed_floors else None,
        "max_floor": max(observed_floors) if observed_floors else None,
        "floor_height_m": fh,
        "seg_backend": used_backend,
        "seg_model": used_model_name,
        "acceleration": "rust_cdylib" if rust_used else "python_fallback",
        "rust_kernel_version": _RUST_KERNEL_VERSION if rust_used else None,
        "fallback_note": fallback_note,
        "height_methods": method_counts,
        "gba_prior_used": gba_prior_used,
        "sun_altitude_deg": sun_alt,
        "sun_azimuth_deg": sun_az,
        "gsd_m_per_px": round(gsd_m, 4),
        "image_size": [int(W), int(H)],
        "georeferenced": bool(info["georeferenced"]),
        "bbox": [round(min_lon, 6), round(min_lat, 6), round(max_lon, 6), round(max_lat, 6)],
        "elapsed_sec": round(time.monotonic() - t0, 2),
        "citation": SEGFORMER_CITATION if used_backend == "segformer" else MBI_CITATION,
        "extracted_at": _utc_now_iso(),
    }

    root = Path(download_root) if download_root else get_writable_gis_downloads_dir()
    out_dir = root / "rs_imagery_extracts"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"rs_buildings_{used_backend}_{stamp}_{uuid.uuid4().hex[:6]}.geojson"
    geojson_obj = {"type": "FeatureCollection", "metadata": summary, "features": features}
    out_path.write_text(json.dumps(geojson_obj, ensure_ascii=False), encoding="utf-8")

    if progress_cb:
        if valid_h_cnt > 0:
            h_desc = f"反演/先验均高 {summary['mean_height_m']} m（推算均值 {summary['mean_floor']} 层，另默认估计 {est_h_cnt} 栋）"
        else:
            h_desc = f"无阴影/先验源高（全部 {est_h_cnt} 栋为面积启发式估计）"
        progress_cb(
            100,
            f"遥感影像提取完成（{used_backend.upper()}）：识别 {len(features)} 栋建筑，{h_desc}",
        )
    return {
        "status": "ok",
        "summary": summary,
        "output_path": str(out_path),
        "geojson": geojson_obj,
    }
