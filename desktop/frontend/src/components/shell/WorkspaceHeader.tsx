import { useEffect, useId, useRef, useState } from "react";
import {
  ArrowLeft,
  CircleHelp,
  CircleUserRound,
  Home,
  Info,
  LayoutGrid,
  Maximize2,
  Minimize2,
  MonitorUp,
  MoreHorizontal,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  PictureInPicture2,
  Sparkles,
} from "lucide-react";
import { openDatavPopout } from "../../services/apiClient";
import { shellStudio } from "../../store/studioRegistry";
import { useStudioStore } from "../../store/useStudioStore";
import { useLayoutStore, type LayoutPreset } from "../../store/layoutStore";
import { requestUpdateRestart, useUpdateState } from "../../store/updateState";
import { ProjectSwitcherMenu } from "./ProjectSwitcherMenu";

type SettingsTarget = "ud-account-section" | "ud-version-section";

const PRESET_OPTIONS: Array<{ id: LayoutPreset; label: string; title: string }> = [
  { id: "map", label: "地图", title: "设计模式：地图铺满主工作区" },
  { id: "balanced", label: "均衡", title: "协作模式：地图与模块均衡分屏" },
  { id: "tool", label: "工具", title: "交付模式：模块/宽表铺满主工作区" },
];

const iconBtn =
  "grid size-7 shrink-0 place-items-center rounded-md text-[var(--label-secondary)] hover:bg-black/[0.06] hover:text-[var(--label-primary)] focus-visible:outline-2 focus-visible:outline-[var(--accent)]";
const menuRow =
  "flex h-8 w-full items-center gap-2 rounded-md px-2 text-left text-xs font-medium text-[var(--label-primary)] hover:bg-[var(--surface-secondary)] focus-visible:outline-2 focus-visible:outline-[var(--accent)]";

