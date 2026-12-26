import { apiGet, apiPost } from "../../services/apiClient";
import type { GeoJsonFeatureCollection } from "../../types/api";
import {
  planningBase,
  type LockedConditionsMeta,
  type PlanningSolverStatus,
} from "./planningClient";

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
  persist?: boolean;
}

export interface CapacityTransferParcelResult {
  parcel_id: string;
  name?: string | null;
  role: CapacityTransferParcelRole;
  area_m2: number | null;
  landuse_code?: string | null;
  before_far: number | null;
  after_far: number | null;
  before_gfa_m2?: number | null;
  after_gfa_m2?: number | null;
  transferred_gfa_m2: number | null;
  headroom_m2?: number | null;
  effective_max_far?: number | null;
  clamped_by_lock?: boolean;
  status?: PlanningSolverStatus;
}

export interface CapacityTransferFlow {
  from_parcel_id: string;
  to_parcel_id: string;
  transferred_gfa_m2: number;
}

export interface CapacityTransferResponse {
  status: PlanningSolverStatus;
  reason_code: string;
  operator_rev: string;
  transfer_id?: string | null;
  unit_total_gfa_cap_m2: number | null;
  baseline_unit_gfa_m2: number | null;
  post_transfer_unit_gfa_m2: number | null;
  total_sending_deficit_m2: number | null;
  total_transferred_gfa_m2: number | null;
  unabsorbed_gfa_m2: number | null;
  unit_balance_ok: boolean | null;
  traffic_capacity_status: PlanningSolverStatus | string;
  traffic_summary?: {
    peak_hour_pcu?: number | null;
    district_road_capacity_pcu_hr?: number | null;
    utilization_ratio?: number | null;
    status?: PlanningSolverStatus;
    [key: string]: unknown;
  } | null;
  facility_capacity?: {
    status: PlanningSolverStatus;
    reason_code?: string;
    estimated_population?: number | null;
    requirements_m2?: Record<string, number> | null;
    deficits_m2?: Record<string, number> | null;
    [key: string]: unknown;
  } | null;
  locked_conditions_meta?: LockedConditionsMeta | null;
  parcels: CapacityTransferParcelResult[];
  transfer_flows?: CapacityTransferFlow[];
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
  new_width_m?: number | null;
  existing_width_m?: number | null;
  proposed_width_m?: number | null;
  min_buildable_area_m2?: number | null;
  chamfer_m?: number | null;
  parcel_refs?: string[] | null;
  split_axis?: string | null;
  split_ratios?: number[] | null;
  split_line_road_ref?: string | null;
  internal_road_width_m?: number | null;
  roads?: Array<Record<string, unknown>> | null;
  parcels?: Array<Record<string, unknown>> | null;
  protected_locks?: Array<Record<string, unknown>> | null;
  persist?: boolean;
}

export interface NetworkSubdivisionResponse {
  status: PlanningSolverStatus;
  reason_code: string;
  operator_rev: string;
  op: NetworkSubdivisionOp;
  draft_id?: string | null;
  before_metrics?: Record<string, unknown> | null;
  after_metrics?: Record<string, unknown> | null;
  deducted_area_m2?: number | null;
  area_conservation_error_m2?: number | null;
  child_parcels?: Array<Record<string, unknown>> | null;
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
  household_count?: number | null;
  owner_count?: number | null;
  consent_rate_pct?: number | null;
  existing_gfa_m2?: number | null;
  source_ref?: string | null;
  note?: string | null;
}

export interface ParcelOwnershipRecord extends ParcelOwnershipInput {
  record_id?: string;
  updated_at?: string;
  verified_by?: string | null;
}

export interface OwnershipFragmentationResult {
  status: PlanningSolverStatus;
  reason_code?: string;
  parcel_count?: number;
  total_area_m2?: number | null;
  total_households?: number | null;
  fragmentation_index: number | null;
  shannon_entropy?: number | null;
  households_per_ha?: number | null;
  weighted_consent_rate_pct: number | null;
  consent_threshold_pct?: number | null;
  consent_met?: boolean | null;
  relocation_risk_tier: RelocationRiskTier | string | null;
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
  site_area_m2: number;
  demolish_gfa_m2: number;
  retain_renovate_gfa_m2: number;
  new_build_gfa_m2: number;
  resettlement_return_gfa_m2?: number | null;
  public_handover_gfa_m2?: number | null;
  self_held_operating_gfa_m2?: number | null;
  underground_gfa_m2?: number | null;
  relocation_cost_per_m2?: number | null;
  renovation_cost_per_m2?: number | null;
  new_build_cost_per_m2?: number | null;
  underground_cost_per_m2?: number | null;
  sale_price_per_m2?: number | null;
  annual_rent_per_m2?: number | null;
  discount_rate_pct?: number | null;
  horizon_years?: number | null;
  min_target_irr_pct?: number | null;
  government_subsidy_cny?: number | null;
  locked_max_far?: number | null;
  debt_ratio_pct?: number | null;
  debt_interest_rate_pct?: number | null;
  persist?: boolean;
}

