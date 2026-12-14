import { RefreshCw, ShieldCheck } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { StatusDot } from "../../components/ui/MetricRow";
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

  const pct = Math.round(
    (readyCategoryCount / Math.max(1, assetCatalog.length)) * 100,
  );

  return (
    <div className="px-3.5 pb-4">
      <InspectorSection
        title="规划资料资产盘点"
        action={
          <AppleButton
            variant="plain"
            size="sm"
            onClick={loadAssetsCatalogAndStreetview}
          >
            <RefreshCw
              size={12}
              className={loadingCatalog ? "animate-spin text-[var(--accent)]" : ""}
            />
            <span>刷新</span>
          </AppleButton>
        }
      >
        <div className="space-y-3">
          <div className="apple-inset-group space-y-2 p-3">
            <div className="flex items-baseline justify-between text-[12px]">
              <span className="text-[var(--label-secondary)]">资料完备度</span>
              <span className="ud-tabular font-semibold text-[var(--label-primary)]">
                {loadingCatalog ? "读取中…" : catalogError || (assetCatalog.length
                  ? [readyCategoryCount, " / ", assetCatalog.length, " 类已挂载（", pct, "%）"].join("")
                  : "暂无清单")}
              </span>
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-secondary)]">
              <div
                className="h-full rounded-full bg-[var(--accent)] transition-all duration-300"
                style={{ width: `${pct}%` }}
              />
            </div>
          </div>

          {additionalLayers.length > 0 && (
            <div className="apple-inset-group p-3 text-[12px]">
              <p className="font-medium">其他 GIS 图层（不计入资料分类）</p>
              <div className="mt-1 grid grid-cols-2 gap-1">
                {additionalLayers.map(x => <span key={x.id}>{x.name} · {x.amount || x.label}</span>)}
              </div>
            </div>
          )}
          <ul className="divide-y divide-[var(--sep-hairline)] rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)]">
            {assetCatalog.map((cat, idx) => {
              const isReady = cat.ready;
              return (
                <li
                  key={cat.id || idx}
                  className={`flex items-start justify-between gap-2.5 px-3 py-2.5 ${
                    loadingCatalog ? "opacity-60" : ""
                  }`}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <StatusDot
                        status={isReady ? "ok" : "idle"}
                        label={cat.label}
                      />
                      <span className="truncate text-[12.5px] font-medium text-[var(--label-primary)]">
                        {cat.name}
                      </span>
                    </div>
                    <p className="mt-0.5 line-clamp-1 pl-3.5 text-[11px] text-[var(--label-secondary)]">
                      {cat.description}
                    </p>
                  </div>
                  <div className="ud-tabular shrink-0 text-right text-[11px] text-[var(--label-secondary)]">
                    <div>{cat.amount}</div>
                    <div className="text-[10px] text-[var(--label-tertiary)]">{cat.label}</div>
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      </InspectorSection>

      <InspectorSection title="空间拓扑与坐标质检">
        <div className="space-y-3">
          <p className="text-[12px] leading-relaxed text-[var(--label-secondary)]">
            检查已挂载矢量图层的几何有效性与 WGS84 坐标范围。未评定不代表通过。
          </p>

          <AppleButton
            variant="prominent"
            className="w-full"
            onClick={handleRunQualityCheck}
            loading={runningQuality}
          >
            <ShieldCheck size={14} />
            <span>{runningQuality ? "正在执行空间拓扑体检…" : "执行全局空间拓扑体检"}</span>
          </AppleButton>

          {qualitySummary && (
            <div role="status" className="apple-inset-group flex items-center gap-2 p-3 text-[12px]">
              <StatusDot status={qualitySummary.tone} />
              <span>质检结论：{qualitySummary.text}</span>
            </div>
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
                        <StatusDot status={rep.tone} />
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
              点击上方按钮对当前工程库执行几何与属性质检。
            </p>
          )}
        </div>
      </InspectorSection>
    </div>
  );
}
