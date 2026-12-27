import { apiGet, apiPost } from "../../services/apiClient";
import type { GeoJsonFeatureCollection } from "../../types/api";
import {
  planningBase,
  type LockedConditionsMeta,
  type PlanningSolverStatus,
} from "./planningClient";
import { buildParcelOwnershipQueryParams } from "./l4Logic";

export const districtBase = "/api/v1/harness-district";

export type TransferPolicy = "tod_priority" | "proportional_headroom" | "min_height_impact";
export type CapacityTransferParcelRole = "sending" | "receiving" | "fixed";

export interface CapacityTransferParcelInput {
  parcel_id: string;
  name?: string | null;
  geometry?: Record<string, unknown> | null;
  area_m2: number;
  landuse_code?: string;
  base_far: number;
  max_far: number;
  min_far?: number | null;
  max_height_m?: number | null;
  role: CapacityTransferParcelRole;
  achievable_gfa_m2?: number | null;
  transit_tod_bonus_far?: number | null;
  protected_heritage?: boolean;
}

export interface CapacityTransferRequest {
  project_id: string;
  unit_total_gfa_cap_m2: number;
  parcels: CapacityTransferParcelInput[];
  population_per_100m2_res?: number | null;
  district_road_capacity_pcu_hr?: number | null;
  supplied_facilities_m2?: Record<string, number> | null;
  transfer_policy?: TransferPolicy;
  auto_mode_share?: number;
  avg_occupancy?: number;
  title?: string | null;
  analysis_crs?: string | null;
  persist?: boolean;
}

export interface CapacityTransferParcelResult {
  parcel_id: string;
  name?: string | null;
  role: CapacityTransferParcelRole;
  landuse_code?: string | null;
  landuse_label?: string | null;
  area_m2: number | null;
  before_far: number | null;
  after_far: number | null;
  effective_max_far?: number | null;
  before_gfa_m2?: number | null;
  after_gfa_m2?: number | null;
  transferred_gfa_m2: number | null;
  headroom_gfa_m2?: number | null;
  protected_heritage?: boolean;
}

export interface CapacityTransferFlow {
  from_parcel_id: string;
  to_parcel_id: string;
  transferred_gfa_m2: number;
}

export interface CapacityTransferTrafficAnalysis {
  before_peak_hour_pcu_hr?: number | null;
  baseline_post_send_pcu_hr?: number | null;
  unconstrained_post_transfer_pcu_hr?: number | null;
  post_transfer_pcu_hr?: number | null;
  district_road_capacity_pcu_hr?: number | null;
  overflow_pcu_hr?: number | null;
  baseline_overflow_pcu_hr?: number | null;
  traffic_curtailed_gfa_m2?: number | null;
  assumptions?: {
    auto_mode_share?: number;
    avg_occupancy?: number;
  };
}

export interface CapacityTransferResponse {
  status: PlanningSolverStatus;
  reason_code: string;
  operator_rev: string;
  analysis_crs?: string | null;
  transfer_id?: string | null;
  title?: string | null;
  created_at?: string | null;
  receipt_id?: string | null;
  transfer_policy?: TransferPolicy;
  unit_total_gfa_cap_m2?: number | null;
  before_unit_gfa_m2?: number | null;
  after_unit_gfa_m2?: number | null;
  sending_deficit_gfa_m2?: number | null;
  total_receiving_headroom_gfa_m2?: number | null;
  total_transferred_gfa_m2?: number | null;
  unabsorbed_gfa_m2?: number | null;
  unit_balance_ok?: boolean | null;
  traffic_capacity_status?: PlanningSolverStatus | string;
  traffic_analysis?: CapacityTransferTrafficAnalysis | null;
  facility_capacity?: {
    status: PlanningSolverStatus;
    reason_code?: string;
    missing_inputs?: string[];
    estimated_population?: number | null;
    residential_gfa_m2?: number | null;
    requirements_m2?: Record<string, number> | null;
    supplied_m2?: Record<string, number> | null;
    deficits_m2?: Record<string, number> | null;
    [key: string]: unknown;
  } | null;
  locked_conditions_meta?: LockedConditionsMeta | null;
  parcels?: CapacityTransferParcelResult[];
  transfer_flows?: CapacityTransferFlow[];
  missing_inputs?: string[];
  message?: string;
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer?: string;
}

