import {
  buildApiUrl,
  ensureRuntimeInitialized,
  getSessionToken,
} from "../../services/apiClient";
import type { GeoJsonFeatureCollection } from "../../types/api";

export const healthBase = "/api/v1/harness-health";

export type HealthStatus = "ok" | "blocked" | "insufficient_data";

export type FacilityCategoryKey =
  | "kindergarten"
  | "primary_school"
  | "middle_school"
  | "elderly_care"
  | "community_health"
  | "park_green";

export class HealthApiError extends Error {
  status: number;
  code: string | null;

  constructor(message: string, status: number, code: string | null = null) {
    super(message);
    this.name = "HealthApiError";
    this.status = status;
    this.code = code;
  }
}

// ---------------------------------------------------------------------------
// 1. Multi-Modal Transit Feed & Schedule-Aware Isochrone
// ---------------------------------------------------------------------------
export interface TransitFeedUploadRequest {
  project_id: string;
  transit_network?: Record<string, unknown>;
  gtfs_zip_base64?: string;
  feed_id?: string;
  title?: string;
  note?: string;
}

export interface TransitFeedSummary {
  feed_id: string;
  title?: string | null;
  source_kind: string;
  stop_count: number;
  line_count: number;
  rail_stop_count: number;
  created_at: string;
}

export interface TransitFeedUploadResponse {
  status: "ok" | string;
  persisted: boolean;
  project_id: string;
  feed: TransitFeedSummary;
  disclaimer: string;
}

export interface TransitIsochroneRequest {
  project_id: string;
  feed_id?: string;
  transit_network?: Record<string, unknown>;
  gtfs_zip_base64?: string;
  origins?: unknown;
  parcels?: unknown;
  destinations?: unknown;
  roads?: unknown;
  departure_time_hhmm?: string;
  peak_departure_hhmm?: string;
  offpeak_departure_hhmm?: string;
  period_mode?: "auto" | "peak" | "offpeak";
  thresholds_min?: number[];
  walk_speed_m_per_min?: number;
  max_walk_access_m?: number;
  detour_factor?: number;
  title?: string;
  persist?: boolean;
}

export interface TransitIsochroneResponse {
  status: "ok" | "insufficient_data" | "blocked";
  reason_code: string;
  missing_inputs: string[];
  network_mode?: string | null;
  schedule_mode?: string | null;
  departure_time_hhmm?: string | null;
  peak_departure_hhmm?: string | null;
  offpeak_departure_hhmm?: string | null;
  isochrone_areas_km2: Record<string, number | null>;
  peak_isochrone_areas_km2?: Record<string, number | null> | null;
  offpeak_isochrone_areas_km2?: Record<string, number | null> | null;
  reach_area_45min_km2: number | null;
  commute_45min_job_or_area_coverage_pct: number | null;
  rail_800m_population_or_plot_coverage_pct: number | null;
  rail_stop_count: number;
  peak_vs_offpeak_reach_ratio: number | null;
  warnings: string[];
  overlay_geojson?: GeoJsonFeatureCollection | null;
  persisted?: boolean;
  assessment_id?: string | null;
  disclaimer: string;
}

// ---------------------------------------------------------------------------
// 2. Age-Structured Gaussian E2SFCA Facility Capacity
// ---------------------------------------------------------------------------
export interface FacilityE2sfcaRequest {
  project_id: string;
  demand_zones?: unknown;
  facilities?: unknown;
  roads?: unknown;
  categories?: FacilityCategoryKey[];
  benchmark_mode?: "age_cohort" | "per_1000_pop";
  elderly_beds_per_1000_seniors?: number;
  overload_threshold?: number;
  detour_factor?: number;
  snap_tolerance_m?: number;
  title?: string;
  persist?: boolean;
}

export interface FacilityCategoryResult {
  category: string;
  status: HealthStatus | string;
  reason_code: string;
  d0_m: number;
  capacity_unit: string;
  walking_coverage_pct: number | null;
  supply_demand_ratio: number | null;
  overloaded_facility_ids: string[];
  deficit_parcel_ids: string[];
  additional_capacity_needed: number | null;
  missing_inputs: string[];
}

