"""Zero-PII Diurnal Population Vitality Tidal Diagnostics (L6-D).

Standards basis:
- China Urban Physical Examination Evaluation Regulations (《国土空间规划城市体检评估规程》2025)
  diurnal vitality retention, tidal jobs-housing imbalance, and 24-hour mixed-use balance.

Hard invariants:
- Strict Zero-PII Guard (`assert_no_pii_payload`): recursively inspects every dict key
  and schema column list across `records`, `zones`, nested `properties`, and `metadata`.
  Any personal identifier (`phone`, `mobile`, `telephone`, `tel`, `imsi`, `imei`, `mac`,
  `mac_address`, `id_card`, `national_id`, `ssn`, `passport`, `user_id`, `uid`,
  `device_id`, `openid`, `unionid`, `email`, `person_name`, `real_name`) raises
  `ValueError("PII_COLUMN_FORBIDDEN: ...")` immediately while preserving aggregate keys
  (`zone_id`, `grid_id`, `parcel_id`, `record_id`, `profile_id`).
- Strict C3 missing-data honesty: fewer than 2 distinct time periods strictly returns
  `status="insufficient_data"` (`INSUFFICIENT_TIME_PERIODS`, `missing_inputs=["at_least_two_time_periods"]`).
  Zero troughs keep `tidal_amplitude_ratio=None` with `zero_period_present=True` (NEVER `Inf`/`NaN`),
  and missing night or daytime periods keep `night_vitality_retention_pct=None` (NEVER 0).
- `VitalityTidalStore` persists `vitality_tidal_profiles` exclusively inside
  `<project_dir>/harness-proposals.duckdb` using `_DB_LOCK`, `_DB_CONFIG`, `_safe_rollback`,
  409 duplicate guards, and strictly `read_only=True` + `_table_exists_ro` on reads
  (0-byte SHA-256 read immutability).
"""
from __future__ import annotations

from contextlib import closing
from datetime import date
from decimal import Decimal
import json
import math
from pathlib import Path
import re
from typing import Any
import unicodedata
from uuid import uuid4

import duckdb
from shapely import make_valid
from shapely.ops import unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _now_iso,
    _num,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_planning.conditions_ledger import _safe_rollback, _table_exists_ro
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

VITALITY_TIDAL_REV = "l6d-vitality-tidal.v1"

ALLOWED_VITALITY_PERIODS: tuple[str, ...] = (
    "morning_peak",
    "midday",
    "evening_peak",
    "night",
    "weekend_day",
    "weekend_night",
)
ALLOWED_VITALITY_PERIODS_SET = frozenset(ALLOWED_VITALITY_PERIODS)
DAYTIME_PERIODS: tuple[str, ...] = ("morning_peak", "midday", "evening_peak", "weekend_day")
NIGHT_PERIODS: tuple[str, ...] = ("night", "weekend_night")
ALLOWED_DAY_TYPES = frozenset({"weekday", "weekend"})
DEFAULT_MIN_ACTIVE_THRESHOLD = 5.0

_ANY_GEOM_KINDS = ("Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon")

# Whole-token personal-identifier names strictly forbidden in aggregated vitality payloads.
# Trailing digits are stripped per token while preserving legitimate aggregate/spatial keys
# (`zone_id`, `grid_id`, `parcel_id`, `plot_id`, `road_id`, `segment_id`, `record_id`,
# `profile_id`, `project_id`, `building_id`, `id`, `hotel_count`, `macro_zone`, `macadam`, `fluid_id`).
_PII_SINGLE_TOKENS = frozenset({
    "phone",
    "mobile",
    "cellphone",
    "telephone",
    "tel",
    "msisdn",
    "imsi",
    "imei",
    "mac",
    "ssn",
    "passport",
    "uid",
    "openid",
    "unionid",
    "email",
    "subscriber",
    "idfa",
    "oaid",
    "gaid",
    "udid",
    "iccid",
})

