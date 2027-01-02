"""Global 12-Jurisdiction Statutory & Zoning Regulation Packs and 9 Universal Dynamic Geometric Operators (OP1-OP9).

Strict architectural invariants:
- Pure deterministic metric-CRS computation reusing `build_analysis_plane` from `harness_planning`.
- All mutable project profile persistence (`local_regulation_profiles`) lives strictly inside
  `<project_dir>/harness-proposals.duckdb` via `_DB_LOCK` and `_DB_CONFIG` from `harness_sp1.store`.
  NEVER opens or mutates `workspace.duckdb` or `project-materials.duckdb`.
- Grounded honesty (C3): whenever an operator's required geometric input or denominator is absent
  (e.g. `front_road_width_m`, `surface_areas_m2`, `roads`, `slope_geoms`, `arcade_frontage_ratio_pct`),
  strictly emits `status="insufficient_data"` with explicit `missing_inputs` (NEVER substitutes `0` or fake `ok`).
- Enforces active human-locked upper-level statutory planning conditions (`locked_conditions` or
  `conditions_ledger.resolve_effective_planning_conditions`) as immutable hard bounds.
"""
from __future__ import annotations

from contextlib import closing
import copy
import json
import math
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import shapely
from shapely import STRtree
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import nearest_points, unary_union
import yaml

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _now_iso,
    _num,
    _opt_float,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_planning.conditions_ledger import (
    _safe_rollback,
    resolve_effective_planning_conditions,
)
from desktop.backend.harness_planning.sunlight_fire import (
    HIGH_RISE_THRESHOLD_M,
    MIN_SOLAR_ALTITUDE_DEG,
    STANDARD_DAYS,
    _is_nearly_convex_polygon,
    _resolve_hemisphere,
    _sample_west_facade_points,
    cast_shadow_polygon,
    shadow_vector,
    solar_position,
)
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS
from desktop.backend.harness_sp1.store import (
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _encode,
    _init_tables,
)

GLOBAL_REGULATIONS_REV = "l6a-global-regulations.v1"
LOCAL_PACKS_DIR = Path(__file__).resolve().parent / "local_packs"

CANONICAL_GLOBAL_PACK_ORDER: tuple[str, ...] = (
    "cn_northeast_severe_cold",
    "cn_north_cold",
    "cn_east_yangtze",
    "cn_south_subtropical",
    "cn_southwest_mountain",
    "jp_bsa_slant_shadow",
    "sg_tropical_ura",
    "eu_continental_baunvo",
    "uk_bre_daylight",
    "us_sky_exposure_fbc",
    "mena_arid_courtyard",
    "sh_aus_latam_solar",
)
EXPECTED_GLOBAL_PACK_IDS: frozenset[str] = frozenset(CANONICAL_GLOBAL_PACK_ORDER)

OPERATOR_IDS: tuple[str, ...] = (
    "OP1_PIECEWISE_SETBACK",
    "OP2_SLANT_SKY_EXPOSURE_PLANE",
    "OP3_PROPORTIONAL_SEPARATION_ABSTAND",
    "OP4_FACADE_WIDTH_AND_PERMEABILITY",
    "OP5_BUILD_TO_ZONE_FRONTAGE",
    "OP6_TOWER_COVERAGE_AND_ROAD_FAR",
    "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN",
    "OP8_BIOTOPE_GNPR_AND_GFA_EXEMPTION_BONUS",
    "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY",
)

BAF_SURFACE_WEIGHTS: dict[str, float] = {
    "natural_soil_green": 1.0,
    "deep_soil_over_slab": 0.7,
    "shallow_soil_over_slab": 0.5,
    "green_roof": 0.5,
    "vertical_greenery": 0.3,
    "permeable_paving": 0.3,
}

_ALLOWED_FAMILIES = frozenset({"CN", "JP", "SG", "EU", "UK", "US", "MENA", "SH"})
_ALLOWED_HEMISPHERES = frozenset({"northern", "southern", "equatorial"})
_ALLOWED_SOLAR_DAYS = frozenset(STANDARD_DAYS.keys())
_MAX_ISOCHRONE_PTS_PER_RING = 1500
_MAX_VIOLATION_OVERLAY_FEATURES = 200
_REQUIRED_TOP_KEYS = frozenset({
    "pack_id",
    "title_zh",
    "title_en",
    "jurisdiction_family",
    "hemisphere_default",
    "representative_cities",
    "source_standards",
    "solar",
    "parameters",
})
_ALLOWED_SOLAR_KEYS = frozenset({
    "standard_day",
    "required_hours",
    "special_sensitive_day",
    "special_sensitive_hours",
    "open_space_day",
    "min_open_space_sun_pct",
    "old_city_renewal_min_hours",
})
_HOUR_SOLAR_KEYS = frozenset({
    "required_hours",
    "special_sensitive_hours",
    "old_city_renewal_min_hours",
})
_ALLOWED_PARAM_KEYS = frozenset({
    "setback_road_b0_m",
    "setback_road_h0_m",
    "setback_road_k_h",
    "setback_road_k_w",
    "setback_lot_b0_m",
    "setback_lot_h0_m",
    "setback_lot_k_h",
    "setback_water_blueline_m",
    "slant_road_base_h_m",
    "slant_road_slope",
    "slant_lot_base_h_m",
    "slant_lot_slope",
    "slant_poleward_base_h_m",
    "slant_poleward_slope",
    "sep_alpha_h",
    "sep_d0_m",
    "sep_gable_multi_m",
    "sep_gable_high_m",
    "sep_privacy_tiers_m",
    "max_continuous_facade_width_m",
    "facade_merge_gap_m",
    "min_permeability_pct",
    "btz_min_setback_m",
    "btz_max_setback_m",
    "btz_min_frontage_pct",
    "btz_max_frontage_pct",
    "max_tower_coverage_pct",
    "min_tower_stepback_m",
    "road_width_far_coeff",
    "shadow_isochrone_5m_max_h",
    "shadow_isochrone_10m_max_h",
    "min_baf_score",
    "max_exempt_gfa_pct",
    "max_pops_bonus_far_pct",
    "target_canyon_hw_min",
    "target_canyon_hw_max",
    "max_west_exposure_hours",
    "min_arcade_continuity_pct",
    "slope_setback_min_m",
    "slope_setback_height_ratio",
})
_NON_NULL_PARAM_KEYS = frozenset({
    "setback_road_b0_m",
    "setback_road_h0_m",
    "setback_road_k_h",
    "setback_road_k_w",
    "setback_lot_b0_m",
    "setback_lot_h0_m",
    "setback_lot_k_h",
    "sep_alpha_h",
    "sep_d0_m",
    "sep_gable_multi_m",
    "sep_gable_high_m",
    "max_continuous_facade_width_m",
})
_PCT_PARAM_KEYS = frozenset({
    "min_permeability_pct",
    "btz_min_frontage_pct",
    "btz_max_frontage_pct",
    "max_tower_coverage_pct",
    "max_exempt_gfa_pct",
    "min_arcade_continuity_pct",
})
_HOUR_PARAM_KEYS = frozenset({
    "shadow_isochrone_5m_max_h",
    "shadow_isochrone_10m_max_h",
    "max_west_exposure_hours",
})

_CN_PROVINCE_TO_PACK: dict[str, str] = {
    **{c: "cn_northeast_severe_cold" for c in ("210000", "220000", "230000", "150000")},
    **{
        c: "cn_north_cold"
        for c in (
            "110000",
            "120000",
            "130000",
            "140000",
            "370000",
            "410000",
            "610000",
            "620000",
            "630000",
            "640000",
            "650000",
        )
    },
    **{
        c: "cn_east_yangtze"
        for c in ("310000", "320000", "330000", "340000", "360000", "420000", "430000")
    },
    **{
        c: "cn_south_subtropical"
        for c in ("350000", "440000", "450000", "460000", "710000", "810000", "820000")
    },
    **{c: "cn_southwest_mountain" for c in ("500000", "510000", "520000", "530000", "540000")},
}

_COUNTRY_CODE_TO_PACK: dict[str, str] = {
    "JP": "jp_bsa_slant_shadow",
    "SG": "sg_tropical_ura",
    "MY": "sg_tropical_ura",
    "ID": "sg_tropical_ura",
    "BN": "sg_tropical_ura",
    "GB": "uk_bre_daylight",
    "UK": "uk_bre_daylight",
    "IE": "uk_bre_daylight",
    "DE": "eu_continental_baunvo",
    "FR": "eu_continental_baunvo",
    "AT": "eu_continental_baunvo",
    "CH": "eu_continental_baunvo",
    "NL": "eu_continental_baunvo",
    "BE": "eu_continental_baunvo",
    "IT": "eu_continental_baunvo",
    "ES": "eu_continental_baunvo",
    "PT": "eu_continental_baunvo",
    "PL": "eu_continental_baunvo",
    "SE": "eu_continental_baunvo",
    "DK": "eu_continental_baunvo",
    "US": "us_sky_exposure_fbc",
    "CA": "us_sky_exposure_fbc",
    "AE": "mena_arid_courtyard",
    "SA": "mena_arid_courtyard",
    "EG": "mena_arid_courtyard",
    "QA": "mena_arid_courtyard",
    "KW": "mena_arid_courtyard",
    "OM": "mena_arid_courtyard",
    "BH": "mena_arid_courtyard",
    "AU": "sh_aus_latam_solar",
    "NZ": "sh_aus_latam_solar",
    "BR": "sh_aus_latam_solar",
    "ZA": "sh_aus_latam_solar",
    "AR": "sh_aus_latam_solar",
    "CL": "sh_aus_latam_solar",
}

_PACK_CACHE: dict[str, dict[str, Any]] = {}


# ---------------------------------------------------------------------------
# 1. YAML Pack Loading, Schema Validation & Custom Override Merge
# ---------------------------------------------------------------------------


def _validate_privacy_tiers(raw: Any) -> list[list[float]] | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or not raw:
        raise ValueError("INVALID_PRIVACY_TIERS")
    out: list[list[float]] = []
    for entry in raw:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            raise ValueError("INVALID_PRIVACY_TIERS")
        fl, dist = entry[0], entry[1]
        if not _num(fl) or not _num(dist) or float(fl) <= 0 or float(dist) < 0:
            raise ValueError("INVALID_PRIVACY_TIERS")
        out.append([int(round(float(fl))), float(dist)])
    out.sort(key=lambda item: item[0])
    return out


def _validate_param_value(key: str, val: Any) -> Any:
    if key == "sep_privacy_tiers_m":
        return _validate_privacy_tiers(val)
    if val is None:
        if key in _NON_NULL_PARAM_KEYS:
            raise ValueError(f"INVALID_PACK_PARAMETER:{key}")
        return None
    if not _num(val):
        raise ValueError(f"INVALID_PACK_PARAMETER:{key}")
    fv = float(val)
    if fv < 0.0:
        raise ValueError(f"INVALID_PACK_PARAMETER:{key}")
    if key in _PCT_PARAM_KEYS and fv > 100.0:
        raise ValueError(f"INVALID_PACK_PARAMETER:{key}")
    if key in _HOUR_PARAM_KEYS and fv > 24.0:
        raise ValueError(f"INVALID_PACK_PARAMETER:{key}")
    return fv


def _validate_solar_value(key: str, val: Any) -> Any:
    if key in ("standard_day", "special_sensitive_day", "open_space_day"):
        if not isinstance(val, str) or val not in _ALLOWED_SOLAR_DAYS:
            raise ValueError(f"INVALID_SOLAR_DAY:{key}")
        return val
    if val is None:
        if key in ("min_open_space_sun_pct", "old_city_renewal_min_hours"):
            return None
        raise ValueError(f"INVALID_SOLAR_VALUE:{key}")
    if not _num(val):
        raise ValueError(f"INVALID_SOLAR_VALUE:{key}")
    fv = float(val)
    if fv < 0.0:
        raise ValueError(f"INVALID_SOLAR_VALUE:{key}")
    if key == "min_open_space_sun_pct" and fv > 100.0:
        raise ValueError(f"INVALID_SOLAR_VALUE:{key}")
    if key in _HOUR_SOLAR_KEYS and fv > 24.0:
        raise ValueError(f"INVALID_SOLAR_VALUE:{key}")
    return fv


def _validate_pack_cross_fields(params: dict[str, Any]) -> None:
    btz_min = params.get("btz_min_setback_m")
    btz_max = params.get("btz_max_setback_m")
    if btz_min is not None and btz_max is not None and float(btz_min) > float(btz_max):
        raise ValueError("INVALID_PACK_RANGE:btz_setback_m")
    fr_min = params.get("btz_min_frontage_pct")
    fr_max = params.get("btz_max_frontage_pct")
    if fr_min is not None and fr_max is not None and float(fr_min) > float(fr_max):
        raise ValueError("INVALID_PACK_RANGE:btz_frontage_pct")
    hw_min = params.get("target_canyon_hw_min")
    hw_max = params.get("target_canyon_hw_max")
    if hw_min is not None and hw_max is not None and float(hw_min) > float(hw_max):
        raise ValueError("INVALID_PACK_RANGE:target_canyon_hw")


