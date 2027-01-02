import { ChevronRight } from "lucide-react";

export interface ToolSummaryEntry {
  key: string;
  label: string;
  value: string;
  tone?: "neutral" | "ok" | "warn" | "err" | "accent";
}

const KEY_LABELS: Record<string, string> = {
  project_id: "工程 ID",
  project_name: "工程名称",
  boundary_revision: "红线版本",
  project_version: "工程版本",
  plot_count: "地块数",
  plots_count: "地块数",
  building_count: "建筑数",
  buildings_count: "建筑数",
  road_count: "路网数",
  roads_count: "路网数",
  poi_count: "POI 数",
  feature_count: "要素数",
  count: "数量",
  status: "状态",
  ok: "结果",
  passed: "校验通过",
  saved: "已保存",
  compliant: "合规状态",
  error: "异常说明",
  detail: "详情",
  message: "说明",
  summary: "摘要",
  cost_cny: "费用",
  estimated_cost_cny: "预估费用",
  parcel_id: "目标地块",
  plot_id: "地块 ID",
  target_plot_id: "目标地块",
  target_plot_name: "目标地块",
  layer: "图层",
  layer_name: "图层名称",
  city: "城市",
  city_name: "城市",
  province_code: "省份编码",
  area_m2: "面积",
  area_sqm: "面积",
  area_ha: "用地面积",
  far: "容积率",
  height_m: "建筑高度",
  max_height_m: "限高",
  building_density: "建筑密度",
  coverage: "建筑密度",
  green_ratio: "绿地率",
  sunlight_hours: "日照时长",
  receipt_id: "回执编号",
  job_id: "任务 ID",
  missing_milestone: "缺少前置阶段",
  title: "标题",
  artifact_title: "产物标题",
  format: "格式",
  crs: "坐标系",
  target_crs: "目标坐标系",
  duration_ms: "耗时",
  reason: "原因",
  reason_code: "原因码",
  redline_status: "红线状态",
  current_milestone: "当前阶段",
  total_segments: "路网段数",
};

const OMIT_FROM_CHIPS = new Set([
  "html",
  "markdown",
  "report_markdown",
  "overlay_geojson",
  "geojson",
  "features",
  "geometry",
  "coordinates",
  "ui_actions",
  "remediation_ui_actions",
  "interactive_card",
]);

function inferTone(key: string, val: unknown): ToolSummaryEntry["tone"] {
  const k = key.toLowerCase();
  if (k === "error") return "err";
  if (k === "cost_cny" || k === "estimated_cost_cny") return "accent";
  if (typeof val === "boolean") {
    if (k === "ok" || k === "passed" || k === "saved" || k === "compliant") {
      return val ? "ok" : "warn";
    }
    return "neutral";
  }
  if (k === "status" || k === "redline_status") {
    const s = String(val ?? "").toLowerCase();
    if (["ok", "completed", "succeeded", "passed", "approved", "verified_explicit", "ready"].includes(s)) {
      return "ok";
    }
    if (["error", "failed", "blocked", "denied", "missing"].includes(s)) {
      return "err";
    }
    if (["warning", "waiting_approval", "insufficient_data", "prerequisite_unmet", "demo"].includes(s)) {
      return "warn";
    }
  }
  return "neutral";
}

function formatScalarValue(key: string, val: unknown): string {
  const k = key.toLowerCase();
  if (val === null || val === undefined) return "—";
  if (typeof val === "boolean") {
    if (k === "ok" || k === "passed" || k === "compliant") return val ? "通过" : "未通过";
    return val ? "是" : "否";
  }
  if (typeof val === "number") {
    if (!Number.isFinite(val)) return "—";
    if (k === "cost_cny" || k === "estimated_cost_cny") return `¥${val.toFixed(4)}`;
    if (k === "duration_ms") return `${Math.round(val)} ms`;
    if (k === "area_m2" || k === "area_sqm") return `${Math.round(val).toLocaleString("zh-CN")} ㎡`;
    if (k === "area_ha") return `${val.toFixed(2)} ha`;
    if (k === "height_m" || k === "max_height_m") return `${val.toFixed(1)} m`;
    if (k === "sunlight_hours") return `${val.toFixed(2)} h`;
    if (Number.isInteger(val)) return val.toLocaleString("zh-CN");
    return Number(val.toFixed(3)).toString();
  }
  if (typeof val === "string") {
    const trimmed = val.trim();
    if (!trimmed) return "—";
    return trimmed.length > 120 ? trimmed.slice(0, 118) + "…" : trimmed;
  }
  if (Array.isArray(val)) {
    if (val.length === 0) return "0 项";
    if (val.every((item) => typeof item === "string" || typeof item === "number") && val.length <= 4) {
      return val.join("、");
    }
    return `共 ${val.length} 项`;
  }
  if (typeof val === "object") {
    const obj = val as Record<string, unknown>;
    if (obj.type === "FeatureCollection" && Array.isArray(obj.features)) {
      return `${obj.features.length} 个空间要素`;
    }
    const keys = Object.keys(obj);
    return keys.length > 0 ? `${keys.length} 项字段` : "空对象";
  }
  return String(val);
}