export interface FacilityE2sfcaResponse {
  status: HealthStatus;
  overall_status?: HealthStatus;
  reason_code: string;
  network_mode?: string | null;
  evaluated_categories: string[];
  categories: Record<string, FacilityCategoryResult>;
  overloaded_facility_ids: string[];
  deficit_parcel_ids: string[];
  supply_demand_ratio: number | null;
  additional_capacity_needed: number | null;
  violations: Array<Record<string, unknown>>;
  missing_inputs: string[];
  overlay_geojson?: GeoJsonFeatureCollection | null;
  persisted?: boolean;
  assessment_id?: string | null;
  disclaimer: string;
}

// ---------------------------------------------------------------------------
// 3. Zero-PII Diurnal Population Vitality Tidal Diagnostics
// ---------------------------------------------------------------------------
export interface VitalityTidalRequest {
  project_id: string;
  records?: unknown[] | Record<string, unknown>;
  zones?: unknown;
  metadata?: Record<string, unknown>;
  columns?: unknown;
  min_active_threshold?: number;
  note?: string;
  persist?: boolean;
}

export interface VitalityDistrictMetrics {
  tidal_amplitude_ratio: number | null;
  night_vitality_retention_pct: number | null;
  diurnal_shannon_entropy: number | null;
}

export interface VitalityZoneRow {
  zone_id: string;
  status?: string;
  typology: string | null;
  tidal_amplitude_ratio: number | null;
  night_vitality_retention_pct: number | null;
  diurnal_shannon_entropy: number | null;
}

export interface VitalityTidalResponse {
  status: "ok" | "insufficient_data" | "blocked";
  reason_code: string;
  missing_inputs: string[];
  observed_periods: string[];
  period_count: number;
  zone_count: number;
  district_typology: string | null;
  district_metrics: VitalityDistrictMetrics;
  zones: VitalityZoneRow[];
  hollow_night_zone_ids: string[];
  dormitory_zone_ids: string[];
  inactive_zone_ids: string[];
  warnings: string[];
  overlay_geojson?: GeoJsonFeatureCollection | null;
  persisted?: boolean;
  profile_id?: string | null;
  disclaimer: string;
}

// ---------------------------------------------------------------------------
// 4. Multi-Epoch Historical Urban Morphology Evolution
// ---------------------------------------------------------------------------
export interface MorphologyEpochSaveRequest {
  project_id: string;
  epoch_year: number;
  label?: string;
  buildings: unknown;
  roads?: unknown;
  landuse?: unknown;
  epoch_id?: string;
}

export interface MorphologyEpochSummary {
  epoch_id: string;
  epoch_year: number;
  label?: string | null;
  building_count: number;
  created_at: string;
}

export interface MorphologyEpochSaveResponse {
  status: "ok" | string;
  persisted: boolean;
  project_id: string;
  epoch: MorphologyEpochSummary;
  disclaimer: string;
}

export interface MorphologyEvolutionRequest {
  project_id: string;
  epochs?: unknown[];
  parcel_boundary?: unknown;
  persisted_iou_threshold?: number;
  modified_iou_threshold?: number;
  title?: string;
  persist?: boolean;
}

export interface MorphologyEvolutionResponse {
  status: "ok" | "insufficient_data" | "blocked";
  reason_code: string;
  missing_inputs: string[];
  epoch_years: number[];
  epoch_count: number;
  historic_fabric_survival_pct: number | null;
  demolition_rate_pct: number | null;
  mean_footprint_coarsening_ratio: number | null;
  building_coverage_delta_pct: number | null;
  mean_height_drift_m: number | null;
  road_intersection_density_delta: number | null;
  momepy_enriched: boolean;
  warnings: string[];
  overlay_geojson?: GeoJsonFeatureCollection | null;
  persisted?: boolean;
  assessment_id?: string | null;
  disclaimer: string;
}

// ---------------------------------------------------------------------------
// 5. Composite 2025 Urban Health Scorecard
// ---------------------------------------------------------------------------
export interface HealthScorecardGetResponse {
  project_id: string;
  operator_rev: string;
  status: HealthStatus | string;
  completed_dimensions: number;
  total_dimensions: number;
  transit_feed_count: number;
  latest_transit_feed?: TransitFeedSummary | null;
  transit_isochrone?: TransitIsochroneResponse | null;
  facility_e2sfca?: FacilityE2sfcaResponse | null;
  vitality_tidal?: VitalityTidalResponse | null;
  morphology_epoch_count: number;
  morphology_epochs: MorphologyEpochSummary[];
  morphology_evolution?: MorphologyEvolutionResponse | null;
  saved_scorecard?: Record<string, unknown> | null;
  missing_dimensions: string[];
  disclaimer: string;
}

