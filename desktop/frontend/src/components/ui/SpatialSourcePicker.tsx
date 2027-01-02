import { useRef, useState } from "react";
import {
  CheckCircle2,
  Database,
  FileUp,
  Sparkles,
  Trash2,
  AlertCircle,
} from "lucide-react";
import { apiGet, apiUpload } from "../../services/apiClient";

export interface SpatialSourcePickerProps {
  label: string;
  value: string;
  onChange: (geojsonText: string) => void;
  geometryHint?: "polygon" | "line" | "point" | "any";
  demoSample?: { label: string; value: string };
  projectLayers?: Array<{ key: string; label: string }>;
  helpText?: string;
  textareaAriaLabel?: string;
  textareaTestId?: string;
  allowProjectImport?: boolean;
  allowFileUpload?: boolean;
  advancedLabel?: string;
}

const DEFAULT_PROJECT_LAYERS: Record<
  "polygon" | "line" | "point" | "any",
  Array<{ key: string; label: string }>
> = {
  polygon: [
    { key: "boundary", label: "研究红线 (boundary)" },
    { key: "plots", label: "重点地块 (plots)" },
    { key: "buildings", label: "现状建筑 (buildings)" },
    { key: "landuse", label: "现状用地 (landuse)" },
    { key: "water", label: "水系范围 (water)" },
  ],
  line: [
    { key: "roads", label: "道路网络 (roads)" },
    { key: "rails", label: "轨道线路 (rails)" },
    { key: "water", label: "水系 (water)" },
  ],
  point: [
    { key: "poi", label: "POI 兴趣点 (poi)" },
    { key: "traffic", label: "交通节点 (traffic)" },
  ],
  any: [
    { key: "plots", label: "重点地块 (plots)" },
    { key: "boundary", label: "研究红线 (boundary)" },
    { key: "buildings", label: "现状建筑 (buildings)" },
    { key: "roads", label: "道路网络 (roads)" },
  ],
};

function summarizeLoadedPayload(raw: string): { count: number; kindLabel: string } | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  try {
    const parsed = JSON.parse(trimmed);
    const typeZh: Record<string, string> = {
      Polygon: "多边形",
      MultiPolygon: "多面",
      LineString: "折线",
      MultiLineString: "多线",
      Point: "点",
      MultiPoint: "多点",
    };
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      if (parsed.type === "FeatureCollection" && Array.isArray(parsed.features)) {
        const types = Array.from(
          new Set(
            parsed.features
              .map((f: any) => f?.geometry?.type)
              .filter((t: unknown): t is string => typeof t === "string")
              .map((t: string) => typeZh[t] || t),
          ),
        );
        return {
          count: parsed.features.length,
          kindLabel: types.length ? `${types.slice(0, 2).join("/")}要素` : "矢量要素",
        };
      }
      if (parsed.type === "Feature") {
        const gt = parsed.geometry?.type;
        return { count: 1, kindLabel: `${typeZh[gt] || "矢量"}要素` };
      }
      if (typeof parsed.type === "string" && typeZh[parsed.type]) {
        return { count: 1, kindLabel: `${typeZh[parsed.type]}几何` };
      }
      return { count: Object.keys(parsed).length, kindLabel: "项配置参数" };
    }
    if (Array.isArray(parsed)) {
      return { count: parsed.length, kindLabel: "条结构化记录" };
    }
  } catch {
    return { count: 0, kindLabel: "文本内容（待校验）" };
  }
  return null;
}

