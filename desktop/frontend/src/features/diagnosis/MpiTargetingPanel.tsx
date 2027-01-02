import { ArrowRight, RotateCcw, Target } from "lucide-react";
import { ActionableBlockerCard } from "../../components/ui/ActionableBlockerCard";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import {
  bcrToPercent,
  bcrToUnitRatio,
  parseFiniteMetric,
  percentPointToUnitRatio,
} from "../../utils/metrics";
import type { StudioSubTab } from "../../types/api";
import type { SurveyWorkspaceModel } from "../site/useSurveyWorkspace";

// An empty measurement is not zero. Apply unit conversions only to verified numbers.
function formatMeasurement(raw: unknown, convert = (value: number) => value, digits = 2) {
  const value = typeof raw === "number" || (typeof raw === "string" && raw.trim() !== "")
    ? parseFiniteMetric(raw)
    : null;
  return value === null || value < 0 ? "" : convert(value).toFixed(digits);
}

export function MpiTargetingPanel({ model }: { model: SurveyWorkspaceModel }) {
  const {
    setActiveSubTab,
    fusedPlots,
    lockedTargetPlot,
    storeLoading,
    setSelectedPlotId,
    settingDesign,
    designError,
    ahpWeights,
    setAhpWeights,
    setPlotOverrides,
    computingMpi,
    radarContainerRef,
    radarEvidence,
    activePlot,
    activeOverride,
    rankedPlots,
    mpiNotice,
    handleDesignPlot,
    handleRestoreDefault,
  } = model;

  const isActiveLocked =
    Boolean(activePlot) &&
    String(lockedTargetPlot?.plot_id) === String(activePlot?.plot_id);

  const changeOverride = (key: "far" | "bcr" | "gvi", raw: string) => {
    const id = activePlot?.plot_id;
    if (id == null) return;
    const value = parseFiniteMetric(raw.trim());
    setPlotOverrides((previous) => {
      const next = { ...previous };
      const patch = { ...previous[id] };
      if (value === null) delete patch[key];
      else patch[key] = value;
      if (Object.keys(patch).length) next[id] = patch;
      else delete next[id];
      return next;
    });
  };

  return (
    <div className="px-3.5 pb-4">
      <p className="mb-2 text-xs text-[var(--label-secondary)]">
        初始权重为预设，可调整后比较排名。正式评分只采纳有评分字段的舆情记录。文本推估不参与排名。
      </p>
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
                    placeholder="未测"
                    value={activeOverride.far ?? formatMeasurement(activePlot.far)}
                    onChange={(e) => changeOverride("far", e.target.value)}
                    className="apple-field mt-0.5 h-7 w-full px-2 text-[12px]"
                  />
                </label>
                <label className="block">
                  <span className="text-[10.5px] text-[var(--label-secondary)]">密度 BCR</span>
                  <input
                    type="number"
                    step="0.02"
                    placeholder="未测"
                    value={activeOverride.bcr ?? formatMeasurement(activePlot.bcr, bcrToUnitRatio)}
                    onChange={(e) => changeOverride("bcr", e.target.value)}
                    className="apple-field mt-0.5 h-7 w-full px-2 text-[12px]"
                  />
                </label>
                <label className="block">
                  <span className="text-[10.5px] text-[var(--label-secondary)]">绿视 GVI</span>
                  <input
                    type="number"
                    step="0.02"
                    placeholder="未测"
                    value={activeOverride.gvi ?? formatMeasurement(activePlot.gvi_mean, percentPointToUnitRatio)}
                    onChange={(e) => changeOverride("gvi", e.target.value)}
                    className="apple-field mt-0.5 h-7 w-full px-2 text-[12px]"
                  />
                </label>
              </div>
            </div>
          )}
        </div>
      </InspectorSection>

      <InspectorSection title="六维诊断雷达">
        <div className="mb-2 space-y-1 text-xs" aria-live="polite">
          <p>正在查看：{activePlot ? `${activePlot.name} #${activePlot.plot_id}` : "未选择"}</p>
          <p>当前设计地块：{lockedTargetPlot ? `${lockedTargetPlot.name} #${lockedTargetPlot.plot_id}` : "未指定"}</p>
        </div>
        <div className="space-y-2.5">
          {radarEvidence?.ready ? (
            <div className="apple-inset-group relative h-52 w-full p-2">
              <div ref={radarContainerRef} className="size-full" />
            </div>
          ) : activePlot && (
            <p role="status" className="text-xs text-[var(--label-secondary)]">
              {computingMpi ? "正在核验评分…" : radarEvidence?.simulated
                ? "仿真分项，不代表正式评估。"
                : radarEvidence?.comparable ? "分项不全，暂不绘制雷达。"
                  : "暂无可比的正式 MPI，仅列出已核验的分项。"}
            </p>
          )}
          {activePlot && radarEvidence && (
            <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs" aria-label="地块诊断分项得分">
              {radarEvidence.axes.map(({name, value}) => (
                <div key={name} className="flex flex-wrap justify-between gap-x-1">
                  <dt>{name}</dt>
                  <dd className="ud-tabular">{value === null ? "未计算" : value.toFixed(1)}</dd>
                </div>
              ))}
            </dl>
          )}
          <p className="text-xs text-[var(--label-secondary)]">片区基准：未计算</p>

          {activePlot ? (
            <AppleButton
              variant="prominent"
              className="w-full"
              disabled={settingDesign}
              onClick={() => handleDesignPlot(activePlot)}
            >
              <Target size={13} />
              <span>{isActiveLocked ? "进入博弈共识" : settingDesign ? "正在设置…" : "设为设计地块"}</span>
              {isActiveLocked && <ArrowRight size={13} />}
            </AppleButton>
          ) : (
            <ActionableBlockerCard
              severity="info"
              compact
              message="请在地图或下方列表中选择一个地块；若尚未建立地块，可手绘地块或导入图层。"
              actions={[
                { kind: "open_plot_drawer", label: "手绘规划地块", primary: true },
                { kind: "open_redline_drawer", label: "绘制红线" },
              ]}
            />
          )}
          {designError && !isActiveLocked && (
            <p role="alert" className="text-xs text-rose-700">未能设置设计地块，请检查工程后重试。</p>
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
          <ActionableBlockerCard
            severity="warning"
            compact
            title="当前工程暂无地块融合数据"
            message="可直接在地图上手绘规划地块、导入地块/红线矢量，或一键加载长春示范工程。"
            actions={[
              { kind: "open_plot_drawer", label: "手绘地块", primary: true },
              {
                kind: "import_layer",
                label: "导入地块矢量",
                params: { layer: "plots" },
                onClick: () => setActiveSubTab("assets" as StudioSubTab),
              },
              {
                kind: "load_demo_case",
                label: "恢复示范",
                onClick: () => void handleRestoreDefault(),
              },
            ]}
          />
        ) : (
          <ul className="max-h-60 divide-y divide-[var(--sep-hairline)] overflow-y-auto rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] ud-tabular">
            {rankedPlots.map((plot, idx) => {
              const isSel = String(plot.plot_id) === String(activePlot?.plot_id);
              const isLocked = String(plot.plot_id) === String(lockedTargetPlot?.plot_id);
              const hasScore = Number.isFinite(plot.mpi_score);
              const density = formatMeasurement(plot.bcr, bcrToPercent, 0);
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
                        hasScore && idx < 3
                          ? "bg-[var(--accent)] text-white"
                          : "bg-[var(--surface-secondary)] text-[var(--label-secondary)]"
                      }`}
                    >
                      {hasScore ? plot.rank ?? idx + 1 : "–"}
                    </span>
                    <div className="min-w-0">
                      <div className="truncate text-[12px] font-medium text-[var(--label-primary)]">
                        {plot.name}
                      </div>
                      <div className="text-[10.5px] text-[var(--label-secondary)]">
                        FAR {formatMeasurement(plot.far) || "未测"} · 密度{" "}
                        {density ? `${density}%` : "未测"}
                      </div>
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <div className="text-right">
                      <div className="text-[12px] font-semibold text-[var(--accent)]">
                        {hasScore ? Number(plot.mpi_score).toFixed(1) : "暂无"}
                      </div>
                      <div className="text-[9.5px] text-[var(--label-tertiary)]">MPI</div>
                    </div>
                    <AppleButton
                      size="sm"
                      variant={isLocked ? "tinted" : "bordered"}
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelectedPlotId(plot.plot_id);
                      }}
                    >
                      {isLocked ? "设计地块" : isSel ? "查看中" : "查看"}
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
