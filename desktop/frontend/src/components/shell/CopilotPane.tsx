import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { BookOpen, Cpu, Loader2, Send, Sparkles, Trash2, X } from "lucide-react";
import { AppleButton } from "../ui";
import { apiDelete, apiGet, streamSSE } from "../../services/apiClient";
import { STAGE_MATRIX, useStudioStore } from "../../store/useStudioStore";
import { AgentSessionPane } from "../../features/harness/AgentSessionPane";
import type { WorkstationSection } from "../../features/harness/workspaceState";
import type { CopilotCitation, CopilotMessage } from "../../types/api";
import { useLayoutStore } from "../../store/layoutStore";
import { ResizableSplitter } from "./ResizableSplitter";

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
export function CopilotPane({ docked = false, activeInDock = true }: { docked?: boolean; activeInDock?: boolean } = {}) {
  const {
    activeStageCode, activeStudio, activeProjectId, projects, fusedPlots,
    copilotOpen, setCopilotOpen, inspectorOpen, lockedTargetPlot, requestOpenHarness,
  } = useStudioStore();
  const auxWidth = useLayoutStore((s) => s.auxWidth);
  const sidebarWidth = useLayoutStore((s) => s.sidebarWidth);
  const sidebarCollapsed = useLayoutStore((s) => s.sidebarCollapsed);
  const effectiveOpen = docked ? activeInDock : copilotOpen;
  const [copilotMode, setCopilotMode] = useState<"rag" | "agent">("rag");
  const [visitedAgentMode, setVisitedAgentMode] = useState(false);
  const [messages, setMessages] = useState<CopilotMessage[]>([]);
  const [copilotInput, setCopilotInput] = useState("");
  const [copilotStreaming, setCopilotStreaming] = useState(false);
  const [notice, setNotice] = useState("");
  const [clearing, setClearing] = useState(false);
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
  const hydrated = useRef(false);
  const sending = useRef(false);
  useEffect(() => () => copilotAbortRef.current?.abort(), []);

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
              content: ev?.type === "done" ? String(ev.answer || textChunk || m.content)
                : textChunk ? m.content + String(textChunk) : m.content,
              citations:
                citations && citations.length > 0 ? citations : m.citations,
            };
          })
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
                  content:
                    m.content || "本次未收到有效回复。",
                }
              : m
          )
        );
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
              : m
          )
        );
      }
    );
  };

  const handleClearCopilot = async () => {
    if (clearing || sending.current || activeProjectId !== useStudioStore.getState().activeProjectId) return;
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
  return (
    <aside
      ref={panelRef}
      role={docked ? "region" : "dialog"}
      aria-label="AI 规划助手"
      data-testid="copilot-drawer"
      hidden={docked && !activeInDock}
      className={
        docked
          ? "flex h-full min-h-0 w-full flex-col overflow-hidden bg-[var(--surface-paper)]"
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
      <div className="flex h-full min-h-0 flex-1 flex-col overflow-hidden rounded-[inherit]">
      {/* Drawer Header */}
      <header className="flex items-center justify-between border-b border-[var(--separator)] bg-[var(--surface-paper)] px-3.5 py-2.5">
        <div className="flex items-center gap-2.5">
          <div className="flex h-7 w-7 items-center justify-center rounded-[8px] bg-[var(--accent-tint)] text-[var(--accent)]">
            <Sparkles className="h-3.5 w-3.5" />
          </div>
          <div>
            <div className="text-[13px] font-semibold text-[var(--label-primary)]">
              AI 规划助手
            </div>
            <div className="text-[11px] text-[var(--label-secondary)]">
              {currentStageMeta.name}
            </div>
          </div>
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={handleClearCopilot} disabled={copilotMode !== "rag" || copilotStreaming || clearing || !messages.length}
            className="rounded-lg p-1.5 text-[var(--label-secondary)] hover:bg-[var(--surface-secondary)] hover:text-[var(--label-primary)]"
            title="清空对话"
          >
            <Trash2 className="h-4 w-4" />
          </button>
          <button
            type="button"
            aria-label="收起助手" onClick={() => setCopilotOpen(false)}
            className="rounded-lg p-1.5 text-[var(--label-secondary)] hover:bg-[var(--surface-secondary)] hover:text-[var(--label-primary)]"
            title="收起助手 (Esc / Ctrl+/)"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </header>

      {/* Active Context Banner + Harness Handoff Pills */}
      <div className="space-y-1.5 border-b border-[var(--separator)] bg-[var(--surface-canvas)] px-3.5 py-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="apple-badge-neutral">
            {projectName.slice(0, 14)}
          </span>
          {lockedTargetPlot ? (
            <span className="apple-badge-accent ud-tabular">
              {lockedTargetPlot.name}{Number.isFinite(lockedTargetPlot.far) ? ` · FAR ${Number(lockedTargetPlot.far).toFixed(2)}` : ""}
            </span>
          ) : (
            <span className="apple-badge-neutral ud-tabular">
              {fusedPlots.length} 个地块
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1" role="group" aria-label="联动规划工作站">
          <span className="inline-flex items-center gap-1 text-[10.5px] font-medium text-[var(--label-secondary)]">
            <Cpu className="h-3 w-3 text-[var(--accent)]" aria-hidden="true" />
            工作站联动:
          </span>
          {HARNESS_HANDOFF_ACTIONS.map((item) => (
            <button
              key={item.section}
              type="button"
              data-testid={`copilot-handoff-${item.section}`}
              aria-label={item.ariaLabel}
              onClick={() => {
                requestOpenHarness(item.section);
              }}
              className="rounded-full border border-[var(--sep-hairline)] bg-[var(--surface-paper)] px-2 py-0.5 text-[10.5px] font-medium text-[var(--accent)] transition-colors duration-150 hover:bg-[var(--accent-tint)] focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {/* Mode Toggle: Statutory RAG vs Autonomous Tool Agent */}
      <div className="border-b border-[var(--separator)] bg-[var(--surface-paper)] px-3.5 py-2">
        <div
          role="group"
          aria-label="AI 规划助手模式"
          className="flex gap-0.5 rounded-[9px] border border-[var(--sep-hairline)] bg-[var(--surface-secondary)] p-0.5 text-[11px]"
        >
          <button
            type="button"
            data-testid="copilot-mode-rag"
            aria-pressed={copilotMode === "rag"}
            onClick={() => setCopilotMode("rag")}
            className="flex-1 rounded-[7px] px-2 py-1 font-medium text-[var(--label-secondary)] transition-colors duration-150 aria-pressed:bg-[var(--surface-paper)] aria-pressed:text-[var(--accent)] aria-pressed:shadow-2xs"
          >
            法规问答
          </button>
          <button
            type="button"
            data-testid="copilot-mode-agent"
            aria-pressed={copilotMode === "agent"}
            onClick={() => {
              setVisitedAgentMode(true);
              setCopilotMode("agent");
            }}
            className="flex-1 rounded-[7px] px-2 py-1 font-medium text-[var(--label-secondary)] transition-colors duration-150 aria-pressed:bg-[var(--surface-paper)] aria-pressed:text-[var(--accent)] aria-pressed:shadow-2xs"
          >
            自主工具 Agent
          </button>
        </div>
      </div>

      {copilotMode === "rag" ? (
        <>
          {/* Messages Stream */}
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3.5">
        {notice && <p role="alert" className="text-xs text-[#983914]">{notice}</p>}
        {!messages.length && <p className="text-sm text-[var(--label-secondary)]">可以从当前项目、地块指标或规划规范问起。</p>}
        {messages.map((msg) => (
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
            </div>

            <div
              className={`max-w-[92%] whitespace-pre-wrap rounded-[14px] px-3.5 py-2.5 text-[12.5px] leading-[1.6] ${
                msg.role === "user"
                  ? "rounded-br-[4px] bg-[var(--accent)] text-white"
                  : "rounded-bl-[4px] border border-[var(--separator)] bg-[var(--surface-canvas)] text-[var(--label-primary)]"
              }`}
            >
              {msg.content ||
                (msg.streaming ? "正在检索规范库并生成回复…" : "")}
            </div>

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
        ))}
        <div ref={chatEndRef} />
      </div>

      {/* Quick Prompts & Input Box */}
      <div className="space-y-2 border-t border-[var(--separator)] bg-[var(--surface-canvas)] p-3">
        <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
          {QUICK_COPILOT_PROMPTS.map((qp, idx) => (
            <button
              key={idx}
              type="button"
              onClick={() => { setCopilotInput(qp); inputRef.current?.focus({ preventScroll: true }); }}
              disabled={copilotStreaming}
              className="shrink-0 rounded-full border border-[var(--separator-opaque)] bg-white px-2.5 py-1 text-[11px] text-[var(--label-primary)] transition-colors hover:bg-[var(--surface-secondary)] disabled:opacity-50"
            >
              {qp.slice(0, 16)}…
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
            ref={inputRef} aria-label="向 AI 规划助手提问" type="text"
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
              ? "flex min-h-0 flex-1 flex-col overflow-hidden bg-[var(--surface-canvas)] p-2.5"
              : "hidden"
          }
          aria-hidden={copilotMode !== "agent"}
          data-testid="copilot-agent-panel"
        >
          <AgentSessionPane
            compact
            project={{ project: activeProjectId }}
            active={copilotOpen && copilotMode === "agent"}
            onOpenFullWorkspace={() => requestOpenHarness("orchestrator", "agent")}
          />
        </div>
      )}
      </div>
    </aside>
  );
}
