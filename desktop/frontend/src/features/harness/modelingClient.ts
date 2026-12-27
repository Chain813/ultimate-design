import {
  apiGet,
  apiPost,
  buildApiUrl,
  ensureRuntimeInitialized,
  getSessionToken,
} from "../../services/apiClient";
import type { GeoJsonFeatureCollection } from "../../types/api";
import { parseDownloadFilename } from "./s6Logic";

export const modelingBase = "/api/v1/harness-modeling";

export type ModelingStatus = "ok" | "blocked" | "insufficient_data";
export type StandardSolarDay =
  | "dahan"
  | "dongzhi"
  | "winter_solstice_north"
  | "winter_solstice_south"
  | "equinox";
export type CadExportMode = "both" | "2d" | "3d";
export type DccTarget = "sketchup" | "blender" | "autocad";
export type RoofType = "flat" | "gable" | "hip" | "terrace";

export interface SceneIrMetrics {
  building_count?: number | null;
  existing_building_count?: number | null;
  proposed_building_count?: number | null;
  parcel_count?: number | null;
  road_count?: number | null;
  green_water_count?: number | null;
  site_area_m2?: number | null;
  total_gfa_m2?: number | null;
  footprint_area_m2?: number | null;
  far?: number | null;
  bcr_pct?: number | null;
  max_height_m?: number | null;
  [key: string]: unknown;
}

export interface SceneIrBuilding {
  building_id: string;
  stable_uid?: string;
  name?: string;
  role?: "existing" | "proposed" | string;
  parcel_id?: string | null;
  podium_floors?: number | null;
  podium_height_m?: number | null;
  tower_floors?: number | null;
  tower_height_m?: number | null;
  tower_footprint_ratio?: number | null;
  stepback_m?: number | null;
  floor_height_m?: number | null;
  roof_type?: RoofType | string | null;
  material_id?: string | null;
  height_m?: number | null;
  gfa_m2?: number | null;
  [key: string]: unknown;
}

export interface SceneIrDocument {
  cityjson_version?: string;
  scene_id?: string;
  project_id?: string;
  variant?: string;
  scene_revision?: number;
  crs_epsg?: number | string | null;
  local_origin_m?: number[] | null;
  buildings?: SceneIrBuilding[];
  parcels?: Array<Record<string, unknown>>;
  roads?: Array<Record<string, unknown>>;
  green_water?: Array<Record<string, unknown>>;
  cameras?: Array<Record<string, unknown>>;
  metrics?: SceneIrMetrics;
  [key: string]: unknown;
}

export interface SceneIrResponse {
  status: ModelingStatus | string;
  reason_code?: string;
  scene_id: string;
  project_id: string;
  variant?: string;
  title?: string;
  scene_revision: number;
  crs_epsg?: number | string | null;
  local_origin_m?: number[] | null;
  metrics?: SceneIrMetrics;
  scene_ir?: SceneIrDocument;
  overlay_geojson?: GeoJsonFeatureCollection | null;
  receipt_id?: string | null;
  applied_ops?: Array<Record<string, unknown>>;
}

export interface SceneIrListItem {
  scene_id: string;
  title?: string;
  variant?: string;
  scene_revision?: number;
  crs_epsg?: number | string | null;
  metrics?: SceneIrMetrics;
  created_at?: string;
  updated_at?: string;
}

export interface SceneIrListResponse {
  project_id: string;
  items: SceneIrListItem[];
}

