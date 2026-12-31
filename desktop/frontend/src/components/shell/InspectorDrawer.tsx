import type { ReactNode } from "react";
import { shellStudio } from "../../store/studioRegistry";
import { useStudioStore } from "../../store/useStudioStore";
import { SegmentedControl } from "../ui/SegmentedControl";

export function InspectorDrawer({
  setFeatureTarget,
  mapSlot,
  docked = false,
  hiddenOverride,
}: {
  setFeatureTarget: (node: HTMLElement | null) => void;
  mapSlot: ReactNode;
  docked?: boolean;
  hiddenOverride?: boolean;
}) {
  const { activeStudio, activeInspectorTab, inspectorOpen, navigateToStudio } = useStudioStore();
  const tabs = shellStudio(activeStudio).tabs;
  const isHidden = typeof hiddenOverride === "boolean" ? hiddenOverride : !inspectorOpen;

  return <aside id="workbench-inspector" aria-label="检查器" data-inspector data-tour="inspector-panel"
    hidden={isHidden}
    className={
      docked
        ? "flex h-full min-h-0 w-full flex-col overflow-hidden bg-[var(--surface-paper)]"
        : "absolute bottom-2.5 right-2.5 top-[68px] z-20 pt-11 w-[var(--inspector-width,min(352px,calc(100vw-76px)))] overflow-hidden rounded-[var(--radius-chrome)] border border-[var(--sep-hairline)] bg-[var(--surface-paper)]"
    }>
    <div className="flex h-full min-h-0 flex-col">
      {!docked && (
        <div className="space-y-2 border-b border-[var(--sep-hairline)] px-3.5 py-2.5">
          <div className="overflow-x-auto">
            <SegmentedControl fullWidth={tabs.length <= 3} label="工作室面板" options={tabs.map((tab) => ({ id: tab.id, label: tab.title }))}
              value={activeInspectorTab as (typeof tabs)[number]["id"]}
              onChange={(tab) => navigateToStudio(activeStudio, tab)} />
          </div>
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden pt-2 pb-4">
        <div ref={setFeatureTarget} data-inspector-content />
        {mapSlot}
      </div>
    </div>
  </aside>;
}
