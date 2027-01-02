import { create } from "zustand";
import {
  apiDelete,
  apiGet,
  apiPost,
  apiPut,
  getUrbanDrawSession,
  getUrbanDrawWallet,
  type UrbanDrawSessionInfo,
  type UrbanDrawWalletSummary,
} from "../services/apiClient";
import {
  LEGACY_DEFAULT_TABS, STAGE_STUDIOS, STUDIOS, legacyRouteToStudio, resolveStudioHash, studioToHash, studioToLegacyLocation,
} from "./studioRegistry";
import { useLayoutStore } from "./layoutStore";
import type {
  BackgroundJob,
  EngineStatusHud,
  FusedPlot,
  GeoJsonFeature,
  GeoJsonFeatureCollection,
  InspectorTabId,
  MapDrawMode,
  MpiResult,
  OsmContextMeta,
  ProjectInfo,
  ProjectViewport,
  SpatialSyntaxSummary,
  StageMetadata,
  StudioId,
  StudioRoute,
  StudioSubTab,
} from "../types/api";

import type { WorkstationSection } from "../features/harness/workspaceState";
import type {
  PendingAtlasImage,
  PendingStudioCapture,
} from "../features/nanoBanana/captureHandoff";

// In-flight deduplication and monotonic sequence guards to eliminate burst duplicates & stale overwrites
let _inFlightHudPromise: Promise<void> | null = null;
let _hudReqSeq = 0;
let _projectReqSeq = 0;
let _lockReqSeq = 0;
let _inFlightPlotsPromise: Promise<void> | null = null;
let _plotsReqSeq = 0;
let _inFlightJobsPromise: Promise<void> | null = null;
let _jobsReqSeq = 0;
let _urbanDrawReqSeq = 0;
let _regionHydrateSeq = 0;
let _regionHydrateTimer: ReturnType<typeof setTimeout> | null = null;
let _harnessLaunchNonce = 0;
let _mapCameraNonce = 0;

function clearRegionHydrateTimer() {
  if (_regionHydrateTimer !== null) {
    clearTimeout(_regionHydrateTimer);
    _regionHydrateTimer = null;
  }
}

export interface RegionHydrateJobState {
  jobId: string | null;
  projectId: string;
  label: string;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  progress: number;
  message: string;
}

// Labels can veto mismatches, never establish ownership. The sidecar verifies
// the wallet's credential and session epoch around its own upstream request.
function differentLabel(a: UrbanDrawSessionInfo, b: Pick<UrbanDrawSessionInfo, "email_masked" | "username">) {
  return (["email_masked", "username"] as const).some(k => a[k] && b[k] && a[k] !== b[k]);
}

function sameUrbanDrawSession(a: UrbanDrawSessionInfo, b: UrbanDrawSessionInfo) {
  return a.connected === b.connected && (!a.connected ||
    (Boolean(a.device_id?.trim()) && a.device_id === b.device_id && !differentLabel(a, b)));
}

async function readUrbanDrawSession(): Promise<UrbanDrawSessionInfo> {
  const session = await getUrbanDrawSession();
  if (typeof session?.connected !== "boolean") throw new Error("Session unavailable");
  if (window.udDesktop?.getUrbanDrawAccount) {
    const shell = await window.udDesktop.getUrbanDrawAccount();
    if (!shell || !sameUrbanDrawSession(session, shell)) throw new Error("Session not synchronized");
  }
  return session;
}

// Keep transient form values out of the shared store. Only the mounted sheet can
// defer an in-app close; run the entire navigation action after confirmation.
type SettingsGuard = (proceed: () => void) => void;
let settingsGuard: SettingsGuard | undefined;
export function registerSettingsCloseGuard(guard: SettingsGuard) {
  settingsGuard = guard;
  return () => { if (settingsGuard === guard) settingsGuard = undefined; };
}
function onSettingsExit(closing: boolean, proceed: () => void) {
  if (closing && settingsGuard) settingsGuard(proceed);
  else proceed();
}

function extractStageBusFromHud(hud: EngineStatusHud | null | undefined): Record<string, any> {
  const nextBus: Record<string, any> = {};
  if (!hud || typeof hud !== "object") return nextBus;
  if (hud.stage_bus && typeof hud.stage_bus === "object") {
    Object.assign(nextBus, hud.stage_bus);
  }
  if (hud.stages && typeof hud.stages === "object") {
    for (const [code, val] of Object.entries(hud.stages)) {
      if (val && typeof val === "object") {
        nextBus[String(code).padStart(2, "0")] = val;
      }
    }
  }
  if (Array.isArray(hud.completed_stages)) {
    for (const rawCode of hud.completed_stages) {
      const code = String(rawCode).padStart(2, "0");
      nextBus[code] = { ...(nextBus[code] || {}), completed: true };
    }
  }
  return nextBus;
}

