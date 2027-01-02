import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Bot,
  Check,
  CheckCircle2,
  Cpu,
  Download,
  ExternalLink,
  FolderUp,
  GraduationCap,
  Loader2,
  LogIn,
  LogOut,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Wallet,
  X,
  Zap,
} from "lucide-react";
import { UrbanDrawLedger } from "./UrbanDrawLedger";
import { HarnessLedgerSection } from "./HarnessLedgerSection";
import { AppleButton } from "../ui";
import {
  apiGet,
  apiPost,
  apiPut,
  deleteUrbanDrawSession,
  getUrbanDrawTextModels,
  pullUrbanDrawChatSync,
} from "../../services/apiClient";
import { registerSettingsCloseGuard, useStudioStore } from "../../store/useStudioStore";
import { hasDraft, modelRows, settingsSnapshot, type SettingsSnapshot } from "./settingsDraft";
import {
extractUrlOrigin,trapFocusOnKeyDown
} from "../../utils/metrics";
import {
  FALLBACK_TEXT_MODELS,
  buildModelPriceHint,
  canonicalizeTextModelId,
  normalizeTextModelCatalog,
  type TextModelCatalogItem,
} from "../../utils/textModelCatalog";
import type {
  SystemSettingsPayload
} from "../../types/api";
import type {
  UdHotUpdateCheckResult,
} from "../../vite-env";
import {
  cancelInAppInstallerDownload,
  requestUpdateRestart,
  startInAppInstallerDownload,
  updateMonitor,
  useUpdateState,
} from "../../store/updateState";
const OFFICIAL_GOOGLE_GEMINI_URL = "https://generativelanguage.googleapis.com";
const URBANDRAW_CLOUD_URL = "https://draw.239020.xyz";
const URBANDRAW_WEB_URL = "https://draw.jiyan.ink";
const URBANDRAW_LLM_CHAT_URL = "https://draw.239020.xyz/v1/chat/completions";

const FALLBACK_URBANDRAW_TEXT_MODEL_OPTIONS: ReadonlyArray<{
  id: string;
  label: string;
  priceHint: string;
}> = FALLBACK_TEXT_MODELS.map((m) => ({
  id: m.id,
  label: m.label,
  priceHint: buildModelPriceHint(m),
}));

function buildUrbanDrawTextModelOptions(
  catalog: readonly TextModelCatalogItem[],
): ReadonlyArray<{ id: string; label: string; priceHint: string }> {
  if (!catalog.length) return FALLBACK_URBANDRAW_TEXT_MODEL_OPTIONS;
  return catalog.map((m) => ({
    id: m.id,
    label: m.label,
    priceHint: buildModelPriceHint(m),
  }));
}

function isUrbanDrawUrl(url?: string | null): boolean {
  const norm = normalizeUrlCompare(url);
  return (
    norm.startsWith("https://draw.239020.xyz") ||
    norm.startsWith("https://draw.jiyan.ink")
  );
}

function inferLlmProviderFromUrl(url?: string | null, explicit?: string): string {
  if (explicit) return explicit;
  const norm = normalizeUrlCompare(url);
  if (isUrbanDrawUrl(norm)) return "urbandraw";
  if (norm.includes("11434")) return "ollama";
  if (norm.includes("dashscope")) return "qwen";
  if (norm.includes("api.deepseek.com")) return "deepseek";
  return "openai";
}

function normalizeUrlCompare(url?: string | null): string {
  return String(url || "")
    .trim()
    .replace(/\/+$/, "")
    .toLowerCase();
}
const EMPTY_FORM: SystemSettingsPayload = {
  llm_provider: "deepseek",
  llm_model: "deepseek-chat",
  llm_base_url: "https://api.deepseek.com/chat/completions",
  llm_api_key: "",
  llm_api_key_masked: "",
  image_provider: "auto",
  gemini_api_key: "",
  gemini_api_key_masked: "",
  has_gemini_key: false,
  gemini_base_url: OFFICIAL_GOOGLE_GEMINI_URL,
  gemini_image_model: "gemini-nano-banana-3",
  sd_api_url: "http://127.0.0.1:7860",
  student_name: "",
  student_id: "",
  student_school: "",
  student_major: "城乡规划",
  course_name: "城市更新与城市设计课程作业",
};

// Toolbar deep links focus the outer anchor; opening Settings itself never
// reveals the account. Ordinary focus within a disclosure leaves it alone.
function revealSection(e: React.FocusEvent<HTMLElement>) {
  if (e.target !== e.currentTarget) return;
  const details = e.currentTarget.querySelector("details");
  if (details) details.open = true;
}

