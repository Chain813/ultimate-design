import {
  apiGet,
  apiPost,
  buildApiUrl,
  ensureRuntimeInitialized,
  getSessionToken,
} from "../../services/apiClient";
import type { GeoJsonFeatureCollection } from "../../types/api";
import { parseDownloadFilename } from "./s6Logic";

export const s6Base = "/api/v1/harness-s6";

export interface Stage11DiffRow {
  plot_id: string;
  name: string;
  ledger_current: {
    renewal_mode: string;
    phase: string;
    start_year: number | null;
    duration_years: number | null;
    investment_wan: number | null;
    funding_source: string;
    macro_role: string;
  };
  harness_suggestion: {
    source_ref: string;
    source_skill: string;
    origin: string;
    renewal_mode: string;
    phase: string;
    macro_role: string;
  } | null;
  has_suggestion: boolean;
  has_diff: boolean;
  default_keep_manual: boolean;
  stage11_jump_url: string;
}

export interface Stage11DiffResponse {
  status: string;
  project_id: string;
  target_plot_id: string | number | null;
  revision: string;
  editable: boolean;
  rows: Stage11DiffRow[];
  suggested_count: number;
  stage11_url: string;
  notice: string;
}

export interface CameraParams {
  center: [number, number];
  zoom: number;
  pitch: number;
  bearing: number;
  fov: number;
  width: number;
  height: number;
}

export interface CameraCompareResponse {
  aligned: boolean;
  mode: "overlay_slider" | "side_by_side_forced";
  mismatched_fields: string[];
  white_model_pinned: boolean;
  warning: string | null;
}

export interface NarrativeV5Response {
  status: string;
  verifier: string;
  rendered_text: string;
  rendered_body: string;
  effective_template: string;
  filled_values: Record<string, string>;
  audit: {
    raw_numbers_blocked: boolean;
    blocked_raw_numbers: string[];
    unknown_placeholders_blocked: string[];
    fallback_applied: boolean;
    contradiction_count: number;
    post_filter_hallucination_rate: number;
  };
  gb45438: {
    standard: string;
    ai_generated: boolean;
    explicit_label: string;
    content_sha256: string;
  };
}

export interface VectorExportReceipt {
  status: string;
  format: string;
  filename: string;
  target_crs: string;
  feature_count: number;
  bytes: number;
  roundtrip: {
    passed: boolean;
    driver: string;
    expected_count: number;
    actual_count: number;
    actual_crs: string;
  };
  gb45438: { standard: string; ai_generated: boolean; explicit_label: string };
  license_notice: string;
}

export interface VectorDownloadResult {
  blob: Blob;
  filename: string;
  targetCrs: string;
  roundtripPassed: boolean;
  gb45438: string;
  bytes: number;
  receipt?: VectorExportReceipt;
}

/** Trigger a real browser download for a Blob and clean up the object URL safely. */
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

export function fetchStage11Diff(projectId: string, signal?: AbortSignal): Promise<Stage11DiffResponse> {
  return apiGet<Stage11DiffResponse>(`${s6Base}/stage11/diff`, { project_id: projectId }, { signal });
}

export function commitStage11Sync(
  body: {
    project_id: string;
    revision: string;
    target_plot_id: string | number | null;
    accepted_edits: Array<Record<string, unknown>>;
    human_reviewed: boolean;
    preserve_unselected_manual: boolean;
    confirm_write_stage11: boolean;
  },
  signal?: AbortSignal,
): Promise<{ status: string; updated_plot_ids: string[]; new_revision: string; stage11_jump_url: string; notice: string }> {
  return apiPost(`${s6Base}/stage11/commit`, body, { signal });
}

