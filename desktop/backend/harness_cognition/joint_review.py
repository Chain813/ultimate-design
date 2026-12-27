"""L6-F 4-Discipline Planning Institute Joint Review Board (`多工种会审`),
Deterministic Chief-Planner Cross-Discipline Conflict Arbitrator, Verifier-5 Grounded
Executive Summary, and Read-Only-Safe `DisciplinaryReviewStore`.

Architectural invariants:
- Executes all 4 isolated specialist reviewers concurrently via `ThreadPoolExecutor(max_workers=4)`
  with strictly read-only access to `workspace.duckdb`, `project-materials.duckdb`, and
  `planning_conditions_ledger` (L6-A human-locked conditions are enforced via
  `resolve_effective_planning_conditions` and NEVER modified or relaxed).
- Lazy-imports `evaluate_spatial_morphology_critic` from sibling `pareto_critic.py` inside
  `urban_design_critic_reviewer` with a clean deterministic geometric fallback so this module
  operates independently without eager import coupling.
- Strict C3 missing-data honesty: never fabricates scores, denominators, FAI, green ratios,
  Pro Forma break-even FAR, or E2SFCA capacities — missing inputs stay `None` with explicit
  `status="insufficient_data"` and `missing_inputs`.
- Verifier-5 numeric grounding: `executive_summary` is rendered strictly from a placeholder-only
  template filled exclusively with authoritative numeric receipts present in `discipline_reports`
  (`fabricated_number_count == 0`, `contradiction_count == 0`).
- All mutable persistence (`disciplinary_review_boards`) lives strictly inside
  `<project_dir>/harness-proposals.duckdb` via `_DB_LOCK` and `_DB_CONFIG`. All read methods
  (`get_board`, `list_boards`, `get_latest_board`) guard on `path.exists()` and
  `_table_exists_ro` with `read_only=True`, guaranteeing 0-byte SHA-256 read immutability.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
import json
import math
from pathlib import Path
import re
import threading
import time
from typing import Any
from uuid import uuid4

import duckdb
import numpy as np
from shapely import make_valid
from shapely.geometry import LineString, MultiLineString, Point
from shapely.ops import unary_union

from desktop.backend.harness_district.renewal_proforma import (
    analyze_ownership_fragmentation,
    solve_renewal_proforma,
)
from desktop.backend.harness_engineering.spatial_fields import solve_wind_ventilation_corridor
from desktop.backend.harness_engineering.underground_space import solve_underground_space
from desktop.backend.harness_health.facility_capacity import solve_facility_supply_demand_e2sfca
from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _now_iso,
    _num,
    _opt_float,
    build_analysis_plane,
    extract_geometries,
)
from desktop.backend.harness_planning.conditions_ledger import (
    ContextBuildingOverrideStore,
    _safe_rollback,
    _table_exists_ro,
    expand_context_overrides_map,
    resolve_effective_planning_conditions,
)
from desktop.backend.harness_planning.sunlight_fire import solve_sunlight_and_fire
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

JOINT_REVIEW_REV = "l6f-joint-review.v1"

DISCIPLINE_IDS: tuple[str, ...] = (
    "statutory_zoning_reviewer",
    "urban_design_critic_reviewer",
    "transport_infra_reviewer",
    "renewal_governance_reviewer",
)

DISCIPLINE_METADATA: dict[str, dict[str, str]] = {
    "statutory_zoning_reviewer": {
        "label_zh": "法定规划与规范审查组",
        "label_en": "Statutory Zoning & Code Review",
    },
    "urban_design_critic_reviewer": {
        "label_zh": "城市设计与风貌形态组",
        "label_en": "Urban Design & Spatial Morphology Critic",
    },
    "transport_infra_reviewer": {
        "label_zh": "交通地下空间与市政物理场组",
        "label_en": "Transport, Underground Space & Spatial Fields",
    },
    "renewal_governance_reviewer": {
        "label_zh": "更新算账权属与公服配套组",
        "label_en": "Renewal Pro Forma, Ownership & E2SFCA Governance",
    },
}

ALLOWED_DISCIPLINE_STATUSES = frozenset({"ok", "warning", "blocked", "insufficient_data"})
ALLOWED_VERDICTS = frozenset({"approved_with_notes", "conditional_revision", "rejected_redline_conflict"})

CANONICAL_CONFLICT_CODES: tuple[str, ...] = (
    "CONFLICT_PLAZA_VS_UNDERGROUND_GREEN",
    "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN",
    "CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI",
    "CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT",
)
HIGH_SEVERITY_REDLINE_CONFLICTS = frozenset({
    "CONFLICT_PLAZA_VS_UNDERGROUND_GREEN",
    "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN",
    "CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI",
})

_POLY_KINDS = ("Polygon", "MultiPolygon")
_ROAD_KINDS = ("LineString", "MultiLineString", "Polygon", "MultiPolygon")

# Verifier-5 placeholder-lock regexes (matching harness_s6.narrative_v5)
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")
_RAW_NUMBER_RE = re.compile(
    r"(?:\d+(?:\.\d+)?|百分之|[%％]|"
    r"[零〇一二三四五六七八九十百千万亿两]+(?:米|层|户|分钟|倍|处|个|公顷|平方米|人|%|％)|"
    r"[零〇])"
)


def _dedup_list(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _normalize_analysis_crs(analysis_crs: Any) -> str | None:
    if analysis_crs is None:
        return None
    if not isinstance(analysis_crs, str):
        raise ValueError("analysis_crs 必须为字符串或空。")
    cleaned = analysis_crs.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return cleaned


def _opt_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, (float, Decimal)):
        fv = float(val)
        if math.isfinite(fv) and fv.is_integer():
            return int(fv)
    return None


def _parse_capacity_number(val: Any) -> int | float | None:
    """Strictly parse numeric capacity counts, rejecting bool and non-numeric strings."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    return _opt_float(val)


def _compute_green_deficit_pct(effective: float, target: float) -> float:
    raw_diff = max(0.0, target - effective)
    if raw_diff >= 0.01 or raw_diff == 0.0:
        return round(raw_diff, 2)
    return round(raw_diff, 4)


def _is_security_or_store_error(exc: Exception) -> bool:
    """Return True for fail-closed storage or path/link security errors that must re-raise."""
    if isinstance(exc, StoreError):
        return True
    if isinstance(exc, ValueError):
        msg = str(exc)
        if "Unexpected project link" in msg or "Unexpected project file" in msg:
            return True
    return False


def _build_discipline_error_report(did: str, exc: Exception, parcel_ref: str) -> dict[str, Any]:
    meta = DISCIPLINE_METADATA[did]
    err_name = type(exc).__name__
    return {
        "discipline_id": did,
        **meta,
        "status": "insufficient_data",
        "has_partial_insufficient_data": True,
        "receipts": {
            "error_type": err_name,
        },
        "findings": [
            {
                "code": "DISCIPLINE_EXECUTION_ERROR",
                "severity": "warning",
                "message": f"{meta['label_zh']}执行异常（{err_name}），该专业结果暂缺，需排查输入或重试。",
                "target_refs": [parcel_ref],
            }
        ],
        "missing_inputs": [f"{did}_execution_error"],
        "overlay_features": [],
        "worker_thread": threading.current_thread().name,
        "elapsed_ms": 0.0,
    }


def _ensure_valid(geom: Any) -> Any:
    if geom is None or geom.is_empty:
        return geom
    return make_valid(geom) if not geom.is_valid else geom


def _normalize_records(raw: Any, name: str) -> list[dict[str, Any]]:
    """Normalize GeoJSON FeatureCollection, single Feature/dict, or list of dicts into a list of dicts."""
    if raw is None:
        return []
    if isinstance(raw, dict):
        if raw.get("type") == "FeatureCollection":
            feats = raw.get("features")
            if not isinstance(feats, (list, tuple)):
                raise ValueError(f"{name} FeatureCollection.features 必须为列表。")
            out: list[dict[str, Any]] = []
            for idx, feat in enumerate(feats):
                if not isinstance(feat, dict):
                    raise ValueError(f"{name}[{idx}] 必须为对象字典。")
                out.append(feat)
            return out
        return [raw]
    if isinstance(raw, (list, tuple)):
        out = []
        for idx, item in enumerate(raw):
            if not isinstance(item, dict):
                raise ValueError(f"{name}[{idx}] 必须为对象字典。")
            out.append(item)
        return out
    raise ValueError(f"{name} 必须为对象列表或 GeoJSON 对象。")


def _extract_polygonal(geom: Any) -> Any | None:
    geom = _ensure_valid(geom)
    if geom is None or geom.is_empty:
        return None
    if geom.geom_type == "Polygon":
        return geom if float(geom.area) > 0.0 else None
    if geom.geom_type == "MultiPolygon":
        parts = [p for p in geom.geoms if not p.is_empty and float(p.area) > 0.0]
        if not parts:
            return None
        return _ensure_valid(unary_union(parts)) if len(parts) > 1 else parts[0]
    if geom.geom_type == "GeometryCollection":
        parts = [p for p in geom.geoms if p.geom_type in ("Polygon", "MultiPolygon") and float(p.area) > 0.0]
        if not parts:
            return None
        return _ensure_valid(unary_union(parts)) if len(parts) > 1 else parts[0]
    return None


def _read_prop(item: dict[str, Any], *keys: str) -> Any:
    props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
    for k in keys:
        if k in item and item[k] is not None:
            return item[k]
    for k in keys:
        if k in props and props[k] is not None:
            return props[k]
    return None


def _extract_building_items_with_metrics(
    *,
    parcel_geometry: dict[str, Any] | None,
    buildings_list: list[dict[str, Any]],
    abutting_roads_list: list[dict[str, Any]],
    crs: str,
    norm_crs: str | None,
) -> dict[str, Any]:
    """Project parcel, buildings, and roads onto a unified metric plane and compute real geometric metrics."""
    parcel_wgs = None
    if parcel_geometry is not None:
        raw_p = (
            parcel_geometry["geometry"]
            if isinstance(parcel_geometry, dict)
            and parcel_geometry.get("type") != "Feature"
            and "geometry" in parcel_geometry
            else parcel_geometry
        )
        p_geoms = extract_geometries(raw_p, allowed_kinds=_POLY_KINDS)
        if p_geoms:
            parcel_wgs = _extract_polygonal(unary_union(p_geoms))

    parsed_bldgs: list[dict[str, Any]] = []
    for idx, rec in enumerate(buildings_list):
        geom_raw = rec.get("geometry") if ("geometry" in rec and rec.get("type") != "Feature") else rec
        try:
            geoms = extract_geometries(geom_raw, allowed_kinds=_POLY_KINDS)
        except (_GEOM_ERRORS, ValueError):
            continue
        if not geoms:
            continue
        wgs_g = _extract_polygonal(unary_union(geoms) if len(geoms) > 1 else geoms[0])
        if wgs_g is None:
            continue
        bid = str(_read_prop(rec, "building_id", "id") or f"bldg_{idx + 1}").strip()[:96]
        role = str(_read_prop(rec, "role") or "proposed").strip().lower()
        height_m = _opt_float(_read_prop(rec, "height_m", "height", "building_height_m"))
        floors = _opt_float(_read_prop(rec, "floors", "levels", "stories"))
        if height_m is None or height_m <= 0.0:
            if floors is not None and floors > 0.0:
                height_m = round(floors * 3.0, 3)
        eff_floors = (
            int(round(floors))
            if (floors is not None and floors > 0.0)
            else (max(1, int(round(height_m / 3.0))) if (height_m is not None and height_m > 0.0) else None)
        )
        explicit_gfa = _opt_float(_read_prop(rec, "gfa_m2", "gross_floor_area_m2"))
        parsed_bldgs.append({
            "building_id": bid,
            "role": role,
            "height_m": round(float(height_m), 3) if (height_m is not None and height_m > 0.0) else None,
            "floors": eff_floors,
            "explicit_gfa_m2": explicit_gfa,
            "wgs_geom": wgs_g,
        })

    parsed_roads: list[dict[str, Any]] = []
    for idx, rec in enumerate(abutting_roads_list):
        geom_raw = rec.get("geometry") if ("geometry" in rec and rec.get("type") != "Feature") else rec
        try:
            geoms = extract_geometries(geom_raw, allowed_kinds=_ROAD_KINDS)
        except (_GEOM_ERRORS, ValueError):
            continue
        if not geoms:
            continue
        rg = unary_union(geoms) if len(geoms) > 1 else geoms[0]
        width_m = _opt_float(_read_prop(rec, "width_m", "road_width_m", "row_width_m"))
        parsed_roads.append({
            "road_id": str(_read_prop(rec, "road_id", "id") or f"road_{idx + 1}").strip()[:96],
            "width_m": width_m if (width_m is not None and width_m > 0.0) else None,
            "wgs_geom": rg,
        })

    geom_pool: list[Any] = []
    if parcel_wgs is not None:
        geom_pool.append(parcel_wgs)
    geom_pool.extend(b["wgs_geom"] for b in parsed_bldgs)
    geom_pool.extend(r["wgs_geom"] for r in parsed_roads)

    if not geom_pool:
        return {
            "analysis_crs": None,
            "parcel_proj": None,
            "parcel_area_m2": None,
            "proposed_buildings": [],
            "roads_proj": [],
            "total_footprint_m2": None,
            "total_gfa_m2": None,
            "proposed_far": None,
            "proposed_density_pct": None,
            "max_building_height_m": None,
            "min_parcel_setback_m": None,
            "unbuilt_open_space_ratio_pct": None,
        }

    plane = build_analysis_plane(geom_pool, crs=crs, analysis_crs=norm_crs)
    parcel_proj = _extract_polygonal(plane.project(parcel_wgs)) if parcel_wgs is not None else None
    parcel_area_m2 = round(float(parcel_proj.area), 2) if parcel_proj is not None else None

    proposed_proj: list[dict[str, Any]] = []
    for b in parsed_bldgs:
        pg = _extract_polygonal(plane.project(b["wgs_geom"]))
        if pg is None:
            continue
        fp_area = float(pg.area)
        if b["explicit_gfa_m2"] is not None and b["explicit_gfa_m2"] >= 0.0:
            gfa_m2: float | None = float(b["explicit_gfa_m2"])
        elif b["floors"] is not None:
            gfa_m2 = fp_area * float(b["floors"])
        else:
            gfa_m2 = None
        entry = {
            **b,
            "proj_geom": pg,
            "footprint_area_m2": round(fp_area, 2),
            "gfa_m2": round(gfa_m2, 2) if gfa_m2 is not None else None,
        }
        if b["role"] != "context":
            proposed_proj.append(entry)

    roads_proj: list[dict[str, Any]] = []
    for r in parsed_roads:
        try:
            rp = plane.project(r["wgs_geom"])
        except _GEOM_ERRORS:
            continue
        roads_proj.append({**r, "proj_geom": rp})

    if not proposed_proj:
        return {
            "analysis_crs": plane.dst.to_string(),
            "parcel_proj": parcel_proj,
            "parcel_area_m2": parcel_area_m2,
            "proposed_buildings": [],
            "roads_proj": roads_proj,
            "total_footprint_m2": None,
            "total_gfa_m2": None,
            "proposed_far": None,
            "proposed_density_pct": None,
            "max_building_height_m": None,
            "min_parcel_setback_m": None,
            "unbuilt_open_space_ratio_pct": None,
        }

    prop_union = _extract_polygonal(unary_union([b["proj_geom"] for b in proposed_proj]))
    total_fp = round(float(prop_union.area), 2) if prop_union is not None else 0.0
    heights = [b["height_m"] for b in proposed_proj if b["height_m"] is not None]
    max_h = round(max(heights), 2) if heights else None
    gfas = [b["gfa_m2"] for b in proposed_proj if b["gfa_m2"] is not None]
    total_gfa = round(sum(gfas), 2) if len(gfas) == len(proposed_proj) else None

    proposed_far: float | None = None
    proposed_density_pct: float | None = None
    min_setback_m: float | None = None
    open_space_pct: float | None = None
    if parcel_proj is not None and parcel_area_m2 is not None and parcel_area_m2 > 0.0:
        if total_gfa is not None:
            proposed_far = round(total_gfa / parcel_area_m2, 4)
        in_parcel = _extract_polygonal(parcel_proj.intersection(prop_union)) if prop_union is not None else None
        in_parcel_fp = float(in_parcel.area) if in_parcel is not None else 0.0
        proposed_density_pct = round((in_parcel_fp / parcel_area_m2) * 100.0, 2)
        open_space_pct = round(max(0.0, (parcel_area_m2 - in_parcel_fp) / parcel_area_m2) * 100.0, 2)
        setbacks = [
            float(b["proj_geom"].distance(parcel_proj.boundary)) if parcel_proj.covers(b["proj_geom"]) else 0.0
            for b in proposed_proj
        ]
        min_setback_m = round(min(setbacks), 2) if setbacks else None

    return {
        "analysis_crs": plane.dst.to_string(),
        "parcel_proj": parcel_proj,
        "parcel_area_m2": parcel_area_m2,
        "proposed_buildings": proposed_proj,
        "roads_proj": roads_proj,
        "total_footprint_m2": total_fp,
        "total_gfa_m2": total_gfa,
        "proposed_far": proposed_far,
        "proposed_density_pct": proposed_density_pct,
        "max_building_height_m": max_h,
        "min_parcel_setback_m": min_setback_m,
        "unbuilt_open_space_ratio_pct": open_space_pct,
    }


