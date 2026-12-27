"""L6-E Zero-Drift Georeferenced Vector Spatial Structure Diagram Compiler
(`一轴两带多节点 / 视线通廊 / 慢行环网 / 更新行动图`) and Isolated DuckDB Store.

Hard invariants:
- C2 Zero-Drift / Zero-LLM-Coordinate Guard: `assert_semantic_spec_no_raw_coords` recursively
  hard-rejects any raw coordinate key (`coordinates`, `geometry`, `geom`, `coords`, `lon`,
  `lat`, `lng`, `longitude`, `latitude`, `x`, `y`, `point`, `points`, `polygon`, `linestring`,
  `bbox`, `wkt`, `geojson`) or numeric coordinate pair array anywhere inside the semantic spec
  with `ContractError("RAW_COORDINATES_FORBIDDEN: ...")`.
- Every diagram element (`axes`, `cores`, `clusters`, `corridors`, `gateways`,
  `action_assignments`) resolves strictly against grounded real basemap geometries projected
  onto ONE unified local metric CRS (`build_analysis_plane`) with true `1:1` equal aspect ratio,
  deterministic scale rounding (`1:500`, `1:1000`, `1:2000`, `1:5000`, `1:10000`), north arrow,
  and metric scale bar.
- C3 Missing-Data Honesty: missing basemap geometries, unresolved semantic refs (under
  `strict_refs=True` or when zero elements resolve), or empty specs return
  `status="insufficient_data"` without fabricating coordinates or writing artifact files.
- Outputs Illustrator-editable XML-verified layered SVG (all 11 canonical `<g id="...">` groups
  + GB 45438-2025 `<metadata>`), 300 DPI PNG stamped via `stamp_png_gb45438`, and WGS-84
  overlay GeoJSON (`safe_geojson_output`).
- `StructureDiagramStore` persists exclusively inside `<project_dir>/harness-proposals.duckdb`
  (table `structure_diagram_layouts`) via `_DB_LOCK` & `_DB_CONFIG`. All reads open DuckDB
  strictly `read_only=True` guarded by `path.exists()` and `_table_exists_ro` (0-byte SHA-256
  immutability). NEVER opens `workspace.duckdb` or `project-materials.duckdb`.
"""
from __future__ import annotations

import base64
from collections.abc import Collection, Mapping
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
import math
import numbers
import os
from pathlib import Path
import re
from typing import Any
import unicodedata
from uuid import uuid4
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

import duckdb
import matplotlib
matplotlib.use("Agg")
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Circle, FancyArrowPatch, FancyBboxPatch, PathPatch, Polygon as MplPolygon
from matplotlib.path import Path as MplPath
from PIL import Image
from shapely import force_2d, get_coordinates, make_valid
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.geometry.polygon import orient
from shapely.ops import linemerge, unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _now_iso,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_planning.conditions_ledger import _safe_rollback, _table_exists_ro
from desktop.backend.harness_s6.compliance import (
    GB45438_EXPLICIT_SHORT,
    GB45438_HUMAN_SHORT,
    GB45438_STANDARD,
    build_gb45438_metadata,
    build_gb45438_xmp_packet,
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
    parse_store_limit,
)
from desktop.backend.project_layer_settings import _checked_file

matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "PingFang SC", "Noto Sans CJK SC", "DejaVu Sans"]
matplotlib.rcParams["axes.unicode_minus"] = False

STRUCTURE_DIAGRAM_REV = "l6e-structure-diagram.v1"

ALLOWED_DIAGRAM_KINDS: tuple[str, ...] = (
    "spatial_structure",
    "view_corridor_skyline",
    "slow_mobility_loop",
    "renewal_action_map",
)

DIAGRAM_KIND_SPECS: dict[str, dict[str, str]] = {
    "spatial_structure": {
        "title_zh": "空间结构意向图 · 一轴两带多节点",
        "subtitle_en": "Spatial Structure Diagram",
        "accent": "#EA580C",
    },
    "view_corridor_skyline": {
        "title_zh": "视线通廊与天际线控制图",
        "subtitle_en": "View Corridor & Skyline Control",
        "accent": "#0284C7",
    },
    "slow_mobility_loop": {
        "title_zh": "慢行绿道与公共空间环网图",
        "subtitle_en": "Slow Mobility & Public Space Loop",
        "accent": "#0D9488",
    },
    "renewal_action_map": {
        "title_zh": "城市更新分类行动图",
        "subtitle_en": "Urban Renewal Action Map",
        "accent": "#0F766E",
    },
}

ALLOWED_RENEWAL_ACTIONS: tuple[str, ...] = (
    "preserve",
    "repair",
    "renovate",
    "replace",
    "demolish_rebuild",
    "micro_renewal",
)

RENEWAL_ACTION_SPECS: dict[str, dict[str, str]] = {
    "preserve": {"label_zh": "保护", "fill": "#0F766E", "stroke": "#115E59"},
    "repair": {"label_zh": "修缮", "fill": "#2563EB", "stroke": "#1E40AF"},
    "renovate": {"label_zh": "改造", "fill": "#D97706", "stroke": "#B45309"},
    "replace": {"label_zh": "置换", "fill": "#7C3AED", "stroke": "#5B21B6"},
    "demolish_rebuild": {"label_zh": "拆除新建", "fill": "#E11D48", "stroke": "#9F1239"},
    "micro_renewal": {"label_zh": "微更新", "fill": "#16A34A", "stroke": "#166534"},
}

SCALE_LADDER: tuple[int, ...] = (500, 1000, 2000, 5000, 10000)

REQUIRED_SVG_LAYERS: tuple[str, ...] = (
    "basemap_boundary",
    "basemap_water",
    "basemap_buildings",
    "basemap_roads",
    "diagram_clusters",
    "diagram_actions",
    "diagram_axes",
    "diagram_corridors",
    "diagram_cores",
    "diagram_gateways",
    "diagram_legend",
)

FORBIDDEN_COORD_KEYS: frozenset[str] = frozenset({
    "coordinates",
    "geometry",
    "geom",
    "coords",
    "lon",
    "lat",
    "lng",
    "longitude",
    "latitude",
    "x",
    "y",
    "point",
    "points",
    "polygon",
    "linestring",
    "bbox",
    "wkt",
    "geojson",
})

_FORBIDDEN_KEY_TOKENS: frozenset[str] = frozenset({
    "x",
    "y",
    "xy",
    "xyz",
    "lon",
    "lat",
    "lng",
    "longitude",
    "latitude",
    "coord",
    "coords",
    "coordinate",
    "coordinates",
    "xcoord",
    "ycoord",
    "boundingbox",
    "geom",
    "geometry",
    "geojson",
    "point",
    "points",
    "polygon",
    "polygons",
    "linestring",
    "multipoint",
    "multilinestring",
    "multipolygon",
    "geometrycollection",
    "bbox",
    "wkt",
    "ewkt",
    "latlng",
    "lonlat",
    "lnglat",
    "easting",
    "northing",
    "utm",
})

_FORBIDDEN_COLLAPSED_KEYS: frozenset[str] = frozenset({
    "geojson",
    "boundingbox",
    "latlng",
    "lonlat",
    "lnglat",
    "xcoord",
    "ycoord",
    "linestring",
    "multipolygon",
    "multilinestring",
    "multipoint",
    "geometrycollection",
})

_WINDOWS_RESERVED_STEMS: frozenset[str] = frozenset({
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
})

BASEMAP_PALETTE: dict[str, str] = {
    "buildings_fill": "#E5E7EB",
    "buildings_stroke": "#CBD5E1",
    "roads": "#CBD5E1",
    "water_fill": "#BAE6FD",
    "water_stroke": "#7DD3FC",
    "boundary": "#D70015",
    "parcels_fill": "#F8FAFC",
    "parcels_stroke": "#E2E8F0",
}

_AXIS_STYLES: dict[str, dict[str, Any]] = {
    "primary": {"color": "#EA580C", "label_zh": "主发展轴", "ribbon_px": 14.0, "core_px": 3.0},
    "secondary": {"color": "#0284C7", "label_zh": "次级联络轴", "ribbon_px": 10.0, "core_px": 2.4},
    "green_belt": {"color": "#16A34A", "label_zh": "生态活力带", "ribbon_px": 13.0, "core_px": 2.6},
}

_CLUSTER_PALETTE: tuple[str, ...] = (
    "#0284C7",
    "#0D9488",
    "#D97706",
    "#7C3AED",
    "#E11D48",
    "#2563EB",
)

_REF_FIELD_NAMES: frozenset[str] = frozenset({
    "ref",
    "refs",
    "parcel_ref",
    "parcel_refs",
    "road_ref",
    "road_refs",
    "anchor_id",
    "anchor_ids",
    "building_id",
    "building_ids",
    "from_ref",
    "to_ref",
    "target_ref",
    "member_refs",
    "via_refs",
    "toward_ref",
})

_SCI_NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_WKT_RE = re.compile(
    r"(?:\bSRID\s*=\s*\d+\s*;\s*)?\b(?:MULTI)?(?:POINT|LINESTRING|POLYGON|GEOMETRYCOLLECTION)\s*(?:Z|M|ZM)?\s*\(",
    re.IGNORECASE,
)
_NUMERIC_LITERAL_RE = re.compile(
    rf"^\s*(?:{_SCI_NUM}|[+-]?(?:nan|inf|infinity))\s*$",
    re.IGNORECASE,
)
_UNSIGNED_INT_ID_RE = re.compile(r"^\d+$")
_SPACE_SEP_DECIMAL_PAIR_RE = re.compile(
    r"^\s*[+-]?(?:\d+\.\d+|\.\d+)(?:[eE][+-]?\d+)?\s+[+-]?(?:\d+\.\d+|\.\d+)(?:[eE][+-]?\d+)?\s*$"
)
_SEMICOLON_SEP_DECIMAL_PAIR_RE = re.compile(
    r"(?<![A-Za-z0-9_.+-])[+-]?(?:\d+\.\d+|\.\d+)(?:[eE][+-]?\d+)?\s*;\s*[+-]?(?:\d+\.\d+|\.\d+)(?:[eE][+-]?\d+)?(?![A-Za-z0-9_.+-])"
)
_COORD_PAIR_STR_RE = re.compile(
    rf"^\s*[\[\(]?\s*{_SCI_NUM}\s*,\s*{_SCI_NUM}(?:\s*,\s*{_SCI_NUM})*\s*[\]\)]?\s*$"
)
_EMBEDDED_COORD_PAIR_RE = re.compile(
    rf"(?:[\[\(]\s*{_SCI_NUM}\s*,\s*{_SCI_NUM}(?:\s*,\s*{_SCI_NUM})*\s*[\]\)]"
    rf"|(?<![A-Za-z0-9_.+-])(?:[+-]?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?|[+-]?\d+[eE][+-]?\d+)\s*,\s*{_SCI_NUM}(?![A-Za-z0-9_.+-]))"
)
_KEY_CAMEL_TOKEN_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]?[a-z]+|\d+")
_NON_ALNUM_RE = re.compile(r"[^A-Za-z0-9]+")
_XML10_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_SAFE_LAYOUT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$")

_ALL_GEOM_KINDS = ("Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon")
_POLY_KINDS = ("Polygon", "MultiPolygon")
_LINE_KINDS = ("LineString", "MultiLineString")
_WATER_KINDS = ("Polygon", "MultiPolygon", "LineString", "MultiLineString")

# Fixed 1400x900 SVG layout & exact 1:1 map panel geometry (matching 2800x1800 @ 300 DPI PNG)
_SVG_W = 1400.0
_SVG_H = 900.0
_MAP_X0 = 36.0
_MAP_Y0 = 92.0
_MAP_W = 1004.0
_MAP_H = 744.0
_MAP_X1 = _MAP_X0 + _MAP_W
_MAP_Y1 = _MAP_Y0 + _MAP_H
_SIDE_X0 = 1058.0
_SIDE_W = 306.0
_MAP_PRINT_W_M = 0.280  # 280 mm A3 landscape map viewport width for deterministic 1:N rounding
_MAP_PRINT_H_M = _MAP_PRINT_W_M * (_MAP_H / _MAP_W)
_SCALE_BAR_LADDER_M: tuple[int, ...] = (10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000)


class ContractError(ValueError):
    """Raised when a semantic structure diagram spec violates the C2 zero-raw-coordinate contract."""

    def __init__(self, message: str, *, code: str = "RAW_COORDINATES_FORBIDDEN"):
        self.code = code
        full_msg = message if message.startswith(code) else f"{code}: {message}"
        super().__init__(full_msg)


@dataclass(frozen=True)
class _GroundedEntity:
    canonical_id: str
    layer: str
    name: str
    geom_wgs: BaseGeometry
    geom_proj: BaseGeometry


def _is_finite_num(val: Any) -> bool:
    return isinstance(val, (int, float, Decimal)) and not isinstance(val, bool) and math.isfinite(float(val))


