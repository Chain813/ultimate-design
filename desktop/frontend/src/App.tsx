import React, { Suspense, lazy, useEffect, useState } from "react";
import { AppShell } from "./components/AppShell";
import { DesertRingIntro } from "./components/intro/DesertRingIntro";
import { ensureRuntimeInitialized } from "./services/apiClient";
import { useStudioStore } from "./store/useStudioStore";

const HomeView = lazy(() => import("./views/HomeView"));
const Workbench01View = lazy(() => import("./views/Workbench01View"));
const Workbench02View = lazy(() => import("./views/Workbench02View"));
const Workbench03View = lazy(() => import("./views/Workbench03View"));
const DatavPopoutView = lazy(() => import("./views/DatavPopoutView"));

const RouteFallback: React.FC = () => (
  <div className="p-6 max-w-[1440px] mx-auto space-y-4">
    <div className="h-14 rounded-2xl ud-shimmer" />
    <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
      <div className="h-56 rounded-2xl ud-shimmer" />
      <div className="h-56 rounded-2xl ud-shimmer" />
      <div className="h-56 rounded-2xl ud-shimmer" />
    </div>
  </div>
);

function isTypingInInput(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.dataset.udCommandInput === "true") return false;
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
    return true;
  }
  return Boolean(target.isContentEditable || target.closest("[contenteditable='true']"));
}

export const App: React.FC = () => {
  const {
    activeRoute,
    introVisible,
    setActiveRoute,
    setCopilotOpen,
    setSettingsOpen,
    refreshSystemHud,
    refreshFusedPlots,
    refreshJobs,
  } = useStudioStore();

  const [stageSwitcherOpen, setStageSwitcherOpen] = useState(false);

  useEffect(() => {
    const syncRouteFromHash = () => {
      const hash = window.location.hash || "";
      if (hash.includes("openSettings=1")) {
        setSettingsOpen(true);
      }
      if (hash.startsWith("#/datav-popout")) {
        setActiveRoute("datav-popout", "datav");
      } else if (hash.startsWith("#/wb1")) {
        setActiveRoute("wb1");
      } else if (hash.startsWith("#/wb2")) {
        setActiveRoute("wb2");
      } else if (hash.startsWith("#/wb3")) {
        setActiveRoute("wb3");
      } else if (hash.startsWith("#/home")) {
        setActiveRoute("home");
      }
    };

    syncRouteFromHash();
    window.addEventListener("hashchange", syncRouteFromHash);

    const unsubscribeMenu = window.udDesktop?.onMenuCommand?.((cmd) => {
      if (cmd.command === "navigate" && cmd.route) {
        setActiveRoute(cmd.route, cmd.subTab as any);
      } else if (cmd.command === "toggle-copilot") {
        setCopilotOpen(!useStudioStore.getState().copilotOpen);
      } else if (cmd.command === "open-settings") {
        setSettingsOpen(true);
      }
    });

    (async () => {
      await ensureRuntimeInitialized();
      await Promise.allSettled([
        refreshSystemHud(),
        refreshFusedPlots(),
        refreshJobs(),
      ]);
    })();

    return () => {
      window.removeEventListener("hashchange", syncRouteFromHash);
      unsubscribeMenu?.();
    };
  }, [setActiveRoute, setCopilotOpen, setSettingsOpen, refreshSystemHud, refreshFusedPlots, refreshJobs]);

  // Global keyboard shortcuts & cross-view stage switcher event bridge
  useEffect(() => {
    const handleToggleEvent = () => {
      setStageSwitcherOpen((prev) => !prev);
    };

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return;
      if (useStudioStore.getState().introVisible) return;

      if (e.key === "Escape") {
        const popoversEvent = new CustomEvent("ud:close-shell-popovers", {
          cancelable: true,
        });
        const notConsumed = window.dispatchEvent(popoversEvent);
        if (!notConsumed) {
          e.preventDefault();
          return;
        }

        const state = useStudioStore.getState();
        if (state.settingsOpen) {
          e.preventDefault();
          setSettingsOpen(false);
          return;
        }

        // Respect any view-level dialog/lightbox before closing the Copilot drawer
        if (document.querySelector("[data-ud-view-modal='true']")) {
          return;
        }

        if (state.copilotOpen) {
          e.preventDefault();
          setCopilotOpen(false);
        }
        return;
      }

      if (isTypingInInput(e.target)) {
        return;
      }

      const mod = e.ctrlKey || e.metaKey;
      if (!mod || e.altKey || e.shiftKey) return;

      const keyLower = e.key.toLowerCase();
      if (keyLower === "k") {
        e.preventDefault();
        setStageSwitcherOpen((prev) => !prev);
      } else if (e.key === ",") {
        e.preventDefault();
        setStageSwitcherOpen(false);
        setSettingsOpen(true);
      } else if (e.key === "/") {
        e.preventDefault();
        setCopilotOpen(!useStudioStore.getState().copilotOpen);
      }
    };

    window.addEventListener("ud:toggle-stage-switcher", handleToggleEvent);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("ud:toggle-stage-switcher", handleToggleEvent);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [setCopilotOpen, setSettingsOpen]);

  if (
    activeRoute === "datav-popout" ||
    (typeof window !== "undefined" &&
      (window.location.hash || "").startsWith("#/datav-popout"))
  ) {
    return (
      <Suspense fallback={<div className="w-screen h-screen bg-[#0b1120]" />}>
        <DatavPopoutView />
      </Suspense>
    );
  }

  return (
    <>
      {introVisible && <DesertRingIntro />}
      <AppShell
        stageSwitcherOpen={stageSwitcherOpen}
        onStageSwitcherOpenChange={setStageSwitcherOpen}
      >
        <div key={activeRoute} className="ud-page-enter min-h-full">
          <Suspense fallback={<RouteFallback />}>
            {activeRoute === "home" && <HomeView />}
            {activeRoute === "wb1" && <Workbench01View />}
            {activeRoute === "wb2" && <Workbench02View />}
            {activeRoute === "wb3" && <Workbench03View />}
          </Suspense>
        </div>
      </AppShell>
    </>
  );
};

export default App;
