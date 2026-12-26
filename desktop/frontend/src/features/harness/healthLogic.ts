import type { GeoJsonFeature, GeoJsonFeatureCollection } from "../../types/api";
import type {
  FacilityCategoryKey,
  FacilityE2sfcaResponse,
  HealthScorecardGetResponse,
  HealthStatus,
  MorphologyEvolutionResponse,
  TransitIsochroneResponse,
  VitalityTidalResponse,
} from "./healthClient.ts";

export const HEALTH_MISSING_LABEL = "数据不足";

export type HealthOverlaySource = "transit" | "e2sfca" | "vitality" | "morphology";

export interface FacilityCategorySpec {
  key: FacilityCategoryKey;
  label: string;
  radiusM: number;
  unitLabel: string;
}

export const FACILITY_CATEGORY_OPTIONS: FacilityCategorySpec[] = [
  { key: "kindergarten", label: "幼儿园", radiusM: 500, unitLabel: "学位" },
  { key: "primary_school", label: "小学", radiusM: 800, unitLabel: "学位" },
  { key: "middle_school", label: "初中", radiusM: 1200, unitLabel: "学位" },
  { key: "elderly_care", label: "养老服务", radiusM: 800, unitLabel: "床位" },
  { key: "community_health", label: "社区卫生", radiusM: 800, unitLabel: "全科医生/㎡" },
  { key: "park_green", label: "公园绿地", radiusM: 500, unitLabel: "m²" },
];

export const HEALTH_DIMENSION_LABELS: Record<string, string> = {
  transit_isochrone: "公交/轨交等时圈",
  facility_e2sfca: "分龄公服 E2SFCA",
  vitality_tidal: "昼夜活力潮汐",
  morphology_evolution: "多期历史肌理演变",
};

// ---------------------------------------------------------------------------
// C3 Honest Formatters (NEVER substitute 0 for null/undefined/NaN/Infinity)
// ---------------------------------------------------------------------------
function normalizeZero(value: number, digits: number): number {
  const rounded = Number(value.toFixed(digits));
  return Object.is(rounded, -0) || rounded === 0 ? 0 : rounded;
}

export function formatHealthMetric(
  value: number | null | undefined,
  unit = "",
  digits = 2,
  missingLabel = HEALTH_MISSING_LABEL,
): string {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return missingLabel;
  }
  const normalized = normalizeZero(value, digits);
  return `${normalized}${unit}`;
}

export function formatHealthPercent(
  value: number | null | undefined,
  digits = 1,
  missingLabel = HEALTH_MISSING_LABEL,
): string {
  return formatHealthMetric(value, "%", digits, missingLabel);
}

export function formatHealthAreaKm2(
  value: number | null | undefined,
  digits = 2,
  missingLabel = HEALTH_MISSING_LABEL,
): string {
  return formatHealthMetric(value, " km²", digits, missingLabel);
}

export function formatHealthMultiplier(
  value: number | null | undefined,
  digits = 2,
  missingLabel = HEALTH_MISSING_LABEL,
): string {
  return formatHealthMetric(value, "×", digits, missingLabel);
}

export function formatHealthSignedDelta(
  value: number | null | undefined,
  unit = "",
  digits = 2,
  missingLabel = HEALTH_MISSING_LABEL,
): string {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return missingLabel;
  }
  const normalized = normalizeZero(value, digits);
  if (normalized === 0) return `0${unit}`;
  const prefix = normalized > 0 ? "+" : "";
  return `${prefix}${normalized}${unit}`;
}

// ---------------------------------------------------------------------------
// Status, Transit Night Desert & Vitality Typology Helpers
// ---------------------------------------------------------------------------
export function healthStatusMeta(status: string | null | undefined): {
  tone: HealthStatus;
  label: string;
} {
  if (status === "ok") return { tone: "ok", label: "通过" };
  if (status === "blocked" || status === "error" || status === "failed") {
    return { tone: "blocked", label: "预警/阻断" };
  }
  return { tone: "insufficient_data", label: HEALTH_MISSING_LABEL };
}

