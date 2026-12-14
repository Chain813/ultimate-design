import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import * as echarts from "echarts";
import {
  Activity,
  Building2,
  MapPin,
  Clock,
  Compass,
  Cpu,
  Database,
  ExternalLink,
  Layers,
  Maximize2,
  Minimize2,
  Network,
  RefreshCw,
  Settings,
  Sparkles,
  Target,
  TrendingUp,
} from "lucide-react";
import { SpatialMap3D } from "../components/SpatialMap3D";
import { apiGet, openDatavPopout } from "../services/apiClient";
import { useStudioStore } from "../store/useStudioStore";
import { bcrToPercent, parseFiniteMetric } from "../utils/metrics";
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
  active_project_id?: string;
  project_version?: number;
  diagnosis_stamp?: string;
  mpi_ranking?: FusedPlot[];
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

// A zero is an observation, not a fallback. Unknown inputs never become a percentage.
function measured(value: unknown, max = Infinity): number | null {
  if (typeof value !== "number" && !(typeof value === "string" && value.trim())) return null;
  const n = parseFiniteMetric(value);
  return n !== null && n >= 0 && n <= max ? n : null;
}

function count(value: unknown) {
  const n = measured(value);
  return Number.isSafeInteger(n) ? n : null;
}

function display(n: number | null, digits = 1, unit = "") {
  return n === null ? "暂无" : Number(n.toPrecision(14)).toLocaleString("zh-CN", {
    useGrouping: false, minimumFractionDigits: digits, maximumFractionDigits: digits,
  }) + unit;
}

function mean(values: (number | null)[]) {
  const present = values.filter((n): n is number => n !== null);
  return present.length ? present.reduce((a, b) => a + b, 0) / present.length : null;
}

