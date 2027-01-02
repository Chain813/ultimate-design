import { useLayoutStore } from "../store/layoutStore";
import { isMapStudio } from "../store/studioRegistry";
import { useStudioStore, type PendingMapCamera } from "../store/useStudioStore";
import type { WorkstationSection } from "../features/harness/workspaceState";
import type { InspectorTabId, StudioId } from "../types/api";

export type UiActionKind =
  | "open_redline_drawer"
  | "import_layer"
  | "fetch_base_data"
  | "navigate"
  | "fly_to"
  | "open_plot_drawer"
  | "select_target_plot"
  | "open_settings"
  | "open_data_guide"
  | "load_demo_case"
  | "send_agent_prompt";

export interface UiAction {
  action_id?: string;
  kind: UiActionKind;
  label: string;
  description?: string;
  primary?: boolean;
  params?: Record<string, unknown>;
}

export interface InteractiveCardSpec {
  card_id?: string;
  card_type?: string;
  severity?: "info" | "warning" | "error" | "success";
  title: string;
  summary: string;
  missing_milestone?: string;
  actions: UiAction[];
}

const VALID_ACTION_KINDS = new Set<UiActionKind>([
  "open_redline_drawer",
  "import_layer",
  "fetch_base_data",
  "navigate",
  "fly_to",
  "open_plot_drawer",
  "select_target_plot",
  "open_settings",
  "open_data_guide",
  "load_demo_case",
  "send_agent_prompt",
]);

function parseBbox(raw: unknown): [number, number, number, number] | undefined {
  if (Array.isArray(raw) && raw.length === 4) {
    const nums = raw.map((v) => Number(v));
    if (nums.every((n) => Number.isFinite(n))) {
      return [nums[0], nums[1], nums[2], nums[3]];
    }
  }
  if (typeof raw === "string") {
    const parts = raw.split(",").map((s) => Number(s.trim()));
    if (parts.length === 4 && parts.every((n) => Number.isFinite(n))) {
      return [parts[0], parts[1], parts[2], parts[3]];
    }
  }
  return undefined;
}

function parseCenter(raw: unknown): [number, number] | undefined {
  if (Array.isArray(raw) && raw.length === 2) {
    const nums = raw.map((v) => Number(v));
    if (nums.every((n) => Number.isFinite(n))) {
      return [nums[0], nums[1]];
    }
  }
  if (typeof raw === "string") {
    const parts = raw.split(",").map((s) => Number(s.trim()));
    if (parts.length === 2 && parts.every((n) => Number.isFinite(n))) {
      return [parts[0], parts[1]];
    }
  }
  return undefined;
}

function parseFiniteNumber(raw: unknown): number | undefined {
  if (raw === null || raw === undefined || raw === "") return undefined;
  const n = Number(raw);
  return Number.isFinite(n) ? n : undefined;
}

function ensureMapVisible(): void {
  const layout = useLayoutStore.getState();
  layout.setMainMaximized(false);
  if (layout.preset === "tool") {
    layout.applyPreset("balanced");
  }
  if (layout.preset === "balanced" && layout.centerMapRatio < 0.5) {
    layout.setCenterMapRatio(0.6, true);
  }
}

function buildCameraRequest(params?: Record<string, unknown>, forceTopDown = false): Omit<PendingMapCamera, "nonce"> | null {
  const bbox = parseBbox(params?.bbox);
  const center = parseCenter(params?.center);
  const zoom = parseFiniteNumber(params?.zoom);
  const pitch = forceTopDown ? 0 : parseFiniteNumber(params?.pitch);
  const bearing = parseFiniteNumber(params?.bearing);
  if (!bbox && !center && zoom === undefined && pitch === undefined && bearing === undefined) {
    return null;
  }
  return {
    ...(bbox ? { bbox } : {}),
    ...(center ? { center } : {}),
    ...(zoom !== undefined ? { zoom } : {}),
    ...(pitch !== undefined ? { pitch } : {}),
    ...(bearing !== undefined ? { bearing } : {}),
  };
}

function readStrParam(params: Record<string, unknown>, ...keys: string[]): string | undefined {
  for (const key of keys) {
    const raw = params[key];
    if (typeof raw === "string" && raw.trim()) return raw.trim();
    if (typeof raw === "number" && Number.isFinite(raw)) return String(raw);
  }
  return undefined;
}

