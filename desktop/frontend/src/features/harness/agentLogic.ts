import type { GeoJsonFeature, GeoJsonFeatureCollection } from "../../types/api";
import type { InteractiveCardSpec, UiAction, UiActionKind } from "../../utils/uiActionBus";
import {
  normalizeTokenUsage,
  type TokenUsageMetrics,
} from "../../utils/textModelCatalog.ts";

export type AgentProviderMode =
  | "auto"
  | "gemini_direct"
  | "urbandraw_relay"
  | "deepseek"
  | "custom_openai";

export type AgentMode =
  | "general"
  | "urban_renewal"
  | "parcel_massing"
  | "rural_village";

export type AgentPermissionPreset = "balanced" | "read_only" | "auto_sandbox";

export type AgentRiskLevel =
  | "read_only"
  | "proposal_write"
  | "workspace_write"
  | "external_write"
  | "paid_media";

export type AgentSseEventType =
  | "turn_start"
  | "thought"
  | "thought_delta"
  | "reasoning"
  | "assistant_delta"
  | "tool_call"
  | "approval_required"
  | "tool_result"
  | "overlay_update"
  | "ui_action"
  | "interactive_card"
  | "compaction"
  | "soft_pause"
  | "turn_complete"
  | "error";

export type AgentEnhancerKey =
  | "momepy"
  | "ladybug_core"
  | "pyswmm"
  | "osmnx"
  | "transbigdata";

export type AgentStatusTone = "neutral" | "accent" | "ok" | "warn" | "err";

export const DEFAULT_AGENT_MODEL = "gemini-helium";
export const DEFAULT_AGENT_MODE: AgentMode = "general";

export interface QueuedAgentPrompt {
  text: string;
  nonce: number;
}

/**
 * Pure queue helper for draining external `ud:send-agent-prompt` dispatches
 * that arrive before AgentSessionPane becomes active/idle.
 */
export function takePendingAgentPrompt(
  pending: QueuedAgentPrompt | null | undefined,
  opts: { active: boolean; streaming: boolean; busy: boolean; lastConsumedNonce: number | null },
): QueuedAgentPrompt | null {
  if (!opts.active || opts.streaming || opts.busy) return null;
  if (!pending || !pending.text.trim()) return null;
  if (opts.lastConsumedNonce === pending.nonce) return null;
  return { text: pending.text.trim(), nonce: pending.nonce };
}

export interface AgentOptionItem<T extends string = string> {
  value: T;
  label: string;
  description: string;
}

/**
 * Strictly L5-A Agent provider options — intentionally ZERO ollama_local option.
 */
export const AGENT_PROVIDER_OPTIONS: ReadonlyArray<AgentOptionItem<AgentProviderMode>> = [
  {
    value: "auto",
    label: "智能路由",
    description: "依据当前配置与课程策略自动选择可用模型通道",
  },
  {
    value: "gemini_direct",
    label: "Gemini 直连 (Helium/Neon/Carbon)",
    description: "原生工具调用与多模态视觉审图",
  },
  {
    value: "urbandraw_relay",
    label: "UrbanDraw 校园网中转",
    description: "校园网直连人民币实时计费，支持工具调用与视觉审图",
  },
  {
    value: "deepseek",
    label: "DeepSeek",
    description: "经济型纯文本推理与工具调用",
  },
  {
    value: "custom_openai",
    label: "自定义 OpenAI 接口",
    description: "连接用户自建或教学指定的 OpenAI 兼容服务端点",
  },
];

export const AGENT_PROVIDER_LABELS: Record<AgentProviderMode, string> = {
  auto: "智能路由",
  gemini_direct: "Gemini 直连 (Helium/Neon/Carbon)",
  urbandraw_relay: "UrbanDraw 校园网中转",
  deepseek: "DeepSeek",
  custom_openai: "自定义 OpenAI 接口",
};

export interface AgentModelOption {
  value: string;
  label: string;
  providers: ReadonlyArray<AgentProviderMode>;
  supportsVision: boolean;
}

export const AGENT_MODEL_OPTIONS: ReadonlyArray<AgentModelOption> = [
  {
    value: "gemini-helium",
    label: "Gemini Helium（默认 · 多模态）",
    providers: ["auto", "gemini_direct", "urbandraw_relay"],
    supportsVision: true,
  },
  {
    value: "gemini-4-neon",
    label: "Gemini 4 Neon（深度推理）",
    providers: ["auto", "gemini_direct", "urbandraw_relay"],
    supportsVision: true,
  },
  {
    value: "gemini-4-carbon",
    label: "Gemini 4 Carbon（旗舰）",
    providers: ["auto", "gemini_direct", "urbandraw_relay"],
    supportsVision: true,
  },
  {
    value: "deepseek-chat",
    label: "DeepSeek Chat（经济纯文本）",
    providers: ["auto", "deepseek"],
    supportsVision: false,
  },
  {
    value: "deepseek-flash",
    label: "DeepSeek Flash（极速高性价比）",
    providers: ["auto", "urbandraw_relay", "deepseek"],
    supportsVision: false,
  },
];