def _dedup_list(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _clean_text(val: Any, *, max_len: int = 120) -> str:
    return _XML10_ILLEGAL_CTRL_RE.sub("", str(val)).strip()[:max_len]


def _xml_esc(val: Any) -> str:
    cleaned = _XML10_ILLEGAL_CTRL_RE.sub("", str(val))
    return xml_escape(cleaned, {'"': "&quot;", "'": "&apos;"})


def _clean_hex_color(val: Any, fallback: str) -> str:
    if isinstance(val, str) and _HEX_COLOR_RE.fullmatch(val.strip()):
        return val.strip().upper()
    return fallback


def _parse_pos_float(
    val: Any,
    name: str,
    *,
    optional: bool = False,
    min_val: float | None = None,
    max_val: float | None = None,
    exclusive_min: float | None = None,
) -> float | None:
    if val is None:
        if optional:
            return None
        raise ValueError(f"{name} 不能为空。")
    if not _is_finite_num(val):
        raise ValueError(f"{name} 必须为有限数值。")
    fv = float(val)
    if min_val is not None and fv < min_val:
        raise ValueError(f"{name} 不得小于 {min_val}: {fv}")
    if exclusive_min is not None and fv <= exclusive_min:
        raise ValueError(f"{name} 必须严格大于 {exclusive_min}: {fv}")
    if max_val is not None and fv > max_val:
        raise ValueError(f"{name} 不得大于 {max_val}: {fv}")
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


def _validate_layout_id(layout_id: str | None) -> str:
    if layout_id is None:
        return f"sdiag_{uuid4().hex[:12]}"
    if not isinstance(layout_id, str) or not _SAFE_LAYOUT_ID_RE.fullmatch(layout_id):
        raise StoreError("INVALID_LAYOUT_ID", status_code=400)
    stem = layout_id.split(".", 1)[0].lower()
    if stem in _WINDOWS_RESERVED_STEMS or (os.name == "nt" and os.path.isreserved(layout_id)):
        raise StoreError("INVALID_LAYOUT_ID", status_code=400)
    return layout_id


def _is_raw_number(val: Any) -> bool:
    return isinstance(val, (int, float, Decimal, numbers.Real)) and not isinstance(val, bool)


def _is_numeric_like(val: Any) -> bool:
    if _is_raw_number(val):
        return True
    if isinstance(val, str):
        norm = unicodedata.normalize("NFKC", val).strip()
        return bool(norm and _NUMERIC_LITERAL_RE.fullmatch(norm))
    return False


def _is_coord_like_numeric_in_ref(val: Any) -> bool:
    """Inside ref lists, reject raw numbers and float/signed/sci/nan/inf strings while allowing
    real OSM/GIS unsigned digit-only entity IDs (e.g. '518392014', '101')."""
    if _is_raw_number(val) or (isinstance(val, numbers.Complex) and not isinstance(val, bool)):
        return True
    if isinstance(val, str):
        norm = unicodedata.normalize("NFKC", val).strip()
        if not norm or _UNSIGNED_INT_ID_RE.fullmatch(norm):
            return False
        return bool(_NUMERIC_LITERAL_RE.fullmatch(norm))
    return False


def _is_forbidden_coord_key(raw_key: Any) -> bool:
    norm = unicodedata.normalize("NFKC", str(raw_key)).strip()
    lowered = norm.lower()
    if lowered in FORBIDDEN_COORD_KEYS:
        return True
    collapsed = _NON_ALNUM_RE.sub("", lowered)
    if collapsed in _FORBIDDEN_COLLAPSED_KEYS:
        return True
    for chunk in _NON_ALNUM_RE.split(norm):
        if not chunk:
            continue
        for tok in _KEY_CAMEL_TOKEN_RE.findall(chunk):
            if tok.lower() in _FORBIDDEN_KEY_TOKENS:
                return True
    return False


def assert_semantic_spec_no_raw_coords(spec: Any) -> None:
    """Recursively guard semantic diagram specs against ANY raw coordinate / geometry injection.

    Raises `ContractError("RAW_COORDINATES_FORBIDDEN: ...")` if any forbidden coordinate key
    (after NFKC normalization + camelCase/delimiter tokenization), Shapely geometry, numeric /
    numeric-literal sequence or set, WKT/EWKT text, scientific-notation coordinate pair, or
    embedded JSON geometry appears anywhere inside `spec`.
    """
    if not isinstance(spec, Mapping):
        raise ContractError("语义结构图 spec 必须为字典对象，禁止传入原始坐标数组。")

    def _walk(node: Any, path: str, *, in_ref_field: bool = False, depth: int = 0) -> None:
        if depth > 16:
            raise ContractError(f"语义结构图嵌套深度超限（路径：{path}）。")

        if isinstance(node, BaseGeometry):
            raise ContractError(
                f"语义结构图禁止直接传入 Shapely 几何对象（路径：{path}），"
                "所有空间要素必须锚定于底图真实几何实体。"
            )

        if isinstance(node, numbers.Complex) and not isinstance(node, (bool, numbers.Real)):
            raise ContractError(
                f"语义结构图禁止传入复数坐标对象（路径：{path}），"
                "所有空间要素必须锚定于底图真实几何实体。"
            )

        if hasattr(node, "tolist") and not isinstance(node, (str, bytes, bytearray, Mapping)):
            node = node.tolist()

        if isinstance(node, Mapping):
            for raw_k, val in node.items():
                if _is_raw_number(raw_k) or (
                    isinstance(raw_k, numbers.Complex) and not isinstance(raw_k, bool)
                ):
                    raise ContractError(
                        f"语义结构图禁止使用数值键 '{raw_k}' 夹带原始坐标（路径：{path}）。"
                    )
                k_str = str(raw_k)
                k_clean = unicodedata.normalize("NFKC", k_str).strip()
                k_norm = k_clean.lower()
                child_path = f"{path}.{k_str}" if path else k_str
                if _is_forbidden_coord_key(k_str):
                    raise ContractError(
                        f"语义结构图禁止注入原始坐标键 '{k_str}'（路径：{child_path}），"
                        "请改用底图真实实体语义引用（parcel_ref / road_ref / building_id / anchor_id）。"
                    )
                if (
                    _NUMERIC_LITERAL_RE.fullmatch(k_clean)
                    or _WKT_RE.search(k_clean)
                    or _COORD_PAIR_STR_RE.fullmatch(k_clean)
                    or _EMBEDDED_COORD_PAIR_RE.search(k_clean)
                    or _SPACE_SEP_DECIMAL_PAIR_RE.fullmatch(k_clean)
                    or _SEMICOLON_SEP_DECIMAL_PAIR_RE.search(k_clean)
                ):
                    raise ContractError(
                        f"语义结构图禁止使用数值或坐标文本键 '{k_str[:48]}'（路径：{child_path}），"
                        "请改用底图真实实体语义引用（parcel_ref / road_ref / building_id / anchor_id）。"
                    )
                if in_ref_field:
                    raise ContractError(
                        f"引用字段不允许嵌套对象（路径：{child_path}），仅接受真实实体 ID 字符串。"
                    )
                _walk(val, child_path, in_ref_field=(k_norm in _REF_FIELD_NAMES), depth=depth + 1)
            return

        if isinstance(node, (bytes, bytearray, memoryview)):
            raise ContractError(f"语义结构图禁止传入二进制几何或坐标字节串（路径：{path}）。")

        if isinstance(node, Collection) and not isinstance(node, str):
            items = list(node)
            checker = _is_coord_like_numeric_in_ref if in_ref_field else _is_numeric_like
            num_count = sum(1 for item in items if checker(item))
            if num_count >= 2:
                raise ContractError(
                    f"语义结构图禁止注入原始数值坐标序列或集合（路径：{path}），"
                    "所有空间要素必须锚定于底图真实几何实体。"
                )
            for idx, item in enumerate(items):
                child_path = f"{path}[{idx}]"
                if in_ref_field and not isinstance(item, str):
                    raise ContractError(
                        f"语义引用列表元素必须为实体 ID 字符串，禁止注入原始坐标（路径：{child_path}）。"
                    )
                _walk(item, child_path, in_ref_field=in_ref_field, depth=depth + 1)
            return

        if isinstance(node, str):
            cleaned = unicodedata.normalize("NFKC", node).strip()
            if _WKT_RE.search(cleaned):
                raise ContractError(
                    f"语义结构图禁止注入 WKT/EWKT 几何文本（路径：{path}）。"
                )
            if (
                _COORD_PAIR_STR_RE.fullmatch(cleaned)
                or _EMBEDDED_COORD_PAIR_RE.search(cleaned)
                or _SEMICOLON_SEP_DECIMAL_PAIR_RE.search(cleaned)
            ):
                raise ContractError(
                    f"语义结构图禁止夹带原始经纬度/平面坐标文本 '{cleaned[:48]}'（路径：{path}）。"
                )
            if in_ref_field and _SPACE_SEP_DECIMAL_PAIR_RE.fullmatch(cleaned):
                raise ContractError(
                    f"语义引用字段禁止夹带空格分隔坐标对 '{cleaned[:48]}'（路径：{path}）。"
                )
            if (cleaned.startswith("{") and cleaned.endswith("}")) or (
                cleaned.startswith("[") and cleaned.endswith("]")
            ):
                try:
                    parsed_embedded = json.loads(cleaned)
                except (TypeError, ValueError, json.JSONDecodeError):
                    parsed_embedded = None
                if isinstance(parsed_embedded, (dict, list)):
                    _walk(parsed_embedded, f"{path}<json>", in_ref_field=False, depth=depth + 1)
            return

        if in_ref_field and node is not None:
            raise ContractError(f"语义引用字段必须为实体 ID 字符串（路径：{path}）。")

    _walk(spec, "spec")


# ---------------------------------------------------------------------------
# Grounded Basemap Parsing & Spatial Registry
# ---------------------------------------------------------------------------
def _prop_with_precedence(item: dict[str, Any], *keys: str) -> Any:
    is_feature = item.get("type") == "Feature"
    for k in keys:
        if is_feature and k == "type":
            continue
        if k in item and item[k] is not None:
            return item[k]
    props = item.get("properties")
    if isinstance(props, dict):
        for k in keys:
            if k in props and props[k] is not None:
                return props[k]
    return None


def _all_prop_strings(item: dict[str, Any], *keys: str) -> list[str]:
    found: list[str] = []
    props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
    is_feature = item.get("type") == "Feature"
    for k in keys:
        for src in (item, props):
            if src is item and is_feature and k == "type":
                continue
            val = src.get(k)
            if isinstance(val, (str, int)) and not isinstance(val, bool):
                s = str(val).strip()
                if s and s not in found:
                    found.append(s)
    return found


def _validate_finite_geom(geom: BaseGeometry, name: str) -> BaseGeometry:
    if geom.is_empty:
        raise ValueError(f"{name} 不能为空几何。")
    g2d = force_2d(geom)
    bounds = g2d.bounds
    if not bounds or not all(math.isfinite(v) for v in bounds):
        raise ValueError(f"{name} 包含非有限坐标 (NaN/Inf)。")
    coords = get_coordinates(g2d)
    if coords.size == 0 or not all(math.isfinite(float(v)) for v in coords.ravel()):
        raise ValueError(f"{name} 包含非有限坐标 (NaN/Inf)。")
    if not g2d.is_valid:
        g2d = make_valid(g2d)
    if g2d.is_empty:
        raise ValueError(f"{name} 几何无效。")
    return g2d


def _unpack_basemap_records(raw: Any, layer_name: str) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, BaseGeometry):
        return [{"geometry": raw}]
    if isinstance(raw, dict):
        if raw.get("type") == "FeatureCollection":
            feats = raw.get("features")
            if not isinstance(feats, (list, tuple)):
                raise ValueError(f"basemap.{layer_name} FeatureCollection.features 必须为列表。")
            out: list[dict[str, Any]] = []
            for idx, feat in enumerate(feats):
                if not isinstance(feat, dict):
                    raise ValueError(f"basemap.{layer_name}[{idx}] 必须为对象。")
                out.append(feat)
            return out
        return [raw]
    if isinstance(raw, (list, tuple)):
        out = []
        for idx, item in enumerate(raw):
            if item is None:
                continue
            if isinstance(item, BaseGeometry):
                out.append({"geometry": item})
            elif isinstance(item, dict):
                if item.get("type") == "FeatureCollection":
                    out.extend(_unpack_basemap_records(item, layer_name))
                else:
                    out.append(item)
            else:
                raise ValueError(f"basemap.{layer_name}[{idx}] 格式无效。")
        return out
    raise ValueError(f"basemap.{layer_name} 必须为 GeoJSON 要素、列表或 FeatureCollection。")


def _extract_basemap_geometry(item: dict[str, Any], name: str, allowed_kinds: tuple[str, ...]) -> BaseGeometry:
    raw_geom = item.get("geometry") if "geometry" in item else item
    if raw_geom is None:
        raise ValueError(f"{name}.geometry 不能为空。")
    if isinstance(raw_geom, BaseGeometry):
        g = _validate_finite_geom(raw_geom, name)
        if g.geom_type not in allowed_kinds:
            raise ValueError(f"{name} 几何类型不受支持: {g.geom_type}")
        return g
    geoms = extract_geometries(raw_geom, allowed_kinds=allowed_kinds)
    if not geoms:
        raise ValueError(f"{name} 缺少有效几何。")
    cleaned = [_validate_finite_geom(g, name) for g in geoms]
    return make_valid(unary_union(cleaned)) if len(cleaned) > 1 else cleaned[0]


def _extract_basemap_layers(basemap: Any) -> dict[str, list[tuple[str, list[str], str, BaseGeometry]]]:
    """Parse all grounded basemap layers into `(canonical_id, aliases, display_name, wgs_geom)` tuples."""
    if basemap is None:
        return {k: [] for k in ("boundary", "water", "parcels", "roads", "buildings", "anchors")}
    if not isinstance(basemap, dict):
        raise ValueError("basemap 必须为包含底图图层的字典对象。")

    layer_defs: tuple[tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]], ...] = (
        ("boundary", _POLY_KINDS, ("boundary_id", "ref", "id"), ("name",)),
        ("water", _WATER_KINDS, ("water_id", "ref", "id"), ("name",)),
        ("parcels", _POLY_KINDS, ("parcel_ref", "plot_id", "parcel_id", "ref", "id"), ("name",)),
        ("roads", _LINE_KINDS, ("road_ref", "road_id", "ref", "id"), ("name",)),
        ("buildings", _POLY_KINDS, ("building_id", "bldg_id", "ref", "id"), ("name",)),
        ("anchors", _ALL_GEOM_KINDS, ("anchor_id", "ref", "id"), ("name",)),
    )
    parsed: dict[str, list[tuple[str, list[str], str, BaseGeometry]]] = {}
    for layer_key, allowed_kinds, primary_keys, secondary_keys in layer_defs:
        records = _unpack_basemap_records(basemap.get(layer_key), layer_key)
        layer_items: list[tuple[str, list[str], str, BaseGeometry]] = []
        for idx, rec in enumerate(records):
            geom = _extract_basemap_geometry(rec, f"basemap.{layer_key}[{idx}]", allowed_kinds)
            prim_aliases = _all_prop_strings(rec, *primary_keys)
            sec_aliases = _all_prop_strings(rec, *secondary_keys)
            canonical = prim_aliases[0] if prim_aliases else (sec_aliases[0] if sec_aliases else f"{layer_key}_{idx + 1}")
            name_raw = _prop_with_precedence(rec, "name", "label", "title")
            display_name = str(name_raw).strip()[:80] if name_raw is not None and str(name_raw).strip() else canonical
            all_aliases = _dedup_list([canonical, *prim_aliases, *sec_aliases])
            if layer_key == "boundary" and len(records) == 1:
                all_aliases = _dedup_list([*all_aliases, "boundary", "site_boundary"])
            layer_items.append((canonical, all_aliases, display_name, geom))
        parsed[layer_key] = layer_items
    return parsed


# ---------------------------------------------------------------------------
# Metric Geometry Primitives (Zero Drift)
# ---------------------------------------------------------------------------
def _anchor_point(geom: BaseGeometry) -> Point:
    """Return a deterministic grounded anchor point strictly anchored to `geom`."""
    if geom.geom_type == "Point":
        return Point(float(geom.x), float(geom.y))
    if geom.geom_type in ("LineString", "MultiLineString"):
        parts = _iter_line_parts(geom)
        if parts:
            longest = max(parts, key=lambda ln: float(ln.length))
            pt = longest.interpolate(0.5, normalized=True)
            return Point(float(pt.x), float(pt.y))
    if geom.geom_type in ("Polygon", "MultiPolygon"):
        c = geom.centroid
        if geom.covers(c):
            return Point(float(c.x), float(c.y))
        rp = geom.representative_point()
        return Point(float(rp.x), float(rp.y))
    rp = geom.representative_point()
    return Point(float(rp.x), float(rp.y))


def _iter_line_parts(geom: BaseGeometry) -> list[LineString]:
    if geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom] if len(geom.coords) >= 2 else []
    if isinstance(geom, MultiLineString):
        return [g for g in geom.geoms if isinstance(g, LineString) and len(g.coords) >= 2]
    if hasattr(geom, "geoms"):
        out: list[LineString] = []
        for sub in geom.geoms:
            out.extend(_iter_line_parts(sub))
        return out
    return []


def _iter_poly_parts(geom: BaseGeometry) -> list[Polygon]:
    if geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom] if not geom.exterior.is_empty else []
    if isinstance(geom, MultiPolygon):
        return [g for g in geom.geoms if isinstance(g, Polygon) and not g.exterior.is_empty]
    if hasattr(geom, "geoms"):
        out: list[Polygon] = []
        for sub in geom.geoms:
            out.extend(_iter_poly_parts(sub))
        return out
    return []


def _chain_lines(lines: list[LineString]) -> LineString:
    """Chain ordered road LineStrings into one continuous polyline while preserving endpoint continuity."""
    if len(lines) == 1:
        return lines[0]

    # Try topological merge first when roads touch cleanly at intersections
    merged = linemerge(unary_union(lines))
    if isinstance(merged, LineString) and len(merged.coords) >= 2:
        # Orient merged line so its start is closer to the first referenced road's start
        first_pt = Point(lines[0].coords[0])
        m_start = Point(merged.coords[0])
        m_end = Point(merged.coords[-1])
        if first_pt.distance(m_end) < first_pt.distance(m_start):
            return LineString(list(reversed(merged.coords)))
        return merged

    # Ordered greedy endpoint-continuity chaining
    ordered_coords: list[tuple[float, float]] = []
    first_pts = [(float(c[0]), float(c[1])) for c in lines[0].coords]
    second_pts = [(float(c[0]), float(c[1])) for c in lines[1].coords]
    d_end_to_next = min(
        math.hypot(first_pts[-1][0] - second_pts[0][0], first_pts[-1][1] - second_pts[0][1]),
        math.hypot(first_pts[-1][0] - second_pts[-1][0], first_pts[-1][1] - second_pts[-1][1]),
    )
    d_start_to_next = min(
        math.hypot(first_pts[0][0] - second_pts[0][0], first_pts[0][1] - second_pts[0][1]),
        math.hypot(first_pts[0][0] - second_pts[-1][0], first_pts[0][1] - second_pts[-1][1]),
    )
    if d_start_to_next < d_end_to_next:
        first_pts.reverse()
    ordered_coords.extend(first_pts)

    for ln in lines[1:]:
        pts = [(float(c[0]), float(c[1])) for c in ln.coords]
        prev = ordered_coords[-1]
        d_fwd = math.hypot(prev[0] - pts[0][0], prev[1] - pts[0][1])
        d_rev = math.hypot(prev[0] - pts[-1][0], prev[1] - pts[-1][1])
        if d_rev < d_fwd:
            pts.reverse()
        for pt in pts:
            if math.hypot(pt[0] - ordered_coords[-1][0], pt[1] - ordered_coords[-1][1]) > 1e-3:
                ordered_coords.append(pt)
    return LineString(ordered_coords)


