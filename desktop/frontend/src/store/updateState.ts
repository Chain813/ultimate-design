import { useSyncExternalStore } from "react";
import type { UdAutoUpdateState, UdDesktopBridge, UdHotUpdateStatus, UdRuntimeConfig } from "../vite-env";

type Runtime = Pick<UdRuntimeConfig, "version" | "shellVersion" | "hotUpdate"> & { buildCommit?: string };
type Kind = "unknown" | "builtin" | "verified" | "verifying" | "verification-failed" | "staged"
  | "installer-staged" | "rollback-pending" | "rolled-back" | "disabled";
type RestartMode = "" | "hot" | "installer";
type Notice = Pick<
  UdAutoUpdateState,
  | "phase"
  | "latestVersion"
  | "percent"
  | "receivedBytes"
  | "totalBytes"
  | "installerUrl"
  | "installerMirrors"
  | "installerSha256"
  | "installerBytes"
  | "error"
>;

// Match the shell's numeric +hot/-hot ordering, but don't silently coerce corrupt versions to zero.
function version(value?: string) {
  const match = typeof value === "string" && /^v?(\d+)\.(\d+)\.(\d+)(?:[+-]hot\.?(\d+))?$/i.exec(value.trim());
  if (!match) return "";
  const parts = match.slice(1).map(n => Number(n || 0));
  if (!parts.every(Number.isSafeInteger)) return "";
  return parts.slice(0, 3).join(".") + (parts[3] ? "-hot." + parts[3] : "");
}

function newer(a: string, b: string) {
  if (!a || !b) return false;
  const right = b.split(/\.|-hot\./).map(Number);
  const diff = a.split(/\.|-hot\./).map((n, i) => Number(n) - (right[i] || 0));
  return (diff.find(n => n !== 0) ?? 0) > 0;
}

/** runtime.version is the running process. effectiveVersion is the on-disk pointer for next boot.
 * auto.phase can remain "ready" long after confirmation and is never proof of either. */
export function resolveUpdate(runtime?: Runtime, disk?: UdHotUpdateStatus, auto?: UdAutoUpdateState, failed = false) {
  const running = version(runtime?.version);
  const shell = version(runtime?.shellVersion ?? disk?.shellVersion);
  const overlay = newer(running, shell) ? running : running && running === shell ? null : "";
  const hash = runtime?.buildCommit;
  const commit = typeof hash === "string" && /^[a-f0-9]{7,40}$/i.test(hash) ? hash : "";
  const next = version(disk?.effectiveVersion);
  const latest = version(auto?.latestVersion);
  const stagedInst = version(disk?.stagedInstaller?.version);
  const view = (kind: Kind, title: string, detail: string, restartTarget = "", restartMode: RestartMode = restartTarget ? "hot" : "") => {
    let notice: Notice | null = null;
    if (kind === "installer-staged") {
      const bytes = Number(disk?.stagedInstaller?.bytes || 0);
      notice = {
        phase: "installer-ready",
        latestVersion: stagedInst,
        percent: 100,
        receivedBytes: bytes,
        totalBytes: bytes,
        installerUrl: "",
        installerMirrors: [],
        installerSha256: disk?.stagedInstaller?.sha256 || "",
        installerBytes: bytes,
        error: "",
      };
    } else if (kind === "staged") {
      notice = { phase: "ready", latestVersion: next, percent: 100, installerUrl: "", installerMirrors: [], error: "" };
    } else if ((kind === "verified" || kind === "builtin" || kind === "rolled-back" || kind === "disabled")
      && newer(latest, running)
      && (auto?.phase === "downloading" || auto?.phase === "installer-downloading" || auto?.phase === "installer-required")) {
      const percent = Math.max(0, Math.min(100, Math.round(Number(auto.percent) || 0)));
      notice = {
        phase: auto.phase,
        latestVersion: latest,
        percent,
        receivedBytes: Number(auto.receivedBytes || 0),
        totalBytes: Number(auto.totalBytes || auto.installerBytes || 0),
        installerUrl: auto.installerUrl || "",
        installerMirrors: Array.isArray(auto.installerMirrors) ? auto.installerMirrors : [],
        installerSha256: auto.installerSha256 || "",
        installerBytes: Number(auto.installerBytes || 0),
        error: auto.error || "",
      };
    }
    const stamp = restartMode === "installer" ? disk?.stagedInstaller?.stagedAt : disk?.installedAt;
    const restartKey = restartTarget && [kind, restartMode, restartTarget, stamp].join(":");
    return { kind, title, detail, running, shell, overlay, commit, restartTarget, restartMode, restartKey, notice,
      canDisable: kind !== "unknown" && disk?.hotUpdateActive === true, feedUrl: disk?.feedUrl || "" };
  };
  const unknown = () => view("unknown", "状态未确认", "暂时无法核对运行版本与更新记录。请刷新状态后再操作。");
  if (!running || !shell || !next || !disk || version(disk.shellVersion) !== shell
    || newer(shell, running) || typeof disk.verified !== "boolean") return unknown();

  if (
    stagedInst &&
    newer(stagedInst, running) &&
    newer(stagedInst, shell) &&
    typeof disk.stagedInstaller?.sha256 === "string" &&
    /^[a-f0-9]{64}$/i.test(disk.stagedInstaller.sha256) &&
    Number(disk.stagedInstaller.bytes) > 0
  ) {
    return view(
      "installer-staged",
      "完整更新已就绪 · 待重启",
      `v${stagedInst} 完整安装包已下载并通过 SHA-256 校验。请先保存工作并等待任务结束，点击「重启并更新」即可自动完成升级。`,
      stagedInst,
      "installer"
    );
  }

  if (disk.hotUpdateActive === true) {
    if (!newer(next, shell) || disk.lastDisabledReason) return unknown();
    if (newer(next, running) && !disk.verified) {
      return view("staged", "已暂存 · 待重启", `v${next} 尚未运行。请先保存工作并等待任务结束，下次启动时加载并验证。`, next);
    }
    if (running !== next) return unknown();
    // A local ZIP can replace the same version while this process is alive.
    const initial = runtime?.hotUpdate;
    if (initial?.hotUpdateActive && version(initial.effectiveVersion) === running) {
      if (initial.installedAt && disk.installedAt && initial.installedAt !== disk.installedAt) {
        if (!disk.verified && Date.parse(disk.installedAt) > Date.parse(initial.installedAt)) {
          return view("staged", "同版本更新包已暂存", "当前进程尚未切换。请先保存工作，下次启动时加载并验证新包。", next);
        }
        return unknown();
      }
      if (initial.verified && !disk.verified) return unknown();
    }
    if (failed) return view("verification-failed", "启动验证未通过", "未能确认本次启动。请检查后端状态，或选择下次启动使用内置版。");
    if (disk.verified) return view("verified", "已通过启动验证", "当前热更新已在运行，无需为此版本重启。");
    return view("verifying", "等待启动验证", "当前热更新已加载，尚未收到启动验证结果。");
  }
  if (disk.hotUpdateActive !== false || next !== shell || disk.verified) return unknown();
  const reason = disk.lastDisabledReason;
  if (overlay) {
    return reason === "manual-user-rollback"
      ? view("rollback-pending", "待切回内置版", `当前仍运行 v${running}。保存工作后，下次启动将使用内置版 v${shell}。`, shell)
      : unknown();
  }
  if (reason === "auto-rollback-after-boot-failure") {
    return view("rolled-back", "已自动回退", "热更新多次启动未通过验证，本次启动已使用内置版。");
  }
  if (reason === "manual-user-rollback") return view("rolled-back", "已切回内置版", "热更新已停用，本次启动使用内置版。");
  if (reason && reason !== "superseded-by-bundled-shell") {
    const causes: Record<string, string> = {
      "missing-bundle-dir": "更新包目录不存在", "empty-bundle-payload": "更新包缺少有效内容",
      "shell-too-old": "当前内置程序不满足更新包要求，需完整安装包",
    };
    return view("disabled", "更新包已停用", (causes[reason] || "未能加载更新包") + "。当前使用内置版。");
  }
  return view("builtin", "运行内置版", "本次启动未加载热更新。");
}

async function read<T>(request: () => Promise<T> | T | undefined) {
  try { return await request(); } catch { return undefined; }
}

export function createUpdateMonitor(getBridge: () => UdDesktopBridge | undefined) {
  const listeners = new Set<() => void>();
  let snapshot = resolveUpdate();
  let revision = 0;
  let failed = false;
  let unsubscribe: (() => void) | undefined;
  let runtime: Runtime | undefined;
  let disk: UdHotUpdateStatus | undefined;

  const publish = (auto?: UdAutoUpdateState) => {
    snapshot = resolveUpdate(runtime, disk, auto, failed);
    listeners.forEach(listener => listener());
    return snapshot;
  };

  async function refresh(event?: UdAutoUpdateState) {
    const id = ++revision;
    const bridge = getBridge();
    const [config, pointer, auto] = await Promise.all([
      read<Runtime>(() => bridge?.runtimeConfig ?? bridge?.getRuntimeConfig?.()),
      read(() => bridge?.getHotUpdateStatus?.()),
      read(() => event ?? bridge?.getAutoUpdateState?.()),
    ]);
    if (id !== revision) return snapshot;
    // Keep only display fields. Do not cache the session token in renderer state.
    runtime = config && { version: config.version, shellVersion: config.shellVersion, hotUpdate: config.hotUpdate, buildCommit: config.buildCommit };
    disk = pointer;
    return publish(auto);
  }

  function subscribe(listener: () => void) {
    listeners.add(listener);
    if (listeners.size === 1) {
      unsubscribe = getBridge()?.onAutoUpdateState?.(event => {
        if ((event.phase === "downloading" || event.phase === "installer-downloading") && runtime && disk) {
          revision++;
          publish(event);
        } else void refresh(event);
      });
      void refresh();
    }
    return () => {
      listeners.delete(listener);
      if (!listeners.size) { unsubscribe?.(); unsubscribe = undefined; revision++; }
    };
  }

  async function confirmBoot(backendReady = true) {
    if (!backendReady) {
      failed = true;
      await refresh();
      return;
    }
    const bridge = getBridge();
    // Older shells confirm whatever record is on disk, not necessarily what this renderer loaded.
    if (!bridge?.confirmHotBundleBoot) return;
    const [live, pointer] = await Promise.all([
      read<Runtime>(() => bridge.runtimeConfig ?? bridge.getRuntimeConfig?.()),
      read(() => bridge.getHotUpdateStatus?.()),
    ]);
    if (resolveUpdate(live, pointer).kind === "verifying") {
      failed = (await read(() => bridge.confirmHotBundleBoot?.())) !== true;
    }
    await refresh();
  }

  return { subscribe, refresh, confirmBoot, getSnapshot: () => snapshot };
}

export const updateMonitor = createUpdateMonitor(() => window.udDesktop);
export const useUpdateState = () => useSyncExternalStore(updateMonitor.subscribe, updateMonitor.getSnapshot);

export async function startInAppInstallerDownload(payload: {
  installerUrl: string;
  installerMirrors?: string[];
  installerSha256?: string;
  installerBytes?: number;
  latestVersion?: string;
  notes?: string;
}) {
  const desktop = window.udDesktop;
  if (!desktop?.downloadFullInstaller) {
    throw new Error("当前运行环境不支持客户端内下载完整安装包");
  }
  const result = await desktop.downloadFullInstaller({
    installerUrl: payload.installerUrl,
    installerMirrors: payload.installerMirrors,
    expectedSha256: payload.installerSha256,
    expectedBytes: payload.installerBytes,
    latestVersion: payload.latestVersion,
    notes: payload.notes,
  });
  await updateMonitor.refresh();
  return result;
}

export async function cancelInAppInstallerDownload() {
  const desktop = window.udDesktop;
  if (!desktop?.cancelFullInstallerDownload) return;
  await read(() => desktop.cancelFullInstallerDownload?.());
  await updateMonitor.refresh();
}

export async function requestUpdateRestart() {
  const { restartTarget: target, restartKey, restartMode } = updateMonitor.getSnapshot();
  const desktop = window.udDesktop;
  if (!target) return;
  if (restartMode === "installer") {
    if (!desktop?.applyStagedInstallerAndRestart) return;
    if (!window.confirm(`重启会中断正在运行的任务。请先保存工作并等待任务结束。现在重启并自动安装 v${target} 吗？`)) return;
    if ((await updateMonitor.refresh()).restartKey !== restartKey) return;
    const res = await read(() => desktop.applyStagedInstallerAndRestart?.());
    if (!res || res.ok !== true) {
      window.alert(res?.error || "无法启动更新安装程序。请保存工作后重试。");
    }
    return;
  }
  if (!desktop?.relaunchApp) return;
  if (!window.confirm(`重启会中断正在运行的任务。请先保存工作并等待任务结束。现在重启以加载 v${target} 吗？`)) return;
  if ((await updateMonitor.refresh()).restartKey !== restartKey) return;
  if (!await read(() => desktop.relaunchApp?.())) window.alert("无法请求重启。请保存工作后手动重新打开应用。");
}