export const AGENT_MODE_OPTIONS: ReadonlyArray<AgentOptionItem<AgentMode>> = [
  {
    value: "general",
    label: "通用规划",
    description: "默认挂载感知与诊断工具包，按需动态加载其他专业包",
  },
  {
    value: "urban_renewal",
    label: "城市更新",
    description: "聚焦存量体检、街段诊断与空间更新策略",
  },
  {
    value: "parcel_massing",
    label: "地块强排",
    description: "默认挂载体块推敲与日照/消防/三线等法定校核工具",
  },
  {
    value: "rural_village",
    label: "村庄规划",
    description: "默认挂载村庄规划、三区三线与海绵径流校核工具",
  },
];

export const AGENT_PERMISSION_OPTIONS: ReadonlyArray<AgentOptionItem<AgentPermissionPreset>> = [
  {
    value: "balanced",
    label: "平衡审批",
    description: "自动执行只读分析。写草案、改工程、外部写入和付费媒体需审批。",
  },
  {
    value: "read_only",
    label: "只读勘察",
    description: "仅允许只读工具。云端文本服务仍可能计费。",
  },
  {
    value: "auto_sandbox",
    label: "沙箱自动",
    description: "可自动写入草案和当前工程，请先备份。外部写入和付费媒体仍需审批。",
  },
];

export const AGENT_RISK_BADGES: Record<
  AgentRiskLevel,
  { label: string; tone: AgentStatusTone; hint: string }
> = {
  read_only: {
    label: "只读",
    tone: "ok",
    hint: "不修改现状库或方案库",
  },
  proposal_write: {
    label: "方案写入",
    tone: "warn",
    hint: "写入独立提案库或导出文件",
  },
  workspace_write: {
    label: "工程写入",
    tone: "warn",
    hint: "通过受控服务接口写入当前工程数据或台账",
  },
  external_write: {
    label: "外部写入",
    tone: "err",
    hint: "提交正式台账或外部工程接口，始终建议人工复核",
  },
  paid_media: {
    label: "付费媒体",
    tone: "accent",
    hint: "调用计费图像/视频生成服务",
  },
};

export const AGENT_PACK_LABELS: Record<string, string> = {
  pack_meta: "工具发现",
  pack_workspace_bootstrap: "工程建库",
  pack_data_acquisition: "数据获取",
  pack_core_workflow_stages: "核心流程",
  pack_aigc_studio: "AIGC 渲染",
  pack_ui_navigation: "界面联动",
  pack_perception: "场地感知",
  pack_diagnosis: "定量诊断",
  pack_editing_massing: "体块推敲",
  pack_statutory: "法定校核",
  pack_strategy_collab: "策略协商",
  pack_visual_delivery: "可视化交付",
};

export const AGENT_ENHANCER_LABELS: Record<AgentEnhancerKey, string> = {
  momepy: "momepy",
  ladybug_core: "ladybug_core",
  pyswmm: "pyswmm",
  osmnx: "osmnx",
  transbigdata: "transbigdata",
};

export const AGENT_ENHANCER_KEYS: ReadonlyArray<AgentEnhancerKey> = [
  "momepy",
  "ladybug_core",
  "pyswmm",
  "osmnx",
  "transbigdata",
];

export function modelsForProvider(provider: AgentProviderMode): AgentModelOption[] {
  if (provider === "custom_openai") return [];
  return AGENT_MODEL_OPTIONS.filter((m) => m.providers.includes(provider));
}

export function defaultModelForProvider(provider: AgentProviderMode): string {
  if (provider === "deepseek") return "deepseek-chat";
  if (provider === "custom_openai") return "";
  return DEFAULT_AGENT_MODEL;
}

export function supportsVisionModel(provider: AgentProviderMode, model: string): boolean {
  if (provider === "deepseek") return false;
  if (provider === "custom_openai") return false;
  const trimmed = String(model || "").trim().toLowerCase();
  if (!trimmed) return true;
  if (trimmed.includes("deepseek")) return false;
  const found = AGENT_MODEL_OPTIONS.find((m) => m.value === trimmed);
  if (found) return found.supportsVision;
  return trimmed.includes("gemini");
}

export function packDisplayName(packId: string, fallbackTitle?: string | null): string {
  if (fallbackTitle && fallbackTitle.trim()) return fallbackTitle.trim();
  return AGENT_PACK_LABELS[packId] || packId;
}

export function riskBadgeMeta(risk: string | null | undefined): {
  label: string;
  tone: AgentStatusTone;
  hint: string;
} {
  const key = String(risk ?? "").toLowerCase() as AgentRiskLevel;
  return (
    AGENT_RISK_BADGES[key] || {
      label: risk ? String(risk) : "未标注",
      tone: "neutral",
      hint: "未登记风险级别",
    }
  );
}

export function guardDecisionLabel(decision: string | null | undefined): string {
  switch (String(decision ?? "").toLowerCase()) {
    case "approve":
      return "允许执行";
    case "ask":
      return "需人工审批";
    case "deny":
      return "策略拦截";
    case "abstain":
      return "弃权";
    default:
      return decision ? String(decision) : "—";
  }
}

