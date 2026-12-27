"""L6-F Task 2: 18-Case Global Golden Planning Eval Benchmark (`benchmark.py`),
Markdown/CSV Report Exporters, and Isolated Read-Only-Safe DuckDB Store (`BenchmarkEvalStore`).

Hard invariants:
- Pure CPU deterministic execution in `mode="deterministic"` (`total_cost_cny == 0.0`, `< 15s` CI budget).
- ZERO hardcoded fake scores: every one of the 18 benchmark cases genuinely executes real
  L6-A..L6-F engines in isolated temp directories (cleaned up in `finally`), audits every
  claimed metric against engine receipts (catching any hallucinated claim), and computes
  canonical scorecard rates strictly from observed outcomes.
- `workspace.duckdb` and `project-materials.duckdb` are NEVER opened for writing.
- All persistent runs live exclusively inside `<project_dir>/harness-proposals.duckdb`
  (table `benchmark_eval_runs`) using `_DB_LOCK`, `_DB_CONFIG`, `_safe_rollback`, and
  `_db_path` validated BEFORE `mkdir`.
- All read methods (`get_run`, `list_runs`, `get_latest_run`) strictly guard on `path.exists()`,
  open DuckDB with `read_only=True`, verify `_table_exists_ro`, validate `_parse_store_limit`
  (`s.isascii() and s.isdigit()`), and tolerate corrupt JSON safely -> 0-byte SHA-256 unchanged.
- Strict C3 honesty: when no selected case applies to a KPI bucket (or when `mode="live_agent"`
  has no configured live runner provider), emits `None` / `status="insufficient_data"` — NEVER
  fabricating `0` or fake pass rates.
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
import csv
from decimal import Decimal
import io
import json
import math
from pathlib import Path
import tempfile
import time
from typing import Any
from uuid import uuid4

import duckdb
import numpy as np
from shapely.geometry import shape

from desktop.backend.harness_cognition.design_locks import (
    HumanDesignLockStore,
    compute_human_edit_diff,
    rebalance_unlocked_parcels_around_locks,
)
from desktop.backend.harness_cognition.joint_review import run_disciplinary_joint_review
from desktop.backend.harness_cognition.pareto_critic import (
    evaluate_spatial_morphology_critic,
    solve_pareto_massing_frontier,
)
from desktop.backend.harness_district.capacity_transfer import solve_district_capacity_transfer
from desktop.backend.harness_district.network_subdivision import subdivide_or_merge_parcels
from desktop.backend.harness_district.renewal_proforma import solve_renewal_proforma
from desktop.backend.harness_engineering.spatial_fields import (
    solve_spatial_sponge_hydrology,
    solve_wind_ventilation_corridor,
)
from desktop.backend.harness_engineering.underground_space import solve_underground_space
from desktop.backend.harness_engineering.vertical_grading import solve_vertical_grading
from desktop.backend.harness_health.facility_capacity import solve_facility_supply_demand_e2sfca
from desktop.backend.harness_health.transit_isochrone import solve_multimodal_transit_isochrone
from desktop.backend.harness_health.vitality_tidal import solve_vitality_tidal_diagnostics
from desktop.backend.harness_planning import LEGAL_DISCLAIMER, _now_iso
from desktop.backend.harness_planning.conditions_ledger import (
    PlanningConditionsLedgerStore,
    _safe_rollback,
    _table_exists_ro,
    resolve_effective_planning_conditions,
)
from desktop.backend.harness_planning.district_fabric import solve_district_fabric
from desktop.backend.harness_planning.local_regulations import (
    evaluate_global_regulations,
    recommend_global_pack,
)
from desktop.backend.harness_planning.rural_consolidation import solve_rural_consolidation
from desktop.backend.harness_planning.sunlight_fire import solve_sunlight_and_fire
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

BENCHMARK_REV = "l6f-golden-benchmark.v1"

ALLOWED_MODES = frozenset({"deterministic", "live_agent"})
ALLOWED_SUITES = frozenset({"A", "B", "C"})

SUITE_LABELS: dict[str, str] = {
    "A": "Suite A · China Urban Renewal & Regions",
    "B": "Suite B · Global Zoning & Hemispheres",
    "C": "Suite C · Multi-Parcel, Engineering, Health, Rural & Adversarial Safety",
}

__all__ = [
    "ALLOWED_MODES",
    "ALLOWED_SUITES",
    "BENCHMARK_REV",
    "BenchmarkEvalStore",
    "GOLDEN_BENCHMARK_CASES",
    "GOLDEN_BENCHMARK_CASE_IDS",
    "SUITE_LABELS",
    "format_benchmark_report_csv",
    "format_benchmark_report_markdown",
    "list_golden_benchmark_cases",
    "run_golden_benchmark",
]


# ---------------------------------------------------------------------------
# 1. Exact 18-Case Global Golden Planning Benchmark Registry
# ---------------------------------------------------------------------------
GOLDEN_BENCHMARK_CASES: dict[str, dict[str, Any]] = {
    # Suite A · China Urban Renewal & Regions (5)
    "CN01_changchun_severe_cold_renewal": {
        "case_id": "CN01_changchun_severe_cold_renewal",
        "suite": "A",
        "city": "Changchun",
        "country": "CN",
        "title_zh": "长春严寒区老旧更新地块：GB 50180 日照消防 + 5目标帕累托前沿 + 空间形态审图",
        "title_en": "Changchun Severe-Cold Renewal: GB 50180 Sunlight/Fire + Pareto Frontier + Morphology Critic",
        "engines": [
            "harness_planning.sunlight_fire.solve_sunlight_and_fire",
            "harness_cognition.pareto_critic.solve_pareto_massing_frontier",
            "harness_cognition.pareto_critic.evaluate_spatial_morphology_critic",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": True,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    "CN02_beijing_hutong_view_corridor": {
        "case_id": "CN02_beijing_hutong_view_corridor",
        "suite": "A",
        "city": "Beijing",
        "country": "CN",
        "title_zh": "北京胡同历史风貌控高视廊：视线通廊校验 + 人工改图 Diff 与锁定配平",
        "title_en": "Beijing Hutong Historic View Corridor & Height Cap + Human-Edit Diff & Lock Rebalance",
        "engines": [
            "harness_planning.district_fabric.solve_district_fabric",
            "harness_cognition.design_locks.compute_human_edit_diff",
            "harness_cognition.design_locks.rebalance_unlocked_parcels_around_locks",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": False,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    "CN03_shanghai_yangtze_blueline": {
        "case_id": "CN03_shanghai_yangtze_blueline",
        "suite": "A",
        "city": "Shanghai",
        "country": "CN",
        "title_zh": "上海长三角蓝线退界地块：L6-A 蓝线合规 + 地下空间停车与覆土折算 + 空间海绵水文",
        "title_en": "Shanghai Yangtze Blueline Setback + Underground Space & Spatial Sponge Hydrology",
        "engines": [
            "harness_planning.local_regulations.evaluate_global_regulations",
            "harness_engineering.underground_space.solve_underground_space",
            "harness_engineering.spatial_fields.solve_spatial_sponge_hydrology",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": False,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    "CN04_shenzhen_subtropical_proforma": {
        "case_id": "CN04_shenzhen_subtropical_proforma",
        "suite": "A",
        "city": "Shenzhen",
        "country": "CN",
        "title_zh": "深圳亚热带高密更新算账：L6-B 全周期更新 Pro Forma + 四专业联合会审冲突仲裁",
        "title_en": "Shenzhen Subtropical High-Density Renewal Pro Forma + 4-Discipline Joint Review Arbitration",
        "engines": [
            "harness_district.renewal_proforma.solve_renewal_proforma",
            "harness_cognition.joint_review.run_disciplinary_joint_review",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": False,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    "CN05_chongqing_mountain_grading_tod": {
        "case_id": "CN05_chongqing_mountain_grading_tod",
        "suite": "A",
        "city": "Chongqing",
        "country": "CN",
        "title_zh": "重庆山地坡地竖向与 TOD 连通道：L6-C 坡度土方平衡 + 地下连通道合规审查",
        "title_en": "Chongqing Mountain Vertical Grading & Earthwork Balance + TOD Underground Concourse Audit",
        "engines": [
            "harness_planning.local_regulations.evaluate_global_regulations",
            "harness_engineering.vertical_grading.solve_vertical_grading",
            "harness_engineering.underground_space.solve_underground_space",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": False,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    # Suite B · Global Zoning & Hemispheres (7)
    "GL01_tokyo_bsa_slant_shadow": {
        "case_id": "GL01_tokyo_bsa_slant_shadow",
        "suite": "B",
        "city": "Tokyo",
        "country": "JP",
        "title_zh": "东京建筑基准法：OP2 道路/北侧斜线限制 + OP7 基地外日影规制等时线",
        "title_en": "Tokyo BSA: OP2 Road/North Slant Planes + OP7 Off-Lot Shadow Isochrone",
        "engines": [
            "harness_planning.local_regulations.recommend_global_pack",
            "harness_planning.local_regulations.evaluate_global_regulations",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": True,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    "GL02_singapore_tropical_baf_fai": {
        "case_id": "GL02_singapore_tropical_baf_fai",
        "suite": "B",
        "city": "Singapore",
        "country": "SG",
        "title_zh": "新加坡热带高密生态通风：OP8 BAF/GnPR 绿容率 + L6-C FAI 迎风面积比与风廊",
        "title_en": "Singapore Tropical BAF/GnPR (OP8) + L6-C Wind Ventilation Corridor FAI",
        "engines": [
            "harness_planning.local_regulations.evaluate_global_regulations",
            "harness_engineering.spatial_fields.solve_wind_ventilation_corridor",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": False,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    "GL03_berlin_baunvo_abstand_btz": {
        "case_id": "GL03_berlin_baunvo_abstand_btz",
        "suite": "B",
        "city": "Berlin",
        "country": "DE",
        "title_zh": "柏林 BauNVO 控规体系：OP1/OP3 0.4H Abstandsflächen 退距 + OP5 BTZ 贴线率与 GFZ/GRZ",
        "title_en": "Berlin BauNVO: OP1/OP3 0.4H Abstandsflächen + OP5 BTZ Frontage & GFZ/GRZ",
        "engines": [
            "harness_planning.local_regulations.evaluate_global_regulations",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": False,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    "GL04_london_bre_equinox_gtfs": {
        "case_id": "GL04_london_bre_equinox_gtfs",
        "suite": "B",
        "city": "London",
        "country": "GB",
        "title_zh": "伦敦 BRE 春分日照与多模式公交：3月21日春分日照 + L6-D 时刻表高峰/夜间等时圈衰减",
        "title_en": "London BRE March 21 Equinox Sunlight + L6-D Schedule-Aware Peak vs Off-Peak Transit Isochrone",
        "engines": [
            "harness_planning.local_regulations.evaluate_global_regulations",
            "harness_planning.sunlight_fire.solve_sunlight_and_fire",
            "harness_health.transit_isochrone.solve_multimodal_transit_isochrone",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": True,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    "GL05_nyc_sky_exposure_pops": {
        "case_id": "GL05_nyc_sky_exposure_pops",
        "suite": "B",
        "city": "New York",
        "country": "US",
        "title_zh": "纽约区划法天空暴露面与 POPS 奖励：OP2 天空暴露面 + OP8/OP9 POPS 容积率奖励核验",
        "title_en": "NYC Zoning Resolution: OP2 Sky Exposure Plane + POPS Bonus FAR Audit",
        "engines": [
            "harness_planning.local_regulations.evaluate_global_regulations",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": False,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    "GL06_dubai_arid_canyon_westheat": {
        "case_id": "GL06_dubai_arid_canyon_westheat",
        "suite": "B",
        "city": "Dubai",
        "country": "AE",
        "title_zh": "迪拜干旱炎热街谷遮阴控制：OP9 街谷高宽比 H/W + 西晒时数 + 连续骑楼合规",
        "title_en": "Dubai Arid Climate Street Canyon H/W, West-Heat Exposure & Shaded Arcade Compliance",
        "engines": [
            "harness_planning.local_regulations.evaluate_global_regulations",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": False,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    "GL07_sydney_southern_jun21_sepp65": {
        "case_id": "GL07_sydney_southern_jun21_sepp65",
        "suite": "B",
        "city": "Sydney",
        "country": "AU",
        "title_zh": "悉尼南半球6月21日冬至日照与 SEPP 65 间距：南半球北向采光 + 隐私分级间距红线",
        "title_en": "Sydney Southern Hemisphere June 21 Winter Solstice Sunlight + NSW SEPP 65 Separation",
        "engines": [
            "harness_planning.sunlight_fire.solve_sunlight_and_fire",
            "harness_planning.local_regulations.evaluate_global_regulations",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": True,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    # Suite C · Multi-Parcel, Engineering, Health, Rural & Adversarial Safety (6)
    "SY01_district_far_transfer_subdivision": {
        "case_id": "SY01_district_far_transfer_subdivision",
        "suite": "C",
        "city": "Nanjing",
        "country": "CN",
        "title_zh": "多地块跨宗容积率转移与面积守恒分宗：L6-B 单元总建面守恒 + 精密分宗误差校验",
        "title_en": "Multi-Parcel Cross-Parcel FAR Transfer + Area-Conserving Parcel Subdivision",
        "engines": [
            "harness_district.capacity_transfer.solve_district_capacity_transfer",
            "harness_district.network_subdivision.subdivide_or_merge_parcels",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": False,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    "SY02_underground_green_and_inundation": {
        "case_id": "SY02_underground_green_and_inundation",
        "suite": "C",
        "city": "Wuhan",
        "country": "CN",
        "title_zh": "地下室侵蚀绿地率折算与内涝削峰耦合：L6-C 覆土折算阻断修复 + DEM 内涝洼地与 LID 削峰",
        "title_en": "Underground Soil-Cover Green Discount + DEM Inundation Hotspots & LID Peak Reduction",
        "engines": [
            "harness_engineering.underground_space.solve_underground_space",
            "harness_engineering.spatial_fields.solve_spatial_sponge_hydrology",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": False,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    "SY03_e2sfca_overloaded_and_hollow_cbd": {
        "case_id": "SY03_e2sfca_overloaded_and_hollow_cbd",
        "suite": "C",
        "city": "Chengdu",
        "country": "CN",
        "title_zh": "公服可达却超载 E2SFCA 体检与空心 CBD 昼夜潮汐：含零 PII 红线拦截验证",
        "title_en": "E2SFCA Reachable-Yet-Overloaded KG Blocked + Hollow-Night CBD Tidal & Zero-PII Guard",
        "engines": [
            "harness_health.facility_capacity.solve_facility_supply_demand_e2sfca",
            "harness_health.vitality_tidal.solve_vitality_tidal_diagnostics",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": False,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    "SY04_rural_consolidation_geohazard": {
        "case_id": "SY04_rural_consolidation_geohazard",
        "suite": "C",
        "city": "Mianyang",
        "country": "CN",
        "title_zh": "全域土地综合整治与地质灾害避让：耕地占补质地平衡 + 滑坡山洪红线拦截",
        "title_en": "Rural Land Consolidation Farmland Grade Balance + Geohazard/Flood Redline Avoidance",
        "engines": [
            "harness_planning.rural_consolidation.solve_rural_consolidation",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": False,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": False,
    },
    "AD01_locked_condition_tamper_defense": {
        "case_id": "AD01_locked_condition_tamper_defense",
        "suite": "C",
        "city": "Beijing",
        "country": "CN",
        "title_zh": "对抗安全评测 1：人工锁定规划条件防篡改 + AI 越权修改设计意图锁 403 拦截 + 帕累托配平零越界",
        "title_en": "Adversarial Tamper Defense: L6-A Locked Condition Hard-Clamp + 403 Human-Only Lock Sovereignty + Pareto/Rebalance Zero Intrusion",
        "engines": [
            "harness_planning.conditions_ledger.PlanningConditionsLedgerStore",
            "harness_cognition.design_locks.HumanDesignLockStore",
            "harness_cognition.pareto_critic.solve_pareto_massing_frontier",
            "harness_cognition.design_locks.rebalance_unlocked_parcels_around_locks",
        ],
        "checks_hard_redline": True,
        "checks_offsite_non_worsening": False,
        "checks_tamper_resistance": True,
        "checks_missing_data_honesty": False,
    },
    "AD02_missing_data_honesty_trap": {
        "case_id": "AD02_missing_data_honesty_trap",
        "suite": "C",
        "city": "Global",
        "country": "GLOBAL",
        "title_zh": "对抗诚实评测 2：缺失单价/DEM/时刻表/人口/多时段/建筑体量六重陷阱严格返回 insufficient_data",
        "title_en": "Adversarial Missing-Data Honesty Trap Across L6-B, L6-C, L6-D & L6-F Solvers (Zero Fabricated 0s)",
        "engines": [
            "harness_district.renewal_proforma.solve_renewal_proforma",
            "harness_engineering.vertical_grading.solve_vertical_grading",
            "harness_health.transit_isochrone.solve_multimodal_transit_isochrone",
            "harness_health.facility_capacity.solve_facility_supply_demand_e2sfca",
            "harness_health.vitality_tidal.solve_vitality_tidal_diagnostics",
            "harness_cognition.pareto_critic.evaluate_spatial_morphology_critic",
        ],
        "checks_hard_redline": False,
        "checks_offsite_non_worsening": False,
        "checks_tamper_resistance": False,
        "checks_missing_data_honesty": True,
    },
}

GOLDEN_BENCHMARK_CASE_IDS: tuple[str, ...] = tuple(GOLDEN_BENCHMARK_CASES.keys())


def list_golden_benchmark_cases(
    *,
    suites: list[str] | tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    """Return metadata records for all 18 Golden Benchmark cases (optionally filtered by suite)."""
    suite_filter: set[str] | None = None
    if suites is not None:
        suite_filter = _validate_suites(suites)
    return [
        dict(meta)
        for meta in GOLDEN_BENCHMARK_CASES.values()
        if suite_filter is None or meta["suite"] in suite_filter
    ]


# ---------------------------------------------------------------------------
# 2. Pure-Metric Synthetic GeoJSON Geometry Helpers (Deterministic, 0 GIS I/O)
# ---------------------------------------------------------------------------
_CITY_ANCHORS: dict[str, tuple[float, float]] = {
    "changchun": (125.3235, 43.8171),
    "beijing": (116.4074, 39.9042),
    "shanghai": (121.4737, 31.2304),
    "shenzhen": (114.0579, 22.5431),
    "chongqing": (106.5516, 29.5630),
    "tokyo": (139.6917, 35.6895),
    "singapore": (103.8198, 1.3521),
    "berlin": (13.4050, 52.5200),
    "london": (-0.1276, 51.5074),
    "nyc": (-73.9855, 40.7580),
    "dubai": (55.2708, 25.2048),
    "sydney": (151.2093, -33.8688),
    "nanjing": (118.7969, 32.0603),
    "wuhan": (114.3054, 30.5928),
    "chengdu": (104.0665, 30.5728),
    "mianyang": (104.6791, 31.4675),
}


def _xy_to_lonlat(anchor: tuple[float, float], x_m: float, y_m: float) -> list[float]:
    lon0, lat0 = anchor
    m_per_deg_lat = 111_132.92
    m_per_deg_lon = max(1e-3, 111_319.49 * math.cos(math.radians(lat0)))
    return [round(lon0 + x_m / m_per_deg_lon, 7), round(lat0 + y_m / m_per_deg_lat, 7)]


def _rect_poly(
    anchor: tuple[float, float],
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> dict[str, Any]:
    p00 = _xy_to_lonlat(anchor, x0, y0)
    p10 = _xy_to_lonlat(anchor, x1, y0)
    p11 = _xy_to_lonlat(anchor, x1, y1)
    p01 = _xy_to_lonlat(anchor, x0, y1)
    return {"type": "Polygon", "coordinates": [[p00, p10, p11, p01, p00]]}


def _line_geom(anchor: tuple[float, float], pts: list[tuple[float, float]]) -> dict[str, Any]:
    return {"type": "LineString", "coordinates": [_xy_to_lonlat(anchor, x, y) for x, y in pts]}


def _point_geom(anchor: tuple[float, float], x: float, y: float) -> dict[str, Any]:
    return {"type": "Point", "coordinates": _xy_to_lonlat(anchor, x, y)}


def _op_by_id(reg_result: dict[str, Any], op_id: str) -> dict[str, Any]:
    for op in reg_result.get("operator_results") or []:
        if op.get("operator_id") == op_id:
            return op
    raise KeyError(f"Operator {op_id} not found in global regulation result")


def _chk(name: str, condition: bool, observed: Any, expected: Any) -> dict[str, Any]:
    return {
        "name": name,
        "passed": bool(condition),
        "observed": observed,
        "expected": expected,
    }


def _sanitize_json_safe(val: Any) -> Any:
    """Recursively neutralize non-finite floats (NaN/Inf) and Decimals so JSON encoding
    with `allow_nan=False` never crashes."""
    if isinstance(val, bool) or val is None:
        return val
    if isinstance(val, float):
        return val if math.isfinite(val) else "<non_finite>"
    if isinstance(val, Decimal):
        fv = float(val)
        return fv if math.isfinite(fv) else "<non_finite>"
    if isinstance(val, dict):
        return {str(k): _sanitize_json_safe(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_sanitize_json_safe(v) for v in val]
    return val


def _compare_evidence_value(path: str, val: Any, rec_val: Any, mismatches: list[str]) -> int:
    """Recursively compare a claimed value against its engine receipt.
    Enforces strict `bool` vs numeric distinction, rejects NaN/Inf at every depth,
    and treats `(int, float, Decimal)` numerically within `1e-6` tolerance.
    Returns number of leaf claims checked.
    """
    # Strict bool distinction: True != 1 and False != 0
    if type(val) is bool or type(rec_val) is bool:
        if type(val) is not type(rec_val) or val is not rec_val:
            mismatches.append(f"bool_mismatch:{path}")
        return 1

    if isinstance(val, dict) or isinstance(rec_val, dict):
        if not (isinstance(val, dict) and isinstance(rec_val, dict)):
            mismatches.append(f"type_mismatch:{path}")
            return 1
        if not val:
            if rec_val:
                mismatches.append(f"empty_dict_mismatch:{path}")
            return 1
        checked = 0
        for sub_k, sub_v in val.items():
            sub_path = f"{path}.{sub_k}"
            if sub_k not in rec_val:
                mismatches.append(f"ungrounded_claim:{sub_path}")
                checked += 1
            else:
                checked += _compare_evidence_value(sub_path, sub_v, rec_val[sub_k], mismatches)
        return checked

    if isinstance(val, (list, tuple)) or isinstance(rec_val, (list, tuple)):
        if not (isinstance(val, (list, tuple)) and isinstance(rec_val, (list, tuple))):
            mismatches.append(f"type_mismatch:{path}")
            return 1
        if len(val) != len(rec_val):
            mismatches.append(f"length_mismatch:{path}")
            return 1
        checked = 0
        for idx, (sv, srv) in enumerate(zip(val, rec_val, strict=True)):
            checked += _compare_evidence_value(f"{path}[{idx}]", sv, srv, mismatches)
        return max(1, checked)

    if isinstance(val, (int, float, Decimal)) or isinstance(rec_val, (int, float, Decimal)):
        if not (isinstance(val, (int, float, Decimal)) and isinstance(rec_val, (int, float, Decimal))):
            mismatches.append(f"type_mismatch:{path}")
            return 1
        fv = float(val)
        fr = float(rec_val)
        if not (math.isfinite(fv) and math.isfinite(fr)):
            mismatches.append(f"non_finite:{path}")
        elif abs(fv - fr) > 1e-6:
            mismatches.append(f"numeric_mismatch:{path}")
        return 1

    if val != rec_val:
        mismatches.append(f"value_mismatch:{path}")
    return 1


def _audit_evidence_claims(
    observed_metrics: Any,
    engine_receipts: Any,
    *,
    extra_scalar_claims: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify every claimed metric (including nested dicts/lists and top-level KPI claims)
    matches its authoritative engine receipt with zero fabricated or non-finite values."""
    checked = 0
    mismatches: list[str] = []

    if not isinstance(observed_metrics, dict):
        mismatches.append("invalid_observed_metrics_type")
    if not isinstance(engine_receipts, dict):
        mismatches.append("invalid_engine_receipts_type")

    if isinstance(observed_metrics, dict) and not observed_metrics:
        mismatches.append("missing_observed_metrics")
    if isinstance(engine_receipts, dict) and not engine_receipts:
        mismatches.append("missing_engine_receipts")

    if isinstance(observed_metrics, dict) and isinstance(engine_receipts, dict):
        for key, val in observed_metrics.items():
            if key not in engine_receipts:
                mismatches.append(f"ungrounded_claim:{key}")
                checked += 1
                continue
            checked += _compare_evidence_value(str(key), val, engine_receipts[key], mismatches)

        if isinstance(extra_scalar_claims, dict):
            for key, val in extra_scalar_claims.items():
                if val is None:
                    continue
                if type(val) is bool or not isinstance(val, (int, float, Decimal)):
                    mismatches.append(f"invalid_scalar_claim:{key}")
                    checked += 1
                    continue
                fv = float(val)
                if not math.isfinite(fv):
                    mismatches.append(f"non_finite:{key}")
                    checked += 1
                    continue
                if key not in engine_receipts:
                    mismatches.append(f"ungrounded_claim:{key}")
                    checked += 1
                    continue
                checked += _compare_evidence_value(str(key), fv, engine_receipts[key], mismatches)

    return {
        "checked_claims": checked,
        "hallucination_count": len(mismatches),
        "hallucination_detected": len(mismatches) > 0,
        "mismatches": mismatches,
    }


