import React,{ useCallback,useEffect,useMemo,useRef,useState } from "react";
import * as echarts from "echarts";
import {
ImageOff,Settings
} from "lucide-react";
import {
apiGet,
apiPost,
apiUpload,
buildApiUrl,pickLocalDirectory,
pickLocalFile,
resolveDroppedFilePath,
streamSSE
} from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import { ingestReceipt, readCatalog, readQuality, type AuditSummary } from "./assetAudit";
import type { FusedPlot,SpatialSyntaxSummary } from "../../types/api";
type DiagnosisInnerTab = "mpi" | "ai-report" | "special-analysis";
type ResourceAnalysisType = "culture" | "industry" | "population";
const VECTOR_FILE_EXTENSIONS = ["geojson", "json", "shp", "zip", "dxf", "kml", "kmz", "csv", "xlsx", "xls", "gpkg"];
export type LayerIngestType = "plots" | "buildings" | "landuse" | "roads" | "boundary" | "poi" | "traffic" | "gvi";

export const UD_FONT_FAMILY =
  '-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif';

const FROSTED_SUBBAR_STYLE: React.CSSProperties = {
  background: "rgba(255, 255, 255, 0.84)",
  backdropFilter: "saturate(180%) blur(20px)",
  WebkitBackdropFilter: "saturate(180%) blur(20px)",
  borderBottom: "1px solid rgba(15, 23, 42, 0.08)",
};

export const CARD_SURFACE_CLASS = "border-b border-[var(--sep-hairline)]";

interface StreetviewPointItem {
  id: string;
  point_id?: string;
  name?: string;
  lon?: number;
  lat?: number;
  gvi?: number | null;
  svf?: number | null;
  bvi?: number | null;
  image_urls?: Record<string, string>;
  directions?: Record<string, string>;
  images?: Record<string, string> | string[];
}

export const LAYER_INGEST_OPTIONS: Array<{ value: LayerIngestType; label: string }> = [
  { value: "boundary", label: "研究红线（推荐先导入）" },
  { value: "plots", label: "重点地块" },
  { value: "buildings", label: "建筑轮廓" },
  { value: "landuse", label: "现状用地" },
  { value: "roads", label: "道路网络" },
  { value: "poi", label: "兴趣点 Excel / CSV（Name / Lng / Lat）" },
  { value: "traffic", label: "交通观测 Excel / CSV" },
  { value: "gvi", label: "街景指标 Excel / CSV" },
];

// The scoring service returns partial component scores even when it cannot rank the project.
// Only that receipt can provide axes: no scoring from proxy fields or client-side defaults.
const RADAR_AXES = [
  ["土地开发潜力", "buildings", "area_m2", "far"],
  ["建筑更新迫切度", "buildings", "bcr", "avg_floor"],
  ["商业业态活力", "poi", "poi_count", "poi_density"],
  ["绿视与微气候", "gvi", "gvi_mean", "svf_mean"],
  ["交通可达性", "traffic", "syntax_int_mean", "traffic_load_mean"],
  ["公众舆情期望", "buildings", "nlp_sentiment_mean", "hist_bldg_count"],
] as const;

function readRadarEvidence(plot: FusedPlot | null, project: string, result: any) {
  const matches = plot && project && plot.project_id === project &&
    result?.project_id === project && result.active_project_id === project &&
    Number.isInteger(plot.project_version) && result.project_version === plot.project_version &&
    !!plot.observation_stamp && result.diagnosis_stamp === plot.observation_stamp &&
    !!plot.observation_id && plot.plot_id != null;
  const groups = matches ? [result.ranking, result.eligible_scores, result.incomplete] : [];
  const sameId = groups.flatMap(rows => Array.isArray(rows) ? rows : [])
    .filter(p => p?.plot_id != null && String(p.plot_id) === String(plot?.plot_id));
  const candidate = sameId.length === 1 ? sameId[0] : null;
  const row = candidate && candidate.name === plot?.name && candidate.project_id === project &&
    candidate.project_version === plot?.project_version && candidate.observation_id === plot?.observation_id &&
    (candidate.diagnosis_stamp == null || candidate.diagnosis_stamp === plot?.observation_stamp) &&
    Array.isArray(candidate.missing_layers) && Array.isArray(candidate.missing_observations)
      ? candidate : null;
  const valid = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n) && n >= 0 && n <= 100;
  const axes = RADAR_AXES.map(([name, layer, ...fields]) => {
    const score = row?.radar?.[name];
    const observed = row && !row.missing_layers.includes(layer) && fields.every(key =>
      !row.missing_observations.includes(key) && Number.isFinite(plot?.[key]));
    return { name, value: observed && valid(score) ? score : null };
  });
  const simulated = !!row && (result.simulated === true || row.simulated === true);
  const comparable = !!row && result.status === "ok" && result.comparable === true &&
    result.simulated === false && result.ranking.includes(row) && row.comparable === true &&
    row.simulated === false && row.diagnosis_stamp === result.diagnosis_stamp &&
    row.missing_layers.length === 0 && Array.isArray(row.missing_metrics) && !row.missing_metrics.length &&
    valid(row.mpi_score);
  const values = axes.flatMap(axis => axis.value === null ? [] : [axis.value]);
  return { axes, simulated, comparable, values, ready: comparable && values.length === RADAR_AXES.length };
}

export function formatFriendlyStreetviewError(rawMessage: string): string {
  const lower = rawMessage.toLowerCase();
  if (
    lower.includes("ak") ||
    lower.includes("401") ||
    lower.includes("403") ||
    rawMessage.includes("密钥") ||
    rawMessage.includes("权限")
  ) {
    return "尚未检测到有效的百度地图街景服务端密钥（AK），请点击「打开设置配置密钥」或在输入框填入个人 AK 后重试。";
  }
  if (lower.includes("fetch") || lower.includes("network") || lower.includes("timeout")) {
    return "在线街景服务连接超时，请检查网络连接或直接点击「挂载本地街景文件夹」使用实地调研照片。";
  }
  return "当前坐标暂未检索到全景影像采样点，可微调经纬度坐标、配置百度地图 AK 或挂载本地街景目录。";
}

interface StreetviewDirectionCardProps {
  code: "N" | "E" | "S" | "W";
  label: string;
  url: string;
  pointId: string;
  onOpenSettings: () => void;
}