export function agentStatusMeta(status: string | null | undefined): {
  label: string;
  tone: AgentStatusTone;
} {
  switch (String(status ?? "").toLowerCase()) {
    case "running":
      return { label: "推演中", tone: "accent" };
    case "waiting_approval":
      return { label: "待人工审批", tone: "warn" };
    case "waiting_continue":
      return { label: "已软暂停", tone: "warn" };
    case "paused_doom_loop":
      return { label: "循环熔断暂停", tone: "err" };
    case "completed":
    case "ok":
    case "succeeded":
      return { label: "已完成", tone: "ok" };
    case "cancelled":
    case "canceled":
      return { label: "已取消", tone: "neutral" };
    case "blocked":
      return { label: "规则阻断", tone: "err" };
    case "insufficient_data":
      return { label: "数据不足", tone: "warn" };
    case "failed":
    case "error":
      return { label: "执行异常", tone: "err" };
    case "denied":
      return { label: "已拒绝", tone: "neutral" };
    case "idle":
    default:
      return { label: status ? String(status) : "就绪", tone: "neutral" };
  }
}

export function formatAgentCostMeter(
  totalTokens: number | null | undefined,
  totalCostCny: number | null | undefined,
  softBudgetCny?: number | null,
): {
  tokensText: string;
  costText: string;
  display: string;
  overSoftBudget: boolean;
} {
  const hasTokens = typeof totalTokens === "number" && Number.isFinite(totalTokens);
  const hasCost = typeof totalCostCny === "number" && Number.isFinite(totalCostCny);
  const tokensText = hasTokens ? Math.max(0, Math.round(totalTokens)).toLocaleString("zh-CN") : "0";
  const costText = hasCost ? `¥${Math.max(0, totalCostCny).toFixed(4)}` : "¥0.0000";
  const overSoftBudget =
    hasCost &&
    typeof softBudgetCny === "number" &&
    Number.isFinite(softBudgetCny) &&
    softBudgetCny > 0 &&
    totalCostCny >= softBudgetCny;
  return {
    tokensText,
    costText,
    display: `${tokensText} tokens · ${costText}`,
    overSoftBudget,
  };
}

export function countLoadedTools(
  packs: ReadonlyArray<{ pack_id: string; tool_count?: number; tools?: ReadonlyArray<unknown> }>,
  loadedPackIds: ReadonlyArray<string>,
  explicitTotal?: number | null,
): { loadedCount: number; totalCount: number } {
  const loadedSet = new Set(loadedPackIds);
  let loadedCount = 0;
  let computedTotal = 0;
  for (const pack of packs) {
    const count =
      typeof pack.tool_count === "number" && Number.isFinite(pack.tool_count)
        ? pack.tool_count
        : Array.isArray(pack.tools)
        ? pack.tools.length
        : 0;
    computedTotal += count;
    if (loadedSet.has(pack.pack_id)) {
      loadedCount += count;
    }
  }
  const totalCount =
    typeof explicitTotal === "number" && Number.isFinite(explicitTotal) && explicitTotal > 0
      ? explicitTotal
      : computedTotal;
  return { loadedCount, totalCount };
}

function overlayFeatureIdentity(f: GeoJsonFeature): string | null {
  const p = f?.properties ?? {};
  const raw = p.feature_ref ?? p.corridor_ref ?? p.building_id ?? p.parcel_id ?? f.id;
  if (raw === undefined || raw === null) return null;
  const s = String(raw).trim();
  return s || null;
}

function toFeatureArray(value: unknown): GeoJsonFeature[] {
  if (!value || typeof value !== "object") return [];
  const obj = value as { type?: string; features?: unknown[]; geometry?: unknown };
  if (obj.type === "FeatureCollection" && Array.isArray(obj.features)) {
    return obj.features.filter(
      (item): item is GeoJsonFeature =>
        Boolean(item && typeof item === "object" && (item as GeoJsonFeature).geometry?.coordinates),
    );
  }
  if (obj.type === "Feature" && obj.geometry) {
    return [obj as unknown as GeoJsonFeature];
  }
  return [];
}

export function mergeAgentOverlays(
  existing: GeoJsonFeatureCollection | null | undefined,
  incoming: unknown,
): GeoJsonFeatureCollection | null {
  const incomingFeatures = toFeatureArray(incoming);
  const existingFeatures = toFeatureArray(existing);
  if (existingFeatures.length === 0 && incomingFeatures.length === 0) {
    return null;
  }
  if (incomingFeatures.length === 0) {
    return { type: "FeatureCollection", features: existingFeatures };
  }

  const incomingIds = new Set<string>();
  const normalizedIncoming: GeoJsonFeature[] = incomingFeatures.map((f, idx) => {
    const props = { ...(f.properties ?? {}) };
    const id = overlayFeatureIdentity(f) ?? `agent_feat_${idx + 1}`;
    props.feature_ref = String(props.feature_ref ?? id);
    incomingIds.add(props.feature_ref);
    return {
      type: "Feature",
      id: f.id ?? props.feature_ref,
      geometry: f.geometry,
      properties: props,
    };
  });

  const keptExisting = existingFeatures.filter((f) => {
    const id = overlayFeatureIdentity(f);
    return !id || !incomingIds.has(id);
  });

  return {
    type: "FeatureCollection",
    features: [...keptExisting, ...normalizedIncoming],
  };
}

export interface AgentToolCallEntry {
  call_id: string;
  tool_name: string;
  pack_id?: string | null;
  risk_level?: string | null;
  arguments?: Record<string, unknown> | null;
  status: string;
  guard_decision?: string | null;
  reason_code?: string | null;
  receipt_id?: string | null;
  duration_ms?: number | null;
  summary?: Record<string, unknown> | null;
  overlay_summary?: Record<string, unknown> | null;
  turn_index?: number | null;
}

