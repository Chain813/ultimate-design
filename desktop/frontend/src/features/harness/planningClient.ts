import { apiGet, apiPost } from "../../services/apiClient";
import type { GeoJsonFeatureCollection } from "../../types/api";

export const planningBase = "/api/v1/harness-planning";

export type PlanningSolverStatus = "ok" | "blocked" | "insufficient_data";

export type StandardSolarDay = "dahan" | "dongzhi";
export type ClimateZone = "I" | "II" | "III" | "IV" | "V" | "VI" | "VII";

export interface SunlightBuildingInput {
  id?: string;
  building_id?: string;
  name?: string;
  geometry: Record<string, unknown>;
  height_m: number;
  floors?: number;
  is_residential?: boolean;
  role?: "proposed" | "context";
}

export interface SunlightFireRequest {
  project_id: string;
  buildings?: SunlightBuildingInput[];
  parcel_boundary?: Record<string, unknown> | null;
  include_workspace_buildings?: boolean;
  standard_day?: StandardSolarDay;
  climate_zone?: ClimateZone | null;
  required_hours?: number | null;
  step_minutes?: number;
  sill_height_m?: number;
  fire_lane_width_m?: number | null;
  analysis_crs?: string | null;
  persist?: boolean;
}

export interface SunlightBuildingResult {
  building_id: string;
  name: string;
  height_m: number | null;
  is_residential: boolean;
  sunshine_hours: number | null;
  avg_sunshine_hours: number | null;
  required_hours: number | null;
  spacing_ratio: number | null;
  dominant_blocker_id: string | null;
  status: PlanningSolverStatus;
}

export interface FireSeparationViolation {
  building_a: string;
  building_b: string;
  height_a_m: number | null;
  height_b_m: number | null;
  actual_clearance_m: number | null;
  required_clearance_m: number | null;
  deficit_m: number | null;
  rule_tier: string;
}

export interface SunlightFireResponse {
  receipt_id?: string | null;
  operator_rev: string;
  analysis_crs: string;
  status: PlanningSolverStatus;
  reason_code: string;
  site_latitude_deg: number | null;
  standard_day: StandardSolarDay;
  solar_declination_deg: number | null;
  effective_window: string | [string, string] | null;
  required_hours: number | null;
  noon_solar_altitude_deg: number | null;
  noon_shadow_factor: number | null;
  sunlight: {
    status: PlanningSolverStatus;
    passed_count: number;
    blocked_count: number;
    min_sunshine_hours: number | null;
    buildings: SunlightBuildingResult[];
    shadow_geojson?: GeoJsonFeatureCollection | null;
  };
  fire_separation: {
    status: PlanningSolverStatus;
    checked_pairs: number;
    violation_count: number;
    violations: FireSeparationViolation[];
    conflict_geojson?: GeoJsonFeatureCollection | null;
  };
  fire_lane: {
    status: PlanningSolverStatus;
    min_perimeter_clearance_m: number | null;
    required_width_m: number;
    turning_pad_required_m: number;
    turning_pad_ok: boolean | null;
  };
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer: string;
}

export type ThreeLinesProjectType = "urban_construction" | "rural_village" | "linear_infrastructure";

export interface ThreeLinesParcelInput {
  parcel_id?: string;
  parcel_ref?: string;
  name?: string;
  geometry: Record<string, unknown>;
  landuse_code?: string;
  exemption?: "rural_village" | "linear_infrastructure" | null;
}

export interface ThreeLinesRequest {
  project_id: string;
  parcels?: ThreeLinesParcelInput[];
  project_type?: ThreeLinesProjectType;
  redline_layers?: {
    permanent_farmland?: Record<string, unknown> | null;
    ecological_redline?: Record<string, unknown> | null;
    urban_development_boundary?: Record<string, unknown> | null;
  };
  surrounding_landuse?: Array<{
    parcel_id?: string;
    landuse_code: string;
    geometry: Record<string, unknown>;
  }>;
  include_workspace_context?: boolean;
  analysis_crs?: string | null;
  persist?: boolean;
}

export interface RedlineCheckItem {
  status: PlanningSolverStatus;
  reason_code: string;
  overlap_area_m2?: number | null;
  outside_area_m2?: number | null;
  exempt?: boolean;
  overlap_geojson?: GeoJsonFeatureCollection | null;
  outside_geojson?: GeoJsonFeatureCollection | null;
}

