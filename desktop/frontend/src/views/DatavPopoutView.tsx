import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as echarts from "echarts";
import {
  Activity,
  ArrowRight,
  Building2,
  CheckCircle2,
  Clock,
  Compass,
  Cpu,
  Database,
  ExternalLink,
  Layers,
  Lock,
  Maximize2,
  Minimize2,
  Network,
  RefreshCw,
  Settings,
  ShieldCheck,
  Sparkles,
  Target,
  TrendingUp,
} from "lucide-react";
import { SpatialMap3D } from "../components/SpatialMap3D";
import { apiGet, openDatavPopout } from "../services/apiClient";
import { useStudioStore } from "../store/useStudioStore";
import {
  bcrToPercent,
  bcrToUnitRatio,
  parseFiniteMetric,
  percentPointToUnitRatio,
  percentPointValue,
} from "../utils/metrics";
import type { FusedPlot } from "../types/api";

export interface DatavPopoutViewProps {
  embedded?: boolean;
}

const UD_FONT_FAMILY =
  '-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif';

const DATAV_GLASS_CARD_STYLE: React.CSSProperties = {
  background: "rgba(15, 23, 42, 0.78)",
  backdropFilter: "saturate(180%) blur(20px)",
  WebkitBackdropFilter: "saturate(180%) blur(20px)",
  border: "1px solid rgba(255, 255, 255, 0.08)",
  boxShadow: "0 14px 34px rgba(2, 6, 23, 0.35), inset 0 1px 0 rgba(255, 255, 255, 0.05)",
};

const DATAV_TOOLTIP_BASE = {
  backgroundColor: "rgba(15, 23, 42, 0.90)",
  borderColor: "rgba(148, 163, 184, 0.20)",
  borderWidth: 1,
  borderRadius: 12,
  padding: [10, 14],
  extraCssText:
    "backdrop-filter: saturate(180%) blur(18px); -webkit-backdrop-filter: saturate(180%) blur(18px); box-shadow: 0 14px 32px rgba(2, 6, 23, 0.55);",
  textStyle: {
    color: "#f8fafc",
    fontSize: 12,
    fontFamily: UD_FONT_FAMILY,
  },
};

interface DatavPayload {
  project_id?: string;
  project_name?: string;
  site_name?: string;
  city?: string;
  city_name?: string;
  building_count?: number;
  poi_count?: number;
  gvi_count?: number;
  boundary_ha?: number;
  kpis?: {
    total_buildings?: number;
    total_plots?: number;
    total_roads?: number;
    rag_rules_count?: number;
    avg_far?: number;
    avg_bcr?: number;
    avg_gvi?: number;
    avg_svf?: number;
    mean_int_rn?: number;
    hist_bldg_count?: number;
  };
  landuse_chart?: Array<{ name: string; value: number; code?: string; color?: string }>;
  landuse_breakdown?: Array<{ name: string; value: number; code?: string; color?: string }>;
  spatial_syntax?: {
    total_segments?: number;
    mean_int_rn?: number;
    [key: string]: any;
  };
  evidence_chain?: Array<{
    stage: string;
    title: string;
    status: string;
    metric?: string;
  }>;
  fused_plots?: FusedPlot[];
  plots?: FusedPlot[];
  [key: string]: any;
}

const DEFAULT_LANDUSE_COLORS: Record<string, string> = {
  居住用地: "#38bdf8",
  商业服务业设施用地: "#fb7185",
  绿地与广场用地: "#10b981",
  公共管理与公共服务用地: "#818cf8",
  工业与科研用地: "#f59e0b",
  道路与交通设施用地: "#94a3b8",
  历史文化保护区: "#eab308",
};

function normalizeRadarMetrics(plot?: FusedPlot | null): number[] {
  if (!plot) return [68, 72, 65, 58, 74, 70];
  const farGapScore = Math.min(
    100,
    Math.max(25, Math.round((3.8 - Math.min(3.5, plot.far || 1.6)) * 28))
  );
  const urgencyScore = Math.min(
    100,
    Math.max(
      30,
      Math.round(bcrToUnitRatio(plot.bcr, 0.32) * 115 + (plot.hist_bldg_count || 2) * 4)
    )
  );
  const poiScore = Math.min(
    100,
    Math.max(28, Math.round(Math.min(100, (plot.poi_density || 45) * 1.15)))
  );
  const greenScore = Math.min(
    100,
    Math.max(25, Math.round(percentPointToUnitRatio(plot.gvi_mean, 0) * 260))
  );
  const syntaxScore = Math.min(
    100,
    Math.max(30, Math.round((plot.syntax_int_mean || 1.25) * 48))
  );
  const sentimentScore = Math.min(
    100,
    Math.max(35, Math.round((plot.nlp_sentiment_mean ?? 0.72) * 100))
  );
  return [farGapScore, urgencyScore, poiScore, greenScore, syntaxScore, sentimentScore];
}

function bindChartWithResizeObserver(
  container: HTMLDivElement | null,
  onClick?: (params: any) => void
): { chart: echarts.ECharts | null; cleanup: () => void } {
  if (!container) {
    return { chart: null, cleanup: () => {} };
  }
  const chart = echarts.init(container);
  if (onClick) {
    chart.on("click", onClick);
  }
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
  resizeObserver?.observe(container);

  const handleWindowResize = () => {
    if (!chart.isDisposed()) {
      chart.resize();
    }
  };
  window.addEventListener("resize", handleWindowResize);

  return {
    chart,
    cleanup: () => {
      cancelAnimationFrame(rafId);
      resizeObserver?.disconnect();
      window.removeEventListener("resize", handleWindowResize);
      chart.dispose();
    },
  };
}

