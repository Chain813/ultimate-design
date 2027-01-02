import { useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, ExternalLink, RefreshCw, Scale, ShieldAlert } from "lucide-react";
import { button, card, hint, input, primary, row, section } from "./HarnessControls";
import type { Project } from "./contract";
import { runRulesCheck, type GroundedClause, type RulesCheckResult } from "./sp2Client";
import { deriveRulesAutoFill, parseOptionalNumber, ruleStatusLabel } from "./sp2Logic";
import type { HarnessWorkspaceState } from "./workspaceState";

interface Props {
  project: Project;
  workspace: HarnessWorkspaceState;
  onJumpToMaterial: (target: { materialId: string; blockNumber?: number; start?: number; end?: number }) => void;
  onRulesResult?: (res: RulesCheckResult) => void;
}

type ManualFieldKey =
  | "far"
  | "maxFar"
  | "heightM"
  | "maxHeight"
  | "density"
  | "maxDensity"
  | "green"
  | "minGreen"
  | "setbackM"
  | "minSetback"
  | "demoRatio"
  | "walk15";

export function RulesCheckPane({ project, workspace, onJumpToMaterial, onRulesResult }: Props) {
  const [skillId, setSkillId] = useState<"renewal_variants" | "street_diagnosis" | "neighborhood_15min" | "massing_study">("renewal_variants");
  const [maxFar, setMaxFar] = useState("2.5");
  const [far, setFar] = useState("");
  const [maxHeight, setMaxHeight] = useState("24");
  const [heightM, setHeightM] = useState("");
  const [maxDensity, setMaxDensity] = useState("35");
  const [density, setDensity] = useState("");
  const [minGreen, setMinGreen] = useState("25");
  const [green, setGreen] = useState("");
  const [minSetback, setMinSetback] = useState("6");
  const [setbackM, setSetbackM] = useState("");
  const [demoRatio, setDemoRatio] = useState("");
  const [walk15, setWalk15] = useState("");
  const [ragQuery, setRagQuery] = useState("");
  const [useAi, setUseAi] = useState(false);
  const [aiConsent, setAiConsent] = useState(false);
  const [result, setResult] = useState<RulesCheckResult | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  // Track which inputs were explicitly overridden by the planner so auto-fill never clobbers manual edits.
  const dirtyFieldsRef = useRef<Set<ManualFieldKey>>(new Set());
  const markDirty = (key: ManualFieldKey) => {
    dirtyFieldsRef.current.add(key);
  };

  const autoFill = useMemo(() => deriveRulesAutoFill(workspace), [workspace]);

  const applyAutoFill = (force: boolean) => {
    const dirty = dirtyFieldsRef.current;
    if (force) dirty.clear();
    const { fields, conditions } = autoFill;
    if (fields.far !== undefined && (force || !dirty.has("far"))) setFar(fields.far);
    if (fields.heightM !== undefined && (force || !dirty.has("heightM"))) setHeightM(fields.heightM);
    if (fields.density !== undefined && (force || !dirty.has("density"))) setDensity(fields.density);
    if (fields.green !== undefined && (force || !dirty.has("green"))) setGreen(fields.green);
    if (fields.setbackM !== undefined && (force || !dirty.has("setbackM"))) setSetbackM(fields.setbackM);
    if (fields.demoRatio !== undefined && (force || !dirty.has("demoRatio"))) setDemoRatio(fields.demoRatio);
    if (fields.walk15 !== undefined && (force || !dirty.has("walk15"))) setWalk15(fields.walk15);

    if (conditions.maxFar !== undefined && (force || !dirty.has("maxFar"))) setMaxFar(conditions.maxFar);
    if (conditions.maxHeight !== undefined && (force || !dirty.has("maxHeight"))) setMaxHeight(conditions.maxHeight);
    if (conditions.maxDensity !== undefined && (force || !dirty.has("maxDensity"))) setMaxDensity(conditions.maxDensity);
    if (conditions.minGreen !== undefined && (force || !dirty.has("minGreen"))) setMinGreen(conditions.minGreen);
    if (conditions.minSetback !== undefined && (force || !dirty.has("minSetback"))) setMinSetback(conditions.minSetback);
  };

  useEffect(() => {
    if (autoFill.sources.length === 0) return;
    applyAutoFill(false);
  }, [autoFill]);

  async function handleCheck() {
    setBusy("校核规则并检索条文");
    setError("");
    try {
      const metrics: Record<string, number> = { ...autoFill.extraMetrics };
      const cond: Record<string, number> = {};
      const addM = (k: string, v: string) => {
        const n = parseOptionalNumber(v);
        if (n !== undefined) metrics[k] = n;
      };
      const addC = (k: string, v: string) => {
        const n = parseOptionalNumber(v);
        if (n !== undefined) cond[k] = n;
      };
      addM("far", far);
      addC("max_far", maxFar);
      addM("height_m", heightM);
      addC("max_height_m", maxHeight);
      addM("building_density_pct", density);
      addC("max_density_pct", maxDensity);
      addM("green_ratio_pct", green);
      addC("min_green_ratio_pct", minGreen);
      addM("setback_m", setbackM);
      addC("min_setback_m", minSetback);
      addM("discussion_removal_ratio_pct", demoRatio);
      addM("walk15_coverage_pct", walk15);

      const res = await runRulesCheck({
        project_id: project.project,
        skill_id: skillId,
        metrics,
        planning_conditions: cond,
        rag_query: ragQuery.trim() || undefined,
        top_k: 5,
        use_deepseek_summary: useAi && aiConsent,
        allow_remote_summary: useAi && aiConsent,
        public_data_confirmed: useAi && aiConsent,
      });
      setResult(res);
      onRulesResult?.(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "规范校核失败。");
    } finally {
      setBusy("");
    }
  }

  function renderClause(c: GroundedClause) {
    return (
      <div key={c.clause_id} className="rounded-lg bg-white/85 p-2 space-y-1">
        <div className="flex items-center justify-between gap-1">
          <span className="font-semibold truncate">{c.source}</span>
          <span className="shrink-0 rounded bg-slate-200/80 px-1.5 py-0.5 text-[10px]">
            {c.origin_type === "project_material" ? "本项目资料" : "规划规范库"}
          </span>
        </div>
        <p className="text-[11px] text-slate-700">{c.excerpt}</p>
        {c.origin_type === "project_material" && c.material_id && (
          <button
            type="button"
            className={button}
            onClick={() =>
              onJumpToMaterial({
                materialId: c.material_id!,
                blockNumber: c.block_number,
                start: c.start,
                end: c.end,
              })
            }
          >
            <ExternalLink size={11} /> 跳至本地原文段落 #{c.block_number}
          </button>
        )}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-2.5">
      <div className={card}>
        <div className="flex items-center justify-between gap-1">
          <span className="flex items-center gap-1.5 font-semibold">
            <Scale size={13} /> YAML 规则库 + RAG 规范受控校核
          </span>
          {autoFill.sources.length > 0 && (
            <button type="button" className={button} onClick={() => applyAutoFill(true)}>
              <RefreshCw size={11} /> 重新带入成果指标
            </button>
          )}
        </div>
        <p className={hint}>
          按声明式规划规则做确定性差值计算，并仅引用本地知识库与项目资料真实命中的条文出处；未命中时不编造条文。
        </p>
        {autoFill.sources.length > 0 && (
          <div className={`${row} rounded-lg bg-blue-50/80 px-2 py-1 text-[10px] text-blue-900`} role="status">
            已自动关联工程成果：{autoFill.sources.join(" + ")}（支持手工覆写任意指标）
          </div>
        )}

        <label className="block space-y-1">
          <span>适用技能场景</span>
          <select
            aria-label="适用技能场景"
            className={input}
            value={skillId}
            onChange={(e) => setSkillId(e.currentTarget.value as typeof skillId)}
          >
            <option value="renewal_variants">S1 拆改留双方案</option>
            <option value="street_diagnosis">S2 现状体检诊断</option>
            <option value="neighborhood_15min">S3 15 分钟生活圈</option>
            <option value="massing_study">S4 体块与控规指标</option>
          </select>
        </label>

        <div className="grid grid-cols-2 gap-1.5 text-[11px]">
          <label className="block space-y-0.5">
            <span>方案容积率 (FAR)</span>
            <input className={input} placeholder="留空=未测" value={far} onChange={(e) => { markDirty("far"); setFar(e.currentTarget.value); }} />
          </label>
          <label className="block space-y-0.5">
            <span>控规容积率上限</span>
            <input className={input} value={maxFar} onChange={(e) => { markDirty("maxFar"); setMaxFar(e.currentTarget.value); }} />
          </label>
          <label className="block space-y-0.5">
            <span>建筑高度 (m)</span>
            <input className={input} placeholder="留空=未测" value={heightM} onChange={(e) => { markDirty("heightM"); setHeightM(e.currentTarget.value); }} />
          </label>
          <label className="block space-y-0.5">
            <span>控规限高 (m)</span>
            <input className={input} value={maxHeight} onChange={(e) => { markDirty("maxHeight"); setMaxHeight(e.currentTarget.value); }} />
          </label>
          <label className="block space-y-0.5">
            <span>建筑密度 (%)</span>
            <input className={input} placeholder="留空=未测" value={density} onChange={(e) => { markDirty("density"); setDensity(e.currentTarget.value); }} />
          </label>
          <label className="block space-y-0.5">
            <span>密度上限 (%)</span>
            <input className={input} value={maxDensity} onChange={(e) => { markDirty("maxDensity"); setMaxDensity(e.currentTarget.value); }} />
          </label>
          <label className="block space-y-0.5">
            <span>绿地率 (%)</span>
            <input className={input} placeholder="留空=未测" value={green} onChange={(e) => { markDirty("green"); setGreen(e.currentTarget.value); }} />
          </label>
          <label className="block space-y-0.5">
            <span>绿地率下限 (%)</span>
            <input className={input} value={minGreen} onChange={(e) => { markDirty("minGreen"); setMinGreen(e.currentTarget.value); }} />
          </label>
          <label className="block space-y-0.5">
            <span>实测最小退线 (m)</span>
            <input className={input} placeholder="留空=未测" value={setbackM} onChange={(e) => { markDirty("setbackM"); setSetbackM(e.currentTarget.value); }} />
          </label>
          <label className="block space-y-0.5">
            <span>退线下限 (m)</span>
            <input className={input} value={minSetback} onChange={(e) => { markDirty("minSetback"); setMinSetback(e.currentTarget.value); }} />
          </label>
          <label className="block space-y-0.5">
            <span>拆除讨论占比 (%)</span>
            <input className={input} placeholder="上限 20%" value={demoRatio} onChange={(e) => { markDirty("demoRatio"); setDemoRatio(e.currentTarget.value); }} />
          </label>
          <label className="block space-y-0.5">
            <span>15分钟覆盖率 (%)</span>
            <input className={input} placeholder="目标 80%" value={walk15} onChange={(e) => { markDirty("walk15"); setWalk15(e.currentTarget.value); }} />
          </label>
        </div>

        <label className="block space-y-1">
          <span>自定义规范检索词（选填）</span>
          <input
            aria-label="自定义规范检索词"
            className={input}
            placeholder="如：限高 历史文化街区 拆除比例"
            value={ragQuery}
            onChange={(e) => setRagQuery(e.currentTarget.value)}
          />
        </label>

        <label className="flex items-center gap-1.5">
          <input
            type="checkbox"
            checked={useAi}
            onChange={(e) => {
              const checked = e.currentTarget.checked;
              setUseAi(checked);
              if (!checked) setAiConsent(false);
            }}
          />
          附加 DeepSeek 定性核对提示（不传项目私有文档原文）
        </label>
        {useAi && (
          <label className="flex items-start gap-1.5 text-[11px]">
            <input type="checkbox" checked={aiConsent} onChange={(e) => setAiConsent(e.currentTarget.checked)} />
            确认仅发送规则状态代号与公共规范标题（过滤后 0 虚构条文）
          </label>
        )}

        <button
          type="button"
          className={primary}
          disabled={!!busy || (useAi && !aiConsent)}
          onClick={() => void handleCheck()}
        >
          {busy || "运行规则与规范校核"}
        </button>
      </div>

      {error && (
        <p role="alert" className="rounded-xl bg-rose-50 p-2 text-rose-800">
          {error}
        </p>
      )}

      {result && (
        <>
          <div className="flex items-start gap-1.5 rounded-xl bg-amber-50 p-2 text-[11px] text-amber-900" role="note">
            <ShieldAlert size={13} className="mt-0.5 shrink-0" />
            <span>{result.disclaimer}</span>
          </div>

          <div className={card} role="status">
            <p className="font-semibold">
              满足阈值 {result.summary.ok} / 触发约束 {result.summary.blocked} / 参考 {result.summary.advisory ?? 0} / 人工复核 {result.summary.manual_review ?? 0} / 缺数据 {result.summary.insufficient_data}
            </p>
            <div className="max-h-48 space-y-1.5 overflow-y-auto">
              {result.rule_results.map((r) => (
                <div key={r.rule_id} className="rounded-lg bg-white/85 p-2 space-y-0.5">
                  <div className="flex items-center justify-between gap-1">
                    <span className="font-semibold">{r.title}</span>
                    <span
                      className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-medium ${
                        r.status === "ok"
                          ? "bg-emerald-100 text-emerald-800"
                          : r.status === "blocked"
                          ? "bg-rose-100 text-rose-800"
                          : "bg-amber-100 text-amber-800"
                      }`}
                    >
                      {ruleStatusLabel(r.status)}
                    </span>
                  </div>
                  <p className="text-[11px]">{r.message}</p>
                  <p className={hint}>{r.source_doc}</p>
                  {r.applicability && <p className={hint}>{r.applicability}</p>}
                  {r.threshold_source && r.threshold_source !== "missing" && (
                    <p className={hint}>参数来源 · {r.threshold_source === "locked_project"
                      ? "项目锁定条件" : r.threshold_source === "project_input" ? "本次项目输入" : "规则库预设"}</p>
                  )}
                </div>
              ))}
            </div>
          </div>

          {result.ai_commentary && (
            <div className={card} role="status">
              <p className="font-semibold text-emerald-800">
                定性核对建议（{result.ai_commentary.model} · 过滤后虚构引用 0）
              </p>
              <p>{result.ai_commentary.summary}</p>
            </div>
          )}

          <section className={section}>
            <div className="flex items-center gap-1 font-semibold">
              <BookOpen size={13} /> 真实命中条文（{result.retrieved_clauses.length}）
            </div>
            {result.retrieved_clauses.length === 0 ? (
              <p className={hint}>当前检索词在本地规范库与项目资料库中暂无命中条文（不编造条文）。</p>
            ) : (
              <div className="max-h-48 space-y-1.5 overflow-y-auto">
                {result.retrieved_clauses.map(renderClause)}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
