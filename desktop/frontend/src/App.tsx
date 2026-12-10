import { Suspense, lazy, useEffect, useRef, useState } from "react";
import { DesertRingIntro } from "./components/intro/DesertRingIntro";
import { WorkbenchShell } from "./components/shell/WorkbenchShell";
import { ensureRuntimeInitialized, openDatavPopout } from "./services/apiClient";
import { resolveStudioHash, STUDIOS } from "./store/studioRegistry";
import { useStudioStore } from "./store/useStudioStore";
import type { StudioDestination } from "./store/studioRegistry";

const DatavPopoutView = lazy(() => import("./views/DatavPopoutView"));

const isTyping = (target: EventTarget | null) => target instanceof HTMLElement &&
  Boolean(target.closest("input:not([data-ud-command-input]), textarea, select, [contenteditable='true']"));

export function App() {
  const [commandOpen, setCommandOpen] = useState(false);
  const [inPopout, setInPopout] = useState(() => resolveStudioHash(window.location.hash)?.studio === "datav-popout");
  const studio = useStudioStore((state) => state.activeStudio);
  const introVisible = useStudioStore((state) => state.introVisible);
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
        state.setSidebarCollapsed(!state.sidebarCollapsed);
      } else if (event.command === "toggle-inspector") {
        state.setInspectorOpen(!state.inspectorOpen);
      } else if (event.command === "toggle-copilot") {
        state.setCopilotOpen(!state.copilotOpen);
      } else if (event.command === "open-settings") {
        state.setSettingsOpen(true);
      }
    });
    void ensureRuntimeInitialized().then(() => {
      void window.udDesktop?.confirmHotBundleBoot?.();
      return Promise.allSettled([
        store.refreshSystemHud(),
        store.refreshFusedPlots(),
        store.refreshJobs(),
      ]);
    });
    const poll = window.setInterval(() => void store.refreshJobs(), 3500);
    return () => {
      window.clearInterval(poll);
      window.removeEventListener("hashchange", applyHash);
      unsubscribeMenu?.();
    };
  }, []);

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
      if (event.defaultPrevented || state.introVisible || inPopout) return;
      if (event.key === "Escape") {
        if (state.tourActive) state.finishTour(true);
        else if (state.guideOpen) state.setGuideOpen(false);
        else if (state.settingsOpen) state.setSettingsOpen(false);
        else if (document.querySelector("[data-ud-view-modal='true']")) return;
        else if (state.copilotOpen) state.setCopilotOpen(false);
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
      else if (key === "k") toggleCommand();
      else if (key === "\\") state.setSidebarCollapsed(!state.sidebarCollapsed);
      else if (key === "i") state.setInspectorOpen(!state.inspectorOpen);
      else if (key === "/") state.setCopilotOpen(!state.copilotOpen);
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

  if (inPopout) return <Suspense fallback={<div className="h-screen bg-[#0b1120]" />}><DatavPopoutView /></Suspense>;

  return <>
    {introVisible && <DesertRingIntro />}
    <WorkbenchShell commandOpen={commandOpen} onToggleCommand={() => setCommandOpen(!commandOpen)}
      onCloseCommand={() => setCommandOpen(false)} />
  </>;
}

export default App;
