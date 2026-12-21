import type { GeoJsonFeatureCollection } from "../../types/api";
import { formatL4Metric, solverStatusLabel, solverStatusTone } from "./l4Logic.ts";
import type {
  BridgeEntryStatus,
  CadExportMode,
  CadImportAuditResponse,
  ModelingStatus,
  Raytrace3dResponse,
  RoofType,
  SceneIrBuilding,
  SceneIrDocument,
  SceneIrResponse,
  SemanticEditOperation,
  StandardSolarDay,
} from "./modelingClient.ts";

export type ModelingSubTab = "scene" | "cad" | "sketchup" | "blender";

export const MODELING_SUBTABS: Array<[ModelingSubTab, string]> = [
  ["scene", "场景模型与真3D物理"],
  ["cad", "CAD 双向读写 (DXF)"],
  ["sketchup", "SketchUp 深度联动"],
  ["blender", "Blender 建模与桥接"],
];

export const ROOF_TYPE_OPTIONS: Array<[RoofType, string]> = [
  ["flat", "平屋顶"],
  ["gable", "双坡屋顶"],
  ["hip", "四坡屋顶"],
  ["terrace", "退台屋顶"],
];

export const MATERIAL_OPTIONS: Array<[string, string]> = [
  ["concrete_light", "浅灰清水混凝土"],
  ["stone_warm", "暖米色石材"],
  ["glass_curtain", "低反射玻璃幕墙"],
  ["brick_red", "陶土红砖"],
  ["timber_warm", "温润木饰面"],
  ["metal_dark", "深灰金属板"],
];

export const CAD_EXPORT_MODE_OPTIONS: Array<[CadExportMode, string]> = [
  ["both", "2D + 3D 完整图纸包"],
  ["2d", "仅 2D 平面国标图"],
  ["3d", "仅 3D 实体线框 (3DFACE)"],
];

export const STANDARD_DAY_OPTIONS: Array<[StandardSolarDay, string]> = [
  ["dahan", "大寒日 (GB 50180)"],
  ["dongzhi", "冬至日 (旧区/特殊要求)"],
];

export function normalizeModelingSubTab(raw: string | null | undefined): ModelingSubTab | null {
  if (!raw) return null;
  const v = String(raw).trim().toLowerCase();
  if (v === "scene" || v === "ir" || v === "raytrace") return "scene";
  if (v === "cad" || v === "dxf") return "cad";
  if (v === "sketchup" || v === "su") return "sketchup";
  if (v === "blender" || v === "bpy") return "blender";
  return null;
}

export function extractSceneBuildings(sceneIr: SceneIrDocument | null | undefined): SceneIrBuilding[] {
  const list = sceneIr?.buildings;
  if (!Array.isArray(list)) return [];
  return list.filter((b): b is SceneIrBuilding => !!b && typeof b === "object" && typeof b.building_id === "string" && b.building_id.trim().length > 0);
}

export interface SceneSummaryTile {
  key: string;
  label: string;
  value: string;
}

export interface SceneSummaryResult {
  revisionLabel: string;
  crsLabel: string;
  originLabel: string;
  cityjsonVersion: string;
  tiles: SceneSummaryTile[];
}

export function formatLocalOrigin(origin: number[] | null | undefined): string {
  if (!Array.isArray(origin) || origin.length < 2) return "未记录";
  const coords = origin.slice(0, 3).map((v) => (typeof v === "number" && Number.isFinite(v) ? v.toFixed(2) : "—"));
  return `[${coords.join(", ")}]`;
}

