import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowRight, BookOpen, Compass, FolderOpen, Play, RefreshCw, Sparkles } from "lucide-react";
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
    <article className="mx-auto w-full max-w-[820px] space-y-7 px-6 py-8 sm:px-8">
      {/* Header & Single Prominent Primary Action */}
      <header data-tour="overview-hero" className="space-y-3">
        <div className="flex flex-wrap items-center gap-2 text-[12px] text-[var(--label-secondary)]">
          <span>{project?.city || "城市更新项目"}</span>
          <span aria-hidden="true">·</span>
          <span className="inline-flex items-center gap-1.5">
            <span className={enginesHud?.status === "ok" ? "ud-status-beacon" : "inline-flex items-center"}>
              <StatusDot status={enginesHud?.status === "ok" ? "ok" : "active"} />
            </span>
            <span>{enginesHud?.status === "ok" ? "本地引擎就绪" : "正在连接引擎"}</span>
          </span>
        </div>

        <h1 className="max-w-[26ch] text-[26px] font-semibold leading-[1.2] tracking-[-0.025em] text-[var(--label-primary)]">
          {project?.name || enginesHud?.active_project_name || "项目概览"}
        </h1>

        {project?.description && (
          <p className="max-w-[60ch] text-[13.5px] leading-[1.6] text-[var(--label-secondary)]">
            {project.description}
          </p>
        )}

        <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
          <div className="flex flex-wrap items-center gap-2">
            <AppleButton
              variant="prominent"
              data-testid="overview-ai-kickoff-btn"
              onClick={() => {
                if (shellMode === "docked") {
                  setActiveAuxTab("copilot");
                } else {
                  setCopilotOpen(true);
                }
                window.dispatchEvent(new CustomEvent("ud:open-ai-kickoff"));
              }}
            >
              <Sparkles size={14} />
              <span>用 AI 从零启动项目</span>
            </AppleButton>
            <AppleButton
              variant="tinted"
              data-testid="overview-load-demo-btn"
              onClick={() =>
                executeUiAction({
                  kind: "load_demo_case",
                  label: "加载示范案例",
                })
              }
            >
              <Play size={13} />
              <span>10 秒体验长春示范库</span>
            </AppleButton>
            <AppleButton variant="bordered" onClick={() => navigateToStudio(next)}>
              <span>继续作业</span>
              <ArrowRight size={14} />
            </AppleButton>
          </div>
          <div className="flex items-center gap-1 border-l border-[var(--sep-hairline)] pl-2.5">
            <AppleButton
              size="sm"
              variant="plain"
              data-testid="overview-start-tour-btn"
              onClick={() => startTour(0)}
            >
              <Compass size={13} className="text-[var(--accent)]" />
              <span>分步教程</span>
            </AppleButton>
            <AppleButton
              size="sm"
              variant="plain"
              data-testid="overview-open-guide-btn"
              onClick={() => setGuideOpen(true)}
            >
              <BookOpen size={13} className="text-[var(--label-secondary)]" />
              <span>使用说明</span>
            </AppleButton>
          </div>
        </div>
      </header>

      {/* Six-Studio Progression Card */}
      <section className="apple-surface-group space-y-4 p-4">
        <div className="flex items-center justify-between gap-3">
          <div>
            <h2 className="text-[13.5px] font-semibold text-[var(--label-primary)]">
              全流程设计进度
            </h2>
            <p className="text-[12px] text-[var(--label-secondary)]">
              按创作顺序推进，点击任一工作室即可随时切入
            </p>
          </div>
          <span className="ud-tabular text-[18px] font-semibold tracking-[-0.02em] text-[var(--label-primary)]">
            {overallPct}%
          </span>
        </div>

        <div
          role="progressbar"
          aria-label="工作室完成进度"
          aria-valuenow={overallPct}
          aria-valuemin={0}
          aria-valuemax={100}
          className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-secondary)]"
        >
          <div
            className="ud-progress-fill h-full rounded-full bg-[var(--accent)]"
            style={{ width: `${overallPct}%` }}
          />
        </div>

        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
          {studios.map((studio, index) => {
            const studioPct = Math.round(studio.progress * 100);
            const diagnosisDetail =
              studio.id === "diagnosis" && steps
                ? `${steps["04"].reason} · ${steps["05"].reason}`
                : "";
            return (
              <button
                key={studio.id}
                type="button"
                onClick={() => navigateToStudio(studio.id)}
                className="ud-studio-card group flex flex-col justify-between rounded-[11px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-3.5 py-3 text-left hover:border-[var(--sep-strong)] hover:bg-[var(--surface-paper)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="ud-tabular text-[10.5px] font-semibold text-[var(--label-tertiary)]">
                        {String(index + 1).padStart(2, "0")}
                      </span>
                      <span className="truncate text-[13px] font-medium text-[var(--label-primary)] transition-colors group-hover:text-[var(--accent)]">
                        {studio.title}
                      </span>
                    </div>
                    <div className="mt-1 text-[11px] text-[var(--label-secondary)] ud-tabular">
                      {studio.id === "diagnosis" && !steps ? "进度待核验" : `${studioPct}%`}
                      {diagnosisDetail && (
                        <span
                          title={diagnosisDetail}
                          className="mt-1 line-clamp-2 block text-[10.5px] leading-[1.45] text-[var(--label-tertiary)]"
                        >
                          {diagnosisDetail}
                        </span>
                      )}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5 pt-0.5">
                    <ArrowRight
                      size={12}
                      aria-hidden="true"
                      className="ud-studio-card-arrow text-[var(--accent)]"
                    />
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
                  </div>
                </div>
                <div className="mt-2.5 h-[2px] w-full overflow-hidden rounded-full bg-black/[0.045]">
                  <div
                    className={`ud-progress-fill h-full rounded-full ${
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

      {/* Core Spatial Telemetry Strip */}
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
                className="text-[12.5px] font-medium text-[var(--accent)] hover:underline"
                onClick={() => navigateToStage("04")}
              >
                待计算 →
              </button>
            )}
          </div>
        </div>
        <div className="apple-stat-tile transition-colors hover:border-[var(--sep-strong)]">
          <div className="text-[11px] text-[var(--label-secondary)]">本地空间引擎</div>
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
                className="truncate text-[var(--accent)] hover:underline"
                onClick={() => navigateToStage("05")}
              >
                {lockedTargetPlot.name}
              </button>
            ) : (
              <button
                type="button"
                className="text-[12.5px] font-medium text-[var(--accent)] hover:underline"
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
