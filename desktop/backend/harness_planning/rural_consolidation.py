"""Comprehensive Rural Land Consolidation, Natural Hazard Avoidance & Elastic Rural Facilities (L6-B).

Extends L4 `rural_village.py` (preserving 100% backward compatibility on `solve_rural_village_plan`) with:
1. `analyze_farmland_consolidation`: Before/after farmland patch fragmentation (`patch_count`,
   `mean_patch_ha`, `largest_patch_ratio_pct`, area-weighted perimeter-to-area `compaction_index`),
   irrigation/tractor-road (`灌排机耕道`) proximity coverage (`<= 250m`; strictly `None` /
   `insufficient_data` when road/canal geometries are absent), and quality-grade weighted
   requisition-compensation balance (`sum(supp_area * grade_coeff) >= sum(occ_area * grade_coeff)`).
2. `evaluate_homestead_reclamation`: Hollow-village idle homestead reclamation yield (`[0.60, 0.95]`),
   transferable construction-land quota (`增减挂钩结余指标`), and rural industry point-supply
   (`点状供地`) quota overflow check.
3. `check_rural_hazard_avoidance`: Hard redline avoidance against flood inundation (`山洪淹没线`),
   buffered geohazard zones (`滑坡/泥石流隐患区` + safety buffer), and `>25°` steep slopes. Overlap
   `> 0.1 m²` returns `status="blocked"`, `reason_code="HAZARD_ZONE_INTRUSION"` with exact red
   conflict intersection polygons (`layer="hazard_zone_intrusion"`) in `overlay_geojson`. Missing
   hazard layers strictly return `status="insufficient_data"` (`MISSING_HAZARD_LAYERS`).
4. `evaluate_elastic_rural_facilities`: Differentiated aging & seasonal-migration rural service
   standards: high-aging villages (`elderly_65_plus_pct >= 20%`) mandate village-level `clinic` and
   `elderly_canteen`/`daycare`; villages within `<= 3.0 km` of township center enable township sharing
   (`township_shared_eligible=True`) for `primary_school` & `cultural_hall`; water, sewage, and
   visitor parking capacities are sized against `design_peak_population`.
5. `solve_rural_consolidation` + `RuralConsolidationStore`: Unified metric-plane orchestrator and
   isolated DuckDB persistence (`rural_consolidation_plans` inside `<project_dir>/harness-proposals.duckdb`,
   strictly `read_only=True` + `_table_exists_ro` on reads, ZERO writes to `workspace.duckdb`).
"""
from __future__ import annotations

from contextlib import closing
from decimal import Decimal
import json
import math
from pathlib import Path
from typing import Any
from uuid import uuid4

import duckdb
from shapely import STRtree, make_valid
from shapely.ops import unary_union
from shapely.prepared import prep

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _now_iso,
    _num,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_planning.conditions_ledger import _safe_rollback, _table_exists_ro
from desktop.backend.harness_r0.spatial import _Plane
from desktop.backend.harness_sp1.store import (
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

RURAL_CONSOLIDATION_REV = "l6b-rural-consolidation.v1"
HAZARD_OVERLAP_TOLERANCE_M2 = 0.1
RECLAMATION_YIELD_MIN = 0.60
RECLAMATION_YIELD_MAX = 0.95
DEFAULT_RECLAMATION_YIELD_RATIO = 0.80
DEFAULT_TRACTOR_ACCESS_RADIUS_M = 250.0
DEFAULT_GEOHAZARD_BUFFER_M = 30.0
HIGH_AGING_THRESHOLD_PCT = 20.0
TOWNSHIP_SHARED_MAX_KM = 3.0

# Rural seasonal/elastic engineering sizing norms (SL 687 / GB 50013 rural water & sewage range)
DEFAULT_WATER_L_PER_CAPITA_DAY = 120.0
DEFAULT_SEWAGE_DISCHARGE_COEFF = 0.80
DEFAULT_PARKING_SPACES_PER_100_PEAK = 5.0

_POLY_KINDS = ("Polygon", "MultiPolygon")
_LINE_OR_POLY_KINDS = ("LineString", "MultiLineString", "Polygon", "MultiPolygon")
_ALL_HAZARD_KINDS = (
    "Point",
    "MultiPoint",
    "LineString",
    "MultiLineString",
    "Polygon",
    "MultiPolygon",
)


def _ensure_valid(geom: Any) -> Any:
    """Repair invalid intermediate Shapely geometries via make_valid."""
    if geom is None or geom.is_empty:
        return geom
    if not geom.is_valid:
        return make_valid(geom)
    return geom


def _normalize_analysis_crs(analysis_crs: Any) -> str | None:
    """Normalize None / blank / 'auto' (case-insensitive) -> None; reject non-string values."""
    if analysis_crs is None:
        return None
    if not isinstance(analysis_crs, str):
        raise ValueError("analysis_crs 必须为字符串或空。")
    cleaned = analysis_crs.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return cleaned


def _extract_polygonal(geom: Any) -> Any | None:
    """Return only valid polygonal (2D) parts with positive area, or None if empty."""
    geom = _ensure_valid(geom)
    if geom is None or geom.is_empty:
        return None
    polys = [p for p in _iter_polygons(geom) if float(p.area) > 0.0]
    if not polys:
        return None
    return _ensure_valid(unary_union(polys)) if len(polys) > 1 else polys[0]


def _iter_polygons(geom: Any) -> list[Any]:
    """Explode a Polygon/MultiPolygon/GeometryCollection into non-empty Polygon parts."""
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


def _iter_non_polygonal(geom: Any) -> list[Any]:
    """Explode Point/MultiPoint/LineString/MultiLineString/GeometryCollection into atomic Point/LineString parts."""
    if geom is None or geom.is_empty:
        return []
    gtype = geom.geom_type
    if gtype in ("Point", "LineString"):
        return [geom]
    if gtype in ("MultiPoint", "MultiLineString", "GeometryCollection"):
        out: list[Any] = []
        for sub in geom.geoms:
            out.extend(_iter_non_polygonal(sub))
        return out
    return []


def _covered_area_with_prep(target_geom: Any, access_zone: Any, prep_access: Any) -> float:
    """Compute area of target_geom inside access_zone using prepared geometry contains/disjoint fast-paths."""
    if target_geom is None or target_geom.is_empty or access_zone is None or access_zone.is_empty:
        return 0.0
    covered = 0.0
    for poly in _iter_polygons(target_geom):
        poly_area = float(poly.area)
        if poly_area <= 0.0:
            continue
        if prep_access.contains(poly):
            covered += poly_area
        elif prep_access.disjoint(poly):
            continue
        else:
            inter = _extract_polygonal(poly.intersection(access_zone))
            if inter is not None and float(inter.area) > 0.0:
                covered += float(inter.area)
    return covered


def _parse_optional_population(val: Any) -> float | None:
    """Parse optional population: None/blank -> None; bool/NaN/inf/non-numeric -> ValueError."""
    if val is None:
        return None
    if isinstance(val, bool):
        raise ValueError("permanent_population 必须为有限数值，不能为布尔值。")
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            fv = float(s)
        except ValueError as exc:
            raise ValueError(f"permanent_population 数值格式无效: {val!r}") from exc
    elif isinstance(val, (int, float, Decimal)):
        fv = float(val)
    else:
        raise ValueError("permanent_population 必须为有限数值或空。")
    if not math.isfinite(fv):
        raise ValueError("permanent_population 必须为有限数值。")
    return fv


def _fmt_deficit(val: float) -> str:
    return f"{val:.4f}" if abs(val) < 0.01 else f"{val:.2f}"


def _extract_layer_geoms(raw: Any, *, allowed_kinds: tuple[str, ...]) -> list[Any]:
    """Extract valid 2D Shapely geometries from GeoJSON, FeatureCollection, or `{geometry}` dicts."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        out: list[Any] = []
        for item in raw:
            out.extend(_extract_layer_geoms(item, allowed_kinds=allowed_kinds))
        return out
    if isinstance(raw, dict):
        if raw.get("type") == "FeatureCollection":
            feats = raw.get("features")
            if not isinstance(feats, (list, tuple)):
                raise ValueError("INVALID_FEATURE_COLLECTION")
            out = []
            for feat in feats:
                out.extend(_extract_layer_geoms(feat, allowed_kinds=allowed_kinds))
            return out
        if raw.get("type") != "Feature" and "geometry" in raw:
            if raw["geometry"] is None:
                return []
            return extract_geometries(raw["geometry"], allowed_kinds=allowed_kinds)
        return extract_geometries(raw, allowed_kinds=allowed_kinds)
    raise ValueError("INVALID_GEOMETRY")


def _extract_item_geom(item: dict[str, Any], *, allowed_kinds: tuple[str, ...] = _POLY_KINDS) -> Any | None:
    """Extract a single unioned geometry from an item dict (or bare GeoJSON Feature/Geometry)."""
    if "geometry" in item:
        raw_g = item.get("geometry")
        if raw_g is None:
            return None
        geoms = extract_geometries(raw_g, allowed_kinds=allowed_kinds)
    elif item.get("type") in ("Feature", "FeatureCollection", *_ALL_HAZARD_KINDS):
        geoms = extract_geometries(item, allowed_kinds=allowed_kinds)
    else:
        return None
    if not geoms:
        return None
    return _ensure_valid(unary_union(geoms)) if len(geoms) > 1 else geoms[0]


def _validate_positive_float(val: Any, name: str) -> float:
    if not _num(val) or float(val) <= 0.0:
        raise ValueError(f"{name} 必须为正有限数值。")
    return float(val)


def _validate_non_negative_float(val: Any, name: str) -> float:
    if not _num(val) or float(val) < 0.0:
        raise ValueError(f"{name} 必须为非负有限数值。")
    return float(val)


def _dedup_list(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _compute_patch_metrics(projected_patches: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Compute farmland contiguity & area-weighted perimeter-to-area compaction metrics."""
    polys: list[Any] = []
    grade_area_num = 0.0
    grade_area_den = 0.0
    all_have_grade = bool(projected_patches)

    for patch in projected_patches:
        pg = patch.get("proj_geom")
        if pg is None or pg.is_empty:
            continue
        sub_polys = _iter_polygons(pg)
        polys.extend(sub_polys)
        grade = patch.get("quality_grade_coeff")
        if grade is not None:
            p_area = float(pg.area)
            grade_area_num += p_area * float(grade)
            grade_area_den += p_area
        else:
            all_have_grade = False

    if not polys:
        return None

    areas = [float(p.area) for p in polys if float(p.area) > 0.0]
    if not areas:
        return None
    total_area = sum(areas)
    total_perimeter = sum(float(p.length) for p in polys if float(p.area) > 0.0)
    patch_count = len(areas)
    max_area = max(areas)

    # Area-weighted perimeter-to-area ratio: sum(A_i * (P_i / A_i)) / sum(A_i) == sum(P_i) / sum(A_i)
    # Lower values indicate larger, more compact consolidated farmland blocks.
    compaction_index = total_perimeter / total_area

    # Area-weighted Polsby-Popper isoperimetric compactness in (0, 1] (higher = more regular/compact)
    pp_num = 0.0
    for p in polys:
        a = float(p.area)
        perim = float(p.length)
        if a > 0.0 and perim > 0.0:
            pp_num += a * min(1.0, (4.0 * math.pi * a) / (perim * perim))
    isoperimetric_compactness = pp_num / total_area

    mean_grade = round(grade_area_num / grade_area_den, 4) if (all_have_grade and grade_area_den > 0.0) else None

    return {
        "patch_count": patch_count,
        "total_area_m2": round(total_area, 2),
        "total_area_ha": round(total_area / 10_000.0, 4),
        "mean_patch_ha": round((total_area / patch_count) / 10_000.0, 4),
        "largest_patch_ha": round(max_area / 10_000.0, 4),
        "largest_patch_ratio_pct": round((max_area / total_area) * 100.0, 2),
        "total_perimeter_m": round(total_perimeter, 2),
        "compaction_index": round(compaction_index, 6),
        "isoperimetric_compactness": round(isoperimetric_compactness, 4),
        "weighted_mean_quality_grade": mean_grade,
    }


def _parse_farmland_patches(raw_patches: list[dict[str, Any]] | None, *, prefix: str) -> list[dict[str, Any]]:
    if raw_patches is None:
        return []
    if not isinstance(raw_patches, (list, tuple)):
        raise ValueError(f"{prefix} 必须为列表或空。")
    parsed: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_patches):
        if not isinstance(item, dict):
            raise ValueError(f"{prefix} 第 {idx + 1} 项必须为对象字典。")
        wgs_geom = _extract_item_geom(item, allowed_kinds=_POLY_KINDS)
        if wgs_geom is None:
            continue
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        raw_grade = item.get("quality_grade_coeff")
        if raw_grade is None or raw_grade == "":
            raw_grade = props.get("quality_grade_coeff")
        grade: float | None = None
        if raw_grade is not None and raw_grade != "":
            grade = _validate_positive_float(raw_grade, f"{prefix}[{idx}].quality_grade_coeff")
        pid = str(
            item.get("id") or item.get("patch_id") or props.get("id") or props.get("patch_id") or f"{prefix}_{idx + 1}"
        ).strip()[:80]
        parsed.append({
            "id": pid,
            "quality_grade_coeff": grade,
            "wgs_geom": wgs_geom,
            "proj_geom": None,
        })
    return parsed