export function hasNighttimeTransitDesert(
  res: TransitIsochroneResponse | null | undefined,
): boolean {
  if (!res) return false;
  if (
    Array.isArray(res.warnings) &&
    res.warnings.some((w) => String(w).toUpperCase().includes("NIGHTTIME_TRANSIT_DESERT"))
  ) {
    return true;
  }
  return (
    typeof res.peak_vs_offpeak_reach_ratio === "number" &&
    Number.isFinite(res.peak_vs_offpeak_reach_ratio) &&
    res.peak_vs_offpeak_reach_ratio < 0.5
  );
}

export function vitalityTypologyMeta(typology: string | null | undefined): {
  tone: HealthStatus | "neutral";
  label: string;
} {
  switch (String(typology ?? "").trim().toLowerCase()) {
    case "balanced_all_day":
      return { tone: "ok", label: "全天候均衡型" };
    case "daytime_cbd_hollow_night":
      return { tone: "blocked", label: "白昼CBD·夜间空城" };
    case "dormitory_tidal_outflow":
      return { tone: "insufficient_data", label: "睡城潮汐外流型" };
    case "chronically_inactive":
      return { tone: "neutral", label: "全天低活力区" };
    case "transitional_mixed":
      return { tone: "neutral", label: "昼夜过渡混合型" };
    default:
      return { tone: "insufficient_data", label: HEALTH_MISSING_LABEL };
  }
}

// ---------------------------------------------------------------------------
// Client-Side Zero-PII Pre-Check (Defense-in-Depth matching backend guard)
// ---------------------------------------------------------------------------
const PII_SINGLE_TOKENS = new Set<string>([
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
]);

const PII_ADJACENT_PAIRS = new Set<string>([
  "id:card",
  "identity:card",
  "id:number",
  "id:no",
  "id:num",
  "national:id",
  "citizen:id",
  "resident:id",
  "user:id",
  "user:uuid",
  "user:guid",
  "user:hash",
  "user:token",
  "user:key",
  "user:code",
  "user:no",
  "user:name",
  "device:id",
  "device:uuid",
  "device:guid",
  "device:hash",
  "device:token",
  "device:key",
  "device:code",
  "device:sn",
  "device:no",
  "device:fingerprint",
  "person:id",
  "person:name",
  "real:name",
  "full:name",
  "open:id",
  "union:id",
  "android:id",
  "apple:id",
  "account:id",
  "member:id",
]);

const CHINESE_PII_LABELS = [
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
];

const PII_COMPACT_FORMS = new Set<string>([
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
  ...CHINESE_PII_LABELS,
]);

const SCHEMA_KEY_TOKENS = new Set<string>([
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
]);

const RAW_MAC_RE = /^(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}$/;
const RAW_EMAIL_RE = /(?:^|[\s<,;(])([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})(?:$|[\s>,;)])/;

function normalizeIdentifierKey(rawKey: string): string {
  const trimmed = rawKey.trim();
  if (!trimmed) return "";
  const decamel = trimmed
    .replace(/([A-Z]+)([A-Z][a-z])/g, "$1_$2")
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .toLowerCase()
    .replace(/[^a-z0-9\u4e00-\u9fff]+/g, "_")
    .replace(/_+/g, "_")
    .replace(/^_+|_+$/g, "");
  return decamel;
}

function identifierTokens(normKey: string): string[] {
  if (!normKey) return [];
  const out: string[] = [];
  for (const tok of normKey.split("_")) {
    if (!tok) continue;
    const stripped = tok.replace(/\d+$/, "");
    if (stripped) out.push(stripped);
  }
  return out;
}

function isForbiddenPiiIdentifier(rawKey: string): boolean {
  const norm = normalizeIdentifierKey(rawKey);
  if (!norm) return false;
  const tokens = identifierTokens(norm);
  if (tokens.some((t) => PII_SINGLE_TOKENS.has(t))) return true;
  for (let i = 0; i < tokens.length - 1; i++) {
    if (PII_ADJACENT_PAIRS.has(`${tokens[i]}:${tokens[i + 1]}`)) return true;
  }
  const compact = norm.replace(/_/g, "").replace(/\d+$/, "");
  if (PII_COMPACT_FORMS.has(compact)) return true;
  if (tokens.some((t) => PII_COMPACT_FORMS.has(t))) return true;
  return CHINESE_PII_LABELS.some((label) => compact.includes(label));
}