export type NetworkSubdivisionOp =
  | "connect_dead_end"
  | "widen_road"
  | "sight_chamfer"
  | "split_by_ratio"
  | "merge";

export interface NetworkSubdivisionRequest {
  project_id: string;
  op: NetworkSubdivisionOp;
  target_road_ref?: string | null;
  connect_to_road_ref?: string | null;
  new_width_m?: number;
  existing_width_m?: number | null;
  proposed_width_m?: number | null;
  min_buildable_area_m2?: number;
  chamfer_m?: number;
  proximity_tolerance_m?: number;
  parcel_refs?: string[] | null;
  split_axis?: "major" | "along_major_axis" | "minor" | "along_minor_axis" | "by_road_ref";
  split_ratios?: number[] | null;
  split_line_road_ref?: string | null;
  internal_road_width_m?: number;
  roads?: Array<Record<string, unknown>> | null;
  parcels?: Array<Record<string, unknown>> | null;
  protected_locks?: Array<Record<string, unknown>> | null;
  title?: string | null;
  analysis_crs?: string | null;
  persist?: boolean;
}

export interface NetworkSubdivisionResponse {
  status: PlanningSolverStatus;
  reason_code: string;
  operator_rev: string;
  analysis_crs?: string | null;
  op: NetworkSubdivisionOp;
  op_kind?: NetworkSubdivisionOp;
  draft_id?: string | null;
  title?: string | null;
  created_at?: string | null;
  receipt_id?: string | null;
  target_road_ref?: string | null;
  connect_to_road_ref?: string | null;
  connector_length_m?: number | null;
  before?: Record<string, unknown> | null;
  after?: Record<string, unknown> | null;
  delta?: Record<string, unknown> | null;
  collisions?: Array<{ lock_ref?: string; overlap_area_m2?: number | null; [key: string]: unknown }>;
  widening_strip_area_m2?: number | null;
  total_deducted_area_m2?: number | null;
  deducted_area_m2?: number | null;
  before_area_m2?: number | null;
  after_area_m2?: number | null;
  chamfered_corner_count?: number | null;
  area_conservation_error_m2?: number | null;
  blocked_parcel_ids?: string[];
  parcels?: Array<Record<string, unknown>> | null;
  children?: Array<Record<string, unknown>> | null;
  internal_roads?: Array<Record<string, unknown>> | null;
  merged_parcel?: Record<string, unknown> | null;
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer?: string;
}

export type OwnershipClass =
  | "state_owned_allocated"
  | "state_owned_granted"
  | "collective_construction"
  | "private_residential_strata"
  | "public_institution"
  | "mixed_unknown";

export type RelocationRiskTier = "low" | "medium" | "high" | "critical_holdout_risk";

export type RenewalMode =
  | "organic_mixed"
  | "micro_renewal"
  | "partial_demolition"
  | "full_demolition";

export interface ParcelOwnershipInput {
  parcel_id: string;
  ownership_class: OwnershipClass;
  area_m2: number;
  household_count?: number;
  owner_count?: number | null;
  consent_rate_pct?: number | null;
  existing_gfa_m2?: number | null;
  source_ref?: string | null;
  note?: string | null;
}

export interface ParcelOwnershipRecord extends ParcelOwnershipInput {
  project_id?: string;
  updated_at?: string;
  verified_by?: string | null;
}

export interface OwnershipFragmentationResult {
  status: PlanningSolverStatus;
  reason_code?: string;
  renewal_mode?: RenewalMode | string;
  parcel_count?: number;
  total_area_m2?: number | null;
  total_households?: number | null;
  households_per_ha?: number | null;
  ownership_class_shares?: Record<string, number>;
  shannon_entropy?: number | null;
  normalized_entropy?: number | null;
  fragmentation_index: number | null;
  weighted_consent_rate_pct: number | null;
  household_weighted_consent_rate_pct?: number | null;
  consent_coverage_pct?: number | null;
  consent_threshold_pct?: number | null;
  relocation_risk_tier: RelocationRiskTier | string | null;
  holdout_parcels?: string[];
  missing_consent_parcels?: string[];
  missing_inputs?: string[];
}

