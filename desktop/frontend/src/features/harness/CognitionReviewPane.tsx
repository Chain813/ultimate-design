import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Award,
  CheckCircle2,
  Compass,
  Download,
  Layers,
  Lock,
  Play,
  RefreshCw,
  Scale,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Wrench,
} from "lucide-react";
import type { Project } from "./contract";
import { button, card, hint, input, insetCard, primary, row, statTile } from "./HarnessControls";
import type { HarnessOverlay } from "./overlay";
import {
  CognitionApiError,
  getCognitionOverview,
  listBenchmarkRuns,
  runGoldenBenchmark,
  runJointReview,
  runMorphologyCritic,
  runParetoFrontier,
  type BenchmarkCaseMeta,
  type BenchmarkRunResponse,
  type JointReviewResponse,
  type MorphologyCriticResponse,
  type ParetoFrontierCandidate,
  type ParetoFrontierResponse,
} from "./cognitionClient";
import {
  BENCHMARK_SUITE_OPTIONS,
  COGNITION_MISSING_LABEL,
  extractCandidateOverlay,
  formatArchetypeMeta,
  formatBenchmarkKpiPct,
  formatCnyBenchmarkCost,
  formatCognitionCount,
  formatCognitionNumber,
  formatConflictBadge,
  formatHypervolume,
  formatMorphologyScore,
  formatMorphologySubscoreLabel,
  formatVerdictBadge,
  formatVerifier5Audit,
  normalizeBenchmarkRun,
  PARETO_OBJECTIVE_LABELS,
  safeJsonObjectParse,
  type CognitionTone,
} from "./cognitionLogic";

const TONE_BADGE_CLASS: Record<CognitionTone, string> = {
  accent: "bg-[var(--accent-tint,rgba(0,113,227,0.10))] text-[var(--accent,#0071e3)]",
  ok: "bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] text-[var(--status-ok,#248a3d)]",
  warn: "bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] text-[var(--status-warn,#b25000)]",
  err: "bg-[var(--status-err-tint,rgba(215,0,21,0.09))] text-[var(--status-err,#d70015)]",
  violet: "bg-[rgba(124,58,237,0.10)] text-[#6d28d9]",
  neutral: "bg-[var(--surface-secondary,#efeff4)] text-[var(--label-secondary,#6e6e73)]",
};

const DISCIPLINE_FALLBACK_LABELS: Record<string, string> = {
  statutory_zoning_reviewer: "法定规划与日照消防",
  urban_design_critic_reviewer: "城市设计与风貌形态",
  transport_infra_reviewer: "交通地下空间与物理场",
  renewal_governance_reviewer: "更新财务权属与公服",
};

