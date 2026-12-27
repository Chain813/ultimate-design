import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Bot,
  Check,
  ChevronRight,
  Eye,
  Layers,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Send,
  ShieldAlert,
  Square,
  X,
} from "lucide-react";
import type { Project } from "./contract";
import { button, card, hint, input, insetCard, primary, row } from "./HarnessControls";
import { formatFetchErrorMessage, isIgnorableFetchError } from "./l4Logic";
import type { HarnessOverlay } from "./overlay";
import {
  approveAgentCall,
  cancelAgentSession,
  createAgentSession,
  getAgentSession,
  getAgentToolCatalog,
  listAgentSessions,
  streamAgentTurn,
  type AgentCatalogResponse,
  type AgentSessionDetail,
  type AgentSessionSummary,
} from "./agentClient";
import {
  AGENT_ENHANCER_KEYS,
  AGENT_ENHANCER_LABELS,
  AGENT_MODE_OPTIONS,
  AGENT_PERMISSION_OPTIONS,
  AGENT_PROVIDER_OPTIONS,
  DEFAULT_AGENT_MODEL,
  agentStatusMeta,
  appendUserGoalToState,
  countLoadedTools,
  createInitialAgentStreamState,
  defaultModelForProvider,
  formatAgentCostMeter,
  getAgentNoticeBanner,
  guardDecisionLabel,
  hydrateAgentStreamStateFromSession,
  modelsForProvider,
  packDisplayName,
  reduceAgentStreamEvent,
  riskBadgeMeta,
  supportsVisionModel,
  type AgentMode,
  type AgentPermissionPreset,
  type AgentProviderMode,
  type AgentStatusTone,
  type AgentStreamState,
} from "./agentLogic";

const TONE_CLASS: Record<AgentStatusTone, string> = {
  neutral:
    "bg-[var(--surface-secondary,#efeff4)] text-[var(--label-secondary,#6e6e73)]",
  accent:
    "bg-[var(--accent-tint,rgba(0,113,227,0.10))] text-[var(--accent,#0071e3)]",
  ok: "bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] text-[var(--status-ok,#248a3d)]",
  warn: "bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] text-[var(--status-warn,#b25000)]",
  err: "bg-[var(--status-err-tint,rgba(215,0,21,0.09))] text-[var(--status-err,#d70015)]",
};

