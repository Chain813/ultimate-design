"""L6-E Task 1B: Parametric Street Cross-Section (U-Section) & Continuous Streetscape
Elevation / Skyline Compiler, with Isolated Read-Only-Safe DuckDB Persistence.

Hard invariants:
- Pure deterministic metric geometry & cartography using already-installed `matplotlib`,
  `shapely`, `pyproj`, `ezdxf` (lazy), `PIL`, and `duckdb` (0 new runtime packages).
- Strict CJJ 37 width conservation (`abs(sum(redline_zones) - redline_width_m) <= 0.01`)
  and walkability / lane-width / underground pipe clearance audit.
- Strict C3 missing-data honesty: never fabricates missing building heights (`H=12m` or
  `10m`); returns `d_to_h_ratio=None` or `status="insufficient_data"` honestly.
- Pulls L6-A human-locked `max_height_m` via `resolve_effective_planning_conditions`
  strictly read-only (locked takes precedence over looser or mismatched caller bounds).
- Stamps all exported SVG (`<metadata>`) and 300 DPI PNG (`stamp_png_gb45438`) with
  GB 45438-2025 explicit + implicit compliance metadata; verifies XML well-formedness
  via `ET.fromstring` and Metric 2D DXF roundtrip via `ezdxf.read()`.
- Persists mutable design records strictly in `<project_dir>/harness-proposals.duckdb`
  (`street_section_designs`) via `_DB_LOCK` & `_DB_CONFIG`; all reads open DuckDB
  `read_only=True` guarded by `path.exists()` and `_table_exists_ro`. NEVER writes to
  `workspace.duckdb` or `project-materials.duckdb`.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from io import BytesIO, StringIO
import json
import math
import os
from pathlib import Path
import re
from threading import RLock
from typing import Any
from uuid import uuid4
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

import duckdb
import matplotlib
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Circle, FancyBboxPatch, Polygon as MplPolygon, Rectangle
from shapely import force_2d, get_coordinates, make_valid
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import linemerge, unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _now_iso,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_planning.conditions_ledger import (
    _safe_rollback,
    _table_exists_ro,
    resolve_effective_planning_conditions,
)
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS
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
    _encode,
    _init_tables,
)
from desktop.backend.project_layer_settings import _checked_file

matplotlib.rcParams["font.sans-serif"] = [
    "Microsoft YaHei",
    "SimHei",
    "PingFang SC",
    "Noto Sans CJK SC",
    "DejaVu Sans",
]
matplotlib.rcParams["axes.unicode_minus"] = False

STREET_SECTION_REV = "l6e-street-section.v1"
STREETSCAPE_ELEVATION_REV = "l6e-streetscape-elevation.v1"

WIDTH_CONSERVATION_TOL_M = 0.01
PIPE_MIN_CLEARANCE_M = 0.5

VALID_ROAD_CLASSES = frozenset({"arterial", "collector", "branch", "pedestrian_alley"})
ROAD_CLASS_ALIASES: dict[str, str] = {
    "arterial": "arterial",
    "主干路": "arterial",
    "城市主干路": "arterial",
    "collector": "collector",
    "次干路": "collector",
    "城市次干路": "collector",
    "branch": "branch",
    "支路": "branch",
    "城市支路": "branch",
    "pedestrian_alley": "pedestrian_alley",
    "步行街/巷": "pedestrian_alley",
    "步行街": "pedestrian_alley",
    "步行巷": "pedestrian_alley",
    "人行街": "pedestrian_alley",
}
ROAD_CLASS_LABELS: dict[str, str] = {
    "arterial": "主干路 (Arterial)",
    "collector": "次干路 (Collector)",
    "branch": "支路 (Branch)",
    "pedestrian_alley": "步行街/巷 (Pedestrian Alley)",
}

VALID_ZONE_KINDS = frozenset({
    "frontage",
    "sidewalk",
    "amenity_tree",
    "cycle_track",
    "green_buffer",
    "motor_lane",
    "bus_lane",
    "median",
    "parking_bay",
})
ZONE_SPECS: dict[str, dict[str, Any]] = {
    "frontage": {"label": "建筑退线前区", "fill": "#F3EFE6", "stroke": "#A8A29E", "curb_m": 0.15},
    "sidewalk": {"label": "人行道", "fill": "#E2E8F0", "stroke": "#64748B", "curb_m": 0.15},
    "amenity_tree": {"label": "树池设施带", "fill": "#DCFCE7", "stroke": "#16A34A", "curb_m": 0.15},
    "cycle_track": {"label": "非机动车道", "fill": "#BAE6FD", "stroke": "#0284C7", "curb_m": 0.02},
    "green_buffer": {"label": "绿化隔离带", "fill": "#BBF7D0", "stroke": "#15803D", "curb_m": 0.18},
    "motor_lane": {"label": "机动车道", "fill": "#CBD5E1", "stroke": "#475569", "curb_m": 0.0},
    "bus_lane": {"label": "公交专用道", "fill": "#FEF3C7", "stroke": "#D97706", "curb_m": 0.0},
    "median": {"label": "中央分隔带", "fill": "#A7F3D0", "stroke": "#047857", "curb_m": 0.20},
    "parking_bay": {"label": "路侧停车带", "fill": "#E5E7EB", "stroke": "#6B7280", "curb_m": 0.0},
}

VALID_PIPE_KINDS = frozenset({
    "water",
    "sewage",
    "stormwater",
    "power",
    "telecom",
    "gas",
    "heating",
    "utility_tunnel",
})
PIPE_SPECS: dict[str, dict[str, Any]] = {
    "water": {"label": "给水", "color": "#0284C7", "diameter_m": 0.35, "aci": 5},
    "sewage": {"label": "污水", "color": "#92400E", "diameter_m": 0.50, "aci": 34},
    "stormwater": {"label": "雨水", "color": "#0D9488", "diameter_m": 0.60, "aci": 4},
    "power": {"label": "电力", "color": "#DC2626", "diameter_m": 0.30, "aci": 1},
    "telecom": {"label": "通信", "color": "#16A34A", "diameter_m": 0.28, "aci": 3},
    "gas": {"label": "燃气", "color": "#CA8A04", "diameter_m": 0.32, "aci": 2},
    "heating": {"label": "热力", "color": "#EA580C", "diameter_m": 0.42, "aci": 30},
    "utility_tunnel": {"label": "综合管廊", "color": "#475569", "diameter_m": 1.80, "aci": 6},
}

VALID_ROOF_TYPES = frozenset({"flat", "gable", "hip", "terrace"})
VALID_BUILDING_ROLES = frozenset({"existing", "heritage_protected", "proposed_podium", "proposed_tower"})
VALID_ELEVATION_SIDES = frozenset({"north", "south", "east", "west", "left", "right"})
SIDE_LABELS_CN: dict[str, str] = {
    "north": "北侧立面",
    "south": "南侧立面",
    "east": "东侧立面",
    "west": "西侧立面",
    "left": "左侧立面",
    "right": "右侧立面",
}
BUILDING_ROLE_SPECS: dict[str, dict[str, str]] = {
    "existing": {"label": "现状保留建筑", "fill": "#CBD5E1", "stroke": "#475569"},
    "heritage_protected": {"label": "历史风貌/文保建筑", "fill": "#FDE68A", "stroke": "#B45309"},
    "proposed_podium": {"label": "拟建裙房", "fill": "#BFDBFE", "stroke": "#1D4ED8"},
    "proposed_tower": {"label": "拟建塔楼", "fill": "#93C5FD", "stroke": "#1E3A8A"},
}

ALLOWED_DESIGN_KINDS = frozenset({"cross_section", "streetscape_elevation"})
ALLOWED_ARTIFACT_FMTS = frozenset({"svg", "png", "dxf"})

SECTION_SVG_GROUPS: tuple[str, ...] = (
    "section_buildings",
    "section_ground_zones",
    "section_street_furniture",
    "section_underground_pipes",
    "section_dimensions",
    "section_title_block",
)
ELEVATION_SVG_GROUPS: tuple[str, ...] = (
    "elevation_axis",
    "elevation_facades",
    "elevation_skyline",
    "elevation_height_limit",
    "elevation_title_block",
)
SECTION_DXF_LAYERS: dict[str, dict[str, Any]] = {
    "01_REDLINE_BOUNDS": {"color": 1, "linetype": "DASHED"},
    "02_GROUND_ZONES": {"color": 4, "linetype": "Continuous"},
    "03_FLANKING_BUILDINGS": {"color": 7, "linetype": "Continuous"},
    "04_UNDERGROUND_PIPES": {"color": 6, "linetype": "Continuous"},
    "05_DIMENSIONS": {"color": 2, "linetype": "Continuous"},
}

_CARDINAL_VECTORS: dict[str, tuple[float, float]] = {
    "north": (0.0, 1.0),
    "south": (0.0, -1.0),
    "east": (1.0, 0.0),
    "west": (-1.0, 0.0),
}
_CARDINAL_COSINE_MIN = 0.15  # ~8.6 deg, safely above max ~2 deg UTM/CGCS2000 meridian convergence
_LINE_KINDS = ("LineString", "MultiLineString")
_POLY_KINDS = ("Polygon", "MultiPolygon")

# Cross-platform reserved Windows device stems & XML 1.0 illegal control chars
_WINDOWS_RESERVED_STEMS = frozenset({
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})
_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Numeric safety upper bounds (I5)
_MAX_REDLINE_WIDTH_M = 300.0
_MAX_SETBACK_M = 200.0
_MAX_BUILDING_HEIGHT_M = 1000.0
_MAX_PIPE_DEPTH_M = 100.0
_MAX_PIPE_DIAMETER_M = 20.0
_MAX_CORRIDOR_DEPTH_M = 500.0
_MAX_FLOORS = 300.0
_MAX_FLOOR_HEIGHT_M = 30.0

# Bounded thread-safe in-memory artifact cache (project-scoped, skipped when persisted to disk)
_ARTIFACT_CACHE_LOCK = RLock()
_ARTIFACT_CACHE_MAX = 48
_ARTIFACT_CACHE_MAX_BYTES = 32 * 1024 * 1024  # 32 MiB total byte cap
_ARTIFACT_BYTE_CACHE: OrderedDict[tuple[str, str, str], bytes] = OrderedDict()
_ARTIFACT_CACHE_TOTAL_BYTES = 0


def _load_ezdxf():
    import ezdxf

    return ezdxf


def _cache_scope(project_id: str | None) -> str:
    return f"pid:{project_id}" if project_id else "_global"


def _cache_artifact_bytes(
    design_id: str,
    fmt: str,
    data: bytes,
    *,
    project_id: str | None = None,
) -> None:
    global _ARTIFACT_CACHE_TOTAL_BYTES
    if len(data) > _ARTIFACT_CACHE_MAX_BYTES:
        return
    key = (_cache_scope(project_id), design_id, fmt)
    with _ARTIFACT_CACHE_LOCK:
        old = _ARTIFACT_BYTE_CACHE.get(key)
        if old is not None:
            _ARTIFACT_CACHE_TOTAL_BYTES -= len(old)
        _ARTIFACT_BYTE_CACHE[key] = data
        _ARTIFACT_CACHE_TOTAL_BYTES += len(data)
        _ARTIFACT_BYTE_CACHE.move_to_end(key)
        while (
            len(_ARTIFACT_BYTE_CACHE) > _ARTIFACT_CACHE_MAX
            or _ARTIFACT_CACHE_TOTAL_BYTES > _ARTIFACT_CACHE_MAX_BYTES
        ):
            _, evicted = _ARTIFACT_BYTE_CACHE.popitem(last=False)
            _ARTIFACT_CACHE_TOTAL_BYTES -= len(evicted)


def _validate_safe_design_id(design_id: str) -> str:
    """Validate design_id strictly across all platforms (rejects ':' ADS and Windows reserved stems)."""
    clean_id = _check_ref(design_id, "INVALID_DESIGN_ID")
    stem = clean_id.split(".", 1)[0].upper()
    if ":" in clean_id or stem in _WINDOWS_RESERVED_STEMS or (os.name == "nt" and os.path.isreserved(clean_id)):
        raise StoreError("INVALID_DESIGN_ID", status_code=400)
    return clean_id


def _artifact_file_path(project_dir: Path | str, design_id: str, fmt: str) -> tuple[Path, Path]:
    """Validate project_dir, export subdirs, and target file via `_checked_file` BEFORE mkdir/write/read."""
    clean_id = _validate_safe_design_id(design_id)
    clean_fmt = str(fmt or "").strip().lower()
    if clean_fmt not in ALLOWED_ARTIFACT_FMTS:
        raise ValueError(f"不支持的图纸格式: {fmt!r}")

    folder = Path(project_dir)
    if any(p.is_symlink() or p.is_junction() for p in (folder, *folder.parents)):
        raise StoreError("UNSAFE_EXPORT_DIR", status_code=400)
    resolved_folder = folder.resolve()
    if folder.is_absolute() and resolved_folder != folder:
        raise StoreError("UNSAFE_EXPORT_DIR", status_code=400)
    if resolved_folder.exists() and not resolved_folder.is_dir():
        raise StoreError("UNSAFE_EXPORT_DIR", status_code=400)

    exports_dir = resolved_folder / "harness_exports"
    carto_dir = exports_dir / "cartography"
    for cand in (exports_dir, carto_dir):
        if cand.is_symlink() or cand.is_junction():
            raise StoreError("UNSAFE_EXPORT_DIR", status_code=400)
        if cand.exists() and not cand.is_dir():
            raise StoreError("UNSAFE_EXPORT_DIR", status_code=400)

    candidate = carto_dir / f"{clean_id}.{clean_fmt}"
    try:
        checked = _checked_file(candidate)
    except ValueError as exc:
        raise StoreError("UNSAFE_EXPORT_FILE", status_code=400) from exc
    if checked.resolve().parent != carto_dir.resolve():
        raise StoreError("UNSAFE_EXPORT_FILENAME", status_code=400)
    return checked, carto_dir


def read_artifact_bytes(
    design_id: str,
    fmt: str,
    *,
    project_dir: Path | str | None = None,
    project_id: str | None = None,
) -> bytes:
    """Read compiled SVG/PNG/DXF artifact bytes safely from disk (if persisted) or scoped memory cache."""
    clean_id = _validate_safe_design_id(design_id)
    clean_fmt = str(fmt or "").strip().lower()
    if clean_fmt not in ALLOWED_ARTIFACT_FMTS:
        raise ValueError(f"不支持的图纸格式: {fmt!r}")

    if project_dir is not None:
        target, _ = _artifact_file_path(project_dir, clean_id, clean_fmt)
        if target.is_file():
            return target.read_bytes()

    with _ARTIFACT_CACHE_LOCK:
        if project_id is not None:
            key = (_cache_scope(project_id), clean_id, clean_fmt)
            cached = _ARTIFACT_BYTE_CACHE.get(key)
            if cached is not None:
                _ARTIFACT_BYTE_CACHE.move_to_end(key)
                return cached
        else:
            global_key = ("_global", clean_id, clean_fmt)
            cached = _ARTIFACT_BYTE_CACHE.get(global_key)
            if cached is not None:
                _ARTIFACT_BYTE_CACHE.move_to_end(global_key)
                return cached
            matches = [k for k in _ARTIFACT_BYTE_CACHE if k[1] == clean_id and k[2] == clean_fmt]
            if len(matches) == 1:
                only_key = matches[0]
                _ARTIFACT_BYTE_CACHE.move_to_end(only_key)
                return _ARTIFACT_BYTE_CACHE[only_key]
            if len(matches) > 1:
                raise ValueError(
                    f"AMBIGUOUS_DESIGN_ID: design_id={clean_id} 存在多个项目缓存，请显式传入 project_id 或 project_dir。"
                )

    raise FileNotFoundError(f"未找到制图成果文件: design_id={clean_id}, fmt={clean_fmt}")


# ---------------------------------------------------------------------------
# Strict Input Parsing Helpers
# ---------------------------------------------------------------------------
def _parse_float(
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


def _parse_bool(val: Any, name: str, *, default: bool = False) -> bool:
    if val is None:
        return default
    if not isinstance(val, bool):
        raise ValueError(f"{name} 必须为布尔值。")
    return val


def _clean_text(val: str, max_len: int) -> str:
    return _XML_CTRL_RE.sub("", val).strip()[:max_len]


def _clean_street_name(street_name: Any) -> str:
    if not isinstance(street_name, str):
        raise ValueError("street_name 必须为非空字符串。")
    cleaned = _clean_text(street_name, 120)
    if not cleaned:
        raise ValueError("street_name 必须为非空字符串。")
    return cleaned


def _nice_step(span: float, max_ticks: int = 12) -> float:
    raw = max(float(span), 1.0) / max(1, int(max_ticks))
    exp = math.floor(math.log10(raw))
    base = 10.0**exp
    for mult in (1.0, 2.0, 2.5, 5.0, 10.0):
        step = mult * base
        if span / step <= max_ticks:
            return step
    return 10.0 * base


def _floor_line_step(height_m: float, max_lines: int = 28) -> float:
    if height_m <= 3.2 * max_lines:
        return 3.2
    return math.ceil((height_m / max_lines) / 3.2) * 3.2


def _normalize_road_class(road_class: Any) -> str:
    if not isinstance(road_class, str) or not road_class.strip():
        raise ValueError("road_class 必须为非空字符串。")
    raw = road_class.strip()
    mapped = ROAD_CLASS_ALIASES.get(raw) or ROAD_CLASS_ALIASES.get(raw.lower())
    if mapped not in VALID_ROAD_CLASSES:
        raise ValueError(f"不支持的道路等级 road_class: {road_class!r}")
    return mapped


def _validate_origin(origin: Any) -> str:
    if not isinstance(origin, str) or origin.strip().lower() not in ALLOWED_ORIGINS:
        raise ValueError(f"origin 仅支持 {sorted(ALLOWED_ORIGINS)}: {origin!r}")
    return origin.strip().lower()


def _normalize_analysis_crs(analysis_crs: Any) -> str | None:
    if analysis_crs is None:
        return None
    if not isinstance(analysis_crs, str):
        raise ValueError("analysis_crs 必须为字符串或空。")
    cleaned = analysis_crs.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return cleaned


def _resolve_design_id(design_id: str | None, prefix: str) -> str:
    if design_id is None:
        return f"{prefix}_{uuid4().hex[:12]}"
    return _validate_safe_design_id(design_id)


def _dedup_list(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _sanitize_dxf_text(text: str) -> str:
    return "".join(ch for ch in str(text) if ord(ch) >= 32 and ch not in {"\r", "\n", "\t"})[:120]


def _validate_svg_xml(svg_text: str, required_groups: tuple[str, ...]) -> None:
    root = ET.fromstring(svg_text)
    if not root.tag.endswith("svg"):
        raise RuntimeError("SVG 根节点无效。")
    present: set[str] = set()
    for elem in root.iter():
        if elem.tag.endswith("}g") or elem.tag == "g":
            gid = elem.attrib.get("id")
            if gid:
                present.add(gid)
    missing = sorted(set(required_groups) - present)
    if missing:
        raise RuntimeError(f"SVG 缺少必需语义图层组: {missing}")


# ---------------------------------------------------------------------------
# Part 1: Parametric Street Cross-Section (U-Section) Compiler
# ---------------------------------------------------------------------------
def _parse_and_layout_zones(
    zones: Any,
    redline_width_m: float,
    left_setback_m: float,
    right_setback_m: float,
) -> tuple[list[dict[str, Any]], float, float, float]:
    """Validate `zones`, enforce outside-redline placement rules, and assign metric x spans."""
    if not isinstance(zones, (list, tuple)) or len(zones) == 0:
        raise ValueError("zones 必须为非空列表。")

    parsed: list[dict[str, Any]] = []
    for idx, item in enumerate(zones):
        if not isinstance(item, dict):
            raise ValueError(f"zones[{idx}] 必须为对象字典。")
        raw_kind = item.get("kind")
        if not isinstance(raw_kind, str) or raw_kind.strip().lower() not in VALID_ZONE_KINDS:
            raise ValueError(f"zones[{idx}].kind 不受支持: {raw_kind!r}")
        kind = raw_kind.strip().lower()

        width_m = _parse_float(
            item.get("width_m"), f"zones[{idx}].width_m", exclusive_min=0.0, max_val=_MAX_REDLINE_WIDTH_M
        )
        assert width_m is not None

        raw_out = item.get("outside_redline")
        raw_in = item.get("in_redline")
        if raw_out is not None and not isinstance(raw_out, bool):
            raise ValueError(f"zones[{idx}].outside_redline 必须为布尔值。")
        if raw_in is not None and not isinstance(raw_in, bool):
            raise ValueError(f"zones[{idx}].in_redline 必须为布尔值。")
        if raw_out is not None and raw_in is not None and raw_out == raw_in:
            raise ValueError(f"zones[{idx}] 同时指定了冲突的 outside_redline 与 in_redline。")
        if raw_out is not None:
            outside = raw_out
        elif raw_in is not None:
            outside = not raw_in
        else:
            outside = False

        raw_label = item.get("label")
        if raw_label is not None and not isinstance(raw_label, str):
            raise ValueError(f"zones[{idx}].label 必须为字符串或空。")
        cleaned_lbl = _clean_text(raw_label, 48) if isinstance(raw_label, str) else ""
        label = cleaned_lbl or ZONE_SPECS[kind]["label"]

        parsed.append({
            "index": idx,
            "kind": kind,
            "width_m": round(width_m, 4),
            "label": label,
            "outside_redline": outside,
        })

    # Enforce that outside_redline zones appear ONLY at leading left and/or trailing right edges
    redline_indices = [i for i, z in enumerate(parsed) if not z["outside_redline"]]
    if not redline_indices:
        raise ValueError("zones 至少需包含 1 个红线内断面功能带。")
    first_in = redline_indices[0]
    last_in = redline_indices[-1]
    for i in range(first_in, last_in + 1):
        if parsed[i]["outside_redline"]:
            raise ValueError("outside_redline=True 功能带仅可位于断面左/右红线外侧，不得夹在红线内部。")

    left_outside = parsed[:first_in]
    in_redline = parsed[first_in : last_in + 1]
    right_outside = parsed[last_in + 1 :]

    left_out_sum = sum(z["width_m"] for z in left_outside)
    right_out_sum = sum(z["width_m"] for z in right_outside)
    redline_zone_sum_m = sum(z["width_m"] for z in in_redline)

    eff_left_setback = max(left_setback_m, left_out_sum)
    eff_right_setback = max(right_setback_m, right_out_sum)

    # Assign exact metric x spans relative to left redline x = 0.0
    cursor = -left_out_sum
    for z in left_outside:
        z["x_start_m"] = round(cursor, 4)
        cursor += z["width_m"]
        z["x_end_m"] = round(cursor, 4)

    cursor = 0.0
    for z in in_redline:
        z["x_start_m"] = round(cursor, 4)
        cursor += z["width_m"]
        z["x_end_m"] = round(cursor, 4)

    cursor = redline_width_m
    for z in right_outside:
        z["x_start_m"] = round(cursor, 4)
        cursor += z["width_m"]
        z["x_end_m"] = round(cursor, 4)

    return parsed, round(redline_zone_sum_m, 4), round(eff_left_setback, 4), round(eff_right_setback, 4)


def _parse_underground_pipes(
    pipes: Any,
    *,
    min_offset_m: float,
    max_offset_m: float,
) -> list[dict[str, Any]]:
    if pipes is None:
        return []
    if not isinstance(pipes, (list, tuple)):
        raise ValueError("underground_pipes 必须为列表或空。")
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(pipes):
        if not isinstance(item, dict):
            raise ValueError(f"underground_pipes[{idx}] 必须为对象字典。")
        raw_kind = item.get("kind")
        if not isinstance(raw_kind, str) or raw_kind.strip().lower() not in VALID_PIPE_KINDS:
            raise ValueError(f"underground_pipes[{idx}].kind 不受支持: {raw_kind!r}")
        kind = raw_kind.strip().lower()
        depth_m = _parse_float(
            item.get("depth_m"), f"underground_pipes[{idx}].depth_m", min_val=0.0, max_val=_MAX_PIPE_DEPTH_M
        )
        offset_m = _parse_float(item.get("offset_m"), f"underground_pipes[{idx}].offset_m")
        assert depth_m is not None and offset_m is not None
        if offset_m < min_offset_m - 1e-9 or offset_m > max_offset_m + 1e-9:
            raise ValueError(
                f"underground_pipes[{idx}].offset_m ({offset_m}) 超出断面有效范围 "
                f"[{min_offset_m}, {max_offset_m}]。"
            )
        diam_default = float(PIPE_SPECS[kind]["diameter_m"])
        raw_diam = item.get("diameter_m")
        diameter_m = (
            _parse_float(
                raw_diam,
                f"underground_pipes[{idx}].diameter_m",
                exclusive_min=0.0,
                max_val=_MAX_PIPE_DIAMETER_M,
            )
            if raw_diam is not None
            else diam_default
        )
        assert diameter_m is not None
        raw_label = item.get("label")
        if raw_label is not None and not isinstance(raw_label, str):
            raise ValueError(f"underground_pipes[{idx}].label 必须为字符串或空。")
        cleaned_plbl = _clean_text(raw_label, 40) if isinstance(raw_label, str) else ""
        label = cleaned_plbl or PIPE_SPECS[kind]["label"]
        out.append({
            "index": idx,
            "kind": kind,
            "label": label,
            "depth_m": round(depth_m, 4),
            "offset_m": round(offset_m, 4),
            "diameter_m": round(diameter_m, 4),
        })
    return out


def _audit_cjj37_and_pipes(
    zones: list[dict[str, Any]],
    pipes: list[dict[str, Any]],
    *,
    is_commercial_frontage: bool,
) -> tuple[list[dict[str, Any]], set[int]]:
    warnings: list[dict[str, Any]] = []
    conflict_pipe_indices: set[int] = set()

    sidewalk_min = 3.0 if is_commercial_frontage else 2.0
    for z in zones:
        kind = z["kind"]
        w = float(z["width_m"])
        if kind == "sidewalk" and w < sidewalk_min - 1e-9:
            warnings.append({
                "code": "NARROW_SIDEWALK_CJJ37",
                "severity": "warning",
                "zone_index": z["index"],
                "zone_kind": kind,
                "actual_m": w,
                "min_m": sidewalk_min,
                "message": (
                    f"第 {z['index'] + 1} 带人行道宽 {w:.2f}m，低于 CJJ 37 "
                    f"{'商业界面 ' if is_commercial_frontage else ''}最小净宽 {sidewalk_min:.2f}m。"
                ),
            })
        elif kind == "cycle_track" and w < 2.0 - 1e-9:
            warnings.append({
                "code": "NARROW_CYCLE_TRACK_CJJ37",
                "severity": "warning",
                "zone_index": z["index"],
                "zone_kind": kind,
                "actual_m": w,
                "min_m": 2.0,
                "message": f"第 {z['index'] + 1} 带非机动车道宽 {w:.2f}m，低于 CJJ 37 建议最小宽度 2.00m。",
            })
        elif kind == "motor_lane" and (w < 2.8 - 1e-9 or w > 3.75 + 1e-9):
            warnings.append({
                "code": "MOTOR_LANE_WIDTH_OUT_OF_RANGE_CJJ37",
                "severity": "warning",
                "zone_index": z["index"],
                "zone_kind": kind,
                "actual_m": w,
                "min_m": 2.8,
                "max_m": 3.75,
                "message": f"第 {z['index'] + 1} 带机动车道宽 {w:.2f}m，超出 CJJ 37 规范区间 [2.80m, 3.75m]。",
            })
        elif kind == "bus_lane" and (w < 3.25 - 1e-9 or w > 3.75 + 1e-9):
            warnings.append({
                "code": "BUS_LANE_WIDTH_OUT_OF_RANGE_CJJ37",
                "severity": "warning",
                "zone_index": z["index"],
                "zone_kind": kind,
                "actual_m": w,
                "min_m": 3.25,
                "max_m": 3.75,
                "message": f"第 {z['index'] + 1} 带公交专用道宽 {w:.2f}m，超出 CJJ 37 规范区间 [3.25m, 3.75m]。",
            })

    # Underground pipe clear-spacing audit (subtracting outer pipe radii / tunnel half-extents)
    def _pipe_half_extents(pipe: dict[str, Any]) -> tuple[float, float]:
        if pipe["kind"] == "utility_tunnel":
            tw = max(1.4, float(pipe["diameter_m"]))
            th = max(1.2, float(pipe["diameter_m"]) * 0.85)
            return 0.5 * tw, 0.5 * th
        rad = 0.5 * float(pipe["diameter_m"])
        return rad, rad

    for i in range(len(pipes)):
        for j in range(i + 1, len(pipes)):
            pi = pipes[i]
            pj = pipes[j]
            dx_center = abs(float(pi["offset_m"]) - float(pj["offset_m"]))
            dy_center = abs(float(pi["depth_m"]) - float(pj["depth_m"]))
            hw_i, hh_i = _pipe_half_extents(pi)
            hw_j, hh_j = _pipe_half_extents(pj)
            clear_dx = dx_center - hw_i - hw_j
            clear_dy = dy_center - hh_i - hh_j
            overlaps = clear_dx < -1e-9 and clear_dy < -1e-9
            if overlaps or (clear_dx < PIPE_MIN_CLEARANCE_M - 1e-9 and clear_dy < PIPE_MIN_CLEARANCE_M - 1e-9):
                conflict_pipe_indices.add(i)
                conflict_pipe_indices.add(j)
                warnings.append({
                    "code": "UNDERGROUND_PIPE_CLEARANCE_WARNING",
                    "severity": "warning",
                    "pipe_indices": [i, j],
                    "pipe_kinds": [pi["kind"], pj["kind"]],
                    "horizontal_clearance_m": round(clear_dx, 3),
                    "vertical_clearance_m": round(clear_dy, 3),
                    "center_dx_m": round(dx_center, 3),
                    "center_dy_m": round(dy_center, 3),
                    "overlaps": overlaps,
                    "min_m": PIPE_MIN_CLEARANCE_M,
                    "message": (
                        f"地下管线 {pi['label']}({pi['kind']}) 与 {pj['label']}({pj['kind']}) "
                        f"{'存在实体碰撞重叠，' if overlaps else ''}"
                        f"水平净距 {clear_dx:.2f}m、竖向净距 {clear_dy:.2f}m，小于 {PIPE_MIN_CLEARANCE_M:.1f}m 安全净距。"
                    ),
                })

    return warnings, conflict_pipe_indices


def _compute_street_canyon_ratio(
    total_corridor_width_m: float,
    left_building_h_m: float | None,
    right_building_h_m: float | None,
) -> tuple[float | None, float | None, str]:
    provided = [float(h) for h in (left_building_h_m, right_building_h_m) if h is not None]
    if not provided:
        return None, None, "未提供两侧建筑高度（待补录）"
    avg_h = sum(provided) / len(provided)
    h_mean = max(1.0, avg_h)
    ratio = round(total_corridor_width_m / h_mean, 3)
    if ratio < 1.0:
        label = "紧凑亲密"
    elif ratio <= 2.0:
        label = "宜人街谷"
    elif ratio <= 3.0:
        label = "适度开敞"
    else:
        label = "开敞疏离"
    return round(avg_h, 3), ratio, label


def _section_world_bounds(
    redline_width_m: float,
    left_setback_m: float,
    right_setback_m: float,
    left_building_h_m: float | None,
    right_building_h_m: float | None,
    pipes: list[dict[str, Any]],
) -> dict[str, float]:
    stub_w = max(5.5, min(10.0, redline_width_m * 0.25))
    x_left_edge = -left_setback_m - (stub_w if left_building_h_m is not None else 2.5)
    x_right_edge = redline_width_m + right_setback_m + (stub_w if right_building_h_m is not None else 2.5)
    max_bldg_h = max([h for h in (left_building_h_m, right_building_h_m) if h is not None], default=0.0)
    y_top = max(max_bldg_h + 4.5, 9.5)
    max_pipe_depth = max((float(p["depth_m"]) + float(p["diameter_m"]) * 0.6 for p in pipes), default=0.0)
    trench_depth = max(max_pipe_depth + 1.4, 2.4 if pipes else 1.5)
    dim_drop = 3.2 if (left_setback_m > 0.0 or right_setback_m > 0.0) else 2.4
    y_bottom = -(trench_depth + dim_drop)
    return {
        "stub_w": stub_w,
        "x_min": x_left_edge - 1.5,
        "x_max": x_right_edge + 1.5,
        "y_min": y_bottom,
        "y_max": y_top,
        "trench_depth": trench_depth,
    }


def _render_section_svg(
    *,
    street_name: str,
    road_class: str,
    redline_width_m: float,
    left_setback_m: float,
    right_setback_m: float,
    left_building_h_m: float | None,
    right_building_h_m: float | None,
    zones: list[dict[str, Any]],
    pipes: list[dict[str, Any]],
    conflict_pipe_indices: set[int],
    d_to_h_ratio: float | None,
    enclosure_label: str,
    warnings: list[dict[str, Any]],
    compliance_meta: dict[str, Any],
) -> bytes:
    """Render true 1:1 scale architectural SVG with 6 semantic `<g id="...">` groups + GB 45438 `<metadata>`."""
    bounds = _section_world_bounds(
        redline_width_m, left_setback_m, right_setback_m, left_building_h_m, right_building_h_m, pipes
    )
    x_span = bounds["x_max"] - bounds["x_min"]
    y_span = bounds["y_max"] - bounds["y_min"]

    header_px = 78.0
    footer_px = 42.0
    margin_px = 44.0
    plot_target_w = 1220.0
    # True 1:1 uniform scale in pixels per meter on BOTH X and Y axes
    px_per_m = max(14.0, min(42.0, plot_target_w / max(x_span, 1.0)))
    plot_w = x_span * px_per_m
    plot_h = y_span * px_per_m
    svg_w = plot_w + 2.0 * margin_px
    svg_h = header_px + plot_h + footer_px

    def sx(xm: float) -> float:
        return margin_px + (xm - bounds["x_min"]) * px_per_m

    def sy(ym: float) -> float:
        return header_px + (bounds["y_max"] - ym) * px_per_m

    def esc(val: Any) -> str:
        return xml_escape(str(val), {'"': "&quot;"})

    xmp_packet = build_gb45438_xmp_packet(compliance_meta)
    short_label = compliance_meta.get("explicit_short_label") or (
        GB45438_EXPLICIT_SHORT if compliance_meta.get("ai_generated") else GB45438_HUMAN_SHORT
    )

    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{svg_w:.1f}" height="{svg_h:.1f}" '
            f'viewBox="0 0 {svg_w:.1f} {svg_h:.1f}" preserveAspectRatio="xMidYMid meet">'
        ),
        f"  <title>{esc(street_name)} · 街道参数化横断面</title>",
        f"  <metadata>{xmp_packet}</metadata>",
        "  <defs>",
        '    <style>text{font-family:"Microsoft YaHei","PingFang SC","Noto Sans CJK SC","DejaVu Sans",sans-serif;}</style>',
        '    <pattern id="soilHatch" width="10" height="10" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">',
        '      <line x1="0" y1="0" x2="0" y2="10" stroke="#CBD5E1" stroke-width="1.2"/>',
        "    </pattern>",
        "  </defs>",
        f'  <rect x="0" y="0" width="{svg_w:.1f}" height="{svg_h:.1f}" fill="#FFFFFF"/>',
    ]

    # 1. Flanking Buildings (<g id="section_buildings">)
    lines.append('  <g id="section_buildings">')
    stub_w = bounds["stub_w"]
    if left_building_h_m is not None:
        bx0 = -left_setback_m - stub_w
        bx1 = -left_setback_m
        bh = float(left_building_h_m)
        rx, ry = sx(bx0), sy(bh)
        rw, rh = (bx1 - bx0) * px_per_m, bh * px_per_m
        lines.append(
            f'    <rect x="{rx:.2f}" y="{ry:.2f}" width="{rw:.2f}" height="{rh:.2f}" '
            f'fill="#E2E8F0" stroke="#334155" stroke-width="1.8"/>'
        )
        # Floor lines (adaptive step to avoid excessive loop on supertall heights)
        fl_step = _floor_line_step(bh)
        fl = fl_step
        while fl < bh - 0.6:
            fy = sy(fl)
            lines.append(
                f'    <line x1="{rx + 3:.2f}" y1="{fy:.2f}" x2="{rx + rw - 3:.2f}" y2="{fy:.2f}" '
                f'stroke="#94A3B8" stroke-width="0.8" stroke-dasharray="4,3"/>'
            )
            fl += fl_step
        lines.append(
            f'    <text x="{rx + rw * 0.5:.2f}" y="{ry - 6:.2f}" text-anchor="middle" '
            f'font-size="11" font-weight="600" fill="#1E293B">左侧建筑 H={bh:.1f}m</text>'
        )
    if right_building_h_m is not None:
        bx0 = redline_width_m + right_setback_m
        bx1 = bx0 + stub_w
        bh = float(right_building_h_m)
        rx, ry = sx(bx0), sy(bh)
        rw, rh = (bx1 - bx0) * px_per_m, bh * px_per_m
        lines.append(
            f'    <rect x="{rx:.2f}" y="{ry:.2f}" width="{rw:.2f}" height="{rh:.2f}" '
            f'fill="#E2E8F0" stroke="#334155" stroke-width="1.8"/>'
        )
        fl_step = _floor_line_step(bh)
        fl = fl_step
        while fl < bh - 0.6:
            fy = sy(fl)
            lines.append(
                f'    <line x1="{rx + 3:.2f}" y1="{fy:.2f}" x2="{rx + rw - 3:.2f}" y2="{fy:.2f}" '
                f'stroke="#94A3B8" stroke-width="0.8" stroke-dasharray="4,3"/>'
            )
            fl += fl_step
        lines.append(
            f'    <text x="{rx + rw * 0.5:.2f}" y="{ry - 6:.2f}" text-anchor="middle" '
            f'font-size="11" font-weight="600" fill="#1E293B">右侧建筑 H={bh:.1f}m</text>'
        )
    if left_building_h_m is None and right_building_h_m is None:
        cx_mid = sx(redline_width_m * 0.5)
        lines.append(
            f'    <text x="{cx_mid:.2f}" y="{sy(5.8):.2f}" text-anchor="middle" '
            f'font-size="11" fill="#64748B">未提供两侧建筑高度（待补录）</text>'
        )
    lines.append("  </g>")

    # 2. Ground Zones & Subsurface Soil Trench (<g id="section_ground_zones">)
    lines.append('  <g id="section_ground_zones">')
    trench_x0 = sx(-left_setback_m - 1.2)
    trench_x1 = sx(redline_width_m + right_setback_m + 1.2)
    trench_y0 = sy(0.0)
    trench_h = bounds["trench_depth"] * px_per_m
    lines.append(
        f'    <rect x="{trench_x0:.2f}" y="{trench_y0:.2f}" width="{trench_x1 - trench_x0:.2f}" '
        f'height="{trench_h:.2f}" fill="#F8FAFC" stroke="#CBD5E1" stroke-width="1.0"/>'
    )
    lines.append(
        f'    <rect x="{trench_x0:.2f}" y="{trench_y0:.2f}" width="{trench_x1 - trench_x0:.2f}" '
        f'height="{trench_h:.2f}" fill="url(#soilHatch)" opacity="0.45"/>'
    )
    # Setback aprons if setbacks extend beyond outside_redline frontage zones
    if left_setback_m > 0.0:
        lines.append(
            f'    <rect x="{sx(-left_setback_m):.2f}" y="{sy(0.15):.2f}" '
            f'width="{left_setback_m * px_per_m:.2f}" height="{0.35 * px_per_m:.2f}" '
            f'fill="#F5F3EE" stroke="#A8A29E" stroke-width="0.9"/>'
        )
    if right_setback_m > 0.0:
        lines.append(
            f'    <rect x="{sx(redline_width_m):.2f}" y="{sy(0.15):.2f}" '
            f'width="{right_setback_m * px_per_m:.2f}" height="{0.35 * px_per_m:.2f}" '
            f'fill="#F5F3EE" stroke="#A8A29E" stroke-width="0.9"/>'
        )

    slab_thickness_m = 0.32
    for z in zones:
        spec = ZONE_SPECS[z["kind"]]
        curb = float(spec["curb_m"])
        x0 = sx(z["x_start_m"])
        w_px = z["width_m"] * px_per_m
        y_top_px = sy(curb)
        h_px = (curb + slab_thickness_m) * px_per_m
        lines.append(
            f'    <rect x="{x0:.2f}" y="{y_top_px:.2f}" width="{w_px:.2f}" height="{h_px:.2f}" '
            f'fill="{spec["fill"]}" stroke="{spec["stroke"]}" stroke-width="1.1"/>'
        )
        cx = x0 + w_px * 0.5
        lines.append(
            f'    <text x="{cx:.2f}" y="{sy(-0.62):.2f}" text-anchor="middle" '
            f'font-size="9.5" fill="#1E293B">{esc(z["label"])}</text>'
        )

    # Ground datum line
    lines.append(
        f'    <line x1="{sx(bounds["x_min"] + 0.5):.2f}" y1="{sy(0.0):.2f}" '
        f'x2="{sx(bounds["x_max"] - 0.5):.2f}" y2="{sy(0.0):.2f}" stroke="#0F172A" stroke-width="1.8"/>'
    )
    # Redline vertical dashed markers at x=0 and x=redline_width_m
    rl_top = sy(min(bounds["y_max"] - 0.8, max(7.0, (left_building_h_m or right_building_h_m or 6.0) + 1.2)))
    rl_bot = sy(-bounds["trench_depth"])
    for rl_x, rl_tag in ((0.0, "红线 0.0m"), (redline_width_m, f"红线 {redline_width_m:.1f}m")):
        px = sx(rl_x)
        lines.append(
            f'    <line x1="{px:.2f}" y1="{rl_top:.2f}" x2="{px:.2f}" y2="{rl_bot:.2f}" '
            f'stroke="#DC2626" stroke-width="1.6" stroke-dasharray="7,4"/>'
        )
        lines.append(
            f'    <text x="{px:.2f}" y="{rl_top - 5:.2f}" text-anchor="middle" '
            f'font-size="10" font-weight="700" fill="#DC2626">{esc(rl_tag)}</text>'
        )
    lines.append("  </g>")

    # 3. Street Furniture & Scale Figures (<g id="section_street_furniture">)
    lines.append('  <g id="section_street_furniture">')
    for z in zones:
        kind = z["kind"]
        mid_x = 0.5 * (z["x_start_m"] + z["x_end_m"])
        base_y = float(ZONE_SPECS[kind]["curb_m"])
        if kind in ("amenity_tree", "green_buffer", "median"):
            # Vector tree trunk + multi-circle architectural canopy
            trunk_h = 2.2
            canopy_r = min(1.55, max(0.75, z["width_m"] * 0.65))
            tx = sx(mid_x)
            lines.append(
                f'    <line x1="{tx:.2f}" y1="{sy(base_y):.2f}" x2="{tx:.2f}" y2="{sy(base_y + trunk_h):.2f}" '
                f'stroke="#78350F" stroke-width="2.6"/>'
            )
            lines.append(
                f'    <circle cx="{tx:.2f}" cy="{sy(base_y + trunk_h + canopy_r * 0.7):.2f}" '
                f'r="{canopy_r * px_per_m:.2f}" fill="#4ADE80" fill-opacity="0.65" stroke="#15803D" stroke-width="1.2"/>'
            )
        elif kind == "sidewalk":
            # Crisp 1.7m pedestrian silhouette
            px = sx(mid_x)
            head_r = 0.16 * px_per_m
            lines.append(
                f'    <circle cx="{px:.2f}" cy="{sy(base_y + 1.54):.2f}" r="{head_r:.2f}" fill="#334155"/>'
            )
            lines.append(
                f'    <line x1="{px:.2f}" y1="{sy(base_y + 1.38):.2f}" x2="{px:.2f}" y2="{sy(base_y + 0.68):.2f}" '
                f'stroke="#334155" stroke-width="2.2"/>'
            )
            lines.append(
                f'    <line x1="{px:.2f}" y1="{sy(base_y + 0.68):.2f}" x2="{sx(mid_x - 0.18):.2f}" '
                f'y2="{sy(base_y):.2f}" stroke="#334155" stroke-width="1.8"/>'
            )
            lines.append(
                f'    <line x1="{px:.2f}" y1="{sy(base_y + 0.68):.2f}" x2="{sx(mid_x + 0.18):.2f}" '
                f'y2="{sy(base_y):.2f}" stroke="#334155" stroke-width="1.8"/>'
            )
        elif kind == "cycle_track":
            # Cyclist silhouette
            px = sx(mid_x)
            wr = 0.34 * px_per_m
            lines.append(
                f'    <circle cx="{px:.2f}" cy="{sy(base_y + 0.34):.2f}" r="{wr:.2f}" '
                f'fill="none" stroke="#0369A1" stroke-width="1.6"/>'
            )
            lines.append(
                f'    <line x1="{px:.2f}" y1="{sy(base_y + 0.68):.2f}" x2="{px:.2f}" y2="{sy(base_y + 1.38):.2f}" '
                f'stroke="#0369A1" stroke-width="2.0"/>'
            )
            lines.append(
                f'    <circle cx="{px:.2f}" cy="{sy(base_y + 1.56):.2f}" r="{0.15 * px_per_m:.2f}" fill="#0369A1"/>'
            )
        elif kind in ("motor_lane", "parking_bay"):
            # Rear-view sedan silhouette (~1.8m x 1.45m)
            cw = min(1.8, z["width_m"] * 0.65)
            lines.append(
                f'    <rect x="{sx(mid_x - cw * 0.5):.2f}" y="{sy(base_y + 0.92):.2f}" '
                f'width="{cw * px_per_m:.2f}" height="{0.72 * px_per_m:.2f}" rx="3" '
                f'fill="#64748B" stroke="#1E293B" stroke-width="1.1"/>'
            )
            lines.append(
                f'    <polygon points="{sx(mid_x - cw * 0.36):.2f},{sy(base_y + 0.92):.2f} '
                f'{sx(mid_x - cw * 0.26):.2f},{sy(base_y + 1.45):.2f} '
                f'{sx(mid_x + cw * 0.26):.2f},{sy(base_y + 1.45):.2f} '
                f'{sx(mid_x + cw * 0.36):.2f},{sy(base_y + 0.92):.2f}" '
                f'fill="#94A3B8" stroke="#1E293B" stroke-width="1.0"/>'
            )
            for wx in (-cw * 0.35, cw * 0.35):
                lines.append(
                    f'    <rect x="{sx(mid_x + wx - 0.14):.2f}" y="{sy(base_y + 0.24):.2f}" '
                    f'width="{0.28 * px_per_m:.2f}" height="{0.24 * px_per_m:.2f}" fill="#0F172A"/>'
                )
        elif kind == "bus_lane":
            # Rear-view transit bus (~2.4m x 3.0m)
            bw = min(2.4, z["width_m"] * 0.72)
            lines.append(
                f'    <rect x="{sx(mid_x - bw * 0.5):.2f}" y="{sy(base_y + 3.0):.2f}" '
                f'width="{bw * px_per_m:.2f}" height="{2.7 * px_per_m:.2f}" rx="4" '
                f'fill="#F59E0B" fill-opacity="0.82" stroke="#92400E" stroke-width="1.3"/>'
            )
            lines.append(
                f'    <rect x="{sx(mid_x - bw * 0.4):.2f}" y="{sy(base_y + 2.65):.2f}" '
                f'width="{bw * 0.8 * px_per_m:.2f}" height="{1.0 * px_per_m:.2f}" rx="2" '
                f'fill="#FEF3C7" stroke="#92400E" stroke-width="0.9"/>'
            )
    lines.append("  </g>")

    # 4. Underground Pipes (<g id="section_underground_pipes">)
    lines.append('  <g id="section_underground_pipes">')
    for idx, p in enumerate(pipes):
        pspec = PIPE_SPECS[p["kind"]]
        px = sx(p["offset_m"])
        py = sy(-p["depth_m"])
        color = pspec["color"]
        if p["kind"] == "utility_tunnel":
            tw = max(1.4, float(p["diameter_m"])) * px_per_m
            th = max(1.2, float(p["diameter_m"]) * 0.85) * px_per_m
            lines.append(
                f'    <rect x="{px - tw * 0.5:.2f}" y="{py - th * 0.5:.2f}" width="{tw:.2f}" height="{th:.2f}" '
                f'fill="#E2E8F0" stroke="{color}" stroke-width="2.0"/>'
            )
        else:
            pr = max(4.5, 0.5 * float(p["diameter_m"]) * px_per_m)
            lines.append(
                f'    <circle cx="{px:.2f}" cy="{py:.2f}" r="{pr:.2f}" '
                f'fill="{color}" fill-opacity="0.85" stroke="#0F172A" stroke-width="1.0"/>'
            )
        if idx in conflict_pipe_indices:
            lines.append(
                f'    <circle cx="{px:.2f}" cy="{py:.2f}" r="11.0" fill="none" '
                f'stroke="#DC2626" stroke-width="1.8" stroke-dasharray="3,2"/>'
            )
        lines.append(
            f'    <text x="{px:.2f}" y="{py + 15:.2f}" text-anchor="middle" '
            f'font-size="8.5" font-weight="600" fill="{color}">{esc(p["label"])} -{p["depth_m"]:.1f}m</text>'
        )
    lines.append("  </g>")

    # 5. Dimension Chains (<g id="section_dimensions">)
    lines.append('  <g id="section_dimensions">')
    dim_y1 = sy(-(bounds["trench_depth"] + 0.75))
    dim_y2 = sy(-(bounds["trench_depth"] + 1.65))
    # Tier 1: individual zone dimension chain
    for z in zones:
        x0 = sx(z["x_start_m"])
        x1 = sx(z["x_end_m"])
        lines.append(f'    <line x1="{x0:.2f}" y1="{dim_y1:.2f}" x2="{x1:.2f}" y2="{dim_y1:.2f}" stroke="#334155" stroke-width="1.1"/>')
        for tx in (x0, x1):
            lines.append(f'    <line x1="{tx:.2f}" y1="{dim_y1 - 5:.2f}" x2="{tx:.2f}" y2="{dim_y1 + 5:.2f}" stroke="#334155" stroke-width="1.1"/>')
        lines.append(
            f'    <text x="{0.5 * (x0 + x1):.2f}" y="{dim_y1 - 4:.2f}" text-anchor="middle" '
            f'font-size="9.5" font-weight="600" fill="#0F172A">{z["width_m"]:.1f}m</text>'
        )
    # Tier 2: total redline width
    rx0, rx1 = sx(0.0), sx(redline_width_m)
    lines.append(f'    <line x1="{rx0:.2f}" y1="{dim_y2:.2f}" x2="{rx1:.2f}" y2="{dim_y2:.2f}" stroke="#DC2626" stroke-width="1.5"/>')
    for tx in (rx0, rx1):
        lines.append(f'    <line x1="{tx:.2f}" y1="{dim_y2 - 6:.2f}" x2="{tx:.2f}" y2="{dim_y2 + 6:.2f}" stroke="#DC2626" stroke-width="1.5"/>')
    lines.append(
        f'    <text x="{0.5 * (rx0 + rx1):.2f}" y="{dim_y2 - 4:.2f}" text-anchor="middle" '
        f'font-size="10.5" font-weight="700" fill="#DC2626">规划道路红线宽度 W = {redline_width_m:.2f}m</text>'
    )
    # Tier 3: total street canyon width (when setbacks > 0)
    if left_setback_m > 0.0 or right_setback_m > 0.0:
        dim_y3 = sy(-(bounds["trench_depth"] + 2.55))
        cx0, cx1 = sx(-left_setback_m), sx(redline_width_m + right_setback_m)
        total_d = redline_width_m + left_setback_m + right_setback_m
        lines.append(f'    <line x1="{cx0:.2f}" y1="{dim_y3:.2f}" x2="{cx1:.2f}" y2="{dim_y3:.2f}" stroke="#0F172A" stroke-width="1.3"/>')
        for tx in (cx0, cx1):
            lines.append(f'    <line x1="{tx:.2f}" y1="{dim_y3 - 5:.2f}" x2="{tx:.2f}" y2="{dim_y3 + 5:.2f}" stroke="#0F172A" stroke-width="1.3"/>')
        dh_text = f"D/H = {d_to_h_ratio:.2f} ({enclosure_label})" if d_to_h_ratio is not None else enclosure_label
        lines.append(
            f'    <text x="{0.5 * (cx0 + cx1):.2f}" y="{dim_y3 - 4:.2f}" text-anchor="middle" '
            f'font-size="10" font-weight="600" fill="#0F172A">街谷总宽 D = {total_d:.2f}m · {esc(dh_text)}</text>'
        )
    lines.append("  </g>")

    # 6. Title Block & Compliance (<g id="section_title_block">)
    lines.append('  <g id="section_title_block">')
    lines.append(f'    <rect x="0" y="0" width="{svg_w:.1f}" height="{header_px:.1f}" fill="#F8FAFC"/>')
    lines.append(f'    <line x1="0" y1="{header_px:.1f}" x2="{svg_w:.1f}" y2="{header_px:.1f}" stroke="#CBD5E1" stroke-width="1.2"/>')
    lines.append(
        f'    <text x="{margin_px:.1f}" y="30" font-size="18" font-weight="700" fill="#0F172A">'
        f'{esc(street_name)} · 参数化街道横断面 (U-Section)</text>'
    )
    dh_badge = f"D/H = {d_to_h_ratio:.2f} · {enclosure_label}" if d_to_h_ratio is not None else enclosure_label
    cjj_badge = "CJJ 37 校核通过" if not warnings else f"CJJ 37 提示 {len(warnings)} 项"
    lines.append(
        f'    <text x="{margin_px:.1f}" y="54" font-size="11.5" fill="#475569">'
        f'道路等级：{esc(ROAD_CLASS_LABELS[road_class])}  |  红线宽 {redline_width_m:.1f}m  |  '
        f'{esc(dh_badge)}  |  {esc(cjj_badge)}  |  比例 1:1 等比米制</text>'
    )
    # Graphic scale bar (5m)
    bar_len_m = 5.0
    bar_x = svg_w - margin_px - bar_len_m * px_per_m
    lines.append(
        f'    <rect x="{bar_x:.1f}" y="24" width="{bar_len_m * px_per_m:.1f}" height="7" '
        f'fill="#0F172A" stroke="#0F172A" stroke-width="1"/>'
    )
    lines.append(
        f'    <text x="{bar_x:.1f}" y="46" font-size="9.5" fill="#334155">0m</text>'
    )
    lines.append(
        f'    <text x="{bar_x + bar_len_m * px_per_m:.1f}" y="46" text-anchor="end" '
        f'font-size="9.5" fill="#334155">{bar_len_m:.0f}m</text>'
    )
    # Footer GB 45438-2025 explicit badge
    lines.append(
        f'    <text x="{margin_px:.1f}" y="{svg_h - 14:.1f}" font-size="10" fill="#64748B">'
        f'{esc(short_label)} · UltimateDESIGN L6-E Cartography ({STREET_SECTION_REV})</text>'
    )
    lines.append("  </g>")
    lines.append("</svg>")

    svg_text = "\n".join(lines)
    _validate_svg_xml(svg_text, SECTION_SVG_GROUPS)
    return svg_text.encode("utf-8")


def _render_section_png(
    *,
    street_name: str,
    road_class: str,
    redline_width_m: float,
    left_setback_m: float,
    right_setback_m: float,
    left_building_h_m: float | None,
    right_building_h_m: float | None,
    zones: list[dict[str, Any]],
    pipes: list[dict[str, Any]],
    conflict_pipe_indices: set[int],
    d_to_h_ratio: float | None,
    enclosure_label: str,
    warnings: list[dict[str, Any]],
    compliance_meta: dict[str, Any],
) -> tuple[bytes, int, int]:
    """Render 300 DPI architectural PNG via thread-safe Matplotlib Agg (`ax.set_aspect('equal')`) + GB 45438 stamp."""
    bounds = _section_world_bounds(
        redline_width_m, left_setback_m, right_setback_m, left_building_h_m, right_building_h_m, pipes
    )
    x_span = max(bounds["x_max"] - bounds["x_min"], 1.0)
    y_span = max(bounds["y_max"] - bounds["y_min"], 1.0)

    fig_w = 10.5
    fig_h = max(5.2, min(8.8, fig_w * (y_span / x_span) + 1.5))
    fig = Figure(figsize=(fig_w, fig_h), dpi=300, facecolor="#FFFFFF")
    FigureCanvasAgg(fig)
    ax = fig.add_axes([0.05, 0.10, 0.90, 0.76])
    ax.set_facecolor("#FFFFFF")
    ax.set_xlim(bounds["x_min"], bounds["x_max"])
    ax.set_ylim(bounds["y_min"], bounds["y_max"])
    ax.set_aspect("equal", adjustable="box")
    ax.axis("off")

    stub_w = bounds["stub_w"]
    # Flanking buildings
    for bx0, bh, tag in (
        (-left_setback_m - stub_w, left_building_h_m, "左侧建筑"),
        (redline_width_m + right_setback_m, right_building_h_m, "右侧建筑"),
    ):
        if bh is None:
            continue
        ax.add_patch(
            Rectangle((bx0, 0.0), stub_w, float(bh), facecolor="#E2E8F0", edgecolor="#334155", linewidth=1.3, zorder=2)
        )
        fl_step = _floor_line_step(float(bh))
        fl = fl_step
        while fl < float(bh) - 0.6:
            ax.plot([bx0 + 0.25, bx0 + stub_w - 0.25], [fl, fl], color="#94A3B8", linestyle="--", linewidth=0.6, zorder=3)
            fl += fl_step
        ax.text(bx0 + stub_w * 0.5, float(bh) + 0.6, f"{tag} H={bh:.1f}m", ha="center", va="bottom", fontsize=7.5, color="#1E293B", fontweight="bold")
    if left_building_h_m is None and right_building_h_m is None:
        ax.text(redline_width_m * 0.5, 5.8, "未提供两侧建筑高度（待补录）", ha="center", va="center", fontsize=7.5, color="#64748B")

    # Soil trench & setback aprons
    trench_x0 = -left_setback_m - 1.2
    trench_w = (redline_width_m + left_setback_m + right_setback_m) + 2.4
    ax.add_patch(
        Rectangle(
            (trench_x0, -bounds["trench_depth"]),
            trench_w,
            bounds["trench_depth"],
            facecolor="#F8FAFC",
            edgecolor="#CBD5E1",
            hatch="///",
            linewidth=0.8,
            zorder=1,
        )
    )
    if left_setback_m > 0.0:
        ax.add_patch(
            Rectangle((-left_setback_m, -0.20), left_setback_m, 0.35, facecolor="#F5F3EE", edgecolor="#A8A29E", linewidth=0.7, zorder=2)
        )
    if right_setback_m > 0.0:
        ax.add_patch(
            Rectangle((redline_width_m, -0.20), right_setback_m, 0.35, facecolor="#F5F3EE", edgecolor="#A8A29E", linewidth=0.7, zorder=2)
        )

    # Ground zones & street furniture
    for z in zones:
        spec = ZONE_SPECS[z["kind"]]
        curb = float(spec["curb_m"])
        ax.add_patch(
            Rectangle(
                (z["x_start_m"], -0.32),
                z["width_m"],
                curb + 0.32,
                facecolor=spec["fill"],
                edgecolor=spec["stroke"],
                linewidth=0.9,
                zorder=3,
            )
        )
        mid_x = 0.5 * (z["x_start_m"] + z["x_end_m"])
        ax.text(mid_x, -0.75, z["label"], ha="center", va="top", fontsize=6.2, color="#1E293B")
        kind = z["kind"]
        if kind in ("amenity_tree", "green_buffer", "median"):
            canopy_r = min(1.5, max(0.7, z["width_m"] * 0.62))
            ax.plot([mid_x, mid_x], [curb, curb + 2.2], color="#78350F", linewidth=1.8, zorder=4)
            ax.add_patch(Circle((mid_x, curb + 2.2 + canopy_r * 0.7), canopy_r, facecolor="#4ADE80", alpha=0.65, edgecolor="#15803D", linewidth=0.9, zorder=5))
        elif kind == "sidewalk":
            ax.add_patch(Circle((mid_x, curb + 1.54), 0.16, facecolor="#334155", zorder=5))
            ax.plot([mid_x, mid_x], [curb + 0.65, curb + 1.38], color="#334155", linewidth=1.5, zorder=5)
            ax.plot([mid_x, mid_x - 0.18], [curb + 0.65, curb], color="#334155", linewidth=1.2, zorder=5)
            ax.plot([mid_x, mid_x + 0.18], [curb + 0.65, curb], color="#334155", linewidth=1.2, zorder=5)
        elif kind == "cycle_track":
            ax.add_patch(Circle((mid_x, curb + 0.34), 0.34, facecolor="none", edgecolor="#0369A1", linewidth=1.1, zorder=5))
            ax.plot([mid_x, mid_x], [curb + 0.68, curb + 1.38], color="#0369A1", linewidth=1.3, zorder=5)
            ax.add_patch(Circle((mid_x, curb + 1.55), 0.15, facecolor="#0369A1", zorder=5))
        elif kind in ("motor_lane", "parking_bay"):
            cw = min(1.8, z["width_m"] * 0.65)
            ax.add_patch(FancyBboxPatch((mid_x - cw * 0.5, curb + 0.2), cw, 0.72, boxstyle="round,pad=0.05", facecolor="#64748B", edgecolor="#1E293B", linewidth=0.8, zorder=5))
            cabin = MplPolygon(
                [(mid_x - cw * 0.35, curb + 0.92), (mid_x - cw * 0.25, curb + 1.45), (mid_x + cw * 0.25, curb + 1.45), (mid_x + cw * 0.35, curb + 0.92)],
                closed=True,
                facecolor="#94A3B8",
                edgecolor="#1E293B",
                linewidth=0.7,
                zorder=5,
            )
            ax.add_patch(cabin)
        elif kind == "bus_lane":
            bw = min(2.4, z["width_m"] * 0.72)
            ax.add_patch(FancyBboxPatch((mid_x - bw * 0.5, curb + 0.28), bw, 2.7, boxstyle="round,pad=0.06", facecolor="#F59E0B", alpha=0.82, edgecolor="#92400E", linewidth=1.0, zorder=5))

    # Ground line & redline vertical markers
    ax.plot([bounds["x_min"] + 0.5, bounds["x_max"] - 0.5], [0.0, 0.0], color="#0F172A", linewidth=1.4, zorder=6)
    rl_top = min(bounds["y_max"] - 0.9, max(7.0, (left_building_h_m or right_building_h_m or 6.0) + 1.2))
    for rl_x, rl_lbl in ((0.0, "红线 0.0m"), (redline_width_m, f"红线 {redline_width_m:.1f}m")):
        ax.plot([rl_x, rl_x], [-bounds["trench_depth"], rl_top], color="#DC2626", linestyle="--", linewidth=1.2, zorder=6)
        ax.text(rl_x, rl_top + 0.25, rl_lbl, ha="center", va="bottom", fontsize=7.0, color="#DC2626", fontweight="bold")

    # Underground pipes
    for idx, p in enumerate(pipes):
        pspec = PIPE_SPECS[p["kind"]]
        ox, oy = float(p["offset_m"]), -float(p["depth_m"])
        if p["kind"] == "utility_tunnel":
            tw = max(1.4, float(p["diameter_m"]))
            th = max(1.2, float(p["diameter_m"]) * 0.85)
            ax.add_patch(Rectangle((ox - tw * 0.5, oy - th * 0.5), tw, th, facecolor="#E2E8F0", edgecolor=pspec["color"], linewidth=1.4, zorder=6))
        else:
            pr = max(0.22, 0.5 * float(p["diameter_m"]))
            ax.add_patch(Circle((ox, oy), pr, facecolor=pspec["color"], alpha=0.85, edgecolor="#0F172A", linewidth=0.7, zorder=6))
        if idx in conflict_pipe_indices:
            ax.add_patch(Circle((ox, oy), 0.55, facecolor="none", edgecolor="#DC2626", linestyle="--", linewidth=1.2, zorder=7))
        ax.text(ox, oy - 0.48, f"{p['label']} -{p['depth_m']:.1f}m", ha="center", va="top", fontsize=5.8, color=pspec["color"], fontweight="bold")

    # Dimension chains
    y_dim1 = -(bounds["trench_depth"] + 0.75)
    y_dim2 = -(bounds["trench_depth"] + 1.65)
    for z in zones:
        ax.plot([z["x_start_m"], z["x_end_m"]], [y_dim1, y_dim1], color="#334155", linewidth=0.9, zorder=6)
        ax.plot([z["x_start_m"], z["x_start_m"]], [y_dim1 - 0.18, y_dim1 + 0.18], color="#334155", linewidth=0.9, zorder=6)
        ax.plot([z["x_end_m"], z["x_end_m"]], [y_dim1 - 0.18, y_dim1 + 0.18], color="#334155", linewidth=0.9, zorder=6)
        ax.text(0.5 * (z["x_start_m"] + z["x_end_m"]), y_dim1 + 0.16, f"{z['width_m']:.1f}m", ha="center", va="bottom", fontsize=6.5, color="#0F172A", fontweight="bold")
    ax.plot([0.0, redline_width_m], [y_dim2, y_dim2], color="#DC2626", linewidth=1.2, zorder=6)
    ax.plot([0.0, 0.0], [y_dim2 - 0.22, y_dim2 + 0.22], color="#DC2626", linewidth=1.2, zorder=6)
    ax.plot([redline_width_m, redline_width_m], [y_dim2 - 0.22, y_dim2 + 0.22], color="#DC2626", linewidth=1.2, zorder=6)
    ax.text(redline_width_m * 0.5, y_dim2 + 0.16, f"规划道路红线宽度 W = {redline_width_m:.2f}m", ha="center", va="bottom", fontsize=7.2, color="#DC2626", fontweight="bold")
    if left_setback_m > 0.0 or right_setback_m > 0.0:
        y_dim3 = -(bounds["trench_depth"] + 2.55)
        cx0, cx1 = -left_setback_m, redline_width_m + right_setback_m
        total_d = redline_width_m + left_setback_m + right_setback_m
        ax.plot([cx0, cx1], [y_dim3, y_dim3], color="#0F172A", linewidth=1.0, zorder=6)
        ax.plot([cx0, cx0], [y_dim3 - 0.20, y_dim3 + 0.20], color="#0F172A", linewidth=1.0, zorder=6)
        ax.plot([cx1, cx1], [y_dim3 - 0.20, y_dim3 + 0.20], color="#0F172A", linewidth=1.0, zorder=6)
        dh_dim = f"D/H={d_to_h_ratio:.2f} ({enclosure_label})" if d_to_h_ratio is not None else enclosure_label
        ax.text(0.5 * (cx0 + cx1), y_dim3 + 0.16, f"街谷总宽 D = {total_d:.2f}m · {dh_dim}", ha="center", va="bottom", fontsize=6.8, color="#0F172A", fontweight="bold")

    # Header & GB 45438 footer
    dh_txt = f"D/H={d_to_h_ratio:.2f} ({enclosure_label})" if d_to_h_ratio is not None else enclosure_label
    cjj_txt = "CJJ 37 校核通过" if not warnings else f"CJJ 37 提示 {len(warnings)} 项"
    fig.text(0.05, 0.94, f"{street_name} · 参数化街道横断面 (U-Section)", fontsize=12.5, fontweight="bold", color="#0F172A")
    fig.text(0.05, 0.895, f"道路等级：{ROAD_CLASS_LABELS[road_class]}  |  红线 {redline_width_m:.1f}m  |  {dh_txt}  |  {cjj_txt}  |  1:1 等比", fontsize=8.5, color="#475569")
    short_label = compliance_meta.get("explicit_short_label") or GB45438_EXPLICIT_SHORT
    fig.text(0.05, 0.025, f"{short_label} · UltimateDESIGN L6-E ({STREET_SECTION_REV})", fontsize=7.5, color="#64748B")

    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=300, facecolor="#FFFFFF")
    raw_png = buf.getvalue()
    stamped_png = stamp_png_gb45438(raw_png, compliance_meta)
    width_px = int(round(fig_w * 300))
    height_px = int(round(fig_h * 300))
    return stamped_png, width_px, height_px


def _render_section_dxf(
    *,
    street_name: str,
    road_class: str,
    redline_width_m: float,
    left_setback_m: float,
    right_setback_m: float,
    left_building_h_m: float | None,
    right_building_h_m: float | None,
    zones: list[dict[str, Any]],
    pipes: list[dict[str, Any]],
    d_to_h_ratio: float | None,
    enclosure_label: str,
    compliance_meta: dict[str, Any],
) -> tuple[bytes, dict[str, Any]]:
    """Render AutoCAD R2010 Metric 2D DXF (`INSUNITS=6`) with 5 semantic layers, GB 45438 metadata,
    and `ezdxf.read()` roundtrip verification."""
    ezdxf = _load_ezdxf()
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 6  # Meters
    doc.header["$MEASUREMENT"] = 1  # Metric
    doc.header.custom_vars.append("GB45438_STANDARD", str(compliance_meta.get("standard") or GB45438_STANDARD))
    doc.header.custom_vars.append("GB45438_ORIGIN", str(compliance_meta.get("origin") or "ai"))
    doc.header.custom_vars.append(
        "GB45438_AIGC",
        json.dumps(compliance_meta.get("AIGC") or {}, ensure_ascii=True, sort_keys=True, separators=(",", ":")),
    )
    msp = doc.modelspace()

    for lyr_name, spec in SECTION_DXF_LAYERS.items():
        if lyr_name not in doc.layers:
            doc.layers.add(lyr_name, color=spec["color"], linetype=spec["linetype"])

    bounds = _section_world_bounds(
        redline_width_m, left_setback_m, right_setback_m, left_building_h_m, right_building_h_m, pipes
    )
    stub_w = bounds["stub_w"]

    # Layer 01: Redline bounds + ground line
    rl_top = max(7.0, (left_building_h_m or right_building_h_m or 6.0) + 1.5)
    msp.add_line((0.0, -bounds["trench_depth"]), (0.0, rl_top), dxfattribs={"layer": "01_REDLINE_BOUNDS"})
    msp.add_line(
        (redline_width_m, -bounds["trench_depth"]),
        (redline_width_m, rl_top),
        dxfattribs={"layer": "01_REDLINE_BOUNDS"},
    )
    msp.add_line(
        (bounds["x_min"], 0.0),
        (bounds["x_max"], 0.0),
        dxfattribs={"layer": "01_REDLINE_BOUNDS"},
    )

    # Layer 02: Ground zones
    for z in zones:
        curb = float(ZONE_SPECS[z["kind"]]["curb_m"])
        x0, x1 = float(z["x_start_m"]), float(z["x_end_m"])
        pts = [(x0, -0.32), (x1, -0.32), (x1, curb), (x0, curb)]
        msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "02_GROUND_ZONES"})
        msp.add_text(
            _sanitize_dxf_text(f"{z['label']} {z['width_m']:.2f}m"),
            dxfattribs={"layer": "02_GROUND_ZONES", "height": 0.35},
        ).set_placement((0.5 * (x0 + x1), -0.85))

    # Layer 03: Flanking buildings
    has_bldg = False
    for bx0, bh, side_tag in (
        (-left_setback_m - stub_w, left_building_h_m, "LEFT"),
        (redline_width_m + right_setback_m, right_building_h_m, "RIGHT"),
    ):
        if bh is None:
            continue
        has_bldg = True
        bpts = [(bx0, 0.0), (bx0 + stub_w, 0.0), (bx0 + stub_w, float(bh)), (bx0, float(bh))]
        msp.add_lwpolyline(bpts, close=True, dxfattribs={"layer": "03_FLANKING_BUILDINGS"})
        msp.add_text(
            _sanitize_dxf_text(f"{side_tag} H={bh:.1f}m"),
            dxfattribs={"layer": "03_FLANKING_BUILDINGS", "height": 0.45},
        ).set_placement((bx0 + 0.4, float(bh) + 0.4))
    if not has_bldg:
        msp.add_text(
            _sanitize_dxf_text("FLANKING_HEIGHTS_MISSING"),
            dxfattribs={"layer": "03_FLANKING_BUILDINGS", "height": 0.4},
        ).set_placement((redline_width_m * 0.5, 3.0))

    # Layer 04: Underground pipes
    for p in pipes:
        ox, oy = float(p["offset_m"]), -float(p["depth_m"])
        if p["kind"] == "utility_tunnel":
            tw = max(1.4, float(p["diameter_m"]))
            th = max(1.2, float(p["diameter_m"]) * 0.85)
            tpts = [
                (ox - tw * 0.5, oy - th * 0.5),
                (ox + tw * 0.5, oy - th * 0.5),
                (ox + tw * 0.5, oy + th * 0.5),
                (ox - tw * 0.5, oy + th * 0.5),
            ]
            msp.add_lwpolyline(tpts, close=True, dxfattribs={"layer": "04_UNDERGROUND_PIPES"})
        else:
            msp.add_circle((ox, oy), radius=max(0.15, 0.5 * float(p["diameter_m"])), dxfattribs={"layer": "04_UNDERGROUND_PIPES"})
        msp.add_text(
            _sanitize_dxf_text(f"{p['kind']} -{p['depth_m']:.2f}m"),
            dxfattribs={"layer": "04_UNDERGROUND_PIPES", "height": 0.28},
        ).set_placement((ox + 0.25, oy - 0.35))

    # Layer 05: Dimensions & title annotation
    y_dim1 = -(bounds["trench_depth"] + 0.8)
    y_dim2 = -(bounds["trench_depth"] + 1.8)
    for z in zones:
        dim = msp.add_linear_dim(
            base=(0.5 * (z["x_start_m"] + z["x_end_m"]), y_dim1),
            p1=(z["x_start_m"], 0.0),
            p2=(z["x_end_m"], 0.0),
            dxfattribs={"layer": "05_DIMENSIONS"},
        )
        dim.render()
    dim_total = msp.add_linear_dim(
        base=(redline_width_m * 0.5, y_dim2),
        p1=(0.0, 0.0),
        p2=(redline_width_m, 0.0),
        dxfattribs={"layer": "05_DIMENSIONS"},
    )
    dim_total.render()
    dh_str = f"D/H={d_to_h_ratio:.2f}" if d_to_h_ratio is not None else "D/H=N/A"
    msp.add_text(
        _sanitize_dxf_text(f"{street_name} | {road_class} | W={redline_width_m:.2f}m | {dh_str} | {enclosure_label}"),
        dxfattribs={"layer": "05_DIMENSIONS", "height": 0.5},
    ).set_placement((0.0, rl_top + 1.5))
    short_notice = str(compliance_meta.get("explicit_short_label") or GB45438_EXPLICIT_SHORT)
    msp.add_text(
        _sanitize_dxf_text(f"[{GB45438_STANDARD}] {short_notice}"),
        dxfattribs={"layer": "05_DIMENSIONS", "height": 0.36},
    ).set_placement((0.0, rl_top + 0.8))

    stream = StringIO()
    doc.write(stream)
    dxf_text = stream.getvalue()
    dxf_bytes = dxf_text.encode("utf-8")

    # Mandatory ezdxf.read() roundtrip verification (including GB 45438 custom_vars)
    doc_back = ezdxf.read(StringIO(dxf_text))
    back_layers = {str(lyr.dxf.name) for lyr in doc_back.layers}
    missing_layers = sorted(set(SECTION_DXF_LAYERS.keys()) - back_layers)
    total_entities = sum(1 for _ in doc_back.modelspace())
    insunits = int(doc_back.header.get("$INSUNITS", 0))
    back_custom = dict(doc_back.header.custom_vars)
    gb_ok = (
        back_custom.get("GB45438_STANDARD") == str(compliance_meta.get("standard") or GB45438_STANDARD)
        and bool(back_custom.get("GB45438_ORIGIN"))
        and "Label" in json.loads(back_custom.get("GB45438_AIGC") or "{}")
    )
    if missing_layers or total_entities == 0 or doc_back.dxfversion != "AC1024" or insunits != 6 or not gb_ok:
        raise RuntimeError(
            f"STREET_SECTION_DXF_ROUNDTRIP_FAILED: version={doc_back.dxfversion}, "
            f"insunits={insunits}, missing_layers={missing_layers}, entities={total_entities}, gb_ok={gb_ok}"
        )

    dxf_meta = {
        "dxf_version": str(doc_back.dxfversion),
        "insunits": insunits,
        "layers": sorted(SECTION_DXF_LAYERS.keys()),
        "total_entities": total_entities,
        "gb45438_embedded": True,
        "roundtrip_verified": True,
    }
    return dxf_bytes, dxf_meta


def compile_street_cross_section(
    *,
    street_name: str,
    road_class: str,
    redline_width_m: float,
    zones: list[dict[str, Any]],
    left_setback_m: float = 0.0,
    right_setback_m: float = 0.0,
    left_building_h_m: float | None = None,
    right_building_h_m: float | None = None,
    is_commercial_frontage: bool = False,
    underground_pipes: list[dict[str, Any]] | None = None,
    project_dir: Path | str | None = None,
    project_id: str | None = None,
    design_id: str | None = None,
    origin: str = "ai",
    write_artifacts: bool = True,
) -> dict[str, Any]:
    """Validate & compile a Parametric Street Cross-Section (SVG + 300 DPI PNG + Metric 2D DXF)."""
    clean_name = _clean_street_name(street_name)
    norm_road_class = _normalize_road_class(road_class)
    norm_origin = _validate_origin(origin)
    norm_commercial = _parse_bool(is_commercial_frontage, "is_commercial_frontage")
    norm_write = _parse_bool(write_artifacts, "write_artifacts", default=True)

    rl_w = _parse_float(redline_width_m, "redline_width_m", exclusive_min=0.0, max_val=_MAX_REDLINE_WIDTH_M)
    l_sb = _parse_float(left_setback_m, "left_setback_m", min_val=0.0, max_val=_MAX_SETBACK_M)
    r_sb = _parse_float(right_setback_m, "right_setback_m", min_val=0.0, max_val=_MAX_SETBACK_M)
    l_bh = _parse_float(
        left_building_h_m, "left_building_h_m", optional=True, min_val=0.0, max_val=_MAX_BUILDING_HEIGHT_M
    )
    r_bh = _parse_float(
        right_building_h_m, "right_building_h_m", optional=True, min_val=0.0, max_val=_MAX_BUILDING_HEIGHT_M
    )
    assert rl_w is not None and l_sb is not None and r_sb is not None

    clean_design_id = _resolve_design_id(design_id, "sec")

    parsed_zones, redline_zone_sum_m, eff_left_sb, eff_right_sb = _parse_and_layout_zones(
        zones, rl_w, l_sb, r_sb
    )
    parsed_pipes = _parse_underground_pipes(
        underground_pipes,
        min_offset_m=-eff_left_sb,
        max_offset_m=rl_w + eff_right_sb,
    )

    width_delta_m = round(redline_zone_sum_m - rl_w, 4)
    width_conserved = abs(width_delta_m) <= WIDTH_CONSERVATION_TOL_M + 1e-9
    total_corridor_width_m = round(rl_w + eff_left_sb + eff_right_sb, 4)

    warnings, conflict_pipe_indices = _audit_cjj37_and_pipes(
        parsed_zones, parsed_pipes, is_commercial_frontage=norm_commercial
    )
    warning_codes = _dedup_list([w["code"] for w in warnings])
    mean_bldg_h, d_to_h_ratio, enclosure_label = _compute_street_canyon_ratio(
        total_corridor_width_m, l_bh, r_bh
    )

    compliance_meta = build_gb45438_metadata(
        origin=norm_origin,
        content_type="image",
        content_text=f"{clean_design_id}:{clean_name}:{norm_road_class}:{rl_w}",
        provider="UltimateDESIGN-Harness-L6E",
        model_name="street-section-compiler",
        project_id=project_id,
    )

    base_result: dict[str, Any] = {
        "operator_rev": STREET_SECTION_REV,
        "design_id": clean_design_id,
        "design_kind": "cross_section",
        "street_name": clean_name,
        "road_class": norm_road_class,
        "road_class_label": ROAD_CLASS_LABELS[norm_road_class],
        "redline_width_m": round(rl_w, 4),
        "redline_zone_sum_m": redline_zone_sum_m,
        "width_delta_m": width_delta_m,
        "width_conserved": width_conserved,
        "left_setback_m": eff_left_sb,
        "right_setback_m": eff_right_sb,
        "total_corridor_width_m": total_corridor_width_m,
        "left_building_h_m": round(l_bh, 3) if l_bh is not None else None,
        "right_building_h_m": round(r_bh, 3) if r_bh is not None else None,
        "mean_building_h_m": mean_bldg_h,
        "d_to_h_ratio": d_to_h_ratio,
        "enclosure_label": enclosure_label,
        "is_commercial_frontage": norm_commercial,
        "cjj37_compliant": len(warnings) == 0,
        "warnings": warnings,
        "warning_codes": warning_codes,
        "zones": parsed_zones,
        "underground_pipes": parsed_pipes,
        "compliance": compliance_meta,
        "disclaimer": LEGAL_DISCLAIMER,
    }

    # Strict width conservation gate: block & write ZERO artifacts on mismatch
    if not width_conserved:
        return {
            **base_result,
            "status": "blocked",
            "reason_code": "SECTION_WIDTH_MISMATCH",
            "artifacts": {},
            "persisted": False,
        }

    # Pre-validate target export paths BEFORE rendering, save_design, and mkdir (B1/B2)
    targets: dict[str, Path] = {}
    carto_dir: Path | None = None
    will_persist_disk = norm_write and project_dir is not None
    if will_persist_disk:
        assert project_dir is not None
        for fmt_key in ("svg", "png", "dxf"):
            tpath, cdir = _artifact_file_path(project_dir, clean_design_id, fmt_key)
            targets[fmt_key] = tpath
            carto_dir = cdir

    # Compile SVG + 300 DPI PNG + Metric 2D DXF
    svg_bytes = _render_section_svg(
        street_name=clean_name,
        road_class=norm_road_class,
        redline_width_m=rl_w,
        left_setback_m=eff_left_sb,
        right_setback_m=eff_right_sb,
        left_building_h_m=l_bh,
        right_building_h_m=r_bh,
        zones=parsed_zones,
        pipes=parsed_pipes,
        conflict_pipe_indices=conflict_pipe_indices,
        d_to_h_ratio=d_to_h_ratio,
        enclosure_label=enclosure_label,
        warnings=warnings,
        compliance_meta=compliance_meta,
    )
    png_bytes, png_w, png_h = _render_section_png(
        street_name=clean_name,
        road_class=norm_road_class,
        redline_width_m=rl_w,
        left_setback_m=eff_left_sb,
        right_setback_m=eff_right_sb,
        left_building_h_m=l_bh,
        right_building_h_m=r_bh,
        zones=parsed_zones,
        pipes=parsed_pipes,
        conflict_pipe_indices=conflict_pipe_indices,
        d_to_h_ratio=d_to_h_ratio,
        enclosure_label=enclosure_label,
        warnings=warnings,
        compliance_meta=compliance_meta,
    )
    dxf_bytes, dxf_meta = _render_section_dxf(
        street_name=clean_name,
        road_class=norm_road_class,
        redline_width_m=rl_w,
        left_setback_m=eff_left_sb,
        right_setback_m=eff_right_sb,
        left_building_h_m=l_bh,
        right_building_h_m=r_bh,
        zones=parsed_zones,
        pipes=parsed_pipes,
        d_to_h_ratio=d_to_h_ratio,
        enclosure_label=enclosure_label,
        compliance_meta=compliance_meta,
    )

    artifacts_meta: dict[str, Any] = {
        "svg": {
            "format": "svg",
            "bytes": len(svg_bytes),
            "sha256": sha256(svg_bytes).hexdigest(),
            "groups": list(SECTION_SVG_GROUPS),
            "xml_verified": True,
            "path": None,
            "rel_path": None,
        },
        "png": {
            "format": "png",
            "bytes": len(png_bytes),
            "sha256": sha256(png_bytes).hexdigest(),
            "width_px": png_w,
            "height_px": png_h,
            "dpi": 300,
            "gb45438_stamped": True,
            "path": None,
            "rel_path": None,
        },
        "dxf": {
            "format": "dxf",
            "bytes": len(dxf_bytes),
            "sha256": sha256(dxf_bytes).hexdigest(),
            **dxf_meta,
            "path": None,
            "rel_path": None,
        },
    }

    result: dict[str, Any] = {
        **base_result,
        "status": "ok",
        "reason_code": "OK" if not warnings else "OK_WITH_WARNINGS",
        "artifacts": artifacts_meta,
        "persisted": False,
    }

    if will_persist_disk:
        assert project_dir is not None and carto_dir is not None
        for fmt_key in ("svg", "png", "dxf"):
            artifacts_meta[fmt_key]["path"] = str(targets[fmt_key])
            artifacts_meta[fmt_key]["rel_path"] = f"harness_exports/cartography/{clean_design_id}.{fmt_key}"

        if project_id is not None:
            request_snapshot = {
                "street_name": clean_name,
                "road_class": norm_road_class,
                "redline_width_m": round(rl_w, 4),
                "left_setback_m": eff_left_sb,
                "right_setback_m": eff_right_sb,
                "left_building_h_m": round(l_bh, 3) if l_bh is not None else None,
                "right_building_h_m": round(r_bh, 3) if r_bh is not None else None,
                "is_commercial_frontage": norm_commercial,
                "zones": parsed_zones,
                "underground_pipes": parsed_pipes,
                "origin": norm_origin,
            }
            StreetSectionStore(project_dir, project_id).save_design(
                design_id=clean_design_id,
                design_kind="cross_section",
                street_name=clean_name,
                request_payload=request_snapshot,
                result=result,
                artifacts=artifacts_meta,
            )
            result["persisted"] = True

        carto_dir.mkdir(parents=True, exist_ok=True)
        targets["svg"].write_bytes(svg_bytes)
        targets["png"].write_bytes(png_bytes)
        targets["dxf"].write_bytes(dxf_bytes)
    else:
        _cache_artifact_bytes(clean_design_id, "svg", svg_bytes, project_id=project_id)
        _cache_artifact_bytes(clean_design_id, "png", png_bytes, project_id=project_id)
        _cache_artifact_bytes(clean_design_id, "dxf", dxf_bytes, project_id=project_id)

    return result


# ---------------------------------------------------------------------------
# Part 2: Continuous Streetscape Elevation & Skyline Profile Compiler
# ---------------------------------------------------------------------------
def _prop_with_precedence(item: dict[str, Any], *keys: str) -> tuple[str | None, Any]:
    is_feature = item.get("type") == "Feature"
    for k in keys:
        if is_feature and k == "type":
            continue
        if k in item and item[k] is not None:
            return k, item[k]
    props = item.get("properties")
    if isinstance(props, dict):
        for k in keys:
            if k in props and props[k] is not None:
                return k, props[k]
    return None, None


def _ensure_valid(geom: BaseGeometry) -> BaseGeometry:
    if geom.is_empty:
        return geom
    return make_valid(geom) if not geom.is_valid else geom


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
        raise ValueError(f"{name} 几何无效。")
    return g2d


def _validate_coord_pair(pt: Any, ctx: str) -> tuple[float, float]:
    if not isinstance(pt, (list, tuple)) or len(pt) < 2 or len(pt) > 3:
        raise ValueError(f"{ctx} 坐标必须为 [x, y] 数值对。")
    vals: list[float] = []
    for coord in pt:
        if isinstance(coord, bool) or not isinstance(coord, (int, float, Decimal)):
            raise ValueError(f"{ctx} 坐标元素必须为有限数值，不能为布尔值或字符串。")
        fv = float(coord)
        if not math.isfinite(fv):
            raise ValueError(f"{ctx} 包含非有限坐标 (NaN/Inf)。")
        vals.append(fv)
    return vals[0], vals[1]


def _validate_line_coords(coords: Any, ctx: str) -> None:
    if not isinstance(coords, (list, tuple)) or len(coords) < 2:
        raise ValueError(f"{ctx} LineString 至少需要 2 个坐标点。")
    for idx, pt in enumerate(coords):
        _validate_coord_pair(pt, f"{ctx}.coordinates[{idx}]")


def _validate_polygon_coords(coords: Any, ctx: str) -> None:
    if not isinstance(coords, (list, tuple)) or len(coords) == 0:
        raise ValueError(f"{ctx} Polygon 至少需要 1 个闭合环。")
    for r_idx, ring in enumerate(coords):
        if not isinstance(ring, (list, tuple)) or len(ring) < 4:
            raise ValueError(f"{ctx} Polygon 环[{r_idx}] 至少需要 4 个闭合坐标点。")
        pts = [_validate_coord_pair(pt, f"{ctx}.ring[{r_idx}][{p_idx}]") for p_idx, pt in enumerate(ring)]
        if pts[0] != pts[-1]:
            raise ValueError(f"{ctx} Polygon 环[{r_idx}] 未闭合。")


def _validate_raw_geojson(raw: Any, name: str, allowed_kinds: tuple[str, ...]) -> None:
    """Recursively validate raw GeoJSON structure & coordinates BEFORE Shapely/extract_geometries."""
    if isinstance(raw, BaseGeometry):
        return
    if not isinstance(raw, dict):
        raise ValueError(f"{name} 必须为 GeoJSON 对象。")
    rtype = raw.get("type")
    if rtype == "FeatureCollection":
        feats = raw.get("features")
        if not isinstance(feats, (list, tuple)):
            raise ValueError(f"{name}.features 必须为列表。")
        for idx, feat in enumerate(feats):
            _validate_raw_geojson(feat, f"{name}.features[{idx}]", allowed_kinds)
        return
    if rtype == "Feature":
        geom = raw.get("geometry")
        if not isinstance(geom, dict):
            raise ValueError(f"{name}.geometry 必须为 GeoJSON 几何对象。")
        _validate_raw_geojson(geom, f"{name}.geometry", allowed_kinds)
        return
    if rtype not in allowed_kinds:
        raise ValueError(f"{name} 几何类型不受支持: {rtype!r}（仅支持 {allowed_kinds}）。")
    if "coordinates" not in raw:
        raise ValueError(f"{name} 缺少 coordinates 字段。")
    coords = raw["coordinates"]
    if rtype == "LineString":
        _validate_line_coords(coords, name)
    elif rtype == "MultiLineString":
        if not isinstance(coords, (list, tuple)) or len(coords) == 0:
            raise ValueError(f"{name} MultiLineString 不能为空。")
        for idx, part in enumerate(coords):
            _validate_line_coords(part, f"{name}[{idx}]")
    elif rtype == "Polygon":
        _validate_polygon_coords(coords, name)
    elif rtype == "MultiPolygon":
        if not isinstance(coords, (list, tuple)) or len(coords) == 0:
            raise ValueError(f"{name} MultiPolygon 不能为空。")
        for idx, part in enumerate(coords):
            _validate_polygon_coords(part, f"{name}[{idx}]")


def _extract_road_line(road_geometry: Any) -> BaseGeometry:
    if road_geometry is None:
        raise ValueError("road_geometry 不能为空。")
    if isinstance(road_geometry, BaseGeometry):
        g = _validate_finite_geom(road_geometry, "road_geometry")
        if g.geom_type not in _LINE_KINDS:
            raise ValueError(f"road_geometry 必须为 LineString/MultiLineString: {g.geom_type}")
        return g
    _validate_raw_geojson(road_geometry, "road_geometry", _LINE_KINDS)
    try:
        geoms = extract_geometries(road_geometry, allowed_kinds=_LINE_KINDS)
    except (*_GEOM_ERRORS, KeyError, TypeError) as exc:
        raise ValueError(f"road_geometry 几何解析失败: {exc}") from exc
    if not geoms:
        raise ValueError("road_geometry 缺少有效道路折线几何。")
    cleaned = [_validate_finite_geom(g, "road_geometry") for g in geoms]
    if len(cleaned) == 1:
        return cleaned[0]
    merged = linemerge(cleaned)
    return _validate_finite_geom(merged, "road_geometry")


def _extract_building_records(buildings: Any) -> list[dict[str, Any]]:
    if buildings is None:
        return []
    if isinstance(buildings, dict):
        if buildings.get("type") == "FeatureCollection":
            feats = buildings.get("features")
            if not isinstance(feats, (list, tuple)):
                raise ValueError("buildings FeatureCollection.features 必须为列表。")
            raw_list = list(feats)
        else:
            raw_list = [buildings]
    elif isinstance(buildings, (list, tuple)):
        raw_list = list(buildings)
    else:
        raise ValueError("buildings 必须为对象列表或 GeoJSON FeatureCollection。")

    parsed: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_list):
        if not isinstance(item, dict):
            raise ValueError(f"buildings[{idx}] 必须为对象字典。")
        raw_geom = item.get("geometry") if "geometry" in item else item
        if isinstance(raw_geom, BaseGeometry):
            geom = _validate_finite_geom(raw_geom, f"buildings[{idx}]")
            if geom.geom_type not in _POLY_KINDS:
                raise ValueError(f"buildings[{idx}] 几何必须为 Polygon/MultiPolygon: {geom.geom_type}")
        else:
            _validate_raw_geojson(raw_geom, f"buildings[{idx}]", _POLY_KINDS)
            try:
                geoms = extract_geometries(raw_geom, allowed_kinds=_POLY_KINDS)
            except (*_GEOM_ERRORS, KeyError, TypeError) as exc:
                raise ValueError(f"buildings[{idx}] 几何解析失败: {exc}") from exc
            if not geoms:
                raise ValueError(f"buildings[{idx}] 缺少有效建筑基底多边形。")
            cleaned = [_validate_finite_geom(g, f"buildings[{idx}]") for g in geoms]
            geom = _ensure_valid(unary_union(cleaned)) if len(cleaned) > 1 else cleaned[0]

        _, bid_raw = _prop_with_precedence(item, "building_id", "id")
        cleaned_bid = _clean_text(str(bid_raw), 64) if bid_raw is not None else ""
        bid = cleaned_bid or f"bldg_{idx + 1}"

        _, name_raw = _prop_with_precedence(item, "name", "label")
        cleaned_bname = _clean_text(str(name_raw), 64) if name_raw is not None else ""
        bname = cleaned_bname or bid

        _, role_raw = _prop_with_precedence(item, "role", "building_role")
        if role_raw is None:
            role = "existing"
        elif isinstance(role_raw, str) and role_raw.strip().lower() in VALID_BUILDING_ROLES:
            role = role_raw.strip().lower()
        else:
            raise ValueError(f"buildings[{idx}].role 不受支持: {role_raw!r}")

        _, roof_raw = _prop_with_precedence(item, "roof_type")
        if roof_raw is None:
            roof_type = "flat"
        elif isinstance(roof_raw, str) and roof_raw.strip().lower() in VALID_ROOF_TYPES:
            roof_type = roof_raw.strip().lower()
        else:
            raise ValueError(f"buildings[{idx}].roof_type 不受支持: {roof_raw!r}")

        _, h_raw = _prop_with_precedence(item, "height_m", "height")
        _, floors_raw = _prop_with_precedence(item, "floors", "num_floors", "stories")
        _, fh_raw = _prop_with_precedence(item, "floor_height_m")

        height_m: float | None = None
        height_source = "missing"
        if h_raw is not None:
            height_m = _parse_float(
                h_raw, f"buildings[{idx}].height_m", exclusive_min=0.0, max_val=_MAX_BUILDING_HEIGHT_M
            )
            height_source = "explicit_height_m"
        elif floors_raw is not None:
            floors_v = _parse_float(floors_raw, f"buildings[{idx}].floors", exclusive_min=0.0, max_val=_MAX_FLOORS)
            fh_v = (
                _parse_float(
                    fh_raw, f"buildings[{idx}].floor_height_m", exclusive_min=0.0, max_val=_MAX_FLOOR_HEIGHT_M
                )
                if fh_raw is not None
                else 3.0
            )
            assert floors_v is not None and fh_v is not None
            derived_h = round(floors_v * fh_v, 3)
            if derived_h > _MAX_BUILDING_HEIGHT_M:
                raise ValueError(
                    f"buildings[{idx}] 推算高度 {derived_h}m 超出上限 {_MAX_BUILDING_HEIGHT_M}m。"
                )
            height_m = derived_h
            height_source = "derived_from_floors"

        parsed.append({
            "building_id": bid,
            "name": bname,
            "role": role,
            "roof_type": roof_type,
            "height_m": round(height_m, 3) if height_m is not None else None,
            "height_source": height_source,
            "wgs_geom": geom,
        })
    return parsed


def _single_road_linestring(road_proj: BaseGeometry) -> LineString:
    if isinstance(road_proj, LineString):
        return road_proj
    if isinstance(road_proj, MultiLineString):
        merged = linemerge(road_proj)
        if isinstance(merged, LineString):
            return merged
        if isinstance(merged, MultiLineString) and len(merged.geoms) > 0:
            return max(merged.geoms, key=lambda ls: float(ls.length))
    raise ValueError("road_geometry 投影后无法构成有效连续道路轴线。")


def _local_left_normal(road: LineString, s_m: float) -> tuple[float, float]:
    length = float(road.length)
    ds = min(1.0, max(0.05, length / 200.0))
    p0 = road.interpolate(max(0.0, s_m - ds))
    p1 = road.interpolate(min(length, s_m + ds))
    tx = float(p1.x - p0.x)
    ty = float(p1.y - p0.y)
    norm = math.hypot(tx, ty)
    if norm <= 1e-9:
        c0 = road.coords[0]
        c1 = road.coords[-1]
        tx, ty = float(c1[0] - c0[0]), float(c1[1] - c0[1])
        norm = math.hypot(tx, ty)
    if norm <= 1e-9:
        return (0.0, 1.0)
    tx /= norm
    ty /= norm
    # 90 deg CCW from tangent is left normal (-ty, tx)
    return (-ty, tx)


def _resolve_side_sign(road: LineString, side: str) -> tuple[float | None, tuple[float, float] | None]:
    """Resolve consistent side half-plane relative to road axis.

    Returns `(normal_sign, fallback_cardinal)`:
    - `+1.0` uses local left normal; `-1.0` uses local right normal.
    - If a cardinal side is orthogonal to the road's left normal (e.g. `north` on a pure N-S road),
      returns `(None, cardinal_vec)` for direct vector projection check.
    """
    if side == "left":
        return 1.0, None
    if side == "right":
        return -1.0, None

    cvec = _CARDINAL_VECTORS[side]
    c0 = road.coords[0]
    c1 = road.coords[-1]
    dx = float(c1[0] - c0[0])
    dy = float(c1[1] - c0[1])
    chord = math.hypot(dx, dy)
    if chord <= 1e-6:
        return None, cvec
    nl_x, nl_y = -dy / chord, dx / chord
    dot = nl_x * cvec[0] + nl_y * cvec[1]
    if abs(dot) < _CARDINAL_COSINE_MIN:
        return None, cvec
    return (1.0 if dot > 0.0 else -1.0), None


def _building_stationing_span(road: LineString, bldg_geom: BaseGeometry) -> tuple[float, float]:
    length = float(road.length)
    polys: list[Polygon] = []
    if isinstance(bldg_geom, Polygon):
        polys = [bldg_geom]
    elif isinstance(bldg_geom, MultiPolygon):
        polys = list(bldg_geom.geoms)
    s_vals: list[float] = []
    for poly in polys:
        ring = poly.exterior.segmentize(2.0)
        for x, y in ring.coords:
            s_vals.append(float(road.project(Point(x, y))))
    if not s_vals:
        return (0.0, 0.0)
    return (max(0.0, min(s_vals)), min(length, max(s_vals)))


def _compute_street_wall_continuity(facades: list[dict[str, Any]], corridor_length_m: float) -> float:
    if corridor_length_m <= 1e-9 or not facades:
        return 0.0
    intervals = sorted((float(f["s_start_m"]), float(f["s_end_m"])) for f in facades)
    merged: list[list[float]] = []
    for s0, s1 in intervals:
        if s1 <= s0:
            continue
        if not merged or s0 > merged[-1][1]:
            merged.append([s0, s1])
        else:
            merged[-1][1] = max(merged[-1][1], s1)
    covered = sum(b - a for a, b in merged)
    return round(max(0.0, min(1.0, covered / corridor_length_m)), 4)


def _facade_roof_segments(s0: float, s1: float, h: float, roof_type: str) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Return ordered upper-roof linear segments ((xa, ya), (xb, yb)) matching `_facade_polygon_points`."""
    w = s1 - s0
    if w <= 1e-4:
        return []
    if roof_type == "gable":
        eave = h * 0.80
        mid = 0.5 * (s0 + s1)
        return [((s0, eave), (mid, h)), ((mid, h), (s1, eave))]
    if roof_type == "hip":
        eave = h * 0.82
        p1 = s0 + 0.26 * w
        p2 = s0 + 0.74 * w
        return [((s0, eave), (p1, h)), ((p1, h), (p2, h)), ((p2, h), (s1, eave))]
    if roof_type == "terrace":
        step_h = h * 0.72
        inset = 0.14 * w
        p1 = s0 + inset
        p2 = s1 - inset
        return [((s0, step_h), (p1, step_h)), ((p1, h), (p2, h)), ((p2, step_h), (s1, step_h))]
    return [((s0, h), (s1, h))]