export function WorkspaceHeader() {
  const {
    activeProjectId,
    activeStudio,
    activeInspectorTab,
    navigateToStudio,
    settingsOpen,
    setSettingsOpen,
    setGuideOpen,
    guideOpen,
    copilotOpen,
    setCopilotOpen,
    enginesHud,
    refreshUrbanDrawState,
  } = useStudioStore();
  const {
    shellMode,
    toggleShellMode,
    preset,
    applyPreset,
    sidebarCollapsed,
    toggleSidebar,
    auxOpen,
    activeAuxTabId,
    setActiveAuxTab,
    setAuxOpen,
    toggleAux,
    mainMaximized,
    toggleMainMaximized,
  } = useLayoutStore();
  const update = useUpdateState();
  const notice = update.notice;

  const [moreOpen, setMoreOpen] = useState(false);
  const controlsRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<HTMLButtonElement | null>(null);
  const scrollToRef = useRef<SettingsTarget | null>(null);
  const menuId = useId();

  useEffect(() => {
    void refreshUrbanDrawState();
  }, [refreshUrbanDrawState, enginesHud?.image?.gemini_base_url, enginesHud?.image?.urban_draw_connected]);

  useEffect(() => {
    setMoreOpen(false);
  }, [activeProjectId, activeStudio, activeInspectorTab, settingsOpen, guideOpen]);

  useEffect(() => {
    if (!moreOpen) return;
    const onOutside = (event: Event) => {
      if (!controlsRef.current?.contains(event.target as Node)) setMoreOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setMoreOpen(false);
        openerRef.current?.focus({ preventScroll: true });
      }
    };
    window.addEventListener("pointerdown", onOutside, true);
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("pointerdown", onOutside, true);
      window.removeEventListener("keydown", onKey, true);
    };
  }, [moreOpen]);

  useEffect(() => {
    if (!settingsOpen) {
      scrollToRef.current = null;
      return;
    }
    const id = scrollToRef.current;
    if (!id) return;
    let frame = window.requestAnimationFrame(() => {
      frame = window.requestAnimationFrame(() => {
        const section = document.getElementById(id);
        if (!section?.isConnected || scrollToRef.current !== id) return;
        scrollToRef.current = null;
        section.focus({ preventScroll: true });
        section.scrollIntoView({ block: "start" });
      });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [settingsOpen]);

  function openSettingsSection(id: SettingsTarget) {
    scrollToRef.current = id;
    setMoreOpen(false);
    setSettingsOpen(true);
  }

  const studio = shellStudio(activeStudio);
  const tab = studio.tabs.find((item) => item.id === activeInspectorTab);
  const breadcrumb = studio.title + (tab ? ` / ${tab.title}` : "");
  const version = update.running ? `v${update.running}` : "版本概况";
  const hasUpdateBadge =
    notice?.phase === "ready" || notice?.phase === "installer-required" || notice?.phase === "downloading";

  const copilotActive =
    shellMode === "docked" ? auxOpen && activeAuxTabId === "copilot" && !mainMaximized : copilotOpen;

  function handleToggleCopilot() {
    if (shellMode === "docked") {
      if (copilotActive) {
        setAuxOpen(false);
      } else {
        setActiveAuxTab("copilot");
      }
    } else {
      setCopilotOpen(!copilotOpen);
    }
  }

  return (
    <header
      data-testid="workspace-header"
      className="col-span-full flex h-[46px] shrink-0 items-center gap-2 border-b border-[var(--sep-hairline)] bg-[var(--surface-paper)] pl-2.5 pr-[96px] text-[var(--label-primary)]"
    >
      {/* Left: Sidebar toggle + Project / Studio / Tab breadcrumb */}
      <div data-tour="toolbar-project" className="flex min-w-0 flex-1 items-center gap-1.5">
        <button
          type="button"
          data-testid="header-toggle-sidebar"
          aria-label={sidebarCollapsed ? "展开侧栏" : "折叠侧栏"}
          title={sidebarCollapsed ? "展开侧栏 (Ctrl+\\)" : "折叠侧栏 (Ctrl+\\)"}
          aria-expanded={!sidebarCollapsed}
          onClick={toggleSidebar}
          className={iconBtn}
        >
          {sidebarCollapsed ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />}
        </button>
        <button
          type="button"
          data-testid="header-back-home"
          aria-label="返回主页"
          aria-current={activeStudio === "overview" ? "page" : undefined}
          title={activeStudio === "overview" ? "当前位于主页（点击回到项目概览）" : "返回项目主页"}
          onClick={() => navigateToStudio("overview")}
          className={
            activeStudio === "overview"
              ? "grid size-7 shrink-0 place-items-center rounded-md bg-[var(--accent-tint)] text-[var(--accent)] transition-colors hover:bg-[var(--accent)]/15 focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
              : "group inline-flex h-7 shrink-0 items-center gap-1 rounded-full border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-2.5 text-xs font-medium text-[var(--label-primary)] shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition-all hover:border-[var(--accent)]/35 hover:bg-[var(--accent-tint)] hover:text-[var(--accent)] active:scale-[0.97] focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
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
        <span
          aria-label="当前位置"
          title={breadcrumb}
          className="min-w-0 truncate text-xs text-[var(--label-secondary)]"
        >
          / {breadcrumb}
        </span>
      </div>

      {/* Center: Single authoritative preset switcher [地图 | 均衡 | 工具] */}
      <div
        role="group"
        aria-label="工作区布局预设"
        className="flex shrink-0 items-center rounded-[7px] bg-[var(--surface-muted)] p-0.5"
      >
        {PRESET_OPTIONS.map((item) => {
          const active = preset === item.id;
          return (
            <button
              key={item.id}
              type="button"
              data-testid={`layout-preset-${item.id}`}
              aria-pressed={active}
              title={item.title}
              onClick={() => applyPreset(item.id)}
              className={
                "h-6 rounded-[6px] px-2.5 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-[var(--accent)] " +
                (active
                  ? "bg-[var(--surface-paper)] text-[var(--label-primary)] shadow-[0_1px_2px_rgba(0,0,0,0.06)]"
                  : "text-[var(--label-secondary)] hover:text-[var(--label-primary)]")
              }
            >
              {item.label}
            </button>
          );
        })}
      </div>

      {/* Right: Persistent AI Assistant CTA + Compact 28x28 utility buttons (96px window-control reserve is enforced by header pr-[96px]) */}
      <div data-tour="toolbar-utilities" ref={controlsRef} className="relative flex shrink-0 items-center gap-1">
        <button
          type="button"
          data-testid="header-toggle-copilot"
          aria-label="切换 AI 助手"
          title="AI 助手 (Ctrl+/)"
          aria-pressed={copilotActive}
          onClick={handleToggleCopilot}
          className={
            "inline-flex h-7 shrink-0 items-center gap-1.5 rounded-[7px] px-2.5 text-xs font-semibold transition-colors focus-visible:outline-2 focus-visible:outline-[var(--accent)] " +
            (copilotActive
              ? "bg-[var(--accent)] text-white shadow-[0_1px_2px_rgba(0,113,227,0.22)] hover:bg-[var(--accent-hover)]"
              : "border border-[var(--accent)]/25 bg-[var(--accent-tint)] text-[var(--accent)] hover:bg-[var(--accent)] hover:text-white")
          }
        >
          <Sparkles size={13} aria-hidden="true" className="shrink-0" />
          <span>AI 助手</span>
        </button>

        <button
          type="button"
          data-testid="header-toggle-shell-mode"
          aria-label={shellMode === "docked" ? "切换至浮窗模式" : "切换至停靠模式"}
          title={shellMode === "docked" ? "切换至浮窗模式" : "切换至停靠工作台"}
          onClick={toggleShellMode}
          className={iconBtn}
        >
          {shellMode === "docked" ? <PictureInPicture2 size={15} /> : <LayoutGrid size={15} />}
        </button>

        <button
          type="button"
          data-testid="header-maximize-main"
          aria-label={mainMaximized ? "还原主工作区" : "最大化主工作区"}
          title={mainMaximized ? "还原主工作区" : "最大化主工作区"}
          aria-pressed={mainMaximized}
          onClick={toggleMainMaximized}
          className={iconBtn + (mainMaximized ? " bg-[var(--accent-tint)] text-[var(--accent)]" : "")}
        >
          {mainMaximized ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
        </button>

        <button
          type="button"
          data-testid="header-toggle-aux"
          aria-label={auxOpen ? "收起右侧辅助停靠栏" : "展开右侧辅助停靠栏"}
          title={auxOpen ? "收起辅助停靠栏 (Ctrl+I)" : "展开辅助停靠栏 (Ctrl+I)"}
          aria-expanded={auxOpen}
          onClick={toggleAux}
          className={iconBtn + (auxOpen ? " text-[var(--label-primary)]" : "")}
        >
          {auxOpen ? <PanelRightClose size={15} /> : <PanelRightOpen size={15} />}
        </button>

        <button
          ref={openerRef}
          type="button"
          data-testid="header-more-menu"
          aria-label="更多操作"
          title="账户、帮助与版本"
          aria-haspopup="menu"
          aria-expanded={moreOpen}
          aria-controls={moreOpen ? menuId : undefined}
          onClick={() => setMoreOpen((open) => !open)}
          className={iconBtn + " relative"}
        >
          <MoreHorizontal size={15} />
          {hasUpdateBadge && (
            <span
              aria-hidden="true"
              className="absolute right-1 top-1 size-1.5 rounded-full bg-[var(--accent)]"
            />
          )}
        </button>

        {moreOpen && (
          <div
            id={menuId}
            role="menu"
            aria-label="更多操作"
            className="absolute right-0 top-full z-50 mt-1.5 w-60 space-y-0.5 rounded-lg border border-[var(--sep-hairline)] bg-[var(--surface-paper)] p-1.5 text-xs shadow-lg"
          >
            <button
              type="button"
              role="menuitem"
              className={menuRow}
              onClick={() => openSettingsSection("ud-account-section")}
            >
              <CircleUserRound size={14} />
              <span>个人账户与余额</span>
            </button>
            <button
              type="button"
              role="menuitem"
              data-testid="open-guide-btn"
              className={menuRow}
              onClick={() => {
                setMoreOpen(false);
                setGuideOpen(true);
              }}
            >
              <CircleHelp size={14} />
              <span>使用说明与快捷键</span>
              <kbd className="ml-auto text-[11px] text-[var(--label-secondary)]">F1</kbd>
            </button>
            <button
              type="button"
              role="menuitem"
              className={menuRow}
              onClick={() => {
                setMoreOpen(false);
                void openDatavPopout(activeProjectId);
              }}
            >
              <MonitorUp size={14} />
              <span>演示大屏</span>
              <kbd className="ml-auto text-[11px] text-[var(--label-secondary)]">Ctrl+Shift+D</kbd>
            </button>

            <div className="my-1 border-t border-[var(--sep-hairline)]" />

            <div className="px-2 py-1 text-[11px] text-[var(--label-secondary)]">
              <div className="font-medium text-[var(--label-primary)]">
                {version} · {update.title}
              </div>
              {notice?.phase === "downloading" && (
                <div data-testid="toolbar-update-downloading" className="mt-0.5 text-[var(--accent)] tabular-nums">
                  下载更新 {notice.percent}%
                </div>
              )}
            </div>

            {notice?.phase === "ready" && (
              <button
                type="button"
                role="menuitem"
                data-testid="toolbar-update-ready-btn"
                className={menuRow + " text-[var(--accent)]"}
                onClick={() => {
                  setMoreOpen(false);
                  if (window.udDesktop?.relaunchApp) void requestUpdateRestart();
                  else openSettingsSection("ud-version-section");
                }}
              >
                重启验证 v{notice.latestVersion}
              </button>
            )}
            {notice?.phase === "installer-required" && (
              <button
                type="button"
                role="menuitem"
                data-testid="toolbar-installer-update-btn"
                className={menuRow + " text-[var(--accent)]"}
                onClick={() => {
                  setMoreOpen(false);
                  if (notice.installerUrl && window.udDesktop?.openExternalUrl) {
                    void window.udDesktop.openExternalUrl(notice.installerUrl);
                  } else {
                    openSettingsSection("ud-version-section");
                  }
                }}
              >
                下载完整安装包 v{notice.latestVersion}
              </button>
            )}
            <button
              type="button"
              role="menuitem"
              className={menuRow}
              onClick={() => openSettingsSection("ud-version-section")}
            >
              <Info size={14} />
              <span>版本与更新</span>
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
