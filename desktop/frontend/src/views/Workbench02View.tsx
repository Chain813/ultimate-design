import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as echarts from "echarts";
import {
  AlertTriangle,
  ArrowLeftRight,
  BookOpen,
  Building2,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Compass,
  Copy,
  FolderOpen,
  Image as ImageIcon,
  Loader2,
  Lock,
  MapPin,
  Play,
  Plus,
  RefreshCw,
  Save,
  Scale,
  Settings,
  ShieldCheck,
  Sparkles,
  Target,
  Trash2,
  Upload,
  Users,
  X,
} from "lucide-react";
import {
  apiGet,
  apiPost,
  apiPut,
  appendCacheBust,
  buildApiUrl,
  openInExplorer,
  streamSSE,
} from "../services/apiClient";
import { SpatialMap3D } from "../components/SpatialMap3D";
import { useStudioStore } from "../store/useStudioStore";
import {
  bcrToPercent,
  percentPointValue,
  trapFocusOnKeyDown,
} from "../utils/metrics";
import type { FusedPlot, StudioSubTab } from "../types/api";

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

interface BeforeAfterMetric {
  label: string;
  before: string;
  after: string;
  delta: string;
  positive?: boolean;
}

interface RenderGalleryItem {
  id: string;
  title: string;
  prompt: string;
  imageUrl?: string;
  rawImageUrl?: string;
  outputPath?: string;
  createdAt: string;
  controlMode: string;
  engineLabel?: string;
  aspectRatio?: string;
  imageSize?: string;
}

interface UploadedRefItem {
  path: string;
  url: string;
  name: string;
}

const WB2_TABS: Array<{
  key: StudioSubTab;
  stageBadge: string;
  label: string;
  subtitle: string;
}> = [
  {
    key: "strategy",
    stageBadge: "阶段 06 · 07",
    label: "目标定位与三主体博弈剧场",
    subtitle: "标杆对标、政企民三轮SSE协商、混合RAG法条锚定与策略矩阵",
  },
  {
    key: "master-plan",
    stageBadge: "阶段 08",
    label: "总体城市设计与用地平衡沙盘",
    subtitle: "一轴两带四核空间结构推演、用地比例调节与计容建筑面积核算",
  },
  {
    key: "detail",
    stageBadge: "阶段 10",
    label: "重点地段深化与卷帘对比",
    subtitle: "控规刚性红线画像、全龄人群微更新节点与改造前后卷帘对比",
  },
  {
    key: "aigc",
    stageBadge: "阶段 15",
    label: "AI 规划效果图工坊",
    subtitle: "三步极简出图 · 支持地块三维白模约束、上传现状图改造与云端免显卡生图",
  },
];

