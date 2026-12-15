import React,{ useCallback,useEffect,useLayoutEffect,useMemo,useRef,useState } from "react";
import { apiGet,apiPost,appendCacheBust,buildApiUrl,streamSSE } from "../../services/apiClient";
import { applySseTextEvent,useActiveStreams,useTargetPlot } from "../studioFeature";
import { useStudioStore } from "../../store/useStudioStore";
import { trapFocusOnKeyDown } from "../../utils/metrics";
import { useProjectLayers } from "../../components/projectLayers/useProjectLayers";
import { projectMask, validRevision, verifiedScene, type WhiteMask, type WhiteReceipt, type WhiteRole, type WhiteScene } from "./whiteLayerScene";

interface BeforeAfterMetric {
  label: string;
  before: string;
  after: string;
  delta: string;
  positive?: boolean;
}

type GalleryOrigin = {project_id: string; plot_id: string; base_plot_id: string; before_id: string | null};
const validOrigin = (v: any, project: string): GalleryOrigin | null => {
  if (!v || v.project_id !== project || typeof v.plot_id !== "string" || !v.plot_id.trim() ||
      v.plot_id !== v.base_plot_id || !(v.before_id === null ||
        (typeof v.before_id === "string" && /^uploads\/ref_[0-9]+_[\p{L}\p{N}_-]+\.png$/u.test(v.before_id)))) return null;
  return {project_id:project, plot_id:v.plot_id, base_plot_id:v.base_plot_id, before_id:v.before_id};
};

interface RenderGalleryItem {
  origin?: GalleryOrigin | null;
  id: string;
  title: string;
  prompt: string;
  imageUrl?: string;
  rawImageUrl?: string;
  outputPath?: string;
  createdAt: string;
  controlMode: string;
  engineLabel?: string;
  aspectRatio?: string;
  imageSize?: string;
}

export type WhiteModelControlMode = "white_model" | "plan_white" | "canny";
export type WhiteModelViewPreset =
  | "birdseye_sw"
  | "birdseye_se"
  | "birdseye_nw"
  | "overview_south"
  | `custom_az${number}_p${number}`;
export type BaseScopeMode = "plot" | "all" | "bbox";

interface WhiteSelection {
  layers?: { key: string; visible: WhiteMask };
  controlMode: WhiteModelControlMode;
  viewPreset: WhiteModelViewPreset;
  baseScopeMode: BaseScopeMode;
  selectedBasePlotId: string;
  selectedBasePlotName: string;
  customBbox: [number, number, number, number] | null;
}

function whiteParcel(id: string | number | null | undefined, name?: string | null) {
  return {
    selectedBasePlotId: String(id ?? "").trim(),
    selectedBasePlotName: name?.trim() ? name : "",
  };
}

const pendingPreview = {
  receipt: null as WhiteReceipt | null,
  depthPreviewUrl: "", depthPreviewPath: "",
  depthPreviewBldgCount: null as number | null,
  depthPreviewVisibleCount: null as number | null,
  depthPreviewIntersectingCount: null as number | null,
  depthPreviewCentroidInsideCount: null as number | null,
  depthPreviewSelectionOutlineNorm: [] as Array<Array<[number, number]>>,
  depthPreviewWidth: null as number | null,
  depthPreviewHeight: null as number | null,
  depthPreviewError: null as string | null,
  depthPreviewLoading: true,
};

interface WhiteModel {
  selection: WhiteSelection;
  preview: typeof pendingPreview;
  size?: string;
}

interface WhiteEditor {
  owner: string;
  applied: WhiteModel;
  draft: WhiteModel | null;
}

function whiteModelProps(model: WhiteModel, size: string) {
  const {controlMode, baseScopeMode, selectedBasePlotName} = model.selection;
  return {
    ...model.selection,
    ...(model.size === size ? model.preview : pendingPreview),
    activeBaseScopeLabel: baseScopeMode === "bbox" ? "自定义框选范围"
      : baseScopeMode === "all" ? "全部研究范围" : selectedBasePlotName || "当前地块",
    activeControlModeLabel: controlMode === "plan_white" ? "平面白模"
      : controlMode === "canny" ? "边界线稿" : "三维白模",
  };
}

export interface PlanPlotOption {
  plotId: string;
  name: string;
  bbox: [number, number, number, number];
  bboxNorm: [number, number, number, number];
  polygonNorm: Array<[number, number]>;
  bldgCount: number;
  intersectingCount: number;
  centroidInsideCount: number;
}

export interface PlanContextData {
  dataRevision: number;
  projectId: string;
  planImageUrl: string;
  planBbox: [number, number, number, number];
  boundaryBbox: [number, number, number, number];
  boundaryNorm: Array<[number, number]>;
  totalBuildings: number;
  plots: PlanPlotOption[];
}

interface UploadedRefItem {
  path: string;
  url: string;
  name: string;
}

export const GEMINI_MODEL_CHOICES: Array<{
  id: string;
  title: string;
  sub: string;
}> = [
  {
    id: "gemini-nano-banana-3",
    title: "Nano Banana 3",
    sub: "默认推荐 · 全能旗舰，支持 1K/2K",
  },
  {
    id: "gemini-3.1-flash-lite-image",
    title: "Nano Banana 2 Lite",
    sub: "极速草图 · 低延迟 1K 出图",
  },
];

export const ASPECT_RATIO_CHOICES: Array<{
  key: "16:9" | "4:3" | "1:1" | "3:4" | "9:16";
  title: string;
  sub: string;
}> = [
  { key: "16:9", title: "16:9", sub: "横版" },
  { key: "4:3", title: "4:3", sub: "标准" },
  { key: "1:1", title: "1:1", sub: "方形" },
  { key: "3:4", title: "3:4", sub: "竖版" },
  { key: "9:16", title: "9:16", sub: "长图" },
];

const STAGE10_SECTION_MAP: Record<
  "重点节点空间设计" | "全龄人群活动画像" | "寒地微气候/特色专项研究",
  string
> = {
  重点节点空间设计: "plot_design",
  全龄人群活动画像: "plot_personas",
  "寒地微气候/特色专项研究": "specialized_study",
};

function buildBeforeAfterDeltasFromPayload(res: any): BeforeAfterMetric[] | null {
  if (!res || typeof res !== "object") return null;
  if (Array.isArray(res.deltas) && res.deltas.length > 0) {
    return res.deltas;
  }
  if (res.deltas && typeof res.deltas === "object") {
    const bm = res.before_metrics || {};
    const am = res.after_metrics || {};
    const rows: BeforeAfterMetric[] = [];
    for (const [key, label, unit, digits] of [
      ["gvi_pct", "绿视率 GVI", "%", 1], ["pedestrian_width_m", "慢行空间有效宽度", " m", 1],
      ["far", "容积率 FAR", "", 2], ["vitality_score", "街区综合活力指数", "", 1],
    ] as const) {
      const b = bm[key], a = am[key];
      if (!Number.isFinite(b) || !Number.isFinite(a)) continue;
      rows.push({ label, before: b.toFixed(digits) + unit, after: a.toFixed(digits) + unit,
        delta: (a >= b ? "+" : "") + (a - b).toFixed(digits) + (key === "gvi_pct" ? " 个百分点" : unit), positive: a >= b });
    }
    return rows;
  }
  return null;
}

const comparisonSuccess = "已同步至改造前后卷帘对比。";

// Only the explicit lock can own a saved pair. useTargetPlot may return a candidate.
function comparisonTarget(project: string, plot?: {plot_id?: string | number | null; name?: string} | null) {
  const plot_id = String(plot?.plot_id ?? "").trim();
  const plot_name = plot?.name?.trim();
  return project && plot_id && plot_name ? {project_id:project, plot_id, plot_name} : null;
}

