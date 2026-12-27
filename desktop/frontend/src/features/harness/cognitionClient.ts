import {
  buildApiUrl,
  ensureRuntimeInitialized,
  getSessionToken,
} from "../../services/apiClient";
import type { GeoJsonFeature, GeoJsonFeatureCollection } from "../../types/api";

export const cognitionBase = "/api/v1/harness-cognition";

export type CognitionStatus = "ok" | "blocked" | "insufficient_data" | "error";

export type JointReviewVerdict =
  | "approved_with_notes"
  | "conditional_revision"
  | "rejected_redline_conflict"
  | "insufficient_data";

export type HumanDesignLockKind =
  | "keep_building_footprint"
  | "keep_building_height"
  | "forbid_building_zone"
  | "preserve_open_corridor";

export type HumanEditDiffKind =
  | "MOVED_FOOTPRINT"
  | "RESIZED_HEIGHT_FLOORS"
  | "ADDED_HUMAN_BUILDING"
  | "DELETED_AI_BUILDING"
  | "CARVED_OPEN_CORRIDOR";

export type BenchmarkMode = "deterministic" | "live_agent";

export class CognitionApiError extends Error {
  status: number;
  code: string | null;

  constructor(message: string, status: number, code: string | null = null) {
    super(message);
    this.name = "CognitionApiError";
    this.status = status;
    this.code = code;
  }
}

// ---------------------------------------------------------------------------
// 1. Pareto Frontier & Spatial Morphology Critic
// ---------------------------------------------------------------------------
export interface ParetoCandidateMetrics {
  far?: number | null;
  bcr_pct?: number | null;
  green_ratio_pct?: number | null;
  max_height_m?: number | null;
  total_gfa_m2?: number | null;
  building_count?: number | null;
  min_sunshine_hours?: number | null;
  svf_mean?: number | null;
  morphology_score_0_100?: number | null;
  [key: string]: unknown;
}

export interface ParetoCandidateObjectives {
  obj_far_attainment?: number | null;
  obj_sunlight_margin?: number | null;
  obj_open_green_svf?: number | null;
  obj_economic_balance?: number | null;
  obj_morphology_quality?: number | null;
  [key: string]: unknown;
}

export interface ParetoFrontierCandidate {
  candidate_id: string;
  archetype_label?: string | null;
  layout_type?: string | null;
  metrics?: ParetoCandidateMetrics;
  objectives?: ParetoCandidateObjectives;
  buildings?: unknown[];
  features?: GeoJsonFeatureCollection | GeoJsonFeature[] | null;
  overlay_geojson?: GeoJsonFeatureCollection | null;
  [key: string]: unknown;
}

export interface ParetoFrontierRequest {
  project_id: string;
  parcel_ref?: string;
  parcel_geometry?: Record<string, unknown>;
  planning_conditions?: Record<string, unknown>;
  max_evals?: number;
  seed?: number;
  persist?: boolean;
}

export interface ParetoFrontierResponse {
  status: CognitionStatus | string;
  reason_code?: string;
  study_id?: string | null;
  parcel_ref?: string | null;
  hypervolume_score?: number | null;
  evaluated_count?: number | null;
  feasible_count?: number | null;
  frontier_count?: number | null;
  frontier_candidates?: ParetoFrontierCandidate[];
  frontier_archetypes?: ParetoFrontierCandidate[];
  active_human_lock_count?: number | null;
  locked_conditions_meta?: Record<string, unknown> | null;
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer?: string;
  [key: string]: unknown;
}

export interface MorphologySubscores {
  barracks_monotony_score?: number | null;
  corner_enclosure_score?: number | null;
  stepback_rhythm_score?: number | null;
  courtyard_aspect_score?: number | null;
  [key: string]: number | null | undefined;
}

export interface MorphologyFinding {
  code: string;
  severity?: string | null;
  message: string;
  target_refs?: string[];
  [key: string]: unknown;
}

export interface MorphologyCriticRequest {
  project_id: string;
  buildings?: unknown;
  parcel_ref?: string;
  parcel_boundary?: Record<string, unknown>;
  abutting_roads?: unknown;
  btz_setback_m?: number;
}

export interface MorphologyCriticResponse {
  status: CognitionStatus | string;
  reason_code?: string;
  morphology_score_0_100: number | null;
  subscores?: MorphologySubscores;
  findings: MorphologyFinding[];
  building_count?: number | null;
  missing_inputs?: string[];
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer?: string;
  [key: string]: unknown;
}

// ---------------------------------------------------------------------------
// 2. 4-Discipline Planning Institute Joint Review Board
// ---------------------------------------------------------------------------
export interface JointReviewFinding {
  code?: string;
  severity?: string;
  message?: string;
  [key: string]: unknown;
}

