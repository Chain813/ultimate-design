import { apiGet, apiPost, streamSSE } from "../../services/apiClient";
import type { GeoJsonFeatureCollection } from "../../types/api";
import type { InteractiveCardSpec, UiAction } from "../../utils/uiActionBus";
import type {
  AgentMode,
  AgentPermissionPreset,
  AgentProviderMode,
  AgentRiskLevel,
  AgentSseEventType,
} from "./agentLogic";

export const agentBase = "/api/v1/harness-core/agent";

export interface AgentUiContext {
  active_view?: string;
  active_tab?: string;
  active_stage?: string;
  selected_plot_id?: string | null;
  active_draw_mode?: string;
}

export interface ProjectReadinessMilestone {
  id: string;
  title: string;
  status: "ready" | "current" | "locked" | string;
  detail?: string;
  actions?: UiAction[];
}

export interface ProjectReadinessResponse {
  project_id: string;
  project_name?: string;
  redline_status?: string;
  current_milestone?: string;
  milestones: ProjectReadinessMilestone[];
  counts?: Record<string, number>;
  blockers?: InteractiveCardSpec[];
}

export interface AgentCatalogTool {
  name: string;
  pack_id: string;
  title?: string;
  description?: string;
  risk_level: AgentRiskLevel | string;
  requires_approval_in_balanced?: boolean;
  optional_deps?: string[];
}

export interface AgentCatalogPack {
  pack_id: string;
  title: string;
  description?: string;
  default_loaded_for_modes?: string[];
  tool_count?: number;
  tools?: AgentCatalogTool[] | string[];
}

export interface AgentCatalogResponse {
  project_id: string;
  catalog_rev?: string;
  total_tools: number;
  packs: AgentCatalogPack[];
  tools: AgentCatalogTool[];
  optional_enhancers?: Record<string, boolean | { available?: boolean; version?: string | null }>;
  catalog_check?: { ok: boolean; issues?: string[] };
}

export interface AgentMessageRecord {
  msg_id: string;
  seq?: number;
  role: "system" | "user" | "assistant" | "tool" | string;
  content?: string | null;
  tool_calls?: Array<Record<string, unknown>> | null;
  tool_call_id?: string | null;
  compacted?: boolean;
  token_estimate?: number;
  created_at?: string;
}

export interface AgentToolCallRecord {
  call_id: string;
  turn_index?: number;
  tool_name: string;
  pack_id?: string | null;
  risk_level?: string | null;
  arguments?: Record<string, unknown> | null;
  status: string;
  guard_decision?: string | null;
  reason_code?: string | null;
  receipt_id?: string | null;
  result_summary?: Record<string, unknown> | null;
  overlay_geojson?: GeoJsonFeatureCollection | null;
  duration_ms?: number | null;
  created_at?: string;
}

export interface AgentApprovalRecord {
  approval_id: string;
  call_id: string;
  tool_name: string;
  risk_level: string;
  arguments?: Record<string, unknown> | null;
  preview_summary?: string | null;
  estimated_cost_cny?: number | null;
  status: string;
  decision_note?: string | null;
  modified_arguments?: Record<string, unknown> | null;
  created_at?: string;
  resolved_at?: string | null;
}

export interface AgentTokenBreakdown {
  input_tokens?: number | null;
  cache_read_tokens?: number | null;
  cache_write_tokens?: number | null;
  thought_tokens?: number | null;
  output_tokens?: number | null;
  total_tokens?: number | null;
}

export interface AgentSessionSummary {
  session_id: string;
  project_id: string;
  title?: string | null;
  mode: AgentMode | string;
  permission_preset: AgentPermissionPreset | string;
  provider_mode: AgentProviderMode | string;
  model?: string | null;
  thinking_level?: string | null;
  status: string;
  loaded_packs: string[];
  turn_count: number;
  total_tokens: number;
  total_cost_cny: number;
  token_breakdown?: AgentTokenBreakdown | null;
  max_turns?: number | null;
  soft_budget_cny?: number | null;
  max_budget_cny?: number | null;
  boundary_revision?: string | null;
  project_version?: number | null;
  evidence_revision?: number | null;
  stale?: boolean;
  created_at?: string;
  updated_at?: string;
}

export interface AgentSessionDetail extends AgentSessionSummary {
  messages?: AgentMessageRecord[];
  tool_calls?: AgentToolCallRecord[];
  pending_approvals?: AgentApprovalRecord[];
  config?: Record<string, unknown>;
}