async function fetchBinaryPost(
  path: string,
  body: unknown,
  fallbackFilename: string,
  signal?: AbortSignal,
): Promise<{ blob: Blob; filename: string; gb45438: string; headers: Headers }> {
  await ensureRuntimeInitialized();
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = getSessionToken();
  if (token) headers["X-UD-Token"] = token;
  const resp = await fetch(buildApiUrl(path), {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok) throw new Error(`导出失败 (${resp.status})`);
  const filename = parseDownloadFilename(resp.headers.get("Content-Disposition"), fallbackFilename);
  return {
    blob: await resp.blob(),
    filename,
    gb45438: resp.headers.get("X-UD-GB45438-Standard") || "GB 45438-2025",
    headers: resp.headers,
  };
}

export function exportThematicBoard(
  body: {
    project_id: string;
    title: string;
    panels: Array<{ title: string; features: GeoJsonFeatureCollection }>;
    format: "png" | "svg" | "pdf";
    width_px?: number;
    height_px?: number;
    dpi?: number;
    origin?: "human" | "ai" | "ai_edited";
  },
  signal?: AbortSignal,
) {
  return fetchBinaryPost(`${s6Base}/cartography/export`, body, `thematic-board.${body.format}`, signal);
}

export function checkCameraParity(
  white_camera: CameraParams,
  render_camera: CameraParams,
  projectId: string,
  signal?: AbortSignal,
): Promise<CameraCompareResponse> {
  return apiPost<CameraCompareResponse>(
    `${s6Base}/camera-compare`,
    {
      project_id: projectId,
      white_camera,
      render_camera,
    },
    { signal },
  );
}

export function verifyNarrativeV5(
  body: {
    project_id: string;
    title: string;
    template_text: string;
    metric_receipt: Record<string, number | null>;
    units?: Record<string, string>;
    origin?: "human" | "ai" | "ai_edited";
    use_deepseek_draft?: boolean;
    allow_remote_summary?: boolean;
    public_data_confirmed?: boolean;
  },
  signal?: AbortSignal,
): Promise<NarrativeV5Response> {
  return apiPost<NarrativeV5Response>(`${s6Base}/narrative/verify`, body, { signal });
}

export function exportNarrativeDocx(
  body: {
    project_id: string;
    title: string;
    template_text: string;
    metric_receipt: Record<string, number | null>;
    units?: Record<string, string>;
    origin?: "human" | "ai" | "ai_edited";
  },
  signal?: AbortSignal,
) {
  return fetchBinaryPost(`${s6Base}/narrative/verify`, { ...body, export_docx: true }, "harness-report-draft.docx", signal);
}

/** Real binary CGCS2000 vector export (omits return_receipt_only so the server streams the actual file). */
export async function exportVectorFile(
  body: {
    project_id: string;
    features: GeoJsonFeatureCollection;
    format: "gpkg" | "geojson" | "shp" | "dxf";
    crs_mode: "cgcs2000_3deg" | "cgcs2000_6deg" | "cgcs2000_geo";
    origin?: "human" | "ai" | "ai_edited";
  },
  signal?: AbortSignal,
): Promise<VectorDownloadResult> {
  const fallbackName =
    body.format === "shp"
      ? "harness_proposal.shp.zip"
      : body.format === "dxf"
      ? "harness_proposal_dxf.zip"
      : `harness_proposal.${body.format}`;
  const res = await fetchBinaryPost(`${s6Base}/vector/export`, body, fallbackName, signal);
  const headerCrs = res.headers.get("X-UD-Target-CRS") || "";
  const headerPassed = res.headers.get("X-UD-Roundtrip-Passed");
  return {
    blob: res.blob,
    filename: res.filename,
    targetCrs: headerCrs || body.crs_mode,
    roundtripPassed: headerPassed ? headerPassed.toLowerCase() === "true" : true,
    gb45438: res.gb45438,
    bytes: res.blob.size,
  };
}

/** Optional receipt-only verification (return_receipt_only: true) without downloading the file. */
export function checkVectorExportReceipt(
  body: {
    project_id: string;
    features: GeoJsonFeatureCollection;
    format: "gpkg" | "geojson" | "shp" | "dxf";
    crs_mode: "cgcs2000_3deg" | "cgcs2000_6deg" | "cgcs2000_geo";
    origin?: "human" | "ai" | "ai_edited";
  },
  signal?: AbortSignal,
): Promise<VectorExportReceipt> {
  return apiPost<VectorExportReceipt>(`${s6Base}/vector/export`, { ...body, return_receipt_only: true }, { signal });
}
