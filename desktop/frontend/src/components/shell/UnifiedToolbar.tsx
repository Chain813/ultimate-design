import { useEffect, useId, useRef, useState, type RefObject } from "react";
import { ArrowLeft, Bot, CircleHelp, CircleUserRound, Home, Info, LayoutGrid, MonitorUp, PanelRightClose, PanelRightOpen } from "lucide-react";
import { openDatavPopout } from "../../services/apiClient";
import { useLayoutStore } from "../../store/layoutStore";
import { shellStudio } from "../../store/studioRegistry";
import { useStudioStore } from "../../store/useStudioStore";
import { requestUpdateRestart, useUpdateState } from "../../store/updateState";
import { ProjectSwitcherMenu } from "./ProjectSwitcherMenu";

const action = "inline-flex h-8 shrink-0 items-center justify-center gap-1.5 rounded-lg px-2 text-xs font-medium hover:bg-[var(--surface-secondary)] focus-visible:outline-2 focus-visible:outline-[var(--accent)]";
const row = action + " w-full justify-start text-left";
type Popover = "help" | "version";
type Target = "ud-account-section" | "ud-version-section";

export function UnifiedToolbar() {
  const { activeProjectId, activeStudio, activeInspectorTab, navigateToStudio, settingsOpen, setSettingsOpen,
    setGuideOpen, guideOpen, enginesHud, refreshUrbanDrawState } = useStudioStore();
  const toggleShellMode = useLayoutStore((s) => s.toggleShellMode);
  const update = useUpdateState();
  const notice = update.notice;
  const [popover, setPopover] = useState<Popover | null>(null);
  const controls = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  const scrollTo = useRef<Target | null>(null);
  const popoverId = useId();

  useEffect(() => {
    void refreshUrbanDrawState();
  }, [refreshUrbanDrawState, enginesHud?.image?.gemini_base_url, enginesHud?.image?.urban_draw_connected]);

  useEffect(() => { setPopover(null); }, [activeProjectId, activeStudio, activeInspectorTab, settingsOpen, guideOpen]);

  useEffect(() => {
    if (!popover) return;
    const outside = (event: Event) => {
      if (!controls.current?.contains(event.target as Node)) setPopover(null);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setPopover(null);
        opener.current?.focus({ preventScroll: true });
      } else if (event.key === "F1" || event.ctrlKey || event.metaKey) {
        setPopover(null);
      }
    };
    window.addEventListener("pointerdown", outside, true);
    window.addEventListener("focusin", outside, true);
    window.addEventListener("keydown", key, true);
    controls.current?.querySelector<HTMLElement>("[role=dialog]")?.focus({ preventScroll: true });
    return () => {
      window.removeEventListener("pointerdown", outside, true);
      window.removeEventListener("focusin", outside, true);
      window.removeEventListener("keydown", key, true);
    };
  }, [popover]);

  useEffect(() => {
    if (!settingsOpen) { scrollTo.current = null; return; }
    const id = scrollTo.current;
    if (!id) return;
    // The sheet focuses its dialog on the first frame. Move only to the requested, non-actionable section.
    let frame = window.requestAnimationFrame(() => {
      frame = window.requestAnimationFrame(() => {
        const section = document.getElementById(id);
        if (!section?.isConnected || scrollTo.current !== id) return;
        scrollTo.current = null;
        section.focus({ preventScroll: true });
        section.scrollIntoView({ block: "start" });
      });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [settingsOpen]);

  function toggle(next: Popover, button: HTMLButtonElement) {
    opener.current = button;
    setPopover(current => current === next ? null : next);
  }
  function run(work: () => void) {
    if (popover) opener.current?.focus({ preventScroll: true });
    setPopover(null);
    work();
  }
  function section(id: Target) {
    scrollTo.current = id;
    setSettingsOpen(true);
  }

  const studio = shellStudio(activeStudio);
  const tab = studio.tabs.find(item => item.id === activeInspectorTab);
  const location = studio.title + (tab ? " / " + tab.title : "");
  const version = update.running ? "v" + update.running : "版本概况";
  const badge = notice?.phase === "ready" ? "待重启" : notice?.phase === "installer-required" ? "有更新"
    : notice?.phase === "downloading" ? "下载 " + notice.percent + "%" : "";
  return <header className="apple-glass-regular absolute inset-x-2.5 top-2.5 z-40 flex h-12 items-center gap-2 rounded-[var(--radius-chrome)] px-2.5 text-[var(--label-primary)]">
    <div data-tour="toolbar-project" className="flex min-w-0 flex-1 items-center gap-2">
      <button
        type="button"
        data-testid="toolbar-back-home"
        aria-label="返回主页"
        aria-current={activeStudio === "overview" ? "page" : undefined}
        title={activeStudio === "overview" ? "当前位于主页（点击回到项目概览）" : "返回项目主页"}
        onClick={() => navigateToStudio("overview")}
        className={
          activeStudio === "overview"
            ? "grid size-7 shrink-0 place-items-center rounded-md bg-[var(--accent-tint)] text-[var(--accent)] transition-colors hover:bg-[var(--accent)]/15 focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
            : "group inline-flex h-7 shrink-0 items-center gap-1 rounded-full border border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2.5 text-xs font-medium text-[var(--label-primary)] transition-colors hover:border-[var(--accent)]/35 hover:bg-[var(--accent-tint)] hover:text-[var(--accent)] focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
        }
      >
        {activeStudio === "overview" ? (
          <Home size={14} aria-hidden="true" />
        ) : (
          <>
            <ArrowLeft size={12} aria-hidden="true" className="transition-transform duration-150 group-hover:-translate-x-0.5" />
            <Home size={12} aria-hidden="true" />
            <span>返回主页</span>
          </>
        )}
      </button>
      <ProjectSwitcherMenu />
      <span aria-label="当前位置" title={location} className="min-w-0 flex-1 truncate text-xs text-[var(--label-secondary)]">/ {location}</span>
    </div>
    <div data-tour="toolbar-utilities" ref={controls} className="relative ml-auto flex shrink-0 items-center gap-0.5">
      <button type="button" data-testid="toolbar-toggle-shell-mode" className={action} aria-label="切换至停靠工作台" title="切换至停靠工作台"
        onClick={() => { setPopover(null); toggleShellMode(); }}>
        <LayoutGrid size={16} aria-hidden="true" /><span className="hidden sm:inline">停靠</span>
      </button>
      <button type="button" className={action} aria-haspopup="dialog" aria-label="个人账户" title="账户、余额与充值"
        onClick={() => { setPopover(null); section("ud-account-section"); }}>
        <CircleUserRound size={16} aria-hidden="true" /><span className="hidden sm:inline">账户</span>
      </button>
      <button type="button" className={action} aria-haspopup="dialog" aria-label="帮助" title="帮助、快捷键与演示"
        aria-expanded={popover === "help"} aria-controls={popover === "help" ? popoverId : undefined}
        onClick={event => toggle("help", event.currentTarget)}>
        <CircleHelp size={16} aria-hidden="true" /><span className="hidden sm:inline">帮助</span>
      </button>
      <button type="button" className={action} aria-haspopup="dialog" aria-label="版本概况" title={version + (badge ? " · " + badge : "")}
        aria-expanded={popover === "version"} aria-controls={popover === "version" ? popoverId : undefined}
        onClick={event => toggle("version", event.currentTarget)}>
        <Info size={16} aria-hidden="true" /><span className="hidden sm:inline">{version}</span>
        {badge && <span className="hidden text-[var(--accent)] md:inline">{badge}</span>}
      </button>
      {popover && <div role="dialog" id={popoverId} tabIndex={-1} aria-label={popover === "help" ? "帮助与演示" : "运行版本"}
        className="absolute right-0 top-full mt-3 max-h-[calc(100vh-84px)] w-[min(300px,calc(100vw-40px))] space-y-1 overflow-y-auto rounded-xl border border-[var(--sep-hairline)] bg-[var(--surface-paper)] p-2 text-xs shadow-xl focus-visible:outline-2 focus-visible:outline-[var(--accent)]">
        {popover === "help" ? <>
          <button type="button" data-testid="open-guide-btn" className={row} aria-haspopup="dialog"
            onClick={() => run(() => setGuideOpen(true))}><CircleHelp size={15} />使用说明与快捷键<kbd className="ml-auto">F1</kbd></button>
          <button type="button" aria-label="演示大屏" className={row} onClick={() => run(() => void openDatavPopout(activeProjectId))}>
            <MonitorUp size={15} />演示大屏<kbd className="ml-auto">Ctrl+Shift+D</kbd></button>
        </> : <>
          <div className="space-y-1 px-2 py-1.5 leading-relaxed">
            <strong>当前运行 {update.running ? version : "未知"} · {update.title}</strong>
            <p className="text-[var(--label-secondary)]">{update.detail}</p>
          </div>
          {notice?.phase === "downloading" && <p role="status" data-testid="toolbar-update-downloading" className="px-2">下载更新 {notice.percent}%</p>}
          {notice?.phase === "ready" && <button type="button" className={row} data-testid="toolbar-update-ready-btn"
            onClick={() => run(() => window.udDesktop?.relaunchApp ? void requestUpdateRestart() : section("ud-version-section"))}>
            重启验证 v{notice.latestVersion}
          </button>}
          {notice?.phase === "installer-required" && <button type="button" className={row} data-testid="toolbar-installer-update-btn"
            onClick={() => run(() => notice.installerUrl && window.udDesktop?.openExternalUrl
              ? void window.udDesktop.openExternalUrl(notice.installerUrl) : section("ud-version-section"))}>
            下载完整安装包 v{notice.latestVersion}
          </button>}
          <button type="button" className={row} aria-label="版本与更新" aria-haspopup="dialog"
            onClick={() => run(() => section("ud-version-section"))}>版本与更新</button>
        </>}
      </div>}
    </div>
  </header>;
}

// This measured rail remains visible when both drawers are folded; the assistant is not an inspector tab.
export function ContextTools({ toolsRef }: { toolsRef: RefObject<HTMLElement | null> }) {
  const { inspectorOpen, setInspectorOpen, copilotOpen, setCopilotOpen } = useStudioStore();
  const label = inspectorOpen ? "收起检查器" : "展开检查器";
  const style = inspectorOpen ? action : "flex h-11 w-10 flex-col items-center justify-center gap-0.5 rounded-lg text-[11px] hover:bg-[var(--surface-secondary)] focus-visible:outline-2 focus-visible:outline-[var(--accent)]";
  return <nav ref={toolsRef} aria-label="工作区工具"
    className={"absolute right-2.5 top-[68px] z-[21] flex items-center " + (inspectorOpen
      ? "h-11 w-[var(--inspector-width)] justify-between px-2"
      : "w-11 flex-col gap-1 rounded-xl border border-[var(--sep-hairline)] bg-[var(--surface-paper)] py-1 shadow-sm")}>
    <button type="button" aria-label={label} title={label + " (Ctrl+I)"} className={style} aria-controls="workbench-inspector"
      aria-expanded={inspectorOpen} onClick={() => setInspectorOpen(!inspectorOpen)}>
      {inspectorOpen ? <PanelRightClose size={16} /> : <PanelRightOpen size={16} />}
      <span>{inspectorOpen ? label : "检查器"}</span>
    </button>
    <button type="button" data-testid="toolbar-copilot" aria-label="AI 规划助手" title="AI 规划助手 (Ctrl+/)"
      aria-haspopup="dialog" aria-expanded={copilotOpen} aria-pressed={copilotOpen} onClick={() => setCopilotOpen(!copilotOpen)}
      className={style + " bg-[var(--accent-tint)] text-[var(--accent)]"}>
      <Bot size={16} /><span>{inspectorOpen ? "AI 助手" : "AI"}</span>
    </button>
  </nav>;
}