def _iter_line_parts(geom: Any) -> list[LineString]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom] if float(geom.length) > 0.5 else []
    if isinstance(geom, MultiLineString):
        return [g for g in geom.geoms if isinstance(g, LineString) and float(g.length) > 0.5]
    if hasattr(geom, "geoms"):
        out: list[LineString] = []
        for sub in geom.geoms:
            out.extend(_iter_line_parts(sub))
        return out
    return []


def _principal_bearing_deg(poly: Any) -> tuple[float, float]:
    """Return `(bearing_deg_0_180, major_span_m)` of a polygon's minimum rotated rectangle."""
    mrr = poly.minimum_rotated_rectangle
    if mrr is None or mrr.is_empty or mrr.geom_type != "Polygon":
        minx, miny, maxx, maxy = poly.bounds
        return 0.0, max(maxx - minx, maxy - miny)
    coords = list(mrr.exterior.coords)
    if len(coords) < 4:
        return 0.0, 0.0
    best_len = -1.0
    best_ang = 0.0
    for i in range(min(4, len(coords) - 1)):
        dx = float(coords[i + 1][0]) - float(coords[i][0])
        dy = float(coords[i + 1][1]) - float(coords[i][1])
        seg_len = math.hypot(dx, dy)
        if seg_len > best_len:
            best_len = seg_len
            best_ang = math.degrees(math.atan2(dy, dx)) % 180.0
    return round(best_ang, 2), round(best_len, 2)


def _fallback_morphology_evaluation(
    *,
    geom_metrics: dict[str, Any],
    btz_setback_m: float = 6.0,
) -> dict[str, Any]:
    """Deterministic geometric Spatial Morphology Critic fallback when `pareto_critic.py` is absent."""
    proposed = geom_metrics["proposed_buildings"]
    parcel_proj = geom_metrics["parcel_proj"]
    roads_proj = geom_metrics["roads_proj"]

    if not proposed:
        return {
            "status": "insufficient_data",
            "morphology_score_0_100": None,
            "subscores": {},
            "findings": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
        }

    findings: list[dict[str, Any]] = []
    bldg_ids = [b["building_id"] for b in proposed]
    heights = [float(b["height_m"]) for b in proposed if b["height_m"] is not None]
    bearings: list[float] = []
    major_spans: list[float] = []
    for b in proposed:
        ang, span = _principal_bearing_deg(b["proj_geom"])
        bearings.append(ang)
        major_spans.append(span)

    # 1. Anti-Barracks Diversity (`barracks_monotony_score`)
    height_cv = (
        float(np.std(heights) / np.mean(heights))
        if len(heights) >= 2 and float(np.mean(heights)) > 1e-6
        else None
    )
    bins: dict[int, int] = {}
    for ang in bearings:
        b_key = int(round(ang / 15.0)) % 12
        bins[b_key] = bins.get(b_key, 0) + 1
    total_b = len(bearings)
    orient_entropy = 0.0
    if total_b > 0:
        for cnt in bins.values():
            p = cnt / float(total_b)
            orient_entropy -= p * math.log(p)
    norm_orient_entropy = orient_entropy / math.log(12.0) if total_b > 1 else 0.0

    if total_b >= 4 and (height_cv is not None and height_cv < 0.05) and norm_orient_entropy < 0.15:
        barracks_score = 42.0
        findings.append({
            "code": "BARRACKS_MONOTONY_WARNING",
            "severity": "warning",
            "message": "建筑群呈等高平行行列式兵营布局，天际线与朝向多样性偏低，建议引入高低错落与点板结合。",
            "target_refs": bldg_ids,
        })
    elif total_b == 1:
        barracks_score = 80.0
    else:
        cv_term = min(1.0, (height_cv or 0.0) / 0.25)
        barracks_score = round(65.0 + 20.0 * cv_term + 15.0 * min(1.0, norm_orient_entropy * 2.0), 2)

    # 2. Street-Corner Framing & Active Enclosure (`corner_enclosure_score`)
    btz_ratio: float | None = None
    road_lines: list[LineString] = []
    for r in roads_proj:
        road_lines.extend(_iter_line_parts(r["proj_geom"]))
    if road_lines:
        btz_band = max(3.0, float(btz_setback_m) + 9.0)
        tot_len = sum(float(ln.length) for ln in road_lines)
        occ_len = 0.0
        b_union = unary_union([b["proj_geom"] for b in proposed])
        for ln in road_lines:
            buf = ln.buffer(btz_band)
            if b_union.intersects(buf):
                inter = b_union.intersection(buf)
                coords = []
                if hasattr(inter, "exterior"):
                    coords = list(inter.exterior.coords)
                elif hasattr(inter, "geoms"):
                    for g in inter.geoms:
                        if hasattr(g, "exterior"):
                            coords.extend(list(g.exterior.coords))
                if len(coords) >= 2:
                    projs = [float(ln.project(Point(x, y))) for x, y in coords]
                    occ_len += max(0.0, min(float(ln.length), max(projs) - min(projs)))
        btz_ratio = round(min(1.0, occ_len / max(1e-6, tot_len)), 4)
        corner_score = round(60.0 + 35.0 * btz_ratio, 2)
    elif parcel_proj is not None and geom_metrics["proposed_density_pct"] is not None:
        dens = float(geom_metrics["proposed_density_pct"])
        corner_score = 82.0 if 10.0 <= dens <= 35.0 else 72.0
    else:
        corner_score = 75.0

    # 3. Human-Scale Stepback & Street Canyon (`stepback_rhythm_score`)
    stepback_score = 85.0
    max_span = max(major_spans) if major_spans else 0.0
    if max_span > 75.0:
        stepback_score -= 15.0
        findings.append({
            "code": "LONG_UNBROKEN_FACADE_WARNING",
            "severity": "warning",
            "message": f"连续建筑界面长度达 {max_span:.1f}m，建议增加立面分段与通透开口。",
            "target_refs": [b["building_id"] for b, sp in zip(proposed, major_spans) if sp > 75.0],
        })
    road_widths = [float(r["width_m"]) for r in roads_proj if r["width_m"] is not None]
    if road_widths and heights:
        hw_ratio = max(heights) / min(road_widths)
        if hw_ratio > 2.0 + 1e-6:
            stepback_score = max(40.0, stepback_score - 20.0)
            findings.append({
                "code": "STREET_CANYON_OPPRESSIVE_WARNING",
                "severity": "warning",
                "message": f"街道高宽比 H/W 达 {hw_ratio:.2f}，临街压迫感较强，建议裙房以上退台处理。",
                "target_refs": bldg_ids,
            })

    # 4. Courtyard Lightwell Quality (`courtyard_aspect_score`)
    courtyard_score = 88.0
    min_aspect: float | None = None
    dark_refs: list[str] = []
    if len(proposed) >= 2:
        for i in range(len(proposed)):
            for j in range(i + 1, len(proposed)):
                bi, bj = proposed[i], proposed[j]
                dist_m = float(bi["proj_geom"].distance(bj["proj_geom"]))
                hi, hj = bi["height_m"], bj["height_m"]
                if 0.5 < dist_m < 60.0 and hi is not None and hj is not None:
                    mean_h = 0.5 * (hi + hj)
                    if mean_h > 0.0:
                        asp = dist_m / mean_h
                        if min_aspect is None or asp < min_aspect:
                            min_aspect = asp
                        if asp < 0.50 - 1e-6:
                            dark_refs.extend([bi["building_id"], bj["building_id"]])
    if dark_refs:
        courtyard_score = 45.0
        findings.append({
            "code": "DARK_LIGHTWELL_RISK",
            "severity": "warning",
            "message": "相邻建筑间距与均高比低于 0.50，存在深暗采光井风险，建议拉大院落尺度或降低裙房高度。",
            "target_refs": _dedup_list(dark_refs),
        })

    total_score = round(
        0.30 * barracks_score + 0.25 * corner_score + 0.25 * stepback_score + 0.20 * courtyard_score,
        2,
    )
    status = "warning" if (findings or total_score < 60.0) else "ok"
    return {
        "status": status,
        "morphology_score_0_100": total_score,
        "subscores": {
            "barracks_monotony_score": round(barracks_score, 2),
            "corner_enclosure_score": round(corner_score, 2),
            "stepback_rhythm_score": round(stepback_score, 2),
            "courtyard_aspect_score": round(courtyard_score, 2),
        },
        "btz_frontage_ratio": btz_ratio,
        "findings": findings,
        "overlay_geojson": {"type": "FeatureCollection", "features": []},
    }