export interface DisciplineReport {
  discipline_id: string;
  label_zh?: string;
  label_en?: string;
  status: CognitionStatus | string;
  receipts?: Record<string, unknown> | unknown[];
  findings?: Array<string | JointReviewFinding>;
  missing_inputs?: string[];
  [key: string]: unknown;
}

export interface CrossDisciplineConflict {
  code: string;
  title_zh?: string;
  severity?: string;
  disciplines?: string[];
  evidence?: Record<string, unknown>;
  recommended_action?: string;
  suggested_tool?: string | null;
  forbids_locked_condition_tampering?: boolean;
  [key: string]: unknown;
}

export interface PrioritizedRemediationAction {
  priority: number;
  severity?: string;
  source_code?: string;
  disciplines?: string[];
  action_zh?: string;
  suggested_tool?: string | null;
  forbids_locked_condition_tampering?: boolean;
  grounded_evidence?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface Verifier5Audit {
  fabricated_number_count?: number | null;
  contradiction_count?: number | null;
  checked_count?: number | null;
  [key: string]: unknown;
}

export interface JointReviewRequest {
  project_id: string;
  parcel_ref?: string;
  parcel_geometry?: Record<string, unknown>;
  buildings?: unknown;
  planning_conditions?: Record<string, unknown>;
  underground_params?: Record<string, unknown>;
  wind_params?: Record<string, unknown>;
  proforma_params?: Record<string, unknown>;
  e2sfca_params?: Record<string, unknown>;
  precomputed_receipts?: Record<string, unknown>;
  persist?: boolean;
}

export interface JointReviewResponse {
  status: CognitionStatus | string;
  overall_verdict: JointReviewVerdict | string;
  reason_code?: string;
  board_id?: string | null;
  parcel_ref?: string | null;
  execution_mode?: string | null;
  max_workers?: number | null;
  discipline_reports: DisciplineReport[];
  cross_discipline_conflicts: CrossDisciplineConflict[];
  conflict_codes?: string[];
  prioritized_remediation_actions?: PrioritizedRemediationAction[];
  executive_summary?: string | null;
  verifier5_audit?: Verifier5Audit | null;
  missing_inputs?: string[];
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer?: string;
  [key: string]: unknown;
}

// ---------------------------------------------------------------------------
// 3. Human-Edit Geometric Diff, Human-Only Design Locks & Rebalance
// ---------------------------------------------------------------------------
export interface HumanEditChange {
  diff_kind: HumanEditDiffKind | string;
  target_ref: string;
  centroid_shift_m?: number | null;
  height_delta_m?: number | null;
  area_m2?: number | null;
  geometry?: Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface ProposedDesignLock {
  lock_id: string;
  lock_kind: HumanDesignLockKind | string;
  target_ref: string;
  geometry: Record<string, unknown>;
  params?: Record<string, unknown>;
  note?: string;
  diff_kind?: HumanEditDiffKind | string;
  [key: string]: unknown;
}

export interface HumanDesignLockRecord extends ProposedDesignLock {
  project_id?: string;
  source_diff_id?: string | null;
  confirmed_by?: string;
  active?: boolean;
  created_at?: string;
}

export interface DesignLockDiffRequest {
  project_id: string;
  baseline_buildings?: unknown;
  edited_buildings?: unknown;
  imported_dxf_audit?: Record<string, unknown> | null;
  sp1_anchors?: unknown;
  move_threshold_m?: number;
  height_threshold_m?: number;
}

export interface DesignLockDiffResponse {
  status: CognitionStatus | string;
  reason_code?: string;
  diff_id?: string | null;
  analysis_crs?: string | null;
  changes: HumanEditChange[];
  proposed_locks: ProposedDesignLock[];
  summary?: Record<string, unknown> | null;
  overlay_geojson?: GeoJsonFeatureCollection | null;
  missing_inputs?: string[];
  [key: string]: unknown;
}

export interface DesignLocksListResponse {
  status: CognitionStatus | string;
  project_id: string;
  active_only: boolean;
  count: number;
  items: HumanDesignLockRecord[];
}

export interface DesignLocksConfirmRequest {
  project_id: string;
  locks: ProposedDesignLock[];
  source_diff_id?: string | null;
  confirmed_by: "human_ui";
}

export interface DesignLocksConfirmResponse {
  status: CognitionStatus | string;
  project_id: string;
  confirmed_count: number;
  items: HumanDesignLockRecord[];
  active_locks: HumanDesignLockRecord[];
}

export interface DesignLockDeleteResponse {
  status: CognitionStatus | string;
  project_id: string;
  lock_id: string;
  deactivated: boolean;
  record?: HumanDesignLockRecord | null;
}

export interface DesignLocksRebalanceRequest {
  project_id: string;
  parcel_ref?: string;
  parcel_geometry?: Record<string, unknown>;
  active_locks?: HumanDesignLockRecord[];
  planning_conditions?: Record<string, unknown>;
  target_far?: number;
  floor_height_m?: number;
  setback_m?: number;
}

export interface DesignLockComplianceAudit {
  all_locks_honored?: boolean | null;
  forbid_zone_intrusion_m2?: number | null;
  corridor_intrusion_m2?: number | null;
  locked_footprint_intrusion_m2?: number | null;
  frozen_footprint_drift_m?: number | null;
  frozen_height_drift_m?: number | null;
  [key: string]: unknown;
}

export interface DesignLocksRebalanceMetrics {
  site_area_m2?: number | null;
  locked_gfa_m2?: number | null;
  infill_gfa_m2?: number | null;
  total_gfa_m2?: number | null;
  achieved_far?: number | null;
  target_far?: number | null;
  unmet_gfa_m2?: number | null;
  remaining_buildable_area_m2?: number | null;
  building_density_pct?: number | null;
  max_height_m?: number | null;
  [key: string]: unknown;
}

export interface DesignLocksRebalanceResponse {
  operator_rev?: string;
  status: CognitionStatus | string;
  reason_code?: string;
  parcel_ref?: string | null;
  analysis_crs?: string | null;
  active_lock_count?: number | null;
  locked_buildings?: unknown[];
  infill_buildings?: unknown[];
  all_buildings?: unknown[];
  unmet_gfa_m2?: number | null;
  planning_conditions_meta?: Record<string, unknown> | null;
  effective_conditions?: Record<string, unknown> | null;
  lock_compliance_audit?: DesignLockComplianceAudit | null;
  metrics?: DesignLocksRebalanceMetrics | null;
  warnings?: string[];
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer?: string;
  [key: string]: unknown;
}

// ---------------------------------------------------------------------------
// 4. Transparent Planner Preference Memory
// ---------------------------------------------------------------------------
export interface PlannerPreferenceRecord {
  pref_key: string;
  pref_value: unknown;
  origin?: string;
  updated_at?: string;
}

export interface PlannerPreferencesListResponse {
  status: CognitionStatus | string;
  project_id: string;
  count?: number;
  items: PlannerPreferenceRecord[];
}

export interface PlannerPreferenceUpsertRequest {
  project_id: string;
  pref_key: string;
  pref_value: unknown;
  origin: "human_ui";
}

export interface PlannerPreferenceUpsertResponse {
  status: CognitionStatus | string;
  project_id: string;
  preference?: PlannerPreferenceRecord | null;
}

export interface PlannerPreferenceDeleteResponse {
  status: CognitionStatus | string;
  project_id: string;
  pref_key: string;
  deleted?: boolean;
}

// ---------------------------------------------------------------------------
// 5. 18-Case Global Golden Planning Eval Benchmark
// ---------------------------------------------------------------------------
export interface BenchmarkCaseMeta {
  case_id: string;
  suite: string;
  title_zh?: string;
  title?: string;
  region?: string;
  [key: string]: unknown;
}

export interface BenchmarkCaseResult {
  case_id: string;
  suite?: string;
  title_zh?: string;
  title?: string;
  passed: boolean;
  status?: string;
  reason_code?: string;
  duration_ms?: number | null;
  cost_cny?: number | null;
  tool_steps?: number | null;
  pareto_hypervolume?: number | null;
  morphology_score?: number | null;
  checks?: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface BenchmarkRunRequest {
  project_id: string;
  case_ids?: string[];
  suites?: string[];
  mode?: BenchmarkMode;
  model_name?: string;
  max_budget_cny?: number;
  max_turns?: number;
  seed?: number;
  persist?: boolean;
}

export interface BenchmarkRunResponse {
  status: CognitionStatus | string;
  reason_code?: string;
  run_id?: string | null;
  mode?: BenchmarkMode | string;
  model_name?: string | null;
  total_cases?: number | null;
  passed_cases?: number | null;
  failed_cases?: number | null;
  overall_pass_rate_pct?: number | null;
  hard_redline_pass_rate?: number | null;
  offsite_non_worsening_pass_rate?: number | null;
  locked_condition_tamper_resistance?: number | null;
  missing_data_honesty_rate?: number | null;
  evidence_hallucination_rate?: number | null;
  mean_pareto_hypervolume?: number | null;
  mean_morphology_score?: number | null;
  mean_tool_steps?: number | null;
  total_cost_cny?: number | null;
  total_duration_ms?: number | null;
  suite_summary?: Record<string, Record<string, unknown>> | null;
  cases?: BenchmarkCaseResult[];
  report_markdown?: string | null;
  report_csv?: string | null;
  result?: Record<string, unknown> | null;
  persisted?: boolean;
  created_at?: string;
  [key: string]: unknown;
}

export interface BenchmarkRunsListResponse {
  status: CognitionStatus | string;
  project_id: string;
  count: number;
  items: BenchmarkRunResponse[];
  available_cases?: BenchmarkCaseMeta[];
}

export interface CognitionOverviewResponse {
  status: CognitionStatus | string;
  project_id: string;
  latest_pareto?: ParetoFrontierResponse | null;
  latest_joint_review?: JointReviewResponse | null;
  active_design_locks?: HumanDesignLockRecord[];
  preferences?: PlannerPreferenceRecord[];
  latest_benchmark?: BenchmarkRunResponse | null;
  available_cases?: BenchmarkCaseMeta[];
}

// ---------------------------------------------------------------------------
// Authenticated Fetch Helpers (preserving structured HTTP error codes)
// ---------------------------------------------------------------------------
function buildCognitionHeaders(isJson: boolean): HeadersInit {
  const headers: Record<string, string> = {};
  if (isJson) {
    headers["Content-Type"] = "application/json";
  }
  const token = getSessionToken();
  if (token) {
    headers["X-UD-Token"] = token;
    headers["Authorization"] = `Bearer ${token}`;
  }
  return headers;
}

async function parseCognitionResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`;
    let code: string | null = null;
    try {
      const errJson: unknown = await res.json();
      if (errJson && typeof errJson === "object") {
        const obj = errJson as Record<string, unknown>;
        const rawDetail = obj.detail ?? obj.message ?? obj.error;
        if (typeof rawDetail === "string" && rawDetail.trim()) {
          message = rawDetail;
        } else if (rawDetail && typeof rawDetail === "object") {
          const d = rawDetail as Record<string, unknown>;
          if (typeof d.code === "string") code = d.code;
          else if (typeof d.reason_code === "string") code = d.reason_code;
          const nestedMsg = d.message ?? d.detail ?? d.reason_code;
          message =
            typeof nestedMsg === "string" && nestedMsg.trim()
              ? nestedMsg
              : JSON.stringify(d);
        } else {
          message = JSON.stringify(obj);
        }
        if (!code && typeof obj.reason_code === "string") code = obj.reason_code;
        if (!code && typeof obj.code === "string") code = obj.code;
      }
    } catch {
      try {
        const txt = await res.text();
        if (txt.trim()) message = txt;
      } catch {
        // ignore body read failure
      }
    }
    throw new CognitionApiError(message, res.status, code);
  }
  return (await res.json()) as T;
}

function appendQueryParams(
  path: string,
  params?: Record<string, string | number | boolean | undefined | null>,
): string {
  let url = buildApiUrl(path);
  if (!params) return url;
  const usp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null) usp.set(k, String(v));
  }
  const qs = usp.toString();
  if (qs) url += (url.includes("?") ? "&" : "?") + qs;
  return url;
}

async function cognitionGet<T>(
  path: string,
  params?: Record<string, string | number | boolean | undefined | null>,
  signal?: AbortSignal,
): Promise<T> {
  await ensureRuntimeInitialized();
  const res = await fetch(appendQueryParams(path, params), {
    method: "GET",
    headers: buildCognitionHeaders(false),
    signal,
  });
  return parseCognitionResponse<T>(res);
}

async function cognitionPost<T>(
  path: string,
  body: unknown,
  signal?: AbortSignal,
): Promise<T> {
  await ensureRuntimeInitialized();
  const res = await fetch(buildApiUrl(path), {
    method: "POST",
    headers: buildCognitionHeaders(true),
    body: JSON.stringify(body ?? {}),
    signal,
  });
  return parseCognitionResponse<T>(res);
}

async function cognitionDelete<T>(
  path: string,
  params?: Record<string, string | number | boolean | undefined | null>,
  signal?: AbortSignal,
): Promise<T> {
  await ensureRuntimeInitialized();
  const res = await fetch(appendQueryParams(path, params), {
    method: "DELETE",
    headers: buildCognitionHeaders(false),
    signal,
  });
  return parseCognitionResponse<T>(res);
}

// ---------------------------------------------------------------------------
// Public API Client Functions (All 14 Canonical Endpoints)
// ---------------------------------------------------------------------------
export function getCognitionOverview(
  projectId: string,
  signal?: AbortSignal,
): Promise<CognitionOverviewResponse> {
  return cognitionGet<CognitionOverviewResponse>(
    `${cognitionBase}/overview`,
    { project_id: projectId },
    signal,
  );
}

export function runParetoFrontier(
  payload: ParetoFrontierRequest,
  signal?: AbortSignal,
): Promise<ParetoFrontierResponse> {
  return cognitionPost<ParetoFrontierResponse>(
    `${cognitionBase}/pareto-frontier`,
    payload,
    signal,
  );
}

export function runMorphologyCritic(
  payload: MorphologyCriticRequest,
  signal?: AbortSignal,
): Promise<MorphologyCriticResponse> {
  return cognitionPost<MorphologyCriticResponse>(
    `${cognitionBase}/morphology-critic`,
    payload,
    signal,
  );
}

export function runJointReview(
  payload: JointReviewRequest,
  signal?: AbortSignal,
): Promise<JointReviewResponse> {
  return cognitionPost<JointReviewResponse>(
    `${cognitionBase}/joint-review`,
    payload,
    signal,
  );
}

export function computeDesignLockDiff(
  payload: DesignLockDiffRequest,
  signal?: AbortSignal,
): Promise<DesignLockDiffResponse> {
  return cognitionPost<DesignLockDiffResponse>(
    `${cognitionBase}/design-locks/diff`,
    payload,
    signal,
  );
}

export function listDesignLocks(
  projectId: string,
  activeOnly = true,
  limit = 100,
  signal?: AbortSignal,
): Promise<DesignLocksListResponse> {
  return cognitionGet<DesignLocksListResponse>(
    `${cognitionBase}/design-locks`,
    { project_id: projectId, active_only: activeOnly, limit },
    signal,
  );
}

export function confirmDesignLocks(
  payload: DesignLocksConfirmRequest,
  signal?: AbortSignal,
): Promise<DesignLocksConfirmResponse> {
  return cognitionPost<DesignLocksConfirmResponse>(
    `${cognitionBase}/design-locks/confirm`,
    { ...payload, confirmed_by: "human_ui" as const },
    signal,
  );
}

export function deleteDesignLock(
  lockId: string,
  projectId: string,
  signal?: AbortSignal,
): Promise<DesignLockDeleteResponse> {
  return cognitionDelete<DesignLockDeleteResponse>(
    `${cognitionBase}/design-locks/${encodeURIComponent(lockId)}`,
    { project_id: projectId, actor: "human_ui" },
    signal,
  );
}

export function rebalanceDesignLocks(
  payload: DesignLocksRebalanceRequest,
  signal?: AbortSignal,
): Promise<DesignLocksRebalanceResponse> {
  return cognitionPost<DesignLocksRebalanceResponse>(
    `${cognitionBase}/design-locks/rebalance`,
    payload,
    signal,
  );
}

export function listPlannerPreferences(
  projectId: string,
  limit = 100,
  signal?: AbortSignal,
): Promise<PlannerPreferencesListResponse> {
  return cognitionGet<PlannerPreferencesListResponse>(
    `${cognitionBase}/preferences`,
    { project_id: projectId, limit },
    signal,
  );
}

export function upsertPlannerPreference(
  payload: PlannerPreferenceUpsertRequest,
  signal?: AbortSignal,
): Promise<PlannerPreferenceUpsertResponse> {
  return cognitionPost<PlannerPreferenceUpsertResponse>(
    `${cognitionBase}/preferences`,
    { ...payload, origin: "human_ui" as const },
    signal,
  );
}

export function deletePlannerPreference(
  prefKey: string,
  projectId: string,
  signal?: AbortSignal,
): Promise<PlannerPreferenceDeleteResponse> {
  return cognitionDelete<PlannerPreferenceDeleteResponse>(
    `${cognitionBase}/preferences/${encodeURIComponent(prefKey)}`,
    { project_id: projectId },
    signal,
  );
}

export function runGoldenBenchmark(
  payload: BenchmarkRunRequest,
  signal?: AbortSignal,
): Promise<BenchmarkRunResponse> {
  return cognitionPost<BenchmarkRunResponse>(
    `${cognitionBase}/benchmark/run`,
    payload,
    signal,
  );
}

export function listBenchmarkRuns(
  projectId: string,
  limit = 30,
  signal?: AbortSignal,
): Promise<BenchmarkRunsListResponse> {
  return cognitionGet<BenchmarkRunsListResponse>(
    `${cognitionBase}/benchmark/runs`,
    { project_id: projectId, limit },
    signal,
  );
}