_PII_ADJACENT_PAIRS: frozenset[tuple[str, str]] = frozenset({
    ("id", "card"),
    ("identity", "card"),
    ("id", "number"),
    ("id", "no"),
    ("id", "num"),
    ("national", "id"),
    ("citizen", "id"),
    ("resident", "id"),
    ("user", "id"),
    ("user", "uuid"),
    ("user", "guid"),
    ("user", "hash"),
    ("user", "token"),
    ("user", "key"),
    ("user", "code"),
    ("user", "no"),
    ("user", "name"),
    ("device", "id"),
    ("device", "uuid"),
    ("device", "guid"),
    ("device", "hash"),
    ("device", "token"),
    ("device", "key"),
    ("device", "code"),
    ("device", "sn"),
    ("device", "no"),
    ("device", "fingerprint"),
    ("person", "id"),
    ("person", "name"),
    ("real", "name"),
    ("full", "name"),
    ("open", "id"),
    ("union", "id"),
    ("android", "id"),
    ("apple", "id"),
    ("account", "id"),
    ("member", "id"),
})

_CHINESE_PII_LABELS = frozenset({
    "手机号",
    "手机号码",
    "电话号码",
    "联系电话",
    "身份证",
    "身份证号",
    "身份证号码",
    "设备号",
    "设备id",
    "用户id",
    "真实姓名",
    "邮箱",
})

_PII_COMPACT_FORMS = frozenset({
    "userid",
    "deviceid",
    "deviceuuid",
    "idcard",
    "idcardno",
    "idcardnum",
    "macaddr",
    "macaddress",
    "phonenumber",
    "phonehash",
    "phoneno",
    "mobilenumber",
    "mobileno",
    "imsicode",
    "imeicode",
    "subscriberid",
    "nationalid",
    "citizenid",
    "residentid",
    "realname",
    "personname",
    "fullname",
}) | _CHINESE_PII_LABELS

_SCHEMA_KEY_TOKENS = frozenset({
    "col",
    "cols",
    "column",
    "columns",
    "field",
    "fields",
    "header",
    "headers",
    "schema",
    "mapping",
    "字段",
    "列名",
    "表头",
})

_RAW_MAC_RE = re.compile(r"^(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}$")
_RAW_EMAIL_RE = re.compile(
    r"(?:^|[\s<,;(])([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})(?:$|[\s>,;)])"
)
_RAW_CN_MOBILE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_RAW_CN_ID18_RE = re.compile(
    r"(?<![A-Za-z0-9])([1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[0-9Xx])(?![A-Za-z0-9])"
)
_CN_ID_WEIGHTS: tuple[int, ...] = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_CN_ID_CHECK_MAP: tuple[str, ...] = ("1", "0", "X", "9", "8", "7", "6", "5", "4", "3", "2")
_MAX_CN_ID_CHECKS_PER_VAL = 64


def _is_valid_cn_id18(candidate: str) -> bool:
    """Validate GB 11643-1999 18-digit Chinese national ID via calendar date & mod-11 check digit."""
    if len(candidate) != 18:
        return False
    body = candidate[:17]
    if not (body.isascii() and body.isdigit()):
        return False
    try:
        date(int(body[6:10]), int(body[10:12]), int(body[12:14]))
    except ValueError:
        return False
    total = sum(int(ch) * w for ch, w in zip(body, _CN_ID_WEIGHTS, strict=True))
    return candidate[17].upper() == _CN_ID_CHECK_MAP[total % 11]


def _normalize_identifier_key(raw_key: Any) -> str:
    text = unicodedata.normalize("NFKC", str(raw_key)).strip()
    if not text:
        return ""
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", text)
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", text.lower())
    return re.sub(r"_+", "_", text).strip("_")


def _identifier_tokens(norm_key: str) -> list[str]:
    if not norm_key:
        return []
    out: list[str] = []
    for raw_tok in norm_key.split("_"):
        if not raw_tok:
            continue
        cleaned = re.sub(r"\d+$", "", raw_tok)
        if cleaned:
            out.append(cleaned)
    return out


def _is_forbidden_pii_identifier(raw_key: Any) -> bool:
    norm = _normalize_identifier_key(raw_key)
    if not norm:
        return False
    tokens = _identifier_tokens(norm)
    if any(tok in _PII_SINGLE_TOKENS for tok in tokens):
        return True
    if any((a, b) in _PII_ADJACENT_PAIRS for a, b in zip(tokens, tokens[1:], strict=False)):
        return True
    compact = re.sub(r"\d+$", "", norm.replace("_", ""))
    if compact in _PII_COMPACT_FORMS:
        return True
    if any(tok in _PII_COMPACT_FORMS for tok in tokens):
        return True
    return any(label in compact for label in _CHINESE_PII_LABELS)


