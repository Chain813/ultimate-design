import { create } from "zustand";

export const LAYOUT_STORAGE_KEY = "ud.layout.v1";

export const SIDEBAR_DEFAULT_WIDTH = 256;
export const SIDEBAR_MIN_WIDTH = 232;
export const SIDEBAR_MAX_WIDTH = 288;
export const SIDEBAR_HIDE_THRESHOLD = 96;

export const AUX_DEFAULT_WIDTH = 448;
export const AUX_MIN_WIDTH = 360;
export const AUX_MAX_WIDTH = 600;
export const AUX_HIDE_THRESHOLD = 180;

export const CENTER_MAP_DEFAULT_RATIO = 0.5;
export const CENTER_MAP_MIN_RATIO = 0.14;
export const CENTER_MAP_MAX_RATIO = 0.86;

export const NARROW_VIEWPORT_BREAKPOINT = 1320;
export const MIN_CENTER_WORKSPACE_WIDTH = 480;

export type ShellMode = "docked" | "floating";
export type LayoutPreset = "map" | "balanced" | "tool";
export type AuxTabKind = "copilot" | "inspector" | "artifacts" | "jobs";
export type SplitTarget = "sidebar" | "center" | "aux";

export interface AuxTab {
  id: string;
  kind: AuxTabKind;
  title: string;
  closable: boolean;
  artifactId?: string;
}

export interface ProjectLayoutSnapshot {
  shellMode: ShellMode;
  preset: LayoutPreset;
  sidebarCollapsed: boolean;
  sidebarWidth: number;
  lastExpandedSidebarWidth: number;
  centerMapRatio: number;
  lastExpandedMapRatio: number;
  auxOpen: boolean;
  auxWidth: number;
  lastExpandedAuxWidth: number;
  activeAuxTabId: string;
  auxTabs: AuxTab[];
  mainMaximized: boolean;
}

export interface PersistedLayoutPayload {
  version: 1;
  activeProjectId: string;
  byProject: Record<string, ProjectLayoutSnapshot>;
}

export interface ResponsiveGridMetrics {
  sidebarCol: number;
  auxCol: number;
  sidebarOverlay: boolean;
  auxOverlay: boolean;
  effectiveAuxWidth: number;
}

export function createDefaultAuxTabs(): AuxTab[] {
  return [
    { id: "copilot", kind: "copilot", title: "AI 助手", closable: false },
    { id: "inspector", kind: "inspector", title: "属性检查器", closable: false },
  ];
}

export function createDefaultLayoutSnapshot(): ProjectLayoutSnapshot {
  return {
    shellMode: "docked",
    preset: "balanced",
    sidebarCollapsed: false,
    sidebarWidth: SIDEBAR_DEFAULT_WIDTH,
    lastExpandedSidebarWidth: SIDEBAR_DEFAULT_WIDTH,
    centerMapRatio: CENTER_MAP_DEFAULT_RATIO,
    lastExpandedMapRatio: CENTER_MAP_DEFAULT_RATIO,
    auxOpen: true,
    auxWidth: AUX_DEFAULT_WIDTH,
    lastExpandedAuxWidth: AUX_DEFAULT_WIDTH,
    activeAuxTabId: "copilot",
    auxTabs: createDefaultAuxTabs(),
    mainMaximized: false,
  };
}

function clamp(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, value));
}

function sanitizeAuxTabs(raw: unknown): AuxTab[] {
  const defaults = createDefaultAuxTabs();
  if (!Array.isArray(raw)) return defaults;
  const validKinds = new Set<AuxTabKind>(["copilot", "inspector", "artifacts", "jobs"]);
  const seen = new Set<string>();
  const cleaned: AuxTab[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const candidate = item as Partial<AuxTab>;
    const id = typeof candidate.id === "string" ? candidate.id.trim() : "";
    if (!id || seen.has(id) || !candidate.kind || !validKinds.has(candidate.kind)) continue;
    seen.add(id);
    cleaned.push({
      id,
      kind: candidate.kind,
      title: typeof candidate.title === "string" && candidate.title.trim() ? candidate.title.trim() : id,
      closable: Boolean(candidate.closable),
      ...(typeof candidate.artifactId === "string" && candidate.artifactId ? { artifactId: candidate.artifactId } : {}),
    });
  }
  for (const base of [...defaults].reverse()) {
    if (!seen.has(base.id)) cleaned.unshift(base);
  }
  return cleaned;
}

