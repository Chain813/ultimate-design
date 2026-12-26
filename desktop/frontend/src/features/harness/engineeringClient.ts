import { apiPost } from "../../services/apiClient";
import type { GeoJsonFeatureCollection } from "../../types/api";
import type { LockedConditionsMeta, PlanningSolverStatus } from "./planningClient";

export const engineeringBase = "/api/v1/harness-engineering";

// ---------------------------------------------------------------------------
// 1. Vertical Grading & Cut-Fill Earthwork
// ---------------------------------------------------------------------------
export interface VerticalGradingRequest {
  project_id: string;
  parcel_boundary?: Record<string, unknown> | null;
  pads?: Array<Record<string, unknown>> | null;
  roads?: Array<Record<string, unknown>> | null;
  dem_path?: string | null;
  elevation_points?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  dem_grid?: Record<string, unknown> | null;
  design_flood_level_m?: number | null;
  flood_freeboard_m?: number | null;
  compaction_factor?: number | null;
  max_retaining_wall_m?: number | null;
  road_sample_step_m?: number | null;
  grid_cell_size_m?: number | null;
  title?: string | null;
  analysis_crs?: string | null;
  persist?: boolean;
}

export interface VerticalTerrainSummary {
  mean_slope_pct?: number | null;
  max_slope_pct?: number | null;
  min_slope_pct?: number | null;
  mean_slope_deg?: number | null;
  max_slope_deg?: number | null;
  min_elevation_m?: number | null;
  max_elevation_m?: number | null;
  mean_elevation_m?: number | null;
  min_z_m?: number | null;
  max_z_m?: number | null;
  steep_area_gt25_pct?: number | null;
  cell_size_m?: number | null;
  grid_shape?: [number, number] | number[] | null;
  valid_cell_count?: number | null;
  dem_coverage_pct?: number | null;
}

export interface VerticalEarthworkSummary {
  total_cut_volume_m3?: number | null;
  total_fill_volume_m3?: number | null;
  total_compacted_fill_volume_m3?: number | null;
  total_cut_m3?: number | null;
  total_fill_m3?: number | null;
  cut_volume_m3?: number | null;
  fill_volume_m3?: number | null;
  net_earthwork_m3?: number | null;
  balance_imbalance_pct?: number | null;
  balance_error_pct?: number | null;
  compaction_factor?: number | null;
  design_flood_level_m?: number | null;
  flood_freeboard_m?: number | null;
  flood_safety_floor_m?: number | null;
  max_retaining_wall_m_limit?: number | null;
  max_retaining_wall_m_actual?: number | null;
  partial_dem_coverage?: boolean;
}

export interface VerticalGradingPadResult {
  pad_id: string;
  name?: string | null;
  area_m2?: number | null;
  covered_area_m2?: number | null;
  dem_coverage_pct?: number | null;
  partial_dem_coverage?: boolean;
  natural_z_min_m?: number | null;
  natural_z_mean_m?: number | null;
  natural_z_max_m?: number | null;
  balanced_z_m?: number | null;
  design_z_m?: number | null;
  elevation_source?: string | null;
  flood_clamped?: boolean;
  flood_violation?: boolean;
  cut_volume_m3?: number | null;
  fill_volume_m3?: number | null;
  compacted_fill_volume_m3?: number | null;
  net_earthwork_m3?: number | null;
  balance_imbalance_pct?: number | null;
  max_retaining_wall_m_actual?: number | null;
  retaining_wall_exceeded?: boolean;
  status: PlanningSolverStatus;
  reason_code?: string;
}

export interface VerticalGradingRoadSlopeResult {
  road_id: string;
  name?: string | null;
  road_class?: string | null;
  max_allowed_grade_pct?: number | null;
  length_m?: number | null;
  sampled_segment_count?: number;
  skipped_nan_segments?: number;
  dem_coverage_pct?: number | null;
  partial_dem_coverage?: boolean;
  max_grade_pct?: number | null;
  min_grade_pct?: number | null;
  mean_grade_pct?: number | null;
  violation_segment_count?: number;
  violations?: Array<Record<string, unknown>>;
  warnings?: Array<Record<string, unknown>>;
  status: PlanningSolverStatus;
  reason_code?: string;
}