def _evaluate_farmland_records(
    records: list[dict[str, Any]] | None,
    *,
    field_name: str,
    plane: _Plane | None,
) -> tuple[float | None, float | None, list[str]]:
    """Aggregate unrounded raw and quality-grade weighted farmland areas without fabricating missing values."""
    if records is None:
        return None, None, [field_name]
    if not isinstance(records, (list, tuple)):
        raise ValueError(f"{field_name} 必须为列表。")
    raw_total = 0.0
    weighted_total = 0.0
    missing: list[str] = []
    has_missing_grade = False
    has_missing_area = False

    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise ValueError(f"{field_name}[{idx}] 必须为对象字典。")
        props = rec.get("properties") if isinstance(rec.get("properties"), dict) else {}
        raw_area = rec.get("area_m2")
        if raw_area is None or raw_area == "":
            raw_area = props.get("area_m2")
        area_val: float | None = None
        if raw_area is not None and raw_area != "":
            area_val = _validate_non_negative_float(raw_area, f"{field_name}[{idx}].area_m2")
        elif plane is not None:
            g = _extract_item_geom(rec, allowed_kinds=_POLY_KINDS)
            if g is not None:
                area_val = float(plane.project(g).area)
        if area_val is None:
            has_missing_area = True
            missing.append(f"{field_name}.area_m2")
            continue
        raw_total += area_val

        raw_grade = rec.get("quality_grade_coeff")
        if raw_grade is None or raw_grade == "":
            raw_grade = props.get("quality_grade_coeff")
        if raw_grade is None or raw_grade == "":
            has_missing_grade = True
            missing.append(f"{field_name}.quality_grade_coeff")
            continue
        grade_val = _validate_positive_float(raw_grade, f"{field_name}[{idx}].quality_grade_coeff")
        weighted_total += area_val * grade_val

    if has_missing_area:
        return None, None, _dedup_list(missing)
    if has_missing_grade:
        return raw_total, None, _dedup_list(missing)
    return raw_total, weighted_total, []


