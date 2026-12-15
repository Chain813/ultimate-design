import { ArrowLeft, Sparkles } from "lucide-react";
import { AppleButton } from "../../components/ui";
import { useStudioStore } from "../../store/useStudioStore";
import { StudioFeatureSlots, type StudioFeatureProps } from "../studioFeature";
import { TargetPlotContext } from "../TargetPlotContext";
import { useVisualStudio } from "./useVisualStudio";
import { DetailInspectorPanel } from "./DetailInspectorPanel";
import { BeforeAfterSwipe } from "./BeforeAfterSwipe";
import { AigcInspectorPanel } from "./AigcInspectorPanel";
import { AigcCanvas } from "./AigcCanvas";
import { WhiteModelPickerModal } from "./WhiteModelPickerModal";

export function AigcStudio({ tab, stageTarget, inspectorTarget }: StudioFeatureProps) {
  const state = useVisualStudio(tab !== "detail");
  const { navigateToStage } = state;
  const navigateToStudio = useStudioStore((s) => s.navigateToStudio);
  const isDetail = tab === "detail";
  const projectId = useStudioStore(s => s.activeProjectId);
  const projectName = useStudioStore(s =>
    s.projects?.find(p => (p.project_id || p.id) === projectId)?.name || projectId
  );
  const plotLocked = useStudioStore(s => !!s.lockedTargetPlot);

  const stage = isDetail ? (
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
            onClick={() => navigateToStage("15")}
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>旧版工坊</span>
          </AppleButton>
        </div>
      </div>
      <BeforeAfterSwipe
        {...state}
        key={JSON.stringify([projectId, state.targetPlot.plot_id, state.targetPlot.name, state.beforeImageUrl, state.afterImageUrl])}
        comparisonProject={projectName}
        plotLocked={plotLocked}
      />
      {!inspectorTarget && <DetailInspectorPanel {...state} />}
    </div>
  ) : (
    <div className="flex h-full flex-col overflow-hidden text-[var(--label-primary)]">
      <AigcCanvas {...state} />
      <WhiteModelPickerModal
        open={state.planPickerOpen}
        onClose={() => state.setPlanPickerOpen(false)}
        planContext={state.planContext}
        planContextLoading={state.planContextLoading}
        onReloadPlanContext={() => void state.fetchPlanContext()}
        controlMode={state.picker.controlMode}
        onChangeControlMode={state.setControlMode}
        viewPreset={state.picker.viewPreset}
        onChangeViewPreset={state.setViewPreset}
        baseScopeMode={state.picker.baseScopeMode}
        selectedBasePlotId={state.picker.selectedBasePlotId}
        selectedBasePlotName={state.picker.selectedBasePlotName}
        customBbox={state.picker.customBbox}
        onSelectAllScope={state.handleSelectAllScope}
        onSelectPlotScope={state.handleSelectPlotScope}
        onSelectCustomBbox={state.handleSelectCustomBbox}
        depthPreviewUrl={state.picker.depthPreviewUrl}
        depthPreviewLoading={state.picker.depthPreviewLoading}
        depthPreviewBldgCount={state.picker.depthPreviewBldgCount}
        depthPreviewVisibleCount={state.picker.depthPreviewVisibleCount}
        depthPreviewIntersectingCount={state.picker.depthPreviewIntersectingCount}
        depthPreviewCentroidInsideCount={state.picker.depthPreviewCentroidInsideCount}
        depthPreviewSelectionOutlineNorm={state.picker.depthPreviewSelectionOutlineNorm}
        depthPreviewWidth={state.picker.depthPreviewWidth}
        depthPreviewHeight={state.picker.depthPreviewHeight}
        showRedlineOverlay={state.showRedlineOverlay}
        onToggleRedlineOverlay={state.setShowRedlineOverlay}
        depthPreviewError={state.picker.depthPreviewError}
        activeBaseScopeLabel={state.picker.activeBaseScopeLabel}
        layers={state.pickerLayers}
        onApplyToGeneration={state.handleApplyWhiteModelSelection}
      />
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