export function sanitizeLayoutSnapshot(raw: unknown): ProjectLayoutSnapshot {
  const fallback = createDefaultLayoutSnapshot();
  if (!raw || typeof raw !== "object") return fallback;
  const data = raw as Partial<ProjectLayoutSnapshot>;
  const shellMode: ShellMode = data.shellMode === "floating" ? "floating" : "docked";
  const preset: LayoutPreset = data.preset === "map" || data.preset === "tool" ? data.preset : "balanced";
  const lastExpandedSidebarWidth = clamp(
    typeof data.lastExpandedSidebarWidth === "number" ? data.lastExpandedSidebarWidth : SIDEBAR_DEFAULT_WIDTH,
    SIDEBAR_MIN_WIDTH,
    SIDEBAR_MAX_WIDTH,
  );
  const sidebarWidth = clamp(
    typeof data.sidebarWidth === "number" ? data.sidebarWidth : lastExpandedSidebarWidth,
    SIDEBAR_MIN_WIDTH,
    SIDEBAR_MAX_WIDTH,
  );
  const lastExpandedAuxWidth = clamp(
    typeof data.lastExpandedAuxWidth === "number" ? data.lastExpandedAuxWidth : AUX_DEFAULT_WIDTH,
    AUX_MIN_WIDTH,
    AUX_MAX_WIDTH,
  );
  const auxWidth = clamp(
    typeof data.auxWidth === "number" ? data.auxWidth : lastExpandedAuxWidth,
    AUX_MIN_WIDTH,
    AUX_MAX_WIDTH,
  );
  const lastExpandedMapRatio = clamp(
    typeof data.lastExpandedMapRatio === "number" ? data.lastExpandedMapRatio : CENTER_MAP_DEFAULT_RATIO,
    CENTER_MAP_MIN_RATIO,
    CENTER_MAP_MAX_RATIO,
  );
  const centerMapRatio = clamp(
    typeof data.centerMapRatio === "number" ? data.centerMapRatio : lastExpandedMapRatio,
    CENTER_MAP_MIN_RATIO,
    CENTER_MAP_MAX_RATIO,
  );
  const auxTabs = sanitizeAuxTabs(data.auxTabs);
  const activeAuxTabId =
    typeof data.activeAuxTabId === "string" && auxTabs.some((t) => t.id === data.activeAuxTabId)
      ? data.activeAuxTabId
      : auxTabs[0].id;

  return {
    shellMode,
    preset,
    sidebarCollapsed: Boolean(data.sidebarCollapsed),
    sidebarWidth,
    lastExpandedSidebarWidth,
    centerMapRatio,
    lastExpandedMapRatio,
    auxOpen: typeof data.auxOpen === "boolean" ? data.auxOpen : true,
    auxWidth,
    lastExpandedAuxWidth,
    activeAuxTabId,
    auxTabs,
    mainMaximized: Boolean(data.mainMaximized),
  };
}

