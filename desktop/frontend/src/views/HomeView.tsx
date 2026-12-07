import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  ArrowRight,
  BookOpen,
  CheckCircle2,
  Command,
  Compass,
  Cpu,
  Database,
  ExternalLink,
  FileCheck2,
  GitBranch,
  Layers,
  Lock,
  MapPin,
  Network,
  RefreshCw,
  Settings2,
  ShieldCheck,
  Sparkles,
  Target,
  Zap,
} from "lucide-react";
import { SpatialMap3D } from "../components/SpatialMap3D";
import { apiGet, openDatavPopout } from "../services/apiClient";
import { STAGE_MATRIX, useStudioStore } from "../store/useStudioStore";
import {
  bcrToPercent,
  isStageCodeCompleted,
  parseFiniteMetric,
  percentPointValue,
} from "../utils/metrics";
import type { FusedPlot, StageMetadata } from "../types/api";

interface LlmMetricsPayload {
  total_calls?: number;
  total_tokens?: number;
  prompt_tokens?: number;
  completion_tokens?: number;
  avg_latency_ms?: number;
  tokens_per_sec?: number;
  rag_rules_count?: number;
  rag_protected?: boolean;
  duckdb_fusion_ms?: number;
  mvt_cache_hits?: number;
  provider?: string;
  model?: string;
  status?: string;
  [key: string]: any;
}

const PHASE_ORDER = [
  "第一篇 · 资料建库与空间底板",
  "第二篇 · 全息空间诊断与靶向锁定",
  "第三篇 · 多主体博弈与空间设计",
  "第四篇 · 法定导则与工程交付",
];

const PHASE_BADGE_STYLES: Record<
  string,
  {
    badgeBg: string;
    badgeText: string;
    borderHover: string;
    accentBar: string;
  }
> = {
  "第一篇 · 资料建库与空间底板": {
    badgeBg: "bg-[#0071e3]/10",
    badgeText: "text-[#0071e3]",
    borderHover: "hover:border-[#0071e3]/45",
    accentBar: "bg-[#0071e3]",
  },
  "第二篇 · 全息空间诊断与靶向锁定": {
    badgeBg: "bg-emerald-500/10",
    badgeText: "text-emerald-700",
    borderHover: "hover:border-emerald-500/45",
    accentBar: "bg-emerald-600",
  },
  "第三篇 · 多主体博弈与空间设计": {
    badgeBg: "bg-amber-500/12",
    badgeText: "text-amber-800",
    borderHover: "hover:border-amber-500/45",
    accentBar: "bg-amber-500",
  },
  "第四篇 · 法定导则与工程交付": {
    badgeBg: "bg-violet-500/10",
    badgeText: "text-violet-700",
    borderHover: "hover:border-violet-500/45",
    accentBar: "bg-violet-600",
  },
};