export interface ParcelOwnershipResponse {
  project_id: string;
  records: ParcelOwnershipRecord[];
  fragmentation: OwnershipFragmentationResult;
}

export interface ParcelOwnershipSaveRequest {
  project_id: string;
  records: ParcelOwnershipInput[];
  renewal_mode?: RenewalMode;
  consent_threshold_pct?: number | null;
}

export interface ParcelOwnershipSaveResponse {
  project_id: string;
  saved_count: number;
  records: ParcelOwnershipRecord[];
  fragmentation: OwnershipFragmentationResult;
}

export interface RenewalProformaRequest {
  project_id: string;
  site_area_m2?: number | null;
  demolish_gfa_m2?: number | null;
  retain_renovate_gfa_m2?: number | null;
  new_build_gfa_m2?: number | null;
  resettlement_return_gfa_m2?: number;
  public_handover_gfa_m2?: number;
  self_held_operating_gfa_m2?: number;
  underground_gfa_m2?: number;
  relocation_cost_per_m2?: number | null;
  renovation_cost_per_m2?: number | null;
  new_build_cost_per_m2?: number | null;
  underground_cost_per_m2?: number | null;
  sale_price_per_m2?: number | null;
  annual_rent_per_m2?: number | null;
  discount_rate_pct?: number | null;
  horizon_years?: number | null;
  min_target_irr_pct?: number | null;
  government_subsidy_cny?: number;
  locked_max_far?: number | null;
  debt_ratio_pct?: number;
  debt_interest_rate_pct?: number;
  transition_rent_per_m2_yr?: number;
  transition_years?: number;
  infra_share_cny?: number;
  land_premium_cny?: number;
  occupancy_curve?: number[] | null;
  opex_ratio_pct?: number;
  cap_rate_pct?: number | null;
  phasing_weights?: number[] | null;
  absorption_weights?: number[] | null;
  title?: string | null;
  note?: string | null;
  persist?: boolean;
}

export interface RenewalCashFlowRow {
  year: number;
  capex_cny?: number | null;
  sales_revenue_cny?: number | null;
  operating_noi_cny?: number | null;
  terminal_value_cny?: number | null;
  subsidy_cny?: number | null;
  net_cf_cny?: number | null;
  discounted_cf_cny?: number | null;
  cumulative_cf_cny?: number | null;
  cumulative_discounted_cf_cny?: number | null;
  [key: string]: unknown;
}

export interface RenewalProformaResponse {
  status: PlanningSolverStatus;
  reason_code: string;
  operator_rev?: string;
  model_id?: string | null;
  title?: string | null;
  model_digest?: string | null;
  created_at?: string | null;
  receipt_id?: string | null;
  missing_inputs?: string[];
  current_far?: number | null;
  total_site_far: number | null;
  saleable_gfa_m2?: number | null;
  capex_breakdown?: Record<string, number> | null;
  total_capex_cny: number | null;
  total_sales_revenue_cny?: number | null;
  total_operating_noi_cny?: number | null;
  total_terminal_value_cny?: number | null;
  total_subsidy_cny?: number | null;
  total_revenue_cny: number | null;
  net_profit_cny: number | null;
  static_profit_margin_pct: number | null;
  npv_cny: number | null;
  irr_pct: number | null;
  dynamic_payback_years: number | null;
  peak_funding_gap_cny: number | null;
  break_even_far: number | null;
  locked_max_far: number | null;
  feasible_under_locked_far: boolean | null;
  needed_subsidy_cny: number | null;
  needed_extra_far: number | null;
  needed_cost_reduction_pct: number | null;
  planning_conditions_meta?: LockedConditionsMeta | null;
  cash_flow_table?: RenewalCashFlowRow[];
  disclaimer?: string;
}