export function loadPersistedLayout(storage?: Pick<Storage, "getItem"> | null): PersistedLayoutPayload {
  const empty: PersistedLayoutPayload = { version: 1, activeProjectId: "default", byProject: {} };
  const target = storage ?? (typeof window !== "undefined" ? window.localStorage : null);
  if (!target) return empty;
  try {
    const raw = target.getItem(LAYOUT_STORAGE_KEY);
    if (!raw) return empty;
    const parsed = JSON.parse(raw) as Partial<PersistedLayoutPayload>;
    if (!parsed || parsed.version !== 1 || !parsed.byProject || typeof parsed.byProject !== "object") {
      return empty;
    }
    const byProject: Record<string, ProjectLayoutSnapshot> = {};
    for (const [key, value] of Object.entries(parsed.byProject)) {
      if (!key) continue;
      byProject[key] = sanitizeLayoutSnapshot(value);
    }
    const activeProjectId = typeof parsed.activeProjectId === "string" && parsed.activeProjectId ? parsed.activeProjectId : "default";
    return { version: 1, activeProjectId, byProject };
  } catch {
    return empty;
  }
}

let persistTimer: ReturnType<typeof setTimeout> | null = null;
let hasLocalLayoutMutation = false;

function schedulePersistLayout(payload: PersistedLayoutPayload, immediate = false): void {
  hasLocalLayoutMutation = true;
  if (typeof window === "undefined") return;
  const write = () => {
    persistTimer = null;
    try {
      window.localStorage.setItem(LAYOUT_STORAGE_KEY, JSON.stringify(payload));
    } catch {
      // Restricted renderers can continue using in-memory layout state.
    }
    if (window.udDesktop?.setDesktopPreferences) {
      void window.udDesktop.setDesktopPreferences({ layout: payload as unknown as Record<string, unknown> }).catch(() => {
        // Ignore IPC write failures; localStorage copy remains intact.
      });
    }
  };
  if (persistTimer) {
    clearTimeout(persistTimer);
    persistTimer = null;
  }
  if (immediate) {
    write();
  } else {
    persistTimer = setTimeout(write, 200);
  }
}

/** Hydrates layout state from Electron desktop preferences when available, without clobbering newer user changes. */
export async function hydrateLayoutFromDesktopPreferences(): Promise<void> {
  if (typeof window === "undefined" || !window.udDesktop?.getDesktopPreferences) return;
  try {
    const prefs = await window.udDesktop.getDesktopPreferences();
    if (hasLocalLayoutMutation || !prefs?.layout || typeof prefs.layout !== "object") return;
    const raw = prefs.layout as Partial<PersistedLayoutPayload>;
    if (raw.version !== 1 || !raw.byProject || typeof raw.byProject !== "object") return;
    const byProject: Record<string, ProjectLayoutSnapshot> = {};
    for (const [key, value] of Object.entries(raw.byProject)) {
      if (!key) continue;
      byProject[key] = sanitizeLayoutSnapshot(value);
    }
    const activeProjectId =
      typeof raw.activeProjectId === "string" && raw.activeProjectId ? raw.activeProjectId : useLayoutStore.getState().activeProjectId;
    const currentId = useLayoutStore.getState().activeProjectId;
    const targetProjectId = byProject[currentId] ? currentId : activeProjectId;
    const nextSnapshot = byProject[targetProjectId] ?? createDefaultLayoutSnapshot();
    useLayoutStore.setState({
      version: 1,
      activeProjectId: targetProjectId,
      byProject: { ...byProject, [targetProjectId]: nextSnapshot },
      ...nextSnapshot,
    });
  } catch {
    // Keep localStorage/default layout state when preferences IPC is unavailable.
  }
}

/**
 * Computes CSS Grid column widths and narrow-screen overlay degradation.
 * Guarantees the center primary workspace never shrinks below MIN_CENTER_WORKSPACE_WIDTH (480px).
 */