export interface LanduseCompatibilityConflict {
  parcel_a: string;
  code_a: string;
  parcel_b: string;
  code_b: string;
  distance_m: number | null;
  min_required_m: number | null;
  severity: string;
  code: string;
}

export interface ThreeLinesResponse {
  receipt_id?: string | null;
  operator_rev: string;
  analysis_crs: string;
  status: PlanningSolverStatus;
  reason_code: string;
  parcel_count: number;
  checks: {
    permanent_farmland: RedlineCheckItem;
    ecological_redline: RedlineCheckItem;
    urban_development_boundary: RedlineCheckItem;
  };
  landuse_compatibility: {
    status: PlanningSolverStatus;
    checked_parcels: number;
    conflict_count: number;
    warning_count: number;
    conflicts: LanduseCompatibilityConflict[];
    catalog_codes?: Record<string, unknown> | string[];
  };
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer: string;
}

export interface DistrictFabricParcelInput {
  parcel_id?: string;
  parcel_ref?: string;
  name?: string;
  geometry: Record<string, unknown>;
  landuse_code?: string;
  far?: number | null;
  gfa_m2?: number | null;
  footprint_m2?: number | null;
  building_density_pct?: number | null;
  height_m?: number | null;
  floors?: number | null;
  buildings?: SunlightBuildingInput[];
}

export interface DistrictFabricRequest {
  project_id: string;
  parcels?: DistrictFabricParcelInput[];
  buildings?: SunlightBuildingInput[];
  roads?: Array<Record<string, unknown>>;
  view_corridor?: {
    viewpoint: [number, number, number];
    landmark: [number, number, number];
    corridor_width_m?: number;
  } | null;
  population?: number | null;
  provided_facilities?: Record<string, number> | null;
  proposed_parking_spaces?: number | null;
  parking_rates?: Record<string, number> | null;
  auto_mode_share?: number;
  include_workspace_context?: boolean;
  analysis_crs?: string | null;
  persist?: boolean;
}

export interface ViewCorridorIntrusion {
  building_id: string;
  distance_from_viewpoint_m: number | null;
  building_height_m: number | null;
  allowed_height_m: number | null;
  intrusion_m: number | null;
}

export interface DistrictFabricResponse {
  receipt_id?: string | null;
  operator_rev: string;
  analysis_crs: string;
  status: PlanningSolverStatus;
  reason_code: string;
  sub_statuses?: Record<string, PlanningSolverStatus>;
  summary: {
    parcel_count: number;
    total_site_area_m2: number | null;
    union_site_area_m2: number | null;
    total_gfa_m2: number | null;
    total_footprint_m2: number | null;
    weighted_far: number | null;
    weighted_building_density_pct: number | null;
    landuse_mix?: Record<string, number>;
    landuse_mix_entropy?: number | null;
  };
  parcels: Array<Record<string, unknown>>;
  street_wall: {
    status: PlanningSolverStatus;
    continuity_ratio: number | null;
    occupied_frontage_m: number | null;
    total_frontage_m: number | null;
    corridor_range_m?: [number, number];
    road_count: number;
  };
  view_corridor: {
    status: PlanningSolverStatus;
    intrusion_count: number;
    max_intrusion_m: number | null;
    intrusions: ViewCorridorIntrusion[];
    corridor_geojson?: GeoJsonFeatureCollection | null;
  };
  transport: {
    spaces_required: number | null;
    by_category?: Record<string, number>;
    proposed_parking_spaces: number | null;
    parking_deficit: number | null;
    peak_hour_person_trips: number | null;
    peak_hour_pcu: number | null;
  };
  public_facilities: {
    status: PlanningSolverStatus;
    population: number | null;
    requirements?: Record<string, unknown>;
    adequacy?: Record<string, unknown>;
  };
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer: string;
}

export type VillageCategory =
  | "jiju_tisheng"
  | "chengjiao_ronghe"
  | "tese_baohu"
  | "banqian_chebing";

export interface RuralHomesteadInput {
  homestead_id?: string;
  household_id?: string;
  geometry?: Record<string, unknown>;
  footprint_m2?: number;
  floors?: number;
  height_m?: number;
  is_new?: boolean;
  is_heritage?: boolean;
}

