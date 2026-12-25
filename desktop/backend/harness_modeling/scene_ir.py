"""Unified CityJSON 2.0-aligned UrbanDesignSceneIR, read-only workspace builder, semantic editor & DuckDB store.

Strict Invariants:
- `workspace.duckdb` is STRICTLY read-only (accessed exclusively via `ReadOnlyHarnessMCPServer._workspace_ro`).
- All Scene IR snapshots and export receipts persist exclusively inside `<project_dir>/harness-proposals.duckdb`
  via `_DB_LOCK` and `_DB_CONFIG`.
- Zero LLM raw coordinate hand-writing: `apply_semantic_edit()` accepts ONLY parametric semantic operations
  and rejects raw geometry/coordinate keys.
- All local 3D geometry is stored in projected CGCS2000 local meters `(x - x0, y - y0, z)` alongside exact
  CityJSON 2.0 `transform` (`scale`, `translate`) and `metadata.referenceSystem` for lossless GIS roundtrip.
"""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

import duckdb
from pyproj import CRS, Transformer
from shapely import affinity, force_2d
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Polygon, mapping, shape
from shapely.ops import transform as shapely_transform, unary_union

from desktop.backend.harness_s5.readonly_mcp import (
    ReadOnlyHarnessMCPServer,
    _main_tables,
    _table_columns,
)
from desktop.backend.harness_s6.compliance import GB45438_STANDARD, resolve_cgcs2000_crs
from desktop.backend.harness_sp1.store import (
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _encode,
    _init_tables,
)

SCENE_IR_SCHEMA_VERSION = "cityjson-ud-2.0.v1"

ALLOWED_ROOF_TYPES = frozenset({"flat", "gable", "hip", "terrace"})
ALLOWED_BUILDING_ROLES = frozenset({"existing", "proposed"})
ALLOWED_BUILDING_SENSITIVITIES = frozenset({"residential", "special_sensitive", "commercial_exempt"})
ALLOWED_SEMANTIC_OPS = frozenset({
    "set_building_floors",
    "set_podium_tower",
    "set_roof_type",
    "set_material",
    "set_parcel_setback",
    "add_camera",
    "remove_proposed_building",
})
ALLOWED_ORIGINS = frozenset({"human", "ai", "ai_edited"})

_FORBIDDEN_COORD_KEYS = frozenset({
    "coordinates",
    "geometry",
    "geojson",
    "vertices",
    "points",
    "rings",
    "footprint_local_m",
    "tower_footprint_local_m",
    "lat",
    "lon",
    "x",
    "y",
})

MATERIAL_PALETTE: dict[str, dict[str, Any]] = {
    "proposed_concrete": {
        "label": "清水混凝土（拟建主体）",
        "rgba": [0.91, 0.88, 0.82, 1.0],
        "rgb255": [232, 224, 209],
        "hex": "#e8e0d1",
        "metallic": 0.05,
        "roughness": 0.72,
        "opacity": 1.0,
    },
    "proposed_glass": {
        "label": "低反射玻璃幕墙（塔楼）",
        "rgba": [0.58, 0.75, 0.88, 0.92],
        "rgb255": [148, 191, 224],
        "hex": "#94bfe0",
        "metallic": 0.25,
        "roughness": 0.18,
        "opacity": 0.92,
    },
    "proposed_warm_stone": {
        "label": "暖灰石材（裙房/公建）",
        "rgba": [0.85, 0.79, 0.70, 1.0],
        "rgb255": [217, 201, 179],
        "hex": "#d9c9b3",
        "metallic": 0.05,
        "roughness": 0.65,
        "opacity": 1.0,
    },
    "proposed_brick": {
        "label": "红灰砖墙（有机更新风貌）",
        "rgba": [0.73, 0.47, 0.38, 1.0],
        "rgb255": [186, 120, 97],
        "hex": "#ba7861",
        "metallic": 0.02,
        "roughness": 0.82,
        "opacity": 1.0,
    },
    "existing_gray": {
        "label": "现状保留建筑灰白模",
        "rgba": [0.74, 0.76, 0.79, 1.0],
        "rgb255": [189, 194, 201],
        "hex": "#bdc2c9",
        "metallic": 0.02,
        "roughness": 0.85,
        "opacity": 1.0,
    },
    "heritage_timber": {
        "label": "历史风貌木构/青砖",
        "rgba": [0.62, 0.50, 0.40, 1.0],
        "rgb255": [158, 128, 102],
        "hex": "#9e8066",
        "metallic": 0.02,
        "roughness": 0.84,
        "opacity": 1.0,
    },
    "roof_slate": {
        "label": "深灰坡屋面瓦",
        "rgba": [0.36, 0.40, 0.45, 1.0],
        "rgb255": [92, 102, 115],
        "hex": "#5c6673",
        "metallic": 0.08,
        "roughness": 0.75,
        "opacity": 1.0,
    },
    "road_asphalt": {
        "label": "城市道路沥青",
        "rgba": [0.38, 0.41, 0.46, 1.0],
        "rgb255": [97, 105, 117],
        "hex": "#616975",
        "metallic": 0.0,
        "roughness": 0.90,
        "opacity": 1.0,
    },
    "green_park": {
        "label": "公园与生态绿地",
        "rgba": [0.46, 0.68, 0.44, 1.0],
        "rgb255": [117, 173, 112],
        "hex": "#75ad70",
        "metallic": 0.0,
        "roughness": 0.92,
        "opacity": 1.0,
    },
    "plaza_stone": {
        "label": "硬质广场铺装",
        "rgba": [0.83, 0.81, 0.77, 1.0],
        "rgb255": [212, 207, 196],
        "hex": "#d4cfc4",
        "metallic": 0.0,
        "roughness": 0.86,
        "opacity": 1.0,
    },
    "water_blue": {
        "label": "城市水体",
        "rgba": [0.36, 0.62, 0.82, 0.95],
        "rgb255": [92, 158, 209],
        "hex": "#5c9ed1",
        "metallic": 0.12,
        "roughness": 0.14,
        "opacity": 0.95,
    },
    "ground_slab": {
        "label": "基地底板（极浅暖灰）",
        "rgba": [0.94, 0.94, 0.93, 1.0],
        "rgb255": [240, 240, 237],
        "hex": "#f0f0ed",
        "metallic": 0.0,
        "roughness": 0.95,
        "opacity": 1.0,
    },
    "boundary_red": {
        "label": "规划红线标识",
        "rgba": [0.86, 0.20, 0.22, 1.0],
        "rgb255": [219, 51, 56],
        "hex": "#db3338",
        "metallic": 0.0,
        "roughness": 0.70,
        "opacity": 1.0,
    },
}

_GREEN_CODE_RE = re.compile(r"^(?:G|G[123]\d?|EG|14|140[123])$", re.I)
_WATER_CODE_RE = re.compile(r"^(?:E1|E11|17|170\d)$", re.I)
_ROAD_WIDTH_BY_CLASS: dict[str, float] = {
    "motorway": 32.0,
    "trunk": 28.0,
    "primary": 24.0,
    "secondary": 18.0,
    "tertiary": 14.0,
    "residential": 9.0,
    "branch": 8.0,
    "service": 6.0,
    "living_street": 7.0,
    "pedestrian": 5.0,
    "footway": 3.5,
    "path": 3.0,
}


class SceneIRError(StoreError):
    """Domain validation / persistence error with HTTP-friendly status code."""

    def __init__(self, code: str, status_code: int = 422, detail: str | None = None):
        super().__init__(str(code), int(status_code))
        self.detail = detail or self.code


