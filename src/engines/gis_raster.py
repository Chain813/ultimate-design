"""Pure Python / PIL GIS-to-raster rendering helpers for ControlNet spatial alignment (UI-agnostic)."""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

from PIL import Image as PILImage
from PIL import ImageDraw, ImageEnhance, ImageFilter

ROOT = Path(__file__).resolve().parents[2]

ROAD_WIDTH_METERS = {1: 30, 2: 20, 3: 12, 4: 6}
BUILDING_DEPTH = {"low": 80, "mid": 160, "high": 220}


def _collect_coords(geometry, lngs, lats):
    """递归收集坐标。"""
    coords = geometry.get("coordinates", [])
    gtype = geometry.get("type", "")
    if gtype == "Point":
        if len(coords) >= 2:
            lngs.append(coords[0])
            lats.append(coords[1])
    elif gtype in ("LineString", "MultiPoint"):
        for c in coords:
            if len(c) >= 2:
                lngs.append(c[0])
                lats.append(c[1])
    elif gtype in ("Polygon", "MultiLineString"):
        for ring in coords:
            for c in ring:
                if len(c) >= 2:
                    lngs.append(c[0])
                    lats.append(c[1])
    elif gtype == "MultiPolygon":
        for poly in coords:
            for ring in poly:
                for c in ring:
                    if len(c) >= 2:
                        lngs.append(c[0])
                        lats.append(c[1])
    elif gtype == "GeometryCollection":
        for g in geometry.get("geometries", []):
            _collect_coords(g, lngs, lats)


def _draw_geometry(draw, geometry, to_pixel, color, width):
    """递归绘制几何图形（线条）。"""
    coords = geometry.get("coordinates", [])
    gtype = geometry.get("type", "")
    if gtype == "LineString":
        points = [to_pixel(c[0], c[1]) for c in coords if len(c) >= 2]
        if len(points) >= 2:
            draw.line(points, fill=color, width=width)
    elif gtype == "MultiLineString":
        for line in coords:
            points = [to_pixel(c[0], c[1]) for c in line if len(c) >= 2]
            if len(points) >= 2:
                draw.line(points, fill=color, width=width)
    elif gtype == "Polygon":
        for ring in coords:
            points = [to_pixel(c[0], c[1]) for c in ring if len(c) >= 2]
            if len(points) >= 2:
                draw.line([*points, points[0]], fill=color, width=width)
    elif gtype == "MultiPolygon":
        for poly in coords:
            for ring in poly:
                points = [to_pixel(c[0], c[1]) for c in ring if len(c) >= 2]
                if len(points) >= 2:
                    draw.line([*points, points[0]], fill=color, width=width)
    elif gtype == "GeometryCollection":
        for g in geometry.get("geometries", []):
            _draw_geometry(draw, g, to_pixel, color, width)


def _draw_geometry_filled(draw, geometry, to_pixel, color):
    """递归绘制几何图形（填充）。"""
    coords = geometry.get("coordinates", [])
    gtype = geometry.get("type", "")
    if gtype == "Polygon":
        for ring in coords:
            points = [to_pixel(c[0], c[1]) for c in ring if len(c) >= 2]
            if len(points) >= 3:
                draw.polygon(points, fill=color)
    elif gtype == "MultiPolygon":
        for poly in coords:
            for ring in poly:
                points = [to_pixel(c[0], c[1]) for c in ring if len(c) >= 2]
                if len(points) >= 3:
                    draw.polygon(points, fill=color)
    elif gtype == "GeometryCollection":
        for g in geometry.get("geometries", []):
            _draw_geometry_filled(draw, g, to_pixel, color)


