import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Pause, Play, RefreshCw, Square } from "lucide-react";
import type { Project } from "./contract";
import { button, card, hint, input, insetCard, primary, row, section, statTile } from "./HarnessControls";
import type { HarnessOverlay } from "./overlay";
import { AgentSessionPane } from "./AgentSessionPane";
import { CognitionReviewPane } from "./CognitionReviewPane";
import {
  cancelOrchestratorRun,
  getCoreLedger,
  getOrchestratorRun,
  listCorePipelines,
  listCoreProviders,
  listOrchestratorRuns,
  resumeOrchestratorRun,
  startOrchestratorRun,
  type CoreLedgerResponse,
  type CorePipelineInfo,
  type CoreProvidersResponse,
  type OrchestratorRunRecord,
} from "./coreClient";
import {
  canCancelPipelineRun,
  canResumePipelineRun,
  formatCnyCost,
  formatFetchErrorMessage,
  formatHonestCount,
  formatL4Metric,
  formatTokenCount,
  isIgnorableFetchError,
  pipelineDisplayLabel,
  pipelineStatusLabel,
  PROVIDER_MODE_LABELS,
  providerModeLabel,
  solverStatusTone,
  type ProviderMode,
} from "./l4Logic";
import type { WorkstationSection } from "./workspaceState";

type OrchestratorSubView = "runs" | "ledger" | "agent" | "cognition";

const DEFAULT_PIPELINES: CorePipelineInfo[] = [
  {
    pipeline_id: "urban_renewal_full",
    title: "城市更新全流程编排",
    description: "串联 S2 定量诊断 → S4 体块推敲 → 日照/消防 → 规范校核 → 协商与交付叙述",
    steps: ["s2_diagnosis", "s4_massing", "sunlight_fire", "sp2_rules", "s5_negotiation", "s6_narrative"],
  },
  {
    pipeline_id: "parcel_massing_compliance",
    title: "地块体块与规范校核",
    description: "针对重点更新地块联动 S4 体块推敲、日照消防、三区三线、多地块肌理与规范核查",
    steps: ["s4_massing", "sunlight_fire", "three_lines", "district_fabric", "sp2_rules"],
  },
  {
    pipeline_id: "rural_village_plan",
    title: "多规合一村庄规划",
    description: "联动三区三线红线底板、四类村庄规划、规范校核与交付叙述",
    steps: ["three_lines", "rural_village", "sp2_rules", "s6_narrative"],
  },
];

const RUN_STATUS_CLASS: Record<string, string> = {
  ok: "bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] text-[var(--status-ok,#248a3d)]",
  blocked: "bg-[var(--status-err-tint,rgba(215,0,21,0.09))] text-[var(--status-err,#d70015)]",
  insufficient_data: "bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] text-[var(--status-warn,#b25000)]",
};