export interface SemanticEditOperation {
  op:
    | "set_building_floors"
    | "set_podium_tower"
    | "set_roof_type"
    | "set_material"
    | "set_parcel_setback"
    | "add_camera"
    | "remove_proposed_building";
  target_id?: string;
  building_id?: string;
  parcel_id?: string;
  params?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface Raytrace3dResponse {
  status: ModelingStatus | string;
  reason_code?: string;
  scene_id: string;
  standard_day: StandardSolarDay | string;
  site_latitude_deg?: number | null;
  sunlight_3d?: {
    status?: ModelingStatus | string;
    min_sunshine_hours?: number | null;
    avg_sunshine_hours?: number | null;
    passed_count?: number | null;
    blocked_count?: number | null;
    sample_count?: number | null;
    buildings?: Array<Record<string, unknown>>;
    [key: string]: unknown;
  } | null;
  svf_3d?: {
    status?: ModelingStatus | string;
    mean_svf?: number | null;
    min_svf?: number | null;
    max_svf?: number | null;
    sample_count?: number | null;
    [key: string]: unknown;
  } | null;
  view_corridor_3d?: {
    status?: ModelingStatus | string;
    occluded?: boolean | null;
    occluder_ids?: string[];
    max_intrusion_m?: number | null;
    checked_rays?: number | null;
    [key: string]: unknown;
  } | null;
  overlay_geojson?: GeoJsonFeatureCollection | null;
  receipt_id?: string | null;
}

export interface CadImportAuditResponse {
  status: ModelingStatus | string;
  reason_code?: string;
  filename: string;
  insunits?: number | string | null;
  unit_warning?: string | null;
  layers?: Array<Record<string, unknown> | string>;
  entity_counts?: Record<string, number>;
  closure_audit?: {
    closed_count?: number | null;
    open_count?: number | null;
    sliver_count?: number | null;
    self_intersection_count?: number | null;
    [key: string]: unknown;
  } | null;
  total_parcel_area_m2?: number | null;
  issues?: Array<Record<string, unknown> | string>;
  guidance?: string | null;
  preview_geojson?: GeoJsonFeatureCollection | null;
  receipt_id?: string | null;
}

export interface BridgeEntryStatus {
  target?: DccTarget | string;
  connected?: boolean;
  status?: "live" | "offline" | "error" | string;
  host?: string;
  port?: number;
  version?: string | null;
  message?: string | null;
  reason_code?: string | null;
  headless_blender?: {
    installed?: boolean;
    path?: string | null;
    version?: string | null;
    [key: string]: unknown;
  } | null;
  [key: string]: unknown;
}

export interface DccBridgesStatusResponse {
  status: string;
  project_id: string;
  host: string;
  bridges: {
    sketchup?: BridgeEntryStatus;
    blender?: BridgeEntryStatus;
    autocad?: BridgeEntryStatus;
    [key: string]: BridgeEntryStatus | undefined;
  };
}

export interface DccBridgeSyncResponse {
  status: ModelingStatus | string;
  reason_code?: string;
  target: DccTarget | string;
  mode?: string;
  connected?: boolean;
  scene_id?: string | null;
  bridge_response?: Record<string, unknown> | null;
  receipt_id?: string | null;
}

export interface DccViewportCaptureResponse {
  status: ModelingStatus | string;
  reason_code?: string;
  target: DccTarget | string;
  mode?: string;
  scene_id?: string | null;
  image_path?: string | null;
  artifact_path?: string | null;
  vision_image_path?: string | null;
  vision_data_url?: string | null;
  width?: number | null;
  height?: number | null;
  bytes?: number | null;
  receipt_id?: string | null;
}

export interface BinaryDownloadResult {
  blob: Blob;
  filename: string;
  sizeBytes: number;
  gb45438: string;
  targetCrs: string;
  sceneId: string;
  exportFormat: string;
  roundtripPassed: boolean;
}

/** Extract safe download filename from Content-Disposition header (reusing s6Logic parser). */
export function extractDownloadFilename(
  disposition: string | null | undefined,
  fallback: string,
): string {
  return parseDownloadFilename(disposition, fallback);
}

/** Trigger a real browser blob download and clean up the object URL safely. */
export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
}

