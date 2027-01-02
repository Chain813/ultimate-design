import { useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, Calendar, CheckCircle2, Loader2, PieChart, Save } from "lucide-react";
import { AppleButton } from "../../components/ui";
import { ActionableBlockerCard } from "../../components/ui/ActionableBlockerCard";
import { apiGet, apiPut } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import type { FusedPlot } from "../../types/api";
import { DeliveryInspector } from "./DeliveryInspector";
import * as echarts from "echarts";

type Row = {
  plot_id: string; name: string; renewal_mode: string; phase: string;
  start_year: number | null; duration_years: number | null; investment_wan: number | null;
  funding_source: string; macro_role: string;
};
const phaseOptions = ["近期", "中期", "远期"];
const categories = ["留 (保护修缮)", "改 (功能活化)", "拆 (织补腾退)"];
const field = (r: Row) => r.name + " (" + r.plot_id + ")";
const numberOrNull = (value: string) => value.trim() === "" ? null : Number(value);
const money = (value: number) => value.toLocaleString("zh-CN", {maximumFractionDigits: 12});
const options = (list: string[], current: string) => ["", ...list, ...(current && !list.includes(current) ? [current] : [])]
  .map(text => <option key={text} value={text}>{text || "未指定"}</option>);
function valid(r: Row) {
  const {start_year: start, duration_years: span, investment_wan: cost} = r;
  return (cost === null || (Number.isFinite(cost) && cost >= 0)) &&
    (start === null || (Number.isInteger(start) && start >= 1000 && start <= 9999)) &&
    (span === null || (Number.isInteger(span) && span >= 1 && span <= 9000)) &&
    (!start || !span || start + span <= 10000);
}
function checked(data: any, project: string, plot: string | null, name: string): Row[] {
  const reject = () => new Error("分期数据与当前工程或地块不符，请重新读取。");
  if (data?.status !== "ok" || data.project_id !== project || data.target_plot_id !== plot ||
      data.example || data.read_only || typeof data.revision !== "string" || !/^[0-9a-f]{64}$/.test(data.revision) ||
      !Array.isArray(data.plots)) throw reject();
  const lock = data.target_plot;
  if (plot === null ? lock !== null :
    lock?.project_id !== project || String(lock.plot_id) !== plot || lock.name !== name) throw reject();
  const ids = new Set<string>();
  const rows = data.plots.map((p: any) => {
    const id = String(p?.plot_id ?? "").trim();
    if (!id || ids.has(id) || (typeof p.plot_id !== "string" && !Number.isSafeInteger(p.plot_id)) ||
        typeof p.name !== "string" || !p.name.trim() || (id === plot && p.name !== name) ||
        [p.phase,p.renewal_mode,p.funding_source,p.macro_role].some(v => v != null && typeof v !== "string") ||
        !valid(p)) throw reject();
    ids.add(id);
    return {plot_id:id, name:p.name, renewal_mode:p.renewal_mode ?? "", phase:p.phase ?? "",
      start_year:p.start_year, duration_years:p.duration_years, investment_wan:p.investment_wan,
      funding_source:p.funding_source ?? "", macro_role:p.macro_role ?? ""};
  });
  if (plot !== null && !ids.has(plot)) throw reject();
  return rows;
}
function scheduled(r: Row): r is Row & {start_year:number;duration_years:number} {
  return valid(r) && r.start_year !== null && r.duration_years !== null;
}

const CUPERTINO_FONT_FAMILY =
  '-apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif';

