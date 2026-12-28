"use strict";

const { contextBridge, ipcRenderer, webUtils } = require("electron");

/**
 * Synchronously fetch loopback sidecar runtime config at t=0ms so MVT tile URLs,
 * binary buffers, and static assets resolve immediately under app://ultimatedesign/.
 */
let syncRuntimeConfig = null;
try {
  syncRuntimeConfig = ipcRenderer.sendSync("ud:getRuntimeConfigSync");
} catch (_err) {
  syncRuntimeConfig = null;
}

/**
 * Context-isolated Desktop IPC Bridge exposed as `window.udDesktop`
 */
contextBridge.exposeInMainWorld("udDesktop", {
  /**
   * Synchronously available runtime config ({ apiBaseUrl, sessionToken, version, platform, unlockFps, sidecarMode })
   */
  runtimeConfig: syncRuntimeConfig,

  /**
   * Async accessor returning the latest runtime config
   */
  getRuntimeConfig: () => ipcRenderer.invoke("ud:getRuntimeConfig"),
  whenBackendReady: () => ipcRenderer.invoke("ud:whenBackendReady"),

  /**
   * Read & update persistent desktop preferences (e.g., unlockFps high-refresh-rate mode)
   */
  getDesktopPreferences: () => ipcRenderer.invoke("ud:getDesktopPreferences"),
  setDesktopPreferences: (prefs) => ipcRenderer.invoke("ud:setDesktopPreferences", prefs),

  /**
   * Lightweight Hot-Bundle Update APIs (delta frontend/backend overlay + auto-rollback)
   */
  getHotUpdateStatus: () => ipcRenderer.invoke("ud:getHotUpdateStatus"),
  getAutoUpdateState: () => ipcRenderer.invoke("ud:getAutoUpdateState"),
  triggerAutoUpdateCheck: () => ipcRenderer.invoke("ud:triggerAutoUpdateCheck"),
  checkHotUpdate: (options = {}) => ipcRenderer.invoke("ud:checkHotUpdate", options),
  installHotUpdate: (payload = {}) => ipcRenderer.invoke("ud:installHotUpdate", payload),
  installLocalHotBundle: (zipPath = "") => ipcRenderer.invoke("ud:installLocalHotBundle", zipPath),
  downloadFullInstaller: (payload = {}) => ipcRenderer.invoke("ud:downloadFullInstaller", payload),
  cancelFullInstallerDownload: () => ipcRenderer.invoke("ud:cancelFullInstallerDownload"),
  applyStagedInstallerAndRestart: () => ipcRenderer.invoke("ud:applyStagedInstallerAndRestart"),
  rollbackHotBundle: () => ipcRenderer.invoke("ud:rollbackHotBundle"),
  confirmHotBundleBoot: () => ipcRenderer.invoke("ud:confirmHotBundleBoot"),
  relaunchApp: () => ipcRenderer.invoke("ud:relaunchApp"),
  openExternalUrl: (targetUrl) => ipcRenderer.invoke("ud:openExternalUrl", targetUrl),

  /**
   * UrbanDraw Desktop PKCE Authorization & Trusted Alipay Checkout (Main-process safeStorage)
   */
  startUrbanDrawLogin: () => ipcRenderer.invoke("ud:startUrbanDrawLogin"),
  cancelUrbanDrawLogin: () => ipcRenderer.invoke("ud:cancelUrbanDrawLogin"),
  getUrbanDrawAccount: () => ipcRenderer.invoke("ud:getUrbanDrawAccount"),
  disconnectUrbanDraw: () => ipcRenderer.invoke("ud:disconnectUrbanDraw"),
  openTrustedAlipayCheckout: (targetUrl) =>
    ipcRenderer.invoke("ud:openTrustedAlipayCheckout", targetUrl),
  onHotUpdateProgress: (callback) => {
    if (typeof callback !== "function") return () => {};
    const handler = (_event, payload) => callback(payload);
    ipcRenderer.on("ud:hot-update-progress", handler);
    return () => ipcRenderer.removeListener("ud:hot-update-progress", handler);
  },
  onAutoUpdateState: (callback) => {
    if (typeof callback !== "function") return () => {};
    const handler = (_event, payload) => callback(payload);
    ipcRenderer.on("ud:auto-update-state", handler);
    return () => ipcRenderer.removeListener("ud:auto-update-state", handler);
  },

  /**
   * Decoupled Spatial Runtime Pack Bootstrap APIs (slim installer first-launch setup)
   */
  onRuntimeBootstrapState: (callback) => {
    if (typeof callback !== "function") return () => {};
    const handler = (_event, payload) => callback(payload);
    ipcRenderer.on("ud:runtime-bootstrap-state", handler);
    return () => ipcRenderer.removeListener("ud:runtime-bootstrap-state", handler);
  },
  retryRuntimeBootstrap: () => ipcRenderer.invoke("ud:retryRuntimeBootstrap"),
  importLocalRuntimePack: () => ipcRenderer.invoke("ud:importLocalRuntimePack"),

  /**
   * Opens native OS file picker and returns array of absolute file paths
   */
  pickFile: (options = {}) => ipcRenderer.invoke("ud:pickFile", options),

  /**
   * Opens native OS directory picker and returns selected folder path or null
   */
  pickDirectory: (options = {}) => ipcRenderer.invoke("ud:pickDirectory", options),

  /**
   * Opens native OS Save As dialog and returns target file path or null
   */
  saveFileAs: (options = {}) => ipcRenderer.invoke("ud:saveFileAs", options),

  /**
   * Highlights the generated file in Windows Explorer / OS file manager
   */
  openInExplorer: (targetPath) => ipcRenderer.invoke("ud:openInExplorer", targetPath),

  /**
   * Opens or focuses the secondary monitor sc-datav fullscreen cockpit window
   */
  openDatavPopoutWindow: (projectId) =>
    ipcRenderer.invoke("ud:openDatavPopoutWindow", projectId),

  /**
   * Shows native hardware / GPU / DuckDB Spatial / rustworkx diagnostics dialog
   */
  openHardwareDiagnostics: () => ipcRenderer.invoke("ud:openHardwareDiagnostics"),

  /**
   * Subscribe to native Windows menu bar commands (e.g., navigate route, toggle copilot)
   */
  onMenuCommand: (callback) => {
    if (typeof callback !== "function") return () => {};
    const handler = (_event, payload) => callback(payload);
    ipcRenderer.on("ud:menu-command", handler);
    return () => ipcRenderer.removeListener("ud:menu-command", handler);
  },

  /**
   * Whole-window unsaved-settings close guard coordination
   */
  setUnsavedSettingsState: (dirty) => {
    ipcRenderer.send("ud:unsaved-settings-state", Boolean(dirty));
  },
  confirmWindowClose: () => {
    ipcRenderer.send("ud:confirm-window-close");
  },
  cancelWindowClose: () => {
    ipcRenderer.send("ud:cancel-window-close");
  },
  onWindowCloseRequested: (callback) => {
    if (typeof callback !== "function") return () => {};
    const handler = () => callback();
    ipcRenderer.on("ud:window-close-requested", handler);
    return () => ipcRenderer.removeListener("ud:window-close-requested", handler);
  },

  /**
   * Resolves true native filesystem path from a dropped File object
   */
  getPathForFile: (file) => {
    if (!file) return "";
    if (webUtils && typeof webUtils.getPathForFile === "function") {
      try {
        return webUtils.getPathForFile(file) || file.path || "";
      } catch (_err) {
        return file.path || "";
      }
    }
    return file.path || "";
  },
});