async function fetchBinaryDownload(
  method: "GET" | "POST",
  path: string,
  fallbackFilename: string,
  body?: unknown,
  signal?: AbortSignal,
): Promise<BinaryDownloadResult> {
  await ensureRuntimeInitialized();
  const headers: Record<string, string> = {};
  if (method === "POST") {
    headers["Content-Type"] = "application/json";
  }
  const token = getSessionToken();
  if (token) {
    headers["X-UD-Token"] = token;
    headers["Authorization"] = `Bearer ${token}`;
  }
  const resp = await fetch(buildApiUrl(path), {
    method,
    headers,
    body: method === "POST" ? JSON.stringify(body ?? {}) : undefined,
    signal,
  });
  if (!resp.ok) {
    let detail = `导出失败 (${resp.status})`;
    try {
      const errJson = (await resp.json()) as { detail?: unknown; message?: unknown };
      const msg = errJson?.detail ?? errJson?.message;
      if (typeof msg === "string" && msg.trim()) {
        detail = msg.trim();
      }
    } catch {
      // Keep status fallback message
    }
    throw new Error(detail);
  }
  const filename = extractDownloadFilename(resp.headers.get("Content-Disposition"), fallbackFilename);
  const blob = await resp.blob();
  const roundtripHeader = resp.headers.get("X-UD-Roundtrip-Passed");
  return {
    blob,
    filename,
    sizeBytes: blob.size,
    gb45438: resp.headers.get("X-UD-GB45438-Standard") || "GB 45438-2025",
    targetCrs: resp.headers.get("X-UD-Target-CRS") || "",
    sceneId: resp.headers.get("X-UD-Scene-Id") || "",
    exportFormat: resp.headers.get("X-UD-Export-Format") || "",
    roundtripPassed: roundtripHeader == null ? true : roundtripHeader.toLowerCase() === "true",
  };
}

export function buildSceneIr(
  body: {
    project_id: string;
    variant?: "A" | "B";
    title?: string;
    include_existing_buildings?: boolean;
    massing_study_id?: string | null;
    crs_mode?: "cgcs2000_3deg" | "cgcs2000_6deg";
    persist?: boolean;
  },
  signal?: AbortSignal,
): Promise<SceneIrResponse> {
  return apiPost<SceneIrResponse>(`${modelingBase}/scene-ir/build`, body, { signal });
}

export function listSceneIrs(
  projectId: string,
  limit = 20,
  signal?: AbortSignal,
): Promise<SceneIrListResponse> {
  return apiGet<SceneIrListResponse>(
    `${modelingBase}/scene-ir/list`,
    { project_id: projectId, limit },
    { signal },
  );
}

export function getSceneIr(
  sceneId: string,
  projectId: string,
  signal?: AbortSignal,
): Promise<SceneIrResponse> {
  return apiGet<SceneIrResponse>(
    `${modelingBase}/scene-ir/${encodeURIComponent(sceneId)}`,
    { project_id: projectId },
    { signal },
  );
}

export function editSceneIr(
  sceneId: string,
  body: {
    project_id: string;
    operations: SemanticEditOperation[];
    persist?: boolean;
  },
  signal?: AbortSignal,
): Promise<SceneIrResponse> {
  return apiPost<SceneIrResponse>(
    `${modelingBase}/scene-ir/${encodeURIComponent(sceneId)}/edit`,
    body,
    { signal },
  );
}

export function raytraceScene3d(
  sceneId: string,
  body: {
    project_id: string;
    standard_day?: StandardSolarDay;
    step_minutes?: number;
    svf_grid_step_m?: number;
    view_corridor?: Record<string, unknown> | null;
  },
  signal?: AbortSignal,
): Promise<Raytrace3dResponse> {
  return apiPost<Raytrace3dResponse>(
    `${modelingBase}/scene-ir/${encodeURIComponent(sceneId)}/raytrace-3d`,
    body,
    { signal },
  );
}

