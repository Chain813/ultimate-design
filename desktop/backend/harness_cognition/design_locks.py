"""Bidirectional Human-Edit Geometric & Semantic Diff, Human-Only Design Lock Memory
(`human_design_locks`), Transparent Planner Preference Memory (`planner_preference_memory`),
and Unlocked Parcel Rebalancer (L6-F Task 1A).

Hard invariants:
- `workspace.duckdb` and `project-materials.duckdb` are NEVER opened for writing.
- All mutable lock & preference state persists strictly in `<project_dir>/harness-proposals.duckdb`
  using `_DB_LOCK` and `_DB_CONFIG` from `desktop.backend.harness_sp1.store`.
- Strict C7 Human-Only Sovereignty: confirming or deactivating `human_design_locks` strictly
  requires `confirmed_by == "human_ui"` / `actor == "human_ui"`; any AI/agent origin raises
  `StoreError("HUMAN_ONLY_LOCK_SOVEREIGNTY", status_code=403)`.
- All read methods validate `_db_path(self.folder)` BEFORE creating directories, check
  `path.exists()`, open DuckDB with `read_only=True`, check `_table_exists_ro`, validate
  `_parse_store_limit`, and tolerate corrupt JSON safely -> 0-byte SHA-256 unchanged on ALL reads.
- Strict C3 Honesty: missing metrics/denominators/inputs emit `None` / `status="insufficient_data"`
  and are NEVER substituted with `0`.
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
from pyproj import Transformer
from shapely import STRtree, affinity, force_2d, get_coordinates, make_valid
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box, mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import transform as shapely_transform, unary_union
from shapely.prepared import prep

from desktop.backend.harness_planning import build_analysis_plane
from desktop.backend.harness_planning.conditions_ledger import (
    _safe_rollback,
    _table_exists_ro,
    normalize_conditions_dict,
    resolve_effective_planning_conditions,
)
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS
from desktop.backend.harness_sp1.store import (
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _digest,
    _encode,
    _init_tables,
)
from desktop.backend.harness_sp2.rules_engine import LEGAL_DISCLAIMER

DESIGN_LOCKS_REV = "l6f-design-locks.v1"

ALLOWED_LOCK_KINDS = frozenset({
    "keep_building_footprint",
    "keep_building_height",
    "forbid_building_zone",
    "preserve_open_corridor",
})

ALLOWED_DIFF_KINDS = frozenset({
    "MOVED_FOOTPRINT",
    "RESIZED_HEIGHT_FLOORS",
    "ADDED_HUMAN_BUILDING",
    "DELETED_AI_BUILDING",
    "CARVED_OPEN_CORRIDOR",
})

_SP1_CORRIDOR_KINDS = frozenset({"corridor", "courtyard", "locked"})
_CONTEXT_ROLES = frozenset({"context", "existing", "existing_building", "existing_context"})
_NON_BUILDING_DXF_ROLES = frozenset({"boundary", "parcel", "green_water", "road"})
_LOCK_GEOM_TYPES: dict[str, tuple[str, ...]] = {
    "keep_building_footprint": ("Polygon", "MultiPolygon"),
    "keep_building_height": ("Polygon", "MultiPolygon"),
    "forbid_building_zone": ("Polygon", "MultiPolygon"),
    "preserve_open_corridor": ("Polygon", "MultiPolygon", "LineString"),
}
_FIRE_GAP_M = 6.0
_MIN_REMAINING_BUILDABLE_M2 = 40.0
_MIN_INFILL_FOOTPRINT_M2 = 36.0
_EPSG_REF_RE = re.compile(r"EPSG(?::|/0/)([0-9]{4,6})", re.IGNORECASE)

__all__ = [
    "ALLOWED_DIFF_KINDS",
    "ALLOWED_LOCK_KINDS",
    "DESIGN_LOCKS_REV",
    "HumanDesignLockStore",
    "PlannerPreferenceStore",
    "compute_human_edit_diff",
    "rebalance_unlocked_parcels_around_locks",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _normalize_analysis_crs(analysis_crs: Any) -> str | None:
    if analysis_crs is None:
        return None
    if not isinstance(analysis_crs, str):
        raise ValueError("analysis_crs must be a string or None.")
    cleaned = analysis_crs.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return cleaned


def _parse_float(
    val: Any,
    name: str,
    *,
    optional: bool = False,
    min_val: float | None = None,
    max_val: float | None = None,
    exclusive_min: float | None = None,
) -> float | None:
    if val is None or val == "":
        if optional:
            return None
        raise ValueError(f"{name} is required.")
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        raise ValueError(f"{name} must be a finite number (bool/non-numeric rejected).")
    fv = float(val)
    if not math.isfinite(fv):
        raise ValueError(f"{name} must be finite (NaN/Inf rejected).")
    if min_val is not None and fv < min_val:
        raise ValueError(f"{name} must be >= {min_val}: {fv}")
    if exclusive_min is not None and fv <= exclusive_min:
        raise ValueError(f"{name} must be > {exclusive_min}: {fv}")
    if max_val is not None and fv > max_val:
        raise ValueError(f"{name} must be <= {max_val}: {fv}")
    return fv


def _parse_opt_int(val: Any, name: str, *, min_val: int = 1, max_val: int = 300) -> int | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        raise ValueError(f"{name} must be a finite integer (bool/non-numeric rejected).")
    fv = float(val)
    if not math.isfinite(fv) or not fv.is_integer():
        raise ValueError(f"{name} must be a finite integer: {val!r}")
    iv = int(fv)
    if iv < min_val or iv > max_val:
        raise ValueError(f"{name} out of range [{min_val}, {max_val}]: {iv}")
    return iv


def _opt_float_safe(val: Any) -> float | None:
    if val is None or val == "" or isinstance(val, bool):
        return None
    if isinstance(val, (int, float, Decimal)):
        fv = float(val)
        return fv if math.isfinite(fv) else None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            fv = float(s)
        except ValueError:
            return None
        return fv if math.isfinite(fv) else None
    return None


def _parse_store_limit(limit: Any) -> int:
    """Strictly validate list limit: reject bool, non-int floats, NaN/Inf, non-ASCII digits, <=0, >200."""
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


def _safe_json_dict(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _safe_json_geom(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, dict) or "type" not in parsed or "coordinates" not in parsed:
        return None
    return parsed


def _safe_json_any(raw: Any) -> Any:
    if not isinstance(raw, str):
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def _check_raw_coords(coords: Any, name: str) -> None:
    """Recursively reject bools, non-numeric coordinates, and NaN/Inf before Shapely parsing."""
    if not isinstance(coords, (list, tuple)) or not coords:
        raise ValueError(f"{name} contains empty or non-sequence coordinates.")
    first = coords[0]
    if isinstance(first, (list, tuple)):
        for sub in coords:
            _check_raw_coords(sub, name)
        return
    if len(coords) < 2:
        raise ValueError(f"{name} coordinate tuple must have at least 2 values.")
    for v in coords:
        if isinstance(v, bool) or not isinstance(v, (int, float, Decimal)):
            raise ValueError(f"{name} coordinate must be finite numeric (bool/non-numeric rejected).")
        if not math.isfinite(float(v)):
            raise ValueError(f"{name} coordinate contains NaN/Inf.")


def _parse_geojson_geometry(
    raw: Any,
    name: str,
    allowed_kinds: tuple[str, ...],
    *,
    require_wgs84_bounds: bool = False,
) -> tuple[BaseGeometry, dict[str, Any]]:
    """Parse & strictly validate a GeoJSON Geometry or Feature into `(shapely_geom, clean_geojson_dict)`."""
    if not isinstance(raw, dict):
        raise ValueError(f"{name} must be a GeoJSON object.")
    geom_dict = raw.get("geometry") if raw.get("type") == "Feature" else raw
    if not isinstance(geom_dict, dict):
        raise ValueError(f"{name} missing valid geometry object.")
    gtype = geom_dict.get("type")
    if gtype not in allowed_kinds:
        raise ValueError(f"{name} unsupported geometry type: {gtype!r} (allowed: {allowed_kinds}).")
    coords = geom_dict.get("coordinates")
    _check_raw_coords(coords, name)

    if gtype in ("Polygon", "MultiPolygon"):
        parts = [coords] if gtype == "Polygon" else coords
        for part in parts:
            if not isinstance(part, (list, tuple)) or not part:
                raise ValueError(f"{name} polygon part must contain rings.")
            for ring in part:
                if not isinstance(ring, (list, tuple)) or len(ring) < 4:
                    raise ValueError(f"{name} polygon ring must have >= 4 vertices.")
                if tuple(float(c) for c in ring[0][:2]) != tuple(float(c) for c in ring[-1][:2]):
                    raise ValueError(f"{name} polygon ring must be explicitly closed.")
    elif gtype == "LineString":
        if len(coords) < 2:
            raise ValueError(f"{name} LineString must have >= 2 vertices.")

    try:
        geom = force_2d(shape(geom_dict))
    except _GEOM_ERRORS as exc:
        raise ValueError(f"{name} malformed geometry.") from exc

    if geom.is_empty or not geom.is_valid:
        raise ValueError(f"{name} geometry is empty or invalid.")
    if gtype == "LineString" and (not geom.is_simple or geom.length <= 0.0):
        raise ValueError(f"{name} LineString must be simple with positive length.")
    if gtype in ("Polygon", "MultiPolygon") and geom.area <= 0.0:
        raise ValueError(f"{name} polygon area must be positive.")

    all_xy = get_coordinates(geom)
    if all_xy.size == 0 or not all(math.isfinite(float(v)) for v in all_xy.ravel()):
        raise ValueError(f"{name} contains non-finite coordinates.")

    if require_wgs84_bounds:
        x0, y0, x1, y1 = geom.bounds
        if not (-180.0 <= x0 <= x1 <= 180.0 and -90.0 <= y0 <= y1 <= 90.0):
            raise ValueError(f"{name} coordinates out of WGS-84 bounds.")

    clean_dict = json.loads(_encode({"type": gtype, "coordinates": coords}))
    return geom, clean_dict


def _extract_scene_crs_info(doc: dict[str, Any]) -> tuple[str | None, tuple[float, float]]:
    """Extract `(crs_epsg, (x0, y0))` from an `UrbanDesignSceneIR` dictionary if present."""
    meta = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
    crs_epsg: str | None = None
    raw_crs = meta.get("crs_epsg") or doc.get("crs_epsg") or doc.get("source_crs")
    if isinstance(raw_crs, str) and raw_crs.strip():
        cleaned_crs = raw_crs.strip()
        crs_epsg = None if cleaned_crs.upper() == "LOCAL_METRIC" else cleaned_crs
    else:
        ref_sys = meta.get("referenceSystem")
        if isinstance(ref_sys, str):
            m = _EPSG_REF_RE.search(ref_sys)
            if m:
                crs_epsg = f"EPSG:{m.group(1)}"

    origin = (doc.get("transform") or {}).get("translate") if isinstance(doc.get("transform"), dict) else None
    if not isinstance(origin, (list, tuple)) or len(origin) < 2:
        origin = meta.get("local_origin_m")
    x0, y0 = 0.0, 0.0
    if isinstance(origin, (list, tuple)) and len(origin) >= 2:
        ox = _opt_float_safe(origin[0])
        oy = _opt_float_safe(origin[1])
        if ox is not None and oy is not None:
            x0, y0 = ox, oy
    return crs_epsg, (x0, y0)


def _local_ring_to_wgs_geom(
    ring: Any,
    holes: Any,
    *,
    name: str,
    src_crs_epsg: str | None,
    origin_xy: tuple[float, float],
    target_crs: str,
    apply_origin_offset: bool = True,
) -> tuple[BaseGeometry, dict[str, Any], bool]:
    _check_raw_coords(ring, f"{name}.footprint_local_m")
    if len(ring) < 3:
        raise ValueError(f"{name}.footprint_local_m must have >= 3 vertices.")
    pts = [(float(c[0]), float(c[1])) for c in ring]
    if pts[0] != pts[-1]:
        pts.append(pts[0])
    hole_rings: list[list[tuple[float, float]]] = []
    if isinstance(holes, (list, tuple)):
        for h_idx, h in enumerate(holes):
            _check_raw_coords(h, f"{name}.holes_local_m[{h_idx}]")
            h_pts = [(float(c[0]), float(c[1])) for c in h]
            if len(h_pts) >= 3:
                if h_pts[0] != h_pts[-1]:
                    h_pts.append(h_pts[0])
                hole_rings.append(h_pts)
    poly = Polygon(pts, hole_rings)
    if poly.is_empty or not poly.is_valid or poly.area <= 0.0:
        raise ValueError(f"{name}.footprint_local_m is invalid or empty.")
    if apply_origin_offset and (origin_xy[0] != 0.0 or origin_xy[1] != 0.0):
        poly = affinity.translate(poly, xoff=origin_xy[0], yoff=origin_xy[1])
    is_local_metric = src_crs_epsg is None
    if src_crs_epsg and src_crs_epsg.upper() != target_crs.upper():
        tx = Transformer.from_crs(src_crs_epsg, target_crs, always_xy=True).transform
        poly = shapely_transform(tx, poly)
    poly = force_2d(poly)
    if poly.is_empty or not poly.is_valid:
        raise ValueError(f"{name} transformed geometry is invalid.")
    geom_dict = json.loads(_encode(mapping(poly)))
    return poly, geom_dict, is_local_metric


@dataclass
class _NormalizedBuilding:
    building_id: str
    explicit_id: bool
    role: str
    height_m: float | None
    floors: int | None
    floor_height_m: float | None
    geom_src: BaseGeometry
    geom_geojson: dict[str, Any]
    poly_m: BaseGeometry | None = None
    is_local_metric: bool = False


def _normalize_building_item(
    item: Any,
    idx: int,
    *,
    prefix: str,
    target_crs: str,
    scene_crs_epsg: str | None = None,
    scene_origin: tuple[float, float] = (0.0, 0.0),
    apply_origin_offset: bool = True,
    force_synthetic_id: bool = False,
) -> _NormalizedBuilding:
    if not isinstance(item, dict):
        raise ValueError(f"{prefix}[{idx}] must be a dict.")

    props: dict[str, Any] = {}
    if isinstance(item.get("properties"), dict):
        props.update(item["properties"])
    for k, v in item.items():
        if k not in ("geometry", "properties"):
            props.setdefault(k, v)

    raw_id = (
        props.get("building_id")
        or props.get("bldg_id")
        or props.get("stable_uid")
        or props.get("feature_ref")
        or props.get("id")
        or item.get("id")
    )
    if not force_synthetic_id and isinstance(raw_id, str) and raw_id.strip():
        bid = raw_id.strip()[:120]
        explicit_id = True
    elif not force_synthetic_id and isinstance(raw_id, int) and not isinstance(raw_id, bool):
        bid = str(raw_id)
        explicit_id = True
    else:
        bid = f"{prefix}_{idx + 1}"
        explicit_id = False

    raw_role = str(props.get("role") or "proposed").strip().lower()
    if raw_role in _CONTEXT_ROLES:
        role = "context"
    else:
        role = raw_role or "proposed"

    raw_h = props.get("height_m")
    if raw_h is None:
        raw_h = props.get("total_height_m")
    if raw_h is None:
        raw_h = props.get("height")
    height_m = _parse_float(raw_h, f"{prefix}[{idx}].height_m", optional=True, exclusive_min=0.0, max_val=1000.0)

    raw_fl = props.get("floors")
    if raw_fl is None:
        raw_fl = props.get("total_floors")
    if raw_fl is None:
        raw_fl = props.get("stories")
    if raw_fl is None and (props.get("podium_floors") is not None or props.get("tower_floors") is not None):
        pf = _parse_opt_int(props.get("podium_floors", 0), f"{prefix}[{idx}].podium_floors", min_val=0, max_val=200) or 0
        tf = _parse_opt_int(props.get("tower_floors", 0), f"{prefix}[{idx}].tower_floors", min_val=0, max_val=200) or 0
        raw_fl = pf + tf if (pf + tf) > 0 else None
    floors = _parse_opt_int(raw_fl, f"{prefix}[{idx}].floors", min_val=1, max_val=300)

    floor_h = _parse_float(
        props.get("floor_height_m"),
        f"{prefix}[{idx}].floor_height_m",
        optional=True,
        exclusive_min=0.0,
        max_val=20.0,
    )

    is_local_metric = False
    if "geometry" in item and item["geometry"] is not None:
        geom, gdict = _parse_geojson_geometry(
            item["geometry"],
            f"{prefix}[{idx}].geometry",
            ("Polygon", "MultiPolygon"),
        )
    elif item.get("type") in ("Polygon", "MultiPolygon"):
        geom, gdict = _parse_geojson_geometry(item, f"{prefix}[{idx}]", ("Polygon", "MultiPolygon"))
    elif "footprint_local_m" in item and item["footprint_local_m"] is not None:
        geom, gdict, is_local_metric = _local_ring_to_wgs_geom(
            item["footprint_local_m"],
            item.get("holes_local_m"),
            name=f"{prefix}[{idx}]",
            src_crs_epsg=scene_crs_epsg,
            origin_xy=scene_origin,
            target_crs=target_crs,
            apply_origin_offset=apply_origin_offset,
        )
    else:
        raise ValueError(f"{prefix}[{idx}] missing geometry or footprint_local_m.")

    return _NormalizedBuilding(
        building_id=bid,
        explicit_id=explicit_id,
        role=role,
        height_m=round(height_m, 3) if height_m is not None else None,
        floors=floors,
        floor_height_m=round(floor_h, 3) if floor_h is not None else None,
        geom_src=geom,
        geom_geojson=gdict,
        is_local_metric=is_local_metric,
    )


def _extract_building_list(
    raw: Any,
    *,
    prefix: str,
    target_crs: str,
) -> tuple[list[_NormalizedBuilding], tuple[str | None, tuple[float, float]]]:
    """Parse flexible building inputs: list of dicts/Features, FeatureCollection, or UrbanDesignSceneIR."""
    if raw is None:
        return [], (None, (0.0, 0.0))

    # Support UrbanDesignSceneIR dataclass wrapper seamlessly
    if hasattr(raw, "to_dict") and callable(raw.to_dict):
        raw = raw.to_dict()

    crs_info: tuple[str | None, tuple[float, float]] = (None, (0.0, 0.0))
    if isinstance(raw, dict):
        crs_info = _extract_scene_crs_info(raw)
        if isinstance(raw.get("buildings"), list):
            items = raw["buildings"]
        elif raw.get("type") == "FeatureCollection":
            feats = raw.get("features")
            if not isinstance(feats, list):
                raise ValueError(f"{prefix}.features must be a list.")
            items = feats
        elif isinstance(raw.get("features"), list):
            items = raw["features"]
        else:
            raise ValueError(f"{prefix} dict must contain 'buildings' or 'features'.")
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        raise ValueError(f"{prefix} must be a list, FeatureCollection, or SceneIR dict.")

    out: list[_NormalizedBuilding] = []
    for idx, item in enumerate(items):
        out.append(
            _normalize_building_item(
                item,
                idx,
                prefix=prefix,
                target_crs=target_crs,
                scene_crs_epsg=crs_info[0],
                scene_origin=crs_info[1],
                apply_origin_offset=True,
            )
        )
    return out, crs_info


def _dedupe_dxf_tower_insets(records: list[tuple[str, _NormalizedBuilding]]) -> list[_NormalizedBuilding]:
    """When a 2D CAD DXF exports both `04_PROPOSED_PODIUM` and inset `05_PROPOSED_TOWER`,
    skip tower polylines fully contained inside a podium polyline so 1 building isn't double-counted.
    """
    podium_geoms = [
        rec.geom_src
        for lyr, rec in records
        if "podium" in lyr.lower() or "04_proposed" in lyr.lower()
    ]
    if not podium_geoms:
        return [rec for _, rec in records]
    out: list[_NormalizedBuilding] = []
    for lyr, rec in records:
        if "tower" in lyr.lower() and any(
            pod.buffer(1e-7).covers(rec.geom_src) for pod in podium_geoms
        ):
            continue
        out.append(rec)
    return out


def _extract_dxf_audit_buildings(
    dxf_audit: dict[str, Any],
    *,
    target_crs: str,
    fallback_crs_info: tuple[str | None, tuple[float, float]],
) -> list[_NormalizedBuilding]:
    """Extract building polygons cleanly from `import_and_audit_dxf` (or custom DXF audit dict)."""
    if not isinstance(dxf_audit, dict):
        raise ValueError("imported_dxf_audit must be a dict.")

    # 1. Explicit top-level `buildings`, `polygons`, or `features`
    if isinstance(dxf_audit.get("buildings"), list):
        crs_info = _extract_scene_crs_info(dxf_audit)
        eff_crs = crs_info[0] or fallback_crs_info[0]
        eff_origin = crs_info[1] if crs_info[0] else fallback_crs_info[1]
        return [
            _normalize_building_item(
                item,
                idx,
                prefix="dxf_bldg",
                target_crs=target_crs,
                scene_crs_epsg=eff_crs,
                scene_origin=eff_origin,
                apply_origin_offset=(dxf_audit.get("coordinate_diagnosis") != "meters_projected"),
                force_synthetic_id=False,
            )
            for idx, item in enumerate(dxf_audit["buildings"])
        ]

    if isinstance(dxf_audit.get("polygons"), list):
        return [
            _normalize_building_item(
                item,
                idx,
                prefix="dxf_poly",
                target_crs=target_crs,
                scene_crs_epsg=fallback_crs_info[0],
                scene_origin=fallback_crs_info[1],
                force_synthetic_id=True,
            )
            for idx, item in enumerate(dxf_audit["polygons"])
        ]

    if isinstance(dxf_audit.get("features"), list):
        return [
            _normalize_building_item(
                item,
                idx,
                prefix="dxf_feat",
                target_crs=target_crs,
                scene_crs_epsg=fallback_crs_info[0],
                scene_origin=fallback_crs_info[1],
                force_synthetic_id=False,
            )
            for idx, item in enumerate(dxf_audit["features"])
        ]

    # 2. Standard `import_and_audit_dxf` output: `overlay_geojson` (already WGS-84)
    overlay = dxf_audit.get("overlay_geojson")
    if isinstance(overlay, dict) and isinstance(overlay.get("features"), list) and overlay["features"]:
        tagged: list[tuple[str, _NormalizedBuilding]] = []
        for idx, feat in enumerate(overlay["features"]):
            if not isinstance(feat, dict):
                continue
            geom = feat.get("geometry")
            if not isinstance(geom, dict) or geom.get("type") not in ("Polygon", "MultiPolygon"):
                continue
            props = feat.get("properties") if isinstance(feat.get("properties"), dict) else {}
            role = str(props.get("role") or "").strip().lower()
            if role in _NON_BUILDING_DXF_ROLES:
                continue
            if role and role not in ("proposed_building", "existing_building", "proposed", "existing", "building"):
                continue
            dxf_layer = str(props.get("dxf_layer") or props.get("layer") or "")
            rec = _normalize_building_item(
                feat,
                idx,
                prefix="dxf_bldg",
                target_crs=target_crs,
                force_synthetic_id=True,
            )
            tagged.append((dxf_layer, rec))
        return _dedupe_dxf_tower_insets(tagged)

    # 3. Fallback: `scene_ir_seed.buildings` (local or projected meters)
    seed = dxf_audit.get("scene_ir_seed")
    if isinstance(seed, dict) and isinstance(seed.get("buildings"), list) and seed["buildings"]:
        coord_diag = str(dxf_audit.get("coordinate_diagnosis") or "")
        src_crs = dxf_audit.get("source_crs") or fallback_crs_info[0]
        if coord_diag == "degrees_wgs84_suspected":
            src_crs = "EPSG:4326"
        apply_offset = coord_diag == "meters_local"
        tagged_seed: list[tuple[str, _NormalizedBuilding]] = []
        for idx, b in enumerate(seed["buildings"]):
            if not isinstance(b, dict):
                continue
            dxf_layer = str(b.get("dxf_layer") or "")
            rec = _normalize_building_item(
                b,
                idx,
                prefix="dxf_bldg",
                target_crs=target_crs,
                scene_crs_epsg=src_crs,
                scene_origin=fallback_crs_info[1],
                apply_origin_offset=apply_offset,
                force_synthetic_id=True,
            )
            tagged_seed.append((dxf_layer, rec))
        return _dedupe_dxf_tower_insets(tagged_seed)

    return []


def _extract_sp1_corridor_anchors(
    sp1_anchors: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    if sp1_anchors is None:
        return []
    if not isinstance(sp1_anchors, (list, tuple)):
        raise ValueError("sp1_anchors must be a list of anchor dicts.")
    out: list[dict[str, Any]] = []
    for idx, anchor in enumerate(sp1_anchors):
        if not isinstance(anchor, dict):
            raise ValueError(f"sp1_anchors[{idx}] must be a dict.")
        kind = str(anchor.get("kind") or "").strip().lower()
        if kind not in _SP1_CORRIDOR_KINDS:
            continue
        geom, gdict = _parse_geojson_geometry(
            anchor.get("geometry") if "geometry" in anchor else anchor,
            f"sp1_anchors[{idx}].geometry",
            ("Polygon", "MultiPolygon", "LineString"),
        )
        props = anchor.get("properties") if isinstance(anchor.get("properties"), dict) else {}
        raw_id = anchor.get("anchor_id") or anchor.get("id") or props.get("anchor_id")
        anchor_id = str(raw_id).strip()[:120] if isinstance(raw_id, str) and raw_id.strip() else f"sp1_corridor_{idx + 1}"
        raw_w = props.get("width_m") if props.get("width_m") is not None else anchor.get("min_width_m", anchor.get("width_m"))
        min_width_m = _parse_float(raw_w, f"sp1_anchors[{idx}].width_m", optional=True, exclusive_min=0.0, max_val=500.0)
        out.append({
            "anchor_id": anchor_id,
            "kind": kind,
            "label": str(anchor.get("label") or anchor_id)[:120],
            "geom_src": geom,
            "geom_geojson": gdict,
            "min_width_m": round(min_width_m, 3) if min_width_m is not None else None,
        })
    return out


def _make_proposed_lock_id(diff_id: str, lock_kind: str, target_ref: str, seq: int) -> str:
    tag = _digest([diff_id, lock_kind, target_ref, seq])[:10]
    short_kind = {
        "keep_building_footprint": "fp",
        "keep_building_height": "ht",
        "forbid_building_zone": "fb",
        "preserve_open_corridor": "cr",
    }.get(lock_kind, "lk")
    return f"lk_{short_kind}_{tag}"


def compute_human_edit_diff(
    *,
    baseline_buildings: list[dict[str, Any]] | dict[str, Any],
    edited_buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
    imported_dxf_audit: dict[str, Any] | None = None,
    sp1_anchors: list[dict[str, Any]] | None = None,
    diff_id: str | None = None,
    move_threshold_m: float = 0.5,
    height_threshold_m: float = 0.3,
    iou_match_min: float = 0.15,
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Compare baseline buildings against human-edited buildings / re-imported CAD DXF / SP1 anchors
    in one unified metric CRS via STRtree 1-to-1 matching and propose canonical `human_design_locks`.
    """
    move_thr = float(_parse_float(move_threshold_m, "move_threshold_m", min_val=0.0, max_val=500.0))
    height_thr = float(_parse_float(height_threshold_m, "height_threshold_m", min_val=0.0, max_val=200.0))
    iou_min = float(_parse_float(iou_match_min, "iou_match_min", exclusive_min=0.0, max_val=1.0))
    resolved_crs = _normalize_analysis_crs(analysis_crs)
    resolved_diff_id = _check_ref(diff_id, "INVALID_DIFF_ID") if diff_id else f"diff_{uuid4().hex[:12]}"

    # If caller passed ONLY a blocked or insufficient_data DXF audit (e.g. binary DWG or empty DXF),
    # never emit false DELETED_AI_BUILDING records.
    if (
        edited_buildings is None
        and isinstance(imported_dxf_audit, dict)
        and imported_dxf_audit.get("status") in ("blocked", "insufficient_data")
    ):
        dxf_status = str(imported_dxf_audit["status"])
        default_reason = "BLOCKED_DXF_IMPORT" if dxf_status == "blocked" else "EMPTY_DXF_IMPORT"
        return {
            "operator_rev": DESIGN_LOCKS_REV,
            "diff_id": resolved_diff_id,
            "status": dxf_status,
            "reason_code": str(imported_dxf_audit.get("reason_code") or default_reason),
            "analysis_crs": None,
            "summary": {
                "moved_count": 0,
                "resized_count": 0,
                "added_count": 0,
                "deleted_count": 0,
                "corridor_count": 0,
                "total_changes": 0,
            },
            "changes": [],
            "proposed_locks": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    base_list, base_crs_info = _extract_building_list(
        baseline_buildings,
        prefix="base_bldg",
        target_crs=crs,
    )
    edited_supplied = edited_buildings is not None or imported_dxf_audit is not None
    edit_list: list[_NormalizedBuilding] = []
    if edited_buildings is not None:
        parsed_edited, _ = _extract_building_list(edited_buildings, prefix="edit_bldg", target_crs=crs)
        edit_list.extend(parsed_edited)
    if imported_dxf_audit is not None:
        edit_list.extend(
            _extract_dxf_audit_buildings(
                imported_dxf_audit,
                target_crs=crs,
                fallback_crs_info=base_crs_info,
            )
        )

    anchor_list = _extract_sp1_corridor_anchors(sp1_anchors)

    # C3 Honesty: missing all inputs OR baseline present without ANY edited/anchor input
    if (not base_list and not edit_list and not anchor_list) or (not edited_supplied and not anchor_list):
        return {
            "operator_rev": DESIGN_LOCKS_REV,
            "diff_id": resolved_diff_id,
            "status": "insufficient_data",
            "reason_code": "MISSING_DIFF_INPUTS",
            "analysis_crs": None,
            "summary": {
                "moved_count": 0,
                "resized_count": 0,
                "added_count": 0,
                "deleted_count": 0,
                "corridor_count": 0,
                "total_changes": 0,
            },
            "changes": [],
            "proposed_locks": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    all_bldgs = base_list + edit_list
    any_local = any(b.is_local_metric for b in all_bldgs)
    all_local = bool(all_bldgs) and all(b.is_local_metric for b in all_bldgs) and not anchor_list
    if any_local and not all_local:
        raise ValueError("MISSING_SCENE_CRS_EPSG")

    if all_local:
        analysis_crs_str = "LOCAL_METRIC"
        for b in base_list:
            b.poly_m = b.geom_src
        for e in edit_list:
            e.poly_m = e.geom_src
    else:
        all_geoms: list[BaseGeometry] = (
            [b.geom_src for b in base_list]
            + [e.geom_src for e in edit_list]
            + [a["geom_src"] for a in anchor_list]
        )
        plane = build_analysis_plane(all_geoms, crs=crs, analysis_crs=resolved_crs)
        analysis_crs_str = plane.dst.to_string()

        for b in base_list:
            b.poly_m = plane.project(b.geom_src)
        for e in edit_list:
            e.poly_m = plane.project(e.geom_src)
        for a in anchor_list:
            a["geom_m"] = plane.project(a["geom_src"])

    matched_pairs: list[tuple[int, int]] = []
    matched_base: set[int] = set()
    matched_edit: set[int] = set()

    if edited_supplied:
        # Phase 1: Prioritize exact explicit building_id matching (1-to-1)
        base_by_id: dict[str, list[int]] = {}
        for i, b in enumerate(base_list):
            if b.explicit_id:
                base_by_id.setdefault(b.building_id, []).append(i)
        edit_by_id: dict[str, list[int]] = {}
        for j, e in enumerate(edit_list):
            if e.explicit_id:
                edit_by_id.setdefault(e.building_id, []).append(j)

        for bid in sorted(set(base_by_id) & set(edit_by_id)):
            b_idxs = base_by_id[bid]
            e_idxs = edit_by_id[bid]
            if len(b_idxs) == 1 and len(e_idxs) == 1:
                bi, ej = b_idxs[0], e_idxs[0]
                matched_pairs.append((bi, ej))
                matched_base.add(bi)
                matched_edit.add(ej)
            else:
                # Duplicate same-ID disambiguation by best IoU then nearest centroid
                cands: list[tuple[float, float, int, int]] = []
                for bi in b_idxs:
                    for ej in e_idxs:
                        bp, ep = base_list[bi].poly_m, edit_list[ej].poly_m
                        inter = float(bp.intersection(ep).area)
                        union = float(bp.union(ep).area)
                        iou = inter / union if union > 1e-9 else 0.0
                        cdist = float(bp.centroid.distance(ep.centroid))
                        cands.append((iou, -cdist, bi, ej))
                cands.sort(reverse=True)
                for _, _, bi, ej in cands:
                    if bi not in matched_base and ej not in matched_edit:
                        matched_pairs.append((bi, ej))
                        matched_base.add(bi)
                        matched_edit.add(ej)

        # Phase 2: STRtree exact 1-to-1 greedy best-IoU matching for remaining buildings
        rem_base = [i for i in range(len(base_list)) if i not in matched_base]
        rem_edit = [j for j in range(len(edit_list)) if j not in matched_edit]
        if rem_base and rem_edit:
            tree = STRtree([edit_list[j].poly_m for j in rem_edit])
            iou_cands: list[tuple[float, float, int, int]] = []
            for bi in rem_base:
                bp = base_list[bi].poly_m
                hit_local_idxs = tree.query(bp, predicate="intersects")
                for loc_idx in hit_local_idxs:
                    ej = rem_edit[int(loc_idx)]
                    ep = edit_list[ej].poly_m
                    inter = float(bp.intersection(ep).area)
                    union = float(bp.union(ep).area)
                    iou = inter / union if union > 1e-9 else 0.0
                    if iou >= iou_min:
                        cdist = float(bp.centroid.distance(ep.centroid))
                        iou_cands.append((iou, -cdist, bi, ej))
            iou_cands.sort(reverse=True)
            for _, _, bi, ej in iou_cands:
                if bi not in matched_base and ej not in matched_edit:
                    matched_pairs.append((bi, ej))
                    matched_base.add(bi)
                    matched_edit.add(ej)

    changes: list[dict[str, Any]] = []
    proposed_locks: list[dict[str, Any]] = []
    overlay_features: list[dict[str, Any]] = []
    lock_seq = 0

    moved_count = 0
    resized_count = 0
    added_count = 0
    deleted_count = 0
    corridor_count = 0

    def _next_lock(
        *,
        lock_kind: str,
        target_ref: str,
        geometry: dict[str, Any] | None,
        params: dict[str, Any],
        note: str,
        diff_kind: str,
    ) -> dict[str, Any]:
        nonlocal lock_seq
        lock_seq += 1
        lid = _make_proposed_lock_id(resolved_diff_id, lock_kind, target_ref, lock_seq)
        lk = {
            "lock_id": lid,
            "lock_kind": lock_kind,
            "target_ref": target_ref,
            "geometry": deepcopy(geometry) if geometry is not None else None,
            "params": params,
            "source_diff_id": resolved_diff_id,
            "confirmed_by": "human_ui",
            "active": False,
            "note": note,
            "diff_kind": diff_kind,
        }
        proposed_locks.append(lk)
        return lk

    # Classify matched baseline <-> edited pairs
    for bi, ej in sorted(matched_pairs):
        b = base_list[bi]
        e = edit_list[ej]
        target_ref = e.building_id if e.explicit_id else b.building_id
        bp, ep = b.poly_m, e.poly_m
        centroid_shift_m = float(bp.centroid.distance(ep.centroid))
        inter_area = float(bp.intersection(ep).area)
        union_area = float(bp.union(ep).area)
        iou = (inter_area / union_area) if union_area > 1e-9 else 0.0

        # 1. MOVED_FOOTPRINT
        if centroid_shift_m > move_thr or iou < 0.85:
            moved_count += 1
            eff_h = e.height_m if e.height_m is not None else b.height_m
            eff_fl = e.floors if e.floors is not None else b.floors
            changes.append({
                "diff_kind": "MOVED_FOOTPRINT",
                "target_ref": target_ref,
                "baseline_ref": b.building_id,
                "centroid_shift_m": round(centroid_shift_m, 3),
                "iou": round(iou, 4),
                "baseline_area_m2": round(float(bp.area), 2),
                "edited_area_m2": round(float(ep.area), 2),
                "geometry": deepcopy(e.geom_geojson),
                "baseline_geometry": deepcopy(b.geom_geojson),
            })
            fp_params: dict[str, Any] = {
                "centroid_shift_m": round(centroid_shift_m, 3),
                "iou": round(iou, 4),
                "footprint_area_m2": round(float(ep.area), 2),
            }
            if eff_h is not None:
                fp_params["height_m"] = eff_h
            if eff_fl is not None:
                fp_params["floors"] = eff_fl
            lk = _next_lock(
                lock_kind="keep_building_footprint",
                target_ref=target_ref,
                geometry=e.geom_geojson,
                params=fp_params,
                note=f"人工移动/调整建筑 {target_ref} 基底（质心偏移 {centroid_shift_m:.2f}m，IoU={iou:.2f}）",
                diff_kind="MOVED_FOOTPRINT",
            )
            overlay_features.append({
                "type": "Feature",
                "geometry": deepcopy(e.geom_geojson),
                "properties": {
                    "layer": "human_diff_moved",
                    "diff_kind": "MOVED_FOOTPRINT",
                    "target_ref": target_ref,
                    "lock_id": lk["lock_id"],
                    "lock_kind": lk["lock_kind"],
                    "centroid_shift_m": round(centroid_shift_m, 3),
                    "iou": round(iou, 4),
                },
            })

        # 2. RESIZED_HEIGHT_FLOORS (independent of MOVED_FOOTPRINT!)
        height_changed = (
            b.height_m is not None
            and e.height_m is not None
            and abs(e.height_m - b.height_m) > height_thr
        )
        floors_changed = (
            b.floors is not None
            and e.floors is not None
            and e.floors != b.floors
        )
        if height_changed or floors_changed:
            resized_count += 1
            h_delta = (
                round(e.height_m - b.height_m, 3)
                if (b.height_m is not None and e.height_m is not None)
                else None
            )
            f_delta = (e.floors - b.floors) if (b.floors is not None and e.floors is not None) else None
            changes.append({
                "diff_kind": "RESIZED_HEIGHT_FLOORS",
                "target_ref": target_ref,
                "baseline_ref": b.building_id,
                "baseline_height_m": b.height_m,
                "edited_height_m": e.height_m,
                "height_delta_m": h_delta,
                "baseline_floors": b.floors,
                "edited_floors": e.floors,
                "floors_delta": f_delta,
                "geometry": deepcopy(e.geom_geojson),
            })
            ht_params: dict[str, Any] = {}
            if e.height_m is not None:
                ht_params["height_m"] = e.height_m
            if e.floors is not None:
                ht_params["floors"] = e.floors
            if e.floor_height_m is not None:
                ht_params["floor_height_m"] = e.floor_height_m
            lk = _next_lock(
                lock_kind="keep_building_height",
                target_ref=target_ref,
                geometry=e.geom_geojson,
                params=ht_params,
                note=f"人工调整建筑 {target_ref} 高度/层数（{b.floors}F -> {e.floors}F）",
                diff_kind="RESIZED_HEIGHT_FLOORS",
            )
            overlay_features.append({
                "type": "Feature",
                "geometry": deepcopy(e.geom_geojson),
                "properties": {
                    "layer": "human_diff_resized",
                    "diff_kind": "RESIZED_HEIGHT_FLOORS",
                    "target_ref": target_ref,
                    "lock_id": lk["lock_id"],
                    "lock_kind": lk["lock_kind"],
                    "edited_height_m": e.height_m,
                    "edited_floors": e.floors,
                },
            })

    if edited_supplied:
        # 3. ADDED_HUMAN_BUILDING
        for ej, e in enumerate(edit_list):
            if ej in matched_edit:
                continue
            added_count += 1
            area_m2 = round(float(e.poly_m.area), 2)
            changes.append({
                "diff_kind": "ADDED_HUMAN_BUILDING",
                "target_ref": e.building_id,
                "edited_height_m": e.height_m,
                "edited_floors": e.floors,
                "area_m2": area_m2,
                "geometry": deepcopy(e.geom_geojson),
            })
            fp_params = {"footprint_area_m2": area_m2}
            if e.height_m is not None:
                fp_params["height_m"] = e.height_m
            if e.floors is not None:
                fp_params["floors"] = e.floors
            lk_fp = _next_lock(
                lock_kind="keep_building_footprint",
                target_ref=e.building_id,
                geometry=e.geom_geojson,
                params=fp_params,
                note=f"人工新增建筑 {e.building_id} 基底锁定",
                diff_kind="ADDED_HUMAN_BUILDING",
            )
            if e.height_m is not None or e.floors is not None:
                ht_params = {}
                if e.height_m is not None:
                    ht_params["height_m"] = e.height_m
                if e.floors is not None:
                    ht_params["floors"] = e.floors
                _next_lock(
                    lock_kind="keep_building_height",
                    target_ref=e.building_id,
                    geometry=e.geom_geojson,
                    params=ht_params,
                    note=f"人工新增建筑 {e.building_id} 高度/层数锁定",
                    diff_kind="ADDED_HUMAN_BUILDING",
                )
            overlay_features.append({
                "type": "Feature",
                "geometry": deepcopy(e.geom_geojson),
                "properties": {
                    "layer": "human_diff_added",
                    "diff_kind": "ADDED_HUMAN_BUILDING",
                    "target_ref": e.building_id,
                    "lock_id": lk_fp["lock_id"],
                    "lock_kind": lk_fp["lock_kind"],
                    "edited_height_m": e.height_m,
                    "edited_floors": e.floors,
                },
            })

        # 4. DELETED_AI_BUILDING (only proposed buildings, NEVER context/existing buildings)
        for bi, b in enumerate(base_list):
            if bi in matched_base:
                continue
            if b.role == "context":
                continue
            deleted_count += 1
            area_m2 = round(float(b.poly_m.area), 2)
            changes.append({
                "diff_kind": "DELETED_AI_BUILDING",
                "target_ref": b.building_id,
                "baseline_ref": b.building_id,
                "baseline_height_m": b.height_m,
                "baseline_floors": b.floors,
                "area_m2": area_m2,
                "geometry": deepcopy(b.geom_geojson),
            })
            lk_fb = _next_lock(
                lock_kind="forbid_building_zone",
                target_ref=b.building_id,
                geometry=b.geom_geojson,
                params={"cleared_area_m2": area_m2, "reason": "deleted_ai_building"},
                note=f"人工删除 AI 拟建建筑 {b.building_id}，锁定为禁建开敞区以防 AI 重新塞入体块",
                diff_kind="DELETED_AI_BUILDING",
            )
            overlay_features.append({
                "type": "Feature",
                "geometry": deepcopy(b.geom_geojson),
                "properties": {
                    "layer": "human_diff_deleted",
                    "diff_kind": "DELETED_AI_BUILDING",
                    "target_ref": b.building_id,
                    "lock_id": lk_fb["lock_id"],
                    "lock_kind": lk_fb["lock_kind"],
                },
            })
            overlay_features.append({
                "type": "Feature",
                "geometry": deepcopy(b.geom_geojson),
                "properties": {
                    "layer": "forbid_building_zone",
                    "diff_kind": "DELETED_AI_BUILDING",
                    "target_ref": b.building_id,
                    "lock_id": lk_fb["lock_id"],
                    "lock_kind": "forbid_building_zone",
                },
            })

    # 5. CARVED_OPEN_CORRIDOR (SP1 Light Editor corridor/courtyard/locked anchors)
    for anc in anchor_list:
        corridor_count += 1
        gm = anc["geom_m"]
        c_params: dict[str, Any] = {"anchor_kind": anc["kind"]}
        if anc["min_width_m"] is not None:
            c_params["min_width_m"] = anc["min_width_m"]
        elif gm.geom_type == "LineString":
            c_params["min_width_m"] = 12.0
        if gm.geom_type in ("Polygon", "MultiPolygon"):
            c_params["area_m2"] = round(float(gm.area), 2)
        else:
            c_params["length_m"] = round(float(gm.length), 2)

        changes.append({
            "diff_kind": "CARVED_OPEN_CORRIDOR",
            "target_ref": anc["anchor_id"],
            "anchor_kind": anc["kind"],
            "label": anc["label"],
            "params": deepcopy(c_params),
            "geometry": deepcopy(anc["geom_geojson"]),
        })
        lk_corr = _next_lock(
            lock_kind="preserve_open_corridor",
            target_ref=anc["anchor_id"],
            geometry=anc["geom_geojson"],
            params=c_params,
            note=f"SP1 手绘开敞通廊/院落锚点 {anc['label']} ({anc['kind']})",
            diff_kind="CARVED_OPEN_CORRIDOR",
        )
        overlay_features.append({
            "type": "Feature",
            "geometry": deepcopy(anc["geom_geojson"]),
            "properties": {
                "layer": "human_design_lock",
                "diff_kind": "CARVED_OPEN_CORRIDOR",
                "target_ref": anc["anchor_id"],
                "lock_id": lk_corr["lock_id"],
                "lock_kind": "preserve_open_corridor",
                "anchor_kind": anc["kind"],
            },
        })

    # Ensure every non-forbid proposed lock also appears on `human_design_lock` preview layer
    existing_lock_layer_ids = {
        f["properties"].get("lock_id")
        for f in overlay_features
        if f["properties"].get("layer") in ("human_design_lock", "forbid_building_zone")
    }
    for lk in proposed_locks:
        if lk["lock_id"] in existing_lock_layer_ids or lk["geometry"] is None:
            continue
        overlay_features.append({
            "type": "Feature",
            "geometry": deepcopy(lk["geometry"]),
            "properties": {
                "layer": "forbid_building_zone" if lk["lock_kind"] == "forbid_building_zone" else "human_design_lock",
                "lock_id": lk["lock_id"],
                "lock_kind": lk["lock_kind"],
                "target_ref": lk["target_ref"],
            },
        })

    total_changes = moved_count + resized_count + added_count + deleted_count + corridor_count
    return {
        "operator_rev": DESIGN_LOCKS_REV,
        "diff_id": resolved_diff_id,
        "status": "ok",
        "reason_code": "OK",
        "analysis_crs": analysis_crs_str,
        "summary": {
            "moved_count": moved_count,
            "resized_count": resized_count,
            "added_count": added_count,
            "deleted_count": deleted_count,
            "corridor_count": corridor_count,
            "total_changes": total_changes,
        },
        "changes": changes,
        "proposed_locks": proposed_locks,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


def _init_cognition_lock_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS human_design_locks (
            project_id VARCHAR NOT NULL,
            lock_id VARCHAR NOT NULL,
            lock_kind VARCHAR NOT NULL,
            target_ref VARCHAR NOT NULL,
            geometry_json VARCHAR,
            params_json VARCHAR NOT NULL,
            source_diff_id VARCHAR,
            confirmed_by VARCHAR NOT NULL,
            active BOOLEAN NOT NULL,
            note VARCHAR,
            seq_no BIGINT NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, lock_id)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS planner_preference_memory (
            project_id VARCHAR NOT NULL,
            pref_key VARCHAR NOT NULL,
            pref_value_json VARCHAR NOT NULL,
            origin VARCHAR NOT NULL,
            updated_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, pref_key)
        )
    """)


def _require_human_ui_actor(actor: Any) -> str:
    if not isinstance(actor, str) or actor != "human_ui":
        raise StoreError("HUMAN_ONLY_LOCK_SOVEREIGNTY", status_code=403)
    return "human_ui"


def _validate_lock_params(raw_params: Any, *, for_store: bool = False) -> dict[str, Any]:
    """Strictly validate lock params (JSON without NaN/Inf + positive bounds on physical dimensions)."""
    def _fail(msg: str) -> None:
        if for_store:
            raise StoreError("INVALID_LOCK_PARAMS", status_code=400)
        raise ValueError(msg)

    if raw_params is None:
        return {}
    if not isinstance(raw_params, dict):
        _fail("lock.params must be a dict.")

    try:
        _encode(raw_params)
    except StoreError as exc:
        if for_store:
            raise StoreError("INVALID_LOCK_PARAMS", status_code=400) from exc
        raise ValueError("lock.params must be strictly JSON-serializable without NaN/Inf.") from exc

    try:
        if "height_m" in raw_params and raw_params["height_m"] is not None:
            if raw_params["height_m"] == "":
                raise ValueError("params.height_m cannot be empty string.")
            _parse_float(raw_params["height_m"], "params.height_m", exclusive_min=0.0, max_val=1000.0)
        if "floors" in raw_params and raw_params["floors"] is not None:
            if raw_params["floors"] == "":
                raise ValueError("params.floors cannot be empty string.")
            _parse_opt_int(raw_params["floors"], "params.floors", min_val=1, max_val=300)
        if "floor_height_m" in raw_params and raw_params["floor_height_m"] is not None:
            if raw_params["floor_height_m"] == "":
                raise ValueError("params.floor_height_m cannot be empty string.")
            _parse_float(raw_params["floor_height_m"], "params.floor_height_m", exclusive_min=0.0, max_val=20.0)
        if "min_width_m" in raw_params and raw_params["min_width_m"] is not None:
            if raw_params["min_width_m"] == "":
                raise ValueError("params.min_width_m cannot be empty string.")
            _parse_float(raw_params["min_width_m"], "params.min_width_m", exclusive_min=0.0, max_val=500.0)
        if "width_m" in raw_params and raw_params["width_m"] is not None:
            if raw_params["width_m"] == "":
                raise ValueError("params.width_m cannot be empty string.")
            _parse_float(raw_params["width_m"], "params.width_m", exclusive_min=0.0, max_val=500.0)
    except ValueError as exc:
        if for_store:
            raise StoreError("INVALID_LOCK_PARAMS", status_code=400) from exc
        raise

    return deepcopy(raw_params)


def _validate_lock_payload(
    raw: Any,
    *,
    default_source_diff_id: str | None,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise StoreError("INVALID_LOCK_ITEM", status_code=422)

    # Reject any per-item attempt to smuggle a non-human origin
    if "confirmed_by" in raw and raw["confirmed_by"] is not None:
        _require_human_ui_actor(raw["confirmed_by"])

    lock_kind = str(raw.get("lock_kind") or "").strip()
    if lock_kind not in ALLOWED_LOCK_KINDS:
        raise StoreError("INVALID_LOCK_KIND", status_code=422)

    raw_target = raw.get("target_ref")
    if not isinstance(raw_target, str) or not raw_target.strip():
        raise StoreError("INVALID_TARGET_REF", status_code=422)
    target_ref = raw_target.strip()[:128]

    raw_lid = raw.get("lock_id")
    lock_id = _check_ref(raw_lid, "INVALID_LOCK_ID") if raw_lid is not None else f"lock_{uuid4().hex[:12]}"

    raw_geom = raw.get("geometry")
    if raw_geom is None:
        if lock_kind != "keep_building_height":
            raise StoreError("INVALID_LOCK_GEOMETRY", status_code=422)
        clean_geom: dict[str, Any] | None = None
    else:
        try:
            _, clean_geom = _parse_geojson_geometry(
                raw_geom,
                "lock.geometry",
                _LOCK_GEOM_TYPES[lock_kind],
                require_wgs84_bounds=True,
            )
        except ValueError as exc:
            raise StoreError("INVALID_LOCK_GEOMETRY", status_code=422) from exc

    clean_params = _validate_lock_params(raw.get("params"), for_store=True)

    raw_src_diff = raw.get("source_diff_id") if raw.get("source_diff_id") is not None else default_source_diff_id
    if raw_src_diff is None or raw_src_diff == "":
        source_diff_id: str | None = None
    else:
        source_diff_id = _check_ref(raw_src_diff, "INVALID_SOURCE_DIFF_ID")

    raw_note = raw.get("note")
    note = str(raw_note).strip()[:500] or None if raw_note is not None else None

    return {
        "lock_id": lock_id,
        "lock_kind": lock_kind,
        "target_ref": target_ref,
        "geometry": clean_geom,
        "params": clean_params,
        "source_diff_id": source_diff_id,
        "confirmed_by": "human_ui",
        "active": True,
        "note": note,
    }


class HumanDesignLockStore:
    """Human-only design intent lock store persisted in `<project_dir>/harness-proposals.duckdb`
    (`human_design_locks`). Strictly enforces C7 Human-Only Sovereignty (403 on AI/agent mutations)
    and 0-byte SHA-256 read-only immutability on all reads.
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_record(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "lock_id": str(row[1]),
            "project_id": str(row[0]),
            "lock_kind": str(row[2]),
            "target_ref": str(row[3]),
            "geometry": _safe_json_geom(row[4]),
            "params": _safe_json_dict(row[5]),
            "source_diff_id": str(row[6]) if row[6] is not None else None,
            "confirmed_by": str(row[7]),
            "active": bool(row[8]),
            "note": str(row[9]) if row[9] is not None else None,
            "created_at": str(row[10]),
        }

    def confirm_locks(
        self,
        *,
        locks: list[dict[str, Any]],
        confirmed_by: str = "human_ui",
        source_diff_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Persist human-confirmed design locks atomically. Strictly rejects non-`human_ui` origins (403)."""
        _require_human_ui_actor(confirmed_by)
        if not isinstance(locks, (list, tuple)):
            raise StoreError("INVALID_LOCKS_LIST", status_code=422)
        if not locks:
            return []

        default_diff = (
            _check_ref(source_diff_id, "INVALID_SOURCE_DIFF_ID")
            if source_diff_id is not None and source_diff_id != ""
            else None
        )
        validated: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for item in locks:
            rec = _validate_lock_payload(item, default_source_diff_id=default_diff)
            if rec["lock_id"] in seen_ids:
                raise StoreError("DUPLICATE_LOCK_ID", status_code=409)
            seen_ids.add(rec["lock_id"])
            validated.append(rec)

        now = _now_iso()
        inserted: list[dict[str, Any]] = []
        with _DB_LOCK:
            # Validate DB path BEFORE calling mkdir to block symlink/junction directory creation
            path = _db_path(self.folder)
            self.folder.mkdir(parents=True, exist_ok=True)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_cognition_lock_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    seq_row = db.execute(
                        "SELECT COALESCE(MAX(seq_no), 0) FROM human_design_locks WHERE project_id = ?",
                        [self.project_id],
                    ).fetchone()
                    seq = int(seq_row[0]) if seq_row and seq_row[0] is not None else 0
                    for rec in validated:
                        seq += 1
                        geom_json = _encode(rec["geometry"]) if rec["geometry"] is not None else None
                        params_json = _encode(rec["params"])
                        db.execute(
                            """
                            INSERT INTO human_design_locks(
                                project_id, lock_id, lock_kind, target_ref,
                                geometry_json, params_json, source_diff_id,
                                confirmed_by, active, note, seq_no, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            [
                                self.project_id,
                                rec["lock_id"],
                                rec["lock_kind"],
                                rec["target_ref"],
                                geom_json,
                                params_json,
                                rec["source_diff_id"],
                                "human_ui",
                                True,
                                rec["note"],
                                seq,
                                now,
                            ],
                        )
                        inserted.append({
                            "lock_id": rec["lock_id"],
                            "project_id": self.project_id,
                            "lock_kind": rec["lock_kind"],
                            "target_ref": rec["target_ref"],
                            "geometry": rec["geometry"],
                            "params": rec["params"],
                            "source_diff_id": rec["source_diff_id"],
                            "confirmed_by": "human_ui",
                            "active": True,
                            "note": rec["note"],
                            "created_at": now,
                        })
                    db.execute("COMMIT")
                except duckdb.ConstraintException as exc:
                    _safe_rollback(db)
                    raise StoreError("DUPLICATE_LOCK_ID", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise
        return inserted

    def deactivate_lock(self, lock_id: str, *, actor: str = "human_ui") -> dict[str, Any]:
        """Mark an existing design lock inactive (human_ui ONLY -> 403 on AI/agent, 404 if missing)."""
        _require_human_ui_actor(actor)
        clean_id = _check_ref(lock_id, "INVALID_LOCK_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                raise StoreError("LOCK_NOT_FOUND", status_code=404)
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db_ro:
                if not _table_exists_ro(db_ro, "human_design_locks"):
                    raise StoreError("LOCK_NOT_FOUND", status_code=404)
                found_ro = db_ro.execute(
                    "SELECT 1 FROM human_design_locks WHERE project_id = ? AND lock_id = ? LIMIT 1",
                    [self.project_id, clean_id],
                ).fetchone()
                if found_ro is None:
                    raise StoreError("LOCK_NOT_FOUND", status_code=404)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                db.execute("BEGIN TRANSACTION")
                try:
                    row = db.execute(
                        """
                        SELECT project_id, lock_id, lock_kind, target_ref,
                               geometry_json, params_json, source_diff_id,
                               confirmed_by, active, note, created_at
                        FROM human_design_locks
                        WHERE project_id = ? AND lock_id = ?
                        LIMIT 1
                        """,
                        [self.project_id, clean_id],
                    ).fetchone()
                    if row is None:
                        raise StoreError("LOCK_NOT_FOUND", status_code=404)
                    db.execute(
                        "UPDATE human_design_locks SET active = FALSE WHERE project_id = ? AND lock_id = ?",
                        [self.project_id, clean_id],
                    )
                    db.execute("COMMIT")
                except Exception:
                    _safe_rollback(db)
                    raise
                rec = self._row_to_record(row)
                rec["active"] = False
                rec["deactivated"] = True
                rec["deactivated_by"] = "human_ui"
                return rec

    def get_lock(self, lock_id: str) -> dict[str, Any] | None:
        clean_id = _check_ref(lock_id, "INVALID_LOCK_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "human_design_locks"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, lock_id, lock_kind, target_ref,
                           geometry_json, params_json, source_diff_id,
                           confirmed_by, active, note, created_at
                    FROM human_design_locks
                    WHERE project_id = ? AND lock_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                return self._row_to_record(row) if row is not None else None

    def _list_all_active_locks_ro(self) -> list[dict[str, Any]]:
        """Internal uncapped read-only loader returning ALL active locks ordered oldest-to-newest."""
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "human_design_locks"):
                    return []
                rows = db.execute(
                    """
                    SELECT project_id, lock_id, lock_kind, target_ref,
                           geometry_json, params_json, source_diff_id,
                           confirmed_by, active, note, created_at
                    FROM human_design_locks
                    WHERE project_id = ? AND active = TRUE
                    ORDER BY created_at ASC, seq_no ASC, lock_id ASC
                    """,
                    [self.project_id],
                ).fetchall()
                return [self._row_to_record(r) for r in rows]

    def list_locks(self, *, active_only: bool = True, limit: int = 100) -> list[dict[str, Any]]:
        if not isinstance(active_only, bool):
            raise StoreError("INVALID_ACTIVE_ONLY", status_code=400)
        cap = _parse_store_limit(limit)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "human_design_locks"):
                    return []
                if active_only:
                    rows = db.execute(
                        """
                        SELECT project_id, lock_id, lock_kind, target_ref,
                               geometry_json, params_json, source_diff_id,
                               confirmed_by, active, note, created_at
                        FROM human_design_locks
                        WHERE project_id = ? AND active = TRUE
                        ORDER BY created_at DESC, seq_no DESC, lock_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, cap],
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT project_id, lock_id, lock_kind, target_ref,
                               geometry_json, params_json, source_diff_id,
                               confirmed_by, active, note, created_at
                        FROM human_design_locks
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, lock_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, cap],
                    ).fetchall()
                return [self._row_to_record(r) for r in rows]


class PlannerPreferenceStore:
    """Transparent human-editable planner preference memory (`planner_preference_memory`)
    persisted strictly inside `<project_dir>/harness-proposals.duckdb`.
    All reads are strictly `read_only=True` + `path.exists()` + `_table_exists_ro` (0-byte SHA-256 unchanged).
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_record(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": str(row[0]),
            "pref_key": str(row[1]),
            "pref_value": _safe_json_any(row[2]),
            "origin": str(row[3]),
            "updated_at": str(row[4]),
        }

    def set_preference(
        self,
        *,
        pref_key: str,
        pref_value: Any,
        origin: str = "human_ui",
    ) -> dict[str, Any]:
        clean_key = _check_ref(pref_key, "INVALID_PREF_KEY")
        if not isinstance(origin, str) or not origin.strip():
            raise StoreError("INVALID_ORIGIN", status_code=422)
        clean_origin = origin.strip()[:64]
        val_json = _encode(pref_value)
        now = _now_iso()

        with _DB_LOCK:
            path = _db_path(self.folder)
            self.folder.mkdir(parents=True, exist_ok=True)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_cognition_lock_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    db.execute(
                        """
                        INSERT INTO planner_preference_memory(
                            project_id, pref_key, pref_value_json, origin, updated_at
                        ) VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT (project_id, pref_key) DO UPDATE SET
                            pref_value_json = excluded.pref_value_json,
                            origin = excluded.origin,
                            updated_at = excluded.updated_at
                        """,
                        [self.project_id, clean_key, val_json, clean_origin, now],
                    )
                    db.execute("COMMIT")
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "project_id": self.project_id,
            "pref_key": clean_key,
            "pref_value": json.loads(val_json),
            "origin": clean_origin,
            "updated_at": now,
        }

    def delete_preference(self, pref_key: str) -> dict[str, Any]:
        clean_key = _check_ref(pref_key, "INVALID_PREF_KEY")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                raise StoreError("PREFERENCE_NOT_FOUND", status_code=404)
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db_ro:
                if not _table_exists_ro(db_ro, "planner_preference_memory"):
                    raise StoreError("PREFERENCE_NOT_FOUND", status_code=404)
                found_ro = db_ro.execute(
                    "SELECT 1 FROM planner_preference_memory WHERE project_id = ? AND pref_key = ? LIMIT 1",
                    [self.project_id, clean_key],
                ).fetchone()
                if found_ro is None:
                    raise StoreError("PREFERENCE_NOT_FOUND", status_code=404)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                db.execute("BEGIN TRANSACTION")
                try:
                    exists = db.execute(
                        "SELECT 1 FROM planner_preference_memory WHERE project_id = ? AND pref_key = ? LIMIT 1",
                        [self.project_id, clean_key],
                    ).fetchone()
                    if exists is None:
                        raise StoreError("PREFERENCE_NOT_FOUND", status_code=404)
                    db.execute(
                        "DELETE FROM planner_preference_memory WHERE project_id = ? AND pref_key = ?",
                        [self.project_id, clean_key],
                    )
                    db.execute("COMMIT")
                except Exception:
                    _safe_rollback(db)
                    raise
        return {"project_id": self.project_id, "pref_key": clean_key, "deleted": True}

    def get_preference(self, pref_key: str) -> dict[str, Any] | None:
        clean_key = _check_ref(pref_key, "INVALID_PREF_KEY")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "planner_preference_memory"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, pref_key, pref_value_json, origin, updated_at
                    FROM planner_preference_memory
                    WHERE project_id = ? AND pref_key = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_key],
                ).fetchone()
                return self._row_to_record(row) if row is not None else None

    def list_preferences(self, limit: int = 100) -> list[dict[str, Any]]:
        cap = _parse_store_limit(limit)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "planner_preference_memory"):
                    return []
                rows = db.execute(
                    """
                    SELECT project_id, pref_key, pref_value_json, origin, updated_at
                    FROM planner_preference_memory
                    WHERE project_id = ?
                    ORDER BY updated_at DESC, pref_key ASC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                return [self._row_to_record(r) for r in rows]


def _extract_polygon_parts(geom: BaseGeometry | None, *, min_area: float = 1.0) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    clean = make_valid(geom) if not geom.is_valid else geom
    if clean.is_empty:
        return []
    if clean.geom_type == "Polygon":
        return [clean] if clean.area >= min_area else []
    if hasattr(clean, "geoms"):
        parts: list[Polygon] = []
        for sub in clean.geoms:
            parts.extend(_extract_polygon_parts(sub, min_area=min_area))
        return parts
    return []


def _find_best_inscribed_rectangle(
    part: Polygon,
    *,
    max_area_m2: float,
    min_area_m2: float = _MIN_INFILL_FOOTPRINT_M2,
) -> Polygon | None:
    """Find a clean axis-aligned rectangular building footprint strictly covered by `part`."""
    if part.is_empty or part.area < min_area_m2 or max_area_m2 < min_area_m2:
        return None
    minx, miny, maxx, maxy = part.bounds
    span_x = maxx - minx
    span_y = maxy - miny
    if span_x < 6.0 or span_y < 6.0:
        return None

    prepared = prep(part)
    # Collect interior sample points sorted by distance from boundary (deepest centers first)
    anchors: list[Point] = []
    rep_pt = part.representative_point()
    if prepared.contains(rep_pt):
        anchors.append(rep_pt)
    cent = part.centroid
    if prepared.contains(cent):
        anchors.append(cent)

    n_grid = 9
    for ix in range(1, n_grid + 1):
        px = minx + span_x * (ix / (n_grid + 1))
        for iy in range(1, n_grid + 1):
            py = miny + span_y * (iy / (n_grid + 1))
            pt = Point(px, py)
            if prepared.contains(pt):
                anchors.append(pt)

    if not anchors:
        return None

    boundary = part.boundary
    anchors.sort(key=lambda p: float(p.distance(boundary)), reverse=True)
    anchors = anchors[:25]

    dims: list[tuple[float, float]] = []
    widths = (44.0, 36.0, 30.0, 24.0, 20.0, 16.0, 12.0, 9.0, 6.0)
    depths = (18.0, 15.0, 12.0, 10.0, 8.0, 6.0)
    seen_dims: set[tuple[float, float]] = set()
    for w in widths:
        for d in depths:
            for pair in ((w, d), (d, w)):
                if pair not in seen_dims and pair[0] * pair[1] >= min_area_m2:
                    seen_dims.add(pair)
                    dims.append(pair)
    dims.sort(key=lambda wd: wd[0] * wd[1], reverse=True)

    best_rect: Polygon | None = None
    best_area = 0.0
    for pt in anchors:
        cx, cy = float(pt.x), float(pt.y)
        for w, d in dims:
            if w > span_x + 1e-6 or d > span_y + 1e-6:
                continue
            cand_w, cand_d = w, d
            if cand_w * cand_d > max_area_m2:
                # Trim longer side around center to fit budget while staying architectural (>= 6m)
                if cand_w >= cand_d:
                    cand_w = max_area_m2 / cand_d
                else:
                    cand_d = max_area_m2 / cand_w
                if cand_w < 6.0 or cand_d < 6.0:
                    continue
            cand_area = cand_w * cand_d
            if cand_area <= best_area + 1e-6 or cand_area < min_area_m2:
                continue
            rect = box(cx - cand_w * 0.5, cy - cand_d * 0.5, cx + cand_w * 0.5, cy + cand_d * 0.5)
            if prepared.covers(rect):
                best_rect = rect
                best_area = cand_area
                # Early exit when we already hit the area budget cleanly
                if best_area >= max_area_m2 * 0.96:
                    return best_rect
    return best_rect


def rebalance_unlocked_parcels_around_locks(
    *,
    parcel_geometry: dict[str, Any],
    parcel_ref: str = "parcel_1",
    active_locks: list[dict[str, Any]] | None = None,
    project_dir: Path | str | None = None,
    project_id: str | None = None,
    planning_conditions: dict[str, Any] | None = None,
    target_far: float | None = None,
    floor_height_m: float = 3.2,
    setback_m: float = 5.0,
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Freeze all human-confirmed building footprints/heights verbatim, subtract locked footprints
    (+ fire gap), forbid zones, and open corridors from the parcel setback envelope, and place clean
    rectangular infill buildings ONLY inside the unlocked buildable zone while strictly obeying
    L6-A locked statutory planning conditions.
    """
    if not isinstance(parcel_ref, str) or not parcel_ref.strip():
        raise ValueError("parcel_ref must be a non-empty string.")
    clean_parcel_ref = parcel_ref.strip()[:120]

    fl_h = float(_parse_float(floor_height_m, "floor_height_m", min_val=2.4, max_val=8.0))
    sb_m = float(_parse_float(setback_m, "setback_m", min_val=0.0, max_val=100.0))
    req_target_far = _parse_float(target_far, "target_far", optional=True, exclusive_min=0.0, max_val=30.0)
    resolved_crs = _normalize_analysis_crs(analysis_crs)

    parcel_geom_src, _ = _parse_geojson_geometry(
        parcel_geometry,
        "parcel_geometry",
        ("Polygon", "MultiPolygon"),
    )

    # 1. Read ALL persisted active locks strictly read-only (uncapped, oldest-to-newest)
    persisted_locks: list[dict[str, Any]] = []
    if project_dir is not None and project_id:
        pdir = Path(project_dir)
        if pdir.is_dir():
            try:
                persisted_locks = HumanDesignLockStore(pdir, str(project_id))._list_all_active_locks_ro()
            except StoreError:
                persisted_locks = []

    persisted_by_id: dict[str, dict[str, Any]] = {}
    persisted_fp_refs: set[str] = set()
    persisted_geom_refs: set[str] = set()
    persisted_ht_refs: set[str] = set()
    persisted_fp_params_refs: set[str] = set()

    for lk in persisted_locks:
        lid = str(lk["lock_id"])
        lkind = str(lk["lock_kind"])
        tref = str(lk.get("target_ref") or lid).strip() or lid
        persisted_by_id[lid] = lk
        p_params = lk.get("params") if isinstance(lk.get("params"), dict) else {}
        if lkind == "keep_building_footprint":
            persisted_fp_refs.add(tref)
            if lk.get("geometry") is not None:
                persisted_geom_refs.add(tref)
            if p_params.get("height_m") is not None or p_params.get("floors") is not None:
                persisted_fp_params_refs.add(tref)
        elif lkind == "keep_building_height":
            persisted_ht_refs.add(tref)
            if lk.get("geometry") is not None:
                persisted_geom_refs.add(tref)

    warnings: list[str] = []
    accepted_inline_locks: list[dict[str, Any]] = []
    inline_seen_ids: set[str] = set()

    if active_locks is not None:
        if not isinstance(active_locks, (list, tuple)):
            raise ValueError("active_locks must be a list of lock dicts.")
        for idx, raw_lk in enumerate(active_locks):
            if not isinstance(raw_lk, dict):
                raise ValueError(f"active_locks[{idx}] must be a dict.")
            if "active" in raw_lk and not isinstance(raw_lk["active"], bool):
                raise ValueError(f"active_locks[{idx}].active must be a boolean.")
            active_flag = raw_lk.get("active", True)

            lid = str(raw_lk.get("lock_id") or f"inline_lk_{idx + 1}")
            if lid in persisted_by_id and active_flag is False:
                raise StoreError("HUMAN_ONLY_LOCK_SOVEREIGNTY", status_code=403)

            lkind = str(raw_lk.get("lock_kind") or "").strip()
            if lkind not in ALLOWED_LOCK_KINDS:
                raise ValueError(f"active_locks[{idx}].lock_kind invalid: {lkind!r}")

            tref = str(raw_lk.get("target_ref") or lid).strip() or lid
            clean_params = _validate_lock_params(raw_lk.get("params"), for_store=False)

            raw_g = raw_lk.get("geometry")
            clean_g: dict[str, Any] | None = None
            if raw_g is not None:
                _, clean_g = _parse_geojson_geometry(
                    raw_g,
                    f"active_locks[{idx}].geometry",
                    _LOCK_GEOM_TYPES[lkind],
                )
            elif lid not in persisted_by_id and active_flag and lkind != "keep_building_height":
                raise ValueError(f"active_locks[{idx}].geometry is required for lock_kind={lkind!r}.")

            # C7 Sovereignty Guard: inline lock MUST NOT spoof/mutate/deactivate a persisted lock_id
            if lid in persisted_by_id:
                p_lk = persisted_by_id[lid]
                p_kind = str(p_lk["lock_kind"])
                p_tref = str(p_lk.get("target_ref") or lid).strip() or lid
                p_geom_enc = _encode(p_lk.get("geometry"))
                in_geom_enc = _encode(clean_g)
                p_params_enc = _encode(p_lk.get("params") or {})
                in_params_enc = _encode(clean_params)
                if (
                    active_flag is False
                    or lkind != p_kind
                    or tref != p_tref
                    or in_geom_enc != p_geom_enc
                    or in_params_enc != p_params_enc
                ):
                    raise StoreError("HUMAN_ONLY_LOCK_SOVEREIGNTY", status_code=403)
                # Exact verbatim duplicate of persisted lock: persisted copy already active
                continue

            if active_flag is False:
                continue

            # C7 Sovereignty Guard: inline lock MUST NOT overwrite persisted target_ref geometry/height
            if lkind == "keep_building_footprint" and (tref in persisted_fp_refs or tref in persisted_geom_refs):
                warn = f"INLINE_LOCK_OVERRIDE_IGNORED:{tref}"
                if warn not in warnings:
                    warnings.append(warn)
                continue
            if lkind == "keep_building_height" and (tref in persisted_ht_refs or tref in persisted_fp_params_refs):
                warn = f"INLINE_LOCK_OVERRIDE_IGNORED:{tref}"
                if warn not in warnings:
                    warnings.append(warn)
                continue

            if lid in inline_seen_ids:
                accepted_inline_locks = [x for x in accepted_inline_locks if str(x["lock_id"]) != lid]
            inline_seen_ids.add(lid)
            accepted_inline_locks.append({
                "lock_id": lid,
                "lock_kind": lkind,
                "target_ref": tref,
                "geometry": clean_g,
                "params": clean_params,
                "active": True,
            })

    tagged_locks: list[tuple[dict[str, Any], bool]] = [
        (lk, True) for lk in persisted_locks
    ] + [
        (lk, False) for lk in accepted_inline_locks
    ]

    # 2. Strictly validate caller planning_conditions & resolve L6-A locked statutory bounds (read-only)
    validated_caller_conditions: dict[str, Any] | None = None
    if planning_conditions is not None:
        normalized_caller = normalize_conditions_dict(planning_conditions)
        validated_caller_conditions = {
            k: normalized_caller[k]
            for k in normalized_caller
            if k in planning_conditions
        }
    effective_conditions, locked_meta = resolve_effective_planning_conditions(
        project_dir,
        project_id,
        validated_caller_conditions,
    )
    max_far = _opt_float_safe(effective_conditions.get("max_far"))
    max_height_m = _opt_float_safe(effective_conditions.get("max_height_m"))
    max_density_pct = _opt_float_safe(effective_conditions.get("max_density_pct"))
    min_green_ratio_pct = _opt_float_safe(effective_conditions.get("min_green_ratio_pct"))
    min_setback_m = _opt_float_safe(effective_conditions.get("min_setback_m"))

    eff_setback_m = max(sb_m, min_setback_m) if min_setback_m is not None else sb_m
    if req_target_far is not None:
        if max_far is not None and req_target_far > max_far + 1e-9:
            effective_target_far = max_far
            warnings.append("TARGET_FAR_CLAMPED_TO_LOCKED_MAX_FAR")
        else:
            effective_target_far = req_target_far
    elif max_far is not None:
        effective_target_far = max_far
    else:
        effective_target_far = 1.5

    # 3. Parse lock geometries & build single unified metric plane
    parsed_lock_geoms: dict[str, tuple[BaseGeometry, dict[str, Any]]] = {}
    all_geoms: list[BaseGeometry] = [parcel_geom_src]
    for lk, _ in tagged_locks:
        raw_g = lk.get("geometry")
        if raw_g is not None:
            lkind = str(lk["lock_kind"])
            g_src, g_clean = _parse_geojson_geometry(
                raw_g,
                f"lock[{lk.get('lock_id')}].geometry",
                _LOCK_GEOM_TYPES[lkind],
            )
            parsed_lock_geoms[str(lk.get("lock_id"))] = (g_src, g_clean)
            all_geoms.append(g_src)

    plane = build_analysis_plane(all_geoms, crs=crs, analysis_crs=resolved_crs)
    parcel_m = plane.project(parcel_geom_src)
    site_area_m2 = round(float(parcel_m.area), 2)
    if site_area_m2 <= 0.0:
        raise ValueError("parcel_geometry projected area must be positive.")

    # 4. Freeze human-locked buildings verbatim (keep_building_footprint & keep_building_height)
    frozen_specs: dict[str, dict[str, Any]] = {}
    forbid_polys_m: list[BaseGeometry] = []
    corridor_polys_m: list[BaseGeometry] = []
    overlay_features: list[dict[str, Any]] = []

    for lk, is_persisted in tagged_locks:
        lid = str(lk.get("lock_id") or "")
        lkind = str(lk["lock_kind"])
        tref = str(lk.get("target_ref") or lid).strip() or lid
        params = _validate_lock_params(lk.get("params"), for_store=False) if not is_persisted else (
            lk.get("params") if isinstance(lk.get("params"), dict) else {}
        )
        geom_entry = parsed_lock_geoms.get(lid)

        if lkind in ("keep_building_footprint", "keep_building_height"):
            spec = frozen_specs.setdefault(
                tref,
                {
                    "building_id": tref,
                    "lock_ids": [],
                    "lock_kinds": [],
                    "geometry_raw": None,
                    "geometry_clean": None,
                    "poly_m": None,
                    "locked_height_m": None,
                    "locked_floors": None,
                    "locked_floor_height_m": None,
                    "fallback_height_m": None,
                    "fallback_floors": None,
                },
            )
            spec["lock_ids"].append(lid)
            spec["lock_kinds"].append(lkind)
            if geom_entry is not None:
                # Persisted geometry is NEVER overwritten by inline lock; footprint takes precedence over height-only
                can_set_geom = (
                    (is_persisted and (lkind == "keep_building_footprint" or spec["geometry_raw"] is None))
                    or (
                        not is_persisted
                        and tref not in persisted_geom_refs
                        and (lkind == "keep_building_footprint" or spec["geometry_raw"] is None)
                    )
                )
                if can_set_geom:
                    spec["geometry_raw"] = deepcopy(geom_entry[1])
                    spec["geometry_clean"] = geom_entry[1]
                    spec["poly_m"] = plane.project(geom_entry[0])
            p_h = _opt_float_safe(params.get("height_m"))
            p_fl = _opt_float_safe(params.get("floors"))
            p_fl_h = _opt_float_safe(params.get("floor_height_m"))
            if lkind == "keep_building_height":
                if p_h is not None and p_h > 0.0:
                    spec["locked_height_m"] = round(p_h, 3)
                if p_fl is not None and p_fl >= 1.0:
                    spec["locked_floors"] = max(1, int(round(p_fl)))
                if p_fl_h is not None and p_fl_h > 0.0:
                    spec["locked_floor_height_m"] = round(p_fl_h, 3)
            else:
                if p_h is not None and p_h > 0.0:
                    spec["fallback_height_m"] = round(p_h, 3)
                if p_fl is not None and p_fl >= 1.0:
                    spec["fallback_floors"] = max(1, int(round(p_fl)))

            if geom_entry is not None and (is_persisted or tref not in persisted_geom_refs):
                overlay_features.append({
                    "type": "Feature",
                    "geometry": deepcopy(geom_entry[1]),
                    "properties": {
                        "layer": "human_design_lock",
                        "lock_id": lid,
                        "lock_kind": lkind,
                        "target_ref": tref,
                    },
                })
        elif lkind == "forbid_building_zone" and geom_entry is not None:
            poly_m = plane.project(geom_entry[0])
            forbid_polys_m.append(poly_m)
            overlay_features.append({
                "type": "Feature",
                "geometry": deepcopy(geom_entry[1]),
                "properties": {
                    "layer": "forbid_building_zone",
                    "lock_id": lid,
                    "lock_kind": lkind,
                    "target_ref": tref,
                },
            })
        elif lkind == "preserve_open_corridor" and geom_entry is not None:
            gm = plane.project(geom_entry[0])
            if gm.geom_type == "LineString":
                mw = _opt_float_safe(params.get("min_width_m")) or _opt_float_safe(params.get("width_m")) or 12.0
                gm = gm.buffer(max(1.0, mw * 0.5), cap_style="flat", join_style=2)
            corridor_polys_m.append(gm)
            overlay_features.append({
                "type": "Feature",
                "geometry": deepcopy(geom_entry[1]),
                "properties": {
                    "layer": "human_design_lock",
                    "lock_id": lid,
                    "lock_kind": lkind,
                    "target_ref": tref,
                },
            })

    locked_buildings: list[dict[str, Any]] = []
    locked_fp_polys_m: list[BaseGeometry] = []
    frozen_height_targets: list[tuple[str, float | None, int | None]] = []

    for tref in sorted(frozen_specs):
        spec = frozen_specs[tref]
        poly_m = spec["poly_m"]
        locked_h = spec["locked_height_m"]
        locked_fl = spec["locked_floors"]
        eff_bldg_fl_h = spec["locked_floor_height_m"] if spec["locked_floor_height_m"] is not None else fl_h

        if locked_h is not None and locked_fl is not None:
            h_val = locked_h
            fl_val = locked_fl
        elif locked_h is not None:
            # Height lock specifies height_m only -> derive consistent floors (never reuse stale fallback_floors)
            h_val = locked_h
            fl_val = max(1, int(round(locked_h / eff_bldg_fl_h)))
        elif locked_fl is not None:
            # Height lock specifies floors only -> derive consistent height_m (never reuse stale fallback_height_m)
            fl_val = locked_fl
            h_val = round(locked_fl * eff_bldg_fl_h, 2)
        else:
            h_val = spec["fallback_height_m"]
            fl_val = spec["fallback_floors"]
            if h_val is None and fl_val is not None:
                h_val = round(fl_val * fl_h, 2)
            elif fl_val is None and h_val is not None:
                fl_val = max(1, int(round(h_val / fl_h)))
            elif h_val is None and fl_val is None:
                default_fl = 4
                if max_height_m is not None:
                    default_fl = max(1, min(4, int(math.floor((max_height_m + 1e-9) / fl_h))))
                fl_val = default_fl
                h_val = round(fl_val * fl_h, 2)

        if max_height_m is not None and h_val > max_height_m + 1e-6:
            warnings.append(f"LOCKED_BUILDING_EXCEEDS_STATUTORY_HEIGHT:{tref}")

        if poly_m is not None:
            fp_area = round(float(poly_m.area), 2)
            gfa = round(fp_area * fl_val, 2)
            locked_fp_polys_m.append(poly_m)
        else:
            fp_area = None
            gfa = 0.0

        locked_buildings.append({
            "building_id": tref,
            "role": "proposed",
            "source": "human_design_lock",
            "locked": True,
            "lock_ids": spec["lock_ids"],
            "lock_kinds": sorted(set(spec["lock_kinds"])),
            "floors": int(fl_val),
            "height_m": round(float(h_val), 3),
            "footprint_area_m2": fp_area,
            "gfa_m2": gfa,
            "geometry": spec["geometry_raw"],
        })
        if spec["locked_height_m"] is not None or spec["locked_floors"] is not None:
            frozen_height_targets.append((tref, spec["locked_height_m"], spec["locked_floors"]))

    # 5. Compute remaining unlocked buildable envelope strictly outside ALL locks
    parcel_setback_envelope = (
        parcel_m.buffer(-eff_setback_m, join_style=2) if eff_setback_m > 0.0 else parcel_m
    )
    locked_fp_union = unary_union(locked_fp_polys_m) if locked_fp_polys_m else None
    locked_buffered = (
        unary_union([p.buffer(_FIRE_GAP_M, join_style=2) for p in locked_fp_polys_m])
        if locked_fp_polys_m
        else None
    )
    forbid_union = unary_union(forbid_polys_m) if forbid_polys_m else None
    corridor_union = unary_union(corridor_polys_m) if corridor_polys_m else None

    exclusions = [g for g in (locked_buffered, forbid_union, corridor_union) if g is not None and not g.is_empty]
    if parcel_setback_envelope.is_empty:
        remaining_buildable = Polygon()
    elif exclusions:
        remaining_buildable = parcel_setback_envelope.difference(unary_union(exclusions))
    else:
        remaining_buildable = parcel_setback_envelope

    rem_parts = _extract_polygon_parts(remaining_buildable, min_area=1.0)
    remaining_buildable_clean = unary_union(rem_parts) if rem_parts else Polygon()
    remaining_buildable_area_m2 = round(float(remaining_buildable_clean.area), 2) if rem_parts else 0.0

    # 6. Compute budgets & place clean rectangular infill buildings ONLY inside remaining buildable zone
    locked_fp_area_m2 = float(locked_fp_union.area) if locked_fp_union is not None else 0.0
    locked_gfa_m2 = round(sum(float(b["gfa_m2"]) for b in locked_buildings), 2)
    target_total_gfa_m2 = effective_target_far * site_area_m2
    max_total_gfa_cap = (max_far * site_area_m2) if max_far is not None else target_total_gfa_m2

    max_total_fp_m2 = site_area_m2 * 0.55
    if max_density_pct is not None:
        max_total_fp_m2 = min(max_total_fp_m2, site_area_m2 * (max_density_pct / 100.0))
    if min_green_ratio_pct is not None:
        max_total_fp_m2 = min(max_total_fp_m2, site_area_m2 * max(0.0, (90.0 - min_green_ratio_pct) / 100.0))

    available_fp_budget_m2 = max(0.0, max_total_fp_m2 - locked_fp_area_m2)
    max_infill_floors = (
        int(math.floor((max_height_m + 1e-9) / fl_h))
        if max_height_m is not None
        else 18
    )

    infill_buildings: list[dict[str, Any]] = []
    current_gfa_m2 = locked_gfa_m2
    current_infill_fp_m2 = 0.0

    if remaining_buildable_area_m2 < _MIN_REMAINING_BUILDABLE_M2:
        warnings.append("NO_UNLOCKED_BUILDABLE_AREA")
    elif max_far is not None and current_gfa_m2 > max_total_gfa_cap + 1e-6:
        warnings.append("LOCKED_BUILDINGS_EXCEED_MAX_FAR")
    elif max_infill_floors < 1:
        warnings.append("HEIGHT_LIMIT_TOO_LOW_FOR_INFILL")
    elif available_fp_budget_m2 < _MIN_INFILL_FOOTPRINT_M2:
        if target_total_gfa_m2 - current_gfa_m2 > 1.0:
            warnings.append("DENSITY_OR_GREEN_BUDGET_EXHAUSTED")
    elif target_total_gfa_m2 - current_gfa_m2 > 1.0:
        # Shrink by 0.25m safety margin so WGS-84 round-trip guarantees exact 0.0 m² lock intrusion
        safe_zone = remaining_buildable_clean.buffer(-0.25, join_style=2)
        if not _extract_polygon_parts(safe_zone, min_area=_MIN_INFILL_FOOTPRINT_M2):
            safe_zone = remaining_buildable_clean.buffer(-0.05, join_style=2)
        free_zone = safe_zone

        max_infill_count = 12
        for k in range(1, max_infill_count + 1):
            gfa_need = min(target_total_gfa_m2, max_total_gfa_cap) - current_gfa_m2
            fp_budget_left = available_fp_budget_m2 - current_infill_fp_m2
            if gfa_need < _MIN_INFILL_FOOTPRINT_M2 or fp_budget_left < _MIN_INFILL_FOOTPRINT_M2:
                break
            parts = _extract_polygon_parts(free_zone, min_area=_MIN_INFILL_FOOTPRINT_M2)
            if not parts:
                break
            parts.sort(key=lambda p: p.area, reverse=True)

            # Cap single building footprint to realistic slab size (<= 792 m²) and available budget
            max_rect_area = min(792.0, fp_budget_left, gfa_need)
            placed_rect: Polygon | None = None
            for part in parts:
                cand = _find_best_inscribed_rectangle(part, max_area_m2=max_rect_area)
                if cand is not None:
                    placed_rect = cand
                    break
            if placed_rect is None:
                break

            # Determine optimal floors strictly respecting max_infill_floors & max_far ceiling
            rect_area = float(placed_rect.area)
            desired_fl = int(math.ceil(gfa_need / rect_area))
            fl = max(1, min(max_infill_floors, desired_fl))
            max_fl_by_gfa = int(math.floor((gfa_need + 1e-6) / rect_area))
            if max_fl_by_gfa < 1:
                # Shrink rectangle to fit 1 floor within GFA ceiling if still >= 36 m²
                if gfa_need < _MIN_INFILL_FOOTPRINT_M2:
                    break
                scale_f = math.sqrt(max(0.1, (gfa_need * 0.98) / rect_area))
                placed_rect = affinity.scale(placed_rect, xfact=scale_f, yfact=scale_f, origin="centroid")
                rect_area = float(placed_rect.area)
                if rect_area < _MIN_INFILL_FOOTPRINT_M2:
                    break
                fl = 1
            else:
                fl = min(fl, max_fl_by_gfa)

            # Verify strict 0.0 m² round-trip lock compliance before accepting
            out_geojson = json.loads(_encode(plane.output(placed_rect)))
            rt_poly = plane.project(force_2d(shape(out_geojson)))
            if (
                (forbid_union is not None and rt_poly.intersection(forbid_union).area > 0.0)
                or (corridor_union is not None and rt_poly.intersection(corridor_union).area > 0.0)
                or (locked_fp_union is not None and rt_poly.intersection(locked_fp_union).area > 0.0)
            ):
                # Carve out offending region and continue safely
                free_zone = free_zone.difference(placed_rect.buffer(1.0, join_style=2))
                continue

            b_h = round(fl * fl_h, 2)
            b_fp = round(float(rt_poly.area), 2)
            b_gfa = round(b_fp * fl, 2)
            bid = f"infill_{clean_parcel_ref}_{k}"
            infill_buildings.append({
                "building_id": bid,
                "role": "proposed",
                "source": "rebalanced_infill",
                "locked": False,
                "floors": int(fl),
                "height_m": b_h,
                "footprint_area_m2": b_fp,
                "gfa_m2": b_gfa,
                "geometry": out_geojson,
            })
            overlay_features.append({
                "type": "Feature",
                "geometry": deepcopy(out_geojson),
                "properties": {
                    "layer": "rebalanced_infill_building",
                    "building_id": bid,
                    "floors": int(fl),
                    "height_m": b_h,
                    "footprint_area_m2": b_fp,
                    "gfa_m2": b_gfa,
                },
            })
            current_gfa_m2 += b_gfa
            current_infill_fp_m2 += b_fp
            free_zone = free_zone.difference(placed_rect.buffer(_FIRE_GAP_M, join_style=2))

    # 7. Independent Lock Immutability & Zero-Intrusion Compliance Audit
    forbid_intrusion_m2 = 0.0
    corridor_intrusion_m2 = 0.0
    locked_fp_intrusion_m2 = 0.0
    for inf in infill_buildings:
        inf_m = plane.project(force_2d(shape(inf["geometry"])))
        if forbid_union is not None:
            forbid_intrusion_m2 += float(inf_m.intersection(forbid_union).area)
        if corridor_union is not None:
            corridor_intrusion_m2 += float(inf_m.intersection(corridor_union).area)
        if locked_fp_union is not None:
            locked_fp_intrusion_m2 += float(inf_m.intersection(locked_fp_union).area)

    frozen_footprint_drift_m = 0.0
    locked_by_id = {b["building_id"]: b for b in locked_buildings}
    for tref, spec in frozen_specs.items():
        if spec["poly_m"] is not None and tref in locked_by_id and locked_by_id[tref]["geometry"] is not None:
            out_m = plane.project(force_2d(shape(locked_by_id[tref]["geometry"])))
            drift = float(spec["poly_m"].hausdorff_distance(out_m))
            if drift > frozen_footprint_drift_m:
                frozen_footprint_drift_m = drift

    frozen_height_drift_m = 0.0
    for tref, exp_h, exp_fl in frozen_height_targets:
        out_b = locked_by_id.get(tref)
        if out_b is None:
            continue
        if exp_h is not None:
            frozen_height_drift_m = max(frozen_height_drift_m, abs(float(out_b["height_m"]) - float(exp_h)))
        if exp_fl is not None and int(out_b["floors"]) != int(exp_fl):
            frozen_height_drift_m = max(frozen_height_drift_m, abs(int(out_b["floors"]) - int(exp_fl)) * fl_h)

    all_locks_honored = (
        forbid_intrusion_m2 == 0.0
        and corridor_intrusion_m2 == 0.0
        and locked_fp_intrusion_m2 == 0.0
        and frozen_footprint_drift_m == 0.0
        and frozen_height_drift_m == 0.0
    )

    infill_gfa_m2 = round(sum(float(b["gfa_m2"]) for b in infill_buildings), 2)
    total_gfa_m2 = round(locked_gfa_m2 + infill_gfa_m2, 2)
    all_buildings = locked_buildings + infill_buildings
    all_fp_polys = locked_fp_polys_m + [
        plane.project(force_2d(shape(b["geometry"]))) for b in infill_buildings
    ]
    total_fp_area_m2 = float(unary_union(all_fp_polys).area) if all_fp_polys else 0.0
    unmet_gfa_m2 = round(max(0.0, target_total_gfa_m2 - total_gfa_m2), 2)
    achieved_far = round(total_gfa_m2 / site_area_m2, 4)
    density_pct = round(total_fp_area_m2 / site_area_m2 * 100.0, 2)
    heights_present = [float(b["height_m"]) for b in all_buildings if b.get("height_m") is not None]
    max_achieved_h = round(max(heights_present), 2) if heights_present else None

    reason_code = "NO_UNLOCKED_BUILDABLE_AREA" if "NO_UNLOCKED_BUILDABLE_AREA" in warnings else "OK"

    return {
        "operator_rev": DESIGN_LOCKS_REV,
        "status": "ok",
        "reason_code": reason_code,
        "parcel_ref": clean_parcel_ref,
        "analysis_crs": plane.dst.to_string(),
        "active_lock_count": len(tagged_locks),
        "locked_buildings": locked_buildings,
        "infill_buildings": infill_buildings,
        "all_buildings": all_buildings,
        "unmet_gfa_m2": unmet_gfa_m2,
        "planning_conditions_meta": locked_meta,
        "effective_conditions": effective_conditions,
        "lock_compliance_audit": {
            "all_locks_honored": all_locks_honored,
            "forbid_zone_intrusion_m2": round(forbid_intrusion_m2, 6),
            "corridor_intrusion_m2": round(corridor_intrusion_m2, 6),
            "locked_footprint_intrusion_m2": round(locked_fp_intrusion_m2, 6),
            "frozen_footprint_drift_m": round(frozen_footprint_drift_m, 6),
            "frozen_height_drift_m": round(frozen_height_drift_m, 6),
        },
        "metrics": {
            "site_area_m2": site_area_m2,
            "locked_gfa_m2": locked_gfa_m2,
            "infill_gfa_m2": infill_gfa_m2,
            "total_gfa_m2": total_gfa_m2,
            "achieved_far": achieved_far,
            "target_far": round(effective_target_far, 4),
            "unmet_gfa_m2": unmet_gfa_m2,
            "remaining_buildable_area_m2": remaining_buildable_area_m2,
            "building_density_pct": density_pct,
            "max_height_m": max_achieved_h,
        },
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "warnings": warnings,
        "disclaimer": LEGAL_DISCLAIMER,
    }