export interface VerticalGradingResponse {
  project_id?: string;
  plan_id?: string | null;
  persisted?: boolean;
  operator_rev: string;
  analysis_crs?: string | null;
  status: PlanningSolverStatus;
  reason_code: string;
  missing_inputs?: string[];
  terrain_source?: string | null;
  terrain_summary?: VerticalTerrainSummary | null;
  earthwork_summary?: VerticalEarthworkSummary | null;
  pads?: VerticalGradingPadResult[];
  road_slopes?: VerticalGradingRoadSlopeResult[];
  scene_ir_elevation_patch?: Record<string, number>;
  violations?: Array<Record<string, unknown>>;
  warnings?: Array<Record<string, unknown>>;
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer?: string;
}

// ---------------------------------------------------------------------------
// 2. Underground Space, Soil-Cover Green Discount, Civil Defense & TOD
// ---------------------------------------------------------------------------
export interface UndergroundSpaceRequest {
  project_id: string;
  parcel_boundary?: Record<string, unknown> | null;
  building_footprints?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  total_gfa_m2?: number | null;
  required_parking_spaces?: number | null;
  parking_per_100m2?: number | null;
  basement_setback_m?: number | null;
  basement_footprint?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  protected_heritage_locks?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  water_blueline?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  core_mep_ratio?: number | null;
  max_basement_levels?: number | null;
  soil_cover_depth_m?: number | null;
  soil_cover_credit_table?: Array<Record<string, unknown>> | Record<string, unknown> | null;
  green_share_natural?: number | null;
  green_share_over_slab?: number | null;
  min_green_ratio_pct?: number | null;
  civil_defense_ratio_pct?: number | null;
  tod_concourse?: Record<string, unknown> | null;
  title?: string | null;
  analysis_crs?: string | null;
  persist?: boolean;
}

export interface UndergroundEnvelope {
  parcel_area_m2?: number | null;
  building_footprint_area_m2?: number | null;
  basement_setback_m?: number | null;
  used_explicit_basement_footprint?: boolean;
  excluded_area_m2?: number | null;
  net_basement_area_m2?: number | null;
  inscribed_width_m?: number | null;
  is_narrow_layout?: boolean;
  core_mep_ratio?: number | null;
  usable_parking_area_per_floor_m2?: number | null;
}

export interface UndergroundParkingAudit {
  status: PlanningSolverStatus;
  reason_code?: string;
  total_gfa_m2?: number | null;
  effective_parking_per_100m2?: number | null;
  required_parking_spaces?: number | null;
  stall_area_m2?: number | null;
  stalls_per_floor?: number | null;
  required_levels?: number | null;
  max_basement_levels?: number | null;
  planned_levels?: number | null;
  max_parking_capacity?: number | null;
  total_net_basement_area_m2?: number | null;
  missing_inputs?: string[];
}

export interface UndergroundGreenAudit {
  status: PlanningSolverStatus;
  reason_code?: string;
  parcel_area_m2?: number | null;
  building_footprint_area_m2?: number | null;
  open_area_m2?: number | null;
  natural_soil_area_m2?: number | null;
  over_slab_area_m2?: number | null;
  soil_cover_depth_m?: number | null;
  soil_cover_credit?: number | null;
  soil_cover_credit_schedule?: Array<{ min_depth_m: number; credit: number }>;
  green_share_natural?: number | null;
  green_share_over_slab?: number | null;
  natural_soil_effective_green_m2?: number | null;
  over_slab_effective_green_m2?: number | null;
  effective_green_area_m2?: number | null;
  effective_green_ratio_pct?: number | null;
  target_min_green_ratio_pct?: number | null;
  green_ratio_deficit_pct?: number | null;
  basement_shrink_m2_needed?: number | null;
  min_soil_depth_m_needed?: number | null;
  missing_inputs?: string[];
}

