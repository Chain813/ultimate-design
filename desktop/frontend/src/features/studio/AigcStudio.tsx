import { ArrowLeft, Sparkles } from "lucide-react";
import { AppleButton } from "../../components/ui";
import { useStudioStore } from "../../store/useStudioStore";
import { StudioFeatureSlots, type StudioFeatureProps } from "../studioFeature";
import { TargetPlotContext } from "../TargetPlotContext";
import { NanoBananaStudio } from "../nanoBanana/NanoBananaStudio";
import { useVisualStudio } from "./useVisualStudio";
import { DetailInspectorPanel } from "./DetailInspectorPanel";
import { BeforeAfterSwipe } from "./BeforeAfterSwipe";

function DetailStageView({
  stageTarget,
  inspectorTarget,
}: Pick<StudioFeatureProps, "stageTarget" | "inspectorTarget">) {
  const state = useVisualStudio(false);
  const navigateToStudio = useStudioStore((s) => s.navigateToStudio);
  const projectId = useStudioStore((s) => s.activeProjectId);
  const projectName = useStudioStore(
    (s) => s.projects?.find((p) => (p.project_id || p.id) === projectId)?.name || projectId,
  );
  const plotLocked = useStudioStore((s) => !!s.lockedTargetPlot);

  const stage = (
    <div className="min-h-full space-y-4 p-4 text-[var(--label-primary)] md:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <TargetPlotContext />
        <div className="flex items-center gap-2">
          <AppleButton
            variant="prominent"
            size="sm"
            onClick={() => navigateToStudio("nano-banana")}
          >
            <Sparkles className="h-3.5 w-3.5" />
            <span>前往 Nano Banana 画室</span>
          </AppleButton>
          <AppleButton
            variant="secondary"
            size="sm"
            onClick={() => navigateToStudio("studio", "aigc")}
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>AI 生图</span>
          </AppleButton>
        </div>
      </div>
      <BeforeAfterSwipe
        {...state}
        key={JSON.stringify([
          projectId,
          state.targetPlot.plot_id,
          state.targetPlot.name,
          state.beforeImageUrl,
          state.afterImageUrl,
        ])}
        comparisonProject={projectName}
        plotLocked={plotLocked}
      />
      {!inspectorTarget && <DetailInspectorPanel {...state} />}
    </div>
  );

  const inspector = <DetailInspectorPanel {...state} />;

  return (
    <StudioFeatureSlots
      stage={stage}
      inspector={inspectorTarget ? inspector : null}
      stageTarget={stageTarget}
      inspectorTarget={inspectorTarget}
    />
  );
}

export function AigcStudio({ tab, stageTarget, inspectorTarget }: StudioFeatureProps) {
  if (tab === "detail") {
    return <DetailStageView stageTarget={stageTarget} inspectorTarget={inspectorTarget} />;
  }
  return (
    <NanoBananaStudio
      tab="image"
      stageTarget={stageTarget}
      inspectorTarget={inspectorTarget}
    />
  );
}

export const VisualStudio = AigcStudio;
export default AigcStudio;