def _chaikin_smooth_pinned(coords: list[tuple[float, float]], *, iterations: int = 2) -> list[tuple[float, float]]:
    """Subtle Chaikin corner-cutting that strictly pins start & end coordinates and stays inside convex hull."""
    pts = [(float(x), float(y)) for x, y in coords]
    if len(pts) <= 2 or iterations <= 0:
        return pts
    start_pt = pts[0]
    end_pt = pts[-1]
    cur = pts
    for _ in range(iterations):
        nxt: list[tuple[float, float]] = [start_pt]
        for i in range(len(cur) - 1):
            p0 = cur[i]
            p1 = cur[i + 1]
            q = (0.75 * p0[0] + 0.25 * p1[0], 0.75 * p0[1] + 0.25 * p1[1])
            r = (0.25 * p0[0] + 0.75 * p1[0], 0.25 * p0[1] + 0.75 * p1[1])
            nxt.append(q)
            nxt.append(r)
        nxt.append(end_pt)
        cur = nxt
    return cur


def _build_sightline_wedge(p0: Point, p1: Point, spread_deg: float) -> Polygon:
    """Build exact metric sightline wedge fan Polygon from viewpoint `p0` toward target `p1`."""
    dx = float(p1.x - p0.x)
    dy = float(p1.y - p0.y)
    dist = math.hypot(dx, dy)
    if dist < 1e-3:
        raise ValueError("DEGENERATE_VIEW_CORRIDOR: 视线通廊起点与终点重合，无法构建零漂移视线扇面。")
    bearing = math.atan2(dy, dx)
    half_rad = math.radians(spread_deg / 2.0)
    steps = 18
    arc_pts: list[tuple[float, float]] = [(float(p0.x), float(p0.y))]
    for i in range(steps + 1):
        ang = (bearing - half_rad) + (2.0 * half_rad * i / steps)
        arc_pts.append((float(p0.x) + dist * math.cos(ang), float(p0.y) + dist * math.sin(ang)))
    arc_pts.append((float(p0.x), float(p0.y)))
    poly = Polygon(arc_pts)
    return make_valid(poly) if not poly.is_valid else poly


def _select_scale_denominator(view_w_m: float, view_h_m: float, explicit: int | None) -> int:
    if explicit is not None:
        if isinstance(explicit, bool) or not isinstance(explicit, int) or explicit not in SCALE_LADDER:
            raise ValueError(
                f"scale_denominator 必须为标准比例尺分母 {SCALE_LADDER} 之一: {explicit!r}"
            )
        return explicit
    req = max(view_w_m / _MAP_PRINT_W_M, view_h_m / _MAP_PRINT_H_M)
    for denom in SCALE_LADDER:
        if denom >= req:
            return denom
    return SCALE_LADDER[-1]


def _select_scale_bar_m(view_w_m: float) -> int:
    target = max(10.0, view_w_m * 0.20)
    best = _SCALE_BAR_LADDER_M[0]
    best_diff = abs(best - target)
    for cand in _SCALE_BAR_LADDER_M:
        diff = abs(cand - target)
        if diff < best_diff:
            best = cand
            best_diff = diff
    return best


def _extract_ref_list(item: dict[str, Any], *keys: str) -> list[str]:
    refs: list[str] = []
    for k in keys:
        val = item.get(k)
        if val is None:
            continue
        if isinstance(val, str):
            s = val.strip()
            if s:
                refs.append(s)
        elif isinstance(val, (list, tuple)):
            for sub in val:
                if isinstance(sub, str) and sub.strip():
                    refs.append(sub.strip())
    return refs


def _validate_artifact_paths(project_dir: Path | str, layout_id: str) -> tuple[Path, Path, Path]:
    """Validate artifact destination paths via `_checked_file` BEFORE creating any directories."""
    clean_id = _validate_layout_id(layout_id)
    base = Path(project_dir)
    if base.is_symlink() or base.is_junction() or base.resolve() != base:
        raise ValueError("Unexpected project link")
    if base.exists() and not base.is_dir():
        raise ValueError("Unexpected project file")
    exp_root = base / "harness_exports"
    carto_dir = exp_root / "cartography"
    for d in (exp_root, carto_dir):
        if d.is_symlink() or d.is_junction() or d.resolve() != d:
            raise ValueError("Unexpected project link")
        if d.exists() and not d.is_dir():
            raise ValueError("Unexpected project file")
    svg_path = _checked_file(carto_dir / f"{clean_id}.svg")
    png_path = _checked_file(carto_dir / f"{clean_id}.png")
    return carto_dir, svg_path, png_path


# ---------------------------------------------------------------------------
# SVG Vector Renderer (Illustrator-Editable Layered SVG + GB 45438 Metadata)
# ---------------------------------------------------------------------------
def _svg_poly_path_d(poly: Polygon, to_svg) -> str:
    parts: list[str] = []
    ext = [to_svg(x, y) for x, y in poly.exterior.coords]
    if len(ext) < 3:
        return ""
    parts.append("M " + " L ".join(f"{sx:.2f} {sy:.2f}" for sx, sy in ext) + " Z")
    for ring in poly.interiors:
        pts = [to_svg(x, y) for x, y in ring.coords]
        if len(pts) >= 3:
            parts.append("M " + " L ".join(f"{sx:.2f} {sy:.2f}" for sx, sy in pts) + " Z")
    return " ".join(parts)


def _svg_line_points(line: LineString, to_svg) -> str:
    return " ".join(f"{sx:.2f},{sy:.2f}" for sx, sy in (to_svg(x, y) for x, y in line.coords))


def _svg_arrowhead_polygon(x0: float, y0: float, x1: float, y1: float, *, size: float = 11.0) -> str:
    dx = x1 - x0
    dy = y1 - y0
    norm = math.hypot(dx, dy)
    if norm < 1e-6:
        return ""
    ux, uy = dx / norm, dy / norm
    px, py = -uy, ux
    tip = (x1, y1)
    left = (x1 - ux * size + px * (size * 0.48), y1 - uy * size + py * (size * 0.48))
    right = (x1 - ux * size - px * (size * 0.48), y1 - uy * size - py * (size * 0.48))
    return f"{tip[0]:.2f},{tip[1]:.2f} {left[0]:.2f},{left[1]:.2f} {right[0]:.2f},{right[1]:.2f}"


def _svg_pill_label(x: float, y: float, text: str, *, stroke: str, text_color: str = "#111827") -> str:
    clean = str(text or "").strip()[:36]
    if not clean:
        return ""
    # Approximate CJK + ASCII pill width
    est_w = max(44.0, sum(12.2 if ord(ch) > 127 else 6.8 for ch in clean) + 16.0)
    est_h = 22.0
    rx = max(_MAP_X0 + 4.0, min(_MAP_X1 - est_w - 4.0, x - est_w / 2.0))
    ry = max(_MAP_Y0 + 4.0, min(_MAP_Y1 - est_h - 4.0, y - est_h / 2.0))
    return (
        f'<g class="callout-pill">'
        f'<rect x="{rx:.2f}" y="{ry:.2f}" width="{est_w:.2f}" height="{est_h:.2f}" rx="4" '
        f'fill="#FFFFFF" fill-opacity="0.92" stroke="{stroke}" stroke-width="1.2"/>'
        f'<text x="{rx + est_w / 2.0:.2f}" y="{ry + 14.8:.2f}" text-anchor="middle" '
        f'font-size="11.5" font-weight="600" fill="{text_color}">{_xml_esc(clean)}</text>'
        f"</g>"
    )