const RADAR_AXES = ["土地开发潜力", "建筑更新迫切度", "商业业态活力", "绿视与微气候", "交通可达性", "公众舆情期望"];
function verifiedRadar(score?: FusedPlot) {
  const values = RADAR_AXES.map(key => measured(score?.radar?.[key], 100));
  return values.every((v): v is number => v !== null) ? values : null;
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
    lockedTargetPlot: locked,
    projectViewport,
    mpiResult,
    loading: storeLoading,
    setActiveRoute,
    setSettingsOpen,
    setSelectedPlotId,
    mvtRevision,
    refreshFusedPlots,
  } = useStudioStore();

  const [snapshot, setSnapshot] = useState<{revision:number; data:DatavPayload} | null>(null);
  const datavPayload = snapshot?.data.active_project_id === activeProjectId && snapshot?.revision === mvtRevision
    ? snapshot.data : null;
  const dashboardSeq = useRef(0);
  const [loading, setLoading] = useState(true);
  const [loadIssue, setLoadIssue] = useState(false);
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

  // Check both the requested owner and the actual receipt before displaying data.
  const loadDatavPayload = useCallback(async () => {
    const seq = ++dashboardSeq.current;
    const current = () => seq === dashboardSeq.current &&
      useStudioStore.getState().activeProjectId === activeProjectId &&
      useStudioStore.getState().mvtRevision === mvtRevision;
    setLoading(true);
    setLoadIssue(false);
    setSnapshot(null);
    try {
      const data = await apiGet<DatavPayload>("/api/v1/diagnosis/datav/payload");
      if (!current()) return;
      if (!activeProjectId || data?.status !== "ok" || data.active_project_id !== activeProjectId ||
          (data.project_id != null && data.project_id !== activeProjectId) ||
          (data.viewport?.project_id != null && data.viewport.project_id !== activeProjectId)) {
        setLoadIssue(true);
        return;
      }
      setSnapshot({revision:mvtRevision, data});
    } catch {
      if (current()) setLoadIssue(true);
    } finally {
      if (current()) setLoading(false);
    }
  }, [activeProjectId, mvtRevision]);

  useEffect(() => {
    setSnapshot(null);
    void loadDatavPayload();
    return () => { ++dashboardSeq.current; };
  }, [loadDatavPayload]);

  const activeProject = useMemo(
    () =>
      projects.find((p) => p.id === activeProjectId) || {
        id: activeProjectId,
        name:
          datavPayload?.site_name ||
          datavPayload?.project_name ||
          (enginesHud?.active_project_id === activeProjectId && enginesHud.active_project_name) ||
          activeProjectId,
        city: datavPayload?.city_name || datavPayload?.city || "未设置城市",
      },
    [projects, activeProjectId, datavPayload, enginesHud]
  );

  // Old DataV rows include global defaults. Only trust measured /fused-plots fields
  // (missing_layers metadata) or positive, per-field sample counts.
  const effectivePlots = useMemo(() => {
    const fromStore = !!activeProjectId && projectViewport?.project_id === activeProjectId;
    const reported = datavPayload?.fused_plots ?? datavPayload?.plots;
    const version = count(datavPayload?.project_version);
    const stamp = datavPayload?.diagnosis_stamp;
    const verified = typeof stamp === "string" && version !== null &&
      /^\d+:\d+$/.test(stamp) && stamp.endsWith(":" + version) &&
      datavPayload?.project_id === activeProjectId;
    const local = new Map((fromStore ? fusedPlots : [])
      .filter(p => p.project_id == null || p.project_id === activeProjectId)
      .map(p => [String(p.plot_id), p]));
    const source: FusedPlot[] = Array.isArray(reported) ? reported : [...local.values()];
    const rows = source.filter(p => p && String(p.plot_id ?? "").trim() &&
      (p.project_id == null || p.project_id === activeProjectId)).map(p => {
      const observed = local.get(String(p.plot_id));
      return !verified && observed?.name === p.name && Array.isArray(observed?.missing_layers)
        ? observed : p;
    });
    const rankings = [datavPayload?.mpi_ranking,
      mpiResult?.status === "ok" && mpiResult.project_id === activeProjectId ? mpiResult.ranking : null];
    const scores = new Map<string, FusedPlot>();
    if (verified) {
      for (const ranking of rankings) {
        if (!Array.isArray(ranking)) continue;
        for (const score of ranking) {
          if (score?.project_id === activeProjectId && score.diagnosis_stamp === stamp &&
              measured(score.mpi_score, 100) !== null) scores.set(String(score.plot_id), score);
        }
        if (scores.size) break;
      }
    }
    return rows.map(p => {
      const missing = Array.isArray(p.missing_layers) ? p.missing_layers : null;
      const buildings = !missing?.includes("buildings") &&
        count(datavPayload?.building_count) !== 0 && (!!missing || !!count(datavPayload?.building_count));
      const bcr = buildings ? measured(p.bcr, 100) : null;
      const area = measured(p.area_m2);
      const sample = (key: "gvi" | "svf") => {
        if (missing?.includes("gvi") || count(datavPayload?.gvi_count) === 0) return null;
        const field = key + "_samples";
        if (field in p ? !count(p[field]) : !missing) return null;
        return measured(p[key + "_mean"], 100);
      };
      const score = scores.get(String(p.plot_id));
      const match = p.name && score?.name === p.name && missing?.length === 0 &&
        !p.missing_metrics?.length && !score?.missing_metrics?.length && score?.comparable !== false
        ? score : undefined;
      return {
        ...p,
        area: area === null ? null : area / 10000,
        farValue: buildings ? measured(p.far) : null,
        density: bcr === null ? null : bcrToPercent(bcr),
        history: buildings ? count(p.hist_bldg_count) : null,
        gvi: sample("gvi"), svf: sample("svf"),
        syntax: count(p.syntax_samples) ? measured(p.syntax_int_mean) : null,
        mpi_score: measured(match?.mpi_score, 100),
        axes: verifiedRadar(match),
      };
    });
  }, [activeProjectId, projectViewport, datavPayload, fusedPlots, mpiResult, mvtRevision]);

  const selectedId = String(selectedPlotId ?? "").trim();
  const activePlot = effectivePlots.find(p => String(p.plot_id) === selectedId);
  const target = locked ?? datavPayload?.target_plot;
  const lockedTargetPlot = target?.project_id === activeProjectId
    ? effectivePlots.find(p => String(p.plot_id) === String(target.plot_id) && p.name === target.name)
    : undefined;
  const sortedPlots = useMemo(() => effectivePlots.filter(p => p.mpi_score !== null)
    .sort((a, b) => Number(b.mpi_score) - Number(a.mpi_score)), [effectivePlots]);
  const samples = useMemo(() => effectivePlots.filter(p => p.gvi !== null || p.svf !== null)
    .slice(0, 7), [effectivePlots]);
  const kpiSummary = useMemo(() => {
    const syntax = datavPayload?.spatial_syntax;
    const segments = (syntax?.status == null || syntax.status === "ok") &&
        (syntax?.project_id == null || syntax.project_id === activeProjectId)
      ? count(syntax?.total_segments) : null;
    const history = effectivePlots.map(p => p.history);
    return {
      totalBuildings: count(datavPayload?.building_count),
      totalRoads: segments,
      samples: count(datavPayload?.gvi_count),
      avgFar: mean(effectivePlots.map(p => p.farValue)),
      avgBcr: mean(effectivePlots.map(p => p.density)),
      avgGvi: mean(effectivePlots.map(p => p.gvi)),
      avgSvf: mean(effectivePlots.map(p => p.svf)),
      meanIntRn: segments ? measured(syntax?.mean_int_rn) : null,
      histBldgCount: history.length && history.every((h): h is number => h !== null)
        ? history.reduce((sum, n) => sum + n, 0) : null,
    };
  }, [activeProjectId, datavPayload, effectivePlots]);

  // The backend reports counts among the top land-use classes, not area ratios.
  const landuseSeriesData = useMemo(() => {
    const items = datavPayload?.landuse_chart;
    if (!Array.isArray(items)) return [];
    return items.filter(item => item?.name && count(item.value)).map(item => ({
      name: item.name, value: Number(item.value),
      itemStyle: {color: item.color || DEFAULT_LANDUSE_COLORS[item.name]},
    }));
  }, [datavPayload]);

  // Mount all 4 ECharts instances once + ResizeObserver cleanup
  useLayoutEffect(() => {
    const lu = bindChartWithResizeObserver(landuseChartRef.current);
    landuseInstanceRef.current = lu.chart;

    const mpi = bindChartWithResizeObserver(mpiBarChartRef.current, (params: any) => {
      const pid = params?.data?.plotId;
      if (pid != null && String(pid).trim()) {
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
  }, [setSelectedPlotId, activeProjectId, mvtRevision]);

  // 1. ECharts 5 Option Update: Landuse Composition Ring Chart
  useLayoutEffect(() => {
    const chart = landuseInstanceRef.current;
    if (!chart || chart.isDisposed()) return;
    if (!landuseSeriesData.length) {
      chart.clear();
      return;
    }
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
    }, {notMerge: true});
  }, [landuseSeriesData]);

  // 2. ECharts 5 Option Update: AHP-MPI Plot Ranking Horizontal Bar Chart
  useLayoutEffect(() => {
    const chart = mpiBarInstanceRef.current;
    if (!chart || chart.isDisposed()) return;

    if (!sortedPlots.length) {
      chart.clear();
      return;
    }
    const topPlots = sortedPlots.slice(0, 8).reverse();
    const yLabels = topPlots.map((p) => p.name || p.plot_id);
    const scores = topPlots.map((p) => ({
      value: Number(Number(p.mpi_score).toFixed(1)),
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
    }, {notMerge: true});
  }, [sortedPlots, activePlot?.plot_id, lockedTargetPlot?.plot_id]);

  // 3. ECharts 5 Option Update: 6-Dimension Diagnostic Radar Chart
  useLayoutEffect(() => {
    const chart = radarInstanceRef.current;
    if (!chart || chart.isDisposed()) return;

    if (!activePlot?.axes) {
      chart.clear();
      return;
    }
    const activeVector = activePlot.axes;
    const verified = sortedPlots.map(row => row.axes).filter((v): v is number[] => v !== null);
    const districtMean = verified.length > 1
      ? RADAR_AXES.map((_, i) => mean(verified.map(values => values[i]))) : null;
    const plotTitle = activePlot.name;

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
        data: districtMean ? [plotTitle, "已评分地块均值"] : [plotTitle],
      },
      radar: {
        radius: "60%",
        center: ["50%", "44%"],
        nameGap: 8,
        indicator: RADAR_AXES.map(name => ({name, max: 100})),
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
            ...(districtMean ? [{
              value: districtMean,
              name: "已评分地块均值",
              areaStyle: { color: "rgba(148, 163, 184, 0.14)" },
              lineStyle: { color: "#94a3b8", width: 1.5, type: "dashed" as const },
              itemStyle: { color: "#94a3b8" },
            }] : []),
          ],
        },
      ],
    }, {notMerge: true});
  }, [activePlot, sortedPlots]);

  // 4. ECharts 5 Option Update: Streetview GVI / SVF Distribution Chart
  useLayoutEffect(() => {
    const chart = streetviewInstanceRef.current;
    if (!chart || chart.isDisposed()) return;

    if (!samples.length) {
      chart.clear();
      return;
    }
    const xNames = samples.map(p => String(p.name || p.plot_id).slice(0, 5));
    const gviValues = samples.map(p => p.gvi);
    const svfValues = samples.map(p => p.svf);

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
          smooth: false,
          symbolSize: 6,
          itemStyle: { color: "#38bdf8" },
          lineStyle: { color: "#38bdf8", width: 2 },
          data: svfValues,
        },
      ],
    }, {notMerge: true});
  }, [samples]);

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

  const evidenceChainItems = [
    { stage:"01", title:"地块资料质检", status:effectivePlots.length ? "待核验" : "暂无",
      metric:effectivePlots.length ? `${effectivePlots.length} 个地块 · 未提供质检结果` : "暂无地块资料" },
    { stage:"04", title:"空间句法", status:kpiSummary.meanIntRn === null ? "待核验" : "有结果",
      metric:kpiSummary.meanIntRn === null ? "暂无可核验的整合度" : `Rn ${display(kpiSummary.meanIntRn, 3)}` },
    { stage:"05", title:"地块评分", status:sortedPlots.length ? "有结果" : "待核验",
      metric:sortedPlots.length ? `${sortedPlots.length} 个地块有本版评分` : "暂无本工程当前版本评分" },
    { stage:"05", title:"设计地块", status:lockedTargetPlot ? "已指定" : "未指定",
      metric:lockedTargetPlot?.name },
    ...(enginesHud?.active_project_id === activeProjectId && count(enginesHud.rag_rules_count)
      ? [{ stage:"RAG", title:"知识库片段", status:"已加载", metric:`${enginesHud.rag_rules_count} 个片段` }] : []),
  ];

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
                {activeProject.city || "未设置城市"} · 城市更新全域空间态势指挥大屏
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
              <div className="text-[10px] text-slate-400">建筑记录</div>
              <div className="text-xs font-bold text-white">
                {kpiSummary.totalBuildings === null ? "暂无" : `${kpiSummary.totalBuildings.toLocaleString()} 栋`}
              </div>
            </div>
          </div>

          <div className="px-3 py-1.5 rounded-xl bg-white/[0.04] border border-white/[0.08] flex items-center gap-2">
            <Network className="w-4 h-4 text-amber-400" />
            <div>
              <div className="text-[10px] text-slate-400">句法路段</div>
              <div className="text-xs font-bold text-white">
                {kpiSummary.totalRoads === null ? "暂无" : `${kpiSummary.totalRoads.toLocaleString()} 段`}
              </div>
            </div>
          </div>

          <div className="px-3 py-1.5 rounded-xl bg-white/[0.04] border border-white/[0.08] flex items-center gap-2">
            <MapPin className="w-4 h-4 text-emerald-400" />
            <div>
              <div className="text-[10px] text-slate-400">街景采样点</div>
              <div className="text-xs font-bold text-white">
                {kpiSummary.samples === null ? "暂无" : `${kpiSummary.samples.toLocaleString()} 个`}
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

      {loadIssue && <p role="status" className="px-5 pt-2 text-xs text-amber-200">大屏数据未能核验，请同步当前工程。</p>}
      <div className="flex-1 p-4 grid grid-cols-12 gap-4">
        {/* LEFT WING (3 cols) */}
        <div className="col-span-12 lg:col-span-3 flex flex-col gap-4">
          {/* Card 1: Landuse Composition Ring Chart */}
          <div className="rounded-2xl p-3.5 flex flex-col" style={DATAV_GLASS_CARD_STYLE}>
            <div className="flex items-center justify-between mb-2">
              <div className="flex items-center gap-2">
                <Layers className="w-4 h-4 text-sky-400" />
                <h2 className="text-xs font-bold tracking-wide text-white uppercase">
                  用地图斑数量
                </h2>
              </div>
              <span className="text-[11px] text-sky-300 ud-tabular">最多 8 类</span>
            </div>
            <div className="relative w-full h-44">
              {isHydrating && (
                <div className="absolute inset-2 z-10">
                  <div className="ud-shimmer w-full h-full rounded-xl !bg-slate-800/75" />
                </div>
              )}
              <div ref={landuseChartRef} className="w-full h-full" />
              {!isHydrating && !landuseSeriesData.length && (
                <p className="absolute inset-0 grid place-items-center text-xs text-slate-400">暂无用地图斑</p>
              )}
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
              <span className="text-[10px] text-slate-300">{sortedPlots.length ? "点击柱体联动 3D" : "待核验"}</span>
            </div>
            <div className="relative w-full h-52">
              {isHydrating && (
                <div className="absolute inset-2 z-10">
                  <div className="ud-shimmer w-full h-full rounded-xl !bg-slate-800/75" />
                </div>
              )}
              <div ref={mpiBarChartRef} className="w-full h-full" />
              {!isHydrating && !sortedPlots.length && (
                <p className="absolute inset-0 grid place-items-center text-xs text-slate-400">暂无可核验的地块评分</p>
              )}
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
                    地块详情
                  </h2>
                </div>
                <span className="truncate text-[11px] font-medium text-emerald-300" aria-live="polite">
                  当前设计地块：{lockedTargetPlot ? `${lockedTargetPlot.name} #${lockedTargetPlot.plot_id}` : "未指定"}
                </span>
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
                      <div className="text-sm font-bold text-white truncate">正在查看：{activePlot.name}</div>
                      <div className="text-[11px] text-slate-400 truncate">
                        单元编号: {activePlot.plot_id}
                      </div>
                    </div>
                    <div className="text-right shrink-0 ml-2">
                      <div className="text-[10px] text-sky-300">MPI 综合指数</div>
                      <div className="text-lg font-extrabold text-sky-400">
                        {display(activePlot.mpi_score)}
                      </div>
                    </div>
                  </div>

                  <div className="grid grid-cols-3 gap-2 text-center">
                    <div className="p-2 rounded-xl bg-white/[0.04] border border-white/[0.06]">
                      <div className="text-[10px] text-slate-400">用地面积</div>
                      <div className="text-xs font-bold text-white mt-0.5">
                        {display(activePlot.area, 2, " ha")}
                      </div>
                    </div>
                    <div className="p-2 rounded-xl bg-white/[0.04] border border-white/[0.06]">
                      <div className="text-[10px] text-slate-400">现状容积率 FAR</div>
                      <div className="text-xs font-bold text-sky-300 mt-0.5">
                        {display(activePlot.farValue, 2)}
                      </div>
                    </div>
                    <div className="p-2 rounded-xl bg-white/[0.04] border border-white/[0.06]">
                      <div className="text-[10px] text-slate-400">建筑密度 BCR</div>
                      <div className="text-xs font-bold text-amber-300 mt-0.5">
                        {display(activePlot.density, 1, "%")}
                      </div>
                    </div>
                    <div className="p-2 rounded-xl bg-white/[0.04] border border-white/[0.06]">
                      <div className="text-[10px] text-slate-400">街景绿视率 GVI</div>
                      <div className="text-xs font-bold text-emerald-300 mt-0.5">
                        {display(activePlot.gvi, 1, "%")}
                      </div>
                    </div>
                    <div className="p-2 rounded-xl bg-white/[0.04] border border-white/[0.06]">
                      <div className="text-[10px] text-slate-400">天空开阔度 SVF</div>
                      <div className="text-xs font-bold text-sky-300 mt-0.5">
                        {display(activePlot.svf, 1, "%")}
                      </div>
                    </div>
                    <div className="p-2 rounded-xl bg-white/[0.04] border border-white/[0.06]">
                      <div className="text-[10px] text-slate-400">句法整合度</div>
                      <div className="text-xs font-bold text-indigo-300 mt-0.5">
                        {display(activePlot.syntax, 2)}
                      </div>
                    </div>
                  </div>
                </div>
              ) : effectivePlots.length ? (
                <div className="space-y-2 py-5 text-center text-xs text-slate-300">
                  <p>正在查看：未选择</p>
                  <p>点击地图上的地块或评分图表查看详情。</p>
                </div>
              ) : (
                <div className="py-5 text-center space-y-2">
                  <div className="text-xs text-slate-300 font-semibold">
                    {loadIssue ? "地块资料待核验" : "暂无重点地块资料"}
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

            {/* The map owns the only design-target action and the verified next step. */}
          </div>
        </div>

        {/* CENTER STAGE (6 cols): 3D Digital Twin Sandbox + Bottom KPI Ribbon */}
        <div className="col-span-12 lg:col-span-6 flex flex-col gap-4">
          <div className="rounded-2xl bg-[#0b1322] border border-white/[0.1] overflow-hidden shadow-2xl relative flex-1 min-h-[480px]">
            <SpatialMap3D
              height={embedded ? 560 : "calc(100vh - 235px)"}
              compactHud
              selectedPlotId={selectedPlotId}
            />
          </div>

          {/* Bottom 6-KPI High-Contrast Ribbon (Tabular) */}
          <div className="grid grid-cols-2 sm:grid-cols-3 xl:grid-cols-6 gap-2.5 ud-tabular">
            <div className="rounded-2xl p-3" style={DATAV_GLASS_CARD_STYLE}>
              <div className="text-[11px] text-slate-400">片区平均容积率</div>
              <div className="text-lg font-extrabold text-sky-300 mt-0.5">
                {display(kpiSummary.avgFar, 2)}
              </div>
              <div className="text-[10px] text-slate-400">FAR · 空间强度</div>
            </div>

            <div className="rounded-2xl p-3" style={DATAV_GLASS_CARD_STYLE}>
              <div className="text-[11px] text-slate-400">平均建筑密度</div>
              <div className="text-lg font-extrabold text-amber-300 mt-0.5">
                {display(kpiSummary.avgBcr, 1, "%")}
              </div>
              <div className="text-[10px] text-slate-400">BCR · 基底覆盖</div>
            </div>

            <div className="rounded-2xl p-3" style={DATAV_GLASS_CARD_STYLE}>
              <div className="text-[11px] text-slate-400">街景平均绿视率</div>
              <div className="text-lg font-extrabold text-emerald-300 mt-0.5">
                {display(kpiSummary.avgGvi, 1, "%")}
              </div>
              <div className="text-[10px] text-slate-400">GVI · 视觉生态</div>
            </div>

            <div className="rounded-2xl p-3" style={DATAV_GLASS_CARD_STYLE}>
              <div className="text-[11px] text-slate-400">天空平均开阔度</div>
              <div className="text-lg font-extrabold text-sky-300 mt-0.5">
                {display(kpiSummary.avgSvf, 1, "%")}
              </div>
              <div className="text-[10px] text-slate-400">SVF · 微气候通风</div>
            </div>

            <div className="rounded-2xl p-3" style={DATAV_GLASS_CARD_STYLE}>
              <div className="text-[11px] text-slate-400">路网全局整合度</div>
              <div className="text-lg font-extrabold text-indigo-300 mt-0.5">
                {display(kpiSummary.meanIntRn, 3)}
              </div>
              <div className="text-[10px] text-slate-400">Rn · rustworkx</div>
            </div>

            <div className="rounded-2xl p-3" style={DATAV_GLASS_CARD_STYLE}>
              <div className="text-[11px] text-slate-400">地块历史建筑合计</div>
              <div className="text-lg font-extrabold text-rose-300 mt-0.5">
                {display(kpiSummary.histBldgCount, 0, " 处")}
              </div>
              <div className="text-[10px] text-slate-400">按地块统计</div>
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
                {activePlot?.plot_id ?? "未选择"}
              </span>
            </div>
            <div className="relative w-full h-52">
              {isHydrating && (
                <div className="absolute inset-2 z-10">
                  <div className="ud-shimmer w-full h-full rounded-xl !bg-slate-800/75" />
                </div>
              )}
              <div ref={radarChartRef} className="w-full h-full" />
              {!isHydrating && !activePlot?.axes && (
                <p className="absolute inset-0 grid place-items-center text-xs text-slate-400">{activePlot ? "暂无可核验的六维评分" : "请选择地块"}</p>
              )}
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
              <span className="text-[10px] text-emerald-300">{samples.length ? "前 7 个有样本地块" : "暂无"}</span>
            </div>
            <div className="relative w-full h-44">
              {isHydrating && (
                <div className="absolute inset-2 z-10">
                  <div className="ud-shimmer w-full h-full rounded-xl !bg-slate-800/75" />
                </div>
              )}
              <div ref={streetviewChartRef} className="w-full h-full" />
              {!isHydrating && !samples.length && (
                <p className="absolute inset-0 grid place-items-center text-xs text-slate-400">暂无可核验的街景观测</p>
              )}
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
                    工程数据来源
                  </h2>
                </div>
                <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-sky-500/15 text-sky-300 border border-sky-400/20">
                  当前工程
                </span>
              </div>

              <div className="space-y-2 ud-tabular">
                {evidenceChainItems.map((item, idx) => (
                  <div
                    key={idx}
                    className="p-2.5 rounded-xl bg-white/[0.04] border border-white/[0.06] flex items-start justify-between gap-2"
                  >
                    <div className="flex items-start gap-2">
                      <Database className="w-4 h-4 text-slate-400 shrink-0 mt-0.5" />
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
                    <span className="text-[10px] font-bold text-slate-300 shrink-0">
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