def _is_raw_pii_value(raw_val: str) -> bool:
    stripped = unicodedata.normalize("NFKC", raw_val).strip()
    if not stripped:
        return False
    if _RAW_MAC_RE.fullmatch(stripped):
        return True
    if _RAW_EMAIL_RE.search(stripped):
        return True
    if _RAW_CN_MOBILE_RE.search(stripped):
        return True
    for idx, match in enumerate(_RAW_CN_ID18_RE.finditer(stripped)):
        if idx >= _MAX_CN_ID_CHECKS_PER_VAL:
            break
        if _is_valid_cn_id18(match.group(1)):
            return True
    return False


def _is_schema_key(norm_key: str) -> bool:
    return any(tok in _SCHEMA_KEY_TOKENS for tok in _identifier_tokens(norm_key))


def assert_no_pii_payload(payload: Any, *, _path: str = "$") -> None:
    """Recursively reject any personal-identifier keys, schema column names, or raw MAC/email values."""
    active_ids: set[int] = set()

    def _walk(obj: Any, path: str, depth: int, *, in_schema_subtree: bool = False) -> None:
        if depth > 64:
            raise ValueError("PII_SCAN_DEPTH_EXCEEDED: 输入嵌套层级过深。")
        if isinstance(obj, str):
            if _is_raw_pii_value(obj):
                raise ValueError(
                    f"PII_COLUMN_FORBIDDEN: 检测到禁止的个人敏感原始值 {path}，"
                    "仅允许脱敏聚合分区计数。"
                )
            if in_schema_subtree:
                if _is_forbidden_pii_identifier(obj):
                    raise ValueError(
                        f"PII_COLUMN_FORBIDDEN: 检测到禁止的个人敏感列名 "
                        f"{path} ({obj!r})，仅允许脱敏聚合分区计数。"
                    )
                parts = [p.strip() for p in re.split(r"[,;\t\r\n]+", obj) if p.strip()]
                for part in parts:
                    if _is_forbidden_pii_identifier(part):
                        raise ValueError(
                            f"PII_COLUMN_FORBIDDEN: 检测到禁止的个人敏感列名 "
                            f"{path} ({part!r})，仅允许脱敏聚合分区计数。"
                        )
            return
        if isinstance(obj, dict):
            oid = id(obj)
            if oid in active_ids:
                return
            active_ids.add(oid)
            try:
                for raw_key, val in obj.items():
                    child_path = f"{path}.{raw_key}"
                    if _is_forbidden_pii_identifier(raw_key):
                        raise ValueError(
                            f"PII_COLUMN_FORBIDDEN: 检测到禁止的个人敏感标识字段 {child_path} ({raw_key!r})，"
                            "仅允许脱敏聚合分区计数。"
                        )
                    if isinstance(raw_key, str) and _is_raw_pii_value(raw_key):
                        raise ValueError(
                            f"PII_COLUMN_FORBIDDEN: 检测到禁止的个人敏感键名 {child_path}，"
                            "仅允许脱敏聚合分区计数。"
                        )
                    child_schema = in_schema_subtree or _is_schema_key(_normalize_identifier_key(raw_key))
                    _walk(val, child_path, depth + 1, in_schema_subtree=child_schema)
            finally:
                active_ids.discard(oid)
        elif isinstance(obj, (list, tuple, set, frozenset)):
            oid = id(obj)
            if oid in active_ids:
                return
            active_ids.add(oid)
            try:
                for idx, item in enumerate(obj):
                    _walk(item, f"{path}[{idx}]", depth + 1, in_schema_subtree=in_schema_subtree)
            finally:
                active_ids.discard(oid)

    _walk(payload, _path, 0, in_schema_subtree=False)


def _normalize_analysis_crs(analysis_crs: Any) -> str | None:
    if analysis_crs is None:
        return None
    if not isinstance(analysis_crs, str):
        raise ValueError("analysis_crs 必须为字符串或空。")
    cleaned = analysis_crs.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    return cleaned


def _ensure_valid(geom: Any) -> Any:
    if geom is None or geom.is_empty:
        return geom
    return make_valid(geom) if not geom.is_valid else geom


