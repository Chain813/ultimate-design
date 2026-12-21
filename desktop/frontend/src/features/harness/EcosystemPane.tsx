import { useEffect, useState } from "react";
import type { Project } from "./contract";
import { button, hint, primary, row, section } from "./HarnessControls";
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
import { demandStatusText, formatAttributionSummary, isMcpWriteDenied } from "./s5Logic";

interface Props {
  project: Project;
  onTreeUpdated?: () => void;
}

export function EcosystemPane({ project, onTreeUpdated }: Props) {
  const [demands, setDemands] = useState<StakeholderDemand[]>([]);
  const [group, setGroup] = useState<StakeholderGroup>("resident");
  const [label, setLabel] = useState("片区居民代表");
  const [targetUid, setTargetUid] = useState("gate_01");
  const [priority, setPriority] = useState<DemandPriority>("must");
  const [intent, setIntent] = useState<DemandIntent>("open_access");
  const [summary, setSummary] = useState("希望开放北侧出入口并增加步行连通。");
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
    const ctrl = new AbortController();
    Promise.all([
      listDemands(project.project, ctrl.signal),
      getCourseTemplate(project.project, "yaml", ctrl.signal),
      listReadOnlyMcpTools(project.project, ctrl.signal),
    ])
      .then(([d, t, m]) => {
        if (ctrl.signal.aborted) return;
        setDemands(d.demands || []);
        setTplText(t.serialized || "");
        setMcpTools(m.tools || []);
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) setError(e instanceof Error ? e.message : "加载协商与教学数据失败");
      });
    return () => ctrl.abort();
  }, [project.project]);

  const handleAddDemand = async () => {
    setBusy("登记多方诉求");
    setError("");
    try {
      const res = await createDemand({
        project_id: project.project,
        stakeholder_group: group,
        stakeholder_label: label,
        target_stable_uid: targetUid,
        priority,
        intent,
        summary,
      });
      setDemands((prev) => [...prev, res.item]);
      setNotice(`已绑定对象 ${res.item.target_stable_uid} 登记诉求 ${res.item.demand_id}。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "登记诉求失败");
    } finally {
      setBusy("");
    }
  };

  const handleEvaluateRound = async () => {
    setBusy("生成双向追溯协商矩阵");
    setError("");
    try {
      const target = demands[0]?.target_stable_uid || targetUid;
      const res = await evaluateNegotiation({
        project_id: project.project,
        title: "A/B 多方协商比选",
        variant_a_actions: [{ action_ref: "a_act_1", target_stable_uid: target, op: "close_gate", summary: "封闭管理" }],
        variant_b_actions: [{ action_ref: "b_act_1", target_stable_uid: target, op: "open_gate", summary: "开放共享通道" }],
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

  return (
    <div className="flex flex-col gap-2.5 text-[11px]">
      {busy && <p className="text-blue-700" role="status">{busy}…</p>}
      {error && <p className="rounded-lg bg-rose-50 p-2 text-rose-800" role="alert">{error}</p>}
      {notice && <p className="rounded-lg bg-emerald-50 p-2 text-emerald-800" role="status">{notice}</p>}

      {/* 1. S5 Stakeholder Negotiation & Bidirectional Traceability Matrix */}
      <div className={section}>
        <div className="font-semibold text-slate-900">1. S5 多方诉求协商与双向追溯矩阵</div>
        <p className={hint}>每条诉求必须绑定具体 stable_uid 对象，实时核对 A/B 动作的响应与冲突。</p>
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
            onChange={(e) => { const v = e.currentTarget.value; setTargetUid(v); }} placeholder="对象 stable_uid" />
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
          <button type="button" className={button} disabled={!!busy} onClick={() => void handleAddDemand()}>登记绑定诉求</button>
          <button type="button" className={primary} disabled={demands.length === 0 || !!busy} onClick={() => void handleEvaluateRound()}>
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

      {/* 3. Read-Only Narrow MCP Server */}
      <div className={section}>
        <div className="font-semibold text-slate-900">3. 只读 MCP 窄接口（仅 {mcpTools.length} 个只读工具）</div>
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
      </div>
    </div>
  );
}