export function PhasingGanttView({ active, inspectorTarget, targetPlot }: {
  active: boolean;
  inspectorTarget?: HTMLElement | null;
  targetPlot: FusedPlot;
}) {
  const project = useStudioStore(store => store.activeProjectId);
  const plot = String(targetPlot.plot_id ?? "").trim() || null;
  const owner = useMemo(() => ({project, plot, name:targetPlot.name}), [project, plot, targetPlot.name]);
  const ownerRef = useRef<typeof owner | null>(null);
  const current = () => {
    const state = useStudioStore.getState();
    const lock = state.lockedTargetPlot;
    return ownerRef.current === owner && state.activeProjectId === project &&
      (!lock ? !plot : lock.project_id === project && String(lock.plot_id) === plot && lock.name === owner.name);
  };
  const [ledger, setLedger] = useState<{owner:typeof owner; revision:string; original:Row[]; rows:Row[]} | null>(null);
  const [inspectedPlotId, setInspectedPlotId] = useState<string>();
  const [savingPhasing, setSavingPhasing] = useState(false);
  const saving = useRef(false);
  const [feedback, note] = useState<{owner:typeof owner; message:string; ok?:boolean; sample?:string[]} | null>(null);
  const phasingFeedback = feedback?.owner === owner ? feedback.message : null;
  const sample = feedback?.owner === owner ? feedback.sample : null;
  const phasingFeedbackTone = feedback?.ok ? "success" : "error";
  const ganttChartRef = useRef<HTMLDivElement | null>(null);
  const costDonutChartRef = useRef<HTMLDivElement | null>(null);
  const ready = ledger?.owner === owner ? ledger : null;
  const phasingLedger = useMemo(() => ready?.rows ?? [], [ready]);
  const inspectedPlot = phasingLedger.find(row => row.plot_id === (inspectedPlotId ?? plot));

  useEffect(() => {
    let live = true;
    ownerRef.current = owner;
    setLedger(null);
    setInspectedPlotId(undefined);
    saving.current = false;
    setSavingPhasing(false);
    note(null);
    if (!project || !current()) {
      note({owner, message:"设计地块与当前工程不符，请刷新工程后重试。"});
      return () => { live = false; ownerRef.current = null; };
    }
    apiGet<any>("/api/v1/delivery/stage11/phasing?project_id=" + encodeURIComponent(project)).then(data => {
      if (!live || !current()) return;
      if (data?.project_id === project && data?.example && data?.read_only) {
        const sample = Array.isArray(data.plots) ? data.plots
          .filter((p:any) => typeof p?.name === "string" && typeof p.phase === "string")
          .map((p:any) => p.name + " · " + p.phase) : [];
        note({owner, sample, message:"只读示例，不计入实际投资。请切换到自己的工程填写台账。"});
        return;
      }
      const rows = checked(data, project, plot, owner.name);
      setLedger({owner, revision:data.revision, rows, original:rows});
    }).catch(() => {
      if (live && current()) note({owner, message:"无法核对分期数据。请刷新工程并检查设计地块，原台账未改动。"});
    });
    return () => { live = false; ownerRef.current = null; };
  }, [owner]);

  const planned = useMemo(() => phasingLedger.filter(scheduled), [phasingLedger]);
  const invalid = phasingLedger.some(row => !valid(row));
  const priced = phasingLedger.filter(r => r.investment_wan !== null && valid(r));
  const totalInvestmentWan = priced.length && priced.length === phasingLedger.length
    ? priced.reduce((sum,row) => sum + row.investment_wan!,0) : null;
  const nearTermInvestmentPct = totalInvestmentWan && priced.every(r => !r.investment_wan ||
    phaseOptions.some(key => r.phase.startsWith(key)))
    ? priced.filter(row => row.phase.startsWith("近期")).reduce((sum,row) => sum + row.investment_wan!,0)
      / totalInvestmentWan * 100 : null;
  const categoryBreakdown = useMemo(() => {
    if (!totalInvestmentWan) return null;
    const map = {retain:0, renovate:0, demolish:0};
    for (const r of phasingLedger) {
      if (!r.investment_wan) continue;
      const mode = r.renewal_mode.replace(/\s+/g,"");
      if (/^留(?:$|[（(])/.test(mode)) map.retain += r.investment_wan;
      else if (/^拆(?:$|[（(])/.test(mode)) map.demolish += r.investment_wan;
      else if (/^改(?:$|[（(])/.test(mode)) map.renovate += r.investment_wan;
      else return null;
    }
    return map;
  }, [phasingLedger, totalInvestmentWan]);

  // ============================================================================
  // ECharts 5 #1: Stage 11 Phasing Gantt Chart (Cupertino Palette + ResizeObserver)
  // ============================================================================
  useEffect(() => {
    if (!active || !planned.length || !ganttChartRef.current) return;
    const el = ganttChartRef.current;
    const chart = echarts.getInstanceByDom(el) || echarts.init(el);

    const start = planned.reduce((min, row) => Math.min(min, row.start_year), Infinity);
    const span = planned.reduce((max, row) => Math.max(max, row.start_year + row.duration_years), 0) - start;
    const yCategories = planned.map(r => field(r));
    const startOffsets = planned.map(r => r.start_year - start);
    const durations = planned.map(r => r.duration_years);

    const option: echarts.EChartsOption = {
      animationDuration: 420,
      animationEasing: "cubicOut",
      textStyle: {
        fontFamily: CUPERTINO_FONT_FAMILY,
      },
      tooltip: {
        trigger: "axis",
        axisPointer: {
          type: "shadow",
          shadowStyle: { color: "rgba(0, 113, 227, 0.05)" },
        },
        backgroundColor: "rgba(255, 255, 255, 0.94)",
        borderColor: "rgba(15, 23, 42, 0.09)",
        borderWidth: 1,
        borderRadius: 12,
        padding: [10, 14],
        textStyle: {
          color: "#1d1d1f",
          fontSize: 12,
          fontFamily: CUPERTINO_FONT_FAMILY,
        },
        renderMode: "richText",
        formatter: (params: any) => {
          const row = planned[params?.[0]?.dataIndex];
          if (!row) return "";
          const investment = row.investment_wan === null ? "待填" : money(row.investment_wan) + " 万元";
          return field(row) + "\n分类：" + (row.renewal_mode || "待填") + "\n" +
            row.start_year + " 年开始，工期 " + row.duration_years + " 年\n投资：" + investment;
        },
      },
      grid: {
        left: 12,
        right: 22,
        top: 14,
        bottom: 10,
        containLabel: true,
      },
      xAxis: {
        type: "value",
        min: 0,
        max: span,
        interval: Math.max(1, Math.ceil(span / 12)),
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: {
          color: "#6e6e73",
          fontSize: 11,
          fontFamily: CUPERTINO_FONT_FAMILY,
          formatter: (val: number) => `${start + val}`,
        },
        splitLine: {
          lineStyle: { color: "rgba(15, 23, 42, 0.06)", type: "dashed" },
        },
      },
      yAxis: {
        type: "category",
        inverse: true,
        data: yCategories,
        axisLine: { lineStyle: { color: "rgba(15, 23, 42, 0.08)" } },
        axisTick: { show: false },
        axisLabel: {
          color: "#1d1d1f",
          fontSize: 11.5,
          fontWeight: 600,
          fontFamily: CUPERTINO_FONT_FAMILY,
        },
      },
      series: [
        {
          name: "起始偏移",
          type: "bar",
          stack: "gantt",
          silent: true,
          itemStyle: {
            borderColor: "transparent",
            color: "transparent",
          },
          emphasis: {
            itemStyle: {
              borderColor: "transparent",
              color: "transparent",
            },
          },
          data: startOffsets,
        },
        {
          name: "建设周期",
          type: "bar",
          stack: "gantt",
          barWidth: 22,
          itemStyle: {
            borderRadius: 7,
            color: (params: any) => {
              const row = planned[params.dataIndex];
              if (!row) return "#0071E3";
              if (row.phase.includes("近期")) return "#0071E3";
              if (row.phase.includes("中期")) return "#248A3D";
              return row.phase.startsWith("远期") ? "#6E6E73" : "#aaa";
            },
          },
          label: {
            show: true,
            position: "inside",
            formatter: (params: any) => {
              const row = planned[params.dataIndex];
              return row?.investment_wan == null ? "" : money(row.investment_wan) + " 万";
            },
            color: "#ffffff",
            fontSize: 10.5,
            fontWeight: 700,
            fontFamily: CUPERTINO_FONT_FAMILY,
          },
          data: durations,
        },
      ],
    };

    chart.setOption(option, true);

    const handleResize = () => {
      if (!chart.isDisposed()) {
        chart.resize();
      }
    };
    const observer =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => handleResize())
        : null;
    observer?.observe(el);
    window.addEventListener("resize", handleResize);

    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", handleResize);
      if (!chart.isDisposed()) {
        chart.dispose();
      }
    };
  }, [active, planned]);

  // ============================================================================
  // ECharts 5 #2: Stage 11 Renewal Cost Structure Donut (ResizeObserver + Cleanup)
  // ============================================================================
  useEffect(() => {
    if (!active || !categoryBreakdown || !costDonutChartRef.current) return;
    const el = costDonutChartRef.current;
    const chart = echarts.getInstanceByDom(el) || echarts.init(el);

    const totalCat =
      categoryBreakdown.retain +
      categoryBreakdown.renovate +
      categoryBreakdown.demolish;
    const pctText = (val: number) =>
      totalCat > 0 ? `${((val / totalCat) * 100).toFixed(1)}%` : "待核实";

    const dataItems = [
      {
        name: `留·修缮 ${pctText(categoryBreakdown.retain)}`,
        value: categoryBreakdown.retain,
        itemStyle: { color: "#0071E3" },
      },
      {
        name: `改·活化 ${pctText(categoryBreakdown.renovate)}`,
        value: categoryBreakdown.renovate,
        itemStyle: { color: "#248A3D" },
      },
      {
        name: `拆·织补 ${pctText(categoryBreakdown.demolish)}`,
        value: categoryBreakdown.demolish,
        itemStyle: { color: "#6E6E73" },
      },
    ];

    const option: echarts.EChartsOption = {
      animationDuration: 420,
      textStyle: {
        fontFamily: CUPERTINO_FONT_FAMILY,
      },
      tooltip: {
        trigger: "item",
        backgroundColor: "rgba(255, 255, 255, 0.96)",
        borderColor: "rgba(15, 23, 42, 0.09)",
        borderWidth: 1,
        borderRadius: 12,
        padding: [8, 12],
        textStyle: {
          color: "#1d1d1f",
          fontSize: 12,
          fontFamily: CUPERTINO_FONT_FAMILY,
        },
        extraCssText:
          "box-shadow: 0 10px 24px rgba(15, 23, 42, 0.10);",
        formatter: (p: any) => {
          const val = Number(p.value || 0);
          return `<div style="font-weight:600;margin-bottom:3px;">${p.name}</div><div style="font-variant-numeric:tabular-nums;color:#515154;">投资额：<b style="color:#1d1d1f;">${val.toLocaleString()} 万元</b> (${p.percent}%)</div>`;
        },
      },
      legend: {
        bottom: 0,
        icon: "circle",
        itemWidth: 8,
        itemHeight: 8,
        itemGap: 10,
        textStyle: {
          color: "#515154",
          fontSize: 10.5,
          fontFamily: CUPERTINO_FONT_FAMILY,
        },
      },
      series: [
        {
          name: "分类投资",
          type: "pie",
          radius: ["50%", "74%"],
          center: ["50%", "40%"],
          avoidLabelOverlap: true,
          itemStyle: {
            borderRadius: 6,
            borderColor: "#ffffff",
            borderWidth: 2,
          },
          label: { show: false },
          labelLine: { show: false },
          data: dataItems,
        },
      ],
    };

    chart.setOption(option, true);

    const handleResize = () => {
      if (!chart.isDisposed()) {
        chart.resize();
      }
    };
    const observer =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => handleResize())
        : null;
    observer?.observe(el);
    window.addEventListener("resize", handleResize);

    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", handleResize);
      if (!chart.isDisposed()) {
        chart.dispose();
      }
    };
  }, [active, categoryBreakdown]);
  const edits = phasingLedger.flatMap((row,i) => {
    const changed = Object.entries(row).filter(([key,v]) => v !== ready?.original[i]?.[key as keyof Row]);
    return changed.length ? [{plot_id:row.plot_id, name:row.name, ...Object.fromEntries(changed)}] : [];
  });
  const handleSaveStage11Phasing = async () => {
    if (!ready || !current() || invalid || !edits.length || saving.current) return;
    saving.current = true;
    setSavingPhasing(true);
    note(null);
    try {
      const response = await apiPut<any>("/api/v1/delivery/stage11/phasing", {
        project_id:project, target_plot_id:plot, plots:edits, revision:ready.revision,
      });
      if (!current()) return;
      const rows = checked(response,project,plot,owner.name);
      if (response.revision === ready.revision || JSON.stringify(rows) !== JSON.stringify(phasingLedger))
        throw new Error("保存回执与当前修改不一致。");
      setLedger({owner, revision:response.revision, rows, original:rows});
      note({owner, message:"分期与投资台账已保存。", ok:true});
    } catch {
      if (current()) note({owner, message:"未能核实保存结果，已保留当前编辑。请核对工程、版本和权限。"});
    } finally {
      if (current()) { saving.current = false; setSavingPhasing(false); }
    }
  };
  const updateRow = (id: string, patch: Partial<Row>) => {
    if (saving.current || !current()) return;
    note(null);
    setLedger(prev => prev?.owner === owner ? {...prev,
      rows:prev.rows.map(row => row.plot_id === id ? {...row,...patch} : row)} : prev);
  };

  const phasingActions = (
    <AppleButton
      variant="prominent"
      onClick={handleSaveStage11Phasing}
      disabled={savingPhasing || invalid || !edits.length}
      className={inspectorTarget ? "w-full" : undefined}
    >
      {savingPhasing ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
      ) : (
        <Save className="h-3.5 w-3.5" />
      )}
      <span>保存分期台账</span>
    </AppleButton>
  );
  if (!active) return null;

  const phasingInspector = (
    <div className="space-y-3">
      {phasingLedger.length > 0 && <label className="block space-y-1 text-xs">
             <span>查看更新单元</span>
            <select
              value={inspectedPlot?.plot_id ?? ""}
              onChange={(event) => setInspectedPlotId(event.target.value)}
              className="apple-field w-full"
            >
              <option value="">选择地块，不改变设计锁定</option>
              {phasingLedger.map((row) => (
                <option key={row.plot_id} value={row.plot_id}>
                  {field(row)}
                </option>
              ))}
            </select>
          </label>}
      {inspectedPlot && <fieldset disabled={savingPhasing} className="space-y-3">
          <label className="block space-y-1 text-[11.5px] font-medium text-[var(--label-secondary)]">
            <span>建设分期</span>
            <select
              value={inspectedPlot.phase}
              onChange={event => updateRow(inspectedPlot.plot_id, {phase:event.target.value})}
              className="apple-field w-full"
            >
              {options(phaseOptions, inspectedPlot.phase)}
            </select>
          </label>
          <label className="block space-y-1 text-[11.5px] font-medium text-[var(--label-secondary)]">
            <span>投资额（万元）</span>
            <input
              type="number"
              min={0}
              step="any" value={inspectedPlot.investment_wan ?? ""}
              onChange={event => updateRow(inspectedPlot.plot_id, {investment_wan:numberOrNull(event.target.value)})}
              className="apple-field w-full ud-tabular tabular-nums"
            />
          </label>
          <label className="block space-y-1 text-[11.5px] font-medium text-[var(--label-secondary)]">
            <span>资金来源</span>
            <input
              type="text"
              value={inspectedPlot.funding_source}
              onChange={(event) =>
                updateRow(inspectedPlot.plot_id, { funding_source: event.target.value })
              }
              className="apple-field w-full"
            />
          </label>
      </fieldset>}
      {phasingActions}
    </div>
  );

  return (
    <>
      <DeliveryInspector target={inspectorTarget} title="资金与分期">
        {phasingInspector}
      </DeliveryInspector>
      <div className="space-y-4">
        {/* Top Funding & Investment Summary Strip */}
        <div className="grid grid-cols-1 gap-3 md:grid-cols-4 ud-tabular tabular-nums">
          <div className="apple-stat-tile">
            <div className="text-[11px] font-medium text-[var(--label-secondary)]">
              全周期总投资
            </div>
            <div className="mt-1 text-[18px] font-semibold text-[var(--accent)]">
              {totalInvestmentWan === null ? "待补" : money(totalInvestmentWan) + " 万元"}
            </div>
            <div className="mt-0.5 text-[11px] text-[var(--label-tertiary)]">
              {phasingLedger.length ? `已填有效投资额 ${priced.length}/${phasingLedger.length} 个单元` : "暂无单元"}
            </div>
          </div>
          <div className="apple-stat-tile">
            <div className="text-[11px] font-medium text-[var(--label-secondary)]">
              近期投资占比
            </div>
            <div className="mt-1 text-[18px] font-semibold text-[var(--label-primary)]">
              {nearTermInvestmentPct === null ? "暂无" : nearTermInvestmentPct.toFixed(1) + "%"}
            </div>
            <div className="mt-0.5 text-[11px] text-[var(--label-tertiary)]">
              近期投资额 / 全周期总投资
            </div>
          </div>
          <div className="apple-stat-tile">
            <div className="text-[11px] font-medium text-[var(--label-secondary)]">
              资金来源
            </div>
            <div className="mt-1 text-[14px] font-semibold text-[var(--label-primary)]">
              {phasingLedger.length ? `已填写 ${phasingLedger.filter(r => r.funding_source.trim()).length}/${phasingLedger.length} 个单元` : "暂无"}
            </div>
            <div className="mt-0.5 text-[11px] text-[var(--label-tertiary)]">
              未核算各资金渠道占比
            </div>
          </div>
          <div className="apple-stat-tile">
            <div className="text-[11px] font-medium text-[var(--label-secondary)]">
              已排工期
            </div>
            <div className="mt-1 text-[18px] font-semibold text-[var(--label-primary)]">
              {phasingLedger.length ? `${planned.length}/${phasingLedger.length} 个单元` : "暂无"}
            </div>
            <div className="mt-0.5 text-[11px] text-[var(--label-tertiary)]">
              只绘制有完整起始年份和工期的记录
            </div>
          </div>
        </div>

        {/* Dual ECharts + Editable Phasing Ledger */}
        <section className="apple-surface-group space-y-4 p-4">
          <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--separator)] pb-3">
            <div>
              <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
                分期实施与投资台账
              </h2>
              <p className="mt-0.5 text-[12px] text-[var(--label-secondary)]">
                {plot === null ? (ready ? "全项目" : "待核实范围") : "当前设计地块：" + targetPlot.name + " (" + plot + ")"} · 按地块保存修改。选择分期不代填年份、工期或投资额。
              </p>
            </div>
            {!inspectorTarget && phasingActions}
          </header>
          {ready && !phasingLedger.length && (
            <ActionableBlockerCard
              severity="warning"
              compact
              title="当前工程暂无可排期地块"
              message="分期实施与投资台账需要地块矢量数据，请先导入地块或手绘规划地块。"
              actions={[
                { kind: "import_layer", label: "导入地块图层", primary: true, params: { layer: "plots" } },
                { kind: "open_plot_drawer", label: "手绘规划地块" },
                { kind: "open_redline_drawer", label: "绘制红线" },
              ]}
            />
          )}
          {invalid && <p role="alert">请核对年份（1000–9999）、正整数工期和非负投资额。</p>}
          {sample && <aside className="apple-inset-group p-3 text-xs">
            <p>{phasingFeedback}</p>
            <ul>{sample.map((line,i) => <li key={i}>{line}</li>)}</ul>
          </aside>}
          {phasingFeedback && !sample && (
            <div
              role={phasingFeedbackTone === "error" ? "alert" : "status"}
              className="flex items-center gap-2 rounded-[10px] border px-3.5 py-2 text-[12px] font-medium"
              style={
                phasingFeedbackTone === "error"
                  ? {
                      background: "var(--status-err-tint)",
                      borderColor: "rgba(215, 0, 21, 0.22)",
                      color: "var(--status-err)",
                    }
                  : {
                      background: "var(--status-ok-tint)",
                      borderColor: "rgba(36, 138, 61, 0.22)",
                      color: "var(--status-ok)",
                    }
              }
            >
              {phasingFeedbackTone === "error" ? (
                <AlertCircle className="h-4 w-4 shrink-0" />
              ) : (
                <CheckCircle2 className="h-4 w-4 shrink-0" />
              )}
              <span>{phasingFeedback}</span>
            </div>
          )}

          {/* Dual ECharts Row */}
          <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-12">
            <div className="apple-inset-group p-3.5 lg:col-span-8">
              <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
                <span className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--label-primary)]">
                  <Calendar className="h-4 w-4 text-[var(--accent)]" />
                  <span>建设时序甘特图</span>
                </span>
                <span className="text-xs text-[var(--label-secondary)]">近期 · 中期 · 远期</span>
              </div>
              {planned.length ? <div ref={ganttChartRef} className="h-[228px] w-full" />
                : <p className="py-6 text-center text-xs">暂无完整建设时序。</p>}
            </div>

            <div className="apple-inset-group flex flex-col justify-between p-3.5 lg:col-span-4">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--label-primary)]">
                  <PieChart className="h-4 w-4 text-[var(--accent)]" />
                  <span>留 / 改 / 拆 投资结构</span>
                </span>
                <span className="font-mono text-[11px] font-semibold text-[var(--label-secondary)] ud-tabular">
                  {totalInvestmentWan === null ? "待补" : money(totalInvestmentWan) + " 万元"}
                </span>
              </div>
              {categoryBreakdown ? <div ref={costDonutChartRef} className="h-[228px] w-full" />
                : <p className="py-6 text-center text-xs">请补齐分类和投资额。总额为零时不计算占比。</p>}
            </div>
          </div>

          {/* Editable Phasing Table */}
          <div className="overflow-x-auto rounded-[12px] border border-[var(--separator-opaque)] bg-[var(--surface-primary)]">
            <table className="w-full border-collapse text-left text-[12px] ud-tabular tabular-nums">
              <thead>
                <tr className="border-b border-[var(--separator)] bg-[var(--surface-secondary)] text-[var(--label-secondary)]">
                  <th className="whitespace-nowrap p-2.5 font-medium">更新单元</th>
                  <th className="whitespace-nowrap p-2.5 font-medium">更新分类</th>
                  <th className="whitespace-nowrap p-2.5 font-medium">建设分期</th>
                  <th className="whitespace-nowrap p-2.5 font-medium">投资额（万元 / 占比）</th>
                  <th className="whitespace-nowrap p-2.5 font-medium">实施内容与资金渠道</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--separator)]">
                {phasingLedger.map((row) => {
                  const sharePct = totalInvestmentWan && row.investment_wan !== null
                    ? row.investment_wan / totalInvestmentWan * 100 : null;
                  return (
                    <tr
                      key={row.plot_id}
                      onClick={() => setInspectedPlotId(row.plot_id)}
                      className="transition-colors hover:bg-[var(--surface-secondary)]/60"
                    >
                      <td className="p-2.5 font-medium text-[var(--label-primary)]">
                        <div>{row.name}</div>
                        <div className="font-mono text-[10.5px] text-[var(--label-tertiary)]">
                          {row.plot_id}
                        </div>
                      </td>
                      <td className="whitespace-nowrap p-2">
                        <select
                          disabled={savingPhasing} value={row.renewal_mode}
                          aria-label={field(row) + " 更新分类"}
                          onChange={event => updateRow(row.plot_id, {renewal_mode:event.target.value})}
                          className="apple-field min-w-[132px] py-1.5 text-[12px]">
                          {options(categories, row.renewal_mode)}
                        </select>
                      </td>
                      <td className="whitespace-nowrap p-2">
                        <div className="flex flex-col gap-1">
                          <select
                            disabled={savingPhasing} value={row.phase} aria-label={field(row) + " 建设分期"}
                            onChange={event => updateRow(row.plot_id, {phase:event.target.value})}
                            className="apple-field min-w-[144px] py-1.5 text-[12px]">
                            {options(phaseOptions, row.phase)}
                          </select>
                          <div className="flex gap-1 text-xs">
                            <input type="number" min={1000} max={9999} placeholder="起始年"
                              disabled={savingPhasing} aria-label={field(row) + " 开始年份"}
                              value={row.start_year ?? ""} className="apple-field w-[88px]"
                              onChange={event => updateRow(row.plot_id,{start_year:numberOrNull(event.target.value)})} />
                            <input type="number" min={1} placeholder="年数"
                              disabled={savingPhasing} aria-label={field(row) + " 工期（年）"}
                              value={row.duration_years ?? ""} className="apple-field w-[72px]"
                              onChange={event => updateRow(row.plot_id,{duration_years:numberOrNull(event.target.value)})} />
                          </div>
                        </div>
                      </td>
                      <td className="p-2">
                        <div className="flex items-center gap-2">
                          <input
                            type="number"
                            disabled={savingPhasing} value={row.investment_wan ?? ""} min={0} step="any"
                            aria-label={field(row) + " 投资额（万元）"}
                            onChange={event => updateRow(row.plot_id,{investment_wan:numberOrNull(event.target.value)})}
                            className="apple-field w-[96px] py-1.5 text-right font-mono font-semibold"
                          />
                          <span className="min-w-[44px] font-mono text-[11px] text-[var(--label-secondary)]">
                            {sharePct === null ? "—" : sharePct.toFixed(1) + "%"}
                          </span>
                        </div>
                      </td>
                      <td className="min-w-[260px] p-2">
                        <input
                          type="text"
                          disabled={savingPhasing} value={row.macro_role} placeholder="实施内容"
                          aria-label={field(row) + " 核心实施工程内容"}
                          onChange={event => updateRow(row.plot_id,{macro_role:event.target.value})}
                          className="apple-field w-full py-1.5"
                        />
                        <input type="text" disabled={savingPhasing} value={row.funding_source}
                          placeholder="资金来源" aria-label={field(row) + " 资金来源"} className="apple-field mt-1 w-full"
                          onChange={event => updateRow(row.plot_id,{funding_source:event.target.value})} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </>
  );
}
