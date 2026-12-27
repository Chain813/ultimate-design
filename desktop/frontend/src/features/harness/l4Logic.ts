import type { GeoJsonFeature, GeoJsonFeatureCollection } from "../../types/api";
import type {
  BuildingSensitivity,
  DistrictFabricResponse,
  DuplicateHouseholdItem,
  GlobalRegulationEvaluateResponse,
  OffsiteSunlightRow,
  PlanningConditionsRecord,
  PlanningSolverStatus,
  RedlineCheckItem,
  RuralVillageResponse,
  StandardSolarDay,
  SunlightBuildingInput,
  SunlightFireResponse,
  ThreeLinesResponse,
  VillageCategory,
} from "./planningClient.ts";
import type {
  CapacityTransferResponse,
  FetchParcelOwnershipOptions,
  NetworkSubdivisionResponse,
  OwnershipClass,
  RelocationRiskTier,
  RuralConsolidationResponse,
} from "./districtClient.ts";
import type {
  UndergroundSpaceResponse,
  VentilationTier,
} from "./engineeringClient.ts";
import type { S4ParcelItem } from "./s4Client.ts";
import { parseOptionalNumber } from "./sp2Logic.ts";
import type { HarnessWorkspaceState, WorkstationSection } from "./workspaceState.ts";

export type ProviderMode = "auto" | "deepseek" | "urbandraw_relay" | "ollama_local";
export type PlanningSolverTab =
  | "sunlight_fire"
  | "three_lines"
  | "district_fabric"
  | "rural_village"
  | "global_regulations"
  | "district_renewal"
  | "engineering_fields";

export const PROVIDER_MODE_LABELS: Record<ProviderMode, string> = {
  auto: "自动路由（依课程/设置）",
  deepseek: "DeepSeek 直连",
  urbandraw_relay: "UrbanDraw 云端中继",
  ollama_local: "本地 Ollama（离线）",
};

export const PIPELINE_LABELS: Record<string, string> = {
  urban_renewal_full: "城市更新全流程编排",
  parcel_massing_compliance: "地块体块与规范校核",
  rural_village_plan: "多规合一村庄规划",
};

export const VILLAGE_CATEGORY_LABELS: Record<VillageCategory, string> = {
  jiju_tisheng: "集聚提升类",
  chengjiao_ronghe: "城郊融合类",
  tese_baohu: "特色保护类",
  banqian_chebing: "搬迁撤并类",
};

export const VILLAGE_CATEGORY_RULES: Record<VillageCategory, string> = {
  jiju_tisheng: "在村庄建设边界内集约布局，严守宅基地上限与耕地占补平衡。",
  chengjiao_ronghe: "强化与城镇开发边界衔接，统筹城乡基础设施与集体经营性建设用地。",
  tese_baohu: "严格保护历史文化风貌与传统建筑（建议限高 ≤10m，严禁大拆大建）。",
  banqian_chebing: "禁止新增永久宅基地扩建，严控非必要新增建设用地投入。",
};

export const RURAL_FACILITY_CHECKLIST_ITEMS: Array<[string, string]> = [
  ["village_clinic", "村卫生室/基层医疗点"],
  ["elderly_daycare", "农村幸福院/日间照料中心"],
  ["cultural_square", "党群服务中心/文化活动广场"],
  ["sewage_treatment", "生活污水处理设施与管网"],
  ["waste_sorting_station", "生活垃圾分类收集转运点"],
  ["drinking_water_safe", "农村安全饮水工程保障"],
];

export function formatDuplicateHouseholds(items: Array<DuplicateHouseholdItem | string> | undefined | null): string {
  if (!Array.isArray(items) || items.length === 0) return "";
  return items
    .map((entry) => {
      if (typeof entry === "string") return entry;
      if (!entry || typeof entry !== "object") return "";
      const id = String(entry.household_id || "").trim();
      const count = typeof entry.count === "number" && Number.isFinite(entry.count) ? `${entry.count}宗` : "";
      const hs = Array.isArray(entry.homestead_ids) && entry.homestead_ids.length > 0
        ? `(${entry.homestead_ids.join("/")})`
        : "";
      return [id, count, hs].filter(Boolean).join(" ");
    })
    .filter(Boolean)
    .join("、");
}

export const PLANNING_SOLVER_TABS: Array<[PlanningSolverTab, string]> = [
  ["sunlight_fire", "日照与消防"],
  ["three_lines", "三区三线"],
  ["district_fabric", "多地块肌理"],
  ["rural_village", "乡村与村庄"],
  ["global_regulations", "全球法规与规划条件"],
  ["district_renewal", "片区统筹与更新算账"],
  ["engineering_fields", "竖向地下与市政物理场"],
];

export const OWNERSHIP_CLASS_LABELS: Record<OwnershipClass, string> = {
  state_owned_allocated: "国有划拨用地",
  state_owned_granted: "国有出让用地",
  collective_construction: "集体经营性建设用地",
  private_residential_strata: "私人区分所有住宅",
  public_institution: "行政/公益事业单位用地",
  mixed_unknown: "混合/权属待核实",
};

export const RELOCATION_RISK_META: Record<
  RelocationRiskTier,
  { tone: PlanningSolverStatus; label: string; badge: string }
