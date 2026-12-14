import { useEffect } from "react";
import { AudioLines,Bot,CircleHelp,Download,MonitorUp,PanelLeftClose,PanelRight,RefreshCw,Search,Settings,Sparkles,Wallet } from "lucide-react";
import { openDatavPopout } from "../../services/apiClient";
import { STUDIOS } from "../../store/studioRegistry";
import { useStudioStore } from "../../store/useStudioStore";
import { requestUpdateRestart, useUpdateState } from "../../store/updateState";
import { AppleButton } from "../ui/AppleButton";
import { ProjectSwitcherMenu } from "./ProjectSwitcherMenu";

export function UnifiedToolbar({ onCommand }: { onCommand: () => void }) {
  const { activeProjectId, activeStudio, introVisible, sidebarCollapsed, setSidebarCollapsed,
    inspectorOpen, setInspectorOpen, copilotOpen, setCopilotOpen, setSettingsOpen, guideOpen, setGuideOpen, navigateToStudio, openIntro,
    enginesHud, urbanDrawSession, urbanDrawWallet, refreshUrbanDrawState, openUrbanDrawRecharge } = useStudioStore();
  const { notice: autoUpdate } = useUpdateState();

  useEffect(() => {
    void refreshUrbanDrawState();
  }, [refreshUrbanDrawState, enginesHud?.image?.gemini_base_url, enginesHud?.image?.urban_draw_connected]);

  const current = STUDIOS.find((studio) => studio.id === activeStudio);
  const currentTitle = activeStudio === "nano-banana" ? "Nano Banana 画室" : (current?.title ?? "项目概览");
  const inAigc = activeStudio === "nano-banana";
  const isConfiguredUrbanDrawHost = (() => {
    const raw = String(enginesHud?.image?.gemini_base_url || "").trim();
    if (!raw) return false;
    try {
      const host = new URL(raw).hostname.toLowerCase();
      return host === "draw.239020.xyz" || host === "draw.jiyan.ink";
    } catch {
      return false;
    }
  })();
  const isUrbanDrawActive =
    typeof urbanDrawWallet?.relay_active === "boolean"
      ? urbanDrawWallet.relay_active
      : isConfiguredUrbanDrawHost;
  const isUrbanDrawConnected = Boolean(
    urbanDrawWallet?.connected || urbanDrawSession?.connected || urbanDrawWallet?.auth_expired
  );
  const showUrbanDrawPill = isUrbanDrawActive && isUrbanDrawConnected;
  const formattedBalance =
    urbanDrawWallet?.available && urbanDrawWallet.balance_yuan != null
      ? Number(urbanDrawWallet.balance_yuan).toFixed(2)
      : null;
  return <header className="apple-glass-regular absolute inset-x-2.5 top-2.5 z-30 flex h-12 items-center gap-2.5 rounded-[var(--radius-chrome)] px-2.5">
    <div data-tour="toolbar-project" className="flex min-w-0 flex-1 items-center gap-2">
      <AppleButton variant="plain" aria-label={sidebarCollapsed ? "展开侧栏" : "折叠侧栏"}
        title="侧栏 (Ctrl+\\)" onClick={() => setSidebarCollapsed(!sidebarCollapsed)}><PanelLeftClose size={17} /></AppleButton>
      <ProjectSwitcherMenu />
      <span className="hidden min-w-0 flex-1 truncate text-xs text-[var(--label-secondary)] sm:inline">/ {currentTitle}</span>
    </div>
    <div data-tour="toolbar-utilities" className="ml-auto flex shrink-0 items-center gap-0.5">
      {autoUpdate?.phase === "downloading" && (
        <span
          data-testid="toolbar-update-downloading"
          className="mr-1 inline-flex h-7 items-center gap-1 rounded-full bg-black/[0.05] px-2.5 text-[11px] font-medium text-[var(--label-secondary)] ud-tabular"
        >
          <RefreshCw size={12} className="animate-spin text-[var(--accent)]" />
          <span className="hidden md:inline">自动拉取更新 {autoUpdate.percent}%</span>
        </span>
      )}
      {autoUpdate?.phase === "ready" && (
        <button
          type="button"
          data-testid="toolbar-update-ready-btn"
          title={`v${autoUpdate.latestVersion} 已暂存。请先保存工作，等待任务结束后重启。`}
          onClick={() => window.udDesktop?.relaunchApp ? void requestUpdateRestart() : setSettingsOpen(true)}
          className="mr-1 inline-flex h-7 items-center gap-1 rounded-full bg-[#34C759]/15 px-2.5 text-[11.5px] font-semibold text-[#1e8e3e] transition-colors hover:bg-[#34C759]/25 focus-visible:outline-2 focus-visible:outline-[#0071E3]"
        >
          <Download size={12} />
          <span className="hidden sm:inline">v{autoUpdate.latestVersion} · 待重启</span>
        </button>
      )}
      {autoUpdate?.phase === "installer-required" && (
        <button
          type="button"
          data-testid="toolbar-installer-update-btn"
          title={`新版本 ${autoUpdate.latestVersion} 需要完整安装包`}
          onClick={() =>
            autoUpdate.installerUrl
              ? void window.udDesktop?.openExternalUrl?.(autoUpdate.installerUrl)
              : setSettingsOpen(true)
          }
          className="mr-1 inline-flex h-7 items-center gap-1 rounded-full bg-[#FF9500]/15 px-2.5 text-[11.5px] font-medium text-[#b25000] transition-colors hover:bg-[#FF9500]/25"
        >
          <Download size={12} />
          <span className="hidden sm:inline">新版本 {autoUpdate.latestVersion}</span>
        </button>
      )}
      {showUrbanDrawPill && (
        <div
          data-testid="toolbar-urbandraw-balance-pill"
          className="mr-1 inline-flex h-7 items-center overflow-hidden rounded-full border border-black/[0.08] bg-white/85 text-[11.5px] shadow-2xs"
        >
          {urbanDrawWallet?.auth_expired ? (
            <button
              type="button"
              onClick={() => setSettingsOpen(true)}
              title="UrbanDraw 授权已过期，点击前往设置重新登录"
              className="inline-flex h-full items-center gap-1 bg-[#FF9500]/15 px-2.5 font-medium text-[#b25000] transition-colors hover:bg-[#FF9500]/25"
            >
              <Wallet size={12} />
              <span>授权已过期</span>
            </button>
          ) : (
            <>
              <button
                type="button"
                onClick={() => void refreshUrbanDrawState()}
                title={
                  formattedBalance !== null
                    ? `UrbanDraw 账户余额（${urbanDrawWallet?.email_masked || "已连接"}），点击刷新`
                    : "UrbanDraw 余额暂不可用，点击重试"
                }
                className="inline-flex h-full items-center gap-1 px-2.5 font-medium text-[var(--label-primary)] ud-tabular transition-colors hover:bg-black/[0.04]"
              >
                <Wallet size={12} className="text-[var(--accent)]" />
                <span>
                  {formattedBalance !== null ? `余额 ¥${formattedBalance}` : "余额暂不可用"}
                </span>
              </button>
              <button
                type="button"
                data-testid="toolbar-urbandraw-recharge-btn"
                onClick={() => openUrbanDrawRecharge()}
                className="inline-flex h-full items-center border-l border-black/[0.08] bg-[#0071E3]/[0.09] px-2.5 font-semibold text-[#0071E3] transition-colors hover:bg-[#0071E3]/[0.18]"
              >
                充值
              </button>
            </>
          )}
        </div>
      )}
      <button
        type="button"
        data-testid="toolbar-aigc-btn"
        title="打开 Nano Banana 画室 (Ctrl+7)"
        onClick={() => navigateToStudio("nano-banana")}
        className={`mr-1 inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-[11.5px] font-medium transition-colors focus-visible:outline-2 focus-visible:outline-[#0071E3] ${
          inAigc
            ? "bg-[#0071E3] text-white shadow-[0_2px_8px_rgba(0,113,227,0.28)]"
            : "bg-[#0071E3]/[0.09] text-[#0071E3] hover:bg-[#0071E3]/[0.16]"
        }`}
      >
        <Sparkles size={13} />
        <span className="hidden sm:inline">Nano Banana</span>
      </button>
      <AppleButton variant="plain" aria-label="命令面板" title="命令面板 (Ctrl+K)" onClick={onCommand}><Search size={16} /></AppleButton>
      <AppleButton variant="plain" aria-label="演示大屏" title="演示大屏 (Ctrl+Shift+D)" onClick={() => void openDatavPopout(activeProjectId)}><MonitorUp size={17} /></AppleButton>
      <AppleButton variant="plain" data-testid="toolbar-copilot" aria-label="AI 规划助手" title="AI 规划助手 (Ctrl+/)"
        aria-haspopup="dialog" aria-expanded={copilotOpen} aria-pressed={copilotOpen} onClick={() => setCopilotOpen(!copilotOpen)}>
        <Bot size={17} /><span className="hidden xl:inline">AI 助手</span>
      </AppleButton>
      <AppleButton variant="plain" aria-label="检查器" aria-pressed={inspectorOpen} title="检查器 (Ctrl+I)" onClick={() => setInspectorOpen(!inspectorOpen)}><PanelRight size={17} /></AppleButton>
      <AppleButton variant="plain" aria-label="使用说明与分步教程" aria-pressed={guideOpen} title="使用说明与分步教程 (F1)" data-testid="open-guide-btn" onClick={() => setGuideOpen(!guideOpen)}><CircleHelp size={17} /></AppleButton>
      <AppleButton variant="plain" aria-label="设置" title="设置 (Ctrl+,)" onClick={() => setSettingsOpen(true)}><Settings size={17} /></AppleButton>
      <AppleButton variant="plain" aria-label="重播开场引导" title="重播开场" data-testid="replay-intro-btn" onClick={openIntro} disabled={introVisible}><AudioLines size={17} /></AppleButton>
    </div>
  </header>;
}
