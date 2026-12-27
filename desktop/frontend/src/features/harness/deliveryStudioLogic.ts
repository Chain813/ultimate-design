import type {
  AiVideoCostEstimateResponse,
  DeckPreviewResponse,
  DeliveryDossier,
  DeliveryDossierResponse,
  DeliveryReportMode,
  DossierReadinessMap,
} from "./deliveryStudioClient.ts";
import { formatCnyCost, formatL4Metric, formatTokenCount } from "./l4Logic.ts";

export type DeliverySubTab = "s6" | "reporting" | "figures" | "cartography";

export const DELIVERY_SUBTABS: Array<[DeliverySubTab, string]> = [
  ["s6", "专题图与矢量"],
  ["reporting", "完整文本 (.docx)"],
  ["figures", "过程图库导出"],
  ["cartography", "控规图则与断面"],
];

export const REPORT_MODE_OPTIONS: Array<{
  id: DeliveryReportMode;
  label: string;
  description: string;
  requiresOutboundConsent: boolean;
}> = [
  {
    id: "deterministic",
    label: "本地确定性汇编 (¥0)",
    description: "基于真实指标回执与占位符模板组装全部 27 节文本，零外部传输、零矛盾。",
    requiresOutboundConsent: false,
  },
  {
    id: "ai_assisted",
    label: "云端辅助润色 + Verifier-5 锁定",
    description: "经授权调用云端模型润色文字表述，全部数字仍经校核器 5 强制回填核验。",
    requiresOutboundConsent: true,
  },
];

export const READINESS_ITEMS: Array<{ key: keyof DossierReadinessMap; label: string }> = [
  { key: "workspace", label: "现状底座" },
  { key: "diagnosis_s2", label: "S2 定量诊断" },
  { key: "massing_s4", label: "S4 体块方案" },
  { key: "statutory_l4", label: "L4 规范校核" },
  { key: "scene_ir_l5b", label: "L5-B 三维场景" },
  { key: "negotiation_s5", label: "S5 多方协商" },
  { key: "stage11", label: "Stage 11 分期" },
];

export function normalizeDeliverySubTab(raw: string | null | undefined): DeliverySubTab | null {
  if (!raw) return null;
  const v = String(raw).trim().toLowerCase();
  if (v === "s6" || v === "vector" || v === "board") return "s6";
  if (v === "reporting" || v === "report" || v === "docx" || v === "pptx" || v === "video" || v === "media") {
    return "reporting";
  }
  if (v === "figures" || v === "gallery" || v === "images" || v === "export-images") {
    return "figures";
  }
  if (
    v === "cartography" ||
    v === "control-sheet" ||
    v === "control_sheet" ||
    v === "street-section" ||
    v === "street_section" ||
    v === "elevation" ||
    v === "diagram"
  ) {
    return "cartography";
  }
  return null;
}

export function extractDossierPayload(res: DeliveryDossierResponse | null | undefined): DeliveryDossier | null {
  if (!res) return null;
  if (res.dossier && typeof res.dossier === "object") return res.dossier;
  if (res.readiness || res.metric_receipt) {
    return {
      project_id: String(res.project_id || ""),
      readiness: res.readiness,
      metric_receipt: res.metric_receipt,
      units: res.units,
      completeness_pct: res.completeness_pct,
    };
  }
  return null;
}

export interface ReadinessPill {
  key: string;
  label: string;
  ready: boolean;
  statusText: string;
}

export interface DossierReadinessSummary {
  readyCount: number;
  totalCount: number;
  pct: number;
  metricCount: number;
  pills: ReadinessPill[];
  summaryText: string;
}

export function summarizeDossierReadiness(
  input: DeliveryDossierResponse | DeliveryDossier | null | undefined,
): DossierReadinessSummary {
  const dossier =
    input && "dossier" in input && input.dossier && typeof input.dossier === "object"
      ? (input.dossier as DeliveryDossier)
      : (input as DeliveryDossier | null | undefined);
  const map: DossierReadinessMap = dossier?.readiness ?? {};
  const pills: ReadinessPill[] = READINESS_ITEMS.map(({ key, label }) => {
    const ready = map[key] === true;
    return {
      key: String(key),
      label,
      ready,
      statusText: ready ? "已就绪" : "待补充",
    };
  });
  const readyCount = pills.filter((p) => p.ready).length;
  const totalCount = pills.length;
  const pct = totalCount > 0 ? Math.round((readyCount / totalCount) * 100) : 0;
  const rawMetrics = dossier?.metric_receipt ?? {};
  const metricCount = Object.values(rawMetrics).filter((v) => v !== null && v !== undefined && v !== "").length;
  return {
    readyCount,
    totalCount,
    pct,
    metricCount,
    pills,
    summaryText: `底账就绪 ${readyCount}/${totalCount} 项（${pct}%）· 实测指标 ${metricCount} 项`,
  };
}

