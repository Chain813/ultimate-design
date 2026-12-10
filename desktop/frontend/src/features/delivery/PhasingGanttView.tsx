import { useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, Calendar, CheckCircle2, Loader2, PieChart, Save } from "lucide-react";
import { AppleButton } from "../../components/ui";
import { apiGet, apiPut } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import type { FusedPlot } from "../../types/api";
import { DeliveryInspector } from "./DeliveryInspector";
import * as echarts from "echarts";

interface PhasingLedgerRow {
  plot_id: string;
  plot_name: string;
  category: "留 (保护修缮)" | "改 (功能活化)" | "拆 (织补腾退)";
  phase: "近期示范 (1-2年)" | "中期推广 (3-5年)" | "远期巩固 (5-10年)";
  startYear: number;
  durationYears: number;
  investmentWan: number;
  fundingSource: string;
  keyAction: string;
}

const CUPERTINO_FONT_FAMILY =
  '-apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif';
function normalizeCategory(raw: string): PhasingLedgerRow["category"] {
  if (raw.includes("留")) return "留 (保护修缮)";
  if (raw.includes("拆")) return "拆 (织补腾退)";
  return "改 (功能活化)";
}

function normalizePhase(raw: string): PhasingLedgerRow["phase"] {
  if (raw.includes("近期")) return "近期示范 (1-2年)";
  if (raw.includes("远期")) return "远期巩固 (5-10年)";
  return "中期推广 (3-5年)";
}