def _seg_eval(seg: tuple[tuple[float, float], tuple[float, float]], x: float) -> float:
    (xa, ya), (xb, yb) = seg
    dx = xb - xa
    if dx <= 1e-9:
        return max(ya, yb)
    t = max(0.0, min(1.0, (x - xa) / dx))
    return ya + t * (yb - ya)


def _compute_skyline_profile(
    facades: list[dict[str, Any]],
    corridor_length_m: float,
) -> list[dict[str, float]]:
    """Compute exact piecewise-linear upper skyline envelope tracing actual roof silhouettes."""
    if corridor_length_m <= 1e-9 or not facades:
        return []

    segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    raw_breaks: list[float] = [0.0, float(corridor_length_m)]
    for f in facades:
        s0 = max(0.0, float(f["s_start_m"]))
        s1 = min(float(corridor_length_m), float(f["s_end_m"]))
        segs = _facade_roof_segments(s0, s1, float(f["height_m"]), str(f.get("roof_type") or "flat"))
        for seg in segs:
            if seg[1][0] - seg[0][0] > 1e-5:
                segments.append(seg)
                raw_breaks.append(seg[0][0])
                raw_breaks.append(seg[1][0])

    # Include interior crossing points between any two sloped/overlapping roof segments
    n_seg = len(segments)
    for i in range(n_seg):
        (x1a, y1a), (x1b, y1b) = segments[i]
        m1 = (y1b - y1a) / (x1b - x1a)
        for j in range(i + 1, n_seg):
            (x2a, y2a), (x2b, y2b) = segments[j]
            lo = max(x1a, x2a)
            hi = min(x1b, x2b)
            if hi - lo <= 1e-5:
                continue
            m2 = (y2b - y2a) / (x2b - x2a)
            if abs(m1 - m2) <= 1e-9:
                continue
            x_int = ((y2a - m2 * x2a) - (y1a - m1 * x1a)) / (m1 - m2)
            if lo + 1e-5 < x_int < hi - 1e-5:
                raw_breaks.append(x_int)

    raw_breaks.sort()
    breaks: list[float] = []
    for x in raw_breaks:
        if not breaks or x - breaks[-1] > 1e-4:
            breaks.append(x)

    profile: list[dict[str, float]] = []
    for i in range(len(breaks) - 1):
        a = breaks[i]
        b = breaks[i + 1]
        if b - a <= 1e-4:
            continue
        mid = 0.5 * (a + b)
        best_seg: tuple[tuple[float, float], tuple[float, float]] | None = None
        best_mid_h = 0.0
        for seg in segments:
            if seg[0][0] - 1e-6 <= mid <= seg[1][0] + 1e-6:
                val = _seg_eval(seg, mid)
                if best_seg is None or val > best_mid_h + 1e-9:
                    best_mid_h = val
                    best_seg = seg
        if best_seg is not None:
            hl = round(_seg_eval(best_seg, a), 3)
            hr = round(_seg_eval(best_seg, b), 3)
        else:
            hl = 0.0
            hr = 0.0
        ar = round(a, 3)
        br = round(b, 3)

        if not profile:
            profile.append({"s_m": ar, "h_m": hl})
            profile.append({"s_m": br, "h_m": hr})
        else:
            if abs(profile[-1]["h_m"] - hl) > 1e-4:
                profile.append({"s_m": ar, "h_m": hl})
            # Merge strictly flat consecutive spans at identical height to keep output compact
            if (
                len(profile) >= 2
                and abs(profile[-2]["h_m"] - hl) <= 1e-4
                and abs(profile[-1]["h_m"] - hl) <= 1e-4
                and abs(hl - hr) <= 1e-4
            ):
                profile[-1]["s_m"] = br
            else:
                profile.append({"s_m": br, "h_m": hr})
    return profile


