import {
  apiGet,
  apiPost,
  buildApiUrl,
  ensureRuntimeInitialized,
  getSessionToken,
} from "../../services/apiClient";
import { parseDownloadFilename } from "./s6Logic";
import { triggerBlobDownload } from "./s6Client";

export { triggerBlobDownload };

export const deliveryBase = "/api/v1/harness-delivery";

export type DeliveryReportMode = "deterministic" | "ai_assisted";
export type DeliveryOrigin = "human" | "ai" | "ai_edited";
export type AiVideoResolution = "360p" | "720p" | "1080p" | "4k";
export type StandardSolarDay = "dahan" | "dongzhi";

export interface DossierReadinessMap {
  workspace?: boolean;
  diagnosis_s2?: boolean;
  massing_s4?: boolean;
  statutory_l4?: boolean;
  scene_ir_l5b?: boolean;
  negotiation_s5?: boolean;
  stage11?: boolean;
  [key: string]: boolean | undefined;
}

export interface DossierStatutoryRow {
  category?: string;
  code?: string;
  rule?: string;
  status?: string;
  detail?: string;
  value?: string | number | null;
  [key: string]: unknown;
}

export interface DeliveryDossier {
  project_id: string;
  title?: string;
  author?: string | null;
  institution?: string | null;
  variant?: "A" | "B" | string;
  scene_id?: string | null;
  generated_at?: string;
  completeness_pct?: number | null;
  readiness?: DossierReadinessMap;
  metric_receipt?: Record<string, number | string | null>;
  units?: Record<string, string>;
  statutory_rows?: DossierStatutoryRow[];
  variant_comparison?: Record<string, unknown>;
  phasing_summary?: Record<string, unknown>;
  deliverables_inventory?: Array<Record<string, unknown>>;
  figures?: Record<string, string | null | undefined>;
  [key: string]: unknown;
}

export interface DeliveryDossierResponse {
  status?: string;
  project_id?: string;
  dossier?: DeliveryDossier;
  readiness?: DossierReadinessMap;
  metric_receipt?: Record<string, number | string | null>;
  units?: Record<string, string>;
  completeness_pct?: number | null;
  [key: string]: unknown;
}

export interface DeliveryBundleItem {
  bundle_id: string;
  project_id: string;
  kind: string;
  filename: string;
  title?: string;
  origin?: string;
  status?: string;
  contradiction_count?: number | null;
  byte_size?: number | null;
  content_sha256?: string | null;
  created_at?: string;
  [key: string]: unknown;
}

export interface DeliveryBundlesResponse {
  project_id: string;
  items: DeliveryBundleItem[];
}

export interface DeliveryBinaryResult {
  blob: Blob;
  filename: string;
  sizeBytes: number;
  contentType: string;
  gb45438: string;
  contradictionCount: number | null;
  bundleId: string;
  exportFormat: string;
  fallbackUsed: boolean;
  reasonCode: string;
}

export interface DeckSlideMeta {
  index?: number;
  slide_number?: number;
  layout?: string;
  title?: string;
  subtitle?: string;
  summary?: string;
  [key: string]: unknown;
}

export interface DeckPreviewResponse {
  status?: string;
  project_id?: string;
  slide_count?: number;
  preview_data_url?: string | null;
  preview_png_b64?: string | null;
  slides_meta?: DeckSlideMeta[];
  gb45438?: {
    standard?: string;
    ai_generated?: boolean;
    explicit_label?: string;
  };
  [key: string]: unknown;
}

export interface AiVideoCostEstimateResponse {
  status?: string;
  model?: string;
  resolution?: string;
  duration_sec?: number;
  tokens_per_sec?: number;
  total_tokens?: number;
  usd_per_1m?: number;
  fx_rate?: number;
  estimated_cost_usd?: number | null;
  estimated_cost_cny?: number | null;
  usd_per_sec?: number | null;
  unit_label?: string | null;
  paid_media_required?: boolean;
  receipt_id?: string | null;
  currency?: string;
  note?: string;
  [key: string]: unknown;
}

export interface AiVideoGenerateResponse {
  status: string;
  reason_code?: string;
  message?: string;
  detail?: string;
  bundle_id?: string | null;
  receipt_id?: string | null;
  quote?: AiVideoCostEstimateResponse | null;
  video_path?: string | null;
  filename?: string | null;
  estimated_cost_cny?: number | null;
  actual_cost_cny?: number | null;
  gb45438?: {
    standard?: string;
    ai_generated?: boolean;
    explicit_label?: string;
  };
  [key: string]: unknown;
}

function buildAuthHeaders(isJson: boolean): Record<string, string> {
  const headers: Record<string, string> = {};
  if (isJson) headers["Content-Type"] = "application/json";
  const token = getSessionToken();
  if (token) {
    headers["X-UD-Token"] = token;
    headers["Authorization"] = `Bearer ${token}`;
  }
  return headers;
}

async function readErrorMessage(resp: Response, fallback: string): Promise<string> {
  try {
    const errJson = (await resp.json()) as {
      detail?: unknown;
      message?: unknown;
      reason_code?: unknown;
    };
    const msg = errJson?.detail ?? errJson?.message;
    if (typeof msg === "string" && msg.trim()) {
      return msg.trim();
    }
    if (errJson?.reason_code && typeof errJson.reason_code === "string") {
      return `${fallback}（${errJson.reason_code}）`;
    }
  } catch {
    // Keep status fallback
  }
  return fallback;
}