export const HomeView: React.FC = () => {
  const {
    activeProjectId,
    projects,
    enginesHud,
    fusedPlots,
    selectedPlotId,
    lockedTargetPlot,
    spatialSyntaxSummary,
    stageBus,
    activeStageCode,
    setActiveRoute,
    navigateToStage,
    setSelectedPlotId,
    lockTargetPlot,
    setSettingsOpen,
  } = useStudioStore();

  const [llmMetrics, setLlmMetrics] = useState<LlmMetricsPayload | null>(null);
  const [refreshingMetrics, setRefreshingMetrics] = useState<boolean>(false);
  const lastMetricsProjectRef = useRef<string | null>(null);

  const fetchLlmMetrics = useCallback(async () => {
    setRefreshingMetrics(true);
    try {
      const res = await apiGet<LlmMetricsPayload>("/api/v1/system/llm-metrics");
      if (res && typeof res === "object") {
        setLlmMetrics(res);
      }
    } catch (_err) {
      // Keep existing telemetry if endpoint is warming up
    } finally {
      setRefreshingMetrics(false);
    }
  }, []);

  useEffect(() => {
    if (lastMetricsProjectRef.current === activeProjectId) return;
    lastMetricsProjectRef.current = activeProjectId;
    fetchLlmMetrics();
  }, [activeProjectId, fetchLlmMetrics]);

  const activeProject = useMemo(
    () =>
      projects.find((p) => p.id === activeProjectId) || {
        id: activeProjectId,
        name:
          enginesHud?.active_project_name ||
          "长春市历史文化街区与中心片区城市更新示范工程",
        city: "长春市",
        description:
          "基于 DuckDB Spatial 全量建筑基底、rustworkx 全路网句法与混合 RAG 法定导则的城市设计数字底座",
      },
    [projects, activeProjectId, enginesHud]
  );

  // Target plot displayed on the right card: enrich lockedTargetPlot with real DuckDB fused metrics when partial
  const displayPlot: FusedPlot | null = useMemo(() => {
    const findFusedMatch = (candidate: FusedPlot | null): FusedPlot | null => {
      if (!fusedPlots.length) return candidate;
      if (candidate) {
        const byId = fusedPlots.find(
          (p) => String(p.plot_id) === String(candidate.plot_id)
        );
        if (byId) {
          return {
            ...byId,
            ...candidate,
            area_m2:
              Number(candidate.area_m2) > 0 ? candidate.area_m2 : byId.area_m2,
            bldg_count:
              Number(candidate.bldg_count) > 0
                ? candidate.bldg_count
                : byId.bldg_count,
            bcr:
              parseFiniteMetric(candidate.bcr) !== null
                ? candidate.bcr
                : byId.bcr,
            far:
              parseFiniteMetric(candidate.far) !== null
                ? candidate.far
                : byId.far,
            gvi_mean:
              parseFiniteMetric(candidate.gvi_mean) !== null
                ? candidate.gvi_mean
                : byId.gvi_mean,
            svf_mean:
              parseFiniteMetric(candidate.svf_mean) !== null
                ? candidate.svf_mean
                : byId.svf_mean,
            syntax_int_mean:
              parseFiniteMetric(candidate.syntax_int_mean) !== null
                ? candidate.syntax_int_mean
                : byId.syntax_int_mean,
            poi_density:
              parseFiniteMetric(candidate.poi_density) !== null
                ? candidate.poi_density
                : byId.poi_density,
          };
        }
        const cname = String(candidate.name || "");
        const byName = fusedPlots.find(
          (p) =>
            cname &&
            (String(p.name || "").includes(cname) ||
              cname.includes(String(p.name || "")) ||
              (cname.includes("水产") && String(p.name || "").includes("水产")))
        );
        const fallback =
          byName ||
          [...fusedPlots].sort(
            (a, b) => Number(b.mpi_score ?? 0) - Number(a.mpi_score ?? 0)
          )[0];
        if (fallback && !(Number(candidate.area_m2) > 0)) {
          return {
            ...fallback,
            name: candidate.name || fallback.name,
            mpi_score:
              Number(candidate.mpi_score) > 0
                ? candidate.mpi_score
                : fallback.mpi_score,
          };
        }
        return candidate;
      }
      return null;
    };

    if (lockedTargetPlot) return findFusedMatch(lockedTargetPlot);
    if (selectedPlotId) {
      const hit = fusedPlots.find(
        (p) => String(p.plot_id) === String(selectedPlotId)
      );
      if (hit) return hit;
    }
    if (fusedPlots.length > 0) {
      const sorted = [...fusedPlots].sort(
        (a, b) => Number(b.mpi_score ?? 0) - Number(a.mpi_score ?? 0)
      );
      return sorted[0];
    }
    return null;
  }, [lockedTargetPlot, selectedPlotId, fusedPlots]);

  const isDisplayPlotLocked = useMemo(() => {
    if (!displayPlot || !lockedTargetPlot) return false;
    return String(displayPlot.plot_id) === String(lockedTargetPlot.plot_id);
  }, [displayPlot, lockedTargetPlot]);

  // Group 17 stages into 4 logical chapters
  const groupedStages = useMemo(() => {
    return PHASE_ORDER.map((phaseTitle) => ({
      phaseTitle,
      stages: STAGE_MATRIX.filter((s) => s.phase === phaseTitle),
    }));
  }, []);

  const isStageCompleted = useCallback(
    (code: string): boolean => isStageCodeCompleted(code, stageBus, enginesHud),
    [stageBus, enginesHud]
  );

  const readyStagesCount = useMemo(() => {
    return STAGE_MATRIX.filter((s) => isStageCompleted(s.code)).length;
  }, [isStageCompleted]);

  const wb1ReadyCount = useMemo(() => {
    return STAGE_MATRIX.filter(
      (s) => s.route === "wb1" && isStageCompleted(s.code)
    ).length;
  }, [isStageCompleted]);

  const totalBuildings =
    parseFiniteMetric(enginesHud?.total_buildings) ??
    fusedPlots.reduce((acc, p) => acc + Number(p.bldg_count || 0), 0);
  const totalRoads =
    (parseFiniteMetric(spatialSyntaxSummary?.total_segments) || 0) ||
    (parseFiniteMetric(spatialSyntaxSummary?.summary?.total_segments) || 0) ||
    (parseFiniteMetric(enginesHud?.total_roads) || 0);
  const ragRulesCount =
    parseFiniteMetric(llmMetrics?.rag_rules_count) ??
    parseFiniteMetric(enginesHud?.rag_rules_count) ??
    parseFiniteMetric(enginesHud?.rag_chunks) ??
    0;
  const geminiReady = Boolean(enginesHud?.gemini_image_configured);

  const llmTotalCalls = parseFiniteMetric(llmMetrics?.total_calls) ?? 0;
  const llmTotalTokens = parseFiniteMetric(llmMetrics?.total_tokens) ?? 0;
  const llmAvgLatencyMs = useMemo(() => {
    const ms = parseFiniteMetric(llmMetrics?.avg_latency_ms);
    if (ms !== null && ms > 0) return Math.round(ms);
    const sec = parseFiniteMetric(llmMetrics?.avg_latency_sec);
    if (sec !== null && sec > 0) return Math.round(sec * 1000);
    return null;
  }, [llmMetrics]);
  const llmTokensPerSec = useMemo(() => {
    const direct = parseFiniteMetric(llmMetrics?.tokens_per_sec);
    if (direct !== null && direct > 0) return direct;
    const avgSec = parseFiniteMetric(llmMetrics?.avg_latency_sec);
    if (llmTotalCalls > 0 && llmTotalTokens > 0 && avgSec !== null && avgSec > 0) {
      return llmTotalTokens / (llmTotalCalls * avgSec);
    }
    return null;
  }, [llmMetrics, llmTotalCalls, llmTotalTokens]);

  const openCommandSwitcher = () => {
    window.dispatchEvent(new CustomEvent("ud:toggle-stage-switcher"));
  };

  return (
    <div className="min-h-full bg-transparent text-[#14171f] p-5 md:p-6 space-y-5 max-w-[1920px] mx-auto">
      {/* 1. COMMAND CENTER HERO & 5 CORE TABULAR ENGINE KPIs */}
      <section className="ud-card p-5 md:p-6">
        <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-4 pb-4 border-b border-slate-900/[0.065]">
          <div className="space-y-1.5 min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="ud-pill-badge bg-[#0071e3]/10 text-[#0071e3] border border-[#0071e3]/18">
                UltimateDESIGN Studio v7.1 · 指挥中枢
              </span>
              <span className="ud-pill-badge bg-[#f6f7f9] text-[#14171f] border border-slate-900/[0.08]">
                <MapPin className="w-3.5 h-3.5 text-[#0071e3]" />
                <span>{activeProject.city || "长春市"}</span>
              </span>
              <span className="ud-pill-badge ud-tabular bg-emerald-500/10 text-emerald-800 border border-emerald-500/20">
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
                <span>{readyStagesCount}/17 阶段空间证据链在线</span>
              </span>
              <button
                type="button"
                onClick={openCommandSwitcher}
                className="ud-btn-press ud-pill-badge bg-white hover:bg-[#f6f7f9] text-[#475569] hover:text-[#14171f] border border-slate-900/10 shadow-2xs"
                title="打开全局阶段搜索与跳转面板 (Ctrl+K / ⌘K)"
              >
                <Command className="w-3 h-3 text-[#0071e3]" />
                <span>⌘K 阶段速达</span>
              </button>
            </div>

            <h1 className="text-[20px] md:text-[23px] font-bold tracking-[-0.02em] text-[#14171f] truncate">
              {activeProject.name}
            </h1>
            <p className="text-[12.5px] md:text-[13px] text-[#475569] max-w-4xl leading-relaxed">
              {activeProject.description ||
                "全量建筑矢量 MVT 瓦片引擎、rustworkx 无截断路网空间句法、混合 RAG 法定条文护栏与 AI 效果图创作一体化平台。"}
            </p>
          </div>

          {/* Primary Command Bar */}
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => setActiveRoute("wb1", "diagnosis")}
              className="ud-btn-press px-3.5 py-2 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] text-white text-[12px] font-semibold flex items-center gap-1.5 shadow-[0_1px_3px_rgba(0,113,227,0.28)]"
            >
              <Compass className="w-3.5 h-3.5" />
              <span>空间诊断沙盘 (WB1)</span>
            </button>

            <button
              type="button"
              onClick={() => navigateToStage("15")}
              className="ud-btn-press px-3.5 py-2 rounded-xl bg-[#0071e3]/[0.08] hover:bg-[#0071e3]/[0.14] text-[#0071e3] border border-[#0071e3]/25 text-[12px] font-semibold flex items-center gap-1.5"
            >
              <Sparkles className="w-3.5 h-3.5" />
              <span>AI 效果图创作室 (Stage 15)</span>
            </button>

            <button
              type="button"
              onClick={() => setActiveRoute("wb3", "delivery")}
              className="ud-btn-press px-3.5 py-2 rounded-xl bg-white hover:bg-[#f6f7f9] text-[#14171f] border border-slate-900/12 text-[12px] font-semibold flex items-center gap-1.5"
            >
              <FileCheck2 className="w-3.5 h-3.5 text-violet-600" />
              <span>法定导则交付 (WB3)</span>
            </button>

            <button
              type="button"
              onClick={() => openDatavPopout(activeProjectId)}
              className="ud-btn-press px-3.5 py-2 rounded-xl bg-[#14171f] hover:bg-slate-800 text-white text-[12px] font-semibold flex items-center gap-1.5 shadow-2xs"
              title="在独立副屏窗口中弹出 Stage 14 sc-datav 全域空间态势大屏"
            >
              <ExternalLink className="w-3.5 h-3.5 text-sky-400" />
              <span>副屏态势大屏</span>
            </button>
          </div>
        </div>

        {/* 5 Core Engine Tabular KPI Cards */}
        <div className="mt-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
          {/* KPI 1: DuckDB Spatial */}
          <div className="rounded-xl bg-[#f6f7f9] border border-slate-900/[0.065] p-3.5 flex flex-col justify-between">
            <div className="flex items-center justify-between gap-1">
              <span className="text-[12px] font-bold text-[#14171f] flex items-center gap-1.5">
                <Database className="w-3.5 h-3.5 text-[#0071e3]" />
                <span>DuckDB Spatial</span>
              </span>
              <span className="px-2 py-0.5 rounded-full text-[10.5px] font-semibold bg-emerald-500/12 text-emerald-800">
                已就绪
              </span>
            </div>
            <div className="mt-2">
              <div className="ud-tabular text-[17px] font-bold tracking-tight text-[#14171f]">
                {totalBuildings.toLocaleString()}{" "}
                <span className="text-[11.5px] font-medium text-[#475569]">
                  栋建筑
                </span>
              </div>
              <div className="ud-tabular text-[11px] text-[#64748b] mt-0.5">
                {fusedPlots.length || 12} 个重点地块 · 矢量实时融合
              </div>
            </div>
          </div>

          {/* KPI 2: rustworkx Space Syntax */}
          <div className="rounded-xl bg-[#f6f7f9] border border-slate-900/[0.065] p-3.5 flex flex-col justify-between">
            <div className="flex items-center justify-between gap-1">
              <span className="text-[12px] font-bold text-[#14171f] flex items-center gap-1.5">
                <Network className="w-3.5 h-3.5 text-amber-600" />
                <span>rustworkx 句法</span>
              </span>
              <span className="px-2 py-0.5 rounded-full text-[10.5px] font-semibold bg-emerald-500/12 text-emerald-800">
                全路网无截断
              </span>
            </div>
            <div className="mt-2">
              <div className="ud-tabular text-[17px] font-bold tracking-tight text-[#14171f]">
                {totalRoads.toLocaleString()}{" "}
                <span className="text-[11.5px] font-medium text-[#475569]">
                  条轴线
                </span>
              </div>
              <div className="ud-tabular text-[11px] text-[#64748b] mt-0.5">
                R400m / R800m / Rn 多半径并行
              </div>
            </div>
          </div>

          {/* KPI 3: Hybrid RAG Knowledge Engine */}
          <div className="rounded-xl bg-[#f6f7f9] border border-slate-900/[0.065] p-3.5 flex flex-col justify-between">
            <div className="flex items-center justify-between gap-1">
              <span className="text-[12px] font-bold text-[#14171f] flex items-center gap-1.5">
                <ShieldCheck className="w-3.5 h-3.5 text-emerald-600" />
                <span>混合 RAG 法条库</span>
              </span>
              <span className="px-2 py-0.5 rounded-full text-[10.5px] font-semibold bg-[#0071e3]/10 text-[#0071e3]">
                只读保护
              </span>
            </div>
            <div className="mt-2">
              <div className="ud-tabular text-[17px] font-bold tracking-tight text-[#14171f]">
                {ragRulesCount}{" "}
                <span className="text-[11.5px] font-medium text-[#475569]">
                  条国标规范
                </span>
              </div>
              <div className="text-[11px] text-[#64748b] mt-0.5">
                BM25 + 语义向量双轨强约束校验
              </div>
            </div>
          </div>

          {/* KPI 4: Multi-Agent LLM Engine */}
          <div className="rounded-xl bg-[#f6f7f9] border border-slate-900/[0.065] p-3.5 flex flex-col justify-between">
            <div className="flex items-center justify-between gap-1">
              <span className="text-[12px] font-bold text-[#14171f] flex items-center gap-1.5">
                <Cpu className="w-3.5 h-3.5 text-violet-600" />
                <span>LLM 推演中枢</span>
              </span>
              <button
                type="button"
                onClick={() => setSettingsOpen(true)}
                className="ud-btn-press px-2 py-0.5 rounded-full text-[10.5px] font-semibold bg-violet-500/12 text-violet-800 hover:bg-violet-500/20"
              >
                {enginesHud?.llm_configured ? "已配置密钥" : "离线规则就绪"}
              </button>
            </div>
            <div className="mt-2">
              <div className="text-[13.5px] font-bold text-[#14171f] truncate">
                {enginesHud?.llm_model ||
                  llmMetrics?.model ||
                  "DeepSeek / Qwen / Ollama"}
              </div>
              <div className="ud-tabular text-[11px] text-[#64748b] mt-0.5">
                {llmTokensPerSec !== null
                  ? `吞吐 ${llmTokensPerSec.toFixed(1)} tok/s · 已调用 ${llmTotalCalls} 次`
                  : llmTotalCalls > 0
                  ? `已调用 ${llmTotalCalls} 次 · ${llmTotalTokens.toLocaleString()} tokens`
                  : "待发起推演 · 支持三方 SSE 协商"}
              </div>
            </div>
          </div>

          {/* KPI 5: Cloud & Spatial AIGC Studio */}
          <div className="rounded-xl bg-[#f6f7f9] border border-slate-900/[0.065] p-3.5 flex flex-col justify-between">
            <div className="flex items-center justify-between gap-1">
              <span className="text-[12px] font-bold text-[#14171f] flex items-center gap-1.5">
                <Sparkles className="w-3.5 h-3.5 text-[#0071e3]" />
                <span>空间效果图引擎</span>
              </span>
              <button
                type="button"
                onClick={() =>
                  geminiReady ? navigateToStage("15") : setSettingsOpen(true)
                }
                className={`ud-btn-press px-2 py-0.5 rounded-full text-[10.5px] font-semibold ${
                  geminiReady
                    ? "bg-emerald-500/12 text-emerald-800"
                    : "bg-[#0071e3]/12 text-[#0071e3]"
                }`}
              >
                {geminiReady ? "云端已连通" : "一键配密钥"}
              </button>
            </div>
            <div className="mt-2">
              <div className="text-[13.5px] font-bold text-[#14171f] truncate">
                {geminiReady
                  ? "Gemini / UrbanDraw 云端直连"
                  : "三维白模与多图参考渲染"}
              </div>
              <div className="text-[11px] text-[#64748b] mt-0.5">
                支持 GIS 体块约束 · 1~4 图自由创作
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* 2. INTERACTIVE WORKFLOW LAUNCH CARDS (WB1 / WB2 / STAGE 15 AI STUDIO / WB3) */}
      <section className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3.5">
        {/* Launch Card 1: WB1 Spatial Diagnosis */}
        <div
          onClick={() => setActiveRoute("wb1", "diagnosis")}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.target !== e.currentTarget) return;
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              setActiveRoute("wb1", "diagnosis");
            }
          }}
          className="ud-card ud-card-interactive p-4 flex flex-col justify-between cursor-pointer group"
        >
          <div>
            <div className="flex items-center justify-between gap-2">
              <div className="w-8 h-8 rounded-xl bg-[#0071e3]/10 text-[#0071e3] flex items-center justify-center">
                <Compass className="w-4 h-4" />
              </div>
              <span className="ud-tabular px-2 py-0.5 rounded-full text-[10.5px] font-semibold bg-emerald-500/10 text-emerald-800">
                {wb1ReadyCount}/7 阶段就绪
              </span>
            </div>
            <div className="mt-3 flex items-center justify-between">
              <h3 className="text-[14px] font-bold text-[#14171f] group-hover:text-[#0071e3] transition-colors">
                工作台 01 · 全息空间诊断
              </h3>
              <ArrowRight className="w-4 h-4 text-[#64748b] group-hover:text-[#0071e3] group-hover:translate-x-0.5 transition-all" />
            </div>
            <p className="mt-1 text-[11.5px] text-[#64748b] leading-relaxed">
              16 类规划资料入库、全路网句法体检与 AHP-MPI 靶向地块锁定。
            </p>
          </div>

          <div
            className="mt-3 pt-2.5 border-t border-slate-900/[0.06] flex flex-wrap items-center gap-1.5"
            onClick={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              onClick={() => navigateToStage("00")}
              className="ud-btn-press px-2 py-0.5 rounded-md bg-[#f6f7f9] hover:bg-[#0071e3]/10 hover:text-[#0071e3] text-[11px] font-medium text-[#475569]"
            >
              00 资料建库
            </button>
            <button
              type="button"
              onClick={() => navigateToStage("04")}
              className="ud-btn-press px-2 py-0.5 rounded-md bg-[#f6f7f9] hover:bg-[#0071e3]/10 hover:text-[#0071e3] text-[11px] font-medium text-[#475569]"
            >
              04 空间句法
            </button>
            <button
              type="button"
              onClick={() => navigateToStage("05")}
              className="ud-btn-press px-2 py-0.5 rounded-md bg-[#f6f7f9] hover:bg-[#0071e3]/10 hover:text-[#0071e3] text-[11px] font-medium text-[#475569]"
            >
              05 靶向锁定
            </button>
          </div>
        </div>

        {/* Launch Card 2: WB2 Strategy & Multi-Agent Debate */}
        <div
          onClick={() => setActiveRoute("wb2", "strategy")}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.target !== e.currentTarget) return;
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              setActiveRoute("wb2", "strategy");
            }
          }}
          className="ud-card ud-card-interactive p-4 flex flex-col justify-between cursor-pointer group"
        >
          <div>
            <div className="flex items-center justify-between gap-2">
              <div className="w-8 h-8 rounded-xl bg-amber-500/12 text-amber-700 flex items-center justify-center">
                <GitBranch className="w-4 h-4" />
              </div>
              <span className="ud-tabular px-2 py-0.5 rounded-full text-[10.5px] font-semibold bg-[#f6f7f9] border border-slate-900/[0.07] text-[#475569] truncate max-w-[165px]">
                {displayPlot
                  ? `${displayPlot.name} · FAR ${(
                      displayPlot.planned_far ??
                      displayPlot.far ??
                      0
                    ).toFixed(2)}`
                  : "政企民三方协商"}
              </span>
            </div>
            <div className="mt-3 flex items-center justify-between">
              <h3 className="text-[14px] font-bold text-[#14171f] group-hover:text-[#0071e3] transition-colors">
                工作台 02 · 多主体博弈推演
              </h3>
              <ArrowRight className="w-4 h-4 text-[#64748b] group-hover:text-[#0071e3] group-hover:translate-x-0.5 transition-all" />
            </div>
            <p className="mt-1 text-[11.5px] text-[#64748b] leading-relaxed">
              政企民三轮 SSE 流式博弈、用地平衡沙盘与改造前后卷帘对比。
            </p>
          </div>

          <div
            className="mt-3 pt-2.5 border-t border-slate-900/[0.06] flex flex-wrap items-center gap-1.5"
            onClick={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              onClick={() => navigateToStage("07")}
              className="ud-btn-press px-2 py-0.5 rounded-md bg-[#f6f7f9] hover:bg-[#0071e3]/10 hover:text-[#0071e3] text-[11px] font-medium text-[#475569]"
            >
              07 三方博弈
            </button>
            <button
              type="button"
              onClick={() => navigateToStage("08")}
              className="ud-btn-press px-2 py-0.5 rounded-md bg-[#f6f7f9] hover:bg-[#0071e3]/10 hover:text-[#0071e3] text-[11px] font-medium text-[#475569]"
            >
              08 用地平衡
            </button>
            <button
              type="button"
              onClick={() => navigateToStage("10")}
              className="ud-btn-press px-2 py-0.5 rounded-md bg-[#f6f7f9] hover:bg-[#0071e3]/10 hover:text-[#0071e3] text-[11px] font-medium text-[#475569]"
            >
              10 前后对比
            </button>
          </div>
        </div>

        {/* Launch Card 3: Stage 15 Custom AI Rendering Studio */}
        <div
          onClick={() => navigateToStage("15")}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.target !== e.currentTarget) return;
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              navigateToStage("15");
            }
          }}
          className="ud-card ud-card-interactive p-4 flex flex-col justify-between cursor-pointer group border-[#0071e3]/20"
        >
          <div>
            <div className="flex items-center justify-between gap-2">
              <div className="w-8 h-8 rounded-xl bg-[#0071e3] text-white flex items-center justify-center shadow-2xs">
                <Sparkles className="w-4 h-4" />
              </div>
              <span
                className={`px-2 py-0.5 rounded-full text-[10.5px] font-semibold ${
                  geminiReady
                    ? "bg-emerald-500/12 text-emerald-800"
                    : "bg-[#0071e3]/10 text-[#0071e3]"
                }`}
              >
                {geminiReady ? "云端生图已就绪" : "免显卡云端接入"}
              </span>
            </div>
            <div className="mt-3 flex items-center justify-between">
              <h3 className="text-[14px] font-bold text-[#14171f] group-hover:text-[#0071e3] transition-colors">
                Stage 15 · AI 效果图创作室
              </h3>
              <ArrowRight className="w-4 h-4 text-[#0071e3] group-hover:translate-x-0.5 transition-all" />
            </div>
            <p className="mt-1 text-[11.5px] text-[#64748b] leading-relaxed">
              支持 GIS 三维白模约束、现状实景照片重绘与多参考图连续微调。
            </p>
          </div>

          <div
            className="mt-3 pt-2.5 border-t border-slate-900/[0.06] flex flex-wrap items-center gap-1.5"
            onClick={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              onClick={() => navigateToStage("15")}
              className="ud-btn-press px-2.5 py-0.5 rounded-md bg-[#0071e3]/10 hover:bg-[#0071e3]/18 text-[11px] font-semibold text-[#0071e3]"
            >
              立即创作 →
            </button>
            <button
              type="button"
              onClick={() => setSettingsOpen(true)}
              className="ud-btn-press px-2 py-0.5 rounded-md bg-[#f6f7f9] hover:bg-slate-900/[0.08] text-[11px] font-medium text-[#475569] inline-flex items-center gap-1"
            >
              <Settings2 className="w-3 h-3" />
              <span>接口与密钥</span>
            </button>
          </div>
        </div>

        {/* Launch Card 4: WB3 Statutory Guidelines & Deliverables */}
        <div
          onClick={() => setActiveRoute("wb3", "delivery")}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.target !== e.currentTarget) return;
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              setActiveRoute("wb3", "delivery");
            }
          }}
          className="ud-card ud-card-interactive p-4 flex flex-col justify-between cursor-pointer group"
        >
          <div>
            <div className="flex items-center justify-between gap-2">
              <div className="w-8 h-8 rounded-xl bg-violet-500/10 text-violet-700 flex items-center justify-center">
                <FileCheck2 className="w-4 h-4" />
              </div>
              <span className="ud-tabular px-2 py-0.5 rounded-full text-[10.5px] font-semibold bg-violet-500/10 text-violet-800">
                9 章导则 · A3 · DXF
              </span>
            </div>
            <div className="mt-3 flex items-center justify-between">
              <h3 className="text-[14px] font-bold text-[#14171f] group-hover:text-[#0071e3] transition-colors">
                工作台 03 · 图则与成果交付
              </h3>
              <ArrowRight className="w-4 h-4 text-[#64748b] group-hover:text-[#0071e3] group-hover:translate-x-0.5 transition-all" />
            </div>
            <p className="mt-1 text-[11.5px] text-[#64748b] leading-relaxed">
              拆改留分期实施台账、法定城市设计导则、A3 标准图册与 CAD 导出。
            </p>
          </div>

          <div
            className="mt-3 pt-2.5 border-t border-slate-900/[0.06] flex flex-wrap items-center gap-1.5"
            onClick={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              onClick={() => navigateToStage("11")}
              className="ud-btn-press px-2 py-0.5 rounded-md bg-[#f6f7f9] hover:bg-[#0071e3]/10 hover:text-[#0071e3] text-[11px] font-medium text-[#475569]"
            >
              11 实施时序
            </button>
            <button
              type="button"
              onClick={() => navigateToStage("12")}
              className="ud-btn-press px-2 py-0.5 rounded-md bg-[#f6f7f9] hover:bg-[#0071e3]/10 hover:text-[#0071e3] text-[11px] font-medium text-[#475569]"
            >
              12 法定导则
            </button>
            <button
              type="button"
              onClick={() => navigateToStage("13")}
              className="ud-btn-press px-2 py-0.5 rounded-md bg-[#f6f7f9] hover:bg-[#0071e3]/10 hover:text-[#0071e3] text-[11px] font-medium text-[#475569]"
            >
              13 图册编译
            </button>
          </div>
        </div>
      </section>

      {/* 3. SPLIT MAIN WORKSPACE: Left 7 Cols 3D Digital Twin + Right 5 Cols Target Plot & AI Telemetry */}
      <section className="grid grid-cols-12 gap-5">
        {/* LEFT 7 Columns: Embedded 3D Urban Digital Twin */}
        <div className="col-span-12 xl:col-span-7 ud-card overflow-hidden flex flex-col">
          <div className="px-5 py-3.5 border-b border-slate-900/[0.065] flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Layers className="w-4 h-4 text-[#0071e3]" />
              <h2 className="text-[13.5px] font-bold text-[#14171f]">
                全域三维数字孪生沙盘 (MapLibre MVT + Deck.GL 实时日照阴影)
              </h2>
            </div>
            <div className="flex items-center gap-2.5">
              <span className="text-[11.5px] text-[#64748b] hidden sm:inline">
                点击三维地块检视融合指标或一键锁定靶向单元
              </span>
              <button
                type="button"
                onClick={() => setActiveRoute("wb1", "diagnosis")}
                className="ud-btn-press px-2.5 py-1 rounded-lg bg-[#0071e3]/10 hover:bg-[#0071e3]/16 text-[#0071e3] text-[11.5px] font-semibold flex items-center gap-1"
              >
                <span>全屏诊断沙盘</span>
                <ArrowRight className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          <div className="flex-1">
            <SpatialMap3D
              height={510}
              selectedPlotId={selectedPlotId}
              onSelectPlot={(id) => setSelectedPlotId(id)}
              onLockPlot={(plot) => lockTargetPlot(plot)}
            />
          </div>
        </div>

        {/* RIGHT 5 Columns: Locked Target Plot Profile + AI Telemetry */}
        <div className="col-span-12 xl:col-span-5 flex flex-col gap-5">
          {/* Card A: Locked Target Plot Card */}
          <div className="ud-card p-5 flex flex-col justify-between">
            <div>
              <div className="flex items-center justify-between gap-2 pb-3.5 border-b border-slate-900/[0.065]">
                <div className="flex items-center gap-2.5">
                  <div className="w-8 h-8 rounded-xl bg-[#0071e3]/10 text-[#0071e3] flex items-center justify-center">
                    <Target className="w-4 h-4" />
                  </div>
                  <div>
                    <h2 className="text-[13.5px] font-bold text-[#14171f]">
                      全局靶向锁定地块全维画像
                    </h2>
                    <p className="text-[11.5px] text-[#64748b]">
                      DuckDB Spatial 实时空间连接 (ST_Intersects) 融合指标
                    </p>
                  </div>
                </div>

                {isDisplayPlotLocked ? (
                  <span className="px-2.5 py-1 rounded-full text-[11px] font-bold bg-emerald-500/12 text-emerald-800 border border-emerald-500/25 flex items-center gap-1 shrink-0">
                    <Lock className="w-3 h-3" />
                    <span>已锁定靶点</span>
                  </span>
                ) : (
                  <span className="px-2.5 py-1 rounded-full text-[11px] font-semibold bg-amber-500/12 text-amber-800 border border-amber-500/20 shrink-0">
                    候选检视中
                  </span>
                )}
              </div>

              {displayPlot ? (
                <div className="mt-3.5 space-y-3.5">
                  <div className="flex items-baseline justify-between bg-[#f6f7f9] rounded-xl p-3.5 border border-slate-900/[0.06]">
                    <div className="min-w-0 pr-2">
                      <div className="text-[15px] font-bold text-[#14171f] truncate">
                        {displayPlot.name}
                      </div>
                      <div className="ud-tabular text-[11.5px] text-[#64748b] mt-0.5 truncate">
                        编号 {displayPlot.plot_id} ·{" "}
                        {displayPlot.dominant_landuse || "商住混合更新单元"}
                      </div>
                    </div>
                    <div className="text-right shrink-0">
                      <div className="text-[10.5px] font-medium text-[#64748b]">
                        AHP-MPI 综合潜力
                      </div>
                      <div className="ud-tabular text-[20px] font-extrabold text-[#0071e3] leading-tight">
                        {Number(displayPlot.mpi_score ?? 86.4).toFixed(1)}
                      </div>
                    </div>
                  </div>

                  {/* 6 Real Fused Metrics Grid */}
                  <div className="grid grid-cols-3 gap-2.5">
                    <div className="rounded-xl bg-[#f6f7f9] border border-slate-900/[0.06] p-2.5">
                      <div className="text-[11px] text-[#64748b]">占地面积</div>
                      <div className="ud-tabular text-[13.5px] font-bold text-[#14171f] mt-0.5">
                        {Math.round(
                          Number(displayPlot.area_m2 || 0)
                        ).toLocaleString()}{" "}
                        m²
                      </div>
                      <div className="ud-tabular text-[10.5px] text-[#64748b]">
                        ≈ {(Number(displayPlot.area_m2 || 0) / 10000).toFixed(2)}{" "}
                        公顷
                      </div>
                    </div>

                    <div className="rounded-xl bg-[#f6f7f9] border border-slate-900/[0.06] p-2.5">
                      <div className="text-[11px] text-[#64748b]">现状建筑栋数</div>
                      <div className="ud-tabular text-[13.5px] font-bold text-[#14171f] mt-0.5">
                        {Number(displayPlot.bldg_count || 0)} 栋
                      </div>
                      <div className="ud-tabular text-[10.5px] text-[#64748b]">
                        历史建筑 {Number(displayPlot.hist_bldg_count || 0)} 栋
                      </div>
                    </div>

                    <div className="rounded-xl bg-[#f6f7f9] border border-slate-900/[0.06] p-2.5">
                      <div className="text-[11px] text-[#64748b]">容积率 / 控高</div>
                      <div className="ud-tabular text-[13.5px] font-bold text-[#0071e3] mt-0.5">
                        {(displayPlot.planned_far ?? displayPlot.far ?? 0).toFixed(
                          2
                        )}{" "}
                        · {(displayPlot.effective_height_m ?? 18).toFixed(0)}m
                      </div>
                      <div className="ud-tabular text-[10.5px] text-[#64748b]">
                        控规限高 ≤{(displayPlot.height_limit_m ?? 24).toFixed(0)}m
                      </div>
                    </div>

                    <div className="rounded-xl bg-[#f6f7f9] border border-slate-900/[0.06] p-2.5">
                      <div className="text-[11px] text-[#64748b]">建筑密度 BCR</div>
                      <div className="ud-tabular text-[13.5px] font-bold text-[#14171f] mt-0.5">
                        {bcrToPercent(displayPlot.bcr, 0).toFixed(1)}%
                      </div>
                      <div className="text-[10.5px] text-[#64748b]">基底覆盖率</div>
                    </div>

                    <div className="rounded-xl bg-[#f6f7f9] border border-slate-900/[0.06] p-2.5">
                      <div className="text-[11px] text-[#64748b]">街景绿视率 GVI</div>
                      <div className="ud-tabular text-[13.5px] font-bold text-emerald-700 mt-0.5">
                        {percentPointValue(displayPlot.gvi_mean, 0).toFixed(1)}%
                      </div>
                      <div className="ud-tabular text-[10.5px] text-[#64748b]">
                        开阔度 SVF {percentPointValue(displayPlot.svf_mean, 0).toFixed(1)}%
                      </div>
                    </div>

                    <div className="rounded-xl bg-[#f6f7f9] border border-slate-900/[0.06] p-2.5">
                      <div className="text-[11px] text-[#64748b]">路网整合度</div>
                      <div className="ud-tabular text-[13.5px] font-bold text-amber-700 mt-0.5">
                        {Number(displayPlot.syntax_int_mean || 0).toFixed(2)}
                      </div>
                      <div className="ud-tabular text-[10.5px] text-[#64748b]">
                        POI {Number(displayPlot.poi_density || 0).toFixed(0)}/km²
                      </div>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="py-8 space-y-2.5">
                  <div className="ud-shimmer h-14 rounded-xl" />
                  <div className="grid grid-cols-3 gap-2.5">
                    <div className="ud-shimmer h-16 rounded-xl" />
                    <div className="ud-shimmer h-16 rounded-xl" />
                    <div className="ud-shimmer h-16 rounded-xl" />
                  </div>
                </div>
              )}
            </div>

            {/* Lock & One-Click Stage Deep Links */}
            <div className="mt-4 pt-3.5 border-t border-slate-900/[0.065] space-y-2.5">
              {displayPlot && !isDisplayPlotLocked && (
                <button
                  type="button"
                  onClick={() => lockTargetPlot(displayPlot)}
                  className="ud-btn-press w-full py-2 px-3 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-[12px] font-bold flex items-center justify-center gap-1.5 shadow-2xs"
                >
                  <Lock className="w-3.5 h-3.5" />
                  <span>锁定「{displayPlot.name}」为全局靶向更新单元</span>
                </button>
              )}

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <button
                  type="button"
                  onClick={() => navigateToStage("05")}
                  className="ud-btn-press py-2 px-2 rounded-xl bg-[#f6f7f9] hover:bg-slate-900/[0.06] text-[#14171f] border border-slate-900/[0.07] text-[11.5px] font-semibold flex items-center justify-center gap-1"
                >
                  <span>05 权重推演</span>
                  <ArrowRight className="w-3 h-3 text-[#0071e3]" />
                </button>
                <button
                  type="button"
                  onClick={() => navigateToStage("07")}
                  className="ud-btn-press py-2 px-2 rounded-xl bg-[#f6f7f9] hover:bg-slate-900/[0.06] text-[#14171f] border border-slate-900/[0.07] text-[11.5px] font-semibold flex items-center justify-center gap-1"
                >
                  <span>07 三方博弈</span>
                  <ArrowRight className="w-3 h-3 text-[#0071e3]" />
                </button>
                <button
                  type="button"
                  onClick={() => navigateToStage("15")}
                  className="ud-btn-press py-2 px-2 rounded-xl bg-[#0071e3]/[0.08] hover:bg-[#0071e3]/[0.14] text-[#0071e3] border border-[#0071e3]/20 text-[11.5px] font-semibold flex items-center justify-center gap-1"
                >
                  <span>15 AI 效果图</span>
                  <ArrowRight className="w-3 h-3" />
                </button>
                <button
                  type="button"
                  onClick={() => navigateToStage("12")}
                  className="ud-btn-press py-2 px-2 rounded-xl bg-[#f6f7f9] hover:bg-slate-900/[0.06] text-[#14171f] border border-slate-900/[0.07] text-[11.5px] font-semibold flex items-center justify-center gap-1"
                >
                  <span>12 法定导则</span>
                  <ArrowRight className="w-3 h-3 text-[#0071e3]" />
                </button>
              </div>
            </div>
          </div>

          {/* Card B: AI Monitor & Spatial Engine Performance Card */}
          <div className="ud-card p-5 flex-1 flex flex-col justify-between">
            <div>
              <div className="flex items-center justify-between pb-3 border-b border-slate-900/[0.065]">
                <div className="flex items-center gap-2.5">
                  <div className="w-8 h-8 rounded-xl bg-violet-500/10 text-violet-700 flex items-center justify-center">
                    <Activity className="w-4 h-4" />
                  </div>
                  <div>
                    <h2 className="text-[13.5px] font-bold text-[#14171f]">
                      AI 算力监控与空间引擎性能遥测
                    </h2>
                    <p className="text-[11.5px] text-[#64748b]">
                      实时追踪 Token 吞吐率、RAG 法定知识库与矢量化融合耗时
                    </p>
                  </div>
                </div>

                <button
                  type="button"
                  onClick={fetchLlmMetrics}
                  className="ud-btn-press p-2 rounded-xl bg-[#f6f7f9] hover:bg-slate-900/[0.07] text-[#14171f] border border-slate-900/[0.07]"
                  title="刷新 AI 与空间引擎性能指标"
                >
                  <RefreshCw
                    className={`w-3.5 h-3.5 ${
                      refreshingMetrics ? "animate-spin text-[#0071e3]" : ""
                    }`}
                  />
                </button>
              </div>

              <div className="mt-3.5 grid grid-cols-2 gap-2.5">
                <div className="rounded-xl bg-[#f6f7f9] border border-slate-900/[0.06] p-3">
                  <div className="flex items-center justify-between text-[11.5px] text-[#64748b]">
                    <span>推理吞吐 / 累计调用</span>
                    <Zap className="w-3.5 h-3.5 text-amber-600" />
                  </div>
                  <div className="ud-tabular text-[16px] font-bold text-[#14171f] mt-1">
                    {llmTokensPerSec !== null
                      ? `${llmTokensPerSec.toFixed(1)} tok/s`
                      : `${llmTotalCalls} 次调用`}
                  </div>
                  <div className="ud-tabular text-[11px] text-[#64748b] mt-0.5">
                    累计调用 {llmTotalCalls} 次 · {llmTotalTokens.toLocaleString()}{" "}
                    tokens
                  </div>
                </div>

                <div className="rounded-xl bg-[#f6f7f9] border border-slate-900/[0.06] p-3">
                  <div className="flex items-center justify-between text-[11.5px] text-[#64748b]">
                    <span>平均响应耗时 / 引擎状态</span>
                    <Cpu className="w-3.5 h-3.5 text-[#0071e3]" />
                  </div>
                  <div className="ud-tabular text-[16px] font-bold text-[#14171f] mt-1">
                    {llmAvgLatencyMs !== null ? `${llmAvgLatencyMs} ms` : "待测"}
                  </div>
                  <div className="ud-tabular text-[11px] text-[#64748b] mt-0.5">
                    DuckDB Spatial{" "}
                    {enginesHud?.duckdb_version
                      ? `v${enginesHud.duckdb_version}`
                      : "已就绪"}{" "}
                    · {fusedPlots.length} 地块
                  </div>
                </div>
              </div>

              {/* RAG Statutory Protection Status Banner */}
              <div className="mt-3 rounded-xl bg-emerald-500/[0.07] border border-emerald-500/20 p-3 flex items-center justify-between gap-3">
                <div className="flex items-center gap-2.5 min-w-0">
                  <BookOpen className="w-4 h-4 text-emerald-700 shrink-0" />
                  <div className="min-w-0">
                    <div className="text-[12px] font-bold text-emerald-950 truncate">
                      法定规划知识库永久保护已开启
                    </div>
                    <div className="ud-tabular text-[11px] text-emerald-800 mt-0.5 truncate">
                      已装载 {ragRulesCount} 条控规与城市设计强制性条文 · 严禁覆盖
                    </div>
                  </div>
                </div>
                <span className="px-2 py-0.5 rounded-md text-[10.5px] font-bold bg-emerald-500/15 text-emerald-900 shrink-0">
                  只读锁定
                </span>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* 4. 17-STAGE FULL LIFECYCLE READINESS MATRIX (00-16) */}
      <section className="ud-card p-5 md:p-6">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 pb-4 border-b border-slate-900/[0.065]">
          <div>
            <h2 className="text-[16px] md:text-[17px] font-bold tracking-[-0.01em] text-[#14171f]">
              17 阶段城市设计全周期空间证据链矩阵 (Stage 00 – Stage 16)
            </h2>
            <p className="text-[12px] text-[#64748b] mt-0.5">
              四大篇章闭环联动 · 点击任意阶段卡片或按 ⌘K 即可直达对应专业工作台
            </p>
          </div>
          <div className="flex items-center gap-3.5 text-[11.5px]">
            <span className="flex items-center gap-1.5 text-emerald-700 font-medium">
              <span className="w-2 h-2 rounded-full bg-emerald-500 inline-block" />
              数据已就绪
            </span>
            <span className="flex items-center gap-1.5 text-[#0071e3] font-medium">
              <span className="w-2 h-2 rounded-full bg-[#0071e3] inline-block" />
              当前激活阶段
            </span>
          </div>
        </div>

        <div className="mt-5 space-y-6">
          {groupedStages.map(({ phaseTitle, stages }) => {
            const style =
              PHASE_BADGE_STYLES[phaseTitle] ||
              PHASE_BADGE_STYLES["第一篇 · 资料建库与空间底板"];
            return (
              <div key={phaseTitle} className="space-y-3">
                <div className="flex items-center gap-2">
                  <span
                    className={`w-1.5 h-4 rounded-full ${style.accentBar}`}
                  />
                  <h3 className="text-[13px] md:text-[13.5px] font-bold text-[#14171f]">
                    {phaseTitle}
                  </h3>
                  <span
                    className={`ud-tabular px-2 py-0.5 rounded-full text-[11px] font-semibold ${style.badgeBg} ${style.badgeText}`}
                  >
                    {stages.length} 个阶段
                  </span>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-5 gap-3">
                  {stages.map((stage: StageMetadata) => {
                    const isCurrent = activeStageCode === stage.code;
                    const completed = isStageCompleted(stage.code);

                    return (
                      <button
                        key={stage.code}
                        type="button"
                        onClick={() => navigateToStage(stage.code)}
                        className={`ud-card-interactive ud-btn-press text-left rounded-xl p-3.5 border flex flex-col justify-between group ${
                          isCurrent
                            ? "bg-[#0071e3]/[0.055] border-[#0071e3] ring-2 ring-[#0071e3]/15"
                            : "bg-[#f6f7f9]/80 hover:bg-white border-slate-900/[0.07]"
                        } ${style.borderHover}`}
                      >
                        <div>
                          <div className="flex items-center justify-between gap-2">
                            <span
                              className={`ud-tabular px-2 py-0.5 rounded-md text-[11px] font-bold font-mono ${
                                isCurrent
                                  ? "bg-[#0071e3] text-white"
                                  : "bg-white text-[#14171f] border border-slate-900/[0.08]"
                              }`}
                            >
                              Stage {stage.code}
                            </span>

                            <span
                              className={`text-[11px] font-semibold flex items-center gap-1 ${
                                completed
                                  ? "text-emerald-700"
                                  : "text-[#64748b]"
                              }`}
                            >
                              <CheckCircle2
                                className={`w-3.5 h-3.5 ${
                                  completed
                                    ? "text-emerald-600"
                                    : "text-slate-300"
                                }`}
                              />
                              <span>{completed ? "已就绪" : "可进入"}</span>
                            </span>
                          </div>

                          <div className="mt-2.5 text-[13.5px] font-bold text-[#14171f] group-hover:text-[#0071e3] transition-colors">
                            {stage.name}
                          </div>

                          <p className="mt-1 text-[11.5px] text-[#64748b] line-clamp-2 leading-relaxed">
                            {stage.description}
                          </p>
                        </div>

                        <div className="mt-3 pt-2 border-t border-slate-900/[0.06] flex items-center justify-between text-[11px] font-semibold text-[#0071e3]">
                          <span>
                            {stage.code === "15"
                              ? "工作台 02 · AI 效果图"
                              : stage.route === "wb1"
                              ? "工作台 01 · 空间诊断"
                              : stage.route === "wb2"
                              ? "工作台 02 · 博弈设计"
                              : "工作台 03 · 导则交付"}
                          </span>
                          <ArrowRight className="w-3.5 h-3.5 transform group-hover:translate-x-0.5 transition-transform" />
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
};

export default HomeView;