def _facade_polygon_points(s0: float, s1: float, h: float, roof_type: str) -> list[tuple[float, float]]:
    w = max(0.2, s1 - s0)
    if roof_type == "gable":
        eave = h * 0.80
        return [(s0, 0.0), (s1, 0.0), (s1, eave), (0.5 * (s0 + s1), h), (s0, eave)]
    if roof_type == "hip":
        eave = h * 0.82
        return [(s0, 0.0), (s1, 0.0), (s1, eave), (s0 + 0.74 * w, h), (s0 + 0.26 * w, h), (s0, eave)]
    if roof_type == "terrace":
        step_h = h * 0.72
        inset = 0.14 * w
        return [
            (s0, 0.0),
            (s1, 0.0),
            (s1, step_h),
            (s1 - inset, step_h),
            (s1 - inset, h),
            (s0 + inset, h),
            (s0 + inset, step_h),
            (s0, step_h),
        ]
    # default "flat"
    return [(s0, 0.0), (s1, 0.0), (s1, h), (s0, h)]


def _render_elevation_svg(
    *,
    street_name: str,
    side: str,
    corridor_length_m: float,
    facades: list[dict[str, Any]],
    skyline_profile: list[dict[str, float]],
    effective_max_height_m: float | None,
    height_limit_source: str | None,
    breach_ids: set[str],
    street_wall_continuity_ratio: float,
    compliance_meta: dict[str, Any],
) -> bytes:
    max_h = max((float(f["height_m"]) for f in facades), default=12.0)
    y_base = max(max_h * 1.25, (effective_max_height_m or 0.0) * 1.18, 18.0)

    header_px = 78.0
    footer_px = 52.0
    margin_l = 64.0
    margin_r = 44.0
    plot_target_w = 1240.0
    # Unified strict 1:1 metric aspect ratio (vertical_exaggeration == 1.0, NO vertical stretching)
    px_per_m = max(1.5, min(14.0, plot_target_w / max(corridor_length_m, 1.0)))
    y_top = max(y_base, 140.0 / px_per_m)
    y_px_per_m = px_per_m
    plot_w = corridor_length_m * px_per_m
    plot_h = y_top * y_px_per_m
    svg_w = margin_l + plot_w + margin_r
    svg_h = header_px + plot_h + footer_px

    def sx(sm: float) -> float:
        return margin_l + sm * px_per_m

    def sy(hm: float) -> float:
        return header_px + plot_h - hm * y_px_per_m

    def esc(val: Any) -> str:
        return xml_escape(str(val), {'"': "&quot;"})

    xmp_packet = build_gb45438_xmp_packet(compliance_meta)
    short_label = compliance_meta.get("explicit_short_label") or GB45438_EXPLICIT_SHORT

    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{svg_w:.1f}" height="{svg_h:.1f}" '
            f'viewBox="0 0 {svg_w:.1f} {svg_h:.1f}" preserveAspectRatio="xMidYMid meet">'
        ),
        f"  <title>{esc(street_name)} · 连续街景立面与天际线剖面</title>",
        f"  <metadata>{xmp_packet}</metadata>",
        "  <defs>",
        '    <style>text{font-family:"Microsoft YaHei","PingFang SC","Noto Sans CJK SC","DejaVu Sans",sans-serif;}</style>',
        "  </defs>",
        f'  <rect x="0" y="0" width="{svg_w:.1f}" height="{svg_h:.1f}" fill="#FFFFFF"/>',
    ]

    # 1. Axis & Grid (<g id="elevation_axis">)
    lines.append('  <g id="elevation_axis">')
    h_step = _nice_step(y_top, max_ticks=8)
    hv = 0.0
    while hv <= y_top + 1e-6:
        py = sy(hv)
        stroke = "#0F172A" if hv == 0.0 else "#E2E8F0"
        sw = "2.0" if hv == 0.0 else "0.9"
        lines.append(f'    <line x1="{sx(0.0):.2f}" y1="{py:.2f}" x2="{sx(corridor_length_m):.2f}" y2="{py:.2f}" stroke="{stroke}" stroke-width="{sw}"/>')
        lines.append(f'    <text x="{margin_l - 8:.2f}" y="{py + 3.5:.2f}" text-anchor="end" font-size="9.5" fill="#475569">+{hv:.0f}m</text>')
        hv += h_step
    s_step = _nice_step(corridor_length_m, max_ticks=12)
    sv = 0.0
    while sv <= corridor_length_m + 1e-6:
        px = sx(sv)
        lines.append(f'    <line x1="{px:.2f}" y1="{sy(0.0):.2f}" x2="{px:.2f}" y2="{sy(0.0) + 6:.2f}" stroke="#334155" stroke-width="1.1"/>')
        lines.append(f'    <text x="{px:.2f}" y="{sy(0.0) + 18:.2f}" text-anchor="middle" font-size="9.5" fill="#475569">{sv:.0f}m</text>')
        sv += s_step
    lines.append("  </g>")

    # 2. Facades back-to-front (<g id="elevation_facades">)
    lines.append('  <g id="elevation_facades">')
    ordered = sorted(facades, key=lambda b: (-float(b["setback_from_axis_m"]), float(b["s_start_m"])))
    for b in ordered:
        rspec = BUILDING_ROLE_SPECS[b["role"]]
        is_breach = b["building_id"] in breach_ids
        poly_pts = _facade_polygon_points(float(b["s_start_m"]), float(b["s_end_m"]), float(b["height_m"]), b["roof_type"])
        pts_attr = " ".join(f"{sx(px):.2f},{sy(py):.2f}" for px, py in poly_pts)
        stroke = "#DC2626" if is_breach else rspec["stroke"]
        sw = "2.2" if is_breach else "1.4"
        dash = ' stroke-dasharray="5,2"' if b["role"] == "heritage_protected" else ""
        lines.append(
            f'    <polygon points="{pts_attr}" fill="{rspec["fill"]}" fill-opacity="0.90" '
            f'stroke="{stroke}" stroke-width="{sw}"{dash}/>'
        )
        # Subtle floor horizontal lines (adaptive step for extreme valid heights)
        eave_cap = float(b["height_m"]) * (0.72 if b["roof_type"] == "terrace" else (0.78 if b["roof_type"] in ("gable", "hip") else 0.96))
        fl_step = _floor_line_step(eave_cap, max_lines=24)
        fl = fl_step
        while fl < eave_cap:
            fy = sy(fl)
            lines.append(
                f'    <line x1="{sx(float(b["s_start_m"])) + 2:.2f}" y1="{fy:.2f}" '
                f'x2="{sx(float(b["s_end_m"])) - 2:.2f}" y2="{fy:.2f}" '
                f'stroke="{rspec["stroke"]}" stroke-opacity="0.28" stroke-width="0.7"/>'
            )
            fl += fl_step
        cx = sx(0.5 * (float(b["s_start_m"]) + float(b["s_end_m"])))
        top_y = sy(float(b["height_m"])) - 6.0
        tag = f"{b['name']} ({b['height_m']:.1f}m)"
        if is_breach:
            tag += " [超限]"
        lines.append(
            f'    <text x="{cx:.2f}" y="{top_y:.2f}" text-anchor="middle" '
            f'font-size="9.5" font-weight="600" fill="{"#DC2626" if is_breach else "#0F172A"}">{esc(tag)}</text>'
        )
    lines.append("  </g>")

    # 3. Skyline Envelope (<g id="elevation_skyline">)
    lines.append('  <g id="elevation_skyline">')
    if skyline_profile:
        sky_pts = " ".join(f"{sx(pt['s_m']):.2f},{sy(pt['h_m']):.2f}" for pt in skyline_profile)
        lines.append(
            f'    <polyline points="{sky_pts}" fill="none" stroke="#0F172A" '
            f'stroke-width="2.4" stroke-linejoin="miter"/>'
        )
    lines.append("  </g>")

    # 4. Statutory Height Limit Line (<g id="elevation_height_limit">)
    lines.append('  <g id="elevation_height_limit">')
    if effective_max_height_m is not None:
        hy = sy(effective_max_height_m)
        lines.append(
            f'    <line x1="{sx(0.0):.2f}" y1="{hy:.2f}" x2="{sx(corridor_length_m):.2f}" y2="{hy:.2f}" '
            f'stroke="#DC2626" stroke-width="2.0" stroke-dasharray="9,5"/>'
        )
        src_note = "（已锁定规划条件）" if height_limit_source == "locked_conditions_ledger" else "（参考限高）"
        lines.append(
            f'    <text x="{sx(corridor_length_m) - 6:.2f}" y="{hy - 6:.2f}" text-anchor="end" '
            f'font-size="10.5" font-weight="700" fill="#DC2626">'
            f'法定限高 {effective_max_height_m:.1f}m {esc(src_note)}</text>'
        )
    else:
        lines.append(
            f'    <text x="{sx(corridor_length_m) - 6:.2f}" y="{header_px + 18:.2f}" text-anchor="end" '
            f'font-size="10" fill="#64748B">未核定法定限高（待补录）</text>'
        )
    lines.append("  </g>")

    # 5. Title Block (<g id="elevation_title_block">)
    lines.append('  <g id="elevation_title_block">')
    lines.append(f'    <rect x="0" y="0" width="{svg_w:.1f}" height="{header_px:.1f}" fill="#F8FAFC"/>')
    lines.append(f'    <line x1="0" y1="{header_px:.1f}" x2="{svg_w:.1f}" y2="{header_px:.1f}" stroke="#CBD5E1" stroke-width="1.2"/>')
    lines.append(
        f'    <text x="{margin_l:.1f}" y="30" font-size="18" font-weight="700" fill="#0F172A">'
        f'{esc(street_name)} · 连续街景立面与天际线剖面 ({esc(SIDE_LABELS_CN[side])})</text>'
    )
    breach_txt = f"超限建筑 {len(breach_ids)} 栋" if breach_ids else "限高合规"
    lines.append(
        f'    <text x="{margin_l:.1f}" y="54" font-size="11.5" fill="#475569">'
        f'街段长 {corridor_length_m:.1f}m  |  投影建筑 {len(facades)} 栋  |  '
        f'贴线连续率 {street_wall_continuity_ratio * 100:.1f}%  |  {esc(breach_txt)}  |  比例 1:1 等比米制</text>'
    )
    lines.append(
        f'    <text x="{margin_l:.1f}" y="{svg_h - 12:.1f}" font-size="10" fill="#64748B">'
        f'{esc(short_label)} · UltimateDESIGN L6-E Cartography ({STREETSCAPE_ELEVATION_REV})</text>'
    )
    lines.append("  </g>")
    lines.append("</svg>")

    svg_text = "\n".join(lines)
    _validate_svg_xml(svg_text, ELEVATION_SVG_GROUPS)
    return svg_text.encode("utf-8")


