"""Unified 300 DPI PNG + vector SVG figure renderer for Harness planning & modeling tools.

Reuses CGCS2000 local metric projection (`harness_r0.spatial._plane`) and GB 45438-2025
metadata stamping (`harness_s6.compliance.stamp_png_gb45438`). Never fabricates numbers or
replaces missing metrics with zero.
"""
from __future__ import annotations

import base64
from io import BytesIO
import logging
import math
from pathlib import Path
import threading
from typing import Any

import matplotlib
matplotlib.use("Agg")
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import FancyBboxPatch, Polygon as MplPolygon
from PIL import Image
from pyproj import Transformer
from shapely import force_2d, make_valid
from shapely.geometry import shape
from shapely.ops import transform as shapely_transform

from desktop.backend.harness_figures.store import FigureGalleryStore
from desktop.backend.harness_r0 import spatial
from desktop.backend.harness_s6.compliance import (
    GB45438_EXPLICIT_SHORT,
    GB45438_HUMAN_SHORT,
    build_gb45438_metadata,
    stamp_png_gb45438,
)
from desktop.backend.harness_sp1.store import StoreError

matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "PingFang SC", "Noto Sans CJK SC", "DejaVu Sans"]
matplotlib.rcParams["axes.unicode_minus"] = False

_MPL_RENDER_LOCK = threading.RLock()

logger = logging.getLogger("ultimatedesign.harness_figures")

MAX_CANVAS_SNAPSHOT_BYTES = 25 * 1024 * 1024  # 25 MB hard cap

# Tools with meaningful spatial or analytical visual output -> (Chinese title, category, accent hex)
VISUAL_TOOL_SPECS: dict[str, tuple[str, str, str]] = {
    "run_s2_quantitative_diagnosis": ("S2 现状定量诊断", "chart", "#0071E3"),
    "compute_spatial_syntax_metrics": ("路网空间句法分析", "spatial", "#0071E3"),
    "analyze_15min_life_circle": ("15 分钟步行生活圈", "spatial", "#0EA5E9"),
    "measure_urban_morphology": ("城市形态度量分析", "chart", "#2563EB"),
    "inspect_streetview_gvi": ("街景绿视率分布", "chart", "#16A34A"),
    "run_spatial_op_preview": ("空间几何运算预览", "spatial", "#0284C7"),
    "evaluate_s4_massing": ("S4 参数化体块推敲", "spatial", "#1D4ED8"),
    "optimize_s4_massing_params": ("S4 体块多目标优化", "spatial", "#1D4ED8"),
    "check_sunlight_and_fire": ("日照时长与消防间距校核", "spatial", "#D97706"),
    "evaluate_global_zoning_envelope": ("全球规划法系与 9 大几何算子校核", "spatial", "#0071E3"),
    "compare_dual_track_sunlight_audit": ("双轨场内外日照不恶化终审对比", "spatial", "#D97706"),
    "check_three_lines_compliance": ("三区三线合规核查", "spatial", "#DC2626"),
    "check_district_fabric": ("多地块片区肌理协调", "spatial", "#4F46E5"),
    "solve_district_capacity_transfer": ("片区单元容量统筹与容积率转移", "spatial", "#2563EB"),
    "preview_network_and_parcel_subdivision": ("语义路网连通与宗地分合重构", "spatial", "#0284C7"),
    "evaluate_renewal_financial_proforma": ("城市更新全周期财务平衡测算", "chart", "#0F766E"),
    "evaluate_rural_consolidation_and_hazards": ("全域土地综合整治与灾害避让", "spatial", "#15803D"),
    "evaluate_terrain_vertical_grading": ("DEM 竖向标高与土方平衡", "spatial", "#B45309"),
    "evaluate_underground_space_and_green_discount": ("地下车库效率与覆土绿地折算", "spatial", "#0F766E"),
    "simulate_spatial_sponge_inundation": ("真空间场内涝积水与海绵径流模拟", "spatial", "#0284C7"),
    "simulate_wind_ventilation_fai": ("主导风迎风面积指数与通风廊道", "spatial", "#0EA5E9"),
    "audit_municipal_capacity_and_nimby": ("市政管网负荷与邻避设施校核", "spatial", "#7C3AED"),
    "evaluate_multimodal_transit_isochrone": ("多模式公交与轨交时刻表等时圈", "spatial", "#0284C7"),
    "evaluate_facility_supply_demand_e2sfca": ("分龄公服设施 E2SFCA 真实容量供需", "spatial", "#D97706"),
    "analyze_diurnal_vitality_tidal": ("零 PII 昼夜人群活力潮汐诊断", "spatial", "#0F766E"),
    "analyze_historical_morphology_evolution": ("多期历史建筑与街巷肌理演变", "spatial", "#059669"),
    "compile_control_unit_sheet": ("控规分地块法定图则卡", "spatial", "#0071E3"),
    "compile_street_cross_section": ("参数化街道横断面 (U-Section)", "chart", "#0F766E"),
    "compile_streetscape_elevation": ("连续街景立面与天际线剖面", "spatial", "#2563EB"),
    "compile_spatial_structure_diagram": ("零漂移矢量空间结构意向图", "spatial", "#7C3AED"),
    "run_pareto_massing_frontier": ("5 目标受约束帕累托体块前沿", "spatial", "#0071E3"),
    "run_spatial_morphology_critic": ("独立空间形态几何审图 Critic", "spatial", "#7C3AED"),
    "run_disciplinary_joint_review": ("规划院 4 专业多工种联合会审", "chart", "#0F766E"),
    "rebalance_around_human_design_locks": ("人工设计意图锁保护与剩余地块配平", "spatial", "#2563EB"),
    "evaluate_rural_village_plan": ("多规合一村庄规划评估", "spatial", "#15803D"),
    "estimate_solar_microclimate": ("太阳辐射与微气候估算", "chart", "#EA580C"),
    "estimate_sponge_city_runoff": ("海绵城市径流与内涝核算", "chart", "#0284C7"),
    "evaluate_stakeholder_negotiation": ("多方诉求协商矩阵", "chart", "#7C3AED"),
    "build_scene_ir_from_project": ("CityJSON 三维场景总览", "modeling", "#0071E3"),
    "edit_scene_ir_semantic": ("三维建筑语义编辑对比", "modeling", "#2563EB"),
    "raytrace_scene_3d_physics": ("真 3D 光线追踪物理分析", "modeling", "#D97706"),
    "audit_imported_cad_dxf": ("CAD DXF 图纸质量校核", "modeling", "#475569"),
    "render_white_model_view": ("三维白模出图", "modeling", "#334155"),
    "compose_thematic_board": ("专题图面排版预览", "spatial", "#0071E3"),
    "r0_renewal_variants": ("拆改留微更新方案比选", "spatial", "#2563EB"),
    "r0_street_diagnosis": ("街段空间诊断方案", "spatial", "#0284C7"),
    "r1_neighborhood_15min": ("15 分钟生活圈方案比选", "spatial", "#0EA5E9"),
}

