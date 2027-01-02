import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  CircleDashed,
  Cpu,
  Loader2,
  Menu,
  Plus,
  RefreshCw,
  Send,
  Settings,
  Sparkles,
  Trash2,
  Wallet,
  X,
} from "lucide-react";
import { AppleButton } from "../ui";
import { MarkdownMessage } from "../ui/MarkdownMessage";
import {
  apiDelete,
  apiGet,
  getUrbanDrawTextModels,
  pullUrbanDrawChatSync,
  streamSSE,
} from "../../services/apiClient";
import { STAGE_MATRIX, useStudioStore } from "../../store/useStudioStore";
import { AgentSessionPane } from "../../features/harness/AgentSessionPane";
import type { WorkstationSection } from "../../features/harness/workspaceState";
import type { CopilotCitation, CopilotMessage } from "../../types/api";
import { useLayoutStore } from "../../store/layoutStore";
import { ResizableSplitter } from "./ResizableSplitter";
import { openHarnessLedgerInSettings } from "./HarnessLedgerSection";
import {
  FALLBACK_TEXT_MODELS,
  canonicalizeTextModelId,
  formatModelShortName,
  formatTokenBreakdownParts,
  getModelThinkingSpec,
  getThinkingOption,
  normalizeLegacyTokUnit,
  normalizeTextModelCatalog,
  normalizeTokenUsage,
  reconcileThinkingLevel,
  type TextModelCatalogItem,
} from "../../utils/textModelCatalog";

const COPILOT_WIDTH_STORAGE_KEY = "ud.copilotWidth.v1";

function readCopilotWidth(): number {
  try {
    const raw = typeof window !== "undefined" ? Number(window.localStorage.getItem(COPILOT_WIDTH_STORAGE_KEY)) : NaN;
    if (Number.isFinite(raw)) return Math.min(640, Math.max(320, Math.round(raw)));
  } catch {
    // Ignore storage restrictions.
  }
  return 384;
}

function writeCopilotWidth(width: number): void {
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(COPILOT_WIDTH_STORAGE_KEY, String(Math.round(width)));
    }
  } catch {
    // Ignore storage restrictions.
  }
}

const QUICK_COPILOT_PROMPTS = [
  "分析当前地块的空间短板与控规边界",
  "查询 GB 50180 日照与绿地率强制条款",
  "提出三方利益平衡的容积率奖励建议",
  "核查历史风貌街区的限高与退界要求",
];

const HARNESS_HANDOFF_ACTIONS: Array<{ section: WorkstationSection; label: string; ariaLabel: string }> = [
  { section: "orchestrator", label: "智能编排", ariaLabel: "转入规划工作站·编排总控" },
  { section: "solvers", label: "专业求解", ariaLabel: "转入规划工作站·专业求解" },
  { section: "massing", label: "体块推敲", ariaLabel: "转入规划工作站·体块推敲" },
  { section: "delivery", label: "成果交付", ariaLabel: "转入规划工作站·成果交付" },
];

type ActivePopover = "model" | "account" | null;

function formatBalanceBadge(balanceYuan: string | null | undefined): string {
  const raw = String(balanceYuan ?? "").trim();
  if (!raw || !/^-?\d+(?:\.\d{1,4})?$/.test(raw)) return "";
  return `¥${raw}`;
}

function resolveAvatarInitial(
  username?: string | null,
  emailMasked?: string | null,
): string {
  const src = String(username || emailMasked || "").trim();
  if (!src) return "极";
  return src.slice(0, 1).toUpperCase();
}

