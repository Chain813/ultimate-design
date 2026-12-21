import type { S4ComparisonResponse, S4ParcelItem, S4SavedStudy, S4VariantResult } from "./s4Client.ts";
import { formatS4Metric, LAYOUT_LABELS } from "./s4Logic.ts";
import type { DemandMatrixRow, StakeholderDemand, StudentAuditResponse } from "./s5Client.ts";
import type { ProposalTreeNode, WorkingAnchor } from "./sp1Client.ts";
import type { HarnessWorkspaceState } from "./workspaceState.ts";

export interface NegotiationActionDraft {
  action_ref: string;
  target_stable_uid: string;
  op: string;
  summary: string;
  source?: string;
}

export interface ProjectTargetOption {
  uid: string;
  label: string;
  source: string;
}

export const NEGOTIATION_OP_OPTIONS: Array<[string, string]> = [
  ["repair", "保留修缮 (repair)"],
  ["preserve", "现状保护 (preserve)"],
  ["heritage_protect", "文保专项保护 (heritage_protect)"],
  ["reuse", "功能活化利用 (reuse)"],
  ["open_gate", "开放出入口 (open_gate)"],
  ["open_courtyard", "开放共享院落 (open_courtyard)"],
  ["pedestrian_link", "打通步行通道 (pedestrian_link)"],
  ["street_upgrade", "街道界面提升 (street_upgrade)"],
  ["add_pocket_park", "增补口袋公园 (add_pocket_park)"],
  ["add_facility", "增补公服设施 (add_facility)"],
  ["low_rise_massing", "低层控制体量 (low_rise_massing)"],
  ["courtyard_massing", "围合院落体块 (courtyard_massing)"],
  ["ground_floor_retail", "底层商业活化 (ground_floor_retail)"],
  ["podium_activate", "裙房商业激活 (podium_activate)"],
  ["close_gate", "出入口封闭管控 (close_gate)"],
  ["enclose_courtyard", "院落围合管控 (enclose_courtyard)"],
  ["high_intensity_redevelop", "高强度更新开发 (high_intensity_redevelop)"],
  ["tower_upgrade", "高层塔楼强化 (tower_upgrade)"],
  ["discuss_removal", "拆除讨论标记 (discuss_removal)"],
];

const OP_LABEL_MAP = new Map(NEGOTIATION_OP_OPTIONS);

export function negotiationOpLabel(op: string): string {
  return OP_LABEL_MAP.get(op) ?? op;
}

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

/** Collect deduplicated real project stable_uid targets from anchors, parcels, workspace outputs, and demands. */
export function collectProjectTargets(
  workspace: HarnessWorkspaceState,
  anchors: WorkingAnchor[] = [],
  parcels: S4ParcelItem[] = [],
  demands: StakeholderDemand[] = [],
): ProjectTargetOption[] {
  const seen = new Set<string>();
  const out: ProjectTargetOption[] = [];
  const push = (uid: string | undefined | null, label: string, source: string) => {
    const clean = String(uid || "").trim();
    if (!clean || seen.has(clean)) return;
    seen.add(clean);
    out.push({ uid: clean, label: label || clean, source });
  };

  for (const a of anchors) {
    push(a.anchor_id, `${a.label} (${a.anchor_id})`, "工作锚点");
  }
  for (const p of parcels) {
    push(p.parcel_ref, `${p.name} (${p.parcel_ref})`, "推敲地块");
  }
  if (workspace.latestMassing) {
    push(
      workspace.latestMassing.parcel_ref,
      `${workspace.latestMassing.parcel_name} (${workspace.latestMassing.parcel_ref})`,
      "S4 体块",
    );
  }
  for (const act of workspace.latestR0Actions) {
    push(act.target_stable_uid, `${act.target_stable_uid} (${act.op})`, "R0 推演");
  }
  if (workspace.latestDiag) {
    for (const r of workspace.latestDiag.roads.slice(0, 12)) {
      push(r.feature_ref, `${r.label} (${r.feature_ref})`, "S2 街段");
    }
    for (const pl of workspace.latestDiag.plot_diagnostics.slice(0, 12)) {
      push(pl.feature_ref, `${pl.label} (${pl.feature_ref})`, "S2 地块");
    }
  }
  for (const d of demands) {
    push(d.target_stable_uid, `${d.target_stable_uid} · ${d.stakeholder_label}`, "已登记诉求");
  }
  return out;
}

function mapR0OpToNegotiationOp(rawOp: string): string {
  const op = rawOp.trim().toLowerCase();
  if (op === "open_existing_gate") return "open_gate";
  if (op === "organize_courtyard") return "open_courtyard";
  if (op === "connect") return "pedestrian_link";
  if (op === "repair" || op === "reuse" || op === "discuss_removal") return op;
  return op || "repair";
}