@dataclass
class UrbanDesignSceneIR:
    """Thin typed wrapper around the canonical CityJSON 2.0 Scene IR dictionary."""

    data: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return deepcopy(self.data)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "UrbanDesignSceneIR":
        if not isinstance(raw, dict):
            raise SceneIRError("INVALID_SCENE_IR")
        return cls(data=recompute_scene_metrics(deepcopy(raw)))

    @property
    def scene_id(self) -> str:
        return str(self.data.get("scene_id") or "")

    @property
    def project_id(self) -> str:
        return str(self.data.get("project_id") or "")

    @property
    def scene_revision(self) -> int:
        return int(self.data.get("scene_revision") or 1)

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def __getitem__(self, key: str) -> Any:
        return self.data[key]


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _is_num(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        return False
    return math.isfinite(float(val))


def _opt_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    if not _is_num(val):
        return None
    return float(val)


def _safe_json_loads(raw: Any, default: Any = None) -> Any:
    if not isinstance(raw, str) or not raw.strip():
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _round_ring(coords: Any, digits: int = 3) -> list[list[float]]:
    pts = [[round(float(c[0]), digits), round(float(c[1]), digits)] for c in coords]
    if len(pts) >= 3 and pts[0] != pts[-1]:
        pts.append(list(pts[0]))
    return pts


def _round_line(coords: Any, digits: int = 3) -> list[list[float]]:
    return [[round(float(c[0]), digits), round(float(c[1]), digits)] for c in coords]


def _ring_to_polygon(ring: list[list[float]], holes: list[list[list[float]]] | None = None) -> Polygon | None:
    if not isinstance(ring, list) or len(ring) < 3:
        return None
    try:
        poly = Polygon(ring, holes or [])
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty:
            return None
        if isinstance(poly, MultiPolygon):
            poly = max(poly.geoms, key=lambda p: p.area)
        if not isinstance(poly, Polygon) or poly.area < 1e-4:
            return None
        return poly
    except Exception:
        return None


def _short_span_m(poly: Polygon) -> float:
    try:
        mrr = poly.minimum_rotated_rectangle
        coords = list(mrr.exterior.coords)
        if len(coords) >= 4:
            e1 = math.hypot(coords[1][0] - coords[0][0], coords[1][1] - coords[0][1])
            e2 = math.hypot(coords[2][0] - coords[1][0], coords[2][1] - coords[1][1])
            return max(1.0, min(e1, e2))
    except Exception:
        pass
    minx, miny, maxx, maxy = poly.bounds
    return max(1.0, min(maxx - minx, maxy - miny))


def _resolve_metric_crs(lon: float, lat: float, crs_mode: str = "cgcs2000_3deg") -> str:
    """Resolve authoritative CGCS2000 projected CRS inside China; safe UTM fallback outside China."""
    if 73.5 <= lon <= 136.5 and 0.0 <= lat <= 55.0:
        return resolve_cgcs2000_crs(crs_mode=crs_mode, centroid_lon=lon, centroid_lat=lat)
    zone = max(1, min(60, int(math.floor((lon + 180.0) / 6.0)) + 1))
    epsg = (32600 if lat >= 0.0 else 32700) + zone
    return f"EPSG:{epsg}"


def _compute_tower_footprint(
    podium_poly: Polygon,
    tower_floors: int,
    tower_footprint_ratio: float,
    stepback_m: float,
) -> list[list[float]] | None:
    if tower_floors <= 0:
        return None
    ratio = max(0.15, min(1.0, float(tower_footprint_ratio)))
    cand: Polygon | None = None
    if stepback_m > 0.05:
        inset = podium_poly.buffer(-float(stepback_m), join_style=2)
        if not inset.is_empty:
            if isinstance(inset, MultiPolygon):
                inset = max(inset.geoms, key=lambda p: p.area)
            if isinstance(inset, Polygon) and inset.area >= 9.0:
                cand = inset
    if cand is None:
        if ratio >= 0.995:
            cand = podium_poly
        else:
            scale = math.sqrt(ratio)
            scaled = affinity.scale(podium_poly, xfact=scale, yfact=scale, origin="centroid")
            clipped = scaled.intersection(podium_poly)
            if isinstance(clipped, MultiPolygon):
                clipped = max(clipped.geoms, key=lambda p: p.area)
            if isinstance(clipped, Polygon) and clipped.area >= 4.0:
                cand = clipped
            else:
                cand = podium_poly
    return _round_ring(cand.exterior.coords)


def _normalize_building_record(b: dict[str, Any], idx: int) -> dict[str, Any]:
    """Deterministically normalize a building record and compute podium/tower/roof heights & GFA."""
    bid = str(b.get("building_id") or f"bldg_{idx + 1}").strip()
    role = str(b.get("role") or "proposed").strip().lower()
    if role == "context":
        role = "existing"
    elif role not in ALLOWED_BUILDING_ROLES:
        role = "proposed"
    stable_uid = str(b.get("stable_uid") or f"ud_{role}_{bid}").strip()
    name = str(b.get("name") or bid).strip()[:120]

    ring = b.get("footprint_local_m") or []
    holes = b.get("holes_local_m") or []
    poly = _ring_to_polygon(ring, holes)
    footprint_area = round(float(poly.area), 2) if poly is not None else round(float(b.get("footprint_area_m2") or 0.0), 2)

    floor_h = _opt_float(b.get("floor_height_m"))
    if floor_h is None or not (2.4 <= floor_h <= 8.0):
        floor_h = 3.6 if role == "proposed" else 3.2
    floor_h = round(floor_h, 2)

    podium_floors_raw = b.get("podium_floors")
    tower_floors_raw = b.get("tower_floors")
    if podium_floors_raw is None and tower_floors_raw is None:
        raw_total_floors = _opt_float(b.get("total_floors", b.get("floors")))
        raw_h = _opt_float(b.get("total_height_m", b.get("height_m")))
        if raw_total_floors is not None and raw_total_floors > 0:
            tf_int = max(1, int(round(raw_total_floors)))
        elif raw_h is not None and raw_h > 0:
            tf_int = max(1, int(round(raw_h / floor_h)))
        else:
            tf_int = 4 if role == "proposed" else 3
        if role == "proposed" and tf_int >= 5:
            podium_floors = min(2, tf_int - 1)
            tower_floors = tf_int - podium_floors
        else:
            podium_floors = tf_int
            tower_floors = 0
    else:
        podium_floors = max(0, int(round(float(podium_floors_raw or 0))))
        tower_floors = max(0, int(round(float(tower_floors_raw or 0))))
        if podium_floors == 0 and tower_floors == 0:
            podium_floors = 1

    # Honor explicit podium_height_m / tower_height_m when consistent, else compute from floors * floor_h
    podium_h_in = _opt_float(b.get("podium_height_m"))
    if podium_floors == 0:
        podium_height_m = 0.0
    elif podium_h_in is not None and podium_h_in > 0 and abs(podium_h_in - podium_floors * floor_h) <= floor_h * 1.5:
        podium_height_m = round(podium_h_in, 2)
    else:
        podium_height_m = round(podium_floors * floor_h, 2)

    tower_h_in = _opt_float(b.get("tower_height_m"))
    if tower_floors == 0:
        tower_height_m = 0.0
    elif tower_h_in is not None and tower_h_in > 0 and abs(tower_h_in - tower_floors * floor_h) <= floor_h * 1.5:
        tower_height_m = round(tower_h_in, 2)
    else:
        tower_height_m = round(tower_floors * floor_h, 2)

    tower_ratio = _opt_float(b.get("tower_footprint_ratio"))
    if tower_ratio is None:
        tower_ratio = 0.58 if tower_floors > 0 else 1.0
    tower_ratio = round(max(0.15, min(1.0, tower_ratio)), 3)

    stepback_m = _opt_float(b.get("stepback_m"))
    if stepback_m is None:
        stepback_m = 2.0 if (tower_floors > 0 and podium_floors > 0) else 0.0
    stepback_m = round(max(0.0, min(30.0, stepback_m)), 2)

    tower_ring = _compute_tower_footprint(poly, tower_floors, tower_ratio, stepback_m) if poly is not None else None
    tower_poly = _ring_to_polygon(tower_ring) if tower_ring else None
    tower_area = round(float(tower_poly.area), 2) if tower_poly is not None else (
        round(footprint_area * tower_ratio, 2) if tower_floors > 0 else 0.0
    )

    roof_type = str(b.get("roof_type") or "flat").strip().lower()
    if roof_type not in ALLOWED_ROOF_TYPES:
        roof_type = "flat"

    top_poly = tower_poly if tower_poly is not None else poly
    short_span = _short_span_m(top_poly) if top_poly is not None else 10.0
    explicit_roof_h = _opt_float(b.get("roof_height_m"))
    if roof_type == "flat":
        roof_height_m = 0.0
    elif explicit_roof_h is not None and 0.5 <= explicit_roof_h <= 15.0:
        roof_height_m = round(explicit_roof_h, 2)
    elif roof_type == "gable":
        roof_height_m = round(min(4.5, max(1.8, 0.22 * short_span)), 2)
    elif roof_type == "hip":
        roof_height_m = round(min(4.2, max(1.6, 0.20 * short_span)), 2)
    else:  # terrace
        roof_height_m = round(min(4.0, max(2.4, floor_h * 0.85)), 2)

    total_floors = podium_floors + tower_floors
    total_height_m = round(podium_height_m + tower_height_m + roof_height_m, 2)
    gfa_m2 = round(footprint_area * podium_floors + tower_area * tower_floors, 2)

    is_historical = bool(b.get("is_historical", False))
    default_mat = (
        "heritage_timber"
        if is_historical
        else ("existing_gray" if role == "existing" else ("proposed_warm_stone" if tower_floors == 0 else "proposed_concrete"))
    )
    material_id = str(b.get("material_id") or default_mat).strip()
    if material_id not in MATERIAL_PALETTE:
        material_id = default_mat

    tower_material_id = str(b.get("tower_material_id") or ("proposed_glass" if role == "proposed" and tower_floors > 0 else material_id)).strip()
    if tower_material_id not in MATERIAL_PALETTE:
        tower_material_id = material_id

    landuse_code_in = str(b.get("landuse_code") or "").strip()
    landuse_code = (landuse_code_in or ("R2" if role == "proposed" else "EXISTING"))[:24]
    lu_upper = landuse_code_in.upper()
    is_commercial_lu = bool(
        lu_upper
        and (
            lu_upper.startswith(("B", "M", "W", "COMMERCIAL", "INDUSTRIAL", "OFFICE"))
            or lu_upper in ("C", "C1", "C2", "C3")
        )
    )

    sens_raw = b.get("sensitivity")
    sens_norm = str(sens_raw).strip().lower() if sens_raw is not None else ""
    is_res_raw = b.get("is_residential")
    if sens_norm in ALLOWED_BUILDING_SENSITIVITIES:
        sensitivity = sens_norm
    elif is_res_raw is False:
        sensitivity = "commercial_exempt"
    elif is_res_raw is None and is_commercial_lu:
        sensitivity = "commercial_exempt"
    else:
        sensitivity = "residential"
    is_residential = sensitivity != "commercial_exempt"

    uv_raw = b.get("use_verified")
    use_verified: bool | None = bool(uv_raw) if uv_raw is not None else None

    return {
        "building_id": bid,
        "stable_uid": stable_uid,
        "name": name,
        "role": role,
        "parcel_id": str(b["parcel_id"]) if b.get("parcel_id") is not None else None,
        "landuse_code": landuse_code,
        "sensitivity": sensitivity,
        "use_verified": use_verified,
        "is_residential": is_residential,
        "is_historical": is_historical,
        "footprint_local_m": _round_ring(poly.exterior.coords) if poly is not None else ring,
        "holes_local_m": [_round_ring(h.coords) for h in poly.interiors] if poly is not None else holes,
        "footprint_area_m2": footprint_area,
        "floor_height_m": floor_h,
        "podium_floors": podium_floors,
        "podium_height_m": podium_height_m,
        "tower_floors": tower_floors,
        "tower_height_m": tower_height_m,
        "tower_footprint_ratio": tower_ratio,
        "tower_footprint_local_m": tower_ring,
        "tower_area_m2": tower_area,
        "stepback_m": stepback_m,
        "total_floors": total_floors,
        "total_height_m": total_height_m,
        "roof_type": roof_type,
        "roof_height_m": roof_height_m,
        "material_id": material_id,
        "tower_material_id": tower_material_id,
        "gfa_m2": gfa_m2,
    }


def _default_cameras(width_m: float, depth_m: float, max_h: float) -> list[dict[str, Any]]:
    cx = round(width_m * 0.5, 2)
    cy = round(depth_m * 0.5, 2)
    span = max(width_m, depth_m, 60.0)
    z_mid = round(max(4.0, max_h * 0.35), 2)
    return [
        {
            "camera_id": "cam_birdseye_sw",
            "name": "Birdseye_SW",
            "position_local_m": [round(cx - 0.85 * span, 2), round(cy - 0.85 * span, 2), round(0.70 * span, 2)],
            "target_local_m": [cx, cy, z_mid],
            "fov_deg": 45.0,
            "up": [0.0, 0.0, 1.0],
        },
        {
            "camera_id": "cam_birdseye_se",
            "name": "Birdseye_SE",
            "position_local_m": [round(cx + 0.85 * span, 2), round(cy - 0.85 * span, 2), round(0.70 * span, 2)],
            "target_local_m": [cx, cy, z_mid],
            "fov_deg": 45.0,
            "up": [0.0, 0.0, 1.0],
        },
        {
            "camera_id": "cam_human_eye",
            "name": "Human_Eye_Street",
            "position_local_m": [round(cx - 0.30 * span, 2), round(max(-15.0, cy - 0.55 * span), 2), 1.7],
            "target_local_m": [cx, cy, round(min(18.0, max(3.5, max_h * 0.4)), 2)],
            "fov_deg": 55.0,
            "up": [0.0, 0.0, 1.0],
        },
        {
            "camera_id": "cam_top_masterplan",
            "name": "Top_Masterplan",
            "position_local_m": [cx, round(cy - 0.01, 2), round(1.40 * span, 2)],
            "target_local_m": [cx, cy, 0.0],
            "fov_deg": 40.0,
            "up": [0.0, 1.0, 0.0],
        },
    ]


def normalize_scene_ir(scene_ir: dict[str, Any] | UrbanDesignSceneIR) -> dict[str, Any]:
    if isinstance(scene_ir, UrbanDesignSceneIR):
        return scene_ir.data
    if isinstance(scene_ir, dict):
        return scene_ir
    raise SceneIRError("INVALID_SCENE_IR")


def recompute_scene_metrics(scene_ir: dict[str, Any] | UrbanDesignSceneIR) -> dict[str, Any]:
    """Normalize buildings/setbacks, recompute quantitative metrics, and sync CityJSON 2.0 CityObjects."""
    doc = normalize_scene_ir(scene_ir)

    # Normalize buildings
    raw_bldgs = doc.get("buildings") if isinstance(doc.get("buildings"), list) else []
    buildings = [_normalize_building_record(b, i) for i, b in enumerate(raw_bldgs) if isinstance(b, dict)]
    doc["buildings"] = buildings

    # Recompute parcels & setbacks
    parcels = doc.get("parcels") if isinstance(doc.get("parcels"), list) else []
    setbacks: list[dict[str, Any]] = []
    parcel_polys: list[Polygon] = []
    for idx, p in enumerate(parcels):
        if not isinstance(p, dict):
            continue
        pid = str(p.get("parcel_id") or f"parcel_{idx + 1}")
        p["parcel_id"] = pid
        ring = p.get("footprint_local_m") or []
        holes = p.get("holes_local_m") or []
        poly = _ring_to_polygon(ring, holes)
        if poly is not None:
            p["area_m2"] = round(float(poly.area), 2)
            p["footprint_local_m"] = _round_ring(poly.exterior.coords)
            parcel_polys.append(poly)
            sb = _opt_float(p.get("setback_m"))
            if sb is None:
                sb = 5.0
            sb = round(max(0.0, min(60.0, sb)), 2)
            p["setback_m"] = sb
            inset = poly.buffer(-sb, join_style=2) if sb > 0 else poly
            if not inset.is_empty:
                if isinstance(inset, MultiPolygon):
                    inset = max(inset.geoms, key=lambda g: g.area)
                if isinstance(inset, Polygon) and inset.area >= 4.0:
                    setbacks.append({
                        "setback_id": f"setback_{pid}",
                        "parcel_id": pid,
                        "layer": "02_SETBACK",
                        "setback_m": sb,
                        "area_m2": round(float(inset.area), 2),
                        "footprint_local_m": _round_ring(inset.exterior.coords),
                    })
    doc["parcels"] = parcels
    doc["setbacks"] = setbacks

    # Site boundary area
    sb_obj = doc.get("site_boundary") if isinstance(doc.get("site_boundary"), dict) else None
    site_poly: Polygon | None = None
    if sb_obj and isinstance(sb_obj.get("rings_local_m"), list) and sb_obj["rings_local_m"]:
        ext = sb_obj["rings_local_m"][0]
        holes = sb_obj["rings_local_m"][1:]
        site_poly = _ring_to_polygon(ext, holes)
        if site_poly is not None:
            sb_obj["area_m2"] = round(float(site_poly.area), 2)
            sb_obj["rings_local_m"] = [_round_ring(site_poly.exterior.coords)] + [
                _round_ring(h.coords) for h in site_poly.interiors
            ]

    # Green/water areas
    green_water = doc.get("green_water") if isinstance(doc.get("green_water"), list) else []
    gw_polys: list[Polygon] = []
    for gw in green_water:
        if not isinstance(gw, dict):
            continue
        poly = _ring_to_polygon(gw.get("footprint_local_m") or [])
        if poly is not None:
            gw["area_m2"] = round(float(poly.area), 2)
            gw["footprint_local_m"] = _round_ring(poly.exterior.coords)
            gw_polys.append(poly)
    doc["green_water"] = green_water

    roads = doc.get("roads") if isinstance(doc.get("roads"), list) else []
    doc["roads"] = roads

    # Quantitative metrics
    site_area_m2 = round(float(site_poly.area), 2) if site_poly is not None else None
    parcel_area_m2 = round(float(unary_union(parcel_polys).area), 2) if parcel_polys else None
    denom_area = site_area_m2 if (site_area_m2 and site_area_m2 > 0) else parcel_area_m2

    bldg_polys = [
        p for p in (_ring_to_polygon(b["footprint_local_m"], b.get("holes_local_m")) for b in buildings)
        if p is not None
    ]
    footprint_area_m2 = round(float(unary_union(bldg_polys).area), 2) if bldg_polys else 0.0
    existing_bldgs = [b for b in buildings if b["role"] == "existing"]
    proposed_bldgs = [b for b in buildings if b["role"] == "proposed"]
    existing_gfa = round(sum(b["gfa_m2"] for b in existing_bldgs), 2)
    proposed_gfa = round(sum(b["gfa_m2"] for b in proposed_bldgs), 2)
    total_gfa = round(existing_gfa + proposed_gfa, 2)
    green_area_m2 = round(float(unary_union(gw_polys).area), 2) if gw_polys else 0.0
    max_height_m = round(max((b["total_height_m"] for b in buildings), default=0.0), 2)

    far = round(total_gfa / denom_area, 4) if denom_area and denom_area > 0 else None
    bcr_pct = round(footprint_area_m2 / denom_area * 100.0, 2) if denom_area and denom_area > 0 else None
    green_ratio_pct = round(green_area_m2 / denom_area * 100.0, 2) if denom_area and denom_area > 0 else None

    doc["metrics"] = {
        "site_area_m2": site_area_m2,
        "parcel_area_m2": parcel_area_m2,
        "existing_building_count": len(existing_bldgs),
        "proposed_building_count": len(proposed_bldgs),
        "building_count": len(buildings),
        "footprint_area_m2": footprint_area_m2,
        "existing_gfa_m2": existing_gfa,
        "proposed_gfa_m2": proposed_gfa,
        "total_gfa_m2": total_gfa,
        "far": far,
        "bcr_pct": bcr_pct,
        "green_area_m2": green_area_m2,
        "green_ratio_pct": green_ratio_pct,
        "max_height_m": max_height_m,
        "road_count": len(roads),
        "green_water_count": len(green_water),
    }

    # Local extents & geographic extents
    all_xs: list[float] = []
    all_ys: list[float] = []

    def _collect_ring(pts: Any) -> None:
        if isinstance(pts, list):
            for pt in pts:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2 and _is_num(pt[0]) and _is_num(pt[1]):
                    all_xs.append(float(pt[0]))
                    all_ys.append(float(pt[1]))

    if sb_obj:
        for r in sb_obj.get("rings_local_m") or []:
            _collect_ring(r)
    for p in parcels:
        _collect_ring(p.get("footprint_local_m"))
    for b in buildings:
        _collect_ring(b.get("footprint_local_m"))
    for rd in roads:
        _collect_ring(rd.get("centerline_local_m"))
    for gw in green_water:
        _collect_ring(gw.get("footprint_local_m"))

    min_lx = round(min(all_xs), 3) if all_xs else 0.0
    min_ly = round(min(all_ys), 3) if all_ys else 0.0
    max_lx = round(max(all_xs), 3) if all_xs else 100.0
    max_ly = round(max(all_ys), 3) if all_ys else 100.0

    meta = doc.setdefault("metadata", {})
    transform = doc.setdefault("transform", {"scale": [1.0, 1.0, 1.0], "translate": [0.0, 0.0, 0.0]})
    origin = transform.get("translate") or meta.get("local_origin_m") or [0.0, 0.0, 0.0]
    ox, oy = float(origin[0]), float(origin[1])
    meta["local_origin_m"] = [round(ox, 3), round(oy, 3), 0.0]
    meta["local_extent_m"] = [min_lx, min_ly, 0.0, max_lx, max_ly, max_height_m]
    meta["geographicalExtent"] = [
        round(ox + min_lx, 3),
        round(oy + min_ly, 3),
        0.0,
        round(ox + max_lx, 3),
        round(oy + max_ly, 3),
        max_height_m,
    ]

    # Ensure default cameras exist
    if not isinstance(doc.get("cameras"), list) or not doc["cameras"]:
        doc["cameras"] = _default_cameras(max(10.0, max_lx - min_lx), max(10.0, max_ly - min_ly), max_height_m)

    # Sync CityJSON 2.0 top-level compliance (`type`, `version`, `CityObjects`, `vertices`)
    doc["type"] = "CityJSON"
    doc["version"] = "2.0"
    doc["schema_version"] = SCENE_IR_SCHEMA_VERSION
    doc["materials"] = MATERIAL_PALETTE

    city_objects: dict[str, Any] = {}
    vertices: list[list[float]] = []

    def _add_ring_vertices(ring: list[list[float]], z: float = 0.0) -> list[int]:
        idxs: list[int] = []
        pts = ring[:-1] if len(ring) >= 2 and ring[0] == ring[-1] else ring
        for pt in pts:
            idxs.append(len(vertices))
            vertices.append([round(float(pt[0]), 3), round(float(pt[1]), 3), round(float(z), 3)])
        return idxs

    if sb_obj and sb_obj.get("rings_local_m"):
        ext_idx = _add_ring_vertices(sb_obj["rings_local_m"][0], 0.0)
        city_objects["site_boundary"] = {
            "type": "SiteBoundary",
            "attributes": deepcopy(sb_obj),
            "geometry": [{"type": "MultiSurface", "lod": "1.2", "boundaries": [[ext_idx]]}] if ext_idx else [],
        }

    for p in parcels:
        ext_idx = _add_ring_vertices(p.get("footprint_local_m") or [], 0.0)
        city_objects[f"parcel_{p['parcel_id']}"] = {
            "type": "Parcel",
            "attributes": deepcopy(p),
            "geometry": [{"type": "MultiSurface", "lod": "1.2", "boundaries": [[ext_idx]]}] if ext_idx else [],
        }

    for sb in setbacks:
        ext_idx = _add_ring_vertices(sb.get("footprint_local_m") or [], 0.0)
        city_objects[sb["setback_id"]] = {
            "type": "SetbackZone",
            "attributes": deepcopy(sb),
            "geometry": [{"type": "MultiSurface", "lod": "1.2", "boundaries": [[ext_idx]]}] if ext_idx else [],
        }

    for b in buildings:
        ext_idx = _add_ring_vertices(b.get("footprint_local_m") or [], b["total_height_m"])
        city_objects[b["building_id"]] = {
            "type": "Building",
            "attributes": deepcopy(b),
            "geometry": [{"type": "Solid", "lod": "2.2", "boundaries": [[[ext_idx]]]}] if ext_idx else [],
        }

    for idx, rd in enumerate(roads):
        rid = str(rd.get("road_id") or f"road_{idx + 1}")
        city_objects[f"road_{rid}"] = {
            "type": "RoadCorridor",
            "attributes": deepcopy(rd),
        }

    for idx, gw in enumerate(green_water):
        gid = str(gw.get("feature_id") or f"gw_{idx + 1}")
        city_objects[f"green_{gid}"] = {
            "type": "GreenWater",
            "attributes": deepcopy(gw),
        }

    for cam in doc["cameras"]:
        cid = str(cam.get("camera_id") or f"cam_{cam.get('name', 'view')}")
        city_objects[cid] = {
            "type": "CameraPreset",
            "attributes": deepcopy(cam),
        }

    doc["CityObjects"] = city_objects
    doc["vertices"] = vertices
    return doc


def _read_table_geoms_ro(db, table_name: str, *, limit: int = 500) -> list[dict[str, Any]]:
    tables = _main_tables(db)
    if table_name not in tables:
        return []
    cols = _table_columns(db, table_name)
    if "geom" not in cols:
        return []
    attr_cols = [c for c in sorted(cols) if c not in ("geom", "wkb", "geometry")]
    select_parts = [f'"{c}"' for c in attr_cols] + ["ST_AsGeoJSON(geom) AS _geojson"]
    try:
        rows = db.execute(
            f'SELECT {", ".join(select_parts)} FROM "{table_name}" WHERE geom IS NOT NULL LIMIT ?',
            [int(limit)],
        ).fetchall()
    except Exception:
        return []

    out: list[dict[str, Any]] = []
    for row in rows:
        props: dict[str, Any] = {}
        for k, v in zip(attr_cols, row[: len(attr_cols)]):
            if isinstance(v, Decimal):
                props[k] = float(v)
            elif isinstance(v, (str, int, float, bool)) or v is None:
                props[k] = v
            else:
                props[k] = str(v)
        raw_gj = row[len(attr_cols)]
        if not isinstance(raw_gj, str) or not raw_gj.strip():
            continue
        try:
            g = force_2d(shape(json.loads(raw_gj)))
            if g.is_empty:
                continue
            if not g.is_valid:
                g = g.buffer(0)
            if g.is_empty:
                continue
        except Exception:
            continue
        out.append({"geometry": g, "properties": props})
    return out


def _read_plot_massing_schemes_ro(db) -> dict[str, dict[str, Any]]:
    tables = _main_tables(db)
    if "plot_massing_schemes" not in tables:
        return {}
    cols = _table_columns(db, "plot_massing_schemes")
    if "plot_id" not in cols:
        return {}
    col_list = sorted(cols)
    try:
        rows = db.execute(
            f'SELECT {", ".join(f"""\"{c}\"""" for c in col_list)} FROM "plot_massing_schemes"'
        ).fetchall()
    except Exception:
        return {}
    schemes: dict[str, dict[str, Any]] = {}
    for row in rows:
        rec: dict[str, Any] = {}
        for k, v in zip(col_list, row):
            rec[k] = float(v) if isinstance(v, Decimal) else v
        pid = rec.get("plot_id")
        if pid is not None:
            schemes[str(pid)] = rec
    return schemes


def _read_s4_massing_study_ro(
    mcp: ReadOnlyHarnessMCPServer,
    project_id: str,
    *,
    massing_study_id: str | None = None,
) -> dict[str, Any] | None:
    """Strictly read-only lookup of saved S4 massing study inside harness-proposals.duckdb."""
    with mcp._file_ro("harness-proposals.duckdb", use_proposals_lock=True) as db:
        if db is None:
            return None
        tables = _main_tables(db)
        if "massing_studies" not in tables:
            return None
        try:
            if massing_study_id:
                row = db.execute(
                    """
                    SELECT study_id, parcel_ref, parcel_name, origin, comparison_json, created_at
                    FROM massing_studies
                    WHERE project_id = ? AND study_id = ?
                    LIMIT 1
                    """,
                    [project_id, str(massing_study_id)],
                ).fetchone()
            else:
                row = db.execute(
                    """
                    SELECT study_id, parcel_ref, parcel_name, origin, comparison_json, created_at
                    FROM massing_studies
                    WHERE project_id = ?
                    ORDER BY created_at DESC, study_id DESC
                    LIMIT 1
                    """,
                    [project_id],
                ).fetchone()
        except Exception:
            return None
        if not row:
            return None
        comp = _safe_json_loads(row[4], {})
        if not isinstance(comp, dict):
            return None
        return {
            "study_id": str(row[0]),
            "parcel_ref": str(row[1]),
            "parcel_name": str(row[2]),
            "origin": str(row[3]),
            "comparison": comp,
            "created_at": str(row[5]),
        }


def _classify_landuse_green_water(props: dict[str, Any]) -> str | None:
    gb = str(props.get("gb_code") or props.get("landuse_code") or "").strip()
    lu_type = str(props.get("lu_type") or props.get("name") or "").strip()
    if _WATER_CODE_RE.match(gb) or any(k in lu_type for k in ("水体", "水域", "河道", "湖泊")):
        return "water"
    if _GREEN_CODE_RE.match(gb) or any(k in lu_type for k in ("绿地", "公园", "林地", "草地", "湿地")):
        return "park"
    if "广场" in lu_type:
        return "plaza"
    return None


def _synthesize_proposed_from_scheme(
    parcel_poly_local: Polygon,
    parcel_id: str,
    scheme: dict[str, Any],
    existing_historical_polys: list[Polygon],
) -> dict[str, Any] | None:
    """Create a deterministic articulated proposed building from a `plot_massing_schemes` row."""
    setback_m = _opt_float(scheme.get("setback_m"))
    setback_m = 6.0 if setback_m is None else max(0.0, min(30.0, setback_m))
    buildable = parcel_poly_local.buffer(-setback_m, join_style=2) if setback_m > 0 else parcel_poly_local
    if buildable.is_empty or buildable.area < 25.0:
        buildable = affinity.scale(parcel_poly_local, xfact=0.82, yfact=0.82, origin="centroid")
    if isinstance(buildable, MultiPolygon):
        buildable = max(buildable.geoms, key=lambda p: p.area)
    if existing_historical_polys:
        hist_union = unary_union(existing_historical_polys).buffer(3.0)
        diff = buildable.difference(hist_union)
        if not diff.is_empty:
            if isinstance(diff, MultiPolygon):
                diff = max(diff.geoms, key=lambda p: p.area)
            if isinstance(diff, Polygon) and diff.area >= 25.0:
                buildable = diff

    target_bcr = _opt_float(scheme.get("target_bcr"))
    if target_bcr is None:
        target_bcr = 0.35
    elif target_bcr > 1.0:
        target_bcr /= 100.0
    target_bcr = max(0.18, min(0.75, target_bcr))

    desired_fp_area = parcel_poly_local.area * target_bcr
    if buildable.area > desired_fp_area and buildable.area > 0:
        scale = math.sqrt(max(0.2, desired_fp_area / buildable.area))
        fp = affinity.scale(buildable, xfact=scale, yfact=scale, origin="centroid")
        fp = fp.intersection(buildable)
        if isinstance(fp, MultiPolygon):
            fp = max(fp.geoms, key=lambda p: p.area)
    else:
        fp = buildable
    if not isinstance(fp, Polygon) or fp.is_empty or fp.area < 16.0:
        return None

    floor_h = _opt_float(scheme.get("floor_height_m"))
    floor_h = 3.3 if floor_h is None or not (2.6 <= floor_h <= 6.0) else floor_h
    total_h = _opt_float(scheme.get("height_m")) or _opt_float(scheme.get("height_limit_m")) or 21.0
    total_floors = max(1, int(round(total_h / floor_h)))
    podium_h_raw = _opt_float(scheme.get("podium_height_m")) or 0.0
    if podium_h_raw > 0:
        podium_floors = max(1, min(total_floors, int(round(podium_h_raw / floor_h))))
        tower_floors = max(0, total_floors - podium_floors)
    elif total_floors >= 5:
        podium_floors = 2
        tower_floors = total_floors - 2
    else:
        podium_floors = total_floors
        tower_floors = 0

    tower_cov = _opt_float(scheme.get("tower_coverage_ratio"))
    if tower_cov is None or tower_cov <= 0.05:
        tower_ratio = 0.58 if tower_floors > 0 else 1.0
    else:
        tower_ratio = tower_cov / 100.0 if tower_cov > 1.0 else tower_cov
        tower_ratio = max(0.25, min(0.95, tower_ratio))

    lu_code = str(scheme.get("landuse_code") or "R2").strip() or "R2"
    return {
        "building_id": f"prop_plot_{parcel_id}",
        "stable_uid": f"ud_prop_plot_{parcel_id}",
        "name": f"拟建体块 · 地块{parcel_id}",
        "role": "proposed",
        "parcel_id": parcel_id,
        "landuse_code": lu_code,
        "is_residential": lu_code.upper().startswith("R"),
        "is_historical": False,
        "footprint_local_m": _round_ring(fp.exterior.coords),
        "holes_local_m": [],
        "floor_height_m": round(floor_h, 2),
        "podium_floors": podium_floors,
        "tower_floors": tower_floors,
        "tower_footprint_ratio": round(tower_ratio, 3),
        "stepback_m": 2.0 if tower_floors > 0 else 0.0,
        "roof_type": "flat",
        "material_id": "proposed_warm_stone" if tower_floors == 0 else "proposed_concrete",
    }


def build_scene_ir_from_geometries(
    *,
    project_id: str,
    site_boundary_wgs84: dict[str, Any] | None = None,
    parcels: list[dict[str, Any]] | None = None,
    buildings: list[dict[str, Any]] | None = None,
    roads: list[dict[str, Any]] | None = None,
    green_water: list[dict[str, Any]] | None = None,
    title: str = "Urban Design 3D Scene IR",
    variant: str = "A",
    crs_mode: str = "cgcs2000_3deg",
    origin: str = "human",
    scene_id: str | None = None,
    source_massing_study_id: str | None = None,
    workspace_source: str = "geometry_input",
    boundary_revision: str | None = None,
    project_version: int | None = None,
) -> dict[str, Any]:
    """Build a canonical CityJSON 2.0 Scene IR directly from WGS84 GeoJSON geometries."""
    pid = _check_ref(project_id, "INVALID_PROJECT_ID")

    def _parse_geom(item: Any):
        if item is None:
            return None
        raw = item.get("geometry", item) if isinstance(item, dict) else item
        if isinstance(raw, (Polygon, MultiPolygon, LineString, MultiLineString)):
            g = force_2d(raw)
        elif isinstance(raw, dict):
            g = force_2d(shape(raw))
        else:
            return None
        if g.is_empty:
            return None
        if not g.is_valid:
            g = g.buffer(0)
        return g if not g.is_empty else None

    sb_wgs = _parse_geom(site_boundary_wgs84)
    parsed_parcels: list[tuple[Polygon, dict[str, Any]]] = []
    for idx, p in enumerate(parcels or []):
        g = _parse_geom(p)
        if isinstance(g, MultiPolygon):
            g = max(g.geoms, key=lambda x: x.area)
        if isinstance(g, Polygon):
            parsed_parcels.append((g, dict(p.get("properties") or p) if isinstance(p, dict) else {"parcel_id": f"p_{idx+1}"}))

    parsed_bldgs: list[tuple[Polygon, dict[str, Any]]] = []
    for idx, b in enumerate(buildings or []):
        g = _parse_geom(b)
        if isinstance(g, MultiPolygon):
            g = max(g.geoms, key=lambda x: x.area)
        if isinstance(g, Polygon):
            props = {**(b.get("properties") if isinstance(b.get("properties"), dict) else {}), **b}
            props.pop("geometry", None)
            props.pop("properties", None)
            parsed_bldgs.append((g, props))

    parsed_roads: list[tuple[LineString | MultiLineString, dict[str, Any]]] = []
    for idx, r in enumerate(roads or []):
        g = _parse_geom(r)
        if isinstance(g, (LineString, MultiLineString)):
            props = {**(r.get("properties") if isinstance(r.get("properties"), dict) else {}), **r}
            props.pop("geometry", None)
            props.pop("properties", None)
            parsed_roads.append((g, props))

    parsed_gw: list[tuple[Polygon, dict[str, Any]]] = []
    for idx, gw in enumerate(green_water or []):
        g = _parse_geom(gw)
        if isinstance(g, MultiPolygon):
            g = max(g.geoms, key=lambda x: x.area)
        if isinstance(g, Polygon):
            props = {**(gw.get("properties") if isinstance(gw.get("properties"), dict) else {}), **gw}
            props.pop("geometry", None)
            props.pop("properties", None)
            parsed_gw.append((g, props))

    all_wgs = []
    if sb_wgs is not None:
        all_wgs.append(sb_wgs)
    all_wgs.extend(g for g, _ in parsed_parcels)
    all_wgs.extend(g for g, _ in parsed_bldgs)
    all_wgs.extend(g for g, _ in parsed_roads)
    all_wgs.extend(g for g, _ in parsed_gw)

    if all_wgs:
        union_wgs = unary_union(all_wgs)
        c = union_wgs.centroid
        lon, lat = float(c.x), float(c.y)
    else:
        lon, lat = 104.08, 30.67

    crs_epsg = _resolve_metric_crs(lon, lat, crs_mode=crs_mode)
    crs_obj = CRS.from_user_input(crs_epsg)
    crs_wkt = crs_obj.to_wkt("WKT1_ESRI")
    epsg_num = crs_obj.to_epsg() or 4544
    fwd = Transformer.from_crs("EPSG:4326", crs_epsg, always_xy=True).transform

    # Project all to CGCS2000 meters
    sb_proj = shapely_transform(fwd, sb_wgs) if sb_wgs is not None else None
    if isinstance(sb_proj, MultiPolygon):
        sb_proj = max(sb_proj.geoms, key=lambda x: x.area)
    proj_parcels = [(shapely_transform(fwd, g), props) for g, props in parsed_parcels]
    proj_bldgs = [(shapely_transform(fwd, g), props) for g, props in parsed_bldgs]
    proj_roads = [(shapely_transform(fwd, g), props) for g, props in parsed_roads]
    proj_gw = [(shapely_transform(fwd, g), props) for g, props in parsed_gw]

    all_proj = []
    if sb_proj is not None:
        all_proj.append(sb_proj)
    all_proj.extend(g for g, _ in proj_parcels)
    all_proj.extend(g for g, _ in proj_bldgs)
    all_proj.extend(g for g, _ in proj_roads)
    all_proj.extend(g for g, _ in proj_gw)

    if all_proj:
        min_x = min(g.bounds[0] for g in all_proj)
        min_y = min(g.bounds[1] for g in all_proj)
    else:
        min_x, min_y = 0.0, 0.0
    x0 = round(float(min_x), 3)
    y0 = round(float(min_y), 3)

    def _to_local(g):
        return affinity.translate(g, xoff=-x0, yoff=-y0)

    site_boundary_out = None
    if isinstance(sb_proj, Polygon) and not sb_proj.is_empty:
        sb_loc = _to_local(sb_proj)
        site_boundary_out = {
            "layer": "01_BOUNDARY",
            "name": str((site_boundary_wgs84 or {}).get("name") or "规划红线"),
            "area_m2": round(float(sb_loc.area), 2),
            "rings_local_m": [_round_ring(sb_loc.exterior.coords)] + [_round_ring(h.coords) for h in sb_loc.interiors],
        }

    parcels_out: list[dict[str, Any]] = []
    for idx, (pg, props) in enumerate(proj_parcels):
        p_loc = _to_local(pg)
        pid_str = str(props.get("parcel_id") or props.get("plot_id") or f"parcel_{idx + 1}")
        parcels_out.append({
            "parcel_id": pid_str,
            "name": str(props.get("name") or f"地块 {pid_str}")[:120],
            "landuse_code": str(props.get("landuse_code") or props.get("gb_code") or "R2")[:24],
            "setback_m": round(float(_opt_float(props.get("setback_m")) or 5.0), 2),
            "target_far": _opt_float(props.get("target_far")),
            "target_bcr": _opt_float(props.get("target_bcr")),
            "height_limit_m": _opt_float(props.get("height_limit_m")),
            "area_m2": round(float(p_loc.area), 2),
            "footprint_local_m": _round_ring(p_loc.exterior.coords),
            "holes_local_m": [_round_ring(h.coords) for h in p_loc.interiors],
        })

    buildings_out: list[dict[str, Any]] = []
    for idx, (bg, props) in enumerate(proj_bldgs):
        b_loc = _to_local(bg)
        b_rec = {
            **props,
            "building_id": str(props.get("building_id") or props.get("bldg_id") or f"bldg_{idx + 1}"),
            "footprint_local_m": _round_ring(b_loc.exterior.coords),
            "holes_local_m": [_round_ring(h.coords) for h in b_loc.interiors],
        }
        buildings_out.append(b_rec)

    roads_out: list[dict[str, Any]] = []
    for idx, (rg, props) in enumerate(proj_roads):
        r_loc = _to_local(rg)
        lines = [r_loc] if isinstance(r_loc, LineString) else list(r_loc.geoms)
        r_class = str(props.get("road_class") or props.get("fclass") or props.get("road_type") or "residential").lower()
        width_m = _opt_float(props.get("width_m")) or _ROAD_WIDTH_BY_CLASS.get(r_class, 10.0)
        for sub_i, ln in enumerate(lines):
            if ln.length < 0.5:
                continue
            buf = ln.buffer(width_m * 0.5, cap_style=2, join_style=2)
            poly_ring = None
            if isinstance(buf, Polygon) and not buf.is_empty:
                poly_ring = _round_ring(buf.exterior.coords)
            rid = str(props.get("road_id") or f"r_{idx + 1}")
            if len(lines) > 1:
                rid = f"{rid}_{sub_i + 1}"
            roads_out.append({
                "road_id": rid,
                "name": str(props.get("name") or f"道路 {rid}")[:120],
                "road_class": r_class,
                "width_m": round(float(width_m), 2),
                "length_m": round(float(ln.length), 2),
                "centerline_local_m": _round_line(ln.coords),
                "polygon_local_m": poly_ring,
            })

    gw_out: list[dict[str, Any]] = []
    for idx, (gwg, props) in enumerate(proj_gw):
        gw_loc = _to_local(gwg)
        kind = str(props.get("kind") or "park").strip().lower()
        if kind not in ("park", "plaza", "water"):
            kind = "park"
        gw_out.append({
            "feature_id": str(props.get("feature_id") or props.get("id") or f"gw_{idx + 1}"),
            "name": str(props.get("name") or f"{kind}_{idx + 1}")[:120],
            "kind": kind,
            "area_m2": round(float(gw_loc.area), 2),
            "footprint_local_m": _round_ring(gw_loc.exterior.coords),
        })

    now = _now_iso()
    sid = _check_ref(scene_id, "INVALID_SCENE_ID") if scene_id else f"scn_{uuid4().hex[:12]}"
    scene_doc: dict[str, Any] = {
        "type": "CityJSON",
        "version": "2.0",
        "schema_version": SCENE_IR_SCHEMA_VERSION,
        "scene_id": sid,
        "project_id": pid,
        "title": str(title or f"三维城市设计场景 ({variant})")[:120],
        "variant": "B" if str(variant or "A").strip().upper() == "B" else "A",
        "scene_revision": 1,
        "origin": origin if origin in ALLOWED_ORIGINS else "human",
        "created_at": now,
        "updated_at": now,
        "source_massing_study_id": source_massing_study_id,
        "workspace_source": workspace_source,
        "transform": {
            "scale": [1.0, 1.0, 1.0],
            "translate": [x0, y0, 0.0],
        },
        "metadata": {
            "referenceSystem": f"https://www.opengis.net/def/crs/EPSG/0/{epsg_num}",
            "crs_epsg": crs_epsg,
            "crs_wkt": crs_wkt,
            "local_origin_m": [x0, y0, 0.0],
            "site_centroid_wgs84": [round(lon, 6), round(lat, 6)],
            "site_latitude_deg": round(lat, 6),
            "site_longitude_deg": round(lon, 6),
            "boundary_revision": boundary_revision,
            "project_version": project_version,
            "gb45438_standard": GB45438_STANDARD,
        },
        "site_boundary": site_boundary_out,
        "parcels": parcels_out,
        "setbacks": [],
        "buildings": buildings_out,
        "roads": roads_out,
        "green_water": gw_out,
        "cameras": [],
        "materials": MATERIAL_PALETTE,
        "edit_history": [],
    }
    return recompute_scene_metrics(scene_doc)


def build_scene_ir_from_project(
    engine: Any,
    project_dir: Path | str,
    project_id: str,
    *,
    variant: str = "A",
    include_existing_buildings: bool = True,
    massing_study_id: str | None = None,
    title: str | None = None,
    crs_mode: str = "cgcs2000_3deg",
) -> dict[str, Any]:
    """Read `workspace.duckdb` STRICTLY read-only + merge S4 massing study / `plot_massing_schemes` into Scene IR."""
    pid = _check_ref(project_id, "INVALID_PROJECT_ID")
    pdir = Path(project_dir)
    var_key = "B" if str(variant or "A").strip().upper() == "B" else "A"
    mcp = ReadOnlyHarnessMCPServer(pdir, pid, engine=engine)

    boundary_rows: list[dict[str, Any]] = []
    plot_rows: list[dict[str, Any]] = []
    bldg_rows: list[dict[str, Any]] = []
    road_rows: list[dict[str, Any]] = []
    water_rows: list[dict[str, Any]] = []
    landuse_rows: list[dict[str, Any]] = []
    plot_schemes: dict[str, dict[str, Any]] = {}
    boundary_rev: str | None = None
    project_ver: int | None = None
    workspace_source = "missing"

    if engine is not None:
        try:
            project_ver = int(engine.get_project_version(pid))
        except Exception:
            project_ver = None

    with mcp._workspace_ro() as (db, source):
        workspace_source = source
        if db is not None:
            tables = _main_tables(db)
            boundary_rows = _read_table_geoms_ro(db, "boundary", limit=20)
            if "plots" in tables:
                plot_rows = _read_table_geoms_ro(db, "plots", limit=300)
            if not plot_rows and "fused_plots" in tables:
                plot_rows = _read_table_geoms_ro(db, "fused_plots", limit=300)
            if include_existing_buildings:
                bldg_rows = _read_table_geoms_ro(db, "buildings", limit=800)
            road_rows = _read_table_geoms_ro(db, "roads", limit=400)
            water_rows = _read_table_geoms_ro(db, "water", limit=200)
            landuse_rows = _read_table_geoms_ro(db, "landuse", limit=400)
            plot_schemes = _read_plot_massing_schemes_ro(db)

            if "stage_bus" in tables:
                try:
                    row = db.execute(
                        "SELECT payload_json FROM stage_bus WHERE stage_code='00' AND key='layer_source_boundary' LIMIT 1"
                    ).fetchone()
                    if row and row[0]:
                        meta = _safe_json_loads(row[0], {})
                        if isinstance(meta, dict) and meta.get("revision"):
                            boundary_rev = str(meta["revision"])
                except Exception:
                    pass

    # Merge saved S4 massing study (strictly read-only from harness-proposals.duckdb)
    s4_study = _read_s4_massing_study_ro(mcp, pid, massing_study_id=massing_study_id)
    source_study_id = s4_study["study_id"] if s4_study else None

    # Build WGS84 inputs
    site_boundary_wgs84 = None
    if boundary_rows:
        sb_polys = [r["geometry"] for r in boundary_rows if r["geometry"].geom_type in ("Polygon", "MultiPolygon")]
        if sb_polys:
            u = unary_union(sb_polys)
            if isinstance(u, MultiPolygon):
                u = max(u.geoms, key=lambda p: p.area)
            site_boundary_wgs84 = {
                "geometry": mapping(u),
                "name": str(boundary_rows[0]["properties"].get("name") or "规划红线"),
            }

    parcels_wgs: list[dict[str, Any]] = []
    for idx, row in enumerate(plot_rows):
        g = row["geometry"]
        if g.geom_type not in ("Polygon", "MultiPolygon"):
            continue
        props = dict(row["properties"])
        pl_id = str(props.get("plot_id") or props.get("id") or f"plot_{idx + 1}")
        scheme = plot_schemes.get(pl_id) or {}
        parcels_wgs.append({
            "geometry": mapping(g),
            "parcel_id": pl_id,
            "name": str(props.get("name") or f"地块 {pl_id}"),
            "landuse_code": str(scheme.get("landuse_code") or props.get("landuse_code") or "R2"),
            "setback_m": _opt_float(scheme.get("setback_m")) or _opt_float(props.get("setback_m")) or 5.0,
            "target_far": _opt_float(scheme.get("target_far")) or _opt_float(props.get("target_far")),
            "target_bcr": _opt_float(scheme.get("target_bcr")) or _opt_float(props.get("target_bcr")),
            "height_limit_m": _opt_float(scheme.get("height_limit_m")) or _opt_float(props.get("height_limit_m")),
        })

    buildings_wgs: list[dict[str, Any]] = []
    for idx, row in enumerate(bldg_rows):
        g = row["geometry"]
        if g.geom_type not in ("Polygon", "MultiPolygon"):
            continue
        props = dict(row["properties"])
        bid = str(props.get("bldg_id") or props.get("id") or f"ex_{idx + 1}")
        floors = _opt_float(props.get("floor") or props.get("floors"))
        height_m = _opt_float(props.get("height_m"))
        if height_m is None or height_m <= 0:
            height_m = (floors * 3.2) if (floors and floors > 0) else 9.6
        is_hist = bool(props.get("is_historical", False))
        buildings_wgs.append({
            "geometry": mapping(g),
            "building_id": f"ex_{bid}",
            "stable_uid": f"ud_existing_{bid}",
            "name": str(props.get("hist_name") or props.get("name") or f"现状建筑 {bid}"),
            "role": "existing",
            "is_historical": is_hist,
            "is_residential": str(props.get("prop_style") or "").lower() != "commercial",
            "floor_height_m": 3.2,
            "total_floors": max(1, int(round(floors))) if (floors and floors > 0) else max(1, int(round(height_m / 3.2))),
            "total_height_m": round(float(height_m), 2),
            "roof_type": "gable" if is_hist else "flat",
            "material_id": "heritage_timber" if is_hist else "existing_gray",
        })

    # Add proposed buildings from S4 massing study if present
    has_proposed = False
    if s4_study is not None:
        comp = s4_study["comparison"]
        var_data = comp.get("variant_b" if var_key == "B" else "variant_a") or comp.get("variant_a") or {}
        v_params = var_data.get("params") if isinstance(var_data.get("params"), dict) else {}
        feats = ((var_data.get("features") or {}).get("features")) if isinstance(var_data.get("features"), dict) else []
        p_idx = 0
        for feat in feats or []:
            props = feat.get("properties") if isinstance(feat.get("properties"), dict) else {}
            if props.get("op") != "massing":
                continue
            geom = feat.get("geometry")
            if not isinstance(geom, dict):
                continue
            p_idx += 1
            f_h = _opt_float(v_params.get("floor_height_m")) or 3.6
            p_floors = int(v_params.get("podium_floors") or props.get("podium_floors") or 2)
            tot_floors = int(props.get("top_floors") or props.get("floors") or v_params.get("main_floors") or 5)
            t_floors = max(0, tot_floors - p_floors)
            fref = str(props.get("feature_ref") or f"s4_{var_key}_{p_idx}")
            buildings_wgs.append({
                "geometry": geom,
                "building_id": f"prop_{fref}",
                "stable_uid": f"ud_s4_{source_study_id}_{p_idx}",
                "name": str(props.get("name") or f"方案{var_key} 拟建体块 {p_idx}"),
                "role": "proposed",
                "parcel_id": str(s4_study["parcel_ref"]),
                "landuse_code": "R2",
                "is_residential": True,
                "is_historical": False,
                "floor_height_m": f_h,
                "podium_floors": max(1, p_floors),
                "tower_floors": t_floors,
                "tower_footprint_ratio": 0.62 if t_floors > 0 else 1.0,
                "stepback_m": 2.0 if t_floors > 0 else 0.0,
                "roof_type": "flat",
                "material_id": "proposed_concrete" if t_floors > 0 else "proposed_warm_stone",
            })
            has_proposed = True

    roads_wgs: list[dict[str, Any]] = []
    for idx, row in enumerate(road_rows):
        g = row["geometry"]
        if g.geom_type not in ("LineString", "MultiLineString"):
            continue
        props = dict(row["properties"])
        roads_wgs.append({
            "geometry": mapping(g),
            "road_id": str(props.get("road_id") or props.get("id") or f"road_{idx + 1}"),
            "name": str(props.get("name") or f"道路 {idx + 1}"),
            "road_class": str(props.get("fclass") or props.get("road_type") or "residential"),
            "width_m": _opt_float(props.get("width_m")),
        })

    gw_wgs: list[dict[str, Any]] = []
    for idx, row in enumerate(water_rows):
        g = row["geometry"]
        if g.geom_type in ("Polygon", "MultiPolygon"):
            gw_wgs.append({
                "geometry": mapping(g),
                "feature_id": f"water_{idx + 1}",
                "name": str(row["properties"].get("name") or f"水体 {idx + 1}"),
                "kind": "water",
            })
    for idx, row in enumerate(landuse_rows):
        g = row["geometry"]
        if g.geom_type not in ("Polygon", "MultiPolygon"):
            continue
        kind = _classify_landuse_green_water(row["properties"])
        if kind is not None:
            gw_wgs.append({
                "geometry": mapping(g),
                "feature_id": f"lu_{row['properties'].get('lu_id', idx + 1)}",
                "name": str(row["properties"].get("lu_type") or row["properties"].get("name") or f"绿地 {idx + 1}"),
                "kind": kind,
            })

    scene = build_scene_ir_from_geometries(
        project_id=pid,
        site_boundary_wgs84=site_boundary_wgs84,
        parcels=parcels_wgs,
        buildings=buildings_wgs,
        roads=roads_wgs,
        green_water=gw_wgs,
        title=title or f"项目三维场景 IR · {pid} (方案 {var_key})",
        variant=var_key,
        crs_mode=crs_mode,
        origin="human",
        source_massing_study_id=source_study_id,
        workspace_source=workspace_source,
        boundary_revision=boundary_rev,
        project_version=project_ver,
    )

    # If no S4 massing study was merged, synthesize articulated proposed buildings from `plot_massing_schemes`
    if not has_proposed and plot_schemes and scene["parcels"]:
        hist_polys = [
            p for p in (
                _ring_to_polygon(b["footprint_local_m"])
                for b in scene["buildings"]
                if b.get("is_historical")
            )
            if p is not None
        ]
        added = False
        for parcel in scene["parcels"]:
            scheme = plot_schemes.get(parcel["parcel_id"])
            if not scheme:
                continue
            p_poly = _ring_to_polygon(parcel["footprint_local_m"], parcel.get("holes_local_m"))
            if p_poly is None:
                continue
            prop_bldg = _synthesize_proposed_from_scheme(p_poly, parcel["parcel_id"], scheme, hist_polys)
            if prop_bldg is not None:
                scene["buildings"].append(prop_bldg)
                added = True
        if added:
            scene = recompute_scene_metrics(scene)

    return scene


def _assert_no_raw_coords(op_obj: dict[str, Any], op_name: str) -> None:
    bad = set(op_obj.keys()) & _FORBIDDEN_COORD_KEYS
    if bad:
        raise SceneIRError(
            "COORDINATES_FORBIDDEN_IN_SEMANTIC_EDIT",
            422,
            f"语义修改操作 {op_name} 禁止手写原始坐标字段：{sorted(bad)}",
        )


def apply_semantic_edit(
    scene_ir: dict[str, Any] | UrbanDesignSceneIR,
    operations: list[dict[str, Any]],
    *,
    origin: str = "human",
) -> dict[str, Any]:
    """Apply parametric semantic edits to a Scene IR (ZERO raw coordinate hand-writing)."""
    if not isinstance(operations, list) or not operations:
        raise SceneIRError("EMPTY_SEMANTIC_OPERATIONS", 422)
    if len(operations) > 50:
        raise SceneIRError("TOO_MANY_SEMANTIC_OPERATIONS", 422)

    doc = deepcopy(normalize_scene_ir(scene_ir))
    buildings = doc.setdefault("buildings", [])
    parcels = doc.setdefault("parcels", [])
    cameras = doc.setdefault("cameras", [])
    bldg_by_id = {str(b.get("building_id")): b for b in buildings}
    parcel_by_id = {str(p.get("parcel_id")): p for p in parcels}

    applied_log: list[dict[str, Any]] = []

    for raw_op in operations:
        if not isinstance(raw_op, dict):
            raise SceneIRError("INVALID_OPERATION_OBJECT", 422)
        op_name = str(raw_op.get("op") or "").strip()
        if op_name not in ALLOWED_SEMANTIC_OPS:
            raise SceneIRError("UNKNOWN_SEMANTIC_OP", 422, f"不支持的语义修改操作：{op_name}")
        _assert_no_raw_coords(raw_op, op_name)

        if op_name == "set_building_floors":
            bid = str(raw_op.get("building_id") or "").strip()
            target = bldg_by_id.get(bid)
            if target is None:
                raise SceneIRError("BUILDING_NOT_FOUND", 404, f"未找到建筑：{bid}")
            floors_val = _opt_float(raw_op.get("floors", raw_op.get("total_floors")))
            podium_val = _opt_float(raw_op.get("podium_floors"))
            tower_val = _opt_float(raw_op.get("tower_floors"))
            fh_val = _opt_float(raw_op.get("floor_height_m"))
            if fh_val is not None:
                if not (2.4 <= fh_val <= 8.0):
                    raise SceneIRError("INVALID_FLOOR_HEIGHT_M", 422)
                target["floor_height_m"] = round(fh_val, 2)
            if podium_val is not None or tower_val is not None:
                pf = int(round(podium_val)) if podium_val is not None else int(target.get("podium_floors") or 0)
                tf = int(round(tower_val)) if tower_val is not None else int(target.get("tower_floors") or 0)
                if not (0 <= pf <= 20) or not (0 <= tf <= 100) or (pf + tf) < 1:
                    raise SceneIRError("INVALID_FLOORS", 422)
                target["podium_floors"] = pf
                target["tower_floors"] = tf
                target["podium_height_m"] = None
                target["tower_height_m"] = None
            elif floors_val is not None:
                tot = int(round(floors_val))
                if not (1 <= tot <= 120):
                    raise SceneIRError("INVALID_FLOORS", 422)
                cur_pf = int(target.get("podium_floors") or 0)
                if int(target.get("tower_floors") or 0) > 0 and tot > cur_pf:
                    target["tower_floors"] = tot - cur_pf
                else:
                    target["podium_floors"] = tot
                    target["tower_floors"] = 0
                target["podium_height_m"] = None
                target["tower_height_m"] = None
            else:
                raise SceneIRError("MISSING_FLOORS_PARAM", 422)
            applied_log.append({"op": op_name, "building_id": bid})

        elif op_name == "set_podium_tower":
            bid = str(raw_op.get("building_id") or "").strip()
            target = bldg_by_id.get(bid)
            if target is None:
                raise SceneIRError("BUILDING_NOT_FOUND", 404, f"未找到建筑：{bid}")
            pf = _opt_float(raw_op.get("podium_floors"))
            tf = _opt_float(raw_op.get("tower_floors"))
            if pf is None or tf is None:
                raise SceneIRError("MISSING_PODIUM_TOWER_FLOORS", 422)
            pf_i, tf_i = int(round(pf)), int(round(tf))
            if not (0 <= pf_i <= 20) or not (0 <= tf_i <= 100) or (pf_i + tf_i) < 1:
                raise SceneIRError("INVALID_FLOORS", 422)
            target["podium_floors"] = pf_i
            target["tower_floors"] = tf_i
            target["podium_height_m"] = None
            target["tower_height_m"] = None
            if raw_op.get("tower_footprint_ratio") is not None:
                ratio = _opt_float(raw_op.get("tower_footprint_ratio"))
                if ratio is None or not (0.15 <= ratio <= 1.0):
                    raise SceneIRError("INVALID_TOWER_FOOTPRINT_RATIO", 422)
                target["tower_footprint_ratio"] = round(ratio, 3)
            if raw_op.get("stepback_m") is not None:
                sb = _opt_float(raw_op.get("stepback_m"))
                if sb is None or not (0.0 <= sb <= 30.0):
                    raise SceneIRError("INVALID_STEPBACK_M", 422)
                target["stepback_m"] = round(sb, 2)
            if raw_op.get("floor_height_m") is not None:
                fh = _opt_float(raw_op.get("floor_height_m"))
                if fh is None or not (2.4 <= fh <= 8.0):
                    raise SceneIRError("INVALID_FLOOR_HEIGHT_M", 422)
                target["floor_height_m"] = round(fh, 2)
            applied_log.append({"op": op_name, "building_id": bid, "podium_floors": pf_i, "tower_floors": tf_i})

        elif op_name == "set_roof_type":
            bid = str(raw_op.get("building_id") or "").strip()
            target = bldg_by_id.get(bid)
            if target is None:
                raise SceneIRError("BUILDING_NOT_FOUND", 404, f"未找到建筑：{bid}")
            rt = str(raw_op.get("roof_type") or "").strip().lower()
            if rt not in ALLOWED_ROOF_TYPES:
                raise SceneIRError("INVALID_ROOF_TYPE", 422, f"屋顶类型仅允许：{sorted(ALLOWED_ROOF_TYPES)}")
            target["roof_type"] = rt
            if raw_op.get("roof_height_m") is not None:
                rh = _opt_float(raw_op.get("roof_height_m"))
                if rh is None or not (0.0 <= rh <= 15.0):
                    raise SceneIRError("INVALID_ROOF_HEIGHT_M", 422)
                target["roof_height_m"] = round(rh, 2)
            else:
                target["roof_height_m"] = None
            applied_log.append({"op": op_name, "building_id": bid, "roof_type": rt})

        elif op_name == "set_material":
            bid = str(raw_op.get("building_id") or "").strip()
            target = bldg_by_id.get(bid)
            if target is None:
                raise SceneIRError("BUILDING_NOT_FOUND", 404, f"未找到建筑：{bid}")
            mat = str(raw_op.get("material_id") or "").strip()
            if mat not in MATERIAL_PALETTE:
                raise SceneIRError("INVALID_MATERIAL_ID", 422, f"未知材质：{mat}")
            target["material_id"] = mat
            if raw_op.get("tower_material_id") is not None:
                tmat = str(raw_op.get("tower_material_id") or "").strip()
                if tmat not in MATERIAL_PALETTE:
                    raise SceneIRError("INVALID_MATERIAL_ID", 422, f"未知塔楼材质：{tmat}")
                target["tower_material_id"] = tmat
            applied_log.append({"op": op_name, "building_id": bid, "material_id": mat})

        elif op_name == "set_parcel_setback":
            pid_target = str(raw_op.get("parcel_id") or "").strip()
            parcel = parcel_by_id.get(pid_target)
            if parcel is None:
                raise SceneIRError("PARCEL_NOT_FOUND", 404, f"未找到地块：{pid_target}")
            sb = _opt_float(raw_op.get("setback_m"))
            if sb is None or not (0.0 <= sb <= 60.0):
                raise SceneIRError("INVALID_SETBACK_M", 422)
            parcel["setback_m"] = round(sb, 2)
            applied_log.append({"op": op_name, "parcel_id": pid_target, "setback_m": round(sb, 2)})

        elif op_name == "add_camera":
            cam_name = str(raw_op.get("name") or f"Camera_{len(cameras) + 1}").strip()[:64]
            fov = _opt_float(raw_op.get("fov_deg")) or 45.0
            if not (15.0 <= fov <= 110.0):
                raise SceneIRError("INVALID_FOV_DEG", 422)
            ext = (doc.get("metadata") or {}).get("local_extent_m") or [0.0, 0.0, 0.0, 100.0, 100.0, 20.0]
            cx = (float(ext[0]) + float(ext[3])) * 0.5
            cy = (float(ext[1]) + float(ext[4])) * 0.5
            span = max(float(ext[3]) - float(ext[0]), float(ext[4]) - float(ext[1]), 60.0)
            az_deg = _opt_float(raw_op.get("azimuth_deg"))
            el_deg = _opt_float(raw_op.get("elevation_deg"))
            dist_m = _opt_float(raw_op.get("distance_m"))
            pos = raw_op.get("position_local_m")
            tgt = raw_op.get("target_local_m")
            if isinstance(pos, list) and len(pos) == 3 and all(_is_num(v) for v in pos):
                cam_pos = [round(float(v), 2) for v in pos]
            else:
                az = math.radians(az_deg if az_deg is not None else 225.0)
                el = math.radians(max(2.0, min(85.0, el_deg if el_deg is not None else 30.0)))
                d = max(10.0, min(2000.0, dist_m if dist_m is not None else span * 1.1))
                cam_pos = [
                    round(cx + d * math.cos(el) * math.sin(az), 2),
                    round(cy + d * math.cos(el) * math.cos(az), 2),
                    round(max(1.7, d * math.sin(el)), 2),
                ]
            if isinstance(tgt, list) and len(tgt) == 3 and all(_is_num(v) for v in tgt):
                cam_tgt = [round(float(v), 2) for v in tgt]
            else:
                cam_tgt = [round(cx, 2), round(cy, 2), round(max(2.0, float(ext[5]) * 0.35), 2)]
            cam_id = f"cam_{re.sub(r'[^A-Za-z0-9_]+', '_', cam_name.lower()).strip('_') or uuid4().hex[:6]}"
            cameras = [c for c in cameras if c.get("name") != cam_name and c.get("camera_id") != cam_id]
            cameras.append({
                "camera_id": cam_id,
                "name": cam_name,
                "position_local_m": cam_pos,
                "target_local_m": cam_tgt,
                "fov_deg": round(fov, 1),
                "up": [0.0, 0.0, 1.0],
            })
            doc["cameras"] = cameras
            applied_log.append({"op": op_name, "name": cam_name})

        elif op_name == "remove_proposed_building":
            bid = str(raw_op.get("building_id") or "").strip()
            target = bldg_by_id.get(bid)
            if target is None:
                raise SceneIRError("BUILDING_NOT_FOUND", 404, f"未找到建筑：{bid}")
            if target.get("role") != "proposed":
                raise SceneIRError(
                    "CANNOT_REMOVE_EXISTING_BUILDING",
                    422,
                    f"现状保留建筑 {bid} 不允许通过语义编辑直接删除。",
                )
            buildings = [b for b in buildings if str(b.get("building_id")) != bid]
            doc["buildings"] = buildings
            bldg_by_id.pop(bid, None)
            applied_log.append({"op": op_name, "building_id": bid})

    doc["scene_revision"] = int(doc.get("scene_revision") or 1) + 1
    doc["updated_at"] = _now_iso()
    if origin in ALLOWED_ORIGINS:
        doc["origin"] = "ai_edited" if (doc.get("origin") == "ai" and origin == "human") else origin
    history = doc.setdefault("edit_history", [])
    history.append({
        "revision": doc["scene_revision"],
        "origin": doc["origin"],
        "operations": applied_log,
        "timestamp": doc["updated_at"],
    })
    return recompute_scene_metrics(doc)


def scene_ir_to_wgs84_overlay(scene_ir: dict[str, Any] | UrbanDesignSceneIR) -> dict[str, Any]:
    """Project local-meter Scene IR back to WGS84 GeoJSON FeatureCollection for MapLibre overlays."""
    doc = normalize_scene_ir(scene_ir)
    meta = doc.get("metadata") or {}
    crs_epsg = str(meta.get("crs_epsg") or "EPSG:4544")
    origin = (doc.get("transform") or {}).get("translate") or meta.get("local_origin_m") or [0.0, 0.0, 0.0]
    ox, oy = float(origin[0]), float(origin[1])
    inv = Transformer.from_crs(crs_epsg, "EPSG:4326", always_xy=True).transform

    def _local_poly_to_wgs(ring: list[list[float]], holes: list[list[list[float]]] | None = None) -> dict[str, Any] | None:
        poly = _ring_to_polygon(ring, holes)
        if poly is None:
            return None
        proj_p = affinity.translate(poly, xoff=ox, yoff=oy)
        wgs_p = shapely_transform(inv, proj_p)
        return mapping(wgs_p)

    def _local_line_to_wgs(pts: list[list[float]]) -> dict[str, Any] | None:
        if not pts or len(pts) < 2:
            return None
        ln = LineString(pts)
        proj_l = affinity.translate(ln, xoff=ox, yoff=oy)
        return mapping(shapely_transform(inv, proj_l))

    features: list[dict[str, Any]] = []

    sb = doc.get("site_boundary")
    if isinstance(sb, dict) and sb.get("rings_local_m"):
        gj = _local_poly_to_wgs(sb["rings_local_m"][0], sb["rings_local_m"][1:])
        if gj is not None:
            features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "boundary",
                    "kind": "boundary",
                    "feature_ref": "site_boundary",
                    "name": sb.get("name", "规划红线"),
                    "area_m2": sb.get("area_m2"),
                },
            })

    for sb_zone in doc.get("setbacks") or []:
        gj = _local_poly_to_wgs(sb_zone.get("footprint_local_m") or [])
        if gj is not None:
            features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "scene_ir_setback",
                    "feature_ref": sb_zone.get("setback_id"),
                    "parcel_id": sb_zone.get("parcel_id"),
                    "setback_m": sb_zone.get("setback_m"),
                    "area_m2": sb_zone.get("area_m2"),
                },
            })

    for b in doc.get("buildings") or []:
        role = b.get("role", "proposed")
        gj = _local_poly_to_wgs(b.get("footprint_local_m") or [], b.get("holes_local_m"))
        if gj is not None:
            features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "building_footprint" if role == "existing" else "scene_ir_podium",
                    "baseline": role == "existing",
                    "feature_ref": b["building_id"],
                    "building_id": b["building_id"],
                    "stable_uid": b.get("stable_uid"),
                    "name": b.get("name"),
                    "role": role,
                    "height_m": b.get("podium_height_m") if role == "proposed" else b.get("total_height_m"),
                    "total_height_m": b.get("total_height_m"),
                    "floors": b.get("total_floors"),
                    "roof_type": b.get("roof_type"),
                    "material_id": b.get("material_id"),
                    "gfa_m2": b.get("gfa_m2"),
                },
            })
        if role == "proposed" and b.get("tower_floors", 0) > 0 and b.get("tower_footprint_local_m"):
            t_gj = _local_poly_to_wgs(b["tower_footprint_local_m"])
            if t_gj is not None:
                features.append({
                    "type": "Feature",
                    "geometry": t_gj,
                    "properties": {
                        "layer": "scene_ir_tower",
                        "feature_ref": f"{b['building_id']}_tower",
                        "building_id": b["building_id"],
                        "role": "proposed",
                        "tower_floors": b.get("tower_floors"),
                        "height_m": b.get("total_height_m"),
                        "roof_type": b.get("roof_type"),
                    },
                })

    for rd in doc.get("roads") or []:
        gj = _local_line_to_wgs(rd.get("centerline_local_m") or [])
        if gj is not None:
            features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "road",
                    "kind": "road",
                    "feature_ref": f"road_{rd.get('road_id')}",
                    "name": rd.get("name"),
                    "road_class": rd.get("road_class"),
                    "width_m": rd.get("width_m"),
                },
            })

    for gw in doc.get("green_water") or []:
        gj = _local_poly_to_wgs(gw.get("footprint_local_m") or [])
        if gj is not None:
            features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "green_water",
                    "kind": gw.get("kind", "park"),
                    "feature_ref": f"gw_{gw.get('feature_id')}",
                    "name": gw.get("name"),
                    "area_m2": gw.get("area_m2"),
                },
            })

    return {"type": "FeatureCollection", "features": features}