def _render_layered_svg(
    *,
    diagram_kind: str,
    title: str,
    crs_label: str,
    scale_denom: int,
    origin: str,
    project_id: str | None,
    layout_id: str,
    viewport: tuple[float, float, float, float],
    basemap_entities: dict[str, list[_GroundedEntity]],
    compiled_axes: list[dict[str, Any]],
    compiled_cores: list[dict[str, Any]],
    compiled_clusters: list[dict[str, Any]],
    compiled_corridors: list[dict[str, Any]],
    compiled_gateways: list[dict[str, Any]],
    compiled_actions: list[dict[str, Any]],
    legend_entries: list[tuple[str, str, str, str]],
) -> tuple[bytes, dict[str, Any]]:
    """Build XML-verified Illustrator-editable layered SVG with exact 1:1 metric transform."""
    vminx, vminy, vmaxx, vmaxy = viewport
    view_w = vmaxx - vminx
    view_h = vmaxy - vminy
    scale_x = _MAP_W / view_w
    scale_y = _MAP_H / view_h
    px_per_m = scale_x  # Equal to scale_y by viewport construction

    def to_svg(mx: float, my: float) -> tuple[float, float]:
        return (_MAP_X0 + (mx - vminx) * px_per_m, _MAP_Y1 - (my - vminy) * px_per_m)

    kind_spec = DIAGRAM_KIND_SPECS[diagram_kind]
    accent = kind_spec["accent"]
    explicit_short = GB45438_EXPLICIT_SHORT if origin in ("ai", "ai_edited") else GB45438_HUMAN_SHORT

    # 1. basemap_boundary (plus subtle parcels underneath)
    boundary_els: list[str] = []
    for ent in basemap_entities["parcels"]:
        for poly in _iter_poly_parts(ent.geom_proj):
            d = _svg_poly_path_d(poly, to_svg)
            if d:
                boundary_els.append(
                    f'<path d="{d}" fill="{BASEMAP_PALETTE["parcels_fill"]}" '
                    f'stroke="{BASEMAP_PALETTE["parcels_stroke"]}" stroke-width="0.9" '
                    f'stroke-dasharray="4 3" fill-rule="evenodd" data-ref="{_xml_esc(ent.canonical_id)}"/>'
                )
    for ent in basemap_entities["boundary"]:
        for poly in _iter_poly_parts(ent.geom_proj):
            d = _svg_poly_path_d(poly, to_svg)
            if d:
                boundary_els.append(
                    f'<path d="{d}" fill="none" stroke="{BASEMAP_PALETTE["boundary"]}" '
                    f'stroke-width="2.4" stroke-dasharray="10 5" data-ref="{_xml_esc(ent.canonical_id)}"/>'
                )

    # 2. basemap_water
    water_els: list[str] = []
    for ent in basemap_entities["water"]:
        for poly in _iter_poly_parts(ent.geom_proj):
            d = _svg_poly_path_d(poly, to_svg)
            if d:
                water_els.append(
                    f'<path d="{d}" fill="{BASEMAP_PALETTE["water_fill"]}" '
                    f'stroke="{BASEMAP_PALETTE["water_stroke"]}" stroke-width="1.0" '
                    f'fill-rule="evenodd" data-ref="{_xml_esc(ent.canonical_id)}"/>'
                )
        for ln in _iter_line_parts(ent.geom_proj):
            water_els.append(
                f'<polyline points="{_svg_line_points(ln, to_svg)}" fill="none" '
                f'stroke="{BASEMAP_PALETTE["water_fill"]}" stroke-width="6.0" '
                f'stroke-linecap="round" stroke-linejoin="round" data-ref="{_xml_esc(ent.canonical_id)}"/>'
            )

    # 3. basemap_buildings
    bldg_els: list[str] = []
    for ent in basemap_entities["buildings"]:
        for poly in _iter_poly_parts(ent.geom_proj):
            d = _svg_poly_path_d(poly, to_svg)
            if d:
                bldg_els.append(
                    f'<path d="{d}" fill="{BASEMAP_PALETTE["buildings_fill"]}" '
                    f'stroke="{BASEMAP_PALETTE["buildings_stroke"]}" stroke-width="0.8" '
                    f'fill-rule="evenodd" data-ref="{_xml_esc(ent.canonical_id)}"/>'
                )

    # 4. basemap_roads
    road_els: list[str] = []
    for ent in basemap_entities["roads"]:
        for ln in _iter_line_parts(ent.geom_proj):
            road_els.append(
                f'<polyline points="{_svg_line_points(ln, to_svg)}" fill="none" '
                f'stroke="{BASEMAP_PALETTE["roads"]}" stroke-width="3.2" '
                f'stroke-linecap="round" stroke-linejoin="round" data-ref="{_xml_esc(ent.canonical_id)}"/>'
            )

    # 5. diagram_clusters
    cluster_els: list[str] = []
    for cl in compiled_clusters:
        color = cl["color"]
        for poly in _iter_poly_parts(cl["_geom"]):
            d = _svg_poly_path_d(poly, to_svg)
            if d:
                cluster_els.append(
                    f'<path d="{d}" fill="{color}" fill-opacity="0.14" stroke="{color}" '
                    f'stroke-width="2.0" stroke-dasharray="8 5" fill-rule="evenodd" '
                    f'data-id="{_xml_esc(cl["id"])}"/>'
                )
        cx, cy = to_svg(cl["centroid_xy"][0], cl["centroid_xy"][1])
        cluster_els.append(_svg_pill_label(cx, cy - 18.0, cl["label"], stroke=color, text_color=color))

    # 6. diagram_actions
    action_els: list[str] = []
    for act in compiled_actions:
        fill = act["fill"]
        stroke = act["stroke"]
        for poly in _iter_poly_parts(act["_geom"]):
            d = _svg_poly_path_d(poly, to_svg)
            if d:
                action_els.append(
                    f'<path d="{d}" fill="{fill}" fill-opacity="0.82" stroke="{stroke}" '
                    f'stroke-width="1.6" fill-rule="evenodd" '
                    f'data-ref="{_xml_esc(act["ref"])}" data-action="{_xml_esc(act["action"])}"/>'
                )
        ax_pt, ay_pt = to_svg(act["anchor_xy"][0], act["anchor_xy"][1])
        tag_txt = act.get("label") or act["action_label_zh"]
        action_els.append(_svg_pill_label(ax_pt, ay_pt, tag_txt, stroke=stroke, text_color=stroke))

    # 7. diagram_axes
    axis_els: list[str] = []
    for ax_item in compiled_axes:
        color = ax_item["color"]
        ribbon_px = ax_item["ribbon_px"]
        core_px = ax_item["core_px"]
        ln: LineString = ax_item["_geom"]
        pts_str = _svg_line_points(ln, to_svg)
        axis_els.append(
            f'<polyline points="{pts_str}" fill="none" stroke="{color}" stroke-opacity="0.28" '
            f'stroke-width="{ribbon_px:.1f}" stroke-linecap="round" stroke-linejoin="round" '
            f'data-id="{_xml_esc(ax_item["id"])}"/>'
        )
        axis_els.append(
            f'<polyline points="{pts_str}" fill="none" stroke="{color}" stroke-opacity="0.95" '
            f'stroke-width="{core_px:.1f}" stroke-dasharray="10 5" stroke-linecap="round" '
            f'stroke-linejoin="round"/>'
        )
        coords = list(ln.coords)
        if len(coords) >= 2:
            e0 = to_svg(coords[-2][0], coords[-2][1])
            e1 = to_svg(coords[-1][0], coords[-1][1])
            head_end = _svg_arrowhead_polygon(e0[0], e0[1], e1[0], e1[1], size=12.5)
            if head_end:
                axis_els.append(f'<polygon points="{head_end}" fill="{color}"/>')
            s0 = to_svg(coords[1][0], coords[1][1])
            s1 = to_svg(coords[0][0], coords[0][1])
            head_start = _svg_arrowhead_polygon(s0[0], s0[1], s1[0], s1[1], size=11.0)
            if head_start:
                axis_els.append(f'<polygon points="{head_start}" fill="{color}"/>')
        mid = ln.interpolate(0.5, normalized=True)
        mx_svg, my_svg = to_svg(float(mid.x), float(mid.y))
        axis_els.append(_svg_pill_label(mx_svg, my_svg - 16.0, ax_item["label"], stroke=color, text_color=color))

    # 8. diagram_corridors
    corridor_els: list[str] = []
    for cor in compiled_corridors:
        color = cor["color"]
        if cor["kind"] == "view":
            for poly in _iter_poly_parts(cor["_geom"]):
                d = _svg_poly_path_d(poly, to_svg)
                if d:
                    corridor_els.append(
                        f'<path d="{d}" fill="{color}" fill-opacity="0.18" stroke="{color}" '
                        f'stroke-width="1.6" stroke-dasharray="6 4" data-id="{_xml_esc(cor["id"])}"/>'
                    )
            p0_svg = to_svg(cor["from_xy"][0], cor["from_xy"][1])
            p1_svg = to_svg(cor["to_xy"][0], cor["to_xy"][1])
            corridor_els.append(
                f'<line x1="{p0_svg[0]:.2f}" y1="{p0_svg[1]:.2f}" x2="{p1_svg[0]:.2f}" y2="{p1_svg[1]:.2f}" '
                f'stroke="{color}" stroke-width="2.2" stroke-dasharray="8 4"/>'
            )
            head = _svg_arrowhead_polygon(p0_svg[0], p0_svg[1], p1_svg[0], p1_svg[1], size=12.0)
            if head:
                corridor_els.append(f'<polygon points="{head}" fill="{color}"/>')
            corridor_els.append(
                f'<circle cx="{p0_svg[0]:.2f}" cy="{p0_svg[1]:.2f}" r="6.0" fill="#FFFFFF" '
                f'stroke="{color}" stroke-width="2.4"/>'
            )
            corridor_els.append(
                f'<circle cx="{p1_svg[0]:.2f}" cy="{p1_svg[1]:.2f}" r="5.0" fill="{color}" '
                f'stroke="#FFFFFF" stroke-width="1.6"/>'
            )
            lx = (p0_svg[0] + p1_svg[0]) / 2.0
            ly = (p0_svg[1] + p1_svg[1]) / 2.0
            corridor_els.append(_svg_pill_label(lx, ly - 14.0, cor["label"], stroke=color, text_color=color))
        else:
            ln = cor["_geom"]
            pts_str = _svg_line_points(ln, to_svg)
            corridor_els.append(
                f'<polyline points="{pts_str}" fill="none" stroke="{color}" stroke-opacity="0.28" '
                f'stroke-width="12.0" stroke-linecap="round" stroke-linejoin="round" '
                f'data-id="{_xml_esc(cor["id"])}"/>'
            )
            corridor_els.append(
                f'<polyline points="{pts_str}" fill="none" stroke="{color}" stroke-width="2.8" '
                f'stroke-dasharray="7 4" stroke-linecap="round" stroke-linejoin="round"/>'
            )
            mid = ln.interpolate(0.5, normalized=True)
            mx_svg, my_svg = to_svg(float(mid.x), float(mid.y))
            corridor_els.append(_svg_pill_label(mx_svg, my_svg - 15.0, cor["label"], stroke=color, text_color=color))

    # 9. diagram_cores
    core_els: list[str] = []
    for core in compiled_cores:
        color = core["color"]
        cx, cy = to_svg(core["center_xy"][0], core["center_xy"][1])
        r_px = max(14.0, min(68.0, core["radius_m"] * px_per_m))
        core_els.append(
            f'<g data-id="{_xml_esc(core["id"])}" data-ref="{_xml_esc(core["source_ref"])}">'
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_px:.2f}" fill="{color}" fill-opacity="0.16" '
            f'stroke="{color}" stroke-width="1.8"/>'
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r_px * 0.62:.2f}" fill="none" '
            f'stroke="{color}" stroke-width="1.5" stroke-dasharray="5 3"/>'
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="5.5" fill="{color}" stroke="#FFFFFF" stroke-width="1.8"/>'
            f"</g>"
        )
        core_els.append(_svg_pill_label(cx, cy + r_px + 14.0, core["label"], stroke=color, text_color="#111827"))

    # 10. diagram_gateways
    gateway_els: list[str] = []
    for gw in compiled_gateways:
        color = gw["color"]
        gx, gy = to_svg(gw["point_xy"][0], gw["point_xy"][1])
        ang = math.radians(gw["bearing_deg"])
        # SVG Y points downward, metric Y points upward -> negate sin
        ux, uy = math.cos(ang), -math.sin(ang)
        px, py = -uy, ux
        # Double chevron pointing into the site
        p_tip = (gx + ux * 11.0, gy + uy * 11.0)
        p_l = (gx - ux * 6.0 + px * 8.0, gy - uy * 6.0 + py * 8.0)
        p_r = (gx - ux * 6.0 - px * 8.0, gy - uy * 6.0 - py * 8.0)
        p_tail = (gx - ux * 2.0, gy - uy * 2.0)
        poly_pts = (
            f"{p_tip[0]:.2f},{p_tip[1]:.2f} {p_l[0]:.2f},{p_l[1]:.2f} "
            f"{p_tail[0]:.2f},{p_tail[1]:.2f} {p_r[0]:.2f},{p_r[1]:.2f}"
        )
        gateway_els.append(
            f'<g data-id="{_xml_esc(gw["id"])}" data-ref="{_xml_esc(gw["source_ref"])}">'
            f'<circle cx="{gx:.2f}" cy="{gy:.2f}" r="11.0" fill="#FFFFFF" fill-opacity="0.92" '
            f'stroke="{color}" stroke-width="1.8"/>'
            f'<polygon points="{poly_pts}" fill="{color}"/>'
            f"</g>"
        )
        gateway_els.append(_svg_pill_label(gx, gy - 20.0, gw["label"], stroke=color, text_color=color))

    # 11. diagram_legend (Right architectural sidebar)
    legend_els: list[str] = [
        f'<rect x="{_SIDE_X0:.1f}" y="{_MAP_Y0:.1f}" width="{_SIDE_W:.1f}" height="{_MAP_H:.1f}" rx="8" '
        f'fill="#FFFFFF" stroke="#CBD5E1" stroke-width="1.2"/>',
        f'<text x="{_SIDE_X0 + 18:.1f}" y="{_MAP_Y0 + 30:.1f}" font-size="14" font-weight="700" '
        f'fill="#0F172A">图例 · LEGEND</text>',
        f'<line x1="{_SIDE_X0 + 18:.1f}" y1="{_MAP_Y0 + 42:.1f}" x2="{_SIDE_X0 + _SIDE_W - 18:.1f}" '
        f'y2="{_MAP_Y0 + 42:.1f}" stroke="#E2E8F0" stroke-width="1"/>',
    ]
    ly_cur = _MAP_Y0 + 64.0
    for kind_sym, fill_c, stroke_c, lbl in legend_entries[:18]:
        sx = _SIDE_X0 + 20.0
        if kind_sym == "line":
            legend_els.append(
                f'<line x1="{sx:.1f}" y1="{ly_cur - 4:.1f}" x2="{sx + 28:.1f}" y2="{ly_cur - 4:.1f}" '
                f'stroke="{stroke_c}" stroke-width="3.2" stroke-linecap="round"/>'
            )
        elif kind_sym == "circle":
            legend_els.append(
                f'<circle cx="{sx + 14:.1f}" cy="{ly_cur - 4:.1f}" r="7.0" fill="{fill_c}" '
                f'fill-opacity="0.22" stroke="{stroke_c}" stroke-width="1.8"/>'
                f'<circle cx="{sx + 14:.1f}" cy="{ly_cur - 4:.1f}" r="2.6" fill="{stroke_c}"/>'
            )
        elif kind_sym == "dashed_box":
            legend_els.append(
                f'<rect x="{sx:.1f}" y="{ly_cur - 11:.1f}" width="28" height="14" rx="3" '
                f'fill="{fill_c}" fill-opacity="0.18" stroke="{stroke_c}" stroke-width="1.6" stroke-dasharray="4 2"/>'
            )
        else:
            legend_els.append(
                f'<rect x="{sx:.1f}" y="{ly_cur - 11:.1f}" width="28" height="14" rx="2.5" '
                f'fill="{fill_c}" stroke="{stroke_c}" stroke-width="1.2"/>'
            )
        legend_els.append(
            f'<text x="{sx + 38:.1f}" y="{ly_cur:.1f}" font-size="11.5" fill="#334155">{_xml_esc(lbl)}</text>'
        )
        ly_cur += 25.0

    # Cartographic metadata card at bottom of sidebar
    meta_y = _MAP_Y1 - 148.0
    legend_els.append(
        f'<line x1="{_SIDE_X0 + 18:.1f}" y1="{meta_y:.1f}" x2="{_SIDE_X0 + _SIDE_W - 18:.1f}" '
        f'y2="{meta_y:.1f}" stroke="#E2E8F0" stroke-width="1"/>'
    )
    meta_lines = [
        f"图件类型：{kind_spec['title_zh']}",
        f"标准比例尺：1:{scale_denom}（1:1 真实度量）",
        f"投影坐标系：{crs_label}",
        f"编绘引擎：{STRUCTURE_DIAGRAM_REV}",
        "零漂移校验：全部要素锚定实测底图实体",
        f"标识规范：{explicit_short}",
    ]
    for idx_m, m_line in enumerate(meta_lines):
        legend_els.append(
            f'<text x="{_SIDE_X0 + 18:.1f}" y="{meta_y + 22 + idx_m * 19:.1f}" '
            f'font-size="10.5" fill="#475569">{_xml_esc(m_line)}</text>'
        )

    # North arrow + Metric scale bar inside map chrome
    na_x = _MAP_X1 - 36.0
    na_y = _MAP_Y0 + 52.0
    bar_m = _select_scale_bar_m(view_w)
    bar_px = bar_m * px_per_m
    sb_x0 = _MAP_X0 + 24.0
    sb_y0 = _MAP_Y1 - 24.0
    sb_label = f"{bar_m} m" if bar_m < 1000 else f"{bar_m / 1000:.1f} km"

    # Build GB 45438-2025 metadata payload for SVG <metadata>
    svg_body = (
        f'<rect x="0" y="0" width="{_SVG_W:.0f}" height="{_SVG_H:.0f}" fill="#F8FAFC"/>'
        # Header
        f'<g id="map_header">'
        f'<rect x="36" y="18" width="1328" height="58" rx="8" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="1.2"/>'
        f'<rect x="36" y="18" width="7" height="58" rx="3" fill="{accent}"/>'
        f'<text x="58" y="45" font-size="19" font-weight="700" fill="#0F172A">{_xml_esc(title)}</text>'
        f'<text x="58" y="65" font-size="11.5" fill="#64748B">'
        f'{_xml_esc(kind_spec["title_zh"])} · {_xml_esc(kind_spec["subtitle_en"])} · '
        f'比例尺 1:{scale_denom} · 坐标系 {_xml_esc(crs_label)}</text>'
        f'<text x="1346" y="52" text-anchor="end" font-size="12" font-weight="600" fill="{accent}">'
        f'1:{scale_denom}</text>'
        f"</g>"
        # Map canvas frame background
        f'<rect x="{_MAP_X0:.1f}" y="{_MAP_Y0:.1f}" width="{_MAP_W:.1f}" height="{_MAP_H:.1f}" '
        f'fill="#FFFFFF" stroke="#CBD5E1" stroke-width="1.2"/>'
        # Clipped map semantic layers (ALL 10 map layers + 11th legend layer)
        f'<g id="basemap_boundary" inkscape:groupmode="layer" clip-path="url(#map_canvas_clip)">'
        f'{"".join(boundary_els)}</g>'
        f'<g id="basemap_water" inkscape:groupmode="layer" clip-path="url(#map_canvas_clip)">'
        f'{"".join(water_els)}</g>'
        f'<g id="basemap_buildings" inkscape:groupmode="layer" clip-path="url(#map_canvas_clip)">'
        f'{"".join(bldg_els)}</g>'
        f'<g id="basemap_roads" inkscape:groupmode="layer" clip-path="url(#map_canvas_clip)">'
        f'{"".join(road_els)}</g>'
        f'<g id="diagram_clusters" inkscape:groupmode="layer" clip-path="url(#map_canvas_clip)">'
        f'{"".join(cluster_els)}</g>'
        f'<g id="diagram_actions" inkscape:groupmode="layer" clip-path="url(#map_canvas_clip)">'
        f'{"".join(action_els)}</g>'
        f'<g id="diagram_axes" inkscape:groupmode="layer" clip-path="url(#map_canvas_clip)">'
        f'{"".join(axis_els)}</g>'
        f'<g id="diagram_corridors" inkscape:groupmode="layer" clip-path="url(#map_canvas_clip)">'
        f'{"".join(corridor_els)}</g>'
        f'<g id="diagram_cores" inkscape:groupmode="layer" clip-path="url(#map_canvas_clip)">'
        f'{"".join(core_els)}</g>'
        f'<g id="diagram_gateways" inkscape:groupmode="layer" clip-path="url(#map_canvas_clip)">'
        f'{"".join(gateway_els)}</g>'
        f'<g id="diagram_legend" inkscape:groupmode="layer">{"".join(legend_els)}</g>'
        # North arrow, scale bar & GB 45438 explicit footer
        f'<g id="map_chrome">'
        f'<rect x="{_MAP_X0:.1f}" y="{_MAP_Y0:.1f}" width="{_MAP_W:.1f}" height="{_MAP_H:.1f}" '
        f'fill="none" stroke="#94A3B8" stroke-width="1.2"/>'
        f'<g id="north_arrow">'
        f'<circle cx="{na_x:.1f}" cy="{na_y:.1f}" r="20" fill="#FFFFFF" fill-opacity="0.92" '
        f'stroke="#CBD5E1" stroke-width="1.2"/>'
        f'<polygon points="{na_x:.1f},{na_y - 14:.1f} {na_x - 6:.1f},{na_y + 6:.1f} '
        f'{na_x:.1f},{na_y + 1:.1f}" fill="#0F172A"/>'
        f'<polygon points="{na_x:.1f},{na_y - 14:.1f} {na_x + 6:.1f},{na_y + 6:.1f} '
        f'{na_x:.1f},{na_y + 1:.1f}" fill="#94A3B8"/>'
        f'<text x="{na_x:.1f}" y="{na_y + 16:.1f}" text-anchor="middle" font-size="9.5" '
        f'font-weight="700" fill="#0F172A">N</text>'
        f"</g>"
        f'<g id="scale_bar">'
        f'<rect x="{sb_x0 - 10:.1f}" y="{sb_y0 - 24:.1f}" width="{bar_px + 20:.1f}" height="34" rx="4" '
        f'fill="#FFFFFF" fill-opacity="0.90" stroke="#CBD5E1" stroke-width="1.0"/>'
        f'<rect x="{sb_x0:.1f}" y="{sb_y0 - 4:.1f}" width="{bar_px / 2.0:.1f}" height="5" fill="#0F172A"/>'
        f'<rect x="{sb_x0 + bar_px / 2.0:.1f}" y="{sb_y0 - 4:.1f}" width="{bar_px / 2.0:.1f}" height="5" '
        f'fill="#FFFFFF" stroke="#0F172A" stroke-width="1.0"/>'
        f'<text x="{sb_x0:.1f}" y="{sb_y0 - 9:.1f}" font-size="9.5" fill="#0F172A">0</text>'
        f'<text x="{sb_x0 + bar_px:.1f}" y="{sb_y0 - 9:.1f}" text-anchor="end" font-size="9.5" '
        f'font-weight="700" fill="#0F172A">{_xml_esc(sb_label)}</text>'
        f"</g>"
        f'<text x="36" y="874" font-size="10.5" fill="#475569">'
        f'{_xml_esc(explicit_short)} · {_xml_esc(GB45438_STANDARD)} · '
        f'Layout ID: {_xml_esc(layout_id)} · 仅供城市设计方案研究参考</text>'
        f'<text x="1364" y="874" text-anchor="end" font-size="10.5" fill="#64748B">'
        f'UltimateDESIGN Cartography ({_xml_esc(STRUCTURE_DIAGRAM_REV)})</text>'
        f"</g>"
    )

    gb_svg_meta = build_gb45438_metadata(
        origin=origin,
        content_type="vector_svg",
        content_text=svg_body,
        provider="UltimateDESIGN-Harness-Cartography",
        model_name=STRUCTURE_DIAGRAM_REV,
        project_id=project_id,
    )
    xmp_packet = build_gb45438_xmp_packet(gb_svg_meta)

    svg_doc = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
        f'width="{_SVG_W:.0f}" height="{_SVG_H:.0f}" viewBox="0 0 {_SVG_W:.0f} {_SVG_H:.0f}" '
        f'font-family="Microsoft YaHei, SimHei, PingFang SC, Noto Sans CJK SC, sans-serif" '
        f'data-operator-rev="{_xml_esc(STRUCTURE_DIAGRAM_REV)}" '
        f'data-diagram-kind="{_xml_esc(diagram_kind)}" '
        f'data-crs="{_xml_esc(crs_label)}" '
        f'data-scale-denominator="{scale_denom}" '
        f'data-scale-x="{scale_x:.10f}" '
        f'data-scale-y="{scale_y:.10f}" '
        f'data-bounds-metric="{vminx:.3f},{vminy:.3f},{vmaxx:.3f},{vmaxy:.3f}">'
        f'<metadata id="gb45438_metadata">{xmp_packet}</metadata>'
        f'<defs>'
        f'<clipPath id="map_canvas_clip">'
        f'<rect x="{_MAP_X0:.1f}" y="{_MAP_Y0:.1f}" width="{_MAP_W:.1f}" height="{_MAP_H:.1f}"/>'
        f"</clipPath>"
        f"</defs>"
        f"{svg_body}"
        f"</svg>"
    )
    svg_bytes = svg_doc.encode("utf-8")
    # Strict XML roundtrip check before returning
    ET.fromstring(svg_bytes)
    return svg_bytes, gb_svg_meta