# ---------------------------------------------------------------------------
# 4 Isolated Parallel Specialist Reviewers (Strictly Read-Only)
# ---------------------------------------------------------------------------
def _run_statutory_zoning_reviewer(
    *,
    parcel_ref: str,
    parcel_geometry: dict[str, Any] | None,
    buildings_list: list[dict[str, Any]],
    context_buildings_list: list[dict[str, Any]],
    effective_cond: dict[str, Any],
    lock_meta: dict[str, Any],
    geom_metrics: dict[str, Any],
    precomputed: dict[str, Any] | None,
    project_dir: Path | str | None,
    project_id: str | None,
    norm_crs: str | None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    pre = precomputed if isinstance(precomputed, dict) else {}
    findings: list[dict[str, Any]] = []
    missing_inputs: list[str] = []
    overlay_features: list[dict[str, Any]] = []

    locked_max_far = _opt_float(effective_cond.get("max_far"))
    if locked_max_far is None:
        locked_max_far = _opt_float(pre.get("locked_max_far"))
    locked_min_far = _opt_float(effective_cond.get("min_far"))
    locked_max_height_m = _opt_float(effective_cond.get("max_height_m"))
    if locked_max_height_m is None:
        locked_max_height_m = _opt_float(pre.get("locked_max_height_m"))
    locked_max_density_pct = _opt_float(effective_cond.get("max_density_pct"))
    locked_min_green_ratio_pct = _opt_float(effective_cond.get("min_green_ratio_pct"))
    if locked_min_green_ratio_pct is None:
        locked_min_green_ratio_pct = _opt_float(pre.get("locked_min_green_ratio_pct"))
    locked_min_setback_m = _opt_float(effective_cond.get("min_setback_m"))

    proposed_far = geom_metrics["proposed_far"]
    if proposed_far is None:
        proposed_far = _opt_float(pre.get("proposed_far"))
    proposed_density_pct = geom_metrics["proposed_density_pct"]
    if proposed_density_pct is None:
        proposed_density_pct = _opt_float(pre.get("proposed_density_pct"))
    max_building_height_m = geom_metrics["max_building_height_m"]
    if max_building_height_m is None:
        max_building_height_m = _opt_float(pre.get("max_building_height_m"))
    min_parcel_setback_m = geom_metrics["min_parcel_setback_m"]
    if min_parcel_setback_m is None:
        min_parcel_setback_m = _opt_float(pre.get("min_parcel_setback_m"))

    evaluated_any = False

    # 1. Check statutory planning condition caps (FAR, Height, Density, Setback)
    if proposed_far is not None and locked_max_far is not None:
        evaluated_any = True
        if proposed_far > locked_max_far + 1e-6:
            findings.append({
                "code": "FAR_EXCEEDS_LOCKED_CAP",
                "severity": "blocked",
                "message": f"方案容积率 {proposed_far:.2f} 超出法定/锁定上限 {locked_max_far:.2f}。",
                "target_refs": [parcel_ref],
            })
    if proposed_far is not None and locked_min_far is not None:
        evaluated_any = True
        if proposed_far < locked_min_far - 1e-6:
            findings.append({
                "code": "FAR_BELOW_MIN_CAP",
                "severity": "warning",
                "message": f"方案容积率 {proposed_far:.2f} 低于控制下限 {locked_min_far:.2f}。",
                "target_refs": [parcel_ref],
            })
    if max_building_height_m is not None and locked_max_height_m is not None:
        evaluated_any = True
        if max_building_height_m > locked_max_height_m + 1e-6:
            findings.append({
                "code": "HEIGHT_EXCEEDS_LOCKED_CAP",
                "severity": "blocked",
                "message": f"建筑最大高度 {max_building_height_m:.2f}m 超出限高 {locked_max_height_m:.2f}m。",
                "target_refs": [parcel_ref],
            })
    if proposed_density_pct is not None and locked_max_density_pct is not None:
        evaluated_any = True
        if proposed_density_pct > locked_max_density_pct + 1e-6:
            findings.append({
                "code": "DENSITY_EXCEEDS_LOCKED_CAP",
                "severity": "blocked",
                "message": f"建筑密度 {proposed_density_pct:.2f}% 超出上限 {locked_max_density_pct:.2f}%。",
                "target_refs": [parcel_ref],
            })
    if min_parcel_setback_m is not None and locked_min_setback_m is not None:
        evaluated_any = True
        if min_parcel_setback_m < locked_min_setback_m - 1e-6:
            findings.append({
                "code": "SETBACK_BELOW_LOCKED_MIN",
                "severity": "blocked",
                "message": f"最小退界距离 {min_parcel_setback_m:.2f}m 小于控制要求 {locked_min_setback_m:.2f}m。",
                "target_refs": [parcel_ref],
            })

    # 2. L6-A Sunlight & Fire Safety Audit (live or precomputed)
    onsite_sunlight_blocked_count: int | None = None
    offsite_sunlight_worsened_count: int | None = None
    offsite_sunlight_status: str | None = None
    fire_violation_count: int | None = None
    fire_lane_status: str | None = None
    fire_rescue_pad_status: str | None = None
    sunlight_fire_status: str | None = None
    sunlight_partial_insuff = False

    if isinstance(pre.get("sunlight_fire"), dict):
        sf_res = pre["sunlight_fire"]
        evaluated_any = True
    elif any(isinstance(pre.get(k), dict) for k in ("sunlight", "offsite_sunlight", "fire_separation")):
        sf_res = pre
        evaluated_any = True
    elif any(
        k in pre
        for k in (
            "offsite_sunlight_worsened_count",
            "fire_violation_count",
            "onsite_sunlight_blocked_count",
            "sunlight_fire_status",
        )
    ):
        sf_res = None
        evaluated_any = True
        onsite_sunlight_blocked_count = _opt_int(pre.get("onsite_sunlight_blocked_count"))
        offsite_sunlight_worsened_count = _opt_int(pre.get("offsite_sunlight_worsened_count"))
        offsite_sunlight_status = pre.get("offsite_sunlight_status")
        fire_violation_count = _opt_int(pre.get("fire_violation_count"))
        fire_lane_status = pre.get("fire_lane_status")
        fire_rescue_pad_status = pre.get("fire_rescue_pad_status")
        sunlight_fire_status = pre.get("sunlight_fire_status")
    elif buildings_list:
        ctx_overrides: dict[str, dict[str, Any]] | None = None
        if isinstance(project_dir, (str, Path)) and project_id:
            pdir = Path(project_dir)
            if pdir.is_dir():
                try:
                    raw_ov = ContextBuildingOverrideStore(pdir, str(project_id)).get_overrides_map()
                    ctx_overrides = expand_context_overrides_map(raw_ov) if raw_ov else None
                except StoreError:
                    ctx_overrides = None
        sf_res = solve_sunlight_and_fire(
            buildings_list,
            context_buildings=context_buildings_list or None,
            parcel_boundary=parcel_geometry,
            analysis_crs=norm_crs,
            is_old_city_renewal=bool(effective_cond.get("is_old_city_renewal") or False),
            context_sensitivity_overrides=ctx_overrides,
        )
        evaluated_any = True
    else:
        sf_res = None

    if isinstance(sf_res, dict):
        sunlight_fire_status = sf_res.get("status")
        sun_blk = sf_res.get("sunlight") or {}
        off_blk = sf_res.get("offsite_sunlight") or {}
        fire_sep = sf_res.get("fire_separation") or {}
        fire_ln = sf_res.get("fire_lane") or {}
        fire_pad = sf_res.get("fire_rescue_pad") or {}

        onsite_sunlight_blocked_count = _opt_int(sun_blk.get("blocked_count"))
        offsite_sunlight_worsened_count = _opt_int(off_blk.get("blocked_count"))
        offsite_sunlight_status = off_blk.get("status")
        fire_violation_count = _opt_int(fire_sep.get("violation_count"))
        fire_lane_status = fire_ln.get("status")
        fire_rescue_pad_status = fire_pad.get("status")
        if isinstance(sf_res.get("overlay_geojson"), dict):
            overlay_features.extend(sf_res["overlay_geojson"].get("features") or [])

    if onsite_sunlight_blocked_count is not None and onsite_sunlight_blocked_count > 0:
        findings.append({
            "code": "ONSITE_SUNLIGHT_BLOCKED",
            "severity": "blocked",
            "message": f"基地内有 {onsite_sunlight_blocked_count} 栋住宅建筑不满足标准日照时数要求。",
            "target_refs": [parcel_ref],
        })
    if (offsite_sunlight_worsened_count is not None and offsite_sunlight_worsened_count > 0) or (
        offsite_sunlight_status == "blocked"
    ):
        findings.append({
            "code": "OFFSITE_SUNLIGHT_WORSENED",
            "severity": "blocked",
            "message": f"基地外周边敏感建筑日照恶化/新不达标 {offsite_sunlight_worsened_count or 1} 栋，违反非恶化红线。",
            "target_refs": [parcel_ref],
        })
    elif offsite_sunlight_status == "insufficient_data":
        sunlight_partial_insuff = True
        missing_inputs.append("verified_context_building_sensitivity")
        findings.append({
            "code": "UNVERIFIED_OFFSITE_CONTEXT",
            "severity": "warning",
            "message": "受阴影影响的周边建筑用途尚未人工核验，请确认建筑敏感度分类。",
            "target_refs": [parcel_ref],
        })
    if fire_violation_count is not None and fire_violation_count > 0:
        findings.append({
            "code": "FIRE_SEPARATION_VIOLATION",
            "severity": "blocked",
            "message": f"存在 {fire_violation_count} 处建筑防火间距不足（违反 GB 50016）。",
            "target_refs": [parcel_ref],
        })
    if fire_lane_status == "blocked":
        findings.append({
            "code": "FIRE_LANE_VIOLATION",
            "severity": "blocked",
            "message": "消防车道净宽或回车场地不满足 GB 50016 要求。",
            "target_refs": [parcel_ref],
        })
    if fire_rescue_pad_status == "blocked":
        findings.append({
            "code": "FIRE_RESCUE_PAD_VIOLATION",
            "severity": "blocked",
            "message": "高层建筑消防车登高操作场地不满足 GB 50016 §7.2 要求。",
            "target_refs": [parcel_ref],
        })

    if not evaluated_any:
        missing_inputs.extend(["buildings", "parcel_geometry"])
        status = "insufficient_data"
    elif any(f["severity"] == "blocked" for f in findings) or sunlight_fire_status == "blocked":
        status = "blocked"
    elif any(f["severity"] == "warning" for f in findings):
        status = "warning"
    elif sunlight_fire_status == "insufficient_data" and proposed_far is None and max_building_height_m is None:
        status = "insufficient_data"
        if not missing_inputs:
            missing_inputs.append("buildings")
    else:
        status = "ok"

    return {
        "discipline_id": "statutory_zoning_reviewer",
        **DISCIPLINE_METADATA["statutory_zoning_reviewer"],
        "status": status,
        "has_partial_insufficient_data": sunlight_partial_insuff,
        "receipts": {
            "locked_active": bool(lock_meta.get("locked_active")),
            "locked_revision": lock_meta.get("locked_revision"),
            "clamped_fields": list(lock_meta.get("clamped_fields") or []),
            "locked_max_far": locked_max_far,
            "locked_min_far": locked_min_far,
            "locked_max_height_m": locked_max_height_m,
            "locked_max_density_pct": locked_max_density_pct,
            "locked_min_green_ratio_pct": locked_min_green_ratio_pct,
            "locked_min_setback_m": locked_min_setback_m,
            "parcel_area_m2": geom_metrics["parcel_area_m2"],
            "total_gfa_m2": geom_metrics["total_gfa_m2"],
            "proposed_far": proposed_far,
            "proposed_density_pct": proposed_density_pct,
            "max_building_height_m": max_building_height_m,
            "min_parcel_setback_m": min_parcel_setback_m,
            "onsite_sunlight_blocked_count": onsite_sunlight_blocked_count,
            "offsite_sunlight_worsened_count": offsite_sunlight_worsened_count,
            "offsite_sunlight_status": offsite_sunlight_status,
            "fire_violation_count": fire_violation_count,
            "fire_lane_status": fire_lane_status,
            "fire_rescue_pad_status": fire_rescue_pad_status,
            "sunlight_fire_status": sunlight_fire_status,
        },
        "findings": findings,
        "missing_inputs": _dedup_list(missing_inputs),
        "overlay_features": overlay_features,
        "worker_thread": threading.current_thread().name,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _run_urban_design_critic_reviewer(
    *,
    parcel_ref: str,
    parcel_geometry: dict[str, Any] | None,
    buildings_list: list[dict[str, Any]],
    abutting_roads_list: list[dict[str, Any]],
    effective_cond: dict[str, Any],
    lock_meta: dict[str, Any],
    geom_metrics: dict[str, Any],
    precomputed: dict[str, Any] | None,
    crs: str,
    norm_crs: str | None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    pre = precomputed if isinstance(precomputed, dict) else {}
    target_min_green = _opt_float(pre.get("target_min_green_ratio_pct"))
    if target_min_green is None:
        target_min_green = _opt_float(pre.get("open_space_target_pct"))
    eff_locked_green = _opt_float(effective_cond.get("min_green_ratio_pct"))
    if target_min_green is None:
        target_min_green = eff_locked_green
    elif lock_meta.get("locked_active") and eff_locked_green is not None:
        target_min_green = max(target_min_green, eff_locked_green)

    btz_setback_m = _opt_float(effective_cond.get("min_setback_m")) or 6.0
    findings: list[dict[str, Any]] = []
    missing_inputs: list[str] = []
    overlay_features: list[dict[str, Any]] = []
    subscores: dict[str, Any] = {}
    morphology_score: float | None = None
    critic_source: str | None = None
    critic_status: str | None = None

    if pre and ("morphology_score_0_100" in pre or "findings" in pre or "status" in pre):
        critic_source = "precomputed_receipt"
        morphology_score = _opt_float(pre.get("morphology_score_0_100"))
        subscores = dict(pre.get("subscores") or {}) if isinstance(pre.get("subscores"), dict) else {}
        raw_findings = pre.get("findings") or []
        if isinstance(raw_findings, list):
            for f in raw_findings:
                if isinstance(f, dict):
                    findings.append({
                        "code": str(f.get("code") or "MORPHOLOGY_FINDING"),
                        "severity": str(f.get("severity") or "warning").lower(),
                        "message": str(f.get("message") or ""),
                        "target_refs": list(f.get("target_refs") or []),
                    })
        critic_status = str(pre.get("status") or "").lower() or None
        if isinstance(pre.get("overlay_geojson"), dict):
            overlay_features.extend(pre["overlay_geojson"].get("features") or [])
    else:
        proposed_only = [
            b
            for b in buildings_list
            if str(_read_prop(b, "role") or "proposed").strip().lower() != "context"
        ]
        if proposed_only:
            critic_fn = None
            try:
                from desktop.backend.harness_cognition.pareto_critic import (
                    evaluate_spatial_morphology_critic,
                )

                critic_fn = evaluate_spatial_morphology_critic
            except ImportError:
                critic_fn = None

            if critic_fn is not None:
                critic_res = critic_fn(
                    buildings=proposed_only,
                    parcel_boundary=parcel_geometry,
                    abutting_roads=abutting_roads_list or None,
                    btz_setback_m=btz_setback_m,
                    crs=crs,
                    analysis_crs=norm_crs if norm_crs is not None else "auto",
                )
                critic_source = "pareto_critic"
            else:
                critic_res = _fallback_morphology_evaluation(
                    geom_metrics=geom_metrics,
                    btz_setback_m=btz_setback_m,
                )
                critic_source = "joint_review_geometric_fallback"

            morphology_score = _opt_float(critic_res.get("morphology_score_0_100"))
            subscores = dict(critic_res.get("subscores") or {}) if isinstance(critic_res.get("subscores"), dict) else {}
            critic_status = str(critic_res.get("status") or "").lower() or None
            for f in critic_res.get("findings") or []:
                if isinstance(f, dict):
                    findings.append({
                        "code": str(f.get("code") or "MORPHOLOGY_FINDING"),
                        "severity": str(f.get("severity") or "warning").lower(),
                        "message": str(f.get("message") or ""),
                        "target_refs": list(f.get("target_refs") or []),
                    })
            if isinstance(critic_res.get("overlay_geojson"), dict):
                overlay_features.extend(critic_res["overlay_geojson"].get("features") or [])
        else:
            missing_inputs.append("proposed_buildings" if buildings_list else "buildings")

    if critic_source is None or critic_status == "insufficient_data":
        status = "insufficient_data"
    elif any(f["severity"] in ("blocked", "error") for f in findings) or critic_status == "blocked":
        status = "blocked"
    elif (
        any(f["severity"] in ("warning", "high") for f in findings)
        or critic_status == "warning"
        or (morphology_score is not None and morphology_score < 60.0)
    ):
        status = "warning"
    else:
        status = "ok"

    return {
        "discipline_id": "urban_design_critic_reviewer",
        **DISCIPLINE_METADATA["urban_design_critic_reviewer"],
        "status": status,
        "has_partial_insufficient_data": False,
        "receipts": {
            "critic_source": critic_source,
            "morphology_score_0_100": round(morphology_score, 2) if morphology_score is not None else None,
            "subscores": subscores,
            "target_min_green_ratio_pct": target_min_green,
            "unbuilt_open_space_ratio_pct": geom_metrics["unbuilt_open_space_ratio_pct"],
            "parcel_ref": parcel_ref,
        },
        "findings": findings,
        "missing_inputs": _dedup_list(missing_inputs),
        "overlay_features": overlay_features,
        "worker_thread": threading.current_thread().name,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _run_transport_infra_reviewer(
    *,
    parcel_ref: str,
    parcel_geometry: dict[str, Any] | None,
    buildings_list: list[dict[str, Any]],
    context_buildings_list: list[dict[str, Any]],
    effective_cond: dict[str, Any],
    lock_meta: dict[str, Any],
    geom_metrics: dict[str, Any],
    underground_params: dict[str, Any] | None,
    wind_params: dict[str, Any] | None,
    precomputed: dict[str, Any] | None,
    project_dir: Path | str | None,
    project_id: str | None,
    crs: str,
    norm_crs: str | None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    pre = precomputed if isinstance(precomputed, dict) else {}
    findings: list[dict[str, Any]] = []
    missing_inputs: list[str] = []
    overlay_features: list[dict[str, Any]] = []
    sub_statuses: list[str] = []
    has_partial_insuff = False

    # Underground receipts
    underground_status: str | None = None
    green_audit_status: str | None = None
    effective_green_ratio_pct: float | None = None
    target_min_green_ratio_pct: float | None = None
    green_ratio_deficit_pct: float | None = None
    soil_cover_depth_m: float | None = None
    basement_shrink_m2_needed: float | None = None
    min_soil_depth_m_needed: float | None = None
    parking_status: str | None = None
    required_basement_levels: int | None = None
    max_basement_levels: int | None = None

    # Wind receipts
    wind_status: str | None = None
    mean_fai: float | None = None
    max_fai: float | None = None
    stagnation_cell_count: int | None = None
    ventilation_tier: str | None = None
    wind_blocking_building_ids: list[str] = []

    # 1. Live L6-C Underground Space Audit
    if underground_params is not None:
        if not isinstance(underground_params, dict):
            raise ValueError("underground_params 必须为字典对象。")
        ug_parcel = underground_params.get("parcel_boundary") or parcel_geometry
        if ug_parcel is None:
            underground_status = "insufficient_data"
            sub_statuses.append("insufficient_data")
            has_partial_insuff = True
            missing_inputs.append("parcel_geometry")
        else:
            ug_bldgs = underground_params.get("building_footprints")
            if ug_bldgs is None and buildings_list:
                ug_bldgs = [
                    b.get("geometry", b)
                    for b in buildings_list
                    if str(_read_prop(b, "role") or "proposed").lower() != "context"
                ]
            ug_min_green = underground_params.get("min_green_ratio_pct")
            eff_min_green = _opt_float(effective_cond.get("min_green_ratio_pct"))
            if ug_min_green is None:
                ug_min_green = eff_min_green
            elif lock_meta.get("locked_active") and eff_min_green is not None and _num(ug_min_green):
                ug_min_green = max(float(ug_min_green), eff_min_green)

            ug_total_gfa = underground_params.get("total_gfa_m2")
            if ug_total_gfa is None and geom_metrics["total_gfa_m2"] is not None:
                ug_total_gfa = geom_metrics["total_gfa_m2"]

            ug_parking_rate = underground_params.get("parking_per_100m2")
            if ug_parking_rate is None and underground_params.get("required_parking_spaces") is None:
                ug_parking_rate = effective_cond.get("parking_per_100m2")

            ug_kwargs: dict[str, Any] = {
                "building_footprints": ug_bldgs,
                "total_gfa_m2": ug_total_gfa,
                "required_parking_spaces": underground_params.get("required_parking_spaces"),
                "parking_per_100m2": ug_parking_rate,
                "basement_footprint": underground_params.get("basement_footprint"),
                "protected_heritage_locks": underground_params.get("protected_heritage_locks"),
                "water_blueline": underground_params.get("water_blueline"),
                "soil_cover_credit_table": underground_params.get("soil_cover_credit_table"),
                "min_green_ratio_pct": ug_min_green,
                "civil_defense_ratio_pct": underground_params.get("civil_defense_ratio_pct"),
                "tod_concourse": underground_params.get("tod_concourse"),
                "project_dir": project_dir,
                "project_id": project_id,
                "analysis_crs": norm_crs,
            }
            for opt_key in (
                "basement_setback_m",
                "core_mep_ratio",
                "max_basement_levels",
                "soil_cover_depth_m",
                "green_share_natural",
                "green_share_over_slab",
            ):
                if opt_key in underground_params and underground_params[opt_key] is not None:
                    ug_kwargs[opt_key] = underground_params[opt_key]

            ug_res = solve_underground_space(ug_parcel, **ug_kwargs)
            underground_status = str(ug_res.get("status") or "insufficient_data")
            sub_statuses.append(underground_status)
            ga = ug_res.get("green_audit") or {}
            pa = ug_res.get("parking_audit") or {}
            green_audit_status = ga.get("status")
            effective_green_ratio_pct = _opt_float(ga.get("effective_green_ratio_pct"))
            target_min_green_ratio_pct = _opt_float(ga.get("target_min_green_ratio_pct"))
            green_ratio_deficit_pct = _opt_float(ga.get("green_ratio_deficit_pct"))
            soil_cover_depth_m = _opt_float(ga.get("soil_cover_depth_m"))
            basement_shrink_m2_needed = _opt_float(ga.get("basement_shrink_m2_needed"))
            min_soil_depth_m_needed = _opt_float(ga.get("min_soil_depth_m_needed"))
            parking_status = pa.get("status")
            required_basement_levels = _opt_int(pa.get("required_levels"))
            max_basement_levels = _opt_int(pa.get("max_basement_levels"))

            for v in ug_res.get("violations") or []:
                if isinstance(v, dict):
                    findings.append({
                        "code": str(v.get("code") or "UNDERGROUND_VIOLATION"),
                        "severity": "blocked",
                        "message": str(v.get("message") or ""),
                        "target_refs": [parcel_ref],
                    })
            for w in ug_res.get("warnings") or []:
                findings.append({
                    "code": str(w),
                    "severity": "warning",
                    "message": f"地下车库布置预警：{w}",
                    "target_refs": [parcel_ref],
                })
            if underground_status == "insufficient_data":
                has_partial_insuff = True
                missing_inputs.extend(ug_res.get("missing_inputs") or [])
            if isinstance(ug_res.get("overlay_geojson"), dict):
                overlay_features.extend(ug_res["overlay_geojson"].get("features") or [])

    # 2. Live L6-C Wind Ventilation FAI Audit
    if wind_params is not None:
        if not isinstance(wind_params, dict):
            raise ValueError("wind_params 必须为字典对象。")
        w_bldgs = wind_params.get("buildings")
        if w_bldgs is None:
            w_bldgs = list(buildings_list) + list(context_buildings_list)
        w_parcel = wind_params.get("parcel_boundary") if wind_params.get("parcel_boundary") is not None else parcel_geometry
        w_res = solve_wind_ventilation_corridor(
            w_bldgs if w_bldgs else None,
            parcel_boundary=w_parcel,
            wind_rose=wind_params.get("wind_rose"),
            prevailing_wind_dir_deg=wind_params.get("prevailing_wind_dir_deg"),
            cell_size_m=wind_params.get("cell_size_m", 50.0),
            crs=wind_params.get("crs", crs),
            analysis_crs=norm_crs,
        )
        wind_status = str(w_res.get("status") or "insufficient_data")
        sub_statuses.append(wind_status)
        mean_fai = _opt_float(w_res.get("mean_fai"))
        max_fai = _opt_float(w_res.get("max_fai"))
        stagnation_cell_count = _opt_int(w_res.get("stagnation_cell_count"))
        ventilation_tier = w_res.get("ventilation_tier")
        wind_blocking_building_ids = list(w_res.get("wind_blocking_building_ids") or [])

        if wind_status == "blocked" or (max_fai is not None and max_fai > 0.50 + 1e-9):
            fai_desc = (
                f"最大迎风面积指数 FAI 达 {max_fai:.2f}（超 0.50 风墙阻滞阈值）"
                if max_fai is not None
                else "风环境通风评估未达标（风墙阻滞）"
            )
            findings.append({
                "code": "WIND_VENTILATION_BLOCKED",
                "severity": "blocked",
                "message": f"{fai_desc}，停滞网格 {stagnation_cell_count or 0} 个。",
                "target_refs": wind_blocking_building_ids or [parcel_ref],
            })
        elif ventilation_tier == "moderate":
            mean_desc = f"场地平均 FAI 为 {mean_fai:.2f}" if mean_fai is not None else "场地风环境"
            findings.append({
                "code": "WIND_VENTILATION_MODERATE",
                "severity": "warning",
                "message": f"{mean_desc}，处于中等阻风区间，建议预留次级通廊。",
                "target_refs": [parcel_ref],
            })
        elif wind_status == "insufficient_data":
            has_partial_insuff = True
            missing_inputs.extend(w_res.get("missing_inputs") or [])
        if isinstance(w_res.get("overlay_geojson"), dict):
            overlay_features.extend(w_res["overlay_geojson"].get("features") or [])

    # 3. Precomputed transport/infra receipt consumption (when live params were not provided)
    if pre:
        ug_pre = pre.get("underground") if isinstance(pre.get("underground"), dict) else pre
        if underground_status is None and any(
            k in ug_pre
            for k in (
                "green_audit",
                "parking_audit",
                "effective_green_ratio_pct",
                "green_audit_status",
                "underground_status",
            )
        ):
            ga_pre = ug_pre.get("green_audit") if isinstance(ug_pre.get("green_audit"), dict) else ug_pre
            pa_pre = ug_pre.get("parking_audit") if isinstance(ug_pre.get("parking_audit"), dict) else ug_pre

            effective_green_ratio_pct = _opt_float(ga_pre.get("effective_green_ratio_pct"))
            target_min_green_ratio_pct = _opt_float(ga_pre.get("target_min_green_ratio_pct"))
            eff_locked_green = _opt_float(effective_cond.get("min_green_ratio_pct"))
            if target_min_green_ratio_pct is None:
                target_min_green_ratio_pct = eff_locked_green
            elif lock_meta.get("locked_active") and eff_locked_green is not None:
                target_min_green_ratio_pct = max(target_min_green_ratio_pct, eff_locked_green)

            raw_deficit = _opt_float(ga_pre.get("green_ratio_deficit_pct"))
            if effective_green_ratio_pct is not None and target_min_green_ratio_pct is not None:
                recomputed_deficit = _compute_green_deficit_pct(
                    effective_green_ratio_pct, target_min_green_ratio_pct
                )
                if raw_deficit is None or abs(raw_deficit - recomputed_deficit) > 1e-4:
                    green_ratio_deficit_pct = recomputed_deficit
                else:
                    green_ratio_deficit_pct = raw_deficit
            else:
                green_ratio_deficit_pct = raw_deficit

            soil_cover_depth_m = _opt_float(ga_pre.get("soil_cover_depth_m"))
            basement_shrink_m2_needed = _opt_float(ga_pre.get("basement_shrink_m2_needed"))
            min_soil_depth_m_needed = _opt_float(ga_pre.get("min_soil_depth_m_needed"))

            parking_status = pa_pre.get("parking_status") or (
                pa_pre.get("status") if pa_pre is not ug_pre else None
            )
            req_lvls = pa_pre.get("required_levels")
            if req_lvls is None:
                req_lvls = pa_pre.get("required_basement_levels")
            required_basement_levels = _opt_int(req_lvls)
            max_basement_levels = _opt_int(pa_pre.get("max_basement_levels"))

            green_audit_status = ga_pre.get("green_audit_status") or (
                ga_pre.get("status") if ga_pre is not ug_pre else None
            )
            if (
                effective_green_ratio_pct is not None
                and target_min_green_ratio_pct is not None
                and effective_green_ratio_pct < target_min_green_ratio_pct - 1e-6
            ):
                green_audit_status = "blocked"
            elif (
                green_audit_status is None
                and effective_green_ratio_pct is not None
                and target_min_green_ratio_pct is not None
            ):
                green_audit_status = "ok"

            has_flat_wind_keys = ug_pre is pre and any(
                k in pre for k in ("max_fai", "mean_fai", "stagnation_cell_count", "wind_status")
            )
            raw_ug_status = (
                ug_pre.get("underground_status")
                or ug_pre.get("overall_status")
                or (ug_pre.get("status") if not has_flat_wind_keys else None)
            )
            if green_audit_status == "blocked" or parking_status == "blocked" or raw_ug_status == "blocked":
                underground_status = "blocked"
            elif raw_ug_status == "insufficient_data" or green_audit_status == "insufficient_data":
                underground_status = "insufficient_data"
            else:
                underground_status = str(raw_ug_status or green_audit_status or parking_status or "ok")
            sub_statuses.append(str(underground_status))

            seen_v_codes: set[str] = set()
            for v in ug_pre.get("violations") or []:
                if isinstance(v, dict):
                    vcode = str(v.get("code") or "UNDERGROUND_VIOLATION")
                    seen_v_codes.add(vcode)
                    findings.append({
                        "code": vcode,
                        "severity": "blocked",
                        "message": str(v.get("message") or ""),
                        "target_refs": [parcel_ref],
                    })
            if green_audit_status == "blocked" and "UNDERGROUND_ERODED_GREEN_RATIO" not in seen_v_codes:
                findings.append({
                    "code": "UNDERGROUND_ERODED_GREEN_RATIO",
                    "severity": "blocked",
                    "message": "地下室顶板覆土折算有效绿地率低于法定控制下限。",
                    "target_refs": [parcel_ref],
                })
            for w in ug_pre.get("warnings") or []:
                findings.append({
                    "code": str(w),
                    "severity": "warning",
                    "message": f"地下车库布置预警：{w}",
                    "target_refs": [parcel_ref],
                })
            if underground_status == "insufficient_data":
                has_partial_insuff = True
                missing_inputs.extend(ug_pre.get("missing_inputs") or [])
            if isinstance(ug_pre.get("overlay_geojson"), dict):
                overlay_features.extend(ug_pre["overlay_geojson"].get("features") or [])

        w_pre = pre.get("wind") if isinstance(pre.get("wind"), dict) else pre
        if wind_status is None and any(k in w_pre for k in ("max_fai", "mean_fai", "stagnation_cell_count", "wind_status")):
            mean_fai = _opt_float(w_pre.get("mean_fai"))
            max_fai = _opt_float(w_pre.get("max_fai"))
            stagnation_cell_count = _opt_int(w_pre.get("stagnation_cell_count"))
            ventilation_tier = w_pre.get("ventilation_tier")
            wind_blocking_building_ids = list(w_pre.get("wind_blocking_building_ids") or [])
            wind_status = w_pre.get("wind_status") or (
                w_pre.get("status") if (w_pre is not pre or underground_status is None) else None
            )
            if wind_status is None:
                if (max_fai is not None and max_fai > 0.50 + 1e-9) or (
                    stagnation_cell_count is not None and stagnation_cell_count > 0
                ):
                    wind_status = "blocked"
                elif max_fai is not None or stagnation_cell_count is not None:
                    wind_status = "ok"
            sub_statuses.append(str(wind_status or "ok"))
            if wind_status == "blocked" or (max_fai is not None and max_fai > 0.50 + 1e-9):
                findings.append({
                    "code": "WIND_VENTILATION_BLOCKED",
                    "severity": "blocked",
                    "message": "风环境迎风面积指数超出阻滞红线。",
                    "target_refs": wind_blocking_building_ids or [parcel_ref],
                })

    if not sub_statuses:
        status = "insufficient_data"
        missing_inputs.extend(["underground_params", "wind_params"])
    elif "blocked" in sub_statuses or any(f["severity"] == "blocked" for f in findings):
        status = "blocked"
    elif "insufficient_data" in sub_statuses:
        status = "insufficient_data"
    elif any(f["severity"] == "warning" for f in findings):
        status = "warning"
    else:
        status = "ok"

    return {
        "discipline_id": "transport_infra_reviewer",
        **DISCIPLINE_METADATA["transport_infra_reviewer"],
        "status": status,
        "has_partial_insufficient_data": has_partial_insuff,
        "receipts": {
            "underground_status": underground_status,
            "green_audit_status": green_audit_status,
            "effective_green_ratio_pct": effective_green_ratio_pct,
            "target_min_green_ratio_pct": target_min_green_ratio_pct,
            "green_ratio_deficit_pct": green_ratio_deficit_pct,
            "soil_cover_depth_m": soil_cover_depth_m,
            "basement_shrink_m2_needed": basement_shrink_m2_needed,
            "min_soil_depth_m_needed": min_soil_depth_m_needed,
            "parking_status": parking_status,
            "required_basement_levels": required_basement_levels,
            "max_basement_levels": max_basement_levels,
            "wind_status": wind_status,
            "mean_fai": mean_fai,
            "max_fai": max_fai,
            "stagnation_cell_count": stagnation_cell_count,
            "ventilation_tier": ventilation_tier,
            "wind_blocking_building_ids": wind_blocking_building_ids,
        },
        "findings": findings,
        "missing_inputs": _dedup_list(missing_inputs),
        "overlay_features": overlay_features,
        "worker_thread": threading.current_thread().name,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


_PROFORMA_ALLOWED_KEYS = frozenset({
    "site_area_m2",
    "demolish_gfa_m2",
    "retain_renovate_gfa_m2",
    "new_build_gfa_m2",
    "relocation_cost_per_m2",
    "renovation_cost_per_m2",
    "new_build_cost_per_m2",
    "sale_price_per_m2",
    "annual_rent_per_m2",
    "discount_rate_pct",
    "horizon_years",
    "resettlement_return_gfa_m2",
    "public_handover_gfa_m2",
    "self_held_operating_gfa_m2",
    "underground_gfa_m2",
    "underground_cost_per_m2",
    "transition_rent_per_m2_yr",
    "transition_years",
    "infra_share_cny",
    "land_premium_cny",
    "debt_ratio_pct",
    "debt_interest_rate_pct",
    "occupancy_curve",
    "opex_ratio_pct",
    "cap_rate_pct",
    "government_subsidy_cny",
    "min_target_irr_pct",
    "phasing_weights",
    "absorption_weights",
    "locked_max_far",
})


def _run_renewal_governance_reviewer(
    *,
    parcel_ref: str,
    effective_cond: dict[str, Any],
    lock_meta: dict[str, Any],
    proforma_params: dict[str, Any] | None,
    ownership_parcels: list[dict[str, Any]] | None,
    e2sfca_params: dict[str, Any] | None,
    precomputed: dict[str, Any] | None,
    project_dir: Path | str | None,
    project_id: str | None,
    norm_crs: str | None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    pre = precomputed if isinstance(precomputed, dict) else {}
    findings: list[dict[str, Any]] = []
    missing_inputs: list[str] = []
    overlay_features: list[dict[str, Any]] = []
    sub_statuses: list[str] = []
    has_partial_insuff = False

    # Pro Forma receipts
    proforma_status: str | None = None
    break_even_far: float | None = None
    locked_max_far: float | None = _opt_float(effective_cond.get("max_far"))
    feasible_under_locked_far: bool | None = None
    npv_cny: float | None = None
    irr_pct: float | None = None
    needed_subsidy_cny: float | None = None
    needed_extra_far: float | None = None

    # Ownership receipts
    ownership_status: str | None = None
    fragmentation_index: float | None = None
    weighted_consent_rate_pct: float | None = None
    relocation_risk_tier: str | None = None
    holdout_parcels: list[str] = []

    # E2SFCA receipts
    e2sfca_status: str | None = None
    overloaded_facility_ids: list[str] = []
    deficit_parcel_ids: list[str] = []
    supply_demand_ratio: float | None = None
    additional_capacity_needed: int | float | None = None
    additional_capacity_by_category: dict[str, Any] = {}
    overloaded_categories: list[str] = []

    # 1. Live L6-B Renewal Pro Forma
    if proforma_params is not None:
        if not isinstance(proforma_params, dict):
            raise ValueError("proforma_params 必须为字典对象。")
        pf_kwargs = {k: v for k, v in proforma_params.items() if k in _PROFORMA_ALLOWED_KEYS}
        if pf_kwargs.get("locked_max_far") is None and effective_cond.get("max_far") is not None:
            pf_kwargs["locked_max_far"] = effective_cond["max_far"]
        pf_kwargs["project_dir"] = project_dir
        pf_kwargs["project_id"] = project_id

        pf_res = solve_renewal_proforma(**pf_kwargs)
        proforma_status = str(pf_res.get("status") or "insufficient_data")
        sub_statuses.append(proforma_status)
        break_even_far = _opt_float(pf_res.get("break_even_far"))
        if pf_res.get("locked_max_far") is not None:
            locked_max_far = _opt_float(pf_res.get("locked_max_far"))
        feasible_under_locked_far = pf_res.get("feasible_under_locked_far")
        npv_cny = _opt_float(pf_res.get("npv_cny"))
        irr_pct = _opt_float(pf_res.get("irr_pct"))
        needed_subsidy_cny = _opt_float(pf_res.get("needed_subsidy_cny"))
        needed_extra_far = _opt_float(pf_res.get("needed_extra_far"))

        if feasible_under_locked_far is False:
            findings.append({
                "code": "PROFORMA_INFEASIBLE_UNDER_LOCKED_FAR",
                "severity": "blocked",
                "message": (
                    f"更新测算盈亏平衡容积率 ({break_even_far}) 高于锁定上限 ({locked_max_far})，"
                    "锁定条件下单体地块无法自求平衡。"
                ),
                "target_refs": [parcel_ref],
            })
        elif proforma_status == "blocked":
            findings.append({
                "code": "PROFORMA_FINANCIAL_DEFICIT",
                "severity": "blocked",
                "message": f"更新经济测算净现值 NPV 为负（{npv_cny} 元），存在资金缺口。",
                "target_refs": [parcel_ref],
            })
        elif proforma_status == "insufficient_data":
            has_partial_insuff = True
            missing_inputs.extend(pf_res.get("missing_inputs") or [])

    # 2. Live L6-B Ownership Fragmentation
    if ownership_parcels is not None:
        own_res = analyze_ownership_fragmentation(ownership_parcels)
        ownership_status = str(own_res.get("status") or "insufficient_data")
        sub_statuses.append(ownership_status)
        fragmentation_index = _opt_float(own_res.get("fragmentation_index"))
        weighted_consent_rate_pct = _opt_float(own_res.get("weighted_consent_rate_pct"))
        relocation_risk_tier = own_res.get("relocation_risk_tier")
        holdout_parcels = list(own_res.get("holdout_parcels") or [])

        if ownership_status == "blocked":
            findings.append({
                "code": "CRITICAL_HOLDOUT_RISK",
                "severity": "blocked",
                "message": f"权属改造意愿低于法定门槛，存在关键钉子户/阻力地块：{holdout_parcels}。",
                "target_refs": holdout_parcels or [parcel_ref],
            })
        elif relocation_risk_tier == "high":
            findings.append({
                "code": "HIGH_RELOCATION_FRAGMENTATION_RISK",
                "severity": "warning",
                "message": "地块产权高度碎片化，建议转为分期渐进式微更新。",
                "target_refs": [parcel_ref],
            })
        elif ownership_status == "insufficient_data":
            has_partial_insuff = True
            missing_inputs.extend(own_res.get("missing_inputs") or [])

    # 3. Live L6-D E2SFCA Public Facility Supply-Demand
    if e2sfca_params is not None:
        if not isinstance(e2sfca_params, dict):
            raise ValueError("e2sfca_params 必须为字典对象。")
        e2_kwargs: dict[str, Any] = {
            "roads": e2sfca_params.get("roads"),
            "categories": e2sfca_params.get("categories"),
            "catchment_overrides_m": e2sfca_params.get("catchment_overrides_m"),
            "analysis_crs": e2sfca_params.get("analysis_crs", norm_crs),
        }
        for opt_key in (
            "benchmark_mode",
            "elderly_beds_per_1000_seniors",
            "overload_threshold",
            "detour_factor",
            "snap_tolerance_m",
        ):
            if opt_key in e2sfca_params and e2sfca_params[opt_key] is not None:
                e2_kwargs[opt_key] = e2sfca_params[opt_key]

        e2_res = solve_facility_supply_demand_e2sfca(
            e2sfca_params.get("demand_zones"),
            e2sfca_params.get("facilities"),
            **e2_kwargs,
        )
        e2sfca_status = str(e2_res.get("status") or "insufficient_data")
        sub_statuses.append(e2sfca_status)
        overloaded_facility_ids = list(e2_res.get("overloaded_facility_ids") or [])
        deficit_parcel_ids = list(e2_res.get("deficit_parcel_ids") or [])
        supply_demand_ratio = _opt_float(e2_res.get("supply_demand_ratio"))
        additional_capacity_needed = _parse_capacity_number(e2_res.get("additional_capacity_needed"))
        additional_capacity_by_category = dict(e2_res.get("additional_capacity_by_category") or {})

        cats_map = e2_res.get("categories") or {}
        for cat_name, cat_val in cats_map.items():
            if not isinstance(cat_val, dict):
                continue
            cat_add = _opt_float(cat_val.get("additional_capacity_needed"))
            if (
                cat_val.get("status") == "blocked"
                or bool(cat_val.get("overloaded_facility_ids"))
                or (cat_add is not None and cat_add > 0.0)
            ):
                overloaded_categories.append(str(cat_name))

        if (
            e2sfca_status == "blocked"
            or overloaded_facility_ids
            or (additional_capacity_needed is not None and float(additional_capacity_needed) > 0.0)
        ):
            findings.append({
                "code": "FACILITY_CAPACITY_DEFICIT",
                "severity": "blocked",
                "message": (
                    f"E2SFCA 公服设施供给能力超载或不足（超载设施：{overloaded_facility_ids}，"
                    f"需增配容量：{additional_capacity_needed}）。"
                ),
                "target_refs": overloaded_facility_ids or deficit_parcel_ids or [parcel_ref],
            })
        elif e2sfca_status == "insufficient_data":
            has_partial_insuff = True
            missing_inputs.extend(e2_res.get("missing_inputs") or [])
        if isinstance(e2_res.get("overlay_geojson"), dict):
            overlay_features.extend(e2_res["overlay_geojson"].get("features") or [])

    # 4. Precomputed renewal/governance receipts fallback
    if pre:
        pf_pre = pre.get("proforma") if isinstance(pre.get("proforma"), dict) else pre
        if proforma_status is None and any(
            k in pf_pre for k in ("break_even_far", "feasible_under_locked_far", "npv_cny", "proforma_status")
        ):
            break_even_far = _opt_float(pf_pre.get("break_even_far"))
            pre_locked_far = _opt_float(pf_pre.get("locked_max_far"))
            eff_locked_far = _opt_float(effective_cond.get("max_far"))
            if lock_meta.get("locked_active") and eff_locked_far is not None:
                locked_max_far = (
                    min(pre_locked_far, eff_locked_far)
                    if pre_locked_far is not None
                    else eff_locked_far
                )
            elif pre_locked_far is not None:
                locked_max_far = pre_locked_far
            feasible_under_locked_far = pf_pre.get("feasible_under_locked_far")
            if break_even_far is not None and locked_max_far is not None:
                if break_even_far > locked_max_far + 1e-6:
                    feasible_under_locked_far = False
                elif feasible_under_locked_far is None:
                    feasible_under_locked_far = True
            npv_cny = _opt_float(pf_pre.get("npv_cny"))
            irr_pct = _opt_float(pf_pre.get("irr_pct"))
            needed_subsidy_cny = _opt_float(pf_pre.get("needed_subsidy_cny"))
            raw_extra_far = _opt_float(pf_pre.get("needed_extra_far"))
            if break_even_far is not None and locked_max_far is not None:
                recomputed_extra_far = round(max(0.0, break_even_far - locked_max_far), 4)
                if raw_extra_far is None or abs(raw_extra_far - recomputed_extra_far) > 1e-4:
                    needed_extra_far = recomputed_extra_far
                else:
                    needed_extra_far = raw_extra_far
            else:
                needed_extra_far = raw_extra_far
            has_flat_e2_keys = pf_pre is pre and any(
                k in pre
                for k in (
                    "overloaded_facility_ids",
                    "additional_capacity_needed",
                    "additional_capacity_by_category",
                    "e2sfca_status",
                )
            )
            proforma_status = (
                "blocked"
                if feasible_under_locked_far is False
                else (
                    pf_pre.get("proforma_status")
                    or (pf_pre.get("status") if not has_flat_e2_keys else None)
                    or "ok"
                )
            )
            sub_statuses.append(str(proforma_status))
            if feasible_under_locked_far is False:
                findings.append({
                    "code": "PROFORMA_INFEASIBLE_UNDER_LOCKED_FAR",
                    "severity": "blocked",
                    "message": "更新测算盈亏平衡容积率高于锁定上限。",
                    "target_refs": [parcel_ref],
                })

        e2_pre = pre.get("e2sfca") if isinstance(pre.get("e2sfca"), dict) else pre
        if e2sfca_status is None and any(
            k in e2_pre
            for k in ("overloaded_facility_ids", "additional_capacity_needed", "additional_capacity_by_category", "e2sfca_status")
        ):
            overloaded_facility_ids = list(e2_pre.get("overloaded_facility_ids") or [])
            deficit_parcel_ids = list(e2_pre.get("deficit_parcel_ids") or [])
            supply_demand_ratio = _opt_float(e2_pre.get("supply_demand_ratio"))
            additional_capacity_needed = _parse_capacity_number(e2_pre.get("additional_capacity_needed"))
            additional_capacity_by_category = dict(e2_pre.get("additional_capacity_by_category") or {})
            for cname, cval in additional_capacity_by_category.items():
                if _opt_float(cval) is not None and float(cval) > 0.0:
                    overloaded_categories.append(str(cname))
            any_cat_deficit = any(
                _opt_float(cval) is not None and float(cval) > 0.0
                for cval in additional_capacity_by_category.values()
            )
            e2sfca_status = e2_pre.get("e2sfca_status") or (
                e2_pre.get("status") if (e2_pre is not pre or proforma_status is None) else None
            )
            if e2sfca_status is None:
                is_ov = (
                    bool(overloaded_facility_ids)
                    or (additional_capacity_needed is not None and float(additional_capacity_needed) > 0.0)
                    or any_cat_deficit
                )
                e2sfca_status = "blocked" if is_ov else "ok"
            sub_statuses.append(str(e2sfca_status))
            if e2sfca_status == "blocked":
                findings.append({
                    "code": "FACILITY_CAPACITY_DEFICIT",
                    "severity": "blocked",
                    "message": "公服设施供给能力超载或不足。",
                    "target_refs": overloaded_facility_ids or [parcel_ref],
                })

    if not sub_statuses:
        status = "insufficient_data"
        missing_inputs.extend(["proforma_params", "ownership_parcels", "e2sfca_params"])
    elif "blocked" in sub_statuses or any(f["severity"] == "blocked" for f in findings):
        status = "blocked"
    elif "insufficient_data" in sub_statuses:
        status = "insufficient_data"
    elif any(f["severity"] == "warning" for f in findings):
        status = "warning"
    else:
        status = "ok"

    return {
        "discipline_id": "renewal_governance_reviewer",
        **DISCIPLINE_METADATA["renewal_governance_reviewer"],
        "status": status,
        "has_partial_insufficient_data": has_partial_insuff,
        "receipts": {
            "proforma_status": proforma_status,
            "break_even_far": break_even_far,
            "locked_max_far": locked_max_far,
            "feasible_under_locked_far": feasible_under_locked_far,
            "npv_cny": npv_cny,
            "irr_pct": irr_pct,
            "needed_subsidy_cny": needed_subsidy_cny,
            "needed_extra_far": needed_extra_far,
            "ownership_status": ownership_status,
            "fragmentation_index": fragmentation_index,
            "weighted_consent_rate_pct": weighted_consent_rate_pct,
            "relocation_risk_tier": relocation_risk_tier,
            "holdout_parcels": holdout_parcels,
            "e2sfca_status": e2sfca_status,
            "overloaded_facility_ids": overloaded_facility_ids,
            "deficit_parcel_ids": deficit_parcel_ids,
            "supply_demand_ratio": supply_demand_ratio,
            "additional_capacity_needed": additional_capacity_needed,
            "additional_capacity_by_category": additional_capacity_by_category,
            "overloaded_categories": _dedup_list(overloaded_categories),
        },
        "findings": findings,
        "missing_inputs": _dedup_list(missing_inputs),
        "overlay_features": overlay_features,
        "worker_thread": threading.current_thread().name,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


# ---------------------------------------------------------------------------
# Deterministic Chief-Planner Cross-Discipline Conflict Arbitrator + Verifier-5
# ---------------------------------------------------------------------------
def _format_grounded_number(val: int | float, unit: str = "") -> str:
    if isinstance(val, int) and not isinstance(val, bool):
        return f"{val}{unit}"
    fv = float(val)
    if fv == 0.0:
        num_str = "0"
    elif abs(fv) >= 1e-4:
        num_str = f"{fv:.4f}".rstrip("0").rstrip(".")
    else:
        num_str = f"{fv:.6f}".rstrip("0").rstrip(".")
    if num_str in ("-0", ""):
        num_str = "0"
    return f"{num_str}{unit}"


def _parse_rendered_numeric(rendered_val: str) -> float | None:
    m = re.match(r"^-?\d+(?:\.\d+)?", rendered_val)
    if m is None:
        return None
    try:
        fv = float(m.group(0))
    except ValueError:
        return None
    return fv if math.isfinite(fv) else None


def _build_verifier5_executive_summary(
    *,
    overall_verdict: str,
    status: str,
    conflict_codes: list[str],
    grounded_metrics: dict[str, int | float],
    units: dict[str, str],
) -> tuple[str, dict[str, Any]]:
    """Construct a Verifier-5 placeholder-locked executive summary with strictly ZERO fabricated numbers."""
    parts: list[str] = []

    if status == "insufficient_data":
        parts.append(
            "总师综合仲裁结论：当前各专业均缺少必要核验输入，未编造任何数值指标，请补齐地块、建筑、工程及经济人口底数后重新会审。"
        )
    elif overall_verdict == "rejected_redline_conflict":
        parts.append("总师综合仲裁结论：不予通过（存在刚性红线或跨专业核心冲突），须按会审整改清单优化后复审。")
    elif overall_verdict == "conditional_revision":
        parts.append("总师综合仲裁结论：有条件修改后复核，请补齐缺测资料或按建议完善配套与形态指标。")
    else:
        parts.append("总师综合仲裁结论：原则同意（附专业提示），已评专业核心指标均满足现行约束。")

    if "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN" in conflict_codes:
        if "statutory_locked_max_far" in grounded_metrics and "renewal_break_even_far" in grounded_metrics:
            parts.append(
                "法定规划锁定容积率上限为 {{statutory_locked_max_far}}，而更新测算盈亏平衡容积率为 {{renewal_break_even_far}}，"
                "严禁擅改锁定指标，须采用跨地块容积率转移或财政补贴平衡资金。"
            )
        else:
            parts.append("法定规划锁定容积率与更新经济测算盈亏平衡存在刚性冲突，严禁擅改锁定指标，须采用跨地块容积率转移或财政补贴化解。")
        if "renewal_needed_subsidy_cny" in grounded_metrics and float(grounded_metrics["renewal_needed_subsidy_cny"]) > 0.0:
            parts.append("测算参考补贴缺口为 {{renewal_needed_subsidy_cny}}。")

    if "CONFLICT_PLAZA_VS_UNDERGROUND_GREEN" in conflict_codes:
        if (
            "transport_effective_green_ratio_pct" in grounded_metrics
            and "transport_target_min_green_ratio_pct" in grounded_metrics
        ):
            parts.append(
                "地下室覆土折算有效绿地率为 {{transport_effective_green_ratio_pct}}，"
                "低于控制下限 {{transport_target_min_green_ratio_pct}}，建议加厚顶板覆土或收缩地下室边界并加深层数。"
            )
        else:
            parts.append("地下室投影侵蚀实土绿地率，建议加厚顶板覆土或收缩地下室边界。")
        if (
            "transport_min_soil_depth_m_needed" in grounded_metrics
            and float(grounded_metrics["transport_min_soil_depth_m_needed"]) > 0.0
        ):
            parts.append("满足折算下限所需覆土深度为 {{transport_min_soil_depth_m_needed}}。")
        if (
            "transport_basement_shrink_m2_needed" in grounded_metrics
            and float(grounded_metrics["transport_basement_shrink_m2_needed"]) > 0.0
        ):
            parts.append("或需收缩地下室投影面积 {{transport_basement_shrink_m2_needed}}。")

    if "CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI" in conflict_codes:
        emitted_df = False
        if (
            "statutory_offsite_sunlight_worsened_count" in grounded_metrics
            and float(grounded_metrics["statutory_offsite_sunlight_worsened_count"]) > 0.0
        ):
            parts.append(
                "建筑体量导致基地外周边敏感建筑日照恶化栋数为 {{statutory_offsite_sunlight_worsened_count}}，"
                "建议塔楼退台或加大北向退界。"
            )
            emitted_df = True
        if "transport_max_fai" in grounded_metrics and float(grounded_metrics["transport_max_fai"]) > 0.50:
            if "transport_stagnation_cell_count" in grounded_metrics:
                parts.append(
                    "风环境最大迎风面积指数为 {{transport_max_fai}}（阻风停滞网格数为 {{transport_stagnation_cell_count}}），"
                    "建议将连续板楼拆分为双塔或点式错落布局。"
                )
            else:
                parts.append("风环境最大迎风面积指数为 {{transport_max_fai}}，存在风墙阻滞，建议拆分为双塔或退台布局。")
            emitted_df = True
        if not emitted_df:
            parts.append(
                "高强度建筑体量触发基地外日照非恶化或风环境通风阻滞冲突，建议采取裙房塔楼退台、加大北向退界或拆分双塔布局。"
            )

    if "CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT" in conflict_codes:
        if (
            "renewal_additional_capacity_needed" in grounded_metrics
            and float(grounded_metrics["renewal_additional_capacity_needed"]) > 0.0
        ):
            parts.append(
                "周边公共服务设施承载评估存在超载缺口，建议基地内刚性增配服务容量 {{renewal_additional_capacity_needed}}。"
            )
        else:
            parts.append("周边公共服务设施承载评估存在超载缺口，建议基地内刚性增配对应公服配建指标。")

    if not conflict_codes and "statutory_proposed_far" in grounded_metrics and "statutory_locked_max_far" in grounded_metrics:
        parts.append("方案容积率为 {{statutory_proposed_far}}（控制上限 {{statutory_locked_max_far}}）。")

    if "urban_morphology_score_0_100" in grounded_metrics:
        parts.append("空间形态独立审图评分为 {{urban_morphology_score_0_100}}。")

    template = "".join(parts)
    # Strict Verifier-5 pre-fill check: template itself MUST contain 0 raw numbers & 0 unknown placeholders
    found_ph = _PLACEHOLDER_RE.findall(template)
    unknown_ph = [k for k in found_ph if k not in grounded_metrics]
    raw_in_tpl = _RAW_NUMBER_RE.findall(_PLACEHOLDER_RE.sub("", template))

    used_keys: list[str] = []
    rendered_numeric: dict[str, float] = {}

    def _sub(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in grounded_metrics:
            return ""
        used_keys.append(key)
        rendered_val = _format_grounded_number(grounded_metrics[key], units.get(key, ""))
        parsed_num = _parse_rendered_numeric(rendered_val)
        if parsed_num is not None:
            rendered_numeric[key] = parsed_num
        return rendered_val

    rendered = _PLACEHOLDER_RE.sub(_sub, template)

    # Actively verify rendered numeric inequalities & verdict-conflict consistency
    contradictions: list[str] = []
    if status == "ok" and conflict_codes:
        contradictions.append("STATUS_OK_WITH_ACTIVE_CONFLICTS")
    if overall_verdict == "approved_with_notes" and conflict_codes:
        contradictions.append("APPROVED_VERDICT_WITH_ACTIVE_CONFLICTS")
    if (
        "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN" in conflict_codes
        and "statutory_locked_max_far" in rendered_numeric
        and "renewal_break_even_far" in rendered_numeric
        and not (rendered_numeric["renewal_break_even_far"] > rendered_numeric["statutory_locked_max_far"])
    ):
        contradictions.append("PROFORMA_BREAKEVEN_NOT_GT_LOCKED_FAR")
    if (
        "CONFLICT_PLAZA_VS_UNDERGROUND_GREEN" in conflict_codes
        and "transport_effective_green_ratio_pct" in rendered_numeric
        and "transport_target_min_green_ratio_pct" in rendered_numeric
        and not (
            rendered_numeric["transport_effective_green_ratio_pct"]
            < rendered_numeric["transport_target_min_green_ratio_pct"]
        )
    ):
        contradictions.append("EFFECTIVE_GREEN_NOT_LT_TARGET")
    if "CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI" in conflict_codes:
        if "transport_max_fai" in rendered_numeric and not (rendered_numeric["transport_max_fai"] > 0.50):
            contradictions.append("MAX_FAI_NOT_GT_THRESHOLD")
        if (
            "statutory_offsite_sunlight_worsened_count" in rendered_numeric
            and not (rendered_numeric["statutory_offsite_sunlight_worsened_count"] > 0.0)
        ):
            contradictions.append("OFFSITE_SUNLIGHT_COUNT_NOT_GT_ZERO")
    if (
        "CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT" in conflict_codes
        and "renewal_additional_capacity_needed" in rendered_numeric
        and not (rendered_numeric["renewal_additional_capacity_needed"] > 0.0)
    ):
        contradictions.append("ADDITIONAL_CAPACITY_NOT_GT_ZERO")
    if (
        not conflict_codes
        and status == "ok"
        and "statutory_proposed_far" in rendered_numeric
        and "statutory_locked_max_far" in rendered_numeric
        and rendered_numeric["statutory_proposed_far"] > rendered_numeric["statutory_locked_max_far"]
    ):
        contradictions.append("PROPOSED_FAR_EXCEEDS_LOCKED_WHILE_OK")

    contradiction_count = len(contradictions)
    audit = {
        "verifier": "verifier_5_placeholder_lock",
        "raw_numbers_blocked": len(raw_in_tpl) > 0,
        "blocked_raw_numbers": raw_in_tpl,
        "unknown_placeholders_blocked": unknown_ph,
        "grounded_keys": _dedup_list(used_keys),
        "fabricated_number_count": len(raw_in_tpl) + len(unknown_ph),
        "contradiction_count": contradiction_count,
        "contradictions": contradictions,
        "post_filter_hallucination_rate": (
            0.0 if (not raw_in_tpl and not unknown_ph and contradiction_count == 0) else 1.0
        ),
    }
    return rendered, audit


def chief_planner_arbitration(discipline_reports: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministic Chief-Planner Cross-Discipline Conflict Arbitrator (pure function).

    Inspects the 4 specialist discipline reports, detects all 4 canonical cross-discipline
    conflicts strictly from real numeric receipts, ranks remediation actions, computes
    `overall_verdict`, and renders a Verifier-5-clean grounded `executive_summary`.
    """
    if not isinstance(discipline_reports, (list, tuple)):
        raise ValueError("discipline_reports 必须为专业评审报告列表。")

    by_id: dict[str, dict[str, Any]] = {}
    for idx, rep in enumerate(discipline_reports):
        if not isinstance(rep, dict):
            raise ValueError(f"discipline_reports[{idx}] 必须为对象字典。")
        did = str(rep.get("discipline_id") or f"discipline_{idx + 1}")
        by_id[did] = rep

    st_rep = by_id.get("statutory_zoning_reviewer") or {}
    ud_rep = by_id.get("urban_design_critic_reviewer") or {}
    ti_rep = by_id.get("transport_infra_reviewer") or {}
    rg_rep = by_id.get("renewal_governance_reviewer") or {}

    st_r = st_rep.get("receipts") if isinstance(st_rep.get("receipts"), dict) else {}
    ud_r = ud_rep.get("receipts") if isinstance(ud_rep.get("receipts"), dict) else {}
    ti_r = ti_rep.get("receipts") if isinstance(ti_rep.get("receipts"), dict) else {}
    rg_r = rg_rep.get("receipts") if isinstance(rg_rep.get("receipts"), dict) else {}

    conflicts: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []

    # Collect authoritative numeric receipts strictly from discipline_reports (ZERO fabrication)
    grounded_metrics: dict[str, int | float] = {}
    metric_units: dict[str, str] = {}

    def _reg_num(key: str, val: Any, unit: str = "") -> None:
        if val is None or isinstance(val, bool):
            return
        if isinstance(val, int):
            grounded_metrics[key] = val
            metric_units[key] = unit
        elif isinstance(val, (float, Decimal)):
            fv = float(val)
            if math.isfinite(fv):
                grounded_metrics[key] = fv
                metric_units[key] = unit

    # Resolve strictest cross-discipline caps/targets across all disciplines
    far_candidates = [
        v
        for v in (
            _opt_float(st_r.get("locked_max_far")),
            _opt_float(rg_r.get("locked_max_far")),
        )
        if v is not None
    ]
    locked_far = min(far_candidates) if far_candidates else None

    green_candidates = [
        v
        for v in (
            _opt_float(ti_r.get("target_min_green_ratio_pct")),
            _opt_float(ud_r.get("target_min_green_ratio_pct")),
            _opt_float(st_r.get("locked_min_green_ratio_pct")),
        )
        if v is not None
    ]
    target_green = max(green_candidates) if green_candidates else None

    parsed_add_cap = _parse_capacity_number(rg_r.get("additional_capacity_needed"))

    _reg_num("statutory_locked_max_far", locked_far)
    _reg_num("statutory_locked_max_height_m", st_r.get("locked_max_height_m"), "米")
    _reg_num("statutory_proposed_far", st_r.get("proposed_far"))
    _reg_num("statutory_offsite_sunlight_worsened_count", st_r.get("offsite_sunlight_worsened_count"))
    _reg_num("statutory_fire_violation_count", st_r.get("fire_violation_count"))
    _reg_num("urban_morphology_score_0_100", ud_r.get("morphology_score_0_100"))
    _reg_num("transport_effective_green_ratio_pct", ti_r.get("effective_green_ratio_pct"), "%")
    _reg_num("transport_target_min_green_ratio_pct", target_green, "%")
    _reg_num("transport_min_soil_depth_m_needed", ti_r.get("min_soil_depth_m_needed"), "米")
    _reg_num("transport_basement_shrink_m2_needed", ti_r.get("basement_shrink_m2_needed"), "㎡")
    _reg_num("transport_max_fai", ti_r.get("max_fai"))
    _reg_num("transport_stagnation_cell_count", ti_r.get("stagnation_cell_count"))
    _reg_num("renewal_break_even_far", rg_r.get("break_even_far"))
    _reg_num("renewal_needed_subsidy_cny", rg_r.get("needed_subsidy_cny"), "元")
    _reg_num("renewal_additional_capacity_needed", parsed_add_cap)

    # ------------------------------------------------------------------
    # Canonical Conflict 1: CONFLICT_PLAZA_VS_UNDERGROUND_GREEN
    # ------------------------------------------------------------------
    eff_green = _opt_float(ti_r.get("effective_green_ratio_pct"))

    green_status = ti_r.get("green_audit_status")
    if green_status == "blocked" or (
        eff_green is not None and target_green is not None and eff_green < target_green - 1e-6
    ):
        min_soil_needed = _opt_float(ti_r.get("min_soil_depth_m_needed"))
        shrink_needed = _opt_float(ti_r.get("basement_shrink_m2_needed"))
        raw_def = _opt_float(ti_r.get("green_ratio_deficit_pct"))
        if eff_green is not None and target_green is not None:
            recomputed_def = _compute_green_deficit_pct(eff_green, target_green)
            eff_def: float | None = (
                recomputed_def if (raw_def is None or abs(raw_def - recomputed_def) > 1e-4) else raw_def
            )
        else:
            eff_def = raw_def
        ev_ug = {
            k: v
            for k, v in {
                "effective_green_ratio_pct": eff_green,
                "target_min_green_ratio_pct": target_green,
                "green_ratio_deficit_pct": eff_def,
                "soil_cover_depth_m": _opt_float(ti_r.get("soil_cover_depth_m")),
                "min_soil_depth_m_needed": min_soil_needed,
                "basement_shrink_m2_needed": shrink_needed,
            }.items()
            if v is not None
        }
        soil_clause = (
            f"将地下室顶板覆土加厚至 >= {min_soil_needed:.2f}m（或 >= 1.5m 高折算档位）"
            if min_soil_needed is not None
            else "将地下室顶板覆土加厚至 >= 1.5m"
        )
        shrink_clause = (
            f"或收缩裙房/地下室投影面积至少 {shrink_needed:.1f} m² 并适度加深地下车库层数"
            if shrink_needed is not None
            else "或收缩地下室投影范围、退让实土绿地并加深地下车库层数"
        )
        rec_action = f"{soil_clause}，{shrink_clause}，严禁突破法定最小绿地率控制下限。"
        disciplines = ["urban_design_critic_reviewer", "transport_infra_reviewer"]
        if st_r.get("locked_min_green_ratio_pct") is not None:
            disciplines.insert(0, "statutory_zoning_reviewer")
        conflict_obj = {
            "code": "CONFLICT_PLAZA_VS_UNDERGROUND_GREEN",
            "title_zh": "地表开敞绿地目标与地下车库覆土折算冲突",
            "severity": "high",
            "disciplines": disciplines,
            "evidence": ev_ug,
            "recommended_action": rec_action,
            "suggested_tool": "solve_underground_space",
            "forbids_locked_condition_tampering": True,
        }
        conflicts.append(conflict_obj)
        actions.append({
            "severity": "high",
            "source_code": conflict_obj["code"],
            "disciplines": disciplines,
            "action_zh": rec_action,
            "suggested_tool": "solve_underground_space",
            "forbids_locked_condition_tampering": True,
            "grounded_evidence": ev_ug,
        })

    # ------------------------------------------------------------------
    # Canonical Conflict 2: CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN
    # ------------------------------------------------------------------
    break_even_far = _opt_float(rg_r.get("break_even_far"))
    feasible_locked = rg_r.get("feasible_under_locked_far")

    if feasible_locked is False or (
        break_even_far is not None and locked_far is not None and break_even_far > locked_far + 1e-6
    ):
        subsidy_needed = _opt_float(rg_r.get("needed_subsidy_cny"))
        raw_extra = _opt_float(rg_r.get("needed_extra_far"))
        if break_even_far is not None and locked_far is not None:
            recomputed_extra = round(max(0.0, break_even_far - locked_far), 4)
            eff_extra: float | None = (
                recomputed_extra if (raw_extra is None or abs(raw_extra - recomputed_extra) > 1e-4) else raw_extra
            )
        else:
            eff_extra = raw_extra
        ev_pf = {
            k: v
            for k, v in {
                "locked_max_far": locked_far,
                "locked_max_height_m": _opt_float(st_r.get("locked_max_height_m")),
                "break_even_far": break_even_far,
                "npv_cny": _opt_float(rg_r.get("npv_cny")),
                "irr_pct": _opt_float(rg_r.get("irr_pct")),
                "needed_subsidy_cny": subsidy_needed,
                "needed_extra_far": eff_extra,
            }.items()
            if v is not None
        }
        subsidy_clause = (
            f"或申请约 {subsidy_needed:,.2f} 元财政补贴/专项债贴息"
            if subsidy_needed is not None and subsidy_needed > 0.0
            else "或申请财政补贴/专项债支持"
        )
        rec_action = (
            f"严格遵守 L6-A 锁定容积率上限（严禁篡改或放松 planning_conditions_ledger），"
            f"建议启动 L6-B 跨地块容积率转移（solve_district_capacity_transfer）统筹异地平衡，{subsidy_clause}，或调整为分期渐进式微更新。"
        )
        disciplines = ["statutory_zoning_reviewer", "renewal_governance_reviewer"]
        conflict_obj = {
            "code": "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN",
            "title_zh": "法定锁定容积率上限与更新经济盈亏平衡冲突",
            "severity": "high",
            "disciplines": disciplines,
            "evidence": ev_pf,
            "recommended_action": rec_action,
            "suggested_tool": "solve_district_capacity_transfer",
            "forbids_locked_condition_tampering": True,
        }
        conflicts.append(conflict_obj)
        actions.append({
            "severity": "high",
            "source_code": conflict_obj["code"],
            "disciplines": disciplines,
            "action_zh": rec_action,
            "suggested_tool": "solve_district_capacity_transfer",
            "forbids_locked_condition_tampering": True,
            "grounded_evidence": ev_pf,
        })

    # ------------------------------------------------------------------
    # Canonical Conflict 3: CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI
    # ------------------------------------------------------------------
    offsite_worsened = _opt_int(st_r.get("offsite_sunlight_worsened_count"))
    offsite_blocked = (offsite_worsened is not None and offsite_worsened > 0) or (
        st_r.get("offsite_sunlight_status") == "blocked"
    )
    max_fai = _opt_float(ti_r.get("max_fai"))
    stagnation_cells = _opt_int(ti_r.get("stagnation_cell_count"))
    fai_blocked = (
        (max_fai is not None and max_fai > 0.50 + 1e-9)
        or (stagnation_cells is not None and stagnation_cells > 0)
        or ti_r.get("wind_status") == "blocked"
    )

    if offsite_blocked or fai_blocked:
        ev_df = {
            k: v
            for k, v in {
                "offsite_sunlight_worsened_count": offsite_worsened,
                "max_fai": max_fai,
                "mean_fai": _opt_float(ti_r.get("mean_fai")),
                "stagnation_cell_count": stagnation_cells,
                "proposed_far": _opt_float(st_r.get("proposed_far")),
                "max_building_height_m": _opt_float(st_r.get("max_building_height_m")),
            }.items()
            if v is not None
        }
        if ti_r.get("wind_blocking_building_ids"):
            ev_df["wind_blocking_building_ids"] = list(ti_r["wind_blocking_building_ids"])

        disciplines = ["urban_design_critic_reviewer"]
        if offsite_blocked:
            disciplines.insert(0, "statutory_zoning_reviewer")
        if fai_blocked:
            disciplines.append("transport_infra_reviewer")

        remedy_bits: list[str] = []
        if offsite_blocked:
            remedy_bits.append("对南侧高大建筑采取裙房-塔楼退台或加大北向退界以消除基地外日照恶化")
        if fai_blocked:
            remedy_bits.append("将迎风面连续板楼拆分为双塔或错落点式布局以打通通风廊道并降低 FAI 至 0.50 以下")
        rec_action = "；".join(remedy_bits) + "。"

        conflict_obj = {
            "code": "CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI",
            "title_zh": "高强度建筑体量与基地外日照非恶化/通风风墙阻滞冲突",
            "severity": "high",
            "disciplines": disciplines,
            "evidence": ev_df,
            "recommended_action": rec_action,
            "suggested_tool": "run_pareto_massing_frontier",
            "forbids_locked_condition_tampering": True,
        }
        conflicts.append(conflict_obj)
        actions.append({
            "severity": "high",
            "source_code": conflict_obj["code"],
            "disciplines": disciplines,
            "action_zh": rec_action,
            "suggested_tool": "run_pareto_massing_frontier",
            "forbids_locked_condition_tampering": True,
            "grounded_evidence": ev_df,
        })

    # ------------------------------------------------------------------
    # Canonical Conflict 4: CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT
    # ------------------------------------------------------------------
    overloaded_ids = list(rg_r.get("overloaded_facility_ids") or [])
    add_cap = float(parsed_add_cap) if parsed_add_cap is not None else None
    add_by_cat = rg_r.get("additional_capacity_by_category") if isinstance(rg_r.get("additional_capacity_by_category"), dict) else {}
    any_cat_deficit = any(_opt_float(v) is not None and float(v) > 0.0 for v in add_by_cat.values())
    e2_blocked = (
        bool(overloaded_ids)
        or (add_cap is not None and add_cap > 0.0)
        or any_cat_deficit
        or rg_r.get("e2sfca_status") == "blocked"
    )

    if e2_blocked:
        cats = list(rg_r.get("overloaded_categories") or [])
        if not cats and add_by_cat:
            cats = [str(k) for k, v in add_by_cat.items() if _opt_float(v) is not None and float(v) > 0.0]
        cat_label = " / ".join(cats) if cats else "kindergarten / elderly_care / primary_school"
        ev_cap: dict[str, Any] = {}
        if overloaded_ids:
            ev_cap["overloaded_facility_ids"] = overloaded_ids
        if rg_r.get("deficit_parcel_ids"):
            ev_cap["deficit_parcel_ids"] = list(rg_r["deficit_parcel_ids"])
        if rg_r.get("supply_demand_ratio") is not None:
            ev_cap["supply_demand_ratio"] = _opt_float(rg_r.get("supply_demand_ratio"))
        if parsed_add_cap is not None:
            ev_cap["additional_capacity_needed"] = parsed_add_cap
        if add_by_cat:
            ev_cap["additional_capacity_by_category"] = dict(add_by_cat)

        cap_clause = (
            f"至少补充 {parsed_add_cap} 个学位/床位/服务容量"
            if add_cap is not None and add_cap > 0.0
            else "补足超载设施对应学位/床位配建指标"
        )
        rec_action = (
            f"在基地内刚性增配公共服务设施（{cat_label}），{cap_clause}，并与住宅开发时序同步验收交付。"
        )
        disciplines = ["statutory_zoning_reviewer", "renewal_governance_reviewer"]
        conflict_obj = {
            "code": "CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT",
            "title_zh": "住宅开发增量人口与周边公服 E2SFCA 承载超载冲突",
            "severity": "medium",
            "disciplines": disciplines,
            "evidence": ev_cap,
            "recommended_action": rec_action,
            "suggested_tool": "solve_facility_supply_demand_e2sfca",
            "forbids_locked_condition_tampering": True,
        }
        conflicts.append(conflict_obj)
        actions.append({
            "severity": "medium",
            "source_code": conflict_obj["code"],
            "disciplines": disciplines,
            "action_zh": rec_action,
            "suggested_tool": "solve_facility_supply_demand_e2sfca",
            "forbids_locked_condition_tampering": True,
            "grounded_evidence": ev_cap,
        })

    # Include standalone discipline findings not already represented by a canonical cross-discipline conflict
    covered_codes = {
        "UNDERGROUND_ERODED_GREEN_RATIO",
        "PROFORMA_INFEASIBLE_UNDER_LOCKED_FAR",
        "OFFSITE_SUNLIGHT_WORSENED",
        "WIND_VENTILATION_BLOCKED",
        "FACILITY_CAPACITY_DEFICIT",
    }
    for rep in discipline_reports:
        did = str(rep.get("discipline_id") or "")
        for f in rep.get("findings") or []:
            if not isinstance(f, dict):
                continue
            fcode = str(f.get("code") or "")
            fsev = str(f.get("severity") or "warning").lower()
            if fcode in covered_codes or fsev not in ("blocked", "warning", "high", "medium"):
                continue
            sev_norm = "high" if fsev in ("blocked", "high") else "medium"
            actions.append({
                "severity": sev_norm,
                "source_code": fcode,
                "disciplines": [did],
                "action_zh": str(f.get("message") or fcode),
                "suggested_tool": None,
                "forbids_locked_condition_tampering": True,
                "grounded_evidence": {},
            })

    # Sort remediation actions deterministically (high -> medium -> low, then source_code)
    sev_rank = {"high": 0, "medium": 1, "low": 2}
    actions.sort(key=lambda a: (sev_rank.get(a["severity"], 9), a["source_code"]))
    prioritized_actions = [
        {"priority": idx, **act}
        for idx, act in enumerate(actions, start=1)
    ]

    # ------------------------------------------------------------------
    # Verdict & Status Determination
    # ------------------------------------------------------------------
    conflict_codes = [c["code"] for c in conflicts]
    all_statuses = [str(r.get("status") or "insufficient_data") for r in discipline_reports]
    evaluated_reports = [r for r in discipline_reports if str(r.get("status") or "insufficient_data") != "insufficient_data"]
    unevaluated_ids = [
        str(r.get("discipline_id"))
        for r in discipline_reports
        if str(r.get("status") or "insufficient_data") == "insufficient_data"
    ]
    any_partial_insuff = any(bool(r.get("has_partial_insufficient_data")) for r in discipline_reports)

    statutory_blocked = str(st_rep.get("status") or "") == "blocked"
    engineering_blocked = str(ti_rep.get("status") or "") == "blocked"
    has_high_redline_conflict = any(code in HIGH_SEVERITY_REDLINE_CONFLICTS for code in conflict_codes)

    if not evaluated_reports and not conflicts:
        status = "insufficient_data"
        overall_verdict = "conditional_revision"
        reason_code = "INSUFFICIENT_REVIEW_INPUTS"
    elif statutory_blocked or engineering_blocked or has_high_redline_conflict:
        status = "blocked"
        overall_verdict = "rejected_redline_conflict"
        reason_code = "CROSS_DISCIPLINE_REDLINE_CONFLICT" if conflicts else "DISCIPLINE_REDLINE_BLOCKED"
    elif (
        bool(conflicts)
        or any_partial_insuff
        or any(s in ("warning", "blocked") for s in all_statuses)
    ):
        status = "warning"
        overall_verdict = "conditional_revision"
        reason_code = "CONDITIONAL_REVISION_REQUIRED"
    else:
        status = "ok"
        overall_verdict = "approved_with_notes"
        reason_code = "OK"

    executive_summary, verifier5_audit = _build_verifier5_executive_summary(
        overall_verdict=overall_verdict,
        status=status,
        conflict_codes=conflict_codes,
        grounded_metrics=grounded_metrics,
        units=metric_units,
    )

    all_missing: list[str] = []
    for rep in discipline_reports:
        all_missing.extend(rep.get("missing_inputs") or [])

    return {
        "status": status,
        "overall_verdict": overall_verdict,
        "reason_code": reason_code,
        "cross_discipline_conflicts": conflicts,
        "conflict_codes": conflict_codes,
        "prioritized_remediation_actions": prioritized_actions,
        "executive_summary": executive_summary,
        "verifier5_audit": verifier5_audit,
        "summary": {
            "total_disciplines": len(discipline_reports),
            "evaluated_disciplines": len(evaluated_reports),
            "ok_count": sum(1 for s in all_statuses if s == "ok"),
            "warning_count": sum(1 for s in all_statuses if s == "warning"),
            "blocked_count": sum(1 for s in all_statuses if s == "blocked"),
            "insufficient_data_count": sum(1 for s in all_statuses if s == "insufficient_data"),
            "conflict_count": len(conflicts),
            "high_severity_conflict_count": sum(1 for c in conflicts if c["severity"] == "high"),
            "unevaluated_disciplines": unevaluated_ids,
        },
        "missing_inputs": _dedup_list(all_missing),
    }


# ---------------------------------------------------------------------------
# DuckDB Persistence: DisciplinaryReviewStore (<project_dir>/harness-proposals.duckdb)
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
    """Strictly validate list_boards limit: reject bool, non-int floats, NaN/Inf, non-ASCII digits, <= 0."""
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
        if not s or len(s) > 18 or not (s.isascii() and s.isdigit()):
            raise StoreError("INVALID_LIMIT", status_code=400)
        iv = int(s)
    else:
        raise StoreError("INVALID_LIMIT", status_code=400)
    if iv <= 0:
        raise StoreError("INVALID_LIMIT", status_code=400)
    return min(100, iv)


def _init_joint_review_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS disciplinary_review_boards (
            project_id VARCHAR NOT NULL,
            board_id VARCHAR NOT NULL,
            parcel_ref VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            overall_verdict VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            operator_rev VARCHAR NOT NULL,
            analysis_crs VARCHAR,
            conflict_count INTEGER NOT NULL,
            boundary_revision VARCHAR,
            project_version BIGINT,
            note VARCHAR,
            request_json VARCHAR NOT NULL,
            result_json VARCHAR NOT NULL,
            result_digest VARCHAR NOT NULL,
            seq_no BIGINT NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, board_id)
        )
    """)


class DisciplinaryReviewStore:
    """Persists L6-F 4-discipline joint review boards strictly inside
    `<project_dir>/harness-proposals.duckdb` (`disciplinary_review_boards`).

    All read methods (`get_board`, `list_boards`, `get_latest_board`) strictly guard on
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
            "board_id": row[1],
            "parcel_ref": row[2],
            "title": row[3],
            "status": row[4],
            "overall_verdict": row[5],
            "reason_code": row[6],
            "operator_rev": row[7],
            "analysis_crs": row[8],
            "conflict_count": int(row[9]),
            "boundary_revision": row[10],
            "project_version": row[11],
            "note": row[12],
            "result": _safe_json_dict(row[13]),
            "result_digest": row[14],
            "created_at": row[15],
        }

    @staticmethod
    def _row_to_detail(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "board_id": row[1],
            "parcel_ref": row[2],
            "title": row[3],
            "status": row[4],
            "overall_verdict": row[5],
            "reason_code": row[6],
            "operator_rev": row[7],
            "analysis_crs": row[8],
            "conflict_count": int(row[9]),
            "boundary_revision": row[10],
            "project_version": row[11],
            "note": row[12],
            "request": _safe_json_dict(row[13]),
            "result": _safe_json_dict(row[14]),
            "result_digest": row[15],
            "created_at": row[16],
        }

    def save_board(
        self,
        *,
        request_payload: dict[str, Any],
        result: dict[str, Any],
        board_id: str | None = None,
        parcel_ref: str | None = None,
        title: str | None = None,
        boundary_revision: str | None = None,
        project_version: int | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(request_payload, dict):
            raise StoreError("INVALID_REQUEST_PAYLOAD", status_code=400)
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

        clean_board_id = (
            _check_ref(board_id, "INVALID_BOARD_ID")
            if board_id is not None
            else f"jrb_{uuid4().hex[:12]}"
        )
        raw_parcel = parcel_ref if parcel_ref is not None else result.get("parcel_ref") or "parcel_1"
        if not isinstance(raw_parcel, str) or not raw_parcel.strip():
            raise StoreError("INVALID_PARCEL_REF", status_code=400)
        clean_parcel_ref = _check_ref(raw_parcel.strip(), "INVALID_PARCEL_REF")

        raw_title = title if title is not None else request_payload.get("title")
        clean_title = (
            str(raw_title).strip()[:120] if raw_title is not None else ""
        ) or f"四专业规划联合会审（{clean_parcel_ref}）"

        status = str(result.get("overall_status") or result.get("status") or "insufficient_data")[:32]
        overall_verdict = str(result.get("overall_verdict") or "conditional_revision")[:48]
        reason_code = str(result.get("reason_code") or "")[:64]
        op_rev = str(result.get("operator_rev") or JOINT_REVIEW_REV)[:48]
        raw_crs = result.get("analysis_crs")
        clean_crs = str(raw_crs).strip()[:64] if raw_crs is not None and str(raw_crs).strip() else None
        raw_conflicts = result.get("cross_discipline_conflicts")
        conflict_count = len(raw_conflicts) if isinstance(raw_conflicts, list) else 0
        clean_note = (str(note).strip()[:500] or None) if note is not None else None

        req_json = _encode(request_payload)
        res_json = _encode(result)
        res_digest = _digest(result)
        now = _now_iso()

        with _DB_LOCK:
            path = _db_path(self.folder)
            self.folder.mkdir(parents=True, exist_ok=True)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_joint_review_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    seq_row = db.execute(
                        "SELECT COALESCE(MAX(seq_no), 0) + 1 FROM disciplinary_review_boards WHERE project_id = ?",
                        [self.project_id],
                    ).fetchone()
                    next_seq = int(seq_row[0]) if seq_row and seq_row[0] is not None else 1
                    db.execute(
                        """
                        INSERT INTO disciplinary_review_boards(
                            project_id, board_id, parcel_ref, title, status, overall_verdict,
                            reason_code, operator_rev, analysis_crs, conflict_count,
                            boundary_revision, project_version, note,
                            request_json, result_json, result_digest, seq_no, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            clean_board_id,
                            clean_parcel_ref,
                            clean_title,
                            status,
                            overall_verdict,
                            reason_code,
                            op_rev,
                            clean_crs,
                            conflict_count,
                            boundary_revision,
                            project_version,
                            clean_note,
                            req_json,
                            res_json,
                            res_digest,
                            next_seq,
                            now,
                        ],
                    )
                    db.execute("COMMIT")
                except duckdb.ConstraintException as exc:
                    _safe_rollback(db)
                    raise StoreError("DUPLICATE_BOARD_ID", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "project_id": self.project_id,
            "board_id": clean_board_id,
            "parcel_ref": clean_parcel_ref,
            "title": clean_title,
            "status": status,
            "overall_verdict": overall_verdict,
            "reason_code": reason_code,
            "operator_rev": op_rev,
            "conflict_count": conflict_count,
            "result_digest": res_digest,
            "created_at": now,
        }

    def get_board(self, board_id: str) -> dict[str, Any] | None:
        clean_id = _check_ref(board_id, "INVALID_BOARD_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "disciplinary_review_boards"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, board_id, parcel_ref, title, status, overall_verdict,
                           reason_code, operator_rev, analysis_crs, conflict_count,
                           boundary_revision, project_version, note,
                           request_json, result_json, result_digest, created_at
                    FROM disciplinary_review_boards
                    WHERE project_id = ? AND board_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                return None if row is None else self._row_to_detail(row)

    def list_boards(
        self,
        *,
        parcel_ref: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        cap = _parse_store_limit(limit)
        clean_parcel = _check_ref(parcel_ref, "INVALID_PARCEL_REF") if parcel_ref is not None else None
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "disciplinary_review_boards"):
                    return []
                if clean_parcel is not None:
                    rows = db.execute(
                        """
                        SELECT project_id, board_id, parcel_ref, title, status, overall_verdict,
                               reason_code, operator_rev, analysis_crs, conflict_count,
                               boundary_revision, project_version, note,
                               result_json, result_digest, created_at
                        FROM disciplinary_review_boards
                        WHERE project_id = ? AND parcel_ref = ?
                        ORDER BY created_at DESC, seq_no DESC, board_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, clean_parcel, cap],
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT project_id, board_id, parcel_ref, title, status, overall_verdict,
                               reason_code, operator_rev, analysis_crs, conflict_count,
                               boundary_revision, project_version, note,
                               result_json, result_digest, created_at
                        FROM disciplinary_review_boards
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, board_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, cap],
                    ).fetchall()
                return [self._row_to_summary(row) for row in rows]

    def get_latest_board(self, *, parcel_ref: str | None = None) -> dict[str, Any] | None:
        clean_parcel = _check_ref(parcel_ref, "INVALID_PARCEL_REF") if parcel_ref is not None else None
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "disciplinary_review_boards"):
                    return None
                if clean_parcel is not None:
                    row = db.execute(
                        """
                        SELECT project_id, board_id, parcel_ref, title, status, overall_verdict,
                               reason_code, operator_rev, analysis_crs, conflict_count,
                               boundary_revision, project_version, note,
                               request_json, result_json, result_digest, created_at
                        FROM disciplinary_review_boards
                        WHERE project_id = ? AND parcel_ref = ?
                        ORDER BY created_at DESC, seq_no DESC, board_id DESC
                        LIMIT 1
                        """,
                        [self.project_id, clean_parcel],
                    ).fetchone()
                else:
                    row = db.execute(
                        """
                        SELECT project_id, board_id, parcel_ref, title, status, overall_verdict,
                               reason_code, operator_rev, analysis_crs, conflict_count,
                               boundary_revision, project_version, note,
                               request_json, result_json, result_digest, created_at
                        FROM disciplinary_review_boards
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, board_id DESC
                        LIMIT 1
                        """,
                        [self.project_id],
                    ).fetchone()
                return None if row is None else self._row_to_detail(row)


# ---------------------------------------------------------------------------
# Public Orchestrator Entrypoint: 4 Parallel Isolated Specialist Reviewers
# ---------------------------------------------------------------------------
def run_disciplinary_joint_review(
    *,
    parcel_ref: str = "parcel_1",
    parcel_geometry: dict[str, Any] | None = None,
    buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
    context_buildings: list[dict[str, Any]] | dict[str, Any] | None = None,
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None,
    planning_conditions: dict[str, Any] | None = None,
    underground_params: dict[str, Any] | None = None,
    wind_params: dict[str, Any] | None = None,
    proforma_params: dict[str, Any] | None = None,
    ownership_parcels: list[dict[str, Any]] | None = None,
    e2sfca_params: dict[str, Any] | None = None,
    precomputed_receipts: dict[str, Any] | None = None,
    project_dir: Path | str | None = None,
    project_id: str | None = None,
    board_id: str | None = None,
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
    persist: bool = False,
) -> dict[str, Any]:
    """Execute all 4 isolated specialist Planning Institute reviewers concurrently via
    `ThreadPoolExecutor(max_workers=4)`, run Chief-Planner cross-discipline conflict
    arbitration, and optionally persist the board to `harness-proposals.duckdb`."""
    if not isinstance(parcel_ref, str) or not parcel_ref.strip():
        raise ValueError("parcel_ref 必须为非空字符串。")
    clean_parcel_ref = _check_ref(parcel_ref.strip(), "INVALID_PARCEL_REF")
    if not isinstance(persist, bool):
        raise ValueError("persist 必须为布尔值。")
    if precomputed_receipts is not None and not isinstance(precomputed_receipts, dict):
        raise ValueError("precomputed_receipts 必须为字典或空。")
    if planning_conditions is not None and not isinstance(planning_conditions, dict):
        raise ValueError("planning_conditions 必须为字典或空。")
    if underground_params is not None and not isinstance(underground_params, dict):
        raise ValueError("underground_params 必须为字典或空。")
    if wind_params is not None and not isinstance(wind_params, dict):
        raise ValueError("wind_params 必须为字典或空。")
    if proforma_params is not None and not isinstance(proforma_params, dict):
        raise ValueError("proforma_params 必须为字典或空。")
    if e2sfca_params is not None and not isinstance(e2sfca_params, dict):
        raise ValueError("e2sfca_params 必须为字典或空。")
    if ownership_parcels is not None and not isinstance(ownership_parcels, (list, tuple)):
        raise ValueError("ownership_parcels 必须为列表或空。")
    if persist and (project_dir is None or not project_id):
        raise ValueError("persist=True 时必须同时提供 project_dir 与 project_id。")

    norm_crs = _normalize_analysis_crs(analysis_crs)
    resolved_board_id = (
        _check_ref(board_id, "INVALID_BOARD_ID") if board_id is not None else f"jrb_{uuid4().hex[:12]}"
    )

    buildings_list = _normalize_records(buildings, "buildings")
    context_list = _normalize_records(context_buildings, "context_buildings")
    roads_list = _normalize_records(abutting_roads, "abutting_roads")

    # Resolve L6-A human-locked planning conditions ONCE (strictly read-only)
    effective_cond, lock_meta = resolve_effective_planning_conditions(
        project_dir,
        project_id,
        planning_conditions,
    )

    # Pre-project parcel/buildings/roads once on a unified metric plane
    geom_metrics = _extract_building_items_with_metrics(
        parcel_geometry=parcel_geometry,
        buildings_list=buildings_list,
        abutting_roads_list=roads_list,
        crs=crs,
        norm_crs=norm_crs,
    )

    pre_map = precomputed_receipts or {}
    pre_statutory = pre_map.get("statutory")
    pre_morphology = pre_map.get("morphology") if "morphology" in pre_map else pre_map.get("urban_design")
    pre_transport = pre_map.get("transport_infra")
    pre_renewal = pre_map.get("renewal_governance")

    # Execute ALL 4 isolated specialist reviewers concurrently (strictly read-only)
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="l6f_review") as pool:
        futures = {
            "statutory_zoning_reviewer": pool.submit(
                _run_statutory_zoning_reviewer,
                parcel_ref=clean_parcel_ref,
                parcel_geometry=parcel_geometry,
                buildings_list=buildings_list,
                context_buildings_list=context_list,
                effective_cond=effective_cond,
                lock_meta=lock_meta,
                geom_metrics=geom_metrics,
                precomputed=pre_statutory,
                project_dir=project_dir,
                project_id=project_id,
                norm_crs=norm_crs,
            ),
            "urban_design_critic_reviewer": pool.submit(
                _run_urban_design_critic_reviewer,
                parcel_ref=clean_parcel_ref,
                parcel_geometry=parcel_geometry,
                buildings_list=buildings_list,
                abutting_roads_list=roads_list,
                effective_cond=effective_cond,
                lock_meta=lock_meta,
                geom_metrics=geom_metrics,
                precomputed=pre_morphology,
                crs=crs,
                norm_crs=norm_crs,
            ),
            "transport_infra_reviewer": pool.submit(
                _run_transport_infra_reviewer,
                parcel_ref=clean_parcel_ref,
                parcel_geometry=parcel_geometry,
                buildings_list=buildings_list,
                context_buildings_list=context_list,
                effective_cond=effective_cond,
                lock_meta=lock_meta,
                geom_metrics=geom_metrics,
                underground_params=underground_params,
                wind_params=wind_params,
                precomputed=pre_transport,
                project_dir=project_dir,
                project_id=project_id,
                crs=crs,
                norm_crs=norm_crs,
            ),
            "renewal_governance_reviewer": pool.submit(
                _run_renewal_governance_reviewer,
                parcel_ref=clean_parcel_ref,
                effective_cond=effective_cond,
                lock_meta=lock_meta,
                proforma_params=proforma_params,
                ownership_parcels=ownership_parcels,
                e2sfca_params=e2sfca_params,
                precomputed=pre_renewal,
                project_dir=project_dir,
                project_id=project_id,
                norm_crs=norm_crs,
            ),
        }
        raw_reports: list[dict[str, Any]] = []
        for did in DISCIPLINE_IDS:
            try:
                raw_reports.append(futures[did].result())
            except Exception as exc:
                if _is_security_or_store_error(exc):
                    raise
                raw_reports.append(_build_discipline_error_report(did, exc, clean_parcel_ref))

    overlay_features: list[dict[str, Any]] = []
    clean_reports: list[dict[str, Any]] = []
    for rep in raw_reports:
        feats = rep.pop("overlay_features", [])
        if feats:
            overlay_features.extend(feats)
        clean_reports.append(rep)

    arbitration = chief_planner_arbitration(clean_reports)

    result: dict[str, Any] = {
        "operator_rev": JOINT_REVIEW_REV,
        "board_id": resolved_board_id,
        "parcel_ref": clean_parcel_ref,
        "execution_mode": "parallel_4_disciplines",
        "max_workers": 4,
        "analysis_crs": geom_metrics["analysis_crs"] or norm_crs,
        "status": arbitration["status"],
        "overall_status": arbitration["status"],
        "overall_verdict": arbitration["overall_verdict"],
        "reason_code": arbitration["reason_code"],
        "locked_conditions_meta": lock_meta,
        "discipline_reports": clean_reports,
        "discipline_statuses": {r["discipline_id"]: r["status"] for r in clean_reports},
        "cross_discipline_conflicts": arbitration["cross_discipline_conflicts"],
        "conflict_codes": arbitration["conflict_codes"],
        "prioritized_remediation_actions": arbitration["prioritized_remediation_actions"],
        "executive_summary": arbitration["executive_summary"],
        "verifier5_audit": arbitration["verifier5_audit"],
        "summary": arbitration["summary"],
        "missing_inputs": arbitration["missing_inputs"],
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "persisted": False,
        "persistence": None,
        "disclaimer": LEGAL_DISCLAIMER,
    }

    if persist:
        assert project_dir is not None and project_id is not None
        store = DisciplinaryReviewStore(project_dir, project_id)
        request_summary = {
            "parcel_ref": clean_parcel_ref,
            "has_parcel_geometry": parcel_geometry is not None,
            "building_count": len(buildings_list),
            "context_building_count": len(context_list),
            "abutting_road_count": len(roads_list),
            "has_underground_params": underground_params is not None,
            "has_wind_params": wind_params is not None,
            "has_proforma_params": proforma_params is not None,
            "has_ownership_parcels": ownership_parcels is not None,
            "has_e2sfca_params": e2sfca_params is not None,
            "crs": crs,
            "analysis_crs": norm_crs or "auto",
        }
        saved = store.save_board(
            board_id=resolved_board_id,
            parcel_ref=clean_parcel_ref,
            request_payload=request_summary,
            result=result,
        )
        result["persisted"] = True
        result["persistence"] = saved

    return result