def analyze_farmland_consolidation(
    *,
    existing_farmland_patches: list[dict[str, Any]] | None = None,
    consolidated_farmland_patches: list[dict[str, Any]] | None = None,
    agri_roads_or_canals: Any = None,
    occupied_farmland_records: list[dict[str, Any]] | None = None,
    supplemented_farmland_records: list[dict[str, Any]] | None = None,
    tractor_access_radius_m: float = DEFAULT_TRACTOR_ACCESS_RADIUS_M,
    analysis_crs: str | None = None,
    plane: _Plane | None = None,
) -> dict[str, Any]:
    """Analyze farmland patch contiguity, irrigation/tractor-road proximity, and quality-grade balance."""
    radius_m = _validate_positive_float(tractor_access_radius_m, "tractor_access_radius_m")
    norm_crs = _normalize_analysis_crs(analysis_crs)

    parsed_existing = _parse_farmland_patches(existing_farmland_patches, prefix="existing_farmland")
    parsed_consolidated = _parse_farmland_patches(consolidated_farmland_patches, prefix="consolidated_farmland")
    road_wgs_list = _extract_layer_geoms(agri_roads_or_canals, allowed_kinds=_LINE_OR_POLY_KINDS)

    record_wgs: list[Any] = []
    for rec_list in (occupied_farmland_records, supplemented_farmland_records):
        if isinstance(rec_list, (list, tuple)):
            for rec in rec_list:
                if isinstance(rec, dict):
                    g = _extract_item_geom(rec, allowed_kinds=_POLY_KINDS)
                    if g is not None:
                        record_wgs.append(g)

    geom_pool: list[Any] = [
        *(p["wgs_geom"] for p in parsed_existing),
        *(p["wgs_geom"] for p in parsed_consolidated),
        *road_wgs_list,
        *record_wgs,
    ]
    if plane is None and geom_pool:
        plane = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=norm_crs)
    crs_str = plane.dst.to_string() if plane is not None else None

    overlay_features: list[dict[str, Any]] = []

    if plane is not None:
        for p in parsed_existing:
            p["proj_geom"] = plane.project(p["wgs_geom"])
            gj = safe_geojson_output(plane, p["proj_geom"])
            if gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": gj,
                    "properties": {
                        "layer": "existing_farmland",
                        "patch_id": p["id"],
                        "area_m2": round(float(p["proj_geom"].area), 2),
                        "quality_grade_coeff": p["quality_grade_coeff"],
                    },
                })
        for p in parsed_consolidated:
            p["proj_geom"] = plane.project(p["wgs_geom"])
            gj = safe_geojson_output(plane, p["proj_geom"])
            if gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": gj,
                    "properties": {
                        "layer": "consolidated_farmland",
                        "patch_id": p["id"],
                        "area_m2": round(float(p["proj_geom"].area), 2),
                        "quality_grade_coeff": p["quality_grade_coeff"],
                    },
                })

    missing_inputs: list[str] = []
    violations: list[dict[str, Any]] = []

    before_metrics = _compute_patch_metrics(parsed_existing)
    after_metrics = _compute_patch_metrics(parsed_consolidated)

    if before_metrics is None and after_metrics is None:
        missing_inputs.append("farmland_patches")

    consolidation_delta: dict[str, Any] | None = None
    if before_metrics is not None and after_metrics is not None:
        patch_delta = after_metrics["patch_count"] - before_metrics["patch_count"]
        mean_ha_delta = round(after_metrics["mean_patch_ha"] - before_metrics["mean_patch_ha"], 4)
        lpr_delta = round(
            after_metrics["largest_patch_ratio_pct"] - before_metrics["largest_patch_ratio_pct"],
            2,
        )
        comp_delta = round(after_metrics["compaction_index"] - before_metrics["compaction_index"], 6)
        consolidation_delta = {
            "patch_count_delta": patch_delta,
            "mean_patch_ha_delta": mean_ha_delta,
            "largest_patch_ratio_delta_pct": lpr_delta,
            "compaction_index_delta": comp_delta,
            "contiguity_improved": bool(
                patch_delta < 0 or mean_ha_delta > 1e-6 or comp_delta < -1e-6
            ),
        }

    # Irrigation & tractor-road proximity coverage (<= tractor_access_radius_m)
    target_patches = parsed_consolidated if parsed_consolidated else parsed_existing
    target_union = (
        _extract_polygonal(unary_union([p["proj_geom"] for p in target_patches if p["proj_geom"] is not None]))
        if target_patches and plane is not None
        else None
    )
    target_area = float(target_union.area) if target_union is not None else None

    if not road_wgs_list or plane is None:
        missing_inputs.append("agri_roads_or_canals")
        tractor_access: dict[str, Any] = {
            "status": "insufficient_data",
            "reason_code": "MISSING_AGRI_ROADS_OR_CANALS",
            "access_radius_m": radius_m,
            "coverage_ratio_pct": None,
            "before_coverage_ratio_pct": None,
            "covered_area_m2": None,
            "uncovered_area_m2": None,
            "total_farmland_area_m2": round(target_area, 2) if target_area is not None else None,
        }
    elif target_union is None or target_area is None or target_area <= 0.0:
        tractor_access = {
            "status": "insufficient_data",
            "reason_code": "MISSING_FARMLAND_PATCHES",
            "access_radius_m": radius_m,
            "coverage_ratio_pct": None,
            "before_coverage_ratio_pct": None,
            "covered_area_m2": None,
            "uncovered_area_m2": None,
            "total_farmland_area_m2": None,
        }
    else:
        road_proj_list = [_ensure_valid(plane.project(g)) for g in road_wgs_list]
        for idx, rg in enumerate(road_proj_list):
            gj = safe_geojson_output(plane, rg)
            if gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": gj,
                    "properties": {
                        "layer": "agri_roads_or_canals",
                        "index": idx + 1,
                    },
                })
        road_union = _ensure_valid(unary_union(road_proj_list) if len(road_proj_list) > 1 else road_proj_list[0])
        access_zone = _extract_polygonal(road_union.buffer(radius_m))
        prep_access = prep(access_zone) if access_zone is not None else None
        covered_area = (
            _covered_area_with_prep(target_union, access_zone, prep_access)
            if prep_access is not None
            else 0.0
        )
        cov_pct = round(min(100.0, (covered_area / target_area) * 100.0), 2)
        uncovered_area = round(max(0.0, target_area - covered_area), 2)

        before_cov_pct: float | None = None
        if parsed_existing and parsed_consolidated:
            ex_union = _extract_polygonal(
                unary_union([p["proj_geom"] for p in parsed_existing if p["proj_geom"] is not None])
            )
            if ex_union is not None and ex_union.area > 0.0 and prep_access is not None:
                ex_covered = _covered_area_with_prep(ex_union, access_zone, prep_access)
                before_cov_pct = round(min(100.0, (ex_covered / float(ex_union.area)) * 100.0), 2)

        tractor_access = {
            "status": "ok",
            "reason_code": "OK",
            "access_radius_m": radius_m,
            "coverage_ratio_pct": cov_pct,
            "before_coverage_ratio_pct": before_cov_pct,
            "covered_area_m2": round(covered_area, 2),
            "uncovered_area_m2": uncovered_area,
            "total_farmland_area_m2": round(target_area, 2),
        }

    # Quality-grade weighted farmland requisition-compensation balance
    raw_occ_f, weighted_occ_f, occ_missing = _evaluate_farmland_records(
        occupied_farmland_records, field_name="occupied_farmland_records", plane=plane
    )
    raw_supp_f, weighted_supp_f, supp_missing = _evaluate_farmland_records(
        supplemented_farmland_records, field_name="supplemented_farmland_records", plane=plane
    )
    qb_missing = _dedup_list(occ_missing + supp_missing)
    missing_inputs.extend(qb_missing)

    raw_occ = round(raw_occ_f, 2) if raw_occ_f is not None else None
    raw_supp = round(raw_supp_f, 2) if raw_supp_f is not None else None
    weighted_occ = round(weighted_occ_f, 4) if weighted_occ_f is not None else None
    weighted_supp = round(weighted_supp_f, 4) if weighted_supp_f is not None else None
    raw_net = round(raw_supp_f - raw_occ_f, 2) if (raw_occ_f is not None and raw_supp_f is not None) else None
    weighted_net = (
        round(weighted_supp_f - weighted_occ_f, 4)
        if (weighted_occ_f is not None and weighted_supp_f is not None)
        else None
    )

    if weighted_occ_f is None or weighted_supp_f is None:
        quality_balance: dict[str, Any] = {
            "status": "insufficient_data",
            "reason_code": "MISSING_QUALITY_BALANCE_RECORDS",
            "raw_occupied_m2": raw_occ,
            "raw_supplemented_m2": raw_supp,
            "raw_net_balance_m2": raw_net,
            "weighted_occupied_m2": weighted_occ,
            "weighted_supplemented_m2": weighted_supp,
            "weighted_net_balance_m2": weighted_net,
            "missing_inputs": qb_missing,
        }
    elif weighted_supp_f < weighted_occ_f - 1e-6:
        deficit_raw = weighted_occ_f - weighted_supp_f
        deficit = round(deficit_raw, 4)
        fmt = ".4f" if deficit_raw < 0.01 else ".2f"
        v = {
            "code": "FARMLAND_QUALITY_BALANCE_DEFICIT",
            "weighted_occupied_m2": weighted_occ,
            "weighted_supplemented_m2": weighted_supp,
            "weighted_deficit_m2": deficit,
            "message": (
                f"耕地质量等别占补不平衡：补充耕地加权当量 {weighted_supp_f:{fmt}} m² "
                f"< 占用耕地加权当量 {weighted_occ_f:{fmt}} m²（缺口 {deficit_raw:{fmt}} m²）。"
            ),
        }
        violations.append(v)
        quality_balance = {
            "status": "blocked",
            "reason_code": "FARMLAND_QUALITY_BALANCE_DEFICIT",
            "raw_occupied_m2": raw_occ,
            "raw_supplemented_m2": raw_supp,
            "raw_net_balance_m2": raw_net,
            "weighted_occupied_m2": weighted_occ,
            "weighted_supplemented_m2": weighted_supp,
            "weighted_net_balance_m2": weighted_net,
            "missing_inputs": [],
        }
    else:
        quality_balance = {
            "status": "ok",
            "reason_code": "OK",
            "raw_occupied_m2": raw_occ,
            "raw_supplemented_m2": raw_supp,
            "raw_net_balance_m2": raw_net,
            "weighted_occupied_m2": weighted_occ,
            "weighted_supplemented_m2": weighted_supp,
            "weighted_net_balance_m2": weighted_net,
            "missing_inputs": [],
        }

    missing_inputs = _dedup_list(missing_inputs)

    if violations:
        status = "blocked"
        reason_code = "FARMLAND_QUALITY_BALANCE_DEFICIT"
    elif missing_inputs:
        status = "insufficient_data"
        if missing_inputs == ["agri_roads_or_canals"]:
            reason_code = "MISSING_AGRI_ROADS_OR_CANALS"
        elif quality_balance["status"] == "insufficient_data" and tractor_access["status"] == "ok":
            reason_code = "MISSING_QUALITY_BALANCE_RECORDS"
        else:
            reason_code = "INSUFFICIENT_FARMLAND_INPUTS"
    else:
        status = "ok"
        reason_code = "OK"

    return {
        "analysis_crs": crs_str,
        "status": status,
        "reason_code": reason_code,
        "before": before_metrics,
        "after": after_metrics,
        "consolidation_delta": consolidation_delta,
        "tractor_access": tractor_access,
        "quality_balance": quality_balance,
        "missing_inputs": missing_inputs,
        "violations": violations,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
    }


