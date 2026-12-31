import type { ReactNode, RefObject } from "react";
import { Activity, Bot, FileCode2, Plus, RefreshCw, SlidersHorizontal, X } from "lucide-react";
import { useLayoutStore } from "../../store/layoutStore";
import { useArtifactStore } from "../../store/artifactStore";
import { useStudioStore } from "../../store/useStudioStore";
import { ArtifactViewer } from "./ArtifactViewer";
import { CopilotPane } from "./CopilotPane";
import { InspectorDrawer } from "./InspectorDrawer";

function AuxJobsPane() {
  const { jobs, refreshJobs } = useStudioStore();
  return (
    <div data-testid="aux-jobs-pane" className="flex h-full min-h-0 flex-col bg-[var(--surface-paper)]">
      <div className="flex h-9 shrink-0 items-center justify-between border-b border-[var(--sep-hairline)] px-3">
        <span className="text-xs font-semibold text-[var(--label-primary)]">
          后台作业队列 ({jobs.length})
        </span>
        <button
          type="button"
          onClick={() => void refreshJobs()}
          className="inline-flex h-6 items-center gap-1 rounded px-1.5 text-[11px] text-[var(--label-secondary)] hover:bg-black/[0.05] hover:text-[var(--label-primary)]"
        >
          <RefreshCw size={11} /> 刷新
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {jobs.length === 0 ? (
          <p className="text-xs text-[var(--label-secondary)]">当前没有正在运行或历史后台任务。</p>
        ) : (
          <ul className="divide-y divide-[var(--sep-hairline)]">
            {jobs.map((job) => (
              <li key={job.job_id} className="py-2 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate font-medium text-[var(--label-primary)]">
                    {job.type || job.job_id}
                  </span>
                  <span className="shrink-0 rounded bg-[var(--surface-muted)] px-1.5 py-0.5 text-[10px] text-[var(--label-secondary)] tabular-nums">
                    {job.status} · {Math.round(job.progress ?? 0)}%
                  </span>
                </div>
                {job.message && (
                  <p className="mt-0.5 truncate text-[11px] text-[var(--label-secondary)]" title={job.message}>
                    {job.message}
                  </p>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

export interface AuxDockProps {
  dockRef: RefObject<HTMLElement | null>;
  activeProjectId: string;
  setInspectorTarget: (node: HTMLElement | null) => void;
  mapSlot: ReactNode;
}

export function AuxDock({ dockRef, activeProjectId, setInspectorTarget, mapSlot }: AuxDockProps) {
  const { auxTabs, activeAuxTabId, setActiveAuxTab, openAuxTab, closeAuxTab, setAuxOpen } = useLayoutStore();
  const artifacts = useArtifactStore((s) => s.artifacts);

  const activeTab = auxTabs.find((t) => t.id === activeAuxTabId) ?? auxTabs[0];
  const activeArtifact =
    activeTab?.kind === "artifacts" && activeTab.artifactId ? artifacts[activeTab.artifactId] : undefined;

  const hasJobsTab = auxTabs.some((t) => t.kind === "jobs");

  const handleOpenJobsTab = () => {
    openAuxTab({
      id: "jobs",
      kind: "jobs",
      title: "后台任务",
      closable: true,
    });
  };

  return (
    <section
      ref={dockRef}
      data-testid="aux-dock"
      aria-label="右侧辅助停靠栏"
      className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden border-l border-[var(--sep-hairline)] bg-[var(--surface-paper)]"
    >
      {/* 36px scrollable tab strip */}
      <div
        role="tablist"
        aria-label="辅助栏标签"
        className="flex h-9 shrink-0 items-center gap-1 overflow-x-auto border-b border-[var(--sep-hairline)] bg-[var(--surface-sidebar)] px-2 [scrollbar-width:none]"
      >
        {auxTabs.map((item) => {
          const active = activeAuxTabId === item.id;
          return (
            <div
              key={item.id}
              data-testid="aux-tab"
              data-aux-tab-kind={item.kind}
              className={
                "group flex h-7 shrink-0 items-center gap-1 rounded-md px-2 text-xs font-medium transition-colors " +
                (active
                  ? "bg-[var(--surface-paper)] text-[var(--label-primary)] shadow-[0_1px_2px_rgba(0,0,0,0.06)]"
                  : "text-[var(--label-secondary)] hover:bg-black/[0.04] hover:text-[var(--label-primary)]")
              }
            >
              <button
                type="button"
                role="tab"
                aria-selected={active}
                data-testid={item.kind === "copilot" ? "toolbar-copilot" : undefined}
                onClick={() => setActiveAuxTab(item.id)}
                className="flex max-w-[140px] items-center gap-1.5 focus-visible:outline-none"
              >
                {item.kind === "copilot" ? (
                  <Bot size={13} className="shrink-0 text-[var(--accent)]" />
                ) : item.kind === "artifacts" ? (
                  <FileCode2 size={13} className="shrink-0 text-[var(--accent)]" />
                ) : item.kind === "jobs" ? (
                  <Activity size={13} className="shrink-0 text-[var(--accent)]" />
                ) : (
                  <SlidersHorizontal size={13} className="shrink-0" />
                )}
                <span className="truncate">{item.title}</span>
              </button>
              {item.closable && (
                <button
                  type="button"
                  aria-label={`关闭 ${item.title}`}
                  onClick={() => closeAuxTab(item.id)}
                  className="ml-0.5 rounded p-0.5 text-[var(--label-tertiary)] hover:bg-black/[0.06] hover:text-[var(--label-primary)]"
                >
                  <X size={11} />
                </button>
              )}
            </div>
          );
        })}

        {!hasJobsTab && (
          <button
            type="button"
            data-testid="aux-add-jobs-tab"
            aria-label="打开后台任务标签"
            title="打开后台任务标签"
            onClick={handleOpenJobsTab}
            className="grid size-6 shrink-0 place-items-center rounded text-[var(--label-secondary)] hover:bg-black/[0.06] hover:text-[var(--label-primary)]"
          >
            <Plus size={13} />
          </button>
        )}

        <button
          type="button"
          aria-label="收起右侧辅助栏"
          title="收起辅助栏 (Ctrl+I)"
          onClick={() => setAuxOpen(false)}
          className="ml-auto grid size-6 shrink-0 place-items-center rounded text-[var(--label-secondary)] hover:bg-black/[0.06] hover:text-[var(--label-primary)]"
        >
          <X size={13} />
        </button>
      </div>

      {/* Keep inspector and copilot mounted across tab switches to preserve drafts and scroll */}
      <div className="relative min-h-0 flex-1 overflow-hidden">
        <InspectorDrawer
          docked
          hiddenOverride={activeAuxTabId !== "inspector"}
          setFeatureTarget={setInspectorTarget}
          mapSlot={mapSlot}
        />
        <CopilotPane key={activeProjectId} docked activeInDock={activeAuxTabId === "copilot"} />
        {activeTab?.kind === "jobs" && <AuxJobsPane />}
        {activeTab?.kind === "artifacts" &&
          (activeArtifact ? (
            <ArtifactViewer artifact={activeArtifact} />
          ) : (
            <div className="flex h-full items-center justify-center p-4 text-xs text-[var(--label-secondary)]">
              当前产物已失效或未加载。
            </div>
          ))}
      </div>
    </section>
  );
}