export interface AgentApprovalEntry {
  approval_id: string;
  call_id: string;
  tool_name: string;
  risk_level: string;
  arguments?: Record<string, unknown> | null;
  preview_summary?: string | null;
  estimated_cost_cny?: number | null;
  status: string;
  decision_note?: string | null;
}

export type AgentTimelineItem =
  | { id: string; kind: "user_message"; content: string }
  | { id: string; kind: "thought"; content: string; durationMs?: number }
  | { id: string; kind: "assistant_message"; content: string; streaming?: boolean }
  | { id: string; kind: "tool_call"; call_id: string }
  | { id: string; kind: "approval"; approval_id: string }
  | { id: string; kind: "ui_action"; action: UiAction }
  | { id: string; kind: "interactive_card"; card: InteractiveCardSpec }
  | { id: string; kind: "compaction"; message: string; retainedReceipts: number }
  | { id: string; kind: "soft_pause"; message: string }
  | { id: string; kind: "doom_loop"; message: string }
  | { id: string; kind: "error"; message: string };

export interface AgentStreamState {
  status: string;
  turnCount: number;
  totalTokens: number;
  totalCostCny: number;
  tokenBreakdown: TokenUsageMetrics | null;
  lastTurnUsage: TokenUsageMetrics | null;
  loadedPacks: string[];
  activeAssistantId: string | null;
  timeline: AgentTimelineItem[];
  toolCalls: Record<string, AgentToolCallEntry>;
  approvals: Record<string, AgentApprovalEntry>;
  overlayGeoJson: GeoJsonFeatureCollection | null;
  compactionCount: number;
  lastCompactionMessage: string | null;
  softPauseMessage: string | null;
  doomLoopMessage: string | null;
  lastError: string | null;
}

export interface AgentStreamEventInput {
  type: AgentSseEventType | string;
  data?: Record<string, unknown> | null;
}

export function createInitialAgentStreamState(): AgentStreamState {
  return {
    status: "idle",
    turnCount: 0,
    totalTokens: 0,
    totalCostCny: 0,
    tokenBreakdown: null,
    lastTurnUsage: null,
    loadedPacks: [],
    activeAssistantId: null,
    timeline: [],
    toolCalls: {},
    approvals: {},
    overlayGeoJson: null,
    compactionCount: 0,
    lastCompactionMessage: null,
    softPauseMessage: null,
    doomLoopMessage: null,
    lastError: null,
  };
}

function asNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.map((v) => String(v)).filter(Boolean);
}

const VALID_UI_ACTION_KINDS = new Set<UiActionKind>([
  "open_redline_drawer",
  "import_layer",
  "fetch_base_data",
  "navigate",
  "fly_to",
  "open_plot_drawer",
  "select_target_plot",
  "open_settings",
  "open_data_guide",
  "load_demo_case",
  "send_agent_prompt",
]);

function normalizeUiAction(raw: unknown): UiAction | null {
  const obj = asRecord(raw);
  if (!obj) return null;
  const kind = String(obj.kind ?? "").trim() as UiActionKind;
  if (!VALID_UI_ACTION_KINDS.has(kind)) return null;
  const label = String(obj.label ?? "").trim();
  if (!label) return null;
  const params = asRecord(obj.params ?? obj.payload);
  return {
    ...(typeof obj.action_id === "string" && obj.action_id.trim() ? { action_id: obj.action_id.trim() } : {}),
    kind,
    label,
    ...(typeof obj.description === "string" && obj.description.trim() ? { description: obj.description.trim() } : {}),
    ...(typeof obj.primary === "boolean" ? { primary: obj.primary } : {}),
    ...(params ? { params } : {}),
  };
}

function normalizeInteractiveCard(raw: unknown): InteractiveCardSpec | null {
  const obj = asRecord(raw);
  if (!obj) return null;
  const title = String(obj.title ?? "").trim();
  const summary = String(obj.summary ?? obj.message ?? "").trim();
  if (!title && !summary) return null;
  const rawSeverity = String(obj.severity ?? "warning").toLowerCase();
  const severity: InteractiveCardSpec["severity"] =
    rawSeverity === "info" || rawSeverity === "warning" || rawSeverity === "error" || rawSeverity === "success"
      ? rawSeverity
      : "warning";
  const actions: UiAction[] = Array.isArray(obj.actions)
    ? obj.actions.map(normalizeUiAction).filter((a): a is UiAction => a !== null)
    : [];
  return {
    ...(typeof obj.card_id === "string" && obj.card_id.trim() ? { card_id: obj.card_id.trim() } : {}),
    ...(typeof obj.card_type === "string" && obj.card_type.trim() ? { card_type: obj.card_type.trim() } : {}),
    severity,
    title: title || "操作指引",
    summary: summary || title,
    ...(typeof obj.missing_milestone === "string" && obj.missing_milestone.trim()
      ? { missing_milestone: obj.missing_milestone.trim() }
      : {}),
    actions,
  };
}

export function appendUserGoalToState(state: AgentStreamState, goal: string): AgentStreamState {
  const content = goal.trim();
  if (!content) return state;
  return {
    ...state,
    status: "running",
    softPauseMessage: null,
    doomLoopMessage: null,
    lastError: null,
    timeline: [
      ...state.timeline,
      { id: `u-${Date.now()}-${state.timeline.length}`, kind: "user_message", content },
    ],
  };
}