export function isSafePngDataUrl(url: string | null | undefined): url is string {
  return typeof url === "string" && /^data:image\/png;base64,[A-Za-z0-9+/=\r\n]+$/i.test(url.trim());
}

export interface FormattedDeckSlide {
  index: number;
  title: string;
  layoutLabel: string;
  summary: string;
}

export interface DeckPreviewSummary {
  slideCount: number;
  hasSafeImage: boolean;
  imageUrl: string | null;
  slides: FormattedDeckSlide[];
  caption: string;
}

export function resolveSafeDeckPreviewUrl(res: DeckPreviewResponse | null | undefined): string | null {
  if (!res) return null;
  if (isSafePngDataUrl(res.preview_data_url)) return res.preview_data_url.trim();
  if (typeof res.preview_png_b64 === "string" && res.preview_png_b64.trim()) {
    const candidate = `data:image/png;base64,${res.preview_png_b64.trim()}`;
    if (isSafePngDataUrl(candidate)) return candidate;
  }
  return null;
}

export function formatDeckPreviewSummary(res: DeckPreviewResponse | null | undefined): DeckPreviewSummary | null {
  if (!res) return null;
  const imageUrl = resolveSafeDeckPreviewUrl(res);
  const rawSlides = Array.isArray(res.slides_meta) ? res.slides_meta : [];
  const slides: FormattedDeckSlide[] = rawSlides.map((s, idx) => ({
    index: typeof s.slide_number === "number" ? s.slide_number : typeof s.index === "number" ? s.index : idx + 1,
    title: String(s.title || `第 ${idx + 1} 页`).trim(),
    layoutLabel: String(s.layout || "标准版式").trim(),
    summary: String(s.subtitle || s.summary || "").trim(),
  }));
  const slideCount =
    typeof res.slide_count === "number" && Number.isFinite(res.slide_count) ? res.slide_count : slides.length || 8;
  const std = res.gb45438?.standard || "GB 45438-2025";
  return {
    slideCount,
    hasSafeImage: imageUrl !== null,
    imageUrl,
    slides,
    caption: `共 ${slideCount} 页 · 4×2 设计院版式缩略图 · ${std}`,
  };
}

export interface VideoCostSummary {
  modelLabel: string;
  specLabel: string;
  cnyLabel: string;
  usdLabel: string;
  tokensLabel: string;
  fxLabel: string;
  headline: string;
}

export function formatAiVideoCostSummary(estimate: AiVideoCostEstimateResponse | null | undefined): VideoCostSummary | null {
  if (!estimate) return null;
  const modelLabel = String(estimate.model || "gemini-omni-1.2-flash");
  const resolution = String(estimate.resolution || "720p");
  const duration = typeof estimate.duration_sec === "number" ? `${estimate.duration_sec}s` : "5s";
  const specLabel = `${resolution} · ${duration}`;
  const cnyLabel = formatCnyCost(estimate.estimated_cost_cny, "待测算");
  const usdLabel = formatL4Metric(estimate.estimated_cost_usd, " USD", 4, "—");
  const tokensLabel = formatTokenCount(estimate.total_tokens, "未统计");
  const fxLabel = formatL4Metric(estimate.fx_rate, "", 2, "—");
  return {
    modelLabel,
    specLabel,
    cnyLabel,
    usdLabel,
    tokensLabel,
    fxLabel,
    headline: `预估费用 ${cnyLabel}（约 ${usdLabel} · ${tokensLabel} tokens · ${specLabel}）`,
  };
}

export interface PaidAiVideoGuardInput {
  confirmPaidMedia: boolean;
  allowRemoteSummary: boolean;
  publicDataConfirmed: boolean;
  prompt: string;
  hasEstimate: boolean;
  busy?: boolean;
}

export function canTriggerPaidAiVideo(input: PaidAiVideoGuardInput): boolean {
  if (input.busy) return false;
  if (input.confirmPaidMedia !== true) return false;
  if (input.allowRemoteSummary !== true) return false;
  if (input.publicDataConfirmed !== true) return false;
  if (!input.hasEstimate) return false;
  if (!String(input.prompt || "").trim()) return false;
  return true;
}

export function canExportReportDocx(input: {
  mode: DeliveryReportMode;
  allowRemoteSummary: boolean;
  publicDataConfirmed: boolean;
  busy?: boolean;
}): boolean {
  if (input.busy) return false;
  if (input.mode === "ai_assisted") {
    return input.allowRemoteSummary === true && input.publicDataConfirmed === true;
  }
  return true;
}

export function formatDocxComplianceBadge(contradictionCount: number | null | undefined, gb45438?: string): string {
  const std = gb45438?.trim() || "GB 45438-2025";
  const count = typeof contradictionCount === "number" && Number.isFinite(contradictionCount) ? contradictionCount : 0;
  return `${count} 矛盾 · ${std}`;
}