export const STAGE_MATRIX: StageMetadata[] = [
  {
    code: "00",
    name: "基地双轨接入与红线建库",
    phase: "第一篇 · 资料建库与空间底板",
    route: "wb1",
    subTab: "assets",
    description: "原生矢量/SHP/DXF拖入直读、OSM在线抓取与示范工程恢复",
  },
  {
    code: "01",
    name: "16大类规划资料资产盘点",
    phase: "第一篇 · 资料建库与空间底板",
    route: "wb1",
    subTab: "assets",
    description: "控规、地形、建筑、路网、POI、街景等16大类资料完备度核验",
  },
  {
    code: "02",
    name: "全局WGS-84空间拓扑质检",
    phase: "第一篇 · 资料建库与空间底板",
    route: "wb1",
    subTab: "assets",
    description: "坐标系一致性、自相交几何修复与属性字段完整性自动化体检",
  },
  {
    code: "03",
    name: "多源文档MarkItDown语义萃取",
    phase: "第一篇 · 资料建库与空间底板",
    route: "wb1",
    subTab: "assets",
    description: "上位规划文本、调研纪要与政策文件结构化语义抽取入库",
  },
  {
    code: "04",
    name: "全路网空间句法与多维体检",
    phase: "第二篇 · 全息空间诊断与靶向锁定",
    route: "wb1",
    subTab: "diagnosis",
    description: "全路网多半径整合度/穿行度计算与文化/产业/人口专项诊断",
  },
  {
    code: "05",
    name: "AHP-MPI评估与靶向地块锁定",
    phase: "第二篇 · 全息空间诊断与靶向锁定",
    route: "wb1",
    subTab: "diagnosis",
    description: "DuckDB多源指标融合、AHP权重实时推演、3D联动雷达与靶向地块锁定",
  },
  {
    code: "06",
    name: "更新目标定位与标杆案例对标",
    phase: "第三篇 · 多主体博弈与空间设计",
    route: "wb2",
    subTab: "strategy",
    description: "靶向片区总体愿景定位、国内外更新标杆案例对标与核心策略推导",
  },
  {
    code: "07",
    name: "三主体三轮博弈与策略矩阵",
    phase: "第三篇 · 多主体博弈与空间设计",
    route: "wb2",
    subTab: "strategy",
    description: "政府/居民/开发商三轮SSE协商、混合RAG法条锚定与问题-目标-策略矩阵",
  },
  {
    code: "08",
    name: "总体空间结构与用地平衡沙盘",
    phase: "第三篇 · 多主体博弈与空间设计",
    route: "wb2",
    subTab: "master-plan",
    description: "轴线/节点/风貌分区结构生成与商业/居住/绿地/公服用地比例实时核算",
  },
  {
    code: "09",
    name: "四大专项系统与产业业态策划",
    phase: "第三篇 · 多主体博弈与空间设计",
    route: "wb3",
    subTab: "systems",
    description: "综合交通、公共空间、建筑形态、风貌景观四大系统与产业业态植入",
  },
  {
    code: "10",
    name: "重点地段深化与改造前后对比",
    phase: "第三篇 · 多主体博弈与空间设计",
    route: "wb2",
    subTab: "detail",
    description: "锁定地块控规红线画像、人群微更新场景与Before/After卷帘对比",
  },
  {
    code: "11",
    name: "拆改留分期实施与时序甘特图",
    phase: "第四篇 · 法定导则与工程交付",
    route: "wb3",
    subTab: "timing",
    description: "留改拆分类施策台账、近期/中期/远期建设时序与资金平衡甘特图",
  },
  {
    code: "12",
    name: "九章节法定城市设计导则编制",
    phase: "第四篇 · 法定导则与工程交付",
    route: "wb3",
    subTab: "guideline",
    description: "通则+分地块刚性管控图则9章节两步式生成与法定Word导则导出",
  },
  {
    code: "13",
    name: "A3标准图册、DXF与全本报告",
    phase: "第四篇 · 法定导则与工程交付",
    route: "wb3",
    subTab: "delivery",
    description: "专业规划图纸渲染、A3图册拼装、AutoCAD 2000 DXF与全本Word报告编译",
  },
  {
    code: "14",
    name: "sc-datav全域空间态势大屏",
    phase: "第二篇 · 全息空间诊断与靶向锁定",
    route: "wb1",
    subTab: "datav",
    description: "全量真实融合指标数字大屏、3D天际线沙盘与独立副屏答辩投影",
  },
  {
    code: "15",
    name: "GIS刚性骨架ControlNet空间AIGC",
    phase: "第三篇 · 多主体博弈与空间设计",
    route: "wb2",
    subTab: "aigc",
    description: "GIS三维体块深度图约束、六大规划风格润色与SD ControlNet建筑渲染",
  },
  {
    code: "16",
    name: "Skill规范手册与多主体听证会",
    phase: "第四篇 · 法定导则与工程交付",
    route: "wb3",
    subTab: "skills",
    description: "智能体专业规划规范检视、A3规范速览图合成与公众听证会推演模拟",
  },
];

const SIDEBAR_STORAGE_KEY = "ud_sidebar_collapsed_v1";
const HARNESS_WIDTH_STORAGE_KEY = "ud_harness_drawer_width_v1";

function readSidebarPreference(): boolean {
  try {
    return typeof window !== "undefined" && window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

export type HarnessDrawerWidth = "standard" | "wide";

export interface HarnessLaunchRequest {
  section: WorkstationSection;
  subTab?: string;
  nonce: number;
}

export interface PendingMapCamera {
  bbox?: [number, number, number, number];
  center?: [number, number];
  zoom?: number;
  pitch?: number;
  bearing?: number;
  nonce: number;
}

function readHarnessDrawerWidth(): HarnessDrawerWidth {
  try {
    return typeof window !== "undefined" && window.localStorage.getItem(HARNESS_WIDTH_STORAGE_KEY) === "wide"
      ? "wide"
      : "standard";
  } catch {
    return "standard";
  }
}

function writeHarnessDrawerWidth(width: HarnessDrawerWidth): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(HARNESS_WIDTH_STORAGE_KEY, width);
  } catch {
    // Ignore storage restriction
  }
}

const TOUR_DONE_STORAGE_KEY = "ud_onboarding_tour_done_v1";

