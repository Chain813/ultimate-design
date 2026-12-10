import { ArrowRight, Lock, RotateCcw, Target } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import {
  bcrToPercent,
  bcrToUnitRatio,
  percentPointToUnitRatio,
} from "../../utils/metrics";
import type { StudioSubTab } from "../../types/api";
import type { SurveyWorkspaceModel } from "../site/useSurveyWorkspace";

export function MpiTargetingPanel({ model }: { model: SurveyWorkspaceModel }) {
  const {
    setActiveSubTab,
    fusedPlots,
    lockedTargetPlot,
    storeLoading,
    setSelectedPlotId,
    lockTargetPlot,
    ahpWeights,
    setAhpWeights,
    setPlotOverrides,
    computingMpi,
    radarContainerRef,
    activePlot,
    activeOverride,
    rankedPlots,
    mpiNotice,
    handleLockAndGoWb2,
    handleRestoreDefault,
  } = model;

  const isActiveLocked =
    Boolean(activePlot) &&
    String(lockedTargetPlot?.plot_id) === String(activePlot?.plot_id);

  return (
    <div className="px-3.5 pb-4">
      {mpiNotice && <p role="status" className="mb-3 text-sm text-[var(--label-secondary)]">{mpiNotice}</p>}
      <InspectorSection
        title="AHP 五维权重调校"
        action={
          <button
            type="button"
            onClick={() =>
              setAhpWeights({
                far_gap: 0.25,
                urgency: 0.22,
                poi_vitality: 0.18,
                green_svf: 0.15,
                syntax_access: 0.2,
              })
            }
            className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--accent)] hover:underline"
          >
            <RotateCcw size={11} />
            <span>重置基准</span>
          </button>
        }
      >
        <div className="space-y-2.5">
          {[
            { key: "far_gap", label: "开发潜力缺口" },
            { key: "urgency", label: "更新迫切度" },
            { key: "poi_vitality", label: "商业业态活力" },
            { key: "green_svf", label: "绿视与微气候" },
            { key: "syntax_access", label: "路网可达性" },
          ].map((item) => {
            const k = item.key as keyof typeof ahpWeights;
            const val = ahpWeights[k];
            return (
              <div key={item.key} className="grid grid-cols-12 items-center gap-2">
                <span className="col-span-5 truncate text-[12px] text-[var(--label-primary)]">
                  {item.label}
                </span>
                <input
                  type="range"
                  aria-label={item.label}
                  min={0.05}
                  max={0.6}
                  step={0.01}
                  value={val}
                  onChange={(e) =>
                    setAhpWeights((prev) => ({
                      ...prev,
                      [k]: Number(e.target.value),
                    }))
                  }
                  className="col-span-5 h-1.5 cursor-pointer accent-[var(--accent)]"
                />
                <span className="ud-tabular col-span-2 text-right text-[12px] font-semibold text-[var(--accent)]">
                  {(val * 100).toFixed(0)}%
                </span>
              </div>
            );
          })}

          {activePlot && (
            <div className="mt-3 space-y-2 border-t border-[var(--sep-hairline)] pt-2.5">
              <div className="flex items-center justify-between text-[11px]">
                <span className="truncate font-medium text-[var(--label-secondary)]">
                  {activePlot.name} · 假设仿真干预
                </span>
                {computingMpi && (
                  <span className="text-[var(--accent)]">重算中…</span>
                )}
              </div>
              <div className="grid grid-cols-3 gap-2 ud-tabular">
                <label className="block">
                  <span className="text-[10.5px] text-[var(--label-secondary)]">容积率</span>
                  <input
                    type="number"
                    step="0.1"
                    value={activeOverride.far ?? Number(activePlot.far || 1.8).toFixed(2)}
                    onChange={(e) => {
                      const num = Number(e.target.value);
                      setPlotOverrides((prev) => ({
                        ...prev,
                        [activePlot.plot_id]: {
                          ...(prev[activePlot.plot_id] || {}),
                          far: Number.isFinite(num) ? num : undefined,
                        },
                      }));
                    }}
                    className="apple-field mt-0.5 h-7 w-full px-2 text-[12px]"
                  />
                </label>
                <label className="block">
                  <span className="text-[10.5px] text-[var(--label-secondary)]">密度 BCR</span>
                  <input
                    type="number"
                    step="0.02"
                    value={
                      activeOverride.bcr ??
                      bcrToUnitRatio(activePlot.bcr, 0).toFixed(2)
                    }
                    onChange={(e) => {
                      const num = Number(e.target.value);
                      setPlotOverrides((prev) => ({
                        ...prev,
                        [activePlot.plot_id]: {
                          ...(prev[activePlot.plot_id] || {}),
                          bcr: Number.isFinite(num) ? num : undefined,
                        },
                      }));
                    }}
                    className="apple-field mt-0.5 h-7 w-full px-2 text-[12px]"
                  />
                </label>
                <label className="block">
                  <span className="text-[10.5px] text-[var(--label-secondary)]">绿视 GVI</span>
                  <input
                    type="number"
                    step="0.02"
                    value={
                      activeOverride.gvi ??
                      percentPointToUnitRatio(activePlot.gvi_mean, 0).toFixed(2)
                    }
                    onChange={(e) => {
                      const num = Number(e.target.value);
                      setPlotOverrides((prev) => ({
                        ...prev,
                        [activePlot.plot_id]: {
                          ...(prev[activePlot.plot_id] || {}),
                          gvi: Number.isFinite(num) ? num : undefined,
                        },
                      }));
                    }}
                    className="apple-field mt-0.5 h-7 w-full px-2 text-[12px]"
                  />
                </label>
              </div>
            </div>
          )}
        </div>
      </InspectorSection>

      <InspectorSection
        title="六维诊断雷达"
        action={
          activePlot && (
            <AppleButton
              size="sm"
              variant={isActiveLocked ? "tinted" : "bordered"}
              onClick={() => lockTargetPlot(activePlot)}
            >
              <Lock size={11} />
              <span>{isActiveLocked ? "已锁定" : "锁定靶点"}</span>
            </AppleButton>
          )
        }
      >
        <div className="space-y-2.5">
          <div className="apple-inset-group relative h-52 w-full p-2">
            {storeLoading && fusedPlots.length === 0 && (
              <div className="ud-shimmer absolute inset-2 z-10 rounded-lg bg-[var(--surface-secondary)]" />
            )}
            <div ref={radarContainerRef} className="size-full" />
          </div>

          {activePlot && (
            <AppleButton
              variant="prominent"
              className="w-full"
              onClick={() => handleLockAndGoWb2(activePlot)}
            >
              <Target size={13} />
              <span>锁定靶点并进入下一步</span>
              <ArrowRight size={13} />
            </AppleButton>
          )}
        </div>
      </InspectorSection>

      <InspectorSection
        title="重点地块潜力排序"
        action={
          <span className="ud-tabular text-[11px] text-[var(--label-secondary)]">
            共 {rankedPlots.length} 块
          </span>
        }
      >
        {storeLoading && rankedPlots.length === 0 ? (
          <div className="space-y-2">
            {[0, 1, 2].map((sk) => (
              <div key={sk} className="ud-shimmer h-10 rounded-lg bg-[var(--surface-secondary)]" />
            ))}
          </div>
        ) : rankedPlots.length === 0 ? (
          <div className="apple-inset-group space-y-2.5 p-4 text-center">
            <div className="text-[12.5px] font-semibold text-[var(--label-primary)]">
              当前工程暂无地块融合数据
            </div>
            <p className="text-[11.5px] leading-relaxed text-[var(--label-secondary)]">
              前往「基地建库」导入自定义矢量，或恢复默认示范工程。
            </p>
            <div className="flex justify-center gap-2">
              <AppleButton
                size="sm"
                variant="tinted"
                onClick={() => setActiveSubTab("assets" as StudioSubTab)}
              >
                导入矢量
              </AppleButton>
              <AppleButton size="sm" variant="bordered" onClick={handleRestoreDefault}>
                恢复示范
              </AppleButton>
            </div>
          </div>
        ) : (
          <ul className="max-h-60 divide-y divide-[var(--sep-hairline)] overflow-y-auto rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] ud-tabular">
            {rankedPlots.map((plot, idx) => {
              const isSel = String(plot.plot_id) === String(activePlot?.plot_id);
              const isLocked = String(plot.plot_id) === String(lockedTargetPlot?.plot_id);
              const scoreNum = Number(plot.mpi_score ?? 80);
              return (
                <li
                  key={plot.plot_id}
                  onClick={() => setSelectedPlotId(plot.plot_id)}
                  className={`flex cursor-pointer items-center justify-between gap-2 px-2.5 py-2 transition-colors ${
                    isSel ? "bg-[var(--accent-tint)]" : "hover:bg-[var(--surface-canvas)]"
                  }`}
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <span
                      className={`grid size-5 shrink-0 place-items-center rounded-full text-[10.5px] font-semibold ${
                        idx < 3
                          ? "bg-[var(--accent)] text-white"
                          : "bg-[var(--surface-secondary)] text-[var(--label-secondary)]"
                      }`}
                    >
                      {plot.rank ?? idx + 1}
                    </span>
                    <div className="min-w-0">
                      <div className="truncate text-[12px] font-medium text-[var(--label-primary)]">
                        {plot.name}
                      </div>
                      <div className="text-[10.5px] text-[var(--label-secondary)]">
                        FAR {Number(plot.far || 0).toFixed(2)} · 密度{" "}
                        {bcrToPercent(plot.bcr, 0).toFixed(0)}%
                      </div>
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <div className="text-right">
                      <div className="text-[12px] font-semibold text-[var(--accent)]">
                        {scoreNum.toFixed(1)}
                      </div>
                      <div className="text-[9.5px] text-[var(--label-tertiary)]">MPI</div>
                    </div>
                    <AppleButton
                      size="sm"
                      variant={isLocked ? "tinted" : "bordered"}
                      onClick={(e) => {
                        e.stopPropagation();
                        lockTargetPlot(plot);
                      }}
                    >
                      {isLocked ? "已锁" : "锁定"}
                    </AppleButton>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </InspectorSection>
    </div>
  );
}