function mapMassingVariantToAction(
  comp: S4ComparisonResponse,
  variant: S4VariantResult,
  prefix: "a" | "b",
): NegotiationActionDraft {
  const layout = variant.params.layout_type;
  const maxH = variant.metrics.max_height_m;
  const heightBlocked = variant.violations.some((v) => v.metric === "max_height_m");
  let op = "courtyard_massing";
  if (layout === "courtyard") {
    op = "courtyard_massing";
  } else if (layout === "podium_tower") {
    op = heightBlocked ? "tower_upgrade" : "podium_activate";
  } else if (layout === "point_towers") {
    op = "tower_upgrade";
  } else if (layout === "row_bars") {
    op = heightBlocked ? "high_intensity_redevelop" : (maxH != null && maxH <= 18 ? "low_rise_massing" : "courtyard_massing");
  }
  const layoutName = LAYOUT_LABELS[layout] ?? layout;
  return {
    action_ref: `s4_${prefix}_${comp.parcel_ref}`,
    target_stable_uid: comp.parcel_ref,
    op,
    summary: `${layoutName}（FAR ${formatS4Metric(variant.metrics.far, "", 2)} · 高 ${formatS4Metric(maxH, "m", 1)}）`,
    source: "S4 体块推敲",
  };
}

function extractTreeActions(node: ProposalTreeNode, prefix: string): NegotiationActionDraft[] {
  const raw = node.payload?.actions;
  if (!Array.isArray(raw)) return [];
  const out: NegotiationActionDraft[] = [];
  for (let i = 0; i < raw.length; i++) {
    const item = raw[i] as Record<string, unknown>;
    const uid = String(
      item?.target_stable_uid ??
        item?.feature_ref ??
        (item?.action as Record<string, unknown> | undefined)?.feature_ref ??
        (item?.action as Record<string, unknown> | undefined)?.corridor_ref ??
        "",
    ).trim();
    const op = String(
      item?.op ?? (item?.action as Record<string, unknown> | undefined)?.op ?? "",
    ).trim();
    if (!uid || !op) continue;
    out.push({
      action_ref: String(item?.action_ref || item?.id || `${prefix}_${i + 1}`),
      target_stable_uid: uid,
      op: mapR0OpToNegotiationOp(op),
      summary: String(item?.summary || `${node.title} · ${negotiationOpLabel(mapR0OpToNegotiationOp(op))}`),
      source: `方案树 · ${node.title}`,
    });
  }
  return out;
}

/**
 * Derive real Variant A & Variant B actions from workspace R0/S4 outputs, saved S4 studies,
 * or saved Proposal Tree nodes. Never substitutes hardcoded close_gate / open_gate stubs.
 */
export function deriveWorkspaceNegotiationActions(
  workspace: HarnessWorkspaceState,
  savedStudies: S4SavedStudy[] = [],
  treeNodes: ProposalTreeNode[] = [],
): {
  variantA: NegotiationActionDraft[];
  variantB: NegotiationActionDraft[];
  sourceLabel: string;
} {
  if (workspace.latestR0Actions.length > 0) {
    const variantA: NegotiationActionDraft[] = [];
    const variantB: NegotiationActionDraft[] = [];
    for (const act of workspace.latestR0Actions) {
      const mapped: NegotiationActionDraft = {
        action_ref: act.action_ref,
        target_stable_uid: act.target_stable_uid,
        op: mapR0OpToNegotiationOp(act.op),
        summary: act.summary,
        source: "R0 拆改留",
      };
      if (act.variant === "B") variantB.push(mapped);
      else variantA.push(mapped);
    }
    return { variantA, variantB, sourceLabel: "R0 拆改留推演动作" };
  }

  const massing = workspace.latestMassing ?? savedStudies.find((s) => s?.comparison?.variant_a && s?.comparison?.variant_b)?.comparison ?? null;
  if (massing) {
    return {
      variantA: [mapMassingVariantToAction(massing, massing.variant_a, "a")],
      variantB: [mapMassingVariantToAction(massing, massing.variant_b, "b")],
      sourceLabel: workspace.latestMassing
        ? `S4 体块方案（${massing.parcel_name}）`
        : `已保存 S4 体块研究（${massing.parcel_name}）`,
    };
  }

  const freshNodes = treeNodes.filter((n) => !n.stale);
  const candidates = freshNodes.length > 0 ? freshNodes : treeNodes;
  const withActions = candidates.filter((n) => extractTreeActions(n, "t").length > 0);
  if (withActions.length > 0) {
    const variantA = extractTreeActions(withActions[0], "tree_a");
    const variantB = withActions.length > 1 ? extractTreeActions(withActions[1], "tree_b") : [];
    return {
      variantA,
      variantB,
      sourceLabel: withActions.length > 1
        ? `方案树（${withActions[0].title} vs ${withActions[1].title}）`
        : `方案树（${withActions[0].title}）`,
    };
  }

  return { variantA: [], variantB: [], sourceLabel: "" };
}
