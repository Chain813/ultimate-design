import {
  apiDelete,
  apiGet,
  apiPost,
  buildApiUrl,
  ensureRuntimeInitialized,
  getSessionToken,
  openInExplorer,
  pickLocalDirectory,
} from "../../services/apiClient";
import type { FigureRecord } from "./figureGalleryLogic";

export { openInExplorer, pickLocalDirectory };

export const figuresBase = "/api/v1/harness-figures";

export interface FigureListResponse {
  status: string;
  project_id: string;
  count: number;
  default_export_dir: string;
  items: FigureRecord[];
}

export interface CanvasSnapshotResponse {
  status: string;
  project_id: string;
  figure: FigureRecord;
}

export interface ExportedFigureFile {
  figure_id: string;
  seq_no: number;
  title: string;
  format: "png" | "svg";
  filename: string;
  path: string;
  bytes: number;
}

export interface ExportFolderResponse {
  status: string;
  project_id: string;
  target_dir: string;
  exported_figure_count: number;
  exported_file_count: number;
  skipped_svg_count: number;
  missing_figure_ids: string[];
  files: ExportedFigureFile[];
  manifest_path?: string | null;
}

export async function listFiguresApi(
  projectId: string,
  signal?: AbortSignal,
): Promise<FigureListResponse> {
  return apiGet<FigureListResponse>(
    `${figuresBase}/list`,
    { project_id: projectId },
    { signal },
  );
}

export async function captureCanvasSnapshotApi(payload: {
  project_id: string;
  image_data_url: string;
  title: string;
  subtitle?: string;
  camera?: Record<string, unknown>;
}): Promise<CanvasSnapshotResponse> {
  return apiPost<CanvasSnapshotResponse>(`${figuresBase}/snapshot`, payload);
}

export async function exportFiguresToFolderApi(payload: {
  project_id: string;
  figure_ids: string[];
  target_dir: string;
  formats: Array<"png" | "svg">;
  include_manifest: boolean;
}): Promise<ExportFolderResponse> {
  return apiPost<ExportFolderResponse>(`${figuresBase}/export-folder`, payload);
}

export async function deleteFigureApi(
  projectId: string,
  figureId: string,
): Promise<{ status: string; deleted: boolean }> {
  return apiDelete<{ status: string; deleted: boolean }>(
    `${figuresBase}/${encodeURIComponent(figureId)}?project_id=${encodeURIComponent(projectId)}`,
  );
}

export async function fetchFigureImageBlobUrl(
  imagePath: string,
  signal?: AbortSignal,
): Promise<string> {
  await ensureRuntimeInitialized();
  const token = getSessionToken();
  const headers: Record<string, string> = {};
  if (token) headers["X-UD-Session-Token"] = token;
  const res = await fetch(buildApiUrl(imagePath), { headers, signal });
  if (!res.ok) {
    throw new Error(`图片读取失败 (${res.status})`);
  }
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}
