import { Suspense, lazy, useEffect, useRef, useState, type CSSProperties } from "react";
import { BookOpen, CheckCircle2, Database, PanelLeftOpen, PenTool, Sparkles, Upload } from "lucide-react";
import { isMapStudio } from "../../store/studioRegistry";
import { useStudioStore } from "../../store/useStudioStore";
import { executeUiAction } from "../../utils/uiActionBus";
import { DataAcquisitionGuideSheet } from "../ui/DataAcquisitionGuideSheet";
import {
  AUX_HIDE_THRESHOLD,
  AUX_MAX_WIDTH,
  AUX_MIN_WIDTH,
  CENTER_MAP_MAX_RATIO,
  CENTER_MAP_MIN_RATIO,
  SIDEBAR_MAX_WIDTH,
  SIDEBAR_MIN_WIDTH,
  computeResponsiveGridMetrics,
  hydrateLayoutFromDesktopPreferences,
  useLayoutStore,
} from "../../store/layoutStore";
import { InlineSkeleton } from "../ui/EmptyState";
import { GuideHubSheet } from "../guide/GuideHubSheet";
import { InteractiveTourOverlay } from "../guide/InteractiveTourOverlay";
import { AuxDock } from "./AuxDock";
import { CommandPalette } from "./CommandPalette";
import { CopilotPane } from "./CopilotPane";
import { FloatingSidebar } from "./FloatingSidebar";
import { InspectorDrawer } from "./InspectorDrawer";
import { MapStageHost } from "./MapStageHost";
import { ResizableSplitter } from "./ResizableSplitter";
import { SettingsSheet } from "./SettingsSheet";
import { ContextTools, UnifiedToolbar } from "./UnifiedToolbar";
import { UrbanDrawRechargeModal } from "./UrbanDrawRechargeModal";
import { WorkspaceHeader } from "./WorkspaceHeader";
import { WorkspaceTabs } from "./WorkspaceTabs";

const Overview = lazy(() => import("../../features/overview/OverviewStudio"));
const Survey = lazy(() => import("../../features/site/SurveyWorkspace").then(({ SurveyWorkspace }) => ({ default: SurveyWorkspace })));
const Strategy = lazy(() => import("../../features/strategy/StrategyStudio").then(({ StrategyStudio }) => ({ default: StrategyStudio })));
const Masterplan = lazy(() => import("../../features/masterplan/MasterplanStudio").then(({ MasterPlanStudio }) => ({ default: MasterPlanStudio })));
const Systems = lazy(() => import("../../features/masterplan/FourSystemsPanel").then(({ FourSystemsPanel }) => ({ default: FourSystemsPanel })));
const Visual = lazy(() => import("../../features/studio/VisualStudio").then(({ VisualStudio }) => ({ default: VisualStudio })));
const Delivery = lazy(() => import("../../features/delivery/DeliveryStudio"));
const NanoBanana = lazy(() => import("../../features/nanoBanana/NanoBananaStudio"));