> = {
  low: { tone: "ok", label: "低拆迁阻力", badge: "LOW_RISK" },
  medium: { tone: "insufficient_data", label: "中等协商难度", badge: "MEDIUM_RISK" },
  high: { tone: "insufficient_data", label: "高破碎度预警", badge: "HIGH_RISK" },
  critical_holdout_risk: { tone: "blocked", label: "高钉子户/阻断风险", badge: "CRITICAL_HOLDOUT_RISK" },
};

function addThousandsSeparators(numStr: string): string {
  const [intPart, decPart] = numStr.split(".");
  const grouped = intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return decPart !== undefined ? `${grouped}.${decPart}` : grouped;
}

export function formatEarthworkVolumeM3(
  val: number | null | undefined,
  missingLabel = "数据不足",
): string {
  if (typeof val !== "number" || !Number.isFinite(val)) return missingLabel;
  const normalized = Object.is(val, -0) || Math.abs(val) < 0.05 ? 0 : val;
  const sign = normalized < 0 ? "-" : "";
  const formatted = addThousandsSeparators(Math.abs(normalized).toFixed(1));
  return `${sign}${formatted} m³`;
}

export function soilCoverCreditBadge(
  depthM: number | null | undefined,
  credit?: number | null,
): { tone: PlanningSolverStatus; label: string; creditText: string } {
  const hasDepth = typeof depthM === "number" && Number.isFinite(depthM) && depthM >= 0;
  const hasCredit = typeof credit === "number" && Number.isFinite(credit) && credit >= 0;
  if (!hasDepth && !hasCredit) {
    return {
      tone: "insufficient_data",
      label: "覆土深度数据不足",
      creditText: "数据不足",
    };
  }
  const effCredit = hasCredit
    ? credit
    : (depthM as number) >= 3.0
    ? 1.0
    : (depthM as number) >= 1.5
    ? 0.7
    : (depthM as number) >= 0.6
    ? 0.5
    : 0.0;
  const pct = Math.round(effCredit * 100);
  const creditText = effCredit.toFixed(2);
  if (effCredit >= 1.0 - 1e-6) {
    return { tone: "ok", label: "全额折算 (100%)", creditText };
  }
  if (effCredit >= 0.7 - 1e-6) {
    return { tone: "ok", label: `深覆土折算 (${pct}%)`, creditText };
  }
  if (effCredit > 0) {
    return { tone: "insufficient_data", label: `浅覆土折算 (${pct}%)`, creditText };
  }
  return { tone: "blocked", label: "覆土不足 · 不计绿地 (0%)", creditText: "0.00" };
}

export function undergroundStatusSummary(
  res: UndergroundSpaceResponse | null | undefined,
): { tone: PlanningSolverStatus; label: string; detail: string } {
  if (!res) {
    return {
      tone: "insufficient_data",
      label: "尚未执行地下空间评估",
      detail: "填写实测总计容建面、覆土深度或停车配建指标后运行校核。",
    };
  }
  const overall = solverStatusTone(res.overall_status ?? res.status);
  const green = res.green_audit;
  const parking = res.parking_audit;

  if (overall === "blocked") {
    if (green?.status === "blocked") {
      const eff = formatL4Percent(green.effective_green_ratio_pct, false, 2);
      const tgt = formatL4Percent(green.target_min_green_ratio_pct, false, 2);
      const parts = [`覆土折算后有效绿地率 ${eff} 低于法定下限 ${tgt}`];
      if (typeof green.basement_shrink_m2_needed === "number" && Number.isFinite(green.basement_shrink_m2_needed)) {
        parts.push(`需缩减地下室突出面积 ${addThousandsSeparators(green.basement_shrink_m2_needed.toFixed(1))} m²`);
      }
      if (typeof green.min_soil_depth_m_needed === "number" && Number.isFinite(green.min_soil_depth_m_needed)) {
        parts.push(`或加厚覆土至 ≥${green.min_soil_depth_m_needed.toFixed(2)} m`);
      }
      return {
        tone: "blocked",
        label: "地下室侵蚀绿地率（阻断）",
        detail: `${parts.join("，")}。`,
      };
    }
    if (parking?.status === "blocked") {
      return {
        tone: "blocked",
        label: "地下车库层数或包络超限（阻断）",
        detail:
          parking.required_levels != null && parking.max_basement_levels != null
            ? `需开挖 B${parking.required_levels}，超出最大允许层数 B${parking.max_basement_levels}。`
            : `车库净包络面积无法满足配建停车需求（${parking.reason_code || res.reason_code}）。`,
      };
    }
    return {
      tone: "blocked",
      label: "地下空间存在规范阻断",
      detail: `校核未通过（${res.reason_code || "BLOCKED"}），请查看下方分项违规明细。`,
    };
  }

  if (overall === "insufficient_data") {
    const missing = Array.isArray(res.missing_inputs) && res.missing_inputs.length > 0
      ? `缺失输入：${res.missing_inputs.join("、")}`
      : `缺少关键输入（${res.reason_code || "INSUFFICIENT_DATA"}）`;
    return {
      tone: "insufficient_data",
      label: "地下空间评估数据不足",
      detail: `${missing}。系统已按 C3 诚实原则保留空值，未补造指标。`,
    };
  }

  const lvlTxt = parking?.required_levels != null ? `B${parking.required_levels}` : "—";
  const greenTxt = formatL4Percent(green?.effective_green_ratio_pct, false, 2);
  return {
    tone: "ok",
    label: "地下车库与覆土绿地均通过",
    detail: `建议地下车库 ${lvlTxt}，折算有效绿地率 ${greenTxt}，满足法定与工程约束。`,
  };
}

