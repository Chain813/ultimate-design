import { Bot, Compass, Cpu, FileOutput, FolderPlus, House, Layers, Map, MessageSquare, PanelLeftClose, PanelLeftOpen, Search, Settings, Sparkles } from "lucide-react";
import { useEffect, useState, type RefObject } from "react";
import { listAgentSessions, type AgentSessionSummary } from "../../features/harness/agentClient";
import { useLayoutStore } from "../../store/layoutStore";
import { isMapStudio, NANO_TOOL, SHELL_STUDIOS, shellStudio, TASK_GROUPS } from "../../store/studioRegistry";
import { useStudioStore } from "../../store/useStudioStore";
import type { WorkstationSection } from "../../features/harness/workspaceState";
import type { InspectorTabId, StudioId } from "../../types/api";

const icons = { overview: House, data: Map, analysis: Compass, design: Layers, delivery: FileOutput };

// Compact labels keep every action reachable even with both side panels folded.
const steps: Record<InspectorTabId, [short: string, input: string, output: string]> = {
  projects: ["项目", "项目资料", "项目库"],
  jobs: ["任务", "后台作业", "运行日志"],
  intake: ["导入", "原始资料", "项目图层"],
  audit: ["质检", "项目图层", "质量报告"],
  documents: ["资料", "文档与影像", "场地档案"],
  syntax: ["句法", "道路网络", "路网指标"],
  targeting: ["评分", "地块数据", "目标地块"],
  massing: ["体块", "目标地块", "三维体块"],
  vision: ["愿景", "场地诊断", "发展愿景"],
  negotiation: ["协商", "发展愿景", "协商记录"],
  matrix: ["矩阵", "协商记录", "更新策略"],
  aigc: ["生图", "底图或描述", "效果图"],
  detail: ["对比", "前后图像", "对比视图"],
  landuse: ["总图", "用地数据", "用地平衡表"],
  systems: ["专项", "规划总图", "专项方案"],
  phasing: ["分期", "更新方案", "实施时序"],
  guideline: ["导则", "设计方案", "导则文档"],
  atlas: ["图册", "方案图件", "交付图册"],
  hearing: ["听证", "方案与规范", "审查意见"],
  image: ["静帧", "描述或图片", "图像作品"],
  video: ["视频", "描述或素材", "视频作品"],
};

type Section = (typeof SHELL_STUDIOS)[number];
const shortcut = (item: Section) => "Ctrl+" + SHELL_STUDIOS.indexOf(item);

