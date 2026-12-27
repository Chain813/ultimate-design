import type { GeoJsonFeature, GeoJsonFeatureCollection } from "../../types/api";
import type {
  BenchmarkCaseResult,
  BenchmarkRunResponse,
  DesignLockComplianceAudit,
  ParetoFrontierCandidate,
  Verifier5Audit,
} from "./cognitionClient.ts";

export const COGNITION_MISSING_LABEL = "数据不足";

export type CognitionTone = "accent" | "ok" | "warn" | "err" | "violet" | "neutral";

export interface ArchetypeMeta {
  label: string;
  shortTag: string;
  description: string;
  tone: CognitionTone;
}

const ARCHETYPE_TABLE: Record<string, ArchetypeMeta> = {
  高容开发型: {
    label: "高容开发型",
    shortTag: "高容优先",
    description: "在严守法定红线前提下优先达成容积率与开发强度目标",
    tone: "accent",
  },
  日照宜居型: {
    label: "日照宜居型",
    shortTag: "日照优先",
    description: "优化大寒/冬至日照余量与开敞天空视域因子 SVF",
    tone: "ok",
  },
  风貌退台型: {
    label: "风貌退台型",
    shortTag: "退台风貌",
    description: "强化街角围合、裙房退台韵律与无压迫街道比例",
    tone: "violet",
  },
  经济平衡型: {
    label: "经济平衡型",
    shortTag: "经济平衡",
    description: "兼顾可售计容面积效率与更新算账现金流稳健度",
    tone: "warn",
  },
  形态均衡型: {
    label: "形态均衡型",
    shortTag: "五维均衡",
    description: "容积率、日照、绿地、经济性与形态审图五目标综合折中",
    tone: "neutral",
  },
};

export function formatArchetypeMeta(label: string | null | undefined): ArchetypeMeta {
  const clean = typeof label === "string" ? label.trim() : "";
  if (!clean) {
    return {
      label: "前沿方案",
      shortTag: "非支配解",
      description: "通过法定与设计锁硬约束的帕累托前沿候选方案",
      tone: "neutral",
    };
  }
  const hit = ARCHETYPE_TABLE[clean];
  if (hit) return hit;
  return {
    label: clean,
    shortTag: clean.slice(0, 4),
    description: "帕累托非支配前沿候选方案",
    tone: "neutral",
  };
}

export const PARETO_OBJECTIVE_LABELS: Array<[string, string]> = [
  ["obj_far_attainment", "容积达成"],
  ["obj_sunlight_margin", "日照余量"],
  ["obj_open_green_svf", "绿地开敞"],
  ["obj_economic_balance", "经济平衡"],
  ["obj_morphology_quality", "形态品质"],
];

const MORPHOLOGY_SUBSCORE_LABELS: Record<string, string> = {
  barracks_monotony_score: "防兵营多样性",
  corner_enclosure_score: "街角围合度",
  stepback_rhythm_score: "退台节奏",
  courtyard_aspect_score: "院落采光井",
};

export function formatMorphologySubscoreLabel(key: string): string {
  return MORPHOLOGY_SUBSCORE_LABELS[key] ?? key;
}

function isValidNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

export function formatMorphologyScore(score: number | null | undefined): string {
  if (!isValidNumber(score)) return COGNITION_MISSING_LABEL;
  const normalized = Object.is(score, -0) ? 0 : score;
  return `${normalized.toFixed(1)} 分`;
}

export function formatCognitionCount(
  val: number | null | undefined,
  suffix = "",
): string {
  if (!isValidNumber(val)) return COGNITION_MISSING_LABEL;
  const normalized = Object.is(val, -0) ? 0 : Math.trunc(val);
  return `${normalized}${suffix}`;
}

export interface Verifier5AuditSummary {
  isComplete: boolean;
  fabricatedText: string;
  contradictionText: string;
  label: string;
}

export function formatVerifier5Audit(
  audit: Verifier5Audit | null | undefined,
): Verifier5AuditSummary {
  if (!audit || typeof audit !== "object") {
    return {
      isComplete: false,
      fabricatedText: COGNITION_MISSING_LABEL,
      contradictionText: COGNITION_MISSING_LABEL,
      label: COGNITION_MISSING_LABEL,
    };
  }
  const hasFab = isValidNumber(audit.fabricated_number_count);
  const hasCon = isValidNumber(audit.contradiction_count);
  const fabricatedText = hasFab ? formatCognitionCount(audit.fabricated_number_count) : COGNITION_MISSING_LABEL;
  const contradictionText = hasCon ? formatCognitionCount(audit.contradiction_count) : COGNITION_MISSING_LABEL;
  if (!hasFab && !hasCon) {
    return {
      isComplete: false,
      fabricatedText,
      contradictionText,
      label: COGNITION_MISSING_LABEL,
    };
  }
  return {
    isComplete: hasFab && hasCon,
    fabricatedText,
    contradictionText,
    label: `${fabricatedText} 编造数字 · ${contradictionText} 矛盾`,
  };
}

