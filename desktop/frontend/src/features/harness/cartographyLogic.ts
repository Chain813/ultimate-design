import type {
  CartographyArtifactItem,
  CartographyArtifactKind,
  CartographyArtifactsCounts,
  CartographyArtifactsListResponse,
  ControlUnitIndicator,
  ElevationSide,
  StreetRoadClass,
  StreetZoneKind,
  StructureDiagramKind,
} from "./cartographyClient.ts";

export const MISSING_REGULATORY_LABEL = "未核定（待补录）";
export const MISSING_DATA_LABEL = "数据不足";
export const SECTION_WIDTH_TOLERANCE_M = 0.01;

export const CONTROL_SHEET_SCALE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "", label: "自动比例尺" },
  { value: "500", label: "1:500" },
  { value: "1000", label: "1:1000" },
  { value: "2000", label: "1:2000" },
  { value: "5000", label: "1:5000" },
  { value: "10000", label: "1:10000" },
];

export const STREET_ROAD_CLASS_OPTIONS: Array<{ value: StreetRoadClass; label: string }> = [
  { value: "arterial", label: "主干路 (Arterial)" },
  { value: "collector", label: "次干路 (Collector)" },
  { value: "branch", label: "支路 (Branch)" },
  { value: "pedestrian_alley", label: "步行街/巷 (Pedestrian Alley)" },
];

export const STREET_ZONE_KIND_OPTIONS: Array<{
  value: StreetZoneKind;
  label: string;
  defaultWidthM: number;
  defaultOutsideRedline?: boolean;
}> = [
  { value: "frontage", label: "建筑退线前区", defaultWidthM: 3.0, defaultOutsideRedline: true },
  { value: "sidewalk", label: "人行道", defaultWidthM: 3.0 },
  { value: "amenity_tree", label: "树池设施带", defaultWidthM: 1.5 },
  { value: "cycle_track", label: "非机动车道", defaultWidthM: 2.5 },
  { value: "green_buffer", label: "绿化隔离带", defaultWidthM: 1.5 },
  { value: "motor_lane", label: "机动车道", defaultWidthM: 3.5 },
  { value: "bus_lane", label: "公交专用道", defaultWidthM: 3.5 },
  { value: "median", label: "中央分隔带", defaultWidthM: 2.0 },
  { value: "parking_bay", label: "路侧停车带", defaultWidthM: 2.5 },
];

export const ELEVATION_SIDE_OPTIONS: Array<{ value: ElevationSide; label: string }> = [
  { value: "north", label: "北侧立面" },
  { value: "south", label: "南侧立面" },
  { value: "east", label: "东侧立面" },
  { value: "west", label: "西侧立面" },
  { value: "left", label: "左侧立面" },
  { value: "right", label: "右侧立面" },
];

export const DIAGRAM_KIND_OPTIONS: Array<{ value: StructureDiagramKind; label: string }> = [
  { value: "spatial_structure", label: "空间结构意向图 · 一轴两带多节点" },
  { value: "view_corridor_skyline", label: "视线通廊与天际线控制图" },
  { value: "slow_mobility_loop", label: "慢行绿道与公共空间环网图" },
  { value: "renewal_action_map", label: "城市更新分类行动图" },
];

export const CARTOGRAPHY_KIND_LABELS: Record<CartographyArtifactKind, string> = {
  control_unit_sheet: "控规法定图则卡",
  street_section: "街道横断面",
  streetscape_elevation: "街景立面天际线",
  structure_diagram: "空间结构意向图",
};

export interface SectionZoneDraft {
  id?: string;
  kind: string;
  width_m: number | string;
  label?: string;
  outside_redline?: boolean;
}

/** Default 18m balanced branch street section (sum of in-redline zones === 18.00 m). */
export const DEFAULT_STREET_ZONES: SectionZoneDraft[] = [
  { id: "z1", kind: "sidewalk", width_m: 3.0, label: "西侧人行道", outside_redline: false },
  { id: "z2", kind: "cycle_track", width_m: 2.5, label: "西侧非机动车道", outside_redline: false },
  { id: "z3", kind: "motor_lane", width_m: 3.5, label: "南向机动车道", outside_redline: false },
  { id: "z4", kind: "motor_lane", width_m: 3.5, label: "北向机动车道", outside_redline: false },
  { id: "z5", kind: "cycle_track", width_m: 2.5, label: "东侧非机动车道", outside_redline: false },
  { id: "z6", kind: "sidewalk", width_m: 3.0, label: "东侧人行道", outside_redline: false },
];