function readTourCompleted(): boolean {
  if (typeof window === "undefined") return false;
  try {
    return window.localStorage.getItem(TOUR_DONE_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

function writeTourCompleted(done: boolean): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(TOUR_DONE_STORAGE_KEY, done ? "1" : "0");
  } catch {
    // Ignore storage restriction
  }
}

export interface StudioStoreState {
  activeStudio: StudioId;
  activeInspectorTab: InspectorTabId;
  sidebarCollapsed: boolean;
  inspectorOpen: boolean;
  inspectorPaneMode: "inspector" | "copilot";
  activeRoute: StudioRoute;
  activeSubTab: StudioSubTab;
  activeStageCode: string;
  activeProjectId: string;
  projects: ProjectInfo[];
  enginesHud: EngineStatusHud | null;
  fusedPlots: FusedPlot[];
  fusedPlotsGeojson: GeoJsonFeatureCollection | null;
  massingGeojson: GeoJsonFeatureCollection | null;
  boundaryGeojson: GeoJsonFeatureCollection | null;
  projectViewport: ProjectViewport | null;
  selectedPlotId: string | null;
  lockedTargetPlot: FusedPlot | null;
  mpiResult: MpiResult | null;
  spatialSyntaxSummary: SpatialSyntaxSummary | null;
  // A solve is a session preview, never a write to the user's saved layer styles.
  syntaxRun?: {
    id: symbol; project: string; revision: number;
    result?: { stamp: string; data: GeoJsonFeatureCollection };
  };
  stageBus: Record<string, any>;
  jobs: BackgroundJob[];
  copilotOpen: boolean;
  settingsOpen: boolean;
  guideOpen: boolean;
  tourActive: boolean;
  tourStepIndex: number;
  tourCompleted: boolean;
  loading: boolean;
  mvtRevision: number;
  showOsmContext: boolean;
  osmContextMeta: OsmContextMeta | null;
  regionHydrateJob: RegionHydrateJobState | null;
  mapDrawMode: MapDrawMode;
  syntaxScopePolygon: GeoJsonFeature | null;
  urbanDrawSession: UrbanDrawSessionInfo | null;
  urbanDrawWallet: UrbanDrawWalletSummary | null;
  urbanDrawWalletLoading: boolean;
  urbanDrawRechargeOpen: boolean;
  urbanDrawRechargeSuggestedYuan: number | null;
  urbanDrawLastPaidAt: number;
  harnessLaunchRequest: HarnessLaunchRequest | null;
  harnessDrawerWidth: HarnessDrawerWidth;
  harnessSuspendedForDraw: boolean;
  pendingMapCamera: PendingMapCamera | null;
  pendingUploadLayer: string | null;
  pendingIntakeTab: "upload" | "base-data" | "clip" | null;
  pendingStudioCapture: PendingStudioCapture | null;
  pendingAtlasImage: PendingAtlasImage | null;

  setPendingStudioCapture: (cap: PendingStudioCapture | null) => void;
  consumePendingStudioCapture: () => PendingStudioCapture | null;
  setPendingAtlasImage: (img: PendingAtlasImage | null) => void;
  consumePendingAtlasImage: () => PendingAtlasImage | null;
  requestOpenHarness: (section: WorkstationSection, subTab?: string) => void;
  clearHarnessLaunchRequest: () => void;
  setHarnessDrawerWidth: (width: HarnessDrawerWidth) => void;
  setHarnessSuspendedForDraw: (suspended: boolean) => void;
  requestMapCamera: (cam: Omit<PendingMapCamera, "nonce">) => void;
  clearPendingMapCamera: () => void;
  requestOpenLayerUpload: (layer: string) => void;
  clearPendingUploadLayer: () => void;
  requestOpenIntakeTab: (tab: "upload" | "base-data" | "clip") => void;
  clearPendingIntakeTab: () => void;
  navigateToStudio: (studio: StudioId, tab?: InspectorTabId, stageCode?: string) => void;
  invalidateUrbanDrawState: () => void;
  refreshUrbanDrawState: () => Promise<void>;
  openUrbanDrawRecharge: (suggestedYuan?: number | null) => void;
  closeUrbanDrawRecharge: () => void;
  notifyUrbanDrawRecharged: () => void;
  bumpMvtRevision: (nextRevision?: number) => void;
  setShowOsmContext: (show: boolean) => void;
  setOsmContextMeta: (meta: OsmContextMeta | null) => void;
  refreshOsmContextStatus: () => Promise<void>;
  startRegionAutoHydrate: (payload: {
    project_id: string;
    province_code?: string;
    province_id?: string;
    city_name?: string;
    center?: [number, number];
    bbox?: [number, number, number, number];
    radius_m?: number;
    buffer_m?: number;
  }) => Promise<void>;
  cancelRegionAutoHydrate: () => Promise<void>;
  dismissRegionHydrateBanner: () => void;
  setMapDrawMode: (mode: MapDrawMode) => void;
  setSyntaxScopePolygon: (poly: GeoJsonFeature | null) => void;
  setSidebarCollapsed: (value: boolean) => void;
  setInspectorOpen: (value: boolean) => void;
  setInspectorPaneMode: (mode: "inspector" | "copilot") => void;
  setActiveRoute: (route: StudioRoute, subTab?: StudioSubTab) => void;
  setActiveSubTab: (subTab: StudioSubTab) => void;
  navigateToStage: (stageCode: string) => void;
  setSelectedPlotId: (plotId: string | null) => void;
  setMpiResult: (result: MpiResult | null) => void;
  setSpatialSyntaxSummary: (summary: SpatialSyntaxSummary | null) => void;
  setCopilotOpen: (open: boolean) => void;
  setSettingsOpen: (open: boolean) => void;
  setGuideOpen: (open: boolean) => void;
  startTour: (stepIndex?: number) => void;
  setTourStepIndex: (index: number) => void;
  finishTour: (markDone?: boolean) => void;
  refreshSystemHud: () => Promise<void>;
  refreshFusedPlots: (fresh?: boolean) => Promise<void>;
  switchProject: (projectId: string) => Promise<void>;
  createProject: (payload: {
    id?: string;
    name: string;
    city?: string;
    description?: string;
    clone_default?: boolean;
    preset_id?: string;
    bbox?: [number, number, number, number];
    location?: { province_code: string; city_id?: string };
  }) => Promise<boolean>;
  deleteProject: (projectId: string) => Promise<void>;
  updatePlotMassing: (plotId: string | number, params: Record<string, any>) => Promise<any>;
  applyMassingPreset: (preset: string) => Promise<any>;
  createCustomPlot: (payload: {
    name: string;
    coordinates: Array<[number, number]>;
    properties?: Record<string, any>;
  }) => Promise<any>;
  deleteCustomPlot: (plotId: string | number) => Promise<any>;
  lockTargetPlot: (plotOrId: FusedPlot | string | number) => Promise<boolean>;
  refreshJobs: () => Promise<void>;
}

// UI-only metadata for all mounted-context consumers, including older map widgets.
// Keep the transport payload and stored GIS dates unchanged.
function osmDisplayMeta(meta: OsmContextMeta | null): OsmContextMeta | null {
  if (!meta?.mounted) return null;
  if (meta.snapshot_date?.trim() || meta.data_year?.trim()) return meta;
  return { ...meta, snapshot_date: undefined, data_year: "日期未知" };
}

export const useStudioStore = create<StudioStoreState>((set, get) => ({
  activeStudio: "overview",
  activeInspectorTab: "projects",
  sidebarCollapsed: readSidebarPreference(),
  inspectorOpen: true,
  inspectorPaneMode: "inspector",
  activeRoute: "home",
  activeSubTab: "diagnosis",
  activeStageCode: "05",
  activeProjectId: "changchun_default",
  projects: [
    {
      id: "changchun_default",
      name: "长春市历史文化街区与中心片区城市更新示范工程",
      city: "长春市",
      is_default: true,
    },
  ],
  enginesHud: null,
  fusedPlots: [],
  fusedPlotsGeojson: null,
  massingGeojson: null,
  boundaryGeojson: null,
  projectViewport: null,
  selectedPlotId: null,
  lockedTargetPlot: null,
  mpiResult: null,
  spatialSyntaxSummary: null,
  stageBus: {},
  jobs: [],
  copilotOpen: false,
  settingsOpen: false,
  guideOpen: false,
  tourActive: false,
  tourStepIndex: 0,
  tourCompleted: readTourCompleted(),
  loading: false,
  mvtRevision: 1,
  showOsmContext: true,
  osmContextMeta: null,
  regionHydrateJob: null,
  mapDrawMode: "none",
  syntaxScopePolygon: null,
  urbanDrawSession: null,
  urbanDrawWallet: null,
  urbanDrawWalletLoading: false,
  urbanDrawRechargeOpen: false,
  urbanDrawRechargeSuggestedYuan: null,
  urbanDrawLastPaidAt: 0,
  harnessLaunchRequest: null,
  harnessDrawerWidth: readHarnessDrawerWidth(),
  harnessSuspendedForDraw: false,
  pendingMapCamera: null,
  pendingUploadLayer: null,
  pendingIntakeTab: null,
  pendingStudioCapture: null,
  pendingAtlasImage: null,

  setPendingStudioCapture: (cap) => set({ pendingStudioCapture: cap }),

  consumePendingStudioCapture: () => {
    const state = get();
    const cap = state.pendingStudioCapture;
    const pid = state.activeProjectId.trim();
    const matched =
      cap &&
      pid &&
      cap.projectId === pid &&
      cap.item.project_id === pid &&
      Boolean(cap.item.path?.trim()) &&
      Boolean(cap.item.url?.trim())
        ? cap
        : null;
    if (cap !== null) {
      set({ pendingStudioCapture: null });
    }
    return matched;
  },

  setPendingAtlasImage: (img) => set({ pendingAtlasImage: img }),

  consumePendingAtlasImage: () => {
    const state = get();
    const img = state.pendingAtlasImage;
    const pid = state.activeProjectId.trim();
    const matched =
      img && pid && img.projectId === pid && Boolean(img.path?.trim())
        ? img
        : null;
    if (img !== null) {
      set({ pendingAtlasImage: null });
    }
    return matched;
  },

  requestOpenHarness: (section, subTab) => {
    const nonce = ++_harnessLaunchNonce;
    const current = get();
    const onMap = current.activeStudio === "site" || current.activeStudio === "diagnosis" || current.activeStudio === "masterplan";
    if (!onMap && Array.isArray(STUDIOS)) {
      current.navigateToStudio("diagnosis", "targeting");
    }
    set({
      inspectorOpen: false,
      harnessLaunchRequest: subTab ? { section, subTab, nonce } : { section, nonce },
    });
  },

  clearHarnessLaunchRequest: () => set({ harnessLaunchRequest: null }),

  setHarnessDrawerWidth: (width) => {
    const normalized: HarnessDrawerWidth = width === "wide" ? "wide" : "standard";
    writeHarnessDrawerWidth(normalized);
    set({ harnessDrawerWidth: normalized });
  },

  setHarnessSuspendedForDraw: (suspended) => set({ harnessSuspendedForDraw: Boolean(suspended) }),

  requestMapCamera: (cam) => {
    const nonce = ++_mapCameraNonce;
    set({ pendingMapCamera: { ...cam, nonce } });
  },

  clearPendingMapCamera: () => set({ pendingMapCamera: null }),

  requestOpenLayerUpload: (layer) => {
    const normalized = String(layer || "boundary").trim() || "boundary";
    set({ pendingUploadLayer: normalized });
  },

  clearPendingUploadLayer: () => set({ pendingUploadLayer: null }),

  requestOpenIntakeTab: (tab) => set({ pendingIntakeTab: tab }),

  clearPendingIntakeTab: () => set({ pendingIntakeTab: null }),

  invalidateUrbanDrawState: () => {
    ++_urbanDrawReqSeq;
    set({ urbanDrawSession: null, urbanDrawWallet: null, urbanDrawWalletLoading: false });
  },

  refreshUrbanDrawState: async () => {
    const seq = ++_urbanDrawReqSeq;
    // Do not clear an already-bound order during an ordinary same-session poll.
    // Settings hides the account until both sides of this refresh are confirmed.
    set(get().urbanDrawRechargeOpen ? { urbanDrawWalletLoading: true } :
      { urbanDrawWalletLoading: true, urbanDrawSession: null, urbanDrawWallet: null });
    try {
      const start = await readUrbanDrawSession();
      if (seq !== _urbanDrawReqSeq) return;
      const wallet = await getUrbanDrawWallet().catch(() => null);
      if (seq !== _urbanDrawReqSeq) return;
      const end = await readUrbanDrawSession();
      if (seq !== _urbanDrawReqSeq) return;
      if (!sameUrbanDrawSession(start, end)) throw new Error("Account changed");
      const valid = wallet?.connected === true && wallet.available === true && !wallet.auth_expired &&
        (end.connected
          ? wallet.auth_mode === "device" && !differentLabel(end, wallet)
          : wallet.auth_mode === "manual_key");
      set({ urbanDrawSession: end, urbanDrawWallet: valid ? wallet : null, urbanDrawWalletLoading: false });
    } catch {
      if (seq === _urbanDrawReqSeq) {
        set({ urbanDrawSession: null, urbanDrawWallet: null, urbanDrawWalletLoading: false });
      }
    }
  },

  openUrbanDrawRecharge: (suggestedYuan = null) => {
    set({
      urbanDrawRechargeOpen: true,
      urbanDrawRechargeSuggestedYuan:
        typeof suggestedYuan === "number" && Number.isFinite(suggestedYuan) && suggestedYuan > 0
          ? suggestedYuan
          : null,
    });
  },

  closeUrbanDrawRecharge: () => {
    set({
      urbanDrawRechargeOpen: false,
      urbanDrawRechargeSuggestedYuan: null,
    });
  },

  notifyUrbanDrawRecharged: () => {
    set({ urbanDrawLastPaidAt: Date.now() });
    void get().refreshUrbanDrawState();
  },

  bumpMvtRevision: (nextRevision) =>
    set((state) => ({
      syntaxRun: undefined,
      spatialSyntaxSummary: null,
      mvtRevision:
        typeof nextRevision === "number" && nextRevision > state.mvtRevision
          ? nextRevision
          : state.mvtRevision + 1,
    })),

  setShowOsmContext: (show) => set({ showOsmContext: Boolean(show) }),

  setOsmContextMeta: (meta) => set({ osmContextMeta: osmDisplayMeta(meta) }),

  refreshOsmContextStatus: async () => {
    try {
      const res = await apiGet<any>("/api/v1/gis-catalog/context/status");
      if (res && typeof res === "object") {
        set({ osmContextMeta: osmDisplayMeta(res) });
      }
    } catch {
      // Ignore if backend is offline or older overlay
    }
  },

  startRegionAutoHydrate: async (payload) => {
    const seq = ++_regionHydrateSeq;
    clearRegionHydrateTimer();
    const label = (payload.city_name || payload.province_code || "当前地区").trim();
    set({
      regionHydrateJob: {
        jobId: null,
        projectId: payload.project_id,
        label,
        status: "running",
        progress: 2,
        message: `正在下载当地数据：准备 ${label} 建筑与 SHP…`,
      },
    });

    try {
      const submitRes = await apiPost<any>("/api/v1/gis-catalog/auto-hydrate", payload);
      if (seq !== _regionHydrateSeq) return;
      const jobId = String(submitRes?.job_id || submitRes?.job?.job_id || "").trim();
      if (!jobId) {
        throw new Error("未能启动当地数据自动下载任务。");
      }
      set((state) => (
        state.regionHydrateJob
          ? { regionHydrateJob: { ...state.regionHydrateJob, jobId } }
          : state
      ));

      const poll = async () => {
        if (seq !== _regionHydrateSeq) return;
        try {
          const jobRes = await apiGet<any>(`/api/v1/system/jobs/${encodeURIComponent(jobId)}`);
          if (seq !== _regionHydrateSeq) return;
          const job = jobRes?.job ?? jobRes;
          const rawStatus = String(job?.status || "running").toLowerCase();
          const status: RegionHydrateJobState["status"] =
            rawStatus === "succeeded" || rawStatus === "completed"
              ? "completed"
              : rawStatus === "failed" || rawStatus === "cancelled" || rawStatus === "queued"
                ? rawStatus
                : "running";
          const progress = Math.max(0, Math.min(100, Number(job?.progress ?? 0)));
          const message = String(job?.message || job?.error || "正在下载当地数据…");

          set({
            regionHydrateJob: {
              jobId,
              projectId: payload.project_id,
              label,
              status,
              progress: status === "completed" ? 100 : progress,
              message,
            },
          });

          if (status === "running" || status === "queued") {
            _regionHydrateTimer = setTimeout(() => { void poll(); }, 1200);
            return;
          }

          if (status === "completed") {
            const result = job?.result || {};
            if (get().activeProjectId === payload.project_id) {
              get().setShowOsmContext(true);
              get().bumpMvtRevision(typeof result.project_version === "number" ? result.project_version : undefined);
              void Promise.all([
                get().refreshOsmContextStatus(),
                get().refreshSystemHud(),
                get().refreshFusedPlots(true),
              ]);
            }
            _regionHydrateTimer = setTimeout(() => {
              if (seq === _regionHydrateSeq) {
                set({ regionHydrateJob: null });
              }
            }, 6000);
          }
        } catch {
          if (seq === _regionHydrateSeq) {
            _regionHydrateTimer = setTimeout(() => { void poll(); }, 2000);
          }
        }
      };

      _regionHydrateTimer = setTimeout(() => { void poll(); }, 800);
    } catch (cause) {
      if (seq !== _regionHydrateSeq) return;
      set({
        regionHydrateJob: {
          jobId: null,
          projectId: payload.project_id,
          label,
          status: "failed",
          progress: 0,
          message: cause instanceof Error ? cause.message : "当地数据自动加载失败。",
        },
      });
    }
  },

  cancelRegionAutoHydrate: async () => {
    const current = get().regionHydrateJob;
    if (!current) return;
    const seq = ++_regionHydrateSeq;
    clearRegionHydrateTimer();
    if (current.jobId) {
      try {
        await apiPost(`/api/v1/system/jobs/${encodeURIComponent(current.jobId)}/cancel`, {});
      } catch {
        // Best-effort cancel
      }
    }
    if (seq === _regionHydrateSeq) {
      set({
        regionHydrateJob: {
          ...current,
          status: "cancelled",
          message: "已取消当地数据下载。",
        },
      });
    }
  },

  dismissRegionHydrateBanner: () => {
    const current = get().regionHydrateJob;
    if (current && current.status !== "running" && current.status !== "queued") {
      ++_regionHydrateSeq;
      clearRegionHydrateTimer();
    }
    set({ regionHydrateJob: null });
  },

  setMapDrawMode: (mode) => set({ mapDrawMode: mode }),

  setSyntaxScopePolygon: (poly) => set({ syntaxScopePolygon: poly }),

  navigateToStudio: (studio, tab, stageCode) => {
    const definition = STUDIOS.find((entry) => entry.id === studio);
    const selectedTab = tab ?? definition?.tabs[0].id ?? (studio === "nano-banana" ? "image" : "projects");
    const legacy = studioToLegacyLocation(studio, selectedTab);
    const stage = stageCode ?? Object.keys(STAGE_STUDIOS).sort().find((code) => {
      const entry = STAGE_STUDIOS[code];
      return entry.studio === studio && (!entry.tab || entry.tab === selectedTab);
    }) ?? Object.keys(STAGE_STUDIOS).sort().find((code) => STAGE_STUDIOS[code].studio === studio);
    const leavingMapStudio =
      studio !== "site" && studio !== "diagnosis" && studio !== "masterplan";
    set({
      activeStudio: studio, activeInspectorTab: selectedTab,
      activeRoute: legacy.route, activeSubTab: legacy.tab,
      ...(stage ? { activeStageCode: stage } : {}),
      ...(leavingMapStudio ? { harnessLaunchRequest: null } : {}),
    });
    if (typeof window !== "undefined") {
      const nextHash = studioToHash(studio, selectedTab);
      if (nextHash && window.location.hash !== nextHash) {
        try {
          window.history.replaceState(null, "", nextHash);
        } catch {
          // Restricted environments may block history updates.
        }
      }
    }
  },

  setSidebarCollapsed: (value) => {
    set({ sidebarCollapsed: value });
    if (useLayoutStore.getState().sidebarCollapsed !== value) {
      useLayoutStore.getState().setSidebarCollapsed(value);
    }
    try {
      window.localStorage.setItem(SIDEBAR_STORAGE_KEY, value ? "1" : "0");
    } catch {
      // Restricted renderers can still use session state.
    }
  },

  setInspectorOpen: (value) => {
    set({ inspectorOpen: value });
    const layout = useLayoutStore.getState();
    if (value) {
      layout.setActiveAuxTab("inspector");
    } else if (layout.auxOpen && layout.activeAuxTabId === "inspector") {
      layout.setAuxOpen(false);
    }
  },

  // Legacy callers can still request the assistant, but neither pane resizes or closes the other.
  setInspectorPaneMode: (mode) => {
    set({ inspectorPaneMode: "inspector", ...(mode === "copilot" ? { copilotOpen: true } : {}) });
    if (mode === "copilot") {
      useLayoutStore.getState().setActiveAuxTab("copilot");
    } else {
      useLayoutStore.getState().setActiveAuxTab("inspector");
    }
  },

  setActiveRoute: (route, subTab) => {
    const destination = legacyRouteToStudio(route, subTab ?? LEGACY_DEFAULT_TABS[route]);
    get().navigateToStudio(destination.studio, destination.tab);
  },

  setActiveSubTab: (subTab) => {
    const current = get();
    if (current.activeSubTab !== subTab) current.setActiveRoute(current.activeRoute, subTab);
  },

  navigateToStage: (stageCode) => {
    const code = stageCode.replace(/^stage[_-]?/i, "").padStart(2, "0");
    const target = STAGE_STUDIOS[code];
    if (target) get().navigateToStudio(target.studio, target.tab, code);
  },

  setSelectedPlotId: (plotId) => {
    set({ selectedPlotId: plotId == null ? null : String(plotId) });
  },

  setMpiResult: (result) => {
    set((state) => {
      if (result && (result.project_id !== state.activeProjectId ||
          !["ok","missing_data"].includes(result.status) || !Array.isArray(result.ranking))) return state;
      const rows = result?.status === "ok" ? result.ranking : [];
      const scores = new Map<string, FusedPlot>();
      const active = new Map(state.fusedPlots.map(p => [String(p.plot_id), p]));
      for (const [index, item] of rows.entries()) {
        const id = String(item?.plot_id ?? "").trim();
        const plot = active.get(id);
        if (!id || !plot || scores.has(id) || !Number.isFinite(item.mpi_score) ||
            (item.project_id != null && item.project_id !== state.activeProjectId) ||
            (item.name && item.name !== plot.name)) return state;
        scores.set(id, {...item,rank:item.rank ?? index+1});
      }
      return {
        mpiResult: rows.length ? result : null,
        fusedPlots: state.fusedPlots.map(p => {
          const item = scores.get(String(p.plot_id));
          return {...p, mpi_score:item?.mpi_score, rank:item?.rank,
            priority_tier:item?.priority_tier ?? item?.priority, priority:item?.priority};
        }),
      };
    });
  },

  setSpatialSyntaxSummary: (summary) => {
    set({ spatialSyntaxSummary: summary });
  },

  setCopilotOpen: (open) => {
    set({ copilotOpen: open });
    const layout = useLayoutStore.getState();
    if (open) {
      layout.setActiveAuxTab("copilot");
    } else if (layout.auxOpen && layout.activeAuxTabId === "copilot") {
      layout.setAuxOpen(false);
    }
  },

  setSettingsOpen: (open) => onSettingsExit(!open && get().settingsOpen, () => {
    set({ settingsOpen: open, ...(open ? { guideOpen: false } : {}) });
  }),

  setGuideOpen: (open) => onSettingsExit(open && get().settingsOpen, () => {
    set({ guideOpen: open, ...(open ? { settingsOpen: false } : {}) });
  }),

  startTour: (stepIndex = 0) => onSettingsExit(get().settingsOpen, () => {
    set({
      guideOpen: false,
      settingsOpen: false,
      sidebarCollapsed: false,
      inspectorOpen: true,
      inspectorPaneMode: "inspector",
      copilotOpen: false,
      tourActive: true,
      tourStepIndex: Math.max(0, stepIndex),
    });
  }),

  setTourStepIndex: (index) => {
    set({ tourStepIndex: Math.max(0, index) });
  },

  finishTour: (markDone = true) => {
    if (markDone) {
      writeTourCompleted(true);
    }
    set({
      tourActive: false,
      tourStepIndex: 0,
      ...(markDone ? { tourCompleted: true } : {}),
    });
  },

  refreshSystemHud: async () => {
    if (_inFlightHudPromise) return _inFlightHudPromise;
    const reqSeq = ++_hudReqSeq;
    let task!: Promise<void>;
    task = (async () => {
      try {
        const [enginesRes, projectsRes] = await Promise.allSettled([
          apiGet<any>("/api/v1/system/engines"),
          apiGet<any>("/api/v1/system/projects"),
        ]);

        if (reqSeq !== _hudReqSeq) return;

        const updates: Partial<StudioStoreState> = {};

        if (enginesRes.status === "fulfilled" && enginesRes.value) {
          const hud = enginesRes.value as EngineStatusHud;
          updates.enginesHud = hud;
          if (hud.active_project_id) {
            updates.activeProjectId = hud.active_project_id;
          }
          updates.stageBus = extractStageBusFromHud(hud);
        }

        if (projectsRes.status === "fulfilled" && projectsRes.value) {
          const pData = projectsRes.value;
          const list: ProjectInfo[] = Array.isArray(pData)
            ? pData
            : Array.isArray(pData.projects)
            ? pData.projects
            : [];
          if (list.length > 0) {
            updates.projects = list.map((item) => ({
              ...item,
              id: item.id || item.project_id || "changchun_default",
            }));
          }
          if (pData.active_project_id) {
            updates.activeProjectId = pData.active_project_id;
          }
          if (pData.stage_bus && typeof pData.stage_bus === "object") {
            updates.stageBus = { ...(updates.stageBus || {}), ...pData.stage_bus };
          }
        }

        if (updates.activeProjectId && updates.activeProjectId !== get().activeProjectId) {
          updates.pendingStudioCapture = null;
          updates.pendingAtlasImage = null;
        }

        set(updates);
      } catch (_err) {
        // Keep existing state if backend is still warming up
      } finally {
        if (_inFlightHudPromise === task) {
          _inFlightHudPromise = null;
        }
      }
    })();
    _inFlightHudPromise = task;
    return task;
  },

  refreshFusedPlots: async (fresh = false) => {
    if (_inFlightPlotsPromise && !fresh) return _inFlightPlotsPromise;
    const reqSeq = ++_plotsReqSeq;
    const lockedAtStart = get().lockedTargetPlot;
    set({ loading: true });
    let task!: Promise<void>;
    task = (async () => {
      try {
        const [plotsRes, syntaxRes, osmCtxRes] = await Promise.allSettled([
          apiGet<any>("/api/v1/diagnosis/fused-plots"),
          apiGet<any>("/api/v1/diagnosis/spatial-syntax/summary"),
          apiGet<any>("/api/v1/gis-catalog/context/status"),
        ]);

        if (reqSeq !== _plotsReqSeq) return;

        const updates: Partial<StudioStoreState> = { loading: false };

        if (plotsRes.status === "fulfilled" && plotsRes.value) {
          const payload = plotsRes.value;
          // On boot the active project and the map load concurrently.
          if (_inFlightHudPromise) await _inFlightHudPromise;
          if (reqSeq !== _plotsReqSeq) return;
          if (payload.active_project_id !== get().activeProjectId ||
              payload.viewport?.project_id !== payload.active_project_id) {
            set({loading: false});
            return;
          }
          const plots: FusedPlot[] = Array.isArray(payload.plots)
            ? payload.plots
            : Array.isArray(payload.items)
            ? payload.items
            : Array.isArray(payload)
            ? payload
            : [];

          const stamp = payload.project_id === payload.active_project_id &&
            payload.project_version === payload.viewport.project_version &&
            typeof payload.diagnosis_stamp === "string" ? payload.diagnosis_stamp : null;
          updates.fusedPlots = plots.map(plot => ({ ...plot, observation_stamp: stamp }));

          if (payload.geojson && payload.geojson.type === "FeatureCollection") {
            updates.fusedPlotsGeojson = payload.geojson;
          } else if (payload.plots_geojson && payload.plots_geojson.type === "FeatureCollection") {
            updates.fusedPlotsGeojson = payload.plots_geojson;
          }

          if (payload.boundary_geojson && payload.boundary_geojson.type === "FeatureCollection") {
            updates.boundaryGeojson = payload.boundary_geojson;
          }

          if (payload.massing && payload.massing.type === "FeatureCollection") {
            updates.massingGeojson = payload.massing;
          }

          if (payload.viewport && typeof payload.viewport === "object") {
            updates.projectViewport = payload.viewport;
          }

          const locked = get().lockedTargetPlot === lockedAtStart ? payload.target_plot : get().lockedTargetPlot;
          const lockedId = String(locked?.plot_id ?? "").trim();
          const matches = plots.filter(p => String(p.plot_id) === lockedId);
          updates.lockedTargetPlot = lockedId && matches.length === 1 &&
            matches[0].name === locked?.name && locked.project_id === payload.active_project_id ? locked : null;

          // Only an explicit plot selection should fly the camera.
          if (payload.stage_bus && typeof payload.stage_bus === "object") {
            updates.stageBus = { ...get().stageBus, ...payload.stage_bus };
          }
        }

        const syntax = syntaxRes.status === "fulfilled" ? syntaxRes.value?.summary : null;
        const scope = plotsRes.status === "fulfilled" ? plotsRes.value : null;
        updates.spatialSyntaxSummary = syntax?.project_id === get().activeProjectId &&
          syntax.project_version === scope?.project_version && syntax.diagnosis_stamp &&
          syntax.diagnosis_stamp === scope?.diagnosis_stamp ? syntax : null;

        if (osmCtxRes.status === "fulfilled" && osmCtxRes.value) {
          updates.osmContextMeta = osmDisplayMeta(osmCtxRes.value);
        }

        set(updates);
      } catch (_err) {
        if (reqSeq === _plotsReqSeq) {
          set({ loading: false });
        }
      } finally {
        if (_inFlightPlotsPromise === task) {
          _inFlightPlotsPromise = null;
        }
      }
    })();
    _inFlightPlotsPromise = task;
    return task;
  },

  switchProject: async (projectId) => {
    if (!projectId) return;
    const switchSeq = ++_projectReqSeq;
    _hudReqSeq += 1;
    _plotsReqSeq += 1;
    _inFlightHudPromise = null;
    _inFlightPlotsPromise = null;
    set({ loading: true });
    try {
      const res = await apiPost<any>(`/api/v1/system/projects/${encodeURIComponent(projectId)}/switch`, {
        project_id: projectId,
      });
      if (switchSeq !== _projectReqSeq) return;
      if (res?.active_project_id !== projectId) throw Error("工程已切换，请刷新。");
      set({
        activeProjectId: projectId,
        selectedPlotId: null,
        lockedTargetPlot: null,
        fusedPlots: [],
        syntaxRun: undefined,
        spatialSyntaxSummary: null,
        mpiResult: null,
        stageBus: {},
        fusedPlotsGeojson: null,
        massingGeojson: null,
        boundaryGeojson: null,
        mapDrawMode: "none",
        syntaxScopePolygon: null,
        osmContextMeta: null,
        pendingStudioCapture: null,
        pendingAtlasImage: null,
        mvtRevision: get().mvtRevision + 1,
        projectViewport: res?.viewport?.project_id === projectId ? res.viewport : null,
      });
      await Promise.all([
        get().refreshSystemHud(),
        get().refreshFusedPlots(),
      ]);
    } catch (_err) {
      set({ loading: false });
    }
  },

  createProject: async (payload) => {
    const switchSeq = ++_projectReqSeq;
    _hudReqSeq += 1;
    _plotsReqSeq += 1;
    _inFlightHudPromise = null;
    _inFlightPlotsPromise = null;
    set({ loading: true });
    try {
      const res = await apiPost<any>("/api/v1/system/projects", {
        action: "create",
        ...payload,
      });
      if (switchSeq !== _projectReqSeq) return false;
      const newId = res?.project_id;
      if (res?.status !== "ok" || !newId || res.active_project_id !== newId ||
          res.viewport?.project_id !== newId || (res.project?.project_id && res.project.project_id !== newId)) {
        throw Error("新建工程回执不一致，请刷新工程列表。");
      }
      set({
        activeProjectId: newId,
        selectedPlotId: null,
        lockedTargetPlot: null,
        fusedPlots: [],
        syntaxRun: undefined,
        spatialSyntaxSummary: null,
        mpiResult: null,
        stageBus: {},
        fusedPlotsGeojson: null,
        massingGeojson: null,
        boundaryGeojson: null,
        mapDrawMode: "none",
        syntaxScopePolygon: null,
        osmContextMeta: null,
        pendingStudioCapture: null,
        pendingAtlasImage: null,
        mvtRevision: get().mvtRevision + 1,
        projectViewport: res.viewport,
      });
      await Promise.all([get().refreshSystemHud(), get().refreshFusedPlots()]);
      return switchSeq === _projectReqSeq && get().activeProjectId === newId;
    } catch (cause) {
      if (switchSeq !== _projectReqSeq) return false;
      throw cause;
    } finally {
      if (switchSeq === _projectReqSeq) set({ loading: false });
    }
  },

  deleteProject: async (projectId) => {
    if (!projectId || projectId === "changchun_default") return;
    const switchSeq = ++_projectReqSeq;
    _hudReqSeq += 1;
    _plotsReqSeq += 1;
    _inFlightHudPromise = null;
    _inFlightPlotsPromise = null;
    set({ loading: true });
    try {
      const res = await apiDelete<any>(`/api/v1/system/projects/${encodeURIComponent(projectId)}`);
      if (switchSeq !== _projectReqSeq) return;
      const nextId = res?.active_project_id || "changchun_default";
      set({
        activeProjectId: nextId,
        selectedPlotId: null,
        lockedTargetPlot: null,
        fusedPlots: [],
        syntaxRun: undefined,
        spatialSyntaxSummary: null,
        mpiResult: null,
        projectViewport: null,
        stageBus: {},
        fusedPlotsGeojson: null,
        massingGeojson: null,
        boundaryGeojson: null,
        mapDrawMode: "none",
        syntaxScopePolygon: null,
        osmContextMeta: null,
        pendingStudioCapture: null,
        pendingAtlasImage: null,
        mvtRevision: get().mvtRevision + 1,
      });
      await Promise.all([get().refreshSystemHud(), get().refreshFusedPlots()]);
    } finally {
      set({ loading: false });
    }
  },

  updatePlotMassing: async (plotId, params) => {
    const project = get().activeProjectId, epoch = _projectReqSeq;
    const res = await apiPut<any>(
      `/api/v1/diagnosis/plots/${encodeURIComponent(String(plotId))}/massing`,
      { ...params, project_id: project, plot_shape_id: params.plot_shape_id ??
        get().fusedPlots.find(p => String(p.plot_id) === String(plotId))?.plot_shape_id }
    );
    if (epoch !== _projectReqSeq || project !== get().activeProjectId || res.project_id !== project) return res;
    const updatedPlot = res?.plot;
    set((state) => {
      const nextPlots = updatedPlot
        ? state.fusedPlots.map((p) =>
            String(p.plot_id) === String(plotId) ? { ...p, ...updatedPlot } : p
          )
        : state.fusedPlots;
      const nextFc =
        updatedPlot && state.fusedPlotsGeojson
          ? {
              ...state.fusedPlotsGeojson,
              features: state.fusedPlotsGeojson.features.map((f) => {
                const pid = f?.properties?.plot_id ?? f?.id;
                if (String(pid) !== String(plotId)) return f;
                return {
                  ...f,
                  properties: { ...f.properties, ...updatedPlot },
                };
              }),
            }
          : state.fusedPlotsGeojson;
      const nextLocked =
        updatedPlot &&
        state.lockedTargetPlot &&
        String(state.lockedTargetPlot.plot_id) === String(plotId)
          ? { ...state.lockedTargetPlot, ...updatedPlot }
          : state.lockedTargetPlot;
      return {
        fusedPlots: nextPlots,
        fusedPlotsGeojson: nextFc,
        ...(res?.massing ? { massingGeojson: res.massing } : {}),
        lockedTargetPlot: nextLocked,
      };
    });
    return res;
  },

  applyMassingPreset: async (preset) => {
    const project = get().activeProjectId, epoch = _projectReqSeq;
    const res = await apiPost<any>("/api/v1/diagnosis/plots/massing/preset", { preset, project_id: project });
    if (epoch !== _projectReqSeq || project !== get().activeProjectId || res.project_id !== project) return res;
    await get().refreshFusedPlots(true);
    return res;
  },

  createCustomPlot: async (payload) => {
    const project = get().activeProjectId, epoch = _projectReqSeq;
    const res = await apiPost<any>("/api/v1/diagnosis/plots/draw", { ...payload, project_id: project });
    if (epoch !== _projectReqSeq || project !== get().activeProjectId || res.project_id !== project) return res;
    await get().refreshFusedPlots(true);
    if (epoch === _projectReqSeq && project === get().activeProjectId && res?.plot?.plot_id) {
      set({ selectedPlotId: String(res.plot.plot_id) });
    }
    return res;
  },

  deleteCustomPlot: async (plotId) => {
    const project = get().activeProjectId, epoch = _projectReqSeq;
    const shape = get().fusedPlots.find(p => String(p.plot_id) === String(plotId))?.plot_shape_id;
    const query = new URLSearchParams({project_id: project});
    if (shape) query.set("plot_shape_id", shape);
    const res = await apiDelete<any>(
      `/api/v1/diagnosis/plots/${encodeURIComponent(String(plotId))}?${query}`
    );
    if (epoch !== _projectReqSeq || project !== get().activeProjectId || res.project_id !== project) return res;
    set((state) => ({
      selectedPlotId:
        String(state.selectedPlotId) === String(plotId) ? null : state.selectedPlotId,
      lockedTargetPlot:
        String(state.lockedTargetPlot?.plot_id) === String(plotId)
          ? null
          : state.lockedTargetPlot,
    }));
    await get().refreshFusedPlots(true);
    return res;
  },

  lockTargetPlot: async (plotOrId) => {
    const obj = typeof plotOrId === "object" ? plotOrId : null;
    const plotId = String((obj ? obj.plot_id : plotOrId) ?? "").trim();
    const {activeProjectId: project, fusedPlots, mvtRevision, selectedPlotId} = get();
    const matches = fusedPlots.filter(p => String(p.plot_id) === plotId);
    const plot = matches[0];
    if (!project || !plotId || matches.length !== 1 || !plot.name?.trim() ||
        (obj?.name && obj.name !== plot.name) || (obj?.project_id && obj.project_id !== project)) return false;
    const epoch = _projectReqSeq;
    const seq = ++_lockReqSeq;
    try {
      const res = await apiPost<any>("/api/v1/diagnosis/target-plot", {
        project_id:project, plot_id:plotId, plot_name:plot.name,
      });
      const state = get();
      const locked = res?.target_plot;
      if (epoch !== _projectReqSeq || seq !== _lockReqSeq || state.activeProjectId !== project ||
          state.mvtRevision !== mvtRevision || res?.status !== "ok" || res.project_id !== project ||
          locked?.project_id !== project || String(locked.plot_id ?? "").trim() !== plotId ||
          locked.name !== plot.name ||
          !state.fusedPlots.some(p => String(p.plot_id) === plotId && p.name === plot.name)) return false;
      set({
        lockedTargetPlot: locked,
        selectedPlotId: state.selectedPlotId === selectedPlotId ? plotId : state.selectedPlotId,
        stageBus: {
          ...state.stageBus,
          "05": { ...state.stageBus["05"], completed: state.stageBus["05"]?.completed === true,
            target_plot_id: plotId, target_plot_name: locked.name },
          target_plot: locked,
        },
      });
      return true;
    } catch {
      return false;
    }
  },

  refreshJobs: async () => {
    if (_inFlightJobsPromise) return _inFlightJobsPromise;
    const reqSeq = ++_jobsReqSeq;
    let task!: Promise<void>;
    task = (async () => {
      try {
        const res = await apiGet<any>("/api/v1/system/jobs");
        if (reqSeq !== _jobsReqSeq) return;
        const list: BackgroundJob[] = Array.isArray(res)
          ? res
          : Array.isArray(res?.jobs)
          ? res.jobs
          : [];
        set({ jobs: list });
      } catch (_err) {
        // ignore polling error
      } finally {
        if (_inFlightJobsPromise === task) {
          _inFlightJobsPromise = null;
        }
      }
    })();
    _inFlightJobsPromise = task;
    return task;
  },
}));