def _dedup_list(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _extract_zone_id(merged: dict[str, Any], *, index: int, required: bool = True) -> str | None:
    for key in ("zone_id", "grid_id", "parcel_id", "id"):
        val = merged.get(key)
        if val is None:
            continue
        if isinstance(val, bool) or not isinstance(val, str):
            raise ValueError(f"INVALID_ZONE_ID: records[{index}].{key} 必须为非空字符串。")
        cleaned = val.strip()[:96]
        if cleaned:
            return cleaned
    if required:
        raise ValueError(f"MISSING_ZONE_ID: records[{index}] 缺少有效的 zone_id。")
    return None


def _parse_optional_geometry(raw_rec: dict[str, Any]) -> Any | None:
    if raw_rec.get("type") == "Feature":
        raw_geom = raw_rec.get("geometry")
        if raw_geom is None:
            return None
        geoms = extract_geometries(raw_rec, allowed_kinds=_ANY_GEOM_KINDS)
    elif "geometry" in raw_rec:
        raw_geom = raw_rec.get("geometry")
        if raw_geom is None:
            return None
        geoms = extract_geometries(raw_geom, allowed_kinds=_ANY_GEOM_KINDS)
    else:
        return None
    if not geoms:
        return None
    return _ensure_valid(unary_union(geoms)) if len(geoms) > 1 else geoms[0]


def _parse_zone_geometries(zones: list[dict[str, Any]] | dict[str, Any] | None) -> dict[str, Any]:
    if zones is None:
        return {}
    if isinstance(zones, dict) and zones.get("type") == "FeatureCollection":
        feats = zones.get("features")
        if not isinstance(feats, (list, tuple)):
            raise ValueError("INVALID_ZONES_FEATURE_COLLECTION")
        items = list(feats)
    elif isinstance(zones, (list, tuple)):
        items = list(zones)
    elif isinstance(zones, dict):
        items = [zones]
    else:
        raise ValueError("INVALID_ZONES_INPUT: zones 必须为列表、Feature 或 FeatureCollection。")

    out: dict[str, Any] = {}
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"INVALID_ZONE_RECORD: zones[{idx}] 必须为字典。")
        props = dict(item.get("properties") or {}) if isinstance(item.get("properties"), dict) else {}
        merged = {**item, **props}
        zid = _extract_zone_id(merged, index=idx, required=True)
        assert zid is not None
        geom = _parse_optional_geometry(item)
        if geom is not None and zid not in out:
            out[zid] = geom
    return out


def _compute_profile_metrics(
    period_counts: dict[str, float],
    *,
    min_active_threshold: float,
) -> dict[str, Any]:
    """Compute diurnal tidal amplitude, night retention, normalized Shannon entropy, and typology."""
    ordered_periods = [p for p in ALLOWED_VITALITY_PERIODS if p in period_counts]
    rounded_counts = {p: round(float(period_counts[p]), 4) for p in ordered_periods}
    counts = [float(period_counts[p]) for p in ordered_periods]
    total = sum(counts)

    if len(ordered_periods) < 2:
        return {
            "period_counts": rounded_counts,
            "period_count": len(ordered_periods),
            "total_count": round(total, 4) if ordered_periods else None,
            "tidal_amplitude_ratio": None,
            "zero_period_present": (min(counts) <= 0.0) if counts else None,
            "night_vitality_retention_pct": None,
            "diurnal_shannon_entropy": None,
            "typology": "insufficient_data",
        }

    max_c = max(counts)
    min_c = min(counts)
    zero_period_present = min_c <= 0.0
    tidal_amplitude_ratio = round(max_c / min_c, 4) if min_c > 0.0 else None

    daytime_vals = [float(period_counts[p]) for p in DAYTIME_PERIODS if p in period_counts]
    daytime_avg = (sum(daytime_vals) / float(len(daytime_vals))) if daytime_vals else None

    night_vals = [float(period_counts[p]) for p in NIGHT_PERIODS if p in period_counts]
    night_val = (sum(night_vals) / float(len(night_vals))) if night_vals else None

    if night_val is not None and daytime_avg is not None and daytime_avg > 0.0:
        night_retention_pct: float | None = round((night_val / daytime_avg) * 100.0, 2)
    else:
        night_retention_pct = None

    if total <= 0.0:
        entropy = 0.0
    else:
        raw_h = -sum((c / total) * math.log(c / total) for c in counts if c > 0.0)
        norm_h = raw_h / math.log(float(len(counts)))
        entropy = round(max(0.0, min(1.0, norm_h)), 4)

    daytime_ref = float(period_counts["midday"]) if "midday" in period_counts else daytime_avg
    daytime_to_night_ratio = (
        (daytime_ref / night_val)
        if (daytime_ref is not None and night_val is not None and night_val > 0.0)
        else None
    )

    if total <= 0.0 or max_c < min_active_threshold:
        typology = "chronically_inactive"
    elif night_retention_pct is not None and night_retention_pct < 25.0:
        typology = "daytime_cbd_hollow_night"
    elif daytime_to_night_ratio is not None and daytime_to_night_ratio < 0.45:
        typology = "dormitory_tidal_outflow"
    elif entropy >= 0.80 and night_retention_pct is not None and night_retention_pct >= 45.0:
        typology = "balanced_all_day"
    else:
        typology = "transitional_mixed"

    return {
        "period_counts": rounded_counts,
        "period_count": len(ordered_periods),
        "total_count": round(total, 4),
        "tidal_amplitude_ratio": tidal_amplitude_ratio,
        "zero_period_present": zero_period_present,
        "night_vitality_retention_pct": night_retention_pct,
        "diurnal_shannon_entropy": entropy,
        "typology": typology,
    }