export interface UndergroundCivilDefenseAudit {
  status: PlanningSolverStatus;
  reason_code?: string;
  civil_defense_ratio_pct?: number | null;
  total_gfa_m2?: number | null;
  required_civil_defense_m2?: number | null;
  total_net_basement_area_m2?: number | null;
  planned_levels?: number | null;
  deficit_m2?: number | null;
  surplus_m2?: number | null;
  missing_inputs?: string[];
}

export interface UndergroundTodConcourseAudit {
  status: PlanningSolverStatus | "not_applicable";
  reason_code?: string;
  corridor_width_m?: number | null;
  min_corridor_width_m?: number | null;
  width_compliant?: boolean | null;
  clear_height_m?: number | null;
  min_clear_height_m?: number | null;
  height_compliant?: boolean | null;
  intersects_basement?: boolean | null;
  distance_to_basement_m?: number | null;
  station_distance_m?: number | null;
  issues?: string[];
  missing_inputs?: string[];
}

export interface UndergroundSpaceResponse {
  project_id?: string;
  study_id?: string | null;
  persisted?: boolean;
  operator_rev: string;
  analysis_crs?: string | null;
  status: PlanningSolverStatus;
  overall_status?: PlanningSolverStatus;
  reason_code: string;
  sub_statuses?: Record<string, string>;
  envelope?: UndergroundEnvelope | null;
  parking_audit?: UndergroundParkingAudit | null;
  green_audit?: UndergroundGreenAudit | null;
  civil_defense_audit?: UndergroundCivilDefenseAudit | null;
  tod_concourse_audit?: UndergroundTodConcourseAudit | null;
  locked_conditions_meta?: LockedConditionsMeta | null;
  warnings?: string[];
  violations?: Array<Record<string, unknown>>;
  missing_inputs?: string[];
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer?: string;
}

// ---------------------------------------------------------------------------
// 3. Spatial Hydrology (D8 Inundation + Multi-Subcatchment PySWMM5)
// ---------------------------------------------------------------------------
export interface LidRatiosInput {
  bioretention_pct?: number;
  permeable_paving_pct?: number;
  green_roof_pct?: number;
}

export interface SpatialHydrologyRequest {
  project_id: string;
  parcel_boundary?: Record<string, unknown> | null;
  buildings?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  roads?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  dem_path?: string | null;
  elevation_points?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  dem_grid?: Record<string, unknown> | null;
  subcatchments?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  lid_ratios?: LidRatiosInput | null;
  design_storm_mm?: number | null;
  storm_duration_hr?: number | null;
  target_control_rate_pct?: number | null;
  analysis_crs?: string | null;
  persist?: boolean;
}

export interface SpatialSubcatchmentItem {
  id: string;
  area_m2?: number | null;
  area_ha?: number | null;
  slope_pct?: number | null;
  mean_elevation_m?: number | null;
  raw_imperv_pct?: number | null;
  effective_imperv_pct?: number | null;
  lid_storage_m3?: number | null;
  post_dev_peak_m3_s?: number | null;
  lid_mitigated_peak_m3_s?: number | null;
}

export interface InundationHotspotItem {
  hotspot_id: string;
  kind?: string;
  severity?: "high" | "medium" | "low" | string;
  max_pond_depth_m?: number | null;
  pond_volume_m3?: number | null;
  drainage_area_m2?: number | null;
  mitigated_by_lid?: boolean;
  geometry?: Record<string, unknown> | null;
}

