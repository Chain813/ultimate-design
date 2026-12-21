import { Suspense,lazy,useEffect,useRef,useState,type CSSProperties } from "react";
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
  const {
    activeProjectId, activeStudio, activeInspectorTab, sidebarCollapsed, inspectorOpen, introVisible,
    setInspectorOpen, setInspectorPaneMode, navigateToStudio, harnessLaunchRequest,
    regionHydrateJob, cancelRegionAutoHydrate, dismissRegionHydrateBanner,
  } = useStudioStore();
  const tab = activeInspectorTab;
  const mapStudio = isMapStudio(activeStudio);

  useEffect(() => {
    if (!harnessLaunchRequest) return;
    if (!isMapStudio(activeStudio)) {
      navigateToStudio("diagnosis", "targeting");
    }
    if (inspectorOpen) {
      setInspectorOpen(false);
    }
  }, [harnessLaunchRequest, activeStudio, inspectorOpen, navigateToStudio, setInspectorOpen]);
  const targets = { stageTarget, inspectorTarget, tab };
  const style = {
    "--sidebar-space": sidebarCollapsed ? "76px" : "244px",
    "--inspector-width": "min(352px, max(280px, calc(34vw - 20px)))",
    "--inspector-space": inspectorOpen ? "calc(var(--inspector-width) + 20px)" : "64px",
  } as CSSProperties;
  return <div data-studio={activeStudio} className="relative isolate h-full overflow-hidden bg-[var(--surface-canvas)]" style={style} inert={introVisible}>
    <MapStageHost studio={activeStudio} paused={introVisible} eagerActivate={Boolean(harnessLaunchRequest)} sidebarRef={sidebar} inspectorRef={inspector} inspectorControlsRef={mapControls}
      onOpenInspector={() => { setInspectorOpen(true); setInspectorPaneMode("inspector"); }} />
    <UnifiedToolbar />
    {regionHydrateJob && (
      <div
        role="status"
        aria-live="polite"
        data-testid="region-hydrate-banner"
        className="pointer-events-auto absolute left-1/2 top-[74px] z-30 w-[min(440px,calc(100vw-32px))] -translate-x-1/2 rounded-xl border border-[var(--sep-hairline)] bg-[var(--surface-paper)]/95 px-3.5 py-2.5 shadow-lg backdrop-blur-md"
      >
        <div className="flex items-center justify-between gap-2 text-[12px]">
          <div className="flex min-w-0 items-center gap-2">
            {(regionHydrateJob.status === "running" || regionHydrateJob.status === "queued") ? (
              <span className="inline-block h-3.5 w-3.5 shrink-0 animate-spin rounded-full border-2 border-[var(--accent)] border-t-transparent" />
            ) : regionHydrateJob.status === "completed" ? (
              <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-full bg-emerald-500" />
            ) : (
              <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-full bg-amber-500" />
            )}
            <span className="truncate font-semibold text-[var(--label-primary)]">
              {(regionHydrateJob.status === "running" || regionHydrateJob.status === "queued")
                ? `正在下载当地数据 · ${regionHydrateJob.label}`
                : regionHydrateJob.status === "completed"
                ? `当地数据已加载 · ${regionHydrateJob.label}`
                : regionHydrateJob.status === "cancelled"
                ? `已取消下载 · ${regionHydrateJob.label}`
                : `当地数据加载提示 · ${regionHydrateJob.label}`}
            </span>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <span className="tabular-nums text-[11px] font-medium text-[var(--label-secondary)]">
              {Math.round(regionHydrateJob.progress)}%
            </span>
            {(regionHydrateJob.status === "running" || regionHydrateJob.status === "queued") ? (
              <button
                type="button"
                onClick={() => { void cancelRegionAutoHydrate(); }}
                className="rounded px-1.5 py-0.5 text-[11px] text-[var(--label-secondary)] hover:bg-[var(--surface-grouped)] hover:text-[var(--label-primary)]"
              >
                取消
              </button>
            ) : (
              <button
                type="button"
                onClick={dismissRegionHydrateBanner}
                className="rounded px-1.5 py-0.5 text-[11px] text-[var(--label-secondary)] hover:bg-[var(--surface-grouped)] hover:text-[var(--label-primary)]"
              >
                关闭
              </button>
            )}
          </div>
        </div>
        <p className="mt-1 truncate text-[11px] text-[var(--label-secondary)]" title={regionHydrateJob.message}>
          {regionHydrateJob.message}
        </p>
        <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-grouped)]">
          <div
            className={`h-full rounded-full transition-all duration-300 ${
              regionHydrateJob.status === "completed"
                ? "bg-emerald-500"
                : regionHydrateJob.status === "failed"
                ? "bg-amber-500"
                : "bg-[var(--accent)]"
            }`}
            style={{ width: `${Math.max(4, Math.min(100, regionHydrateJob.progress))}%` }}
          />
        </div>
      </div>
    )}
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
