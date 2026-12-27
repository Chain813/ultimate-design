"""L6-D Extension Pack (`pack_urban_health_check`, 5 Schema-Verified Tools) & Read-Only Scorecard.

Registers cleanly into `harness_core/tool_packs` via `build_default_registry(include_extensions=True)`.
When `include_extensions=False`, L5-A base stays strictly 7 packs / 37 tools.
With all extensions loaded (L5-B + L5-C + L6-A + L6-B + L6-C + L6-D), catalog reaches 13 packs / 77 tools.

5 Tools (all `additionalProperties: False`):
1. `evaluate_multimodal_transit_isochrone` (`read_only`, auto in balanced)
2. `evaluate_facility_supply_demand_e2sfca` (`read_only`, auto in balanced)
3. `analyze_diurnal_vitality_tidal` (`read_only`, auto in balanced; Zero-PII guard first)
4. `analyze_historical_morphology_evolution` (`read_only`, auto in balanced)
5. `save_urban_health_check_scorecard` (`proposal_write`, ask in balanced, deny in read_only)

HARD SECURITY & IMMUTABILITY INVARIANTS:
- ZERO tool in this pack (or anywhere in `ToolRegistry`) may lock/edit/unlock
  `planning_conditions_ledger` OR mutate `parcel_ownership_registry`.
- `workspace.duckdb` and `project-materials.duckdb` are strictly READ-ONLY.
- `build_urban_health_scorecard_ro` strictly checks `path.exists()` and opens DuckDB with
  `read_only=True` + `_table_exists_ro`, guaranteeing 0-byte SHA-256 read immutability.
- All mutable scorecards persist strictly inside `<project_dir>/harness-proposals.duckdb`
  (`HealthCheckAssessmentStore(assessment_kind="health_scorecard")`).
"""
from __future__ import annotations

import base64
import binascii
from contextlib import closing
from decimal import Decimal
import json
import logging
import math
from pathlib import Path
from typing import Any

import duckdb
from shapely import force_2d, make_valid
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

from desktop.backend.harness_core.tool_packs import (
    make_receipt_id,
    read_layer_features_ro,
    resolve_boundary_meta_ro,
)
from desktop.backend.harness_core.tool_registry import (
    ToolContext,
    ToolDef,
    ToolPack,
    ToolRegistry,
)
from desktop.backend.harness_health.facility_capacity import (
    CANONICAL_CATEGORIES,
    DEFAULT_DETOUR_FACTOR as E2SFCA_DEFAULT_DETOUR_FACTOR,
    DEFAULT_ELDERLY_BEDS_PER_1000_SENIORS,
    DEFAULT_OVERLOAD_THRESHOLD,
    DEFAULT_SNAP_TOLERANCE_M,
    HealthCheckAssessmentStore,
    solve_facility_supply_demand_e2sfca,
)
from desktop.backend.harness_health.morphology_evolution import (
    MODIFIED_IOU_THRESHOLD,
    PERSISTED_IOU_THRESHOLD,
    MorphologyEpochStore,
    solve_morphology_evolution,
)
from desktop.backend.harness_health.transit_isochrone import (
    DEFAULT_DETOUR_FACTOR as TRANSIT_DEFAULT_DETOUR_FACTOR,
    DEFAULT_MAX_WALK_ACCESS_M,
    DEFAULT_OFFPEAK_DEPARTURE_HHMM,
    DEFAULT_PEAK_DEPARTURE_HHMM,
    DEFAULT_THRESHOLDS_MIN,
    DEFAULT_WALK_SPEED_M_PER_MIN,
    MAX_GTFS_ZIP_BYTES,
    TransitFeedStore,
    solve_multimodal_transit_isochrone,
)
from desktop.backend.harness_health.vitality_tidal import (
    DEFAULT_MIN_ACTIVE_THRESHOLD,
    assert_no_pii_payload,
    solve_vitality_tidal_diagnostics,
)
from desktop.backend.harness_planning import LEGAL_DISCLAIMER
from desktop.backend.harness_planning.conditions_ledger import _table_exists_ro
from desktop.backend.harness_sp1.store import (
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
)

HEALTH_SCORECARD_REV = "l6d-health-scorecard.v1"

logger = logging.getLogger(__name__)

_SCORECARD_DIMENSIONS: tuple[str, ...] = (
    "transit_isochrone",
    "facility_e2sfca",
    "vitality_tidal",
    "morphology_evolution",
)

PACK_URBAN_HEALTH_CHECK = ToolPack(
    pack_id="pack_urban_health_check",
    title="动态城乡体检与时空诊断",
    description=(
        "对标《国土空间规划城市体检评估规程》（2025 版），提供多模式 GTFS/时刻表公交与轨道 15/30/45 分钟等时圈及"
        "800m 轨道覆盖率评估、分龄人口与真实容量（学位/床位/绿地面积）高斯 E2SFCA 公服设施供需匹配、"
        "严格零 PII 脱敏的昼夜人群活力潮汐诊断、多期历史建筑与路网肌理演变（IoU 存留率与粗化倍率）对比，"
        "以及 2025 城市体检综合评分卡归档。"
    ),
    default_loaded_for_modes=(),
)

_POI_CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("kindergarten", ("kindergarten", "幼儿园", "托幼", "学前")),
    ("primary_school", ("primary_school", "primary school", "小学")),
    ("middle_school", ("middle_school", "middle school", "初中", "中学")),
    ("elderly_care", ("elderly_care", "elderly", "养老", "敬老院", "颐养", "托老", "老年")),
    ("community_health", ("community_health", "社区卫生", "卫生服务", "诊所", "医院", "门诊")),
    ("park_green", ("park_green", "公园", "绿地", "广场绿地", "游园")),
)


# ---------------------------------------------------------------------------
# Shared Safe Helpers (GTFS Base64 Guard, Category Mapping, Numeric Coercion)
# ---------------------------------------------------------------------------


