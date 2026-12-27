"""L6-E Task 1A: Parcel-Level Statutory Control Unit Sheet Compiler (`控规分地块法定图则卡`)
and Isolated Read-Only-Safe DuckDB Store (`ControlUnitSheetStore`).

Hard architectural invariants:
- Single metric CRS plane via `build_analysis_plane` (CGCS2000 / local UTM) with true 1:1
  map aspect ratio, deterministic scale ladder `(500, 1000, 2000, 5000, 10000)`, north arrow,
  and graphic metric scale bar.
- Single grounded regulatory truth (C3 & C4): when `project_dir` and `project_id` are supplied,
  reads active human-locked `planning_conditions_ledger` strictly read-only via
  `resolve_effective_planning_conditions` so locked conditions ALWAYS take precedence over
  unverified caller inputs with zero numeric contradictions. Missing/unverified indicators
  render strictly as `未核定（待补录）` (NEVER `0`); real explicit `0` values stay `0`.
- Produces three verified deliverables:
  1. Editable layered vector SVG (XML-verified with `<g id="redline">`, `<g id="setback">`,
     `<g id="no_access">`, `<g id="access_arrows">`, `<g id="facility_icons">`,
     `<g id="control_table">` + GB 45438-2025 `<metadata>` XML block);
  2. High-resolution 300 DPI PNG stamped via `stamp_png_gb45438`;
  3. Metric AutoCAD R2010 (`AC1024`, `$INSUNITS=6`) DXF with all 6 regulatory layers
     (`01_REDLINE`..`06_CONTROL_TABLE`), verified by `ezdxf.read()` roundtrip.
- Persists mutable sheet metadata strictly in `<project_dir>/harness-proposals.duckdb`
  (`control_unit_sheets`) via `_DB_LOCK`, `_DB_CONFIG`, `_safe_rollback`, and `_table_exists_ro`.
  NEVER writes `workspace.duckdb` or `project-materials.duckdb`; read methods strictly open
  DuckDB `read_only=True` (0-byte SHA-256 read immutability).
"""
from __future__ import annotations

from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from io import BytesIO, StringIO
import json
import math
import os
from pathlib import Path
import re
import struct
import threading
from typing import Any
from uuid import uuid4
import xml.etree.ElementTree as ET
import zlib

import duckdb
import matplotlib
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.backends.backend_svg import FigureCanvasSVG
from matplotlib.figure import Figure
from matplotlib.patches import Circle, FancyArrowPatch, FancyBboxPatch, PathPatch, Rectangle
from matplotlib.path import Path as MplPath
from shapely import force_2d, get_coordinates, make_valid
from shapely.geometry import LineString, MultiLineString, MultiPoint, MultiPolygon, Point, Polygon, shape
from shapely.geometry.base import BaseGeometry
from shapely.geometry.polygon import orient
from shapely.ops import nearest_points, substring, unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _now_iso,
    build_analysis_plane,
    safe_geojson_output,
)
from desktop.backend.harness_planning.conditions_ledger import (
    PLANNING_CONDITION_BOUNDS,
    _safe_rollback,
    _table_exists_ro,
    resolve_effective_planning_conditions,
)
from desktop.backend.harness_s6.compliance import (
    GB45438_EXPLICIT_SHORT,
    GB45438_HUMAN_SHORT,
    GB45438_STANDARD,
    GB45438_XMP_NS,
    build_gb45438_metadata,
    stamp_png_gb45438,
)
from desktop.backend.harness_sp1.store import (
    ALLOWED_ORIGINS,
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _digest,
    _encode,
    _init_tables,
)
from desktop.backend.project_layer_settings import _checked_file

_RENDER_LOCK = threading.Lock()
_CJK_FONTS = ["Microsoft YaHei", "SimHei", "PingFang SC", "Noto Sans CJK SC", "DejaVu Sans"]
_SHEET_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_WIN_RESERVED_STEMS = frozenset({
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
})
_ILLEGAL_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

CONTROL_UNIT_SHEET_REV = "l6e-control-unit-sheet.v1"
MISSING_REGULATORY_LABEL = "未核定（待补录）"

# Standard intersection vehicular no-access clearance per CJJ 37 / GB 50220 (meters)
INTERSECTION_NO_ACCESS_M: dict[str, float] = {
    "arterial": 70.0,
    "collector": 50.0,
    "branch": 30.0,
}

ROAD_CLASS_ALIASES: dict[str, str] = {
    "arterial": "arterial",
    "主干路": "arterial",
    "主干道": "arterial",
    "快速路": "arterial",
    "expressway": "arterial",
    "primary": "arterial",
    "trunk": "arterial",
    "collector": "collector",
    "次干路": "collector",
    "次干道": "collector",
    "secondary": "collector",
    "branch": "branch",
    "支路": "branch",
    "街坊路": "branch",
    "居住区道路": "branch",
    "tertiary": "branch",
    "residential": "branch",
    "local": "branch",
    "alley": "branch",
}

ROAD_CLASS_ZH: dict[str, str] = {
    "arterial": "主干路",
    "collector": "次干路",
    "branch": "支路",
}

# Lower-class road preferred for vehicular entry (`branch` > `collector` > `arterial`)
_VEHICULAR_CLASS_PRIORITY: dict[str, int] = {"branch": 1, "collector": 2, "arterial": 3}
_PEDESTRIAN_CLASS_PRIORITY: dict[str, int] = {"collector": 1, "arterial": 2, "branch": 3}
_INTERSECTION_CLASS_RANK: dict[str, int] = {"arterial": 3, "collector": 2, "branch": 1}

DEFAULT_ROAD_CLASS_SETBACK_M: dict[str, float] = {
    "arterial": 10.0,
    "collector": 8.0,
    "branch": 5.0,
}
DEFAULT_LOT_SETBACK_M = 3.0

SCALE_LADDER: tuple[int, ...] = (500, 1000, 2000, 5000, 10000)

CONTROL_SHEET_DXF_LAYERS: dict[str, dict[str, Any]] = {
    "01_REDLINE": {"label": "规划用地红线", "aci": 1, "rgb": (215, 0, 21), "linetype": "Continuous"},
    "02_BUILDING_CONTROL_LINE": {"label": "建筑控制线", "aci": 6, "rgb": (190, 24, 93), "linetype": "DASHED"},
    "03_NO_ACCESS_BAR": {"label": "机动车禁止开口段", "aci": 1, "rgb": (220, 38, 38), "linetype": "Continuous"},
    "04_ACCESS_ARROWS": {"label": "推荐出入口箭头", "aci": 5, "rgb": (29, 78, 216), "linetype": "Continuous"},
    "05_FACILITY_ICONS": {"label": "虚位公服控制符号", "aci": 3, "rgb": (15, 118, 110), "linetype": "Continuous"},
    "06_CONTROL_TABLE": {"label": "法定控制指标表与图框", "aci": 7, "rgb": (15, 23, 42), "linetype": "Continuous"},
}
DXF_LAYER_NAMES: tuple[str, ...] = tuple(CONTROL_SHEET_DXF_LAYERS.keys())

SVG_LAYER_GIDS: tuple[str, ...] = (
    "redline",
    "setback",
    "no_access",
    "access_arrows",
    "facility_icons",
    "control_table",
)

# Floating public facility icon codes (`虚位控制符号`): key -> (icon_code, zh_label, default_unit)
FACILITY_ICON_CODES: dict[str, tuple[str, str, str]] = {
    "kindergarten_m2": ("幼", "幼儿园", "m²"),
    "elderly_care_m2": ("老", "养老服务设施", "m²"),
    "community_center_m2": ("社", "社区服务中心", "m²"),
    "health_station_m2": ("卫", "社区卫生服务站", "m²"),
    "parking_spaces": ("P", "公共停车场", "车位"),
    "public_parking": ("P", "公共停车场", "车位"),
    "pocket_park_m2": ("绿", "口袋公园/公共绿地", "m²"),
    "public_green_m2": ("绿", "公共绿地", "m²"),
}

_SVG_NS = "http://www.w3.org/2000/svg"
_RDF_NS = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
_XLINK_NS = "http://www.w3.org/1999/xlink"
_DC_NS = "http://purl.org/dc/elements/1.1/"
_CC_NS = "http://creativecommons.org/ns#"


# ---------------------------------------------------------------------------
# 1. Strict Input Validation & Geometry Helpers
# ---------------------------------------------------------------------------


def _load_ezdxf():
    import ezdxf

    return ezdxf


def _sanitize_text(val: Any, *, max_len: int | None = None) -> str:
    """Strip XML 1.0 illegal control characters and normalize CR/LF/TAB to spaces."""
    if val is None:
        return ""
    s = str(val).replace("\r", " ").replace("\n", " ").replace("\t", " ")
    s = _ILLEGAL_XML_CTRL_RE.sub("", s).strip()
    if max_len is not None and len(s) > max_len:
        return s[:max_len]
    return s


def _validate_sheet_id(raw_sid: Any) -> str:
    """Validate `sheet_id` forbidding NTFS ADS (`:`), `..`, trailing `.`, and Windows reserved names."""
    clean = _check_ref(raw_sid, "INVALID_SHEET_ID")
    if (
        not _SHEET_ID_RE.fullmatch(clean)
        or ":" in clean
        or ".." in clean
        or clean.endswith(".")
    ):
        raise StoreError("INVALID_SHEET_ID", status_code=400)
    stem = clean.split(".", 1)[0].lower()
    if stem in _WIN_RESERVED_STEMS:
        raise StoreError("INVALID_SHEET_ID", status_code=400)
    if os.name == "nt" and any(os.path.isreserved(f"{clean}.{ext}") for ext in ("svg", "png", "dxf")):
        raise StoreError("INVALID_SHEET_ID", status_code=400)
    return clean


def _normalize_analysis_crs(analysis_crs: Any) -> str | None:
    if analysis_crs is None:
        return None
    if not isinstance(analysis_crs, str):
        raise ValueError("analysis_crs 必须为字符串或空。")
    cleaned = analysis_crs.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return cleaned


def _parse_finite_float(
    val: Any,
    name: str,
    *,
    optional: bool = False,
    min_val: float | None = None,
    exclusive_min: float | None = None,
    max_val: float | None = None,
) -> float | None:
    if val is None or val == "":
        if optional:
            return None
        raise ValueError(f"{name} 不能为空。")
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        raise ValueError(f"{name} 必须为有限数值，不能为布尔值或非数值类型。")
    fv = float(val)
    if not math.isfinite(fv):
        raise ValueError(f"{name} 必须为有限数值。")
    if min_val is not None and fv < min_val:
        raise ValueError(f"{name} 不得小于 {min_val}: {fv}")
    if exclusive_min is not None and fv <= exclusive_min:
        raise ValueError(f"{name} 必须严格大于 {exclusive_min}: {fv}")
    if max_val is not None and fv > max_val:
        raise ValueError(f"{name} 不得大于 {max_val}: {fv}")
    return fv


def _validate_coord_tree(coords: Any, name: str, *, check_wgs84: bool = False) -> None:
    """Recursively reject bool, non-numeric, NaN, Inf, or out-of-range coordinates."""
    if not isinstance(coords, (list, tuple)) or len(coords) == 0:
        raise ValueError(f"{name} 坐标数组不能为空。")
    first = coords[0]
    if isinstance(first, (list, tuple)):
        for sub in coords:
            _validate_coord_tree(sub, name, check_wgs84=check_wgs84)
        return
    if len(coords) < 2:
        raise ValueError(f"{name} 坐标点维数不足。")
    vals: list[float] = []
    for item in coords[:2]:
        if isinstance(item, bool) or not isinstance(item, (int, float, Decimal)):
            raise ValueError(f"{name} 包含非法坐标值（布尔或非数值）: {item!r}")
        fv = float(item)
        if not math.isfinite(fv):
            raise ValueError(f"{name} 包含非有限坐标 (NaN/Inf)。")
        vals.append(fv)
    if check_wgs84 and not (-180.0 <= vals[0] <= 180.0 and -90.0 <= vals[1] <= 90.0):
        raise ValueError(f"{name} 经纬度坐标超出范围: ({vals[0]}, {vals[1]})")


def _extract_polygonal(geom: BaseGeometry | None, *, min_area: float = 0.0) -> Polygon | MultiPolygon | None:
    if geom is None or geom.is_empty:
        return None
    polys: list[Polygon] = []

    def _collect(g: BaseGeometry) -> None:
        if g.is_empty:
            return
        if isinstance(g, Polygon):
            if float(g.area) > min_area:
                polys.append(g)
        elif hasattr(g, "geoms"):
            for sub in g.geoms:
                _collect(sub)

    _collect(geom)
    if not polys:
        return None
    merged = unary_union(polys) if len(polys) > 1 else polys[0]
    if isinstance(merged, Polygon):
        return merged if float(merged.area) > min_area else None
    if isinstance(merged, MultiPolygon):
        kept = [p for p in merged.geoms if float(p.area) > min_area]
        if not kept:
            return None
        return kept[0] if len(kept) == 1 else MultiPolygon(kept)
    return _extract_polygonal(merged, min_area=min_area) if hasattr(merged, "geoms") else None


def _iter_polygons(geom: BaseGeometry | None) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if hasattr(geom, "geoms"):
        out: list[Polygon] = []
        for sub in geom.geoms:
            out.extend(_iter_polygons(sub))
        return out
    return []


def _iter_lines(geom: BaseGeometry | None, *, min_len: float = 1e-4) -> list[LineString]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom] if float(geom.length) > min_len else []
    if isinstance(geom, MultiLineString):
        return [g for g in geom.geoms if isinstance(g, LineString) and float(g.length) > min_len]
    if hasattr(geom, "geoms"):
        out: list[LineString] = []
        for sub in geom.geoms:
            out.extend(_iter_lines(sub, min_len=min_len))
        return out
    return []


def _parse_parcel_polygon(raw: Any, *, crs: str) -> tuple[Polygon | MultiPolygon, bool]:
    """Validate and parse `parcel_geometry` into a valid 2D Polygon/MultiPolygon.

    Returns `(geometry, was_repaired)`. Rejects empty, non-polygonal, bool, NaN, or Inf coordinates.
    """
    check_wgs84 = str(crs or "EPSG:4326").strip().upper() == "EPSG:4326"
    if isinstance(raw, BaseGeometry):
        g2d = force_2d(raw)
        if g2d.is_empty:
            raise ValueError("EMPTY_PARCEL_GEOMETRY: parcel_geometry 不能为空。")
        coords_arr = get_coordinates(g2d)
        if coords_arr.size == 0 or not all(math.isfinite(float(v)) for v in coords_arr.ravel()):
            raise ValueError("INVALID_PARCEL_COORDINATES: 包含 NaN/Inf 坐标。")
        if g2d.geom_type not in ("Polygon", "MultiPolygon"):
            raise ValueError(f"PARCEL_MUST_BE_POLYGON: 仅支持面状宗地，不支持 {g2d.geom_type}。")
        repaired = False
        if not g2d.is_valid:
            g2d = make_valid(g2d)
            repaired = True
        poly = _extract_polygonal(g2d)
        if poly is None or float(poly.area) <= 0.0:
            raise ValueError("INVALID_PARCEL_GEOMETRY: 宗地面几何无效或面积为零。")
        return poly, repaired

    if not isinstance(raw, dict):
        raise ValueError("INVALID_PARCEL_GEOMETRY: parcel_geometry 必须为 GeoJSON 字典。")

    geom_dict = raw.get("geometry") if raw.get("type") == "Feature" else raw
    if not isinstance(geom_dict, dict):
        raise ValueError("INVALID_PARCEL_GEOMETRY: 缺少有效的 geometry 字段。")

    gtype = geom_dict.get("type")
    if gtype not in ("Polygon", "MultiPolygon"):
        raise ValueError(f"PARCEL_MUST_BE_POLYGON: 宗地必须为 Polygon/MultiPolygon，收到 {gtype!r}。")

    raw_coords = geom_dict.get("coordinates")
    _validate_coord_tree(raw_coords, "parcel_geometry", check_wgs84=check_wgs84)

    parts = [raw_coords] if gtype == "Polygon" else raw_coords
    if not isinstance(parts, (list, tuple)) or not parts:
        raise ValueError("EMPTY_PARCEL_GEOMETRY: 宗地坐标环为空。")
    for part in parts:
        if not isinstance(part, (list, tuple)) or not part:
            raise ValueError("EMPTY_PARCEL_GEOMETRY: 宗地坐标环为空。")
        for ring in part:
            if not isinstance(ring, (list, tuple)) or len(ring) < 4:
                raise ValueError("INVALID_POLYGON_RING: 多边形环至少需要 4 个闭合顶点。")
            if tuple(ring[0][:2]) != tuple(ring[-1][:2]):
                raise ValueError("INVALID_POLYGON_RING: 多边形首尾顶点必须闭合。")

    try:
        g2d = force_2d(shape(geom_dict))
    except Exception as exc:
        raise ValueError(f"INVALID_PARCEL_GEOMETRY: 无法解析宗地几何: {exc}") from exc

    if g2d.is_empty:
        raise ValueError("EMPTY_PARCEL_GEOMETRY: 宗地几何为空。")
    repaired = False
    if not g2d.is_valid:
        g2d = make_valid(g2d)
        repaired = True
    poly = _extract_polygonal(g2d)
    if poly is None or float(poly.area) <= 0.0:
        raise ValueError("INVALID_PARCEL_GEOMETRY: 宗地修复后无有效多边形面积。")
    return poly, repaired


