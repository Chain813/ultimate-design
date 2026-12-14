import { useEffect,useMemo,useRef,useState } from "react";
import { apiGet,apiPut,streamSSE } from "../../services/apiClient";
import {
useActiveStreams,
useTargetPlot,
type StudioFeatureProps,
} from "../studioFeature";
import { useStudioStore } from "../../store/useStudioStore";
import * as echarts from "echarts";

interface Stage06Sections {
  case_benchmark: string;
  design_concept: string;
  design_basis: string;
  design_principles: string;
  design_positioning: string;
}

interface DebateCitation {
  source: string;
  clause?: string;
  snippet?: string;
}

interface DebateTurn {
  id: string;
  round: number;
  role: "gov" | "resident" | "developer";
  roleLabel: string;
  speakerTitle: string;
  content: string;
  keyDemand: string;
  citations: DebateCitation[];
}

interface StrategyMatrixRow {
  id: string;
  problem: string;
  goal: string;
  strategy: string;
  indicator: string;
  stakeholder: string;
}

export const STAGE06_SECTION_META: Array<{
  key: keyof Stage06Sections;
  title: string;
  badge: string;
  promptHint: string;
}> = [
  {
    key: "case_benchmark",
    title: "标杆案例对标",
    badge: "国内外更新范式",
    promptHint: "对标北京杨梅竹斜街、上海新天地及寒地历史街区渐进式微更新经验",
  },
  {
    key: "design_concept",
    title: "核心设计理念",
    badge: "风貌与活力共生",
    promptHint: "提出针灸式微更新、寒地全季慢行街区与新旧肌理有机织补理念",
  },
  {
    key: "design_basis",
    title: "上位规划依据",
    badge: "法定图则与规范",
    promptHint: "衔接国土空间总体规划、历史文化街区保护规划与控规刚性边界",
  },
  {
    key: "design_principles",
    title: "四大设计原则",
    badge: "生态·人本·文脉·韧性",
    promptHint: "确立文脉保护优先、慢行优先、职住平衡与公服均等化四大原则",
  },
  {
    key: "design_positioning",
    title: "功能定位体系",
    badge: "产业与空间坐标",
    promptHint: "构建文旅商创复合街区、全龄友好社区与历史风貌展示窗口",
  },
];

function mapBackendMatrixRows(rawRows: any[]): StrategyMatrixRow[] {
  return rawRows.filter(r => r && typeof r === "object").map((r, index) => ({
    ...r,
    id: String(r.id || "sm-" + index),
    problem: String(r.problem ?? r.issue ?? r["问题痛点"] ?? r.direction ?? ""),
    goal: String(r.goal ?? r.objective ?? r["规划目标"] ?? r["更新目标"] ?? ""),
    strategy: String(r.strategy ?? r.action ?? r.measure ?? r["具体举措"] ?? ""),
    indicator: String(r.indicator ?? r.metric ?? r["管控指标"] ?? ""),
    stakeholder: String(r.stakeholder ?? r.owner ?? r["实施主体"] ?? r["策略方向"] ?? ""),
  }));
}

function mapDebateTurn(t: any, fallbackId: string): DebateTurn {
  const rawRole = String(t.role_key || t.role || "gov").toLowerCase();
  const roleKey: "gov" | "resident" | "developer" =
    rawRole.includes("resident") || rawRole.includes("居民")
      ? "resident"
      : rawRole.includes("dev") || rawRole.includes("开发")
        ? "developer"
        : "gov";
  const rawCitations = Array.isArray(t.rag_citations)
    ? t.rag_citations
    : Array.isArray(t.citations)
      ? t.citations
      : [];
  return {
    id: fallbackId,
    round: Number(t.round || 1),
    role: roleKey,
    roleLabel:
      t.display_name ||
      t.role_label ||
      (roleKey === "gov"
        ? "政府规资与风貌主管部门"
        : roleKey === "resident"
          ? "原住居民与商户议事代表"
          : "城市更新实施主体 / 开发商"),
    speakerTitle: t.round_label || t.title || `第 ${t.round || 1} 轮博弈发言`,
    content: t.speech || t.formal || t.content || t.text || "",
    keyDemand: t.thinking || t.key_demand || "未提供",
    citations: rawCitations.filter((c: any) => c?.id !== "rag_fallback_1" &&
      typeof c?.source === "string" && c.source.trim() &&
      [c.clause, c.snippet].some(s => typeof s === "string" && s.trim())),
  };
}

