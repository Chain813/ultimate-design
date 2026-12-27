import {
  buildApiUrl,
  ensureRuntimeInitialized,
  getSessionToken,
} from "../../services/apiClient";
import { parseDownloadFilename } from "./s6Logic";

export const cartographyBase = "/api/v1/harness-cartography";

export type CartographyArtifactKind =
  | "control_unit_sheet"
  | "street_section"
  | "streetscape_elevation"
  | "structure_diagram";

export type CartographyArtifactFormat = "svg" | "png" | "dxf";

export type StreetRoadClass = "arterial" | "collector" | "branch" | "pedestrian_alley";

export type StreetZoneKind =
  | "frontage"
  | "sidewalk"
  | "amenity_tree"
  | "cycle_track"
  | "green_buffer"
  | "motor_lane"
  | "bus_lane"
  | "median"
  | "parking_bay";

export type ElevationSide = "north" | "south" | "east" | "west" | "left" | "right";

export type StructureDiagramKind =
  | "spatial_structure"
  | "view_corridor_skyline"
  | "slow_mobility_loop"
  | "renewal_action_map";

export class CartographyApiError extends Error {
  status: number;
  code: string | null;

  constructor(message: string, status: number, code: string | null = null) {
    super(message);
    this.name = "CartographyApiError";
    this.status = status;
    this.code = code;
  }
}

// ---------------------------------------------------------------------------
// 1. Parcel-Level Statutory Control Unit Sheet
// ---------------------------------------------------------------------------
export interface ControlUnitIndicator {
  key: string;
  label: string;
  value: unknown;
  display: string;
  source: string;
  verified: boolean;
}

export interface ControlUnitSheetRequest {
  project_id: string;
  parcel_ref?: string;
  parcel_geometry?: Record<string, unknown>;
  abutting_roads?: unknown;
  conditions?: Record<string, unknown>;
  unit_code?: string;
  parcel_name?: string;
  land_use_code?: string;
  land_use_name?: string;
  scale_denominator?: number;
  origin?: "human" | "ai";
  persist?: boolean;
}

export interface ControlUnitSheetResponse {
  sheet_id: string;
  artifact_id: string;
  artifact_kind: "control_unit_sheet";
  status: string;
  reason_code: string;
  parcel_ref: string;
  unit_code?: string | null;
  parcel_name?: string | null;
  analysis_crs: string;
  scale_denominator: number;
  metrics: {
    site_area_m2?: number | null;
    setback_envelope_area_m2?: number | null;
    no_access_segment_count?: number;
  };
  mandatory_indicators: ControlUnitIndicator[];
  guidance_indicators: ControlUnitIndicator[];
  locked_conditions_meta?: {
    locked_active?: boolean;
    locked_revision?: number | null;
    clamped_fields?: string[];
    locked_fields?: string[];
    locked_condition_enforced?: boolean;
  };
  warnings: string[];
  persisted: boolean;
  figure?: Record<string, unknown> | null;
  available_formats: string[];
  download_urls: Record<string, string>;
  disclaimer: string;
}

// ---------------------------------------------------------------------------
// 2. Parametric Street Cross-Section (U-Section)
// ---------------------------------------------------------------------------
export interface StreetZoneInput {
  kind: string;
  width_m: number;
  label?: string;
  outside_redline?: boolean;
}

export interface UndergroundPipeInput {
  kind: string;
  depth_m: number;
  offset_m: number;
  diameter_m?: number;
}

export interface StreetSectionRequest {
  project_id: string;
  street_name: string;
  road_class: StreetRoadClass;
  redline_width_m: number;
  zones: StreetZoneInput[];
  left_setback_m?: number;
  right_setback_m?: number;
  left_building_h_m?: number | null;
  right_building_h_m?: number | null;
  is_commercial_frontage?: boolean;
  underground_pipes?: UndergroundPipeInput[];
  origin?: "human" | "ai";
  persist?: boolean;
}

