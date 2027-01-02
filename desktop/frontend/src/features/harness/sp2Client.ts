import {
  apiGet,
  apiPost,
  buildApiUrl,
  ensureRuntimeInitialized,
  getSessionToken,
} from "../../services/apiClient";
import type { GeoJsonFeatureCollection } from "../../types/api";

export const sp2Base = "/api/v1/harness-sp2";

export interface CommentaryAudit {
  raw_ref_count: number;
  kept_ref_count: number;
  rejected_fabricated_refs: string[];
  raw_clause_count: number;
  kept_clause_count: number;
  rejected_fabricated_clauses: string[];
  fabricated_numbers_blocked: boolean;
  post_filter_hallucination_rate: number;
}

export interface AiCommentary {
  model: string;
  summary: string;
  cited_feature_refs?: string[];
  cited_rule_ids?: string[];
  cited_clause_ids: string[];
  usage?: {
    input_tokens?: number;
    output_tokens?: number;
    cache_read_tokens?: number;
    total_tokens?: number;
  } | null;
  audit: CommentaryAudit;
  disclaimer: string;
}

export interface QuantRoadRow {
  feature_ref: string;
  label: string;
  priority: boolean;
  rank?: number;
  status: "ok" | "insufficient_data";
  reason_code: string;
  r800: number | null;
  choice_norm: number | null;
  connectivity: number | null;
  gvi_pct: number | null;
  svf_pct: number | null;
  sample_count: number;
  coord: [number, number];
}

export interface QuantPlotRow {
  feature_ref: string;
  plot_id: string;
  label: string;
  area_m2: number;
  mpi_score: number | null;
  priority: boolean;
  status: "ok" | "insufficient_data";
  reason_code: string;
  coord: [number, number];
}

export interface NumberedSurveyItem {
  survey_no: number;
  feature_ref: string;
  kind: string;
  label?: string;
  status: string;
  reason_code: string;
  coord: [number, number];
  evidence_refs: string[];
  next_action: string;
}

export interface QuantDiagnosisResult {
  status: string;
  reason_code: string;
  operator_rev: string;
  artifact_ref: string;
  scope_ref: string;
  boundary: { type: string; coordinates: unknown };
  analysis_scope: {
    kind: string;
    buffer_m: number;
    analysis_only: boolean;
    is_buffered: boolean;
  };
  metrics: {
    road_count: number;
    measured_road_count: number;
    unknown_road_count: number;
    priority_road_count: number;
    r800_cutoff: number | null;
    choice_cutoff: number | null;
    mean_gvi_pct: number | null;
    plot_count: number;
    mpi_measured_count: number;
    mpi_uncomputed_count: number;
    high_mpi_count: number;
    mean_mpi_score: number | null;
    mpi_status: string;
    survey_count: number;
    analysis_crs: string;
    notice: string;
  };
  roads: QuantRoadRow[];
  plot_diagnostics: QuantPlotRow[];
  survey_items: NumberedSurveyItem[];
  features: GeoJsonFeatureCollection;
  disclaimer: string;
  ai_commentary?: AiCommentary;
}

export interface RuleEvalRow {
  rule_id: string;
  title: string;
  category: string;
  source_doc: string;
  clause: string;
  machine_checkable: boolean;
  unit: string;
  measured_value: number | null;
  threshold_value: number | null;
  delta: number | null;
  status: "ok" | "blocked" | "insufficient_data" | "advisory" | "manual_review";
  threshold_source?: "locked_project" | "project_input" | "catalog" | "missing";
  applicability?: string | null;
  source_url?: string | null;
  reason_code: string;
  message: string;
}

export interface GroundedClause {
  clause_id: string;
  origin_type: "rag_kb" | "project_material";
  source: string;
  excerpt: string;
  score: number;
  material_id?: string;
  material_sha256?: string;
  block_number?: number;
  start?: number;
  end?: number;
  ai_status?: string;
}

export interface RulesCheckResult {
  status: string;
  reason_code: string;
  ruleset_rev: string;
  skill_id: string;
  summary: { total: number; ok: number; blocked: number; insufficient_data: number; advisory?: number; manual_review?: number; complete?: boolean };
  rule_results: RuleEvalRow[];
  rag_query: string;
  retrieval_status: string;
  retrieved_clauses: GroundedClause[];
  disclaimer: string;
  ai_commentary?: AiCommentary;
}

export interface MaterialHit {
  material_id: string;
  sha256: string;
  number: number;
  start: number;
  end: number;
  text: string;
}

