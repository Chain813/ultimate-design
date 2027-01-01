import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from "react";
import {
  Activity,
  Bot,
  FileCode2,
  Maximize2,
  Minimize2,
  MoreHorizontal,
  Plus,
  RefreshCw,
  SlidersHorizontal,
  X,
} from "lucide-react";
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
  const {
    auxTabs,
    activeAuxTabId,
    setActiveAuxTab,
    openAuxTab,
    closeAuxTab,
    setAuxOpen,
    mainMaximized,
    toggleMainMaximized,
  } = useLayoutStore();
  const refreshJobs = useStudioStore((s) => s.refreshJobs);
  const artifacts = useArtifactStore((s) => s.artifacts);
  const [overflowOpen, setOverflowOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!overflowOpen) return;
    const onPointerDown = (ev: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(ev.target as Node)) {
        setOverflowOpen(false);
      }
    };
    const onKey = (ev: globalThis.KeyboardEvent) => {
      if (ev.key === "Escape") setOverflowOpen(false);
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKey, true);
    };
  }, [overflowOpen]);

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

  const handleTabListKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const idx = auxTabs.findIndex((t) => t.id === activeAuxTabId);
    if (idx < 0 || auxTabs.length === 0) return;
    let nextIdx = -1;
    if (event.key === "ArrowRight") nextIdx = (idx + 1) % auxTabs.length;
    else if (event.key === "ArrowLeft") nextIdx = (idx - 1 + auxTabs.length) % auxTabs.length;
    else if (event.key === "Home") nextIdx = 0;
    else if (event.key === "End") nextIdx = auxTabs.length - 1;
    if (nextIdx >= 0) {
      event.preventDefault();
      setActiveAuxTab(auxTabs[nextIdx].id);
      const tabButtons = event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]');
      tabButtons[nextIdx]?.focus({ preventScroll: true });
    }
  };

  return (
    <section
      ref={dockRef}
      data-testid="aux-dock"
      aria-label="右侧辅助停靠栏"
      className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden border-l border-[var(--sep-hairline)] bg-[var(--surface-paper)]"
    >
      {/* 36px scrollable tab strip with overflow menu and dock header controls */}
      <div className="relative flex h-9 shrink-0 items-center gap-1 border-b border-[var(--sep-hairline)] bg-[var(--surface-sidebar)] px-2">
        <div
          role="tablist"
          aria-label="辅助栏标签"
          onKeyDown={handleTabListKeyDown}
          className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto [scrollbar-width:none]"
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
                  tabIndex={active ? 0 : -1}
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
        </div>

        <div ref={menuRef} className="relative flex shrink-0 items-center gap-0.5">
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
            aria-label="刷新任务队列"
            title="刷新后台任务队列"
            onClick={() => void refreshJobs()}
            className="grid size-6 shrink-0 place-items-center rounded text-[var(--label-secondary)] hover:bg-black/[0.06] hover:text-[var(--label-primary)]"
          >
            <RefreshCw size={12} />
          </button>
          <button
            type="button"
            data-testid="aux-more-btn"
            aria-label="辅助栏更多标签"
            title="全部辅助栏标签"
            aria-haspopup="menu"
            aria-expanded={overflowOpen}
            onClick={() => setOverflowOpen((v) => !v)}
            className="grid size-6 shrink-0 place-items-center rounded text-[var(--label-secondary)] hover:bg-black/[0.06] hover:text-[var(--label-primary)]"
          >
            <MoreHorizontal size={13} />
          </button>
          <button
            type="button"
            aria-label={mainMaximized ? "还原主工作区" : "最大化主工作区"}
            title={mainMaximized ? "还原主工作区" : "最大化主工作区"}
            onClick={toggleMainMaximized}
            className="grid size-6 shrink-0 place-items-center rounded text-[var(--label-secondary)] hover:bg-black/[0.06] hover:text-[var(--label-primary)]"
          >
            {mainMaximized ? <Minimize2 size={12} /> : <Maximize2 size={12} />}
          </button>
          <button
            type="button"
            aria-label="收起右侧辅助栏"
            title="收起辅助栏 (Ctrl+I)"
            onClick={() => setAuxOpen(false)}
            className="grid size-6 shrink-0 place-items-center rounded text-[var(--label-secondary)] hover:bg-black/[0.06] hover:text-[var(--label-primary)]"
          >
            <X size={13} />
          </button>

          {overflowOpen && (
            <div
              role="menu"
              data-testid="aux-overflow-menu"
              className="absolute right-0 top-full z-50 mt-1 w-48 space-y-0.5 rounded-lg border border-[var(--sep-hairline)] bg-[var(--surface-paper)] p-1 text-xs shadow-lg"
            >
              {auxTabs.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setActiveAuxTab(item.id);
                    setOverflowOpen(false);
                  }}
                  className={
                    "flex w-full items-center justify-between rounded-md px-2 py-1.5 text-left hover:bg-[var(--surface-secondary)] " +
                    (item.id === activeAuxTabId ? "font-semibold text-[var(--accent)]" : "text-[var(--label-primary)]")
                  }
                >
                  <span className="truncate">{item.title}</span>
                  {item.id === activeAuxTabId && <span className="text-[10px]">当前</span>}
                </button>
              ))}
              {!hasJobsTab && (
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    handleOpenJobsTab();
                    setOverflowOpen(false);
                  }}
                  className="flex w-full items-center gap-1.5 rounded-md border-t border-[var(--sep-hairline)] px-2 pt-2 pb-1 text-left text-[var(--accent)] hover:bg-[var(--surface-secondary)]"
                >
                  <Plus size={12} /> 打开后台任务
                </button>
              )}
            </div>
          )}
        </div>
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