# ---------------------------------------------------------------------------
# 300 DPI PNG Renderer (Matplotlib Agg + GB 45438 Stamping)
# ---------------------------------------------------------------------------
def _plot_polygon_patch(ax, poly: Polygon, **kwargs: Any) -> None:
    if poly.is_empty or len(poly.exterior.coords) < 3:
        return
    if not poly.interiors:
        ax.add_patch(MplPolygon(list(poly.exterior.coords), closed=True, **kwargs))
        return
    # Enforce canonical opposite winding (CCW exterior, CW holes) so Matplotlib Agg
    # non-zero winding rule reliably punches out courtyard holes regardless of input winding.
    oriented = orient(poly, sign=1.0)
    verts: list[tuple[float, float]] = []
    codes: list[int] = []
    for ring in [oriented.exterior, *list(oriented.interiors)]:
        r_coords = list(ring.coords)
        if len(r_coords) < 3:
            continue
        verts.append((float(r_coords[0][0]), float(r_coords[0][1])))
        codes.append(MplPath.MOVETO)
        for pt in r_coords[1:-1]:
            verts.append((float(pt[0]), float(pt[1])))
            codes.append(MplPath.LINETO)
        verts.append((float(r_coords[0][0]), float(r_coords[0][1])))
        codes.append(MplPath.CLOSEPOLY)
    if verts:
        ax.add_patch(PathPatch(MplPath(verts, codes), **kwargs))


def _render_png_300dpi(
    *,
    diagram_kind: str,
    title: str,
    crs_label: str,
    scale_denom: int,
    origin: str,
    project_id: str | None,
    layout_id: str,
    viewport: tuple[float, float, float, float],
    basemap_entities: dict[str, list[_GroundedEntity]],
    compiled_axes: list[dict[str, Any]],
    compiled_cores: list[dict[str, Any]],
    compiled_clusters: list[dict[str, Any]],
    compiled_corridors: list[dict[str, Any]],
    compiled_gateways: list[dict[str, Any]],
    compiled_actions: list[dict[str, Any]],
    legend_entries: list[tuple[str, str, str, str]],
) -> tuple[bytes, int, int, dict[str, Any]]:
    """Render 300 DPI PNG on true 1:1 equal-aspect metric axes and stamp GB 45438-2025 metadata."""
    vminx, vminy, vmaxx, vmaxy = viewport
    view_w = vmaxx - vminx
    view_h = vmaxy - vminy
    kind_spec = DIAGRAM_KIND_SPECS[diagram_kind]
    accent = kind_spec["accent"]
    explicit_short = GB45438_EXPLICIT_SHORT if origin in ("ai", "ai_edited") else GB45438_HUMAN_SHORT

    dpi = 300
    fig = Figure(figsize=(2800 / dpi, 1800 / dpi), dpi=dpi, facecolor="#F8FAFC")
    FigureCanvasAgg(fig)
    try:
        ax = fig.add_axes([0.026, 0.072, 0.716, 0.824])
        ax_leg = fig.add_axes([0.756, 0.072, 0.218, 0.824])

        # Header
        fig.text(0.028, 0.962, title[:72], fontsize=12.5, fontweight="bold", color="#0F172A", va="top")
        fig.text(
            0.028,
            0.922,
            f"{kind_spec['title_zh']} · 比例尺 1:{scale_denom} · 坐标系 {crs_label}",
            fontsize=7.6,
            color="#64748B",
            va="top",
        )
        fig.text(0.972, 0.955, f"1:{scale_denom}", fontsize=10.0, fontweight="bold", color=accent, ha="right", va="top")

        # Map axis: strict 1:1 equal aspect ratio
        ax.set_facecolor("#FFFFFF")
        ax.set_aspect("equal", adjustable="box")
        ax.set_xlim(vminx, vmaxx)
        ax.set_ylim(vminy, vmaxy)
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_edgecolor("#94A3B8")
            sp.set_linewidth(0.9)

        # 1. Parcels + Boundary
        for ent in basemap_entities["parcels"]:
            for poly in _iter_poly_parts(ent.geom_proj):
                _plot_polygon_patch(
                    ax,
                    poly,
                    facecolor=BASEMAP_PALETTE["parcels_fill"],
                    edgecolor=BASEMAP_PALETTE["parcels_stroke"],
                    linewidth=0.6,
                    linestyle="--",
                    zorder=1,
                )
        for ent in basemap_entities["boundary"]:
            for poly in _iter_poly_parts(ent.geom_proj):
                _plot_polygon_patch(
                    ax,
                    poly,
                    facecolor="none",
                    edgecolor=BASEMAP_PALETTE["boundary"],
                    linewidth=1.6,
                    linestyle="--",
                    zorder=5,
                )

        # 2. Water
        for ent in basemap_entities["water"]:
            for poly in _iter_poly_parts(ent.geom_proj):
                _plot_polygon_patch(
                    ax,
                    poly,
                    facecolor=BASEMAP_PALETTE["water_fill"],
                    edgecolor=BASEMAP_PALETTE["water_stroke"],
                    linewidth=0.7,
                    zorder=2,
                )
            for ln in _iter_line_parts(ent.geom_proj):
                xs, ys = zip(*ln.coords)
                ax.plot(xs, ys, color=BASEMAP_PALETTE["water_fill"], linewidth=4.0, zorder=2)

        # 3. Buildings
        for ent in basemap_entities["buildings"]:
            for poly in _iter_poly_parts(ent.geom_proj):
                _plot_polygon_patch(
                    ax,
                    poly,
                    facecolor=BASEMAP_PALETTE["buildings_fill"],
                    edgecolor=BASEMAP_PALETTE["buildings_stroke"],
                    linewidth=0.6,
                    zorder=3,
                )

        # 4. Roads
        for ent in basemap_entities["roads"]:
            for ln in _iter_line_parts(ent.geom_proj):
                xs, ys = zip(*ln.coords)
                ax.plot(xs, ys, color=BASEMAP_PALETTE["roads"], linewidth=2.0, solid_capstyle="round", zorder=4)

        # 5. Clusters
        for cl in compiled_clusters:
            color = cl["color"]
            for poly in _iter_poly_parts(cl["_geom"]):
                _plot_polygon_patch(
                    ax,
                    poly,
                    facecolor=color,
                    edgecolor=color,
                    alpha=0.14,
                    linewidth=1.4,
                    linestyle="--",
                    zorder=6,
                )
            ax.text(
                cl["centroid_xy"][0],
                cl["centroid_xy"][1],
                cl["label"][:24],
                ha="center",
                va="center",
                fontsize=6.5,
                fontweight="bold",
                color=color,
                bbox={"facecolor": "#FFFFFF", "edgecolor": color, "alpha": 0.9, "pad": 1.6, "lw": 0.7},
                zorder=12,
            )

        # 6. Renewal Actions
        for act in compiled_actions:
            for poly in _iter_poly_parts(act["_geom"]):
                _plot_polygon_patch(
                    ax,
                    poly,
                    facecolor=act["fill"],
                    edgecolor=act["stroke"],
                    alpha=0.82,
                    linewidth=1.0,
                    zorder=7,
                )
            ax.text(
                act["anchor_xy"][0],
                act["anchor_xy"][1],
                (act.get("label") or act["action_label_zh"])[:18],
                ha="center",
                va="center",
                fontsize=6.0,
                fontweight="bold",
                color=act["stroke"],
                bbox={"facecolor": "#FFFFFF", "edgecolor": act["stroke"], "alpha": 0.88, "pad": 1.2, "lw": 0.6},
                zorder=12,
            )

        # 7. Axes
        for ax_item in compiled_axes:
            color = ax_item["color"]
            ln: LineString = ax_item["_geom"]
            xs, ys = zip(*ln.coords)
            ax.plot(xs, ys, color=color, alpha=0.28, linewidth=ax_item["ribbon_px"] * 0.65, solid_capstyle="round", zorder=8)
            ax.plot(xs, ys, color=color, alpha=0.95, linewidth=ax_item["core_px"] * 0.75, linestyle="--", zorder=9)
            coords = list(ln.coords)
            if len(coords) >= 2:
                ax.add_patch(
                    FancyArrowPatch(
                        coords[-2],
                        coords[-1],
                        arrowstyle="-|>",
                        mutation_scale=11,
                        color=color,
                        linewidth=1.2,
                        zorder=10,
                    )
                )
                ax.add_patch(
                    FancyArrowPatch(
                        coords[1],
                        coords[0],
                        arrowstyle="-|>",
                        mutation_scale=10,
                        color=color,
                        linewidth=1.1,
                        zorder=10,
                    )
                )
            mid = ln.interpolate(0.5, normalized=True)
            ax.text(
                float(mid.x),
                float(mid.y),
                ax_item["label"][:24],
                ha="center",
                va="bottom",
                fontsize=6.4,
                fontweight="bold",
                color=color,
                bbox={"facecolor": "#FFFFFF", "edgecolor": color, "alpha": 0.9, "pad": 1.5, "lw": 0.7},
                zorder=13,
            )

        # 8. Corridors
        for cor in compiled_corridors:
            color = cor["color"]
            if cor["kind"] == "view":
                for poly in _iter_poly_parts(cor["_geom"]):
                    _plot_polygon_patch(
                        ax,
                        poly,
                        facecolor=color,
                        edgecolor=color,
                        alpha=0.18,
                        linewidth=1.1,
                        linestyle="--",
                        zorder=8,
                    )
                p0 = cor["from_xy"]
                p1 = cor["to_xy"]
                ax.plot([p0[0], p1[0]], [p0[1], p1[1]], color=color, linewidth=1.5, linestyle="--", zorder=9)
                ax.add_patch(
                    FancyArrowPatch(p0, p1, arrowstyle="-|>", mutation_scale=11, color=color, linewidth=1.2, zorder=10)
                )
                ax.scatter([p0[0]], [p0[1]], facecolor="#FFFFFF", edgecolor=color, s=36, linewidths=1.5, zorder=11)
                ax.scatter([p1[0]], [p1[1]], facecolor=color, edgecolor="#FFFFFF", s=30, linewidths=1.0, zorder=11)
                ax.text(
                    (p0[0] + p1[0]) / 2.0,
                    (p0[1] + p1[1]) / 2.0,
                    cor["label"][:24],
                    ha="center",
                    va="bottom",
                    fontsize=6.2,
                    fontweight="bold",
                    color=color,
                    bbox={"facecolor": "#FFFFFF", "edgecolor": color, "alpha": 0.9, "pad": 1.4, "lw": 0.65},
                    zorder=13,
                )
            else:
                ln = cor["_geom"]
                xs, ys = zip(*ln.coords)
                ax.plot(xs, ys, color=color, alpha=0.28, linewidth=7.5, solid_capstyle="round", zorder=8)
                ax.plot(xs, ys, color=color, linewidth=1.8, linestyle="--", solid_capstyle="round", zorder=9)
                mid = ln.interpolate(0.5, normalized=True)
                ax.text(
                    float(mid.x),
                    float(mid.y),
                    cor["label"][:24],
                    ha="center",
                    va="bottom",
                    fontsize=6.2,
                    fontweight="bold",
                    color=color,
                    bbox={"facecolor": "#FFFFFF", "edgecolor": color, "alpha": 0.9, "pad": 1.4, "lw": 0.65},
                    zorder=13,
                )

        # 9. Cores
        for core in compiled_cores:
            color = core["color"]
            cx, cy = core["center_xy"]
            r_m = float(core["radius_m"])
            ax.add_patch(Circle((cx, cy), r_m, facecolor=color, edgecolor=color, alpha=0.16, linewidth=1.2, zorder=10))
            ax.add_patch(
                Circle((cx, cy), r_m * 0.62, facecolor="none", edgecolor=color, linewidth=1.0, linestyle="--", zorder=10)
            )
            ax.scatter([cx], [cy], facecolor=color, edgecolor="#FFFFFF", s=34, linewidths=1.2, zorder=11)
            ax.text(
                cx,
                cy - r_m * 1.15,
                core["label"][:24],
                ha="center",
                va="top",
                fontsize=6.3,
                fontweight="bold",
                color="#0F172A",
                bbox={"facecolor": "#FFFFFF", "edgecolor": color, "alpha": 0.92, "pad": 1.4, "lw": 0.7},
                zorder=13,
            )

        # 10. Gateways (bearing-rotated chevron inside white circle matching SVG)
        gw_r = max(view_w, view_h) * 0.014
        for gw in compiled_gateways:
            color = gw["color"]
            gx, gy = gw["point_xy"]
            ang = math.radians(gw["bearing_deg"])
            ux, uy = math.cos(ang), math.sin(ang)
            px, py = -uy, ux
            ax.add_patch(
                Circle((gx, gy), gw_r, facecolor="#FFFFFF", edgecolor=color, alpha=0.92, linewidth=1.2, zorder=11)
            )
            chev_pts = [
                (gx + ux * gw_r * 0.95, gy + uy * gw_r * 0.95),
                (gx - ux * gw_r * 0.55 + px * gw_r * 0.70, gy - uy * gw_r * 0.55 + py * gw_r * 0.70),
                (gx - ux * gw_r * 0.18, gy - uy * gw_r * 0.18),
                (gx - ux * gw_r * 0.55 - px * gw_r * 0.70, gy - uy * gw_r * 0.55 - py * gw_r * 0.70),
            ]
            ax.add_patch(MplPolygon(chev_pts, closed=True, facecolor=color, edgecolor="none", zorder=12))
            ax.text(
                gx,
                gy + gw_r * 1.45,
                gw["label"][:20],
                ha="center",
                va="bottom",
                fontsize=6.0,
                fontweight="bold",
                color=color,
                bbox={"facecolor": "#FFFFFF", "edgecolor": color, "alpha": 0.92, "pad": 1.2, "lw": 0.65},
                zorder=13,
            )

        # North arrow
        ax.annotate(
            "N",
            xy=(0.958, 0.948),
            xytext=(0.958, 0.865),
            xycoords="axes fraction",
            textcoords="axes fraction",
            ha="center",
            va="center",
            fontsize=7.8,
            fontweight="bold",
            color="#0F172A",
            arrowprops={"arrowstyle": "-|>", "color": "#0F172A", "lw": 1.4},
            zorder=15,
        )

        # Metric scale bar
        bar_m = _select_scale_bar_m(view_w)
        sb_x0 = vminx + view_w * 0.03
        sb_y0 = vminy + view_h * 0.04
        ax.plot([sb_x0, sb_x0 + bar_m], [sb_y0, sb_y0], color="#0F172A", linewidth=2.2, zorder=15)
        tick_h = view_h * 0.012
        ax.plot([sb_x0, sb_x0], [sb_y0 - tick_h, sb_y0 + tick_h], color="#0F172A", linewidth=1.2, zorder=15)
        ax.plot(
            [sb_x0 + bar_m, sb_x0 + bar_m], [sb_y0 - tick_h, sb_y0 + tick_h], color="#0F172A", linewidth=1.2, zorder=15
        )
        sb_label = f"{bar_m} m" if bar_m < 1000 else f"{bar_m / 1000:.1f} km"
        ax.text(
            sb_x0 + bar_m / 2.0,
            sb_y0 + view_h * 0.018,
            sb_label,
            ha="center",
            va="bottom",
            fontsize=6.4,
            fontweight="bold",
            color="#0F172A",
            bbox={"facecolor": "#FFFFFF", "edgecolor": "#CBD5E1", "alpha": 0.88, "pad": 1.2, "lw": 0.6},
            zorder=15,
        )

        # Right sidebar legend
        ax_leg.set_facecolor("#FFFFFF")
        ax_leg.set_xlim(0, 1)
        ax_leg.set_ylim(0, 1)
        ax_leg.set_xticks([])
        ax_leg.set_yticks([])
        for sp in ax_leg.spines.values():
            sp.set_edgecolor("#CBD5E1")
            sp.set_linewidth(0.9)

        ax_leg.text(0.06, 0.955, "图例 · LEGEND", fontsize=8.5, fontweight="bold", color="#0F172A", va="top")
        ax_leg.plot([0.06, 0.94], [0.915, 0.915], color="#E2E8F0", linewidth=0.8)

        y_cur = 0.88
        for kind_sym, fill_c, stroke_c, lbl in legend_entries[:16]:
            if kind_sym == "line":
                ax_leg.plot([0.06, 0.17], [y_cur - 0.012, y_cur - 0.012], color=stroke_c, linewidth=2.2)
            elif kind_sym == "circle":
                ax_leg.scatter([0.115], [y_cur - 0.012], facecolor=fill_c, edgecolor=stroke_c, s=36, linewidths=1.2)
            else:
                ax_leg.add_patch(
                    FancyBboxPatch(
                        (0.06, y_cur - 0.026),
                        0.11,
                        0.026,
                        boxstyle="round,pad=0.003",
                        facecolor=fill_c if fill_c != "none" else "#FFFFFF",
                        edgecolor=stroke_c,
                        linewidth=0.9,
                    )
                )
            ax_leg.text(0.21, y_cur - 0.012, lbl[:24], fontsize=6.6, color="#334155", va="center")
            y_cur -= 0.042

        ax_leg.plot([0.06, 0.94], [0.215, 0.215], color="#E2E8F0", linewidth=0.8)
        footer_notes = [
            f"比例尺：1:{scale_denom}",
            f"坐标系：{crs_label}",
            f"版本：{STRUCTURE_DIAGRAM_REV}",
            "零漂移：全要素实测底图锚定",
            explicit_short,
        ]
        for idx_f, txt in enumerate(footer_notes):
            ax_leg.text(0.06, 0.185 - idx_f * 0.036, txt[:34], fontsize=6.0, color="#475569", va="top")

        # Bottom explicit GB 45438 footer
        fig.text(
            0.026,
            0.028,
            f"{explicit_short} · {GB45438_STANDARD} · Layout ID: {layout_id} · 仅供城市设计方案研究参考",
            fontsize=6.5,
            color="#475569",
        )
        fig.text(
            0.974,
            0.028,
            f"UltimateDESIGN Cartography ({STRUCTURE_DIAGRAM_REV})",
            fontsize=6.5,
            color="#64748B",
            ha="right",
        )

        buf = BytesIO()
        fig.savefig(buf, format="png", dpi=dpi, facecolor=fig.get_facecolor())
        raw_png = buf.getvalue()
    finally:
        fig.clf()

    gb_meta = build_gb45438_metadata(
        origin=origin,
        content_type="image",
        content_bytes=raw_png,
        provider="UltimateDESIGN-Harness-Cartography",
        model_name=STRUCTURE_DIAGRAM_REV,
        project_id=project_id,
    )
    stamped_png = stamp_png_gb45438(raw_png, gb_meta)
    with Image.open(BytesIO(stamped_png)) as im:
        width_px, height_px = im.size
    return stamped_png, int(width_px), int(height_px), gb_meta


