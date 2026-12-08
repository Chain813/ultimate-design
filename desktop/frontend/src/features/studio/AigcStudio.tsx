import { ArrowLeft } from "lucide-react";
import { AppleButton } from "../../components/ui";
import { StudioFeatureSlots, type StudioFeatureProps } from "../studioFeature";
import { TargetPlotContext } from "../TargetPlotContext";
import { useVisualStudio } from "./useVisualStudio";
import { DetailInspectorPanel } from "./DetailInspectorPanel";
import { BeforeAfterSwipe } from "./BeforeAfterSwipe";
import { AigcInspectorPanel } from "./AigcInspectorPanel";
import { AigcCanvas } from "./AigcCanvas";

export function AigcStudio({ tab, stageTarget, inspectorTarget }: StudioFeatureProps) {
  const state = useVisualStudio();
  const { navigateToStage } = state;
  const isDetail = tab === "detail";

  const stage = isDetail ? (
    <div className="min-h-full space-y-4 p-4 text-[var(--label-primary)] md:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <TargetPlotContext />
        <AppleButton
          variant="secondary"
          size="sm"
          onClick={() => navigateToStage("15")}
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          <span>返回 AI 生图</span>
        </AppleButton>
      </div>
      <BeforeAfterSwipe {...state} />
      {!inspectorTarget && <DetailInspectorPanel {...state} />}
    </div>
  ) : (
    <div className="flex h-full flex-col overflow-hidden text-[var(--label-primary)]">
      <AigcCanvas {...state} />
    </div>
  );

  const inspector = isDetail ? (
    <DetailInspectorPanel {...state} />
  ) : (
    <AigcInspectorPanel {...state} />
  );

  return (
    <StudioFeatureSlots
      stage={stage}
      inspector={inspectorTarget ? inspector : null}
      stageTarget={stageTarget}
      inspectorTarget={inspectorTarget}
    />
  );
}

export const VisualStudio = AigcStudio;
export default AigcStudio;