def evaluate_homestead_reclamation(
    *,
    idle_homesteads: list[dict[str, Any]] | None = None,
    reclamation_yield_ratio: float = DEFAULT_RECLAMATION_YIELD_RATIO,
    point_supply_allocations: list[dict[str, Any]] | None = None,
    village_self_retained_quota_m2: float = 0.0,
    analysis_crs: str | None = None,
    plane: _Plane | None = None,
) -> dict[str, Any]:
    """Evaluate hollow-village idle homestead reclamation, transferable quota & point-supply balance."""
    norm_crs = _normalize_analysis_crs(analysis_crs)
    if not _num(reclamation_yield_ratio):
        raise ValueError("reclamation_yield_ratio 必须为有限数值。")
    yield_ratio = float(reclamation_yield_ratio)
    if not (RECLAMATION_YIELD_MIN <= yield_ratio <= RECLAMATION_YIELD_MAX):
        raise ValueError(
            f"reclamation_yield_ratio 须在 [{RECLAMATION_YIELD_MIN:.2f}, {RECLAMATION_YIELD_MAX:.2f}] 范围内。"
        )
    retained_m2 = _validate_non_negative_float(
        village_self_retained_quota_m2, "village_self_retained_quota_m2"
    )

    if idle_homesteads is not None and not isinstance(idle_homesteads, (list, tuple)):
        raise ValueError("idle_homesteads 必须为列表或空。")
    if point_supply_allocations is not None and not isinstance(point_supply_allocations, (list, tuple)):
        raise ValueError("point_supply_allocations 必须为列表或空。")

    raw_idle_list = list(idle_homesteads) if idle_homesteads is not None else []
    raw_ps_list = list(point_supply_allocations or [])

    geom_pool: list[Any] = []
    idle_geoms: list[Any | None] = []
    ps_geoms: list[Any | None] = []

    for idx, item in enumerate(raw_idle_list):
        if not isinstance(item, dict):
            raise ValueError(f"idle_homesteads[{idx}] 必须为对象字典。")
        g = _extract_item_geom(item, allowed_kinds=_POLY_KINDS)
        idle_geoms.append(g)
        if g is not None:
            geom_pool.append(g)

    for idx, item in enumerate(raw_ps_list):
        if not isinstance(item, dict):
            raise ValueError(f"point_supply_allocations[{idx}] 必须为对象字典。")
        g = _extract_item_geom(item, allowed_kinds=_POLY_KINDS)
        ps_geoms.append(g)
        if g is not None:
            geom_pool.append(g)

    if plane is None and geom_pool:
        plane = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=norm_crs)
    crs_str = plane.dst.to_string() if plane is not None else None

    overlay_features: list[dict[str, Any]] = []
    missing_inputs: list[str] = []
    violations: list[dict[str, Any]] = []

    # Parse point supply allocations first so we always report requested quota accurately
    ps_items: list[dict[str, Any]] = []
    ps_total_raw = 0.0
    ps_missing_area = False
    for idx, (item, wgs_g) in enumerate(zip(raw_ps_list, ps_geoms)):
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        pid = str(item.get("id") or props.get("id") or f"ps_{idx + 1}").strip()[:80]
        name = str(item.get("name") or props.get("name") or pid).strip()[:120]
        proj_g = plane.project(wgs_g) if (plane is not None and wgs_g is not None) else None
        geom_area = round(float(proj_g.area), 2) if proj_g is not None else None

        raw_area = item.get("area_m2")
        if raw_area is None or raw_area == "":
            raw_area = props.get("area_m2")
        if raw_area is not None and raw_area != "":
            area_m2 = _validate_non_negative_float(raw_area, f"point_supply_allocations[{idx}].area_m2")
        elif proj_g is not None:
            area_m2 = float(proj_g.area)
        else:
            ps_missing_area = True
            missing_inputs.append("point_supply_allocations.area_m2")
            area_m2 = None

        if area_m2 is not None:
            ps_total_raw += area_m2

        ps_items.append({
            "id": pid,
            "name": name,
            "area_m2": round(area_m2, 2) if area_m2 is not None else None,
            "geometry_area_m2": geom_area,
        })
        if plane is not None and proj_g is not None:
            gj = safe_geojson_output(plane, proj_g)
            if gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": gj,
                    "properties": {
                        "layer": "point_supply_allocation",
                        "id": pid,
                        "name": name,
                        "area_m2": round(area_m2, 2) if area_m2 is not None else geom_area,
                    },
                })

    ps_total_m2 = None if ps_missing_area else round(ps_total_raw, 2)

    if idle_homesteads is None:
        missing_inputs.insert(0, "idle_homesteads")
        return {
            "analysis_crs": crs_str,
            "status": "insufficient_data",
            "reason_code": "MISSING_IDLE_HOMESTEADS",
            "reclamation_yield_ratio": yield_ratio,
            "idle_homestead_count": 0,
            "total_idle_area_m2": None,
            "reclaimed_farmland_m2": None,
            "village_self_retained_quota_m2": round(retained_m2, 2),
            "transferable_quota_m2": None,
            "point_supply_count": len(ps_items),
            "point_supply_total_m2": ps_total_m2,
            "remaining_quota_m2": None,
            "overflow_m2": None,
            "idle_homestead_items": [],
            "point_supply_items": ps_items,
            "missing_inputs": _dedup_list(missing_inputs),
            "violations": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        }

    idle_items: list[dict[str, Any]] = []
    idle_total_raw = 0.0
    idle_missing_area = False
    for idx, (item, wgs_g) in enumerate(zip(raw_idle_list, idle_geoms)):
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        hid = str(
            item.get("id") or item.get("homestead_id") or props.get("id") or props.get("homestead_id") or f"ih_{idx + 1}"
        ).strip()[:80]
        proj_g = plane.project(wgs_g) if (plane is not None and wgs_g is not None) else None
        geom_area = round(float(proj_g.area), 2) if proj_g is not None else None

        raw_area = item.get("area_m2")
        if raw_area is None or raw_area == "":
            raw_area = props.get("area_m2")
        if raw_area is not None and raw_area != "":
            area_m2 = _validate_non_negative_float(raw_area, f"idle_homesteads[{idx}].area_m2")
        elif proj_g is not None:
            area_m2 = float(proj_g.area)
        else:
            idle_missing_area = True
            missing_inputs.append("idle_homesteads.area_m2")
            area_m2 = None

        if area_m2 is not None:
            idle_total_raw += area_m2

        idle_items.append({
            "id": hid,
            "area_m2": round(area_m2, 2) if area_m2 is not None else None,
            "geometry_area_m2": geom_area,
        })
        if plane is not None and proj_g is not None:
            gj = safe_geojson_output(plane, proj_g)
            if gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": gj,
                    "properties": {
                        "layer": "idle_homestead",
                        "id": hid,
                        "area_m2": round(area_m2, 2) if area_m2 is not None else geom_area,
                    },
                })

    missing_inputs = _dedup_list(missing_inputs)
    if idle_missing_area or ps_missing_area:
        return {
            "analysis_crs": crs_str,
            "status": "insufficient_data",
            "reason_code": "MISSING_RECLAMATION_AREAS",
            "reclamation_yield_ratio": yield_ratio,
            "idle_homestead_count": len(idle_items),
            "total_idle_area_m2": None if idle_missing_area else round(idle_total_raw, 2),
            "reclaimed_farmland_m2": None,
            "village_self_retained_quota_m2": round(retained_m2, 2),
            "transferable_quota_m2": None,
            "point_supply_count": len(ps_items),
            "point_supply_total_m2": ps_total_m2,
            "remaining_quota_m2": None,
            "overflow_m2": None,
            "idle_homestead_items": idle_items,
            "point_supply_items": ps_items,
            "missing_inputs": missing_inputs,
            "violations": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        }

    reclaimed_raw = idle_total_raw * yield_ratio
    transferable_raw = max(0.0, reclaimed_raw - retained_m2)
    total_allocated = retained_m2 + ps_total_raw
    remaining_raw = reclaimed_raw - total_allocated
    total_overflow_raw = max(0.0, total_allocated - reclaimed_raw)

    if retained_m2 > reclaimed_raw + 1e-6:
        self_ov = round(retained_m2 - reclaimed_raw, 2)
        violations.append({
            "code": "SELF_RETAINED_QUOTA_EXCEEDS_RECLAIMED",
            "reclaimed_farmland_m2": round(reclaimed_raw, 2),
            "village_self_retained_quota_m2": round(retained_m2, 2),
            "overflow_m2": self_ov,
            "message": (
                f"村庄自留建新指标 {retained_m2:.2f} m² 超过复垦耕地规模 "
                f"{reclaimed_raw:.2f} m²（超额 {self_ov:.2f} m²）。"
            ),
        })

    if ps_total_raw > transferable_raw + 1e-6:
        ps_ov = round(ps_total_raw - transferable_raw, 2)
        violations.append({
            "code": "POINT_SUPPLY_QUOTA_OVERFLOW",
            "transferable_quota_m2": round(transferable_raw, 2),
            "point_supply_total_m2": round(ps_total_raw, 2),
            "overflow_m2": ps_ov,
            "message": (
                f"乡村产业点状供地总面积 {ps_total_raw:.2f} m² 超过增减挂钩结余指标 "
                f"{transferable_raw:.2f} m²（超额 {ps_ov:.2f} m²）。"
            ),
        })

    if violations:
        overflow_m2 = round(total_overflow_raw, 2)
        status = "blocked"
        reason_code = str(violations[0]["code"])
    else:
        overflow_m2 = 0.0
        status = "ok"
        reason_code = "OK"

    return {
        "analysis_crs": crs_str,
        "status": status,
        "reason_code": reason_code,
        "reclamation_yield_ratio": yield_ratio,
        "idle_homestead_count": len(idle_items),
        "total_idle_area_m2": round(idle_total_raw, 2),
        "reclaimed_farmland_m2": round(reclaimed_raw, 2),
        "village_self_retained_quota_m2": round(retained_m2, 2),
        "transferable_quota_m2": round(transferable_raw, 2),
        "point_supply_count": len(ps_items),
        "point_supply_total_m2": round(ps_total_raw, 2),
        "remaining_quota_m2": round(remaining_raw, 2),
        "overflow_m2": overflow_m2,
        "idle_homestead_items": idle_items,
        "point_supply_items": ps_items,
        "missing_inputs": [],
        "violations": violations,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
    }


