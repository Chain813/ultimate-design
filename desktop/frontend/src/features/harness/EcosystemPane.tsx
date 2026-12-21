import { useEffect, useMemo, useRef, useState } from "react";
import type { Project } from "./contract";
import { button, card, hint, input, primary, row, section } from "./HarnessControls";
import { listS4Parcels, listS4Studies, type S4ParcelItem, type S4SavedStudy } from "./s4Client";
import {
  callReadOnlyMcpRpc,
  createDemand,
  evaluateNegotiation,
  fetchStudentAudit,
  getCourseTemplate,
  importCourseTemplate,
  listDemands,
  listReadOnlyMcpTools,
  type DemandIntent,
  type DemandPriority,
  type NegotiationEvalResponse,
  type StakeholderDemand,
  type StakeholderGroup,
  type StudentAuditResponse,
} from "./s5Client";
import {
  collectProjectTargets,
  demandStatusText,
  deriveWorkspaceNegotiationActions,
  formatAttributionSummary,
  isMcpWriteDenied,
  NEGOTIATION_OP_OPTIONS,
  negotiationOpLabel,
  type NegotiationActionDraft,
} from "./s5Logic";
import { listProposalTree, listWorkingAnchors, type ProposalTreeNode, type WorkingAnchor } from "./sp1Client";
import type { HarnessWorkspaceState } from "./workspaceState";

interface Props {
  project: Project;
  workspace: HarnessWorkspaceState;
  active?: boolean;
  onTreeUpdated?: () => void;
}