def _render_elevation_png(
    *,
    street_name: str,
    side: str,
    corridor_length_m: float,
    facades: list[dict[str, Any]],
    skyline_profile: list[dict[str, float]],
    effective_max_height_m: float | None,
    height_limit_source: str | None,
    breach_ids: set[str],
    street_wall_continuity_ratio: float,
    compliance_meta: dict[str, Any],
) -> tuple[bytes, int, int]:
    max_h = max((float(f["height_m"]) for f in facades), default=12.0)
    y_base = max(max_h * 1.25, (effective_max_height_m or 0.0) * 1.18, 18.0)

    # Unified strict 1:1 metric scale (vertical_exaggeration == 1.0, adjustable='box' -> 0 Matplotlib warnings)
    fig_w = 11.0
    ax_w_in = fig_w * 0.88
    in_per_m = ax_w_in / max(corridor_length_m, 1.0)
    y_top = max(y_base, 1.5 / in_per_m)
    ax_h_in = y_top * in_per_m
    fig_h = max(4.2, min(9.0, ax_h_in + 1.6))
    fig = Figure(figsize=(fig_w, fig_h), dpi=300, facecolor="#FFFFFF")
    FigureCanvasAgg(fig)
    ax = fig.add_axes([0.07, 0.14, 0.88, 0.70])
    ax.set_facecolor("#FFFFFF")
    ax.set_xlim(0.0, corridor_length_m)
    ax.set_ylim(0.0, y_top)
    ax.set_aspect("equal", adjustable="box")
    ax.grid(axis="y", color="#E2E8F0", linewidth=0.7, zorder=0)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_xlabel("沿街里程 Stationing (m)", fontsize=8.5, color="#334155")
    ax.set_ylabel("建筑高度 Elevation (m)", fontsize=8.5, color="#334155")
    ax.tick_params(labelsize=7.5, colors="#475569")

    ordered = sorted(facades, key=lambda b: (-float(b["setback_from_axis_m"]), float(b["s_start_m"])))
    for b in ordered:
        rspec = BUILDING_ROLE_SPECS[b["role"]]
        is_breach = b["building_id"] in breach_ids
        pts = _facade_polygon_points(float(b["s_start_m"]), float(b["s_end_m"]), float(b["height_m"]), b["roof_type"])
        ax.add_patch(
            MplPolygon(
                pts,
                closed=True,
                facecolor=rspec["fill"],
                alpha=0.90,
                edgecolor="#DC2626" if is_breach else rspec["stroke"],
                linewidth=1.5 if is_breach else 1.0,
                linestyle="--" if b["role"] == "heritage_protected" else "-",
                zorder=3,
            )
        )
        cx = 0.5 * (float(b["s_start_m"]) + float(b["s_end_m"]))
        ax.text(
            cx,
            float(b["height_m"]) + max(0.8, y_top * 0.02),
            f"{b['name']}\n{b['height_m']:.1f}m",
            ha="center",
            va="bottom",
            fontsize=6.2,
            fontweight="bold",
            color="#DC2626" if is_breach else "#0F172A",
            zorder=5,
        )

    if skyline_profile:
        ax.plot(
            [pt["s_m"] for pt in skyline_profile],
            [pt["h_m"] for pt in skyline_profile],
            color="#0F172A",
            linewidth=1.9,
            zorder=4,
        )

    if effective_max_height_m is not None:
        ax.axhline(effective_max_height_m, color="#DC2626", linestyle="--", linewidth=1.5, zorder=5)
        src_note = "（已锁定规划条件）" if height_limit_source == "locked_conditions_ledger" else ""
        ax.text(
            corridor_length_m * 0.99,
            effective_max_height_m + max(0.7, y_top * 0.018),
            f"法定限高 {effective_max_height_m:.1f}m {src_note}",
            ha="right",
            va="bottom",
            fontsize=7.5,
            fontweight="bold",
            color="#DC2626",
            zorder=6,
        )

    fig.text(0.07, 0.935, f"{street_name} · 连续街景立面与天际线剖面 ({SIDE_LABELS_CN[side]})", fontsize=12, fontweight="bold", color="#0F172A")
    fig.text(
        0.07,
        0.885,
        f"街段长 {corridor_length_m:.1f}m  |  投影建筑 {len(facades)} 栋  |  "
        f"贴线连续率 {street_wall_continuity_ratio * 100:.1f}%  |  比例 1:1 等比米制",
        fontsize=8.5,
        color="#475569",
    )
    short_label = compliance_meta.get("explicit_short_label") or GB45438_EXPLICIT_SHORT
    fig.text(0.07, 0.025, f"{short_label} · UltimateDESIGN L6-E ({STREETSCAPE_ELEVATION_REV})", fontsize=7.5, color="#64748B")

    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=300, facecolor="#FFFFFF")
    raw_png = buf.getvalue()
    stamped = stamp_png_gb45438(raw_png, compliance_meta)
    return stamped, int(round(fig_w * 300)), int(round(fig_h * 300))


