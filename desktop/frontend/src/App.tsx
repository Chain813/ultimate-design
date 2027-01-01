import { Suspense, lazy, useEffect, useRef, useState } from "react";
import { AutoUpdateBanner } from "./components/shell/AutoUpdateBanner";
import { updateMonitor } from "./store/updateState";
import { WorkbenchShell } from "./components/shell/WorkbenchShell";
import { ensureRuntimeInitialized, openDatavPopout } from "./services/apiClient";
import { resolveStudioHash, STUDIOS } from "./store/studioRegistry";
import { useLayoutStore } from "./store/layoutStore";
import { useStudioStore } from "./store/useStudioStore";
import type { StudioDestination } from "./store/studioRegistry";

const DatavPopoutView = lazy(() => import("./views/DatavPopoutView"));

const isTyping = (target: EventTarget | null) => target instanceof HTMLElement &&
  Boolean(target.closest("input:not([data-ud-command-input]), textarea, select, [contenteditable='true']"));

function toggleSidebarUnified() {
  const layout = useLayoutStore.getState();
  const studio = useStudioStore.getState();
  if (layout.shellMode === "docked") {
    layout.toggleSidebar();
    studio.setSidebarCollapsed(useLayoutStore.getState().sidebarCollapsed);
  } else {
    studio.setSidebarCollapsed(!studio.sidebarCollapsed);
  }
}

function toggleInspectorUnified() {
  const layout = useLayoutStore.getState();
  const studio = useStudioStore.getState();
  if (layout.shellMode === "docked") {
    if (layout.auxOpen && layout.activeAuxTabId === "inspector" && !layout.mainMaximized) {
      layout.setAuxOpen(false);
    } else {
      layout.setActiveAuxTab("inspector");
    }
  } else {
    studio.setInspectorOpen(!studio.inspectorOpen);
  }
}

function toggleCopilotUnified() {
  const layout = useLayoutStore.getState();
  const studio = useStudioStore.getState();
  if (layout.shellMode === "docked") {
    if (layout.auxOpen && layout.activeAuxTabId === "copilot" && !layout.mainMaximized) {
      layout.setAuxOpen(false);
    } else {
      layout.setActiveAuxTab("copilot");
    }
  } else {
    studio.setCopilotOpen(!studio.copilotOpen);
  }
}

