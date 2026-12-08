import { MassingParamPanel } from "./MassingParamPanel";
import { MpiTargetingPanel } from "./MpiTargetingPanel";
import { SyntaxPanel } from "./SyntaxPanel";
import type { SurveyWorkspaceModel } from "../site/useSurveyWorkspace";

export function DiagnosisStudio({ tab, model }: { tab: string; model: SurveyWorkspaceModel }) {
  if (tab === "massing") return <MassingParamPanel plot={model.activePlot} />;
  return tab === "syntax" ? <SyntaxPanel model={model} /> : <MpiTargetingPanel model={model} />;
}
