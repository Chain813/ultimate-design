"use strict";

const {
  app,
  BrowserWindow,
  Menu,
  ipcMain,
  dialog,
  shell,
  protocol,
  screen,
  session,
  safeStorage,
  nativeTheme,
  net: electronNet,
} = require("electron");
const path = require("path");
const fs = require("fs");
const net = require("net");
const http = require("http");
const crypto = require("crypto");
const { pathToFileURL } = require("url");
const { spawn, execSync } = require("child_process");
const hotUpdater = require("./hotUpdater.cjs");
const casUpdater = require("./casUpdater.cjs");
const runtimeManager = require("./runtimeManager.cjs");
const urbanDrawAuth = require("./urbanDrawAuth.cjs");
const updateVerify = require("./updateVerify.cjs");
const { createWindowCloseGuard } = require("./closeGuard.cjs");

// ============================================================================
// 1. Pre-Ready GPU & High-Refresh-Rate Engine Configuration
// ============================================================================

/**
 * Register privileged desktop protocol `app://ultimatedesign/` BEFORE app ready.
 * Gives bundled frontend static files (inside app.asar) native 0ms disk boot,
 * real secure origin, full WebGL2/Worker support, and zero browser URL feel.
 */
protocol.registerSchemesAsPrivileged([
  {
    scheme: "app",
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      corsEnabled: true,
      stream: true,
      allowServiceWorkers: true,
    },
  },
]);

/**
 * Resolve workspace root cleanly in both packaged (.exe) and dev modes.
 * Walks upward from app directory / executable directory to locate project root
 * containing `desktop/backend` or `data/gis` (portable-first design).
 */
function resolveWorkspaceRoot() {
  const candidates = [];
  if (process.env.UD_WORKSPACE_ROOT) {
    candidates.push(path.resolve(process.env.UD_WORKSPACE_ROOT));
  }
  if (app.isPackaged) {
    const exeDir = path.dirname(process.execPath);
    candidates.push(
      path.join(process.resourcesPath, "workspace"),
      exeDir,
      path.resolve(exeDir, ".."),
      path.resolve(exeDir, "..", ".."),
      path.resolve(exeDir, "..", "..", ".."),
      process.resourcesPath
    );
  }
  candidates.push(
    path.resolve(__dirname, "..", ".."),
    process.cwd()
  );

  for (const dir of candidates) {
    try {
      if (
        fs.existsSync(path.join(dir, "desktop", "backend", "main.py")) ||
        fs.existsSync(path.join(dir, "resources", "sidecar", "ud-sidecar.exe")) ||
        fs.existsSync(path.join(dir, "data", "gis"))
      ) {
        return dir;
      }
    } catch (_err) {
      // ignore permission errors
    }
  }
  return path.resolve(__dirname, "..", "..");
}

function resolveWritableUserDataDir() {
  if (process.env.UD_USER_DATA_DIR) {
    return path.resolve(process.env.UD_USER_DATA_DIR);
  }
  const bundledWs = path.join(process.resourcesPath || "", "workspace");
  if (app.isPackaged && fs.existsSync(bundledWs)) {
    const dir = path.join(app.getPath("userData"), "workspace");
    try {
      fs.mkdirSync(dir, { recursive: true });
    } catch (_err) {
      // ignore
    }
    return dir;
  }
  return "";
}

function resolvePreferencesPath() {
  try {
    const userDir = app.getPath("userData");
    fs.mkdirSync(userDir, { recursive: true });
    return path.join(userDir, "desktop-prefs.json");
  } catch (_err) {
    return path.join(resolveWorkspaceRoot(), "output", "desktop-prefs.json");
  }
}

function loadDesktopPreferences() {
  const defaults = {
    unlockFps: false, // Default: native display VSync (60/120/144/165/240Hz); true: unlimited FPS
    windowBounds: { width: 1600, height: 980 },
    hotUpdateFeedUrl: hotUpdater.DEFAULT_HOT_UPDATE_FEED_URL,
    autoUpdateEnabled: true,
  };
  try {
    const prefPath = resolvePreferencesPath();
    if (fs.existsSync(prefPath)) {
      const parsed = JSON.parse(fs.readFileSync(prefPath, "utf-8"));
      return {
        ...defaults,
        ...parsed,
        // Never allow persisted preferences to hijack the built-in trusted update feed
        hotUpdateFeedUrl: hotUpdater.DEFAULT_HOT_UPDATE_FEED_URL,
      };
    }
  } catch (_err) {
    // ignore corrupt prefs
  }
  return defaults;
}

function saveDesktopPreferences(patch) {
  const safePatch = patch && typeof patch === "object" ? { ...patch } : {};
  delete safePatch.hotUpdateFeedUrl;
  const next = {
    ...desktopPrefs,
    ...safePatch,
    hotUpdateFeedUrl: hotUpdater.DEFAULT_HOT_UPDATE_FEED_URL,
  };
  desktopPrefs = next;
  try {
    const prefPath = resolvePreferencesPath();
    fs.mkdirSync(path.dirname(prefPath), { recursive: true });
    fs.writeFileSync(prefPath, JSON.stringify(next, null, 2), "utf-8");
  } catch (_err) {
    // ignore write failure
  }
  return next;
}

let desktopPrefs = loadDesktopPreferences();

// Enable WebGL without overriding Chromium's driver compatibility checks or rasterization defaults.
app.commandLine.appendSwitch("enable-webgl");

// Optional: Unlock VSync frame-rate ceiling for uncapped GPU benchmarking / max responsiveness
if (desktopPrefs.unlockFps) {
  app.commandLine.appendSwitch("disable-frame-rate-limit");
  app.commandLine.appendSwitch("disable-gpu-vsync");
}

// ============================================================================
// 2. Single-Instance Lock (Protects DuckDB ACID file locks from duplicate launch)
// ============================================================================

const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  app.quit();
}

const repoRoot = resolveWorkspaceRoot();
let activeHotBundle = null;
let activeRuntime = null;
let activeRuntimeManifest = null;
let runtimeBootstrapAbortController = null;
let runtimeBootstrapInFlight = false;
let runtimeBootstrapHasCustomProtocol = false;
let autoUpdateState = {
  phase: "idle",
  currentVersion: "",
  shellVersion: "",
  latestVersion: "",
  percent: 0,
  receivedBytes: 0,
  totalBytes: 0,
  notes: "",
  installerUrl: "",
  installerMirrors: [],
  installerSha256: "",
  installerBytes: 0,
  hotBundleBytes: 0,
  error: "",
};
let autoUpdatePromise = null;
let lastVerifiedHotUpdate = null;
let installerDownloadPromise = null;
let installerDownloadAbortController = null;
let installerApplyInFlight = false;
let gatewayProc = null;
let gatewayReady = false;
let sidecarProc = null;
let sidecarPort = 0;
let pythonBackendPort = 0;
let sidecarHealth = Promise.resolve(true);
let pythonSidecarHealth = Promise.resolve(true);
let sidecarMode = "winpython";
const sessionToken = crypto.randomBytes(32).toString("hex");
let mainWindow = null;
let datavPopoutWindow = null;
let isQuitting = false;

function saveMainWindowBounds(win) {
  try {
    if (win && !win.isDestroyed() && !win.isMinimized()) {
      const bounds = win.getBounds();
      saveDesktopPreferences({
        windowBounds: { width: bounds.width, height: bounds.height },
      });
    }
  } catch (_err) {
    // ignore
  }
}

const windowCloseGuard = createWindowCloseGuard({
  getWindow: () => mainWindow,
  onSaveWindowBounds: saveMainWindowBounds,
  onQuitProceed: () => {
    isQuitting = true;
    urbanDrawAuthManager.cleanup();
    stopSidecar();
  },
  onRequestAppQuit: () => {
    app.quit();
  },
});

const urbanDrawAuthManager = urbanDrawAuth.createUrbanDrawAuthManager({
  app,
  shell,
  safeStorage,
  fetchImpl: (...args) =>
    electronNet && typeof electronNet.fetch === "function"
      ? electronNet.fetch(...args)
      : globalThis.fetch(...args),
  getSidecarPort: () => sidecarPort,
  getSessionToken: () => sessionToken,
  onFocusMainWindow: () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  },
});

/**
 * Resolve bundled frontend dist directory (works inside app.asar AND dev tree)
 */
function resolveFrontendDistDir() {
  const candidates = app.isPackaged
    ? [
        path.join(__dirname, "frontend-dist"),
        path.join(process.resourcesPath || "", "frontend-dist"),
        path.join(repoRoot, "desktop", "frontend", "dist"),
      ]
    : [
        path.join(repoRoot, "desktop", "frontend", "dist"),
        path.join(__dirname, "frontend-dist"),
        path.join(process.resourcesPath || "", "frontend-dist"),
      ];
  for (const dir of candidates) {
    if (dir && fs.existsSync(path.join(dir, "index.html"))) {
      return dir;
    }
  }
  return null;
}

/**
 * Resolve application window icon
 */
function resolveAppIcon() {
  const candidates = [
    path.join(__dirname, "build", "icon.ico"),
    path.join(__dirname, "build", "icon.png"),
    path.join(process.resourcesPath || "", "icon.ico"),
    path.join(repoRoot, "desktop", "electron", "build", "icon.ico"),
  ];
  for (const candidate of candidates) {
    if (candidate && fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return undefined;
}

/**
 * Discover prebuilt Rust Fast-Boot Local Gateway (`ud-gateway.exe` / `ud-gateway`).
 * Priority: active hot-update workspace -> packaged resources/workspace -> dev repoRoot.
 */
function discoverRustGatewayBinary() {
  const exeName = process.platform === "win32" ? "ud-gateway.exe" : "ud-gateway";
  const candidates = [];
  if (activeHotBundle && activeHotBundle.workspaceDir) {
    candidates.push(
      path.join(activeHotBundle.workspaceDir, "native", "ud_fast_gateway", "bin", exeName)
    );
  }
  if (process.resourcesPath) {
    candidates.push(
      path.join(process.resourcesPath, "workspace", "native", "ud_fast_gateway", "bin", exeName)
    );
  }
  candidates.push(path.join(repoRoot, "native", "ud_fast_gateway", "bin", exeName));

  for (const binPath of candidates) {
    try {
      if (binPath && fs.existsSync(binPath) && fs.statSync(binPath).isFile()) {
        return binPath;
      }
    } catch (_err) {
      // ignore stat/permission errors
    }
  }
  return null;
}

/**
 * 3-Tier Future-Proof Sidecar Discovery:
 *  Tier 1: Compiled standalone C/Nuitka native binary (`resources/sidecar/ud-sidecar.exe`)
 *  Tier 2: Bundled portable Python runtime (`resources/runtime/python/python.exe` or `<repo>/WinPython/python/python.exe`)
 *  Tier 3: `UD_PYTHON_PATH` env var or system `python`
 */
function discoverSidecarCommand(port) {
  const exeDir = app.isPackaged ? path.dirname(process.execPath) : repoRoot;

  // Tier 1: Nuitka compiled native binary sidecar
  const nativeCandidates = [
    path.join(process.resourcesPath || "", "sidecar", "ud-sidecar.exe"),
    path.join(exeDir, "sidecar", "ud-sidecar.exe"),
    path.join(repoRoot, "release", "sidecar", "ud-sidecar.exe"),
  ];
  for (const binPath of nativeCandidates) {
    if (binPath && fs.existsSync(binPath)) {
      sidecarMode = "nuitka-native";
      return {
        command: binPath,
        args: ["--host", "127.0.0.1", "--port", String(port)],
      };
    }
  }

  // Tier 2: Decoupled runtime pack or bundled portable Python / WinPython
  if (activeRuntime && activeRuntime.pythonExe && fs.existsSync(activeRuntime.pythonExe)) {
    sidecarMode = activeRuntime.mode === "runtime-pack" ? "runtime-pack-python" : "embedded-python";
    return {
      command: activeRuntime.pythonExe,
      args: [
        "-m",
        "uvicorn",
        "desktop.backend.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        String(port),
      ],
    };
  }

  const pythonCandidates = [
    path.join(process.resourcesPath || "", "runtime", "python", "python.exe"),
    path.join(exeDir, "WinPython", "python", "python.exe"),
    path.join(repoRoot, "WinPython", "python", "python.exe"),
    process.env.UD_PYTHON_PATH || "",
  ];
  for (const pyPath of pythonCandidates) {
    if (pyPath && fs.existsSync(pyPath)) {
      sidecarMode = pyPath.includes("WinPython") ? "winpython-portable" : "embedded-python";
      return {
        command: pyPath,
        args: [
          "-m",
          "uvicorn",
          "desktop.backend.main:app",
          "--host",
          "127.0.0.1",
          "--port",
          String(port),
        ],
      };
    }
  }

  // Tier 3: System python fallback
  sidecarMode = "system-python";
  return {
    command: "python",
    args: [
      "-m",
      "uvicorn",
      "desktop.backend.main:app",
      "--host",
      "127.0.0.1",
      "--port",
      String(port),
    ],
  };
}

function allocateFreeLoopbackPort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const addr = srv.address();
      const port = typeof addr === "object" && addr ? addr.port : 8765;
      srv.close(() => resolve(port));
    });
  });
}

async function allocateDistinctLoopbackPorts(count = 2) {
  const servers = [];
  const ports = [];
  try {
    for (let i = 0; i < count; i += 1) {
      const srv = await new Promise((resolve, reject) => {
        const s = net.createServer();
        s.unref();
        s.on("error", reject);
        s.listen(0, "127.0.0.1", () => resolve(s));
      });
      servers.push(srv);
      const addr = srv.address();
      ports.push(typeof addr === "object" && addr ? addr.port : 8765 + i);
    }
  } finally {
    await Promise.all(
      servers.map(
        (s) =>
          new Promise((resolve) => {
            try {
              s.close(() => resolve());
            } catch (_err) {
              resolve();
            }
          })
      )
    );
  }
  return ports;
}

function waitForSidecarHealth(portOrGetter, timeoutMs = 45000) {
  const startTime = Date.now();

  return new Promise((resolve, reject) => {
    const check = () => {
      if (isQuitting) {
        return reject(new Error("Application is quitting"));
      }
      const targetPort = typeof portOrGetter === "function" ? portOrGetter() : portOrGetter;
      const healthUrl = `http://127.0.0.1:${targetPort}/api/v1/system/health`;
      const req = http.get(healthUrl, { timeout: 1000 }, (res) => {
        res.resume();
        if (res.statusCode === 200) {
          resolve(true);
        } else if (Date.now() - startTime >= timeoutMs) {
          reject(new Error(`Sidecar health returned HTTP ${res.statusCode}`));
        } else {
          setTimeout(check, 40);
        }
      });

      req.on("error", () => {
        if (Date.now() - startTime >= timeoutMs) {
          reject(new Error("等待本地空间计算内核就绪超时 (45s)"));
        } else {
          setTimeout(check, 40);
        }
      });

      req.on("timeout", () => req.destroy());
    };

    check();
  });
}

function spawnSidecar(port, options = {}) {
  const gatewayBin = options.gatewayBin || null;
  const backendPort = Number(options.backendPort || 0) || port;
  const pythonPort = gatewayBin ? backendPort : port;
  const { command, args } = discoverSidecarCommand(pythonPort);
  const writableUserDir = resolveWritableUserDataDir();
  const bundledDuckdbExt =
    (activeRuntime && activeRuntime.duckdbExtDir && fs.existsSync(activeRuntime.duckdbExtDir)
      ? activeRuntime.duckdbExtDir
      : "") || path.join(process.resourcesPath || "", "runtime", "duckdb_extensions");
  const pythonPathEntries = [];
  if (activeHotBundle && activeHotBundle.workspaceDir && fs.existsSync(activeHotBundle.workspaceDir)) {
    pythonPathEntries.push(activeHotBundle.workspaceDir);
  }
  pythonPathEntries.push(repoRoot);

  if (gatewayBin) {
    sidecarMode = `rust-gateway+${sidecarMode}`;
    const gatewayEnv = {
      ...process.env,
      UD_HOST: "127.0.0.1",
      UD_PORT: String(port),
      UD_BACKEND_PORT: String(backendPort),
      UD_SESSION_TOKEN: sessionToken,
      UD_PARENT_PID: String(process.pid),
      UD_WORKSPACE_ROOT: repoRoot,
      ...(activeHotBundle?.workspaceDir ? { UD_HOT_WORKSPACE_DIR: activeHotBundle.workspaceDir } : {}),
      ...(writableUserDir ? { UD_USER_DATA_DIR: writableUserDir } : {}),
    };
    gatewayProc = spawn(
      gatewayBin,
      ["--host", "127.0.0.1", "--port", String(port), "--backend-port", String(backendPort)],
      {
        cwd: repoRoot,
        env: gatewayEnv,
        windowsHide: true,
        stdio: ["ignore", "pipe", "pipe"],
      }
    );
    if (gatewayProc.stdout) {
      gatewayProc.stdout.on("data", (chunk) => {
        if (!app.isPackaged) {
          process.stdout.write(`[UD-Gateway] ${chunk.toString()}`);
        }
      });
    }
    if (gatewayProc.stderr) {
      gatewayProc.stderr.on("data", (chunk) => {
        if (!app.isPackaged) {
          process.stderr.write(`[UD-Gateway] ${chunk.toString()}`);
        }
      });
    }
    gatewayReady = false;
    const fallbackToDirectPython = () => {
      if (!gatewayReady && !isQuitting && pythonBackendPort > 0 && sidecarPort !== pythonBackendPort) {
        sidecarPort = pythonBackendPort;
        sidecarMode = sidecarMode.replace(/^rust-gateway\+/, "");
      }
    };
    gatewayProc.on("error", (err) => {
      gatewayProc = null;
      fallbackToDirectPython();
      if (!isQuitting && !app.isPackaged) {
        console.error(`[UD-Gateway] spawn error: ${err.message || String(err)}`);
      }
    });
    gatewayProc.on("exit", (code, signal) => {
      gatewayProc = null;
      fallbackToDirectPython();
      if (!isQuitting && !app.isPackaged) {
        console.log(`[UD-Gateway] exited (code=${code}, signal=${signal})`);
      }
    });
  }

  const env = {
    ...process.env,
    PYTHONNOUSERSITE: "1",
    PYTHONUTF8: "1",
    PYTHONPATH: pythonPathEntries.join(path.delimiter),
    UD_SESSION_TOKEN: sessionToken,
    UD_PARENT_PID: String(process.pid),
    UD_PORT: String(pythonPort),
    UD_WORKSPACE_ROOT: repoRoot,
    ...(writableUserDir ? { UD_USER_DATA_DIR: writableUserDir } : {}),
    ...(fs.existsSync(bundledDuckdbExt) ? { UD_DUCKDB_EXT_DIR: bundledDuckdbExt } : {}),
  };

  sidecarProc = spawn(command, args, {
    cwd: repoRoot,
    env,
    windowsHide: true,
    stdio: ["ignore", "pipe", "pipe"],
  });

  if (sidecarProc.stdout) {
    sidecarProc.stdout.on("data", (chunk) => {
      if (!app.isPackaged) {
        process.stdout.write(`[UD-Sidecar] ${chunk.toString()}`);
      }
    });
  }
  if (sidecarProc.stderr) {
    sidecarProc.stderr.on("data", (chunk) => {
      if (!app.isPackaged) {
        process.stderr.write(`[UD-Sidecar] ${chunk.toString()}`);
      }
    });
  }
  sidecarProc.on("exit", (code, signal) => {
    sidecarProc = null;
    if (!isQuitting && !app.isPackaged) {
      console.log(`[UD-Sidecar] exited (code=${code}, signal=${signal})`);
    }
  });
}

function killChildProcess(proc) {
  if (!proc || !proc.pid) {
    return;
  }
  const pid = proc.pid;
  try {
    if (process.platform === "win32") {
      execSync(`taskkill /PID ${pid} /T /F`, { stdio: "ignore", windowsHide: true });
    } else {
      process.kill(pid, "SIGTERM");
    }
  } catch (_err) {
    // Already exited
  }
}

function stopSidecar() {
  const gw = gatewayProc;
  gatewayProc = null;
  const py = sidecarProc;
  sidecarProc = null;
  killChildProcess(gw);
  killChildProcess(py);
}

function getRuntimeConfigObject() {
  const primaryDisplay = screen.getPrimaryDisplay();
  const shellVersion = app.getVersion();
  const hotUpdateStatus = hotUpdater.getHotUpdateStatusSnapshot(
    app.getPath("userData"),
    shellVersion,
    desktopPrefs.hotUpdateFeedUrl
  );
  return {
    apiBaseUrl: `http://127.0.0.1:${sidecarPort}`,
    sessionToken,
    version: hotUpdater.getEffectiveAppVersion(shellVersion, activeHotBundle),
    shellVersion,
    hotUpdate: hotUpdateStatus,
    platform: process.platform,
    isPackaged: app.isPackaged,
    sidecarMode: activeHotBundle?.workspaceDir ? `${sidecarMode}+hot` : sidecarMode,
    unlockFps: Boolean(desktopPrefs.unlockFps),
    displayRefreshHz: primaryDisplay?.displayFrequency || 60,
  };
}

