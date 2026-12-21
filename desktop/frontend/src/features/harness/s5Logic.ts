import type { DemandMatrixRow, StudentAuditResponse } from "./s5Client.ts";

export function demandStatusText(status: DemandMatrixRow["status"]): string {
  if (status === "addressed") return "已响应";
  if (status === "conflict") return "冲突";
  return "未响应";
}

export function formatAttributionSummary(audit: StudentAuditResponse | null): string {
  if (!audit) return "尚未生成审计";
  const a = audit.attribution;
  if (a.status !== "ok" || a.total_actions === 0) return "暂无可统计动作（数据不足）";
  return `总动作 ${a.total_actions} 项 · 人工 ${a.human_pct}% / AI编辑 ${a.ai_edited_pct}% / AI生成 ${a.ai_pct}%`;
}

export function isMcpWriteDenied(rpcReply: Record<string, unknown> | null): boolean {
  if (!rpcReply || typeof rpcReply.error !== "object" || rpcReply.error === null) return false;
  const err = rpcReply.error as { code?: number; message?: string };
  return err.code === -32601 && String(err.message || "").includes("PERMISSION_DENIED_READONLY_MCP");
}