function comparisonMedia(raw: string, projectId: string) {
  // buildApiUrl adds a short-lived token to local preview URLs. Never persist it.
  const base = buildApiUrl("/");
  const path = (raw.startsWith(base) ? "/" + raw.slice(base.length) : raw).split(/[?#]/, 1)[0];
  const prefix = "/output/aigc/" + (projectId === "changchun_default" ? "" : projectId + "/");
  if (!path.startsWith(prefix)) throw new Error("图片不属于当前工程。");
  const id = decodeURIComponent(path.slice(prefix.length));
  if (!/^(?:uploads\/ref_[0-9]+_)?[\p{L}\p{N}_-]+\.(?:png|jpe?g|webp)$/iu.test(id))
    throw new Error("请使用当前工程的有效图片。");
  return prefix + id;
}

function readComparison(res: any, owner: NonNullable<ReturnType<typeof comparisonTarget>>) {
  if (res?.status !== "ok" || res.origin !== "project" || res.project_id !== owner.project_id ||
      String(res.plot_id ?? "") !== owner.plot_id || res.plot_name !== owner.plot_name) return null;
  const url = (raw?: string) => raw ? buildApiUrl(comparisonMedia(raw, owner.project_id), true) : "";
  return {
    owner: JSON.stringify(owner),
    beforeImageUrl: url(res.before_image_url),
    afterImageUrl: url(res.after_image_url),
    beforeAfterDeltas: res.before_image_url && res.after_image_url ? buildBeforeAfterDeltasFromPayload(res) ?? [] : [],
  };
}

export interface InsufficientBalanceAlert {
  message: string;
  requiredYuan?: string;
  balanceYuan?: string;
  recharged: boolean;
  openedAtPaidSeq: number;
}

function parsePreholdFromText(text?: string | null): string | undefined {
  if (!text) return undefined;
  const m = /(?:预冻结|预扣|本次需|需要|需)\s*[¥￥]\s*([0-9]+(?:\.[0-9]+)?)/.exec(text);
  return m ? m[1] : undefined;
}

function parseBalanceFromText(text?: string | null): string | undefined {
  if (!text) return undefined;
  const m = /(?:当前余额|当前|余额)\s*[¥￥]\s*([0-9]+(?:\.[0-9]+)?)/.exec(text);
  return m ? m[1] : undefined;
}

function stillChargeLabel(value: unknown) {
  const raw = typeof value === "string" || typeof value === "number" ? String(value).trim() : "";
  if (/^(?:0|[1-9]\d{0,10})(?:\.\d{1,4})?$/.test(raw)) return "实扣 ¥" + raw;
  return null;
}

export function useVisualStudio(whiteEnabled = true) {
  const {
    activeProjectId, mvtRevision, showOsmContext, lockedTargetPlot,
    fusedPlots,
    settingsOpen,
    navigateToStage,
    refreshJobs,
    setSettingsOpen,
    openUrbanDrawRecharge,
    refreshUrbanDrawState,
    urbanDrawLastPaidAt,
  } = useStudioStore();
  const targetPlot = useTargetPlot();
  const { trackStream, releaseStream } = useActiveStreams();

  const [stage10Redlines, setStage10Redlines] = useState<{
    height_limit_m?: number; far_limit?: number; green_ratio_min_pct?: number;
    setback_main_street_m?: number; heritage_purple_line?: string;
  }>({});
  const [activeStage10NodeTopic, setActiveStage10NodeTopic] = useState<
    "重点节点空间设计" | "全龄人群活动画像" | "寒地微气候/特色专项研究"
  >("重点节点空间设计");
  const [stage10Streaming, setStage10Streaming] = useState(false);
  const [stage10Outputs, setStage10Outputs] = useState<Record<string, string>>({});

  // Before / After Swipe Comparator state
  const [swipePercent, setSwipePercent] = useState(52);
  const comparison = useMemo(() => {
    const lock = comparisonTarget(activeProjectId, lockedTargetPlot);
    if (!lock || JSON.stringify(lock) !== JSON.stringify(comparisonTarget(activeProjectId, targetPlot)) ||
        fusedPlots.some(p => p.name === lock.plot_name && String(p.plot_id) !== lock.plot_id)) return null;
    return lock;
  }, [activeProjectId, lockedTargetPlot?.plot_id, lockedTargetPlot?.name, targetPlot.plot_id, targetPlot.name, fusedPlots]);
  const comparisonKey = JSON.stringify(comparison);
  const comparisonSeq = useRef(0);
  const [comparisonPair, setComparisonPair] = useState<ReturnType<typeof readComparison>>(null);
  const pair = comparisonPair?.owner === comparisonKey ? comparisonPair : null;
  const beforeImageUrl = pair?.beforeImageUrl ?? "";
  const afterImageUrl = pair?.afterImageUrl ?? "";
  const beforeAfterDeltas = pair?.beforeAfterDeltas ?? [];
  const isCurrentComparison = () => {
    const state = useStudioStore.getState();
    return comparison && comparisonKey === JSON.stringify(comparisonTarget(state.activeProjectId, state.lockedTargetPlot));
  };
  const swipeContainerRef = useRef<HTMLDivElement | null>(null);
  const isDraggingSwipeRef = useRef(false);
  const [isDraggingSwipe, setIsDraggingSwipe] = useState(false);

  // ============================================================================
  // SUB-VIEW 4: Stage 15 (AI 效果图工坊 — 极简全自定义 + 多参考图 + 迭代微调)
  // ============================================================================
  const [generationMode, setGenerationMode] = useState<"gis_guided" | "photo_guided" | "text_only">(
    "gis_guided"
  );
  const [strictReference, setStrictReference] = useState<boolean>(true);
  const [selectedGeminiModel, setSelectedGeminiModel] = useState<string>("gemini-nano-banana-3");
  const [aspectRatio, setAspectRatio] = useState<"16:9" | "4:3" | "1:1" | "3:4" | "9:16">("16:9");
  const [imageSize, setImageSize] = useState<"1K" | "2K">("1K");
  const [uploadedRefs, setUploadedRefs] = useState<UploadedRefItem[]>([]);
  const [uploadingRef, setUploadingRef] = useState<boolean>(false);
  const inFlightUploadSlotsRef = useRef<number>(0);
  const [isDragOverRef, setIsDragOverRef] = useState<boolean>(false);
  const dragDepthRef = useRef<number>(0);
  const photoInputRef = useRef<HTMLInputElement | null>(null);
  const promptTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const lightboxDialogRef = useRef<HTMLDivElement | null>(null);
  const lightboxOpenerRef = useRef<HTMLElement | null>(null);
  const prevLightboxOpenRef = useRef<boolean>(false);

  const [refineSource, setRefineSource] = useState<{
    title: string;
    imageUrl: string;
    outputPath: string;
  } | null>(null);
  const [lightboxItem, setLightboxItem] = useState<RenderGalleryItem | null>(null);
  const [copiedLightboxPrompt, setCopiedLightboxPrompt] = useState<boolean>(false);
  const [renderElapsedSec, setRenderElapsedSec] = useState<number>(0);
  const [providerStatus, setProviderStatus] = useState<{
    effectiveProvider: string;
    effectiveLabel: string;
    geminiConfigured: boolean;
    geminiModel: string;
    geminiModelLabel: string;
  }>({
    effectiveProvider: "unconfigured",
    effectiveLabel: "未连接生图服务（请登录 UrbanDraw 或配置密钥）",
    geminiConfigured: false,
    geminiModel: "gemini-nano-banana-3",
    geminiModelLabel: "Nano Banana 3",
  });
  const [renderProgressMsg, setRenderProgressMsg] = useState<string>("");

  // The picker edits an immutable draft. A different project/locked plot never
  // inherits even a single render of the old selection, including its camera.
  const initialEditor = useMemo<WhiteEditor>(() => ({
    owner: JSON.stringify([activeProjectId, targetPlot.plot_id, targetPlot.name]),
    applied: {
      selection: {
        controlMode: "white_model", viewPreset: "birdseye_sw", baseScopeMode: "plot",
        ...whiteParcel(targetPlot.plot_id, targetPlot.name), customBbox: null,
      },
      preview: pendingPreview,
    },
    draft: null,
  }), [activeProjectId, targetPlot.plot_id, targetPlot.name]);
  // A→B→A is still a different editing session; never attach a delayed upload or job to it.
  const handoffEpoch = useMemo(() => ({}), [initialEditor, comparisonKey]);
  const activeHandoff = useRef<object | null>(handoffEpoch);
  useLayoutEffect(() => {
    activeHandoff.current = handoffEpoch;
    return () => { activeHandoff.current = null; };
  }, [handoffEpoch]);
  const stillHere = useCallback(() => {
    const live = useStudioStore.getState();
    return activeHandoff.current === handoffEpoch && live.activeProjectId === activeProjectId &&
      JSON.stringify(comparisonTarget(live.activeProjectId, live.lockedTargetPlot)) ===
      JSON.stringify(comparisonTarget(activeProjectId, lockedTargetPlot));
  }, [handoffEpoch, activeProjectId, lockedTargetPlot]);
  const [editor, setEditor] = useState(initialEditor);
  const current = editor.owner === initialEditor.owner ? editor : initialEditor;
  const {applied, draft} = current;
  const planPickerOpen = !!draft;
  const model = draft ?? applied;
  const {selection} = model;
  const latestEditor = useRef(current);
  useLayoutEffect(() => { latestEditor.current = current; }, [current]);
  const [availableBasePlots, setAvailableBasePlots] = useState<
    Array<{
      plotId: string;
      name: string;
      bbox: [number, number, number, number];
      bldgCount: number;
      intersectingCount?: number;
      centroidInsideCount?: number;
    }>
  >([]);
  const [planContext, setPlanContext] = useState<PlanContextData | null>(null);
  const [planContextLoading, setPlanContextLoading] = useState(false);
  const [showRedlineOverlay, setShowRedlineOverlay] = useState<boolean>(true);
  const depthReqSeqRef = useRef<number>(0);
  const planCtxSeqRef = useRef<number>(0);
  const depthAbortRef = useRef<AbortController | null>(null);
  const planCtxAbortRef = useRef<AbortController | null>(null);
  const renderLock = useRef(false);
  const baseDims = useMemo(() => {
    const [w, h] = aspectRatio.split(":").map(Number);
    const edge = imageSize === "2K" && providerStatus.effectiveProvider !== "sd_webui" ? 2048 : 1024;
    const unit = edge / Math.max(w, h);
    return { width: Math.round(w * unit), height: Math.round(h * unit) };
  }, [aspectRatio, imageSize, providerStatus.effectiveProvider]);
  // A separate read-only instance inherits saved settings, never the map editor's unsaved draft.
  const config = useProjectLayers(activeProjectId, mvtRevision, whiteEnabled);
  const revision = config.revision;
  const [service, setService] = useState<{id: string; supported: boolean} | null>(null);
  const [reloadId, setReloadId] = useState(0);
  const supported = service?.id === activeProjectId ? service.supported : null;
  const ready = whiteEnabled && supported && config.phase === "ready" && config.projectId === activeProjectId;
  const layerKey = JSON.stringify([activeProjectId, mvtRevision, revision, showOsmContext]);
  const inherited = useMemo(() => projectMask(config.layers), [config.layers]);
  const visible = selection.layers?.key === layerKey ? selection.layers.visible : inherited;
  const scene = useMemo<WhiteScene | null>(() => ready && revision != null ? {
    revision, include_osm_context: showOsmContext,
    overrides: selection.controlMode === "canny" ? {...visible, water: false} : visible,
  } : null, [ready, revision, showOsmContext, visible, selection.controlMode]);
  const latestScene = useRef(scene);
  useLayoutEffect(() => { latestScene.current = scene; }, [scene]);
  const size = baseDims.width + "x" + baseDims.height + ":" + layerKey + ":" + reloadId;
  const picker = whiteModelProps(model, size);
  if (config.phase === "error" || supported === false) {
    picker.depthPreviewLoading = false;
    picker.depthPreviewUrl = "";
    picker.receipt = null;
    picker.depthPreviewError = supported === false ? "本地服务暂不支持图层预览，请更新或重载服务。" : config.error ?? "工程图层读取失败，请重载。";
  }
  const appliedProps = draft ? whiteModelProps(applied, size) : picker;
  const {controlMode, viewPreset, baseScopeMode, selectedBasePlotId, selectedBasePlotName,
    customBbox, activeControlModeLabel, activeBaseScopeLabel} = appliedProps;

  const [aigcPrompt, setAigcPrompt] = useState<string>("");
  const [stylePresets, setStylePresets] = useState<Array<{ id: string; name: string }>>([]);
  const [stylePreset, setStylePreset] = useState("");
  const [polishingPrompt, setPolishingPrompt] = useState(false);
  const promptRevision = useRef(0);
  const [aigcNegativePrompt, setAigcNegativePrompt] = useState<string>("");

  const [denoisingStrength, setDenoisingStrength] = useState(0.58);
  const [controlNetWeight, setControlNetWeight] = useState(1.15);
  const [sampleSteps, setSampleSteps] = useState(28);
  const [renderSeed, setRenderSeed] = useState(20260701);
  const [renderingAigc, setRenderingAigc] = useState(false);
  const [aigcFeedback, setAigcFeedback] = useState<string | null>(null);
  const [aigcFeedbackTone, setAigcFeedbackTone] = useState<"info" | "success" | "error">("info");
  const [insufficientBalanceAlert, setInsufficientBalanceAlert] =
    useState<InsufficientBalanceAlert | null>(null);
  const [renderGallery, setRenderGallery] = useState<RenderGalleryItem[]>([]);

  // When a recharge completes while a 402 alert is shown, flip banner to manual retry (NEVER auto-resubmit)
  useEffect(() => {
    setInsufficientBalanceAlert((prev) => {
      if (!prev || prev.recharged) return prev;
      if (urbanDrawLastPaidAt > prev.openedAtPaidSeq) {
        return { ...prev, recharged: true };
      }
      return prev;
    });
  }, [urbanDrawLastPaidAt]);

  const maxExtraRefs = useMemo(() => {
    if (generationMode === "text_only") return 0;
    if (refineSource) return 3;
    return generationMode === "gis_guided" ? 3 : 4;
  }, [generationMode, refineSource]);

  const visibleUploadedRefs = useMemo(() => {
    if (maxExtraRefs <= 0) return [];
    return uploadedRefs.slice(0, maxExtraRefs);
  }, [uploadedRefs, maxExtraRefs]);

  useLayoutEffect(() => {
    setComparisonPair(null);
    if (aigcFeedback === comparisonSuccess) {
      setAigcFeedback(null);
      setAigcFeedbackTone("info");
    }
    return () => { comparisonSeq.current++; };
  }, [activeProjectId, comparisonKey]);

  useEffect(() => {
    let current = true;
    const seq = ++comparisonSeq.current;
    setStage10Redlines({});
    setComparisonPair(null);
    setStage10Outputs({});
    const plot = comparison ?? (String(targetPlot.plot_id ?? "").trim() ? {plot_name:targetPlot.name} : {});
    apiGet<any>("/api/v1/aigc/stage10/profile", plot)
      .then((res) => {
        if (!current || !res) return;
        setStage10Redlines(res.statutory_redlines || {});
        setStage10Outputs({
          重点节点空间设计: res.plot_design || "",
          全龄人群活动画像: res.plot_personas || "",
          "寒地微气候/特色专项研究": res.specialized_study || "",
        });
        if (comparison && seq === comparisonSeq.current && isCurrentComparison() &&
            res.project_id === comparison.project_id && String(res.target_plot?.plot_id ?? "") === comparison.plot_id) {
          setComparisonPair(readComparison(res.before_after, comparison));
        }
      })
      .catch(() => {});

    // Stage 15 config & active provider status
    apiGet<any>("/api/v1/aigc/stage15/config")
      .then((res) => {
        if (!current || !res) return;
        setService({id:activeProjectId, supported:res.scene_spec_version === 1});
        if (Array.isArray(res.styles)) {
          setStylePresets(
            res.styles.filter(
              (style: { id?: string; name?: string } | null) => style?.id && style.name
            )
          );
        }
        if (res.image_provider_status) {
          const ps = res.image_provider_status;
          const activeModel = ps.gemini_model || "gemini-nano-banana-3";
          setProviderStatus({
            effectiveProvider: ps.effective_provider || "unconfigured",
            effectiveLabel: ps.effective_label || "未连接生图服务",
            geminiConfigured: Boolean(ps.gemini_configured),
            geminiModel: activeModel,
            geminiModelLabel: ps.gemini_model_label || "Nano Banana 3",
          });
          setSelectedGeminiModel(activeModel);
        }
        if (res.project_id === activeProjectId && Array.isArray(res.gallery)) {
          setRenderGallery(
            res.gallery.filter((g: any) => {
              const url = g?.image_url || g?.url;
              const prefix = "/output/aigc/" + (activeProjectId === "changchun_default" ? "" : activeProjectId + "/");
              return typeof url === "string" && url.startsWith(prefix) &&
                /^[^/\\?#]+\.png$/i.test(url.slice(prefix.length));
            }).map((g: any, idx: number) => {
              const rawUrl = g.image_url || g.url || "";
              return {
                id: g.id || `gal-${idx}`,
                origin: validOrigin(g.comparison_origin, activeProjectId),
                title: g.title || `方案图 #${idx + 1}`,
                prompt: g.prompt || "",
                rawImageUrl: rawUrl,
                imageUrl: rawUrl ? buildApiUrl(rawUrl, true) : undefined,
                outputPath: g.output_path || g.file_path || "",
                createdAt: g.created_at || "刚生成",
                controlMode: g.control_mode || "地块三维白模",
                engineLabel: g.engine_label || "云端生图",
                aspectRatio: g.aspect_ratio || "",
                imageSize: g.image_size || "",
              };
            })
          );
        }
      })
      .catch(() => {
        if (current) setService({id:activeProjectId, supported:false});
      });
    return () => { current = false; };
  }, [activeProjectId, targetPlot.plot_id, targetPlot.name, targetPlot.far, comparisonKey, settingsOpen, reloadId]);

  const handleStreamStage10Node = (
    topicKey: "重点节点空间设计" | "全龄人群活动画像" | "寒地微气候/特色专项研究"
  ) => {
    if (stage10Streaming) return;
    setActiveStage10NodeTopic(topicKey);
    setStage10Streaming(true);
    let acc = "";
    const ctrl = trackStream(
      streamSSE(
        "/api/v1/aigc/stage10/generate/stream",
        {
          section: STAGE10_SECTION_MAP[topicKey] || "plot_design",
          plot_name: targetPlot.plot_id ? targetPlot.name : undefined,
        },
        (ev, eventType) => {
          const { next, changed } = applySseTextEvent(acc, ev, eventType);
          if (changed) {
            acc = next;
            setStage10Outputs((prev) => ({
              ...prev,
              [topicKey]: acc,
            }));
          }
        },
        () => {
          releaseStream(ctrl);
          setStage10Streaming(false);
        },
        (err) => {
          releaseStream(ctrl);
          setStage10Streaming(false);
          if (!acc) {
            setStage10Outputs((prev) => ({
              ...prev,
              [topicKey]: `### 深化生成失败\n\n> ${
                err?.message || "未连接 AI 大模型服务，请在左下角「设置」（Ctrl+,）中一键登录 UrbanDraw 或配置模型密钥。"
              }`,
            }));
          }
        }
      )
    );
  };

  // Swipe pointer drag handling (60fps sub-pixel smooth clamping)
  const updateSwipeFromClientX = useCallback((clientX: number) => {
    if (!swipeContainerRef.current) return;
    const rect = swipeContainerRef.current.getBoundingClientRect();
    if (rect.width <= 0) return;
    const rel = ((clientX - rect.left) / rect.width) * 100;
    const clamped = Math.max(2, Math.min(98, rel));
    setSwipePercent(Number(clamped.toFixed(2)));
  }, []);

  // Stage 15 live 0.1s rendering timer choreography
  useEffect(() => {
    if (!renderingAigc) {
      setRenderElapsedSec(0);
      return;
    }
    const startedAt = performance.now();
    setRenderElapsedSec(0);
    const timerId = window.setInterval(() => {
      setRenderElapsedSec((performance.now() - startedAt) / 1000);
    }, 100);
    return () => window.clearInterval(timerId);
  }, [renderingAigc]);

  const liveRenderStepMessage = useMemo(() => {
    if (
      renderProgressMsg &&
      renderProgressMsg !== "正在提交生图任务..." &&
      renderProgressMsg !== "正在基于当前图微调..."
    ) {
      return renderProgressMsg;
    }
    if (renderElapsedSec < 1.4) {
      return refineSource
        ? "正在读取上一轮成图与修改要求…"
        : "正在整理底图与画面描述…";
    }
    if (renderElapsedSec < 4.5) {
      return "正在生成建筑体块、立面材质与光影…";
    }
    return "正在细化街道细节并回传成图…";
  }, [renderProgressMsg, renderElapsedSec, refineSource]);

  // Clamp Stage 15 resolution to 1K when Nano Banana 2 Lite is selected
  useEffect(() => {
    if (selectedGeminiModel === "gemini-3.1-flash-lite-image" && imageSize !== "1K") {
      setImageSize("1K");
    }
  }, [selectedGeminiModel, imageSize]);

  const estimatedUnitCostLabel = useMemo(() => {
    if (providerStatus.effectiveProvider === "sd_webui") {
      return "SD WebUI · 费用以所连服务为准";
    }
    if (providerStatus.effectiveProvider !== "gemini" || !providerStatus.geminiConfigured) {
      return "尚未连接云端生图服务";
    }
    return "暂无可靠总价 · 以实际账单为准";
  }, [providerStatus.effectiveProvider, providerStatus.geminiConfigured]);

  const navigableGallery = useMemo(
    () => renderGallery.filter((item) => Boolean(item.imageUrl)),
    [renderGallery]
  );

  const currentLightboxIndex = useMemo(() => {
    if (!lightboxItem) return -1;
    return navigableGallery.findIndex((item) => item.id === lightboxItem.id);
  }, [lightboxItem, navigableGallery]);

  useEffect(() => {
    const isOpen = Boolean(lightboxItem?.imageUrl);
    if (isOpen && !prevLightboxOpenRef.current) {
      lightboxOpenerRef.current = document.activeElement as HTMLElement | null;
      prevLightboxOpenRef.current = true;
      const raf = window.requestAnimationFrame(() => {
        lightboxDialogRef.current?.focus();
      });
      return () => window.cancelAnimationFrame(raf);
    }
    if (!isOpen && prevLightboxOpenRef.current) {
      prevLightboxOpenRef.current = false;
      const opener = lightboxOpenerRef.current;
      if (opener && typeof opener.focus === "function" && document.contains(opener)) {
        opener.focus();
      }
      lightboxOpenerRef.current = null;
    }
  }, [lightboxItem]);

  useEffect(() => {
    if (!lightboxItem) return;
    setCopiedLightboxPrompt(false);
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Tab") {
        trapFocusOnKeyDown(e, lightboxDialogRef.current);
      } else if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setLightboxItem(null);
      } else if (e.key === "ArrowLeft" && navigableGallery.length > 1) {
        e.preventDefault();
        const prevIdx =
          (currentLightboxIndex - 1 + navigableGallery.length) % navigableGallery.length;
        setLightboxItem(navigableGallery[prevIdx]);
      } else if (e.key === "ArrowRight" && navigableGallery.length > 1) {
        e.preventDefault();
        const nextIdx = (currentLightboxIndex + 1) % navigableGallery.length;
        setLightboxItem(navigableGallery[nextIdx]);
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [lightboxItem, navigableGallery, currentLightboxIndex]);

  const handleCopyPromptText = useCallback(async (promptText: string) => {
    if (!promptText) return;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(promptText);
      } else {
        const ta = document.createElement("textarea");
        ta.value = promptText;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      setCopiedLightboxPrompt(true);
      window.setTimeout(() => setCopiedLightboxPrompt(false), 1800);
    } catch (_err) {
      setAigcFeedback("提示词已准备就绪，可手动选中复制。");
    }
  }, []);

  useEffect(() => {
    setAvailableBasePlots([]);
    setUploadedRefs([]);
    setRefineSource(null);
    setLightboxItem(null);
    setRenderGallery([]);
    return () => {
      depthReqSeqRef.current++;
      planCtxSeqRef.current++;
      depthAbortRef.current?.abort();
      depthAbortRef.current = null;
      planCtxAbortRef.current?.abort();
      planCtxAbortRef.current = null;
    };
  }, [activeProjectId, handoffEpoch]);

  useEffect(() => {
    setEditor(initialEditor);
    setPlanContext(null);
    setPlanContextLoading(false);
    return () => {
      planCtxSeqRef.current++;
      planCtxAbortRef.current?.abort();
      planCtxAbortRef.current = null;
    };
  }, [initialEditor]);

  // Only update the selection that requested this preview. Opening the picker
  // mid-request shares the response until the first edit detaches the draft.
  const updatePreview = useCallback((preview: typeof pendingPreview) => {
    setEditor(prev => {
      const active = prev.draft ?? prev.applied;
      if (active.selection !== selection) return prev;
      const updated = {selection, preview, size};
      return {
        ...prev,
        applied: active === prev.applied ? updated : prev.applied,
        draft: prev.draft ? updated : null,
      };
    });
  }, [selection, size]);

  const setDepthPreviewUrl = (url: string) => {
    if (!draft) updatePreview({...applied.preview, depthPreviewUrl: url, receipt: null});
  };

  const fetchPlanContext = useCallback(async () => {
    const seq = ++planCtxSeqRef.current;
    planCtxAbortRef.current?.abort();
    const abortCtrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    planCtxAbortRef.current = abortCtrl;
    setPlanContextLoading(true);
    setPlanContext(null);
    try {
      const res = await apiGet<any>(
        "/api/v1/aigc/stage15/plan-context",
        {
          project_id: activeProjectId,
          include_osm_context: showOsmContext,
          width: 1200,
          height: 900,
        },
        abortCtrl ? { signal: abortCtrl.signal } : undefined
      );
      if (seq !== planCtxSeqRef.current || abortCtrl?.signal.aborted || !res || res.project_id !== activeProjectId ||
          res.include_osm_context !== showOsmContext || !validRevision(res.data_revision) || !res.plan_image_url ||
          useStudioStore.getState().activeProjectId !== activeProjectId) return;
      const plots: PlanPlotOption[] = Array.isArray(res.plots)
        ? res.plots.map((p: any) => {
            const bldgCnt = Number(p.bldg_count ?? 0);
            const centroidCnt = Number(p.centroid_inside_count ?? bldgCnt);
            const intersectingCnt = Number(p.intersecting_count ?? bldgCnt);
            return {
              plotId: String(p.plot_id ?? ""),
              name: String(p.name ?? ""),
              bbox: (Array.isArray(p.bbox) && p.bbox.length === 4
                ? [Number(p.bbox[0]), Number(p.bbox[1]), Number(p.bbox[2]), Number(p.bbox[3])]
                : [0, 0, 0, 0]) as [number, number, number, number],
              bboxNorm: (Array.isArray(p.bbox_norm) && p.bbox_norm.length === 4
                ? [
                    Number(p.bbox_norm[0]),
                    Number(p.bbox_norm[1]),
                    Number(p.bbox_norm[2]),
                    Number(p.bbox_norm[3]),
                  ]
                : [0, 0, 1, 1]) as [number, number, number, number],
              polygonNorm: Array.isArray(p.polygon_norm)
                ? p.polygon_norm.map((pt: any) => [Number(pt[0]), Number(pt[1])] as [number, number])
                : [],
              bldgCount: centroidCnt,
              intersectingCount: intersectingCnt,
              centroidInsideCount: centroidCnt,
            };
          })
        : [];
      setPlanContext({
        dataRevision: res.data_revision,
        projectId: String(res.project_id || activeProjectId || ""),
        planImageUrl: res.plan_image_url
          ? appendCacheBust(buildApiUrl(String(res.plan_image_url), true))
          : "",
        planBbox: (Array.isArray(res.plan_bbox) && res.plan_bbox.length === 4
          ? [
              Number(res.plan_bbox[0]),
              Number(res.plan_bbox[1]),
              Number(res.plan_bbox[2]),
              Number(res.plan_bbox[3]),
            ]
          : [0, 0, 1, 1]) as [number, number, number, number],
        boundaryBbox: (Array.isArray(res.boundary_bbox) && res.boundary_bbox.length === 4
          ? [
              Number(res.boundary_bbox[0]),
              Number(res.boundary_bbox[1]),
              Number(res.boundary_bbox[2]),
              Number(res.boundary_bbox[3]),
            ]
          : [0, 0, 1, 1]) as [number, number, number, number],
        boundaryNorm: Array.isArray(res.boundary_norm)
          ? res.boundary_norm.map((pt: any) => [Number(pt[0]), Number(pt[1])] as [number, number])
          : [],
        totalBuildings: Number(res.total_buildings ?? 0),
        plots,
      });
      if (plots.length > 0) {
        setAvailableBasePlots(
          plots.map((p) => ({
            plotId: p.plotId,
            name: p.name,
            bbox: p.bbox,
            bldgCount: p.bldgCount,
            intersectingCount: p.intersectingCount,
            centroidInsideCount: p.centroidInsideCount,
          }))
        );
      }
    } catch (_err) {
      // Do not keep a stale selection surface on a failed reload.
    } finally {
      if (seq === planCtxSeqRef.current) {
        setPlanContextLoading(false);
      }
    }
  }, [activeProjectId, showOsmContext, mvtRevision, reloadId]);

  useEffect(() => {
    if (planPickerOpen) void fetchPlanContext();
    return () => {
      planCtxSeqRef.current++;
      planCtxAbortRef.current?.abort();
      planCtxAbortRef.current = null;
    };
  }, [planPickerOpen, fetchPlanContext]);

  // Stage 15 handlers
  const handleGenerateDepthPreview = useCallback(
    async (overrides?: {silent?: boolean; expected?: WhiteReceipt}) => {
      if (!scene || latestScene.current !== scene) return null;
      const seq = ++depthReqSeqRef.current;
      depthAbortRef.current?.abort();
      const abortCtrl = typeof AbortController !== "undefined" ? new AbortController() : null;
      depthAbortRef.current = abortCtrl;
      const {controlMode: effMode, viewPreset: effPreset, baseScopeMode: effScope,
        selectedBasePlotId: effPlotId, selectedBasePlotName: effPlotName, customBbox: effBbox} = selection;
      updatePreview(pendingPreview);
      if (!overrides?.silent) {
        setAigcFeedback(null);
      }
      try {
        const payload: Record<string, any> = {
          project_id: activeProjectId,
          control_mode: effMode,
          mode: effMode,
          view_preset: effPreset,
          scene,
          draw_selection_outline: false,
          scope: effScope,
          ...baseDims,
        };
        if (effScope === "plot") {
          if (!effPlotId) throw new Error("请先选择地块，或在总平面上框选范围。");
          payload.plot_id = effPlotId;
          if (effPlotName) payload.target_plot_name = effPlotName;
        } else if (effScope === "bbox") {
          if (!effBbox) throw new Error("请重新框选白模范围。");
          payload.bbox = effBbox;
        }

        const res = await apiPost<any>(
          "/api/v1/aigc/stage15/depth-preview",
          payload,
          abortCtrl ? { signal: abortCtrl.signal } : undefined
        );
        if (seq !== depthReqSeqRef.current || abortCtrl?.signal.aborted) return "";

        const matchingBbox = effScope !== "bbox" || (
          effBbox && Array.isArray(res?.focus_bbox) && res.focus_bbox.length === 4 &&
          effBbox.every((n, i) => Math.abs(n - Number(res.focus_bbox[i])) < 1e-7)
        );
        const matchingPlot = effScope !== "plot" || (
          (!effPlotId || String(res?.plot_id ?? "") === effPlotId) &&
          (!effPlotName || String(res?.plot_name ?? "") === effPlotName)
        );
        if (useStudioStore.getState().activeProjectId !== activeProjectId ||
            res?.project_id !== activeProjectId || res?.scope !== effScope ||
            res?.control_mode !== effMode || res?.view_preset !== effPreset || !matchingBbox || !matchingPlot) {
          throw new Error("返回的白模与当前工程、地块或视角不匹配，请重新选择。");
        }
        const receipt = verifiedScene(res, scene, effMode === "canny", baseDims.width, baseDims.height, overrides?.expected);
        const freshPath = String(res.file_path || res.output_path || "").trim();
        const previewUrl = String(res.preview_url || res.image_url || "").trim();
        if (!freshPath || !previewUrl) throw new Error("白模文件不完整，请重新渲染。");
        const visibleCnt = typeof res.visible_count === "number"
          ? res.visible_count
          : typeof res.bldg_count === "number"
            ? res.bldg_count
            : null;
        const intersectingCnt = typeof res.intersecting_count === "number"
          ? res.intersecting_count
          : typeof res.metadata?.intersecting_count === "number"
            ? res.metadata.intersecting_count
            : null;
        const centroidCnt = typeof res.centroid_inside_count === "number"
          ? res.centroid_inside_count
          : typeof res.metadata?.centroid_inside_count === "number"
            ? res.metadata.centroid_inside_count
            : null;
        const outlineNorm: Array<Array<[number, number]>> = Array.isArray(res.selection_outline_norm)
          ? res.selection_outline_norm
              .filter((ring: any) => Array.isArray(ring) && ring.length >= 3)
              .map((ring: any) => ring.map((pt: any) => [Number(pt[0]), Number(pt[1])] as [number, number]))
          : [];
        updatePreview({
          depthPreviewUrl: appendCacheBust(buildApiUrl(previewUrl, true)),
          depthPreviewPath: freshPath, receipt,
          depthPreviewBldgCount: typeof res.bldg_count === "number" ? res.bldg_count : null,
          depthPreviewVisibleCount: visibleCnt,
          depthPreviewIntersectingCount: intersectingCnt,
          depthPreviewCentroidInsideCount: centroidCnt,
          depthPreviewSelectionOutlineNorm: outlineNorm,
          depthPreviewWidth: Number(res.width ?? baseDims.width) || baseDims.width,
          depthPreviewHeight: Number(res.height ?? baseDims.height) || baseDims.height,
          depthPreviewLoading: false, depthPreviewError: null,
        });
        if (Array.isArray(res?.available_plots) && res.available_plots.length > 0) {
          setAvailableBasePlots(
            res.available_plots.map((p: any) => {
              const bldgCnt = Number(p.bldg_count ?? 0);
              const centroidVal = Number(p.centroid_inside_count ?? bldgCnt);
              const intersectingVal = Number(p.intersecting_count ?? bldgCnt);
              return {
                plotId: String(p.plot_id ?? ""),
                name: String(p.name ?? ""),
                bbox: (Array.isArray(p.bbox) && p.bbox.length === 4
                  ? [Number(p.bbox[0]), Number(p.bbox[1]), Number(p.bbox[2]), Number(p.bbox[3])]
                  : [0, 0, 0, 0]) as [number, number, number, number],
                bldgCount: centroidVal,
                intersectingCount: intersectingVal,
                centroidInsideCount: centroidVal,
              };
            })
          );
        }
        if (!overrides?.silent) {
          setAigcFeedbackTone("success");
          const label =
            effMode === "plan_white" ? "平面白模" : effMode === "canny" ? "边界线稿" : "三维白模";
          const cntSuffix =
            centroidCnt !== null && intersectingCnt !== null && visibleCnt !== null
              ? `（选区质心 ${centroidCnt} / 相交 ${intersectingCnt} 栋 · 视口可见 ${visibleCnt} 栋）`
              : visibleCnt !== null
                ? `（视口可见 ${visibleCnt} 栋建筑）`
                : "";
          setAigcFeedback(`已刷新${label}底图${cntSuffix}`);
        }
        return {path: freshPath, receipt};
      } catch (err: any) {
        if (seq !== depthReqSeqRef.current || abortCtrl?.signal.aborted || err?.name === "AbortError") return "";
        const msg = err?.message || "白模底图渲染失败，请确认当前工程已导入建筑数据。";
        updatePreview({...pendingPreview, receipt: overrides?.expected ?? null, depthPreviewLoading: false, depthPreviewError: msg});
        if (!overrides?.silent) {
          setAigcFeedbackTone("error");
          setAigcFeedback(msg);
        }
        return "";
      }
    },
    [activeProjectId, baseDims, selection, scene, updatePreview]
  );

  useEffect(() => {
    // A restored selection already has its verified preview. Never reuse a
    // pending draft response when cancelling or changing project/resolution.
    if (scene && (model.size !== size || model.preview.depthPreviewLoading)) {
      void handleGenerateDepthPreview({silent: true});
    }
    return () => {
      depthReqSeqRef.current++;
      depthAbortRef.current?.abort();
      depthAbortRef.current = null;
    };
  }, [handleGenerateDepthPreview]);

  const setPlanPickerOpen = (open: boolean) => {
    setEditor(prev => {
      if (prev.owner !== current.owner || !!prev.draft === open) return prev;
      return {...prev, draft: open ? prev.applied : null};
    });
  };

  const changeSelection = (patch: Partial<WhiteSelection>) => {
    setEditor(prev => {
      if (prev.owner !== current.owner || !!prev.draft !== planPickerOpen) return prev;
      const before = prev.draft ?? prev.applied;
      const keys = Object.keys(patch) as (keyof WhiteSelection)[];
      if (keys.every(key => before.selection[key] === patch[key])) return prev;
      const next = {selection: {...before.selection, ...patch}, preview: pendingPreview};
      return prev.draft ? {...prev, draft: next} : {...prev, applied: next};
    });
  };
  const setControlMode = (controlMode: WhiteModelControlMode) => changeSelection({controlMode});
  const setViewPreset = (viewPreset: WhiteModelViewPreset) => changeSelection({viewPreset});
  const handleSelectAllScope = () => changeSelection({baseScopeMode: "all", customBbox: null});
  const handleSelectPlotScope = (selectedBasePlotId: string, selectedBasePlotName: string) =>
    changeSelection({baseScopeMode: "plot", ...whiteParcel(selectedBasePlotId, selectedBasePlotName), customBbox: null});
  const handleSelectCustomBbox = (customBbox: NonNullable<WhiteSelection["customBbox"]>) =>
    changeSelection({baseScopeMode: "bbox", customBbox});

  const capabilities = picker.receipt ?? appliedProps.receipt;
  const canApply = !!scene && !!picker.receipt?.token && !!picker.receipt.effective.buildings &&
    (picker.depthPreviewBldgCount ?? 0) > 0 && planContext?.dataRevision === picker.receipt.data_revision;
  const canGenerateWhite = !!scene && !draft && !!appliedProps.receipt?.token &&
    !!appliedProps.receipt.effective.buildings && !appliedProps.depthPreviewLoading && appliedProps.depthPreviewBldgCount !== 0;
  const pickerLayers = {
    visible,
    available: capabilities?.available,
    ready: !!scene && !!capabilities && !picker.depthPreviewError,
    stale: !!planContext && !!picker.receipt && planContext.dataRevision !== picker.receipt.data_revision,
    canApply,
    onChange: (id: WhiteRole, on: boolean) => {
      if (!draft || !scene || !capabilities?.available[id] || (id === "water" && selection.controlMode === "canny")) return;
      changeSelection({layers: {key: layerKey, visible: {...visible, [id]: on}}});
    },
    reset: () => { if (draft) changeSelection({layers: undefined}); },
    reload: () => {
      void config.reload();
      setReloadId(n => n + 1);
    },
    rejectImage: () => {
      if (draft && latestEditor.current.draft === draft) {
        updatePreview({...pendingPreview, depthPreviewLoading:false, depthPreviewError:"预览图片加载失败，请重载图层。"});
      }
    },
  };
  const handleApplyWhiteModelSelection = () => {
    if (!canApply || latestScene.current !== scene || !draft || latestEditor.current.draft !== draft || planContextLoading ||
        planContext?.projectId !== activeProjectId || useStudioStore.getState().activeProjectId !== activeProjectId ||
        picker.depthPreviewLoading || picker.depthPreviewError || !picker.depthPreviewPath || !picker.depthPreviewUrl) return;
    setEditor({...current, applied: draft, draft: null});
    setGenerationMode("gis_guided");
    setRefineSource(null);
    setStrictReference(true);
    setAigcFeedbackTone("success");
    const note = uploadedRefs.length > 3 ? "仅附带前 3 张参考图。" : "";
    setAigcFeedback(`已应用「${picker.activeControlModeLabel} · ${picker.activeBaseScopeLabel}」作为生图底图。${note}`);
  };

  const uploadReferenceFiles = useCallback(
    async (rawFiles: File[], source: "picker" | "drop" | "paste" = "picker") => {
      const imageFiles = rawFiles.filter(
        (f) => f.type.startsWith("image/") || /\.(png|jpe?g|webp|bmp)$/i.test(f.name)
      );
      if (imageFiles.length === 0) {
        if (source === "drop") {
          setAigcFeedbackTone("info");
          setAigcFeedback("请拖入 PNG / JPG / WebP 格式的图像文件。");
        }
        return;
      }

      const effectiveMode = generationMode === "text_only" ? "photo_guided" : generationMode;
      const maxSlots = refineSource ? 3 : effectiveMode === "gis_guided" ? 3 : 4;
      const remaining = Math.max(
        0,
        maxSlots - uploadedRefs.length - inFlightUploadSlotsRef.current
      );
      if (remaining === 0) {
        setAigcFeedbackTone("info");
        setAigcFeedback(`当前模式最多附带 ${maxSlots} 张参考图，请先移除已有图片后再添加。`);
        return;
      }

      const picked = imageFiles.slice(0, remaining);
      inFlightUploadSlotsRef.current += picked.length;
      setUploadingRef(true);
      setAigcFeedback(null);
      try {
        const added: UploadedRefItem[] = [];
        const stamp = new Date().toTimeString().slice(0, 8).replace(/:/g, "");
        for (let i = 0; i < picked.length; i += 1) {
          if (!stillHere()) return;
          const file = picked[i];
          const ext =
            file.type === "image/jpeg" ? "jpg" : file.type === "image/webp" ? "webp" : "png";
          const safeName =
            !file.name || file.name === "image.png"
              ? `${source === "paste" ? "粘贴参考图" : "拖入参考图"}-${stamp}-${i + 1}.${ext}`
              : file.name;
          const dataUrl = await new Promise<string>((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(String(reader.result || ""));
            reader.onerror = () => reject(new Error(`读取图片「${safeName}」失败`));
            reader.readAsDataURL(file);
          });
          if (!stillHere()) return;
          const res = await apiPost<any>("/api/v1/aigc/stage15/upload-reference", {
            project_id: activeProjectId,
            filename: safeName,
            data_base64: dataUrl,
          });
          if (!stillHere()) return;
          if (res?.status !== "ok" || res.project_id !== activeProjectId || !res.file_path || !res.image_url) {
            throw new Error("参考图与当前工程不符，未添加。");
          }
          comparisonMedia(res.image_url, activeProjectId);
          added.push({
            path: String(res.file_path),
            url: buildApiUrl(String(res.image_url), true),
            name: safeName,
          });
        }
        if (added.length > 0 && stillHere()) {
          if (generationMode === "text_only") {
            setGenerationMode("photo_guided");
            setStrictReference(false);
          }
          setUploadedRefs((prev) => [...prev, ...added].slice(0, maxSlots));
          const verb = source === "paste" ? "粘贴" : source === "drop" ? "拖入" : "添加";
          setAigcFeedbackTone("success");
          setAigcFeedback(
            added.length === 1
              ? `已${verb}参考图「${added[0].name}」`
              : `已批量${verb} ${added.length} 张参考图`
          );
        }
      } catch (err: any) {
        if (!stillHere()) return;
        setAigcFeedbackTone("error");
        setAigcFeedback(`上传参考图失败：${err?.message || String(err)}`);
      } finally {
        inFlightUploadSlotsRef.current = Math.max(
          0,
          inFlightUploadSlotsRef.current - picked.length
        );
        if (inFlightUploadSlotsRef.current === 0) {
          setUploadingRef(false);
        }
      }
    },
    [activeProjectId, generationMode, refineSource, uploadedRefs.length, stillHere]
  );

  const handleUploadReferencePhoto = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (files.length === 0) return;
    await uploadReferenceFiles(files, "picker");
  };

  const handleStage15Paste = useCallback(
    (e: React.ClipboardEvent<HTMLElement>) => {
      const items = Array.from(e.clipboardData?.items || []);
      const pastedImages: File[] = [];
      for (const item of items) {
        if (item.kind === "file" && item.type.startsWith("image/")) {
          const f = item.getAsFile();
          if (f) pastedImages.push(f);
        }
      }
      if (pastedImages.length > 0) {
        e.preventDefault();
        e.stopPropagation();
        void uploadReferenceFiles(pastedImages, "paste");
      }
    },
    [uploadReferenceFiles]
  );

  const handleRemoveRefAt = (idx: number) => {
    setUploadedRefs((prev) => prev.filter((_, i) => i !== idx));
  };

  const focusStage15Prompt = useCallback(() => {
    window.requestAnimationFrame(() => {
      promptTextareaRef.current?.scrollIntoView({
        behavior: "smooth",
        block: "nearest",
      });
      promptTextareaRef.current?.focus();
    });
  }, []);

  const handleStartRefine = (item: RenderGalleryItem) => {
    if (!item.outputPath || !item.imageUrl) {
      setAigcFeedbackTone("error");
      setAigcFeedback("该条目缺少本地图像文件，暂无法直接继续微调。");
      return;
    }
    promptRevision.current += 1;
    setRefineSource({
      title: item.title,
      imageUrl: item.imageUrl,
      outputPath: item.outputPath,
    });
    if (uploadedRefs.length > 3) {
      setUploadedRefs((prev) => prev.slice(0, 3));
    }
    setAigcPrompt("");
    setAigcFeedbackTone("info");
    setAigcFeedback(
      uploadedRefs.length > 3
        ? `已载入「${item.title}」进入微调模式（底图占 1 槽，已保留前 3 张附加参考图）：直接写修改要求即可。`
        : `已载入「${item.title}」进入微调模式：直接写修改要求（如“前景增加银杏树，天空改成黄昏”）即可。`
    );
    focusStage15Prompt();
  };

  const handleApplyToBeforeAfter = async (item: RenderGalleryItem) => {
    const targetUrl = item.rawImageUrl || item.imageUrl;
    if (!targetUrl) return;
    if (!comparison || !isCurrentComparison()) {
      setAigcFeedbackTone("error");
      setAigcFeedback("请先在当前工程锁定唯一的目标地块，再同步对比图。");
      return;
    }
    const seq = ++comparisonSeq.current;
    const current = () => seq === comparisonSeq.current && isCurrentComparison();
    try {
      const source = validOrigin(item.origin, activeProjectId);
      if (!source || source.plot_id !== comparison.plot_id) {
        throw new Error("此图未绑定当前设计地块。请切回生成时的地块，旧图仍可浏览和下载。");
      }
      const prefix = "/output/aigc/" + (activeProjectId === "changchun_default" ? "" : activeProjectId + "/");
      const before = source.before_id ? prefix + source.before_id : null;
      const after = comparisonMedia(targetUrl, activeProjectId);
      const payload = {
        ...comparison,
        stage15_item_id: after.slice(prefix.length),
        after_url: after,
        ...(before ? {before_url:comparisonMedia(before, activeProjectId)} : {}),
      };
      const res = await apiPost("/api/v1/aigc/stage10/before-after", payload);
      if (!current()) return;
      const pair = readComparison(res, comparison);
      if (!pair?.afterImageUrl || res.after_image_url !== payload.after_url ||
          (before && res.before_image_url !== payload.before_url))
        throw new Error("未能核对工程、地块或图片，请刷新后重试。");
      setComparisonPair(pair);
      setAigcFeedbackTone("success");
      setAigcFeedback(comparisonSuccess);
    } catch (err: any) {
      if (!current()) return;
      setAigcFeedbackTone("error");
      setAigcFeedback(`无法同步至卷帘对比：${err?.message || String(err)}`);
    }
  };

  const handlePolishPrompt = async () => {
    if (!aigcPrompt.trim() || refineSource || polishingPrompt) return;
    setPolishingPrompt(true);
    const revision = promptRevision.current;
    try {
      const result = await apiPost<{ polished_prompt: string; negative_prompt?: string }>(
        "/api/v1/aigc/stage15/polish-prompt",
        {
          raw_prompt: aigcPrompt.trim(),
          target_plot_name: targetPlot.name,
          style_preset: stylePreset || undefined,
        }
      );
      if (stillHere() && revision === promptRevision.current && result.polished_prompt) {
        setAigcPrompt(result.polished_prompt);
        if (result.negative_prompt) setAigcNegativePrompt(result.negative_prompt);
      }
    } catch (err: unknown) {
      if (!stillHere()) return;
      setAigcFeedbackTone("error");
      setAigcFeedback(err instanceof Error ? err.message : "提示词润色失败，请重试。");
    } finally {
      setPolishingPrompt(false);
    }
  };

  const handleDispatchControlNetRender = async () => {
    if (renderingAigc || renderLock.current || planPickerOpen || latestEditor.current.draft ||
        latestEditor.current.applied.selection !== applied.selection ||
        useStudioStore.getState().activeProjectId !== activeProjectId) return;
    if (uploadingRef) {
      setAigcFeedbackTone("info");
      setAigcFeedback("参考图正在上传中，请稍候上传完成后再发起生成。");
      return;
    }
    if (!stillHere()) return;
    const sentRevision = promptRevision.current;
    const cleanPrompt = aigcPrompt.trim();
    if (!cleanPrompt) {
      setAigcFeedbackTone("info");
      setAigcFeedback(
        refineSource
          ? "请输入需要修改的画面细节。"
          : "请输入想生成的画面描述。"
      );
      return;
    }
    const isRefine = Boolean(refineSource?.outputPath);
    const refPaths = generationMode === "text_only" ? [] : visibleUploadedRefs.map((r) => r.path);

    if (!isRefine && generationMode === "photo_guided" && refPaths.length === 0) {
      setAigcFeedbackTone("error");
      setAigcFeedback(
        "请先添加 1–4 张参考图，或切换为「纯文字」或「地块白模」模式。"
      );
      return;
    }

    const needsWhite = !isRefine && generationMode === "gis_guided";
    const expected = appliedProps.receipt;
    const comparisonId = comparison && isCurrentComparison() && !isRefine &&
      (needsWhite || generationMode === "photo_guided") && baseScopeMode === "plot" &&
      selectedBasePlotId === comparison.plot_id && selectedBasePlotName.trim() === comparison.plot_name
      ? comparison.plot_id : undefined;
    const beforeAtSubmit = visibleUploadedRefs[0]?.url;
    const checkedOrigin = (value: unknown): GalleryOrigin | null => {
      const origin = validOrigin(value, activeProjectId);
      if (!origin || origin.plot_id !== comparisonId) return null;
      if (!beforeAtSubmit) return origin.before_id === null ? origin : null;
      try {
        const media = comparisonMedia(beforeAtSubmit, activeProjectId);
        return origin.before_id && media.endsWith("/" + origin.before_id) ? origin : null;
      } catch { return null; }
    };
    if (needsWhite && (!canGenerateWhite || latestScene.current !== scene || !expected)) {
      setAigcFeedbackTone("error");
      setAigcFeedback("请先确认工程图层和可见建筑，再使用白模生成。");
      return;
    }
    renderLock.current = true;
    setRenderingAigc(true);
    setRenderProgressMsg(isRefine ? "正在基于当前图微调..." : "正在提交生图任务...");
    setAigcFeedback(null);
    setInsufficientBalanceAlert(null);
    // Always attach a verified, up-to-date white-model base (never rely on a stale / still-rendering preview).
    let baseModelPath = "";
    let previewToken: string | undefined;
    if (needsWhite && expected) {
      setRenderProgressMsg("正在核对生图底图...");
      const fresh = await handleGenerateDepthPreview({silent:true, expected});
      if (!fresh || !fresh.receipt.token || !stillHere() || latestScene.current !== scene ||
          useStudioStore.getState().activeProjectId !== activeProjectId ||
          latestEditor.current.applied.selection !== applied.selection || latestEditor.current.draft) {
        setAigcFeedbackTone("error");
        setAigcFeedback("白模刷新失败或选区已变化，本次未提交生图。请核对底图后再生成。");
        setRenderProgressMsg("");
        setRenderingAigc(false);
        renderLock.current = false;
        return;
      }
      previewToken = fresh.receipt.token;
      baseModelPath = fresh.path;
      setRenderProgressMsg("正在提交生图任务...");
    }
    const shortSnippet = cleanPrompt.length > 20 ? `${cleanPrompt.slice(0, 20)}…` : cleanPrompt;
    const dims = baseDims;

    const modeText = isRefine
      ? refPaths.length > 0
        ? `微调 + ${refPaths.length} 参考图`
        : "基于上轮微调"
      : generationMode === "photo_guided"
        ? `参考图 (${refPaths.length} 张)`
        : generationMode === "text_only"
          ? "纯文字"
          : refPaths.length > 0
            ? `${activeControlModeLabel} (${activeBaseScopeLabel}) + ${refPaths.length} 参考图`
            : `${activeControlModeLabel} (${activeBaseScopeLabel})`;

    const cloudImage = providerStatus.effectiveProvider === "gemini";
    const retryWarning = cloudImage ? " 如已发出请求，重试前请先核对账单。" : "";
    const receiptNote = (value: unknown) => {
      const charge = stillChargeLabel(value);
      if (charge) return "｜" + charge;
      return cloudImage ? "｜未收到扣费回执，请核对账单" : "";
    };
    try {
      const res = await apiPost<any>("/api/v1/aigc/stage15/render", {
        project_id: activeProjectId,
        comparison_plot_id: comparisonId,
        base_plot_id: baseScopeMode === "plot" ? selectedBasePlotId || undefined : undefined,
        target_plot_name: baseScopeMode === "plot" ? selectedBasePlotName || undefined : undefined,
        style_preset: isRefine ? "微调方案" : stylePreset || "自定义方案",
        provider: "auto",
        generation_mode: generationMode,
        ...(needsWhite ? {scene, preview_token: previewToken, draw_selection_outline: false} : {}),
        verbatim_prompt: true,
        strict_reference: strictReference,
        gemini_model: selectedGeminiModel,
        aspect_ratio: aspectRatio,
        image_size: imageSize,
        base_image_path: !isRefine
          ? generationMode === "photo_guided"
            ? refPaths[0] || undefined
            : generationMode === "gis_guided"
              ? baseModelPath || undefined
              : undefined
          : undefined,
        reference_image_paths: refPaths,
        refine_source_path: refineSource?.outputPath || undefined,
        control_mode: controlMode,
        view_preset: viewPreset,
        base_scope: baseScopeMode,
        base_bbox: baseScopeMode === "bbox" && customBbox ? customBbox : undefined,
        prompt: cleanPrompt,
        negative_prompt: providerStatus.effectiveProvider === "sd_webui" ? aigcNegativePrompt : "",
        denoising_strength: denoisingStrength,
        controlnet_weight: controlNetWeight,
        steps: sampleSteps,
        width: dims.width,
        height: dims.height,
        seed: renderSeed,
      });

      if (!stillHere()) return;
      const rawImgUrl = String(res?.image_url || "");

      if (res?.job_id) {
        const jobId = String(res.job_id);
        await new Promise<void>((resolve) => {
          let settled = false;
          let streamCtrl: AbortController | null = null;

          const finishSuccess = (ev: any) => {
            if (settled) return;
            settled = true;
            if (streamCtrl) releaseStream(streamCtrl);
            if (!stillHere()) return resolve();
            const jobRes = ev?.result || {};
            const finalRawUrl = String(jobRes.image_url || "");
            const cacheBusted = finalRawUrl
              ? appendCacheBust(buildApiUrl(finalRawUrl, true))
              : undefined;
            const engineBadge = String(
              jobRes.engine_label || providerStatus.effectiveLabel.split("（")[0]
            );
            const fallbackReason = String(jobRes.fallback_reason || "");
            const fallbackCode = String(jobRes.fallback_code || "");
            const fallbackStatus = Number(jobRes.fallback_status || 0);
            const fallbackDetails =
              jobRes.fallback_details && typeof jobRes.fallback_details === "object"
                ? jobRes.fallback_details
                : {};
            const isInsufficientBalance =
              fallbackStatus === 402 ||
              fallbackCode.toLowerCase() === "insufficient_balance" ||
              fallbackReason.includes("余额不足") ||
              fallbackReason.toUpperCase().includes("INSUFFICIENT_BALANCE");
            const outPath = String(jobRes.output_path || res?.output_path || "");

            if (!isInsufficientBalance && !fallbackReason && (!finalRawUrl || !jobRes.output_path ||
                (rawImgUrl && rawImgUrl !== finalRawUrl))) {
              setAigcFeedbackTone("error");
              setAigcFeedback("任务已结束，但未核实成果文件。请检查工程图库，不要重复提交。" + retryWarning);
              return resolve();
            }
            if (!isInsufficientBalance && !fallbackReason) {
              const newItem: RenderGalleryItem = {
                origin: checkedOrigin(jobRes.comparison_origin),
                id: `${jobId}-${Date.now()}`,
                title: shortSnippet,
                prompt: cleanPrompt,
                rawImageUrl: finalRawUrl,
                imageUrl: cacheBusted,
                outputPath: outPath,
                createdAt: new Date().toLocaleTimeString("zh-CN", {
                  hour: "2-digit",
                  minute: "2-digit",
                }),
                controlMode: modeText,
                engineLabel: engineBadge,
                aspectRatio,
                imageSize,
              };
              setRenderGallery((prev) => [newItem, ...prev]);
              if (promptRevision.current === sentRevision) {
                setAigcPrompt(text => text === aigcPrompt ? "" : text);
              }
              if (isRefine && outPath && cacheBusted && !fallbackReason) {
                setRefineSource(previous => previous === refineSource ? {
                  title: shortSnippet,
                  imageUrl: cacheBusted,
                  outputPath: outPath,
                } : previous);
              }
            }
            const billingNote = receiptNote(jobRes.charged_yuan);
            if (isInsufficientBalance) {
              // Preserve prompt, reference images, and all studio settings intact on 402
              const requiredYuan =
                (fallbackDetails.required_prehold_yuan != null
                  ? String(fallbackDetails.required_prehold_yuan)
                  : undefined) || parsePreholdFromText(fallbackReason);
              const balanceYuan =
                (fallbackDetails.balance_yuan != null
                  ? String(fallbackDetails.balance_yuan)
                  : undefined) || parseBalanceFromText(fallbackReason);
              setInsufficientBalanceAlert({
                message: fallbackReason || "UrbanDraw 账户余额不足，请充值后手动重新生成。",
                requiredYuan,
                balanceYuan,
                recharged: false,
                openedAtPaidSeq: useStudioStore.getState().urbanDrawLastPaidAt,
              });
              setAigcFeedback(null);
            } else if (fallbackReason) {
              setAigcFeedbackTone("error");
              if (fallbackCode === "auth_error") {
                setAigcFeedback(
                  `生图密钥无效或未授权：${fallbackReason}。请打开「生图 API 设置」核对密钥与地址。`
                );
              } else {
                setAigcFeedback(`生图失败：${fallbackReason}` + retryWarning);
              }
            } else {
              setAigcFeedbackTone("success");
              setAigcFeedback(
                `${isRefine ? "修改" : "生成"}完成（${engineBadge}${billingNote}）。`
              );
              void refreshUrbanDrawState();
            }
            resolve();
          };

          const finishError = (errMessage: string, errMeta?: { status?: number; code?: string; details?: Record<string, any> }) => {
            if (settled) return;
            settled = true;
            if (streamCtrl) releaseStream(streamCtrl);
            if (!stillHere()) return resolve();
            const is402 =
              errMeta?.status === 402 ||
              String(errMeta?.code || "").toLowerCase() === "insufficient_balance" ||
              errMessage.includes("余额不足") ||
              errMessage.toUpperCase().includes("INSUFFICIENT_BALANCE");
            if (is402) {
              const requiredYuan =
                (errMeta?.details?.required_prehold_yuan != null
                  ? String(errMeta.details.required_prehold_yuan)
                  : undefined) || parsePreholdFromText(errMessage);
              const balanceYuan =
                (errMeta?.details?.balance_yuan != null
                  ? String(errMeta.details.balance_yuan)
                  : undefined) || parseBalanceFromText(errMessage);
              setInsufficientBalanceAlert({
                message: errMessage || "UrbanDraw 账户余额不足，请充值后手动重新生成。",
                requiredYuan,
                balanceYuan,
                recharged: false,
                openedAtPaidSeq: useStudioStore.getState().urbanDrawLastPaidAt,
              });
              setAigcFeedback(null);
            } else {
              setAigcFeedbackTone("error");
              setAigcFeedback(
                `${isRefine ? "微调" : "生图"}失败：${errMessage || "后台任务异常终止。"}` + retryWarning
              );
            }
            resolve();
          };

          streamCtrl = trackStream(
            streamSSE(
              `/api/v1/system/jobs/${encodeURIComponent(jobId)}/stream`,
              null,
              (ev) => {
                if (stillHere() && ev?.message) {
                  setRenderProgressMsg(String(ev.message));
                }
                if (ev?.status === "succeeded") {
                  finishSuccess(ev);
                } else if (ev?.status === "failed" || ev?.status === "cancelled") {
                  finishError(String(ev?.error || ev?.message || "后台生图任务执行失败"), {
                    status: Number(ev?.error_status || 0),
                    code: String(ev?.error_code || ""),
                    details: ev?.error_details,
                  });
                }
              },
              async () => {
                if (settled) return;
                try {
                  const statusPayload = await apiGet<any>(
                    `/api/v1/system/jobs/${encodeURIComponent(jobId)}`
                  );
                  const jobObj = statusPayload?.job || statusPayload;
                  if (jobObj?.status === "succeeded") {
                    finishSuccess(jobObj);
                  } else {
                    finishError(
                      String(
                        jobObj?.error ||
                          jobObj?.message ||
                          "生图流已结束但未确认任务成功，请检查后台作业队列。"
                      ),
                      {
                        status: Number(jobObj?.error_status || 0),
                        code: String(jobObj?.error_code || ""),
                        details: jobObj?.error_details,
                      }
                    );
                  }
                } catch (pollErr: any) {
                  finishError(pollErr?.message || "生图进度流提前结束，无法确认任务结果。");
                }
              },
              (err) => {
                finishError(err?.message || "生图进度流连接中断");
              }
            )
          );
        });
        await refreshJobs();
      } else if (rawImgUrl) {
        const newItem: RenderGalleryItem = {
          id: `render-${Date.now()}`,
          origin: checkedOrigin(res?.comparison_origin),
          title: shortSnippet,
          prompt: cleanPrompt,
          rawImageUrl: rawImgUrl,
          imageUrl: appendCacheBust(buildApiUrl(rawImgUrl, true)),
          outputPath: res?.output_path || "",
          createdAt: new Date().toLocaleTimeString("zh-CN", {
            hour: "2-digit",
            minute: "2-digit",
          }),
          controlMode: modeText,
          engineLabel: providerStatus.effectiveLabel.split("（")[0],
          aspectRatio,
          imageSize,
        };
        setRenderGallery((prev) => [newItem, ...prev]);
        setAigcFeedbackTone("success");
        setAigcFeedback("效果图已生成" + receiptNote(res?.charged_yuan) + "。");
      } else {
        setAigcFeedbackTone("error");
        setAigcFeedback("接口未返回图像地址，请检查 API 设置。" + retryWarning);
      }
    } catch (err: any) {
      if (!stillHere()) return;
      const errMsg = String(err?.message || String(err));
      if (errMsg.includes("余额不足") || errMsg.toUpperCase().includes("INSUFFICIENT_BALANCE") || /\b402\b/.test(errMsg)) {
        setInsufficientBalanceAlert({
          message: errMsg,
          requiredYuan: parsePreholdFromText(errMsg),
          balanceYuan: parseBalanceFromText(errMsg),
          recharged: false,
          openedAtPaidSeq: useStudioStore.getState().urbanDrawLastPaidAt,
        });
      } else {
        setAigcFeedbackTone("error");
        setAigcFeedback(`${isRefine ? "微调" : "生图"}请求失败：${errMsg}` + retryWarning);
      }
    } finally {
      renderLock.current = false;
      setRenderingAigc(false);
      setRenderProgressMsg("");
    }
  };

  return {
    ...appliedProps,
    picker, pickerLayers, canGenerateWhite: canGenerateWhite && !!appliedProps.depthPreviewUrl,
    activeStage10NodeTopic,
    afterImageUrl,
    aigcFeedback,
    aigcFeedbackTone,
    aigcNegativePrompt,
    aigcPrompt,
    aspectRatio,
    availableBasePlots,
    beforeAfterDeltas,
    beforeImageUrl,
    controlNetWeight,
    copiedLightboxPrompt,
    currentLightboxIndex,
    denoisingStrength,
    dragDepthRef,
    estimatedUnitCostLabel,
    fetchPlanContext,
    focusStage15Prompt,
    fusedPlots,
    generationMode,
    handleApplyToBeforeAfter,
    handleApplyWhiteModelSelection,
    handleCopyPromptText,
    handleDispatchControlNetRender,
    handleGenerateDepthPreview,
    handlePolishPrompt,
    handleRemoveRefAt,
    handleSelectAllScope,
    handleSelectCustomBbox,
    handleSelectPlotScope,
    handleStage15Paste,
    handleStartRefine,
    handleStreamStage10Node,
    handleUploadReferencePhoto,
    imageSize,
    insufficientBalanceAlert,
    isDragOverRef,
    isDraggingSwipe,
    isDraggingSwipeRef,
    lightboxDialogRef,
    lightboxItem,
    liveRenderStepMessage,
    maxExtraRefs,
    navigableGallery,
    navigateToStage,
    openUrbanDrawRecharge,
    photoInputRef,
    planContext,
    planContextLoading,
    planPickerOpen,
    polishingPrompt,
    promptRevision,
    promptTextareaRef,
    providerStatus,
    refineSource,
    renderElapsedSec,
    renderGallery,
    renderSeed,
    renderingAigc,
    sampleSteps,
    selectedGeminiModel,
    setActiveStage10NodeTopic,
    setAigcFeedback,
    setAigcFeedbackTone,
    setAigcNegativePrompt,
    setAigcPrompt,
    setAspectRatio,
    setControlMode,
    setControlNetWeight,
    setDenoisingStrength,
    setDepthPreviewUrl,
    setGenerationMode,
    setImageSize,
    setInsufficientBalanceAlert,
    setIsDragOverRef,
    setIsDraggingSwipe,
    setLightboxItem,
    setPlanPickerOpen,
    setRefineSource,
    setRenderSeed,
    setSampleSteps,
    setSelectedGeminiModel,
    setSettingsOpen,
    setStage10Outputs,
    setStrictReference,
    setStylePreset,
    setShowRedlineOverlay,
    showRedlineOverlay,
    setSwipePercent,
    setUploadedRefs,
    setViewPreset,
    stage10Outputs,
    stage10Redlines,
    stage10Streaming,
    strictReference,
    stylePreset,
    stylePresets,
    swipeContainerRef,
    swipePercent,
    targetPlot,
    updateSwipeFromClientX,
    uploadReferenceFiles,
    uploadedRefs,
    uploadingRef,
    visibleUploadedRefs,
  };
}