export function formatSceneSummary(scene: SceneIrResponse | null | undefined): SceneSummaryResult | null {
  if (!scene) return null;
  const ir = scene.scene_ir;
  const metrics = scene.metrics ?? ir?.metrics ?? {};
  const buildings = extractSceneBuildings(ir);
  const existingCount =
    typeof metrics.existing_building_count === "number"
      ? metrics.existing_building_count
      : buildings.filter((b) => b.role === "existing").length;
  const proposedCount =
    typeof metrics.proposed_building_count === "number"
      ? metrics.proposed_building_count
      : buildings.filter((b) => b.role === "proposed").length;
  const totalBuildings =
    typeof metrics.building_count === "number"
      ? metrics.building_count
      : buildings.length;
  const epsg = scene.crs_epsg ?? ir?.crs_epsg;
  const crsLabel = epsg != null && String(epsg).trim() ? (String(epsg).startsWith("EPSG:") ? String(epsg) : `EPSG:${epsg}`) : "待定";
  const origin = scene.local_origin_m ?? ir?.local_origin_m;
  return {
    revisionLabel: `Rev.${scene.scene_revision ?? ir?.scene_revision ?? 1}`,
    crsLabel,
    originLabel: formatLocalOrigin(origin),
    cityjsonVersion: ir?.cityjson_version ? `CityJSON ${ir.cityjson_version}` : "CityJSON 2.0",
    tiles: [
      { key: "buildings", label: "建筑总数（保留/拟建）", value: `${totalBuildings}（${existingCount}/${proposedCount}）` },
      { key: "gfa", label: "总建筑面积 GFA", value: formatL4Metric(metrics.total_gfa_m2, " ㎡", 1) },
      { key: "far", label: "容积率 FAR", value: formatL4Metric(metrics.far, "", 2) },
      { key: "bcr", label: "建筑密度 BCR", value: formatL4Metric(metrics.bcr_pct, "%", 1) },
      { key: "max_height", label: "建筑最大高度", value: formatL4Metric(metrics.max_height_m, " m", 1) },
      { key: "site_area", label: "场地面积", value: formatL4Metric(metrics.site_area_m2, " ㎡", 1) },
    ],
  };
}

export interface BuildingSemanticEditDraft {
  buildingId: string;
  podiumFloors: string;
  towerFloors: string;
  roofType: RoofType | "";
  materialId: string;
  parcelId?: string;
  setbackM?: string;
}

function parseOptionalInt(raw: string, label: string, min: number, max: number): { value: number | null; error: string | null } {
  const trimmed = raw.trim();
  if (!trimmed) return { value: null, error: null };
  const n = Number(trimmed);
  if (!Number.isInteger(n) || n < min || n > max) {
    return { value: null, error: `${label}须为 ${min}–${max} 之间的整数。` };
  }
  return { value: n, error: null };
}

function parseOptionalFloat(raw: string, label: string, min: number, max: number): { value: number | null; error: string | null } {
  const trimmed = raw.trim();
  if (!trimmed) return { value: null, error: null };
  const n = Number(trimmed);
  if (!Number.isFinite(n) || n < min || n > max) {
    return { value: null, error: `${label}须为 ${min}–${max} 之间的数值。` };
  }
  return { value: n, error: null };
}

export function buildBuildingSemanticEditOps(
  draft: BuildingSemanticEditDraft,
): { operations: SemanticEditOperation[]; error: string | null } {
  const buildingId = draft.buildingId.trim();
  const operations: SemanticEditOperation[] = [];

  if (!buildingId) {
    return { operations: [], error: "请先选择要编辑的建筑对象。" };
  }

  const pod = parseOptionalInt(draft.podiumFloors, "裙房层数", 0, 20);
  if (pod.error) return { operations: [], error: pod.error };
  const tow = parseOptionalInt(draft.towerFloors, "塔楼层数", 0, 120);
  if (tow.error) return { operations: [], error: tow.error };

  if (pod.value !== null || tow.value !== null) {
    const podiumFloors = pod.value ?? 0;
    const towerFloors = tow.value ?? 0;
    if (podiumFloors + towerFloors <= 0) {
      return { operations: [], error: "裙房层数与塔楼层数之和须大于 0。" };
    }
    operations.push({
      op: "set_podium_tower",
      building_id: buildingId,
      target_id: buildingId,
      podium_floors: podiumFloors,
      tower_floors: towerFloors,
      params: { podium_floors: podiumFloors, tower_floors: towerFloors },
    });
  }

  if (draft.roofType) {
    operations.push({
      op: "set_roof_type",
      building_id: buildingId,
      target_id: buildingId,
      roof_type: draft.roofType,
      params: { roof_type: draft.roofType },
    });
  }

  if (draft.materialId.trim()) {
    const mat = draft.materialId.trim();
    operations.push({
      op: "set_material",
      building_id: buildingId,
      target_id: buildingId,
      material_id: mat,
      params: { material_id: mat },
    });
  }

  if (draft.setbackM !== undefined && draft.setbackM.trim() !== "") {
    const sb = parseOptionalFloat(draft.setbackM, "退界距离", 0, 100);
    if (sb.error) return { operations: [], error: sb.error };
    if (sb.value !== null) {
      const parcelId = draft.parcelId?.trim() || undefined;
      operations.push({
        op: "set_parcel_setback",
        parcel_id: parcelId,
        target_id: parcelId,
        setback_m: sb.value,
        params: { setback_m: sb.value },
      });
    }
  }

  if (operations.length === 0) {
    return { operations: [], error: "请至少修改一项参数（层数、屋顶、材质或退界）。" };
  }
  return { operations, error: null };
}