export function WorkbenchShell({
  commandOpen,
  onToggleCommand,
  onCloseCommand,
}: {
  commandOpen: boolean;
  onToggleCommand: () => void;
  onCloseCommand: () => void;
}) {
  const [stageTarget, setStageTarget] = useState<HTMLElement | null>(null);
  const [inspectorTarget, setInspectorTarget] = useState<HTMLElement | null>(null);
  const [harnessDockTarget, setHarnessDockTarget] = useState<HTMLElement | null>(null);
  const [dockedHarnessOpen, setDockedHarnessOpen] = useState(false);
  const [closeHarnessNonce, setCloseHarnessNonce] = useState(0);
  const [viewportWidth, setViewportWidth] = useState<number>(() =>
    typeof window !== "undefined" ? window.innerWidth : 1440,
  );
  const sidebar = useRef<HTMLElement>(null);
  const inspector = useRef<HTMLElement>(null);
  const mapControls = useRef<HTMLDivElement>(null);
  const centerSplitRef = useRef<HTMLDivElement>(null);

  const {
    activeProjectId,
    activeStudio,
    activeInspectorTab,
    sidebarCollapsed: legacySidebarCollapsed,
    inspectorOpen,
    setSidebarCollapsed: setLegacySidebarCollapsed,
    setInspectorOpen,
    setInspectorPaneMode,
    navigateToStudio,
    harnessLaunchRequest,
    harnessSuspendedForDraw,
    projectViewport,
    regionHydrateJob,
    cancelRegionAutoHydrate,
    dismissRegionHydrateBanner,
  } = useStudioStore();

  const {
    shellMode,
    preset,
    sidebarCollapsed,
    sidebarWidth,
    centerMapRatio,
    auxOpen,
    auxWidth,
    mainMaximized,
    switchProject,
    setSidebarWidth,
    commitSidebarDrag,
    toggleSidebar,
    setAuxWidth,
    commitAuxDrag,
    setAuxOpen,
    setCenterMapRatio,
    commitCenterMapDrag,
    ensureSplitVisible,
    resetSplit,
  } = useLayoutStore();

  const tab = activeInspectorTab;
  const mapStudio = isMapStudio(activeStudio);

  // Track viewport width for < 1320px narrow-screen degradation.
  useEffect(() => {
    const onResize = () => setViewportWidth(window.innerWidth);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  // Hydrate layout from Electron desktop preferences on first mount when available.
  useEffect(() => {
    void hydrateLayoutFromDesktopPreferences();
  }, []);

  // Keep per-project layout snapshot aligned with active project.
  useEffect(() => {
    if (activeProjectId) {
      switchProject(activeProjectId);
    }
  }, [activeProjectId, switchProject]);

  // Keep legacy sidebarCollapsed boolean synchronized when layoutStore changes directly.
  useEffect(() => {
    if (legacySidebarCollapsed !== sidebarCollapsed) {
      setLegacySidebarCollapsed(sidebarCollapsed);
    }
  }, [sidebarCollapsed, legacySidebarCollapsed, setLegacySidebarCollapsed]);

  const handledHarnessNonceRef = useRef<number | null>(null);

  useEffect(() => {
    if (!harnessLaunchRequest) {
      handledHarnessNonceRef.current = null;
      return;
    }
    if (handledHarnessNonceRef.current === harnessLaunchRequest.nonce) {
      return;
    }
    handledHarnessNonceRef.current = harnessLaunchRequest.nonce;
    if (!isMapStudio(activeStudio)) {
      navigateToStudio("diagnosis", "targeting");
    }
    if (shellMode === "docked") {
      ensureSplitVisible();
    } else if (inspectorOpen) {
      setInspectorOpen(false);
    }
  }, [harnessLaunchRequest, activeStudio, shellMode, inspectorOpen, navigateToStudio, setInspectorOpen, ensureSplitVisible]);

  useEffect(() => {
    if (shellMode === "docked" && dockedHarnessOpen && preset === "map") {
      ensureSplitVisible();
    }
  }, [shellMode, dockedHarnessOpen, preset, ensureSplitVisible]);

  const targets = { stageTarget, inspectorTarget, tab };

  const regionBanner = regionHydrateJob && (
    <div
      role="status"
      aria-live="polite"
      data-testid="region-hydrate-banner"
      className="pointer-events-auto absolute left-1/2 top-[56px] z-30 w-[min(440px,calc(100vw-32px))] -translate-x-1/2 rounded-xl border border-[var(--sep-hairline)] bg-[var(--surface-paper)]/95 px-3.5 py-2.5 shadow-lg backdrop-blur-md"
    >
      <div className="flex items-center justify-between gap-2 text-[12px]">
        <div className="flex min-w-0 items-center gap-2">
          {regionHydrateJob.status === "running" || regionHydrateJob.status === "queued" ? (
            <span className="inline-block h-3.5 w-3.5 shrink-0 animate-spin rounded-full border-2 border-[var(--accent)] border-t-transparent" />
          ) : regionHydrateJob.status === "completed" ? (
            <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-full bg-emerald-500" />
          ) : (
            <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-full bg-amber-500" />
          )}
          <span className="truncate font-semibold text-[var(--label-primary)]">
            {regionHydrateJob.status === "running" || regionHydrateJob.status === "queued"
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
          {regionHydrateJob.status === "running" || regionHydrateJob.status === "queued" ? (
            <button
              type="button"
              onClick={() => {
                void cancelRegionAutoHydrate();
              }}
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
  );

  const studioViews = (
    <Suspense fallback={<InlineSkeleton />}>
      {activeStudio === "overview" && <Overview {...targets} />}
      {(activeStudio === "site" || activeStudio === "diagnosis") && (
        <Survey studio={activeStudio} tab={tab} inspectorTarget={inspectorTarget} />
      )}
      {activeStudio === "strategy" && <Strategy {...targets} />}
      {activeStudio === "masterplan" && <Masterplan {...targets} />}
      {activeStudio === "masterplan" && tab === "systems" && <Systems {...targets} />}
      {activeStudio === "studio" && <Visual {...targets} />}
      {activeStudio === "delivery" && <Delivery {...targets} />}
      {activeStudio === "nano-banana" && <NanoBanana {...targets} />}
    </Suspense>
  );

  const modals = (
    <>
      <CommandPalette open={commandOpen} onClose={onCloseCommand} />
      <SettingsSheet />
      <UrbanDrawRechargeModal />
      <GuideHubSheet />
      <DataAcquisitionGuideSheet />
      <InteractiveTourOverlay />
    </>
  );

  // Classic floating mode (preserved as user toggle with resizable panes).
  if (shellMode === "floating") {
    const floatingStyle = {
      "--sidebar-space": legacySidebarCollapsed ? "76px" : `${sidebarWidth + 20}px`,
      "--inspector-width": `${auxWidth}px`,
      "--inspector-space": inspectorOpen ? "calc(var(--inspector-width) + 20px)" : "64px",
    } as CSSProperties;

    return (
      <div
        data-studio={activeStudio}
        data-shell-mode="floating"
        data-testid="workspace-shell"
        className="relative isolate h-full overflow-hidden bg-[var(--surface-canvas)]"
        style={floatingStyle}
      >
        <MapStageHost
          studio={activeStudio}
          paused={false}
          eagerActivate={Boolean(harnessLaunchRequest)}
          sidebarRef={sidebar}
          inspectorRef={inspector}
          inspectorControlsRef={mapControls}
          onOpenInspector={() => {
            setInspectorOpen(true);
            setInspectorPaneMode("inspector");
          }}
        />
        <UnifiedToolbar />
        {regionBanner}
        <FloatingSidebar sidebarRef={sidebar} onCommand={onToggleCommand} mode="floating" width={sidebarWidth} />
        {!legacySidebarCollapsed && (
          <div className="pointer-events-auto absolute bottom-2.5 top-[68px] z-[25] flex" style={{ left: sidebarWidth + 10 }}>
            <ResizableSplitter
              orientation="vertical"
              testId="sidebar-sash"
              label="调整左侧导航栏宽度"
              value={sidebarWidth}
              min={SIDEBAR_MIN_WIDTH}
              max={SIDEBAR_MAX_WIDTH}
              direction={1}
              onResize={(next) => setSidebarWidth(next)}
              onResizeEnd={(final, start) => commitSidebarDrag(final, start)}
              onReset={() => resetSplit("sidebar")}
            />
          </div>
        )}
        <ContextTools toolsRef={inspector} />
        <InspectorDrawer
          setFeatureTarget={setInspectorTarget}
          mapSlot={<div ref={mapControls} hidden={!mapStudio || (activeStudio === "diagnosis" && tab !== "massing")} />}
        />
        {inspectorOpen && (
          <div className="pointer-events-auto absolute bottom-2.5 top-[68px] z-[25] flex" style={{ right: auxWidth + 10 }}>
            <ResizableSplitter
              orientation="vertical"
              testId="aux-sash"
              label="调整右侧检查器宽度"
              value={auxWidth}
              min={AUX_MIN_WIDTH}
              max={AUX_MAX_WIDTH}
              direction={-1}
              onResize={(next) => setAuxWidth(next)}
              onResizeEnd={(final, start) => {
                commitAuxDrag(final, start);
                if (final < AUX_HIDE_THRESHOLD) setInspectorOpen(false);
              }}
              onReset={() => resetSplit("aux")}
            />
          </div>
        )}
        <main
          aria-label="工作室画布"
          data-tour="studio-stage"
          className={`absolute bottom-2.5 top-[68px] left-[var(--sidebar-space)] right-[var(--inspector-space)] ${
            mapStudio ? "pointer-events-none" : "border border-[var(--sep-hairline)] bg-[var(--surface-paper)]"
          } rounded-[var(--radius-chrome)]`}
        >
          <div
            ref={setStageTarget}
            data-studio-content
            className={
              mapStudio
                ? "pointer-events-auto absolute inset-x-0 bottom-16 max-h-[42%] overflow-auto rounded-lg bg-[var(--surface-paper)] empty:hidden"
                : "h-full overflow-auto"
            }
          />
          {studioViews}
        </main>
        <CopilotPane key={activeProjectId} />
        {modals}
      </div>
    );
  }

  // Default: Antigravity-aligned CSS Grid AppShell (docked mode).
  const metrics = computeResponsiveGridMetrics(viewportWidth, {
    sidebarCollapsed,
    sidebarWidth,
    auxOpen,
    auxWidth,
    mainMaximized,
  });

  const gridStyle = {
    gridTemplateColumns: `${metrics.sidebarCol}px minmax(0, 1fr) ${metrics.auxCol}px`,
    gridTemplateRows: "var(--header-height, 46px) minmax(0, 1fr)",
  } as CSSProperties;

  const showCenterSplit = mapStudio && preset === "balanced";
  const hideMapInToolMode = mapStudio && preset === "tool";
  const hideModuleInMapMode = mapStudio && preset === "map";
  const mapPanePct = showCenterSplit ? Math.round(centerMapRatio * 1000) / 10 : hideMapInToolMode ? 0 : 100;
  const showHarnessDocked = dockedHarnessOpen && mapStudio && !harnessSuspendedForDraw;
  const hasVerifiedRedline =
    projectViewport?.project_id === activeProjectId &&
    projectViewport?.fit_source === "boundary" &&
    Boolean(projectViewport?.fit_revision);
  const showSiteIntakeQuickStart = activeStudio === "site" && tab === "intake" && !showHarnessDocked;

  const handleCenterSplitResize = (nextPx: number) => {
    const containerWidth = centerSplitRef.current?.getBoundingClientRect().width ?? 0;
    if (containerWidth <= 0) return;
    setCenterMapRatio(nextPx / containerWidth);
  };

  const handleCenterSplitEnd = (finalPx: number, startPx: number) => {
    const containerWidth = centerSplitRef.current?.getBoundingClientRect().width ?? 0;
    if (containerWidth <= 0) return;
    commitCenterMapDrag(finalPx / containerWidth, startPx / containerWidth);
  };

  const auxDockContent = (
    <AuxDock
      dockRef={inspector}
      activeProjectId={activeProjectId}
      setInspectorTarget={setInspectorTarget}
      mapSlot={<div ref={mapControls} hidden={!mapStudio || (activeStudio === "diagnosis" && tab !== "massing")} />}
    />
  );

  return (
    <div
      data-studio={activeStudio}
      data-shell-mode="docked"
      data-testid="workspace-shell"
      className="relative isolate grid h-[100dvh] w-full overflow-hidden bg-[var(--surface-canvas)]"
      style={gridStyle}
    >
      {/* Row 1: 46px WorkspaceHeader */}
      <WorkspaceHeader />
      {regionBanner}

      {/* Row 2, Col 1: AppSidebar (0px when collapsed; overlay on ultra-narrow screens) */}
      <div className="relative z-20 flex min-h-0 min-w-0 overflow-visible">
        {metrics.sidebarCol > 0 && (
          <>
            <div className="min-h-0 min-w-0 flex-1 overflow-hidden">
              <FloatingSidebar sidebarRef={sidebar} onCommand={onToggleCommand} mode="docked" />
            </div>
            <ResizableSplitter
              orientation="vertical"
              testId="sidebar-sash"
              label="调整左侧导航栏宽度"
              value={sidebarWidth}
              min={SIDEBAR_MIN_WIDTH}
              max={SIDEBAR_MAX_WIDTH}
              direction={1}
              onResize={(next) => setSidebarWidth(next)}
              onResizeEnd={(final, start) => commitSidebarDrag(final, start)}
              onReset={() => resetSplit("sidebar")}
            />
          </>
        )}
      </div>

      {/* Row 2, Col 2: Primary Workspace (WorkspaceTabs + Map / Module split) */}
      <div
        data-tour="studio-stage"
        className="relative flex min-h-0 min-w-0 flex-col overflow-hidden bg-[var(--surface-paper)]"
      >
        {/* Left-edge keyboard-accessible expand button when sidebar is collapsed */}
        {sidebarCollapsed && !mainMaximized && (
          <button
            type="button"
            data-testid="sidebar-edge-expand"
            aria-label="展开左侧导航栏"
            title="展开左侧导航栏 (Ctrl+\)"
            onClick={toggleSidebar}
            className="absolute left-1.5 top-1.5 z-20 grid size-6 place-items-center rounded border border-[var(--sep-hairline)] bg-[var(--surface-paper)] text-[var(--label-secondary)] shadow-sm opacity-75 hover:opacity-100 hover:text-[var(--label-primary)]"
          >
            <PanelLeftOpen size={13} />
          </button>
        )}

        <WorkspaceTabs
          harnessActive={showHarnessDocked}
          onSelectTab={() => {
            if (dockedHarnessOpen) setCloseHarnessNonce((n) => n + 1);
          }}
        />

        <div ref={centerSplitRef} className="relative flex min-h-0 flex-1 overflow-hidden">
          {/* Map Pane — always stays in the same tree position so MapLibre never rebuilds */}
          <div
            className={
              "relative min-h-0 min-w-0 overflow-hidden " +
              (!mapStudio || hideMapInToolMode ? "hidden" : showCenterSplit ? "shrink-0" : "flex-1")
            }
            style={showCenterSplit ? { width: `${mapPanePct}%` } : undefined}
          >
            <MapStageHost
              studio={activeStudio}
              paused={hideMapInToolMode}
              eagerActivate={Boolean(harnessLaunchRequest)}
              docked
              harnessDockTarget={harnessDockTarget}
              closeHarnessNonce={closeHarnessNonce}
              onHarnessOpenChange={setDockedHarnessOpen}
              sidebarRef={sidebar}
              inspectorRef={inspector}
              inspectorControlsRef={mapControls}
              onOpenInspector={() => {
                setInspectorOpen(true);
                setInspectorPaneMode("inspector");
              }}
            />
          </div>

          {/* Center ResizableSplitter (only when map + module are split side-by-side) */}
          {showCenterSplit && (
            <ResizableSplitter
              orientation="vertical"
              testId="center-sash"
              label="调整地图与模块分栏比例"
              value={(centerSplitRef.current?.getBoundingClientRect().width ?? 1000) * centerMapRatio}
              min={(centerSplitRef.current?.getBoundingClientRect().width ?? 1000) * CENTER_MAP_MIN_RATIO}
              max={(centerSplitRef.current?.getBoundingClientRect().width ?? 1000) * CENTER_MAP_MAX_RATIO}
              direction={1}
              onResize={handleCenterSplitResize}
              onResizeEnd={handleCenterSplitEnd}
              onReset={() => resetSplit("center")}
            />
          )}

          {/* Studio Module / Tool Canvas (hosts docked HarnessPanel when active) */}
          <main
            aria-label="工作室画布"
            className={
              "relative min-h-0 min-w-0 flex-1 bg-[var(--surface-paper)] " +
              (hideModuleInMapMode ? "hidden " : "") +
              (showHarnessDocked ? "flex flex-col overflow-hidden" : "overflow-auto")
            }
          >
            <div
              ref={setHarnessDockTarget}
              data-testid="harness-dock-host"
              className={showHarnessDocked ? "flex h-full min-h-0 w-full flex-col" : "hidden"}
            />
            <div
              ref={setStageTarget}
              data-studio-content
              className={showHarnessDocked ? "hidden" : "min-h-full w-full empty:hidden"}
            />
            {showSiteIntakeQuickStart && (
              <section
                data-testid="site-intake-quickstart"
                aria-label="研究红线与底图快速起步"
                className="mx-auto flex w-full max-w-[640px] flex-col gap-4 px-5 pb-28 pt-5"
              >
                <div className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--sep-hairline)] pb-3">
                  <div>
                    <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
                      基地红线与现状底图快速起步
                    </h2>
                    <p className="mt-1 text-[12px] leading-relaxed text-[var(--label-secondary)]">
                      划定或导入研究红线后，即可一键拉取周边路网与 3D 建筑，解锁空间句法、MPI 评分、AI 方案推演与成果导出。
                    </p>
                  </div>
                  <span
                    className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-medium ${
                      hasVerifiedRedline
                        ? "bg-[var(--status-ok-tint)] text-[var(--status-ok)]"
                        : "bg-[var(--status-warn-tint)] text-[var(--status-warn)]"
                    }`}
                  >
                    <CheckCircle2 size={12} />
                    <span>{hasVerifiedRedline ? "已核实研究红线" : "待划定研究红线"}</span>
                  </span>
                </div>

                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                  <button
                    type="button"
                    onClick={() => executeUiAction({ kind: "open_redline_drawer", label: "地图直接画红线" })}
                    className="group flex flex-col items-start gap-1.5 rounded-[var(--radius-card)] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-3.5 text-left transition-colors hover:border-[var(--accent)]/40 hover:bg-[var(--surface-paper)]"
                  >
                    <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--accent)]">
                      <PenTool size={14} />
                      <span>① 地图直接画红线</span>
                    </span>
                    <span className="text-[11.5px] leading-relaxed text-[var(--label-secondary)]">
                      自动切换 2D 正俯视，在左侧地图点选 ≥3 个角点即可保存项目研究红线。
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={() =>
                      executeUiAction({ kind: "import_layer", label: "导入红线文件", params: { layer: "boundary" } })
                    }
                    className="group flex flex-col items-start gap-1.5 rounded-[var(--radius-card)] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-3.5 text-left transition-colors hover:border-[var(--accent)]/40 hover:bg-[var(--surface-paper)]"
                  >
                    <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--label-primary)] group-hover:text-[var(--accent)]">
                      <Upload size={14} />
                      <span>② 拖入 / 导入红线文件</span>
                    </span>
                    <span className="text-[11.5px] leading-relaxed text-[var(--label-secondary)]">
                      支持 SHP.zip、AutoCAD DXF、奥维 KML/KMZ、GeoJSON 及 CGCS2000 自动重投影。
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={() => executeUiAction({ kind: "fetch_base_data", label: "自动拉取周边底图" })}
                    className="group flex flex-col items-start gap-1.5 rounded-[var(--radius-card)] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-3.5 text-left transition-colors hover:border-[var(--accent)]/40 hover:bg-[var(--surface-paper)]"
                  >
                    <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--label-primary)] group-hover:text-[var(--accent)]">
                      <Database size={14} />
                      <span>③ 按地名/区划一键拉底图</span>
                    </span>
                    <span className="text-[11.5px] leading-relaxed text-[var(--label-secondary)]">
                      接入内置 34 省 OSM 路网、GlobalBuildingAtlas 3D 建筑与区域红线裁切工具。
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={() => executeUiAction({ kind: "open_data_guide", label: "打开规划数据获取指南" })}
                    className="group flex flex-col items-start gap-1.5 rounded-[var(--radius-card)] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-3.5 text-left transition-colors hover:border-[var(--accent)]/40 hover:bg-[var(--surface-paper)]"
                  >
                    <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--label-primary)] group-hover:text-[var(--accent)]">
                      <BookOpen size={14} />
                      <span>④ 打开规划数据获取指南</span>
                    </span>
                    <span className="text-[11.5px] leading-relaxed text-[var(--label-secondary)]">
                      零代码获取 CAD 红线、DEM 地形、POI/活力中文 Excel 模板与控规 PDF 解析。
                    </span>
                  </button>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-card)] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-3.5 py-2.5 text-[12px]">
                  <span className="text-[var(--label-secondary)]">
                    想先快速体验完整流程？可一键切换至内置全要素示范库。
                  </span>
                  <button
                    type="button"
                    onClick={() => executeUiAction({ kind: "load_demo_case", label: "加载长春示范案例" })}
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-[var(--accent)] px-3 py-1 text-[11.5px] font-medium text-white hover:bg-[var(--accent-hover)]"
                  >
                    <Sparkles size={12} />
                    <span>10 秒体验长春示范库</span>
                  </button>
                </div>
              </section>
            )}
            <div className={showHarnessDocked ? "hidden" : "contents"}>{studioViews}</div>
          </main>
        </div>
      </div>

      {/* Row 2, Col 3: Docked AuxDock + sash */}
      <div className="relative z-20 flex min-h-0 min-w-0 overflow-visible">
        {metrics.auxCol > 0 && (
          <>
            <ResizableSplitter
              orientation="vertical"
              testId="aux-sash"
              label="调整右侧辅助栏宽度"
              value={metrics.effectiveAuxWidth}
              min={AUX_MIN_WIDTH}
              max={AUX_MAX_WIDTH}
              direction={-1}
              onResize={(next) => setAuxWidth(next)}
              onResizeEnd={(final, start) => commitAuxDrag(final, start)}
              onReset={() => resetSplit("aux")}
            />
            <div className="min-h-0 min-w-0 flex-1 overflow-hidden">{auxDockContent}</div>
          </>
        )}
      </div>

      {/* Narrow-viewport (< 1320px) overlay AuxDock so center workspace stays >= 480px */}
      {metrics.auxOverlay && (
        <div className="fixed inset-0 top-[46px] z-40 flex justify-end bg-black/15">
          <button
            type="button"
            aria-label="关闭右侧辅助栏遮罩"
            className="flex-1 cursor-default"
            onClick={() => setAuxOpen(false)}
          />
          <div style={{ width: metrics.effectiveAuxWidth }} className="h-full max-w-[92vw] shadow-2xl">
            {auxDockContent}
          </div>
        </div>
      )}

      {/* Narrow-viewport overlay Sidebar */}
      {metrics.sidebarOverlay && (
        <div className="fixed inset-0 top-[46px] z-40 flex bg-black/15">
          <div style={{ width: sidebarWidth }} className="h-full max-w-[82vw] shadow-2xl">
            <FloatingSidebar sidebarRef={sidebar} onCommand={onToggleCommand} mode="docked" />
          </div>
          <button
            type="button"
            aria-label="关闭侧栏遮罩"
            className="flex-1 cursor-default"
            onClick={toggleSidebar}
          />
        </div>
      )}

      {modals}
    </div>
  );
}