export function App() {
  const [commandOpen, setCommandOpen] = useState(false);
  const [inPopout, setInPopout] = useState(() => resolveStudioHash(window.location.hash)?.studio === "datav-popout");
  const studio = useStudioStore((state) => state.activeStudio);
  const [backendReady, setBackendReady] = useState(() => !window.udDesktop?.whenBackendReady);
  const previous = useRef<StudioDestination>({ studio: "overview" });

  useEffect(() => {
    const store = useStudioStore.getState();
    const applyHash = () => {
      const hash = window.location.hash;
      const destination = resolveStudioHash(hash);
      setInPopout(destination?.studio === "datav-popout");
      if (destination) store.navigateToStudio(destination.studio, destination.tab);
      if (hash.includes("openSettings=1")) store.setSettingsOpen(true);
    };
    applyHash();
    window.addEventListener("hashchange", applyHash);
    const unsubscribeMenu = window.udDesktop?.onMenuCommand?.((event) => {
      const state = useStudioStore.getState();
      if (event.command === "navigate" && event.route) {
        const found = resolveStudioHash("#/" + event.route + (event.subTab ? "/" + event.subTab : ""));
        if (found) state.navigateToStudio(found.studio, found.tab);
      } else if (event.command === "toggle-command") {
        setCommandOpen((open) => !open);
      } else if (event.command === "toggle-sidebar") {
        toggleSidebarUnified();
      } else if (event.command === "toggle-inspector") {
        toggleInspectorUnified();
      } else if (event.command === "toggle-copilot") {
        toggleCopilotUnified();
      } else if (event.command === "open-settings") {
        state.setSettingsOpen(true);
      }
    });
    return () => {
      window.removeEventListener("hashchange", applyHash);
      unsubscribeMenu?.();
    };
  }, []);

  // The intro runs entirely from local files while the desktop backend starts.
  useEffect(() => {
    let cancelled = false;
    const initialize = async () => {
      const desktop = window.udDesktop;
      if (desktop?.whenBackendReady && !(await desktop.whenBackendReady().catch(() => false))) {
        if (!cancelled && !inPopout) void updateMonitor.confirmBoot(false);
        return;
      }
      if (cancelled) return;
      setBackendReady(true);
      await ensureRuntimeInitialized();
      if (!cancelled && !inPopout) void updateMonitor.confirmBoot();
    };
    void initialize();
    return () => { cancelled = true; };
  }, []);

  // Initialize spatial telemetry & background job polling once backend is ready.
  useEffect(() => {
    if (!backendReady || inPopout) return;
    const store = useStudioStore.getState();
    let cancelled = false;
    void ensureRuntimeInitialized().then(() => {
      if (cancelled) return;
      return Promise.allSettled([
        store.refreshSystemHud(),
        store.refreshUrbanDrawState(),
        store.refreshFusedPlots(),
        store.refreshJobs(),
      ]);
    });
    const poll = window.setInterval(() => void store.refreshJobs(), 3500);
    return () => {
      cancelled = true;
      window.clearInterval(poll);
    };
  }, [backendReady, inPopout]);

  useEffect(() => {
    const state = useStudioStore.getState();
    if (studio !== "datav-popout") {
      previous.current = { studio, tab: state.activeInspectorTab };
    } else if (!inPopout) {
      void openDatavPopout(state.activeProjectId);
      state.navigateToStudio(previous.current.studio, previous.current.tab);
    }
  }, [studio, inPopout]);

  useEffect(() => {
    const toggleCommand = () => setCommandOpen((open) => !open);
    const onKeyDown = (event: KeyboardEvent) => {
      const state = useStudioStore.getState();
      if (event.defaultPrevented || inPopout) return;
      if (event.key === "Escape") {
        if (state.tourActive) state.finishTour(true);
        else if (state.urbanDrawRechargeOpen) state.closeUrbanDrawRecharge();
        else if (state.guideOpen) state.setGuideOpen(false);
        else if (state.settingsOpen) state.setSettingsOpen(false);
        else if (document.querySelector("[data-ud-view-modal='true']")) return;
        else if (useLayoutStore.getState().shellMode === "docked") {
          const layout = useLayoutStore.getState();
          if (layout.auxOpen && layout.activeAuxTabId === "copilot") layout.setAuxOpen(false);
        } else if (state.copilotOpen) state.setCopilotOpen(false);
        return;
      }
      if (event.key === "F1" && !isTyping(event.target)) {
        event.preventDefault();
        state.setGuideOpen(!state.guideOpen);
        return;
      }
      if (!(event.ctrlKey || event.metaKey) || event.altKey || isTyping(event.target)) return;
      const key = event.key.toLowerCase();
      if (event.shiftKey && key === "d") void openDatavPopout(state.activeProjectId);
      else if (event.shiftKey) return;
      else if (/^[0-6]$/.test(key)) state.navigateToStudio(key === "0" ? "overview" : STUDIOS[Number(key) - 1].id);
      else if (key === "7") state.navigateToStudio("nano-banana");
      else if (key === "k") toggleCommand();
      else if (key === "\\") toggleSidebarUnified();
      else if (key === "i") toggleInspectorUnified();
      else if (key === "/") toggleCopilotUnified();
      else if (key === ",") { setCommandOpen(false); state.setSettingsOpen(true); }
      else if (key === "o") state.navigateToStudio("site", "intake");
      else return;
      event.preventDefault();
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("ud:toggle-stage-switcher", toggleCommand);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("ud:toggle-stage-switcher", toggleCommand);
    };
  }, [inPopout]);

  if (!backendReady) {
    return (
      <div role="status" className="flex h-screen items-center justify-center gap-3 bg-[#f5f5f7] text-sm text-[#48484a]">
        <span aria-hidden="true" className="size-4 rounded-full border-2 border-black/10 border-t-[#0071e3] motion-safe:animate-spin" />
        正在打开工作台…
      </div>
    );
  }

  if (inPopout) return <Suspense fallback={<div className="h-screen bg-[#0b1120]" />}><DatavPopoutView /></Suspense>;

  return <>
    <WorkbenchShell commandOpen={commandOpen} onToggleCommand={() => setCommandOpen(!commandOpen)}
      onCloseCommand={() => setCommandOpen(false)} />
    <AutoUpdateBanner />
  </>;
}

export default App;
