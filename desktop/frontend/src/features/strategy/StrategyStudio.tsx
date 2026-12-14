import { useState } from "react";
import { ArrowRight, BookOpen } from "lucide-react";
import { AppleButton, InspectorSection } from "../../components/ui";
import { useStudioStore } from "../../store/useStudioStore";
import { StudioFeatureSlots,type StudioFeatureProps } from "../studioFeature";
import { TargetPlotContext } from "../TargetPlotContext";
import { useStrategyStudio } from "./useStrategyStudio";
import { VisionPanel } from "./VisionPanel";
import { NegotiationPanel } from "./NegotiationPanel";
import { StrategyInspector } from "./StrategyInspector";
import { StrategyMatrixPanel } from "./StrategyMatrixPanel";

export function StrategyStudio({ tab, stageTarget, inspectorTarget }: StudioFeatureProps) {
  const state = useStrategyStudio({ tab, stageTarget, inspectorTarget });
  const [inspectedTurnId, setInspectedTurnId] = useState<string | null>(null);
  const inspectCitation = (turnId: string) => {
    const { setInspectorOpen, setInspectorPaneMode } = useStudioStore.getState();
    setInspectedTurnId(turnId);
    setInspectorPaneMode("inspector");
    setInspectorOpen(true);
  };
  const inspectedTurn = state.debateTurns.find((turn) => turn.id === inspectedTurnId);
  const inspector = inspectedTurn ? (
    <div className="px-3.5 pb-4">
      <InspectorSection title="引用规范条文">
        <div className="space-y-3" aria-label="引用法条">
          <button
            type="button"
            className="text-[12px] font-medium text-[var(--accent)] hover:underline"
            onClick={() => setInspectedTurnId(null)}
          >
            ← 返回议题配置
          </button>
          <div className="flex items-center gap-1.5 text-[13px] font-semibold text-[var(--label-primary)]">
            <BookOpen size={15} className="text-[var(--accent)]" aria-hidden="true" />
            <span>{inspectedTurn.speakerTitle} · {inspectedTurn.roleLabel}</span>
          </div>
          <div className="space-y-2">
            {inspectedTurn.citations.map((citation, index) => (
              <article className="apple-inset-group space-y-1 p-2.5 text-[12px]" key={index}>
                <h3 className="font-medium text-[var(--label-primary)]">{citation.source}</h3>
                <p className="text-[11px] text-[var(--label-secondary)]">{citation.clause}</p>
                <p className="leading-[1.55] text-[var(--label-secondary)]">{citation.snippet}</p>
              </article>
            ))}
          </div>
        </div>
      </InspectorSection>
    </div>
  ) : (
    <StrategyInspector {...state} />
  );
  const stage = (
    <div className="min-h-full p-4 md:p-5 space-y-4 text-[var(--label-primary)]">
      <TargetPlotContext />
      {tab === "vision" && (
        <div className="mx-auto max-w-[740px]">
          <VisionPanel {...state} />
        </div>
      )}
      {tab === "negotiation" && (
        <>
          {!inspectorTarget && <StrategyInspector {...state} />}
          <NegotiationPanel
            {...state}
            onInspectCitation={inspectorTarget ? inspectCitation : undefined}
          />
        </>
      )}
      {tab === "matrix" && <StrategyMatrixPanel {...state} />}
    </div>
  );
  const tabGuideInspector = (
    <div aria-label="流程导览" className="px-3.5 pb-4">
      <InspectorSection title={tab === "vision" ? "愿景与对标" : "策略矩阵"}>
        <p className="text-[12px] leading-[1.6] text-[var(--label-secondary)]">
          {tab === "vision"
            ? "先完成片区定位与案例对标，再进入「三方协商」推演政府、居民与开发商共识。"
            : "汇总三方协商收敛出的空间与业态更新策略，保存后即可进入「空间规划」落图。"}
        </p>
        <div className="pt-2">
          {tab === "vision" ? (
            <AppleButton
              variant="tinted"
              size="sm"
              onClick={() => useStudioStore.getState().navigateToStudio("strategy", "negotiation")}
            >
              <span>前往三方协商</span>
              <ArrowRight size={13} />
            </AppleButton>
          ) : (
            <AppleButton
              variant="tinted"
              size="sm"
              onClick={() => useStudioStore.getState().navigateToStudio("masterplan", "landuse")}
            >
              <span>进入空间规划</span>
              <ArrowRight size={13} />
            </AppleButton>
          )}
        </div>
      </InspectorSection>
    </div>
  );
  return (
    <StudioFeatureSlots
      stage={stage}
      inspector={inspectorTarget ? (tab === "negotiation" ? inspector : tabGuideInspector) : null}
      stageTarget={stageTarget}
      inspectorTarget={inspectorTarget}
    />
  );
}

export default StrategyStudio;