export function PhasingGanttView({ active, inspectorTarget, targetPlot }: {
  active: boolean;
  inspectorTarget?: HTMLElement | null;
  targetPlot: FusedPlot;
}) {
  const activeProjectId = useStudioStore((store) => store.activeProjectId);
  const [phasingLedger, setPhasingLedger] = useState<PhasingLedgerRow[]>([
    {
      plot_id: targetPlot.plot_id || "CC-CORE-01",
      plot_name: targetPlot.name || "人民大街历史风貌核心更新单元",
      category: "留 (保护修缮)",
      phase: "近期示范 (1-2年)",
      startYear: 2026,
      durationYears: 2,
      investmentWan: 18500,
      fundingSource: "中央城市更新专项补助 + 市级文保基金 + 社会资本",
      keyAction: "一类历史红砖建筑立面原真修缮、架空管网100%入地与首开区口袋公园建设",
    },
    {
      plot_id: "CC-CORE-02",
      plot_name: "历史街区北翼文创合院共生单元",
      category: "改 (功能活化)",
      phase: "近期示范 (1-2年)",
      startYear: 2026,
      durationYears: 2,
      investmentWan: 14200,
      fundingSource: "政策性开发金融工具 + 实施主体自筹",
      keyAction: "既有工业与老旧公房内部结构加固，植入寒地暖廊书吧、非遗工坊与嵌入式养老驿站",
    },
    {
      plot_id: "CC-CORE-03",
      plot_name: "次干道轨交接驳混合TOD更新单元",
      category: "拆 (织补腾退)",
      phase: "中期推广 (3-5年)",
      startYear: 2027,
      durationYears: 3,
      investmentWan: 32600,
      fundingSource: "容积率转移奖励商业收益 + 专项债配套",
      keyAction: "拆除零星危旧违建与低效仓储，承接 0.23 容积率转移增量并配建 680 泊位地下智慧车库",
    },
    {
      plot_id: "CC-CORE-04",
      plot_name: "全龄友好完整居住社区提升单元",
      category: "改 (功能活化)",
      phase: "中期推广 (3-5年)",
      startYear: 2028,
      durationYears: 2,
      investmentWan: 11800,
      fundingSource: "老旧小区改造专项资金 + 居民共筹",
      keyAction: "既有住宅加装无障碍适老电梯、外墙保温节能改造与南向向阳社区活动中心配建",
    },
    {
      plot_id: "CC-CORE-05",
      plot_name: "蓝绿海绵慢行环线与远期弹性留白区",
      category: "留 (保护修缮)",
      phase: "远期巩固 (5-10年)",
      startYear: 2030,
      durationYears: 4,
      investmentWan: 16400,
      fundingSource: "片区商业运营长效修缮基金反哺",
      keyAction: "全区 6.8km 慢行林荫道闭环贯通、智慧街区数字孪生运维与长效社区共治运营",
    },
  ]);
  const [inspectedPlotId, setInspectedPlotId] = useState<string>();
  const inspectedPlot = phasingLedger.find((row) => row.plot_id === inspectedPlotId) ?? phasingLedger[0];
  const [savingPhasing, setSavingPhasing] = useState(false);
  const [phasingFeedback, setPhasingFeedback] = useState<string | null>(null);
  const [phasingFeedbackTone, setPhasingFeedbackTone] = useState<"success" | "error">("success");
  const ganttChartRef = useRef<HTMLDivElement | null>(null);
  const costDonutChartRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const demo = activeProjectId === "changchun_default";
    let current = true;
    setPhasingLedger([]);
    setInspectedPlotId(undefined);
    setPhasingFeedback(null);
    apiGet<any>("/api/v1/delivery/stage11/phasing")
      .then((res) => {
        if (!current) return;
        const list = Array.isArray(res?.ledger)
          ? res.ledger
          : Array.isArray(res?.items)
          ? res.items
          : Array.isArray(res?.plots)
          ? res.plots
          : [];
        if (list.length > 0) {
          setPhasingLedger(
            list.map((r: any, idx: number) => {
              const phaseNorm = normalizePhase(
                String(r.phase || "近期示范 (1-2年)")
              );
              const defaultStart = phaseNorm.includes("近期")
                ? 2026
                : phaseNorm.includes("中期")
                ? 2028
                : 2030;
              const defaultDuration = phaseNorm.includes("近期")
                ? 2
                : phaseNorm.includes("中期")
                ? 3
                : 4;
              const invWan =
                r.investment_wan ??
                r.investmentWan ??
                (r.investment_yi_cny
                  ? Math.round(Number(r.investment_yi_cny) * 10000)
                  : (demo ? 15000 : 0));
              return {
                plot_id: String(r.plot_id || `CC-CORE-0${idx + 1}`),
                plot_name: String(
                  r.plot_name || r.name || `更新单元 #${idx + 1}`
                ),
                category: normalizeCategory(
                  String(r.category || r.renewal_mode || "改 (功能活化)")
                ),
                phase: phaseNorm,
                startYear: Number(r.start_year || r.startYear || defaultStart),
                durationYears: Number(
                  r.duration_years || r.durationYears || defaultDuration
                ),
                investmentWan: Number.isFinite(Number(invWan)) ? Number(invWan) : 0,
                fundingSource: String(
                  r.funding_source ||
                    r.fundingSource ||
                    (demo ? "专项债 40% + 社会资本 45% + 更新基金 15%" : "")
                ),
                keyAction: String(
                  r.key_action ||
                    r.keyAction ||
                    r.macro_role ||
                    (demo ? "空间微更新与公服配建" : "")
                ),
              };
            })
          );
        }
      })
      .catch(() => {});
    return () => { current = false; };
  }, [activeProjectId]);

  const totalInvestmentWan = useMemo(() => {
    return phasingLedger.reduce(
      (sum, r) => sum + (Number(r.investmentWan) || 0),
      0
    );
  }, [phasingLedger]);

  const nearTermInvestmentPct = useMemo(() => {
    if (totalInvestmentWan <= 0) return 35.0;
    const nearSum = phasingLedger
      .filter((r) => r.phase.includes("近期"))
      .reduce((sum, r) => sum + (Number(r.investmentWan) || 0), 0);
    return (nearSum / totalInvestmentWan) * 100;
  }, [phasingLedger, totalInvestmentWan]);

  const categoryBreakdown = useMemo(() => {
    const map = {
      retain: 0,
      renovate: 0,
      demolish: 0,
    };
    phasingLedger.forEach((r) => {
      const val = Number(r.investmentWan) || 0;
      if (r.category.startsWith("留")) map.retain += val;
      else if (r.category.startsWith("拆")) map.demolish += val;
      else map.renovate += val;
    });
    return map;
  }, [phasingLedger]);

  // ============================================================================
  // ECharts 5 #1: Stage 11 Phasing Gantt Chart (Cupertino Palette + ResizeObserver)
  // ============================================================================
  useEffect(() => {
    if (!active || !ganttChartRef.current) return;
    const el = ganttChartRef.current;
    const chart = echarts.getInstanceByDom(el) || echarts.init(el);

    const yCategories = phasingLedger.map((r) => {
      const shortName =
        r.plot_name.length > 13
          ? `${r.plot_name.slice(0, 12)}…`
          : r.plot_name;
      return `${shortName} · ${r.category.slice(0, 1)}`;
    });
    const startOffsets = phasingLedger.map((r) =>
      Math.max(0, Math.min(9, (r.startYear || 2026) - 2026))
    );
    const durations = phasingLedger.map((r) =>
      Math.max(1, Math.min(10, r.durationYears || 2))
    );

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
        extraCssText:
          "backdrop-filter: saturate(180%) blur(16px); -webkit-backdrop-filter: saturate(180%) blur(16px); box-shadow: 0 12px 32px rgba(15, 23, 42, 0.10), 0 2px 6px rgba(15, 23, 42, 0.04);",
        formatter: (params: any) => {
          const idx = params?.[0]?.dataIndex ?? 0;
          const row = phasingLedger[idx];
          if (!row) return "";
          return `
            <div style="font-weight:700;color:#1d1d1f;margin-bottom:6px;font-size:12.5px;">${row.plot_name}</div>
            <div style="display:flex;justify-content:space-between;gap:16px;color:#515154;margin-bottom:2px;">
              <span>施策分类</span><b style="color:#0071e3;">${row.category}</b>
            </div>
            <div style="display:flex;justify-content:space-between;gap:16px;color:#515154;margin-bottom:2px;font-variant-numeric:tabular-nums;">
              <span>建设周期</span><b style="color:#1d1d1f;">${row.startYear}–${
            row.startYear + row.durationYears
          }年 (${row.durationYears}年)</b>
            </div>
            <div style="display:flex;justify-content:space-between;gap:16px;color:#515154;font-variant-numeric:tabular-nums;">
              <span>投资估算</span><b style="color:#10b981;">${row.investmentWan.toLocaleString()} 万元</b>
            </div>
          `;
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
        max: 10,
        interval: 1,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: {
          color: "#6e6e73",
          fontSize: 11,
          fontFamily: CUPERTINO_FONT_FAMILY,
          formatter: (val: number) => `${2026 + val}`,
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
              const row = phasingLedger[params.dataIndex];
              if (!row) return "#0071E3";
              if (row.phase.includes("近期")) return "#0071E3";
              if (row.phase.includes("中期")) return "#248A3D";
              return "#6E6E73";
            },
          },
          label: {
            show: true,
            position: "inside",
            formatter: (params: any) => {
              const row = phasingLedger[params.dataIndex];
              return row
                ? `${row.investmentWan.toLocaleString()} 万`
                : "";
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
  }, [active, phasingLedger]);

  // ============================================================================
  // ECharts 5 #2: Stage 11 Renewal Cost Structure Donut (ResizeObserver + Cleanup)
  // ============================================================================
  useEffect(() => {
    if (!active || !costDonutChartRef.current) return;
    const el = costDonutChartRef.current;
    const chart = echarts.getInstanceByDom(el) || echarts.init(el);

    const totalCat =
      categoryBreakdown.retain +
      categoryBreakdown.renovate +
      categoryBreakdown.demolish;
    const pctText = (val: number) =>
      totalCat > 0 ? `${((val / totalCat) * 100).toFixed(1)}%` : "0.0%";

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
  const handleSaveStage11Phasing = async () => {
    setSavingPhasing(true);
    setPhasingFeedback(null);
    try {
      await apiPut("/api/v1/delivery/stage11/phasing", {
        project_id: activeProjectId,
        target_plot_id: targetPlot.plot_id,
        ledger: phasingLedger,
        plots: phasingLedger.map((r) => ({
          plot_id: r.plot_id,
          name: r.plot_name,
          renewal_mode: r.category,
          phase: r.phase,
          start_year: r.startYear,
          duration_years: r.durationYears,
          investment_wan: r.investmentWan,
          investment_yi_cny: Number((r.investmentWan / 10000).toFixed(2)),
          funding_source: r.fundingSource,
          macro_role: r.keyAction,
        })),
      });
      setPhasingFeedbackTone("success");
      setPhasingFeedback("分期与投资台账已保存。");
    } catch (err: any) {
      setPhasingFeedbackTone("error");
      setPhasingFeedback(`保存失败：${err?.message || String(err)}`);
    } finally {
      setSavingPhasing(false);
    }
  };
  const updateRow = (plotId: string, updates: Partial<PhasingLedgerRow>) => {
    setPhasingLedger((rows) => rows.map((row) => row.plot_id === plotId ? { ...row, ...updates } : row));
  };
  const changePhase = (plotId: string, phase: PhasingLedgerRow["phase"]) => {
    const startYear = phase.includes("近期") ? 2026 : phase.includes("中期") ? 2028 : 2030;
    const durationYears = phase.includes("近期") ? 2 : phase.includes("中期") ? 3 : 4;
    updateRow(plotId, { phase, startYear, durationYears });
  };
  const phaseOptions = [
    "近期示范 (1-2年)", "中期推广 (3-5年)", "远期巩固 (5-10年)",
  ] as const;

  const phasingActions = (
    <AppleButton
      variant="prominent"
      onClick={handleSaveStage11Phasing}
      disabled={savingPhasing}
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
      {inspectedPlot && (
        <>
          <label className="block space-y-1 text-[11.5px] font-medium text-[var(--label-secondary)]">
            <span>更新单元</span>
            <select
              value={inspectedPlot.plot_id}
              onChange={(event) => setInspectedPlotId(event.target.value)}
              className="apple-field w-full"
            >
              {phasingLedger.map((row) => (
                <option key={row.plot_id} value={row.plot_id}>
                  {row.plot_name}
                </option>
              ))}
            </select>
          </label>
          <label className="block space-y-1 text-[11.5px] font-medium text-[var(--label-secondary)]">
            <span>建设分期</span>
            <select
              value={inspectedPlot.phase}
              onChange={(event) =>
                changePhase(inspectedPlot.plot_id, normalizePhase(event.target.value))
              }
              className="apple-field w-full"
            >
              {phaseOptions.map((phase) => (
                <option key={phase}>{phase}</option>
              ))}
            </select>
          </label>
          <label className="block space-y-1 text-[11.5px] font-medium text-[var(--label-secondary)]">
            <span>投资额（万元）</span>
            <input
              type="number"
              min={0}
              value={inspectedPlot.investmentWan}
              onChange={(event) =>
                updateRow(inspectedPlot.plot_id, {
                  investmentWan: Math.max(0, Number(event.target.value) || 0),
                })
              }
              className="apple-field w-full ud-tabular tabular-nums"
            />
          </label>
          <label className="block space-y-1 text-[11.5px] font-medium text-[var(--label-secondary)]">
            <span>资金来源</span>
            <input
              type="text"
              value={inspectedPlot.fundingSource}
              onChange={(event) =>
                updateRow(inspectedPlot.plot_id, { fundingSource: event.target.value })
              }
              className="apple-field w-full"
            />
          </label>
        </>
      )}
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
              {(totalInvestmentWan / 10000).toFixed(2)} 亿元
            </div>
            <div className="mt-0.5 text-[11px] text-[var(--label-tertiary)]">
              合计 {totalInvestmentWan.toLocaleString()} 万元
            </div>
          </div>
          <div className="apple-stat-tile">
            <div className="text-[11px] font-medium text-[var(--label-secondary)]">
              近期示范期占比
            </div>
            <div className="mt-1 text-[18px] font-semibold text-[var(--label-primary)]">
              {nearTermInvestmentPct.toFixed(1)}%
            </div>
            <div className="mt-0.5 text-[11px] text-[var(--label-tertiary)]">
              优先启动历史主街与养老公服
            </div>
          </div>
          <div className="apple-stat-tile">
            <div className="text-[11px] font-medium text-[var(--label-secondary)]">
              资金筹措结构
            </div>
            <div className="mt-1 text-[14px] font-semibold text-[var(--label-primary)]">
              财政 25% · 专项债 35% · 社会 40%
            </div>
            <div className="mt-0.5 text-[11px] text-[var(--label-tertiary)]">
              商业现金流覆盖专项债本息
            </div>
          </div>
          <div className="apple-stat-tile">
            <div className="text-[11px] font-medium text-[var(--label-secondary)]">
              财务平衡周期
            </div>
            <div className="mt-1 text-[18px] font-semibold text-[var(--label-primary)]">
              8.4 年
            </div>
            <div className="mt-0.5 text-[11px] text-[var(--label-tertiary)]">
              预估 IRR ≈ 7.85%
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
                按「留、改、拆」分类安排十年建设时序与资金来源，调整数值后图表实时联动。
              </p>
            </div>
            {!inspectorTarget && phasingActions}
          </header>

          {phasingFeedback && (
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
                  <span>2026–2036 建设时序甘特图</span>
                </span>
                <div className="flex items-center gap-3 text-[11px] font-medium text-[var(--label-secondary)]">
                  <span className="flex items-center gap-1.5">
                    <span className="h-2.5 w-2.5 rounded-xs bg-[#0071E3]" />
                    近期 (1–2年)
                  </span>
                  <span className="flex items-center gap-1.5">
                    <span className="h-2.5 w-2.5 rounded-xs bg-[#248A3D]" />
                    中期 (3–5年)
                  </span>
                  <span className="flex items-center gap-1.5">
                    <span className="h-2.5 w-2.5 rounded-xs bg-[#6E6E73]" />
                    远期 (5–10年)
                  </span>
                </div>
              </div>
              <div ref={ganttChartRef} className="h-[228px] w-full" />
            </div>

            <div className="apple-inset-group flex flex-col justify-between p-3.5 lg:col-span-4">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--label-primary)]">
                  <PieChart className="h-4 w-4 text-[var(--accent)]" />
                  <span>留 / 改 / 拆 投资结构</span>
                </span>
                <span className="font-mono text-[11px] font-semibold text-[var(--label-secondary)] ud-tabular">
                  {(totalInvestmentWan / 10000).toFixed(2)} 亿元
                </span>
              </div>
              <div ref={costDonutChartRef} className="h-[228px] w-full" />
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
                  const sharePct =
                    totalInvestmentWan > 0
                      ? (row.investmentWan / totalInvestmentWan) * 100
                      : 0;
                  return (
                    <tr
                      key={row.plot_id}
                      onClick={() => setInspectedPlotId(row.plot_id)}
                      className="transition-colors hover:bg-[var(--surface-secondary)]/60"
                    >
                      <td className="p-2.5 font-medium text-[var(--label-primary)]">
                        <div>{row.plot_name}</div>
                        <div className="font-mono text-[10.5px] text-[var(--label-tertiary)]">
                          {row.plot_id}
                        </div>
                      </td>
                      <td className="whitespace-nowrap p-2">
                        <select
                          value={row.category}
                          aria-label={`${row.plot_name} 更新分类`}
                          onChange={(event) =>
                            updateRow(row.plot_id, {
                              category: normalizeCategory(event.target.value),
                            })
                          }
                          className="apple-field min-w-[132px] py-1.5 text-[12px] font-medium"
                        >
                          <option value="留 (保护修缮)">留 (保护修缮)</option>
                          <option value="改 (功能活化)">改 (功能活化)</option>
                          <option value="拆 (织补腾退)">拆 (织补腾退)</option>
                        </select>
                      </td>
                      <td className="whitespace-nowrap p-2">
                        <div className="flex flex-col gap-1">
                          <select
                            value={row.phase}
                            aria-label={`${row.plot_name} 建设分期`}
                            onChange={(event) =>
                              changePhase(
                                row.plot_id,
                                normalizePhase(event.target.value)
                              )
                            }
                            className="apple-field min-w-[144px] py-1.5 text-[12px]"
                          >
                            {phaseOptions.map((phase) => (
                              <option key={phase}>{phase}</option>
                            ))}
                          </select>
                          <span className="px-1 font-mono text-[10.5px] text-[var(--label-tertiary)]">
                            {row.startYear}–{row.startYear + row.durationYears}年 (
                            {row.durationYears}年期)
                          </span>
                        </div>
                      </td>
                      <td className="p-2">
                        <div className="flex items-center gap-2">
                          <input
                            type="number"
                            value={row.investmentWan}
                            min={0}
                            aria-label={`${row.plot_name} 投资额（万元）`}
                            onChange={(event) =>
                              updateRow(row.plot_id, {
                                investmentWan: Math.max(
                                  0,
                                  Number(event.target.value) || 0
                                ),
                              })
                            }
                            className="apple-field w-[96px] py-1.5 text-right font-mono font-semibold"
                          />
                          <span className="min-w-[44px] font-mono text-[11px] text-[var(--label-secondary)]">
                            {sharePct.toFixed(1)}%
                          </span>
                        </div>
                      </td>
                      <td className="min-w-[260px] p-2">
                        <input
                          type="text"
                          value={row.keyAction}
                          aria-label={`${row.plot_name} 核心实施工程内容`}
                          onChange={(event) =>
                            updateRow(row.plot_id, { keyAction: event.target.value })
                          }
                          className="apple-field w-full py-1.5"
                        />
                        <div className="mt-0.5 truncate px-1 text-[10.5px] text-[var(--label-tertiary)]">
                          资金渠道：{row.fundingSource}
                        </div>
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
