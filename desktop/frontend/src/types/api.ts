export type StudioId = "overview" | "site" | "diagnosis" | "strategy" | "masterplan" | "studio" | "delivery" | "nano-banana" | "datav-popout";

export type InspectorTabId =
  | "projects" | "jobs" | "intake" | "audit" | "documents"
  | "syntax" | "targeting" | "massing" | "vision" | "negotiation" | "matrix"
  | "landuse" | "systems" | "detail" | "aigc" | "phasing" | "guideline" | "atlas" | "hearing"
  | "image" | "video";

export type StudioRoute = "home" | "wb1" | "wb2" | "wb3" | "datav-popout";

export type StudioSubTab =
  | "diagnosis"
  | "assets"
  | "datav"
  | "strategy"
  | "master-plan"
  | "detail"
  | "aigc"
  | "delivery"
  | "guideline"
  | "systems"
  | "timing"
  | "skills";

export interface StageMetadata {
  code: string;
  name: string;
  phase: string;
  route: StudioRoute;
  subTab: StudioSubTab;
  description: string;
}

export interface ProjectInfo {
  id: string;
  project_id?: string;
  name: string;
  city?: string;
  description?: string;
  created_at?: string;
  updated_at?: string;
  is_default?: boolean;
  [key: string]: any;
}

export interface EngineStatusHud {
  status?: string;
  active_project_id?: string;
  active_project_name?: string;
  duckdb_version?: string;
  spatial_extension?: boolean;
  rustworkx_available?: boolean;
  llm_provider?: string;
  llm_model?: string;
  llm_configured?: boolean;
  mode?: "online" | "unconfigured";
  sd_configured?: boolean;
  sd_url?: string;
  image_provider?: "auto" | "gemini" | "sd_webui" | string;
  gemini_image_configured?: boolean;
  rag_rules_count?: number;
  total_buildings?: number;
  total_plots?: number;
  total_roads?: number;
  engines?: Record<string, any>;
  [key: string]: any;
}

export interface FusedPlot {
  plot_id: string;
  name: string;
  area_m2: number;
  bldg_count: number;
  footprint_sum_m2?: number;
  gfa_sum_m2?: number;
  bcr: number;
  far: number;
  avg_floor: number;
  existing_height_m?: number;
  custom_height_m?: number | null;
  effective_height_m?: number;
  height_limit_m?: number;
  podium_height_m?: number;
  tower_coverage_ratio?: number;
  setback_m?: number;
  floor_height_m?: number;
  planned_far?: number;
  planned_bcr?: number;
  planned_green_ratio?: number;
  planned_gfa_m2?: number;
  estimated_floors?: number;
  landuse_code?: string;
  landuse_label?: string;
  landuse_color?: [number, number, number];
  renewal_mode?: string;
  height_exceeded?: boolean;
  solar_spacing_coeff?: number;
  solar_spacing_m?: number;
  hist_bldg_count?: number;
  dominant_landuse?: string;
  poi_count?: number;
  poi_density: number;
  gvi_mean: number;
  svf_mean: number;
  nlp_sentiment_mean?: number;
  syntax_int_mean: number;
  traffic_load_mean?: number;
  mpi_score?: number;
  priority_tier?: string;
  rank?: number;
  lon?: number;
  lat?: number;
  centroid?: [number, number];
  updated_at?: string;
  [key: string]: any;
}

export interface GeoJsonFeature<P = Record<string, any>> {
  type: "Feature";
  id?: string | number;
  geometry: {
    type: string;
    coordinates: any;
  };
  properties: P;
}

export interface GeoJsonFeatureCollection<P = Record<string, any>> {
  type: "FeatureCollection";
  features: Array<GeoJsonFeature<P>>;
}

export interface MpiResult {
  ranking: FusedPlot[];
  weights?: Record<string, number>;
  summary?: Record<string, any>;
  top_plot?: FusedPlot | null;
  [key: string]: any;
}

export type MapDrawMode = "none" | "plot" | "syntax-scope" | "boundary";

export interface OsmContextMeta {
  mounted: boolean;
  osm_dir?: string;
  province_id?: string;
  region?: string;
  data_year?: string;
  snapshot_date?: string;
  buffer_m?: number;
  dx_m?: number;
  dy_m?: number;
  mask_expand_m?: number;
  layer_states?: Record<string, string>;
  context_counts?: Record<string, number>;
  fused_counts?: Record<string, { user: number; osm_context: number; status?: string }>;
  attribution?: string;
  project_version?: number;
  [key: string]: any;
}

export interface GisProvinceEntry {
  id: string;
  name_zh: string;
  pinyin: string;
  adcode: string;
  approx_mb: number;
  geofabrik_url: string;
  github_asset: string;
  github_url: string;
  crs: string;
  license: string;
  attribution: string;
  mirror_snapshot_month: string;
  mirror_snapshot_date?: string;
  data_year: string;
}

export interface LocalGisDownloadItem {
  dataset_id: string;
  kind: "osm_province" | "admin_boundary" | string;
  province_id?: string;
  adcode?: string;
  region: string;
  data_year: string;
  snapshot_month?: string;
  snapshot_date?: string;
  baseline?: string;
  approval_no?: string;
  crs: string;
  source: string;
  extract_dir?: string;
  output_dir?: string;
  geojson_path?: string | null;
  shp_path?: string | null;
  size_bytes?: number;
  audit?: { status: string; layer_count: number; issue_count: number };
  [key: string]: any;
}