def check_rural_hazard_avoidance(
    *,
    proposed_sites: list[dict[str, Any]] | None = None,
    flood_inundation_zones: Any = None,
    geohazard_zones: Any = None,
    geohazard_buffer_m: float = DEFAULT_GEOHAZARD_BUFFER_M,
    steep_slope_gt25_zones: Any = None,
    analysis_crs: str | None = None,
    plane: _Plane | None = None,
) -> dict[str, Any]:
    """Check proposed rural sites against flood inundation, buffered geohazard, and >25° steep slopes."""
    buf_m = _validate_non_negative_float(geohazard_buffer_m, "geohazard_buffer_m")
    norm_crs = _normalize_analysis_crs(analysis_crs)

    if proposed_sites is not None and not isinstance(proposed_sites, (list, tuple)):
        raise ValueError("proposed_sites 必须为列表或空。")

    parsed_sites: list[dict[str, Any]] = []
    unverified_site_ids: list[str] = []
    for idx, item in enumerate(proposed_sites or []):
        if not isinstance(item, dict):
            raise ValueError(f"proposed_sites[{idx}] 必须为对象字典。")
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        sid = str(
            item.get("id") or item.get("site_id") or props.get("id") or props.get("site_id") or f"site_{idx + 1}"
        ).strip()[:80]
        sname = str(item.get("name") or props.get("name") or sid).strip()[:120]
        skind = str(item.get("kind") or props.get("kind") or "rural_site").strip()[:40]
        wgs_g = _extract_item_geom(item, allowed_kinds=_POLY_KINDS)
        if wgs_g is None:
            unverified_site_ids.append(sid)
            continue
        parsed_sites.append({
            "id": sid,
            "name": sname,
            "kind": skind,
            "wgs_geom": wgs_g,
            "proj_geom": None,
        })

    flood_wgs_list = _extract_layer_geoms(flood_inundation_zones, allowed_kinds=_POLY_KINDS)
    geo_wgs_list = _extract_layer_geoms(geohazard_zones, allowed_kinds=_ALL_HAZARD_KINDS)
    steep_wgs_list = _extract_layer_geoms(steep_slope_gt25_zones, allowed_kinds=_POLY_KINDS)

    missing_hazard_layers: list[str] = []
    if not flood_wgs_list:
        missing_hazard_layers.append("flood_inundation_zones")
    if not geo_wgs_list:
        missing_hazard_layers.append("geohazard_zones")
    if not steep_wgs_list:
        missing_hazard_layers.append("steep_slope_gt25_zones")

    geom_pool: list[Any] = [
        *(s["wgs_geom"] for s in parsed_sites),
        *flood_wgs_list,
        *geo_wgs_list,
        *steep_wgs_list,
    ]
    if plane is None and geom_pool:
        plane = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=norm_crs)
    crs_str = plane.dst.to_string() if plane is not None else None

    overlay_features: list[dict[str, Any]] = []
    if plane is not None:
        for s in parsed_sites:
            s["proj_geom"] = _ensure_valid(plane.project(s["wgs_geom"]))
            gj = safe_geojson_output(plane, s["proj_geom"])
            if gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": gj,
                    "properties": {
                        "layer": "proposed_rural_site",
                        "site_id": s["id"],
                        "name": s["name"],
                        "kind": s["kind"],
                        "area_m2": round(float(s["proj_geom"].area), 2),
                    },
                })

    if not parsed_sites:
        site_missing_key = "proposed_sites.geometry" if unverified_site_ids else "proposed_sites"
        site_rc = "MISSING_SITE_GEOMETRY" if unverified_site_ids else "NO_PROPOSED_SITES"
        missing_all = _dedup_list([site_missing_key, *missing_hazard_layers])
        empty_check = lambda rc, extra=None: {  # noqa: E731
            "status": "insufficient_data",
            "reason_code": rc,
            "overlap_area_m2": None,
            "overlap_geojson": None,
            "site_overlaps": [],
            **(extra or {}),
        }
        return {
            "analysis_crs": crs_str,
            "status": "insufficient_data",
            "reason_code": site_rc,
            "checked_site_count": 0,
            "unverified_site_ids": unverified_site_ids,
            "geohazard_buffer_m": buf_m,
            "checks": {
                "flood_inundation": empty_check(site_rc),
                "geohazard": empty_check(site_rc, {"buffer_m": buf_m}),
                "steep_slope_gt25": empty_check(site_rc),
            },
            "missing_inputs": missing_all,
            "violations": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        }

    layer_specs = (
        (
            "flood_inundation",
            "flood_inundation_zones",
            "MISSING_FLOOD_INUNDATION_LAYER",
            "flood_inundation_zone",
            "山洪淹没线",
            flood_wgs_list,
            0.0,
        ),
        (
            "geohazard",
            "geohazard_zones",
            "MISSING_GEOHAZARD_LAYER",
            "geohazard_buffer_zone",
            f"地质灾害隐患区（含 {buf_m:.1f}m 安全缓冲）",
            geo_wgs_list,
            buf_m,
        ),
        (
            "steep_slope_gt25",
            "steep_slope_gt25_zones",
            "MISSING_STEEP_SLOPE_LAYER",
            "steep_slope_gt25_zone",
            "大于25度陡坡限制区",
            steep_wgs_list,
            0.0,
        ),
    )

    checks: dict[str, dict[str, Any]] = {}
    violations: list[dict[str, Any]] = []

    for check_key, _input_name, missing_rc, overlay_layer, zh_label, wgs_list, layer_buf in layer_specs:
        extra = {"buffer_m": buf_m} if check_key == "geohazard" else {}
        if not wgs_list or plane is None:
            checks[check_key] = {
                "status": "insufficient_data",
                "reason_code": missing_rc,
                "overlap_area_m2": None,
                "overlap_geojson": None,
                "site_overlaps": [],
                **extra,
            }
            continue

        proj_parts = [_ensure_valid(plane.project(g)) for g in wgs_list]
        if layer_buf > 0.0:
            buf_polys: list[Any] = []
            for part in proj_parts:
                if part is None or part.is_empty:
                    continue
                b = _ensure_valid(part.buffer(layer_buf))
                buf_polys.extend(sub for sub in _iter_polygons(b) if float(sub.area) > 0.0)
            hazard_poly_union = _extract_polygonal(unary_union(buf_polys)) if buf_polys else None
            hazard_polys = (
                [sub for sub in _iter_polygons(hazard_poly_union) if float(sub.area) > 0.0]
                if hazard_poly_union is not None
                else []
            )
            non_poly_parts: list[Any] = []
        else:
            # Extract polygonal AND non-polygonal (Point/LineString) parts SEPARATELY so zero-buffer
            # mixed Polygon + Point/LineString geohazard layers ALWAYS check BOTH!
            raw_polys = [sub for part in proj_parts for sub in _iter_polygons(part) if float(sub.area) > 0.0]
            hazard_poly_union = _extract_polygonal(unary_union(raw_polys)) if raw_polys else None
            hazard_polys = (
                [sub for sub in _iter_polygons(hazard_poly_union) if float(sub.area) > 0.0]
                if hazard_poly_union is not None
                else []
            )
            non_poly_parts = [sub for part in proj_parts for sub in _iter_non_polygonal(part)]

        if hazard_poly_union is not None:
            hz_gj = safe_geojson_output(plane, hazard_poly_union)
            if hz_gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": hz_gj,
                    "properties": {
                        "layer": overlay_layer,
                        "hazard_type": check_key,
                        **extra,
                    },
                })
        if non_poly_parts:
            np_union = _ensure_valid(unary_union(non_poly_parts)) if len(non_poly_parts) > 1 else non_poly_parts[0]
            np_gj = safe_geojson_output(plane, np_union)
            if np_gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": np_gj,
                    "properties": {
                        "layer": overlay_layer,
                        "hazard_type": check_key,
                        **extra,
                    },
                })

        poly_tree = STRtree(hazard_polys) if hazard_polys else None
        non_poly_tree = STRtree(non_poly_parts) if non_poly_parts else None

        site_overlaps: list[dict[str, Any]] = []
        conflict_polys: list[Any] = []
        direct_geoms: list[Any] = []

        for s in parsed_sites:
            sg = s["proj_geom"]
            # 1. Polygonal hazard overlap check via STRtree index
            if poly_tree is not None:
                cand_idxs = poly_tree.query(sg, predicate="intersects")
                if len(cand_idxs) > 0:
                    cands = [hazard_polys[int(i)] for i in cand_idxs]
                    cand_geom = cands[0] if len(cands) == 1 else _ensure_valid(unary_union(cands))
                    inter = _extract_polygonal(sg.intersection(cand_geom))
                    if inter is not None and float(inter.area) > HAZARD_OVERLAP_TOLERANCE_M2:
                        ov_area = round(float(inter.area), 3)
                        conflict_polys.append(inter)
                        site_overlaps.append({
                            "site_id": s["id"],
                            "site_name": s["name"],
                            "site_kind": s["kind"],
                            "hazard_type": check_key,
                            "overlap_area_m2": ov_area,
                        })
                        violations.append({
                            "code": "HAZARD_ZONE_INTRUSION",
                            "hazard_type": check_key,
                            "site_id": s["id"],
                            "site_name": s["name"],
                            "overlap_area_m2": ov_area,
                            "message": (
                                f"拟建用地 {s['name']}({s['id']}) 侵占{zh_label} {ov_area:.2f} m²，存在重大自然灾害风险。"
                            ),
                        })
                        igj = safe_geojson_output(plane, inter)
                        if igj is not None:
                            overlay_features.append({
                                "type": "Feature",
                                "geometry": igj,
                                "properties": {
                                    "layer": "hazard_zone_intrusion",
                                    "hazard_type": check_key,
                                    "site_id": s["id"],
                                    "site_name": s["name"],
                                    "reason_code": "HAZARD_ZONE_INTRUSION",
                                    "overlap_area_m2": ov_area,
                                },
                            })

            # 2. Non-polygonal (Point/LineString) zero-buffer hazard check via STRtree index
            if non_poly_tree is not None:
                np_idxs = non_poly_tree.query(sg, predicate="intersects")
                if len(np_idxs) > 0:
                    np_cands = [non_poly_parts[int(i)] for i in np_idxs]
                    np_cand_geom = np_cands[0] if len(np_cands) == 1 else _ensure_valid(unary_union(np_cands))
                    hit_geom = _ensure_valid(sg.intersection(np_cand_geom))
                    if hit_geom is not None and not hit_geom.is_empty:
                        direct_geoms.append(hit_geom)
                        site_overlaps.append({
                            "site_id": s["id"],
                            "site_name": s["name"],
                            "site_kind": s["kind"],
                            "hazard_type": check_key,
                            "overlap_area_m2": 0.0,
                        })
                        violations.append({
                            "code": "HAZARD_ZONE_INTRUSION",
                            "hazard_type": check_key,
                            "site_id": s["id"],
                            "site_name": s["name"],
                            "overlap_area_m2": 0.0,
                            "message": (
                                f"拟建用地 {s['name']}({s['id']}) 与{zh_label}点/线要素直接重叠，存在重大自然灾害风险。"
                            ),
                        })
                        igj = safe_geojson_output(plane, hit_geom)
                        if igj is not None:
                            overlay_features.append({
                                "type": "Feature",
                                "geometry": igj,
                                "properties": {
                                    "layer": "hazard_zone_intrusion",
                                    "hazard_type": check_key,
                                    "site_id": s["id"],
                                    "site_name": s["name"],
                                    "reason_code": "HAZARD_ZONE_INTRUSION",
                                    "overlap_area_m2": 0.0,
                                },
                            })

        if conflict_polys or direct_geoms:
            poly_conflict_union = (
                _extract_polygonal(unary_union(conflict_polys)) if conflict_polys else None
            )
            total_ov_area = round(float(poly_conflict_union.area), 3) if poly_conflict_union is not None else 0.0
            all_conflicts = [*conflict_polys, *direct_geoms]
            conflict_union = (
                _ensure_valid(unary_union(all_conflicts)) if len(all_conflicts) > 1 else all_conflicts[0]
            )
            checks[check_key] = {
                "status": "blocked",
                "reason_code": "HAZARD_ZONE_INTRUSION",
                "overlap_area_m2": total_ov_area,
                "overlap_geojson": safe_geojson_output(plane, conflict_union),
                "site_overlaps": site_overlaps,
                **extra,
            }
        else:
            checks[check_key] = {
                "status": "ok",
                "reason_code": "OK",
                "overlap_area_m2": 0.0,
                "overlap_geojson": None,
                "site_overlaps": [],
                **extra,
            }

    all_missing_inputs = _dedup_list([
        *missing_hazard_layers,
        *(["proposed_sites.geometry"] if unverified_site_ids else []),
    ])

    if violations:
        status = "blocked"
        reason_code = "HAZARD_ZONE_INTRUSION"
    elif missing_hazard_layers:
        status = "insufficient_data"
        reason_code = "MISSING_HAZARD_LAYERS"
    elif unverified_site_ids:
        status = "insufficient_data"
        reason_code = "MISSING_SITE_GEOMETRY"
    else:
        status = "ok"
        reason_code = "OK"

    return {
        "analysis_crs": crs_str,
        "status": status,
        "reason_code": reason_code,
        "checked_site_count": len(parsed_sites),
        "unverified_site_ids": unverified_site_ids,
        "geohazard_buffer_m": buf_m,
        "checks": checks,
        "missing_inputs": all_missing_inputs,
        "violations": violations,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
    }