export function reduceAgentStreamEvent(
  state: AgentStreamState,
  event: AgentStreamEventInput,
): AgentStreamState {
  const payload = asRecord(event.data) ?? {};
  const type = String(event.type || "").toLowerCase();

  switch (type) {
    case "turn_start": {
      const turnIdx = asNumber(payload.turn_index ?? payload.turn_count);
      const loaded = asStringArray(payload.loaded_packs);
      return {
        ...state,
        status: "running",
        turnCount: turnIdx != null ? Math.max(state.turnCount, turnIdx) : state.turnCount,
        loadedPacks: loaded.length > 0 ? loaded : state.loadedPacks,
        activeAssistantId: null,
        lastError: null,
      };
    }

    case "thought":
    case "thought_delta":
    case "reasoning": {
      const chunk = String(payload.delta ?? payload.thought ?? payload.text ?? payload.content ?? "");
      if (!chunk) return state;
      const durationMs = asNumber(payload.duration_ms) ?? undefined;
      const last = state.timeline[state.timeline.length - 1];
      if (last && last.kind === "thought") {
        const nextTimeline = [...state.timeline];
        nextTimeline[nextTimeline.length - 1] = {
          ...last,
          content: type === "thought" ? chunk : last.content + chunk,
          durationMs: durationMs ?? last.durationMs,
        };
        return { ...state, status: "running", timeline: nextTimeline };
      }
      return {
        ...state,
        status: "running",
        timeline: [
          ...state.timeline,
          { id: `th-${state.turnCount}-${state.timeline.length}`, kind: "thought", content: chunk, durationMs },
        ],
      };
    }

    case "assistant_delta": {
      const delta = String(payload.delta ?? payload.text ?? payload.chunk ?? payload.content ?? "");
      if (!delta) return state;
      const targetId =
        state.activeAssistantId ?? `a-${state.turnCount}-${state.timeline.length}`;
      const existingIdx = state.timeline.findIndex(
        (item) => item.kind === "assistant_message" && item.id === targetId,
      );
      if (existingIdx >= 0) {
        const nextTimeline = [...state.timeline];
        const cur = nextTimeline[existingIdx];
        if (cur.kind === "assistant_message") {
          nextTimeline[existingIdx] = {
            ...cur,
            content: cur.content + delta,
            streaming: true,
          };
        }
        return { ...state, status: "running", activeAssistantId: targetId, timeline: nextTimeline };
      }
      return {
        ...state,
        status: "running",
        activeAssistantId: targetId,
        timeline: [
          ...state.timeline,
          { id: targetId, kind: "assistant_message", content: delta, streaming: true },
        ],
      };
    }

    case "tool_call": {
      const callId = String(payload.call_id ?? payload.id ?? `call-${Object.keys(state.toolCalls).length + 1}`);
      const toolName = String(payload.tool_name ?? payload.name ?? "unknown_tool");
      const entry: AgentToolCallEntry = {
        call_id: callId,
        tool_name: toolName,
        pack_id: payload.pack_id != null ? String(payload.pack_id) : state.toolCalls[callId]?.pack_id ?? null,
        risk_level:
          payload.risk_level != null ? String(payload.risk_level) : state.toolCalls[callId]?.risk_level ?? null,
        arguments: asRecord(payload.arguments) ?? state.toolCalls[callId]?.arguments ?? null,
        status: String(payload.status ?? "running"),
        guard_decision:
          payload.guard_decision != null
            ? String(payload.guard_decision)
            : state.toolCalls[callId]?.guard_decision ?? null,
        turn_index: asNumber(payload.turn_index) ?? state.turnCount,
      };
      const alreadyInTimeline = state.timeline.some(
        (item) => item.kind === "tool_call" && item.call_id === callId,
      );
      return {
        ...state,
        status: "running",
        activeAssistantId: null,
        toolCalls: { ...state.toolCalls, [callId]: { ...state.toolCalls[callId], ...entry } },
        timeline: alreadyInTimeline
          ? state.timeline
          : [...state.timeline, { id: `tc-${callId}`, kind: "tool_call", call_id: callId }],
      };
    }

    case "approval_required": {
      const approvalId = String(
        payload.approval_id ?? payload.id ?? `appr-${Object.keys(state.approvals).length + 1}`,
      );
      const callId = String(payload.call_id ?? approvalId);
      const toolName = String(payload.tool_name ?? payload.name ?? "unknown_tool");
      const riskLevel = String(payload.risk_level ?? "proposal_write");
      const approval: AgentApprovalEntry = {
        approval_id: approvalId,
        call_id: callId,
        tool_name: toolName,
        risk_level: riskLevel,
        arguments: asRecord(payload.arguments),
        preview_summary:
          payload.preview_summary != null ? String(payload.preview_summary) : null,
        estimated_cost_cny: asNumber(payload.estimated_cost_cny),
        status: "pending",
      };
      const existingCall = state.toolCalls[callId];
      const nextCalls = {
        ...state.toolCalls,
        [callId]: {
          call_id: callId,
          tool_name: toolName,
          pack_id: existingCall?.pack_id ?? (payload.pack_id != null ? String(payload.pack_id) : null),
          risk_level: riskLevel,
          arguments: approval.arguments ?? existingCall?.arguments ?? null,
          status: "waiting_approval",
          guard_decision: "ask",
          reason_code: existingCall?.reason_code ?? null,
          receipt_id: existingCall?.receipt_id ?? null,
          duration_ms: existingCall?.duration_ms ?? null,
          summary: existingCall?.summary ?? null,
          overlay_summary: existingCall?.overlay_summary ?? null,
        },
      };
      const hasCard = state.timeline.some(
        (item) => item.kind === "approval" && item.approval_id === approvalId,
      );
      return {
        ...state,
        status: "waiting_approval",
        activeAssistantId: null,
        toolCalls: nextCalls,
        approvals: { ...state.approvals, [approvalId]: approval },
        timeline: hasCard
          ? state.timeline
          : [...state.timeline, { id: `ap-${approvalId}`, kind: "approval", approval_id: approvalId }],
      };
    }

    case "tool_result": {
      const callId = String(payload.call_id ?? payload.id ?? "");
      const prev = callId ? state.toolCalls[callId] : undefined;
      const toolName = String(payload.tool_name ?? prev?.tool_name ?? "unknown_tool");
      const nextEntry: AgentToolCallEntry = {
        call_id: callId || `call-${Object.keys(state.toolCalls).length + 1}`,
        tool_name: toolName,
        pack_id: payload.pack_id != null ? String(payload.pack_id) : prev?.pack_id ?? null,
        risk_level: payload.risk_level != null ? String(payload.risk_level) : prev?.risk_level ?? null,
        arguments: prev?.arguments ?? asRecord(payload.arguments),
        status: String(payload.status ?? "ok"),
        guard_decision:
          payload.guard_decision != null ? String(payload.guard_decision) : prev?.guard_decision ?? null,
        reason_code: payload.reason_code != null ? String(payload.reason_code) : prev?.reason_code ?? null,
        receipt_id: payload.receipt_id != null ? String(payload.receipt_id) : prev?.receipt_id ?? null,
        duration_ms: asNumber(payload.duration_ms) ?? prev?.duration_ms ?? null,
        summary: asRecord(payload.result_summary ?? payload.summary) ?? prev?.summary ?? null,
        overlay_summary: asRecord(payload.overlay_summary) ?? prev?.overlay_summary ?? null,
      };
      const nextLoaded = asStringArray(payload.loaded_packs);
      const nextOverlay = payload.overlay_geojson
        ? mergeAgentOverlays(state.overlayGeoJson, payload.overlay_geojson)
        : state.overlayGeoJson;

      // Mark any matching pending approval resolved if tool executed/denied
      let nextApprovals = state.approvals;
      for (const [aid, appr] of Object.entries(state.approvals)) {
        if (appr.call_id === nextEntry.call_id && appr.status === "pending") {
          nextApprovals = {
            ...nextApprovals,
            [aid]: {
              ...appr,
              status: nextEntry.status === "blocked" || nextEntry.guard_decision === "deny" ? "denied" : "approved",
            },
          };
        }
      }

      const alreadyInTimeline = state.timeline.some(
        (item) => item.kind === "tool_call" && item.call_id === nextEntry.call_id,
      );
      return {
        ...state,
        status: "running",
        toolCalls: { ...state.toolCalls, [nextEntry.call_id]: nextEntry },
        approvals: nextApprovals,
        loadedPacks: nextLoaded.length > 0 ? nextLoaded : state.loadedPacks,
        overlayGeoJson: nextOverlay,
        timeline: alreadyInTimeline
          ? state.timeline
          : [...state.timeline, { id: `tc-${nextEntry.call_id}`, kind: "tool_call", call_id: nextEntry.call_id }],
      };
    }

    case "overlay_update": {
      const geojson = payload.overlay_geojson ?? payload.geojson ?? payload.features;
      const merged = mergeAgentOverlays(state.overlayGeoJson, geojson);
      return { ...state, overlayGeoJson: merged };
    }

    case "ui_action": {
      const action = normalizeUiAction(payload.action ?? payload);
      if (!action) return state;
      const dedupeKey = action.action_id ? `uia-${action.action_id}` : null;
      if (dedupeKey && state.timeline.some((item) => item.id === dedupeKey)) {
        return state;
      }
      return {
        ...state,
        timeline: [
          ...state.timeline,
          {
            id: dedupeKey ?? `uia-${state.turnCount}-${state.timeline.length}`,
            kind: "ui_action",
            action,
          },
        ],
      };
    }

    case "interactive_card": {
      const card = normalizeInteractiveCard(payload.card ?? payload);
      if (!card) return state;
      const dedupeKey = card.card_id ? `ic-${card.card_id}` : null;
      if (dedupeKey && state.timeline.some((item) => item.id === dedupeKey)) {
        return state;
      }
      return {
        ...state,
        timeline: [
          ...state.timeline,
          {
            id: dedupeKey ?? `ic-${state.turnCount}-${state.timeline.length}`,
            kind: "interactive_card",
            card,
          },
        ],
      };
    }

    case "compaction": {
      const retained = asNumber(payload.retained_receipts ?? payload.receipt_count) ?? 0;
      const message = String(
        payload.message ??
          payload.summary ??
          `上下文已自动压缩为回执摘要（保留 ${retained} 条历史回执）`,
      );
      return {
        ...state,
        compactionCount: state.compactionCount + 1,
        lastCompactionMessage: message,
        timeline: [
          ...state.timeline,
          {
            id: `cmp-${state.compactionCount + 1}-${state.timeline.length}`,
            kind: "compaction",
            message,
            retainedReceipts: retained,
          },
        ],
      };
    }

    case "soft_pause": {
      const message = String(
        payload.message ?? payload.reason ?? "已达到软性检查点或预算提醒，可核查进展后一键继续执行。",
      );
      const totalTokens = asNumber(payload.total_tokens);
      const totalCostCny = asNumber(payload.total_cost_cny);
      const nextBreakdown = normalizeTokenUsage(payload.token_breakdown);
      const nextTurnUsage = normalizeTokenUsage(payload.usage);
      return {
        ...state,
        status: "waiting_continue",
        activeAssistantId: null,
        totalTokens: totalTokens != null ? totalTokens : state.totalTokens,
        totalCostCny: totalCostCny != null ? totalCostCny : state.totalCostCny,
        tokenBreakdown: nextBreakdown ?? state.tokenBreakdown,
        lastTurnUsage: nextTurnUsage ?? state.lastTurnUsage,
        softPauseMessage: message,
        timeline: [
          ...state.timeline,
          { id: `sp-${state.timeline.length}`, kind: "soft_pause", message },
        ],
      };
    }

    case "turn_complete": {
      const nextStatus = String(payload.status ?? "completed");
      const totalTokens = asNumber(payload.total_tokens);
      const totalCostCny = asNumber(payload.total_cost_cny);
      const turnCount = asNumber(payload.turn_count);
      const loaded = asStringArray(payload.loaded_packs);
      const nextBreakdown = normalizeTokenUsage(payload.token_breakdown);
      const nextTurnUsage = normalizeTokenUsage(payload.usage);
      const finalText = String(payload.assistant_message ?? payload.message ?? payload.answer ?? "").trim();

      let nextTimeline = state.timeline.map((item) =>
        item.kind === "assistant_message" && item.streaming ? { ...item, streaming: false } : item,
      );

      if (finalText) {
        const lastAssistant = [...nextTimeline]
          .reverse()
          .find((item) => item.kind === "assistant_message");
        if (!lastAssistant || (lastAssistant.kind === "assistant_message" && !lastAssistant.content.trim())) {
          nextTimeline = [
            ...nextTimeline,
            { id: `af-${Date.now()}-${nextTimeline.length}`, kind: "assistant_message", content: finalText, streaming: false },
          ];
        }
      }

      const doomLoopMessage =
        nextStatus === "paused_doom_loop"
          ? String(payload.reason ?? payload.doom_loop_message ?? "检测到连续重复无进展工具调用，已安全熔断暂停。")
          : state.doomLoopMessage;

      if (nextStatus === "paused_doom_loop" && doomLoopMessage) {
        const already = nextTimeline.some((i) => i.kind === "doom_loop");
        if (!already) {
          nextTimeline = [
            ...nextTimeline,
            { id: `dl-${nextTimeline.length}`, kind: "doom_loop", message: doomLoopMessage },
          ];
        }
      }

      return {
        ...state,
        status: nextStatus,
        activeAssistantId: null,
        turnCount: turnCount != null ? turnCount : state.turnCount,
        totalTokens: totalTokens != null ? totalTokens : state.totalTokens,
        totalCostCny: totalCostCny != null ? totalCostCny : state.totalCostCny,
        tokenBreakdown: nextBreakdown ?? nextTurnUsage ?? state.tokenBreakdown,
        lastTurnUsage: nextTurnUsage ?? state.lastTurnUsage,
        loadedPacks: loaded.length > 0 ? loaded : state.loadedPacks,
        doomLoopMessage,
        softPauseMessage: nextStatus === "waiting_continue" ? state.softPauseMessage : null,
        timeline: nextTimeline,
      };
    }

    case "error": {
      const message = String(payload.message ?? payload.detail ?? payload.error ?? "智能体运行异常");
      const nextTimeline = state.timeline.map((item) =>
        item.kind === "assistant_message" && item.streaming ? { ...item, streaming: false } : item,
      );
      return {
        ...state,
        status: "failed",
        activeAssistantId: null,
        lastError: message,
        timeline: [
          ...nextTimeline,
          { id: `err-${nextTimeline.length}`, kind: "error", message },
        ],
      };
    }

    default:
      return state;
  }
}