def _extract_feature_list(raw: Any, name: str) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        if raw.get("type") == "FeatureCollection":
            feats = raw.get("features")
            if not isinstance(feats, (list, tuple)):
                raise ValueError(f"{name}.features 必须为列表。")
            out: list[dict[str, Any]] = []
            for idx, feat in enumerate(feats):
                if not isinstance(feat, dict):
                    raise ValueError(f"{name}[{idx}] 必须为对象。")
                out.append(feat)
            return out
        return [raw]
    if isinstance(raw, (list, tuple)):
        out = []
        for idx, item in enumerate(raw):
            if not isinstance(item, dict):
                raise ValueError(f"{name}[{idx}] 必须为对象。")
            out.append(item)
        return out
    raise ValueError(f"{name} 必须为对象列表或 GeoJSON FeatureCollection。")


def _prop_get(item: dict[str, Any], *keys: str) -> Any:
    is_feat = item.get("type") == "Feature"
    for k in keys:
        if is_feat and k == "type":
            continue
        if k in item and item[k] is not None:
            return item[k]
    props = item.get("properties")
    if isinstance(props, dict):
        for k in keys:
            if k in props and props[k] is not None:
                return props[k]
    return None


def _normalize_road_class(raw_cls: Any, width_m: float | None = None) -> str:
    if isinstance(raw_cls, str) and raw_cls.strip():
        key = raw_cls.strip().lower()
        if key in ROAD_CLASS_ALIASES:
            return ROAD_CLASS_ALIASES[key]
        raw_s = raw_cls.strip()
        if raw_s in ROAD_CLASS_ALIASES:
            return ROAD_CLASS_ALIASES[raw_s]
    if width_m is not None:
        if width_m >= 30.0:
            return "arterial"
        if width_m >= 18.0:
            return "collector"
    return "branch"


def _parse_road_records(raw: Any, *, crs: str) -> list[dict[str, Any]]:
    check_wgs84 = str(crs or "EPSG:4326").strip().upper() == "EPSG:4326"
    items = _extract_feature_list(raw, "abutting_roads")
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        raw_geom = item.get("geometry") if "geometry" in item else item
        if isinstance(raw_geom, BaseGeometry):
            g2d = force_2d(raw_geom)
            if g2d.is_empty:
                raise ValueError(f"abutting_roads[{idx}] 道路几何不能为空。")
            coords_arr = get_coordinates(g2d)
            if coords_arr.size == 0 or not all(math.isfinite(float(v)) for v in coords_arr.ravel()):
                raise ValueError(f"abutting_roads[{idx}] 包含非有限坐标。")
            if g2d.geom_type not in ("LineString", "MultiLineString"):
                raise ValueError(f"abutting_roads[{idx}] 道路必须为折线几何: {g2d.geom_type}")
        elif isinstance(raw_geom, dict):
            gtype = raw_geom.get("type")
            if gtype not in ("LineString", "MultiLineString"):
                raise ValueError(f"abutting_roads[{idx}] 道路必须为 LineString/MultiLineString: {gtype!r}")
            _validate_coord_tree(raw_geom.get("coordinates"), f"abutting_roads[{idx}]", check_wgs84=check_wgs84)
            try:
                g2d = force_2d(shape(raw_geom))
            except Exception as exc:
                raise ValueError(f"abutting_roads[{idx}] 道路几何解析失败: {exc}") from exc
            if g2d.is_empty or float(g2d.length) <= 0.0:
                raise ValueError(f"abutting_roads[{idx}] 道路几何为空或长度为零。")
        else:
            raise ValueError(f"abutting_roads[{idx}] 缺少有效道路几何。")

        rid_raw = _prop_get(item, "road_id", "road_ref", "id")
        road_id = str(rid_raw).strip() if rid_raw is not None and str(rid_raw).strip() else f"road_{idx + 1}"
        name_raw = _prop_get(item, "name", "road_name", "label")
        width_raw = _prop_get(item, "width_m", "redline_width_m")
        width_m = _parse_finite_float(
            width_raw, f"abutting_roads[{idx}].width_m", optional=True, exclusive_min=0.0, max_val=200.0
        )
        cls_raw = _prop_get(item, "road_class", "class", "highway", "level")
        road_class = _normalize_road_class(cls_raw, width_m=width_m)
        sanitized_rname = _sanitize_text(name_raw, max_len=64) if name_raw is not None else ""
        road_name = sanitized_rname or f"{ROAD_CLASS_ZH[road_class]}{idx + 1}"
        out.append({
            "road_id": road_id,
            "name": road_name,
            "road_class": road_class,
            "width_m": width_m,
            "geometry": g2d,
        })
    return out


def _parse_context_polygons(raw: Any, name: str, *, crs: str) -> list[dict[str, Any]]:
    check_wgs84 = str(crs or "EPSG:4326").strip().upper() == "EPSG:4326"
    items = _extract_feature_list(raw, name)
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        raw_geom = item.get("geometry") if "geometry" in item else item
        if isinstance(raw_geom, BaseGeometry):
            g2d = force_2d(raw_geom)
            if g2d.is_empty:
                continue
            coords_arr = get_coordinates(g2d)
            if coords_arr.size == 0 or not all(math.isfinite(float(v)) for v in coords_arr.ravel()):
                raise ValueError(f"{name}[{idx}] 包含非有限坐标。")
        elif isinstance(raw_geom, dict):
            gtype = raw_geom.get("type")
            if gtype not in ("Polygon", "MultiPolygon"):
                raise ValueError(f"{name}[{idx}] 必须为多边形几何: {gtype!r}")
            raw_coords = raw_geom.get("coordinates")
            _validate_coord_tree(raw_coords, f"{name}[{idx}]", check_wgs84=check_wgs84)
            parts = [raw_coords] if gtype == "Polygon" else raw_coords
            if not isinstance(parts, (list, tuple)) or not parts:
                raise ValueError(f"{name}[{idx}] 多边形坐标环为空。")
            for part in parts:
                if not isinstance(part, (list, tuple)) or not part:
                    raise ValueError(f"{name}[{idx}] 多边形坐标环为空。")
                for ring in part:
                    if not isinstance(ring, (list, tuple)) or len(ring) < 4:
                        raise ValueError(f"{name}[{idx}] INVALID_POLYGON_RING: 多边形环至少需要 4 个闭合顶点。")
                    if tuple(ring[0][:2]) != tuple(ring[-1][:2]):
                        raise ValueError(f"{name}[{idx}] INVALID_POLYGON_RING: 多边形首尾顶点必须闭合。")
            g2d = force_2d(shape(raw_geom))
        else:
            raise ValueError(f"{name}[{idx}] 缺少有效几何。")
        if not g2d.is_valid:
            g2d = make_valid(g2d)
        poly = _extract_polygonal(g2d)
        if poly is None:
            continue
        lbl = _prop_get(item, "label", "name", "parcel_ref", "lock_id", "id")
        clean_lbl = _sanitize_text(lbl, max_len=48) if lbl is not None else ""
        out.append({
            "label": clean_lbl or f"{name}_{idx + 1}",
            "geometry": poly,
        })
    return out


# ---------------------------------------------------------------------------
# 2. Metric Edge Classification, Piecewise Setback & Access Control Solver
# ---------------------------------------------------------------------------


def _edge_faces_road(
    seg: LineString,
    out_normal: tuple[float, float],
    road_geom: BaseGeometry,
    max_dist_m: float,
    *,
    parcel_proj: Polygon | MultiPolygon | None = None,
) -> float | None:
    """Return distance to `road_geom` if `seg` genuinely faces outward along it without self-occlusion."""
    if road_geom is None or road_geom.is_empty:
        return None
    seg_len = float(seg.length)
    if seg_len <= 1e-3:
        return None
    mid = seg.interpolate(0.5, normalized=True)
    d_mid = float(mid.distance(road_geom))
    if d_mid > max_dist_m:
        return None
    if d_mid <= 1e-4:
        overlap_len = float(seg.intersection(road_geom.buffer(0.5)).length)
        return 0.0 if overlap_len >= 0.35 * seg_len else None

    _, p_tgt = nearest_points(mid, road_geom)
    dx = float(p_tgt.x) - float(mid.x)
    dy = float(p_tgt.y) - float(mid.y)
    dist = math.hypot(dx, dy)
    if dist <= 1e-6:
        return 0.0
    facing_cos = (dx / dist) * out_normal[0] + (dy / dist) * out_normal[1]
    if facing_cos < 0.35:
        return None

    # Concave parcel self-occlusion guard: reject inner courtyard edges looking across own wing
    if parcel_proj is not None and float(LineString([mid, p_tgt]).intersection(parcel_proj).length) > 0.5:
        return None

    # Guard against a perpendicular crossing road off the edge's end claiming this edge
    coords = list(seg.coords)
    d0 = float(Point(coords[0]).distance(road_geom))
    d1 = float(Point(coords[-1]).distance(road_geom))
    if abs(d0 - d1) > 0.72 * seg_len + 2.0:
        return None
    return d_mid


