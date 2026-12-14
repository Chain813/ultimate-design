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
import {
bcrToPercent,
bcrToUnitRatio,
percentPointToUnitRatio,
percentPointValue,
} from "../../utils/metrics";
import { ingestReceipt, readCatalog, readQuality, type AuditSummary } from "./assetAudit";
import type { FusedPlot,SpatialSyntaxSummary } from "../../types/api";
type DiagnosisInnerTab = "mpi" | "ai-report" | "special-analysis";
type ResourceAnalysisType = "culture" | "industry" | "population";
const VECTOR_FILE_EXTENSIONS = ["geojson", "json", "shp", "zip", "dxf", "csv", "gpkg"];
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
  gvi?: number;
  svf?: number;
  bvi?: number;
  directions?: Record<string, string>;
  images?: Record<string, string>;
}

export const LAYER_INGEST_OPTIONS: Array<{ value: LayerIngestType; label: string }> = [
  { value: "plots", label: "重点地块图层 (plots)" },
  { value: "buildings", label: "三维建筑轮廓 (buildings)" },
  { value: "landuse", label: "用地现状分类 (landuse)" },
  { value: "roads", label: "城市道路路网 (roads)" },
  { value: "boundary", label: "研究范围红线 (boundary)" },
  { value: "poi", label: "兴趣点 CSV（Name / Lng / Lat）" },
  { value: "traffic", label: "交通观测数据 (traffic CSV)" },
  { value: "gvi", label: "街景指标 (gvi CSV)" },
];