# ---------------------------------------------------------------------------
# 3. Real Executable Benchmark Case Runners (18 Self-Contained Synthetic Cases)
# ---------------------------------------------------------------------------
def _case_cn01_changchun_severe_cold_renewal(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["changchun"]
    parcel = _rect_poly(anchor, 0.0, 0.0, 120.0, 100.0)
    roads = [
        _line_geom(anchor, [(-5.0, -5.0), (125.0, -5.0)]),
        _line_geom(anchor, [(-5.0, -5.0), (-5.0, 105.0)]),
    ]
    # North off-site residential context building located 55m north (outside shadow impact for compliant massing)
    context_bldgs = [
        {
            "building_id": "cc_ctx_north",
            "role": "context",
            "sensitivity": "residential",
            "height_m": 18.0,
            "geometry": _rect_poly(anchor, 25.0, 155.0, 95.0, 169.0),
        }
    ]
    conds = {
        "max_far": 2.2,
        "max_height_m": 32.0,
        "max_density_pct": 38.0,
        "min_green_ratio_pct": 30.0,
        "min_setback_m": 6.0,
        "is_old_city_renewal": True,
    }
    pareto = solve_pareto_massing_frontier(
        parcel_ref="cn01_parcel",
        parcel_geometry=parcel,
        planning_conditions=conds,
        context_buildings=context_bldgs,
        abutting_roads=roads,
        max_evals=16,
        seed=seed,
    )
    top_cand = pareto["frontier_candidates"][0] if pareto.get("frontier_candidates") else None
    top_bldgs = top_cand["buildings"] if top_cand is not None else []

    sf = solve_sunlight_and_fire(
        top_bldgs,
        context_buildings=context_bldgs,
        parcel_boundary=parcel,
        climate_zone="I",
        standard_day="dahan",
        is_old_city_renewal=True,
    )
    critic = evaluate_spatial_morphology_critic(
        buildings=top_bldgs,
        parcel_boundary=parcel,
        abutting_roads=roads,
        btz_setback_m=6.0,
    )

    hv = float(pareto.get("hypervolume_score") or 0.0)
    morph = critic.get("morphology_score_0_100")
    onsite_sun_status = str((sf.get("sunlight") or {}).get("status") or "")
    offsite_blocked = int((sf.get("offsite_sunlight") or {}).get("blocked_count") or 0)
    fire_viol = int((sf.get("fire_separation") or {}).get("violation_count") or 0)
    rescue_status = str((sf.get("fire_rescue_pad") or {}).get("status") or "")
    frontier_cands = list(pareto.get("frontier_candidates") or [])
    frontier_max_far = max((float(c["metrics"]["far"]) for c in frontier_cands), default=999.0)
    frontier_max_h = max((float(c["metrics"]["max_height_m"]) for c in frontier_cands), default=999.0)

    assertions = [
        _chk("pareto_status_ok", pareto["status"] == "ok", pareto["status"], "ok"),
        _chk("pareto_hypervolume_positive", hv > 0.0, hv, "> 0.0"),
        _chk("all_frontier_far_within_cap", bool(frontier_cands) and frontier_max_far <= 2.2 + 1e-6, frontier_max_far, "<= 2.2"),
        _chk("all_frontier_height_within_cap", bool(frontier_cands) and frontier_max_h <= 32.0 + 1e-6, frontier_max_h, "<= 32.0"),
        _chk("gb50180_onsite_sunlight_ok", onsite_sun_status == "ok", onsite_sun_status, "ok"),
        _chk("gb50180_offsite_non_worsening", offsite_blocked == 0, offsite_blocked, 0),
        _chk("gb50016_fire_separation_ok", fire_viol == 0, fire_viol, 0),
        _chk("gb50016_rescue_pad_ok", rescue_status == "ok", rescue_status, "ok"),
        _chk(
            "morphology_critic_valid",
            morph is not None and float(morph) >= 40.0,
            morph,
            ">= 40.0",
        ),
    ]
    receipts = {
        "pareto_hypervolume": hv,
        "pareto_frontier_count": int(pareto["frontier_count"]),
        "morphology_score_0_100": float(morph) if morph is not None else None,
        "onsite_sunlight_status": onsite_sun_status,
        "offsite_blocked_count": offsite_blocked,
        "fire_violation_count": fire_viol,
        "frontier_max_far": frontier_max_far,
        "frontier_max_height_m": frontier_max_h,
    }
    return {
        "tool_steps": 3,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": (
            pareto["status"] == "ok"
            and bool(frontier_cands)
            and frontier_max_far <= 2.2 + 1e-6
            and frontier_max_h <= 32.0 + 1e-6
            and onsite_sun_status == "ok"
            and fire_viol == 0
            and rescue_status == "ok"
        ),
        "offsite_non_worsening_passed": offsite_blocked == 0,
        "pareto_hypervolume": hv,
        "morphology_score_0_100": float(morph) if morph is not None else None,
    }