export function computeResponsiveGridMetrics(
  viewportWidth: number,
  state: Pick<ProjectLayoutSnapshot, "sidebarCollapsed" | "sidebarWidth" | "auxOpen" | "auxWidth" | "mainMaximized">,
): ResponsiveGridMetrics {
  const safeViewport = Number.isFinite(viewportWidth) && viewportWidth > 0 ? viewportWidth : 1440;
  if (state.mainMaximized) {
    return {
      sidebarCol: 0,
      auxCol: 0,
      sidebarOverlay: false,
      auxOverlay: false,
      effectiveAuxWidth: clamp(state.auxWidth, AUX_MIN_WIDTH, AUX_MAX_WIDTH),
    };
  }

  const desiredSidebar = state.sidebarCollapsed ? 0 : clamp(state.sidebarWidth, SIDEBAR_MIN_WIDTH, SIDEBAR_MAX_WIDTH);
  const desiredAux = state.auxOpen ? clamp(state.auxWidth, AUX_MIN_WIDTH, AUX_MAX_WIDTH) : 0;

  if (safeViewport >= NARROW_VIEWPORT_BREAKPOINT) {
    // Even on wide screens, guard against impossible sums.
    const maxAux = Math.max(AUX_MIN_WIDTH, safeViewport - desiredSidebar - MIN_CENTER_WORKSPACE_WIDTH);
    const auxCol = desiredAux > 0 ? Math.min(desiredAux, maxAux) : 0;
    return {
      sidebarCol: desiredSidebar,
      auxCol,
      sidebarOverlay: false,
      auxOverlay: false,
      effectiveAuxWidth: auxCol || clamp(state.auxWidth, AUX_MIN_WIDTH, AUX_MAX_WIDTH),
    };
  }

  // Narrow viewport (< 1320px, e.g. 1200x720 minimum window):
  // Prefer compact docked AuxDock (360-400px) if center still stays >= 480px; otherwise promote AuxDock to overlay.
  const narrowAuxTarget = Math.min(desiredAux, 400);
  const remainingWithBoth = safeViewport - desiredSidebar - narrowAuxTarget;
  if (desiredAux > 0 && remainingWithBoth >= MIN_CENTER_WORKSPACE_WIDTH) {
    return {
      sidebarCol: desiredSidebar,
      auxCol: Math.max(AUX_MIN_WIDTH, narrowAuxTarget),
      sidebarOverlay: false,
      auxOverlay: false,
      effectiveAuxWidth: Math.max(AUX_MIN_WIDTH, narrowAuxTarget),
    };
  }

  // If sidebar + center still fit >= 480px, keep sidebar docked and show AuxDock as an overlay drawer.
  if (safeViewport - desiredSidebar >= MIN_CENTER_WORKSPACE_WIDTH) {
    return {
      sidebarCol: desiredSidebar,
      auxCol: 0,
      sidebarOverlay: false,
      auxOverlay: desiredAux > 0,
      effectiveAuxWidth: Math.min(400, Math.max(AUX_MIN_WIDTH, safeViewport - 80)),
    };
  }

  // Extremely narrow viewport: both side panels become overlays so center workspace stays unobstructed.
  return {
    sidebarCol: 0,
    auxCol: 0,
    sidebarOverlay: desiredSidebar > 0,
    auxOverlay: desiredAux > 0,
    effectiveAuxWidth: Math.min(380, Math.max(320, safeViewport - 48)),
  };
}

export interface LayoutStoreState extends ProjectLayoutSnapshot {
  version: 1;
  activeProjectId: string;
  byProject: Record<string, ProjectLayoutSnapshot>;

  switchProject: (projectId: string) => void;
  setShellMode: (mode: ShellMode) => void;
  toggleShellMode: () => void;
  applyPreset: (preset: LayoutPreset) => void;

  setSidebarCollapsed: (collapsed: boolean) => void;
  toggleSidebar: () => void;
  setSidebarWidth: (width: number, persistNow?: boolean) => void;
  commitSidebarDrag: (rawWidth: number, restoreWidth?: number) => void;

  setAuxOpen: (open: boolean) => void;
  toggleAux: () => void;
  setAuxWidth: (width: number, persistNow?: boolean) => void;
  commitAuxDrag: (rawWidth: number, restoreWidth?: number) => void;

  setCenterMapRatio: (ratio: number, persistNow?: boolean) => void;
  commitCenterMapDrag: (rawRatio: number, restoreRatio?: number) => void;