export function importAuditCadDxf(
  body: {
    project_id: string;
    filename?: string;
    dxf_text?: string | null;
    dxf_base64?: string | null;
    source_crs?: string | null;
    target_crs?: string | null;
  },
  signal?: AbortSignal,
): Promise<CadImportAuditResponse> {
  return apiPost<CadImportAuditResponse>(`${modelingBase}/cad/import-audit`, body, { signal });
}

export function exportCadDxfBundle(
  body: {
    project_id: string;
    scene_id?: string | null;
    mode?: CadExportMode;
    include_titleblock?: boolean;
    include_hatch?: boolean;
    include_dims?: boolean;
    return_receipt_only?: boolean;
  },
  signal?: AbortSignal,
): Promise<BinaryDownloadResult> {
  const fallback = `ud_cad_${body.scene_id || body.project_id}.zip`;
  return fetchBinaryDownload("POST", `${modelingBase}/cad/export`, fallback, body, signal);
}

export function exportSketchupBundle(
  body: {
    project_id: string;
    scene_id?: string | null;
    standard_day?: StandardSolarDay;
    return_receipt_only?: boolean;
  },
  signal?: AbortSignal,
): Promise<BinaryDownloadResult> {
  const fallback = `ud_sketchup_${body.scene_id || body.project_id}.zip`;
  return fetchBinaryDownload("POST", `${modelingBase}/sketchup/export`, fallback, body, signal);
}

export function downloadSketchupPluginRbz(
  projectId: string,
  signal?: AbortSignal,
): Promise<BinaryDownloadResult> {
  const path = `${modelingBase}/sketchup/plugin-rbz?project_id=${encodeURIComponent(projectId)}`;
  return fetchBinaryDownload("GET", path, "ud_sketchup_bridge.rbz", undefined, signal);
}

export function exportBlenderBundle(
  body: {
    project_id: string;
    scene_id?: string | null;
    standard_day?: StandardSolarDay;
    run_headless_render?: boolean;
    return_receipt_only?: boolean;
  },
  signal?: AbortSignal,
): Promise<BinaryDownloadResult> {
  const fallback = `ud_blender_${body.scene_id || body.project_id}.zip`;
  return fetchBinaryDownload("POST", `${modelingBase}/blender/export`, fallback, body, signal);
}

export function downloadBlenderAddon(
  projectId: string,
  signal?: AbortSignal,
): Promise<BinaryDownloadResult> {
  const path = `${modelingBase}/blender/addon?project_id=${encodeURIComponent(projectId)}`;
  return fetchBinaryDownload("GET", path, "ud_blender_bridge.py", undefined, signal);
}

export function getDccBridgesStatus(
  projectId: string,
  host = "127.0.0.1",
  signal?: AbortSignal,
): Promise<DccBridgesStatusResponse> {
  return apiGet<DccBridgesStatusResponse>(
    `${modelingBase}/bridges/status`,
    { project_id: projectId, host },
    { signal },
  );
}

export function syncLiveDccBridge(
  target: DccTarget,
  body: {
    project_id: string;
    scene_id?: string | null;
    host?: string;
    port?: number | null;
    bridge_token?: string | null;
    standard_day?: StandardSolarDay;
    camera_preset?: string;
  },
  signal?: AbortSignal,
): Promise<DccBridgeSyncResponse> {
  return apiPost<DccBridgeSyncResponse>(
    `${modelingBase}/bridges/${encodeURIComponent(target)}/sync`,
    body,
    { signal },
  );
}

export function captureDccViewport(
  target: DccTarget,
  body: {
    project_id: string;
    scene_id?: string | null;
    host?: string;
    port?: number | null;
    bridge_token?: string | null;
    camera_preset?: string;
    width?: number;
    height?: number;
    fallback_white_model?: boolean;
  },
  signal?: AbortSignal,
): Promise<DccViewportCaptureResponse> {
  return apiPost<DccViewportCaptureResponse>(
    `${modelingBase}/bridges/${encodeURIComponent(target)}/capture`,
    body,
    { signal },
  );
}