def _validate_pack_schema(raw: Any, expected_id: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"INVALID_PACK_YAML:{expected_id}")
    missing = _REQUIRED_TOP_KEYS - set(raw.keys())
    if missing:
        raise ValueError(f"MISSING_PACK_KEYS:{expected_id}:{sorted(missing)}")
    if str(raw["pack_id"]) != expected_id:
        raise ValueError(f"PACK_ID_MISMATCH:{expected_id}:{raw['pack_id']}")
    if raw["jurisdiction_family"] not in _ALLOWED_FAMILIES:
        raise ValueError(f"INVALID_JURISDICTION_FAMILY:{expected_id}")
    if raw["hemisphere_default"] not in _ALLOWED_HEMISPHERES:
        raise ValueError(f"INVALID_HEMISPHERE:{expected_id}")
    if not isinstance(raw["representative_cities"], list) or not raw["representative_cities"]:
        raise ValueError(f"INVALID_REPRESENTATIVE_CITIES:{expected_id}")
    if not isinstance(raw["source_standards"], list) or not raw["source_standards"]:
        raise ValueError(f"INVALID_SOURCE_STANDARDS:{expected_id}")

    raw_solar = raw.get("solar")
    if not isinstance(raw_solar, dict):
        raise ValueError(f"INVALID_SOLAR_SECTION:{expected_id}")
    unknown_solar = set(raw_solar.keys()) - _ALLOWED_SOLAR_KEYS
    missing_solar = _ALLOWED_SOLAR_KEYS - set(raw_solar.keys())
    if unknown_solar or missing_solar:
        raise ValueError(f"INVALID_SOLAR_SCHEMA:{expected_id}")
    clean_solar = {k: _validate_solar_value(k, raw_solar[k]) for k in sorted(_ALLOWED_SOLAR_KEYS)}

    raw_params = raw.get("parameters")
    if not isinstance(raw_params, dict):
        raise ValueError(f"INVALID_PARAMETERS_SECTION:{expected_id}")
    unknown_params = set(raw_params.keys()) - _ALLOWED_PARAM_KEYS
    missing_params = _ALLOWED_PARAM_KEYS - set(raw_params.keys())
    if unknown_params or missing_params:
        raise ValueError(f"INVALID_PARAMETERS_SCHEMA:{expected_id}:{sorted(missing_params or unknown_params)}")
    clean_params = {k: _validate_param_value(k, raw_params[k]) for k in sorted(_ALLOWED_PARAM_KEYS)}
    _validate_pack_cross_fields(clean_params)

    return {
        "pack_id": expected_id,
        "title_zh": str(raw["title_zh"]).strip(),
        "title_en": str(raw["title_en"]).strip(),
        "jurisdiction_family": str(raw["jurisdiction_family"]),
        "hemisphere_default": str(raw["hemisphere_default"]),
        "representative_cities": [str(c) for c in raw["representative_cities"]],
        "source_standards": [str(s) for s in raw["source_standards"]],
        "solar": clean_solar,
        "parameters": clean_params,
    }


def _load_base_pack(pack_id: str) -> dict[str, Any]:
    pid = str(pack_id or "").strip()
    if pid not in EXPECTED_GLOBAL_PACK_IDS:
        raise ValueError(f"UNKNOWN_GLOBAL_PACK:{pid}")
    cached = _PACK_CACHE.get(pid)
    if cached is not None:
        return copy.deepcopy(cached)
    yaml_path = LOCAL_PACKS_DIR / f"{pid}.yaml"
    if not yaml_path.exists():
        raise FileNotFoundError(f"MISSING_GLOBAL_PACK_YAML:{yaml_path}")
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    validated = _validate_pack_schema(raw, pid)
    _PACK_CACHE[pid] = validated
    return copy.deepcopy(validated)


def _apply_pack_overrides(pack: dict[str, Any], overrides: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, Any]]:
    if not overrides:
        return pack, {}
    if not isinstance(overrides, dict):
        raise ValueError("INVALID_OVERRIDES_DICT")

    applied: dict[str, Any] = {}
    nested_params = overrides.get("parameters")
    nested_solar = overrides.get("solar")

    if nested_params is not None:
        if not isinstance(nested_params, dict):
            raise ValueError("INVALID_PARAMETER_OVERRIDES")
        param_applied: dict[str, Any] = {}
        for k, v in nested_params.items():
            if k not in _ALLOWED_PARAM_KEYS:
                raise ValueError(f"UNKNOWN_OVERRIDE_PARAMETER:{k}")
            clean_v = _validate_param_value(k, v)
            pack["parameters"][k] = clean_v
            param_applied[k] = clean_v
        if param_applied:
            applied["parameters"] = param_applied

    if nested_solar is not None:
        if not isinstance(nested_solar, dict):
            raise ValueError("INVALID_SOLAR_OVERRIDES")
        solar_applied: dict[str, Any] = {}
        for k, v in nested_solar.items():
            if k not in _ALLOWED_SOLAR_KEYS:
                raise ValueError(f"UNKNOWN_OVERRIDE_SOLAR:{k}")
            clean_v = _validate_solar_value(k, v)
            pack["solar"][k] = clean_v
            solar_applied[k] = clean_v
        if solar_applied:
            applied["solar"] = solar_applied

    for k, v in overrides.items():
        if k in ("parameters", "solar"):
            continue
        if k in _ALLOWED_PARAM_KEYS:
            clean_v = _validate_param_value(k, v)
            pack["parameters"][k] = clean_v
            applied.setdefault("parameters", {})[k] = clean_v
        elif k in _ALLOWED_SOLAR_KEYS:
            clean_v = _validate_solar_value(k, v)
            pack["solar"][k] = clean_v
            applied.setdefault("solar", {})[k] = clean_v
        else:
            raise ValueError(f"UNKNOWN_OVERRIDE_KEY:{k}")

    _validate_pack_cross_fields(pack["parameters"])
    return pack, applied


def load_global_regulation_pack(pack_id: str, *, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Load and validate one of the 12 built-in global packs, deep-merging optional allowed overrides."""
    pack = _load_base_pack(pack_id)
    pack, applied = _apply_pack_overrides(pack, overrides)
    pack["custom_overrides"] = applied
    return pack


def list_global_regulation_packs() -> list[dict[str, Any]]:
    """Return all 12 built-in global statutory/zoning regulation packs in canonical order."""
    return [load_global_regulation_pack(pid) for pid in CANONICAL_GLOBAL_PACK_ORDER]


# ---------------------------------------------------------------------------
# 2. Global Coordinate & Adcode Recommender
# ---------------------------------------------------------------------------


def recommend_global_pack(
    lon: float,
    lat: float,
    *,
    province_code: str | None = None,
    country_code: str | None = None,
) -> dict[str, Any]:
    """Recommend the canonical global regulation pack by China adcode, ISO country code, or (lon, lat)."""
    if not _num(lon) or not _num(lat):
        raise ValueError("INVALID_COORDINATES")
    lon_f = float(lon)
    lat_f = float(lat)
    if not (-180.0 <= lon_f <= 180.0 and -90.0 <= lat_f <= 90.0):
        raise ValueError("COORDINATES_OUT_OF_RANGE")

    pack_id: str | None = None
    matched_by = "coordinates"
    reason = ""

    # 1. Explicit China 6-digit GB/T 2260 adcode (also accepts city adcodes via first 2 digits)
    if province_code is not None and str(province_code).strip():
        raw_code = str(province_code).strip()
        norm_code = raw_code[:2] + "0000" if len(raw_code) >= 2 and raw_code[:2].isdigit() else raw_code
        if raw_code in _CN_PROVINCE_TO_PACK:
            pack_id = _CN_PROVINCE_TO_PACK[raw_code]
            matched_by = "province_code"
            reason = f"Matched China GB/T 2260 province_code={raw_code}"
        elif norm_code in _CN_PROVINCE_TO_PACK:
            pack_id = _CN_PROVINCE_TO_PACK[norm_code]
            matched_by = "province_code"
            reason = f"Matched China GB/T 2260 province prefix={norm_code}"

    # 2. Explicit ISO country_code (non-CN directly mapped; CN falls through to China regional split)
    cc_clean = str(country_code).strip().upper() if country_code else ""
    if pack_id is None and cc_clean and cc_clean in _COUNTRY_CODE_TO_PACK:
        pack_id = _COUNTRY_CODE_TO_PACK[cc_clean]
        matched_by = "country_code"
        reason = f"Matched country_code={cc_clean}"

    # 3. Deterministic coordinate bounding boxes (Spec §2.2.B)
    if pack_id is None:
        if lat_f < -5.0:
            pack_id = "sh_aus_latam_solar"
            reason = "Southern Hemisphere latitude (< -5°)"
        elif (
            128.0 <= lon_f <= 146.5
            and 24.0 <= lat_f <= 46.0
            and not (lon_f <= 135.5 and lat_f >= 41.5)
        ):
            pack_id = "jp_bsa_slant_shadow"
            reason = "Japan archipelago bounding region"
        elif 95.0 <= lon_f <= 125.0 and -5.0 <= lat_f <= 12.0:
            pack_id = "sg_tropical_ura"
            reason = "Equatorial Southeast Asia bounding region"
        elif -11.0 <= lon_f <= 2.2 and 49.5 <= lat_f <= 61.0:
            pack_id = "uk_bre_daylight"
            reason = "UK & Ireland bounding region"
        elif -10.0 <= lon_f <= 32.0 and 35.0 <= lat_f <= 70.0:
            pack_id = "eu_continental_baunvo"
            reason = "Continental Europe bounding region"
        elif -140.0 <= lon_f <= -52.0 and 15.0 <= lat_f <= 68.0:
            pack_id = "us_sky_exposure_fbc"
            reason = "North America bounding region"
        elif 24.0 <= lon_f <= 62.0 and 12.0 <= lat_f <= 35.0:
            pack_id = "mena_arid_courtyard"
            reason = "Middle East & North Africa bounding region"
        elif 73.0 <= lon_f <= 135.5 and 18.0 <= lat_f <= 53.6:
            if lat_f >= 40.5 and lon_f >= 118.0:
                pack_id = "cn_northeast_severe_cold"
                reason = "China Northeast Severe Cold Zone I"
            elif lon_f <= 109.5 and lat_f <= 33.5:
                pack_id = "cn_southwest_mountain"
                reason = "China Southwest Mountain Zone III/V"
            elif lat_f <= 25.5:
                pack_id = "cn_south_subtropical"
                reason = "China South Subtropical Zone IV / HK SBD"
            elif lon_f > 109.5 and 25.5 < lat_f <= 34.5:
                pack_id = "cn_east_yangtze"
                reason = "China Yangtze Delta Zone III"
            else:
                pack_id = "cn_north_cold"
                reason = "China North/Northwest Cold Zone II"
        else:
            matched_by = "global_fallback"
            if abs(lat_f) <= 12.0:
                pack_id = "sg_tropical_ura"
                reason = "Global equatorial latitude fallback"
            elif lat_f < 0.0:
                pack_id = "sh_aus_latam_solar"
                reason = "Global Southern Hemisphere fallback"
            else:
                pack_id = "eu_continental_baunvo"
                reason = "Global Northern Hemisphere temperate fallback"

    pack = load_global_regulation_pack(pack_id)
    return {
        "pack_id": pack["pack_id"],
        "title_zh": pack["title_zh"],
        "title_en": pack["title_en"],
        "jurisdiction_family": pack["jurisdiction_family"],
        "hemisphere": _resolve_hemisphere(lat_f),
        "matched_by": matched_by,
        "reason": reason,
        "lon": round(lon_f, 6),
        "lat": round(lat_f, 6),
        "province_code": province_code,
        "country_code": country_code,
    }


# ---------------------------------------------------------------------------
# 3. Isolated DuckDB Persistence (`local_regulation_profiles`)
# ---------------------------------------------------------------------------


def _table_exists_ro(db: duckdb.DuckDBPyConnection, table_name: str) -> bool:
    row = db.execute(
        """
        SELECT 1 FROM information_schema.tables
        WHERE table_catalog = current_database() AND table_schema = 'main' AND table_name = ?
        LIMIT 1
        """,
        [table_name],
    ).fetchone()
    return row is not None


def _init_regulation_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS local_regulation_profiles (
            project_id VARCHAR PRIMARY KEY,
            pack_id VARCHAR NOT NULL,
            custom_overrides_json VARCHAR NOT NULL,
            updated_at VARCHAR NOT NULL
        )
    """)