async function fetchDeliveryBinary(
  path: string,
  body: unknown,
  fallbackFilename: string,
  signal?: AbortSignal,
): Promise<DeliveryBinaryResult> {
  await ensureRuntimeInitialized();
  const resp = await fetch(buildApiUrl(path), {
    method: "POST",
    headers: buildAuthHeaders(true),
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok) {
    throw new Error(await readErrorMessage(resp, `导出失败 (${resp.status})`));
  }
  const filename = parseDownloadFilename(resp.headers.get("Content-Disposition"), fallbackFilename);
  const blob = await resp.blob();
  const rawContradiction = resp.headers.get("X-UD-Contradiction-Count");
  const parsedContradiction =
    rawContradiction !== null && rawContradiction.trim() !== "" && Number.isFinite(Number(rawContradiction))
      ? Number(rawContradiction)
      : null;
  const reasonCode = resp.headers.get("X-UD-Reason-Code") || "";
  const exportFormat = resp.headers.get("X-UD-Export-Format") || "";
  const fallbackHeader = resp.headers.get("X-UD-Fallback-Used") || "";
  const contentType = resp.headers.get("Content-Type") || blob.type || "application/octet-stream";
  return {
    blob,
    filename,
    sizeBytes: blob.size,
    contentType,
    gb45438: resp.headers.get("X-UD-GB45438-Standard") || "GB 45438-2025",
    contradictionCount: parsedContradiction,
    bundleId: resp.headers.get("X-UD-Bundle-Id") || "",
    exportFormat,
    fallbackUsed:
      fallbackHeader.toLowerCase() === "true" ||
      reasonCode === "FFMPEG_NOT_FOUND" ||
      exportFormat.toLowerCase().includes("gif") ||
      contentType.toLowerCase().includes("image/gif") ||
      filename.toLowerCase().endsWith(".gif"),
    reasonCode,
  };
}

export function assembleDeliveryDossierApi(
  body: {
    project_id: string;
    scene_id?: string | null;
    variant?: "A" | "B";
    title?: string | null;
    author?: string | null;
    institution?: string | null;
    generate_figures?: boolean;
  },
  signal?: AbortSignal,
): Promise<DeliveryDossierResponse> {
  return apiPost<DeliveryDossierResponse>(`${deliveryBase}/dossier`, body, { signal });
}

export function listDeliveryBundles(
  projectId: string,
  limit = 30,
  signal?: AbortSignal,
): Promise<DeliveryBundlesResponse> {
  return apiGet<DeliveryBundlesResponse>(
    `${deliveryBase}/bundles`,
    { project_id: projectId, limit },
    { signal },
  );
}

export function exportFullReportDocx(
  body: {
    project_id: string;
    scene_id?: string | null;
    variant?: "A" | "B";
    title?: string | null;
    author?: string | null;
    institution?: string | null;
    mode?: DeliveryReportMode;
    origin?: DeliveryOrigin;
    allow_remote_summary?: boolean;
    public_data_confirmed?: boolean;
  },
  signal?: AbortSignal,
): Promise<DeliveryBinaryResult> {
  return fetchDeliveryBinary(
    `${deliveryBase}/report-docx`,
    body,
    `${body.project_id}_urban_design_report_27s.docx`,
    signal,
  );
}

export function exportPresentationPptx(
  body: {
    project_id: string;
    scene_id?: string | null;
    variant?: "A" | "B";
    title?: string | null;
    author?: string | null;
    institution?: string | null;
    origin?: DeliveryOrigin;
    include_notes?: boolean;
  },
  signal?: AbortSignal,
): Promise<DeliveryBinaryResult> {
  return fetchDeliveryBinary(
    `${deliveryBase}/deck-pptx`,
    body,
    `${body.project_id}_presentation_8slides.pptx`,
    signal,
  );
}

export function fetchDeckPreview(
  body: {
    project_id: string;
    scene_id?: string | null;
    variant?: "A" | "B";
    title?: string | null;
    author?: string | null;
    institution?: string | null;
  },
  signal?: AbortSignal,
): Promise<DeckPreviewResponse> {
  return apiPost<DeckPreviewResponse>(`${deliveryBase}/deck-preview`, body, { signal });
}

export function exportLocalFlythroughMp4(
  body: {
    project_id: string;
    scene_id?: string | null;
    variant?: "A" | "B";
    title?: string | null;
    author?: string | null;
    institution?: string | null;
    duration_sec?: number;
    fps?: number;
    width?: number;
    height?: number;
    standard_day?: StandardSolarDay;
    origin?: DeliveryOrigin;
  },
  signal?: AbortSignal,
): Promise<DeliveryBinaryResult> {
  return fetchDeliveryBinary(
    `${deliveryBase}/video/local-mp4`,
    body,
    `${body.project_id}_flythrough.mp4`,
    signal,
  );
}

export function estimateAiVideoCostApi(
  body: {
    project_id: string;
    resolution?: AiVideoResolution | string;
    duration_sec?: number;
  },
  signal?: AbortSignal,
): Promise<AiVideoCostEstimateResponse> {
  return apiPost<AiVideoCostEstimateResponse>(`${deliveryBase}/video/ai-estimate`, body, { signal });
}

export function generateAiCinematicVideoApi(
  body: {
    project_id: string;
    prompt: string;
    scene_id?: string | null;
    variant?: "A" | "B";
    resolution?: AiVideoResolution | string;
    duration_sec?: number;
    aspect_ratio?: "16:9" | "9:16";
    confirm_paid_media: boolean;
    allow_remote_summary?: boolean;
    public_data_confirmed?: boolean;
  },
  signal?: AbortSignal,
): Promise<AiVideoGenerateResponse> {
  return apiPost<AiVideoGenerateResponse>(`${deliveryBase}/video/ai-generate`, body, { signal });
}
