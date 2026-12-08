import { AssetAuditPanel } from "./AssetAuditPanel";
import { DocsStreetviewPanel } from "./DocsStreetviewPanel";
import { SiteIntakePanel } from "./SiteIntakePanel";
import type { SurveyWorkspaceModel } from "./useSurveyWorkspace";

export function SiteStudio({ tab, model }: { tab: string; model: SurveyWorkspaceModel }) {
  if (tab === "audit") return <AssetAuditPanel model={model} />;
  if (tab === "documents") return <DocsStreetviewPanel model={model} />;
  return <SiteIntakePanel model={model} />;
}