export interface MaterialJumpResult {
  project_id: string;
  material: { id: string; name: string; kind: string; sha256: string; ai_status: string; text_units: number };
  block: { number: number; text: string } | null;
  context_blocks: Array<{ number: number; text: string }>;
  highlight: { start: number; end: number; before: string; match: string; after: string } | null;
}

export interface FieldSurveyRecord {
  record_id: string;
  target_ref: string;
  anchor_id?: string | null;
  verification_status: string;
  access?: string | null;
  open_conditions?: string | null;
  protection_status?: string | null;
  photo_name?: string | null;
  photo_sha256?: string | null;
  photo_size_bytes?: number | null;
  material_id?: string | null;
  material_block?: number | null;
  notes: string;
  created_at: string;
}

export interface BackfillResult {
  status: string;
  record_id: string;
  evidence_revision: number;
  anchor_updated: boolean;
  invalidated_tree_node_ids: string[];
  invalidated_count: number;
  notice: string;
}

export const runQuantitativeDiagnosis = (body: {
  project_id: string;
  project_version: number;
  boundary_revision: string;
  buffer_m?: number;
  max_distance_m?: number;
  top_pct?: number;
  low_gvi_pct?: number;
  max_results?: number;
  high_mpi_threshold?: number;
  use_deepseek_summary?: boolean;
  allow_remote_summary?: boolean;
  public_data_confirmed?: boolean;
}) => apiPost<QuantDiagnosisResult>(sp2Base + "/diagnosis/run", body);

export const runRulesCheck = (body: {
  project_id: string;
  skill_id?: "renewal_variants" | "street_diagnosis" | "neighborhood_15min" | "massing_study";
  metrics: Record<string, number>;
  planning_conditions: Record<string, number>;
  rag_query?: string;
  top_k?: number;
  use_deepseek_summary?: boolean;
  allow_remote_summary?: boolean;
  public_data_confirmed?: boolean;
}) => apiPost<RulesCheckResult>(sp2Base + "/rules/check", body);

export const listEvidenceMaterials = (projectId: string) =>
  apiGet<{ project_id: string; items: Array<{ id: string; name: string; kind: string; sha256: string; text_units: number }> }>(
    sp2Base + "/evidence/materials",
    { project_id: projectId },
  );

export const searchEvidenceMaterials = (projectId: string, query: string) =>
  apiPost<{ project_id: string; hits: MaterialHit[]; more: boolean }>(sp2Base + "/evidence/materials/search", {
    project_id: projectId,
    query,
  });

export const jumpEvidenceMaterial = (
  projectId: string,
  materialId: string,
  opts?: { block_number?: number; start?: number; end?: number },
) =>
  apiGet<MaterialJumpResult>(sp2Base + "/evidence/materials/" + encodeURIComponent(materialId) + "/jump", {
    project_id: projectId,
    ...(opts?.block_number !== undefined ? { block_number: opts.block_number } : {}),
    ...(opts?.start !== undefined ? { start: opts.start } : {}),
    ...(opts?.end !== undefined ? { end: opts.end } : {}),
  });

export const listFieldEvidenceRecords = (projectId: string) =>
  apiGet<{ project_id: string; evidence_revision: number; items: FieldSurveyRecord[] }>(
    sp2Base + "/evidence/records",
    { project_id: projectId },
  );

export const submitFieldEvidenceBackfill = (body: {
  project_id: string;
  target_ref: string;
  verification_status: "field_verified" | "document_supported" | "unverified" | "conflict";
  notes: string;
  anchor_id?: string;
  access?: "open" | "closed" | "unknown";
  open_conditions?: string;
  protection_status?: "clear" | "protected" | "unknown";
  photo_name?: string;
  photo_sha256?: string;
  photo_size_bytes?: number;
  material_id?: string;
  material_block?: number;
  material_start?: number;
  material_end?: number;
  boundary_revision?: string;
  project_version?: number;
}) => apiPost<BackfillResult>(sp2Base + "/evidence/backfill", body);

export async function downloadNumberedSurveyMap(body: {
  project_id: string;
  project_version: number;
  boundary_revision: string;
  survey_items: NumberedSurveyItem[];
  title?: string;
}): Promise<Blob> {
  await ensureRuntimeInitialized();
  const res = await fetch(buildApiUrl(sp2Base + "/evidence/survey-map"), {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-UD-Token": getSessionToken(),
    },
    body: JSON.stringify({ ...body, format: "png" }),
  });
  if (!res.ok) {
    throw new Error(`导出编号补调研定位图失败（${res.status}）。`);
  }
  return res.blob();
}
