import { type CSSProperties, type MouseEvent, useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import {
  Activity,
  ArrowRight,
  BookOpen,
  Compass,
  FileCheck2,
  FolderOpen,
  Layers,
  LayoutGrid,
  Play,
  RefreshCw,
  Scale,
  Sparkles,
  Sun,
  Wand2,
} from "lucide-react";
import { ProjectCreateForm } from "../../components/shell/ProjectCreateForm";
import { AppleButton } from "../../components/ui/AppleButton";
import { EmptyState } from "../../components/ui/EmptyState";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { MetricRow, StatusDot } from "../../components/ui/MetricRow";
import { apiGet, apiPost, openInExplorer, streamSSE } from "../../services/apiClient";
import { useLayoutStore } from "../../store/layoutStore";
import { computeStudioCompletion, STUDIOS } from "../../store/studioRegistry";
import { useStudioStore } from "../../store/useStudioStore";
import { executeUiAction } from "../../utils/uiActionBus";
import { deliveryLabels, formatBytesTabular, readArtifacts, type Artifact } from "../delivery/deliveryShared";
import { LlmUsageSummary } from "./LlmUsageSummary";

type DiagnosisStep = { completed: boolean; reason: string };
type DiagnosisProgress = Record<"04" | "05", DiagnosisStep>;

const LIGHT_PRESETS = [
  { id: "amber", label: "暖阳", color: "#ffb36b" },
  { id: "sky", label: "晴空", color: "#8fdcff" },
  { id: "dusk", label: "暮色", color: "#c79cff" },
] as const;

const STUDIO_META: Record<string, { tag: string; preview: string; Icon: typeof Layers }> = {
  site: { tag: "GIS · 底图", preview: "./studio-previews/site.webp", Icon: Layers },
  diagnosis: { tag: "句法 · 体检", preview: "./studio-previews/diagnosis.webp", Icon: Activity },
  strategy: { tag: "博弈 · 共识", preview: "./studio-previews/strategy.webp", Icon: Scale },
  masterplan: { tag: "控规 · 平衡", preview: "./studio-previews/masterplan.webp", Icon: LayoutGrid },
  studio: { tag: "生图 · 对比", preview: "./studio-previews/studio.webp", Icon: Wand2 },
  delivery: { tag: "图则 · 交付", preview: "./studio-previews/delivery.webp", Icon: FileCheck2 },
};

export default function OverviewStudio({
  tab,
  stageTarget,
  inspectorTarget,
}: {
  tab: string;
  stageTarget: HTMLElement | null;
  inspectorTarget: HTMLElement | null;
}) {
  const {
    activeProjectId,
    projectViewport,
    mvtRevision,
    projects,
    stageBus,
    fusedPlots,
    enginesHud,
    spatialSyntaxSummary,
    jobs,
    lockedTargetPlot,
    switchProject,
    refreshSystemHud,
    refreshJobs,
    navigateToStudio,
    navigateToStage,
    setCopilotOpen,
    startTour,
    setGuideOpen,
  } = useStudioStore();
  const { shellMode, setActiveAuxTab } = useLayoutStore();
  const [error, setError] = useState("");
  const [logId, setLogId] = useState<string>();
  const [logs, setLogs] = useState<string[]>([]);
  const [lightPresetIndex, setLightPresetIndex] = useState(0);
  const [lightEnabled, setLightEnabled] = useState(true);
  const activeLight = LIGHT_PRESETS[lightPresetIndex] ?? LIGHT_PRESETS[0];

  const handleStageMouseMove = (event: MouseEvent<HTMLElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const x = `${(((event.clientX - rect.left) / rect.width) * 100).toFixed(1)}%`;
    const y = `${(((event.clientY - rect.top) / rect.height) * 100).toFixed(1)}%`;
    event.currentTarget.style.setProperty("--spot-x", x);
    event.currentTarget.style.setProperty("--spot-y", y);
  };

  const handleCardMouseMove = (event: MouseEvent<HTMLButtonElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    event.currentTarget.style.setProperty("--card-x", `${(event.clientX - rect.left).toFixed(1)}px`);
    event.currentTarget.style.setProperty("--card-y", `${(event.clientY - rect.top).toFixed(1)}px`);
  };

  useEffect(() => {
    if (!logId) return;
    const abort = streamSSE(
      "/api/v1/system/jobs/" + encodeURIComponent(logId) + "/stream",
      null,
      (event) => {
        const line =
          typeof event === "string"
            ? event
            : event.log || event.message || event.text || event.chunk;
        if (line) setLogs((previous) => [...previous.slice(-99), String(line)]);
      },
      () => {
        void refreshJobs();
      },
    );
    return () => abort.abort();
  }, [logId, refreshJobs]);

  // An explicit design target is not a completed analysis. Only consume the
  // small server-verified summary for this exact viewport owner and revision.
  const version = projectViewport?.project_id === activeProjectId ? projectViewport?.project_version : undefined;
  const [refresh, setRefresh] = useState(0);
  const key = useMemo(() => ({}), [activeProjectId, version, mvtRevision, refresh]);
  const [receipt, setReceipt] = useState<{ key: object; steps: DiagnosisProgress }>();
  useEffect(() => {
    if (!activeProjectId || !Number.isInteger(version)) return;
    let current = true;
    const query = new URLSearchParams({ diagnosis_only: "true", project_id: activeProjectId,
      project_version: String(version) });
    apiGet<{ stages: DiagnosisProgress }>("/api/v1/system/stage-bus?" + query).then(({ stages }) => {
      if (!current || useStudioStore.getState().activeProjectId !== activeProjectId) return;
      if ([stages?.["04"], stages?.["05"]].every(step =>
        typeof step?.completed === "boolean" && typeof step.reason === "string" && step.reason.trim())) {
        setReceipt({ key, steps: stages });
      }
    }).catch(() => { /* Never substitute an older project or the unverified local bus. */ });
    return () => { current = false; };
  }, [key, activeProjectId, version]);
  const steps = receipt?.key === key ? receipt.steps : null;
  const progressBus = {
    ...stageBus,
    "04": { completed: steps?.["04"].completed === true },
    "05": { completed: steps?.["05"].completed === true },
  };
  const project = projects.find((p) => p.id === activeProjectId);
  const studios = STUDIOS.map((studio) => ({
    ...studio,
    ...computeStudioCompletion(studio.id, progressBus),
  }));
  const next = studios.find((studio) => studio.progress < 1)?.id ?? "delivery";
  const overall =
    studios.reduce((total, studio) => total + studio.progress, 0) / studios.length;
  const overallPct = Math.round(overall * 100);

  const reset = async () => {
    if (!window.confirm("重置当前项目的阶段进度？")) return;
    try {
      await apiPost(
        "/api/v1/system/projects/" + encodeURIComponent(activeProjectId) + "/reset-bus",
        {},
      );
      setRefresh(value => value + 1);
      await refreshSystemHud();
    } catch (cause) {
      setError(String(cause));
    }
  };

  const [deliveryVersion, setDeliveryVersion] = useState(0);
  const [history, setHistory] = useState<{
    project: string; items: Artifact[]; invalid: number; failed?: boolean;
  }>();
  const reportRevision = jobs.filter(job => job.category === "report_compile" && job.status === "succeeded")
    .map(job => job.job_id || job.id).join(":");
  useEffect(() => {
    let current = true;
    setHistory(undefined);
    readArtifacts(activeProjectId).then(result => {
      if (current) setHistory({ project: activeProjectId, ...result });
    }).catch(() => {
      if (current) setHistory({ project: activeProjectId, items: [], invalid: 0, failed: true });
    });
    return () => { current = false; };
  }, [activeProjectId, deliveryVersion, reportRevision]);
  const verified = history?.project === activeProjectId ? history : undefined;
  const deliverables = verified?.items ?? [];
  const openVerified = async (file: Artifact) => {
    try {
      const result = await readArtifacts(activeProjectId);
      if (useStudioStore.getState().activeProjectId !== activeProjectId) return;
      const found = result.items.find(item => item.filename === file.filename && item.sha256 === file.sha256);
      if (!found) {
        setDeliveryVersion(v => v + 1);
        setError("文件已变化，已刷新交付记录。");
        return;
      }
      if (!await openInExplorer(found.output_path)) setError("无法打开文件位置，请从图册导出页查看。");
    } catch {
      if (useStudioStore.getState().activeProjectId === activeProjectId) setError("文件核验失败，请刷新交付记录。");
    }
  };

  const overview = (
    <article
      className="mx-auto w-full max-w-[860px] space-y-6 px-6 py-6 sm:px-8"
      style={{ "--spot-color": activeLight.color } as CSSProperties}
    >
      {/* Architectural Spotlight Hero Stage */}
      <header
        data-tour="overview-hero"
        onMouseMove={handleStageMouseMove}
        className="ud-light-stage relative px-6 py-6 sm:px-7 sm:py-7"
      >
        <div
          aria-hidden="true"
          className="ud-light-beam"
          style={{ opacity: lightEnabled ? 1 : 0 }}
        />
        <div
          aria-hidden="true"
          className="ud-light-beam-core"
          style={{ opacity: lightEnabled ? 0.9 : 0 }}
        />

        {/* Subtle Architectural Isometric Massing Geometry (Reacting to Spotlight) */}
        <svg
          aria-hidden="true"
          viewBox="0 0 260 190"
          className="pointer-events-none absolute -right-4 top-1/2 hidden h-[210px] w-[280px] -translate-y-1/2 select-none opacity-85 sm:block"
        >
          <defs>
            <linearGradient id="ud-mass-top" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor={activeLight.color} stopOpacity={lightEnabled ? 0.42 : 0.14} />
              <stop offset="100%" stopColor="#ffffff" stopOpacity="0.06" />
            </linearGradient>
            <linearGradient id="ud-mass-left" x1="0%" y1="0%" x2="0%" y2="100%">
              <stop offset="0%" stopColor="#ffffff" stopOpacity="0.14" />
              <stop offset="100%" stopColor="#ffffff" stopOpacity="0.02" />
            </linearGradient>
            <linearGradient id="ud-mass-right" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor={activeLight.color} stopOpacity={lightEnabled ? 0.22 : 0.06} />
              <stop offset="100%" stopColor="#0f172a" stopOpacity="0.32" />
            </linearGradient>
          </defs>
          {/* Base Parcel Grid */}
          <polygon
            points="130,174 244,122 130,70 16,122"
            fill="rgba(255,255,255,0.025)"
            stroke="rgba(255,255,255,0.12)"
            strokeWidth="0.9"
          />
          {/* Rear Low Block */}
          <polygon points="94,94 134,76 174,94 134,112" fill="url(#ud-mass-top)" stroke="rgba(255,255,255,0.22)" strokeWidth="0.8" />
          <polygon points="94,94 134,112 134,138 94,120" fill="url(#ud-mass-left)" stroke="rgba(255,255,255,0.14)" strokeWidth="0.8" />
          <polygon points="174,94 134,112 134,138 174,120" fill="url(#ud-mass-right)" stroke="rgba(255,255,255,0.12)" strokeWidth="0.8" />
          {/* Main Tower */}
          <polygon points="122,40 160,23 198,40 160,57" fill="url(#ud-mass-top)" stroke="rgba(255,255,255,0.34)" strokeWidth="0.9" />
          <polygon points="122,40 160,57 160,126 122,109" fill="url(#ud-mass-left)" stroke="rgba(255,255,255,0.18)" strokeWidth="0.8" />
          <polygon points="198,40 160,57 160,126 198,109" fill="url(#ud-mass-right)" stroke="rgba(255,255,255,0.16)" strokeWidth="0.8" />
          {/* Foreground Podium */}
          <polygon points="56,118 98,99 138,118 96,137" fill="url(#ud-mass-top)" stroke="rgba(255,255,255,0.26)" strokeWidth="0.8" />
          <polygon points="56,118 96,137 96,156 56,137" fill="url(#ud-mass-left)" stroke="rgba(255,255,255,0.16)" strokeWidth="0.8" />
          <polygon points="138,118 96,137 96,156 138,137" fill="url(#ud-mass-right)" stroke="rgba(255,255,255,0.14)" strokeWidth="0.8" />
          {/* Solar Angle Sightline */}
          <line
            x1="230"
            y1="14"
            x2="160"
            y2="42"
            stroke={activeLight.color}
            strokeOpacity={lightEnabled ? 0.48 : 0.08}
            strokeDasharray="3 4"
            strokeWidth="1"
          />
          <circle
            cx="230"
            cy="14"
            r="3.2"
            fill={activeLight.color}
            fillOpacity={lightEnabled ? 0.9 : 0.2}
          />
        </svg>

        <div className="relative z-10 flex flex-col gap-5">
          {/* Top Status + Interactive Light Controls */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-[11.5px] text-white/65">
              <span className="rounded-full border border-white/12 bg-white/[0.06] px-2.5 py-0.5 font-medium text-white/85">
                {project?.city || "城市更新"}
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className={enginesHud?.status === "ok" ? "ud-status-beacon" : "inline-flex items-center"}>
                  <StatusDot status={enginesHud?.status === "ok" ? "ok" : "active"} />
                </span>
                <span>{enginesHud?.status === "ok" ? "本地引擎就绪" : "连接引擎中"}</span>
              </span>
            </div>

            <div className="flex items-center gap-1.5">
              <div
                className="ud-hero-pill inline-flex items-center gap-0.5 rounded-full border border-white/14 bg-black/38 p-0.5"
                role="group"
                aria-label="光影色温切换"
              >
                {LIGHT_PRESETS.map((preset, idx) => {
                  const selected = lightEnabled && lightPresetIndex === idx;
                  return (
                    <button
                      key={preset.id}
                      type="button"
                      aria-pressed={selected}
                      title={`切换为${preset.label}光照`}
                      onClick={() => {
                        setLightEnabled(true);
                        setLightPresetIndex(idx);
                      }}
                      className={`inline-flex h-7 items-center gap-1.5 rounded-full px-2.5 text-[11px] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] ${
                        selected
                          ? "bg-white/18 font-medium text-white"
                          : "text-white/65 hover:text-white/90"
                      }`}
                    >
                      <span
                        aria-hidden="true"
                        className="size-1.5 rounded-full"
                        style={{ backgroundColor: preset.color }}
                      />
                      <span>{preset.label}</span>
                    </button>
                  );
                })}
              </div>
              <button
                type="button"
                aria-label={lightEnabled ? "关闭聚光灯" : "开启聚光灯"}
                aria-pressed={lightEnabled}
                title={lightEnabled ? "关闭聚光灯" : "开启聚光灯"}
                onClick={() => setLightEnabled((v) => !v)}
                className={`ud-hero-pill grid size-7 place-items-center rounded-full border border-white/14 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] ${
                  lightEnabled
                    ? "bg-white/16 text-amber-200 hover:bg-white/24"
                    : "bg-black/38 text-white/60 hover:text-white/90"
                }`}
              >
                <Sun size={13} aria-hidden="true" />
              </button>
            </div>
          </div>

          {/* Crisp Title & Concise Project Description */}
          <div className="max-w-[540px] space-y-1.5">
            <h1 className="text-[23px] font-semibold leading-[1.26] tracking-[-0.02em] text-white sm:text-[25px]">
              {project?.name || enginesHud?.active_project_name || "项目概览"}
            </h1>
            {project?.description && (
              <p className="line-clamp-2 max-w-[58ch] text-[13px] leading-[1.55] text-white/75">
                {project.description}
              </p>
            )}
          </div>

          {/* Clean Action Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                data-primary-action="true"
                data-testid="overview-ai-kickoff-btn"
                onClick={() => {
                  if (shellMode === "docked") {
                    setActiveAuxTab("copilot");
                  } else {
                    setCopilotOpen(true);
                  }
                  window.dispatchEvent(new CustomEvent("ud:open-ai-kickoff"));
                }}
                className="inline-flex h-9 items-center gap-1.5 rounded-[9px] bg-[var(--accent)] px-3.5 text-[12.5px] font-medium text-white shadow-[0_6px_18px_-6px_rgba(0,113,227,0.75)] transition-all hover:bg-[var(--accent-hover)] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white focus-visible:ring-offset-2 focus-visible:ring-offset-[#0f141c]"
              >
                <Sparkles size={14} aria-hidden="true" />
                <span>AI 启动项目</span>
              </button>
              <button
                type="button"
                data-testid="overview-load-demo-btn"
                onClick={() =>
                  executeUiAction({
                    kind: "load_demo_case",
                    label: "加载示范案例",
                  })
                }
                className="ud-hero-pill inline-flex h-9 items-center gap-1.5 rounded-[9px] border border-white/18 bg-white/12 px-3.5 text-[12.5px] font-medium text-white transition-all hover:bg-white/18 active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:ring-offset-1 focus-visible:ring-offset-[#0f141c]"
              >
                <Play size={13} aria-hidden="true" />
                <span>长春示范库</span>
              </button>
              <button
                type="button"
                onClick={() => navigateToStudio(next)}
                className="ud-hero-pill inline-flex h-9 items-center gap-1.5 rounded-[9px] border border-white/14 bg-white/[0.06] px-3 text-[12.5px] font-medium text-white/90 transition-all hover:border-white/25 hover:bg-white/12 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:ring-offset-1 focus-visible:ring-offset-[#0f141c]"
              >
                <span>继续作业</span>
                <ArrowRight size={13} aria-hidden="true" />
              </button>
            </div>

            <div className="ud-hero-pill flex items-center gap-1 rounded-full border border-white/16 bg-black/45 p-0.5 text-[11.5px] text-white/88">
              <button
                type="button"
                data-testid="overview-start-tour-btn"
                onClick={() => startTour(0)}
                className="inline-flex h-7 items-center gap-1 rounded-full px-2.5 transition-colors hover:bg-white/10 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
              >
                <Compass size={13} aria-hidden="true" />
                <span>分步教程</span>
              </button>
              <span aria-hidden="true" className="text-white/25">|</span>
              <button
                type="button"
                data-testid="overview-open-guide-btn"
                onClick={() => setGuideOpen(true)}
                className="inline-flex h-7 items-center gap-1 rounded-full px-2.5 transition-colors hover:bg-white/10 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
              >
                <BookOpen size={13} aria-hidden="true" />
                <span>使用说明</span>
              </button>
            </div>
          </div>
        </div>
      </header>

      {/* Six-Studio Full-Bleed Visual Gallery (JZXZ-inspired Image-First Cards + Spotlight) */}
      <section className="space-y-3">
        <div className="flex items-center justify-between gap-3 px-0.5">
          <div className="flex items-center gap-2.5">
            <h2 className="text-[13.5px] font-semibold text-[var(--label-primary)]">
              六大工作台
            </h2>
            <div
              role="progressbar"
              aria-label="工作室完成进度"
              aria-valuenow={overallPct}
              aria-valuemin={0}
              aria-valuemax={100}
              className="h-1.5 w-28 overflow-hidden rounded-full bg-[var(--surface-secondary)]"
            >
              <div
                className="ud-progress-fill h-full rounded-full bg-[var(--accent)]"
                style={{ width: `${overallPct}%` }}
              />
            </div>
          </div>
          <span className="ud-tabular text-[13px] font-semibold text-[var(--label-secondary)]">
            {overallPct}%
          </span>
        </div>

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          {studios.map((studio, index) => {
            const studioPct = Math.round(studio.progress * 100);
            const meta = STUDIO_META[studio.id] ?? {
              tag: "规划模块",
              preview: "./studio-previews/site.webp",
              Icon: Layers,
            };
            const StudioIcon = meta.Icon;
            const diagnosisDetail =
              studio.id === "diagnosis" && steps
                ? `${steps["04"].reason} · ${steps["05"].reason}`
                : "";
            return (
              <button
                key={studio.id}
                type="button"
                title={diagnosisDetail || `${studio.title} · ${meta.tag}`}
                onMouseMove={handleCardMouseMove}
                onClick={() => navigateToStudio(studio.id)}
                className="ud-studio-card group relative flex aspect-[16/10] w-full flex-col justify-between overflow-hidden rounded-[14px] border border-black/10 bg-[#12161f] p-3 text-left text-white shadow-[0_6px_18px_-10px_rgba(15,23,42,0.35)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
              >
                {/* Full-Bleed Studio Visual Preview (Content-only Canvas Crop, No Blur in Content Layer) */}
                <img
                  src={meta.preview}
                  alt=""
                  aria-hidden="true"
                  loading="lazy"
                  decoding="async"
                  className="ud-studio-card-media pointer-events-none absolute inset-0 h-full w-full object-cover object-center opacity-90"
                />
                {/* Editorial Dark Gradient Scrim Ensuring >= 9.5:1 Text Contrast */}
                <div
                  aria-hidden="true"
                  className="pointer-events-none absolute inset-0 z-[1] bg-gradient-to-t from-black/92 via-black/48 to-black/14 transition-opacity duration-200 group-hover:from-black/88"
                />

                {/* Top Row: Opaque High-Contrast Icon + Status Chip & Action Arrow */}
                <div className="relative z-10 flex items-center justify-between gap-2">
                  <span className="ud-card-badge inline-flex h-6 items-center gap-1.5 rounded-full border border-white/18 bg-[#0d1117]/82 px-2 text-white/92">
                    <StudioIcon size={11.5} aria-hidden="true" />
                    <StatusDot
                      status={studio.status}
                      label={
                        studio.status === "ok"
                          ? "已完成"
                          : studio.status === "active"
                            ? "进行中"
                            : "尚未开始"
                      }
                    />
                  </span>
                  <span className="ud-card-badge grid size-7 shrink-0 place-items-center rounded-[8px] border border-white/22 bg-[#0d1117]/78 text-white transition-colors duration-150 group-hover:border-white/50 group-hover:bg-[var(--accent)]">
                    <ArrowRight size={13} aria-hidden="true" className="transition-transform duration-150 group-hover:translate-x-0.5" />
                  </span>
                </div>

                {/* Bottom Row: Index + Title + Visible Scoped Diagnosis Evidence / Tag */}
                <div className="relative z-10 min-w-0">
                  <div className="flex items-baseline gap-1.5">
                    <span className="ud-tabular shrink-0 text-[11px] font-semibold text-white/78">
                      {String(index + 1).padStart(2, "0")}
                    </span>
                    <span className="truncate text-[14px] font-semibold tracking-[-0.01em] text-white drop-shadow-[0_1px_2px_rgba(0,0,0,0.65)]">
                      {studio.title}
                    </span>
                  </div>
                  <div className="mt-0.5 flex items-center truncate text-[11px]">
                    <span className="ud-tabular shrink-0 font-semibold text-white/92">
                      {studio.id === "diagnosis" && !steps ? "进度待核验" : `${studioPct}%`}
                    </span>
                    {studio.id === "diagnosis" ? (
                      steps ? (
                        <span className="truncate text-white/82 before:mx-1.5 before:text-white/45 before:content-['·']">
                          {steps["04"].reason} · {steps["05"].reason}
                        </span>
                      ) : null
                    ) : (
                      <span className="truncate text-white/78 before:mx-1.5 before:text-white/45 before:content-['·']">
                        {meta.tag}
                      </span>
                    )}
                  </div>
                </div>

                {/* Bottom 2px Hairline Progress Bar */}
                <div className="pointer-events-none absolute inset-x-0 bottom-0 z-10 h-[2.5px] bg-white/14">
                  <div
                    className={`ud-progress-fill h-full ${
                      studio.status === "ok" ? "bg-[var(--status-ok)]" : "bg-[var(--accent)]"
                    }`}
                    style={{ width: `${studioPct}%` }}
                  />
                </div>
              </button>
            );
          })}
        </div>
      </section>

      {/* Compact Spatial Telemetry Strip */}
      <section aria-label="空间底板指标" className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        <div className="apple-stat-tile transition-colors hover:border-[var(--sep-strong)]">
          <div className="text-[11px] text-[var(--label-secondary)]">融合地块</div>
          <div className="ud-tabular mt-1 text-[18px] font-semibold text-[var(--label-primary)]">
            {fusedPlots.length.toLocaleString()}
          </div>
        </div>
        <div className="apple-stat-tile transition-colors hover:border-[var(--sep-strong)]">
          <div className="text-[11px] text-[var(--label-secondary)]">路网轴线</div>
          <div className="ud-tabular mt-1 text-[18px] font-semibold text-[var(--label-primary)]">
            {spatialSyntaxSummary?.total_segments != null ? (
              spatialSyntaxSummary.total_segments.toLocaleString()
            ) : (
              <button
                type="button"
                className="rounded-sm text-[12.5px] font-medium text-[var(--accent)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
                onClick={() => navigateToStage("04")}
              >
                待计算 →
              </button>
            )}
          </div>
        </div>
        <div className="apple-stat-tile transition-colors hover:border-[var(--sep-strong)]">
          <div className="text-[11px] text-[var(--label-secondary)]">空间引擎</div>
          <div className="ud-tabular mt-1 truncate text-[16px] font-semibold text-[var(--label-primary)]">
            {enginesHud?.duckdb_version ?? "—"}
          </div>
        </div>
        <div className="apple-stat-tile transition-colors hover:border-[var(--sep-strong)]">
          <div className="text-[11px] text-[var(--label-secondary)]">目标地块</div>
          <div className="mt-1 truncate text-[13.5px] font-semibold">
            {lockedTargetPlot ? (
              <button
                type="button"
                className="max-w-full truncate rounded-sm text-[var(--accent)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
                onClick={() => navigateToStage("05")}
              >
                {lockedTargetPlot.name}
              </button>
            ) : (
              <button
                type="button"
                className="rounded-sm text-[12.5px] font-medium text-[var(--accent)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
                onClick={() => navigateToStage("05")}
              >
                前往锁定 →
              </button>
            )}
          </div>
        </div>
      </section>

      {/* Recent Deliverables & Model Usage */}
      <div className="space-y-1">
          <InspectorSection title="近期交付物" action={
            <AppleButton size="sm" variant="plain" onClick={() => setDeliveryVersion(v => v + 1)}>
              <RefreshCw size={12} />刷新
            </AppleButton>
          }>
            <p className="py-2 text-[12.5px] text-[var(--label-secondary)]" role="status">
              {!verified ? "正在核对当前工程文件…" : verified.failed ? "暂时无法核对交付记录，请刷新。"
                : deliverables.length ? "每类显示最近核验的文件，不代表整套成果完成。"
                : "本工程暂无已核验的交付记录。旧版文件不会自动计入。"}
              {Boolean(verified?.invalid) && " 部分文件已移动、变更或不可读。"}
            </p>
            {deliverables.map(file => (
              <MetricRow key={file.kind} label={deliveryLabels[file.kind] + " · " + formatBytesTabular(file.size_bytes)}
                value={
                  <AppleButton size="sm" variant="plain" onClick={() => void openVerified(file)}>
                    <FolderOpen size={13} className="text-[var(--accent)]" />
                    <span>{new Date(file.created_at * 1000).toLocaleString()} · 打开位置</span>
                  </AppleButton>
                }
              />
            ))}
          </InspectorSection>

        <LlmUsageSummary key={activeProjectId}
          projectId={enginesHud?.active_project_id && enginesHud.active_project_id !== activeProjectId
            ? "" : activeProjectId}
        />
      </div>
    </article>
  );

  const inspector = (
    <div className="px-3.5 pb-4">
      {tab === "jobs" ? (
        <InspectorSection title="后台任务队列">
          {jobs.length === 0 && <EmptyState message="当前没有运行中的后台任务" />}
          {jobs.map((job) => {
            const id = job.job_id || job.id;
                const output = job.output_path || job.artifact_path;
                const report = deliverables.find(file => file.kind === "report" && file.output_path === output);
                const artifact = job.category === "report_compile" ? report?.output_path : output;
            const progress =
              job.progress <= 1
                ? Math.round(job.progress * 100)
                : Math.round(job.progress);
            return (
              <div
                key={id}
                className="space-y-2 border-b border-[var(--sep-hairline)] py-2.5 last:border-b-0"
              >
                <MetricRow
                  label={job.title || job.name || job.type || "任务"}
                  value={job.status}
                />
                <div className="h-1 w-full overflow-hidden rounded-full bg-[var(--surface-secondary)]">
                  <div
                    className="h-full rounded-full bg-[var(--accent)] transition-all"
                    style={{ width: `${Math.min(100, Math.max(0, progress))}%` }}
                  />
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <AppleButton
                    size="sm"
                    variant="plain"
                    onClick={() => {
                      setLogs(job.logs ?? []);
                      setLogId(logId === id ? undefined : id);
                    }}
                  >
                    日志
                  </AppleButton>
                  {artifact && (
                    <AppleButton
                      size="sm"
                      variant="bordered"
                          onClick={() => void (report ? openVerified(report) : openInExplorer(artifact))}
                    >
                      打开位置
                    </AppleButton>
                  )}
                  {(job.status === "queued" || job.status === "running") && (
                    <AppleButton
                      size="sm"
                      variant="destructive"
                      onClick={() =>
                        void apiPost(
                          "/api/v1/system/jobs/" + encodeURIComponent(id) + "/cancel",
                          {},
                        )
                          .then(refreshJobs)
                          .catch((cause) => setError(String(cause)))
                      }
                    >
                      取消
                    </AppleButton>
                  )}
                </div>
                {logId === id && (
                  <pre className="max-h-44 overflow-auto whitespace-pre-wrap rounded-lg bg-[var(--surface-canvas)] p-2 font-mono text-[11px] text-[var(--label-secondary)]">
                    {logs.join("\n")}
                  </pre>
                )}
              </div>
            );
          })}
        </InspectorSection>
      ) : (
        <>
          <InspectorSection title="当前工程库">
            <select
              aria-label="切换项目"
              value={activeProjectId}
              className="apple-field h-8 w-full px-2.5"
              onChange={(event) =>
                void switchProject(event.target.value).catch((cause) =>
                  setError(String(cause)),
                )
              }
            >
              {projects.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
            <div className="mt-2.5">
              <AppleButton variant="destructive" size="sm" onClick={() => void reset()}>
                重置当前阶段进度
              </AppleButton>
            </div>
          </InspectorSection>

          <InspectorSection title="快速新建工程库">
            <ProjectCreateForm key={activeProjectId} />
          </InspectorSection>
        </>
      )}
      {error && <EmptyState message={error} error />}
    </div>
  );

  return (
    <>
      {stageTarget && createPortal(overview, stageTarget)}
      {inspectorTarget && createPortal(inspector, inspectorTarget)}
    </>
  );
}