function escapeHtml(raw) {
  return String(raw ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function isSafeExternalUrl(rawUrl) {
  if (typeof rawUrl !== "string") return false;
  const trimmed = rawUrl.trim();
  if (!trimmed || /[\x00-\x1f\x7f\s]/.test(trimmed)) return false;
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch (_err) {
    return false;
  }
  if (parsed.username || parsed.password) return false;
  const host = String(parsed.hostname || "").toLowerCase();
  if (parsed.protocol === "https:") {
    return Boolean(host);
  }
  if (parsed.protocol === "http:") {
    return host === "127.0.0.1" || host === "localhost";
  }
  return false;
}

function isAllowedWindowNavigationUrl(targetUrl) {
  if (typeof targetUrl !== "string") return false;
  const trimmed = targetUrl.trim();
  if (!trimmed || /[\x00-\x1f\x7f]/.test(trimmed)) return false;
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch (_err) {
    return false;
  }
  if (parsed.protocol === "app:" && parsed.hostname === "ultimatedesign") {
    return true;
  }
  if (
    !app.isPackaged &&
    parsed.protocol === "http:" &&
    (parsed.hostname === "127.0.0.1" || parsed.hostname === "localhost") &&
    parsed.port === "5173"
  ) {
    return true;
  }
  if (
    sidecarPort > 0 &&
    parsed.protocol === "http:" &&
    parsed.hostname === "127.0.0.1" &&
    Number(parsed.port) === Number(sidecarPort)
  ) {
    return true;
  }
  return false;
}

function attachWindowNavigationGuards(win) {
  if (!win || !win.webContents) return;
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("will-navigate", (event, targetUrl) => {
    if (!isAllowedWindowNavigationUrl(targetUrl)) {
      event.preventDefault();
    }
  });
}

function buildRuntimeBootstrapSplashDataUrl(manifest) {
  const totalMb = manifest?.bytes ? escapeHtml((manifest.bytes / 1024 / 1024).toFixed(1)) : "";
  const rtLabel = escapeHtml(manifest?.runtimeId || "py313");
  const html = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<title>UltimateDESIGN · 首次环境初始化</title>
<style>
  body {
    margin: 0; height: 100vh; display: flex; flex-direction: column;
    align-items: center; justify-content: center;
    background: #f5f5f7; color: #1d1d1f;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    user-select: none;
  }
  .card {
    background: #ffffff; border: 1px solid rgba(0,0,0,0.08); border-radius: 20px;
    padding: 36px 44px; box-shadow: 0 20px 50px rgba(0,0,0,0.07);
    text-align: center; width: 460px; max-width: calc(100vw - 48px);
  }
  .badge {
    display: inline-block; padding: 4px 12px; border-radius: 999px;
    background: rgba(0,113,227,0.1); color: #0071e3;
    font-size: 12px; font-weight: 600; margin-bottom: 14px;
  }
  h1 { margin: 0 0 8px 0; font-size: 20px; font-weight: 700; color: #1d1d1f; }
  .sub { margin: 0 0 22px 0; font-size: 13px; color: #515154; line-height: 1.6; }
  .bar-wrap { height: 8px; border-radius: 999px; background: rgba(0,0,0,0.07); overflow: hidden; margin-bottom: 10px; }
  .bar { height: 100%; width: 4%; background: #0071e3; border-radius: 999px; transition: width 0.18s ease; }
  .meta { display: flex; justify-content: space-between; font-size: 12px; color: #6e6e73; font-variant-numeric: tabular-nums; }
  .err { margin-top: 14px; padding: 10px 12px; border-radius: 10px; background: rgba(215,0,21,0.08); color: #d70015; font-size: 12px; text-align: left; display: none; word-break: break-word; }
  .actions { margin-top: 18px; display: none; justify-content: center; gap: 10px; }
  button {
    height: 34px; padding: 0 16px; border-radius: 999px; font-size: 12.5px; font-weight: 600;
    cursor: pointer; border: 1px solid rgba(0,0,0,0.12); background: #fff; color: #1d1d1f;
  }
  button.primary { background: #0071e3; border-color: #0071e3; color: #fff; }
</style>
</head>
<body>
  <div class="card">
    <div class="badge">首次启动 · 一次性空间算力运行时配置</div>
    <h1>正在准备本地空间算力引擎</h1>
    <p class="sub" id="msg">正在连接国内高速源拉取 Python 3.13 + DuckDB 空间底座（${rtLabel}${totalMb ? " · 约 " + totalMb + " MB" : ""}），完成后永久离线可用，后续升级客户端无需重下。</p>
    <div class="bar-wrap"><div class="bar" id="bar"></div></div>
    <div class="meta">
      <span id="bytes">准备中…</span>
      <span id="pct">0%</span>
    </div>
    <div class="err" id="err"></div>
    <div class="actions" id="actions">
      <button class="primary" id="retryBtn">重试下载</button>
      <button id="importBtn">导入本地离线运行时包 (.tar.gz)</button>
    </div>
  </div>
  <script>
    const bar = document.getElementById("bar");
    const msg = document.getElementById("msg");
    const bytesEl = document.getElementById("bytes");
    const pctEl = document.getElementById("pct");
    const errEl = document.getElementById("err");
    const actionsEl = document.getElementById("actions");
    const fmtMb = (b) => (b / 1024 / 1024).toFixed(1) + " MB";
    if (window.udDesktop && window.udDesktop.onRuntimeBootstrapState) {
      window.udDesktop.onRuntimeBootstrapState((st) => {
        if (st.message) msg.textContent = st.message;
        const p = Math.max(2, Math.min(100, Math.round(st.percent || 0)));
        bar.style.width = p + "%";
        pctEl.textContent = p + "%";
        if (st.totalBytes > 0) {
          const speed = st.speedBytesPerSec > 0 ? " · " + (st.speedBytesPerSec / 1024 / 1024).toFixed(1) + " MB/s" : "";
          bytesEl.textContent = fmtMb(st.receivedBytes || 0) + " / " + fmtMb(st.totalBytes) + speed;
        } else if (st.phase) {
          bytesEl.textContent = st.phase === "extracting" ? "正在解压到安装盘…" : st.phase === "verifying" ? "SHA-256 校验中…" : "连接中…";
        }
        if (st.phase === "error") {
          errEl.style.display = "block";
          errEl.textContent = st.error || "初始化失败，请检查网络或导入本地离线包";
          actionsEl.style.display = "flex";
        } else {
          errEl.style.display = "none";
          actionsEl.style.display = "none";
        }
      });
    }
    document.getElementById("retryBtn").onclick = () => {
      errEl.style.display = "none";
      actionsEl.style.display = "none";
      window.udDesktop && window.udDesktop.retryRuntimeBootstrap && window.udDesktop.retryRuntimeBootstrap();
    };
    document.getElementById("importBtn").onclick = () => {
      window.udDesktop && window.udDesktop.importLocalRuntimePack && window.udDesktop.importLocalRuntimePack();
    };
  </script>
</body>
</html>`;
  return `data:text/html;charset=utf-8,${encodeURIComponent(html)}`;
}

function getStudioWindowTitle(includeSubtitle = true) {
  const version = typeof app?.getVersion === "function" ? app.getVersion() : "";
  const base = version ? `UltimateDESIGN v${version} Studio` : "UltimateDESIGN Studio";
  return includeSubtitle ? `${base} — 城市设计与微更新原生桌面工作站` : base;
}

function buildLoadingSplashDataUrl(message) {
  const splashTitle = getStudioWindowTitle(false);
  const html = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<title>${splashTitle}</title>
<style>
  body {
    margin: 0; height: 100vh; display: flex; flex-direction: column;
    align-items: center; justify-content: center;
    background: #f5f5f7; color: #1d1d1f;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    user-select: none;
  }
  .card {
    background: #ffffff; border: 1px solid rgba(0,0,0,0.08); border-radius: 20px;
    padding: 36px 48px; box-shadow: 0 20px 50px rgba(0,0,0,0.07);
    text-align: center; max-width: 500px;
  }
  .badge {
    display: inline-block; padding: 4px 12px; border-radius: 999px;
    background: rgba(0,113,227,0.1); color: #0071e3;
    font-size: 12px; font-weight: 600; margin-bottom: 14px;
  }
  h1 { margin: 0 0 8px 0; font-size: 21px; font-weight: 700; color: #1d1d1f; }
  p { margin: 0 0 22px 0; font-size: 13px; color: #515154; line-height: 1.6; }
  .spinner {
    width: 30px; height: 30px; margin: 0 auto;
    border: 3px solid rgba(0,113,227,0.18); border-top-color: #0071e3;
    border-radius: 50%; animation: spin 0.8s linear infinite;
  }
  @keyframes spin { to { transform: rotate(360deg); } }
</style>
</head>
<body>
  <div class="card">
    <div class="badge">UltimateDESIGN v7.3 Native Desktop Workstation</div>
    <h1>正在启动空间算力与 3D 数字孪生工作站</h1>
    <p>${escapeHtml(message)}</p>
    <div class="spinner"></div>
  </div>
</body>
</html>`;
  return `data:text/html;charset=utf-8,${encodeURIComponent(html)}`;
}

/**
 * Resolve `app.asar.unpacked` real disk path when a resource was unpacked via `asarUnpack`,
 * bypassing Node/Electron's synchronous ASAR shim for zero-stall 60fps video streaming.
 */
function resolveUnpackedPhysicalFile(targetPath) {
  const token = `${path.sep}app.asar${path.sep}`;
  const idx = targetPath.indexOf(token);
  if (idx !== -1) {
    const unpackedCandidate =
      targetPath.slice(0, idx) +
      `${path.sep}app.asar.unpacked${path.sep}` +
      targetPath.slice(idx + token.length);
    if (fs.existsSync(unpackedCandidate)) {
      return unpackedCandidate;
    }
  }
  return targetPath;
}

function resolveSafeDistFile(baseDir, pathname) {
  return updateVerify.resolveSafeDistFile(baseDir, pathname);
}

/**
 * Register custom `app://ultimatedesign/` protocol serving active lightweight hot-update
 * bundle overlay first, falling back seamlessly to bundled app.asar / app.asar.unpacked assets.
 */
function registerDesktopAppProtocol() {
  const distDir = resolveFrontendDistDir();
  const hotFrontendDir = activeHotBundle?.frontendDir || null;
  if (!distDir && !hotFrontendDir) return false;

  protocol.handle("app", (request) => {
    let url;
    let pathname;
    try {
      url = new URL(request.url);
      pathname = decodeURIComponent(url.pathname || "/");
    } catch (_err) {
      return new Response("Bad Request", { status: 400 });
    }
    if (pathname === "/" || pathname === "") {
      pathname = "/index.html";
    }
    const resolvedHot = resolveSafeDistFile(hotFrontendDir, pathname);
    const resolvedBundled = resolveSafeDistFile(distDir, pathname);
    const resolvedEntry =
      resolvedHot ||
      resolvedBundled ||
      resolveSafeDistFile(hotFrontendDir, "/index.html") ||
      path.join(distDir, "index.html");
    const finalFile = resolveUnpackedPhysicalFile(resolvedEntry);

    const ext = path.extname(finalFile).toLowerCase();
    const isImmutableMedia =
      finalFile.includes(`${path.sep}intro${path.sep}`) ||
      ext === ".mp4" ||
      ext === ".webm" ||
      ext === ".webp";
    const cacheHeader = isImmutableMedia ? "public, max-age=31536000, immutable" : "no-cache";

    // Support HTTP Range (206 Partial Content) so HTML5 <video> streams with zero-copy 1MB disk chunks on app://
    const rangeHeader = request.headers.get("range");
    if (rangeHeader) {
      const stat = fs.statSync(finalFile);
      const total = stat.size;
      const match = /bytes=(\d*)-(\d*)/.exec(rangeHeader);
      if (match) {
        const start = match[1] ? Math.min(total - 1, parseInt(match[1], 10)) : 0;
        const end = match[2] ? Math.min(total - 1, parseInt(match[2], 10)) : total - 1;
        const chunkSize = Math.max(0, end - start + 1);
        const mime =
          ext === ".mp4"
            ? "video/mp4"
            : ext === ".webm"
              ? "video/webm"
              : ext === ".webp"
                ? "image/webp"
                : ext === ".png"
                  ? "image/png"
                  : ext === ".jpg" || ext === ".jpeg"
                    ? "image/jpeg"
                    : "application/octet-stream";
        const stream = fs.createReadStream(finalFile, {
          start,
          end,
          highWaterMark: 1024 * 1024,
        });
        const { Readable } = require("stream");
        return new Response(Readable.toWeb(stream), {
          status: 206,
          headers: {
            "Content-Range": `bytes ${start}-${end}/${total}`,
            "Accept-Ranges": "bytes",
            "Content-Length": String(chunkSize),
            "Content-Type": mime,
            "Cache-Control": cacheHeader,
          },
        });
      }
    }

    const fileUrl = pathToFileURL(finalFile).toString();
    return require("electron").net.fetch(fileUrl);
  });
  return true;
}

function sendMenuCommand(command, payload = {}) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("ud:menu-command", { command, ...payload });
  }
}

async function openHardwareDiagnosticsDialog() {
  const cfg = getRuntimeConfigObject();
  const gpuInfo = await app.getGPUInfo("basic").catch(() => ({}));
  const gpuModel =
    (Array.isArray(gpuInfo?.gpuDevice) && gpuInfo.gpuDevice[0]?.description) ||
    "Hardware Accelerated WebGL2 / ANGLE";
  await dialog.showMessageBox(mainWindow, {
    type: "info",
    title: "UltimateDESIGN v7.3 · 硬件与空间算力诊断",
    message: "UltimateDESIGN v7.3 原生桌面工作站运行状态",
    detail: [
      `应用打包模式: ${cfg.isPackaged ? "独立编译可执行程序 (app.asar)" : "开发运行模式"}`,
      `空间后端内核: ${cfg.sidecarMode} (127.0.0.1:${sidecarPort})`,
      `数据工作根目录: ${repoRoot}`,
      `显示器原生刷新率: ${cfg.displayRefreshHz} Hz`,
      `帧率上限模式: ${cfg.unlockFps ? "已解锁 VSync (无上限满帧)" : `跟随显示器原生刷新率 (${cfg.displayRefreshHz} FPS VSync)`}`,
      `GPU 加速引擎: ${gpuModel}`,
      `Electron / Chromium: ${process.versions.electron} / ${process.versions.chrome}`,
    ].join("\n"),
    buttons: ["确定"],
  });
}

async function openDatavPopout(projectId = "changchun_default") {
  const useCustomProtocol = Boolean(resolveFrontendDistDir());
  const baseUrl = useCustomProtocol
    ? "app://ultimatedesign/index.html"
    : `http://127.0.0.1:${sidecarPort}/`;
  const targetUrl = `${baseUrl}#/datav-popout?project=${encodeURIComponent(
    projectId || "changchun_default"
  )}&token=${encodeURIComponent(sessionToken)}`;

  if (datavPopoutWindow && !datavPopoutWindow.isDestroyed()) {
    await datavPopoutWindow.loadURL(targetUrl);
    datavPopoutWindow.focus();
    return true;
  }

  // Prefer secondary monitor automatically if connected!
  const displays = screen.getAllDisplays();
  const primary = screen.getPrimaryDisplay();
  const secondary = displays.find((d) => d.id !== primary.id);

  const bounds = secondary
    ? {
        x: secondary.bounds.x + 40,
        y: secondary.bounds.y + 40,
        width: Math.min(1600, secondary.bounds.width - 80),
        height: Math.min(960, secondary.bounds.height - 80),
      }
    : { width: 1440, height: 900 };

  datavPopoutWindow = new BrowserWindow({
    ...bounds,
    minWidth: 1024,
    minHeight: 680,
    icon: resolveAppIcon(),
    title: "UltimateDESIGN v7.3 · sc-datav 全域空间态势副屏指挥舱",
    backgroundColor: "#0b1120",
    autoHideMenuBar: true,
    fullscreenable: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  attachWindowNavigationGuards(datavPopoutWindow);

  datavPopoutWindow.on("closed", () => {
    datavPopoutWindow = null;
  });

  await datavPopoutWindow.loadURL(targetUrl);
  return true;
}

/**
 * Build Native Windows Desktop Application Menu Bar
 */
function buildNativeApplicationMenu() {
  const template = [
    {
      label: "文件(&F)",
      submenu: [
        {
          label: "导入本地空间矢量/数据...",
          accelerator: "CmdOrCtrl+O",
          click: () => sendMenuCommand("navigate", { route: "site", subTab: "intake" }),
        },
        {
          label: "打开工程输出目录 (output)",
          click: () => {
            const writableDir = resolveWritableUserDataDir();
            const outDir = path.join(writableDir || repoRoot, "output");
            fs.mkdirSync(outDir, { recursive: true });
            shell.openPath(outDir);
          },
        },
        { type: "separator" },
        {
          label: "系统与模型密钥设置",
          accelerator: "CmdOrCtrl+,",
          click: () => sendMenuCommand("open-settings"),
        },
        { type: "separator" },
        { label: "退出 UltimateDESIGN", accelerator: "Alt+F4", role: "quit" },
      ],
    },
    {
      label: "工作台(&W)",
      submenu: [
        { label: "项目概览", accelerator: "CmdOrCtrl+0", click: () => sendMenuCommand("navigate", { route: "overview" }) },
        { label: "01 基地建库", accelerator: "CmdOrCtrl+1", click: () => sendMenuCommand("navigate", { route: "site" }) },
        { label: "02 空间诊断", accelerator: "CmdOrCtrl+2", click: () => sendMenuCommand("navigate", { route: "diagnosis" }) },
        { label: "03 博弈共识", accelerator: "CmdOrCtrl+3", click: () => sendMenuCommand("navigate", { route: "strategy" }) },
        { label: "04 空间规划", accelerator: "CmdOrCtrl+4", click: () => sendMenuCommand("navigate", { route: "masterplan" }) },
        { label: "05 地段生形", accelerator: "CmdOrCtrl+5", click: () => sendMenuCommand("navigate", { route: "studio" }) },
        { label: "06 导则与交付", accelerator: "CmdOrCtrl+6", click: () => sendMenuCommand("navigate", { route: "delivery" }) },
        { type: "separator" },
        { label: "Nano Banana 画室", accelerator: "CmdOrCtrl+7", click: () => sendMenuCommand("navigate", { route: "nano-banana" }) },
        { type: "separator" },
        { label: "命令面板", accelerator: "CmdOrCtrl+K", click: () => sendMenuCommand("toggle-command") },
        { label: "折叠侧栏", accelerator: "CmdOrCtrl+\\", click: () => sendMenuCommand("toggle-sidebar") },
        { label: "折叠检查器", accelerator: "CmdOrCtrl+I", click: () => sendMenuCommand("toggle-inspector") },
        { label: "AI 助手", accelerator: "CmdOrCtrl+/", click: () => sendMenuCommand("toggle-copilot") },
        { label: "态势大屏", accelerator: "CmdOrCtrl+Shift+D", click: () => openDatavPopout() },
      ],
    },
    {
      label: "性能与渲染(&P)",
      submenu: [
        {
          label: "解除 VSync 帧率封顶（无上限满帧模式）",
          type: "checkbox",
          checked: Boolean(desktopPrefs.unlockFps),
          click: async (menuItem) => {
            saveDesktopPreferences({ unlockFps: menuItem.checked });
            const res = await dialog.showMessageBox(mainWindow, {
              type: "question",
              title: "帧率渲染引擎切换",
              message: menuItem.checked
                ? "已开启「无上限满帧模式（禁用 GPU VSync）」，重启应用后立即生效。"
                : "已恢复「显示器原生刷新率同步（VSync 满刷不撕裂）」，重启应用后生效。",
              buttons: ["立即重启生效", "稍后手动重启"],
              defaultId: 0,
            });
            if (res.response === 0) {
              stopSidecar();
              app.relaunch();
              app.exit(0);
            }
          },
        },
        { type: "separator" },
        { label: "重新加载界面", accelerator: "CmdOrCtrl+R", role: "reload" },
        { label: "切换全屏显示", accelerator: "F11", role: "togglefullscreen" },
        { label: "缩放恢复默认", accelerator: "CmdOrCtrl+Alt+0", role: "resetZoom" },
      ],
    },
    {
      label: "帮助(&H)",
      submenu: [
        {
          label: "检查轻量热更新...",
          click: () => sendMenuCommand("open-settings", { section: "hot-update" }),
        },
        {
          label: "硬件加速与空间算力诊断...",
          click: () => openHardwareDiagnosticsDialog(),
        },
        {
          label: "打开开发者工具 (DevTools)",
          accelerator: "F12",
          click: () => {
            if (mainWindow && !mainWindow.isDestroyed()) {
              mainWindow.webContents.toggleDevTools();
            }
          },
        },
        { type: "separator" },
        {
          label: "关于 UltimateDESIGN v7.3 Desktop Studio",
          click: () => openHardwareDiagnosticsDialog(),
        },
      ],
    },
  ];
  const menu = Menu.buildFromTemplate(template);
  Menu.setApplicationMenu(menu);
}

// ============================================================================
// 3. Auto-Update Coordinator & IPC Handlers Registration
// ============================================================================

function setAutoUpdateState(nextState) {
  autoUpdateState = { ...autoUpdateState, ...nextState };
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("ud:auto-update-state", autoUpdateState);
  }
}

async function runBackgroundAutoUpdate(force = false) {
  if (!force && !desktopPrefs.autoUpdateEnabled) {
    return autoUpdateState;
  }
  if (!force && !app.isPackaged) {
    return autoUpdateState;
  }
  if (installerDownloadPromise) {
    return autoUpdateState;
  }
  if (autoUpdatePromise) {
    return autoUpdatePromise;
  }
  const fetcher =
    electronNet && typeof electronNet.fetch === "function"
      ? (...args) => electronNet.fetch(...args)
      : globalThis.fetch;

  const slotCtx = casUpdater.getSlotContext();
  if (slotCtx.managed) {
    autoUpdatePromise = casUpdater
      .checkAndPrestageSlotUpdate({
        installRoot: slotCtx.installRoot,
        launcherExe: slotCtx.launcherExe,
        currentSlotDir: slotCtx.currentSlotDir,
        runningVersion: slotCtx.runningVersion || app.getVersion(),
        fetchImpl: fetcher,
        onStateChange: (next) => {
          setAutoUpdateState(next);
          if (next.phase === "installer-downloading" && mainWindow && !mainWindow.isDestroyed()) {
            mainWindow.webContents.send("ud:hot-update-progress", {
              receivedBytes: Number(next.receivedBytes || 0),
              totalBytes: Number(next.totalBytes || 0),
              percent: Number(next.percent || 0),
            });
          }
        },
      })
      .then(async (finalState) => {
        if (finalState.phase === "installer-ready") {
          await session.defaultSession.clearCache().catch(() => {});
        }
        return finalState;
      })
      .catch(() => autoUpdateState)
      .finally(() => {
        autoUpdatePromise = null;
      });
    return autoUpdatePromise;
  }

  autoUpdatePromise = hotUpdater
    .autoCheckAndDownloadHotUpdate({
      feedUrl: hotUpdater.DEFAULT_HOT_UPDATE_FEED_URL,
      bundledShellVersion: app.getVersion(),
      userDataDir: app.getPath("userData"),
      fetchImpl: fetcher,
      onStateChange: (next) => {
        setAutoUpdateState(next);
        if (next.phase === "downloading" && mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send("ud:hot-update-progress", {
            receivedBytes: 0,
            totalBytes: next.hotBundleBytes || 0,
            percent: next.percent || 0,
          });
        }
      },
    })
    .then(async (finalState) => {
      if (finalState.phase === "ready") {
        await session.defaultSession.clearCache().catch(() => {});
      }
      if (finalState.installerUrl && finalState.installerSha256) {
        lastVerifiedHotUpdate = {
          status: finalState.phase === "installer-required" ? "installer-required" : "up-to-date",
          latestVersion: finalState.latestVersion || "",
          installerVersion: finalState.latestVersion || "",
          installerUrl: finalState.installerUrl,
          installerMirrors: finalState.installerMirrors || [],
          installerSha256: finalState.installerSha256,
          installerBytes: Number(finalState.installerBytes || 0),
          notes: finalState.notes || "",
        };
      }
      return finalState;
    })
    .finally(() => {
      autoUpdatePromise = null;
    });

  return autoUpdatePromise;
}

function getHotUpdateStatusWithAuto() {
  const slotCtx = casUpdater.getSlotContext();
  const shellVersion = (slotCtx.managed && slotCtx.runningVersion) || app.getVersion();
  const snapshot = hotUpdater.getHotUpdateStatusSnapshot(
    app.getPath("userData"),
    shellVersion,
    desktopPrefs.hotUpdateFeedUrl
  );
  if (slotCtx.managed) {
    const stagedSlot = casUpdater.readStagedSlotRecord(slotCtx.installRoot);
    if (stagedSlot) {
      snapshot.stagedInstaller = {
        version: stagedSlot.version,
        sha256: stagedSlot.sha256,
        bytes: stagedSlot.bytes,
        notes: stagedSlot.notes,
        stagedAt: stagedSlot.stagedAt,
      };
    }
  }
  return snapshot;
}

function registerIpcHandlers() {
  ipcMain.on("ud:getRuntimeConfigSync", (event) => {
    event.returnValue = getRuntimeConfigObject();
  });

  ipcMain.handle("ud:getRuntimeConfig", async () => getRuntimeConfigObject());
  ipcMain.handle("ud:whenBackendReady", () => sidecarHealth.catch(() => false));

  ipcMain.handle("ud:getDesktopPreferences", async () => desktopPrefs);

  ipcMain.handle("ud:setDesktopPreferences", async (_event, patch = {}) => {
    const prevUnlock = Boolean(desktopPrefs.unlockFps);
    const prevAutoUpdate = Boolean(desktopPrefs.autoUpdateEnabled);
    const safePatch = patch && typeof patch === "object" ? { ...patch } : {};
    delete safePatch.hotUpdateFeedUrl;
    const updated = saveDesktopPreferences(safePatch);
    const needsMenuRebuild =
      Boolean(updated.unlockFps) !== prevUnlock ||
      Boolean(updated.autoUpdateEnabled) !== prevAutoUpdate;
    if (needsMenuRebuild) {
      buildNativeApplicationMenu();
    }
    return {
      ...updated,
      requiresRestart: Boolean(updated.unlockFps) !== prevUnlock,
    };
  });

  ipcMain.handle("ud:openHardwareDiagnostics", async () => {
    await openHardwareDiagnosticsDialog();
    return true;
  });

  ipcMain.handle("ud:pickFile", async (_event, options = {}) => {
    const filters =
      Array.isArray(options.filters) && options.filters.length > 0
        ? options.filters
        : [
            {
              name: "规划空间与文档数据 (GeoJSON/SHP/DXF/CSV/PDF/MD)",
              extensions: [
                "geojson",
                "json",
                "shp",
                "dxf",
                "csv",
                "pdf",
                "docx",
                "md",
                "txt",
                "jpg",
                "png",
              ],
            },
            { name: "All Files", extensions: ["*"] },
          ];
    const properties = ["openFile"];
    if (options.multi) {
      properties.push("multiSelections");
    }
    const res = await dialog.showOpenDialog(mainWindow, {
      title: options.title || "选择规划空间或文档文件",
      filters,
      properties,
    });
    return res.canceled ? [] : res.filePaths;
  });

  ipcMain.handle("ud:pickDirectory", async (_event, options = {}) => {
    const res = await dialog.showOpenDialog(mainWindow, {
      title: options.title || "选择文件夹",
      properties: ["openDirectory", "createDirectory"],
    });
    if (res.canceled || !res.filePaths || res.filePaths.length === 0) {
      return null;
    }
    return res.filePaths[0];
  });

  ipcMain.handle("ud:saveFileAs", async (_event, options = {}) => {
    const res = await dialog.showSaveDialog(mainWindow, {
      title: options.title || "另存规划交付成果",
      defaultPath: options.defaultName || "UltimateDESIGN_Export",
      filters: options.filters || [{ name: "All Files", extensions: ["*"] }],
    });
    return res.canceled ? null : res.filePath || null;
  });

  ipcMain.handle("ud:openInExplorer", async (_event, targetPath) => {
    if (!targetPath || typeof targetPath !== "string") {
      return false;
    }
    const trimmed = targetPath.trim();
    if (!trimmed || /[\x00-\x1f\x7f]/.test(trimmed) || /^(?:\\\\|\/\/)/.test(trimmed)) {
      return false;
    }
    const resolved = path.isAbsolute(trimmed)
      ? path.resolve(trimmed)
      : path.resolve(repoRoot, trimmed);
    if (/^(?:\\\\|\/\/)/.test(resolved)) {
      return false;
    }
    if (!fs.existsSync(resolved)) {
      return false;
    }
    try {
      const st = fs.statSync(resolved);
      if (st.isDirectory()) {
        await shell.openPath(resolved);
      } else {
        shell.showItemInFolder(resolved);
      }
      return true;
    } catch (_err) {
      return false;
    }
  });

  ipcMain.handle("ud:openDatavPopoutWindow", async (_event, projectId = "changchun_default") =>
    openDatavPopout(projectId)
  );

  ipcMain.handle("ud:getHotUpdateStatus", async () => getHotUpdateStatusWithAuto());

  ipcMain.handle("ud:getAutoUpdateState", async () => ({
    ...autoUpdateState,
    currentVersion:
      autoUpdateState.currentVersion ||
      hotUpdater.getEffectiveAppVersion(app.getVersion(), activeHotBundle),
    shellVersion: app.getVersion(),
  }));

  ipcMain.handle("ud:triggerAutoUpdateCheck", async () => runBackgroundAutoUpdate(true));

  async function fetchVerifiedHotUpdateManifestMain() {
    const fetcher =
      electronNet && typeof electronNet.fetch === "function"
        ? (...args) => electronNet.fetch(...args)
        : globalThis.fetch;
    const result = await hotUpdater.checkForHotUpdate({
      feedUrl: hotUpdater.DEFAULT_HOT_UPDATE_FEED_URL,
      bundledShellVersion: app.getVersion(),
      userDataDir: app.getPath("userData"),
      fetchImpl: fetcher,
    });
    lastVerifiedHotUpdate = result;
    return result;
  }

  ipcMain.handle("ud:checkHotUpdate", async (_event, _options = {}) => {
    // Strictly ignore any renderer-supplied feedUrl; always verify Ed25519 manifest from trusted built-in feeds.
    return fetchVerifiedHotUpdateManifestMain();
  });

  ipcMain.handle("ud:installHotUpdate", async (_event, _payload = {}) => {
    const fetcher =
      electronNet && typeof electronNet.fetch === "function"
        ? (...args) => electronNet.fetch(...args)
        : globalThis.fetch;
    // Ignore renderer-supplied URL/SHA-256; strictly use main-process Ed25519-verified manifest metadata.
    let verified = lastVerifiedHotUpdate;
    if (
      !verified ||
      verified.status !== "hot-update-available" ||
      !verified.hotBundleUrl ||
      !verified.hotBundleSha256
    ) {
      verified = await fetchVerifiedHotUpdateManifestMain();
    }
    if (
      !verified ||
      verified.status !== "hot-update-available" ||
      !verified.hotBundleUrl ||
      !verified.hotBundleSha256
    ) {
      throw new Error("未找到经 Ed25519 签名验证的可用热更新包");
    }
    const record = await hotUpdater.downloadAndInstallHotBundle({
      hotBundleUrl: verified.hotBundleUrl,
      hotBundleMirrors: Array.isArray(verified.hotBundleMirrors) ? verified.hotBundleMirrors : [],
      expectedSha256: verified.hotBundleSha256,
      latestVersion: verified.latestVersion || "",
      notes: verified.notes || "",
      userDataDir: app.getPath("userData"),
      bundledShellVersion: app.getVersion(),
      fetchImpl: fetcher,
      onProgress: (progress) => {
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send("ud:hot-update-progress", progress);
        }
      },
    });
    await session.defaultSession.clearCache().catch(() => {});
    setAutoUpdateState({
      phase: "ready",
      latestVersion: record.bundleVersion || "",
      notes: record.notes || "",
      percent: 100,
    });
    return record;
  });

  ipcMain.handle("ud:installLocalHotBundle", async (_event, _ignoredExplicitPath = "") => {
    // Always prompt via native OS file dialog; ignore any renderer-supplied filesystem path.
    const res = await dialog.showOpenDialog(mainWindow, {
      title: "选择本地轻量热更新包 (.zip)",
      filters: [{ name: "UltimateDESIGN 热更新包 (zip)", extensions: ["zip"] }],
      properties: ["openFile"],
    });
    if (res.canceled || !res.filePaths || res.filePaths.length === 0) {
      return { canceled: true };
    }
    const zipPath = res.filePaths[0];
    const record = hotUpdater.stageExtractedHotBundle({
      zipPath,
      source: "local-zip",
      userDataDir: app.getPath("userData"),
      bundledShellVersion: app.getVersion(),
    });
    await session.defaultSession.clearCache().catch(() => {});
    setAutoUpdateState({
      phase: "ready",
      latestVersion: record.bundleVersion || "",
      notes: record.notes || "",
      percent: 100,
    });
    return { canceled: false, record };
  });

  ipcMain.handle("ud:downloadFullInstaller", async (_event, _payload = {}) => {
    if (process.platform !== "win32") {
      throw new Error("当前平台暂不支持客户端内静默安装器更新，请使用浏览器下载对应安装包");
    }
    if (installerDownloadPromise) {
      return installerDownloadPromise;
    }
    const fetcher =
      electronNet && typeof electronNet.fetch === "function"
        ? (...args) => electronNet.fetch(...args)
        : globalThis.fetch;

    // Ignore renderer-supplied URL/SHA-256; strictly use main-process Ed25519-verified manifest metadata.
    let verified = lastVerifiedHotUpdate;
    if (!verified || !verified.installerUrl || !verified.installerSha256) {
      verified = await fetchVerifiedHotUpdateManifestMain();
    }
    const installerUrl = String(verified?.installerUrl || "").trim();
    const installerMirrors = Array.isArray(verified?.installerMirrors)
      ? verified.installerMirrors
      : [];
    const expectedSha256 = String(verified?.installerSha256 || "").trim();
    const expectedBytes = Number(verified?.installerBytes || 0);
    const installerVersion = String(
      verified?.installerVersion || verified?.latestVersion || ""
    ).trim();
    const latestVersion = installerVersion;
    const notes = String(verified?.notes || "");
    if (!installerUrl || !expectedSha256) {
      throw new Error("未找到经 Ed25519 签名验证的完整安装包下载地址或 SHA-256");
    }

    const ctrl = new AbortController();
    installerDownloadAbortController = ctrl;

    setAutoUpdateState({
      phase: "installer-downloading",
      latestVersion,
      notes,
      installerUrl,
      installerMirrors,
      installerSha256: expectedSha256,
      installerBytes: expectedBytes,
      receivedBytes: 0,
      totalBytes: expectedBytes,
      percent: 0,
      error: "",
    });

    installerDownloadPromise = hotUpdater
      .downloadAndStageFullInstaller({
        installerUrl,
        installerMirrors,
        expectedSha256,
        expectedBytes,
        installerVersion,
        latestVersion,
        notes,
        userDataDir: app.getPath("userData"),
        bundledShellVersion: app.getVersion(),
        fetchImpl: fetcher,
        signal: ctrl.signal,
        onProgress: (progress) => {
          setAutoUpdateState({
            phase: "installer-downloading",
            latestVersion,
            notes,
            installerUrl,
            installerMirrors,
            installerSha256: expectedSha256,
            installerBytes: expectedBytes || progress.totalBytes || 0,
            receivedBytes: Number(progress.receivedBytes || 0),
            totalBytes: Number(progress.totalBytes || expectedBytes || 0),
            percent: Number(progress.percent || 0),
            error: "",
          });
          if (mainWindow && !mainWindow.isDestroyed()) {
            mainWindow.webContents.send("ud:hot-update-progress", progress);
          }
        },
      })
      .then(async (record) => {
        await session.defaultSession.clearCache().catch(() => {});
        setAutoUpdateState({
          phase: "installer-ready",
          latestVersion: record.version || latestVersion,
          notes: record.notes || notes,
          installerUrl,
          installerMirrors,
          installerSha256: record.sha256,
          installerBytes: record.bytes,
          receivedBytes: record.bytes,
          totalBytes: record.bytes,
          percent: 100,
          error: "",
        });
        return { ok: true, record };
      })
      .catch((err) => {
        const canceled = err?.name === "AbortError" || ctrl.signal.aborted;
        const msg = canceled ? "下载已取消，下次点击可断点续传" : err instanceof Error ? err.message : String(err);
        setAutoUpdateState({
          phase: "installer-required",
          latestVersion,
          notes,
          installerUrl,
          installerMirrors,
          installerSha256: expectedSha256,
          installerBytes: expectedBytes,
          receivedBytes: 0,
          totalBytes: expectedBytes,
          percent: 0,
          error: canceled ? "" : msg,
        });
        if (canceled) {
          return { ok: false, canceled: true, error: msg };
        }
        throw err;
      })
      .finally(() => {
        installerDownloadPromise = null;
        if (installerDownloadAbortController === ctrl) {
          installerDownloadAbortController = null;
        }
      });

    return installerDownloadPromise;
  });

  ipcMain.handle("ud:cancelFullInstallerDownload", async () => {
    if (installerDownloadAbortController) {
      installerDownloadAbortController.abort();
      return { canceled: true };
    }
    return { canceled: false };
  });

  ipcMain.handle("ud:applyStagedInstallerAndRestart", async () => {
    if (process.platform !== "win32") {
      return { ok: false, error: "仅 Windows 桌面端支持原地静默更新" };
    }
    if (installerApplyInFlight) {
      return { ok: false, error: "正在切换新版本，请稍候" };
    }

    // Fast path: A/B dual-slot 1-2 second atomic switch via permanent Rust launcher
    const slotCtx = casUpdater.getSlotContext();
    if (slotCtx.managed) {
      let switched;
      try {
        switched = casUpdater.preparePendingSlotSwitch(slotCtx.installRoot, slotCtx.launcherExe);
      } catch (err) {
        return { ok: false, error: err instanceof Error ? err.message : String(err) };
      }
      installerApplyInFlight = true;
      try {
        windowCloseGuard.allowImmediateExit();
        isQuitting = true;
        urbanDrawAuthManager.cleanup();
        stopSidecar();
        const child = spawn(
          switched.launcherExe,
          ["--apply-slot-switch", "--wait-pid", String(process.pid)],
          {
            cwd: slotCtx.installRoot,
            detached: true,
            stdio: "ignore",
            windowsHide: true,
          }
        );
        child.unref();
        setTimeout(() => {
          app.exit(0);
        }, 80);
        return { ok: true, version: switched.version };
      } catch (err) {
        installerApplyInFlight = false;
        isQuitting = false;
        return { ok: false, error: err instanceof Error ? err.message : String(err) };
      }
    }

    let verified;
    try {
      verified = hotUpdater.verifyStagedInstallerBeforeLaunch(
        app.getPath("userData"),
        app.getVersion()
      );
    } catch (err) {
      return {
        ok: false,
        error: err instanceof Error ? err.message : String(err),
      };
    }

    installerApplyInFlight = true;
    try {
      windowCloseGuard.allowImmediateExit();
      isQuitting = true;
      urbanDrawAuthManager.cleanup();
      stopSidecar();

      const child = spawn(verified.installerPath, verified.silentArgs, {
        detached: true,
        stdio: "ignore",
        windowsHide: true,
      });
      child.unref();

      setTimeout(() => {
        app.exit(0);
      }, 120);
      return { ok: true, version: verified.version };
    } catch (err) {
      installerApplyInFlight = false;
      isQuitting = false;
      return {
        ok: false,
        error: err instanceof Error ? err.message : String(err),
      };
    }
  });

  ipcMain.handle("ud:rollbackHotBundle", async () => {
    const res = hotUpdater.rollbackHotBundle(app.getPath("userData"));
    await session.defaultSession.clearCache().catch(() => {});
    setAutoUpdateState({ phase: "idle", latestVersion: "", percent: 0, notes: "" });
    return res;
  });

  ipcMain.handle("ud:confirmHotBundleBoot", async () => {
    const backendOk = await pythonSidecarHealth.catch(() => false);
    if (!backendOk || isQuitting) {
      return false;
    }
    const slotCtx = casUpdater.getSlotContext();
    if (slotCtx.managed) {
      casUpdater.confirmSlotBoot(slotCtx.installRoot);
      setTimeout(() => {
        try {
          casUpdater.pruneObsoleteSlots(slotCtx.installRoot);
        } catch (_err) {
          // ignore
        }
      }, 10000).unref();
    }
    return hotUpdater.confirmHotBundleBoot(app.getPath("userData"));
  });

  ipcMain.handle("ud:openExternalUrl", async (_event, targetUrl) => {
    if (isSafeExternalUrl(targetUrl)) {
      await shell.openExternal(targetUrl.trim());
      return true;
    }
    return false;
  });

  ipcMain.handle("ud:startUrbanDrawLogin", async () => urbanDrawAuthManager.startLogin());
  ipcMain.handle("ud:cancelUrbanDrawLogin", async () => urbanDrawAuthManager.cancelLogin());
  ipcMain.handle("ud:getUrbanDrawAccount", async () => urbanDrawAuthManager.getAccount());
  ipcMain.handle("ud:disconnectUrbanDraw", async () => urbanDrawAuthManager.disconnect());
  ipcMain.handle("ud:openTrustedAlipayCheckout", async (_event, targetUrl) =>
    urbanDrawAuthManager.openTrustedAlipayCheckout(targetUrl)
  );

  ipcMain.on("ud:unsaved-settings-state", (_event, dirty) => {
    windowCloseGuard.setDirty(Boolean(dirty));
  });

  ipcMain.on("ud:confirm-window-close", () => {
    windowCloseGuard.confirmClose();
  });

  ipcMain.on("ud:cancel-window-close", () => {
    windowCloseGuard.cancelClose();
  });

  ipcMain.handle("ud:relaunchApp", async () => {
    windowCloseGuard.allowImmediateExit();
    isQuitting = true;
    if (runtimeBootstrapAbortController) runtimeBootstrapAbortController.abort();
    urbanDrawAuthManager.cleanup();
    stopSidecar();
    app.relaunch();
    app.exit(0);
    return true;
  });

  ipcMain.handle("ud:retryRuntimeBootstrap", async () => {
    if (!activeRuntimeManifest || runtimeBootstrapInFlight) {
      return { ok: false };
    }
    void runRuntimeBootstrapAndLaunch(runtimeBootstrapHasCustomProtocol, activeRuntimeManifest);
    return { ok: true };
  });

  ipcMain.handle("ud:importLocalRuntimePack", async () => {
    if (!activeRuntimeManifest || runtimeBootstrapInFlight) {
      return { ok: false, canceled: true };
    }
    const res = await dialog.showOpenDialog(mainWindow, {
      title: `选择离线空间算力运行时包 (${activeRuntimeManifest.archiveName})`,
      filters: [{ name: "UltimateDESIGN 运行时包 (*.tar.gz)", extensions: ["gz", "tgz"] }],
      properties: ["openFile"],
    });
    if (res.canceled || !res.filePaths || res.filePaths.length === 0) {
      return { ok: false, canceled: true };
    }
    void runRuntimeBootstrapAndLaunch(
      runtimeBootstrapHasCustomProtocol,
      activeRuntimeManifest,
      res.filePaths[0]
    );
    return { ok: true, canceled: false };
  });
}

// ============================================================================
// 4. Main Window Bootstrap
// ============================================================================

async function startSidecarServices() {
  const gatewayBin = discoverRustGatewayBinary();
  if (gatewayBin) {
    const [gwPort, pyPort] = await allocateDistinctLoopbackPorts(2);
    sidecarPort = gwPort;
    pythonBackendPort = pyPort;
    spawnSidecar(sidecarPort, { gatewayBin, backendPort: pythonBackendPort });
  } else {
    sidecarPort = await allocateFreeLoopbackPort();
    pythonBackendPort = 0;
    spawnSidecar(sidecarPort);
  }
}

function emitRuntimeBootstrapState(payload) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("ud:runtime-bootstrap-state", payload);
  }
}

async function finishBootIntoStudio(hasCustomProtocol) {
  if (!mainWindow || mainWindow.isDestroyed() || isQuitting) return;
  const hotBundleSupportsEarlyOpen =
    Boolean(activeHotBundle?.bundleVersion) &&
    hotUpdater.compareVersions(activeHotBundle.bundleVersion, "7.3.0") >= 0;
  const openEarly =
    hasCustomProtocol && (!activeHotBundle?.frontendDir || hotBundleSupportsEarlyOpen);
  const pageUrl = hasCustomProtocol
    ? "app://ultimatedesign/index.html"
    : `http://127.0.0.1:${sidecarPort}/?token=${encodeURIComponent(sessionToken)}`;
  sidecarHealth = waitForSidecarHealth(() => sidecarPort, 45000).then(async (ok) => {
    if (ok && gatewayProc) {
      gatewayReady = true;
    }
    if (ok && !isQuitting) {
      await urbanDrawAuthManager.syncPersistedSessionToSidecar().catch(() => {});
    }
    return ok;
  });
  pythonSidecarHealth =
    pythonBackendPort > 0
      ? waitForSidecarHealth(pythonBackendPort, 45000).catch(() => false)
      : sidecarHealth;
  await Promise.all([
    sidecarHealth,
    mainWindow.loadURL(openEarly ? pageUrl : buildLoadingSplashDataUrl("正在准备工作台…")),
  ]);
  if (!mainWindow || mainWindow.isDestroyed() || isQuitting) return;
  if (!openEarly) await mainWindow.loadURL(pageUrl);
  if (desktopPrefs.autoUpdateEnabled) {
    setTimeout(() => {
      void runBackgroundAutoUpdate(false);
    }, 2500).unref();
  }
}

async function runRuntimeBootstrapAndLaunch(hasCustomProtocol, manifest, localArchivePath = "") {
  if (runtimeBootstrapInFlight || isQuitting) return;
  runtimeBootstrapInFlight = true;
  const ctrl = new AbortController();
  runtimeBootstrapAbortController = ctrl;
  try {
    const fetcher =
      electronNet && typeof electronNet.fetch === "function"
        ? (...args) => electronNet.fetch(...args)
        : globalThis.fetch;
    activeRuntime = localArchivePath
      ? await runtimeManager.importLocalRuntimeArchive({
          archivePath: localArchivePath,
          manifest,
          resourcesPath: process.resourcesPath,
          userDataDir: app.getPath("userData"),
          onProgress: (st) => emitRuntimeBootstrapState(st),
        })
      : await runtimeManager.ensureRuntimePack({
          manifest,
          resourcesPath: process.resourcesPath,
          userDataDir: app.getPath("userData"),
          fetchImpl: fetcher,
          signal: ctrl.signal,
          onProgress: (st) => emitRuntimeBootstrapState(st),
        });
    if (isQuitting || !mainWindow || mainWindow.isDestroyed()) return;
    emitRuntimeBootstrapState({
      phase: "ready",
      percent: 100,
      receivedBytes: manifest.bytes,
      totalBytes: manifest.bytes,
      message: "空间算力运行时就绪，正在启动工作站…",
    });
    await startSidecarServices();
    await finishBootIntoStudio(hasCustomProtocol);
  } catch (err) {
    if (isQuitting) return;
    emitRuntimeBootstrapState({
      phase: "error",
      percent: 0,
      error: err instanceof Error ? err.message : String(err),
      message: "空间算力运行时准备未完成，可点击重试（支持断点续传）或导入本地离线运行时包。",
    });
  } finally {
    runtimeBootstrapInFlight = false;
    if (runtimeBootstrapAbortController === ctrl) {
      runtimeBootstrapAbortController = null;
    }
  }
}

async function createMainWindow(hasCustomProtocol, needsRuntimeBootstrap = false) {
  if (nativeTheme && nativeTheme.themeSource !== "light") {
    nativeTheme.themeSource = "light";
  }
  const saved = desktopPrefs.windowBounds || { width: 1600, height: 980 };
  mainWindow = new BrowserWindow({
    width: Math.max(1280, saved.width || 1600),
    height: Math.max(760, saved.height || 980),
    minWidth: 1200,
    minHeight: 720,
    icon: resolveAppIcon(),
    title: getStudioWindowTitle(true),
    backgroundColor: "#f5f5f7",
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  attachWindowNavigationGuards(mainWindow);
  mainWindow.on("page-title-updated", (event) => {
    event.preventDefault();
  });

  mainWindow.once("ready-to-show", () => {
    if (process.platform === "win32" && typeof mainWindow?.setAppDetails === "function") {
      const slotCtx = casUpdater.getSlotContext();
      if (slotCtx.managed && slotCtx.launcherExe && fs.existsSync(slotCtx.launcherExe)) {
        try {
          const iconPath = path.join(slotCtx.installRoot, "icon.ico");
          mainWindow.setAppDetails({
            appId: "com.ultimatedesign.studio",
            appIconPath: fs.existsSync(iconPath) ? iconPath : slotCtx.launcherExe,
            appIconIndex: 0,
            relaunchCommand: `"${slotCtx.launcherExe}"`,
            relaunchDisplayName: "UltimateDESIGN",
          });
        } catch (_err) {
          // ignore on unsupported Windows builds
        }
      }
    }
    mainWindow?.show();
  });
  mainWindow.on("closed", () => {
    windowCloseGuard.handleWindowClosed();
    mainWindow = null;
  });
  mainWindow.on("close", (event) => {
    windowCloseGuard.handleWindowClose(event);
  });

  try {
    if (needsRuntimeBootstrap && activeRuntimeManifest) {
      runtimeBootstrapHasCustomProtocol = hasCustomProtocol;
      await mainWindow.loadURL(buildRuntimeBootstrapSplashDataUrl(activeRuntimeManifest));
      void runRuntimeBootstrapAndLaunch(hasCustomProtocol, activeRuntimeManifest);
      return;
    }
    await finishBootIntoStudio(hasCustomProtocol);
  } catch (err) {
    if (!mainWindow || mainWindow.isDestroyed() || isQuitting) return;
    await mainWindow.loadURL(
      buildLoadingSplashDataUrl(`空间算力内核启动超时或异常：${err.message || String(err)}`)
    );
  }
}

app.on("second-instance", () => {
  if (mainWindow) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.focus();
  }
});

if (gotSingleInstanceLock) {
  app.whenReady().then(async () => {
    hotUpdater.cleanupSupersededStagedInstaller(
      app.getPath("userData"),
      app.getVersion()
    );
    activeHotBundle = hotUpdater.resolveActiveHotBundle(
      app.getPath("userData"),
      app.getVersion()
    );
    activeRuntimeManifest = app.isPackaged
      ? runtimeManager.readRuntimeManifest(process.resourcesPath)
      : null;
    activeRuntime = app.isPackaged
      ? runtimeManager.findReadyRuntime(
          process.resourcesPath,
          app.getPath("userData"),
          activeRuntimeManifest
        )
      : null;
    const needsRuntimeBootstrap = Boolean(
      app.isPackaged && activeRuntimeManifest && !activeRuntime
    );

    const hasCustomProtocol = registerDesktopAppProtocol();
    registerIpcHandlers();
    buildNativeApplicationMenu();
    if (!needsRuntimeBootstrap) {
      await startSidecarServices();
    }
    await createMainWindow(hasCustomProtocol, needsRuntimeBootstrap);
  });
}

app.on("before-quit", (event) => {
  windowCloseGuard.handleBeforeQuit(event);
});

app.on("will-quit", () => {
  isQuitting = true;
  if (runtimeBootstrapAbortController) runtimeBootstrapAbortController.abort();
  urbanDrawAuthManager.cleanup();
  stopSidecar();
});

app.on("window-all-closed", () => {
  isQuitting = true;
  urbanDrawAuthManager.cleanup();
  stopSidecar();
  app.quit();
});

process.on("SIGINT", () => {
  isQuitting = true;
  urbanDrawAuthManager.cleanup();
  stopSidecar();
  process.exit(0);
});

process.on("SIGTERM", () => {
  isQuitting = true;
  urbanDrawAuthManager.cleanup();
  stopSidecar();
  process.exit(0);
});