export function faiVentilationTierMeta(
  tier: VentilationTier | string | null | undefined,
  fai?: number | null,
): { tone: PlanningSolverStatus; label: string; badge: string } {
  let resolved = typeof tier === "string" ? tier.trim().toLowerCase() : "";
  if (resolved !== "smooth" && resolved !== "moderate" && resolved !== "wind_blocking") {
    if (typeof fai === "number" && Number.isFinite(fai)) {
      resolved = fai > 0.5 ? "wind_blocking" : fai > 0.35 ? "moderate" : "smooth";
    } else {
      resolved = "";
    }
  }
  if (resolved === "smooth") {
    return { tone: "ok", label: "通风顺畅 (λF ≤ 0.35)", badge: "SMOOTH" };
  }
  if (resolved === "moderate") {
    return { tone: "insufficient_data", label: "中等风阻 (0.35 < λF ≤ 0.50)", badge: "MODERATE" };
  }
  if (resolved === "wind_blocking") {
    return { tone: "blocked", label: "风墙阻断 (λF > 0.50)", badge: "WIND_BLOCKING" };
  }
  return { tone: "insufficient_data", label: "风场数据不足", badge: "INSUFFICIENT_DATA" };
}

export function formatUtilityLoad(
  value: number | null | undefined,
  unit: string,
  digits = 2,
): string {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return "数据不足（未实测）";
  }
  const normalized = Object.is(value, -0) ? 0 : Number(value.toFixed(digits));
  const formatted = addThousandsSeparators(String(normalized));
  return unit ? `${formatted} ${unit}` : formatted;
}

export function formatCnyCompact(
  val: number | null | undefined,
  missingLabel = "—",
): string {
  if (typeof val !== "number" || !Number.isFinite(val)) return missingLabel;
  if (val === 0) return "¥0";
  const sign = val < 0 ? "-" : "";
  const abs = Math.abs(val);
  if (abs >= 1e8) {
    return `${sign}¥${(abs / 1e8).toFixed(2)} 亿`;
  }
  if (abs >= 1e4) {
    return `${sign}¥${addThousandsSeparators((abs / 1e4).toFixed(1))} 万`;
  }
  return `${sign}¥${addThousandsSeparators(String(Math.round(abs)))}`;
}

export function formatBreakEvenFarStatus(
  breakEvenFar: number | null | undefined,
  lockedMaxFar: number | null | undefined,
  feasibleUnderLockedFar: boolean | null | undefined,
): { tone: PlanningSolverStatus; label: string; detail: string } {
  if (typeof breakEvenFar !== "number" || !Number.isFinite(breakEvenFar)) {
    return {
      tone: "insufficient_data",
      label: "盈亏平衡 FAR 数据不足",
      detail: "缺少有效经济参数或现金流解，无法测算盈亏平衡容积率。",
    };
  }
  const hasLocked = typeof lockedMaxFar === "number" && Number.isFinite(lockedMaxFar);
  const exceedsLocked = hasLocked && breakEvenFar > lockedMaxFar;
  if (feasibleUnderLockedFar === false || exceedsLocked) {
    return {
      tone: "blocked",
      label: "盈亏平衡 FAR 超出锁定上限",
      detail: hasLocked
        ? `盈亏平衡容积率 ${breakEvenFar.toFixed(2)} ＞ 法定锁定上限 ${lockedMaxFar.toFixed(2)}（缺口 +${Math.max(0, breakEvenFar - lockedMaxFar).toFixed(2)}），需财政补贴、降本或跨地块容量转移。`
        : `盈亏平衡容积率 ${breakEvenFar.toFixed(2)} 超出法定锁定上限，当前更新方案财务不可行。`,
    };
  }
  if (feasibleUnderLockedFar === true || (hasLocked && breakEvenFar <= lockedMaxFar)) {
    return {
      tone: "ok",
      label: "锁定容积率内可平衡",
      detail: hasLocked
        ? `盈亏平衡容积率 ${breakEvenFar.toFixed(2)} ≤ 法定锁定上限 ${lockedMaxFar.toFixed(2)}（余量 ${(lockedMaxFar - breakEvenFar).toFixed(2)}）。`
        : `盈亏平衡容积率 ${breakEvenFar.toFixed(2)} 位于法定可控范围内。`,
    };
  }
  return {
    tone: "insufficient_data",
    label: "未绑定法定上限",
    detail: `盈亏平衡容积率 ${breakEvenFar.toFixed(2)}（尚未设定或锁定法定最大容积率上限）。`,
  };
}

export const GLOBAL_SOLAR_DAY_OPTIONS: Array<[StandardSolarDay, string]> = [
  ["dahan", "大寒日 (北半球 1月20日)"],
  ["dongzhi", "冬至日 (北半球 12月21日)"],
  ["winter_solstice_south", "南半球冬至 (6月21日·正北向)"],
  ["equinox", "春/秋分日 (EN 17037 / BRE)"],
];

export const BUILDING_SENSITIVITY_LABELS: Record<BuildingSensitivity, string> = {
  residential: "住宅",
  special_sensitive: "托幼/医院/养老 (冬至3h)",
  commercial_exempt: "商业/办公 (豁免受照)",
};

