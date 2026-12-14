import React, { useEffect, useRef, useState } from "react";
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
import { AppleButton } from "../ui";
import {
  apiGet,
  apiPost,
  apiPut,
  deleteUrbanDrawSession,
} from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import {
extractUrlOrigin,trapFocusOnKeyDown
} from "../../utils/metrics";
import type {
  SystemSettingsPayload
} from "../../types/api";
import type {
  UdHotUpdateCheckResult,
  UdUrbanDrawAccount,
} from "../../vite-env";
import { requestUpdateRestart, updateMonitor, useUpdateState } from "../../store/updateState";
const OFFICIAL_GOOGLE_GEMINI_URL = "https://generativelanguage.googleapis.com";
const URBANDRAW_CLOUD_URL = "https://draw.239020.xyz";
const URBANDRAW_WEB_URL = "https://draw.jiyan.ink";
const URBANDRAW_LLM_CHAT_URL = "https://draw.239020.xyz/v1/chat/completions";

const URBANDRAW_TEXT_MODEL_OPTIONS: ReadonlyArray<{
  id: string;
  label: string;
  priceHint: string;
}> = [
  {
    id: "deepseek-flash",
    label: "DeepSeek Flash · 推荐主力（约 ¥0.03/次）",
    priceHint: "¥2.40 / ¥9.60 每百万 Token（缓存命中 ¥0.048）",
  },
  {
    id: "gemini-4-hydrogen",
    label: "Gemini 4 Hydrogen · 轻量高速推理（约 ¥0.17/次）",
    priceHint: "¥13.05 / ¥65.25 每百万 Token（含思考）",
  },
  {
    id: "gemini-4-neon",
    label: "Gemini 4 Neon · 均衡深度推演（约 ¥0.34/次）",
    priceHint: "¥26.10 / ¥130.50 每百万 Token（含思考）",
  },
  {
    id: "gemini-4-carbon",
    label: "Gemini 4 Carbon · 顶级旗舰推演（约 ¥0.45/次）",
    priceHint: "¥34.80 / ¥174.00 每百万 Token（含思考）",
  },
];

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
export function SettingsSheet() {
  const {
    settingsOpen,
    setSettingsOpen,
    enginesHud,
    refreshSystemHud,
    urbanDrawSession,
    urbanDrawWallet,
    refreshUrbanDrawState,
    openUrbanDrawRecharge,
  } = useStudioStore();
  const settingsDialogRef = useRef<HTMLDivElement | null>(null);
  const settingsOpenerRef = useRef<HTMLElement | null>(null);
  const prevSettingsOpenRef = useRef(false);
  const [settingsForm, setSettingsForm] = useState<SystemSettingsPayload>({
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
  });
  const [settingsSaving, setSettingsSaving] = useState(false);
  const [testingLlm, setTestingLlm] = useState(false);
  const [unlockFps, setUnlockFps] = useState(false);
  const [deviceFeedback, setDeviceFeedback] = useState("");
  const update = useUpdateState();
  const [hotFeedUrl, setHotFeedUrl] = useState("");
  const [hotChecking, setHotChecking] = useState(false);
  const [hotInstalling, setHotInstalling] = useState(false);
  const [manualProgress, setHotProgress] = useState<number | null>(null);
  const downloading = update.notice?.phase === "downloading";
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
        setHotFeedback(`发现新版本 ${res.latestVersion}，内核需升级，请下载完整安装包`);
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
    setTestingLlm(true);
    try {
      const response = await apiPost<{ message: string }>("/api/v1/system/settings/test-llm", {
        model: settingsForm.llm_model, base_url: settingsForm.llm_base_url, api_key: settingsForm.llm_api_key,
      });
      setSettingsFeedback(response.message);
    } catch (cause) {
      setSettingsFeedback("连接测试失败：" + String(cause));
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
    balanceYuan?: string;
    model?: string;
  } | null>(null);
  const [urbanDrawAccount, setUrbanDrawAccount] = useState<UdUrbanDrawAccount | null>(null);
  const [urbanDrawLoggingIn, setUrbanDrawLoggingIn] = useState(false);
  const [urbanDrawDisconnecting, setUrbanDrawDisconnecting] = useState(false);
  const [urbanDrawFeedback, setUrbanDrawFeedback] = useState<{
    tone: "ok" | "warn" | "err" | "info";
    text: string;
  } | null>(null);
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
  useEffect(() => {
    if (!settingsOpen) return;
    setSettingsFeedback(null);
    setImageTestFeedback(null);
    setUrbanDrawFeedback(null);
    void refreshUrbanDrawState();
    void window.udDesktop?.getUrbanDrawAccount?.()
      .then((acct) => {
        if (acct) setUrbanDrawAccount(acct);
      })
      .catch(() => {});
    apiGet<SystemSettingsPayload>("/api/v1/system/settings")
      .then((res) => {
        if (res && typeof res === "object") {
          const loadedBaseUrl =
            res.gemini_base_url || OFFICIAL_GOOGLE_GEMINI_URL;
          const loadedLlmUrl =
            res.base_url || res.llm_base_url || "https://api.deepseek.com/chat/completions";
          const loadedLlmProvider = inferLlmProviderFromUrl(
            loadedLlmUrl,
            res.llm_provider
          );
          const loadedLlmModel =
            res.model ||
            res.llm_model ||
            (loadedLlmProvider === "urbandraw" ? "deepseek-flash" : "deepseek-chat");
          setSavedGeminiOrigin(extractUrlOrigin(loadedBaseUrl));
          setSettingsForm((prev) => ({
            ...prev,
            ...res,
            llm_provider: loadedLlmProvider,
            llm_model: loadedLlmModel,
            llm_base_url: loadedLlmUrl,
            llm_api_key: "",
            llm_api_key_masked:
              res.api_key_masked ?? res.llm_api_key_masked ?? "",
            image_provider: res.image_provider || prev.image_provider || "auto",
            gemini_api_key: "",
            gemini_api_key_masked: res.gemini_api_key_masked ?? "",
            has_gemini_key: Boolean(res.has_gemini_key),
            gemini_base_url: loadedBaseUrl,
            gemini_image_model:
              res.gemini_image_model || prev.gemini_image_model || "gemini-nano-banana-3",
            sd_api_url: res.sd_url || res.sd_api_url || prev.sd_api_url,
            baidu_ak: "",
            baidu_ak_masked: res.baidu_ak_masked ?? "",
          }));
        }
      })
      .catch(() => {
        // Keep defaults
      });
  }, [settingsOpen]);
  const normalizedGeminiUrl = normalizeUrlCompare(settingsForm.gemini_base_url);
  const isUrbanDrawPresetActive =
    normalizedGeminiUrl === normalizeUrlCompare(URBANDRAW_CLOUD_URL) ||
    normalizedGeminiUrl === "https://draw.jiyan.ink";
  const isGoogleDefaultActive =
    normalizedGeminiUrl === normalizeUrlCompare(OFFICIAL_GOOGLE_GEMINI_URL);
  const effectiveUrbanDrawConnected = Boolean(
    urbanDrawAccount?.connected || urbanDrawSession?.connected
  );
  const connectedEmailDisplay =
    urbanDrawWallet?.email_masked ||
    urbanDrawAccount?.email_masked ||
    urbanDrawSession?.email_masked ||
    urbanDrawAccount?.username ||
    urbanDrawSession?.username ||
    "已授权账号";
  const connectedDeviceDisplay =
    urbanDrawAccount?.device_name || urbanDrawSession?.device_name || "";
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
    if (urbanDrawLoggingIn) return;
    if (!window.udDesktop?.startUrbanDrawLogin) {
      setUrbanDrawFeedback({
        tone: "info",
        text: "一键浏览器授权仅在桌面端客户端可用；浏览器开发模式请在下方手动粘贴 ud_live_ 密钥。",
      });
      return;
    }

    setUrbanDrawLoggingIn(true);
    setUrbanDrawFeedback({
      tone: "info",
      text: "已在系统浏览器打开 UrbanDraw 授权页，请在浏览器中确认登录…",
    });

    try {
      const res = await window.udDesktop.startUrbanDrawLogin();
      if (res?.ok && res.account) {
        setUrbanDrawAccount(res.account);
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
        const nextLlmModel = URBANDRAW_TEXT_MODEL_OPTIONS.some(
          (o) => o.id === settingsForm.llm_model
        )
          ? settingsForm.llm_model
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
          await apiPut("/api/v1/system/settings", {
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
          setSavedGeminiOrigin(extractUrlOrigin(URBANDRAW_CLOUD_URL));
          await Promise.all([refreshSystemHud(), refreshUrbanDrawState()]);
          setUrbanDrawFeedback({
            tone: "ok",
            text: shouldAutoSwitchLlm
              ? "UrbanDraw 桌面端授权成功，已自动免密钥接通云端生图与文本规划推演（共用人民币余额）。"
              : "UrbanDraw 桌面端授权成功，已自动启用 draw.239020.xyz 云端生图接口。",
          });
        } else {
          await Promise.all([refreshSystemHud(), refreshUrbanDrawState()]);
          setUrbanDrawFeedback({
            tone: "ok",
            text: "UrbanDraw 授权成功。已预填 draw.239020.xyz（未覆盖您保存的自定义第三方密钥），如需切换请点击下方「保存配置」。",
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
          text: res?.error || "UrbanDraw 浏览器授权未完成，请重试。",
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
    setUrbanDrawDisconnecting(true);
    setUrbanDrawFeedback(null);
    try {
      const res = window.udDesktop?.disconnectUrbanDraw
        ? await window.udDesktop.disconnectUrbanDraw()
        : (await deleteUrbanDrawSession(), { ok: true, remoteRevoked: true as boolean, warning: undefined as string | undefined });
      setUrbanDrawAccount({
        connected: false,
        device_id: "",
        device_name: "",
        email_masked: "",
        username: "",
        expires_at: "",
        api_base_url: URBANDRAW_CLOUD_URL,
        web_base_url: "https://draw.jiyan.ink",
      });
      await Promise.all([refreshSystemHud(), refreshUrbanDrawState()]);
      if (res?.warning) {
        setUrbanDrawFeedback({ tone: "warn", text: res.warning });
      } else {
        setUrbanDrawFeedback({ tone: "info", text: "已断开 UrbanDraw 桌面端设备连接。" });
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
  const handleTestImageConnection = async () => {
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
      const rawBalance =
        res?.balance_yuan !== undefined &&
        res?.balance_yuan !== null &&
        String(res.balance_yuan).trim() !== ""
          ? String(res.balance_yuan).trim()
          : undefined;
      const rawLatency =
        typeof res?.latency_ms === "number" && res.latency_ms > 0
          ? Math.round(res.latency_ms)
          : undefined;

      setImageTestFeedback({
        ok: Boolean(res?.ok),
        message: String(
          res?.message || (res?.ok ? "生图接口连接正常" : "未能连通生图服务")
        ),
        latencyMs: rawLatency,
        balanceYuan: rawBalance,
        model: res?.model ? String(res.model) : undefined,
      });
    } catch (err: any) {
      setImageTestFeedback({
        ok: false,
        message: `测试失败：${err?.message || String(err)}`,
      });
    } finally {
      setImageTesting(false);
    }
  };

  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault();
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
      await Promise.all([refreshSystemHud(), refreshUrbanDrawState()]);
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
      setSettingsForm((prev) => ({
        ...prev,
        llm_api_key: "",
        gemini_api_key: "",
        baidu_ak: "",
        llm_api_key_masked:
          saved?.api_key_masked ?? prev.llm_api_key_masked ?? "",
        gemini_api_key_masked: saved?.gemini_api_key_masked ?? "",
        gemini_base_url: persistedGeminiUrl,
        has_gemini_key: Boolean(saved?.has_gemini_key),
        baidu_ak_masked: saved?.baidu_ak_masked ?? prev.baidu_ak_masked ?? "",
      }));
    } catch (err: any) {
      setSettingsFeedback(`保存失败：${err.message || String(err)}`);
    } finally {
      setSettingsSaving(false);
    }
  };
  if (!settingsOpen) return null;
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="模型与生图设置"
      onClick={() => setSettingsOpen(false)}
      onKeyDown={(e) => trapFocusOnKeyDown(e, settingsDialogRef.current)}
      className="ud-modal-backdrop fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4"
    >
      <div
        ref={settingsDialogRef}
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
                模型与生图设置
              </h2>
              <p className="text-[12px] text-[var(--label-secondary)]">
                一键登录 UrbanDraw 免配密钥直连云端生图与 4 档文本推演；空间计算与图纸导出可本地运行。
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

        <form
          onSubmit={handleSaveSettings}
          className="flex min-h-0 flex-1 flex-col overflow-hidden"
        >
          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-6 py-4">
            {/* Local Engines & Desktop Diagnostics */}
            <section className="space-y-2.5">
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
                <AppleButton
                  variant="bordered"
                  size="sm"
                  onClick={() => void testLlm()}
                  disabled={testingLlm}
                >
                  {testingLlm ? "正在测试…" : "测试对话模型"}
                </AppleButton>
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

              {window.udDesktop && (
                <div
                  data-testid="hot-update-section"
                  className="apple-inset-group space-y-2.5 p-3.5"
                >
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

                    {hotCheckResult?.status === "installer-required" && hotCheckResult.installerUrl && (
                      <AppleButton
                        variant="bordered"
                        size="sm"
                        onClick={() => void window.udDesktop?.openExternalUrl?.(hotCheckResult.installerUrl!)}
                      >
                        <ExternalLink className="h-3.5 w-3.5" />
                        <span>下载完整安装包</span>
                      </AppleButton>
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

                    {update.restartTarget && window.udDesktop.relaunchApp && (
                      <AppleButton
                        variant="prominent"
                        size="sm"
                        data-testid="relaunch-hot-update-btn"
                        disabled={hotChecking || hotInstalling || downloading}
                        onClick={() => void requestUpdateRestart()}
                      >
                        <span>重启应用</span>
                      </AppleButton>
                    )}
                  </div>

                  {downloading && <p role="status" className="text-[11.5px] text-[var(--label-secondary)]">
                    正在下载 v{update.notice?.latestVersion} · {hotProgress}%
                  </p>}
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
                      更新源地址（默认 GitHub Releases，可替换为校内网/镜像源）
                    </summary>
                    <input
                      type="url"
                      value={hotFeedUrl}
                      onChange={(e) => setHotFeedUrl(e.target.value)}
                      placeholder="https://github.com/Chain813/ultimate-design/releases/latest/download/hot-update-manifest.json"
                      className="apple-field mt-1.5 w-full font-mono text-[11px]"
                    />
                  </details>
                </div>
              )}
            </section>

            {/* Unified UrbanDraw Cloud Account Card (Keyless Image + Video + 4-Tier Text) */}
            <section
              data-testid="urbandraw-device-auth-card"
              className="apple-inset-group space-y-2.5 p-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5 text-[13px] font-semibold text-[var(--label-primary)]">
                    <Sparkles className="h-4 w-4 text-[var(--accent)]" />
                    <span>UrbanDraw 云端账号（免粘贴密钥 · 生图与文本推演共用余额）</span>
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
                      {urbanDrawWallet?.available && urbanDrawWallet.balance_yuan != null && (
                        <span className="rounded-full bg-[var(--surface-secondary)] px-2 py-0.5 text-[11px] font-medium text-[var(--label-primary)] ud-tabular">
                          余额 ¥{Number(urbanDrawWallet.balance_yuan).toFixed(2)}
                        </span>
                      )}
                    </div>
                  ) : (
                    <p className="mt-0.5 text-[11.5px] text-[var(--label-secondary)]">
                      一键浏览器授权即可免配 Key 使用云端生图、视频漫游与 4 档文本规划推演，纯人民币按真实 Token 结算。
                    </p>
                  )}
                </div>

                <div className="flex shrink-0 items-center gap-1.5">
                  {effectiveUrbanDrawConnected ? (
                    <>
                      <AppleButton
                        variant="tinted"
                        size="sm"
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
                      onClick={() => void handleUrbanDrawOneClickLogin()}
                    >
                      <LogIn className="h-3.5 w-3.5" />
                      <span>一键登录 UrbanDraw</span>
                    </AppleButton>
                  )}
                </div>
              </div>

              {effectiveUrbanDrawConnected && !urbanDrawFeedback && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-[9px] bg-[var(--surface-secondary)]/65 px-3 py-1.5 text-[11.5px] text-[var(--label-secondary)]">
                  <span>已免密钥接通云端接口，下方选择模型即可直接使用，无需填写任何密钥。</span>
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
            </section>

            {/* Group 1: LLM Reasoning Engine */}
            <section className="apple-inset-group space-y-3 p-4">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-[13px] font-semibold text-[var(--label-primary)]">
                  <Bot className="h-4 w-4 text-[var(--accent)]" />
                  <span>对话与文本推演模型</span>
                </div>
                <AppleButton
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
                          const keepTier = URBANDRAW_TEXT_MODEL_OPTIONS.some(
                            (o) => o.id === s.llm_model
                          );
                          return {
                            ...s,
                            llm_provider: "urbandraw",
                            llm_base_url: URBANDRAW_LLM_CHAT_URL,
                            llm_model: keepTier ? s.llm_model : "deepseek-flash",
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
                              s.llm_model.startsWith("gemini-4")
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
                              s.llm_model.startsWith("gemini-4")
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
                    <option value="urbandraw">UrbanDraw 云端（免配 Key · 4 档可选）</option>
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
                        URBANDRAW_TEXT_MODEL_OPTIONS.some(
                          (o) => o.id === settingsForm.llm_model
                        )
                          ? settingsForm.llm_model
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
                      {URBANDRAW_TEXT_MODEL_OPTIONS.map((opt) => (
                        <option key={opt.id} value={opt.id}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      type="text"
                      data-testid="settings-llm-model"
                      value={settingsForm.llm_model || ""}
                      onChange={(e) =>
                        setSettingsForm((s) => ({
                          ...s,
                          llm_model: e.target.value,
                        }))
                      }
                      placeholder="deepseek-chat"
                      className="apple-field w-full"
                    />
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
                          已免密钥接通 UrbanDraw 文本推演 ·{" "}
                          {
                            (
                              URBANDRAW_TEXT_MODEL_OPTIONS.find(
                                (o) => o.id === settingsForm.llm_model
                              ) || URBANDRAW_TEXT_MODEL_OPTIONS[0]
                            ).priceHint
                          }
                        </span>
                      </>
                    ) : (
                      <span>请先在上方点击「一键登录 UrbanDraw」完成免密钥授权，即可直接调用 4 档文本模型。</span>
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
                              已保存 {settingsForm.llm_api_key_masked}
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
            <section className="apple-inset-group space-y-3 p-4">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-[13px] font-semibold text-[var(--label-primary)]">
                  <Sparkles className="h-4 w-4 text-[var(--accent)]" />
                  <span>AI 效果图生图与视频接口</span>
                </div>
                <AppleButton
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
                </AppleButton>
              </div>

              <div className="grid grid-cols-2 gap-3">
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
                    <option value="gemini">云端生图（UrbanDraw / Google）</option>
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
              </div>

              {(settingsForm.image_provider === "auto" ||
                settingsForm.image_provider === "gemini" ||
                !settingsForm.image_provider) && (
                <>
                  {effectiveUrbanDrawConnected && isUrbanDrawPresetActive && (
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
                        已由 UrbanDraw 云端账号免密钥接通（draw.239020.xyz），无需填写或粘贴任何生图密钥。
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
                                已保存 {settingsForm.gemini_api_key_masked}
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
                          placeholder="粘贴自有 AIzaSy... 密钥（使用 UrbanDraw 免密钥账号时留空即可）"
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
                              title="切换回 UrbanDraw 免密钥云端地址"
                            >
                              {isUrbanDrawPresetActive ? (
                                <Check className="h-3 w-3" />
                              ) : (
                                <Sparkles className="h-3 w-3 text-[var(--accent)]" />
                              )}
                              <span>UrbanDraw 云端</span>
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
              {imageTestFeedback && (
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

                  {(typeof imageTestFeedback.latencyMs === "number" ||
                    Boolean(imageTestFeedback.balanceYuan)) && (
                    <div className="flex shrink-0 items-center gap-1.5">
                      {imageTestFeedback.balanceYuan && (
                        <span className="apple-badge-neutral ud-tabular bg-white text-[var(--label-primary)]">
                          <Wallet className="h-3 w-3" />
                          <span>余额 ¥{imageTestFeedback.balanceYuan}</span>
                        </span>
                      )}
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

              <details className="pt-0.5 text-[11.5px] text-[var(--label-secondary)]">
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
            <section className="apple-inset-group space-y-3 p-4">
              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label className="block text-[11.5px] font-medium text-[var(--label-secondary)]">
                    百度街景服务端密钥（可选）
                    {settingsForm.baidu_ak_masked && (
                      <span
                        className="ml-1.5 font-normal"
                        style={{ color: "var(--status-ok)" }}
                      >
                        已保存 {settingsForm.baidu_ak_masked}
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
            </section>
          </div>

          {/* Sticky Footer */}
          <footer className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-t border-[var(--separator)] bg-[var(--surface-canvas)] px-6 py-3.5">
            <div className="min-w-0 flex-1">
              {settingsFeedback ? (
                <div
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
                  配置保存在 ~/.ultimatedesign/config.json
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
                variant="prominent"
                data-testid="settings-save-btn"
                disabled={settingsSaving}
              >
                {settingsSaving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                <span>保存配置</span>
              </AppleButton>
            </div>
          </footer>
        </form>
      </div>
    </div>
  );
}