function RunStatusBadge({ status }: { status: string | null | undefined }) {
  const s = String(status ?? "").toLowerCase();
  const tone =
    s === "completed" || s === "succeeded" || s === "ok"
      ? "ok"
      : s === "failed" || s === "error" || s === "blocked" || s === "cancelled"
      ? "blocked"
      : "insufficient_data";
  return (
    <span className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${RUN_STATUS_CLASS[tone]}`}>
      {pipelineStatusLabel(status)}
    </span>
  );
}

interface Props {
  project: Project;
  active?: boolean;
  initialSubTab?: string;
  launchNonce?: number;
  onOverlay?: (value: HarnessOverlay | null) => void;
  onJumpSection?: (tab: WorkstationSection) => void;
}

export function OrchestratorPane({ project, active = true, initialSubTab, launchNonce, onOverlay, onJumpSection }: Props) {
  const [subView, setSubView] = useState<OrchestratorSubView>(() =>
    initialSubTab === "ledger"
      ? "ledger"
      : initialSubTab === "agent"
      ? "agent"
      : initialSubTab === "cognition"
      ? "cognition"
      : "runs",
  );
  const [visitedAgent, setVisitedAgent] = useState<boolean>(() => initialSubTab === "agent");
  const [visitedCognition, setVisitedCognition] = useState<boolean>(() => initialSubTab === "cognition");
  const [providersInfo, setProvidersInfo] = useState<CoreProvidersResponse | null>(null);
  const [pipelines, setPipelines] = useState<CorePipelineInfo[]>(DEFAULT_PIPELINES);
  const [selectedPipeline, setSelectedPipeline] = useState("urban_renewal_full");
  const [providerMode, setProviderMode] = useState<ProviderMode>("auto");
  const [pauseAfterStepStr, setPauseAfterStepStr] = useState("");
  const [allowRemoteConsent, setAllowRemoteConsent] = useState(false);
  const [publicDataConfirmed, setPublicDataConfirmed] = useState(false);

  const [runs, setRuns] = useState<OrchestratorRunRecord[]>([]);
  const [activeRun, setActiveRun] = useState<OrchestratorRunRecord | null>(null);
  const [ledger, setLedger] = useState<CoreLedgerResponse | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const activeProjectRef = useRef(project.project);
  activeProjectRef.current = project.project;
  const prevProjectRef = useRef(project.project);
  const actionCtrlRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      actionCtrlRef.current?.abort();
      actionCtrlRef.current = null;
    };
  }, []);

  // Reset all project-scoped orchestrator state cleanly on project switch
  useEffect(() => {
    activeProjectRef.current = project.project;
    if (prevProjectRef.current === project.project) return;
    prevProjectRef.current = project.project;
    actionCtrlRef.current?.abort();
    actionCtrlRef.current = null;
    setProvidersInfo(null);
    setPipelines(DEFAULT_PIPELINES);
    setSelectedPipeline("urban_renewal_full");
    setProviderMode("auto");
    setPauseAfterStepStr("");
    setAllowRemoteConsent(false);
    setPublicDataConfirmed(false);
    setRuns([]);
    setActiveRun(null);
    setLedger(null);
    setBusy("");
    setError("");
    setNotice("");
  }, [project.project]);

  useEffect(() => {
    if (initialSubTab === "ledger") setSubView("ledger");
    else if (initialSubTab === "agent") {
      setVisitedAgent(true);
      setSubView("agent");
    } else if (initialSubTab === "cognition") {
      setVisitedCognition(true);
      setSubView("cognition");
    } else if (initialSubTab === "runs") setSubView("runs");
  }, [initialSubTab, launchNonce]);

  const refreshAll = useCallback(
    async (signal?: AbortSignal) => {
      const reqProjectId = project.project;
      const [provOutcome, pipeOutcome, runsOutcome, ledgerOutcome] = await Promise.allSettled([
        listCoreProviders(reqProjectId, signal),
        listCorePipelines(reqProjectId, signal),
        listOrchestratorRuns(reqProjectId, 20, signal),
        getCoreLedger(reqProjectId, 30, 30, signal),
      ]);
      if (signal?.aborted || activeProjectRef.current !== reqProjectId) return;

      const loadErrors: string[] = [];

      if (provOutcome.status === "fulfilled") {
        if (provOutcome.value) setProvidersInfo(provOutcome.value);
      } else if (!isIgnorableFetchError(provOutcome.reason, signal)) {
        loadErrors.push(formatFetchErrorMessage(provOutcome.reason, "读取模型通道失败"));
      }

      if (pipeOutcome.status === "fulfilled") {
        if (Array.isArray(pipeOutcome.value?.pipelines) && pipeOutcome.value.pipelines.length > 0) {
          setPipelines(pipeOutcome.value.pipelines);
        }
      } else if (!isIgnorableFetchError(pipeOutcome.reason, signal)) {
        loadErrors.push(formatFetchErrorMessage(pipeOutcome.reason, "读取编排流水线失败"));
      }

      if (runsOutcome.status === "fulfilled") {
        if (Array.isArray(runsOutcome.value?.items)) {
          const items = runsOutcome.value.items;
          setRuns(items);
          if (items.length > 0) {
            setActiveRun((cur) => {
              if (!cur) return items[0];
              const match = items.find((r) => r.run_id === cur.run_id);
              return match ? { ...cur, ...match, trace_events: cur.trace_events } : cur;
            });
          }
        }
      } else if (!isIgnorableFetchError(runsOutcome.reason, signal)) {
        loadErrors.push(formatFetchErrorMessage(runsOutcome.reason, "读取编排运行记录失败"));
      }

      if (ledgerOutcome.status === "fulfilled") {
        if (ledgerOutcome.value) setLedger(ledgerOutcome.value);
      } else if (!isIgnorableFetchError(ledgerOutcome.reason, signal)) {
        loadErrors.push(formatFetchErrorMessage(ledgerOutcome.reason, "读取费用台账失败"));
      }

      if (loadErrors.length > 0) {
        setError(loadErrors.join("；"));
      }
    },
    [project.project],
  );

  useEffect(() => {
    if (!active) return;
    const ctrl = new AbortController();
    void refreshAll(ctrl.signal);
    return () => ctrl.abort();
  }, [active, refreshAll]);

  const currentPipelineMeta = useMemo(
    () => pipelines.find((p) => p.pipeline_id === selectedPipeline) ?? pipelines[0],
    [pipelines, selectedPipeline],
  );

  const handleStartRun = async (forcePauseStep?: number | null) => {
    const reqProjectId = activeProjectRef.current;
    actionCtrlRef.current?.abort();
    const ctrl = new AbortController();
    actionCtrlRef.current = ctrl;
    setBusy("正在启动多技能规划编排");
    setError("");
    setNotice("");
    try {
      const parsedPause =
        forcePauseStep !== undefined
          ? forcePauseStep
          : pauseAfterStepStr.trim() !== "" && Number.isFinite(Number(pauseAfterStepStr))
          ? Math.max(0, Math.floor(Number(pauseAfterStepStr)))
          : null;

      const created = await startOrchestratorRun(
        {
          project_id: reqProjectId,
          pipeline_id: selectedPipeline,
          provider_mode: providerMode,
          pause_after_step: parsedPause,
          allow_remote_summary: allowRemoteConsent,
          public_data_confirmed: publicDataConfirmed,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setActiveRun(created);
      setNotice(
        created.status === "paused"
          ? `已在检查点暂停（运行 ${created.run_id.slice(0, 12)}，已完成 ${created.step_index}/${created.total_steps} 步），核验后可继续执行。`
          : `编排运行已更新：${pipelineStatusLabel(created.status)}（${created.run_id.slice(0, 12)}）。`,
      );
      await refreshAll(ctrl.signal);
    } catch (e) {
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "启动规划编排失败");
    } finally {
      if (actionCtrlRef.current === ctrl) {
        actionCtrlRef.current = null;
        setBusy("");
      }
    }
  };

  const handleResumeRun = async (runId: string) => {
    const reqProjectId = activeProjectRef.current;
    actionCtrlRef.current?.abort();
    const ctrl = new AbortController();
    actionCtrlRef.current = ctrl;
    setBusy("正在从持久化检查点恢复运行");
    setError("");
    setNotice("");
    try {
      const resumed = await resumeOrchestratorRun(
        runId,
        {
          project_id: reqProjectId,
          pause_after_step: null,
          provider_mode: providerMode,
          allow_remote_summary: allowRemoteConsent,
          public_data_confirmed: publicDataConfirmed,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setActiveRun(resumed);
      setNotice(`已从检查点恢复运行（${pipelineStatusLabel(resumed.status)}）。`);
      await refreshAll(ctrl.signal);
    } catch (e) {
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "恢复编排运行失败");
    } finally {
      if (actionCtrlRef.current === ctrl) {
        actionCtrlRef.current = null;
        setBusy("");
      }
    }
  };

  const handleCancelRun = async (runId: string) => {
    const reqProjectId = activeProjectRef.current;
    actionCtrlRef.current?.abort();
    const ctrl = new AbortController();
    actionCtrlRef.current = ctrl;
    setBusy("正在取消编排任务");
    setError("");
    setNotice("");
    try {
      const cancelled = await cancelOrchestratorRun(runId, reqProjectId, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setActiveRun(cancelled);
      setNotice(`已取消编排运行 ${runId.slice(0, 12)}。`);
      await refreshAll(ctrl.signal);
    } catch (e) {
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "取消编排任务失败");
    } finally {
      if (actionCtrlRef.current === ctrl) {
        actionCtrlRef.current = null;
        setBusy("");
      }
    }
  };

  const handleInspectRun = async (runId: string) => {
    const reqProjectId = activeProjectRef.current;
    actionCtrlRef.current?.abort();
    const ctrl = new AbortController();
    actionCtrlRef.current = ctrl;
    setBusy("正在读取检查点与追踪详情");
    setError("");
    try {
      const detail = await getOrchestratorRun(runId, reqProjectId, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setActiveRun(detail);
    } catch (e) {
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "读取运行详情失败");
    } finally {
      if (actionCtrlRef.current === ctrl) {
        actionCtrlRef.current = null;
        setBusy("");
      }
    }
  };

  const activeSteps = activeRun?.steps ?? [];
  const activeEvents = activeRun?.trace_events ?? [];
  const allowedCourseModes = providersInfo?.allowed_ai_modes ?? [];
  const recentCalls = ledger?.recent_calls ?? [];
  const recentEvents = ledger?.recent_events ?? [];
  const skillEntries = ledger?.by_skill ? Object.entries(ledger.by_skill) : [];

  return (
    <div className="space-y-3" data-testid="orchestrator-pane">
      {/* Header summary & provider availability */}
      <div className={insetCard}>
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <span className="text-[11.5px] font-semibold text-[var(--label-primary,#1d1d1f)]">
            多技能规划智能体编排 · 持久化检查点
          </span>
          <button
            type="button"
            aria-label="刷新编排与费用台账"
            className={button + " !min-h-6 !px-2 text-[11px]"}
            disabled={!!busy}
            onClick={() => void refreshAll()}
          >
            <RefreshCw size={12} /> 刷新
          </button>
        </div>
        {providersInfo?.providers && providersInfo.providers.length > 0 && (
          <div className="flex flex-wrap gap-1" aria-label="可用模型通道">
            {providersInfo.providers.map((prov) => {
              const ready = prov.configured && prov.allowed_by_course_policy;
              return (
                <span
                  key={prov.provider}
                  className={ready ? "apple-badge-accent" : "apple-badge-neutral"}
                  title={prov.model ? `模型：${prov.model}` : undefined}
                >
                  {prov.label || providerModeLabel(prov.provider)} · {ready ? "就绪" : prov.allowed_by_course_policy ? "未配置" : "策略限制"}
                </span>
              );
            })}
          </div>
        )}
        {providersInfo?.auto_resolved_provider && (
          <p className={hint}>当前自动路由通道：{providerModeLabel(providersInfo.auto_resolved_provider)}</p>
        )}
        {providersInfo?.auto_blocked_reason && (
          <p className="text-[11px] text-[var(--status-warn,#b25000)]">自动路由提示：{providersInfo.auto_blocked_reason}</p>
        )}
        {allowedCourseModes.length > 0 && (
          <p className={hint}>课程模型策略：{allowedCourseModes.join(" / ")}</p>
        )}
      </div>

      <div
        role="group"
        aria-label="编排总控视图"
        className="grid grid-cols-2 gap-0.5 rounded-[9px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-secondary,#efeff4)] p-0.5"
      >
        {(
          [
            ["runs", "流水线编排与追踪", "orchestrator-runs-tab"],
            ["ledger", "Token 与费用台账", "orchestrator-ledger-tab"],
            ["agent", "自主规划 Agent", "orchestrator-agent-view"],
            ["cognition", "多工种会审与评测", "orchestrator-l6-cognition-view"],
          ] as Array<[OrchestratorSubView, string, string]>
        ).map(([id, title, testId]) => (
          <button
            key={id}
            type="button"
            data-testid={testId}
            aria-pressed={subView === id}
            className="rounded-[7px] px-1.5 py-1.5 text-[11px] font-medium text-[var(--label-secondary,#6e6e73)] transition-colors duration-150 aria-pressed:bg-[var(--surface-paper,#ffffff)] aria-pressed:text-[var(--accent,#0071e3)] aria-pressed:shadow-2xs"
            onClick={() => {
              if (id === "agent") setVisitedAgent(true);
              if (id === "cognition") setVisitedCognition(true);
              setSubView(id);
            }}
          >
            {title}
          </button>
        ))}
      </div>

      {busy && <p className="text-xs font-medium text-[var(--accent,#0071e3)]" role="status">{busy}…</p>}
      {notice && !error && <p className="rounded-[var(--radius-control,7px)] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2.5 py-1.5 text-[11px] font-medium text-[var(--status-ok,#248a3d)]" role="status">{notice}</p>}
      {error && <p className="rounded-[var(--radius-control,7px)] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2.5 py-1.5 text-[11px] text-[var(--status-err,#d70015)]" role="alert">{error}</p>}

      {subView === "runs" && (
        <div className="space-y-3" data-testid="orchestrator-runs-view">
          {/* Pipeline launch card */}
          <div className={card}>
            <label className="block space-y-1">
              <span className={hint}>规划编排流水线</span>
              <select
                aria-label="选择编排流水线"
                className={input}
                value={selectedPipeline}
                onChange={(e) => setSelectedPipeline(e.currentTarget.value)}
              >
                {pipelines.map((p) => (
                  <option key={p.pipeline_id} value={p.pipeline_id}>
                    {pipelineDisplayLabel(p.pipeline_id, p.title)}
                  </option>
                ))}
              </select>
            </label>
            {currentPipelineMeta?.description && <p className={hint}>{currentPipelineMeta.description}</p>}
            {currentPipelineMeta?.steps?.length > 0 && (
              <div className="flex flex-wrap gap-1">
                {currentPipelineMeta.steps.map((s, idx) => {
                  const detail = currentPipelineMeta.step_details?.find((d) => d.skill_id === s);
                  return (
                    <span key={`${s}-${idx}`} className="apple-badge-neutral">
                      {idx + 1}. {detail?.title || s}
                    </span>
                  );
                })}
              </div>
            )}

            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className={hint}>模型路由模式</span>
                <select
                  aria-label="选择模型路由模式"
                  className={input}
                  value={providerMode}
                  onChange={(e) => setProviderMode(e.currentTarget.value as ProviderMode)}
                >
                  {(Object.keys(PROVIDER_MODE_LABELS) as ProviderMode[]).map((m) => (
                    <option key={m} value={m}>{PROVIDER_MODE_LABELS[m]}</option>
                  ))}
                </select>
              </label>
              <label className="space-y-1">
                <span className={hint}>检查点暂停步数（留空全跑）</span>
                <input
                  type="number"
                  min={0}
                  max={Math.max(1, currentPipelineMeta?.steps?.length ?? 6)}
                  aria-label="检查点暂停步号"
                  placeholder="例：1（执行1步后暂停）"
                  className={input}
                  value={pauseAfterStepStr}
                  onChange={(e) => setPauseAfterStepStr(e.currentTarget.value)}
                />
              </label>
            </div>

            {providerMode !== "ollama_local" && (
              <div className="space-y-1 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
                <label className="flex items-center gap-2 text-[11px]">
                  <input
                    type="checkbox"
                    aria-label="允许远程模型生成摘要"
                    checked={allowRemoteConsent}
                    onChange={(e) => setAllowRemoteConsent(e.currentTarget.checked)}
                  />
                  授权远程模型参与总结（仅发送脱敏摘要，不含坐标）
                </label>
                <label className="flex items-center gap-2 text-[11px]">
                  <input
                    type="checkbox"
                    aria-label="确认当前工程为非涉密公开数据"
                    checked={publicDataConfirmed}
                    onChange={(e) => setPublicDataConfirmed(e.currentTarget.checked)}
                  />
                  已核实当前工程为非涉密公开教学/研究数据
                </label>
              </div>
            )}

            <div className={row}>
              <button
                type="button"
                aria-label="启动规划编排"
                className={primary + " flex-1"}
                disabled={!!busy}
                onClick={() => void handleStartRun()}
              >
                <Play size={13} /> 启动规划编排
              </button>
              <button
                type="button"
                aria-label="首步检查点运行"
                className={button}
                disabled={!!busy}
                title="执行第 1 步后在 DuckDB 检查点暂停，便于人工复核后继续"
                onClick={() => void handleStartRun(1)}
              >
                <Pause size={13} /> 检查点暂停跑
              </button>
            </div>
          </div>

          {/* Active run checkpoint & step timeline */}
          {activeRun && (
            <div className={card} data-testid="orchestrator-active-run">
              <div className="flex items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="truncate text-xs font-semibold">
                    {pipelineDisplayLabel(activeRun.pipeline_id, activeRun.title || undefined)} · {activeRun.run_id.slice(0, 12)}
                  </div>
                  <div className={hint + " tabular-nums"}>
                    通道：{providerModeLabel(activeRun.provider_mode)} · 步进 {activeRun.step_index}/{activeRun.total_steps}
                    {activeRun.overall_verdict ? ` · 结论 ${pipelineStatusLabel(activeRun.overall_verdict)}` : ""}
                  </div>
                </div>
                <RunStatusBadge status={activeRun.status} />
              </div>

              {activeRun.stale && (
                <p role="alert" className="rounded-[8px] bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] px-2 py-1.5 text-[11px] font-medium text-[var(--status-warn,#b25000)]">
                  现场证据修订已更新（{activeRun.stale_reasons?.join("、") || "FIELD_EVIDENCE_UPDATED"}），建议重新运行以保持结果一致。
                </p>
              )}

              {activeRun.error_message && (
                <p role="alert" className="rounded-[8px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-1.5 text-[11px] text-[var(--status-err,#d70015)]">
                  {activeRun.error_code ? `[${activeRun.error_code}] ` : ""}{activeRun.error_message}
                </p>
              )}

              <div className={row}>
                {canResumePipelineRun(activeRun.status) && (
                  <button
                    type="button"
                    aria-label="从检查点继续执行"
                    className={primary + " flex-1"}
                    disabled={!!busy}
                    onClick={() => void handleResumeRun(activeRun.run_id)}
                  >
                    <Play size={13} /> 从检查点继续执行
                  </button>
                )}
                {canCancelPipelineRun(activeRun.status) && (
                  <button
                    type="button"
                    aria-label="取消当前编排"
                    className={button + " text-[var(--status-err,#d70015)]"}
                    disabled={!!busy}
                    onClick={() => void handleCancelRun(activeRun.run_id)}
                  >
                    <Square size={12} /> 取消任务
                  </button>
                )}
                <button
                  type="button"
                  aria-label="查看当前运行最新详情"
                  className={button}
                  disabled={!!busy}
                  onClick={() => void handleInspectRun(activeRun.run_id)}
                >
                  <RefreshCw size={12} /> 同步状态
                </button>
              </div>

              {/* Step-by-step trace timeline */}
              {activeSteps.length > 0 && (
                <ol className="space-y-1.5" aria-label="编排步骤时间线" data-testid="orchestrator-step-timeline">
                  {activeSteps.map((step) => {
                    const tone = solverStatusTone(
                      step.status === "completed" || step.status === "ok"
                        ? "ok"
                        : step.status === "failed" || step.status === "blocked" || step.status === "cancelled"
                        ? "blocked"
                        : "insufficient_data",
                    );
                    return (
                      <li
                        key={`${step.step_index}-${step.skill_id}`}
                        className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2.5 py-1.5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium tabular-nums">
                            #{step.step_index + 1} · {step.title || step.skill_id}
                          </span>
                          <span className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-semibold ${RUN_STATUS_CLASS[tone]}`}>
                            {pipelineStatusLabel(step.status)}
                          </span>
                        </div>
                        <div className={hint + " tabular-nums"}>
                          耗时 {formatL4Metric(step.duration_ms, " ms", 0, "—")}
                          {step.reason_code ? ` · ${step.reason_code}` : ""}
                          {step.artifact_ref ? ` · 产物 ${step.artifact_ref}` : ""}
                        </div>
                      </li>
                    );
                  })}
                </ol>
              )}

              {activeEvents.length > 0 && (
                <details className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
                  <summary className="cursor-pointer text-[11px] font-medium">结构化追踪事件（{activeEvents.length}）</summary>
                  <ul className="mt-1.5 space-y-1 text-[10.5px] text-[var(--label-secondary,#6e6e73)]">
                    {activeEvents.slice(0, 12).map((ev, idx) => (
                      <li key={ev.event_id || idx} className="tabular-nums">
                        [{ev.event_type}] {ev.step_id || "orchestrator"}
                        {ev.duration_ms != null ? ` (${Math.round(ev.duration_ms)}ms)` : ""}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </div>
          )}

          {/* Historical durable runs */}
          <div className={section}>
            <div className="flex items-center justify-between">
              <b className="text-xs">历史持久化编排记录（{runs.length}）</b>
              {onJumpSection && (
                <button
                  type="button"
                  aria-label="前往法定专业求解器"
                  className={button + " !min-h-6 !px-2 text-[11px]"}
                  onClick={() => onJumpSection("solvers")}
                >
                  打开专业求解器 →
                </button>
              )}
            </div>
            {runs.length === 0 ? (
              <p className={hint}>当前工程暂无编排运行记录，点击上方「启动规划编排」即可建立可断点续跑的持久化任务。</p>
            ) : (
              <ul className="space-y-1.5" data-testid="orchestrator-runs-list">
                {runs.map((r) => (
                  <li key={r.run_id} className="flex items-center justify-between gap-2 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] px-2.5 py-1.5">
                    <button
                      type="button"
                      className="min-w-0 flex-1 text-left"
                      onClick={() => void handleInspectRun(r.run_id)}
                    >
                      <div className="truncate font-medium">{pipelineDisplayLabel(r.pipeline_id, r.title || undefined)}</div>
                      <div className={hint + " tabular-nums"}>
                        {r.run_id.slice(0, 12)} · {providerModeLabel(r.provider_mode)} · {r.step_index}/{r.total_steps}
                        {r.stale ? " · 已过期" : ""}
                      </div>
                    </button>
                    <RunStatusBadge status={r.status} />
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}

      {/* Token & CNY Cost Ledger View */}
      {subView === "ledger" && (
        <div className="space-y-3" data-testid="orchestrator-ledger-view">
          <div className={card}>
            <div className="flex items-center justify-between">
              <b className="text-xs">AI 推演 Token 与人民币费用台账</b>
              <span className="apple-badge-neutral">透明计费</span>
            </div>
            <dl className="grid grid-cols-3 gap-1.5 tabular-nums">
              <div className={statTile}>
                <dt className={hint}>调用次数</dt>
                <dd className="font-semibold">{formatTokenCount(ledger?.total_calls, "数据不足")}</dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>累计 Token</dt>
                <dd className="font-semibold">{formatTokenCount(ledger?.total_tokens, "数据不足")}</dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>估算费用 (CNY)</dt>
                <dd className="font-semibold text-[var(--accent,#0071e3)]">{formatCnyCost(ledger?.total_estimated_cost_cny)}</dd>
              </div>
            </dl>
            {ledger?.avg_latency_ms != null && (
              <p className={hint + " tabular-nums"}>
                平均响应耗时 {formatL4Metric(ledger.avg_latency_ms, " ms", 0)} · 成功{" "}
                {formatHonestCount(ledger.ok_calls, "", undefined, "—")} / 异常{" "}
                {formatHonestCount(ledger.error_calls, "", undefined, "—")}
              </p>
            )}
          </div>

          {skillEntries.length > 0 && (
            <div className={card}>
              <b className="text-xs">按技能统计</b>
              <ul className="space-y-1 text-[11px] tabular-nums">
                {skillEntries.map(([skillId, rowStats]) => (
                  <li key={skillId} className="flex items-center justify-between rounded-[7px] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1">
                    <span className="font-medium">{skillId}（{rowStats.calls} 次）</span>
                    <span className="text-[var(--label-secondary,#6e6e73)]">
                      {formatTokenCount(rowStats.total_tokens)} tok · {formatCnyCost(rowStats.estimated_cost_cny)}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div className={card}>
            <b className="text-xs">近期模型调用与耗时明细（{recentCalls.length}）</b>
            {recentCalls.length === 0 ? (
              <p className={hint}>当前工程尚未产生模型调用计费记录。</p>
            ) : (
              <ul className="space-y-1.5" data-testid="orchestrator-ledger-entries">
                {recentCalls.map((entry) => (
                  <li key={entry.call_id} className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2.5 py-1.5 tabular-nums">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium">{entry.skill_id} · {entry.model}</span>
                      <span className="font-semibold text-[var(--accent,#0071e3)]">{formatCnyCost(entry.estimated_cost_cny)}</span>
                    </div>
                    <div className={hint}>
                      {providerModeLabel(entry.provider)} · {formatTokenCount(entry.total_tokens)} tok · {formatL4Metric(entry.latency_ms, "ms", 0, "—")} · {entry.status}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {recentEvents.length > 0 && (
            <details className={card}>
              <summary className="cursor-pointer text-xs font-semibold">近期编排追踪跨度（{recentEvents.length}）</summary>
              <ul className="mt-1.5 space-y-1 text-[10.5px] text-[var(--label-secondary,#6e6e73)] tabular-nums">
                {recentEvents.slice(0, 15).map((ev, idx) => (
                  <li key={ev.event_id || idx}>
                    [{ev.event_type}] {ev.step_id || ev.run_id.slice(0, 8)}
                    {ev.duration_ms != null ? ` (${Math.round(ev.duration_ms)}ms)` : ""}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      )}
      {visitedAgent && (
        <div
          className={subView === "agent" ? "block" : "hidden"}
          aria-hidden={subView !== "agent"}
          data-testid="orchestrator-agent-panel"
        >
          <AgentSessionPane
            project={project}
            active={active && subView === "agent"}
            onOverlay={onOverlay}
          />
        </div>
      )}
      {visitedCognition && (
        <div
          className={subView === "cognition" ? "block" : "hidden"}
          aria-hidden={subView !== "cognition"}
          data-testid="orchestrator-l6-cognition-panel"
        >
          <CognitionReviewPane
            project={project}
            active={active && subView === "cognition"}
            onOverlay={onOverlay}
          />
        </div>
      )}
    </div>
  );
}
