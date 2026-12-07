import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  BookOpen,
  Bot,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Compass,
  Cpu,
  Database,
  ExternalLink,
  FolderOpen,
  FolderPlus,
  Layers,
  Loader2,
  MapPin,
  MonitorUp,
  RotateCcw,
  Search,
  Send,
  Settings,
  ShieldCheck,
  Sparkles,
  Terminal,
  Trash2,
  Wallet,
  X,
  Zap,
} from "lucide-react";
import {
  apiDelete,
  apiGet,
  apiPost,
  apiPut,
  openDatavPopout,
  openInExplorer,
  streamSSE,
} from "../services/apiClient";
import { STAGE_MATRIX, useStudioStore } from "../store/useStudioStore";
import {
  extractUrlOrigin,
  isStageCodeCompleted,
  trapFocusOnKeyDown,
} from "../utils/metrics";
import type {
  BackgroundJob,
  CopilotCitation,
  CopilotMessage,
  StudioRoute,
  SystemSettingsPayload,
} from "../types/api";

export interface AppShellProps {
  children: React.ReactNode;
  stageSwitcherOpen?: boolean;
  onStageSwitcherOpenChange?: (open: boolean) => void;
}

const OFFICIAL_GOOGLE_GEMINI_URL = "https://generativelanguage.googleapis.com";
const URBANDRAW_CLOUD_URL = "https://draw.239020.xyz";

const MAIN_NAV_ITEMS: Array<{
  route: StudioRoute;
  label: string;
  compactLabel: string;
  shortBadge: string;
}> = [
  { route: "home", label: "首页指挥中枢", compactLabel: "首页", shortBadge: "HUB" },
  { route: "wb1", label: "工作台 01 · 空间诊断", compactLabel: "WB1 诊断", shortBadge: "00-05" },
  { route: "wb2", label: "工作台 02 · 博弈与AIGC", compactLabel: "WB2 博弈", shortBadge: "06-08·15" },
  { route: "wb3", label: "工作台 03 · 图则交付", compactLabel: "WB3 交付", shortBadge: "09·11-16" },
];

const QUICK_COPILOT_PROMPTS = [
  "解读当前锁定靶向地块的空间短板与控规刚性边界",
  "检索《城市居住区规划设计标准》GB50180日照与绿地率强制条文",
  "生成政企民三方利益平衡的微更新容积率奖励建议",
  "核查当前方案是否满足历史风貌保护街区高度与退界要求",
];

function normalizeUrlCompare(url?: string | null): string {
  return String(url || "")
    .trim()
    .replace(/\/+$/, "")
    .toLowerCase();
}

