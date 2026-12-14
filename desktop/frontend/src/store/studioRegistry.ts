import type { LayerKey } from "../components/SpatialMap3D";
import type { InspectorTabId, StudioId, StudioRoute, StudioSubTab } from "../types/api";

export type StudioDestination = { studio: StudioId; tab?: InspectorTabId };

export const STUDIOS = [
  { id: "site", title: "基地建库", tabs: [{ id: "intake", title: "导入" }, { id: "audit", title: "盘点与质检" }, { id: "documents", title: "项目资料与街景" }] },
  { id: "diagnosis", title: "空间诊断", tabs: [{ id: "syntax", title: "空间句法" }, { id: "targeting", title: "地块评分" }, { id: "massing", title: "体块参数" }] },
  { id: "strategy", title: "博弈共识", tabs: [{ id: "vision", title: "愿景与对标" }, { id: "negotiation", title: "三方协商" }, { id: "matrix", title: "策略矩阵" }] },
  { id: "masterplan", title: "空间规划", tabs: [{ id: "landuse", title: "总图与平衡" }, { id: "systems", title: "四大专项" }] },
  { id: "studio", title: "地段生形", tabs: [{ id: "aigc", title: "AI 生图" }, { id: "detail", title: "卷帘对比" }] },
  { id: "delivery", title: "导则与交付", tabs: [{ id: "phasing", title: "分期时序" }, { id: "guideline", title: "设计导则" }, { id: "atlas", title: "图册导出" }, { id: "hearing", title: "规范听证" }] },
] as const;

// Navigation is a presentation layer. STUDIOS above remains the Ctrl+1…6 and routing contract.
const overview = { id: "overview", title: "项目概览", tabs: [{ id: "projects", title: "项目" }, { id: "jobs", title: "任务" }] } as const;
export const NANO_TOOL = { id: "nano-banana", title: "Nano Banana 画室", tabs: [{ id: "image", title: "静帧" }, { id: "video", title: "视频" }] } as const;
export const SHELL_STUDIOS = [overview, ...STUDIOS, NANO_TOOL] as const;

export function shellStudio(id: StudioId) {
  return SHELL_STUDIOS.find((entry) => entry.id === id) ?? overview;
}

export const TASK_GROUPS = [
  { id: "overview", title: overview.title, studios: [overview] },
  { id: "data", title: "数据与底图", studios: [shellStudio("site")] },
  { id: "analysis", title: "分析与策略", studios: [shellStudio("diagnosis"), shellStudio("strategy")] },
  { id: "design", title: "设计与对比", studios: [shellStudio("studio"), shellStudio("masterplan")] },
  { id: "delivery", title: "成果交付", studios: [shellStudio("delivery")] },
] as const;

export const STAGE_STUDIOS: Readonly<Record<string, StudioDestination>> = {
  "00": { studio: "site", tab: "intake" },
  "01": { studio: "site", tab: "audit" },
  "02": { studio: "site", tab: "audit" },
  "03": { studio: "site", tab: "documents" },
  "04": { studio: "diagnosis", tab: "syntax" },
  "05": { studio: "diagnosis", tab: "targeting" },
  "06": { studio: "strategy", tab: "vision" },
  "07": { studio: "strategy", tab: "negotiation" },
  "08": { studio: "masterplan", tab: "landuse" },
  "09": { studio: "masterplan", tab: "systems" },
  "10": { studio: "studio", tab: "detail" },
  "11": { studio: "delivery", tab: "phasing" },
  "12": { studio: "delivery", tab: "guideline" },
  "13": { studio: "delivery", tab: "atlas" },
  "14": { studio: "datav-popout" },
  "15": { studio: "studio", tab: "aigc" },
  "16": { studio: "delivery", tab: "hearing" },
};

export const STUDIO_MAP_PRESETS = {
  site: { boundary: true, buildings: true, roads: true, gvi: true },
  diagnosis: { boundary: true, plots: true, buildings: true, syntax: true },
  masterplan: { boundary: true, plots: true, landuse: true, roads: true, buildings: true },
} satisfies Partial<Record<StudioId, Partial<Record<LayerKey, boolean>>>>;

export function isMapStudio(studio: string): studio is keyof typeof STUDIO_MAP_PRESETS {
  return Object.prototype.hasOwnProperty.call(STUDIO_MAP_PRESETS, studio);
}

