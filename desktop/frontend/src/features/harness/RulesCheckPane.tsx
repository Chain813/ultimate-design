import { useState } from "react";
import { BookOpen, ExternalLink, Scale, ShieldAlert } from "lucide-react";
import { button, card, hint, input, primary, section } from "./HarnessControls";
import type { Project } from "./contract";
import { runRulesCheck, type GroundedClause, type RulesCheckResult } from "./sp2Client";
import { parseOptionalNumber, ruleStatusLabel } from "./sp2Logic";

interface Props {
  project: Project;
  onJumpToMaterial: (target: { materialId: string; blockNumber?: number; start?: number; end?: number }) => void;
}

export function RulesCheckPane({ project, onJumpToMaterial }: Props) {
  const [skillId, setSkillId] = useState<"renewal_variants" | "street_diagnosis" | "neighborhood_15min" | "massing_study">("renewal_variants");
  const [maxFar, setMaxFar] = useState("2.5");
  const [far, setFar] = useState("");
  const [maxHeight, setMaxHeight] = useState("24");
  const [heightM, setHeightM] = useState("");
  const [maxDensity, setMaxDensity] = useState("35");
  const [density, setDensity] = useState("");
  const [minGreen, setMinGreen] = useState("25");
  const [green, setGreen] = useState("");
  const [demoRatio, setDemoRatio] = useState("");
  const [walk15, setWalk15] = useState("");
  const [ragQuery, setRagQuery] = useState("");
  const [useAi, setUseAi] = useState(false);
  const [aiConsent, setAiConsent] = useState(false);
  const [result, setResult] = useState<RulesCheckResult | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  async function handleCheck() {
    setBusy("校核规则并检索条文");
    setError("");
    try {
      const metrics: Record<string, number> = {};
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
        <div className="flex items-center gap-1.5 font-semibold">
          <Scale size={13} /> YAML 规则库 + RAG 规范受控校核
        </div>
        <p className={hint}>
          按声明式规划规则做确定性差值计算，并仅引用本地知识库与项目资料真实命中的条文出处；未命中时不编造条文。
        </p>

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
            <input className={input} placeholder="留空=未测" value={far} onChange={(e) => setFar(e.currentTarget.value)} />
          </label>
          <label className="block space-y-0.5">
            <span>控规容积率上限</span>
            <input className={input} value={maxFar} onChange={(e) => setMaxFar(e.currentTarget.value)} />
          </label>
          <label className="block space-y-0.5">
            <span>建筑高度 (m)</span>
            <input className={input} placeholder="留空=未测" value={heightM} onChange={(e) => setHeightM(e.currentTarget.value)} />
          </label>
          <label className="block space-y-0.5">
            <span>控规限高 (m)</span>
            <input className={input} value={maxHeight} onChange={(e) => setMaxHeight(e.currentTarget.value)} />
          </label>
          <label className="block space-y-0.5">
            <span>建筑密度 (%)</span>
            <input className={input} placeholder="留空=未测" value={density} onChange={(e) => setDensity(e.currentTarget.value)} />
          </label>
          <label className="block space-y-0.5">
            <span>密度上限 (%)</span>
            <input className={input} value={maxDensity} onChange={(e) => setMaxDensity(e.currentTarget.value)} />
          </label>
          <label className="block space-y-0.5">
            <span>绿地率 (%)</span>
            <input className={input} placeholder="留空=未测" value={green} onChange={(e) => setGreen(e.currentTarget.value)} />
          </label>
          <label className="block space-y-0.5">
            <span>绿地率下限 (%)</span>
            <input className={input} value={minGreen} onChange={(e) => setMinGreen(e.currentTarget.value)} />
          </label>
          <label className="block space-y-0.5">
            <span>拆除讨论占比 (%)</span>
            <input className={input} placeholder="上限 20%" value={demoRatio} onChange={(e) => setDemoRatio(e.currentTarget.value)} />
          </label>
          <label className="block space-y-0.5">
            <span>15分钟覆盖率 (%)</span>
            <input className={input} placeholder="目标 80%" value={walk15} onChange={(e) => setWalk15(e.currentTarget.value)} />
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
              校核结果 · 通过 {result.summary.ok} / 触发约束 {result.summary.blocked} / 待核验 {result.summary.insufficient_data}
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
                  <p className={hint}>依据：{r.source_doc}</p>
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