export const DEFAULT_DIAGRAM_SPEC_JSON = JSON.stringify(
  {
    axes: [{ label: "主要活力发展轴", style: "primary", road_refs: [] }],
    cores: [{ label: "公共核心节点", ref: "" }],
    clusters: [],
  },
  null,
  2,
);

// ---------------------------------------------------------------------------
// Internal numeric helpers
// ---------------------------------------------------------------------------
function roundDigits(value: number, digits: number): number {
  const factor = 10 ** digits;
  const rounded = Math.round(value * factor) / factor;
  return Object.is(rounded, -0) || rounded === 0 ? 0 : rounded;
}

function parseFiniteNum(raw: number | string | null | undefined): number | null {
  if (raw === null || raw === undefined) return null;
  if (typeof raw === "number") return Number.isFinite(raw) ? raw : null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const num = Number(trimmed);
  return Number.isFinite(num) ? num : null;
}

// ---------------------------------------------------------------------------
// 1. Live Street Section Width Conservation Validator
// ---------------------------------------------------------------------------
export interface SectionWidthValidationResult {
  validInput: boolean;
  conserved: boolean;
  redlineWidthM: number | null;
  redlineZoneSumM: number;
  outsideLeftSumM: number;
  outsideRightSumM: number;
  effectiveLeftSetbackM: number;
  effectiveRightSetbackM: number;
  totalCorridorWidthM: number | null;
  widthDeltaM: number | null;
  inRedlineCount: number;
  placementError: string | null;
  zoneError: string | null;
  tone: "ok" | "blocked" | "insufficient_data";
  badgeText: string;
}

