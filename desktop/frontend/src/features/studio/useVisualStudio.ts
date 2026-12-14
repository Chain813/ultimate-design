import React,{ useCallback,useEffect,useMemo,useRef,useState } from "react";
import { apiGet,apiPost,appendCacheBust,buildApiUrl,streamSSE } from "../../services/apiClient";
import { applySseTextEvent,useActiveStreams,useTargetPlot } from "../studioFeature";
import { useStudioStore } from "../../store/useStudioStore";
import { percentPointValue,trapFocusOnKeyDown } from "../../utils/metrics";

interface BeforeAfterMetric {
  label: string;
  before: string;
  after: string;
  delta: string;
  positive?: boolean;
}

interface RenderGalleryItem {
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
  | "overview_south";
export type BaseScopeMode = "plot" | "all" | "bbox";

export interface PlanPlotOption {
  plotId: string;
  name: string;
  bbox: [number, number, number, number];
  bboxNorm: [number, number, number, number];
  polygonNorm: Array<[number, number]>;
  bldgCount: number;
}

export interface PlanContextData {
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
    const d = res.deltas;
    const fmtSigned = (v: unknown, suffix = "") => {
      const n = Number(v);
      if (!Number.isFinite(n)) return "—";
      return `${n >= 0 ? "+" : ""}${n.toFixed(1)}${suffix}`;
    };
    return [
      {
        label: "绿视率 GVI 提升",
        before: `${percentPointValue(bm.gvi_pct, 0).toFixed(1)}%`,
        after: `${percentPointValue(am.gvi_pct, 0).toFixed(1)}%`,
        delta: fmtSigned(d.gvi_delta, "%"),
        positive: Number(d.gvi_delta ?? 0) >= 0,
      },
      {
        label: "慢行空间有效宽度",
        before: `${Number(bm.pedestrian_width_m ?? 0).toFixed(1)} m`,
        after: `${Number(am.pedestrian_width_m ?? 0).toFixed(1)} m`,
        delta: fmtSigned(d.pedestrian_width_delta, " m"),
        positive: Number(d.pedestrian_width_delta ?? 0) >= 0,
      },
      {
        label: "规划容积率 FAR",
        before: `${Number(bm.far ?? 0).toFixed(2)}`,
        after: `${Number(am.far ?? 0).toFixed(2)}`,
        delta: `${Number(d.far_delta ?? 0) >= 0 ? "+" : ""}${Number(d.far_delta ?? 0).toFixed(2)}`,
        positive: true,
      },
      {
        label: "街区综合活力指数",
        before: `${Number(bm.vitality_score ?? 0).toFixed(1)}`,
        after: `${Number(am.vitality_score ?? 0).toFixed(1)}`,
        delta: fmtSigned(d.vitality_delta, ""),
        positive: Number(d.vitality_delta ?? 0) >= 0,
      },
    ];
  }
  return null;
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

export function useVisualStudio() {
  const {
    activeProjectId,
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

  const [stage10Redlines, setStage10Redlines] = useState({
    height_limit_m: 24,
    far_cap: 2.2,
    green_ratio_min_pct: 25,
    setback_main_street_m: 6,
    heritage_purple_line: "核心风貌街巷 D/H 控制在 1.0–1.2，一类保护建筑外立面 100% 原真修缮",
  });
  const [activeStage10NodeTopic, setActiveStage10NodeTopic] = useState<
    "重点节点空间设计" | "全龄人群活动画像" | "寒地微气候/特色专项研究"
  >("重点节点空间设计");
  const [stage10Streaming, setStage10Streaming] = useState(false);
  const [stage10Outputs, setStage10Outputs] = useState<Record<string, string>>({
    重点节点空间设计:
      "【节点一：历史街口风貌门户广场】拆除现状零星违建围墙，后退建筑红线 6m 辟建下沉式雨水花园与非遗文化展墙；\n【节点二：百年红砖合院共生微更新】保留外围历史砖墙肌理，院落内部植入轻钢玻璃暖廊书吧与社区共享客厅；\n【节点三：全龄友好社区漫步街巷】取消机动车单侧占道停车，铺装防滑透水花岗岩，每 80m 设置一处带加热坐垫的寒地街头休读亭。",
    全龄人群活动画像:
      "• 【银发长者群体 (06:30–11:30 / 14:00–16:30)】高频汇聚于南向向阳口袋公园与社区医养驿站，要求全路径零高差无障碍坡道；\n• 【青年创客与白领 (08:30–22:00)】活跃于历史工坊文创区、精品咖啡外摆区与轨道站点接驳连廊；\n• 【亲子家庭与学童 (15:30–19:30 & 周末)】集中于安全步行街、科普雨水花园与非遗手作体验馆。",
    "寒地微气候/特色专项研究":
      "针对北纬 43.8° 冬季主导西北寒风，采用街口防风常绿松柏林带与建筑首层内退骑楼暖廊设计，使步行区冬季平均风速降低 38%；南向建筑实行阶梯式退台，确保冬至日街道中心线连续日照时长 ≥ 3.5 小时。",
  });

  // Before / After Swipe Comparator state
  const [swipePercent, setSwipePercent] = useState(52);
  const [beforeImageUrl, setBeforeImageUrl] = useState<string>("");
  const [afterImageUrl, setAfterImageUrl] = useState<string>("");
  const [beforeAfterDeltas, setBeforeAfterDeltas] = useState<BeforeAfterMetric[]>([
    {
      label: "绿视率 GVI 提升",
      before: `${percentPointValue(targetPlot.gvi_mean, 0).toFixed(1)}%`,
      after: "31.4%",
      delta: "+10.4%",
      positive: true,
    },
    {
      label: "慢行空间有效宽度",
      before: "2.1 m (人车混行)",
      after: "5.2 m (林荫连续步道)",
      delta: "+147%",
      positive: true,
    },
    {
      label: "公共开敞空间占比",
      before: "11.5%",
      after: "24.8%",
      delta: "+13.3%",
      positive: true,
    },
    {
      label: "首层商业界面通透率",
      before: "34.0%",
      after: "72.5%",
      delta: "+38.5%",
      positive: true,
    },
  ]);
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

  const [controlMode, setControlMode] = useState<WhiteModelControlMode>("white_model");
  const [viewPreset, setViewPreset] = useState<WhiteModelViewPreset>("birdseye_sw");
  const [baseScopeMode, setBaseScopeMode] = useState<BaseScopeMode>("plot");
  const [selectedBasePlotId, setSelectedBasePlotId] = useState<string>("");
  const [selectedBasePlotName, setSelectedBasePlotName] = useState<string>("");
  const [customBbox, setCustomBbox] = useState<[number, number, number, number] | null>(null);
  const [depthPreviewUrl, setDepthPreviewUrl] = useState<string>("");
  const [depthPreviewPath, setDepthPreviewPath] = useState<string>("");
  const [depthPreviewBldgCount, setDepthPreviewBldgCount] = useState<number | null>(null);
  const [depthPreviewError, setDepthPreviewError] = useState<string | null>(null);
  const [depthPreviewLoading, setDepthPreviewLoading] = useState(false);
  const [availableBasePlots, setAvailableBasePlots] = useState<
    Array<{ plotId: string; name: string; bbox: [number, number, number, number]; bldgCount: number }>
  >([]);
  const [planPickerOpen, setPlanPickerOpen] = useState(false);
  const [planContext, setPlanContext] = useState<PlanContextData | null>(null);
  const [planContextLoading, setPlanContextLoading] = useState(false);
  const depthReqSeqRef = useRef<number>(0);
  const planCtxSeqRef = useRef<number>(0);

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

  useEffect(() => {
    // Stage 10 profile & before-after
    apiGet<any>("/api/v1/aigc/stage10/profile")
      .then((res) => {
        if (res?.redlines && typeof res.redlines === "object") {
          setStage10Redlines((prev) => ({ ...prev, ...res.redlines }));
        }
      })
      .catch(() => {});

    apiGet<any>("/api/v1/aigc/stage10/before-after")
      .then((res) => {
        if (!res) return;
        setBeforeImageUrl(res.before_image_url ? buildApiUrl(res.before_image_url, true) : "");
        setAfterImageUrl(res.after_image_url ? buildApiUrl(res.after_image_url, true) : "");
        const parsedDeltas = buildBeforeAfterDeltasFromPayload(res);
        setBeforeAfterDeltas(parsedDeltas ?? []);
      })
      .catch(() => {});

    // Stage 15 config & active provider status
    apiGet<any>("/api/v1/aigc/stage15/config")
      .then((res) => {
        if (!res) return;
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
        if (res.depth_preview_url) {
          setDepthPreviewUrl(appendCacheBust(buildApiUrl(res.depth_preview_url, true)));
        }
        if (Array.isArray(res.gallery)) {
          setRenderGallery(
            res.gallery.map((g: any, idx: number) => {
              const rawUrl = g.image_url || g.url || "";
              return {
                id: g.id || `gal-${idx}`,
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
      .catch(() => {});
  }, [activeProjectId, targetPlot.name, targetPlot.far, settingsOpen]);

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
          topic: topicKey,
          target_plot_id: targetPlot.plot_id,
          target_plot_name: targetPlot.name,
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
                err?.message || "未连接 AI 大模型服务，请在右上角「设置」中一键登录 UrbanDraw 或配置模型密钥。"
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
      return "本地算力 · ¥0.00";
    }
    if (providerStatus.effectiveProvider !== "gemini" || !providerStatus.geminiConfigured) {
      return "尚未连接云端生图服务";
    }
    if (selectedGeminiModel === "gemini-3.1-flash-lite-image") {
      return "按 Token 实结 · 约 ¥0.29/张";
    }
    return imageSize === "2K" ? "按 Token 实结 · 约 ¥0.45/张" : "按 Token 实结 · 约 ¥0.30/张";
  }, [
    providerStatus.effectiveProvider,
    providerStatus.geminiConfigured,
    selectedGeminiModel,
    imageSize,
  ]);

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

  // Keep default base plot synced when active project or locked target plot changes
  useEffect(() => {
    setSelectedBasePlotId(String(targetPlot.plot_id || ""));
    setSelectedBasePlotName(String(targetPlot.name || ""));
    setCustomBbox(null);
    setBaseScopeMode("plot");
    setPlanContext(null);
  }, [activeProjectId, targetPlot.plot_id, targetPlot.name]);

  const activeBaseScopeLabel = useMemo(() => {
    if (baseScopeMode === "bbox" && customBbox) return "自定义框选范围";
    if (baseScopeMode === "all") return "全部研究范围";
    return selectedBasePlotName || targetPlot.name || "当前地块";
  }, [baseScopeMode, customBbox, selectedBasePlotName, targetPlot.name]);

  const activeControlModeLabel = useMemo(() => {
    if (controlMode === "plan_white") return "平面白模";
    if (controlMode === "canny") return "边界线稿";
    return "三维白模";
  }, [controlMode]);

  const fetchPlanContext = useCallback(async () => {
    const seq = ++planCtxSeqRef.current;
    setPlanContextLoading(true);
    try {
      const res = await apiGet<any>("/api/v1/aigc/stage15/plan-context?width=1200&height=900");
      if (seq !== planCtxSeqRef.current || !res) return;
      const plots: PlanPlotOption[] = Array.isArray(res.plots)
        ? res.plots.map((p: any) => ({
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
            bldgCount: Number(p.bldg_count ?? 0),
          }))
        : [];
      setPlanContext({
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
          }))
        );
      }
    } catch (_err) {
      // Keep prior context on transient error
    } finally {
      if (seq === planCtxSeqRef.current) {
        setPlanContextLoading(false);
      }
    }
  }, [activeProjectId]);

  useEffect(() => {
    if (planPickerOpen && (!planContext || planContext.projectId !== activeProjectId)) {
      void fetchPlanContext();
    }
  }, [planPickerOpen, planContext, activeProjectId, fetchPlanContext]);

  // Stage 15 handlers
  const handleGenerateDepthPreview = useCallback(
    async (overrides?: {
      mode?: WhiteModelControlMode;
      preset?: WhiteModelViewPreset;
      scope?: BaseScopeMode;
      plotId?: string;
      plotName?: string;
      bbox?: [number, number, number, number] | null;
      silent?: boolean;
    }) => {
      const seq = ++depthReqSeqRef.current;
      const effMode = overrides?.mode ?? controlMode;
      const effPreset = overrides?.preset ?? viewPreset;
      const effScope = overrides?.scope ?? baseScopeMode;
      const effPlotId = overrides?.plotId ?? (selectedBasePlotId || String(targetPlot.plot_id || ""));
      const effPlotName = overrides?.plotName ?? (selectedBasePlotName || targetPlot.name);
      const effBbox = overrides?.bbox !== undefined ? overrides.bbox : customBbox;

      setDepthPreviewLoading(true);
      setDepthPreviewError(null);
      if (!overrides?.silent) {
        setAigcFeedback(null);
      }
      try {
        const payload: Record<string, any> = {
          control_mode: effMode,
          mode: effMode,
          view_preset: effPreset,
          scope: effScope,
          width: 1024,
          height: 768,
        };
        if (effScope === "plot") {
          if (effPlotId) payload.plot_id = effPlotId;
          if (effPlotName) payload.target_plot_name = effPlotName;
        } else if (effScope === "bbox" && effBbox) {
          payload.bbox = effBbox;
        }

        const res = await apiPost<any>("/api/v1/aigc/stage15/depth-preview", payload);
        if (seq !== depthReqSeqRef.current) return;

        if (res?.preview_url || res?.image_url) {
          setDepthPreviewUrl(appendCacheBust(buildApiUrl(res.preview_url || res.image_url, true)));
        }
        if (res?.file_path || res?.output_path) {
          setDepthPreviewPath(String(res.file_path || res.output_path));
        }
        if (typeof res?.bldg_count === "number") {
          setDepthPreviewBldgCount(res.bldg_count);
        }
        if (Array.isArray(res?.available_plots) && res.available_plots.length > 0) {
          setAvailableBasePlots(
            res.available_plots.map((p: any) => ({
              plotId: String(p.plot_id ?? ""),
              name: String(p.name ?? ""),
              bbox: (Array.isArray(p.bbox) && p.bbox.length === 4
                ? [Number(p.bbox[0]), Number(p.bbox[1]), Number(p.bbox[2]), Number(p.bbox[3])]
                : [0, 0, 0, 0]) as [number, number, number, number],
              bldgCount: Number(p.bldg_count ?? 0),
            }))
          );
        }
        if (!overrides?.silent) {
          setAigcFeedbackTone("success");
          const label =
            effMode === "plan_white" ? "平面白模" : effMode === "canny" ? "边界线稿" : "三维白模";
          const cntSuffix =
            typeof res?.bldg_count === "number" ? `（含 ${res.bldg_count} 栋建筑）` : "";
          setAigcFeedback(`已刷新${label}底图${cntSuffix}`);
        }
      } catch (err: any) {
        if (seq !== depthReqSeqRef.current) return;
        const msg = err?.message || "白模底图渲染失败，请确认当前工程已导入建筑数据。";
        setDepthPreviewError(msg);
        if (!overrides?.silent) {
          setAigcFeedbackTone("error");
          setAigcFeedback(msg);
        }
      } finally {
        if (seq === depthReqSeqRef.current) {
          setDepthPreviewLoading(false);
        }
      }
    },
    [
      controlMode,
      viewPreset,
      baseScopeMode,
      selectedBasePlotId,
      selectedBasePlotName,
      targetPlot.plot_id,
      targetPlot.name,
      customBbox,
    ]
  );

  // Auto-render DuckDB architectural white model whenever mode, view, scope, or project changes
  useEffect(() => {
    void handleGenerateDepthPreview({ silent: true });
  }, [
    activeProjectId,
    controlMode,
    viewPreset,
    baseScopeMode,
    selectedBasePlotId,
    selectedBasePlotName,
    customBbox,
    handleGenerateDepthPreview,
  ]);

  const handleSelectAllScope = useCallback(() => {
    setBaseScopeMode("all");
    setCustomBbox(null);
  }, []);

  const handleSelectPlotScope = useCallback((plotId: string, plotName: string) => {
    setSelectedBasePlotId(plotId);
    setSelectedBasePlotName(plotName);
    setCustomBbox(null);
    setBaseScopeMode("plot");
  }, []);

  const handleSelectCustomBbox = useCallback((bbox: [number, number, number, number]) => {
    setCustomBbox(bbox);
    setBaseScopeMode("bbox");
  }, []);

  const handleApplyWhiteModelSelection = useCallback(() => {
    if (generationMode === "text_only") {
      setGenerationMode("gis_guided");
      setStrictReference(true);
    }
    setPlanPickerOpen(false);
    setAigcFeedbackTone("success");
    setAigcFeedback(`已应用「${activeControlModeLabel} · ${activeBaseScopeLabel}」作为生图底图。`);
  }, [generationMode, activeControlModeLabel, activeBaseScopeLabel]);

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
          const res = await apiPost<any>("/api/v1/aigc/stage15/upload-reference", {
            filename: safeName,
            data_base64: dataUrl,
          });
          if (res?.file_path && res?.image_url) {
            added.push({
              path: String(res.file_path),
              url: buildApiUrl(String(res.image_url), true),
              name: safeName,
            });
          }
        }
        if (added.length > 0) {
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
    [generationMode, refineSource, uploadedRefs.length]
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
    const primaryBeforeUrl = visibleUploadedRefs[0]?.url || "";
    try {
      const payload: Record<string, any> = {
        plot_name: targetPlot.name,
        after_url: item.rawImageUrl || targetUrl,
      };
      if (primaryBeforeUrl) {
        payload.before_url = primaryBeforeUrl;
      }
      await apiPost("/api/v1/aigc/stage10/before-after", payload);
      setAfterImageUrl(item.imageUrl || buildApiUrl(targetUrl, true));
      if (primaryBeforeUrl) {
        setBeforeImageUrl(primaryBeforeUrl);
      }
      setAigcFeedbackTone("success");
      setAigcFeedback("已同步至改造前后卷帘对比。");
    } catch (err: any) {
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
      if (revision === promptRevision.current && result.polished_prompt) {
        setAigcPrompt(result.polished_prompt);
        if (result.negative_prompt) setAigcNegativePrompt(result.negative_prompt);
      }
    } catch (err: unknown) {
      setAigcFeedbackTone("error");
      setAigcFeedback(err instanceof Error ? err.message : "提示词润色失败，请重试。");
    } finally {
      setPolishingPrompt(false);
    }
  };

  const handleDispatchControlNetRender = async () => {
    if (renderingAigc) return;
    if (uploadingRef) {
      setAigcFeedbackTone("info");
      setAigcFeedback("参考图正在上传中，请稍候上传完成后再发起生成。");
      return;
    }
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

    setRenderingAigc(true);
    setRenderProgressMsg(isRefine ? "正在基于当前图微调..." : "正在提交生图任务...");
    setAigcFeedback(null);
    setInsufficientBalanceAlert(null);
    const shortSnippet = cleanPrompt.length > 20 ? `${cleanPrompt.slice(0, 20)}…` : cleanPrompt;
    const dims =
      aspectRatio === "16:9"
        ? { width: 1024, height: 576 }
        : aspectRatio === "4:3"
          ? { width: 1024, height: 768 }
          : aspectRatio === "3:4"
            ? { width: 768, height: 1024 }
            : aspectRatio === "9:16"
              ? { width: 576, height: 1024 }
              : { width: 896, height: 896 };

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

    try {
      const res = await apiPost<any>("/api/v1/aigc/stage15/render", {
        target_plot_id: baseScopeMode === "plot" ? (selectedBasePlotId || targetPlot.plot_id) : targetPlot.plot_id,
        target_plot_name: baseScopeMode === "plot" ? (selectedBasePlotName || targetPlot.name) : targetPlot.name,
        style_preset: isRefine ? "微调方案" : stylePreset || "自定义方案",
        provider: "auto",
        generation_mode: generationMode,
        verbatim_prompt: true,
        strict_reference: strictReference,
        gemini_model: selectedGeminiModel,
        aspect_ratio: aspectRatio,
        image_size: imageSize,
        base_image_path: !isRefine
          ? generationMode === "photo_guided"
            ? refPaths[0] || undefined
            : generationMode === "gis_guided"
              ? depthPreviewPath || undefined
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
            const jobRes = ev?.result || {};
            const finalRawUrl = String(jobRes.image_url || rawImgUrl);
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

            if (!isInsufficientBalance) {
              const newItem: RenderGalleryItem = {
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
              setAigcPrompt("");
              if (isRefine && outPath && cacheBusted && !fallbackReason) {
                setRefineSource({
                  title: shortSnippet,
                  imageUrl: cacheBusted,
                  outputPath: outPath,
                });
              }
            }
            const billingNote =
              jobRes.charged_yuan && jobRes.balance_yuan
                ? `｜实扣 ¥${jobRes.charged_yuan} · 余额 ¥${jobRes.balance_yuan}`
                : "";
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
                setAigcFeedback(`生图失败：${fallbackReason}`);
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
                `${isRefine ? "微调" : "生图"}失败：${errMessage || "后台任务异常终止，请查看作业队列日志或重试。"}`
              );
            }
            resolve();
          };

          streamCtrl = trackStream(
            streamSSE(
              `/api/v1/system/jobs/${encodeURIComponent(jobId)}/stream`,
              null,
              (ev) => {
                if (ev?.message) {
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
        setAigcFeedback("效果图已生成。");
      } else {
        setAigcFeedbackTone("error");
        setAigcFeedback("接口未返回图像地址，请检查 API 设置后重试。");
      }
    } catch (err: any) {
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
        setAigcFeedback(`${isRefine ? "微调" : "生图"}请求失败：${errMsg}`);
      }
    } finally {
      setRenderingAigc(false);
      setRenderProgressMsg("");
    }
  };

  return {
    activeBaseScopeLabel,
    activeControlModeLabel,
    activeStage10NodeTopic,
    afterImageUrl,
    aigcFeedback,
    aigcFeedbackTone,
    aigcNegativePrompt,
    aigcPrompt,
    aspectRatio,
    availableBasePlots,
    baseScopeMode,
    beforeAfterDeltas,
    beforeImageUrl,
    controlMode,
    controlNetWeight,
    copiedLightboxPrompt,
    currentLightboxIndex,
    customBbox,
    denoisingStrength,
    depthPreviewBldgCount,
    depthPreviewError,
    depthPreviewLoading,
    depthPreviewPath,
    depthPreviewUrl,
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
    selectedBasePlotId,
    selectedBasePlotName,
    selectedGeminiModel,
    setActiveStage10NodeTopic,
    setAfterImageUrl,
    setAigcFeedback,
    setAigcFeedbackTone,
    setAigcNegativePrompt,
    setAigcPrompt,
    setAspectRatio,
    setBaseScopeMode,
    setBeforeImageUrl,
    setControlMode,
    setControlNetWeight,
    setCustomBbox,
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
    viewPreset,
    visibleUploadedRefs,
  };
}