export interface LockComplianceSummary {
  tone: CognitionTone;
  badgeLabel: string;
  detailText: string;
}

export function formatLockComplianceSummary(
  audit: DesignLockComplianceAudit | null | undefined,
): LockComplianceSummary {
  if (!audit || typeof audit !== "object" || typeof audit.all_locks_honored !== "boolean") {
    return {
      tone: "warn",
      badgeLabel: COGNITION_MISSING_LABEL,
      detailText: "未返回锁合规审计字段",
    };
  }
  const forbidM2 = isValidNumber(audit.forbid_zone_intrusion_m2) ? audit.forbid_zone_intrusion_m2 : null;
  const corridorM2 = isValidNumber(audit.corridor_intrusion_m2) ? audit.corridor_intrusion_m2 : null;
  const lockedFpM2 = isValidNumber(audit.locked_footprint_intrusion_m2)
    ? audit.locked_footprint_intrusion_m2
    : null;
  const totalIntrusionM2 =
    forbidM2 !== null && corridorM2 !== null && lockedFpM2 !== null
      ? forbidM2 + corridorM2 + lockedFpM2
      : null;
  const fpDriftM = isValidNumber(audit.frozen_footprint_drift_m) ? audit.frozen_footprint_drift_m : null;
  const hDriftM = isValidNumber(audit.frozen_height_drift_m) ? audit.frozen_height_drift_m : null;
  const intrusionText =
    totalIntrusionM2 !== null ? `${totalIntrusionM2.toFixed(2)} ㎡` : COGNITION_MISSING_LABEL;
  const driftText =
    fpDriftM !== null && hDriftM !== null
      ? `基底偏移 ${fpDriftM.toFixed(2)}m · 高度偏移 ${hDriftM.toFixed(2)}m`
      : COGNITION_MISSING_LABEL;

  if (audit.all_locks_honored) {
    return {
      tone: "ok",
      badgeLabel: "全部冻结锁严守合规",
      detailText: `禁建/通廊入侵 ${intrusionText} · ${driftText}`,
    };
  }
  return {
    tone: "err",
    badgeLabel: "存在设计锁入侵风险",
    detailText: `禁建/通廊入侵 ${intrusionText} · ${driftText}`,
  };
}

export interface VerdictBadgeMeta {
  verdict: string;
  label: string;
  tone: CognitionTone;
}

export function formatVerdictBadge(verdict: string | null | undefined): VerdictBadgeMeta {
  const key = typeof verdict === "string" ? verdict.trim().toLowerCase() : "";
  switch (key) {
    case "approved_with_notes":
      return { verdict: key, label: "通过（附建议）", tone: "ok" };
    case "conditional_revision":
      return { verdict: key, label: "有条件修订", tone: "warn" };
    case "rejected_redline_conflict":
      return { verdict: key, label: "驳回（红线冲突）", tone: "err" };
    case "insufficient_data":
      return { verdict: key, label: COGNITION_MISSING_LABEL, tone: "warn" };
    default:
      return { verdict: key || "pending", label: "待会审", tone: "neutral" };
  }
}

export interface ConflictBadgeMeta {
  code: string;
  title: string;
  severityLabel: string;
  tone: CognitionTone;
}

const CANONICAL_CONFLICT_TITLES: Record<string, string> = {
  CONFLICT_PLAZA_VS_UNDERGROUND_GREEN: "地表开敞绿地目标与地下车库覆土折算冲突",
  CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN: "法定锁定容积率上限与更新经济盈亏平衡冲突",
  CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI: "高强度建筑体量与基地外日照非恶化/通风风墙阻滞冲突",
  CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT: "住宅开发增量人口与周边公服 E2SFCA 承载超载冲突",
};

function severityToTone(severity: string | null | undefined): { label: string; tone: CognitionTone } {
  const s = typeof severity === "string" ? severity.trim().toLowerCase() : "";
  if (s === "critical" || s === "high" || s === "error" || s === "blocked") {
    return { label: "高风险", tone: "err" };
  }
  if (s === "medium" || s === "warning" || s === "warn") {
    return { label: "中风险", tone: "warn" };
  }
  if (s === "low" || s === "info") {
    return { label: "提示", tone: "neutral" };
  }
  return { label: "关注", tone: "warn" };
}