export interface RuralVillageRequest {
  project_id: string;
  village_name: string;
  village_category: VillageCategory;
  village_boundary?: Record<string, unknown> | null;
  homesteads?: RuralHomesteadInput[];
  homestead_cap_m2?: number;
  max_floors?: number;
  max_height_m?: number | null;
  occupied_farmland_m2?: number | null;
  supplemented_farmland_m2?: number | null;
  occupied_permanent_farmland_m2?: number;
  collective_commercial_parcels?: Array<Record<string, unknown>>;
  collective_commercial_area_m2?: number | null;
  collective_commercial_max_ratio_pct?: number | null;
  heritage_preserved?: boolean | null;
  heritage_demolition_count?: number;
  facilities_checklist?: Record<string, boolean> | null;
  boundary_revision?: string | null;
  project_version?: number | null;
  persist?: boolean;
  register_tree?: boolean;
  analysis_crs?: string | null;
}

export interface RuralVillageViolation {
  code?: string;
  rule_id?: string;
  message: string;
  severity?: string;
  [key: string]: unknown;
}

export interface DuplicateHouseholdItem {
  household_id: string;
  homestead_ids?: string[];
  count?: number;
}

export interface RuralVillageResponse {
  plan_id?: string | null;
  tree_node_id?: string | null;
  operator_rev: string;
  analysis_crs: string;
  status: PlanningSolverStatus;
  reason_code: string;
  village_name: string;
  village_category: VillageCategory;
  village_category_label: string;
  category_policy?: Record<string, unknown> | string;
  boundary_check?: {
    status: PlanningSolverStatus;
    reason_code?: string;
    outside_count?: number;
    outside_area_m2?: number | null;
  };
  homestead_check: {
    status: PlanningSolverStatus;
    homestead_count: number;
    new_homestead_count: number;
    homestead_cap_m2: number;
    max_floors: number;
    max_height_m: number | null;
    max_homestead_footprint_m2: number | null;
    duplicate_households: Array<DuplicateHouseholdItem | string>;
    violations: RuralVillageViolation[];
  };
  farmland_balance: {
    status: PlanningSolverStatus;
    occupied_farmland_m2: number | null;
    supplemented_farmland_m2: number | null;
    net_balance_m2: number | null;
    occupied_permanent_farmland_m2: number | null;
    violations: RuralVillageViolation[];
  };
  collective_commercial: {
    status: PlanningSolverStatus;
    area_m2: number | null;
    village_construction_area_m2: number | null;
    ratio_pct: number | null;
    max_ratio_pct: number | null;
  };
  facilities_checklist: {
    status: PlanningSolverStatus;
    completed_count: number;
    total_count: number;
    missing_items: string[];
    items?: Record<string, boolean>;
  };
  violations: RuralVillageViolation[];
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer: string;
}

export interface RuralVillageSavedPlan {
  plan_id: string;
  village_name: string;
  village_category: VillageCategory;
  status: PlanningSolverStatus;
  reason_code: string;
  analysis_crs: string;
  tree_node_id?: string | null;
  created_at: string;
  result?: RuralVillageResponse;
}

export function solveSunlightAndFire(
  body: SunlightFireRequest,
  signal?: AbortSignal,
): Promise<SunlightFireResponse> {
  return apiPost<SunlightFireResponse>(`${planningBase}/sunlight-fire`, body, { signal });
}

export function solveThreeLines(
  body: ThreeLinesRequest,
  signal?: AbortSignal,
): Promise<ThreeLinesResponse> {
  return apiPost<ThreeLinesResponse>(`${planningBase}/three-lines`, body, { signal });
}

export function solveDistrictFabric(
  body: DistrictFabricRequest,
  signal?: AbortSignal,
): Promise<DistrictFabricResponse> {
  return apiPost<DistrictFabricResponse>(`${planningBase}/district-fabric`, body, { signal });
}

export function solveRuralVillagePlan(
  body: RuralVillageRequest,
  signal?: AbortSignal,
): Promise<RuralVillageResponse> {
  return apiPost<RuralVillageResponse>(`${planningBase}/rural-village`, body, { signal });
}

export function listRuralVillagePlans(
  projectId: string,
  limit = 30,
  signal?: AbortSignal,
): Promise<{ project_id: string; items: RuralVillageSavedPlan[]; disclaimer: string }> {
  return apiGet(`${planningBase}/rural-village/plans`, { project_id: projectId, limit }, { signal });
}