const LEGACY_TABS: Record<StudioSubTab, StudioDestination> = {
  assets: STAGE_STUDIOS["00"], diagnosis: { studio: "diagnosis", tab: "targeting" },
  datav: STAGE_STUDIOS["14"], strategy: STAGE_STUDIOS["06"], "master-plan": STAGE_STUDIOS["08"],
  detail: STAGE_STUDIOS["10"], aigc: STAGE_STUDIOS["15"], delivery: STAGE_STUDIOS["13"],
  guideline: STAGE_STUDIOS["12"], systems: STAGE_STUDIOS["09"], timing: STAGE_STUDIOS["11"], skills: STAGE_STUDIOS["16"],
};

export const LEGACY_DEFAULT_TABS: Record<StudioRoute, StudioSubTab> = {
  home: "diagnosis", wb1: "diagnosis", wb2: "strategy", wb3: "delivery", "datav-popout": "datav",
};

export function legacyRouteToStudio(route: StudioRoute, tab?: StudioSubTab): StudioDestination {
  if (route === "home") return { studio: "overview" };
  if (route === "datav-popout") return { studio: "datav-popout" };
  if (tab && Object.prototype.hasOwnProperty.call(LEGACY_TABS, tab)) return LEGACY_TABS[tab];
  return LEGACY_TABS[LEGACY_DEFAULT_TABS[route]];
}

export function studioToLegacyLocation(studio: StudioId, tab?: InspectorTabId):
  { route: StudioRoute; tab: StudioSubTab } {
  if (studio === "overview") return { route: "home", tab: "diagnosis" };
  if (studio === "datav-popout") return { route: "datav-popout", tab: "datav" };
  if (studio === "nano-banana") return { route: "wb2", tab: "aigc" };
  if (studio === "site") return { route: "wb1", tab: "assets" };
  if (studio === "diagnosis") return { route: "wb1", tab: "diagnosis" };
  if (studio === "strategy") return { route: "wb2", tab: "strategy" };
  if (studio === "masterplan") return tab === "systems" ? { route: "wb3", tab: "systems" } : { route: "wb2", tab: "master-plan" };
  if (studio === "studio") return { route: "wb2", tab: tab === "aigc" ? "aigc" : "detail" };
  return { route: "wb3", tab: tab === "phasing" ? "timing" : tab === "guideline" ? "guideline" : tab === "hearing" ? "skills" : "delivery" };
}

export function resolveStudioHash(hash: string): StudioDestination | undefined {
  const [base, rawTab] = hash.replace(/^#\/?/, "").split("?")[0].split("/");
  const queryTab = new URLSearchParams(hash.split("?")[1]).get("tab");
  const tab = rawTab || queryTab;
  const studio = STUDIOS.find((entry) => entry.id === base);
  if (studio) {
    const match = studio.tabs.find((item) => item.id === tab);
    return { studio: studio.id, tab: match?.id ?? studio.tabs[0].id };
  }
  if (Object.prototype.hasOwnProperty.call(LEGACY_DEFAULT_TABS, base)) {
    return legacyRouteToStudio(base as StudioRoute, (tab || undefined) as StudioSubTab | undefined);
  }
  if (base === "overview") return { studio: "overview" };
  if (base === "nano-banana") return { studio: "nano-banana", tab: tab === "video" ? "video" : "image" };
  return undefined;
}

export function studioToHash(studio: StudioId, tab?: InspectorTabId): string | null {
  if (studio === "datav-popout") return null;
  if (studio === "overview") return "#/overview";
  if (studio === "nano-banana") return tab === "video" ? "#/nano-banana/video" : "#/nano-banana";
  const definition = STUDIOS.find((entry) => entry.id === studio);
  if (definition) {
    const resolvedTab = definition.tabs.find((item) => item.id === tab)?.id ?? definition.tabs[0].id;
    return `#/${studio}/${resolvedTab}`;
  }
  return `#/${studio}`;
}

interface StageState {
  completed?: boolean;
  progress?: number;
  status?: string;
}

export function computeStudioCompletion(studio: StudioId, bus: Record<string, StageState>) {
  const stages = Object.entries(STAGE_STUDIOS).filter(([, value]) => value.studio === studio);
  const total = stages.reduce((sum, [code]) => {
    const entry = bus[code];
    if (entry?.completed || entry?.status === "completed") return sum + 1;
    const partial = Number(entry?.progress);
    return sum + (Number.isFinite(partial) ? Math.max(0, Math.min(1, partial > 1 ? partial / 100 : partial)) : 0);
  }, 0);
  const progress = stages.length ? total / stages.length : 0;
  const running = stages.some(([code]) => bus[code]?.status === "running");
  const status = progress >= 1 ? "ok" : progress > 0 || running ? "active" : "idle";
  return { progress, status } as const;
}
