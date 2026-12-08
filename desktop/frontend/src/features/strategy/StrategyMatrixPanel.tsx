import { Plus, Save, Trash2 } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import type { useStrategyStudio } from "./useStrategyStudio";

type Props = Pick<
  ReturnType<typeof useStrategyStudio>,
  | "handleSaveStrategyMatrix"
  | "matrixFeedback"
  | "matrixSaving"
  | "setStrategyMatrix"
  | "strategyMatrix"
>;

export function StrategyMatrixPanel({
  handleSaveStrategyMatrix,
  matrixFeedback,
  matrixSaving,
  setStrategyMatrix,
  strategyMatrix,
}: Props) {
  return (
    <section className="apple-surface-group space-y-3.5 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-[15px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
            问题与策略对应矩阵
          </h3>
          <p className="mt-0.5 text-[12.5px] text-[var(--label-secondary)]">
            直接编辑各项内容或补充新条目，保存后将作为后续空间规划与导则编制的依据。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <AppleButton
            variant="bordered"
            size="sm"
            onClick={() =>
              setStrategyMatrix((prev) => [
                ...prev,
                {
                  id: `sm-${Date.now()}`,
                  problem: "补充现状空间问题",
                  goal: "对应更新目标",
                  strategy: "空间干预与运营策略",
                  indicator: "量化管控指标",
                  stakeholder: "多方协同",
                },
              ])
            }
          >
            <Plus size={13} />
            <span>新增策略行</span>
          </AppleButton>
          <AppleButton
            variant="prominent"
            size="sm"
            loading={matrixSaving}
            onClick={handleSaveStrategyMatrix}
          >
            <Save size={13} />
            <span>保存矩阵</span>
          </AppleButton>
        </div>
      </div>

      {matrixFeedback && (
        <div
          role="status"
          className="rounded-[10px] bg-[var(--status-ok-tint)] px-3 py-2 text-[12px] font-medium text-[var(--status-ok)]"
        >
          {matrixFeedback}
        </div>
      )}

      <div className="overflow-x-auto rounded-[10px] border border-[var(--sep-hairline)]">
        <table className="w-full border-collapse text-left text-[12.5px]">
          <thead>
            <tr className="border-b border-[var(--sep-hairline)] bg-[var(--surface-canvas)] text-[11.5px] text-[var(--label-secondary)]">
              <th className="w-[22%] px-3 py-2.5 font-semibold">现状空间问题</th>
              <th className="w-[18%] px-3 py-2.5 font-semibold">更新目标</th>
              <th className="w-[28%] px-3 py-2.5 font-semibold">空间与运营策略</th>
              <th className="w-[19%] px-3 py-2.5 font-semibold">量化管控指标</th>
              <th className="w-[13%] px-3 py-2.5 font-semibold">实施主体</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--sep-hairline)] bg-[var(--surface-paper)]">
            {strategyMatrix.map((row, idx) => (
              <tr key={row.id} className="hover:bg-[var(--surface-canvas)]/60">
                <td className="p-2">
                  <input
                    type="text"
                    aria-label="现状空间问题"
                    value={row.problem}
                    onChange={(e) => {
                      const val = e.target.value;
                      setStrategyMatrix((prev) =>
                        prev.map((r, i) => (i === idx ? { ...r, problem: val } : r)),
                      );
                    }}
                    className="apple-field h-8 w-full px-2.5 text-[12px]"
                  />
                </td>
                <td className="p-2">
                  <input
                    type="text"
                    aria-label="更新目标"
                    value={row.goal}
                    onChange={(e) => {
                      const val = e.target.value;
                      setStrategyMatrix((prev) =>
                        prev.map((r, i) => (i === idx ? { ...r, goal: val } : r)),
                      );
                    }}
                    className="apple-field h-8 w-full px-2.5 text-[12px]"
                  />
                </td>
                <td className="p-2">
                  <input
                    type="text"
                    aria-label="空间与运营策略"
                    value={row.strategy}
                    onChange={(e) => {
                      const val = e.target.value;
                      setStrategyMatrix((prev) =>
                        prev.map((r, i) => (i === idx ? { ...r, strategy: val } : r)),
                      );
                    }}
                    className="apple-field h-8 w-full px-2.5 text-[12px]"
                  />
                </td>
                <td className="p-2">
                  <input
                    type="text"
                    aria-label="量化管控指标"
                    value={row.indicator}
                    onChange={(e) => {
                      const val = e.target.value;
                      setStrategyMatrix((prev) =>
                        prev.map((r, i) => (i === idx ? { ...r, indicator: val } : r)),
                      );
                    }}
                    className="apple-field h-8 w-full px-2.5 text-[12px] font-medium text-[var(--accent)]"
                  />
                </td>
                <td className="p-2">
                  <div className="flex items-center gap-1">
                    <input
                      type="text"
                      aria-label="实施主体"
                      value={row.stakeholder}
                      onChange={(e) => {
                        const val = e.target.value;
                        setStrategyMatrix((prev) =>
                          prev.map((r, i) => (i === idx ? { ...r, stakeholder: val } : r)),
                        );
                      }}
                      className="apple-field h-8 w-full px-2 text-[12px]"
                    />
                    <button
                      type="button"
                      onClick={() =>
                        setStrategyMatrix((prev) => prev.filter((_, i) => i !== idx))
                      }
                      aria-label="删除该行"
                      title="删除该行"
                      className="grid size-8 shrink-0 place-items-center rounded-lg text-[var(--label-tertiary)] transition-colors hover:bg-[var(--status-err-tint)] hover:text-[var(--status-err)]"
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
