import type { InteractiveCardSpec, UiAction } from "../../utils/uiActionBus";
import type { AgentStreamState, AgentTimelineItem, AgentToolCallEntry } from "./agentLogic";

export type NormalizedTurnEvent =
  | { type: "thought"; id: string; text: string; durationMs?: number }
  | {
      type: "tool";
      id: string;
      callId: string;
      name: string;
      status: "running" | "ok" | "error";
      riskLevel?: string;
      durationMs?: number;
      receiptId?: string;
      guardDecision?: string;
      reasonCode?: string;
      summary?: unknown;
      overlaySummary?: unknown;
    }
  | {
      type: "approval";
      id: string;
      approvalId: string;
      toolName: string;
      riskLevel?: string;
      status: string;
      previewSummary?: string;
      estimatedCostCny?: number;
      arguments?: Record<string, unknown>;
    }
  | { type: "assistant"; id: string; markdown: string; streaming?: boolean }
  | {
      type: "artifact";
      id: string;
      artifactId: string;
      title: string;
      mimeType: string;
      content?: string;
      url?: string;
      version: number;
    }
  | { type: "ui_action"; id: string; action: UiAction }
  | { type: "interactive_card"; id: string; card: InteractiveCardSpec }
  | { type: "notice"; id: string; kind: "compaction" | "soft_pause" | "doom_loop"; message: string }
  | { type: "error"; id: string; message: string };

export interface NormalizedTurn {
  id: string;
  index: number;
  userPrompt: string;
  status: "streaming" | "awaiting_approval" | "completed" | "error";
  durationMs: number;
  toolCount: number;
  events: NormalizedTurnEvent[];
}

function mapToolStatus(status?: string | null): "running" | "ok" | "error" {
  const s = String(status ?? "").toLowerCase();
  if (s === "completed" || s === "succeeded" || s === "ok" || s === "approved") return "ok";
  if (s === "failed" || s === "error" || s === "denied" || s === "blocked") return "error";
  return "running";
}

function extractArtifactFromTool(tc: AgentToolCallEntry): NormalizedTurnEvent | null {
  const summary = tc.summary;
  if (!summary || typeof summary !== "object") return null;
  const obj = summary as Record<string, unknown>;
  const html = typeof obj.html === "string" ? obj.html : undefined;
  const markdown =
    typeof obj.markdown === "string"
      ? obj.markdown
      : typeof obj.report_markdown === "string"
      ? obj.report_markdown
      : undefined;
  const url =
    typeof obj.artifact_url === "string"
      ? obj.artifact_url
      : typeof obj.url === "string"
      ? obj.url
      : undefined;
  const title =
    (typeof obj.title === "string" && obj.title.trim()) ||
    (typeof obj.artifact_title === "string" && obj.artifact_title.trim()) ||
    `${tc.tool_name} 产物`;

  if (html) {
    return {
      type: "artifact",
      id: `artifact-${tc.call_id}`,
      artifactId: `tool-${tc.call_id}`,
      title,
      mimeType: "text/html",
      content: html,
      version: 1,
    };
  }
  if (markdown) {
    return {
      type: "artifact",
      id: `artifact-${tc.call_id}`,
      artifactId: `tool-${tc.call_id}`,
      title,
      mimeType: "text/markdown",
      content: markdown,
      version: 1,
    };
  }
  if (url) {
    const mimeType =
      typeof obj.mime_type === "string" && obj.mime_type
        ? obj.mime_type
        : url.toLowerCase().endsWith(".pdf")
        ? "application/pdf"
        : /\.(png|jpe?g|webp|gif)(\?|$)/i.test(url)
        ? "image/png"
        : "text/plain";
    return {
      type: "artifact",
      id: `artifact-${tc.call_id}`,
      artifactId: `tool-${tc.call_id}`,
      title,
      mimeType,
      url,
      version: 1,
    };
  }
  return null;
}

/**
 * Normalizes the flat AgentStreamState timeline into structured Antigravity-style Turn objects
 * with aggregated tool counts, durations, inline approvals, flat assistant output, and extracted artifacts.
 */