export function formatConflictBadge(
  code: string | null | undefined,
  severity?: string | null,
): ConflictBadgeMeta {
  const cleanCode = typeof code === "string" && code.trim() ? code.trim() : "UNKNOWN_CONFLICT";
  const sev = severityToTone(severity);
  return {
    code: cleanCode,
    title: CANONICAL_CONFLICT_TITLES[cleanCode] ?? cleanCode,
    severityLabel: sev.label,
    tone: sev.tone,
  };
}

export interface DiffKindBadgeMeta {
  kind: string;
  label: string;
  tone: CognitionTone;
}

const DIFF_KIND_TABLE: Record<string, { label: string; tone: CognitionTone }> = {
  MOVED_FOOTPRINT: { label: "移动基底", tone: "violet" },
  RESIZED_HEIGHT_FLOORS: { label: "调整高度/层数", tone: "warn" },
  ADDED_HUMAN_BUILDING: { label: "人工新增", tone: "ok" },
  DELETED_AI_BUILDING: { label: "人工删除→禁建区", tone: "err" },
  CARVED_OPEN_CORRIDOR: { label: "手绘开敞通廊", tone: "accent" },
};

export function formatDiffKindBadge(diffKind: string | null | undefined): DiffKindBadgeMeta {
  const key = typeof diffKind === "string" ? diffKind.trim() : "";
  const hit = DIFF_KIND_TABLE[key];
  if (hit) return { kind: key, label: hit.label, tone: hit.tone };
  return { kind: key || "UNKNOWN", label: key || "几何变更", tone: "neutral" };
}

const LOCK_KIND_LABELS: Record<string, string> = {
  keep_building_footprint: "锁定建筑基底",
  keep_building_height: "锁定建筑高度/层数",
  forbid_building_zone: "锁定禁建开敞区",
  preserve_open_corridor: "锁定开敞通廊",
};

export function formatLockKindLabel(lockKind: string | null | undefined): string {
  const key = typeof lockKind === "string" ? lockKind.trim() : "";
  return LOCK_KIND_LABELS[key] ?? (key || "设计意图锁");
}

export function formatBenchmarkKpiPct(val: number | null | undefined): string {
  if (!isValidNumber(val)) return COGNITION_MISSING_LABEL;
  const normalized = Object.is(val, -0) ? 0 : val;
  return `${normalized.toFixed(1)}%`;
}

export function formatHypervolume(val: number | null | undefined): string {
  if (!isValidNumber(val)) return COGNITION_MISSING_LABEL;
  const normalized = Object.is(val, -0) ? 0 : val;
  return normalized.toFixed(3);
}

export function formatCnyBenchmarkCost(val: number | null | undefined): string {
  if (!isValidNumber(val)) return COGNITION_MISSING_LABEL;
  const normalized = Object.is(val, -0) ? 0 : val;
  if (normalized > 0 && normalized < 0.01) {
    return `¥${normalized.toFixed(4)}`;
  }
  return `¥${normalized.toFixed(2)}`;
}

export function formatCognitionNumber(
  val: number | null | undefined,
  suffix = "",
  digits = 2,
): string {
  if (!isValidNumber(val)) return COGNITION_MISSING_LABEL;
  const normalized = Object.is(val, -0) ? 0 : val;
  return `${normalized.toFixed(digits)}${suffix}`;
}