def _extract_redline_edges(
    parcel_proj: Polygon | MultiPolygon,
    roads_proj: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract CCW exterior redline vertices `J1..Jn` and road-matched edge records."""
    vertices: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    v_counter = 0

    polys = sorted(_iter_polygons(parcel_proj), key=lambda p: float(p.area), reverse=True)
    for poly_idx, raw_poly in enumerate(polys):
        poly = orient(raw_poly, sign=1.0)
        coords = list(poly.exterior.coords)
        ring_pts = [(float(c[0]), float(c[1])) for c in coords[:-1]]
        if len(ring_pts) < 3:
            continue
        start_v = v_counter
        for x, y in ring_pts:
            v_counter += 1
            vertices.append({
                "label": f"J{v_counter}",
                "x_m": round(x, 3),
                "y_m": round(y, 3),
                "polygon_index": poly_idx,
            })

        n_pts = len(ring_pts)
        for i in range(n_pts):
            p0 = ring_pts[i]
            p1 = ring_pts[(i + 1) % n_pts]
            ex, ey = p1[0] - p0[0], p1[1] - p0[1]
            seg_len = math.hypot(ex, ey)
            if seg_len < 0.05:
                continue
            seg = LineString([p0, p1])
            tx, ty = ex / seg_len, ey / seg_len
            out_nx, out_ny = ty, -tx
            in_nx, in_ny = -ty, tx

            best_road_idx: int | None = None
            best_dist: float | None = None
            for r_idx, rd in enumerate(roads_proj):
                w_m = rd.get("width_m") or 0.0
                max_d = max(w_m * 0.5 + 15.0, 32.0)
                d = _edge_faces_road(
                    seg, (out_nx, out_ny), rd["geometry"], max_d, parcel_proj=parcel_proj
                )
                if d is not None and (best_dist is None or d < best_dist - 1e-6):
                    best_dist = d
                    best_road_idx = r_idx

            matched_road = roads_proj[best_road_idx] if best_road_idx is not None else None
            v_from = f"J{start_v + i + 1}"
            v_to = f"J{start_v + ((i + 1) % n_pts) + 1}"
            edges.append({
                "edge_index": len(edges),
                "from_vertex": v_from,
                "to_vertex": v_to,
                "p0": p0,
                "p1": p1,
                "seg": seg,
                "length_m": round(seg_len, 3),
                "tangent": (tx, ty),
                "out_normal": (out_nx, out_ny),
                "in_normal": (in_nx, in_ny),
                "road_index": best_road_idx,
                "road_id": matched_road["road_id"] if matched_road else None,
                "road_name": matched_road["name"] if matched_road else None,
                "road_class": matched_road["road_class"] if matched_road else None,
                "road_distance_m": round(best_dist, 3) if best_dist is not None else None,
            })

    return vertices, edges


def _merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda iv: (iv[0], iv[1]))
    merged: list[list[float]] = [[ordered[0][0], ordered[0][1]]]
    for a, b in ordered[1:]:
        if a <= merged[-1][1] + 1e-6:
            if b > merged[-1][1]:
                merged[-1][1] = b
        else:
            merged.append([a, b])
    return [(x, y) for x, y in merged if y - x > 0.1]


def _normalize_proj_roads(roads_proj: list[Any] | None) -> list[dict[str, Any]]:
    norm: list[dict[str, Any]] = []
    for idx, item in enumerate(roads_proj or []):
        if isinstance(item, BaseGeometry):
            norm.append({
                "road_id": f"road_{idx + 1}",
                "name": f"支路{idx + 1}",
                "road_class": "branch",
                "width_m": None,
                "geometry": item,
            })
        elif isinstance(item, dict) and isinstance(item.get("geometry"), BaseGeometry):
            width_m = _parse_finite_float(
                item.get("width_m"), f"roads_proj[{idx}].width_m", optional=True, exclusive_min=0.0, max_val=200.0
            )
            rc = _normalize_road_class(item.get("road_class"), width_m=width_m)
            clean_name = _sanitize_text(item.get("name"), max_len=64) if item.get("name") is not None else ""
            norm.append({
                "road_id": str(item.get("road_id") or f"road_{idx + 1}"),
                "name": clean_name or f"{ROAD_CLASS_ZH[rc]}{idx + 1}",
                "road_class": rc,
                "width_m": width_m,
                "geometry": item["geometry"],
            })
    return norm


def _extract_intersection_points(geom: BaseGeometry) -> list[Point]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Point):
        return [geom]
    if isinstance(geom, MultiPoint):
        return list(geom.geoms)
    if isinstance(geom, LineString):
        coords = list(geom.coords)
        return [Point(coords[0]), Point(coords[-1])] if len(coords) >= 2 else []
    if hasattr(geom, "geoms"):
        pts: list[Point] = []
        for sub in geom.geoms:
            pts.extend(_extract_intersection_points(sub))
        return pts
    return [geom.centroid]


def compute_access_controls(
    parcel_proj: Polygon | MultiPolygon,
    roads_proj: list[dict[str, Any]] | list[BaseGeometry] | None,
    *,
    intersection_snap_m: float = 5.0,
    min_vehicular_opening_m: float = 7.0,
) -> dict[str, Any]:
    """Compute statutory intersection vehicular no-access segments (`×-×-×`) and recommended
    vehicular & pedestrian entries on projected metric geometries.

    - Detects road-to-road intersections near `parcel_proj` and projects CJJ 37 / GB 50220
      clearances (`arterial: 70m`, `collector: 50m`, `branch: 30m`) onto abutting parcel edges.
    - From remaining eligible road-abutting frontage, prioritizes lower-class roads
      (`branch` > `collector` > `arterial`) and picks the longest eligible segment for
      `recommended_vehicular_entry`, plus a cleanly separated `recommended_pedestrian_entry`.
    """
    roads = _normalize_proj_roads(roads_proj)
    _, edges = _extract_redline_edges(parcel_proj, roads)

    # Effective half-width per road: explicit width_m / 2, else distance to parcel (capped at 25m)
    half_widths: list[float] = []
    for rd in roads:
        if rd["width_m"] is not None:
            half_widths.append(rd["width_m"] * 0.5)
        else:
            half_widths.append(min(25.0, float(parcel_proj.distance(rd["geometry"]))))

    # 1. Detect road-to-road intersections
    intersections: list[dict[str, Any]] = []
    n_roads = len(roads)
    for i in range(n_roads):
        gi = roads[i]["geometry"]
        for j in range(i + 1, n_roads):
            gj = roads[j]["geometry"]
            pts: list[Point] = []
            if gi.intersects(gj):
                pts = _extract_intersection_points(gi.intersection(gj))
            else:
                d_ij = float(gi.distance(gj))
                if d_ij <= intersection_snap_m:
                    pa, pb = nearest_points(gi, gj)
                    pts = [Point((pa.x + pb.x) * 0.5, (pa.y + pb.y) * 0.5)]

            for pt in pts:
                # Ignore intersections far outside parcel's influence envelope
                if float(pt.distance(parcel_proj)) > 160.0:
                    continue
                ci, cj = roads[i]["road_class"], roads[j]["road_class"]
                gov_cls = ci if _INTERSECTION_CLASS_RANK[ci] >= _INTERSECTION_CLASS_RANK[cj] else cj
                intersections.append({
                    "x_m": round(float(pt.x), 3),
                    "y_m": round(float(pt.y), 3),
                    "point": pt,
                    "road_indices": (i, j),
                    "road_ids": [roads[i]["road_id"], roads[j]["road_id"]],
                    "road_names": [roads[i]["name"], roads[j]["name"]],
                    "road_classes": [ci, cj],
                    "governing_class": gov_cls,
                    "clearance_m": INTERSECTION_NO_ACCESS_M[gov_cls],
                })

    # 2. Project intersection clearances onto road-abutting parcel edges
    no_access_segments: list[dict[str, Any]] = []
    eligible_segments: list[dict[str, Any]] = []
    road_edges = [e for e in edges if e["road_index"] is not None]

    for edge in road_edges:
        r_idx = int(edge["road_index"])
        r_cls = str(edge["road_class"])
        c_m = INTERSECTION_NO_ACCESS_M[r_cls]
        r_half_w = half_widths[r_idx]
        x0, y0 = edge["p0"]
        tx, ty = edge["tangent"]
        seg_len = float(edge["seg"].length)

        blocked_raw: list[tuple[float, float]] = []
        for inter in intersections:
            i_a, i_b = inter["road_indices"]
            if r_idx not in (i_a, i_b):
                continue
            other_idx = i_b if r_idx == i_a else i_a
            other_hw = half_widths[other_idx]
            ix, iy = float(inter["point"].x), float(inter["point"].y)
            s_raw = (ix - x0) * tx + (iy - y0) * ty
            d_perp = abs((ix - x0) * (-ty) + (iy - y0) * tx)
            if d_perp > max(r_half_w + 35.0, 50.0):
                continue

            if 0.0 <= s_raw <= seg_len:
                a = max(0.0, s_raw - other_hw - c_m)
                b = min(seg_len, s_raw + other_hw + c_m)
                if b - a > 0.1:
                    blocked_raw.append((a, b))
            elif s_raw > seg_len:
                dist_past = max(0.0, (s_raw - seg_len) - other_hw)
                if dist_past < c_m:
                    a = max(0.0, seg_len - (c_m - dist_past))
                    if seg_len - a > 0.1:
                        blocked_raw.append((a, seg_len))
            else:
                dist_past = max(0.0, (-s_raw) - other_hw)
                if dist_past < c_m:
                    b = min(seg_len, c_m - dist_past)
                    if b > 0.1:
                        blocked_raw.append((0.0, b))

        blocked_merged = _merge_intervals(blocked_raw)
        for a, b in blocked_merged:
            sub = substring(edge["seg"], a, b)
            if isinstance(sub, LineString) and float(sub.length) > 0.1:
                no_access_segments.append({
                    "edge_index": edge["edge_index"],
                    "road_id": edge["road_id"],
                    "road_name": edge["road_name"],
                    "road_class": r_cls,
                    "clearance_m": c_m,
                    "start_m": round(a, 3),
                    "end_m": round(b, 3),
                    "length_m": round(float(sub.length), 3),
                    "inward_normal": list(edge["in_normal"]),
                    "outward_normal": list(edge["out_normal"]),
                    "geometry": sub,
                })

        # Compute complement eligible intervals on [0, seg_len]
        cursor = 0.0
        free_intervals: list[tuple[float, float]] = []
        for a, b in blocked_merged:
            if a - cursor > 0.1:
                free_intervals.append((cursor, a))
            cursor = max(cursor, b)
        if seg_len - cursor > 0.1:
            free_intervals.append((cursor, seg_len))

        for a, b in free_intervals:
            sub = substring(edge["seg"], a, b)
            if isinstance(sub, LineString) and float(sub.length) > 0.1:
                eligible_segments.append({
                    "edge_index": edge["edge_index"],
                    "road_id": edge["road_id"],
                    "road_name": edge["road_name"],
                    "road_class": r_cls,
                    "start_m": round(a, 3),
                    "end_m": round(b, 3),
                    "length_m": round(float(sub.length), 3),
                    "inward_normal": list(edge["in_normal"]),
                    "outward_normal": list(edge["out_normal"]),
                    "geometry": sub,
                })

    # 3. Pick recommended vehicular entry (prefer lower road class, then longest eligible segment)
    warnings: list[str] = []
    veh_candidates = [s for s in eligible_segments if s["length_m"] >= min_vehicular_opening_m]
    if not veh_candidates:
        veh_candidates = [s for s in eligible_segments if s["length_m"] >= 4.0]

    recommended_vehicular_entry: dict[str, Any] | None = None
    if not road_edges:
        warnings.append("NO_ABUTTING_ROADS_FOR_ACCESS_CONTROL")
    elif not veh_candidates:
        warnings.append("NO_ELIGIBLE_VEHICULAR_ENTRY")
    else:
        veh_candidates.sort(
            key=lambda s: (_VEHICULAR_CLASS_PRIORITY[s["road_class"]], -s["length_m"], s["edge_index"])
        )
        best_v = veh_candidates[0]
        mid_v = best_v["geometry"].interpolate(0.5, normalized=True)
        in_nx, in_ny = best_v["inward_normal"]
        out_nx, out_ny = best_v["outward_normal"]
        recommended_vehicular_entry = {
            "entry_kind": "vehicular",
            "edge_index": best_v["edge_index"],
            "road_id": best_v["road_id"],
            "road_name": best_v["road_name"],
            "road_class": best_v["road_class"],
            "eligible_length_m": best_v["length_m"],
            "x_m": round(float(mid_v.x), 3),
            "y_m": round(float(mid_v.y), 3),
            "inward_normal": [round(in_nx, 6), round(in_ny, 6)],
            "outward_normal": [round(out_nx, 6), round(out_ny, 6)],
        }

    # 4. Pick recommended pedestrian entry (prefer separate main/collector frontage or offset cleanly)
    recommended_pedestrian_entry: dict[str, Any] | None = None
    if road_edges:
        veh_edge_idx = recommended_vehicular_entry["edge_index"] if recommended_vehicular_entry else None
        other_edges = [e for e in road_edges if e["edge_index"] != veh_edge_idx]
        if other_edges:
            other_edges.sort(
                key=lambda e: (_PEDESTRIAN_CLASS_PRIORITY[str(e["road_class"])], -e["length_m"], e["edge_index"])
            )
            ped_edge = other_edges[0]
            mid_p = ped_edge["seg"].interpolate(0.5, normalized=True)
        else:
            ped_edge = road_edges[0]
            seg_len = float(ped_edge["seg"].length)
            if recommended_vehicular_entry is not None and seg_len >= 20.0:
                vx, vy = recommended_vehicular_entry["x_m"], recommended_vehicular_entry["y_m"]
                p_a = ped_edge["seg"].interpolate(0.25, normalized=True)
                p_b = ped_edge["seg"].interpolate(0.75, normalized=True)
                da = math.hypot(p_a.x - vx, p_a.y - vy)
                db = math.hypot(p_b.x - vx, p_b.y - vy)
                mid_p = p_a if da >= db else p_b
            else:
                mid_p = ped_edge["seg"].interpolate(0.5, normalized=True)

        in_nx, in_ny = ped_edge["in_normal"]
        out_nx, out_ny = ped_edge["out_normal"]
        recommended_pedestrian_entry = {
            "entry_kind": "pedestrian",
            "edge_index": ped_edge["edge_index"],
            "road_id": ped_edge["road_id"],
            "road_name": ped_edge["road_name"],
            "road_class": ped_edge["road_class"],
            "x_m": round(float(mid_p.x), 3),
            "y_m": round(float(mid_p.y), 3),
            "inward_normal": [round(in_nx, 6), round(in_ny, 6)],
            "outward_normal": [round(out_nx, 6), round(out_ny, 6)],
        }

    return {
        "intersections": intersections,
        "no_vehicular_access": no_access_segments,
        "eligible_access": eligible_segments,
        "recommended_vehicular_entry": recommended_vehicular_entry,
        "recommended_pedestrian_entry": recommended_pedestrian_entry,
        "warnings": warnings,
    }


def _canonicalize_road_setbacks_map(raw_map: Any) -> dict[str, float]:
    """Canonicalize road setback keys via `ROAD_CLASS_ALIASES` (conservative `max()` on collisions)."""
    if not isinstance(raw_map, dict):
        return {}
    out: dict[str, float] = {}
    for rk, rv in raw_map.items():
        if rv is None or rv == "":
            continue
        fv = _parse_finite_float(rv, f"road_setbacks_m.{rk}", optional=True, min_val=0.0, max_val=100.0)
        if fv is None:
            continue
        rk_str = str(rk).strip()
        rk_low = rk_str.lower()
        mapped = ROAD_CLASS_ALIASES.get(rk_low, ROAD_CLASS_ALIASES.get(rk_str, rk_low))
        if mapped == "lot_line":
            mapped = "lot"
        prev = out.get(mapped)
        out[mapped] = fv if prev is None else max(prev, fv)
    return out


def _canonicalize_facilities_map(raw_map: Any) -> dict[str, float]:
    if not isinstance(raw_map, dict):
        return {}
    out: dict[str, float] = {}
    for fk, rv in raw_map.items():
        if rv is None or rv == "":
            continue
        fv = _parse_finite_float(rv, f"required_facilities_m2.{fk}", optional=True, min_val=0.0, max_val=1_000_000.0)
        if fv is None:
            continue
        ck = str(fk).strip().lower()[:40]
        if not ck:
            continue
        prev = out.get(ck)
        out[ck] = fv if prev is None else max(prev, fv)
    return out


def _compute_piecewise_setback_envelope(
    parcel_proj: Polygon | MultiPolygon,
    edges: list[dict[str, Any]],
    effective_conditions: dict[str, Any],
) -> tuple[Polygon | MultiPolygon | None, list[dict[str, Any]], str]:
    """Derive inward building control line (`建筑控制线`) via exact metric piecewise edge setbacks,
    including lot-line setback clearance around any interior polygon holes (`poly.interiors`).
    """
    raw_rs = effective_conditions.get("road_setbacks_m")
    if raw_rs is None and isinstance(effective_conditions.get("road_setback_m"), dict):
        raw_rs = effective_conditions.get("road_setback_m")
    norm_rs = _canonicalize_road_setbacks_map(raw_rs)

    scalar_road_sb = None
    if not isinstance(effective_conditions.get("road_setback_m"), dict):
        scalar_road_sb = _parse_finite_float(
            effective_conditions.get("road_setback_m"), "road_setback_m", optional=True, min_val=0.0, max_val=100.0
        )

    min_sb = _parse_finite_float(
        effective_conditions.get("min_setback_m"), "min_setback_m", optional=True, min_val=0.0, max_val=100.0
    )

    used_default_reference = False
    edge_setbacks: list[dict[str, Any]] = []
    cut_bands: list[BaseGeometry] = []

    for edge in edges:
        r_cls = edge["road_class"]
        if r_cls is not None:
            if r_cls in norm_rs:
                sb = max(norm_rs[r_cls], min_sb if min_sb is not None else 0.0)
                basis = "statutory_road_class"
            elif scalar_road_sb is not None:
                sb = max(scalar_road_sb, min_sb if min_sb is not None else 0.0)
                basis = "statutory_road_setback"
            elif min_sb is not None:
                if min_sb == 0.0:
                    sb = 0.0
                    basis = "statutory_zero_setback"
                else:
                    default_cls_sb = DEFAULT_ROAD_CLASS_SETBACK_M[r_cls]
                    if default_cls_sb > min_sb + 1e-9:
                        sb = default_cls_sb
                        basis = "statutory_min_and_road_class"
                        used_default_reference = True
                    else:
                        sb = min_sb
                        basis = "statutory_min_setback"
            else:
                sb = DEFAULT_ROAD_CLASS_SETBACK_M[r_cls]
                basis = "default_code_reference"
                used_default_reference = True
        else:
            if "lot" in norm_rs:
                sb = max(norm_rs["lot"], min_sb if min_sb is not None else 0.0)
                basis = "statutory_lot_setback"
            elif min_sb is not None:
                sb = min_sb
                basis = "statutory_min_setback"
            else:
                sb = DEFAULT_LOT_SETBACK_M
                basis = "default_code_reference"
                used_default_reference = True

        edge_setbacks.append({
            "edge_index": edge["edge_index"],
            "from_vertex": edge["from_vertex"],
            "to_vertex": edge["to_vertex"],
            "road_class": r_cls,
            "road_name": edge["road_name"],
            "setback_m": round(float(sb), 3),
            "basis": basis,
        })
        if sb > 1e-6:
            cut_bands.append(edge["seg"].buffer(float(sb), quad_segs=16))

    # Apply lot-line / min_setback_m clearance around interior polygon holes (`poly.interiors`)
    if "lot" in norm_rs:
        hole_sb = max(norm_rs["lot"], min_sb if min_sb is not None else 0.0)
    elif min_sb is not None:
        hole_sb = min_sb
    else:
        hole_sb = DEFAULT_LOT_SETBACK_M

    for poly in _iter_polygons(parcel_proj):
        for hole in poly.interiors:
            if min_sb is None and "lot" not in norm_rs:
                used_default_reference = True
            hcoords = list(hole.coords)
            if hole_sb > 1e-6 and len(hcoords) >= 2:
                cut_bands.append(LineString(hcoords).buffer(float(hole_sb), quad_segs=16))

    if not cut_bands:
        return parcel_proj, edge_setbacks, "statutory_zero_setback"

    cut_union = unary_union(cut_bands)
    raw_env = parcel_proj.difference(cut_union)
    if not raw_env.is_valid:
        raw_env = make_valid(raw_env)
    envelope = _extract_polygonal(raw_env, min_area=1.0)
    basis_summary = "default_code_reference" if used_default_reference else "statutory_piecewise"
    return envelope, edge_setbacks, basis_summary


# ---------------------------------------------------------------------------
# 3. Regulatory Conditions Resolution & Two-Tier Control Tables (C3 & C4)
# ---------------------------------------------------------------------------


def _resolve_regulatory_conditions(
    *,
    project_dir: Path | str | None,
    project_id: str | None,
    caller_conditions: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve effective conditions strictly read-only, giving L6-A locked ledger verbatim precedence
    with exact per-field & per-facility-key provenance and canonicalized `road_setbacks_m` aliases.
    """
    caller_copy = dict(caller_conditions) if isinstance(caller_conditions, dict) else {}
    raw_caller_rs = caller_copy.get("road_setbacks_m")
    if raw_caller_rs is None and isinstance(caller_copy.get("road_setback_m"), dict):
        raw_caller_rs = caller_copy.get("road_setback_m")
    canon_caller_rs = _canonicalize_road_setbacks_map(raw_caller_rs)
    if canon_caller_rs:
        caller_copy["road_setbacks_m"] = dict(canon_caller_rs)

    canon_caller_fac = _canonicalize_facilities_map(caller_copy.get("required_facilities_m2"))
    if canon_caller_fac:
        caller_copy["required_facilities_m2"] = dict(canon_caller_fac)

    effective, meta = resolve_effective_planning_conditions(project_dir, project_id, caller_copy)
    locked_fields: set[str] = set()
    locked_facility_keys: set[str] = set()
    locked_road_setback_keys: set[str] = set()
    clamped = set(meta.get("clamped_fields") or [])

    if meta.get("locked_active"):
        # Read verbatim L6-A locked fields (strictly read-only) so per-field provenance is exact
        locked_only, _ = resolve_effective_planning_conditions(project_dir, project_id, None)
        for key, lval in locked_only.items():
            if lval is None:
                continue
            if key == "road_setbacks_m":
                locked_rs = _canonicalize_road_setbacks_map(lval)
                if not locked_rs:
                    continue
                merged_rs = dict(canon_caller_rs)
                for ck, lv in locked_rs.items():
                    locked_road_setback_keys.add(ck)
                    if ck in canon_caller_rs and abs(canon_caller_rs[ck] - lv) > 1e-9:
                        clamped.add("road_setbacks_m")
                    merged_rs[ck] = lv
                effective["road_setbacks_m"] = merged_rs
                locked_fields.add("road_setbacks_m")
            elif key == "required_facilities_m2":
                locked_fac = _canonicalize_facilities_map(lval)
                if not locked_fac:
                    continue
                merged_fac = dict(canon_caller_fac)
                for fk, lv in locked_fac.items():
                    locked_facility_keys.add(fk)
                    if fk in canon_caller_fac and abs(canon_caller_fac[fk] - lv) > 1e-9:
                        clamped.add("required_facilities_m2")
                    merged_fac[fk] = lv
                effective["required_facilities_m2"] = merged_fac
                locked_fields.add("required_facilities_m2")
            else:
                locked_fields.add(key)
                cval = caller_copy.get(key)
                if cval is not None:
                    if isinstance(lval, (int, float, Decimal)) and not isinstance(lval, bool):
                        c_num = _parse_finite_float(cval, key, optional=True)
                        if c_num is None or abs(c_num - float(lval)) > 1e-9:
                            clamped.add(key)
                    elif key == "landuse_code" and isinstance(cval, str):
                        if cval.strip().upper() != str(lval).strip().upper():
                            clamped.add(key)
                    elif cval != lval:
                        clamped.add(key)
                effective[key] = lval
    elif canon_caller_rs:
        effective["road_setbacks_m"] = dict(canon_caller_rs)

    enriched_meta = {
        **meta,
        "clamped_fields": sorted(clamped),
        "locked_fields": sorted(locked_fields),
        "locked_facility_keys": sorted(locked_facility_keys),
        "locked_road_setback_keys": sorted(locked_road_setback_keys),
    }
    return effective, enriched_meta


def _fmt_num_bound(val: Any, *, prefix: str = "", unit: str = "", digits: int = 2) -> str:
    if val is None:
        return MISSING_REGULATORY_LABEL
    fv = float(val)
    return f"{prefix}{fv:.{digits}f}{unit}"


def _build_indicator_tables(
    *,
    effective_conditions: dict[str, Any],
    locked_meta: dict[str, Any],
    site_area_m2: float,
    land_use_code: str | None,
    land_use_name: str | None,
    access_controls: dict[str, Any],
    solver_receipts: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    locked_fields = set(locked_meta.get("locked_fields") or [])
    locked_facility_keys = set(locked_meta.get("locked_facility_keys") or [])

    def _field_prov(cond_key: str, val: Any) -> tuple[str, bool]:
        if val is None:
            return "missing", False
        if cond_key in locked_fields:
            return "locked_ledger", True
        return "caller_unverified", False

    # Land use: locked ledger wins over parameter `land_use_code`
    eff_lu_raw = effective_conditions.get("landuse_code") or effective_conditions.get("land_use_code")
    if not eff_lu_raw and isinstance(land_use_code, str) and land_use_code.strip():
        eff_lu_raw = land_use_code
    eff_lu_code = _sanitize_text(eff_lu_raw, max_len=16).upper() or None

    raw_lu_name = land_use_name if land_use_name is not None else effective_conditions.get("land_use_name")
    lu_name_clean = _sanitize_text(raw_lu_name, max_len=48) or None

    if eff_lu_code and lu_name_clean:
        lu_display = f"{eff_lu_code} {lu_name_clean}"
    elif eff_lu_code:
        lu_display = str(eff_lu_code)
    elif lu_name_clean:
        lu_display = lu_name_clean
    else:
        lu_display = MISSING_REGULATORY_LABEL

    # I8: Enforce physical bounds aligned with conditions_ledger.PLANNING_CONDITION_BOUNDS
    max_far = _parse_finite_float(
        effective_conditions.get("max_far"),
        "max_far",
        optional=True,
        exclusive_min=0.0,
        max_val=PLANNING_CONDITION_BOUNDS["max_far"][1],
    )
    min_far = _parse_finite_float(
        effective_conditions.get("min_far"),
        "min_far",
        optional=True,
        exclusive_min=0.0,
        max_val=PLANNING_CONDITION_BOUNDS["min_far"][1],
    )
    if min_far is not None and max_far is not None and min_far > max_far + 1e-9:
        raise ValueError(f"规划条件 min_far ({min_far}) 不得大于 max_far ({max_far})。")
    max_density = _parse_finite_float(
        effective_conditions.get("max_density_pct"),
        "max_density_pct",
        optional=True,
        min_val=0.0,
        max_val=100.0,
    )
    max_height = _parse_finite_float(
        effective_conditions.get("max_height_m"),
        "max_height_m",
        optional=True,
        exclusive_min=0.0,
        max_val=PLANNING_CONDITION_BOUNDS["max_height_m"][1],
    )
    min_green = _parse_finite_float(
        effective_conditions.get("min_green_ratio_pct"),
        "min_green_ratio_pct",
        optional=True,
        min_val=0.0,
        max_val=100.0,
    )
    min_setback = _parse_finite_float(
        effective_conditions.get("min_setback_m"),
        "min_setback_m",
        optional=True,
        min_val=0.0,
        max_val=PLANNING_CONDITION_BOUNDS["min_setback_m"][1],
    )
    parking_rate = _parse_finite_float(
        effective_conditions.get("parking_per_100m2"),
        "parking_per_100m2",
        optional=True,
        min_val=0.0,
        max_val=PLANNING_CONDITION_BOUNDS["parking_per_100m2"][1],
    )

    req_fac = effective_conditions.get("required_facilities_m2")
    fac_parts: list[str] = []
    active_fac_map: dict[str, float] = {}
    facility_field_sources: dict[str, str] = {}
    if isinstance(req_fac, dict):
        for fk, fv_raw in req_fac.items():
            fv = _parse_finite_float(fv_raw, f"required_facilities_m2.{fk}", optional=True, min_val=0.0)
            if fv is not None and fv > 0.0:
                ck = str(fk).strip().lower()
                active_fac_map[ck] = fv
                facility_field_sources[ck] = "locked_ledger" if ck in locked_facility_keys else "caller_unverified"
                spec = FACILITY_ICON_CODES.get(ck)
                lbl = spec[1] if spec else _sanitize_text(fk, max_len=24)
                unit = spec[2] if spec else "m²"
                fac_parts.append(f"{lbl}≥{fv:,.0f}{unit}")
    fac_display = "；".join(fac_parts) if fac_parts else MISSING_REGULATORY_LABEL
    fac_value = active_fac_map if active_fac_map else None
    if not active_fac_map:
        fac_source, fac_verified = "missing", False
    elif all(v == "locked_ledger" for v in facility_field_sources.values()):
        fac_source, fac_verified = "locked_ledger", True
    elif any(v == "locked_ledger" for v in facility_field_sources.values()):
        fac_source, fac_verified = "mixed_locked_and_caller_unverified", False
    else:
        fac_source, fac_verified = "caller_unverified", False

    def _row(
        key: str,
        label: str,
        value: Any,
        unit: str,
        display: str,
        tier: str,
        source: str,
        verified: bool,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rec = {
            "key": key,
            "label": label,
            "value": value,
            "unit": unit,
            "display": display,
            "tier": tier,
            "source": source,
            "verified": verified,
        }
        if extra:
            rec.update(extra)
        return rec

    lu_src, lu_ver = (
        ("locked_ledger", True)
        if "landuse_code" in locked_fields and eff_lu_code
        else (("caller_unverified", False) if (eff_lu_code or lu_name_clean) else ("missing", False))
    )
    mf_src, mf_ver = _field_prov("max_far", max_far)
    md_src, md_ver = _field_prov("max_density_pct", max_density)
    mh_src, mh_ver = _field_prov("max_height_m", max_height)
    mg_src, mg_ver = _field_prov("min_green_ratio_pct", min_green)
    ms_src, ms_ver = _field_prov("min_setback_m", min_setback)

    mandatory: list[dict[str, Any]] = [
        _row("land_use", "用地性质", eff_lu_code, "", lu_display, "mandatory", lu_src, lu_ver),
        _row(
            "site_area_m2",
            "用地面积",
            round(site_area_m2, 2),
            "m²",
            f"{site_area_m2:,.2f} m² ({site_area_m2 / 10000.0:.4f} ha)",
            "mandatory",
            "cgcs2000_projected_geometry",
            True,
        ),
        _row("max_far", "容积率上限", max_far, "", _fmt_num_bound(max_far, prefix="≤ ", digits=2), "mandatory", mf_src, mf_ver),
        _row(
            "max_density_pct",
            "建筑密度上限",
            max_density,
            "%",
            _fmt_num_bound(max_density, prefix="≤ ", unit="%", digits=1),
            "mandatory",
            md_src,
            md_ver,
        ),
        _row(
            "max_height_m",
            "建筑限高",
            max_height,
            "m",
            _fmt_num_bound(max_height, prefix="≤ ", unit=" m", digits=1),
            "mandatory",
            mh_src,
            mh_ver,
        ),
        _row(
            "min_green_ratio_pct",
            "绿地率下限",
            min_green,
            "%",
            _fmt_num_bound(min_green, prefix="≥ ", unit="%", digits=1),
            "mandatory",
            mg_src,
            mg_ver,
        ),
        _row(
            "min_setback_m",
            "最小退线",
            min_setback,
            "m",
            _fmt_num_bound(min_setback, prefix="≥ " if (min_setback or 0.0) > 0.0 else "", unit=" m", digits=1),
            "mandatory",
            ms_src,
            ms_ver,
        ),
        _row(
            "required_facilities_m2",
            "配建公服设施",
            fac_value,
            "m²",
            fac_display,
            "mandatory",
            fac_source,
            fac_verified,
            extra={"field_sources": facility_field_sources},
        ),
    ]

    # Guidance indicators
    veh = access_controls.get("recommended_vehicular_entry")
    ped = access_controls.get("recommended_pedestrian_entry")
    veh_val = veh["road_name"] if isinstance(veh, dict) else None
    veh_disp = (
        f"{veh['road_name']}（{ROAD_CLASS_ZH.get(veh['road_class'], veh['road_class'])}）"
        if isinstance(veh, dict)
        else MISSING_REGULATORY_LABEL
    )
    ped_val = ped["road_name"] if isinstance(ped, dict) else None
    ped_disp = (
        f"{ped['road_name']}（{ROAD_CLASS_ZH.get(ped['road_class'], ped['road_class'])}）"
        if isinstance(ped, dict)
        else MISSING_REGULATORY_LABEL
    )

    receipts = solver_receipts if isinstance(solver_receipts, dict) else {}
    ug_parts: list[str] = []
    ug_verified_parts = 0
    ug_total_parts = 0
    if parking_rate is not None:
        ug_parts.append(f"车位≥{parking_rate:.2f}个/100m²")
        ug_total_parts += 1
        if "parking_per_100m2" in locked_fields:
            ug_verified_parts += 1
    park_spaces = _parse_finite_float(
        effective_conditions.get("parking_spaces", effective_conditions.get("public_parking")),
        "parking_spaces",
        optional=True,
        min_val=0.0,
    )
    if park_spaces is not None and park_spaces > 0.0:
        ug_parts.append(f"公共停车≥{park_spaces:,.0f}位")
        ug_total_parts += 1
    ug_rcpt = receipts.get("underground")
    if isinstance(ug_rcpt, dict):
        lv_raw = ug_rcpt.get("required_levels")
        if isinstance(lv_raw, int) and not isinstance(lv_raw, bool) and lv_raw > 0:
            ug_parts.append(f"建议地下{lv_raw}层")
            ug_total_parts += 1
            ug_verified_parts += 1
    ug_val = "；".join(ug_parts) if ug_parts else None
    ug_disp = ug_val if ug_val else MISSING_REGULATORY_LABEL
    ug_verified = ug_total_parts > 0 and ug_verified_parts == ug_total_parts
    ug_src = "missing" if not ug_val else ("conditions_and_receipts" if ug_verified else "caller_unverified")

    sky_parts: list[str] = []
    sky_verified_parts = 0
    sky_total_parts = 0
    heritage = _sanitize_text(effective_conditions.get("protected_heritage_notes"), max_len=60)
    if heritage:
        sky_parts.append(heritage)
        sky_total_parts += 1
        if "protected_heritage_notes" in locked_fields:
            sky_verified_parts += 1
    sun_rcpt = receipts.get("sunlight")
    if isinstance(sun_rcpt, dict):
        hrs_raw = sun_rcpt.get("min_effective_sunlight_hours", sun_rcpt.get("min_sunshine_hours"))
        if isinstance(hrs_raw, (int, float, Decimal)) and not isinstance(hrs_raw, bool) and math.isfinite(float(hrs_raw)):
            sky_parts.append(f"日照实测≥{float(hrs_raw):.2f}h")
            sky_total_parts += 1
            sky_verified_parts += 1
    sky_rcpt = receipts.get("skyline")
    if isinstance(sky_rcpt, dict) and sky_rcpt.get("summary"):
        clean_sky = _sanitize_text(sky_rcpt["summary"], max_len=50)
        if clean_sky:
            sky_parts.append(clean_sky)
            sky_total_parts += 1
            sky_verified_parts += 1
    sky_val = "；".join(sky_parts) if sky_parts else None
    sky_disp = sky_val if sky_val else MISSING_REGULATORY_LABEL
    sky_verified = sky_total_parts > 0 and sky_verified_parts == sky_total_parts
    sky_src = "missing" if not sky_val else ("conditions_and_receipts" if sky_verified else "caller_unverified")

    minf_src, minf_ver = _field_prov("min_far", min_far)

    guidance: list[dict[str, Any]] = [
        _row("min_far", "容积率下限", min_far, "", _fmt_num_bound(min_far, prefix="≥ ", digits=2), "guidance", minf_src, minf_ver),
        _row(
            "recommended_vehicular_road",
            "推荐机动车开口道路",
            veh_val,
            "",
            veh_disp,
            "guidance",
            "access_control_solver" if veh_val else "missing",
            bool(veh_val),
        ),
        _row(
            "recommended_pedestrian_road",
            "推荐人行主入口道路",
            ped_val,
            "",
            ped_disp,
            "guidance",
            "access_control_solver" if ped_val else "missing",
            bool(ped_val),
        ),
        _row(
            "underground_parking_guidance",
            "地下空间/停车配建指引",
            ug_val,
            "",
            ug_disp,
            "guidance",
            ug_src,
            ug_verified,
        ),
        _row(
            "skyline_sunlight_guidance",
            "建筑风貌/天际线/日照指引",
            sky_val,
            "",
            sky_disp,
            "guidance",
            sky_src,
            sky_verified,
        ),
    ]

    return mandatory, guidance


# ---------------------------------------------------------------------------
# 4. Floating Public Facility Icons (`虚位控制符号`)
# ---------------------------------------------------------------------------


def _place_floating_facility_icons(
    effective_conditions: dict[str, Any],
    setback_geom: Polygon | MultiPolygon | None,
    parcel_proj: Polygon | MultiPolygon,
    plane: Any,
) -> list[dict[str, Any]]:
    """Deterministically place non-overlapping circular facility badges inside the setback envelope."""
    items: list[tuple[str, str, str, float, str]] = []
    seen_codes: set[str] = set()

    req_fac = effective_conditions.get("required_facilities_m2")
    if isinstance(req_fac, dict):
        for fk in sorted(req_fac.keys()):
            fv = _parse_finite_float(req_fac.get(fk), f"required_facilities_m2.{fk}", optional=True, min_val=0.0)
            if fv is None or fv <= 0.0:
                continue
            spec = FACILITY_ICON_CODES.get(str(fk).strip().lower())
            if spec and spec[0] not in seen_codes:
                seen_codes.add(spec[0])
                items.append((str(fk).strip().lower(), spec[0], spec[1], fv, spec[2]))

    for extra_key in ("parking_spaces", "public_parking", "pocket_park_m2", "public_green_m2"):
        fv = _parse_finite_float(effective_conditions.get(extra_key), extra_key, optional=True, min_val=0.0)
        if fv is None or fv <= 0.0:
            continue
        spec = FACILITY_ICON_CODES[extra_key]
        if spec[0] not in seen_codes:
            seen_codes.add(spec[0])
            items.append((extra_key, spec[0], spec[1], fv, spec[2]))

    if not items:
        return []

    host = setback_geom if setback_geom is not None and not setback_geom.is_empty else parcel_proj
    minx, miny, maxx, maxy = host.bounds
    width_m = max(1e-3, maxx - minx)
    height_m = max(1e-3, maxy - miny)
    area_m2 = max(1.0, float(host.area))
    anchor = host.representative_point()

    # I7: Adaptive radius shrinking with strict inside-host & pairwise separation (>= 2.05 * rad)
    base_rad = max(
        0.5,
        min(
            8.0,
            min(width_m, height_m) * 0.14,
            math.sqrt(area_m2 / max(len(items) * 7.5, 1.0)),
        ),
    )
    scale_factors = (1.0, 0.82, 0.66, 0.52, 0.40, 0.30, 0.22, 0.15, 0.10, 0.06)

    def _pack_in_region(region: BaseGeometry, rad: float, sep: float) -> list[tuple[float, float]] | None:
        r_minx, r_miny, r_maxx, r_maxy = region.bounds
        rw = max(1e-6, r_maxx - r_minx)
        rh = max(1e-6, r_maxy - r_miny)
        step = max(rad * 0.9, max(rw, rh) / 28.0, 0.15)
        nx = max(3, min(32, int(math.ceil(rw / step)) + 1))
        ny = max(3, min(32, int(math.ceil(rh / step)) + 1))

        rep = region.representative_point()
        raw_cands: list[tuple[float, float]] = [(float(rep.x), float(rep.y))]
        for ix in range(nx):
            fx = (ix + 0.5) / nx
            cx = r_minx + fx * rw
            for iy in range(ny):
                fy = (iy + 0.5) / ny
                cy = r_miny + fy * rh
                raw_cands.append((cx, cy))

        # Deterministic sort closest to anchor so badges cluster near the parcel center
        valid_cands = [pt for pt in raw_cands if region.covers(Point(pt[0], pt[1]))]
        valid_cands.sort(key=lambda p: (math.hypot(p[0] - float(anchor.x), p[1] - float(anchor.y)), p[0], p[1]))

        picked: list[tuple[float, float]] = []
        for cx, cy in valid_cands:
            if all(math.hypot(cx - px, cy - py) >= sep for px, py in picked):
                picked.append((cx, cy))
                if len(picked) == len(items):
                    return picked
        return None

    chosen_radius = max(0.15, base_rad)
    placed_pts: list[tuple[float, float]] | None = None

    # Pass 1: Prefer inner shrunk region `host.buffer(-rad)` so entire badge circle fits inside `host`
    for sf in scale_factors:
        rad = max(0.15, base_rad * sf)
        inner = _extract_polygonal(host.buffer(-rad))
        if inner is None:
            continue
        pts = _pack_in_region(inner, rad, rad * 2.35)
        if pts is None:
            pts = _pack_in_region(inner, rad, rad * 2.15)
        if pts is not None:
            chosen_radius = rad
            placed_pts = pts
            break

    # Pass 2: Fallback to badge centers strictly covered by `host` (`host.covers(pt)`)
    if placed_pts is None:
        for sf in scale_factors:
            rad = max(0.15, base_rad * sf)
            pts = _pack_in_region(host, rad, rad * 2.10)
            if pts is not None:
                chosen_radius = rad
                placed_pts = pts
                break

    # Pass 3: Degenerate micro-host fallback along longest interior chord through representative_point
    if placed_pts is None:
        chosen_radius = max(0.15, min(width_m, height_m) / max(len(items) * 2.5, 4.0))
        placed_pts = []
        for idx_item in range(len(items)):
            offset = (idx_item - (len(items) - 1) * 0.5) * (chosen_radius * 2.15)
            cand = (
                (float(anchor.x), float(anchor.y) + offset)
                if height_m >= width_m
                else (float(anchor.x) + offset, float(anchor.y))
            )
            placed_pts.append(cand)

    placed_records: list[dict[str, Any]] = []
    for (fk, code, label, req_val, unit), (cx, cy) in zip(items, placed_pts):
        wgs_pt = safe_geojson_output(plane, Point(cx, cy))
        placed_records.append({
            "key": fk,
            "code": code,
            "label": label,
            "required_value": round(req_val, 2),
            "unit": unit,
            "x_m": round(cx, 3),
            "y_m": round(cy, 3),
            "radius_m": round(chosen_radius, 3),
            "wgs84_point": wgs_pt,
        })
    return placed_records


# ---------------------------------------------------------------------------
# 5. Deterministic Scale Selection & Renderers (SVG + 300 DPI PNG + R2010 DXF)
# ---------------------------------------------------------------------------


def _select_scale_denominator(span_x: float, span_y: float, explicit: int | None) -> int:
    if explicit is not None:
        if isinstance(explicit, bool) or not isinstance(explicit, int) or explicit <= 0:
            raise ValueError(f"INVALID_SCALE_DENOMINATOR: 比例尺分母必须为正整数: {explicit!r}")
        return explicit
    # A3 landscape map viewport ~0.235m x 0.215m with 35% surrounding context margin
    req = max((max(span_x, 10.0) * 1.35) / 0.235, (max(span_y, 10.0) * 1.35) / 0.215)
    for s in SCALE_LADDER:
        if s >= req:
            return s
    return SCALE_LADDER[-1]


def _nice_scale_bar_m(span_x: float) -> float:
    target = max(10.0, span_x * 0.22)
    exp = 10.0 ** math.floor(math.log10(target))
    for mult in (1.0, 2.0, 5.0, 10.0):
        if mult * exp >= target * 0.7:
            return mult * exp
    return exp


def _postprocess_svg(raw_svg: bytes, gb_meta: dict[str, Any]) -> bytes:
    """Group Matplotlib `grp_<layer>_*` elements into canonical `<g id="<layer>">` layers,
    inject GB 45438-2025 `<metadata>` XML block, and verify XML well-formedness.
    """
    ET.register_namespace("", _SVG_NS)
    ET.register_namespace("xlink", _XLINK_NS)
    ET.register_namespace("rdf", _RDF_NS)
    ET.register_namespace("dc", _DC_NS)
    ET.register_namespace("cc", _CC_NS)
    ET.register_namespace("aigc", GB45438_XMP_NS)

    root = ET.fromstring(raw_svg)
    parent_map: dict[ET.Element, ET.Element] = {
        child: parent for parent in root.iter() for child in parent
    }

    # Find default fallback container (`axes_1` or `figure_1` or `root`)
    fallback_container = root
    for el in root.iter():
        if el.attrib.get("id") == "axes_1":
            fallback_container = el
            break

    for layer in SVG_LAYER_GIDS:
        prefix = f"grp_{layer}_"
        matched = [el for el in root.iter() if (el.attrib.get("id") or "").startswith(prefix)]
        if not matched:
            empty_g = ET.Element(f"{{{_SVG_NS}}}g", {"id": layer})
            fallback_container.append(empty_g)
            continue

        # Attach group at the parent of the first matched element (preserves exact z-order)
        first = matched[0]
        parent = parent_map.get(first, fallback_container)
        insert_idx = list(parent).index(first)
        wrapper = ET.Element(f"{{{_SVG_NS}}}g", {"id": layer})
        parent.insert(insert_idx, wrapper)
        for el in matched:
            el_parent = parent_map.get(el)
            if el_parent is not None:
                el_parent.remove(el)
            wrapper.append(el)
            parent_map[el] = wrapper

    # Inject GB 45438-2025 <metadata> block directly under <svg>
    aigc = gb_meta.get("AIGC") or {}
    aigc_json = json.dumps(aigc, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    meta_el = ET.Element(f"{{{_SVG_NS}}}metadata", {"id": "gb45438_metadata"})
    rdf_el = ET.SubElement(meta_el, f"{{{_RDF_NS}}}RDF")
    desc_attrs = {
        f"{{{_RDF_NS}}}about": "",
        f"{{{GB45438_XMP_NS}}}Standard": str(gb_meta.get("standard") or GB45438_STANDARD),
        f"{{{GB45438_XMP_NS}}}Label": str(aigc.get("Label", "1")),
        f"{{{GB45438_XMP_NS}}}ContentProducer": str(aigc.get("ContentProducer", "UltimateDESIGN-Harness")),
        f"{{{GB45438_XMP_NS}}}ProduceID": str(aigc.get("ProduceID", "")),
        f"{{{GB45438_XMP_NS}}}ReservedCode1": str(aigc.get("ReservedCode1", "")),
        f"{{{GB45438_XMP_NS}}}ContentPropagator": str(aigc.get("ContentPropagator", "UltimateDESIGN-Desktop")),
        f"{{{GB45438_XMP_NS}}}PropagateID": str(aigc.get("PropagateID", "")),
        f"{{{GB45438_XMP_NS}}}ReservedCode2": str(aigc.get("ReservedCode2", "")),
    }
    desc_el = ET.SubElement(rdf_el, f"{{{_RDF_NS}}}Description", desc_attrs)
    aigc_el = ET.SubElement(desc_el, f"{{{GB45438_XMP_NS}}}AIGC")
    aigc_el.text = aigc_json
    root.insert(0, meta_el)

    final_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    # Strict XML roundtrip verification
    ET.fromstring(final_bytes)
    return final_bytes


def _polygon_to_mpl_path(poly: Polygon) -> MplPath:
    """Build a Matplotlib compound `Path` preserving interior holes (exterior CCW, holes CW)."""
    oriented = orient(poly, sign=1.0)

    def _ring_path(coords_seq: Any) -> MplPath:
        pts = [(float(c[0]), float(c[1])) for c in coords_seq]
        if len(pts) >= 2 and pts[0] != pts[-1]:
            pts.append(pts[0])
        codes = [MplPath.MOVETO] + [MplPath.LINETO] * (len(pts) - 2) + [MplPath.CLOSEPOLY]
        return MplPath(pts, codes)

    ring_paths = [_ring_path(oriented.exterior.coords)]
    for hole in oriented.interiors:
        if len(hole.coords) >= 4:
            ring_paths.append(_ring_path(hole.coords))
    return ring_paths[0] if len(ring_paths) == 1 else MplPath.make_compound_path(*ring_paths)


def _ensure_png_dpi_chunk(png_bytes: bytes, dpi: int = 300) -> bytes:
    """Inject a PNG-spec `pHYs` chunk (pixels/meter for `dpi`) immediately after `IHDR`,
    preserving all existing chunks (including GB 45438 `tEXt`/`iTXt`/`XMP`) bit-for-bit verbatim.
    """
    sig = b"\x89PNG\r\n\x1a\n"
    if not png_bytes.startswith(sig):
        return png_bytes
    ppm = int(round(dpi / 0.0254))
    phys_data = struct.pack(">IIB", ppm, ppm, 1)
    phys_crc = zlib.crc32(b"pHYs" + phys_data) & 0xFFFFFFFF
    phys_chunk = struct.pack(">I", 9) + b"pHYs" + phys_data + struct.pack(">I", phys_crc)

    out = bytearray(sig)
    pos = len(sig)
    total = len(png_bytes)
    inserted = False
    while pos + 12 <= total:
        length = struct.unpack(">I", png_bytes[pos : pos + 4])[0]
        ctype = png_bytes[pos + 4 : pos + 8]
        chunk_end = pos + 12 + length
        if chunk_end > total:
            return png_bytes
        if ctype != b"pHYs":
            out.extend(png_bytes[pos:chunk_end])
        if ctype == b"IHDR" and not inserted:
            out.extend(phys_chunk)
            inserted = True
        pos = chunk_end
    return bytes(out) if inserted else png_bytes


def _render_svg_and_png(
    *,
    parcel_ref: str,
    unit_code: str | None,
    parcel_name: str | None,
    parcel_proj: Polygon | MultiPolygon,
    setback_geom: Polygon | MultiPolygon | None,
    roads_proj: list[dict[str, Any]],
    adjacent_proj: list[dict[str, Any]],
    locks_proj: list[dict[str, Any]],
    vertices: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    access_controls: dict[str, Any],
    floating_facilities: list[dict[str, Any]],
    mandatory_indicators: list[dict[str, Any]],
    guidance_indicators: list[dict[str, Any]],
    scale_denominator: int,
    analysis_crs: str,
    origin: str,
    project_id: str | None,
) -> tuple[bytes, bytes, int, int, dict[str, Any]]:
    """Render true 1:1 metric A3 landscape SVG (layered) and GB 45438-stamped 300 DPI PNG
    using thread-safe OO Matplotlib (`Figure` + `FigureCanvasAgg`/`FigureCanvasSVG`).
    """
    dpi = 300
    fig_w_in, fig_h_in = 11.69, 8.27  # A3/A4 ISO landscape aspect ratio -> 3507 x 2481 px @ 300 DPI

    with (
        _RENDER_LOCK,
        matplotlib.rc_context({
            "font.sans-serif": _CJK_FONTS,
            "axes.unicode_minus": False,
            "text.parse_math": False,
            "svg.fonttype": "none",
        }),
    ):
        fig = Figure(figsize=(fig_w_in, fig_h_in), dpi=dpi, facecolor="#F8FAFC")
        try:
            gs = fig.add_gridspec(
                1, 2, width_ratios=[1.58, 1.0], wspace=0.035, left=0.025, right=0.975, top=0.885, bottom=0.065
            )
            ax = fig.add_subplot(gs[0, 0])
            ax_tbl = fig.add_subplot(gs[0, 1])

            # Header block (sanitized plain text, mathtext disabled)
            safe_pref = _sanitize_text(parcel_ref, max_len=128)
            safe_uc = _sanitize_text(unit_code, max_len=64) if unit_code else ""
            safe_pname = _sanitize_text(parcel_name, max_len=128) if parcel_name else ""
            header_code = f"{safe_uc} / {safe_pref}" if safe_uc and safe_uc != safe_pref else safe_pref
            name_suffix = f" · {safe_pname}" if safe_pname else ""
            fig.text(
                0.025,
                0.96,
                f"控规分地块法定图则卡  |  {header_code}{name_suffix}",
                fontsize=12.5,
                fontweight="bold",
                color="#0F172A",
                va="top",
            )
            fig.text(
                0.025,
                0.918,
                f"比例尺 1:{scale_denominator}  ·  坐标系 {analysis_crs}  ·  真 1:1 米制平面图",
                fontsize=7.2,
                color="#475569",
                va="top",
            )

            # Map viewport bounds
            minx, miny, maxx, maxy = parcel_proj.bounds
            span_x = max(20.0, maxx - minx)
            span_y = max(20.0, maxy - miny)
            pad = max(span_x, span_y) * 0.24

            ax.set_facecolor("#FFFFFF")
            ax.set_aspect("equal", adjustable="box")
            for sp in ax.spines.values():
                sp.set_edgecolor("#CBD5E1")
                sp.set_linewidth(0.9)
            ax.set_xlim(minx - pad, maxx + pad)
            ax.set_ylim(miny - pad, maxy + pad)
            ax.grid(True, linestyle=":", linewidth=0.4, color="#E2E8F0", zorder=0)
            ax.tick_params(axis="both", labelsize=5.5, colors="#64748B")

            # Background context: adjacent parcels & protected locks (hole-preserving compound paths)
            for adj in adjacent_proj:
                for poly in _iter_polygons(adj["geometry"]):
                    ax.add_patch(
                        PathPatch(
                            _polygon_to_mpl_path(poly),
                            facecolor="#F1F5F9",
                            edgecolor="#94A3B8",
                            linewidth=0.7,
                            linestyle="--",
                            zorder=1,
                        )
                    )

            for lck in locks_proj:
                for poly in _iter_polygons(lck["geometry"]):
                    ax.add_patch(
                        PathPatch(
                            _polygon_to_mpl_path(poly),
                            facecolor="#FEF3C7",
                            edgecolor="#D97706",
                            linewidth=0.9,
                            hatch="///",
                            alpha=0.55,
                            zorder=2,
                        )
                    )

            # Abutting roads (ribbon + centerline + label)
            for rd in roads_proj:
                w_m = rd.get("width_m") or (
                    24.0 if rd["road_class"] == "arterial" else (18.0 if rd["road_class"] == "collector" else 12.0)
                )
                for line in _iter_lines(rd["geometry"]):
                    ribbon = line.buffer(w_m * 0.5, cap_style="flat")
                    for rp in _iter_polygons(ribbon):
                        ax.add_patch(
                            PathPatch(
                                _polygon_to_mpl_path(rp),
                                facecolor="#E2E8F0",
                                edgecolor="#CBD5E1",
                                linewidth=0.5,
                                alpha=0.7,
                                zorder=1,
                            )
                        )
                    xs, ys = zip(*line.coords)
                    ax.plot(xs, ys, color="#64748B", linewidth=0.7, linestyle="-.", zorder=2)
                    mid_r = line.interpolate(0.5, normalized=True)
                    if (minx - pad) <= mid_r.x <= (maxx + pad) and (miny - pad) <= mid_r.y <= (maxy + pad):
                        ax.text(
                            mid_r.x,
                            mid_r.y,
                            f"{_sanitize_text(rd['name'], max_len=64)}({ROAD_CLASS_ZH[rd['road_class']]})",
                            fontsize=5.8,
                            color="#334155",
                            ha="center",
                            va="center",
                            bbox={"facecolor": "#FFFFFF", "edgecolor": "none", "alpha": 0.72, "pad": 0.8},
                            zorder=3,
                        )

            # Layer 1: Parcel Redline (`<g id="redline">`) with hole support
            rl_idx = 0
            for poly in _iter_polygons(parcel_proj):
                ax.add_patch(
                    PathPatch(
                        _polygon_to_mpl_path(poly),
                        facecolor="#FFF1F2",
                        edgecolor="#D70015",
                        linewidth=2.0,
                        alpha=0.35,
                        gid=f"grp_redline_{rl_idx}",
                        zorder=4,
                    )
                )
                rl_idx += 1
                xs, ys = zip(*poly.exterior.coords)
                ax.plot(xs, ys, color="#D70015", linewidth=2.1, gid=f"grp_redline_{rl_idx}", zorder=5)
                rl_idx += 1
                for hole in poly.interiors:
                    hxs, hys = zip(*hole.coords)
                    ax.plot(hxs, hys, color="#D70015", linewidth=1.6, gid=f"grp_redline_{rl_idx}", zorder=5)
                    rl_idx += 1

            # Vertex labels J1..Jn and edge lengths
            lbl_off = max(span_x, span_y) * 0.028
            for v in vertices:
                ax.plot(
                    [v["x_m"]],
                    [v["y_m"]],
                    marker="o",
                    markersize=3.2,
                    color="#D70015",
                    gid=f"grp_redline_{rl_idx}",
                    zorder=6,
                )
                rl_idx += 1
                ax.text(
                    v["x_m"] + lbl_off * 0.45,
                    v["y_m"] + lbl_off * 0.45,
                    v["label"],
                    fontsize=5.8,
                    fontweight="bold",
                    color="#991B1B",
                    gid=f"grp_redline_{rl_idx}",
                    zorder=6,
                )
                rl_idx += 1

            for edge in edges:
                mid = edge["seg"].interpolate(0.5, normalized=True)
                out_nx, out_ny = edge["out_normal"]
                ax.text(
                    float(mid.x) + out_nx * lbl_off * 0.9,
                    float(mid.y) + out_ny * lbl_off * 0.9,
                    f"{edge['length_m']:.1f}m",
                    fontsize=5.4,
                    color="#7F1D1D",
                    ha="center",
                    va="center",
                    bbox={"facecolor": "#FFFFFF", "edgecolor": "none", "alpha": 0.72, "pad": 0.6},
                    gid=f"grp_redline_{rl_idx}",
                    zorder=6,
                )
                rl_idx += 1

            # Layer 2: Building Control Line (`<g id="setback">`) with hole support
            sb_idx = 0
            if setback_geom is not None:
                for poly in _iter_polygons(setback_geom):
                    ax.add_patch(
                        PathPatch(
                            _polygon_to_mpl_path(poly),
                            facecolor="#FCE7F3",
                            edgecolor="#BE185D",
                            linewidth=1.4,
                            linestyle="--",
                            alpha=0.45,
                            gid=f"grp_setback_{sb_idx}",
                            zorder=5,
                        )
                    )
                    sb_idx += 1
                    for hole in poly.interiors:
                        hxs, hys = zip(*hole.coords)
                        ax.plot(
                            hxs,
                            hys,
                            color="#BE185D",
                            linewidth=1.3,
                            linestyle="--",
                            gid=f"grp_setback_{sb_idx}",
                            zorder=5,
                        )
                        sb_idx += 1

            # Layer 3: No-Vehicular-Access Bars (`×-×-×`, `<g id="no_access">`)
            na_idx = 0
            bar_offset = max(1.6, min(span_x, span_y) * 0.022)
            cross_half = max(1.0, bar_offset * 0.65)
            for seg_rec in access_controls.get("no_vehicular_access") or []:
                line: LineString = seg_rec["geometry"]
                out_nx, out_ny = seg_rec["outward_normal"]
                off_pts = [(float(x) + out_nx * bar_offset, float(y) + out_ny * bar_offset) for x, y in line.coords]
                xs, ys = zip(*off_pts)
                ax.plot(xs, ys, color="#DC2626", linewidth=1.8, gid=f"grp_no_access_{na_idx}", zorder=7)
                na_idx += 1

                seg_len = float(line.length)
                step = max(5.0, min(10.0, seg_len / 5.0))
                n_ticks = max(2, int(seg_len / step))
                for k in range(n_ticks + 1):
                    pt = line.interpolate(k / n_ticks, normalized=True)
                    cx = float(pt.x) + out_nx * bar_offset
                    cy = float(pt.y) + out_ny * bar_offset
                    ax.plot(
                        [cx - cross_half, cx + cross_half],
                        [cy - cross_half, cy + cross_half],
                        color="#DC2626",
                        linewidth=1.1,
                        gid=f"grp_no_access_{na_idx}",
                        zorder=7,
                    )
                    na_idx += 1
                    ax.plot(
                        [cx - cross_half, cx + cross_half],
                        [cy + cross_half, cy - cross_half],
                        color="#DC2626",
                        linewidth=1.1,
                        gid=f"grp_no_access_{na_idx}",
                        zorder=7,
                    )
                    na_idx += 1

            # Layer 4: Recommended Entry Arrows (`<g id="access_arrows">`) — explicit FancyArrowPatch + text
            ar_idx = 0
            arrow_len = max(8.0, min(span_x, span_y) * 0.11)
            for entry_key, color, label_txt, is_solid in (
                ("recommended_vehicular_entry", "#0F172A", "推荐车行入口", True),
                ("recommended_pedestrian_entry", "#0071E3", "推荐人行入口", False),
            ):
                ent = access_controls.get(entry_key)
                if not isinstance(ent, dict):
                    continue
                ex, ey = float(ent["x_m"]), float(ent["y_m"])
                in_nx, in_ny = float(ent["inward_normal"][0]), float(ent["inward_normal"][1])
                out_nx, out_ny = float(ent["outward_normal"][0]), float(ent["outward_normal"][1])
                start_x, start_y = ex + out_nx * arrow_len, ey + out_ny * arrow_len
                end_x, end_y = ex + in_nx * (arrow_len * 0.55), ey + in_ny * (arrow_len * 0.55)
                arrow_patch = FancyArrowPatch(
                    (start_x, start_y),
                    (end_x, end_y),
                    arrowstyle="-|>" if is_solid else "->",
                    color=color,
                    linewidth=2.0 if is_solid else 1.7,
                    mutation_scale=13,
                    gid=f"grp_access_arrows_{ar_idx}",
                    zorder=8,
                )
                ax.add_patch(arrow_patch)
                ar_idx += 1
                ax.text(
                    start_x + out_nx * (arrow_len * 0.28),
                    start_y + out_ny * (arrow_len * 0.28),
                    label_txt,
                    fontsize=5.8,
                    fontweight="bold",
                    color=color,
                    ha="center",
                    va="center",
                    bbox={"facecolor": "#FFFFFF", "edgecolor": color, "linewidth": 0.6, "alpha": 0.9, "pad": 1.0},
                    gid=f"grp_access_arrows_{ar_idx}",
                    zorder=8,
                )
                ar_idx += 1

            # Layer 5: Floating Public Facility Icons (`<g id="facility_icons">`)
            fi_idx = 0
            for ic in floating_facilities:
                cx, cy, rad = float(ic["x_m"]), float(ic["y_m"]), float(ic["radius_m"])
                ax.add_patch(
                    Circle(
                        (cx, cy),
                        radius=rad,
                        facecolor="#FFFFFF",
                        edgecolor="#0F766E",
                        linewidth=1.5,
                        gid=f"grp_facility_icons_{fi_idx}",
                        zorder=9,
                    )
                )
                fi_idx += 1
                ax.text(
                    cx,
                    cy,
                    _sanitize_text(ic["code"], max_len=4),
                    fontsize=7.2,
                    fontweight="bold",
                    color="#0F766E",
                    ha="center",
                    va="center",
                    gid=f"grp_facility_icons_{fi_idx}",
                    zorder=10,
                )
                fi_idx += 1

            # North arrow (top-right inside map)
            ax.annotate(
                "N",
                xy=(0.95, 0.955),
                xytext=(0.95, 0.865),
                xycoords="axes fraction",
                textcoords="axes fraction",
                ha="center",
                va="center",
                fontsize=8.0,
                fontweight="bold",
                color="#0F172A",
                arrowprops={"arrowstyle": "-|>", "color": "#0F172A", "lw": 1.3},
                zorder=11,
            )

            # Metric graphic scale bar + 1:N label (bottom-left inside map)
            bar_m = _nice_scale_bar_m(span_x)
            xl0, xl1 = ax.get_xlim()
            yl0, yl1 = ax.get_ylim()
            bx0 = xl0 + (xl1 - xl0) * 0.04
            by0 = yl0 + (yl1 - yl0) * 0.055
            th = (yl1 - yl0) * 0.012
            ax.plot([bx0, bx0 + bar_m], [by0, by0], color="#0F172A", linewidth=2.0, zorder=11)
            ax.plot([bx0, bx0], [by0 - th, by0 + th], color="#0F172A", linewidth=1.2, zorder=11)
            ax.plot([bx0 + bar_m, bx0 + bar_m], [by0 - th, by0 + th], color="#0F172A", linewidth=1.2, zorder=11)
            ax.text(
                bx0 + bar_m * 0.5,
                by0 + (yl1 - yl0) * 0.022,
                f"{int(bar_m)} m  (1:{scale_denominator})",
                ha="center",
                va="bottom",
                fontsize=6.2,
                fontweight="bold",
                color="#0F172A",
                bbox={"facecolor": "#FFFFFF", "edgecolor": "none", "alpha": 0.82, "pad": 1.0},
                zorder=11,
            )

            # Layer 6: Right-Hand Statutory Indicator Table (`<g id="control_table">`)
            ax_tbl.set_facecolor("#FFFFFF")
            for sp in ax_tbl.spines.values():
                sp.set_edgecolor("#CBD5E1")
                sp.set_linewidth(0.9)
            ax_tbl.set_xlim(0.0, 1.0)
            ax_tbl.set_ylim(0.0, 1.0)
            ax_tbl.set_xticks([])
            ax_tbl.set_yticks([])

            ct_idx = 0

            def _tbl_text(x: float, y: float, s: str, **kwargs: Any) -> None:
                nonlocal ct_idx
                ax_tbl.text(x, y, _sanitize_text(s), gid=f"grp_control_table_{ct_idx}", **kwargs)
                ct_idx += 1

            def _tbl_rect(x: float, y: float, w: float, h: float, **kwargs: Any) -> None:
                nonlocal ct_idx
                ax_tbl.add_patch(Rectangle((x, y), w, h, gid=f"grp_control_table_{ct_idx}", **kwargs))
                ct_idx += 1

            # Mandatory Indicators Header
            y_cur = 0.965
            _tbl_rect(0.03, y_cur - 0.042, 0.94, 0.042, facecolor="#0F172A", edgecolor="none")
            _tbl_text(
                0.055,
                y_cur - 0.021,
                "一、强制性指标（Mandatory Statutory Controls）",
                fontsize=7.2,
                fontweight="bold",
                color="#FFFFFF",
                va="center",
            )
            y_cur -= 0.044

            row_h = 0.049
            for r_i, row in enumerate(mandatory_indicators):
                bg = "#F8FAFC" if r_i % 2 == 0 else "#FFFFFF"
                _tbl_rect(0.03, y_cur - row_h, 0.94, row_h, facecolor=bg, edgecolor="#E2E8F0", linewidth=0.5)
                _tbl_text(0.055, y_cur - row_h * 0.5, row["label"], fontsize=6.4, color="#334155", va="center")
                is_missing = row["display"] == MISSING_REGULATORY_LABEL
                val_color = "#B45309" if is_missing else "#0F172A"
                _tbl_text(
                    0.945,
                    y_cur - row_h * 0.5,
                    _sanitize_text(row["display"], max_len=34),
                    fontsize=6.3,
                    fontweight="bold",
                    color=val_color,
                    ha="right",
                    va="center",
                )
                y_cur -= row_h

            # Guidance Indicators Header
            y_cur -= 0.022
            _tbl_rect(0.03, y_cur - 0.042, 0.94, 0.042, facecolor="#1E3A8A", edgecolor="none")
            _tbl_text(
                0.055,
                y_cur - 0.021,
                "二、引导性指标（Guidance Controls）",
                fontsize=7.2,
                fontweight="bold",
                color="#FFFFFF",
                va="center",
            )
            y_cur -= 0.044

            for r_i, row in enumerate(guidance_indicators):
                bg = "#F8FAFC" if r_i % 2 == 0 else "#FFFFFF"
                _tbl_rect(0.03, y_cur - row_h, 0.94, row_h, facecolor=bg, edgecolor="#E2E8F0", linewidth=0.5)
                _tbl_text(0.055, y_cur - row_h * 0.5, row["label"], fontsize=6.3, color="#334155", va="center")
                is_missing = row["display"] == MISSING_REGULATORY_LABEL
                val_color = "#B45309" if is_missing else "#1E293B"
                _tbl_text(
                    0.945,
                    y_cur - row_h * 0.5,
                    _sanitize_text(row["display"], max_len=30),
                    fontsize=6.1,
                    fontweight="bold",
                    color=val_color,
                    ha="right",
                    va="center",
                )
                y_cur -= row_h

            # Compact Cartographic Legend inside right panel
            y_cur -= 0.025
            _tbl_text(0.05, y_cur, "图例（Legend）", fontsize=6.8, fontweight="bold", color="#0F172A", va="top")
            y_cur -= 0.036
            legend_items = [
                ("#D70015", "#FFF1F2", "规划用地红线 (J1..Jn)"),
                ("#BE185D", "#FCE7F3", "建筑控制线 (分道路退界)"),
                ("#DC2626", "#FEE2E2", "机动车禁止开口段 (×-×-×)"),
                ("#0F172A", "#E2E8F0", "推荐车行 / 人行出入口"),
                ("#0F766E", "#FFFFFF", "虚位公服控制符号 (幼/老/社/卫/P/绿)"),
            ]
            for edge_c, face_c, leg_lbl in legend_items:
                if y_cur < 0.03:
                    break
                ax_tbl.add_patch(
                    FancyBboxPatch(
                        (0.05, y_cur - 0.018),
                        0.065,
                        0.022,
                        boxstyle="round,pad=0.002",
                        facecolor=face_c,
                        edgecolor=edge_c,
                        linewidth=1.0,
                        gid=f"grp_control_table_{ct_idx}",
                    )
                )
                ct_idx += 1
                _tbl_text(0.14, y_cur - 0.007, leg_lbl, fontsize=5.8, color="#475569", va="center")
                y_cur -= 0.034

            # Compliance footer
            short_mark = GB45438_HUMAN_SHORT if origin == "human" else GB45438_EXPLICIT_SHORT
            fig.text(
                0.025,
                0.02,
                f"UltimateDESIGN 法定图则卡编译器 ({CONTROL_UNIT_SHEET_REV})  ·  {short_mark}  ·  仅供规划方案编制与审查参考",
                fontsize=6.0,
                color="#64748B",
                va="bottom",
            )

            png_buf = BytesIO()
            FigureCanvasAgg(fig).print_figure(png_buf, format="png", dpi=dpi, facecolor=fig.get_facecolor())
            svg_buf = BytesIO()
            FigureCanvasSVG(fig).print_figure(svg_buf, format="svg", facecolor=fig.get_facecolor())
        finally:
            fig.clear()

    raw_png = png_buf.getvalue()
    gb_meta = build_gb45438_metadata(
        origin=origin,
        content_type="image",
        content_bytes=raw_png,
        project_id=project_id,
    )
    png_stamped = _ensure_png_dpi_chunk(stamp_png_gb45438(raw_png, gb_meta), dpi=dpi)
    svg_final = _postprocess_svg(svg_buf.getvalue(), gb_meta)
    width_px = int(round(fig_w_in * dpi))
    height_px = int(round(fig_h_in * dpi))
    return svg_final, png_stamped, width_px, height_px, gb_meta


def _add_dxf_layer(doc: Any, name: str, spec: dict[str, Any]) -> None:
    if name in doc.layers:
        lyr = doc.layers.get(name)
    else:
        lyr = doc.layers.new(name=name)
    lyr.color = int(spec.get("aci", 7))
    if "rgb" in spec:
        lyr.rgb = tuple(int(c) for c in spec["rgb"])
    lt = str(spec.get("linetype", "Continuous"))
    if lt in doc.linetypes:
        lyr.dxf.linetype = lt


def _sanitize_dxf_text(val: Any) -> str:
    return _sanitize_text(val)


def _build_metric_dxf(
    *,
    parcel_ref: str,
    unit_code: str | None,
    parcel_proj: Polygon | MultiPolygon,
    setback_geom: Polygon | MultiPolygon | None,
    vertices: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    access_controls: dict[str, Any],
    floating_facilities: list[dict[str, Any]],
    mandatory_indicators: list[dict[str, Any]],
    guidance_indicators: list[dict[str, Any]],
    scale_denominator: int,
    analysis_crs: str,
    gb_meta: dict[str, Any],
) -> tuple[bytes, dict[str, Any]]:
    """Build metric AutoCAD R2010 (`AC1024`, `$INSUNITS=6`) DXF containing all 6 layers
    and verify readability via `ezdxf.read()`.
    """
    ezdxf = _load_ezdxf()
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 6  # Meters
    doc.header["$MEASUREMENT"] = 1  # Metric
    doc.header.custom_vars.append("GB45438_STANDARD", str(gb_meta.get("standard") or GB45438_STANDARD))
    doc.header.custom_vars.append("GB45438_ORIGIN", str(gb_meta.get("origin") or "ai"))
    doc.header.custom_vars.append(
        "GB45438_AIGC",
        json.dumps(gb_meta.get("AIGC") or {}, ensure_ascii=True, sort_keys=True, separators=(",", ":")),
    )
    doc.header.custom_vars.append("ANALYSIS_CRS", analysis_crs)
    doc.header.custom_vars.append("SCALE_DENOMINATOR", f"1:{scale_denominator}")

    for lyr_name, spec in CONTROL_SHEET_DXF_LAYERS.items():
        _add_dxf_layer(doc, lyr_name, spec)

    msp = doc.modelspace()
    minx, miny, maxx, maxy = parcel_proj.bounds
    span = max(20.0, max(maxx - minx, maxy - miny))
    txt_h = max(1.2, min(4.0, span * 0.022))

    # 1. 01_REDLINE: parcel boundary LWPOLYLINE + vertex labels + edge lengths
    for poly in _iter_polygons(parcel_proj):
        pts = [(round(float(x), 3), round(float(y), 3)) for x, y in list(poly.exterior.coords)[:-1]]
        if len(pts) >= 3:
            msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "01_REDLINE"})
        for hole in poly.interiors:
            hpts = [(round(float(x), 3), round(float(y), 3)) for x, y in list(hole.coords)[:-1]]
            if len(hpts) >= 3:
                msp.add_lwpolyline(hpts, close=True, dxfattribs={"layer": "01_REDLINE"})

    for v in vertices:
        msp.add_text(
            _sanitize_dxf_text(v["label"]),
            dxfattribs={"layer": "01_REDLINE", "height": txt_h * 0.85},
        ).set_placement((round(v["x_m"] + txt_h * 0.3, 3), round(v["y_m"] + txt_h * 0.3, 3)))

    for edge in edges:
        mid = edge["seg"].interpolate(0.5, normalized=True)
        out_nx, out_ny = edge["out_normal"]
        msp.add_text(
            f"{edge['length_m']:.1f}m",
            dxfattribs={"layer": "01_REDLINE", "height": txt_h * 0.75},
        ).set_placement((round(float(mid.x) + out_nx * txt_h, 3), round(float(mid.y) + out_ny * txt_h, 3)))

    # 2. 02_BUILDING_CONTROL_LINE: setback exterior + interior hole LWPOLYLINEs (or collapsed note)
    if setback_geom is not None:
        for poly in _iter_polygons(setback_geom):
            pts = [(round(float(x), 3), round(float(y), 3)) for x, y in list(poly.exterior.coords)[:-1]]
            if len(pts) >= 3:
                msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "02_BUILDING_CONTROL_LINE"})
            for hole in poly.interiors:
                hpts = [(round(float(x), 3), round(float(y), 3)) for x, y in list(hole.coords)[:-1]]
                if len(hpts) >= 3:
                    msp.add_lwpolyline(hpts, close=True, dxfattribs={"layer": "02_BUILDING_CONTROL_LINE"})
    else:
        c = parcel_proj.representative_point()
        msp.add_text(
            "SETBACK_COLLAPSED_ENVELOPE",
            dxfattribs={"layer": "02_BUILDING_CONTROL_LINE", "height": txt_h * 0.75},
        ).set_placement((round(float(c.x), 3), round(float(c.y), 3)))

    # 3. 03_NO_ACCESS_BAR: offset bar + `×` ticks
    bar_offset = max(1.6, span * 0.02)
    cross_half = max(1.0, bar_offset * 0.6)
    for seg_rec in access_controls.get("no_vehicular_access") or []:
        line: LineString = seg_rec["geometry"]
        out_nx, out_ny = seg_rec["outward_normal"]
        off_pts = [(round(float(x) + out_nx * bar_offset, 3), round(float(y) + out_ny * bar_offset, 3)) for x, y in line.coords]
        if len(off_pts) >= 2:
            msp.add_lwpolyline(off_pts, close=False, dxfattribs={"layer": "03_NO_ACCESS_BAR"})
        seg_len = float(line.length)
        n_ticks = max(2, int(seg_len / max(5.0, min(10.0, seg_len / 5.0))))
        for k in range(n_ticks + 1):
            pt = line.interpolate(k / n_ticks, normalized=True)
            cx = float(pt.x) + out_nx * bar_offset
            cy = float(pt.y) + out_ny * bar_offset
            msp.add_line(
                (round(cx - cross_half, 3), round(cy - cross_half, 3)),
                (round(cx + cross_half, 3), round(cy + cross_half, 3)),
                dxfattribs={"layer": "03_NO_ACCESS_BAR"},
            )
            msp.add_line(
                (round(cx - cross_half, 3), round(cy + cross_half, 3)),
                (round(cx + cross_half, 3), round(cy - cross_half, 3)),
                dxfattribs={"layer": "03_NO_ACCESS_BAR"},
            )

    # 4. 04_ACCESS_ARROWS: shaft + arrowhead triangle + text label
    arrow_len = max(8.0, span * 0.1)
    head_len = arrow_len * 0.28
    head_w = arrow_len * 0.14
    for entry_key, lbl in (
        ("recommended_vehicular_entry", "车行入口"),
        ("recommended_pedestrian_entry", "人行入口"),
    ):
        ent = access_controls.get(entry_key)
        if not isinstance(ent, dict):
            continue
        ex, ey = float(ent["x_m"]), float(ent["y_m"])
        in_nx, in_ny = float(ent["inward_normal"][0]), float(ent["inward_normal"][1])
        out_nx, out_ny = float(ent["outward_normal"][0]), float(ent["outward_normal"][1])
        perp_x, perp_y = -in_ny, in_nx
        sx, sy = ex + out_nx * arrow_len, ey + out_ny * arrow_len
        tx_pt, ty_pt = ex + in_nx * (arrow_len * 0.55), ey + in_ny * (arrow_len * 0.55)
        bx, by = tx_pt - in_nx * head_len, ty_pt - in_ny * head_len
        msp.add_line((round(sx, 3), round(sy, 3)), (round(tx_pt, 3), round(ty_pt, 3)), dxfattribs={"layer": "04_ACCESS_ARROWS"})
        msp.add_lwpolyline(
            [
                (round(tx_pt, 3), round(ty_pt, 3)),
                (round(bx + perp_x * head_w, 3), round(by + perp_y * head_w, 3)),
                (round(bx - perp_x * head_w, 3), round(by - perp_y * head_w, 3)),
            ],
            close=True,
            dxfattribs={"layer": "04_ACCESS_ARROWS"},
        )
        msp.add_text(
            lbl,
            dxfattribs={"layer": "04_ACCESS_ARROWS", "height": txt_h * 0.85},
        ).set_placement((round(sx, 3), round(sy, 3)))

    # 5. 05_FACILITY_ICONS: circle badge + centered code text
    for ic in floating_facilities:
        cx, cy, rad = round(float(ic["x_m"]), 3), round(float(ic["y_m"]), 3), round(float(ic["radius_m"]), 3)
        msp.add_circle((cx, cy), radius=rad, dxfattribs={"layer": "05_FACILITY_ICONS"})
        msp.add_text(
            _sanitize_dxf_text(ic["code"]),
            dxfattribs={"layer": "05_FACILITY_ICONS", "height": max(1.0, rad * 0.9)},
        ).set_placement((round(cx - rad * 0.35, 3), round(cy - rad * 0.4, 3)))

    # 6. 06_CONTROL_TABLE: bordered right-hand table + all mandatory/guidance rows + compliance notice
    tbl_x0 = maxx + span * 0.25
    tbl_w = max(75.0, span * 0.72)
    row_h = max(4.2, txt_h * 2.1)
    all_rows = (
        [("【强制性指标】", f"{unit_code or parcel_ref} · 1:{scale_denominator}")]
        + [(r["label"], r["display"]) for r in mandatory_indicators]
        + [("【引导性指标】", analysis_crs)]
        + [(r["label"], r["display"]) for r in guidance_indicators]
        + [("【合规标识】", str(gb_meta.get("explicit_short_label") or GB45438_EXPLICIT_SHORT))]
    )
    tbl_h = row_h * len(all_rows)
    tbl_y_top = maxy + span * 0.05
    tbl_y_bot = tbl_y_top - tbl_h

    msp.add_lwpolyline(
        [
            (round(tbl_x0, 3), round(tbl_y_bot, 3)),
            (round(tbl_x0 + tbl_w, 3), round(tbl_y_bot, 3)),
            (round(tbl_x0 + tbl_w, 3), round(tbl_y_top, 3)),
            (round(tbl_x0, 3), round(tbl_y_top, 3)),
        ],
        close=True,
        dxfattribs={"layer": "06_CONTROL_TABLE"},
    )
    for idx_r, (k_txt, v_txt) in enumerate(all_rows):
        y_line = tbl_y_top - (idx_r + 1) * row_h
        if idx_r < len(all_rows) - 1:
            msp.add_line(
                (round(tbl_x0, 3), round(y_line, 3)),
                (round(tbl_x0 + tbl_w, 3), round(y_line, 3)),
                dxfattribs={"layer": "06_CONTROL_TABLE"},
            )
        y_txt = y_line + row_h * 0.3
        msp.add_text(
            _sanitize_dxf_text(f"{k_txt}: {v_txt}")[:96],
            dxfattribs={"layer": "06_CONTROL_TABLE", "height": txt_h * 0.78},
        ).set_placement((round(tbl_x0 + row_h * 0.4, 3), round(y_txt, 3)))

    stream = StringIO()
    doc.write(stream)
    dxf_text = stream.getvalue()
    dxf_bytes = dxf_text.encode("utf-8")

    # Mandatory ezdxf.read() roundtrip verification
    doc_back = ezdxf.read(StringIO(dxf_text))
    back_layers = {str(lyr.dxf.name) for lyr in doc_back.layers}
    missing_layers = sorted(set(DXF_LAYER_NAMES) - back_layers)
    ent_counts: dict[str, int] = {}
    for ent in doc_back.modelspace():
        t = str(ent.dxftype())
        ent_counts[t] = ent_counts.get(t, 0) + 1
    roundtrip = {
        "verified": True,
        "passed": len(missing_layers) == 0
        and doc_back.dxfversion == "AC1024"
        and int(doc_back.header.get("$INSUNITS", 0)) == 6
        and sum(ent_counts.values()) > 0,
        "dxf_version": str(doc_back.dxfversion),
        "insunits": int(doc_back.header.get("$INSUNITS", 0)),
        "layer_count": len(DXF_LAYER_NAMES),
        "missing_layers": missing_layers,
        "entity_counts": ent_counts,
        "total_entities": sum(ent_counts.values()),
    }
    if not roundtrip["passed"]:
        raise RuntimeError(f"CONTROL_UNIT_SHEET_DXF_ROUNDTRIP_FAILED: {roundtrip}")
    return dxf_bytes, roundtrip


