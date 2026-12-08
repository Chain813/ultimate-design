import { useEffect, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import { ArrowRight, BookOpen, Compass, FolderOpen, RefreshCw } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { EmptyState } from "../../components/ui/EmptyState";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { MetricRow, StatusDot } from "../../components/ui/MetricRow";
import { apiGet, apiPost, openInExplorer, streamSSE } from "../../services/apiClient";
import { computeStudioCompletion, STUDIOS } from "../../store/studioRegistry";
import { useStudioStore } from "../../store/useStudioStore";

type LlmMetricsPayload = Record<string, unknown>;

interface ProjectPreset {
  id: string;
  name: string;
  city: string;
  bbox?: [number, number, number, number];
  clone_default?: boolean;
}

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
    projects,
    stageBus,
    fusedPlots,
    enginesHud,
    spatialSyntaxSummary,
    jobs,
    lockedTargetPlot,
    switchProject,
    createProject,
    refreshSystemHud,
    refreshJobs,
    navigateToStudio,
    navigateToStage,
    startTour,
    setGuideOpen,
  } = useStudioStore();
  const [presets, setPresets] = useState<ProjectPreset[]>([]);
  const [name, setName] = useState("");
  const [city, setCity] = useState("");
  const [cloneDefault, setCloneDefault] = useState(false);
  const [presetId, setPresetId] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const [metrics, setMetrics] = useState<LlmMetricsPayload>();
  const [logId, setLogId] = useState<string>();
  const [logs, setLogs] = useState<string[]>([]);

  const loadMetrics = () =>
    apiGet<LlmMetricsPayload>("/api/v1/system/llm-metrics")
      .then(setMetrics)
      .catch(() => {});

  useEffect(() => {
    void loadMetrics();
  }, [activeProjectId]);

  useEffect(() => {
    void apiGet<{ presets: ProjectPreset[] }>("/api/v1/assets/studio-presets")
      .then((response) => setPresets(response.presets ?? []))
      .catch(() => {});
  }, []);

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

  const project = projects.find((p) => p.id === activeProjectId);
  const studios = STUDIOS.map((studio) => ({
    ...studio,
    ...computeStudioCompletion(studio.id, stageBus),
  }));
  const next = studios.find((studio) => studio.progress < 1)?.id ?? "delivery";
  const overall =
    studios.reduce((total, studio) => total + studio.progress, 0) / studios.length;
  const overallPct = Math.round(overall * 100);

  const updateProject = async (event: FormEvent) => {
    event.preventDefault();
    if (pending) return;
    const preset = presets.find((item) => item.id === presetId);
    const finalName = name.trim() || preset?.name || "";
    if (!finalName) return;
    setPending(true);
    setError("");
    try {
      await createProject({
        name: finalName,
        city: city.trim() || preset?.city || "自定义城市",
        preset_id: preset?.id,
        bbox: preset?.bbox,
        clone_default: cloneDefault,
      });
      setName("");
      setCity("");
      setPresetId("");
      setCloneDefault(false);
      if (!cloneDefault) {
        navigateToStudio("site", "intake");
      }
    } catch (cause) {
      setError(String(cause));
    } finally {
      setPending(false);
    }
  };

  const reset = async () => {
    if (!window.confirm("重置当前项目的阶段进度？")) return;
    try {
      await apiPost(
        "/api/v1/system/projects/" + encodeURIComponent(activeProjectId) + "/reset-bus",
        {},
      );
      await refreshSystemHud();
    } catch (cause) {
      setError(String(cause));
    }
  };

  const deliverables = jobs
    .filter((job) => job.output_path || job.artifact_path)
    .slice(0, 5);

  const overview = (
    <article className="mx-auto w-full max-w-[820px] space-y-7 px-6 py-8 sm:px-8">
      {/* Header & Single Prominent Primary Action */}
      <header data-tour="overview-hero" className="space-y-3">
        <div className="flex flex-wrap items-center gap-2 text-[12px] text-[var(--label-secondary)]">
          <span>{project?.city || "城市更新项目"}</span>
          <span>·</span>
          <span className="inline-flex items-center gap-1.5">
            <StatusDot status={enginesHud?.status === "ok" ? "ok" : "active"} />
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

        <div className="flex flex-wrap items-center gap-2 pt-2">
          <AppleButton variant="prominent" onClick={() => navigateToStudio(next)}>
            <span>继续作业</span>
            <ArrowRight size={14} />
          </AppleButton>
          <AppleButton
            variant="bordered"
            data-testid="overview-start-tour-btn"
            onClick={() => startTour(0)}
          >
            <Compass size={14} className="text-[var(--accent)]" />
            <span>实机分步教程</span>
          </AppleButton>
          <AppleButton
            variant="plain"
            data-testid="overview-open-guide-btn"
            onClick={() => setGuideOpen(true)}
          >
            <BookOpen size={14} className="text-[var(--label-secondary)]" />
            <span>使用说明</span>
          </AppleButton>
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
            className="h-full rounded-full bg-[var(--accent)] transition-all duration-300"
            style={{ width: `${overallPct}%` }}
          />
        </div>

        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          {studios.map((studio, index) => (
            <button
              key={studio.id}
              type="button"
              onClick={() => navigateToStudio(studio.id)}
              className="group flex items-center justify-between gap-2 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-3 py-2.5 text-left transition-colors hover:border-[var(--sep-strong)] hover:bg-[var(--surface-paper)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            >
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <span className="ud-tabular text-[10.5px] font-medium text-[var(--label-tertiary)]">
                    {String(index + 1).padStart(2, "0")}
                  </span>
                  <span className="truncate text-[13px] font-medium text-[var(--label-primary)] group-hover:text-[var(--accent)]">
                    {studio.title}
                  </span>
                </div>
                <div className="mt-0.5 text-[11px] text-[var(--label-secondary)] ud-tabular">
                  {Math.round(studio.progress * 100)}%
                </div>
              </div>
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
            </button>
          ))}
        </div>
      </section>

      {/* Core Spatial Telemetry Strip */}
      <section aria-label="空间底板指标" className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        <div className="apple-stat-tile">
          <div className="text-[11px] text-[var(--label-secondary)]">融合地块</div>
          <div className="ud-tabular mt-1 text-[18px] font-semibold text-[var(--label-primary)]">
            {fusedPlots.length.toLocaleString()}
          </div>
        </div>
        <div className="apple-stat-tile">
          <div className="text-[11px] text-[var(--label-secondary)]">路网轴线</div>
          <div className="ud-tabular mt-1 text-[18px] font-semibold text-[var(--label-primary)]">
            {spatialSyntaxSummary?.total_segments?.toLocaleString() ?? "—"}
          </div>
        </div>
        <div className="apple-stat-tile">
          <div className="text-[11px] text-[var(--label-secondary)]">本地空间引擎</div>
          <div className="ud-tabular mt-1 truncate text-[16px] font-semibold text-[var(--label-primary)]">
            {enginesHud?.duckdb_version ?? "—"}
          </div>
        </div>
        <div className="apple-stat-tile">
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
        <InspectorSection title="近期交付物">
          {deliverables.length === 0 ? (
            <p className="py-2 text-[12.5px] text-[var(--label-secondary)]">
              尚未导出文件。完成设计后可在「导则与交付」一键生成 A3 图册、CAD 图纸或 Word 导则。
            </p>
          ) : (
            deliverables.map((job) => (
              <MetricRow
                key={job.id}
                label={job.title || job.name || job.type || "交付物"}
                value={
                  <AppleButton
                    size="sm"
                    variant="plain"
                    onClick={() =>
                      void openInExplorer(job.output_path || job.artifact_path || "")
                    }
                  >
                    <FolderOpen size={13} className="text-[var(--accent)]" />
                    <span>打开位置</span>
                  </AppleButton>
                }
              />
            ))
          )}
        </InspectorSection>

        <InspectorSection
          title="模型用量统计"
          collapsible
          defaultOpen={false}
          action={
            <AppleButton size="sm" variant="plain" onClick={() => void loadMetrics()}>
              <RefreshCw size={12} />
              <span>刷新</span>
            </AppleButton>
          }
        >
          {metrics ? (
            <dl>
              <MetricRow label="当前模型" value={String(metrics.model ?? "—")} />
              <MetricRow label="调用次数" value={String(metrics.total_calls ?? 0)} />
              <MetricRow
                label="累计 Token"
                value={Number(metrics.total_tokens ?? 0).toLocaleString()}
              />
              <MetricRow
                label="平均延迟"
                value={
                  metrics.avg_latency_ms === undefined
                    ? "—"
                    : `${String(metrics.avg_latency_ms)} ms`
                }
              />
              <MetricRow label="每秒 Token" value={String(metrics.tokens_per_sec ?? "—")} />
            </dl>
          ) : (
            <p className="text-[12.5px] text-[var(--label-secondary)]">暂无调用记录</p>
          )}
        </InspectorSection>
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
            const artifact = job.output_path || job.artifact_path;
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
                      onClick={() => void openInExplorer(artifact)}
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
            <form onSubmit={updateProject} className="grid gap-2.5">
              <select
                aria-label="示范预设"
                value={presetId}
                onChange={(event) => {
                  const nextId = event.target.value;
                  setPresetId(nextId);
                  const found = presets.find((item) => item.id === nextId);
                  if (found) {
                    setName(found.name);
                    setCity(found.city);
                    setCloneDefault(Boolean(found.clone_default));
                  } else {
                    setCloneDefault(false);
                  }
                }}
                className="apple-field h-8 px-2.5"
              >
                <option value="">自定义城市 / 空白项目</option>
                {presets.map((preset) => (
                  <option key={preset.id} value={preset.id}>
                    {preset.city} · {preset.name}
                  </option>
                ))}
              </select>
              <input
                aria-label="项目名称"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="工程名称"
                className="apple-field h-8 px-2.5"
                required
              />
              <input
                aria-label="城市"
                value={city}
                onChange={(event) => setCity(event.target.value)}
                placeholder="所属城市"
                className="apple-field h-8 px-2.5"
              />
              <label className="flex cursor-pointer items-center gap-2 text-[12px] text-[var(--label-secondary)] select-none">
                <input
                  type="checkbox"
                  checked={cloneDefault}
                  onChange={(event) => setCloneDefault(event.target.checked)}
                  className="size-3.5 accent-[var(--accent)]"
                />
                <span>复制默认示范工程资料</span>
              </label>
              <AppleButton type="submit" variant="tinted" loading={pending}>
                创建并切换工程库
              </AppleButton>
            </form>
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
