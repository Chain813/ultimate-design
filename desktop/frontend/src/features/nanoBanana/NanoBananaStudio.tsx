import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  Archive,
  ArrowRightLeft,
  Cloud,
  Download,
  Film,
  ImagePlus,
  Languages,
  Layers,
  LayoutGrid,
  Loader2,
  Maximize2,
  Paintbrush,
  Palette,
  PanelLeft,
  Pencil,
  Plus,
  Send,
  Settings,
  Sparkles,
  Square,
  Trash2,
  Undo2,
  Video,
  Wallet,
  Wand2,
  X,
} from "lucide-react";
import { AppleButton } from "../../components/ui";
import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  apiUpload,
  buildApiUrl,
  getUrbanDrawChatSyncStatus,
  pullUrbanDrawChatSync,
} from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import { StudioFeatureSlots, type StudioFeatureProps } from "../studioFeature";
import { WhiteModelPickerModal } from "../studio/WhiteModelPickerModal";
import { takePendingCaptureForProject } from "./captureHandoff";
import { MaskInpaintModal } from "./MaskInpaintModal";
import { NanoBananaInspector } from "./NanoBananaInspector";
import { SvgPreviewModal } from "./SvgPreviewModal";
import { ImageLightbox } from "./ImageLightbox";
import { downloadMedia } from "./mediaActions";
import { parsePositiveYuan, resolveImageThinkingEstimate } from "./thinkingPricing";
import { useSiteWhiteModelPicker } from "./useSiteWhiteModelPicker";
import type {
  ImageStudioMode,
  NanoBananaCatalog,
  NanoBananaEngineTab,
  NanoBananaImageModel,
  NanoBananaSession,
  NanoBananaTurn,
  SiteControlMode,
  StyleAnchorRef,
  UploadedMediaItem,
  VideoStudioMode,
} from "./types";

const IMAGE_MODE_LABELS: Record<string, string> = {
  generate: "标准生图",
  inpaint: "蒙版重绘",
  transparent: "透明素材",
  segment: "主体抠图",
  upscale: "无损超分",
  svg_layering: "矢量 SVG",
  layer_decompose: "拆层导出",
};

const VIDEO_MODE_LABELS: Record<string, string> = {
  text_to_video: "文生视频",
  image_to_video: "图生视频",
  first_last_frame: "首尾帧过渡",
  reference_to_video: "多图参考",
  edit: "修改视频",
  extend: "续写视频",
};

const REMOTE_LOCAL_ONLY_TOOLTIP = "高清原件位于原生成设备，可在此下载预览图";

const FALLBACK_PLANNING_STYLES: ReadonlyArray<{ id: string; name: string }> = [
  { id: "historic_restoration", name: "历史街区修缮" },
  { id: "commercial_vitality", name: "现代商业活力街区" },
  { id: "sponge_green_axis", name: "生态海绵绿轴" },
  { id: "industrial_creative", name: "工业遗产文创园" },
  { id: "hybrid_tod", name: "混合TOD社区" },
  { id: "winter_promenade", name: "寒地全季漫步街区" },
];

interface NoticeState {
  kind: "info" | "error";
  text: string;
  action?: { label: string; onClick: () => void };
}

interface ChainState {
  kind: NanoBananaEngineTab;
  interactionId: string;
  label: string;
}

function toSafeHttpUrl(raw?: string | null): string | null {
  if (!raw) return null;
  try {
    const parsed = new URL(raw.trim());
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.toString();
    }
  } catch {
    // ignore invalid URLs
  }
  return null;
}

interface InsufficientBalanceState {
  message: string;
  requiredYuan?: string;
  balanceYuan?: string;
  recharged: boolean;
  openedAtPaidSeq: number;
}

function parsePreholdYuan(text?: string | null): string | undefined {
  if (!text) return undefined;
  const m = /(?:预冻结|预扣|本次需|需要|需)\s*[¥￥]\s*([0-9]+(?:\.[0-9]+)?)/.exec(text);
  return m ? m[1] : undefined;
}

function parseBalanceYuan(text?: string | null): string | undefined {
  if (!text) return undefined;
  const m = /(?:当前余额|当前|余额)\s*[¥￥]\s*([0-9]+(?:\.[0-9]+)?)/.exec(text);
  return m ? m[1] : undefined;
}

function getVerifiedRelaySizes(model: NanoBananaImageModel | null | undefined): string[] {
  if (!model || model.available !== true) return [];
  const allowed = model.relay_allowed_sizes ?? [];
  return allowed.filter((sz) => parsePositiveYuan(model.relay_estimated_yuan?.[sz]) !== null);
}

function stillReceipt(turn: NanoBananaTurn) {
  const value: unknown = turn.charged_yuan;
  const raw = typeof value === "string" || typeof value === "number" ? String(value).trim() : "";
  if (/^(?:0|[1-9]\d{0,10})(?:\.\d{1,4})?$/.test(raw)) return "实扣 ¥" + raw;
  return turn.status === "pending" ? "费用待确认" : "未收到扣费回执，请核对账单";
}