def _get_boundary_range():
    """从当前激活边界或 Boundary_Scope.geojson 计算统一坐标范围。"""
    from src.config import GIS_FILES

    from src.config.site import get_site_fallback_bbox, uses_demo_site

    if not uses_demo_site():
        bounds = get_site_fallback_bbox()
        return ((bounds[0], bounds[2]), (bounds[1], bounds[3])) if bounds else (None, None)
    boundary_path = GIS_FILES.get("boundary", ROOT / "data/gis/Boundary_Scope.geojson")
    if boundary_path.exists():
        with open(boundary_path, "r", encoding="utf-8") as f:
            bdata = json.load(f)
        blng, blat = [], []
        for feat in bdata.get("features", []):
            _collect_coords(feat["geometry"], blng, blat)
        if blng:
            return (min(blng), max(blng)), (min(blat), max(blat))
    return None, None


@lru_cache(maxsize=20)
def render_geojson_to_image(
    geojson_path: str,
    width: int = 1024,
    height: int = 768,
    line_color: int = 255,
    line_width: int = 2,
    lng_range: tuple | None = None,
    lat_range: tuple | None = None,
    enhance: bool = True,
) -> PILImage.Image:
    """将 GeoJSON 渲染为高质量黑白线稿图，用于 ControlNet 输入。"""
    with open(geojson_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    features = data.get("features", [])
    if not features:
        return PILImage.new("RGB", (width, height), (0, 0, 0))
    all_lngs, all_lats = [], []
    for feat in features:
        _collect_coords(feat["geometry"], all_lngs, all_lats)
    if not all_lngs:
        return PILImage.new("RGB", (width, height), (0, 0, 0))
    lng_min, lng_max = lng_range if lng_range else (min(all_lngs), max(all_lngs))
    lat_min, lat_max = lat_range if lat_range else (min(all_lats), max(all_lats))
    lng_pad = (lng_max - lng_min) * 0.02
    lat_pad = (lat_max - lat_min) * 0.02
    lng_min -= lng_pad
    lng_max += lng_pad
    lat_min -= lat_pad
    lat_max += lat_pad
    img = PILImage.new("RGB", (width, height), (0, 0, 0))
    draw = ImageDraw.Draw(img)

    def to_pixel(lng, lat):
        x = (lng - lng_min) / (lng_max - lng_min) * width
        y = (1 - (lat - lat_min) / (lat_max - lat_min)) * height
        return (x, y)

    for feat in features:
        _draw_geometry(draw, feat["geometry"], to_pixel, line_color, max(3, line_width + 1))
    for feat in features:
        _draw_geometry(draw, feat["geometry"], to_pixel, max(180, line_color - 40), line_width)
    if enhance:
        img = img.filter(ImageFilter.GaussianBlur(radius=0.5))
        img = ImageEnhance.Contrast(img).enhance(1.3)
    return img


@lru_cache(maxsize=20)
def render_depth_map(
    road_path: str,
    building_path: str,
    width: int = 1024,
    height: int = 768,
    lng_range: tuple | None = None,
    lat_range: tuple | None = None,
    mode: str = "plan",
) -> PILImage.Image:
    """渲染道路与建筑高度深度图。"""
    all_lngs, all_lats = [], []
    for p in [road_path, building_path]:
        if Path(p).exists():
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            for feat in data.get("features", []):
                _collect_coords(feat["geometry"], all_lngs, all_lats)
    if not all_lngs:
        return PILImage.new("RGB", (width, height), (0, 0, 0))
    lng_min, lng_max = lng_range if lng_range else (min(all_lngs), max(all_lngs))
    lat_min, lat_max = lat_range if lat_range else (min(all_lats), max(all_lats))
    lng_pad = (lng_max - lng_min) * 0.02
    lat_pad = (lat_max - lat_min) * 0.02
    lng_min -= lng_pad
    lng_max += lng_pad
    lat_min -= lat_pad
    lat_max += lat_pad

    center_lat = (lat_min + lat_max) / 2
    meters_per_deg_lng = 111320 * math.cos(math.radians(center_lat))
    lng_range_m = (lng_max - lng_min) * meters_per_deg_lng
    pixels_per_meter_x = width / max(1.0, lng_range_m)

    img = PILImage.new("L", (width, height), 0)
    draw = ImageDraw.Draw(img)

    def to_pixel(lng, lat):
        x = (lng - lng_min) / (lng_max - lng_min) * width
        y = (1 - (lat - lat_min) / (lat_max - lat_min)) * height
        return (x, y)

    if mode == "perspective":
        for row in range(height):
            gray = int(200 - (row / height) * 170)
            draw.line([(0, row), (width, row)], fill=gray)

    if Path(road_path).exists():
        with open(road_path, "r", encoding="utf-8") as f:
            road_data = json.load(f)
        for feat in road_data.get("features", []):
            level = feat.get("properties", {}).get("level", 4)
            road_width_m = ROAD_WIDTH_METERS.get(level, 6)
            px_width = max(1, int(road_width_m * pixels_per_meter_x))
            if mode == "plan":
                gray = {1: 200, 2: 150, 3: 100, 4: 60}.get(level, 60)
            else:
                gray = {1: 230, 2: 190, 3: 150, 4: 110}.get(level, 110)
            _draw_geometry(draw, feat["geometry"], to_pixel, gray, px_width)

    if Path(building_path).exists():
        with open(building_path, "r", encoding="utf-8") as f:
            bldg_data = json.load(f)
        for feat in bldg_data.get("features", []):
            props = feat.get("properties", {})
            floor = props.get("Floor") or props.get("floor") or props.get("levels") or 0
            try:
                floor = int(float(floor))
            except (ValueError, TypeError):
                floor = 0
            height_m = floor * 3.5
            if height_m <= 12:
                depth_val = BUILDING_DEPTH["low"]
            elif height_m <= 24:
                depth_val = BUILDING_DEPTH["mid"]
            else:
                depth_val = BUILDING_DEPTH["high"]
            if mode == "perspective":
                depth_val = min(255, depth_val + 40)
            _draw_geometry(draw, feat["geometry"], to_pixel, depth_val, 3)

    return img


@lru_cache(maxsize=20)
def render_landuse_overlay(
    landuse_path: str,
    width: int = 1024,
    height: int = 768,
    lng_range: tuple | None = None,
    lat_range: tuple | None = None,
) -> PILImage.Image:
    """渲染用地类型色块叠加图，用于 ControlNet 语义约束。"""
    if not Path(landuse_path).exists():
        return PILImage.new("RGB", (width, height), (0, 0, 0))
    with open(landuse_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return render_landuse_features(data.get("features", []), width, height, lng_range, lat_range)


def render_landuse_features(features, width, height, lng_range=None, lat_range=None):
    """Render an already-resolved project layer without re-reading a global demo file."""
    all_lngs, all_lats = [], []
    for feat in features:
        _collect_coords(feat["geometry"], all_lngs, all_lats)
    if not all_lngs:
        return PILImage.new("RGB", (width, height), (0, 0, 0))
    lng_min, lng_max = lng_range if lng_range else (min(all_lngs), max(all_lngs))
    lat_min, lat_max = lat_range if lat_range else (min(all_lats), max(all_lats))
    lng_pad = (lng_max - lng_min) * 0.02
    lat_pad = (lat_max - lat_min) * 0.02
    lng_min -= lng_pad
    lng_max += lng_pad
    lat_min -= lat_pad
    lat_max += lat_pad
    img = PILImage.new("RGB", (width, height), (0, 0, 0))
    draw = ImageDraw.Draw(img)

    def to_pixel(lng, lat):
        x = (lng - lng_min) / (lng_max - lng_min) * width
        y = (1 - (lat - lat_min) / (lat_max - lat_min)) * height
        return (x, y)

    landuse_colors = {
        "居住": (80, 80, 80),
        "商业": (160, 120, 60),
        "工业": (100, 100, 100),
        "绿地": (40, 120, 40),
        "道路": (180, 180, 180),
        "公共设施": (60, 60, 160),
        "水域": (40, 40, 120),
    }
    for feat in features:
        props = feat.get("properties", {})
        land_type = str(props.get("lu_type") or props.get("land_type") or props.get("LandUse") or "")
        color = next((value for name, value in landuse_colors.items() if name in land_type), (60, 60, 60))
        _draw_geometry_filled(draw, feat["geometry"], to_pixel, color)
    return img