export function extractToolSummaryEntries(data: unknown, maxEntries = 8): ToolSummaryEntry[] {
  if (data === null || data === undefined) return [];
  if (typeof data !== "object" || Array.isArray(data)) {
    return [{ key: "value", label: "输出", value: formatScalarValue("value", data), tone: "neutral" }];
  }

  const record = data as Record<string, unknown>;
  const entries: ToolSummaryEntry[] = [];
  const prioritized: string[] = [];
  const rest: string[] = [];

  for (const key of Object.keys(record)) {
    if (OMIT_FROM_CHIPS.has(key)) continue;
    const val = record[key];
    if (val === undefined || val === null || val === "") continue;
    if (KEY_LABELS[key]) prioritized.push(key);
    else rest.push(key);
  }

  const ordered = [...prioritized, ...rest].slice(0, maxEntries);
  for (const key of ordered) {
    const val = record[key];
    entries.push({
      key,
      label: KEY_LABELS[key] || key,
      value: formatScalarValue(key, val),
      tone: inferTone(key, val),
    });
  }

  if (entries.length === 0) {
    if (typeof record.html === "string") {
      entries.push({ key: "html", label: "产物", value: "HTML 可视化报告", tone: "accent" });
    } else if (typeof record.markdown === "string" || typeof record.report_markdown === "string") {
      entries.push({ key: "markdown", label: "产物", value: "Markdown 文档", tone: "accent" });
    } else if (Array.isArray(record.features)) {
      entries.push({ key: "features", label: "空间要素", value: `${record.features.length} 个`, tone: "neutral" });
    }
  }

  return entries;
}

const TONE_BADGE: Record<NonNullable<ToolSummaryEntry["tone"]>, string> = {
  neutral: "bg-[var(--surface-canvas)] text-[var(--label-primary)] border-[var(--sep-hairline)]",
  accent: "bg-[var(--accent-tint)] text-[var(--accent)] border-[var(--accent)]/20",
  ok: "bg-[var(--status-ok-tint)] text-[var(--status-ok)] border-[var(--status-ok)]/20",
  warn: "bg-[var(--status-warn-tint)] text-[var(--status-warn)] border-[var(--status-warn)]/20",
  err: "bg-[var(--status-err-tint)] text-[var(--status-err)] border-[var(--status-err)]/20",
};

export interface ToolResultSummaryProps {
  data: unknown;
  rawLabel?: string;
  compact?: boolean;
  className?: string;
}

export function ToolResultSummary({
  data,
  rawLabel = "查看原始回执 (JSON)",
  compact = false,
  className = "",
}: ToolResultSummaryProps) {
  if (data === null || data === undefined) return null;
  const entries = extractToolSummaryEntries(data);
  const longEntries = entries.filter(
    (e) => e.key === "message" || e.key === "summary" || e.key === "error" || e.key === "detail" || e.value.length > 26,
  );
  const chipEntries = entries.filter((e) => !longEntries.includes(e));

  let rawJson = "";
  try {
    rawJson = JSON.stringify(data, null, 2);
  } catch {
    rawJson = String(data);
  }

  return (
    <div data-testid="tool-result-summary" className={`space-y-1.5 ${className}`}>
      {chipEntries.length > 0 && (
        <div className="flex flex-wrap gap-1 tabular-nums">
          {chipEntries.map((entry) => (
            <span
              key={entry.key}
              className={`inline-flex max-w-full items-center gap-1 rounded-[6px] border px-1.5 py-0.5 text-[10.5px] ${
                TONE_BADGE[entry.tone ?? "neutral"]
              }`}
            >
              <span className="shrink-0 opacity-75">{entry.label}</span>
              <span className="truncate font-medium">{entry.value}</span>
            </span>
          ))}
        </div>
      )}

      {longEntries.length > 0 && (
        <dl className="space-y-1 text-[11px]">
          {longEntries.map((entry) => (
            <div
              key={entry.key}
              className={`rounded-[6px] border px-2 py-1 leading-relaxed ${
                entry.tone === "err"
                  ? "border-[var(--status-err)]/20 bg-[var(--status-err-tint)] text-[var(--status-err)]"
                  : "border-[var(--sep-hairline)] bg-[var(--surface-canvas)] text-[var(--label-primary)]"
              }`}
            >
              <dt className="inline font-medium opacity-80">{entry.label}：</dt>
              <dd className="inline break-words">{entry.value}</dd>
            </div>
          ))}
        </dl>
      )}

      <details className="group text-[10.5px] text-[var(--label-secondary)]">
        <summary className="inline-flex cursor-pointer select-none items-center gap-1 hover:text-[var(--label-primary)]">
          <ChevronRight
            size={11}
            aria-hidden="true"
            className="shrink-0 transition-transform duration-150 group-open:rotate-90"
          />
          <span>{rawLabel}</span>
        </summary>
        <pre
          className={`mt-1 overflow-auto whitespace-pre-wrap break-all rounded-[6px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-2 font-mono text-[10px] text-[var(--label-primary)] ${
            compact ? "max-h-28" : "max-h-40"
          }`}
        >
          {rawJson}
        </pre>
      </details>
    </div>
  );
}

export default ToolResultSummary;