def evaluate_elastic_rural_facilities(
    *,
    permanent_population: int | float | None = None,
    elderly_65_plus_pct: float | None = None,
    holiday_peak_population: int | float | None = None,
    distance_to_township_km: float | None = None,
    provided_facilities: dict[str, Any] | None = None,
    water_l_per_capita_day: float = DEFAULT_WATER_L_PER_CAPITA_DAY,
    sewage_discharge_coeff: float = DEFAULT_SEWAGE_DISCHARGE_COEFF,
    parking_spaces_per_100_peak_pop: float = DEFAULT_PARKING_SPACES_PER_100_PEAK,
) -> dict[str, Any]:
    """Evaluate aging-adaptive, township-shared, and holiday-peak elastic rural service facilities."""
    water_norm = _validate_positive_float(water_l_per_capita_day, "water_l_per_capita_day")
    if not _num(sewage_discharge_coeff) or not (0.0 < float(sewage_discharge_coeff) <= 1.0):
        raise ValueError("sewage_discharge_coeff 须在 (0.0, 1.0] 范围内。")
    sewage_coeff = float(sewage_discharge_coeff)
    parking_norm = _validate_non_negative_float(
        parking_spaces_per_100_peak_pop, "parking_spaces_per_100_peak_pop"
    )

    elderly_raw: float | None = None
    elderly_pct: float | None = None
    if elderly_65_plus_pct is not None and elderly_65_plus_pct != "":
        if not _num(elderly_65_plus_pct) or not (0.0 <= float(elderly_65_plus_pct) <= 100.0):
            raise ValueError("elderly_65_plus_pct 须在 [0.0, 100.0] 范围内。")
        elderly_raw = float(elderly_65_plus_pct)
        elderly_pct = round(elderly_raw, 2)

    holiday_pop: float | None = None
    if holiday_peak_population is not None and holiday_peak_population != "":
        holiday_pop = _validate_non_negative_float(holiday_peak_population, "holiday_peak_population")

    dist_raw: float | None = None
    dist_km: float | None = None
    if distance_to_township_km is not None and distance_to_township_km != "":
        dist_raw = _validate_non_negative_float(distance_to_township_km, "distance_to_township_km")
        dist_km = round(dist_raw, 3)

    if provided_facilities is not None and not isinstance(provided_facilities, dict):
        raise ValueError("provided_facilities 必须为字典或空。")

    is_high_aging = (elderly_raw >= HIGH_AGING_THRESHOLD_PCT) if elderly_raw is not None else None
    township_shared_eligible = (dist_raw <= TOWNSHIP_SHARED_MAX_KM) if dist_raw is not None else None

    perm_pop = _parse_optional_population(permanent_population)
    if perm_pop is None or perm_pop <= 0.0:
        return {
            "status": "insufficient_data",
            "reason_code": "MISSING_PERMANENT_POPULATION",
            "missing_inputs": ["permanent_population"],
            "permanent_population": None,
            "elderly_65_plus_pct": elderly_pct,
            "is_high_aging_village": is_high_aging,
            "holiday_peak_population": int(round(holiday_pop)) if holiday_pop is not None else None,
            "design_peak_population": None,
            "peak_to_permanent_ratio": None,
            "distance_to_township_km": dist_km,
            "township_shared_eligible": township_shared_eligible,
            "aging_care": {
                "status": "insufficient_data",
                "reason_code": "MISSING_PERMANENT_POPULATION",
                "required_village_facilities": [],
                "has_clinic": None,
                "has_elderly_canteen_or_daycare": None,
                "missing_facilities": [],
            },
            "township_service_tier": {
                "status": "insufficient_data",
                "reason_code": "MISSING_PERMANENT_POPULATION",
                "township_shared_eligible": township_shared_eligible,
                "shared_facilities": [],
                "missing_village_facilities": [],
            },
            "seasonal_infrastructure": {
                "status": "insufficient_data",
                "reason_code": "MISSING_PERMANENT_POPULATION",
                "required_water_m3_day": None,
                "supplied_water_m3_day": None,
                "water_deficit_m3_day": None,
                "required_sewage_m3_day": None,
                "supplied_sewage_m3_day": None,
                "sewage_deficit_m3_day": None,
                "required_parking_spaces": None,
                "supplied_parking_spaces": None,
                "parking_deficit_spaces": None,
                "norms": {
                    "water_l_per_capita_day": water_norm,
                    "sewage_discharge_coeff": sewage_coeff,
                    "parking_spaces_per_100_peak_pop": parking_norm,
                },
            },
            "violations": [],
        }

    design_peak_float = max(perm_pop, holiday_pop) if holiday_pop is not None else perm_pop
    design_peak_pop = int(math.ceil(design_peak_float))
    peak_ratio = round(design_peak_float / perm_pop, 3)

    req_water_raw = design_peak_float * (water_norm / 1000.0)
    req_sewage_raw = req_water_raw * sewage_coeff
    req_water = round(req_water_raw, 2)
    req_sewage = round(req_sewage_raw, 2)
    req_parking = max(0, int(math.ceil((design_peak_float * parking_norm) / 100.0 - 1e-9)))

    missing_inputs: list[str] = []
    violations: list[dict[str, Any]] = []

    if provided_facilities is None:
        missing_inputs.append("provided_facilities")
        if elderly_raw is None:
            missing_inputs.append("elderly_65_plus_pct")
        if dist_raw is None:
            missing_inputs.append("distance_to_township_km")
        return {
            "status": "insufficient_data",
            "reason_code": "MISSING_PROVIDED_FACILITIES",
            "missing_inputs": _dedup_list(missing_inputs),
            "permanent_population": int(round(perm_pop)),
            "elderly_65_plus_pct": elderly_pct,
            "is_high_aging_village": is_high_aging,
            "holiday_peak_population": int(round(holiday_pop)) if holiday_pop is not None else None,
            "design_peak_population": design_peak_pop,
            "peak_to_permanent_ratio": peak_ratio,
            "distance_to_township_km": dist_km,
            "township_shared_eligible": township_shared_eligible,
            "aging_care": {
                "status": "insufficient_data",
                "reason_code": "MISSING_PROVIDED_FACILITIES",
                "required_village_facilities": (
                    ["clinic", "elderly_canteen_or_daycare"] if is_high_aging else []
                ),
                "has_clinic": None,
                "has_elderly_canteen_or_daycare": None,
                "missing_facilities": [],
            },
            "township_service_tier": {
                "status": "insufficient_data",
                "reason_code": "MISSING_PROVIDED_FACILITIES",
                "township_shared_eligible": township_shared_eligible,
                "shared_facilities": ["primary_school", "cultural_hall"] if township_shared_eligible else [],
                "missing_village_facilities": [],
            },
            "seasonal_infrastructure": {
                "status": "insufficient_data",
                "reason_code": "MISSING_PROVIDED_FACILITIES",
                "required_water_m3_day": req_water,
                "supplied_water_m3_day": None,
                "water_deficit_m3_day": None,
                "required_sewage_m3_day": req_sewage,
                "supplied_sewage_m3_day": None,
                "sewage_deficit_m3_day": None,
                "required_parking_spaces": req_parking,
                "supplied_parking_spaces": None,
                "parking_deficit_spaces": None,
                "norms": {
                    "water_l_per_capita_day": water_norm,
                    "sewage_discharge_coeff": sewage_coeff,
                    "parking_spaces_per_100_peak_pop": parking_norm,
                },
            },
            "violations": [],
        }

    fac = provided_facilities
    has_clinic = bool(fac.get("clinic") or fac.get("village_clinic"))
    has_elderly_care = bool(
        fac.get("elderly_canteen") or fac.get("daycare") or fac.get("elderly_daycare")
    )
    has_school = bool(fac.get("primary_school"))
    has_cultural = bool(fac.get("cultural_hall") or fac.get("cultural_square"))

    # 1. High-aging care check (elderly_65_plus_pct >= 20%)
    aging_missing: list[str] = []
    if elderly_pct is None:
        missing_inputs.append("elderly_65_plus_pct")
        aging_care: dict[str, Any] = {
            "status": "insufficient_data",
            "reason_code": "MISSING_ELDERLY_RATIO",
            "required_village_facilities": [],
            "has_clinic": has_clinic,
            "has_elderly_canteen_or_daycare": has_elderly_care,
            "missing_facilities": [],
        }
    elif is_high_aging:
        if not has_clinic:
            aging_missing.append("clinic")
        if not has_elderly_care:
            aging_missing.append("elderly_canteen_or_daycare")
        if aging_missing:
            violations.append({
                "code": "AGING_FACILITY_DEFICIT",
                "elderly_65_plus_pct": elderly_pct,
                "missing_facilities": aging_missing,
                "message": (
                    f"深度老龄化村庄（65岁及以上占比 {elderly_pct:.1f}% ≥ 20%）"
                    f"须配置村级卫生室及老年助餐/日间照料设施，缺失：{', '.join(aging_missing)}。"
                ),
            })
            aging_care = {
                "status": "blocked",
                "reason_code": "AGING_FACILITY_DEFICIT",
                "required_village_facilities": ["clinic", "elderly_canteen_or_daycare"],
                "has_clinic": has_clinic,
                "has_elderly_canteen_or_daycare": has_elderly_care,
                "missing_facilities": aging_missing,
            }
        else:
            aging_care = {
                "status": "ok",
                "reason_code": "OK",
                "required_village_facilities": ["clinic", "elderly_canteen_or_daycare"],
                "has_clinic": has_clinic,
                "has_elderly_canteen_or_daycare": has_elderly_care,
                "missing_facilities": [],
            }
    else:
        aging_care = {
            "status": "ok",
            "reason_code": "OK",
            "required_village_facilities": [],
            "has_clinic": has_clinic,
            "has_elderly_canteen_or_daycare": has_elderly_care,
            "missing_facilities": [],
        }

    # 2. Township-sharing service tier (<= 3.0 km enables shared primary_school & cultural_hall)
    local_missing_tier: list[str] = []
    if not has_school:
        local_missing_tier.append("primary_school")
    if not has_cultural:
        local_missing_tier.append("cultural_hall")

    if township_shared_eligible is True:
        township_service_tier: dict[str, Any] = {
            "status": "ok",
            "reason_code": "TOWNSHIP_SHARED_ELIGIBLE",
            "township_shared_eligible": True,
            "shared_facilities": local_missing_tier,
            "missing_village_facilities": [],
        }
    elif township_shared_eligible is False:
        if local_missing_tier:
            dist_disp = f"{dist_raw:.4f}" if (dist_raw - TOWNSHIP_SHARED_MAX_KM) < 0.01 else f"{dist_km:.2f}"
            violations.append({
                "code": "REMOTE_VILLAGE_SERVICE_DEFICIT",
                "distance_to_township_km": dist_km,
                "missing_facilities": local_missing_tier,
                "message": (
                    f"村庄距乡镇中心 {dist_disp} km (> {TOWNSHIP_SHARED_MAX_KM:.1f} km)，"
                    f"不可仅依赖乡镇共享，须落实村级服务设施：{', '.join(local_missing_tier)}。"
                ),
            })
            township_service_tier = {
                "status": "blocked",
                "reason_code": "REMOTE_VILLAGE_SERVICE_DEFICIT",
                "township_shared_eligible": False,
                "shared_facilities": [],
                "missing_village_facilities": local_missing_tier,
            }
        else:
            township_service_tier = {
                "status": "ok",
                "reason_code": "OK",
                "township_shared_eligible": False,
                "shared_facilities": [],
                "missing_village_facilities": [],
            }
    else:
        if local_missing_tier:
            missing_inputs.append("distance_to_township_km")
            township_service_tier = {
                "status": "insufficient_data",
                "reason_code": "MISSING_TOWNSHIP_DISTANCE",
                "township_shared_eligible": None,
                "shared_facilities": [],
                "missing_village_facilities": local_missing_tier,
            }
        else:
            township_service_tier = {
                "status": "ok",
                "reason_code": "OK",
                "township_shared_eligible": None,
                "shared_facilities": [],
                "missing_village_facilities": [],
            }

    # 3. Seasonal holiday-peak infrastructure sizing (water, sewage, parking)
    raw_water = fac.get("water_capacity_m3_day")
    raw_sewage = fac.get("sewage_capacity_m3_day")
    raw_parking = fac.get("parking_spaces")

    sup_water = (
        _validate_non_negative_float(raw_water, "provided_facilities.water_capacity_m3_day")
        if (raw_water is not None and raw_water != "")
        else None
    )
    sup_sewage = (
        _validate_non_negative_float(raw_sewage, "provided_facilities.sewage_capacity_m3_day")
        if (raw_sewage is not None and raw_sewage != "")
        else None
    )
    sup_parking = (
        _validate_non_negative_float(raw_parking, "provided_facilities.parking_spaces")
        if (raw_parking is not None and raw_parking != "")
        else None
    )

    seasonal_violations: list[dict[str, Any]] = []
    seasonal_missing: list[str] = []

    water_deficit: float | None = None
    if sup_water is None:
        seasonal_missing.append("provided_facilities.water_capacity_m3_day")
    elif sup_water < req_water_raw - 1e-6:
        water_deficit_raw = req_water_raw - sup_water
        water_deficit = round(water_deficit_raw, 4) if water_deficit_raw < 0.01 else round(water_deficit_raw, 2)
        w_fmt = ".4f" if water_deficit_raw < 0.01 else ".2f"
        seasonal_violations.append({
            "code": "SEASONAL_WATER_CAPACITY_SHORTFALL",
            "required_m3_day": req_water,
            "supplied_m3_day": round(sup_water, 2),
            "deficit_m3_day": water_deficit,
            "message": (
                f"节假日峰值人口（{design_peak_pop}人）需水 {req_water_raw:{w_fmt}} m³/d，"
                f"现状/规划供水能力仅 {sup_water:{w_fmt}} m³/d（缺口 {_fmt_deficit(water_deficit_raw)} m³/d）。"
            ),
        })
    else:
        water_deficit = 0.0

    sewage_deficit: float | None = None
    if sup_sewage is None:
        seasonal_missing.append("provided_facilities.sewage_capacity_m3_day")
    elif sup_sewage < req_sewage_raw - 1e-6:
        sewage_deficit_raw = req_sewage_raw - sup_sewage
        sewage_deficit = round(sewage_deficit_raw, 4) if sewage_deficit_raw < 0.01 else round(sewage_deficit_raw, 2)
        s_fmt = ".4f" if sewage_deficit_raw < 0.01 else ".2f"
        seasonal_violations.append({
            "code": "SEASONAL_SEWAGE_CAPACITY_SHORTFALL",
            "required_m3_day": req_sewage,
            "supplied_m3_day": round(sup_sewage, 2),
            "deficit_m3_day": sewage_deficit,
            "message": (
                f"节假日峰值人口（{design_peak_pop}人）污水产生量 {req_sewage_raw:{s_fmt}} m³/d，"
                f"污水处理能力仅 {sup_sewage:{s_fmt}} m³/d（缺口 {_fmt_deficit(sewage_deficit_raw)} m³/d）。"
            ),
        })
    else:
        sewage_deficit = 0.0

    sup_parking_usable = int(math.floor(sup_parking + 1e-9)) if sup_parking is not None else None
    parking_deficit: int | None = None
    if sup_parking is None or sup_parking_usable is None:
        seasonal_missing.append("provided_facilities.parking_spaces")
    elif sup_parking < req_parking - 1e-6:
        parking_deficit = max(1, req_parking - sup_parking_usable)
        seasonal_violations.append({
            "code": "SEASONAL_PARKING_CAPACITY_SHORTFALL",
            "required_spaces": req_parking,
            "supplied_spaces": sup_parking_usable,
            "deficit_spaces": parking_deficit,
            "message": (
                f"节假日峰值访客/返乡停车需求 {req_parking} 泊位，"
                f"供给仅 {sup_parking_usable} 泊位（缺口 {parking_deficit} 泊位）。"
            ),
        })
    else:
        parking_deficit = 0

    violations.extend(seasonal_violations)
    missing_inputs.extend(seasonal_missing)

    if seasonal_violations:
        seasonal_status = "blocked"
        seasonal_rc = "SEASONAL_CAPACITY_SHORTFALL"
    elif seasonal_missing:
        seasonal_status = "insufficient_data"
        seasonal_rc = "MISSING_SEASONAL_CAPACITIES"
    else:
        seasonal_status = "ok"
        seasonal_rc = "OK"

    seasonal_infrastructure = {
        "status": seasonal_status,
        "reason_code": seasonal_rc,
        "required_water_m3_day": req_water,
        "supplied_water_m3_day": round(sup_water, 2) if sup_water is not None else None,
        "water_deficit_m3_day": water_deficit,
        "required_sewage_m3_day": req_sewage,
        "supplied_sewage_m3_day": round(sup_sewage, 2) if sup_sewage is not None else None,
        "sewage_deficit_m3_day": sewage_deficit,
        "required_parking_spaces": req_parking,
        "supplied_parking_spaces": sup_parking_usable,
        "parking_deficit_spaces": parking_deficit,
        "norms": {
            "water_l_per_capita_day": water_norm,
            "sewage_discharge_coeff": sewage_coeff,
            "parking_spaces_per_100_peak_pop": parking_norm,
        },
    }

    missing_inputs = _dedup_list(missing_inputs)

    if aging_care["status"] == "blocked":
        overall_status = "blocked"
        reason_code = "AGING_FACILITY_DEFICIT"
    elif seasonal_status == "blocked":
        overall_status = "blocked"
        reason_code = "SEASONAL_CAPACITY_SHORTFALL"
    elif township_service_tier["status"] == "blocked":
        overall_status = "blocked"
        reason_code = "REMOTE_VILLAGE_SERVICE_DEFICIT"
    elif (
        aging_care["status"] == "insufficient_data"
        or township_service_tier["status"] == "insufficient_data"
        or seasonal_status == "insufficient_data"
    ):
        overall_status = "insufficient_data"
        reason_code = "INSUFFICIENT_FACILITY_INPUTS"
    else:
        overall_status = "ok"
        reason_code = "OK"

    return {
        "status": overall_status,
        "reason_code": reason_code,
        "missing_inputs": missing_inputs,
        "permanent_population": int(round(perm_pop)),
        "elderly_65_plus_pct": elderly_pct,
        "is_high_aging_village": is_high_aging,
        "holiday_peak_population": int(round(holiday_pop)) if holiday_pop is not None else None,
        "design_peak_population": design_peak_pop,
        "peak_to_permanent_ratio": peak_ratio,
        "distance_to_township_km": dist_km,
        "township_shared_eligible": township_shared_eligible,
        "aging_care": aging_care,
        "township_service_tier": township_service_tier,
        "seasonal_infrastructure": seasonal_infrastructure,
        "violations": violations,
    }


