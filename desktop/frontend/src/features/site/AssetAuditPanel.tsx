import { RefreshCw, ShieldCheck } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { useStudioStore } from "../../store/useStudioStore";
import type { SurveyWorkspaceModel } from "../site/useSurveyWorkspace";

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
            检查包括道路等其他图层。矢量检查只核对图形和 WGS84 坐标范围，不确认楼层等属性。未评定不代表通过。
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
        <summary className="cursor-pointer font-medium">查看资料清单</summary>
        {available && assetCatalog.length > 0 ? (
          <ul className="mt-2 divide-y divide-[var(--sep-hairline)]">
            {assetCatalog.map(cat => (
              <li key={cat.id} className="flex items-start justify-between gap-3 py-2">
                <div className="min-w-0">
                  <p className="font-medium">{cat.name}</p>
                  {cat.description && <p className="mt-1 text-[11px] text-[var(--label-secondary)]">{cat.description}</p>}
                </div>
                <div className="shrink-0 text-right text-[11px] text-[var(--label-secondary)]">
                  <p>{cat.label}</p>
                  {cat.amount && <p>{cat.amount}</p>}
                </div>
              </li>
            ))}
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