export function normalizeAgentTurns(state: AgentStreamState): NormalizedTurn[] {
  const turns: NormalizedTurn[] = [];
  let current: NormalizedTurn | null = null;

  const ensureTurn = (seedId: string, prompt = ""): NormalizedTurn => {
    if (!current) {
      current = {
        id: `turn-${turns.length + 1}-${seedId}`,
        index: turns.length + 1,
        userPrompt: prompt,
        status: "completed",
        durationMs: 0,
        toolCount: 0,
        events: [],
      };
      turns.push(current);
    }
    return current;
  };

  for (const item of state.timeline as AgentTimelineItem[]) {
    if (item.kind === "user_message") {
      current = {
        id: `turn-${turns.length + 1}-${item.id}`,
        index: turns.length + 1,
        userPrompt: item.content,
        status: "completed",
        durationMs: 0,
        toolCount: 0,
        events: [],
      };
      turns.push(current);
      continue;
    }

    const turn = ensureTurn(item.id);

    if (item.kind === "thought") {
      if (typeof item.durationMs === "number" && Number.isFinite(item.durationMs) && item.durationMs > 0) {
        turn.durationMs += item.durationMs;
      }
      turn.events.push({
        type: "thought",
        id: item.id,
        text: item.content,
        durationMs: item.durationMs,
      });
      continue;
    }

    if (item.kind === "assistant_message") {
      turn.events.push({
        type: "assistant",
        id: item.id,
        markdown: item.content,
        streaming: Boolean(item.streaming),
      });
      if (item.streaming && turn.status !== "awaiting_approval") turn.status = "streaming";
      continue;
    }

    if (item.kind === "tool_call") {
      const tc = state.toolCalls[item.call_id];
      if (!tc) continue;
      const existingToolIndex = turn.events.findIndex(
        (ev) => ev.type === "tool" && ev.callId === tc.call_id,
      );
      const mappedStatus = mapToolStatus(tc.status);
      const toolEvent: NormalizedTurnEvent = {
        type: "tool",
        id: item.id,
        callId: tc.call_id,
        name: tc.tool_name,
        status: mappedStatus,
        riskLevel: tc.risk_level ?? undefined,
        durationMs: tc.duration_ms ?? undefined,
        receiptId: tc.receipt_id ?? undefined,
        guardDecision: tc.guard_decision ?? undefined,
        reasonCode: tc.reason_code ?? undefined,
        summary: tc.summary,
        overlaySummary: tc.overlay_summary,
      };
      if (existingToolIndex >= 0) {
        turn.events[existingToolIndex] = toolEvent;
      } else {
        turn.toolCount += 1;
        if (typeof tc.duration_ms === "number" && Number.isFinite(tc.duration_ms) && tc.duration_ms > 0) {
          turn.durationMs += tc.duration_ms;
        }
        turn.events.push(toolEvent);
      }
      if (mappedStatus === "running" && turn.status !== "awaiting_approval") {
        turn.status = "streaming";
      }
      const artifact = extractArtifactFromTool(tc);
      if (
        artifact &&
        artifact.type === "artifact" &&
        !turn.events.some((ev) => ev.type === "artifact" && ev.artifactId === artifact.artifactId)
      ) {
        turn.events.push(artifact);
      }
      continue;
    }

    if (item.kind === "approval") {
      const ap = state.approvals[item.approval_id];
      if (!ap) continue;
      if (ap.status === "pending") {
        turn.status = "awaiting_approval";
      }
      turn.events.push({
        type: "approval",
        id: item.id,
        approvalId: ap.approval_id,
        toolName: ap.tool_name,
        riskLevel: ap.risk_level ?? undefined,
        status: ap.status,
        previewSummary: ap.preview_summary ?? undefined,
        estimatedCostCny: ap.estimated_cost_cny ?? undefined,
        arguments: ap.arguments ?? undefined,
      });
      continue;
    }

    if (item.kind === "ui_action") {
      turn.events.push({
        type: "ui_action",
        id: item.id,
        action: item.action,
      });
      continue;
    }

    if (item.kind === "interactive_card") {
      turn.events.push({
        type: "interactive_card",
        id: item.id,
        card: item.card,
      });
      continue;
    }

    if (item.kind === "compaction" || item.kind === "soft_pause" || item.kind === "doom_loop") {
      turn.events.push({
        type: "notice",
        id: item.id,
        kind: item.kind,
        message: item.message,
      });
      if (item.kind === "doom_loop") turn.status = "error";
      continue;
    }

    if (item.kind === "error") {
      turn.status = "error";
      turn.events.push({
        type: "error",
        id: item.id,
        message: item.message,
      });
    }
  }

  return turns;
}

export function formatTurnStepSummary(turn: NormalizedTurn): string {
  const parts: string[] = [];
  const hasThought = turn.events.some((ev) => ev.type === "thought");
  if (turn.durationMs > 0) {
    parts.push(`已运行 ${(turn.durationMs / 1000).toFixed(1)}s`);
  }
  if (turn.toolCount > 0) {
    parts.push(`调用 ${turn.toolCount} 个求解器/工具`);
  }
  if (hasThought && turn.toolCount === 0) {
    parts.push("思考过程");
  }
  if (parts.length === 0) {
    return turn.status === "streaming" ? "正在推演…" : "已完成思考";
  }
  return parts.join(" · ");
}