export function SettingsSheet() {
  const {
    activeProjectId,
    settingsOpen,
    setSettingsOpen,
    enginesHud,
    refreshSystemHud,
    urbanDrawSession,
    urbanDrawWallet,
    urbanDrawWalletLoading,
    invalidateUrbanDrawState,
    refreshUrbanDrawState,
    openUrbanDrawRecharge,
  } = useStudioStore();
  const settingsDialogRef = useRef<HTMLDivElement | null>(null);
  const settingsOpenerRef = useRef<HTMLElement | null>(null);
  const prevSettingsOpenRef = useRef(false);
  const [settingsForm, applyForm] = useState(EMPTY_FORM);
  const [textModelCatalog, setTextModelCatalog] = useState<TextModelCatalogItem[]>(() =>
    normalizeTextModelCatalog(FALLBACK_TEXT_MODELS),
  );
  const urbanDrawTextModelOptions = buildUrbanDrawTextModelOptions(textModelCatalog);
  const [baseline, setBaseline] = useState<SettingsSnapshot | null>(null);
  const [editor, setEditor] = useState<"text" | "image" | "video" | null>(null);
  const [textCheck, setTextCheck] = useState<boolean | null>(null);
  const [asking, setAsking] = useState(false);
  const [closeIntent, setCloseIntent] = useState<"sheet" | "window">("sheet");
  const closeIntentRef = useRef<"sheet" | "window">("sheet");
  const confirmRef = useRef<HTMLDivElement | null>(null);
  const returnFocus = useRef<HTMLElement | null>(null);
  const pendingClose = useRef<(() => void) | null>(null);
  const saving = useRef(false);
  const revision = useRef(0);
  const dirty = hasDraft(settingsForm, baseline);
  const dirtyRef = useRef(false);
  dirtyRef.current = dirty;
  const settingsOpenRef = useRef(false);
  settingsOpenRef.current = settingsOpen;
  const askingRef = useRef(false);
  askingRef.current = asking;
  const setSettingsForm = (change: React.SetStateAction<SystemSettingsPayload>) => {
    if (saving.current || !baseline) return;
    revision.current++;
    setTextCheck(null);
    setImageTestFeedback(null);
    setSettingsFeedback(null);
    applyForm(change);
  };

  const confirmWindowExit = () => {
    window.udDesktop?.setUnsavedSettingsState?.(false);
    window.udDesktop?.confirmWindowClose?.();
  };
  const continueEditing = () => {
    if (saving.current) return;
    const wasWindow = closeIntentRef.current === "window";
    closeIntentRef.current = "sheet";
    setCloseIntent("sheet");
    pendingClose.current = null;
    setAsking(false);
    if (wasWindow) {
      window.udDesktop?.cancelWindowClose?.();
    }
  };
  const finishClose = () => {
    const proceed = pendingClose.current;
    closeIntentRef.current = "sheet";
    setCloseIntent("sheet");
    pendingClose.current = null;
    returnFocus.current = null;
    setAsking(false);
    proceed?.();
  };
  useLayoutEffect(() => {
    if (!settingsOpen) return;
    return registerSettingsCloseGuard((proceed) => {
      if (saving.current) {
        pendingClose.current ??= proceed;
      } else if (asking) {
        continueEditing();
      } else if (dirty) {
        returnFocus.current = document.activeElement as HTMLElement | null;
        closeIntentRef.current = "sheet";
        setCloseIntent("sheet");
        pendingClose.current = proceed;
        setAsking(true);
      } else proceed();
    });
  });
  useLayoutEffect(() => {
    if (!asking && settingsOpen && returnFocus.current) {
      const target = returnFocus.current;
      returnFocus.current = null;
      if (target.isConnected) target.focus();
      else settingsDialogRef.current?.focus();
    }
  }, [asking, settingsOpen]);
  const [settingsSaving, setSettingsSaving] = useState(false);
  const hasUnsavedExitRisk = settingsOpen && (dirty || settingsSaving);
  useEffect(() => {
    window.udDesktop?.setUnsavedSettingsState?.(hasUnsavedExitRisk);
  }, [hasUnsavedExitRisk]);
  useEffect(() => () => {
    window.udDesktop?.setUnsavedSettingsState?.(false);
  }, []);
  useEffect(() => {
    const unsubscribe = window.udDesktop?.onWindowCloseRequested?.(() => {
      if (!settingsOpenRef.current) {
        confirmWindowExit();
        return;
      }
      if (saving.current) {
        closeIntentRef.current = "window";
        setCloseIntent("window");
        pendingClose.current = confirmWindowExit;
        return;
      }
      if (!dirtyRef.current) {
        confirmWindowExit();
        return;
      }
      if (!askingRef.current) {
        returnFocus.current = document.activeElement as HTMLElement | null;
      }
      closeIntentRef.current = "window";
      setCloseIntent("window");
      pendingClose.current = confirmWindowExit;
      setAsking(true);
    });
    return () => { unsubscribe?.(); };
  }, []);
  useEffect(() => {
    if (!hasUnsavedExitRisk || window.udDesktop?.onWindowCloseRequested) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener?.("beforeunload", onBeforeUnload);
    return () => {
      window.removeEventListener?.("beforeunload", onBeforeUnload);
    };
  }, [hasUnsavedExitRisk]);
  const [testingLlm, setTestingLlm] = useState(false);
  const [unlockFps, setUnlockFps] = useState(false);
  const [deviceFeedback, setDeviceFeedback] = useState("");
  const update = useUpdateState();
  const [hotFeedUrl, setHotFeedUrl] = useState("");
  const [hotChecking, setHotChecking] = useState(false);
  const [hotInstalling, setHotInstalling] = useState(false);
  const [manualProgress, setHotProgress] = useState<number | null>(null);
  const downloading =
    update.notice?.phase === "downloading" || update.notice?.phase === "installer-downloading";
  const hotProgress = hotInstalling ? manualProgress : downloading ? update.notice?.percent ?? 0 : null;
  const [hotCheckResult, setHotCheckResult] = useState<UdHotUpdateCheckResult | null>(null);
  const [hotFeedback, setHotFeedback] = useState<string>("");
  const [autoUpdateEnabled, setAutoUpdateEnabled] = useState(true);
  useEffect(() => {
    if (!settingsOpen) return;
    void window.udDesktop?.getDesktopPreferences?.().then((prefs) => {
      setUnlockFps(Boolean(prefs.unlockFps));
      setAutoUpdateEnabled(prefs.autoUpdateEnabled !== false);
      if (prefs.hotUpdateFeedUrl) setHotFeedUrl(prefs.hotUpdateFeedUrl);
    }).catch(() => {});
    setHotFeedback("");
    setHotCheckResult(null);
    void updateMonitor.refresh().then(({ feedUrl }) => {
      if (feedUrl) setHotFeedUrl(prev => prev || feedUrl);
    });
    return window.udDesktop?.onHotUpdateProgress?.(p => setHotProgress(p.percent));
  }, [settingsOpen]);

  const toggleAutoUpdate = async (enabled: boolean) => {
    setAutoUpdateEnabled(enabled);
    await window.udDesktop?.setDesktopPreferences?.({ autoUpdateEnabled: enabled }).catch(() => {});
  };

  const handleCheckHotUpdate = async () => {
    if (!window.udDesktop?.checkHotUpdate) return;
    setHotChecking(true);
    setHotFeedback("");
    setHotCheckResult(null);
    try {
      const res = await window.udDesktop.checkHotUpdate({
        feedUrl: hotFeedUrl.trim() || undefined,
      });
      setHotCheckResult(res);
      if (res.status === "up-to-date") {
        setHotFeedback("更新源暂未提供更高版本。");
      } else if (res.status === "installer-required") {
        const mb = res.installerBytes ? `约 ${(res.installerBytes / 1024 / 1024).toFixed(1)} MB` : "完整安装包";
        setHotFeedback(
          res.installerSha256 && window.udDesktop?.downloadFullInstaller && window.udDesktop?.runtimeConfig?.platform === "win32"
            ? `发现大版本 ${res.latestVersion}（${mb}），支持直接在客户端内下载并重启自动更新`
            : `发现新版本 ${res.latestVersion}（${mb}），内核需升级，请下载完整安装包`
        );
      } else {
        const mb = res.hotBundleBytes ? `约 ${(res.hotBundleBytes / 1024 / 1024).toFixed(1)} MB` : "轻量增量包";
        setHotFeedback(`发现轻量热更新 ${res.latestVersion}（${mb}）`);
      }
    } catch (cause) {
      setHotFeedback(`检查失败：${cause instanceof Error ? cause.message : String(cause)}`);
    } finally {
      setHotChecking(false);
    }
  };

  const handleInstallHotUpdate = async () => {
    if (!window.udDesktop?.installHotUpdate || !hotCheckResult?.hotBundleUrl) return;
    setHotInstalling(true);
    setHotProgress(0);
    setHotFeedback("正在下载并校验热更新包…");
    try {
      await window.udDesktop.installHotUpdate({
        hotBundleUrl: hotCheckResult.hotBundleUrl,
        hotBundleMirrors: hotCheckResult.hotBundleMirrors,
        expectedSha256: hotCheckResult.hotBundleSha256,
        latestVersion: hotCheckResult.latestVersion,
        notes: hotCheckResult.notes,
      });
      setHotCheckResult(null);
      setHotFeedback("");
      await updateMonitor.refresh();
    } catch (cause) {
      setHotFeedback(`安装失败：${cause instanceof Error ? cause.message : String(cause)}`);
    } finally {
      setHotInstalling(false);
      setHotProgress(null);
    }
  };

  const handleDownloadFullInstaller = async () => {
    if (!hotCheckResult?.installerUrl) return;
    setHotInstalling(true);
    setHotProgress(0);
    setHotFeedback("正在客户端内下载完整安装包（支持断点续传与 SHA-256 校验）…");
    try {
      const res = await startInAppInstallerDownload({
        installerUrl: hotCheckResult.installerUrl,
        installerMirrors: hotCheckResult.installerMirrors,
        installerSha256: hotCheckResult.installerSha256,
        installerBytes: hotCheckResult.installerBytes,
        latestVersion: hotCheckResult.installerVersion || hotCheckResult.latestVersion,
        notes: hotCheckResult.notes,
      });
      if (res?.canceled) {
        setHotFeedback("已暂停下载，再次点击可断点续传。");
      } else {
        setHotCheckResult(null);
        setHotFeedback("");
      }
    } catch (cause) {
      setHotFeedback(`下载失败：${cause instanceof Error ? cause.message : String(cause)}`);
    } finally {
      setHotInstalling(false);
      setHotProgress(null);
    }
  };

  const handleInstallLocalHotBundle = async () => {
    if (!window.udDesktop?.installLocalHotBundle) return;
    setHotFeedback("");
    setHotInstalling(true);
    try {
      const res = await window.udDesktop.installLocalHotBundle();
      if (res.canceled) return;
      setHotCheckResult(null);
      await updateMonitor.refresh();
    } catch (cause) {
      setHotFeedback(`导入失败：${cause instanceof Error ? cause.message : String(cause)}`);
    } finally {
      setHotInstalling(false);
      setHotProgress(null);
    }
  };

  const handleRollbackHotBundle = async () => {
    if (!window.udDesktop?.rollbackHotBundle) return;
    if (!window.confirm("停用更新包后，下次启动将使用内置版，不会立即切换。确认停用吗？")) return;
    setHotInstalling(true);
    setHotFeedback("");
    try {
      const result = await window.udDesktop.rollbackHotBundle();
      setHotCheckResult(null);
      if (!result.rolledBack) setHotFeedback("没有可停用的更新包。");
      await updateMonitor.refresh();
    } catch (cause) {
      setHotFeedback(`停用失败：${cause instanceof Error ? cause.message : String(cause)}`);
    } finally {
      setHotInstalling(false);
    }
  };

  const testLlm = async () => {
    if (!baseline || saving.current || testingLlm) return;
    const check = revision.current;
    setTestingLlm(true);
    try {
      const response = await apiPost<{ ok: boolean; message?: string }>("/api/v1/system/settings/test-llm", {
        model: settingsForm.llm_model, base_url: settingsForm.llm_base_url, api_key: settingsForm.llm_api_key,
      });
      if (check !== revision.current) return;
      const detailMsg = typeof response?.message === "string"
        ? response.message.trim().replace(/UrbanDraw/g, "极研")
        : "";
      setTextCheck(response.ok === true);
      setSettingsFeedback(
        detailMsg || (response.ok === true ? "文本连接测试通过。" : "连接测试失败，请检查文本服务配置。"),
      );
    } catch (err) {
      if (check !== revision.current) return;
      setTextCheck(false);
      const errMsg = err instanceof Error && err.message.trim()
        ? err.message.trim().replace(/UrbanDraw/g, "极研")
        : "";
      setSettingsFeedback(errMsg || "连接测试失败，请检查文本服务配置。");
    } finally {
      setTestingLlm(false);
    }
  };

  const changeRefreshMode = async (next: boolean) => {
    try {
      const result = await window.udDesktop?.setDesktopPreferences?.({ unlockFps: next });
      if (result) setUnlockFps(Boolean(result.unlockFps));
      setDeviceFeedback(result?.requiresRestart ? "重启应用后生效" : "");
    } catch (cause) {
      setDeviceFeedback(String(cause));
    }
  };

  const [settingsFeedback, setSettingsFeedback] = useState<string | null>(null);
  const [savedGeminiOrigin, setSavedGeminiOrigin] = useState<string>(
    extractUrlOrigin(OFFICIAL_GOOGLE_GEMINI_URL)
  );
  const [imageTesting, setImageTesting] = useState(false);
  const [imageTestFeedback, setImageTestFeedback] = useState<{
    ok: boolean;
    message: string;
    latencyMs?: number;
    model?: string;
  } | null>(null);
  const [urbanDrawLoggingIn, setUrbanDrawLoggingIn] = useState(false);
  const [urbanDrawDisconnecting, setUrbanDrawDisconnecting] = useState(false);
  const [urbanDrawFeedback, setUrbanDrawFeedback] = useState<{
    tone: "ok" | "warn" | "err" | "info";
    text: string;
  } | null>(null);
  const [chatSyncPulling, setChatSyncPulling] = useState(false);
  const [chatSyncNotice, setChatSyncNotice] = useState<string | null>(null);
  const chatSyncSeqRef = useRef(0);
  useEffect(() => () => {
    chatSyncSeqRef.current++;
  }, []);
  useEffect(() => {
    chatSyncSeqRef.current++;
    setChatSyncPulling(false);
    setChatSyncNotice(null);
  }, [settingsOpen, urbanDrawWallet?.account_key, urbanDrawSession?.connected]);
  useEffect(() => {
    if (settingsOpen && !prevSettingsOpenRef.current) {
      settingsOpenerRef.current = document.activeElement as HTMLElement | null;
      const raf = window.requestAnimationFrame(() => {
        settingsDialogRef.current?.focus();
      });
      prevSettingsOpenRef.current = true;
      return () => window.cancelAnimationFrame(raf);
    }
    if (!settingsOpen && prevSettingsOpenRef.current) {
      prevSettingsOpenRef.current = false;
      const opener = settingsOpenerRef.current;
      if (opener && typeof opener.focus === "function" && document.contains(opener)) {
        opener.focus();
      }
      settingsOpenerRef.current = null;
    }
  }, [settingsOpen]);
  useLayoutEffect(() => {
    if (settingsOpen) void refreshUrbanDrawState();
  }, [settingsOpen, refreshUrbanDrawState]);
  useEffect(() => {
    if (!settingsOpen || typeof getUrbanDrawTextModels !== "function") return;
    let active = true;
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : undefined;
    void getUrbanDrawTextModels(ctrl?.signal)
      .then((res) => {
        if (!active) return;
        if (Array.isArray(res?.text_models) && res.text_models.length > 0) {
          setTextModelCatalog(normalizeTextModelCatalog(res.text_models));
        }
      })
      .catch(() => {
        // Keep bundled official catalog fallback
      });
    return () => {
      active = false;
      ctrl?.abort();
    };
  }, [settingsOpen]);
  useEffect(() => {
    setBaseline(null);
    applyForm(EMPTY_FORM);
    setTextCheck(null);
    setEditor(null);
    if (!settingsOpen) return;
    let current = true;
    setSettingsFeedback(null);
    setImageTestFeedback(null);
    setUrbanDrawFeedback(null);
    apiGet<SystemSettingsPayload>("/api/v1/system/settings")
      .then((res) => {
        if (!current) return;
        if (res?.status === "ok") {
          const loadedBaseUrl =
            res.gemini_base_url || OFFICIAL_GOOGLE_GEMINI_URL;
          const loadedLlmUrl =
            res.base_url || res.llm_base_url || "https://api.deepseek.com/chat/completions";
          const loadedLlmProvider = inferLlmProviderFromUrl(
            loadedLlmUrl,
            res.llm_provider
          );
          const rawLoadedLlmModel =
            res.model ||
            res.llm_model ||
            (loadedLlmProvider === "urbandraw" ? "deepseek-flash" : "deepseek-chat");
          const loadedLlmModel =
            loadedLlmProvider === "urbandraw"
              ? canonicalizeTextModelId(rawLoadedLlmModel) || "deepseek-flash"
              : rawLoadedLlmModel;
          setSavedGeminiOrigin(extractUrlOrigin(loadedBaseUrl));
          const loaded: SystemSettingsPayload = {
            ...EMPTY_FORM,
            ...settingsSnapshot(res),
            llm_provider: loadedLlmProvider,
            llm_model: loadedLlmModel,
            llm_base_url: loadedLlmUrl,
            llm_api_key: "",
            llm_api_key_masked:
              res.api_key_masked ?? res.llm_api_key_masked ?? "",
            image_provider: res.image_provider || "auto",
            gemini_api_key: "",
            gemini_api_key_masked: res.gemini_api_key_masked ?? "",
            has_gemini_key: Boolean(res.has_gemini_key),
            gemini_base_url: loadedBaseUrl,
            gemini_image_model:
              res.gemini_image_model || EMPTY_FORM.gemini_image_model,
            sd_api_url: res.sd_url || res.sd_api_url || EMPTY_FORM.sd_api_url,
            baidu_ak: "",
            baidu_ak_masked: res.baidu_ak_masked ?? "",
          };
          applyForm(loaded);
          setBaseline(settingsSnapshot(loaded));
        } else setSettingsFeedback("读取设置失败，请关闭后重试。");
      })
      .catch(() => {
        if (current) setSettingsFeedback("读取设置失败，请关闭后重试。");
      });
    return () => { current = false; revision.current++; };
  }, [settingsOpen]);
  const normalizedGeminiUrl = normalizeUrlCompare(settingsForm.gemini_base_url);
  const isUrbanDrawPresetActive =
    normalizedGeminiUrl === normalizeUrlCompare(URBANDRAW_CLOUD_URL) ||
    normalizedGeminiUrl === "https://draw.jiyan.ink";
  const isGoogleDefaultActive =
    normalizedGeminiUrl === normalizeUrlCompare(OFFICIAL_GOOGLE_GEMINI_URL);
  const effectiveUrbanDrawConnected = !urbanDrawWalletLoading && !urbanDrawDisconnecting &&
    !urbanDrawLoggingIn && urbanDrawSession?.connected === true;
  const connectedEmailDisplay = urbanDrawSession?.email_masked || urbanDrawSession?.username || "已授权账号";
  const connectedDeviceDisplay = urbanDrawSession?.device_name || "";
  const currentGeminiOrigin = extractUrlOrigin(
    settingsForm.gemini_base_url || OFFICIAL_GOOGLE_GEMINI_URL
  );
  const geminiHostChanged =
    Boolean(savedGeminiOrigin) &&
    Boolean(currentGeminiOrigin) &&
    currentGeminiOrigin !== savedGeminiOrigin;
  const geminiNeedsNewKeyForHost =
    geminiHostChanged &&
    Boolean(settingsForm.has_gemini_key || settingsForm.gemini_api_key_masked) &&
    !settingsForm.gemini_api_key?.trim() &&
    !(isUrbanDrawPresetActive && effectiveUrbanDrawConnected);

  const handleUrbanDrawOneClickLogin = async () => {
    if (urbanDrawLoggingIn || saving.current || !baseline) return;
    if (!window.udDesktop?.startUrbanDrawLogin) {
      setUrbanDrawFeedback({
        tone: "info",
        text: "一键浏览器授权仅在桌面端客户端可用；浏览器开发模式请在「图片 → 修改」中配置连接。",
      });
      return;
    }

    setUrbanDrawLoggingIn(true);
    revision.current++;
    setImageTestFeedback(null);
    invalidateUrbanDrawState();
    setUrbanDrawFeedback({
      tone: "info",
      text: "已在系统浏览器打开极研授权页，请在浏览器中确认登录…",
    });

    try {
      const res = await window.udDesktop.startUrbanDrawLogin();
      if (res?.ok && res.account) {
        invalidateUrbanDrawState();
        setImageTestFeedback(null);

        const savedIsUrbanDraw =
          savedGeminiOrigin === extractUrlOrigin(URBANDRAW_CLOUD_URL) ||
          savedGeminiOrigin === "https://draw.jiyan.ink";
        const hasSavedCustomThirdPartyKey =
          Boolean(settingsForm.has_gemini_key || settingsForm.gemini_api_key_masked) &&
          !savedIsUrbanDraw;

        const nextProvider =
          settingsForm.image_provider === "offline"
            ? "auto"
            : settingsForm.image_provider || "auto";
        const hasManualLlmKey = Boolean(
          settingsForm.llm_api_key_masked || settingsForm.llm_api_key?.trim()
        );
        const shouldAutoSwitchLlm =
          !hasManualLlmKey && settingsForm.llm_provider !== "ollama";
        const canonicalLlmModel = canonicalizeTextModelId(settingsForm.llm_model);
        const nextLlmModel = urbanDrawTextModelOptions.some(
          (o) => o.id === canonicalLlmModel
        )
          ? canonicalLlmModel
          : "deepseek-flash";

        setSettingsForm((s) => ({
          ...s,
          image_provider: nextProvider,
          gemini_base_url: URBANDRAW_CLOUD_URL,
          ...(shouldAutoSwitchLlm
            ? {
                llm_provider: "urbandraw",
                llm_base_url: URBANDRAW_LLM_CHAT_URL,
                llm_model: nextLlmModel,
              }
            : {}),
        }));

        if (!hasSavedCustomThirdPartyKey) {
          const receipt = await apiPut<SystemSettingsPayload>("/api/v1/system/settings", {
            image_provider: nextProvider,
            gemini_base_url: URBANDRAW_CLOUD_URL,
            gemini_image_model:
              settingsForm.gemini_image_model || "gemini-nano-banana-3",
            ...(shouldAutoSwitchLlm
              ? {
                  llm_provider: "urbandraw",
                  base_url: URBANDRAW_LLM_CHAT_URL,
                  llm_base_url: URBANDRAW_LLM_CHAT_URL,
                  model: nextLlmModel,
                  llm_model: nextLlmModel,
                }
              : {}),
          });
          if (receipt?.status !== "ok") throw new Error("连接配置未保存。");
          // This action only commits the connection fields. Keep unrelated edits dirty.
          setBaseline((prev) => prev && settingsSnapshot({
            ...prev, image_provider: receipt.image_provider || nextProvider,
            gemini_base_url: receipt.gemini_base_url || URBANDRAW_CLOUD_URL,
            gemini_image_model: receipt.gemini_image_model || settingsForm.gemini_image_model,
            ...(shouldAutoSwitchLlm ? { llm_provider: "urbandraw", llm_base_url: URBANDRAW_LLM_CHAT_URL,
              llm_model: receipt.model || nextLlmModel } : {}),
          }));
          setSavedGeminiOrigin(extractUrlOrigin(URBANDRAW_CLOUD_URL));
          await Promise.all([refreshSystemHud(), refreshUrbanDrawState()]);
          setUrbanDrawFeedback({
            tone: "ok",
            text: shouldAutoSwitchLlm
              ? "极研桌面端授权成功，已自动免密钥接通云端生图与文本规划推演（共用人民币余额）。"
              : "极研桌面端授权成功，已自动启用 draw.239020.xyz 云端生图接口。",
          });
        } else {
          await Promise.all([refreshSystemHud(), refreshUrbanDrawState()]);
          setUrbanDrawFeedback({
            tone: "ok",
            text: "极研授权成功。已预填 draw.239020.xyz（未覆盖您保存的自定义第三方密钥），如需切换请点击下方「保存配置」。",
          });
        }
      } else if (res?.canceled) {
        setUrbanDrawFeedback({
          tone: "info",
          text: res.error || "已取消浏览器授权。",
        });
      } else {
        setUrbanDrawFeedback({
          tone: "err",
          text: res?.error || "极研浏览器授权未完成，请重试。",
        });
      }
    } catch (err: any) {
      setUrbanDrawFeedback({
        tone: "err",
        text: `授权失败：${err?.message || String(err)}`,
      });
    } finally {
      setUrbanDrawLoggingIn(false);
    }
  };

  const handleCancelUrbanDrawLogin = async () => {
    try {
      await window.udDesktop?.cancelUrbanDrawLogin?.();
    } catch {
      // ignore
    } finally {
      setUrbanDrawLoggingIn(false);
      setUrbanDrawFeedback({ tone: "info", text: "已取消等待浏览器授权。" });
    }
  };

  const handleDisconnectUrbanDraw = async () => {
    if (urbanDrawDisconnecting) return;
    chatSyncSeqRef.current++;
    setChatSyncPulling(false);
    setChatSyncNotice(null);
    setUrbanDrawDisconnecting(true);
    revision.current++;
    setImageTestFeedback(null);
    invalidateUrbanDrawState();
    setUrbanDrawFeedback(null);
    try {
      const res = window.udDesktop?.disconnectUrbanDraw
        ? await window.udDesktop.disconnectUrbanDraw()
        : (await deleteUrbanDrawSession(), { ok: true, remoteRevoked: true as boolean, warning: undefined as string | undefined });
      if (!res?.ok) throw new Error("未能确认断开状态。");
      invalidateUrbanDrawState();
      await Promise.all([refreshSystemHud(), refreshUrbanDrawState()]);
      if (res?.warning) {
        setUrbanDrawFeedback({ tone: "warn", text: res.warning });
      } else {
        setUrbanDrawFeedback({ tone: "info", text: "已断开极研桌面端设备连接。" });
      }
    } catch (err: any) {
      setUrbanDrawFeedback({
        tone: "err",
        text: `断开连接失败：${err?.message || String(err)}`,
      });
    } finally {
      setUrbanDrawDisconnecting(false);
    }
  };
  const handleManualChatSyncPull = async () => {
    if (chatSyncPulling || urbanDrawDisconnecting || urbanDrawLoggingIn) return;
    if (typeof pullUrbanDrawChatSync !== "function") return;
    const seq = ++chatSyncSeqRef.current;
    const expectedAccount = urbanDrawWallet?.account_key || "";
    setChatSyncPulling(true);
    setChatSyncNotice(null);
    try {
      const res = await pullUrbanDrawChatSync(activeProjectId || undefined);
      if (seq !== chatSyncSeqRef.current) return;
      const liveWallet = useStudioStore.getState().urbanDrawWallet;
      if (expectedAccount && liveWallet?.account_key && liveWallet.account_key !== expectedAccount) {
        return;
      }
      if (res?.status === "ok") {
        const total = (Number(res.copilot_count) || 0) + (Number(res.studio_count) || 0);
        setChatSyncNotice(total > 0 ? `已同步 ${total} 条云端记录` : "已是最新");
      } else {
        setChatSyncNotice("暂未启用云同步");
      }
    } catch {
      if (seq === chatSyncSeqRef.current) {
        setChatSyncNotice("同步失败，请稍后重试");
      }
    } finally {
      if (seq === chatSyncSeqRef.current) {
        setChatSyncPulling(false);
      }
    }
  };

  const handleTestImageConnection = async () => {
    if (!baseline || saving.current || imageTesting) return;
    const check = revision.current;
    const providerMode = settingsForm.image_provider || "auto";
    if (
      (providerMode === "auto" || providerMode === "gemini") &&
      geminiNeedsNewKeyForHost
    ) {
      setImageTestFeedback({
        ok: false,
        message: "接口地址已变更。请先填入新站点的密钥，再测试连接。",
      });
      return;
    }

    setImageTesting(true);
    setImageTestFeedback(null);
    try {
      const res = await apiPost<any>("/api/v1/system/settings/test-image", {
        image_provider: providerMode,
        gemini_api_key: settingsForm.gemini_api_key?.trim() || undefined,
        gemini_base_url:
          settingsForm.gemini_base_url?.trim() || OFFICIAL_GOOGLE_GEMINI_URL,
        gemini_image_model:
          settingsForm.gemini_image_model || "gemini-nano-banana-3",
        sd_url: settingsForm.sd_api_url || "http://127.0.0.1:7860",
      });
      if (check !== revision.current) return;
      const rawLatency =
        typeof res?.latency_ms === "number" && res.latency_ms > 0
          ? Math.round(res.latency_ms)
          : undefined;

      setImageTestFeedback({
        ok: res?.ok === true,
        message: res?.ok === true ? "生图接口连接正常" : "未能连通生图服务，请检查配置。",
        latencyMs: rawLatency,
        model: res?.model ? String(res.model) : undefined,
      });
    } catch {
      if (check !== revision.current) return;
      setImageTestFeedback({
        ok: false,
        message: "测试失败，请检查图片服务配置。",
      });
    } finally {
      setImageTesting(false);
    }
  };

  const handleSaveSettings = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (saving.current || !dirty || urbanDrawLoggingIn || (asking && e)) return;
    saving.current = true;
    revision.current++;
    setSettingsSaving(true);
    setSettingsFeedback(null);
    try {
      const payload: Record<string, any> = {
        llm_provider: settingsForm.llm_provider,
        model: settingsForm.llm_model,
        llm_model: settingsForm.llm_model,
        base_url: settingsForm.llm_base_url,
        llm_base_url: settingsForm.llm_base_url,
        image_provider: settingsForm.image_provider || "auto",
        gemini_base_url:
          settingsForm.gemini_base_url?.trim() || OFFICIAL_GOOGLE_GEMINI_URL,
        gemini_image_model:
          settingsForm.gemini_image_model || "gemini-nano-banana-3",
        sd_url: settingsForm.sd_api_url,
        sd_api_url: settingsForm.sd_api_url,
      };
      if (settingsForm.llm_api_key && settingsForm.llm_api_key.trim()) {
        payload.api_key = settingsForm.llm_api_key.trim();
        payload.llm_api_key = settingsForm.llm_api_key.trim();
      }
      if (settingsForm.gemini_api_key && settingsForm.gemini_api_key.trim()) {
        payload.gemini_api_key = settingsForm.gemini_api_key.trim();
      }
      if (settingsForm.baidu_ak && settingsForm.baidu_ak.trim()) {
        payload.baidu_ak = settingsForm.baidu_ak.trim();
      }
      payload.student_name = settingsForm.student_name || "";
      payload.student_id = settingsForm.student_id || "";
      payload.student_school = settingsForm.student_school || "";
      payload.student_major = settingsForm.student_major || "城乡规划";
      payload.course_name =
        settingsForm.course_name || "城市更新与城市设计课程作业";
      const saved = await apiPut<any>("/api/v1/system/settings", payload);
      if (saved?.status !== "ok") throw new Error("missing save acknowledgement");
      const persistedGeminiUrl =
        saved?.gemini_base_url ||
        settingsForm.gemini_base_url?.trim() ||
        OFFICIAL_GOOGLE_GEMINI_URL;
      setSavedGeminiOrigin(extractUrlOrigin(persistedGeminiUrl));
      setSettingsFeedback(
        geminiNeedsNewKeyForHost
          ? "已保存新接口地址并清除旧站点密钥。请填入新密钥以启用云端生图。"
          : "设置已保存并立即生效。"
      );
      const persisted: SystemSettingsPayload = {
        ...settingsSnapshot({ ...settingsForm, ...saved }),
        llm_model: saved.model ?? settingsForm.llm_model,
        llm_base_url: saved.base_url ?? settingsForm.llm_base_url,
        sd_api_url: saved.sd_url ?? settingsForm.sd_api_url,
        gemini_base_url: persistedGeminiUrl,
        llm_api_key: "", gemini_api_key: "", baidu_ak: "",
        llm_api_key_masked: saved.api_key_masked ?? settingsForm.llm_api_key_masked ?? "",
        gemini_api_key_masked: saved.gemini_api_key_masked ?? "",
        has_gemini_key: Boolean(saved.has_gemini_key),
        baidu_ak_masked: saved.baidu_ak_masked ?? settingsForm.baidu_ak_masked ?? "",
      };
      applyForm(persisted);
      setBaseline(settingsSnapshot(persisted));
      setTextCheck(null);
      setImageTestFeedback(null);
      if (pendingClose.current) finishClose();
      // A failed HUD refresh must never offer to save a successful PUT again.
      void Promise.allSettled([Promise.resolve().then(() => refreshSystemHud()), Promise.resolve().then(() => refreshUrbanDrawState())]);
    } catch {
      const wasWindow = closeIntentRef.current === "window";
      closeIntentRef.current = "sheet";
      setCloseIntent("sheet");
      pendingClose.current = null;
      setAsking(false);
      setSettingsFeedback("保存失败，已保留修改，请重试。");
      if (wasWindow) {
        window.udDesktop?.cancelWindowClose?.();
      }
    } finally {
      saving.current = false;
      setSettingsSaving(false);
    }
  };
  if (!settingsOpen) return null;
  const models = modelRows(settingsForm,
    isUrbanDrawPresetActive ? "UrbanDraw" : isGoogleDefaultActive ? "Google" : "自定义云端",
    effectiveUrbanDrawConnected, geminiNeedsNewKeyForHost, textCheck, imageTestFeedback?.ok ?? null);
  const summary = "cursor-pointer select-none text-[13px] font-semibold text-[var(--label-primary)]";
  const utilities = (
    <>
            {/* Local Engines & Desktop Diagnostics */}
            <details className="apple-inset-group space-y-2.5 p-3.5">
              <summary className={summary}>本地引擎与设备</summary>
              <div className="grid grid-cols-3 gap-2.5">
                <div className="apple-stat-tile">
                  <div className="text-[11px] text-[var(--label-secondary)]">空间数据库</div>
                  <div
                    className="mt-0.5 flex items-center gap-1 text-[12px] font-semibold ud-tabular"
                    style={{ color: "var(--status-ok)" }}
                  >
                    <ShieldCheck className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">
                      {enginesHud?.duckdb_version || "本地引擎就绪"}
                    </span>
                  </div>
                </div>
                <div className="apple-stat-tile">
                  <div className="text-[11px] text-[var(--label-secondary)]">路网分析</div>
                  <div
                    className="mt-0.5 text-[12px] font-semibold"
                    style={{ color: "var(--status-ok)" }}
                  >
                    离线并行就绪
                  </div>
                </div>
                <div className="apple-stat-tile">
                  <div className="text-[11px] text-[var(--label-secondary)]">规划规范库</div>
                  <div className="mt-0.5 text-[12px] font-semibold text-[var(--accent)]">
                    跨项目只读共享
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2 text-[12px]">
                {window.udDesktop?.openHardwareDiagnostics && (
                  <AppleButton
                    variant="bordered"
                    size="sm"
                    onClick={() => void window.udDesktop?.openHardwareDiagnostics?.()}
                  >
                    硬件加速诊断
                  </AppleButton>
                )}
                {window.udDesktop?.setDesktopPreferences && (
                  <label className="ml-1 flex cursor-pointer select-none items-center gap-1.5 text-[12px] text-[var(--label-secondary)]">
                    <input
                      type="checkbox"
                      checked={unlockFps}
                      onChange={(event) => void changeRefreshMode(event.target.checked)}
                      className="accent-[var(--accent)]"
                    />
                    <span>解除垂直同步帧率上限</span>
                  </label>
                )}
                {deviceFeedback && (
                  <span role="status" className="text-[11.5px] text-[var(--label-secondary)]">
                    {deviceFeedback}
                  </span>
                )}
              </div>
            </details>
              {window.udDesktop && (
                <div
                  id="ud-version-section"
                  tabIndex={-1}
                  onFocus={revealSection}
                  data-testid="hot-update-section"
                  className="apple-inset-group space-y-2.5 p-3.5"
                >
                  <details className="space-y-2.5">
                    <summary className={summary}>版本与更新 · {update.title}</summary>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 text-[12.5px] font-semibold text-[var(--label-primary)]">
                      <RefreshCw className="h-3.5 w-3.5 text-[var(--accent)]" />
                      <span>版本与更新</span>
                    </div>
                    <span data-testid="update-status" data-state={update.kind} role="status"
                      className="rounded-full bg-[var(--accent-tint)] px-2 py-0.5 text-[11px] font-medium text-[var(--accent)]">
                      {update.title}
                    </span>
                  </div>

                  <dl data-testid="version-panel" className="grid grid-cols-2 gap-2 text-[11.5px]">
                    {[
                      ["当前运行", update.running ? "v" + update.running : "未知"],
                      ["内置程序（壳）", update.shell ? "v" + update.shell : "未知"],
                      ["运行中的热更新", update.overlay === null ? "未加载" : update.overlay ? "v" + update.overlay : "未知"],
                      ["构建提交", update.commit || "未提供"],
                    ].map(([label, value]) => (
                      <div key={label} className="min-w-0 rounded-lg bg-[var(--surface-secondary)] px-2.5 py-2">
                        <dt className="text-[var(--label-secondary)]">{label}</dt>
                        <dd className="mt-0.5 break-all font-mono text-[var(--label-primary)]">{value}</dd>
                      </div>
                    ))}
                  </dl>
                  <div className="flex items-start justify-between gap-2 text-[11.5px] leading-relaxed">
                    <p className="text-[var(--label-secondary)]">{update.detail}</p>
                    <button type="button" className="shrink-0 text-[var(--accent)]"
                      onClick={() => void updateMonitor.refresh()}>刷新状态</button>
                  </div>

                  {window.udDesktop.setDesktopPreferences && <label className="flex cursor-pointer select-none items-center gap-1.5 text-[11.5px] text-[var(--label-primary)]">
                    <input
                      type="checkbox"
                      checked={autoUpdateEnabled}
                      onChange={(e) => void toggleAutoUpdate(e.target.checked)}
                      className="accent-[var(--accent)]"
                    />
                    <span>每次启动自动检查更新并后台拉取轻量增量包</span>
                  </label>}

                  <div className="flex flex-wrap items-center gap-2">
                    <AppleButton
                      variant="bordered"
                      size="sm"
                      data-testid="check-hot-update-btn"
                      onClick={() => void handleCheckHotUpdate()}
                      disabled={!window.udDesktop.checkHotUpdate || hotChecking || hotInstalling || downloading}
                    >
                      {hotChecking ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                      <span>{hotChecking ? "正在检查…" : "检查热更新"}</span>
                    </AppleButton>

                    <AppleButton
                      variant="bordered"
                      size="sm"
                      data-testid="import-hot-bundle-btn"
                      onClick={() => void handleInstallLocalHotBundle()}
                      disabled={!window.udDesktop.installLocalHotBundle || hotChecking || hotInstalling || downloading}
                    >
                      <FolderUp className="h-3.5 w-3.5" />
                      <span>导入本地 .zip 更新包</span>
                    </AppleButton>

                    {hotCheckResult?.status === "hot-update-available" && !update.restartTarget && !downloading && (
                      <AppleButton
                        variant="prominent"
                        size="sm"
                        data-testid="install-hot-update-btn"
                        onClick={() => void handleInstallHotUpdate()}
                        disabled={!window.udDesktop.installHotUpdate || hotChecking || hotInstalling}
                      >
                        <Download className="h-3.5 w-3.5" />
                        <span>
                          {hotInstalling
                            ? `下载中 ${hotProgress ?? 0}%`
                            : `安装 ${hotCheckResult.latestVersion}`}
                        </span>
                      </AppleButton>
                    )}

                    {hotCheckResult?.status === "installer-required" && hotCheckResult.installerUrl && !update.restartTarget && !downloading && (
                      <>
                        {hotCheckResult.installerSha256 &&
                        window.udDesktop?.downloadFullInstaller &&
                        window.udDesktop?.runtimeConfig?.platform === "win32" ? (
                          <>
                            <AppleButton
                              variant="prominent"
                              size="sm"
                              data-testid="install-full-installer-btn"
                              disabled={hotChecking || hotInstalling}
                              onClick={() => void handleDownloadFullInstaller()}
                            >
                              <Download className="h-3.5 w-3.5" />
                              <span>
                                {hotInstalling
                                  ? `下载中 ${hotProgress ?? 0}%`
                                  : `客户端内下载并更新 ${hotCheckResult.latestVersion}`}
                              </span>
                            </AppleButton>
                            <AppleButton
                              variant="bordered"
                              size="sm"
                              onClick={() => void window.udDesktop?.openExternalUrl?.(hotCheckResult.installerUrl!)}
                            >
                              <ExternalLink className="h-3.5 w-3.5" />
                              <span>浏览器下载</span>
                            </AppleButton>
                          </>
                        ) : (
                          <AppleButton
                            variant="prominent"
                            size="sm"
                            onClick={() => void window.udDesktop?.openExternalUrl?.(hotCheckResult.installerUrl!)}
                          >
                            <ExternalLink className="h-3.5 w-3.5" />
                            <span>下载完整安装包（国内直连）</span>
                          </AppleButton>
                        )}
                        {hotCheckResult.installerMirrors?.[0] && (
                          <AppleButton
                            variant="bordered"
                            size="sm"
                            onClick={() => void window.udDesktop?.openExternalUrl?.(hotCheckResult.installerMirrors![0])}
                          >
                            <ExternalLink className="h-3.5 w-3.5" />
                            <span>备用源</span>
                          </AppleButton>
                        )}
                      </>
                    )}

                    {update.canDisable && window.udDesktop.rollbackHotBundle && (
                      <AppleButton
                        variant="bordered"
                        size="sm"
                        disabled={hotChecking || hotInstalling || downloading}
                        onClick={() => void handleRollbackHotBundle()}
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                        <span>停用热更新包</span>
                      </AppleButton>
                    )}

                    {update.restartTarget &&
                      (update.restartMode === "installer"
                        ? window.udDesktop.applyStagedInstallerAndRestart
                        : window.udDesktop.relaunchApp) && (
                      <AppleButton
                        variant="prominent"
                        size="sm"
                        data-testid="relaunch-hot-update-btn"
                        disabled={hotChecking || hotInstalling || downloading}
                        onClick={() => void requestUpdateRestart()}
                      >
                        <span>{update.restartMode === "installer" ? "重启并自动更新" : "重启应用"}</span>
                      </AppleButton>
                    )}
                  </div>

                  {downloading && (
                    <div role="status" className="flex items-center justify-between gap-2 text-[11.5px] text-[var(--label-secondary)]">
                      <span>
                        正在下载 v{update.notice?.latestVersion}
                        {update.notice?.phase === "installer-downloading" && update.notice?.totalBytes
                          ? `（${((update.notice.receivedBytes || 0) / 1024 / 1024).toFixed(1)} / ${(update.notice.totalBytes / 1024 / 1024).toFixed(1)} MB）`
                          : ""}
                        {" "}· {hotProgress}%
                      </span>
                      {update.notice?.phase === "installer-downloading" && window.udDesktop.cancelFullInstallerDownload && (
                        <button
                          type="button"
                          onClick={() => void cancelInAppInstallerDownload()}
                          className="shrink-0 text-[var(--accent)] hover:underline"
                        >
                          暂停 / 取消
                        </button>
                      )}
                    </div>
                  )}
                  {hotProgress !== null && (
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-secondary)]">
                      <div
                        className="h-full bg-[var(--accent)] transition-all duration-150"
                        style={{ width: `${Math.max(4, Math.min(100, hotProgress))}%` }}
                      />
                    </div>
                  )}

                  {hotFeedback && (
                    <div className="text-[11.5px] font-medium text-[var(--label-primary)]">
                      {hotFeedback}
                    </div>
                  )}

                  <details className="text-[11px] text-[var(--label-secondary)]">
                    <summary className="cursor-pointer select-none hover:text-[var(--label-primary)]">
                      更新源地址（默认国内高速源优先，GitHub 自动兜底；不随模型配置保存）
                    </summary>
                    <input
                      type="url"
                      value={hotFeedUrl}
                      onChange={(e) => setHotFeedUrl(e.target.value)}
                      placeholder="https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/hot-update-manifest.json"
                      className="apple-field mt-1.5 w-full font-mono text-[11px]"
                    />
                  </details>
                  </details>
                </div>
              )}

            {/* Unified UrbanDraw Cloud Account Card (Keyless Image + Video + 4-Tier Text) */}
            <section
              id="ud-account-section"
              tabIndex={-1}
              onFocus={revealSection}
              data-testid="urbandraw-device-auth-card"
              className="apple-inset-group space-y-2.5 p-4"
            >
              <details className="space-y-2.5">
                <summary className={summary}>账户与余额 · 极研</summary>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5 text-[13px] font-semibold text-[var(--label-primary)]">
                    <Sparkles className="h-4 w-4 text-[var(--accent)]" />
                    <span>极研云端账号（免粘贴密钥 · 生图与文本推演共用余额）</span>
                  </div>
                  {effectiveUrbanDrawConnected ? (
                    <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11.5px] text-[var(--label-secondary)]">
                      <span
                        className="inline-flex items-center gap-1 font-medium"
                        style={{ color: "var(--status-ok)" }}
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        <span>{connectedEmailDisplay}</span>
                      </span>
                      {connectedDeviceDisplay && (
                        <span className="text-[11px] text-[var(--label-tertiary)]">
                          · 设备 {connectedDeviceDisplay}
                        </span>
                      )}
                    </div>
                  ) : (
                    <p className="mt-0.5 text-[11.5px] text-[var(--label-secondary)]">
                      一键浏览器授权即可免配 Key 使用云端生图、视频漫游与多档文本规划推演，纯人民币按真实 tokens 结算。
                    </p>
                  )}
                </div>

                <div className="flex shrink-0 items-center gap-1.5">
                  {effectiveUrbanDrawConnected ? (
                    <>
                      <AppleButton
                        variant="tinted"
                        size="sm"
                        disabled={!urbanDrawWallet?.available || urbanDrawWallet.auth_mode !== "device"}
                        onClick={() => openUrbanDrawRecharge()}
                      >
                        <Wallet className="h-3.5 w-3.5" />
                        <span>充值</span>
                      </AppleButton>
                      <AppleButton
                        variant="bordered"
                        size="sm"
                        data-testid="urbandraw-disconnect-btn"
                        disabled={urbanDrawDisconnecting}
                        onClick={() => void handleDisconnectUrbanDraw()}
                      >
                        {urbanDrawDisconnecting ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <LogOut className="h-3.5 w-3.5" />
                        )}
                        <span>断开连接</span>
                      </AppleButton>
                    </>
                  ) : urbanDrawLoggingIn ? (
                    <AppleButton
                      variant="bordered"
                      size="sm"
                      data-testid="urbandraw-cancel-login-btn"
                      onClick={() => void handleCancelUrbanDrawLogin()}
                    >
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      <span>取消授权等待</span>
                    </AppleButton>
                  ) : (
                    <AppleButton
                      variant="prominent"
                      size="sm"
                      data-testid="urbandraw-one-click-login-btn"
                      disabled={!baseline || settingsSaving || urbanDrawWalletLoading || urbanDrawDisconnecting}
                      onClick={() => void handleUrbanDrawOneClickLogin()}
                    >
                      <LogIn className="h-3.5 w-3.5" />
                      <span>一键登录极研</span>
                    </AppleButton>
                  )}
                </div>
              </div>

              {effectiveUrbanDrawConnected && !urbanDrawFeedback && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-[9px] bg-[var(--surface-secondary)]/65 px-3 py-1.5 text-[11.5px] text-[var(--label-secondary)]">
                  <span>已免密钥接通云端接口，在模型设置中选择极研即可使用。</span>
                  <a
                    href={URBANDRAW_WEB_URL}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex shrink-0 items-center gap-1 font-medium text-[var(--accent)] hover:underline"
                  >
                    <span>查看官网计费标准</span>
                    <ExternalLink className="h-3 w-3" />
                  </a>
                </div>
              )}

              {urbanDrawFeedback && (
                <div
                  data-testid="urbandraw-auth-feedback"
                  className="rounded-[8px] border px-2.5 py-1.5 text-[11.5px] leading-[1.5]"
                  style={
                    urbanDrawFeedback.tone === "ok"
                      ? {
                          background: "var(--status-ok-tint)",
                          borderColor: "rgba(36, 138, 61, 0.22)",
                          color: "var(--status-ok)",
                        }
                      : urbanDrawFeedback.tone === "warn"
                        ? {
                            background: "var(--status-warn-tint)",
                            borderColor: "rgba(178, 80, 0, 0.22)",
                            color: "var(--status-warn)",
                          }
                        : urbanDrawFeedback.tone === "err"
                          ? {
                              background: "var(--status-err-tint)",
                              borderColor: "rgba(215, 0, 21, 0.22)",
                              color: "var(--status-err)",
                            }
                          : {
                              background: "var(--accent-tint)",
                              borderColor: "rgba(0, 113, 227, 0.2)",
                              color: "var(--accent)",
                            }
                  }
                >
                  {urbanDrawFeedback.text}
                </div>
              )}
              {!settingsSaving &&
                effectiveUrbanDrawConnected &&
                urbanDrawWallet?.connected === true &&
                urbanDrawWallet.available === true &&
                urbanDrawWallet.auth_mode === "device" &&
                urbanDrawWallet.chat_cloud_enabled === true && (
                  urbanDrawWallet.chat_sync_authorized !== true ? (
                    <div
                      data-testid="urbandraw-chat-sync-upgrade"
                      className="flex flex-wrap items-center justify-between gap-2 rounded-[9px] border border-[var(--separator)] bg-[var(--surface-secondary)]/65 px-3 py-2 text-[11.5px] text-[var(--label-secondary)]"
                    >
                      <span className="inline-flex items-center gap-1.5">
                        <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
                        <span>跨设备云同步需升级设备授权</span>
                      </span>
                      <AppleButton
                        variant="tinted"
                        size="sm"
                        data-testid="urbandraw-upgrade-chat-sync-btn"
                        disabled={!baseline || settingsSaving || urbanDrawLoggingIn || urbanDrawDisconnecting}
                        onClick={() => void handleUrbanDrawOneClickLogin()}
                      >
                        <RefreshCw className="h-3 w-3" />
                        <span>重新授权开启云同步</span>
                      </AppleButton>
                    </div>
                  ) : (
                    <div
                      data-testid="urbandraw-chat-sync-status"
                      className="flex flex-wrap items-center justify-between gap-2 rounded-[9px] border border-[var(--separator)] bg-[var(--surface-secondary)]/65 px-3 py-1.5 text-[11.5px] text-[var(--label-secondary)]"
                    >
                      <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                        <CheckCircle2
                          className="h-3.5 w-3.5 shrink-0"
                          style={{
                            color: urbanDrawWallet.chat_storage_readonly
                              ? "var(--status-warn)"
                              : "var(--status-ok)",
                          }}
                        />
                        <span>
                          {urbanDrawWallet.chat_storage_readonly === true
                            ? "云同步当前为只读模式"
                            : "云同步已开启（180天对话 / 30天预览）"}
                        </span>
                        {chatSyncNotice && (
                          <span
                            role="status"
                            data-testid="urbandraw-chat-sync-notice"
                            className="text-[11px] text-[var(--label-tertiary)]"
                          >
                            · {chatSyncNotice}
                          </span>
                        )}
                      </div>
                      <AppleButton
                        variant="bordered"
                        size="sm"
                        data-testid="urbandraw-sync-now-btn"
                        disabled={chatSyncPulling || urbanDrawWalletLoading || urbanDrawDisconnecting}
                        onClick={() => void handleManualChatSyncPull()}
                      >
                        {chatSyncPulling ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <RefreshCw className="h-3 w-3" />
                        )}
                        <span>{chatSyncPulling ? "同步中…" : "立即同步"}</span>
                      </AppleButton>
                    </div>
                  )
                )}

              {!settingsSaving && !urbanDrawLoggingIn && !urbanDrawDisconnecting && (
                urbanDrawWalletLoading ? <p role="status">正在核对账户与钱包…</p> :
                urbanDrawWallet?.connected && urbanDrawWallet.available && urbanDrawSession &&
                (urbanDrawWallet.auth_mode === "device" ? urbanDrawSession.connected :
                  urbanDrawWallet.auth_mode === "manual_key" && !urbanDrawSession.connected)
                  ? <UrbanDrawLedger wallet={urbanDrawWallet} />
                  : (!urbanDrawSession || urbanDrawSession.connected) &&
                    <p role="status">钱包暂不可用，请稍后重新打开设置。</p>
              )}
              </details>
              <HarnessLedgerSection projectId={activeProjectId} />
            </section>

    </>
  );
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="设置"
      onClick={() => setSettingsOpen(false)}
      onKeyDown={(e) => trapFocusOnKeyDown(e, asking ? confirmRef.current : settingsDialogRef.current)}
      className="ud-modal-backdrop fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4"
    >
      <div
        ref={settingsDialogRef}
        inert={asking}
        tabIndex={-1}
        onClick={(e) => e.stopPropagation()}
        className="ud-modal-panel flex max-h-[88vh] w-full max-w-[624px] flex-col overflow-hidden rounded-[var(--radius-sheet)] border border-[var(--separator)] bg-[var(--surface-paper)] outline-none"
      >
        {/* Sticky Modal Header */}
        <header className="flex shrink-0 items-center justify-between border-b border-[var(--separator)] bg-[var(--surface-paper)] px-6 pb-3.5 pt-5">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-[10px] bg-[var(--accent-tint)] text-[var(--accent)]">
              <Cpu className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-[16px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
                设置
              </h2>
              <p className="text-[12px] text-[var(--label-secondary)]">
                管理默认连接。画幅、质量与首尾帧在生成时设置。
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <kbd className="hidden rounded-md border border-[var(--separator)] bg-[var(--surface-secondary)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--label-secondary)] sm:inline-block">
              Esc
            </kbd>
            <button
              type="button"
              aria-label="关闭设置"
              onClick={() => setSettingsOpen(false)}
              className="rounded-lg p-1.5 text-[var(--label-secondary)] hover:bg-[var(--surface-secondary)] hover:text-[var(--label-primary)]"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </header>

        <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-6 py-4">
            <form id="ud-model-settings" onSubmit={handleSaveSettings}>
              <fieldset disabled={!baseline || settingsSaving || urbanDrawLoggingIn} className="min-w-0 space-y-3">
                {baseline ? (
                  <section data-testid="settings-models" aria-label="默认模型与连接"
                    className="apple-inset-group divide-y divide-[var(--separator)] px-3.5">
                    {models.map(row => (
                      <div key={row.key} className="flex items-center gap-3 py-3">
                        <span className="shrink-0 text-[13px] font-semibold">{row.title}</span>
                        <div className="min-w-0 flex-1">
                          <p className="break-words text-[12.5px] text-[var(--label-primary)]">{row.service.replace(/UrbanDraw/g, "极研")} · {row.model}</p>
                          <p className="text-[11.5px] text-[var(--label-secondary)]">{row.status}</p>
                        </div>
                        <AppleButton type="button" size="sm" data-testid={"settings-change-" + row.key}
                          aria-expanded={editor === row.key}
                          aria-controls={row.key === "text" ? "settings-text-editor" : "settings-video-connection"}
                          aria-label={(editor === row.key ? "收起" : "修改") + row.title + "连接"}
                          onClick={() => setEditor(editor === row.key ? null : row.key)}>
                          {editor === row.key ? "收起" : row.key === "video" ? "修改共享连接" : "修改"}
                        </AppleButton>
                      </div>
                    ))}
                  </section>
                ) : <p role="status">{settingsFeedback || "正在读取设置…"}</p>}

            {/* Group 1: LLM Reasoning Engine */}
            <section id="settings-text-editor" hidden={editor !== "text"} className="apple-inset-group space-y-3 p-4">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-[13px] font-semibold text-[var(--label-primary)]">
                  <Bot className="h-4 w-4 text-[var(--accent)]" />
                  <span>对话与文本推演模型</span>
                </div>
                <AppleButton
                  data-testid="settings-test-text"
                  variant="tinted"
                  size="sm"
                  onClick={() => void testLlm()}
                  disabled={testingLlm}
                >
                  {testingLlm ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Zap className="h-3.5 w-3.5" />
                  )}
                  <span>测试连接</span>
                </AppleButton>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-[11.5px] font-medium text-[var(--label-secondary)]">
                    模型服务商
                  </label>
                  <select
                    data-testid="settings-llm-provider"
                    value={settingsForm.llm_provider || "deepseek"}
                    onChange={(e) => {
                      const nextProvider = e.target.value;
                      setSettingsForm((s) => {
                        if (nextProvider === "urbandraw") {
                          const canonical = canonicalizeTextModelId(s.llm_model);
                          const keepTier = urbanDrawTextModelOptions.some(
                            (o) => o.id === canonical
                          );
                          return {
                            ...s,
                            llm_provider: "urbandraw",
                            llm_base_url: URBANDRAW_LLM_CHAT_URL,
                            llm_model: keepTier ? canonical : "deepseek-flash",
                          };
                        }
                        if (nextProvider === "ollama") {
                          return {
                            ...s,
                            llm_provider: nextProvider,
                            llm_base_url:
                              "http://127.0.0.1:11434/v1/chat/completions",
                            llm_model:
                              !s.llm_model ||
                              s.llm_model.startsWith("deepseek") ||
                              s.llm_model.startsWith("gemini-")
                                ? "qwen2.5:7b"
                                : s.llm_model,
                          };
                        }
                        if (nextProvider === "deepseek") {
                          return {
                            ...s,
                            llm_provider: nextProvider,
                            llm_base_url:
                              "https://api.deepseek.com/chat/completions",
                            llm_model:
                              !s.llm_model ||
                              s.llm_model.includes(":") ||
                              s.llm_model.startsWith("gemini-")
                                ? "deepseek-chat"
                                : s.llm_model,
                          };
                        }
                        if (nextProvider === "qwen") {
                          return {
                            ...s,
                            llm_provider: nextProvider,
                            llm_base_url:
                              "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
                            llm_model: "qwen-plus",
                          };
                        }
                        return { ...s, llm_provider: nextProvider };
                      });
                    }}
                    className="apple-field w-full"
                  >
                    <option value="urbandraw">极研云端（免配 Key · 官方多档）</option>
                    <option value="deepseek">DeepSeek 官方（自有 Key）</option>
                    <option value="openai">OpenAI 或兼容接口（自有 Key）</option>
                    <option value="qwen">通义千问 DashScope（自有 Key）</option>
                    <option value="ollama">本地 Ollama（离线）</option>
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-[11.5px] font-medium text-[var(--label-secondary)]">
                    {settingsForm.llm_provider === "urbandraw" ? "推演模型档位" : "模型名称"}
                  </label>
                  {settingsForm.llm_provider === "urbandraw" ? (
                    <select
                      data-testid="settings-llm-model"
                      value={
                        urbanDrawTextModelOptions.some(
                          (o) => o.id === canonicalizeTextModelId(settingsForm.llm_model)
                        )
                          ? canonicalizeTextModelId(settingsForm.llm_model)
                          : "deepseek-flash"
                      }
                      onChange={(e) =>
                        setSettingsForm((s) => ({
                          ...s,
                          llm_model: e.target.value,
                        }))
                      }
                      className="apple-field w-full"
                    >
                      {urbanDrawTextModelOptions.map((opt) => (
                        <option key={opt.id} value={opt.id}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <>
                      <input
                        type="text"
                        data-testid="settings-llm-model"
                        list={settingsForm.llm_provider === "deepseek" ? "deepseek-direct-models" : undefined}
                        value={settingsForm.llm_model || ""}
                        onChange={(e) =>
                          setSettingsForm((s) => ({
                            ...s,
                            llm_model: e.target.value,
                          }))
                        }
                        placeholder={
                          settingsForm.llm_provider === "deepseek"
                            ? "deepseek-flash / deepseek-chat"
                            : "deepseek-chat"
                        }
                        className="apple-field w-full"
                      />
                      {settingsForm.llm_provider === "deepseek" && (
                        <datalist id="deepseek-direct-models">
                          <option value="deepseek-flash">DeepSeek Flash（支持关闭 / Low / High / Max 4 档思考）</option>
                          <option value="deepseek-chat">DeepSeek Chat</option>
                          <option value="deepseek-reasoner">DeepSeek Reasoner</option>
                        </datalist>
                      )}
                    </>
                  )}
                </div>
              </div>

              {settingsForm.llm_provider === "urbandraw" ? (
                <div
                  className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border px-3 py-2 text-[11.5px]"
                  style={
                    effectiveUrbanDrawConnected
                      ? {
                          background: "var(--status-ok-tint)",
                          borderColor: "rgba(36, 138, 61, 0.22)",
                          color: "var(--status-ok)",
                        }
                      : {
                          background: "var(--surface-secondary)",
                          borderColor: "var(--separator)",
                          color: "var(--label-secondary)",
                        }
                  }
                >
                  <div className="flex items-center gap-1.5">
                    {effectiveUrbanDrawConnected ? (
                      <>
                        <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                        <span>
                          已免密钥接通极研文本推演 ·{" "}
                          {
                            (
                              urbanDrawTextModelOptions.find(
                                (o) => o.id === canonicalizeTextModelId(settingsForm.llm_model)
                              ) || urbanDrawTextModelOptions[0]
                            ).priceHint
                          }
                        </span>
                      </>
                    ) : (
                      <span>请先在「账户与余额」中点击「一键登录极研」完成免密钥授权，即可直接调用极研云端文本模型。</span>
                    )}
                  </div>
                </div>
              ) : (
                <>
                  <div>
                    <label className="mb-1 block text-[11.5px] font-medium text-[var(--label-secondary)]">
                      接口地址
                    </label>
                    <input
                      type="text"
                      value={settingsForm.llm_base_url || ""}
                      onChange={(e) =>
                        setSettingsForm((s) => ({
                          ...s,
                          llm_base_url: e.target.value,
                        }))
                      }
                      placeholder="https://api.deepseek.com/chat/completions"
                      className="apple-field w-full font-mono text-[12px]"
                    />
                  </div>

                  {settingsForm.llm_provider !== "ollama" && (
                    <div>
                      <div className="mb-1 flex items-center justify-between gap-2">
                        <label className="block text-[11.5px] font-medium text-[var(--label-secondary)]">
                          自有 API 密钥
                          {settingsForm.llm_api_key_masked && (
                            <span
                              className="ml-1.5 font-normal"
                              style={{ color: "var(--status-ok)" }}
                            >
                              已保存
                            </span>
                          )}
                        </label>
                        <a
                          href="https://platform.deepseek.com/api_keys"
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--accent)] hover:underline"
                        >
                          <span>获取密钥</span>
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      </div>
                      <input
                        type="password"
                        value={settingsForm.llm_api_key || ""}
                        onChange={(e) =>
                          setSettingsForm((s) => ({
                            ...s,
                            llm_api_key: e.target.value,
                          }))
                        }
                        placeholder="输入自有密钥以更新，留空保持当前配置"
                        className="apple-field w-full"
                      />
                    </div>
                  )}
                </>
              )}
            </section>

            {/* Group 2: AI Image Generation Engine */}
            <section id="settings-video-connection" hidden={editor !== "image" && editor !== "video"} className="apple-inset-group space-y-3 p-4">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-[13px] font-semibold text-[var(--label-primary)]">
                  <Sparkles className="h-4 w-4 text-[var(--accent)]" />
                  <span>{editor === "video" ? "视频与云端生图共用连接" : "图片生成服务"}</span>
                </div>
                {editor !== "video" && <AppleButton
                  variant="tinted"
                  size="sm"
                  data-testid="test-image-conn-btn"
                  onClick={handleTestImageConnection}
                  disabled={imageTesting}
                >
                  {imageTesting ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Zap className="h-3.5 w-3.5" />
                  )}
                  <span>测试连接</span>
                </AppleButton>}
              </div>

              {editor === "video" ? (
                <p className="text-[12px] text-[var(--label-secondary)]">
                  视频使用 Omni 1.2 Flash。修改此处也会影响云端生图；图片连接测试不能验证视频权限。
                </p>
              ) : <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-[11.5px] font-medium text-[var(--label-secondary)]">
                    生图引擎
                  </label>
                  <select
                    data-testid="settings-image-provider"
                    value={
                      !settingsForm.image_provider ||
                      settingsForm.image_provider === "offline"
                        ? "auto"
                        : settingsForm.image_provider
                    }
                    onChange={(e) =>
                      setSettingsForm((s) => ({
                        ...s,
                        image_provider: e.target.value,
                      }))
                    }
                    className="apple-field w-full"
                  >
                    <option value="auto">自动选择（优先云端生图）</option>
                    <option value="gemini">云端生图（极研 / Google）</option>
                    <option value="sd_webui">本地 Stable Diffusion WebUI</option>
                  </select>
                </div>

                {(settingsForm.image_provider === "auto" ||
                  settingsForm.image_provider === "gemini" ||
                  !settingsForm.image_provider) && (
                  <div>
                    <label className="mb-1 block text-[11.5px] font-medium text-[var(--label-secondary)]">
                      默认画质模型
                    </label>
                    <select
                      data-testid="settings-gemini-model"
                      value={
                        settingsForm.gemini_image_model ||
                        "gemini-nano-banana-3"
                      }
                      onChange={(e) =>
                        setSettingsForm((s) => ({
                          ...s,
                          gemini_image_model: e.target.value,
                        }))
                      }
                      className="apple-field w-full"
                    >
                      <option value="gemini-nano-banana-3">
                        Nano Banana 3（1K–8K / 蒙版 / 拆层）
                      </option>
                      <option value="gemini-3.1-flash-lite-image">
                        Nano Banana 2 Lite（极速 1K 草图）
                      </option>
                    </select>
                  </div>
                )}
              </div>}

              {(editor === "video" || settingsForm.image_provider === "auto" ||
                settingsForm.image_provider === "gemini" ||
                !settingsForm.image_provider) && (
                <>
                  {editor !== "video" && effectiveUrbanDrawConnected && isUrbanDrawPresetActive && (
                    <div
                      data-testid="urbandraw-image-ready-pill"
                      className="flex items-center gap-1.5 rounded-[10px] border px-3 py-2 text-[11.5px] font-medium"
                      style={{
                        background: "var(--status-ok-tint)",
                        borderColor: "rgba(36, 138, 61, 0.22)",
                        color: "var(--status-ok)",
                      }}
                    >
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                      <span>
                        已由极研云端账号免密钥接通（draw.239020.xyz），无需填写或粘贴任何生图密钥。
                      </span>
                    </div>
                  )}

                  {/* Collapse manual Google BYOK / custom URL cleanly whenever UrbanDraw is connected */}
                  <details
                    open={
                      !effectiveUrbanDrawConnected ||
                      !isUrbanDrawPresetActive ||
                      Boolean(settingsForm.gemini_api_key) ||
                      geminiNeedsNewKeyForHost
                    }
                    className="rounded-[10px] border border-[var(--separator)] bg-[var(--surface-secondary)]/35 px-3 py-2.5 text-[11.5px]"
                  >
                    <summary className="cursor-pointer select-none font-medium text-[var(--label-primary)]">
                      {effectiveUrbanDrawConnected && isUrbanDrawPresetActive
                        ? "改用自有 Google AI Studio 密钥（高级覆盖 · 默认无需填写）"
                        : "使用自有 Google AI Studio 密钥或自定义接口"}
                    </summary>

                    <div className="mt-3 space-y-3">
                      <div>
                        <div className="mb-1 flex flex-wrap items-center justify-between gap-1">
                          <label className="block text-[11.5px] font-medium text-[var(--label-secondary)]">
                            自有 Google AI Studio 密钥（直连 Google 时填写）
                            {settingsForm.gemini_api_key_masked && (
                              <span
                                className="ml-1.5 font-normal"
                                style={{ color: "var(--status-ok)" }}
                              >
                                已保存
                              </span>
                            )}
                          </label>
                          <a
                            href="https://aistudio.google.com/apikey"
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--accent)] hover:underline"
                          >
                            <span>Google AI Studio</span>
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        </div>
                        <input
                          type="password"
                          data-testid="settings-gemini-key"
                          value={settingsForm.gemini_api_key || ""}
                          onChange={(e) =>
                            setSettingsForm((s) => ({
                              ...s,
                              gemini_api_key: e.target.value,
                            }))
                          }
                          placeholder="粘贴自有 AIzaSy... 密钥（使用极研免密钥账号时留空即可）"
                          className="apple-field w-full"
                        />
                      </div>

                      <div className="space-y-1.5">
                        <div className="flex flex-wrap items-center justify-between gap-1.5">
                          <label className="block text-[11.5px] font-medium text-[var(--label-secondary)]">
                            生图接口地址
                          </label>

                          <div className="flex flex-wrap items-center gap-1.5">
                            <button
                              type="button"
                              data-testid="preset-urbandraw-url-btn"
                              onClick={() => {
                                setSettingsForm((s) => ({
                                  ...s,
                                  image_provider:
                                    s.image_provider === "offline"
                                      ? "auto"
                                      : s.image_provider,
                                  gemini_base_url: URBANDRAW_CLOUD_URL,
                                }));
                                setImageTestFeedback(null);
                              }}
                              className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors ${
                                isUrbanDrawPresetActive
                                  ? "border-[var(--accent)] bg-[var(--accent-tint)] text-[var(--accent)]"
                                  : "border-[var(--separator-opaque)] bg-white text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]"
                              }`}
                              title="切换回极研免密钥云端地址"
                            >
                              {isUrbanDrawPresetActive ? (
                                <Check className="h-3 w-3" />
                              ) : (
                                <Sparkles className="h-3 w-3 text-[var(--accent)]" />
                              )}
                              <span>极研云端</span>
                            </button>

                            <button
                              type="button"
                              data-testid="preset-google-url-btn"
                              onClick={() => {
                                setSettingsForm((s) => ({
                                  ...s,
                                  gemini_base_url: OFFICIAL_GOOGLE_GEMINI_URL,
                                }));
                                setImageTestFeedback(null);
                              }}
                              className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium transition-colors ${
                                isGoogleDefaultActive
                                  ? "border-[var(--label-primary)] bg-[var(--label-primary)] text-white"
                                  : "border-[var(--separator-opaque)] bg-white text-[var(--label-secondary)] hover:bg-[var(--surface-secondary)]"
                              }`}
                              title="直连 Google 官方 API（需填自有 AIzaSy 密钥）"
                            >
                              <RotateCcw className="h-2.5 w-2.5" />
                              <span>Google 官方直连</span>
                            </button>
                          </div>
                        </div>

                        <input
                          type="text"
                          data-testid="settings-gemini-base-url"
                          value={settingsForm.gemini_base_url ?? ""}
                          onChange={(e) => {
                            setSettingsForm((s) => ({
                              ...s,
                              gemini_base_url: e.target.value,
                            }));
                            setImageTestFeedback(null);
                          }}
                          placeholder={OFFICIAL_GOOGLE_GEMINI_URL}
                          className="apple-field w-full font-mono text-[12px]"
                        />
                        {geminiNeedsNewKeyForHost && (
                          <div
                            data-testid="gemini-host-change-warning"
                            className="rounded-[8px] border px-2.5 py-2 text-[11.5px] leading-[1.5]"
                            style={{
                              background: "var(--status-warn-tint)",
                              borderColor: "rgba(178, 80, 0, 0.22)",
                              color: "var(--status-warn)",
                            }}
                          >
                            接口地址已更换。请输入新站点的密钥后再测试；若留空保存，将清除原站点密钥。
                          </div>
                        )}
                      </div>
                    </div>
                  </details>
                </>
              )}

              {/* Connection Test Feedback */}
              {editor !== "video" && imageTestFeedback && (
                <div
                  data-testid="image-test-feedback"
                  className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border px-3 py-2 text-[12px]"
                  style={
                    imageTestFeedback.ok
                      ? {
                          background: "var(--status-ok-tint)",
                          borderColor: "rgba(36, 138, 61, 0.22)",
                          color: "var(--status-ok)",
                        }
                      : {
                          background: "var(--status-warn-tint)",
                          borderColor: "rgba(178, 80, 0, 0.22)",
                          color: "var(--status-warn)",
                        }
                  }
                >
                  <div className="flex min-w-0 flex-1 items-center gap-1.5 font-medium">
                    {imageTestFeedback.ok ? (
                      <CheckCircle2 className="h-4 w-4 shrink-0" />
                    ) : (
                      <AlertCircle className="h-4 w-4 shrink-0" />
                    )}
                    <span className="break-words">
                      {imageTestFeedback.message}
                    </span>
                  </div>

                  {typeof imageTestFeedback.latencyMs === "number" && (
                    <div className="flex shrink-0 items-center gap-1.5">
                      {typeof imageTestFeedback.latencyMs === "number" &&
                        imageTestFeedback.latencyMs > 0 && (
                          <span className="apple-badge-neutral ud-tabular bg-white text-[var(--label-primary)]">
                            <Zap className="h-3 w-3 text-[var(--accent)]" />
                            <span>{imageTestFeedback.latencyMs} ms</span>
                          </span>
                        )}
                    </div>
                  )}
                </div>
              )}

              <details hidden={editor === "video"} className="pt-0.5 text-[11.5px] text-[var(--label-secondary)]">
                <summary className="cursor-pointer select-none font-medium text-[var(--label-primary)]">
                  本地 Stable Diffusion WebUI 端口（可选）
                </summary>
                <div className="mt-2">
                  <input
                    type="text"
                    aria-label="本地 Stable Diffusion WebUI 地址"
                    value={settingsForm.sd_api_url || ""}
                    onChange={(e) =>
                      setSettingsForm((s) => ({
                        ...s,
                        sd_api_url: e.target.value,
                      }))
                    }
                    placeholder="http://127.0.0.1:7860"
                    className="apple-field w-full font-mono text-[12px]"
                  />
                </div>
              </details>
            </section>

            {/* Group 3: Streetview AK & Titleblock */}
            <details className="apple-inset-group space-y-3 p-3.5">
              <summary className={summary}>街景服务与图签署名</summary>
              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label className="block text-[11.5px] font-medium text-[var(--label-secondary)]">
                    百度街景服务端密钥（可选）
                    {settingsForm.baidu_ak_masked && (
                      <span
                        className="ml-1.5 font-normal"
                        style={{ color: "var(--status-ok)" }}
                      >
                        已保存
                      </span>
                    )}
                  </label>
                  <a
                    href="https://lbsyun.baidu.com/apiconsole/key"
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--accent)] hover:underline"
                  >
                    <span>申请密钥</span>
                    <ExternalLink className="h-3 w-3" />
                  </a>
                </div>
                <input
                  type="password"
                  value={settingsForm.baidu_ak || ""}
                  onChange={(e) =>
                    setSettingsForm((s) => ({ ...s, baidu_ak: e.target.value }))
                  }
                  placeholder="用于在线抓取街景照片，无密钥可使用本地照片目录"
                  className="apple-field w-full"
                />
              </div>

              <div className="space-y-2 border-t border-[var(--separator)] pt-3">
                <div className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--label-primary)]">
                  <GraduationCap className="h-4 w-4 text-[var(--accent)]" />
                  <span>成果图签署名</span>
                </div>
                <p className="text-[11.5px] text-[var(--label-secondary)]">
                  导出 A3 图册和 Word 说明书时自动印制在图签与封面。
                </p>
                <div className="grid grid-cols-2 gap-2">
                  <input
                    type="text"
                    value={settingsForm.student_name || ""}
                    onChange={(e) =>
                      setSettingsForm((s) => ({
                        ...s,
                        student_name: e.target.value,
                      }))
                    }
                    placeholder="姓名"
                    className="apple-field"
                  />
                  <input
                    type="text"
                    value={settingsForm.student_id || ""}
                    onChange={(e) =>
                      setSettingsForm((s) => ({
                        ...s,
                        student_id: e.target.value,
                      }))
                    }
                    placeholder="学号或组号"
                    className="apple-field"
                  />
                  <input
                    type="text"
                    value={settingsForm.student_school || ""}
                    onChange={(e) =>
                      setSettingsForm((s) => ({
                        ...s,
                        student_school: e.target.value,
                      }))
                    }
                    placeholder="院校院系"
                    className="apple-field"
                  />
                  <input
                    type="text"
                    value={settingsForm.course_name || ""}
                    onChange={(e) =>
                      setSettingsForm((s) => ({
                        ...s,
                        course_name: e.target.value,
                      }))
                    }
                    placeholder="课程名称"
                    className="apple-field"
                  />
                </div>
              </div>
            </details>
              </fieldset>
            </form>
            {utilities}
          </div>

          {/* Sticky Footer */}
          <footer className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-t border-[var(--separator)] bg-[var(--surface-canvas)] px-6 py-3.5">
            <div className="min-w-0 flex-1">
              {settingsFeedback ? (
                <div
                  role={settingsFeedback.startsWith("保存失败") ? "alert" : "status"}
                  title={settingsFeedback}
                  className="line-clamp-2 rounded-[8px] border px-2.5 py-1.5 text-[11.5px] font-medium"
                  style={
                    settingsFeedback.startsWith("保存失败") ||
                    settingsFeedback.startsWith("连接测试失败")
                      ? {
                          background: "var(--status-err-tint)",
                          borderColor: "rgba(215, 0, 21, 0.22)",
                          color: "var(--status-err)",
                        }
                      : {
                          background: "var(--accent-tint)",
                          borderColor: "rgba(0, 113, 227, 0.2)",
                          color: "var(--accent)",
                        }
                  }
                >
                  {settingsFeedback}
                </div>
              ) : (
                <div className="truncate text-[11.5px] text-[var(--label-secondary)]">
                  {dirty ? "有未保存的修改" : "模型与图签配置保存在本机"}
                </div>
              )}
            </div>

            <div className="flex shrink-0 items-center gap-2">
              <AppleButton
                variant="bordered"
                onClick={() => setSettingsOpen(false)}
              >
                关闭
              </AppleButton>
              <AppleButton
                type="submit"
                form="ud-model-settings"
                variant="prominent"
                data-testid="settings-save-btn"
                disabled={settingsSaving || urbanDrawLoggingIn || !dirty}
              >
                {settingsSaving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                <span>保存配置</span>
              </AppleButton>
            </div>
          </footer>
        </div>
      </div>
      {asking && (
        <div className="absolute inset-0 flex items-center justify-center bg-black/25 p-4">
          <div onKeyDown={event => {
              if (event.key === "Escape") {
                event.preventDefault();
                event.stopPropagation();
                continueEditing();
              }
            }}
            role="alertdialog" aria-modal="true" aria-labelledby="settings-question"
            ref={confirmRef} onClick={event => event.stopPropagation()}
            className="w-full max-w-[410px] space-y-4 rounded-[16px] bg-[var(--surface-paper)] p-5 shadow-xl">
            <div className="flex items-center justify-between gap-3">
              <h3 id="settings-question" className="text-[15px] font-semibold">设置有未保存的修改，要保存吗？</h3>
              <button type="button" aria-label="关闭确认，继续编辑" disabled={settingsSaving} onClick={continueEditing}>
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex flex-wrap justify-end gap-2">
              <AppleButton data-testid="settings-continue" autoFocus disabled={settingsSaving} onClick={continueEditing}>
                继续编辑
              </AppleButton>
              <AppleButton data-testid="settings-discard" variant="destructive" disabled={settingsSaving}
                onClick={() => { if (!saving.current) finishClose(); }}>
                {closeIntent === "window" ? "放弃并退出" : "放弃并关闭"}
              </AppleButton>
              <AppleButton data-testid="settings-save-close" variant="prominent" disabled={settingsSaving || urbanDrawLoggingIn}
                onClick={() => void handleSaveSettings()}>
                {settingsSaving ? "保存中…" : closeIntent === "window" ? "保存并退出" : "保存并关闭"}
              </AppleButton>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