class LocalRegulationProfileStore:
    """Persists active project regulation pack + overrides strictly inside `<project_dir>/harness-proposals.duckdb`."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    def get_profile(self) -> dict[str, Any] | None:
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "local_regulation_profiles"):
                    return None
                row = db.execute(
                    """
                    SELECT pack_id, custom_overrides_json, updated_at
                    FROM local_regulation_profiles
                    WHERE project_id = ?
                    """,
                    [self.project_id],
                ).fetchone()
                if row is None:
                    return None
                pack_id = str(row[0])
                overrides = json.loads(row[1]) if row[1] else {}
                effective = load_global_regulation_pack(pack_id, overrides=overrides)
                return {
                    "project_id": self.project_id,
                    "pack_id": pack_id,
                    "custom_overrides": overrides,
                    "updated_at": str(row[2]),
                    "effective_pack": effective,
                }

    def save_profile(
        self,
        pack_id: str,
        custom_overrides: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        effective = load_global_regulation_pack(pack_id, overrides=custom_overrides)
        clean_overrides = effective.get("custom_overrides") or {}
        now = _now_iso()
        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_regulation_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    db.execute(
                        "DELETE FROM local_regulation_profiles WHERE project_id = ?",
                        [self.project_id],
                    )
                    db.execute(
                        """
                        INSERT INTO local_regulation_profiles(
                            project_id, pack_id, custom_overrides_json, updated_at
                        ) VALUES (?, ?, ?, ?)
                        """,
                        [self.project_id, effective["pack_id"], _encode(clean_overrides), now],
                    )
                    db.execute("COMMIT")
                except Exception:
                    _safe_rollback(db)
                    raise
        return {
            "project_id": self.project_id,
            "pack_id": effective["pack_id"],
            "custom_overrides": clean_overrides,
            "updated_at": now,
            "effective_pack": effective,
        }


# ---------------------------------------------------------------------------
# 4. Geometry & Locked-Condition Helpers
# ---------------------------------------------------------------------------


def _resolve_locked_conditions(
    *,
    locked_conditions: dict[str, Any] | None,
    folder: Path | str | None,
    project_id: str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if folder is not None and project_id:
        eff, meta = resolve_effective_planning_conditions(folder, project_id, locked_conditions)
        if meta.get("locked_active"):
            return dict(eff), {
                "locked_active": True,
                "locked_revision": meta.get("locked_revision"),
                "conditions_digest": meta.get("conditions_digest"),
                "clamped_fields": list(meta.get("clamped_fields") or []),
                "locked_condition_enforced": bool(meta.get("locked_condition_enforced", False)),
            }
    if isinstance(locked_conditions, dict) and locked_conditions:
        return dict(locked_conditions), {
            "locked_active": True,
            "locked_revision": None,
            "conditions_digest": None,
            "clamped_fields": [],
            "locked_condition_enforced": False,
        }
    return {}, {
        "locked_active": False,
        "locked_revision": None,
        "conditions_digest": None,
        "clamped_fields": [],
        "locked_condition_enforced": False,
    }


def _record_clamped(locked_meta: dict[str, Any], field: str) -> None:
    if not locked_meta.get("locked_active"):
        return
    if field not in locked_meta["clamped_fields"]:
        locked_meta["clamped_fields"].append(field)
    locked_meta["locked_condition_enforced"] = True


def _parse_zoning_buildings(raw_buildings: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_buildings or []):
        if not isinstance(item, dict):
            continue
        geom_raw = item.get("geometry", item)
        try:
            geoms = extract_geometries(geom_raw, allowed_kinds=("Polygon", "MultiPolygon"))
        except _GEOM_ERRORS:
            continue
        if not geoms:
            continue
        wgs_geom = geoms[0]
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        bid = str(
            item.get("building_id")
            or item.get("id")
            or props.get("building_id")
            or props.get("id")
            or f"bldg_{idx + 1}"
        ).strip()
        name = str(item.get("name") or props.get("name") or bid).strip()[:120]
        height_m = _opt_float(item.get("height_m", props.get("height_m")))
        floors = _opt_float(item.get("floors", props.get("floors", props.get("floor"))))
        if height_m is None or height_m <= 0.0:
            if floors is not None and floors > 0.0:
                height_m = round(floors * 3.0, 2)
            else:
                continue
        floors_int = (
            max(1, int(round(floors)))
            if floors is not None and floors > 0.0
            else max(1, int(round(height_m / 3.0)))
        )
        role = str(item.get("role") or props.get("role") or "proposed").strip().lower()
        if role not in ("proposed", "context"):
            role = "proposed"

        podium_h = _opt_float(item.get("podium_height_m", props.get("podium_height_m")))
        tower_raw = item.get("tower_geometry", props.get("tower_geometry"))
        tower_wgs = None
        if tower_raw is not None:
            try:
                t_geoms = extract_geometries(tower_raw, allowed_kinds=("Polygon", "MultiPolygon"))
                if t_geoms:
                    tower_wgs = t_geoms[0]
            except _GEOM_ERRORS:
                tower_wgs = None

        gfa_override = _opt_float(item.get("gfa_m2", props.get("gfa_m2")))
        parsed.append({
            "building_id": bid,
            "name": name,
            "role": role,
            "height_m": round(float(height_m), 3),
            "floors": floors_int,
            "podium_height_m": round(float(podium_h), 3) if podium_h is not None and podium_h > 0.0 else None,
            "wgs_geom": wgs_geom,
            "tower_wgs": tower_wgs,
            "gfa_override_m2": gfa_override if gfa_override is not None and gfa_override > 0.0 else None,
        })
    return parsed


def _iter_polygons(geom) -> list[Polygon]:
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


def _edge_faces_target(seg: LineString, out_normal: tuple[float, float], target_union, max_dist_m: float) -> float | None:
    """Return distance to `target_union` if `seg` genuinely faces outward toward it within `max_dist_m`, else None."""
    if target_union is None or target_union.is_empty:
        return None
    mid = seg.interpolate(0.5, normalized=True)
    d_mid = float(mid.distance(target_union))
    if d_mid > max_dist_m:
        return None
    if d_mid <= 1e-4:
        overlap_len = float(seg.intersection(target_union.buffer(0.5)).length)
        return 0.0 if overlap_len >= 0.4 * float(seg.length) else None
    _, p_tgt = nearest_points(mid, target_union)
    dx = float(p_tgt.x) - float(mid.x)
    dy = float(p_tgt.y) - float(mid.y)
    dist = math.hypot(dx, dy)
    if dist <= 1e-6:
        return 0.0
    facing_cos = (dx / dist) * out_normal[0] + (dy / dist) * out_normal[1]
    if facing_cos < 0.35:
        return None
    return d_mid


def _extract_parcel_edge_records(
    parcel_proj,
    roads_union,
    water_union,
) -> list[dict[str, Any]]:
    """Classify each parcel exterior segment with outward/inward normals and edge class."""
    edges: list[dict[str, Any]] = []
    for raw_poly in _iter_polygons(parcel_proj):
        poly = orient(raw_poly, sign=1.0)
        coords = list(poly.exterior.coords)
        for i in range(len(coords) - 1):
            x0, y0 = float(coords[i][0]), float(coords[i][1])
            x1, y1 = float(coords[i + 1][0]), float(coords[i + 1][1])
            ex, ey = x1 - x0, y1 - y0
            seg_len = math.hypot(ex, ey)
            if seg_len < 0.1:
                continue
            seg = LineString([(x0, y0), (x1, y1)])
            tx, ty = ex / seg_len, ey / seg_len
            # CCW exterior: outward normal is (ty, -tx); inward normal is (-ty, tx)
            out_nx, out_ny = ty, -tx
            in_nx, in_ny = -ty, tx

            road_dist = _edge_faces_target(seg, (out_nx, out_ny), roads_union, 20.0)
            water_dist = _edge_faces_target(seg, (out_nx, out_ny), water_union, 15.0)
            if road_dist is not None and (water_dist is None or road_dist <= water_dist):
                edge_class = "road_frontage"
            elif water_dist is not None:
                edge_class = "water_blueline"
            else:
                edge_class = "lot_line"

            edges.append({
                "seg": seg,
                "p0": (x0, y0),
                "p1": (x1, y1),
                "length_m": seg_len,
                "tangent": (tx, ty),
                "out_normal": (out_nx, out_ny),
                "in_normal": (in_nx, in_ny),
                "edge_class": edge_class,
            })
    return edges


def _sample_polygon_perimeter_points(geom, *, step_m: float = 3.0) -> list[Point]:
    pts: list[Point] = []
    for poly in _iter_polygons(geom):
        coords = list(poly.exterior.coords)
        for i in range(len(coords) - 1):
            x0, y0 = float(coords[i][0]), float(coords[i][1])
            x1, y1 = float(coords[i + 1][0]), float(coords[i + 1][1])
            seg_len = math.hypot(x1 - x0, y1 - y0)
            if seg_len < 1e-4:
                continue
            n = max(1, int(math.ceil(seg_len / step_m)))
            for k in range(n):
                frac = k / n
                pts.append(Point(x0 + frac * (x1 - x0), y0 + frac * (y1 - y0)))
    return pts


def _sample_line_points(
    geom,
    *,
    step_m: float = 4.0,
    max_points: int = _MAX_ISOCHRONE_PTS_PER_RING,
) -> list[list[Point]]:
    """Sample ordered point sequences along each LineString component with adaptive step cap."""
    lines: list[LineString] = []
    if isinstance(geom, LineString):
        lines = [geom]
    elif isinstance(geom, MultiLineString):
        lines = list(geom.geoms)
    elif hasattr(geom, "geoms"):
        for sub in geom.geoms:
            if isinstance(sub, LineString):
                lines.append(sub)
            elif isinstance(sub, MultiLineString):
                lines.extend(sub.geoms)

    valid_lines = [line for line in lines if float(line.length) >= 0.5]
    total_len = sum(float(line.length) for line in valid_lines)
    eff_step = max(step_m, total_len / max_points) if (max_points > 0 and total_len > 0.0) else step_m

    sequences: list[list[Point]] = []
    for line in valid_lines:
        length = float(line.length)
        n = max(4, int(math.ceil(length / eff_step)))
        seq = [line.interpolate((k / n) * length) for k in range(n)]
        sequences.append(seq)
    return sequences


def _obb_long_axis(geom) -> tuple[tuple[float, float], float]:
    """Return `(unit_long_axis_xy, aspect_ratio)` of minimum rotated rectangle."""
    mrr = geom.minimum_rotated_rectangle
    if not isinstance(mrr, Polygon):
        return (1.0, 0.0), 1.0
    coords = list(mrr.exterior.coords)
    if len(coords) < 4:
        return (1.0, 0.0), 1.0
    e0 = (coords[1][0] - coords[0][0], coords[1][1] - coords[0][1])
    e1 = (coords[2][0] - coords[1][0], coords[2][1] - coords[1][1])
    l0 = math.hypot(e0[0], e0[1])
    l1 = math.hypot(e1[0], e1[1])
    if max(l0, l1) < 1e-6:
        return (1.0, 0.0), 1.0
    if l0 >= l1:
        ux, uy = e0[0] / l0, e0[1] / l0
        aspect = l0 / max(l1, 1e-6)
    else:
        ux, uy = e1[0] / l1, e1[1] / l1
        aspect = l1 / max(l0, 1e-6)
    return (ux, uy), aspect


def _project_interval(geom, axis: tuple[float, float]) -> tuple[float, float]:
    ux, uy = axis
    min_t = math.inf
    max_t = -math.inf
    for poly in _iter_polygons(geom):
        for x, y in poly.exterior.coords:
            t = float(x) * ux + float(y) * uy
            if t < min_t:
                min_t = t
            if t > max_t:
                max_t = t
    if not math.isfinite(min_t):
        return 0.0, 0.0
    return min_t, max_t


def _merge_intervals(intervals: list[tuple[float, float]], *, merge_gap: float = 0.0) -> list[tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda iv: (iv[0], iv[1]))
    merged: list[list[float]] = [[ordered[0][0], ordered[0][1]]]
    threshold = 1e-9 if merge_gap <= 0.0 else (merge_gap - 1e-9)
    for start, end in ordered[1:]:
        if start - merged[-1][1] < threshold:
            if end > merged[-1][1]:
                merged[-1][1] = end
        else:
            merged.append([start, end])
    return [(a, b) for a, b in merged]


def _nearest_segment_feature(plane, geom_a, geom_b, props: dict[str, Any]) -> dict[str, Any] | None:
    p_a, p_b = nearest_points(geom_a, geom_b)
    if p_a.distance(p_b) < 1e-4:
        c_a, c_b = geom_a.centroid, geom_b.centroid
        line = LineString([(c_a.x, c_a.y), (c_b.x, c_b.y)])
    else:
        line = LineString([(p_a.x, p_a.y), (p_b.x, p_b.y)])
    gj = safe_geojson_output(plane, line)
    if gj is None:
        return None
    return {"type": "Feature", "geometry": gj, "properties": props}


def _emit_capped_segment_overlays(
    plane,
    candidates: list[tuple[float, Any, Any, dict[str, Any]]],
    overlay_features: list[dict[str, Any]],
    *,
    cap: int = _MAX_VIOLATION_OVERLAY_FEATURES,
) -> None:
    if plane is None or not candidates:
        return
    ordered = (
        sorted(candidates, key=lambda item: item[0], reverse=True)[:cap]
        if len(candidates) > cap
        else candidates
    )
    for _, geom_a, geom_b, props in ordered:
        feat = _nearest_segment_feature(plane, geom_a, geom_b, props)
        if feat is not None:
            overlay_features.append(feat)


def _make_op_result(
    operator_id: str,
    title: str,
    status: str,
    *,
    applicable: bool = True,
    reason_code: str = "OK",
    missing_inputs: list[str] | None = None,
    metrics: dict[str, Any] | None = None,
    violations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "operator_id": operator_id,
        "title": title,
        "status": status,
        "applicable": applicable,
        "reason_code": reason_code,
        "missing_inputs": list(missing_inputs or []),
        "metrics": dict(metrics or {}),
        "violations": list(violations or []),
    }


# ---------------------------------------------------------------------------
# 5. Universal Dynamic Geometric Zoning Operators (OP1 - OP9)
# ---------------------------------------------------------------------------


def _eval_op1_piecewise_setback(
    *,
    params: dict[str, Any],
    parcel_proj,
    parcel_cov,
    proposed: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    water_union,
    front_road_width_m: float | None,
    locked_cond: dict[str, Any],
    locked_meta: dict[str, Any],
    plane,
    overlay_features: list[dict[str, Any]],
) -> dict[str, Any]:
    missing: list[str] = []
    if parcel_proj is None:
        missing.append("parcel_boundary")
    if not proposed:
        missing.append("buildings")
    if missing:
        return _make_op_result(
            "OP1_PIECEWISE_SETBACK",
            "分段高度/道路/蓝线退界",
            "insufficient_data",
            reason_code="MISSING_REQUIRED_GEOMETRY",
            missing_inputs=missing,
        )

    road_segs = [e["seg"] for e in edges if e["edge_class"] == "road_frontage"]
    water_segs = [e["seg"] for e in edges if e["edge_class"] == "water_blueline"]
    lot_segs = [e["seg"] for e in edges if e["edge_class"] == "lot_line"]

    k_w = float(params["setback_road_k_w"] or 0.0)
    if k_w > 0.0 and road_segs and (not _num(front_road_width_m) or float(front_road_width_m) <= 0.0):
        return _make_op_result(
            "OP1_PIECEWISE_SETBACK",
            "分段高度/道路/蓝线退界",
            "insufficient_data",
            reason_code="MISSING_FRONT_ROAD_WIDTH",
            missing_inputs=["front_road_width_m"],
        )

    locked_min_sb = _opt_float(locked_cond.get("min_setback_m")) or 0.0
    w_road = float(front_road_width_m) if (_num(front_road_width_m) and float(front_road_width_m) > 0.0) else 0.0
    violations: list[dict[str, Any]] = []
    overlay_cands: list[tuple[float, Any, Any, dict[str, Any]]] = []
    min_observed: dict[str, float | None] = {"road_frontage": None, "water_blueline": None, "lot_line": None}

    water_targets = water_segs
    if not water_targets and water_union is not None and params["setback_water_blueline_m"] is not None:
        water_targets = [water_union]

    # Pre-index each non-empty edge class with STRtree (O(log E) lookup)
    indexed_groups: list[tuple[str, list[Any], STRtree]] = []
    for cls_name, seg_list in (
        ("road_frontage", road_segs),
        ("water_blueline", water_targets),
        ("lot_line", lot_segs),
    ):
        if seg_list:
            indexed_groups.append((cls_name, seg_list, STRtree(seg_list)))

    road_b0 = float(params["setback_road_b0_m"])
    road_h0 = float(params["setback_road_h0_m"])
    road_kh = float(params["setback_road_k_h"])
    lot_b0 = float(params["setback_lot_b0_m"])
    lot_h0 = float(params["setback_lot_h0_m"])
    lot_kh = float(params["setback_lot_k_h"])
    water_bl = params["setback_water_blueline_m"]

    for b in proposed:
        for part_geom, part_h, part_name in b["parts"]:
            if not parcel_cov.covers(part_geom):
                req_enc = max(locked_min_sb, lot_b0)
                v = {
                    "building_id": b["building_id"],
                    "part": part_name,
                    "edge_class": "parcel_boundary",
                    "height_m": part_h,
                    "actual_setback_m": 0.0,
                    "required_setback_m": req_enc,
                    "deficit_m": round(req_enc, 3),
                    "reason": "PARCEL_BOUNDARY_ENCROACHMENT",
                }
                violations.append(v)
                continue

            for cls_name, seg_list, seg_tree in indexed_groups:
                nearest_idx = int(seg_tree.nearest(part_geom))
                best_seg = seg_list[nearest_idx]
                best_dist = float(part_geom.distance(best_seg))
                prev_min = min_observed[cls_name]
                if prev_min is None or best_dist < prev_min:
                    min_observed[cls_name] = round(best_dist, 3)

                if cls_name == "road_frontage":
                    base_req = road_b0 + road_kh * max(0.0, part_h - road_h0) + k_w * w_road
                elif cls_name == "water_blueline" and water_bl is not None:
                    base_req = float(water_bl)
                else:
                    base_req = lot_b0 + lot_kh * max(0.0, part_h - lot_h0)

                if locked_min_sb > base_req + 1e-6:
                    _record_clamped(locked_meta, "min_setback_m")
                s_req = max(locked_min_sb, base_req)

                if best_dist + 1e-6 < s_req:
                    deficit = round(s_req - best_dist, 3)
                    v = {
                        "building_id": b["building_id"],
                        "part": part_name,
                        "edge_class": cls_name,
                        "height_m": part_h,
                        "actual_setback_m": round(best_dist, 3),
                        "required_setback_m": round(s_req, 3),
                        "deficit_m": deficit,
                    }
                    violations.append(v)
                    overlay_cands.append((deficit, part_geom, best_seg, {"layer": "setback_violation", **v}))

    _emit_capped_segment_overlays(plane, overlay_cands, overlay_features)

    status = "blocked" if violations else "ok"
    return _make_op_result(
        "OP1_PIECEWISE_SETBACK",
        "分段高度/道路/蓝线退界",
        status,
        reason_code="SETBACK_VIOLATION" if violations else "OK",
        metrics={
            "min_road_setback_m": min_observed["road_frontage"],
            "min_water_setback_m": min_observed["water_blueline"],
            "min_lot_setback_m": min_observed["lot_line"],
            "road_edge_count": len(road_segs),
            "water_edge_count": len(water_segs),
            "lot_edge_count": len(lot_segs),
            "violation_count": len(violations),
        },
        violations=violations,
    )


def _eval_op2_slant_planes(
    *,
    params: dict[str, Any],
    parcel_proj,
    parcel_cov,
    proposed: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    site_lat_deg: float | None,
    front_road_width_m: float | None,
    plane,
    overlay_features: list[dict[str, Any]],
) -> dict[str, Any]:
    has_road_slant = params["slant_road_base_h_m"] is not None and params["slant_road_slope"] is not None
    has_lot_slant = params["slant_lot_base_h_m"] is not None and params["slant_lot_slope"] is not None
    has_pole_slant = params["slant_poleward_base_h_m"] is not None and params["slant_poleward_slope"] is not None
    if not (has_road_slant or has_lot_slant or has_pole_slant):
        return _make_op_result(
            "OP2_SLANT_SKY_EXPOSURE_PLANE",
            "3D斜线/天空暴露面/角平面",
            "ok",
            applicable=False,
            reason_code="NOT_APPLICABLE",
            metrics={"active_planes": []},
        )

    missing: list[str] = []
    if parcel_proj is None:
        missing.append("parcel_boundary")
    if not proposed:
        missing.append("buildings")
    if missing:
        return _make_op_result(
            "OP2_SLANT_SKY_EXPOSURE_PLANE",
            "3D斜线/天空暴露面/角平面",
            "insufficient_data",
            reason_code="MISSING_REQUIRED_GEOMETRY",
            missing_inputs=missing,
        )

    lat = float(site_lat_deg) if site_lat_deg is not None else 35.0
    road_edge_recs = [e for e in edges if e["edge_class"] == "road_frontage"]
    lot_edge_recs = [e for e in edges if e["edge_class"] == "lot_line"]

    # Poleward parcel boundary edges: North (ny > 0.25) for NH (lat >= 0), South (ny < -0.25) for SH (lat < 0)
    if lat >= 0.0:
        pole_edges = [e for e in edges if e["out_normal"][1] > 0.25]
        if not pole_edges and edges:
            pole_edges = [max(edges, key=lambda e: e["out_normal"][1])]
        pole_dir = "north"
    else:
        pole_edges = [e for e in edges if e["out_normal"][1] < -0.25]
        if not pole_edges and edges:
            pole_edges = [min(edges, key=lambda e: e["out_normal"][1])]
        pole_dir = "south"

    has_pos_road_w = _num(front_road_width_m) and float(front_road_width_m) > 0.0
    plane_specs: list[tuple[str, Any, list[dict[str, Any]], STRtree, float, float, float]] = []
    active_plane_names: list[str] = []
    if has_road_slant:
        active_plane_names.append("road")
        if not road_edge_recs:
            missing.append("roads")
        if not has_pos_road_w:
            missing.append("front_road_width_m")
        if road_edge_recs and has_pos_road_w:
            r_segs = [e["seg"] for e in road_edge_recs]
            plane_specs.append((
                "road",
                unary_union(r_segs),
                road_edge_recs,
                STRtree(r_segs),
                float(params["slant_road_base_h_m"]),
                float(params["slant_road_slope"]),
                float(front_road_width_m),
            ))

    if has_lot_slant:
        active_plane_names.append("lot")
        if lot_edge_recs:
            l_segs = [e["seg"] for e in lot_edge_recs]
            plane_specs.append((
                "lot",
                unary_union(l_segs),
                lot_edge_recs,
                STRtree(l_segs),
                float(params["slant_lot_base_h_m"]),
                float(params["slant_lot_slope"]),
                0.0,
            ))

    if has_pole_slant:
        active_plane_names.append("poleward")
        if pole_edges:
            pole_all_road = all(e["edge_class"] == "road_frontage" for e in pole_edges)
            pole_ref_offset = float(front_road_width_m) if (pole_all_road and has_pos_road_w) else 0.0
            p_segs = [e["seg"] for e in pole_edges]
            plane_specs.append((
                "poleward",
                unary_union(p_segs),
                pole_edges,
                STRtree(p_segs),
                float(params["slant_poleward_base_h_m"]),
                float(params["slant_poleward_slope"]),
                pole_ref_offset,
            ))

    # Cache perimeter sample arrays + inside-parcel masks once across all slant planes
    sampled_parts: list[tuple[str, str, float, list[Point], np.ndarray, np.ndarray]] = []
    if plane_specs:
        for b in proposed:
            for part_geom, part_h, part_name in b["parts"]:
                pts = _sample_polygon_perimeter_points(part_geom, step_m=3.0)
                if not pts:
                    continue
                pts_arr = np.array(pts, dtype=object)
                inside_mask = shapely.covers(parcel_cov, pts_arr)
                sampled_parts.append((b["building_id"], part_name, part_h, pts, pts_arr, inside_mask))

    violations: list[dict[str, Any]] = []
    overlay_cands: list[tuple[float, Any, Any, dict[str, Any]]] = []
    global_max_breach = 0.0
    evaluated_planes: list[str] = []

    for plane_type, ref_line, plane_edges, plane_tree, base_h, slope, d_ref in plane_specs:
        evaluated_planes.append(plane_type)
        for bid, part_name, part_h, pts, pts_arr, inside_mask in sampled_parts:
            dists = np.asarray(shapely.distance(pts_arr, ref_line), dtype=float)
            # Only negate d_v for points strictly on the outward side of THIS evaluated slant plane
            outside_indices = np.flatnonzero(~inside_mask)
            for idx_raw in outside_indices:
                pi = int(idx_raw)
                pt = pts[pi]
                e_rec = plane_edges[int(plane_tree.nearest(pt))]
                _, q_pt = nearest_points(pt, e_rec["seg"])
                out_nx, out_ny = e_rec["out_normal"]
                out_dot = (float(pt.x) - float(q_pt.x)) * out_nx + (float(pt.y) - float(q_pt.y)) * out_ny
                if out_dot > 1e-6:
                    dists[pi] = -float(pt.distance(e_rec["seg"]))

            allowed_arr = base_h + slope * (dists + d_ref)
            breaches = part_h - allowed_arr
            worst_idx = int(np.argmax(breaches))
            worst_breach = float(breaches[worst_idx])
            if worst_breach > global_max_breach:
                global_max_breach = worst_breach
            if worst_breach > 0.05:
                v = {
                    "building_id": bid,
                    "part": part_name,
                    "plane_type": plane_type,
                    "poleward_direction": pole_dir if plane_type == "poleward" else None,
                    "actual_height_m": round(part_h, 3),
                    "allowed_height_m": round(float(allowed_arr[worst_idx]), 3),
                    "distance_to_ref_m": round(float(dists[worst_idx]), 3),
                    "d_ref_offset_m": round(d_ref, 3),
                    "breach_m": round(worst_breach, 3),
                }
                violations.append(v)
                overlay_cands.append((worst_breach, pts[worst_idx], ref_line, {"layer": "slant_plane_breach", **v}))

    _emit_capped_segment_overlays(plane, overlay_cands, overlay_features)

    if violations:
        status = "blocked"
        reason_code = "SLANT_PLANE_BREACH"
    elif missing:
        status = "insufficient_data"
        reason_code = "MISSING_ROAD_SLANT_INPUTS"
    else:
        status = "ok"
        reason_code = "OK"

    return _make_op_result(
        "OP2_SLANT_SKY_EXPOSURE_PLANE",
        "3D斜线/天空暴露面/角平面",
        status,
        reason_code=reason_code,
        missing_inputs=missing,
        metrics={
            "active_planes": active_plane_names,
            "evaluated_planes": evaluated_planes,
            "poleward_direction": pole_dir,
            "max_breach_m": round(max(0.0, global_max_breach), 3),
            "violation_count": len(violations),
        },
        violations=violations,
    )


def _eval_op3_separation_abstand(
    *,
    params: dict[str, Any],
    parcel_proj,
    parcel_cov,
    proposed: list[dict[str, Any]],
    all_bldgs: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    plane,
    overlay_features: list[dict[str, Any]],
) -> dict[str, Any]:
    if not proposed:
        return _make_op_result(
            "OP3_PROPORTIONAL_SEPARATION_ABSTAND",
            "比例退距(Abstandsflächen)与建筑间距",
            "insufficient_data",
            reason_code="MISSING_BUILDINGS",
            missing_inputs=["buildings"],
        )

    alpha = float(params["sep_alpha_h"] or 0.0)
    d0 = float(params["sep_d0_m"] or 0.0)
    gable_multi = float(params["sep_gable_multi_m"])
    gable_high = float(params["sep_gable_high_m"])
    privacy_tiers = params["sep_privacy_tiers_m"]

    missing: list[str] = []
    if alpha > 0.0 and parcel_proj is None and len(all_bldgs) < 2:
        return _make_op_result(
            "OP3_PROPORTIONAL_SEPARATION_ABSTAND",
            "比例退距(Abstandsflächen)与建筑间距",
            "insufficient_data",
            reason_code="MISSING_PARCEL_FOR_ABSTAND",
            missing_inputs=["parcel_boundary"],
        )

    violations: list[dict[str, Any]] = []
    overlay_cands: list[tuple[float, Any, Any, dict[str, Any]]] = []
    n_all = len(all_bldgs)
    n_prop = len(proposed)
    n_ctx = n_all - n_prop
    checked_pairs = n_prop * (n_prop - 1) // 2 + n_prop * n_ctx

    def _privacy_req(floors_max: int, is_gable: bool) -> float:
        if not privacy_tiers:
            return 0.0
        dist_m = float(privacy_tiers[-1][1])
        for max_f, d_val in privacy_tiers:
            if floors_max <= int(max_f):
                dist_m = float(d_val)
                break
        return 0.5 * dist_m if is_gable else dist_m

    # 1. Pairwise building-to-building clearance via C-level STRtree dwithin pruning
    if n_all >= 2 and checked_pairs > 0:
        max_h = max(b["height_m"] for b in all_bldgs)
        max_priv = max((float(d) for _, d in privacy_tiers), default=0.0) if privacy_tiers else 0.0
        max_possible_req = max(
            gable_multi,
            gable_high,
            (d0 + alpha * max_h) if alpha > 0.0 else d0,
            max_priv,
        )
        proj_geoms = [b["proj_geom"] for b in all_bldgs]
        bldg_tree = STRtree(proj_geoms)
        near_pairs = bldg_tree.query(proj_geoms, predicate="dwithin", distance=max_possible_req + 0.1)
        candidate_pairs = sorted({
            (min(a_i, b_i), max(a_i, b_i))
            for a_i, b_i in zip(near_pairs[0].tolist(), near_pairs[1].tolist())
            if a_i != b_i
            and not (all_bldgs[a_i]["role"] == "context" and all_bldgs[b_i]["role"] == "context")
        })
        axes_cache: dict[int, tuple[tuple[float, float], float]] = {}

        def _get_axis(b_idx: int) -> tuple[tuple[float, float], float]:
            res = axes_cache.get(b_idx)
            if res is None:
                res = _obb_long_axis(proj_geoms[b_idx])
                axes_cache[b_idx] = res
            return res

        for i, j in candidate_pairs:
            ba, bb = all_bldgs[i], all_bldgs[j]
            ca, cb = ba["proj_geom"].centroid, bb["proj_geom"].centroid
            vx, vy = cb.x - ca.x, cb.y - ca.y
            v_len = math.hypot(vx, vy)
            if v_len > 1e-6:
                vx, vy = vx / v_len, vy / v_len
                (ua, aspa), (ub, aspb) = _get_axis(i), _get_axis(j)
                dot_a = abs(ua[0] * vx + ua[1] * vy)
                dot_b = abs(ub[0] * vx + ub[1] * vy)
                is_gable = aspa >= 1.15 and aspb >= 1.15 and dot_a > 0.707 and dot_b > 0.707
            else:
                is_gable = False

            h_a, h_b = ba["height_m"], bb["height_m"]
            a_hi, b_hi = h_a > HIGH_RISE_THRESHOLD_M, h_b > HIGH_RISE_THRESHOLD_M
            if a_hi and b_hi:
                d_fire = gable_high
            elif a_hi or b_hi:
                d_fire = max(gable_multi, min(gable_high, 9.0))
            else:
                d_fire = gable_multi

            d_prop = (d0 + alpha * max(h_a, h_b)) if alpha > 0.0 else d0
            d_priv = _privacy_req(max(ba["floors"], bb["floors"]), is_gable)
            d_req = max(d_fire, d_prop, d_priv)

            dist_m = float(ba["proj_geom"].distance(bb["proj_geom"]))
            if dist_m + 1e-6 < d_req:
                deficit = round(d_req - dist_m, 3)
                v = {
                    "check_kind": "pairwise_separation",
                    "facing_mode": "gable_to_gable" if is_gable else "primary_facing",
                    "building_a": ba["building_id"],
                    "building_b": bb["building_id"],
                    "height_a_m": h_a,
                    "height_b_m": h_b,
                    "actual_clearance_m": round(dist_m, 3),
                    "required_clearance_m": round(d_req, 3),
                    "deficit_m": deficit,
                }
                violations.append(v)
                overlay_cands.append((deficit, ba["proj_geom"], bb["proj_geom"], {"layer": "separation_violation", **v}))

    # 2. German/European Abstandsflächen (alpha * H to non-road lot lines)
    lot_abstand_checked = 0
    if alpha > 0.0:
        if parcel_proj is None:
            missing.append("parcel_boundary")
        else:
            lot_segs = [e["seg"] for e in edges if e["edge_class"] == "lot_line"]
            if lot_segs:
                lot_tree = STRtree(lot_segs)
                n_lot = len(lot_segs)
                for b in proposed:
                    for part_geom, part_h, part_name in b["parts"]:
                        req_abstand = max(d0, alpha * part_h)
                        lot_abstand_checked += n_lot
                        inside = bool(parcel_cov.covers(part_geom))
                        worst_seg = lot_segs[int(lot_tree.nearest(part_geom))]
                        worst_dist = float(part_geom.distance(worst_seg)) if inside else 0.0
                        if worst_dist + 1e-6 < req_abstand:
                            deficit = round(req_abstand - worst_dist, 3)
                            v = {
                                "check_kind": "lot_line_abstand",
                                "building_id": b["building_id"],
                                "part": part_name,
                                "height_m": part_h,
                                "alpha_h": alpha,
                                "actual_clearance_m": round(worst_dist, 3),
                                "required_clearance_m": round(req_abstand, 3),
                                "deficit_m": deficit,
                            }
                            violations.append(v)
                            overlay_cands.append((deficit, part_geom, worst_seg, {"layer": "abstand_violation", **v}))

    _emit_capped_segment_overlays(plane, overlay_cands, overlay_features)

    if violations:
        status = "blocked"
        reason_code = "SEPARATION_OR_ABSTAND_VIOLATION"
    elif missing:
        status = "insufficient_data"
        reason_code = "MISSING_PARCEL_FOR_ABSTAND"
    else:
        status = "ok"
        reason_code = "OK"

    return _make_op_result(
        "OP3_PROPORTIONAL_SEPARATION_ABSTAND",
        "比例退距(Abstandsflächen)与建筑间距",
        status,
        reason_code=reason_code,
        missing_inputs=missing,
        metrics={
            "checked_pairs": checked_pairs,
            "lot_abstand_checks": lot_abstand_checked,
            "sep_alpha_h": alpha,
            "sep_d0_m": d0,
            "violation_count": len(violations),
        },
        violations=violations,
    )


def _eval_op4_facade_width_permeability(
    *,
    params: dict[str, Any],
    parcel_proj,
    proposed: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    roads_proj: list[Any],
) -> dict[str, Any]:
    missing: list[str] = []
    if parcel_proj is None:
        missing.append("parcel_boundary")
    if not proposed:
        missing.append("buildings")
    if missing:
        return _make_op_result(
            "OP4_FACADE_WIDTH_AND_PERMEABILITY",
            "面宽控制(防屏风效应)与通透率",
            "insufficient_data",
            reason_code="MISSING_REQUIRED_GEOMETRY",
            missing_inputs=missing,
        )

    road_edges = [e for e in edges if e["edge_class"] == "road_frontage"]
    if road_edges:
        longest_road = max(road_edges, key=lambda e: e["length_m"])
        axis = longest_road["tangent"]
    elif roads_proj:
        p_cent = parcel_proj.centroid
        nearest_road = min(roads_proj, key=lambda g: float(g.distance(p_cent)))
        axis, _ = _obb_long_axis(nearest_road)
    else:
        axis, _ = _obb_long_axis(parcel_proj)

    p_min, p_max = _project_interval(parcel_proj, axis)
    parcel_span = p_max - p_min
    if parcel_span <= 1e-6:
        return _make_op_result(
            "OP4_FACADE_WIDTH_AND_PERMEABILITY",
            "面宽控制(防屏风效应)与通透率",
            "insufficient_data",
            reason_code="DEGENERATE_PARCEL_SPAN",
            missing_inputs=["parcel_boundary"],
        )

    raw_gap = params["facade_merge_gap_m"]
    merge_gap = 6.0 if raw_gap is None else float(raw_gap)
    raw_intervals = [_project_interval(b["proj_geom"], axis) for b in proposed]
    merged = _merge_intervals(raw_intervals, merge_gap=merge_gap)
    max_merged_w = max((b - a for a, b in merged), default=0.0)

    # Merged intervals (gaps < facade_merge_gap_m sealed per Spec §2.2.C) clamped to parcel span
    occupied_span = sum(
        max(0.0, min(b, p_max) - max(a, p_min))
        for a, b in merged
        if b > p_min and a < p_max
    )
    permeability_pct = round(max(0.0, (parcel_span - occupied_span) / parcel_span * 100.0), 2)

    violations: list[dict[str, Any]] = []
    max_allowed_w = float(params["max_continuous_facade_width_m"])
    if max_merged_w > max_allowed_w + 1e-6:
        violations.append({
            "check_kind": "continuous_facade_width",
            "actual_width_m": round(max_merged_w, 3),
            "max_allowed_width_m": max_allowed_w,
            "excess_m": round(max_merged_w - max_allowed_w, 3),
        })

    min_perm = params["min_permeability_pct"]
    if min_perm is not None and permeability_pct + 1e-6 < float(min_perm):
        violations.append({
            "check_kind": "facade_permeability",
            "actual_permeability_pct": permeability_pct,
            "min_required_permeability_pct": float(min_perm),
            "deficit_pct": round(float(min_perm) - permeability_pct, 2),
        })

    return _make_op_result(
        "OP4_FACADE_WIDTH_AND_PERMEABILITY",
        "面宽控制(防屏风效应)与通透率",
        "blocked" if violations else "ok",
        reason_code="FACADE_WIDTH_OR_PERMEABILITY_VIOLATION" if violations else "OK",
        metrics={
            "parcel_span_m": round(parcel_span, 3),
            "merged_segment_count": len(merged),
            "max_merged_width_m": round(max_merged_w, 3),
            "max_allowed_width_m": max_allowed_w,
            "facade_merge_gap_m": merge_gap,
            "permeability_pct": permeability_pct,
            "min_permeability_pct": min_perm,
        },
        violations=violations,
    )


def _eval_op5_btz_frontage(
    *,
    params: dict[str, Any],
    parcel_proj,
    proposed: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> dict[str, Any]:
    btz_min = params["btz_min_setback_m"]
    btz_max = params["btz_max_setback_m"]
    min_pct = params["btz_min_frontage_pct"]
    max_pct = params["btz_max_frontage_pct"]
    if btz_min is None or btz_max is None or (min_pct is None and max_pct is None):
        return _make_op_result(
            "OP5_BUILD_TO_ZONE_FRONTAGE",
            "形态控规贴线率(Build-to-Zone)",
            "ok",
            applicable=False,
            reason_code="NOT_APPLICABLE",
        )

    road_edges = [e for e in edges if e["edge_class"] == "road_frontage"]
    missing: list[str] = []
    if parcel_proj is None:
        missing.append("parcel_boundary")
    if not proposed:
        missing.append("buildings")
    if not road_edges:
        missing.append("roads")
    if missing:
        return _make_op_result(
            "OP5_BUILD_TO_ZONE_FRONTAGE",
            "形态控规贴线率(Build-to-Zone)",
            "insufficient_data",
            reason_code="MISSING_BTZ_INPUTS",
            missing_inputs=missing,
        )

    b_min = float(btz_min)
    b_max = float(btz_max)
    tol = 0.05
    total_frontage_m = 0.0
    covered_frontage_m = 0.0

    for edge in road_edges:
        L_seg = float(edge["length_m"])
        total_frontage_m += L_seg
        x0, y0 = edge["p0"]
        x1, y1 = edge["p1"]
        tx, ty = edge["tangent"]
        nx, ny = edge["in_normal"]

        d_inner = max(0.0, b_min - tol) if b_min > tol else -tol
        d_outer = b_max + tol
        band = Polygon([
            (x0 + d_inner * nx, y0 + d_inner * ny),
            (x1 + d_inner * nx, y1 + d_inner * ny),
            (x1 + d_outer * nx, y1 + d_outer * ny),
            (x0 + d_outer * nx, y0 + d_outer * ny),
            (x0 + d_inner * nx, y0 + d_inner * ny),
        ])
        seg_intervals: list[tuple[float, float]] = []
        for b in proposed:
            front_dist = float(b["proj_geom"].distance(edge["seg"]))
            if front_dist < b_min - tol:
                continue
            inter = b["proj_geom"].intersection(band)
            if inter.is_empty:
                continue
            for sub in _iter_polygons(inter):
                s_min, s_max = math.inf, -math.inf
                for px, py in sub.exterior.coords:
                    s = (float(px) - x0) * tx + (float(py) - y0) * ty
                    s_min = min(s_min, s)
                    s_max = max(s_max, s)
                if math.isfinite(s_min):
                    lo = max(0.0, min(L_seg, s_min))
                    hi = max(0.0, min(L_seg, s_max))
                    if hi > lo + 1e-4:
                        seg_intervals.append((lo, hi))
        for a, b_end in _merge_intervals(seg_intervals, merge_gap=0.0):
            covered_frontage_m += b_end - a

    ratio_pct = round((covered_frontage_m / total_frontage_m) * 100.0, 2) if total_frontage_m > 1e-6 else 0.0
    violations: list[dict[str, Any]] = []
    if min_pct is not None and ratio_pct + 1e-6 < float(min_pct):
        violations.append({
            "check_kind": "btz_frontage_below_min",
            "actual_frontage_pct": ratio_pct,
            "min_frontage_pct": float(min_pct),
            "deficit_pct": round(float(min_pct) - ratio_pct, 2),
        })
    if max_pct is not None and ratio_pct > float(max_pct) + 1e-6:
        violations.append({
            "check_kind": "btz_frontage_above_max",
            "actual_frontage_pct": ratio_pct,
            "max_frontage_pct": float(max_pct),
            "excess_pct": round(ratio_pct - float(max_pct), 2),
        })

    return _make_op_result(
        "OP5_BUILD_TO_ZONE_FRONTAGE",
        "形态控规贴线率(Build-to-Zone)",
        "blocked" if violations else "ok",
        reason_code="BTZ_FRONTAGE_VIOLATION" if violations else "OK",
        metrics={
            "total_road_frontage_m": round(total_frontage_m, 3),
            "covered_frontage_m": round(covered_frontage_m, 3),
            "frontage_ratio_pct": ratio_pct,
            "btz_range_m": [b_min, b_max],
            "allowed_frontage_pct": [min_pct, max_pct],
        },
        violations=violations,
    )


def _eval_op6_tower_and_road_far(
    *,
    params: dict[str, Any],
    parcel_proj,
    proposed: list[dict[str, Any]],
    roads_union,
    front_road_width_m: float | None,
    locked_cond: dict[str, Any],
    locked_meta: dict[str, Any],
) -> dict[str, Any]:
    max_cov = params["max_tower_coverage_pct"]
    min_step = params["min_tower_stepback_m"]
    road_far_coeff = params["road_width_far_coeff"]
    if max_cov is None and min_step is None and road_far_coeff is None:
        return _make_op_result(
            "OP6_TOWER_COVERAGE_AND_ROAD_FAR",
            "塔楼覆盖率/退台与前面道路容积率",
            "ok",
            applicable=False,
            reason_code="NOT_APPLICABLE",
        )

    missing: list[str] = []
    if parcel_proj is None:
        missing.append("parcel_boundary")
    if not proposed:
        missing.append("buildings")
    if missing:
        return _make_op_result(
            "OP6_TOWER_COVERAGE_AND_ROAD_FAR",
            "塔楼覆盖率/退台与前面道路容积率",
            "insufficient_data",
            reason_code="MISSING_REQUIRED_GEOMETRY",
            missing_inputs=missing,
        )

    parcel_area = float(parcel_proj.area)
    violations: list[dict[str, Any]] = []
    tower_cov_pct: float | None = None
    min_stepback_obs: float | None = None
    stepback_checked = 0
    actual_far: float | None = None
    effective_road_far_cap: float | None = None

    # (a) Tower coverage
    if max_cov is not None:
        if parcel_area <= 1e-6:
            if "parcel_boundary" not in missing:
                missing.append("parcel_boundary")
        else:
            tower_geoms = [b["tower_proj"] for b in proposed if b["tower_proj"] is not None]
            tower_area = float(unary_union(tower_geoms).area) if tower_geoms else 0.0
            tower_cov_pct = round(tower_area / parcel_area * 100.0, 2)
            if tower_cov_pct > float(max_cov) + 1e-6:
                violations.append({
                    "check_kind": "tower_coverage",
                    "actual_tower_coverage_pct": tower_cov_pct,
                    "max_tower_coverage_pct": float(max_cov),
                    "excess_pct": round(tower_cov_pct - float(max_cov), 2),
                })

    # (b) Tower stepback from street-side podium edge
    if min_step is not None:
        for b in proposed:
            if not b["has_podium_and_tower"]:
                continue
            stepback_checked += 1
            podium = b["proj_geom"]
            tower = b["tower_proj"]
            if b["flush_podium_tower"] or tower is None or not podium.buffer(0.05).covers(tower):
                sb = 0.0
            elif roads_union is not None:
                facing_segs: list[tuple[float, LineString]] = []
                mid_segs: list[tuple[float, LineString]] = []
                for raw_poly in _iter_polygons(podium):
                    poly = orient(raw_poly, sign=1.0)
                    coords = list(poly.exterior.coords)
                    for i in range(len(coords) - 1):
                        x0, y0 = float(coords[i][0]), float(coords[i][1])
                        x1, y1 = float(coords[i + 1][0]), float(coords[i + 1][1])
                        seg_len = math.hypot(x1 - x0, y1 - y0)
                        if seg_len <= 0.1:
                            continue
                        s = LineString([(x0, y0), (x1, y1)])
                        out_nx, out_ny = (y1 - y0) / seg_len, -(x1 - x0) / seg_len
                        d_face = _edge_faces_target(s, (out_nx, out_ny), roads_union, math.inf)
                        if d_face is not None:
                            facing_segs.append((d_face, s))
                        mid_d = float(s.interpolate(0.5, normalized=True).distance(roads_union))
                        mid_segs.append((mid_d, s))
                candidates = facing_segs if facing_segs else mid_segs
                if candidates:
                    min_r_d = min(d for d, _ in candidates)
                    street_edges = [s for d, s in candidates if d <= min_r_d + 2.0]
                    sb = float(tower.distance(unary_union(street_edges)))
                else:
                    sb = float(tower.distance(podium.boundary))
            else:
                sb = float(tower.distance(podium.boundary))

            if min_stepback_obs is None or sb < min_stepback_obs:
                min_stepback_obs = round(sb, 3)
            if sb + 1e-6 < float(min_step):
                violations.append({
                    "check_kind": "tower_stepback",
                    "building_id": b["building_id"],
                    "actual_stepback_m": round(sb, 3),
                    "min_tower_stepback_m": float(min_step),
                    "deficit_m": round(float(min_step) - sb, 3),
                })

    # (c) Road-width-linked FAR cap
    if road_far_coeff is not None:
        road_w_missing = not _num(front_road_width_m) or float(front_road_width_m) <= 0.0
        if road_w_missing:
            missing.append("front_road_width_m")
        if parcel_area <= 1e-6:
            if "parcel_boundary" not in missing:
                missing.append("parcel_boundary")
        elif not road_w_missing:
            total_gfa = sum(b["gfa_m2"] for b in proposed)
            actual_far = round(total_gfa / parcel_area, 3)
            road_cap = float(road_far_coeff) * float(front_road_width_m)
            locked_far = _opt_float(locked_cond.get("max_far"))
            if locked_far is not None and locked_far < road_cap - 1e-6:
                _record_clamped(locked_meta, "max_far")
                effective_road_far_cap = round(locked_far, 3)
            else:
                effective_road_far_cap = round(road_cap, 3)
            if actual_far > effective_road_far_cap + 1e-6:
                violations.append({
                    "check_kind": "road_width_far",
                    "actual_far": actual_far,
                    "road_far_cap": round(road_cap, 3),
                    "effective_far_cap": effective_road_far_cap,
                    "front_road_width_m": float(front_road_width_m),
                    "excess_far": round(actual_far - effective_road_far_cap, 3),
                })

    if violations:
        status = "blocked"
        reason_code = "TOWER_OR_ROAD_FAR_VIOLATION"
    elif missing:
        status = "insufficient_data"
        reason_code = (
            "DEGENERATE_PARCEL_AREA"
            if "parcel_boundary" in missing and "front_road_width_m" not in missing
            else "MISSING_FRONT_ROAD_WIDTH"
        )
    else:
        status = "ok"
        reason_code = "OK"

    return _make_op_result(
        "OP6_TOWER_COVERAGE_AND_ROAD_FAR",
        "塔楼覆盖率/退台与前面道路容积率",
        status,
        reason_code=reason_code,
        missing_inputs=missing,
        metrics={
            "tower_coverage_pct": tower_cov_pct,
            "max_tower_coverage_pct": max_cov,
            "min_tower_stepback_observed_m": min_stepback_obs,
            "min_tower_stepback_required_m": min_step,
            "stepback_checked_count": stepback_checked,
            "actual_far": actual_far,
            "effective_road_far_cap": effective_road_far_cap,
            "road_width_far_coeff": road_far_coeff,
        },
        violations=violations,
    )


def _prepare_shadow_parts(buildings):
    """Reuse footprint checks and vertices across all time samples of one study."""
    parts = []
    for building in buildings:
        for geom, height, _ in building["parts"]:
            fast = isinstance(geom, Polygon) and _is_nearly_convex_polygon(geom)
            parts.append((geom, height, shapely.get_coordinates(geom) if fast else None))
    return parts


def _sample_shadows(parts, altitude, azimuth):
    shadows = []
    for geom, height, vertices in parts:
        if vertices is None:
            shadows.append(cast_shadow_polygon(geom, height, altitude, azimuth))
            continue
        dx, dy, _ = shadow_vector(height, altitude, azimuth)
        if abs(dx) < 1e-6 and abs(dy) < 1e-6:
            shadows.append(geom)
            continue
        # Same hull as the base and translated polygons, without rebuilding
        # rings and a MultiPolygon for every building at every timestamp.
        points = np.concatenate((vertices, vertices + (dx, dy)))
        shadows.append(shapely.convex_hull(shapely.linestrings(points)))
    return shadows


def _eval_op7_shadow_isochrone_and_open_space_sun(
    *,
    pack: dict[str, Any],
    parcel_proj,
    proposed: list[dict[str, Any]],
    all_bldgs: list[dict[str, Any]],
    open_spaces_proj: list[Any],
    site_lat_deg: float | None,
    plane,
    overlay_features: list[dict[str, Any]],
) -> dict[str, Any]:
    params = pack["parameters"]
    solar = pack["solar"]
    cap_5m = params["shadow_isochrone_5m_max_h"]
    cap_10m = params["shadow_isochrone_10m_max_h"]
    min_open_pct = solar["min_open_space_sun_pct"]
    has_iso = cap_5m is not None or cap_10m is not None
    has_open = min_open_pct is not None

    if not has_iso and not has_open:
        return _make_op_result(
            "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN",
            "基地外等日影线与开放空间日照覆盖",
            "ok",
            applicable=False,
            reason_code="NOT_APPLICABLE",
        )

    missing: list[str] = []
    if parcel_proj is None:
        missing.append("parcel_boundary")
    if not proposed:
        missing.append("buildings")
    if missing:
        return _make_op_result(
            "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN",
            "基地外等日影线与开放空间日照覆盖",
            "insufficient_data",
            reason_code="MISSING_REQUIRED_GEOMETRY",
            missing_inputs=missing,
        )

    lat = float(site_lat_deg) if site_lat_deg is not None else 35.0
    dt_h = 0.25  # 15-minute intervals
    violations: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {}
    insufficient_polar = False

    # (a) Off-lot 5m / 10m winter solstice shadow isochrone (08:00-16:00)
    if has_iso:
        decl_iso = -23.44 if lat >= 0.0 else 23.44
        ring_specs: list[tuple[float, float | None]] = [(5.0, cap_5m), (10.0, cap_10m)]
        ring_sequences: dict[float, list[list[Point]]] = {}
        flat_pts: list[Point] = []
        flat_meta: list[tuple[float, int, int]] = []
        for dist_m, cap_h in ring_specs:
            if cap_h is None:
                continue
            seqs = _sample_line_points(
                parcel_proj.buffer(dist_m).boundary,
                step_m=4.0,
                max_points=_MAX_ISOCHRONE_PTS_PER_RING,
            )
            ring_sequences[dist_m] = seqs
            for si, seq in enumerate(seqs):
                for pi, pt in enumerate(seq):
                    flat_pts.append(pt)
                    flat_meta.append((dist_m, si, pi))

        hit_counts = [0] * len(flat_pts)
        effective_steps_iso = 0
        proposed_parts = _prepare_shadow_parts(proposed)
        for k in range(32):  # 08:00-16:00 at 15 min
            t_h = 8.0 + (k + 0.5) * dt_h
            alt_deg, az_deg = solar_position(lat, decl_iso, t_h)
            if alt_deg <= MIN_SOLAR_ALTITUDE_DEG:
                continue
            effective_steps_iso += 1
            if not flat_pts or not proposed_parts:
                continue
            shadows = _sample_shadows(proposed_parts, alt_deg, az_deg)
            tree = STRtree(shadows)
            pairs = tree.query(flat_pts, predicate="covered_by")
            hit_pt_indices = set(pairs[0].tolist())
            for pt_i in hit_pt_indices:
                hit_counts[pt_i] += 1

        if effective_steps_iso == 0:
            insufficient_polar = True
        else:
            hours_by_ring: dict[float, dict[tuple[int, int], float]] = {5.0: {}, 10.0: {}}
            for idx, (dist_m, si, pi) in enumerate(flat_meta):
                hours_by_ring[dist_m][(si, pi)] = round(hit_counts[idx] * dt_h, 3)

            iso_overlay_cands: list[tuple[float, Any, dict[str, Any]]] = []
            for dist_m, cap_h in ring_specs:
                if cap_h is None:
                    continue
                ring_hrs = list(hours_by_ring[dist_m].values())
                max_h = round(max(ring_hrs), 2) if ring_hrs else 0.0
                key_name = "max_hours_5m" if dist_m == 5.0 else "max_hours_10m"
                metrics[key_name] = max_h
                metrics[f"allowed_{int(dist_m)}m_max_h"] = float(cap_h)
                if max_h > float(cap_h) + 1e-6:
                    violations.append({
                        "check_kind": f"shadow_isochrone_{int(dist_m)}m",
                        "ring_distance_m": dist_m,
                        "max_shadow_hours": max_h,
                        "allowed_max_hours": float(cap_h),
                        "excess_hours": round(max_h - float(cap_h), 2),
                    })
                    # Group contiguous violated points into LineString / Point overlay features
                    if plane is not None:
                        for si, seq in enumerate(ring_sequences[dist_m]):
                            run_pts: list[Point] = []
                            run_max = 0.0

                            def _flush(pts_run: list[Point], peak: float) -> None:
                                if not pts_run:
                                    return
                                geom_out = LineString([(p.x, p.y) for p in pts_run]) if len(pts_run) >= 2 else pts_run[0]
                                iso_overlay_cands.append((
                                    peak - float(cap_h),
                                    geom_out,
                                    {
                                        "layer": "shadow_isochrone",
                                        "ring_distance_m": dist_m,
                                        "max_shadow_hours": round(peak, 2),
                                        "allowed_max_hours": float(cap_h),
                                    },
                                ))

                            for pi, pt in enumerate(seq):
                                h_val = hours_by_ring[dist_m].get((si, pi), 0.0)
                                if h_val > float(cap_h) + 1e-6:
                                    run_pts.append(pt)
                                    run_max = max(run_max, h_val)
                                else:
                                    _flush(run_pts, run_max)
                                    run_pts = []
                                    run_max = 0.0
                            _flush(run_pts, run_max)

            if plane is not None and iso_overlay_cands:
                capped_iso = (
                    sorted(iso_overlay_cands, key=lambda item: item[0], reverse=True)[:_MAX_VIOLATION_OVERLAY_FEATURES]
                    if len(iso_overlay_cands) > _MAX_VIOLATION_OVERLAY_FEATURES
                    else iso_overlay_cands
                )
                for _, geom_out, props in capped_iso:
                    gj = safe_geojson_output(plane, geom_out)
                    if gj is not None:
                        overlay_features.append({"type": "Feature", "geometry": gj, "properties": props})

    # (b) Open-space sunlight coverage (>= 2.0h on open_space_day)
    if has_open:
        day_key = solar["open_space_day"]
        day_cfg = STANDARD_DAYS[day_key]
        if open_spaces_proj:
            os_geom = unary_union(open_spaces_proj)
        else:
            os_geom = parcel_proj.difference(unary_union([b["proj_geom"] for b in proposed]))

        if os_geom.is_empty or float(os_geom.area) < 1.0:
            open_sun_pct = 0.0
            grid_count = 0
        else:
            minx, miny, maxx, maxy = os_geom.bounds
            est_cells = max(1.0, ((maxx - minx) / 4.0) * ((maxy - miny) / 4.0))
            step = 4.0 if est_cells <= 4000 else max(4.0, math.sqrt(((maxx - minx) * (maxy - miny)) / 3000.0))
            xs = np.arange(minx + step * 0.5, maxx, step)
            ys = np.arange(miny + step * 0.5, maxy, step)
            if xs.size > 0 and ys.size > 0:
                gx, gy = np.meshgrid(xs, ys)
                cand_pts = shapely.points(gx.ravel(), gy.ravel())
                shapely.prepare(os_geom)
                grid_pts = cand_pts[shapely.covers(os_geom, cand_pts)].tolist()
            else:
                grid_pts = []
            if not grid_pts:
                grid_pts = [os_geom.representative_point()]
            grid_count = len(grid_pts)

            unobstructed = [0] * grid_count
            start_h = float(day_cfg["window_start_h"])
            end_h = float(day_cfg["window_end_h"])
            decl_open = float(day_cfg["declination_deg"])
            n_steps = max(1, int(round((end_h - start_h) / dt_h)))
            all_parts = _prepare_shadow_parts(all_bldgs)
            eff_steps = 0
            for k in range(n_steps):
                t_h = start_h + (k + 0.5) * dt_h
                alt_deg, az_deg = solar_position(lat, decl_open, t_h)
                if alt_deg <= MIN_SOLAR_ALTITUDE_DEG:
                    continue
                eff_steps += 1
                if not all_parts:
                    for gi in range(grid_count):
                        unobstructed[gi] += 1
                    continue
                shadows = _sample_shadows(all_parts, alt_deg, az_deg)
                tree = STRtree(shadows)
                pairs = tree.query(grid_pts, predicate="covered_by")
                shaded = set(pairs[0].tolist())
                for gi in range(grid_count):
                    if gi not in shaded:
                        unobstructed[gi] += 1

            if eff_steps == 0:
                insufficient_polar = True
                open_sun_pct = None
            else:
                qualifying = sum(1 for c in unobstructed if c * dt_h + 1e-6 >= 2.0)
                open_sun_pct = round(qualifying / grid_count * 100.0, 2)

        metrics["open_space_day"] = day_key
        metrics["open_space_sample_count"] = grid_count
        metrics["open_space_sun_pct"] = open_sun_pct
        metrics["min_open_space_sun_pct"] = float(min_open_pct)
        if open_sun_pct is not None and open_sun_pct + 1e-6 < float(min_open_pct):
            violations.append({
                "check_kind": "open_space_sunlight_coverage",
                "open_space_sun_pct": open_sun_pct,
                "min_open_space_sun_pct": float(min_open_pct),
                "deficit_pct": round(float(min_open_pct) - open_sun_pct, 2),
            })

    if violations:
        status = "blocked"
        reason_code = "SHADOW_ISOCHRONE_OR_OPEN_SPACE_VIOLATION"
    elif insufficient_polar:
        status = "insufficient_data"
        reason_code = "POLAR_LOW_SOLAR_ALTITUDE"
    else:
        status = "ok"
        reason_code = "OK"

    return _make_op_result(
        "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN",
        "基地外等日影线与开放空间日照覆盖",
        status,
        reason_code=reason_code,
        metrics=metrics,
        violations=violations,
    )


def _eval_op8_baf_and_gfa_bonus(
    *,
    params: dict[str, Any],
    parcel_proj,
    proposed: list[dict[str, Any]],
    surface_areas_m2: dict[str, float] | None,
    exempt_gfa_m2: float | None,
    pops_area_m2: float | None,
    locked_cond: dict[str, Any],
    locked_meta: dict[str, Any],
) -> dict[str, Any]:
    min_baf = params["min_baf_score"]
    max_exempt_pct = params["max_exempt_gfa_pct"]
    max_pops_pct = params["max_pops_bonus_far_pct"]
    if min_baf is None and max_exempt_pct is None and max_pops_pct is None:
        return _make_op_result(
            "OP8_BIOTOPE_GNPR_AND_GFA_EXEMPTION_BONUS",
            "生态绿地因子(BAF/GnPR)与计容豁免/POPS奖励",
            "ok",
            applicable=False,
            reason_code="NOT_APPLICABLE",
        )

    site_area = float(parcel_proj.area) if parcel_proj is not None else None
    if site_area is None and isinstance(surface_areas_m2, dict) and _num(surface_areas_m2.get("site_area_m2")):
        cand = float(surface_areas_m2["site_area_m2"])
        if cand > 0.0:
            site_area = cand

    total_gfa = sum(b["gfa_m2"] for b in proposed) if proposed else 0.0
    missing: list[str] = []
    violations: list[dict[str, Any]] = []
    baf_score: float | None = None
    exempt_pct_obs: float | None = None
    earned_pops_pct: float | None = None
    effective_far_cap: float | None = None
    evaluated_subchecks = 0

    # (a) Weighted Biotope Area Factor / GnPR
    if min_baf is not None:
        valid_surfaces = (
            isinstance(surface_areas_m2, dict)
            and any(k in BAF_SURFACE_WEIGHTS and _num(v) and float(v) >= 0.0 for k, v in surface_areas_m2.items())
        )
        if not valid_surfaces:
            missing.append("surface_areas_m2")
        elif site_area is None or site_area <= 1e-6:
            missing.append("parcel_boundary")
        else:
            evaluated_subchecks += 1
            weighted_sum = sum(
                BAF_SURFACE_WEIGHTS[k] * float(v)
                for k, v in surface_areas_m2.items()
                if k in BAF_SURFACE_WEIGHTS and _num(v) and float(v) >= 0.0
            )
            baf_score = round(weighted_sum / site_area, 4)
            if baf_score + 1e-6 < float(min_baf):
                violations.append({
                    "check_kind": "baf_score",
                    "actual_baf_score": baf_score,
                    "min_baf_score": float(min_baf),
                    "deficit": round(float(min_baf) - baf_score, 4),
                })

    # (b) GFA exemption cap
    if max_exempt_pct is not None and exempt_gfa_m2 is not None:
        if not _num(exempt_gfa_m2) or float(exempt_gfa_m2) < 0.0:
            missing.append("exempt_gfa_m2")
        elif total_gfa <= 1e-6:
            missing.append("buildings")
        else:
            evaluated_subchecks += 1
            exempt_pct_obs = round(float(exempt_gfa_m2) / total_gfa * 100.0, 2)
            if exempt_pct_obs > float(max_exempt_pct) + 1e-6:
                violations.append({
                    "check_kind": "exempt_gfa_cap",
                    "actual_exempt_gfa_pct": exempt_pct_obs,
                    "max_exempt_gfa_pct": float(max_exempt_pct),
                    "excess_pct": round(exempt_pct_obs - float(max_exempt_pct), 2),
                })

    # (c) POPS bonus FAR (strictly honoring locked.allow_pops_bonus)
    if max_pops_pct is not None and pops_area_m2 is not None:
        if not _num(pops_area_m2) or float(pops_area_m2) < 0.0:
            missing.append("pops_area_m2")
        elif site_area is None or site_area <= 1e-6:
            missing.append("parcel_boundary")
        else:
            evaluated_subchecks += 1
            pops_val = float(pops_area_m2)
            allow_pops = locked_cond.get("allow_pops_bonus")
            if allow_pops is False:
                earned_pops_pct = 0.0
                if pops_val > 0.0:
                    _record_clamped(locked_meta, "allow_pops_bonus")
            else:
                pops_ratio_pct = (pops_val / site_area) * 100.0
                earned_pops_pct = round(min(pops_ratio_pct, float(max_pops_pct)), 2)

            base_max_far = _opt_float(locked_cond.get("max_far"))
            if base_max_far is not None and total_gfa > 0.0:
                actual_far = round(total_gfa / site_area, 3)
                effective_far_cap = round(base_max_far * (1.0 + earned_pops_pct / 100.0), 3)
                if actual_far > effective_far_cap + 1e-6:
                    violations.append({
                        "check_kind": "pops_bonus_far",
                        "actual_far": actual_far,
                        "base_max_far": base_max_far,
                        "earned_pops_bonus_pct": earned_pops_pct,
                        "effective_max_far": effective_far_cap,
                        "allow_pops_bonus_locked": allow_pops,
                    })

    if evaluated_subchecks == 0 and not missing:
        if max_exempt_pct is not None and exempt_gfa_m2 is None:
            missing.append("exempt_gfa_m2")
        if max_pops_pct is not None and pops_area_m2 is None:
            missing.append("pops_area_m2")

    if violations:
        status = "blocked"
        reason_code = "BAF_OR_GFA_EXEMPTION_VIOLATION"
    elif missing or evaluated_subchecks == 0:
        status = "insufficient_data"
        reason_code = "MISSING_BAF_OR_GFA_INPUTS"
    else:
        status = "ok"
        reason_code = "OK"

    return _make_op_result(
        "OP8_BIOTOPE_GNPR_AND_GFA_EXEMPTION_BONUS",
        "生态绿地因子(BAF/GnPR)与计容豁免/POPS奖励",
        status,
        reason_code=reason_code,
        missing_inputs=missing,
        metrics={
            "baf_score": baf_score,
            "min_baf_score": min_baf,
            "exempt_gfa_pct": exempt_pct_obs,
            "max_exempt_gfa_pct": max_exempt_pct,
            "earned_pops_bonus_pct": earned_pops_pct,
            "max_pops_bonus_far_pct": max_pops_pct,
            "effective_max_far_with_pops": effective_far_cap,
        },
        violations=violations,
    )


def _eval_op9_climate_canyon_and_slope(
    *,
    params: dict[str, Any],
    proposed: list[dict[str, Any]],
    all_bldgs: list[dict[str, Any]],
    roads_union,
    slope_proj: list[Any],
    slope_height_m: float | None,
    front_road_width_m: float | None,
    arcade_frontage_ratio_pct: float | None,
    site_lat_deg: float | None,
    plane,
    overlay_features: list[dict[str, Any]],
) -> dict[str, Any]:
    hw_min = params["target_canyon_hw_min"]
    hw_max = params["target_canyon_hw_max"]
    max_west_h = params["max_west_exposure_hours"]
    min_arcade = params["min_arcade_continuity_pct"]
    slope_min = params["slope_setback_min_m"]
    slope_ratio = params["slope_setback_height_ratio"]

    has_canyon = hw_min is not None or hw_max is not None
    has_west = max_west_h is not None
    has_arcade = min_arcade is not None
    has_slope = slope_min is not None or slope_ratio is not None

    if not (has_canyon or has_west or has_arcade or has_slope):
        return _make_op_result(
            "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY",
            "气候街谷高宽比/西晒/骑楼与山地边坡退距",
            "ok",
            applicable=False,
            reason_code="NOT_APPLICABLE",
        )

    missing: list[str] = []
    violations: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {}

    # (a) Arid street canyon H/W
    if has_canyon:
        if not proposed:
            missing.append("buildings")
        if not _num(front_road_width_m) or float(front_road_width_m) <= 0.0:
            missing.append("front_road_width_m")
        elif proposed:
            adj = (
                [b for b in proposed if float(b["proj_geom"].distance(roads_union)) <= 30.0]
                if roads_union is not None
                else proposed
            )
            sample = adj if adj else proposed
            mean_h = sum(b["height_m"] for b in sample) / len(sample)
            canyon_hw = round(mean_h / float(front_road_width_m), 3)
            metrics["canyon_hw"] = canyon_hw
            metrics["target_canyon_hw"] = [hw_min, hw_max]
            if (hw_min is not None and canyon_hw + 1e-6 < float(hw_min)) or (
                hw_max is not None and canyon_hw > float(hw_max) + 1e-6
            ):
                violations.append({
                    "check_kind": "arid_canyon_hw",
                    "actual_canyon_hw": canyon_hw,
                    "target_min": hw_min,
                    "target_max": hw_max,
                })

    # (b) West-facade afternoon solar exposure (13:00-17:00 equinox)
    if has_west:
        if not proposed:
            if "buildings" not in missing:
                missing.append("buildings")
        else:
            lat = float(site_lat_deg) if site_lat_deg is not None else 23.0
            dt_h = 0.25
            prop_indices = [i for i, b in enumerate(all_bldgs) if b["role"] == "proposed"]
            pts_by_idx = {i: _sample_west_facade_points(all_bldgs[i]["proj_geom"]) for i in prop_indices}
            unob_by_idx = {i: [0] * len(pts_by_idx[i]) for i in prop_indices}
            flat_pts: list[Point] = []
            flat_meta: list[tuple[int, int]] = []
            for ti in prop_indices:
                for pi, pt in enumerate(pts_by_idx[ti]):
                    flat_pts.append(pt)
                    flat_meta.append((ti, pi))

            part_owners: list[int] = []
            part_specs: list[tuple[Any, float]] = []
            for bi, b in enumerate(all_bldgs):
                for pg, ph, _ in b["parts"]:
                    part_owners.append(bi)
                    part_specs.append((pg, ph))

            for k in range(16):  # 13:00-17:00 at 15 min
                t_h = 13.0 + (k + 0.5) * dt_h
                alt_deg, az_deg = solar_position(lat, 0.0, t_h)
                if alt_deg <= MIN_SOLAR_ALTITUDE_DEG or az_deg <= 180.0:
                    continue
                shadows = [cast_shadow_polygon(pg, ph, alt_deg, az_deg) for pg, ph in part_specs]
                tree = STRtree(shadows)
                pairs = tree.query(flat_pts, predicate="covered_by")
                shaded_pts: set[int] = set()
                for pt_i, sh_i in zip(pairs[0].tolist(), pairs[1].tolist()):
                    if part_owners[sh_i] == flat_meta[pt_i][0]:
                        continue
                    shaded_pts.add(pt_i)
                for pt_i, (ti, pi) in enumerate(flat_meta):
                    if pt_i not in shaded_pts:
                        unob_by_idx[ti][pi] += 1

            max_avg_west_h = 0.0
            for ti in prop_indices:
                hrs = [c * dt_h for c in unob_by_idx[ti]]
                avg_h = round(sum(hrs) / len(hrs), 2) if hrs else 0.0
                max_avg_west_h = max(max_avg_west_h, avg_h)
                if avg_h > float(max_west_h) + 1e-6:
                    violations.append({
                        "check_kind": "west_facade_exposure",
                        "building_id": all_bldgs[ti]["building_id"],
                        "west_exposure_hours": avg_h,
                        "max_west_exposure_hours": float(max_west_h),
                        "excess_hours": round(avg_h - float(max_west_h), 2),
                    })
            metrics["max_west_exposure_hours_observed"] = round(max_avg_west_h, 2)
            metrics["max_west_exposure_hours_allowed"] = float(max_west_h)

    # (c) Shaded arcade continuity
    if has_arcade:
        if not _num(arcade_frontage_ratio_pct) or not (0.0 <= float(arcade_frontage_ratio_pct) <= 100.0):
            missing.append("arcade_frontage_ratio_pct")
        else:
            arc = round(float(arcade_frontage_ratio_pct), 2)
            metrics["arcade_frontage_ratio_pct"] = arc
            metrics["min_arcade_continuity_pct"] = float(min_arcade)
            if arc + 1e-6 < float(min_arcade):
                violations.append({
                    "check_kind": "arcade_continuity",
                    "actual_arcade_pct": arc,
                    "min_arcade_continuity_pct": float(min_arcade),
                    "deficit_pct": round(float(min_arcade) - arc, 2),
                })

    # (d) Mountain slope crest/toe safety clearance
    if has_slope:
        if not slope_proj:
            missing.append("slope_geoms")
        if slope_ratio is not None and (not _num(slope_height_m) or float(slope_height_m) < 0.0):
            missing.append("slope_height_m")
        if not proposed and "buildings" not in missing:
            missing.append("buildings")
        if slope_proj and proposed and (slope_ratio is None or (_num(slope_height_m) and float(slope_height_m) >= 0.0)):
            slope_union = unary_union(slope_proj)
            eff_h = float(slope_height_m) if _num(slope_height_m) else 0.0
            req_sb = max(float(slope_min or 0.0), float(slope_ratio or 0.0) * eff_h)
            min_slope_d = math.inf
            slope_overlay_cands: list[tuple[float, Any, Any, dict[str, Any]]] = []
            for b in proposed:
                d = float(b["proj_geom"].distance(slope_union))
                min_slope_d = min(min_slope_d, d)
                if d + 1e-6 < req_sb:
                    deficit = round(req_sb - d, 3)
                    v = {
                        "check_kind": "mountain_slope_setback",
                        "building_id": b["building_id"],
                        "actual_clearance_m": round(d, 3),
                        "required_clearance_m": round(req_sb, 3),
                        "slope_height_m": eff_h,
                        "deficit_m": deficit,
                    }
                    violations.append(v)
                    slope_overlay_cands.append((deficit, b["proj_geom"], slope_union, {"layer": "slope_setback_violation", **v}))
            _emit_capped_segment_overlays(plane, slope_overlay_cands, overlay_features)
            metrics["min_slope_clearance_m"] = round(min_slope_d, 3) if math.isfinite(min_slope_d) else None
            metrics["required_slope_clearance_m"] = round(req_sb, 3)

    if violations:
        status = "blocked"
        reason_code = "CLIMATE_OR_SLOPE_VIOLATION"
    elif missing:
        status = "insufficient_data"
        reason_code = "MISSING_CLIMATE_OR_SLOPE_INPUTS"
    else:
        status = "ok"
        reason_code = "OK"

    return _make_op_result(
        "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY",
        "气候街谷高宽比/西晒/骑楼与山地边坡退距",
        status,
        reason_code=reason_code,
        missing_inputs=missing,
        metrics=metrics,
        violations=violations,
    )


# ---------------------------------------------------------------------------
# 6. Unified Evaluator Entrypoint
# ---------------------------------------------------------------------------


def evaluate_global_regulations(
    *,
    pack_id: str,
    parcel_boundary: dict[str, Any] | None,
    buildings: list[dict[str, Any]] | None,
    roads: list[dict[str, Any]] | dict[str, Any] | None = None,
    water_geoms: list[dict[str, Any]] | dict[str, Any] | None = None,
    slope_geoms: list[dict[str, Any]] | dict[str, Any] | None = None,
    open_spaces: list[dict[str, Any]] | dict[str, Any] | None = None,
    front_road_width_m: float | None = None,
    surface_areas_m2: dict[str, float] | None = None,
    exempt_gfa_m2: float | None = None,
    pops_area_m2: float | None = None,
    arcade_frontage_ratio_pct: float | None = None,
    slope_height_m: float | None = None,
    custom_overrides: dict[str, Any] | None = None,
    locked_conditions: dict[str, Any] | None = None,
    folder: Path | str | None = None,
    project_id: str | None = None,
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    """Evaluate a parcel & building massing layout against one of the 12 global zoning packs (OP1-OP9)."""
    pack = load_global_regulation_pack(pack_id, overrides=custom_overrides)
    params = pack["parameters"]
    locked_cond, locked_meta = _resolve_locked_conditions(
        locked_conditions=locked_conditions,
        folder=folder,
        project_id=project_id,
    )

    # Parse WGS-84 geometries
    parcel_wgs = None
    if parcel_boundary is not None:
        try:
            p_list = extract_geometries(parcel_boundary, allowed_kinds=("Polygon", "MultiPolygon"))
            if p_list:
                parcel_wgs = unary_union(p_list)
        except _GEOM_ERRORS as exc:
            raise ValueError("INVALID_PARCEL_BOUNDARY") from exc

    all_bldgs = _parse_zoning_buildings(buildings)
    roads_wgs: list[Any] = []
    if roads is not None:
        try:
            roads_wgs = extract_geometries(roads)
        except _GEOM_ERRORS:
            roads_wgs = []

    water_wgs: list[Any] = []
    if water_geoms is not None:
        try:
            water_wgs = extract_geometries(water_geoms)
        except _GEOM_ERRORS:
            water_wgs = []

    slope_wgs: list[Any] = []
    inferred_slope_h = _opt_float(slope_height_m)
    if slope_geoms is not None:
        raw_slopes = slope_geoms if isinstance(slope_geoms, list) else [slope_geoms]
        for s_item in raw_slopes:
            if inferred_slope_h is None and isinstance(s_item, dict):
                props = s_item.get("properties") if isinstance(s_item.get("properties"), dict) else {}
                inferred_slope_h = _opt_float(
                    s_item.get("slope_height_m", props.get("slope_height_m", props.get("height_m")))
                )
        try:
            slope_wgs = extract_geometries(slope_geoms)
        except _GEOM_ERRORS:
            slope_wgs = []

    open_wgs: list[Any] = []
    if open_spaces is not None:
        try:
            open_wgs = extract_geometries(open_spaces, allowed_kinds=("Polygon", "MultiPolygon"))
        except _GEOM_ERRORS:
            open_wgs = []

    geom_pool: list[Any] = []
    if parcel_wgs is not None:
        geom_pool.append(parcel_wgs)
    for b in all_bldgs:
        geom_pool.append(b["wgs_geom"])
        if b["tower_wgs"] is not None:
            geom_pool.append(b["tower_wgs"])
    geom_pool.extend(roads_wgs)
    geom_pool.extend(water_wgs)
    geom_pool.extend(slope_wgs)
    geom_pool.extend(open_wgs)

    plane = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=analysis_crs) if geom_pool else None

    parcel_proj = plane.project(parcel_wgs) if (plane is not None and parcel_wgs is not None) else None
    parcel_cov = None
    if parcel_proj is not None:
        parcel_cov = parcel_proj.buffer(0.05)
        shapely.prepare(parcel_cov)
    roads_proj = [plane.project(g) for g in roads_wgs] if plane is not None else []
    water_proj = [plane.project(g) for g in water_wgs] if plane is not None else []
    slope_proj = [plane.project(g) for g in slope_wgs] if plane is not None else []
    open_proj = [plane.project(g) for g in open_wgs] if plane is not None else []

    roads_union = unary_union(roads_proj) if roads_proj else None
    water_union = unary_union(water_proj) if water_proj else None

    for b in all_bldgs:
        b["proj_geom"] = plane.project(b["wgs_geom"])
        b["centroid_wgs"] = b["wgs_geom"].centroid
        podium_h = b["podium_height_m"]
        tower_proj = plane.project(b["tower_wgs"]) if b["tower_wgs"] is not None else None
        if tower_proj is not None:
            eff_podium_h = podium_h if (podium_h is not None and podium_h < b["height_m"]) else min(15.0, b["height_m"])
            b["parts"] = [(b["proj_geom"], eff_podium_h, "podium"), (tower_proj, b["height_m"], "tower")]
            b["tower_proj"] = tower_proj
            b["has_podium_and_tower"] = True
            b["flush_podium_tower"] = False
            if b["gfa_override_m2"] is not None:
                b["gfa_m2"] = b["gfa_override_m2"]
            else:
                pod_fl = max(1, int(round(eff_podium_h / 3.0)))
                tow_fl = max(0, b["floors"] - pod_fl)
                b["gfa_m2"] = float(b["proj_geom"].area) * pod_fl + float(tower_proj.area) * tow_fl
        elif podium_h is not None and podium_h < b["height_m"]:
            b["parts"] = [(b["proj_geom"], b["height_m"], "flush_tower")]
            b["tower_proj"] = b["proj_geom"]
            b["has_podium_and_tower"] = True
            b["flush_podium_tower"] = True
            b["gfa_m2"] = b["gfa_override_m2"] or float(b["proj_geom"].area) * b["floors"]
        else:
            b["parts"] = [(b["proj_geom"], b["height_m"], "main")]
            b["tower_proj"] = b["proj_geom"] if b["height_m"] > HIGH_RISE_THRESHOLD_M else None
            b["has_podium_and_tower"] = False
            b["flush_podium_tower"] = False
            b["gfa_m2"] = b["gfa_override_m2"] or float(b["proj_geom"].area) * b["floors"]

    proposed = [b for b in all_bldgs if b["role"] == "proposed"]
    edges = _extract_parcel_edge_records(parcel_proj, roads_union, water_union) if parcel_proj is not None else []

    # Resolve site latitude from parcel or building centroids
    site_lat_deg: float | None = None
    if parcel_wgs is not None:
        site_lat_deg = float(parcel_wgs.centroid.y)
    elif all_bldgs:
        site_lat_deg = sum(float(b["centroid_wgs"].y) for b in all_bldgs) / len(all_bldgs)
    hemisphere = _resolve_hemisphere(site_lat_deg) if site_lat_deg is not None else pack["hemisphere_default"]

    overlay_features: list[dict[str, Any]] = []
    if plane is not None and parcel_proj is not None:
        gj_parcel = safe_geojson_output(plane, parcel_proj)
        if gj_parcel is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": gj_parcel,
                "properties": {"layer": "parcel_boundary", "pack_id": pack["pack_id"]},
            })

    # Execute all 9 universal dynamic geometric zoning operators in exact canonical order
    op_results: list[dict[str, Any]] = [
        _eval_op1_piecewise_setback(
            params=params,
            parcel_proj=parcel_proj,
            parcel_cov=parcel_cov,
            proposed=proposed,
            edges=edges,
            water_union=water_union,
            front_road_width_m=front_road_width_m,
            locked_cond=locked_cond,
            locked_meta=locked_meta,
            plane=plane,
            overlay_features=overlay_features,
        ),
        _eval_op2_slant_planes(
            params=params,
            parcel_proj=parcel_proj,
            parcel_cov=parcel_cov,
            proposed=proposed,
            edges=edges,
            site_lat_deg=site_lat_deg,
            front_road_width_m=front_road_width_m,
            plane=plane,
            overlay_features=overlay_features,
        ),
        _eval_op3_separation_abstand(
            params=params,
            parcel_proj=parcel_proj,
            parcel_cov=parcel_cov,
            proposed=proposed,
            all_bldgs=all_bldgs,
            edges=edges,
            plane=plane,
            overlay_features=overlay_features,
        ),
        _eval_op4_facade_width_permeability(
            params=params,
            parcel_proj=parcel_proj,
            proposed=proposed,
            edges=edges,
            roads_proj=roads_proj,
        ),
        _eval_op5_btz_frontage(
            params=params,
            parcel_proj=parcel_proj,
            proposed=proposed,
            edges=edges,
        ),
        _eval_op6_tower_and_road_far(
            params=params,
            parcel_proj=parcel_proj,
            proposed=proposed,
            roads_union=roads_union,
            front_road_width_m=front_road_width_m,
            locked_cond=locked_cond,
            locked_meta=locked_meta,
        ),
        _eval_op7_shadow_isochrone_and_open_space_sun(
            pack=pack,
            parcel_proj=parcel_proj,
            proposed=proposed,
            all_bldgs=all_bldgs,
            open_spaces_proj=open_proj,
            site_lat_deg=site_lat_deg,
            plane=plane,
            overlay_features=overlay_features,
        ),
        _eval_op8_baf_and_gfa_bonus(
            params=params,
            parcel_proj=parcel_proj,
            proposed=proposed,
            surface_areas_m2=surface_areas_m2,
            exempt_gfa_m2=exempt_gfa_m2,
            pops_area_m2=pops_area_m2,
            locked_cond=locked_cond,
            locked_meta=locked_meta,
        ),
        _eval_op9_climate_canyon_and_slope(
            params=params,
            proposed=proposed,
            all_bldgs=all_bldgs,
            roads_union=roads_union,
            slope_proj=slope_proj,
            slope_height_m=inferred_slope_h,
            front_road_width_m=front_road_width_m,
            arcade_frontage_ratio_pct=arcade_frontage_ratio_pct,
            site_lat_deg=site_lat_deg,
            plane=plane,
            overlay_features=overlay_features,
        ),
    ]

    blocked_ops = [r["operator_id"] for r in op_results if r["status"] == "blocked"]
    insuff_ops = [r["operator_id"] for r in op_results if r["status"] == "insufficient_data"]
    applicable_ok_ops = [r["operator_id"] for r in op_results if r["status"] == "ok" and r["applicable"]]

    if blocked_ops:
        overall_status = "blocked"
        reason_code = "ZONING_OPERATOR_VIOLATION"
    elif applicable_ok_ops:
        overall_status = "ok"
        reason_code = "OK"
    else:
        overall_status = "insufficient_data"
        reason_code = "INSUFFICIENT_DATA"

    parcel_area_m2 = round(float(parcel_proj.area), 2) if parcel_proj is not None else None
    total_gfa_m2 = round(sum(b["gfa_m2"] for b in proposed), 2) if proposed else None
    actual_far = (
        round(total_gfa_m2 / parcel_area_m2, 3)
        if (parcel_area_m2 is not None and parcel_area_m2 > 0.0 and total_gfa_m2 is not None)
        else None
    )

    return {
        "operator_rev": GLOBAL_REGULATIONS_REV,
        "pack_id": pack["pack_id"],
        "pack_title_zh": pack["title_zh"],
        "pack_title_en": pack["title_en"],
        "jurisdiction_family": pack["jurisdiction_family"],
        "hemisphere": hemisphere,
        "site_latitude_deg": round(site_lat_deg, 5) if site_lat_deg is not None else None,
        "analysis_crs": plane.dst.to_string() if plane is not None else None,
        "status": overall_status,
        "overall_status": overall_status,
        "reason_code": reason_code,
        "summary": {
            "total_operators": len(op_results),
            "ok_count": sum(1 for r in op_results if r["status"] == "ok"),
            "blocked_count": len(blocked_ops),
            "insufficient_data_count": len(insuff_ops),
            "applicable_count": sum(1 for r in op_results if r["applicable"]),
            "blocked_operators": blocked_ops,
            "insufficient_data_operators": insuff_ops,
            "parcel_area_m2": parcel_area_m2,
            "building_count": len(proposed),
            "total_gfa_m2": total_gfa_m2,
            "actual_far": actual_far,
        },
        "operator_results": op_results,
        "locked_conditions_meta": locked_meta,
        "effective_pack": pack,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }
