import { useEffect, useState } from "react";
import { Download, RefreshCw, Sparkles, X } from "lucide-react";
import {
  cancelInAppInstallerDownload,
  requestUpdateRestart,
  startInAppInstallerDownload,
  useUpdateState,
} from "../../store/updateState";

function formatMb(bytes?: number) {
  if (!bytes || bytes <= 0) return "";
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** Only the shared runtime/disk comparison can offer a restart. */
export function AutoUpdateBanner() {
  const { notice: state } = useUpdateState();
  const [dismissedKey, setDismissedKey] = useState<string>("");
  const [bannerError, setBannerError] = useState<string>("");

  const key = state ? `${state.phase}:${state.latestVersion}` : "";
  useEffect(() => {
    setBannerError("");
  }, [key]);

  if (!state) return null;

  if (dismissedKey === key) return null;

  const versionLabel = state.latestVersion
    ? (state.latestVersion.startsWith("v") ? state.latestVersion : `v${state.latestVersion}`)
    : "新版本";
  const percent = Math.max(0, Math.min(100, Math.round(state.percent || 0)));
  const isDownloading = state.phase === "downloading" || state.phase === "installer-downloading";
  const isReady = state.phase === "ready" || state.phase === "installer-ready";
  const canInAppInstaller = Boolean(
    state.phase === "installer-required" &&
      state.installerUrl &&
      state.installerSha256 &&
      window.udDesktop?.downloadFullInstaller &&
      window.udDesktop?.runtimeConfig?.platform === "win32"
  );
  const canRestart =
    state.phase === "installer-ready"
      ? Boolean(window.udDesktop?.applyStagedInstallerAndRestart)
      : Boolean(window.udDesktop?.relaunchApp);

  const handleInAppDownload = async () => {
    if (!state.installerUrl) return;
    setBannerError("");
    try {
      await startInAppInstallerDownload({
        installerUrl: state.installerUrl,
        installerMirrors: state.installerMirrors,
        installerSha256: state.installerSha256,
        installerBytes: state.installerBytes,
        latestVersion: state.latestVersion,
      });
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="auto-update-banner"
      className="fixed bottom-4 right-4 z-50 w-[348px] max-w-[calc(100vw-2rem)] rounded-2xl border border-black/[0.08] bg-white/92 p-3.5 text-[#1d1d1f] shadow-[0_14px_40px_rgba(15,23,42,0.16)] backdrop-blur-xl"
    >
      <div className="flex items-start gap-2.5">
        <div
          className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl ${
            isReady
              ? "bg-[#34C759]/15 text-[#1e8e3e]"
              : state.phase === "installer-required"
                ? "bg-[#FF9500]/15 text-[#b25000]"
                : "bg-[#0071E3]/12 text-[#0071E3]"
          }`}
        >
          {isDownloading ? (
            <RefreshCw size={15} className="animate-spin" />
          ) : isReady ? (
            <Sparkles size={15} />
          ) : (
            <Download size={15} />
          )}
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-2">
            <div className="truncate text-[12.5px] font-semibold leading-tight">
              {state.phase === "downloading" && `发现新版本 ${versionLabel}，正在自动下载`}
              {state.phase === "installer-downloading" && `正在客户端内下载 ${versionLabel}`}
              {state.phase === "ready" && `${versionLabel} 已暂存，待下次启动验证`}
              {state.phase === "installer-ready" && `${versionLabel} 已就绪，重启即可自动更新`}
              {state.phase === "installer-required" &&
                (canInAppInstaller
                  ? `发现大版本 ${versionLabel}（支持客户端内一键更新）`
                  : `发现新版本 ${versionLabel}（需完整安装包）`)}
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

          {isDownloading && (
            <div className="mt-2 space-y-1.5">
              <div className="flex items-center justify-between text-[11px] text-[#6e6e73] ud-tabular">
                <span>
                  {state.phase === "installer-downloading" && state.totalBytes
                    ? `${formatMb(state.receivedBytes) || "0.0 MB"} / ${formatMb(state.totalBytes)}`
                    : "后台自动拉取更新包，不影响当前操作"}
                </span>
                <span className="font-semibold text-[#0071E3]">{percent}%</span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-black/[0.07]">
                <div
                  className="h-full rounded-full bg-[#0071E3] transition-all duration-200"
                  style={{ width: `${Math.max(4, percent)}%` }}
                />
              </div>
              {state.phase === "installer-downloading" && window.udDesktop?.cancelFullInstallerDownload && (
                <div className="flex justify-end">
                  <button
                    type="button"
                    onClick={() => void cancelInAppInstallerDownload()}
                    className="text-[11px] font-medium text-[#6e6e73] hover:text-[#1d1d1f]"
                  >
                    暂停 / 取消
                  </button>
                </div>
              )}
            </div>
          )}

          {isReady && (
            <div className="mt-2 flex items-center gap-2">
              {canRestart && (
                <button
                  type="button"
                  data-testid="banner-restart-update-btn"
                  onClick={() => void requestUpdateRestart()}
                  className="inline-flex h-7 items-center gap-1 rounded-full bg-[#0071E3] px-3 text-[11.5px] font-semibold text-white transition-colors hover:bg-[#0077ed]"
                >
                  <Download size={12} />
                  <span>{state.phase === "installer-ready" ? "重启并自动更新" : "重启应用"}</span>
                </button>
              )}
              <button
                type="button"
                onClick={() => setDismissedKey(key)}
                className="inline-flex h-7 items-center rounded-full px-2.5 text-[11.5px] font-medium text-[#6e6e73] transition-colors hover:bg-black/[0.05] hover:text-[#1d1d1f]"
              >
                稍后
              </button>
            </div>
          )}

          {state.phase === "installer-required" && state.installerUrl && (
            <div className="mt-2 space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                {canInAppInstaller ? (
                  <button
                    type="button"
                    data-testid="banner-inapp-installer-btn"
                    onClick={() => void handleInAppDownload()}
                    className="inline-flex h-7 items-center gap-1 rounded-full bg-[#0071E3] px-3 text-[11.5px] font-semibold text-white transition-colors hover:bg-[#0077ed]"
                  >
                    <Download size={12} />
                    <span>
                      {state.installerBytes
                        ? `客户端内更新 (${formatMb(state.installerBytes)})`
                        : "客户端内下载并更新"}
                    </span>
                  </button>
                ) : (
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
                    <span>下载安装包（国内直连）</span>
                  </button>
                )}
                {canInAppInstaller && (
                  <button
                    type="button"
                    onClick={() => {
                      if (state.installerUrl) {
                        void window.udDesktop?.openExternalUrl?.(state.installerUrl);
                      }
                    }}
                    className="inline-flex h-7 items-center rounded-full px-2.5 text-[11.5px] font-medium text-[#6e6e73] transition-colors hover:bg-black/[0.05] hover:text-[#1d1d1f]"
                  >
                    浏览器下载
                  </button>
                )}
                {!canInAppInstaller && state.installerMirrors?.[0] && (
                  <button
                    type="button"
                    onClick={() => {
                      const fallback = state.installerMirrors?.[0];
                      if (fallback) {
                        void window.udDesktop?.openExternalUrl?.(fallback);
                      }
                    }}
                    className="inline-flex h-7 items-center rounded-full px-2.5 text-[11.5px] font-medium text-[#6e6e73] transition-colors hover:bg-black/[0.05] hover:text-[#1d1d1f]"
                  >
                    备用源
                  </button>
                )}
              </div>
              {(bannerError || state.error) && (
                <div className="text-[11px] text-[#d70015]">{bannerError || state.error}</div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