export interface StreetSectionResponse {
  design_id: string;
  artifact_id: string;
  artifact_kind: "street_section";
  street_name: string;
  road_class: string;
  status: string;
  reason_code: string;
  redline_width_m: number;
  redline_zone_sum_m: number;
  width_delta_m: number;
  width_conserved: boolean;
  total_corridor_width_m: number;
  d_to_h_ratio: number | null;
  enclosure_label: string;
  cjj37_compliant: boolean;
  warnings: Array<string | Record<string, unknown>>;
  warning_codes?: string[];
  persisted: boolean;
  figure?: Record<string, unknown> | null;
  available_formats: string[];
  download_urls: Record<string, string>;
  disclaimer: string;
}

// ---------------------------------------------------------------------------
// 3. Continuous Streetscape Elevation & Skyline
// ---------------------------------------------------------------------------
export interface StreetscapeElevationRequest {
  project_id: string;
  street_name: string;
  road_ref?: string;
  road_geometry?: Record<string, unknown>;
  buildings?: unknown;
  side?: ElevationSide;
  corridor_depth_m?: number;
  locked_max_height_m?: number | null;
  origin?: "human" | "ai";
  persist?: boolean;
}

export interface StreetscapeElevationResponse {
  design_id: string;
  artifact_id: string;
  artifact_kind: "streetscape_elevation";
  street_name: string;
  side: string;
  status: string;
  reason_code: string;
  corridor_length_m: number | null;
  locked_max_height_m: number | null;
  projected_building_count: number;
  max_facade_height_m: number | null;
  mean_facade_height_m: number | null;
  street_wall_continuity_ratio: number | null;
  height_limit_breach_ids: string[];
  warnings: Array<string | Record<string, unknown>>;
  persisted: boolean;
  figure?: Record<string, unknown> | null;
  available_formats: string[];
  download_urls: Record<string, string>;
  disclaimer: string;
}

// ---------------------------------------------------------------------------
// 4. Zero-Drift Vector Spatial Structure Diagram
// ---------------------------------------------------------------------------
export interface StructureDiagramRequest {
  project_id: string;
  diagram_kind: StructureDiagramKind;
  title: string;
  spec: Record<string, unknown>;
  basemap?: Record<string, unknown>;
  strict_refs?: boolean;
  scale_denominator?: number;
  origin?: "human" | "ai";
  persist?: boolean;
}

export interface ZeroDriftVerification {
  raw_coords_rejected: boolean;
  all_elements_grounded: boolean;
  max_anchor_drift_m: number | null;
  resolved_ref_count: number;
  unresolved_ref_count: number;
}

export interface StructureDiagramResponse {
  layout_id: string;
  artifact_id: string;
  artifact_kind: "structure_diagram";
  diagram_kind: string;
  title: string;
  status: string;
  reason_code: string;
  analysis_crs?: string | null;
  scale_denominator?: number | null;
  scale_label?: string | null;
  zero_drift_verification?: ZeroDriftVerification;
  unresolved_refs: string[];
  missing_inputs: string[];
  persisted: boolean;
  figure?: Record<string, unknown> | null;
  available_formats: string[];
  download_urls: Record<string, string>;
  disclaimer: string;
}

// ---------------------------------------------------------------------------
// 5 & 6. Artifacts Archive & Binary Download
// ---------------------------------------------------------------------------
export interface CartographyArtifactItem {
  artifact_id: string;
  artifact_kind: CartographyArtifactKind;
  title: string;
  subtitle?: string;
  status: string;
  reason_code: string;
  created_at: string;
  available_formats: string[];
  download_urls: Record<string, string>;
  metrics?: Record<string, unknown>;
}

export interface CartographyArtifactsCounts {
  control_unit_sheet: number;
  street_section: number;
  streetscape_elevation: number;
  structure_diagram: number;
}

export interface CartographyArtifactsListResponse {
  project_id: string;
  total_count: number;
  counts: CartographyArtifactsCounts;
  items: CartographyArtifactItem[];
  disclaimer: string;
}

