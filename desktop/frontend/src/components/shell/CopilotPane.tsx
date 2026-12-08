import { useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, Loader2, Send, Sparkles, Trash2, X } from "lucide-react";
import { AppleButton } from "../ui";
import { apiDelete, apiGet, streamSSE } from "../../services/apiClient";
import { STAGE_MATRIX, useStudioStore } from "../../store/useStudioStore";
import type { CopilotCitation, CopilotMessage } from "../../types/api";

const QUICK_COPILOT_PROMPTS = [
  "分析当前地块的空间短板与控规边界",
  "查询 GB 50180 日照与绿地率强制条款",
  "提出三方利益平衡的容积率奖励建议",
  "核查历史风貌街区的限高与退界要求",
];
export function CopilotPane() {
  const { activeStageCode, activeProjectId, projects, fusedPlots, copilotOpen, setCopilotOpen, lockedTargetPlot } = useStudioStore();
  const [messages, setMessages] = useState<CopilotMessage[]>([
    {
      id: "welcome-0",
      role: "assistant",
      content:
        "已连接当前项目数据与国家规划规范库。可以直接提问法规条文、地块指标或更新策略。",
      timestamp: "刚刚",
      stage_label: "规范库已就绪",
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
  useEffect(() => () => copilotAbortRef.current?.abort(), []);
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
  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, copilotStreaming]);
  const currentStageMeta = useMemo(() => {
    return (
      STAGE_MATRIX.find((s) => s.code === activeStageCode) || STAGE_MATRIX[5]
    );
  }, [activeStageCode]);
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
                    m.content || "已结合当前地块数据与规范库完成分析。",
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
                  timestamp: "本地离线回答",
                  content:
                    m.content ||
                    `当前处于本地离线模式（${
                      err.message
                    }）。建议重点核查「${
                      lockedTargetPlot?.name || "核心更新单元"
                    }」的建筑密度、绿视率及 GB 50180 日照间距要求。`,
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
        content: "对话已清空。可以直接输入新的规划或法规问题。",
        timestamp: "刚刚",
        stage_label: currentStageMeta.name,
      },
    ]);
  };
  if (!copilotOpen) return null;
  return (
    <aside
      data-testid="copilot-drawer"
      className="flex h-full min-h-0 flex-col bg-[var(--surface-paper)]"
    >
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
            onClick={handleClearCopilot}
            className="rounded-lg p-1.5 text-[var(--label-secondary)] hover:bg-[var(--surface-secondary)] hover:text-[var(--label-primary)]"
            title="清空对话"
          >
            <Trash2 className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={() => setCopilotOpen(false)}
            className="rounded-lg p-1.5 text-[var(--label-secondary)] hover:bg-[var(--surface-secondary)] hover:text-[var(--label-primary)]"
            title="收起助手 (Esc / Ctrl+/)"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </header>

      {/* Active Context Banner */}
      <div className="flex flex-wrap items-center gap-1.5 border-b border-[var(--separator)] bg-[var(--surface-canvas)] px-3.5 py-2 text-[11px]">
        <span className="apple-badge-neutral">
          {activeProject.name.slice(0, 14)}
        </span>
        {lockedTargetPlot ? (
          <span className="apple-badge-accent ud-tabular">
            {lockedTargetPlot.name} · FAR{" "}
            {Number(lockedTargetPlot.far ?? 0).toFixed(2)}
          </span>
        ) : (
          <span className="apple-badge-neutral ud-tabular">
            {fusedPlots.length} 个地块
          </span>
        )}
      </div>

      {/* Messages Stream */}
      <div className="flex-1 space-y-3 overflow-y-auto p-3.5">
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
              onClick={() => handleSendCopilot(qp)}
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
            disabled={copilotStreaming || !copilotInput.trim()}
          >
            {copilotStreaming ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Send className="h-4 w-4" />
            )}
          </AppleButton>
        </form>
      </div>
    </aside>
  );
}