export function validateSectionWidthConservation(
  redlineWidthInput: number | string | null | undefined,
  zones: SectionZoneDraft[],
  leftSetbackInput: number | string | null | undefined = 0,
  rightSetbackInput: number | string | null | undefined = 0,
): SectionWidthValidationResult {
  const redlineNum = parseFiniteNum(redlineWidthInput);
  const leftSetbackRaw = parseFiniteNum(leftSetbackInput);
  const rightSetbackRaw = parseFiniteNum(rightSetbackInput);
  const leftSetbackM = leftSetbackRaw !== null && leftSetbackRaw >= 0 ? leftSetbackRaw : 0;
  const rightSetbackM = rightSetbackRaw !== null && rightSetbackRaw >= 0 ? rightSetbackRaw : 0;

  if (redlineNum === null || redlineNum <= 0) {
    return {
      validInput: false,
      conserved: false,
      redlineWidthM: null,
      redlineZoneSumM: 0,
      outsideLeftSumM: 0,
      outsideRightSumM: 0,
      effectiveLeftSetbackM: roundDigits(leftSetbackM, 4),
      effectiveRightSetbackM: roundDigits(rightSetbackM, 4),
      totalCorridorWidthM: null,
      widthDeltaM: null,
      inRedlineCount: 0,
      placementError: null,
      zoneError: "请填写大于 0 的规划道路红线宽度。",
      tone: "insufficient_data",
      badgeText: "红线宽度未填或无效（待补录）",
    };
  }

  if (!Array.isArray(zones) || zones.length === 0) {
    return {
      validInput: false,
      conserved: false,
      redlineWidthM: roundDigits(redlineNum, 4),
      redlineZoneSumM: 0,
      outsideLeftSumM: 0,
      outsideRightSumM: 0,
      effectiveLeftSetbackM: roundDigits(leftSetbackM, 4),
      effectiveRightSetbackM: roundDigits(rightSetbackM, 4),
      totalCorridorWidthM: roundDigits(redlineNum + leftSetbackM + rightSetbackM, 4),
      widthDeltaM: roundDigits(-redlineNum, 4),
      inRedlineCount: 0,
      placementError: null,
      zoneError: "至少需要 1 个红线内断面功能带。",
      tone: "blocked",
      badgeText: `红线宽 ${redlineNum.toFixed(2)} m · 分区合计 0.00 m（缺少功能带）`,
    };
  }

  const parsedWidths: Array<{ width: number; outside: boolean }> = [];
  let zoneError: string | null = null;

  for (let i = 0; i < zones.length; i++) {
    const z = zones[i];
    const w = parseFiniteNum(z?.width_m);
    if (w === null || w <= 0) {
      zoneError = `第 ${i + 1} 带宽度须为大于 0 的有效数值。`;
      parsedWidths.push({ width: 0, outside: Boolean(z?.outside_redline) });
    } else {
      parsedWidths.push({ width: w, outside: Boolean(z?.outside_redline) });
    }
  }

  const inRedlineIndices: number[] = [];
  for (let i = 0; i < parsedWidths.length; i++) {
    if (!parsedWidths[i].outside) inRedlineIndices.push(i);
  }

  if (inRedlineIndices.length === 0) {
    return {
      validInput: false,
      conserved: false,
      redlineWidthM: roundDigits(redlineNum, 4),
      redlineZoneSumM: 0,
      outsideLeftSumM: roundDigits(parsedWidths.reduce((s, item) => s + item.width, 0), 4),
      outsideRightSumM: 0,
      effectiveLeftSetbackM: roundDigits(leftSetbackM, 4),
      effectiveRightSetbackM: roundDigits(rightSetbackM, 4),
      totalCorridorWidthM: roundDigits(redlineNum + leftSetbackM + rightSetbackM, 4),
      widthDeltaM: roundDigits(-redlineNum, 4),
      inRedlineCount: 0,
      placementError: "至少需保留 1 个红线内功能带。",
      zoneError,
      tone: "blocked",
      badgeText: `红线宽 ${redlineNum.toFixed(2)} m · 分区合计 0.00 m（无红线内功能带）`,
    };
  }

  const firstIn = inRedlineIndices[0];
  const lastIn = inRedlineIndices[inRedlineIndices.length - 1];
  let placementError: string | null = null;
  for (let i = firstIn; i <= lastIn; i++) {
    if (parsedWidths[i].outside) {
      placementError = "红线外退线前区仅可置于断面最左侧或最右侧，不得夹在红线内。";
      break;
    }
  }

  let outsideLeftSum = 0;
  for (let i = 0; i < firstIn; i++) outsideLeftSum += parsedWidths[i].width;
  let redlineSum = 0;
  for (let i = firstIn; i <= lastIn; i++) {
    if (!parsedWidths[i].outside) redlineSum += parsedWidths[i].width;
  }
  let outsideRightSum = 0;
  for (let i = lastIn + 1; i < parsedWidths.length; i++) outsideRightSum += parsedWidths[i].width;

  const redlineWidthRounded = roundDigits(redlineNum, 4);
  const redlineZoneSumM = roundDigits(redlineSum, 4);
  const outsideLeftSumM = roundDigits(outsideLeftSum, 4);
  const outsideRightSumM = roundDigits(outsideRightSum, 4);
  const effectiveLeftSetbackM = roundDigits(Math.max(leftSetbackM, outsideLeftSumM), 4);
  const effectiveRightSetbackM = roundDigits(Math.max(rightSetbackM, outsideRightSumM), 4);
  const totalCorridorWidthM = roundDigits(
    redlineWidthRounded + effectiveLeftSetbackM + effectiveRightSetbackM,
    4,
  );
  const widthDeltaM = roundDigits(redlineZoneSumM - redlineWidthRounded, 4);

  const validInput = zoneError === null && placementError === null;
  const conserved = validInput && Math.abs(widthDeltaM) <= SECTION_WIDTH_TOLERANCE_M;

  let badgeText: string;
  if (placementError) {
    badgeText = `分区排布错误：${placementError}`;
  } else if (zoneError) {
    badgeText = `参数错误：${zoneError}`;
  } else if (conserved) {
    badgeText = `红线宽 ${redlineWidthRounded.toFixed(2)} m · 分区合计 ${redlineZoneSumM.toFixed(2)} m（偏差 ${widthDeltaM >= 0 ? "+" : ""}${widthDeltaM.toFixed(2)} m · 守恒通过）`;
  } else {
    const gap = Math.abs(widthDeltaM).toFixed(2);
    const actionText = widthDeltaM < 0 ? `需补足 ${gap} m` : `超出 ${gap} m`;
    badgeText = `红线宽 ${redlineWidthRounded.toFixed(2)} m · 分区合计 ${redlineZoneSumM.toFixed(2)} m（偏差 ${widthDeltaM >= 0 ? "+" : ""}${widthDeltaM.toFixed(2)} m · ${actionText}）`;
  }

  return {
    validInput,
    conserved,
    redlineWidthM: redlineWidthRounded,
    redlineZoneSumM,
    outsideLeftSumM,
    outsideRightSumM,
    effectiveLeftSetbackM,
    effectiveRightSetbackM,
    totalCorridorWidthM,
    widthDeltaM,
    inRedlineCount: inRedlineIndices.length,
    placementError,
    zoneError,
    tone: conserved ? "ok" : "blocked",
    badgeText,
  };
}

