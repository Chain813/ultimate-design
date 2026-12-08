import { StudioFeatureSlots,type StudioFeatureProps } from "../studioFeature";
import { useMasterplanStudio } from "./useMasterplanStudio";
import { SpatialStructureReport } from "./SpatialStructureReport";
import { LanduseBalancePanel } from "./LanduseBalancePanel";

export function MasterPlanStudio({ tab, stageTarget, inspectorTarget }: StudioFeatureProps) {
  const state = useMasterplanStudio({ tab, stageTarget, inspectorTarget });
  if (tab !== "landuse") return null;

  return (
    <StudioFeatureSlots
      stage={
        <div className="mx-auto w-full max-w-[740px] p-4">
          <SpatialStructureReport {...state} />
          {!inspectorTarget && <LanduseBalancePanel {...state} />}
        </div>
      }
      inspector={inspectorTarget ? <LanduseBalancePanel {...state} /> : null}
      stageTarget={stageTarget}
      inspectorTarget={inspectorTarget}
    />
  );
}

export { MasterPlanStudio as MasterplanStudio };
export default MasterPlanStudio;
