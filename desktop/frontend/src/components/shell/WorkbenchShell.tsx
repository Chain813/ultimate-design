import { Suspense,lazy,useRef,useState,type CSSProperties } from "react";
import { isMapStudio } from "../../store/studioRegistry";
import { useStudioStore } from "../../store/useStudioStore";
import { InlineSkeleton } from "../ui/EmptyState";
import { GuideHubSheet } from "../guide/GuideHubSheet";
import { InteractiveTourOverlay } from "../guide/InteractiveTourOverlay";
import { CommandPalette } from "./CommandPalette";
import { CopilotPane } from "./CopilotPane";
import { FloatingSidebar } from "./FloatingSidebar";
import { InspectorDrawer } from "./InspectorDrawer";
import { MapStageHost } from "./MapStageHost";
import { SettingsSheet } from "./SettingsSheet";
import { ContextTools, UnifiedToolbar } from "./UnifiedToolbar";
import { UrbanDrawRechargeModal } from "./UrbanDrawRechargeModal";

const Overview = lazy(() => import("../../features/overview/OverviewStudio"));
const Survey = lazy(() => import("../../features/site/SurveyWorkspace").then(({ SurveyWorkspace }) => ({ default: SurveyWorkspace })));
const Strategy = lazy(() => import("../../features/strategy/StrategyStudio").then(({ StrategyStudio }) => ({ default: StrategyStudio })));
const Masterplan = lazy(() => import("../../features/masterplan/MasterplanStudio").then(({ MasterPlanStudio }) => ({ default: MasterPlanStudio })));
const Systems = lazy(() => import("../../features/masterplan/FourSystemsPanel").then(({ FourSystemsPanel }) => ({ default: FourSystemsPanel })));
const Visual = lazy(() => import("../../features/studio/VisualStudio").then(({ VisualStudio }) => ({ default: VisualStudio })));
const Delivery = lazy(() => import("../../features/delivery/DeliveryStudio"));
const NanoBanana = lazy(() => import("../../features/nanoBanana/NanoBananaStudio"));

export function WorkbenchShell({ commandOpen, onToggleCommand, onCloseCommand }:
  { commandOpen: boolean; onToggleCommand: () => void; onCloseCommand: () => void }) {
  const [stageTarget, setStageTarget] = useState<HTMLElement | null>(null);
  const [inspectorTarget, setInspectorTarget] = useState<HTMLElement | null>(null);
  const sidebar = useRef<HTMLElement>(null);
  const inspector = useRef<HTMLElement>(null);
  const mapControls = useRef<HTMLDivElement>(null);
  const { activeProjectId, activeStudio, activeInspectorTab, sidebarCollapsed, inspectorOpen, introVisible, setInspectorOpen, setInspectorPaneMode } = useStudioStore();
  const tab = activeInspectorTab;
  const mapStudio = isMapStudio(activeStudio);
  const targets = { stageTarget, inspectorTarget, tab };
  const style = {
    "--sidebar-space": sidebarCollapsed ? "76px" : "244px",
    "--inspector-width": "min(352px, max(280px, calc(34vw - 20px)))",
    "--inspector-space": inspectorOpen ? "calc(var(--inspector-width) + 20px)" : "64px",
  } as CSSProperties;
  return <div data-studio={activeStudio} className="relative isolate h-full overflow-hidden bg-[var(--surface-canvas)]" style={style} inert={introVisible}>
    <MapStageHost studio={activeStudio} paused={introVisible} sidebarRef={sidebar} inspectorRef={inspector} inspectorControlsRef={mapControls}
      onOpenInspector={() => { setInspectorOpen(true); setInspectorPaneMode("inspector"); }} />
    <UnifiedToolbar />
    <FloatingSidebar sidebarRef={sidebar} onCommand={onToggleCommand} />
    <ContextTools toolsRef={inspector} />
    <InspectorDrawer setFeatureTarget={setInspectorTarget}
      mapSlot={<div ref={mapControls} hidden={!mapStudio || (activeStudio === "diagnosis" && tab !== "massing")} />} />
    <main aria-label="工作室画布" data-tour="studio-stage"
      className={`absolute bottom-2.5 top-[68px] left-[var(--sidebar-space)] right-[var(--inspector-space)] ${mapStudio ? "pointer-events-none" : "border border-[var(--sep-hairline)] bg-[var(--surface-paper)]"} rounded-[var(--radius-chrome)]`}>
      <div ref={setStageTarget} data-studio-content
        className={mapStudio
          ? "pointer-events-auto absolute inset-x-0 bottom-16 max-h-[42%] overflow-auto rounded-lg bg-[var(--surface-paper)] empty:hidden"
          : "h-full overflow-auto"} />
      <Suspense fallback={<InlineSkeleton />}>
        {activeStudio === "overview" && <Overview {...targets} />}
        {(activeStudio === "site" || activeStudio === "diagnosis") && <Survey studio={activeStudio} tab={tab} inspectorTarget={inspectorTarget} />}
        {activeStudio === "strategy" && <Strategy {...targets} />}
        {activeStudio === "masterplan" && <Masterplan {...targets} />}
        {activeStudio === "masterplan" && tab === "systems" && <Systems {...targets} />}
        {activeStudio === "studio" && <Visual {...targets} />}
        {activeStudio === "delivery" && <Delivery {...targets} />}
        {activeStudio === "nano-banana" && <NanoBanana {...targets} />}
      </Suspense>
    </main>
    {/* Keep the conversation mounted while folded; never carry it between projects. */}
    <CopilotPane key={activeProjectId} />
    <CommandPalette open={commandOpen} onClose={onCloseCommand} />
    <SettingsSheet />
    <UrbanDrawRechargeModal />
    <GuideHubSheet />
    <InteractiveTourOverlay />
  </div>;
}