export interface HealthScorecardSaveRequest {
  project_id: string;
  title?: string;
  note?: string;
}

export interface HealthScorecardSaveResponse {
  status: HealthStatus | string;
  persisted: boolean;
  project_id: string;
  assessment_id: string | null;
  scorecard: HealthScorecardGetResponse | Record<string, unknown>;
  disclaimer: string;
}

// ---------------------------------------------------------------------------
// Authenticated Fetch Wrapper (preserving structured HTTP 400 error codes)
// ---------------------------------------------------------------------------
function buildHealthHeaders(isJson: boolean): HeadersInit {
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

async function parseHealthResponse<T>(res: Response): Promise<T> {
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
          message = typeof nestedMsg === "string" && nestedMsg.trim() ? nestedMsg : JSON.stringify(d);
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
        // ignore body read error
      }
    }
    if (!code && message.includes("PII_COLUMN_FORBIDDEN")) {
      code = "PII_COLUMN_FORBIDDEN";
    }
    throw new HealthApiError(message, res.status, code);
  }
  return (await res.json()) as T;
}

async function healthGet<T>(
  path: string,
  params?: Record<string, string | number | boolean | undefined | null>,
  signal?: AbortSignal,
): Promise<T> {
  await ensureRuntimeInitialized();
  let url = buildApiUrl(path);
  if (params) {
    const usp = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null) usp.set(k, String(v));
    }
    const qs = usp.toString();
    if (qs) url += (url.includes("?") ? "&" : "?") + qs;
  }
  const res = await fetch(url, {
    method: "GET",
    headers: buildHealthHeaders(false),
    signal,
  });
  return parseHealthResponse<T>(res);
}

async function healthPost<T>(
  path: string,
  body: unknown,
  signal?: AbortSignal,
): Promise<T> {
  await ensureRuntimeInitialized();
  const res = await fetch(buildApiUrl(path), {
    method: "POST",
    headers: buildHealthHeaders(true),
    body: JSON.stringify(body ?? {}),
    signal,
  });
  return parseHealthResponse<T>(res);
}

// ---------------------------------------------------------------------------
// API Client Methods
// ---------------------------------------------------------------------------
export function uploadTransitFeed(
  payload: TransitFeedUploadRequest,
  signal?: AbortSignal,
): Promise<TransitFeedUploadResponse> {
  return healthPost<TransitFeedUploadResponse>(`${healthBase}/transit/feed`, payload, signal);
}

export function runTransitIsochrone(
  payload: TransitIsochroneRequest,
  signal?: AbortSignal,
): Promise<TransitIsochroneResponse> {
  return healthPost<TransitIsochroneResponse>(`${healthBase}/transit/isochrone`, payload, signal);
}

export function runFacilityE2sfca(
  payload: FacilityE2sfcaRequest,
  signal?: AbortSignal,
): Promise<FacilityE2sfcaResponse> {
  return healthPost<FacilityE2sfcaResponse>(`${healthBase}/facility-e2sfca`, payload, signal);
}

export function runVitalityTidal(
  payload: VitalityTidalRequest,
  signal?: AbortSignal,
): Promise<VitalityTidalResponse> {
  return healthPost<VitalityTidalResponse>(`${healthBase}/vitality-tidal`, payload, signal);
}

export function saveMorphologyEpoch(
  payload: MorphologyEpochSaveRequest,
  signal?: AbortSignal,
): Promise<MorphologyEpochSaveResponse> {
  return healthPost<MorphologyEpochSaveResponse>(`${healthBase}/morphology/epoch`, payload, signal);
}

export function runMorphologyEvolution(
  payload: MorphologyEvolutionRequest,
  signal?: AbortSignal,
): Promise<MorphologyEvolutionResponse> {
  return healthPost<MorphologyEvolutionResponse>(`${healthBase}/morphology/evolution`, payload, signal);
}

export function getHealthScorecard(
  projectId: string,
  signal?: AbortSignal,
): Promise<HealthScorecardGetResponse> {
  return healthGet<HealthScorecardGetResponse>(
    `${healthBase}/scorecard`,
    { project_id: projectId },
    signal,
  );
}

export function saveHealthScorecard(
  payload: HealthScorecardSaveRequest,
  signal?: AbortSignal,
): Promise<HealthScorecardSaveResponse> {
  return healthPost<HealthScorecardSaveResponse>(`${healthBase}/scorecard`, payload, signal);
}