export const DatavPopoutView: React.FC<DatavPopoutViewProps> = ({ embedded = false }) => {
  const {
    activeProjectId,
    projects,
    enginesHud,
    fusedPlots,
    selectedPlotId,
    lockedTargetPlot,
    spatialSyntaxSummary,
    loading: storeLoading,
    setActiveRoute,
    setSettingsOpen,
    setSelectedPlotId,
    lockTargetPlot,
    refreshFusedPlots,
    refreshSystemHud,
  } = useStudioStore();

  const [datavPayload, setDatavPayload] = useState<DatavPayload | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [clockText, setClockText] = useState<string>(() =>
    new Date().toLocaleString("zh-CN", { hour12: false })
  );
  const [isFullscreen, setIsFullscreen] = useState<boolean>(false);

  // ECharts container & persistent instance refs
  const landuseChartRef = useRef<HTMLDivElement | null>(null);
  const landuseInstanceRef = useRef<echarts.ECharts | null>(null);

  const mpiBarChartRef = useRef<HTMLDivElement | null>(null);
  const mpiBarInstanceRef = useRef<echarts.ECharts | null>(null);

  const radarChartRef = useRef<HTMLDivElement | null>(null);
  const radarInstanceRef = useRef<echarts.ECharts | null>(null);

  const streetviewChartRef = useRef<HTMLDivElement | null>(null);
  const streetviewInstanceRef = useRef<echarts.ECharts | null>(null);

  // Live digital clock
  useEffect(() => {
    const timer = window.setInterval(() => {
      setClockText(new Date().toLocaleString("zh-CN", { hour12: false }));
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);

  // Load fused Datav payload from backend
  const loadDatavPayload = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiGet<DatavPayload>("/api/v1/diagnosis/datav/payload");
      if (res && typeof res === "object") {
        setDatavPayload(res);
      }
    } catch (_err) {
      // Fallback to store metrics gracefully
    } finally {
      setLoading(false);
    }
  }, []);

  const lastLoadedProjectRef = useRef<string | null>(null);

  useEffect(() => {
    if (lastLoadedProjectRef.current === activeProjectId) return;
    lastLoadedProjectRef.current = activeProjectId;
    loadDatavPayload();
  }, [activeProjectId, loadDatavPayload]);

  const activeProject = useMemo(
    () =>
      projects.find((p) => p.id === activeProjectId) || {
        id: activeProjectId,
        name:
          datavPayload?.site_name ||
          datavPayload?.project_name ||
          enginesHud?.active_project_name ||
          "长春市历史文化街区与中心片区城市更新示范工程",
        city: datavPayload?.city_name || datavPayload?.city || "长春市",
      },
    [projects, activeProjectId, datavPayload, enginesHud]
  );

  const effectivePlots: FusedPlot[] = useMemo(() => {
    if (fusedPlots.length > 0) return fusedPlots;
    if (Array.isArray(datavPayload?.fused_plots) && datavPayload!.fused_plots.length > 0) {
      return datavPayload!.fused_plots;
    }
    if (Array.isArray(datavPayload?.plots) && datavPayload!.plots.length > 0) {
      return datavPayload!.plots;
    }
    return [];
  }, [fusedPlots, datavPayload]);

  const sortedPlots = useMemo(() => {
    return [...effectivePlots].sort(
      (a, b) => Number(b.mpi_score ?? 0) - Number(a.mpi_score ?? 0)
    );
  }, [effectivePlots]);

  const activePlot: FusedPlot | null = useMemo(() => {
    if (selectedPlotId) {
      const found = effectivePlots.find((p) => String(p.plot_id) === String(selectedPlotId));
      if (found) return found;
    }
    if (lockedTargetPlot) return lockedTargetPlot;
    return sortedPlots[0] || null;
  }, [selectedPlotId, effectivePlots, lockedTargetPlot, sortedPlots]);

  // Compute aggregated KPI ribbon values directly from backend payload & DuckDB fused plots (preserving valid 0s)
  const kpiSummary = useMemo(() => {
    const k = datavPayload?.kpis || {};
    const farVals = effectivePlots
      .map((p) => parseFiniteMetric(p.far))
      .filter((v): v is number => v !== null);
    const bcrVals = effectivePlots
      .map((p) => parseFiniteMetric(p.bcr))
      .filter((v): v is number => v !== null)
      .map((v) => bcrToPercent(v));
    const gviVals = effectivePlots
      .map((p) => parseFiniteMetric(p.gvi_mean))
      .filter((v): v is number => v !== null)
      .map((v) => percentPointValue(v));
    const svfVals = effectivePlots
      .map((p) => parseFiniteMetric(p.svf_mean))
      .filter((v): v is number => v !== null)
      .map((v) => percentPointValue(v));
    const syntaxVals = effectivePlots
      .map((p) => parseFiniteMetric(p.syntax_int_mean))
      .filter((v): v is number => v !== null);
    const sumHist = effectivePlots.reduce(
      (acc, p) => acc + Number(p.hist_bldg_count || 0),
      0
    );

    const mean = (arr: number[]): number | null =>
      arr.length > 0 ? arr.reduce((a, b) => a + b, 0) / arr.length : null;

    const totalBuildings =
      parseFiniteMetric(datavPayload?.building_count) ??
      parseFiniteMetric(k.total_buildings) ??
      parseFiniteMetric(enginesHud?.total_buildings) ??
      0;

    const totalRoads =
      (parseFiniteMetric(spatialSyntaxSummary?.total_segments) || 0) ||
      (parseFiniteMetric(datavPayload?.spatial_syntax?.total_segments) || 0) ||
      (parseFiniteMetric(k.total_roads) || 0) ||
      (parseFiniteMetric(enginesHud?.total_roads) || 0);

    const totalPlots =
      effectivePlots.length ||
      parseFiniteMetric(k.total_plots) ||
      parseFiniteMetric(enginesHud?.total_plots) ||
      0;

    const ragRulesCount =
      parseFiniteMetric(k.rag_rules_count) ??
      parseFiniteMetric(enginesHud?.rag_rules_count) ??
      parseFiniteMetric(enginesHud?.rag_chunks) ??
      0;

    const avgFarVal = parseFiniteMetric(k.avg_far) ?? mean(farVals) ?? 0;
    const avgBcrVal =
      parseFiniteMetric(k.avg_bcr) !== null
        ? bcrToPercent(k.avg_bcr, 0)
        : mean(bcrVals) ?? 0;
    const avgGviVal =
      parseFiniteMetric(k.avg_gvi) !== null
        ? percentPointValue(k.avg_gvi, 0)
        : mean(gviVals) ?? 0;
    const avgSvfVal =
      parseFiniteMetric(k.avg_svf) !== null
        ? percentPointValue(k.avg_svf, 0)
        : mean(svfVals) ?? 0;
    const meanIntRnVal =
      parseFiniteMetric(spatialSyntaxSummary?.mean_int_rn) ??
      parseFiniteMetric(datavPayload?.spatial_syntax?.mean_int_rn) ??
      parseFiniteMetric(k.mean_int_rn) ??
      mean(syntaxVals) ??
      0;

    return {
      totalBuildings,
      totalRoads,
      totalPlots,
      ragRulesCount,
      avgFar: avgFarVal.toFixed(2),
      avgBcr: avgBcrVal.toFixed(1),
      avgGvi: avgGviVal.toFixed(1),
      avgSvf: avgSvfVal.toFixed(1),
      meanIntRn: meanIntRnVal.toFixed(3),
      histBldgCount: parseFiniteMetric(k.hist_bldg_count) ?? sumHist,
    };
  }, [datavPayload, effectivePlots, enginesHud, spatialSyntaxSummary]);

  // Compute landuse breakdown data from real backend landuse_chart first
  const landuseSeriesData = useMemo(() => {
    const palette = ["#0a84ff", "#fb7185", "#10b981", "#818cf8", "#f59e0b", "#38bdf8", "#eab308", "#94a3b8"];
    const backendLanduse =
      Array.isArray(datavPayload?.landuse_chart) && datavPayload!.landuse_chart.length > 0
        ? datavPayload!.landuse_chart
        : Array.isArray(datavPayload?.landuse_breakdown) &&
          datavPayload!.landuse_breakdown.length > 0
        ? datavPayload!.landuse_breakdown
        : null;

    if (backendLanduse) {
      return backendLanduse.map((item, idx) => ({
        name: item.name,
        value: Number(item.value || 0),
        itemStyle: {
          color: item.color || DEFAULT_LANDUSE_COLORS[item.name] || palette[idx % palette.length],
        },
      }));
    }

    const grouped = new Map<string, number>();
    effectivePlots.forEach((p) => {
      const lu = p.dominant_landuse || "混合更新用地";
      grouped.set(lu, (grouped.get(lu) || 0) + Number(p.area_m2 || 25000));
    });
    if (grouped.size > 0) {
      return Array.from(grouped.entries()).map(([name, val], idx) => ({
        name,
        value: Math.round(val / 100) / 100,
        itemStyle: {
          color: DEFAULT_LANDUSE_COLORS[name] || palette[idx % palette.length],
        },
      }));
    }
    return [];
  }, [datavPayload, effectivePlots]);

  // Mount all 4 ECharts instances once + ResizeObserver cleanup
  useEffect(() => {
    const lu = bindChartWithResizeObserver(landuseChartRef.current);
    landuseInstanceRef.current = lu.chart;

    const mpi = bindChartWithResizeObserver(mpiBarChartRef.current, (params: any) => {
      const pid = params?.data?.plotId;
      if (pid) {
        setSelectedPlotId(String(pid));
      }
    });
    mpiBarInstanceRef.current = mpi.chart;

    const rad = bindChartWithResizeObserver(radarChartRef.current);
    radarInstanceRef.current = rad.chart;

    const sv = bindChartWithResizeObserver(streetviewChartRef.current);
    streetviewInstanceRef.current = sv.chart;

    return () => {
      landuseInstanceRef.current = null;
      mpiBarInstanceRef.current = null;
      radarInstanceRef.current = null;
      streetviewInstanceRef.current = null;
      lu.cleanup();
      mpi.cleanup();
      rad.cleanup();
      sv.cleanup();
    };
  }, [setSelectedPlotId]);

  // 1. ECharts 5 Option Update: Landuse Composition Ring Chart
  useEffect(() => {
    const chart = landuseInstanceRef.current;
    if (!chart || chart.isDisposed()) return;
    chart.setOption({
      backgroundColor: "transparent",
      animation: true,
      animationDuration: 420,
      animationEasing: "cubicOut",
      animationDurationUpdate: 300,
      animationEasingUpdate: "cubicOut",
      textStyle: { fontFamily: UD_FONT_FAMILY },
      tooltip: {
        ...DATAV_TOOLTIP_BASE,
        trigger: "item",
        formatter: "{b}: {c} ({d}%)",
      },
      legend: {
        orient: "vertical",
        right: 4,
        top: "middle",
        textStyle: { color: "#cbd5e1", fontSize: 11, fontFamily: UD_FONT_FAMILY },
        itemWidth: 10,
        itemHeight: 10,
      },
      series: [
        {
          name: "用地构成",
          type: "pie",
          radius: ["50%", "74%"],
          center: ["31%", "50%"],
          avoidLabelOverlap: true,
          itemStyle: {
            borderRadius: 5,
            borderColor: "#0c1424",
            borderWidth: 2,
          },
          label: {
            show: false,
          },
          emphasis: {
            label: {
              show: true,
              fontSize: 12,
              fontWeight: "bold",
              color: "#ffffff",
              fontFamily: UD_FONT_FAMILY,
            },
          },
          data: landuseSeriesData,
        },
      ],
    });
  }, [landuseSeriesData]);

  // 2. ECharts 5 Option Update: AHP-MPI Plot Ranking Horizontal Bar Chart
  useEffect(() => {
    const chart = mpiBarInstanceRef.current;
    if (!chart || chart.isDisposed()) return;

    const topPlots = sortedPlots.slice(0, 8).reverse();
    const yLabels = topPlots.map((p) => p.name || p.plot_id);
    const scores = topPlots.map((p) => ({
      value: Number(Number(p.mpi_score ?? 75).toFixed(1)),
      plotId: p.plot_id,
      itemStyle: {
        color:
          String(p.plot_id) === String(lockedTargetPlot?.plot_id)
            ? "#10b981"
            : String(p.plot_id) === String(activePlot?.plot_id)
            ? "#38bdf8"
            : new echarts.graphic.LinearGradient(0, 0, 1, 0, [
                { offset: 0, color: "#0a84ff" },
                { offset: 1, color: "#38bdf8" },
              ]),
        borderRadius: [0, 5, 5, 0],
      },
    }));

    chart.setOption({
      backgroundColor: "transparent",
      animation: true,
      animationDuration: 420,
      animationEasing: "cubicOut",
      animationDurationUpdate: 300,
      animationEasingUpdate: "cubicOut",
      textStyle: { fontFamily: UD_FONT_FAMILY },
      tooltip: {
        ...DATAV_TOOLTIP_BASE,
        trigger: "axis",
        axisPointer: { type: "shadow" },
      },
      grid: { left: 92, right: 38, top: 10, bottom: 20 },
      xAxis: {
        type: "value",
        max: 100,
        splitLine: { lineStyle: { color: "rgba(148, 163, 184, 0.12)" } },
        axisLabel: { color: "#94a3b8", fontSize: 10, fontFamily: UD_FONT_FAMILY },
      },
      yAxis: {
        type: "category",
        data: yLabels,
        axisLine: { lineStyle: { color: "rgba(148, 163, 184, 0.2)" } },
        axisLabel: {
          color: "#e2e8f0",
          fontSize: 11,
          width: 84,
          overflow: "truncate",
          fontFamily: UD_FONT_FAMILY,
        },
      },
      series: [
        {
          name: "AHP-MPI 综合得分",
          type: "bar",
          barWidth: 11,
          data: scores,
          label: {
            show: true,
            position: "right",
            color: "#7dd3fc",
            fontSize: 10,
            fontWeight: 600,
            fontFamily: UD_FONT_FAMILY,
          },
        },
      ],
    });
  }, [sortedPlots, activePlot?.plot_id, lockedTargetPlot?.plot_id]);

  // 3. ECharts 5 Option Update: 6-Dimension Diagnostic Radar Chart
  useEffect(() => {
    const chart = radarInstanceRef.current;
    if (!chart || chart.isDisposed()) return;

    const activeVector = normalizeRadarMetrics(activePlot);
    const districtMean = [64, 66, 62, 58, 65, 68];
    const plotTitle = activePlot?.name || "当前聚焦地块";

    chart.setOption({
      backgroundColor: "transparent",
      animation: true,
      animationDuration: 420,
      animationEasing: "cubicOut",
      animationDurationUpdate: 300,
      animationEasingUpdate: "cubicOut",
      textStyle: { fontFamily: UD_FONT_FAMILY },
      tooltip: DATAV_TOOLTIP_BASE,
      legend: {
        bottom: 0,
        textStyle: { color: "#cbd5e1", fontSize: 11, fontFamily: UD_FONT_FAMILY },
        data: [plotTitle, "片区基准均值"],
      },
      radar: {
        radius: "60%",
        center: ["50%", "44%"],
        nameGap: 8,
        indicator: [
          { name: "土地开发潜力", max: 100 },
          { name: "建筑更新迫切度", max: 100 },
          { name: "商业业态活力", max: 100 },
          { name: "绿视与微气候", max: 100 },
          { name: "交通可达性", max: 100 },
          { name: "公众舆情期望", max: 100 },
        ],
        axisName: {
          color: "#e2e8f0",
          fontSize: 11,
          fontFamily: UD_FONT_FAMILY,
        },
        splitArea: {
          areaStyle: {
            color: ["rgba(30, 41, 59, 0.36)", "rgba(15, 23, 42, 0.55)"],
          },
        },
        splitLine: { lineStyle: { color: "rgba(148, 163, 184, 0.18)" } },
        axisLine: { lineStyle: { color: "rgba(148, 163, 184, 0.18)" } },
      },
      series: [
        {
          type: "radar",
          symbolSize: 5,
          data: [
            {
              value: activeVector,
              name: plotTitle,
              areaStyle: { color: "rgba(10, 132, 255, 0.28)" },
              lineStyle: { color: "#38bdf8", width: 2 },
              itemStyle: { color: "#38bdf8" },
            },
            {
              value: districtMean,
              name: "片区基准均值",
              areaStyle: { color: "rgba(148, 163, 184, 0.14)" },
              lineStyle: { color: "#94a3b8", width: 1.5, type: "dashed" },
              itemStyle: { color: "#94a3b8" },
            },
          ],
        },
      ],
    });
  }, [activePlot]);

  // 4. ECharts 5 Option Update: Streetview GVI / SVF Distribution Chart
  useEffect(() => {
    const chart = streetviewInstanceRef.current;
    if (!chart || chart.isDisposed()) return;

    const samplePlots = sortedPlots.slice(0, 7);
    const xNames =
      samplePlots.length > 0
        ? samplePlots.map((p) => (p.name || p.plot_id).slice(0, 5))
        : ["地块01", "地块02", "地块03", "地块04", "地块05", "地块06"];
    const gviValues =
      samplePlots.length > 0
        ? samplePlots.map((p) => Number(percentPointValue(p.gvi_mean, 0).toFixed(1)))
        : [28.4, 22.1, 31.5, 19.8, 25.6, 27.2];
    const svfValues =
      samplePlots.length > 0
        ? samplePlots.map((p) => Number(percentPointValue(p.svf_mean, 0).toFixed(1)))
        : [44.2, 38.6, 46.0, 35.4, 41.8, 43.5];

    chart.setOption({
      backgroundColor: "transparent",
      animation: true,
      animationDuration: 420,
      animationEasing: "cubicOut",
      animationDurationUpdate: 300,
      animationEasingUpdate: "cubicOut",
      textStyle: { fontFamily: UD_FONT_FAMILY },
      tooltip: {
        ...DATAV_TOOLTIP_BASE,
        trigger: "axis",
      },
      legend: {
        top: 0,
        right: 8,
        textStyle: { color: "#cbd5e1", fontSize: 11, fontFamily: UD_FONT_FAMILY },
        data: ["绿视率 GVI (%)", "天空开阔度 SVF (%)"],
      },
      grid: { left: 36, right: 16, top: 28, bottom: 24 },
      xAxis: {
        type: "category",
        data: xNames,
        axisLine: { lineStyle: { color: "rgba(148, 163, 184, 0.2)" } },
        axisLabel: { color: "#cbd5e1", fontSize: 10, fontFamily: UD_FONT_FAMILY },
      },
      yAxis: {
        type: "value",
        splitLine: { lineStyle: { color: "rgba(148, 163, 184, 0.12)" } },
        axisLabel: { color: "#94a3b8", fontSize: 10, fontFamily: UD_FONT_FAMILY },
      },
      series: [
        {
          name: "绿视率 GVI (%)",
          type: "bar",
          barWidth: 11,
          itemStyle: {
            color: "#10b981",
            borderRadius: [4, 4, 0, 0],
          },
          data: gviValues,
        },
        {
          name: "天空开阔度 SVF (%)",
          type: "line",
          smooth: true,
          symbolSize: 6,
          itemStyle: { color: "#38bdf8" },
          lineStyle: { color: "#38bdf8", width: 2 },
          data: svfValues,
        },
      ],
    });
  }, [sortedPlots]);

  const toggleFullscreen = useCallback(() => {
    if (typeof document === "undefined") return;
    if (!document.fullscreenElement) {
      document.documentElement
        .requestFullscreen()
        .then(() => setIsFullscreen(true))
        .catch(() => {});
    } else {
      document
        .exitFullscreen()
        .then(() => setIsFullscreen(false))
        .catch(() => {});
    }
  }, []);

  const evidenceChainItems = useMemo(() => {
    if (
      Array.isArray(datavPayload?.evidence_chain) &&
      datavPayload!.evidence_chain.length > 0
    ) {
      return datavPayload!.evidence_chain;
    }
    return [
      {
        stage: "Stage 00-02",
        title: "DuckDB Spatial 全量基底建库与拓扑质检",
        status: "已就绪",
        metric: `${kpiSummary.totalBuildings.toLocaleString()} 栋建筑 · WGS-84`,
      },
      {
        stage: "Stage 04",
        title: "rustworkx 全路网无截断多半径空间句法",
        status: "已就绪",
        metric: `${kpiSummary.totalRoads.toLocaleString()} 轴线段 · Rn=${kpiSummary.meanIntRn}`,
      },
      {
        stage: "Stage 05",
        title: "AHP-MPI 多源融合靶向地块锁定",
        status: lockedTargetPlot ? "已锁定" : "待锁定",
        metric: lockedTargetPlot
          ? `${lockedTargetPlot.name} (${Number(lockedTargetPlot.mpi_score ?? 86).toFixed(1)}分)`
          : `${kpiSummary.totalPlots} 个重点更新单元`,
      },
      {
        stage: "Stage 07-12",
        title: "混合 RAG 法定条文知识库永久保护",
        status: "运行中",
        metric: `${kpiSummary.ragRulesCount} 条法定控规与技术标准`,
      },
    ];
  }, [datavPayload, kpiSummary, lockedTargetPlot]);

  const isHydrating = (loading || storeLoading) && effectivePlots.length === 0;

  return (
    <div
      className={`w-full bg-gradient-to-b from-[#080d18] via-[#0b1322] to-[#080d18] text-slate-100 select-none ${
        embedded
          ? "rounded-2xl border border-white/10 shadow-2xl overflow-hidden"
          : "min-h-screen flex flex-col"
      }`}
    >
      {/* Top Digital Command Center Header */}
      <header
        className="px-5 py-3.5 border-b border-white/[0.08] flex flex-wrap items-center justify-between gap-4"
        style={{
          background: "rgba(11, 19, 34, 0.84)",
          backdropFilter: "saturate(180%) blur(20px)",
          WebkitBackdropFilter: "saturate(180%) blur(20px)",
        }}
      >
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-sky-500/15 border border-sky-400/25 flex items-center justify-center text-sky-300">
            <Compass className="w-5 h-5" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="px-2 py-0.5 text-[11px] font-bold tracking-wider uppercase rounded-md bg-sky-500/15 text-sky-300 border border-sky-400/25 ud-tabular">
                sc-datav · Stage 14
              </span>
              <span className="text-xs font-medium text-slate-300">
                {activeProject.city || "长春市"} · 城市更新全域空间态势指挥大屏
              </span>
            </div>
            <h1 className="text-base md:text-lg font-bold tracking-tight text-white mt-0.5">
              {activeProject.name}
            </h1>
          </div>
        </div>

        {/* Center Engine Telemetry Badges */}
        <div className="hidden xl:flex items-center gap-3 ud-tabular">
          <div className="px-3 py-1.5 rounded-xl bg-white/[0.04] border border-white/[0.08] flex items-center gap-2">
            <Building2 className="w-4 h-4 text-sky-400" />
            <div>
              <div className="text-[10px] text-slate-400">全量三维建筑白模</div>
              <div className="text-xs font-bold text-white">
                {kpiSummary.totalBuildings.toLocaleString()}{" "}
                <span className="text-sky-400">栋</span>
              </div>
            </div>
          </div>

          <div className="px-3 py-1.5 rounded-xl bg-white/[0.04] border border-white/[0.08] flex items-center gap-2">
            <Network className="w-4 h-4 text-amber-400" />
            <div>
              <div className="text-[10px] text-slate-400">rustworkx 全路网句法</div>
              <div className="text-xs font-bold text-white">
                {kpiSummary.totalRoads.toLocaleString()}{" "}
                <span className="text-amber-400">段 (零截断)</span>
              </div>
            </div>
          </div>

          <div className="px-3 py-1.5 rounded-xl bg-white/[0.04] border border-white/[0.08] flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-emerald-400" />
            <div>
              <div className="text-[10px] text-slate-400">混合 RAG 规范锚定</div>
              <div className="text-xs font-bold text-white">
                {kpiSummary.ragRulesCount}{" "}
                <span className="text-emerald-400">条法定国标</span>
              </div>
            </div>
          </div>
        </div>

        {/* Right Controls & Live Clock */}
        <div className="flex items-center gap-2">
          <div className="px-3 py-1.5 rounded-xl bg-white/[0.04] border border-white/[0.08] flex items-center gap-2 text-xs text-sky-300 ud-tabular">
            <Clock className="w-3.5 h-3.5 text-sky-400" />
            <span>{clockText}</span>
          </div>

          <button
            type="button"
            onClick={() => {
              loadDatavPayload();
              refreshFusedPlots();
            }}
            className="ud-btn-press px-3 py-1.5 rounded-xl bg-white/[0.06] hover:bg-white/[0.12] border border-white/[0.1] text-xs font-medium text-slate-100 flex items-center gap-1.5 transition-colors"
            title="刷新全域融合态势数据"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin text-sky-400" : ""}`} />
            <span>同步</span>
          </button>

          {embedded && (
            <button
              type="button"
              onClick={() => openDatavPopout(activeProjectId)}
              className="ud-btn-press px-3 py-1.5 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] text-xs font-semibold text-white flex items-center gap-1.5 shadow transition-colors"
            >
              <ExternalLink className="w-3.5 h-3.5" />
              <span>副屏弹出</span>
            </button>
          )}

          <button
            type="button"
            onClick={toggleFullscreen}
            className="ud-btn-press px-3 py-1.5 rounded-xl bg-white/[0.06] hover:bg-white/[0.12] border border-white/[0.1] text-xs font-medium text-slate-100 flex items-center gap-1.5 transition-colors"
          >
            {isFullscreen ? (
              <>
                <Minimize2 className="w-3.5 h-3.5 text-sky-400" />
                <span>退出全屏</span>
              </>
            ) : (
              <>
                <Maximize2 className="w-3.5 h-3.5 text-sky-400" />
                <span>全屏</span>
              </>
            )}
          </button>
        </div>
      </header>

      {/* Main 3-Wing Command Grid */}
      <div className="flex-1 p-4 grid grid-cols-12 gap-4">
        {/* LEFT WING (3 cols) */}
        <div className="col-span-12 lg:col-span-3 flex flex-col gap-4">
          {/* Card 1: Landuse Composition Ring Chart */}
          <div className="rounded-2xl p-3.5 flex flex-col" style={DATAV_GLASS_CARD_STYLE}>
            <div className="flex items-center justify-between mb-2">
              <div className="flex items-center gap-2">
                <Layers className="w-4 h-4 text-sky-400" />
                <h2 className="text-xs font-bold tracking-wide text-white uppercase">
                  用地现状构成结构
                </h2>
              </div>
              <span className="text-[11px] text-sky-300 ud-tabular">100% 矢量融合</span>
            </div>
            <div className="relative w-full h-44">
              {isHydrating && (
                <div className="absolute inset-2 z-10">
                  <div className="ud-shimmer w-full h-full rounded-xl !bg-slate-800/75" />
                </div>
              )}
              <div ref={landuseChartRef} className="w-full h-full" />
            </div>
          </div>

          {/* Card 2: AHP-MPI Horizontal Ranking Bar Chart */}
          <div className="rounded-2xl p-3.5 flex flex-col" style={DATAV_GLASS_CARD_STYLE}>
            <div className="flex items-center justify-between mb-2">
              <div className="flex items-center gap-2">
                <TrendingUp className="w-4 h-4 text-sky-400" />
                <h2 className="text-xs font-bold tracking-wide text-white uppercase">
                  AHP-MPI 重点地块潜力排行
                </h2>
              </div>
              <span className="text-[10px] text-slate-300">点击柱体联动 3D</span>
            </div>
            <div className="relative w-full h-52">
              {isHydrating && (
                <div className="absolute inset-2 z-10">
                  <div className="ud-shimmer w-full h-full rounded-xl !bg-slate-800/75" />
                </div>
              )}
              <div ref={mpiBarChartRef} className="w-full h-full" />
            </div>
          </div>

          {/* Card 3: Active / Locked Target Plot Metrics Card */}
          <div
            className="rounded-2xl p-3.5 flex-1 flex flex-col justify-between"
            style={DATAV_GLASS_CARD_STYLE}
          >
            <div>
              <div className="flex items-center justify-between mb-2.5">
                <div className="flex items-center gap-2">
                  <Target className="w-4 h-4 text-emerald-400" />
                  <h2 className="text-xs font-bold tracking-wide text-white uppercase">
                    当前靶向单元全维画像
                  </h2>
                </div>
                {lockedTargetPlot &&
                String(lockedTargetPlot.plot_id) === String(activePlot?.plot_id) ? (
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-400/30">
                    已锁定全局靶点
                  </span>
                ) : (
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-sky-500/15 text-sky-300 border border-sky-400/25">
                    实时检视中
                  </span>
                )}
              </div>

              {isHydrating ? (
                <div className="space-y-2.5">
                  <div className="ud-shimmer h-10 rounded-xl !bg-slate-800/75" />
                  <div className="grid grid-cols-3 gap-2">
                    {[0, 1, 2, 3, 4, 5].map((sk) => (
                      <div key={sk} className="ud-shimmer h-12 rounded-lg !bg-slate-800/75" />
                    ))}
                  </div>
                </div>
              ) : activePlot ? (
                <div className="space-y-2.5 ud-tabular">
                  <div className="flex items-baseline justify-between border-b border-white/[0.08] pb-2">
                    <div className="min-w-0">
                      <div className="text-sm font-bold text-white truncate">{activePlot.name}</div>
                      <div className="text-[11px] text-slate-400 truncate">
                        单元编号: {activePlot.plot_id} · {activePlot.dominant_landuse || "综合更新区"}
                      </div>
                    </div>
                    <div className="text-right shrink-0 ml-2">
                      <div className="text-[10px] text-sky-300">MPI 综合指数</div>
                      <div className="text-lg font-extrabold text-sky-400">
                        {Number(activePlot.mpi_score ?? 84.5).toFixed(1)}
                      </div>
                    </div>
                  </div>

                  <div className="grid grid-cols-3 gap-2 text-center">
                    <div className="p-2 rounded-xl bg-white/[0.04] border border-white/[0.06]">
                      <div className="text-[10px] text-slate-400">用地面积</div>
                      <div className="text-xs font-bold text-white mt-0.5">
                        {(Number(activePlot.area_m2 || 0) / 10000).toFixed(2)} ha
                      </div>
                    </div>
                    <div className="p-2 rounded-xl bg-white/[0.04] border border-white/[0.06]">
                      <div className="text-[10px] text-slate-400">现状容积率 FAR</div>
                      <div className="text-xs font-bold text-sky-300 mt-0.5">
                        {Number(activePlot.far || 0).toFixed(2)}
                      </div>
                    </div>
                    <div className="p-2 rounded-xl bg-white/[0.04] border border-white/[0.06]">
                      <div className="text-[10px] text-slate-400">建筑密度 BCR</div>
                      <div className="text-xs font-bold text-amber-300 mt-0.5">
                        {bcrToPercent(activePlot.bcr, 0).toFixed(1)}%
                      </div>
                    </div>
                    <div className="p-2 rounded-xl bg-white/[0.04] border border-white/[0.06]">
                      <div className="text-[10px] text-slate-400">街景绿视率 GVI</div>
                      <div className="text-xs font-bold text-emerald-300 mt-0.5">
                        {percentPointValue(activePlot.gvi_mean, 0).toFixed(1)}%
                      </div>
                    </div>
                    <div className="p-2 rounded-xl bg-white/[0.04] border border-white/[0.06]">
                      <div className="text-[10px] text-slate-400">天空开阔度 SVF</div>
                      <div className="text-xs font-bold text-sky-300 mt-0.5">
                        {percentPointValue(activePlot.svf_mean, 0).toFixed(1)}%
                      </div>
                    </div>
                    <div className="p-2 rounded-xl bg-white/[0.04] border border-white/[0.06]">
                      <div className="text-[10px] text-slate-400">句法整合度</div>
                      <div className="text-xs font-bold text-indigo-300 mt-0.5">
                        {Number(activePlot.syntax_int_mean || 0).toFixed(2)}
                      </div>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="py-5 text-center space-y-2">
                  <div className="text-xs text-slate-300 font-semibold">
                    当前工程尚未导入重点更新地块
                  </div>
                  <div className="flex items-center justify-center gap-2">
                    {embedded && (
                      <button
                        type="button"
                        onClick={() => setActiveRoute("wb1", "assets")}
                        className="ud-btn-press px-2.5 py-1 rounded-lg bg-[#0071e3] text-white text-[11px] font-semibold"
                      >
                        导入空间矢量
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => {
                        if (!embedded) {
                          window.location.hash = "#/home?openSettings=1";
                          setActiveRoute("home");
                        }
                        setSettingsOpen(true);
                      }}
                      className="ud-btn-press px-2.5 py-1 rounded-lg bg-white/[0.08] border border-white/[0.12] text-slate-200 text-[11px] font-semibold flex items-center gap-1"
                    >
                      <Settings className="w-3 h-3" />
                      <span>配置密钥</span>
                    </button>
                  </div>
                </div>
              )}
            </div>

            {activePlot && (
              <div className="mt-3 flex flex-col gap-1.5">
                {embedded ? (
                  <button
                    type="button"
                    onClick={async () => {
                      await lockTargetPlot(activePlot);
                      setActiveRoute("wb2", "strategy");
                    }}
                    className="ud-btn-press w-full py-2 px-3 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] text-xs font-bold text-white flex items-center justify-center gap-1.5 shadow transition-all"
                  >
                    <Lock className="w-3.5 h-3.5" />
                    <span className="truncate">锁定为靶向更新地块并前往工作台 02</span>
                    <ArrowRight className="w-3.5 h-3.5 shrink-0" />
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() => lockTargetPlot(activePlot)}
                    className="ud-btn-press w-full py-2 px-3 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-xs font-bold text-white flex items-center justify-center gap-1.5 shadow transition-all"
                  >
                    <Lock className="w-3.5 h-3.5" />
                    <span>锁定 {activePlot.name} 为全局靶向地块</span>
                  </button>
                )}
              </div>
            )}
          </div>
        </div>

        {/* CENTER STAGE (6 cols): 3D Digital Twin Sandbox + Bottom KPI Ribbon */}
        <div className="col-span-12 lg:col-span-6 flex flex-col gap-4">
          <div className="rounded-2xl bg-[#0b1322] border border-white/[0.1] overflow-hidden shadow-2xl relative flex-1 min-h-[480px]">
            <SpatialMap3D
              height={embedded ? 560 : "calc(100vh - 235px)"}
              compactHud
              selectedPlotId={selectedPlotId}
              onSelectPlot={(id) => setSelectedPlotId(id)}
              onLockPlot={(p) => lockTargetPlot(p)}
            />
          </div>

          {/* Bottom 6-KPI High-Contrast Ribbon (Tabular) */}
          <div className="grid grid-cols-2 sm:grid-cols-3 xl:grid-cols-6 gap-2.5 ud-tabular">
            <div className="rounded-2xl p-3" style={DATAV_GLASS_CARD_STYLE}>
              <div className="text-[11px] text-slate-400">片区平均容积率</div>
              <div className="text-lg font-extrabold text-sky-300 mt-0.5">
                {kpiSummary.avgFar}
              </div>
              <div className="text-[10px] text-slate-400">FAR · 空间强度</div>
            </div>

            <div className="rounded-2xl p-3" style={DATAV_GLASS_CARD_STYLE}>
              <div className="text-[11px] text-slate-400">平均建筑密度</div>
              <div className="text-lg font-extrabold text-amber-300 mt-0.5">
                {kpiSummary.avgBcr}%
              </div>
              <div className="text-[10px] text-slate-400">BCR · 基底覆盖</div>
            </div>

            <div className="rounded-2xl p-3" style={DATAV_GLASS_CARD_STYLE}>
              <div className="text-[11px] text-slate-400">街景平均绿视率</div>
              <div className="text-lg font-extrabold text-emerald-300 mt-0.5">
                {kpiSummary.avgGvi}%
              </div>
              <div className="text-[10px] text-slate-400">GVI · 视觉生态</div>
            </div>

            <div className="rounded-2xl p-3" style={DATAV_GLASS_CARD_STYLE}>
              <div className="text-[11px] text-slate-400">天空平均开阔度</div>
              <div className="text-lg font-extrabold text-sky-300 mt-0.5">
                {kpiSummary.avgSvf}%
              </div>
              <div className="text-[10px] text-slate-400">SVF · 微气候通风</div>
            </div>

            <div className="rounded-2xl p-3" style={DATAV_GLASS_CARD_STYLE}>
              <div className="text-[11px] text-slate-400">路网全局整合度</div>
              <div className="text-lg font-extrabold text-indigo-300 mt-0.5">
                {kpiSummary.meanIntRn}
              </div>
              <div className="text-[10px] text-slate-400">Rn · rustworkx</div>
            </div>

            <div className="rounded-2xl p-3" style={DATAV_GLASS_CARD_STYLE}>
              <div className="text-[11px] text-slate-400">历史风貌保护建筑</div>
              <div className="text-lg font-extrabold text-rose-300 mt-0.5">
                {kpiSummary.histBldgCount} <span className="text-xs font-normal">处</span>
              </div>
              <div className="text-[10px] text-slate-400">紫线刚性保护</div>
            </div>
          </div>
        </div>

        {/* RIGHT WING (3 cols) */}
        <div className="col-span-12 lg:col-span-3 flex flex-col gap-4">
          {/* Card 1: 6-Dimension Diagnostic Radar Chart */}
          <div className="rounded-2xl p-3.5 flex flex-col" style={DATAV_GLASS_CARD_STYLE}>
            <div className="flex items-center justify-between mb-1">
              <div className="flex items-center gap-2">
                <Activity className="w-4 h-4 text-sky-400" />
                <h2 className="text-xs font-bold tracking-wide text-white uppercase">
                  六维空间诊断雷达对比
                </h2>
              </div>
              <span className="text-[11px] text-sky-300 ud-tabular">
                {activePlot?.plot_id || "PLOT-01"}
              </span>
            </div>
            <div className="relative w-full h-52">
              {isHydrating && (
                <div className="absolute inset-2 z-10">
                  <div className="ud-shimmer w-full h-full rounded-xl !bg-slate-800/75" />
                </div>
              )}
              <div ref={radarChartRef} className="w-full h-full" />
            </div>
          </div>

          {/* Card 2: Streetview GVI / SVF Distribution Chart */}
          <div className="rounded-2xl p-3.5 flex flex-col" style={DATAV_GLASS_CARD_STYLE}>
            <div className="flex items-center justify-between mb-1">
              <div className="flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-emerald-400" />
                <h2 className="text-xs font-bold tracking-wide text-white uppercase">
                  重点单元 GVI 绿视率 / SVF 分布
                </h2>
              </div>
              <span className="text-[10px] text-emerald-300">街景语义分割</span>
            </div>
            <div className="relative w-full h-44">
              {isHydrating && (
                <div className="absolute inset-2 z-10">
                  <div className="ud-shimmer w-full h-full rounded-xl !bg-slate-800/75" />
                </div>
              )}
              <div ref={streetviewChartRef} className="w-full h-full" />
            </div>
          </div>

          {/* Card 3: Real-time Planning Evidence Chain Status List */}
          <div
            className="rounded-2xl p-3.5 flex-1 flex flex-col justify-between"
            style={DATAV_GLASS_CARD_STYLE}
          >
            <div>
              <div className="flex items-center justify-between mb-2.5">
                <div className="flex items-center gap-2">
                  <Cpu className="w-4 h-4 text-sky-400" />
                  <h2 className="text-xs font-bold tracking-wide text-white uppercase">
                    全周期空间证据链态势
                  </h2>
                </div>
                <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-sky-500/15 text-sky-300 border border-sky-400/20">
                  实时闭环
                </span>
              </div>

              <div className="space-y-2 ud-tabular">
                {evidenceChainItems.map((item, idx) => (
                  <div
                    key={idx}
                    className="p-2.5 rounded-xl bg-white/[0.04] border border-white/[0.06] flex items-start justify-between gap-2"
                  >
                    <div className="flex items-start gap-2">
                      <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
                      <div>
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300 font-semibold">
                            {item.stage}
                          </span>
                          <span className="text-xs font-semibold text-white">
                            {item.title}
                          </span>
                        </div>
                        {item.metric && (
                          <div className="text-[11px] text-slate-300 mt-0.5">
                            {item.metric}
                          </div>
                        )}
                      </div>
                    </div>
                    <span className="text-[10px] font-bold text-emerald-300 shrink-0">
                      {item.status}
                    </span>
                  </div>
                ))}
              </div>
            </div>

            <div className="mt-3 pt-2 border-t border-white/[0.08] flex items-center justify-between text-[11px] text-slate-400">
              <span className="flex items-center gap-1">
                <Database className="w-3.5 h-3.5 text-sky-400" />
                DuckDB + MapLibre + Deck.GL
              </span>
              <span className="text-sky-300 font-medium">High-Contrast Pro</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default DatavPopoutView;
