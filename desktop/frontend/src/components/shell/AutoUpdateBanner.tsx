import { useEffect, useState } from "react";
import { Download, RefreshCw, Sparkles, X } from "lucide-react";
import type { UdAutoUpdateState } from "../../vite-env";

/**
 * Floating non-blocking auto-update banner visible across both intro and workbench:
 * surfaces newly discovered releases, live background download progress, and a
 * one-click "立即重启更新" button as soon as the hot bundle is staged.
 */
export function AutoUpdateBanner() {
  const [state, setState] = useState<UdAutoUpdateState | null>(null);
  const [dismissedKey, setDismissedKey] = useState<string>("");

  useEffect(() => {
    void window.udDesktop?.getAutoUpdateState?.().then((initial) => {
      if (initial) setState(initial);
    }).catch(() => {});
    const off = window.udDesktop?.onAutoUpdateState?.((next) => {
      setState(next);
    });
    return () => {
      off?.();
    };
  }, []);

  if (!state) return null;
  const activePhase =
    state.phase === "downloading" ||
    state.phase === "ready" ||
    state.phase === "installer-required";
  if (!activePhase) return null;

  const key = `${state.phase}:${state.latestVersion}`;
  if (dismissedKey === key) return null;

  const versionLabel = state.latestVersion
    ? (state.latestVersion.startsWith("v") ? state.latestVersion : `v${state.latestVersion}`)
    : "新版本";
  const percent = Math.max(0, Math.min(100, Math.round(state.percent || 0)));

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="auto-update-banner"
      className="fixed bottom-4 right-4 z-50 w-[332px] max-w-[calc(100vw-2rem)] rounded-2xl border border-black/[0.08] bg-white/92 p-3.5 text-[#1d1d1f] shadow-[0_14px_40px_rgba(15,23,42,0.16)] backdrop-blur-xl"
    >
      <div className="flex items-start gap-2.5">
        <div
          className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl ${
            state.phase === "ready"
              ? "bg-[#34C759]/15 text-[#1e8e3e]"
              : state.phase === "installer-required"
                ? "bg-[#FF9500]/15 text-[#b25000]"
                : "bg-[#0071E3]/12 text-[#0071E3]"
          }`}
        >
          {state.phase === "downloading" ? (
            <RefreshCw size={15} className="animate-spin" />
          ) : state.phase === "ready" ? (
            <Sparkles size={15} />
          ) : (
            <Download size={15} />
          )}
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-2">
            <div className="truncate text-[12.5px] font-semibold leading-tight">
              {state.phase === "downloading" && `发现新版本 ${versionLabel}，正在自动下载`}
              {state.phase === "ready" && `新版本 ${versionLabel} 已下载就绪`}
              {state.phase === "installer-required" && `发现新版本 ${versionLabel}（需完整安装包）`}
            </div>
            <button
              type="button"
              aria-label="收起更新提示"
              onClick={() => setDismissedKey(key)}
              className="rounded-md p-0.5 text-[#86868b] transition-colors hover:bg-black/[0.05] hover:text-[#1d1d1f]"
            >
              <X size={13} />
            </button>
          </div>

          {state.phase === "downloading" && (
            <div className="mt-2 space-y-1">
              <div className="flex items-center justify-between text-[11px] text-[#6e6e73] ud-tabular">
                <span>后台自动拉取更新包，不影响当前操作</span>
                <span className="font-semibold text-[#0071E3]">{percent}%</span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-black/[0.07]">
                <div
                  className="h-full rounded-full bg-[#0071E3] transition-all duration-200"
                  style={{ width: `${Math.max(4, percent)}%` }}
                />
              </div>
            </div>
          )}

          {state.phase === "ready" && (
            <div className="mt-2 flex items-center gap-2">
              <button
                type="button"
                data-testid="banner-restart-update-btn"
                onClick={() => void window.udDesktop?.relaunchApp?.()}
                className="inline-flex h-7 items-center gap-1 rounded-full bg-[#0071E3] px-3 text-[11.5px] font-semibold text-white transition-colors hover:bg-[#0077ed]"
              >
                <Download size={12} />
                <span>立即重启更新</span>
              </button>
              <button
                type="button"
                onClick={() => setDismissedKey(key)}
                className="inline-flex h-7 items-center rounded-full px-2.5 text-[11.5px] font-medium text-[#6e6e73] transition-colors hover:bg-black/[0.05] hover:text-[#1d1d1f]"
              >
                稍后
              </button>
            </div>
          )}

          {state.phase === "installer-required" && (
            <div className="mt-2 flex items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  if (state.installerUrl) {
                    void window.udDesktop?.openExternalUrl?.(state.installerUrl);
                  }
                }}
                className="inline-flex h-7 items-center gap-1 rounded-full bg-[#FF9500] px-3 text-[11.5px] font-semibold text-white transition-colors hover:bg-[#e58600]"
              >
                <Download size={12} />
                <span>前往下载安装包</span>
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