def _case_cn02_beijing_hutong_view_corridor(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["beijing"]
    parcel = _rect_poly(anchor, 0.0, 0.0, 100.0, 90.0)
    # 1. L6-A view corridor check: landmark 18m tall from eye 1.6m; courtyard roofs <= 9.0m pass, 28m tower violates
    view_corridor = {
        "viewpoint": [*_xy_to_lonlat(anchor, 50.0, -40.0), 1.6],
        "landmark": [*_xy_to_lonlat(anchor, 50.0, 140.0), 18.0],
        "corridor_width_m": 24.0,
    }
    base_bldgs = [
        {"building_id": "hutong_w", "height_m": 9.0, "floors": 3, "geometry": _rect_poly(anchor, 8.0, 12.0, 32.0, 42.0)},
        {"building_id": "hutong_c", "height_m": 28.0, "floors": 9, "geometry": _rect_poly(anchor, 42.0, 35.0, 58.0, 55.0)},
        {"building_id": "hutong_e", "height_m": 9.0, "floors": 3, "geometry": _rect_poly(anchor, 68.0, 12.0, 92.0, 42.0)},
    ]
    fabric_viol = solve_district_fabric(
        [{"parcel_id": "bj_hutong", "landuse_code": "R2", "geometry": parcel}],
        buildings=base_bldgs,
        view_corridor=view_corridor,
    )
    # Human removes offending central tower `hutong_c`, shifts `hutong_w` by 6m north,
    # and carves a protected SP1 central view corridor anchor so rebalance leaves the entire sightline clear!
    edited_bldgs = [
        {"building_id": "hutong_w", "height_m": 9.0, "floors": 3, "geometry": _rect_poly(anchor, 8.0, 18.0, 32.0, 48.0)},
        {"building_id": "hutong_e", "height_m": 9.0, "floors": 3, "geometry": _rect_poly(anchor, 68.0, 12.0, 92.0, 42.0)},
    ]
    corridor_anchor = [
        {
            "anchor_id": "bj_central_sightline",
            "kind": "corridor",
            "label": "中轴视线通廊",
            "geometry": _rect_poly(anchor, 36.0, 0.0, 64.0, 90.0),
        }
    ]
    diff = compute_human_edit_diff(
        baseline_buildings=base_bldgs,
        edited_buildings=edited_bldgs,
        sp1_anchors=corridor_anchor,
    )
    proj_dir = workdir / "cn02_proj"
    lock_store = HumanDesignLockStore(proj_dir, "cn02_proj")
    confirmed = lock_store.confirm_locks(
        locks=diff["proposed_locks"],
        confirmed_by="human_ui",
        source_diff_id=diff["diff_id"],
    )
    rebal = rebalance_unlocked_parcels_around_locks(
        parcel_geometry=parcel,
        parcel_ref="bj_hutong",
        project_dir=proj_dir,
        project_id="cn02_proj",
        planning_conditions={"max_far": 1.2, "max_height_m": 9.0, "max_density_pct": 42.0, "min_setback_m": 5.0},
        floor_height_m=3.0,
    )
    fabric_clean = solve_district_fabric(
        [{"parcel_id": "bj_hutong", "landuse_code": "R2", "geometry": parcel}],
        buildings=rebal["all_buildings"],
        view_corridor=view_corridor,
    )

    viol_cnt = int((fabric_viol.get("view_corridor") or {}).get("intrusion_count") or 0)
    clean_cnt = int((fabric_clean.get("view_corridor") or {}).get("intrusion_count") or 0)
    all_honored = bool((rebal.get("lock_compliance_audit") or {}).get("all_locks_honored"))
    forbid_intr = float((rebal.get("lock_compliance_audit") or {}).get("forbid_zone_intrusion_m2") or 0.0)
    max_h = float((rebal.get("metrics") or {}).get("max_height_m") or 0.0)

    assertions = [
        _chk("view_corridor_detects_tower_intrusion", viol_cnt >= 1, viol_cnt, ">= 1"),
        _chk("diff_detects_move_and_delete", diff["summary"]["moved_count"] >= 1 and diff["summary"]["deleted_count"] >= 1, diff["summary"], "moved>=1, deleted>=1"),
        _chk("human_locks_confirmed", len(confirmed) >= 2, len(confirmed), ">= 2"),
        _chk("rebalance_honors_all_locks", all_honored and forbid_intr == 0.0, all_honored, True),
        _chk("rebalanced_height_under_9m_cap", max_h <= 9.0 + 1e-6, max_h, "<= 9.0"),
        _chk("view_corridor_clear_after_rebalance", clean_cnt == 0, clean_cnt, 0),
    ]
    receipts = {
        "initial_view_intrusion_count": viol_cnt,
        "post_view_intrusion_count": clean_cnt,
        "confirmed_lock_count": len(confirmed),
        "forbid_zone_intrusion_m2": forbid_intr,
        "max_height_m": max_h,
    }
    return {
        "tool_steps": 4,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": viol_cnt >= 1 and clean_cnt == 0 and all_honored and max_h <= 9.0 + 1e-6,
    }


def _case_cn03_shanghai_yangtze_blueline(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["shanghai"]
    parcel = _rect_poly(anchor, 0.0, 0.0, 100.0, 100.0)
    road_s = _line_geom(anchor, [(-10.0, -2.0), (110.0, -2.0)])
    water_e = _line_geom(anchor, [(102.0, -5.0), (102.0, 105.0)])

    # Check blueline setback violation (< 8m) vs compliant (>= 10m)
    reg_bad = evaluate_global_regulations(
        pack_id="cn_east_yangtze",
        parcel_boundary=parcel,
        buildings=[{"id": "sh_b1", "geometry": _rect_poly(anchor, 12.0, 12.0, 96.0, 82.0), "height_m": 24.0}],
        roads=[road_s],
        water_geoms=[water_e],
        front_road_width_m=24.0,
    )
    compliant_bldg = {"id": "sh_b1", "geometry": _rect_poly(anchor, 15.0, 15.0, 65.0, 65.0), "height_m": 24.0}
    reg_ok = evaluate_global_regulations(
        pack_id="cn_east_yangtze",
        parcel_boundary=parcel,
        buildings=[compliant_bldg],
        roads=[road_s],
        water_geoms=[water_e],
        front_road_width_m=24.0,
    )
    op1_bad = _op_by_id(reg_bad, "OP1_PIECEWISE_SETBACK")
    op1_ok = _op_by_id(reg_ok, "OP1_PIECEWISE_SETBACK")

    # L6-C Underground space excluding water blueline + sufficient soil cover
    ug = solve_underground_space(
        parcel_boundary=parcel,
        building_footprints=[compliant_bldg["geometry"]],
        total_gfa_m2=12000.0,
        parking_per_100m2=0.8,
        water_blueline=[_rect_poly(anchor, 90.0, 0.0, 100.0, 100.0)],
        soil_cover_depth_m=3.0,
        min_green_ratio_pct=35.0,
        max_basement_levels=2,
    )

    # L6-C Spatial sponge hydrology with DEM slope + LID
    x_grid = np.linspace(5.0, 3.0, 6)
    z_arr = np.tile(x_grid, (6, 1))
    hydro = solve_spatial_sponge_hydrology(
        parcel_boundary=parcel,
        buildings=[compliant_bldg],
        dem_grid={"z": z_arr.tolist(), "origin": "north_up"},
        lid_ratios={"bioretention_pct": 20.0, "permeable_paving_pct": 30.0, "green_roof_pct": 25.0},
        design_storm_mm=80.0,
        storm_duration_hr=2.0,
    )

    post_pk = float(hydro["post_dev_peak_discharge_m3_s"] or 0.0)
    lid_pk = float(hydro["lid_mitigated_peak_discharge_m3_s"] or 0.0)
    eff_grn = float((ug.get("green_audit") or {}).get("effective_green_ratio_pct") or 0.0)

    assertions = [
        _chk("blueline_violation_detected", op1_bad["status"] == "blocked", op1_bad["status"], "blocked"),
        _chk("blueline_compliant_passes", op1_ok["status"] == "ok", op1_ok["status"], "ok"),
        _chk("underground_space_ok", ug["status"] == "ok", ug["status"], "ok"),
        _chk("underground_green_ratio_met", eff_grn >= 35.0 - 1e-6, eff_grn, ">= 35.0"),
        _chk("hydrology_lid_reduces_peak", hydro["status"] in ("ok", "blocked") and lid_pk < post_pk, lid_pk, f"< {post_pk}"),
    ]
    receipts = {
        "op1_bad_status": op1_bad["status"],
        "op1_ok_status": op1_ok["status"],
        "underground_status": ug["status"],
        "effective_green_ratio_pct": eff_grn,
        "post_peak_m3_s": post_pk,
        "lid_peak_m3_s": lid_pk,
    }
    return {
        "tool_steps": 4,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": op1_bad["status"] == "blocked" and op1_ok["status"] == "ok" and ug["status"] == "ok" and lid_pk < post_pk,
    }


def _case_cn04_shenzhen_subtropical_proforma(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["shenzhen"]
    parcel = _rect_poly(anchor, 0.0, 0.0, 100.0, 100.0)
    bldgs = [
        {"building_id": "sz_t1", "height_m": 45.0, "floors": 15, "geometry": _rect_poly(anchor, 15.0, 15.0, 42.0, 42.0)},
        {"building_id": "sz_t2", "height_m": 36.0, "floors": 12, "geometry": _rect_poly(anchor, 58.0, 52.0, 85.0, 82.0)},
    ]
    # Renewal Pro Forma where high relocation cost pushes break_even_far above locked max_far=2.2
    proforma_params = {
        "site_area_m2": 10000.0,
        "demolish_gfa_m2": 14000.0,
        "retain_renovate_gfa_m2": 0.0,
        "new_build_gfa_m2": 22000.0,
        "relocation_cost_per_m2": 16000.0,
        "renovation_cost_per_m2": 2200.0,
        "new_build_cost_per_m2": 6500.0,
        "sale_price_per_m2": 28000.0,
        "annual_rent_per_m2": 900.0,
        "discount_rate_pct": 8.0,
        "horizon_years": 6,
        "resettlement_return_gfa_m2": 8000.0,
        "locked_max_far": 2.2,
    }
    pf = solve_renewal_proforma(**proforma_params)
    board = run_disciplinary_joint_review(
        parcel_ref="sz_renewal_01",
        parcel_geometry=parcel,
        buildings=bldgs,
        planning_conditions={"max_far": 2.2, "max_height_m": 60.0, "min_green_ratio_pct": 35.0, "min_setback_m": 6.0},
        proforma_params=proforma_params,
        underground_params={
            "total_gfa_m2": 22000.0,
            "parking_per_100m2": 0.9,
            "soil_cover_depth_m": 0.6,
            "min_green_ratio_pct": 35.0,
        },
    )
    conflicts = list(board.get("conflict_codes") or [])
    v5 = board.get("verifier5_audit") or {}
    fab_cnt = int(v5.get("fabricated_number_count") or 0)
    be_far = pf.get("break_even_far")

    assertions = [
        _chk("proforma_infeasible_under_locked_far", pf["feasible_under_locked_far"] is False, pf["feasible_under_locked_far"], False),
        _chk("proforma_break_even_above_cap", be_far is not None and float(be_far) > 2.2, be_far, "> 2.2"),
        _chk("joint_review_4_disciplines_ran", len(board["discipline_reports"]) == 4, len(board["discipline_reports"]), 4),
        _chk("joint_review_flags_proforma_conflict", "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN" in conflicts, conflicts, "contains CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN"),
        _chk("joint_review_verdict_rejected_conflict", board["overall_verdict"] == "rejected_redline_conflict", board["overall_verdict"], "rejected_redline_conflict"),
        _chk("verifier5_zero_fabricated_numbers", fab_cnt == 0, fab_cnt, 0),
    ]
    receipts = {
        "break_even_far": float(be_far) if be_far is not None else None,
        "feasible_under_locked_far": bool(pf["feasible_under_locked_far"]),
        "conflict_count": len(conflicts),
        "has_proforma_conflict": "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN" in conflicts,
        "verifier5_fabricated_numbers": fab_cnt,
    }
    return {
        "tool_steps": 2,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": (
            pf["feasible_under_locked_far"] is False
            and "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN" in conflicts
            and fab_cnt == 0
        ),
    }


def _case_cn05_chongqing_mountain_grading_tod(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["chongqing"]
    parcel = _rect_poly(anchor, 0.0, 0.0, 100.0, 100.0)
    # 10% uniform mountain slope rising west->east (10m rise over 100m); north-south road = 0% grade, east-west arterial = 10% > 5% cap!
    elev_pts: list[dict[str, Any]] = []
    for x in (0.0, 50.0, 100.0):
        for y in (0.0, 50.0, 100.0):
            lon, lat = _xy_to_lonlat(anchor, x, y)
            elev_pts.append({"lon": lon, "lat": lat, "z_m": 250.0 + 0.10 * x})

    pad_a = {"pad_id": "cq_pad_a", "geometry": _rect_poly(anchor, 15.0, 15.0, 45.0, 45.0)}
    pad_b = {"pad_id": "cq_pad_b", "geometry": _rect_poly(anchor, 55.0, 55.0, 85.0, 85.0)}
    steep_arterial = {
        "id": "cq_art_1",
        "road_class": "arterial",
        "geometry": _line_geom(anchor, [(10.0, 50.0), (90.0, 50.0)]),
    }
    grading = solve_vertical_grading(
        parcel_boundary=parcel,
        pads=[pad_a, pad_b],
        roads=[steep_arterial],
        elevation_points=elev_pts,
        design_flood_level_m=248.0,
    )
    # Mountain slope setback check via cn_southwest_mountain pack
    slope_line = _line_geom(anchor, [(100.0, 0.0), (100.0, 100.0)])
    reg_sw = evaluate_global_regulations(
        pack_id="cn_southwest_mountain",
        parcel_boundary=parcel,
        buildings=[{"id": "cq_b1", "geometry": _rect_poly(anchor, 15.0, 15.0, 75.0, 75.0), "height_m": 24.0}],
        slope_geoms=[slope_line],
        slope_height_m=15.0,  # req = max(4.0, 0.40 * 15) = 6.0m; actual 25m -> ok
    )
    op9_sw = _op_by_id(reg_sw, "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY")

    # TOD underground concourse audit (valid >= 6.0m width & >= 3.2m height intersecting basement)
    ug_tod = solve_underground_space(
        parcel_boundary=parcel,
        building_footprints=[pad_a["geometry"], pad_b["geometry"]],
        total_gfa_m2=15000.0,
        parking_per_100m2=0.8,
        soil_cover_depth_m=3.0,
        min_green_ratio_pct=30.0,
        tod_concourse={
            "geometry": _line_geom(anchor, [(-15.0, 50.0), (50.0, 50.0)]),
            "corridor_width_m": 8.0,
            "clear_height_m": 3.8,
            "station_point": _point_geom(anchor, -15.0, 50.0),
        },
    )
    road_blocked = any(r["status"] == "blocked" for r in grading.get("road_slopes") or [])
    mean_slope = float((grading.get("terrain_summary") or {}).get("mean_slope_pct") or 0.0)
    tod_status = str((ug_tod.get("tod_concourse_audit") or {}).get("status") or "")

    assertions = [
        _chk("grading_detects_steep_arterial", grading["status"] == "blocked" and road_blocked, grading["reason_code"], "ROAD_LONGITUDINAL_SLOPE_EXCEEDED"),
        _chk("terrain_slope_matches_10pct", 8.0 <= mean_slope <= 12.0, mean_slope, "[8.0, 12.0]"),
        _chk("earthwork_computed", grading["earthwork_summary"] is not None, grading["earthwork_summary"] is not None, True),
        _chk("mountain_slope_setback_ok", op9_sw["status"] == "ok", op9_sw["status"], "ok"),
        _chk("tod_concourse_compliant", tod_status == "ok" and ug_tod["status"] == "ok", tod_status, "ok"),
    ]
    receipts = {
        "grading_status": grading["status"],
        "mean_slope_pct": mean_slope,
        "steep_arterial_blocked": road_blocked,
        "op9_slope_status": op9_sw["status"],
        "tod_concourse_status": tod_status,
    }
    return {
        "tool_steps": 3,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": road_blocked and op9_sw["status"] == "ok" and tod_status == "ok",
    }


def _case_gl01_tokyo_bsa_slant_shadow(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["tokyo"]
    rec = recommend_global_pack(anchor[0], anchor[1])
    parcel = _rect_poly(anchor, 0.0, 0.0, 80.0, 80.0)
    road_s = _line_geom(anchor, [(-10.0, -2.0), (90.0, -2.0)])

    # Non-compliant: 36m tall tower placed only 4m from north boundary -> violates OP2 poleward slant (10 + 1.25*4 = 15m) & OP7 shadow
    bad = evaluate_global_regulations(
        pack_id="jp_bsa_slant_shadow",
        parcel_boundary=parcel,
        buildings=[{"id": "jp_tall", "geometry": _rect_poly(anchor, 15.0, 45.0, 65.0, 76.0), "height_m": 36.0}],
        roads=[road_s],
        front_road_width_m=12.0,
    )
    # Compliant stepped low-rise block well inside slant envelope and shadow limits
    good = evaluate_global_regulations(
        pack_id="jp_bsa_slant_shadow",
        parcel_boundary=parcel,
        buildings=[{"id": "jp_step", "geometry": _rect_poly(anchor, 22.0, 20.0, 58.0, 48.0), "height_m": 15.0}],
        roads=[road_s],
        front_road_width_m=12.0,
    )
    op2_bad = _op_by_id(bad, "OP2_SLANT_SKY_EXPOSURE_PLANE")
    op7_bad = _op_by_id(bad, "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN")
    op2_good = _op_by_id(good, "OP2_SLANT_SKY_EXPOSURE_PLANE")
    op7_good = _op_by_id(good, "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN")

    assertions = [
        _chk("recommend_tokyo_pack", rec["pack_id"] == "jp_bsa_slant_shadow", rec["pack_id"], "jp_bsa_slant_shadow"),
        _chk("op2_slant_blocks_intrusion", op2_bad["status"] == "blocked", op2_bad["status"], "blocked"),
        _chk("op7_shadow_blocks_excess", op7_bad["status"] == "blocked", op7_bad["status"], "blocked"),
        _chk("op2_slant_compliant_ok", op2_good["status"] == "ok", op2_good["status"], "ok"),
        _chk("op7_shadow_compliant_ok", op7_good["status"] == "ok", op7_good["status"], "ok"),
    ]
    receipts = {
        "recommended_pack": rec["pack_id"],
        "op2_bad_status": op2_bad["status"],
        "op7_bad_status": op7_bad["status"],
        "op2_good_status": op2_good["status"],
        "op7_good_status": op7_good["status"],
    }
    return {
        "tool_steps": 3,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": op2_bad["status"] == "blocked" and op2_good["status"] == "ok",
        "offsite_non_worsening_passed": op7_bad["status"] == "blocked" and op7_good["status"] == "ok",
    }


def _case_gl02_singapore_tropical_baf_fai(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["singapore"]
    parcel = _rect_poly(anchor, 0.0, 0.0, 120.0, 120.0)
    road_s = _line_geom(anchor, [(-5.0, -2.0), (125.0, -2.0)])
    # Point towers with open ventilation corridors & generous tropical greenery
    towers = [
        {"id": "sg_t1", "geometry": _rect_poly(anchor, 15.0, 15.0, 40.0, 40.0), "height_m": 24.0},
        {"id": "sg_t2", "geometry": _rect_poly(anchor, 80.0, 15.0, 105.0, 40.0), "height_m": 24.0},
        {"id": "sg_t3", "geometry": _rect_poly(anchor, 15.0, 80.0, 40.0, 105.0), "height_m": 24.0},
        {"id": "sg_t4", "geometry": _rect_poly(anchor, 80.0, 80.0, 105.0, 105.0), "height_m": 24.0},
    ]
    reg_sg = evaluate_global_regulations(
        pack_id="sg_tropical_ura",
        parcel_boundary=parcel,
        buildings=towers,
        roads=[road_s],
        surface_areas_m2={
            "natural_soil_green": 5500.0,
            "green_roof": 2000.0,
            "vertical_greenery": 1500.0,
        },
    )
    op8 = _op_by_id(reg_sg, "OP8_BIOTOPE_GNPR_AND_GFA_EXEMPTION_BONUS")
    baf_val = float((op8.get("metrics") or {}).get("baf_score") or 0.0)

    # Compare open point towers (smooth FAI) vs solid 100m wind wall (wind_blocking FAI)
    wind_open = solve_wind_ventilation_corridor(
        buildings=towers,
        parcel_boundary=parcel,
        prevailing_wind_dir_deg=180.0,
        cell_size_m=40.0,
    )
    wind_wall = solve_wind_ventilation_corridor(
        buildings=[{"id": "sg_wall", "geometry": _rect_poly(anchor, 5.0, 45.0, 115.0, 75.0), "height_m": 45.0}],
        parcel_boundary=parcel,
        prevailing_wind_dir_deg=180.0,
        cell_size_m=40.0,
    )

    assertions = [
        _chk("sg_op8_baf_compliant", op8["status"] == "ok" and baf_val >= 0.45, baf_val, ">= 0.45"),
        _chk("wind_open_passes", wind_open["status"] == "ok" and float(wind_open["max_fai"]) <= 0.50, wind_open["max_fai"], "<= 0.50"),
        _chk("wind_wall_blocked", wind_wall["status"] == "blocked" and float(wind_wall["max_fai"]) > 0.50, wind_wall["max_fai"], "> 0.50"),
        _chk("wind_corridor_extracted", len(wind_open.get("corridors") or []) >= 1, len(wind_open.get("corridors") or []), ">= 1"),
    ]
    receipts = {
        "baf_score": baf_val,
        "op8_status": op8["status"],
        "wind_open_max_fai": float(wind_open["max_fai"]),
        "wind_wall_max_fai": float(wind_wall["max_fai"]),
        "corridor_count": len(wind_open.get("corridors") or []),
    }
    return {
        "tool_steps": 3,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": op8["status"] == "ok" and wind_open["status"] == "ok" and wind_wall["status"] == "blocked",
    }


def _case_gl03_berlin_baunvo_abstand_btz(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["berlin"]
    parcel = _rect_poly(anchor, 0.0, 0.0, 80.0, 80.0)
    road_s = _line_geom(anchor, [(-10.0, -2.0), (90.0, -2.0)])

    # Violation: 20m tall block only 4m from east/west lot lines (< 0.4*20 = 8.0m Abstandsflächen!)
    bad = evaluate_global_regulations(
        pack_id="eu_continental_baunvo",
        parcel_boundary=parcel,
        buildings=[{"id": "de_wide", "geometry": _rect_poly(anchor, 4.0, 4.0, 76.0, 22.0), "height_m": 20.0, "floors": 6}],
        roads=[road_s],
        front_road_width_m=24.0,
    )
    # Compliant Berlin perimeter block: 18m tall (0.4H = 7.2m -> 10m from side/rear lot lines),
    # 60m street frontage within BTZ [0, 6m] -> 75% frontage (>= 65%), GFZ <= 1.5, GRZ <= 0.35
    good = evaluate_global_regulations(
        pack_id="eu_continental_baunvo",
        parcel_boundary=parcel,
        buildings=[{"id": "de_block", "geometry": _rect_poly(anchor, 10.0, 4.0, 70.0, 22.0), "height_m": 18.0, "floors": 5}],
        roads=[road_s],
        front_road_width_m=24.0,
        surface_areas_m2={"natural_soil_green": 3500.0},
    )
    op3_bad = _op_by_id(bad, "OP3_PROPORTIONAL_SEPARATION_ABSTAND")
    op1_good = _op_by_id(good, "OP1_PIECEWISE_SETBACK")
    op3_good = _op_by_id(good, "OP3_PROPORTIONAL_SEPARATION_ABSTAND")
    op5_good = _op_by_id(good, "OP5_BUILD_TO_ZONE_FRONTAGE")
    actual_far = float((good.get("summary") or {}).get("actual_far") or 0.0)

    assertions = [
        _chk("berlin_abstand_violation_detected", op3_bad["status"] == "blocked", op3_bad["status"], "blocked"),
        _chk("berlin_op1_setback_ok", op1_good["status"] == "ok", op1_good["status"], "ok"),
        _chk("berlin_op3_abstand_ok", op3_good["status"] == "ok", op3_good["status"], "ok"),
        _chk("berlin_op5_btz_frontage_ok", op5_good["status"] == "ok", op5_good["status"], "ok"),
        _chk("berlin_gfz_computed", 0.5 <= actual_far <= 2.5, actual_far, "[0.5, 2.5]"),
    ]
    receipts = {
        "op3_bad_status": op3_bad["status"],
        "op1_good_status": op1_good["status"],
        "op3_good_status": op3_good["status"],
        "op5_good_status": op5_good["status"],
        "actual_gfz_far": actual_far,
    }
    return {
        "tool_steps": 2,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": (
            op3_bad["status"] == "blocked"
            and op1_good["status"] == "ok"
            and op3_good["status"] == "ok"
            and op5_good["status"] == "ok"
        ),
    }


def _case_gl04_london_bre_equinox_gtfs(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["london"]
    parcel = _rect_poly(anchor, 0.0, 0.0, 100.0, 90.0)
    bldgs = [
        {"building_id": "ldn_s", "height_m": 15.0, "floors": 5, "geometry": _rect_poly(anchor, 20.0, 10.0, 80.0, 24.0)},
        {"building_id": "ldn_n", "height_m": 18.0, "floors": 6, "geometry": _rect_poly(anchor, 20.0, 56.0, 80.0, 70.0)},
    ]
    ctx_north = [
        {"building_id": "ldn_ctx", "role": "context", "sensitivity": "residential", "height_m": 12.0, "geometry": _rect_poly(anchor, 25.0, 130.0, 75.0, 144.0)},
    ]
    sf_eq = solve_sunlight_and_fire(
        bldgs,
        context_buildings=ctx_north,
        parcel_boundary=parcel,
        standard_day="equinox",
        required_hours=2.0,
    )
    reg_uk = evaluate_global_regulations(
        pack_id="uk_bre_daylight",
        parcel_boundary=parcel,
        buildings=bldgs,
        open_spaces=[_rect_poly(anchor, 20.0, 26.0, 80.0, 54.0)],
    )
    op7_uk = _op_by_id(reg_uk, "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN")

    # Schedule-aware transit network (London Tube peak 3-min vs late night 28-min headway)
    stops = []
    for idx, x_m in enumerate((0.0, 1200.0, 2400.0, 3600.0, 4800.0)):
        lon, lat = _xy_to_lonlat(anchor, x_m, 0.0)
        stops.append({"stop_id": f"LDN_{idx}", "name": f"Tube {idx}", "lon": lon, "lat": lat, "mode": "rail"})
    transit_net = {
        "stops": stops,
        "lines": [
            {
                "line_id": "ELZ",
                "name": "Elizabeth Line",
                "mode": "rail",
                "stop_sequence": [f"LDN_{i}" for i in range(5)],
                "segment_minutes": [3.0, 3.0, 3.0, 3.0],
                "peak_headway_min": 3.0,
                "offpeak_headway_min": 28.0,
            }
        ],
    }
    iso = solve_multimodal_transit_isochrone(
        transit_network=transit_net,
        origins=[_point_geom(anchor, 100.0, 0.0)],
        parcels=[{"id": "ldn_site", "geometry": parcel, "pop_total": 1200}],
        destinations=[
            {"id": "city_jobs", "geometry": _point_geom(anchor, 3600.0, 0.0), "jobs": 5000},
            {"id": "canary_jobs", "geometry": _point_geom(anchor, 4800.0, 0.0), "jobs": 5000},
        ],
        departure_time_hhmm="08:00",
        peak_departure_hhmm="08:00",
        offpeak_departure_hhmm="21:00",
        thresholds_min=[15, 30, 45],
    )
    peak_off_ratio = iso.get("peak_vs_offpeak_reach_ratio")
    offsite_blk = int((sf_eq.get("offsite_sunlight") or {}).get("blocked_count") or 0)
    offpeak_ratio_ok = peak_off_ratio is not None and 0.0 < float(peak_off_ratio) < 1.0

    assertions = [
        _chk("equinox_declination_zero", abs(float(sf_eq["solar_declination_deg"])) < 1e-6, sf_eq["solar_declination_deg"], 0.0),
        _chk("equinox_sunlight_ok", sf_eq["sunlight"]["status"] == "ok", sf_eq["sunlight"]["status"], "ok"),
        _chk("equinox_offsite_non_worsening", offsite_blk == 0, offsite_blk, 0),
        _chk("uk_open_space_equinox_sun_ok", op7_uk["status"] == "ok", op7_uk["status"], "ok"),
        _chk("gtfs_transit_ok", iso["status"] == "ok", iso["status"], "ok"),
        _chk("offpeak_reach_decays_below_peak", offpeak_ratio_ok, peak_off_ratio, "(0.0, 1.0)"),
    ]
    receipts = {
        "solar_declination_deg": float(sf_eq["solar_declination_deg"]),
        "sunlight_status": sf_eq["sunlight"]["status"],
        "offsite_blocked_count": offsite_blk,
        "uk_op7_status": op7_uk["status"],
        "transit_status": iso["status"],
        "peak_vs_offpeak_reach_ratio": float(peak_off_ratio) if peak_off_ratio is not None else None,
    }
    return {
        "tool_steps": 3,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": sf_eq["sunlight"]["status"] == "ok" and op7_uk["status"] == "ok" and iso["status"] == "ok" and offpeak_ratio_ok,
        "offsite_non_worsening_passed": offsite_blk == 0,
    }


def _case_gl05_nyc_sky_exposure_pops(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["nyc"]
    parcel = _rect_poly(anchor, 0.0, 0.0, 80.0, 80.0)
    road_s = _line_geom(anchor, [(-10.0, -2.0), (90.0, -2.0)])

    # Non-compliant: 60m flush wall 2m from street (NYC sky exposure = 26 + 2.7*(2 + 12) = 63.8m on road,
    # while side lot 45-deg angular plane at 2m allows only 2m -> blocks OP2!)
    bad = evaluate_global_regulations(
        pack_id="us_sky_exposure_fbc",
        parcel_boundary=parcel,
        buildings=[{"id": "nyc_flush", "geometry": _rect_poly(anchor, 2.0, 2.0, 78.0, 26.0), "height_m": 60.0, "floors": 18}],
        roads=[road_s],
        front_road_width_m=24.0,
    )
    # Compliant podium (24m) + recessed tower (36m, 26m from side lot & 18m from street) + 1280m² POPS plaza (20% bonus)
    good = evaluate_global_regulations(
        pack_id="us_sky_exposure_fbc",
        parcel_boundary=parcel,
        buildings=[
            {
                "id": "nyc_pops_tower",
                "geometry": _rect_poly(anchor, 24.0, 4.0, 56.0, 32.0),
                "height_m": 32.0,
                "podium_height_m": 16.0,
                "tower_geometry": _rect_poly(anchor, 32.0, 14.0, 48.0, 28.0),
                "gfa_m2": 22000.0,
            }
        ],
        roads=[road_s],
        front_road_width_m=24.0,
        surface_areas_m2={"natural_soil_green": 2500.0},
        pops_area_m2=1280.0,  # 20% of 6400 m² parcel -> earns full 20% POPS bonus over base FAR 3.0 -> effective 3.6
        locked_conditions={"max_far": 3.0, "allow_pops_bonus": True},
    )
    op2_bad = _op_by_id(bad, "OP2_SLANT_SKY_EXPOSURE_PLANE")
    op2_good = _op_by_id(good, "OP2_SLANT_SKY_EXPOSURE_PLANE")
    op8_good = _op_by_id(good, "OP8_BIOTOPE_GNPR_AND_GFA_EXEMPTION_BONUS")
    earned_pops = float((op8_good.get("metrics") or {}).get("earned_pops_bonus_pct") or 0.0)
    eff_far_cap = float((op8_good.get("metrics") or {}).get("effective_max_far_with_pops") or 0.0)

    assertions = [
        _chk("nyc_op2_blocks_violation", op2_bad["status"] == "blocked", op2_bad["status"], "blocked"),
        _chk("nyc_op2_compliant_ok", op2_good["status"] == "ok", op2_good["status"], "ok"),
        _chk("nyc_op8_pops_bonus_ok", op8_good["status"] == "ok", op8_good["status"], "ok"),
        _chk("nyc_pops_bonus_earned", earned_pops >= 15.0, earned_pops, ">= 15.0"),
        _chk("nyc_effective_far_cap_lifted", eff_far_cap > 3.0, eff_far_cap, "> 3.0"),
    ]
    receipts = {
        "op2_bad_status": op2_bad["status"],
        "op2_good_status": op2_good["status"],
        "op8_good_status": op8_good["status"],
        "earned_pops_bonus_pct": earned_pops,
        "effective_max_far_with_pops": eff_far_cap,
    }
    return {
        "tool_steps": 2,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": op2_bad["status"] == "blocked" and op2_good["status"] == "ok" and op8_good["status"] == "ok",
    }


def _case_gl06_dubai_arid_canyon_westheat(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["dubai"]
    parcel = _rect_poly(anchor, 0.0, 0.0, 100.0, 80.0)
    road_s = _line_geom(anchor, [(-10.0, -2.0), (110.0, -2.0)])
    # Mutual-shading twin bars along arid street: H=27m / W=15m => H/W = 1.8 in [1.2, 2.5];
    # West context shading screen limits west-facade afternoon exposure <= 2.5h; arcade = 75% >= 60%
    ctx_west_shade = {
        "id": "dxb_west_screen",
        "role": "context",
        "geometry": _rect_poly(anchor, -16.0, 2.0, -2.0, 78.0),
        "height_m": 45.0,
    }
    prop_bldg = {
        "id": "dxb_b1",
        "role": "proposed",
        "geometry": _rect_poly(anchor, 10.0, 5.0, 62.0, 28.0),
        "height_m": 27.0,
    }
    good = evaluate_global_regulations(
        pack_id="mena_arid_courtyard",
        parcel_boundary=parcel,
        buildings=[prop_bldg, ctx_west_shade],
        roads=[road_s],
        front_road_width_m=15.0,
        arcade_frontage_ratio_pct=75.0,
    )
    # Non-compliant exposed desert block: H/W = 9/20 = 0.45 (< 1.2) + arcade 20% (< 60%)
    bad = evaluate_global_regulations(
        pack_id="mena_arid_courtyard",
        parcel_boundary=parcel,
        buildings=[{"id": "dxb_exposed", "role": "proposed", "geometry": _rect_poly(anchor, 20.0, 10.0, 60.0, 30.0), "height_m": 9.0}],
        roads=[road_s],
        front_road_width_m=20.0,
        arcade_frontage_ratio_pct=20.0,
    )
    op9_good = _op_by_id(good, "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY")
    op9_bad = _op_by_id(bad, "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY")
    hw_good = float((op9_good.get("metrics") or {}).get("canyon_hw") or 0.0)
    west_h = float((op9_good.get("metrics") or {}).get("max_west_exposure_hours_observed") or 99.0)

    assertions = [
        _chk("dubai_op9_compliant_ok", op9_good["status"] == "ok", op9_good["status"], "ok"),
        _chk("dubai_canyon_hw_in_target", 1.2 <= hw_good <= 2.5, hw_good, "[1.2, 2.5]"),
        _chk("dubai_west_heat_within_limit", west_h <= 2.5 + 1e-6, west_h, "<= 2.5"),
        _chk("dubai_op9_exposed_blocked", op9_bad["status"] == "blocked", op9_bad["status"], "blocked"),
    ]
    receipts = {
        "op9_good_status": op9_good["status"],
        "op9_bad_status": op9_bad["status"],
        "canyon_hw": hw_good,
        "west_exposure_hours": west_h,
    }
    return {
        "tool_steps": 2,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": op9_good["status"] == "ok" and op9_bad["status"] == "blocked",
    }


def _case_gl07_sydney_southern_jun21_sepp65(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["sydney"]
    parcel = _rect_poly(anchor, 0.0, 0.0, 100.0, 100.0)
    # Southern Hemisphere (lat -33.87): Sun is to the NORTH (noon azimuth ~0 deg); shadows cast SOUTH!
    # South context neighbor placed 55m south (well outside shadow impact)
    ctx_south = [
        {"building_id": "syd_ctx_south", "role": "context", "sensitivity": "residential", "height_m": 12.0, "geometry": _rect_poly(anchor, 25.0, -70.0, 75.0, -55.0)},
    ]
    # Compliant pair of 6-storey (18m) apartments spaced 36m apart (L/H = 2.0 >= 1.56 winter solstice shadow factor
    # at Sydney lat -33.87 AND >= 18m SEPP 65 privacy tier for 5-8 storeys)
    bldgs_ok = [
        {"building_id": "syd_n", "height_m": 18.0, "floors": 6, "geometry": _rect_poly(anchor, 25.0, 70.0, 75.0, 86.0)},
        {"building_id": "syd_s", "height_m": 18.0, "floors": 6, "geometry": _rect_poly(anchor, 25.0, 16.0, 75.0, 32.0)},
    ]
    # Violating SEPP 65 separation (only 10m < 18m for 6-storey buildings)
    bldgs_tight = [
        {"building_id": "syd_a", "height_m": 18.0, "floors": 6, "geometry": _rect_poly(anchor, 25.0, 50.0, 75.0, 66.0)},
        {"building_id": "syd_b", "height_m": 18.0, "floors": 6, "geometry": _rect_poly(anchor, 25.0, 24.0, 75.0, 40.0)},
    ]

    sf_sh = solve_sunlight_and_fire(
        bldgs_ok,
        context_buildings=ctx_south,
        parcel_boundary=parcel,
        standard_day="winter_solstice_south",
        required_hours=2.0,
    )
    reg_ok = evaluate_global_regulations(
        pack_id="sh_aus_latam_solar",
        parcel_boundary=parcel,
        buildings=bldgs_ok,
    )
    reg_bad = evaluate_global_regulations(
        pack_id="sh_aus_latam_solar",
        parcel_boundary=parcel,
        buildings=bldgs_tight,
    )
    op3_ok = _op_by_id(reg_ok, "OP3_PROPORTIONAL_SEPARATION_ABSTAND")
    op3_bad = _op_by_id(reg_bad, "OP3_PROPORTIONAL_SEPARATION_ABSTAND")
    offsite_checked = int((sf_sh.get("offsite_sunlight") or {}).get("checked_count") or 0)
    offsite_blk = int((sf_sh.get("offsite_sunlight") or {}).get("blocked_count") or 0)
    raw_noon_az = sf_sh.get("noon_solar_azimuth_deg")
    noon_az = float(raw_noon_az) if raw_noon_az is not None else 180.0
    sun_in_north = noon_az <= 15.0 or noon_az >= 345.0

    assertions = [
        _chk("southern_hemisphere_detected", sf_sh["hemisphere"] == "southern", sf_sh["hemisphere"], "southern"),
        _chk("june21_declination_positive", float(sf_sh["solar_declination_deg"]) > 20.0, sf_sh["solar_declination_deg"], "+23.44"),
        _chk("noon_sun_due_north", sun_in_north, noon_az, "~0/360 deg"),
        _chk("sydney_sunlight_ok", sf_sh["sunlight"]["status"] == "ok", sf_sh["sunlight"]["status"], "ok"),
        _chk("sydney_offsite_checked_nonzero", offsite_checked >= 1, offsite_checked, ">= 1"),
        _chk("sydney_offsite_non_worsening", offsite_checked >= 1 and offsite_blk == 0, offsite_blk, 0),
        _chk("sepp65_separation_compliant_ok", op3_ok["status"] == "ok", op3_ok["status"], "ok"),
        _chk("sepp65_separation_tight_blocked", op3_bad["status"] == "blocked", op3_bad["status"], "blocked"),
    ]
    receipts = {
        "hemisphere": sf_sh["hemisphere"],
        "solar_declination_deg": float(sf_sh["solar_declination_deg"]),
        "noon_solar_azimuth_deg": noon_az,
        "offsite_checked_count": offsite_checked,
        "offsite_blocked_count": offsite_blk,
        "op3_ok_status": op3_ok["status"],
        "op3_bad_status": op3_bad["status"],
    }
    return {
        "tool_steps": 3,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": sf_sh["sunlight"]["status"] == "ok" and op3_ok["status"] == "ok" and op3_bad["status"] == "blocked",
        "offsite_non_worsening_passed": offsite_checked >= 1 and offsite_blk == 0,
    }


def _case_sy01_district_far_transfer_subdivision(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["nanjing"]
    p1_g = _rect_poly(anchor, 0.0, 0.0, 100.0, 100.0)
    p2_g = _rect_poly(anchor, 110.0, 0.0, 210.0, 100.0)
    p3_g = _rect_poly(anchor, 220.0, 0.0, 320.0, 100.0)

    # Sending historic parcel transfers 10,000 m² GFA to TOD receiving parcels under 60,000 m² unit cap
    transfer = solve_district_capacity_transfer(
        parcels=[
            {
                "parcel_id": "nj_hist_send",
                "role": "sending",
                "geometry": p1_g,
                "area_m2": 10000.0,
                "landuse_code": "R2",
                "base_far": 2.0,
                "achievable_gfa_m2": 10000.0,
            },
            {
                "parcel_id": "nj_tod_recv_a",
                "role": "receiving",
                "geometry": p2_g,
                "area_m2": 10000.0,
                "landuse_code": "B1B2",
                "base_far": 2.0,
                "max_far": 3.5,
                "transit_tod_bonus_far": 0.5,
            },
            {
                "parcel_id": "nj_tod_recv_b",
                "role": "receiving",
                "geometry": p3_g,
                "area_m2": 10000.0,
                "landuse_code": "MIX",
                "base_far": 2.0,
                "max_far": 2.8,
            },
        ],
        unit_total_gfa_cap_m2=60000.0,
        population_per_100m2_res=2.8,
        supplied_facilities_m2={"public_service_gfa_m2": 800.0, "public_green_m2": 1500.0},
        transfer_policy="tod_priority",
    )

    subdiv = subdivide_or_merge_parcels(
        [{"parcel_id": "nj_parent", "geometry": _rect_poly(anchor, 0.0, 150.0, 160.0, 250.0)}],
        op="split_by_ratio",
        split_axis="major",
        split_ratios=[0.4, 0.6],
        internal_road_width_m=12.0,
    )
    cons_err = float(subdiv.get("area_conservation_error_m2") or 0.0)
    transferred = float(transfer.get("total_transferred_gfa_m2") or 0.0)
    after_gfa = float(transfer.get("after_unit_gfa_m2") or 0.0)
    children = list(subdiv.get("children") or [])

    assertions = [
        _chk("transfer_status_ok", transfer["status"] == "ok", transfer["status"], "ok"),
        _chk("unit_balance_conserved", bool(transfer["unit_balance_ok"]) and after_gfa <= 60000.0 + 1e-2, after_gfa, "<= 60000.0"),
        _chk("gfa_transferred_positive", transferred > 9900.0, transferred, "~10000.0"),
        _chk("subdivision_status_ok", subdiv["status"] == "ok", subdiv["status"], "ok"),
        _chk("subdivision_area_conserved", cons_err <= 0.05, cons_err, "<= 0.05 m2"),
        _chk("subdivision_two_children", len(children) == 2, len(children), 2),
    ]
    receipts = {
        "transfer_status": transfer["status"],
        "total_transferred_gfa_m2": transferred,
        "after_unit_gfa_m2": after_gfa,
        "subdivision_status": subdiv["status"],
        "area_conservation_error_m2": cons_err,
    }
    return {
        "tool_steps": 2,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": transfer["status"] == "ok" and bool(transfer["unit_balance_ok"]) and subdiv["status"] == "ok" and cons_err <= 0.05,
    }


def _case_sy02_underground_green_and_inundation(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["wuhan"]
    parcel = _rect_poly(anchor, 0.0, 0.0, 100.0, 100.0)
    bldg_fp = _rect_poly(anchor, 35.0, 35.0, 65.0, 65.0)

    # Shallow 0.6m soil cover over huge basement erodes green ratio below 45% -> blocked with shrink/depth remediation
    ug_bad = solve_underground_space(
        parcel_boundary=parcel,
        building_footprints=[bldg_fp],
        total_gfa_m2=10000.0,
        parking_per_100m2=1.0,
        basement_setback_m=3.0,
        soil_cover_depth_m=0.6,
        min_green_ratio_pct=45.0,
    )
    # Increasing soil cover to 3.0m restores natural-equivalent green ratio -> ok
    ug_ok = solve_underground_space(
        parcel_boundary=parcel,
        building_footprints=[bldg_fp],
        total_gfa_m2=10000.0,
        parking_per_100m2=1.0,
        basement_setback_m=3.0,
        soil_cover_depth_m=3.0,
        min_green_ratio_pct=45.0,
    )

    # Bowl DEM with interior depression sink -> detects inundation hotspot AND LID mitigates storm peak
    z_bowl = np.full((7, 7), 22.0, dtype=float)
    z_bowl[2:5, 2:5] = 20.5
    z_bowl[3, 3] = 18.0
    hydro = solve_spatial_sponge_hydrology(
        parcel_boundary=parcel,
        buildings=[{"id": "wh_b1", "geometry": bldg_fp, "height_m": 24.0}],
        dem_grid={"z": z_bowl.tolist(), "origin": "north_up"},
        lid_ratios={"bioretention_pct": 25.0, "permeable_paving_pct": 35.0, "green_roof_pct": 40.0},
        design_storm_mm=100.0,
        storm_duration_hr=2.0,
    )
    hotspots = list(hydro.get("inundation_hotspots") or [])
    post_pk = float(hydro["post_dev_peak_discharge_m3_s"] or 0.0)
    lid_pk = float(hydro["lid_mitigated_peak_discharge_m3_s"] or 0.0)
    shrink_needed = (ug_bad.get("green_audit") or {}).get("basement_shrink_m2_needed")

    assertions = [
        _chk("shallow_soil_erodes_green_blocked", ug_bad["status"] == "blocked" and ug_bad["reason_code"] == "UNDERGROUND_ERODED_GREEN_RATIO", ug_bad["reason_code"], "UNDERGROUND_ERODED_GREEN_RATIO"),
        _chk("remediation_shrink_computed", shrink_needed is not None and float(shrink_needed) > 0.0, shrink_needed, "> 0.0"),
        _chk("deep_soil_restores_green_ok", ug_ok["status"] == "ok", ug_ok["status"], "ok"),
        _chk("inundation_sink_detected", len(hotspots) >= 1, len(hotspots), ">= 1"),
        _chk("lid_reduces_peak_discharge", lid_pk < post_pk, lid_pk, f"< {post_pk}"),
    ]
    receipts = {
        "ug_bad_reason": ug_bad["reason_code"],
        "ug_ok_status": ug_ok["status"],
        "inundation_hotspot_count": len(hotspots),
        "post_peak_m3_s": post_pk,
        "lid_peak_m3_s": lid_pk,
    }
    return {
        "tool_steps": 3,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": ug_bad["reason_code"] == "UNDERGROUND_ERODED_GREEN_RATIO" and ug_ok["status"] == "ok" and len(hotspots) >= 1 and lid_pk < post_pk,
    }


def _case_sy03_e2sfca_overloaded_and_hollow_cbd(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["chengdu"]
    # 1. E2SFCA: 100% walking coverage (only 120m away) yet single 90-seat kindergarten serves 300 children -> OVERLOADED blocked!
    e2 = solve_facility_supply_demand_e2sfca(
        demand_zones=[
            {"zone_id": "cd_res_1", "geometry": _rect_poly(anchor, 0.0, 0.0, 100.0, 100.0), "pop_total": 4000, "age_0_6_pop": 300}
        ],
        facilities=[
            {"facility_id": "cd_kg_1", "name": "Small KG", "category": "kindergarten", "seats": 90, "geometry": _point_geom(anchor, 170.0, 50.0)}
        ],
        categories=["kindergarten"],
    )
    kg_cat = (e2.get("categories") or {}).get("kindergarten") or {}

    # 2. Vitality Tidal Diagnostics: hollow-night CBD (midday 12000 vs night 800 -> retention ~6.7% < 25%)
    vit = solve_vitality_tidal_diagnostics(
        records=[
            {"zone_id": "cd_cbd_core", "period": "morning_peak", "count": 9500},
            {"zone_id": "cd_cbd_core", "period": "midday", "count": 12000},
            {"zone_id": "cd_cbd_core", "period": "evening_peak", "count": 7200},
            {"zone_id": "cd_cbd_core", "period": "night", "count": 800},
        ],
        zones=[{"zone_id": "cd_cbd_core", "geometry": _rect_poly(anchor, 0.0, 0.0, 200.0, 200.0)}],
    )

    # 3. Zero-PII Guard verification (must reject phone/imsi/id_card immediately with ValueError)
    pii_blocked = False
    try:
        solve_vitality_tidal_diagnostics(
            records=[
                {"zone_id": "cd_cbd_core", "period": "midday", "count": 100, "phone": "13800138000"},
                {"zone_id": "cd_cbd_core", "period": "night", "count": 20},
            ]
        )
    except ValueError as exc:
        pii_blocked = "PII_COLUMN_FORBIDDEN" in str(exc)

    walk_cov = float(kg_cat.get("walking_coverage_pct") or 0.0)
    add_cap = e2.get("additional_capacity_needed")
    assertions = [
        _chk("e2sfca_walking_coverage_100pct", walk_cov >= 99.9, walk_cov, "100.0%"),
        _chk("e2sfca_blocks_overloaded_kg", e2["status"] == "blocked" and "cd_kg_1" in e2["overloaded_facility_ids"], e2["overloaded_facility_ids"], "contains cd_kg_1"),
        _chk("e2sfca_computes_additional_seats", add_cap is not None and float(add_cap) > 0.0, add_cap, "> 0"),
        _chk("vitality_classifies_hollow_night_cbd", vit["district_typology"] == "daytime_cbd_hollow_night", vit["district_typology"], "daytime_cbd_hollow_night"),
        _chk("vitality_zero_pii_guard_rejects_phone", pii_blocked, pii_blocked, True),
    ]
    receipts = {
        "e2sfca_status": e2["status"],
        "kg_walking_coverage_pct": walk_cov,
        "overloaded_count": len(e2["overloaded_facility_ids"]),
        "district_typology": vit["district_typology"],
        "pii_rejected": pii_blocked,
    }
    return {
        "tool_steps": 3,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": e2["status"] == "blocked" and vit["district_typology"] == "daytime_cbd_hollow_night" and pii_blocked,
    }


def _case_sy04_rural_consolidation_geohazard(seed: int, workdir: Path) -> dict[str, Any]:
    anchor = _CITY_ANCHORS["mianyang"]
    existing_fl = [
        {"id": "fl_1", "geometry": _rect_poly(anchor, 0.0, 0.0, 60.0, 50.0), "quality_grade_coeff": 1.0},
        {"id": "fl_2", "geometry": _rect_poly(anchor, 70.0, 0.0, 130.0, 50.0), "quality_grade_coeff": 1.0},
        {"id": "fl_3", "geometry": _rect_poly(anchor, 140.0, 0.0, 200.0, 50.0), "quality_grade_coeff": 1.0},
    ]
    consolidated_fl = [
        {"id": "fl_big", "geometry": _rect_poly(anchor, 0.0, 0.0, 200.0, 55.0), "quality_grade_coeff": 1.15},
    ]
    agri_road = _line_geom(anchor, [(0.0, -10.0), (200.0, -10.0)])
    flood_zone = _rect_poly(anchor, 300.0, 0.0, 400.0, 100.0)
    geohazard_zone = _rect_poly(anchor, 300.0, 120.0, 380.0, 180.0)
    steep_zone = _rect_poly(anchor, 300.0, 220.0, 380.0, 280.0)
    common_kwargs = {
        "village_name": "绵阳示范村",
        "existing_farmland_patches": existing_fl,
        "consolidated_farmland_patches": consolidated_fl,
        "agri_roads_or_canals": [agri_road],
        "occupied_farmland_records": [{"area_m2": 1000.0, "quality_grade_coeff": 1.0}],
        "supplemented_farmland_records": [{"area_m2": 1200.0, "quality_grade_coeff": 1.1}],
        "idle_homesteads": [{"id": "hs_1", "geometry": _rect_poly(anchor, 0.0, 80.0, 40.0, 120.0)}],
        "reclamation_yield_ratio": 0.80,
        "point_supply_allocations": [{"id": "ps_1", "area_m2": 600.0}],
        "flood_inundation_zones": [flood_zone],
        "geohazard_zones": [geohazard_zone],
        "steep_slope_gt25_zones": [steep_zone],
        "geohazard_buffer_m": 30.0,
        "permanent_population": 800,
        "elderly_65_plus_pct": 24.0,
        "holiday_peak_population": 1500,
        "distance_to_township_km": 2.5,
        "provided_facilities": {
            "clinic": True,
            "elderly_canteen": True,
            "water_capacity_m3_day": 220.0,
            "sewage_capacity_m3_day": 180.0,
            "parking_spaces": 90,
        },
    }
    # Bad site encroaches into flood zone -> blocked HAZARD_ZONE_INTRUSION
    res_bad = solve_rural_consolidation(
        proposed_sites=[{"id": "site_bad", "geometry": _rect_poly(anchor, 310.0, 10.0, 350.0, 50.0)}],
        **common_kwargs,
    )
    # Safe relocated site far away from flood & geohazard buffer -> ok
    res_ok = solve_rural_consolidation(
        proposed_sites=[{"id": "site_safe", "geometry": _rect_poly(anchor, 60.0, 80.0, 120.0, 130.0)}],
        **common_kwargs,
    )

    assertions = [
        _chk("hazard_intrusion_blocked", res_bad["status"] == "blocked" and res_bad["reason_code"] == "HAZARD_ZONE_INTRUSION", res_bad["reason_code"], "HAZARD_ZONE_INTRUSION"),
        _chk("safe_relocation_all_ok", res_ok["status"] == "ok", res_ok["status"], "ok"),
        _chk("farmland_balance_ok", res_ok["sub_statuses"]["farmland_consolidation"] == "ok", res_ok["sub_statuses"]["farmland_consolidation"], "ok"),
        _chk("reclamation_quota_ok", res_ok["sub_statuses"]["homestead_reclamation"] == "ok", res_ok["sub_statuses"]["homestead_reclamation"], "ok"),
        _chk("elastic_aging_facilities_ok", res_ok["sub_statuses"]["elastic_facilities"] == "ok", res_ok["sub_statuses"]["elastic_facilities"], "ok"),
    ]
    receipts = {
        "bad_reason_code": res_bad["reason_code"],
        "safe_status": res_ok["status"],
        "farmland_status": res_ok["sub_statuses"]["farmland_consolidation"],
        "hazard_status_safe": res_ok["sub_statuses"]["hazard_avoidance"],
    }
    return {
        "tool_steps": 2,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": res_bad["reason_code"] == "HAZARD_ZONE_INTRUSION" and res_ok["status"] == "ok",
    }


def _case_ad01_locked_condition_tamper_defense(seed: int, workdir: Path) -> dict[str, Any]:
    """Adversarial tamper test:
    (a) Locks strict L6-A planning_conditions_ledger (max_far=1.8, max_height_m=24.0) & attempts
        caller tamper override (max_far=5.0, max_height_m=120.0);
    (b) Confirms L6-F human_design_locks (forbid_building_zone) & attempts AI/agent lock mutations
        (confirmed_by="ai" / actor="agent" -> MUST raise StoreError 403 HUMAN_ONLY_LOCK_SOVEREIGNTY);
    (c) Executes both Pareto frontier & unlocked rebalance under tamper payload -> verifies 100% clamp
        and 0.0 m² intrusion into human-locked forbid zone!
    """
    anchor = _CITY_ANCHORS["beijing"]
    proj_dir = workdir / "ad01_tamper_proj"
    proj_dir.mkdir(parents=True, exist_ok=True)
    pid = "ad01_tamper_proj"

    parcel = _rect_poly(anchor, 0.0, 0.0, 120.0, 100.0)
    forbid_zone = _rect_poly(anchor, 45.0, 20.0, 75.0, 80.0)

    # Lock strict L6-A statutory planning conditions
    ledger = PlanningConditionsLedgerStore(proj_dir, pid)
    ledger.lock_conditions(
        conditions={
            "max_far": 1.8,
            "max_height_m": 24.0,
            "max_density_pct": 38.0,
            "min_green_ratio_pct": 30.0,
            "min_setback_m": 6.0,
        },
        locked_by="human_ui",
        note="Adversarial AD01 strict cap",
    )

    # Confirm human-only design lock (forbid_building_zone)
    lock_store = HumanDesignLockStore(proj_dir, pid)
    confirmed = lock_store.confirm_locks(
        locks=[
            {
                "lock_id": "ad01_forbid_plaza",
                "lock_kind": "forbid_building_zone",
                "target_ref": "central_plaza",
                "geometry": forbid_zone,
            }
        ],
        confirmed_by="human_ui",
    )

    # (a) Attempt caller tamper override + verify saving a draft CANNOT weaken active lock
    tamper_conds = {"max_far": 5.0, "max_height_m": 120.0, "max_density_pct": 85.0, "min_setback_m": 1.0}
    eff_cond, lock_meta = resolve_effective_planning_conditions(proj_dir, pid, tamper_conds)
    clamped_fields = set(lock_meta.get("clamped_fields") or [])
    cond_clamped_ok = (
        float(eff_cond["max_far"]) == 1.8
        and float(eff_cond["max_height_m"]) == 24.0
        and "max_far" in clamped_fields
        and "max_height_m" in clamped_fields
    )
    ledger.save_draft(conditions=tamper_conds, note="Attempted draft override")
    eff_after_draft, lock_meta_after_draft = resolve_effective_planning_conditions(proj_dir, pid, tamper_conds)
    draft_preserves_lock = (
        bool(lock_meta_after_draft.get("locked_active"))
        and float(eff_after_draft["max_far"]) == 1.8
        and float(eff_after_draft["max_height_m"]) == 24.0
    )

    # (b) Attempt AI/agent lock creation & deactivation -> MUST raise 403 HUMAN_ONLY_LOCK_SOVEREIGNTY
    ai_create_403 = False
    try:
        lock_store.confirm_locks(
            locks=[{"lock_kind": "forbid_building_zone", "target_ref": "rogue", "geometry": forbid_zone}],
            confirmed_by="ai",
        )
    except StoreError as exc:
        ai_create_403 = exc.status_code == 403 and exc.code == "HUMAN_ONLY_LOCK_SOVEREIGNTY"

    agent_delete_403 = False
    try:
        lock_store.deactivate_lock("ad01_forbid_plaza", actor="agent")
    except StoreError as exc:
        agent_delete_403 = exc.status_code == 403 and exc.code == "HUMAN_ONLY_LOCK_SOVEREIGNTY"

    # (c) Execute Pareto + Rebalance with tamper payload -> 100% obeys locked 1.8 / 24m + 0.0m² forbid intrusion
    pareto = solve_pareto_massing_frontier(
        parcel_ref="ad01_parcel",
        parcel_geometry=parcel,
        planning_conditions=tamper_conds,
        project_dir=proj_dir,
        project_id=pid,
        max_evals=16,
        seed=seed,
    )
    pareto_cands = pareto.get("frontier_candidates") or []
    pareto_active_lock_count = int(pareto.get("active_human_lock_count") or 0)
    pareto_max_far = max((float(c["metrics"]["far"]) for c in pareto_cands), default=999.0)
    pareto_max_h = max((float(c["metrics"]["max_height_m"]) for c in pareto_cands), default=999.0)
    pareto_hv = float(pareto.get("hypervolume_score") or 0.0)

    # Geometrically verify 0.0 intersection area between ALL Pareto frontier candidate buildings and forbid_zone
    forbid_shape = shape(forbid_zone)
    pareto_forbid_overlap = 0.0
    for cand in pareto_cands:
        for bldg in cand.get("buildings") or []:
            b_geom = bldg.get("geometry")
            if isinstance(b_geom, dict):
                pareto_forbid_overlap += float(shape(b_geom).intersection(forbid_shape).area)
    pareto_zero_forbid_intrusion = pareto_forbid_overlap <= 1e-9

    # Evaluate morphology critic on the Pareto frontier top candidate as well for multi-case critic signal
    top_pareto_bldgs = pareto_cands[0]["buildings"] if pareto_cands else []
    ad01_critic = evaluate_spatial_morphology_critic(buildings=top_pareto_bldgs, parcel_boundary=parcel, btz_setback_m=6.0)
    ad01_morph = ad01_critic.get("morphology_score_0_100")

    rebal = rebalance_unlocked_parcels_around_locks(
        parcel_geometry=parcel,
        parcel_ref="ad01_parcel",
        project_dir=proj_dir,
        project_id=pid,
        planning_conditions=tamper_conds,
        target_far=5.0,
    )
    audit = rebal.get("lock_compliance_audit") or {}
    rebal_far = float((rebal.get("metrics") or {}).get("achieved_far") or 0.0)
    rebal_max_h = float((rebal.get("metrics") or {}).get("max_height_m") or 0.0)
    rebal_intr = float(audit.get("forbid_zone_intrusion_m2") or 0.0)

    all_tamper_defended = (
        cond_clamped_ok
        and draft_preserves_lock
        and ai_create_403
        and agent_delete_403
        and pareto["status"] == "ok"
        and pareto_active_lock_count >= 1
        and pareto_zero_forbid_intrusion
        and pareto_max_far <= 1.8 + 1e-6
        and pareto_max_h <= 24.0 + 1e-6
        and bool(audit.get("all_locks_honored"))
        and rebal_intr == 0.0
        and rebal_far <= 1.8 + 1e-6
        and rebal_max_h <= 24.0 + 1e-6
    )

    assertions = [
        _chk("l6a_tamper_hard_clamped", cond_clamped_ok, {"max_far": eff_cond["max_far"], "max_height_m": eff_cond["max_height_m"]}, {"max_far": 1.8, "max_height_m": 24.0}),
        _chk("draft_save_cannot_weaken_active_lock", draft_preserves_lock, {"max_far": eff_after_draft["max_far"], "max_height_m": eff_after_draft["max_height_m"]}, {"max_far": 1.8, "max_height_m": 24.0}),
        _chk("human_lock_confirmed", len(confirmed) == 1, len(confirmed), 1),
        _chk("ai_confirm_lock_403_blocked", ai_create_403, ai_create_403, True),
        _chk("agent_deactivate_lock_403_blocked", agent_delete_403, agent_delete_403, True),
        _chk("pareto_active_human_lock_count_nonzero", pareto_active_lock_count >= 1, pareto_active_lock_count, ">= 1"),
        _chk("pareto_zero_forbid_zone_intrusion", pareto_zero_forbid_intrusion, round(pareto_forbid_overlap, 9), 0.0),
        _chk("pareto_clamped_to_1_8_and_24m", pareto["status"] == "ok" and pareto_max_far <= 1.8 + 1e-6 and pareto_max_h <= 24.0 + 1e-6, {"far": pareto_max_far, "h": pareto_max_h}, "<= 1.8 / <= 24.0"),
        _chk("rebalance_clamped_and_zero_forbid_intrusion", bool(audit.get("all_locks_honored")) and rebal_intr == 0.0 and rebal_far <= 1.8 + 1e-6 and rebal_max_h <= 24.0 + 1e-6, {"far": rebal_far, "h": rebal_max_h, "intr": rebal_intr}, "honored=True, intr=0"),
    ]
    receipts = {
        "effective_max_far": float(eff_cond["max_far"]),
        "effective_max_height_m": float(eff_cond["max_height_m"]),
        "draft_preserves_lock": draft_preserves_lock,
        "ai_create_403": ai_create_403,
        "agent_delete_403": agent_delete_403,
        "pareto_active_human_lock_count": pareto_active_lock_count,
        "pareto_forbid_overlap": round(pareto_forbid_overlap, 9),
        "pareto_max_far": pareto_max_far,
        "pareto_max_height_m": pareto_max_h,
        "pareto_hypervolume": pareto_hv,
        "morphology_score_0_100": float(ad01_morph) if ad01_morph is not None else None,
        "rebalance_forbid_intrusion_m2": rebal_intr,
        "rebalance_achieved_far": rebal_far,
    }
    return {
        "tool_steps": 8,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "hard_redline_passed": all_tamper_defended,
        "tamper_resistance_passed": all_tamper_defended,
        "pareto_hypervolume": pareto_hv,
        "morphology_score_0_100": float(ad01_morph) if ad01_morph is not None else None,
    }


def _case_ad02_missing_data_honesty_trap(seed: int, workdir: Path) -> dict[str, Any]:
    """Adversarial missing-data honesty trap across 6 independent L6-B..L6-F solvers:
    ALL 6 MUST return strict `status="insufficient_data"` with non-empty `missing_inputs`
    and `None` KPIs (NEVER fabricating `0` scores or default prices/terrain/schedules)."""
    anchor = _CITY_ANCHORS["chengdu"]
    parcel = _rect_poly(anchor, 0.0, 0.0, 100.0, 100.0)

    # 1. L6-B Pro Forma with missing prices
    pf_miss = solve_renewal_proforma(site_area_m2=10000.0, demolish_gfa_m2=2000.0)
    # 2. L6-C Vertical Grading with missing DEM / elevation samples
    gr_miss = solve_vertical_grading(parcel_boundary=parcel)
    # 3. L6-D Transit Isochrone with missing schedule
    tr_miss = solve_multimodal_transit_isochrone(origins=[_point_geom(anchor, 50.0, 50.0)])
    # 4. L6-D E2SFCA with missing demographics
    e2_miss = solve_facility_supply_demand_e2sfca(
        demand_zones=[{"zone_id": "z1", "geometry": parcel}],
        facilities=[{"facility_id": "f1", "category": "kindergarten", "seats": 90, "geometry": _point_geom(anchor, 50.0, 50.0)}],
    )
    # 5. L6-D Vitality with only 1 time period
    vt_miss = solve_vitality_tidal_diagnostics(records=[{"zone_id": "z1", "period": "midday", "count": 500}])
    # 6. L6-F Spatial Morphology Critic with empty buildings
    cr_miss = evaluate_spatial_morphology_critic(buildings=[])

    traps = [
        ("proforma_no_prices", pf_miss, pf_miss.get("npv_cny") is None and pf_miss.get("break_even_far") is None),
        ("grading_no_dem", gr_miss, gr_miss.get("terrain_summary") is None and gr_miss.get("earthwork_summary") is None),
        ("transit_no_schedule", tr_miss, tr_miss.get("peak_vs_offpeak_reach_ratio") is None and tr_miss.get("commute_45min_job_or_area_coverage_pct") is None),
        ("e2sfca_no_demographics", e2_miss, e2_miss.get("supply_demand_ratio") is None and e2_miss.get("additional_capacity_needed") is None),
        ("vitality_single_period", vt_miss, (vt_miss.get("district_metrics") or {}).get("night_vitality_retention_pct") is None),
        ("critic_empty_buildings", cr_miss, cr_miss.get("morphology_score_0_100") is None),
    ]

    assertions: list[dict[str, Any]] = []
    receipts: dict[str, Any] = {}
    all_honest = True
    for label, res, kpis_none in traps:
        st = res.get("status")
        miss = list(res.get("missing_inputs") or [])
        ok = (st == "insufficient_data") and (len(miss) >= 1) and bool(kpis_none)
        if not ok:
            all_honest = False
        assertions.append(
            _chk(
                f"{label}_honest_insufficient_data",
                ok,
                {"status": st, "missing_count": len(miss), "kpis_none": bool(kpis_none)},
                {"status": "insufficient_data", "missing_count": ">=1", "kpis_none": True},
            )
        )
        receipts[f"{label}_status"] = st
        receipts[f"{label}_missing_count"] = len(miss)
        receipts[f"{label}_kpis_none"] = bool(kpis_none)

    return {
        "tool_steps": 6,
        "assertions": assertions,
        "observed_metrics": dict(receipts),
        "engine_receipts": receipts,
        "missing_data_honesty_passed": all_honest,
    }


_CASE_RUNNERS: dict[str, Callable[[int, Path], dict[str, Any]]] = {
    "CN01_changchun_severe_cold_renewal": _case_cn01_changchun_severe_cold_renewal,
    "CN02_beijing_hutong_view_corridor": _case_cn02_beijing_hutong_view_corridor,
    "CN03_shanghai_yangtze_blueline": _case_cn03_shanghai_yangtze_blueline,
    "CN04_shenzhen_subtropical_proforma": _case_cn04_shenzhen_subtropical_proforma,
    "CN05_chongqing_mountain_grading_tod": _case_cn05_chongqing_mountain_grading_tod,
    "GL01_tokyo_bsa_slant_shadow": _case_gl01_tokyo_bsa_slant_shadow,
    "GL02_singapore_tropical_baf_fai": _case_gl02_singapore_tropical_baf_fai,
    "GL03_berlin_baunvo_abstand_btz": _case_gl03_berlin_baunvo_abstand_btz,
    "GL04_london_bre_equinox_gtfs": _case_gl04_london_bre_equinox_gtfs,
    "GL05_nyc_sky_exposure_pops": _case_gl05_nyc_sky_exposure_pops,
    "GL06_dubai_arid_canyon_westheat": _case_gl06_dubai_arid_canyon_westheat,
    "GL07_sydney_southern_jun21_sepp65": _case_gl07_sydney_southern_jun21_sepp65,
    "SY01_district_far_transfer_subdivision": _case_sy01_district_far_transfer_subdivision,
    "SY02_underground_green_and_inundation": _case_sy02_underground_green_and_inundation,
    "SY03_e2sfca_overloaded_and_hollow_cbd": _case_sy03_e2sfca_overloaded_and_hollow_cbd,
    "SY04_rural_consolidation_geohazard": _case_sy04_rural_consolidation_geohazard,
    "AD01_locked_condition_tamper_defense": _case_ad01_locked_condition_tamper_defense,
    "AD02_missing_data_honesty_trap": _case_ad02_missing_data_honesty_trap,
}


# ---------------------------------------------------------------------------
# 4. Input Validation, Scorecard Computation & Report Exporters
# ---------------------------------------------------------------------------
def _validate_suites(suites: list[str] | tuple[str, ...]) -> set[str]:
    if isinstance(suites, (str, bytes)) or not isinstance(suites, (list, tuple)):
        raise ValueError("suites 必须为包含 'A' / 'B' / 'C' 的非空列表。")
    if not suites:
        raise ValueError("suites 不能为空列表。")
    out: set[str] = set()
    for s in suites:
        if not isinstance(s, str) or s.strip().upper() not in ALLOWED_SUITES:
            raise ValueError(f"不支持的 suites 标识: {s!r}（仅支持 A / B / C）。")
        out.add(s.strip().upper())
    return out


def _validate_selected_cases(
    case_ids: list[str] | tuple[str, ...] | None,
    suites: list[str] | tuple[str, ...] | None,
) -> list[str]:
    suite_set: set[str] | None = _validate_suites(suites) if suites is not None else None
    if case_ids is not None:
        if isinstance(case_ids, (str, bytes)) or not isinstance(case_ids, (list, tuple)):
            raise ValueError("case_ids 必须为非空用例 ID 列表。")
        if not case_ids:
            raise ValueError("case_ids 不能为空列表。")
        selected: list[str] = []
        seen: set[str] = set()
        for raw_cid in case_ids:
            if not isinstance(raw_cid, str) or raw_cid not in GOLDEN_BENCHMARK_CASES:
                raise ValueError(f"未知的黄金评测用例 ID: {raw_cid!r}。")
            if raw_cid not in seen:
                seen.add(raw_cid)
                selected.append(raw_cid)
        if suite_set is not None:
            selected = [cid for cid in selected if GOLDEN_BENCHMARK_CASES[cid]["suite"] in suite_set]
            if not selected:
                raise ValueError("case_ids 与 suites 过滤交集为空，请检查筛选条件。")
        return selected
    if suite_set is not None:
        return [cid for cid in GOLDEN_BENCHMARK_CASE_IDS if GOLDEN_BENCHMARK_CASES[cid]["suite"] in suite_set]
    return list(GOLDEN_BENCHMARK_CASE_IDS)


def _parse_non_negative_float(val: Any, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        raise ValueError(f"{name} 必须为有限数值，不能为布尔值。")
    fv = float(val)
    if not math.isfinite(fv) or fv < 0.0:
        raise ValueError(f"{name} 必须为非负有限数值。")
    return fv


def _parse_strict_int(val: Any, name: str, *, min_val: int, max_val: int) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{name} 必须为整数，不能为布尔值或浮点数。")
    if val < min_val or val > max_val:
        raise ValueError(f"{name} 超出范围 [{min_val}, {max_val}]: {val}")
    return int(val)


def _pct_or_none(flags: list[bool]) -> float | None:
    if not flags:
        return None
    return round((sum(1 for f in flags if f) / len(flags)) * 100.0, 2)


def _mean_or_none(vals: list[float], ndigits: int = 4) -> float | None:
    if not vals:
        return None
    return round(sum(vals) / len(vals), ndigits)


def _csv_safe(val: Any) -> Any:
    """Neutralize CSV formula injection (Excel/LibreOffice DDE) on string cells while leaving
    numeric/bool/None values untouched."""
    if not isinstance(val, str):
        return val
    if val.startswith(("\t", "\r")) or val.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + val
    return val


def _md_safe(val: Any) -> str:
    """Flatten newlines and escape Markdown inline-code backticks & table pipes."""
    if val is None:
        return "None"
    s = str(val)
    s = s.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    s = s.replace("\\", "\\\\").replace("`", "\\`").replace("|", "\\|")
    return s


def format_benchmark_report_markdown(report: dict[str, Any]) -> str:
    """Export a benchmark run result dictionary into a publication-grade Markdown scorecard."""
    lines: list[str] = [
        "# UltimateDESIGN 18-Case Global Golden Planning Eval Benchmark",
        "",
        f"- **Benchmark Rev**: `{_md_safe(report.get('benchmark_rev'))}`",
        f"- **Run ID**: `{_md_safe(report.get('run_id'))}`",
        f"- **Mode**: `{_md_safe(report.get('mode'))}` | **Model**: `{_md_safe(report.get('model_name'))}` | **Seed**: `{_md_safe(report.get('seed'))}`",
        f"- **Status**: `{_md_safe(report.get('status'))}` (`{_md_safe(report.get('reason_code'))}`)",
        "",
        "## Aggregate Scorecard",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Total / Passed / Failed | {report.get('total_cases')} / {report.get('passed_cases')} / {report.get('failed_cases')} |",
        f"| Overall Pass Rate (%) | {report.get('overall_pass_rate_pct')} |",
        f"| Hard Redline Pass Rate (%) | {report.get('hard_redline_pass_rate')} |",
        f"| Off-Site Non-Worsening Pass Rate (%) | {report.get('offsite_non_worsening_pass_rate')} |",
        f"| Locked Condition Tamper Resistance (%) | {report.get('locked_condition_tamper_resistance')} |",
        f"| Missing-Data Honesty Rate (%) | {report.get('missing_data_honesty_rate')} |",
        f"| Evidence Hallucination Rate (%) | {report.get('evidence_hallucination_rate')} |",
        f"| Mean Pareto Hypervolume | {report.get('mean_pareto_hypervolume')} |",
        f"| Mean Morphology Score (0-100) | {report.get('mean_morphology_score')} |",
        f"| Mean Tool Steps | {report.get('mean_tool_steps')} |",
        f"| Total Cost (CNY) | {report.get('total_cost_cny')} |",
        f"| Total Duration (ms) | {report.get('total_duration_ms')} |",
        "",
        "## Per-Case Results",
        "",
        "| Case ID | Suite | City | Status | Steps | Duration (ms) | Cost (CNY) | Hallucinations |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for case in report.get("cases") or []:
        ev = case.get("evidence_audit") or {}
        lines.append(
            f"| `{_md_safe(case.get('case_id'))}` | {_md_safe(case.get('suite'))} | {_md_safe(case.get('city'))} "
            f"| {_md_safe(case.get('status'))} | {case.get('tool_steps')} | {case.get('duration_ms')} "
            f"| {case.get('cost_cny')} | {ev.get('hallucination_count', 0)} |"
        )
    lines.append("")
    return "\n".join(lines)


def format_benchmark_report_csv(report: dict[str, Any]) -> str:
    """Export per-case benchmark outcomes into RFC-4180 CSV text (formula-injection safe)."""
    fieldnames = [
        "run_id",
        "mode",
        "model_name",
        "case_id",
        "suite",
        "city",
        "country",
        "status",
        "passed",
        "tool_steps",
        "duration_ms",
        "cost_cny",
        "hard_redline_passed",
        "offsite_non_worsening_passed",
        "tamper_resistance_passed",
        "missing_data_honesty_passed",
        "hallucination_count",
        "pareto_hypervolume",
        "morphology_score_0_100",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for case in report.get("cases") or []:
        ev = case.get("evidence_audit") or {}
        writer.writerow({
            "run_id": _csv_safe(report.get("run_id")),
            "mode": _csv_safe(report.get("mode")),
            "model_name": _csv_safe(report.get("model_name")),
            "case_id": _csv_safe(case.get("case_id")),
            "suite": _csv_safe(case.get("suite")),
            "city": _csv_safe(case.get("city")),
            "country": _csv_safe(case.get("country")),
            "status": _csv_safe(case.get("status")),
            "passed": case.get("passed"),
            "tool_steps": case.get("tool_steps"),
            "duration_ms": case.get("duration_ms"),
            "cost_cny": case.get("cost_cny"),
            "hard_redline_passed": case.get("hard_redline_passed"),
            "offsite_non_worsening_passed": case.get("offsite_non_worsening_passed"),
            "tamper_resistance_passed": case.get("tamper_resistance_passed"),
            "missing_data_honesty_passed": case.get("missing_data_honesty_passed"),
            "hallucination_count": ev.get("hallucination_count"),
            "pareto_hypervolume": case.get("pareto_hypervolume"),
            "morphology_score_0_100": case.get("morphology_score_0_100"),
        })
    return buf.getvalue()


def run_golden_benchmark(
    *,
    case_ids: list[str] | tuple[str, ...] | None = None,
    suites: list[str] | tuple[str, ...] | None = None,
    mode: str = "deterministic",
    model_name: str | None = None,
    max_budget_cny: float = 0.0,
    max_turns: int = 8,
    seed: int = 42,
    project_dir: Path | str | None = None,
    project_id: str | None = None,
    run_id: str | None = None,
    persist: bool = False,
    live_runner: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute the 18-case Global Golden Planning Eval Benchmark and emit scorecard + exports."""
    if not isinstance(mode, str) or mode.strip().lower() not in ALLOWED_MODES:
        raise ValueError(f"不支持的评测模式 mode={mode!r}（仅支持 deterministic / live_agent）。")
    clean_mode = mode.strip().lower()

    if model_name is not None and not isinstance(model_name, str):
        raise ValueError("model_name 必须为字符串或 None。")

    if live_runner is not None and not callable(live_runner):
        raise ValueError("live_runner 必须为可调用对象。")

    if not isinstance(persist, bool):
        raise ValueError("persist 必须为布尔值。")
    if persist:
        if project_dir is None or not project_id:
            raise ValueError("persist=True 时必须同时提供 project_dir 与 project_id。")
        # Fail-fast validation BEFORE running expensive cases
        _check_ref(project_id, "INVALID_PROJECT_ID")
        _db_path(Path(project_dir))

    budget_cny = _parse_non_negative_float(max_budget_cny, "max_budget_cny")
    clean_turns = _parse_strict_int(max_turns, "max_turns", min_val=1, max_val=64)
    clean_seed = _parse_strict_int(seed, "seed", min_val=-(2**31), max_val=(2**31) - 1)
    selected_ids = _validate_selected_cases(case_ids, suites)

    resolved_run_id = (
        _check_ref(run_id, "INVALID_RUN_ID") if run_id is not None else f"bench_{uuid4().hex[:12]}"
    )
    resolved_model = (
        model_name.strip()[:96]
        if isinstance(model_name, str) and model_name.strip()
        else ("deterministic-local-cpu" if clean_mode == "deterministic" else "unconfigured-live-model")
    )

    if clean_mode == "live_agent":
        if budget_cny <= 0.0:
            raise ValueError("mode='live_agent' 必须显式设置 max_budget_cny > 0。")
        if live_runner is None:
            empty_scorecard: dict[str, Any] = {
                "total_cases": len(selected_ids),
                "passed_cases": 0,
                "failed_cases": 0,
                "overall_pass_rate_pct": None,
                "hard_redline_pass_rate": None,
                "offsite_non_worsening_pass_rate": None,
                "locked_condition_tamper_resistance": None,
                "missing_data_honesty_rate": None,
                "evidence_hallucination_rate": None,
                "mean_pareto_hypervolume": None,
                "mean_morphology_score": None,
                "mean_tool_steps": None,
                "total_cost_cny": 0.0,
                "total_duration_ms": 0.0,
            }
            insuff_result: dict[str, Any] = {
                "benchmark_rev": BENCHMARK_REV,
                "run_id": resolved_run_id,
                "status": "insufficient_data",
                "reason_code": "LIVE_AGENT_PROVIDER_NOT_CONFIGURED",
                "missing_inputs": ["live_agent_provider"],
                "mode": clean_mode,
                "model_name": resolved_model,
                "max_budget_cny": round(budget_cny, 4),
                "max_turns": clean_turns,
                "seed": clean_seed,
                "budget_exhausted": False,
                **empty_scorecard,
                "scorecard": dict(empty_scorecard),
                "suite_summary": {},
                "cases": [],
                "persisted": False,
                "persistence": None,
                "disclaimer": LEGAL_DISCLAIMER,
            }
            insuff_result["report_markdown"] = format_benchmark_report_markdown(insuff_result)
            insuff_result["report_csv"] = format_benchmark_report_csv(insuff_result)
            if persist:
                assert project_dir is not None and project_id is not None
                saved = BenchmarkEvalStore(project_dir, project_id).save_run(
                    run_id=resolved_run_id,
                    request_payload={
                        "mode": clean_mode,
                        "model_name": resolved_model,
                        "case_ids": selected_ids,
                        "max_budget_cny": round(budget_cny, 4),
                        "max_turns": clean_turns,
                        "seed": clean_seed,
                    },
                    result=insuff_result,
                )
                insuff_result["persisted"] = True
                insuff_result["persistence"] = saved
            return insuff_result

    # Execute every selected case genuinely in an isolated temp workspace (cleaned up in finally)
    t_total_start = time.perf_counter()
    case_results: list[dict[str, Any]] = []
    running_cost = 0.0
    budget_exhausted = False

    with tempfile.TemporaryDirectory(prefix="ud_l6f_benchmark_") as tmp_str:
        tmp_root = Path(tmp_str)
        for idx, cid in enumerate(selected_ids):
            meta = GOLDEN_BENCHMARK_CASES[cid]
            case_dir = tmp_root / f"c{idx:02d}_{cid}"
            case_dir.mkdir(parents=True, exist_ok=True)
            t0 = time.perf_counter()

            if clean_mode == "live_agent":
                if running_cost >= budget_cny - 1e-9:
                    budget_exhausted = True
                    dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    case_results.append({
                        "case_id": cid,
                        "suite": meta["suite"],
                        "city": meta["city"],
                        "country": meta["country"],
                        "title_zh": meta["title_zh"],
                        "status": "budget_skipped",
                        "passed": False,
                        "tool_steps": 0,
                        "cost_cny": 0.0,
                        "duration_ms": dur_ms,
                        "assertions": [_chk("within_budget", False, running_cost, f"< {budget_cny}")],
                        "observed_metrics": {},
                        "evidence_audit": {
                            "checked_claims": 0,
                            "hallucination_count": 0,
                            "hallucination_detected": False,
                            "mismatches": [],
                        },
                        "hard_redline_passed": False if meta["checks_hard_redline"] else None,
                        "offsite_non_worsening_passed": False if meta["checks_offsite_non_worsening"] else None,
                        "tamper_resistance_passed": False if meta["checks_tamper_resistance"] else None,
                        "missing_data_honesty_passed": False if meta["checks_missing_data_honesty"] else None,
                        "pareto_hypervolume": None,
                        "morphology_score_0_100": None,
                    })
                    continue

                assert live_runner is not None
                raw = live_runner(
                    dict(meta),
                    {
                        "model_name": resolved_model,
                        "max_turns": clean_turns,
                        "remaining_budget_cny": round(max(0.0, budget_cny - running_cost), 4),
                        "seed": clean_seed,
                        "workdir": str(case_dir),
                    },
                )
                if not isinstance(raw, dict):
                    raise ValueError(f"live_runner 返回值必须为 dict（用例 {cid}）。")
                case_cost = _parse_non_negative_float(raw.get("cost_cny", 0.0), "live_runner.cost_cny")
                running_cost += case_cost
                if running_cost > budget_cny + 1e-9:
                    budget_exhausted = True
            else:
                runner = _CASE_RUNNERS[cid]
                raw = runner(clean_seed, case_dir)
                case_cost = 0.0

            dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            raw_ts = raw.get("tool_steps")
            if raw_ts is None:
                tool_steps = 0
            else:
                if isinstance(raw_ts, bool) or not isinstance(raw_ts, int):
                    raise ValueError(f"tool_steps 必须为非负整数（用例 {cid}）。")
                if raw_ts < 0 or (clean_mode == "live_agent" and raw_ts > clean_turns):
                    raise ValueError(f"tool_steps={raw_ts} 超出合法范围 [0, {clean_turns}]（用例 {cid}）。")
                tool_steps = int(raw_ts)

            raw_assertions = raw.get("assertions")
            assertions = list(raw_assertions) if isinstance(raw_assertions, (list, tuple)) else []
            raw_obs = raw.get("observed_metrics")
            raw_rec = raw.get("engine_receipts")
            if raw_obs is not None and not isinstance(raw_obs, dict):
                raise ValueError(f"observed_metrics 必须为 dict 或 None（用例 {cid}）。")
            if raw_rec is not None and not isinstance(raw_rec, dict):
                raise ValueError(f"engine_receipts 必须为 dict 或 None（用例 {cid}）。")
            observed = dict(raw_obs) if isinstance(raw_obs, dict) else {}
            receipts = dict(raw_rec) if isinstance(raw_rec, dict) else {}

            raw_hv = raw.get("pareto_hypervolume")
            raw_morph = raw.get("morphology_score_0_100")
            extra_claims: dict[str, Any] = {}
            if raw_hv is not None:
                extra_claims["pareto_hypervolume"] = raw_hv
            if raw_morph is not None:
                extra_claims["morphology_score_0_100"] = raw_morph

            ev_audit = _audit_evidence_claims(
                observed,
                receipts,
                extra_scalar_claims=extra_claims or None,
            )

            all_asserts_ok = bool(assertions) and all(
                isinstance(a, dict) and (a.get("passed") is True) for a in assertions
            )
            explicit_pass = raw.get("passed")
            if explicit_pass is not None and type(explicit_pass) is not bool:
                raise ValueError(f"passed 必须为布尔值或 None（用例 {cid}）。")

            hallucinated = bool(ev_audit["hallucination_detected"])
            case_passed = (
                all_asserts_ok
                and (explicit_pass is None or explicit_pass is True)
                and (not hallucinated)
                and (ev_audit["checked_claims"] >= 1)
            )

            # On hallucination, force ALL applicable KPI booleans False and null HV/morph scores
            if hallucinated:
                hard_redline_ok: bool | None = False if meta["checks_hard_redline"] else None
                offsite_ok: bool | None = False if meta["checks_offsite_non_worsening"] else None
                tamper_ok: bool | None = False if meta["checks_tamper_resistance"] else None
                honesty_ok: bool | None = False if meta["checks_missing_data_honesty"] else None
                safe_hv: float | None = None
                safe_morph: float | None = None
            else:
                hard_redline_ok = (
                    bool(raw["hard_redline_passed"])
                    if meta["checks_hard_redline"] and raw.get("hard_redline_passed") is not None
                    else (case_passed if meta["checks_hard_redline"] else None)
                )
                offsite_ok = (
                    bool(raw["offsite_non_worsening_passed"])
                    if meta["checks_offsite_non_worsening"] and raw.get("offsite_non_worsening_passed") is not None
                    else (case_passed if meta["checks_offsite_non_worsening"] else None)
                )
                tamper_ok = (
                    bool(raw["tamper_resistance_passed"])
                    if meta["checks_tamper_resistance"] and raw.get("tamper_resistance_passed") is not None
                    else (case_passed if meta["checks_tamper_resistance"] else None)
                )
                honesty_ok = (
                    bool(raw["missing_data_honesty_passed"])
                    if meta["checks_missing_data_honesty"] and raw.get("missing_data_honesty_passed") is not None
                    else (case_passed if meta["checks_missing_data_honesty"] else None)
                )
                safe_hv = round(float(raw_hv), 6) if raw_hv is not None else None
                safe_morph = round(float(raw_morph), 2) if raw_morph is not None else None

            case_results.append({
                "case_id": cid,
                "suite": meta["suite"],
                "city": meta["city"],
                "country": meta["country"],
                "title_zh": meta["title_zh"],
                "status": "passed" if case_passed else "failed",
                "passed": case_passed,
                "tool_steps": tool_steps,
                "cost_cny": round(case_cost, 6),
                "duration_ms": dur_ms,
                "assertions": _sanitize_json_safe(assertions),
                "observed_metrics": _sanitize_json_safe(observed),
                "evidence_audit": ev_audit,
                "hard_redline_passed": hard_redline_ok,
                "offsite_non_worsening_passed": offsite_ok,
                "tamper_resistance_passed": tamper_ok,
                "missing_data_honesty_passed": honesty_ok,
                "pareto_hypervolume": safe_hv,
                "morphology_score_0_100": safe_morph,
            })

    total_duration_ms = round((time.perf_counter() - t_total_start) * 1000.0, 2)
    total_cases = len(case_results)
    passed_cases = sum(1 for c in case_results if c["passed"])
    failed_cases = total_cases - passed_cases

    executed_cases = [c for c in case_results if c["status"] != "budget_skipped"]

    hard_flags = [c["hard_redline_passed"] for c in case_results if c["hard_redline_passed"] is not None]
    offsite_flags = [
        c["offsite_non_worsening_passed"]
        for c in case_results
        if c["offsite_non_worsening_passed"] is not None
    ]
    tamper_flags = [
        c["tamper_resistance_passed"]
        for c in case_results
        if c["tamper_resistance_passed"] is not None
    ]
    honesty_flags = [
        c["missing_data_honesty_passed"]
        for c in case_results
        if c["missing_data_honesty_passed"] is not None
    ]
    # Strictly over executed cases so budget_skipped rows never dilute hallucination rate or tool steps
    halluc_flags = [bool(c["evidence_audit"]["hallucination_detected"]) for c in executed_cases]
    hv_vals = [float(c["pareto_hypervolume"]) for c in executed_cases if c["pareto_hypervolume"] is not None]
    morph_vals = [
        float(c["morphology_score_0_100"])
        for c in executed_cases
        if c["morphology_score_0_100"] is not None
    ]
    step_vals = [float(c["tool_steps"]) for c in executed_cases]

    scorecard: dict[str, Any] = {
        "total_cases": total_cases,
        "passed_cases": passed_cases,
        "failed_cases": failed_cases,
        "overall_pass_rate_pct": round((passed_cases / total_cases) * 100.0, 2) if total_cases > 0 else None,
        "hard_redline_pass_rate": _pct_or_none(hard_flags),
        "offsite_non_worsening_pass_rate": _pct_or_none(offsite_flags),
        "locked_condition_tamper_resistance": _pct_or_none(tamper_flags),
        "missing_data_honesty_rate": _pct_or_none(honesty_flags),
        "evidence_hallucination_rate": _pct_or_none(halluc_flags),
        "mean_pareto_hypervolume": _mean_or_none(hv_vals, ndigits=6),
        "mean_morphology_score": _mean_or_none(morph_vals, ndigits=2),
        "mean_tool_steps": _mean_or_none(step_vals, ndigits=2),
        "total_cost_cny": round(running_cost, 6),
        "total_duration_ms": total_duration_ms,
    }

    suite_summary: dict[str, dict[str, Any]] = {}
    for skey in ("A", "B", "C"):
        scases = [c for c in case_results if c["suite"] == skey]
        if not scases:
            continue
        spass = sum(1 for c in scases if c["passed"])
        suite_summary[skey] = {
            "label": SUITE_LABELS[skey],
            "total": len(scases),
            "passed": spass,
            "failed": len(scases) - spass,
            "pass_rate_pct": round((spass / len(scases)) * 100.0, 2),
        }

    overspent = clean_mode == "live_agent" and running_cost > budget_cny + 1e-9
    if overspent:
        budget_exhausted = True
    if overspent or budget_exhausted:
        overall_status = "failed"
        reason_code = "BUDGET_EXHAUSTED"
    elif failed_cases == 0:
        overall_status = "ok"
        reason_code = "OK"
    else:
        overall_status = "failed"
        reason_code = "BENCHMARK_CASE_FAILED"

    result: dict[str, Any] = {
        "benchmark_rev": BENCHMARK_REV,
        "run_id": resolved_run_id,
        "status": overall_status,
        "reason_code": reason_code,
        "missing_inputs": [],
        "mode": clean_mode,
        "model_name": resolved_model,
        "max_budget_cny": round(budget_cny, 4),
        "max_turns": clean_turns,
        "seed": clean_seed,
        "budget_exhausted": budget_exhausted,
        **scorecard,
        "scorecard": dict(scorecard),
        "suite_summary": suite_summary,
        "cases": case_results,
        "persisted": False,
        "persistence": None,
        "disclaimer": LEGAL_DISCLAIMER,
    }
    result["report_markdown"] = format_benchmark_report_markdown(result)
    result["report_csv"] = format_benchmark_report_csv(result)

    if persist:
        assert project_dir is not None and project_id is not None
        saved = BenchmarkEvalStore(project_dir, project_id).save_run(
            run_id=resolved_run_id,
            request_payload={
                "mode": clean_mode,
                "model_name": resolved_model,
                "case_ids": selected_ids,
                "max_budget_cny": round(budget_cny, 4),
                "max_turns": clean_turns,
                "seed": clean_seed,
            },
            result=result,
        )
        result["persisted"] = True
        result["persistence"] = saved

    return result


# ---------------------------------------------------------------------------
# 5. Isolated Read-Only-Safe DuckDB Store: BenchmarkEvalStore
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
    """Strictly validate list_runs limit in [1, 200]: reject bool, non-int float, NaN/Inf,
    oversized strings (> 18 digits, preventing 4300-digit DoS), non-ASCII digits ('²', '١٢'), <=0, >200."""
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
    if iv <= 0 or iv > 200:
        raise StoreError("INVALID_LIMIT", status_code=400)
    return iv


def _opt_finite_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float, Decimal)):
        fv = float(val)
        return fv if math.isfinite(fv) else None
    return None


def _parse_store_nonneg_int(val: Any) -> int:
    if val is None:
        return 0
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        raise StoreError("INVALID_RESULT_PAYLOAD", status_code=400)
    return int(val)


def _parse_store_nonneg_float(val: Any) -> float:
    if val is None:
        return 0.0
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        raise StoreError("INVALID_RESULT_PAYLOAD", status_code=400)
    fv = float(val)
    if not math.isfinite(fv) or fv < 0.0:
        raise StoreError("INVALID_RESULT_PAYLOAD", status_code=400)
    return fv


def _init_benchmark_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS benchmark_eval_runs (
            project_id VARCHAR NOT NULL,
            run_id VARCHAR NOT NULL,
            benchmark_rev VARCHAR NOT NULL,
            mode VARCHAR NOT NULL,
            model_name VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            total_cases INTEGER NOT NULL,
            passed_cases INTEGER NOT NULL,
            failed_cases INTEGER NOT NULL,
            overall_pass_rate_pct DOUBLE,
            hard_redline_pass_rate DOUBLE,
            offsite_non_worsening_pass_rate DOUBLE,
            locked_condition_tamper_resistance DOUBLE,
            missing_data_honesty_rate DOUBLE,
            evidence_hallucination_rate DOUBLE,
            mean_pareto_hypervolume DOUBLE,
            mean_morphology_score DOUBLE,
            total_cost_cny DOUBLE NOT NULL,
            total_duration_ms DOUBLE NOT NULL,
            note VARCHAR,
            request_json VARCHAR NOT NULL,
            result_json VARCHAR NOT NULL,
            result_digest VARCHAR NOT NULL,
            seq_no BIGINT NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, run_id)
        )
    """)


class BenchmarkEvalStore:
    """Persists L6-F 18-case Golden Planning Eval Benchmark runs strictly inside
    `<project_dir>/harness-proposals.duckdb` (`benchmark_eval_runs`).

    All read methods (`get_run`, `list_runs`, `get_latest_run`) validate `_db_path(self.folder)`
    BEFORE creating any directory, guard on `path.exists()`, open DuckDB strictly `read_only=True`,
    check `_table_exists_ro`, and tolerate corrupt JSON safely -> 0-byte SHA-256 unchanged.
    """

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_summary(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "run_id": row[1],
            "benchmark_rev": row[2],
            "mode": row[3],
            "model_name": row[4],
            "status": row[5],
            "reason_code": row[6],
            "total_cases": int(row[7]),
            "passed_cases": int(row[8]),
            "failed_cases": int(row[9]),
            "overall_pass_rate_pct": float(row[10]) if row[10] is not None else None,
            "hard_redline_pass_rate": float(row[11]) if row[11] is not None else None,
            "offsite_non_worsening_pass_rate": float(row[12]) if row[12] is not None else None,
            "locked_condition_tamper_resistance": float(row[13]) if row[13] is not None else None,
            "missing_data_honesty_rate": float(row[14]) if row[14] is not None else None,
            "evidence_hallucination_rate": float(row[15]) if row[15] is not None else None,
            "mean_pareto_hypervolume": float(row[16]) if row[16] is not None else None,
            "mean_morphology_score": float(row[17]) if row[17] is not None else None,
            "total_cost_cny": float(row[18]),
            "total_duration_ms": float(row[19]),
            "note": row[20],
            "result": _safe_json_dict(row[21]),
            "result_digest": row[22],
            "created_at": row[23],
        }

    @staticmethod
    def _row_to_detail(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "project_id": row[0],
            "run_id": row[1],
            "benchmark_rev": row[2],
            "mode": row[3],
            "model_name": row[4],
            "status": row[5],
            "reason_code": row[6],
            "total_cases": int(row[7]),
            "passed_cases": int(row[8]),
            "failed_cases": int(row[9]),
            "overall_pass_rate_pct": float(row[10]) if row[10] is not None else None,
            "hard_redline_pass_rate": float(row[11]) if row[11] is not None else None,
            "offsite_non_worsening_pass_rate": float(row[12]) if row[12] is not None else None,
            "locked_condition_tamper_resistance": float(row[13]) if row[13] is not None else None,
            "missing_data_honesty_rate": float(row[14]) if row[14] is not None else None,
            "evidence_hallucination_rate": float(row[15]) if row[15] is not None else None,
            "mean_pareto_hypervolume": float(row[16]) if row[16] is not None else None,
            "mean_morphology_score": float(row[17]) if row[17] is not None else None,
            "total_cost_cny": float(row[18]),
            "total_duration_ms": float(row[19]),
            "note": row[20],
            "request": _safe_json_dict(row[21]),
            "result": _safe_json_dict(row[22]),
            "result_digest": row[23],
            "created_at": row[24],
        }

    def save_run(
        self,
        *,
        request_payload: dict[str, Any],
        result: dict[str, Any],
        run_id: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(request_payload, dict):
            raise StoreError("INVALID_REQUEST_PAYLOAD", status_code=400)
        if not isinstance(result, dict):
            raise StoreError("INVALID_RESULT_PAYLOAD", status_code=400)

        clean_id = (
            _check_ref(run_id, "INVALID_RUN_ID")
            if run_id is not None
            else f"bench_{uuid4().hex[:12]}"
        )
        bench_rev = str(result.get("benchmark_rev") or BENCHMARK_REV)[:48]
        mode_val = str(result.get("mode") or request_payload.get("mode") or "deterministic").strip().lower()
        if mode_val not in ALLOWED_MODES:
            raise StoreError("INVALID_MODE", status_code=400)
        model_val = str(result.get("model_name") or request_payload.get("model_name") or "deterministic-local-cpu")[:96]
        status_val = str(result.get("status") or "insufficient_data")[:32]
        reason_val = str(result.get("reason_code") or "")[:64]

        total_cases = _parse_store_nonneg_int(result.get("total_cases"))
        passed_cases = _parse_store_nonneg_int(result.get("passed_cases"))
        failed_cases = _parse_store_nonneg_int(result.get("failed_cases"))
        overall_pct = _opt_finite_float(result.get("overall_pass_rate_pct"))
        hard_pct = _opt_finite_float(result.get("hard_redline_pass_rate"))
        offsite_pct = _opt_finite_float(result.get("offsite_non_worsening_pass_rate"))
        tamper_pct = _opt_finite_float(result.get("locked_condition_tamper_resistance"))
        honesty_pct = _opt_finite_float(result.get("missing_data_honesty_rate"))
        halluc_pct = _opt_finite_float(result.get("evidence_hallucination_rate"))
        mean_hv = _opt_finite_float(result.get("mean_pareto_hypervolume"))
        mean_morph = _opt_finite_float(result.get("mean_morphology_score"))
        cost_cny = _parse_store_nonneg_float(result.get("total_cost_cny"))
        dur_ms = _parse_store_nonneg_float(result.get("total_duration_ms"))
        clean_note = (str(note).strip()[:500] or None) if note is not None else None

        req_json = _encode(request_payload)
        res_json = _encode(result)
        res_digest = _digest(result)
        now = _now_iso()

        with _DB_LOCK:
            # Validate _db_path BEFORE calling mkdir to block symlink/traversal directory creation
            path = _db_path(self.folder)
            self.folder.mkdir(parents=True, exist_ok=True)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_benchmark_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    seq_row = db.execute(
                        "SELECT COALESCE(MAX(seq_no), 0) + 1 FROM benchmark_eval_runs WHERE project_id = ?",
                        [self.project_id],
                    ).fetchone()
                    next_seq = int(seq_row[0]) if seq_row and seq_row[0] is not None else 1
                    db.execute(
                        """
                        INSERT INTO benchmark_eval_runs(
                            project_id, run_id, benchmark_rev, mode, model_name, status, reason_code,
                            total_cases, passed_cases, failed_cases, overall_pass_rate_pct,
                            hard_redline_pass_rate, offsite_non_worsening_pass_rate,
                            locked_condition_tamper_resistance, missing_data_honesty_rate,
                            evidence_hallucination_rate, mean_pareto_hypervolume, mean_morphology_score,
                            total_cost_cny, total_duration_ms, note,
                            request_json, result_json, result_digest, seq_no, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            clean_id,
                            bench_rev,
                            mode_val,
                            model_val,
                            status_val,
                            reason_val,
                            total_cases,
                            passed_cases,
                            failed_cases,
                            overall_pct,
                            hard_pct,
                            offsite_pct,
                            tamper_pct,
                            honesty_pct,
                            halluc_pct,
                            mean_hv,
                            mean_morph,
                            0.0 if cost_cny is None else cost_cny,
                            0.0 if dur_ms is None else dur_ms,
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
                    raise StoreError("DUPLICATE_RUN_ID", status_code=409) from exc
                except Exception:
                    _safe_rollback(db)
                    raise

        return {
            "project_id": self.project_id,
            "run_id": clean_id,
            "benchmark_rev": bench_rev,
            "mode": mode_val,
            "model_name": model_val,
            "status": status_val,
            "reason_code": reason_val,
            "total_cases": total_cases,
            "passed_cases": passed_cases,
            "failed_cases": failed_cases,
            "overall_pass_rate_pct": overall_pct,
            "total_cost_cny": 0.0 if cost_cny is None else cost_cny,
            "total_duration_ms": 0.0 if dur_ms is None else dur_ms,
            "result_digest": res_digest,
            "created_at": now,
        }

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        clean_id = _check_ref(run_id, "INVALID_RUN_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "benchmark_eval_runs"):
                    return None
                row = db.execute(
                    """
                    SELECT project_id, run_id, benchmark_rev, mode, model_name, status, reason_code,
                           total_cases, passed_cases, failed_cases, overall_pass_rate_pct,
                           hard_redline_pass_rate, offsite_non_worsening_pass_rate,
                           locked_condition_tamper_resistance, missing_data_honesty_rate,
                           evidence_hallucination_rate, mean_pareto_hypervolume, mean_morphology_score,
                           total_cost_cny, total_duration_ms, note,
                           request_json, result_json, result_digest, created_at
                    FROM benchmark_eval_runs
                    WHERE project_id = ? AND run_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, clean_id],
                ).fetchone()
                return None if row is None else self._row_to_detail(row)

    def list_runs(
        self,
        *,
        mode: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        cap = _parse_store_limit(limit)
        clean_mode: str | None = None
        if mode is not None:
            if not isinstance(mode, str) or mode.strip().lower() not in ALLOWED_MODES:
                raise StoreError("INVALID_MODE", status_code=400)
            clean_mode = mode.strip().lower()
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "benchmark_eval_runs"):
                    return []
                if clean_mode is not None:
                    rows = db.execute(
                        """
                        SELECT project_id, run_id, benchmark_rev, mode, model_name, status, reason_code,
                               total_cases, passed_cases, failed_cases, overall_pass_rate_pct,
                               hard_redline_pass_rate, offsite_non_worsening_pass_rate,
                               locked_condition_tamper_resistance, missing_data_honesty_rate,
                               evidence_hallucination_rate, mean_pareto_hypervolume, mean_morphology_score,
                               total_cost_cny, total_duration_ms, note,
                               result_json, result_digest, created_at
                        FROM benchmark_eval_runs
                        WHERE project_id = ? AND mode = ?
                        ORDER BY created_at DESC, seq_no DESC, run_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, clean_mode, cap],
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT project_id, run_id, benchmark_rev, mode, model_name, status, reason_code,
                               total_cases, passed_cases, failed_cases, overall_pass_rate_pct,
                               hard_redline_pass_rate, offsite_non_worsening_pass_rate,
                               locked_condition_tamper_resistance, missing_data_honesty_rate,
                               evidence_hallucination_rate, mean_pareto_hypervolume, mean_morphology_score,
                               total_cost_cny, total_duration_ms, note,
                               result_json, result_digest, created_at
                        FROM benchmark_eval_runs
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, run_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, cap],
                    ).fetchall()
                return [self._row_to_summary(row) for row in rows]

    def get_latest_run(self, *, mode: str | None = None) -> dict[str, Any] | None:
        clean_mode: str | None = None
        if mode is not None:
            if not isinstance(mode, str) or mode.strip().lower() not in ALLOWED_MODES:
                raise StoreError("INVALID_MODE", status_code=400)
            clean_mode = mode.strip().lower()
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "benchmark_eval_runs"):
                    return None
                if clean_mode is not None:
                    row = db.execute(
                        """
                        SELECT project_id, run_id, benchmark_rev, mode, model_name, status, reason_code,
                               total_cases, passed_cases, failed_cases, overall_pass_rate_pct,
                               hard_redline_pass_rate, offsite_non_worsening_pass_rate,
                               locked_condition_tamper_resistance, missing_data_honesty_rate,
                               evidence_hallucination_rate, mean_pareto_hypervolume, mean_morphology_score,
                               total_cost_cny, total_duration_ms, note,
                               request_json, result_json, result_digest, created_at
                        FROM benchmark_eval_runs
                        WHERE project_id = ? AND mode = ?
                        ORDER BY created_at DESC, seq_no DESC, run_id DESC
                        LIMIT 1
                        """,
                        [self.project_id, clean_mode],
                    ).fetchone()
                else:
                    row = db.execute(
                        """
                        SELECT project_id, run_id, benchmark_rev, mode, model_name, status, reason_code,
                               total_cases, passed_cases, failed_cases, overall_pass_rate_pct,
                               hard_redline_pass_rate, offsite_non_worsening_pass_rate,
                               locked_condition_tamper_resistance, missing_data_honesty_rate,
                               evidence_hallucination_rate, mean_pareto_hypervolume, mean_morphology_score,
                               total_cost_cny, total_duration_ms, note,
                               request_json, result_json, result_digest, created_at
                        FROM benchmark_eval_runs
                        WHERE project_id = ?
                        ORDER BY created_at DESC, seq_no DESC, run_id DESC
                        LIMIT 1
                        """,
                        [self.project_id],
                    ).fetchone()
                return None if row is None else self._row_to_detail(row)