# ---------------------------------------------------------------------------
# 6. Safe Artifact Export Helpers
# ---------------------------------------------------------------------------


def _resolve_safe_export_paths(project_dir: Path | str, sheet_id: str) -> tuple[Path, dict[str, Path]]:
    """Validate project_dir, export subdirectories, and target files BEFORE calling `mkdir`."""
    clean_sid = _validate_sheet_id(sheet_id)
    folder = Path(project_dir)
    if ".." in folder.parts or not folder.is_absolute():
        raise StoreError("UNSAFE_EXPORT_DIR", 400)
    if any(p.is_symlink() or p.is_junction() for p in (folder, *folder.parents)):
        raise StoreError("UNSAFE_EXPORT_DIR", 400)
    resolved_folder = folder.resolve()
    if resolved_folder != folder:
        raise StoreError("UNSAFE_EXPORT_DIR", 400)
    if resolved_folder.exists() and not resolved_folder.is_dir():
        raise StoreError("UNSAFE_EXPORT_DIR", 400)

    export_parent = resolved_folder / "harness_exports"
    export_dir = export_parent / "cartography"
    for cand in (export_parent, export_dir):
        if cand.is_symlink() or cand.is_junction():
            raise StoreError("UNSAFE_EXPORT_DIR", 400)
        if cand.exists() and not cand.is_dir():
            raise StoreError("UNSAFE_EXPORT_DIR", 400)

    targets: dict[str, Path] = {}
    for ext in ("svg", "png", "dxf"):
        candidate = export_dir / f"{clean_sid}.{ext}"
        checked = _checked_file(candidate)
        if checked.resolve().parent != export_dir.resolve():
            raise StoreError("UNSAFE_EXPORT_FILENAME", 400)
        targets[ext] = checked
    return export_dir, targets


# ---------------------------------------------------------------------------
# 7. Public Compiler Entrypoints
# ---------------------------------------------------------------------------


def compile_control_unit_sheet_bundle(
    *,
    parcel_ref: str,
    parcel_geometry: dict[str, Any],
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None,
    adjacent_parcels: list[dict[str, Any]] | dict[str, Any] | None = None,
    protected_locks: list[dict[str, Any]] | dict[str, Any] | None = None,
    conditions: dict[str, Any] | None = None,
    project_dir: Path | str | None = None,
    project_id: str | None = None,
    solver_receipts: dict[str, Any] | None = None,
    unit_code: str | None = None,
    parcel_name: str | None = None,
    land_use_code: str | None = None,
    land_use_name: str | None = None,
    scale_denominator: int | None = None,
    origin: str = "ai",
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
    write_artifacts: bool = True,
    sheet_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Compile a Statutory Control Unit Sheet returning `(json_safe_result, {"svg", "png", "dxf"})`."""
    if not isinstance(parcel_ref, str):
        raise ValueError("INVALID_PARCEL_REF: parcel_ref 必须为非空字符串。")
    clean_parcel_ref = _sanitize_text(parcel_ref, max_len=128)
    if not clean_parcel_ref:
        raise ValueError("INVALID_PARCEL_REF: parcel_ref 必须为非空字符串。")
    clean_unit_code = _sanitize_text(unit_code, max_len=64) or None if unit_code is not None else None
    clean_parcel_name = _sanitize_text(parcel_name, max_len=128) or None if parcel_name is not None else None

    if not isinstance(origin, str) or origin not in ALLOWED_ORIGINS:
        raise ValueError(f"INVALID_ORIGIN: origin 必须属于 {sorted(ALLOWED_ORIGINS)}: {origin!r}")
    if conditions is not None and not isinstance(conditions, dict):
        raise ValueError("INVALID_CONDITIONS: conditions 必须为字典或空。")

    norm_crs = _normalize_analysis_crs(analysis_crs)
    clean_sid = (
        _validate_sheet_id(sheet_id)
        if sheet_id is not None
        else f"cus_{uuid4().hex[:12]}"
    )

    # B1: Validate export paths & filenames UP FRONT before any geometry/render work
    if write_artifacts and project_dir is not None:
        _resolve_safe_export_paths(project_dir, clean_sid)

    # 1. Strict geometry parsing & coordinate validation
    parcel_raw, was_repaired = _parse_parcel_polygon(parcel_geometry, crs=crs)
    roads_raw = _parse_road_records(abutting_roads, crs=crs)
    adj_raw = _parse_context_polygons(adjacent_parcels, "adjacent_parcels", crs=crs)
    locks_raw = _parse_context_polygons(protected_locks, "protected_locks", crs=crs)

    warnings: list[str] = []
    if was_repaired:
        warnings.append("PARCEL_GEOMETRY_REPAIRED")

    # 2. Project all layers onto ONE local metric CRS plane (CGCS2000 / UTM)
    geom_pool: list[BaseGeometry] = (
        [parcel_raw]
        + [r["geometry"] for r in roads_raw]
        + [a["geometry"] for a in adj_raw]
        + [lk["geometry"] for lk in locks_raw]
    )
    plane = build_analysis_plane(geom_pool, crs=crs, analysis_crs=norm_crs)
    crs_str = plane.dst.to_string()

    parcel_proj_raw = plane.project(parcel_raw)
    if not parcel_proj_raw.is_valid:
        parcel_proj_raw = make_valid(parcel_proj_raw)
    parcel_proj = _extract_polygonal(parcel_proj_raw)
    if parcel_proj is None or float(parcel_proj.area) <= 0.0:
        raise ValueError("INVALID_PROJECTED_PARCEL: 投影后宗地面积无效。")

    roads_proj = [{**r, "geometry": plane.project(r["geometry"])} for r in roads_raw]
    adj_proj = [{**a, "geometry": plane.project(a["geometry"])} for a in adj_raw]
    locks_proj = [{**lk, "geometry": plane.project(lk["geometry"])} for lk in locks_raw]

    # 3. Resolve single grounded regulatory truth (read-only on L6-A locked ledger)
    effective_conditions, locked_meta = _resolve_regulatory_conditions(
        project_dir=project_dir,
        project_id=project_id,
        caller_conditions=conditions,
    )

    # 4. Redline vertices/edges, piecewise setback envelope & access controls
    vertices, edges = _extract_redline_edges(parcel_proj, roads_proj)
    setback_geom, edge_setbacks, setback_basis = _compute_piecewise_setback_envelope(
        parcel_proj, edges, effective_conditions
    )

    status = "ok"
    reason_code = "OK"
    if setback_geom is None:
        warnings.append("SETBACK_COLLAPSED_ENVELOPE")
        status = "blocked"
        reason_code = "SETBACK_COLLAPSED_ENVELOPE"

    access_controls = compute_access_controls(parcel_proj, roads_proj)
    warnings.extend(access_controls.get("warnings") or [])

    # 5. Floating public facility icons (`虚位控制符号`)
    floating_facilities = _place_floating_facility_icons(
        effective_conditions, setback_geom, parcel_proj, plane
    )

    # 6. Mandatory & Guidance control tables
    site_area_m2 = round(float(parcel_proj.area), 2)
    setback_area_m2 = round(float(setback_geom.area), 2) if setback_geom is not None else 0.0
    mandatory_indicators, guidance_indicators = _build_indicator_tables(
        effective_conditions=effective_conditions,
        locked_meta=locked_meta,
        site_area_m2=site_area_m2,
        land_use_code=land_use_code,
        land_use_name=land_use_name,
        access_controls=access_controls,
        solver_receipts=solver_receipts,
    )

    # 7. Deterministic scale selection & deliverables rendering (SVG + 300 DPI PNG + R2010 DXF)
    minx, miny, maxx, maxy = parcel_proj.bounds
    resolved_scale = _select_scale_denominator(maxx - minx, maxy - miny, scale_denominator)

    svg_bytes, png_bytes, width_px, height_px, gb_meta = _render_svg_and_png(
        parcel_ref=clean_parcel_ref,
        unit_code=clean_unit_code,
        parcel_name=clean_parcel_name,
        parcel_proj=parcel_proj,
        setback_geom=setback_geom,
        roads_proj=roads_proj,
        adjacent_proj=adj_proj,
        locks_proj=locks_proj,
        vertices=vertices,
        edges=edges,
        access_controls=access_controls,
        floating_facilities=floating_facilities,
        mandatory_indicators=mandatory_indicators,
        guidance_indicators=guidance_indicators,
        scale_denominator=resolved_scale,
        analysis_crs=crs_str,
        origin=origin,
        project_id=project_id,
    )

    dxf_bytes, dxf_roundtrip = _build_metric_dxf(
        parcel_ref=clean_parcel_ref,
        unit_code=clean_unit_code,
        parcel_proj=parcel_proj,
        setback_geom=setback_geom,
        vertices=vertices,
        edges=edges,
        access_controls=access_controls,
        floating_facilities=floating_facilities,
        mandatory_indicators=mandatory_indicators,
        guidance_indicators=guidance_indicators,
        scale_denominator=resolved_scale,
        analysis_crs=crs_str,
        gb_meta=gb_meta,
    )

    # 8. Optional safe artifact persistence (path validation BEFORE mkdir)
    written_paths: dict[str, str | None] = {"svg": None, "png": None, "dxf": None}
    blobs: dict[str, bytes] = {"svg": svg_bytes, "png": png_bytes, "dxf": dxf_bytes}
    if write_artifacts and project_dir is not None:
        export_dir, targets = _resolve_safe_export_paths(project_dir, clean_sid)
        export_dir.mkdir(parents=True, exist_ok=True)
        for fmt, target_path in targets.items():
            target_path.write_bytes(blobs[fmt])
            written_paths[fmt] = str(target_path)

    artifacts_meta = {
        fmt: {
            "path": written_paths[fmt],
            "byte_size": len(blobs[fmt]),
            "sha256": sha256(blobs[fmt]).hexdigest(),
            "format": fmt,
        }
        for fmt in ("svg", "png", "dxf")
    }
    artifacts_meta["png"]["width_px"] = width_px
    artifacts_meta["png"]["height_px"] = height_px
    artifacts_meta["png"]["dpi"] = 300
    artifacts_meta["svg"]["layers"] = list(SVG_LAYER_GIDS)
    artifacts_meta["dxf"]["layers"] = list(DXF_LAYER_NAMES)
    artifacts_meta["dxf"]["roundtrip"] = dxf_roundtrip

    # 9. Build WGS-84 overlay GeoJSON (4 required layers)
    overlay_features: list[dict[str, Any]] = []
    rl_gj = safe_geojson_output(plane, parcel_proj)
    if rl_gj is not None:
        overlay_features.append({
            "type": "Feature",
            "geometry": rl_gj,
            "properties": {
                "layer": "control_redline",
                "parcel_ref": clean_parcel_ref,
                "site_area_m2": site_area_m2,
            },
        })
    if setback_geom is not None:
        sb_gj = safe_geojson_output(plane, setback_geom)
        if sb_gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": sb_gj,
                "properties": {
                    "layer": "control_setback",
                    "parcel_ref": clean_parcel_ref,
                    "setback_envelope_area_m2": setback_area_m2,
                    "setback_basis": setback_basis,
                },
            })
    for seg_rec in access_controls.get("no_vehicular_access") or []:
        na_gj = safe_geojson_output(plane, seg_rec["geometry"])
        if na_gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": na_gj,
                "properties": {
                    "layer": "control_no_access",
                    "road_id": seg_rec["road_id"],
                    "road_name": seg_rec["road_name"],
                    "road_class": seg_rec["road_class"],
                    "clearance_m": seg_rec["clearance_m"],
                    "length_m": seg_rec["length_m"],
                },
            })
    arrow_geo_len = max(8.0, min(maxx - minx, maxy - miny) * 0.1)
    for ent_key in ("recommended_vehicular_entry", "recommended_pedestrian_entry"):
        ent = access_controls.get(ent_key)
        if not isinstance(ent, dict):
            continue
        ex, ey = float(ent["x_m"]), float(ent["y_m"])
        in_nx, in_ny = float(ent["inward_normal"][0]), float(ent["inward_normal"][1])
        out_nx, out_ny = float(ent["outward_normal"][0]), float(ent["outward_normal"][1])
        arrow_line = LineString([
            (ex + out_nx * arrow_geo_len, ey + out_ny * arrow_geo_len),
            (ex + in_nx * (arrow_geo_len * 0.55), ey + in_ny * (arrow_geo_len * 0.55)),
        ])
        arr_gj = safe_geojson_output(plane, arrow_line)
        if arr_gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": arr_gj,
                "properties": {
                    "layer": "control_entry_arrow",
                    "entry_kind": ent["entry_kind"],
                    "road_id": ent["road_id"],
                    "road_name": ent["road_name"],
                    "road_class": ent["road_class"],
                },
            })

    # 10. Clean JSON-serializable access controls summary (strip Shapely objects)
    json_intersections = [
        {
            "x_m": inter["x_m"],
            "y_m": inter["y_m"],
            "road_ids": inter["road_ids"],
            "road_names": inter["road_names"],
            "road_classes": inter["road_classes"],
            "governing_class": inter["governing_class"],
            "clearance_m": inter["clearance_m"],
        }
        for inter in access_controls.get("intersections") or []
    ]
    json_no_access = [
        {
            "edge_index": s["edge_index"],
            "road_id": s["road_id"],
            "road_name": s["road_name"],
            "road_class": s["road_class"],
            "clearance_m": s["clearance_m"],
            "start_m": s["start_m"],
            "end_m": s["end_m"],
            "length_m": s["length_m"],
            "inward_normal": s["inward_normal"],
            "outward_normal": s["outward_normal"],
            "geojson": safe_geojson_output(plane, s["geometry"]),
        }
        for s in access_controls.get("no_vehicular_access") or []
    ]
    json_eligible = [
        {
            "edge_index": s["edge_index"],
            "road_id": s["road_id"],
            "road_name": s["road_name"],
            "road_class": s["road_class"],
            "start_m": s["start_m"],
            "end_m": s["end_m"],
            "length_m": s["length_m"],
        }
        for s in access_controls.get("eligible_access") or []
    ]
    json_edges = [
        {
            "edge_index": e["edge_index"],
            "from_vertex": e["from_vertex"],
            "to_vertex": e["to_vertex"],
            "length_m": e["length_m"],
            "road_id": e["road_id"],
            "road_name": e["road_name"],
            "road_class": e["road_class"],
            "setback_m": edge_setbacks[idx]["setback_m"],
            "setback_basis": edge_setbacks[idx]["basis"],
        }
        for idx, e in enumerate(edges)
    ]

    result: dict[str, Any] = {
        "sheet_id": clean_sid,
        "operator_rev": CONTROL_UNIT_SHEET_REV,
        "status": status,
        "reason_code": reason_code,
        "parcel_ref": clean_parcel_ref,
        "unit_code": clean_unit_code,
        "parcel_name": clean_parcel_name,
        "project_id": project_id,
        "origin": origin,
        "analysis_crs": crs_str,
        "scale_denominator": resolved_scale,
        "metrics": {
            "site_area_m2": site_area_m2,
            "site_area_ha": round(site_area_m2 / 10000.0, 4),
            "perimeter_m": round(float(parcel_proj.length), 2),
            "setback_envelope_area_m2": setback_area_m2,
            "setback_basis": setback_basis,
            "vertex_count": len(vertices),
            "abutting_road_count": len(roads_proj),
            "no_access_segment_count": len(json_no_access),
            "floating_facility_count": len(floating_facilities),
        },
        "redline": {
            "vertices": vertices,
            "edges": json_edges,
        },
        "access_controls": {
            "intersections": json_intersections,
            "no_vehicular_access": json_no_access,
            "eligible_access": json_eligible,
            "recommended_vehicular_entry": access_controls.get("recommended_vehicular_entry"),
            "recommended_pedestrian_entry": access_controls.get("recommended_pedestrian_entry"),
        },
        "floating_facilities": floating_facilities,
        "mandatory_indicators": mandatory_indicators,
        "guidance_indicators": guidance_indicators,
        "effective_conditions": effective_conditions,
        "locked_conditions_meta": locked_meta,
        "gb45438_metadata": gb_meta,
        "artifacts": artifacts_meta,
        "overlay_geojson": {
            "type": "FeatureCollection",
            "features": overlay_features,
        },
        "warnings": list(dict.fromkeys(warnings)),
        "disclaimer": LEGAL_DISCLAIMER,
    }
    return result, blobs


def compile_control_unit_sheet(
    *,
    parcel_ref: str,
    parcel_geometry: dict[str, Any],
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None,
    adjacent_parcels: list[dict[str, Any]] | dict[str, Any] | None = None,
    protected_locks: list[dict[str, Any]] | dict[str, Any] | None = None,
    conditions: dict[str, Any] | None = None,
    project_dir: Path | str | None = None,
    project_id: str | None = None,
    solver_receipts: dict[str, Any] | None = None,
    unit_code: str | None = None,
    parcel_name: str | None = None,
    land_use_code: str | None = None,
    land_use_name: str | None = None,
    scale_denominator: int | None = None,
    origin: str = "ai",
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
    write_artifacts: bool = True,
    sheet_id: str | None = None,
) -> dict[str, Any]:
    """Compile a Parcel-Level Statutory Control Unit Sheet (`控规分地块法定图则卡`).

    Returns a 100% JSON-serializable metadata & geometry dict (never leaks raw bytes).
    Use `compile_control_unit_sheet_bundle(...)` when callers need raw SVG/PNG/DXF bytes in memory.
    """
    result, _ = compile_control_unit_sheet_bundle(
        parcel_ref=parcel_ref,
        parcel_geometry=parcel_geometry,
        abutting_roads=abutting_roads,
        adjacent_parcels=adjacent_parcels,
        protected_locks=protected_locks,
        conditions=conditions,
        project_dir=project_dir,
        project_id=project_id,
        solver_receipts=solver_receipts,
        unit_code=unit_code,
        parcel_name=parcel_name,
        land_use_code=land_use_code,
        land_use_name=land_use_name,
        scale_denominator=scale_denominator,
        origin=origin,
        crs=crs,
        analysis_crs=analysis_crs,
        write_artifacts=write_artifacts,
        sheet_id=sheet_id,
    )
    return result


# ---------------------------------------------------------------------------
# 8. Isolated Read-Only-Safe DuckDB Store (`ControlUnitSheetStore`)
# ---------------------------------------------------------------------------


def _safe_json_dict(raw: Any) -> dict[str, Any]:
    """Decode a persisted JSON object column safely into a dict, returning {} on corrupt/non-dict data."""
    if not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _parse_store_limit(limit: Any) -> int:
    """Strictly validate list_sheets limit: reject bool, non-int floats, NaN/Inf, non-ASCII digits, <=0, >200."""
    if isinstance(limit, bool):
        raise StoreError("INVALID_LIMIT", status_code=400)
    if isinstance(limit, int):
        iv = limit
    elif isinstance(limit, (float, Decimal)):
        fv = float(limit)
        if not math.isfinite(fv) or not fv.is_integer():
            raise StoreError("INVALID_LIMIT", status_code=400)
        iv = int(fv)
    elif isinstance(limit, str):
        s = limit.strip()
        if not s or not (s.isascii() and s.isdigit()):
            raise StoreError("INVALID_LIMIT", status_code=400)
        iv = int(s)
    else:
        raise StoreError("INVALID_LIMIT", status_code=400)
    if iv <= 0 or iv > 200:
        raise StoreError("INVALID_LIMIT", status_code=400)
    return iv


def _init_control_sheet_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS control_unit_sheets (
            project_id VARCHAR NOT NULL,
            sheet_id VARCHAR NOT NULL,
            parcel_ref VARCHAR NOT NULL,
            unit_code VARCHAR,
            title VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            operator_rev VARCHAR NOT NULL,
            analysis_crs VARCHAR,
            scale_denominator INTEGER,
            origin VARCHAR NOT NULL,
            svg_path VARCHAR,
            png_path VARCHAR,
            dxf_path VARCHAR,
            result_json VARCHAR NOT NULL,
            result_digest VARCHAR NOT NULL,
            seq_no BIGINT NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, sheet_id)
        )
    """)


