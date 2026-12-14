import { CheckCircle2, FolderOpen, Globe, RotateCcw, Upload } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { ChinaGisDownloadPanel } from "./ChinaGisDownloadPanel";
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
    osmQuery,
    setOsmQuery,
    fileInputRef,
    handlePickNativeLocalFile,
    handlePickerFiles,
    handleFilesSelected,
    handleOsmIngest,
    handleRestoreDefault,
  } = model;

  return (
    <div className="px-3.5 pb-4">
      <InspectorSection
        title="本地空间矢量导入"
        action={
          <AppleButton
            variant="plain"
            size="sm"
            disabled={ingesting}
            onClick={handleRestoreDefault}
            title="恢复长春默认示范工程底板"
          >
            <RotateCcw size={12} />
            <span>恢复示范</span>
          </AppleButton>
        }
      >
        <div className="space-y-3">
          <label className="block space-y-1">
            <span className="text-[11.5px] font-medium text-[var(--label-secondary)]">
              目标图层类型
            </span>
            <select
              aria-label="目标图层类型"
              value={ingestLayerType}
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
              源坐标系（文件缺少 CRS 时填写）
            </span>
            <input
              value={sourceCrs}
              onChange={(event) => setSourceCrs(event.target.value)}
              placeholder="例如 EPSG:32650"
              className="apple-field h-8 w-full px-2.5 text-[12.5px]"
            />
          </label>

          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragActive(false);
              handleFilesSelected(e.dataTransfer.files);
            }}
            className={`rounded-[12px] border border-dashed p-4 text-center transition-colors ${
              dragActive
                ? "border-[var(--accent)] bg-[var(--accent-tint)]"
                : "border-[var(--sep-strong)] bg-[var(--surface-canvas)] hover:border-[var(--accent)]"
            }`}
          >
            <div className="mx-auto grid size-8 place-items-center rounded-full bg-[var(--surface-paper)] text-[var(--accent)] ring-1 ring-black/[0.06]">
              <FolderOpen size={15} />
            </div>
            <p className="mt-2 text-[12.5px] font-medium text-[var(--label-primary)]">
              拖拽 SHP / GeoJSON / DXF / CSV 至此
            </p>
            <p className="mt-1 text-[11px] leading-relaxed text-[var(--label-secondary)]">
              支持带配套文件的 SHP 或 ZIP。校验通过后替换当前图层。
            </p>
            <div className="mt-3 flex justify-center">
              <AppleButton
                variant="prominent"
                onClick={() => void handlePickNativeLocalFile()}
                disabled={ingesting}
              >
                <Upload size={13} />
                <span>选择本地矢量文件</span>
              </AppleButton>
            </div>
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
              <CheckCircle2 size={14} className="mt-0.5 shrink-0 text-[var(--accent)]" />
              <span className="min-w-0 break-words">{ingestStatusMsg}</span>
            </div>
          )}
        </div>
      </InspectorSection>

      <InspectorSection title="OpenStreetMap 在线抓取">
        <div className="space-y-2.5">
          <p className="text-[12px] leading-relaxed text-[var(--label-secondary)]">
            输入目标城市或片区名称，自动拉取道路中心线、建筑基底与水系边界并转为标准 WGS-84 图层。
          </p>
          <label className="block space-y-1">
            <span className="text-[11.5px] font-medium text-[var(--label-secondary)]">
              城市 / 片区关键词
            </span>
            <input
              type="text"
              value={osmQuery}
              onChange={(e) => setOsmQuery(e.target.value)}
              placeholder="例如：Changchun, China 或 Nanjing Laomendong"
              className="apple-field h-8 w-full px-2.5 text-[12.5px]"
            />
          </label>
          <AppleButton
            variant="tinted"
            className="w-full"
            onClick={handleOsmIngest}
            disabled={ingesting}
            loading={ingesting}
          >
            <Globe size={13} />
            <span>抓取 OSM 路网与建筑入库</span>
          </AppleButton>
        </div>
      </InspectorSection>

      <ChinaGisDownloadPanel />
    </div>
  );
}
