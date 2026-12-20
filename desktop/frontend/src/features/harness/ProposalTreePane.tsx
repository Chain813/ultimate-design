import { useEffect, useState } from "react";
import { GitBranch, GitCompareArrows, History, RotateCcw } from "lucide-react";
import { button, card, hint, input, primary, row, section } from "./HarnessControls";
import type { Project } from "./contract";
import {
  compareProposalTreeNodes,
  forkProposalTreeNode,
  listProposalTree,
  rollbackProposalTreeNode,
  type ProposalTreeNode,
  type TreeCompareResult,
} from "./sp1Client";

interface Props {
  project: Project;
  refreshSignal?: number;
}

const SKILL_NAMES: Record<string, string> = {
  renewal_variants: "拆改留比选",
  street_diagnosis: "街段筛查",
  neighborhood_15min: "15分钟生活圈",
  massing_study: "体块控规",
  negotiation: "诉求协商",
};

const ORIGIN_NAMES: Record<string, string> = {
  human: "人工",
  ai: "AI",
  ai_edited: "AI已改",
};

export function ProposalTreePane({ project, refreshSignal = 0 }: Props) {
  const [nodes, setNodes] = useState<ProposalTreeNode[]>([]);
  const [leftId, setLeftId] = useState("");
  const [rightId, setRightId] = useState("");
  const [forkTarget, setForkTarget] = useState("");
  const [forkTitle, setForkTitle] = useState("");
  const [forkNotes, setForkNotes] = useState("");
  const [compare, setCompare] = useState<TreeCompareResult | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function refresh() {
    setError("");
    try {
      const res = await listProposalTree(project.project);
      setNodes(res.items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "读取方案树失败。");
    }
  }

  useEffect(() => {
    void refresh();
  }, [project.project, refreshSignal]);

  async function handleFork() {
    if (!forkTarget || !forkTitle.trim()) return;
    setBusy("派生分支中");
    setError("");
    setNotice("");
    try {
      const created = await forkProposalTreeNode(forkTarget, {
        project_id: project.project,
        title: forkTitle.trim(),
        notes: forkNotes.trim(),
      });
      setForkTarget("");
      setForkTitle("");
      setForkNotes("");
      setNotice(`已派生新分支：${created.title}（${created.branch_label}）。`);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "派生分支失败。");
    } finally {
      setBusy("");
    }
  }

  async function handleCompare() {
    if (!leftId || !rightId) return;
    setBusy("比对同基线版本");
    setError("");
    setCompare(null);
    try {
      const res = await compareProposalTreeNodes({
        project_id: project.project,
        left_node_id: leftId,
        right_node_id: rightId,
      });
      setCompare(res);
    } catch (e) {
      const msg = e instanceof Error ? e.message : "版本比对失败。";
      setError(msg.includes("BASELINE_MISMATCH") ? "所选两版研究红线、底图快照或技能类型不同，严禁跨基线直接比对。" : msg);
    } finally {
      setBusy("");
    }
  }

  async function handleRollback(node: ProposalTreeNode) {
    setBusy("创建回退版本");
    setError("");
    setNotice("");
    try {
      const created = await rollbackProposalTreeNode(node.node_id, {
        project_id: project.project,
      });
      setNotice(`已无损回退并新增记录：${created.title}（历史分支完整保留）。`);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "回退失败。");
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="flex flex-col gap-2.5">
      <div className={card}>
        <div className="flex items-center gap-1.5 font-semibold">
          <History size={14} /> 方案版本树（{nodes.length} 节点）
        </div>
        <p className={hint}>
          在「方案 (R0)」或「生活圈 (R1)」保存/采纳后可登记到方案树，支持任意历史节点派生分支、同基线双版量化对比及非破坏式回退。
        </p>
      </div>

      {error && (
        <p role="alert" className="rounded-xl bg-rose-50 p-2 text-rose-800">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="rounded-xl bg-blue-50 p-2 text-blue-900">
          {notice}
        </p>
      )}

      {nodes.length === 0 ? (
        <p className={hint}>当前项目暂无已登记的方案树节点。</p>
      ) : (
        <div className="max-h-56 space-y-1.5 overflow-y-auto">
          {nodes.map((node) => (
            <div key={node.node_id} className={card}>
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="font-semibold truncate">
                    {node.parent_node_id ? "↳ " : ""}
                    {node.title}
                  </p>
                  <p className={hint}>
                    {SKILL_NAMES[node.skill_id] ?? node.skill_id} · {ORIGIN_NAMES[node.origin] ?? node.origin} ·{" "}
                    {node.branch_label}
                    {node.stale ? " · 已过期" : ""}
                  </p>
                </div>
                <span
                  className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] ${
                    node.status === "stale_needs_recompute" || node.stale
                      ? "bg-amber-100 text-amber-900 font-medium"
                      : "bg-slate-200/80"
                  }`}
                >
                  {node.status === "stale_needs_recompute" ? "证据已更新·需重算" : node.status}
                </span>
              </div>
              <div className={row}>
                <button
                  type="button"
                  className={button + (leftId === node.node_id ? " !bg-blue-600 !text-white" : "")}
                  onClick={() => setLeftId(node.node_id)}
                >
                  设为对比左
                </button>
                <button
                  type="button"
                  className={button + (rightId === node.node_id ? " !bg-blue-600 !text-white" : "")}
                  onClick={() => setRightId(node.node_id)}
                >
                  设为对比右
                </button>
                <button
                  type="button"
                  className={button}
                  onClick={() => {
                    setForkTarget(node.node_id);
                    setForkTitle(`${node.title} · 分支`);
                  }}
                >
                  <GitBranch size={12} /> 派生
                </button>
                <button type="button" className={button} disabled={!!busy} onClick={() => void handleRollback(node)}>
                  <RotateCcw size={12} /> 回退
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {forkTarget && (
        <div className={card}>
          <p className="font-semibold">从节点派生新分支</p>
          <input className={input} placeholder="分支名称" value={forkTitle} onChange={(e) => setForkTitle(e.currentTarget.value)} />
          <input className={input} placeholder="调整备注（选填）" value={forkNotes} onChange={(e) => setForkNotes(e.currentTarget.value)} />
          <div className={row}>
            <button type="button" className={button} onClick={() => setForkTarget("")}>
              取消
            </button>
            <button type="button" className={primary + " flex-1"} disabled={!forkTitle.trim() || !!busy} onClick={() => void handleFork()}>
              确认派生
            </button>
          </div>
        </div>
      )}

      {nodes.length >= 2 && (
        <section className={section}>
          <button
            type="button"
            className={primary}
            disabled={!leftId || !rightId || leftId === rightId || !!busy}
            onClick={() => void handleCompare()}
          >
            <GitCompareArrows size={13} className="mr-1" /> 同基线对比所选两版
          </button>
          {compare && (
            <div className={card} role="status">
              <p className="font-semibold">
                {compare.left.title} vs {compare.right.title}
              </p>
              <p className={hint}>
                动作数：{compare.action_summary.left_count} → {compare.action_summary.right_count}（完全一致{" "}
                {compare.action_summary.shared_exact_count} 项）
              </p>
              {compare.metric_diffs.length === 0 ? (
                <p className={hint}>暂无可比对的数值指标。</p>
              ) : (
                <ul className="space-y-0.5 text-[11px]">
                  {compare.metric_diffs.map((m) => (
                    <li key={m.metric} className="flex justify-between gap-2">
                      <span className="truncate">{m.metric}</span>
                      <span className="shrink-0 font-mono">
                        {m.left ?? "未知"} → {m.right ?? "未知"}
                        {m.delta !== null ? ` (${m.delta >= 0 ? "+" : ""}${m.delta})` : ""}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
