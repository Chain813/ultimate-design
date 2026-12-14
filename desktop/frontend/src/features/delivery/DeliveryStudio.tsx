import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { FolderOpen, X } from "lucide-react";
import { SegmentedControl } from "../../components/ui";
import { buildApiUrl, openInExplorer } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import { AtlasExportView } from "./AtlasExportView";
import { GuidelineEditorView } from "./GuidelineEditorView";
import { NormsHearingView } from "./NormsHearingView";
import { PhasingGanttView } from "./PhasingGanttView";
import {
  getParentDirectoryPath,
  useDeliveryTargetPlot,
  useGuidelineArtifact,
} from "./deliveryShared";
import { deliveryTabs, resolveDeliveryTab, type DeliveryTab } from "./deliveryTabs";

export default function DeliveryStudio(props: Parameters<typeof ProjectDelivery>[0]) {
  const projectId = useStudioStore(store => store.activeProjectId);
  return <ProjectDelivery key={projectId} {...props} />;
}

function ProjectDelivery({
  tab,
  stageTarget,
  inspectorTarget,
}: {
  tab?: string;
  stageTarget?: HTMLElement | null;
  inspectorTarget?: HTMLElement | null;
}) {
  const [localTab, setLocalTab] = useState<DeliveryTab>("atlas");
  const activeTab = tab ? resolveDeliveryTab(tab) : localTab;
  const inspect = useStudioStore(store => store.inspectorOpen) ? inspectorTarget : null;
  const navigate = useStudioStore(store => store.navigateToStudio);
  // Optional work stays dormant until requested. Keep edits when switching back.
  const [visited, setVisited] = useState<Partial<Record<DeliveryTab, boolean>>>({});
  useEffect(() => {
    if (activeTab === "phasing" || activeTab === "hearing")
      setVisited(prev => prev[activeTab] ? prev : { ...prev, [activeTab]: true });
  }, [activeTab]);
  const { targetPlot, targetPlotDisplayLabel, lockedTargetPlot } =
    useDeliveryTargetPlot();
  const guidelineArtifact = useGuidelineArtifact();
  const [explorerHint, setExplorerHint] = useState<string | null>(null);
  const hintTimer = useRef<number | undefined>(undefined);

  useEffect(() => () => window.clearTimeout(hintTimer.current), []);

  const handleOpenDeliverableDir = useCallback(
    async (targetPath: string, fallbackDownloadUrl?: string) => {
      if (!targetPath) return;
      const project = useStudioStore.getState().activeProjectId;
      const resolvedPath = getParentDirectoryPath(targetPath);
      const opened = await openInExplorer(resolvedPath);
      if (useStudioStore.getState().activeProjectId !== project) return;
      let hint = `已在文件夹中打开：${resolvedPath}`;
      if (!opened) {
        let copied = false;
        try {
          if (navigator.clipboard?.writeText) {
            await navigator.clipboard.writeText(resolvedPath);
            copied = true;
          }
        } catch {
          // Path remains visible when clipboard access is unavailable.
        }
        if (fallbackDownloadUrl && useStudioStore.getState().activeProjectId === project) {
          window.open(
            buildApiUrl(fallbackDownloadUrl, true),
            "_blank",
            "noopener,noreferrer"
          );
        }
        hint = copied ? `路径已复制：${resolvedPath}` : `文件位置：${resolvedPath}`;
      }
      window.clearTimeout(hintTimer.current);
      setExplorerHint(hint);
      hintTimer.current = window.setTimeout(() => setExplorerHint(null), 4200);
    },
    []
  );

  const content = (
    <div className="mx-auto min-h-full max-w-[1520px] space-y-4 p-4 text-[var(--label-primary)] md:p-5">
      {!tab && (
        <nav aria-label="交付模式">
          <SegmentedControl
            ariaLabel="交付模式"
            value={activeTab}
            onChange={(value) => setLocalTab(value as DeliveryTab)}
            options={deliveryTabs.map(({ id, label }) => ({
              value: id,
              label,
            }))}
          />
        </nav>
      )}

      {explorerHint && (
        <div
          role="status"
          className="apple-surface-group flex items-center justify-between gap-2 px-3.5 py-2.5 text-[12px] font-medium"
        >
          <div className="flex min-w-0 items-center gap-2">
            <FolderOpen className="h-4 w-4 shrink-0 text-[var(--accent)]" />
            <span className="truncate" title={explorerHint}>
              {explorerHint}
            </span>
          </div>
          <button
            type="button"
            aria-label="关闭成果路径提示"
            onClick={() => setExplorerHint(null)}
            className="rounded-lg p-1 text-[var(--label-secondary)] hover:bg-[var(--surface-secondary)]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {(visited.phasing || activeTab === "phasing") && <PhasingGanttView
        active={activeTab === "phasing"}
        targetPlot={targetPlot}
        inspectorTarget={inspect}
      />}
      <GuidelineEditorView
        active={activeTab === "guideline"}
        targetPlot={targetPlot}
        guidelineArtifact={guidelineArtifact}
        inspectorTarget={inspect}
        handleOpenDeliverableDir={handleOpenDeliverableDir}
      />
      <AtlasExportView
        key={JSON.stringify([targetPlot.plot_id, targetPlot.name])}
        openTask={next => tab ? navigate("delivery", next) : setLocalTab(next)}
        active={activeTab === "atlas"}
        targetPlot={targetPlot}
        targetPlotDisplayLabel={targetPlotDisplayLabel}
        lockedTargetPlot={lockedTargetPlot}
        guidelineArtifact={guidelineArtifact}
        inspectorTarget={inspectorTarget}
        handleOpenDeliverableDir={handleOpenDeliverableDir}
      />
      {(visited.hearing || activeTab === "hearing") && <NormsHearingView
        active={activeTab === "hearing"}
        targetPlot={targetPlot}
        inspectorTarget={inspect}
      />}
    </div>
  );

  return stageTarget ? createPortal(content, stageTarget) : content;
}
