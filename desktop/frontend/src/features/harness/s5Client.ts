import { apiGet, apiPost } from "../../services/apiClient";

export const s5Base = "/api/v1/harness-s5";

export type StakeholderGroup = "resident" | "merchant" | "government" | "heritage_expert" | "developer";
export type DemandPriority = "must" | "high" | "normal";
export type DemandIntent = "preserve" | "open_access" | "add_service" | "limit_height" | "business_vitality" | "other";

export interface StakeholderDemand {
  demand_id: string;
  stakeholder_group: StakeholderGroup;
  stakeholder_label: string;
  target_stable_uid: string;
  priority: DemandPriority;
  intent: DemandIntent;
  summary: string;
  evidence_ref?: string | null;
  created_at: string;
}

export interface DemandMatrixRow {
  demand_id: string;
  stakeholder_group: StakeholderGroup;
  stakeholder_label: string;
  target_stable_uid: string;
  priority: DemandPriority;
  intent: DemandIntent;
  status: "addressed" | "conflict" | "unaddressed";
  matched_action_refs: string[];
  conflicting_action_refs: string[];
  conflict_reason: string | null;
}

export interface VariantMatrixResult {
  status: "ok" | "blocked" | "insufficient_data";
  summary: {
    total_demands: number;
    addressed_count: number;
    conflict_count: number;
    must_conflict_count: number;
    unaddressed_count: number;
    satisfaction_rate_pct: number | null;
  };
  demand_to_actions: DemandMatrixRow[];
  action_to_demands: Array<{
    action_ref: string;
    target_stable_uid: string;
    op: string;
    summary: string;
    addresses_demand_ids: string[];
    conflicts_demand_ids: string[];
  }>;
}

export interface NegotiationEvalResponse {
  status: string;
  demand_count: number;
  variant_a: VariantMatrixResult;
  variant_b: VariantMatrixResult;
  mediation?: {
    model: string;
    summary: string;
    cited_demand_ids: string[];
    cited_action_refs: string[];
    audit: { post_filter_hallucination_rate: number };
  } | null;
  saved_round?: { round_id: string; round_no: number; tree_node_id: string | null };
  disclaimer: string;
}

export interface CourseTemplateResponse {
  project_id: string;
  is_custom: boolean;
  template: Record<string, unknown>;
  serialized: string;
  format: "yaml" | "json";
}

export interface StudentAuditResponse {
  status: string;
  project_id: string;
  template_id: string | null;
  attribution: {
    total_actions: number;
    human_count: number;
    ai_edited_count: number;
    ai_count: number;
    human_pct: number | null;
    ai_edited_pct: number | null;
    ai_pct: number | null;
    status: "ok" | "insufficient_data";
  };
  completed_skills: string[];
  missing_template_skills: string[];
  field_evidence_count: number;
  policy_violations: string[];
  policy_compliant: boolean;
  decision_audit_chain: Array<{ event_type: string; ref: string; skill_id: string; title: string; origin: string; status: string; timestamp: string }>;
}

export function listDemands(projectId: string, signal?: AbortSignal): Promise<{ demands: StakeholderDemand[]; rounds: unknown[] }> {
  return apiGet(`${s5Base}/demands`, { project_id: projectId }, { signal });
}

export function createDemand(
  body: {
    project_id: string;
    stakeholder_group: StakeholderGroup;
    stakeholder_label: string;
    target_stable_uid: string;
    priority: DemandPriority;
    intent: DemandIntent;
    summary: string;
  },
  signal?: AbortSignal,
): Promise<{ status: string; item: StakeholderDemand }> {
  return apiPost(`${s5Base}/demands`, body, { signal });
}

export function evaluateNegotiation(
  body: {
    project_id: string;
    title: string;
    variant_a_actions: Array<Record<string, unknown>>;
    variant_b_actions: Array<Record<string, unknown>>;
    save_round?: boolean;
    register_tree?: boolean;
    use_deepseek_mediation?: boolean;
    allow_remote_summary?: boolean;
    public_data_confirmed?: boolean;
  },
  signal?: AbortSignal,
): Promise<NegotiationEvalResponse> {
  return apiPost(`${s5Base}/negotiation/evaluate`, body, { signal });
}

export function getCourseTemplate(projectId: string, fmt: "yaml" | "json" = "yaml", signal?: AbortSignal): Promise<CourseTemplateResponse> {
  return apiGet(`${s5Base}/course-template`, { project_id: projectId, fmt }, { signal });
}

export function importCourseTemplate(
  body: { project_id: string; format: "yaml" | "json"; content: string },
  signal?: AbortSignal,
): Promise<{ status: string; template: Record<string, unknown>; serialized: string }> {
  return apiPost(`${s5Base}/course-template/import`, body, { signal });
}

export function fetchStudentAudit(projectId: string, signal?: AbortSignal): Promise<StudentAuditResponse> {
  return apiGet(`${s5Base}/student-audit`, { project_id: projectId }, { signal });
}

export function listReadOnlyMcpTools(projectId: string, signal?: AbortSignal): Promise<{ read_only: boolean; tools: Array<{ name: string; description: string }> }> {
  return apiGet(`${s5Base}/mcp/tools`, { project_id: projectId }, { signal });
}

export function callReadOnlyMcpRpc(projectId: string, rpc: Record<string, unknown>, signal?: AbortSignal): Promise<Record<string, unknown>> {
  return apiPost(`${s5Base}/mcp/rpc`, { project_id: projectId, rpc }, { signal });
}
