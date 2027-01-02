import { useEffect, useRef, useState } from "react";
import { Activity, Download, MapPin, ShieldCheck } from "lucide-react";
import { ActionableBlockerCard } from "../../components/ui/ActionableBlockerCard";
import { button, card, hint, input, primary, row, section } from "./HarnessControls";
import type { HarnessOverlay } from "./overlay";
import type { Project } from "./contract";
import {
  downloadNumberedSurveyMap,
  runQuantitativeDiagnosis,
  type NumberedSurveyItem,
  type QuantDiagnosisResult,
} from "./sp2Client";
import { formatMeasured } from "./sp2Logic";
import { DynamicHealthView } from "./DynamicHealthView";

interface Props {
  project: Project;
  active?: boolean;
  onOverlay: (value: HarnessOverlay | null) => void;
  onJumpToBackfill: (item: NumberedSurveyItem) => void;
  onDiagnosisResult?: (res: QuantDiagnosisResult) => void;
}

type DiagnosisSubTab = "static_s2" | "dynamic_health";

export function DiagnosisPane({ project, active = true, onOverlay, onJumpToBackfill, onDiagnosisResult }: Props) {
  const [subTab, setSubTab] = useState<DiagnosisSubTab>("static_s2");
  const [visitedDynamic, setVisitedDynamic] = useState(false);
  const [bufferM, setBufferM] = useState("0");
  const [topPct, setTopPct] = useState("20");
  const [lowGviPct, setLowGviPct] = useState("15");
  const [useAi, setUseAi] = useState(false);
  const [aiConsent, setAiConsent] = useState(false);
  const [result, setResult] = useState<QuantDiagnosisResult | null>(null);
  const [selectedRef, setSelectedRef] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  const activeProjectRef = useRef(project.project);
  activeProjectRef.current = project.project;
  const prevProjectRef = useRef(project.project);

  // Reset all project-scoped S2 diagnosis state cleanly on project switch
  useEffect(() => {
    activeProjectRef.current = project.project;
    if (prevProjectRef.current === project.project) return;
    prevProjectRef.current = project.project;
    setBufferM("0");
    setTopPct("20");
    setLowGviPct("15");
    setUseAi(false);
    setAiConsent(false);
    setResult(null);
    setSelectedRef("");
    setBusy("");
    setError("");
    onOverlay(null);
  }, [project.project, onOverlay]);

  const ready = Number.isInteger(project.version) && !!project.boundaryRevision;
  const staticActive = active && subTab === "static_s2";

  useEffect(() => {
    if (!staticActive) return;
    if (!result) {
      onOverlay(null);
      return;
    }
    onOverlay({
      data: result.features,
      selected: selectedRef,
      pick: (ref) => setSelectedRef(ref),
    });
    return () => onOverlay(null);
  }, [staticActive, result, selectedRef, onOverlay]);

  async function handleRun() {
    if (!ready) return;
    const reqProjectId = activeProjectRef.current;
    setBusy("正在运行定量诊断");
    setError("");
    try {
      const res = await runQuantitativeDiagnosis({
        project_id: reqProjectId,
        project_version: project.version!,
        boundary_revision: project.boundaryRevision!,
        buffer_m: Number(bufferM) || 0,
        top_pct: Number(topPct) || 20,
        low_gvi_pct: Number(lowGviPct) || 15,
        use_deepseek_summary: useAi && aiConsent,
        allow_remote_summary: useAi && aiConsent,
        public_data_confirmed: useAi && aiConsent,
      });
      if (activeProjectRef.current !== reqProjectId) return;
      setResult(res);
      setSelectedRef("");
      onDiagnosisResult?.(res);
    } catch (e) {
      if (activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "定量现状诊断未完成。");
    } finally {
      if (activeProjectRef.current === reqProjectId) setBusy("");
    }
  }

  async function handleExportMap() {
    if (!result || !ready) return;
    const reqProjectId = activeProjectRef.current;
    setBusy("生成编号定位图");
    setError("");
    try {
      const blob = await downloadNumberedSurveyMap({
        project_id: reqProjectId,
        project_version: project.version!,
        boundary_revision: project.boundaryRevision!,
        survey_items: result.survey_items,
        title: `Survey_${reqProjectId}`,
      });
      if (activeProjectRef.current !== reqProjectId) return;
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `编号补调研定位图_${reqProjectId}.png`;
      document.body.appendChild(link);
      try {
        link.click();
      } finally {
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 30000);
      }
    } catch (e) {
      if (activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "导出定位图失败。");
    } finally {
      if (activeProjectRef.current === reqProjectId) setBusy("");
    }
  }

  return (
    <div className="flex flex-col gap-2.5">
      <div
        role="tablist"
        aria-label="诊断分析模式"
        className="flex gap-0.5 rounded-[9px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-secondary,#efeff4)] p-0.5"
      >
        <button
          type="button"
          role="tab"
          aria-selected={subTab === "static_s2"}
          data-testid="diag-tab-static-s2"
          className={`flex-1 rounded-[7px] px-2 py-1.5 text-xs font-medium transition-colors duration-150 ${
            subTab === "static_s2"
              ? "bg-[var(--surface-paper,#ffffff)] text-[var(--accent,#0071e3)] shadow-2xs"
              : "text-[var(--label-secondary,#6e6e73)] hover:text-[var(--label-primary,#1d1d1f)]"
          }`}
          onClick={() => setSubTab("static_s2")}
        >
          S2 静态现状诊断
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={subTab === "dynamic_health"}
          data-testid="diag-tab-dynamic-health"
          className={`flex-1 rounded-[7px] px-2 py-1.5 text-xs font-medium transition-colors duration-150 ${
            subTab === "dynamic_health"
              ? "bg-[var(--surface-paper,#ffffff)] text-[var(--accent,#0071e3)] shadow-2xs"
              : "text-[var(--label-secondary,#6e6e73)] hover:text-[var(--label-primary,#1d1d1f)]"
          }`}
          onClick={() => {
            setVisitedDynamic(true);
            setSubTab("dynamic_health");
          }}
        >
          动态城乡体检
        </button>
      </div>

      <div
        className={subTab === "static_s2" ? "flex flex-col gap-2.5" : "hidden"}
        aria-hidden={subTab !== "static_s2"}
      >
        <div className={card}>
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1 font-semibold">
            <Activity size={13} /> S2 定量现状诊断（句法 · 绿视率 · AHP-MPI）
          </span>
          <span className="rounded-full bg-slate-200/80 px-2 py-0.5 text-[10px]">只读分析</span>
        </div>
        <p className={hint}>
          直接复用已算空间句法（R800/穿行度）、街景绿视率（GVI）与地块 AHP-MPI；缺样点严格标为「未实测」，绝不补 0。
        </p>

        <div className="grid grid-cols-3 gap-1.5">
          <label className="block space-y-1">
            <span>分析缓冲 (m)</span>
            <input
              aria-label="分析缓冲"
              className={input}
              type="number"
              min={0}
              max={500}
              value={bufferM}
              onChange={(e) => setBufferM(e.currentTarget.value)}
            />
          </label>
          <label className="block space-y-1">
            <span>高可达前 %</span>
            <input
              aria-label="高可达分位"
              className={input}
              type="number"
              min={5}
              max={100}
              value={topPct}
              onChange={(e) => setTopPct(e.currentTarget.value)}
            />
          </label>
          <label className="block space-y-1">
            <span>低绿视阈值 %</span>
            <input
              aria-label="低绿视阈值"
              className={input}
              type="number"
              min={0}
              max={100}
              value={lowGviPct}
              onChange={(e) => setLowGviPct(e.currentTarget.value)}
            />
          </label>
        </div>
        <p className={hint}>分析缓冲仅用于扩大统计口径，不改变研究红线或可改造范围。</p>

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
          附加 DeepSeek 纯定性踏勘建议（可选）
        </label>
        {useAi && (
          <label className="flex items-start gap-1.5 text-[11px] text-slate-700">
            <input
              type="checkbox"
              checked={aiConsent}
              onChange={(e) => setAiConsent(e.currentTarget.checked)}
            />
            确认项目为公开数据，仅发匿名代号与定性状态（不含坐标/原文，过滤后 0 虚构引用）
          </label>
        )}

        {!ready && (
          <ActionableBlockerCard
            severity="warning"
            compact
            title="需先保存研究红线"
            message="请先在地图上绘制或导入并保存研究红线，再运行 S2 定量现状诊断。"
            actions={[
              { kind: "open_redline_drawer", label: "绘制红线", primary: true },
              { kind: "import_layer", label: "导入红线", params: { layer: "boundary" } },
            ]}
          />
        )}
        <button
          type="button"
          className={primary}
          disabled={!ready || !!busy || (useAi && !aiConsent)}
          onClick={() => void handleRun()}
        >
          {busy || "运行 S2 定量现状诊断"}
        </button>
      </div>

      {error && (
        <p role="alert" className="rounded-xl bg-rose-50 p-2 text-rose-800">
          {error}
        </p>
      )}

      {result && (
        <>
          <div className={card} role="status">
            <div className="flex items-center justify-between font-semibold">
              <span>诊断汇总 · {result.status === "ok" ? "已完成" : "资料不足"}</span>
              <span className={hint}>{result.metrics.analysis_crs}</span>
            </div>
            <div className="grid grid-cols-2 gap-1.5 text-[11px]">
              <div className="rounded-lg bg-white/80 p-1.5">
                <p className={hint}>街段数（已测/缺测）</p>
                <p className="font-semibold">
                  {result.metrics.road_count}（{result.metrics.measured_road_count} / {result.metrics.unknown_road_count}）
                </p>
              </div>
              <div className="rounded-lg bg-white/80 p-1.5">
                <p className={hint}>优先踏勘街段</p>
                <p className="font-semibold text-rose-700">{result.metrics.priority_road_count} 段</p>
              </div>
              <div className="rounded-lg bg-white/80 p-1.5">
                <p className={hint}>已测均值 GVI</p>
                <p className="font-semibold">{formatMeasured(result.metrics.mean_gvi_pct, "%")}</p>
              </div>
              <div className="rounded-lg bg-white/80 p-1.5">
                <p className={hint}>地块 AHP-MPI（高潜/未算）</p>
                <p className="font-semibold">
                  {formatMeasured(result.metrics.mean_mpi_score)}（{result.metrics.high_mpi_count} /{" "}
                  {result.metrics.mpi_uncomputed_count}）
                </p>
              </div>
            </div>
            <p className={hint}>{result.metrics.notice}</p>
            <div className={row}>
              <button
                type="button"
                className={button}
                disabled={!!busy || result.survey_items.length === 0}
                onClick={() => void handleExportMap()}
              >
                <Download size={12} /> 导出编号补调研定位图 (PNG)
              </button>
            </div>
          </div>

          {result.ai_commentary && (
            <div className={card} role="status">
              <div className="flex items-center justify-between font-semibold">
                <span className="flex items-center gap-1 text-emerald-800">
                  <ShieldCheck size={13} /> 定性解读（{result.ai_commentary.model}）
                </span>
                <span className="text-[10px] text-emerald-700">过滤后虚构引用 0</span>
              </div>
              <p>{result.ai_commentary.summary}</p>
              <p className={hint}>{result.ai_commentary.disclaimer}</p>
            </div>
          )}

          {result.roads.length > 0 && (
            <details className={section} open>
              <summary className="cursor-pointer font-semibold">街段定量明细（{result.roads.length}）</summary>
              <div className="max-h-36 space-y-1 overflow-y-auto pt-1">
                {result.roads.map((r) => (
                  <button
                    key={r.feature_ref}
                    type="button"
                    className={`block w-full rounded-lg px-2 py-1 text-left ${
                      selectedRef === r.feature_ref ? "bg-blue-50 ring-1 ring-blue-400" : "bg-white/80"
                    }`}
                    onClick={() => setSelectedRef(r.feature_ref)}
                  >
                    <div className="flex justify-between gap-1 font-medium">
                      <span className="truncate">
                        {r.priority ? `[优先#${r.rank}] ` : ""}
                        {r.label}
                      </span>
                      <span className={r.status === "ok" ? "text-emerald-700" : "text-amber-700"}>
                        {r.status === "ok" ? "已测" : "缺样点"}
                      </span>
                    </div>
                    <p className={hint}>
                      R800 {formatMeasured(r.r800)} · 穿行 {formatMeasured(r.choice_norm)} · GVI{" "}
                      {formatMeasured(r.gvi_pct, "%")}（{r.sample_count} 点）
                    </p>
                  </button>
                ))}
              </div>
            </details>
          )}

          {result.survey_items.length > 0 && (
            <details className={section} open>
              <summary className="cursor-pointer font-semibold">编号补调研清单（{result.survey_items.length} 项）</summary>
              <div className="max-h-40 space-y-1 overflow-y-auto pt-1">
                {result.survey_items.map((item) => (
                  <div key={item.survey_no} className="rounded-lg bg-white/80 px-2 py-1.5">
                    <div className="flex items-center justify-between gap-1">
                      <span className="font-semibold">
                        #{item.survey_no} {item.label || item.feature_ref}
                      </span>
                      <button type="button" className={button} onClick={() => onJumpToBackfill(item)}>
                        <MapPin size={11} /> 回填证据
                      </button>
                    </div>
                    <p className={hint}>
                      {item.reason_code} · {item.next_action}
                    </p>
                  </div>
                ))}
              </div>
            </details>
          )}
        </>
      )}
      </div>

      {visitedDynamic && (
        <div
          className={subTab === "dynamic_health" ? "contents" : "hidden"}
          aria-hidden={subTab !== "dynamic_health"}
        >
          <DynamicHealthView
            project={project}
            active={active && subTab === "dynamic_health"}
            onOverlay={onOverlay}
          />
        </div>
      )}
    </div>
  );
}