export interface Raytrace3dSummary {
  overallTone: ModelingStatus;
  overallLabel: string;
  sunlightMinText: string;
  sunlightAvgText: string;
  sunlightCountsText: string;
  svfMeanText: string;
  svfRangeText: string;
  corridorText: string;
  corridorTone: ModelingStatus;
}

export function formatRaytrace3dSummary(res: Raytrace3dResponse | null | undefined): Raytrace3dSummary | null {
  if (!res) return null;
  const overallTone = solverStatusTone(res.status);
  const sun = res.sunlight_3d;
  const svf = res.svf_3d;
  const vc = res.view_corridor_3d;

  const passed = typeof sun?.passed_count === "number" ? sun.passed_count : null;
  const blocked = typeof sun?.blocked_count === "number" ? sun.blocked_count : null;
  const sunlightCountsText =
    passed != null || blocked != null ? `达标 ${passed ?? 0} / 不足 ${blocked ?? 0}` : "数据不足";

  const minSvf = typeof svf?.min_svf === "number" && Number.isFinite(svf.min_svf) ? svf.min_svf.toFixed(3) : null;
  const maxSvf = typeof svf?.max_svf === "number" && Number.isFinite(svf.max_svf) ? svf.max_svf.toFixed(3) : null;
  const svfRangeText = minSvf && maxSvf ? `${minSvf}–${maxSvf}` : "数据不足";

  let corridorText = "未启用视廊检测";
  let corridorTone: ModelingStatus = "insufficient_data";
  if (vc) {
    corridorTone = solverStatusTone(vc.status);
    if (vc.occluded === true) {
      const ids = Array.isArray(vc.occluder_ids) && vc.occluder_ids.length > 0 ? vc.occluder_ids.join("、") : "未知建筑";
      const intr = formatL4Metric(vc.max_intrusion_m, " m", 2, "待测");
      corridorText = `存在遮挡（${ids} · 最大侵入 ${intr}）`;
    } else if (vc.occluded === false) {
      corridorText = "视廊通畅无遮挡";
    } else {
      corridorText = solverStatusLabel(vc.status);
    }
  }

  return {
    overallTone,
    overallLabel: solverStatusLabel(res.status),
    sunlightMinText: formatL4Metric(sun?.min_sunshine_hours, " h", 2),
    sunlightAvgText: formatL4Metric(sun?.avg_sunshine_hours, " h", 2),
    sunlightCountsText,
    svfMeanText: formatL4Metric(svf?.mean_svf, "", 3),
    svfRangeText,
    corridorText,
    corridorTone,
  };
}

const INSUNITS_LABELS: Record<string, string> = {
  "0": "未指定 (Unitless)",
  "1": "英寸 (Inches)",
  "2": "英尺 (Feet)",
  "4": "毫米 (Millimeters)",
  "5": "厘米 (Centimeters)",
  "6": "米 (Meters)",
};

export interface DxfAuditSummary {
  tone: ModelingStatus;
  badgeText: string;
  isUnsupportedDwg: boolean;
  insunitsText: string;
  layerCount: number;
  entityTotal: number;
  entityBreakdownText: string;
  closedCountText: string;
  openCountText: string;
  areaText: string;
  warnings: string[];
  guidance: string | null;
}

export function formatInsunits(raw: number | string | null | undefined): string {
  if (raw == null || String(raw).trim() === "") return "未指定";
  const key = String(raw).trim();
  return INSUNITS_LABELS[key] ?? `代码 ${key}`;
}