_METRIC_LABELS: dict[str, tuple[str, str]] = {
    "far": ("容积率 FAR", ""),
    "far_a": ("方案 A 容积率", ""),
    "far_b": ("方案 B 容积率", ""),
    "bcr": ("建筑密度 BCR", "%"),
    "bcr_pct": ("建筑密度", "%"),
    "green_ratio": ("绿地率", "%"),
    "green_ratio_pct": ("绿地率", "%"),
    "max_height_m": ("最大建筑高度", " m"),
    "site_area_m2": ("场地面积", " ㎡"),
    "total_gfa_m2": ("总建筑面积", " ㎡"),
    "building_count": ("建筑总数", " 栋"),
    "min_sunshine_hours": ("最小有效日照", " h"),
    "min_effective_sunlight_hours": ("最小有效日照", " h"),
    "noon_solar_altitude_deg": ("正午太阳高度角", "°"),
    "noon_shadow_factor": ("正午影长系数", " H"),
    "violation_count": ("消防间距冲突数", " 处"),
    "passed_buildings": ("日照达标建筑", " 栋"),
    "blocked_buildings": ("日照超限建筑", " 栋"),
    "svf_mean": ("平均天空开阔度 SVF", ""),
    "mean_svf": ("平均天空开阔度 SVF", ""),
    "gvi_mean_pct": ("平均绿视率 GVI", "%"),
    "coverage_pct": ("15 分钟覆盖率", "%"),
    "runoff_coeff": ("综合径流系数", ""),
    "annual_control_rate_pct": ("年径流总量控制率", "%"),
    "peak_reduction_pct": ("洪峰削减率", "%"),
    "annual_solar_kwh_m2": ("年太阳辐射", " kWh/㎡"),
    "farmland_balance_m2": ("耕地占补净额", " ㎡"),
    "homestead_count": ("宅基地总数", " 宗"),
    "entity_count": ("DXF 图元总数", " 个"),
    "layer_count": ("图层数量", " 层"),
    "consensus_score": ("综合共识度", ""),
    "demolition_ratio": ("拆建比", ""),
    "total_transferred_gfa_m2": ("已转移建面", " ㎡"),
    "unabsorbed_gfa_m2": ("未消纳缺口", " ㎡"),
    "before_unit_gfa_m2": ("转移前总建面", " ㎡"),
    "after_unit_gfa_m2": ("转移后总建面", " ㎡"),
    "npv_cny": ("净现值 NPV", " 元"),
    "irr_pct": ("内部收益率 IRR", "%"),
    "dynamic_payback_years": ("动态回收期", " 年"),
    "break_even_far": ("盈亏平衡容积率", ""),
    "total_capex_cny": ("总投资 CapEx", " 元"),
    "total_revenue_cny": ("总收益", " 元"),
    "peak_funding_gap_cny": ("峰值资金缺口", " 元"),
    "reclaimed_farmland_m2": ("复垦耕地规模", " ㎡"),
    "transferable_quota_m2": ("结余挂钩指标", " ㎡"),
    "connector_length_m": ("断头路打通长度", " m"),
    "area_conservation_error_m2": ("面积守恒误差", " ㎡"),
    "mean_slope_pct": ("平均地形坡度", "%"),
    "max_slope_pct": ("最大地形坡度", "%"),
    "cut_volume_m3": ("总挖方量", " m³"),
    "fill_volume_m3": ("总填方量", " m³"),
    "total_cut_volume_m3": ("总挖方量", " m³"),
    "total_fill_volume_m3": ("总填方量", " m³"),
    "net_earthwork_m3": ("净土方平衡", " m³"),
    "required_levels": ("地下室需求层数", " 层"),
    "stalls_per_floor": ("单层车位数", " 辆"),
    "effective_green_ratio_pct": ("覆土折算绿地率", "%"),
    "annual_runoff_control_rate_pct": ("年径流总量控制率", "%"),
    "lid_mitigated_peak_discharge_m3_s": ("LID 削峰后洪峰流量", " m³/s"),
    "required_detention_storage_m3": ("需增设调蓄容积", " m³"),
    "mean_fai": ("平均迎风面积指数 FAI", ""),
    "max_fai": ("峰值迎风面积指数 FAI", ""),
    "stagnation_cell_count": ("滞风阻挡网格数", " 个"),
    "water_demand_m3_day": ("日均给水需水量", " m³/d"),
    "sewage_discharge_m3_day": ("日均污水排放量", " m³/d"),
    "electric_load_kw": ("计算电力负荷", " kW"),
    "district_heating_load_mw": ("北方采暖热负荷", " MW"),
    "reach_area_45min_km2": ("45 分钟等时圈面积", " km²"),
    "commute_45min_job_or_area_coverage_pct": ("45 分钟通勤覆盖率", "%"),
    "rail_800m_population_or_plot_coverage_pct": ("800m 轨道覆盖率", "%"),
    "rail_stop_count": ("轨道交通站点数", " 座"),
    "peak_vs_offpeak_reach_ratio": ("夜间/高峰可达比值", ""),
    "stop_count": ("公交/轨交总站点数", " 座"),
    "reachable_stop_count": ("可达站点数", " 座"),
    "supply_demand_ratio": ("公服综合供需比", ""),
    "additional_capacity_needed": ("需补齐设施容量", ""),
    "overloaded_facility_count": ("超负荷设施数", " 处"),
    "deficit_parcel_count": ("供需缺口地块数", " 块"),
    "tidal_amplitude_ratio": ("昼夜潮汐波幅", "×"),
    "night_vitality_retention_pct": ("夜间活力留存率", "%"),
    "diurnal_shannon_entropy": ("24h 香农活力熵", ""),
    "historic_fabric_survival_pct": ("历史肌理存留率", "%"),
    "demolition_rate_pct": ("历史拆除率", "%"),
    "mean_footprint_coarsening_ratio": ("基底颗粒粗化倍率", "×"),
    "building_coverage_delta_pct": ("建筑密度演变", "%"),
    "mean_height_drift_m": ("平均高度漂移", " m"),
    "road_intersection_density_delta": ("交叉口密度演变", " /km²"),
    "epoch_count": ("对比历史期数", " 期"),
    "redline_width_m": ("道路红线宽度", " m"),
    "d_to_h_ratio": ("街道高宽比 D/H", ""),
    "corridor_length_m": ("街景立面长度", " m"),
    "street_wall_continuity_ratio": ("贴线连续率", ""),
    "scale_denominator": ("制图比例尺分母", ""),
    "no_access_segment_count": ("禁止开口段数", " 处"),
    "projected_building_count": ("投影沿街建筑", " 栋"),
    "hypervolume_score": ("5D 帕累托超体积 HV", ""),
    "feasible_count": ("可行方案数", " 组"),
    "frontier_count": ("非支配前沿方案数", " 组"),
    "morphology_score_0_100": ("空间形态审图分", " 分"),
    "conflict_count": ("跨专业冲突数", " 项"),
    "active_lock_count": ("生效人工设计锁", " 项"),
    "infill_building_count": ("自动配平补齐建筑", " 栋"),
    "overall_pass_rate_pct": ("基准综合通过率", "%"),
    "hard_redline_pass_rate": ("硬红线通过率", "%"),
    "locked_condition_tamper_resistance": ("锁定条件防篡改率", "%"),
    "missing_data_honesty_rate": ("缺数诚实率", "%"),
    "evidence_hallucination_rate": ("证据幻觉率", "%"),
}


