import { ArrowRight, Loader2, Sparkles } from "lucide-react";
import { AppleButton, InspectorSection } from "../../components/ui";
import type { useVisualStudio } from "./useVisualStudio";

type Props = Pick<
  ReturnType<typeof useVisualStudio>,
  | "activeStage10NodeTopic"
  | "handleStreamStage10Node"
  | "navigateToStage"
  | "setActiveStage10NodeTopic"
  | "setStage10Outputs"
  | "stage10Outputs"
  | "stage10Redlines"
  | "stage10Streaming"
  | "targetPlot"
>;

const DETAIL_TOPICS = [
  {
    key: "重点节点空间设计" as const,
    summary: "门户广场、历史院落与慢行街巷布局",
  },
  {
    key: "全龄人群活动画像" as const,
    summary: "长者、青年与亲子分时段活动需求",
  },
  {
    key: "寒地微气候/特色专项研究" as const,
    summary: "冬季防风林带、日照退台与暖廊策略",
  },
];

export function DetailInspectorPanel({
  activeStage10NodeTopic,
  handleStreamStage10Node,
  navigateToStage,
  setActiveStage10NodeTopic,
  setStage10Outputs,
  stage10Outputs,
  stage10Redlines,
  stage10Streaming,
  targetPlot,
}: Props) {
  return (
    <div className="px-3.5 pb-4">
      <InspectorSection title="地块管控底线">
        <div className="grid grid-cols-2 gap-2 ud-tabular tabular-nums">
          <div className="apple-stat-tile">
            <div className="text-[11px] text-[var(--label-secondary)]">建筑限高</div>
            <div className="mt-0.5 text-[15px] font-semibold text-[var(--label-primary)]">
              {stage10Redlines.height_limit_m == null ? "待核实" : "≤ " + stage10Redlines.height_limit_m + " m"}
            </div>
            <div className="mt-0.5 text-[10.5px] text-[var(--label-tertiary)]">
              沿主街一线严控 ≤ 18m
            </div>
          </div>

          <div className="apple-stat-tile">
            <div className="text-[11px] text-[var(--label-secondary)]">容积率上限</div>
            <div className="mt-0.5 text-[15px] font-semibold text-[var(--accent)]">
              {stage10Redlines.far_limit == null ? "待核实" : "FAR ≤ " + stage10Redlines.far_limit.toFixed(2)}
            </div>
            <div className="mt-0.5 text-[10.5px] text-[var(--label-tertiary)]">
              含公益配建转移奖励
            </div>
          </div>

          <div className="apple-stat-tile">
            <div className="text-[11px] text-[var(--label-secondary)]">绿地率下限</div>
            <div className="mt-0.5 text-[15px] font-semibold text-[var(--label-primary)]">
              {stage10Redlines.green_ratio_min_pct == null ? "待核实" : "≥ " + stage10Redlines.green_ratio_min_pct + "%"}
            </div>
            <div className="mt-0.5 text-[10.5px] text-[var(--label-tertiary)]">
              含立体绿化与雨水花园
            </div>
          </div>

          <div className="apple-stat-tile">
            <div className="text-[11px] text-[var(--label-secondary)]">主街退界</div>
            <div className="mt-0.5 text-[15px] font-semibold text-[var(--label-primary)]">
              {stage10Redlines.setback_main_street_m == null ? "待核实" : "≥ " + stage10Redlines.setback_main_street_m + " m"}
            </div>
            <div className="mt-0.5 text-[10.5px] text-[var(--label-tertiary)]">
              首层贴线率 ≥ 75%
            </div>
          </div>
        </div>

        <div className="apple-inset-group p-3">
          <div className="text-[11px] font-medium text-[var(--label-secondary)]">
            历史风貌紫线要求
          </div>
          <p className="mt-1 text-[12px] leading-[1.55] text-[var(--label-primary)]">
            {stage10Redlines.heritage_purple_line ?? "待补充保护要求"}
          </p>
        </div>
      </InspectorSection>

      <InspectorSection
        title="节点深化专题"
        action={
          stage10Streaming ? (
            <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--accent)]">
              <Loader2 className="h-3 w-3 animate-spin" />
              生成中
            </span>
          ) : (
            <span className="max-w-[140px] truncate text-[11px] text-[var(--label-tertiary)]">
              {targetPlot.name}
            </span>
          )
        }
      >
        <div className="apple-inset-group divide-y divide-[var(--separator)] overflow-hidden">
          {DETAIL_TOPICS.map((topic) => {
            const active = activeStage10NodeTopic === topic.key;
            return (
              <button
                key={topic.key}
                type="button"
                onClick={() => setActiveStage10NodeTopic(topic.key)}
                className={`flex w-full items-center justify-between gap-2 px-3 py-2.5 text-left transition-colors ${
                  active
                    ? "bg-[var(--accent-tint)]"
                    : "hover:bg-[var(--surface-tertiary)]"
                }`}
              >
                <div className="min-w-0">
                  <div
                    className={`truncate text-[12.5px] font-medium ${
                      active ? "text-[var(--accent)]" : "text-[var(--label-primary)]"
                    }`}
                  >
                    {topic.key}
                  </div>
                  <div className="truncate text-[11px] text-[var(--label-secondary)]">
                    {topic.summary}
                  </div>
                </div>
                {active && (
                  <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--accent)]" />
                )}
              </button>
            );
          })}
        </div>

        <AppleButton
          variant="prominent"
          className="w-full"
          disabled={stage10Streaming}
          aria-label={`深化：${activeStage10NodeTopic}`}
          onClick={() => handleStreamStage10Node(activeStage10NodeTopic)}
        >
          {stage10Streaming ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Sparkles className="h-3.5 w-3.5" />
          )}
          <span>生成「{activeStage10NodeTopic}」方案</span>
        </AppleButton>

        <div className="space-y-1.5">
          <label className="block text-[11.5px] font-medium text-[var(--label-secondary)]">
            方案文本（可直接编辑）
          </label>
          <textarea
            value={stage10Outputs[activeStage10NodeTopic] || ""}
            onChange={(e) =>
              setStage10Outputs((prev) => ({
                ...prev,
                [activeStage10NodeTopic]: e.target.value,
              }))
            }
            rows={10}
            className="apple-field w-full leading-[1.6]"
          />
        </div>

        <div className="flex items-center justify-between gap-2 pt-1 text-[11.5px] text-[var(--label-secondary)]">
          <span>文本会自动同步至导则与报告。</span>
          <button
            type="button"
            onClick={() => navigateToStage("15")}
            className="inline-flex shrink-0 items-center gap-1 font-medium text-[var(--accent)] hover:underline"
          >
            <span>AI 生图</span>
            <ArrowRight className="h-3 w-3" />
          </button>
        </div>
      </InspectorSection>
    </div>
  );
}