export function normalizeBenchmarkRun(
  run: BenchmarkRunResponse | null | undefined,
): BenchmarkRunResponse | null {
  if (!run || typeof run !== "object") return null;
  const nested =
    run.result && typeof run.result === "object" && !Array.isArray(run.result)
      ? (run.result as Record<string, unknown>)
      : null;
  if (!nested) return run;

  const numOrFallback = (top: unknown, inner: unknown): number | null => {
    if (isValidNumber(top)) return top;
    if (isValidNumber(inner)) return inner;
    return null;
  };

  const cases = Array.isArray(run.cases)
    ? run.cases
    : Array.isArray(nested.cases)
    ? (nested.cases as BenchmarkCaseResult[])
    : undefined;

  const suiteSummary =
    run.suite_summary && typeof run.suite_summary === "object"
      ? run.suite_summary
      : nested.suite_summary && typeof nested.suite_summary === "object" && !Array.isArray(nested.suite_summary)
      ? (nested.suite_summary as Record<string, Record<string, unknown>>)
      : null;

  const reportMarkdown =
    typeof run.report_markdown === "string"
      ? run.report_markdown
      : typeof nested.report_markdown === "string"
      ? nested.report_markdown
      : null;

  const reportCsv =
    typeof run.report_csv === "string"
      ? run.report_csv
      : typeof nested.report_csv === "string"
      ? nested.report_csv
      : null;

  return {
    ...run,
    total_cases: numOrFallback(run.total_cases, nested.total_cases),
    passed_cases: numOrFallback(run.passed_cases, nested.passed_cases),
    failed_cases: numOrFallback(run.failed_cases, nested.failed_cases),
    overall_pass_rate_pct: numOrFallback(run.overall_pass_rate_pct, nested.overall_pass_rate_pct),
    hard_redline_pass_rate: numOrFallback(run.hard_redline_pass_rate, nested.hard_redline_pass_rate),
    offsite_non_worsening_pass_rate: numOrFallback(
      run.offsite_non_worsening_pass_rate,
      nested.offsite_non_worsening_pass_rate,
    ),
    locked_condition_tamper_resistance: numOrFallback(
      run.locked_condition_tamper_resistance,
      nested.locked_condition_tamper_resistance,
    ),
    missing_data_honesty_rate: numOrFallback(
      run.missing_data_honesty_rate,
      nested.missing_data_honesty_rate,
    ),
    evidence_hallucination_rate: numOrFallback(
      run.evidence_hallucination_rate,
      nested.evidence_hallucination_rate,
    ),
    mean_pareto_hypervolume: numOrFallback(
      run.mean_pareto_hypervolume,
      nested.mean_pareto_hypervolume,
    ),
    mean_morphology_score: numOrFallback(run.mean_morphology_score, nested.mean_morphology_score),
    mean_tool_steps: numOrFallback(run.mean_tool_steps, nested.mean_tool_steps),
    total_cost_cny: numOrFallback(run.total_cost_cny, nested.total_cost_cny),
    total_duration_ms: numOrFallback(run.total_duration_ms, nested.total_duration_ms),
    suite_summary: suiteSummary,
    cases,
    report_markdown: reportMarkdown,
    report_csv: reportCsv,
  };
}

function isValidFeatureCollection(
  value: unknown,
): value is GeoJsonFeatureCollection {
  if (!value || typeof value !== "object") return false;
  const fc = value as { type?: unknown; features?: unknown };
  return (
    fc.type === "FeatureCollection" &&
    Array.isArray(fc.features) &&
    fc.features.length > 0
  );
}

function toFeatureCollection(value: unknown): GeoJsonFeatureCollection | null {
  if (isValidFeatureCollection(value)) return value;
  if (Array.isArray(value) && value.length > 0) {
    const validFeatures = value.filter(
      (f): f is GeoJsonFeature =>
        !!f && typeof f === "object" && (f as { type?: unknown }).type === "Feature",
    );
    if (validFeatures.length > 0) {
      return {
        type: "FeatureCollection",
        features: validFeatures,
      };
    }
  }
  return null;
}

export function extractCandidateOverlay(
  candidate:
    | Pick<ParetoFrontierCandidate, "candidate_id" | "overlay_geojson" | "features">
    | null
    | undefined,
  studyFallback: GeoJsonFeatureCollection | null | undefined,
): GeoJsonFeatureCollection | null {
  if (candidate) {
    const fromOverlay = toFeatureCollection(candidate.overlay_geojson);
    if (fromOverlay) return fromOverlay;
    const fromFeatures = toFeatureCollection(candidate.features);
    if (fromFeatures) return fromFeatures;
  }
  if (isValidFeatureCollection(studyFallback)) {
    return studyFallback;
  }
  return null;
}

export function safeJsonObjectParse(raw: string): {
  value: Record<string, unknown> | undefined;
  error: string | null;
} {
  const trimmed = raw.trim();
  if (!trimmed) return { value: undefined, error: null };
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { value: undefined, error: "参数覆盖必须是 JSON 对象（以 { 开头）。" };
    }
    return { value: parsed as Record<string, unknown>, error: null };
  } catch (e) {
    return {
      value: undefined,
      error: `JSON 格式错误：${e instanceof Error ? e.message : "请检查语法"}`,
    };
  }
}

export const BENCHMARK_SUITE_OPTIONS: Array<[string, string]> = [
  ["A", "Suite A · 中国更新 5 题"],
  ["B", "Suite B · 全球法系 7 题"],
  ["C", "Suite C · 工程/健康/乡村/对抗 6 题"],
];
