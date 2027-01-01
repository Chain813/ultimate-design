/// <reference types="vite/client" />

export interface UdStagedInstallerRecord {
  version: string;
  sha256: string;
  bytes: number;
  notes?: string;
  stagedAt?: string;
}

export interface UdHotUpdateStatus {
  shellVersion: string;
  effectiveVersion: string;
  hotUpdateActive: boolean;
  verified: boolean;
  installedAt: string;
  notes: string;
  lastDisabledReason?: string;
  feedUrl: string;
  stagedInstaller?: UdStagedInstallerRecord | null;
}

export interface UdHotUpdateCheckResult {
  status: "up-to-date" | "hot-update-available" | "installer-required";
  currentVersion: string;
  shellVersion: string;
  latestVersion: string;
  installerVersion?: string;
  minShellVersion?: string;
  hotBundleUrl?: string;
  hotBundleMirrors?: string[];
  hotBundleSha256?: string;
  hotBundleBytes?: number;
  notes?: string;
  publishedAt?: string;
  installerUrl?: string;
  installerMirrors?: string[];
  installerSha256?: string;
  installerBytes?: number;
  stagedInstaller?: UdStagedInstallerRecord | null;
  resolvedFeedUrl?: string;
}

export interface UdAutoUpdateState {
  phase:
    | "idle"
    | "checking"
    | "downloading"
    | "ready"
    | "installer-required"
    | "installer-downloading"
    | "installer-ready"
    | "up-to-date";
  currentVersion: string;
  shellVersion: string;
  latestVersion: string;
  percent: number;
  receivedBytes?: number;
  totalBytes?: number;
  notes: string;
  installerUrl: string;
  installerMirrors?: string[];
  installerSha256?: string;
  installerBytes?: number;
  hotBundleBytes: number;
  error: string;
}

export interface UdHotUpdateProgress {
  receivedBytes: number;
  totalBytes: number;
  percent: number;
}

export interface UdRuntimeConfig {
  apiBaseUrl: string;
  sessionToken: string;
  version: string;
  shellVersion?: string;
  hotUpdate?: UdHotUpdateStatus;
  platform: string;
  isPackaged?: boolean;
  sidecarMode?: string;
  unlockFps?: boolean;
  displayRefreshHz?: number;
}

export interface UdDesktopPreferences {
  unlockFps?: boolean;
  hotUpdateFeedUrl?: string;
  autoUpdateEnabled?: boolean;
  windowBounds?: { width: number; height: number };
  layout?: Record<string, unknown>;
  requiresRestart?: boolean;
}

export interface UdFileFilter {
  name: string;
  extensions: string[];
}

export interface UdPickFileOptions {
  title?: string;
  filters?: UdFileFilter[];
  multi?: boolean;
}

export interface UdSaveFileOptions {
  title?: string;
  defaultName?: string;
  filters?: UdFileFilter[];
}

export interface UdMenuCommand {
  command: "navigate" | "toggle-copilot" | "open-settings" | string;
  route?: import("./types/api").StudioRoute | import("./types/api").StudioId;
  subTab?: string;
}

export interface UdUrbanDrawAccount {
  connected: boolean;
  device_id: string;
  device_name: string;
  email_masked: string;
  username: string;
  expires_at: string;
  api_base_url: string;
  web_base_url: string;
  persisted?: boolean;
}

export interface UdUrbanDrawLoginResult {
  ok: boolean;
  canceled?: boolean;
  timeout?: boolean;
  error?: string;
  account?: UdUrbanDrawAccount;
}

export interface UdUrbanDrawDisconnectResult {
  ok: boolean;
  remoteRevoked: boolean;
  warning?: string;
}

export interface UdOpenCheckoutResult {
  ok: boolean;
  error?: string;
}

export interface UdDesktopBridge {
  runtimeConfig?: UdRuntimeConfig | null;
  getRuntimeConfig: () => Promise<UdRuntimeConfig>;
  whenBackendReady?: () => Promise<boolean>;
  getDesktopPreferences?: () => Promise<UdDesktopPreferences>;
  setDesktopPreferences?: (prefs: Partial<UdDesktopPreferences>) => Promise<UdDesktopPreferences>;
  getHotUpdateStatus?: () => Promise<UdHotUpdateStatus>;
  getAutoUpdateState?: () => Promise<UdAutoUpdateState>;
  triggerAutoUpdateCheck?: () => Promise<UdAutoUpdateState>;
  checkHotUpdate?: (options?: { feedUrl?: string }) => Promise<UdHotUpdateCheckResult>;
  installHotUpdate?: (payload: {
    hotBundleUrl: string;
    hotBundleMirrors?: string[];
    expectedSha256?: string;
    latestVersion?: string;
    notes?: string;
  }) => Promise<unknown>;
  installLocalHotBundle?: (zipPath?: string) => Promise<{ canceled: boolean; record?: unknown }>;
  downloadFullInstaller?: (payload: {
    installerUrl: string;
    installerMirrors?: string[];
    expectedSha256?: string;
    installerSha256?: string;
    expectedBytes?: number;
    installerBytes?: number;
    installerVersion?: string;
    latestVersion?: string;
    notes?: string;
  }) => Promise<{ ok: boolean; canceled?: boolean; error?: string; record?: UdStagedInstallerRecord }>;
  cancelFullInstallerDownload?: () => Promise<{ canceled: boolean }>;
  applyStagedInstallerAndRestart?: () => Promise<{ ok: boolean; version?: string; error?: string }>;
  rollbackHotBundle?: () => Promise<{ rolledBack: boolean; previousVersion?: string }>;
  confirmHotBundleBoot?: () => Promise<boolean>;
  relaunchApp?: () => Promise<boolean>;
  openExternalUrl?: (url: string) => Promise<boolean>;
  startUrbanDrawLogin?: () => Promise<UdUrbanDrawLoginResult>;
  cancelUrbanDrawLogin?: () => Promise<{ ok: boolean; canceled?: boolean }>;
  getUrbanDrawAccount?: () => Promise<UdUrbanDrawAccount>;
  disconnectUrbanDraw?: () => Promise<UdUrbanDrawDisconnectResult>;
  openTrustedAlipayCheckout?: (url: string) => Promise<UdOpenCheckoutResult>;
  onHotUpdateProgress?: (callback: (progress: UdHotUpdateProgress) => void) => () => void;
  onAutoUpdateState?: (callback: (state: UdAutoUpdateState) => void) => () => void;
  pickFile: (options?: UdPickFileOptions) => Promise<string[]>;
  pickDirectory: (options?: { title?: string }) => Promise<string | null>;
  saveFileAs: (options?: UdSaveFileOptions) => Promise<string | null>;
  openInExplorer: (targetPath: string) => Promise<boolean>;
  openDatavPopoutWindow: (projectId?: string) => Promise<boolean>;
  openHardwareDiagnostics?: () => Promise<boolean>;
  onMenuCommand?: (callback: (payload: UdMenuCommand) => void) => () => void;
  setUnsavedSettingsState?: (dirty: boolean) => void;
  confirmWindowClose?: () => void;
  cancelWindowClose?: () => void;
  onWindowCloseRequested?: (callback: () => void) => () => void;
  getPathForFile: (file: File) => string;
}

declare global {
  interface Window {
    udDesktop?: UdDesktopBridge;
  }
}