// ---------------------------------------------------------------------------
// 2. D/H Street Canyon Spatial Enclosure Classifier (C3 Honest)
// ---------------------------------------------------------------------------
export type CanyonEnclosureTone = "ok" | "warn" | "neutral" | "insufficient_data";

export interface CanyonEnclosureResult {
  ratio: number | null;
  avgHeightM: number | null;
  label: string;
  tone: CanyonEnclosureTone;
  display: string;
}

export function classifyStreetCanyonRatio(
  ratio: number | null | undefined,
): Omit<CanyonEnclosureResult, "avgHeightM"> {
  if (typeof ratio !== "number" || !Number.isFinite(ratio) || ratio <= 0) {
    return {
      ratio: null,
      label: "未提供两侧建筑高度（待补录）",
      tone: "insufficient_data",
      display: MISSING_DATA_LABEL,
    };
  }
  const rounded = roundDigits(ratio, 3);
  if (rounded < 1.0) {
    return {
      ratio: rounded,
      label: "紧凑亲密",
      tone: "warn",
      display: `D/H = ${rounded.toFixed(2)} · 紧凑亲密`,
    };
  }
  if (rounded <= 2.0) {
    return {
      ratio: rounded,
      label: "宜人街谷",
      tone: "ok",
      display: `D/H = ${rounded.toFixed(2)} · 宜人街谷`,
    };
  }
  if (rounded <= 3.0) {
    return {
      ratio: rounded,
      label: "适度开敞",
      tone: "neutral",
      display: `D/H = ${rounded.toFixed(2)} · 适度开敞`,
    };
  }
  return {
    ratio: rounded,
    label: "开敞疏离",
    tone: "warn",
    display: `D/H = ${rounded.toFixed(2)} · 开敞疏离`,
  };
}

export function computeStreetCanyonEnclosure(
  totalCorridorWidthM: number | null | undefined,
  leftBuildingHM: number | null | undefined,
  rightBuildingHM: number | null | undefined,
): CanyonEnclosureResult {
  if (
    typeof totalCorridorWidthM !== "number" ||
    !Number.isFinite(totalCorridorWidthM) ||
    totalCorridorWidthM <= 0
  ) {
    return { ...classifyStreetCanyonRatio(null), avgHeightM: null };
  }
  const provided: number[] = [];
  for (const h of [leftBuildingHM, rightBuildingHM]) {
    if (typeof h === "number" && Number.isFinite(h) && h >= 0) {
      provided.push(h);
    }
  }
  if (provided.length === 0) {
    return { ...classifyStreetCanyonRatio(null), avgHeightM: null };
  }
  const avgHeightM = roundDigits(
    provided.reduce((acc, v) => acc + v, 0) / provided.length,
    3,
  );
  const hMean = Math.max(1.0, avgHeightM);
  const ratio = roundDigits(totalCorridorWidthM / hMean, 3);
  return {
    ...classifyStreetCanyonRatio(ratio),
    avgHeightM,
  };
}

// ---------------------------------------------------------------------------
// 3. C3 Honest Regulatory Indicator Badge & Metric Formatters
// ---------------------------------------------------------------------------
export function formatCartographyMetric(
  value: number | null | undefined,
  unit = "",
  digits = 2,
  missingLabel = MISSING_DATA_LABEL,
): string {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return missingLabel;
  }
  const normalized = roundDigits(value, digits);
  return `${normalized}${unit}`;
}