const OFFSITE_VIOLATION_LABELS: Record<string, string> = {
  NEWLY_SUBSTANDARD: "新增跌破法定日照标准",
  WORSENED_EXISTING_SUBSTANDARD: "恶化既有不达标建筑日照",
  UNVERIFIED_IMPACTED_CONTEXT: "受新增阴影影响但现状用途未核实",
  drops_below_standard: "跌破法定日照标准",
  below_standard: "跌破法定日照标准",
  aggravates_existing_deficit: "加剧既有日照不足（违背不恶化底线）",
  worsened_existing_deficit: "加剧既有日照不足（违背不恶化底线）",
  existing_deficit_worsened: "加剧既有日照不足（违背不恶化底线）",
  unverified_use_requires_confirmation: "受遮挡客体建筑用途未核实",
  unverified_context_use: "受遮挡客体建筑用途未核实",
  special_sensitive_deficit: "特殊敏感建筑日照不达标",
};

export function formatOffsiteSunlightDelta(row: OffsiteSunlightRow): {
  summary: string;
  isBlocked: boolean;
  unverifiedBadge: string | null;
  violationLabel: string | null;
} {
  const fmtHours = (v: number | null | undefined) =>
    typeof v === "number" && Number.isFinite(v) ? `${v.toFixed(2)}h` : "数据不足";
  const summary = `${fmtHours(row.baseline_hours)} → ${fmtHours(row.post_hours)}`;
  const isBlocked = row.status === "blocked";
  const unverifiedBadge = !row.use_verified ? "疑似住宅（待核）" : null;
  const rawViolation = typeof row.violation_type === "string" ? row.violation_type.trim() : "";
  const violationLabel = rawViolation
    ? OFFSITE_VIOLATION_LABELS[rawViolation] ?? rawViolation
    : null;
  return { summary, isBlocked, unverifiedBadge, violationLabel };
}

export function formatConditionsLockBadge(
  locked: PlanningConditionsRecord | null | undefined,
  draft: PlanningConditionsRecord | null | undefined,
): { tone: "ok" | "warn" | "neutral"; label: string } {
  if (locked) {
    return { tone: "ok", label: "已锁定生效" };
  }
  if (draft) {
    return { tone: "warn", label: "待人工审定草案" };
  }
  return { tone: "neutral", label: "未锁定" };
}

export function summarizeGlobalRegulations(
  res: GlobalRegulationEvaluateResponse | null | undefined,
): { total: number; ok: number; blocked: number; insufficient_data: number } {
  const ops = Array.isArray(res?.operator_results) ? res.operator_results : [];
  const s = res?.summary;
  const pick = (primaryVal: number | undefined, aliasVal: number | undefined, fallback: number): number => {
    if (typeof primaryVal === "number" && Number.isFinite(primaryVal)) return primaryVal;
    if (typeof aliasVal === "number" && Number.isFinite(aliasVal)) return aliasVal;
    return fallback;
  };
  const okFallback = ops.filter((op) => op.status === "ok").length;
  const blockedFallback = ops.filter((op) => op.status === "blocked").length;
  const insuffFallback = ops.filter((op) => op.status === "insufficient_data").length;
  return {
    total: pick(s?.total_operators, s?.total, ops.length),
    ok: pick(s?.ok_count, s?.ok, okFallback),
    blocked: pick(s?.blocked_count, s?.blocked, blockedFallback),
    insufficient_data: pick(s?.insufficient_data_count, s?.insufficient_data, insuffFallback),
  };
}

export const CONDITION_FIELD_LABELS: Record<string, string> = {
  landuse_code: "用地性质代码",
  max_far: "容积率上限",
  min_far: "容积率下限",
  max_density_pct: "建筑密度上限",
  min_green_ratio_pct: "绿地率下限",
  max_height_m: "建筑限高",
  min_setback_m: "退线距离下限",
  parking_per_100m2: "车位配建",
  is_old_city_renewal: "旧区改建属性",
  allow_pops_bonus: "公共空间容积率奖励",
  required_facilities_m2: "配套设施面积",
  road_setbacks_m: "道路分类退界",
};

export interface ConditionsFormState {
  landuse_code: string;
  max_far: string;
  min_far: string;
  max_density_pct: string;
  min_green_ratio_pct: string;
  max_height_m: string;
  min_setback_m: string;
  parking_per_100m2: string;
}

export const EMPTY_CONDITIONS_FORM: ConditionsFormState = {
  landuse_code: "",
  max_far: "",
  min_far: "",
  max_density_pct: "",
  min_green_ratio_pct: "",
  max_height_m: "",
  min_setback_m: "",
  parking_per_100m2: "",
};

export function conditionsRecordToForm(conditions: Record<string, unknown> | null | undefined): ConditionsFormState {
  if (!conditions || typeof conditions !== "object") return { ...EMPTY_CONDITIONS_FORM };
  const asNumStr = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? String(v) : "");
  return {
    landuse_code: typeof conditions.landuse_code === "string" ? conditions.landuse_code : "",
    max_far: asNumStr(conditions.max_far),
    min_far: asNumStr(conditions.min_far),
    max_density_pct: asNumStr(conditions.max_density_pct),
    min_green_ratio_pct: asNumStr(conditions.min_green_ratio_pct),
    max_height_m: asNumStr(conditions.max_height_m),
    min_setback_m: asNumStr(conditions.min_setback_m),
    parking_per_100m2: asNumStr(conditions.parking_per_100m2),
  };
}