export const AppShell: React.FC<AppShellProps> = ({
  children,
  stageSwitcherOpen,
  onStageSwitcherOpenChange,
}) => {
  const {
    activeRoute,
    activeStageCode,
    activeProjectId,
    projects,
    enginesHud,
    fusedPlots,
    lockedTargetPlot,
    stageBus,
    jobs,
    copilotOpen,
    settingsOpen,
    setActiveRoute,
    navigateToStage,
    setCopilotOpen,
    setSettingsOpen,
    refreshSystemHud,
    switchProject,
    createProject,
    openIntro,
    refreshJobs,
  } = useStudioStore();

  // Dropdown states (supports controlled stageSwitcherOpen from App.tsx or local state)
  const [internalStageMenuOpen, setInternalStageMenuOpen] = useState(false);
  const stageMenuOpen =
    typeof stageSwitcherOpen === "boolean"
      ? stageSwitcherOpen
      : internalStageMenuOpen;

  const setStageMenuOpen = useCallback(
    (next: boolean | ((prev: boolean) => boolean)) => {
      const resolved =
        typeof next === "function" ? next(stageMenuOpen) : next;
      setInternalStageMenuOpen(resolved);
      onStageSwitcherOpenChange?.(resolved);
    },
    [stageMenuOpen, onStageSwitcherOpenChange]
  );

  const [stageSearchQuery, setStageSearchQuery] = useState("");
  const [stageHighlightIndex, setStageHighlightIndex] = useState(0);
  const stageSearchInputRef = useRef<HTMLInputElement | null>(null);
  const stageMenuContainerRef = useRef<HTMLDivElement | null>(null);
  const projectMenuContainerRef = useRef<HTMLDivElement | null>(null);
  const jobTrayContainerRef = useRef<HTMLDivElement | null>(null);
  const jobTrayHeaderBtnRef = useRef<HTMLButtonElement | null>(null);
  const settingsDialogRef = useRef<HTMLDivElement | null>(null);
  const settingsOpenerRef = useRef<HTMLElement | null>(null);
  const prevSettingsOpenRef = useRef(false);

  const [projectMenuOpen, setProjectMenuOpen] = useState(false);
  const [creatingProject, setCreatingProject] = useState(false);
  const [newProjectName, setNewProjectName] = useState("");
  const [newProjectCity, setNewProjectCity] = useState("南京市");
  const [newProjectPresetId, setNewProjectPresetId] = useState<string>("nanjing_laomendong");
  const [newProjectCloneDefault, setNewProjectCloneDefault] = useState<boolean>(false);
  const [studioPresets, setStudioPresets] = useState<
    Array<{
      id: string;
      city: string;
      name: string;
      bbox: [number, number, number, number];
      clone_default: boolean;
    }>
  >([]);

  // Copilot states
  const [messages, setMessages] = useState<CopilotMessage[]>([
    {
      id: "welcome-0",
      role: "assistant",
      content:
        "您好！我是 **UltimateDESIGN v7.1 全局规划师副驾**。我已实时连接当前工程的 **DuckDB Spatial 空间融合宽表** 与 **Hybrid RAG 城乡规划法定规范库**。您可以在任意工作台随时向我提问法规条文、地块指标或策略建议。",
      timestamp: "刚刚",
      stage_label: "全局规划知识引擎已就绪",
      citations: [
        {
          source: "《城市居住区规划设计标准》GB 50180-2018",
          clause: "第 4.0.2 条 · 用地与建筑控制",
        },
        {
          source: "《历史文化名城保护规划标准》GB/T 50357-2018",
          clause: "第 3.2.1 条 · 历史文化街区核心保护范围",
        },
      ],
    },
  ]);
  const [copilotInput, setCopilotInput] = useState("");
  const [copilotStreaming, setCopilotStreaming] = useState(false);
  const copilotAbortRef = useRef<AbortController | null>(null);
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  // Settings modal states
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
    gemini_image_model: "gemini-nano-banana-2.1",
    sd_api_url: "http://127.0.0.1:7860",
    student_name: "",
    student_id: "",
    student_school: "",
    student_major: "城乡规划",
    course_name: "城市更新与城市设计课程作业",
  });
  const [settingsSaving, setSettingsSaving] = useState(false);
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

  // JobTray states
  const [jobTrayExpanded, setJobTrayExpanded] = useState(false);
  const [activeLogJobId, setActiveLogJobId] = useState<string | null>(null);
  const [liveJobLogs, setLiveJobLogs] = useState<Record<string, string[]>>({});
  const jobStreamRef = useRef<AbortController | null>(null);

  // Periodic job polling (App.tsx handles initial bootstrap; avoid duplicate mount bursts)
  useEffect(() => {
    const timer = window.setInterval(() => {
      refreshJobs();
    }, 3500);
    return () => window.clearInterval(timer);
  }, [refreshJobs]);

  // Abort active SSE streams on unmount
  useEffect(() => {
    return () => {
      copilotAbortRef.current?.abort();
      jobStreamRef.current?.abort();
    };
  }, []);

  // Accessible focus management & focus restoration for Settings modal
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

  // Close shell popovers on Escape event from App.tsx or outside pointer click
  useEffect(() => {
    const handleClosePopovers = (e: Event) => {
      if (stageMenuOpen) {
        e.preventDefault();
        setStageMenuOpen(false);
        return;
      }
      if (projectMenuOpen) {
        e.preventDefault();
        setProjectMenuOpen(false);
        return;
      }
      if (jobTrayExpanded) {
        e.preventDefault();
        setJobTrayExpanded(false);
      }
    };

    const handlePointerDownOutside = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (!target) return;
      if (
        stageMenuOpen &&
        stageMenuContainerRef.current &&
        !stageMenuContainerRef.current.contains(target)
      ) {
        setStageMenuOpen(false);
      }
      if (
        projectMenuOpen &&
        projectMenuContainerRef.current &&
        !projectMenuContainerRef.current.contains(target)
      ) {
        setProjectMenuOpen(false);
      }
      if (
        jobTrayExpanded &&
        jobTrayContainerRef.current &&
        !jobTrayContainerRef.current.contains(target) &&
        !(
          jobTrayHeaderBtnRef.current &&
          jobTrayHeaderBtnRef.current.contains(target)
        )
      ) {
        setJobTrayExpanded(false);
      }
    };

    window.addEventListener("ud:close-shell-popovers", handleClosePopovers);
    document.addEventListener("mousedown", handlePointerDownOutside);
    return () => {
      window.removeEventListener("ud:close-shell-popovers", handleClosePopovers);
      document.removeEventListener("mousedown", handlePointerDownOutside);
    };
  }, [stageMenuOpen, projectMenuOpen, jobTrayExpanded, setStageMenuOpen]);

  // Auto-focus ⌘K search input when stage switcher opens
  useEffect(() => {
    if (!stageMenuOpen) return;
    setProjectMenuOpen(false);
    setStageSearchQuery("");
    const currentIdx = STAGE_MATRIX.findIndex((s) => s.code === activeStageCode);
    setStageHighlightIndex(currentIdx >= 0 ? currentIdx : 0);
    const raf = window.requestAnimationFrame(() => {
      stageSearchInputRef.current?.focus();
    });
    return () => window.cancelAnimationFrame(raf);
  }, [stageMenuOpen, activeStageCode]);

  // Load copilot history when opened
  useEffect(() => {
    if (!copilotOpen) return;
    apiGet<any>("/api/v1/copilot/history")
      .then((res) => {
        const list = Array.isArray(res)
          ? res
          : Array.isArray(res?.history)
          ? res.history
          : Array.isArray(res?.messages)
          ? res.messages
          : [];
        if (list.length > 0) {
          setMessages(
            list.map((m: any, idx: number) => ({
              id: m.id || `hist-${idx}`,
              role: m.role === "user" ? "user" : "assistant",
              content: m.content || m.text || "",
              timestamp: m.timestamp || "历史对话",
              stage_label: m.stage_label || "规划法规与阶段上下文",
              citations: Array.isArray(m.citations) ? m.citations : undefined,
            }))
          );
        }
      })
      .catch(() => {
        // Keep welcome message if history endpoint not yet populated
      });
  }, [copilotOpen]);

  // Load 16 university city studio presets when project menu opens
  useEffect(() => {
    if (!projectMenuOpen || studioPresets.length > 0) return;
    apiGet<any>("/api/v1/assets/studio-presets")
      .then((res) => {
        if (Array.isArray(res?.presets)) {
          setStudioPresets(res.presets);
        }
      })
      .catch(() => {
        // fallback handled cleanly
      });
  }, [projectMenuOpen, studioPresets.length]);

  // Load settings when settings modal opens
  useEffect(() => {
    if (!settingsOpen) return;
    setSettingsFeedback(null);
    setImageTestFeedback(null);
    apiGet<SystemSettingsPayload>("/api/v1/system/settings")
      .then((res) => {
        if (res && typeof res === "object") {
          const loadedBaseUrl =
            res.gemini_base_url || OFFICIAL_GOOGLE_GEMINI_URL;
          setSavedGeminiOrigin(extractUrlOrigin(loadedBaseUrl));
          setSettingsForm((prev) => ({
            ...prev,
            ...res,
            llm_model: res.model || res.llm_model || prev.llm_model,
            llm_base_url: res.base_url || res.llm_base_url || prev.llm_base_url,
            llm_api_key: "",
            llm_api_key_masked:
              res.api_key_masked ?? res.llm_api_key_masked ?? "",
            image_provider: res.image_provider || prev.image_provider || "auto",
            gemini_api_key: "",
            gemini_api_key_masked: res.gemini_api_key_masked ?? "",
            has_gemini_key: Boolean(res.has_gemini_key),
            gemini_base_url: loadedBaseUrl,
            gemini_image_model:
              res.gemini_image_model || prev.gemini_image_model || "gemini-nano-banana-2.1",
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

  // Scroll chat to bottom
  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, copilotStreaming]);

  // Stream live logs for selected job
  useEffect(() => {
    if (!activeLogJobId) return;
    jobStreamRef.current?.abort();
    const ctrl = streamSSE(
      `/api/v1/system/jobs/${encodeURIComponent(activeLogJobId)}/stream`,
      null,
      (ev) => {
        const line =
          typeof ev === "string"
            ? ev
            : ev.log || ev.message || ev.text || ev.chunk || "";
        if (line) {
          setLiveJobLogs((prev) => ({
            ...prev,
            [activeLogJobId]: [...(prev[activeLogJobId] || []), String(line)],
          }));
        }
        if (ev?.status === "succeeded" || ev?.status === "failed") {
          refreshJobs();
        }
      },
      () => {
        refreshJobs();
      }
    );
    jobStreamRef.current = ctrl;
    return () => {
      ctrl.abort();
    };
  }, [activeLogJobId, refreshJobs]);

  const currentStageMeta = useMemo(() => {
    return (
      STAGE_MATRIX.find((s) => s.code === activeStageCode) || STAGE_MATRIX[5]
    );
  }, [activeStageCode]);

  const stagesByPhase = useMemo(() => {
    const groups = new Map<string, typeof STAGE_MATRIX>();
    STAGE_MATRIX.forEach((s) => {
      const arr = groups.get(s.phase) || [];
      arr.push(s);
      groups.set(s.phase, arr);
    });
    return Array.from(groups.entries());
  }, []);

  const filteredStages = useMemo(() => {
    const q = stageSearchQuery.trim().toLowerCase();
    if (!q) return STAGE_MATRIX;
    const digitsOnly = q.replace(/^stage\s*|^阶段\s*/i, "").trim();
    return STAGE_MATRIX.filter((st) => {
      const routeLabel =
        st.route === "wb1"
          ? "工作台 01 wb1 空间诊断"
          : st.route === "wb2"
          ? "工作台 02 wb2 博弈设计 aigc 效果图"
          : "工作台 03 wb3 图则交付 导则";
      const haystack = `${st.code} stage ${st.code} 阶段${st.code} ${st.name} ${st.phase} ${st.subTab} ${st.description} ${routeLabel}`.toLowerCase();
      if (haystack.includes(q)) return true;
      if (digitsOnly && /^\d{1,2}$/.test(digitsOnly)) {
        return st.code === digitsOnly.padStart(2, "0") || st.code.includes(digitsOnly);
      }
      return false;
    });
  }, [stageSearchQuery]);

  const completedCount = useMemo(() => {
    return STAGE_MATRIX.filter((s) =>
      isStageCodeCompleted(s.code, stageBus, enginesHud)
    ).length;
  }, [stageBus, enginesHud]);

  const activeProject = useMemo(() => {
    return (
      projects.find((p) => (p.id || p.project_id) === activeProjectId) || {
        id: activeProjectId,
        name:
          activeProjectId === "changchun_default"
            ? "长春历史街区与中心片区示范工程"
            : activeProjectId,
        city: "长春市",
      }
    );
  }, [projects, activeProjectId]);

  const runningJobsCount = useMemo(() => {
    return jobs.filter((j) => j.status === "running" || j.status === "queued")
      .length;
  }, [jobs]);

  const normalizedGeminiUrl = normalizeUrlCompare(settingsForm.gemini_base_url);
  const isUrbanDrawPresetActive =
    normalizedGeminiUrl === normalizeUrlCompare(URBANDRAW_CLOUD_URL);
  const isGoogleDefaultActive =
    normalizedGeminiUrl === normalizeUrlCompare(OFFICIAL_GOOGLE_GEMINI_URL);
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
    !settingsForm.gemini_api_key?.trim();

  const handleStageSearchKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (filteredStages.length > 0) {
        setStageHighlightIndex((prev) => (prev + 1) % filteredStages.length);
      }
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (filteredStages.length > 0) {
        setStageHighlightIndex(
          (prev) => (prev - 1 + filteredStages.length) % filteredStages.length
        );
      }
    } else if (e.key === "Enter") {
      e.preventDefault();
      const q = stageSearchQuery.trim().toLowerCase();
      if (q === "home" || q === "首页" || q === "中枢") {
        setActiveRoute("home");
        setStageMenuOpen(false);
        return;
      }
      if (filteredStages.length > 0) {
        const safeIdx = Math.min(
          Math.max(0, stageHighlightIndex),
          filteredStages.length - 1
        );
        navigateToStage(filteredStages[safeIdx].code);
        setStageMenuOpen(false);
      }
    }
  };

  const handleCreateProject = async (e: React.FormEvent) => {
    e.preventDefault();
    const chosenPreset = studioPresets.find((p) => p.id === newProjectPresetId);
    const finalName =
      newProjectName.trim() || chosenPreset?.name || "课程设计新建基地";
    const finalCity =
      newProjectCity.trim() || chosenPreset?.city || "自定义城市";
    await createProject({
      name: finalName,
      city: finalCity,
      clone_default: newProjectCloneDefault,
      preset_id:
        newProjectPresetId !== "custom_blank" ? newProjectPresetId : undefined,
      bbox: chosenPreset?.bbox,
    });
    setNewProjectName("");
    setCreatingProject(false);
    setProjectMenuOpen(false);
  };

  const handleSendCopilot = (promptText?: string) => {
    const query = (promptText ?? copilotInput).trim();
    if (!query || copilotStreaming) return;

    const userMsg: CopilotMessage = {
      id: `user-${Date.now()}`,
      role: "user",
      content: query,
      timestamp: new Date().toLocaleTimeString("zh-CN", {
        hour: "2-digit",
        minute: "2-digit",
      }),
      stage_label: `阶段 ${currentStageMeta.code} · ${currentStageMeta.name}`,
    };

    const assistantId = `ast-${Date.now()}`;
    const assistantMsg: CopilotMessage = {
      id: assistantId,
      role: "assistant",
      content: "",
      timestamp: "实时推流中",
      stage_label: lockedTargetPlot
        ? `靶向锁定：${lockedTargetPlot.name}`
        : `阶段 ${currentStageMeta.code} · ${currentStageMeta.name}`,
      citations: [],
      streaming: true,
    };

    setMessages((prev) => [...prev, userMsg, assistantMsg]);
    if (!promptText) {
      setCopilotInput("");
    }
    setCopilotStreaming(true);

    copilotAbortRef.current?.abort();
    copilotAbortRef.current = streamSSE(
      "/api/v1/copilot/chat/stream",
      {
        message: query,
        query,
        stage_code: currentStageMeta.code,
        stage_name: currentStageMeta.name,
        project_id: activeProjectId,
        target_plot_id: lockedTargetPlot?.plot_id || null,
        target_plot_name: lockedTargetPlot?.name || null,
      },
      (ev) => {
        const textChunk =
          typeof ev === "string"
            ? ev
            : ev.delta ?? ev.chunk ?? ev.token ?? ev.text ?? ev.content ?? "";
        const citations: CopilotCitation[] | undefined = Array.isArray(
          ev?.citations
        )
          ? ev.citations
          : Array.isArray(ev?.rag_hits)
          ? ev.rag_hits
          : undefined;

        setMessages((prev) =>
          prev.map((m) => {
            if (m.id !== assistantId) return m;
            return {
              ...m,
              content: textChunk ? m.content + String(textChunk) : m.content,
              citations:
                citations && citations.length > 0 ? citations : m.citations,
            };
          })
        );
      },
      () => {
        setCopilotStreaming(false);
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantId
              ? {
                  ...m,
                  streaming: false,
                  timestamp: new Date().toLocaleTimeString("zh-CN", {
                    hour: "2-digit",
                    minute: "2-digit",
                  }),
                  content:
                    m.content ||
                    "已结合当前工程空间诊断与混合 RAG 法规库完成分析。",
                }
              : m
          )
        );
      },
      (err) => {
        setCopilotStreaming(false);
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantId
              ? {
                  ...m,
                  streaming: false,
                  timestamp: "本地离线规则引擎",
                  content:
                    m.content ||
                    `[离线规范辅助应答] 当前处于本地规则回退模式（${
                      err.message
                    }）。建议重点核查靶向地块（${
                      lockedTargetPlot?.name || "核心更新单元"
                    }）的建筑密度、绿视率及《城市居住区规划设计标准》GB50180 日照间距硬约束。`,
                }
              : m
          )
        );
      }
    );
  };

  const handleClearCopilot = async () => {
    try {
      await apiDelete("/api/v1/copilot/history");
    } catch (_e) {
      // ignore
    }
    setMessages([
      {
        id: `reset-${Date.now()}`,
        role: "assistant",
        content: "对话历史已清空。当前工程空间上下文与法规库检索已就绪。",
        timestamp: "刚刚",
        stage_label: `阶段 ${currentStageMeta.code} · ${currentStageMeta.name}`,
      },
    ]);
  };

  const handleTestImageConnection = async () => {
    const providerMode = settingsForm.image_provider || "auto";
    if (
      (providerMode === "auto" || providerMode === "gemini") &&
      geminiNeedsNewKeyForHost
    ) {
      setImageTestFeedback({
        ok: false,
        message:
          "已切换生图接口主机：为防止旧密钥发送到新站点，请先填入新站点的密钥后再测试连接。",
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
          settingsForm.gemini_image_model || "gemini-nano-banana-2.1",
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
          settingsForm.gemini_image_model || "gemini-nano-banana-2.1",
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
      await refreshSystemHud();
      const persistedGeminiUrl =
        saved?.gemini_base_url ||
        settingsForm.gemini_base_url?.trim() ||
        OFFICIAL_GOOGLE_GEMINI_URL;
      setSavedGeminiOrigin(extractUrlOrigin(persistedGeminiUrl));
      setSettingsFeedback(
        geminiNeedsNewKeyForHost
          ? "已保存新接口地址，并已自动清除原站点旧密钥（请填入新站点密钥以启用云端生图）。"
          : "配置已保存至本机（~/.ultimatedesign/config.json）并立即生效！"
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

  // If in standalone datav-popout mode, render full-bleed canvas without top bar clutter
  if (activeRoute === "datav-popout") {
    return (
      <div className="w-screen h-screen overflow-hidden bg-[#0b1120]">
        {children}
      </div>
    );
  }

  return (
    <div className="flex flex-col w-screen h-screen overflow-hidden bg-[#f6f7f9] text-[#14171f]">
      {/* Fixed 52px Apple Sequoia Frosted Top Navigation Bar */}
      <header className="ud-glass-bar fixed top-0 left-0 right-0 z-40 h-[52px] w-full max-w-full overflow-x-clip px-2 sm:px-3 flex items-center justify-between gap-1.5 sm:gap-2 select-none">
        {/* Left: Brand Identity & Multi-Project Switcher */}
        <div className="flex items-center gap-1.5 sm:gap-2 shrink-0 min-w-0">
          <button
            type="button"
            onClick={() => setActiveRoute("home")}
            className="ud-btn-press flex items-center gap-1.5 sm:gap-2 text-left group rounded-xl px-0.5 sm:px-1 py-0.5 shrink-0"
            aria-label="返回 UltimateDESIGN 首页指挥中枢"
          >
            <div className="w-8 h-8 rounded-[10px] bg-gradient-to-b from-[#0077ed] to-[#0062c8] text-white flex items-center justify-center shadow-[0_1px_3px_rgba(0,113,227,0.32),inset_0_1px_0_rgba(255,255,255,0.28)] group-hover:from-[#0080ff] group-hover:to-[#0068d6] transition-all shrink-0">
              <Compass className="w-4 h-4" />
            </div>
            <div className="leading-tight whitespace-nowrap hidden sm:block">
              <div className="flex items-center gap-1.5">
                <span className="font-bold text-[13px] xl:text-[13.5px] tracking-[-0.015em] text-[#14171f]">
                  UltimateDESIGN
                </span>
                <span className="px-1.5 py-0.5 text-[10px] font-semibold rounded-md bg-[#0071e3]/10 text-[#0071e3] border border-[#0071e3]/15">
                  v7.1
                </span>
              </div>
              <div className="hidden min-[1820px]:block text-[11px] text-[#64748b] truncate max-w-[180px]">
                DuckDB Spatial · 原生桌面工作站
              </div>
            </div>
          </button>

          <div className="hidden sm:block h-4 w-[1px] bg-slate-900/10 mx-0.5 shrink-0" />

          {/* Multi-Project Switcher Dropdown */}
          <div ref={projectMenuContainerRef} className="relative shrink-0">
            <button
              type="button"
              data-testid="project-switcher-btn"
              onClick={() => {
                setProjectMenuOpen((v) => !v);
                setStageMenuOpen(false);
              }}
              className="ud-btn-press flex items-center gap-1 sm:gap-1.5 px-2 sm:px-2.5 py-1.5 rounded-xl bg-white/90 hover:bg-white border border-slate-900/10 text-[11.5px] sm:text-[12px] font-medium text-[#14171f] shadow-[0_1px_2px_rgba(15,23,42,0.03)] whitespace-nowrap"
              title="切换或新建独立 DuckDB Spatial 规划工程库"
            >
              <Database className="w-3.5 h-3.5 text-[#0071e3] shrink-0" />
              <span className="truncate max-w-[54px] sm:max-w-[105px] xl:max-w-[125px] min-[1820px]:max-w-[180px]">
                {activeProject.name}
              </span>
              <ChevronDown
                className={`w-3.5 h-3.5 text-[#64748b] shrink-0 transition-transform duration-200 ${
                  projectMenuOpen ? "rotate-180" : ""
                }`}
              />
            </button>

            {projectMenuOpen && (
              <div
                style={{ backgroundColor: "rgba(255, 255, 255, 0.97)" }}
                className="ud-glass-panel ud-popover-enter-left fixed left-3 right-3 top-[58px] sm:left-3.5 sm:right-auto sm:w-[372px] max-w-[calc(100vw-24px)] rounded-2xl p-3.5 z-50"
              >
                <div className="flex items-center justify-between pb-2.5 mb-2.5 border-b border-slate-900/[0.075]">
                  <div>
                    <div className="text-[12.5px] font-bold text-[#14171f]">
                      DuckDB Spatial 多工程工作库
                    </div>
                    <div className="text-[11px] text-[#64748b]">
                      独立空间表与 17 阶段总线隔离 · 全局法规库共享保护
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => setCreatingProject((v) => !v)}
                    className="ud-btn-press flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#0071e3] text-white text-[11px] font-semibold hover:bg-[#0077ed]"
                  >
                    <FolderPlus className="w-3.5 h-3.5" />
                    <span>新建工程</span>
                  </button>
                </div>

                {creatingProject && (
                  <form
                    onSubmit={handleCreateProject}
                    className="mb-3 p-3 rounded-xl bg-[#f6f7f9] border border-slate-900/[0.075] space-y-2"
                  >
                    <div className="text-[11px] font-bold text-[#0071e3]">
                      🎓 学生课程设计建库向导（纯净隔离 · 零串库污染）
                    </div>
                    <select
                      data-testid="new-project-preset"
                      value={newProjectPresetId}
                      onChange={(e) => {
                        const val = e.target.value;
                        setNewProjectPresetId(val);
                        const found = studioPresets.find((p) => p.id === val);
                        if (found) {
                          setNewProjectCity(found.city);
                          setNewProjectName(found.name);
                          setNewProjectCloneDefault(Boolean(found.clone_default));
                        } else {
                          setNewProjectCloneDefault(false);
                        }
                      }}
                      className="w-full px-2.5 py-1.5 rounded-lg bg-white border border-slate-900/12 text-[11.5px] font-semibold text-[#14171f]"
                    >
                      {studioPresets.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.city} · {p.name}
                        </option>
                      ))}
                      <option value="custom_blank">
                        自定义城市 / 手绘空白课程基地
                      </option>
                    </select>
                    <input
                      type="text"
                      value={newProjectName}
                      onChange={(e) => setNewProjectName(e.target.value)}
                      placeholder="课题名称（如：老门东历史街区微更新设计）"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-white border border-slate-900/12 text-[12px] text-[#14171f]"
                    />
                    <div className="flex items-center gap-2">
                      <input
                        type="text"
                        value={newProjectCity}
                        onChange={(e) => setNewProjectCity(e.target.value)}
                        placeholder="所属城市"
                        className="flex-1 px-2.5 py-1.5 rounded-lg bg-white border border-slate-900/12 text-[12px] text-[#14171f]"
                      />
                      <button
                        type="submit"
                        className="ud-btn-press px-3 py-1.5 rounded-lg bg-[#0071e3] text-white text-[12px] font-semibold hover:bg-[#0077ed]"
                      >
                        创建并切换
                      </button>
                    </div>
                    <label className="flex items-center gap-1.5 text-[10.5px] text-[#475569] cursor-pointer">
                      <input
                        type="checkbox"
                        checked={newProjectCloneDefault}
                        onChange={(e) => setNewProjectCloneDefault(e.target.checked)}
                        className="accent-[#0071e3]"
                      />
                      <span>
                        复制长春示范库全量 11 万栋建筑底座（做其他城市请勿勾选）
                      </span>
                    </label>
                  </form>
                )}

                <div className="max-h-[240px] overflow-y-auto space-y-1">
                  {projects.map((proj) => {
                    const pid = proj.id || proj.project_id || "changchun_default";
                    const isCurrent = pid === activeProjectId;
                    return (
                      <button
                        key={pid}
                        type="button"
                        onClick={() => {
                          switchProject(pid);
                          setProjectMenuOpen(false);
                        }}
                        className={`w-full flex items-center justify-between px-3 py-2 rounded-xl text-left transition-colors ${
                          isCurrent
                            ? "bg-[#0071e3]/10 text-[#0071e3] font-semibold"
                            : "hover:bg-slate-900/[0.045] text-[#14171f]"
                        }`}
                      >
                        <div className="min-w-0 pr-2">
                          <div className="text-[12px] truncate">{proj.name}</div>
                          <div className="text-[10.5px] text-[#64748b] flex items-center gap-2">
                            <span className="font-mono">{pid}</span>
                            {proj.city && <span>· {proj.city}</span>}
                          </div>
                        </div>
                        {isCurrent && (
                          <CheckCircle2 className="w-4 h-4 text-[#0071e3] shrink-0" />
                        )}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Center: Tactile Segmented Route Navigation Pills (Desktop) */}
        <nav
          aria-label="主工作台导航"
          className="hidden lg:flex items-center gap-0.5 xl:gap-1 bg-slate-900/[0.045] p-1 rounded-xl border border-slate-900/[0.055] shrink-0"
        >
          {MAIN_NAV_ITEMS.map((item) => {
            const isActive = activeRoute === item.route;
            return (
              <button
                key={item.route}
                type="button"
                onClick={() => setActiveRoute(item.route)}
                className={`ud-btn-press flex items-center gap-1.5 px-2 xl:px-2.5 py-1.5 rounded-[9px] text-[11.5px] xl:text-[12px] font-semibold whitespace-nowrap ${
                  isActive
                    ? "bg-white text-[#0071e3] shadow-[0_1px_3px_rgba(15,23,42,0.08),0_1px_1px_rgba(15,23,42,0.04)] border border-slate-900/[0.06]"
                    : "text-[#475569] hover:text-[#14171f] hover:bg-white/60 border border-transparent"
                }`}
              >
                <span className="hidden xl:inline">{item.label}</span>
                <span className="xl:hidden">{item.compactLabel}</span>
                <span
                  className={`ud-tabular hidden min-[1820px]:inline-block text-[10px] px-1.5 py-0.2 rounded-full ${
                    isActive
                      ? "bg-[#0071e3]/10 text-[#0071e3]"
                      : "bg-slate-900/[0.06] text-[#64748b]"
                  }`}
                >
                  {item.shortBadge}
                </span>
              </button>
            );
          })}
        </nav>

        {/* Right: 17-Stage ⌘K Command Switcher, Datav Popout, Settings & Copilot */}
        <div className="flex items-center gap-1 sm:gap-1.5 shrink-0">
          {/* Locked Target Plot Pill (Wide Displays) */}
          {lockedTargetPlot && (
            <button
              type="button"
              onClick={() => navigateToStage("05")}
              className="ud-btn-press hidden min-[1680px]:flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-emerald-500/10 text-emerald-800 border border-emerald-500/20 text-[11px] font-semibold whitespace-nowrap"
              title="当前工作台已锁定的靶向更新地块"
            >
              <MapPin className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
              <span className="truncate max-w-[110px]">
                靶向: {lockedTargetPlot.name}
              </span>
            </button>
          )}

          {/* 17-Stage Quick Jump & ⌘K Search Popover */}
          <div ref={stageMenuContainerRef} className="relative shrink-0">
            <button
              type="button"
              data-testid="stage-switcher-btn"
              onClick={() => {
                setStageMenuOpen((v) => !v);
                setProjectMenuOpen(false);
              }}
              className="ud-btn-press flex items-center gap-1 sm:gap-1.5 px-2 sm:px-2.5 py-1.5 rounded-xl bg-white/95 hover:bg-white border border-slate-900/10 text-[11.5px] sm:text-[12px] font-semibold text-[#14171f] shadow-[0_1px_2px_rgba(15,23,42,0.03)] whitespace-nowrap"
              title="17 阶段速达矩阵与全局搜索 (Ctrl+K / ⌘K)"
            >
              <Layers className="w-3.5 h-3.5 text-[#0071e3] shrink-0" />
              <span className="ud-tabular">
                <span className="hidden sm:inline">阶段 </span>
                {currentStageMeta.code}
              </span>
              <span className="hidden sm:inline-flex ud-tabular px-1.5 py-0.2 rounded-full bg-emerald-500/12 text-emerald-800 text-[10px] font-bold">
                {completedCount}/17
              </span>
              <kbd className="hidden md:inline-flex items-center px-1.5 py-0.2 rounded-md bg-slate-900/[0.05] border border-slate-900/[0.08] text-[10px] font-mono font-medium text-[#64748b]">
                ⌘K
              </kbd>
              <ChevronDown
                className={`hidden sm:block w-3.5 h-3.5 text-[#64748b] shrink-0 transition-transform duration-200 ${
                  stageMenuOpen ? "rotate-180" : ""
                }`}
              />
            </button>

            {stageMenuOpen && (
              <div
                style={{ backgroundColor: "rgba(255, 255, 255, 0.97)" }}
                className="ud-glass-panel ud-popover-enter fixed left-3 right-3 top-[58px] sm:left-auto sm:right-3.5 sm:w-[620px] max-w-[calc(100vw-24px)] rounded-2xl p-3.5 sm:p-4 z-50"
              >
                {/* ⌘K Instant Filter Bar */}
                <div className="relative mb-3">
                  <Search className="w-4 h-4 text-[#64748b] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                  <input
                    ref={stageSearchInputRef}
                    type="text"
                    data-testid="stage-search-input"
                    data-ud-command-input="true"
                    value={stageSearchQuery}
                    onChange={(e) => {
                      setStageSearchQuery(e.target.value);
                      setStageHighlightIndex(0);
                    }}
                    onKeyDown={handleStageSearchKeyDown}
                    placeholder="搜索阶段编号 (00-16) 或关键词（如：15、效果图、博弈、句法、导则），回车直达…"
                    className="w-full pl-9 pr-20 py-2 rounded-xl bg-[#f6f7f9] border border-slate-900/10 text-[12.5px] text-[#14171f] placeholder:text-[#64748b] focus:bg-white focus:border-[#0071e3]/50"
                  />
                  <div className="absolute right-2.5 top-1/2 -translate-y-1/2 flex items-center gap-1">
                    {stageSearchQuery ? (
                      <button
                        type="button"
                        onClick={() => {
                          setStageSearchQuery("");
                          setStageHighlightIndex(0);
                          stageSearchInputRef.current?.focus();
                        }}
                        className="px-1.5 py-0.5 rounded-md bg-slate-900/[0.06] hover:bg-slate-900/10 text-[10.5px] text-[#475569]"
                      >
                        清除
                      </button>
                    ) : (
                      <span className="px-1.5 py-0.5 rounded-md bg-white border border-slate-900/[0.08] text-[10px] font-mono text-[#64748b]">
                        ↵ 跳转
                      </span>
                    )}
                  </div>
                </div>

                {/* Quick Workbench / Flagship Stage Shortcuts Strip */}
                <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 mb-3 border-b border-slate-900/[0.075]">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => {
                        setActiveRoute("home");
                        setStageMenuOpen(false);
                      }}
                      className="ud-btn-press px-2.5 py-1 rounded-lg bg-[#f6f7f9] hover:bg-slate-900/[0.07] border border-slate-900/[0.06] text-[11px] font-semibold text-[#14171f]"
                    >
                      首页中枢
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        navigateToStage("05");
                        setStageMenuOpen(false);
                      }}
                      className="ud-btn-press px-2.5 py-1 rounded-lg bg-[#f6f7f9] hover:bg-slate-900/[0.07] border border-slate-900/[0.06] text-[11px] font-semibold text-[#14171f]"
                    >
                      05 靶向锁定
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        navigateToStage("07");
                        setStageMenuOpen(false);
                      }}
                      className="ud-btn-press px-2.5 py-1 rounded-lg bg-[#f6f7f9] hover:bg-slate-900/[0.07] border border-slate-900/[0.06] text-[11px] font-semibold text-[#14171f]"
                    >
                      07 三方博弈
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        navigateToStage("15");
                        setStageMenuOpen(false);
                      }}
                      className="ud-btn-press px-2.5 py-1 rounded-lg bg-[#0071e3]/10 hover:bg-[#0071e3]/15 border border-[#0071e3]/20 text-[11px] font-semibold text-[#0071e3] flex items-center gap-1"
                    >
                      <Sparkles className="w-3 h-3" />
                      <span>15 AI 效果图创作室</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        navigateToStage("13");
                        setStageMenuOpen(false);
                      }}
                      className="ud-btn-press px-2.5 py-1 rounded-lg bg-[#f6f7f9] hover:bg-slate-900/[0.07] border border-slate-900/[0.06] text-[11px] font-semibold text-[#14171f]"
                    >
                      13 图册与报告
                    </button>
                  </div>

                  <span className="ud-tabular px-2.5 py-0.5 rounded-full bg-[#0071e3]/10 text-[#0071e3] text-[11px] font-bold">
                    进度 {Math.round((completedCount / 17) * 100)}%
                  </span>
                </div>

                {/* Filtered Command Results OR Full 4-Chapter Matrix */}
                {stageSearchQuery.trim() ? (
                  <div className="max-h-[380px] overflow-y-auto space-y-1.5 pr-1">
                    {filteredStages.length === 0 ? (
                      <div className="py-8 text-center text-[12px] text-[#64748b]">
                        未找到匹配「{stageSearchQuery}」的规划阶段，请尝试输入 00–16 或关键词
                      </div>
                    ) : (
                      filteredStages.map((st, idx) => {
                        const done = isStageCodeCompleted(
                          st.code,
                          stageBus,
                          enginesHud
                        );
                        const isHighlighted = idx === stageHighlightIndex;
                        const isCurrent = st.code === activeStageCode;
                        return (
                          <button
                            key={st.code}
                            type="button"
                            onMouseEnter={() => setStageHighlightIndex(idx)}
                            onClick={() => {
                              navigateToStage(st.code);
                              setStageMenuOpen(false);
                            }}
                            className={`w-full flex items-center justify-between gap-3 px-3 py-2.5 rounded-xl text-left transition-colors ${
                              isHighlighted
                                ? "bg-[#0071e3] text-white shadow-xs"
                                : "bg-white hover:bg-[#f6f7f9] text-[#14171f] border border-slate-900/[0.06]"
                            }`}
                          >
                            <div className="flex items-center gap-2.5 min-w-0">
                              <span
                                className={`w-2 h-2 rounded-full shrink-0 ${
                                  done
                                    ? isHighlighted
                                      ? "bg-white"
                                      : "bg-emerald-500"
                                    : isHighlighted
                                    ? "bg-white/55"
                                    : "bg-slate-300"
                                }`}
                              />
                              <span
                                className={`ud-tabular px-1.5 py-0.5 rounded-md font-mono text-[11px] font-bold shrink-0 ${
                                  isHighlighted
                                    ? "bg-white/20 text-white"
                                    : "bg-[#f6f7f9] text-[#14171f] border border-slate-900/[0.08]"
                                }`}
                              >
                                {st.code}
                              </span>
                              <div className="min-w-0">
                                <div className="text-[12.5px] font-bold truncate flex items-center gap-1.5">
                                  <span>{st.name}</span>
                                  {isCurrent && (
                                    <span
                                      className={`text-[10px] px-1.5 py-0.2 rounded-full ${
                                        isHighlighted
                                          ? "bg-white/20 text-white"
                                          : "bg-[#0071e3]/10 text-[#0071e3]"
                                      }`}
                                    >
                                      当前
                                    </span>
                                  )}
                                </div>
                                <div
                                  className={`text-[11px] truncate ${
                                    isHighlighted ? "text-white/85" : "text-[#64748b]"
                                  }`}
                                >
                                  {st.description}
                                </div>
                              </div>
                            </div>

                            <div className="flex items-center gap-2 shrink-0">
                              <span
                                className={`text-[10.5px] font-semibold px-2 py-0.5 rounded-md ${
                                  isHighlighted
                                    ? "bg-white/15 text-white"
                                    : "bg-[#f6f7f9] text-[#475569]"
                                }`}
                              >
                                {st.route.toUpperCase()}
                              </span>
                              {isHighlighted && (
                                <span className="text-[11px] font-mono text-white/90">
                                  ↵
                                </span>
                              )}
                            </div>
                          </button>
                        );
                      })
                    )}
                  </div>
                ) : (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 max-h-[62vh] sm:max-h-[400px] overflow-y-auto pr-1">
                    {stagesByPhase.map(([phaseTitle, items]) => (
                      <div
                        key={phaseTitle}
                        className="p-2.5 rounded-xl bg-[#f6f7f9] border border-slate-900/[0.06] space-y-1.5"
                      >
                        <div className="text-[11px] font-bold text-[#475569] px-1">
                          {phaseTitle}
                        </div>
                        {items.map((st) => {
                          const done = isStageCodeCompleted(
                            st.code,
                            stageBus,
                            enginesHud
                          );
                          const isCurrent = st.code === activeStageCode;
                          return (
                            <button
                              key={st.code}
                              type="button"
                              onClick={() => {
                                navigateToStage(st.code);
                                setStageMenuOpen(false);
                              }}
                              className={`ud-btn-press w-full flex items-start gap-2 p-2 rounded-xl text-left ${
                                isCurrent
                                  ? "bg-[#0071e3] text-white shadow-xs"
                                  : "bg-white hover:bg-[#0071e3]/[0.07] text-[#14171f] border border-slate-900/[0.055]"
                              }`}
                            >
                              <span
                                className={`mt-1 w-2 h-2 rounded-full shrink-0 ${
                                  done
                                    ? isCurrent
                                      ? "bg-white"
                                      : "bg-emerald-500"
                                    : isCurrent
                                    ? "bg-white/60"
                                    : "bg-slate-300"
                                }`}
                              />
                              <div className="min-w-0 flex-1">
                                <div className="flex items-center justify-between gap-1">
                                  <span className="ud-tabular text-[12px] font-bold truncate">
                                    {st.code} · {st.name}
                                  </span>
                                  <ChevronRight
                                    className={`w-3.5 h-3.5 shrink-0 ${
                                      isCurrent ? "text-white" : "text-[#64748b]"
                                    }`}
                                  />
                                </div>
                                <div
                                  className={`text-[10.5px] truncate ${
                                    isCurrent ? "text-white/85" : "text-[#64748b]"
                                  }`}
                                >
                                  {st.description}
                                </div>
                              </div>
                            </button>
                          );
                        })}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Replay Desert Ring Cinematic Intro Button */}
          <button
            type="button"
            data-testid="replay-intro-btn"
            onClick={() => openIntro()}
            className="ud-btn-press hidden sm:flex items-center gap-1.5 px-2 sm:px-2.5 py-1.5 rounded-xl bg-white/95 hover:bg-white border border-slate-900/10 text-[12px] font-semibold text-[#14171f] shadow-[0_1px_2px_rgba(15,23,42,0.03)] whitespace-nowrap shrink-0"
            title="重播「沙漠巨环」沉浸式启动引导页（答辩演示）"
            aria-label="重播开场引导"
          >
            <Compass className="w-3.5 h-3.5 text-[#9A4326] shrink-0" />
            <span className="hidden 2xl:inline">开场引导</span>
          </button>

          {/* Dual-Monitor sc-datav Popout Window Button (in mobile strip on < sm so 390px header stays spacious) */}
          <button
            type="button"
            onClick={() => openDatavPopout(activeProjectId)}
            className="ud-btn-press hidden sm:flex items-center gap-1.5 px-2 sm:px-2.5 py-1.5 rounded-xl bg-white/95 hover:bg-white border border-slate-900/10 text-[12px] font-semibold text-[#14171f] shadow-[0_1px_2px_rgba(15,23,42,0.03)] whitespace-nowrap shrink-0"
            title="在独立副屏窗口中弹出 sc-datav 全屏空间态势驾驶舱（双屏答辩投影）"
            aria-label="副屏大屏"
          >
            <MonitorUp className="w-3.5 h-3.5 text-[#0071e3] shrink-0" />
            <span className="hidden xl:inline">副屏大屏</span>
          </button>

          {/* Compact Background Job Queue Trigger (lives cleanly in header so page content is never occluded) */}
          <button
            ref={jobTrayHeaderBtnRef}
            type="button"
            data-testid="job-tray-toggle-btn"
            onClick={() => setJobTrayExpanded((v) => !v)}
            className={`ud-btn-press relative p-1.5 sm:p-2 rounded-xl border shadow-[0_1px_2px_rgba(15,23,42,0.03)] shrink-0 ${
              jobTrayExpanded
                ? "bg-[#0071e3]/10 border-[#0071e3]/30 text-[#0071e3]"
                : "bg-white/95 hover:bg-white border-slate-900/10 text-[#475569]"
            }`}
            title={`后台作业队列 (${jobs.length}${
              runningJobsCount > 0 ? ` · ${runningJobsCount} 运行中` : ""
            })`}
            aria-label="后台作业队列"
          >
            {runningJobsCount > 0 ? (
              <Loader2 className="w-4 h-4 text-[#0071e3] animate-spin" />
            ) : (
              <Terminal className="w-4 h-4" />
            )}
            {(runningJobsCount > 0 || jobs.length > 0) && (
              <span
                className={`ud-tabular absolute -top-1 -right-1 min-w-[16px] h-[16px] px-1 rounded-full text-[9.5px] font-bold flex items-center justify-center ${
                  runningJobsCount > 0
                    ? "bg-[#0071e3] text-white"
                    : "bg-slate-700 text-white"
                }`}
              >
                {runningJobsCount > 0 ? runningJobsCount : jobs.length}
              </span>
            )}
          </button>

          {/* System & API Settings Modal Trigger */}
          <button
            type="button"
            data-testid="settings-open-btn"
            onClick={() => setSettingsOpen(true)}
            className="ud-btn-press p-1.5 sm:p-2 rounded-xl bg-white/95 hover:bg-white border border-slate-900/10 text-[#14171f] shadow-[0_1px_2px_rgba(15,23,42,0.03)] shrink-0"
            title="系统模型与生图密钥设置 (Ctrl+, / ⌘,)"
            aria-label="系统模型与生图密钥设置"
          >
            <Settings className="w-4 h-4 text-[#475569]" />
          </button>

          {/* Hybrid RAG AI Copilot Drawer Toggle */}
          <button
            type="button"
            data-testid="copilot-toggle-btn"
            onClick={() => setCopilotOpen(!copilotOpen)}
            title="开启或收起规划师 AI 副驾 (Ctrl+/)"
            aria-label="规划师 AI 副驾"
            className={`ud-btn-press flex items-center gap-1.5 px-2 sm:px-3 py-1.5 rounded-xl text-[12px] font-semibold whitespace-nowrap shrink-0 ${
              copilotOpen
                ? "bg-[#0071e3] text-white shadow-[0_1px_3px_rgba(0,113,227,0.3)]"
                : "bg-white/95 hover:bg-[#0071e3]/[0.08] text-[#0071e3] border border-[#0071e3]/25 shadow-[0_1px_2px_rgba(15,23,42,0.03)]"
            }`}
          >
            <Bot className="w-4 h-4" />
            <span className="hidden md:inline">AI 副驾</span>
          </button>
        </div>
      </header>

      {/* Main Content Workspace below 52px Top Bar */}
      <div className="flex-1 flex flex-col pt-[52px] min-h-0 relative overflow-hidden">
        {/* Compact Responsive Workbench Nav Strip for Narrow Viewports (< 1024px) */}
        <nav
          aria-label="移动端主工作台导航"
          className="lg:hidden shrink-0 px-2.5 py-1.5 bg-white/95 border-b border-slate-900/[0.08] flex items-center gap-1.5 overflow-x-auto"
        >
          {MAIN_NAV_ITEMS.map((item) => {
            const isActive = activeRoute === item.route;
            return (
              <button
                key={`mobile-${item.route}`}
                type="button"
                onClick={() => setActiveRoute(item.route)}
                className={`ud-btn-press shrink-0 px-2.5 py-1 rounded-lg text-[11.5px] font-semibold whitespace-nowrap ${
                  isActive
                    ? "bg-[#0071e3] text-white shadow-2xs"
                    : "bg-[#f6f7f9] text-[#475569] hover:text-[#14171f]"
                }`}
              >
                {item.compactLabel}
              </button>
            );
          })}
          <button
            type="button"
            onClick={() => openDatavPopout(activeProjectId)}
            className="sm:hidden ud-btn-press shrink-0 ml-auto px-2 py-1 rounded-lg bg-[#0071e3]/10 text-[#0071e3] text-[11px] font-semibold whitespace-nowrap inline-flex items-center gap-1"
          >
            <MonitorUp className="w-3 h-3" />
            <span>大屏</span>
          </button>
        </nav>

        {enginesHud && enginesHud.mode === "demo" && (
          <div className="shrink-0 px-3 sm:px-4 py-1.5 bg-amber-50/90 border-b border-amber-500/20 flex items-center justify-between gap-2 sm:gap-3 text-[11.5px] sm:text-[12px] text-amber-950">
            <div className="flex items-center gap-2 min-w-0">
              <span className="px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-900 font-semibold text-[10.5px] sm:text-[11px] shrink-0">
                离线演示模式
              </span>
              <span className="truncate text-[#475569]">
                未配置推理大模型密钥：长春示范库展示预置推演结果，新建课程基地自动启用本地规划规则引擎。
              </span>
            </div>
            <button
              type="button"
              onClick={() => setSettingsOpen(true)}
              className="ud-btn-press shrink-0 px-2.5 py-1 rounded-lg bg-[#0071e3] hover:bg-[#0077ed] text-white text-[11px] font-semibold"
            >
              配置密钥
            </button>
          </div>
        )}

        <div className="flex-1 flex min-h-0 relative overflow-hidden">
          <main className="flex-1 min-w-0 h-full overflow-y-auto">{children}</main>

          {/* Smooth Slide-Over Right Hybrid RAG Copilot Drawer (Overlay on narrow viewports so main never shrinks to 0px) */}
          {copilotOpen && (
            <aside
              data-testid="copilot-drawer"
              className="ud-drawer-enter fixed inset-y-0 top-[52px] right-0 w-full max-w-[400px] lg:static lg:inset-auto lg:h-full lg:w-[400px] lg:shrink-0 bg-white/95 backdrop-blur-xl border-l border-slate-900/[0.08] flex flex-col shadow-[0_0_40px_rgba(15,23,42,0.12)] z-30"
            >
              {/* Drawer Header */}
              <div className="p-3.5 border-b border-slate-900/[0.075] flex items-center justify-between bg-[#f6f7f9]/80">
                <div className="flex items-center gap-2.5">
                  <div className="w-8 h-8 rounded-[10px] bg-gradient-to-b from-[#0077ed] to-[#0062c8] text-white flex items-center justify-center shadow-xs">
                    <Sparkles className="w-4 h-4" />
                  </div>
                  <div>
                    <div className="text-[13px] font-bold text-[#14171f] flex items-center gap-1.5">
                      <span>规划师 AI 副驾</span>
                      <span className="px-1.5 py-0.2 rounded-full bg-emerald-500/12 text-emerald-800 text-[10px] font-semibold">
                        Hybrid RAG
                      </span>
                    </div>
                    <div className="text-[11px] text-[#64748b] ud-tabular">
                      阶段 {currentStageMeta.code}：{currentStageMeta.name}
                    </div>
                  </div>
                </div>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={handleClearCopilot}
                    className="ud-btn-press p-1.5 rounded-lg hover:bg-slate-900/[0.06] text-[#64748b]"
                    title="清空对话记录"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                  <button
                    type="button"
                    onClick={() => setCopilotOpen(false)}
                    className="ud-btn-press p-1.5 rounded-lg hover:bg-slate-900/[0.06] text-[#64748b]"
                    title="收起副驾抽屉 (Esc / Ctrl+/)"
                  >
                    <X className="w-4 h-4" />
                  </button>
                </div>
              </div>

              {/* Active Context Banner */}
              <div className="px-3.5 py-2 bg-[#0071e3]/[0.04] border-b border-slate-900/[0.06] flex flex-wrap items-center gap-1.5 text-[11px]">
                <span className="px-2 py-0.5 rounded-full bg-white border border-slate-900/[0.08] text-[#14171f] font-medium">
                  工程：{activeProject.name.slice(0, 14)}
                </span>
                {lockedTargetPlot ? (
                  <span className="ud-tabular px-2 py-0.5 rounded-full bg-emerald-500/12 text-emerald-800 font-semibold">
                    靶向：{lockedTargetPlot.name} (FAR{" "}
                    {Number(lockedTargetPlot.far ?? 0).toFixed(2)})
                  </span>
                ) : (
                  <span className="ud-tabular px-2 py-0.5 rounded-full bg-slate-900/[0.05] text-[#475569]">
                    已加载 {fusedPlots.length} 个重点更新单元
                  </span>
                )}
              </div>

              {/* Messages Stream */}
              <div className="flex-1 overflow-y-auto p-3.5 space-y-3">
                {messages.map((msg) => (
                  <div
                    key={msg.id}
                    className={`flex flex-col ${
                      msg.role === "user" ? "items-end" : "items-start"
                    }`}
                  >
                    <div className="flex items-center gap-1.5 mb-1 px-1 text-[10.5px] text-[#64748b]">
                      <span>
                        {msg.role === "user" ? "规划师提问" : "UltimateDESIGN 副驾"}
                      </span>
                      <span>·</span>
                      <span className="ud-tabular">{msg.timestamp}</span>
                      {msg.stage_label && (
                        <span className="px-1.5 py-0.2 rounded-md bg-slate-900/[0.05] text-[#475569]">
                          {msg.stage_label}
                        </span>
                      )}
                    </div>

                    <div
                      className={`max-w-[92%] rounded-2xl px-3.5 py-2.5 text-[12.5px] leading-relaxed whitespace-pre-wrap ${
                        msg.role === "user"
                          ? "bg-[#0071e3] text-white rounded-br-xs shadow-xs"
                          : "bg-[#f6f7f9] text-[#14171f] border border-slate-900/[0.075] rounded-bl-xs"
                      }`}
                    >
                      {msg.content ||
                        (msg.streaming ? "正在检索法规库并推演空间策略…" : "")}
                    </div>

                    {/* Hybrid RAG Legal Citations Badges */}
                    {msg.citations && msg.citations.length > 0 && (
                      <div className="mt-1.5 max-w-[92%] space-y-1">
                        {msg.citations.map((cit, cIdx) => (
                          <div
                            key={`${msg.id}-cit-${cIdx}`}
                            className="flex items-start gap-1.5 px-2.5 py-1.5 rounded-xl bg-violet-500/[0.07] border border-violet-500/20 text-[11px] text-[#14171f]"
                          >
                            <BookOpen className="w-3.5 h-3.5 text-violet-600 shrink-0 mt-0.5" />
                            <div className="min-w-0">
                              <div className="font-semibold text-violet-900 truncate">
                                {cit.source} {cit.clause ? `· ${cit.clause}` : ""}
                              </div>
                              {cit.snippet && (
                                <div className="text-[10.5px] text-[#475569] line-clamp-2">
                                  {cit.snippet}
                                </div>
                              )}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
                <div ref={chatEndRef} />
              </div>

              {/* Quick Prompts & Input Box */}
              <div className="p-3 border-t border-slate-900/[0.075] bg-[#f6f7f9]/70 space-y-2">
                <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
                  {QUICK_COPILOT_PROMPTS.map((qp, idx) => (
                    <button
                      key={idx}
                      type="button"
                      onClick={() => handleSendCopilot(qp)}
                      disabled={copilotStreaming}
                      className="ud-btn-press shrink-0 px-2.5 py-1 rounded-full bg-white hover:bg-[#0071e3]/10 border border-slate-900/10 text-[11px] text-[#14171f]"
                    >
                      {qp.slice(0, 18)}…
                    </button>
                  ))}
                </div>

                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    handleSendCopilot();
                  }}
                  className="flex items-center gap-2"
                >
                  <input
                    type="text"
                    value={copilotInput}
                    onChange={(e) => setCopilotInput(e.target.value)}
                    placeholder="询问规划法规、地块容积率核算或更新策略…"
                    className="flex-1 px-3 py-2 rounded-xl bg-white border border-slate-900/12 text-[12.5px] text-[#14171f]"
                  />
                  <button
                    type="submit"
                    disabled={copilotStreaming || !copilotInput.trim()}
                    className="ud-btn-press px-3.5 py-2 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] disabled:opacity-50 text-white text-[12px] font-semibold flex items-center gap-1"
                  >
                    {copilotStreaming ? (
                      <Loader2 className="w-4 h-4 animate-spin" />
                    ) : (
                      <Send className="w-4 h-4" />
                    )}
                  </button>
                </form>
              </div>
            </aside>
          )}
        </div>

        {/* Floating Bottom-Left Background Task Tray (rendered ONLY while jobs are running or user opens tray) */}
        {(runningJobsCount > 0 || jobTrayExpanded) && (
          <div ref={jobTrayContainerRef} className="fixed bottom-3.5 left-3.5 z-40">
            {!jobTrayExpanded ? (
              <button
                type="button"
                onClick={() => setJobTrayExpanded(true)}
                style={{ backgroundColor: "rgba(255, 255, 255, 0.96)" }}
                className="ud-glass-panel ud-btn-press flex items-center gap-2.5 px-3.5 py-2 rounded-full text-[12px] font-semibold text-[#14171f] hover:border-[#0071e3]/35"
              >
                <span className="relative flex h-2.5 w-2.5 shrink-0">
                  <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-[#0071e3] opacity-75" />
                  <span className="relative inline-flex rounded-full h-2.5 w-2.5 bg-[#0071e3]" />
                </span>
                <Loader2 className="w-3.5 h-3.5 text-[#0071e3] animate-spin" />
                <span className="ud-tabular">后台作业队列 ({jobs.length})</span>
                <span className="ud-tabular px-2 py-0.5 rounded-full bg-[#0071e3] text-white text-[10px] font-bold">
                  {runningJobsCount} 运行中
                </span>
              </button>
            ) : (
              <div
                style={{ backgroundColor: "rgba(255, 255, 255, 0.97)" }}
                className="ud-glass-panel ud-popover-enter-up w-[448px] max-w-[calc(100vw-28px)] rounded-2xl p-3.5 space-y-2.5"
              >
              <div className="flex items-center justify-between pb-2 border-b border-slate-900/[0.075]">
                <div className="flex items-center gap-2">
                  <span className="relative flex h-2.5 w-2.5">
                    {runningJobsCount > 0 && (
                      <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-[#0071e3] opacity-75" />
                    )}
                    <span
                      className={`relative inline-flex rounded-full h-2.5 w-2.5 ${
                        runningJobsCount > 0 ? "bg-[#0071e3]" : "bg-emerald-500"
                      }`}
                    />
                  </span>
                  <Activity className="w-4 h-4 text-[#0071e3]" />
                  <span className="text-[12.5px] font-bold text-[#14171f]">
                    异步工程交付与云端生图队列
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => setJobTrayExpanded(false)}
                  className="ud-btn-press p-1 rounded-lg hover:bg-slate-900/[0.06] text-[#64748b]"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              {jobs.length === 0 ? (
                <div className="py-5 text-center text-[12px] text-[#64748b]">
                  当前暂无运行中的后台编译或生图作业（AI 效果图 / Word 导则 / AutoCAD DXF / A3 图册）
                </div>
              ) : (
                <div className="max-h-[248px] overflow-y-auto space-y-2 pr-1">
                  {jobs.slice(0, 10).map((job: BackgroundJob) => {
                    const jid = job.id || job.job_id || "job";
                    const title =
                      job.title ||
                      job.name ||
                      job.type ||
                      job.job_type ||
                      "规划后台作业";
                    const targetPath =
                      job.output_path ||
                      job.artifact_path ||
                      job.result?.output_path ||
                      job.result?.file_path ||
                      "";
                    const pct = Math.max(
                      0,
                      Math.min(
                        100,
                        Math.round(
                          (job.progress || 0) * (job.progress <= 1 ? 100 : 1)
                        )
                      )
                    );
                    const isRunning =
                      job.status === "running" || job.status === "queued";

                    return (
                      <div
                        key={jid}
                        className="p-2.5 rounded-xl bg-white border border-slate-900/[0.075] space-y-1.5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[12px] font-semibold text-[#14171f] truncate flex items-center gap-1.5">
                            {isRunning && (
                              <span className="w-1.5 h-1.5 rounded-full bg-[#0071e3] animate-pulse shrink-0" />
                            )}
                            <span className="truncate">{title}</span>
                          </span>
                          <span
                            className={`ud-tabular px-2 py-0.5 rounded-full text-[10px] font-bold shrink-0 ${
                              job.status === "succeeded"
                                ? "bg-emerald-500/12 text-emerald-800"
                                : job.status === "failed"
                                ? "bg-red-500/12 text-red-800"
                                : "bg-[#0071e3]/12 text-[#0071e3]"
                            }`}
                          >
                            {job.status === "succeeded"
                              ? "已完成"
                              : job.status === "failed"
                              ? "异常"
                              : `${pct}%`}
                          </span>
                        </div>

                        <div className="w-full h-1.5 rounded-full bg-slate-900/[0.07] overflow-hidden">
                          <div
                            className={`h-full transition-all duration-300 ${
                              job.status === "succeeded"
                                ? "bg-emerald-500"
                                : job.status === "failed"
                                ? "bg-red-500"
                                : "bg-[#0071e3]"
                            }`}
                            style={{
                              width: `${
                                job.status === "succeeded" ? 100 : pct
                              }%`,
                            }}
                          />
                        </div>

                        <div className="flex items-center justify-between text-[11px] text-[#64748b]">
                          <span className="truncate max-w-[220px]">
                            {job.message || "任务已纳入本地后台线程池监管"}
                          </span>
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() =>
                                setActiveLogJobId(
                                  activeLogJobId === jid ? null : jid
                                )
                              }
                              className="ud-btn-press px-2 py-0.5 rounded-md bg-slate-900/[0.05] hover:bg-slate-900/10 text-[#14171f] font-medium"
                            >
                              日志
                            </button>
                            {targetPath && (
                              <button
                                type="button"
                                onClick={() => openInExplorer(targetPath)}
                                className="ud-btn-press flex items-center gap-1 px-2 py-0.5 rounded-md bg-[#0071e3]/10 hover:bg-[#0071e3]/18 text-[#0071e3] font-semibold"
                              >
                                <FolderOpen className="w-3 h-3" />
                                <span>在资源管理器中定位</span>
                              </button>
                            )}
                          </div>
                        </div>

                        {activeLogJobId === jid && (
                          <div className="mt-1.5 p-2 rounded-lg bg-[#14171f] text-[#f6f7f9] font-mono text-[10.5px] max-h-[110px] overflow-y-auto space-y-0.5">
                            {(
                              liveJobLogs[jid] ||
                              job.logs || ["正在连接实时 SSE 任务日志流…"]
                            ).map((ln, lIdx) => (
                              <div key={lIdx}>{ln}</div>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
              </div>
            )}
          </div>
        )}
      </div>

      {/* System & API Keys Configuration Modal (Spring Frosted Choreography + Accessible Focus Trap) */}
      {settingsOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="系统模型与生图密钥设置"
          onClick={() => setSettingsOpen(false)}
          onKeyDown={(e) => trapFocusOnKeyDown(e, settingsDialogRef.current)}
          className="ud-modal-backdrop fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4"
        >
          <div
            ref={settingsDialogRef}
            tabIndex={-1}
            onClick={(e) => e.stopPropagation()}
            className="ud-card ud-modal-panel w-full max-w-[624px] max-h-[88vh] flex flex-col overflow-hidden outline-none"
          >
            {/* Sticky Modal Header */}
            <div className="shrink-0 px-6 pt-5 pb-3.5 border-b border-slate-900/[0.075] bg-white flex items-center justify-between">
              <div className="flex items-center gap-3">
                <div className="w-9 h-9 rounded-xl bg-[#0071e3]/10 text-[#0071e3] flex items-center justify-center">
                  <Cpu className="w-5 h-5" />
                </div>
                <div>
                  <h2 className="text-[16px] font-bold tracking-[-0.01em] text-[#14171f]">
                    系统模型与生图密钥设置
                  </h2>
                  <p className="text-[12px] text-[#64748b]">
                    密钥仅加密掩码保存在本机 · 不填密钥也可全流程离线演示
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <kbd className="hidden sm:inline-block px-1.5 py-0.5 rounded-md bg-[#f6f7f9] border border-slate-900/[0.08] text-[10px] font-mono text-[#64748b]">
                  Esc
                </kbd>
                <button
                  type="button"
                  onClick={() => setSettingsOpen(false)}
                  className="ud-btn-press p-1.5 rounded-lg hover:bg-slate-900/[0.06] text-[#64748b]"
                >
                  <X className="w-5 h-5" />
                </button>
              </div>
            </div>

            <form
              onSubmit={handleSaveSettings}
              className="flex-1 min-h-0 flex flex-col overflow-hidden"
            >
              <div className="flex-1 min-h-0 overflow-y-auto px-6 py-4 space-y-3.5">
                {/* Engine Status Summary Pills */}
                <div className="grid grid-cols-3 gap-2.5">
                  <div className="p-2.5 rounded-xl bg-[#f6f7f9] border border-slate-900/[0.06]">
                    <div className="text-[11px] text-[#64748b]">DuckDB Spatial</div>
                    <div className="ud-tabular text-[12.5px] font-bold text-emerald-700 flex items-center gap-1 mt-0.5">
                      <ShieldCheck className="w-3.5 h-3.5 shrink-0" />
                      <span className="truncate">
                        {enginesHud?.duckdb_version || "v1.5+ SIMD 就绪"}
                      </span>
                    </div>
                  </div>
                  <div className="p-2.5 rounded-xl bg-[#f6f7f9] border border-slate-900/[0.06]">
                    <div className="text-[11px] text-[#64748b]">rustworkx 图算力</div>
                    <div className="text-[12.5px] font-bold text-emerald-700 mt-0.5">
                      全路网并行就绪
                    </div>
                  </div>
                  <div className="p-2.5 rounded-xl bg-[#f6f7f9] border border-slate-900/[0.06]">
                    <div className="text-[11px] text-[#64748b]">Hybrid RAG 法规库</div>
                    <div className="text-[12.5px] font-bold text-[#0071e3] mt-0.5">
                      只读保护已启用
                    </div>
                  </div>
                </div>
              {/* Group 1: LLM Reasoning Engine */}
              <div className="p-3.5 rounded-2xl bg-[#f6f7f9]/85 border border-slate-900/[0.07] space-y-2.5">
                <div className="text-[12.5px] font-bold text-[#14171f] flex items-center gap-1.5">
                  <Bot className="w-4 h-4 text-[#0071e3]" />
                  <span>规划推演与副驾大模型 (LLM)</span>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block text-[11.5px] font-semibold text-[#14171f] mb-1">
                      大模型服务商
                    </label>
                    <select
                      data-testid="settings-llm-provider"
                      value={settingsForm.llm_provider || "deepseek"}
                      onChange={(e) => {
                        const nextProvider = e.target.value;
                        setSettingsForm((s) => {
                          if (nextProvider === "ollama") {
                            return {
                              ...s,
                              llm_provider: nextProvider,
                              llm_base_url:
                                "http://127.0.0.1:11434/v1/chat/completions",
                              llm_model:
                                !s.llm_model || s.llm_model.startsWith("deepseek")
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
                                !s.llm_model || s.llm_model.includes(":")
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
                      className="w-full px-3 py-2 rounded-xl bg-white border border-slate-900/12 text-[12.5px] text-[#14171f]"
                    >
                      <option value="deepseek">DeepSeek (OpenAI 兼容)</option>
                      <option value="openai">OpenAI / 兼容接口</option>
                      <option value="qwen">阿里通义千问 DashScope</option>
                      <option value="ollama">本地 Ollama 离线推理</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-[11.5px] font-semibold text-[#14171f] mb-1">
                      模型名称 (Model ID)
                    </label>
                    <input
                      type="text"
                      value={settingsForm.llm_model || ""}
                      onChange={(e) =>
                        setSettingsForm((s) => ({
                          ...s,
                          llm_model: e.target.value,
                        }))
                      }
                      placeholder="deepseek-chat"
                      className="w-full px-3 py-2 rounded-xl bg-white border border-slate-900/12 text-[12.5px] text-[#14171f]"
                    />
                  </div>
                </div>

                <div>
                  <label className="block text-[11.5px] font-semibold text-[#14171f] mb-1">
                    API Base URL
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
                    className="w-full px-3 py-2 rounded-xl bg-white border border-slate-900/12 text-[12.5px] text-[#14171f]"
                  />
                </div>

                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="block text-[11.5px] font-semibold text-[#14171f]">
                      API Key 密钥{" "}
                      {settingsForm.llm_api_key_masked && (
                        <span className="text-[11px] text-emerald-700 font-normal">
                          (已配置: {settingsForm.llm_api_key_masked})
                        </span>
                      )}
                    </label>
                    <a
                      href={
                        settingsForm.llm_provider === "ollama"
                          ? "https://ollama.com/download"
                          : "https://platform.deepseek.com/api_keys"
                      }
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 text-[11px] text-[#0071e3] hover:underline"
                    >
                      <span>
                        {settingsForm.llm_provider === "ollama"
                          ? "本地 Ollama 无需 Key（留空保存即可）"
                          : "获取 DeepSeek Key"}
                      </span>
                      <ExternalLink className="w-3 h-3" />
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
                    placeholder="输入新密钥以更新（留空则保持既有密钥不变）"
                    className="w-full px-3 py-2 rounded-xl bg-white border border-slate-900/12 text-[12.5px] text-[#14171f]"
                  />
                </div>
              </div>

              {/* Group 2: AI Image Generation Engine Card with 1-Click UrbanDraw Preset */}
              <div className="p-4 rounded-2xl bg-[#0071e3]/[0.038] border border-[#0071e3]/20 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="text-[12.5px] font-bold text-[#14171f] flex items-center gap-1.5">
                    <Sparkles className="w-4 h-4 text-[#0071e3]" />
                    <span>AI 规划效果图生图引擎（云端免显卡 / 本地双轨）</span>
                  </div>
                  <button
                    type="button"
                    data-testid="test-image-conn-btn"
                    onClick={handleTestImageConnection}
                    disabled={imageTesting}
                    className="ud-btn-press px-3 py-1 rounded-lg bg-white hover:bg-[#0071e3]/10 border border-[#0071e3]/30 text-[11.5px] font-semibold text-[#0071e3] flex items-center gap-1.5 shadow-2xs"
                  >
                    {imageTesting ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <Zap className="w-3.5 h-3.5" />
                    )}
                    <span>测试连接</span>
                  </button>
                </div>

                <div>
                  <label className="block text-[11.5px] font-semibold text-[#14171f] mb-1">
                    首选生图方式
                  </label>
                  <select
                    data-testid="settings-image-provider"
                    value={settingsForm.image_provider || "auto"}
                    onChange={(e) =>
                      setSettingsForm((s) => ({
                        ...s,
                        image_provider: e.target.value,
                      }))
                    }
                    className="w-full px-3 py-2 rounded-xl bg-white border border-slate-900/12 text-[12.5px] text-[#14171f]"
                  >
                    <option value="auto">
                      ✨ 自动选择（推荐：已填密钥用云端生图，否则用本地 SD / 离线兜底）
                    </option>
                    <option value="gemini">
                      🌐 Gemini / UrbanDraw 云端生图（免显卡，支持白模与实景多图参考）
                    </option>
                    <option value="sd_webui">
                      🖥️ 本地 Stable Diffusion WebUI（需本机独显运行 :7860）
                    </option>
                    <option value="offline">
                      📦 仅用内置离线概念合成（无网络 / 零密钥课堂演示）
                    </option>
                  </select>
                </div>

                {(settingsForm.image_provider === "auto" ||
                  settingsForm.image_provider === "gemini" ||
                  !settingsForm.image_provider) && (
                  <>
                    <div>
                      <div className="flex flex-wrap items-center justify-between gap-1 mb-1">
                        <label className="block text-[11.5px] font-semibold text-[#14171f]">
                          生图密钥（支持 UrbanDraw 个人密钥或 Google AI Studio Key）{" "}
                          {settingsForm.gemini_api_key_masked && (
                            <span className="text-[11px] text-emerald-700 font-normal">
                              (已配置: {settingsForm.gemini_api_key_masked})
                            </span>
                          )}
                        </label>
                        <div className="flex items-center gap-2.5">
                          <a
                            href={URBANDRAW_CLOUD_URL}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 text-[11px] font-semibold text-[#0071e3] hover:underline"
                          >
                            <span>获取 UrbanDraw 密钥</span>
                            <ExternalLink className="w-3 h-3" />
                          </a>
                          <a
                            href="https://aistudio.google.com/apikey"
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 text-[11px] text-[#64748b] hover:text-[#0071e3] hover:underline"
                          >
                            <span>Google 官方 Key</span>
                            <ExternalLink className="w-3 h-3" />
                          </a>
                        </div>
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
                        placeholder="粘贴 ud_live_xxxx... 或 AIzaSy...（留空保持既有密钥不变）"
                        className="w-full px-3 py-2 rounded-xl bg-white border border-slate-900/12 text-[12.5px] text-[#14171f]"
                      />
                    </div>

                    <div className="space-y-1.5">
                      <div className="flex flex-wrap items-center justify-between gap-1.5">
                        <label className="block text-[11.5px] font-semibold text-[#14171f]">
                          生图接口地址
                        </label>

                        {/* 1-Click Endpoint Preset Pills */}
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
                            className={`ud-btn-press inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-semibold border ${
                              isUrbanDrawPresetActive
                                ? "bg-[#0071e3] text-white border-[#0071e3] shadow-2xs"
                                : "bg-white hover:bg-[#0071e3]/10 text-[#0071e3] border-[#0071e3]/30"
                            }`}
                            title="一键填入 UrbanDraw 云端生图工作台地址 https://draw.239020.xyz"
                          >
                            {isUrbanDrawPresetActive ? (
                              <Check className="w-3 h-3" />
                            ) : (
                              <Sparkles className="w-3 h-3" />
                            )}
                            <span>一键填入 draw.239020.xyz</span>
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
                            className={`ud-btn-press inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium border ${
                              isGoogleDefaultActive
                                ? "bg-slate-800 text-white border-slate-800"
                                : "bg-white hover:bg-slate-900/[0.05] text-[#475569] border-slate-900/12"
                            }`}
                            title="恢复 Google 官方默认接口地址 https://generativelanguage.googleapis.com"
                          >
                            <RotateCcw className="w-2.5 h-2.5" />
                            <span>Google 官方默认</span>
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
                        className="w-full px-3 py-2 rounded-xl bg-white border border-slate-900/12 text-[12.5px] font-mono text-[#14171f]"
                      />
                      {geminiNeedsNewKeyForHost && (
                        <div
                          data-testid="gemini-host-change-warning"
                          className="p-2.5 rounded-xl bg-amber-500/12 border border-amber-500/30 text-[11px] font-medium text-amber-950"
                        >
                          已切换生图接口主机：为防止原站点的已存密钥发送到新地址，请输入新站点的密钥后再测试连接；若直接留空保存，原站点旧密钥将被自动清除。
                        </div>
                      )}
                    </div>

                    <div>
                      <label className="block text-[11.5px] font-semibold text-[#14171f] mb-1">
                        默认出图画质档位
                      </label>
                      <select
                        data-testid="settings-gemini-model"
                        value={
                          settingsForm.gemini_image_model ||
                          "gemini-nano-banana-2.1"
                        }
                        onChange={(e) =>
                          setSettingsForm((s) => ({
                            ...s,
                            gemini_image_model: e.target.value,
                          }))
                        }
                        className="w-full px-3 py-2 rounded-xl bg-white border border-slate-900/12 text-[12.5px] text-[#14171f]"
                      >
                        <option value="gemini-nano-banana-2.1">
                          ⚡ 标准主力 · Gemini Nano Banana 2.1（推荐，速度快且宽幅无拼缝）
                        </option>
                        <option value="gemini-3-pro-image">
                          🏛️ 终期精绘 · Gemini 3 Pro Image（复杂立面细节与中文字牌最强）
                        </option>
                      </select>
                    </div>
                  </>
                )}

                {/* Crisp Connection Test Banner with Latency & ¥ Balance Badges */}
                {imageTestFeedback && (
                  <div
                    data-testid="image-test-feedback"
                    className={`p-2.5 rounded-xl border text-[11.5px] font-medium flex flex-wrap items-center justify-between gap-2 ${
                      imageTestFeedback.ok
                        ? "bg-emerald-500/10 border-emerald-500/25 text-emerald-900"
                        : "bg-amber-500/12 border-amber-500/25 text-amber-950"
                    }`}
                  >
                    <div className="flex items-center gap-1.5 min-w-0 flex-1">
                      <span className="shrink-0">
                        {imageTestFeedback.ok ? "✅" : "💡"}
                      </span>
                      <span className="break-words">
                        {imageTestFeedback.message}
                      </span>
                    </div>

                    {(typeof imageTestFeedback.latencyMs === "number" ||
                      Boolean(imageTestFeedback.balanceYuan)) && (
                      <div className="flex items-center gap-1.5 shrink-0">
                        {imageTestFeedback.balanceYuan && (
                          <span className="ud-tabular inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-white/95 border border-emerald-600/25 text-emerald-800 text-[11px] font-bold shadow-2xs">
                            <Wallet className="w-3 h-3 text-emerald-600" />
                            <span>余额 ¥{imageTestFeedback.balanceYuan}</span>
                          </span>
                        )}
                        {typeof imageTestFeedback.latencyMs === "number" &&
                          imageTestFeedback.latencyMs > 0 && (
                            <span className="ud-tabular inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-white/95 border border-slate-900/10 text-[#14171f] text-[11px] font-semibold shadow-2xs">
                              <Zap className="w-3 h-3 text-[#0071e3]" />
                              <span>{imageTestFeedback.latencyMs} ms</span>
                            </span>
                          )}
                      </div>
                    )}
                  </div>
                )}

                <details className="pt-0.5 text-[11.5px] text-[#475569]">
                  <summary className="cursor-pointer font-semibold hover:text-[#14171f] select-none">
                    本地 Stable Diffusion WebUI 端口（可选，无独显无需修改）
                  </summary>
                  <div className="mt-2">
                    <label className="block text-[11px] font-semibold text-[#64748b] mb-0.5">
                      本地 Stable Diffusion WebUI 地址
                    </label>
                    <input
                      type="text"
                      value={settingsForm.sd_api_url || ""}
                      onChange={(e) =>
                        setSettingsForm((s) => ({
                          ...s,
                          sd_api_url: e.target.value,
                        }))
                      }
                      placeholder="http://127.0.0.1:7860"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-white border border-slate-900/12 text-[12px] font-mono text-[#14171f]"
                    />
                  </div>
                </details>
              </div>

              {/* Group 3: Streetview AK & Student Titleblock */}
              <div className="p-3.5 rounded-2xl bg-[#f6f7f9]/85 border border-slate-900/[0.07] space-y-3">
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="block text-[11.5px] font-semibold text-[#14171f]">
                      百度地图开放平台街景 AK (BYOK 自带密钥){" "}
                      {settingsForm.baidu_ak_masked && (
                        <span className="text-[11px] text-emerald-700 font-normal">
                          (已配置: {settingsForm.baidu_ak_masked})
                        </span>
                      )}
                    </label>
                    <a
                      href="https://lbsyun.baidu.com/apiconsole/key"
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 text-[11px] text-[#0071e3] hover:underline"
                    >
                      <span>申请百度服务端 AK</span>
                      <ExternalLink className="w-3 h-3" />
                    </a>
                  </div>
                  <input
                    type="password"
                    value={settingsForm.baidu_ak || ""}
                    onChange={(e) =>
                      setSettingsForm((s) => ({ ...s, baidu_ak: e.target.value }))
                    }
                    placeholder="可选：用于在线抓取自定义基地实景街景切片"
                    className="w-full px-3 py-2 rounded-xl bg-white border border-slate-900/12 text-[12.5px] text-[#14171f]"
                  />
                </div>

                <div className="pt-2 border-t border-slate-900/[0.06] space-y-2">
                  <div className="text-[11.5px] font-bold text-[#14171f]">
                    🎓 城乡规划课程设计图签信息（仅保存在本机，自动注入 A3 图框与 Word 报告）
                  </div>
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
                      placeholder="学生姓名（如：张规划）"
                      className="px-2.5 py-1.5 rounded-lg bg-white border border-slate-900/12 text-[12px] text-[#14171f]"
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
                      placeholder="学号 / 组号"
                      className="px-2.5 py-1.5 rounded-lg bg-white border border-slate-900/12 text-[12px] text-[#14171f]"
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
                      placeholder="院校院系（如：XX大学建筑与城乡规划学院）"
                      className="px-2.5 py-1.5 rounded-lg bg-white border border-slate-900/12 text-[12px] text-[#14171f]"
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
                      placeholder="课程名称（如：城市更新专题设计）"
                      className="px-2.5 py-1.5 rounded-lg bg-white border border-slate-900/12 text-[12px] text-[#14171f]"
                    />
                  </div>
                </div>
              </div>

              </div>

              {/* Sticky Footer: Feedback + Always-Visible Close & Save Actions */}
              <div className="shrink-0 px-6 py-3.5 border-t border-slate-900/[0.075] bg-[#f6f7f9]/95 flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0 flex-1">
                  {settingsFeedback ? (
                    <div
                      title={settingsFeedback}
                      className={`px-2.5 py-1.5 rounded-lg border text-[11.5px] font-medium line-clamp-2 ${
                        settingsFeedback.startsWith("保存失败")
                          ? "bg-red-500/10 border-red-500/25 text-red-700"
                          : "bg-[#0071e3]/10 border-[#0071e3]/20 text-[#0071e3]"
                      }`}
                    >
                      {settingsFeedback}
                    </div>
                  ) : (
                    <div className="text-[11.5px] text-[#64748b] truncate">
                      配置仅加密掩码保存至 ~/.ultimatedesign/config.json
                    </div>
                  )}
                </div>

                <div className="flex items-center gap-2 shrink-0">
                  <button
                    type="button"
                    onClick={() => setSettingsOpen(false)}
                    className="ud-btn-press px-4 py-2 rounded-xl bg-slate-900/[0.07] hover:bg-slate-900/12 text-[12.5px] font-semibold text-[#14171f]"
                  >
                    关闭
                  </button>
                  <button
                    type="submit"
                    data-testid="settings-save-btn"
                    disabled={settingsSaving}
                    className="ud-btn-press px-4 py-2 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] text-white text-[12.5px] font-semibold flex items-center gap-1.5 shadow-xs"
                  >
                    {settingsSaving && <Loader2 className="w-4 h-4 animate-spin" />}
                    <span>保存配置</span>
                  </button>
                </div>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};

export default AppShell;