function isRawPiiValue(rawVal: string): boolean {
  const trimmed = rawVal.trim();
  if (!trimmed) return false;
  return RAW_MAC_RE.test(trimmed) || RAW_EMAIL_RE.test(trimmed);
}

function isSchemaKey(rawKey: string): boolean {
  const norm = normalizeIdentifierKey(rawKey);
  return identifierTokens(norm).some((t) => SCHEMA_KEY_TOKENS.has(t));
}

export function detectPiiInPayload(payload: unknown): {
  hasPii: boolean;
  offenders: string[];
} {
  const offenders: string[] = [];
  const seenOffenders = new Set<string>();
  const addOffender = (entry: string) => {
    if (!seenOffenders.has(entry) && offenders.length < 16) {
      seenOffenders.add(entry);
      offenders.push(entry);
    }
  };

  function visit(node: unknown, path: string, insideSchema: boolean, depth: number): void {
    if (depth > 24 || node === null || node === undefined) return;
    if (typeof node === "string") {
      if (insideSchema && isForbiddenPiiIdentifier(node)) {
        addOffender(`${path}=${node}`);
      } else if (isRawPiiValue(node)) {
        addOffender(`${path}(raw_pii_value)`);
      }
      return;
    }
    if (Array.isArray(node)) {
      for (let i = 0; i < node.length; i++) {
        visit(node[i], `${path}[${i}]`, insideSchema, depth + 1);
      }
      return;
    }
    if (typeof node === "object") {
      for (const [k, v] of Object.entries(node as Record<string, unknown>)) {
        const nextPath = `${path}.${k}`;
        if (isForbiddenPiiIdentifier(k)) {
          addOffender(nextPath);
        }
        visit(v, nextPath, insideSchema || isSchemaKey(k), depth + 1);
      }
    }
  }

  visit(payload, "$", false, 0);
  return { hasPii: offenders.length > 0, offenders };
}

export function isPiiForbiddenError(err: unknown): boolean {
  if (!err) return false;
  if (typeof err === "string") return err.includes("PII_COLUMN_FORBIDDEN");
  if (typeof err === "object") {
    const rec = err as { code?: unknown; message?: unknown };
    if (typeof rec.code === "string" && rec.code.includes("PII_COLUMN_FORBIDDEN")) return true;
    if (typeof rec.message === "string" && rec.message.includes("PII_COLUMN_FORBIDDEN")) return true;
  }
  return false;
}

// ---------------------------------------------------------------------------
// Optional JSON Input Parsers
// ---------------------------------------------------------------------------
export function parseOptionalJsonPayload(
  raw: string,
  fieldLabel: string,
): { value: unknown | undefined; error: string | null } {
  const trimmed = raw.trim();
  if (!trimmed) return { value: undefined, error: null };
  try {
    return { value: JSON.parse(trimmed), error: null };
  } catch {
    return {
      value: undefined,
      error: `${fieldLabel} JSON 解析失败，请检查括号与双引号格式。`,
    };
  }
}

export function parseTransitFeedInput(
  rawText: string,
  zipBase64 = "",
): {
  transit_network?: Record<string, unknown>;
  gtfs_zip_base64?: string;
  error: string | null;
} {
  const cleanZip = zipBase64.trim();
  if (cleanZip) {
    return { gtfs_zip_base64: cleanZip, error: null };
  }
  const trimmed = rawText.trim();
  if (!trimmed) return { error: null };
  if (trimmed.startsWith("{")) {
    try {
      const parsed: unknown = JSON.parse(trimmed);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        return { transit_network: parsed as Record<string, unknown>, error: null };
      }
      return { error: "公交线网 JSON 必须为对象结构（含 stops / lines）。" };
    } catch {
      return { error: "公交线网 JSON 解析失败，请检查括号与双引号格式。" };
    }
  }
  const compactB64 = trimmed.replace(/\s+/g, "");
  if (compactB64.length >= 16 && /^[A-Za-z0-9+/]+=*$/.test(compactB64)) {
    return { gtfs_zip_base64: compactB64, error: null };
  }
  return { error: "请输入合法的公交线网 JSON 对象，或上传 GTFS ZIP 文件 / Base64 字符串。" };
}