const CONDITION_NUMERIC_FIELDS: Array<[Exclude<keyof ConditionsFormState, "landuse_code">, string]> = [
  ["max_far", "容积率上限"],
  ["min_far", "容积率下限"],
  ["max_density_pct", "建筑密度上限"],
  ["min_green_ratio_pct", "绿地率下限"],
  ["max_height_m", "建筑限高"],
  ["min_setback_m", "退线距离下限"],
  ["parking_per_100m2", "车位配建标准"],
];

export function buildPlanningConditionsPayload(
  form: ConditionsFormState,
  extraConditions?: Record<string, unknown>,
): { conditions: Record<string, unknown> | null; error: string | null } {
  const parsed: Record<Exclude<keyof ConditionsFormState, "landuse_code">, number | null> = {
    max_far: null,
    min_far: null,
    max_density_pct: null,
    min_green_ratio_pct: null,
    max_height_m: null,
    min_setback_m: null,
    parking_per_100m2: null,
  };
  for (const [key, label] of CONDITION_NUMERIC_FIELDS) {
    const raw = form[key].trim();
    if (!raw) {
      parsed[key] = null;
      continue;
    }
    const num = parseOptionalNumber(raw);
    if (num === undefined) {
      return { conditions: null, error: `${label}必须为有效数字。` };
    }
    parsed[key] = num;
  }
  if (parsed.min_far !== null && parsed.max_far !== null && parsed.min_far > parsed.max_far) {
    return {
      conditions: null,
      error: `容积率下限 (${parsed.min_far}) 不得大于容积率上限 (${parsed.max_far})。`,
    };
  }
  const landuseCode = form.landuse_code.trim();
  return {
    conditions: {
      ...(extraConditions ?? {}),
      landuse_code: landuseCode ? landuseCode.toUpperCase() : null,
      ...parsed,
    },
    error: null,
  };
}

export function formatOperatorMetricValue(v: unknown): string {
  if (v === null || v === undefined) return "数据不足";
  if (typeof v === "number") return Number.isFinite(v) ? String(Number(v.toFixed(2))) : "数据不足";
  if (typeof v === "boolean") return v ? "是" : "否";
  if (typeof v === "string") return v || "数据不足";
  return "";
}

export function formatL4Metric(
  value: number | null | undefined,
  unit = "",
  digits = 2,
  missingLabel = "数据不足",
): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return missingLabel;
  const rounded = Number(value.toFixed(digits));
  return `${rounded}${unit}`;
}

export function formatL4Percent(
  value: number | null | undefined,
  isUnitRatio = false,
  digits = 1,
  missingLabel = "数据不足",
): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return missingLabel;
  const pct = isUnitRatio ? value * 100 : value;
  return `${Number(pct.toFixed(digits))}%`;
}

export function formatCnyCost(value: number | null | undefined, missingLabel = "未计费"): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return missingLabel;
  return `¥${value.toFixed(4)}`;
}

export function formatTokenCount(value: number | null | undefined, missingLabel = "未统计"): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return missingLabel;
  return Math.round(value).toLocaleString("zh-CN");
}

/**
 * C3 honest count formatter:
 * - Returns `missingLabel` ("数据不足") whenever `status === "insufficient_data"` or `count` is null/undefined/non-finite.
 * - Preserves genuine numeric `0` ONLY when `status !== "insufficient_data"` and `count` is finite `0`.
 */
export function formatHonestCount(
  count: number | null | undefined,
  unit = "",
  status?: string | null,
  missingLabel = "数据不足",
): string {
  if (String(status ?? "").trim().toLowerCase() === "insufficient_data") {
    return missingLabel;
  }
  if (typeof count !== "number" || !Number.isFinite(count)) {
    return missingLabel;
  }
  const normalized = Object.is(count, -0) ? 0 : Math.round(count);
  return `${normalized}${unit}`;
}

/**
 * Classify fetch errors that should be silently ignored during lazy background panel loads:
 * - Aborted requests (`signal?.aborted` or `AbortError`)
 * - Expected empty-history HTTP 404 (`status === 404` or 404 / Not Found error detail)
 * Real auth/server/network errors (401/403/500/TypeError) ALWAYS return `false` so UI surfaces them.
 */
export function isIgnorableFetchError(err: unknown, signal?: AbortSignal): boolean {
  if (signal?.aborted) return true;
  if (typeof err === "object" && err !== null) {
    const obj = err as { name?: unknown; status?: unknown; statusCode?: unknown; message?: unknown };
    if (obj.name === "AbortError") return true;
    if (obj.status === 404 || obj.statusCode === 404) return true;
    if (typeof obj.message === "string") {
      const msg = obj.message.trim();
      if (/\b404\b/i.test(msg) || /^not\s*found$/i.test(msg) || /(?:^|_)not_found\b/i.test(msg)) {
        return true;
      }
    }
  }
  return false;
}

export function formatFetchErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error) {
    const msg = err.message.trim();
    if (msg) return `${fallback}：${msg}`;
  }
  return fallback;
}

export function buildParcelOwnershipQueryParams(
  projectId: string,
  options?: FetchParcelOwnershipOptions,
): Record<string, string | number | undefined> {
  const params: Record<string, string | number | undefined> = {
    project_id: projectId,
  };
  if (options?.renewal_mode) {
    params.renewal_mode = options.renewal_mode;
  }
  if (
    typeof options?.consent_threshold_pct === "number" &&
    Number.isFinite(options.consent_threshold_pct)
  ) {
    params.consent_threshold_pct = options.consent_threshold_pct;
  }
  return params;
}

