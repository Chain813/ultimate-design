export interface FigureRecord {
  figure_id: string;
  project_id: string;
  seq_no: number;
  source_tool: string;
  category: "spatial" | "chart" | "modeling" | "canvas_snapshot" | string;
  title: string;
  subtitle: string;
  receipt_id?: string | null;
  width_px: number;
  height_px: number;
  png_bytes: number;
  svg_bytes: number;
  has_svg: boolean;
  crs?: string | null;
  metrics: Record<string, unknown>;
  created_at: string;
  png_url: string;
  svg_url?: string | null;
}

export function toggleFigureSelection(selected: readonly string[], figureId: string): string[] {
  if (!figureId) return [...selected];
  if (selected.includes(figureId)) {
    return selected.filter((id) => id !== figureId);
  }
  return [...selected, figureId];
}

export function selectAllFigures(items: readonly FigureRecord[]): string[] {
  return items.map((item) => item.figure_id);
}

export function areAllFiguresSelected(
  items: readonly FigureRecord[],
  selected: readonly string[],
): boolean {
  if (items.length === 0) return false;
  const set = new Set(selected);
  return items.every((item) => set.has(item.figure_id));
}

export function pruneSelectionToExisting(
  items: readonly FigureRecord[],
  selected: readonly string[],
): string[] {
  const valid = new Set(items.map((item) => item.figure_id));
  return selected.filter((id) => valid.has(id));
}

export function canExportSelectedFigures(params: {
  selectedIds: readonly string[];
  targetDir: string;
  includePng: boolean;
  includeSvg: boolean;
  busy?: boolean;
}): boolean {
  if (params.busy) return false;
  if (params.selectedIds.length === 0) return false;
  if (!params.targetDir || !params.targetDir.trim()) return false;
  return Boolean(params.includePng || params.includeSvg);
}

export function figureCategoryLabel(category: string | null | undefined): string {
  switch (String(category || "").toLowerCase()) {
    case "spatial":
      return "空间专题图";
    case "chart":
      return "定量图表";
    case "modeling":
      return "三维与 CAD";
    case "canvas_snapshot":
      return "三维画布快照";
    default:
      return "过程图件";
  }
}

export function formatFigureMetricsPreview(metrics: Record<string, unknown> | null | undefined): string {
  if (!metrics || typeof metrics !== "object") return "";
  const parts: string[] = [];
  for (const [key, value] of Object.entries(metrics)) {
    if (key === "status") continue;
    if (parts.length >= 3) break;
    if (value === null || value === undefined) {
      parts.push(`${key}: 数据不足`);
    } else if (typeof value === "number" && Number.isFinite(value)) {
      const formatted = Math.abs(value) >= 1000 ? value.toFixed(1) : Number.isInteger(value) ? String(value) : value.toFixed(2);
      parts.push(`${key}: ${formatted}`);
    } else if (typeof value === "string" && value.trim()) {
      parts.push(`${key}: ${value.trim().slice(0, 18)}`);
    }
  }
  return parts.join(" · ");
}

export function figureFolderStorageKey(projectId: string): string {
  return `ud_figure_export_dir_v1:${String(projectId || "default").trim()}`;
}

export function formatBytesCompact(bytes: number | null | undefined): string {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n <= 0) return "0 KB";
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(2)} MB`;
  return `${Math.max(1, Math.round(n / 1024))} KB`;
}