export function parseEpochYear(raw: string): { year: number | null; error: string | null } {
  const trimmed = raw.trim();
  if (!trimmed) return { year: null, error: "请填写历史时期年份（1800–2100）。" };
  const num = Number(trimmed);
  if (!Number.isInteger(num) || num < 1800 || num > 2100) {
    return { year: null, error: "历史时期年份须为 1800 至 2100 之间的整数。" };
  }
  return { year: num, error: null };
}

export function parseVitalityInputJson(raw: string): {
  records?: unknown[] | Record<string, unknown>;
  zones?: unknown;
  columns?: unknown;
  metadata?: Record<string, unknown>;
  error: string | null;
  piiOffenders: string[];
} {
  const trimmed = raw.trim();
  if (!trimmed) return { error: null, piiOffenders: [] };
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return {
      error: "聚合活力 JSON 格式无效，请输入聚合记录数组或对象。",
      piiOffenders: [],
    };
  }

  const pii = detectPiiInPayload(parsed);

  if (Array.isArray(parsed)) {
    return { records: parsed, error: null, piiOffenders: pii.offenders };
  }
  if (parsed && typeof parsed === "object") {
    const obj = parsed as Record<string, unknown>;
    if (obj.type === "FeatureCollection" || obj.type === "Feature") {
      return { records: obj, error: null, piiOffenders: pii.offenders };
    }
    const recordsVal =
      Array.isArray(obj.records) ||
      (obj.records &&
        typeof obj.records === "object" &&
        !Array.isArray(obj.records) &&
        ((obj.records as Record<string, unknown>).type === "FeatureCollection" ||
          (obj.records as Record<string, unknown>).type === "Feature"))
        ? (obj.records as unknown[] | Record<string, unknown>)
        : undefined;
    const hasRecognized =
      recordsVal !== undefined ||
      obj.zones !== undefined ||
      obj.columns !== undefined ||
      (obj.metadata !== undefined &&
        obj.metadata !== null &&
        typeof obj.metadata === "object" &&
        !Array.isArray(obj.metadata));
    if (!hasRecognized) {
      return {
        error:
          "聚合活力 JSON 对象需包含 records / zones / columns / metadata，或直接传入聚合数组或 GeoJSON FeatureCollection。",
        piiOffenders: pii.offenders,
      };
    }
    return {
      ...(recordsVal !== undefined ? { records: recordsVal } : {}),
      ...(obj.zones !== undefined ? { zones: obj.zones } : {}),
      ...(obj.columns !== undefined ? { columns: obj.columns } : {}),
      ...(obj.metadata && typeof obj.metadata === "object" && !Array.isArray(obj.metadata)
        ? { metadata: obj.metadata as Record<string, unknown> }
        : {}),
      error: null,
      piiOffenders: pii.offenders,
    };
  }
  return {
    error: "聚合活力数据须为 JSON 数组（聚合记录列表）或 JSON 对象。",
    piiOffenders: pii.offenders,
  };
}

// ---------------------------------------------------------------------------
// Overlay Normalizer & Semantic Legend Builder
// ---------------------------------------------------------------------------
export function normalizeHealthOverlay(
  fc: GeoJsonFeatureCollection | null | undefined,
  source: HealthOverlaySource,
): GeoJsonFeatureCollection | null {
  if (!fc || !Array.isArray(fc.features) || fc.features.length === 0) return null;
  const features: GeoJsonFeature[] = [];
  for (let i = 0; i < fc.features.length; i++) {
    const f = fc.features[i];
    if (!f?.geometry?.coordinates) continue;
    const props: Record<string, unknown> = { ...(f.properties ?? {}) };
    const existingRef = String(
      props.feature_ref ??
        props.stop_id ??
        props.facility_id ??
        props.zone_id ??
        props.building_id ??
        props.parcel_id ??
        f.id ??
        "",
    ).trim();
    props.feature_ref = existingRef || `${source}_${i + 1}`;
    features.push({
      type: "Feature",
      id: f.id ?? String(props.feature_ref),
      geometry: f.geometry,
      properties: props,
    });
  }
  return features.length > 0 ? { type: "FeatureCollection", features } : null;
}

