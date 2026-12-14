import type { ReactNode,RefObject } from "react";
import { STUDIOS } from "../../store/studioRegistry";
import { useStudioStore } from "../../store/useStudioStore";
import { SegmentedControl } from "../ui/SegmentedControl";
import { CopilotPane } from "./CopilotPane";

const overviewTabs = [{ id: "projects", title: "项目" }, { id: "jobs", title: "任务" }] as const;
const nanoBananaTabs = [{ id: "image", title: "静帧" }, { id: "video", title: "视频" }] as const;
const modes = [{ id: "inspector", label: "检查器" }, { id: "copilot", label: "AI 助手" }] as const;

export function InspectorDrawer({ inspectorRef, setFeatureTarget, mapSlot }:
  { inspectorRef: RefObject<HTMLElement | null>; setFeatureTarget: (node: HTMLElement | null) => void; mapSlot: ReactNode }) {
  const { activeStudio, activeInspectorTab, inspectorOpen, inspectorPaneMode, navigateToStudio, setInspectorPaneMode } = useStudioStore();
  const tabs = activeStudio === "nano-banana"
    ? nanoBananaTabs
    : (STUDIOS.find((entry) => entry.id === activeStudio)?.tabs ?? overviewTabs);
  return <aside ref={inspectorRef} aria-label="检查器" data-inspector data-tour="inspector-panel"
    hidden={!inspectorOpen} className="absolute bottom-2.5 right-2.5 top-[68px] z-20 w-[var(--inspector-width,min(352px,calc(100vw-76px)))] overflow-hidden rounded-[var(--radius-chrome)] border border-[var(--sep-hairline)] bg-[var(--surface-paper)]">
    <div className="flex h-full min-h-0 flex-col">
      <div className="space-y-2 border-b border-[var(--sep-hairline)] px-3.5 py-2.5">
        <SegmentedControl fullWidth label="右侧面板" options={modes} value={inspectorPaneMode} onChange={setInspectorPaneMode} />
        {inspectorPaneMode === "inspector" && <div className="overflow-x-auto">
          <SegmentedControl fullWidth={tabs.length <= 3} label="工作室面板" options={tabs.map((tab) => ({ id: tab.id, label: tab.title }))}
            value={activeInspectorTab as (typeof tabs)[number]["id"]}
            onChange={(tab) => navigateToStudio(activeStudio, tab)} />
        </div>}
      </div>
      <div hidden={inspectorPaneMode !== "inspector"} className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden pt-2 pb-4">
        <div ref={setFeatureTarget} data-inspector-content />
        {mapSlot}
      </div>
      {inspectorPaneMode === "copilot" && <div className="min-h-0 flex-1"><CopilotPane /></div>}
    </div>
  </aside>;
}
