import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowUp,
  Bot,
  Check,
  ChevronRight,
  Copy,
  Eye,
  FileCode2,
  Layers,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  Square,
  X,
} from "lucide-react";
import { useArtifactStore } from "../../store/artifactStore";
import { openHarnessLedgerInSettings } from "../../components/shell/HarnessLedgerSection";
import { formatTurnStepSummary, normalizeAgentTurns } from "./turnTimeline";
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

const DEFAULT_VISIBLE_TURNS = 12;
const LOAD_OLDER_STEP = 10;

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
  const [visibleTurnCount, setVisibleTurnCount] = useState<number>(DEFAULT_VISIBLE_TURNS);

  const allTurns = useMemo(() => normalizeAgentTurns(streamState), [streamState]);
  const hiddenTurnCount = Math.max(0, allTurns.length - visibleTurnCount);
  const visibleTurns = useMemo(
    () => (hiddenTurnCount > 0 ? allTurns.slice(hiddenTurnCount) : allTurns),
    [allTurns, hiddenTurnCount],
  );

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
    setVisibleTurnCount(DEFAULT_VISIBLE_TURNS);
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
      setVisibleTurnCount(DEFAULT_VISIBLE_TURNS);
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

      {/* Normalized Turn / TurnEvent Timeline + optional 28px Turn Navigator Rail */}
      <div className={compact ? "relative flex min-h-0 flex-1 overflow-hidden" : "relative flex"}>
        <div
          data-testid="agent-timeline"
          className={
            compact
              ? "min-h-0 flex-1 space-y-3 overflow-y-auto overscroll-contain pr-1"
              : "flex-1 space-y-3"
          }
        >
          {streamState.timeline.length === 0 && (
            <div className="space-y-1.5 py-2" data-testid="agent-empty-quick-tasks">
              {[
                "核查重点地块日照与消防间距并给出优化建议",
                "诊断当前场地空间短板与控规指标冲突",
                "整理当前方案的规划校核与交付摘要",
              ].map((quickPrompt) => (
                <button
                  key={quickPrompt}
                  type="button"
                  disabled={streaming || !!busy}
                  onClick={() => setGoalInput(quickPrompt)}
                  className="flex w-full items-center justify-between rounded-md border border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2.5 py-2 text-left text-xs text-[var(--label-primary)] hover:bg-[var(--surface-muted)]"
                >
                  <span className="truncate">{quickPrompt}</span>
                  <ChevronRight size={12} className="shrink-0 text-[var(--label-tertiary)]" />
                </button>
              ))}
            </div>
          )}

          {hiddenTurnCount > 0 && (
            <button
              type="button"
              data-testid="agent-load-older"
              onClick={() => setVisibleTurnCount((prev) => prev + LOAD_OLDER_STEP)}
              className="w-full rounded-md border border-[var(--sep-hairline)] bg-[var(--surface-sidebar)] px-2.5 py-1.5 text-center text-[11px] font-medium text-[var(--label-secondary)] hover:bg-[var(--surface-muted)] hover:text-[var(--label-primary)] tabular-nums"
            >
              加载更早消息（还有 {hiddenTurnCount} 轮）
            </button>
          )}

          {visibleTurns.map((turn) => {
            const thoughtEvents = turn.events.filter((e) => e.type === "thought");
            const toolEvents = turn.events.filter((e) => e.type === "tool");
            const nonToolEvents = turn.events.filter((e) => e.type !== "tool" && e.type !== "thought");
            return (
              <article key={turn.id} id={turn.id} data-testid="agent-turn" className="space-y-2">
                {/* User prompt: restrained light secondary surface, no heavy bubble */}
                {turn.userPrompt && (
                  <div className="rounded-lg bg-[var(--surface-muted)] px-3 py-2 text-[12.5px] leading-relaxed text-[var(--label-primary)] whitespace-pre-wrap">
                    {turn.userPrompt}
                  </div>
                )}

                {/* Collapsed thought & tool summary tree */}
                {(thoughtEvents.length > 0 || toolEvents.length > 0) && (
                  <details className="group rounded-md border border-[var(--sep-hairline)] bg-[var(--surface-sidebar)] px-2.5 py-1.5 text-[11px]">
                    <summary className="flex cursor-pointer items-center gap-1.5 font-medium text-[var(--label-secondary)] hover:text-[var(--label-primary)] tabular-nums">
                      <ChevronRight
                        size={12}
                        aria-hidden="true"
                        className="shrink-0 transition-transform duration-150 group-open:rotate-90"
                      />
                      <span>{formatTurnStepSummary(turn)}</span>
                    </summary>
                    <div className="mt-1.5 space-y-1.5 border-t border-[var(--sep-hairline)] pt-1.5">
                      {thoughtEvents.map((ev) => {
                        if (ev.type !== "thought") return null;
                        return (
                          <div
                            key={ev.id}
                            data-testid="agent-thought-block"
                            className="rounded border-l-2 border-[var(--accent)]/35 bg-[var(--surface-paper)] px-2 py-1.5 text-[11px] leading-relaxed text-[var(--label-secondary)] whitespace-pre-wrap"
                          >
                            {ev.text}
                          </div>
                        );
                      })}
                      {toolEvents.map((ev) => {
                        if (ev.type !== "tool") return null;
                        return (
                          <div
                            key={ev.id}
                            data-testid={`agent-tool-call-${ev.callId}`}
                            className="rounded bg-[var(--surface-paper)] px-2 py-1.5 text-[11px]"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-1.5">
                              <div className="flex min-w-0 items-center gap-1.5">
                                <span className="truncate font-semibold text-[var(--label-primary)]">
                                  {ev.name}
                                </span>
                                <RiskBadge risk={ev.riskLevel} />
                              </div>
                              <div className="flex items-center gap-1.5 tabular-nums">
                                {ev.durationMs != null && (
                                  <span className="text-[10px] text-[var(--label-tertiary)]">
                                    {Math.round(ev.durationMs)}ms
                                  </span>
                                )}
                                <StatusChip status={ev.status} />
                              </div>
                            </div>
                            <div className="mt-1 text-[10.5px] text-[var(--label-secondary)] tabular-nums">
                              守卫：{guardDecisionLabel(ev.guardDecision)}
                              {ev.reasonCode ? ` · ${ev.reasonCode}` : ""}
                              {ev.receiptId ? ` · 回执 ${ev.receiptId}` : ""}
                            </div>
                            {ev.summary != null && (
                              <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-all rounded bg-[var(--surface-canvas)] p-1.5 font-mono text-[10px] text-[var(--label-primary)]">
                                {JSON.stringify(ev.summary, null, 2)}
                              </pre>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </details>
                )}

                {/* Inline approvals, flat assistant prose, artifact cards, notices & errors */}
                {nonToolEvents.map((ev) => {
                  if (ev.type === "assistant") {
                    return (
                      <div
                        key={ev.id}
                        className="group relative whitespace-pre-wrap px-0.5 text-[13px] leading-relaxed text-[var(--label-primary)]"
                      >
                        {ev.markdown}
                        {ev.streaming && (
                          <span className="ml-1 inline-block h-3 w-1 animate-pulse bg-[var(--accent)] align-middle" />
                        )}
                        {!ev.streaming && ev.markdown && (
                          <button
                            type="button"
                            aria-label="复制回复"
                            title="复制回复"
                            onClick={() => void navigator.clipboard?.writeText(ev.markdown).catch(() => {})}
                            className="absolute right-0 top-0 rounded p-1 text-[var(--label-tertiary)] opacity-0 hover:bg-black/[0.06] hover:text-[var(--label-primary)] group-hover:opacity-100"
                          >
                            <Copy size={12} />
                          </button>
                        )}
                      </div>
                    );
                  }

                  if (ev.type === "artifact") {
                    return (
                      <button
                        key={ev.id}
                        type="button"
                        data-testid="agent-artifact-card"
                        onClick={() =>
                          useArtifactStore.getState().upsertArtifact({
                            id: ev.artifactId,
                            title: ev.title,
                            mimeType: ev.mimeType,
                            content: ev.content,
                            url: ev.url,
                            version: ev.version,
                          })
                        }
                        className="flex w-full items-center justify-between gap-2 rounded-lg border border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2.5 py-2 text-left text-xs hover:border-[var(--accent)]/40 hover:bg-[var(--surface-muted)]"
                      >
                        <div className="flex min-w-0 items-center gap-2">
                          <FileCode2 size={14} className="shrink-0 text-[var(--accent)]" />
                          <span className="truncate font-medium text-[var(--label-primary)]">
                            {ev.title}
                          </span>
                        </div>
                        <span className="shrink-0 text-[11px] text-[var(--accent)]">在右侧打开</span>
                      </button>
                    );
                  }

                  if (ev.type === "approval") {
                    const isPending = ev.status === "pending";
                    return (
                      <div
                        key={ev.id}
                        data-testid="agent-approval-card"
                        data-approval-id={ev.approvalId}
                        className="space-y-2 rounded-lg border border-[var(--status-warn,#b25000)]/35 bg-[var(--surface-paper)] p-2.5 text-[11px]"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex min-w-0 items-center gap-1.5 font-semibold text-[var(--label-primary)]">
                            <ShieldAlert
                              size={13}
                              aria-hidden="true"
                              className="shrink-0 text-[var(--status-warn,#b25000)]"
                            />
                            <span className="truncate">审批确认 · {ev.toolName}</span>
                          </div>
                          <RiskBadge risk={ev.riskLevel} />
                        </div>
                        {ev.previewSummary && (
                          <p className="leading-relaxed text-[var(--label-secondary)]">{ev.previewSummary}</p>
                        )}
                        {typeof ev.estimatedCostCny === "number" && ev.estimatedCostCny > 0 && (
                          <p className="font-medium text-[var(--accent)] tabular-nums">
                            预估费用：¥{ev.estimatedCostCny.toFixed(4)}
                          </p>
                        )}
                        {ev.arguments && Object.keys(ev.arguments).length > 0 && (
                          <pre className="max-h-24 overflow-auto whitespace-pre-wrap break-all rounded bg-[var(--surface-canvas)] p-2 font-mono text-[10px] text-[var(--label-primary)]">
                            {JSON.stringify(ev.arguments, null, 2)}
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
                              onClick={() => void handleApproveDecision(ev.approvalId, "approve")}
                            >
                              <Check size={12} aria-hidden="true" /> 批准执行
                            </button>
                            <button
                              type="button"
                              data-testid="agent-deny-btn"
                              aria-label="拒绝"
                              className={button + " !min-h-8 text-[var(--status-err,#d70015)]"}
                              disabled={!!busy || streaming}
                              onClick={() => void handleApproveDecision(ev.approvalId, "deny")}
                            >
                              <X size={12} aria-hidden="true" /> 拒绝
                            </button>
                          </div>
                        ) : (
                          <p className="text-[10.5px] font-medium text-[var(--label-secondary)]">
                            审批状态：{ev.status === "approved" ? "已批准" : "已拒绝"}
                          </p>
                        )}
                      </div>
                    );
                  }

                  if (ev.type === "notice") {
                    return (
                      <div
                        key={ev.id}
                        className={`rounded-md px-2.5 py-1.5 text-[11px] ${
                          ev.kind === "doom_loop"
                            ? TONE_CLASS.err
                            : ev.kind === "soft_pause"
                            ? TONE_CLASS.warn
                            : TONE_CLASS.neutral
                        }`}
                      >
                        {ev.message}
                      </div>
                    );
                  }

                  if (ev.type === "error") {
                    return (
                      <div
                        key={ev.id}
                        className="rounded-md bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2.5 py-1.5 text-[11px] text-[var(--status-err,#d70015)]"
                      >
                        {ev.message}
                      </div>
                    );
                  }

                  return null;
                })}
              </article>
            );
          })}
          <div ref={timelineEndRef} />
        </div>

        {/* Optional 28px conversation-navigator rail for long sessions */}
        {allTurns.length >= 3 && (
          <nav
            aria-label="会话轮次导航"
            data-testid="conversation-navigator"
            className="flex w-7 shrink-0 flex-col items-center gap-1 border-l border-[var(--sep-hairline)] py-2"
          >
            {allTurns.map((turn, idx) => (
              <button
                key={turn.id}
                type="button"
                title={`第 ${turn.index} 轮：${turn.userPrompt.slice(0, 24)}`}
                onClick={() => {
                  const needed = allTurns.length - idx;
                  if (needed > visibleTurnCount) {
                    setVisibleTurnCount(needed);
                    window.requestAnimationFrame(() => {
                      window.requestAnimationFrame(() => {
                        document.getElementById(turn.id)?.scrollIntoView({ behavior: "smooth", block: "start" });
                      });
                    });
                  } else {
                    document.getElementById(turn.id)?.scrollIntoView({ behavior: "smooth", block: "start" });
                  }
                }}
                className="size-2 rounded-full bg-[var(--sep-strong)] hover:bg-[var(--accent)]"
              />
            ))}
          </nav>
        )}
      </div>

      {/* Unified Antigravity-style Composer: Agent ▾ · Model · @Project · ¥0.00 (→ Settings Ledger) · ↑ */}
      <form
        className="shrink-0 rounded-lg border border-[var(--sep-hairline)] bg-[var(--surface-paper)] p-2"
        onSubmit={(e) => {
          e.preventDefault();
          void handleSubmitGoal();
        }}
      >
        <textarea
          data-testid="agent-goal-input"
          aria-label="输入规划任务目标"
          rows={compact ? 2 : 3}
          placeholder="描述规划目标或核查要求…"
          className="w-full resize-none bg-transparent text-xs leading-relaxed text-[var(--label-primary)] placeholder:text-[var(--label-tertiary)] focus:outline-none"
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
        <div className="mt-1.5 flex items-center justify-between gap-2 border-t border-[var(--sep-hairline)] pt-1.5 text-[11px] text-[var(--label-secondary)]">
          <div className="flex min-w-0 items-center gap-1.5 truncate">
            <button
              type="button"
              onClick={() => setConfigOpen((v) => !v)}
              className="shrink-0 rounded px-1.5 py-0.5 font-medium text-[var(--label-primary)] hover:bg-black/[0.05]"
              title="展开/收起智能体参数"
            >
              Agent ▾
            </button>
            <span className="truncate text-[var(--label-tertiary)]" title={activeModelValue}>
              {activeModelValue.replace(/^gemini-/, "").replace(/^deepseek-/, "ds-")}
            </span>
            <span className="truncate text-[var(--label-tertiary)]">@{project.project.slice(0, 12)}</span>
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              data-testid="composer-ledger-link"
              title="在设置中查看完整调用台账"
              onClick={() => openHarnessLedgerInSettings()}
              className="rounded px-1.5 py-0.5 font-medium text-[var(--label-secondary)] tabular-nums hover:bg-black/[0.05] hover:text-[var(--accent)]"
            >
              {costMeter.display}
            </button>
            {canCancel ? (
              <button
                type="button"
                data-testid="agent-cancel-btn"
                aria-label="停止运行"
                className="grid size-7 place-items-center rounded-md bg-[var(--status-err-tint)] text-[var(--status-err)]"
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
                className="grid size-7 place-items-center rounded-md bg-[var(--accent)] text-white transition-colors hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-40"
              >
                {streaming ? (
                  <Loader2 size={13} className="animate-spin" aria-hidden="true" />
                ) : (
                  <ArrowUp size={13} aria-hidden="true" />
                )}
              </button>
            )}
          </div>
        </div>
      </form>
    </div>
  );
}