function focusElementByIdWithRetry(sectionId: string): void {
  if (typeof window === "undefined" || !sectionId) return;
  let attempts = 0;
  const focusTarget = () => {
    const el = document.getElementById(sectionId);
    if (el) {
      el.focus({ preventScroll: true });
      el.scrollIntoView({ block: "start" });
      return;
    }
    if (attempts < 10) {
      attempts += 1;
      window.requestAnimationFrame(focusTarget);
    }
  };
  window.requestAnimationFrame(focusTarget);
}

export function executeUiAction(action: UiAction): void {
  if (!action || !VALID_ACTION_KINDS.has(action.kind)) return;
  const params = action.params ?? {};
  const studio = useStudioStore.getState();
  const layout = useLayoutStore.getState();

  switch (action.kind) {
    case "open_redline_drawer": {
      studio.setHarnessSuspendedForDraw(true);
      studio.navigateToStudio("site", "intake");
      ensureMapVisible();
      const cam = buildCameraRequest(params, true);
      if (cam) {
        studio.requestMapCamera(cam);
      }
      studio.setMapDrawMode("boundary");
      return;
    }

    case "import_layer": {
      const layer = readStrParam(params, "layer", "layer_type") || "boundary";
      studio.navigateToStudio("site", "intake");
      studio.setInspectorOpen(true);
      layout.setActiveAuxTab("inspector");
      studio.requestOpenIntakeTab("upload");
      studio.requestOpenLayerUpload(layer);
      return;
    }

    case "fetch_base_data": {
      if (params.via_agent === true || params.via_agent === "true" || params.via_agent === "1") {
        studio.setCopilotOpen(true);
        layout.setActiveAuxTab("copilot");
        const prompt =
          readStrParam(params, "prompt") ||
          "请根据当前项目研究红线自动获取并加载周边 OSM 路网、3D 建筑与水系底图。";
        if (typeof window !== "undefined") {
          window.dispatchEvent(new CustomEvent("ud:send-agent-prompt", { detail: { prompt, ...params } }));
        }
        return;
      }
      studio.navigateToStudio("site", "intake");
      studio.setInspectorOpen(true);
      layout.setActiveAuxTab("inspector");
      studio.requestOpenIntakeTab("base-data");
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("ud:focus-base-data", { detail: params }));
      }
      return;
    }

    case "navigate": {
      const harnessSectionRaw = readStrParam(params, "harnessSection", "harness_section");
      const harnessSection = harnessSectionRaw ? (harnessSectionRaw as WorkstationSection) : undefined;
      const harnessSubTab = readStrParam(params, "harnessSubTab", "harness_sub_tab");

      if (harnessSection) {
        studio.requestOpenHarness(harnessSection, harnessSubTab);
        return;
      }

      const targetStudioRaw = readStrParam(params, "studio");
      const targetStudio = targetStudioRaw ? (targetStudioRaw as StudioId) : undefined;
      const targetTabRaw = readStrParam(params, "tab");
      const targetTab = targetTabRaw ? (targetTabRaw as InspectorTabId) : undefined;
      const stageCode = readStrParam(params, "stageCode", "stage_code");

      if (targetStudio) {
        studio.navigateToStudio(targetStudio, targetTab, stageCode);
      } else if (stageCode) {
        studio.navigateToStage(stageCode);
      }
      return;
    }

    case "fly_to": {
      if (!isMapStudio(studio.activeStudio)) {
        studio.navigateToStudio("site", "intake");
      }
      ensureMapVisible();
      const cam = buildCameraRequest(params, false);
      if (cam) {
        studio.requestMapCamera(cam);
      }
      return;
    }

    case "open_plot_drawer": {
      studio.navigateToStudio("diagnosis", "targeting");
      ensureMapVisible();
      const cam = buildCameraRequest(params, true);
      if (cam) {
        studio.requestMapCamera(cam);
      }
      studio.setMapDrawMode("plot");
      return;
    }

    case "select_target_plot": {
      studio.navigateToStudio("diagnosis", "targeting");
      studio.setInspectorOpen(true);
      layout.setActiveAuxTab("inspector");
      const plotId = readStrParam(params, "plotId", "plot_id");
      if (plotId) {
        studio.setSelectedPlotId(plotId);
      }
      return;
    }

    case "open_settings": {
      studio.setSettingsOpen(true);
      const section = readStrParam(params, "section", "section_id");
      if (section) {
        focusElementByIdWithRetry(section);
      }
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("ud:open-settings-section", { detail: params }));
      }
      return;
    }

    case "open_data_guide": {
      const category = readStrParam(params, "category", "topic");
      if (typeof window !== "undefined") {
        window.dispatchEvent(
          new CustomEvent("ud:open-data-guide", {
            detail: { ...params, ...(category ? { category } : {}) },
          }),
        );
      }
      return;
    }

    case "load_demo_case": {
      const demoId = readStrParam(params, "projectId", "project_id") || "changchun_default";
      const targetStudio = (readStrParam(params, "studio") as StudioId | undefined) || "diagnosis";
      const targetTab = (readStrParam(params, "tab") as InspectorTabId | undefined) || "syntax";
      void studio.switchProject(demoId).then(() => {
        useStudioStore.getState().navigateToStudio(targetStudio, targetTab);
      });
      return;
    }

    case "send_agent_prompt": {
      const prompt = readStrParam(params, "prompt") || "";
      studio.setCopilotOpen(true);
      layout.setActiveAuxTab("copilot");
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("ud:send-agent-prompt", { detail: { prompt, ...params } }));
      }
      return;
    }
  }
}