export interface SpatialHydrologyResponse {
  project_id?: string;
  simulation_id?: string | null;
  persisted?: boolean;
  operator_rev: string;
  analysis_crs?: string | null;
  status: PlanningSolverStatus;
  reason_code: string;
  missing_inputs?: string[];
  engine_backend?: "pyswmm_multi_subcatchment" | "builtin_scs_cn_routing" | string | null;
  fallback_reason?: string | null;
  terrain_source?: string | null;
  site_area_m2?: number | null;
  design_storm_mm?: number | null;
  storm_duration_hr?: number | null;
  raw_impervious_pct?: number | null;
  effective_impervious_pct?: number | null;
  lid_storage_capacity_m3?: number | null;
  subcatchment_count?: number;
  subcatchments?: SpatialSubcatchmentItem[];
  annual_runoff_control_rate_pct?: number | null;
  target_control_rate_pct?: number | null;
  pre_dev_peak_discharge_m3_s?: number | null;
  post_dev_peak_discharge_m3_s?: number | null;
  lid_mitigated_peak_discharge_m3_s?: number | null;
  pre_dev_runoff_m3?: number | null;
  post_dev_runoff_m3?: number | null;
  lid_mitigated_runoff_m3?: number | null;
  required_detention_storage_m3?: number | null;
  inundation_hotspots?: InundationHotspotItem[];
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer?: string;
}

// ---------------------------------------------------------------------------
// 4. Prevailing-Wind Frontal Area Index (FAI) & LCP Ventilation Corridors
// ---------------------------------------------------------------------------
export type VentilationTier = "smooth" | "moderate" | "wind_blocking";

export interface WindRoseSectorInput {
  dir_deg: number;
  freq_pct: number;
}

export interface WindVentilationRequest {
  project_id: string;
  parcel_boundary?: Record<string, unknown> | null;
  buildings?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  wind_rose?: WindRoseSectorInput[] | null;
  prevailing_wind_dir_deg?: number | null;
  cell_size_m?: number | null;
  analysis_crs?: string | null;
  persist?: boolean;
}

export interface VentilationCorridorItem {
  corridor_id: string;
  rank?: number;
  cell_count?: number;
  length_m?: number | null;
  mean_fai?: number | null;
  max_fai?: number | null;
  total_resistance_cost?: number | null;
  geometry?: Record<string, unknown> | null;
}

export interface WindVentilationResponse {
  project_id?: string;
  simulation_id?: string | null;
  persisted?: boolean;
  operator_rev: string;
  analysis_crs?: string | null;
  status: PlanningSolverStatus;
  reason_code: string;
  missing_inputs?: string[];
  dominant_wind_dir_deg?: number | null;
  wind_sector_count?: number | null;
  grid_shape?: [number, number] | number[] | null;
  cell_size_m?: number | null;
  cell_area_m2?: number | null;
  active_cell_count?: number | null;
  mean_fai?: number | null;
  max_fai?: number | null;
  stagnation_cell_count?: number | null;
  ventilation_tier?: VentilationTier | null;
  wind_blocking_building_ids?: string[];
  corridors?: VentilationCorridorItem[];
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer?: string;
}

// ---------------------------------------------------------------------------
// 5. Municipal Utilities Capacity Balance & NIMBY Facility Siting
// ---------------------------------------------------------------------------
export type MunicipalProgramKey =
  | "residential"
  | "commercial"
  | "office"
  | "public_service"
  | "industrial";

export interface MunicipalAvailableCapacitiesInput {
  water_m3_day?: number | null;
  sewage_m3_day?: number | null;
  electric_kw?: number | null;
  heating_mw?: number | null;
}

export interface MunicipalCapacityRequest {
  project_id: string;
  program_gfa_m2?: Partial<Record<MunicipalProgramKey, number>> | null;
  climate_zone?: string | null;
  include_heating?: boolean | null;
  available_capacities?: MunicipalAvailableCapacitiesInput | null;
  simultaneity_factor?: number | null;
  facilities?: Array<Record<string, unknown>> | Record<string, unknown> | null;
  receptors?: Array<Record<string, unknown>> | Record<string, unknown> | null;
  parcels?: Array<Record<string, unknown>> | Record<string, unknown> | null;
  fire_coverage_max_m?: number | null;
  analysis_crs?: string | null;
  persist?: boolean;
}

export interface MunicipalDemands {
  water_demand_m3_day: number | null;
  sewage_discharge_m3_day: number | null;
  electric_load_kw: number | null;
  district_heating_load_mw: number | null;
}