def solve_vitality_tidal_diagnostics(
    records: list[dict[str, Any]] | dict[str, Any] | None,
    *,
    zones: list[dict[str, Any]] | dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    min_active_threshold: float = DEFAULT_MIN_ACTIVE_THRESHOLD,
    crs: str = "EPSG:4326",
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Run zero-PII diurnal population vitality & tidal imbalance diagnostics across zones.

    Multiple records sharing the same `(zone_id, period)` are cleanly aggregated by summation
    (`aggregation_mode="sum_by_zone_period"`), supporting grid/segment sub-records per zone.
    """
    # 1. Strict Zero-PII Guard runs BEFORE any early return
    assert_no_pii_payload({"records": records, "zones": zones, "metadata": metadata})

    norm_crs = _normalize_analysis_crs(analysis_crs)
    if not _num(min_active_threshold) or float(min_active_threshold) < 0.0:
        raise ValueError("min_active_threshold 必须为非负有限数值。")
    active_thresh = float(min_active_threshold)

    zone_geoms = _parse_zone_geometries(zones)

    raw_records: list[Any]
    if records is None:
        raw_records = []
    elif isinstance(records, dict) and records.get("type") == "FeatureCollection":
        feats = records.get("features")
        if not isinstance(feats, (list, tuple)):
            raise ValueError("INVALID_FEATURE_COLLECTION")
        raw_records = list(feats)
    elif isinstance(records, dict) and records.get("type") == "Feature":
        raw_records = [records]
    elif isinstance(records, (list, tuple)):
        raw_records = list(records)
    else:
        raise ValueError("INVALID_VITALITY_RECORDS: records 必须为记录列表或 GeoJSON FeatureCollection。")

    zone_period_counts: dict[str, dict[str, float]] = {}
    zone_day_types: dict[str, set[str]] = {}
    observed_periods_set: set[str] = set()

    for idx, rec in enumerate(raw_records):
        if not isinstance(rec, dict):
            raise ValueError(f"INVALID_VITALITY_RECORD: records[{idx}] 必须为字典。")
        props = dict(rec.get("properties") or {}) if isinstance(rec.get("properties"), dict) else {}
        merged = {**rec, **props}

        zid = _extract_zone_id(merged, index=idx, required=True)
        assert zid is not None

        raw_period = merged.get("period")
        if not isinstance(raw_period, str) or not raw_period.strip():
            raise ValueError(f"UNKNOWN_TIME_PERIOD: records[{idx}] 缺少有效 period 字段。")
        period = raw_period.strip().lower()
        if period not in ALLOWED_VITALITY_PERIODS_SET:
            raise ValueError(
                f"UNKNOWN_TIME_PERIOD: records[{idx}].period={raw_period!r} 不在允许集合 "
                f"{ALLOWED_VITALITY_PERIODS} 内。"
            )

        raw_count = merged.get("count")
        if not _num(raw_count) or float(raw_count) < 0.0:
            raise ValueError(f"INVALID_COUNT: records[{idx}].count 必须为非负有限数值（不能为布尔值）。")
        count_val = float(raw_count)

        raw_day_type = merged.get("day_type")
        if raw_day_type is not None and raw_day_type != "":
            if not isinstance(raw_day_type, str) or raw_day_type.strip().lower() not in ALLOWED_DAY_TYPES:
                raise ValueError(f"INVALID_DAY_TYPE: records[{idx}].day_type 必须为 'weekday' 或 'weekend'。")
            day_type = raw_day_type.strip().lower()
        else:
            day_type = "weekend" if period in ("weekend_day", "weekend_night") else "weekday"

        geom = _parse_optional_geometry(rec)
        if geom is not None and zid not in zone_geoms:
            zone_geoms[zid] = geom

        z_map = zone_period_counts.setdefault(zid, {})
        z_map[period] = z_map.get(period, 0.0) + count_val
        zone_day_types.setdefault(zid, set()).add(day_type)
        observed_periods_set.add(period)

    observed_periods = [p for p in ALLOWED_VITALITY_PERIODS if p in observed_periods_set]
    eligible_zids = [zid for zid, pm in zone_period_counts.items() if len(pm) >= 2]

    # 2. C3 Honesty: fewer than 2 distinct time periods OR no zone with >= 2 periods -> insufficient_data
    if len(observed_periods) < 2 or not eligible_zids:
        all_period_raw: dict[str, float] = {}
        for pm in zone_period_counts.values():
            for p, c in pm.items():
                all_period_raw[p] = all_period_raw.get(p, 0.0) + c
        district_rounded = {p: round(all_period_raw[p], 4) for p in observed_periods}
        return {
            "operator_rev": VITALITY_TIDAL_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "reason_code": "INSUFFICIENT_TIME_PERIODS",
            "missing_inputs": ["at_least_two_time_periods"],
            "aggregation_mode": "sum_by_zone_period",
            "observed_periods": observed_periods,
            "period_count": len(observed_periods),
            "zone_count": len(zone_period_counts),
            "district_typology": None,
            "district_metrics": {
                "period_counts": district_rounded,
                "period_count": len(observed_periods),
                "total_count": round(sum(all_period_raw.values()), 4) if observed_periods else None,
                "tidal_amplitude_ratio": None,
                "zero_period_present": None,
                "night_vitality_retention_pct": None,
                "diurnal_shannon_entropy": None,
            },
            "zones": [],
            "typology_counts": {},
            "hollow_night_zone_ids": [],
            "dormitory_zone_ids": [],
            "inactive_zone_ids": [],
            "warnings": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    # 3. Compute district-wide metrics exclusively over eligible zones (>= 2 periods)
    district_period_raw: dict[str, float] = {}
    for zid in eligible_zids:
        for p, c in zone_period_counts[zid].items():
            district_period_raw[p] = district_period_raw.get(p, 0.0) + c

    district_summary = _compute_profile_metrics(
        district_period_raw,
        min_active_threshold=active_thresh,
    )
    district_typology = str(district_summary.pop("typology"))

    zone_results: list[dict[str, Any]] = []
    typology_counts: dict[str, int] = {}
    hollow_ids: list[str] = []
    dormitory_ids: list[str] = []
    inactive_ids: list[str] = []
    partial_zone_present = False
    missing_day_or_night = (
        not any(p in district_period_raw for p in DAYTIME_PERIODS)
        or not any(p in district_period_raw for p in NIGHT_PERIODS)
    )

    for zid in zone_period_counts:
        z_periods = zone_period_counts[zid]
        z_metrics = _compute_profile_metrics(
            z_periods,
            min_active_threshold=active_thresh,
        )
        typ = str(z_metrics["typology"])
        typology_counts[typ] = typology_counts.get(typ, 0) + 1
        if typ == "daytime_cbd_hollow_night":
            hollow_ids.append(zid)
        elif typ == "dormitory_tidal_outflow":
            dormitory_ids.append(zid)
        elif typ == "chronically_inactive":
            inactive_ids.append(zid)
        elif typ == "insufficient_data":
            partial_zone_present = True
        if typ != "insufficient_data" and (
            not any(p in z_periods for p in DAYTIME_PERIODS)
            or not any(p in z_periods for p in NIGHT_PERIODS)
        ):
            missing_day_or_night = True

        zone_results.append({
            "zone_id": zid,
            "day_types": sorted(zone_day_types.get(zid, set())),
            **z_metrics,
        })

    warnings: list[str] = []
    if district_typology == "daytime_cbd_hollow_night" or hollow_ids:
        warnings.append("HOLLOW_NIGHT_CBD_DETECTED")
    if district_typology == "dormitory_tidal_outflow" or dormitory_ids:
        warnings.append("DORMITORY_TIDAL_OUTFLOW_DETECTED")
    if district_typology == "chronically_inactive" or inactive_ids:
        warnings.append("CHRONICALLY_INACTIVE_ZONES_DETECTED")
    if partial_zone_present:
        warnings.append("PARTIAL_ZONE_PERIOD_COVERAGE")
    if missing_day_or_night:
        warnings.append("MISSING_DAY_OR_NIGHT_PERIOD")

    # 4. Build GeoJSON overlay on shared metric analysis plane when geometries exist
    active_zone_geoms = {
        z["zone_id"]: zone_geoms[z["zone_id"]]
        for z in zone_results
        if z["zone_id"] in zone_geoms
    }
    analysis_crs_str: str | None = None
    overlay_features: list[dict[str, Any]] = []

    if active_zone_geoms:
        plane = build_analysis_plane(
            list(active_zone_geoms.values()),
            crs=crs,
            analysis_crs=norm_crs,
        )
        analysis_crs_str = plane.dst.to_string()
        for z in zone_results:
            raw_geom = active_zone_geoms.get(z["zone_id"])
            if raw_geom is None:
                continue
            geom_proj = _ensure_valid(plane.project(raw_geom))
            geom_out = safe_geojson_output(plane, geom_proj)
            if geom_out is None:
                continue
            overlay_features.append({
                "type": "Feature",
                "geometry": geom_out,
                "properties": {
                    "layer": "vitality_tidal_zone",
                    "zone_id": z["zone_id"],
                    "typology": z["typology"],
                    "night_vitality_retention_pct": z["night_vitality_retention_pct"],
                    "diurnal_shannon_entropy": z["diurnal_shannon_entropy"],
                    "tidal_amplitude_ratio": z["tidal_amplitude_ratio"],
                    "total_count": z["total_count"],
                },
            })

    return {
        "operator_rev": VITALITY_TIDAL_REV,
        "analysis_crs": analysis_crs_str,
        "status": "ok",
        "reason_code": "OK",
        "missing_inputs": [],
        "aggregation_mode": "sum_by_zone_period",
        "observed_periods": observed_periods,
        "period_count": len(observed_periods),
        "zone_count": len(zone_results),
        "district_typology": district_typology,
        "district_metrics": district_summary,
        "zones": zone_results,
        "typology_counts": typology_counts,
        "hollow_night_zone_ids": hollow_ids,
        "dormitory_zone_ids": dormitory_ids,
        "inactive_zone_ids": inactive_ids,
        "warnings": _dedup_list(warnings),
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# DuckDB Persistence: VitalityTidalStore (harness-proposals.duckdb)
# ---------------------------------------------------------------------------
def _init_vitality_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS vitality_tidal_profiles (
            project_id VARCHAR NOT NULL,
            profile_id VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            district_typology VARCHAR,
            operator_rev VARCHAR NOT NULL,
            analysis_crs VARCHAR,
            boundary_revision VARCHAR,
            project_version BIGINT,
            note VARCHAR,
            request_json VARCHAR NOT NULL,
            result_json VARCHAR NOT NULL,
            result_digest VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, profile_id)
        )
    """)