export function EcosystemPane({ project, workspace, active = true, onTreeUpdated }: Props) {
  const [demands, setDemands] = useState<StakeholderDemand[]>([]);
  const [anchors, setAnchors] = useState<WorkingAnchor[]>([]);
  const [parcels, setParcels] = useState<S4ParcelItem[]>([]);
  const [savedStudies, setSavedStudies] = useState<S4SavedStudy[]>([]);
  const [treeNodes, setTreeNodes] = useState<ProposalTreeNode[]>([]);

  const [group, setGroup] = useState<StakeholderGroup>("resident");
  const [label, setLabel] = useState("片区居民代表");
  const [targetUid, setTargetUid] = useState("");
  const [priority, setPriority] = useState<DemandPriority>("must");
  const [intent, setIntent] = useState<DemandIntent>("open_access");
  const [summary, setSummary] = useState("希望开放北侧出入口并增加步行连通。");

  // User-managed / workspace-loaded Variant A & Variant B actions (zero hardcoded close_gate / open_gate stubs)
  const [variantAActions, setVariantAActions] = useState<NegotiationActionDraft[]>([]);
  const [variantBActions, setVariantBActions] = useState<NegotiationActionDraft[]>([]);
  const [actionSourceLabel, setActionSourceLabel] = useState("");
  const actionsTouchedRef = useRef(false);

  const [draftVariant, setDraftVariant] = useState<"A" | "B">("A");
  const [draftTargetUid, setDraftTargetUid] = useState("");
  const [draftOp, setDraftOp] = useState<string>("repair");
  const [draftSummary, setDraftSummary] = useState("");

  const [evalRes, setEvalRes] = useState<NegotiationEvalResponse | null>(null);

  const [tplFmt, setTplFmt] = useState<"yaml" | "json">("yaml");
  const [tplText, setTplText] = useState("");
  const [audit, setAudit] = useState<StudentAuditResponse | null>(null);

  const [mcpTools, setMcpTools] = useState<Array<{ name: string; description: string }>>([]);
  const [mcpResult, setMcpResult] = useState<Record<string, unknown> | null>(null);

  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (!active) return;
    const ctrl = new AbortController();
    Promise.all([
      listDemands(project.project, ctrl.signal),
      getCourseTemplate(project.project, "yaml", ctrl.signal),
      listReadOnlyMcpTools(project.project, ctrl.signal),
      listWorkingAnchors(project.project, ctrl.signal).catch(() => ({ items: [] as WorkingAnchor[] })),
      listS4Parcels(project.project, ctrl.signal).catch(() => ({ parcels: [] as S4ParcelItem[] })),
      listS4Studies(project.project, 15, ctrl.signal).catch(() => ({ items: [] as S4SavedStudy[] })),
      listProposalTree(project.project, ctrl.signal).catch(() => ({ items: [] as ProposalTreeNode[] })),
    ])
      .then(([d, t, m, a, p, s, tr]) => {
        if (ctrl.signal.aborted) return;
        setDemands(d.demands || []);
        setTplText((prev) => (prev ? prev : t.serialized || ""));
        setMcpTools(m.tools || []);
        setAnchors(a.items || []);
        setParcels(p.parcels || []);
        setSavedStudies(s.items || []);
        setTreeNodes(tr.items || []);
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) setError(e instanceof Error ? e.message : "加载协商与教学数据失败");
      });
    return () => ctrl.abort();
  }, [project.project, active]);

  const projectTargets = useMemo(
    () => collectProjectTargets(workspace, anchors, parcels, demands),
    [workspace, anchors, parcels, demands],
  );

  // Default target pickers to the first real project stable_uid once loaded
  useEffect(() => {
    if (!targetUid && projectTargets.length > 0) {
      setTargetUid(projectTargets[0].uid);
    }
    if (!draftTargetUid && projectTargets.length > 0) {
      setDraftTargetUid(projectTargets[0].uid);
    }
  }, [projectTargets, targetUid, draftTargetUid]);

  const derivedActions = useMemo(
    () => deriveWorkspaceNegotiationActions(workspace, savedStudies, treeNodes),
    [workspace, savedStudies, treeNodes],
  );

  // Auto-seed Variant A/B actions from live workspace/saved studies/tree if user hasn't manually edited them yet
  useEffect(() => {
    if (actionsTouchedRef.current) return;
    if (derivedActions.variantA.length > 0 || derivedActions.variantB.length > 0) {
      setVariantAActions(derivedActions.variantA);
      setVariantBActions(derivedActions.variantB);
      setActionSourceLabel(derivedActions.sourceLabel);
    }
  }, [derivedActions]);

  const handleLoadFromWorkspace = () => {
    if (derivedActions.variantA.length === 0 && derivedActions.variantB.length === 0) {
      setNotice("当前工程暂无已生成的 R0/S4/方案树动作，请直接在下方为方案 A/B 添加绑定真实对象的动作。");
      return;
    }
    actionsTouchedRef.current = false;
    setVariantAActions(derivedActions.variantA);
    setVariantBActions(derivedActions.variantB);
    setActionSourceLabel(derivedActions.sourceLabel);
    setNotice(`已载入真实工程方案动作（来源：${derivedActions.sourceLabel}）。`);
  };

  const handleAddAction = () => {
    const cleanUid = draftTargetUid.trim();
    if (!cleanUid) {
      setError("请先为动作选择或输入绑定的项目对象 stable_uid。");
      return;
    }
    setError("");
    actionsTouchedRef.current = true;
    const list = draftVariant === "A" ? variantAActions : variantBActions;
    const nextAction: NegotiationActionDraft = {
      action_ref: `${draftVariant.toLowerCase()}_act_${list.length + 1}`,
      target_stable_uid: cleanUid,
      op: draftOp,
      summary: draftSummary.trim() || negotiationOpLabel(draftOp),
      source: "人工编辑",
    };
    if (draftVariant === "A") setVariantAActions([...list, nextAction]);
    else setVariantBActions([...list, nextAction]);
    setDraftSummary("");
  };

  const handleRemoveAction = (which: "A" | "B", idx: number) => {
    actionsTouchedRef.current = true;
    if (which === "A") setVariantAActions((prev) => prev.filter((_, i) => i !== idx));
    else setVariantBActions((prev) => prev.filter((_, i) => i !== idx));
  };

  const handleUpdateActionOp = (which: "A" | "B", idx: number, nextOp: string) => {
    actionsTouchedRef.current = true;
    const updater = (prev: NegotiationActionDraft[]) =>
      prev.map((item, i) => (i === idx ? { ...item, op: nextOp } : item));
    if (which === "A") setVariantAActions(updater);
    else setVariantBActions(updater);
  };

  const handleAddDemand = async () => {
    const cleanUid = targetUid.trim();
    if (!cleanUid) {
      setError("请先选择或填写诉求绑定的对象 stable_uid。");
      return;
    }
    setBusy("登记多方诉求");
    setError("");
    try {
      const res = await createDemand({
        project_id: project.project,
        stakeholder_group: group,
        stakeholder_label: label,
        target_stable_uid: cleanUid,
        priority,
        intent,
        summary,
      });
      setDemands((prev) => [...prev, res.item]);
      if (!draftTargetUid) setDraftTargetUid(res.item.target_stable_uid);
      setNotice(`已绑定对象 ${res.item.target_stable_uid} 登记诉求 ${res.item.demand_id}。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "登记诉求失败");
    } finally {
      setBusy("");
    }
  };

  const handleEvaluateRound = async () => {
    if (variantAActions.length === 0 && variantBActions.length === 0) {
      setError("请先从当前工程载入或手动添加至少一条方案 A / 方案 B 动作后再评估协商矩阵。");
      return;
    }
    setBusy("生成双向追溯协商矩阵");
    setError("");
    try {
      const res = await evaluateNegotiation({
        project_id: project.project,
        title: "A/B 多方协商比选",
        variant_a_actions: variantAActions.map((a) => ({
          action_ref: a.action_ref,
          target_stable_uid: a.target_stable_uid,
          op: a.op,
          summary: a.summary,
        })),
        variant_b_actions: variantBActions.map((a) => ({
          action_ref: a.action_ref,
          target_stable_uid: a.target_stable_uid,
          op: a.op,
          summary: a.summary,
        })),
        save_round: true,
        register_tree: true,
      });
      setEvalRes(res);
      onTreeUpdated?.();
      setNotice("已完成本轮双向追溯矩阵评估并登记至方案树。");
    } catch (e) {
      setError(e instanceof Error ? e.message : "协商比选评估失败");
    } finally {
      setBusy("");
    }
  };

  const handleSaveTemplate = async () => {
    setBusy("导入教师课程任务书模板");
    setError("");
    try {
      const res = await importCourseTemplate({ project_id: project.project, format: tplFmt, content: tplText });
      setTplText(res.serialized);
      setNotice("已保存教师课程任务书模板至独立方案库。");
    } catch (e) {
      setError(e instanceof Error ? e.message : "模板校验失败");
    } finally {
      setBusy("");
    }
  };

  const handleAudit = async () => {
    setBusy("汇总学生署名占比与决策审计链");
    setError("");
    try {
      const res = await fetchStudentAudit(project.project);
      setAudit(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "生成学生审计包失败");
    } finally {
      setBusy("");
    }
  };

  const handleMcpTest = async (toolName: string) => {
    setBusy(`调用只读 MCP: ${toolName}`);
    setError("");
    try {
      const res = await callReadOnlyMcpRpc(project.project, {
        jsonrpc: "2.0",
        id: 1,
        method: "tools/call",
        params: { name: toolName, arguments: { project_id: project.project } },
      });
      setMcpResult(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "MCP 调用失败");
    } finally {
      setBusy("");
    }
  };

  const hasActions = variantAActions.length > 0 || variantBActions.length > 0;

  return (
    <div className="flex flex-col gap-2.5 text-[11px]">
      {busy && <p className="text-blue-700" role="status">{busy}…</p>}
      {error && <p className="rounded-lg bg-rose-50 p-2 text-rose-800" role="alert">{error}</p>}
      {notice && <p className="rounded-lg bg-emerald-50 p-2 text-emerald-800" role="status">{notice}</p>}

      {/* 1. S5 Stakeholder Negotiation & Bidirectional Traceability Matrix */}
      <div className={section}>
        <div className="font-semibold text-slate-900">1. S5 多方诉求协商与双向追溯矩阵</div>
        <p className={hint}>每条诉求必须绑定具体项目对象 stable_uid，真实对比方案 A/B 动作的响应与冲突。</p>

        {projectTargets.length > 0 && (
          <label className="mt-1 block space-y-0.5">
            <span className="text-[10px] text-slate-600">快速选用项目真实对象（锚点 / 地块 / 推演对象）</span>
            <select
              aria-label="选择项目真实对象"
              className={input + " text-[11px]"}
              value={projectTargets.some((t) => t.uid === targetUid) ? targetUid : ""}
              onChange={(e) => {
                const v = e.currentTarget.value;
                if (v) {
                  setTargetUid(v);
                  setDraftTargetUid(v);
                }
              }}
            >
              <option value="">— 从当前工程对象选择 —</option>
              {projectTargets.map((t) => (
                <option key={t.uid} value={t.uid}>
                  [{t.source}] {t.label}
                </option>
              ))}
            </select>
          </label>
        )}

        <div className="mt-1.5 grid grid-cols-2 gap-1.5">
          <select aria-label="利益方分组" className="rounded border border-slate-300 bg-white px-1.5 py-0.5" value={group}
            onChange={(e) => { const v = e.currentTarget.value as StakeholderGroup; setGroup(v); }}>
            <option value="resident">居民</option>
            <option value="merchant">商户</option>
            <option value="government">规划/部门</option>
            <option value="heritage_expert">文保专家</option>
            <option value="developer">实施主体</option>
          </select>
          <input aria-label="绑定对象 stable_uid" className="rounded border border-slate-300 px-1.5 py-0.5" value={targetUid}
            onChange={(e) => { const v = e.currentTarget.value; setTargetUid(v); }} placeholder="对象 stable_uid（如 plot_101 / anc_...）" />
          <input aria-label="利益方称呼" className="rounded border border-slate-300 px-1.5 py-0.5" value={label}
            onChange={(e) => { const v = e.currentTarget.value; setLabel(v); }} />
          <select aria-label="诉求意图" className="rounded border border-slate-300 bg-white px-1.5 py-0.5" value={intent}
            onChange={(e) => { const v = e.currentTarget.value as DemandIntent; setIntent(v); }}>
            <option value="open_access">开放通行</option>
            <option value="preserve">保留保护</option>
            <option value="add_service">增补公服/绿地</option>
            <option value="limit_height">控制高度</option>
            <option value="business_vitality">商业活化</option>
          </select>
        </div>
        <div className={`${row} mt-1`}>
          <select aria-label="诉求优先级" className="rounded border border-slate-300 bg-white px-1.5 py-0.5" value={priority}
            onChange={(e) => { const v = e.currentTarget.value as DemandPriority; setPriority(v); }}>
            <option value="must">刚性(must)</option>
            <option value="high">高(high)</option>
            <option value="normal">一般</option>
          </select>
          <input aria-label="诉求内容" className="flex-1 rounded border border-slate-300 px-1.5 py-0.5" value={summary}
            onChange={(e) => { const v = e.currentTarget.value; setSummary(v); }} />
        </div>
        <div className={`${row} mt-1.5`}>
          <button type="button" className={button} disabled={!!busy || !targetUid.trim()} onClick={() => void handleAddDemand()}>
            登记绑定诉求
          </button>
          <span className={hint}>已登记诉求：{demands.length} 条</span>
        </div>

        {/* Variant A / B real action builder bound to project targets */}
        <div className={`${card} mt-2`}>
          <div className="flex items-center justify-between gap-1">
            <span className="font-semibold text-slate-900">比选动作清单（方案 A {variantAActions.length} / 方案 B {variantBActions.length}）</span>
            <button type="button" className={button} disabled={!!busy} onClick={handleLoadFromWorkspace}>
              从工程成果载入
            </button>
          </div>
          {actionSourceLabel && <p className={hint}>动作来源：{actionSourceLabel}</p>}

          <div className="grid grid-cols-2 gap-1 text-[10px]">
            <select aria-label="动作所属方案" className="rounded border border-slate-300 bg-white px-1.5 py-0.5" value={draftVariant}
              onChange={(e) => setDraftVariant(e.currentTarget.value as "A" | "B")}>
              <option value="A">加入方案 A</option>
              <option value="B">加入方案 B</option>
            </select>
            <input aria-label="动作绑定对象" className="rounded border border-slate-300 bg-white px-1.5 py-0.5" placeholder="绑定 stable_uid"
              value={draftTargetUid} onChange={(e) => setDraftTargetUid(e.currentTarget.value)} />
            <select aria-label="动作类型" className="rounded border border-slate-300 bg-white px-1.5 py-0.5" value={draftOp}
              onChange={(e) => setDraftOp(e.currentTarget.value)}>
              {NEGOTIATION_OP_OPTIONS.map(([opVal, opText]) => (
                <option key={opVal} value={opVal}>{opText}</option>
              ))}
            </select>
            <input aria-label="动作摘要" className="rounded border border-slate-300 bg-white px-1.5 py-0.5" placeholder="说明（选填）"
              value={draftSummary} onChange={(e) => setDraftSummary(e.currentTarget.value)} />
          </div>
          <button type="button" className={button} disabled={!!busy || !draftTargetUid.trim()} onClick={handleAddAction}>
            添加到方案 {draftVariant}
          </button>

          {!hasActions ? (
            <p className={hint}>尚无方案 A/B 动作：可点击「从工程成果载入」同步 R0/S4/方案树动作，或手动添加绑定真实对象的动作。</p>
          ) : (
            <div className="space-y-1.5 text-[10px]">
              {(["A", "B"] as const).map((which) => {
                const list = which === "A" ? variantAActions : variantBActions;
                if (list.length === 0) return null;
                return (
                  <div key={which} className="space-y-1">
                    <div className="font-medium text-slate-700">方案 {which} 动作（{list.length}）</div>
                    {list.map((act, idx) => (
                      <div key={`${which}_${act.action_ref}_${idx}`} className="flex flex-wrap items-center gap-1 rounded bg-white/85 px-1.5 py-1">
                        <span className="font-mono text-slate-600">{act.target_stable_uid}</span>
                        <select
                          aria-label={`方案${which}动作${idx + 1}类型`}
                          className="rounded border border-slate-200 bg-white px-1 py-0.5 text-[10px]"
                          value={act.op}
                          onChange={(e) => handleUpdateActionOp(which, idx, e.currentTarget.value)}
                        >
                          {NEGOTIATION_OP_OPTIONS.map(([opVal, opText]) => (
                            <option key={opVal} value={opVal}>{opText}</option>
                          ))}
                          {!NEGOTIATION_OP_OPTIONS.some(([opVal]) => opVal === act.op) && (
                            <option value={act.op}>{act.op}</option>
                          )}
                        </select>
                        <span className="flex-1 truncate text-slate-600">{act.summary}</span>
                        <button type="button" className={button + " !min-h-6 !px-1.5 text-[10px]"} onClick={() => handleRemoveAction(which, idx)}>
                          移除
                        </button>
                      </div>
                    ))}
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div className={`${row} mt-1.5`}>
          <button
            type="button"
            className={primary}
            disabled={demands.length === 0 || !hasActions || !!busy}
            onClick={() => void handleEvaluateRound()}
          >
            评估 A/B 双向追溯矩阵 ({demands.length})
          </button>
        </div>

        {evalRes && (
          <div className="mt-1.5 rounded bg-slate-50 p-2 text-[10px]">
            <div className="font-semibold">
              方案 A 满足率：{evalRes.variant_a.summary.satisfaction_rate_pct ?? "数据不足"}%（冲突 {evalRes.variant_a.summary.conflict_count}）｜
              方案 B 满足率：{evalRes.variant_b.summary.satisfaction_rate_pct ?? "数据不足"}%（冲突 {evalRes.variant_b.summary.conflict_count}）
            </div>
            {evalRes.variant_b.demand_to_actions.map((r) => (
              <div key={r.demand_id} className="mt-0.5">
                · {r.stakeholder_label} [{r.target_stable_uid}] → B 案：{demandStatusText(r.status)} ({r.matched_action_refs.join(",") || "无"})
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 2. Teacher Course Brief Templates & Student Attribution */}
      <div className={section}>
        <div className="flex items-center justify-between">
          <span className="font-semibold text-slate-900">2. 教师课程任务书与学生署名审计</span>
          <select aria-label="任务书格式" className="rounded border border-slate-300 bg-white px-1.5 py-0.5 text-[10px]" value={tplFmt}
            onChange={(e) => { const v = e.currentTarget.value as "yaml" | "json"; setTplFmt(v); }}>
            <option value="yaml">YAML</option>
            <option value="json">JSON</option>
          </select>
        </div>
        <textarea
          aria-label="教师任务书模板内容"
          className="mt-1 w-full rounded border border-slate-300 p-1.5 font-mono text-[10px]"
          rows={4}
          value={tplText}
          onChange={(e) => { const v = e.currentTarget.value; setTplText(v); }}
        />
        <div className={`${row} mt-1`}>
          <button type="button" className={button} disabled={!!busy} onClick={() => void handleSaveTemplate()}>保存任务书模板</button>
          <button type="button" className={button} disabled={!!busy} onClick={() => void handleAudit()}>生成学生署名审计包</button>
        </div>
        {audit && (
          <div className="mt-1.5 rounded bg-slate-50 p-2 text-[10px]">
            <div className="font-medium text-slate-800">{formatAttributionSummary(audit)}</div>
            <div className={audit.policy_compliant ? "text-emerald-800" : "text-rose-800"}>
              课程规范检查：{audit.policy_compliant ? "符合任务书要求" : audit.policy_violations.join("；")}
            </div>
          </div>
        )}
      </div>

      {/* 3. Collapsed developer-only read-only MCP diagnostics */}
      <details className={section}>
        <summary className="cursor-pointer font-semibold text-slate-700">
          开发者只读 MCP 诊断（仅 {mcpTools.length} 个只读工具）
        </summary>
        <p className={hint}>外部 QGIS/CAD/AI 客户端仅可通过 stdio 或本机回环只读访问，写操作与越权访问 100% 拒绝。</p>
        <div className={`${row} mt-1 flex-wrap`}>
          <button type="button" className={button} disabled={!!busy} onClick={() => void handleMcpTest("get_authorized_project_meta")}>
            只读自检：项目元信息
          </button>
          <button type="button" className={button} disabled={!!busy} onClick={() => void handleMcpTest("execute_sql")}>
            安全自检：越权写库拦截
          </button>
        </div>
        {mcpResult && (
          <div className={`mt-1.5 rounded p-1.5 text-[10px] ${isMcpWriteDenied(mcpResult) ? "bg-emerald-50 text-emerald-900" : "bg-slate-50 text-slate-800"}`}>
            {isMcpWriteDenied(mcpResult)
              ? "越权写操作已按预期拒绝（-32601 PERMISSION_DENIED_READONLY_MCP）。"
              : `只读返回：${JSON.stringify(mcpResult).slice(0, 180)}`}
          </div>
        )}
      </details>
    </div>
  );
}