export interface RuralConsolidationRequest {
  project_id: string;
  village_name?: string;
  existing_farmland_patches?: Array<Record<string, unknown>> | null;
  consolidated_farmland_patches?: Array<Record<string, unknown>> | null;
  agri_roads_or_canals?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  occupied_farmland_records?: Array<Record<string, unknown>> | null;
  supplemented_farmland_records?: Array<Record<string, unknown>> | null;
  tractor_access_radius_m?: number;
  idle_homesteads?: Array<Record<string, unknown>> | null;
  reclamation_yield_ratio?: number;
  village_self_retained_quota_m2?: number;
  point_supply_allocations?: Array<Record<string, unknown>> | null;
  proposed_sites?: Array<Record<string, unknown>> | null;
  flood_inundation_zones?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  geohazard_zones?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  geohazard_buffer_m?: number;
  steep_slope_gt25_zones?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  permanent_population?: number | null;
  elderly_65_plus_pct?: number | null;
  holiday_peak_population?: number | null;
  distance_to_township_km?: number | null;
  provided_facilities?: Record<string, boolean | number> | null;
  water_l_per_capita_day?: number;
  sewage_discharge_coeff?: number;
  parking_spaces_per_100_peak_pop?: number;
  boundary_revision?: string | null;
  project_version?: number | null;
  note?: string | null;
  analysis_crs?: string | null;
  persist?: boolean;
}

export interface RuralFarmlandPatchMetrics {
  patch_count?: number | null;
  total_area_m2?: number | null;
  mean_patch_ha?: number | null;
  largest_patch_ratio_pct?: number | null;
  compaction_index?: number | null;
}

export interface RuralHazardCheckDetail {
  status: PlanningSolverStatus;
  reason_code?: string;
  overlap_area_m2?: number | null;
  buffer_m?: number | null;
  overlap_geojson?: Record<string, unknown> | null;
  site_overlaps?: Array<Record<string, unknown>>;
}

export interface RuralConsolidationResponse {
  status: PlanningSolverStatus;
  overall_status?: PlanningSolverStatus | null;
  reason_code: string;
  operator_rev: string;
  analysis_crs?: string | null;
  village_name?: string;
  plan_id?: string | null;
  result_digest?: string | null;
  created_at?: string | null;
  receipt_id?: string | null;
  sub_statuses?: Record<string, PlanningSolverStatus>;
  farmland_consolidation?: {
    status: PlanningSolverStatus;
    reason_code?: string;
    analysis_crs?: string | null;
    before?: RuralFarmlandPatchMetrics | null;
    after?: RuralFarmlandPatchMetrics | null;
    consolidation_delta?: {
      patch_count_delta?: number | null;
      mean_patch_ha_delta?: number | null;
      largest_patch_ratio_delta_pct?: number | null;
      compaction_index_delta?: number | null;
      contiguity_improved?: boolean | null;
    } | null;
    tractor_access?: {
      status: PlanningSolverStatus;
      reason_code?: string;
      access_radius_m?: number | null;
      coverage_ratio_pct?: number | null;
      before_coverage_ratio_pct?: number | null;
      covered_area_m2?: number | null;
      uncovered_area_m2?: number | null;
      total_farmland_area_m2?: number | null;
    } | null;
    quality_balance?: {
      status: PlanningSolverStatus;
      reason_code?: string;
      raw_occupied_m2?: number | null;
      raw_supplemented_m2?: number | null;
      raw_net_balance_m2?: number | null;
      weighted_occupied_m2?: number | null;
      weighted_supplemented_m2?: number | null;
      weighted_net_balance_m2?: number | null;
      missing_inputs?: string[];
    } | null;
    missing_inputs?: string[];
    violations?: Array<Record<string, unknown>>;
    [key: string]: unknown;
  } | null;
  homestead_reclamation?: {
    status: PlanningSolverStatus;
    reason_code?: string;
    analysis_crs?: string | null;
    reclamation_yield_ratio?: number | null;
    idle_homestead_count?: number | null;
    total_idle_area_m2?: number | null;
    reclaimed_farmland_m2?: number | null;
    village_self_retained_quota_m2?: number | null;
    transferable_quota_m2?: number | null;
    point_supply_count?: number | null;
    point_supply_total_m2?: number | null;
    remaining_quota_m2?: number | null;
    overflow_m2?: number | null;
    missing_inputs?: string[];
    violations?: Array<Record<string, unknown>>;
    [key: string]: unknown;
  } | null;
  hazard_avoidance?: {
    status: PlanningSolverStatus;
    reason_code?: string;
    analysis_crs?: string | null;
    checked_site_count?: number | null;
    unverified_site_ids?: string[];
    geohazard_buffer_m?: number | null;
    checks?: {
      flood_inundation?: RuralHazardCheckDetail;
      geohazard?: RuralHazardCheckDetail;
      steep_slope_gt25?: RuralHazardCheckDetail;
    };
    missing_inputs?: string[];
    violations?: Array<{ code?: string; message?: string; hazard_type?: string; overlap_area_m2?: number; [key: string]: unknown }>;
    [key: string]: unknown;
  } | null;
  elastic_facilities?: {
    status: PlanningSolverStatus;
    reason_code?: string;
    missing_inputs?: string[];
    permanent_population?: number | null;
    elderly_65_plus_pct?: number | null;
    is_high_aging_village?: boolean | null;
    holiday_peak_population?: number | null;
    design_peak_population?: number | null;
    peak_to_permanent_ratio?: number | null;
    distance_to_township_km?: number | null;
    township_shared_eligible?: boolean | null;
    aging_care?: {
      status: PlanningSolverStatus;
      reason_code?: string;
      required_village_facilities?: string[];
      has_clinic?: boolean | null;
      has_elderly_canteen_or_daycare?: boolean | null;
      missing_facilities?: string[];
    } | null;
    township_service_tier?: {
      status: PlanningSolverStatus;
      reason_code?: string;
      township_shared_eligible?: boolean | null;
      shared_facilities?: string[];
      missing_village_facilities?: string[];
    } | null;
    seasonal_infrastructure?: {
      status: PlanningSolverStatus;
      reason_code?: string;
      required_water_m3_day?: number | null;
      supplied_water_m3_day?: number | null;
      water_deficit_m3_day?: number | null;
      required_sewage_m3_day?: number | null;
      supplied_sewage_m3_day?: number | null;
      sewage_deficit_m3_day?: number | null;
      required_parking_spaces?: number | null;
      supplied_parking_spaces?: number | null;
      parking_deficit_spaces?: number | null;
    } | null;
    violations?: Array<Record<string, unknown>>;
    [key: string]: unknown;
  } | null;
  violations?: Array<{ code?: string; message?: string; severity?: string; [key: string]: unknown }>;
  missing_inputs?: string[];
  overlay_geojson?: GeoJsonFeatureCollection | null;
  disclaimer?: string;
}

