import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowUp,
  BookOpen,
  Bot,
  Check,
  CheckCircle2,
  ChevronRight,
  Circle,
  Copy,
  Eye,
  FileCode2,
  Layers,
  Loader2,
  Lock,
  MapPin,
  PenTool,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Square,
  Upload,
  X,
} from "lucide-react";
import { useArtifactStore } from "../../store/artifactStore";
import { useStudioStore } from "../../store/useStudioStore";
import { openHarnessLedgerInSettings } from "../../components/shell/HarnessLedgerSection";
import { ActionableBlockerCard } from "../../components/ui/ActionableBlockerCard";
import { MarkdownMessage } from "../../components/ui/MarkdownMessage";
import { ToolResultSummary } from "../../components/ui/ToolResultSummary";
import { getUrbanDrawTextModels } from "../../services/apiClient";
import { executeUiAction } from "../../utils/uiActionBus";
import {
  FALLBACK_TEXT_MODELS,
  canonicalizeTextModelId,
  formatModelShortName,
  formatTokenBreakdownParts,
  getModelThinkingSpec,
  getThinkingOption,
  normalizeTextModelCatalog,
  reconcileThinkingLevel,
  type TextModelCatalogItem,
} from "../../utils/textModelCatalog";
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
  getProjectReadiness,
  listAgentSessions,
  streamAgentTurn,
  type AgentCatalogResponse,
  type AgentSessionDetail,
  type AgentSessionSummary,
  type AgentUiContext,
  type ProjectReadinessResponse,
} from "./agentClient";
import {
  AGENT_ENHANCER_KEYS,
  AGENT_ENHANCER_LABELS,
  AGENT_MODE_OPTIONS,
  AGENT_PERMISSION_OPTIONS,
  AGENT_PROVIDER_OPTIONS,
  DEFAULT_AGENT_MODE,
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
  takePendingAgentPrompt,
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

function readLiveUiContext(): AgentUiContext {
  const st = useStudioStore.getState();
  return {
    active_view: st.activeStudio,
    active_tab: st.activeInspectorTab,
    active_stage: st.activeStageCode,
    selected_plot_id:
      st.selectedPlotId ??
      (st.lockedTargetPlot?.plot_id !== undefined && st.lockedTargetPlot?.plot_id !== null
        ? String(st.lockedTargetPlot.plot_id)
        : null),
    active_draw_mode: st.mapDrawMode,
  };
}

export interface PendingAgentPrompt {
  text: string;
  nonce: number;
}

export interface AgentSessionPaneProps {
  project: Project;
  active?: boolean;
  compact?: boolean;
  externalModel?: string | null;
  externalThinkingLevel?: string | null;
  textModelCatalog?: readonly TextModelCatalogItem[];
  onModelChange?: (model: string) => void;
  onThinkingLevelChange?: (level: string | null) => void;
  newSessionNonce?: number;
  pendingPrompt?: PendingAgentPrompt | null;
  onConsumePendingPrompt?: (nonce: number) => void;
  onOverlay?: (value: HarnessOverlay | null) => void;
  onOpenFullWorkspace?: () => void;
}

export function AgentSessionPane({
  project,
  active = true,
  compact = false,
  externalModel,
  externalThinkingLevel,
  textModelCatalog,
  onModelChange,
  onThinkingLevelChange,
  newSessionNonce,
  pendingPrompt,
  onConsumePendingPrompt,
  onOverlay,
  onOpenFullWorkspace,
}: AgentSessionPaneProps) {
  const [catalog, setCatalog] = useState<AgentCatalogResponse | null>(null);
  const [localTextModels, setLocalTextModels] = useState<TextModelCatalogItem[]>(() =>
    normalizeTextModelCatalog(FALLBACK_TEXT_MODELS),
  );
  const effectiveTextModels =
    textModelCatalog && textModelCatalog.length > 0 ? textModelCatalog : localTextModels;
  const [sessions, setSessions] = useState<AgentSessionSummary[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [streamState, setStreamState] = useState<AgentStreamState>(
    createInitialAgentStreamState,
  );

  // New-session / active-session configuration
  const [mode, setMode] = useState<AgentMode>(DEFAULT_AGENT_MODE);
  const [permissionPreset, setPermissionPreset] =
    useState<AgentPermissionPreset>("balanced");
  const [providerMode, setProviderMode] = useState<AgentProviderMode>("auto");
  const [model, setModel] = useState<string>(() =>
    canonicalizeTextModelId(externalModel) || DEFAULT_AGENT_MODEL,
  );
  const [customModel, setCustomModel] = useState<string>("");
  const [thinkingLevel, setThinkingLevel] = useState<string | null>(() => {
    const initModel = canonicalizeTextModelId(externalModel) || DEFAULT_AGENT_MODEL;
    const spec = getModelThinkingSpec(initModel, effectiveTextModels);
    return reconcileThinkingLevel(spec, externalThinkingLevel);
  });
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
  const [readiness, setReadiness] = useState<ProjectReadinessResponse | null>(null);
  const [readinessExpanded, setReadinessExpanded] = useState<boolean>(false);
  const prevNewSessionNonceRef = useRef<number | undefined>(newSessionNonce);
  const mvtRevision = useStudioStore((s) => s.mvtRevision);

  const allTurns = useMemo(() => normalizeAgentTurns(streamState), [streamState]);
  const hiddenTurnCount = Math.max(0, allTurns.length - visibleTurnCount);
  const visibleTurns = useMemo(
    () => (hiddenTurnCount > 0 ? allTurns.slice(hiddenTurnCount) : allTurns),
    [allTurns, hiddenTurnCount],
  );

  const streamAbortRef = useRef<AbortController | null>(null);
  const timelineEndRef = useRef<HTMLDivElement | null>(null);
  const goalInputRef = useRef<HTMLTextAreaElement | null>(null);
  const pushedOverlayRef = useRef<boolean>(false);
  const catalogLoadedForRef = useRef<string>("");
  const activeProjectRef = useRef(project.project);
  activeProjectRef.current = project.project;

  const activeModelValue =
    providerMode === "custom_openai" ? customModel.trim() : model;
  const activeThinkingSpec = useMemo(
    () =>
      providerMode === "custom_openai"
        ? null
        : getModelThinkingSpec(activeModelValue, effectiveTextModels),
    [providerMode, activeModelValue, effectiveTextModels],
  );
  const resolvedThinkingLevel = useMemo(
    () => reconcileThinkingLevel(activeThinkingSpec, thinkingLevel),
    [activeThinkingSpec, thinkingLevel],
  );
  const activeThinkingOption = useMemo(
    () => getThinkingOption(activeThinkingSpec, resolvedThinkingLevel),
    [activeThinkingSpec, resolvedThinkingLevel],
  );
  const visionSupported = supportsVisionModel(providerMode, activeModelValue);
  const providerModels = useMemo(() => {
    const base = modelsForProvider(providerMode);
    if (providerMode === "custom_openai" || providerMode === "deepseek") return base;
    const seen = new Set(base.map((m) => m.value));
    const extras = effectiveTextModels
      .filter((tm) => {
        if (seen.has(tm.id)) return false;
        if (providerMode === "gemini_direct") return tm.provider === "gemini";
        if (providerMode === "urbandraw_relay" || providerMode === "auto") {
          return tm.provider === "gemini" || tm.provider === "deepseek";
        }
        return false;
      })
      .map((tm) => ({
        value: tm.id,
        label: tm.short_label,
        providers: [providerMode] as readonly AgentProviderMode[],
        supportsVision: tm.supports_vision !== false && tm.provider === "gemini",
      }));
    return [...base, ...extras];
  }, [providerMode, effectiveTextModels]);

  // Sync optional external model / thinking controls from embedded CopilotPane
  useEffect(() => {
    if (externalModel === undefined || externalModel === null) return;
    const canonical = canonicalizeTextModelId(externalModel) || externalModel.trim();
    if (!canonical || providerMode === "custom_openai") return;
    if (canonical !== model) {
      setModel(canonical);
      if (!supportsVisionModel(providerMode, canonical)) {
        setEnableVisionInspect(false);
      }
      const spec = getModelThinkingSpec(canonical, effectiveTextModels);
      const nextLvl = reconcileThinkingLevel(spec, externalThinkingLevel ?? thinkingLevel);
      setThinkingLevel(nextLvl);
    }
  }, [externalModel, providerMode, model, effectiveTextModels, externalThinkingLevel, thinkingLevel]);

  useEffect(() => {
    if (externalThinkingLevel === undefined) return;
    const nextLvl = reconcileThinkingLevel(activeThinkingSpec, externalThinkingLevel);
    if (nextLvl !== thinkingLevel) {
      setThinkingLevel(nextLvl);
    }
  }, [externalThinkingLevel, activeThinkingSpec, thinkingLevel]);

  // Fetch live official text model catalog when mounted standalone (not supplied by parent)
  useEffect(() => {
    if (!active || (textModelCatalog && textModelCatalog.length > 0)) return;
    if (typeof getUrbanDrawTextModels !== "function") return;
    let alive = true;
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : undefined;
    void getUrbanDrawTextModels(ctrl?.signal)
      .then((res) => {
        if (!alive) return;
        if (Array.isArray(res?.text_models) && res.text_models.length > 0) {
          setLocalTextModels(normalizeTextModelCatalog(res.text_models));
        }
      })
      .catch(() => {
        // Keep bundled fallback catalog
      });
    return () => {
      alive = false;
      ctrl?.abort();
    };
  }, [active, textModelCatalog]);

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

  const refreshReadiness = useCallback(
    async (signal?: AbortSignal) => {
      const reqProjectId = project.project;
      if (!reqProjectId) {
        setReadiness(null);
        return;
      }
      try {
        const res = await getProjectReadiness(reqProjectId, signal);
        if (signal?.aborted || activeProjectRef.current !== reqProjectId) return;
        if (res && Array.isArray(res.milestones) && res.milestones.length > 0) {
          setReadiness(res);
        } else {
          setReadiness(null);
        }
      } catch {
        // Gracefully hide readiness stepper when backend endpoint is unavailable or offline
        if (!signal?.aborted && activeProjectRef.current === reqProjectId) {
          setReadiness(null);
        }
      }
    },
    [project.project],
  );

  useEffect(() => {
    if (!active) return;
    const ctrl = new AbortController();
    void refreshReadiness(ctrl.signal);
    return () => ctrl.abort();
  }, [active, mvtRevision, streamState.turnCount, refreshReadiness]);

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
    const nextSpec =
      nextProvider === "custom_openai"
        ? null
        : getModelThinkingSpec(nextDefault, effectiveTextModels);
    const nextLevel = reconcileThinkingLevel(nextSpec, thinkingLevel);
    setThinkingLevel(nextLevel);
    if (nextDefault) onModelChange?.(nextDefault);
    onThinkingLevelChange?.(nextLevel);
  };

  const handleModelChange = (nextModel: string) => {
    const canonical = canonicalizeTextModelId(nextModel) || nextModel;
    setModel(canonical);
    if (!supportsVisionModel(providerMode, canonical)) {
      setEnableVisionInspect(false);
    }
    const nextSpec = getModelThinkingSpec(canonical, effectiveTextModels);
    const nextLevel = reconcileThinkingLevel(nextSpec, thinkingLevel);
    setThinkingLevel(nextLevel);
    onModelChange?.(canonical);
    onThinkingLevelChange?.(nextLevel);
  };

  const handleThinkingLevelChange = (nextLevel: string | null) => {
    const clamped = reconcileThinkingLevel(activeThinkingSpec, nextLevel);
    setThinkingLevel(clamped);
    onThinkingLevelChange?.(clamped);
  };

  const handleNewSession = useCallback(() => {
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    setStreaming(false);
    setSessionId(null);
    setPermissionPreset("balanced");
    setError("");
    setVisibleTurnCount(DEFAULT_VISIBLE_TURNS);
    setStreamState(createInitialAgentStreamState());
    if (onOverlay && pushedOverlayRef.current) {
      pushedOverlayRef.current = false;
      onOverlay(null);
    }
  }, [onOverlay]);

  useEffect(() => {
    if (
      newSessionNonce !== undefined &&
      prevNewSessionNonceRef.current !== undefined &&
      newSessionNonce !== prevNewSessionNonceRef.current
    ) {
      handleNewSession();
    }
    prevNewSessionNonceRef.current = newSessionNonce;
  }, [newSessionNonce, handleNewSession]);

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
      setPermissionPreset(
        AGENT_PERMISSION_OPTIONS.find((opt) => opt.value === detail.permission_preset)?.value ?? "balanced",
      );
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
      ...(resolvedThinkingLevel ? { thinking_level: resolvedThinkingLevel } : {}),
      enable_vision_inspect: visionSupported ? enableVisionInspect : false,
      max_turns: 50,
      soft_budget_cny: parsedBudget,
      allow_remote_summary: allowRemoteConsent,
      public_data_confirmed: publicDataConfirmed,
      ui_context: readLiveUiContext(),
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
      payload: {
        message?: string;
        continue_from_pause?: boolean;
        model?: string | null;
        thinking_level?: string | null;
      },
    ) => {
      streamAbortRef.current?.abort();
      setStreaming(true);
      setError("");
      streamAbortRef.current = streamAgentTurn(targetSessionId, {
        project_id: project.project,
        ...(activeModelValue ? { model: activeModelValue } : {}),
        ...(resolvedThinkingLevel ? { thinking_level: resolvedThinkingLevel } : {}),
        ui_context: readLiveUiContext(),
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
    [project.project, activeModelValue, resolvedThinkingLevel],
  );

  const submitGoalText = async (rawGoal: string) => {
    const goal = rawGoal.trim();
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

  const handleSubmitGoal = async () => {
    await submitGoalText(goalInput);
  };

  const submitGoalRef = useRef(submitGoalText);
  submitGoalRef.current = submitGoalText;
  const lastConsumedPromptNonceRef = useRef<number | null>(null);
  const localPendingPromptRef = useRef<PendingAgentPrompt | null>(null);
  const [localPromptTick, setLocalPromptTick] = useState(0);

  // Always capture global `ud:send-agent-prompt` events (even while inactive) when not managed by a parent queue
  useEffect(() => {
    const onSendPrompt = (event: Event) => {
      const detail = (event as CustomEvent<{ prompt?: string }>).detail;
      const prompt = typeof detail?.prompt === "string" ? detail.prompt.trim() : "";
      if (!prompt) {
        if (active) goalInputRef.current?.focus({ preventScroll: true });
        return;
      }
      // If parent (CopilotPane) supplies pendingPrompt queue, let parent own delivery so we never double-submit
      if (onConsumePendingPrompt) return;
      localPendingPromptRef.current = { text: prompt, nonce: Date.now() + Math.random() };
      setLocalPromptTick((t) => t + 1);
    };
    const onOpenKickoff = () => {
      if (active) goalInputRef.current?.focus({ preventScroll: true });
    };
    window.addEventListener("ud:send-agent-prompt", onSendPrompt);
    window.addEventListener("ud:open-ai-kickoff", onOpenKickoff);
    return () => {
      window.removeEventListener("ud:send-agent-prompt", onSendPrompt);
      window.removeEventListener("ud:open-ai-kickoff", onOpenKickoff);
    };
  }, [active, onConsumePendingPrompt]);

  // Drain parent-queued or locally-queued prompt as soon as this pane becomes active and idle
  useEffect(() => {
    const parentNext = takePendingAgentPrompt(pendingPrompt, {
      active,
      streaming,
      busy: Boolean(busy),
      lastConsumedNonce: lastConsumedPromptNonceRef.current,
    });
    if (parentNext) {
      lastConsumedPromptNonceRef.current = parentNext.nonce;
      onConsumePendingPrompt?.(parentNext.nonce);
      void submitGoalRef.current(parentNext.text);
      return;
    }
    const localNext = takePendingAgentPrompt(localPendingPromptRef.current, {
      active,
      streaming,
      busy: Boolean(busy),
      lastConsumedNonce: lastConsumedPromptNonceRef.current,
    });
    if (localNext) {
      lastConsumedPromptNonceRef.current = localNext.nonce;
      localPendingPromptRef.current = null;
      void submitGoalRef.current(localNext.text);
    }
  }, [active, streaming, busy, pendingPrompt, onConsumePendingPrompt, localPromptTick]);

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
  const breakdownParts = useMemo(
    () => formatTokenBreakdownParts(streamState.tokenBreakdown ?? streamState.lastTurnUsage),
    [streamState.tokenBreakdown, streamState.lastTurnUsage],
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
      {/* Top status bar: full status card in standalone workspace; ultra-slim strip in embedded compact CopilotPane */}
      {!compact ? (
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

          {breakdownParts.length > 0 && (
            <div
              data-testid="agent-token-breakdown"
              className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[10.5px] text-[var(--label-tertiary,#86868b)] tabular-nums"
            >
              {breakdownParts.map((part, idx) => (
                <span key={part.key} className="inline-flex items-center gap-1.5 whitespace-nowrap">
                  {idx > 0 && <span aria-hidden="true">·</span>}
                  <span>{part.text}</span>
                </span>
              ))}
            </div>
          )}

          {/* Tool-pack status chips */}
          {catalogPacks.length > 0 && (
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
          {catalog?.optional_enhancers && (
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
      ) : (
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-1.5 px-0.5 text-[11px] tabular-nums text-[var(--label-secondary,#6e6e73)]">
          <div className="flex min-w-0 items-center gap-1.5">
            <StatusChip status={streamState.status} />
            <span data-testid="agent-tool-catalog-summary" className="inline-flex items-center gap-1 truncate">
              <Layers size={11} aria-hidden="true" />
              {toolCounts.loadedCount}/{toolCounts.totalCount} 工具
            </span>
            {streamState.turnCount > 0 && (
              <span data-testid="agent-cost-meter" className="truncate text-[10.5px]">
                {costMeter.display}
              </span>
            )}
          </div>
          <div className="flex items-center gap-1">
            <button
              type="button"
              className="rounded-md px-1.5 py-0.5 text-[10.5px] font-medium text-[var(--label-secondary)] hover:bg-black/[0.05] hover:text-[var(--label-primary)]"
              aria-expanded={configOpen}
              onClick={() => setConfigOpen((v) => !v)}
            >
              参数
            </button>
            {onOpenFullWorkspace && (
              <button
                type="button"
                className="rounded-md px-1.5 py-0.5 text-[10.5px] font-medium text-[var(--accent)] hover:bg-[var(--accent-tint)]"
                aria-label="在编排工作站中展开"
                onClick={onOpenFullWorkspace}
              >
                展开工作站
              </button>
            )}
          </div>
        </div>
      )}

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

          <p className={hint}>
            {AGENT_PERMISSION_OPTIONS.find((opt) => opt.value === permissionPreset)?.description}
            {sessionId && " 更换权限请新建会话。"}
          </p>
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

          {activeThinkingSpec && activeThinkingSpec.thinking_levels.length > 0 && (
            <div className="space-y-1" data-testid="agent-thinking-section">
              <div className="flex flex-col gap-0.5">
                <span className={hint + " shrink-0 font-medium text-[var(--label-primary,#1d1d1f)]"}>
                  思考深度
                </span>
                {activeThinkingOption && (
                  <span className="text-[10.5px] leading-snug text-[var(--label-secondary,#6e6e73)]">
                    {activeThinkingOption.desc}
                    {activeThinkingOption.is_default ? "（默认）" : ""}
                  </span>
                )}
              </div>
              <div
                role="radiogroup"
                aria-label="思考深度"
                className="grid gap-1 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-secondary,#efeff4)] p-0.5"
                style={{
                  gridTemplateColumns: `repeat(${activeThinkingSpec.thinking_levels.length}, minmax(0, 1fr))`,
                }}
              >
                {activeThinkingSpec.thinking_levels.map((tier) => {
                  const selected = resolvedThinkingLevel === tier.value;
                  return (
                    <button
                      key={tier.value}
                      type="button"
                      role="radio"
                      aria-checked={selected}
                      data-testid={`agent-think-${tier.value}`}
                      disabled={streaming}
                      onClick={() => handleThinkingLevelChange(tier.value)}
                      className={`min-h-7 rounded-[6px] px-1 text-[11px] font-medium transition-colors duration-150 ${
                        selected
                          ? "bg-[var(--surface-paper,#ffffff)] text-[var(--accent,#0071e3)] shadow-2xs"
                          : "text-[var(--label-secondary,#6e6e73)] hover:text-[var(--label-primary,#1d1d1f)]"
                      }`}
                    >
                      {tier.label}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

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
      {readiness && readiness.milestones.length > 0 && (() => {
        const readyCount = readiness.milestones.filter((m) => m.status === "ready").length;
        const totalCount = readiness.milestones.length;
        const currentStep =
          readiness.milestones.find((m) => m.status === "current") ??
          readiness.milestones.find((m) => m.status !== "ready") ??
          readiness.milestones[totalCount - 1];
        const nextAction = currentStep?.actions?.[0];
        return (
          <section
            data-testid="agent-readiness-stepper"
            aria-label="项目 0 到 1 准备度进度"
            className="shrink-0 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] text-[11px]"
          >
            <div className="flex items-center justify-between gap-1.5 px-2.5 py-1.5">
              <button
                type="button"
                aria-expanded={readinessExpanded}
                onClick={() => setReadinessExpanded((v) => !v)}
                className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
              >
                <ChevronRight
                  size={12}
                  aria-hidden="true"
                  className={`shrink-0 text-[var(--label-tertiary)] transition-transform duration-150 ${
                    readinessExpanded ? "rotate-90" : ""
                  }`}
                />
                <span className="shrink-0 font-semibold text-[var(--label-primary)]">
                  0→1 进度
                </span>
                <span className="shrink-0 rounded-full bg-[var(--surface-secondary)] px-1.5 py-0.2 text-[10px] font-medium text-[var(--label-secondary)] tabular-nums">
                  {readyCount}/{totalCount}
                </span>
                {currentStep && (
                  <span className="truncate text-[var(--label-secondary)]">
                    · {currentStep.title}
                  </span>
                )}
              </button>
              {!readinessExpanded && nextAction && (
                <button
                  type="button"
                  onClick={() => executeUiAction(nextAction)}
                  className="shrink-0 rounded-md bg-[var(--accent-tint)] px-2 py-0.5 text-[10.5px] font-medium text-[var(--accent)] transition-colors hover:bg-[var(--accent)] hover:text-white"
                >
                  {nextAction.label}
                </button>
              )}
            </div>

            {readinessExpanded && (
              <div className="space-y-2 border-t border-[var(--sep-hairline)] px-2.5 py-2">
                <ol className="space-y-1.5">
                  {readiness.milestones.map((m) => {
                    const isReady = m.status === "ready";
                    const isCurrent = m.status === "current";
                    return (
                      <li key={m.id} className="space-y-1">
                        <div className="flex items-start gap-1.5">
                          {isReady ? (
                            <CheckCircle2 size={13} aria-hidden="true" className="mt-0.5 shrink-0 text-[var(--status-ok)]" />
                          ) : isCurrent ? (
                            <Circle size={13} aria-hidden="true" className="mt-0.5 shrink-0 text-[var(--accent)]" />
                          ) : (
                            <Lock size={12} aria-hidden="true" className="mt-0.5 shrink-0 text-[var(--label-tertiary)]" />
                          )}
                          <div className="min-w-0 flex-1">
                            <div
                              className={`font-medium ${
                                isCurrent
                                  ? "text-[var(--label-primary)]"
                                  : isReady
                                  ? "text-[var(--label-secondary)]"
                                  : "text-[var(--label-tertiary)]"
                              }`}
                            >
                              {m.title}
                            </div>
                            {m.detail && (
                              <div className="text-[10.5px] leading-snug text-[var(--label-secondary)]">
                                {m.detail}
                              </div>
                            )}
                            {Array.isArray(m.actions) && m.actions.length > 0 && !isReady && (
                              <div className="mt-1 flex flex-wrap gap-1">
                                {m.actions.map((act, idx) => (
                                  <button
                                    key={act.action_id || `${m.id}-act-${idx}`}
                                    type="button"
                                    onClick={() => executeUiAction(act)}
                                    className={`rounded-md px-2 py-0.5 text-[10.5px] font-medium transition-colors ${
                                      act.primary ?? idx === 0
                                        ? "bg-[var(--accent)] text-white hover:bg-[var(--accent-hover)]"
                                        : "border border-[var(--sep-strong)] bg-[var(--surface-canvas)] text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]"
                                    }`}
                                  >
                                    {act.label}
                                  </button>
                                ))}
                              </div>
                            )}
                          </div>
                        </div>
                      </li>
                    );
                  })}
                </ol>

                {Array.isArray(readiness.blockers) && readiness.blockers.length > 0 && (
                  <div className="space-y-1.5 pt-1">
                    {readiness.blockers.map((blocker, idx) => (
                      <ActionableBlockerCard
                        key={blocker.card_id || `readiness-blocker-${idx}`}
                        severity={blocker.severity ?? "warning"}
                        title={blocker.title}
                        message={blocker.summary}
                        actions={blocker.actions}
                        compact
                      />
                    ))}
                  </div>
                )}
              </div>
            )}
          </section>
        );
      })()}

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
            <div className="space-y-2.5 py-1.5" data-testid="agent-empty-quick-tasks">
              {/* Zero-to-One Kickoff Card */}
              <div
                data-testid="agent-kickoff-card"
                className="space-y-2 rounded-[12px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] p-3 shadow-[0_1px_2px_rgba(0,0,0,0.03)]"
              >
                <div className="flex items-center gap-1.5">
                  <Sparkles size={13} aria-hidden="true" className="shrink-0 text-[var(--accent)]" />
                  <span className="text-[12.5px] font-semibold text-[var(--label-primary)]">
                    从零开始规划作业
                  </span>
                </div>
                <p className="text-[11px] leading-relaxed text-[var(--label-secondary)]">
                  选择起点，先查清范围与资料，再比较可定位的方案。
                </p>
                <div className="grid grid-cols-1 gap-1.5">
                  <button
                    type="button"
                    data-testid="kickoff-city-btn"
                    disabled={streaming || !!busy}
                    onClick={() => {
                      const starter = "请帮我从零启动规划项目，基地位于：";
                      setGoalInput(starter);
                      window.requestAnimationFrame(() => {
                        const el = goalInputRef.current;
                        if (el) {
                          el.focus({ preventScroll: true });
                          el.setSelectionRange(starter.length, starter.length);
                        }
                      });
                    }}
                    className="flex items-center gap-2 rounded-[8px] border border-[var(--accent)]/25 bg-[var(--accent-tint)] px-2.5 py-2 text-left text-[12px] font-medium text-[var(--accent)] transition-colors hover:bg-[var(--accent)] hover:text-white disabled:opacity-50"
                  >
                    <MapPin size={13} aria-hidden="true" className="shrink-0" />
                    <span className="flex-1">输入地名开始</span>
                    <ChevronRight size={12} aria-hidden="true" className="shrink-0 opacity-75" />
                  </button>
                  <button
                    type="button"
                    data-testid="kickoff-draw-redline-btn"
                    onClick={() =>
                      executeUiAction({
                        kind: "open_redline_drawer",
                        label: "在地图上画红线",
                        primary: true,
                      })
                    }
                    className="flex items-center gap-2 rounded-[8px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-2.5 py-2 text-left text-[12px] font-medium text-[var(--label-primary)] transition-colors hover:border-[var(--sep-strong)] hover:bg-[var(--surface-secondary)]"
                  >
                    <PenTool size={13} aria-hidden="true" className="shrink-0 text-[var(--accent)]" />
                    <span className="flex-1">在地图上画红线</span>
                    <ChevronRight size={12} aria-hidden="true" className="shrink-0 text-[var(--label-tertiary)]" />
                  </button>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      data-testid="kickoff-import-btn"
                      onClick={() =>
                        executeUiAction({
                          kind: "import_layer",
                          label: "导入规划文件",
                          params: { layer: "boundary" },
                        })
                      }
                      className="flex min-w-0 flex-1 items-center gap-2 rounded-[8px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-2.5 py-2 text-left text-[12px] font-medium text-[var(--label-primary)] transition-colors hover:border-[var(--sep-strong)] hover:bg-[var(--surface-secondary)]"
                    >
                      <Upload size={13} aria-hidden="true" className="shrink-0 text-[var(--accent)]" />
                      <span className="truncate">导入规划文件</span>
                    </button>
                    <button
                      type="button"
                      data-testid="kickoff-data-guide-btn"
                      title="打开无代码规划数据获取指南与 Excel 模板"
                      onClick={() =>
                        executeUiAction({
                          kind: "open_data_guide",
                          label: "查看指南",
                        })
                      }
                      className="inline-flex shrink-0 items-center gap-1 rounded-[8px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2.5 py-2 text-[11.5px] font-medium text-[var(--label-secondary)] transition-colors hover:bg-[var(--surface-secondary)] hover:text-[var(--label-primary)]"
                    >
                      <BookOpen size={12} aria-hidden="true" className="shrink-0 text-[var(--accent)]" />
                      <span>查看指南</span>
                    </button>
                  </div>
                </div>
              </div>

              <div className="space-y-1">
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
                    className="flex w-full items-center justify-between rounded-md border border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2.5 py-1.5 text-left text-[11.5px] text-[var(--label-primary)] hover:bg-[var(--surface-muted)]"
                  >
                    <span className="truncate">{quickPrompt}</span>
                    <ChevronRight size={12} className="shrink-0 text-[var(--label-tertiary)]" />
                  </button>
                ))}
              </div>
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
                            className="rounded border-l-2 border-[var(--accent)]/35 bg-[var(--surface-paper)] px-2 py-1.5 text-[11px] leading-relaxed text-[var(--label-secondary)]"
                          >
                            <MarkdownMessage content={ev.text} compact />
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
                              <ToolResultSummary
                                data={ev.summary}
                                rawLabel="查看原始回执 (JSON)"
                                compact={compact}
                                className="mt-1.5"
                              />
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
                        className="group relative px-0.5 text-[13px] leading-relaxed text-[var(--label-primary)]"
                      >
                        <MarkdownMessage content={ev.markdown} compact={compact} />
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

                  if (ev.type === "ui_action") {
                    return (
                      <div key={ev.id} className="flex flex-wrap items-center gap-1.5 py-0.5">
                        <button
                          type="button"
                          data-testid="agent-ui-action-btn"
                          title={ev.action.description || ev.action.label}
                          onClick={() => executeUiAction(ev.action)}
                          className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[11.5px] font-medium transition-colors ${
                            ev.action.primary
                              ? "bg-[var(--accent)] text-white hover:bg-[var(--accent-hover)]"
                              : "border border-[var(--accent)]/25 bg-[var(--accent-tint)] text-[var(--accent)] hover:bg-[var(--accent)] hover:text-white"
                          }`}
                        >
                          <Sparkles size={12} aria-hidden="true" className="shrink-0" />
                          <span>{ev.action.label}</span>
                        </button>
                      </div>
                    );
                  }

                  if (ev.type === "interactive_card") {
                    return (
                      <ActionableBlockerCard
                        key={ev.id}
                        testId="agent-interactive-card"
                        severity={ev.card.severity ?? "warning"}
                        title={ev.card.title}
                        message={ev.card.summary}
                        actions={ev.card.actions}
                        compact={compact}
                      />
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
                          <ToolResultSummary
                            data={ev.arguments}
                            rawLabel="查看原始参数 (JSON)"
                            compact
                          />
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
          {compact && breakdownParts.length > 0 && (
            <div
              data-testid="agent-token-breakdown"
              className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 px-1 pt-1 text-[10.5px] text-[var(--label-tertiary,#86868b)] tabular-nums"
            >
              {breakdownParts.map((part, idx) => (
                <span key={part.key} className="inline-flex items-center gap-1.5 whitespace-nowrap">
                  {idx > 0 && <span aria-hidden="true">·</span>}
                  <span>{part.text}</span>
                </span>
              ))}
            </div>
          )}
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
          ref={goalInputRef}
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
              {formatModelShortName(activeModelValue, effectiveTextModels)}
              {activeThinkingOption && !activeThinkingOption.is_default
                ? ` · ${activeThinkingOption.label}`
                : ""}
            </span>
            <span
              className="truncate text-[var(--label-tertiary)]"
              title={`@${project.project}`}
            >
              @{project.project}
            </span>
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