def compile_streetscape_elevation(
    *,
    street_name: str,
    road_geometry: dict[str, Any],
    buildings: list[dict[str, Any]] | dict[str, Any],
    side: str = "north",
    corridor_depth_m: float = 35.0,
    locked_max_height_m: float | None = None,
    project_dir: Path | str | None = None,
    project_id: str | None = None,
    design_id: str | None = None,
    origin: str = "ai",
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
    write_artifacts: bool = True,
) -> dict[str, Any]:
    """Project corridor buildings onto a road polyline to compile continuous streetscape elevation & skyline."""
    clean_name = _clean_street_name(street_name)
    if not isinstance(side, str) or side.strip().lower() not in VALID_ELEVATION_SIDES:
        raise ValueError(f"side 仅支持 {sorted(VALID_ELEVATION_SIDES)}: {side!r}")
    norm_side = side.strip().lower()
    depth_m = _parse_float(
        corridor_depth_m, "corridor_depth_m", exclusive_min=0.0, max_val=_MAX_CORRIDOR_DEPTH_M
    )
    caller_max_h = _parse_float(
        locked_max_height_m, "locked_max_height_m", optional=True, exclusive_min=0.0, max_val=_MAX_BUILDING_HEIGHT_M
    )
    assert depth_m is not None
    norm_origin = _validate_origin(origin)
    norm_write = _parse_bool(write_artifacts, "write_artifacts", default=True)
    norm_crs = _normalize_analysis_crs(analysis_crs)
    clean_design_id = _resolve_design_id(design_id, "elev")

    road_wgs = _extract_road_line(road_geometry)
    parsed_buildings = _extract_building_records(buildings)

    # Pull locked max_height_m from L6-A conditions_ledger (strictly read-only; locked takes precedence!)
    effective_max_height_m: float | None = caller_max_h
    height_limit_source: str | None = "caller" if caller_max_h is not None else None
    locked_meta: dict[str, Any] = {
        "locked_active": False,
        "locked_revision": None,
        "conditions_digest": None,
        "locked_condition_enforced": False,
    }
    if project_dir is not None and project_id:
        eff_locked, raw_lock_meta = resolve_effective_planning_conditions(project_dir, project_id)
        if raw_lock_meta.get("locked_active") and eff_locked.get("max_height_m") is not None:
            effective_max_height_m = round(float(eff_locked["max_height_m"]), 3)
            height_limit_source = "locked_conditions_ledger"
            locked_meta = {
                "locked_active": True,
                "locked_revision": raw_lock_meta.get("locked_revision"),
                "conditions_digest": raw_lock_meta.get("conditions_digest"),
                "locked_condition_enforced": True,
            }

    # Build ONE unified metric CRS analysis plane
    geom_pool: list[BaseGeometry] = [road_wgs] + [b["wgs_geom"] for b in parsed_buildings]
    try:
        plane = build_analysis_plane(geom_pool, crs=crs, analysis_crs=norm_crs)
        road_proj = _single_road_linestring(_ensure_valid(plane.project(road_wgs)))
    except (*_GEOM_ERRORS, KeyError, TypeError) as exc:
        raise ValueError(f"坐标系投影或道路几何处理失败: {exc}") from exc
    corridor_length_m = round(float(road_proj.length), 3)
    if corridor_length_m <= 0.1:
        raise ValueError("road_geometry 长度过短（需大于 0.1m）。")

    normal_sign, fallback_cardinal = _resolve_side_sign(road_proj, norm_side)

    corridor_candidates: list[dict[str, Any]] = []
    for b in parsed_buildings:
        try:
            b_proj = _ensure_valid(plane.project(b["wgs_geom"]))
        except (*_GEOM_ERRORS, KeyError, TypeError) as exc:
            raise ValueError(f"建筑 {b['building_id']} 几何投影失败: {exc}") from exc
        min_dist = float(b_proj.distance(road_proj))
        if min_dist > depth_m + 1e-6:
            continue
        centroid = b_proj.centroid
        s_c = float(road_proj.project(centroid))
        q_pt = road_proj.interpolate(s_c)
        vx = float(centroid.x - q_pt.x)
        vy = float(centroid.y - q_pt.y)
        if normal_sign is not None:
            nl_x, nl_y = _local_left_normal(road_proj, s_c)
            signed_off = vx * (normal_sign * nl_x) + vy * (normal_sign * nl_y)
            if signed_off <= 1e-6:
                continue
        else:
            assert fallback_cardinal is not None
            vnorm = math.hypot(vx, vy)
            if vnorm <= 1e-6:
                continue
            cos_align = (vx * fallback_cardinal[0] + vy * fallback_cardinal[1]) / vnorm
            if cos_align <= _CARDINAL_COSINE_MIN:
                continue
        s_start, s_end = _building_stationing_span(road_proj, b_proj)
        if s_end - s_start < 1e-2:
            continue
        corridor_candidates.append({
            "building_id": b["building_id"],
            "name": b["name"],
            "role": b["role"],
            "roof_type": b["roof_type"],
            "height_m": b["height_m"],
            "height_source": b["height_source"],
            "s_start_m": round(s_start, 3),
            "s_end_m": round(s_end, 3),
            "facade_width_m": round(s_end - s_start, 3),
            "setback_from_axis_m": round(min_dist, 3),
            "_proj_geom": b_proj,
        })

    corridor_axis_geo = safe_geojson_output(plane, road_proj)
    axis_feature = (
        {
            "type": "Feature",
            "geometry": corridor_axis_geo,
            "properties": {
                "layer": "streetscape_corridor_axis",
                "street_name": clean_name,
                "side": norm_side,
                "corridor_length_m": corridor_length_m,
                "corridor_depth_m": round(depth_m, 3),
            },
        }
        if corridor_axis_geo is not None
        else None
    )

    compliance_meta = build_gb45438_metadata(
        origin=norm_origin,
        content_type="image",
        content_text=f"{clean_design_id}:{clean_name}:{norm_side}:{corridor_length_m}",
        provider="UltimateDESIGN-Harness-L6E",
        model_name="streetscape-elevation-compiler",
        project_id=project_id,
    )

    # C3 Honesty gate 1: no buildings on selected side within corridor depth
    if not corridor_candidates:
        return {
            "operator_rev": STREETSCAPE_ELEVATION_REV,
            "design_id": clean_design_id,
            "design_kind": "streetscape_elevation",
            "street_name": clean_name,
            "side": norm_side,
            "side_label": SIDE_LABELS_CN[norm_side],
            "analysis_crs": plane.dst.to_string(),
            "status": "insufficient_data",
            "reason_code": "NO_CORRIDOR_BUILDINGS",
            "corridor_depth_m": round(depth_m, 3),
            "corridor_length_m": corridor_length_m,
            "locked_max_height_m": effective_max_height_m,
            "height_limit_source": height_limit_source,
            "locked_conditions": locked_meta,
            "projected_building_count": 0,
            "missing_height_building_ids": [],
            "max_facade_height_m": None,
            "min_facade_height_m": None,
            "mean_facade_height_m": None,
            "street_wall_continuity_ratio": None,
            "height_limit_breach_ids": [],
            "skyline_profile": [],
            "buildings": [],
            "warnings": [],
            "artifacts": {},
            "persisted": False,
            "overlay_geojson": {
                "type": "FeatureCollection",
                "features": [axis_feature] if axis_feature is not None else [],
            },
            "compliance": compliance_meta,
            "disclaimer": LEGAL_DISCLAIMER,
        }

    missing_height_ids = [c["building_id"] for c in corridor_candidates if c["height_m"] is None]
    valid_facades = [c for c in corridor_candidates if c["height_m"] is not None]

    # C3 Honesty gate 2: corridor buildings exist, but ALL lack numeric height_m / floors
    if not valid_facades:
        return {
            "operator_rev": STREETSCAPE_ELEVATION_REV,
            "design_id": clean_design_id,
            "design_kind": "streetscape_elevation",
            "street_name": clean_name,
            "side": norm_side,
            "side_label": SIDE_LABELS_CN[norm_side],
            "analysis_crs": plane.dst.to_string(),
            "status": "insufficient_data",
            "reason_code": "MISSING_BUILDING_HEIGHTS",
            "corridor_depth_m": round(depth_m, 3),
            "corridor_length_m": corridor_length_m,
            "locked_max_height_m": effective_max_height_m,
            "height_limit_source": height_limit_source,
            "locked_conditions": locked_meta,
            "projected_building_count": 0,
            "missing_height_building_ids": missing_height_ids,
            "max_facade_height_m": None,
            "min_facade_height_m": None,
            "mean_facade_height_m": None,
            "street_wall_continuity_ratio": None,
            "height_limit_breach_ids": [],
            "skyline_profile": [],
            "buildings": [],
            "warnings": [],
            "artifacts": {},
            "persisted": False,
            "overlay_geojson": {
                "type": "FeatureCollection",
                "features": [axis_feature] if axis_feature is not None else [],
            },
            "compliance": compliance_meta,
            "disclaimer": LEGAL_DISCLAIMER,
        }

    valid_facades.sort(key=lambda b: (float(b["s_start_m"]), float(b["setback_from_axis_m"]), b["building_id"]))
    heights = [float(b["height_m"]) for b in valid_facades]
    max_facade_h = round(max(heights), 3)
    min_facade_h = round(min(heights), 3)
    mean_facade_h = round(sum(heights) / len(heights), 3)
    continuity_ratio = _compute_street_wall_continuity(valid_facades, corridor_length_m)
    skyline_profile = _compute_skyline_profile(valid_facades, corridor_length_m)

    breach_ids: list[str] = []
    if effective_max_height_m is not None:
        breach_ids = [
            b["building_id"]
            for b in valid_facades
            if float(b["height_m"]) > effective_max_height_m + 1e-6
        ]
    breach_set = set(breach_ids)

    warnings: list[dict[str, Any]] = []
    if missing_height_ids:
        warnings.append({
            "code": "PARTIAL_MISSING_BUILDING_HEIGHTS",
            "severity": "warning",
            "building_ids": missing_height_ids,
            "message": f"{len(missing_height_ids)} 栋沿街建筑缺少高度/层数数据，已诚实排除出天际线统计。",
        })
    if breach_ids and effective_max_height_m is not None:
        warnings.append({
            "code": "HEIGHT_LIMIT_BREACH",
            "severity": "warning",
            "building_ids": breach_ids,
            "locked_max_height_m": effective_max_height_m,
            "message": f"{len(breach_ids)} 栋建筑超过法定限高 {effective_max_height_m:.1f}m。",
        })

    overlay_features: list[dict[str, Any]] = []
    if axis_feature is not None:
        overlay_features.append(axis_feature)

    public_buildings: list[dict[str, Any]] = []
    for b in valid_facades:
        is_breach = b["building_id"] in breach_set
        b_pub = {
            "building_id": b["building_id"],
            "name": b["name"],
            "role": b["role"],
            "roof_type": b["roof_type"],
            "height_m": b["height_m"],
            "height_source": b["height_source"],
            "s_start_m": b["s_start_m"],
            "s_end_m": b["s_end_m"],
            "facade_width_m": b["facade_width_m"],
            "setback_from_axis_m": b["setback_from_axis_m"],
            "breaches_height_limit": is_breach,
        }
        public_buildings.append(b_pub)
        b_geo = safe_geojson_output(plane, b["_proj_geom"])
        if b_geo is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": b_geo,
                "properties": {
                    "layer": "streetscape_facade_building",
                    **b_pub,
                },
            })

    # Pre-validate export paths BEFORE rendering, save_design, and mkdir (B1/B2)
    targets: dict[str, Path] = {}
    carto_dir: Path | None = None
    will_persist_disk = norm_write and project_dir is not None
    if will_persist_disk:
        assert project_dir is not None
        for fmt_key in ("svg", "png"):
            tpath, cdir = _artifact_file_path(project_dir, clean_design_id, fmt_key)
            targets[fmt_key] = tpath
            carto_dir = cdir

    svg_bytes = _render_elevation_svg(
        street_name=clean_name,
        side=norm_side,
        corridor_length_m=corridor_length_m,
        facades=public_buildings,
        skyline_profile=skyline_profile,
        effective_max_height_m=effective_max_height_m,
        height_limit_source=height_limit_source,
        breach_ids=breach_set,
        street_wall_continuity_ratio=continuity_ratio,
        compliance_meta=compliance_meta,
    )
    png_bytes, png_w, png_h = _render_elevation_png(
        street_name=clean_name,
        side=norm_side,
        corridor_length_m=corridor_length_m,
        facades=public_buildings,
        skyline_profile=skyline_profile,
        effective_max_height_m=effective_max_height_m,
        height_limit_source=height_limit_source,
        breach_ids=breach_set,
        street_wall_continuity_ratio=continuity_ratio,
        compliance_meta=compliance_meta,
    )

    artifacts_meta: dict[str, Any] = {
        "svg": {
            "format": "svg",
            "bytes": len(svg_bytes),
            "sha256": sha256(svg_bytes).hexdigest(),
            "groups": list(ELEVATION_SVG_GROUPS),
            "vertical_exaggeration": 1.0,
            "xml_verified": True,
            "path": None,
            "rel_path": None,
        },
        "png": {
            "format": "png",
            "bytes": len(png_bytes),
            "sha256": sha256(png_bytes).hexdigest(),
            "width_px": png_w,
            "height_px": png_h,
            "dpi": 300,
            "vertical_exaggeration": 1.0,
            "gb45438_stamped": True,
            "path": None,
            "rel_path": None,
        },
    }

    result: dict[str, Any] = {
        "operator_rev": STREETSCAPE_ELEVATION_REV,
        "design_id": clean_design_id,
        "design_kind": "streetscape_elevation",
        "street_name": clean_name,
        "side": norm_side,
        "side_label": SIDE_LABELS_CN[norm_side],
        "analysis_crs": plane.dst.to_string(),
        "status": "ok",
        "reason_code": "OK" if not breach_ids else "HEIGHT_LIMIT_BREACH_DETECTED",
        "vertical_exaggeration": 1.0,
        "corridor_depth_m": round(depth_m, 3),
        "corridor_length_m": corridor_length_m,
        "locked_max_height_m": effective_max_height_m,
        "height_limit_source": height_limit_source,
        "locked_conditions": locked_meta,
        "projected_building_count": len(public_buildings),
        "missing_height_building_ids": missing_height_ids,
        "max_facade_height_m": max_facade_h,
        "min_facade_height_m": min_facade_h,
        "mean_facade_height_m": mean_facade_h,
        "street_wall_continuity_ratio": continuity_ratio,
        "height_limit_breach_ids": breach_ids,
        "skyline_profile": skyline_profile,
        "buildings": public_buildings,
        "warnings": warnings,
        "artifacts": artifacts_meta,
        "persisted": False,
        "overlay_geojson": {
            "type": "FeatureCollection",
            "features": overlay_features,
        },
        "compliance": compliance_meta,
        "disclaimer": LEGAL_DISCLAIMER,
    }

    if will_persist_disk:
        assert project_dir is not None and carto_dir is not None
        for fmt_key in ("svg", "png"):
            artifacts_meta[fmt_key]["path"] = str(targets[fmt_key])
            artifacts_meta[fmt_key]["rel_path"] = f"harness_exports/cartography/{clean_design_id}.{fmt_key}"

        if project_id is not None:
            request_snapshot = {
                "street_name": clean_name,
                "side": norm_side,
                "corridor_depth_m": round(depth_m, 3),
                "caller_max_height_m": caller_max_h,
                "effective_max_height_m": effective_max_height_m,
                "crs": crs,
                "analysis_crs": plane.dst.to_string(),
                "building_count_input": len(parsed_buildings),
                "origin": norm_origin,
            }
            StreetSectionStore(project_dir, project_id).save_design(
                design_id=clean_design_id,
                design_kind="streetscape_elevation",
                street_name=clean_name,
                request_payload=request_snapshot,
                result=result,
                artifacts=artifacts_meta,
            )
            result["persisted"] = True

        carto_dir.mkdir(parents=True, exist_ok=True)
        targets["svg"].write_bytes(svg_bytes)
        targets["png"].write_bytes(png_bytes)
    else:
        _cache_artifact_bytes(clean_design_id, "svg", svg_bytes, project_id=project_id)
        _cache_artifact_bytes(clean_design_id, "png", png_bytes, project_id=project_id)

    return result