def _decode_json_dict(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str):
        raise StoreError("CORRUPT_VITALITY_PROFILE", status_code=500)
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise StoreError("CORRUPT_VITALITY_PROFILE", status_code=500) from exc
    if not isinstance(parsed, dict):
        raise StoreError("CORRUPT_VITALITY_PROFILE", status_code=500)
    return parsed


def _parse_store_limit(limit: Any) -> int:
    return parse_store_limit(limit, default=None)


class VitalityTidalStore:
    """Persists diurnal vitality tidal diagnostic profiles inside <project_dir>/harness-proposals.duckdb.

    Read methods (`list_profiles`, `get_profile`) strictly open DuckDB with `read_only=True`
    and check `_table_exists_ro`, guaranteeing 0-byte SHA-256 file immutability on reads.
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_summary(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "profile_id": row[1],
            "status": row[2],
            "reason_code": row[3],
            "district_typology": row[4],
            "operator_rev": row[5],
            "analysis_crs": row[6],
            "boundary_revision": row[7],
            "project_version": row[8],
            "note": row[9],
            "result": _decode_json_dict(row[10]),
            "result_digest": row[11],
            "created_at": row[12],
        }

    def save_profile(
        self,
        *,
        request_payload: dict[str, Any],
        result: dict[str, Any],
        profile_id: str | None = None,
        boundary_revision: str | None = None,
        project_version: int | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        # Defense-in-depth: scan before type checks so non-dict PII payloads still raise PII_COLUMN_FORBIDDEN
        assert_no_pii_payload(request_payload, _path="$request")
        assert_no_pii_payload(result, _path="$result")
        if note is not None:
            assert_no_pii_payload(note, _path="$note")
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

        clean_id = (
            _check_ref(profile_id, "INVALID_PROFILE_ID")
            if profile_id is not None
            else f"vtp_{uuid4().hex[:12]}"
        )
        now = _now_iso()
        status = str(result.get("status") or "insufficient_data")[:32]
        reason_code = str(result.get("reason_code") or "")[:64]
        district_typology = (
            str(result["district_typology"])[:48]
            if result.get("district_typology") is not None
            else None
        )
        op_rev = str(result.get("operator_rev") or VITALITY_TIDAL_REV)[:48]
        clean_note = (str(note).strip()[:500] or None) if note is not None else None
        req_json = _encode(request_payload)
        res_json = _encode(result)
        res_digest = _digest(result)

        with _DB_LOCK:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_vitality_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    db.execute(
                        """
                        INSERT INTO vitality_tidal_profiles(
                            project_id, profile_id, status, reason_code, district_typology, operator_rev,
                            analysis_crs, boundary_revision, project_version, note,
                            request_json, result_json, result_digest, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            clean_id,
                            status,
                            reason_code,
                            district_typology,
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
                    raise StoreError("DUPLICATE_PROFILE_ID", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "project_id": self.project_id,
            "profile_id": clean_id,
            "status": status,
            "reason_code": reason_code,
            "district_typology": district_typology,
            "operator_rev": op_rev,
            "result_digest": res_digest,
            "created_at": now,
        }

    def list_profiles(self, limit: int = 30) -> list[dict[str, Any]]:
        cap = _parse_store_limit(limit)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "vitality_tidal_profiles"):
                    return []
                rows = db.execute(
                    """
                    SELECT project_id, profile_id, status, reason_code, district_typology, operator_rev,
                           analysis_crs, boundary_revision, project_version, note,
                           result_json, result_digest, created_at
                    FROM vitality_tidal_profiles
                    WHERE project_id = ?
                    ORDER BY created_at DESC, profile_id DESC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                summaries: list[dict[str, Any]] = []
                for row in rows:
                    try:
                        summaries.append(self._row_to_summary(row))
                    except StoreError:
                        continue
                return summaries

    def get_profile(self, profile_id: str) -> dict[str, Any] | None:
        clean_id = _check_ref(profile_id, "INVALID_PROFILE_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "vitality_tidal_profiles"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, profile_id, status, reason_code, district_typology, operator_rev,
                           analysis_crs, boundary_revision, project_version, note,
                           request_json, result_json, result_digest, created_at
                    FROM vitality_tidal_profiles
                    WHERE project_id = ? AND profile_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                if row is None:
                    return None
                return {
                    "project_id": row[0],
                    "profile_id": row[1],
                    "status": row[2],
                    "reason_code": row[3],
                    "district_typology": row[4],
                    "operator_rev": row[5],
                    "analysis_crs": row[6],
                    "boundary_revision": row[7],
                    "project_version": row[8],
                    "note": row[9],
                    "request": _decode_json_dict(row[10]),
                    "result": _decode_json_dict(row[11]),
                    "result_digest": row[12],
                    "created_at": row[13],
                }