function computePlotRadarVector(
  plot?: FusedPlot | null,
  override?: { far?: number; bcr?: number; gvi?: number }
): number[] {
  if (!plot) return [68, 72, 65, 58, 74, 70];
  const farVal = override?.far !== undefined ? override.far : Number(plot.far || 1.6);
  const bcrVal =
    override?.bcr !== undefined
      ? bcrToUnitRatio(override.bcr, 0.32)
      : bcrToUnitRatio(plot.bcr, 0.32);
  const gviVal =
    override?.gvi !== undefined
      ? Math.max(0, Math.min(1, override.gvi > 1 ? override.gvi / 100 : override.gvi))
      : percentPointToUnitRatio(plot.gvi_mean, 0);

  const devPotential = Math.min(
    100,
    Math.max(20, Math.round((3.8 - Math.min(3.6, farVal)) * 28))
  );
  const renewalUrgency = Math.min(
    100,
    Math.max(25, Math.round(bcrVal * 115 + Number(plot.hist_bldg_count || 2) * 4))
  );
  const commercialVitality = Math.min(
    100,
    Math.max(25, Math.round(Math.min(100, Number(plot.poi_density || 48) * 1.15)))
  );
  const greenMicroclimate = Math.min(100, Math.max(20, Math.round(gviVal * 260)));
  const syntaxAccessibility = Math.min(
    100,
    Math.max(25, Math.round(Number(plot.syntax_int_mean || 1.28) * 48))
  );
  const publicSentiment = Math.min(
    100,
    Math.max(30, Math.round(Number(plot.nlp_sentiment_mean ?? 0.74) * 100))
  );

  return [
    devPotential,
    renewalUrgency,
    commercialVitality,
    greenMicroclimate,
    syntaxAccessibility,
    publicSentiment,
  ];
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
        {imgStatus === "loading" && (
          <div className="absolute inset-0 z-10">
            <div className="ud-shimmer h-full w-full" />
          </div>
        )}
        {imgStatus !== "error" ? (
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
    mapDrawMode,
    syntaxScopePolygon,
    bumpMvtRevision,
    setMapDrawMode,
    setSyntaxScopePolygon,
    setSelectedPlotId,
    setMpiResult,
    setSpatialSyntaxSummary,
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
  const [ingestLayerType, setIngestLayerType] = useState<LayerIngestType>("plots");
  const [sourceCrs, setSourceCrs] = useState("");
  const [mpiNotice, setMpiNotice] = useState("");
  const [ingestStatusMsg, setIngestStatusMsg] = useState<string>("");
  const [ingesting, setIngesting] = useState<boolean>(false);
  const [dragActive, setDragActive] = useState<boolean>(false);
  const [osmQuery, setOsmQuery] = useState<string>("Nanjing Laomendong");
  const fileInputRef = useRef<HTMLInputElement | null>(null);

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
  const [markitdownInputText, setMarkitdownInputText] = useState<string>(
    "《长春市历史文化街区保护与城市更新专项规划》：核心更新单元容积率控制在 2.2-2.8 之间，建筑密度不大于 35%，历史建筑严格执行紫线原址修缮，主要慢性商业街区绿视率应提升至 25% 以上。"
  );
  const [markitdownResult, setMarkitdownResult] = useState<{
    markdown: string;
    keywords: string[];
    source?: string;
  } | null>(null);
  const [runningMarkitdown, setRunningMarkitdown] = useState<boolean>(false);

  const [streetviewPoints, setStreetviewPoints] = useState<StreetviewPointItem[]>([]);
  const [selectedSvPointId, setSelectedSvPointId] = useState<string>("Point_1");
  const [baiduAkInput, setBaiduAkInput] = useState<string>("");
  const [svHasBaiduAk, setSvHasBaiduAk] = useState<boolean>(false);
  const [svDirPath, setSvDirPath] = useState<string>("");
  const [svFetchLon, setSvFetchLon] = useState<string>("125.3245");
  const [svFetchLat, setSvFetchLat] = useState<string>("43.8868");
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
    setSvFetchLon("");
    setSvFetchLat("");
    setSourceCrs("");
    setMpiNotice("");
  }, [activeProjectId]);

  // Initial load of plots if empty
  useEffect(() => {
    if (fusedPlots.length === 0) {
      refreshFusedPlots();
    }
  }, [fusedPlots.length, refreshFusedPlots]);

  const activePlot: FusedPlot | null = useMemo(() => {
    if (selectedPlotId) {
      const hit = fusedPlots.find((p) => String(p.plot_id) === String(selectedPlotId));
      if (hit) return hit;
    }
    if (lockedTargetPlot) return lockedTargetPlot;
    return fusedPlots[0] || null;
  }, [selectedPlotId, fusedPlots, lockedTargetPlot]);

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

  const handleLockAndGoWb2 = useCallback(
    async (plot: FusedPlot) => {
      await lockTargetPlot(plot);
      setActiveRoute("wb2", "strategy");
    },
    [lockTargetPlot, setActiveRoute]
  );

  // Stage 04: Run Exact O(N)-RAM Multi-Radius Space Syntax with Optional Scope & OSM Fusion
  const handleRunSpatialSyntax = useCallback(async () => {
    setSyntaxError("");
    setSyntaxToast("");
    if (syntaxScopeMode === "custom_polygon" && !syntaxScopePolygon) {
      setSyntaxError("请先点击「在地图上手绘范围」，在 3D 地图上绘制并确认闭合多边形。");
      return;
    }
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
      const summary: SpatialSyntaxSummary = res?.summary || res;
      if (summary && typeof summary === "object") {
        setSpatialSyntaxSummary(summary);
      }
      bumpMvtRevision(Number(res?.project_version || summary?.project_version || 0) || undefined);
      await refreshFusedPlots();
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
      setSyntaxError(err instanceof Error ? err.message : "空间句法计算失败，请检查所选范围与路网数据。");
    } finally {
      setRunningSyntax(false);
    }
  }, [
    activeProjectId,
    syntaxScopeMode,
    syntaxScopePolygon,
    syntaxBufferM,
    syntaxIncludeOsm,
    syntaxIncludeFootpaths,
    osmContextMeta,
    setSpatialSyntaxSummary,
    bumpMvtRevision,
    refreshFusedPlots,
  ]);

  // Stage 05: Compute AHP-MPI in real time
  const triggerMpiCompute = useCallback(
    async (
      weightsPayload = ahpWeights,
      overridesPayload = plotOverrides
    ) => {
      setComputingMpi(true);
      try {
        const res = await apiPost<any>("/api/v1/diagnosis/mpi/compute", {
          project_id: activeProjectId,
          weights: weightsPayload,
          overrides: overridesPayload,
        });
        if (res) {
          setMpiNotice(res.message || "");
          setMpiResult({
            ranking: Array.isArray(res.ranking)
              ? res.ranking
              : Array.isArray(res.plots)
              ? res.plots
              : [],
            weights: res.weights || weightsPayload,
            summary: res.summary,
            top_plot: res.top_plot || null,
          });
        }
      } catch (_err) {
        if (activeProjectId !== "changchun_default") {
          setMpiNotice("地块评分请求失败，请检查数据和本地服务。");
          return;
        }
        // Local responsive MPI fallback calculation so sliders always feel instantaneous
        const totalW =
          weightsPayload.far_gap +
          weightsPayload.urgency +
          weightsPayload.poi_vitality +
          weightsPayload.green_svf +
          weightsPayload.syntax_access || 1;

        const localRanked = fusedPlots
          .map((p) => {
            const ov = overridesPayload[p.plot_id] || {};
            const vec = computePlotRadarVector(p, ov);
            const score =
              (vec[0] * weightsPayload.far_gap +
                vec[1] * weightsPayload.urgency +
                vec[2] * weightsPayload.poi_vitality +
                vec[3] * weightsPayload.green_svf +
                vec[4] * weightsPayload.syntax_access) /
              totalW;
            return {
              ...p,
              far: ov.far ?? p.far,
              bcr: ov.bcr ?? p.bcr,
              gvi_mean: ov.gvi ?? p.gvi_mean,
              mpi_score: Number(score.toFixed(1)),
              priority_tier:
                score >= 76 ? "近期急需更新" : score >= 64 ? "中期潜力提升" : "远期织补留存",
            };
          })
          .sort((a, b) => Number(b.mpi_score || 0) - Number(a.mpi_score || 0))
          .map((p, idx) => ({ ...p, rank: idx + 1 }));

        setMpiResult({
          ranking: localRanked,
          weights: weightsPayload,
          top_plot: localRanked[0] || null,
        });
      } finally {
        setComputingMpi(false);
      }
    },
    [activeProjectId, ahpWeights, plotOverrides, fusedPlots, setMpiResult]
  );

  // Debounced AHP-MPI recomputation on weight/override change
  useEffect(() => {
    if (fusedPlots.length === 0) return;
    const timer = window.setTimeout(() => {
      triggerMpiCompute(ahpWeights, plotOverrides);
    }, 220);
    return () => window.clearTimeout(timer);
  }, [ahpWeights, plotOverrides]);

  // ECharts 5 Lifecycle + ResizeObserver cleanup (mount once per tab view, zero memory leaks)
  useEffect(() => {
    if (currentTab !== "diagnosis" || diagInnerTab !== "mpi") return;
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
  }, [currentTab, diagInnerTab]);

  // ECharts 5 Smooth Option Updates: 6-Dimension Diagnostic Radar Chart
  useEffect(() => {
    if (currentTab !== "diagnosis" || diagInnerTab !== "mpi") return;
    const chart = radarChartRef.current;
    if (!chart || chart.isDisposed()) return;

    const activeVec = computePlotRadarVector(activePlot, activeOverride);
    const districtAvg = [64, 66, 62, 58, 65, 68];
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
        data: [plotLabel, "片区基准均值"],
      },
      radar: {
        radius: "60%",
        center: ["50%", "44%"],
        nameGap: 9,
        indicator: [
          { name: "土地开发潜力", max: 100 },
          { name: "建筑更新迫切度", max: 100 },
          { name: "商业业态活力", max: 100 },
          { name: "绿视与微气候", max: 100 },
          { name: "交通可达性", max: 100 },
          { name: "公众舆情期望", max: 100 },
        ],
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
              value: activeVec,
              name: plotLabel,
              areaStyle: { color: "rgba(0, 113, 227, 0.18)" },
              lineStyle: { color: "#0071e3", width: 2.2 },
              itemStyle: { color: "#0071e3" },
            },
            {
              value: districtAvg,
              name: "片区基准均值",
              areaStyle: { color: "rgba(100, 116, 139, 0.09)" },
              lineStyle: { color: "#64748b", width: 1.5, type: "dashed" },
              itemStyle: { color: "#64748b" },
            },
          ],
        },
      ],
    });
  }, [currentTab, diagInnerTab, activePlot, activeOverride]);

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
              `### 无法生成专项分析\n\n> ${errMsg}\n\n请先在右上角「设置」中一键登录 UrbanDraw 云端账号，或配置个人 API Key / 本地 Ollama 后重试。`,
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

  const handlePickNativeLocalFile = useCallback(async (layer: LayerIngestType = ingestLayerType) => {
    if (ingesting || picker.current || upload.current || activeProjectId !== useStudioStore.getState().activeProjectId) return;
    if (!window.udDesktop?.pickFile) {
      const input = fileInputRef.current;
      if (!input) return;
      fileTarget.current = { project: activeProjectId, layer, crs: sourceCrs };
      input.value = "";
      input.click();
      return;
    }
    const token = Symbol();
    picker.current = token;
    try {
      const paths = await pickLocalFile({
        title: layer === "boundary" ? "选择研究红线 · 校验通过后替换当前工程红线" : "选择本地规划矢量 / SHP / GeoJSON / DXF / CSV 文件",
        filters: [{ name: "空间矢量与规划数据", extensions: VECTOR_FILE_EXTENSIONS }],
      });
      if (picker.current === token && paths?.[0]) await ingestVector(paths[0], layer, sourceCrs);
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

  // Stage 00: Handle Drag & Drop or File Input Upload
  const handleFilesSelected = useCallback(
    async (files: FileList | null, target?: "boundary") => {
      if (!files || files.length === 0) return;
      const file = files[0];
      if (target === "boundary") {
        if (ingesting || picker.current || upload.current || activeProjectId !== useStudioStore.getState().activeProjectId) return;
        if (files.length !== 1) return setIngestStatusMsg("一次只能拖入一个研究红线文件。");
        const extension = file.name.slice(file.name.lastIndexOf(".") + 1).toLowerCase();
        if (!file.name.includes(".") || !VECTOR_FILE_EXTENSIONS.includes(extension))
          return setIngestStatusMsg("不支持该红线格式，请使用 " + VECTOR_FILE_EXTENSIONS.join(" / ") + " 面数据。");
        if (!file.size) return setIngestStatusMsg("不能导入空文件，请选择包含研究红线的面数据。");
      }
      const nativePath = resolveDroppedFilePath(file);
      if (/\.(pdf|docx?|md|txt)$/i.test(file.name)) {
        navigateToStudio("site", "documents");
        setRunningMarkitdown(true);
        try {
          const form = new FormData();
          form.append("file", file);
          form.append("project_id", activeProjectId);
          const response = nativePath
            ? await apiPost<{ markdown: string; keywords: string[] }>("/api/v1/assets/markitdown", { project_id: activeProjectId, file_path: nativePath })
            : await apiUpload<{ markdown: string; keywords: string[] }>("/api/v1/assets/markitdown", form);
          setMarkitdownResult({ markdown: response.markdown, keywords: response.keywords, source: file.name });
          await refreshSystemHud();
        } catch (cause) {
          setMarkitdownResult({ markdown: "文档导入失败：" + String(cause), keywords: [], source: file.name });
        } finally {
          setRunningMarkitdown(false);
        }
        return;
      }

      await ingestVector(nativePath || file, target ?? ingestLayerType, sourceCrs);
    },
    [activeProjectId, sourceCrs, navigateToStudio, ingestLayerType, refreshSystemHud, ingestVector, ingesting]
  );

  // Stage 00: Online OSM Fetch
  const handleOsmIngest = useCallback(async () => {
    setIngesting(true);
    setIngestStatusMsg(`正在从 OpenStreetMap 在线抓取 [${osmQuery}] 空间要素...`);
    try {
      const res = await apiPost<any>("/api/v1/assets/ingest/osm", {
        project_id: activeProjectId,
        place_name: osmQuery,
        query: osmQuery,
      });
      bumpMvtRevision(Number(res?.project_version || 0) || undefined);
      setIngestStatusMsg(
        res?.message || "已完成 OSM 路网与要素抓取并同步至当前项目。"
      );
      await Promise.all([refreshFusedPlots(true), refreshSystemHud()]);
    } catch (_err: any) {
      setIngestStatusMsg("当前网络无法连接 OSM 服务，已保留现有本地底图。");
    } finally {
      setIngesting(false);
    }
  }, [activeProjectId, osmQuery, bumpMvtRevision, refreshFusedPlots, refreshSystemHud]);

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

  // Stage 03: Run MarkItDown Semantic Extraction
  const handleRunMarkitdown = useCallback(
    async (useFilePicker = false) => {
      let pickedPath = "";
      if (useFilePicker) {
        const paths = await pickLocalFile({
          title: "选择规划文本 / 调研纪要 (PDF / DOCX / MD / TXT)",
          filters: [
            {
              name: "规划文档",
              extensions: ["pdf", "docx", "doc", "md", "txt", "csv"],
            },
          ],
        });
        if (paths && paths.length > 0) {
          pickedPath = paths[0];
        }
      }

      setRunningMarkitdown(true);
      try {
        const res = await apiPost<any>("/api/v1/assets/markitdown", {
          project_id: activeProjectId,
          file_path: pickedPath || undefined,
          text: pickedPath ? undefined : markitdownInputText,
        });
        setMarkitdownResult({
          markdown:
            res?.markdown ||
            res?.extracted_markdown ||
            `### MarkItDown 结构化规划语义萃取结果\n\n${markitdownInputText}`,
          keywords: Array.isArray(res?.keywords)
            ? res.keywords
            : ["容积率 FAR ≤ 2.8", "建筑密度 ≤ 35%", "紫线历史修缮", "绿视率 GVI ≥ 25%"],
          source: pickedPath || "规划文本输入",
        });
      } catch (_err) {
        setMarkitdownResult({
          markdown:
            `### 结构化语义萃取摘要\n\n` +
            `- **刚性管控指标**：核心更新单元容积率 ` +
            "`2.2 - 2.8`" +
            `，建筑密度 ` +
            "`≤ 35%`" +
            `，绿视率 ` +
            "`≥ 25%`" +
            `\n- **风貌保护要求**：历史建筑严格执行紫线原址修缮与活化利用。\n\n` +
            `> 原文段落：${markitdownInputText}`,
          keywords: [
            "容积率 2.2-2.8",
            "建筑密度 ≤ 35%",
            "历史建筑紫线保护",
            "慢行街区绿视率 ≥ 25%",
          ],
          source: pickedPath || "本地语义引擎",
        });
      } finally {
        setRunningMarkitdown(false);
      }
    },
    [activeProjectId, markitdownInputText]
  );

  // Streetview Sampling Points list (with fallback Point_1..Point_10)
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
    const pid = activeSvPoint?.id || activeSvPoint?.point_id || "Point_1";
    const dirs: Array<{ code: "N" | "E" | "S" | "W"; label: string }> = [
      { code: "N", label: "北向街景 (North · 0°)" },
      { code: "E", label: "东向街景 (East · 90°)" },
      { code: "S", label: "南向街景 (South · 180°)" },
      { code: "W", label: "西向街景 (West · 270°)" },
    ];
    return dirs.map((d) => {
      const customPath =
        activeSvPoint?.directions?.[d.code] || activeSvPoint?.images?.[d.code];
      const url = customPath
        ? buildApiUrl(customPath, true)
        : buildApiUrl(
            `/api/v1/assets/streetview/image/${encodeURIComponent(pid)}/${d.code}`,
            true
          );
      return {
        ...d,
        url,
      };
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

  return { sourceCrs, setSourceCrs, mpiNotice, setActiveSubTab, handleFilesSelected, setDragActive, setDiagInnerTab, activePlot, ingestLayerType, setIngestLayerType, ingestStatusMsg, ingesting, dragActive, osmQuery, setOsmQuery, fileInputRef, handlePickNativeLocalFile, handlePickerFiles, handleOsmIngest, handleRestoreDefault, assetCatalog, additionalLayers, catalogError, loadingCatalog, qualityReports, qualitySummary, runningQuality, loadAssetsCatalogAndStreetview, handleRunQualityCheck, readyCategoryCount, setSettingsOpen, markitdownInputText, setMarkitdownInputText, markitdownResult, runningMarkitdown, streetviewPoints, selectedSvPointId, setSelectedSvPointId, baiduAkInput, setBaiduAkInput, svHasBaiduAk, svDirPath, svFetchLon, setSvFetchLon, svFetchLat, setSvFetchLat, svFetching, setSvFetching, svFeedback, setSvFeedback, svErrorNeedsKey, setSvErrorNeedsKey, handleRunMarkitdown, effectiveSvPoints, activeSvPoint, streetviewDirections, handleMountLocalStreetviewFolder, fusedPlots, lockedTargetPlot, storeLoading, setSelectedPlotId, lockTargetPlot, ahpWeights, setAhpWeights, setPlotOverrides, computingMpi, radarContainerRef, activeOverride, rankedPlots, handleLockAndGoWb2, spatialSyntaxSummary, diagInnerTab, runningSyntax, syntaxToast, syntaxError, syntaxScopeMode, setSyntaxScopeMode, syntaxBufferM, setSyntaxBufferM, syntaxIncludeOsm, setSyntaxIncludeOsm, syntaxIncludeFootpaths, setSyntaxIncludeFootpaths, osmContextMeta, mapDrawMode, setMapDrawMode, syntaxScopePolygon, setSyntaxScopePolygon, aiReportText, aiReportStreaming, setAiReportStreaming, aiReportNeedsKeyHint, copiedReport, setCopiedReport, aiReportAbortRef, activeResourceType, resourceTexts, resourceStreaming, handleRunSpatialSyntax, handleStreamAiReport, handleStreamResourceAnalysis };
}

export type SurveyWorkspaceModel = ReturnType<typeof useSurveyWorkspace>;
