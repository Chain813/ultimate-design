import {
  apiGet,
  apiPost,
  buildApiUrl,
  ensureRuntimeInitialized,
  getSessionToken,
} from "../../services/apiClient";
import type { GeoJsonFeatureCollection } from "../../types/api";

export const s4Base = "/api/v1/harness-s4";

export type MassingLayoutType = "courtyard" | "row_bars" | "point_towers" | "podium_tower";

export interface S4ParcelItem {
  parcel_ref: string;
  plot_id: string;
  name: string;
  source: string;
  area_m2: number;
  defaults: {
    max_height_m?: number | null;
    min_setback_m?: number | null;
    max_far?: number | null;
    max_density_pct?: number | null;
  };
  geometry: Record<string, unknown>;
}

export interface S4ParcelsResponse {
  project_id: string;
  parcels: S4ParcelItem[];
  protected_lock_count: number;
}

export interface S4PlanningConditions {
  max_far?: number | null;
  min_far?: number | null;
  max_density_pct?: number | null;
  min_green_ratio_pct?: number | null;
  max_height_m?: number | null;
  min_setback_m?: number | null;
  max_demolition_ratio_pct?: number | null;
  site_total_existing_gfa_m2?: number | null;
  existing_parcel_gfa_m2?: number | null;
  assumed_demolish_parcel_existing?: boolean;
}

export interface S4MassingParams {
  layout_type: MassingLayoutType;
  orientation_deg: number;
  setback_m: number;
  podium_floors: number;
  main_floors: number;
  stepped_high_floors: number;
  floor_height_m: number;
  coverage_target_pct: number;
  green_open_ratio_pct: number;
  program_mix: {
    residential_pct: number;
    commercial_pct: number;
    public_service_pct: number;
  };
  rationale: string;
}

export interface S4Violation {
  rule_id: string;
  metric: string;
  actual: number;
  limit: number;
  message: string;
}

export interface S4VariantMetrics {
  site_area_m2: number;
  buildable_area_m2: number;
  footprint_area_m2: number;
  total_gfa_m2: number;
  far: number | null;
  building_density_pct: number | null;
  green_ratio_pct: number | null;
  max_height_m: number | null;
  actual_min_setback_m: number | null;
  protected_conflict_count: number;
  demolition_ratio_pct: number | null;
  demolition_status: "ok" | "insufficient_data";
  volume_count: number;
}

export interface S4VariantResult {
  variant_id: "A" | "B";
  parcel_ref: string;
  origin: "human" | "ai" | "ai_edited";
  operator_rev: string;
  analysis_crs: string;
  status: "ok" | "blocked";
  reason_code: string;
  params: S4MassingParams;
  metrics: S4VariantMetrics;
  violations: S4Violation[];
  repair_history: Array<{
    round: number;
    prior_violations: string[];
    adjustments: string[];
    after_status: string;
    remaining_violations: string[];
  }>;
  repair_rounds_used: number;
  features: GeoJsonFeatureCollection;
  disclaimer: string;
}

export interface S4ComparisonResponse {
  status: "ok" | "blocked";
  skill_id: "massing_study";
  operator_rev: string;
  parcel_ref: string;
  parcel_name: string;
  parcel_geometry: Record<string, unknown>;
  conditions: S4PlanningConditions;
  variant_a: S4VariantResult;
  variant_b: S4VariantResult;
  delta_b_minus_a: Record<string, number | null>;
  ai_meta?: {
    model: string;
    zero_coordinates_verified: boolean;
    usage?: { total_tokens?: number; input_tokens?: number; output_tokens?: number } | null;
  };
  disclaimer: string;
}

export function listS4Parcels(projectId: string, signal?: AbortSignal): Promise<S4ParcelsResponse> {
  return apiGet<S4ParcelsResponse>(`${s4Base}/parcels`, { project_id: projectId }, { signal });
}

export function evaluateS4Massing(
  body: {
    project_id: string;
    parcel_ref: string;
    conditions: S4PlanningConditions;
    variant_a?: S4MassingParams;
    variant_b?: S4MassingParams;
    auto_repair?: boolean;
    max_repair_rounds?: number;
    origin?: "human" | "ai" | "ai_edited";
  },
  signal?: AbortSignal,
): Promise<S4ComparisonResponse> {
  return apiPost<S4ComparisonResponse>(`${s4Base}/evaluate`, body, { signal });
}

export function proposeS4MassingAi(
  body: {
    project_id: string;
    parcel_ref: string;
    conditions: S4PlanningConditions;
    design_goal?: string;
    auto_repair?: boolean;
    max_repair_rounds?: number;
    allow_remote_summary: boolean;
    public_data_confirmed: boolean;
  },
  signal?: AbortSignal,
): Promise<S4ComparisonResponse> {
  return apiPost<S4ComparisonResponse>(`${s4Base}/propose-ai`, body, { signal });
}

export async function renderS4WhiteModelBlob(
  body: {
    project_id: string;
    parcel_ref: string;
    massing_fc: GeoJsonFeatureCollection;
    mode?: "white_model" | "plan_white" | "canny";
    view_preset?: string;
    width?: number;
    height?: number;
  },
  signal?: AbortSignal,
): Promise<Blob> {
  await ensureRuntimeInitialized();
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = getSessionToken();
  if (token) headers["X-UD-Token"] = token;
  const resp = await fetch(buildApiUrl(`${s4Base}/white-model-preview`), {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok) {
    throw new Error(`白模渲染失败 (${resp.status})`);
  }
  return resp.blob();
}

export interface S4SavedStudy {
  study_id: string;
  parcel_ref: string;
  parcel_name: string;
  origin: "human" | "ai" | "ai_edited";
  boundary_revision?: string | null;
  project_version?: number | null;
  conditions: S4PlanningConditions;
  comparison: S4ComparisonResponse & { selected_variant?: "A" | "B" };
  tree_node_id?: string | null;
  created_at: string;
}

export function saveS4Study(
  body: {
    project_id: string;
    parcel_ref: string;
    parcel_name: string;
    origin: "human" | "ai" | "ai_edited";
    selected_variant: "A" | "B";
    title?: string;
    boundary_revision?: string | null;
    project_version?: number;
    conditions: S4PlanningConditions;
    comparison: S4ComparisonResponse;
    register_tree?: boolean;
  },
  signal?: AbortSignal,
): Promise<{ study_id: string; tree_node_id: string | null; created_at: string }> {
  return apiPost(`${s4Base}/save`, body, { signal });
}

export function listS4Studies(
  projectId: string,
  limit = 30,
  signal?: AbortSignal,
): Promise<{ project_id: string; items: S4SavedStudy[] }> {
  return apiGet(`${s4Base}/studies`, { project_id: projectId, limit }, { signal });
}