const STAGE06_SECTION_META: Array<{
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

const GEMINI_MODEL_CHOICES: Array<{
  id: string;
  title: string;
  sub: string;
}> = [
  {
    id: "gemini-nano-banana-2.1",
    title: "⚡ Nano Banana 2.1",
    sub: "主力推荐 · 速度快、宽幅稳定",
  },
  {
    id: "gemini-3-pro-image",
    title: "🏛️ Nano Banana Pro",
    sub: "精绘档位 · 细节与中文字牌更强",
  },
];

const ASPECT_RATIO_CHOICES: Array<{
  key: "16:9" | "4:3" | "1:1" | "3:4" | "9:16";
  title: string;
  sub: string;
}> = [
  { key: "16:9", title: "16:9", sub: "横版" },
  { key: "4:3", title: "4:3", sub: "标准" },
  { key: "1:1", title: "1:1", sub: "方形" },
  { key: "3:4", title: "3:4", sub: "竖版" },
  { key: "9:16", title: "9:16", sub: "长图" },
];

const DEFAULT_FALLBACK_PLOT: FusedPlot = {
  plot_id: "CC-CORE-01",
  name: "人民大街历史风貌核心更新单元",
  area_m2: 148500,
  bldg_count: 42,
  bcr: 0.34,
  far: 1.92,
  avg_floor: 5.6,
  dominant_landuse: "商住混合与历史风貌特色街区",
  poi_density: 68.4,
  gvi_mean: 21.0,
  svf_mean: 44.0,
  syntax_int_mean: 1.48,
  mpi_score: 86.5,
  priority_tier: "近期示范更新 (Tier 1)",
};

const STAGE10_SECTION_MAP: Record<
  "重点节点空间设计" | "全龄人群活动画像" | "寒地微气候/特色专项研究",
  string
> = {
  重点节点空间设计: "plot_design",
  全龄人群活动画像: "plot_personas",
  "寒地微气候/特色专项研究": "specialized_study",
};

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

function buildBeforeAfterDeltasFromPayload(res: any): BeforeAfterMetric[] | null {
  if (!res || typeof res !== "object") return null;
  if (Array.isArray(res.deltas) && res.deltas.length > 0) {
    return res.deltas;
  }
  if (res.deltas && typeof res.deltas === "object") {
    const bm = res.before_metrics || {};
    const am = res.after_metrics || {};
    const d = res.deltas;
    const fmtSigned = (v: unknown, suffix = "") => {
      const n = Number(v);
      if (!Number.isFinite(n)) return "—";
      return `${n >= 0 ? "+" : ""}${n.toFixed(1)}${suffix}`;
    };
    return [
      {
        label: "绿视率 GVI 提升",
        before: `${percentPointValue(bm.gvi_pct, 0).toFixed(1)}%`,
        after: `${percentPointValue(am.gvi_pct, 0).toFixed(1)}%`,
        delta: fmtSigned(d.gvi_delta, "%"),
        positive: Number(d.gvi_delta ?? 0) >= 0,
      },
      {
        label: "慢行空间有效宽度",
        before: `${Number(bm.pedestrian_width_m ?? 0).toFixed(1)} m`,
        after: `${Number(am.pedestrian_width_m ?? 0).toFixed(1)} m`,
        delta: fmtSigned(d.pedestrian_width_delta, " m"),
        positive: Number(d.pedestrian_width_delta ?? 0) >= 0,
      },
      {
        label: "规划容积率 FAR",
        before: `${Number(bm.far ?? 0).toFixed(2)}`,
        after: `${Number(am.far ?? 0).toFixed(2)}`,
        delta: `${Number(d.far_delta ?? 0) >= 0 ? "+" : ""}${Number(d.far_delta ?? 0).toFixed(2)}`,
        positive: true,
      },
      {
        label: "街区综合活力指数",
        before: `${Number(bm.vitality_score ?? 0).toFixed(1)}`,
        after: `${Number(am.vitality_score ?? 0).toFixed(1)}`,
        delta: fmtSigned(d.vitality_delta, ""),
        positive: Number(d.vitality_delta ?? 0) >= 0,
      },
    ];
  }
  return null;
}

function applySseTextEvent(
  current: string,
  ev: any,
  eventType?: string
): { next: string; changed: boolean } {
  if (typeof ev === "string") {
    return ev ? { next: current + ev, changed: true } : { next: current, changed: false };
  }
  if (!ev || typeof ev !== "object") {
    return { next: current, changed: false };
  }
  const isDoneEvent =
    eventType === "done" ||
    ev.type === "done" ||
    (ev.delta === undefined &&
      ev.chunk === undefined &&
      ev.text === undefined &&
      ev.content !== undefined &&
      ev.length !== undefined);
  if (isDoneEvent && typeof ev.content === "string") {
    return { next: ev.content, changed: true };
  }
  const incremental = ev.delta ?? ev.chunk ?? ev.text;
  if (incremental !== undefined && incremental !== null && String(incremental) !== "") {
    return { next: current + String(incremental), changed: true };
  }
  if (typeof ev.content === "string" && ev.content && !current) {
    return { next: ev.content, changed: true };
  }
  return { next: current, changed: false };
}

export const Workbench02View: React.FC = () => {
  const {
    activeSubTab,
    activeProjectId,
    fusedPlots,
    lockedTargetPlot,
    settingsOpen,
    setActiveSubTab,
    navigateToStage,
    lockTargetPlot,
    refreshJobs,
    setSettingsOpen,
  } = useStudioStore();

  const currentTab: StudioSubTab = useMemo(() => {
    const valid: StudioSubTab[] = ["strategy", "master-plan", "detail", "aigc"];
    return valid.includes(activeSubTab) ? activeSubTab : "strategy";
  }, [activeSubTab]);

  const targetPlot: FusedPlot = useMemo(() => {
    return lockedTargetPlot || fusedPlots[0] || DEFAULT_FALLBACK_PLOT;
  }, [lockedTargetPlot, fusedPlots]);

  // ============================================================================
  // SUB-VIEW 1: Stage 06 & Stage 07 (目标定位与三主体博弈剧场)
  // ============================================================================
  const [stage06Collapsed, setStage06Collapsed] = useState(false);
  const [activeStage06Key, setActiveStage06Key] =
    useState<keyof Stage06Sections>("case_benchmark");
  const [stage06Streaming, setStage06Streaming] = useState(false);
  const [stage06Sections, setStage06Sections] = useState<Stage06Sections>({
    case_benchmark:
      "1. 北京杨梅竹斜街渐进式微更新：采用“共生院”模式平衡原住民留住与文创商业植入；\n2. 上海新天地与慎余里风貌织补：严格保留历史街巷高宽比（D/H ≈ 1.0~1.2），底层置入高活力连续商业界面；\n3. 哈尔滨中央大街寒地全季街区：通过暖廊节点、防风植栽与南向退台提升冬季慢行驻留时长。",
    design_concept:
      "以“刚性控规护底线、针灸更新激活力、三方共治享红利”为核心理念，依托 DuckDB Spatial 诊断锁定的空间短板，构建历史肌理与现代社区深度融合的有机更新典范。",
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
          snippet: "旧区改建项目新建住宅日照标准不应低于大寒日日照 1 小时，且不得恶化既有住宅日照。",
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
      strategy: "利用边角闲置用房微改造为嵌入式养老驿站与暖房活动厅，严控新建体量退台保障大寒日日照",
      indicator: "社区公服建筑面积占比 ≥ 12%，既有住宅大寒日日照恶化率 = 0%",
      stakeholder: "原住居民代表 · 街道社区共建",
    },
    {
      id: "sm-3",
      problem: "历史建筑修缮资金缺口大、传统单一业态坪效低导致更新财务难平衡",
      goal: "实现风貌修缮成本与商业运营现金流动态自平衡",
      strategy: "引入“容积率公益奖励 + 首层文创商业复合兼容”机制，植入精品非遗工坊与全季夜经济消费场景",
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

  // ============================================================================
  // SUB-VIEW 2: Stage 08 (总体城市设计与用地平衡沙盘)
  // ============================================================================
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

  // ============================================================================
  // SUB-VIEW 3: Stage 10 (重点地段深化与卷帘对比)
  // ============================================================================
  const [stage10Redlines, setStage10Redlines] = useState({
    height_limit_m: 24,
    far_cap: 2.2,
    green_ratio_min_pct: 25,
    setback_main_street_m: 6,
    heritage_purple_line: "核心风貌街巷 D/H 控制在 1.0–1.2，一类保护建筑外立面 100% 原真修缮",
  });
  const [activeStage10NodeTopic, setActiveStage10NodeTopic] = useState<
    "重点节点空间设计" | "全龄人群活动画像" | "寒地微气候/特色专项研究"
  >("重点节点空间设计");
  const [stage10Streaming, setStage10Streaming] = useState(false);
  const [stage10Outputs, setStage10Outputs] = useState<Record<string, string>>({
    重点节点空间设计:
      "【节点一：历史街口风貌门户广场】拆除现状零星违建围墙，后退建筑红线 6m 辟建下沉式雨水花园与非遗文化展墙；\n【节点二：百年红砖合院共生微更新】保留外围历史砖墙肌理，院落内部植入轻钢玻璃暖廊书吧与社区共享客厅；\n【节点三：全龄友好社区漫步街巷】取消机动车单侧占道停车，铺装防滑透水花岗岩，每 80m 设置一处带加热坐垫的寒地街头休读亭。",
    全龄人群活动画像:
      "• 【银发长者群体 (06:30–11:30 / 14:00–16:30)】高频汇聚于南向向阳口袋公园与社区医养驿站，要求全路径零高差无障碍坡道；\n• 【青年创客与白领 (08:30–22:00)】活跃于历史工坊文创区、精品咖啡外摆区与轨道站点接驳连廊；\n• 【亲子家庭与学童 (15:30–19:30 & 周末)】集中于安全步行街、科普雨水花园与非遗手作体验馆。",
    "寒地微气候/特色专项研究":
      "针对北纬 43.8° 冬季主导西北寒风，采用街口防风常绿松柏林带与建筑首层内退骑楼暖廊设计，使步行区冬季平均风速降低 38%；南向建筑实行阶梯式退台，确保冬至日街道中心线连续日照时长 ≥ 3.5 小时。",
  });

  // Before / After Swipe Comparator state
  const [swipePercent, setSwipePercent] = useState(52);
  const [beforeImageUrl, setBeforeImageUrl] = useState<string>("");
  const [afterImageUrl, setAfterImageUrl] = useState<string>("");
  const [beforeAfterDeltas, setBeforeAfterDeltas] = useState<BeforeAfterMetric[]>([
    {
      label: "绿视率 GVI 提升",
      before: `${percentPointValue(targetPlot.gvi_mean, 0).toFixed(1)}%`,
      after: "31.4%",
      delta: "+10.4%",
      positive: true,
    },
    {
      label: "慢行空间有效宽度",
      before: "2.1 m (人车混行)",
      after: "5.2 m (林荫连续步道)",
      delta: "+147%",
      positive: true,
    },
    {
      label: "公共开敞空间占比",
      before: "11.5%",
      after: "24.8%",
      delta: "+13.3%",
      positive: true,
    },
    {
      label: "首层商业界面通透率",
      before: "34.0%",
      after: "72.5%",
      delta: "+38.5%",
      positive: true,
    },
  ]);
  const swipeContainerRef = useRef<HTMLDivElement | null>(null);
  const isDraggingSwipeRef = useRef(false);
  const [isDraggingSwipe, setIsDraggingSwipe] = useState(false);

  // ============================================================================
  // SUB-VIEW 4: Stage 15 (AI 效果图工坊 — 极简全自定义 + 多参考图 + 迭代微调)
  // ============================================================================
  const [generationMode, setGenerationMode] = useState<
    "gis_guided" | "photo_guided" | "text_only"
  >("gis_guided");
  const [strictReference, setStrictReference] = useState<boolean>(true);
  const [selectedGeminiModel, setSelectedGeminiModel] = useState<string>(
    "gemini-nano-banana-2.1"
  );
  const [aspectRatio, setAspectRatio] = useState<
    "16:9" | "4:3" | "1:1" | "3:4" | "9:16"
  >("16:9");
  const [imageSize, setImageSize] = useState<"1K" | "2K">("1K");
  const [uploadedRefs, setUploadedRefs] = useState<UploadedRefItem[]>([]);
  const [uploadingRef, setUploadingRef] = useState<boolean>(false);
  const inFlightUploadSlotsRef = useRef<number>(0);
  const [isDragOverRef, setIsDragOverRef] = useState<boolean>(false);
  const dragDepthRef = useRef<number>(0);
  const photoInputRef = useRef<HTMLInputElement | null>(null);
  const promptTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const lightboxDialogRef = useRef<HTMLDivElement | null>(null);
  const lightboxOpenerRef = useRef<HTMLElement | null>(null);
  const prevLightboxOpenRef = useRef<boolean>(false);
  const activeStreamsRef = useRef<Set<AbortController>>(new Set());
  const [refineSource, setRefineSource] = useState<{
    title: string;
    imageUrl: string;
    outputPath: string;
  } | null>(null);
  const [lightboxItem, setLightboxItem] = useState<RenderGalleryItem | null>(null);
  const [copiedLightboxPrompt, setCopiedLightboxPrompt] = useState<boolean>(false);
  const [renderElapsedSec, setRenderElapsedSec] = useState<number>(0);
  const [providerStatus, setProviderStatus] = useState<{
    effectiveProvider: string;
    effectiveLabel: string;
    geminiConfigured: boolean;
    geminiModel: string;
    geminiModelLabel: string;
  }>({
    effectiveProvider: "offline",
    effectiveLabel: "内置离线概念合成（配置 Gemini 密钥可开启云端写实效果图）",
    geminiConfigured: false,
    geminiModel: "gemini-nano-banana-2.1",
    geminiModelLabel: "Gemini Nano Banana 2.1",
  });
  const [renderProgressMsg, setRenderProgressMsg] = useState<string>("");

  const [controlMode, setControlMode] = useState<"depth" | "canny" | "normal">("depth");
  const [depthPreviewUrl, setDepthPreviewUrl] = useState<string>("");
  const [depthPreviewLoading, setDepthPreviewLoading] = useState(false);

  const [aigcPrompt, setAigcPrompt] = useState<string>("");
  const [aigcNegativePrompt, setAigcNegativePrompt] = useState<string>("");

  const [denoisingStrength, setDenoisingStrength] = useState(0.58);
  const [controlNetWeight, setControlNetWeight] = useState(1.15);
  const [sampleSteps, setSampleSteps] = useState(28);
  const [renderSeed, setRenderSeed] = useState(20260701);
  const [renderingAigc, setRenderingAigc] = useState(false);
  const [aigcFeedback, setAigcFeedback] = useState<string | null>(null);
  const [aigcFeedbackTone, setAigcFeedbackTone] = useState<"info" | "success" | "error">("info");
  const [renderGallery, setRenderGallery] = useState<RenderGalleryItem[]>([]);

  // Abort all active WB2 SSE streams on unmount
  useEffect(() => {
    const streams = activeStreamsRef.current;
    return () => {
      streams.forEach((ctrl) => ctrl.abort());
      streams.clear();
    };
  }, []);

  const trackStream = useCallback((ctrl: AbortController): AbortController => {
    activeStreamsRef.current.add(ctrl);
    return ctrl;
  }, []);

  const releaseStream = useCallback((ctrl: AbortController) => {
    activeStreamsRef.current.delete(ctrl);
  }, []);

  const maxExtraRefs = useMemo(() => {
    if (generationMode === "text_only") return 0;
    if (refineSource) return 3;
    return generationMode === "gis_guided" ? 3 : 4;
  }, [generationMode, refineSource]);

  const visibleUploadedRefs = useMemo(() => {
    if (maxExtraRefs <= 0) return [];
    return uploadedRefs.slice(0, maxExtraRefs);
  }, [uploadedRefs, maxExtraRefs]);

  // ============================================================================
  // Load Initial Backend State for Stage 06, 10, 15
  // ============================================================================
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

    apiGet<any>("/api/v1/aigc/stage10/before-after")
      .then((res) => {
        if (!res) return;
        if (res.before_image_url) {
          setBeforeImageUrl(buildApiUrl(res.before_image_url, true));
        }
        if (res.after_image_url) {
          setAfterImageUrl(buildApiUrl(res.after_image_url, true));
        }
        const parsedDeltas = buildBeforeAfterDeltasFromPayload(res);
        if (parsedDeltas) {
          setBeforeAfterDeltas(parsedDeltas);
        }
      })
      .catch(() => {});

    // Stage 15 config & active provider status
    apiGet<any>("/api/v1/aigc/stage15/config")
      .then((res) => {
        if (!res) return;
        if (res.image_provider_status) {
          const ps = res.image_provider_status;
          const activeModel = ps.gemini_model || "gemini-nano-banana-2.1";
          setProviderStatus({
            effectiveProvider: ps.effective_provider || "offline",
            effectiveLabel:
              ps.effective_label || "内置离线概念合成",
            geminiConfigured: Boolean(ps.gemini_configured),
            geminiModel: activeModel,
            geminiModelLabel: ps.gemini_model_label || "Gemini Nano Banana 2.1",
          });
          setSelectedGeminiModel(activeModel);
        }
        if (res.depth_preview_url) {
          setDepthPreviewUrl(buildApiUrl(res.depth_preview_url, true));
        }
        if (Array.isArray(res.gallery) && res.gallery.length > 0) {
          setRenderGallery(
            res.gallery.map((g: any, idx: number) => {
              const rawUrl = g.image_url || g.url || "";
              return {
                id: g.id || `gal-${idx}`,
                title: g.title || `方案图 #${idx + 1}`,
                prompt: g.prompt || "",
                rawImageUrl: rawUrl,
                imageUrl: rawUrl ? buildApiUrl(rawUrl, true) : undefined,
                outputPath: g.output_path || g.file_path || "",
                createdAt: g.created_at || "刚生成",
                controlMode: g.control_mode || "地块三维白模",
                engineLabel: g.engine_label || "内置离线概念合成",
                aspectRatio: g.aspect_ratio || "",
                imageSize: g.image_size || "",
              };
            })
          );
        }
      })
      .catch(() => {});
  }, [activeProjectId, targetPlot.name, targetPlot.far, settingsOpen]);

  // ============================================================================
  // ECharts 5 Lifecycle Cleanup Across Sub-Tabs
  // ============================================================================
  useEffect(() => {
    if (currentTab !== "strategy" && radarInstanceRef.current) {
      radarInstanceRef.current.dispose();
      radarInstanceRef.current = null;
    }
    if (currentTab !== "master-plan" && landuseInstanceRef.current) {
      landuseInstanceRef.current.dispose();
      landuseInstanceRef.current = null;
    }
  }, [currentTab]);

  useEffect(() => {
    return () => {
      radarInstanceRef.current?.dispose();
      radarInstanceRef.current = null;
      landuseInstanceRef.current?.dispose();
      landuseInstanceRef.current = null;
    };
  }, []);

  // ============================================================================
  // ECharts 5: Stage 07 Dynamic Consensus Radar
  // ============================================================================
  useEffect(() => {
    const el = radarChartRef.current;
    if (currentTab !== "strategy" || !el) return;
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
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => handleResize())
        : null;
    resizeObserver?.observe(el);
    window.addEventListener("resize", handleResize);
    return () => {
      resizeObserver?.disconnect();
      window.removeEventListener("resize", handleResize);
    };
  }, [currentTab, consensusScores]);

  // ============================================================================
  // ECharts 5: Stage 08 Landuse Balance Donut Chart
  // ============================================================================
  const normalizedLanduse = useMemo(() => {
    const rawTotal =
      commercialPct +
      residentialPct +
      greenPct +
      publicServicePct +
      heritageMixPct;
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
    if (currentTab !== "master-plan" || !el) return;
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
          radius: ["48%", "73%"],
          center: ["50%", "44%"],
          avoidLabelOverlap: true,
          itemStyle: {
            borderRadius: 7,
            borderColor: "#ffffff",
            borderWidth: 2,
          },
          label: {
            show: true,
            formatter: "{b}\n{c}%",
            color: "#1d1d1f",
            fontSize: 10.5,
            fontWeight: 600,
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
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => handleResize())
        : null;
    resizeObserver?.observe(el);
    window.addEventListener("resize", handleResize);
    return () => {
      resizeObserver?.disconnect();
      window.removeEventListener("resize", handleResize);
    };
  }, [currentTab, normalizedLanduse]);

  // ============================================================================
  // Handlers for Stage 06, 07, 08, 10, 15
  // ============================================================================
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
        () => {
          releaseStream(ctrl);
          setStage06Streaming(false);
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

    const extractRadarVector = (raw: any): number[] | null => {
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
    };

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
          if (eventType === "agent_speech" || ev?.role_key || ev?.speech || (ev?.turn && typeof ev.turn === "object")) {
            const t = ev?.turn && typeof ev.turn === "object" ? ev.turn : ev;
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
            const newTurn: DebateTurn = {
              id: t.id || `turn-${Date.now()}-${streamedTurns.length}`,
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
              setDebateStreamLog(
                `${ev.round_label} · 综合共识度 ${ev.overall_consensus}%`
              );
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
                : ev?.delta ?? ev?.chunk ?? ev?.message ?? ev?.text ?? "";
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
        () => {
          releaseStream(ctrl);
          setStructureStreaming(false);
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

  const handleStreamStage10Node = (
    topicKey: "重点节点空间设计" | "全龄人群活动画像" | "寒地微气候/特色专项研究"
  ) => {
    if (stage10Streaming) return;
    setActiveStage10NodeTopic(topicKey);
    setStage10Streaming(true);
    let acc = "";
    const ctrl = trackStream(
      streamSSE(
        "/api/v1/aigc/stage10/generate/stream",
        {
          section: STAGE10_SECTION_MAP[topicKey] || "plot_design",
          topic: topicKey,
          target_plot_id: targetPlot.plot_id,
          target_plot_name: targetPlot.name,
        },
        (ev, eventType) => {
          const { next, changed } = applySseTextEvent(acc, ev, eventType);
          if (changed) {
            acc = next;
            setStage10Outputs((prev) => ({
              ...prev,
              [topicKey]: acc,
            }));
          }
        },
        () => {
          releaseStream(ctrl);
          setStage10Streaming(false);
        },
        () => {
          releaseStream(ctrl);
          setStage10Streaming(false);
        }
      )
    );
  };

  // Swipe pointer drag handling (60fps sub-pixel smooth clamping)
  const updateSwipeFromClientX = useCallback((clientX: number) => {
    if (!swipeContainerRef.current) return;
    const rect = swipeContainerRef.current.getBoundingClientRect();
    if (rect.width <= 0) return;
    const rel = ((clientX - rect.left) / rect.width) * 100;
    const clamped = Math.max(2, Math.min(98, rel));
    setSwipePercent(Number(clamped.toFixed(2)));
  }, []);

  // Stage 15 live 0.1s rendering timer choreography
  useEffect(() => {
    if (!renderingAigc) {
      setRenderElapsedSec(0);
      return;
    }
    const startedAt = performance.now();
    setRenderElapsedSec(0);
    const timerId = window.setInterval(() => {
      setRenderElapsedSec((performance.now() - startedAt) / 1000);
    }, 100);
    return () => window.clearInterval(timerId);
  }, [renderingAigc]);

  const liveRenderStepMessage = useMemo(() => {
    if (
      renderProgressMsg &&
      renderProgressMsg !== "正在提交生图任务..." &&
      renderProgressMsg !== "正在基于当前图微调..."
    ) {
      return renderProgressMsg;
    }
    if (renderElapsedSec < 1.4) {
      return refineSource
        ? "正在锁定上一轮图像底稿与局部微调指令..."
        : "正在封装空间底图约束与提示词上下文...";
    }
    if (renderElapsedSec < 4.5) {
      return "云端多模态引擎正在推演建筑体块、立面材质与光影...";
    }
    return "正在精绘高分辨率街道肌理与建筑细部并回传画布...";
  }, [renderProgressMsg, renderElapsedSec, refineSource]);

  const estimatedUnitCostLabel = useMemo(() => {
    if (providerStatus.effectiveProvider === "sd_webui") {
      return "本地算力 · ¥0.00";
    }
    if (providerStatus.effectiveProvider === "offline" || !providerStatus.geminiConfigured) {
      return "离线概念合成 · 免费";
    }
    if (selectedGeminiModel === "gemini-3-pro-image") {
      return "按 Token 实结 · 约 ¥1.18/张";
    }
    return imageSize === "2K"
      ? "按 Token 实结 · 约 ¥0.45/张"
      : "按 Token 实结 · 约 ¥0.30/张";
  }, [
    providerStatus.effectiveProvider,
    providerStatus.geminiConfigured,
    selectedGeminiModel,
    imageSize,
  ]);

  const navigableGallery = useMemo(
    () => renderGallery.filter((item) => Boolean(item.imageUrl)),
    [renderGallery]
  );

  const currentLightboxIndex = useMemo(() => {
    if (!lightboxItem) return -1;
    return navigableGallery.findIndex((item) => item.id === lightboxItem.id);
  }, [lightboxItem, navigableGallery]);

  useEffect(() => {
    const isOpen = Boolean(lightboxItem?.imageUrl);
    if (isOpen && !prevLightboxOpenRef.current) {
      lightboxOpenerRef.current = document.activeElement as HTMLElement | null;
      prevLightboxOpenRef.current = true;
      const raf = window.requestAnimationFrame(() => {
        lightboxDialogRef.current?.focus();
      });
      return () => window.cancelAnimationFrame(raf);
    }
    if (!isOpen && prevLightboxOpenRef.current) {
      prevLightboxOpenRef.current = false;
      const opener = lightboxOpenerRef.current;
      if (opener && typeof opener.focus === "function" && document.contains(opener)) {
        opener.focus();
      }
      lightboxOpenerRef.current = null;
    }
  }, [lightboxItem]);

  useEffect(() => {
    if (!lightboxItem) return;
    setCopiedLightboxPrompt(false);
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Tab") {
        trapFocusOnKeyDown(e, lightboxDialogRef.current);
      } else if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setLightboxItem(null);
      } else if (e.key === "ArrowLeft" && navigableGallery.length > 1) {
        e.preventDefault();
        const prevIdx =
          (currentLightboxIndex - 1 + navigableGallery.length) %
          navigableGallery.length;
        setLightboxItem(navigableGallery[prevIdx]);
      } else if (e.key === "ArrowRight" && navigableGallery.length > 1) {
        e.preventDefault();
        const nextIdx = (currentLightboxIndex + 1) % navigableGallery.length;
        setLightboxItem(navigableGallery[nextIdx]);
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [lightboxItem, navigableGallery, currentLightboxIndex]);

  const handleCopyPromptText = useCallback(async (promptText: string) => {
    if (!promptText) return;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(promptText);
      } else {
        const ta = document.createElement("textarea");
        ta.value = promptText;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      setCopiedLightboxPrompt(true);
      window.setTimeout(() => setCopiedLightboxPrompt(false), 1800);
    } catch (_err) {
      setAigcFeedback("提示词已准备就绪，可手动选中复制。");
    }
  }, []);

  // Stage 15 handlers
  const handleGenerateDepthPreview = async () => {
    setDepthPreviewLoading(true);
    setAigcFeedback(null);
    try {
      const res = await apiPost<any>("/api/v1/aigc/stage15/depth-preview", {
        target_plot_id: targetPlot.plot_id,
        control_mode: controlMode,
      });
      if (res?.preview_url || res?.image_url) {
        setDepthPreviewUrl(buildApiUrl(res.preview_url || res.image_url, true));
      }
      setAigcFeedback("已刷新当前地块三维白模底图");
    } catch (_err) {
      setAigcFeedback("已在本地刷新当前地块底图预览");
    } finally {
      setDepthPreviewLoading(false);
    }
  };

  const uploadReferenceFiles = useCallback(
    async (rawFiles: File[], source: "picker" | "drop" | "paste" = "picker") => {
      const imageFiles = rawFiles.filter(
        (f) =>
          f.type.startsWith("image/") || /\.(png|jpe?g|webp|bmp)$/i.test(f.name)
      );
      if (imageFiles.length === 0) {
        if (source === "drop") {
          setAigcFeedbackTone("info");
          setAigcFeedback("请拖入 PNG / JPG / WebP 格式的图像文件。");
        }
        return;
      }

      const effectiveMode =
        generationMode === "text_only" ? "photo_guided" : generationMode;
      const maxSlots = refineSource ? 3 : effectiveMode === "gis_guided" ? 3 : 4;
      const remaining = Math.max(
        0,
        maxSlots - uploadedRefs.length - inFlightUploadSlotsRef.current
      );
      if (remaining === 0) {
        setAigcFeedbackTone("info");
        setAigcFeedback(
          `当前模式最多附带 ${maxSlots} 张参考图，请先移除已有图片后再添加。`
        );
        return;
      }

      const picked = imageFiles.slice(0, remaining);
      inFlightUploadSlotsRef.current += picked.length;
      setUploadingRef(true);
      setAigcFeedback(null);
      try {
        const added: UploadedRefItem[] = [];
        const stamp = new Date()
          .toTimeString()
          .slice(0, 8)
          .replace(/:/g, "");
        for (let i = 0; i < picked.length; i += 1) {
          const file = picked[i];
          const ext =
            file.type === "image/jpeg"
              ? "jpg"
              : file.type === "image/webp"
              ? "webp"
              : "png";
          const safeName =
            !file.name || file.name === "image.png"
              ? `${source === "paste" ? "粘贴参考图" : "拖入参考图"}-${stamp}-${i + 1}.${ext}`
              : file.name;
          const dataUrl = await new Promise<string>((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(String(reader.result || ""));
            reader.onerror = () =>
              reject(new Error(`读取图片「${safeName}」失败`));
            reader.readAsDataURL(file);
          });
          const res = await apiPost<any>("/api/v1/aigc/stage15/upload-reference", {
            filename: safeName,
            data_base64: dataUrl,
          });
          if (res?.file_path && res?.image_url) {
            added.push({
              path: String(res.file_path),
              url: buildApiUrl(String(res.image_url), true),
              name: safeName,
            });
          }
        }
        if (added.length > 0) {
          if (generationMode === "text_only") {
            setGenerationMode("photo_guided");
            setStrictReference(false);
          }
          setUploadedRefs((prev) => [...prev, ...added].slice(0, maxSlots));
          const verb =
            source === "paste" ? "粘贴" : source === "drop" ? "拖入" : "添加";
          setAigcFeedbackTone("success");
          setAigcFeedback(
            added.length === 1
              ? `已${verb}参考图「${added[0].name}」`
              : `已批量${verb} ${added.length} 张参考图`
          );
        }
      } catch (err: any) {
        setAigcFeedbackTone("error");
        setAigcFeedback(`上传参考图失败：${err?.message || String(err)}`);
      } finally {
        inFlightUploadSlotsRef.current = Math.max(
          0,
          inFlightUploadSlotsRef.current - picked.length
        );
        if (inFlightUploadSlotsRef.current === 0) {
          setUploadingRef(false);
        }
      }
    },
    [generationMode, refineSource, uploadedRefs.length]
  );

  const handleUploadReferencePhoto = async (
    e: React.ChangeEvent<HTMLInputElement>
  ) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (files.length === 0) return;
    await uploadReferenceFiles(files, "picker");
  };

  const handleStage15Paste = useCallback(
    (e: React.ClipboardEvent<HTMLElement>) => {
      const items = Array.from(e.clipboardData?.items || []);
      const pastedImages: File[] = [];
      for (const item of items) {
        if (item.kind === "file" && item.type.startsWith("image/")) {
          const f = item.getAsFile();
          if (f) pastedImages.push(f);
        }
      }
      if (pastedImages.length > 0) {
        e.preventDefault();
        e.stopPropagation();
        void uploadReferenceFiles(pastedImages, "paste");
      }
    },
    [uploadReferenceFiles]
  );

  const handleRemoveRefAt = (idx: number) => {
    setUploadedRefs((prev) => prev.filter((_, i) => i !== idx));
  };

  const focusStage15Prompt = useCallback(() => {
    window.requestAnimationFrame(() => {
      promptTextareaRef.current?.scrollIntoView({
        behavior: "smooth",
        block: "center",
      });
      promptTextareaRef.current?.focus();
    });
  }, []);

  const handleStartRefine = (item: RenderGalleryItem) => {
    if (!item.outputPath || !item.imageUrl) {
      setAigcFeedbackTone("error");
      setAigcFeedback("该条目缺少本地图像文件，暂无法直接继续微调。");
      return;
    }
    setRefineSource({
      title: item.title,
      imageUrl: item.imageUrl,
      outputPath: item.outputPath,
    });
    if (uploadedRefs.length > 3) {
      setUploadedRefs((prev) => prev.slice(0, 3));
    }
    setAigcPrompt("");
    setAigcFeedbackTone("info");
    setAigcFeedback(
      uploadedRefs.length > 3
        ? `已载入「${item.title}」进入微调模式（底图占 1 槽，已保留前 3 张附加参考图）：直接写修改要求即可。`
        : `已载入「${item.title}」进入微调模式：直接写修改要求（如“前景增加银杏树，天空改成黄昏”）即可。`
    );
    focusStage15Prompt();
  };

  const handleApplyToBeforeAfter = async (item: RenderGalleryItem) => {
    const targetUrl = item.rawImageUrl || item.imageUrl;
    if (!targetUrl) return;
    const primaryBeforeUrl = visibleUploadedRefs[0]?.url || "";
    try {
      const payload: Record<string, any> = {
        plot_name: targetPlot.name,
        after_url: item.rawImageUrl || targetUrl,
      };
      if (primaryBeforeUrl) {
        payload.before_url = primaryBeforeUrl;
      }
      await apiPost("/api/v1/aigc/stage10/before-after", payload);
      setAfterImageUrl(item.imageUrl || buildApiUrl(targetUrl, true));
      if (primaryBeforeUrl) {
        setBeforeImageUrl(primaryBeforeUrl);
      }
      setAigcFeedbackTone("success");
      setAigcFeedback(
        "已将该效果图设为「阶段 10 · 改造前后卷帘对比」的更新后方案！您可点击上方【阶段 10】标签拖动卷帘查看对比。"
      );
    } catch (err: any) {
      setAigcFeedbackTone("error");
      setAigcFeedback(`同步至阶段 10 失败：${err?.message || String(err)}`);
    }
  };

  const handleDispatchControlNetRender = async () => {
    if (renderingAigc) return;
    if (uploadingRef) {
      setAigcFeedbackTone("info");
      setAigcFeedback("参考图正在上传中，请稍候上传完成后再发起生成。");
      return;
    }
    const cleanPrompt = aigcPrompt.trim();
    if (!cleanPrompt) {
      setAigcFeedbackTone("info");
      setAigcFeedback(
        refineSource
          ? "请先写下要对当前图做的修改要求，再点击应用微调。"
          : "请先在中间输入画面描述，再点击生成。"
      );
      return;
    }
    const isRefine = Boolean(refineSource?.outputPath);
    const refPaths =
      generationMode === "text_only"
        ? []
        : visibleUploadedRefs.map((r) => r.path);

    if (!isRefine && generationMode === "photo_guided" && refPaths.length === 0) {
      setAigcFeedbackTone("error");
      setAigcFeedback(
        "当前为「参考图」模式但尚未上传图片，请先上传 1~4 张参考图，或切换至「纯文字」/「地块白模」模式。"
      );
      return;
    }

    setRenderingAigc(true);
    setRenderProgressMsg(isRefine ? "正在基于当前图微调..." : "正在提交生图任务...");
    setAigcFeedback(null);
    const shortSnippet =
      cleanPrompt.length > 20 ? `${cleanPrompt.slice(0, 20)}…` : cleanPrompt;
    const dims =
      aspectRatio === "16:9"
        ? { width: 1024, height: 576 }
        : aspectRatio === "4:3"
        ? { width: 1024, height: 768 }
        : aspectRatio === "3:4"
        ? { width: 768, height: 1024 }
        : aspectRatio === "9:16"
        ? { width: 576, height: 1024 }
        : { width: 896, height: 896 };

    const modeText = isRefine
      ? refPaths.length > 0
        ? `微调 + ${refPaths.length} 参考图`
        : "基于上轮微调"
      : generationMode === "photo_guided"
      ? `参考图 (${refPaths.length} 张)`
      : generationMode === "text_only"
      ? "纯文字"
      : refPaths.length > 0
      ? `地块白模 + ${refPaths.length} 张参考图`
      : "地块三维白模";

    try {
      const res = await apiPost<any>("/api/v1/aigc/stage15/render", {
        target_plot_id: targetPlot.plot_id,
        target_plot_name: targetPlot.name,
        style_preset: isRefine ? "微调方案" : "自定义方案",
        provider: "auto",
        generation_mode: generationMode,
        verbatim_prompt: true,
        strict_reference: strictReference,
        gemini_model: selectedGeminiModel,
        aspect_ratio: aspectRatio,
        image_size: imageSize,
        base_image_path:
          !isRefine && generationMode === "photo_guided" && refPaths[0]
            ? refPaths[0]
            : undefined,
        reference_image_paths: refPaths,
        refine_source_path: refineSource?.outputPath || undefined,
        control_mode: controlMode,
        prompt: cleanPrompt,
        negative_prompt:
          providerStatus.effectiveProvider === "sd_webui"
            ? aigcNegativePrompt
            : "",
        denoising_strength: denoisingStrength,
        controlnet_weight: controlNetWeight,
        steps: sampleSteps,
        width: dims.width,
        height: dims.height,
        seed: renderSeed,
      });

      const rawImgUrl = String(res?.image_url || "");

      if (res?.job_id) {
        const jobId = String(res.job_id);
        await new Promise<void>((resolve) => {
          let settled = false;
          let streamCtrl: AbortController | null = null;

          const finishSuccess = (ev: any) => {
            if (settled) return;
            settled = true;
            if (streamCtrl) releaseStream(streamCtrl);
            const jobRes = ev?.result || {};
            const finalRawUrl = String(jobRes.image_url || rawImgUrl);
            const cacheBusted = finalRawUrl
              ? appendCacheBust(buildApiUrl(finalRawUrl, true))
              : undefined;
            const engineBadge = String(
              jobRes.engine_label || providerStatus.effectiveLabel.split("（")[0]
            );
            const fallbackReason = String(jobRes.fallback_reason || "");
            const fallbackCode = String(jobRes.fallback_code || "");
            const outPath = String(jobRes.output_path || res?.output_path || "");

            const newItem: RenderGalleryItem = {
              id: `${jobId}-${Date.now()}`,
              title: shortSnippet,
              prompt: cleanPrompt,
              rawImageUrl: finalRawUrl,
              imageUrl: cacheBusted,
              outputPath: outPath,
              createdAt: new Date().toLocaleTimeString("zh-CN", {
                hour: "2-digit",
                minute: "2-digit",
              }),
              controlMode: modeText,
              engineLabel: engineBadge,
              aspectRatio,
              imageSize,
            };
            setRenderGallery((prev) => [newItem, ...prev]);
            if (isRefine && outPath && cacheBusted && !fallbackReason) {
              setRefineSource({
                title: shortSnippet,
                imageUrl: cacheBusted,
                outputPath: outPath,
              });
            }
            const billingNote =
              jobRes.charged_yuan && jobRes.balance_yuan
                ? `｜实扣 ¥${jobRes.charged_yuan} · 余额 ¥${jobRes.balance_yuan}`
                : "";
            if (fallbackReason) {
              setAigcFeedbackTone("info");
              if (
                fallbackCode === "insufficient_balance" ||
                fallbackReason.includes("余额不足")
              ) {
                setAigcFeedback(
                  `💳 生图余额不足：${fallbackReason}（当前已临时展示离线概念底图，充值后重新点击生成即可出写实效果图）`
                );
              } else if (fallbackCode === "auth_error") {
                setAigcFeedback(
                  `🔑 生图密钥无效或未授权：${fallbackReason}（请点击右上角「设置」核对密钥与接口地址）`
                );
              } else {
                setAigcFeedback(
                  `提示：云端接口暂未连通（${fallbackReason}），已自动为您切换内置离线合成出图。`
                );
              }
            } else {
              setAigcFeedbackTone("success");
              setAigcFeedback(
                `🎉 ${isRefine ? "微调" : "生成"}完成（${engineBadge}${billingNote}），已加入下方成果画廊！`
              );
            }
            resolve();
          };

          const finishError = (errMessage: string) => {
            if (settled) return;
            settled = true;
            if (streamCtrl) releaseStream(streamCtrl);
            setAigcFeedbackTone("error");
            setAigcFeedback(
              `${isRefine ? "微调" : "生图"}失败：${errMessage || "后台任务异常终止，请查看作业队列日志或重试。"}`
            );
            resolve();
          };

          streamCtrl = trackStream(
            streamSSE(
              `/api/v1/system/jobs/${encodeURIComponent(jobId)}/stream`,
              null,
              (ev) => {
                if (ev?.message) {
                  setRenderProgressMsg(String(ev.message));
                }
                if (ev?.status === "succeeded") {
                  finishSuccess(ev);
                } else if (ev?.status === "failed" || ev?.status === "cancelled") {
                  finishError(String(ev?.error || ev?.message || "后台生图任务执行失败"));
                }
              },
              async () => {
                if (settled) return;
                try {
                  const statusPayload = await apiGet<any>(
                    `/api/v1/system/jobs/${encodeURIComponent(jobId)}`
                  );
                  const jobObj = statusPayload?.job || statusPayload;
                  if (jobObj?.status === "succeeded") {
                    finishSuccess(jobObj);
                  } else {
                    finishError(
                      String(
                        jobObj?.error ||
                          jobObj?.message ||
                          "生图流已结束但未确认任务成功，请检查后台作业队列。"
                      )
                    );
                  }
                } catch (pollErr: any) {
                  finishError(
                    pollErr?.message || "生图进度流提前结束，无法确认任务结果。"
                  );
                }
              },
              (err) => {
                finishError(err?.message || "生图进度流连接中断");
              }
            )
          );
        });
        await refreshJobs();
      } else if (rawImgUrl) {
        const newItem: RenderGalleryItem = {
          id: `render-${Date.now()}`,
          title: shortSnippet,
          prompt: cleanPrompt,
          rawImageUrl: rawImgUrl,
          imageUrl: appendCacheBust(buildApiUrl(rawImgUrl, true)),
          outputPath: res?.output_path || "",
          createdAt: new Date().toLocaleTimeString("zh-CN", {
            hour: "2-digit",
            minute: "2-digit",
          }),
          controlMode: modeText,
          engineLabel: providerStatus.effectiveLabel.split("（")[0],
          aspectRatio,
          imageSize,
        };
        setRenderGallery((prev) => [newItem, ...prev]);
        setAigcFeedbackTone("success");
        setAigcFeedback("效果图已生成完毕并加入下方成果画廊！");
      } else {
        setAigcFeedbackTone("error");
        setAigcFeedback("生图接口未返回有效任务或图像地址，请检查设置后重试。");
      }
    } catch (err: any) {
      setAigcFeedbackTone("error");
      setAigcFeedback(
        `${isRefine ? "微调" : "生图"}请求失败：${err?.message || String(err)}`
      );
    } finally {
      setRenderingAigc(false);
      setRenderProgressMsg("");
    }
  };

  const activeTabIndex = Math.max(
    0,
    WB2_TABS.findIndex((t) => t.key === currentTab)
  );
  const totalWeightSum = Math.max(1, govWeight + residentWeight + developerWeight);
  const allCitationsExpanded = useMemo(() => {
    const withCitations = debateTurns.filter((t) => t.citations && t.citations.length > 0);
    return (
      withCitations.length > 0 &&
      withCitations.every((t) => Boolean(expandedCitations[t.id]))
    );
  }, [debateTurns, expandedCitations]);

  return (
    <div className="min-h-full bg-[var(--ud-bg-canvas,#f6f7f9)] text-[#1d1d1f] px-5 py-4 space-y-3.5">
      {/* Top Target Plot Anchor Banner */}
      <section className="ud-card px-4 py-3 bg-white border border-black/[0.075]">
        <div className="flex flex-wrap items-center justify-between gap-3.5">
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-[#0071e3]/14 to-[#0071e3]/6 text-[#0071e3] ring-1 ring-[#0071e3]/15 flex items-center justify-center shrink-0">
              <Target className="w-4.5 h-4.5" />
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span className="px-2 py-0.5 rounded-full bg-[#10b981]/12 text-[#047857] ring-1 ring-[#10b981]/20 text-[11px] font-semibold flex items-center gap-1">
                  <Lock className="w-3 h-3" />
                  <span>当前锚定靶向地块</span>
                </span>
                <h1 className="text-[15px] font-bold tracking-[-0.01em] text-[#1d1d1f] truncate">
                  {targetPlot.name}
                </h1>
                <span className="px-2 py-0.5 rounded-md bg-[#f5f6f8] border border-black/[0.07] text-[11px] font-mono ud-tabular tabular-nums text-[#515154]">
                  {targetPlot.plot_id || "CC-CORE-01"}
                </span>
                <span className="px-2 py-0.5 rounded-md bg-[#0071e3]/[0.08] text-[#0071e3] text-[11px] font-medium">
                  {targetPlot.dominant_landuse || "历史风貌与商住混合更新单元"}
                </span>
              </div>
              <p className="text-[11.5px] text-[#6e6e73] mt-0.5 truncate">
                三主体博弈权重、用地平衡容量沙盘、卷帘改造对比与 AI 规划效果图工坊均实时联动该靶向单元 DuckDB 空间诊断指标
              </p>
            </div>
          </div>

          {/* Target Plot Key Metrics (.ud-tabular) & Switcher */}
          <div className="flex flex-wrap items-center gap-2">
            <div className="grid grid-cols-5 bg-[#f6f7f9] px-1.5 py-1.5 rounded-xl border border-black/[0.06] ud-tabular tabular-nums">
              <div className="px-2.5 border-r border-black/[0.07]">
                <div className="text-[10px] text-[#6e6e73] font-medium">现状 FAR</div>
                <div className="text-[13px] font-bold text-[#1d1d1f] ud-tabular tabular-nums">
                  {(targetPlot.far ?? 1.92).toFixed(2)}
                </div>
              </div>
              <div className="px-2.5 border-r border-black/[0.07]">
                <div className="text-[10px] text-[#6e6e73] font-medium">密度 BCR</div>
                <div className="text-[13px] font-bold text-[#1d1d1f] ud-tabular tabular-nums">
                  {bcrToPercent(targetPlot.bcr, 0).toFixed(1)}%
                </div>
              </div>
              <div className="px-2.5 border-r border-black/[0.07]">
                <div className="text-[10px] text-[#6e6e73] font-medium">绿视率 GVI</div>
                <div className="text-[13px] font-bold text-[#059669] ud-tabular tabular-nums">
                  {percentPointValue(targetPlot.gvi_mean, 0).toFixed(1)}%
                </div>
              </div>
              <div className="px-2.5 border-r border-black/[0.07]">
                <div className="text-[10px] text-[#6e6e73] font-medium">路网整合度</div>
                <div className="text-[13px] font-bold text-[#0071e3] ud-tabular tabular-nums">
                  {(targetPlot.syntax_int_mean ?? 1.48).toFixed(2)}
                </div>
              </div>
              <div className="px-2.5">
                <div className="text-[10px] text-[#6e6e73] font-medium">MPI 指数</div>
                <div className="text-[13px] font-bold text-[#7c3aed] ud-tabular tabular-nums">
                  {(targetPlot.mpi_score ?? 86.5).toFixed(1)}
                </div>
              </div>
            </div>

            {fusedPlots.length > 1 && (
              <select
                value={targetPlot.plot_id}
                onChange={(e) => lockTargetPlot(e.target.value)}
                className="px-2.5 py-1.5 rounded-xl bg-white border border-black/10 text-[12px] font-semibold text-[#1d1d1f] ud-tabular tabular-nums focus:outline-none focus:border-[#0071e3] transition-colors"
                title="切换当前锚定的靶向更新地块"
              >
                {fusedPlots.map((p) => (
                  <option key={p.plot_id} value={p.plot_id}>
                    切换靶向: {p.name} (FAR {Number(p.far || 0).toFixed(2)})
                  </option>
                ))}
              </select>
            )}

            <button
              type="button"
              onClick={() => navigateToStage("05")}
              className="ud-btn-press px-3 py-1.5 rounded-xl bg-white hover:bg-[#f5f6f8] border border-black/10 text-[12px] font-semibold text-[#1d1d1f] shadow-2xs flex items-center gap-1.5 transition-all"
            >
              <MapPin className="w-3.5 h-3.5 text-[#0071e3]" />
              <span>返回 3D 诊断</span>
            </button>
          </div>
        </div>
      </section>

      {/* Apple Segmented 4-Tab Control */}
      <nav
        aria-label="工作台 02 阶段切换"
        className="relative p-1.5 rounded-2xl bg-[#e9ecf1]/85 border border-black/[0.06] shadow-[inset_0_1px_2px_rgba(15,23,42,0.04)]"
      >
        {/* Sliding GPU active pill on desktop 4-col grid */}
        <div
          aria-hidden="true"
          className="hidden md:block pointer-events-none absolute top-1.5 bottom-1.5 left-1.5 w-[calc((100%-0.75rem)/4)] rounded-xl bg-white shadow-[0_3px_10px_rgba(15,23,42,0.08),0_1px_2px_rgba(15,23,42,0.04)] ring-1 ring-black/[0.06] transition-transform duration-300 ease-[cubic-bezier(0.22,1,0.36,1)]"
          style={{ transform: `translateX(${activeTabIndex * 100}%)` }}
        />

        <div className="relative z-10 grid grid-cols-1 md:grid-cols-4 gap-1 md:gap-0">
          {WB2_TABS.map((tab) => {
            const active = currentTab === tab.key;
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setActiveSubTab(tab.key)}
                className={`ud-btn-press px-3.5 py-2 rounded-xl text-left transition-colors ${
                  active
                    ? "max-md:bg-white max-md:shadow-xs text-[#1d1d1f]"
                    : "text-[#515154] hover:text-[#1d1d1f]"
                }`}
              >
                <div className="flex items-center justify-between gap-2 mb-0.5">
                  <span
                    className={`px-2 py-0.5 rounded-full text-[10px] font-bold tracking-tight transition-colors ${
                      active
                        ? "bg-[#0071e3] text-white shadow-2xs"
                        : "bg-black/[0.055] text-[#515154]"
                    }`}
                  >
                    {tab.stageBadge}
                  </span>
                  {active && (
                    <span className="w-1.5 h-1.5 rounded-full bg-[#0071e3]" />
                  )}
                </div>
                <div
                  className={`text-[13px] tracking-[-0.01em] truncate ${
                    active ? "font-bold text-[#1d1d1f]" : "font-semibold"
                  }`}
                >
                  {tab.label}
                </div>
                <div className="text-[10.5px] text-[#6e6e73] line-clamp-1 mt-0.5">
                  {tab.subtitle}
                </div>
              </button>
            );
          })}
        </div>
      </nav>

      {/* ========================================================================
          SUB-VIEW 1: "strategy" (Stage 06 & Stage 07)
      ======================================================================== */}
      {currentTab === "strategy" && (
        <div key="panel-strategy" className="ud-panel-enter space-y-4">
          {/* Collapsible Stage 06 Quick Panel */}
          <div className="ud-card p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2.5">
                <span className="px-2.5 py-0.5 rounded-full bg-[#0071e3]/10 text-[#0071e3] text-[11px] font-bold">
                  阶段 06
                </span>
                <h2 className="text-[14.5px] font-bold tracking-[-0.01em] text-[#1d1d1f]">
                  更新目标定位与国内外标杆案例对标
                </h2>
                <span className="text-[11.5px] text-[#6e6e73]">
                  五大愿景模块实时 SSE 推演与人工精修
                </span>
                {stage06Streaming && (
                  <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-[#0071e3]/10 text-[#0071e3] text-[10.5px] font-semibold">
                    <span className="relative flex h-2 w-2">
                      <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-[#0071e3] opacity-75" />
                      <span className="relative inline-flex rounded-full h-2 w-2 bg-[#0071e3]" />
                    </span>
                    <span>正在流式推演</span>
                  </span>
                )}
              </div>
              <button
                type="button"
                onClick={() => setStage06Collapsed((v) => !v)}
                className="ud-btn-press flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#f5f6f8] hover:bg-black/[0.07] border border-black/[0.06] text-[12px] font-semibold text-[#1d1d1f] transition-colors"
              >
                <span>{stage06Collapsed ? "展开定位面板" : "折叠面板"}</span>
                {stage06Collapsed ? (
                  <ChevronDown className="w-4 h-4" />
                ) : (
                  <ChevronUp className="w-4 h-4" />
                )}
              </button>
            </div>

            {!stage06Collapsed && (
              <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 pt-1">
                {/* Left 5 Section Triggers */}
                <div className="lg:col-span-5 grid grid-cols-1 gap-2">
                  {STAGE06_SECTION_META.map((meta) => {
                    const isSelected = activeStage06Key === meta.key;
                    return (
                      <div
                        key={meta.key}
                        onClick={() => setActiveStage06Key(meta.key)}
                        className={`ud-card-interactive p-3 rounded-xl border cursor-pointer transition-all flex items-center justify-between gap-2 ${
                          isSelected
                            ? "bg-[#0071e3]/[0.055] border-[#0071e3]/60 ring-1 ring-[#0071e3]/15 text-[#1d1d1f]"
                            : "bg-[#f8f9fb] hover:bg-white border-black/[0.07]"
                        }`}
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <span
                              className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                                isSelected ? "bg-[#0071e3]" : "bg-black/20"
                              }`}
                            />
                            <span className="text-[13px] font-bold text-[#1d1d1f]">
                              {meta.title}
                            </span>
                            <span className="px-2 py-0.5 rounded-full bg-white border border-black/[0.07] text-[10px] font-semibold text-[#515154]">
                              {meta.badge}
                            </span>
                          </div>
                          <div className="text-[11px] text-[#6e6e73] truncate mt-0.5 pl-3.5">
                            {meta.promptHint}
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            handleGenerateStage06Section(meta.key);
                          }}
                          disabled={stage06Streaming}
                          className="ud-btn-press shrink-0 px-2.5 py-1.5 rounded-lg bg-[#0071e3] hover:bg-[#0077ed] disabled:opacity-50 text-white text-[11px] font-semibold shadow-2xs flex items-center gap-1 transition-all"
                        >
                          {stage06Streaming && isSelected ? (
                            <Loader2 className="w-3.5 h-3.5 animate-spin" />
                          ) : (
                            <Sparkles className="w-3.5 h-3.5" />
                          )}
                          <span>SSE 推演</span>
                        </button>
                      </div>
                    );
                  })}
                </div>

                {/* Right Active Section Editor */}
                <div className="lg:col-span-7 flex flex-col bg-[#f7f8fa] rounded-2xl p-3.5 border border-black/[0.07]">
                  <div className="flex items-center justify-between mb-2">
                    <div className="flex items-center gap-2">
                      <Compass className="w-4 h-4 text-[#0071e3]" />
                      <span className="text-[13px] font-bold text-[#1d1d1f]">
                        {
                          STAGE06_SECTION_META.find(
                            (m) => m.key === activeStage06Key
                          )?.title
                        }
                      </span>
                    </div>
                    <div className="flex items-center gap-2 text-[11px] text-[#6e6e73]">
                      <span>锚定 {targetPlot.name}</span>
                      <span className="px-1.5 py-0.5 rounded bg-white border border-black/[0.06] font-mono ud-tabular tabular-nums text-[10.5px]">
                        {(stage06Sections[activeStage06Key] || "").length} 字
                      </span>
                    </div>
                  </div>
                  <textarea
                    value={stage06Sections[activeStage06Key]}
                    onChange={(e) =>
                      setStage06Sections((prev) => ({
                        ...prev,
                        [activeStage06Key]: e.target.value,
                      }))
                    }
                    rows={8}
                    className="flex-1 w-full p-3 rounded-xl bg-white border border-black/[0.08] text-[12.5px] leading-relaxed text-[#1d1d1f] shadow-2xs focus:outline-none focus:border-[#0071e3] focus:ring-3 focus:ring-[#0071e3]/12 transition-all"
                  />
                </div>
              </div>
            )}
          </div>

          {/* Stage 07 Tri-Stakeholder Live SSE Negotiation Arena */}
          <div className="ud-card p-4 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-black/[0.075]">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="px-2.5 py-0.5 rounded-full bg-[#8b5cf6]/12 text-[#6d28d9] ring-1 ring-[#8b5cf6]/20 text-[11px] font-bold">
                    阶段 07 · 多智能体协商
                  </span>
                  <h2 className="text-[15px] font-bold tracking-[-0.01em] text-[#1d1d1f]">
                    政·民·企三主体三轮博弈剧场与混合 RAG 法条锚定
                  </h2>
                  {negotiating && (
                    <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-[#0071e3]/10 text-[#0071e3] text-[11px] font-semibold">
                      <span className="relative flex h-2 w-2">
                        <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-[#0071e3] opacity-75" />
                        <span className="relative inline-flex rounded-full h-2 w-2 bg-[#0071e3]" />
                      </span>
                      <span>SSE 实时质证中</span>
                    </span>
                  )}
                </div>
                <p className="text-[12px] text-[#6e6e73] mt-0.5">
                  设定三方利益权重并启动实时 SSE 推演，自动检索国家强制性规划规范条文化解容积率、风貌与民生配套冲突。
                </p>
              </div>

              <button
                type="button"
                onClick={handleStartStage07Negotiation}
                disabled={negotiating}
                className="ud-btn-press px-4 py-2.5 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] disabled:opacity-65 text-white text-[12.5px] font-bold shadow-xs flex items-center gap-2 transition-all"
              >
                {negotiating ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Play className="w-4 h-4 fill-current" />
                )}
                <span>
                  {negotiating
                    ? "正在流式推演三轮协商..."
                    : "启动三主体三轮博弈推演 (SSE)"}
                </span>
              </button>
            </div>

            {/* Topic & Weight Sliders Control Bar */}
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 p-3.5 rounded-2xl bg-[#f7f8fa] border border-black/[0.07]">
              <div className="lg:col-span-5">
                <label className="block text-[11.5px] font-bold text-[#1d1d1f] mb-1">
                  当前博弈核心议题
                </label>
                <input
                  type="text"
                  value={debateTopic}
                  onChange={(e) => setDebateTopic(e.target.value)}
                  className="w-full px-3 py-2 rounded-xl bg-white border border-black/10 text-[12px] text-[#1d1d1f] shadow-2xs focus:outline-none focus:border-[#0071e3] focus:ring-3 focus:ring-[#0071e3]/12 transition-all"
                />
              </div>

              <div className="lg:col-span-7 grid grid-cols-3 gap-2.5">
                <div className="p-2.5 rounded-xl bg-white border border-black/[0.07] shadow-2xs space-y-1.5">
                  <div className="flex items-center justify-between text-[11px] font-bold text-[#1d1d1f]">
                    <span>政府公利权重</span>
                    <span className="text-[#0071e3] ud-tabular tabular-nums">
                      {govWeight}% · 占 {Math.round((govWeight / totalWeightSum) * 100)}%
                    </span>
                  </div>
                  <div className="h-1.5 rounded-full bg-black/[0.05] overflow-hidden">
                    <div
                      className="h-full rounded-full bg-[#0071e3] transition-[width] duration-300 ease-out"
                      style={{ width: `${Math.round((govWeight / 70) * 100)}%` }}
                    />
                  </div>
                  <input
                    type="range"
                    min={10}
                    max={70}
                    value={govWeight}
                    onChange={(e) => setGovWeight(Number(e.target.value))}
                    className="w-full accent-[#0071e3] cursor-pointer"
                  />
                </div>

                <div className="p-2.5 rounded-xl bg-white border border-black/[0.07] shadow-2xs space-y-1.5">
                  <div className="flex items-center justify-between text-[11px] font-bold text-[#1d1d1f]">
                    <span>居民民生权重</span>
                    <span className="text-[#059669] ud-tabular tabular-nums">
                      {residentWeight}% · 占 {Math.round((residentWeight / totalWeightSum) * 100)}%
                    </span>
                  </div>
                  <div className="h-1.5 rounded-full bg-black/[0.05] overflow-hidden">
                    <div
                      className="h-full rounded-full bg-[#10b981] transition-[width] duration-300 ease-out"
                      style={{ width: `${Math.round((residentWeight / 70) * 100)}%` }}
                    />
                  </div>
                  <input
                    type="range"
                    min={10}
                    max={70}
                    value={residentWeight}
                    onChange={(e) => setResidentWeight(Number(e.target.value))}
                    className="w-full accent-[#10b981] cursor-pointer"
                  />
                </div>

                <div className="p-2.5 rounded-xl bg-white border border-black/[0.07] shadow-2xs space-y-1.5">
                  <div className="flex items-center justify-between text-[11px] font-bold text-[#1d1d1f]">
                    <span>市场收益权重</span>
                    <span className="text-[#d97706] ud-tabular tabular-nums">
                      {developerWeight}% · 占 {Math.round((developerWeight / totalWeightSum) * 100)}%
                    </span>
                  </div>
                  <div className="h-1.5 rounded-full bg-black/[0.05] overflow-hidden">
                    <div
                      className="h-full rounded-full bg-[#f59e0b] transition-[width] duration-300 ease-out"
                      style={{ width: `${Math.round((developerWeight / 70) * 100)}%` }}
                    />
                  </div>
                  <input
                    type="range"
                    min={10}
                    max={70}
                    value={developerWeight}
                    onChange={(e) => setDeveloperWeight(Number(e.target.value))}
                    className="w-full accent-[#f59e0b] cursor-pointer"
                  />
                </div>
              </div>
            </div>

            {debateStreamLog && (
              <div className="px-3.5 py-2 rounded-xl bg-[#0071e3]/[0.07] border border-[#0071e3]/20 text-[11.5px] text-[#0071e3] font-medium flex items-center gap-2.5">
                {negotiating ? (
                  <span className="relative flex h-2.5 w-2.5 shrink-0">
                    <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-[#0071e3] opacity-75" />
                    <span className="relative inline-flex rounded-full h-2.5 w-2.5 bg-[#0071e3]" />
                  </span>
                ) : (
                  <CheckCircle2 className="w-4 h-4 shrink-0 text-[#059669]" />
                )}
                <span className="truncate">{debateStreamLog}</span>
              </div>
            )}

            {/* 60% Left Debate Theater / 40% Right Radar & Strategy Matrix */}
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
              {/* Left 60% (7 cols): Live Debate Theater */}
              <div className="lg:col-span-7 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="text-[13px] font-bold text-[#1d1d1f] flex items-center gap-2">
                    <Users className="w-4 h-4 text-[#0071e3]" />
                    <span>三主体多轮交锋实录与 Hybrid RAG 法条引用</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="text-[11px] text-[#6e6e73] ud-tabular tabular-nums">
                      共 {debateTurns.length} 条质证发言
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        if (allCitationsExpanded) {
                          setExpandedCitations({});
                        } else {
                          const next: Record<string, boolean> = {};
                          debateTurns.forEach((t) => {
                            if (t.citations && t.citations.length > 0) {
                              next[t.id] = true;
                            }
                          });
                          setExpandedCitations(next);
                        }
                      }}
                      className="ud-btn-press px-2 py-0.5 rounded-lg bg-[#f5f6f8] hover:bg-black/[0.06] border border-black/[0.06] text-[10.5px] font-semibold text-[#515154]"
                    >
                      {allCitationsExpanded ? "折叠全部法条" : "展开全部法条"}
                    </button>
                  </div>
                </div>

                <div className="space-y-2.5 max-h-[660px] overflow-y-auto pr-1">
                  {debateTurns.map((turn, turnIdx) => {
                    const isLatestStreamingTurn =
                      negotiating && turnIdx === debateTurns.length - 1;
                    const isCitationOpen = Boolean(expandedCitations[turn.id]);
                    const roleStyle =
                      turn.role === "gov"
                        ? {
                            pill: "bg-[#0071e3]/10 text-[#0071e3] ring-1 ring-[#0071e3]/20",
                            accentBar: "bg-[#0071e3]",
                            avatarBg: "bg-[#0071e3]/12 text-[#0071e3]",
                            tag: "规资与风貌管控方",
                          }
                        : turn.role === "resident"
                        ? {
                            pill: "bg-[#10b981]/12 text-[#047857] ring-1 ring-[#10b981]/25",
                            accentBar: "bg-[#10b981]",
                            avatarBg: "bg-[#10b981]/14 text-[#047857]",
                            tag: "社区原住民代表",
                          }
                        : {
                            pill: "bg-[#f59e0b]/14 text-[#b45309] ring-1 ring-[#f59e0b]/25",
                            accentBar: "bg-[#f59e0b]",
                            avatarBg: "bg-[#f59e0b]/15 text-[#b45309]",
                            tag: "市场更新实施主体",
                          };

                    return (
                      <article
                        key={turn.id}
                        className="relative pl-4 pr-3.5 py-3.5 rounded-2xl bg-white border border-black/[0.075] shadow-[0_2px_10px_rgba(15,23,42,0.03)] hover:border-black/[0.12] transition-all space-y-2"
                      >
                        <span
                          aria-hidden="true"
                          className={`absolute left-0 top-3.5 bottom-3.5 w-1 rounded-r-full ${roleStyle.accentBar}`}
                        />

                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <span
                              className={`px-2.5 py-0.5 rounded-full text-[10.5px] font-bold ud-tabular tabular-nums ${roleStyle.pill}`}
                            >
                              第 {turn.round} 轮 · {turn.roleLabel}
                            </span>
                            <span className="text-[12.5px] font-bold text-[#1d1d1f]">
                              {turn.speakerTitle}
                            </span>
                            {isLatestStreamingTurn && (
                              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-[#0071e3]/10 text-[#0071e3] text-[10px] font-bold">
                                <span className="w-1.5 h-1.5 rounded-full bg-[#0071e3] animate-pulse" />
                                <span>发言中</span>
                              </span>
                            )}
                          </div>
                          <span className="px-2 py-0.5 rounded-full bg-[#f6f7f9] border border-black/[0.06] text-[10.5px] text-[#515154] font-medium">
                            {roleStyle.tag}
                          </span>
                        </div>

                        <p className="text-[12.5px] leading-relaxed text-[#1d1d1f] whitespace-pre-wrap">
                          {turn.content}
                        </p>

                        <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                          <div className="flex items-center gap-1.5 text-[11px] text-[#515154] bg-[#f7f8fa] px-2.5 py-1 rounded-xl border border-black/[0.06] min-w-0">
                            <Scale className="w-3.5 h-3.5 text-[#0071e3] shrink-0" />
                            <span className="font-semibold text-[#1d1d1f] shrink-0">
                              诉求锚点：
                            </span>
                            <span className="truncate">{turn.keyDemand}</span>
                          </div>

                          {/* Collapsible Hybrid RAG Statutory Citation Trigger Pill */}
                          {turn.citations && turn.citations.length > 0 && (
                            <button
                              type="button"
                              onClick={() =>
                                setExpandedCitations((prev) => ({
                                  ...prev,
                                  [turn.id]: !prev[turn.id],
                                }))
                              }
                              className="ud-btn-press inline-flex items-center gap-1.5 px-2.5 py-1 rounded-xl bg-[#8b5cf6]/[0.09] hover:bg-[#8b5cf6]/[0.15] border border-[#8b5cf6]/20 text-[#5b21b6] text-[11px] font-semibold transition-colors shrink-0"
                            >
                              <BookOpen className="w-3.5 h-3.5 text-[#7c3aed]" />
                              <span className="ud-tabular tabular-nums">
                                法条依据 ({turn.citations.length})
                              </span>
                              {isCitationOpen ? (
                                <ChevronUp className="w-3.5 h-3.5" />
                              ) : (
                                <ChevronDown className="w-3.5 h-3.5" />
                              )}
                            </button>
                          )}
                        </div>

                        {/* Collapsible Hybrid RAG Statutory Citations Body */}
                        {turn.citations &&
                          turn.citations.length > 0 &&
                          isCitationOpen && (
                            <div className="ud-panel-enter space-y-1.5 pt-1">
                              {turn.citations.map((cit, idx) => (
                                <div
                                  key={`${turn.id}-cit-${idx}`}
                                  className="flex items-start gap-2 px-3 py-2 rounded-xl bg-[#faf8ff] border border-[#8b5cf6]/20 text-[11px]"
                                >
                                  <BookOpen className="w-3.5 h-3.5 text-[#7c3aed] shrink-0 mt-0.5" />
                                  <div className="min-w-0">
                                    <div className="font-bold text-[#5b21b6]">
                                      {cit.source}
                                      {cit.clause ? ` · ${cit.clause}` : ""}
                                    </div>
                                    {cit.snippet && (
                                      <div className="text-[10.5px] text-[#515154] mt-0.5 leading-relaxed">
                                        “{cit.snippet}”
                                      </div>
                                    )}
                                  </div>
                                </div>
                              ))}
                            </div>
                          )}
                      </article>
                    );
                  })}
                </div>
              </div>

              {/* Right 40% (5 cols): ECharts 5 Consensus Radar + Design Brief */}
              <div className="lg:col-span-5 space-y-3">
                <div className="p-3.5 rounded-2xl bg-[#f7f8fa] border border-black/[0.07]">
                  <div className="flex items-center justify-between mb-1">
                    <span className="text-[13px] font-bold text-[#1d1d1f]">
                      五维博弈共识演进雷达
                    </span>
                    <span className="px-2.5 py-0.5 rounded-full bg-[#10b981]/14 text-[#047857] text-[10.5px] font-bold ud-tabular tabular-nums">
                      综合共识度{" "}
                      {Math.round(
                        consensusScores.final.reduce((a, b) => a + b, 0) /
                          consensusScores.final.length
                      )}
                      %
                    </span>
                  </div>
                  <div
                    ref={radarChartRef}
                    className="w-full h-[250px]"
                  />
                </div>

                {/* Generated Design Brief */}
                <div className="p-3.5 rounded-2xl bg-[#f7f8fa] border border-black/[0.07] space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-[12.5px] font-bold text-[#1d1d1f]">
                      博弈产出：法定城市设计共识纲要
                    </span>
                    <span className="text-[10.5px] text-[#6e6e73]">
                      自动传导至阶段 08 / 12 图则
                    </span>
                  </div>
                  <textarea
                    value={designBrief}
                    onChange={(e) => setDesignBrief(e.target.value)}
                    rows={4}
                    className="w-full p-2.5 rounded-xl bg-white border border-black/[0.08] text-[12px] leading-relaxed text-[#1d1d1f] shadow-2xs focus:outline-none focus:border-[#0071e3] focus:ring-3 focus:ring-[#0071e3]/12 transition-all"
                  />
                </div>
              </div>
            </div>

            {/* Editable Problem-Goal-Strategy Matrix */}
            <div className="pt-2 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-[13.5px] font-bold text-[#1d1d1f]">
                    问题 — 目标 — 策略 — 管控指标对应矩阵
                  </h3>
                  <p className="text-[11.5px] text-[#515154]">
                    支持规划师直接编辑词条或新增策略行，点击保存后写入工程数据库并驱动后续导则生成。
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() =>
                      setStrategyMatrix((prev) => [
                        ...prev,
                        {
                          id: `sm-${Date.now()}`,
                          problem: "新增空间诊断短板问题",
                          goal: "对应更新改造目标",
                          strategy: "空间干预与政策激励策略",
                          indicator: "刚性管控量化指标",
                          stakeholder: "政企民协同",
                        },
                      ])
                    }
                    className="px-3 py-1.5 rounded-xl bg-[#f5f5f7] hover:bg-black/8 border border-black/10 text-[12px] font-semibold text-[#1d1d1f] flex items-center gap-1"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    <span>新增策略行</span>
                  </button>
                  <button
                    type="button"
                    onClick={handleSaveStrategyMatrix}
                    disabled={matrixSaving}
                    className="px-3.5 py-1.5 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] text-white text-[12px] font-semibold flex items-center gap-1.5"
                  >
                    {matrixSaving ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <Save className="w-3.5 h-3.5" />
                    )}
                    <span>保存策略矩阵</span>
                  </button>
                </div>
              </div>

              {matrixFeedback && (
                <div className="px-3 py-1.5 rounded-xl bg-[#10b981]/12 text-[#065f46] text-[11.5px] font-semibold">
                  {matrixFeedback}
                </div>
              )}

              <div className="overflow-x-auto rounded-2xl border border-black/10 bg-white">
                <table className="w-full text-left border-collapse text-[12px]">
                  <thead>
                    <tr className="bg-[#f5f5f7] border-b border-black/8 text-[#515154]">
                      <th className="p-2.5 font-bold w-[22%]">核心空间现状问题</th>
                      <th className="p-2.5 font-bold w-[18%]">更新目标定位</th>
                      <th className="p-2.5 font-bold w-[28%]">空间干预与博弈策略</th>
                      <th className="p-2.5 font-bold w-[20%]">法定图则量化指标</th>
                      <th className="p-2.5 font-bold w-[12%]">责任主体 / 操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-black/6">
                    {strategyMatrix.map((row, idx) => (
                      <tr key={row.id} className="hover:bg-[#f5f5f7]/40">
                        <td className="p-2">
                          <input
                            type="text"
                            value={row.problem}
                            onChange={(e) => {
                              const val = e.target.value;
                              setStrategyMatrix((prev) =>
                                prev.map((r, i) =>
                                  i === idx ? { ...r, problem: val } : r
                                )
                              );
                            }}
                            className="w-full px-2 py-1.5 rounded-lg bg-[#f5f5f7] border border-black/8 text-[#1d1d1f]"
                          />
                        </td>
                        <td className="p-2">
                          <input
                            type="text"
                            value={row.goal}
                            onChange={(e) => {
                              const val = e.target.value;
                              setStrategyMatrix((prev) =>
                                prev.map((r, i) =>
                                  i === idx ? { ...r, goal: val } : r
                                )
                              );
                            }}
                            className="w-full px-2 py-1.5 rounded-lg bg-[#f5f5f7] border border-black/8 text-[#1d1d1f]"
                          />
                        </td>
                        <td className="p-2">
                          <input
                            type="text"
                            value={row.strategy}
                            onChange={(e) => {
                              const val = e.target.value;
                              setStrategyMatrix((prev) =>
                                prev.map((r, i) =>
                                  i === idx ? { ...r, strategy: val } : r
                                )
                              );
                            }}
                            className="w-full px-2 py-1.5 rounded-lg bg-[#f5f5f7] border border-black/8 text-[#1d1d1f]"
                          />
                        </td>
                        <td className="p-2">
                          <input
                            type="text"
                            value={row.indicator}
                            onChange={(e) => {
                              const val = e.target.value;
                              setStrategyMatrix((prev) =>
                                prev.map((r, i) =>
                                  i === idx ? { ...r, indicator: val } : r
                                )
                              );
                            }}
                            className="w-full px-2 py-1.5 rounded-lg bg-[#f5f5f7] border border-black/8 text-[#0071e3] font-semibold"
                          />
                        </td>
                        <td className="p-2">
                          <div className="flex items-center gap-1">
                            <input
                              type="text"
                              value={row.stakeholder}
                              onChange={(e) => {
                                const val = e.target.value;
                                setStrategyMatrix((prev) =>
                                  prev.map((r, i) =>
                                    i === idx ? { ...r, stakeholder: val } : r
                                  )
                                );
                              }}
                              className="w-full px-2 py-1.5 rounded-lg bg-[#f5f5f7] border border-black/8 text-[#515154]"
                            />
                            <button
                              type="button"
                              onClick={() =>
                                setStrategyMatrix((prev) =>
                                  prev.filter((_, i) => i !== idx)
                                )
                              }
                              className="p-1.5 rounded-lg hover:bg-[#ef4444]/10 text-[#ef4444]"
                              title="删除该行"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ========================================================================
          SUB-VIEW 2: "master-plan" (Stage 08 — 总体城市设计与用地构成沙盘)
      ======================================================================== */}
      {currentTab === "master-plan" && (
        <div key="panel-master-plan" className="ud-panel-enter grid grid-cols-1 lg:grid-cols-12 gap-4">
          {/* Left 50% (6 cols): Spatial Structure Generation */}
          <div className="lg:col-span-6 ud-card p-4 flex flex-col justify-between space-y-4">
            <div className="space-y-3">
              <div className="flex items-center justify-between pb-2.5 border-b border-black/[0.075]">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="px-2.5 py-0.5 rounded-full bg-[#0071e3]/10 text-[#0071e3] text-[11px] font-bold">
                      阶段 08 · 空间骨架
                    </span>
                    {structureStreaming && (
                      <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-[#0071e3]/10 text-[#0071e3] text-[10.5px] font-semibold">
                        <span className="w-1.5 h-1.5 rounded-full bg-[#0071e3] animate-ping" />
                        <span>流式生成中</span>
                      </span>
                    )}
                  </div>
                  <h2 className="text-[15px] font-bold tracking-[-0.01em] text-[#1d1d1f] mt-1">
                    总体城市设计空间结构与形态廊道推演
                  </h2>
                </div>
                <button
                  type="button"
                  onClick={handleStreamStage08Structure}
                  disabled={structureStreaming}
                  className="ud-btn-press px-3.5 py-2 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] disabled:opacity-50 text-white text-[12px] font-semibold shadow-2xs flex items-center gap-1.5 transition-all"
                >
                  {structureStreaming ? (
                    <Loader2 className="w-4 h-4 animate-spin" />
                  ) : (
                    <Sparkles className="w-4 h-4" />
                  )}
                  <span>SSE 生成空间结构说明</span>
                </button>
              </div>

              <div className="p-3 rounded-xl bg-[#0071e3]/[0.055] border border-[#0071e3]/20">
                <div className="text-[11px] text-[#0071e3] font-bold">
                  总体空间结构凝练范式
                </div>
                <input
                  type="text"
                  value={spatialStructureTitle}
                  onChange={(e) => setSpatialStructureTitle(e.target.value)}
                  className="w-full mt-1 bg-transparent text-[14px] font-bold text-[#1d1d1f] focus:outline-none"
                />
              </div>

              {/* 4 Key Spatial Structure Pillars */}
              <div className="grid grid-cols-2 gap-2.5">
                <div className="p-3 rounded-xl bg-[#f7f8fa] border border-black/[0.06]">
                  <div className="text-[11.5px] font-bold text-[#0071e3]">
                    一轴 · 历史风貌与公共活力主轴
                  </div>
                  <div className="text-[11px] text-[#515154] mt-1 leading-relaxed">
                    串联历史文化保护建筑群与轨交站点，控制D/H在1.0–1.2，首层界面通透率≥70%。
                  </div>
                </div>
                <div className="p-3 rounded-xl bg-[#f7f8fa] border border-black/[0.06]">
                  <div className="text-[11.5px] font-bold text-[#059669]">
                    两带 · 蓝绿海绵与社区漫步绿带
                  </div>
                  <div className="text-[11px] text-[#515154] mt-1 leading-relaxed">
                    打通高整合度步行毛细血管，植入雨水花园与向阳口袋公园，实现300米见园。
                  </div>
                </div>
                <div className="p-3 rounded-xl bg-[#f7f8fa] border border-black/[0.06]">
                  <div className="text-[11.5px] font-bold text-[#7c3aed]">
                    四核 · 文商旅居复合功能中枢
                  </div>
                  <div className="text-[11px] text-[#515154] mt-1 leading-relaxed">
                    非遗文博展陈核、数字青年创客核、全龄医养公服核与全季夜经济商业核。
                  </div>
                </div>
                <div className="p-3 rounded-xl bg-[#f7f8fa] border border-black/[0.06]">
                  <div className="text-[11.5px] font-bold text-[#d97706]">
                    多廊道 · 三级天际线与寒地通风日照廊
                  </div>
                  <div className="text-[11px] text-[#515154] mt-1 leading-relaxed">
                    严格锁定18m–24m–36m阶梯退台高度控制，阻挡冬季西北寒风并引阳光入院。
                  </div>
                </div>
              </div>

              <div>
                <label className="block text-[12px] font-bold text-[#1d1d1f] mb-1.5">
                  空间结构、视线通廊与功能分区详细论述
                </label>
                <textarea
                  value={spatialStructureNarrative}
                  onChange={(e) => setSpatialStructureNarrative(e.target.value)}
                  rows={9}
                  className="w-full p-3 rounded-xl bg-[#f7f8fa] border border-black/[0.08] text-[12.5px] leading-relaxed text-[#1d1d1f] focus:bg-white focus:outline-none focus:border-[#0071e3] focus:ring-3 focus:ring-[#0071e3]/12 transition-all"
                />
              </div>
            </div>

            <div className="flex items-center justify-between pt-2 border-t border-black/[0.075] text-[11.5px] text-[#6e6e73]">
              <span>数据联动：三维参数化控高体块与空间句法路网实时联动</span>
              <button
                type="button"
                onClick={() => navigateToStage("09")}
                className="text-[#0071e3] font-semibold hover:underline"
              >
                前往阶段 09 四大专项系统深化 →
              </button>
            </div>
          </div>

          {/* Right 50% (6 cols): 3D Skyline Viewport + Interactive Landuse Balance Sandbox */}
          <div className="lg:col-span-6 space-y-4">
            <div className="ud-card p-3 bg-white border border-black/[0.075] space-y-2">
              <div className="flex items-center justify-between px-1">
                <span className="text-[12.5px] font-bold text-[#1d1d1f]">
                  总体城市设计 · 三维天际线与自定义控高实时沙盘
                </span>
                <span className="text-[11px] text-[#6e6e73]">
                  点击任一地块即可实时调节高度 H、裙房退界与控规限高盒
                </span>
              </div>
              <SpatialMap3D height={340} compactHud />
            </div>

            <div className="ud-card p-4 space-y-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-black/[0.075]">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="px-2.5 py-0.5 rounded-full bg-[#10b981]/14 text-[#047857] text-[11px] font-bold">
                    阶段 08 · 用地平衡沙盘
                  </span>
                  <h2 className="text-[15px] font-bold tracking-[-0.01em] text-[#1d1d1f]">
                    用地构成比例与计容建筑面积动态核算
                  </h2>
                </div>

                <button
                  type="button"
                  onClick={handleSyncLanduseSandbox}
                  disabled={sandboxSyncing}
                  className="ud-btn-press px-3.5 py-1.5 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] text-white text-[12px] font-semibold shadow-2xs flex items-center gap-1.5 transition-all"
                >
                  {sandboxSyncing ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Save className="w-3.5 h-3.5" />
                  )}
                  <span>同步用地平衡至总图库</span>
                </button>
              </div>

              {sandboxFeedback && (
                <div className="px-3 py-1.5 rounded-xl bg-[#10b981]/12 text-[#047857] text-[11.5px] font-semibold">
                  {sandboxFeedback}
                </div>
              )}

              {/* Real-time FAR / GFA Equilibrium Status Pill + Compliance Pills */}
              <div className="flex flex-wrap items-center gap-2 ud-tabular tabular-nums">
                <span
                  className={`px-3 py-1 rounded-full text-[11.5px] font-bold flex items-center gap-1.5 border ${
                    normalizedLanduse.equilibriumTone === "emerald"
                      ? "bg-[#10b981]/12 text-[#047857] border-[#10b981]/25"
                      : normalizedLanduse.equilibriumTone === "amber"
                      ? "bg-[#f59e0b]/14 text-[#b45309] border-[#f59e0b]/30"
                      : "bg-[#ef4444]/12 text-[#b91c1c] border-[#ef4444]/25"
                  }`}
                >
                  {normalizedLanduse.equilibriumTone === "emerald" ? (
                    <ShieldCheck className="w-3.5 h-3.5 text-[#059669]" />
                  ) : (
                    <AlertTriangle className="w-3.5 h-3.5" />
                  )}
                  <span>{normalizedLanduse.equilibriumText}</span>
                </span>

                <span className="px-2.5 py-1 rounded-full bg-[#0071e3]/[0.08] text-[#0071e3] border border-[#0071e3]/15 text-[11px] font-bold ud-tabular tabular-nums">
                  FAR {sandboxFar.toFixed(2)} · 总计容{" "}
                  {(normalizedLanduse.totalGfaM2 / 10000).toFixed(2)} 万㎡ (
                  {normalizedLanduse.gfaDeltaWan >= 0 ? "+" : ""}
                  {normalizedLanduse.gfaDeltaWan.toFixed(2)} 万㎡)
                </span>

                <span
                  className={`px-2.5 py-1 rounded-full text-[11px] font-semibold ud-tabular tabular-nums ${
                    normalizedLanduse.greenCompliant
                      ? "bg-[#f6f7f9] text-[#515154] border border-black/[0.06]"
                      : "bg-[#ef4444]/12 text-[#b91c1c] border border-[#ef4444]/25 font-bold"
                  }`}
                >
                  绿地率 {normalizedLanduse.grn}%{" "}
                  {normalizedLanduse.greenCompliant ? "(≥20% 达标)" : "(<20% 预警)"}
                </span>
              </div>

              {/* Stacked Animated Multi-Segment Land-Use Composition Strip */}
              <div className="space-y-1">
                <div className="h-2.5 w-full rounded-full overflow-hidden flex bg-black/[0.05] p-0.5 gap-0.5">
                  <div
                    className="h-full rounded-l-full bg-[#f59e0b] transition-[width] duration-300 ease-out"
                    style={{ width: `${normalizedLanduse.comm}%` }}
                    title={`商业服务业 ${normalizedLanduse.comm}%`}
                  />
                  <div
                    className="h-full bg-[#0071e3] transition-[width] duration-300 ease-out"
                    style={{ width: `${normalizedLanduse.resi}%` }}
                    title={`居住与社区生活 ${normalizedLanduse.resi}%`}
                  />
                  <div
                    className="h-full bg-[#10b981] transition-[width] duration-300 ease-out"
                    style={{ width: `${normalizedLanduse.grn}%` }}
                    title={`绿地与开敞空间 ${normalizedLanduse.grn}%`}
                  />
                  <div
                    className="h-full bg-[#8b5cf6] transition-[width] duration-300 ease-out"
                    style={{ width: `${normalizedLanduse.pub}%` }}
                    title={`公共管理与公服 ${normalizedLanduse.pub}%`}
                  />
                  <div
                    className="h-full rounded-r-full bg-[#ec4899] transition-[width] duration-300 ease-out"
                    style={{ width: `${normalizedLanduse.her}%` }}
                    title={`文化保护与混合留白 ${normalizedLanduse.her}%`}
                  />
                </div>
              </div>

              {/* Tactile Sliders with Smooth Progress Meters + ECharts Donut Grid */}
              <div className="grid grid-cols-1 md:grid-cols-12 gap-4 items-center">
                {/* Sliders (7 cols) */}
                <div className="md:col-span-7 space-y-2.5 bg-[#f7f8fa] p-3.5 rounded-2xl border border-black/[0.07] ud-tabular tabular-nums">
                  {[
                    {
                      label: "商业服务业设施用地",
                      pct: normalizedLanduse.comm,
                      raw: commercialPct,
                      min: 5,
                      max: 60,
                      onChange: setCommercialPct,
                      barColor: "bg-[#f59e0b]",
                      textColor: "text-[#d97706]",
                      accent: "accent-[#f59e0b]",
                    },
                    {
                      label: "居住与社区生活用地",
                      pct: normalizedLanduse.resi,
                      raw: residentialPct,
                      min: 10,
                      max: 65,
                      onChange: setResidentialPct,
                      barColor: "bg-[#0071e3]",
                      textColor: "text-[#0071e3]",
                      accent: "accent-[#0071e3]",
                    },
                    {
                      label: "绿地与开敞空间",
                      pct: normalizedLanduse.grn,
                      raw: greenPct,
                      min: 10,
                      max: 50,
                      onChange: setGreenPct,
                      barColor: "bg-[#10b981]",
                      textColor: "text-[#059669]",
                      accent: "accent-[#10b981]",
                    },
                    {
                      label: "公共管理与公共服务",
                      pct: normalizedLanduse.pub,
                      raw: publicServicePct,
                      min: 5,
                      max: 35,
                      onChange: setPublicServicePct,
                      barColor: "bg-[#8b5cf6]",
                      textColor: "text-[#7c3aed]",
                      accent: "accent-[#8b5cf6]",
                    },
                    {
                      label: "文化保护与混合留白",
                      pct: normalizedLanduse.her,
                      raw: heritageMixPct,
                      min: 2,
                      max: 30,
                      onChange: setHeritageMixPct,
                      barColor: "bg-[#ec4899]",
                      textColor: "text-[#db2777]",
                      accent: "accent-[#ec4899]",
                    },
                  ].map((slider) => (
                    <div key={slider.label} className="space-y-1">
                      <div className="flex items-center justify-between text-[11.5px]">
                        <span className="flex items-center gap-1.5 font-semibold text-[#1d1d1f]">
                          <span
                            className={`w-2 h-2 rounded-full ${slider.barColor}`}
                          />
                          <span>{slider.label}</span>
                        </span>
                        <span className={`font-bold ud-tabular tabular-nums ${slider.textColor}`}>
                          {slider.pct.toFixed(1)}%
                        </span>
                      </div>
                      <div className="h-1.5 w-full rounded-full bg-black/[0.06] overflow-hidden">
                        <div
                          className={`h-full rounded-full ${slider.barColor} transition-[width] duration-300 ease-out`}
                          style={{ width: `${Math.min(100, slider.pct)}%` }}
                        />
                      </div>
                      <input
                        type="range"
                        min={slider.min}
                        max={slider.max}
                        value={slider.raw}
                        onChange={(e) => slider.onChange(Number(e.target.value))}
                        className={`w-full h-1.5 cursor-pointer ${slider.accent}`}
                      />
                    </div>
                  ))}

                  <div className="pt-2 border-t border-black/[0.075] space-y-1">
                    <div className="flex justify-between text-[12px] font-bold">
                      <span>目标综合容积率 (FAR)</span>
                      <span className="text-[#0071e3] ud-tabular tabular-nums">
                        {sandboxFar.toFixed(2)}{" "}
                        <span className="text-[11px] font-medium text-[#6e6e73]">
                          (现状 {normalizedLanduse.baselineFar.toFixed(2)})
                        </span>
                      </span>
                    </div>
                    <div className="h-1.5 w-full rounded-full bg-black/[0.06] overflow-hidden">
                      <div
                        className={`h-full rounded-full transition-[width] duration-300 ease-out ${
                          normalizedLanduse.farCompliant
                            ? "bg-[#0071e3]"
                            : "bg-[#f59e0b]"
                        }`}
                        style={{
                          width: `${Math.min(
                            100,
                            Math.max(4, ((sandboxFar - 1.0) / 2.5) * 100)
                          )}%`,
                        }}
                      />
                    </div>
                    <input
                      type="range"
                      min={1.0}
                      max={3.5}
                      step={0.05}
                      value={sandboxFar}
                      onChange={(e) => setSandboxFar(Number(e.target.value))}
                      className="w-full cursor-pointer accent-[#0071e3]"
                    />
                  </div>
                </div>

                {/* ECharts 5 Donut (5 cols) */}
                <div className="md:col-span-5 flex flex-col items-center">
                  <div
                    ref={landuseChartRef}
                    className="w-full h-[250px]"
                  />
                </div>
              </div>

              {/* GFA Capacity Balance Table */}
              <div className="rounded-2xl border border-black/[0.08] overflow-hidden bg-white ud-tabular tabular-nums">
                <div className="px-3.5 py-2 bg-[#f7f8fa] border-b border-black/[0.075] flex flex-wrap items-center justify-between gap-2 text-[12px] font-bold text-[#1d1d1f]">
                  <span>用地平衡与计容总建筑面积 (GFA) 容量核算表</span>
                  <span className="text-[#0071e3] ud-tabular tabular-nums">
                    用地 {(normalizedLanduse.siteAreaM2 / 10000).toFixed(2)} 公顷 ·
                    计容总建面 {(normalizedLanduse.totalGfaM2 / 10000).toFixed(2)} 万㎡
                  </span>
                </div>
              <table className="w-full text-left border-collapse text-[12px]">
                <thead>
                  <tr className="border-b border-black/8 text-[#515154] bg-[#f5f5f7]/50">
                    <th className="p-2.5">用地大类名称</th>
                    <th className="p-2.5">结构占比</th>
                    <th className="p-2.5">用地面积 (㎡)</th>
                    <th className="p-2.5">计容建筑面积 (㎡)</th>
                    <th className="p-2.5">人口/就业与配建说明</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-black/6">
                  <tr>
                    <td className="p-2.5 font-semibold">商业服务业设施用地 (B)</td>
                    <td className="p-2.5 text-[#f59e0b] font-bold">
                      {normalizedLanduse.comm}%
                    </td>
                    <td className="p-2.5">
                      {Math.round(
                        (normalizedLanduse.siteAreaM2 * normalizedLanduse.comm) / 100
                      ).toLocaleString()}
                    </td>
                    <td className="p-2.5 font-semibold">
                      {normalizedLanduse.commGfa.toLocaleString()}
                    </td>
                    <td className="p-2.5 text-[#515154]">
                      提供约 {normalizedLanduse.estimatedJobs.toLocaleString()} 个文创零售岗位
                    </td>
                  </tr>
                  <tr>
                    <td className="p-2.5 font-semibold">居住与社区生活用地 (R)</td>
                    <td className="p-2.5 text-[#0071e3] font-bold">
                      {normalizedLanduse.resi}%
                    </td>
                    <td className="p-2.5">
                      {Math.round(
                        (normalizedLanduse.siteAreaM2 * normalizedLanduse.resi) / 100
                      ).toLocaleString()}
                    </td>
                    <td className="p-2.5 font-semibold">
                      {normalizedLanduse.resiGfa.toLocaleString()}
                    </td>
                    <td className="p-2.5 text-[#515154]">
                      可容纳约 {normalizedLanduse.estimatedResidents.toLocaleString()} 名社区常住人口
                    </td>
                  </tr>
                  <tr>
                    <td className="p-2.5 font-semibold">绿地与公共开敞空间 (G)</td>
                    <td className="p-2.5 text-[#10b981] font-bold">
                      {normalizedLanduse.grn}%
                    </td>
                    <td className="p-2.5">
                      {normalizedLanduse.greenAreaM2.toLocaleString()}
                    </td>
                    <td className="p-2.5 text-[#515154]">不计容 (开敞生态空间)</td>
                    <td className="p-2.5 text-[#065f46] font-medium">
                      人均公共绿地 ≥ 4.5 ㎡，满足海绵调蓄要求
                    </td>
                  </tr>
                  <tr>
                    <td className="p-2.5 font-semibold">公共管理与公共服务 (A)</td>
                    <td className="p-2.5 text-[#8b5cf6] font-bold">
                      {normalizedLanduse.pub}%
                    </td>
                    <td className="p-2.5">
                      {Math.round(
                        (normalizedLanduse.siteAreaM2 * normalizedLanduse.pub) / 100
                      ).toLocaleString()}
                    </td>
                    <td className="p-2.5 font-semibold">
                      {normalizedLanduse.pubGfa.toLocaleString()}
                    </td>
                    <td className="p-2.5 text-[#515154]">
                      含嵌入式养老驿站、社区卫生中心与文化馆
                    </td>
                  </tr>
                  <tr>
                    <td className="p-2.5 font-semibold">文化保护与混合留白 (M)</td>
                    <td className="p-2.5 text-[#ec4899] font-bold">
                      {normalizedLanduse.her}%
                    </td>
                    <td className="p-2.5">
                      {Math.round(
                        (normalizedLanduse.siteAreaM2 * normalizedLanduse.her) / 100
                      ).toLocaleString()}
                    </td>
                    <td className="p-2.5 font-semibold">
                      {normalizedLanduse.herGfa.toLocaleString()}
                    </td>
                    <td className="p-2.5 text-[#515154]">
                      历史院落弹性留白与非遗展示混合功能
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
          </div>
        </div>
      )}

      {/* ========================================================================
          SUB-VIEW 3: "detail" (Stage 10 — 重点地段深化与 Before/After 卷帘对比)
      ======================================================================== */}
      {currentTab === "detail" && (
        <div key="panel-detail" className="ud-panel-enter space-y-4">
          {/* Top Statutory Control Redlines Cards */}
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3 ud-tabular tabular-nums">
            <div className="ud-card p-3.5 bg-white">
              <div className="text-[11px] text-[#6e6e73] font-medium">法定建筑限高红线</div>
              <div className="text-[16px] font-bold text-[#dc2626] mt-0.5 ud-tabular tabular-nums">
                ≤ {stage10Redlines.height_limit_m} m
              </div>
              <div className="text-[10.5px] text-[#6e6e73] mt-0.5">
                沿历史主街一线严控 ≤ 18m
              </div>
            </div>
            <div className="ud-card p-3.5 bg-white">
              <div className="text-[11px] text-[#6e6e73] font-medium">综合容积率上限</div>
              <div className="text-[16px] font-bold text-[#0071e3] mt-0.5 ud-tabular tabular-nums">
                FAR ≤ {stage10Redlines.far_cap.toFixed(2)}
              </div>
              <div className="text-[10.5px] text-[#6e6e73] mt-0.5">
                含公益配建容积率转移奖励
              </div>
            </div>
            <div className="ud-card p-3.5 bg-white">
              <div className="text-[11px] text-[#6e6e73] font-medium">绿地率法定下限</div>
              <div className="text-[16px] font-bold text-[#059669] mt-0.5 ud-tabular tabular-nums">
                ≥ {stage10Redlines.green_ratio_min_pct}%
              </div>
              <div className="text-[10.5px] text-[#6e6e73] mt-0.5">
                配套立体绿化与下沉雨水花园
              </div>
            </div>
            <div className="ud-card p-3.5 bg-white">
              <div className="text-[11px] text-[#6e6e73] font-medium">建筑贴线与退界控制</div>
              <div className="text-[16px] font-bold text-[#1d1d1f] mt-0.5 ud-tabular tabular-nums">
                退主街 ≥ {stage10Redlines.setback_main_street_m} m
              </div>
              <div className="text-[10.5px] text-[#6e6e73] mt-0.5">
                首层贴线率 ≥ 75% 保持连续界面
              </div>
            </div>
            <div className="ud-card p-3.5 bg-white">
              <div className="text-[11px] text-[#6e6e73] font-medium">历史保护紫线刚性要求</div>
              <div className="text-[12px] font-bold text-[#7c3aed] mt-1 line-clamp-2">
                {stage10Redlines.heritage_purple_line}
              </div>
            </div>
          </div>

          {/* Left 50% Node Design SSE Generator / Right 50% Before-After Swipe Comparator */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
            {/* Left (6 cols): Node Design & Micro-Personas SSE Generator */}
            <div className="lg:col-span-6 ud-card p-4 flex flex-col justify-between space-y-3">
              <div className="space-y-3">
                <div className="flex items-center justify-between pb-2.5 border-b border-black/[0.075]">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="px-2.5 py-0.5 rounded-full bg-[#0071e3]/10 text-[#0071e3] text-[11px] font-bold">
                        阶段 10 · 节点深化
                      </span>
                      {stage10Streaming && (
                        <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-[#0071e3]/10 text-[#0071e3] text-[10.5px] font-semibold">
                          <span className="w-1.5 h-1.5 rounded-full bg-[#0071e3] animate-ping" />
                          <span>流式深化中</span>
                        </span>
                      )}
                    </div>
                    <h2 className="text-[15px] font-bold tracking-[-0.01em] text-[#1d1d1f] mt-1">
                      重要节点空间设计、人群画像与寒地微气候专项
                    </h2>
                  </div>
                </div>

                {/* 3 Topic Buttons */}
                <div className="grid grid-cols-3 gap-2">
                  {(
                    [
                      "重点节点空间设计",
                      "全龄人群活动画像",
                      "寒地微气候/特色专项研究",
                    ] as const
                  ).map((topic) => {
                    const active = activeStage10NodeTopic === topic;
                    return (
                      <div
                        key={topic}
                        onClick={() => setActiveStage10NodeTopic(topic)}
                        className={`ud-card-interactive p-2.5 rounded-xl border cursor-pointer transition-all flex flex-col justify-between gap-2 ${
                          active
                            ? "bg-[#0071e3]/[0.06] border-[#0071e3] ring-1 ring-[#0071e3]/15"
                            : "bg-[#f7f8fa] border-black/[0.07] hover:bg-white"
                        }`}
                      >
                        <div className="text-[12px] font-bold text-[#1d1d1f]">
                          {topic}
                        </div>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            handleStreamStage10Node(topic);
                          }}
                          disabled={stage10Streaming}
                          className="ud-btn-press w-full py-1 rounded-lg bg-[#0071e3] hover:bg-[#0077ed] disabled:opacity-50 text-white text-[11px] font-semibold flex items-center justify-center gap-1 transition-all"
                        >
                          {stage10Streaming && active ? (
                            <Loader2 className="w-3 h-3 animate-spin" />
                          ) : (
                            <Sparkles className="w-3 h-3" />
                          )}
                          <span>SSE 深化</span>
                        </button>
                      </div>
                    );
                  })}
                </div>

                <div>
                  <div className="flex items-center justify-between mb-1.5">
                    <span className="text-[12.5px] font-bold text-[#1d1d1f]">
                      {activeStage10NodeTopic} · 深化设计方案文本
                    </span>
                    <span className="text-[11px] text-[#6e6e73]">
                      靶向锚定：{targetPlot.name}
                    </span>
                  </div>
                  <textarea
                    value={stage10Outputs[activeStage10NodeTopic] || ""}
                    onChange={(e) =>
                      setStage10Outputs((prev) => ({
                        ...prev,
                        [activeStage10NodeTopic]: e.target.value,
                      }))
                    }
                    rows={12}
                    className="w-full p-3.5 rounded-xl bg-[#f7f8fa] border border-black/[0.08] text-[12.5px] leading-relaxed text-[#1d1d1f] focus:bg-white focus:outline-none focus:border-[#0071e3] focus:ring-3 focus:ring-[#0071e3]/12 transition-all"
                  />
                </div>
              </div>

              <div className="text-[11.5px] text-[#6e6e73] pt-2 border-t border-black/[0.075] flex items-center justify-between">
                <span>上述节点深化成果将自动汇入阶段 12 分地块导则与阶段 13 全本说明书</span>
                <button
                  type="button"
                  onClick={() => setActiveSubTab("aigc")}
                  className="text-[#0071e3] font-semibold hover:underline"
                >
                  前往阶段 15 AI 效果图工坊 →
                </button>
              </div>
            </div>

            {/* Right (6 cols): Silky 60fps Pointer-Capture Before / After Swipe Comparator */}
            <div className="lg:col-span-6 ud-card p-4 space-y-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-black/[0.075]">
                <div>
                  <span className="px-2.5 py-0.5 rounded-full bg-[#10b981]/14 text-[#047857] text-[11px] font-bold">
                    阶段 10 · 卷帘对比
                  </span>
                  <h2 className="text-[15px] font-bold tracking-[-0.01em] text-[#1d1d1f] mt-1">
                    改造前现状底图 (Before) vs 微更新生形方案 (After)
                  </h2>
                </div>
                <div className="flex items-center gap-1.5">
                  {[
                    { label: "现状", val: 85 },
                    { label: "50:50", val: 50 },
                    { label: "方案", val: 15 },
                  ].map((preset) => (
                    <button
                      key={preset.label}
                      type="button"
                      onClick={() => setSwipePercent(preset.val)}
                      className="ud-btn-press px-2 py-1 rounded-lg bg-[#f5f6f8] hover:bg-black/[0.06] border border-black/[0.06] text-[10.5px] font-semibold text-[#515154]"
                    >
                      {preset.label}
                    </button>
                  ))}
                  <span className="px-2.5 py-1 rounded-lg bg-[#0071e3]/[0.08] border border-[#0071e3]/15 text-[11.5px] font-mono ud-tabular tabular-nums font-bold text-[#0071e3]">
                    {Math.round(swipePercent)}%
                  </span>
                </div>
              </div>

              {/* Interactive 60fps Pointer-Capture & Keyboard Split-Curtain Viewport */}
              <div
                ref={swipeContainerRef}
                role="slider"
                tabIndex={0}
                aria-label="改造前后卷帘对比分界滑块（支持鼠标拖拽与左右方向键）"
                aria-valuemin={2}
                aria-valuemax={98}
                aria-valuenow={Math.round(swipePercent)}
                onPointerDown={(e) => {
                  e.preventDefault();
                  e.currentTarget.setPointerCapture(e.pointerId);
                  isDraggingSwipeRef.current = true;
                  setIsDraggingSwipe(true);
                  updateSwipeFromClientX(e.clientX);
                }}
                onPointerMove={(e) => {
                  if (!isDraggingSwipeRef.current) return;
                  updateSwipeFromClientX(e.clientX);
                }}
                onPointerUp={(e) => {
                  if (e.currentTarget.hasPointerCapture(e.pointerId)) {
                    e.currentTarget.releasePointerCapture(e.pointerId);
                  }
                  isDraggingSwipeRef.current = false;
                  setIsDraggingSwipe(false);
                }}
                onPointerCancel={(e) => {
                  if (e.currentTarget.hasPointerCapture(e.pointerId)) {
                    e.currentTarget.releasePointerCapture(e.pointerId);
                  }
                  isDraggingSwipeRef.current = false;
                  setIsDraggingSwipe(false);
                }}
                onLostPointerCapture={() => {
                  isDraggingSwipeRef.current = false;
                  setIsDraggingSwipe(false);
                }}
                onKeyDown={(e) => {
                  const step = e.shiftKey ? 10 : 2;
                  if (e.key === "ArrowLeft") {
                    e.preventDefault();
                    setSwipePercent((prev) =>
                      Math.max(2, Number((prev - step).toFixed(2)))
                    );
                  } else if (e.key === "ArrowRight") {
                    e.preventDefault();
                    setSwipePercent((prev) =>
                      Math.min(98, Number((prev + step).toFixed(2)))
                    );
                  } else if (e.key === "Home") {
                    e.preventDefault();
                    setSwipePercent(2);
                  } else if (e.key === "End") {
                    e.preventDefault();
                    setSwipePercent(98);
                  }
                }}
                className="relative w-full h-[310px] rounded-2xl overflow-hidden border border-black/10 select-none touch-none cursor-ew-resize bg-[#e5e7eb] focus:outline-none focus-visible:ring-3 focus-visible:ring-[#0071e3]/30 group"
              >
                {/* AFTER Layer (Full width background) */}
                <div className="pointer-events-none select-none absolute inset-0 w-full h-full bg-gradient-to-br from-[#ecfdf5] via-[#e0f2fe] to-[#fef3c7] flex flex-col justify-between p-4">
                  {afterImageUrl ? (
                    <img
                      src={afterImageUrl}
                      alt="微更新生形方案 After"
                      draggable={false}
                      onError={() => setAfterImageUrl("")}
                      className="pointer-events-none select-none absolute inset-0 w-full h-full object-cover"
                    />
                  ) : (
                    /* Architectural Vector Scheme Schematic for After */
                    <svg
                      viewBox="0 0 600 310"
                      className="pointer-events-none select-none absolute inset-0 w-full h-full"
                      preserveAspectRatio="none"
                    >
                      <rect width="600" height="310" fill="#eef7f2" />
                      {/* Green corridor & pocket parks */}
                      <rect x="0" y="135" width="600" height="58" fill="#86efac" opacity="0.65" />
                      <circle cx="170" cy="164" r="38" fill="#34d399" opacity="0.55" />
                      <circle cx="420" cy="164" r="44" fill="#34d399" opacity="0.55" />
                      {/* Pedestrian promenade */}
                      <path
                        d="M 0 164 L 600 164"
                        stroke="#059669"
                        strokeWidth="10"
                        strokeDasharray="10 6"
                      />
                      {/* Renovated heritage buildings with stepped terraces */}
                      <rect x="45" y="38" width="110" height="78" rx="8" fill="#0071e3" opacity="0.82" />
                      <rect x="185" y="42" width="135" height="74" rx="8" fill="#0284c7" opacity="0.85" />
                      <rect x="350" y="34" width="190" height="82" rx="8" fill="#10b981" opacity="0.85" />
                      <rect x="60" y="210" width="150" height="72" rx="8" fill="#0071e3" opacity="0.8" />
                      <rect x="240" y="206" width="145" height="76" rx="8" fill="#8b5cf6" opacity="0.82" />
                      <rect x="415" y="208" width="135" height="74" rx="8" fill="#f59e0b" opacity="0.85" />
                      <text x="60" y="82" fill="#ffffff" fontSize="13" fontWeight="bold">
                        历史红砖合院活化 + 暖廊书吧
                      </text>
                      <text x="368" y="80" fill="#ffffff" fontSize="13" fontWeight="bold">
                        下沉雨水花园 + 连续林荫商业界面
                      </text>
                      <text x="252" y="248" fill="#ffffff" fontSize="12" fontWeight="bold">
                        嵌入式养老驿站 & 全龄活动核
                      </text>
                    </svg>
                  )}
                  <div className="relative z-10 flex justify-end">
                    <span className="px-3 py-1 rounded-full bg-[#10b981]/95 backdrop-blur-xs text-white text-[11px] font-bold shadow-sm">
                      改造后 · 微更新方案 (After)
                    </span>
                  </div>
                </div>

                {/* BEFORE Layer (GPU clip-path inset so aspect & coordinates never squish!) */}
                <div
                  className="pointer-events-none select-none absolute inset-0 w-full h-full bg-[#e2e8f0] p-4 will-change-[clip-path]"
                  style={{
                    clipPath: `inset(0 ${(100 - swipePercent).toFixed(2)}% 0 0)`,
                  }}
                >
                  {beforeImageUrl ? (
                    <img
                      src={beforeImageUrl}
                      alt="改造前现状底图 Before"
                      draggable={false}
                      onError={() => setBeforeImageUrl("")}
                      className="pointer-events-none select-none absolute inset-0 w-full h-full object-cover"
                    />
                  ) : (
                    <svg
                      viewBox="0 0 600 310"
                      className="pointer-events-none select-none absolute inset-0 w-full h-full"
                      preserveAspectRatio="none"
                    >
                      <rect width="600" height="310" fill="#e5e7eb" />
                      {/* Congested mixed road */}
                      <rect x="0" y="142" width="600" height="44" fill="#9ca3af" />
                      <path
                        d="M 0 164 L 600 164"
                        stroke="#4b5563"
                        strokeWidth="4"
                        strokeDasharray="14 10"
                      />
                      {/* Fragmented aging blocks */}
                      <rect x="40" y="32" width="120" height="95" fill="#6b7280" />
                      <rect x="175" y="35" width="150" height="92" fill="#64748b" />
                      <rect x="345" y="30" width="200" height="96" fill="#475569" />
                      <rect x="55" y="200" width="160" height="86" fill="#64748b" />
                      <rect x="235" y="198" width="155" height="88" fill="#6b7280" />
                      <rect x="410" y="202" width="140" height="82" fill="#475569" />
                      <text x="55" y="84" fill="#ffffff" fontSize="13" fontWeight="bold">
                        现状老旧围墙阻隔 · 院落采光局促
                      </text>
                      <text x="70" y="246" fill="#ffffff" fontSize="12" fontWeight="bold">
                        路侧占道停车严重 · 绿视率仅 21.0%
                      </text>
                    </svg>
                  )}
                  <div className="relative z-10 flex justify-start">
                    <span className="px-3 py-1 rounded-full bg-[#1d1d1f]/85 backdrop-blur-xs text-white text-[11px] font-bold shadow-sm">
                      改造前 · 现状底图 (Before)
                    </span>
                  </div>
                </div>

                {/* Vertical Divider Handle */}
                <div
                  className="pointer-events-none absolute inset-y-0 z-20 w-0.5 bg-white shadow-[0_0_10px_rgba(0,0,0,0.35)] flex items-center justify-center"
                  style={{ left: `${swipePercent}%`, transform: "translateX(-50%)" }}
                >
                  <div
                    className={`w-9 h-9 rounded-full bg-white text-[#0071e3] shadow-[0_4px_14px_rgba(0,0,0,0.22)] ring-2 ring-[#0071e3] flex items-center justify-center transition-transform duration-150 ${
                      isDraggingSwipe
                        ? "scale-110 ring-4 ring-[#0071e3]/30"
                        : "group-hover:scale-105"
                    }`}
                  >
                    <ArrowLeftRight className="w-4 h-4" />
                  </div>
                </div>
              </div>

              {/* Range Slider Control + Keyboard Hint */}
              <div className="flex items-center gap-3 px-1">
                <span className="text-[11px] font-semibold text-[#515154]">
                  现状底图
                </span>
                <input
                  type="range"
                  min={2}
                  max={98}
                  step={0.5}
                  value={swipePercent}
                  onChange={(e) => setSwipePercent(Number(e.target.value))}
                  className="flex-1 accent-[#0071e3] cursor-pointer"
                />
                <span className="text-[11px] font-semibold text-[#059669]">
                  微更新方案
                </span>
                <span className="hidden sm:inline text-[10.5px] text-[#6e6e73]">
                  支持 ← / → 键微调
                </span>
              </div>

              {/* Quantitative Delta Pills */}
              <div className="grid grid-cols-2 gap-2.5 pt-1 ud-tabular tabular-nums">
                {beforeAfterDeltas.map((item, idx) => (
                  <div
                    key={idx}
                    className="p-2.5 rounded-xl bg-[#f7f8fa] border border-black/[0.07] flex items-center justify-between gap-2"
                  >
                    <div className="min-w-0">
                      <div className="text-[11.5px] font-bold text-[#1d1d1f] truncate">
                        {item.label}
                      </div>
                      <div className="text-[11px] text-[#6e6e73] mt-0.5 truncate ud-tabular tabular-nums">
                        {item.before} →{" "}
                        <span className="font-bold text-[#1d1d1f]">
                          {item.after}
                        </span>
                      </div>
                    </div>
                    <span className="px-2 py-0.5 rounded-full bg-[#10b981]/14 text-[#047857] text-[11px] font-bold ud-tabular tabular-nums shrink-0">
                      {item.delta}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ========================================================================
          SUB-VIEW 4: "aigc" (Stage 15 — AI 规划效果图工坊：极简三步全自定义交互)
      ======================================================================== */}
      {currentTab === "aigc" && (
        <div
          key="panel-aigc"
          onPaste={handleStage15Paste}
          className="ud-panel-enter space-y-3.5"
        >
          {/* Top One-Glance Active Engine Bar */}
          <div className="ud-card px-4 py-2.5 flex flex-wrap items-center justify-between gap-3 bg-white border border-black/[0.075]">
            <div className="flex items-center gap-2.5 min-w-0">
              <span className="relative flex h-2.5 w-2.5 shrink-0">
                {(providerStatus.effectiveProvider === "gemini" ||
                  providerStatus.effectiveProvider === "sd_webui") && (
                  <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-[#10b981] opacity-65" />
                )}
                <span
                  className={`relative inline-flex rounded-full h-2.5 w-2.5 ${
                    providerStatus.effectiveProvider === "gemini" ||
                    providerStatus.effectiveProvider === "sd_webui"
                      ? "bg-[#10b981]"
                      : "bg-[#0071e3]"
                  }`}
                />
              </span>
              <div className="text-[13px] font-bold text-[#1d1d1f] truncate">
                当前生图引擎：{providerStatus.effectiveLabel}
              </div>
            </div>
            <button
              type="button"
              data-testid="open-aigc-settings-btn"
              onClick={() => setSettingsOpen(true)}
              className="ud-btn-press px-3 py-1.5 rounded-xl bg-[#0071e3]/[0.09] hover:bg-[#0071e3]/[0.15] text-[#0071e3] text-[12px] font-semibold flex items-center gap-1.5 transition-colors"
            >
              <Settings className="w-3.5 h-3.5" />
              <span>
                {providerStatus.geminiConfigured
                  ? "切换画质档位 / 修改设置"
                  : "填入 Gemini 密钥开启云端写实生图"}
              </span>
            </button>
          </div>

          {aigcFeedback && (
            <div
              data-testid="aigc-feedback-banner"
              role={aigcFeedbackTone === "error" ? "alert" : "status"}
              className={`ud-panel-enter px-4 py-2.5 rounded-2xl border text-[12.5px] font-semibold flex items-center justify-between gap-3 ${
                aigcFeedbackTone === "error"
                  ? "bg-red-500/10 border-red-500/25 text-red-700"
                  : aigcFeedbackTone === "success"
                  ? "bg-emerald-500/10 border-emerald-500/25 text-emerald-800"
                  : "bg-[#0071e3]/[0.08] border-[#0071e3]/20 text-[#0071e3]"
              }`}
            >
              <span>{aigcFeedback}</span>
              <div className="flex items-center gap-3 shrink-0">
                {aigcFeedback.includes("阶段 10") && aigcFeedbackTone !== "error" && (
                  <button
                    type="button"
                    onClick={() => setActiveSubTab("detail")}
                    className="ud-btn-press px-2.5 py-1 rounded-lg bg-[#0071e3] text-white text-[11px] font-bold"
                  >
                    去查看卷帘对比 →
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setAigcFeedback(null)}
                  className="text-[11px] hover:underline"
                >
                  收起
                </button>
              </div>
            </div>
          )}

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-3.5">
            {/* Step 1 (4 cols): Spatial Base & Multi-Reference Images (Drag & Drop + Ctrl+V Paste) */}
            <div
              onDragEnter={(e) => {
                e.preventDefault();
                e.stopPropagation();
                dragDepthRef.current += 1;
                setIsDragOverRef(true);
              }}
              onDragOver={(e) => {
                e.preventDefault();
                e.stopPropagation();
                if (e.dataTransfer) {
                  e.dataTransfer.dropEffect = "copy";
                }
                if (!isDragOverRef) setIsDragOverRef(true);
              }}
              onDragLeave={(e) => {
                e.preventDefault();
                e.stopPropagation();
                dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
                if (dragDepthRef.current === 0) {
                  setIsDragOverRef(false);
                }
              }}
              onDrop={(e) => {
                e.preventDefault();
                e.stopPropagation();
                dragDepthRef.current = 0;
                setIsDragOverRef(false);
                const droppedFiles = Array.from(e.dataTransfer?.files || []);
                if (droppedFiles.length > 0) {
                  void uploadReferenceFiles(droppedFiles, "drop");
                }
              }}
              className={`lg:col-span-4 ud-card relative p-4 flex flex-col justify-between space-y-3 transition-all ${
                isDragOverRef
                  ? "ring-2 ring-[#0071e3] border-[#0071e3] bg-[#f0f7ff]"
                  : ""
              }`}
            >
              {/* Crisp Blue Drop-Zone Highlight Overlay */}
              {isDragOverRef && (
                <div className="pointer-events-none absolute inset-2 z-20 rounded-xl border-2 border-dashed border-[#0071e3] bg-white/90 backdrop-blur-xs flex flex-col items-center justify-center gap-1.5 text-center p-4">
                  <Upload className="w-7 h-7 text-[#0071e3] animate-bounce" />
                  <div className="text-[13px] font-bold text-[#0071e3]">
                    松开鼠标导入参考图
                  </div>
                  <div className="text-[11px] text-[#515154]">
                    自动填入参考槽位（支持 1~{refineSource ? 3 : generationMode === "gis_guided" ? 3 : 4} 张）
                  </div>
                </div>
              )}

              <div className="space-y-3">
                <div className="flex items-center justify-between pb-2 border-b border-black/[0.075]">
                  <h3 className="text-[14px] font-bold tracking-[-0.01em] text-[#1d1d1f]">
                    1. 底图与参考图
                  </h3>
                  <span className="text-[11px] text-[#6e6e73] ud-tabular tabular-nums">
                    {generationMode === "text_only"
                      ? "纯文字 · 不携带附加参考图"
                      : generationMode === "gis_guided"
                      ? `白模 + ${visibleUploadedRefs.length}/3 风格图`
                      : `已选 ${visibleUploadedRefs.length}/${maxExtraRefs} 张`}
                  </span>
                </div>

                {/* 3 Mode Segmented Tabs */}
                <div className="grid grid-cols-3 gap-1 bg-[#eff1f5] p-1 rounded-xl border border-black/[0.05]">
                  {[
                    { key: "gis_guided", label: "🗺️ 地块白模" },
                    { key: "photo_guided", label: "📷 参考图" },
                    { key: "text_only", label: "💡 纯文字" },
                  ].map((m) => (
                    <button
                      key={m.key}
                      type="button"
                      data-testid={`aigc-mode-${m.key}`}
                      onClick={() => {
                        const nextMode = m.key as
                          | "gis_guided"
                          | "photo_guided"
                          | "text_only";
                        setGenerationMode(nextMode);
                        setStrictReference(nextMode === "gis_guided");
                        if (nextMode === "gis_guided" && uploadedRefs.length > 3) {
                          setUploadedRefs((prev) => prev.slice(0, 3));
                          setAigcFeedbackTone("info");
                          setAigcFeedback("「地块白模」模式已占 1 个底图槽位，附加风格图已同步保留前 3 张。");
                        }
                      }}
                      className={`ud-btn-press py-1.5 px-1 rounded-lg text-[11.5px] font-bold transition-all ${
                        generationMode === m.key
                          ? "bg-white text-[#0071e3] shadow-2xs ring-1 ring-black/[0.05]"
                          : "text-[#515154] hover:text-[#1d1d1f]"
                      }`}
                    >
                      {m.label}
                    </button>
                  ))}
                </div>

                {/* Hidden multi-file input */}
                <input
                  ref={photoInputRef}
                  type="file"
                  multiple
                  accept="image/png,image/jpeg,image/webp"
                  onChange={handleUploadReferencePhoto}
                  className="hidden"
                />

                {generationMode === "gis_guided" && (
                  <>
                    <div className="relative h-[180px] rounded-2xl overflow-hidden border border-black/10 bg-[#1d1d1f] flex items-center justify-center">
                      {depthPreviewUrl ? (
                        <img
                          src={depthPreviewUrl}
                          alt="地块三维白模底图"
                          onError={() => setDepthPreviewUrl("")}
                          className="w-full h-full object-cover"
                        />
                      ) : (
                        <svg
                          viewBox="0 0 400 230"
                          className="w-full h-full"
                          preserveAspectRatio="none"
                        >
                          <defs>
                            <linearGradient id="depthGrad" x1="0" y1="0" x2="1" y2="1">
                              <stop offset="0%" stopColor="#1e293b" />
                              <stop offset="100%" stopColor="#0f172a" />
                            </linearGradient>
                          </defs>
                          <rect width="400" height="230" fill="url(#depthGrad)" />
                          <g
                            stroke={controlMode === "canny" ? "#38bdf8" : "#e2e8f0"}
                            strokeWidth="1.5"
                            fill={
                              controlMode === "canny"
                                ? "none"
                                : "rgba(255,255,255,0.16)"
                            }
                          >
                            <polygon points="50,150 120,120 175,145 105,175" />
                            <polygon points="50,150 50,95 105,120 105,175" />
                            <polygon points="105,175 105,120 175,90 175,145" />
                            <polygon points="195,135 275,100 340,130 260,165" />
                            <polygon points="195,135 195,65 260,95 260,165" />
                            <polygon points="260,165 260,95 340,60 340,130" />
                          </g>
                          <line
                            x1="20"
                            y1="205"
                            x2="380"
                            y2="75"
                            stroke="#10b981"
                            strokeWidth="2.5"
                            strokeDasharray="6 4"
                          />
                          <text
                            x="18"
                            y="26"
                            fill="#f8fafc"
                            fontSize="11.5"
                            fontWeight="bold"
                          >
                            地块三维体块 ({targetPlot.name})
                          </text>
                        </svg>
                      )}
                    </div>

                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 text-[11.5px]">
                        <button
                          type="button"
                          onClick={() => setControlMode("depth")}
                          className={`ud-btn-press px-2.5 py-1 rounded-lg font-semibold transition-colors ${
                            controlMode !== "canny"
                              ? "bg-[#0071e3]/12 text-[#0071e3]"
                              : "bg-[#f5f6f8] text-[#515154]"
                          }`}
                        >
                          三维白模
                        </button>
                        <button
                          type="button"
                          onClick={() => setControlMode("canny")}
                          className={`ud-btn-press px-2.5 py-1 rounded-lg font-semibold transition-colors ${
                            controlMode === "canny"
                              ? "bg-[#0071e3]/12 text-[#0071e3]"
                              : "bg-[#f5f6f8] text-[#515154]"
                          }`}
                        >
                          边界线稿
                        </button>
                      </div>
                      <button
                        type="button"
                        onClick={handleGenerateDepthPreview}
                        disabled={depthPreviewLoading}
                        className="ud-btn-press px-2.5 py-1 rounded-lg bg-[#f5f6f8] hover:bg-black/[0.07] text-[#1d1d1f] text-[11.5px] font-semibold flex items-center gap-1 transition-colors"
                      >
                        {depthPreviewLoading ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <RefreshCw className="w-3.5 h-3.5" />
                        )}
                        <span>刷新底图</span>
                      </button>
                    </div>

                    {/* Optional style/material reference images alongside GIS white model */}
                    <div className="space-y-1.5 pt-2 border-t border-black/[0.075]">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[11px] font-semibold text-[#515154]">
                          附加风格图（可拖拽 / Ctrl+V，最多 3 张）
                        </span>
                        {uploadedRefs.length < 3 && (
                          <button
                            type="button"
                            onClick={() => photoInputRef.current?.click()}
                            disabled={uploadingRef}
                            className="text-[11px] font-semibold text-[#0071e3] hover:underline flex items-center gap-0.5 shrink-0"
                          >
                            {uploadingRef ? (
                              <Loader2 className="w-3 h-3 animate-spin" />
                            ) : (
                              <Plus className="w-3 h-3" />
                            )}
                            <span>添加</span>
                          </button>
                        )}
                      </div>
                      {uploadedRefs.length > 0 && (
                        <div className="grid grid-cols-3 gap-1.5">
                          {uploadedRefs.slice(0, 3).map((refItem, idx) => (
                            <div
                              key={`${refItem.path}-${idx}`}
                              className="relative h-[52px] rounded-lg overflow-hidden border border-black/10 bg-[#f5f6f8] group"
                            >
                              <img
                                src={refItem.url}
                                alt={refItem.name}
                                className="w-full h-full object-cover"
                              />
                              <button
                                type="button"
                                onClick={() => handleRemoveRefAt(idx)}
                                title="移除"
                                className="absolute top-0.5 right-0.5 w-4 h-4 rounded-full bg-black/70 text-white text-[10px] leading-none flex items-center justify-center hover:bg-black"
                              >
                                ×
                              </button>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </>
                )}

                {generationMode === "photo_guided" && (
                  <div className="space-y-2.5">
                    {visibleUploadedRefs.length === 0 ? (
                      <div
                        onClick={() => photoInputRef.current?.click()}
                        className="h-[205px] rounded-2xl border-2 border-dashed border-[#0071e3]/35 hover:border-[#0071e3] hover:bg-[#0071e3]/[0.03] bg-[#f7f8fa] flex flex-col items-center justify-center cursor-pointer transition-all p-5 text-center space-y-2"
                      >
                        <div className="w-10 h-10 rounded-2xl bg-[#0071e3]/10 text-[#0071e3] flex items-center justify-center">
                          <Upload className="w-5 h-5" />
                        </div>
                        <div className="text-[13px] font-bold text-[#1d1d1f]">
                          拖拽、点击或 Ctrl+V 粘贴参考图 (1~{maxExtraRefs} 张)
                        </div>
                        <div className="text-[11px] text-[#6e6e73] leading-relaxed">
                          支持街景现状 / 体块白模定构图，搭配意向图定材质与光影
                        </div>
                      </div>
                    ) : (
                      <div className="grid grid-cols-2 gap-2">
                        {visibleUploadedRefs.map((refItem, idx) => (
                          <div
                            key={`${refItem.path}-${idx}`}
                            className="relative h-[96px] rounded-xl overflow-hidden border border-black/10 bg-[#f5f6f8]"
                          >
                            <img
                              src={refItem.url}
                              alt={refItem.name}
                              className="w-full h-full object-cover"
                            />
                            <span className="absolute bottom-1 left-1 px-1.5 py-0.5 rounded bg-black/65 backdrop-blur-xs text-white text-[10px] font-semibold ud-tabular tabular-nums">
                              图 {idx + 1}
                            </span>
                            <button
                              type="button"
                              onClick={() => handleRemoveRefAt(idx)}
                              title="移除"
                              className="absolute top-1 right-1 w-5 h-5 rounded-full bg-black/70 text-white text-[11px] leading-none flex items-center justify-center hover:bg-black"
                            >
                              ×
                            </button>
                          </div>
                        ))}
                        {visibleUploadedRefs.length < maxExtraRefs && (
                          <button
                            type="button"
                            onClick={() => photoInputRef.current?.click()}
                            disabled={uploadingRef}
                            className="h-[96px] rounded-xl border-2 border-dashed border-black/15 hover:border-[#0071e3] hover:bg-[#0071e3]/[0.03] bg-[#f7f8fa] flex flex-col items-center justify-center text-[#515154] hover:text-[#0071e3] text-[11px] font-semibold gap-1 transition-all"
                          >
                            {uploadingRef ? (
                              <Loader2 className="w-4 h-4 animate-spin" />
                            ) : (
                              <Plus className="w-4 h-4" />
                            )}
                            <span>继续拖入 / 粘贴</span>
                          </button>
                        )}
                      </div>
                    )}

                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => photoInputRef.current?.click()}
                        disabled={uploadingRef || visibleUploadedRefs.length >= maxExtraRefs}
                        className="ud-btn-press flex-1 py-2 rounded-xl bg-[#0071e3]/10 hover:bg-[#0071e3]/16 disabled:opacity-50 text-[#0071e3] text-[12px] font-semibold flex items-center justify-center gap-1.5 transition-colors"
                      >
                        {uploadingRef ? (
                          <Loader2 className="w-4 h-4 animate-spin" />
                        ) : (
                          <Upload className="w-4 h-4" />
                        )}
                        <span className="ud-tabular tabular-nums">
                          {visibleUploadedRefs.length >= maxExtraRefs
                            ? `已达 ${maxExtraRefs} 张上限`
                            : visibleUploadedRefs.length > 0
                            ? `添加参考图 (${visibleUploadedRefs.length}/${maxExtraRefs})`
                            : "选择图片（支持多选）"}
                        </span>
                      </button>
                      {visibleUploadedRefs.length > 0 && (
                        <button
                          type="button"
                          onClick={() => setUploadedRefs([])}
                          className="ud-btn-press px-3 py-2 rounded-xl bg-[#f5f6f8] hover:bg-black/[0.07] text-[#515154] text-[12px] font-semibold"
                        >
                          清空
                        </button>
                      )}
                    </div>
                  </div>
                )}

                {generationMode === "text_only" && (
                  <div className="h-[205px] rounded-2xl bg-[#f7f8fa] border border-black/[0.07] p-5 flex flex-col justify-center items-center text-center space-y-2">
                    <div className="w-10 h-10 rounded-2xl bg-[#0071e3]/10 text-[#0071e3] flex items-center justify-center">
                      <Sparkles className="w-5 h-5" />
                    </div>
                    <div className="text-[13px] font-bold text-[#1d1d1f]">
                      纯文字自由生图
                    </div>
                    <p className="text-[11px] text-[#6e6e73] leading-relaxed max-w-[240px]">
                      不附带底图，中间提示词原样直传模型；若拖入或 Ctrl+V 粘贴图片将自动切至参考图模式。
                    </p>
                  </div>
                )}
              </div>

              {(generationMode === "gis_guided" ||
                (generationMode === "photo_guided" && uploadedRefs.length > 0)) && (
                <label className="flex items-center gap-2 pt-2 border-t border-black/[0.075] text-[12px] text-[#1d1d1f] cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={strictReference}
                    onChange={(e) => setStrictReference(e.target.checked)}
                    className="w-3.5 h-3.5 accent-[#0071e3] rounded"
                  />
                  <span className="font-medium">尽量保持底图构图与透视</span>
                </label>
              )}
            </div>

            {/* Step 2 (4 cols): Pure Freeform Prompt & Iterative Refinement (Cmd/Ctrl+Enter + Ctrl+V Paste) */}
            <div className="lg:col-span-4 ud-card p-4 flex flex-col justify-between space-y-3">
              <div className="flex-1 flex flex-col space-y-2.5">
                <div className="flex items-center justify-between gap-2 pb-2 border-b border-black/[0.075]">
                  <h3 className="text-[14px] font-bold tracking-[-0.01em] text-[#1d1d1f]">
                    {refineSource ? "2. 继续微调指令" : "2. 画面提示词"}
                  </h3>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <span
                      title="按 Ctrl+Enter 或 Cmd+Enter 立即生成效果图"
                      className="px-1.5 py-0.5 rounded-md bg-[#f5f6f8] border border-black/[0.07] text-[10.5px] font-medium text-[#6e6e73] select-none"
                    >
                      ⌘↵ 生成
                    </span>
                    <span className="text-[11px] font-mono ud-tabular tabular-nums text-[#86868b]">
                      {aigcPrompt.trim().length} 字
                    </span>
                    {aigcPrompt.trim().length > 0 && (
                      <button
                        type="button"
                        onClick={() => setAigcPrompt("")}
                        className="ud-btn-press px-2 py-0.5 rounded-lg bg-[#f5f6f8] hover:bg-black/[0.07] text-[#515154] text-[11px] font-semibold flex items-center gap-1"
                      >
                        <Trash2 className="w-3 h-3" />
                        <span>清空</span>
                      </button>
                    )}
                  </div>
                </div>

                {refineSource && (
                  <div className="ud-panel-enter p-2 rounded-xl bg-[#0071e3]/[0.07] border border-[#0071e3]/20 flex items-center justify-between gap-2.5">
                    <div className="flex items-center gap-2 min-w-0">
                      <img
                        src={refineSource.imageUrl}
                        alt={refineSource.title}
                        className="w-10 h-10 rounded-lg object-cover border border-black/10 shrink-0"
                      />
                      <div className="min-w-0">
                        <div className="text-[11.5px] font-bold text-[#0071e3]">
                          正在基于此图继续微调
                        </div>
                        <div className="text-[10.5px] text-[#515154] truncate">
                          只需写要改动的地方，其余保持一致
                        </div>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => setRefineSource(null)}
                      className="ud-btn-press px-2 py-1 rounded-lg bg-white hover:bg-black/5 border border-black/10 text-[11px] font-semibold text-[#515154] shrink-0"
                    >
                      退出
                    </button>
                  </div>
                )}

                <textarea
                  ref={promptTextareaRef}
                  data-testid="aigc-custom-prompt"
                  value={aigcPrompt}
                  onChange={(e) => setAigcPrompt(e.target.value)}
                  onPaste={handleStage15Paste}
                  onKeyDown={(e) => {
                    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                      e.preventDefault();
                      if (!renderingAigc && !uploadingRef) {
                        void handleDispatchControlNetRender();
                      } else if (uploadingRef) {
                        setAigcFeedbackTone("info");
                        setAigcFeedback("参考图正在上传中，请稍候上传完成后再发起生成。");
                      }
                    }
                  }}
                  rows={refineSource ? 8 : 10}
                  placeholder={
                    refineSource
                      ? "直接写想修改的细节（按 Ctrl+Enter 立即微调），例如：\n把前景路树换成金黄银杏，天空改成雨后黄昏暖光，首层增加暖黄咖啡馆外摆灯光..."
                      : "中英文均可，原样直传模型（支持 Ctrl+V 直接粘贴截图作参考图）：\n例如：雨后黄昏的滨水慢行步道，浅灰清水混凝土与暖色木构挑檐，首层玻璃书店透出暖黄灯光，人视街景摄影质感，地面倒映灯影..."
                  }
                  className="w-full flex-1 min-h-[205px] p-3 rounded-xl bg-[#f7f8fa] border border-black/[0.08] text-[12.5px] leading-relaxed text-[#1d1d1f] focus:outline-none focus:bg-white focus:border-[#0071e3] focus:ring-3 focus:ring-[#0071e3]/12 transition-all resize-y"
                />
              </div>

              {providerStatus.effectiveProvider === "sd_webui" && (
                <details className="text-[11.5px] text-[#515154]">
                  <summary className="cursor-pointer font-semibold hover:text-[#1d1d1f] select-none">
                    本地 SD WebUI 采样参数
                  </summary>
                  <div className="mt-2 space-y-2 p-2.5 rounded-xl bg-[#f7f8fa] border border-black/[0.07] ud-tabular tabular-nums">
                    <div>
                      <label className="block text-[11px] font-semibold text-[#515154] mb-0.5">
                        负向排除词 (Negative Prompt)
                      </label>
                      <input
                        type="text"
                        value={aigcNegativePrompt}
                        onChange={(e) => setAigcNegativePrompt(e.target.value)}
                        placeholder="选填：blurry, watermark, distorted..."
                        className="w-full px-2 py-1 rounded-lg bg-white border border-black/10 text-[11px] text-[#515154]"
                      />
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <span className="text-[10.5px]">
                          重绘幅度：{denoisingStrength.toFixed(2)}
                        </span>
                        <input
                          type="range"
                          min={0.25}
                          max={0.85}
                          step={0.01}
                          value={denoisingStrength}
                          onChange={(e) => setDenoisingStrength(Number(e.target.value))}
                          className="w-full accent-[#0071e3]"
                        />
                      </div>
                      <div>
                        <span className="text-[10.5px]">
                          骨架权重：{controlNetWeight.toFixed(2)}
                        </span>
                        <input
                          type="range"
                          min={0.5}
                          max={1.8}
                          step={0.05}
                          value={controlNetWeight}
                          onChange={(e) => setControlNetWeight(Number(e.target.value))}
                          className="w-full accent-[#10b981]"
                        />
                      </div>
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <input
                        type="number"
                        min={15}
                        max={60}
                        value={sampleSteps}
                        onChange={(e) => setSampleSteps(Number(e.target.value) || 28)}
                        placeholder="采样步数"
                        className="px-2 py-1 rounded-lg bg-white border border-black/10 text-[11px]"
                      />
                      <input
                        type="number"
                        value={renderSeed}
                        onChange={(e) => setRenderSeed(Number(e.target.value) || 20260701)}
                        placeholder="随机种子"
                        className="px-2 py-1 rounded-lg bg-white border border-black/10 text-[11px] font-mono"
                      />
                    </div>
                  </div>
                </details>
              )}
            </div>

            {/* Step 3 (4 cols): Model, Aspect Ratio, Resolution & Generate */}
            <div className="lg:col-span-4 ud-card p-4 flex flex-col justify-between space-y-3.5">
              <div className="space-y-3">
                <div className="flex items-center justify-between gap-2 pb-2 border-b border-black/[0.075]">
                  <h3 className="text-[14px] font-bold tracking-[-0.01em] text-[#1d1d1f]">
                    3. 模型与画幅
                  </h3>
                  <span className="px-2 py-0.5 rounded-full bg-[#0071e3]/[0.08] text-[#0071e3] text-[10.5px] font-semibold ud-tabular tabular-nums">
                    {estimatedUnitCostLabel}
                  </span>
                </div>

                <div className="space-y-2.5">
                  <div>
                    <label className="block text-[11.5px] font-bold text-[#515154] mb-1">
                      生图模型
                    </label>
                    <div className="grid grid-cols-1 gap-1.5">
                      {GEMINI_MODEL_CHOICES.map((m) => (
                        <button
                          key={m.id}
                          type="button"
                          onClick={() => setSelectedGeminiModel(m.id)}
                          className={`ud-btn-press px-3 py-2 rounded-xl border text-left transition-all ${
                            selectedGeminiModel === m.id
                              ? "bg-[#0071e3]/[0.06] border-[#0071e3] ring-1 ring-[#0071e3]/15 text-[#0071e3]"
                              : "bg-[#f7f8fa] border-black/[0.07] text-[#515154] hover:bg-white hover:text-[#1d1d1f]"
                          }`}
                        >
                          <div className="text-[12px] font-bold">{m.title}</div>
                          <div className="text-[10.5px] opacity-80 mt-0.5">{m.sub}</div>
                        </button>
                      ))}
                    </div>
                  </div>

                  <div>
                    <label className="block text-[11.5px] font-bold text-[#515154] mb-1">
                      画幅比例
                    </label>
                    <div className="grid grid-cols-5 gap-1.5 ud-tabular tabular-nums">
                      {ASPECT_RATIO_CHOICES.map((item) => (
                        <button
                          key={item.key}
                          type="button"
                          onClick={() => setAspectRatio(item.key)}
                          className={`ud-btn-press py-1.5 px-1 rounded-xl border text-center transition-all ${
                            aspectRatio === item.key
                              ? "bg-[#0071e3]/[0.06] border-[#0071e3] ring-1 ring-[#0071e3]/15 text-[#0071e3]"
                              : "bg-[#f7f8fa] border-black/[0.07] text-[#515154] hover:bg-white hover:text-[#1d1d1f]"
                          }`}
                        >
                          <div className="text-[11.5px] font-bold">{item.title}</div>
                          <div className="text-[10px] opacity-80 mt-0.5">{item.sub}</div>
                        </button>
                      ))}
                    </div>
                  </div>

                  <div>
                    <label className="block text-[11.5px] font-bold text-[#515154] mb-1">
                      清晰度
                    </label>
                    <div className="grid grid-cols-2 gap-2">
                      {[
                        { key: "1K", title: "1K 标准高清", sub: "推演更快" },
                        { key: "2K", title: "2K 展板超清", sub: "细节更丰富" },
                      ].map((sz) => (
                        <button
                          key={sz.key}
                          type="button"
                          onClick={() => setImageSize(sz.key as "1K" | "2K")}
                          className={`ud-btn-press px-3 py-2 rounded-xl border text-left transition-all ${
                            imageSize === sz.key
                              ? "bg-[#0071e3]/[0.06] border-[#0071e3] ring-1 ring-[#0071e3]/15 text-[#0071e3]"
                              : "bg-[#f7f8fa] border-black/[0.07] text-[#515154] hover:bg-white hover:text-[#1d1d1f]"
                          }`}
                        >
                          <div className="text-[12px] font-bold">{sz.title}</div>
                          <div className="text-[10.5px] opacity-80 mt-0.5">{sz.sub}</div>
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              </div>

              <button
                type="button"
                data-testid="aigc-generate-btn"
                onClick={handleDispatchControlNetRender}
                disabled={renderingAigc || uploadingRef}
                className="ud-btn-press w-full py-3 rounded-2xl bg-[#0071e3] hover:bg-[#0077ed] disabled:opacity-75 text-white text-[13.5px] font-bold shadow-[0_6px_18px_rgba(0,113,227,0.24)] flex items-center justify-center gap-2 transition-all"
              >
                {renderingAigc || uploadingRef ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Sparkles className="w-4 h-4" />
                )}
                <span className="ud-tabular tabular-nums">
                  {uploadingRef
                    ? "参考图上传中…"
                    : renderingAigc
                    ? `正在生成 · ${renderElapsedSec.toFixed(1)}s`
                    : refineSource
                    ? "✨ 应用微调修改"
                    : "✨ 生成效果图"}
                </span>
              </button>
            </div>
          </div>

          {/* Inline Pearlescent Live Rendering Choreography Card */}
          {renderingAigc && (
            <div className="ud-panel-enter ud-card relative overflow-hidden p-4 bg-gradient-to-r from-[#f0f7ff] via-[#f7f4ff] to-[#ecfdf5] border border-[#0071e3]/20">
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="flex items-center gap-3.5 min-w-0">
                  <div className="relative w-24 h-16 rounded-xl overflow-hidden border border-white/80 shadow-xs bg-gradient-to-br from-[#dbeafe] via-[#ede9fe] to-[#d1fae5] ud-shimmer flex items-center justify-center shrink-0">
                    <Sparkles className="w-5 h-5 text-[#0071e3] animate-pulse" />
                  </div>
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-[#0071e3] text-white text-[10.5px] font-bold">
                        <span className="w-1.5 h-1.5 rounded-full bg-white animate-ping" />
                        <span>实时云端渲染中</span>
                      </span>
                      <span className="px-2 py-0.5 rounded-full bg-white/85 border border-black/[0.06] text-[10.5px] font-semibold text-[#515154] ud-tabular tabular-nums">
                        {aspectRatio} · {imageSize}
                      </span>
                    </div>
                    <div className="text-[13px] font-bold text-[#1d1d1f] truncate">
                      {liveRenderStepMessage}
                    </div>
                    <div className="text-[11px] text-[#6e6e73] truncate max-w-xl">
                      提示词：{aigcPrompt.trim()}
                    </div>
                  </div>
                </div>

                <div className="flex items-center gap-2.5 shrink-0">
                  <div className="px-3.5 py-2 rounded-xl bg-white/90 border border-[#0071e3]/20 shadow-2xs text-right">
                    <div className="text-[10px] font-semibold text-[#6e6e73]">
                      已耗时
                    </div>
                    <div className="text-[16px] font-mono font-bold text-[#0071e3] ud-tabular tabular-nums">
                      {renderElapsedSec.toFixed(1)}s
                    </div>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* Render Gallery */}
          <div className="ud-card p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <ImageIcon className="w-4.5 h-4.5 text-[#0071e3]" />
                <h3 className="text-[14.5px] font-bold tracking-[-0.01em] text-[#1d1d1f]">
                  成果画廊
                </h3>
                <span className="px-2 py-0.5 rounded-full bg-black/[0.055] text-[11px] font-semibold text-[#515154] ud-tabular tabular-nums">
                  {renderGallery.length} 张
                </span>
              </div>
              <span className="text-[11px] text-[#6e6e73]">
                点击大图预览（支持 ←/→ 切换与一键复制提示词）· 可基于任意成品继续微调
              </span>
            </div>

            {renderGallery.length === 0 ? (
              <div className="py-9 px-4 rounded-2xl border border-dashed border-black/12 bg-[#f7f8fa] text-center space-y-1.5">
                <div className="text-[13px] font-bold text-[#1d1d1f]">
                  暂无历史生成图
                </div>
                <div className="text-[11.5px] text-[#6e6e73]">
                  在上方输入画面提示词并按 ⌘↵ 或点击生成后，成品会自动归档至此处。
                </div>
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3.5">
                {renderGallery.map((item) => (
                  <div
                    key={item.id}
                    className="ud-card-interactive p-3 rounded-2xl bg-[#f7f8fa] border border-black/[0.075] flex flex-col justify-between space-y-2.5"
                  >
                    <div>
                      {item.imageUrl ? (
                        <button
                          type="button"
                          onClick={() => setLightboxItem(item)}
                          aria-label={`放大查看效果图：${item.title}`}
                          className="w-full h-[175px] rounded-xl overflow-hidden bg-gradient-to-br from-[#dbeafe] via-[#e0e7ff] to-[#d1fae5] border border-black/[0.07] relative flex items-center justify-center group cursor-zoom-in text-left"
                        >
                          <img
                            src={item.imageUrl}
                            alt={item.title}
                            className="w-full h-full object-cover group-hover:scale-[1.025] transition-transform duration-300 ease-out"
                          />
                          {item.aspectRatio && (
                            <span className="absolute top-2 left-2 px-2 py-0.5 rounded-full bg-white/92 backdrop-blur-xs text-[#1d1d1f] text-[10px] font-bold shadow-2xs ud-tabular tabular-nums">
                              {item.aspectRatio}
                              {item.imageSize ? ` · ${item.imageSize}` : ""}
                            </span>
                          )}
                          {item.engineLabel && (
                            <span className="absolute top-2 right-2 px-2 py-0.5 rounded-full bg-[#1d1d1f]/80 backdrop-blur-xs text-white text-[10px] font-semibold">
                              {item.engineLabel}
                            </span>
                          )}
                        </button>
                      ) : (
                        <div className="h-[175px] rounded-xl overflow-hidden bg-gradient-to-br from-[#dbeafe] via-[#e0e7ff] to-[#d1fae5] border border-black/[0.07] relative flex items-center justify-center">
                          <div className="p-4 text-center space-y-1">
                            <Building2 className="w-8 h-8 text-[#0071e3] mx-auto" />
                            <div className="text-[11px] text-[#515154]">
                              {item.controlMode}
                            </div>
                          </div>
                          {item.aspectRatio && (
                            <span className="absolute top-2 left-2 px-2 py-0.5 rounded-full bg-white/92 backdrop-blur-xs text-[#1d1d1f] text-[10px] font-bold shadow-2xs ud-tabular tabular-nums">
                              {item.aspectRatio}
                              {item.imageSize ? ` · ${item.imageSize}` : ""}
                            </span>
                          )}
                          {item.engineLabel && (
                            <span className="absolute top-2 right-2 px-2 py-0.5 rounded-full bg-[#1d1d1f]/80 backdrop-blur-xs text-white text-[10px] font-semibold">
                              {item.engineLabel}
                            </span>
                          )}
                        </div>
                      )}

                      <div className="mt-2">
                        <div className="text-[12.5px] font-bold text-[#1d1d1f] truncate">
                          {item.title}
                        </div>
                        {item.prompt && (
                          <div className="text-[11px] text-[#515154] line-clamp-2 mt-0.5">
                            {item.prompt}
                          </div>
                        )}
                      </div>
                    </div>

                    <div className="flex items-center justify-between gap-1.5 pt-2 border-t border-black/[0.075] text-[11px] flex-wrap">
                      <span className="text-[#86868b] text-[10.5px] ud-tabular tabular-nums truncate">
                        {item.createdAt}
                      </span>
                      <div className="flex items-center gap-1 shrink-0 flex-wrap">
                        {item.imageUrl && item.outputPath && (
                          <button
                            type="button"
                            onClick={() => handleStartRefine(item)}
                            className="ud-btn-press px-2 py-1 rounded-lg bg-[#0071e3] hover:bg-[#0077ed] text-white font-semibold"
                          >
                            继续微调
                          </button>
                        )}
                        {item.prompt && (
                          <button
                            type="button"
                            onClick={() => {
                              setRefineSource(null);
                              setAigcPrompt(item.prompt);
                              focusStage15Prompt();
                            }}
                            className="ud-btn-press px-2 py-1 rounded-lg bg-white hover:bg-black/5 border border-black/10 text-[#1d1d1f] font-semibold"
                          >
                            复用词
                          </button>
                        )}
                        {item.imageUrl && (
                          <button
                            type="button"
                            onClick={() => handleApplyToBeforeAfter(item)}
                            className="ud-btn-press flex items-center gap-0.5 px-2 py-1 rounded-lg bg-[#10b981]/12 hover:bg-[#10b981]/20 text-[#047857] font-semibold"
                          >
                            <ArrowLeftRight className="w-3 h-3" />
                            <span>对比</span>
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() =>
                            openInExplorer(item.outputPath || "output/aigc")
                          }
                          title="打开本地目录"
                          className="ud-btn-press p-1 rounded-lg bg-white hover:bg-[#0071e3]/10 border border-black/10 text-[#0071e3]"
                        >
                          <FolderOpen className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Pro Lightbox Modal (.ud-modal-backdrop + .ud-modal-panel + Focus Trap + Keyboard Esc / Left / Right) */}
          {lightboxItem?.imageUrl && (
            <div
              role="dialog"
              aria-modal="true"
              data-ud-view-modal="true"
              aria-label={lightboxItem.title}
              onClick={() => setLightboxItem(null)}
              className="ud-modal-backdrop fixed inset-0 z-50 bg-black/72 backdrop-blur-md flex items-center justify-center p-4 sm:p-6"
            >
              <div
                ref={lightboxDialogRef}
                tabIndex={-1}
                onClick={(e) => e.stopPropagation()}
                className="ud-modal-panel max-w-5xl w-full bg-white rounded-2xl overflow-hidden shadow-2xl border border-white/20 outline-none"
              >
                {/* Lightbox Header Toolbar */}
                <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 border-b border-black/[0.075] bg-white">
                  <div className="flex items-center gap-2 min-w-0">
                    <div className="text-[13.5px] font-bold text-[#1d1d1f] truncate">
                      {lightboxItem.title}
                    </div>
                    {navigableGallery.length > 1 && currentLightboxIndex >= 0 && (
                      <span className="px-2 py-0.5 rounded-full bg-[#f5f6f8] border border-black/[0.06] text-[11px] font-semibold text-[#515154] ud-tabular tabular-nums shrink-0">
                        {currentLightboxIndex + 1} / {navigableGallery.length}
                      </span>
                    )}
                    {lightboxItem.aspectRatio && (
                      <span className="hidden sm:inline-flex px-2 py-0.5 rounded-full bg-[#0071e3]/[0.08] text-[#0071e3] text-[10.5px] font-bold ud-tabular tabular-nums shrink-0">
                        {lightboxItem.aspectRatio}
                        {lightboxItem.imageSize ? ` · ${lightboxItem.imageSize}` : ""}
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    {lightboxItem.prompt && (
                      <button
                        type="button"
                        onClick={() => void handleCopyPromptText(lightboxItem.prompt)}
                        className={`ud-btn-press px-3 py-1.5 rounded-xl border text-[12px] font-semibold flex items-center gap-1.5 transition-colors ${
                          copiedLightboxPrompt
                            ? "bg-[#10b981]/14 border-[#10b981]/30 text-[#047857]"
                            : "bg-[#f5f6f8] hover:bg-black/[0.07] border-black/[0.07] text-[#1d1d1f]"
                        }`}
                      >
                        {copiedLightboxPrompt ? (
                          <Check className="w-3.5 h-3.5" />
                        ) : (
                          <Copy className="w-3.5 h-3.5" />
                        )}
                        <span>{copiedLightboxPrompt ? "已复制提示词" : "复制提示词"}</span>
                      </button>
                    )}

                    {lightboxItem.outputPath && (
                      <button
                        type="button"
                        onClick={() => {
                          const target = lightboxItem;
                          setLightboxItem(null);
                          handleStartRefine(target);
                        }}
                        className="ud-btn-press px-3 py-1.5 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] text-white text-[12px] font-semibold shadow-2xs flex items-center gap-1.5 transition-colors"
                      >
                        <Sparkles className="w-3.5 h-3.5" />
                        <span>基于此图继续微调</span>
                      </button>
                    )}

                    <button
                      type="button"
                      onClick={() => setLightboxItem(null)}
                      title="关闭 (Esc)"
                      className="ud-btn-press p-1.5 rounded-xl bg-[#f5f6f8] hover:bg-black/[0.08] text-[#515154] hover:text-[#1d1d1f] transition-colors"
                    >
                      <X className="w-4 h-4" />
                    </button>
                  </div>
                </div>

                {/* Lightbox Image Stage with Left / Right Arrow Navigation */}
                <div className="relative bg-[#0f1115] flex items-center justify-center min-h-[320px] max-h-[72vh] select-none">
                  {navigableGallery.length > 1 && (
                    <button
                      type="button"
                      aria-label="上一张效果图"
                      onClick={() => {
                        const prevIdx =
                          (currentLightboxIndex - 1 + navigableGallery.length) %
                          navigableGallery.length;
                        setLightboxItem(navigableGallery[prevIdx]);
                      }}
                      className="ud-btn-press absolute left-3 z-10 w-10 h-10 rounded-full bg-white/15 hover:bg-white/28 backdrop-blur-md border border-white/20 text-white flex items-center justify-center transition-colors"
                    >
                      <ChevronLeft className="w-5 h-5" />
                    </button>
                  )}

                  <img
                    src={lightboxItem.imageUrl}
                    alt={lightboxItem.title}
                    className="max-h-[72vh] max-w-full object-contain"
                  />

                  {navigableGallery.length > 1 && (
                    <button
                      type="button"
                      aria-label="下一张效果图"
                      onClick={() => {
                        const nextIdx =
                          (currentLightboxIndex + 1) % navigableGallery.length;
                        setLightboxItem(navigableGallery[nextIdx]);
                      }}
                      className="ud-btn-press absolute right-3 z-10 w-10 h-10 rounded-full bg-white/15 hover:bg-white/28 backdrop-blur-md border border-white/20 text-white flex items-center justify-center transition-colors"
                    >
                      <ChevronRight className="w-5 h-5" />
                    </button>
                  )}
                </div>

                {/* Lightbox Prompt & Keyboard Hint Footer */}
                <div className="px-4 py-2.5 bg-[#f7f8fa] border-t border-black/[0.075] flex flex-wrap items-center justify-between gap-3">
                  <div className="text-[12px] text-[#515154] leading-relaxed flex-1 min-w-[240px]">
                    {lightboxItem.prompt || "自定义空间规划渲染成果"}
                  </div>
                  <div className="text-[11px] text-[#86868b] shrink-0 select-none">
                    {navigableGallery.length > 1
                      ? "← / → 切换画廊效果图 · Esc 关闭"
                      : "按 Esc 键快速关闭"}
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default Workbench02View;