def _init_modeling_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS modeling_scenes (
            project_id VARCHAR NOT NULL,
            scene_id VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            variant VARCHAR NOT NULL,
            scene_revision BIGINT NOT NULL,
            crs_epsg VARCHAR NOT NULL,
            origin VARCHAR NOT NULL,
            source_massing_study_id VARCHAR,
            metrics_json VARCHAR NOT NULL,
            scene_json VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            updated_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, scene_id)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS modeling_exports (
            project_id VARCHAR NOT NULL,
            export_id VARCHAR NOT NULL,
            scene_id VARCHAR,
            target_dcc VARCHAR NOT NULL,
            format VARCHAR NOT NULL,
            filename VARCHAR NOT NULL,
            byte_size BIGINT NOT NULL,
            content_sha256 VARCHAR NOT NULL,
            receipt_json VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, export_id)
        )
    """)


class SceneIRStore:
    """Persists Scene IR snapshots and export receipts strictly inside `<project_dir>/harness-proposals.duckdb`."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    def save_scene(self, scene_ir: dict[str, Any] | UrbanDesignSceneIR) -> dict[str, Any]:
        doc = recompute_scene_metrics(deepcopy(normalize_scene_ir(scene_ir)))
        sid = _check_ref(str(doc.get("scene_id") or f"scn_{uuid4().hex[:12]}"), "INVALID_SCENE_ID")
        doc["scene_id"] = sid
        doc["project_id"] = self.project_id
        now = _now_iso()
        created_at = str(doc.get("created_at") or now)
        updated_at = str(doc.get("updated_at") or now)
        doc["created_at"] = created_at
        doc["updated_at"] = updated_at
        crs_epsg = str((doc.get("metadata") or {}).get("crs_epsg") or "EPSG:4544")
        title = str(doc.get("title") or sid)[:120]
        variant = str(doc.get("variant") or "A")[:16]
        rev = int(doc.get("scene_revision") or 1)
        origin = str(doc.get("origin") or "human")
        if origin not in ALLOWED_ORIGINS:
            origin = "human"
        study_id = doc.get("source_massing_study_id")

        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_modeling_tables(db)
                db.execute(
                    """
                    INSERT OR REPLACE INTO modeling_scenes(
                        project_id, scene_id, title, variant, scene_revision, crs_epsg,
                        origin, source_massing_study_id, metrics_json, scene_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        self.project_id,
                        sid,
                        title,
                        variant,
                        rev,
                        crs_epsg,
                        origin,
                        study_id,
                        _encode(doc.get("metrics") or {}),
                        _encode(doc),
                        created_at,
                        updated_at,
                    ],
                )
        return {
            "project_id": self.project_id,
            "scene_id": sid,
            "title": title,
            "variant": variant,
            "scene_revision": rev,
            "crs_epsg": crs_epsg,
            "origin": origin,
            "metrics": doc.get("metrics") or {},
            "updated_at": updated_at,
        }

    def get_scene(self, scene_id: str) -> dict[str, Any] | None:
        sid = _check_ref(scene_id, "INVALID_SCENE_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_modeling_tables(db)
                row = db.execute(
                    "SELECT scene_json FROM modeling_scenes WHERE project_id = ? AND scene_id = ?",
                    [self.project_id, sid],
                ).fetchone()
                if row is None:
                    return None
                return json.loads(row[0])

    def list_scenes(self, limit: int = 30) -> list[dict[str, Any]]:
        cap = max(1, min(100, int(limit)))
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_modeling_tables(db)
                rows = db.execute(
                    """
                    SELECT scene_id, title, variant, scene_revision, crs_epsg, origin,
                           source_massing_study_id, metrics_json, created_at, updated_at
                    FROM modeling_scenes
                    WHERE project_id = ?
                    ORDER BY updated_at DESC, scene_id DESC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                return [
                    {
                        "project_id": self.project_id,
                        "scene_id": r[0],
                        "title": r[1],
                        "variant": r[2],
                        "scene_revision": int(r[3]),
                        "crs_epsg": r[4],
                        "origin": r[5],
                        "source_massing_study_id": r[6],
                        "metrics": json.loads(r[7]),
                        "created_at": r[8],
                        "updated_at": r[9],
                    }
                    for r in rows
                ]

    def record_export(
        self,
        *,
        scene_id: str | None,
        target_dcc: str,
        fmt: str,
        filename: str,
        byte_size: int,
        content_sha256: str,
        receipt: dict[str, Any],
    ) -> dict[str, Any]:
        eid = f"exp_{uuid4().hex[:12]}"
        now = _now_iso()
        clean_dcc = str(target_dcc or "cad").strip().lower()[:32]
        clean_fmt = str(fmt or "zip").strip().lower()[:32]
        clean_fn = str(filename or f"{clean_dcc}.{clean_fmt}").strip()[:180]
        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_modeling_tables(db)
                db.execute(
                    """
                    INSERT INTO modeling_exports(
                        project_id, export_id, scene_id, target_dcc, format,
                        filename, byte_size, content_sha256, receipt_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        self.project_id,
                        eid,
                        scene_id,
                        clean_dcc,
                        clean_fmt,
                        clean_fn,
                        int(byte_size),
                        str(content_sha256)[:128],
                        _encode(receipt),
                        now,
                    ],
                )
        return {
            "export_id": eid,
            "project_id": self.project_id,
            "scene_id": scene_id,
            "target_dcc": clean_dcc,
            "format": clean_fmt,
            "filename": clean_fn,
            "byte_size": int(byte_size),
            "content_sha256": str(content_sha256),
            "created_at": now,
        }

    def list_exports(self, scene_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        cap = max(1, min(200, int(limit)))
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_modeling_tables(db)
                if scene_id:
                    rows = db.execute(
                        """
                        SELECT export_id, scene_id, target_dcc, format, filename,
                               byte_size, content_sha256, receipt_json, created_at
                        FROM modeling_exports
                        WHERE project_id = ? AND scene_id = ?
                        ORDER BY created_at DESC, export_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, str(scene_id), cap],
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT export_id, scene_id, target_dcc, format, filename,
                               byte_size, content_sha256, receipt_json, created_at
                        FROM modeling_exports
                        WHERE project_id = ?
                        ORDER BY created_at DESC, export_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, cap],
                    ).fetchall()
                return [
                    {
                        "export_id": r[0],
                        "scene_id": r[1],
                        "target_dcc": r[2],
                        "format": r[3],
                        "filename": r[4],
                        "byte_size": int(r[5]),
                        "content_sha256": r[6],
                        "receipt": json.loads(r[7]),
                        "created_at": r[8],
                    }
                    for r in rows
                ]
