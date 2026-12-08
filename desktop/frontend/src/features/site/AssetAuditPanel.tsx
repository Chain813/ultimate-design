import { CheckCircle2, RefreshCw, ShieldCheck } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import { StatusDot } from "../../components/ui/MetricRow";
import type { SurveyWorkspaceModel } from "../site/useSurveyWorkspace";

export function AssetAuditPanel({ model }: { model: SurveyWorkspaceModel }) {
  const {
    assetCatalog,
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
                {readyCategoryCount} / {assetCatalog.length} 类已就绪（{pct}%）
              </span>
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-secondary)]">
              <div
                className="h-full rounded-full bg-[var(--accent)] transition-all duration-300"
                style={{ width: `${pct}%` }}
              />
            </div>
          </div>

          <ul className="divide-y divide-[var(--sep-hairline)] rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)]">
            {assetCatalog.map((cat, idx) => {
              const isReady = cat.status === "ready";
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
                        label={isReady ? "已就绪" : "待补充"}
                      />
                      <span className="truncate text-[12.5px] font-medium text-[var(--label-primary)]">
                        {cat.name}
                      </span>
                    </div>
                    <p className="mt-0.5 line-clamp-1 pl-3.5 text-[11px] text-[var(--label-secondary)]">
                      {cat.description || "空间底板与专项调研图层"}
                    </p>
                  </div>
                  <div className="ud-tabular shrink-0 text-right text-[11px] text-[var(--label-secondary)]">
                    <div>{Number(cat.feature_count ?? 0).toLocaleString()} 项</div>
                    <div className="text-[10px] text-[var(--label-tertiary)]">
                      {Number(cat.size_kb ?? 0).toLocaleString()} KB
                    </div>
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
            自动核验 WGS-84 坐标系一致性、几何闭合度与核心字段完整率。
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
            <div className="flex items-start gap-2 rounded-[10px] bg-[var(--status-ok-tint)] px-3 py-2 text-[12px] text-[var(--status-ok)]">
              <CheckCircle2 size={14} className="mt-0.5 shrink-0" />
              <div className="min-w-0">
                <div className="font-semibold">
                  质检结论：{qualitySummary.overall_status} · {qualitySummary.crs}
                </div>
                <div className="mt-0.5 text-[11px] opacity-80 ud-tabular">
                  核验时间：{qualitySummary.checked_at}
                </div>
              </div>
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
                const statusKey =
                  rep.status === "pass" ? "ok" : rep.status === "warn" ? "warn" : "err";
                return (
                  <li
                    key={rep.layer || idx}
                    className="apple-inset-group space-y-1.5 p-3 text-[12px]"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-[var(--label-primary)]">
                        {rep.label || rep.layer}
                      </span>
                      <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-[var(--label-secondary)]">
                        <StatusDot status={statusKey} />
                        <span>{rep.status === "pass" ? "通过" : rep.status}</span>
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-[var(--label-secondary)]">
                      <span>{rep.crs || "EPSG:4326"}</span>
                      <span>要素 {Number(rep.feature_count ?? 0).toLocaleString()}</span>
                      <span>
                        有效率 {((Number(rep.valid_geom_ratio ?? 1) || 1) * 100).toFixed(1)}%
                      </span>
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
          ) : (
            <p className="rounded-[10px] bg-[var(--surface-canvas)] px-3 py-4 text-center text-[12px] text-[var(--label-secondary)]">
              点击上方按钮对当前工程库执行几何与属性质检。
            </p>
          )}
        </div>
      </InspectorSection>
    </div>
  );
}