export function NanoBananaStudio({
  tab,
  stageTarget,
  inspectorTarget,
  headerExtra,
}: StudioFeatureProps & { headerExtra?: ReactNode }) {
  const {
    activeStudio,
    navigateToStudio,
    activeProjectId,
    lockedTargetPlot,
    settingsOpen,
    setSettingsOpen,
    openUrbanDrawRecharge,
    refreshUrbanDrawState,
    urbanDrawSession,
    urbanDrawWallet,
    urbanDrawLastPaidAt,
    pendingStudioCapture,
    consumePendingStudioCapture,
    setPendingAtlasImage,
  } = useStudioStore();
  const [localEngineTab, setLocalEngineTab] = useState<NanoBananaEngineTab>(
    tab === "video" ? "video" : "image",
  );
  useEffect(() => {
    if (activeStudio === "nano-banana") {
      setLocalEngineTab(tab === "video" ? "video" : "image");
    }
  }, [activeStudio, tab]);
  const engineTab: NanoBananaEngineTab =
    activeStudio === "nano-banana" ? (tab === "video" ? "video" : "image") : localEngineTab;
  const switchEngineTab = useCallback(
    (next: NanoBananaEngineTab) => {
      setLocalEngineTab(next);
      if (activeStudio === "nano-banana") {
        navigateToStudio("nano-banana", next);
      }
    },
    [activeStudio, navigateToStudio],
  );

  const [catalog, setCatalog] = useState<NanoBananaCatalog | null>(null);
  const [sessions, setSessions] = useState<NanoBananaSession[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [sessionsOpen, setSessionsOpen] = useState(true);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");

  // Image engine state
  const [selectedModel, setSelectedModel] = useState("gemini-nano-banana-3");
  const [imageMode, setImageMode] = useState<ImageStudioMode>("generate");
  const [imageSize, setImageSize] = useState("1K");
  const [aspectRatio, setAspectRatio] = useState("16:9");
  const [background, setBackground] = useState<"auto" | "opaque" | "transparent">("auto");
  const [thinkingLevel, setThinkingLevel] = useState<"minimal" | "medium" | "high">("medium");
  const [enableSearchGrounding, setEnableSearchGrounding] = useState(false);
  const [layerCount, setLayerCount] = useState(4);
  const [siteViewPreset, setSiteViewPreset] = useState("birdseye_sw");
  const [siteControlMode, setSiteControlMode] = useState<SiteControlMode>("white_model");
  const [capturingSite, setCapturingSite] = useState(false);
  const [strictGisAnchor, setStrictGisAnchor] = useState(false);
  const [styleAnchor, setStyleAnchor] = useState<StyleAnchorRef | null>(null);

  // Video engine state (Omni 1.2 Flash)
  const [videoMode, setVideoMode] = useState<VideoStudioMode>("text_to_video");
  const [videoResolution, setVideoResolution] = useState<"360p" | "720p" | "1080p" | "4k">("360p");
  const [videoAspectRatio, setVideoAspectRatio] = useState<"16:9" | "9:16">("16:9");
  const [videoDuration, setVideoDuration] = useState(5);
  const [firstFrameSlot, setFirstFrameSlot] = useState<UploadedMediaItem | null>(null);
  const [lastFrameSlot, setLastFrameSlot] = useState<UploadedMediaItem | null>(null);

  // Shared composer state
  const [prompt, setPrompt] = useState("");
  const [autoTranslateImage, setAutoTranslateImage] = useState(false);
  const [autoTranslateVideo, setAutoTranslateVideo] = useState(true);
  const [translating, setTranslating] = useState(false);
  const [enhancing, setEnhancing] = useState(false);
  const [enhanceMenuOpen, setEnhanceMenuOpen] = useState(false);
  const [undoOriginalPrompt, setUndoOriginalPrompt] = useState<string | null>(null);
  const [attachments, setAttachments] = useState<UploadedMediaItem[]>([]);
  const [maskMedia, setMaskMedia] = useState<UploadedMediaItem | null>(null);
  const [sourceVideo, setSourceVideo] = useState<{
    path?: string;
    url?: string;
    uri?: string;
    label: string;
  } | null>(null);
  const [chainState, setChainState] = useState<ChainState | null>(null);

  // Modals & job state
  const [maskModalUrl, setMaskModalUrl] = useState<string | null>(null);
  const [svgModalUrl, setSvgModalUrl] = useState<string | null>(null);
  const [lightboxUrl, setLightboxUrl] = useState<string | null>(null);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [sendingAtlasTurnId, setSendingAtlasTurnId] = useState<string | null>(null);
  const submitLock = useRef(false);
  const observedJob = useRef<string | null>(null);
  const [jobProgress, setJobProgress] = useState(0);
  const [jobMessage, setJobMessage] = useState("");
  const [uploading, setUploading] = useState(false);
  const [notice, setNotice] = useState<NoticeState | null>(null);
  const [insufficientBalance, setInsufficientBalance] = useState<InsufficientBalanceState | null>(null);
  const [failedPreviewTurnIds, setFailedPreviewTurnIds] = useState<Set<string>>(() => new Set());

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const enhancePopoverRef = useRef<HTMLDivElement | null>(null);
  const feedEndRef = useRef<HTMLDivElement | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const pollTokenRef = useRef(0);
  const mountedRef = useRef(true);
  const cloudSyncSeqRef = useRef(0);
  const prevCloudAuthorizedRef = useRef<boolean | null>(null);
  const hasRemoteSessionsRef = useRef(false);
  const handoffSeq = useRef(0);
  useLayoutEffect(() => {
    handoffSeq.current++;
    setNotice(old => old?.text.startsWith("已送入「") ? null : old);
  }, [activeProjectId, lockedTargetPlot?.plot_id, lockedTargetPlot?.name]);
  const prevSettingsOpenRef = useRef(settingsOpen);

  const activeSession = useMemo(
    () => sessions.find((s) => s.id === activeSessionId) ?? null,
    [sessions, activeSessionId],
  );

  const activeModelObj = useMemo(
    () => catalog?.image_models.find((m) => m.id === selectedModel) ?? catalog?.image_models[0] ?? null,
    [catalog, selectedModel],
  );
  const isRelayImageSelectionUnavailable = useCallback(
    (model: NanoBananaImageModel | null | undefined, size: string): boolean => {
      if (!catalog?.is_relay) return false;
      if (!model || model.available !== true) return true;
      if (imageMode === "layer_decompose" && size === "8K") return true;
      const allowed = model.relay_allowed_sizes ?? [];
      if (!allowed.includes(size)) return true;
      if (parsePositiveYuan(model.relay_estimated_yuan?.[size]) === null) return true;
      return false;
    },
    [catalog?.is_relay, imageMode],
  );
  const relayImageUnavailable = Boolean(
    engineTab === "image" && isRelayImageSelectionUnavailable(activeModelObj, imageSize),
  );
  const getEligibleSizesFor = useCallback(
    (model: NanoBananaImageModel | null | undefined, mode: ImageStudioMode): string[] => {
      if (!model) return [];
      const baseSizes = catalog?.is_relay
        ? getVerifiedRelaySizes(model)
        : model.resolutions ?? [];
      return baseSizes.filter(
        (sz) =>
          !(mode === "upscale" && sz === "1K") &&
          !(mode === "svg_layering" && (sz === "4K" || sz === "8K")) &&
          !(mode === "layer_decompose" && catalog?.is_relay && sz === "8K"),
      );
    },
    [catalog?.is_relay],
  );
  const planningStyles = useMemo(
    () =>
      catalog?.planning_styles && catalog.planning_styles.length > 0
        ? catalog.planning_styles
        : FALLBACK_PLANNING_STYLES,
    [catalog?.planning_styles],
  );
  const hasGisAttachment = useMemo(
    () => attachments.some((a) => Boolean(a.project_id || a.control_mode || a.view_preset)),
    [attachments],
  );

  const maxVideoDur = videoMode === "first_last_frame" || videoMode === "extend" ? 10 : 15;
  const effectiveVideoDuration = Math.min(videoDuration, maxVideoDur);
  const activeChain = chainState?.kind === engineTab ? chainState : null;

  const showNotice = useCallback(
    (
      text: string,
      kind: "info" | "error" = "info",
      action?: { label: string; onClick: () => void },
    ) => {
      setNotice({ kind, text, action });
      if (kind === "info") {
        window.setTimeout(() => {
          setNotice((cur) => (cur?.text === text ? null : cur));
        }, action ? 6500 : 3600);
      }
    },
    [],
  );

  const whitePicker = useSiteWhiteModelPicker({
    activeProjectId,
    lockedTargetPlot,
    onCaptured: (item, scopeLabel) => {
      setImageMode("generate");
      setMaskMedia(null);
      setAttachments((prev) => [item, ...prev.filter((x) => x.path !== item.path)].slice(0, 14));
      setStrictGisAnchor(true);
      showNotice(`已载入「${scopeLabel}」GIS 白模底图，已开启体量透视锚定`);
    },
    onError: (msg) => showNotice(msg, "error"),
  });

  const handleDownload = useCallback(
    async (url: string, fallbackName?: string) => {
      try {
        await downloadMedia(url, fallbackName);
        showNotice("已开始下载");
      } catch (err) {
        showNotice(err instanceof Error ? err.message : "下载失败", "error");
      }
    },
    [showNotice]
  );

  // Canvas changes invalidate both visible drafts and callbacks still waiting on the sidecar.
  const selectedCanvas = useRef<string | null>(null);
  const draftRevision = useRef(0);
  const captureRevision = useRef(0);
  useLayoutEffect(() => {
    captureRevision.current += 1;
  }, [activeProjectId, siteViewPreset, siteControlMode, imageMode, engineTab]);

  const selectCanvas = useCallback((id: string | null, adoptFirst = false) => {
    const previous = selectedCanvas.current;
    if (previous === id) return;
    selectedCanvas.current = id;
    setActiveSessionId(id);
    // A first submission may create the initial canvas, including after an HTTP 402.
    if (adoptFirst && previous === null) return;
    draftRevision.current += 1;
    setPrompt("");
    setAttachments([]);
    setUndoOriginalPrompt(null);
    setInsufficientBalance(null);
    setNotice(null);
    setMaskModalUrl(null);
    setChainState(null);
    setMaskMedia(null);
    setSourceVideo(null);
    setFirstFrameSlot(null);
    setLastFrameSlot(null);
    setStrictGisAnchor(false);
    setEnhanceMenuOpen(false);
  }, []);

  const reconcileSessions = useCallback((list: NanoBananaSession[]) => {
    hasRemoteSessionsRef.current = list.some(
      (s) => s.cloud_synced === true || s.turns.some((t) => t.local_asset_available === false),
    );
    setSessions(list);
    setFailedPreviewTurnIds((prev) => (prev.size > 0 ? new Set() : prev));
    if (!list.some(s => s.id === selectedCanvas.current)) {
      selectCanvas(list[0]?.id ?? null, true);
    }
  }, [selectCanvas]);

  const refreshCatalog = useCallback(async () => {
    try {
      const catRes = await apiGet<NanoBananaCatalog>("/api/v1/nano-banana/catalog");
      if (!mountedRef.current) return;
      setCatalog(catRes);
      if (catRes.studio_default_model) {
        setSelectedModel((prev) => prev || catRes.studio_default_model);
      }
    } catch {
      // ignore background refresh error
    }
  }, []);

  const loadCatalogAndSessions = useCallback(async () => {
    try {
      const [catRes, sessRes] = await Promise.all([
        apiGet<NanoBananaCatalog>("/api/v1/nano-banana/catalog"),
        apiGet<{ sessions: NanoBananaSession[] }>("/api/v1/nano-banana/sessions"),
      ]);
      if (!mountedRef.current) return;
      setCatalog(catRes);
      if (catRes.studio_default_model) {
        setSelectedModel((prev) => prev || catRes.studio_default_model);
      }
      const list = Array.isArray(sessRes.sessions) ? sessRes.sessions : [];
      reconcileSessions(list);
    } catch (err: any) {
      if (mountedRef.current) {
        showNotice(err?.message || "加载画室配置失败", "error");
      }
    }
  }, [showNotice, reconcileSessions]);

  const refreshSessions = useCallback(async (silent = false) => {
    try {
      const data = await apiGet<{ sessions: NanoBananaSession[] }>("/api/v1/nano-banana/sessions");
      if (!mountedRef.current) return;
      const list = data.sessions || [];
      reconcileSessions(list);
    } catch {
      if (mountedRef.current && !silent) {
        showNotice("画室记录暂时无法刷新，请先检查任务状态，避免重复提交。", "error");
      }
    }
  }, [showNotice, reconcileSessions]);

  const syncCloudSessionsIfAuthorized = useCallback(
    async (projectId?: string) => {
      if (
        typeof getUrbanDrawChatSyncStatus !== "function" ||
        typeof pullUrbanDrawChatSync !== "function"
      ) {
        return;
      }
      const seq = ++cloudSyncSeqRef.current;
      const targetProjectId = projectId ?? useStudioStore.getState().activeProjectId;
      try {
        const status = await getUrbanDrawChatSyncStatus();
        if (
          !mountedRef.current ||
          cloudSyncSeqRef.current !== seq ||
          useStudioStore.getState().activeProjectId !== targetProjectId
        ) {
          return;
        }
        const isAuthorized = Boolean(status?.enabled && status?.authorized);
        const hadAuthorized = prevCloudAuthorizedRef.current === true;
        prevCloudAuthorizedRef.current = isAuthorized;

        if (!isAuthorized) {
          if (hadAuthorized || hasRemoteSessionsRef.current) {
            await refreshSessions(true);
          }
          return;
        }

        const pullRes = await pullUrbanDrawChatSync(targetProjectId || undefined);
        if (
          !mountedRef.current ||
          cloudSyncSeqRef.current !== seq ||
          useStudioStore.getState().activeProjectId !== targetProjectId
        ) {
          return;
        }
        if (pullRes?.status === "ok" || pullRes?.status === "skipped") {
          if (pullRes.status === "skipped") {
            prevCloudAuthorizedRef.current = false;
          }
          await refreshSessions(true);
        }
      } catch {
        // Non-blocking best-effort cloud pull; never disrupt local studio state
      }
    },
    [refreshSessions],
  );

  const walletSyncKey = `${urbanDrawSession?.connected ? "1" : "0"}|${urbanDrawWallet?.connected ? "1" : "0"}|${urbanDrawWallet?.chat_cloud_enabled ? "1" : "0"}|${urbanDrawWallet?.chat_sync_authorized ? "1" : "0"}|${urbanDrawWallet?.account_key || ""}`;

  useEffect(() => {
    mountedRef.current = true;
    void loadCatalogAndSessions();
    return () => {
      mountedRef.current = false;
      cloudSyncSeqRef.current += 1;
      pollTokenRef.current += 1;
      if (pollTimerRef.current !== null) {
        window.clearTimeout(pollTimerRef.current);
      }
    };
  }, [loadCatalogAndSessions]);

  // Non-blocking cloud chat pull on mount, project switch, wallet state change, or recharge;
  // reloads sessions immediately on disconnect so remote-only sessions clear right away.
  useEffect(() => {
    void syncCloudSessionsIfAuthorized(activeProjectId);
  }, [activeProjectId, walletSyncKey, urbanDrawLastPaidAt, syncCloudSessionsIfAuthorized]);

  // Refetch catalog when SettingsSheet closes so updated API key / gateway reflects immediately
  useEffect(() => {
    if (prevSettingsOpenRef.current && !settingsOpen) {
      void refreshCatalog();
      void Promise.resolve(refreshUrbanDrawState?.()).finally(() => {
        if (mountedRef.current) {
          void syncCloudSessionsIfAuthorized(useStudioStore.getState().activeProjectId);
        }
      });
    }
    prevSettingsOpenRef.current = settingsOpen;
  }, [settingsOpen, refreshCatalog, refreshUrbanDrawState, syncCloudSessionsIfAuthorized]);

  // After recharge completes, surface manual retry button — NEVER auto-resubmit paid generation calls
  useEffect(() => {
    setInsufficientBalance((prev) => {
      if (!prev || prev.recharged) return prev;
      if (urbanDrawLastPaidAt > prev.openedAtPaidSeq) {
        return { ...prev, recharged: true };
      }
      return prev;
    });
  }, [urbanDrawLastPaidAt]);

  const activeSessionAnchorKey = activeSession?.style_anchor
    ? `${activeSession.id}|${activeSession.style_anchor.turn_id}|${activeSession.style_anchor.image_path}|${activeSession.style_anchor.image_url}`
    : `${activeSession?.id ?? ""}|none`;

  useEffect(() => {
    setStyleAnchor(activeSession?.style_anchor ?? null);
  }, [activeSessionAnchorKey]);

  useEffect(() => {
    if (!enhanceMenuOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (enhancePopoverRef.current && !enhancePopoverRef.current.contains(e.target as Node)) {
        setEnhanceMenuOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setEnhanceMenuOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [enhanceMenuOpen]);

  // Consume 3D map WYSIWYG shutter captures handed off via studio store
  useEffect(() => {
    const matched = takePendingCaptureForProject(pendingStudioCapture, activeProjectId);
    if (!matched) return;
    const cap = consumePendingStudioCapture();
    if (!cap) return;
    switchEngineTab("image");
    setImageMode("generate");
    setMaskMedia(null);
    setAttachments((prev) => [cap.item, ...prev.filter((x) => x.path !== cap.item.path)].slice(0, 14));
    setStrictGisAnchor(cap.strictGisAnchor);
    showNotice(`已载入 3D 地图取景（${cap.cameraLabel}），已开启白模体量锁定`);
  }, [pendingStudioCapture, activeProjectId, consumePendingStudioCapture, switchEngineTab, showNotice]);

  useEffect(() => {
    setAttachments((items) => {
      const kept = items.filter((item) => !item.project_id || item.project_id === activeProjectId);
      if (!kept.some((item) => Boolean(item.project_id || item.control_mode || item.view_preset))) {
        setStrictGisAnchor(false);
      }
      return kept;
    });
    setMaskMedia(null);
  }, [activeProjectId]);

  useEffect(() => {
    if (!catalog?.is_relay || !activeModelObj || activeModelObj.available !== true) return;
    const eligible = getEligibleSizesFor(activeModelObj, imageMode);
    if (eligible.length > 0 && !eligible.includes(imageSize)) {
      setImageSize(eligible[0]);
    }
  }, [catalog?.is_relay, activeModelObj, imageSize, imageMode, getEligibleSizesFor]);

  const handleSelectModel = (modelId: string) => {
    const spec = catalog?.image_models.find((m) => m.id === modelId);
    if (catalog?.is_relay && (!spec || getVerifiedRelaySizes(spec).length === 0)) {
      showNotice("该模型当前费用核实中，暂不可用", "error");
      return;
    }
    setSelectedModel(modelId);
    if (!spec) return;
    const nextMode: ImageStudioMode =
      imageMode !== "generate" && !spec.capabilities.includes(imageMode)
        ? "generate"
        : imageMode;
    if (nextMode !== imageMode) {
      setImageMode(nextMode);
      if (nextMode !== "inpaint") setMaskMedia(null);
    }
    const validSizes = getEligibleSizesFor(spec, nextMode);
    if (validSizes.length > 0 && !validSizes.includes(imageSize)) {
      setImageSize(catalog?.is_relay ? validSizes[0] : validSizes[validSizes.length - 1]);
    }
    const preferredThink = spec.default_thinking_level || spec.default_thinking;
    if (preferredThink && spec.thinking_levels.includes(preferredThink)) {
      setThinkingLevel(preferredThink as "minimal" | "medium" | "high");
    }
  };

  const handleSelectImageMode = (mode: ImageStudioMode) => {
    if (catalog?.is_relay) {
      const eligible = getEligibleSizesFor(activeModelObj, mode);
      if (eligible.length === 0) {
        showNotice("当前模型暂不支持该模式对应的可用分辨率，费用核实中。", "error");
        return;
      }
      setImageMode(mode);
      if (mode !== "inpaint") {
        setMaskMedia(null);
      }
      if (!eligible.includes(imageSize)) {
        setImageSize(eligible[0]);
      }
      return;
    }
    setImageMode(mode);
    if (mode !== "inpaint") {
      setMaskMedia(null);
    }
    if (mode === "upscale" && imageSize === "1K") {
      setImageSize("2K");
    } else if (mode === "svg_layering" && (imageSize === "4K" || imageSize === "8K")) {
      setImageSize("1K");
    }
  };

  const handleSelectVideoMode = (mode: VideoStudioMode) => {
    setVideoMode(mode);
    if (mode === "first_last_frame" || mode === "extend") {
      setVideoDuration((d) => Math.min(d, 10));
    }
  };

  const handleCreateSession = async () => {
    try {
      const res = await apiPost<{ session: NanoBananaSession }>("/api/v1/nano-banana/sessions", {
        title: "新建画布",
      });
      setSessions((prev) => [res.session, ...prev]);
      selectCanvas(res.session.id);
    } catch (err: any) {
      showNotice(err?.message || "创建会话失败", "error");
    }
  };

  const handleCommitRename = async (sid: string) => {
    const clean = renameDraft.trim();
    setRenamingId(null);
    if (!clean) return;
    try {
      const res = await apiPatch<{ session: NanoBananaSession }>(
        `/api/v1/nano-banana/sessions/${sid}`,
        { title: clean },
      );
      setSessions((prev) => prev.map((s) => (s.id === sid ? res.session : s)));
    } catch (err: any) {
      showNotice(err?.message || "重命名失败", "error");
    }
  };

  const handleDeleteSession = async (sid: string) => {
    try {
      await apiDelete(`/api/v1/nano-banana/sessions/${sid}`);
      const nextList = sessions.filter((s) => s.id !== sid);
      setSessions(nextList);
      if (selectedCanvas.current === sid) selectCanvas(nextList[0]?.id ?? null);
    } catch (err: any) {
      showNotice(err?.message || "删除会话失败", "error");
    }
  };

  const uploadFiles = useCallback(
    async (files: FileList | File[]) => {
      const arr = Array.from(files);
      if (arr.length === 0 || uploading) return;
      const draft = draftRevision.current;
      // React state cannot reflect the previous file inside the same selection/drop/paste.
      let hasFirst = Boolean(firstFrameSlot) && arr.length === 1;
      setUploading(true);
      try {
        for (const f of arr) {
          const fd = new FormData();
          fd.append("file", f);
          const item = await apiUpload<UploadedMediaItem>("/api/v1/nano-banana/upload", fd);
          if (!mountedRef.current || draft !== draftRevision.current) return;
          if (item.kind === "video") {
            setChainState(null);
            setSourceVideo({ path: item.path, url: item.url, label: item.filename });
            if (engineTab !== "video") switchEngineTab("video");
            setVideoMode((prev) => (prev === "extend" ? "extend" : "edit"));
          } else if (engineTab === "video" && videoMode === "first_last_frame") {
            if (!hasFirst) {
              setFirstFrameSlot(item);
              hasFirst = true;
            } else {
              setLastFrameSlot(item);
            }
          } else {
            setAttachments((prev) => [...prev, item].slice(0, engineTab === "video" ? 6 : 14));
          }
        }
      } catch (err: any) {
        if (draft === draftRevision.current) showNotice(err?.message || "上传失败", "error");
      } finally {
        if (mountedRef.current) setUploading(false);
      }
    },
    [engineTab, videoMode, firstFrameSlot, uploading, switchEngineTab, showNotice],
  );

  const handleCaptureSiteBase = async () => {
    const draft = draftRevision.current;
    const capture = captureRevision.current;
    setCapturingSite(true);
    try {
      const controlMode = siteControlMode === "depth" ? "white_model" : siteControlMode;
      const item = await apiPost<UploadedMediaItem>("/api/v1/nano-banana/capture-site-base", {
        project_id: activeProjectId,
        scope: "all",
        view_preset: siteViewPreset,
        control_mode: controlMode,
        width: 2048,
        height: 1152,
      });
      if (!mountedRef.current || draft !== draftRevision.current) return;
      if (capture !== captureRevision.current ||
          !item.path || !item.url || item.project_id !== activeProjectId ||
          useStudioStore.getState().activeProjectId !== activeProjectId ||
          (controlMode !== "plan_white" && item.view_preset !== siteViewPreset) ||
          item.control_mode !== controlMode || item.scope !== "all") {
        throw new Error("工程或白模参数已变化，未添加旧底图，请重新截取。");
      }
      setMaskMedia(null);
      setAttachments((prev) => [item, ...prev.filter((p) =>
        p.project_id !== item.project_id || p.view_preset !== item.view_preset || p.control_mode !== item.control_mode
      )].slice(0, 14));
      setStrictGisAnchor(true);
      showNotice("已引入当前项目 GIS 白模，已开启体量透视锚定");
    } catch (err: any) {
      if (draft === draftRevision.current) showNotice(err?.message || "白模截取失败", "error");
    } finally {
      if (mountedRef.current) setCapturingSite(false);
    }
  };

  const handleEnhancePrompt = async (styleId?: string | null) => {
    const clean = prompt.trim();
    setEnhanceMenuOpen(false);
    const draft = draftRevision.current;
    const targetProjectId = activeProjectId;
    const originalPrompt = prompt;
    setEnhancing(true);
    try {
      const res = await apiPost<{
        status: string;
        enhanced_prompt: string;
        style_name?: string;
        plot_name?: string;
        constraints_applied?: string[];
      }>("/api/v1/nano-banana/enhance-prompt", {
        prompt: clean,
        style_id: styleId ?? null,
        plot_name: lockedTargetPlot?.name ?? null,
        plot_id: lockedTargetPlot?.plot_id ?? null,
      });
      if (
        !mountedRef.current ||
        draft !== draftRevision.current ||
        useStudioStore.getState().activeProjectId !== targetProjectId
      ) {
        return;
      }
      if (res?.enhanced_prompt) {
        setUndoOriginalPrompt(originalPrompt);
        setPrompt(res.enhanced_prompt);
        const constraints = Array.isArray(res.constraints_applied)
          ? res.constraints_applied.filter(Boolean)
          : [];
        showNotice(
          constraints.length > 0
            ? `已结合控规润色：${constraints.join(" · ")}`
            : res.style_name
              ? `已按「${res.style_name}」完成规划润色`
              : "已完成规划提示词润色",
        );
      } else {
        showNotice("未能生成润色结果，请重试", "error");
      }
    } catch (err: any) {
      if (
        mountedRef.current &&
        draft === draftRevision.current &&
        useStudioStore.getState().activeProjectId === targetProjectId
      ) {
        showNotice(err?.message || "规划润色失败", "error");
      }
    } finally {
      if (mountedRef.current) setEnhancing(false);
    }
  };

  const handleSetStyleAnchor = async (turn: NanoBananaTurn) => {
    if (turn.local_asset_available === false || !turn.image_path || !turn.image_url) return;
    const prev = styleAnchor;
    const next: StyleAnchorRef = {
      turn_id: turn.id,
      image_path: turn.image_path,
      image_url: turn.image_url,
      label: turn.prompt?.trim().slice(0, 18) || turn.id,
    };
    setStyleAnchor(next);
    if (activeSessionId) {
      const targetSid = activeSessionId;
      try {
        const res = await apiPatch<{ session?: NanoBananaSession }>(
          `/api/v1/nano-banana/sessions/${encodeURIComponent(targetSid)}`,
          { style_anchor: next },
        );
        if (mountedRef.current && res?.session) {
          setSessions((cur) => cur.map((s) => (s.id === targetSid ? res.session! : s)));
        }
      } catch (err: any) {
        if (mountedRef.current && selectedCanvas.current === targetSid) {
          setStyleAnchor(prev);
          showNotice(err?.message || "风格锚点同步画布失败", "error");
        }
        return;
      }
    }
    showNotice("已设为当前画布风格锚点，后续多视角生图将保持材质与光影一致");
  };

  const handleClearStyleAnchor = async () => {
    const prev = styleAnchor;
    setStyleAnchor(null);
    if (prev?.local_asset_available === false) return;
    if (activeSessionId) {
      const targetSid = activeSessionId;
      try {
        const res = await apiPatch<{ session?: NanoBananaSession }>(
          `/api/v1/nano-banana/sessions/${encodeURIComponent(targetSid)}`,
          { style_anchor: null },
        );
        if (mountedRef.current && res?.session) {
          setSessions((cur) => cur.map((s) => (s.id === targetSid ? res.session! : s)));
        }
      } catch (err: any) {
        if (mountedRef.current && selectedCanvas.current === targetSid) {
          setStyleAnchor(prev);
          showNotice(err?.message || "取消风格锚点同步失败", "error");
        }
      }
    }
  };

  const handleTranslateNow = async () => {
    const clean = prompt.trim();
    if (!clean) return;
    const draft = draftRevision.current;
    setTranslating(true);
    try {
      const res = await apiPost<{
        translated: boolean;
        original: string;
        english: string;
        warning?: string;
      }>("/api/v1/nano-banana/translate", {
        prompt: clean,
        media_type: engineTab,
      });
      if (!mountedRef.current || draft !== draftRevision.current) return;
      if (res.translated && res.english) {
        setUndoOriginalPrompt(res.original);
        setPrompt(res.english);
        showNotice("已实时翻译为英文");
      } else {
        showNotice(res.warning || "当前无需翻译或未配置文本模型");
      }
    } catch (err: any) {
      if (draft === draftRevision.current) showNotice(err?.message || "翻译失败", "error");
    } finally {
      if (mountedRef.current) setTranslating(false);
    }
  };

  const stopPolling = useCallback(() => {
    pollTokenRef.current += 1;
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    setActiveJobId(null);
  }, []);

  const startPollingJob = useCallback(
    (jobId: string, draft = draftRevision.current) => {
      if (pollTimerRef.current !== null) {
        window.clearTimeout(pollTimerRef.current);
        pollTimerRef.current = null;
      }
      const token = ++pollTokenRef.current;
      let consecutiveFailures = 0;

      observedJob.current = jobId;
      setActiveJobId(jobId);
      setJobProgress(8);
      setJobMessage("任务已提交…");

      const pollOnce = async () => {
        if (!mountedRef.current || pollTokenRef.current !== token) return;
        try {
          const raw = await apiGet<any>(`/api/v1/system/jobs/${jobId}`);
          if (!mountedRef.current || pollTokenRef.current !== token) return;
          consecutiveFailures = 0;
          const job = raw?.job && typeof raw.job === "object" ? raw.job : raw;
          setJobProgress(Number(job?.progress ?? 0));
          if (job?.message) setJobMessage(String(job.message));

          if (job?.status === "succeeded") {
            stopPolling();
            const resultSessionId = job.result?.session_id;
            await refreshSessions();
            if (!mountedRef.current) return;
            void refreshUrbanDrawState();
            if (draft !== draftRevision.current) return;
            if (resultSessionId) selectCanvas(resultSessionId, true);
            setMaskMedia(null);
            setInsufficientBalance(null);
            window.setTimeout(() => feedEndRef.current?.scrollIntoView({ behavior: "smooth" }), 80);
            return;
          }
          if (job?.status === "failed" || job?.status === "cancelled") {
            stopPolling();
            void refreshSessions();
            if (draft !== draftRevision.current) return;
            const errText = String(job.error || job.message || "生成失败");
            const errStatus = Number(job.error_status || 0);
            const errCode = String(job.error_code || "").toLowerCase();
            const errDetails =
              job.error_details && typeof job.error_details === "object"
                ? job.error_details
                : {};
            const is402 =
              job.status === "failed" &&
              (errStatus === 402 ||
                errCode === "insufficient_balance" ||
                errText.includes("余额不足") ||
                errText.toUpperCase().includes("INSUFFICIENT_BALANCE"));
            if (is402) {
              // Preserve prompt, attachments, masks, video slots, and settings intact
              setNotice(null);
              setInsufficientBalance({
                message: errText,
                requiredYuan:
                  (errDetails.required_prehold_yuan != null
                    ? String(errDetails.required_prehold_yuan)
                    : undefined) || parsePreholdYuan(errText),
                balanceYuan:
                  (errDetails.balance_yuan != null
                    ? String(errDetails.balance_yuan)
                    : undefined) || parseBalanceYuan(errText),
                recharged: false,
                openedAtPaidSeq: useStudioStore.getState().urbanDrawLastPaidAt,
              });
            } else {
              showNotice(
                job.category === "nano_banana"
                  ? job.status === "cancelled"
                    ? "已停止等待。已发出的请求可能计费，请核对账单。"
                    : errText + " 重试前请先核对账单。"
                  : job.status === "cancelled" ? "已取消生成" : errText,
                job.status === "cancelled" ? "info" : "error",
              );
            }
            return;
          }
        } catch (err: any) {
          if (!mountedRef.current || pollTokenRef.current !== token) return;
          consecutiveFailures += 1;
          const msg = String(err?.message || "");
          const fatal = /\b(401|403|404)\b/.test(msg) || consecutiveFailures >= 5;
          if (fatal) {
            stopPolling();
            void refreshSessions();
            showNotice("任务状态查询中断，未重新提交。请先检查原任务进度。", "error");
            return;
          }
        }
        if (mountedRef.current && pollTokenRef.current === token) {
          pollTimerRef.current = window.setTimeout(() => void pollOnce(), 1200);
        }
      };

      void pollOnce();
    },
    [showNotice, stopPolling, refreshUrbanDrawState, refreshSessions, selectCanvas],
  );

  const pendingJob = activeSession?.turns.find((turn) => turn.status === "pending" && turn.job_id)?.job_id;
  const busy = Boolean(activeJobId || pendingJob || submitting || capturingSite || whitePicker.capturing || uploading);

  useEffect(() => {
    // A renderer can reload without restarting the Python sidecar. Rejoin by GET only.
    if (pendingJob && !activeJobId && !submitting && observedJob.current !== pendingJob) {
      startPollingJob(pendingJob);
    }
  }, [pendingJob, activeJobId, submitting, startPollingJob]);

  const submitOnce = async (path: string, payload?: Record<string, unknown>) => {
    if (submitLock.current || busy) return;
    const draft = draftRevision.current;
    submitLock.current = true;
    setSubmitting(true);
    try {
      const body = payload ? {
        ...payload,
        request_id: crypto.randomUUID().replaceAll("-", ""),
      } : {};
      const result = await apiPost<{ job_id: string }>(path, body);
      if (!mountedRef.current) return;
      if (draft === draftRevision.current) setUndoOriginalPrompt(null);
      startPollingJob(result.job_id, draft);
    } catch (err) {
      void refreshSessions();
      if (draft === draftRevision.current) throw err;
    } finally {
      submitLock.current = false;
      if (mountedRef.current) setSubmitting(false);
    }
  };

  const recoverVideo = async (turn: NanoBananaTurn) => {
    if (!activeSessionId || busy) return;
    try {
      await submitOnce(
        `/api/v1/nano-banana/sessions/${encodeURIComponent(activeSessionId)}/turns/${encodeURIComponent(turn.id)}/recover`,
      );
    } catch (err) {
      showNotice(err instanceof Error ? err.message : "未能继续下载原视频", "error");
    }
  };

  const handleCancelJob = async () => {
    if (!activeJobId) return;
    const jid = activeJobId;
    try {
      await apiPost(`/api/v1/system/jobs/${jid}/cancel`, {});
    } catch {
      stopPolling();
      void refreshSessions();
      showNotice("无法确认任务已取消，请先检查原任务状态。", "error");
    }
  };

  const handleSubmit = async () => {
    if (busy || submitLock.current) return;
    if (attachments.some((a) => a.project_id && a.project_id !== useStudioStore.getState().activeProjectId)) {
      showNotice("工程已切换，请重新截取当前工程白模。", "error");
      return;
    }
    setNotice(null);
    setInsufficientBalance(null);

    if (engineTab === "image") {
      if (isRelayImageSelectionUnavailable(activeModelObj, imageSize)) {
        showNotice("当前生图费用核实中，暂未开放生图，请稍后刷新重试", "error");
        return;
      }
      if (imageMode === "segment" && !attachments.length) {
        showNotice("主体抠图需先附上一张原图", "error");
        return;
      }
      if (imageMode === "upscale" && attachments.length === 0) {
        showNotice("无损超分需先附上一张原图", "error");
        return;
      }
      if (imageMode === "inpaint" && (attachments.length === 0 || !maskMedia)) {
        showNotice("蒙版重绘需先附上原图并绘制蒙版", "error");
        return;
      }
      if (imageMode === "layer_decompose" && !prompt.trim() && attachments.length === 0) {
        showNotice("拆层导出需输入描述或附上参考图", "error");
        return;
      }
      if (imageMode !== "upscale" && imageMode !== "layer_decompose" && !prompt.trim()) {
        showNotice("请输入画面描述", "error");
        return;
      }
      const allowSearch = Boolean(
        enableSearchGrounding &&
          activeModelObj?.supports_search_grounding &&
          imageMode !== "svg_layering" &&
          imageMode !== "upscale",
      );
      try {
        await submitOnce("/api/v1/nano-banana/generate-image", {
          session_id: activeSessionId,
          prompt: prompt.trim(),
          model: selectedModel,
          studio_mode: imageMode,
          aspect_ratio: aspectRatio,
          image_size: imageSize,
          background: imageMode === "generate" ? background : undefined,
          thinking_level: activeModelObj?.thinking_levels.length ? thinkingLevel : undefined,
          enable_search_grounding: allowSearch,
          layer_count: layerCount,
          reference_paths: attachments.map((a) => a.path),
          mask_path: imageMode === "inpaint" ? maskMedia?.path : undefined,
          strict_gis_anchor: imageMode === "generate" ? strictGisAnchor : false,
          style_anchor_path:
            imageMode === "generate" && styleAnchor?.image_path
              ? styleAnchor.image_path
              : undefined,
          previous_interaction_id:
            !catalog?.is_relay && imageMode !== "svg_layering" && imageMode !== "upscale"
              ? activeChain?.interactionId
              : undefined,
          auto_translate_en: autoTranslateImage,
        });
      } catch (err: any) {
        const msg = String(err?.message || "提交生图任务失败");
        if (msg.includes("余额不足") || msg.toUpperCase().includes("INSUFFICIENT_BALANCE") || /\b402\b/.test(msg)) {
          setInsufficientBalance({
            message: msg,
            requiredYuan: parsePreholdYuan(msg),
            balanceYuan: parseBalanceYuan(msg),
            recharged: false,
            openedAtPaidSeq: useStudioStore.getState().urbanDrawLastPaidAt,
          });
        } else {
          showNotice(msg + " 如已发出请求，重试前请先核对账单。", "error");
        }
      }
      return;
    }

    // Video mode submit (strict per-mode payload isolation)
    if (!prompt.trim()) {
      showNotice("请输入视频画面描述", "error");
      return;
    }

    let videoRefPaths: string[] = [];
    if (videoMode === "first_last_frame") {
      if (!firstFrameSlot || !lastFrameSlot) {
        showNotice("首尾帧过渡需同时指定首帧与尾帧", "error");
        return;
      }
      videoRefPaths = [firstFrameSlot.path, lastFrameSlot.path];
    } else if (videoMode === "image_to_video") {
      if (attachments.length < 1) {
        showNotice("图生视频需先附 1 张参考图", "error");
        return;
      }
      videoRefPaths = [attachments[0].path];
    } else if (videoMode === "reference_to_video") {
      if (!attachments.length) {
        showNotice("多图参考需先附上至少一张参考图", "error");
        return;
      }
      videoRefPaths = attachments.slice(0, 6).map((a) => a.path);
    } else if (videoMode === "edit" || videoMode === "extend") {
      if (!activeChain?.interactionId && !sourceVideo) {
        showNotice("请先选中已有视频或上传 MP4 源视频", "error");
        return;
      }
      videoRefPaths = attachments.slice(0, 6).map((a) => a.path);
    }

    const usePrevId =
      (videoMode === "edit" || videoMode === "extend") ? activeChain?.interactionId : undefined;

    try {
      await submitOnce("/api/v1/nano-banana/generate-video", {
        session_id: activeSessionId,
        prompt: prompt.trim(),
        mode: videoMode,
        resolution: videoResolution,
        aspect_ratio: videoAspectRatio,
        duration_sec: effectiveVideoDuration,
        reference_paths: videoRefPaths,
        source_video_path:
          (videoMode === "edit" || videoMode === "extend") && !usePrevId
            ? sourceVideo?.path
            : undefined,
        source_video_uri:
          (videoMode === "edit" || videoMode === "extend") && !usePrevId
            ? sourceVideo?.uri
            : undefined,
        previous_interaction_id: usePrevId,
        auto_translate_en: autoTranslateVideo,
      });
    } catch (err: any) {
      const msg = String(err?.message || "提交视频任务失败");
      if (msg.includes("余额不足") || msg.toUpperCase().includes("INSUFFICIENT_BALANCE") || /\b402\b/.test(msg)) {
        setInsufficientBalance({
          message: msg,
          requiredYuan: parsePreholdYuan(msg),
          balanceYuan: parseBalanceYuan(msg),
          recharged: false,
          openedAtPaidSeq: useStudioStore.getState().urbanDrawLastPaidAt,
        });
      } else {
        showNotice(msg, "error");
      }
    }
  };

  // Quick actions from generated image cards
  const attachTurnImage = (turn: NanoBananaTurn): UploadedMediaItem | null => {
    if (turn.local_asset_available === false || !turn.image_path || !turn.image_url) return null;
    return {
      kind: "image",
      filename: `${turn.id}.png`,
      path: turn.image_path,
      url: turn.image_url,
      width: turn.width,
      height: turn.height,
      has_alpha: turn.has_alpha,
    };
  };

  const handleRefineTurn = (turn: NanoBananaTurn) => {
    if (turn.local_asset_available === false) return;
    const item = attachTurnImage(turn);
    if (!item) return;
    switchEngineTab("image");
    setImageMode("generate");
    setMaskMedia(null);
    setStrictGisAnchor(false);
    setAttachments([item]);
    if (turn.interaction_id && !catalog?.is_relay) {
      setChainState({
        kind: "image",
        interactionId: turn.interaction_id,
        label: `接续 ${turn.model_label || turn.model}`,
      });
    } else {
      setChainState(null);
    }
  };

  const handleOpenMaskForTurn = (turn: NanoBananaTurn) => {
    if (turn.local_asset_available === false) return;
    const item = attachTurnImage(turn);
    if (!item) return;
    const nb3 = catalog?.image_models.find((m) => m.id === "gemini-nano-banana-3") ?? null;
    if (catalog?.is_relay) {
      const eligible = getEligibleSizesFor(nb3, "inpaint");
      if (!nb3 || nb3.available !== true || eligible.length === 0) {
        showNotice("Nano Banana 3 当前费用核实中，暂不支持蒙版重绘。", "error");
        return;
      }
      if (!eligible.includes(imageSize)) {
        setImageSize(eligible[0]);
      }
    }
    switchEngineTab("image");
    setSelectedModel("gemini-nano-banana-3");
    setImageMode("inpaint");
    setMaskMedia(null);
    setChainState(null);
    setAttachments([item]);
    setMaskModalUrl(item.url);
  };

  const handleUpscaleTurn = (turn: NanoBananaTurn) => {
    if (turn.local_asset_available === false) return;
    const item = attachTurnImage(turn);
    if (!item) return;
    if (turn.image_size === "8K") {
      showNotice("该图像已是 8K 最高分辨率");
      return;
    }
    const preferred = turn.image_size === "2K" ? "4K" : turn.image_size === "4K" ? "8K" : "2K";
    let targetSize = preferred;
    if (catalog?.is_relay) {
      const nb3 = catalog.image_models.find((m) => m.id === "gemini-nano-banana-3") ?? null;
      const allowedUpscale = getEligibleSizesFor(nb3, "upscale").filter(
        (sz) => sz === "2K" || sz === "4K" || sz === "8K",
      );
      if (!nb3 || nb3.available !== true || allowedUpscale.length === 0) {
        showNotice("Nano Banana 3 当前暂无可用的超分分辨率，费用核实中。", "error");
        return;
      }
      targetSize = allowedUpscale.includes(preferred) ? preferred : allowedUpscale[0];
    }
    switchEngineTab("image");
    setSelectedModel("gemini-nano-banana-3");
    setImageMode("upscale");
    setMaskMedia(null);
    setChainState(null);
    setImageSize(targetSize);
    setAttachments([item]);
  };

  const handleDecomposeTurn = (turn: NanoBananaTurn) => {
    if (turn.local_asset_available === false) return;
    const item = attachTurnImage(turn);
    if (!item) return;
    let targetSize = imageSize;
    if (catalog?.is_relay) {
      const nb3 = catalog.image_models.find((m) => m.id === "gemini-nano-banana-3") ?? null;
      const eligible = getEligibleSizesFor(nb3, "layer_decompose").filter((sz) => sz !== "8K");
      if (!nb3 || nb3.available !== true || eligible.length === 0) {
        showNotice("Nano Banana 3 当前费用核实中，暂不支持拆层导出。", "error");
        return;
      }
      if (!eligible.includes(targetSize)) {
        targetSize = eligible.includes("4K") && imageSize === "8K" ? "4K" : eligible[eligible.length - 1];
      }
    } else if (targetSize === "8K") {
      targetSize = "4K";
    }
    switchEngineTab("image");
    setSelectedModel("gemini-nano-banana-3");
    setImageMode("layer_decompose");
    setMaskMedia(null);
    setChainState(null);
    setImageSize(targetSize);
    setAttachments([item]);
    showNotice("已载入图像至拆层导出模式，可直接点击「生成图像」拆分为背景与前景图层");
  };

  const handleBeforeAfterVideoTurn = (turn: NanoBananaTurn) => {
    if (turn.local_asset_available === false) return;
    if (turn.project_id && turn.project_id !== activeProjectId) {
      showNotice("请切回原工程再生成现状→方案视频", "error");
      return;
    }
    const lastItem = attachTurnImage(turn);
    if (!lastItem || !turn.source_before_path || !turn.source_before_url) return;
    const firstItem: UploadedMediaItem = {
      kind: "image",
      filename: "before.png",
      path: turn.source_before_path,
      url: turn.source_before_url,
    };
    if (prompt.trim()) {
      setUndoOriginalPrompt(prompt);
    }
    switchEngineTab("video");
    setChainState(null);
    setSourceVideo(null);
    setVideoMode("first_last_frame");
    setVideoResolution("360p");
    setVideoDuration(5);
    setFirstFrameSlot(firstItem);
    setLastFrameSlot(lastItem);
    setPrompt("平稳推进镜头，从现状街区平滑过渡焕新为改造后的品质公共空间，自然光线渐变，柔和城市环境音");
    showNotice("已填充现状→方案首尾帧与 5s 360p 试镜参数，可直接点击「生成视频」");
  };

  const handleImageToVideo = (turn: NanoBananaTurn, role: "i2v" | "first" | "last") => {
    if (turn.local_asset_available === false) return;
    const item = attachTurnImage(turn);
    if (!item) return;
    switchEngineTab("video");
    setChainState(null);
    setSourceVideo(null);
    if (role === "i2v") {
      setVideoMode("image_to_video");
      setAttachments([item]);
    } else if (role === "first") {
      setVideoMode("first_last_frame");
      setVideoDuration((d) => Math.min(d, 10));
      setFirstFrameSlot(item);
    } else {
      setVideoMode("first_last_frame");
      setVideoDuration((d) => Math.min(d, 10));
      setLastFrameSlot(item);
    }
  };

  const handleSendToStage10 = async (turn: NanoBananaTurn) => {
    if (turn.local_asset_available === false || !turn.image_path) return;
    const plotId = String(lockedTargetPlot?.plot_id ?? "").trim();
    const plotName = lockedTargetPlot?.name?.trim();
    if (!activeProjectId || !plotId || !plotName) {
      showNotice("请先在当前工程锁定目标地块，再送至卷帘。", "error");
      return;
    }
    const sendPair = Boolean(turn.source_before_url);
    const seq = ++handoffSeq.current;
    const current = () => {
      const live = useStudioStore.getState();
      return mountedRef.current && handoffSeq.current === seq && live.activeProjectId === activeProjectId &&
        String(live.lockedTargetPlot?.plot_id ?? "").trim() === plotId && live.lockedTargetPlot?.name?.trim() === plotName;
    };
    if (!current()) return;
    try {
      const receipt = await apiPost("/api/v1/nano-banana/send-to-stage10", {
        image_path: turn.image_path,
        turn_id: turn.id,
        allow_legacy_import: !turn.project_id,
        project_id: activeProjectId,
        plot_id: plotId,
        plot_name: plotName,
        slot: "after",
        send_pair: sendPair,
      });
      if (!current()) return;
      const pair = receipt?.before_after;
      const afterUrl = receipt?.after_image_url || receipt?.image_url;
      const validSlot = receipt?.slot === "after" || (sendPair && receipt?.slot === "pair");
      const pairedSynced = sendPair && Boolean(receipt?.before_image_url);
      const validBefore = !receipt?.before_image_url || pair?.before_image_url === receipt.before_image_url;
      if (receipt?.status !== "ok" || !validSlot || !afterUrl || !validBefore ||
          pair?.status !== "ok" || pair.origin !== "project" || pair.project_id !== activeProjectId ||
          String(pair.plot_id ?? "") !== plotId || pair.plot_name !== plotName || pair.after_image_url !== afterUrl)
        throw new Error("未能核对工程、地块或图片，请刷新后重试。");
      showNotice(
        pairedSynced
          ? `已将「${plotName}」改造前后对比同步至卷帘`
          : sendPair
            ? `已将方案图送入「${plotName}」卷帘对比（未附带原底图）`
            : `已送入「${plotName}」卷帘对比`,
        "info",
        {
          label: "前往卷帘对比",
          onClick: () => {
            setNotice(null);
            navigateToStudio("studio", "detail");
          },
        },
      );
    } catch (err: any) {
      if (current()) showNotice(err?.message || "发送失败", "error");
    }
  };

  const handleSendToAtlas = async (turn: NanoBananaTurn) => {
    if (turn.local_asset_available === false || !turn.image_path) return;
    if (!activeProjectId) {
      showNotice("请先选择当前工程，再送入 A3 展板。", "error");
      return;
    }
    const seq = ++handoffSeq.current;
    const targetProjectId = activeProjectId;
    setSendingAtlasTurnId(turn.id);
    try {
      const res = await apiPost<{
        status: string;
        project_id: string;
        output_path: string;
        image_url: string;
      }>("/api/v1/nano-banana/send-to-atlas", {
        image_path: turn.image_path,
        turn_id: turn.id,
        project_id: targetProjectId,
        allow_legacy_import: !turn.project_id,
      });
      if (
        !mountedRef.current ||
        handoffSeq.current !== seq ||
        useStudioStore.getState().activeProjectId !== targetProjectId
      ) {
        return;
      }
      if (res?.status !== "ok" || !res.output_path || res.project_id !== targetProjectId) {
        throw new Error("未能核对工程或展板底图，请刷新后重试。");
      }
      setPendingAtlasImage({
        projectId: targetProjectId,
        path: res.output_path,
        imageUrl: res.image_url,
        label: turn.prompt?.trim().slice(0, 24) || turn.id,
      });
      navigateToStudio("delivery", "atlas");
    } catch (err: any) {
      if (mountedRef.current && handoffSeq.current === seq) {
        showNotice(err?.message || "送入 A3 展板失败", "error");
      }
    } finally {
      if (mountedRef.current) {
        setSendingAtlasTurnId((cur) => (cur === turn.id ? null : cur));
      }
    }
  };

  const handleChainVideoTurn = (turn: NanoBananaTurn, mode: "edit" | "extend") => {
    switchEngineTab("video");
    setVideoMode(mode);
    if (mode === "extend") setVideoDuration((d) => Math.min(d, 10));
    if (turn.interaction_id) {
      setChainState({
        kind: "video",
        interactionId: turn.interaction_id,
        label: `${mode === "edit" ? "修改" : "续写"} ${turn.resolution} · ${turn.duration_sec}s`,
      });
      setSourceVideo(null);
    } else {
      setChainState(null);
      setSourceVideo({
        path: turn.video_path,
        url: turn.video_url,
        uri: turn.video_uri,
        label: `${turn.id}.mp4`,
      });
    }
  };

  const handleOpenExternal = (e: React.MouseEvent, safeUrl: string) => {
    if (window.udDesktop?.openExternalUrl) {
      e.preventDefault();
      void window.udDesktop.openExternalUrl(safeUrl);
    }
  };

  // Live cost summary pill for composer
  const composerCostText = useMemo(() => {
    if (catalog?.is_relay) {
      if (engineTab === "video") {
        const total5s = parsePositiveYuan(catalog.video_model.relay_estimated_yuan?.[videoResolution]);
        if (total5s !== null) {
          const estRmb = (total5s / 5) * effectiveVideoDuration;
          return `参考约 ¥${estRmb.toFixed(2)} · 以实际账单为准`;
        }
        return "以账单实扣为准";
      }
      if (isRelayImageSelectionUnavailable(activeModelObj, imageSize)) {
        return "当前生图费用核实中，暂不可用";
      }
      const thinkEst = resolveImageThinkingEstimate({
        model: activeModelObj,
        imageSize,
        thinkingLevel,
        background,
        imageMode,
      });
      if (thinkEst) {
        return thinkEst.isLayerDecomposeProtection
          ? `参考约 ¥${thinkEst.estimatedYuan} · 预冻 ¥${thinkEst.preholdYuan}（高思考+自动背景 6× 保护）`
          : `参考约 ¥${thinkEst.estimatedYuan} · 预冻 ¥${thinkEst.preholdYuan}（多退少补）`;
      }
      const est = activeModelObj?.relay_estimated_yuan?.[imageSize];
      return parsePositiveYuan(est) !== null
        ? `参考约 ¥${est} · 以实际账单为准`
        : "费用核实中，暂不可用";
    }
    const fx = catalog?.usd_to_cny_ref ?? 7.25;
    if (engineTab === "video") {
      const rate = catalog?.video_model.pricing_usd_per_sec[videoResolution] ?? 0.0232;
      const usd = rate * effectiveVideoDuration;
      return `约 $${usd.toFixed(2)} · ¥${(usd * fx).toFixed(2)}`;
    }
    return catalog?.configured === false ? "尚未连接生图服务" : "暂无可靠总价 · 以实际账单为准";
  }, [catalog, engineTab, effectiveVideoDuration, videoResolution, activeModelObj, imageSize, thinkingLevel, background, imageMode, isRelayImageSelectionUnavailable]);

  const turns = activeSession?.turns ?? [];
  const autoTranslate = engineTab === "video" ? autoTranslateVideo : autoTranslateImage;
  const setAutoTranslate = engineTab === "video" ? setAutoTranslateVideo : setAutoTranslateImage;

  const showMaskChip = engineTab === "image" && imageMode === "inpaint" && Boolean(maskMedia);
  const showStyleAnchorChip =
    engineTab === "image" && imageMode === "generate" && Boolean(styleAnchor);
  const showSourceVideoChip =
    engineTab === "video" && (videoMode === "edit" || videoMode === "extend") && Boolean(sourceVideo);
  const showFirstLastChips =
    engineTab === "video" && videoMode === "first_last_frame" && Boolean(firstFrameSlot || lastFrameSlot);
  const showRegularAttachments =
    !(engineTab === "video" && (videoMode === "text_to_video" || videoMode === "first_last_frame")) &&
    attachments.length > 0;
  const hasComposerChips = Boolean(
    activeChain ||
      showMaskChip ||
      showStyleAnchorChip ||
      showSourceVideoChip ||
      showFirstLastChips ||
      showRegularAttachments,
  );

  const inspectorNode = (
    <NanoBananaInspector
      engineTab={engineTab}
      catalog={catalog}
      selectedModel={selectedModel}
      onSelectModel={handleSelectModel}
      imageMode={imageMode}
      onSelectImageMode={handleSelectImageMode}
      imageSize={imageSize}
      onSelectImageSize={setImageSize}
      aspectRatio={aspectRatio}
      onSelectAspectRatio={setAspectRatio}
      background={background}
      onSelectBackground={setBackground}
      thinkingLevel={thinkingLevel}
      onSelectThinkingLevel={setThinkingLevel}
      enableSearchGrounding={enableSearchGrounding}
      onToggleSearchGrounding={setEnableSearchGrounding}
      layerCount={layerCount}
      onChangeLayerCount={setLayerCount}
      siteViewPreset={siteViewPreset}
      onChangeSiteViewPreset={setSiteViewPreset}
      siteControlMode={siteControlMode}
      onChangeSiteControlMode={setSiteControlMode}
      capturingSite={capturingSite || whitePicker.capturing}
      onCaptureSiteBase={() => void handleCaptureSiteBase()}
      onOpenWhiteModelPicker={() => whitePicker.setOpen(true)}
      strictGisAnchor={strictGisAnchor}
      onToggleStrictGisAnchor={setStrictGisAnchor}
      hasGisAttachment={hasGisAttachment}
      activeBaseScopeLabel={whitePicker.activeBaseScopeLabel}
      videoMode={videoMode}
      onSelectVideoMode={handleSelectVideoMode}
      videoResolution={videoResolution}
      onSelectVideoResolution={setVideoResolution}
      videoAspectRatio={videoAspectRatio}
      onSelectVideoAspectRatio={setVideoAspectRatio}
      videoDuration={effectiveVideoDuration}
      onChangeVideoDuration={setVideoDuration}
    />
  );

  const stageNode = (
    <div
      className="flex h-full min-h-0 overflow-hidden text-[var(--label-primary)]"
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        if (e.dataTransfer.files?.length) {
          void uploadFiles(e.dataTransfer.files);
        }
      }}
    >
      {/* Left collapsible session drawer */}
      {sessionsOpen && (
        <aside className="flex w-52 shrink-0 flex-col border-r border-[var(--sep-hairline)] bg-black/[0.015]">
          <div className="flex items-center justify-between border-b border-[var(--sep-hairline)] px-3 py-2.5">
            <span className="text-xs font-semibold text-[var(--label-secondary)]">画布历史</span>
            <button
              type="button"
              onClick={() => void handleCreateSession()}
              title="新建画布"
              className="inline-flex h-6 items-center gap-1 rounded-md px-2 text-xs font-medium text-[var(--accent)] hover:bg-[var(--accent-tint)]"
            >
              <Plus size={13} /> 新建
            </button>
          </div>
          <div className="flex-1 space-y-1 overflow-auto p-2">
            {sessions.length === 0 ? (
              <div className="px-2 py-4 text-center text-xs text-[var(--label-tertiary)]">
                暂无会话
              </div>
            ) : (
              sessions.map((s) => {
                const active = s.id === activeSessionId;
                const hasAnyLocalTurn = s.turns.some((t) => t.local_asset_available !== false);
                const isRemoteOnlySession = Boolean(
                  s.cloud_synced &&
                    (s.turns.length > 0 ? !hasAnyLocalTurn : s.local_asset_available === false),
                );
                return (
                  <div
                    key={s.id}
                    className={`group flex items-center gap-1 rounded-lg px-2 py-1.5 text-xs ${
                      active
                        ? "bg-[var(--accent-tint)] text-[var(--accent)] font-medium"
                        : "hover:bg-black/[0.04]"
                    }`}
                  >
                    {renamingId === s.id ? (
                      <input
                        autoFocus
                        value={renameDraft}
                        onChange={(e) => setRenameDraft(e.target.value)}
                        onBlur={() => void handleCommitRename(s.id)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") void handleCommitRename(s.id);
                          if (e.key === "Escape") setRenamingId(null);
                        }}
                        className="w-full rounded bg-white px-1.5 py-0.5 text-xs text-[var(--label-primary)] outline-1 outline-[var(--accent)]"
                      />
                    ) : (
                      <>
                        <button
                          type="button"
                          onClick={() => selectCanvas(s.id)}
                          className="min-w-0 flex-1 truncate text-left"
                        >
                          {s.title}
                        </button>
                        {isRemoteOnlySession && (
                          <span
                            data-testid={`nb-session-cloud-badge-${s.id}`}
                            title="云端同步画布（高清原件位于原设备）"
                            className="inline-flex shrink-0 items-center gap-0.5 rounded bg-black/[0.06] px-1 py-0.5 text-[9.5px] font-medium text-[var(--label-secondary)]"
                          >
                            <Cloud size={10} />
                            <span>云端</span>
                          </span>
                        )}
                        <span className="text-[10px] text-[var(--label-tertiary)] ud-tabular">
                          {s.turns.length}
                        </span>
                        {!isRemoteOnlySession && (
                          <button
                            type="button"
                            title="重命名"
                            onClick={() => {
                              setRenamingId(s.id);
                              setRenameDraft(s.title);
                            }}
                            className="hidden rounded p-0.5 text-[var(--label-secondary)] hover:bg-black/10 group-hover:inline-flex"
                          >
                            <Pencil size={11} />
                          </button>
                        )}
                        <button
                          type="button"
                          title="删除"
                          onClick={() => void handleDeleteSession(s.id)}
                          className="hidden rounded p-0.5 text-[var(--label-secondary)] hover:bg-[#FF3B30]/15 hover:text-[#FF3B30] group-hover:inline-flex"
                        >
                          <Trash2 size={11} />
                        </button>
                      </>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </aside>
      )}

      {/* Main studio column */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Compact top header */}
        <div className="flex flex-nowrap items-center gap-2 border-b border-[var(--sep-hairline)] px-3.5 py-2">
          <button
            type="button"
            onClick={() => setSessionsOpen((v) => !v)}
            title={sessionsOpen ? "收起会话栏" : "展开会话栏"}
            className="shrink-0 rounded-lg p-1.5 text-[var(--label-secondary)] hover:bg-black/5"
          >
            <PanelLeft size={15} />
          </button>

          <div className="inline-flex shrink-0 rounded-xl bg-black/[0.05] p-0.5 text-xs">
            <button
              type="button"
              data-testid="nb-tab-image"
              onClick={() => switchEngineTab("image")}
              className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 py-1 font-medium transition-colors ${
                engineTab === "image"
                  ? "bg-white text-[var(--accent)] shadow-xs"
                  : "text-[var(--label-secondary)] hover:text-[var(--label-primary)]"
              }`}
            >
              <Sparkles size={13} /> 静帧生图
            </button>
            <button
              type="button"
              data-testid="nb-tab-video"
              onClick={() => switchEngineTab("video")}
              className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 py-1 font-medium transition-colors ${
                engineTab === "video"
                  ? "bg-white text-[var(--accent)] shadow-xs"
                  : "text-[var(--label-secondary)] hover:text-[var(--label-primary)]"
              }`}
            >
              <Film size={13} /> 动态视频
            </button>
          </div>

          {(() => {
            const headerStatus =
              engineTab === "image"
                ? `${activeModelObj?.id === selectedModel ? activeModelObj.short_label : selectedModel} · ${IMAGE_MODE_LABELS[imageMode] ?? imageMode} · ${imageSize}`
                : `Omni 1.2 Flash · ${VIDEO_MODE_LABELS[videoMode] ?? videoMode} · ${videoResolution} ${effectiveVideoDuration}s`;
            return (
              <span
                title={headerStatus}
                className="min-w-0 truncate rounded-full bg-black/[0.04] px-2.5 py-1 text-[11px] text-[var(--label-secondary)]"
              >
                {headerStatus}
              </span>
            );
          })()}

          <div className="ml-auto flex shrink-0 items-center gap-1.5 whitespace-nowrap text-xs">
            {headerExtra}
            {catalog && (
              <span
                className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-1 text-[11px] font-medium ${
                  catalog.configured
                    ? "bg-[#34C759]/12 text-[#1e8e3e]"
                    : "bg-[#FF9500]/15 text-[#b25000]"
                }`}
              >
                <span
                  className={`size-1.5 shrink-0 rounded-full ${
                    catalog.configured ? "bg-[#34C759]" : "bg-[#FF9500]"
                  }`}
                />
                {catalog.configured ? catalog.gateway_label : "未配置 Key"}
              </span>
            )}
            <AppleButton
              variant="secondary"
              size="sm"
              className="shrink-0 whitespace-nowrap"
              onClick={() => setSettingsOpen(true)}
            >
              <Settings size={13} />
              <span>密钥设置</span>
            </AppleButton>
          </div>
        </div>

        {/* Insufficient Balance (402) Banner — preserves prompt/refs/settings, manual retry ONLY */}
        {insufficientBalance && (
          <div
            data-testid="nb-insufficient-balance-banner"
            role="alert"
            className={`flex flex-wrap items-center justify-between gap-2.5 border-b px-4 py-2 text-xs ${
              insufficientBalance.recharged
                ? "border-[#248A3D]/20 bg-[#34C759]/12 text-[#1e8e3e]"
                : "border-[#FF9500]/25 bg-[#FF9500]/12 text-[#9a4700]"
            }`}
          >
            <div className="min-w-0 flex-1">
              <div className="font-semibold">
                {insufficientBalance.recharged
                  ? "余额已到账，当前提示词、参考图与参数均已保留"
                  : insufficientBalance.message}
              </div>
              <div className="mt-0.5 text-[11px] opacity-90 ud-tabular">
                {insufficientBalance.recharged
                  ? "系统不会自动重发计费请求，请手动点击右侧按钮重新生成。"
                  : [
                      insufficientBalance.requiredYuan
                        ? `本次预冻结需 ¥${insufficientBalance.requiredYuan}`
                        : null,
                      insufficientBalance.balanceYuan
                        ? `当前余额 ¥${insufficientBalance.balanceYuan}`
                        : null,
                      "提示词、参考图与参数均已保留",
                    ]
                      .filter(Boolean)
                      .join(" · ")}
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              {insufficientBalance.recharged ? (
                <AppleButton
                  variant="prominent"
                  size="sm"
                  data-testid="nb-manual-retry-after-recharge-btn"
                  disabled={busy}
                  onClick={() => {
                    setInsufficientBalance(null);
                    void handleSubmit();
                  }}
                >
                  <Sparkles size={12} />
                  <span>余额已到账，点击重新生成</span>
                </AppleButton>
              ) : (
                <AppleButton
                  variant="prominent"
                  size="sm"
                  data-testid="nb-open-recharge-btn"
                  onClick={() => {
                    const suggested = insufficientBalance.requiredYuan
                      ? Number(insufficientBalance.requiredYuan)
                      : null;
                    openUrbanDrawRecharge(suggested);
                  }}
                >
                  <Wallet size={12} />
                  <span>去充值</span>
                </AppleButton>
              )}
              <button
                type="button"
                onClick={() => setInsufficientBalance(null)}
                aria-label="关闭余额不足提示"
                className="opacity-80 hover:opacity-100"
              >
                <X size={13} />
              </button>
            </div>
          </div>
        )}

        {/* Strict image cost policy unavailable banner */}
        {relayImageUnavailable && (
          <div
            data-testid="nb-relay-image-unavailable-banner"
            role="status"
            className="flex items-center justify-between gap-2 border-b border-[#FF9500]/25 bg-[#FF9500]/10 px-4 py-1.5 text-xs text-[#9a4700]"
          >
            <span>当前生图费用核实中，暂未开放生图，请稍后刷新重试</span>
            <button
              type="button"
              onClick={() => void refreshCatalog()}
              className="shrink-0 font-medium underline hover:opacity-80"
            >
              刷新状态
            </button>
          </div>
        )}

        {/* Notice banner */}
        {notice && (
          <div
            className={`flex items-center justify-between gap-2 px-4 py-1.5 text-xs ${
              notice.kind === "error"
                ? "bg-[#FF3B30]/10 text-[#c92a22]"
                : "bg-[var(--accent-tint)] text-[var(--accent)]"
            }`}
          >
            <span className="min-w-0 truncate">{notice.text}</span>
            <div className="flex shrink-0 items-center gap-2">
              {notice.action && (
                <button
                  type="button"
                  onClick={notice.action.onClick}
                  className="rounded-md bg-[var(--accent)] px-2 py-0.5 text-[11px] font-medium text-white hover:opacity-90"
                >
                  {notice.action.label}
                </button>
              )}
              <button type="button" onClick={() => setNotice(null)} aria-label="关闭提示">
                <X size={13} />
              </button>
            </div>
          </div>
        )}

        {/* Feed area */}
        <div className="min-h-0 flex-1 overflow-auto px-4 py-4">
          {turns.length === 0 ? (
            <div className="flex h-full min-h-[240px] flex-col items-center justify-center text-center">
              <div className="mb-3 flex size-11 items-center justify-center rounded-2xl bg-[var(--accent-tint)] text-[var(--accent)]">
                {engineTab === "image" ? <Sparkles size={20} /> : <Film size={20} />}
              </div>
              <div className="text-sm font-semibold">
                {engineTab === "image" ? "Nano Banana 画室" : "Omni 1.2 Flash 视频工作台"}
              </div>
              <div className="mt-1 text-xs text-[var(--label-secondary)]">
                {engineTab === "image"
                  ? "支持 1K–8K、蒙版重绘、透明抠图、无损超分、矢量 SVG 与拆层导出"
                  : "支持 360p–4K、3–15s 原生音效视频、首尾帧过渡与多轮修改续写"}
              </div>
            </div>
          ) : (
            <div className="mx-auto max-w-4xl space-y-5">
              {turns.map((turn) => {
                const isRemoteOnlyTurn = turn.local_asset_available === false;
                const isRemotePreviewExpired =
                  turn.kind === "image" &&
                  isRemoteOnlyTurn &&
                  turn.status !== "pending" &&
                  turn.status !== "failed" &&
                  turn.status !== "interrupted" &&
                  (!turn.image_url || failedPreviewTurnIds.has(turn.id));
                const showImageOutput =
                  turn.kind === "image" &&
                  Boolean(turn.image_url) &&
                  !isRemotePreviewExpired;
                const safeCitations = (turn.citations ?? [])
                  .map((c) => {
                    const safe = toSafeHttpUrl(c.url);
                    return safe ? { title: c.title || safe, url: safe } : null;
                  })
                  .filter((x): x is { title: string; url: string } => Boolean(x));

                return (
                  <article
                    key={turn.id}
                    className="overflow-hidden rounded-2xl border border-[var(--sep-hairline)] bg-white/75 p-3.5 shadow-xs dark:bg-white/[0.03]"
                  >
                    {/* Prompt & metadata header */}
                    <div className="mb-2.5 flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--label-secondary)]">
                      <span className="rounded-md bg-[var(--accent-tint)] px-2 py-0.5 font-medium text-[var(--accent)]">
                        {turn.kind === "video"
                          ? VIDEO_MODE_LABELS[turn.mode] ?? turn.mode
                          : IMAGE_MODE_LABELS[turn.mode] ?? turn.mode}
                      </span>
                      <span>{turn.model_label || turn.model}</span>
                      {turn.kind === "image" ? (
                        <span className="ud-tabular">
                          {turn.image_size}{turn.width && turn.height ? ` · ${turn.width}×${turn.height}` : ""}
                        </span>
                      ) : (
                        <span className="ud-tabular">
                          {turn.resolution} · {turn.duration_sec}s · {turn.aspect_ratio}
                        </span>
                      )}
                      {turn.has_alpha && (
                        <span className="rounded bg-black/[0.06] px-1.5 py-0.5">RGBA</span>
                      )}
                      {turn.style_anchor_url && (
                        <span className="rounded bg-black/[0.06] px-1.5 py-0.5">风格锚定</span>
                      )}
                      {isRemoteOnlyTurn && (
                        <span
                          data-testid={`nb-turn-cloud-preview-badge-${turn.id}`}
                          className="inline-flex items-center gap-1 rounded bg-black/[0.06] px-1.5 py-0.5 text-[10.5px] text-[var(--label-secondary)]"
                        >
                          <Cloud size={11} />
                          <span>云端预览 · 高清原件位于原设备</span>
                        </span>
                      )}
                      {turn.kind === "image" ? (
                        <span className="ml-auto text-[var(--label-primary)] ud-tabular">
                          {stillReceipt(turn)}
                        </span>
                      ) : turn.charged_yuan ? (
                        <span className="ml-auto font-medium text-[var(--label-primary)] ud-tabular">
                          实扣 ¥{turn.charged_yuan}
                          {turn.balance_yuan ? ` · 余额 ¥${turn.balance_yuan}` : ""}
                        </span>
                      ) : catalog?.is_relay ? (
                        <span className="ml-auto text-[var(--label-primary)] ud-tabular">
                          {turn.status === "pending" ? "费用待确认" : "未收到扣费回执，请核对账单"}
                        </span>
                      ) : turn.cost_estimate ? (
                        <span className="ml-auto ud-tabular">
                          参考 ${turn.cost_estimate.usd.toFixed(2)} · ¥
                          {turn.cost_estimate.cny_ref.toFixed(2)}
                        </span>
                      ) : null}
                    </div>

                    {turn.prompt && (
                      <div className="mb-2 text-[13px] leading-relaxed text-[var(--label-primary)]">
                        {turn.prompt}
                      </div>
                    )}

                    {turn.was_translated && turn.translated_prompt && (
                      <details className="mb-2.5 rounded-lg bg-black/[0.03] px-2.5 py-1.5 text-[11.5px] text-[var(--label-secondary)]">
                        <summary className="cursor-pointer select-none font-medium">
                          已自动译为英文发送
                        </summary>
                        <div className="mt-1 select-text text-[var(--label-primary)]">
                          {turn.translated_prompt}
                        </div>
                      </details>
                    )}

                    {turn.reference_urls?.some(Boolean) && (
                      <div className="mb-2 flex flex-wrap items-center gap-1.5 text-xs text-[var(--label-secondary)]">
                        参考图
                        {turn.reference_urls.map((url, i) => url && (
                          <button type="button" key={i} title="预览参考原图" onClick={() => setLightboxUrl(url)}>
                            <img loading="lazy" className="size-10 cursor-zoom-in rounded object-cover"
                              src={buildApiUrl(url)} alt={`参考图 ${i + 1}`} />
                          </button>
                        ))}
                      </div>
                    )}
                    {turn.status === "pending" && (
                      <div className="mb-2 rounded-lg bg-[var(--accent-tint)] px-3 py-2 text-xs text-[var(--accent)]">
                        任务进行中，请勿关闭程序。
                        {turn.job_id && !activeJobId && (
                          <button type="button" className="ml-2 underline" onClick={() => startPollingJob(turn.job_id!)}>
                            检查进度
                          </button>
                        )}
                      </div>
                    )}
                    {(turn.status === "interrupted" || turn.status === "failed") && (
                      <div className="mb-2 rounded-lg bg-[#FF9500]/12 px-3 py-2 text-xs leading-relaxed text-[#9a5b00] dark:text-amber-300">
                        {turn.status === "failed" ? "请求未通过，未自动重发。"
                          : turn.kind === "video" && turn.video_uri
                            ? "下载中断。可继续获取原文件，不会重新生成。"
                            : "没有可恢复的完整结果，未自动重发。原请求可能已计费，请先核对明细。"}
                        {turn.status === "interrupted" && turn.kind === "video" && turn.video_uri && (
                          <button type="button" disabled={busy} className="ml-2 underline" onClick={() => void recoverVideo(turn)}>
                            继续下载原视频
                          </button>
                        )}
                        {turn.prompt && (
                          <button type="button" className="ml-2 underline" onClick={() => {
                            setPrompt(turn.prompt);
                            showNotice("仅回填了提示词，未发起生成。再次生成将作为新请求计费。");
                          }}>
                            仅回填提示词
                          </button>
                        )}
                      </div>
                    )}

                    {/* Expired remote preview placeholder */}
                    {isRemotePreviewExpired && (
                      <div
                        data-testid={`nb-remote-preview-expired-${turn.id}`}
                        className="flex items-center gap-2 rounded-xl border border-dashed border-[var(--sep-hairline)] bg-black/[0.02] px-4 py-6 text-xs text-[var(--label-secondary)]"
                      >
                        <Cloud size={15} className="shrink-0 opacity-70" />
                        <span>预览图已超过 30 天有效期（高清原件位于原设备）</span>
                      </div>
                    )}

                    {/* Image output */}
                    {showImageOutput && turn.image_url && (
                      <div>
                        <div
                          className={`relative overflow-hidden rounded-xl border border-[var(--sep-hairline)] ${
                            turn.has_alpha
                              ? "bg-[conic-gradient(#e5e5ea_90deg,#ffffff_90deg_180deg,#e5e5ea_180deg_270deg,#ffffff_270deg)] [background-size:16px_16px]"
                              : "bg-black/[0.04]"
                          }`}
                        >
                          <img
                            src={buildApiUrl(turn.image_url, turn.image_url.startsWith("/"))}
                            alt={turn.prompt || turn.id}
                            onClick={() => setLightboxUrl(turn.original_url || turn.image_url || null)}
                            onError={() => {
                              if (isRemoteOnlyTurn) {
                                setFailedPreviewTurnIds((prev) => {
                                  if (prev.has(turn.id)) return prev;
                                  const next = new Set(prev);
                                  next.add(turn.id);
                                  return next;
                                });
                              }
                            }}
                            className="max-h-[460px] w-full cursor-zoom-in object-contain"
                          />
                        </div>

                        {Array.isArray(turn.layer_urls) && turn.layer_urls.length > 1 && (
                          <div className="mt-2.5 flex items-center gap-2 overflow-x-auto pb-1">
                            <span className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium text-[var(--label-secondary)]">
                              <Layers size={12} /> {turn.layer_urls.length} 层
                            </span>
                            {turn.layer_urls.map((lu, idx) => (
                              <button
                                type="button"
                                key={lu}
                                onClick={() => setLightboxUrl(turn.layer_original_urls?.[idx] || lu)}
                                title={`预览图层 ${idx}`}
                                className="group relative shrink-0 overflow-hidden rounded-lg border border-[var(--sep-hairline)] bg-[conic-gradient(#e5e5ea_90deg,#fff_90deg_180deg,#e5e5ea_180deg_270deg,#fff_270deg)] [background-size:10px_10px]"
                              >
                                <img
                                  src={buildApiUrl(lu, lu.startsWith("/"))}
                                  alt={`Layer ${idx}`}
                                  className="h-14 w-20 object-contain"
                                />
                                <span className="absolute bottom-0 inset-x-0 bg-black/55 px-1 text-center text-[9.5px] text-white">
                                  {idx === 0 ? "背景" : `前景 ${idx}`}
                                </span>
                              </button>
                            ))}
                            {activeSessionId && (
                              <button
                                type="button"
                                data-testid={`nb-download-layers-zip-${turn.id}`}
                                disabled={isRemoteOnlyTurn}
                                title={isRemoteOnlyTurn ? REMOTE_LOCAL_ONLY_TOOLTIP : "打包全部图层 (.zip)"}
                                onClick={() => {
                                  if (isRemoteOnlyTurn) return;
                                  void handleDownload(
                                    `/api/v1/nano-banana/sessions/${encodeURIComponent(activeSessionId)}/turns/${encodeURIComponent(turn.id)}/layers.zip`,
                                    `${turn.id}_layers.zip`,
                                  );
                                }}
                                className="ml-auto inline-flex shrink-0 items-center gap-1 rounded-lg border border-[var(--accent)]/35 bg-[var(--accent-tint)] px-2.5 py-1.5 text-[11px] font-medium text-[var(--accent)] hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
                              >
                                <Archive size={12} /> 打包全部图层 (.zip)
                              </button>
                            )}
                          </div>
                        )}

                        {safeCitations.length > 0 && (
                          <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px]">
                            <span className="text-[var(--label-tertiary)]">Google 搜索来源：</span>
                            {safeCitations.slice(0, 6).map((c) => (
                              <a
                                key={c.url}
                                href={c.url}
                                target="_blank"
                                rel="noopener noreferrer"
                                onClick={(e) => handleOpenExternal(e, c.url)}
                                className="max-w-[200px] truncate rounded-full border border-[var(--sep-hairline)] px-2 py-0.5 text-[var(--accent)] hover:bg-[var(--accent-tint)]"
                              >
                                {c.title}
                              </a>
                            ))}
                          </div>
                        )}

                        <div className="mt-2.5 flex flex-wrap items-center gap-1.5 text-[11.5px]">
                          <button
                            type="button"
                            disabled={isRemoteOnlyTurn}
                            title={isRemoteOnlyTurn ? REMOTE_LOCAL_ONLY_TOOLTIP : undefined}
                            onClick={() => handleRefineTurn(turn)}
                            className="inline-flex items-center gap-1 rounded-lg border border-[var(--sep-hairline)] px-2 py-1 hover:bg-black/[0.04] disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <Wand2 size={12} /> 精修
                          </button>
                          <button
                            type="button"
                            disabled={isRemoteOnlyTurn}
                            title={isRemoteOnlyTurn ? REMOTE_LOCAL_ONLY_TOOLTIP : undefined}
                            onClick={() => handleOpenMaskForTurn(turn)}
                            className="inline-flex items-center gap-1 rounded-lg border border-[var(--sep-hairline)] px-2 py-1 hover:bg-black/[0.04] disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <Paintbrush size={12} /> 蒙版重绘
                          </button>
                          <button
                            type="button"
                            disabled={isRemoteOnlyTurn}
                            title={isRemoteOnlyTurn ? REMOTE_LOCAL_ONLY_TOOLTIP : undefined}
                            onClick={() => handleUpscaleTurn(turn)}
                            className="inline-flex items-center gap-1 rounded-lg border border-[var(--sep-hairline)] px-2 py-1 hover:bg-black/[0.04] disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <Maximize2 size={12} /> 超分
                          </button>
                          <button
                            type="button"
                            disabled={isRemoteOnlyTurn}
                            title={isRemoteOnlyTurn ? REMOTE_LOCAL_ONLY_TOOLTIP : undefined}
                            onClick={() => handleDecomposeTurn(turn)}
                            className="inline-flex items-center gap-1 rounded-lg border border-[var(--sep-hairline)] px-2 py-1 hover:bg-black/[0.04] disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <Layers size={12} /> 拆层导出
                          </button>
                          {isRemoteOnlyTurn &&
                            !(Array.isArray(turn.layer_urls) && turn.layer_urls.length > 1) &&
                            (turn.layer_count ?? 0) > 1 && (
                              <button
                                type="button"
                                data-testid={`nb-download-layers-zip-${turn.id}`}
                                disabled
                                title={REMOTE_LOCAL_ONLY_TOOLTIP}
                                className="inline-flex items-center gap-1 rounded-lg border border-[var(--sep-hairline)] px-2 py-1 disabled:cursor-not-allowed disabled:opacity-50"
                              >
                                <Archive size={12} /> 打包全部图层 (.zip)
                              </button>
                            )}
                          <button
                            type="button"
                            disabled={isRemoteOnlyTurn}
                            title={isRemoteOnlyTurn ? REMOTE_LOCAL_ONLY_TOOLTIP : undefined}
                            onClick={() => void handleSetStyleAnchor(turn)}
                            className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                              styleAnchor?.turn_id === turn.id
                                ? "border-[var(--accent)]/40 bg-[var(--accent-tint)] font-medium text-[var(--accent)]"
                                : "border-[var(--sep-hairline)] hover:bg-black/[0.04]"
                            }`}
                          >
                            <Palette size={12} /> {styleAnchor?.turn_id === turn.id ? "当前风格锚点" : "设为风格锚点"}
                          </button>
                          <button
                            type="button"
                            disabled={isRemoteOnlyTurn}
                            title={isRemoteOnlyTurn ? REMOTE_LOCAL_ONLY_TOOLTIP : undefined}
                            onClick={() => handleImageToVideo(turn, "i2v")}
                            className="inline-flex items-center gap-1 rounded-lg border border-[var(--sep-hairline)] px-2 py-1 hover:bg-black/[0.04] disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <Video size={12} /> 转视频
                          </button>
                          {((turn.source_before_path && turn.source_before_url) ||
                            (isRemoteOnlyTurn && turn.source_before_url)) && (
                            <button
                              type="button"
                              disabled={
                                isRemoteOnlyTurn ||
                                (Boolean(turn.project_id) && turn.project_id !== activeProjectId)
                              }
                              title={
                                isRemoteOnlyTurn
                                  ? REMOTE_LOCAL_ONLY_TOOLTIP
                                  : turn.project_id && turn.project_id !== activeProjectId
                                    ? "请切回原工程再生成现状→方案视频"
                                    : "使用现状底图与方案图生成首尾帧过渡视频"
                              }
                              onClick={() => handleBeforeAfterVideoTurn(turn)}
                              className="inline-flex items-center gap-1 rounded-lg border border-[var(--accent)]/35 bg-[var(--accent-tint)] px-2 py-1 font-medium text-[var(--accent)] hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
                            >
                              <Film size={12} /> 现状→方案视频
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={isRemoteOnlyTurn}
                            title={isRemoteOnlyTurn ? REMOTE_LOCAL_ONLY_TOOLTIP : undefined}
                            onClick={() => handleImageToVideo(turn, "first")}
                            className="rounded-lg border border-[var(--sep-hairline)] px-2 py-1 hover:bg-black/[0.04] disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            设为首帧
                          </button>
                          <button
                            type="button"
                            disabled={isRemoteOnlyTurn}
                            title={isRemoteOnlyTurn ? REMOTE_LOCAL_ONLY_TOOLTIP : undefined}
                            onClick={() => handleImageToVideo(turn, "last")}
                            className="rounded-lg border border-[var(--sep-hairline)] px-2 py-1 hover:bg-black/[0.04] disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            设为尾帧
                          </button>
                          {!turn.project_id && !isRemoteOnlyTurn && (
                            <span className="text-[11px] text-[var(--label-secondary)]">
                              历史图未绑定工程 · 目标 {activeProjectId} / {lockedTargetPlot?.name || "待锁定"}
                            </span>
                          )}
                          <button
                            type="button"
                            disabled={
                              isRemoteOnlyTurn ||
                              (!!turn.project_id && turn.project_id !== activeProjectId)
                            }
                            title={
                              isRemoteOnlyTurn
                                ? REMOTE_LOCAL_ONLY_TOOLTIP
                                : turn.project_id && turn.project_id !== activeProjectId
                                  ? "请切回原工程再送至卷帘"
                                  : lockedTargetPlot?.name
                                    ? (turn.source_before_url ? "同步前后对比：" : "送至卷帘：") + lockedTargetPlot.name
                                    : "请先锁定目标地块"
                            }
                            onClick={() => void handleSendToStage10(turn)}
                            className="inline-flex items-center gap-1 rounded-lg border border-[var(--sep-hairline)] px-2 py-1 hover:bg-black/[0.04] disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <ArrowRightLeft size={12} /> {turn.source_before_url ? "同步前后对比" : "送至卷帘"}
                          </button>
                          <button
                            type="button"
                            disabled={
                              isRemoteOnlyTurn ||
                              sendingAtlasTurnId === turn.id ||
                              (Boolean(turn.project_id) && turn.project_id !== activeProjectId)
                            }
                            title={
                              isRemoteOnlyTurn
                                ? REMOTE_LOCAL_ONLY_TOOLTIP
                                : turn.project_id && turn.project_id !== activeProjectId
                                  ? "请切回原工程再送入 A3 展板"
                                  : "送入导则与交付 · A3 图册拼装"
                            }
                            onClick={() => void handleSendToAtlas(turn)}
                            className="inline-flex items-center gap-1 rounded-lg border border-[var(--sep-hairline)] px-2 py-1 hover:bg-black/[0.04] disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {sendingAtlasTurnId === turn.id ? (
                              <Loader2 size={12} className="animate-spin" />
                            ) : (
                              <LayoutGrid size={12} />
                            )}
                            <span>送入 A3 展板</span>
                          </button>
                          {turn.svg_url && (
                            <button
                              type="button"
                              onClick={() => setSvgModalUrl(turn.svg_url || null)}
                              className="inline-flex items-center gap-1 rounded-lg border border-[var(--accent)]/40 bg-[var(--accent-tint)] px-2 py-1 font-medium text-[var(--accent)]"
                            >
                              查看 SVG
                            </button>
                          )}
                          <button
                            type="button"
                            data-testid={`nb-download-turn-${turn.id}`}
                            onClick={() =>
                              void handleDownload(
                                turn.original_url || turn.image_url || "",
                                isRemoteOnlyTurn ? `${turn.id}_preview.webp` : undefined,
                              )
                            }
                            className="ml-auto inline-flex items-center gap-1 rounded-lg border border-[var(--sep-hairline)] px-2 py-1 hover:bg-black/[0.04]"
                          >
                            <Download size={12} /> {isRemoteOnlyTurn ? "下载预览图" : "下载"}
                          </button>
                        </div>
                      </div>
                    )}

                    {/* Remote-only video metadata placeholder */}
                    {turn.kind === "video" &&
                      isRemoteOnlyTurn &&
                      !turn.video_url &&
                      turn.status !== "pending" &&
                      turn.status !== "failed" &&
                      turn.status !== "interrupted" && (
                        <div className="flex items-center gap-2 rounded-xl border border-dashed border-[var(--sep-hairline)] bg-black/[0.02] px-4 py-5 text-xs text-[var(--label-secondary)]">
                          <Film size={15} className="shrink-0 opacity-70" />
                          <span>原视频文件位于原生成设备（仅同步任务记录）</span>
                        </div>
                      )}

                    {/* Video output */}
                    {turn.kind === "video" && turn.video_url && (
                      <div>
                        <video
                          src={buildApiUrl(turn.video_url)}
                          controls
                          playsInline
                          preload="metadata"
                          className="max-h-[420px] w-full rounded-xl bg-black"
                        />
                        <div className="mt-2.5 flex flex-wrap items-center gap-1.5 text-[11.5px]">
                          <button
                            type="button"
                            onClick={() => handleChainVideoTurn(turn, "edit")}
                            className="inline-flex items-center gap-1 rounded-lg border border-[var(--sep-hairline)] px-2 py-1 hover:bg-black/[0.04]"
                          >
                            <Wand2 size={12} /> 修改视频
                          </button>
                          <button
                            type="button"
                            onClick={() => handleChainVideoTurn(turn, "extend")}
                            className="inline-flex items-center gap-1 rounded-lg border border-[var(--sep-hairline)] px-2 py-1 hover:bg-black/[0.04]"
                          >
                            <Film size={12} /> 续写视频
                          </button>
                          <button
                            type="button"
                            onClick={() => void handleDownload(turn.video_url || "")}
                            className="ml-auto inline-flex items-center gap-1 rounded-lg border border-[var(--sep-hairline)] px-2 py-1 hover:bg-black/[0.04]"
                          >
                            <Download size={12} /> 下载 MP4
                          </button>
                        </div>
                      </div>
                    )}
                  </article>
                );
              })}
              <div ref={feedEndRef} />
            </div>
          )}
        </div>

        {/* Active job progress bar */}
        {activeJobId && (
          <div className="flex items-center gap-3 border-t border-[var(--sep-hairline)] bg-[var(--accent-tint)]/50 px-4 py-2 text-xs">
            <Loader2 size={14} className="shrink-0 animate-spin text-[var(--accent)]" />
            <span className="truncate font-medium">{jobMessage}</span>
            <div className="ml-auto flex items-center gap-2">
              <span className="ud-tabular text-[var(--label-secondary)]">{Math.round(jobProgress)}%</span>
              <AppleButton variant="secondary" size="sm" onClick={() => void handleCancelJob()}>
                <Square size={11} /> 取消
              </AppleButton>
            </div>
          </div>
        )}

        {/* Bottom Composer — zero preset templates */}
        <div className="border-t border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-4 py-3">
          {hasComposerChips && (
            <div className="mb-2 flex flex-wrap items-center gap-2">
              {activeChain && (
                <span className="inline-flex items-center gap-1 rounded-full bg-[var(--accent-tint)] px-2.5 py-1 text-[11px] font-medium text-[var(--accent)]">
                  <span>{activeChain.label || "多轮接续"}</span>
                  <button type="button" onClick={() => setChainState(null)}>
                    <X size={11} />
                  </button>
                </span>
              )}
              {showSourceVideoChip && sourceVideo && (
                <span className="inline-flex items-center gap-1 rounded-full bg-black/[0.06] px-2.5 py-1 text-[11px]">
                  <Film size={11} /> {sourceVideo.label}
                  <button type="button" onClick={() => setSourceVideo(null)}>
                    <X size={11} />
                  </button>
                </span>
              )}
              {showMaskChip && (
                <span className="inline-flex items-center gap-1 rounded-full bg-[#FF3B30]/12 px-2.5 py-1 text-[11px] font-medium text-[#c92a22]">
                  <Paintbrush size={11} /> 已绘蒙版
                  <button type="button" onClick={() => setMaskMedia(null)}>
                    <X size={11} />
                  </button>
                </span>
              )}
              {showStyleAnchorChip && styleAnchor && (
                <div
                  data-testid="nb-style-anchor-chip"
                  className="flex items-center gap-1.5 rounded-lg border border-[var(--accent)]/35 bg-[var(--accent-tint)] p-1 pr-2 text-[var(--accent)]"
                >
                  {styleAnchor.image_url && (
                    <button
                      type="button"
                      title="预览风格锚点"
                      onClick={() => setLightboxUrl(styleAnchor.image_url)}
                    >
                      <img
                        src={buildApiUrl(styleAnchor.image_url, styleAnchor.image_url.startsWith("/"))}
                        alt="风格锚点"
                        className="size-9 cursor-zoom-in rounded object-cover"
                      />
                    </button>
                  )}
                  <div className="max-w-[116px] text-[10.5px]">
                    <div className="inline-flex items-center gap-1 font-semibold">
                      <Palette size={10} /> {styleAnchor.local_asset_available === false ? "风格锚点（原设备）" : "风格锚点"}
                    </div>
                    {styleAnchor.label && (
                      <div className="truncate opacity-80">{styleAnchor.label}</div>
                    )}
                  </div>
                  <button
                    type="button"
                    aria-label="取消风格锚点"
                    onClick={() => void handleClearStyleAnchor()}
                    className="rounded p-0.5 hover:bg-black/10"
                  >
                    <X size={11} />
                  </button>
                </div>
              )}
              {showFirstLastChips && (
                <>
                  {firstFrameSlot && (
                    <div className="flex items-center gap-1.5 rounded-lg border border-[var(--sep-hairline)] bg-black/[0.02] p-1 pr-2">
                      <button type="button" title="预览首帧" onClick={() => setLightboxUrl(firstFrameSlot.url)}>
                        <img src={buildApiUrl(firstFrameSlot.url)} alt="首帧" className="size-9 cursor-zoom-in rounded object-cover" />
                      </button>
                      <span className="text-[10.5px] font-medium">首帧</span>
                      <button type="button" onClick={() => setFirstFrameSlot(null)} className="rounded p-0.5 hover:bg-black/10">
                        <X size={11} />
                      </button>
                    </div>
                  )}
                  {lastFrameSlot && (
                    <div className="flex items-center gap-1.5 rounded-lg border border-[var(--sep-hairline)] bg-black/[0.02] p-1 pr-2">
                      <button type="button" title="预览尾帧" onClick={() => setLightboxUrl(lastFrameSlot.url)}>
                        <img src={buildApiUrl(lastFrameSlot.url)} alt="尾帧" className="size-9 cursor-zoom-in rounded object-cover" />
                      </button>
                      <span className="text-[10.5px] font-medium">尾帧</span>
                      <button type="button" onClick={() => setLastFrameSlot(null)} className="rounded p-0.5 hover:bg-black/10">
                        <X size={11} />
                      </button>
                    </div>
                  )}
                </>
              )}
              {showRegularAttachments &&
                attachments.map((att, idx) => (
                  <div
                    key={`${att.path}-${idx}`}
                    className="group relative flex items-center gap-1.5 rounded-lg border border-[var(--sep-hairline)] bg-black/[0.02] p-1 pr-2"
                  >
                    <button type="button" title="点击预览原图" onClick={() => setLightboxUrl(att.url)}>
                      <img src={buildApiUrl(att.url)} alt={att.filename} className="size-9 cursor-zoom-in rounded object-cover" />
                    </button>
                    <div className="max-w-[96px] text-[10.5px]">
                      <div className="truncate font-medium">{att.filename}</div>
                      {att.width ? (
                        <div className="text-[var(--label-tertiary)] ud-tabular">
                          {att.width}×{att.height}
                        </div>
                      ) : null}
                    </div>
                    {engineTab === "image" && imageMode === "inpaint" && idx === 0 && (
                      <button
                        type="button"
                        onClick={() => setMaskModalUrl(att.url)}
                        className="rounded bg-[var(--accent-tint)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--accent)]"
                      >
                        画蒙版
                      </button>
                    )}
                    <button
                      type="button"
                      aria-label="移除附件"
                      onClick={() => {
                        if (idx === 0) setMaskMedia(null);
                        const next = attachments.filter((_, i) => i !== idx);
                        setAttachments(next);
                        if (
                          !next.some((a) => Boolean(a.project_id || a.control_mode || a.view_preset))
                        ) {
                          setStrictGisAnchor(false);
                        }
                      }}
                      className="rounded p-0.5 text-[var(--label-tertiary)] hover:bg-black/10 hover:text-[var(--label-primary)]"
                    >
                      <X size={11} />
                    </button>
                  </div>
                ))}
            </div>
          )}

          <div className="flex flex-col gap-2">
            <textarea
              data-testid="nb-prompt-input"
              rows={2}
              value={prompt}
              disabled={engineTab === "image" && imageMode === "upscale"}
              onChange={(e) => setPrompt(e.target.value)}
              onPaste={(e) => {
                const items = Array.from(e.clipboardData?.files ?? []);
                if (items.length > 0) {
                  e.preventDefault();
                  void uploadFiles(items);
                }
              }}
              onKeyDown={(e) => {
                if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                  e.preventDefault();
                  void handleSubmit();
                }
              }}
              placeholder={
                engineTab === "image"
                  ? imageMode === "upscale"
                    ? "无损超分模式无需输入提示词，直接点击生成即可"
                    : "描述画面内容、光影或修改指令（Ctrl+Enter 发送）"
                  : "描述镜头运动、场景变化与环境声（Ctrl+Enter 发送）"
              }
              className="apple-field min-h-[58px] w-full resize-none py-2 text-[13px] leading-snug"
            />

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <input
                ref={fileInputRef}
                type="file"
                multiple
                accept={engineTab === "video" ? "image/png,image/jpeg,image/webp,video/mp4" : "image/png,image/jpeg,image/webp"}
                className="hidden"
                onChange={(e) => {
                  if (e.target.files?.length) {
                    void uploadFiles(e.target.files);
                    e.target.value = "";
                  }
                }}
              />
              <AppleButton
                variant="secondary"
                size="sm"
                disabled={uploading}
                onClick={() => fileInputRef.current?.click()}
              >
                {uploading ? <Loader2 size={13} className="animate-spin" /> : <ImagePlus size={13} />}
                <span>{engineTab === "video" ? "上传图/MP4" : "上传参考图"}</span>
              </AppleButton>

              {engineTab === "image" && imageMode === "inpaint" && attachments[0] && (
                <AppleButton
                  variant="secondary"
                  size="sm"
                  onClick={() => setMaskModalUrl(attachments[0].url)}
                >
                  <Paintbrush size={13} />
                  <span>{maskMedia ? "重绘蒙版" : "绘制蒙版"}</span>
                </AppleButton>
              )}

              {!(engineTab === "image" && imageMode === "upscale") && (
                <>
                  <AppleButton
                    variant="secondary"
                    size="sm"
                    disabled={translating || !prompt.trim()}
                    onClick={() => void handleTranslateNow()}
                    title="将当前输入框内容实时翻译为英文"
                  >
                    {translating ? <Loader2 size={13} className="animate-spin" /> : <Languages size={13} />}
                    <span>译为英文</span>
                  </AppleButton>

                  <div ref={enhancePopoverRef} className="relative">
                    <AppleButton
                      variant="secondary"
                      size="sm"
                      data-testid="nb-enhance-prompt-btn"
                      disabled={enhancing}
                      onClick={() => setEnhanceMenuOpen((v) => !v)}
                      title="结合当前地块控规红线与规划风格润色提示词"
                    >
                      {enhancing ? <Loader2 size={13} className="animate-spin" /> : <Sparkles size={13} />}
                      <span>规划润色</span>
                    </AppleButton>
                    {enhanceMenuOpen && (
                      <div
                        role="menu"
                        data-testid="nb-enhance-prompt-popover"
                        className="absolute bottom-full left-0 z-30 mb-1.5 w-52 overflow-hidden rounded-xl border border-[var(--sep-hairline)] bg-[var(--surface-paper)] p-1 shadow-[0_12px_32px_rgba(15,23,42,0.14)]"
                      >
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => void handleEnhancePrompt(null)}
                          className="flex w-full items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-left text-[11.5px] font-medium text-[var(--accent)] hover:bg-[var(--accent-tint)]"
                        >
                          <Sparkles size={12} className="shrink-0" />
                          <span>直接结合控规红线润色</span>
                        </button>
                        <div className="my-1 border-t border-[var(--sep-hairline)]" />
                        <div className="px-2.5 py-0.5 text-[10px] font-medium text-[var(--label-tertiary)]">
                          按规划风格润色
                        </div>
                        {planningStyles.map((st) => (
                          <button
                            key={st.id}
                            type="button"
                            role="menuitem"
                            onClick={() => void handleEnhancePrompt(st.id)}
                            className="flex w-full items-center rounded-lg px-2.5 py-1.5 text-left text-[11.5px] text-[var(--label-primary)] hover:bg-black/[0.04]"
                          >
                            {st.name}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>

                  {undoOriginalPrompt !== null && (
                    <button
                      type="button"
                      onClick={() => {
                        setPrompt(undoOriginalPrompt);
                        setUndoOriginalPrompt(null);
                      }}
                      className="inline-flex items-center gap-1 text-[11px] text-[var(--accent)] hover:underline"
                    >
                      <Undo2 size={11} /> 撤回译文/润色
                    </button>
                  )}

                  <label className="inline-flex cursor-pointer items-center gap-1.5 text-[11.5px] text-[var(--label-secondary)] select-none">
                    <input
                      type="checkbox"
                      checked={autoTranslate}
                      onChange={(e) => setAutoTranslate(e.target.checked)}
                      className="accent-[var(--accent)]"
                    />
                    <span>自动译为英文</span>
                  </label>
                </>
              )}

              <div className="ml-auto flex items-center gap-2.5">
                <span className="text-[11px] text-[var(--label-secondary)] ud-tabular">
                  {composerCostText}
                </span>
                <AppleButton
                  variant="prominent"
                  size="sm"
                  data-testid="nb-generate-btn"
                  disabled={busy || relayImageUnavailable}
                  onClick={() => void handleSubmit()}
                >
                  {activeJobId || submitting ? <Loader2 size={13} className="animate-spin" /> : <Send size={13} />}
                  <span>{engineTab === "video" ? "生成视频" : "生成图像"}</span>
                </AppleButton>
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Modals */}
      <WhiteModelPickerModal {...whitePicker.modalProps} />
      <MaskInpaintModal
        open={Boolean(maskModalUrl)}
        sourceUrl={maskModalUrl || ""}
        onClose={() => setMaskModalUrl(null)}
        onSaved={(mask) => {
          setMaskMedia(mask);
          showNotice("蒙版已就绪");
        }}
      />
      <SvgPreviewModal
        open={Boolean(svgModalUrl)}
        svgUrl={svgModalUrl || ""}
        onClose={() => setSvgModalUrl(null)}
      />
      {lightboxUrl && (
        <ImageLightbox
          key={lightboxUrl}
          url={lightboxUrl}
          onClose={() => setLightboxUrl(null)}
          onError={(m) => showNotice(m, "error")}
        />
      )}
    </div>
  );

  return (
    <StudioFeatureSlots
      stage={stageNode}
      inspector={inspectorTarget ? inspectorNode : null}
      stageTarget={stageTarget}
      inspectorTarget={inspectorTarget}
    />
  );
}

export default NanoBananaStudio;