export function summarizeDxfAudit(res: CadImportAuditResponse | null | undefined): DxfAuditSummary | null {
  if (!res) return null;
  const isUnsupportedDwg = res.reason_code === "UNSUPPORTED_BINARY_DWG";
  const tone = solverStatusTone(res.status);
  const badgeText = isUnsupportedDwg ? "不支持二进制 DWG" : solverStatusLabel(res.status);
  const layerCount = Array.isArray(res.layers) ? res.layers.length : 0;
  const entries = Object.entries(res.entity_counts ?? {}).filter(([, v]) => typeof v === "number" && Number.isFinite(v));
  const entityTotal = entries.reduce((acc, [, v]) => acc + v, 0);
  const entityBreakdownText =
    entries.length > 0 ? entries.slice(0, 6).map(([k, v]) => `${k} ${v}`).join(" · ") : "无图元统计";

  const closure = res.closure_audit;
  const warnings: string[] = [];
  if (res.unit_warning) warnings.push(res.unit_warning);
  if (Array.isArray(res.issues)) {
    for (const issue of res.issues) {
      if (typeof issue === "string" && issue.trim()) warnings.push(issue.trim());
      else if (issue && typeof issue === "object") {
        const msg = issue.message ?? issue.detail ?? issue.reason_code ?? issue.code;
        if (typeof msg === "string" && msg.trim()) warnings.push(msg.trim());
      }
    }
  }
  if (typeof closure?.open_count === "number" && closure.open_count > 0 && !warnings.some((w) => w.includes("未闭合"))) {
    warnings.push(`检测到 ${closure.open_count} 条未闭合多段线，请核查地块红线闭合性。`);
  }

  return {
    tone,
    badgeText,
    isUnsupportedDwg,
    insunitsText: formatInsunits(res.insunits),
    layerCount,
    entityTotal,
    entityBreakdownText,
    closedCountText: formatL4Metric(closure?.closed_count, " 条", 0, "未统计"),
    openCountText: formatL4Metric(closure?.open_count, " 条", 0, "未统计"),
    areaText: formatL4Metric(res.total_parcel_area_m2, " ㎡", 1),
    warnings,
    guidance: res.guidance ?? null,
  };
}

export interface BridgeBadgeInfo {
  tone: ModelingStatus;
  label: string;
  endpointText: string;
  detailText: string;
  headlessText: string | null;
}

export function formatBridgeStatusBadge(
  entry: BridgeEntryStatus | null | undefined,
  fallbackPort: number,
  host = "127.0.0.1",
): BridgeBadgeInfo {
  const port = typeof entry?.port === "number" && Number.isFinite(entry.port) ? entry.port : fallbackPort;
  const endpointText = `${entry?.host || host}:${port}`;
  const isLive = entry?.connected === true || entry?.status === "live";

  let headlessText: string | null = null;
  if (entry?.headless_blender) {
    headlessText = entry.headless_blender.installed
      ? `本机 Blender 已就绪${entry.headless_blender.version ? ` (${entry.headless_blender.version})` : ""}`
      : "未检测到本机 Blender（仍可导出 .glb + .py 离线包）";
  }

  if (!entry) {
    return {
      tone: "insufficient_data",
      label: "未探测",
      endpointText,
      detailText: "点击「探测桥接」检测本机回环服务状态。",
      headlessText,
    };
  }
  if (isLive) {
    return {
      tone: "ok",
      label: "实时已连接",
      endpointText,
      detailText: entry.version ? `插件版本 ${entry.version}` : "本机回环桥接在线，可同步场景与抓取视口。",
      headlessText,
    };
  }
  if (entry.status === "error" || (entry.reason_code && /FORBIDDEN|TOKEN|UNAUTHORIZED/i.test(entry.reason_code))) {
    return {
      tone: "blocked",
      label: "连接异常",
      endpointText,
      detailText: entry.message || entry.reason_code || "回环桥接校验失败。",
      headlessText,
    };
  }
  return {
    tone: "insufficient_data",
    label: "离线（可用离线包）",
    endpointText,
    detailText: entry.message || "未检测到运行中的桌面插件，可先下载安装插件或直接导出离线建模包。",
    headlessText,
  };
}

export function extractModelingOverlay(
  fc: GeoJsonFeatureCollection | null | undefined,
): GeoJsonFeatureCollection | null {
  if (!fc || fc.type !== "FeatureCollection" || !Array.isArray(fc.features) || fc.features.length === 0) {
    return null;
  }
  return fc;
}

export function formatFileSizeKb(bytes: number | null | undefined): string {
  if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes < 0) return "0 KB";
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}