export function formatContinuityRatioPct(
  ratio: number | null | undefined,
  digits = 1,
  missingLabel = MISSING_DATA_LABEL,
): string {
  if (typeof ratio !== "number" || !Number.isFinite(ratio)) {
    return missingLabel;
  }
  return `${roundDigits(ratio * 100, digits)}%`;
}

export interface FormattedRegulatoryBadge {
  key: string;
  label: string;
  display: string;
  missing: boolean;
  verified: boolean;
  sourceLabel: string;
  tone: "ok" | "warn" | "neutral";
}

function mapRegulatorySourceLabel(source: string | null | undefined, verified: boolean): string {
  const norm = String(source ?? "").trim().toLowerCase();
  if (norm === "locked_ledger" || norm === "planning_conditions_ledger") return "法定条件锁定";
  if (norm === "mixed_locked_and_caller_unverified") return "部分锁定 / 待核定";
  if (norm === "caller_unverified" || norm === "caller") return "人工录入（未核定）";
  if (norm === "derived" || norm === "geometry") return "几何实测核算";
  if (norm === "missing" || !norm) return "待补录";
  return verified ? "已核定" : norm;
}

export function formatRegulatoryIndicatorBadge(
  indicator: ControlUnitIndicator,
): FormattedRegulatoryBadge {
  const rawVal = indicator.value;
  const rawDisplay = typeof indicator.display === "string" ? indicator.display.trim() : "";
  const valueIsMissing =
    rawVal === null ||
    rawVal === undefined ||
    (typeof rawVal === "string" && rawVal.trim() === "") ||
    (typeof rawVal === "number" && !Number.isFinite(rawVal));
  const displaySaysMissing = rawDisplay === "" || rawDisplay === MISSING_REGULATORY_LABEL;

  if (valueIsMissing || (displaySaysMissing && rawVal !== 0 && rawVal !== "0")) {
    return {
      key: indicator.key,
      label: indicator.label,
      display: MISSING_REGULATORY_LABEL,
      missing: true,
      verified: false,
      sourceLabel: "待补录",
      tone: "warn",
    };
  }

  const display = rawDisplay || String(rawVal);
  const verified = Boolean(indicator.verified);
  return {
    key: indicator.key,
    label: indicator.label,
    display,
    missing: false,
    verified,
    sourceLabel: mapRegulatorySourceLabel(indicator.source, verified),
    tone: verified ? "ok" : "neutral",
  };
}

// ---------------------------------------------------------------------------
// 4. C2 Client-Side Zero-Raw-Coordinate Pre-Check (Mirrors structure_diagrams.py)
// ---------------------------------------------------------------------------
const FORBIDDEN_COORD_KEYS = new Set<string>([
  "coordinates",
  "geometry",
  "geom",
  "coords",
  "lon",
  "lat",
  "lng",
  "longitude",
  "latitude",
  "x",
  "y",
  "point",
  "points",
  "polygon",
  "linestring",
  "bbox",
  "wkt",
  "geojson",
]);

const FORBIDDEN_KEY_TOKENS = new Set<string>([
  "x",
  "y",
  "xy",
  "xyz",
  "lon",
  "lat",
  "lng",
  "longitude",
  "latitude",
  "coord",
  "coords",
  "coordinate",
  "coordinates",
  "xcoord",
  "ycoord",
  "boundingbox",
  "geom",
  "geometry",
  "geojson",
  "point",
  "points",
  "polygon",
  "polygons",
  "linestring",
  "multipoint",
  "multilinestring",
  "multipolygon",
  "geometrycollection",
  "bbox",
  "wkt",
  "ewkt",
  "latlng",
  "lonlat",
  "lnglat",
]);

const FORBIDDEN_COLLAPSED_KEYS = new Set<string>([
  "geojson",
  "boundingbox",
  "latlng",
  "lonlat",
  "lnglat",
  "xcoord",
  "ycoord",
  "linestring",
  "multipolygon",
  "multilinestring",
  "multipoint",
  "geometrycollection",
]);

const REF_FIELD_NAMES = new Set<string>([
  "ref",
  "refs",
  "parcel_ref",
  "parcel_refs",
  "road_ref",
  "road_refs",
  "anchor_id",
  "anchor_ids",
  "building_id",
  "building_ids",
  "from_ref",
  "to_ref",
  "target_ref",
  "member_refs",
  "via_refs",
  "toward_ref",
]);

