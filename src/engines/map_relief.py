"""Read a user-selected elevation raster for one north-up analysis frame only.

No downloads, inferred location, storage of DEMs or use of the building-shadow model.
"""
from __future__ import annotations

import base64
import hashlib
from io import BytesIO
import math
import re
from typing import BinaryIO

import numpy as np
from PIL import Image
from pyproj import CRS, Geod, Transformer
from pyproj.exceptions import ProjError
from scipy.ndimage import map_coordinates

from src.engines.rs_imagery_extractor import _parse_geokey_info

_GEOD = Geod(ellps="WGS84")
_MAX_GRID = 1024
# Exact, unresampled v1 teaching crop; its filename can change after download.
_TEACHING_DSM = "3e2127332dce345de10bcd0b7efce04bf34256deeb1a529b5d02536fdaab8820"


def _read(stream: BinaryIO):
    with Image.open(stream, formats=("TIFF",)) as im:
        if len(im.getbands()) != 1 or im.mode not in ("F", "I", "I;16", "I;16L", "I;16B"):
            raise ValueError("需要单波段 16/32 位高程 GeoTIFF，不能使用普通影像。")
        if im.width * im.height > 25_000_000:
            raise ValueError("高程栅格超过 2500 万像元，请先裁至研究区及周边。")
        tags = im.tag_v2
        epsg, pixel_type = _parse_geokey_info(tags)
        tie, scale = tags.get(33922), tags.get(33550)
        if not epsg or not scale or not tie or len(tie) != 6 or len(scale) < 2:
            raise ValueError("高程缺少 EPSG 或有效像元定位，需使用含坐标系的北向 GeoTIFF。")
        if tags.get(34264) or tags.get(274, 1) != 1 or min(scale[:2]) <= 0:
            raise ValueError("请先将高程重投影为北向规则格网。")
        keys = tags[34735]
        for key, offset, _, value in zip(keys[4::4], keys[5::4], keys[6::4], keys[7::4]):
            if key == 4099 and (offset or value != 9001):
                raise ValueError("请将垂直高程单位转换为米。")
        i, j, _, x, y, _ = tie
        dx, dy = scale[:2]
        # PixelIsPoint tie points denote centers, PixelIsArea denotes the upper left corner.
        half = .5 if pixel_type == 1 else 0
        cx, cy = x + (half - i) * dx, y - (half - j) * dy
        nodata = tags.get(42113)
        z = np.array(im, dtype=np.float32)
        if nodata is not None:
            z[z == np.float32(nodata)] = np.nan
        z[~np.isfinite(z)] = np.nan
        return z, CRS.from_epsg(epsg), cx, cy, dx, dy


def _illuminate(z, x_m, y_m):
    """Horn 3x3 derivatives with north at the top. Illumination: 315° azimuth / 45° altitude."""
    nw, n, ne = z[:-2, :-2], z[:-2, 1:-1], z[:-2, 2:]
    w, center, e = z[1:-1, :-2], z[1:-1, 1:-1], z[1:-1, 2:]
    sw, s, se = z[2:, :-2], z[2:, 1:-1], z[2:, 2:]
    east = ((ne - nw) + 2 * (e - w) + (se - sw)) / (8 * x_m)
    south = ((sw - nw) + 2 * (s - n) + (se - ne)) / (8 * y_m)
    lit = (.5 * (east + south) + math.sqrt(.5)) / np.sqrt(1 + east**2 + south**2)
    valid = np.isfinite(lit) & np.isfinite(center)
    if not valid.any():
        raise ValueError("当前画框没有可计算晕渲的高程，请检查覆盖范围和缺测值。")
    # Soft, fixed contrast around flat terrain. No per-image stretch or synthetic texture.
    tone = np.clip(228 + 294 * (np.where(valid, lit, math.sqrt(.5)) - math.sqrt(.5)), 158, 249)
    rgba = np.stack([tone - 3, tone + 1, tone + 3, 255 * valid], axis=-1).round().astype("uint8")
    return rgba, float(valid.mean())


def make_relief(stream: BinaryIO, name: str, bounds: list[float]):
    if not isinstance(bounds, list) or len(bounds) != 4:
        raise ValueError("请重新选择北向取景范围。")
    west, south, east, north = map(float, bounds)
    if not (-180 <= west < east <= 180 and -85.051129 <= south < north <= 85.051129):
        raise ValueError("取景超出 Web Mercator 可用范围。")
    try:
        elevations, crs, x0, y0, dx, dy = _read(stream)
        # Determine actual native ground spacing at the site, not nominal Web Mercator meters.
        lon, lat = (west + east) / 2, (south + north) / 2
        native = Transformer.from_crs(4326, crs, always_xy=True)
        geographic = Transformer.from_crs(crs, 4326, always_xy=True)
        x, y = native.transform(lon, lat, errcheck=True)
        mx = _GEOD.inv(lon, lat, *geographic.transform(x + dx, y, errcheck=True))[2]
        my = _GEOD.inv(lon, lat, *geographic.transform(x, y - dy, errcheck=True))[2]
        span_x = _GEOD.inv(west, lat, east, lat)[2]
        span_y = _GEOD.inv(lon, south, lon, north)[2]
        if not all(math.isfinite(v) and v > 0 for v in (mx, my, span_x, span_y)):
            raise ValueError("无法确定高程的实际像元间距。")
        cols, rows = span_x / mx, span_y / my
        step = max(1, max(cols, rows) / _MAX_GRID)
        width, height = round(cols / step), round(rows / step)
        if min(width, height) < 3:
            raise ValueError("该画框高程样本不足，请放大取景范围或换用更精细的高程。")
        # Sample one additional cell around the visible map to differentiate at its edges.
        merc = Transformer.from_crs(4326, 3857, always_xy=True)
        left, bottom = merc.transform(west, south)
        right, top = merc.transform(east, north)
        grid_x = left + (np.arange(width + 2) - .5) * (right - left) / width
        grid_y = top - (np.arange(height + 2) - .5) * (top - bottom) / height
        xy = Transformer.from_crs(3857, crs, always_xy=True)
        xx, yy = xy.transform(*np.meshgrid(grid_x, grid_y))
        sample = map_coordinates(elevations, [(y0 - yy) / dy, (xx - x0) / dx],
                                 order=1, mode="constant", cval=np.nan)
    except (ProjError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("无法读取此高程 GeoTIFF 或其坐标系。") from exc
    rgba, coverage = _illuminate(sample, span_x / width, span_y / height)
    encoded = BytesIO()
    Image.fromarray(rgba).save(encoded, format="PNG")
    is_crop = False
    if elevations.shape == (289, 325):
        stream.seek(0)
        is_crop = hashlib.file_digest(stream, "sha256").hexdigest() == _TEACHING_DSM
    copernicus = is_crop or (crs.to_epsg() == 4326 and elevations.shape[0] == 3600
                  and math.isclose(dy, 1 / 3600)
                  and re.fullmatch(r"Copernicus_DSM_COG_10_[NS]\d{2}_00_[EW]\d{3}_00_DEM\.tiff?", name, re.I))
    return {
        "bounds": [west, south, east, north], "grid": [width, height],
        "crs": crs.to_string(), "resolution_m": [round(mx, 3), round(my, 3)],
        "coverage": coverage, "source": "glo30" if copernicus else "local",
        "png": base64.b64encode(encoded.getvalue()).decode("ascii"),
    }