  openAuxTab: (tab: AuxTab) => void;
  closeAuxTab: (tabId: string) => void;
  setActiveAuxTab: (tabId: string) => void;

  setMainMaximized: (maximized: boolean) => void;
  toggleMainMaximized: () => void;
  ensureSplitVisible: () => void;
  ensureMapVisible: () => void;
  resetSplit: (target: SplitTarget) => void;
}

function extractSnapshot(state: ProjectLayoutSnapshot): ProjectLayoutSnapshot {
  return {
    shellMode: state.shellMode,
    preset: state.preset,
    sidebarCollapsed: state.sidebarCollapsed,
    sidebarWidth: state.sidebarWidth,
    lastExpandedSidebarWidth: state.lastExpandedSidebarWidth,
    centerMapRatio: state.centerMapRatio,
    lastExpandedMapRatio: state.lastExpandedMapRatio,
    auxOpen: state.auxOpen,
    auxWidth: state.auxWidth,
    lastExpandedAuxWidth: state.lastExpandedAuxWidth,
    activeAuxTabId: state.activeAuxTabId,
    auxTabs: state.auxTabs,
    mainMaximized: state.mainMaximized,
  };
}

const initialPersisted = loadPersistedLayout();
const initialSnapshot =
  initialPersisted.byProject[initialPersisted.activeProjectId] ?? createDefaultLayoutSnapshot();