export interface SpatialSyntaxSummary {
  total_segments: number;
  computed_segments?: number;
  user_segments?: number;
  osm_segments?: number;
  stitched_crossings?: number;
  max_int_r400?: number;
  mean_int_r400?: number;
  max_int_r800?: number;
  mean_int_r800?: number;
  max_int_rn?: number;
  mean_int_rn?: number;
  max_choice_norm?: number;
  mean_choice_norm?: number;
  scope_mode?: "full" | "boundary" | "custom_polygon" | string;
  buffer_m?: number;
  include_osm_context?: boolean;
  include_footpaths?: boolean;
  osm_data_year?: string;
  weight_model?: string;
  scope_geojson?: GeoJsonFeature | null;
  project_version?: number;
  top_roads?: Array<Record<string, any>>;
  [key: string]: any;
}

export interface BackgroundJob {
  id: string;
  job_id?: string;
  type?: string;
  job_type?: string;
  title?: string;
  name?: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled" | string;
  progress: number;
  message?: string;
  output_path?: string;
  artifact_path?: string;
  result?: Record<string, any>;
  logs?: string[];
  created_at?: string;
  updated_at?: string;
  [key: string]: any;
}

export interface BinaryLayerHeader {
  layer: string;
  count: number;
  stride: number;
  fields: string[];
  bounds?: [number, number, number, number];
  [key: string]: any;
}

export interface BinaryLayerPayload {
  header: BinaryLayerHeader;
  data: Float32Array;
}

export interface CopilotCitation {
  id?: string;
  source: string;
  clause?: string;
  category?: string;
  snippet?: string;
  score?: number;
  [key: string]: any;
}

export interface CopilotTokenUsage {
  input_tokens?: number | null;
  cache_read_tokens?: number | null;
  cache_write_tokens?: number | null;
  thought_tokens?: number | null;
  output_tokens?: number | null;
  total_tokens?: number | null;
}

export interface CopilotMessage {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  timestamp: string;
  stage_label?: string;
  citations?: CopilotCitation[];
  thought?: string;
  model?: string;
  thinking_level?: string | null;
  usage?: CopilotTokenUsage | null;
  charged_yuan?: string | null;
  ephemeral?: boolean;
  streaming?: boolean;
}

export interface SystemSettingsPayload {
  llm_provider?: string;
  llm_model?: string;
  llm_base_url?: string;
  llm_api_key?: string;
  llm_api_key_masked?: string;
  image_provider?: "auto" | "gemini" | "sd_webui" | "offline" | string;
  gemini_api_key?: string;
  gemini_api_key_masked?: string;
  has_gemini_key?: boolean;
  gemini_base_url?: string;
  gemini_image_model?: string;
  sd_api_url?: string;
  baidu_ak?: string;
  baidu_ak_masked?: string;
  has_baidu_ak?: boolean;
  streetview_dir?: string;
  student_name?: string;
  student_id?: string;
  student_school?: string;
  student_major?: string;
  course_name?: string;
  amap_api_key?: string;
  amap_key_masked?: string;
  [key: string]: any;
}

export interface ProjectViewport {
  fit_source?: "boundary" | "layers" | "empty";
  nav_center?: [number, number] | null;
  nav_zoom?: number | null;
  fit_revision?: string | null;
  fit_bbox?: [number, number, number, number] | null;
  project_id?: string;
  project_version?: number;
  bbox?: [number, number, number, number] | null;
  center?: [number, number] | null;
  longitude?: number | null;
  latitude?: number | null;
  zoom?: number;
  solar_coeff?: number | null;
}

export interface StudioCityPreset {
  id: string;
  city: string;
  name: string;
  center: [number, number];
  bbox: [number, number, number, number];
  clone_default: boolean;
}

export type SyntaxMetricKey = "int_r400" | "int_r800" | "int_rn" | "choice_norm";

export type SolarSeasonKey = "winter" | "great_cold" | "equinox" | "summer";

export type BuildingExtractTargetMode =
  | "osm_context_enrich"
  | "project_buildings"
  | "export_only";

export interface RsKernelStatus {
  rust_available: boolean;
  mode: "rust_cdylib" | "python_fallback" | string;
  version: number | null;
  dll_path: string | null;
}

export interface BuildingExtractStatusPayload {
  status: string;
  rust_kernel: RsKernelStatus;
  default_city62_dir: string;
  rar_extractor: string | null;
  rar_extractor_path: string | null;
  project_id: string;
  project_name: string;
  active_city: string;
  project_bbox: [number, number, number, number] | null;
  torch_device: string;
  gba: {
    data_year: string;
    license: string;
    citation: string;
  };
}

export interface City62CatalogEntry {
  city: string;
  source_format: string;
  source_path: string;
  source_name: string;
  source_size_bytes: number;
  approx_mb: number;
  cached: boolean;
  parquet_path: string | null;
  feature_count: number | null;
  bbox: [number, number, number, number] | null;
  mean_floor: number | null;
  recommended: boolean;
}

export interface City62CatalogPayload {
  status: string;
  source_dir: string;
  source_exists: boolean;
  cache_dir: string;
  rar_extractor: string | null;
  rar_extractor_path: string | null;
  city_count: number;
  cached_count: number;
  cities: City62CatalogEntry[];
  license_notice: string;
}

export interface RsImageryInspectPayload {
  status: string;
  image_path: string;
  file_name: string;
  format: string;
  width: number;
  height: number;
  bands: number;
  georeferenced: boolean;
  crs: string;
  bbox: [number, number, number, number] | null;
  gsd_m_per_px: number | null;
  used_project_fallback_bbox?: boolean;
  rust_kernel?: RsKernelStatus;
}