export function solverStatusTone(status: string | null | undefined): PlanningSolverStatus {
  if (status === "ok") return "ok";
  if (status === "blocked" || status === "failed" || status === "error") return "blocked";
  return "insufficient_data";
}

export function solverStatusLabel(status: string | null | undefined): string {
  if (status === "ok") return "通过";
  if (status === "blocked") return "阻断/违规";
  if (status === "insufficient_data") return "数据不足";
  return "未核实";
}

export function pipelineStatusLabel(status: string | null | undefined): string {
  switch (String(status ?? "").toLowerCase()) {
    case "completed":
    case "succeeded":
    case "ok":
      return "已完成";
    case "paused":
      return "已暂停（检查点）";
    case "running":
      return "执行中";
    case "cancelled":
    case "canceled":
      return "已取消";
    case "failed":
    case "error":
      return "执行异常";
    case "blocked":
      return "规则阻断";
    case "skipped":
    case "not_installed":
      return "已跳过";
    case "pending":
    case "queued":
      return "待执行";
    default:
      return status ? String(status) : "未知状态";
  }
}

export function canResumePipelineRun(status: string | null | undefined): boolean {
  const s = String(status ?? "").toLowerCase();
  return s === "paused" || s === "interrupted" || s === "pending";
}

export function canCancelPipelineRun(status: string | null | undefined): boolean {
  const s = String(status ?? "").toLowerCase();
  return s === "running" || s === "paused" || s === "pending" || s === "queued";
}

export function providerModeLabel(mode: string | null | undefined): string {
  const key = String(mode ?? "") as ProviderMode;
  return PROVIDER_MODE_LABELS[key] || (mode ? String(mode) : "未指定");
}

export function pipelineDisplayLabel(pipelineId: string | null | undefined, fallbackTitle?: string): string {
  if (fallbackTitle && fallbackTitle.trim()) return fallbackTitle.trim();
  const key = String(pipelineId ?? "");
  return PIPELINE_LABELS[key] || key || "自定义编排";
}

export function normalizePlanningSubTab(raw: string | undefined): PlanningSolverTab | null {
  if (
    raw === "sunlight_fire" ||
    raw === "three_lines" ||
    raw === "district_fabric" ||
    raw === "rural_village" ||
    raw === "global_regulations" ||
    raw === "district_renewal" ||
    raw === "engineering_fields"
  ) {
    return raw;
  }
  if (raw === "regulations" || raw === "conditions") {
    return "global_regulations";
  }
  if (
    raw === "capacity_transfer" ||
    raw === "proforma" ||
    raw === "renewal_proforma" ||
    raw === "ownership" ||
    raw === "network_subdivision"
  ) {
    return "district_renewal";
  }
  if (
    raw === "engineering" ||
    raw === "vertical_grading" ||
    raw === "underground_space" ||
    raw === "spatial_fields" ||
    raw === "spatial_hydrology" ||
    raw === "wind_ventilation" ||
    raw === "municipal_capacity"
  ) {
    return "engineering_fields";
  }
  return null;
}

export function normalizePlanningOverlay(
  fc: GeoJsonFeatureCollection | null | undefined,
  fallbackPrefix = "solver",
  extraProps?: Record<string, unknown>,
): GeoJsonFeatureCollection | null {
  if (!fc || !Array.isArray(fc.features) || fc.features.length === 0) return null;
  const features: GeoJsonFeature[] = [];
  for (let i = 0; i < fc.features.length; i++) {
    const f = fc.features[i];
    if (!f?.geometry?.coordinates) continue;
    const p = { ...(extraProps ?? {}), ...(f.properties ?? {}) };
    const existingRef = String(
      p.feature_ref ?? p.corridor_ref ?? p.building_id ?? p.parcel_id ?? f.id ?? "",
    ).trim();
    p.feature_ref = existingRef || `${fallbackPrefix}_${i + 1}`;
    features.push({
      type: "Feature",
      id: f.id ?? p.feature_ref,
      geometry: f.geometry,
      properties: p,
    });
  }
  return features.length > 0 ? { type: "FeatureCollection", features } : null;
}

export function mergeOverlayCollections(
  collections: Array<GeoJsonFeatureCollection | null | undefined>,
): GeoJsonFeatureCollection | null {
  const features: GeoJsonFeature[] = [];
  for (const col of collections) {
    if (col?.features?.length) {
      features.push(...col.features);
    }
  }
  return features.length > 0 ? { type: "FeatureCollection", features } : null;
}

export function extractSunlightFireOverlay(res: SunlightFireResponse | null): GeoJsonFeatureCollection | null {
  if (!res) return null;
  const direct = normalizePlanningOverlay(res.overlay_geojson, "sunfire");
  if (direct) return direct;
  const shadows = normalizePlanningOverlay(res.sunlight?.shadow_geojson, "shadow", { kind: "shadow" });
  const conflicts = normalizePlanningOverlay(res.fire_separation?.conflict_geojson, "fire_conflict", {
    kind: "fire_conflict",
    status: "blocked",
  });
  const rescuePads = normalizePlanningOverlay(res.fire_rescue_pad?.pad_geojson, "fire_rescue_pad", {
    layer: "fire_rescue_pad",
  });
  return mergeOverlayCollections([shadows, conflicts, rescuePads]);
}