class ControlUnitSheetStore:
    """Persists compiled statutory control unit sheets strictly inside `<project_dir>/harness-proposals.duckdb`
    (`control_unit_sheets`). All read methods check `path.exists()`, open DuckDB `read_only=True`,
    check `_table_exists_ro`, and tolerate corrupt JSON safely (0-byte SHA-256 read immutability).
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_record(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "sheet_id": row[1],
            "parcel_ref": row[2],
            "unit_code": row[3],
            "title": row[4],
            "status": row[5],
            "reason_code": row[6],
            "operator_rev": row[7],
            "analysis_crs": row[8],
            "scale_denominator": int(row[9]) if row[9] is not None else None,
            "origin": row[10],
            "svg_path": row[11],
            "png_path": row[12],
            "dxf_path": row[13],
            "result": _safe_json_dict(row[14]),
            "result_digest": row[15],
            "created_at": row[16],
        }

    def save_sheet(
        self,
        *,
        result: dict[str, Any],
        sheet_id: str | None = None,
        title: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(result, dict):
            raise StoreError("INVALID_RESULT_PAYLOAD")
        raw_sid = sheet_id if sheet_id is not None else result.get("sheet_id")
        clean_id = (
            _validate_sheet_id(raw_sid)
            if raw_sid is not None
            else f"cus_{uuid4().hex[:12]}"
        )
        parcel_ref = str(result.get("parcel_ref") or "").strip()[:128]
        if not parcel_ref:
            raise StoreError("INVALID_PARCEL_REF")
        raw_unit = result.get("unit_code")
        unit_code = str(raw_unit).strip()[:64] if raw_unit is not None and str(raw_unit).strip() else None
        raw_title = title if title is not None else f"控规分地块法定图则卡 · {parcel_ref}"
        clean_title = str(raw_title).strip()[:160] or f"控规分地块法定图则卡 · {parcel_ref}"
        status = str(result.get("status") or "ok")[:32]
        reason_code = str(result.get("reason_code") or "OK")[:64]
        op_rev = str(result.get("operator_rev") or CONTROL_UNIT_SHEET_REV)[:48]
        raw_crs = result.get("analysis_crs")
        clean_crs = str(raw_crs).strip()[:64] if raw_crs is not None and str(raw_crs).strip() else None
        scale_raw = result.get("scale_denominator")
        scale_val = int(scale_raw) if isinstance(scale_raw, int) and not isinstance(scale_raw, bool) else None
        origin = str(result.get("origin") or "ai")[:24]
        arts = result.get("artifacts") if isinstance(result.get("artifacts"), dict) else {}
        svg_path = (arts.get("svg") or {}).get("path") if isinstance(arts.get("svg"), dict) else None
        png_path = (arts.get("png") or {}).get("path") if isinstance(arts.get("png"), dict) else None
        dxf_path = (arts.get("dxf") or {}).get("path") if isinstance(arts.get("dxf"), dict) else None

        res_json = _encode(result)
        res_digest = _digest(result)
        now = _now_iso()

        with _DB_LOCK:
            # Validate DB path BEFORE calling mkdir to block symlink/junction directory creation
            path = _db_path(self.folder)
            self.folder.mkdir(parents=True, exist_ok=True)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_control_sheet_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    seq_row = db.execute(
                        "SELECT COALESCE(MAX(seq_no), 0) + 1 FROM control_unit_sheets WHERE project_id = ?",
                        [self.project_id],
                    ).fetchone()
                    next_seq = int(seq_row[0]) if seq_row and seq_row[0] is not None else 1
                    db.execute(
                        """
                        INSERT INTO control_unit_sheets(
                            project_id, sheet_id, parcel_ref, unit_code, title, status, reason_code,
                            operator_rev, analysis_crs, scale_denominator, origin,
                            svg_path, png_path, dxf_path, result_json, result_digest, seq_no, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            clean_id,
                            parcel_ref,
                            unit_code,
                            clean_title,
                            status,
                            reason_code,
                            op_rev,
                            clean_crs,
                            scale_val,
                            origin,
                            svg_path,
                            png_path,
                            dxf_path,
                            res_json,
                            res_digest,
                            next_seq,
                            now,
                        ],
                    )
                    db.execute("COMMIT")
                except duckdb.ConstraintException as exc:
                    _safe_rollback(db)
                    raise StoreError("DUPLICATE_SHEET_ID", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "project_id": self.project_id,
            "sheet_id": clean_id,
            "parcel_ref": parcel_ref,
            "unit_code": unit_code,
            "title": clean_title,
            "status": status,
            "reason_code": reason_code,
            "operator_rev": op_rev,
            "analysis_crs": clean_crs,
            "scale_denominator": scale_val,
            "origin": origin,
            "svg_path": svg_path,
            "png_path": png_path,
            "dxf_path": dxf_path,
            "result_digest": res_digest,
            "created_at": now,
        }

    def get_sheet(self, sheet_id: str) -> dict[str, Any] | None:
        clean_id = _validate_sheet_id(sheet_id)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "control_unit_sheets"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, sheet_id, parcel_ref, unit_code, title, status, reason_code,
                           operator_rev, analysis_crs, scale_denominator, origin,
                           svg_path, png_path, dxf_path, result_json, result_digest, created_at
                    FROM control_unit_sheets
                    WHERE project_id = ? AND sheet_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                if row is None:
                    return None
                return self._row_to_record(row)

    def list_sheets(
        self,
        *,
        parcel_ref: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        cap = _parse_store_limit(limit)
        clean_pref = parcel_ref.strip()[:128] if isinstance(parcel_ref, str) and parcel_ref.strip() else None
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "control_unit_sheets"):
                    return []
                if clean_pref is not None:
                    rows = db.execute(
                        """
                        SELECT project_id, sheet_id, parcel_ref, unit_code, title, status, reason_code,
                               operator_rev, analysis_crs, scale_denominator, origin,
                               svg_path, png_path, dxf_path, result_json, result_digest, created_at
                        FROM control_unit_sheets
                        WHERE project_id = ? AND parcel_ref = ?
                        ORDER BY created_at DESC, seq_no DESC, sheet_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, clean_pref, cap],
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT project_id, sheet_id, parcel_ref, unit_code, title, status, reason_code,
                               operator_rev, analysis_crs, scale_denominator, origin,
                               svg_path, png_path, dxf_path, result_json, result_digest, created_at
                        FROM control_unit_sheets
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, sheet_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, cap],
                    ).fetchall()
                return [self._row_to_record(row) for row in rows]