export function buildHealthOverlayLegend(
  source: HealthOverlaySource,
): Array<{ label: string; rgb: [number, number, number] }> {
  switch (source) {
    case "transit":
      return [
        { label: "15分钟等时圈", rgb: [2, 132, 199] },
        { label: "30分钟等时圈", rgb: [14, 165, 233] },
        { label: "45分钟等时圈", rgb: [56, 189, 248] },
        { label: "轨交站点", rgb: [79, 70, 229] },
        { label: "BRT站点", rgb: [8, 145, 178] },
        { label: "常规公交站", rgb: [100, 116, 139] },
      ];
    case "e2sfca":
      return [
        { label: "供需缺口地块", rgb: [234, 88, 12] },
        { label: "超负荷设施", rgb: [220, 38, 38] },
        { label: "容量充足设施", rgb: [22, 163, 74] },
      ];
    case "vitality":
      return [
        { label: "全天候均衡", rgb: [22, 163, 74] },
        { label: "过渡混合区", rgb: [124, 58, 237] },
        { label: "夜间空城", rgb: [220, 38, 38] },
        { label: "睡城外流", rgb: [217, 119, 6] },
        { label: "低活力区", rgb: [100, 116, 139] },
      ];
    case "morphology":
      return [
        { label: "历史留存肌理", rgb: [5, 150, 105] },
        { label: "改扩建肌理", rgb: [217, 119, 6] },
        { label: "已拆除肌理", rgb: [220, 38, 38] },
        { label: "新建建筑", rgb: [37, 99, 235] },
      ];
  }
}

// ---------------------------------------------------------------------------
// 4-Dimension Scorecard Summary Aggregation
// ---------------------------------------------------------------------------
export interface HealthScorecardDimensionItem {
  key: HealthOverlaySource;
  dimensionId: string;
  title: string;
  status: HealthStatus;
  summaryText: string;
  hasOverlay: boolean;
}

export interface HealthScorecardSummary {
  completedDimensions: number;
  totalDimensions: number;
  completionPct: number;
  overallTone: HealthStatus;
  overallLabel: string;
  missingDimensions: string[];
  dimensions: HealthScorecardDimensionItem[];
}

