import { Building2,Compass,FileOutput,House,Map,ScanLine,Sparkles,UsersRound } from "lucide-react";
import type { RefObject } from "react";
import { computeStudioCompletion,STUDIOS } from "../../store/studioRegistry";
import { useStudioStore } from "../../store/useStudioStore";
import { StatusDot } from "../ui/MetricRow";

const icons = [Building2, Compass, UsersRound, Map, ScanLine, FileOutput];

export function FloatingSidebar({ sidebarRef }: { sidebarRef: RefObject<HTMLElement | null> }) {
  const { activeStudio, sidebarCollapsed, navigateToStudio, stageBus } = useStudioStore();
  const button = "flex h-9 w-full items-center gap-2 rounded-lg px-2.5 text-sm font-medium hover:bg-black/5 aria-[current=page]:bg-[var(--accent-tint)] aria-[current=page]:text-[var(--accent)]";
  const done = STUDIOS.reduce((total, { id }) => total + computeStudioCompletion(id, stageBus).progress, 0) / STUDIOS.length;
  return <nav ref={sidebarRef} aria-label="工作室导航" data-sidebar data-tour="sidebar-nav"
    className="apple-glass-regular absolute bottom-2.5 left-2.5 top-[68px] z-20 flex flex-col overflow-hidden rounded-[var(--radius-chrome)] p-1.5"
    style={{ width: sidebarCollapsed ? 56 : 224 }}>
    <button type="button" title="项目概览" aria-label="项目概览" className={button}
      aria-current={activeStudio === "overview" ? "page" : undefined} onClick={() => navigateToStudio("overview")}>
      <House size={16} className="shrink-0" />{!sidebarCollapsed && <span>项目概览</span>}
    </button>
    <div className="my-2 border-t border-[var(--sep-hairline)]" />
    {STUDIOS.map(({ id, title }, index) => {
      const Icon = icons[index];
      const { status } = computeStudioCompletion(id, stageBus);
      return <button type="button" key={id} title={title} aria-label={title} className={button}
        aria-current={activeStudio === id ? "page" : undefined} onClick={() => navigateToStudio(id)}>
        <Icon size={16} className="shrink-0" />
        {!sidebarCollapsed && <><span className="flex-1 truncate text-left">{title}</span><StatusDot status={status} label={status === "ok" ? "已完成" : status === "active" ? "进行中" : "尚未开始"} /></>}
      </button>;
    })}
    <div className="mt-auto pt-2">
      <div className="mb-2 border-t border-[var(--sep-hairline)]" />
      <button type="button" data-testid="sidebar-nano-banana" title="Nano Banana 画室 (Ctrl+7)" aria-label="Nano Banana 画室" className={button}
        aria-current={activeStudio === "nano-banana" ? "page" : undefined} onClick={() => navigateToStudio("nano-banana")}>
        <Sparkles size={16} className="shrink-0 text-[var(--accent)]" />
        {!sidebarCollapsed && <span className="flex-1 truncate text-left">Nano Banana 画室</span>}
      </button>
      <progress aria-label="工作室整体进度" value={done} max={1} className="mx-2 mt-2 mb-1.5 block w-[calc(100%-1rem)] h-1 accent-[var(--accent)]" />
    </div>
  </nav>;
}