def _nice_scale_m(span_m: float) -> float:
    target = max(10.0, span_m * 0.22)
    exp = 10.0 ** math.floor(math.log10(target))
    for mult in (1.0, 2.0, 5.0, 10.0):
        if mult * exp >= target * 0.7:
            return mult * exp
    return exp


def _collect_features(raw_result: dict[str, Any], overlay_geojson: dict[str, Any] | None) -> list[dict[str, Any]]:
    feats: list[dict[str, Any]] = []
    sources: list[Any] = [overlay_geojson, raw_result.get("overlay_geojson")]
    for key in (
        "geojson",
        "features_geojson",
        "result_geojson",
        "preview_geojson",
        "variant_a_geojson",
        "variant_b_geojson",
    ):
        if key in raw_result:
            sources.append(raw_result.get(key))
    # Nested GeoJSON collections inside solver sub-dicts (sunlight/fire/s4/modeling)
    for sub_key in ("sunlight", "fire_separation", "variant_a", "variant_b", "scene", "metrics"):
        sub = raw_result.get(sub_key)
        if isinstance(sub, dict):
            for gk in ("shadow_geojson", "conflict_geojson", "overlay_geojson", "footprint_geojson", "massing_geojson"):
                if gk in sub:
                    sources.append(sub.get(gk))

    seen_cap = 1800
    for src in sources:
        if not isinstance(src, dict):
            continue
        if src.get("type") == "FeatureCollection":
            for f in (src.get("features") or []):
                if isinstance(f, dict) and isinstance(f.get("geometry"), dict):
                    feats.append(f)
                    if len(feats) >= seen_cap:
                        return feats
        elif src.get("type") == "Feature" and isinstance(src.get("geometry"), dict):
            feats.append(src)
            if len(feats) >= seen_cap:
                return feats
    return feats