export interface RenewalCashFlowRow {
  year: number;
  capex_cny?: number | null;
  revenue_cny?: number | null;
  noi_cny?: number | null;
  net_cf_cny?: number | null;
  cumulative_cf_cny?: number | null;
  discounted_cf_cny?: number | null;
  [key: string]: unknown;
}

export interface RenewalProformaResponse {
  status: PlanningSolverStatus;
  reason_code: string;
  operator_rev: string;
  model_id?: string | null;
  missing_inputs?: string[];
  total_capex_cny: number | null;
  total_revenue_cny: number | null;
  net_profit_cny: number | null;
  static_profit_margin_pct: number | null;
  npv_cny: number | null;
  irr_pct: number | null;
  dynamic_payback_years: number | null;
  peak_funding_gap_cny: number | null;
  total_site_far: number | null;
  break_even_far: number | null;
  locked_max_far: number | null;
  feasible_under_locked_far: boolean | null;
  needed_subsidy_cny: number | null;
  needed_extra_far: number | null;
  needed_cost_reduction_pct: number | null;
  cash_flow_table?: RenewalCashFlowRow[];
  locked_conditions_meta?: LockedConditionsMeta | null;
  disclaimer?: string;
}

export interface RuralConsolidationRequest {
  project_id: string;
  village_name?: string | null;
  existing_farmland_patches?: Array<Record<string, unknown>> | null;
  consolidated_farmland_patches?: Array<Record<string, unknown>> | null;
  agri_roads_or_canals?: Array<Record<string, unknown>> | null;
  occupied_farmland_records?: Array<Record<string, unknown>> | null;
  supplemented_farmland_records?: Array<Record<string, unknown>> | null;
  idle_homesteads?: Array<Record<string, unknown>> | null;
  reclamation_yield_ratio?: number | null;
  village_self_retained_quota_m2?: number | null;
  point_supply_allocations?: Array<Record<string, unknown>> | null;
  proposed_sites?: Array<Record<string, unknown>> | null;
  flood_inundation_zones?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  geohazard_zones?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  geohazard_buffer_m?: number | null;
  steep_slope_gt25_zones?: Record<string, unknown> | Array<Record<string, unknown>> | null;
  permanent_population?: number | null;
  elderly_65_plus_pct?: number | null;
  holiday_peak_population?: number | null;
  distance_to_township_km?: number | null;
  provided_facilities?: Record<string, boolean | number> | null;
  persist?: boolean;
}

export interface RuralConsolidationResponse {
  status: PlanningSolverStatus;
  overall_status?: PlanningSolverStatus | null;
  reason_code: string;
  operator_rev: string;
  plan_id?: string | null;
  farmland_consolidation?: {
    status: PlanningSolverStatus;
    reason_code?: string;
    before_patch_count?: number | null;
    after_patch_count?: number | null;
    before_mean_patch_ha?: number | null;
    after_mean_patch_ha?: number | null;
    largest_patch_ratio_pct?: number | null;
    irrigation_coverage_pct?: number | null;
    quality_weighted_balance?: number | null;
    [key: string]: unknown;
  } | null;
  homestead_reclamation?: {
    status: PlanningSolverStatus;
    reason_code?: string;
    idle_homestead_count?: number | null;
    idle_area_m2?: number | null;
    reclamation_yield_ratio?: number | null;
    reclaimed_farmland_m2?: number | null;
    transferable_quota_m2?: number | null;
    point_supply_used_m2?: number | null;
    [key: string]: unknown;
  } | null;
  hazard_avoidance?: {
    status: PlanningSolverStatus;
    reason_code?: string;
    intrusion_count?: number | null;
    flood_overlap_m2?: number | null;
    geohazard_overlap_m2?: number | null;
    steep_slope_overlap_m2?: number | null;
    missing_layers?: string[];
    [key: string]: unknown;
  } | null;
  elastic_facilities?: {
    status: PlanningSolverStatus;
    reason_code?: string;
    high_aging_mode?: boolean | null;
    township_shared_eligible?: boolean | null;
    required_village_facilities?: string[];
    missing_village_facilities?: string[];
    peak_water_m3_day?: number | null;
    peak_sewage_m3_day?: number | null;
    peak_parking_spaces?: number | null;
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

export function fetchParcelOwnership(
  projectId: string,
  signal?: AbortSignal,
): Promise<ParcelOwnershipResponse> {
  return apiGet<ParcelOwnershipResponse>(`${districtBase}/ownership`, { project_id: projectId }, { signal });
}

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