export function solveDistrictCapacityTransfer(
  payload: CapacityTransferRequest,
  signal?: AbortSignal,
): Promise<CapacityTransferResponse> {
  return apiPost<CapacityTransferResponse>(`${districtBase}/capacity-transfer`, payload, { signal });
}

export function runNetworkSubdivision(
  payload: NetworkSubdivisionRequest,
  signal?: AbortSignal,
): Promise<NetworkSubdivisionResponse> {
  return apiPost<NetworkSubdivisionResponse>(`${districtBase}/network-subdivision`, payload, { signal });
}

export interface FetchParcelOwnershipOptions {
  renewal_mode?: RenewalMode;
  consent_threshold_pct?: number | null;
}

export function fetchParcelOwnership(
  projectId: string,
  signal?: AbortSignal,
  options?: FetchParcelOwnershipOptions,
): Promise<ParcelOwnershipResponse> {
  return apiGet<ParcelOwnershipResponse>(
    `${districtBase}/ownership`,
    buildParcelOwnershipQueryParams(projectId, options),
    { signal },
  );
}

/**
 * Human UI Action ONLY (C7): backend `OwnershipUpsertBody` enforces `extra="forbid"`
 * and `post_ownership_upsert` binds `verified_by="human_ui"` server-side.
 */
export function saveParcelOwnership(
  payload: ParcelOwnershipSaveRequest,
  signal?: AbortSignal,
): Promise<ParcelOwnershipSaveResponse> {
  return apiPost<ParcelOwnershipSaveResponse>(`${districtBase}/ownership`, payload, { signal });
}

export function solveRenewalProforma(
  payload: RenewalProformaRequest,
  signal?: AbortSignal,
): Promise<RenewalProformaResponse> {
  return apiPost<RenewalProformaResponse>(`${districtBase}/renewal-proforma`, payload, { signal });
}

export function solveRuralConsolidation(
  payload: RuralConsolidationRequest,
  signal?: AbortSignal,
): Promise<RuralConsolidationResponse> {
  return apiPost<RuralConsolidationResponse>(`${planningBase}/rural-consolidation`, payload, { signal });
}