const SCI_NUM_STR = String.raw`[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?`;
const WKT_RE =
  /(?:\bSRID\s*=\s*\d+\s*;\s*)?\b(?:MULTI)?(?:POINT|LINESTRING|POLYGON|GEOMETRYCOLLECTION)\s*(?:Z|M|ZM)?\s*\(/i;
const NUMERIC_LITERAL_RE = new RegExp(
  `^\\s*(?:${SCI_NUM_STR}|[+-]?(?:nan|inf|infinity))\\s*$`,
  "i",
);
const UNSIGNED_INT_ID_RE = /^\d+$/;
const SPACE_SEP_DECIMAL_PAIR_RE =
  /^\s*[+-]?(?:\d+\.\d+|\.\d+)(?:[eE][+-]?\d+)?\s+[+-]?(?:\d+\.\d+|\.\d+)(?:[eE][+-]?\d+)?\s*$/;
const COORD_PAIR_STR_RE = new RegExp(
  `^\\s*[\\[\\(]?\\s*${SCI_NUM_STR}\\s*,\\s*${SCI_NUM_STR}(?:\\s*,\\s*${SCI_NUM_STR})*\\s*[\\]\\)]?\\s*$`,
);
const EMBEDDED_COORD_PAIR_RE = new RegExp(
  `(?:[\\[\\(]\\s*${SCI_NUM_STR}\\s*,\\s*${SCI_NUM_STR}(?:\\s*,\\s*${SCI_NUM_STR})*\\s*[\\]\\)]|(?<![A-Za-z0-9_.+-])(?:[+-]?(?:\\d+\\.\\d*|\\.\\d+)(?:[eE][+-]?\\d+)?|[+-]?\\d+[eE][+-]?\\d+)\\s*,\\s*${SCI_NUM_STR}(?![A-Za-z0-9_.+-]))`,
);
const KEY_CAMEL_TOKEN_RE = /[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]?[a-z]+|\d+/g;

function isForbiddenCoordKey(rawKey: string): boolean {
  const norm = rawKey.normalize("NFKC").trim();
  const lowered = norm.toLowerCase();
  if (FORBIDDEN_COORD_KEYS.has(lowered)) return true;
  const collapsed = lowered.replace(/[^a-z0-9]+/g, "");
  if (FORBIDDEN_COLLAPSED_KEYS.has(collapsed)) return true;
  for (const chunk of norm.split(/[^A-Za-z0-9]+/)) {
    if (!chunk) continue;
    const tokens = chunk.match(KEY_CAMEL_TOKEN_RE) ?? [];
    for (const tok of tokens) {
      if (FORBIDDEN_KEY_TOKENS.has(tok.toLowerCase())) return true;
    }
  }
  return false;
}

function isNumericLike(val: unknown): boolean {
  if (typeof val === "number") return true;
  if (typeof val === "string") {
    const norm = val.normalize("NFKC").trim();
    return norm.length > 0 && NUMERIC_LITERAL_RE.test(norm);
  }
  return false;
}

/** Inside ref lists, reject raw numbers and float/signed/sci strings while allowing OSM unsigned digit-only IDs like "518392014". */
function isCoordLikeNumericInRef(val: unknown): boolean {
  if (typeof val === "number") return true;
  if (typeof val === "string") {
    const norm = val.normalize("NFKC").trim();
    if (!norm || UNSIGNED_INT_ID_RE.test(norm)) return false;
    return NUMERIC_LITERAL_RE.test(norm);
  }
  return false;
}

export interface RawCoordCheckResult {
  hasRawCoords: boolean;
  offenders: string[];
  message: string | null;
}

export function detectRawCoordsInDiagramSpec(spec: unknown): RawCoordCheckResult {
  if (!spec || typeof spec !== "object" || Array.isArray(spec)) {
    return {
      hasRawCoords: true,
      offenders: ["$"],
      message: "RAW_COORDINATES_FORBIDDEN：语义结构图 spec 必须为 JSON 对象，禁止传入原始坐标数组。",
    };
  }

  const offenders: string[] = [];
  const seen = new Set<string>();
  const addOffender = (entry: string) => {
    if (!seen.has(entry) && offenders.length < 16) {
      seen.add(entry);
      offenders.push(entry);
    }
  };

  function walk(node: unknown, path: string, inRefField: boolean, depth: number): void {
    if (depth > 16) {
      addOffender(`${path}(depth_exceeded)`);
      return;
    }
    if (node === null || node === undefined) return;

    if (Array.isArray(node)) {
      const checker = inRefField ? isCoordLikeNumericInRef : isNumericLike;
      let numericCount = 0;
      for (const item of node) {
        if (checker(item)) numericCount++;
      }
      if (numericCount >= 2) {
        addOffender(`${path}(numeric_coord_array)`);
      }
      for (let i = 0; i < node.length; i++) {
        const item = node[i];
        const childPath = `${path}[${i}]`;
        if (inRefField && typeof item !== "string") {
          addOffender(`${childPath}(non_string_ref)`);
        }
        walk(item, childPath, inRefField, depth + 1);
      }
      return;
    }

    if (typeof node === "object") {
      for (const [k, v] of Object.entries(node as Record<string, unknown>)) {
        const childPath = path ? `${path}.${k}` : k;
        if (isForbiddenCoordKey(k)) {
          addOffender(childPath);
        }
        if (inRefField) {
          addOffender(`${childPath}(nested_object_in_ref)`);
        }
        const kNorm = k.normalize("NFKC").trim().toLowerCase();
        walk(v, childPath, REF_FIELD_NAMES.has(kNorm), depth + 1);
      }
      return;
    }

    if (typeof node === "string") {
      const cleaned = node.normalize("NFKC").trim();
      if (WKT_RE.test(cleaned)) {
        addOffender(`${path}(wkt_geometry)`);
      } else if (COORD_PAIR_STR_RE.test(cleaned) || EMBEDDED_COORD_PAIR_RE.test(cleaned)) {
        addOffender(`${path}(coord_pair_text)`);
      } else if (inRefField && SPACE_SEP_DECIMAL_PAIR_RE.test(cleaned)) {
        addOffender(`${path}(space_sep_coords)`);
      } else if (
        (cleaned.startsWith("{") && cleaned.endsWith("}")) ||
        (cleaned.startsWith("[") && cleaned.endsWith("]"))
      ) {
        try {
          const parsedEmbedded: unknown = JSON.parse(cleaned);
          if (parsedEmbedded && typeof parsedEmbedded === "object") {
            walk(parsedEmbedded, `${path}<json>`, false, depth + 1);
          }
        } catch {
          // ignore non-JSON bracketed text
        }
      }
      return;
    }

    if (inRefField) {
      addOffender(`${path}(non_string_ref)`);
    }
  }

  walk(spec, "$", false, 0);

  if (offenders.length > 0) {
    return {
      hasRawCoords: true,
      offenders,
      message: `RAW_COORDINATES_FORBIDDEN：前端零漂移防火墙已拦截疑似原始坐标或几何字段（${offenders.join("、")}）。请改用底图实体语义引用（parcel_ref / road_ref / building_id / anchor_id）。`,
    };
  }
  return { hasRawCoords: false, offenders: [], message: null };
}

export function parseDiagramSpecJson(raw: string): {
  spec: Record<string, unknown> | null;
  error: string | null;
  rawCoordOffenders: string[];
} {
  const trimmed = raw.trim();
  if (!trimmed) {
    return {
      spec: null,
      error: "请填写语义结构图 spec JSON（仅允许实体语义引用）。",
      rawCoordOffenders: [],
    };
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return {
      spec: null,
      error: "语义结构图 spec JSON 解析失败，请检查括号与双引号格式。",
      rawCoordOffenders: [],
    };
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return {
      spec: null,
      error: "RAW_COORDINATES_FORBIDDEN：语义结构图 spec 必须为 JSON 对象，禁止传入数组或原始坐标。",
      rawCoordOffenders: ["$"],
    };
  }
  const check = detectRawCoordsInDiagramSpec(parsed);
  if (check.hasRawCoords) {
    return {
      spec: null,
      error: check.message,
      rawCoordOffenders: check.offenders,
    };
  }
  return {
    spec: parsed as Record<string, unknown>,
    error: null,
    rawCoordOffenders: [],
  };
}

export function isRawCoordsForbiddenError(err: unknown): boolean {
  if (!err) return false;
  if (typeof err === "string") return err.includes("RAW_COORDINATES_FORBIDDEN");
  if (typeof err === "object") {
    const rec = err as { code?: unknown; message?: unknown };
    if (typeof rec.code === "string" && rec.code.includes("RAW_COORDINATES_FORBIDDEN")) return true;
    if (typeof rec.message === "string" && rec.message.includes("RAW_COORDINATES_FORBIDDEN")) {
      return true;
    }
  }
  return false;
}

// ---------------------------------------------------------------------------
// 5. Optional JSON Input Parsers & Warnings Formatter
// ---------------------------------------------------------------------------
export function parseOptionalCartographyJson(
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

export function parseOptionalObjectJson(
  raw: string,
  fieldLabel: string,
): { value: Record<string, unknown> | undefined; error: string | null } {
  const parsed = parseOptionalCartographyJson(raw, fieldLabel);
  if (parsed.error || parsed.value === undefined) {
    return { value: undefined, error: parsed.error };
  }
  if (parsed.value === null || typeof parsed.value !== "object" || Array.isArray(parsed.value)) {
    return { value: undefined, error: `${fieldLabel} 必须为 JSON 对象。` };
  }
  return { value: parsed.value as Record<string, unknown>, error: null };
}

export function formatCartographyWarning(warning: string | Record<string, unknown>): string {
  if (typeof warning === "string") return warning;
  if (warning && typeof warning === "object") {
    if (typeof warning.message === "string" && warning.message.trim()) {
      return warning.message.trim();
    }
    if (typeof warning.code === "string" && warning.code.trim()) {
      return warning.code.trim();
    }
    return JSON.stringify(warning);
  }
  return String(warning ?? "");
}

// ---------------------------------------------------------------------------
// 6. Status Metadata & Artifacts Archive Summarizer
// ---------------------------------------------------------------------------
export function artifactKindLabel(kind: string | null | undefined): string {
  if (!kind) return "制图成果";
  return CARTOGRAPHY_KIND_LABELS[kind as CartographyArtifactKind] ?? kind;
}

export function cartographyStatusMeta(status: string | null | undefined): {
  tone: "ok" | "blocked" | "insufficient_data";
  label: string;
} {
  if (status === "ok") return { tone: "ok", label: "已编制" };
  if (status === "blocked" || status === "error" || status === "failed") {
    return { tone: "blocked", label: "校验预警" };
  }
  return { tone: "insufficient_data", label: MISSING_DATA_LABEL };
}

export interface CartographyArtifactsSummary {
  totalCount: number;
  counts: CartographyArtifactsCounts;
  hasArtifacts: boolean;
  items: CartographyArtifactItem[];
  kindBreakdownText: string;
  summaryText: string;
}

export function summarizeCartographyArtifacts(
  res: CartographyArtifactsListResponse | null | undefined,
): CartographyArtifactsSummary {
  const items = Array.isArray(res?.items) ? res.items : [];
  const counts: CartographyArtifactsCounts = {
    control_unit_sheet:
      typeof res?.counts?.control_unit_sheet === "number"
        ? res.counts.control_unit_sheet
        : items.filter((i) => i.artifact_kind === "control_unit_sheet").length,
    street_section:
      typeof res?.counts?.street_section === "number"
        ? res.counts.street_section
        : items.filter((i) => i.artifact_kind === "street_section").length,
    streetscape_elevation:
      typeof res?.counts?.streetscape_elevation === "number"
        ? res.counts.streetscape_elevation
        : items.filter((i) => i.artifact_kind === "streetscape_elevation").length,
    structure_diagram:
      typeof res?.counts?.structure_diagram === "number"
        ? res.counts.structure_diagram
        : items.filter((i) => i.artifact_kind === "structure_diagram").length,
  };
  const totalCount =
    typeof res?.total_count === "number" && Number.isFinite(res.total_count)
      ? res.total_count
      : items.length;
  const kindBreakdownText = `图则卡 ${counts.control_unit_sheet} · 横断面 ${counts.street_section} · 立面 ${counts.streetscape_elevation} · 结构图 ${counts.structure_diagram}`;
  return {
    totalCount,
    counts,
    hasArtifacts: totalCount > 0 || items.length > 0,
    items,
    kindBreakdownText,
    summaryText: `已编法定图则与断面共 ${totalCount} 份（${kindBreakdownText}）`,
  };
}