export function extractThreeLinesOverlay(res: ThreeLinesResponse | null): GeoJsonFeatureCollection | null {
  if (!res) return null;
  const direct = normalizePlanningOverlay(res.overlay_geojson, "three_lines");
  if (direct) return direct;
  return mergeOverlayCollections([
    normalizePlanningOverlay(res.checks?.permanent_farmland?.overlap_geojson, "farmland_overlap", {
      kind: "redline_overlap",
      status: "blocked",
    }),
    normalizePlanningOverlay(res.checks?.ecological_redline?.overlap_geojson, "eco_overlap", {
      kind: "redline_overlap",
      status: "blocked",
    }),
    normalizePlanningOverlay(res.checks?.urban_development_boundary?.outside_geojson, "udb_outside", {
      kind: "redline_overlap",
      status: "blocked",
    }),
  ]);
}

export function extractDistrictFabricOverlay(res: DistrictFabricResponse | null): GeoJsonFeatureCollection | null {
  if (!res) return null;
  const direct = normalizePlanningOverlay(res.overlay_geojson, "fabric");
  if (direct) return direct;
  return normalizePlanningOverlay(res.view_corridor?.corridor_geojson, "view_corridor", {
    kind: "view_corridor",
  });
}

export function extractRuralVillageOverlay(res: RuralVillageResponse | null): GeoJsonFeatureCollection | null {
  if (!res) return null;
  return normalizePlanningOverlay(res.overlay_geojson, "rural");
}

export function extractGlobalRegulationsOverlay(
  res: GlobalRegulationEvaluateResponse | null,
): GeoJsonFeatureCollection | null {
  if (!res) return null;
  return normalizePlanningOverlay(res.overlay_geojson, "global_reg");
}

export function extractDistrictRenewalOverlay(
  capRes: CapacityTransferResponse | null,
  netRes: NetworkSubdivisionResponse | null,
): GeoJsonFeatureCollection | null {
  return mergeOverlayCollections([
    normalizePlanningOverlay(capRes?.overlay_geojson, "far_transfer"),
    normalizePlanningOverlay(netRes?.overlay_geojson, "net_subdiv"),
  ]);
}

export function extractRuralConsolidationOverlay(
  ruralConsRes: RuralConsolidationResponse | null,
): GeoJsonFeatureCollection | null {
  if (!ruralConsRes) return null;
  return normalizePlanningOverlay(ruralConsRes.overlay_geojson, "rural_consolidation");
}

export function extractEngineeringFieldsOverlay(
  fc: GeoJsonFeatureCollection | null | undefined,
  fallbackPrefix = "engineering",
): GeoJsonFeatureCollection | null {
  if (!fc || !Array.isArray(fc.features) || fc.features.length === 0) return null;
  const features: GeoJsonFeature[] = [];
  for (let i = 0; i < fc.features.length; i++) {
    const f = fc.features[i];
    if (!f?.geometry?.coordinates) continue;
    const p = { ...(f.properties ?? {}) };
    const existingRef = String(
      p.feature_ref ??
        p.pad_id ??
        p.road_id ??
        p.hotspot_id ??
        p.cell_id ??
        p.corridor_id ??
        p.facility_id ??
        p.building_id ??
        p.parcel_id ??
        f.id ??
        "",
    ).trim();
    p.feature_ref = existingRef || `${fallbackPrefix}_${i + 1}`;
    features.push({
      type: "Feature",
      id: f.id ?? p.feature_ref,
      geometry: f.geometry,
      properties: p,
    });
  }
  return features.length > 0 ? { type: "FeatureCollection", features } : null;
}

export function extractBuildingsFromWorkspace(workspace: HarnessWorkspaceState): SunlightBuildingInput[] {
  const comp = workspace.latestMassing;
  if (!comp) return [];
  const variant = workspace.latestMassingVariant === "B" ? comp.variant_b : comp.variant_a;
  const features = variant?.features?.features ?? [];
  const out: SunlightBuildingInput[] = [];
  for (let i = 0; i < features.length; i++) {
    const f = features[i];
    const g = f?.geometry;
    if (!g || (g.type !== "Polygon" && g.type !== "MultiPolygon")) continue;
    const props = f.properties ?? {};
    const rawH = Number(props.height_m);
    if (!Number.isFinite(rawH) || rawH <= 0) continue;
    const rawFloors = Number(props.floors);
    const bid = String(props.feature_ref ?? f.id ?? `mass_${variant.variant_id}_${i + 1}`);
    out.push({
      id: bid,
      building_id: bid,
      name: String(props.label ?? props.tier ?? bid),
      geometry: g as unknown as Record<string, unknown>,
      height_m: rawH,
      ...(Number.isFinite(rawFloors) && rawFloors > 0 ? { floors: Math.round(rawFloors) } : {}),
      is_residential: true,
      role: "proposed",
    });
  }
  return out;
}

export interface PlanningParcelDraft {
  parcel_id: string;
  parcel_ref: string;
  name: string;
  geometry: Record<string, unknown>;
  landuse_code?: string;
  far?: number | null;
  gfa_m2?: number | null;
  footprint_m2?: number | null;
  building_density_pct?: number | null;
  height_m?: number | null;
}