export interface MunicipalUtilityBalanceItem {
  status: PlanningSolverStatus | "not_applicable";
  reason_code?: string;
  demand: number | null;
  available: number | null;
  utilization_pct?: number | null;
  surplus?: number | null;
  deficit?: number | null;
  unit?: string;
}

export interface MunicipalCapacityBalance {
  status: PlanningSolverStatus;
  water?: MunicipalUtilityBalanceItem | null;
  sewage?: MunicipalUtilityBalanceItem | null;
  electric?: MunicipalUtilityBalanceItem | null;
  heating?: MunicipalUtilityBalanceItem | null;
}

export interface MunicipalCapacityAuditDetail {
  operator_rev?: string;
  status: PlanningSolverStatus;
  reason_code?: string;
  climate_zone?: string | null;
  heating_applicable?: boolean;
  simultaneity_factor?: number | null;
  total_gfa_m2?: number | null;
  program_breakdown?: Record<string, Record<string, number | null>>;
  demands?: MunicipalDemands;
  capacity_balance?: MunicipalCapacityBalance;
  missing_inputs?: string[];
  violations?: Array<Record<string, unknown>>;
}

export interface MunicipalNimbySitingDetail {
  operator_rev?: string;
  analysis_crs?: string | null;
  status: PlanningSolverStatus | "not_evaluated";
  reason_code?: string;
  missing_inputs?: string[];
  checked_nimby_pairs?: number;
  fire_station_coverage?: {
    status: PlanningSolverStatus;
    fire_station_count?: number;
    max_allowed_m?: number | null;
    farthest_target_id?: string | null;
    farthest_distance_m?: number | null;
    uncovered_target_ids?: string[];
  } | null;
  violations?: Array<Record<string, unknown>>;
  overlay_geojson?: GeoJsonFeatureCollection | null;
}

export interface MunicipalCapacityResponse {
  project_id?: string;
  audit_id?: string | null;
  persisted?: boolean;
  operator_rev: string;
  analysis_crs?: string | null;
  status: PlanningSolverStatus;
  overall_status?: PlanningSolverStatus;
  reason_code: string;
  demands?: MunicipalDemands | null;
  capacity_balance?: MunicipalCapacityBalance | null;
  capacity_audit?: MunicipalCapacityAuditDetail | null;
  nimby_siting?: MunicipalNimbySitingDetail | null;
  missing_inputs?: string[];
  violations?: Array<Record<string, unknown>>;
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer?: string;
}

// ---------------------------------------------------------------------------
// API Client Methods
// ---------------------------------------------------------------------------
export function runVerticalGrading(
  payload: VerticalGradingRequest,
  signal?: AbortSignal,
): Promise<VerticalGradingResponse> {
  return apiPost<VerticalGradingResponse>(`${engineeringBase}/vertical-grading`, payload, { signal });
}

export function runUndergroundSpace(
  payload: UndergroundSpaceRequest,
  signal?: AbortSignal,
): Promise<UndergroundSpaceResponse> {
  return apiPost<UndergroundSpaceResponse>(`${engineeringBase}/underground-space`, payload, { signal });
}

export function runSpatialHydrology(
  payload: SpatialHydrologyRequest,
  signal?: AbortSignal,
): Promise<SpatialHydrologyResponse> {
  return apiPost<SpatialHydrologyResponse>(`${engineeringBase}/spatial-hydrology`, payload, { signal });
}

export function runWindVentilation(
  payload: WindVentilationRequest,
  signal?: AbortSignal,
): Promise<WindVentilationResponse> {
  return apiPost<WindVentilationResponse>(`${engineeringBase}/wind-ventilation`, payload, { signal });
}

export function runMunicipalCapacity(
  payload: MunicipalCapacityRequest,
  signal?: AbortSignal,
): Promise<MunicipalCapacityResponse> {
  return apiPost<MunicipalCapacityResponse>(`${engineeringBase}/municipal-capacity`, payload, { signal });
}