function TonePill({ tone, label }: { tone: CognitionTone; label: string }) {
  return (
    <span
      className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${TONE_BADGE_CLASS[tone]}`}
    >
      {label}
    </span>
  );
}

function disciplineStatusTone(status: string | null | undefined): { label: string; tone: CognitionTone } {
  const s = String(status ?? "").trim().toLowerCase();
  if (s === "ok" || s === "passed" || s === "approved") return { label: "通过", tone: "ok" };
  if (s === "blocked" || s === "rejected" || s === "error" || s === "failed") return { label: "冲突/阻断", tone: "err" };
  if (s === "insufficient_data") return { label: "数据不足", tone: "warn" };
  if (s === "warning" || s === "conditional_revision") return { label: "待修订", tone: "warn" };
  return { label: s || "待审", tone: "neutral" };
}

function formatEvidenceValue(val: unknown): string {
  if (val === null || val === undefined) return COGNITION_MISSING_LABEL;
  if (typeof val === "number") {
    return Number.isFinite(val) ? (Number.isInteger(val) ? String(val) : val.toFixed(2)) : COGNITION_MISSING_LABEL;
  }
  if (typeof val === "boolean") return val ? "是" : "否";
  if (Array.isArray(val)) return val.map((v) => String(v)).join("、");
  if (typeof val === "object") return JSON.stringify(val);
  return String(val);
}

function isAbortOr404(err: unknown, signal?: AbortSignal): boolean {
  if (signal?.aborted) return true;
  if (err instanceof DOMException && err.name === "AbortError") return true;
  if (err instanceof CognitionApiError && err.status === 404) return true;
  return false;
}

function downloadTextBlob(content: string, filename: string, mimeType: string) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

interface Props {
  project: Project;
  active?: boolean;
  onOverlay?: (value: HarnessOverlay | null) => void;
}

export function CognitionReviewPane({ project, active = true, onOverlay }: Props) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [pickedRef, setPickedRef] = useState("");

  // Card 1: Pareto & Morphology Critic
  const [parcelRef, setParcelRef] = useState("");
  const [maxEvalsStr, setMaxEvalsStr] = useState("24");
  const [seedStr, setSeedStr] = useState("42");
  const [pareto, setPareto] = useState<ParetoFrontierResponse | null>(null);
  const [selectedCandidateId, setSelectedCandidateId] = useState("");
  const [critic, setCritic] = useState<MorphologyCriticResponse | null>(null);
  const [activeLockCount, setActiveLockCount] = useState<number | null>(null);

  // Card 2: 4-Discipline Joint Review
  const [jointReview, setJointReview] = useState<JointReviewResponse | null>(null);
  const [conditionsOverrideJson, setConditionsOverrideJson] = useState("");
  const [undergroundOverrideJson, setUndergroundOverrideJson] = useState("");
  const [proformaOverrideJson, setProformaOverrideJson] = useState("");

  // Card 3: 18-Case Golden Benchmark
  const [selectedSuites, setSelectedSuites] = useState<string[]>(["A", "B", "C"]);
  const [benchmark, setBenchmark] = useState<BenchmarkRunResponse | null>(null);
  const [benchmarkHistory, setBenchmarkHistory] = useState<BenchmarkRunResponse[]>([]);
  const [availableCases, setAvailableCases] = useState<BenchmarkCaseMeta[]>([]);

  const activeProjectRef = useRef(project.project);
  activeProjectRef.current = project.project;
  const prevProjectRef = useRef(project.project);
  const actionCtrlRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      actionCtrlRef.current?.abort();
      actionCtrlRef.current = null;
    };
  }, []);

  // Reset all project-scoped L6-F state (including override JSON inputs) whenever active project changes
  useEffect(() => {
    activeProjectRef.current = project.project;
    if (prevProjectRef.current === project.project) return;
    prevProjectRef.current = project.project;
    actionCtrlRef.current?.abort();
    actionCtrlRef.current = null;
    setBusy("");
    setError("");
    setNotice("");
    setPickedRef("");
    setParcelRef("");
    setMaxEvalsStr("24");
    setSeedStr("42");
    setPareto(null);
    setSelectedCandidateId("");
    setCritic(null);
    setActiveLockCount(null);
    setJointReview(null);
    setConditionsOverrideJson("");
    setUndergroundOverrideJson("");
    setProformaOverrideJson("");
    setSelectedSuites(["A", "B", "C"]);
    setBenchmark(null);
    setBenchmarkHistory([]);
    setAvailableCases([]);
    onOverlay?.(null);
  }, [project.project, onOverlay]);

  const pushOverlay = useCallback(
    (fc: HarnessOverlay["data"] | null) => {
      if (!onOverlay) return;
      if (!fc || !Array.isArray(fc.features) || fc.features.length === 0) {
        onOverlay(null);
        return;
      }
      onOverlay({
        data: fc,
        selected: pickedRef,
        pick: setPickedRef,
      });
    },
    [onOverlay, pickedRef],
  );

  const refreshOverview = useCallback(
    async (signal?: AbortSignal) => {
      const reqProjectId = project.project;
      const [ovOutcome, runsOutcome] = await Promise.allSettled([
        getCognitionOverview(reqProjectId, signal),
        listBenchmarkRuns(reqProjectId, 15, signal),
      ]);
      if (signal?.aborted || activeProjectRef.current !== reqProjectId) return;

      const errors: string[] = [];
      let normalizedHistory: BenchmarkRunResponse[] = [];

      if (runsOutcome.status === "fulfilled") {
        const runsRes = runsOutcome.value;
        normalizedHistory = Array.isArray(runsRes.items)
          ? runsRes.items
              .map((item) => normalizeBenchmarkRun(item))
              .filter((item): item is BenchmarkRunResponse => item !== null)
          : [];
        setBenchmarkHistory(normalizedHistory);
        if (Array.isArray(runsRes.available_cases) && runsRes.available_cases.length > 0) {
          setAvailableCases(runsRes.available_cases);
        }
      } else if (!isAbortOr404(runsOutcome.reason, signal)) {
        errors.push(
          runsOutcome.reason instanceof Error
            ? `评测历史读取失败：${runsOutcome.reason.message}`
            : "评测历史读取失败",
        );
      }

      if (ovOutcome.status === "fulfilled") {
        const ov = ovOutcome.value;
        setPareto(ov.latest_pareto ?? null);
        const latestCands = ov.latest_pareto?.frontier_candidates ?? ov.latest_pareto?.frontier_archetypes ?? [];
        setSelectedCandidateId(latestCands[0]?.candidate_id ?? "");
        setJointReview(ov.latest_joint_review ?? null);
        setActiveLockCount(
          Array.isArray(ov.active_design_locks) ? ov.active_design_locks.length : null,
        );

        const ovBench = normalizeBenchmarkRun(ov.latest_benchmark);
        if (ovBench) {
          const matchingHistory = ovBench.run_id
            ? normalizedHistory.find((r) => r.run_id === ovBench.run_id)
            : undefined;
          setBenchmark(
            matchingHistory && (!ovBench.cases?.length || !ovBench.report_markdown)
              ? matchingHistory
              : ovBench,
          );
        } else {
          setBenchmark(normalizedHistory[0] ?? null);
        }

        if (Array.isArray(ov.available_cases) && ov.available_cases.length > 0) {
          setAvailableCases(ov.available_cases);
        }
      } else if (!isAbortOr404(ovOutcome.reason, signal)) {
        errors.push(
          ovOutcome.reason instanceof Error
            ? `会审概览读取失败：${ovOutcome.reason.message}`
            : "会审概览读取失败",
        );
      }

      if (errors.length > 0) {
        setError(errors.join("；"));
      }
    },
    [project.project],
  );

  useEffect(() => {
    if (!active) return;
    const ctrl = new AbortController();
    void refreshOverview(ctrl.signal);
    return () => ctrl.abort();
  }, [active, refreshOverview]);

  const frontierCandidates: ParetoFrontierCandidate[] = useMemo(() => {
    if (!pareto) return [];
    if (Array.isArray(pareto.frontier_candidates)) return pareto.frontier_candidates;
    if (Array.isArray(pareto.frontier_archetypes)) return pareto.frontier_archetypes;
    return [];
  }, [pareto]);

  const handleRunPareto = async () => {
    const reqProjectId = activeProjectRef.current;
    actionCtrlRef.current?.abort();
    const ctrl = new AbortController();
    actionCtrlRef.current = ctrl;
    setBusy("正在运行 5 目标约束帕累托前沿搜索");
    setError("");
    setNotice("");
    try {
      const parsedEvals = Number(maxEvalsStr);
      const maxEvals = Number.isFinite(parsedEvals)
        ? Math.max(12, Math.min(96, Math.round(parsedEvals)))
        : 24;
      const parsedSeed = Number(seedStr);
      const seed = Number.isFinite(parsedSeed) ? Math.round(parsedSeed) : 42;
      const res = await runParetoFrontier(
        {
          project_id: reqProjectId,
          parcel_ref: parcelRef.trim() || undefined,
          max_evals: maxEvals,
          seed,
          persist: true,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setPareto(res);
      if (typeof res.active_human_lock_count === "number" && Number.isFinite(res.active_human_lock_count)) {
        setActiveLockCount(res.active_human_lock_count);
      }
      const cands = Array.isArray(res.frontier_candidates)
        ? res.frontier_candidates
        : Array.isArray(res.frontier_archetypes)
        ? res.frontier_archetypes
        : [];
      const firstCand = cands[0] ?? null;
      setSelectedCandidateId(firstCand?.candidate_id ?? "");
      const ov = extractCandidateOverlay(firstCand, res.overlay_geojson);
      if (ov) pushOverlay(ov);
      const candCountText = formatCognitionCount(cands.length);
      setNotice(
        `帕累托前沿计算完成：可行 ${formatCognitionCount(res.feasible_count)}/${formatCognitionCount(res.evaluated_count)}，提取 ${candCountText} 个典型原型方案。`,
      );
    } catch (e) {
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "运行 5 目标帕累托前沿失败");
    } finally {
      if (actionCtrlRef.current === ctrl) {
        actionCtrlRef.current = null;
        setBusy("");
      }
    }
  };

  const handleSelectCandidate = (candidateId: string) => {
    setSelectedCandidateId(candidateId);
    const cand = frontierCandidates.find((c) => c.candidate_id === candidateId) ?? null;
    const ov = extractCandidateOverlay(cand, pareto?.overlay_geojson);
    if (ov) {
      pushOverlay(ov);
      const meta = formatArchetypeMeta(cand?.archetype_label);
      setNotice(`已切换地图叠加至「${meta.label}」（${candidateId}）。`);
    }
  };

  const handleRunCritic = async () => {
    const reqProjectId = activeProjectRef.current;
    actionCtrlRef.current?.abort();
    const ctrl = new AbortController();
    actionCtrlRef.current = ctrl;
    setBusy("正在运行独立空间形态审图 Critic");
    setError("");
    setNotice("");
    try {
      const res = await runMorphologyCritic(
        {
          project_id: reqProjectId,
          parcel_ref: parcelRef.trim() || undefined,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setCritic(res);
      if (res.overlay_geojson && res.overlay_geojson.features?.length) {
        pushOverlay(res.overlay_geojson);
      }
      setNotice(`空间形态审图完成：综合得分 ${formatMorphologyScore(res.morphology_score_0_100)}。`);
    } catch (e) {
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "运行空间形态审图 Critic 失败");
    } finally {
      if (actionCtrlRef.current === ctrl) {
        actionCtrlRef.current = null;
        setBusy("");
      }
    }
  };

  const handleRunJointReview = async () => {
    const condParsed = safeJsonObjectParse(conditionsOverrideJson);
    if (condParsed.error) {
      setError(`规划条件覆盖 ${condParsed.error}`);
      return;
    }
    const ugParsed = safeJsonObjectParse(undergroundOverrideJson);
    if (ugParsed.error) {
      setError(`地下空间参数覆盖 ${ugParsed.error}`);
      return;
    }
    const pfParsed = safeJsonObjectParse(proformaOverrideJson);
    if (pfParsed.error) {
      setError(`财务测算参数覆盖 ${pfParsed.error}`);
      return;
    }
    const reqProjectId = activeProjectRef.current;
    actionCtrlRef.current?.abort();
    const ctrl = new AbortController();
    actionCtrlRef.current = ctrl;
    setBusy("正在执行规划院 4 专业并行联合会审");
    setError("");
    setNotice("");
    try {
      const res = await runJointReview(
        {
          project_id: reqProjectId,
          parcel_ref: parcelRef.trim() || undefined,
          planning_conditions: condParsed.value,
          underground_params: ugParsed.value,
          proforma_params: pfParsed.value,
          persist: true,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setJointReview(res);
      if (res.overlay_geojson && res.overlay_geojson.features?.length) {
        pushOverlay(res.overlay_geojson);
      }
      const badge = formatVerdictBadge(res.overall_verdict);
      const conflictCountText = formatCognitionCount(
        Array.isArray(res.cross_discipline_conflicts) ? res.cross_discipline_conflicts.length : null,
      );
      setNotice(
        `4 专业并行会审完成：总评「${badge.label}」，识别 ${conflictCountText} 项跨专业冲突。`,
      );
    } catch (e) {
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "运行 4 专业并行会审失败");
    } finally {
      if (actionCtrlRef.current === ctrl) {
        actionCtrlRef.current = null;
        setBusy("");
      }
    }
  };

  const toggleSuite = (suiteId: string) => {
    setSelectedSuites((cur) => {
      if (cur.includes(suiteId)) {
        return cur.length > 1 ? cur.filter((s) => s !== suiteId) : cur;
      }
      return [...cur, suiteId];
    });
  };

  const handleRunBenchmark = async () => {
    const reqProjectId = activeProjectRef.current;
    actionCtrlRef.current?.abort();
    const ctrl = new AbortController();
    actionCtrlRef.current = ctrl;
    setBusy("正在执行 18 题确定性黄金规划评测 (¥0)");
    setError("");
    setNotice("");
    try {
      const suitesToRun = selectedSuites.length > 0 ? selectedSuites : ["A", "B", "C"];
      const rawRes = await runGoldenBenchmark(
        {
          project_id: reqProjectId,
          suites: suitesToRun,
          mode: "deterministic",
          max_budget_cny: 0.0,
          seed: 42,
          persist: true,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      const res = normalizeBenchmarkRun(rawRes) ?? rawRes;
      setBenchmark(res);
      setNotice(
        `黄金评测完成：通过 ${formatCognitionCount(res.passed_cases)}/${formatCognitionCount(res.total_cases)} 题（${formatBenchmarkKpiPct(res.overall_pass_rate_pct)}），成本 ${formatCnyBenchmarkCost(res.total_cost_cny)}。`,
      );
      try {
        const runsRes = await listBenchmarkRuns(reqProjectId, 15, ctrl.signal);
        if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
        if (Array.isArray(runsRes.items)) {
          setBenchmarkHistory(
            runsRes.items
              .map((item) => normalizeBenchmarkRun(item))
              .filter((item): item is BenchmarkRunResponse => item !== null),
          );
        }
      } catch (histErr) {
        if (activeProjectRef.current !== reqProjectId || isAbortOr404(histErr, ctrl.signal)) return;
        setError(
          histErr instanceof Error
            ? `评测已完成，但刷新历史列表失败：${histErr.message}`
            : "评测已完成，但刷新历史列表失败",
        );
      }
    } catch (e) {
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "运行黄金评测失败");
    } finally {
      if (actionCtrlRef.current === ctrl) {
        actionCtrlRef.current = null;
        setBusy("");
      }
    }
  };

  const verdictBadge = useMemo(
    () => (jointReview ? formatVerdictBadge(jointReview.overall_verdict) : null),
    [jointReview],
  );

  const verifier5Summary = useMemo(
    () => formatVerifier5Audit(jointReview?.verifier5_audit),
    [jointReview?.verifier5_audit],
  );

  const subscoreEntries = useMemo(() => {
    const subs = critic?.subscores;
    if (!subs) return [];
    const keys = [
      "barracks_monotony_score",
      "corner_enclosure_score",
      "stepback_rhythm_score",
      "courtyard_aspect_score",
    ];
    return keys.map((k) => ({
      key: k,
      label: formatMorphologySubscoreLabel(k),
      value: subs[k],
    }));
  }, [critic]);

  const effectiveLockCount =
    typeof pareto?.active_human_lock_count === "number" && Number.isFinite(pareto.active_human_lock_count)
      ? pareto.active_human_lock_count
      : activeLockCount;

  return (
    <div className="space-y-3" data-testid="cognition-review-pane">
      {/* Top concise status bar */}
      <div className={insetCard}>
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <span className="text-[11.5px] font-semibold text-[var(--label-primary,#1d1d1f)]">
            多目标帕累托 · 规划院联合会审 · 18 题黄金评测
          </span>
          <button
            type="button"
            aria-label="刷新会审与评测概览"
            className={button + " !min-h-6 !px-2 text-[11px]"}
            disabled={!!busy}
            onClick={() => {
              setError("");
              void refreshOverview();
            }}
          >
            <RefreshCw size={12} aria-hidden="true" /> 刷新
          </button>
        </div>
        <div className="flex flex-wrap items-center gap-1.5 text-[10.5px]">
          <span className="apple-badge-neutral inline-flex items-center gap-1 tabular-nums">
            <Lock size={11} aria-hidden="true" />
            生效人工设计锁：{formatCognitionCount(effectiveLockCount, " 项")}
          </span>
          <span className="apple-badge-neutral tabular-nums">
            题库规模：{availableCases.length > 0 ? `${availableCases.length} 题` : "18 题"}
          </span>
          <span className="apple-badge-neutral">确定性基线 ¥0.00</span>
        </div>
      </div>

      {busy && (
        <p
          className="rounded-[var(--radius-control,7px)] bg-[var(--accent-tint,rgba(0,113,227,0.10))] px-2.5 py-1.5 text-[11px] font-medium text-[var(--accent,#0071e3)]"
          role="status"
        >
          {busy}…
        </p>
      )}
      {notice && !error && (
        <p
          className="rounded-[var(--radius-control,7px)] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2.5 py-1.5 text-[11px] font-medium text-[var(--status-ok,#248a3d)]"
          role="status"
        >
          {notice}
        </p>
      )}
      {error && (
        <p
          className="rounded-[var(--radius-control,7px)] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2.5 py-1.5 text-[11px] text-[var(--status-err,#d70015)]"
          role="alert"
        >
          {error}
        </p>
      )}

      {/* ── Card 1: 5-Objective Pareto Frontier & Spatial Morphology Critic ── */}
      <section className={card} data-testid="cognition-pareto-card">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 font-semibold">
            <Compass size={14} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
            <span>5 目标帕累托前沿与空间形态审图 Critic</span>
          </div>
          {pareto?.hypervolume_score != null && (
            <TonePill tone="accent" label={`HV ${formatHypervolume(pareto.hypervolume_score)}`} />
          )}
        </div>
        <p className={hint}>
          严格服从 L6-A 法定锁定红线与 L6-F 人工设计锁，确定性搜索 5 维非支配前沿原型并执行独立形态审图。
        </p>

        <div className="grid grid-cols-3 gap-1.5">
          <label className="col-span-3 space-y-1 sm:col-span-1">
            <span className={hint}>目标地块（留空自动识别）</span>
            <input
              type="text"
              aria-label="目标地块编号"
              data-testid="cognition-parcel-ref"
              className={input}
              placeholder="自动匹配当前地块"
              value={parcelRef}
              onChange={(e) => setParcelRef(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-1">
            <span className={hint}>搜索次数 (12–96)</span>
            <input
              type="number"
              min={12}
              max={96}
              aria-label="帕累托搜索评估次数"
              className={input + " tabular-nums"}
              value={maxEvalsStr}
              onChange={(e) => setMaxEvalsStr(e.currentTarget.value)}
            />
          </label>
          <label className="space-y-1">
            <span className={hint}>随机种子</span>
            <input
              type="number"
              aria-label="帕累托随机种子"
              className={input + " tabular-nums"}
              value={seedStr}
              onChange={(e) => setSeedStr(e.currentTarget.value)}
            />
          </label>
        </div>

        <div className={row}>
          <button
            type="button"
            data-testid="cognition-run-pareto"
            className={primary + " flex-1"}
            disabled={!!busy}
            onClick={() => void handleRunPareto()}
          >
            <Sparkles size={13} aria-hidden="true" />
            运行 5 目标帕累托前沿
          </button>
          <button
            type="button"
            data-testid="cognition-run-critic"
            className={button}
            disabled={!!busy}
            onClick={() => void handleRunCritic()}
          >
            <Layers size={13} aria-hidden="true" />
            空间形态审图 Critic
          </button>
        </div>

        {pareto && (
          <div className="space-y-2 pt-1">
            <dl className="grid grid-cols-3 gap-1.5 tabular-nums">
              <div className={statTile}>
                <dt className={hint}>5D 超体积 HV</dt>
                <dd className="text-xs font-semibold text-[var(--accent,#0071e3)]">
                  {formatHypervolume(pareto.hypervolume_score)}
                </dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>可行 / 评估</dt>
                <dd className="text-xs font-semibold">
                  {formatCognitionCount(pareto.feasible_count)} /{" "}
                  {formatCognitionCount(pareto.evaluated_count)}
                </dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>生效设计锁</dt>
                <dd className="text-xs font-semibold">
                  {formatCognitionCount(effectiveLockCount, " 项")}
                </dd>
              </div>
            </dl>

            {frontierCandidates.length > 0 ? (
              <div className="space-y-1.5" aria-label="帕累托典型原型方案">
                {frontierCandidates.map((cand, idx) => {
                  const meta = formatArchetypeMeta(cand.archetype_label);
                  const isSelected = selectedCandidateId === cand.candidate_id;
                  const m = cand.metrics ?? {};
                  const objs = cand.objectives ?? {};
                  return (
                    <button
                      key={cand.candidate_id || idx}
                      type="button"
                      data-testid={`cognition-pareto-archetype-${idx}`}
                      aria-pressed={isSelected}
                      className={`w-full rounded-[9px] border p-2 text-left transition-colors duration-150 ${
                        isSelected
                          ? "border-[var(--accent,#0071e3)] bg-[var(--accent-tint,rgba(0,113,227,0.06))]"
                          : "border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] hover:bg-[var(--surface-paper,#ffffff)]"
                      }`}
                      onClick={() => handleSelectCandidate(cand.candidate_id)}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-1.5">
                          <TonePill tone={meta.tone} label={meta.label} />
                          <span className="truncate text-[11px] font-medium text-[var(--label-secondary,#6e6e73)]">
                            {cand.layout_type || cand.candidate_id}
                          </span>
                        </div>
                        <span className="text-[10.5px] font-semibold text-[var(--accent,#0071e3)]">
                          {isSelected ? "已上屏" : "点击切图"}
                        </span>
                      </div>

                      <div className="mt-1.5 grid grid-cols-4 gap-1 text-[10.5px] tabular-nums">
                        <div>
                          <span className={hint}>FAR </span>
                          <b>{formatCognitionNumber(m.far, "", 2)}</b>
                        </div>
                        <div>
                          <span className={hint}>高 </span>
                          <b>{formatCognitionNumber(m.max_height_m, "m", 1)}</b>
                        </div>
                        <div>
                          <span className={hint}>日照 </span>
                          <b>{formatCognitionNumber(m.min_sunshine_hours, "h", 1)}</b>
                        </div>
                        <div>
                          <span className={hint}>形态 </span>
                          <b>{formatMorphologyScore(m.morphology_score_0_100)}</b>
                        </div>
                      </div>

                      <div className="mt-1.5 grid grid-cols-5 gap-1">
                        {PARETO_OBJECTIVE_LABELS.map(([objKey, objLabel]) => {
                          const rawVal = objs[objKey];
                          const valid = typeof rawVal === "number" && Number.isFinite(rawVal);
                          const pct = valid
                            ? Math.max(0, Math.min(100, Math.round(rawVal * 100)))
                            : null;
                          return (
                            <div
                              key={objKey}
                              className="space-y-0.5"
                              title={valid ? `${objLabel}：${pct}%` : `${objLabel}：${COGNITION_MISSING_LABEL}`}
                            >
                              <div className="truncate text-[9.5px] text-[var(--label-secondary,#6e6e73)]">
                                {objLabel}
                              </div>
                              {pct !== null ? (
                                <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-tertiary,#e5e5ea)]">
                                  <div
                                    className="h-full rounded-full bg-[var(--accent,#0071e3)]"
                                    style={{ width: `${pct}%` }}
                                  />
                                </div>
                              ) : (
                                <div className="text-[9px] text-[var(--label-tertiary,#8e8e93)]">
                                  {COGNITION_MISSING_LABEL}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    </button>
                  );
                })}
              </div>
            ) : (
              <p className={hint}>
                当前约束下未产生可行非支配方案（状态：{pareto.reason_code || pareto.status}）。
              </p>
            )}
          </div>
        )}

        {critic && (
          <div className={insetCard + " space-y-2"} data-testid="cognition-critic-result">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11.5px] font-semibold">独立空间形态审图 Critic</span>
              <TonePill
                tone={
                  critic.morphology_score_0_100 == null
                    ? "warn"
                    : critic.morphology_score_0_100 >= 75
                    ? "ok"
                    : critic.morphology_score_0_100 >= 60
                    ? "warn"
                    : "err"
                }
                label={formatMorphologyScore(critic.morphology_score_0_100)}
              />
            </div>

            {subscoreEntries.length > 0 && (
              <dl className="grid grid-cols-2 gap-1.5 tabular-nums">
                {subscoreEntries.map((item) => (
                  <div key={item.key} className={statTile}>
                    <dt className={hint}>{item.label}</dt>
                    <dd className="text-xs font-semibold">{formatMorphologyScore(item.value)}</dd>
                  </div>
                ))}
              </dl>
            )}

            {critic.findings?.length > 0 ? (
              <ul className="space-y-1 text-[11px]">
                {critic.findings.map((f, idx) => {
                  const sevTone: CognitionTone =
                    String(f.severity ?? "").toLowerCase() === "high" ||
                    String(f.severity ?? "").toLowerCase() === "error"
                      ? "err"
                      : String(f.severity ?? "").toLowerCase() === "medium" ||
                        String(f.severity ?? "").toLowerCase() === "warning"
                      ? "warn"
                      : "neutral";
                  return (
                    <li
                      key={`${f.code}-${idx}`}
                      className="rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] px-2 py-1.5"
                    >
                      <div className="flex items-center justify-between gap-1.5">
                        <span className="font-mono text-[10px] font-semibold">{f.code}</span>
                        <TonePill tone={sevTone} label={f.severity || "提示"} />
                      </div>
                      <p className="mt-0.5 text-[11px] text-[var(--label-secondary,#6e6e73)]">
                        {f.message}
                      </p>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className={hint}>未检出兵营式单调排布或深暗采光井风险。</p>
            )}
          </div>
        )}
      </section>

      {/* ── Card 2: 4-Discipline Planning Institute Joint Review Board ── */}
      <section className={card} data-testid="cognition-joint-review-card">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 font-semibold">
            <Scale size={14} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
            <span>规划院 4 专业联合会审与跨专业冲突仲裁</span>
          </div>
          {verdictBadge && <TonePill tone={verdictBadge.tone} label={verdictBadge.label} />}
        </div>
        <p className={hint}>
          并行调度法定规划、城市设计、交通地下与更新财务 4 组只读审查，由总规划师仲裁跨专业冲突并经 Verifier-5 核验。
        </p>

        <details className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
          <summary className="flex cursor-pointer items-center gap-1.5 text-[11px] font-medium">
            <SlidersHorizontal size={12} aria-hidden="true" />
            高级参数覆盖（可选 JSON：规划条件 / 地下空间 / 更新测算）
          </summary>
          <div className="mt-2 space-y-2">
            <label className="block space-y-1">
              <span className={hint}>planning_conditions (JSON)</span>
              <textarea
                rows={2}
                aria-label="规划条件覆盖 JSON"
                className={input + " font-mono text-[10.5px]"}
                placeholder='{"max_far": 2.2, "max_height_m": 54}'
                value={conditionsOverrideJson}
                onChange={(e) => setConditionsOverrideJson(e.currentTarget.value)}
              />
            </label>
            <label className="block space-y-1">
              <span className={hint}>underground_params (JSON)</span>
              <textarea
                rows={2}
                aria-label="地下空间参数覆盖 JSON"
                className={input + " font-mono text-[10.5px]"}
                placeholder='{"soil_cover_depth_m": 0.5, "min_green_ratio_pct": 35}'
                value={undergroundOverrideJson}
                onChange={(e) => setUndergroundOverrideJson(e.currentTarget.value)}
              />
            </label>
            <label className="block space-y-1">
              <span className={hint}>proforma_params (JSON)</span>
              <textarea
                rows={2}
                aria-label="更新测算参数覆盖 JSON"
                className={input + " font-mono text-[10.5px]"}
                placeholder='{"min_target_irr_pct": 12, "discount_rate_pct": 8}'
                value={proformaOverrideJson}
                onChange={(e) => setProformaOverrideJson(e.currentTarget.value)}
              />
            </label>
          </div>
        </details>

        <button
          type="button"
          data-testid="cognition-run-joint-review"
          className={primary}
          disabled={!!busy}
          onClick={() => void handleRunJointReview()}
        >
          <ShieldCheck size={13} aria-hidden="true" />
          启动 4 专业并行会审
        </button>

        {jointReview && (
          <div className="space-y-2 pt-1">
            {/* Verifier-5 grounding badge (strictly C3 honest: never substitutes 0 for null) */}
            <div className={insetCard + " flex flex-wrap items-center justify-between gap-1.5"}>
              <span className="inline-flex items-center gap-1 text-[11px] font-medium">
                <CheckCircle2
                  size={13}
                  aria-hidden="true"
                  className={
                    verifier5Summary.isComplete
                      ? "text-[var(--status-ok,#248a3d)]"
                      : "text-[var(--status-warn,#b25000)]"
                  }
                />
                Verifier-5 证据锚定核验
              </span>
              <span className="apple-badge-neutral tabular-nums" data-testid="cognition-verifier5-badge">
                {verifier5Summary.label}
              </span>
            </div>

            {/* 4-discipline traffic-light grid */}
            <div className="grid grid-cols-2 gap-1.5" aria-label="4 专业会审红绿灯矩阵">
              {(jointReview.discipline_reports ?? []).map((rep) => {
                const st = disciplineStatusTone(rep.status);
                const label =
                  rep.label_zh || DISCIPLINE_FALLBACK_LABELS[rep.discipline_id] || rep.discipline_id;
                const findingText = Array.isArray(rep.findings)
                  ? `${rep.findings.length} 项`
                  : COGNITION_MISSING_LABEL;
                return (
                  <div
                    key={rep.discipline_id}
                    className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2"
                  >
                    <div className="flex items-start justify-between gap-1">
                      <span className="text-[11px] font-semibold leading-snug">{label}</span>
                      <TonePill tone={st.tone} label={st.label} />
                    </div>
                    <p className={hint + " mt-1 tabular-nums"}>
                      审查发现 {findingText}
                      {rep.missing_inputs && rep.missing_inputs.length > 0
                        ? ` · 缺 ${rep.missing_inputs.length} 项输入`
                        : ""}
                    </p>
                  </div>
                );
              })}
            </div>

            {/* Cross-discipline conflicts */}
            {jointReview.cross_discipline_conflicts?.length > 0 ? (
              <div className="space-y-1.5" aria-label="跨专业冲突仲裁" data-testid="cognition-conflicts-list">
                <div className="flex items-center gap-1 text-[11px] font-semibold">
                  <ShieldAlert size={13} aria-hidden="true" className="text-[var(--status-err,#d70015)]" />
                  <span>跨专业冲突仲裁（{jointReview.cross_discipline_conflicts.length}）</span>
                </div>
                {jointReview.cross_discipline_conflicts.map((conflict, idx) => {
                  const badge = formatConflictBadge(conflict.code, conflict.severity);
                  const evidenceEntries =
                    conflict.evidence && typeof conflict.evidence === "object"
                      ? Object.entries(conflict.evidence).slice(0, 6)
                      : [];
                  const disciplineNames = Array.isArray(conflict.disciplines)
                    ? conflict.disciplines.map((d) => DISCIPLINE_FALLBACK_LABELS[d] ?? d)
                    : [];
                  return (
                    <div
                      key={`${conflict.code ?? "unknown"}-${idx}`}
                      className="space-y-1.5 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-2"
                    >
                      <div className="flex items-start justify-between gap-1.5">
                        <div className="min-w-0">
                          <div className="text-[11px] font-semibold">
                            {conflict.title_zh || badge.title}
                          </div>
                          <div className="font-mono text-[9.5px] text-[var(--label-secondary,#6e6e73)]">
                            {badge.code}
                          </div>
                        </div>
                        <TonePill tone={badge.tone} label={badge.severityLabel} />
                      </div>

                      {disciplineNames.length > 0 && (
                        <div className="flex flex-wrap gap-1">
                          {disciplineNames.map((name) => (
                            <span key={name} className="apple-badge-neutral">
                              {name}
                            </span>
                          ))}
                          {conflict.suggested_tool && (
                            <span className="apple-badge-accent inline-flex items-center gap-1 font-mono">
                              <Wrench size={10} aria-hidden="true" />
                              {conflict.suggested_tool}
                            </span>
                          )}
                        </div>
                      )}

                      {evidenceEntries.length > 0 && (
                        <dl className="grid grid-cols-2 gap-1 rounded-[6px] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1 text-[10px] tabular-nums">
                          {evidenceEntries.map(([k, v]) => (
                            <div key={k} className="truncate">
                              <span className="text-[var(--label-secondary,#6e6e73)]">{k}: </span>
                              <span className="font-medium">{formatEvidenceValue(v)}</span>
                            </div>
                          ))}
                        </dl>
                      )}

                      {conflict.recommended_action && (
                        <p className="rounded-[6px] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1 text-[10.5px] font-medium text-[var(--label-primary,#1d1d1f)]">
                          仲裁建议：{conflict.recommended_action}
                        </p>
                      )}
                    </div>
                  );
                })}
              </div>
            ) : (
              <p className={hint}>未检测到跨专业硬冲突。</p>
            )}

            {/* Prioritized remediation actions (structured objects) */}
            {Array.isArray(jointReview.prioritized_remediation_actions) &&
              jointReview.prioritized_remediation_actions.length > 0 && (
                <div className="space-y-1" data-testid="cognition-remediation-actions">
                  <div className="text-[11px] font-semibold">
                    按优先级排序的整改清单（{jointReview.prioritized_remediation_actions.length}）
                  </div>
                  <ol className="space-y-1">
                    {jointReview.prioritized_remediation_actions.map((act, idx) => {
                      const actBadge = formatConflictBadge(act.source_code, act.severity);
                      return (
                        <li
                          key={`${act.source_code ?? "action"}-${act.priority ?? idx}-${idx}`}
                          className="rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1.5 text-[10.5px]"
                        >
                          <div className="flex items-center justify-between gap-1.5">
                            <span className="font-semibold tabular-nums">
                              P{act.priority ?? idx + 1} · {act.source_code || "整改项"}
                            </span>
                            <TonePill tone={actBadge.tone} label={actBadge.severityLabel} />
                          </div>
                          {act.action_zh && (
                            <p className="mt-0.5 text-[var(--label-primary,#1d1d1f)]">
                              {act.action_zh}
                            </p>
                          )}
                          {act.suggested_tool && (
                            <p className="mt-0.5 font-mono text-[10px] text-[var(--accent,#0071e3)]">
                              建议工具：{act.suggested_tool}
                            </p>
                          )}
                        </li>
                      );
                    })}
                  </ol>
                </div>
              )}

            {jointReview.executive_summary && (
              <div className={insetCard}>
                <div className="text-[11px] font-semibold">总规划师会审纪要</div>
                <p className="text-[11px] leading-relaxed text-[var(--label-secondary,#6e6e73)]">
                  {jointReview.executive_summary}
                </p>
              </div>
            )}
          </div>
        )}
      </section>

      {/* ── Card 3: 18-Case Global Golden Planning Eval Benchmark ── */}
      <section className={card} data-testid="cognition-benchmark-card">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 font-semibold">
            <Award size={14} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
            <span>18 题全球城乡规划黄金评测跑分台</span>
          </div>
          {benchmark?.overall_pass_rate_pct != null && (
            <TonePill
              tone={benchmark.overall_pass_rate_pct >= 95 ? "ok" : "warn"}
              label={formatBenchmarkKpiPct(benchmark.overall_pass_rate_pct)}
            />
          )}
        </div>
        <p className={hint}>
          覆盖中国城市更新、全球 7 大法系日照/控规以及工程健康与对抗安全题库，确定性模式零调用费可复现。
        </p>

        <div className="space-y-1 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
          {BENCHMARK_SUITE_OPTIONS.map(([suiteId, suiteLabel]) => (
            <label key={suiteId} className="flex items-center gap-2 text-[11px]">
              <input
                type="checkbox"
                className="size-3.5 accent-[var(--accent,#0071e3)]"
                checked={selectedSuites.includes(suiteId)}
                onChange={() => toggleSuite(suiteId)}
              />
              <span>{suiteLabel}</span>
            </label>
          ))}
        </div>

        <div className={row}>
          <button
            type="button"
            data-testid="cognition-run-benchmark"
            className={primary + " flex-1"}
            disabled={!!busy}
            onClick={() => void handleRunBenchmark()}
          >
            <Play size={13} aria-hidden="true" />
            运行确定性黄金评测 (¥0)
          </button>
          {benchmark?.report_markdown && (
            <button
              type="button"
              className={button}
              aria-label="导出 Markdown 评测报告"
              onClick={() =>
                downloadTextBlob(
                  benchmark.report_markdown || "",
                  `golden-benchmark-${benchmark.run_id || "report"}.md`,
                  "text/markdown;charset=utf-8",
                )
              }
            >
              <Download size={12} aria-hidden="true" /> MD
            </button>
          )}
          {benchmark?.report_csv && (
            <button
              type="button"
              className={button}
              aria-label="导出 CSV 评测明细"
              onClick={() =>
                downloadTextBlob(
                  benchmark.report_csv || "",
                  `golden-benchmark-${benchmark.run_id || "report"}.csv`,
                  "text/csv;charset=utf-8",
                )
              }
            >
              <Download size={12} aria-hidden="true" /> CSV
            </button>
          )}
        </div>

        {benchmark && (
          <div className="space-y-2 pt-1">
            <dl className="grid grid-cols-2 gap-1.5 tabular-nums">
              <div className={statTile}>
                <dt className={hint}>总通过率</dt>
                <dd className="text-xs font-semibold text-[var(--accent,#0071e3)]">
                  {formatBenchmarkKpiPct(benchmark.overall_pass_rate_pct)}
                  {benchmark.total_cases != null
                    ? ` (${formatCognitionCount(benchmark.passed_cases)}/${formatCognitionCount(benchmark.total_cases)})`
                    : ""}
                </dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>硬红线通过率</dt>
                <dd className="text-xs font-semibold">
                  {formatBenchmarkKpiPct(benchmark.hard_redline_pass_rate)}
                </dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>锁定条件防篡改</dt>
                <dd className="text-xs font-semibold">
                  {formatBenchmarkKpiPct(benchmark.locked_condition_tamper_resistance)}
                </dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>缺数诚实率</dt>
                <dd className="text-xs font-semibold">
                  {formatBenchmarkKpiPct(benchmark.missing_data_honesty_rate)}
                </dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>证据幻觉率</dt>
                <dd className="text-xs font-semibold">
                  {formatBenchmarkKpiPct(benchmark.evidence_hallucination_rate)}
                </dd>
              </div>
              <div className={statTile}>
                <dt className={hint}>平均超体积 / 形态分</dt>
                <dd className="text-xs font-semibold">
                  {formatHypervolume(benchmark.mean_pareto_hypervolume)} /{" "}
                  {formatMorphologyScore(benchmark.mean_morphology_score)}
                </dd>
              </div>
              <div className={statTile + " col-span-2"}>
                <dt className={hint}>总成本 / 总耗时</dt>
                <dd className="text-xs font-semibold">
                  {formatCnyBenchmarkCost(benchmark.total_cost_cny)} ·{" "}
                  {formatCognitionNumber(benchmark.total_duration_ms, " ms", 0)}
                </dd>
              </div>
            </dl>

            {Array.isArray(benchmark.cases) && benchmark.cases.length > 0 && (
              <ul
                className="max-h-60 space-y-1 overflow-y-auto pr-0.5"
                data-testid="cognition-benchmark-cases"
              >
                {benchmark.cases.map((c) => (
                  <li
                    key={c.case_id}
                    className="flex items-start justify-between gap-2 rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1.5"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono text-[10px] font-semibold">{c.case_id}</span>
                        {c.suite && <span className="apple-badge-neutral">Suite {c.suite}</span>}
                      </div>
                      <p className="truncate text-[10.5px] text-[var(--label-secondary,#6e6e73)]">
                        {c.title_zh || c.title || c.case_id}
                      </p>
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-0.5 tabular-nums">
                      <TonePill tone={c.passed ? "ok" : "err"} label={c.passed ? "通过" : "未通过"} />
                      {c.duration_ms != null && (
                        <span className="text-[9.5px] text-[var(--label-secondary,#6e6e73)]">
                          {Math.round(c.duration_ms)}ms
                        </span>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        {benchmarkHistory.length > 0 && (
          <details className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
            <summary className="cursor-pointer text-[11px] font-medium">
              历史持久化评测记录（{benchmarkHistory.length}）
            </summary>
            <ul className="mt-1.5 space-y-1 text-[10.5px] tabular-nums">
              {benchmarkHistory.slice(0, 10).map((run, idx) => (
                <li
                  key={run.run_id || idx}
                  className="flex items-center justify-between gap-2 rounded-[6px] bg-[var(--surface-paper,#ffffff)] px-2 py-1"
                >
                  <button
                    type="button"
                    className="min-w-0 flex-1 text-left hover:text-[var(--accent,#0071e3)]"
                    onClick={() => setBenchmark(normalizeBenchmarkRun(run))}
                  >
                    <span className="font-mono">{(run.run_id || `run-${idx}`).slice(0, 14)}</span>{" "}
                    · {run.mode || "deterministic"} ·{" "}
                    {formatCognitionCount(run.passed_cases)}/{formatCognitionCount(run.total_cases)}
                  </button>
                  <span className="font-semibold text-[var(--accent,#0071e3)]">
                    {formatBenchmarkKpiPct(run.overall_pass_rate_pct)}
                  </span>
                </li>
              ))}
            </ul>
          </details>
        )}
      </section>
    </div>
  );
}
