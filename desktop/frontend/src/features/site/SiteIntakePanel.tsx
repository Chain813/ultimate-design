import { RotateCcw, Upload } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { ChinaGisDownloadPanel } from "./ChinaGisDownloadPanel";
import { OsmReferencePanel } from "./OsmReferencePanel";
import { RegionalClipPanel } from "./RegionalClipPanel";
import {
  LAYER_INGEST_OPTIONS,
  type LayerIngestType,
  type SurveyWorkspaceModel,
} from "../site/useSurveyWorkspace";

export function SiteIntakePanel({ model }: { model: SurveyWorkspaceModel }) {
  const {
    ingestLayerType,
    setIngestLayerType,
    sourceCrs,
    setSourceCrs,
    ingestStatusMsg,
    ingesting,
    dragActive,
    setDragActive,
    fileInputRef,
    handlePickNativeLocalFile,
    handlePickerFiles,
    handleFilesSelected,
    handleRestoreDefault,
  } = model;

  return (
    <div className="px-3.5 pb-4">
      <InspectorSection title="导入到当前工程">
        <div className="space-y-3">
          <label className="block space-y-1">
            <span className="text-[11.5px] font-medium text-[var(--label-secondary)]">
              目标图层
            </span>
            <select
              aria-label="目标图层类型"
              value={ingestLayerType}
              disabled={ingesting}
              onChange={(e) => setIngestLayerType(e.target.value as LayerIngestType)}
              className="apple-field h-8 w-full px-2.5 text-[12.5px]"
            >
              {LAYER_INGEST_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>

          <label className="block space-y-1">
            <span className="text-[11.5px] font-medium text-[var(--label-secondary)]">
              源坐标系 · 仅用于下次在此选择或拖入的单个未标注文件
            </span>
            <input
              value={sourceCrs}
              disabled={ingesting}
              onChange={(event) => setSourceCrs(event.target.value)}
              placeholder="例如 EPSG:32650"
              className="apple-field h-8 w-full px-2.5 text-[12.5px]"
            />
          </label>

          <div
            onDragOver={(e) => {
              e.preventDefault();
              e.stopPropagation();
              if (!ingesting) setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={(e) => {
              e.preventDefault();
              e.stopPropagation();
              setDragActive(false);
              if (!ingesting) void handleFilesSelected(e.dataTransfer.files, "intake");
            }}
            data-testid="layer-drop-target"
            className={`rounded-[12px] border border-dashed p-3 text-center transition-colors ${
              dragActive
                ? "border-[var(--accent)] bg-[var(--accent-tint)]"
                : "border-[var(--sep-strong)] bg-[var(--surface-canvas)] hover:border-[var(--accent)]"
            }`}
          >
            <AppleButton
              variant="prominent"
              className="w-full"
              onClick={() => void handlePickNativeLocalFile()}
              disabled={ingesting}
            >
              <Upload size={13} />
              <span>{ingesting ? "正在导入…" : "选择文件"}</span>
            </AppleButton>
            <p className="mt-2 text-[11.5px] leading-relaxed text-[var(--label-secondary)]">
              {["poi", "traffic", "gvi"].includes(ingestLayerType)
                ? "也可拖入对应的 CSV 表格。"
                : "也可拖入 GeoJSON、DXF、GPKG 或带配套文件的 SHP / ZIP。"}
              校验通过后替换所选图层。
            </p>
            <input
              ref={fileInputRef}
              type="file"
              accept=".geojson,.json,.shp,.zip,.dxf,.csv,.gpkg"
              className="hidden"
              onChange={(e) => void handlePickerFiles(e.target.files)}
            />
          </div>

          {ingesting && (
            <div className="h-1 w-full overflow-hidden rounded-full bg-[var(--surface-secondary)]">
              <div className="ud-shimmer h-full w-full bg-[var(--accent)]/40" />
            </div>
          )}

          {ingestStatusMsg && (
            <div
              role="status"
              className="flex items-start gap-2 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-3 py-2 text-[12px] text-[var(--label-primary)]"
            >
              <span className="min-w-0 break-words">{ingestStatusMsg}</span>
            </div>
          )}
        </div>
      </InspectorSection>

      <details className="border-t border-[var(--sep-hairline)] py-3">
        <summary className="cursor-pointer text-[12px] font-medium">参考底图与其他来源</summary>
        <RegionalClipPanel ingesting={ingesting} />
        <OsmReferencePanel ingesting={ingesting} />
        <ChinaGisDownloadPanel />
      </details>
      <details className="border-t border-[var(--sep-hairline)] py-3">
        <summary className="cursor-pointer text-[12px] text-[var(--label-secondary)]">示范工程</summary>
        <AppleButton variant="bordered" className="mt-2" size="sm" disabled={ingesting}
          onClick={handleRestoreDefault} title="恢复长春默认示范工程底板">
          <RotateCcw size={12} />
          <span>恢复长春示范底图</span>
        </AppleButton>
      </details>
    </div>
  );
}