export function parseActionHref(href: string): UiAction | null {
  if (typeof href !== "string") return null;
  const trimmed = href.trim();
  if (!trimmed.toLowerCase().startsWith("ud-action://")) return null;

  const rest = trimmed.slice("ud-action://".length);
  const queryIdx = rest.indexOf("?");
  const rawKind = (queryIdx >= 0 ? rest.slice(0, queryIdx) : rest).replace(/^\/+|\/+$/g, "");
  if (!VALID_ACTION_KINDS.has(rawKind as UiActionKind)) return null;
  const kind = rawKind as UiActionKind;

  const params: Record<string, unknown> = {};
  let label = "";
  let description: string | undefined;
  let primary: boolean | undefined;
  let action_id: string | undefined;

  if (queryIdx >= 0) {
    const search = new URLSearchParams(rest.slice(queryIdx + 1));
    search.forEach((value, key) => {
      if (key === "label") {
        label = value;
      } else if (key === "description") {
        description = value;
      } else if (key === "primary") {
        primary = value === "1" || value === "true";
      } else if (key === "action_id") {
        action_id = value;
      } else if (key === "bbox") {
        params.bbox = parseBbox(value) ?? value;
      } else if (key === "center") {
        params.center = parseCenter(value) ?? value;
      } else if (key === "zoom" || key === "pitch" || key === "bearing") {
        const n = parseFiniteNumber(value);
        params[key] = n !== undefined ? n : value;
      } else if (key === "via_agent") {
        params.via_agent = value === "1" || value === "true";
      } else {
        params[key] = value;
      }
    });
  }

  return {
    ...(action_id ? { action_id } : {}),
    kind,
    label: label || defaultLabelForKind(kind),
    ...(description ? { description } : {}),
    ...(primary !== undefined ? { primary } : {}),
    ...(Object.keys(params).length > 0 ? { params } : {}),
  };
}

function defaultLabelForKind(kind: UiActionKind): string {
  switch (kind) {
    case "open_redline_drawer":
      return "在地图上绘制红线";
    case "import_layer":
      return "导入红线/图层文件";
    case "fetch_base_data":
      return "一键拉取底图数据";
    case "navigate":
      return "前往对应模块";
    case "fly_to":
      return "定位到基地";
    case "open_plot_drawer":
      return "绘制规划地块";
    case "select_target_plot":
      return "选择目标地块";
    case "open_settings":
      return "打开系统设置";
    case "open_data_guide":
      return "查看规划数据获取指南";
    case "load_demo_case":
      return "加载长春示范案例";
    case "send_agent_prompt":
      return "发送给 AI 助手";
  }
}