def _is_finite_num(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        return False
    return math.isfinite(float(val))


def _opt_float(val: Any, digits: int | None = None) -> float | None:
    if val is None or val == "" or not _is_finite_num(val):
        return None
    fv = float(val)
    return round(fv, digits) if digits is not None else fv


def _opt_int(val: Any) -> int | None:
    if val is None or val == "" or not _is_finite_num(val):
        return None
    return int(round(float(val)))


def _safe_json_dict(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _safe_count_collection(raw: Any) -> int | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    if isinstance(parsed, list):
        return sum(1 for item in parsed if not (isinstance(item, dict) and "geometry" in item and item["geometry"] is None))
    if isinstance(parsed, dict):
        if parsed.get("type") == "FeatureCollection" and isinstance(parsed.get("features"), list):
            return sum(
                1
                for feat in parsed["features"]
                if not (isinstance(feat, dict) and feat.get("geometry") is None)
            )
        if parsed.get("type") == "Feature":
            return 0 if parsed.get("geometry") is None else 1
        if parsed.get("type") in ("Polygon", "MultiPolygon"):
            return 1
    return None


def decode_gtfs_zip_base64(b64_str: str) -> bytes:
    """Bounded, strict base64 decoder for GTFS ZIP payloads (rejects >25 MB with 413, invalid with 400)."""
    if not isinstance(b64_str, str):
        raise StoreError("INVALID_GTFS_BASE64", status_code=400)
    max_b64_chars = ((MAX_GTFS_ZIP_BYTES + 2) // 3) * 4
    # Reject huge payloads immediately before allocating stripped copies
    if len(b64_str) > max_b64_chars + 16384:
        raise StoreError("GTFS_ZIP_TOO_LARGE", status_code=413)
    raw_str = b64_str.strip()
    if not raw_str:
        raise StoreError("INVALID_GTFS_BASE64", status_code=400)
    if raw_str.lower().startswith("data:") and ";base64," in raw_str[:128].lower():
        idx = raw_str.lower().find(";base64,")
        raw_str = raw_str[idx + len(";base64,") :]
    compact = "".join(raw_str.split())
    if not compact:
        raise StoreError("INVALID_GTFS_BASE64", status_code=400)
    if len(compact) > max_b64_chars:
        raise StoreError("GTFS_ZIP_TOO_LARGE", status_code=413)
    try:
        decoded = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise StoreError("INVALID_GTFS_BASE64", status_code=400) from exc
    if not decoded:
        raise StoreError("CORRUPT_GTFS_ZIP", status_code=400)
    if len(decoded) > MAX_GTFS_ZIP_BYTES:
        raise StoreError("GTFS_ZIP_TOO_LARGE", status_code=413)
    return decoded


def map_canonical_facility_category(raw_cat: Any) -> str | None:
    """Map raw workspace POI category string to one of the 6 canonical E2SFCA categories, else None."""
    if not isinstance(raw_cat, str):
        return None
    norm = raw_cat.strip().lower()
    if not norm:
        return None
    if norm in CANONICAL_CATEGORIES:
        return norm
    for canonical, keywords in _POI_CATEGORY_KEYWORDS:
        if any(kw in norm for kw in keywords):
            return canonical
    return None


# ---------------------------------------------------------------------------
# Strictly Read-Only Consolidated Urban Health Check Scorecard Builder
# ---------------------------------------------------------------------------


def _summarize_transit_isochrone_row(
    row: tuple[Any, ...],
    *,
    include_overlay: bool = True,
) -> dict[str, Any]:
    res = _safe_json_dict(row[7])
    out: dict[str, Any] = {
        "assessment_id": str(row[0]),
        "title": str(row[1]),
        "status": str(row[2]),
        "reason_code": str(row[3]),
        "operator_rev": str(row[4]),
        "analysis_crs": row[5],
        "missing_inputs": res.get("missing_inputs") if isinstance(res.get("missing_inputs"), list) else [],
        "network_mode": res.get("network_mode") if isinstance(res.get("network_mode"), str) else None,
        "schedule_mode": res.get("schedule_mode") if isinstance(res.get("schedule_mode"), str) else None,
        "departure_time_hhmm": (
            res.get("departure_time_hhmm") if isinstance(res.get("departure_time_hhmm"), str) else None
        ),
        "peak_departure_hhmm": (
            res.get("peak_departure_hhmm") if isinstance(res.get("peak_departure_hhmm"), str) else None
        ),
        "offpeak_departure_hhmm": (
            res.get("offpeak_departure_hhmm") if isinstance(res.get("offpeak_departure_hhmm"), str) else None
        ),
        "reach_area_45min_km2": _opt_float(res.get("reach_area_45min_km2"), 4),
        "commute_45min_job_or_area_coverage_pct": _opt_float(
            res.get("commute_45min_job_or_area_coverage_pct"), 2
        ),
        "rail_800m_population_or_plot_coverage_pct": _opt_float(
            res.get("rail_800m_population_or_plot_coverage_pct"), 2
        ),
        "rail_stop_count": _opt_int(res.get("rail_stop_count")),
        "peak_vs_offpeak_reach_ratio": _opt_float(res.get("peak_vs_offpeak_reach_ratio"), 4),
        "isochrone_areas_km2": (
            res.get("isochrone_areas_km2") if isinstance(res.get("isochrone_areas_km2"), dict) else {}
        ),
        "peak_isochrone_areas_km2": (
            res.get("peak_isochrone_areas_km2") if isinstance(res.get("peak_isochrone_areas_km2"), dict) else None
        ),
        "offpeak_isochrone_areas_km2": (
            res.get("offpeak_isochrone_areas_km2")
            if isinstance(res.get("offpeak_isochrone_areas_km2"), dict)
            else None
        ),
        "warnings": res.get("warnings") if isinstance(res.get("warnings"), list) else [],
        "disclaimer": str(res.get("disclaimer") or LEGAL_DISCLAIMER),
        "result_digest": str(row[8]),
        "created_at": str(row[9]),
    }
    if include_overlay:
        ov = res.get("overlay_geojson")
        out["overlay_geojson"] = ov if isinstance(ov, dict) else None
    return out


def _summarize_facility_e2sfca_row(
    row: tuple[Any, ...],
    *,
    include_overlay: bool = True,
) -> dict[str, Any]:
    res = _safe_json_dict(row[7])
    ov_ids = res.get("overloaded_facility_ids") if isinstance(res.get("overloaded_facility_ids"), list) else []
    def_ids = res.get("deficit_parcel_ids") if isinstance(res.get("deficit_parcel_ids"), list) else []
    add_cap = res.get("additional_capacity_needed")
    out: dict[str, Any] = {
        "assessment_id": str(row[0]),
        "title": str(row[1]),
        "status": str(row[2]),
        "overall_status": str(res.get("overall_status") or row[2]),
        "reason_code": str(row[3]),
        "operator_rev": str(row[4]),
        "analysis_crs": row[5],
        "network_mode": res.get("network_mode") if isinstance(res.get("network_mode"), str) else None,
        "benchmark_mode": res.get("benchmark_mode") if isinstance(res.get("benchmark_mode"), str) else None,
        "evaluated_categories": (
            res.get("evaluated_categories") if isinstance(res.get("evaluated_categories"), list) else []
        ),
        "categories": res.get("categories") if isinstance(res.get("categories"), dict) else {},
        "supply_demand_ratio": _opt_float(res.get("supply_demand_ratio"), 4),
        "additional_capacity_needed": (
            add_cap if (add_cap is None or _is_finite_num(add_cap)) else None
        ),
        "additional_capacity_by_category": (
            res.get("additional_capacity_by_category")
            if isinstance(res.get("additional_capacity_by_category"), dict)
            else {}
        ),
        "overloaded_facility_ids": ov_ids,
        "deficit_parcel_ids": def_ids,
        "overloaded_facility_count": len(ov_ids),
        "deficit_parcel_count": len(def_ids),
        "violations": res.get("violations") if isinstance(res.get("violations"), list) else [],
        "missing_inputs": res.get("missing_inputs") if isinstance(res.get("missing_inputs"), list) else [],
        "disclaimer": str(res.get("disclaimer") or LEGAL_DISCLAIMER),
        "result_digest": str(row[8]),
        "created_at": str(row[9]),
    }
    if include_overlay:
        ov = res.get("overlay_geojson")
        out["overlay_geojson"] = ov if isinstance(ov, dict) else None
    return out


def _summarize_vitality_tidal_row(
    row: tuple[Any, ...],
    *,
    include_overlay: bool = True,
) -> dict[str, Any]:
    res = _safe_json_dict(row[7])
    dm = res.get("district_metrics") if isinstance(res.get("district_metrics"), dict) else {}
    typ = row[3] if isinstance(row[3], str) and row[3] else (
        res.get("district_typology") if isinstance(res.get("district_typology"), str) else None
    )
    tidal_amp = _opt_float(dm.get("tidal_amplitude_ratio"), 4)
    night_ret = _opt_float(dm.get("night_vitality_retention_pct"), 2)
    entropy = _opt_float(dm.get("diurnal_shannon_entropy"), 4)
    out: dict[str, Any] = {
        "profile_id": str(row[0]),
        "status": str(row[1]),
        "reason_code": str(row[2]),
        "operator_rev": str(row[4]),
        "analysis_crs": row[5],
        "missing_inputs": res.get("missing_inputs") if isinstance(res.get("missing_inputs"), list) else [],
        "district_typology": typ,
        "zone_count": _opt_int(res.get("zone_count")),
        "period_count": _opt_int(res.get("period_count")),
        "observed_periods": res.get("observed_periods") if isinstance(res.get("observed_periods"), list) else [],
        "district_metrics": {
            "tidal_amplitude_ratio": tidal_amp,
            "night_vitality_retention_pct": night_ret,
            "diurnal_shannon_entropy": entropy,
        },
        "tidal_amplitude_ratio": tidal_amp,
        "night_vitality_retention_pct": night_ret,
        "diurnal_shannon_entropy": entropy,
        "zones": res.get("zones") if isinstance(res.get("zones"), list) else [],
        "hollow_night_zone_ids": (
            res.get("hollow_night_zone_ids") if isinstance(res.get("hollow_night_zone_ids"), list) else []
        ),
        "dormitory_zone_ids": (
            res.get("dormitory_zone_ids") if isinstance(res.get("dormitory_zone_ids"), list) else []
        ),
        "inactive_zone_ids": (
            res.get("inactive_zone_ids") if isinstance(res.get("inactive_zone_ids"), list) else []
        ),
        "warnings": res.get("warnings") if isinstance(res.get("warnings"), list) else [],
        "disclaimer": str(res.get("disclaimer") or LEGAL_DISCLAIMER),
        "result_digest": str(row[8]),
        "created_at": str(row[9]),
    }
    if include_overlay:
        ov = res.get("overlay_geojson")
        out["overlay_geojson"] = ov if isinstance(ov, dict) else None
    return out


def _summarize_morphology_evolution_row(
    row: tuple[Any, ...],
    *,
    include_overlay: bool = True,
) -> dict[str, Any]:
    res = _safe_json_dict(row[7])
    out: dict[str, Any] = {
        "assessment_id": str(row[0]),
        "title": str(row[1]),
        "status": str(row[2]),
        "reason_code": str(row[3]),
        "operator_rev": str(row[4]),
        "analysis_crs": row[5],
        "missing_inputs": res.get("missing_inputs") if isinstance(res.get("missing_inputs"), list) else [],
        "epoch_years": res.get("epoch_years") if isinstance(res.get("epoch_years"), list) else [],
        "epoch_count": _opt_int(res.get("epoch_count")),
        "historic_fabric_survival_pct": _opt_float(res.get("historic_fabric_survival_pct"), 2),
        "demolition_rate_pct": _opt_float(res.get("demolition_rate_pct"), 2),
        "mean_footprint_coarsening_ratio": _opt_float(res.get("mean_footprint_coarsening_ratio"), 4),
        "building_coverage_delta_pct": _opt_float(res.get("building_coverage_delta_pct"), 2),
        "mean_height_drift_m": _opt_float(res.get("mean_height_drift_m"), 2),
        "road_intersection_density_delta": _opt_float(res.get("road_intersection_density_delta"), 2),
        "momepy_enriched": bool(res.get("momepy_enriched", False)),
        "warnings": res.get("warnings") if isinstance(res.get("warnings"), list) else [],
        "disclaimer": str(res.get("disclaimer") or LEGAL_DISCLAIMER),
        "result_digest": str(row[8]),
        "created_at": str(row[9]),
    }
    if include_overlay:
        ov = res.get("overlay_geojson")
        out["overlay_geojson"] = ov if isinstance(ov, dict) else None
    return out


def _summarize_saved_scorecard_row(row: tuple[Any, ...]) -> dict[str, Any]:
    res = _safe_json_dict(row[7])
    return {
        "assessment_id": str(row[0]),
        "title": str(row[1]),
        "status": str(row[2]),
        "reason_code": str(row[3]),
        "operator_rev": str(row[4]),
        "completed_dimensions": _opt_int(res.get("completed_dimensions")),
        "total_dimensions": _opt_int(res.get("total_dimensions")) or len(_SCORECARD_DIMENSIONS),
        "missing_dimensions": (
            res.get("missing_dimensions") if isinstance(res.get("missing_dimensions"), list) else []
        ),
        "note": row[6],
        "result_digest": str(row[8]),
        "created_at": str(row[9]),
    }


def read_urban_health_scorecard_from_db_ro(
    db: duckdb.DuckDBPyConnection | None,
    project_id: str,
    *,
    tables: set[str] | frozenset[str] | None = None,
    include_overlays: bool = True,
) -> dict[str, Any]:
    """Assemble the consolidated L6-D Urban Health Check scorecard from an already-open read-only DuckDB handle."""
    pid = _check_ref(project_id, "INVALID_PROJECT_ID")

    transit_feed_count = 0
    latest_transit_feed: dict[str, Any] | None = None
    transit_isochrone: dict[str, Any] | None = None
    facility_e2sfca: dict[str, Any] | None = None
    vitality_tidal: dict[str, Any] | None = None
    morphology_epoch_count = 0
    morphology_epochs: list[dict[str, Any]] = []
    morphology_evolution: dict[str, Any] | None = None
    saved_scorecard: dict[str, Any] | None = None

    def _has_table(name: str) -> bool:
        if db is None:
            return False
        if tables is not None:
            return name in tables
        return _table_exists_ro(db, name)

    if db is not None:
        # 1. gtfs_transit_feeds
        if _has_table("gtfs_transit_feeds"):
            try:
                cnt_row = db.execute(
                    "SELECT COUNT(*) FROM gtfs_transit_feeds WHERE project_id = ?",
                    [pid],
                ).fetchone()
                transit_feed_count = int(cnt_row[0] or 0) if cnt_row else 0
                frow = db.execute(
                    """
                    SELECT feed_id, title, source_format, has_exact_schedule,
                           stop_count, rail_stop_count, line_count, summary_json,
                           feed_digest, note, created_at
                    FROM gtfs_transit_feeds
                    WHERE project_id = ?
                    ORDER BY created_at DESC, rowid DESC, feed_id DESC
                    LIMIT 1
                    """,
                    [pid],
                ).fetchone()
                if frow is not None:
                    src_fmt = str(frow[2])
                    latest_transit_feed = {
                        "feed_id": str(frow[0]),
                        "title": str(frow[1]),
                        "source_format": src_fmt,
                        "source_kind": src_fmt,
                        "has_exact_schedule": bool(frow[3]),
                        "stop_count": int(frow[4]),
                        "rail_stop_count": int(frow[5]),
                        "line_count": int(frow[6]),
                        "summary": _safe_json_dict(frow[7]),
                        "feed_digest": str(frow[8]),
                        "note": frow[9],
                        "created_at": str(frow[10]),
                    }
            except (duckdb.Error, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                logger.warning("Failed to read gtfs_transit_feeds summary for project %s: %s", pid, exc)

        # 2. health_check_assessments (latest non-insufficient_data per kind)
        if _has_table("health_check_assessments"):
            for kind, target_slot in (
                ("transit_isochrone", "transit_isochrone"),
                ("facility_e2sfca", "facility_e2sfca"),
                ("morphology_evolution", "morphology_evolution"),
                ("health_scorecard", "saved_scorecard"),
            ):
                try:
                    arow = db.execute(
                        """
                        SELECT assessment_id, title, status, reason_code, operator_rev,
                               analysis_crs, note, result_json, result_digest, created_at
                        FROM health_check_assessments
                        WHERE project_id = ? AND assessment_kind = ?
                          AND COALESCE(status, '') != 'insufficient_data'
                        ORDER BY created_at DESC, seq_no DESC, assessment_id DESC
                        LIMIT 1
                        """,
                        [pid, kind],
                    ).fetchone()
                    if arow is not None:
                        if target_slot == "transit_isochrone":
                            transit_isochrone = _summarize_transit_isochrone_row(
                                arow, include_overlay=include_overlays
                            )
                        elif target_slot == "facility_e2sfca":
                            facility_e2sfca = _summarize_facility_e2sfca_row(
                                arow, include_overlay=include_overlays
                            )
                        elif target_slot == "morphology_evolution":
                            morphology_evolution = _summarize_morphology_evolution_row(
                                arow, include_overlay=include_overlays
                            )
                        elif target_slot == "saved_scorecard":
                            saved_scorecard = _summarize_saved_scorecard_row(arow)
                except (duckdb.Error, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                    logger.warning(
                        "Failed to read health_check_assessments (%s) summary for project %s: %s",
                        kind,
                        pid,
                        exc,
                    )

        # 3. vitality_tidal_profiles (latest non-insufficient_data)
        if _has_table("vitality_tidal_profiles"):
            try:
                vrow = db.execute(
                    """
                    SELECT profile_id, status, reason_code, district_typology, operator_rev,
                           analysis_crs, note, result_json, result_digest, created_at
                    FROM vitality_tidal_profiles
                    WHERE project_id = ?
                      AND COALESCE(status, '') != 'insufficient_data'
                    ORDER BY created_at DESC, profile_id DESC
                    LIMIT 1
                    """,
                    [pid],
                ).fetchone()
                if vrow is not None:
                    vitality_tidal = _summarize_vitality_tidal_row(
                        vrow, include_overlay=include_overlays
                    )
            except (duckdb.Error, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                logger.warning("Failed to read vitality_tidal_profiles summary for project %s: %s", pid, exc)

        # 4. morphology_epoch_snapshots (count + chronological metadata summaries)
        if _has_table("morphology_epoch_snapshots"):
            try:
                ecnt_row = db.execute(
                    "SELECT COUNT(*) FROM morphology_epoch_snapshots WHERE project_id = ?",
                    [pid],
                ).fetchone()
                morphology_epoch_count = int(ecnt_row[0] or 0) if ecnt_row else 0
                erows = db.execute(
                    """
                    SELECT epoch_id, epoch_year, label, buildings_json, roads_json, landuse_json, created_at
                    FROM morphology_epoch_snapshots
                    WHERE project_id = ?
                    ORDER BY epoch_year ASC, created_at ASC, epoch_id ASC
                    LIMIT 50
                    """,
                    [pid],
                ).fetchall()
                for er in erows:
                    morphology_epochs.append({
                        "epoch_id": str(er[0]),
                        "epoch_year": int(er[1]),
                        "label": str(er[2]),
                        "building_count": _safe_count_collection(er[3]),
                        "has_roads": er[4] is not None,
                        "has_landuse": er[5] is not None,
                        "created_at": str(er[6]),
                    })
            except (duckdb.Error, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                logger.warning("Failed to read morphology_epoch_snapshots summary for project %s: %s", pid, exc)

    dim_map: dict[str, dict[str, Any] | None] = {
        "transit_isochrone": transit_isochrone,
        "facility_e2sfca": facility_e2sfca,
        "vitality_tidal": vitality_tidal,
        "morphology_evolution": morphology_evolution,
    }
    missing_dimensions = [d for d in _SCORECARD_DIMENSIONS if dim_map[d] is None]
    completed_dimensions = len(_SCORECARD_DIMENSIONS) - len(missing_dimensions)

    if completed_dimensions == 0:
        status = "insufficient_data"
        reason_code = "NO_COMPLETED_HEALTH_DIMENSIONS"
    elif any(
        isinstance(dim_map[d], dict) and str(dim_map[d].get("status") or "").lower() == "blocked"
        for d in _SCORECARD_DIMENSIONS
    ):
        status = "blocked"
        reason_code = "URBAN_HEALTH_DEFICIT_DETECTED"
    else:
        status = "ok"
        reason_code = "OK" if completed_dimensions == len(_SCORECARD_DIMENSIONS) else "PARTIAL_HEALTH_DIMENSIONS"

    return {
        "project_id": pid,
        "operator_rev": HEALTH_SCORECARD_REV,
        "status": status,
        "reason_code": reason_code,
        "completed_dimensions": completed_dimensions,
        "total_dimensions": len(_SCORECARD_DIMENSIONS),
        "transit_feed_count": transit_feed_count,
        "latest_transit_feed": latest_transit_feed,
        "transit_isochrone": transit_isochrone,
        "facility_e2sfca": facility_e2sfca,
        "vitality_tidal": vitality_tidal,
        "morphology_epoch_count": morphology_epoch_count,
        "morphology_epochs": morphology_epochs,
        "morphology_evolution": morphology_evolution,
        "saved_scorecard": saved_scorecard,
        "missing_dimensions": missing_dimensions,
        "disclaimer": LEGAL_DISCLAIMER,
    }


def build_urban_health_scorecard_ro(
    folder: Path | str,
    project_id: str,
    *,
    include_overlays: bool = True,
) -> dict[str, Any]:
    """Strictly read-only L6-D scorecard loader (0-byte SHA-256 unchanged; never creates missing DB)."""
    pid = _check_ref(project_id, "INVALID_PROJECT_ID")
    with _DB_LOCK:
        path = _db_path(Path(folder))
        if not path.exists():
            return read_urban_health_scorecard_from_db_ro(None, pid, include_overlays=include_overlays)
        with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
            return read_urban_health_scorecard_from_db_ro(db, pid, include_overlays=include_overlays)


# ---------------------------------------------------------------------------
# Strictly Read-Only Workspace Fallbacks for Agent Tool Handlers
# ---------------------------------------------------------------------------


def _read_workspace_boundary_ro(ctx: ToolContext) -> dict[str, Any] | None:
    for table_name in ("boundary", "plots"):
        feats, _ = read_layer_features_ro(ctx, table_name, limit=200)
        polys = []
        for f in feats:
            geom = f.get("geometry")
            if not isinstance(geom, dict) or geom.get("type") not in ("Polygon", "MultiPolygon"):
                continue
            try:
                g = force_2d(shape(geom))
                if not g.is_valid:
                    g = make_valid(g)
                if not g.is_empty and float(g.area) > 0.0:
                    polys.append(g)
            except Exception:
                continue
        if polys:
            merged = unary_union(polys) if len(polys) > 1 else polys[0]
            if not merged.is_empty:
                return mapping(merged)
    return None


def _read_workspace_parcels_ro(ctx: ToolContext, *, limit: int = 200) -> list[dict[str, Any]]:
    for table_name, prefix in (("plots", "plot"), ("boundary", "boundary")):
        feats, _ = read_layer_features_ro(ctx, table_name, limit=limit)
        out: list[dict[str, Any]] = []
        for idx, f in enumerate(feats):
            geom = f.get("geometry")
            if not isinstance(geom, dict) or geom.get("type") not in ("Polygon", "MultiPolygon"):
                continue
            raw_id = str(f.get("id") or "").strip()
            zid = (
                raw_id
                if raw_id.startswith(f"{prefix}_")
                else (f"{prefix}_{raw_id}" if raw_id else f"{prefix}_{idx + 1}")
            )
            props = dict(f.get("properties") or {})
            rec: dict[str, Any] = {
                "id": zid,
                "zone_id": zid,
                "parcel_id": zid,
                "name": str(props.get("name") or zid),
                "geometry": geom,
            }
            for col in (
                "pop_total",
                "population",
                "total_pop",
                "age_0_6_pct",
                "age_0_6_pop",
                "age_7_12_pct",
                "age_7_12_pop",
                "age_13_15_pct",
                "age_13_15_pop",
                "age_7_15_pct",
                "age_7_15_pop",
                "age_65_plus_pct",
                "age_65_plus_pop",
            ):
                if col in props and _is_finite_num(props[col]):
                    rec[col] = float(props[col])
            out.append(rec)
        if out:
            return out
    return []


def _read_workspace_roads_ro(ctx: ToolContext, *, limit: int = 400) -> list[dict[str, Any]]:
    feats, _ = read_layer_features_ro(ctx, "roads", limit=limit)
    out: list[dict[str, Any]] = []
    for idx, f in enumerate(feats):
        geom = f.get("geometry")
        if not isinstance(geom, dict) or geom.get("type") not in ("LineString", "MultiLineString"):
            continue
        raw_id = str(f.get("id") or "").strip()
        rid = raw_id if raw_id.startswith("road_") else (f"road_{raw_id}" if raw_id else f"road_{idx + 1}")
        props = f.get("properties") or {}
        out.append({
            "id": rid,
            "name": str(props.get("name") or rid),
            "geometry": geom,
        })
    return out


def _read_workspace_facilities_ro(ctx: ToolContext, *, limit: int = 300) -> list[dict[str, Any]]:
    for table_name in ("poi", "pois"):
        feats, _ = read_layer_features_ro(ctx, table_name, limit=limit)
        if not feats:
            continue
        out: list[dict[str, Any]] = []
        for idx, f in enumerate(feats):
            geom = f.get("geometry")
            if not isinstance(geom, dict) or geom.get("type") not in (
                "Point",
                "MultiPoint",
                "Polygon",
                "MultiPolygon",
            ):
                continue
            props = f.get("properties") or {}
            cat = map_canonical_facility_category(props.get("category") or props.get("kind") or props.get("type"))
            if cat is None:
                continue
            raw_id = str(f.get("id") or "").strip()
            fid = raw_id if raw_id.startswith("poi_") else (f"poi_{raw_id}" if raw_id else f"poi_{idx + 1}")
            rec: dict[str, Any] = {
                "facility_id": fid,
                "name": str(props.get("name") or fid),
                "category": cat,
                "geometry": geom,
            }
            for col in ("seats", "beds", "doctors", "area_m2", "capacity_value"):
                if col in props and _is_finite_num(props[col]):
                    rec[col] = float(props[col])
            if isinstance(props.get("unit"), str) and props["unit"].strip():
                rec["unit"] = props["unit"].strip()
            out.append(rec)
        return out
    return []


# ---------------------------------------------------------------------------
# 5 Tool Handlers
# ---------------------------------------------------------------------------


def _handle_evaluate_multimodal_transit_isochrone(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    transit_network = args.get("transit_network")
    gtfs_b64 = args.get("gtfs_zip_base64")
    if transit_network is not None and gtfs_b64 is not None:
        raise StoreError("AMBIGUOUS_TRANSIT_FEED_PAYLOAD", status_code=400)

    raw_zip: bytes | None = None
    resolved_feed_id: str | None = args.get("feed_id")
    if gtfs_b64 is not None:
        raw_zip = decode_gtfs_zip_base64(gtfs_b64)
        resolved_feed_id = None
    elif transit_network is None:
        store = TransitFeedStore(ctx.project_dir, ctx.project_id)
        if resolved_feed_id is not None:
            stored = store.get_feed(resolved_feed_id)
            if stored is None:
                raise StoreError("TRANSIT_FEED_NOT_FOUND", status_code=404)
            transit_network = stored["network"]
            resolved_feed_id = stored["feed_id"]
        else:
            stored = store.get_latest_feed()
            if stored is not None:
                transit_network = stored["network"]
                resolved_feed_id = stored["feed_id"]

    origins = args.get("origins")
    parcels = args.get("parcels")
    demand_zones = args.get("demand_zones")
    if origins is None and parcels is None and demand_zones is None:
        parcels = _read_workspace_parcels_ro(ctx)

    roads = args.get("roads")
    if roads is None:
        roads = _read_workspace_roads_ro(ctx)

    res = solve_multimodal_transit_isochrone(
        transit_network=transit_network,
        gtfs_zip_bytes=raw_zip,
        origins=origins,
        parcels=parcels,
        demand_zones=demand_zones,
        destinations=args.get("destinations"),
        employment_nodes=args.get("employment_nodes"),
        roads=roads,
        departure_time_hhmm=(
            DEFAULT_PEAK_DEPARTURE_HHMM
            if args.get("departure_time_hhmm") is None
            else str(args["departure_time_hhmm"])
        ),
        peak_departure_hhmm=(
            DEFAULT_PEAK_DEPARTURE_HHMM
            if args.get("peak_departure_hhmm") is None
            else str(args["peak_departure_hhmm"])
        ),
        offpeak_departure_hhmm=(
            DEFAULT_OFFPEAK_DEPARTURE_HHMM
            if args.get("offpeak_departure_hhmm") is None
            else str(args["offpeak_departure_hhmm"])
        ),
        period_mode="auto" if args.get("period_mode") is None else str(args["period_mode"]),
        thresholds_min=(
            DEFAULT_THRESHOLDS_MIN if args.get("thresholds_min") is None else list(args["thresholds_min"])
        ),
        walk_speed_m_per_min=(
            DEFAULT_WALK_SPEED_M_PER_MIN
            if args.get("walk_speed_m_per_min") is None
            else float(args["walk_speed_m_per_min"])
        ),
        max_walk_access_m=(
            DEFAULT_MAX_WALK_ACCESS_M
            if args.get("max_walk_access_m") is None
            else float(args["max_walk_access_m"])
        ),
        detour_factor=(
            TRANSIT_DEFAULT_DETOUR_FACTOR
            if args.get("detour_factor") is None
            else float(args["detour_factor"])
        ),
        analysis_crs=args.get("analysis_crs"),
    )
    return {**res, "feed_id": resolved_feed_id, "receipt_id": make_receipt_id("transit_iso")}


def _handle_evaluate_facility_supply_demand_e2sfca(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    demand_zones = args.get("demand_zones")
    if demand_zones is None:
        demand_zones = _read_workspace_parcels_ro(ctx)
    facilities = args.get("facilities")
    if facilities is None:
        facilities = _read_workspace_facilities_ro(ctx)
    roads = args.get("roads")
    if roads is None:
        roads = _read_workspace_roads_ro(ctx)

    res = solve_facility_supply_demand_e2sfca(
        demand_zones,
        facilities,
        roads=roads,
        categories=args.get("categories"),
        benchmark_mode="age_cohort" if args.get("benchmark_mode") is None else str(args["benchmark_mode"]),
        elderly_beds_per_1000_seniors=(
            DEFAULT_ELDERLY_BEDS_PER_1000_SENIORS
            if args.get("elderly_beds_per_1000_seniors") is None
            else float(args["elderly_beds_per_1000_seniors"])
        ),
        overload_threshold=(
            DEFAULT_OVERLOAD_THRESHOLD
            if args.get("overload_threshold") is None
            else float(args["overload_threshold"])
        ),
        detour_factor=(
            E2SFCA_DEFAULT_DETOUR_FACTOR
            if args.get("detour_factor") is None
            else float(args["detour_factor"])
        ),
        snap_tolerance_m=(
            DEFAULT_SNAP_TOLERANCE_M
            if args.get("snap_tolerance_m") is None
            else float(args["snap_tolerance_m"])
        ),
        catchment_overrides_m=args.get("catchment_overrides_m"),
        analysis_crs=args.get("analysis_crs") or "auto",
    )
    return {**res, "receipt_id": make_receipt_id("e2sfca")}


def _handle_analyze_diurnal_vitality_tidal(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    # Hard Zero-PII guard executes FIRST before any workspace access or solver logic
    try:
        assert_no_pii_payload({
            "records": args.get("records"),
            "zones": args.get("zones"),
            "metadata": args.get("metadata"),
            "columns": args.get("columns"),
        })
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith("PII_COLUMN_FORBIDDEN"):
            return {
                "status": "error",
                "reason_code": "PII_COLUMN_FORBIDDEN",
                "message": msg,
                "receipt_id": make_receipt_id("vit_pii"),
            }
        raise

    zones = args.get("zones")
    if zones is None:
        zones = _read_workspace_parcels_ro(ctx)

    res = solve_vitality_tidal_diagnostics(
        args.get("records"),
        zones=zones,
        metadata=args.get("metadata"),
        min_active_threshold=(
            DEFAULT_MIN_ACTIVE_THRESHOLD
            if args.get("min_active_threshold") is None
            else float(args["min_active_threshold"])
        ),
        analysis_crs=args.get("analysis_crs") or "auto",
    )
    return {**res, "receipt_id": make_receipt_id("vitality")}


def _handle_analyze_historical_morphology_evolution(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    epochs = args.get("epochs")
    if epochs is None:
        epochs = MorphologyEpochStore(ctx.project_dir, ctx.project_id).list_epochs(
            limit=50,
            include_geometries=True,
        )
    parcel_boundary = args.get("parcel_boundary")
    if parcel_boundary is None:
        parcel_boundary = _read_workspace_boundary_ro(ctx)

    res = solve_morphology_evolution(
        epochs,
        parcel_boundary=parcel_boundary,
        analysis_crs=args.get("analysis_crs") or "auto",
        persisted_iou_threshold=(
            PERSISTED_IOU_THRESHOLD
            if args.get("persisted_iou_threshold") is None
            else float(args["persisted_iou_threshold"])
        ),
        modified_iou_threshold=(
            MODIFIED_IOU_THRESHOLD
            if args.get("modified_iou_threshold") is None
            else float(args["modified_iou_threshold"])
        ),
    )
    return {**res, "receipt_id": make_receipt_id("morph_evo")}


def _handle_save_urban_health_check_scorecard(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    scorecard = build_urban_health_scorecard_ro(ctx.project_dir, ctx.project_id, include_overlays=False)
    if scorecard["completed_dimensions"] == 0 or scorecard["status"] == "insufficient_data":
        return {
            **scorecard,
            "assessment_id": None,
            "persisted": False,
            "receipt_id": make_receipt_id("hcsc_insuff"),
        }

    boundary_revision, project_version = resolve_boundary_meta_ro(ctx)
    saved = HealthCheckAssessmentStore(ctx.project_dir, ctx.project_id).save_assessment(
        assessment_kind="health_scorecard",
        request_payload={
            "assessment_id": args.get("assessment_id"),
            "title": args.get("title"),
            "note": args.get("note"),
        },
        result=scorecard,
        assessment_id=args.get("assessment_id"),
        title=args.get("title"),
        boundary_revision=boundary_revision,
        project_version=project_version,
        note=args.get("note"),
    )
    updated_scorecard = build_urban_health_scorecard_ro(ctx.project_dir, ctx.project_id, include_overlays=True)
    return {
        **updated_scorecard,
        "assessment_id": saved["assessment_id"],
        "title": saved["title"],
        "persisted": True,
        "result_digest": saved["result_digest"],
        "created_at": saved["created_at"],
        "receipt_id": saved["assessment_id"],
    }


# ---------------------------------------------------------------------------
# Strict JSON Schemas (`additionalProperties: False`) & Registration
# ---------------------------------------------------------------------------


def register(registry: ToolRegistry) -> None:
    """Register `pack_urban_health_check` with EXACTLY 5 schema-verified tools."""
    registry.register_pack(PACK_URBAN_HEALTH_CHECK)

    registry.register_tool(
        ToolDef(
            name="evaluate_multimodal_transit_isochrone",
            pack_id=PACK_URBAN_HEALTH_CHECK.pack_id,
            title="多模式公交与轨交时刻表等时圈评估",
            description=(
                "基于项目已导入的 GTFS 时刻表或结构化公交线网，结合步行路网计算 15/30/45 分钟等时圈、"
                "轨道站点 800m 人口/地块覆盖率及早高峰与夜间平峰可达衰减比（缺失时刻表诚实返回 insufficient_data）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "feed_id": {"type": ["string", "null"], "minLength": 1, "maxLength": 64},
                    "transit_network": {"type": ["object", "null"]},
                    "gtfs_zip_base64": {"type": ["string", "null"], "minLength": 1, "maxLength": 36000000},
                    "origins": {"type": ["array", "object", "null"]},
                    "parcels": {"type": ["array", "object", "null"]},
                    "demand_zones": {"type": ["array", "object", "null"]},
                    "destinations": {"type": ["array", "object", "null"]},
                    "employment_nodes": {"type": ["array", "object", "null"]},
                    "roads": {"type": ["array", "object", "null"]},
                    "departure_time_hhmm": {"type": ["string", "null"], "minLength": 4, "maxLength": 12},
                    "peak_departure_hhmm": {"type": ["string", "null"], "minLength": 4, "maxLength": 12},
                    "offpeak_departure_hhmm": {"type": ["string", "null"], "minLength": 4, "maxLength": 12},
                    "period_mode": {"type": ["string", "null"], "enum": ["auto", "peak", "offpeak", None]},
                    "thresholds_min": {
                        "type": ["array", "null"],
                        "items": {"type": "number", "minimum": 1.0, "maximum": 240.0},
                        "minItems": 1,
                        "maxItems": 10,
                    },
                    "walk_speed_m_per_min": {"type": ["number", "null"], "minimum": 1.0, "maximum": 300.0},
                    "max_walk_access_m": {"type": ["number", "null"], "minimum": 10.0, "maximum": 5000.0},
                    "detour_factor": {"type": ["number", "null"], "minimum": 1.0, "maximum": 5.0},
                    "analysis_crs": {"type": ["string", "null"], "minLength": 2, "maxLength": 32},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_evaluate_multimodal_transit_isochrone,
        )
    )

    registry.register_tool(
        ToolDef(
            name="evaluate_facility_supply_demand_e2sfca",
            pack_id=PACK_URBAN_HEALTH_CHECK.pack_id,
            title="分龄公服设施 E2SFCA 真实容量供需评估",
            description=(
                "基于真实分龄人口（0-6岁/7-15岁/65岁+）与设施真实容量（学位/床位/医师/公园面积）执行高斯 E2SFCA 供需评估，"
                "识别“步行可达但严重超载”设施与缺口居住区（缺失人口或容量诚实返回 insufficient_data）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "demand_zones": {"type": ["array", "object", "null"]},
                    "facilities": {"type": ["array", "object", "null"]},
                    "roads": {"type": ["array", "object", "null"]},
                    "categories": {
                        "type": ["array", "null"],
                        "items": {"type": "string", "enum": list(CANONICAL_CATEGORIES)},
                        "minItems": 1,
                        "maxItems": 6,
                    },
                    "benchmark_mode": {"type": ["string", "null"], "enum": ["age_cohort", "per_1000_pop", None]},
                    "elderly_beds_per_1000_seniors": {"type": ["number", "null"], "minimum": 0.1, "maximum": 500.0},
                    "overload_threshold": {"type": ["number", "null"], "minimum": 0.1, "maximum": 10.0},
                    "detour_factor": {"type": ["number", "null"], "minimum": 1.0, "maximum": 5.0},
                    "snap_tolerance_m": {"type": ["number", "null"], "minimum": 1.0, "maximum": 5000.0},
                    "catchment_overrides_m": {"type": ["object", "null"]},
                    "analysis_crs": {"type": ["string", "null"], "minLength": 2, "maxLength": 32},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_evaluate_facility_supply_demand_e2sfca,
        )
    )

    registry.register_tool(
        ToolDef(
            name="analyze_diurnal_vitality_tidal",
            pack_id=PACK_URBAN_HEALTH_CHECK.pack_id,
            title="零 PII 昼夜人群活力潮汐诊断",
            description=(
                "仅接收脱敏后的分区/格网聚合人流计数（强制执行零 PII 拦截，任何手机号/IMSI/IMEI/MAC/用户ID立即报错），"
                "测算昼夜潮汐波幅、夜间活力留存率与 24h 香农熵，识别空心化 CBD 与卧城潮汐外流区。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "records": {"type": ["array", "object", "null"]},
                    "zones": {"type": ["array", "object", "null"]},
                    "metadata": {"type": ["object", "null"]},
                    "columns": {
                        "type": ["array", "null"],
                        "items": {"type": "string"},
                        "maxItems": 100,
                    },
                    "min_active_threshold": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1000000.0},
                    "analysis_crs": {"type": ["string", "null"], "minLength": 2, "maxLength": 32},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_analyze_diurnal_vitality_tidal,
        )
    )

    registry.register_tool(
        ToolDef(
            name="analyze_historical_morphology_evolution",
            pack_id=PACK_URBAN_HEALTH_CHECK.pack_id,
            title="多期历史建筑与街巷肌理演变对比",
            description=(
                "加载项目历史时期快照或显式多期 GeoJSON，在统一等比米制投影下基于 IoU 精确匹配建筑演替"
                "（存留/改扩建/拆除/新建），计算历史肌理存留率、基底粗化倍率、建筑密度与路网交叉口密度演变。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "epochs": {
                        "type": ["array", "null"],
                        "items": {"type": "object"},
                        "maxItems": 50,
                    },
                    "parcel_boundary": {"type": ["object", "array", "null"]},
                    "persisted_iou_threshold": {"type": ["number", "null"], "minimum": 0.05, "maximum": 1.0},
                    "modified_iou_threshold": {"type": ["number", "null"], "minimum": 0.01, "maximum": 0.99},
                    "analysis_crs": {"type": ["string", "null"], "minLength": 2, "maxLength": 32},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_analyze_historical_morphology_evolution,
        )
    )

    registry.register_tool(
        ToolDef(
            name="save_urban_health_check_scorecard",
            pack_id=PACK_URBAN_HEALTH_CHECK.pack_id,
            title="保存 2025 动态城乡体检综合评分卡（提案写入）",
            description=(
                "服务端只读汇总本项目已完成的公交等时圈、公服 E2SFCA、昼夜活力潮汐与历史肌理演变四维实测结果，"
                "将经核验的 2025 城市体检综合评分卡持久化写入 harness-proposals.duckdb（平衡模式下须经人工确认）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "assessment_id": {"type": ["string", "null"], "minLength": 1, "maxLength": 64},
                    "title": {"type": ["string", "null"], "minLength": 1, "maxLength": 120},
                    "note": {"type": ["string", "null"], "maxLength": 500},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_save_urban_health_check_scorecard,
        )
    )
