import { Play } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { InspectorSection } from "../../components/ui/InspectorSection";
import type { useStrategyStudio } from "./useStrategyStudio";

type Props = Pick<
  ReturnType<typeof useStrategyStudio>,
  | "debateTopic"
  | "developerWeight"
  | "govWeight"
  | "handleStartStage07Negotiation"
  | "negotiating"
  | "residentWeight"
  | "setDebateTopic"
  | "setDeveloperWeight"
  | "setGovWeight"
  | "setResidentWeight"
  | "totalWeightSum"
>;

export function StrategyInspector({
  debateTopic,
  developerWeight,
  govWeight,
  handleStartStage07Negotiation,
  negotiating,
  residentWeight,
  setDebateTopic,
  setDeveloperWeight,
  setGovWeight,
  setResidentWeight,
  totalWeightSum,
}: Props) {
  const sliders = [
    {
      label: "政府公利权重",
      hint: "风貌保护与公共设施",
      value: govWeight,
      onChange: setGovWeight,
    },
    {
      label: "居民民生权重",
      hint: "适老宜居与社区归属",
      value: residentWeight,
      onChange: setResidentWeight,
    },
    {
      label: "市场收益权重",
      hint: "商业活力与财务平衡",
      value: developerWeight,
      onChange: setDeveloperWeight,
    },
  ];

  return (
    <div className="px-3.5 pb-4">
      <InspectorSection title="三方协商议题">
        <div className="space-y-3">
          <p className="text-[12px] leading-relaxed text-[var(--label-secondary)]">
            设定本轮讨论焦点与三方话语权，模拟政府、居民与实施主体的多轮协商。
          </p>

          <label className="block space-y-1">
            <span className="text-[11.5px] font-medium text-[var(--label-secondary)]">
              核心协商议题
            </span>
            <input
              type="text"
              value={debateTopic}
              onChange={(e) => setDebateTopic(e.target.value)}
              placeholder="输入需要多方平衡的更新议题"
              className="apple-field h-8 w-full px-2.5 text-[12.5px]"
            />
          </label>

          <AppleButton
            variant="prominent"
            className="w-full"
            onClick={handleStartStage07Negotiation}
            loading={negotiating}
          >
            <Play size={13} fill="currentColor" />
            <span>{negotiating ? "正在开展三轮协商…" : "开始三轮多方协商"}</span>
          </AppleButton>
        </div>
      </InspectorSection>

      <InspectorSection title="三方权重分配">
        <div className="space-y-3.5 ud-tabular">
          {sliders.map((item) => {
            const share = Math.round((item.value / Math.max(1, totalWeightSum)) * 100);
            return (
              <div key={item.label} className="space-y-1">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="text-[12.5px] font-medium text-[var(--label-primary)]">
                    {item.label}
                  </span>
                  <span className="text-[12px] font-semibold text-[var(--accent)]">
                    占 {share}%
                  </span>
                </div>
                <input
                  type="range"
                  aria-label={item.label}
                  min={10}
                  max={70}
                  value={item.value}
                  onChange={(e) => item.onChange(Number(e.target.value))}
                  className="h-1.5 w-full cursor-pointer accent-[var(--accent)]"
                />
                <div className="text-[11px] text-[var(--label-tertiary)]">{item.hint}</div>
              </div>
            );
          })}
        </div>
      </InspectorSection>
    </div>
  );
}