function extractRadarVector(raw: any): number[] {
  const values = Array.isArray(raw) ? raw : ["空间品质", "经济可行", "民生保障", "历史风貌", "法规合规"]
    .map(key => raw?.[key]);
  return values.length === 5 && values.every(v => typeof v === "number" && v >= 0 && v <= 100)
    ? values : [];
}

type Draft = { sections?: Partial<Stage06Sections>; rows?: StrategyMatrixRow[]; brief?: string; topic?: string };
type Edit<T> = T | ((previous: T) => T);
const emptySections: Stage06Sections = {
  case_benchmark: "", design_concept: "", design_basis: "", design_principles: "", design_positioning: "",
};
function emptyState(owner: object) {
  return {
    owner, sections: emptySections, rows: [] as StrategyMatrixRow[], turns: [] as DebateTurn[],
    brief: "", scores: { initial: [] as number[], final: [] as number[] },
    stage06Streaming: false, negotiating: false, matrixSaving: false,
    stage06Feedback: "", matrixFeedback: "", debateStreamLog: "",
  };
}

export function useStrategyStudio({ tab, stageTarget, inspectorTarget }: StudioFeatureProps) {
  const { activeProjectId, fusedPlots } = useStudioStore();
  const targetPlot = useTargetPlot();
  const { trackStream, releaseStream } = useActiveStreams();
  const plotId = String(targetPlot.plot_id ?? "").trim();
  const name = targetPlot.name;
  const valid = !!activeProjectId && !!plotId && !!name &&
    fusedPlots.some(p => String(p.plot_id) === plotId && p.name === name);
  const key = JSON.stringify([activeProjectId, plotId, name]);
  const owner = useMemo(() => ({
    scope: { project_id: activeProjectId, target_plot_id: plotId, target_plot_name: name },
    valid, active: false, changed06: false, changed07: false, saving: false,
    streams: new Map<string, AbortController>(),
  }), [activeProjectId, plotId, name, valid]);
  const [snapshot, setSnapshot] = useState(() => emptyState(owner));
  // Never display the previous parcel during the render before effect cleanup.
  const view = snapshot.owner === owner ? snapshot : emptyState(owner);
  const [edits, setEdits] = useState<Record<string, Draft>>({});
  const draft = edits[key] || {};
  const stage06Sections = { ...view.sections, ...draft.sections };
  const designBrief = draft.brief ?? view.brief;
  const strategyMatrix = draft.rows ?? view.rows;
  const debateTopic = draft.topic ?? "如何平衡风貌保护、居民配套与开发投入？";
  const { turns: debateTurns, scores: consensusScores, negotiating, stage06Streaming,
    matrixFeedback, matrixSaving, debateStreamLog, stage06Feedback } = view;
  const [stage06Collapsed, setStage06Collapsed] = useState(false);
  const [activeStage06Key, setActiveStage06Key] = useState<keyof Stage06Sections>("case_benchmark");
  const [govWeight, setGovWeight] = useState(40);
  const [residentWeight, setResidentWeight] = useState(35);
  const [developerWeight, setDeveloperWeight] = useState(25);
  const [expandedCitations, setExpandedCitations] = useState<Record<string, boolean>>({});
  const radarChartRef = useRef<HTMLDivElement | null>(null);
  const radarInstanceRef = useRef<echarts.ECharts | null>(null);
  const pick = "请先在当前工程中选择有效地块。";
  const mismatch = "工程或地块不匹配，未采用返回内容。";
  const unbound = "旧记录未标明所属地块，未自动载入。";

  function live() {
    const state = useStudioStore.getState();
    const plot = state.lockedTargetPlot ?? state.fusedPlots[0];
    return owner.active && state.activeProjectId === activeProjectId &&
      String(plot?.plot_id ?? "") === plotId && plot?.name === name;
  }
  function matches(payload: any) {
    return payload?.project_id === activeProjectId && String(payload.target_plot_id) === plotId &&
      payload.target_plot_name === name;
  }
  function update(patch: Partial<typeof view>) {
    if (owner.active) setSnapshot(prev => prev.owner === owner ? { ...prev, ...patch } : prev);
  }
  function edit(change: (prev: Draft) => Draft) {
    if (owner.active) setEdits(all => ({ ...all, [key]: change(all[key] || {}) }));
  }
  const setStage06Sections = (action: Edit<Stage06Sections>) => {
    edit(prev => {
      const before = { ...view.sections, ...prev.sections };
      const next = typeof action === "function" ? action(before) : action;
      const sections = { ...prev.sections };
      for (const { key: field } of STAGE06_SECTION_META) {
        if (next[field] !== before[field]) sections[field] = next[field];
      }
      return { ...prev, sections };
    });
    update({ stage06Feedback: "本地草稿，尚未保存。" });
  };
  const setDesignBrief = (text: string) => {
    edit(prev => ({ ...prev, brief: text }));
    update({ matrixFeedback: "" });
  };
  const setStrategyMatrix = (action: Edit<StrategyMatrixRow[]>) => {
    edit(prev => ({ ...prev, rows: typeof action === "function" ? action(prev.rows ?? view.rows) : action }));
    update({ matrixFeedback: "" });
  };
  const setDebateTopic = (text: string) => edit(prev => ({ ...prev, topic: text }));
  function turns(raw: any) {
    return Array.isArray(raw) ? raw.map((t, i) => mapDebateTurn(t || {}, key + ":" + i))
      .filter(t => typeof t.content === "string" && t.content.trim()) : [];
  }
  useEffect(() => {
    owner.active = true;
    let cancelled = false;
    setSnapshot(emptyState(owner));
    setExpandedCitations({});
    async function read(stage: "06" | "07") {
      const message = (msg: string) => update(stage === "06" ? { stage06Feedback: msg } :
        { debateStreamLog: msg, matrixFeedback: msg });
      const usable = () => !cancelled && live() && !(stage === "06" ? owner.changed06 : owner.changed07);
      if (!owner.valid) return message(pick);
      try {
        const data = await apiGet<any>("/api/v1/strategy/stage" + stage + "/state", owner.scope);
        if (!usable()) return;
        if (!matches(data) || data.status !== "ok") return message(mismatch);
        if (data.evidence_status === "empty") return;
        if (data.evidence_status !== "owned") return message(unbound);
        if (stage === "06") {
          const sections = { ...emptySections };
          for (const { key: field } of STAGE06_SECTION_META) {
            if (typeof data[field] === "string") sections[field] = data[field];
          }
          update({ sections });
        } else {
          update({
            turns: turns(data.dialogues),
            scores: { initial: [], final: extractRadarVector(data.consensus_radar) },
            rows: Array.isArray(data.matrix_rows) ? mapBackendMatrixRows(data.matrix_rows) : [],
            brief: typeof data.design_brief === "string" ? data.design_brief : "",
            debateStreamLog: data.brief_status === "unavailable" ? "本轮设计纲要未生成。" : "",
          });
        }
      } catch {
        if (usable()) message("当前地块的记录暂时无法读取。");
      }
    }
    void read("06");
    void read("07");
    return () => {
      cancelled = true;
      owner.active = false;
      owner.streams.forEach(ctrl => { ctrl.abort(); releaseStream(ctrl); });
      owner.streams.clear();
    };
  }, [owner]);

  useEffect(() => {
    if ((tab !== "negotiation" || !consensusScores.final.length) && radarInstanceRef.current) {
      radarInstanceRef.current.dispose();
      radarInstanceRef.current = null;
    }
  }, [tab, consensusScores]);

  useEffect(
    () => () => {
      radarInstanceRef.current?.dispose();
      radarInstanceRef.current = null;
    },
    []
  );

  useEffect(() => {
    const el = radarChartRef.current;
    if (tab !== "negotiation" || !el || !consensusScores.final.length) return;
    const existing = echarts.getInstanceByDom(el);
    const chart = existing || echarts.init(el);
    radarInstanceRef.current = chart;

    const option: echarts.EChartsOption = {
      animation: true,
      animationDuration: 680,
      animationDurationUpdate: 520,
      animationEasing: "cubicOut",
      animationEasingUpdate: "cubicOut",
      tooltip: {
        trigger: "item",
        backgroundColor: "rgba(255,255,255,0.97)",
        borderColor: "rgba(15,23,42,0.08)",
        borderWidth: 1,
        textStyle: { color: "#1d1d1f", fontSize: 12 },
      },
      legend: {
        bottom: 0,
        itemWidth: 12,
        itemHeight: 8,
        data: consensusScores.initial.length ? ["首轮评分", "末轮评分"] : ["末轮评分"],
        textStyle: { color: "#515154", fontSize: 11, fontWeight: 600 },
      },
      radar: {
        radius: "62%",
        center: ["50%", "45%"],
        indicator: [
          { name: "空间品质", max: 100 },
          { name: "经济可行", max: 100 },
          { name: "民生保障", max: 100 },
          { name: "历史风貌", max: 100 },
          { name: "法规合规", max: 100 },
        ],
        axisName: {
          color: "#1d1d1f",
          fontSize: 11.5,
          fontWeight: 600,
        },
        splitArea: {
          areaStyle: {
            color: ["rgba(0,113,227,0.018)", "rgba(0,113,227,0.045)"],
          },
        },
        splitLine: {
          lineStyle: { color: "rgba(15,23,42,0.075)" },
        },
        axisLine: {
          lineStyle: { color: "rgba(15,23,42,0.075)" },
        },
      },
      series: [
        {
          name: "三主体博弈共识演进",
          type: "radar",
          symbolSize: 5,
          data: [
            {
              value: consensusScores.initial,
              name: "首轮评分",
              lineStyle: { color: "#f59e0b", width: 1.8, type: "dashed" as const },
              itemStyle: { color: "#f59e0b" },
              areaStyle: { color: "rgba(245, 158, 11, 0.12)" },
            },
            {
              value: consensusScores.final,
              name: "末轮评分",
              lineStyle: { color: "#0071e3", width: 2.4 },
              itemStyle: { color: "#0071e3" },
              areaStyle: { color: "rgba(0, 113, 227, 0.20)" },
            },
          ].slice(consensusScores.initial.length ? 0 : 1),
        },
      ],
    };

    chart.setOption(option, true);
    const handleResize = () => {
      if (!chart.isDisposed()) chart.resize();
    };
    const resizeObserver =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => handleResize()) : null;
    resizeObserver?.observe(el);
    window.addEventListener("resize", handleResize);
    return () => {
      resizeObserver?.disconnect();
      window.removeEventListener("resize", handleResize);
    };
  }, [tab, consensusScores, stageTarget]);

  function stream(stage: "06" | "07", url: string, body: object,
                  receive: (kind: string, frame: any) => void, finish: (message: string) => void) {
    if (!live() || owner.streams.has(stage)) return;
    function end(reason = "") {
      if (owner.streams.get(stage) !== ctrl) return;
      owner.streams.delete(stage);
      releaseStream(ctrl);
      if (reason) ctrl.abort();
      if (live()) finish(reason);
    }
    const ctrl = trackStream(streamSSE(url, { ...owner.scope, ...body }, (ev, eventType) => {
      if (owner.streams.get(stage) !== ctrl || !live()) return;
      const kind = ev?.type || ev?.event || eventType;
      if (kind === "error") return end(ev.message || "生成中断。");
      if (!matches(ev)) return end(mismatch);
      receive(kind, ev);
    }, () => end(), err => end(err.message || "连接中断。")));
    owner.streams.set(stage, ctrl);
  }

  function handleGenerateStage06Section(field: keyof Stage06Sections) {
    if (!owner.valid || !live()) return update({ stage06Feedback: pick });
    if (owner.streams.has("06")) return;
    owner.changed06 = true;
    setActiveStage06Key(field);
    update({ stage06Streaming: true, stage06Feedback: "" });
    let result = "";
    stream("06", "/api/v1/strategy/stage06/generate/stream", { section: field }, (kind, ev) => {
      if (ev.section !== field) return;
      if (kind === "done" && typeof ev.content === "string") result = ev.content;
      if (kind === "chunk" && typeof ev.content === "string") {
        update({ stage06Feedback: "生成中，已收到 " + ev.content.length + " 字。" });
      }
    }, error => {
      if (error || !result.trim()) {
        return update({ stage06Streaming: false, stage06Feedback: error || "未收到完整章节，已保留原文。" });
      }
      update({ stage06Streaming: false, sections: { ...view.sections, [field]: result }, stage06Feedback: "" });
      edit(prev => {
        const sections = { ...prev.sections };
        if (sections[field] === draft.sections?.[field]) delete sections[field];
        return { ...prev, sections };
      });
    });
  }

  function filled(row: StrategyMatrixRow) {
    return [row.problem, row.goal, row.strategy, row.indicator, row.stakeholder].some(v => v.trim());
  }

  function handleStartStage07Negotiation() {
    if (!owner.valid || !live()) return update({ debateStreamLog: pick });
    if (owner.streams.has("07") || owner.saving) return;
    owner.changed07 = true;
    update({ negotiating: true, turns: [], scores: { initial: [], final: [] },
      matrixFeedback: "", debateStreamLog: "正在模拟三方协商…" });
    let final: any = null;
    let initial: number[] = [];
    let count = 0;
    stream("07", "/api/v1/strategy/stage07/negotiate/stream", {
      topic: debateTopic, weights: { gov: govWeight, resident: residentWeight, dev: developerWeight },
    }, (kind, ev) => {
      if (kind === "agent_speech") update({ debateStreamLog: "已收到 " + (++count) + " 条模拟发言。" });
      if (kind === "round_consensus" && ev.round === 1) initial = extractRadarVector(ev.scores);
      if (kind === "final_summary") final = ev;
    }, error => {
      const confirmed = turns(final?.dialogues);
      const rows = Array.isArray(final?.matrix_rows) ? mapBackendMatrixRows(final.matrix_rows) : [];
      if (error || !confirmed.length || confirmed.length !== final.dialogues.length ||
          !rows.length || rows.length !== final.matrix_rows.length || !rows.every(filled)) {
        return update({ negotiating: false, debateStreamLog: "协商未完成：" + (error || "缺少完整结果。") });
      }
      const brief = final.brief_status === "generated" && typeof final.design_brief === "string"
        ? final.design_brief : "";
      update({ negotiating: false, turns: confirmed, rows, brief,
        scores: { initial, final: extractRadarVector(final.consensus_radar) },
        debateStreamLog: brief ? "已收到本轮模拟记录和设计纲要。" : "已收到本轮模拟记录，设计纲要未生成。" });
    });
  }

  async function handleSaveStrategyMatrix() {
    if (!owner.valid || !live()) return update({ matrixFeedback: pick });
    if (owner.saving || owner.streams.has("07")) return;
    if (!strategyMatrix.length || !strategyMatrix.every(filled)) {
      return update({ matrixFeedback: "请填写策略内容或移除空白行。" });
    }
    owner.saving = true;
    owner.changed07 = true;
    update({ matrixSaving: true, matrixFeedback: "" });
    try {
      const saved = await apiPut<any>("/api/v1/strategy/stage07/matrix", {
        ...owner.scope, rows: strategyMatrix, ...(draft.brief !== undefined ? { design_brief: draft.brief } : {}),
      });
      if (!live()) return;
      if (!matches(saved) || saved.saved !== true || saved.status !== "ok" ||
          JSON.stringify(saved.rows) !== JSON.stringify(strategyMatrix) ||
          (draft.brief !== undefined && saved.design_brief !== draft.brief)) {
        throw new Error("未收到匹配的保存回执，已保留草稿。");
      }
      update({ rows: strategyMatrix, brief: designBrief, matrixFeedback: "已确认提交的版本。" });
      edit(prev => ({ ...prev, rows: prev.rows === draft.rows ? undefined : prev.rows,
        brief: prev.brief === draft.brief ? undefined : prev.brief }));
    } catch (err: any) {
      if (live()) update({ matrixFeedback: "保存未确认：" + (err?.message || "连接中断。") });
    } finally {
      owner.saving = false;
      if (live()) update({ matrixSaving: false });
    }
  }

  const totalWeightSum = Math.max(1, govWeight + residentWeight + developerWeight);
  const allCitationsExpanded = useMemo(() => {
    const withCitations = debateTurns.filter((t) => t.citations && t.citations.length > 0);
    return withCitations.length > 0 && withCitations.every((t) => Boolean(expandedCitations[t.id]));
  }, [debateTurns, expandedCitations]);

  return {
    activeStage06Key,
    allCitationsExpanded,
    consensusScores,
    debateStreamLog,
    debateTopic,
    debateTurns,
    designBrief,
    developerWeight,
    expandedCitations,
    govWeight,
    handleGenerateStage06Section,
    handleSaveStrategyMatrix,
    handleStartStage07Negotiation,
    inspectorTarget,
    matrixFeedback,
    matrixSaving,
    negotiating,
    radarChartRef,
    residentWeight,
    setActiveStage06Key,
    setDebateTopic,
    setDesignBrief,
    setDeveloperWeight,
    setExpandedCitations,
    setGovWeight,
    setResidentWeight,
    setStage06Collapsed,
    setStage06Sections,
    setStrategyMatrix,
    stage06Collapsed,
    stage06Sections,
    stage06Streaming,
    stage06Feedback,
    briefEdited: draft.brief !== undefined,
    matrixEdited: draft.rows !== undefined,
    strategyMatrix,
    tab,
    targetPlot,
    totalWeightSum,
  };
}
