export type NanoBananaEngineTab = "image" | "video";

export type SiteControlMode = "white_model" | "plan_white" | "depth" | "canny";

export interface StyleAnchorRef {
  turn_id: string;
  image_path: string;
  image_url: string;
  label?: string;
  cloud_synced?: boolean;
  local_asset_available?: boolean;
}

export type ImageStudioMode =
  | "generate"
  | "inpaint"
  | "transparent"
  | "segment"
  | "upscale"
  | "svg_layering"
  | "layer_decompose";

export type VideoStudioMode =
  | "text_to_video"
  | "image_to_video"
  | "first_last_frame"
  | "reference_to_video"
  | "edit"
  | "extend";

export interface ImagePriceEntry {
  usd: number;
  cny_ref: number;
  batch_usd: number;
}

export interface NanoBananaImageModel {
  id: string;
  label: string;
  short_label: string;
  tier: string;
  resolutions: string[];
  max_refs: number;
  thinking_levels: string[];
  default_thinking: string;
  capabilities: string[];
  pricing_usd: Record<string, number>;
  pricing: Record<string, ImagePriceEntry>;
  tokens: Record<string, number>;
  supports_search_grounding: boolean;
  available?: boolean;
  default_thinking_level?: string;
  relay_allowed_sizes?: string[];
  relay_estimated_yuan?: Record<string, string>;
  relay_prehold_micro?: Record<string, number>;
  relay_estimated_yuan_by_thinking?: Record<string, Record<string, string>>;
  relay_prehold_micro_by_thinking?: Record<string, Record<string, number>>;
  relay_prehold_micro_by_thinking_auto?: Record<string, Record<string, number>>;
}

export interface CostEstimate {
  model?: string;
  image_size?: string;
  resolution?: string;
  duration_sec?: number;
  tokens?: number;
  usd: number;
  cny_ref: number;
  batch_usd?: number;
  unit_label?: string;
  note?: string;
}

export interface OmniVideoModelSpec {
  id: string;
  label: string;
  short_label: string;
  resolutions: ("360p" | "720p" | "1080p" | "4k")[];
  aspect_ratios: ("16:9" | "9:16")[];
  modes: VideoStudioMode[];
  max_refs: number;
  duration_min: number;
  duration_max: number;
  interpolation_duration_max: number;
  extension_duration_max: number;
  pricing_usd_per_sec: Record<string, number>;
  paid_tier_only: boolean;
  sample_5s: Record<string, CostEstimate>;
  relay_estimated_yuan?: Record<string, string>;
}

export interface NanoBananaCatalog {
  configured: boolean;
  is_relay?: boolean;
  relay_pricing_verified?: boolean;
  base_url: string;
  gateway_label: string;
  studio_default_model: string;
  configured_default_model: string;
  usd_to_cny_ref: number;
  translation_available: boolean;
  aspect_ratios: string[];
  image_models: NanoBananaImageModel[];
  video_model: OmniVideoModelSpec;
  site_views: { id: string; label: string }[];
  planning_styles?: { id: string; name: string }[];
}

export interface UploadedMediaItem {
  /** Only set on project-scoped GIS captures, not ordinary uploads. */
  project_id?: string;
  view_preset?: string;
  control_mode?: string;
  scope?: string;
  kind: "image" | "video";
  filename: string;
  path: string;
  url: string;
  width?: number;
  height?: number;
  has_alpha?: boolean;
  size_bytes?: number;
}

export interface StudioCitation {
  title: string;
  url: string;
}

export interface NanoBananaTurn {
  id: string;
  project_id?: string;
  kind: "image" | "video";
  /** Journaled before the upstream call; absent on completed turns. */
  status?: "pending" | "interrupted" | "failed";
  job_id?: string;
  request_id?: string;
  original_url?: string;
  layer_original_urls?: string[];
  mode: string;
  model: string;
  model_label?: string;
  prompt: string;
  translated_prompt?: string;
  was_translated?: boolean;
  reference_urls?: string[];
  reference_paths?: string[];
  source_before_path?: string;
  source_before_url?: string;
  style_anchor_url?: string;
  image_url?: string;
  image_path?: string;
  width?: number;
  height?: number;
  has_alpha?: boolean;
  aspect_ratio?: string;
  image_size?: string;
  svg_url?: string;
  svg_path?: string;
  layer_urls?: string[];
  layer_paths?: string[];
  video_url?: string;
  video_path?: string;
  video_uri?: string;
  resolution?: string;
  duration_sec?: number;
  file_size_bytes?: number;
  interaction_id?: string;
  latency_ms?: number;
  notes?: string;
  cost_estimate?: CostEstimate;
  charged_yuan?: string;
  balance_yuan?: string;
  search_suggestions_html?: string;
  citations?: StudioCitation[];
  layer_count?: number;
  has_svg?: boolean;
  has_local_video?: boolean;
  origin_device_id?: string;
  cloud_synced?: boolean;
  local_asset_available?: boolean;
  created_at: string;
}

export interface NanoBananaSession {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  cloud_synced?: boolean;
  local_asset_available?: boolean;
  style_anchor?: StyleAnchorRef | null;
  turns: NanoBananaTurn[];
}
