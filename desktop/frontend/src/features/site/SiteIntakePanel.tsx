import { useEffect, useRef, useState } from "react";
import { BookOpen, PenTool, RotateCcw, Upload } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { SegmentedControl } from "../../components/ui/SegmentedControl";
import { useStudioStore } from "../../store/useStudioStore";
import { executeUiAction } from "../../utils/uiActionBus";
import { ChinaGisDownloadPanel } from "./ChinaGisDownloadPanel";
import { OsmReferencePanel } from "./OsmReferencePanel";
import { RegionalClipPanel } from "./RegionalClipPanel";
import {
  LAYER_INGEST_OPTIONS,
  type LayerIngestType,
  type SurveyWorkspaceModel,
} from "../site/useSurveyWorkspace";

type IntakeTab = "upload" | "base-data" | "clip";

const INTAKE_TABS: readonly { id: IntakeTab; label: string }[] = [
  { id: "upload", label: "上传图层" },
  { id: "base-data", label: "一键拉取底图" },
  { id: "clip", label: "区域裁切" },
];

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

  const pendingIntakeTab = useStudioStore((s) => s.pendingIntakeTab);
  const clearPendingIntakeTab = useStudioStore((s) => s.clearPendingIntakeTab);

  const [activeTab, setActiveTab] = useState<IntakeTab>(() => pendingIntakeTab ?? "upload");
  const [uploadPulse, setUploadPulse] = useState(false);
  const dropZoneRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!pendingIntakeTab) return;
    setActiveTab(pendingIntakeTab);
    if (pendingIntakeTab === "upload") {
      setUploadPulse(true);
      window.requestAnimationFrame(() => {
        dropZoneRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
      });
      window.setTimeout(() => setUploadPulse(false), 1400);
    }
    clearPendingIntakeTab();
  }, [pendingIntakeTab, clearPendingIntakeTab]);

  useEffect(() => {
    const onFocusBaseData = () => setActiveTab("base-data");
    const onFocusUpload = () => {
      setActiveTab("upload");
      setUploadPulse(true);
      window.requestAnimationFrame(() => {
        dropZoneRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
      });
      window.setTimeout(() => setUploadPulse(false), 1400);
    };
    window.addEventListener("ud:focus-base-data", onFocusBaseData);
    window.addEventListener("ud:focus-upload-layer", onFocusUpload);
    return () => {
      window.removeEventListener("ud:focus-base-data", onFocusBaseData);
      window.removeEventListener("ud:focus-upload-layer", onFocusUpload);
    };
  }, []);

  return (
    <div className="px-3.5 pb-4 pt-2.5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <SegmentedControl
          label="基地数据来源"
          options={INTAKE_TABS}
          value={activeTab}
          onChange={setActiveTab}
        />
        <button
          type="button"
          data-testid="site-intake-data-guide-btn"
          onClick={() => executeUiAction({ kind: "open_data_guide", label: "规划数据获取指南" })}
          className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-[var(--sep-strong)] bg-[var(--surface-paper)] px-2.5 py-1 text-[11.5px] font-medium text-[var(--accent)] transition-colors hover:bg-[var(--accent-tint)]"
        >
          <BookOpen size={12} />
          <span>规划数据获取指南</span>
        </button>
      </div>

      {activeTab === "upload" && (
        <InspectorSection
          title="上传图层到当前工程"
          action={
            <button
              type="button"
              onClick={() => executeUiAction({ kind: "open_redline_drawer", label: "地图画红线" })}
              className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--accent)] hover:underline"
            >
              <PenTool size={11} />
              <span>地图手绘红线</span>
            </button>
          }
        >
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
                placeholder="例如 EPSG:4490 / EPSG:4527 / EPSG:32650"
                className="apple-field h-8 w-full px-2.5 text-[12.5px]"
              />
            </label>

            <div
              ref={dropZoneRef}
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
              className={`rounded-[12px] border border-dashed p-3 text-center transition-all ${
                dragActive || uploadPulse
                  ? "border-[var(--accent)] bg-[var(--accent-tint)] ring-2 ring-[var(--accent)]/25"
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
                <span>{ingesting ? "正在导入…" : "选择本地文件"}</span>
              </AppleButton>
              <p className="mt-2 text-[11.5px] leading-relaxed text-[var(--label-secondary)]">
                {["poi", "traffic", "gvi"].includes(ingestLayerType)
                  ? "支持拖入中文表头 Excel (.xlsx / .xls) 或 CSV 表格。"
                  : "支持拖入 SHP / ZIP（自动转换 CGCS2000）、AutoCAD DXF、奥维 KML / KMZ、GeoJSON、GPKG。"}
                校验通过后替换所选图层。
              </p>
              <input
                ref={fileInputRef}
                type="file"
                accept=".geojson,.json,.shp,.zip,.dxf,.kml,.kmz,.csv,.xlsx,.xls,.gpkg"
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
      )}

      {activeTab === "base-data" && (
        <div className="space-y-2" data-testid="site-intake-base-data-tab">
          <p className="text-[11.5px] leading-relaxed text-[var(--label-secondary)]">
            内置全国 34 省 OSM 路网、GlobalBuildingAtlas 3D 建筑、行政区划底图与红线在线参考查询。
          </p>
          <ChinaGisDownloadPanel />
          <OsmReferencePanel ingesting={ingesting} />
        </div>
      )}

      {activeTab === "clip" && (
        <div className="space-y-2" data-testid="site-intake-clip-tab">
          <RegionalClipPanel ingesting={ingesting} />
        </div>
      )}

      <details className="mt-2 border-t border-[var(--sep-hairline)] py-3">
        <summary className="cursor-pointer text-[12px] text-[var(--label-secondary)]">示范工程</summary>
        <AppleButton
          variant="bordered"
          className="mt-2"
          size="sm"
          disabled={ingesting}
          onClick={handleRestoreDefault}
          title="恢复长春默认示范工程底板"
        >
          <RotateCcw size={12} />
          <span>恢复长春示范底图</span>
        </AppleButton>
      </details>
    </div>
  );
}
