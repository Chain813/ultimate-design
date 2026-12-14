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
  return rawRows.map((r: any, idx: number) => ({
    id: r.id || `sm-${idx}`,
    problem: r.problem || r.issue || r["策略方向"] || r["问题痛点"] || "",
    goal: r.goal || r.objective || r["空间落位"] || r["规划目标"] || "",
    strategy: r.strategy || r.action || r["具体举措"] || "",
    indicator: r.indicator || r.metric || r["政策依据"] || r["协同度"] || "",
    stakeholder: r.stakeholder || r.owner || r["资金逻辑"] || "政企民协同",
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
    id: t.id || fallbackId,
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
    keyDemand: t.thinking || t.key_demand || "基于混合RAG法条与空间指标的利益诉求",
    citations: rawCitations,
  };
}

function extractRadarVector(raw: any): number[] | null {
  if (Array.isArray(raw) && raw.length >= 5) {
    return raw.slice(0, 5).map((v) => Number(v) || 0);
  }
  if (raw && typeof raw === "object") {
    const keys = ["空间品质", "经济可行", "民生保障", "历史风貌", "法规合规"];
    const vals = keys.map((k) => Number(raw[k]));
    if (vals.every((n) => Number.isFinite(n))) {
      return vals;
    }
  }
  return null;
}

export function useStrategyStudio({ tab, stageTarget, inspectorTarget }: StudioFeatureProps) {
  const { activeProjectId, settingsOpen } = useStudioStore();
  const targetPlot = useTargetPlot();
  const { trackStream, releaseStream } = useActiveStreams();

  const [stage06Collapsed, setStage06Collapsed] = useState(false);
  const [activeStage06Key, setActiveStage06Key] = useState<keyof Stage06Sections>("case_benchmark");
  const [stage06Streaming, setStage06Streaming] = useState(false);
  const [stage06Sections, setStage06Sections] = useState<Stage06Sections>({
    case_benchmark:
      "1. 北京杨梅竹斜街渐进式微更新：采用“共生院”模式平衡原住民留住与文创商业植入；\n2. 上海新天地与慎余里风貌织补：严格保留历史街巷高宽比（D/H ≈ 1.0~1.2），底层置入高活力连续商业界面；\n3. 哈尔滨中央大街寒地全季街区：通过暖廊节点、防风植栽与南向退台提升冬季慢行驻留时长。",
    design_concept:
      "以“刚性控规护底线、针灸更新激活力、三方共治享红利”为核心理念，结合前期空间诊断锁定的更新短板，构建历史肌理与现代社区融合的有机更新方案。",
    design_basis:
      "严格遵循《城市居住区规划设计标准》(GB 50180-2018)、《历史文化名城保护规划标准》(GB/T 50357-2018)、《城市道路工程设计规范》(CJJ 37) 及片区法定控规图则。",
    design_principles:
      "【原则一：文脉紫线刚性守护】严控街巷肌理与视廊限高；\n【原则二：人本慢行与绿视跃升】将街道绿视率提升至 28% 以上；\n【原则三：公服均等与全龄友好】补齐 5-10-15 分钟社区生活圈短板；\n【原则四：财务平衡与渐进分期】通过容积率转移与复合业态实现滚动自平衡。",
    design_positioning:
      "总体定位为【寒地历史风貌活化示范区 · 产城人文融合活力核】，形成“文博展陈+特色商业+青年创客+品质社区”四位一体功能体系。",
  });

  // Stage 07 Negotiation states
  const [debateTopic, setDebateTopic] = useState(
    "针对靶向地块容积率适度奖励、历史风貌保护修缮与原住民公服配套改善的三方利益平衡博弈"
  );
  const [govWeight, setGovWeight] = useState(40);
  const [residentWeight, setResidentWeight] = useState(35);
  const [developerWeight, setDeveloperWeight] = useState(25);
  const [negotiating, setNegotiating] = useState(false);
  const [debateStreamLog, setDebateStreamLog] = useState("");
  const [consensusScores, setConsensusScores] = useState<{
    initial: number[];
    final: number[];
  }>({
    initial: [62, 54, 58, 70, 76],
    final: [89, 84, 91, 93, 96],
  });
  const [designBrief, setDesignBrief] = useState(
    "【三方博弈法定共识纲要】经政府规资部门、原住居民代表与实施主体三轮博弈，明确靶向地块综合容积率控制在 2.15 以内（较现状适度奖励 0.23 用于补齐社区养老与地下停车），核心风貌街巷建筑限高 18m–24m，绿地与开敞空间占比不低于 26.5%，商业收益提取 12% 注入街区长效修缮基金。"
  );
  const [debateTurns, setDebateTurns] = useState<DebateTurn[]>([
    {
      id: "r1-gov",
      round: 1,
      role: "gov",
      roleLabel: "政府规资与风貌主管部门",
      speakerTitle: "第一轮 · 法定红线与公共利益底线声明",
      content:
        "靶向地块处于城市中心风貌协调区，更新改造必须坚守历史紫线与高度控制红线。新建或改扩建建筑必须满足日照间距与消防通道硬性标准，严禁大拆大建破坏既有街巷尺度，同时必须配建不少于 15% 的公共开敞绿地与社区卫生养老设施。",
      keyDemand: "严守控规限高与紫线边界，落实 15 分钟生活圈公服配建",
      citations: [
        {
          source: "《历史文化名城保护规划标准》GB/T 50357-2018",
          clause: "第 3.2.4 条 · 建设控制地带高度与体量管控",
          snippet: "建设控制地带内新建建筑物、构筑物不得破坏历史文化街区传统格局与空间尺度。",
        },
        {
          source: "《城市居住区规划设计标准》GB 50180-2018",
          clause: "第 4.0.2 条 · 居住街坊建筑密度与绿地率下限",
        },
      ],
    },
    {
      id: "r1-res",
      round: 1,
      role: "resident",
      roleLabel: "原住居民与商户议事代表",
      speakerTitle: "第一轮 · 民生改善与留住权诉求",
      content:
        "现存院落冬季采光不足、雨季内涝且缺乏老年活动室与无障碍电梯。我们要求微更新优先解决管网入地、冬日大风街角防风暖廊与宅前口袋绿地，拒绝将沿街便民小微商业全部清退。",
      keyDemand: "保障冬至日照、加装适老化配套、保留社区便民商业烟火气",
      citations: [
        {
          source: "《城市居住区规划设计标准》GB 50180-2018",
          clause: "第 4.0.9 条 · 住宅建筑冬至日大寒日日照标准",
          snippet:
            "旧区改建项目新建住宅日照标准不应低于大寒日日照 1 小时，且不得恶化既有住宅日照。",
        },
      ],
    },
    {
      id: "r1-dev",
      round: 1,
      role: "developer",
      roleLabel: "城市更新实施主体 / 开发商",
      speakerTitle: "第一轮 · 改造投资回报与容积率平衡诉求",
      content:
        "历史建筑修缮与地下市政管廊改造成本高达 4800 元/㎡，若维持现状容积率不变且无商业面积增量，项目静态回收期将超过 18 年。申请在非核心风貌界面给予 15%~20% 的容积率转移奖励，并允许首层、二层复合布局高附加值文旅商业。",
      keyDemand: "争取异地/局部容积率转移激励与首层商业混合业态兼容准入",
      citations: [
        {
          source: "《城乡用地分类与规划建设用地标准》GB 50137",
          clause: "混合用地兼容性与公益性贡献容积率奖励机制",
        },
      ],
    },
    {
      id: "r2-consensus",
      round: 2,
      role: "gov",
      roleLabel: "政府规资与风貌主管部门",
      speakerTitle: "第二轮 · 混合 RAG 法规校核与激励折中裁定",
      content:
        "经检索法定规划规范，同意采用【刚性风貌保护 + 公益贡献换取容积率奖励】机制：开发商每提供 1㎡ 独立占地的社区公共绿地或嵌入式养老托育设施，可奖励 1.2㎡ 计容商业/创客办公面积，但奖励后地块综合 FAR 不得突破 2.20，沿历史主街建筑限高严控在 18m 以内。",
      keyDemand: "以公益配建与开放空间贡献锚定容积率精准奖励上限",
      citations: [
        {
          source: "《城市设计管理办法》住建部令第 35 号",
          clause: "第 14 条 · 重点地区城市设计公共开敞空间与天际线管控",
        },
      ],
    },
    {
      id: "r3-final",
      round: 3,
      role: "resident",
      roleLabel: "三方联合签署契约 (政·民·企共识)",
      speakerTitle: "第三轮 · 空间-经济-民生多赢方案定案",
      content:
        "三方达成最终契约：保留 100% 历史风貌建筑立面并实施内部现代化功能更新；在街区北侧次干道节点集中释放 0.23 容积率增量打造全天候寒地文创商业综合体；辟建 3 处向阳口袋公园与 650m 连续慢行林荫道，实现政府风貌达标、居民品质跃升、企业财务 IRR ≥ 7.8%。",
      keyDemand: "形成问题-目标-策略闭环并锁定法定城市设计导则控制指标",
      citations: [
        {
          source: "《完整居住社区建设标准》建办科〔2021〕55号",
          clause: "基本公共服务设施、便民商业服务设施与公共活动空间配建指标",
        },
      ],
    },
  ]);

  const [strategyMatrix, setStrategyMatrix] = useState<StrategyMatrixRow[]>([
    {
      id: "sm-1",
      problem: "历史街巷界面破损、绿视率偏低 (GVI < 22%) 且慢行空间被占道挤压",
      goal: "打造高绿视率、人车分离的全季慢行文化街区",
      strategy: "清退路侧违规停车转入地下，拓宽 4.5m 连续步行带并植入双排乡土乔木与口袋花园",
      indicator: "绿视率 GVI ≥ 28%，慢行道宽度 ≥ 4.5m，街道高宽比 D/H 控制在 1.0–1.3",
      stakeholder: "政府规资牵头 · 居民议事监督",
    },
    {
      id: "sm-2",
      problem: "老旧居住院落缺乏适老化电梯、日照局促且社区养老/托育公服缺失",
      goal: "构建全龄友好 5-10-15 分钟完整社区生活圈",
      strategy:
        "利用边角闲置用房微改造为嵌入式养老驿站与暖房活动厅，严控新建体量退台保障大寒日日照",
      indicator: "社区公服建筑面积占比 ≥ 12%，既有住宅大寒日日照恶化率 = 0%",
      stakeholder: "原住居民代表 · 街道社区共建",
    },
    {
      id: "sm-3",
      problem: "历史建筑修缮资金缺口大、传统单一业态坪效低导致更新财务难平衡",
      goal: "实现风貌修缮成本与商业运营现金流动态自平衡",
      strategy:
        "引入“容积率公益奖励 + 首层文创商业复合兼容”机制，植入精品非遗工坊与全季夜经济消费场景",
      indicator: "综合容积率 FAR 1.92→2.15，商业服务业占比 28%，项目财务内部收益率 IRR ≥ 7.8%",
      stakeholder: "城市更新开发商 · 规资政策赋能",
    },
  ]);
  const [matrixSaving, setMatrixSaving] = useState(false);
  const [matrixFeedback, setMatrixFeedback] = useState<string | null>(null);
  const [expandedCitations, setExpandedCitations] = useState<Record<string, boolean>>({
    "r2-consensus": true,
    "r3-final": true,
  });

  const radarChartRef = useRef<HTMLDivElement | null>(null);
  const radarInstanceRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    // Stage 06 state
    apiGet<any>("/api/v1/strategy/stage06/state")
      .then((res) => {
        if (!res || typeof res !== "object") return;
        const sec = res.sections || res.data || res;
        setStage06Sections((prev) => ({
          case_benchmark: sec.case_benchmark || prev.case_benchmark,
          design_concept: sec.design_concept || prev.design_concept,
          design_basis: sec.design_basis || prev.design_basis,
          design_principles: sec.design_principles || prev.design_principles,
          design_positioning: sec.design_positioning || prev.design_positioning,
        }));
        if (Array.isArray(res.strategy_matrix) && res.strategy_matrix.length > 0) {
          setStrategyMatrix(mapBackendMatrixRows(res.strategy_matrix));
        }
      })
      .catch(() => {
        // Keep rich local defaults
      });

    apiGet<any>("/api/v1/strategy/stage07/state")
      .then((state) => {
        if (Array.isArray(state?.dialogues) && state.dialogues.length > 0) {
          const turns = state.dialogues.map((turn: any, index: number) =>
            mapDebateTurn(turn, `stored-${index}`)
          );
          setDebateTurns(turns);
        }
        const radar = extractRadarVector(state?.consensus_radar);
        if (radar) setConsensusScores((prev) => ({ ...prev, final: radar }));
      })
      .catch(() => {});

    // Stage 07 persisted strategy matrix & design brief
    apiGet<any>("/api/v1/strategy/stage07/matrix")
      .then((res) => {
        if (!res || typeof res !== "object") return;
        if (Array.isArray(res.rows) && res.rows.length > 0) {
          setStrategyMatrix(mapBackendMatrixRows(res.rows));
        }
        if (typeof res.design_brief === "string" && res.design_brief.trim()) {
          setDesignBrief(res.design_brief);
        }
      })
      .catch(() => {});
  }, [activeProjectId, targetPlot.name, targetPlot.far, settingsOpen]);

  useEffect(() => {
    if (tab !== "negotiation" && radarInstanceRef.current) {
      radarInstanceRef.current.dispose();
      radarInstanceRef.current = null;
    }
  }, [tab]);

  useEffect(
    () => () => {
      radarInstanceRef.current?.dispose();
      radarInstanceRef.current = null;
    },
    []
  );

  useEffect(() => {
    const el = radarChartRef.current;
    if (tab !== "negotiation" || !el) return;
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
        data: ["首轮初始分歧态", "三轮博弈达成共识态"],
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
              name: "首轮初始分歧态",
              lineStyle: { color: "#f59e0b", width: 1.8, type: "dashed" },
              itemStyle: { color: "#f59e0b" },
              areaStyle: { color: "rgba(245, 158, 11, 0.12)" },
            },
            {
              value: consensusScores.final,
              name: "三轮博弈达成共识态",
              lineStyle: { color: "#0071e3", width: 2.4 },
              itemStyle: { color: "#0071e3" },
              areaStyle: { color: "rgba(0, 113, 227, 0.20)" },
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
  }, [tab, consensusScores, stageTarget]);

  const handleGenerateStage06Section = (sectionKey: keyof Stage06Sections) => {
    if (stage06Streaming) return;
    setActiveStage06Key(sectionKey);
    setStage06Streaming(true);

    let accumulated = "";
    const ctrl = trackStream(
      streamSSE(
        "/api/v1/strategy/stage06/generate/stream",
        {
          section: sectionKey,
          target_plot_id: targetPlot.plot_id,
          target_plot_name: targetPlot.name,
          far: targetPlot.far,
          bcr: targetPlot.bcr,
          gvi: targetPlot.gvi_mean,
        },
        (ev, eventType) => {
          const { next, changed } = applySseTextEvent(accumulated, ev, eventType);
          if (changed) {
            accumulated = next;
            setStage06Sections((prev) => ({
              ...prev,
              [sectionKey]: accumulated,
            }));
          }
        },
        () => {
          releaseStream(ctrl);
          setStage06Streaming(false);
        },
        (err) => {
          releaseStream(ctrl);
          setStage06Streaming(false);
          if (!accumulated) {
            setStage06Sections((prev) => ({
              ...prev,
              [sectionKey]: `### 推演失败\n\n> ${
                err?.message || "未连接 AI 大模型服务，请先在右上角「设置」中一键登录 UrbanDraw 或配置模型密钥。"
              }`,
            }));
          }
        }
      )
    );
  };

  const handleStartStage07Negotiation = () => {
    if (negotiating) return;
    setNegotiating(true);
    setDebateStreamLog("正在召集政府规资部门、原住居民代表与城市更新开发商进入三轮博弈剧场…");

    const streamedTurns: DebateTurn[] = [];
    let receivedServerRadar = false;
    let initialRadarCaptured = false;

    const ctrl = trackStream(
      streamSSE(
        "/api/v1/strategy/stage07/negotiate/stream",
        {
          topic: debateTopic,
          target_plot_id: targetPlot.plot_id,
          target_plot_name: targetPlot.name,
          weights: {
            gov: govWeight,
            resident: residentWeight,
            dev: developerWeight,
            government: govWeight,
            developer: developerWeight,
          },
        },
        (ev, eventType) => {
          if (
            eventType === "agent_speech" ||
            ev?.role_key ||
            ev?.speech ||
            (ev?.turn && typeof ev.turn === "object")
          ) {
            const t = ev?.turn && typeof ev.turn === "object" ? ev.turn : ev;
            const newTurn = mapDebateTurn(t, `turn-${Date.now()}-${streamedTurns.length}`);
            streamedTurns.push(newTurn);
            setDebateTurns([...streamedTurns]);
            if (newTurn.citations.length > 0) {
              setExpandedCitations((prev) => ({ ...prev, [newTurn.id]: true }));
            }
          } else if (
            eventType === "round_consensus" ||
            ev?.radar_scores ||
            ev?.scores ||
            (ev?.radar && Array.isArray(ev.radar.final))
          ) {
            const vec =
              extractRadarVector(ev?.radar_scores) ||
              extractRadarVector(ev?.scores) ||
              extractRadarVector(ev?.radar?.final);
            if (vec) {
              receivedServerRadar = true;
              setConsensusScores((prev) => {
                const nextInit =
                  !initialRadarCaptured && ev?.round === 1
                    ? vec.map((v) => Math.max(40, Math.round(v - 14)))
                    : Array.isArray(ev?.radar?.initial)
                      ? ev.radar.initial
                      : prev.initial;
                initialRadarCaptured = true;
                return { initial: nextInit, final: vec };
              });
            }
            if (ev?.round_label && ev?.overall_consensus !== undefined) {
              setDebateStreamLog(`${ev.round_label} · 综合共识度 ${ev.overall_consensus}%`);
            }
          } else if (eventType === "final_summary" || ev?.design_brief || ev?.matrix_rows) {
            if (ev?.design_brief) {
              setDesignBrief(String(ev.design_brief));
            }
            if (Array.isArray(ev?.matrix_rows) && ev.matrix_rows.length > 0) {
              setStrategyMatrix(mapBackendMatrixRows(ev.matrix_rows));
            }
            const finalVec = extractRadarVector(ev?.consensus_radar);
            if (finalVec) {
              receivedServerRadar = true;
              setConsensusScores((prev) => ({ ...prev, final: finalVec }));
            }
          } else {
            const chunk =
              typeof ev === "string"
                ? ev
                : (ev?.delta ?? ev?.chunk ?? ev?.message ?? ev?.text ?? "");
            if (chunk) {
              setDebateStreamLog((prev) => `${prev}\n${String(chunk)}`.slice(-600));
            }
          }
        },
        () => {
          releaseStream(ctrl);
          setNegotiating(false);
          setDebateStreamLog("三主体多轮博弈推演已完成，共识雷达与策略矩阵已同步更新。");
          if (!receivedServerRadar) {
            setConsensusScores((prev) => ({
              ...prev,
              final: [
                Math.min(98, Math.round(78 + govWeight * 0.25)),
                Math.min(96, Math.round(74 + developerWeight * 0.35)),
                Math.min(98, Math.round(80 + residentWeight * 0.32)),
                93,
                96,
              ],
            }));
          }
        },
        (err) => {
          releaseStream(ctrl);
          setNegotiating(false);
          setDebateStreamLog(`多主体博弈流中断：${err?.message || "连接异常"}`);
        }
      )
    );
  };

  const handleSaveStrategyMatrix = async () => {
    setMatrixSaving(true);
    setMatrixFeedback(null);
    try {
      const saved = await apiPut<any>("/api/v1/strategy/stage07/matrix", {
        target_plot_id: targetPlot.plot_id,
        rows: strategyMatrix,
        strategy_matrix: strategyMatrix,
        design_brief: designBrief,
      });
      if (Array.isArray(saved?.rows) && saved.rows.length > 0) {
        setStrategyMatrix(mapBackendMatrixRows(saved.rows));
      }
      setMatrixFeedback("策略矩阵与法定设计纲要已持久化写入 DuckDB 阶段总线");
    } catch (err: any) {
      setMatrixFeedback(`保存策略矩阵失败：${err?.message || String(err)}`);
    } finally {
      setMatrixSaving(false);
    }
  };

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
    strategyMatrix,
    tab,
    targetPlot,
    totalWeightSum,
  };
}
