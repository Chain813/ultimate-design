import { useEffect,useMemo,useRef,useState } from "react";
import { apiGet,apiPut,streamSSE } from "../../services/apiClient";
import {
applySseTextEvent,
useActiveStreams,
useTargetPlot,
type StudioFeatureProps,
} from "../studioFeature";
import { useStudioStore } from "../../store/useStudioStore";
import * as echarts from "echarts";

export function useMasterplanStudio({ tab, inspectorTarget, stageTarget }: StudioFeatureProps) {
  const { activeProjectId, navigateToStage, settingsOpen } = useStudioStore();
  const targetPlot = useTargetPlot();
  const { trackStream, releaseStream } = useActiveStreams();
  const [stage10Redlines, setStage10Redlines] = useState({ far_cap: 2.2, green_ratio_min_pct: 25 });

  const [structureStreaming, setStructureStreaming] = useState(false);
  const [spatialStructureTitle, setSpatialStructureTitle] = useState(
    "“一轴两带、四核多节点”寒地历史街区有机更新空间格局"
  );
  const [spatialStructureNarrative, setSpatialStructureNarrative] = useState(
    "1. 【一条历史文脉与现代活力主轴】沿核心历史大道构建集文化遗产展示、慢行林荫道与全季商业走廊于一体的城市中轴线；\n2. 【两条蓝绿海绵与社区生活慢行带】串联东西向滨水绿带与内街生活漫步道，打通空间句法高穿行度微循环；\n3. 【四大复合功能核心】文博非遗展示核、青年数字创客核、全龄社区公服核、轨交TOD商业活力核；\n4. 【视线通廊与天际线控制】形成“近街低矮坡屋顶（≤18m）—中景退台过渡（24m）—远景标志节点（36m）”的三级天际线韵律。"
  );

  // Landuse Sandbox sliders (%)
  const [commercialPct, setCommercialPct] = useState(28);
  const [residentialPct, setResidentialPct] = useState(34);
  const [greenPct, setGreenPct] = useState(22);
  const [publicServicePct, setPublicServicePct] = useState(11);
  const [heritageMixPct, setHeritageMixPct] = useState(5);
  const [sandboxFar, setSandboxFar] = useState(2.15);
  const [sandboxSyncing, setSandboxSyncing] = useState(false);
  const [sandboxFeedback, setSandboxFeedback] = useState<string | null>(null);

  const landuseChartRef = useRef<HTMLDivElement | null>(null);
  const landuseInstanceRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    apiGet<{ spatial_structure?: string }>("/api/v1/strategy/stage08/state")
      .then((state) => {
        if (state?.spatial_structure?.trim()) setSpatialStructureNarrative(state.spatial_structure);
      })
      .catch(() => {});

    // Stage 08 persisted landuse sandbox sliders & statutory thresholds
    apiGet<any>("/api/v1/strategy/stage08/landuse-sandbox")
      .then((res) => {
        if (!res || typeof res !== "object") return;
        const sl = res.sliders || res;
        if (typeof sl.commercial === "number") setCommercialPct(sl.commercial);
        if (typeof sl.residential === "number") setResidentialPct(sl.residential);
        if (typeof sl.green_open === "number") setGreenPct(sl.green_open);
        if (typeof sl.public_facility === "number") setPublicServicePct(sl.public_facility);
        if (typeof sl.cultural_heritage === "number") setHeritageMixPct(sl.cultural_heritage);
        if (typeof res.target_far === "number" && res.target_far > 0) {
          setSandboxFar(res.target_far);
        }
        if (typeof res.statutory_far_max === "number" && res.statutory_far_max > 0) {
          setStage10Redlines((prev) => ({ ...prev, far_cap: res.statutory_far_max }));
        }
      })
      .catch(() => {});

    // Stage 10 profile & before-after
    apiGet<any>("/api/v1/aigc/stage10/profile")
      .then((res) => {
        if (res?.redlines && typeof res.redlines === "object") {
          setStage10Redlines((prev) => ({ ...prev, ...res.redlines }));
        }
      })
      .catch(() => {});
  }, [activeProjectId, targetPlot.name, targetPlot.far, settingsOpen]);

  useEffect(() => {
    if (tab !== "landuse" && landuseInstanceRef.current) {
      landuseInstanceRef.current.dispose();
      landuseInstanceRef.current = null;
    }
  }, [tab]);

  useEffect(
    () => () => {
      landuseInstanceRef.current?.dispose();
      landuseInstanceRef.current = null;
    },
    []
  );

  const normalizedLanduse = useMemo(() => {
    const rawTotal = commercialPct + residentialPct + greenPct + publicServicePct + heritageMixPct;
    const safeTotal = rawTotal > 0 ? rawTotal : 100;
    const factor = 100 / safeTotal;
    const comm = Number((commercialPct * factor).toFixed(1));
    const resi = Number((residentialPct * factor).toFixed(1));
    const grn = Number((greenPct * factor).toFixed(1));
    const pub = Number((publicServicePct * factor).toFixed(1));
    const her = Number((100 - comm - resi - grn - pub).toFixed(1));

    const siteAreaM2 = targetPlot.area_m2 || 148500;
    const baselineFar = targetPlot.far ?? 1.92;
    const baselineGfaM2 = Math.round(siteAreaM2 * baselineFar);
    const totalGfaM2 = Math.round(siteAreaM2 * sandboxFar);
    const gfaDeltaWan = (totalGfaM2 - baselineGfaM2) / 10000;
    const statutoryFarLimit = Number(stage10Redlines.far_cap || targetPlot.far_max || 2.5);
    const statutoryGreenFloor = Number(stage10Redlines.green_ratio_min_pct || 20);
    const greenCompliant = grn >= statutoryGreenFloor;
    const farCompliant = sandboxFar <= statutoryFarLimit;
    const pubCompliant = pub >= 8;

    let equilibriumTone: "emerald" | "amber" | "crimson" = "emerald";
    let equilibriumText = `控规容量指标合规（FAR ≤ ${statutoryFarLimit.toFixed(2)} · 绿地与公服满足底线）`;
    if (!greenCompliant) {
      equilibriumTone = "crimson";
      equilibriumText = `绿地率低于 ${statutoryGreenFloor}% 控规底线 · 建议上调开敞绿地`;
    } else if (!farCompliant) {
      equilibriumTone = "amber";
      equilibriumText = `FAR 超出控规上限 ${statutoryFarLimit.toFixed(2)} · 建议适度降容`;
    } else if (!pubCompliant) {
      equilibriumTone = "amber";
      equilibriumText = "社区公服低于 8% 建议线 · 需补齐养老托育配建";
    } else if (sandboxFar < Math.min(1.2, statutoryFarLimit * 0.7)) {
      equilibriumTone = "amber";
      equilibriumText = "开发容量偏低 · 建议结合片区更新需求复核容积率";
    }

    return {
      comm,
      resi,
      grn,
      pub,
      her: Math.max(0, her),
      siteAreaM2,
      baselineFar,
      baselineGfaM2,
      totalGfaM2,
      gfaDeltaWan,
      commGfa: Math.round(totalGfaM2 * (comm / 100)),
      resiGfa: Math.round(totalGfaM2 * (resi / 100)),
      pubGfa: Math.round(totalGfaM2 * (pub / 100)),
      herGfa: Math.round(totalGfaM2 * (Math.max(0, her) / 100)),
      greenAreaM2: Math.round(siteAreaM2 * (grn / 100)),
      estimatedResidents: Math.round((totalGfaM2 * (resi / 100)) / 35),
      estimatedJobs: Math.round((totalGfaM2 * ((comm + her) / 100)) / 22),
      greenCompliant,
      farCompliant,
      pubCompliant,
      equilibriumTone,
      equilibriumText,
    };
  }, [
    commercialPct,
    residentialPct,
    greenPct,
    publicServicePct,
    heritageMixPct,
    sandboxFar,
    stage10Redlines.far_cap,
    stage10Redlines.green_ratio_min_pct,
    targetPlot.area_m2,
    targetPlot.far,
    targetPlot.far_max,
  ]);

  useEffect(() => {
    const el = landuseChartRef.current;
    if (tab !== "landuse" || !el) return;
    const existing = echarts.getInstanceByDom(el);
    const chart = existing || echarts.init(el);
    landuseInstanceRef.current = chart;

    const option: echarts.EChartsOption = {
      animation: true,
      animationDuration: 620,
      animationDurationUpdate: 460,
      animationEasing: "cubicOut",
      animationEasingUpdate: "cubicOut",
      title: {
        text: `${(normalizedLanduse.totalGfaM2 / 10000).toFixed(2)}`,
        subtext: "万㎡ 计容总建面",
        left: "center",
        top: "35%",
        textStyle: {
          fontSize: 16,
          fontWeight: 700,
          color: "#1d1d1f",
        },
        subtextStyle: {
          fontSize: 10,
          color: "#6e6e73",
          fontWeight: 600,
        },
      },
      tooltip: {
        trigger: "item",
        formatter: "{b}: {c}% ({d}%)",
        backgroundColor: "rgba(255,255,255,0.97)",
        borderColor: "rgba(15,23,42,0.08)",
        borderWidth: 1,
        textStyle: { color: "#1d1d1f", fontSize: 12 },
      },
      legend: {
        bottom: 0,
        itemWidth: 10,
        itemHeight: 10,
        textStyle: { color: "#515154", fontSize: 10.5 },
      },
      series: [
        {
          name: "规划用地构成",
          type: "pie",
          radius: ["44%", "64%"],
          center: ["50%", "42%"],
          avoidLabelOverlap: true,
          labelLayout: { hideOverlap: true },
          itemStyle: {
            borderRadius: 6,
            borderColor: "#ffffff",
            borderWidth: 2,
          },
          label: {
            show: true,
            formatter: "{c}%",
            color: "#1d1d1f",
            fontSize: 10.5,
            fontWeight: 600,
          },
          labelLine: {
            length: 6,
            length2: 6,
            lineStyle: { color: "rgba(15, 23, 42, 0.18)" },
          },
          data: [
            {
              value: normalizedLanduse.comm,
              name: "商业服务业",
              itemStyle: { color: "#f59e0b" },
            },
            {
              value: normalizedLanduse.resi,
              name: "居住与生活",
              itemStyle: { color: "#0071e3" },
            },
            {
              value: normalizedLanduse.grn,
              name: "绿地与开敞",
              itemStyle: { color: "#10b981" },
            },
            {
              value: normalizedLanduse.pub,
              name: "公管与公服",
              itemStyle: { color: "#8b5cf6" },
            },
            {
              value: normalizedLanduse.her,
              name: "文保与混合",
              itemStyle: { color: "#ec4899" },
            },
          ],
        },
      ],
    };

    chart.setOption(option);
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
  }, [tab, normalizedLanduse, inspectorTarget, stageTarget]);

  const handleStreamStage08Structure = () => {
    if (structureStreaming) return;
    setStructureStreaming(true);
    let acc = "";
    const ctrl = trackStream(
      streamSSE(
        "/api/v1/strategy/stage08/structure/stream",
        {
          target_plot_id: targetPlot.plot_id,
          target_plot_name: targetPlot.name,
          target_far: sandboxFar,
        },
        (ev, eventType) => {
          if (ev?.structure_title) {
            setSpatialStructureTitle(String(ev.structure_title));
          }
          const { next, changed } = applySseTextEvent(acc, ev, eventType);
          if (changed) {
            acc = next;
            setSpatialStructureNarrative(acc);
          }
        },
        () => {
          releaseStream(ctrl);
          setStructureStreaming(false);
        },
        (err) => {
          releaseStream(ctrl);
          setStructureStreaming(false);
          if (!acc) {
            setSpatialStructureNarrative(
              `### 空间结构推演失败\n\n> ${
                err?.message || "未连接 AI 大模型服务，请先在左下角「设置」（Ctrl+,）中一键登录 UrbanDraw 或配置模型密钥。"
              }`
            );
          }
        }
      )
    );
  };

  const handleSyncLanduseSandbox = async () => {
    setSandboxSyncing(true);
    setSandboxFeedback(null);
    try {
      const saved = await apiPut<any>("/api/v1/strategy/stage08/landuse-sandbox", {
        target_plot_id: targetPlot.plot_id,
        commercial: normalizedLanduse.comm,
        residential: normalizedLanduse.resi,
        green_open: normalizedLanduse.grn,
        public_facility: normalizedLanduse.pub,
        cultural_heritage: normalizedLanduse.her,
        commercial_pct: normalizedLanduse.comm,
        residential_pct: normalizedLanduse.resi,
        green_pct: normalizedLanduse.grn,
        public_pct: normalizedLanduse.pub,
        public_service_pct: normalizedLanduse.pub,
        culture_pct: normalizedLanduse.her,
        heritage_mix_pct: normalizedLanduse.her,
        target_far: sandboxFar,
        total_gfa_m2: normalizedLanduse.totalGfaM2,
      });
      const sl = saved?.sliders;
      if (sl && typeof sl === "object") {
        if (typeof sl.commercial === "number") setCommercialPct(sl.commercial);
        if (typeof sl.residential === "number") setResidentialPct(sl.residential);
        if (typeof sl.green_open === "number") setGreenPct(sl.green_open);
        if (typeof sl.public_facility === "number") setPublicServicePct(sl.public_facility);
        if (typeof sl.cultural_heritage === "number") setHeritageMixPct(sl.cultural_heritage);
      }
      if (typeof saved?.statutory_far_max === "number" && saved.statutory_far_max > 0) {
        setStage10Redlines((prev) => ({ ...prev, far_cap: saved.statutory_far_max }));
      }
      setSandboxFeedback("用地平衡沙盘与容量指标已同步写入工程空间数据库");
    } catch (err: any) {
      setSandboxFeedback(`同步用地平衡沙盘失败：${err?.message || String(err)}`);
    } finally {
      setSandboxSyncing(false);
    }
  };

  return {
    commercialPct,
    greenPct,
    handleStreamStage08Structure,
    handleSyncLanduseSandbox,
    heritageMixPct,
    landuseChartRef,
    navigateToStage,
    normalizedLanduse,
    publicServicePct,
    residentialPct,
    sandboxFar,
    sandboxFeedback,
    sandboxSyncing,
    setCommercialPct,
    setGreenPct,
    setHeritageMixPct,
    setPublicServicePct,
    setResidentialPct,
    setSandboxFar,
    setSpatialStructureNarrative,
    setSpatialStructureTitle,
    spatialStructureNarrative,
    spatialStructureTitle,
    structureStreaming,
  };
}