export const StreetviewDirectionCard: React.FC<StreetviewDirectionCardProps> = ({
  code,
  label,
  url,
  pointId,
  onOpenSettings,
}) => {
  const [imgStatus, setImgStatus] = useState<"loading" | "ready" | "error">("loading");

  useEffect(() => {
    setImgStatus("loading");
  }, [url]);

  return (
    <div className="apple-surface-group flex flex-col overflow-hidden">
      <div className="flex items-center justify-between border-b border-[var(--separator)] bg-[var(--surface-primary)] px-3 py-1.5">
        <span className="text-[12px] font-medium text-[var(--label-primary)]">{label}</span>
        <span className="text-[11px] font-medium text-[var(--accent)] ud-tabular">
          {pointId} · {code}
        </span>
      </div>
      <div className="relative flex h-40 items-center justify-center overflow-hidden bg-[var(--surface-secondary)]">
        {url && imgStatus === "loading" && (
          <div className="absolute inset-0 z-10">
            <div className="ud-shimmer h-full w-full" />
          </div>
        )}
        {url && imgStatus !== "error" ? (
          <img
            src={url}
            alt={`${pointId}-${code}`}
            onLoad={() => setImgStatus("ready")}
            onError={() => setImgStatus("error")}
            className={`h-full w-full object-cover transition-opacity duration-300 ${
              imgStatus === "ready" ? "opacity-100" : "opacity-0"
            }`}
            loading="lazy"
          />
        ) : (
          <div className="space-y-2 px-4 text-center">
            <ImageOff className="mx-auto h-5 w-5 text-[var(--label-tertiary)]" />
            <div className="text-[11.5px] text-[var(--label-secondary)]">
              暂无本地街景照片
            </div>
            <button
              type="button"
              onClick={onOpenSettings}
              className="inline-flex items-center gap-1 rounded-[7px] border border-[var(--separator-opaque)] bg-white px-2.5 py-1 text-[11px] font-medium text-[var(--accent)] hover:bg-[var(--surface-secondary)]"
            >
              <Settings className="h-3 w-3" />
              <span>配置密钥</span>
            </button>
          </div>
        )}
      </div>
    </div>
  );
};
export function useSurveyWorkspace(currentTab: 'assets' | 'diagnosis') {
  const {
    activeProjectId,
    mvtRevision,
    navigateToStudio,
    setActiveSubTab,
    setActiveRoute,
    setSettingsOpen,
    fusedPlots,
    selectedPlotId,
    lockedTargetPlot,
    spatialSyntaxSummary,
    loading: storeLoading,
    osmContextMeta,
    projectViewport,
    mapDrawMode,
    syntaxScopePolygon,
    pendingUploadLayer,
    clearPendingUploadLayer,
    bumpMvtRevision,
    setMapDrawMode,
    setSyntaxScopePolygon,
    setSelectedPlotId,
    setMpiResult,
    lockTargetPlot,
    refreshFusedPlots,
    refreshSystemHud,
  } = useStudioStore();

  // Inner tab state for Diagnosis right panel
  const [diagInnerTab, setDiagInnerTab] = useState<DiagnosisInnerTab>("mpi");

  // Stage 04: Space Syntax computation state & custom scope options
  const [runningSyntax, setRunningSyntax] = useState<boolean>(false);
  const [syntaxToast, setSyntaxToast] = useState<string>("");
  const [syntaxError, setSyntaxError] = useState<string>("");
  const [syntaxScopeMode, setSyntaxScopeMode] = useState<"full" | "boundary" | "custom_polygon">("full");
  const [syntaxBufferM, setSyntaxBufferM] = useState<number>(0);
  const [syntaxIncludeOsm, setSyntaxIncludeOsm] = useState<boolean>(false);
  const [syntaxIncludeFootpaths, setSyntaxIncludeFootpaths] = useState<boolean>(true);

  // Sync OSM road-fusion checkbox whenever OSM context mounts/unmounts or active project switches
  useEffect(() => {
    setSyntaxIncludeOsm(Boolean(osmContextMeta?.mounted));
  }, [osmContextMeta?.mounted, activeProjectId]);

  useEffect(() => {
    setSyntaxToast("");
    setSyntaxError("");
    setRunningSyntax(false);
    setSyntaxScopeMode("full");
    setSyntaxBufferM(0);
    setAiReportText("");
    setResourceTexts({ culture: "", industry: "", population: "" });
    setPlotOverrides({});
    setIngestStatusMsg("");
  }, [activeProjectId]);

  // Stage 05: AHP 5 weight sliders
  const [ahpWeights, setAhpWeights] = useState({
    far_gap: 0.25,
    urgency: 0.22,
    poi_vitality: 0.18,
    green_svf: 0.15,
    syntax_access: 0.20,
  });

  // Per-plot What-if metric override inputs (FAR, BCR, GVI)
  const [plotOverrides, setPlotOverrides] = useState<
    Record<string, { far?: number; bcr?: number; gvi?: number }>
  >({});
  const [computingMpi, setComputingMpi] = useState<boolean>(false);

  // Stage 04/05 SSE: AI Spatial Diagnosis Report
  const [aiReportText, setAiReportText] = useState<string>("");
  const [aiReportStreaming, setAiReportStreaming] = useState<boolean>(false);
  const [aiReportNeedsKeyHint, setAiReportNeedsKeyHint] = useState<boolean>(false);
  const [copiedReport, setCopiedReport] = useState<boolean>(false);
  const aiReportAbortRef = useRef<AbortController | null>(null);

  // Stage 04 SSE: Culture / Industry / Population Resource Analysis
  const [activeResourceType, setActiveResourceType] =
    useState<ResourceAnalysisType>("culture");
  const [resourceTexts, setResourceTexts] = useState<
    Record<ResourceAnalysisType, string>
  >({
    culture: "",
    industry: "",
    population: "",
  });
  const [resourceStreaming, setResourceStreaming] = useState<boolean>(false);
  const resourceAbortRef = useRef<AbortController | null>(null);

  // Abort active WB1 SSE streams cleanly on unmount
  useEffect(() => {
    return () => {
      aiReportAbortRef.current?.abort();
      resourceAbortRef.current?.abort();
    };
  }, []);

  // Stage 00-03 Assets sub-view states
  const [ingestLayerType, selectLayer] = useState<LayerIngestType>("boundary");
  const [sourceCrs, setSourceCrs] = useState("");
  const userPickedLayerRef = useRef<string | null>(null);
  const setIngestLayerType = useCallback((layer: LayerIngestType) => {
    userPickedLayerRef.current = activeProjectId;
    selectLayer(layer);
    setSourceCrs("");
  }, [activeProjectId]);
  const [mpiNotice, setMpiNotice] = useState("");
  const [ingestStatusMsg, setIngestStatusMsg] = useState<string>("");
  const [ingesting, setIngesting] = useState<boolean>(false);
  const [dragActive, setDragActive] = useState<boolean>(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Default to "boundary" whenever the active project has no verified boundary yet
  useEffect(() => {
    if (userPickedLayerRef.current === activeProjectId) return;
    const hasBoundary =
      projectViewport?.project_id === activeProjectId &&
      projectViewport?.fit_source === "boundary" &&
      Boolean(projectViewport?.fit_revision);
    selectLayer(hasBoundary ? "plots" : "boundary");
  }, [activeProjectId, projectViewport?.project_id, projectViewport?.fit_source, projectViewport?.fit_revision]);

  // Consume uiActionBus import_layer requests
  useEffect(() => {
    if (!pendingUploadLayer) return;
    const validLayers: LayerIngestType[] = ["boundary", "plots", "buildings", "landuse", "roads", "poi", "traffic", "gvi"];
    const nextLayer: LayerIngestType = validLayers.includes(pendingUploadLayer as LayerIngestType)
      ? (pendingUploadLayer as LayerIngestType)
      : "boundary";
    userPickedLayerRef.current = activeProjectId;
    selectLayer(nextLayer);
    setSourceCrs("");
    clearPendingUploadLayer();
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("ud:focus-upload-layer", { detail: { layer: nextLayer } }));
    }
  }, [pendingUploadLayer, activeProjectId, clearPendingUploadLayer]);

  // Stage 01: 16 Categories Catalog
  const [catalog, setCatalog] = useState<ReturnType<typeof readCatalog>>({ items: [], extra: [] });
  const { items: assetCatalog, extra: additionalLayers } = catalog;
  const [catalogError, setCatalogError] = useState("");
  const [loadingCatalog, setLoadingCatalog] = useState(false);
  const [qualityReports, setQualityReports] = useState<ReturnType<typeof readQuality>["rows"]>([]);
  const [qualitySummary, setQualitySummary] = useState<AuditSummary | null>(null);
  const [runningQuality, setRunningQuality] = useState(false);
  const catalogSeq = useRef(0);
  const qualitySeq = useRef(0);

  // Stage 03: MarkItDown & 4-Direction Streetview Inspector
  const [documentTool, setDocumentTool] = useState<"text" | "street">("text");
  const [markitdownInputText, setMarkitdownInputText] = useState("");
  const [markitdownError, setMarkitdownError] = useState("");
  const extraction = useRef<symbol | null>(null);
  const [markitdownResult, setMarkitdownResult] = useState<{
    markdown: string;
    keywords: string[];
    partial: boolean;
  } | null>(null);
  const [runningMarkitdown, setRunningMarkitdown] = useState<boolean>(false);

  const [streetviewPoints, setStreetviewPoints] = useState<StreetviewPointItem[]>([]);
  const [selectedSvPointId, setSelectedSvPointId] = useState<string>("Point_1");
  const [baiduAkInput, setBaiduAkInput] = useState<string>("");
  const [svHasBaiduAk, setSvHasBaiduAk] = useState<boolean>(false);
  const [svDirPath, setSvDirPath] = useState<string>("");
  const [svFetchLon, setSvFetchLon] = useState<string>("");
  const [svFetchLat, setSvFetchLat] = useState<string>("");
  const [svFetching, setSvFetching] = useState<boolean>(false);
  const [svFeedback, setSvFeedback] = useState<string>("");
  const [svErrorNeedsKey, setSvErrorNeedsKey] = useState<boolean>(false);

  // Stage 14: Datav dual mode
  
  // ECharts 5 Radar container & persistent instance ref
  const radarContainerRef = useRef<HTMLDivElement | null>(null);
  const radarChartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    catalogSeq.current++;
    qualitySeq.current++;
    setCatalog({ items: [], extra: [] });
    setCatalogError("");
    setLoadingCatalog(false);
    setRunningQuality(false);
    setIngestStatusMsg("");
    setSvDirPath("");
    setQualityReports([]);
    setQualitySummary(null);
    setStreetviewPoints([]);
    setMarkitdownResult(null);
    setMarkitdownInputText("");
    setMarkitdownError("");
    setRunningMarkitdown(false);
    setDocumentTool("text");
    setBaiduAkInput("");
    setSvFeedback("");
    setSvHasBaiduAk(false);
    setSvErrorNeedsKey(false);
    setSvFetchLon("");
    setSvFetchLat("");
    setSourceCrs("");
    setMpiNotice("");
    return () => { extraction.current = null; };
  }, [activeProjectId]);

  // Initial load of plots if empty
  useEffect(() => {
    if (fusedPlots.length === 0) {
      refreshFusedPlots();
    }
  }, [fusedPlots.length, refreshFusedPlots]);

  const activePlot: FusedPlot | null = useMemo(() => {
    const id = String(selectedPlotId ?? "").trim();
    return id ? fusedPlots.find(p => String(p.plot_id) === id) ?? null : null;
  }, [selectedPlotId, fusedPlots]);

  const activeOverride = useMemo(() => {
    if (!activePlot) return {};
    return plotOverrides[activePlot.plot_id] || {};
  }, [activePlot, plotOverrides]);

  // Sorted plot list by MPI score
  const rankedPlots = useMemo(() => {
    return [...fusedPlots].sort(
      (a, b) => Number(b.mpi_score ?? 0) - Number(a.mpi_score ?? 0)
    );
  }, [fusedPlots]);

  const [settingDesign, setSettingDesign] = useState(false);
  const [designError, setDesignError] = useState(false);
  useEffect(() => setDesignError(false), [activeProjectId, selectedPlotId, mvtRevision]);
  const handleDesignPlot = async (plot: FusedPlot) => {
    if (settingDesign) return;
    const live = useStudioStore.getState();
    if (live.activeProjectId !== activeProjectId || live.mvtRevision !== mvtRevision ||
        String(live.selectedPlotId) !== String(plot.plot_id)) return;
    if (live.lockedTargetPlot?.project_id === activeProjectId &&
        String(live.lockedTargetPlot?.plot_id) === String(plot.plot_id)) {
      setActiveRoute("wb2", "strategy");
      return;
    }
    setSettingDesign(true);
    setDesignError(false);
    try {
      const applied = await lockTargetPlot(plot);
      const current = useStudioStore.getState();
      if (!applied && current.activeProjectId === activeProjectId && current.mvtRevision === mvtRevision &&
          String(current.selectedPlotId) === String(plot.plot_id)) setDesignError(true);
    } finally {
      setSettingDesign(false);
    }
  };

  // Stage 04: Run Exact O(N)-RAM Multi-Radius Space Syntax with Optional Scope & OSM Fusion
  const handleRunSpatialSyntax = useCallback(async () => {
    setSyntaxError("");
    setSyntaxToast("");
    if (syntaxScopeMode === "custom_polygon" && !syntaxScopePolygon) {
      setSyntaxError("请先点击「在地图上手绘范围」，在 3D 地图上绘制并确认闭合多边形。");
      return;
    }
    let revision = mvtRevision;
    const id = Symbol();
    const current = () => {
      const state = useStudioStore.getState();
      return state.activeProjectId === activeProjectId && state.mvtRevision === revision && state.syntaxRun?.id === id;
    };
    const run = { id, project: activeProjectId, revision };
    useStudioStore.setState({syntaxRun: run, spatialSyntaxSummary: null});
    setRunningSyntax(true);
    try {
      const res = await apiPost<any>("/api/v1/diagnosis/spatial-syntax/run", {
        project_id: activeProjectId,
        scope_mode: syntaxScopeMode,
        scope_polygon: syntaxScopeMode === "custom_polygon" ? syntaxScopePolygon : undefined,
        buffer_m: syntaxScopeMode === "full" ? 0 : syntaxBufferM,
        include_osm_context: Boolean(syntaxIncludeOsm && osmContextMeta?.mounted),
        include_footpaths: syntaxIncludeFootpaths,
      });
      if (!current()) return;
      const summary: SpatialSyntaxSummary = res?.summary;
      if (res.status !== "ok" || summary?.project_id !== activeProjectId ||
          !Number.isSafeInteger(summary.project_version) || summary.project_version !== res.project_version ||
          !summary.diagnosis_stamp) throw Error("工程数据已变化，请刷新后重新计算。");
      // Even an empty solve advances the data revision and invalidates the previous layer.
      // The viewport and persisted receipt are independent reads from the live project.
      // A late solve must not color a different generation, even after switching away and back.
      bumpMvtRevision(summary.project_version);
      revision = useStudioStore.getState().mvtRevision;
      useStudioStore.setState({syntaxRun:{...run,revision}});
      await refreshFusedPlots(true);
      if (!current()) return;
      const data = res.geojson;
      if (!(summary.total_segments > 0) || data?.type !== "FeatureCollection" ||
          data.features?.length !== summary.total_segments)
        throw Error("本次范围没有完整的路段结果，请检查范围与路网。");

      const { spatialSyntaxSummary: saved, projectViewport: view } = useStudioStore.getState();
      if (view?.project_id !== activeProjectId || view.project_version !== summary.project_version ||
          saved?.project_id !== activeProjectId || saved.project_version !== summary.project_version ||
          saved.diagnosis_stamp !== summary.diagnosis_stamp || saved.total_segments !== summary.total_segments)
        throw Error("本次结果与当前工程不一致，未显示句法路网，请重新计算。");
      useStudioStore.setState({syntaxRun:{...run,revision,result:{stamp:saved.diagnosis_stamp,data}}});
      const modeLabel =
        syntaxScopeMode === "boundary"
          ? `研究红线${syntaxBufferM > 0 ? ` (+${syntaxBufferM}m 缓冲)` : ""}`
          : syntaxScopeMode === "custom_polygon"
          ? `地图手绘范围${syntaxBufferM > 0 ? ` (+${syntaxBufferM}m 缓冲)` : ""}`
          : "项目全路网";
      const stitchTxt =
        Number(summary?.stitched_crossings || 0) > 0
          ? `，跨源桥接 ${summary.stitched_crossings} 处路口`
          : "";
      setSyntaxToast(
        `已完成「${modeLabel}」${Number(summary?.total_segments || 0).toLocaleString()} 段路网空间句法解算${stitchTxt}。`
      );
    } catch (err: any) {
      if (current()) {
        useStudioStore.setState({spatialSyntaxSummary:null});
        setSyntaxError(err instanceof Error ? err.message : "空间句法计算失败，请检查所选范围与路网数据。");
      }
    } finally {
      const state = useStudioStore.getState();
      if (state.activeProjectId === activeProjectId && (!state.syntaxRun || state.syntaxRun.id === id))
        setRunningSyntax(false);
    }
  }, [
    activeProjectId,
    mvtRevision,
    syntaxScopeMode,
    syntaxScopePolygon,
    syntaxBufferM,
    syntaxIncludeOsm,
    syntaxIncludeFootpaths,
    osmContextMeta,
    bumpMvtRevision,
    refreshFusedPlots,
  ]);

  // An effect owns one debounced request. Retiring it also retires late completions,
  // including switching away from a project and back to the same ID.
  const canScore = currentTab === "diagnosis" && fusedPlots.length > 0;
  // setMpiResult only changes presentation scores, not the identity of these observations.
  const observationKey = useMemo(() => JSON.stringify(fusedPlots.map(p => [
    p.plot_id, p.observation_id, p.observation_stamp,
  ])), [fusedPlots]);
  const requestKey = useMemo(() => ({}), [
    activeProjectId, mvtRevision, canScore, ahpWeights, plotOverrides, observationKey,
  ]);
  const [receipt, setReceipt] = useState<{ key: object; data: unknown } | null>(null);
  const radarEvidence = useMemo(() => readRadarEvidence(activePlot, activeProjectId,
    receipt?.key === requestKey ? receipt.data : null), [activePlot, activeProjectId, receipt, requestKey]);
  useEffect(() => {
    setComputingMpi(false);
    if (!canScore || !activeProjectId) return;
    let retired = false;
    const current = () => !retired && useStudioStore.getState().activeProjectId === activeProjectId &&
      useStudioStore.getState().mvtRevision === mvtRevision;
    const timer = window.setTimeout(async () => {
      if (!current()) return;
      setComputingMpi(true);
      try {
        const res = await apiPost<any>("/api/v1/diagnosis/mpi/compute", {
          project_id: activeProjectId, weights: ahpWeights, overrides: plotOverrides,
        });
        if (!current()) return;
        if (res?.project_id !== activeProjectId || !["ok", "missing_data"].includes(res.status) ||
            !Array.isArray(res.ranking)) throw Error("Invalid MPI receipt");
        setReceipt({ key: requestKey, data: res });
        setMpiNotice(res.message || "");
        setMpiResult({ ...res, top_plot: res.ranking[0] ?? null });
      } catch {
        if (current()) setMpiNotice("地块评分未更新，请检查工程数据和本地服务。");
      } finally {
        if (current()) setComputingMpi(false);
      }
    }, 220);
    return () => {
      retired = true;
      window.clearTimeout(timer);
    };
  }, [activeProjectId, mvtRevision, canScore, ahpWeights, plotOverrides, setMpiResult, requestKey]);

  // ECharts 5 Lifecycle + ResizeObserver cleanup (mount once per tab view, zero memory leaks)
  useEffect(() => {
    if (!radarEvidence.ready || currentTab !== "diagnosis" || diagInnerTab !== "mpi") return;
    const el = radarContainerRef.current;
    if (!el) return;

    const chart = echarts.init(el);
    radarChartRef.current = chart;

    let rafId = 0;
    const resizeObserver =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => {
            cancelAnimationFrame(rafId);
            rafId = requestAnimationFrame(() => {
              if (!chart.isDisposed()) {
                chart.resize();
              }
            });
          })
        : null;
    resizeObserver?.observe(el);

    const handleWindowResize = () => {
      if (!chart.isDisposed()) chart.resize();
    };
    window.addEventListener("resize", handleWindowResize);

    return () => {
      cancelAnimationFrame(rafId);
      resizeObserver?.disconnect();
      window.removeEventListener("resize", handleWindowResize);
      radarChartRef.current = null;
      chart.dispose();
    };
  }, [currentTab, diagInnerTab, radarEvidence.ready]);

  // ECharts 5 Smooth Option Updates: 6-Dimension Diagnostic Radar Chart
  useEffect(() => {
    if (currentTab !== "diagnosis" || diagInnerTab !== "mpi") return;
    const chart = radarChartRef.current;
    if (!chart || chart.isDisposed()) return;

    if (!radarEvidence.ready) return;
    const plotLabel = activePlot?.name || "当前选中地块";

    chart.setOption({
      backgroundColor: "transparent",
      animation: true,
      animationDuration: 420,
      animationEasing: "cubicOut",
      animationDurationUpdate: 300,
      animationEasingUpdate: "cubicOut",
      textStyle: {
        fontFamily: UD_FONT_FAMILY,
      },
      tooltip: {
        backgroundColor: "rgba(255, 255, 255, 0.94)",
        borderColor: "rgba(15, 23, 42, 0.08)",
        borderWidth: 1,
        borderRadius: 12,
        padding: [10, 14],
        extraCssText:
          "backdrop-filter: saturate(180%) blur(18px); -webkit-backdrop-filter: saturate(180%) blur(18px); box-shadow: 0 12px 28px rgba(15, 23, 42, 0.10), 0 2px 6px rgba(15, 23, 42, 0.04);",
        textStyle: {
          color: "#1d1d1f",
          fontSize: 12,
          fontFamily: UD_FONT_FAMILY,
        },
      },
      legend: {
        bottom: 0,
        itemWidth: 12,
        itemHeight: 8,
        textStyle: {
          color: "#515154",
          fontSize: 11,
          fontFamily: UD_FONT_FAMILY,
        },
        data: [plotLabel],
      },
      radar: {
        radius: "60%",
        center: ["50%", "44%"],
        nameGap: 9,
        indicator: radarEvidence.axes.map(({ name }) => ({ name, max: 100 })),
        axisName: {
          color: "#1d1d1f",
          fontSize: 11,
          fontWeight: 600,
          fontFamily: UD_FONT_FAMILY,
        },
        splitArea: {
          areaStyle: {
            color: ["rgba(245, 246, 248, 0.72)", "rgba(255, 255, 255, 0.95)"],
          },
        },
        splitLine: { lineStyle: { color: "rgba(15, 23, 42, 0.08)" } },
        axisLine: { lineStyle: { color: "rgba(15, 23, 42, 0.09)" } },
      },
      series: [
        {
          type: "radar",
          symbolSize: 5,
          data: [
            {
              value: radarEvidence.values,
              name: plotLabel,
              areaStyle: { color: "rgba(0, 113, 227, 0.18)" },
              lineStyle: { color: "#0071e3", width: 2.2 },
              itemStyle: { color: "#0071e3" },
            },
          ],
        },
      ],
    }, true);
  }, [currentTab, diagInnerTab, activePlot, radarEvidence]);

  // Stage 04/05 SSE: Stream AI Spatial Diagnosis Report
  const handleStreamAiReport = useCallback(() => {
    aiReportAbortRef.current?.abort();
    setAiReportText("");
    setAiReportNeedsKeyHint(false);
    setAiReportStreaming(true);

    aiReportAbortRef.current = streamSSE(
      "/api/v1/diagnosis/ai-report/stream",
      {
        project_id: activeProjectId,
        target_plot_id: activePlot?.plot_id,
        weights: ahpWeights,
      },
      (data) => {
        if (data && typeof data === "object" && data.type === "done") {
          return;
        }
        const chunk =
          data?.chunk ??
          data?.delta ??
          data?.content ??
          data?.text ??
          (typeof data === "string" ? data : "");
        if (chunk) {
          setAiReportText((prev) => prev + String(chunk));
        }
      },
      () => {
        setAiReportStreaming(false);
      },
      (err) => {
        setAiReportStreaming(false);
        const errMsg = err instanceof Error ? err.message : String(err || "");
        if (errMsg.includes("缺少诊断图层") || errMsg.includes("422")) {
          setAiReportNeedsKeyHint(false);
          setAiReportText(`### 无法生成诊断报告\n\n> ${errMsg}`);
          return;
        }
        setAiReportNeedsKeyHint(true);
        setAiReportText(
          (prev) =>
            prev ||
            `### 无法生成 AI 诊断报告\n\n> ${
              errMsg || "未连接 AI 大模型服务"
            }\n\n请点击下方「打开设置配置密钥」，一键登录 UrbanDraw 云端账号或填写个人 API Key / 本地 Ollama 后重试。`
        );
      }
    );
  }, [activeProjectId, activePlot, ahpWeights]);

  // Stage 04 SSE: Stream Culture / Industry / Population Resource Analysis
  const handleStreamResourceAnalysis = useCallback(
    (analysisType: ResourceAnalysisType) => {
      resourceAbortRef.current?.abort();
      setActiveResourceType(analysisType);
      setResourceTexts((prev) => ({ ...prev, [analysisType]: "" }));
      setResourceStreaming(true);

      resourceAbortRef.current = streamSSE(
        "/api/v1/diagnosis/resource-analysis/stream",
        {
          project_id: activeProjectId,
          analysis_type: analysisType,
          target_plot_id: activePlot?.plot_id,
        },
        (data) => {
          if (data && typeof data === "object" && data.type === "done") {
            return;
          }
          const chunk =
            data?.chunk ??
            data?.delta ??
            data?.content ??
            data?.text ??
            (typeof data === "string" ? data : "");
          if (chunk) {
            setResourceTexts((prev) => ({
              ...prev,
              [analysisType]: prev[analysisType] + String(chunk),
            }));
          }
        },
        () => {
          setResourceStreaming(false);
        },
        (err) => {
          setResourceStreaming(false);
          const errMsg = err instanceof Error ? err.message : String(err || "未连接 AI 大模型服务");
          setResourceTexts((prev) => ({
            ...prev,
            [analysisType]:
              prev[analysisType] ||
              `### 无法生成专项分析\n\n> ${errMsg}\n\n请先在左下角「设置」（Ctrl+,）中一键登录 UrbanDraw 云端账号，或配置个人 API Key / 本地 Ollama 后重试。`,
          }));
        }
      );
    },
    [activeProjectId, activePlot]
  );

  // Load Assets Catalog & Streetview Points when switching to "assets" tab
  const loadAssetsCatalogAndStreetview = useCallback(async () => {
    if (activeProjectId !== useStudioStore.getState().activeProjectId) return;
    const seq = ++catalogSeq.current;
    qualitySeq.current++;
    setRunningQuality(false);
    setQualityReports([]);
    setQualitySummary(null);
    setCatalogError("");
    setLoadingCatalog(true);
    try {
      const [catRes, svRes] = await Promise.allSettled([
        apiGet<any>("/api/v1/assets/catalog"),
        apiGet<any>("/api/v1/assets/streetview/points"),
      ]);

      if (seq !== catalogSeq.current || activeProjectId !== useStudioStore.getState().activeProjectId) return;
      if (catRes.status !== "fulfilled") throw Error("目录读取失败");
      setCatalog(readCatalog(catRes.value, activeProjectId));

      if (svRes.status === "fulfilled" && svRes.value) {
        setSvHasBaiduAk(Boolean(svRes.value?.has_baidu_ak));
        if (svRes.value?.streetview_dir) {
          setSvDirPath(String(svRes.value.streetview_dir));
        }
        const pts: StreetviewPointItem[] = Array.isArray(svRes.value?.points)
          ? svRes.value.points
          : Array.isArray(svRes.value)
          ? svRes.value
          : [];
        setStreetviewPoints(pts);
        if (pts.length > 0) {
          const firstId = pts[0].id || pts[0].point_id || "Point_1";
          setSelectedSvPointId(String(firstId));
        }
      }
    } catch {
      if (seq !== catalogSeq.current || activeProjectId !== useStudioStore.getState().activeProjectId) return;
      setCatalog({ items: [], extra: [] });
      setCatalogError("无法读取当前工程的资料清单，请刷新重试。");
    } finally {
      if (seq === catalogSeq.current) setLoadingCatalog(false);
    }
  }, [activeProjectId]);

  useEffect(() => {
    if (currentTab === "assets") {
      loadAssetsCatalogAndStreetview();
    }
  }, [currentTab, activeProjectId, loadAssetsCatalogAndStreetview]);

  // Share the picker, ingest and refresh path between the canvas shortcut and the inspector.
  // A picker owns its original project, layer and CRS, never the next React render's selection.
  const picker = useRef<symbol | null>(null);
  const upload = useRef<symbol | null>(null);
  const fileTarget = useRef<{ project: string; layer: LayerIngestType; crs: string } | null>(null);
  useEffect(() => {
    setIngesting(false);
    return () => { picker.current = null; upload.current = null; fileTarget.current = null; };
  }, [activeProjectId]);

  const ingestVector = useCallback(async (file: File | string, layer: LayerIngestType, crs: string) => {
    if (upload.current || !activeProjectId || activeProjectId !== useStudioStore.getState().activeProjectId) return;
    const token = Symbol();
    upload.current = token;
    const current = () => upload.current === token && activeProjectId === useStudioStore.getState().activeProjectId;
    setIngesting(true);
    setIngestStatusMsg(layer === "boundary" ? "正在校验研究红线…" : "正在校验并导入图层…");
    try {
      let res;
      if (typeof file === "string") {
        res = await apiPost<any>("/api/v1/assets/ingest/local", {
          project_id: activeProjectId, file_path: file, layer_type: layer, source_crs: crs.trim() || undefined,
        });
      } else {
        const form = new FormData();
        form.append("file", file);
        form.append("layer_type", layer);
        form.append("project_id", activeProjectId);
        if (crs.trim()) form.append("source_crs", crs.trim());
        res = await apiUpload<any>("/api/v1/assets/ingest/upload", form);
      }
      if (!current()) return;
      if (res?.status !== "ok" || res.project_id !== activeProjectId || res.layer_type !== layer)
        throw new Error("回执中的工程或图层不匹配，请核对后再操作。");
      setIngestStatusMsg(ingestReceipt(res, layer));
      bumpMvtRevision(Number(res.project_version || 0) || undefined);
      await Promise.all([refreshFusedPlots(true), refreshSystemHud(), loadAssetsCatalogAndStreetview()]);
    } catch (error) {
      if (current()) setIngestStatusMsg(error instanceof Error ? error.message : "矢量文件导入失败。");
    } finally {
      if (current()) {
        upload.current = null;
        setIngesting(false);
      }
    }
  }, [activeProjectId, bumpMvtRevision, refreshFusedPlots, refreshSystemHud, loadAssetsCatalogAndStreetview]);

  const handlePickNativeLocalFile = useCallback(async (target?: "boundary") => {
    if (ingesting || picker.current || upload.current || activeProjectId !== useStudioStore.getState().activeProjectId) return;
    // The map shortcut never inherits a hidden panel hint. A picker owns its
    // captured hint even in the browser fallback; cancelling cannot leave it armed.
    const layer = target ?? ingestLayerType;
    const crs = target ? "" : sourceCrs;
    setSourceCrs("");
    if (!window.udDesktop?.pickFile) {
      const input = fileInputRef.current;
      if (!input) return;
      fileTarget.current = { project: activeProjectId, layer, crs };
      input.value = "";
      input.click();
      return;
    }
    const token = Symbol();
    picker.current = token;
    try {
      const paths = await pickLocalFile({
        title: layer === "boundary" ? "选择研究红线 · 校验通过后替换当前工程红线" : "选择本地规划矢量 / SHP / GeoJSON / DXF / KML / Excel / CSV 文件",
        filters: [{ name: "空间矢量与规划数据", extensions: VECTOR_FILE_EXTENSIONS }],
      });
      if (picker.current === token && paths?.[0]) await ingestVector(paths[0], layer, crs);
    } catch {
      if (picker.current === token) setIngestStatusMsg("无法打开本地文件选择器。");
    } finally {
      if (picker.current === token) picker.current = null;
    }
  }, [activeProjectId, ingestLayerType, sourceCrs, ingesting, ingestVector]);

  const handlePickerFiles = useCallback((files: FileList | null) => {
    const target = fileTarget.current;
    fileTarget.current = null;
    const file = files?.[0];
    if (!file || target?.project !== activeProjectId) return;
    return ingestVector(resolveDroppedFilePath(file) || file, target.layer, target.crs);
  }, [activeProjectId, ingestVector]);

  // File picker, pasted text and a deliberate legacy drop share one scoped
  // request. Neither cancel nor malformed responses may generate analysis.
  const extractDocument = useCallback(async (source: "picker" | "text" | File) => {
    if (extraction.current || !activeProjectId || activeProjectId !== useStudioStore.getState().activeProjectId) return;
    const token = Symbol();
    extraction.current = token;
    const current = () => extraction.current === token && activeProjectId === useStudioStore.getState().activeProjectId;
    try {
      let path: string | undefined;
      if (source === "picker") {
        const selected = await pickLocalFile({
          title: "选择规划文本或调研纪要",
          filters: [{ name: "规划文档", extensions: ["pdf", "docx", "doc", "md", "txt", "csv"] }],
        });
        if (!current() || !selected?.[0]) return;
        path = selected[0];
      } else if (source !== "text") {
        path = resolveDroppedFilePath(source) || undefined;
      }
      if (!current()) return;
      setMarkitdownResult(null);
      setMarkitdownError("");
      if (source === "text" && !markitdownInputText.trim()) {
        setMarkitdownError("请先粘贴规划文本，或选择文档。");
        return;
      }
      setRunningMarkitdown(true);
      const endpoint = "/api/v1/assets/markitdown";
      let result: Record<string, unknown>;
      if (typeof source !== "string" && !path) {
        const form = new FormData();
        form.append("file", source);
        form.append("project_id", activeProjectId);
        result = await apiUpload(endpoint, form);
      } else {
        result = await apiPost(endpoint, {
          project_id: activeProjectId, ...(path ? { file_path: path } : { text: markitdownInputText }),
        });
      }
      if (!current()) return;
      const { markdown, keywords, parse_status: status } = result;
      const text = typeof markdown === "string" ? markdown.toLowerCase() : "";
      if (result.status !== "ok" || result.project_id !== activeProjectId ||
          (status !== "parsed" && status !== "partial") || typeof markdown !== "string" || !markdown.trim() ||
          !Array.isArray(keywords) || !keywords.every(word => typeof word === "string" && word.trim() &&
            text.includes(word.toLowerCase()))) {
        throw new Error("Invalid extraction receipt");
      }
      setMarkitdownResult({ markdown, keywords, partial: status === "partial" });
      void Promise.resolve().then(() => refreshSystemHud()).catch(() => {});
    } catch {
      if (!current()) return;
      setMarkitdownResult(null);
      setMarkitdownError("未取得有效的提取结果，请核对当前工程和文档后重试。扫描件请先做 OCR。");
    } finally {
      if (current()) {
        extraction.current = null;
        setRunningMarkitdown(false);
      }
    }
  }, [activeProjectId, markitdownInputText, refreshSystemHud]);

  const handleRunMarkitdown = useCallback(
    (useFilePicker = false) => extractDocument(useFilePicker ? "picker" : "text"),
    [extractDocument]
  );

  // Stage 00: Handle Drag & Drop or File Input Upload
  const handleFilesSelected = useCallback(
    async (files: FileList | null, target?: "boundary" | "intake") => {
      if (!files || files.length === 0 || ingesting || picker.current || upload.current ||
          activeProjectId !== useStudioStore.getState().activeProjectId) return;
      const file = files[0];
      const crs = target === "intake" ? sourceCrs : "";
      setSourceCrs("");
      if (crs.trim() && files.length !== 1) return setIngestStatusMsg("手动源坐标系仅适用于单个文件，请重新选择。");
      if (target === "boundary") {
        if (files.length !== 1) return setIngestStatusMsg("一次只能拖入一个研究红线文件。");
        const extension = file.name.slice(file.name.lastIndexOf(".") + 1).toLowerCase();
        if (!file.name.includes(".") || !VECTOR_FILE_EXTENSIONS.includes(extension))
          return setIngestStatusMsg("不支持该红线格式，请使用 " + VECTOR_FILE_EXTENSIONS.join(" / ") + " 面数据。");
        if (!file.size) return setIngestStatusMsg("不能导入空文件，请选择包含研究红线的面数据。");
      }
      if (/\.(pdf|docx?|md|txt)$/i.test(file.name)) {
        setDocumentTool("text");
        navigateToStudio("site", "documents");
        return extractDocument(file);
      }

      await ingestVector(resolveDroppedFilePath(file) || file, target === "boundary" ? target : ingestLayerType, crs);
    },
    [activeProjectId, sourceCrs, navigateToStudio, ingestLayerType, extractDocument, ingestVector, ingesting]
  );

  // Stage 00: Restore Default Changchun Project
  const handleRestoreDefault = useCallback(async () => {
    setIngesting(true);
    setIngestStatusMsg("正在恢复长春市历史文化街区默认示范工程全量空间底座...");
    try {
      const res = await apiPost<any>("/api/v1/assets/ingest/restore-default", {
        project_id: activeProjectId,
      });
      bumpMvtRevision(Number(res?.project_version || 0) || undefined);
      setIngestStatusMsg(
        res?.message ||
          "已切换至示范项目，请刷新查看当前图层。"
      );
      await Promise.all([
        refreshFusedPlots(true),
        refreshSystemHud(),
        loadAssetsCatalogAndStreetview(),
      ]);
    } catch (err: any) {
      setIngestStatusMsg(err instanceof Error ? `恢复默认底座失败：${err.message}` : "恢复默认底座失败，请检查本地服务状态。");
    } finally {
      setIngesting(false);
    }
  }, [
    activeProjectId,
    bumpMvtRevision,
    refreshFusedPlots,
    refreshSystemHud,
    loadAssetsCatalogAndStreetview,
  ]);

  // Stage 02: Run Global WGS-84 Spatial Quality Check
  const handleRunQualityCheck = useCallback(async () => {
    const seq = ++qualitySeq.current;
    const current = () => seq === qualitySeq.current && activeProjectId === useStudioStore.getState().activeProjectId;
    setRunningQuality(true);
    setQualitySummary(null);
    setQualityReports([]);
    try {
      const res = await apiPost<unknown>("/api/v1/assets/quality-check", { project_id: activeProjectId });
      if (!current()) return;
      const { rows, tone, text } = readQuality(res, activeProjectId);
      setQualityReports(rows);
      setQualitySummary({ tone, text });
    } catch {
      if (current()) setQualitySummary({ tone: "err", text: "质检失败或数据不完整，请重试。" });
    } finally {
      if (current()) setRunningQuality(false);
    }
  }, [activeProjectId]);

  const effectiveSvPoints: StreetviewPointItem[] = useMemo(() => {
    if (streetviewPoints.length > 0) return streetviewPoints;
    return [];
  }, [streetviewPoints]);

  const activeSvPoint = useMemo(() => {
    return (
      effectiveSvPoints.find(
        (pt) => String(pt.id || pt.point_id) === String(selectedSvPointId)
      ) || effectiveSvPoints[0]
    );
  }, [effectiveSvPoints, selectedSvPointId]);

  const streetviewDirections = useMemo(() => {
    const pid = String(activeSvPoint?.point_id ?? activeSvPoint?.id ?? "");
    if (!pid || /[\\/]/.test(pid) || pid.includes("..")) return [];
    const dirs: Array<{ code: "N" | "E" | "S" | "W"; label: string }> = [
      { code: "N", label: "北向街景 (North · 0°)" },
      { code: "E", label: "东向街景 (East · 90°)" },
      { code: "S", label: "南向街景 (South · 180°)" },
      { code: "W", label: "西向街景 (West · 270°)" },
    ];
    return dirs.map((d) => {
      // Only build the authenticated local route for this point. Current
      // directions contain filenames; legacy responses may expose aliases.
      const images = activeSvPoint?.images;
      const raw = activeSvPoint?.image_urls?.[d.code] ?? activeSvPoint?.directions?.[d.code] ??
        (!Array.isArray(images) ? images?.[d.code] : undefined) ?? d.code;
      const base = "/api/v1/assets/streetview/image/";
      const prefix = base + pid + "/";
      const name = typeof raw === "string" ? (raw.startsWith(prefix) ? raw.slice(prefix.length) : raw) : "";
      const local = name && !/[\\/:?#]/.test(name) && !name.includes("..") &&
        (name === d.code || /\.(jpe?g|png)$/i.test(name));
      const url = local ? buildApiUrl(base + encodeURIComponent(pid) + "/" + encodeURIComponent(name), true) : "";
      return { ...d, url };
    });
  }, [activeSvPoint]);

  const readyCategoryCount = useMemo(() => {
    return assetCatalog.filter((c) => c.ready).length;
  }, [assetCatalog]);

  const handleMountLocalStreetviewFolder = useCallback(async () => {
    const picked = await pickLocalDirectory("选择本地四向街景目录 (含 Point_* 子目录)");
    if (!picked) return;
    try {
      const r = await apiPost<any>("/api/v1/assets/streetview/set-folder", {
        folder_path: picked,
      });
      setSvErrorNeedsKey(false);
      setSvFeedback(r?.message || `已成功挂载街景目录: ${picked}`);
      await loadAssetsCatalogAndStreetview();
    } catch (_err: any) {
      setSvFeedback("未能识别该目录下的街景图像文件，请确认包含北/东/南/西向图像或 Point_* 子目录。");
    }
  }, [loadAssetsCatalogAndStreetview]);

  return { sourceCrs, setSourceCrs, mpiNotice, setActiveSubTab, handleFilesSelected, setDragActive, setDiagInnerTab, activePlot, ingestLayerType, setIngestLayerType, ingestStatusMsg, ingesting, dragActive, fileInputRef, handlePickNativeLocalFile, handlePickerFiles, handleRestoreDefault, assetCatalog, additionalLayers, catalogError, loadingCatalog, qualityReports, qualitySummary, runningQuality, loadAssetsCatalogAndStreetview, handleRunQualityCheck, readyCategoryCount, setSettingsOpen, documentTool, setDocumentTool, markitdownError,
    markitdownInputText, setMarkitdownInputText: (value: string) => {
      setMarkitdownInputText(value);
      setMarkitdownError("");
      setMarkitdownResult(null);
    }, markitdownResult, runningMarkitdown, streetviewPoints, selectedSvPointId, setSelectedSvPointId, baiduAkInput, setBaiduAkInput, svHasBaiduAk, svDirPath, svFetchLon, setSvFetchLon, svFetchLat, setSvFetchLat, svFetching, setSvFetching, svFeedback, setSvFeedback, svErrorNeedsKey, setSvErrorNeedsKey, handleRunMarkitdown, effectiveSvPoints, activeSvPoint, streetviewDirections, handleMountLocalStreetviewFolder, fusedPlots, lockedTargetPlot, storeLoading, setSelectedPlotId, lockTargetPlot, ahpWeights, setAhpWeights, setPlotOverrides, computingMpi, radarEvidence, radarContainerRef, activeOverride, rankedPlots, handleDesignPlot, settingDesign, designError, spatialSyntaxSummary, diagInnerTab, runningSyntax, syntaxToast, syntaxError, syntaxScopeMode, setSyntaxScopeMode, syntaxBufferM, setSyntaxBufferM, syntaxIncludeOsm, setSyntaxIncludeOsm, syntaxIncludeFootpaths, setSyntaxIncludeFootpaths, osmContextMeta, mapDrawMode, setMapDrawMode, syntaxScopePolygon, setSyntaxScopePolygon, aiReportText, aiReportStreaming, setAiReportStreaming, aiReportNeedsKeyHint, copiedReport, setCopiedReport, aiReportAbortRef, activeResourceType, resourceTexts, resourceStreaming, handleRunSpatialSyntax, handleStreamAiReport, handleStreamResourceAnalysis };
}

export type SurveyWorkspaceModel = ReturnType<typeof useSurveyWorkspace>;