export function summarizeHealthScorecard(
  scorecard: HealthScorecardGetResponse | null | undefined,
  live?: {
    transit?: TransitIsochroneResponse | null;
    e2sfca?: FacilityE2sfcaResponse | null;
    vitality?: VitalityTidalResponse | null;
    morphology?: MorphologyEvolutionResponse | null;
  },
): HealthScorecardSummary {
  const transit = live?.transit !== undefined ? live.transit : scorecard?.transit_isochrone ?? null;
  const e2sfca = live?.e2sfca !== undefined ? live.e2sfca : scorecard?.facility_e2sfca ?? null;
  const vitality = live?.vitality !== undefined ? live.vitality : scorecard?.vitality_tidal ?? null;
  const morphology =
    live?.morphology !== undefined ? live.morphology : scorecard?.morphology_evolution ?? null;

  const transitDone = Boolean(transit && transit.status !== "insufficient_data");
  const transitAlert = transitDone && (transit?.status === "blocked" || hasNighttimeTransitDesert(transit));
  const transitStatus: HealthStatus = !transitDone
    ? "insufficient_data"
    : transitAlert
    ? "blocked"
    : "ok";

  const e2sfcaRaw = e2sfca?.overall_status ?? e2sfca?.status;
  const e2sfcaDone = Boolean(e2sfca && e2sfcaRaw !== "insufficient_data");
  const e2sfcaAlert =
    e2sfcaDone &&
    (e2sfcaRaw === "blocked" || (e2sfca?.overloaded_facility_ids?.length ?? 0) > 0);
  const e2sfcaStatus: HealthStatus = !e2sfcaDone
    ? "insufficient_data"
    : e2sfcaAlert
    ? "blocked"
    : "ok";

  const vitalityDone = Boolean(vitality && vitality.status !== "insufficient_data");
  const vitalityAlert =
    vitalityDone &&
    (vitality?.status === "blocked" ||
      vitality?.district_typology === "daytime_cbd_hollow_night" ||
      (vitality?.hollow_night_zone_ids?.length ?? 0) > 0);
  const vitalityStatus: HealthStatus = !vitalityDone
    ? "insufficient_data"
    : vitalityAlert
    ? "blocked"
    : "ok";

  const morphDone = Boolean(morphology && morphology.status !== "insufficient_data");
  const morphStatus: HealthStatus = !morphDone
    ? "insufficient_data"
    : morphology?.status === "blocked"
    ? "blocked"
    : "ok";

  const dimensions: HealthScorecardDimensionItem[] = [
    {
      key: "transit",
      dimensionId: "transit_isochrone",
      title: HEALTH_DIMENSION_LABELS.transit_isochrone,
      status: transitStatus,
      summaryText: transitDone
        ? `45分覆盖 ${formatHealthAreaKm2(transit?.reach_area_45min_km2)} · 轨交 ${formatHealthPercent(transit?.rail_800m_population_or_plot_coverage_pct)}`
        : HEALTH_MISSING_LABEL,
      hasOverlay: Boolean(transit?.overlay_geojson?.features?.length),
    },
    {
      key: "e2sfca",
      dimensionId: "facility_e2sfca",
      title: HEALTH_DIMENSION_LABELS.facility_e2sfca,
      status: e2sfcaStatus,
      summaryText: e2sfcaDone
        ? `供需比 ${formatHealthMetric(e2sfca?.supply_demand_ratio)} · 超载 ${e2sfca?.overloaded_facility_ids?.length ?? 0}`
        : HEALTH_MISSING_LABEL,
      hasOverlay: Boolean(e2sfca?.overlay_geojson?.features?.length),
    },
    {
      key: "vitality",
      dimensionId: "vitality_tidal",
      title: HEALTH_DIMENSION_LABELS.vitality_tidal,
      status: vitalityStatus,
      summaryText: vitalityDone
        ? `${vitalityTypologyMeta(vitality?.district_typology).label} · 夜间留存 ${formatHealthPercent(vitality?.district_metrics?.night_vitality_retention_pct)}`
        : HEALTH_MISSING_LABEL,
      hasOverlay: Boolean(vitality?.overlay_geojson?.features?.length),
    },
    {
      key: "morphology",
      dimensionId: "morphology_evolution",
      title: HEALTH_DIMENSION_LABELS.morphology_evolution,
      status: morphStatus,
      summaryText: morphDone
        ? `留存 ${formatHealthPercent(morphology?.historic_fabric_survival_pct)} · 粗化 ${formatHealthMultiplier(morphology?.mean_footprint_coarsening_ratio)}`
        : HEALTH_MISSING_LABEL,
      hasOverlay: Boolean(morphology?.overlay_geojson?.features?.length),
    },
  ];

  const totalDimensions =
    typeof scorecard?.total_dimensions === "number" &&
    Number.isFinite(scorecard.total_dimensions) &&
    scorecard.total_dimensions > 0
      ? scorecard.total_dimensions
      : 4;
  const completedDimensions = dimensions.filter((d) => d.status !== "insufficient_data").length;
  const completionPct = Math.min(100, Math.round((completedDimensions / totalDimensions) * 100));
  const missingDimensions = dimensions
    .filter((d) => d.status === "insufficient_data")
    .map((d) => d.dimensionId);
  const hasAnyBlocked = dimensions.some((d) => d.status === "blocked");

  let overallTone: HealthStatus = "insufficient_data";
  let overallLabel = "待开展动态体检";
  if (hasAnyBlocked) {
    overallTone = "blocked";
    overallLabel = "存在体检短板预警";
  } else if (completedDimensions >= totalDimensions) {
    overallTone = "ok";
    overallLabel = `${completedDimensions}/${totalDimensions} 体检完成`;
  } else if (completedDimensions > 0) {
    overallTone = "insufficient_data";
    overallLabel = `已完成 ${completedDimensions}/${totalDimensions} 维度`;
  }

  return {
    completedDimensions,
    totalDimensions,
    completionPct,
    overallTone,
    overallLabel,
    missingDimensions,
    dimensions,
  };
}