export function CopilotPane({ docked = false, activeInDock = true }: { docked?: boolean; activeInDock?: boolean } = {}) {
  const {
    activeStageCode, activeStudio, activeProjectId, projects, fusedPlots,
    copilotOpen, setCopilotOpen, inspectorOpen, lockedTargetPlot, requestOpenHarness,
    setSettingsOpen, openUrbanDrawRecharge, urbanDrawSession, urbanDrawWallet,
    refreshUrbanDrawState,
  } = useStudioStore();
  const auxWidth = useLayoutStore((s) => s.auxWidth);
  const sidebarWidth = useLayoutStore((s) => s.sidebarWidth);
  const sidebarCollapsed = useLayoutStore((s) => s.sidebarCollapsed);
  const effectiveOpen = docked ? activeInDock : copilotOpen;

  const [copilotMode, setCopilotMode] = useState<"rag" | "agent">("agent");
  const [visitedAgentMode, setVisitedAgentMode] = useState(true);
  const [messages, setMessages] = useState<CopilotMessage[]>([]);
  const [copilotInput, setCopilotInput] = useState("");
  const [copilotStreaming, setCopilotStreaming] = useState(false);
  const [notice, setNotice] = useState("");
  const [clearing, setClearing] = useState(false);
  const [tempChat, setTempChat] = useState(false);
  const [agentNewSessionNonce, setAgentNewSessionNonce] = useState(0);
  const [queuedAgentPrompt, setQueuedAgentPrompt] = useState<{ text: string; nonce: number } | null>(null);

  // Live official per-model thinking catalog (falls back cleanly offline)
  const [textModelCatalog, setTextModelCatalog] = useState<TextModelCatalogItem[]>(() =>
    normalizeTextModelCatalog(FALLBACK_TEXT_MODELS),
  );
  const [selectedModel, setSelectedModel] = useState<string>("gemini-helium");
  const [thinkingLevel, setThinkingLevel] = useState<string | null>(() => {
    const spec = getModelThinkingSpec("gemini-helium", FALLBACK_TEXT_MODELS);
    return reconcileThinkingLevel(spec, spec?.default_thinking_level ?? "high");
  });

  // Minimal Gemini-style top chrome overlays (solid --surface-paper, no glass-on-glass)
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerSettingsOpen, setDrawerSettingsOpen] = useState(false);
  const [activePopover, setActivePopover] = useState<ActivePopover>(null);
  const [syncingNow, setSyncingNow] = useState(false);

  const [copilotWidth, setCopilotWidth] = useState<number>(readCopilotWidth);
  const [viewportWidth, setViewportWidth] = useState<number>(() =>
    typeof window !== "undefined" ? window.innerWidth : 1440,
  );

  useEffect(() => {
    const onResize = () => setViewportWidth(window.innerWidth);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const floatingReserve =
    (sidebarCollapsed ? 76 : sidebarWidth + 20) +
    (inspectorOpen && viewportWidth >= 1280 ? auxWidth + 20 : 20);
  const maxFloatingCopilotWidth = Math.max(320, Math.min(640, viewportWidth - floatingReserve - 16));
  const clampedCopilotWidth = Math.min(maxFloatingCopilotWidth, Math.max(320, copilotWidth));

  const copilotAbortRef = useRef<AbortController | null>(null);
  const chatEndRef = useRef<HTMLDivElement | null>(null);
  const panelRef = useRef<HTMLElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const modelPopoverRef = useRef<HTMLDivElement | null>(null);
  const modelTriggerRef = useRef<HTMLButtonElement | null>(null);
  const accountPopoverRef = useRef<HTMLDivElement | null>(null);
  const accountTriggerRef = useRef<HTMLButtonElement | null>(null);
  const hydrated = useRef(false);
  const sending = useRef(false);
  const selectedModelRef = useRef(selectedModel);
  selectedModelRef.current = selectedModel;

  useEffect(() => () => copilotAbortRef.current?.abort(), []);

  // Automatically switch to unified Agent mode and queue prompts even if AgentSessionPane was inactive/in RAG mode
  useEffect(() => {
    const onSendPrompt = (event: Event) => {
      setVisitedAgentMode(true);
      setCopilotMode("agent");
      const detail = (event as CustomEvent<{ prompt?: string }>).detail;
      const prompt = typeof detail?.prompt === "string" ? detail.prompt.trim() : "";
      if (prompt) {
        setQueuedAgentPrompt({ text: prompt, nonce: Date.now() + Math.random() });
      }
    };
    const onOpenKickoff = () => {
      setVisitedAgentMode(true);
      setCopilotMode("agent");
    };
    window.addEventListener("ud:send-agent-prompt", onSendPrompt);
    window.addEventListener("ud:open-ai-kickoff", onOpenKickoff);
    return () => {
      window.removeEventListener("ud:send-agent-prompt", onSendPrompt);
      window.removeEventListener("ud:open-ai-kickoff", onOpenKickoff);
    };
  }, []);

  // Fetch live official text model catalog lazily when assistant opens (never refetch on model switch)
  useEffect(() => {
    if (!effectiveOpen || typeof getUrbanDrawTextModels !== "function") return;
    let alive = true;
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : undefined;
    void getUrbanDrawTextModels(ctrl?.signal)
      .then((res) => {
        if (!alive) return;
        if (Array.isArray(res?.text_models) && res.text_models.length > 0) {
          const normalized = normalizeTextModelCatalog(res.text_models);
          setTextModelCatalog(normalized);
          setThinkingLevel((cur) => {
            const spec = getModelThinkingSpec(selectedModelRef.current, normalized);
            return reconcileThinkingLevel(spec, cur);
          });
        }
      })
      .catch(() => {
        // Offline or backend unavailable: keep bundled official fallback
      });
    return () => {
      alive = false;
      ctrl?.abort();
    };
  }, [effectiveOpen]);

  const activeModelSpec = useMemo(
    () => getModelThinkingSpec(selectedModel, textModelCatalog),
    [selectedModel, textModelCatalog],
  );
  const resolvedThinkingLevel = useMemo(
    () => reconcileThinkingLevel(activeModelSpec, thinkingLevel),
    [activeModelSpec, thinkingLevel],
  );
  const activeThinkingOption = useMemo(
    () => getThinkingOption(activeModelSpec, resolvedThinkingLevel),
    [activeModelSpec, resolvedThinkingLevel],
  );

  // Close popovers on outside click (composedPath-safe so live tier re-render never self-closes) or Escape
  useEffect(() => {
    if (!activePopover && !drawerOpen) return;
    const onPointerDown = (event: Event) => {
      const path = typeof (event as Event & { composedPath?: () => EventTarget[] }).composedPath === "function"
        ? (event as Event & { composedPath: () => EventTarget[] }).composedPath()
        : [];
      const target = event.target as Node | null;
      const inNode = (el: HTMLElement | null) =>
        Boolean(el && (path.includes(el) || (target && el.contains(target))));

      if (activePopover === "model") {
        if (!inNode(modelPopoverRef.current) && !inNode(modelTriggerRef.current)) {
          setActivePopover(null);
        }
      } else if (activePopover === "account") {
        if (!inNode(accountPopoverRef.current) && !inNode(accountTriggerRef.current)) {
          setActivePopover(null);
        }
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        if (activePopover) {
          event.preventDefault();
          event.stopPropagation();
          setActivePopover(null);
        } else if (drawerOpen) {
          event.preventDefault();
          event.stopPropagation();
          setDrawerOpen(false);
        }
      }
    };
    window.addEventListener("pointerdown", onPointerDown, true);
    window.addEventListener("keydown", onKeyDown, true);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("keydown", onKeyDown, true);
    };
  }, [activePopover, drawerOpen]);

  // A non-modal overlay must not pan the map or steal focus back from a canvas the user just clicked.
  useLayoutEffect(() => {
    if (!effectiveOpen || docked) return;
    const before = document.activeElement;
    const panel = panelRef.current;
    inputRef.current?.focus({ preventScroll: true });
    return () => {
      if (document.activeElement !== document.body && !panel?.contains(document.activeElement)) return;
      if (before instanceof HTMLElement && before.isConnected && !before.closest("[hidden],[inert]"))
        before.focus({ preventScroll: true });
      else document.querySelector<HTMLElement>("[data-testid=toolbar-copilot]")?.focus({ preventScroll: true });
    };
  }, [effectiveOpen, docked]);

  // WorkbenchShell keys this pane by project. Fold/unfold keeps the draft and any active stream.
  useEffect(() => {
    if (!effectiveOpen || hydrated.current) return;
    let stopped = false;
    apiGet<any>("/api/v1/copilot/history").then((res) => {
      if (stopped || hydrated.current) return;
      const list = res?.history ?? res?.messages;
      if (res?.active_project_id !== activeProjectId || !Array.isArray(list)) throw new Error("工程不匹配");
      hydrated.current = true;
      setNotice("");
      setMessages(list.map((m: any, idx: number) => ({
        id: m.id || `hist-${idx}`,
        role: m.role === "user" ? "user" : "assistant",
        content: m.content || m.text || "",
        timestamp: m.timestamp || "历史对话",
        stage_label: m.stage_label || "规划法规与阶段上下文",
        citations: Array.isArray(m.citations) ? m.citations : undefined,
        thought: typeof m.thought === "string" && m.thought.trim() ? m.thought : undefined,
        model: typeof m.model === "string" && m.model.trim() ? m.model : undefined,
        thinking_level: typeof m.thinking_level === "string" ? m.thinking_level : undefined,
        usage: normalizeTokenUsage(m.usage),
        charged_yuan: typeof m.charged_yuan === "string" && m.charged_yuan.trim() ? m.charged_yuan.trim() : null,
      })));
    }).catch(() => {
      if (!stopped && !hydrated.current) setNotice("未能读取当前工程的历史对话。");
    });
    return () => { stopped = true; };
  }, [effectiveOpen, activeProjectId]);

  useEffect(() => {
    if (effectiveOpen) chatEndRef.current?.scrollIntoView({ block: "nearest" });
  }, [messages, effectiveOpen, copilotStreaming]);

  const currentStageMeta = activeStudio === "overview" || activeStudio === "nano-banana"
    ? { code: "", name: activeStudio === "overview" ? "项目概览" : "Nano Banana 画室" }
    : STAGE_MATRIX.find((s) => s.code === activeStageCode) ?? { code: "", name: "当前工作室" };
  const projectName = projects.find((p) => (p.id || p.project_id) === activeProjectId)?.name || activeProjectId;

  const handleSelectModelInPicker = (nextModelId: string) => {
    const canonical = canonicalizeTextModelId(nextModelId) || nextModelId;
    if (canonical === selectedModel) {
      setActivePopover(null);
      return;
    }
    setSelectedModel(canonical);
    const nextSpec = getModelThinkingSpec(canonical, textModelCatalog);
    setThinkingLevel((prev) => reconcileThinkingLevel(nextSpec, prev));
    // Stay open so user can adjust the newly selected model's official thinking depth in one visit
  };

  const handleSelectThinkingInPicker = (nextLevel: string) => {
    const clamped = reconcileThinkingLevel(activeModelSpec, nextLevel);
    setThinkingLevel(clamped);
  };

  const handleSwitchMode = (nextMode: "rag" | "agent") => {
    if (nextMode === "agent") {
      setVisitedAgentMode(true);
    }
    setCopilotMode(nextMode);
  };

  const handleManualCloudSync = async () => {
    if (syncingNow || typeof pullUrbanDrawChatSync !== "function") return;
    setSyncingNow(true);
    try {
      const res = await pullUrbanDrawChatSync(activeProjectId || undefined);
      if (res?.status === "ok") {
        setNotice("云端对话记录已同步。");
      } else {
        setNotice("当前账号暂未启用云同步。");
      }
    } catch {
      setNotice("云同步失败，请稍后重试。");
    } finally {
      setSyncingNow(false);
    }
  };

  const handleOpenSettings = () => {
    setActivePopover(null);
    setDrawerOpen(false);
    setDrawerSettingsOpen(false);
    setSettingsOpen?.(true);
  };

  const handleOpenLedger = () => {
    setActivePopover(null);
    setDrawerOpen(false);
    setDrawerSettingsOpen(false);
    openHarnessLedgerInSettings();
  };

  const handleOpenRecharge = () => {
    setActivePopover(null);
    setDrawerOpen(false);
    setDrawerSettingsOpen(false);
    if (urbanDrawWallet?.connected && urbanDrawWallet?.available) {
      openUrbanDrawRecharge?.();
    } else {
      setSettingsOpen?.(true);
    }
  };

  const handleSendCopilot = () => {
    const query = copilotInput.trim();
    if (!query || sending.current || clearing || !effectiveOpen
      || activeProjectId !== useStudioStore.getState().activeProjectId) return;
    sending.current = true;
    hydrated.current = true;
    setNotice("");

    const userMsg: CopilotMessage = {
      id: `user-${Date.now()}`,
      role: "user",
      content: query,
      timestamp: new Date().toLocaleTimeString("zh-CN", {
        hour: "2-digit",
        minute: "2-digit",
      }),
      stage_label: currentStageMeta.name,
      ephemeral: tempChat,
    };

    const assistantId = `ast-${Date.now()}`;
    const assistantMsg: CopilotMessage = {
      id: assistantId,
      role: "assistant",
      content: "",
      timestamp: "生成中",
      stage_label: lockedTargetPlot
        ? `地块：${lockedTargetPlot.name}`
        : currentStageMeta.name,
      citations: [],
      model: selectedModel,
      thinking_level: resolvedThinkingLevel,
      ephemeral: tempChat,
      streaming: true,
    };

    setMessages((prev) => [...prev, userMsg, assistantMsg]);
    setCopilotInput("");
    setCopilotStreaming(true);

    copilotAbortRef.current?.abort();
    copilotAbortRef.current = streamSSE(
      "/api/v1/copilot/chat/stream",
      {
        message: query,
        query,
        active_stage: currentStageMeta.code || undefined,
        stage_code: currentStageMeta.code,
        stage_name: currentStageMeta.name,
        project_id: activeProjectId,
        target_plot_id: lockedTargetPlot?.plot_id || null,
        target_plot_name: lockedTargetPlot?.name || null,
        model: selectedModel,
        ...(resolvedThinkingLevel ? { thinking_level: resolvedThinkingLevel } : {}),
        temp_chat: tempChat,
      },
      (ev, eventType) => {
        const evType = String(
          (typeof ev === "object" && ev !== null ? ev.type : "") || eventType || "",
        ).toLowerCase();

        if (evType === "thought" || evType === "thought_delta" || evType === "reasoning") {
          const thoughtPiece =
            typeof ev === "string"
              ? ev
              : String(ev?.text ?? ev?.delta ?? ev?.thought ?? ev?.content ?? "");
          if (!thoughtPiece) return;
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantId
                ? { ...m, thought: (m.thought || "") + thoughtPiece }
                : m,
            ),
          );
          return;
        }

        if (evType === "error") {
          const errMsg = typeof ev === "object" && ev !== null ? String(ev.message || ev.detail || "") : "";
          if (errMsg) {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? { ...m, streaming: false, timestamp: "调用失败", content: m.content || errMsg }
                  : m,
              ),
            );
          }
          return;
        }

        const textChunk =
          typeof ev === "string"
            ? ev
            : ev.delta ?? ev.chunk ?? ev.token ?? ev.text ?? ev.content ?? "";
        const citations: CopilotCitation[] | undefined = Array.isArray(ev?.citations)
          ? ev.citations
          : Array.isArray(ev?.rag_hits)
          ? ev.rag_hits
          : undefined;
        const usage = normalizeTokenUsage(ev?.usage);
        const chargedYuan =
          typeof ev?.charged_yuan === "string" && ev.charged_yuan.trim()
            ? ev.charged_yuan.trim()
            : typeof ev?.charged_yuan === "number" && Number.isFinite(ev.charged_yuan)
            ? ev.charged_yuan.toFixed(4)
            : undefined;
        const doneThought =
          evType === "done" && typeof ev?.thought === "string" && ev.thought.trim()
            ? ev.thought
            : undefined;
        const doneModel =
          typeof ev?.model === "string" && ev.model.trim() ? ev.model.trim() : undefined;

        setMessages((prev) =>
          prev.map((m) => {
            if (m.id !== assistantId) return m;
            return {
              ...m,
              content:
                evType === "done"
                  ? String(ev.answer || textChunk || m.content)
                  : textChunk
                  ? m.content + String(textChunk)
                  : m.content,
              thought: doneThought ?? m.thought,
              citations: citations && citations.length > 0 ? citations : m.citations,
              usage: usage ?? m.usage,
              charged_yuan: chargedYuan ?? m.charged_yuan,
              model: doneModel ?? m.model,
            };
          }),
        );
      },
      () => {
        sending.current = false;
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
                  content: m.content || "本次未收到有效回复。",
                }
              : m,
          ),
        );
        if (typeof refreshUrbanDrawState === "function") {
          void refreshUrbanDrawState();
        }
      },
      (err) => {
        sending.current = false;
        setCopilotStreaming(false);
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantId
              ? {
                  ...m,
                  streaming: false,
                  timestamp: "调用失败",
                  content:
                    m.content ||
                    `AI 规划助手请求失败：${err.message}\n\n请点击左下角「设置」（Ctrl+,）一键登录 UrbanDraw 云端账号，或配置个人 Gemini / DeepSeek / 自定义 OpenAI 接口后重试。`,
                }
              : m,
          ),
        );
      },
    );
  };

  const handleClearCopilot = async () => {
    if (clearing || sending.current || activeProjectId !== useStudioStore.getState().activeProjectId) return;
    setActivePopover(null);
    setDrawerOpen(false);
    setClearing(true);
    try {
      const result = await apiDelete<{ active_project_id?: string }>("/api/v1/copilot/history");
      if (result?.active_project_id !== activeProjectId) throw new Error("工程不匹配");
      hydrated.current = true;
      setNotice("");
      setMessages([]);
    } catch {
      setNotice("清空失败，已保留当前对话。");
    } finally {
      setClearing(false);
    }
  };

  if (!docked && !copilotOpen) return null;

  const balanceBadge = formatBalanceBadge(urbanDrawWallet?.balance_yuan);
  const avatarInitial = resolveAvatarInitial(
    urbanDrawSession?.username || urbanDrawWallet?.username,
    urbanDrawSession?.email_masked || urbanDrawWallet?.email_masked,
  );
  const accountDisplayName =
    urbanDrawSession?.username ||
    urbanDrawWallet?.username ||
    (urbanDrawSession?.connected ? "极研云端账号" : "未连接极研账号");
  const accountDisplaySub =
    urbanDrawSession?.email_masked ||
    urbanDrawWallet?.email_masked ||
    "支持一键登录或本地/个人接口";
  const showNonDefaultThinkBadge = Boolean(
    activeThinkingOption && !activeThinkingOption.is_default,
  );

  return (
    <aside
      ref={panelRef}
      role={docked ? "region" : "dialog"}
      aria-label="AI 规划助手"
      data-testid="copilot-drawer"
      hidden={docked && !activeInDock}
      className={
        docked
          ? "relative flex h-full min-h-0 w-full flex-col overflow-hidden bg-[var(--surface-paper)]"
          : "absolute right-2.5 top-[68px] z-[35] flex h-[min(38rem,calc(100%-78px))] min-h-0 flex-col overflow-visible rounded-[var(--radius-chrome)] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] shadow-xl xl:right-[var(--inspector-space)]"
      }
      style={docked ? undefined : { width: `min(${clampedCopilotWidth}px, calc(100% - 20px))` }}
      onKeyDown={(event) => {
        if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key === "/") {
          event.preventDefault();
          event.stopPropagation();
          setCopilotOpen(false);
        }
      }}
    >
      {!docked && (
        <div className="pointer-events-auto absolute inset-y-0 left-0 z-30 flex">
          <ResizableSplitter
            orientation="vertical"
            testId="copilot-sash"
            label="调整浮窗 AI 助手宽度"
            value={clampedCopilotWidth}
            min={320}
            max={maxFloatingCopilotWidth}
            direction={-1}
            onResize={(next) => {
              setCopilotWidth(Math.min(maxFloatingCopilotWidth, Math.max(320, Math.round(next))));
            }}
            onResizeEnd={(final) => {
              const bounded = Math.min(maxFloatingCopilotWidth, Math.max(320, Math.round(final)));
              setCopilotWidth(bounded);
              writeCopilotWidth(bounded);
            }}
            onReset={() => {
              setCopilotWidth(384);
              writeCopilotWidth(384);
            }}
          />
        </div>
      )}

      <div className="relative flex h-full min-h-0 flex-1 flex-col overflow-hidden rounded-[inherit]">
        {/* Single Minimal 44px Gemini-style Top Bar */}
        <header
          data-testid="copilot-topbar"
          className="relative z-20 flex h-11 shrink-0 items-center justify-between gap-1.5 border-b border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2.5"
        >
          {/* Left Cluster: Sidebar/Drawer Toggle + Unified Model & Thinking Picker */}
          <div className="flex min-w-0 items-center gap-1">
            <button
              type="button"
              data-testid="copilot-sidebar-toggle"
              aria-label="打开助手菜单与设置"
              aria-expanded={drawerOpen}
              title="菜单、工作站联动与设置"
              onClick={() => {
                setActivePopover(null);
                setDrawerOpen((v) => !v);
              }}
              className="grid size-8 shrink-0 place-items-center rounded-lg text-[var(--label-secondary)] transition-colors duration-150 hover:bg-[var(--surface-secondary)] hover:text-[var(--label-primary)]"
            >
              <Menu className="h-4 w-4" aria-hidden="true" />
            </button>

            <div className="relative min-w-0">
              <button
                ref={modelTriggerRef}
                type="button"
                data-testid="copilot-model-trigger"
                aria-haspopup="dialog"
                aria-expanded={activePopover === "model"}
                onClick={(e) => {
                  e.stopPropagation();
                  setDrawerOpen(false);
                  setActivePopover((cur) => (cur === "model" ? null : "model"));
                }}
                className="flex h-8 max-w-full items-center gap-1 rounded-lg px-2 text-left text-[13px] font-semibold text-[var(--label-primary)] transition-colors duration-150 hover:bg-[var(--surface-secondary)]"
              >
                <span className="truncate">
                  {formatModelShortName(selectedModel, textModelCatalog)}
                </span>
                {showNonDefaultThinkBadge && activeThinkingOption && (
                  <span
                    data-testid="copilot-think-badge"
                    className="shrink-0 rounded-full bg-[var(--accent-tint)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--accent)]"
                  >
                    {activeThinkingOption.label}
                  </span>
                )}
                <ChevronDown
                  className={`h-3.5 w-3.5 shrink-0 text-[var(--label-tertiary)] transition-transform duration-150 ${
                    activePopover === "model" ? "rotate-180" : ""
                  }`}
                  aria-hidden="true"
                />
              </button>

              {/* Solid Pure-Paper Model + Official Per-Model Thinking Picker Popover */}
              {activePopover === "model" && (
                <div
                  ref={modelPopoverRef}
                  role="dialog"
                  aria-label="选择模型与思考深度"
                  data-testid="copilot-model-popover"
                  onClick={(e) => e.stopPropagation()}
                  className="absolute left-0 top-full z-50 mt-1.5 w-[min(320px,calc(100vw-40px))] rounded-[14px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] p-2.5 shadow-xl"
                >
                  <div className="mb-1.5 flex items-center justify-between px-1">
                    <span className="text-[11px] font-semibold text-[var(--label-secondary)]">
                      选择文本模型
                    </span>
                    <button
                      type="button"
                      data-testid="copilot-model-done"
                      onClick={() => setActivePopover(null)}
                      className="rounded-md px-2 py-0.5 text-[11px] font-medium text-[var(--accent)] hover:bg-[var(--accent-tint)]"
                    >
                      完成
                    </button>
                  </div>

                  <div
                    role="listbox"
                    aria-label="可用模型列表"
                    className="max-h-48 space-y-0.5 overflow-y-auto pr-0.5"
                  >
                    {textModelCatalog.map((item) => {
                      const active = canonicalizeTextModelId(selectedModel) === item.id;
                      return (
                        <button
                          key={item.id}
                          type="button"
                          role="option"
                          aria-selected={active}
                          data-testid={`copilot-model-opt-${item.id}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            handleSelectModelInPicker(item.id);
                          }}
                          className={`flex w-full items-start justify-between gap-2 rounded-lg px-2 py-1.5 text-left transition-colors duration-150 ${
                            active
                              ? "bg-[var(--accent-tint)] text-[var(--accent)]"
                              : "text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]"
                          }`}
                        >
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5 text-[12px] font-semibold">
                              <span className="truncate">{item.short_label}</span>
                              {item.release_tag && (
                                <span className="shrink-0 rounded bg-black/[0.05] px-1 py-0.2 text-[9.5px] font-medium text-[var(--label-secondary)]">
                                  {item.release_tag}
                                </span>
                              )}
                            </div>
                            {item.note && (
                              <div className="truncate text-[10.5px] text-[var(--label-secondary)]">
                                {item.note}
                              </div>
                            )}
                          </div>
                          {active && <Check className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />}
                        </button>
                      );
                    })}
                  </div>

                  {activeModelSpec && activeModelSpec.thinking_levels.length > 0 && (
                    <div
                      data-testid="copilot-thinking-section"
                      className="mt-2.5 border-t border-[var(--sep-hairline)] pt-2.5"
                    >
                      <div className="mb-1.5 flex flex-col items-start gap-0.5 px-0.5">
                        <span className="text-[11px] font-semibold text-[var(--label-primary)]">
                          思考深度
                        </span>
                        {activeThinkingOption && (
                          <span
                            data-testid="copilot-thinking-desc"
                            className="text-[10.5px] leading-snug text-[var(--label-secondary)]"
                          >
                            {activeThinkingOption.desc}
                            {activeThinkingOption.is_default ? "（默认）" : ""}
                          </span>
                        )}
                      </div>
                      <div
                        role="radiogroup"
                        aria-label="思考深度"
                        data-testid="copilot-thinking-seg"
                        className="grid gap-1 rounded-[9px] border border-[var(--sep-hairline)] bg-[var(--surface-secondary)] p-0.5"
                        style={{
                          gridTemplateColumns: `repeat(${activeModelSpec.thinking_levels.length}, minmax(0, 1fr))`,
                        }}
                      >
                        {activeModelSpec.thinking_levels.map((tier) => {
                          const selected = resolvedThinkingLevel === tier.value;
                          return (
                            <button
                              key={tier.value}
                              type="button"
                              role="radio"
                              aria-checked={selected}
                              data-testid={`copilot-think-${tier.value}`}
                              onClick={(e) => {
                                e.stopPropagation();
                                handleSelectThinkingInPicker(tier.value);
                              }}
                              className={`min-h-7 rounded-[7px] px-1 text-[11px] font-medium transition-colors duration-150 ${
                                selected
                                  ? "bg-[var(--surface-paper)] text-[var(--accent)] shadow-2xs"
                                  : "text-[var(--label-secondary)] hover:text-[var(--label-primary)]"
                              }`}
                            >
                              {tier.label}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Right Cluster: Compact Temp Chat / New Session + Account Avatar (+ Floating Close) */}
          <div className="relative flex shrink-0 items-center gap-1">
            {copilotMode === "rag" ? (
              <button
                type="button"
                data-testid="copilot-temp-chat-btn"
                aria-label="临时对话（不写入历史记录）"
                aria-pressed={tempChat}
                title={tempChat ? "已开启临时对话（不保存历史）" : "临时对话（不保存历史）"}
                onClick={() => setTempChat((v) => !v)}
                className={`grid size-8 place-items-center rounded-lg transition-colors duration-150 ${
                  tempChat
                    ? "bg-[var(--accent-tint)] text-[var(--accent)]"
                    : "text-[var(--label-secondary)] hover:bg-[var(--surface-secondary)] hover:text-[var(--label-primary)]"
                }`}
              >
                <CircleDashed className="h-4 w-4" aria-hidden="true" />
              </button>
            ) : (
              <button
                type="button"
                data-testid="copilot-new-agent-btn"
                aria-label="新建自主规划会话"
                title="新建自主规划会话"
                onClick={() => setAgentNewSessionNonce((n) => n + 1)}
                className="grid size-8 place-items-center rounded-lg text-[var(--label-secondary)] transition-colors duration-150 hover:bg-[var(--surface-secondary)] hover:text-[var(--label-primary)]"
              >
                <Plus className="h-4 w-4" aria-hidden="true" />
              </button>
            )}

            <button
              ref={accountTriggerRef}
              type="button"
              data-testid="copilot-account-avatar"
              aria-label="账户、余额与设置"
              aria-haspopup="menu"
              aria-expanded={activePopover === "account"}
              title={balanceBadge ? `${accountDisplayName} · 余额 ${balanceBadge}` : accountDisplayName}
              onClick={(e) => {
                e.stopPropagation();
                setDrawerOpen(false);
                setActivePopover((cur) => (cur === "account" ? null : "account"));
              }}
              className="grid size-8 place-items-center rounded-full p-0.5 transition-colors duration-150 hover:bg-[var(--surface-secondary)]"
            >
              <span className="grid size-7 place-items-center rounded-full border-[1.5px] border-[var(--accent)] bg-[var(--surface-canvas)] text-[11px] font-semibold text-[var(--label-primary)]">
                {avatarInitial}
              </span>
            </button>

            {!docked && (
              <button
                type="button"
                aria-label="收起助手"
                onClick={() => setCopilotOpen(false)}
                className="grid size-8 place-items-center rounded-lg text-[var(--label-secondary)] hover:bg-[var(--surface-secondary)] hover:text-[var(--label-primary)]"
                title="收起助手 (Esc / Ctrl+/)"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            )}

            {/* Solid Pure-Paper Account Popover */}
            {activePopover === "account" && (
              <div
                ref={accountPopoverRef}
                role="menu"
                aria-label="账户与快捷设置"
                data-testid="copilot-account-menu"
                onClick={(e) => e.stopPropagation()}
                className="absolute right-0 top-full z-50 mt-1.5 w-64 rounded-[14px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] p-2 text-xs shadow-xl"
              >
                <div className="flex items-center gap-2.5 px-2 py-1.5">
                  <span className="grid size-8 shrink-0 place-items-center rounded-full border-[1.5px] border-[var(--accent)] bg-[var(--surface-canvas)] text-xs font-semibold text-[var(--label-primary)]">
                    {avatarInitial}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-semibold text-[var(--label-primary)]">
                      {accountDisplayName}
                    </div>
                    <div className="truncate text-[11px] text-[var(--label-secondary)]">
                      {accountDisplaySub}
                    </div>
                  </div>
                </div>

                <div className="my-1.5 flex items-center justify-between rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-2.5 py-2">
                  <div>
                    <div className="text-[10.5px] text-[var(--label-secondary)]">可用余额</div>
                    <div className="ud-tabular text-[13px] font-semibold text-[var(--label-primary)]">
                      {balanceBadge || (urbanDrawSession?.connected ? "核对中" : "未登录")}
                    </div>
                  </div>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={handleOpenRecharge}
                    className="rounded-md bg-[var(--accent-tint)] px-2.5 py-1 text-[11px] font-semibold text-[var(--accent)] hover:bg-[var(--accent)] hover:text-white"
                  >
                    {urbanDrawWallet?.connected ? "去充值" : "去登录"}
                  </button>
                </div>

                <div className="space-y-0.5">
                  <button
                    type="button"
                    role="menuitem"
                    onClick={handleOpenRecharge}
                    className="flex h-8 w-full items-center gap-2 rounded-lg px-2 text-left text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]"
                  >
                    <Wallet className="h-3.5 w-3.5 text-[var(--label-secondary)]" aria-hidden="true" />
                    <span>充值与账单</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={handleOpenLedger}
                    className="flex h-8 w-full items-center gap-2 rounded-lg px-2 text-left text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]"
                  >
                    <Activity className="h-3.5 w-3.5 text-[var(--label-secondary)]" aria-hidden="true" />
                    <span>AI 调用台账</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    disabled={syncingNow}
                    onClick={() => void handleManualCloudSync()}
                    className="flex h-8 w-full items-center gap-2 rounded-lg px-2 text-left text-[var(--label-primary)] hover:bg-[var(--surface-secondary)] disabled:opacity-50"
                  >
                    <RefreshCw
                      className={`h-3.5 w-3.5 text-[var(--label-secondary)] ${syncingNow ? "animate-spin" : ""}`}
                      aria-hidden="true"
                    />
                    <span>{syncingNow ? "正在云同步…" : "同步云端对话"}</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={handleOpenSettings}
                    className="flex h-8 w-full items-center gap-2 rounded-lg px-2 text-left text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]"
                  >
                    <Settings className="h-3.5 w-3.5 text-[var(--label-secondary)]" aria-hidden="true" />
                    <span>API 与设置</span>
                  </button>
                </div>

                {copilotMode === "rag" && (
                  <div className="mt-1 border-t border-[var(--sep-hairline)] pt-1">
                    <button
                      type="button"
                      role="menuitem"
                      title="清空对话"
                      disabled={copilotStreaming || clearing || !messages.length}
                      onClick={() => void handleClearCopilot()}
                      className="flex h-8 w-full items-center gap-2 rounded-lg px-2 text-left text-[var(--status-err)] hover:bg-[var(--status-err-tint)] disabled:opacity-40"
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>清空当前对话</span>
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>
        </header>

        {/* Slide-Over In-Pane Drawer with Pinned Bottom `设置` Footer (Gemini-style) */}
        {drawerOpen && (
          <div className="absolute inset-0 z-30 flex">
            <div
              data-testid="copilot-inpane-drawer"
              className="flex h-full w-[min(276px,86%)] flex-col border-r border-[var(--sep-hairline)] bg-[var(--surface-paper)] shadow-xl"
            >
              <div className="flex h-11 shrink-0 items-center justify-between border-b border-[var(--sep-hairline)] px-3">
                <div className="flex items-center gap-2">
                  <Sparkles className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                  <span className="text-[12.5px] font-semibold text-[var(--label-primary)]">
                    AI 规划助手
                  </span>
                </div>
                <button
                  type="button"
                  aria-label="收起助手菜单"
                  onClick={() => setDrawerOpen(false)}
                  className="grid size-7 place-items-center rounded-md text-[var(--label-secondary)] hover:bg-[var(--surface-secondary)] hover:text-[var(--label-primary)]"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>

              <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3 text-xs">
                {/* Active Project & Plot Context */}
                <div className="space-y-1.5 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-2.5">
                  <div className="text-[10.5px] font-medium text-[var(--label-secondary)]">
                    当前工程上下文
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="apple-badge-neutral">{projectName.slice(0, 16)}</span>
                    <span className="apple-badge-neutral">{currentStageMeta.name}</span>
                    {lockedTargetPlot ? (
                      <span className="apple-badge-accent ud-tabular">
                        {lockedTargetPlot.name}
                        {Number.isFinite(lockedTargetPlot.far)
                          ? ` · FAR ${Number(lockedTargetPlot.far).toFixed(2)}`
                          : ""}
                      </span>
                    ) : (
                      <span className="apple-badge-neutral ud-tabular">
                        {fusedPlots.length} 个地块
                      </span>
                    )}
                  </div>
                </div>

                {/* Assistant Mode Switch */}
                <div className="space-y-1">
                  <div className="px-1 text-[10.5px] font-medium text-[var(--label-secondary)]">
                    协作模式
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      handleSwitchMode("agent");
                      setDrawerOpen(false);
                    }}
                    className={`flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left font-medium transition-colors ${
                      copilotMode === "agent"
                        ? "bg-[var(--accent-tint)] text-[var(--accent)]"
                        : "text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]"
                    }`}
                  >
                    <span>AI 规划助手 (工具)</span>
                    {copilotMode === "agent" && <Check className="h-3.5 w-3.5" aria-hidden="true" />}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      handleSwitchMode("rag");
                      setDrawerOpen(false);
                    }}
                    className={`flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left font-medium transition-colors ${
                      copilotMode === "rag"
                        ? "bg-[var(--accent-tint)] text-[var(--accent)]"
                        : "text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]"
                    }`}
                  >
                    <span>纯法规速查</span>
                    {copilotMode === "rag" && <Check className="h-3.5 w-3.5" aria-hidden="true" />}
                  </button>
                </div>

                {/* Workspace Handoff Shortcuts */}
                <div className="space-y-1.5" role="group" aria-label="联动规划工作站">
                  <div className="flex items-center gap-1 px-1 text-[10.5px] font-medium text-[var(--label-secondary)]">
                    <Cpu className="h-3 w-3 text-[var(--accent)]" aria-hidden="true" />
                    <span>规划工作站联动</span>
                  </div>
                  <div className="grid grid-cols-2 gap-1.5">
                    {HARNESS_HANDOFF_ACTIONS.map((item) => (
                      <button
                        key={item.section}
                        type="button"
                        data-testid={`copilot-handoff-${item.section}`}
                        aria-label={item.ariaLabel}
                        onClick={() => {
                          setDrawerOpen(false);
                          requestOpenHarness(item.section);
                        }}
                        className="rounded-lg border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-2 py-1.5 text-left text-[11px] font-medium text-[var(--accent)] transition-colors hover:bg-[var(--accent-tint)]"
                      >
                        {item.label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              {/* Pinned Sidebar Bottom `设置` Footer + Upward Expandable Tray */}
              <div className="shrink-0 border-t border-[var(--sep-hairline)] bg-[var(--surface-paper)] p-2">
                {drawerSettingsOpen && (
                  <div
                    data-testid="copilot-sidebar-settings-menu"
                    className="mb-1.5 space-y-0.5 rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-1 text-xs"
                  >
                    <button
                      type="button"
                      onClick={handleOpenRecharge}
                      className="flex h-8 w-full items-center justify-between rounded-md px-2 text-left text-[var(--label-primary)] hover:bg-[var(--surface-paper)]"
                    >
                      <span className="inline-flex items-center gap-1.5">
                        <Wallet className="h-3.5 w-3.5 text-[var(--label-secondary)]" aria-hidden="true" />
                        充值与账单
                      </span>
                      {balanceBadge && (
                        <span className="ud-tabular text-[11px] font-semibold text-[var(--accent)]">
                          {balanceBadge}
                        </span>
                      )}
                    </button>
                    <button
                      type="button"
                      onClick={handleOpenLedger}
                      className="flex h-8 w-full items-center gap-1.5 rounded-md px-2 text-left text-[var(--label-primary)] hover:bg-[var(--surface-paper)]"
                    >
                      <Activity className="h-3.5 w-3.5 text-[var(--label-secondary)]" aria-hidden="true" />
                      <span>AI 调用台账</span>
                    </button>
                    <button
                      type="button"
                      disabled={syncingNow}
                      onClick={() => void handleManualCloudSync()}
                      className="flex h-8 w-full items-center gap-1.5 rounded-md px-2 text-left text-[var(--label-primary)] hover:bg-[var(--surface-paper)] disabled:opacity-50"
                    >
                      <RefreshCw
                        className={`h-3.5 w-3.5 text-[var(--label-secondary)] ${syncingNow ? "animate-spin" : ""}`}
                        aria-hidden="true"
                      />
                      <span>{syncingNow ? "正在同步…" : "云同步对话"}</span>
                    </button>
                    <button
                      type="button"
                      onClick={handleOpenSettings}
                      className="flex h-8 w-full items-center gap-1.5 rounded-md px-2 text-left text-[var(--label-primary)] hover:bg-[var(--surface-paper)]"
                    >
                      <Settings className="h-3.5 w-3.5 text-[var(--label-secondary)]" aria-hidden="true" />
                      <span>API 与模型设置</span>
                    </button>
                  </div>
                )}

                <button
                  type="button"
                  data-testid="copilot-sidebar-settings-btn"
                  aria-expanded={drawerSettingsOpen}
                  onClick={() => setDrawerSettingsOpen((v) => !v)}
                  className="flex h-9 w-full items-center justify-between gap-2 rounded-lg px-2.5 text-xs font-medium text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]"
                >
                  <span className="inline-flex items-center gap-2">
                    <Settings className="h-4 w-4 text-[var(--label-secondary)]" aria-hidden="true" />
                    <span>设置</span>
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    {balanceBadge && (
                      <span
                        data-testid="copilot-sidebar-balance"
                        className="ud-tabular rounded-full bg-[var(--surface-secondary)] px-1.5 py-0.5 text-[10.5px] font-medium text-[var(--label-secondary)]"
                      >
                        {balanceBadge}
                      </span>
                    )}
                    <ChevronRight
                      className={`h-3.5 w-3.5 text-[var(--label-tertiary)] transition-transform duration-150 ${
                        drawerSettingsOpen ? "-rotate-90" : ""
                      }`}
                      aria-hidden="true"
                    />
                  </span>
                </button>
              </div>
            </div>
            <button
              type="button"
              aria-label="关闭助手菜单遮罩"
              onClick={() => setDrawerOpen(false)}
              className="flex-1 bg-black/20"
            />
          </div>
        )}

        {copilotMode === "rag" ? (
          <>
            {/* Messages Stream (Uncluttered Reading Canvas) */}
            <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3.5">
              {tempChat && (
                <div
                  data-testid="copilot-temp-banner"
                  className="flex items-center justify-between rounded-lg border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-2.5 py-1.5 text-[11px] text-[var(--label-secondary)]"
                >
                  <span>当前为临时对话，本轮消息不会写入本地与云端历史。</span>
                  <button
                    type="button"
                    onClick={() => setTempChat(false)}
                    className="shrink-0 font-medium text-[var(--accent)] hover:underline"
                  >
                    退出
                  </button>
                </div>
              )}

              {notice && <p role="alert" className="text-xs text-[#983914]">{notice}</p>}

              {!messages.length && (
                <div className="space-y-3 pt-2">
                  <div>
                    <div className="text-[14px] font-semibold text-[var(--label-primary)]">
                      {projectName.slice(0, 18)}
                    </div>
                    <p className="mt-0.5 text-xs text-[var(--label-secondary)]">
                      可以从当前项目、地块指标或规划规范问起。
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {QUICK_COPILOT_PROMPTS.map((qp, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => {
                          setCopilotInput(qp);
                          inputRef.current?.focus({ preventScroll: true });
                        }}
                        disabled={copilotStreaming}
                        className="rounded-full border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-2.5 py-1 text-[11px] text-[var(--label-primary)] transition-colors hover:bg-[var(--surface-secondary)] disabled:opacity-50"
                      >
                        {qp.slice(0, 16)}…
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {messages.map((msg) => {
                const tokenParts =
                  msg.role === "assistant" ? formatTokenBreakdownParts(msg.usage) : [];
                const cleanCharged =
                  msg.role === "assistant" && msg.charged_yuan
                    ? normalizeLegacyTokUnit(msg.charged_yuan)
                    : null;
                return (
                  <div
                    key={msg.id}
                    className={`flex flex-col ${
                      msg.role === "user" ? "items-end" : "items-start"
                    }`}
                  >
                    <div className="mb-1 flex items-center gap-1.5 px-1 text-[10.5px] text-[var(--label-tertiary)]">
                      <span>{msg.role === "user" ? "提问" : "规划助手"}</span>
                      <span>·</span>
                      <span className="ud-tabular">{msg.timestamp}</span>
                      {msg.role === "assistant" && msg.model && (
                        <>
                          <span>·</span>
                          <span>{formatModelShortName(msg.model, textModelCatalog)}</span>
                        </>
                      )}
                    </div>

                    {msg.role === "assistant" && msg.thought && (
                      <details
                        data-testid="copilot-thought-block"
                        className="mb-1.5 max-w-[92%] rounded-[10px] border border-[var(--sep-hairline)] bg-[var(--surface-sidebar)] px-2.5 py-1.5 text-[11px] text-[var(--label-secondary)]"
                      >
                        <summary className="cursor-pointer select-none font-medium hover:text-[var(--label-primary)]">
                          显示思考过程
                        </summary>
                        <div className="mt-1.5 border-t border-[var(--sep-hairline)] pt-1.5 leading-relaxed">
                          <MarkdownMessage content={msg.thought} compact />
                        </div>
                      </details>
                    )}

                    <div
                      className={`max-w-[92%] rounded-[14px] px-3.5 py-2.5 text-[12.5px] leading-[1.6] ${
                        msg.role === "user"
                          ? "whitespace-pre-wrap rounded-br-[4px] bg-[var(--accent)] text-white"
                          : "rounded-bl-[4px] border border-[var(--separator)] bg-[var(--surface-canvas)] text-[var(--label-primary)]"
                      }`}
                    >
                      {msg.role === "user" ? (
                        msg.content
                      ) : msg.content ? (
                        <MarkdownMessage content={msg.content} compact />
                      ) : msg.streaming ? (
                        "正在检索规范库并生成回复…"
                      ) : (
                        ""
                      )}
                    </div>

                    {/* Atomic Explicit-`tokens` Receipt Footer */}
                    {msg.role === "assistant" && (cleanCharged || tokenParts.length > 0) && (
                      <div
                        data-testid="copilot-turn-receipt"
                        className="ud-tabular mt-1 flex max-w-[92%] flex-wrap items-center gap-x-1.5 gap-y-0.5 px-1 text-[10.5px] text-[var(--label-tertiary)]"
                      >
                        {cleanCharged && (
                          <span className="whitespace-nowrap font-medium text-[var(--label-secondary)]">
                            实扣 ¥{cleanCharged}
                          </span>
                        )}
                        {cleanCharged && tokenParts.length > 0 && (
                          <span aria-hidden="true">·</span>
                        )}
                        {tokenParts.map((part, idx) => (
                          <span
                            key={part.key}
                            className="inline-flex items-center gap-1.5 whitespace-nowrap"
                          >
                            {idx > 0 && <span aria-hidden="true">·</span>}
                            <span>{part.text}</span>
                          </span>
                        ))}
                      </div>
                    )}

                    {/* Statutory Citations */}
                    {msg.citations && msg.citations.length > 0 && (
                      <div className="mt-1.5 max-w-[92%] space-y-1">
                        {msg.citations.map((cit, cIdx) => (
                          <div
                            key={`${msg.id}-cit-${cIdx}`}
                            className="apple-inset-group flex items-start gap-1.5 px-2.5 py-1.5 text-[11px] text-[var(--label-primary)]"
                          >
                            <BookOpen className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
                            <div className="min-w-0">
                              <div className="truncate font-medium text-[var(--label-primary)]">
                                {cit.source} {cit.clause ? `· ${cit.clause}` : ""}
                              </div>
                              {cit.snippet && (
                                <div className="line-clamp-2 text-[10.5px] text-[var(--label-secondary)]">
                                  {cit.snippet}
                                </div>
                              )}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
              <div ref={chatEndRef} />
            </div>

            {/* Clean Single-Surface Composer */}
            <div className="border-t border-[var(--sep-hairline)] bg-[var(--surface-canvas)] px-2.5 pt-2.5 pb-1.5">
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  handleSendCopilot();
                }}
                className="flex items-center gap-1.5"
              >
                <input
                  ref={inputRef}
                  aria-label="向 AI 规划助手提问"
                  type="text"
                  value={copilotInput}
                  onChange={(e) => setCopilotInput(e.target.value)}
                  placeholder="提问规范条文、指标或策略…"
                  className="apple-field flex-1"
                />
                <AppleButton
                  type="submit"
                  variant="prominent"
                  aria-label="发送问题"
                  disabled={clearing || copilotStreaming || !copilotInput.trim()}
                >
                  {copilotStreaming ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Send className="h-4 w-4" />
                  )}
                </AppleButton>
              </form>
            </div>
          </>
        ) : null}

        {visitedAgentMode && (
          <div
            className={
              copilotMode === "agent"
                ? "flex min-h-0 flex-1 flex-col overflow-hidden bg-[var(--surface-canvas)] px-2.5 pt-2.5 pb-1.5"
                : "hidden"
            }
            aria-hidden={copilotMode !== "agent"}
            data-testid="copilot-agent-panel"
          >
            <AgentSessionPane
              compact
              project={{ project: activeProjectId }}
              active={effectiveOpen && copilotMode === "agent"}
              externalModel={selectedModel}
              externalThinkingLevel={resolvedThinkingLevel}
              textModelCatalog={textModelCatalog}
              onModelChange={(m) => {
                const canonical = canonicalizeTextModelId(m) || m;
                setSelectedModel(canonical);
              }}
              onThinkingLevelChange={(lvl) => setThinkingLevel(lvl)}
              newSessionNonce={agentNewSessionNonce}
              pendingPrompt={queuedAgentPrompt}
              onConsumePendingPrompt={(nonce) =>
                setQueuedAgentPrompt((cur) => (cur && cur.nonce === nonce ? null : cur))
              }
              onOpenFullWorkspace={() => requestOpenHarness("orchestrator", "agent")}
            />
          </div>
        )}

        {/* Single Unified Bottom Mode & Context Bar (strictly unique data-testid="copilot-mode-*") */}
        <div className="flex shrink-0 items-center justify-between gap-2 bg-[var(--surface-canvas)] px-3 pb-2 pt-0.5 text-[11px]">
          <div
            role="group"
            aria-label="AI 规划助手模式"
            className="inline-flex items-center gap-0.5 rounded-[7px] border border-[var(--sep-hairline)] bg-[var(--surface-secondary)] p-0.5"
          >
            <button
              type="button"
              data-testid="copilot-mode-agent"
              aria-pressed={copilotMode === "agent"}
              onClick={() => handleSwitchMode("agent")}
              className="rounded-[5px] px-2 py-0.5 text-[10.5px] font-medium text-[var(--label-secondary)] transition-colors duration-150 aria-pressed:bg-[var(--surface-paper)] aria-pressed:text-[var(--accent)] aria-pressed:shadow-2xs"
            >
              AI 规划助手 (工具)
            </button>
            <button
              type="button"
              data-testid="copilot-mode-rag"
              aria-pressed={copilotMode === "rag"}
              onClick={() => handleSwitchMode("rag")}
              className="rounded-[5px] px-2 py-0.5 text-[10.5px] font-medium text-[var(--label-secondary)] transition-colors duration-150 aria-pressed:bg-[var(--surface-paper)] aria-pressed:text-[var(--accent)] aria-pressed:shadow-2xs"
            >
              纯法规速查
            </button>
          </div>

          <div className="flex min-w-0 items-center gap-1.5 text-[10.5px] text-[var(--label-tertiary)]">
            <span className="truncate">
              {copilotMode === "rag"
                ? lockedTargetPlot
                  ? lockedTargetPlot.name
                  : currentStageMeta.name
                : projectName.slice(0, 14)}
            </span>
            {copilotMode === "rag" && messages.length > 0 && (
              <button
                type="button"
                onClick={() => void handleClearCopilot()}
                disabled={copilotStreaming || clearing}
                title="清空对话"
                aria-label="清空对话"
                className="shrink-0 rounded p-0.5 text-[var(--label-tertiary)] hover:bg-black/[0.05] hover:text-[var(--label-primary)] disabled:opacity-40"
              >
                <Trash2 className="h-3 w-3" aria-hidden="true" />
              </button>
            )}
          </div>
        </div>
      </div>
    </aside>
  );
}