export function FloatingSidebar({
  sidebarRef,
  onCommand,
  mode = "floating",
  width,
}: {
  sidebarRef: RefObject<HTMLElement | null>;
  onCommand: () => void;
  mode?: "docked" | "floating";
  width?: number;
}) {
  const { activeProjectId, activeStudio, activeInspectorTab, sidebarCollapsed: compact, setSidebarCollapsed, navigateToStudio,
    inspectorOpen, setInspectorOpen, setCopilotOpen, setSettingsOpen, requestOpenHarness,
    fusedPlots, fusedPlotsGeojson, lockedTargetPlot, loading } = useStudioStore();
  const { shellMode, setActiveAuxTab } = useLayoutStore();
  const [recentSessions, setRecentSessions] = useState<AgentSessionSummary[]>([]);
  const [recentLoaded, setRecentLoaded] = useState(false);
  const [recentLoading, setRecentLoading] = useState(false);
  useEffect(() => {
    setRecentSessions([]);
    setRecentLoaded(false);
  }, [activeProjectId]);
  const loadRecentSessions = () => {
    if (!activeProjectId || recentLoading) return;
    setRecentLoading(true);
    void listAgentSessions(activeProjectId, 5)
      .then((items) => {
        setRecentSessions(Array.isArray(items) ? items : []);
        setRecentLoaded(true);
      })
      .catch(() => {
        setRecentLoaded(true);
      })
      .finally(() => setRecentLoading(false));
  };
  const isDocked = mode === "docked";
  const showLabels = isDocked || !compact;
  const current = shellStudio(activeStudio);
  const group = TASK_GROUPS.find((item) => item.studios.some(({ id }) => id === activeStudio));
  const sections = group?.studios ?? [NANO_TOOL];
  const tab = current.tabs.find(({ id }) => id === activeInspectorTab) ?? current.tabs[0];
  const [, input, output] = steps[tab.id];
  const context = `${input} → ${tab.title} → ${output}`;
  const needsPlots = ["targeting", "massing", "landuse", "detail", "aigc"].includes(tab.id);
  // A null collection can mean the project is still loading. Never report that as missing data.
  const noPlots = !loading && needsPlots && !fusedPlots.length && fusedPlotsGeojson?.features?.length === 0;
  const pickPlot = !loading && tab.id === "detail" && fusedPlots.length > 0 && !lockedTargetPlot;

  // Preserve a folded inspector on self-contained canvases.
  function open(studio: StudioId, task: InspectorTabId) {
    navigateToStudio(studio, task);
    const onCanvas = (studio === "site" && (task === "intake" || task === "documents")) || studio === "studio" || studio === "nano-banana";
    if (!onCanvas && !inspectorOpen) setInspectorOpen(true);
  }

  function openAiAssistant() {
    if (shellMode === "docked") {
      setActiveAuxTab("copilot");
    } else {
      setCopilotOpen(true);
    }
    window.dispatchEvent(new CustomEvent("ud:open-ai-kickoff"));
  }

  function launchHarness(section: WorkstationSection) {
    if (!isMapStudio(activeStudio)) {
      navigateToStudio("diagnosis", "targeting");
    }
    setInspectorOpen(false);
    requestOpenHarness(section);
  }

  const button = "flex h-8 w-full items-center gap-2 rounded-[7px] px-2.5 text-[13px] font-medium hover:bg-black/[0.045] aria-[current=page]:bg-[var(--accent-tint)] aria-[current=page]:text-[var(--accent)]";
  const resolvedWidth = isDocked ? undefined : (compact ? 56 : (width ?? 224));

  return <nav ref={sidebarRef} aria-label="工作室导航" data-sidebar data-tour="sidebar-nav"
    className={
      isDocked
        ? "flex h-full min-h-0 w-full flex-col overflow-hidden border-r border-[var(--sep-hairline)] bg-[var(--surface-sidebar)] p-2"
        : "apple-glass-regular absolute bottom-2.5 left-2.5 top-[68px] z-20 flex flex-col overflow-hidden rounded-[var(--radius-chrome)] p-1.5"
    }
    style={resolvedWidth ? { width: resolvedWidth } : undefined}>
    <div className={"mb-1.5 flex shrink-0 items-center gap-1 border-b border-[var(--sep-hairline)] pb-1.5 " + (!isDocked && compact ? "flex-col" : "")}>
      <button type="button" aria-label="命令面板" title="搜索工作室、地块或命令 (Ctrl+K)" aria-haspopup="dialog"
        className={button + " focus-visible:outline-2 focus-visible:outline-[var(--accent)]" + (!isDocked && compact ? "" : " min-w-0 flex-1")} onClick={onCommand}>
        <Search size={15} className="shrink-0" />
        {(isDocked || !compact) && <><span className="flex-1 text-left">搜索</span><kbd className="text-[11px] text-[var(--label-secondary)]">Ctrl+K</kbd></>}
      </button>
      {isDocked && (
        <button
          type="button"
          data-testid="sidebar-new-project"
          aria-label="新建项目库"
          title="新建项目库"
          className="grid size-8 shrink-0 place-items-center rounded-[7px] text-[var(--label-secondary)] hover:bg-black/5 hover:text-[var(--label-primary)] focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
          onClick={() => window.dispatchEvent(new CustomEvent("ud:open-new-project"))}
        >
          <FolderPlus size={15} aria-hidden="true" />
        </button>
      )}
      {!isDocked && (
        <button type="button" className="grid size-8 shrink-0 place-items-center rounded-[7px] hover:bg-black/5 focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
          aria-label={compact ? "展开侧栏" : "折叠侧栏"} title={"侧栏 (Ctrl+\\)"} aria-expanded={!compact} onClick={() => setSidebarCollapsed(!compact)}>
          {compact ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />}
        </button>
      )}
    </div>
    <div className="min-h-0 flex-1 overflow-y-auto [scrollbar-width:thin]">
      <div className="space-y-0.5">
        {TASK_GROUPS.map(({ id, title, studios }) => {
          const Icon = icons[id];
          const first = studios[0];
          const hint = studios.map((s) => `${s.title} (${shortcut(s)})`).join(" / ");
          return <button type="button" key={id} title={title + " · " + hint} aria-label={title} className={button}
            aria-current={group?.id === id ? "page" : undefined} onClick={() => open(first.id, first.tabs[0].id)}>
            <Icon size={15} className="shrink-0" />
            {(isDocked || !compact) && <span className="flex-1 truncate text-left">{title}</span>}
          </button>;
        })}
      </div>
      {/* In docked mode, Studio Inspector sub-tabs live in WorkspaceTabs inside the Primary Workspace. */}
      {!isDocked && (
        <div role="group" aria-label="当前任务" className="mt-2 border-t border-[var(--sep-hairline)] pt-1">
          {sections.map((section) => <div key={section.id} className="mt-1">
            {!compact && <div className="flex items-center justify-between px-2.5 py-1 text-xs text-[var(--label-secondary)]">
              <span>{section.title}</span><kbd className="text-[11px]">{shortcut(section)}</kbd>
            </div>}
            {section.tabs.map((task) => {
              const active = activeStudio === section.id && tab.id === task.id;
              return <button key={task.id} type="button" aria-label={task.title} aria-current={active ? "step" : undefined}
                title={active ? context : section.title + " · " + task.title} onClick={() => open(section.id, task.id)}
                className={`block h-7 w-full rounded-md hover:bg-black/5 aria-[current=step]:bg-[var(--accent-tint)] aria-[current=step]:font-semibold aria-[current=step]:text-[var(--accent)] ${compact ? "text-center text-xs" : "pl-5 text-left text-[13px]"}`}>
                {compact ? steps[task.id][0] : task.title}
              </button>;
            })}
          </div>)}
        </div>
      )}
      {(isDocked || !compact) && <div aria-label="输入、操作与输出" className="mx-0.5 mt-3 rounded-md bg-[var(--surface-muted)] px-2 py-1.5 text-center text-[11px] text-[var(--label-secondary)]">
        {context}
      </div>}
      {(noPlots || pickPlot) && <button type="button" title={noPlots ? "导入地块数据" : "选择对比地块"}
        onClick={() => noPlots ? open("site", "intake") : open("diagnosis", "targeting")}
        className="mt-1 w-full rounded-md py-1.5 text-xs text-[var(--accent)] hover:bg-black/5">
        {noPlots ? (!isDocked && compact ? "导入" : "去导入地块数据 →") : (!isDocked && compact ? "选地" : "去选择对比地块 →")}
      </button>}
      <div role="group" aria-label="AI 助手与规划工作站" className="mt-2 space-y-1 border-t border-[var(--sep-hairline)] pt-2">
        <button
          type="button"
          data-testid="sidebar-ai-assistant"
          aria-label="打开 AI 规划助手"
          title="AI 规划助手 · 全流程工具编排与对话 (Ctrl+/)"
          className={
            "flex h-8 w-full items-center gap-2 rounded-[7px] border border-[var(--accent)]/20 bg-[var(--accent-tint)] px-2.5 text-[13px] font-semibold text-[var(--accent)] transition-colors hover:bg-[var(--accent)] hover:text-white focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
          }
          onClick={openAiAssistant}
        >
          <Bot size={16} aria-hidden="true" className="shrink-0" />
          {showLabels && <span className="flex-1 truncate text-left">AI 规划助手</span>}
        </button>
        <button
          type="button"
          data-testid="sidebar-harness-workstation"
          aria-label="打开规划工作站"
          title="规划工作站 · 智能编排总控与专业求解器"
          className={button + " text-[var(--accent)] hover:bg-[var(--accent-tint)] focus-visible:outline-2 focus-visible:outline-[var(--accent)]"}
          onClick={() => launchHarness("orchestrator")}
        >
          <Cpu size={16} aria-hidden="true" className="shrink-0" />
          {showLabels && <span className="flex-1 truncate text-left font-semibold">规划工作站</span>}
        </button>
        {showLabels && (
          <div className="mt-1 space-y-0.5 pl-4">
            <button
              type="button"
              data-testid="sidebar-harness-solvers"
              aria-label="打开规划工作站·专业求解"
              title="日照消防、三区三线、多地块肌理与乡村村庄规划"
              className="block h-7 w-full rounded-md px-2 text-left text-[12.5px] text-[var(--label-secondary)] hover:bg-black/5 hover:text-[var(--label-primary)] focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
              onClick={() => launchHarness("solvers")}
            >
              专业求解
            </button>
            <button
              type="button"
              data-testid="sidebar-harness-modeling"
              aria-label="打开规划工作站·三维建模"
              title="CityJSON 场景模型、真 3D 日照视廊光追与 CAD / SketchUp / Blender 联动"
              className="block h-7 w-full rounded-md px-2 text-left text-[12.5px] text-[var(--label-secondary)] hover:bg-black/5 hover:text-[var(--label-primary)] focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
              onClick={() => launchHarness("modeling")}
            >
              三维建模
            </button>
            <button
              type="button"
              data-testid="sidebar-harness-delivery"
              aria-label="打开规划工作站·成果交付"
              title="Stage 11 同步、专题图版、校核器 5 与 CGCS2000 导出"
              className="block h-7 w-full rounded-md px-2 text-left text-[12.5px] text-[var(--label-secondary)] hover:bg-black/5 hover:text-[var(--label-primary)] focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
              onClick={() => launchHarness("delivery")}
            >
              工作站交付
            </button>
          </div>
        )}
        {isDocked && (
          <details
            data-testid="sidebar-recent-sessions"
            className="mt-2 border-t border-[var(--sep-hairline)] pt-1.5"
            onToggle={(event) => {
              if (event.currentTarget.open && !recentLoaded) {
                loadRecentSessions();
              }
            }}
          >
            <summary className="flex h-7 cursor-pointer items-center gap-1.5 rounded-md px-2 text-[11.5px] font-medium text-[var(--label-secondary)] hover:bg-black/5 hover:text-[var(--label-primary)]">
              <MessageSquare size={12} aria-hidden="true" className="shrink-0" />
              <span>近期会话</span>
            </summary>
            <div className="mt-1 space-y-0.5 pl-2">
              {recentLoading && <p className="px-2 py-1 text-[11px] text-[var(--label-tertiary)]">正在读取…</p>}
              {!recentLoading && recentSessions.length === 0 && (
                <p className="px-2 py-1 text-[11px] text-[var(--label-tertiary)]">暂无历史会话</p>
              )}
              {recentSessions.map((sess) => (
                <button
                  key={sess.session_id}
                  type="button"
                  title={sess.title || sess.session_id}
                  onClick={() => requestOpenHarness("orchestrator", "agent")}
                  className="block h-7 w-full truncate rounded-md px-2 text-left text-[12px] text-[var(--label-secondary)] hover:bg-black/5 hover:text-[var(--label-primary)]"
                >
                  {sess.title || sess.session_id.slice(0, 12)}
                </button>
              ))}
            </div>
          </details>
        )}
      </div>
    </div>
    <div className="mt-2 shrink-0 border-t border-[var(--sep-hairline)] pt-2">
      <button type="button" data-testid="sidebar-nano-banana" title="Nano Banana 画室 (Ctrl+7)" aria-label={NANO_TOOL.title}
        aria-current={activeStudio === NANO_TOOL.id ? "page" : undefined} onClick={() => open(NANO_TOOL.id, "image")}
        className={`mx-auto flex h-9 items-center gap-2 rounded-full border border-[#e9ac4c] bg-gradient-to-r from-[#fff2bc] to-[#ffd99a] text-sm font-semibold text-[#672f07] hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#85400b] aria-[current=page]:border-[#b45309] aria-[current=page]:from-[#fcd34d] aria-[current=page]:to-[#fb923c] aria-[current=page]:text-[#451a03] ${showLabels ? "w-full px-3" : "w-9 justify-center"}`}>
        <Sparkles size={17} aria-hidden="true" className="shrink-0" />
        {showLabels && <span className="truncate">{NANO_TOOL.title}</span>}
      </button>
      <button type="button" data-testid="sidebar-settings" aria-label="设置" title="设置 (Ctrl+,)" aria-haspopup="dialog"
        className={button + " mt-1.5 focus-visible:outline-2 focus-visible:outline-[var(--accent)]"}
        onClick={() => setSettingsOpen(true)}>
        <Settings size={16} aria-hidden="true" className="shrink-0" />
        {showLabels && <><span className="flex-1 text-left">设置</span><kbd className="text-[11px] text-[var(--label-secondary)]">Ctrl+,</kbd></>}
      </button>
    </div>
  </nav>;
}
