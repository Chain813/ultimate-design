import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Layers, Sparkles } from "lucide-react";
import { AppleButton } from "../../components/ui";
import { apiGet } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import { StudioFeatureSlots, type StudioFeatureProps } from "../studioFeature";
import { TargetPlotContext } from "../TargetPlotContext";
import { NanoBananaStudio } from "../nanoBanana/NanoBananaStudio";
import { useVisualStudio } from "./useVisualStudio";
import { DetailInspectorPanel } from "./DetailInspectorPanel";
import { BeforeAfterSwipe } from "./BeforeAfterSwipe";
import { AigcInspectorPanel } from "./AigcInspectorPanel";
import { AigcCanvas } from "./AigcCanvas";
import { WhiteModelPickerModal } from "./WhiteModelPickerModal";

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

function LocalSdStageView({
  stageTarget,
  inspectorTarget,
  onReturnToUnified,
}: Pick<StudioFeatureProps, "stageTarget" | "inspectorTarget"> & {
  onReturnToUnified: () => void;
}) {
  const state = useVisualStudio(true);

  const stage = (
    <div className="flex h-full flex-col overflow-hidden text-[var(--label-primary)]">
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--sep-hairline)] px-3.5 py-1.5">
        <span className="text-[11.5px] font-medium text-[var(--label-secondary)]">
          本地 SD 工坊
        </span>
        <AppleButton
          variant="secondary"
          size="sm"
          className="shrink-0 whitespace-nowrap"
          onClick={onReturnToUnified}
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          <span>返回统一画室</span>
        </AppleButton>
      </div>
      <div className="min-h-0 flex-1 overflow-hidden">
        <AigcCanvas {...state} />
      </div>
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

  const inspector = <AigcInspectorPanel {...state} />;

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
  const activeProjectId = useStudioStore((s) => s.activeProjectId);
  const settingsOpen = useStudioStore((s) => s.settingsOpen);
  const [sdOnline, setSdOnline] = useState(false);
  const [showLocalSd, setShowLocalSd] = useState(false);
  const prevSettingsOpenRef = useRef(settingsOpen);
  const isDetail = tab === "detail";

  useEffect(() => {
    if (isDetail) return;
    const justClosedSettings = prevSettingsOpenRef.current && !settingsOpen;
    prevSettingsOpenRef.current = settingsOpen;
    if (settingsOpen && !justClosedSettings) return;
    let cancelled = false;
    apiGet<{ image_provider_status?: { sd_online?: boolean } }>("/api/v1/aigc/stage15/config")
      .then((res) => {
        if (cancelled) return;
        const online = res?.image_provider_status?.sd_online === true;
        setSdOnline(online);
        if (!online) setShowLocalSd(false);
      })
      .catch(() => {
        if (cancelled) return;
        setSdOnline(false);
        setShowLocalSd(false);
      });
    return () => {
      cancelled = true;
    };
  }, [isDetail, activeProjectId, settingsOpen]);

  if (isDetail) {
    return <DetailStageView stageTarget={stageTarget} inspectorTarget={inspectorTarget} />;
  }
  if (sdOnline && showLocalSd) {
    return (
      <LocalSdStageView
        stageTarget={stageTarget}
        inspectorTarget={inspectorTarget}
        onReturnToUnified={() => setShowLocalSd(false)}
      />
    );
  }
  return (
    <NanoBananaStudio
      tab="image"
      stageTarget={stageTarget}
      inspectorTarget={inspectorTarget}
      headerExtra={
        sdOnline ? (
          <AppleButton
            variant="secondary"
            size="sm"
            className="shrink-0 whitespace-nowrap"
            onClick={() => setShowLocalSd(true)}
          >
            <Layers className="h-3.5 w-3.5" />
            <span>切换本地 SD 工坊</span>
          </AppleButton>
        ) : undefined
      }
    />
  );
}

export const VisualStudio = AigcStudio;
export default AigcStudio;