def solve_rural_consolidation(
    *,
    village_name: str = "未命名村庄",
    existing_farmland_patches: list[dict[str, Any]] | None = None,
    consolidated_farmland_patches: list[dict[str, Any]] | None = None,
    agri_roads_or_canals: Any = None,
    occupied_farmland_records: list[dict[str, Any]] | None = None,
    supplemented_farmland_records: list[dict[str, Any]] | None = None,
    tractor_access_radius_m: float = DEFAULT_TRACTOR_ACCESS_RADIUS_M,
    idle_homesteads: list[dict[str, Any]] | None = None,
    reclamation_yield_ratio: float = DEFAULT_RECLAMATION_YIELD_RATIO,
    point_supply_allocations: list[dict[str, Any]] | None = None,
    village_self_retained_quota_m2: float = 0.0,
    proposed_sites: list[dict[str, Any]] | None = None,
    flood_inundation_zones: Any = None,
    geohazard_zones: Any = None,
    geohazard_buffer_m: float = DEFAULT_GEOHAZARD_BUFFER_M,
    steep_slope_gt25_zones: Any = None,
    permanent_population: int | float | None = None,
    elderly_65_plus_pct: float | None = None,
    holiday_peak_population: int | float | None = None,
    distance_to_township_km: float | None = None,
    provided_facilities: dict[str, Any] | None = None,
    water_l_per_capita_day: float = DEFAULT_WATER_L_PER_CAPITA_DAY,
    sewage_discharge_coeff: float = DEFAULT_SEWAGE_DISCHARGE_COEFF,
    parking_spaces_per_100_peak_pop: float = DEFAULT_PARKING_SPACES_PER_100_PEAK,
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    """Orchestrate all 4 L6-B rural consolidation sub-analyzers on a single unified metric plane."""
    vname = str(village_name or "").strip()[:120] or "未命名村庄"
    norm_crs = _normalize_analysis_crs(analysis_crs)

    # Build one unified metric analysis plane across all spatial inputs
    geom_pool: list[Any] = []
    for raw_list in (
        existing_farmland_patches,
        consolidated_farmland_patches,
        idle_homesteads,
        point_supply_allocations,
        proposed_sites,
        occupied_farmland_records,
        supplemented_farmland_records,
    ):
        if isinstance(raw_list, (list, tuple)):
            for item in raw_list:
                if isinstance(item, dict):
                    g = _extract_item_geom(item, allowed_kinds=_POLY_KINDS)
                    if g is not None:
                        geom_pool.append(g)

    geom_pool.extend(_extract_layer_geoms(agri_roads_or_canals, allowed_kinds=_LINE_OR_POLY_KINDS))
    geom_pool.extend(_extract_layer_geoms(flood_inundation_zones, allowed_kinds=_POLY_KINDS))
    geom_pool.extend(_extract_layer_geoms(geohazard_zones, allowed_kinds=_ALL_HAZARD_KINDS))
    geom_pool.extend(_extract_layer_geoms(steep_slope_gt25_zones, allowed_kinds=_POLY_KINDS))

    plane = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=norm_crs) if geom_pool else None
    crs_str = plane.dst.to_string() if plane is not None else None

    farmland_res = analyze_farmland_consolidation(
        existing_farmland_patches=existing_farmland_patches,
        consolidated_farmland_patches=consolidated_farmland_patches,
        agri_roads_or_canals=agri_roads_or_canals,
        occupied_farmland_records=occupied_farmland_records,
        supplemented_farmland_records=supplemented_farmland_records,
        tractor_access_radius_m=tractor_access_radius_m,
        analysis_crs=norm_crs,
        plane=plane,
    )
    reclamation_res = evaluate_homestead_reclamation(
        idle_homesteads=idle_homesteads,
        reclamation_yield_ratio=reclamation_yield_ratio,
        point_supply_allocations=point_supply_allocations,
        village_self_retained_quota_m2=village_self_retained_quota_m2,
        analysis_crs=norm_crs,
        plane=plane,
    )
    hazard_res = check_rural_hazard_avoidance(
        proposed_sites=proposed_sites,
        flood_inundation_zones=flood_inundation_zones,
        geohazard_zones=geohazard_zones,
        geohazard_buffer_m=geohazard_buffer_m,
        steep_slope_gt25_zones=steep_slope_gt25_zones,
        analysis_crs=norm_crs,
        plane=plane,
    )
    facilities_res = evaluate_elastic_rural_facilities(
        permanent_population=permanent_population,
        elderly_65_plus_pct=elderly_65_plus_pct,
        holiday_peak_population=holiday_peak_population,
        distance_to_township_km=distance_to_township_km,
        provided_facilities=provided_facilities,
        water_l_per_capita_day=water_l_per_capita_day,
        sewage_discharge_coeff=sewage_discharge_coeff,
        parking_spaces_per_100_peak_pop=parking_spaces_per_100_peak_pop,
    )

    # Priority order: life-safety hazards -> farmland quality -> reclamation quota -> elastic facilities
    ordered_subs = (
        ("hazard_avoidance", hazard_res),
        ("farmland_consolidation", farmland_res),
        ("homestead_reclamation", reclamation_res),
        ("elastic_facilities", facilities_res),
    )
    sub_statuses = {
        "farmland_consolidation": farmland_res["status"],
        "homestead_reclamation": reclamation_res["status"],
        "hazard_avoidance": hazard_res["status"],
        "elastic_facilities": facilities_res["status"],
    }

    blocked_subs = [sub for _, sub in ordered_subs if sub["status"] == "blocked"]
    insuff_subs = [sub for _, sub in ordered_subs if sub["status"] == "insufficient_data"]

    if blocked_subs:
        overall_status = "blocked"
        reason_code = str(blocked_subs[0]["reason_code"])
    elif insuff_subs:
        overall_status = "insufficient_data"
        reason_code = str(insuff_subs[0]["reason_code"])
    else:
        overall_status = "ok"
        reason_code = "OK"

    all_violations: list[dict[str, Any]] = []
    all_missing: list[str] = []
    for _, sub in ordered_subs:
        all_violations.extend(sub.get("violations") or [])
        all_missing.extend(sub.get("missing_inputs") or [])

    overlay_features: list[dict[str, Any]] = []
    for sub in (farmland_res, reclamation_res, hazard_res):
        overlay_features.extend((sub.get("overlay_geojson") or {}).get("features") or [])

    return {
        "operator_rev": RURAL_CONSOLIDATION_REV,
        "analysis_crs": crs_str,
        "village_name": vname,
        "status": overall_status,
        "overall_status": overall_status,
        "reason_code": reason_code,
        "sub_statuses": sub_statuses,
        "farmland_consolidation": farmland_res,
        "homestead_reclamation": reclamation_res,
        "hazard_avoidance": hazard_res,
        "elastic_facilities": facilities_res,
        "missing_inputs": _dedup_list(all_missing),
        "violations": all_violations,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


def _init_rural_consolidation_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS rural_consolidation_plans (
            project_id VARCHAR NOT NULL,
            plan_id VARCHAR NOT NULL,
            village_name VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            operator_rev VARCHAR NOT NULL,
            analysis_crs VARCHAR,
            boundary_revision VARCHAR,
            project_version BIGINT,
            note VARCHAR,
            request_json VARCHAR NOT NULL,
            result_json VARCHAR NOT NULL,
            result_digest VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, plan_id)
        )
    """)


class RuralConsolidationStore:
    """Persists L6-B rural consolidation plans strictly in <project_dir>/harness-proposals.duckdb.

    Read methods (`list_plans`, `get_plan`) open DuckDB with strictly `read_only=True` and guard
    table existence with `_table_exists_ro`, guaranteeing 0-byte immutability on reads.
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_summary(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "plan_id": row[1],
            "village_name": row[2],
            "status": row[3],
            "reason_code": row[4],
            "operator_rev": row[5],
            "analysis_crs": row[6],
            "boundary_revision": row[7],
            "project_version": row[8],
            "note": row[9],
            "result": json.loads(row[10]),
            "result_digest": row[11],
            "created_at": row[12],
        }

    def save_plan(
        self,
        *,
        request_payload: dict[str, Any],
        result: dict[str, Any],
        plan_id: str | None = None,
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

        clean_plan_id = _check_ref(plan_id, "INVALID_PLAN_ID") if plan_id is not None else f"rcp_{uuid4().hex[:12]}"
        now = _now_iso()
        vname = str(result.get("village_name") or request_payload.get("village_name") or "未命名村庄")[:120]
        status = str(result.get("overall_status") or result.get("status") or "insufficient_data")[:32]
        reason_code = str(result.get("reason_code") or "")[:64]
        op_rev = str(result.get("operator_rev") or RURAL_CONSOLIDATION_REV)[:48]
        clean_note = (str(note).strip()[:500] or None) if note is not None else None
        req_json = _encode(request_payload)
        res_json = _encode(result)
        res_digest = _digest(result)

        with _DB_LOCK:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_rural_consolidation_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    db.execute(
                        """
                        INSERT INTO rural_consolidation_plans(
                            project_id, plan_id, village_name, status, reason_code, operator_rev,
                            analysis_crs, boundary_revision, project_version, note,
                            request_json, result_json, result_digest, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            clean_plan_id,
                            vname,
                            status,
                            reason_code,
                            op_rev,
                            result.get("analysis_crs"),
                            boundary_revision,
                            project_version,
                            clean_note,
                            req_json,
                            res_json,
                            res_digest,
                            now,
                        ],
                    )
                    db.execute("COMMIT")
                except duckdb.ConstraintException as exc:
                    _safe_rollback(db)
                    raise StoreError("DUPLICATE_PLAN_ID", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "project_id": self.project_id,
            "plan_id": clean_plan_id,
            "village_name": vname,
            "status": status,
            "reason_code": reason_code,
            "operator_rev": op_rev,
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
                if not _table_exists_ro(db, "rural_consolidation_plans"):
                    return []
                rows = db.execute(
                    """
                    SELECT project_id, plan_id, village_name, status, reason_code, operator_rev,
                           analysis_crs, boundary_revision, project_version, note,
                           result_json, result_digest, created_at
                    FROM rural_consolidation_plans
                    WHERE project_id = ?
                    ORDER BY created_at DESC, plan_id DESC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                return [self._row_to_summary(r) for r in rows]

    def get_plan(self, plan_id: str) -> dict[str, Any] | None:
        clean_id = _check_ref(plan_id, "INVALID_PLAN_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "rural_consolidation_plans"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, plan_id, village_name, status, reason_code, operator_rev,
                           analysis_crs, boundary_revision, project_version, note,
                           request_json, result_json, result_digest, created_at
                    FROM rural_consolidation_plans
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
                    "village_name": row[2],
                    "status": row[3],
                    "reason_code": row[4],
                    "operator_rev": row[5],
                    "analysis_crs": row[6],
                    "boundary_revision": row[7],
                    "project_version": row[8],
                    "note": row[9],
                    "request": json.loads(row[10]),
                    "result": json.loads(row[11]),
                    "result_digest": row[12],
                    "created_at": row[13],
                }