export interface CartographyArtifactDownloadResult {
  blob: Blob;
  filename: string;
  gb45438Standard: string | null;
}

// ---------------------------------------------------------------------------
// Authenticated Fetch Helpers (preserving structured HTTP 400 error codes)
// ---------------------------------------------------------------------------
function buildCartographyHeaders(isJson: boolean): HeadersInit {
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

async function parseCartographyError(res: Response): Promise<CartographyApiError> {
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
  if (!code && message.includes("RAW_COORDINATES_FORBIDDEN")) {
    code = "RAW_COORDINATES_FORBIDDEN";
  }
  return new CartographyApiError(message, res.status, code);
}

async function cartographyGet<T>(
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
    headers: buildCartographyHeaders(false),
    signal,
  });
  if (!res.ok) throw await parseCartographyError(res);
  return (await res.json()) as T;
}

async function cartographyPost<T>(
  path: string,
  body: unknown,
  signal?: AbortSignal,
): Promise<T> {
  await ensureRuntimeInitialized();
  const res = await fetch(buildApiUrl(path), {
    method: "POST",
    headers: buildCartographyHeaders(true),
    body: JSON.stringify(body ?? {}),
    signal,
  });
  if (!res.ok) throw await parseCartographyError(res);
  return (await res.json()) as T;
}

// ---------------------------------------------------------------------------
// Public API Client Functions
// ---------------------------------------------------------------------------
export function compileControlUnitSheet(
  payload: ControlUnitSheetRequest,
  signal?: AbortSignal,
): Promise<ControlUnitSheetResponse> {
  return cartographyPost<ControlUnitSheetResponse>(
    `${cartographyBase}/control-unit-sheet`,
    payload,
    signal,
  );
}

export function compileStreetSection(
  payload: StreetSectionRequest,
  signal?: AbortSignal,
): Promise<StreetSectionResponse> {
  return cartographyPost<StreetSectionResponse>(
    `${cartographyBase}/street-section`,
    payload,
    signal,
  );
}

export function compileStreetscapeElevation(
  payload: StreetscapeElevationRequest,
  signal?: AbortSignal,
): Promise<StreetscapeElevationResponse> {
  return cartographyPost<StreetscapeElevationResponse>(
    `${cartographyBase}/streetscape-elevation`,
    payload,
    signal,
  );
}

export function compileStructureDiagram(
  payload: StructureDiagramRequest,
  signal?: AbortSignal,
): Promise<StructureDiagramResponse> {
  return cartographyPost<StructureDiagramResponse>(
    `${cartographyBase}/structure-diagram`,
    payload,
    signal,
  );
}

export function listCartographyArtifacts(
  projectId: string,
  limit = 30,
  signal?: AbortSignal,
): Promise<CartographyArtifactsListResponse> {
  return cartographyGet<CartographyArtifactsListResponse>(
    `${cartographyBase}/artifacts`,
    { project_id: projectId, limit },
    signal,
  );
}

export async function downloadCartographyArtifact(
  projectId: string,
  artifactId: string,
  fmt: CartographyArtifactFormat,
  signal?: AbortSignal,
): Promise<CartographyArtifactDownloadResult> {
  await ensureRuntimeInitialized();
  const usp = new URLSearchParams({
    project_id: projectId,
    fmt,
  });
  const url = `${buildApiUrl(`${cartographyBase}/artifacts/${encodeURIComponent(artifactId)}/download`)}?${usp.toString()}`;
  const res = await fetch(url, {
    method: "GET",
    headers: buildCartographyHeaders(false),
    signal,
  });
  if (!res.ok) throw await parseCartographyError(res);
  const fallback = `${artifactId}.${fmt}`;
  const filename = parseDownloadFilename(res.headers.get("Content-Disposition"), fallback);
  const gb45438Standard = res.headers.get("X-UD-GB45438-Standard") || null;
  return {
    blob: await res.blob(),
    filename,
    gb45438Standard,
  };
}