function StatusChip({ status, label }: { status?: string | null; label?: string }) {
  const meta = agentStatusMeta(status);
  return (
    <span
      className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${TONE_CLASS[meta.tone]}`}
    >
      {label ?? meta.label}
    </span>
  );
}

function RiskBadge({ risk }: { risk?: string | null }) {
  const meta = riskBadgeMeta(risk);
  return (
    <span
      title={meta.hint}
      className={`inline-flex shrink-0 items-center rounded-full px-1.5 py-0.5 text-[10px] font-semibold ${TONE_CLASS[meta.tone]}`}
    >
      {meta.label}
    </span>
  );
}

function unwrapSessionDetail(raw: unknown): AgentSessionDetail | null {
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Record<string, unknown>;
  if (obj.session && typeof obj.session === "object") {
    return obj.session as AgentSessionDetail;
  }
  if (typeof obj.session_id === "string") {
    return obj as unknown as AgentSessionDetail;
  }
  return null;
}

function enhancerAvailable(
  value: boolean | { available?: boolean; version?: string | null } | undefined,
): boolean {
  if (typeof value === "boolean") return value;
  if (value && typeof value === "object") return Boolean(value.available);
  return false;
}

export interface AgentSessionPaneProps {
  project: Project;
  active?: boolean;
  compact?: boolean;
  onOverlay?: (value: HarnessOverlay | null) => void;
  onOpenFullWorkspace?: () => void;
}

export function AgentSessionPane({
  project,
  active = true,
  compact = false,
  onOverlay,
  onOpenFullWorkspace,
}: AgentSessionPaneProps) {
  const [catalog, setCatalog] = useState<AgentCatalogResponse | null>(null);
  const [sessions, setSessions] = useState<AgentSessionSummary[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [streamState, setStreamState] = useState<AgentStreamState>(
    createInitialAgentStreamState,
  );

  // New-session / active-session configuration
  const [mode, setMode] = useState<AgentMode>("parcel_massing");
  const [permissionPreset, setPermissionPreset] =
    useState<AgentPermissionPreset>("balanced");
  const [providerMode, setProviderMode] = useState<AgentProviderMode>("auto");
  const [model, setModel] = useState<string>(DEFAULT_AGENT_MODEL);
  const [customModel, setCustomModel] = useState<string>("");
  const [enableVisionInspect, setEnableVisionInspect] = useState<boolean>(true);
  const [softBudgetStr, setSoftBudgetStr] = useState<string>("");
  const [allowRemoteConsent, setAllowRemoteConsent] = useState<boolean>(false);
  const [publicDataConfirmed, setPublicDataConfirmed] = useState<boolean>(false);

  const [goalInput, setGoalInput] = useState<string>("");
  const [busy, setBusy] = useState<string>("");
  const [streaming, setStreaming] = useState<boolean>(false);
  const [error, setError] = useState<string>("");
  const [configOpen, setConfigOpen] = useState<boolean>(!compact);

  const streamAbortRef = useRef<AbortController | null>(null);
  const timelineEndRef = useRef<HTMLDivElement | null>(null);
  const pushedOverlayRef = useRef<boolean>(false);
  const catalogLoadedForRef = useRef<string>("");
  const activeProjectRef = useRef(project.project);
  activeProjectRef.current = project.project;

  const activeModelValue =
    providerMode === "custom_openai" ? customModel.trim() : model;
  const visionSupported = supportsVisionModel(providerMode, activeModelValue);
  const providerModels = useMemo(
    () => modelsForProvider(providerMode),
    [providerMode],
  );

  // Cleanup active stream on unmount
  useEffect(() => {
    return () => {
      streamAbortRef.current?.abort();
      streamAbortRef.current = null;
    };
  }, []);

  // Push overlay GeoJSON to SpatialMap3D when active & available
  useEffect(() => {
    if (!onOverlay) return;
    if (!active) return;
    if (streamState.overlayGeoJson && streamState.overlayGeoJson.features.length > 0) {
      pushedOverlayRef.current = true;
      onOverlay({
        data: streamState.overlayGeoJson,
        selected: "",
        pick: () => {},
      });
    } else if (pushedOverlayRef.current) {
      pushedOverlayRef.current = false;
      onOverlay(null);
    }
  }, [active, onOverlay, streamState.overlayGeoJson]);

  const refreshCatalogAndSessions = useCallback(
    async (signal?: AbortSignal) => {
      const reqProjectId = project.project;
      const [catOutcome, sessOutcome] = await Promise.allSettled([
        getAgentToolCatalog(reqProjectId, signal),
        listAgentSessions(reqProjectId, 20, signal),
      ]);
      if (signal?.aborted || activeProjectRef.current !== reqProjectId) return;
      const loadErrors: string[] = [];
      if (catOutcome.status === "fulfilled") {
        setCatalog(catOutcome.value);
        catalogLoadedForRef.current = reqProjectId;
      } else if (!isIgnorableFetchError(catOutcome.reason, signal)) {
        loadErrors.push(formatFetchErrorMessage(catOutcome.reason, "未能读取自主规划工具目录"));
      }
      if (sessOutcome.status === "fulfilled") {
        setSessions(sessOutcome.value);
      } else if (isIgnorableFetchError(sessOutcome.reason, signal)) {
        if (!(sessOutcome.reason instanceof DOMException && sessOutcome.reason.name === "AbortError")) {
          setSessions([]);
        }
      } else {
        loadErrors.push(formatFetchErrorMessage(sessOutcome.reason, "读取自主规划会话列表失败"));
      }
      if (loadErrors.length > 0) {
        setError(loadErrors.join("；"));
      }
    },
    [project.project],
  );

  // Strictly lazy: zero /agent requests until this pane is explicitly active
  useEffect(() => {
    if (!active) return;
    const ctrl = new AbortController();
    void refreshCatalogAndSessions(ctrl.signal);
    return () => ctrl.abort();
  }, [active, refreshCatalogAndSessions]);

  useEffect(() => {
    if (active && streamState.timeline.length > 0) {
      timelineEndRef.current?.scrollIntoView({ block: "nearest" });
    }
  }, [active, streamState.timeline.length, streaming]);

  const handleProviderChange = (nextProvider: AgentProviderMode) => {
    setProviderMode(nextProvider);
    const nextDefault = defaultModelForProvider(nextProvider);
    setModel(nextDefault);
    setEnableVisionInspect(supportsVisionModel(nextProvider, nextDefault));
  };

  const handleModelChange = (nextModel: string) => {
    setModel(nextModel);
    if (!supportsVisionModel(providerMode, nextModel)) {
      setEnableVisionInspect(false);
    }
  };

  const handleNewSession = () => {
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    setStreaming(false);
    setSessionId(null);
    setError("");
    setStreamState(createInitialAgentStreamState());
    if (onOverlay && pushedOverlayRef.current) {
      pushedOverlayRef.current = false;
      onOverlay(null);
    }
  };

  const handleSelectSession = async (targetId: string) => {
    if (!targetId) {
      handleNewSession();
      return;
    }
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    setStreaming(false);
    setBusy("正在载入会话记录");
    setError("");
    try {
      const detail = await getAgentSession(targetId, project.project);
      setSessionId(detail.session_id);
      setStreamState(hydrateAgentStreamStateFromSession(detail));
    } catch (e) {
      setError(e instanceof Error ? e.message : "载入会话详情失败");
    } finally {
      setBusy("");
    }
  };

  const ensureSession = async (goalTitle?: string): Promise<string> => {
    if (sessionId) return sessionId;
    const parsedBudget =
      softBudgetStr.trim() !== "" && Number.isFinite(Number(softBudgetStr))
        ? Math.max(0.01, Number(softBudgetStr))
        : null;
    const created = await createAgentSession({
      project_id: project.project,
      title: goalTitle ? goalTitle.slice(0, 48) : undefined,
      mode,
      permission_preset: permissionPreset,
      provider_mode: providerMode,
      model: activeModelValue || null,
      enable_vision_inspect: visionSupported ? enableVisionInspect : false,
      max_turns: 50,
      soft_budget_cny: parsedBudget,
      allow_remote_summary: allowRemoteConsent,
      public_data_confirmed: publicDataConfirmed,
    });
    const detail = unwrapSessionDetail(created) ?? created;
    setSessionId(detail.session_id);
    setStreamState((prev) => ({
      ...prev,
      loadedPacks:
        Array.isArray(detail.loaded_packs) && detail.loaded_packs.length > 0
          ? detail.loaded_packs
          : prev.loadedPacks,
      status: detail.status || prev.status,
    }));
    setSessions((prev) => [
      detail,
      ...prev.filter((s) => s.session_id !== detail.session_id),
    ]);
    return detail.session_id;
  };

  const startTurnStream = useCallback(
    (
      targetSessionId: string,
      payload: { message?: string; continue_from_pause?: boolean },
    ) => {
      streamAbortRef.current?.abort();
      setStreaming(true);
      setError("");
      streamAbortRef.current = streamAgentTurn(targetSessionId, {
        project_id: project.project,
        ...payload,
      }, {
        onEvent: (ev) => {
          setStreamState((prev) => reduceAgentStreamEvent(prev, ev));
        },
        onDone: () => {
          streamAbortRef.current = null;
          setStreaming(false);
          setStreamState((prev) => {
            if (prev.status === "running") {
              return { ...prev, status: "completed", activeAssistantId: null };
            }
            return prev;
          });
        },
        onError: (err) => {
          streamAbortRef.current = null;
          setStreaming(false);
          setError(err.message);
        },
      });
    },
    [project.project],
  );

  const handleSubmitGoal = async () => {
    const goal = goalInput.trim();
    if (!goal || streaming || busy) return;
    setBusy("正在初始化智能体会话");
    setError("");
    setGoalInput("");
    try {
      const sid = await ensureSession(goal);
      setStreamState((prev) => appendUserGoalToState(prev, goal));
      setBusy("");
      startTurnStream(sid, { message: goal });
    } catch (e) {
      setGoalInput(goal);
      setError(e instanceof Error ? e.message : "启动自主规划任务失败");
      setBusy("");
    }
  };

  const handleContinueFromPause = async () => {
    if (!sessionId || streaming || busy) return;
    setStreamState((prev) => ({ ...prev, status: "running", softPauseMessage: null }));
    startTurnStream(sessionId, { continue_from_pause: true });
  };

  const handleApproveDecision = async (
    approvalId: string,
    decision: "approve" | "deny",
  ) => {
    if (!sessionId || busy) return;
    setBusy(decision === "approve" ? "正在执行已批准工具" : "正在提交拒绝决定");
    setError("");
    try {
      const res = await approveAgentCall(sessionId, {
        project_id: project.project,
        approval_id: approvalId,
        decision,
        resume: true,
      });
      const detail = unwrapSessionDetail(res);
      if (detail) {
        setStreamState(hydrateAgentStreamStateFromSession(detail));
      } else {
        setStreamState((prev) => ({
          ...prev,
          status: decision === "approve" ? "running" : prev.status,
          approvals: {
            ...prev.approvals,
            [approvalId]: {
              ...prev.approvals[approvalId],
              status: decision === "approve" ? "approved" : "denied",
            },
          },
        }));
      }
      await refreshCatalogAndSessions();
    } catch (e) {
      setError(e instanceof Error ? e.message : "提交审批决定失败");
    } finally {
      setBusy("");
    }
  };

  const handleCancel = async () => {
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    setStreaming(false);
    if (!sessionId) return;
    try {
      await cancelAgentSession(sessionId, project.project);
      setStreamState((prev) => ({
        ...prev,
        status: "cancelled",
        activeAssistantId: null,
      }));
    } catch (e) {
      setError(e instanceof Error ? e.message : "停止会话失败");
    }
  };

  const catalogPacks = catalog?.packs ?? [];
  const toolCounts = useMemo(
    () =>
      countLoadedTools(
        catalogPacks,
        streamState.loadedPacks,
        catalog?.total_tools,
      ),
    [catalogPacks, catalog?.total_tools, streamState.loadedPacks],
  );
  const parsedSoftBudget =
    softBudgetStr.trim() !== "" && Number.isFinite(Number(softBudgetStr))
      ? Number(softBudgetStr)
      : null;
  const costMeter = formatAgentCostMeter(
    streamState.totalTokens,
    streamState.totalCostCny,
    parsedSoftBudget,
  );
  const noticeBanner = getAgentNoticeBanner(streamState);
  const canCancel =
    streaming ||
    streamState.status === "running" ||
    streamState.status === "waiting_approval";

  return (
    <div
      className={
        compact
          ? "flex min-h-0 flex-1 flex-col gap-2 overflow-hidden"
          : "space-y-3"
      }
      data-testid="agent-session-pane"
      data-compact={compact ? "true" : "false"}
    >
      {/* Top status bar: cost meter, session status, quick actions */}
      <div className={insetCard + " shrink-0"}>
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <div className="flex min-w-0 items-center gap-1.5">
            <Bot size={13} className="shrink-0 text-[var(--accent,#0071e3)]" aria-hidden="true" />
            <span className="truncate text-[11.5px] font-semibold text-[var(--label-primary,#1d1d1f)]">
              自主规划 Agent
            </span>
            <StatusChip status={streamState.status} />
          </div>
          <div className="flex items-center gap-1">
            {compact && (
              <button
                type="button"
                className={button + " !min-h-6 !px-1.5 text-[10.5px]"}
                aria-expanded={configOpen}
                onClick={() => setConfigOpen((v) => !v)}
              >
                参数
              </button>
            )}
            {compact && onOpenFullWorkspace && (
              <button
                type="button"
                className={button + " !min-h-6 !px-1.5 text-[10.5px]"}
                aria-label="在编排工作站中展开"
                onClick={onOpenFullWorkspace}
              >
                展开
              </button>
            )}
            <button
              type="button"
              data-testid="agent-new-session-btn"
              aria-label="新建会话"
              className={button + " !min-h-6 !px-1.5 text-[10.5px]"}
              disabled={streaming || !!busy}
              onClick={handleNewSession}
            >
              <Plus size={11} aria-hidden="true" /> 新建
            </button>
            <button
              type="button"
              aria-label="刷新工具目录与会话"
              className={button + " !min-h-6 !px-1.5 text-[10.5px]"}
              disabled={!!busy}
              onClick={() => void refreshCatalogAndSessions()}
            >
              <RefreshCw size={11} aria-hidden="true" />
            </button>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] tabular-nums">
          <div
            data-testid="agent-cost-meter"
            className={`font-medium ${
              costMeter.overSoftBudget
                ? "text-[var(--status-warn,#b25000)]"
                : "text-[var(--label-secondary,#6e6e73)]"
            }`}
          >
            用量 {costMeter.display} · 轮次 {streamState.turnCount}
          </div>
          <div
            data-testid="agent-tool-catalog-summary"
            className="inline-flex items-center gap-1 text-[var(--label-secondary,#6e6e73)]"
          >
            <Layers size={11} aria-hidden="true" />
            已挂载 {toolCounts.loadedCount} / {toolCounts.totalCount} 工具
          </div>
        </div>

        {/* Tool-pack status chips */}
        {!compact && catalogPacks.length > 0 && (
          <div className="flex flex-wrap gap-1" aria-label="专业工具包状态">
            {catalogPacks.map((pack) => {
              const isLoaded = streamState.loadedPacks.includes(pack.pack_id);
              const count =
                typeof pack.tool_count === "number"
                  ? pack.tool_count
                  : Array.isArray(pack.tools)
                  ? pack.tools.length
                  : 0;
              return (
                <span
                  key={pack.pack_id}
                  data-testid={`agent-pack-chip-${pack.pack_id}`}
                  className={isLoaded ? "apple-badge-accent" : "apple-badge-neutral"}
                  title={pack.description || pack.title}
                >
                  {packDisplayName(pack.pack_id, pack.title)}
                  {count > 0 ? ` · ${count}` : ""}
                </span>
              );
            })}
          </div>
        )}

        {/* Optional pure-CPU enhancer badges */}
        {!compact && catalog?.optional_enhancers && (
          <div className="flex flex-wrap items-center gap-1" aria-label="可选分析引擎">
            <span className="text-[10.5px] text-[var(--label-tertiary,#86868b)]">
              增强引擎:
            </span>
            {AGENT_ENHANCER_KEYS.map((key) => {
              const ready = enhancerAvailable(catalog.optional_enhancers?.[key]);
              return (
                <span
                  key={key}
                  data-testid={`agent-enhancer-${key}`}
                  className={`inline-flex items-center rounded-full px-1.5 py-0.5 text-[10px] font-medium ${
                    ready ? TONE_CLASS.ok : TONE_CLASS.neutral
                  }`}
                >
                  {AGENT_ENHANCER_LABELS[key]}
                </span>
              );
            })}
          </div>
        )}
      </div>

      {/* Session configuration */}
      {configOpen && (
        <div className={card + " shrink-0"}>
          {sessions.length > 0 && !compact && (
            <label className="block space-y-1">
              <span className={hint}>历史会话</span>
              <select
                aria-label="切换历史智能体会话"
                className={input}
                value={sessionId ?? ""}
                disabled={streaming}
                onChange={(e) => void handleSelectSession(e.currentTarget.value)}
              >
                <option value="">（新建会话）</option>
                {sessions.map((s) => (
                  <option key={s.session_id} value={s.session_id}>
                    {(s.title || s.session_id.slice(0, 12))} · {agentStatusMeta(s.status).label}
                  </option>
                ))}
              </select>
            </label>
          )}

          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1">
              <span className={hint}>规划模式</span>
              <select
                data-testid="agent-mode-select"
                aria-label="规划模式"
                className={input}
                value={mode}
                disabled={Boolean(sessionId)}
                onChange={(e) => setMode(e.currentTarget.value as AgentMode)}
              >
                {AGENT_MODE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span className={hint}>权限预设</span>
              <select
                data-testid="agent-permission-select"
                aria-label="权限预设"
                className={input}
                value={permissionPreset}
                disabled={Boolean(sessionId)}
                onChange={(e) =>
                  setPermissionPreset(e.currentTarget.value as AgentPermissionPreset)
                }
              >
                {AGENT_PERMISSION_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1">
              <span className={hint}>模型通道</span>
              <select
                data-testid="agent-provider-select"
                aria-label="模型通道"
                className={input}
                value={providerMode}
                disabled={Boolean(sessionId)}
                onChange={(e) =>
                  handleProviderChange(e.currentTarget.value as AgentProviderMode)
                }
              >
                {AGENT_PROVIDER_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span className={hint}>
                {providerMode === "custom_openai" ? "自定义模型 ID" : "模型版本"}
              </span>
              {providerMode === "custom_openai" ? (
                <input
                  type="text"
                  data-testid="agent-custom-model-input"
                  aria-label="自定义模型名称"
                  placeholder="留空读取服务端默认模型"
                  className={input}
                  value={customModel}
                  disabled={Boolean(sessionId)}
                  onChange={(e) => setCustomModel(e.currentTarget.value)}
                />
              ) : (
                <select
                  data-testid="agent-model-select"
                  aria-label="模型版本"
                  className={input}
                  value={model}
                  disabled={Boolean(sessionId)}
                  onChange={(e) => handleModelChange(e.currentTarget.value)}
                >
                  {providerModels.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              )}
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="flex items-center gap-1.5 text-[11px] text-[var(--label-primary,#1d1d1f)]">
              <input
                type="checkbox"
                data-testid="agent-vision-toggle"
                aria-label="启用视觉审图"
                checked={visionSupported && enableVisionInspect}
                disabled={Boolean(sessionId) || !visionSupported}
                onChange={(e) => setEnableVisionInspect(e.currentTarget.checked)}
              />
              <Eye size={12} aria-hidden="true" className="text-[var(--label-secondary,#6e6e73)]" />
              视觉审图
              {!visionSupported && (
                <span className="text-[10px] text-[var(--label-tertiary,#86868b)]">
                  （当前纯文本模型不支持）
                </span>
              )}
            </label>
            {!compact && (
              <label className="flex items-center gap-1.5 text-[11px] text-[var(--label-secondary,#6e6e73)]">
                软预算 ¥
                <input
                  type="number"
                  min={0.01}
                  step={0.05}
                  data-testid="agent-soft-budget-input"
                  aria-label="软预算提示阈值（元）"
                  placeholder="可选"
                  className={input + " !min-h-7 w-20 !px-2 text-[11px] tabular-nums"}
                  value={softBudgetStr}
                  disabled={Boolean(sessionId)}
                  onChange={(e) => setSoftBudgetStr(e.currentTarget.value)}
                />
              </label>
            )}
          </div>

          {!compact && providerMode !== "custom_openai" && (
            <div className="space-y-1 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
              <label className="flex items-center gap-2 text-[11px]">
                <input
                  type="checkbox"
                  aria-label="允许远程模型生成分析"
                  checked={allowRemoteConsent}
                  onChange={(e) => setAllowRemoteConsent(e.currentTarget.checked)}
                />
                授权云端模型参与工具规划（仅发送工具摘要，不含原始坐标环）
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
        </div>
      )}

      {/* Notices: doom loop / soft pause / compaction */}
      {noticeBanner && (
        <div
          role="status"
          data-testid={
            noticeBanner.kind === "doom_loop"
              ? "agent-doom-loop-notice"
              : noticeBanner.kind === "soft_pause"
              ? "agent-soft-pause-notice"
              : "agent-compaction-notice"
          }
          className={`shrink-0 rounded-[10px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] px-2.5 py-2 text-[11px] ${
            noticeBanner.kind === "doom_loop"
              ? TONE_CLASS.err
              : noticeBanner.kind === "soft_pause"
              ? TONE_CLASS.warn
              : TONE_CLASS.neutral
          }`}
        >
          <div className="flex items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-1.5 font-semibold">
              <AlertTriangle size={12} aria-hidden="true" className="shrink-0" />
              <span>{noticeBanner.title}</span>
            </div>
            {noticeBanner.kind === "soft_pause" && (
              <button
                type="button"
                data-testid="agent-continue-btn"
                aria-label="继续执行"
                className={button + " !min-h-6 !px-2 text-[10.5px]"}
                disabled={streaming}
                onClick={() => void handleContinueFromPause()}
              >
                <Play size={11} aria-hidden="true" /> 继续执行
              </button>
            )}
          </div>
          <p className="mt-1 leading-relaxed">{noticeBanner.message}</p>
        </div>
      )}

      {busy && (
        <p className="shrink-0 text-[11px] font-medium text-[var(--accent,#0071e3)]" role="status">
          {busy}…
        </p>
      )}
      {error && (
        <p
          role="alert"
          className="shrink-0 rounded-[8px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2.5 py-1.5 text-[11px] text-[var(--status-err,#d70015)]"
        >
          {error}
        </p>
      )}

      {/* Timeline */}
      <div
        data-testid="agent-timeline"
        className={
          compact
            ? "min-h-0 flex-1 space-y-2 overflow-y-auto overscroll-contain pr-0.5"
            : "space-y-2"
        }
      >
        {streamState.timeline.length === 0 && (
          <div className="rounded-[10px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-3 text-[11.5px] leading-relaxed text-[var(--label-secondary,#6e6e73)]">
            输入规划目标后，智能体将按需挂载专业工具包，自动执行诊断、规范校核与体块优化；涉及提案写入或付费生成时将内联请求人工审批。
          </div>
        )}

        {streamState.timeline.map((item) => {
          if (item.kind === "user_message") {
            return (
              <div key={item.id} className="flex justify-end">
                <div className="max-w-[92%] whitespace-pre-wrap rounded-[12px] rounded-br-[4px] bg-[var(--accent,#0071e3)] px-3 py-2 text-[12px] leading-relaxed text-white">
                  {item.content}
                </div>
              </div>
            );
          }

          if (item.kind === "assistant_message") {
            return (
              <div key={item.id} className="flex justify-start">
                <div className="max-w-[95%] whitespace-pre-wrap rounded-[12px] rounded-bl-[4px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] px-3 py-2 text-[12px] leading-relaxed text-[var(--label-primary,#1d1d1f)]">
                  {item.content}
                  {item.streaming && (
                    <span className="ml-1 inline-block h-3 w-1 animate-pulse bg-[var(--accent,#0071e3)] align-middle" />
                  )}
                </div>
              </div>
            );
          }

          if (item.kind === "tool_call") {
            const tc = streamState.toolCalls[item.call_id];
            if (!tc) return null;
            return (
              <div
                key={item.id}
                data-testid={`agent-tool-call-${tc.call_id}`}
                className="rounded-[10px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] px-2.5 py-2 text-[11px]"
              >
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <span className="truncate font-semibold text-[var(--label-primary,#1d1d1f)]">
                      {tc.tool_name}
                    </span>
                    <RiskBadge risk={tc.risk_level} />
                  </div>
                  <StatusChip status={tc.status} />
                </div>

                <details className="group mt-1">
                  <summary className="flex cursor-pointer items-center gap-1 text-[10.5px] text-[var(--label-secondary,#6e6e73)] hover:text-[var(--accent,#0071e3)]">
                    <ChevronRight
                      size={11}
                      aria-hidden="true"
                      className="transition-transform duration-150 group-open:rotate-90"
                    />
                    回执与详情
                    {tc.receipt_id ? ` · ${tc.receipt_id}` : ""}
                    {tc.duration_ms != null ? ` · ${Math.round(tc.duration_ms)}ms` : ""}
                  </summary>
                  <div className="mt-1.5 space-y-1 rounded-[7px] bg-[var(--surface-canvas,#f5f5f7)] p-2 text-[10.5px] text-[var(--label-secondary,#6e6e73)] tabular-nums">
                    <div>
                      守卫决策：{guardDecisionLabel(tc.guard_decision)}
                      {tc.reason_code ? ` · ${tc.reason_code}` : ""}
                      {tc.receipt_id ? ` · 回执 ${tc.receipt_id}` : ""}
                    </div>
                    {tc.summary && (
                      <pre className="max-h-36 overflow-auto whitespace-pre-wrap break-all font-mono text-[10px] text-[var(--label-primary,#1d1d1f)]">
                        {JSON.stringify(tc.summary, null, 2)}
                      </pre>
                    )}
                    {tc.overlay_summary && (
                      <div className="text-[10px]">
                        叠加图层：{JSON.stringify(tc.overlay_summary)}
                      </div>
                    )}
                  </div>
                </details>
              </div>
            );
          }

          if (item.kind === "approval") {
            const ap = streamState.approvals[item.approval_id];
            if (!ap) return null;
            const isPending = ap.status === "pending";
            return (
              <div
                key={item.id}
                data-testid="agent-approval-card"
                data-approval-id={ap.approval_id}
                className="space-y-2 rounded-[10px] border border-[var(--status-warn,#b25000)]/30 bg-[var(--surface-paper,#ffffff)] p-2.5 text-[11px]"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5 font-semibold text-[var(--label-primary,#1d1d1f)]">
                    <ShieldAlert
                      size={13}
                      aria-hidden="true"
                      className="shrink-0 text-[var(--status-warn,#b25000)]"
                    />
                    <span className="truncate">审批确认 · {ap.tool_name}</span>
                  </div>
                  <RiskBadge risk={ap.risk_level} />
                </div>

                {ap.preview_summary && (
                  <p className="leading-relaxed text-[var(--label-secondary,#6e6e73)]">
                    {ap.preview_summary}
                  </p>
                )}
                {typeof ap.estimated_cost_cny === "number" && ap.estimated_cost_cny > 0 && (
                  <p className="font-medium text-[var(--accent,#0071e3)] tabular-nums">
                    预估费用：¥{ap.estimated_cost_cny.toFixed(4)}
                  </p>
                )}
                {ap.arguments && Object.keys(ap.arguments).length > 0 && (
                  <pre className="max-h-24 overflow-auto whitespace-pre-wrap break-all rounded-[7px] bg-[var(--surface-canvas,#f5f5f7)] p-2 font-mono text-[10px] text-[var(--label-primary,#1d1d1f)]">
                    {JSON.stringify(ap.arguments, null, 2)}
                  </pre>
                )}

                {isPending ? (
                  <div className={row}>
                    <button
                      type="button"
                      data-testid="agent-approve-btn"
                      aria-label="批准执行"
                      className={primary + " !min-h-8 flex-1"}
                      disabled={!!busy || streaming}
                      onClick={() =>
                        void handleApproveDecision(ap.approval_id, "approve")
                      }
                    >
                      <Check size={12} aria-hidden="true" /> 批准执行
                    </button>
                    <button
                      type="button"
                      data-testid="agent-deny-btn"
                      aria-label="拒绝"
                      className={button + " !min-h-8 text-[var(--status-err,#d70015)]"}
                      disabled={!!busy || streaming}
                      onClick={() =>
                        void handleApproveDecision(ap.approval_id, "deny")
                      }
                    >
                      <X size={12} aria-hidden="true" /> 拒绝
                    </button>
                  </div>
                ) : (
                  <p className="text-[10.5px] font-medium text-[var(--label-secondary,#6e6e73)]">
                    审批状态：{ap.status === "approved" ? "已批准" : "已拒绝"}
                  </p>
                )}
              </div>
            );
          }

          if (item.kind === "compaction") {
            return (
              <div
                key={item.id}
                className="rounded-[8px] bg-[var(--surface-secondary,#efeff4)] px-2.5 py-1.5 text-[10.5px] text-[var(--label-secondary,#6e6e73)]"
              >
                {item.message}
              </div>
            );
          }

          if (item.kind === "soft_pause" || item.kind === "doom_loop") {
            return (
              <div
                key={item.id}
                className={`rounded-[8px] px-2.5 py-1.5 text-[11px] ${
                  item.kind === "doom_loop" ? TONE_CLASS.err : TONE_CLASS.warn
                }`}
              >
                {item.message}
              </div>
            );
          }

          if (item.kind === "error") {
            return (
              <div
                key={item.id}
                className="rounded-[8px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2.5 py-1.5 text-[11px] text-[var(--status-err,#d70015)]"
              >
                {item.message}
              </div>
            );
          }

          return null;
        })}
        <div ref={timelineEndRef} />
      </div>

      {/* Goal composer */}
      <form
        className="shrink-0 space-y-1.5 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-2"
        onSubmit={(e) => {
          e.preventDefault();
          void handleSubmitGoal();
        }}
      >
        <div className="flex items-end gap-1.5">
          <textarea
            data-testid="agent-goal-input"
            aria-label="输入规划任务目标"
            rows={compact ? 2 : 3}
            placeholder="例如：核查重点地块日照与消防间距，若阻断则自动寻优并提交体块保存审批…"
            className={input + " flex-1 resize-none leading-relaxed"}
            value={goalInput}
            disabled={streaming}
            onChange={(e) => setGoalInput(e.currentTarget.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void handleSubmitGoal();
              }
            }}
          />
          {canCancel ? (
            <button
              type="button"
              data-testid="agent-cancel-btn"
              aria-label="停止运行"
              className={button + " !min-h-9 shrink-0 text-[var(--status-err,#d70015)]"}
              onClick={() => void handleCancel()}
            >
              <Square size={12} aria-hidden="true" />
            </button>
          ) : (
            <button
              type="submit"
              data-testid="agent-send-btn"
              aria-label="发送任务"
              disabled={!goalInput.trim() || streaming || !!busy}
              className="inline-flex min-h-9 shrink-0 items-center justify-center rounded-[var(--radius-control,7px)] bg-[var(--accent,#0071e3)] px-3 text-xs font-semibold text-white transition-colors duration-150 hover:bg-[var(--accent-hover,#0077ed)] disabled:cursor-not-allowed disabled:opacity-45"
            >
              {streaming ? (
                <Loader2 size={14} className="animate-spin" aria-hidden="true" />
              ) : (
                <Send size={14} aria-hidden="true" />
              )}
            </button>
          )}
        </div>
      </form>
    </div>
  );
}
