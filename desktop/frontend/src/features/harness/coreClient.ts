import { apiGet, apiPost } from "../../services/apiClient";
import type { ProviderMode } from "./l4Logic";

export const coreBase = "/api/v1/harness-core";

export interface CoreProviderInfo {
  provider: string;
  label: string;
  configured: boolean;
  model: string | null;
  requires_outbound_consent: boolean;
  allowed_by_course_policy: boolean;
  local_only: boolean;
}

export interface CoreProvidersResponse {
  project_id: string;
  course_template_id: string | null;
  course_policy_active: boolean;
  allowed_ai_modes: string[];
  auto_resolved_provider: string | null;
  auto_blocked_reason: string | null;
  providers: CoreProviderInfo[];
}

export interface CorePipelineStepDetail {
  skill_id: string;
  title: string;
  installed: boolean;
}

export interface CorePipelineInfo {
  pipeline_id: string;
  title: string;
  description: string;
  steps: string[];
  step_details?: CorePipelineStepDetail[];
}

export interface CorePipelinesResponse {
  project_id: string;
  operator_rev: string;
  pipelines: CorePipelineInfo[];
  supported_steps?: Array<{ skill_id: string; title: string; category: string; installed: boolean }>;
}

export interface OrchestratorStepRecord {
  step_index: number;
  step_id: string;
  skill_id: string;
  title?: string;
  status: string;
  reason_code?: string | null;
  artifact_ref?: string | null;
  duration_ms?: number | null;
  output?: Record<string, unknown> | null;
  created_at?: string;
  updated_at?: string;
}

export interface OrchestratorTraceEvent {
  event_id: string;
  trace_id: string;
  run_id: string;
  step_id?: string | null;
  event_type: string;
  level?: string;
  duration_ms?: number | null;
  payload?: Record<string, unknown> | null;
  created_at?: string;
}

export interface OrchestratorRunRecord {
  project_id: string;
  run_id: string;
  trace_id: string;
  pipeline_id: string;
  title?: string | null;
  status: "pending" | "running" | "paused" | "completed" | "failed" | "cancelled" | string;
  overall_verdict?: "ok" | "blocked" | "insufficient_data" | "skipped" | "paused" | "failed" | "cancelled" | string;
  provider_mode?: ProviderMode | string;
  step_index: number;
  total_steps: number;
  pause_after_step?: number | null;
  boundary_revision?: string | null;
  project_version?: number | null;
  evidence_revision?: number | null;
  current_evidence_revision?: number | null;
  stale: boolean;
  stale_reasons?: string[];
  config?: Record<string, unknown>;
  artifact_refs?: Record<string, string>;
  error_code?: string | null;
  error_message?: string | null;
  created_at?: string;
  updated_at?: string;
  steps?: OrchestratorStepRecord[];
  trace_events?: OrchestratorTraceEvent[];
  operator_rev?: string;
}

export interface CoreLedgerEntry {
  call_id: string;
  trace_id?: string | null;
  skill_id: string;
  provider: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens?: number;
  total_tokens: number;
  estimated_cost_cny: number | null;
  latency_ms: number | null;
  status: string;
  error_code?: string | null;
  created_at: string;
}

export interface CoreLedgerBreakdownRow {
  calls: number;
  error_calls?: number;
  input_tokens?: number;
  output_tokens?: number;
  total_tokens: number;
  estimated_cost_cny: number | null;
  avg_latency_ms?: number | null;
}

export interface CoreLedgerResponse {
  project_id: string;
  total_calls: number;
  ok_calls?: number;
  error_calls?: number;
  total_input_tokens?: number;
  total_output_tokens?: number;
  total_cache_read_tokens?: number;
  total_tokens: number;
  total_estimated_cost_cny: number | null;
  avg_latency_ms?: number | null;
  by_skill?: Record<string, CoreLedgerBreakdownRow>;
  by_provider?: Record<string, CoreLedgerBreakdownRow>;
  recent_calls: CoreLedgerEntry[];
  recent_events: OrchestratorTraceEvent[];
}

export interface StartOrchestratorRunRequest {
  project_id: string;
  pipeline_id?: "urban_renewal_full" | "parcel_massing_compliance" | "rural_village_plan" | "custom" | string;
  steps?: string[] | null;
  title?: string | null;
  provider_mode?: ProviderMode;
  pause_after_step?: number | null;
  allow_remote_summary?: boolean;
  public_data_confirmed?: boolean;
  config?: Record<string, unknown>;
}

export interface ResumeOrchestratorRunRequest {
  project_id: string;
  pause_after_step?: number | null;
  provider_mode?: ProviderMode | null;
  allow_remote_summary?: boolean | null;
  public_data_confirmed?: boolean | null;
}

export function listCoreProviders(projectId: string, signal?: AbortSignal): Promise<CoreProvidersResponse> {
  return apiGet<CoreProvidersResponse>(`${coreBase}/providers`, { project_id: projectId }, { signal });
}

export function listCorePipelines(projectId: string, signal?: AbortSignal): Promise<CorePipelinesResponse> {
  return apiGet<CorePipelinesResponse>(`${coreBase}/pipelines`, { project_id: projectId }, { signal });
}

export function listOrchestratorRuns(
  projectId: string,
  limit = 20,
  signal?: AbortSignal,
): Promise<{ project_id: string; items: OrchestratorRunRecord[] }> {
  return apiGet(`${coreBase}/runs`, { project_id: projectId, limit }, { signal });
}

export function getOrchestratorRun(
  runId: string,
  projectId: string,
  signal?: AbortSignal,
): Promise<OrchestratorRunRecord> {
  return apiGet<OrchestratorRunRecord>(`${coreBase}/runs/${encodeURIComponent(runId)}`, { project_id: projectId }, { signal });
}

export function startOrchestratorRun(
  body: StartOrchestratorRunRequest,
  signal?: AbortSignal,
): Promise<OrchestratorRunRecord> {
  return apiPost<OrchestratorRunRecord>(`${coreBase}/runs`, body, { signal });
}

export function resumeOrchestratorRun(
  runId: string,
  body: ResumeOrchestratorRunRequest,
  signal?: AbortSignal,
): Promise<OrchestratorRunRecord> {
  return apiPost<OrchestratorRunRecord>(`${coreBase}/runs/${encodeURIComponent(runId)}/resume`, body, { signal });
}

export function cancelOrchestratorRun(
  runId: string,
  projectId: string,
  signal?: AbortSignal,
): Promise<OrchestratorRunRecord> {
  return apiPost<OrchestratorRunRecord>(
    `${coreBase}/runs/${encodeURIComponent(runId)}/cancel`,
    { project_id: projectId },
    { signal },
  );
}

export function getCoreLedger(
  projectId: string,
  limitCalls = 30,
  limitEvents = 30,
  signal?: AbortSignal,
): Promise<CoreLedgerResponse> {
  return apiGet<CoreLedgerResponse>(
    `${coreBase}/ledger`,
    { project_id: projectId, limit_calls: limitCalls, limit_events: limitEvents },
    { signal },
  );
}