def _extract_flat_metrics(raw_result: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    status = raw_result.get("status")
    if isinstance(status, str) and status:
        out["status"] = status

    labeled: dict[str, Any] = {}
    unlabeled: dict[str, Any] = {}
    skip_keys = {
        "overlay_geojson",
        "shadow_geojson",
        "conflict_geojson",
        "features",
        "geometry",
        "buildings",
        "rows",
        "disclaimer",
    }

    def _harvest(d: dict[str, Any], prefix: str = "") -> None:
        for k, v in d.items():
            if k in skip_keys:
                continue
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
                val = round(float(v), 4) if isinstance(v, float) else int(v)
                if k in _METRIC_LABELS:
                    if k not in labeled:
                        labeled[k] = val
                else:
                    key = f"{prefix}{k}" if prefix else k
                    if key not in unlabeled:
                        unlabeled[key] = val
            elif v is None and k in _METRIC_LABELS and k not in labeled:
                labeled[k] = None

    _harvest(raw_result)
    for nested_key in (
        "summary",
        "metrics",
        "sunlight",
        "fire_separation",
        "fire_lane",
        "solar_metrics",
        "runoff_metrics",
        "scene_summary",
        "audit_summary",
        "variant_a",
        "variant_b",
        "traffic_analysis",
        "delta",
        "homestead_reclamation",
        "terrain_summary",
        "earthwork_summary",
        "envelope",
        "parking_audit",
        "green_audit",
        "demands",
        "capacity_audit",
        "district_metrics",
        "transit_summary",
        "baseline_to_latest",
    ):
        sub = raw_result.get(nested_key)
        if isinstance(sub, dict):
            _harvest(sub)

    for k, v in labeled.items():
        if len(out) >= 14:
            break
        if k not in out:
            out[k] = v
    for k, v in unlabeled.items():
        if len(out) >= 14:
            break
        if k not in out:
            out[k] = v
    return out


def _fmt_metric_entry(key: str, val: Any) -> tuple[str, str]:
    label, unit = _METRIC_LABELS.get(key, (key, ""))
    if val is None:
        return label, "数据不足"
    if isinstance(val, bool):
        return label, "是" if val else "否"
    if isinstance(val, int):
        return label, f"{val:,}{unit}"
    if isinstance(val, float):
        if abs(val) >= 1000:
            return label, f"{val:,.1f}{unit}"
        return label, f"{val:.2f}{unit}"
    status_map = {
        "ok": "通过 (OK)",
        "blocked": "存在超限/冲突",
        "insufficient_data": "数据不足",
        "warning": "需人工复核",
    }
    s = str(val)
    return label, status_map.get(s, s[:28])


def _semantic_style(props: dict[str, Any], default_accent: str) -> tuple[str, str, float, float, str]:
    """Return `(edge, face, lw, alpha, legend_label)` for a projected GeoJSON feature."""
    layer = str(props.get("layer") or props.get("kind") or props.get("role") or "").lower()
    status = str(props.get("status") or "").lower()
    severity = str(props.get("severity") or "").lower()
    op = str(props.get("op") or "").lower()

    if "control_redline" in layer:
        return "#D70015", "none", 2.2, 1.0, "规划用地红线"
    if "control_setback" in layer:
        return "#BE185D", "#FCE7F3", 1.5, 0.38, "建筑控制线（退线包络）"
    if "control_no_access" in layer:
        return "#DC2626", "#FCA5A5", 2.4, 0.95, "机动车禁止开口段 (×-×)"
    if "control_entry_arrow" in layer:
        return "#1D4ED8", "#BFDBFE", 2.0, 0.95, "推荐出入口方向"
    if "streetscape_corridor_axis" in layer:
        return "#0F766E", "#CCFBF1", 2.0, 0.92, "街景立面投影轴线"
    if "streetscape_facade_building" in layer:
        if props.get("breaches_height_limit"):
            return "#DC2626", "#FCA5A5", 1.8, 0.82, "沿街限高突破建筑"
        if str(props.get("role") or "").lower() == "heritage_protected":
            return "#B45309", "#FDE68A", 1.5, 0.78, "历史风貌沿街建筑"
        return "#1D4ED8", "#93C5FD", 1.3, 0.72, "沿街立面投影建筑"
    if "diagram_axis" in layer:
        return "#EA580C", "#FED7AA", 2.4, 0.92, "空间结构发展轴"
    if "diagram_core" in layer:
        return "#DC2626", "#FCA5A5", 1.8, 0.68, "空间结构核心节点"
    if "diagram_cluster" in layer:
        return "#7C3AED", "#DDD6FE", 1.5, 0.42, "功能组团包络"
    if "diagram_corridor" in layer:
        return "#0284C7", "#BAE6FD", 1.8, 0.65, "视线 / 慢行空间通廊"
    if "diagram_gateway" in layer:
        return "#B91C1C", "#FECACA", 1.8, 0.90, "形象门户节点"
    if "diagram_renewal_action" in layer:
        return "#0F766E", "#99F6E4", 1.4, 0.68, "城市更新分类行动"
    if "human_design_lock" in layer:
        return "#7C3AED", "#DDD6FE", 2.0, 0.72, "人工确认设计意图锁"
    if "forbid_building_zone" in layer:
        return "#DC2626", "#FECACA", 1.9, 0.52, "人工划定禁建留白区"
    if "morphology_critic_flag" in layer:
        return "#EA580C", "#FED7AA", 1.8, 0.68, "空间形态审图风险标注"
    if "rebalanced_infill_building" in layer:
        return "#2563EB", "#BFDBFE", 1.6, 0.72, "锁定配平补齐建筑"
    if "human_diff_moved" in layer:
        return "#4F46E5", "#C7D2FE", 1.8, 0.70, "人工平移建筑差异"
    if "human_diff_resized" in layer:
        return "#D97706", "#FDE68A", 1.8, 0.70, "人工调高建筑差异"
    if "human_diff_added" in layer:
        return "#16A34A", "#BBF7D0", 1.8, 0.72, "人工新增建筑差异"
    if "human_diff_deleted" in layer:
        return "#E11D48", "#FECDD3", 1.8, 0.58, "人工删除建筑清空区"
    if "pareto_frontier_building" in layer:
        return "#0071E3", "#BFDBFE", 1.5, 0.74, "帕累托前沿推荐体块"
    if "boundary" in layer or "redline" in layer or "scope" in layer:
        return "#E11D48", "none", 2.0, 1.0, "研究范围 / 红线"
    if "fire_rescue_pad" in layer:
        if status == "blocked" or severity == "blocked":
            return "#DC2626", "#FECACA", 1.9, 0.78, "消防登高场地超限"
        if status == "insufficient_data":
            return "#CA7000", "#FDE68A", 1.6, 0.65, "消防登高场地待核验"
        return "#059669", "#A7F3D0", 1.6, 0.68, "消防登高操作场地（合规）"
    if (
        "slant_plane_breach" in layer
        or "protected_lock_collision" in layer
        or "landuse_incompatibility" in layer
    ):
        return "#DC2626", "#FCA5A5", 1.9, 0.78, "法定退线 / 保护锁 / 用地冲突"
    if "hazard_zone_intrusion" in layer:
        return "#DC2626", "#FCA5A5", 1.9, 0.78, "灾害红线侵占区"
    if "flood_inundation" in layer or "geohazard" in layer or "steep_slope" in layer:
        return "#EA580C", "#FED7AA", 1.3, 0.45, "自然灾害风险区"
    if "far_transfer_sending" in layer:
        return "#D97706", "#FDE68A", 1.4, 0.62, "容积率转出地块"
    if "far_transfer_receiving" in layer:
        return "#2563EB", "#93C5FD", 1.4, 0.65, "容积率受让地块"
    if "far_transfer_arc" in layer:
        return "#06B6D4", "#A5F3FC", 2.0, 0.90, "容量转移流向"
    if "parcel_deducted_strip" in layer:
        return "#D97706", "#FDE68A", 1.5, 0.65, "地块拓宽扣减带"
    if "road_widening_strip" in layer:
        return "#EA580C", "#FED7AA", 1.6, 0.72, "道路拓宽占用带"
    if "internal_branch_road" in layer:
        return "#F59E0B", "#FEF3C7", 1.5, 0.75, "地块内部支路"
    if "cut_zone" in layer:
        return "#B45309", "#FDE68A", 1.2, 0.60, "场地挖方区"
    if "fill_zone" in layer:
        return "#2563EB", "#BFDBFE", 1.2, 0.60, "场地填方区"
    if "high_retaining_wall" in layer or "steep_road_violation" in layer or "nimby_buffer_conflict" in layer:
        return "#DC2626", "#FCA5A5", 1.9, 0.80, "工程限值/邻避冲突"
    if "inundation_hotspot" in layer:
        if severity in ("high", "blocked") or status == "blocked":
            return "#BE123C", "#FDA4AF", 1.6, 0.74, "高风险内涝积水点"
        return "#0284C7", "#7DD3FC", 1.4, 0.65, "内涝积水风险区"
    if "runoff_flow_path" in layer:
        return "#0284C7", "#BAE6FD", 1.6, 0.88, "地表径流汇流路径"
    if "fai_wind_cell" in layer:
        tier = str(props.get("tier") or "").lower()
        if tier == "wind_blocking":
            return "#DC2626", "#FCA5A5", 0.9, 0.62, "滞风阻挡网格 (FAI>0.5)"
        if tier == "moderate":
            return "#D97706", "#FDE68A", 0.8, 0.50, "中等通风网格 (0.35-0.5)"
        return "#15803D", "#BBF7D0", 0.7, 0.42, "畅通通风网格 (FAI≤0.35)"
    if "ventilation_corridor" in layer:
        return "#0EA5E9", "#BAE6FD", 2.2, 0.92, "主导风通风廊道"
    if "basement_envelope" in layer:
        return "#0F766E", "#99F6E4", 1.4, 0.55, "地下车库净包络"
    if "over_slab_green_zone" in layer:
        return "#0D9488", "#A7F3D0", 1.1, 0.52, "顶板覆土折算绿地"
    if "natural_soil_zone" in layer:
        return "#15803D", "#86EFAC", 1.1, 0.55, "自然实土绿地"
    if "tod_concourse" in layer:
        return "#7C3AED", "#DDD6FE", 1.8, 0.82, "TOD 地下连通道"
    if "transit_isochrone" in layer:
        thresh_raw = props.get("threshold_min")
        try:
            thresh_val = float(thresh_raw) if thresh_raw is not None else 45.0
        except (TypeError, ValueError):
            thresh_val = 45.0
        if thresh_val <= 15.0:
            return "#0284C7", "#7DD3FC", 1.5, 0.55, "15 分钟公交等时圈"
        if thresh_val <= 30.0:
            return "#0EA5E9", "#BAE6FD", 1.3, 0.42, "30 分钟公交等时圈"
        return "#38BDF8", "#E0F2FE", 1.1, 0.32, "45 分钟公交等时圈"
    if "transit_stop" in layer:
        mode = str(props.get("mode") or "").lower()
        if mode == "rail":
            return "#4F46E5", "#C7D2FE", 1.6, 0.95, "轨道交通站点"
        if mode == "brt":
            return "#0891B2", "#A5F3FC", 1.4, 0.90, "BRT 快速公交站"
        return "#475569", "#CBD5E1", 1.2, 0.85, "常规公交站点"
    if "e2sfca_deficit" in layer:
        return "#EA580C", "#FED7AA", 1.6, 0.65, "公服供需缺口地块"
    if "facility_overloaded" in layer:
        return "#DC2626", "#FCA5A5", 1.9, 0.85, "超负荷公服设施"
    if "facility_adequate" in layer:
        return "#16A34A", "#BBF7D0", 1.4, 0.78, "容量充足公服设施"
    if "vitality_tidal_zone" in layer:
        typ = str(props.get("typology") or "").lower()
        if typ == "balanced_all_day":
            return "#16A34A", "#BBF7D0", 1.3, 0.58, "全天候均衡活力区"
        if typ == "daytime_cbd_hollow_night":
            return "#DC2626", "#FCA5A5", 1.6, 0.65, "白昼CBD·夜间空城"
        if typ == "dormitory_tidal_outflow":
            return "#D97706", "#FDE68A", 1.4, 0.60, "睡城潮汐外流区"
        if typ == "chronically_inactive":
            return "#64748B", "#E2E8F0", 1.2, 0.50, "全天低活力区"
        return "#7C3AED", "#DDD6FE", 1.2, 0.52, "昼夜活力过渡混合区"
    if "epoch_persisted" in layer:
        return "#059669", "#A7F3D0", 1.3, 0.72, "历史存留肌理建筑"
    if "epoch_modified" in layer:
        return "#D97706", "#FDE68A", 1.3, 0.70, "改扩建肌理建筑"
    if "epoch_demolished" in layer:
        return "#DC2626", "#FCA5A5", 1.5, 0.68, "历史已拆除肌理"
    if "epoch_newly_built" in layer:
        return "#2563EB", "#93C5FD", 1.3, 0.72, "后期新建建筑"
    if (
        "fire" in layer
        or "conflict" in layer
        or status == "blocked"
        or severity == "blocked"
        or "violation" in layer
        or op == "discuss_removal"
    ):
        return "#DC2626", "#FCA5A5", 1.8, 0.72, "冲突 / 超限告警"
    if status == "insufficient_data" or op == "needs_verification":
        return "#CA7000", "#FDE68A", 1.5, 0.62, "数据不足 / 待核验"
    if "shadow" in layer or "sunlight" in layer:
        return "#334155", "#CBD5E1", 0.7, 0.34, "日照阴影区"
    if "green" in layer or "park" in layer or "ecological" in layer or "sponge" in layer or status == "ok":
        return "#15803D", "#86EFAC", 1.1, 0.55, "生态 / 达标要素"
    if "farmland" in layer:
        return "#B45309", "#FDE68A", 1.2, 0.50, "永久基本农田"
    if "massing_volume" in layer:
        return "#0071E3", "#BFDBFE", 1.3, 0.74, "拟建 / 体块方案"
    if "massing" in layer or "proposed" in layer or props.get("height_m"):
        if str(props.get("role") or "").lower() == "context" or props.get("baseline"):
            return "#64748B", "#CBD5E1", 0.7, 0.55, "现状周边建筑"
        return "#1D4ED8", "#60A5FA", 1.1, 0.78, "拟建 / 体块方案"
    if "corridor" in layer or "walk" in layer or "road" in layer or "syntax" in layer:
        return "#0284C7", "#BAE6FD", 1.6, 0.85, "路网 / 步行通廊"
    return default_accent, "#93C5FD", 1.1, 0.48, "分析图层要素"


def _render_spatial_figure(
    *,
    features: list[dict[str, Any]],
    title: str,
    subtitle: str,
    metrics: dict[str, Any],
    accent: str,
    receipt_id: str | None,
    project_id: str,
    origin: str = "ai",
) -> tuple[bytes, bytes, int, int, str]:
    parsed: list[tuple[Any, dict[str, Any]]] = []
    anchor_geom = None
    for feat in features:
        try:
            g = force_2d(shape(feat["geometry"]))
            if not g.is_empty and not g.is_valid:
                g = make_valid(g)
        except Exception:
            continue
        if g.is_empty:
            continue
        props = feat.get("properties") if isinstance(feat.get("properties"), dict) else {}
        parsed.append((g, props))
        if anchor_geom is None:
            anchor_geom = g

    if not parsed or anchor_geom is None:
        return _render_chart_figure(
            title=title,
            subtitle=subtitle,
            metrics=metrics,
            accent=accent,
            receipt_id=receipt_id,
            project_id=project_id,
            origin=origin,
        )

    # Project into local metric plane anchored at a simple Point centroid so complex grid polygons
    # never trip anchor validity checks or mix incompatible CRS coordinates on fallback.
    anchor_pt = anchor_geom.centroid
    plane = spatial._plane("EPSG:4326", anchor_pt)
    crs_label = str(getattr(plane, "dst", None) or getattr(plane, "crs", None) or "CGCS2000 Local Metric")
    to_plane_dst = Transformer.from_crs("EPSG:4326", plane.dst, always_xy=True).transform

    projected: list[tuple[Any, dict[str, Any]]] = []
    minx = miny = float("inf")
    maxx = maxy = float("-inf")
    for g, props in parsed:
        try:
            pg = plane.project(g)
        except Exception:
            try:
                pg = shapely_transform(to_plane_dst, g)
                if not pg.is_empty and not pg.is_valid:
                    pg = make_valid(pg)
            except Exception:
                continue
        if pg is None or pg.is_empty:
            continue
        b = pg.bounds
        if all(math.isfinite(x) for x in b):
            minx, miny = min(minx, b[0]), min(miny, b[1])
            maxx, maxy = max(maxx, b[2]), max(maxy, b[3])
            projected.append((pg, props))

    if not projected or not math.isfinite(minx):
        return _render_chart_figure(
            title=title,
            subtitle=subtitle,
            metrics=metrics,
            accent=accent,
            receipt_id=receipt_id,
            project_id=project_id,
            origin=origin,
        )

    width_px, height_px, dpi = 1800, 1125, 300
    fig = Figure(figsize=(width_px / dpi, height_px / dpi), dpi=dpi, facecolor="#F5F5F7")
    FigureCanvasAgg(fig)
    gs = fig.add_gridspec(1, 2, width_ratios=[2.55, 1.0], wspace=0.04, left=0.03, right=0.97, top=0.87, bottom=0.08)
    ax = fig.add_subplot(gs[0, 0])
    ax_info = fig.add_subplot(gs[0, 1])

    # Top title bar
    fig.text(0.03, 0.945, title, fontsize=11.5, fontweight="bold", color="#1D1D1F", va="top")
    sub_line = subtitle or f"工程：{project_id} · 坐标系：{crs_label}"
    fig.text(0.03, 0.905, sub_line[:110], fontsize=6.5, color="#6E6E73", va="top")

    # Map panel styling
    ax.set_facecolor("#FFFFFF")
    ax.set_aspect("equal", adjustable="box")
    for spine in ax.spines.values():
        spine.set_edgecolor("#D2D2D7")
        spine.set_linewidth(0.8)
    ax.set_xticks([])
    ax.set_yticks([])

    span_x = max(25.0, maxx - minx)
    span_y = max(25.0, maxy - miny)
    pad_x = span_x * 0.08
    pad_y = span_y * 0.08
    ax.set_xlim(minx - pad_x, maxx + pad_x)
    ax.set_ylim(miny - pad_y, maxy + pad_y)

    # Sort draw order: shadows -> context -> generic -> proposed -> boundaries -> conflicts
    def _zorder(props: dict[str, Any]) -> int:
        layer = str(props.get("layer") or props.get("kind") or "").lower()
        if "shadow" in layer:
            return 1
        if str(props.get("role") or "").lower() == "context" or props.get("baseline"):
            return 2
        if "massing" in layer or "proposed" in layer:
            return 4
        if "boundary" in layer or "redline" in layer:
            return 5
        if "fire" in layer or "conflict" in layer or str(props.get("status") or "").lower() == "blocked":
            return 6
        return 3

    legend_entries: dict[str, tuple[str, str]] = {}
    for pg, props in sorted(projected, key=lambda item: _zorder(item[1])):
        edge, face, lw, alpha, label = _semantic_style(props, accent)
        legend_entries.setdefault(label, (edge, face))
        z = _zorder(props)

        def _plot(geom_part: Any) -> None:
            gt = geom_part.geom_type
            if gt == "Polygon":
                coords = list(geom_part.exterior.coords)
                if len(coords) >= 3:
                    ax.add_patch(
                        MplPolygon(
                            coords,
                            closed=True,
                            facecolor=face,
                            edgecolor=edge,
                            linewidth=lw * 0.65,
                            alpha=alpha,
                            zorder=z,
                        )
                    )
            elif gt == "LineString":
                xs, ys = zip(*geom_part.coords)
                ax.plot(xs, ys, color=edge, linewidth=max(0.9, lw * 0.7), alpha=min(1.0, alpha + 0.1), zorder=z)
            elif gt == "Point":
                ax.scatter([geom_part.x], [geom_part.y], c=edge, s=16, zorder=z + 2)
            elif hasattr(geom_part, "geoms"):
                for sub_g in geom_part.geoms:
                    _plot(sub_g)

        _plot(pg)

    # Crisp north arrow (top-right inside map)
    ax.annotate(
        "N",
        xy=(0.955, 0.945),
        xytext=(0.955, 0.855),
        xycoords="axes fraction",
        textcoords="axes fraction",
        ha="center",
        va="center",
        fontsize=7.0,
        fontweight="bold",
        color="#1D1D1F",
        arrowprops={"arrowstyle": "-|>", "color": "#1D1D1F", "lw": 1.1},
        zorder=10,
    )

    # Metric scale bar (bottom-left inside map)
    scale_m = _nice_scale_m(span_x)
    x0_lim, x1_lim = ax.get_xlim()
    y0_lim, y1_lim = ax.get_ylim()
    bar_x0 = x0_lim + (x1_lim - x0_lim) * 0.04
    bar_y0 = y0_lim + (y1_lim - y0_lim) * 0.055
    ax.plot([bar_x0, bar_x0 + scale_m], [bar_y0, bar_y0], color="#1D1D1F", linewidth=1.8, zorder=10)
    tick_h = (y1_lim - y0_lim) * 0.012
    ax.plot([bar_x0, bar_x0], [bar_y0 - tick_h, bar_y0 + tick_h], color="#1D1D1F", linewidth=1.2, zorder=10)
    ax.plot([bar_x0 + scale_m, bar_x0 + scale_m], [bar_y0 - tick_h, bar_y0 + tick_h], color="#1D1D1F", linewidth=1.2, zorder=10)
    scale_label = f"{int(scale_m)} m" if scale_m < 1000 else f"{scale_m / 1000:.1f} km"
    ax.text(
        bar_x0 + scale_m / 2.0,
        bar_y0 + (y1_lim - y0_lim) * 0.022,
        scale_label,
        ha="center",
        va="bottom",
        fontsize=6.0,
        fontweight="bold",
        color="#1D1D1F",
        bbox={"facecolor": "#FFFFFF", "edgecolor": "none", "alpha": 0.78, "pad": 1.0},
        zorder=10,
    )

    # Right sidebar: Legend + Real Measured Metrics Card
    ax_info.set_facecolor("#FFFFFF")
    for spine in ax_info.spines.values():
        spine.set_edgecolor("#D2D2D7")
        spine.set_linewidth(0.8)
    ax_info.set_xlim(0, 1)
    ax_info.set_ylim(0, 1)
    ax_info.set_xticks([])
    ax_info.set_yticks([])

    y_cur = 0.94
    ax_info.text(0.07, y_cur, "图例与实测回执", fontsize=8.0, fontweight="bold", color="#1D1D1F", va="top")
    y_cur -= 0.055

    for label, (edge, face) in list(legend_entries.items())[:6]:
        fill = face if face != "none" else "#FFFFFF"
        ax_info.add_patch(
            FancyBboxPatch(
                (0.07, y_cur - 0.028),
                0.08,
                0.032,
                boxstyle="round,pad=0.004",
                facecolor=fill,
                edgecolor=edge,
                linewidth=1.0,
            )
        )
        ax_info.text(0.18, y_cur - 0.012, label, fontsize=6.0, color="#3A3A3C", va="center")
        y_cur -= 0.052

    y_cur -= 0.025
    ax_info.plot([0.07, 0.93], [y_cur + 0.012, y_cur + 0.012], color="#E5E5EA", linewidth=0.8)
    ax_info.text(0.07, y_cur - 0.01, "关键定量指标", fontsize=7.5, fontweight="bold", color="#1D1D1F", va="top")
    y_cur -= 0.06

    metric_items = list(metrics.items())[:9]
    if not metric_items:
        ax_info.text(0.07, y_cur, "图面要素数", fontsize=5.8, color="#6E6E73", va="top")
        ax_info.text(0.93, y_cur, f"{len(projected)}", fontsize=6.5, fontweight="bold", color="#1D1D1F", ha="right", va="top")
    else:
        for mk, mv in metric_items:
            if y_cur < 0.08:
                break
            m_lbl, m_val = _fmt_metric_entry(mk, mv)
            ax_info.text(0.07, y_cur, m_lbl[:16], fontsize=5.8, color="#6E6E73", va="top")
            val_color = "#DC2626" if "超限" in m_val or "冲突" in m_val else ("#15803D" if "通过" in m_val else "#1D1D1F")
            ax_info.text(0.93, y_cur, m_val, fontsize=6.3, fontweight="bold", color=val_color, ha="right", va="top")
            y_cur -= 0.068

    # Compliance & receipt footer
    short_mark = GB45438_HUMAN_SHORT if origin == "human" else GB45438_EXPLICIT_SHORT
    rcpt_part = f" · 回执 {receipt_id}" if receipt_id else ""
    fig.text(
        0.03,
        0.025,
        f"UltimateDESIGN 过程分析图 · {short_mark}{rcpt_part}",
        fontsize=5.5,
        color="#86868B",
        va="bottom",
    )

    png_buf = BytesIO()
    fig.savefig(png_buf, format="png", dpi=dpi)
    svg_buf = BytesIO()
    fig.savefig(svg_buf, format="svg")
    fig.clear()

    raw_png = png_buf.getvalue()
    gb_meta = build_gb45438_metadata(
        origin=origin,
        content_type="image",
        content_bytes=raw_png,
        project_id=project_id,
    )
    png_stamped = stamp_png_gb45438(raw_png, gb_meta)
    return png_stamped, svg_buf.getvalue(), width_px, height_px, crs_label


def _render_chart_figure(
    *,
    title: str,
    subtitle: str,
    metrics: dict[str, Any],
    accent: str,
    receipt_id: str | None,
    project_id: str,
    origin: str = "ai",
) -> tuple[bytes, bytes, int, int, str]:
    width_px, height_px, dpi = 1800, 1050, 300
    fig = Figure(figsize=(width_px / dpi, height_px / dpi), dpi=dpi, facecolor="#F5F5F7")
    FigureCanvasAgg(fig)

    fig.text(0.04, 0.94, title, fontsize=11.5, fontweight="bold", color="#1D1D1F", va="top")
    fig.text(0.04, 0.895, (subtitle or f"工程：{project_id} · 确定性定量计算结果")[:110], fontsize=6.5, color="#6E6E73", va="top")

    numeric_items: list[tuple[str, float]] = []
    for k, v in metrics.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
            lbl, _ = _fmt_metric_entry(k, v)
            numeric_items.append((lbl, float(v)))

    if len(numeric_items) >= 2:
        gs = fig.add_gridspec(1, 2, width_ratios=[1.35, 1.0], wspace=0.14, left=0.16, right=0.96, top=0.82, bottom=0.12)
        ax_bar = fig.add_subplot(gs[0, 0])
        ax_card = fig.add_subplot(gs[0, 1])

        top_items = numeric_items[:8]
        labels = [it[0] for it in top_items][::-1]
        vals = [it[1] for it in top_items][::-1]
        ax_bar.set_facecolor("#FFFFFF")
        for sp_name, sp in ax_bar.spines.items():
            if sp_name in ("top", "right"):
                sp.set_visible(False)
            else:
                sp.set_edgecolor("#D2D2D7")
        bars = ax_bar.barh(labels, vals, color=accent, alpha=0.85, height=0.56)
        ax_bar.tick_params(axis="both", labelsize=6.2, colors="#3A3A3C")
        ax_bar.grid(axis="x", linestyle="--", linewidth=0.5, color="#E5E5EA", alpha=0.8)
        ax_bar.set_axisbelow(True)
        for bar, val in zip(bars, vals):
            txt = f"{val:,.1f}" if abs(val) >= 100 else f"{val:.2f}"
            ax_bar.text(
                bar.get_width(),
                bar.get_y() + bar.get_height() / 2.0,
                f"  {txt}",
                va="center",
                ha="left",
                fontsize=5.8,
                fontweight="bold",
                color="#1D1D1F",
            )
    else:
        ax_card = fig.add_axes([0.04, 0.12, 0.92, 0.72])

    ax_card.set_facecolor("#FFFFFF")
    for sp in ax_card.spines.values():
        sp.set_edgecolor("#D2D2D7")
        sp.set_linewidth(0.8)
    ax_card.set_xlim(0, 1)
    ax_card.set_ylim(0, 1)
    ax_card.set_xticks([])
    ax_card.set_yticks([])

    ax_card.text(0.06, 0.93, "实测指标回执摘要", fontsize=8.0, fontweight="bold", color="#1D1D1F", va="top")
    y_cur = 0.84
    entries = list(metrics.items())[:10]
    if not entries:
        ax_card.text(0.06, y_cur, "本次工具运行已完成，暂无可绘图定量指标。", fontsize=6.5, color="#6E6E73", va="top")
    else:
        for mk, mv in entries:
            if y_cur < 0.08:
                break
            m_lbl, m_val = _fmt_metric_entry(mk, mv)
            ax_card.text(0.06, y_cur, m_lbl[:22], fontsize=6.2, color="#6E6E73", va="top")
            val_color = "#DC2626" if "超限" in m_val or "冲突" in m_val else ("#15803D" if "通过" in m_val else "#1D1D1F")
            ax_card.text(0.94, y_cur, m_val, fontsize=6.6, fontweight="bold", color=val_color, ha="right", va="top")
            ax_card.plot([0.06, 0.94], [y_cur - 0.052, y_cur - 0.052], color="#F2F2F7", linewidth=0.7)
            y_cur -= 0.076

    short_mark = GB45438_HUMAN_SHORT if origin == "human" else GB45438_EXPLICIT_SHORT
    rcpt_part = f" · 回执 {receipt_id}" if receipt_id else ""
    fig.text(
        0.04,
        0.03,
        f"UltimateDESIGN 过程分析图表 · {short_mark}{rcpt_part}",
        fontsize=5.5,
        color="#86868B",
        va="bottom",
    )

    png_buf = BytesIO()
    fig.savefig(png_buf, format="png", dpi=dpi)
    svg_buf = BytesIO()
    fig.savefig(svg_buf, format="svg")
    fig.clear()

    raw_png = png_buf.getvalue()
    gb_meta = build_gb45438_metadata(
        origin=origin,
        content_type="image",
        content_bytes=raw_png,
        project_id=project_id,
    )
    png_stamped = stamp_png_gb45438(raw_png, gb_meta)
    return png_stamped, svg_buf.getvalue(), width_px, height_px, "CHART"


def render_tool_figure_pair(
    *,
    tool_name: str,
    raw_result: dict[str, Any],
    overlay_geojson: dict[str, Any] | None = None,
    project_id: str = "",
    title_override: str | None = None,
    subtitle_override: str | None = None,
    receipt_id: str | None = None,
    origin: str = "ai",
) -> tuple[bytes, bytes, int, int, str, dict[str, Any]]:
    """Render both 300 DPI PNG and vector SVG for a visual/analytical planning tool result."""
    spec = VISUAL_TOOL_SPECS.get(tool_name, (title_override or tool_name, "chart", "#0071E3"))
    title = (title_override or spec[0]).strip()
    accent = spec[2]
    features = _collect_features(raw_result, overlay_geojson)
    metrics = _extract_flat_metrics(raw_result)
    status = str(raw_result.get("status") or "ok")
    subtitle = (
        subtitle_override
        or f"工具：{tool_name} · 状态：{status} · 工程：{project_id}"
    )

    with _MPL_RENDER_LOCK:
        if features:
            png_b, svg_b, w, h, crs_label = _render_spatial_figure(
                features=features,
                title=title,
                subtitle=subtitle,
                metrics=metrics,
                accent=accent,
                receipt_id=receipt_id,
                project_id=project_id,
                origin=origin,
            )
        else:
            png_b, svg_b, w, h, crs_label = _render_chart_figure(
                title=title,
                subtitle=subtitle,
                metrics=metrics,
                accent=accent,
                receipt_id=receipt_id,
                project_id=project_id,
                origin=origin,
            )
    return png_b, svg_b, w, h, crs_label, metrics


def maybe_record_tool_figure(
    *,
    project_dir: Path | str | None,
    project_id: str | None,
    tool_name: str,
    raw_result: dict[str, Any] | None,
    overlay_geojson: dict[str, Any] | None = None,
    receipt_id: str | None = None,
    title_override: str | None = None,
    subtitle_override: str | None = None,
    origin: str = "ai",
    precompiled_png_bytes: bytes | None = None,
    precompiled_svg_bytes: bytes | None = None,
    crs_label_override: str | None = None,
) -> dict[str, Any] | None:
    """Fail-safe hook: renders & persists a 300 DPI PNG + SVG figure for visual planning tools.

    Supports direct passthrough of precompiled 300 DPI PNG + SVG bytes (e.g. L6-E cartography
    compilers) without re-rendering via matplotlib. Silently skips non-visual metadata tools,
    error/insufficient_data responses, and width-mismatched sections, and never raises onto callers.
    """
    if not project_dir or not project_id or not isinstance(raw_result, dict):
        return None
    if tool_name not in VISUAL_TOOL_SPECS:
        return None
    status = str(raw_result.get("status") or "ok").strip().lower()
    reason_code = str(raw_result.get("reason_code") or "").strip().upper()
    if status in ("error", "denied", "waiting_approval", "insufficient_data"):
        return None
    if reason_code == "SECTION_WIDTH_MISMATCH" or (
        tool_name == "compile_street_cross_section" and status == "blocked"
    ):
        return None

    # Deduplication guard: when a tool handler already registered a precompiled figure and
    # attached `raw_result["figure"]`, avoid duplicate fallback rendering in ToolExecutionPipeline.
    existing_fig = raw_result.get("figure")
    if (
        precompiled_png_bytes is None
        and isinstance(existing_fig, dict)
        and existing_fig.get("figure_id")
    ):
        return existing_fig

    try:
        spec = VISUAL_TOOL_SPECS[tool_name]
        if precompiled_png_bytes is not None and len(precompiled_png_bytes) >= 24:
            with Image.open(BytesIO(precompiled_png_bytes)) as im:
                w, h = im.size
            png_b = precompiled_png_bytes
            svg_b = precompiled_svg_bytes if (precompiled_svg_bytes and len(precompiled_svg_bytes) > 20) else None
            metrics = _extract_flat_metrics(raw_result)
            crs_raw = crs_label_override or raw_result.get("analysis_crs") or "CARTOGRAPHY"
            crs_label = str(crs_raw).strip()[:48] if crs_raw else "CARTOGRAPHY"
        else:
            png_b, svg_b, w, h, crs_label, metrics = render_tool_figure_pair(
                tool_name=tool_name,
                raw_result=raw_result,
                overlay_geojson=overlay_geojson,
                project_id=str(project_id),
                title_override=title_override,
                subtitle_override=subtitle_override,
                receipt_id=receipt_id or raw_result.get("receipt_id"),
                origin=origin,
            )
        store = FigureGalleryStore(project_dir, str(project_id))
        return store.register_figure(
            source_tool=tool_name,
            category=spec[1],
            title=title_override or spec[0],
            subtitle=subtitle_override or f"状态：{status}",
            receipt_id=str(receipt_id or raw_result.get("receipt_id") or "") or None,
            png_bytes=png_b,
            svg_bytes=svg_b,
            width_px=int(w),
            height_px=int(h),
            crs=crs_label,
            metrics=metrics,
        )
    except Exception as exc:
        logger.warning("Auto-figure generation skipped for tool=%s: %s", tool_name, exc)
        return None


def ingest_canvas_snapshot(
    *,
    project_dir: Path | str,
    project_id: str,
    image_data_url: str,
    title: str = "三维地图视口快照",
    subtitle: str = "",
    camera: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate and store a live MapLibre 3D canvas PNG snapshot inside the Figure Gallery."""
    raw = str(image_data_url or "").strip()
    prefix = "data:image/png;base64,"
    if not raw.lower().startswith(prefix):
        raise StoreError("INVALID_CANVAS_PNG_DATA_URL", status_code=400)
    b64_part = raw[len(prefix):]
    try:
        png_bytes = base64.b64decode(b64_part, validate=True)
    except Exception as exc:
        raise StoreError("INVALID_BASE64_PNG", status_code=400) from exc

    if len(png_bytes) < 64 or len(png_bytes) > MAX_CANVAS_SNAPSHOT_BYTES:
        raise StoreError("CANVAS_PNG_SIZE_OUT_OF_RANGE", status_code=413)

    try:
        with Image.open(BytesIO(png_bytes)) as im:
            if (im.format or "").upper() != "PNG":
                raise StoreError("NOT_A_PNG_IMAGE", status_code=400)
            w, h = im.size
    except StoreError:
        raise
    except Exception as exc:
        raise StoreError("CORRUPT_PNG_IMAGE", status_code=400) from exc

    gb_meta = build_gb45438_metadata(
        origin="human",
        content_type="image",
        content_bytes=png_bytes,
        project_id=project_id,
    )
    stamped = stamp_png_gb45438(png_bytes, gb_meta)
    metrics: dict[str, Any] = {}
    if isinstance(camera, dict):
        for k in ("zoom", "pitch", "bearing"):
            v = camera.get(k)
            if isinstance(v, (int, float)) and math.isfinite(float(v)):
                metrics[k] = round(float(v), 2)

    store = FigureGalleryStore(project_dir, project_id)
    return store.register_figure(
        source_tool="map_canvas_snapshot",
        category="canvas_snapshot",
        title=str(title or "三维地图视口快照").strip()[:120],
        subtitle=str(subtitle or f"{w}×{h} 三维画布快照").strip()[:240],
        receipt_id=None,
        png_bytes=stamped,
        svg_bytes=None,
        width_px=w,
        height_px=h,
        crs="MapLibre-3D",
        metrics=metrics,
    )
