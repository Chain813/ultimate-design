import { useEffect, useState } from "react";
import { BookOpen, Download, FileSpreadsheet, RefreshCw, ShieldCheck } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { triggerTemplateDownload } from "../../components/ui/DataAcquisitionGuideSheet";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { apiGet } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import type { SurveyWorkspaceModel } from "../site/useSurveyWorkspace";

interface CatalogGuideMeta {
  summary: string;
  tip: string;
  sampleColumns: string[];
}

function openDataGuide(category?: string) {
  window.dispatchEvent(
    new CustomEvent("ud:open-data-guide", {
      detail: category ? { category } : {},
    }),
  );
}

const TEMPLATE_DOWNLOADS: Array<{
  kind: "poi" | "population_facilities" | "vitality" | "ownership";
  label: string;
}> = [
  { kind: "poi", label: "POI 模板" },
  { kind: "population_facilities", label: "公服人口模板" },
  { kind: "vitality", label: "活力统计模板" },
  { kind: "ownership", label: "权属台账模板" },
];

export function AssetAuditPanel({ model }: { model: SurveyWorkspaceModel }) {
  const {
    assetCatalog,
    additionalLayers,
    catalogError,
    loadingCatalog,
    qualityReports,
    qualitySummary,
    runningQuality,
    loadAssetsCatalogAndStreetview,
    handleRunQualityCheck,
    readyCategoryCount,
  } = model;

  const activeProjectId = useStudioStore((s) => s.activeProjectId);
  const [guideMetaById, setGuideMetaById] = useState<Record<string, CatalogGuideMeta>>({});

  useEffect(() => {
    let cancelled = false;
    apiGet<any>("/api/v1/assets/catalog")
      .then((res) => {
        if (cancelled || !Array.isArray(res?.categories)) return;
        const next: Record<string, CatalogGuideMeta> = {};
        for (const cat of res.categories) {
          if (!cat?.id) continue;
          const tut = cat.tutorial && typeof cat.tutorial === "object" ? cat.tutorial : {};
          next[String(cat.id)] = {
            summary: typeof tut.summary === "string" ? tut.summary : "",
            tip: typeof tut.tip === "string" ? tut.tip : "",
            sampleColumns: Array.isArray(cat.sample_columns)
              ? cat.sample_columns.filter((v: unknown): v is string => typeof v === "string")
              : [],
          };
        }
        setGuideMetaById(next);
      })
      .catch(() => {
        // Non-blocking enrichment; catalog list remains driven by SurveyWorkspaceModel
      });
    return () => {
      cancelled = true;
    };
  }, [activeProjectId, assetCatalog.length]);

  const available = !loadingCatalog && !catalogError;
  const readyExtras = additionalLayers.filter(layer => layer.ready).length;
  const inventory = additionalLayers.length
    ? `已导入 ${readyCategoryCount + readyExtras} 项（资料 ${readyCategoryCount}/${assetCatalog.length}，其他图层 ${readyExtras}/${additionalLayers.length}）`
    : `已导入 ${readyCategoryCount} / ${assetCatalog.length} 类资料`;
  return (
    <div className="px-3.5 pb-4">
      <InspectorSection title="当前工程" action={
        <AppleButton variant="plain" size="sm" onClick={loadAssetsCatalogAndStreetview}
          disabled={loadingCatalog || runningQuality}>
          <RefreshCw size={12} className={loadingCatalog ? "animate-spin" : ""} />
          刷新清单
        </AppleButton>
      }>
        <div className="space-y-3">
          <p className="text-xs font-medium">
            {loadingCatalog ? "正在读取清单…" : catalogError || (assetCatalog.length
              ? inventory
              : "暂无资料清单")}
          </p>
          <p className="text-[11.5px] leading-relaxed text-[var(--label-secondary)]">
            检查包括道路等其他图层。矢量检查核对图形有效性及坐标系（原生支持 WGS-84、CGCS2000、DXF、KML 与中文 Excel）。未评定不代表通过。
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <AppleButton variant="prominent" onClick={handleRunQualityCheck}
              loading={runningQuality} disabled={loadingCatalog}>
              <ShieldCheck size={14} />
              {runningQuality ? "检查中…" : qualitySummary ? "重新检查" : "开始检查"}
            </AppleButton>
            <AppleButton variant="plain" onClick={() => useStudioStore.getState().navigateToStudio("site", "intake")}>
              去导入图层
            </AppleButton>
            <AppleButton variant="tinted" size="sm" onClick={() => openDataGuide("redline")}>
              <BookOpen size={12} aria-hidden="true" />
              查看完整数据获取指南
            </AppleButton>
          </div>

          <div className="apple-inset-group space-y-2 p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-[11.5px] font-semibold text-[var(--label-primary)]">
                <FileSpreadsheet size={13} className="text-[var(--accent)]" aria-hidden="true" />
                标准中文 Excel 模板（.xlsx 一键下载）
              </span>
              <button
                type="button"
                onClick={() => openDataGuide("tabular")}
                className="text-[11px] font-medium text-[var(--accent)] hover:underline"
              >
                填报说明
              </button>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {TEMPLATE_DOWNLOADS.map((tpl) => (
                <AppleButton
                  key={tpl.kind}
                  variant="bordered"
                  size="sm"
                  onClick={() => triggerTemplateDownload(tpl.kind)}
                >
                  <Download size={11} aria-hidden="true" />
                  {tpl.label}
                </AppleButton>
              ))}
            </div>
          </div>

          {qualitySummary && !runningQuality && (
            <p role="status" className="apple-inset-group p-3 text-xs">{qualitySummary.text}</p>
          )}

          {runningQuality && qualityReports.length === 0 ? (
            <div className="space-y-2">
              {[0, 1, 2].map((sk) => (
                <div key={sk} className="ud-shimmer h-16 rounded-[10px] bg-[var(--surface-secondary)]" />
              ))}
            </div>
          ) : qualityReports.length > 0 ? (
            <ul className="space-y-2 ud-tabular">
              {qualityReports.map((rep, idx) => {
                return (
                  <li
                    key={rep.id || idx}
                    className="apple-inset-group space-y-1.5 p-3 text-[12px]"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-[var(--label-primary)]">
                        {rep.name}
                      </span>
                      <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-[var(--label-secondary)]">
                        <span>{rep.label}</span>
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-[var(--label-secondary)]">
                      {rep.crs && <span>{rep.crs}</span>}
                      {rep.count != null && <span>记录 {rep.count.toLocaleString()}</span>}
                      {rep.ratio != null && <span>有效率 {(rep.ratio * 100).toFixed(1)}%</span>}
                    </div>
                    {rep.message && (
                      <p className="border-t border-[var(--sep-hairline)] pt-1.5 text-[11px] text-[var(--label-secondary)]">
                        {rep.message}
                      </p>
                    )}
                  </li>
                );
              })}
            </ul>
          ) : qualitySummary ? null : (
            <p className="rounded-[10px] bg-[var(--surface-canvas)] px-3 py-4 text-center text-[12px] text-[var(--label-secondary)]">
              尚未检查。导入数据后，点击「开始检查」查看结果。
            </p>
          )}
        </div>
      </InspectorSection>

      <details className="border-t border-[var(--sep-hairline)] py-3 text-xs">
        <summary className="cursor-pointer font-medium">查看资料清单与来源指引</summary>
        {available && assetCatalog.length > 0 ? (
          <ul className="mt-2 divide-y divide-[var(--sep-hairline)]">
            {assetCatalog.map(cat => {
              const guide = guideMetaById[cat.id];
              return (
                <li key={cat.id} className="flex items-start justify-between gap-3 py-2">
                  <div className="min-w-0 space-y-1">
                    <p className="font-medium">{cat.name}</p>
                    {cat.description && <p className="text-[11px] text-[var(--label-secondary)]">{cat.description}</p>}
                    {guide?.summary && (
                      <p className="text-[10.5px] text-[var(--accent)]">
                        获取建议：{guide.summary}
                      </p>
                    )}
                    {guide?.sampleColumns && guide.sampleColumns.length > 0 && (
                      <p className="text-[10.5px] text-[var(--label-secondary)]">
                        参考列：{guide.sampleColumns.slice(0, 4).join(" · ")}
                      </p>
                    )}
                  </div>
                  <div className="shrink-0 text-right text-[11px] text-[var(--label-secondary)]">
                    <p>{cat.label}</p>
                    {cat.amount && <p>{cat.amount}</p>}
                  </div>
                </li>
              );
            })}
          </ul>
        ) : <p className="mt-2">{loadingCatalog ? "读取中…" : catalogError || "暂无清单"}</p>}
        {available && additionalLayers.length > 0 && (
          <div className="apple-inset-group mt-2 space-y-1 p-3">
            <p className="font-medium">其他图层 · 已计入导入总数</p>
            {additionalLayers.map(row => <p key={row.id}>{row.name} · {row.amount || row.label}</p>)}
          </div>
        )}
      </details>
    </div>
  );
}