export function extractParcelsForPlanning(
  s4Parcels: S4ParcelItem[],
  workspace: HarnessWorkspaceState,
): PlanningParcelDraft[] {
  const comp = workspace.latestMassing;
  const activeVar = comp ? (workspace.latestMassingVariant === "B" ? comp.variant_b : comp.variant_a) : null;
  const out: PlanningParcelDraft[] = [];

  for (const p of s4Parcels) {
    if (!p?.geometry || typeof p.geometry !== "object") continue;
    const isMatchedMassing = comp && activeVar && comp.parcel_ref === p.parcel_ref;
    out.push({
      parcel_id: p.plot_id || p.parcel_ref,
      parcel_ref: p.parcel_ref,
      name: p.name || p.parcel_ref,
      geometry: p.geometry,
      far: isMatchedMassing ? activeVar.metrics.far : (p.defaults?.max_far ?? null),
      gfa_m2: isMatchedMassing ? activeVar.metrics.total_gfa_m2 : null,
      footprint_m2: isMatchedMassing ? activeVar.metrics.footprint_area_m2 : null,
      building_density_pct: isMatchedMassing
        ? activeVar.metrics.building_density_pct
        : (p.defaults?.max_density_pct ?? null),
      height_m: isMatchedMassing ? activeVar.metrics.max_height_m : (p.defaults?.max_height_m ?? null),
    });
  }
  return out;
}

export function describeThreeLinesCheck(
  check: RedlineCheckItem | undefined,
  label: string,
): { label: string; status: PlanningSolverStatus; statusText: string; detail: string } {
  if (!check) {
    return {
      label,
      status: "insufficient_data",
      statusText: "数据不足",
      detail: "未返回校核结果（数据不足）。",
    };
  }
  const status = solverStatusTone(check.status);
  if (status === "insufficient_data") {
    return {
      label,
      status: "insufficient_data",
      statusText: "数据不足",
      detail: `未提供${label}图层且工程库缺失，无法确认合规（${check.reason_code || "MISSING_LAYER"}）。`,
    };
  }
  if (status === "blocked") {
    const areaVal = check.overlap_area_m2 ?? check.outside_area_m2;
    const areaText = formatL4Metric(areaVal, " ㎡", 1);
    return {
      label,
      status: "blocked",
      statusText: "阻断/违规",
      detail:
        check.outside_area_m2 != null
          ? `超出边界范围 ${areaText}（${check.reason_code || "OUTSIDE_BOUNDARY"}）。`
          : `存在侵占重叠 ${areaText}（${check.reason_code || "REDLINE_OVERLAP"}）。`,
    };
  }
  if (check.exempt) {
    return {
      label,
      status: "ok",
      statusText: "通过（豁免）",
      detail: "按项目类型豁免城镇开发边界约束。",
    };
  }
  const areaVal = check.overlap_area_m2 ?? check.outside_area_m2;
  return {
    label,
    status: "ok",
    statusText: "通过",
    detail: `校核通过（核查面积 ${formatL4Metric(areaVal, " ㎡", 1, "0 ㎡")}）。`,
  };
}

export function parseOptionalGeoJson(raw: string): { value: Record<string, unknown> | null; error: string | null } {
  const trimmed = raw.trim();
  if (!trimmed) return { value: null, error: null };
  try {
    const parsed = JSON.parse(trimmed);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { value: null, error: "GeoJSON 必须为合法 JSON 对象（Feature / FeatureCollection / Geometry）。" };
    }
    return { value: parsed as Record<string, unknown>, error: null };
  } catch {
    return { value: null, error: "GeoJSON 解析失败，请检查括号与引号格式。" };
  }
}

export function parseOptionalGeoJsonList(raw: string): {
  value: Array<Record<string, unknown>> | null;
  error: string | null;
} {
  const trimmed = raw.trim();
  if (!trimmed) return { value: null, error: null };
  try {
    const parsed = JSON.parse(trimmed);
    if (Array.isArray(parsed)) {
      if (!parsed.every((item) => item && typeof item === "object" && !Array.isArray(item))) {
        return { value: null, error: "JSON 数组中的每一项必须为对象（Feature 或记录字典）。" };
      }
      return { value: parsed as Array<Record<string, unknown>>, error: null };
    }
    if (parsed && typeof parsed === "object") {
      const rec = parsed as Record<string, unknown>;
      if (rec.type === "FeatureCollection" && Array.isArray(rec.features)) {
        const feats = rec.features.filter((f) => f && typeof f === "object" && !Array.isArray(f));
        return { value: feats as Array<Record<string, unknown>>, error: null };
      }
      return { value: [rec], error: null };
    }
    return { value: null, error: "GeoJSON 列表必须为 FeatureCollection、JSON 对象或对象数组。" };
  } catch {
    return { value: null, error: "GeoJSON 解析失败，请检查括号与引号格式。" };
  }
}

export function createStoreLaunchRequest(
  section: WorkstationSection,
  prevNonce: number,
  subTab?: string,
): { section: WorkstationSection; subTab?: string; nonce: number } {
  const nonce = Math.max(0, Math.floor(prevNonce)) + 1;
  return subTab ? { section, subTab, nonce } : { section, nonce };
}

export function computeHarnessPanelWidth(
  fold: boolean,
  sectionTab: WorkstationSection,
  drawerWidth: "standard" | "wide",
): number {
  if (fold) return 216;
  if (drawerWidth === "wide") return 548;
  return sectionTab === "r0" ? 340 : 432;
}