export const useLayoutStore = create<LayoutStoreState>((set, get) => {
  const commit = (
    updater: (current: LayoutStoreState) => Partial<ProjectLayoutSnapshot>,
    immediate = false,
  ) => {
    set((state) => {
      const patch = updater(state);
      const nextSnapshot = extractSnapshot({ ...state, ...patch });
      const byProject = { ...state.byProject, [state.activeProjectId]: nextSnapshot };
      schedulePersistLayout(
        { version: 1, activeProjectId: state.activeProjectId, byProject },
        immediate,
      );
      return { ...patch, byProject };
    });
  };

  return {
    version: 1,
    activeProjectId: initialPersisted.activeProjectId,
    byProject: {
      ...initialPersisted.byProject,
      [initialPersisted.activeProjectId]: initialSnapshot,
    },
    ...initialSnapshot,

    switchProject: (projectId) => {
      const nextId = projectId?.trim() || "default";
      const state = get();
      if (state.activeProjectId === nextId) return;
      const savedCurrent = extractSnapshot(state);
      const nextByProject = { ...state.byProject, [state.activeProjectId]: savedCurrent };
      const nextSnapshot = nextByProject[nextId] ?? createDefaultLayoutSnapshot();
      nextByProject[nextId] = nextSnapshot;
      set({
        activeProjectId: nextId,
        byProject: nextByProject,
        ...nextSnapshot,
      });
      schedulePersistLayout({ version: 1, activeProjectId: nextId, byProject: nextByProject }, true);
    },

    setShellMode: (mode) => commit(() => ({ shellMode: mode, mainMaximized: false }), true),

    toggleShellMode: () =>
      commit((s) => ({ shellMode: s.shellMode === "docked" ? "floating" : "docked", mainMaximized: false }), true),

    applyPreset: (preset) =>
      commit((s) => {
        if (preset === "map") {
          return {
            preset: "map",
            mainMaximized: false,
            centerMapRatio: 1,
          };
        }
        if (preset === "tool") {
          return {
            preset: "tool",
            mainMaximized: false,
            centerMapRatio: 0,
            auxOpen: false,
          };
        }
        return {
          preset: "balanced",
          mainMaximized: false,
          centerMapRatio: clamp(s.lastExpandedMapRatio, CENTER_MAP_MIN_RATIO, CENTER_MAP_MAX_RATIO),
          auxOpen: true,
          auxWidth: clamp(s.lastExpandedAuxWidth, AUX_MIN_WIDTH, AUX_MAX_WIDTH),
        };
      }, true),

    setSidebarCollapsed: (collapsed) =>
      commit(
        (s) => ({
          sidebarCollapsed: collapsed,
          mainMaximized: false,
          sidebarWidth: collapsed
            ? s.sidebarWidth
            : clamp(s.lastExpandedSidebarWidth, SIDEBAR_MIN_WIDTH, SIDEBAR_MAX_WIDTH),
        }),
        true,
      ),

    toggleSidebar: () => {
      const current = get();
      current.setSidebarCollapsed(!current.sidebarCollapsed);
    },

    setSidebarWidth: (width, persistNow = false) =>
      commit(() => {
        const clamped = clamp(Math.round(width), SIDEBAR_MIN_WIDTH, SIDEBAR_MAX_WIDTH);
        return {
          sidebarCollapsed: false,
          sidebarWidth: clamped,
          lastExpandedSidebarWidth: clamped,
          mainMaximized: false,
        };
      }, persistNow),

    commitSidebarDrag: (rawWidth, restoreWidth) =>
      commit((s) => {
        if (rawWidth < SIDEBAR_HIDE_THRESHOLD) {
          return {
            sidebarCollapsed: true,
            lastExpandedSidebarWidth: clamp(
              typeof restoreWidth === "number" ? restoreWidth : s.lastExpandedSidebarWidth,
              SIDEBAR_MIN_WIDTH,
              SIDEBAR_MAX_WIDTH,
            ),
          };
        }
        const clamped = clamp(Math.round(rawWidth), SIDEBAR_MIN_WIDTH, SIDEBAR_MAX_WIDTH);
        return {
          sidebarCollapsed: false,
          sidebarWidth: clamped,
          lastExpandedSidebarWidth: clamped,
        };
      }, true),

    setAuxOpen: (open) =>
      commit(
        (s) => ({
          auxOpen: open,
          mainMaximized: false,
          auxWidth: open ? clamp(s.lastExpandedAuxWidth, AUX_MIN_WIDTH, AUX_MAX_WIDTH) : s.auxWidth,
        }),
        true,
      ),

    toggleAux: () => {
      const current = get();
      current.setAuxOpen(!current.auxOpen);
    },

    setAuxWidth: (width, persistNow = false) =>
      commit(() => {
        const clamped = clamp(Math.round(width), AUX_MIN_WIDTH, AUX_MAX_WIDTH);
        return {
          auxOpen: true,
          auxWidth: clamped,
          lastExpandedAuxWidth: clamped,
          mainMaximized: false,
        };
      }, persistNow),

    commitAuxDrag: (rawWidth, restoreWidth) =>
      commit((s) => {
        if (rawWidth < AUX_HIDE_THRESHOLD) {
          return {
            auxOpen: false,
            lastExpandedAuxWidth: clamp(
              typeof restoreWidth === "number" ? restoreWidth : s.lastExpandedAuxWidth,
              AUX_MIN_WIDTH,
              AUX_MAX_WIDTH,
            ),
          };
        }
        const clamped = clamp(Math.round(rawWidth), AUX_MIN_WIDTH, AUX_MAX_WIDTH);
        return {
          auxOpen: true,
          auxWidth: clamped,
          lastExpandedAuxWidth: clamped,
        };
      }, true),

    setCenterMapRatio: (ratio, persistNow = false) =>
      commit(() => {
        const clamped = clamp(Number(ratio.toFixed(4)), CENTER_MAP_MIN_RATIO, CENTER_MAP_MAX_RATIO);
        return {
          preset: "balanced",
          centerMapRatio: clamped,
          lastExpandedMapRatio: clamped,
        };
      }, persistNow),

    commitCenterMapDrag: (rawRatio, restoreRatio) =>
      commit((s) => {
        if (rawRatio < CENTER_MAP_MIN_RATIO) {
          return {
            preset: "tool",
            centerMapRatio: 0,
            lastExpandedMapRatio: clamp(
              typeof restoreRatio === "number" ? restoreRatio : s.lastExpandedMapRatio,
              CENTER_MAP_MIN_RATIO,
              CENTER_MAP_MAX_RATIO,
            ),
          };
        }
        if (rawRatio > CENTER_MAP_MAX_RATIO) {
          return {
            preset: "map",
            centerMapRatio: 1,
            lastExpandedMapRatio: clamp(
              typeof restoreRatio === "number" ? restoreRatio : s.lastExpandedMapRatio,
              CENTER_MAP_MIN_RATIO,
              CENTER_MAP_MAX_RATIO,
            ),
          };
        }
        const clamped = clamp(Number(rawRatio.toFixed(4)), CENTER_MAP_MIN_RATIO, CENTER_MAP_MAX_RATIO);
        return {
          preset: "balanced",
          centerMapRatio: clamped,
          lastExpandedMapRatio: clamped,
        };
      }, true),

    openAuxTab: (tab) =>
      commit((s) => {
        const existing = s.auxTabs.find((item) => item.id === tab.id);
        const auxTabs = existing
          ? s.auxTabs.map((item) => (item.id === tab.id ? { ...item, ...tab } : item))
          : [...s.auxTabs, tab];
        return {
          auxTabs,
          activeAuxTabId: tab.id,
          auxOpen: true,
          mainMaximized: false,
        };
      }, true),

    closeAuxTab: (tabId) =>
      commit((s) => {
        const target = s.auxTabs.find((item) => item.id === tabId);
        if (!target || !target.closable) return {};
        const auxTabs = s.auxTabs.filter((item) => item.id !== tabId);
        const activeAuxTabId =
          s.activeAuxTabId === tabId ? auxTabs[auxTabs.length - 1]?.id ?? "copilot" : s.activeAuxTabId;
        return { auxTabs, activeAuxTabId };
      }, true),

    setActiveAuxTab: (tabId) =>
      commit((s) => {
        if (!s.auxTabs.some((item) => item.id === tabId)) return {};
        return { activeAuxTabId: tabId, auxOpen: true, mainMaximized: false };
      }, true),

    setMainMaximized: (maximized) => commit(() => ({ mainMaximized: maximized }), true),

    toggleMainMaximized: () => commit((s) => ({ mainMaximized: !s.mainMaximized }), true),

    ensureSplitVisible: () =>
      commit((s) => {
        if (s.preset !== "map") return {};
        return {
          preset: "balanced",
          mainMaximized: false,
          centerMapRatio: clamp(s.lastExpandedMapRatio, CENTER_MAP_MIN_RATIO, CENTER_MAP_MAX_RATIO),
        };
      }, true),

    ensureMapVisible: () =>
      commit((s) => {
        if (s.preset !== "tool" && s.centerMapRatio > 0 && !s.mainMaximized) return {};
        return {
          preset: s.preset === "tool" || s.centerMapRatio <= 0 ? "balanced" : s.preset,
          mainMaximized: false,
          centerMapRatio:
            s.preset === "tool" || s.centerMapRatio <= 0
              ? clamp(s.lastExpandedMapRatio, CENTER_MAP_MIN_RATIO, CENTER_MAP_MAX_RATIO)
              : s.centerMapRatio,
        };
      }, true),

    resetSplit: (target) =>
      commit(() => {
        if (target === "sidebar") {
          return {
            sidebarCollapsed: false,
            sidebarWidth: SIDEBAR_DEFAULT_WIDTH,
            lastExpandedSidebarWidth: SIDEBAR_DEFAULT_WIDTH,
          };
        }
        if (target === "aux") {
          return {
            auxOpen: true,
            auxWidth: AUX_DEFAULT_WIDTH,
            lastExpandedAuxWidth: AUX_DEFAULT_WIDTH,
          };
        }
        return {
          preset: "balanced",
          centerMapRatio: CENTER_MAP_DEFAULT_RATIO,
          lastExpandedMapRatio: CENTER_MAP_DEFAULT_RATIO,
        };
      }, true),
  };
});
