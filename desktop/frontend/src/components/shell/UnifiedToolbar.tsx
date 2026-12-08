import { AudioLines,CircleHelp,MonitorUp,PanelLeftClose,PanelRight,Search,Settings,Sparkles } from "lucide-react";
import { openDatavPopout } from "../../services/apiClient";
import { STUDIOS } from "../../store/studioRegistry";
import { useStudioStore } from "../../store/useStudioStore";
import { AppleButton } from "../ui/AppleButton";
import { ProjectSwitcherMenu } from "./ProjectSwitcherMenu";

export function UnifiedToolbar({ onCommand }: { onCommand: () => void }) {
  const { activeProjectId, activeStudio, activeInspectorTab, introVisible, sidebarCollapsed, setSidebarCollapsed,
    inspectorOpen, setInspectorOpen, setSettingsOpen, guideOpen, setGuideOpen, navigateToStudio, openIntro } = useStudioStore();
  const current = STUDIOS.find((studio) => studio.id === activeStudio);
  const inAigc = activeStudio === "studio" && activeInspectorTab === "aigc";
  return <header className="apple-glass-regular absolute inset-x-2.5 top-2.5 z-30 flex h-12 items-center gap-2.5 rounded-[var(--radius-chrome)] px-2.5">
    <div data-tour="toolbar-project" className="flex min-w-0 flex-1 items-center gap-2">
      <AppleButton variant="plain" aria-label={sidebarCollapsed ? "展开侧栏" : "折叠侧栏"}
        title="侧栏 (Ctrl+\\)" onClick={() => setSidebarCollapsed(!sidebarCollapsed)}><PanelLeftClose size={17} /></AppleButton>
      <ProjectSwitcherMenu />
      <span className="hidden min-w-0 flex-1 truncate text-xs text-[var(--label-secondary)] sm:inline">/ {current?.title ?? "项目概览"}</span>
    </div>
    <div data-tour="toolbar-utilities" className="ml-auto flex shrink-0 items-center gap-0.5">
      <button
        type="button"
        data-testid="toolbar-aigc-btn"
        title="打开对话式 AI 效果图工坊"
        onClick={() => navigateToStudio("studio", "aigc")}
        className={`mr-1 inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-[11.5px] font-medium transition-colors focus-visible:outline-2 focus-visible:outline-[#0071E3] ${
          inAigc
            ? "bg-[#0071E3] text-white shadow-[0_2px_8px_rgba(0,113,227,0.28)]"
            : "bg-[#0071E3]/[0.09] text-[#0071E3] hover:bg-[#0071E3]/[0.16]"
        }`}
      >
        <Sparkles size={13} />
        <span className="hidden sm:inline">AI 生图</span>
      </button>
      <AppleButton variant="plain" aria-label="命令面板" title="命令面板 (Ctrl+K)" onClick={onCommand}><Search size={16} /></AppleButton>
      <AppleButton variant="plain" aria-label="演示大屏" title="演示大屏 (Ctrl+Shift+D)" onClick={() => void openDatavPopout(activeProjectId)}><MonitorUp size={17} /></AppleButton>
      <AppleButton variant="plain" aria-label="检查器" aria-pressed={inspectorOpen} title="检查器 (Ctrl+I)" onClick={() => setInspectorOpen(!inspectorOpen)}><PanelRight size={17} /></AppleButton>
      <AppleButton variant="plain" aria-label="使用说明与分步教程" aria-pressed={guideOpen} title="使用说明与分步教程 (F1)" data-testid="open-guide-btn" onClick={() => setGuideOpen(!guideOpen)}><CircleHelp size={17} /></AppleButton>
      <AppleButton variant="plain" aria-label="设置" title="设置 (Ctrl+,)" onClick={() => setSettingsOpen(true)}><Settings size={17} /></AppleButton>
      <AppleButton variant="plain" aria-label="重播开场引导" title="重播开场" data-testid="replay-intro-btn" onClick={openIntro} disabled={introVisible}><AudioLines size={17} /></AppleButton>
    </div>
  </header>;
}