# ---------------------------------------------------------------------------
# Main Zero-Drift Compiler
# ---------------------------------------------------------------------------
def compile_spatial_structure_diagram(
    *,
    diagram_kind: str,
    title: str,
    spec: dict[str, Any],
    basemap: dict[str, Any],
    project_dir: Path | str | None = None,
    project_id: str | None = None,
    layout_id: str | None = None,
    strict_refs: bool = True,
    scale_denominator: int | None = None,
    origin: str = "ai",
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
    write_artifacts: bool = True,
) -> dict[str, Any]:
    """Compile a zero-drift georeferenced vector spatial structure diagram (SVG + 300 DPI PNG + GeoJSON).

    Raises:
        ContractError: If `spec` contains ANY raw coordinate/geometry keys or coordinate arrays.
        ValueError: If `diagram_kind`, `origin`, `scale_denominator`, renewal `action`, or
            artifact destination path is invalid.
    """
    # 1. C2 Hard Guard FIRST: immediately reject raw coordinate injections before any geometry/disk work
    assert_semantic_spec_no_raw_coords(spec)

    if not isinstance(diagram_kind, str) or diagram_kind.strip().lower() not in DIAGRAM_KIND_SPECS:
        raise ValueError(f"INVALID_DIAGRAM_KIND: 不支持的图件类型 {diagram_kind!r}，支持 {ALLOWED_DIAGRAM_KINDS}")
    clean_kind = diagram_kind.strip().lower()
    kind_spec = DIAGRAM_KIND_SPECS[clean_kind]

    if not isinstance(origin, str) or origin.strip().lower() not in ALLOWED_ORIGINS:
        raise ValueError(f"INVALID_ORIGIN: 不支持的生成来源 {origin!r}")
    clean_origin = origin.strip().lower()

    if scale_denominator is not None:
        if isinstance(scale_denominator, bool) or not isinstance(scale_denominator, int) or scale_denominator not in SCALE_LADDER:
            raise ValueError(f"INVALID_SCALE_DENOMINATOR: 比例尺分母必须属于 {SCALE_LADDER}: {scale_denominator!r}")

    norm_crs = _normalize_analysis_crs(analysis_crs)
    clean_layout_id = _validate_layout_id(layout_id)
    clean_title = (_clean_text(title, max_len=120) if title is not None else "") or kind_spec["title_zh"]
    clean_pid = str(project_id).strip()[:128] if project_id is not None and str(project_id).strip() else None

    # Validate artifact path upfront (BEFORE mkdir) if caller requested disk persistence
    validated_paths: tuple[Path, Path, Path] | None = None
    if write_artifacts and project_dir is not None:
        validated_paths = _validate_artifact_paths(project_dir, clean_layout_id)

    # Validate semantic element collections & renewal actions upfront
    spec_sections = ("axes", "cores", "clusters", "corridors", "gateways", "action_assignments")
    section_lists: dict[str, list[dict[str, Any]]] = {}
    for sec in spec_sections:
        raw_sec = spec.get(sec)
        if raw_sec is None:
            section_lists[sec] = []
        elif isinstance(raw_sec, list):
            for idx, item in enumerate(raw_sec):
                if not isinstance(item, dict):
                    raise ValueError(f"spec.{sec}[{idx}] 必须为字典对象。")
            section_lists[sec] = raw_sec
        else:
            raise ValueError(f"spec.{sec} 必须为对象列表。")

    for idx, act_item in enumerate(section_lists["action_assignments"]):
        raw_action = act_item.get("action")
        if not isinstance(raw_action, str) or raw_action.strip().lower() not in RENEWAL_ACTION_SPECS:
            raise ValueError(
                f"INVALID_RENEWAL_ACTION: spec.action_assignments[{idx}].action={raw_action!r} "
                f"不在允许范围 {ALLOWED_RENEWAL_ACTIONS} 内。"
            )

    def _insufficient(
        reason_code: str,
        *,
        missing_inputs: list[str],
        unresolved_refs: list[str] | None = None,
        crs_dst: str | None = None,
        basemap_summary: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        return {
            "operator_rev": STRUCTURE_DIAGRAM_REV,
            "status": "insufficient_data",
            "reason_code": reason_code,
            "diagram_kind": clean_kind,
            "diagram_kind_label_zh": kind_spec["title_zh"],
            "title": clean_title,
            "layout_id": clean_layout_id,
            "project_id": clean_pid,
            "origin": clean_origin,
            "source_crs": crs,
            "analysis_crs": crs_dst,
            "scale_denominator": None,
            "scale_label": None,
            "metric_bounds": None,
            "zero_drift_verification": {
                "raw_coords_rejected": True,
                "all_elements_grounded": False,
                "max_anchor_drift_m": None,
                "resolved_ref_count": 0,
                "unresolved_ref_count": len(unresolved_refs or []),
                "resolved_refs": [],
            },
            "elements": {sec: [] for sec in spec_sections},
            "basemap_summary": basemap_summary or {
                "boundary_count": 0,
                "parcel_count": 0,
                "road_count": 0,
                "building_count": 0,
                "water_count": 0,
                "anchor_count": 0,
                "indexed_ref_count": 0,
            },
            "svg_layers": list(REQUIRED_SVG_LAYERS),
            "svg_content": None,
            "svg_path": None,
            "png_path": None,
            "png_base64": None,
            "artifacts": None,
            "gb45438": None,
            "unresolved_refs": _dedup_list(unresolved_refs or []),
            "missing_inputs": _dedup_list(missing_inputs),
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    # 2. Extract & project grounded basemap onto ONE unified metric CRS plane
    raw_layers = _extract_basemap_layers(basemap)
    all_wgs_geoms = [g for items in raw_layers.values() for (_, _, _, g) in items]
    if not all_wgs_geoms:
        return _insufficient("MISSING_BASEMAP_GEOMETRIES", missing_inputs=["basemap"])

    plane = build_analysis_plane(all_wgs_geoms, crs=crs, analysis_crs=norm_crs)
    crs_label = plane.dst.to_string()

    basemap_entities: dict[str, list[_GroundedEntity]] = {k: [] for k in raw_layers}
    registry_by_layer: dict[str, dict[str, _GroundedEntity]] = {k: {} for k in raw_layers}
    registry_global: dict[str, _GroundedEntity] = {}
    registry_global_primary: set[str] = set()

    for layer_key, items in raw_layers.items():
        for canonical_id, aliases, display_name, wgs_geom in items:
            proj_geom = plane.project(wgs_geom)
            if not proj_geom.is_valid:
                proj_geom = make_valid(proj_geom)
            ent = _GroundedEntity(
                canonical_id=canonical_id,
                layer=layer_key,
                name=display_name,
                geom_wgs=wgs_geom,
                geom_proj=proj_geom,
            )
            basemap_entities[layer_key].append(ent)
            for idx_a, alias in enumerate(aliases):
                if alias not in registry_by_layer[layer_key]:
                    registry_by_layer[layer_key][alias] = ent
                if idx_a == 0:
                    registry_global[alias] = ent
                    registry_global_primary.add(alias)
                elif alias not in registry_global_primary and alias not in registry_global:
                    registry_global[alias] = ent

    basemap_summary = {
        "boundary_count": len(basemap_entities["boundary"]),
        "parcel_count": len(basemap_entities["parcels"]),
        "road_count": len(basemap_entities["roads"]),
        "building_count": len(basemap_entities["buildings"]),
        "water_count": len(basemap_entities["water"]),
        "anchor_count": len(basemap_entities["anchors"]),
        "indexed_ref_count": len(registry_global),
    }

    # Empty semantic spec -> C3 honest insufficient_data
    total_spec_items = sum(len(v) for v in section_lists.values())
    if total_spec_items == 0:
        return _insufficient(
            "EMPTY_DIAGRAM_SPEC",
            missing_inputs=["diagram_elements"],
            crs_dst=crs_label,
            basemap_summary=basemap_summary,
        )

    # Compute basemap metric bounds & site centroid for deterministic sizing/orientation
    all_proj_bm = [ent.geom_proj for ents in basemap_entities.values() for ent in ents]
    bm_union = unary_union(all_proj_bm)
    bm_minx, bm_miny, bm_maxx, bm_maxy = (float(v) for v in bm_union.bounds)
    bm_span = max(20.0, bm_maxx - bm_minx, bm_maxy - bm_miny)
    site_center = bm_union.centroid

    # Helper to resolve refs strictly from grounded basemap registry
    unresolved_refs: list[str] = []
    resolved_refs: list[str] = []

    def _lookup(ref: str, preferred_layers: tuple[str, ...] = ()) -> _GroundedEntity | None:
        for lk in preferred_layers:
            hit = registry_by_layer[lk].get(ref)
            if hit is not None:
                resolved_refs.append(ref)
                return hit
        hit = registry_global.get(ref)
        if hit is not None:
            resolved_refs.append(ref)
            return hit
        unresolved_refs.append(ref)
        return None

    # 3. Compile all 6 semantic element families strictly from projected basemap geometries
    compiled_axes: list[dict[str, Any]] = []
    compiled_cores: list[dict[str, Any]] = []
    compiled_clusters: list[dict[str, Any]] = []
    compiled_corridors: list[dict[str, Any]] = []
    compiled_gateways: list[dict[str, Any]] = []
    compiled_actions: list[dict[str, Any]] = []
    max_anchor_drift_m = 0.0

    # 3a. Axes
    for idx, item in enumerate(section_lists["axes"]):
        ax_id = _clean_text(item.get("id") or f"AX-{idx + 1}", max_len=64) or f"AX-{idx + 1}"
        label = _clean_text(item.get("label") or f"结构轴线 {idx + 1}", max_len=60) or f"结构轴线 {idx + 1}"
        style_key = str(item.get("style") or "primary").strip().lower()
        if style_key not in _AXIS_STYLES:
            style_key = "primary"
        st = _AXIS_STYLES[style_key]
        color = _clean_hex_color(item.get("color"), st["color"])

        road_refs = _extract_ref_list(item, "road_refs", "road_ref")
        other_refs = _extract_ref_list(
            item, "via_refs", "refs", "parcel_refs", "anchor_ids", "building_ids", "from_ref", "to_ref"
        )
        ordered_refs = road_refs + [r for r in other_refs if r not in road_refs]
        if not ordered_refs:
            unresolved_refs.append(f"{ax_id}:<missing_ref>")
            continue

        entities: list[_GroundedEntity] = []
        missing_here = False
        for r in ordered_refs:
            ent = _lookup(r, preferred_layers=("roads",) if r in road_refs else ())
            if ent is None:
                missing_here = True
            else:
                entities.append(ent)

        if (missing_here and strict_refs) or not entities:
            continue

        all_lines = all(e.geom_proj.geom_type in _LINE_KINDS for e in entities)
        if all_lines:
            parts: list[LineString] = []
            for e in entities:
                ln_parts = _iter_line_parts(e.geom_proj)
                if ln_parts:
                    parts.append(max(ln_parts, key=lambda ln: float(ln.length)))
            if not parts:
                continue
            raw_line = _chain_lines(parts)
            # Keep road endpoints strictly pinned
            smoothed = _chaikin_smooth_pinned(list(raw_line.coords), iterations=1) if len(raw_line.coords) >= 3 else list(raw_line.coords)
            axis_line = LineString(smoothed)
            d_start = float(Point(axis_line.coords[0]).distance(Point(raw_line.coords[0])))
            d_end = float(Point(axis_line.coords[-1]).distance(Point(raw_line.coords[-1])))
            max_anchor_drift_m = max(max_anchor_drift_m, d_start, d_end)
        else:
            if len(entities) < 2:
                if not missing_here:
                    unresolved_refs.append(f"{ax_id}:<requires_at_least_2_nonline_refs>")
                continue
            anchors = [_anchor_point(e.geom_proj) for e in entities]
            raw_pts = [(float(p.x), float(p.y)) for p in anchors]
            smoothed = _chaikin_smooth_pinned(raw_pts, iterations=2)
            axis_line = LineString(smoothed)
            d_start = float(Point(axis_line.coords[0]).distance(anchors[0]))
            d_end = float(Point(axis_line.coords[-1]).distance(anchors[-1]))
            max_anchor_drift_m = max(max_anchor_drift_m, d_start, d_end)

        compiled_axes.append({
            "id": ax_id,
            "label": label,
            "style": style_key,
            "color": color,
            "ribbon_px": float(st["ribbon_px"]),
            "core_px": float(st["core_px"]),
            "source_refs": [e.canonical_id for e in entities],
            "length_m": round(float(axis_line.length), 3),
            "start_xy": [round(float(axis_line.coords[0][0]), 4), round(float(axis_line.coords[0][1]), 4)],
            "end_xy": [round(float(axis_line.coords[-1][0]), 4), round(float(axis_line.coords[-1][1]), 4)],
            "_geom": axis_line,
        })

    # 3b. Cores
    for idx, item in enumerate(section_lists["cores"]):
        core_id = _clean_text(item.get("id") or f"CORE-{idx + 1}", max_len=64) or f"CORE-{idx + 1}"
        label = _clean_text(item.get("label") or f"核心节点 {idx + 1}", max_len=60) or f"核心节点 {idx + 1}"
        tier = str(item.get("tier") or "primary").strip().lower()
        if tier not in ("primary", "secondary"):
            tier = "primary"
        refs = _extract_ref_list(item, "ref", "parcel_ref", "anchor_id", "building_id", "road_ref", "target_ref")
        if not refs:
            unresolved_refs.append(f"{core_id}:<missing_ref>")
            continue
        ent = _lookup(refs[0])
        if ent is None:
            continue
        center = _anchor_point(ent.geom_proj)
        max_anchor_drift_m = max(max_anchor_drift_m, float(center.distance(ent.geom_proj)))
        default_r = max(18.0, min(120.0, bm_span * 0.055)) if tier == "primary" else max(12.0, min(80.0, bm_span * 0.038))
        radius_m = _parse_pos_float(item.get("radius_m"), f"cores[{idx}].radius_m", optional=True, exclusive_min=0.0)
        final_r = float(radius_m) if radius_m is not None else round(default_r, 2)
        color = _clean_hex_color(item.get("color"), "#DC2626" if tier == "primary" else "#2563EB")
        core_poly = center.buffer(final_r, quad_segs=24)
        compiled_cores.append({
            "id": core_id,
            "label": label,
            "tier": tier,
            "color": color,
            "source_ref": ent.canonical_id,
            "center_xy": [round(float(center.x), 4), round(float(center.y), 4)],
            "radius_m": round(final_r, 3),
            "_geom": core_poly,
        })

    # 3c. Clusters
    for idx, item in enumerate(section_lists["clusters"]):
        cl_id = _clean_text(item.get("id") or f"CL-{idx + 1}", max_len=64) or f"CL-{idx + 1}"
        label = _clean_text(item.get("label") or f"功能组团 {idx + 1}", max_len=60) or f"功能组团 {idx + 1}"
        m_refs = _extract_ref_list(item, "member_refs", "refs", "parcel_refs", "building_ids")
        if not m_refs:
            unresolved_refs.append(f"{cl_id}:<missing_member_refs>")
            continue
        members: list[_GroundedEntity] = []
        missing_here = False
        for r in m_refs:
            ent = _lookup(r)
            if ent is None:
                missing_here = True
            else:
                members.append(ent)
        if (missing_here and strict_refs) or not members:
            continue
        union_m = unary_union([e.geom_proj for e in members])
        buf_opt = _parse_pos_float(item.get("buffer_m"), f"clusters[{idx}].buffer_m", optional=True, min_val=0.0)
        pad_m = float(buf_opt) if buf_opt is not None else max(6.0, min(35.0, bm_span * 0.02))
        hull = union_m.convex_hull
        if hull.geom_type not in _POLY_KINDS and pad_m <= 0.0:
            raise ValueError(f"clusters[{idx}].buffer_m 必须大于 0 以包络点/线状要素。")
        halo = hull.buffer(pad_m, quad_segs=24, join_style=1) if pad_m > 0.0 else hull
        if halo.is_empty or halo.geom_type not in _POLY_KINDS:
            raise ValueError(f"clusters[{idx}].buffer_m 必须大于 0 以包络点/线状要素。")
        if not halo.is_valid:
            halo = make_valid(halo)
        c_pt = _anchor_point(halo)
        color = _clean_hex_color(item.get("color"), _CLUSTER_PALETTE[idx % len(_CLUSTER_PALETTE)])
        compiled_clusters.append({
            "id": cl_id,
            "label": label,
            "color": color,
            "member_refs": [e.canonical_id for e in members],
            "buffer_m": round(pad_m, 2),
            "area_m2": round(float(halo.area), 2),
            "centroid_xy": [round(float(c_pt.x), 4), round(float(c_pt.y), 4)],
            "_geom": halo,
        })

    # 3d. Corridors (view sightline fan OR slow_loop mobility trail)
    for idx, item in enumerate(section_lists["corridors"]):
        cor_id = _clean_text(item.get("id") or f"COR-{idx + 1}", max_len=64) or f"COR-{idx + 1}"
        label = _clean_text(item.get("label") or f"空间通廊 {idx + 1}", max_len=60) or f"空间通廊 {idx + 1}"
        default_cor_kind = "slow_loop" if clean_kind == "slow_mobility_loop" else "view"
        cor_kind = str(item.get("kind") or default_cor_kind).strip().lower()
        if cor_kind not in ("view", "slow_loop"):
            raise ValueError(f"INVALID_CORRIDOR_KIND: corridors[{idx}].kind={cor_kind!r} 仅支持 'view' 或 'slow_loop'")

        if cor_kind == "view":
            from_refs = _extract_ref_list(item, "from_ref")
            to_refs = _extract_ref_list(item, "to_ref", "target_ref")
            if not from_refs or not to_refs:
                unresolved_refs.append(f"{cor_id}:<missing_from_or_to_ref>")
                continue
            ent_from = _lookup(from_refs[0])
            ent_to = _lookup(to_refs[0])
            if ent_from is None or ent_to is None:
                continue
            p0 = _anchor_point(ent_from.geom_proj)
            p1 = _anchor_point(ent_to.geom_proj)
            max_anchor_drift_m = max(
                max_anchor_drift_m,
                float(p0.distance(ent_from.geom_proj)),
                float(p1.distance(ent_to.geom_proj)),
            )
            spread = _parse_pos_float(
                item.get("spread_deg"),
                f"corridors[{idx}].spread_deg",
                optional=True,
                exclusive_min=1.0,
                max_val=120.0,
            )
            spread_deg = float(spread) if spread is not None else 22.0
            wedge = _build_sightline_wedge(p0, p1, spread_deg)
            dist_m = float(p0.distance(p1))
            bearing_deg = math.degrees(math.atan2(p1.y - p0.y, p1.x - p0.x))
            color = _clean_hex_color(item.get("color"), "#0284C7")
            compiled_corridors.append({
                "id": cor_id,
                "label": label,
                "kind": "view",
                "color": color,
                "from_ref": ent_from.canonical_id,
                "to_ref": ent_to.canonical_id,
                "source_refs": [ent_from.canonical_id, ent_to.canonical_id],
                "from_xy": [round(float(p0.x), 4), round(float(p0.y), 4)],
                "to_xy": [round(float(p1.x), 4), round(float(p1.y), 4)],
                "distance_m": round(dist_m, 3),
                "bearing_deg": round(bearing_deg, 2),
                "spread_deg": round(spread_deg, 2),
                "_geom": wedge,
            })
        else:
            road_refs = _extract_ref_list(item, "road_refs", "road_ref")
            seq_refs = _extract_ref_list(item, "from_ref", "via_refs", "to_ref", "refs")
            ordered_refs = road_refs + [r for r in seq_refs if r not in road_refs]
            if not ordered_refs:
                unresolved_refs.append(f"{cor_id}:<missing_ref>")
                continue
            ents: list[_GroundedEntity] = []
            missing_here = False
            for r in ordered_refs:
                ent = _lookup(r, preferred_layers=("roads",) if r in road_refs else ())
                if ent is None:
                    missing_here = True
                else:
                    ents.append(ent)
            if (missing_here and strict_refs) or not ents:
                continue
            all_lines = all(e.geom_proj.geom_type in _LINE_KINDS for e in ents)
            if all_lines:
                parts = [max(_iter_line_parts(e.geom_proj), key=lambda ln: float(ln.length)) for e in ents if _iter_line_parts(e.geom_proj)]
                if not parts:
                    continue
                loop_line = _chain_lines(parts)
            else:
                if len(ents) < 2:
                    if not missing_here:
                        unresolved_refs.append(f"{cor_id}:<requires_at_least_2_nonline_refs>")
                    continue
                pts = [(float(p.x), float(p.y)) for p in (_anchor_point(e.geom_proj) for e in ents)]
                loop_line = LineString(_chaikin_smooth_pinned(pts, iterations=2))
            color = _clean_hex_color(item.get("color"), "#0D9488")
            compiled_corridors.append({
                "id": cor_id,
                "label": label,
                "kind": "slow_loop",
                "color": color,
                "from_ref": ents[0].canonical_id,
                "to_ref": ents[-1].canonical_id,
                "source_refs": [e.canonical_id for e in ents],
                "length_m": round(float(loop_line.length), 3),
                "_geom": loop_line,
            })

    # 3e. Gateways
    for idx, item in enumerate(section_lists["gateways"]):
        gw_id = _clean_text(item.get("id") or f"GW-{idx + 1}", max_len=64) or f"GW-{idx + 1}"
        label = _clean_text(item.get("label") or f"形象门户 {idx + 1}", max_len=60) or f"形象门户 {idx + 1}"
        refs = _extract_ref_list(item, "ref", "anchor_id", "parcel_ref", "road_ref", "target_ref")
        if not refs:
            unresolved_refs.append(f"{gw_id}:<missing_ref>")
            continue
        ent = _lookup(refs[0], preferred_layers=("anchors",))
        if ent is None:
            continue
        pt = _anchor_point(ent.geom_proj)
        max_anchor_drift_m = max(max_anchor_drift_m, float(pt.distance(ent.geom_proj)))
        toward_refs = _extract_ref_list(item, "toward_ref")
        target_pt = site_center
        if toward_refs:
            t_ent = _lookup(toward_refs[0])
            if t_ent is not None:
                target_pt = _anchor_point(t_ent.geom_proj)
            elif strict_refs:
                continue
        bearing = math.degrees(math.atan2(target_pt.y - pt.y, target_pt.x - pt.x))
        color = _clean_hex_color(item.get("color"), "#B91C1C")
        compiled_gateways.append({
            "id": gw_id,
            "label": label,
            "color": color,
            "source_ref": ent.canonical_id,
            "point_xy": [round(float(pt.x), 4), round(float(pt.y), 4)],
            "bearing_deg": round(bearing, 2),
            "_geom": pt,
        })

    # 3f. Renewal Action Assignments
    for idx, item in enumerate(section_lists["action_assignments"]):
        action_key = str(item["action"]).strip().lower()
        act_spec = RENEWAL_ACTION_SPECS[action_key]
        refs = _extract_ref_list(item, "ref", "refs", "building_id", "parcel_ref", "anchor_id", "target_ref")
        if not refs:
            unresolved_refs.append(f"ACT-{idx + 1}:<missing_ref>")
            continue
        for r_idx, r in enumerate(refs):
            ent = _lookup(r, preferred_layers=("buildings", "parcels"))
            if ent is None:
                continue
            geom_p = ent.geom_proj
            if geom_p.geom_type not in _POLY_KINDS:
                geom_p = geom_p.buffer(6.0, quad_segs=16)
            anchor = _anchor_point(geom_p)
            fill = _clean_hex_color(item.get("color"), act_spec["fill"])
            compiled_actions.append({
                "id": _clean_text(item.get("id") or f"ACT-{idx + 1}-{r_idx + 1}", max_len=64) or f"ACT-{idx + 1}-{r_idx + 1}",
                "ref": ent.canonical_id,
                "action": action_key,
                "action_label_zh": act_spec["label_zh"],
                "label": _clean_text(item.get("label") or act_spec["label_zh"], max_len=48),
                "fill": fill,
                "stroke": act_spec["stroke"],
                "area_m2": round(float(geom_p.area), 2),
                "anchor_xy": [round(float(anchor.x), 4), round(float(anchor.y), 4)],
                "_geom": geom_p,
            })

    dedup_unresolved = _dedup_list(unresolved_refs)
    dedup_resolved = _dedup_list(resolved_refs)
    total_compiled = (
        len(compiled_axes)
        + len(compiled_cores)
        + len(compiled_clusters)
        + len(compiled_corridors)
        + len(compiled_gateways)
        + len(compiled_actions)
    )

    # C3 Honesty check: if strict_refs and ANY ref failed, OR if ZERO elements compiled -> insufficient_data
    if (dedup_unresolved and strict_refs) or total_compiled == 0:
        return _insufficient(
            "UNRESOLVED_SEMANTIC_REFS",
            missing_inputs=dedup_unresolved or ["diagram_elements"],
            unresolved_refs=dedup_unresolved,
            crs_dst=crs_label,
            basemap_summary=basemap_summary,
        )

    # 4. Compute exact 1:1 metric viewport & deterministic scale ladder rounding
    all_render_geoms: list[BaseGeometry] = list(all_proj_bm)
    for col in (compiled_axes, compiled_cores, compiled_clusters, compiled_corridors, compiled_gateways, compiled_actions):
        all_render_geoms.extend(item["_geom"] for item in col)
    full_union = unary_union(all_render_geoms)
    r_minx, r_miny, r_maxx, r_maxy = (float(v) for v in full_union.bounds)
    raw_dx = max(20.0, r_maxx - r_minx)
    raw_dy = max(20.0, r_maxy - r_miny)
    pad = max(raw_dx, raw_dy) * 0.09
    cx = (r_minx + r_maxx) / 2.0
    cy = (r_miny + r_maxy) / 2.0
    need_w = raw_dx + 2.0 * pad
    need_h = raw_dy + 2.0 * pad
    panel_aspect = _MAP_W / _MAP_H
    if (need_w / need_h) < panel_aspect:
        view_h = need_h
        view_w = need_h * panel_aspect
    else:
        view_w = need_w
        view_h = need_w / panel_aspect
    viewport = (cx - view_w / 2.0, cy - view_h / 2.0, cx + view_w / 2.0, cy + view_h / 2.0)
    scale_denom = _select_scale_denominator(view_w, view_h, scale_denominator)

    # 5. Build dynamic legend entries
    legend_entries: list[tuple[str, str, str, str]] = []
    if basemap_entities["boundary"]:
        legend_entries.append(("dashed_box", "none", BASEMAP_PALETTE["boundary"], "规划研究范围红线"))
    if basemap_entities["buildings"]:
        legend_entries.append(("box", BASEMAP_PALETTE["buildings_fill"], BASEMAP_PALETTE["buildings_stroke"], "现状建筑基底"))
    if basemap_entities["roads"]:
        legend_entries.append(("line", BASEMAP_PALETTE["roads"], BASEMAP_PALETTE["roads"], "现状城市路网"))
    if basemap_entities["water"]:
        legend_entries.append(("box", BASEMAP_PALETTE["water_fill"], BASEMAP_PALETTE["water_stroke"], "现状水系"))

    seen_legend: set[str] = set()
    for ax_item in compiled_axes:
        key = f"axis:{ax_item['style']}:{ax_item['color']}"
        if key not in seen_legend:
            seen_legend.add(key)
            legend_entries.append(("line", ax_item["color"], ax_item["color"], _AXIS_STYLES[ax_item["style"]]["label_zh"]))
    for core in compiled_cores:
        key = f"core:{core['tier']}:{core['color']}"
        if key not in seen_legend:
            seen_legend.add(key)
            lbl = "主核心节点" if core["tier"] == "primary" else "次级功能节点"
            legend_entries.append(("circle", core["color"], core["color"], lbl))
    for cl in compiled_clusters:
        key = f"cluster:{cl['label']}"
        if key not in seen_legend:
            seen_legend.add(key)
            legend_entries.append(("dashed_box", cl["color"], cl["color"], cl["label"]))
    for cor in compiled_corridors:
        key = f"cor:{cor['kind']}:{cor['color']}"
        if key not in seen_legend:
            seen_legend.add(key)
            lbl = "视线控制通廊" if cor["kind"] == "view" else "慢行绿道环网"
            legend_entries.append(("dashed_box" if cor["kind"] == "view" else "line", cor["color"], cor["color"], lbl))
    if compiled_gateways:
        legend_entries.append(("circle", compiled_gateways[0]["color"], compiled_gateways[0]["color"], "城市门户节点"))
    for act in compiled_actions:
        key = f"act:{act['action']}"
        if key not in seen_legend:
            seen_legend.add(key)
            legend_entries.append(("box", act["fill"], act["stroke"], f"更新行动 · {act['action_label_zh']}"))

    # 6. Render Illustrator-editable SVG + 300 DPI GB45438-stamped PNG
    svg_bytes, _gb_svg_meta = _render_layered_svg(
        diagram_kind=clean_kind,
        title=clean_title,
        crs_label=crs_label,
        scale_denom=scale_denom,
        origin=clean_origin,
        project_id=clean_pid,
        layout_id=clean_layout_id,
        viewport=viewport,
        basemap_entities=basemap_entities,
        compiled_axes=compiled_axes,
        compiled_cores=compiled_cores,
        compiled_clusters=compiled_clusters,
        compiled_corridors=compiled_corridors,
        compiled_gateways=compiled_gateways,
        compiled_actions=compiled_actions,
        legend_entries=legend_entries,
    )
    png_bytes, width_px, height_px, gb_png_meta = _render_png_300dpi(
        diagram_kind=clean_kind,
        title=clean_title,
        crs_label=crs_label,
        scale_denom=scale_denom,
        origin=clean_origin,
        project_id=clean_pid,
        layout_id=clean_layout_id,
        viewport=viewport,
        basemap_entities=basemap_entities,
        compiled_axes=compiled_axes,
        compiled_cores=compiled_cores,
        compiled_clusters=compiled_clusters,
        compiled_corridors=compiled_corridors,
        compiled_gateways=compiled_gateways,
        compiled_actions=compiled_actions,
        legend_entries=legend_entries,
    )

    # 7. Persist artifacts ONLY when write_artifacts=True & validated_paths is set
    written_svg_path: str | None = None
    written_png_path: str | None = None
    png_b64: str | None = None
    if validated_paths is not None:
        carto_dir, svg_path, png_path = validated_paths
        carto_dir.mkdir(parents=True, exist_ok=True)
        svg_path.write_bytes(svg_bytes)
        png_path.write_bytes(png_bytes)
        written_svg_path = str(svg_path)
        written_png_path = str(png_path)
    else:
        png_b64 = base64.b64encode(png_bytes).decode("ascii")

    # 8. Build WGS-84 overlay GeoJSON (safe_geojson_output) & public element summaries
    overlay_features: list[dict[str, Any]] = []

    def _public_strip(items: list[dict[str, Any]], layer_name: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for it in items:
            geom = it["_geom"]
            pub = {k: v for k, v in it.items() if not k.startswith("_")}
            out.append(pub)
            gj = safe_geojson_output(plane, geom)
            if gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": gj,
                    "properties": {"layer": layer_name, **pub},
                })
        return out

    elements_public = {
        "axes": _public_strip(compiled_axes, "diagram_axis"),
        "cores": _public_strip(compiled_cores, "diagram_core"),
        "clusters": _public_strip(compiled_clusters, "diagram_cluster"),
        "corridors": _public_strip(compiled_corridors, "diagram_corridor"),
        "gateways": _public_strip(compiled_gateways, "diagram_gateway"),
        "action_assignments": _public_strip(compiled_actions, "diagram_renewal_action"),
    }

    svg_sha = sha256(svg_bytes).hexdigest()
    png_sha = sha256(png_bytes).hexdigest()

    return {
        "operator_rev": STRUCTURE_DIAGRAM_REV,
        "status": "ok",
        "reason_code": "OK",
        "diagram_kind": clean_kind,
        "diagram_kind_label_zh": kind_spec["title_zh"],
        "title": clean_title,
        "layout_id": clean_layout_id,
        "project_id": clean_pid,
        "origin": clean_origin,
        "source_crs": plane.src.to_string(),
        "analysis_crs": crs_label,
        "scale_denominator": scale_denom,
        "scale_label": f"1:{scale_denom}",
        "metric_bounds": {
            "basemap": [round(bm_minx, 4), round(bm_miny, 4), round(bm_maxx, 4), round(bm_maxy, 4)],
            "viewport": [round(viewport[0], 4), round(viewport[1], 4), round(viewport[2], 4), round(viewport[3], 4)],
            "span_x_m": round(bm_maxx - bm_minx, 3),
            "span_y_m": round(bm_maxy - bm_miny, 3),
        },
        "zero_drift_verification": {
            "raw_coords_rejected": True,
            "all_elements_grounded": len(dedup_unresolved) == 0,
            "max_anchor_drift_m": round(max_anchor_drift_m, 6),
            "resolved_ref_count": len(dedup_resolved),
            "unresolved_ref_count": len(dedup_unresolved),
            "resolved_refs": dedup_resolved,
        },
        "elements": elements_public,
        "basemap_summary": basemap_summary,
        "svg_layers": list(REQUIRED_SVG_LAYERS),
        "svg_content": svg_bytes.decode("utf-8"),
        "svg_path": written_svg_path,
        "png_path": written_png_path,
        "png_base64": png_b64,
        "artifacts": {
            "svg_path": written_svg_path,
            "png_path": written_png_path,
            "svg_bytes": len(svg_bytes),
            "png_bytes": len(png_bytes),
            "svg_sha256": svg_sha,
            "png_sha256": png_sha,
            "dpi": 300,
            "width_px": width_px,
            "height_px": height_px,
        },
        "gb45438": gb_png_meta,
        "unresolved_refs": dedup_unresolved,
        "missing_inputs": [],
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# Isolated Read-Only-Safe DuckDB Store (`structure_diagram_layouts`)
# ---------------------------------------------------------------------------
def _safe_json_dict(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _parse_store_limit(limit: Any) -> int:
    return parse_store_limit(limit, default=None)


def _validate_diagram_kind_store(kind: Any) -> str:
    if not isinstance(kind, str) or kind.strip().lower() not in DIAGRAM_KIND_SPECS:
        raise StoreError("INVALID_DIAGRAM_KIND", status_code=400)
    return kind.strip().lower()


def _init_structure_diagram_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS structure_diagram_layouts (
            project_id VARCHAR NOT NULL,
            layout_id VARCHAR NOT NULL,
            diagram_kind VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            operator_rev VARCHAR NOT NULL,
            analysis_crs VARCHAR,
            scale_denominator INTEGER,
            svg_path VARCHAR,
            png_path VARCHAR,
            boundary_revision VARCHAR,
            project_version BIGINT,
            note VARCHAR,
            spec_json VARCHAR NOT NULL,
            result_json VARCHAR NOT NULL,
            result_digest VARCHAR NOT NULL,
            seq_no BIGINT NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, layout_id)
        )
    """)


class StructureDiagramStore:
    """Persists compiled L6-E spatial structure diagram layouts strictly inside
    `<project_dir>/harness-proposals.duckdb` (`structure_diagram_layouts`).

    All read methods (`get_layout`, `list_layouts`, `get_latest_layout`) strictly guard on
    `path.exists()`, open DuckDB with `read_only=True`, and verify `_table_exists_ro`,
    guaranteeing 0-byte SHA-256 read immutability.
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_summary(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "layout_id": row[1],
            "diagram_kind": row[2],
            "title": row[3],
            "status": row[4],
            "reason_code": row[5],
            "operator_rev": row[6],
            "analysis_crs": row[7],
            "scale_denominator": row[8],
            "svg_path": row[9],
            "png_path": row[10],
            "boundary_revision": row[11],
            "project_version": row[12],
            "note": row[13],
            "result": _safe_json_dict(row[14]),
            "result_digest": row[15],
            "created_at": row[16],
        }

    @staticmethod
    def _row_to_detail(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "layout_id": row[1],
            "diagram_kind": row[2],
            "title": row[3],
            "status": row[4],
            "reason_code": row[5],
            "operator_rev": row[6],
            "analysis_crs": row[7],
            "scale_denominator": row[8],
            "svg_path": row[9],
            "png_path": row[10],
            "boundary_revision": row[11],
            "project_version": row[12],
            "note": row[13],
            "spec": _safe_json_dict(row[14]),
            "result": _safe_json_dict(row[15]),
            "result_digest": row[16],
            "created_at": row[17],
        }

    def save_layout(
        self,
        *,
        diagram_kind: str,
        title: str | None = None,
        spec: dict[str, Any],
        result: dict[str, Any],
        layout_id: str | None = None,
        svg_path: str | None = None,
        png_path: str | None = None,
        boundary_revision: str | None = None,
        project_version: int | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        clean_kind = _validate_diagram_kind_store(diagram_kind)
        if not isinstance(spec, dict):
            raise StoreError("INVALID_SPEC_PAYLOAD", status_code=400)
        assert_semantic_spec_no_raw_coords(spec)
        if not isinstance(result, dict):
            raise StoreError("INVALID_RESULT_PAYLOAD", status_code=400)
        if project_version is not None and (
            isinstance(project_version, bool)
            or not isinstance(project_version, int)
            or project_version < 0
            or project_version > (2**63 - 1)
        ):
            raise StoreError("INVALID_PROJECT_VERSION", status_code=400)
        if boundary_revision is not None and not isinstance(boundary_revision, str):
            raise StoreError("INVALID_BOUNDARY_REVISION", status_code=400)

        clean_id = _validate_layout_id(layout_id)
        default_title = DIAGRAM_KIND_SPECS[clean_kind]["title_zh"]
        raw_title = title if title is not None else result.get("title")
        clean_title = (str(raw_title).strip()[:120] if raw_title is not None else "") or default_title
        status = str(result.get("status") or "insufficient_data")[:32]
        reason_code = str(result.get("reason_code") or "")[:64]
        op_rev = str(result.get("operator_rev") or STRUCTURE_DIAGRAM_REV)[:48]
        raw_crs = result.get("analysis_crs")
        clean_crs = str(raw_crs).strip()[:64] if raw_crs is not None and str(raw_crs).strip() else None
        raw_scale = result.get("scale_denominator")
        if raw_scale is None:
            clean_scale = None
        elif isinstance(raw_scale, bool) or not isinstance(raw_scale, int) or not (1 <= raw_scale <= (2**31 - 1)):
            raise StoreError("INVALID_SCALE_DENOMINATOR", status_code=400)
        else:
            clean_scale = raw_scale

        def _clean_opt_path(explicit: str | None, fallback: Any) -> str | None:
            if explicit is not None:
                if not isinstance(explicit, str):
                    raise StoreError("INVALID_ARTIFACT_PATH", status_code=400)
                s = explicit.strip()
                return s[:500] if s else None
            if isinstance(fallback, str):
                s = fallback.strip()
                return s[:500] if s else None
            return None

        clean_svg = _clean_opt_path(svg_path, result.get("svg_path"))
        clean_png = _clean_opt_path(png_path, result.get("png_path"))
        clean_note = (str(note).strip()[:500] or None) if note is not None else None

        # Strip large transient blobs (base64 PNG & inline SVG XML) so DuckDB stays compact
        stored_result = {k: v for k, v in result.items() if k not in ("png_base64", "svg_content")}
        spec_json = _encode(spec)
        res_json = _encode(stored_result)
        res_digest = _digest(stored_result)
        now = _now_iso()

        with _DB_LOCK:
            path = _db_path(self.folder)
            self.folder.mkdir(parents=True, exist_ok=True)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_structure_diagram_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    seq_row = db.execute(
                        "SELECT COALESCE(MAX(seq_no), 0) + 1 FROM structure_diagram_layouts WHERE project_id = ?",
                        [self.project_id],
                    ).fetchone()
                    next_seq = int(seq_row[0]) if seq_row and seq_row[0] is not None else 1
                    db.execute(
                        """
                        INSERT INTO structure_diagram_layouts(
                            project_id, layout_id, diagram_kind, title, status, reason_code,
                            operator_rev, analysis_crs, scale_denominator, svg_path, png_path,
                            boundary_revision, project_version, note, spec_json, result_json,
                            result_digest, seq_no, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            clean_id,
                            clean_kind,
                            clean_title,
                            status,
                            reason_code,
                            op_rev,
                            clean_crs,
                            clean_scale,
                            clean_svg,
                            clean_png,
                            boundary_revision,
                            project_version,
                            clean_note,
                            spec_json,
                            res_json,
                            res_digest,
                            next_seq,
                            now,
                        ],
                    )
                    db.execute("COMMIT")
                except duckdb.ConstraintException as exc:
                    _safe_rollback(db)
                    raise StoreError("DUPLICATE_LAYOUT_ID", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "project_id": self.project_id,
            "layout_id": clean_id,
            "diagram_kind": clean_kind,
            "title": clean_title,
            "status": status,
            "reason_code": reason_code,
            "operator_rev": op_rev,
            "scale_denominator": clean_scale,
            "svg_path": clean_svg,
            "png_path": clean_png,
            "result_digest": res_digest,
            "created_at": now,
        }

    def get_layout(self, layout_id: str) -> dict[str, Any] | None:
        clean_id = _validate_layout_id(layout_id)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "structure_diagram_layouts"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, layout_id, diagram_kind, title, status, reason_code,
                           operator_rev, analysis_crs, scale_denominator, svg_path, png_path,
                           boundary_revision, project_version, note, spec_json, result_json,
                           result_digest, created_at
                    FROM structure_diagram_layouts
                    WHERE project_id = ? AND layout_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                if row is None:
                    return None
                return self._row_to_detail(row)

    def list_layouts(
        self,
        *,
        diagram_kind: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        cap = _parse_store_limit(limit)
        clean_kind = _validate_diagram_kind_store(diagram_kind) if diagram_kind is not None else None
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "structure_diagram_layouts"):
                    return []
                if clean_kind is not None:
                    rows = db.execute(
                        """
                        SELECT project_id, layout_id, diagram_kind, title, status, reason_code,
                               operator_rev, analysis_crs, scale_denominator, svg_path, png_path,
                               boundary_revision, project_version, note, result_json,
                               result_digest, created_at
                        FROM structure_diagram_layouts
                        WHERE project_id = ? AND diagram_kind = ?
                        ORDER BY created_at DESC, seq_no DESC, layout_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, clean_kind, cap],
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT project_id, layout_id, diagram_kind, title, status, reason_code,
                               operator_rev, analysis_crs, scale_denominator, svg_path, png_path,
                               boundary_revision, project_version, note, result_json,
                               result_digest, created_at
                        FROM structure_diagram_layouts
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, layout_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, cap],
                    ).fetchall()
                return [self._row_to_summary(row) for row in rows]

    def get_latest_layout(self, *, diagram_kind: str | None = None) -> dict[str, Any] | None:
        clean_kind = _validate_diagram_kind_store(diagram_kind) if diagram_kind is not None else None
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "structure_diagram_layouts"):
                    return None
                if clean_kind is not None:
                    row = db.execute(
                        """
                        SELECT project_id, layout_id, diagram_kind, title, status, reason_code,
                               operator_rev, analysis_crs, scale_denominator, svg_path, png_path,
                               boundary_revision, project_version, note, spec_json, result_json,
                               result_digest, created_at
                        FROM structure_diagram_layouts
                        WHERE project_id = ? AND diagram_kind = ?
                        ORDER BY created_at DESC, seq_no DESC, layout_id DESC
                        LIMIT 1
                        """,
                        [self.project_id, clean_kind],
                    ).fetchone()
                else:
                    row = db.execute(
                        """
                        SELECT project_id, layout_id, diagram_kind, title, status, reason_code,
                               operator_rev, analysis_crs, scale_denominator, svg_path, png_path,
                               boundary_revision, project_version, note, spec_json, result_json,
                               result_digest, created_at
                        FROM structure_diagram_layouts
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, layout_id DESC
                        LIMIT 1
                        """,
                        [self.project_id],
                    ).fetchone()
                if row is None:
                    return None
                return self._row_to_detail(row)