# ---------------------------------------------------------------------------
# Part 3: Isolated Read-Only-Safe DuckDB Store (`street_section_designs`)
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
    if iv <= 0:
        raise StoreError("INVALID_LIMIT", status_code=400)
    return min(100, iv)


def _validate_design_kind(kind: Any) -> str:
    if not isinstance(kind, str) or kind.strip().lower() not in ALLOWED_DESIGN_KINDS:
        raise StoreError("INVALID_DESIGN_KIND", status_code=400)
    return kind.strip().lower()


def _init_street_section_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS street_section_designs (
            design_id VARCHAR NOT NULL,
            project_id VARCHAR NOT NULL,
            design_kind VARCHAR NOT NULL,
            street_name VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            request_json VARCHAR NOT NULL,
            result_json VARCHAR NOT NULL,
            artifacts_json VARCHAR NOT NULL,
            seq_no BIGINT NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, design_id)
        )
    """)


class StreetSectionStore:
    """Isolated read-only-safe DuckDB store for street cross-sections and streetscape elevations
    inside `<project_dir>/harness-proposals.duckdb` (`street_section_designs`)."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_detail(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "design_id": row[0],
            "project_id": row[1],
            "design_kind": row[2],
            "street_name": row[3],
            "status": row[4],
            "reason_code": row[5],
            "request": _safe_json_dict(row[6]),
            "result": _safe_json_dict(row[7]),
            "artifacts": _safe_json_dict(row[8]),
            "created_at": row[9],
        }

    @staticmethod
    def _row_to_summary(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "design_id": row[0],
            "project_id": row[1],
            "design_kind": row[2],
            "street_name": row[3],
            "status": row[4],
            "reason_code": row[5],
            "result": _safe_json_dict(row[6]),
            "artifacts": _safe_json_dict(row[7]),
            "created_at": row[8],
        }

    def save_design(
        self,
        *,
        design_kind: str,
        street_name: str,
        request_payload: dict[str, Any],
        result: dict[str, Any],
        artifacts: dict[str, Any] | None = None,
        design_id: str | None = None,
    ) -> dict[str, Any]:
        clean_kind = _validate_design_kind(design_kind)
        try:
            clean_name = _clean_street_name(street_name)
        except ValueError as exc:
            raise StoreError("INVALID_STREET_NAME", status_code=400) from exc
        if not isinstance(request_payload, dict):
            raise StoreError("INVALID_REQUEST_PAYLOAD")
        if not isinstance(result, dict):
            raise StoreError("INVALID_RESULT_PAYLOAD")
        if artifacts is not None and not isinstance(artifacts, dict):
            raise StoreError("INVALID_ARTIFACTS_PAYLOAD")

        prefix = "sec" if clean_kind == "cross_section" else "elev"
        clean_id = (
            _validate_safe_design_id(design_id)
            if design_id is not None
            else f"{prefix}_{uuid4().hex[:12]}"
        )
        status = str(result.get("status") or "ok")[:32]
        reason_code = str(result.get("reason_code") or "")[:64]
        req_json = _encode(request_payload)
        res_json = _encode(result)
        art_json = _encode(artifacts if artifacts is not None else result.get("artifacts", {}))
        now = _now_iso()

        with _DB_LOCK:
            path = _db_path(self.folder)
            self.folder.mkdir(parents=True, exist_ok=True)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_street_section_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    seq_row = db.execute(
                        "SELECT COALESCE(MAX(seq_no), 0) + 1 FROM street_section_designs WHERE project_id = ?",
                        [self.project_id],
                    ).fetchone()
                    next_seq = int(seq_row[0]) if seq_row and seq_row[0] is not None else 1
                    db.execute(
                        """
                        INSERT INTO street_section_designs(
                            design_id, project_id, design_kind, street_name, status, reason_code,
                            request_json, result_json, artifacts_json, seq_no, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            clean_id,
                            self.project_id,
                            clean_kind,
                            clean_name,
                            status,
                            reason_code,
                            req_json,
                            res_json,
                            art_json,
                            next_seq,
                            now,
                        ],
                    )
                    db.execute("COMMIT")
                except duckdb.ConstraintException as exc:
                    _safe_rollback(db)
                    raise StoreError("DUPLICATE_DESIGN_ID", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "design_id": clean_id,
            "project_id": self.project_id,
            "design_kind": clean_kind,
            "street_name": clean_name,
            "status": status,
            "reason_code": reason_code,
            "created_at": now,
        }

    def get_design(self, design_id: str) -> dict[str, Any] | None:
        clean_id = _validate_safe_design_id(design_id)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "street_section_designs"):
                    return None
                row = db.execute(
                    """
                    SELECT design_id, project_id, design_kind, street_name, status, reason_code,
                           request_json, result_json, artifacts_json, created_at
                    FROM street_section_designs
                    WHERE project_id = ? AND design_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                if row is None:
                    return None
                return self._row_to_detail(row)

    def list_designs(
        self,
        *,
        design_kind: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        cap = _parse_store_limit(limit)
        clean_kind = _validate_design_kind(design_kind) if design_kind is not None else None
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "street_section_designs"):
                    return []
                if clean_kind is not None:
                    rows = db.execute(
                        """
                        SELECT design_id, project_id, design_kind, street_name, status, reason_code,
                               result_json, artifacts_json, created_at
                        FROM street_section_designs
                        WHERE project_id = ? AND design_kind = ?
                        ORDER BY created_at DESC, seq_no DESC, design_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, clean_kind, cap],
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT design_id, project_id, design_kind, street_name, status, reason_code,
                               result_json, artifacts_json, created_at
                        FROM street_section_designs
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, design_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, cap],
                    ).fetchall()
                return [self._row_to_summary(row) for row in rows]

    def get_latest_design(self, *, design_kind: str | None = None) -> dict[str, Any] | None:
        clean_kind = _validate_design_kind(design_kind) if design_kind is not None else None
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "street_section_designs"):
                    return None
                if clean_kind is not None:
                    row = db.execute(
                        """
                        SELECT design_id, project_id, design_kind, street_name, status, reason_code,
                               request_json, result_json, artifacts_json, created_at
                        FROM street_section_designs
                        WHERE project_id = ? AND design_kind = ?
                        ORDER BY created_at DESC, seq_no DESC, design_id DESC
                        LIMIT 1
                        """,
                        [self.project_id, clean_kind],
                    ).fetchone()
                else:
                    row = db.execute(
                        """
                        SELECT design_id, project_id, design_kind, street_name, status, reason_code,
                               request_json, result_json, artifacts_json, created_at
                        FROM street_section_designs
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, design_id DESC
                        LIMIT 1
                        """,
                        [self.project_id],
                    ).fetchone()
                if row is None:
                    return None
                return self._row_to_detail(row)