export function SpatialSourcePicker({
  label,
  value,
  onChange,
  geometryHint = "any",
  demoSample,
  projectLayers,
  helpText,
  textareaAriaLabel,
  textareaTestId,
  allowProjectImport = true,
  allowFileUpload = true,
  advancedLabel = "高级：手动查看/粘贴 GeoJSON",
}: SpatialSourcePickerProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [busy, setBusy] = useState(false);
  const [sourceTag, setSourceTag] = useState<string>("");
  const [statusError, setStatusError] = useState<string>("");
  const [showLayerMenu, setShowLayerMenu] = useState(false);

  const layers = projectLayers ?? DEFAULT_PROJECT_LAYERS[geometryHint] ?? DEFAULT_PROJECT_LAYERS.any;
  const loadedSummary = summarizeLoadedPayload(value);

  const handleImportProjectLayer = async (layerKey: string, layerLabel: string) => {
    setShowLayerMenu(false);
    setBusy(true);
    setStatusError("");
    try {
      const fc = await apiGet<any>(`/api/v1/diagnosis/layers/${encodeURIComponent(layerKey)}`);
      const feats = Array.isArray(fc?.features) ? fc.features : [];
      if (feats.length === 0) {
        setStatusError(`当前工程「${layerLabel}」暂无已导入要素，请先上传文件或点击填入教学示例。`);
        return;
      }
      onChange(JSON.stringify(fc));
      setSourceTag(`当前工程 · ${layerLabel}`);
    } catch (err: any) {
      setStatusError(err instanceof Error ? err.message : "读取当前工程图层失败");
    } finally {
      setBusy(false);
    }
  };

  const handleUploadFile = async (file: File | null) => {
    if (!file) return;
    setBusy(true);
    setStatusError("");
    try {
      const form = new FormData();
      form.append("file", file);
      if (geometryHint && geometryHint !== "any") {
        form.append("geometry_hint", geometryHint);
      }
      const res = await apiUpload<any>("/api/v1/assets/convert-geometry", form);
      if (!res?.geojson) {
        throw new Error("未提取到可用空间要素");
      }
      onChange(JSON.stringify(res.geojson));
      setSourceTag(res.filename || file.name);
    } catch (err: any) {
      setStatusError(err instanceof Error ? err.message : "文件转换失败，请确认格式为 SHP.zip / DXF / KML / GeoJSON");
    } finally {
      setBusy(false);
    }
  };

  const handleApplyDemo = () => {
    if (!demoSample) return;
    setStatusError("");
    onChange(demoSample.value);
    setSourceTag(`教学示例 · ${demoSample.label}（仅作演示）`);
  };

  const handleClear = () => {
    setStatusError("");
    setSourceTag("");
    onChange("");
  };

  const chipBtn =
    "inline-flex min-h-[26px] items-center gap-1 rounded-[7px] border border-[var(--sep-strong,rgba(0,0,0,0.12))] bg-[var(--surface-paper,#ffffff)] px-2 py-0.5 text-[11px] font-medium text-[var(--label-primary,#1d1d1f)] transition-colors hover:bg-[var(--surface-secondary,#ececef)] disabled:opacity-50";

  return (
    <div className="space-y-1.5 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <span className="text-[11px] font-medium text-[var(--label-primary,#1d1d1f)]">
          {label}
        </span>
        {value.trim() && (
          <button
            type="button"
            onClick={handleClear}
            className="inline-flex items-center gap-0.5 text-[10.5px] text-[var(--label-secondary,#6e6e73)] hover:text-[var(--status-err,#d70015)]"
            title="清空当前数据"
          >
            <Trash2 size={11} aria-hidden="true" />
            清空
          </button>
        )}
      </div>

      {helpText && (
        <p className="text-[10.5px] leading-snug text-[var(--label-secondary,#6e6e73)]">
          {helpText}
        </p>
      )}

      {/* Action buttons row */}
      <div className="flex flex-wrap items-center gap-1.5">
        {allowProjectImport && layers.length > 0 && (
          <div className="relative">
            <button
              type="button"
              disabled={busy}
              onClick={() => setShowLayerMenu((v) => !v)}
              className={chipBtn}
            >
              <Database size={11} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
              从当前工程图层导入
            </button>
            {showLayerMenu && (
              <div className="absolute left-0 top-full z-20 mt-1 min-w-[180px] rounded-[8px] border border-[var(--sep-strong,rgba(0,0,0,0.12))] bg-[var(--surface-paper,#ffffff)] p-1 shadow-lg">
                {layers.map((lyr) => (
                  <button
                    key={lyr.key}
                    type="button"
                    onClick={() => void handleImportProjectLayer(lyr.key, lyr.label)}
                    className="block w-full rounded-[6px] px-2 py-1 text-left text-[11px] text-[var(--label-primary,#1d1d1f)] hover:bg-[var(--surface-secondary,#ececef)]"
                  >
                    {lyr.label}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {allowFileUpload && (
          <>
            <input
              ref={fileInputRef}
              type="file"
              accept=".zip,.dxf,.kml,.kmz,.geojson,.json"
              className="hidden"
              onChange={(e) => {
                const f = e.currentTarget.files?.[0] ?? null;
                e.currentTarget.value = "";
                void handleUploadFile(f);
              }}
            />
            <button
              type="button"
              disabled={busy}
              onClick={() => fileInputRef.current?.click()}
              className={chipBtn}
            >
              <FileUp size={11} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
              {busy ? "转换中…" : "上传 SHP.zip / DXF / KML / GeoJSON"}
            </button>
          </>
        )}

        {demoSample && (
          <button
            type="button"
            disabled={busy}
            onClick={handleApplyDemo}
            className="inline-flex min-h-[26px] items-center gap-1 rounded-[7px] bg-[var(--accent-tint,rgba(0,113,227,0.10))] px-2 py-0.5 text-[11px] font-medium text-[var(--accent,#0071e3)] transition-colors hover:bg-[rgba(0,113,227,0.16)] disabled:opacity-50"
          >
            <Sparkles size={11} aria-hidden="true" />
            填入教学示例
          </button>
        )}
      </div>

      {/* Loaded green summary pill */}
      {loadedSummary && (
        <div
          role="status"
          className="inline-flex max-w-full flex-wrap items-center gap-1.5 rounded-[7px] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2 py-1 text-[11px] font-medium text-[var(--status-ok,#248a3d)]"
        >
          <CheckCircle2 size={12} aria-hidden="true" className="shrink-0" />
          <span className="truncate">
            已载入 {loadedSummary.count} {loadedSummary.kindLabel}
            {sourceTag ? ` · 来源: ${sourceTag}` : ""}
          </span>
        </div>
      )}

      {statusError && (
        <div
          role="alert"
          className="flex items-start gap-1.5 rounded-[7px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-1 text-[10.5px] text-[var(--status-err,#d70015)]"
        >
          <AlertCircle size={12} aria-hidden="true" className="mt-0.5 shrink-0" />
          <span>{statusError}</span>
        </div>
      )}

      {/* Collapsed advanced raw editor (hidden by default) */}
      <details className="pt-0.5">
        <summary className="cursor-pointer text-[10.5px] text-[var(--label-secondary,#6e6e73)] hover:text-[var(--label-primary,#1d1d1f)]">
          {advancedLabel}
        </summary>
        <textarea
          rows={3}
          data-testid={textareaTestId}
          aria-label={textareaAriaLabel || label}
          placeholder='{"type":"FeatureCollection","features":[...]}'
          className="mt-1.5 w-full rounded-[7px] border border-[var(--sep-strong,rgba(0,0,0,0.12))] bg-[var(--surface-paper,#ffffff)] px-2 py-1 font-mono text-[10.5px] text-[var(--label-primary,#1d1d1f)] focus:border-[var(--accent,#0071e3)] focus:outline-none"
          value={value}
          onChange={(e) => {
            setSourceTag("手动粘贴");
            onChange(e.currentTarget.value);
          }}
        />
      </details>
    </div>
  );
}

export default SpatialSourcePicker;
