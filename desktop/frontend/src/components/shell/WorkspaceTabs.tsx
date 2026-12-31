import { shellStudio } from "../../store/studioRegistry";
import { useStudioStore } from "../../store/useStudioStore";
import type { InspectorTabId } from "../../types/api";

export function WorkspaceTabs() {
  const { activeStudio, activeInspectorTab, navigateToStudio } = useStudioStore();
  const studio = shellStudio(activeStudio);
  const tabs = studio.tabs;

  if (!tabs.length) return null;

  return (
    <div
      role="tablist"
      aria-label={`${studio.title}工作区标签`}
      data-testid="workspace-tabs"
      className="flex h-9 shrink-0 items-center gap-1 overflow-x-auto border-b border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2.5 [scrollbar-width:none]"
    >
      <span className="mr-1 shrink-0 text-[11px] font-medium text-[var(--label-tertiary)]">
        {studio.title}
      </span>
      {tabs.map((tab) => {
        const active = activeInspectorTab === tab.id;
        return (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => navigateToStudio(activeStudio, tab.id as InspectorTabId)}
            className={
              "h-7 shrink-0 rounded-md px-2.5 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-[var(--accent)] " +
              (active
                ? "bg-[var(--accent-tint)] text-[var(--accent)]"
                : "text-[var(--label-secondary)] hover:bg-black/[0.04] hover:text-[var(--label-primary)]")
            }
          >
            {tab.title}
          </button>
        );
      })}
    </div>
  );
}