export interface CreateAgentSessionRequest {
  project_id: string;
  title?: string;
  mode?: AgentMode;
  permission_preset?: AgentPermissionPreset;
  provider_mode?: AgentProviderMode;
  model?: string | null;
  thinking_level?: string | null;
  enable_vision_inspect?: boolean;
  max_turns?: number | null;
  soft_budget_cny?: number | null;
  max_budget_cny?: number | null;
  allow_remote_summary?: boolean;
  public_data_confirmed?: boolean;
  ui_context?: AgentUiContext | null;
}

export interface AgentTurnRequest {
  project_id: string;
  message?: string;
  continue_from_pause?: boolean;
  model?: string | null;
  thinking_level?: string | null;
  ui_context?: AgentUiContext | null;
}

export interface AgentApproveRequest {
  project_id: string;
  approval_id: string;
  decision: "approve" | "approve_modified" | "deny";
  modified_arguments?: Record<string, unknown> | null;
  note?: string | null;
  resume?: boolean;
}

export interface AgentStreamEvent {
  type: AgentSseEventType | string;
  data: Record<string, unknown>;
}

export function getAgentToolCatalog(
  projectId: string,
  signal?: AbortSignal,
): Promise<AgentCatalogResponse> {
  return apiGet<AgentCatalogResponse>(
    `${agentBase}/tools/catalog`,
    { project_id: projectId },
    { signal },
  );
}

export function getProjectReadiness(
  projectId: string,
  signal?: AbortSignal,
): Promise<ProjectReadinessResponse> {
  return apiGet<ProjectReadinessResponse>(
    "/api/v1/system/project-readiness",
    { project_id: projectId },
    { signal },
  );
}

export function createAgentSession(
  body: CreateAgentSessionRequest,
  signal?: AbortSignal,
): Promise<AgentSessionDetail> {
  return apiPost<AgentSessionDetail>(`${agentBase}/sessions`, body, { signal });
}

export async function listAgentSessions(
  projectId: string,
  limit = 20,
  signal?: AbortSignal,
): Promise<AgentSessionSummary[]> {
  const res = await apiGet<{
    project_id?: string;
    items?: AgentSessionSummary[];
    sessions?: AgentSessionSummary[];
  }>(`${agentBase}/sessions`, { project_id: projectId, limit }, { signal });
  if (Array.isArray(res?.items)) return res.items;
  if (Array.isArray(res?.sessions)) return res.sessions;
  return [];
}

export function getAgentSession(
  sessionId: string,
  projectId: string,
  signal?: AbortSignal,
): Promise<AgentSessionDetail> {
  return apiGet<AgentSessionDetail>(
    `${agentBase}/sessions/${encodeURIComponent(sessionId)}`,
    { project_id: projectId },
    { signal },
  );
}

export function runAgentTurn(
  sessionId: string,
  body: AgentTurnRequest,
  signal?: AbortSignal,
): Promise<AgentSessionDetail> {
  return apiPost<AgentSessionDetail>(
    `${agentBase}/sessions/${encodeURIComponent(sessionId)}/turn`,
    body,
    { signal },
  );
}

export function streamAgentTurn(
  sessionId: string,
  body: AgentTurnRequest,
  handlers: {
    onEvent: (event: AgentStreamEvent) => void;
    onDone?: () => void;
    onError?: (err: Error) => void;
  },
): AbortController {
  return streamSSE(
    `${agentBase}/sessions/${encodeURIComponent(sessionId)}/turn/stream`,
    body,
    (parsed, eventType) => {
      const payload =
        parsed && typeof parsed === "object" && !Array.isArray(parsed)
          ? (parsed as Record<string, unknown>)
          : { text: String(parsed ?? "") };
      const resolvedType =
        eventType && eventType !== "message"
          ? eventType
          : String(payload.event ?? payload.type ?? "assistant_delta");
      const innerData =
        payload.data && typeof payload.data === "object" && !Array.isArray(payload.data)
          ? (payload.data as Record<string, unknown>)
          : payload;
      handlers.onEvent({ type: resolvedType, data: innerData });
    },
    handlers.onDone,
    (err) => {
      handlers.onEvent({ type: "error", data: { message: err.message } });
      handlers.onError?.(err);
    },
  );
}

export function approveAgentCall(
  sessionId: string,
  body: AgentApproveRequest,
  signal?: AbortSignal,
): Promise<AgentSessionDetail> {
  return apiPost<AgentSessionDetail>(
    `${agentBase}/sessions/${encodeURIComponent(sessionId)}/approve`,
    { resume: true, ...body },
    { signal },
  );
}

export function cancelAgentSession(
  sessionId: string,
  projectId: string,
  signal?: AbortSignal,
): Promise<AgentSessionDetail> {
  return apiPost<AgentSessionDetail>(
    `${agentBase}/sessions/${encodeURIComponent(sessionId)}/cancel`,
    { project_id: projectId },
    { signal },
  );
}