export interface AgentSessionLike {
  status?: string;
  turn_count?: number;
  total_tokens?: number;
  total_cost_cny?: number;
  token_breakdown?: TokenUsageMetrics | null;
  loaded_packs?: string[];
  messages?: Array<{
    msg_id?: string;
    role?: string;
    content?: string | null;
    thought?: string | null;
  }>;
  tool_calls?: Array<{
    call_id: string;
    tool_name: string;
    pack_id?: string | null;
    risk_level?: string | null;
    arguments?: Record<string, unknown> | null;
    status: string;
    guard_decision?: string | null;
    reason_code?: string | null;
    receipt_id?: string | null;
    duration_ms?: number | null;
    result_summary?: Record<string, unknown> | null;
    overlay_geojson?: GeoJsonFeatureCollection | null;
    turn_index?: number | null;
  }>;
  pending_approvals?: Array<{
    approval_id: string;
    call_id: string;
    tool_name: string;
    risk_level: string;
    arguments?: Record<string, unknown> | null;
    preview_summary?: string | null;
    estimated_cost_cny?: number | null;
    status: string;
    decision_note?: string | null;
  }>;
}

export function hydrateAgentStreamStateFromSession(session: AgentSessionLike | null | undefined): AgentStreamState {
  if (!session) return createInitialAgentStreamState();
  const base = createInitialAgentStreamState();
  const timeline: AgentTimelineItem[] = [];
  const toolCalls: Record<string, AgentToolCallEntry> = {};
  const approvals: Record<string, AgentApprovalEntry> = {};
  let overlayGeoJson: GeoJsonFeatureCollection | null = null;

  for (let i = 0; i < (session.messages ?? []).length; i++) {
    const msg = session.messages![i];
    const thoughtText = typeof msg.thought === "string" ? msg.thought.trim() : "";
    const text = typeof msg.content === "string" ? msg.content.trim() : "";
    if (msg.role === "thought" && text) {
      timeline.push({ id: msg.msg_id || `hm-t-${i}`, kind: "thought", content: text });
      continue;
    }
    if (thoughtText) {
      timeline.push({ id: msg.msg_id ? `${msg.msg_id}-thought` : `hm-t-${i}`, kind: "thought", content: thoughtText });
    }
    if (!text) continue;
    if (msg.role === "user") {
      timeline.push({ id: msg.msg_id || `hm-u-${i}`, kind: "user_message", content: text });
    } else if (msg.role === "assistant") {
      timeline.push({ id: msg.msg_id || `hm-a-${i}`, kind: "assistant_message", content: text });
    }
  }

  for (const tc of session.tool_calls ?? []) {
    toolCalls[tc.call_id] = {
      call_id: tc.call_id,
      tool_name: tc.tool_name,
      pack_id: tc.pack_id ?? null,
      risk_level: tc.risk_level ?? null,
      arguments: tc.arguments ?? null,
      status: tc.status,
      guard_decision: tc.guard_decision ?? null,
      reason_code: tc.reason_code ?? null,
      receipt_id: tc.receipt_id ?? null,
      duration_ms: tc.duration_ms ?? null,
      summary: tc.result_summary ?? null,
      turn_index: tc.turn_index ?? null,
    };
    timeline.push({ id: `htc-${tc.call_id}`, kind: "tool_call", call_id: tc.call_id });
    if (tc.overlay_geojson) {
      overlayGeoJson = mergeAgentOverlays(overlayGeoJson, tc.overlay_geojson);
    }
  }

  for (const ap of session.pending_approvals ?? []) {
    approvals[ap.approval_id] = {
      approval_id: ap.approval_id,
      call_id: ap.call_id,
      tool_name: ap.tool_name,
      risk_level: ap.risk_level,
      arguments: ap.arguments ?? null,
      preview_summary: ap.preview_summary ?? null,
      estimated_cost_cny: ap.estimated_cost_cny ?? null,
      status: ap.status,
      decision_note: ap.decision_note ?? null,
    };
    timeline.push({ id: `hap-${ap.approval_id}`, kind: "approval", approval_id: ap.approval_id });
  }

  return {
    ...base,
    status: String(session.status ?? "idle"),
    turnCount: typeof session.turn_count === "number" ? session.turn_count : 0,
    totalTokens: typeof session.total_tokens === "number" ? session.total_tokens : 0,
    totalCostCny: typeof session.total_cost_cny === "number" ? session.total_cost_cny : 0,
    tokenBreakdown: normalizeTokenUsage(session.token_breakdown),
    lastTurnUsage: null,
    loadedPacks: Array.isArray(session.loaded_packs) ? session.loaded_packs : [],
    timeline,
    toolCalls,
    approvals,
    overlayGeoJson,
    doomLoopMessage:
      session.status === "paused_doom_loop"
        ? "检测到连续重复无进展的工具调用，已自动熔断暂停，请调整目标或参数后重试。"
        : null,
    softPauseMessage:
      session.status === "waiting_continue"
        ? "已达到软性检查点或预算提示阈值，核查进展后可点击继续执行。"
        : null,
  };
}

export function getAgentNoticeBanner(state: AgentStreamState): {
  kind: "doom_loop" | "soft_pause" | "compaction";
  title: string;
  message: string;
} | null {
  if (state.status === "paused_doom_loop") {
    return {
      kind: "doom_loop",
      title: "循环熔断暂停",
      message:
        state.doomLoopMessage ||
        "检测到连续重复无进展的工具调用，已暂停执行以避免浪费 Token。",
    };
  }
  if (state.status === "waiting_continue") {
    return {
      kind: "soft_pause",
      title: "等待确认继续",
      message:
        state.softPauseMessage ||
        "已到达软性检查点或预算提醒，可核对当前进度后继续执行。",
    };
  }
  if (state.compactionCount > 0 && state.lastCompactionMessage) {
    return {
      kind: "compaction",
      title: `已自动压缩（${state.compactionCount}）`,
      message: state.lastCompactionMessage,
    };
  }
  return null;
}

export function pendingApprovalsList(state: AgentStreamState): AgentApprovalEntry[] {
  return Object.values(state.approvals).filter((ap) => ap.status === "pending");
}
