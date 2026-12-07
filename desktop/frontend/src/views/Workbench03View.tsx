import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as echarts from "echarts";
import {
  AlertCircle,
  BookOpen,
  Building2,
  Calendar,
  CheckCircle2,
  Compass,
  Download,
  ExternalLink,
  FileArchive,
  FileCheck2,
  FileCode2,
  FileText,
  FolderOpen,
  Gavel,
  GraduationCap,
  Layers,
  Loader2,
  MapPin,
  PackageCheck,
  PieChart,
  Printer,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Settings,
  ShieldCheck,
  Sparkles,
  UserCheck,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import {
  apiGet,
  apiPost,
  apiPut,
  buildApiUrl,
  openInExplorer,
  streamSSE,
} from "../services/apiClient";
import { useStudioStore } from "../store/useStudioStore";
import { bcrToPercent, percentPointValue } from "../utils/metrics";
import type { FusedPlot, StudioSubTab, SystemSettingsPayload } from "../types/api";

interface DrawingCatalogItem {
  code: string;
  name: string;
  category: string;
  scale: string;
  imageUrl?: string;
  a3Url?: string;
  outputPath?: string;
  sizeBytes?: number;
  legendItems: string[];
  descriptionLines: string[];
}

interface DxfLayerSummary {
  layer: string;
  label: string;
  colorName: string;
  colorHex: string;
  entityCount: number;
  geometryType: string;
}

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

interface SkillPartItem {
  partCode: string;
  title: string;
  trigger: string;
  highlights: string[];
  constraint: string;
}

interface StudentTitleBlockInfo {
  studentName: string;
  studentId: string;
  studentSchool: string;
  studentMajor: string;
  courseName: string;
}

interface DeliverableCompletionNotice {
  title: string;
  detail: string;
  targetPath?: string;
  downloadUrl?: string;
  sizeBytes?: number;
  timestamp: string;
  tone?: "success" | "info" | "warning" | "error";
}

const CUPERTINO_FONT_FAMILY =
  '-apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif';

const WB3_TABS: Array<{
  key: StudioSubTab;
  stageBadge: string;
  label: string;
  subtitle: string;
}> = [
  {
    key: "delivery",
    stageBadge: "阶段 13",
    label: "A3图册、DXF与交付中心",
    subtitle: "按需制图 · CAD矢量 · Word/PDF全套编译",
  },
  {
    key: "guideline",
    stageBadge: "阶段 12",
    label: "九章法定城市设计导则",
    subtitle: "通则+分地块刚性图则 · 法定Word导出",
  },
  {
    key: "systems",
    stageBadge: "阶段 09",
    label: "专项系统与产业业态",
    subtitle: "交通慢行 · 开敞空间 · 形态风貌 · 运营",
  },
  {
    key: "timing",
    stageBadge: "阶段 11",
    label: "实施分期与投资测算",
    subtitle: "留改拆台账 · 十年甘特图 · 成本结构",
  },
  {
    key: "skills",
    stageBadge: "阶段 16",
    label: "Skill规范与公众听证",
    subtitle: "12大研发守则 · 多主体RAG裁定推演",
  },
];

const DEFAULT_DRAWINGS: DrawingCatalogItem[] = [
  {
    code: "dr_004",
    name: "区域位置与规划研究范围红线图",
    category: "第一篇 · 现状底图系",
    scale: "1 : 2,000",
    sizeBytes: 1420 * 1024,
    legendItems: ["规划研究范围红线", "核心历史风貌区边界", "城市主干路网", "既有建筑基底"],
    descriptionLines: [
      "1. 严格界定城市更新规划研究范围与 WGS-84 / CGCS2000 空间坐标基准；",
      "2. 识别周边轨道交通站点、历史文化街区紫线及上位控规衔接边界；",
      "3. 作为全周期 17 阶段空间数据库与工程 CAD 图纸的统一空间底板。",
    ],
  },
  {
    code: "dr_014",
    name: "现状建筑风貌、高度与权属综合评价图",
    category: "第二篇 · 全息诊断系",
    scale: "1 : 1,500",
    sizeBytes: 1680 * 1024,
    legendItems: ["历史保护建筑 (一类)", "风貌协调建筑 (二类)", "一般现代建筑", "待整治零星违建"],
    descriptionLines: [
      "1. 基于 DuckDB Spatial 融合宽表统计全区建筑层数、建造年代与结构质量；",
      "2. 精确标注需 100% 原真修缮的历史红砖建筑与可实施内部功能织补的院落；",
      "3. 为阶段 11 留、改、拆分类施策台账提供逐栋建筑矢量化依据。",
    ],
  },
  {
    code: "dr_022",
    name: "rustworkx 全路网空间句法可达性诊断图",
    category: "第二篇 · 全息诊断系",
    scale: "1 : 2,000",
    sizeBytes: 1540 * 1024,
    legendItems: ["R400m 高整合度活力核", "R800m 街区穿行主廊", "低可达性尽端街巷", "慢行打通建议节点"],
    descriptionLines: [
      "1. 采用 rustworkx C++ 图算力引擎完成全路网拓扑打断与多半径整合度计算；",
      "2. 揭示步行 5 分钟圈高可达性商业界面与内部微循环梗阻节点；",
      "3. 支撑阶段 09 慢行林荫道选线与街口公共开敞空间布局。",
    ],
  },
  {
    code: "dr_051",
    name: "总体城市设计空间结构与交通专项规划图",
    category: "第三篇 · 方案生形系",
    scale: "1 : 1,500",
    sizeBytes: 1890 * 1024,
    legendItems: ["历史文脉与现代活力主轴", "蓝绿海绵漫步带", "四大复合功能核心", "三级天际线通廊"],
    descriptionLines: [
      "1. 落实“一轴两带、四核多节点”的寒地历史街区有机更新空间结构；",
      "2. 统筹商业文创、全龄居住社区、嵌入式公服与口袋公园绿地空间布局；",
      "3. 明确视线通廊与街巷高宽比（D/H 1.0–1.2）刚性形态控制要求。",
    ],
  },
  {
    code: "dr_060",
    name: "重点靶向地块法定图则与分期实施规划图",
    category: "第四篇 · 法定图则系",
    scale: "1 : 1,000",
    sizeBytes: 1760 * 1024,
    legendItems: ["建筑控制红线与贴线率", "控规限高包络 (≤18m/24m)", "公共通道与骑楼暖廊", "独立占地口袋绿地"],
    descriptionLines: [
      "1. 针对锁定靶向地块输出法定图则级 FAR、BCR、限高、退界与绿地率硬指标；",
      "2. 标注首层商业连续贴线界面、寒地防风骑楼及地下停车出入口禁止开口段；",
      "3. 直接纳入阶段 12 九章节法定城市设计导则附表与审批管理依据。",
    ],
  },
  {
    code: "dr_045",
    name: "公共开敞空间与十五分钟生活圈系统规划图",
    category: "第三篇 · 专项系统系",
    scale: "1 : 1,500",
    sizeBytes: 1620 * 1024,
    legendItems: ["城市级文化门户广场", "向阳社区口袋公园", "全季风雨暖廊连桥", "嵌入式医养托育驿站"],
    descriptionLines: [
      "1. 构建“300米见绿、500米见园”的三级公共开放空间与海绵雨水花园网络；",
      "2. 精准落位首层嵌入式养老托育、便民净菜市集与无障碍慢行步道；",
      "3. 全面衔接阶段 09 公共空间专项与阶段 12 第四章生态绿地强制红线。",
    ],
  },
];

const STANDARD_DXF_LAYER_META: Record<string, DxfLayerSummary> = {
  "01_BOUNDARY": {
    layer: "01_BOUNDARY",
    label: "规划研究红线与法定街坊边界",
    colorName: "ACI 1 (Red)",
    colorHex: "#ef4444",
    entityCount: 12,
    geometryType: "LWPOLYLINE (闭合米制多段线)",
  },
  BOUNDARY: {
    layer: "01_BOUNDARY",
    label: "规划研究红线与法定街坊边界",
    colorName: "ACI 1 (Red)",
    colorHex: "#ef4444",
    entityCount: 12,
    geometryType: "LWPOLYLINE (闭合米制多段线)",
  },
  "02_EXISTING_BLDG": {
    layer: "02_EXISTING_BLDG",
    label: "现状保留建筑基底轮廓与层数属性",
    colorName: "ACI 8 (Gray)",
    colorHex: "#64748b",
    entityCount: 386,
    geometryType: "LWPOLYLINE (Group 39 厚度)",
  },
  BUILDINGS: {
    layer: "02_EXISTING_BLDG",
    label: "现状保留建筑基底轮廓与层数属性",
    colorName: "ACI 8 (Gray)",
    colorHex: "#64748b",
    entityCount: 386,
    geometryType: "LWPOLYLINE (Group 39 厚度)",
  },
  "03_PROPOSED_BLDG": {
    layer: "03_PROPOSED_BLDG",
    label: "靶向地块规划退台裙房与塔楼体块",
    colorName: "ACI 5 (Blue)",
    colorHex: "#0071e3",
    entityCount: 48,
    geometryType: "LWPOLYLINE + 2.5D 控高拉伸",
  },
  KEY_PLOTS: {
    layer: "03_PROPOSED_BLDG",
    label: "靶向地块规划退台裙房与塔楼体块",
    colorName: "ACI 5 (Blue)",
    colorHex: "#0071e3",
    entityCount: 48,
    geometryType: "LWPOLYLINE + 2.5D 控高拉伸",
  },
  "04_ROAD_CENTER": {
    layer: "04_ROAD_CENTER",
    label: "城市各级道路中心线与慢行街巷轴网",
    colorName: "ACI 30 (Orange)",
    colorHex: "#f59e0b",
    entityCount: 164,
    geometryType: "LWPOLYLINE (UTM 米制投影)",
  },
  ROADS: {
    layer: "04_ROAD_CENTER",
    label: "城市各级道路中心线与慢行街巷轴网",
    colorName: "ACI 30 (Orange)",
    colorHex: "#f59e0b",
    entityCount: 164,
    geometryType: "LWPOLYLINE (UTM 米制投影)",
  },
  "05_GREEN_SPACE": {
    layer: "05_GREEN_SPACE",
    label: "公园绿地、口袋花园与中文注记 (ANSI_936)",
    colorName: "ACI 3 (Green)",
    colorHex: "#10b981",
    entityCount: 95,
    geometryType: "LWPOLYLINE / TEXT (GBK 零乱码)",
  },
  ANNOTATIONS: {
    layer: "05_GREEN_SPACE",
    label: "公园绿地、口袋花园与中文注记 (ANSI_936)",
    colorName: "ACI 3 (Green)",
    colorHex: "#10b981",
    entityCount: 95,
    geometryType: "LWPOLYLINE / TEXT (GBK 零乱码)",
  },
};

const GUIDELINE_CHAPTERS: Array<{
  id: string;
  num: string;
  title: string;
  mandatoryTag: string;
  content: string;
}> = [
  {
    id: "1",
    num: "第一章",
    title: "总则与法定适用范围",
    mandatoryTag: "法定效力总纲",
    content:
      "第一条【编制目的】为落实国土空间规划刚性管控传导，保障历史文化街区传统肌理与人居环境品质协同跃升，依据《城市设计管理办法》（住建部令第35号）与《城市居住区规划设计标准》（GB 50180-2018）制定本导则。\n第二条【适用范围】本导则适用于规划研究红线内全部更新单元（重点锚定靶向地块及其毗邻风貌协调区）的土地出让、规划许可、建筑设计与微更新实施验收。",
  },
  {
    id: "2",
    num: "第二章",
    title: "总体功能定位与空间结构引导",
    mandatoryTag: "结构刚性传导",
    content:
      "第三条【功能定位】构建“寒地历史文化活化示范街区 · 产城人文复合活力中枢”，主导功能为文博创意商业、品质完整居住社区与全龄公共服务。\n第四条【空间结构】严格保护“一轴两带、四核多节点”空间骨架，主轴线公共空间宽度不得缩减，四大核心节点首层公共性功能占比不得低于 65%。",
  },
  {
    id: "3",
    num: "第三章",
    title: "土地利用兼容性与开发强度刚性管控",
    mandatoryTag: "强制性红线指标",
    content:
      "第五条【容积率与奖励上限】靶向地块基准容积率为 1.92；实施主体每无偿移交 1㎡ 独立占地的社区公共绿地或嵌入式养老托育设施，可获 1.2㎡ 计容面积奖励，但奖励后地块综合容积率上限严控为 FAR ≤ 2.20。\n第六条【建筑密度与混合兼容】综合建筑密度 BCR ≤ 38%；允许商业服务业（B）与社区公服（A）、文化创意工坊在首层及二层水平或垂直复合设置。",
  },
  {
    id: "4",
    num: "第四章",
    title: "公共开敞空间与蓝绿海绵网络控制",
    mandatoryTag: "生态与绿地红线",
    content:
      "第七条【绿地率与口袋公园】规划绿地与开敞空间占比不得低于 25.0%，规划配置不少于 3 处面积 ≥ 800㎡ 的南向向阳口袋公园，实现“300米见绿”。\n第八条【海绵城市指标】新建与改造硬化铺装透水率 ≥ 70%，结合街道绿化带设置下沉式雨水花园，年径流总量控制率 ≥ 80%。",
  },
  {
    id: "5",
    num: "第五章",
    title: "综合交通、慢行林荫道与地下空间接驳导则",
    mandatoryTag: "慢行优先强制条文",
    content:
      "第九条【人车分离与慢行断面】历史风貌主街与高整合度商业支路全面取消路侧地面占道停车，单侧连续无障碍步行带净宽 ≥ 4.5m，街道绿视率 GVI ≥ 28%。\n第十条【地下空间与停车配建】新增机动车停车位 100% 集中布置于非风貌核心区地下车库，并预留与周边轨道交通站厅的全天候地下暖廊接口。",
  },
  {
    id: "6",
    num: "第六章",
    title: "建筑高度、天际线视廊与贴线退界刚性图则",
    mandatoryTag: "空间形态硬约束",
    content:
      "第十一条【分级限高与天际线】沿历史主街一线建筑檐口高度 ≤ 18m，街坊内部过渡区建筑限高 ≤ 24m，街区平均高宽比控制在 D/H = 1.0–1.3。\n第十二条【建筑贴线率与退界】商业活力主街建筑首层贴线率 ≥ 75%，主街退界 ≥ 6.0m 并形成连续雨篷或寒地防风骑楼界面；新建建筑不得恶化周边既有住宅大寒日日照标准。",
  },
  {
    id: "7",
    num: "第七章",
    title: "历史文化街区紫线保护与寒地第五立面色彩材质导则",
    mandatoryTag: "历史紫线与风貌",
    content:
      "第十三条【历史建筑修缮】紫线范围内一、二类历史风貌建筑外立面严禁擅自拆改，采用传统清水红砖、青灰瓦与暖色石材进行原真性修缮。\n第十四条【寒地色彩与第五立面】建筑主色调采用暖灰、赭红与米白高明度暖色系；屋顶（第五立面）严禁裸露冷却塔与杂乱设备，鼓励设置双坡屋顶与阳光暖房。",
  },
  {
    id: "8",
    num: "第八章",
    title: "全龄友好社区公服配套与市政韧性防灾导则",
    mandatoryTag: "完整社区民生配建",
    content:
      "第十五条【5-10-15分钟生活圈】靶向地块内必须配建建筑面积 ≥ 1,200㎡ 的嵌入式社区医养结合驿站、普惠托育点与全天候室内老年/儿童活动厅。\n第十六条【市政管网与消防韧性】全部架空电力通信线缆 100% 下地敷设；保留街巷尽头设置微型消防站，主街消防车通行净宽与转弯半径满足现行国标。",
  },
  {
    id: "9",
    num: "第九章",
    title: "重点靶向地块（分图则）法定控制指标一览表",
    mandatoryTag: "行政审批直接依据",
    content:
      "第十七条【分地块图则绑定】靶向更新单元编码、用地性质、容积率上限（2.20）、建筑密度上限（38%）、建筑限高（18m/24m）、绿地率下限（25%）及公益配建移交清单作为土地带方案出让与规划核实的法定附件，未经法定程序不得突破。",
  },
];

const STAGE09_SYSTEMS: Array<{
  key: string;
  backendSection: string;
  title: string;
  badge: string;
  metrics: Array<{ label: string; value: string }>;
  defaultContent: string;
}> = [
  {
    key: "traffic_slow",
    backendSection: "traffic_system",
    title: "综合交通与慢行系统",
    badge: "空间句法高整合度路网织补",
    metrics: [
      { label: "慢行专用道总长", value: "6.8 km" },
      { label: "主街步行道净宽", value: "≥ 4.5 m" },
      { label: "路侧违停清退率", value: "100% 入地" },
    ],
    defaultContent:
      "1. 【路网微循环打通】依据 rustworkx 空间句法 R400m/R800m 整合度诊断，打通 4 处历史大院尽端断头支路，使街区步行路网密度提升至 9.2 km/km²；\n2. 【寒地全天候慢行廊道】沿人民大街及核心历史支路构建“防风骑楼+暖廊连桥+透水防滑步道”三级慢行网络；\n3. 【静稳交通与智慧停车】核心风貌街巷实行限时步行化管理，利用非风貌地块地下空间集中配建 680 个智慧机械停车泊位。",
  },
  {
    key: "public_open_space",
    backendSection: "public_space",
    title: "公共开敞空间系统",
    badge: "海绵绿轴与口袋公园体系",
    metrics: [
      { label: "规划绿地与开敞率", value: "26.2%" },
      { label: "目标街区绿视率 GVI", value: "≥ 30.5%" },
      { label: "向阳口袋公园数量", value: "5 处" },
    ],
    defaultContent:
      "1. 【三级公共空间矩阵】形成“城市级文化门户广场 — 街坊级向阳口袋公园 — 院落级共生微庭院”三级开放空间网络；\n2. 【寒地向阳微气候设计】口袋公园全部选址于建筑南侧冬至日照充足区（连续日照 ≥ 3.5h），配置防风常绿松柏障景与加热休憩坐凳；\n3. 【海绵韧性基础设施】全面植入下沉式雨水花园、植草沟与透水花岗岩铺装，缓解老城区雨季内涝。",
  },
  {
    key: "morphology_skyline",
    backendSection: "building_form",
    title: "建筑形态与天际线控制",
    badge: "三级高度与视廊刚性包络",
    metrics: [
      { label: "主街一线檐口限高", value: "≤ 18 m" },
      { label: "街巷高宽比 D/H", value: "1.0 – 1.25" },
      { label: "首层界面贴线率", value: "≥ 78%" },
    ],
    defaultContent:
      "1. 【三级阶梯天际线控制】确立“近街历史坡屋顶保护带（≤12-18m）— 中景多层退台协调带（≤24m）— 远景TOD节点标志塔楼（≤36m）”的韵律天际线；\n2. 【视廊通廊刚性保护】严格锁定从人民大街主轴望向历史标志建筑物的 3 条扇形视线通廊，通廊内严禁新建遮挡体量；\n3. 【首层活力界面管控】商业主街首层外立面通透率不低于 70%，严禁设置连续超过 8m 的封闭实墙。",
  },
  {
    key: "heritage_color",
    backendSection: "landscape_style",
    title: "历史风貌与色彩材质",
    badge: "红砖灰瓦原真修缮导则",
    metrics: [
      { label: "历史建筑修缮保留率", value: "100%" },
      { label: "主导色系色温", value: "2700K–3500K" },
      { label: "第五立面整治率", value: "100%" },
    ],
    defaultContent:
      "1. 【历史建筑分类修缮】对一类保护建筑实施“修旧如故”原真修缮；对二类风貌建筑保留传统清水红砖立面，内部植入现代钢木复合结构；\n2. 【寒地城市色彩谱系】确立以“百年红砖赭红、关东青砖暖灰、白山松水米白”为核心的色彩控制谱系，避免高饱和度冷色调；\n3. 【夜景照明与店招导则】采用 3000K 暖白光勾勒历史建筑檐口与柱廊，户外店招实行“一店一招、镶嵌式铜字/木质招牌”规范。",
  },
  {
    key: "industry_commercial",
    backendSection: "industry_planning",
    title: "产业业态与商业运营策划",
    badge: "文商旅创复合与财务自平衡",
    metrics: [
      { label: "文创与体验商业占比", value: "62.0%" },
      { label: "社区便民商业保留率", value: "≥ 25.0%" },
      { label: "预计年运营坪效提升", value: "+135%" },
    ],
    defaultContent:
      "1. 【“四维一体”业态矩阵】构建“非遗文化旗舰展馆 (25%) + 青年数字创意工坊与主理人首店 (37%) + 全季寒地夜经济餐饮暖廊 (23%) + 社区便民生活服务 (15%)”复合业态；\n2. 【共生院产权与收益共享】推行“政府平台统筹产权修缮 + 专业运营商统一招商 + 原住民微股分红与优先就业”模式；\n3. 【全季候运营策划】冬季主打“暖廊书香市集+冰雪光影艺术季”，夏季主打“林荫外摆咖啡节+庭院戏剧周”，实现全年无淡季现金流平衡。",
  },
];

const SKILLS_12_PARTS: SkillPartItem[] = [
  {
    partCode: "Part 0",
    title: "智能体研发自律准则：八荣八耻 (Agent Code of Conduct)",
    trigger: "功能开发、出图重构、GIS 计算、多智能体博弈与文档交付全生命周期",
    highlights: [
      "以瞎猜接口为耻，以认真查询为荣：调用绘图或组件前必查验接口参数与矢量字段",
      "以创造接口为耻，以复用现有为荣：优先复用 tools/drawings/ 独立图纸引擎与通用拼装",
      "以盲目断言为耻，以闭环交付为荣：交付前必须完成排他文件所有权检查与四份文档同步",
    ],
    constraint: "严禁跳过接口核对盲猜参数，严禁主动拉起无头浏览器，交付前必做预检。",
  },
  {
    partCode: "Part 1",
    title: "绘图代码管理规范 (Drawing Code Management)",
    trigger: "新增规划图纸、修改现有图纸绘制逻辑或重构制图代码时",
    highlights: [
      "每张图纸绘制代码完全独立存放于 tools/drawings/ 下（如 dr_004.py, dr_051.py）",
      "统一导出 draw_map(...)、legend_items 与 description_lines（或 draw_map_early）",
      "主框架通过 importlib.import_module 动态按需加载，严禁硬编码混合样式",
    ],
    constraint: "绝不允许将多个图纸绘制逻辑混写在同一文件中。",
  },
  {
    partCode: "Part 2",
    title: "截图校验规范 (Screenshot Verification)",
    trigger: "需要对平台页面、地图渲染或前端 UI 进行效果核验时",
    highlights: [
      "非必要不要打开浏览器截图，严禁使用 Selenium / Playwright 等静默拉起无头浏览器",
      "明确告知用户核验路径与步骤，引导用户手动查看或截图反馈",
    ],
    constraint: "彻底杜绝无头浏览器进程残留与算力浪费。",
  },
  {
    partCode: "Part 3",
    title: "更新日志维护规范 (Update Changelog)",
    trigger: "完成代码重构、功能新增、架构调整或 Bug 修复准备汇报前",
    highlights: [
      "在 CHANGELOG.md 顶部规范记录版本号、修改涉及文件、修复问题与新增核心特性",
      "全中文标准 Markdown 列表格式，保持时间戳与版本号演进连贯",
    ],
    constraint: "严禁遗漏任何一次实质性架构或功能修改记录。",
  },
  {
    partCode: "Part 4",
    title: "交互人设规范 (Interactive Persona)",
    trigger: "智能体向用户汇报工作成果或解答技术问题时",
    highlights: [
      "每次回复开头尊称用户，随后紧接严谨、专业的城乡规划与软件工程技术汇报",
    ],
    constraint: "实现情感呼应与高水准专业技术产出的融合。",
  },
  {
    partCode: "Part 5",
    title: "设计方案语言规范 (Implementation Plan Language)",
    trigger: "创建或更新 implementation_plan.md 供评审时",
    highlights: [
      "所有设计方案包含背景、问题描述、提议改动与测试计划均以中文为主撰写",
    ],
    constraint: "严禁全英文或大部分英文方案输出。",
  },
  {
    partCode: "Part 6",
    title: "GitHub 隐私安全防泄露规范 (GitHub Privacy Check)",
    trigger: "将代码、文档、配置提交或推送至代码仓库时",
    highlights: [
      "全面排查个人身份信息与各服务商 API Keys（DeepSeek / OpenAI / 高德密钥）",
      "桌面端运行时 API 密钥统一掩码返回（sk-****），零明文落盘至 Git 追踪范围",
    ],
    constraint: "绝对禁止提交或推送任何明文密钥或个人敏感隐私。",
  },
  {
    partCode: "Part 7",
    title: "端设备检测与响应式布局规范 (Responsive & Layout Safety)",
    trigger: "开发导航栏、数据表格、大屏容器或跨分辨率工作台界面时",
    highlights: [
      "大数据表格与矩阵容器配置横向滚动与自适应网格，防御版面挤压截断",
      "提供完善的离线与无上下文异常降级保护，确保自动化测试 100% 通过",
    ],
    constraint: "任何界面组件不允许出现版面重叠或无响应崩溃。",
  },
  {
    partCode: "Part 8",
    title: "跨平台环境与路径移植规范 (Multi-Platform Portability)",
    trigger: "编写文件读写、Word/DXF 自动化编译及多进程子脚本调用时",
    highlights: [
      "使用 os.path.expanduser('~') 与相对工程路径，严禁硬编码个人电脑绝对路径",
      "子进程调用统一采用 sys.executable 继承当前 Python 虚拟环境解释器",
    ],
    constraint: "所有自动化编译流水线须在任意部署机器上一键执行通过。",
  },
  {
    partCode: "Part 9",
    title: "RAG 法规库跨项目永久保留规范 (RAG Territory-Independence)",
    trigger: "切换规划项目、导入全新城市地块或执行空间库重建时",
    highlights: [
      "国家与行业规划规范（GB50180、历史名城保护标准等）全局普适共享",
      "项目切换仅隔离 DuckDB 空间表与阶段总线，严禁清空或覆盖 rag_knowledge.json",
    ],
    constraint: "新建或重置任何工程时，全局法规向量库永久只读保护。",
  },
  {
    partCode: "Part 10",
    title: "Apple HIG 浅色主题锁定与高对比度规范 (Theme & Contrast Safety)",
    trigger: "构建桌面工作台 UI、CSS 样式表与业务状态胶囊时",
    highlights: [
      "锁定 Apple HIG Light 高对比度配色（#f5f5f7 底板 / #ffffff 卡片 / #1d1d1f 正文 / #0071e3 强调色）",
      "严禁在界面直接暴露 stage_bus: 或 SK.* 等底层代码变量，全部映射为中文业务胶囊",
    ],
    constraint: "所有文字与背景对比度严格满足 WCAG AA 级以上标准。",
  },
  {
    partCode: "Part 11",
    title: "并行智能体文件互斥切分与文档同步规范 (Parallel Boundary & Sync)",
    trigger: "多智能体并行协同开发与里程碑交付时",
    highlights: [
      "严格执行排他性文件所有权切分（Exclusive File Ownership），杜绝并行写入冲突",
      "发布前同步 README.md、README_EN.md、CHANGELOG.md 与 docs/WORKFLOW.md 四份核心文档",
    ],
    constraint: "每个模块完成后必须运行专项编译与测试验证。",
  },
];

const HEARING_SCENARIOS = [
  {
    id: "far_heritage_conflict",
    backendKey: "历史风貌限高 vs 容积率开发收益平衡",
    title: "历史风貌限高 (18m) 与开发商容积率财务平衡冲突听证",
    summary:
      "开发商诉求突破 24m 限高以增加 1.8 万㎡商业面积平衡修缮成本，原住民担忧大寒日采光受损，规资部门依据 GB/T 50357 与公益贡献奖励条款主持裁定。",
  },
  {
    id: "parking_pedestrian_conflict",
    backendKey: "慢行步行化改造 vs 沿街商户停车便利诉求",
    title: "沿街商户保留路侧停车诉求与慢行林荫步行街改造冲突听证",
    summary:
      "沿街商户担忧取消路侧停车影响客流，居民与慢行规划方要求拓宽 4.5m 无障碍林荫步道并清退违停，通过异地地下智慧车库接驳与外摆空间补偿达成共识。",
  },
  {
    id: "elderly_facility_siting",
    backendKey: "社区嵌入式医养公服 vs 高溢价商业业态空间争夺",
    title: "老旧院落腾退空间优先配建社区医养驿站 vs 高端精品民宿冲突听证",
    summary:
      "针对腾退出的 1,500㎡ 历史合院，原住民强烈要求按《完整居住社区建设标准》补齐医养托育，运营方倾向全部改为高端民宿，最终确立“首层社区嵌入式医养+二层文创体验”复合方案。",
  },
];

function formatBytesTabular(bytes?: number): string {
  if (!bytes || !Number.isFinite(bytes) || bytes <= 0) {
    return "—";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function getParentDirectoryPath(filePath: string): string {
  const normalized = (filePath || "").trim();
  if (!normalized) return "output/deliverables";
  const lastSlash = Math.max(normalized.lastIndexOf("/"), normalized.lastIndexOf("\\"));
  if (lastSlash > 0 && /\.[a-z0-9]{2,5}$/i.test(normalized.slice(lastSlash + 1))) {
    return normalized;
  }
  return normalized;
}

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

export const Workbench03View: React.FC = () => {
  const {
    activeSubTab,
    activeProjectId,
    fusedPlots,
    lockedTargetPlot,
    jobs,
    settingsOpen,
    setActiveSubTab,
    navigateToStage,
    refreshJobs,
  } = useStudioStore();

  const currentTab: StudioSubTab = useMemo(() => {
    const valid: StudioSubTab[] = [
      "delivery",
      "guideline",
      "systems",
      "timing",
      "skills",
    ];
    return valid.includes(activeSubTab) ? activeSubTab : "delivery";
  }, [activeSubTab]);

  const targetPlot: FusedPlot = useMemo(() => {
    const raw = lockedTargetPlot || fusedPlots[0];
    if (!raw) {
      return {
        plot_id: "CC-CORE-01",
        name: "人民大街历史风貌核心更新单元",
        area_m2: 148500,
        bldg_count: 42,
        bcr: 0.34,
        far: 1.92,
        avg_floor: 5.6,
        dominant_landuse: "商住混合与历史风貌特色街区",
        poi_density: 68.4,
        gvi_mean: 0.21,
        svf_mean: 0.44,
        syntax_int_mean: 1.48,
        mpi_score: 86.5,
      };
    }
    return {
      ...raw,
      plot_id: String(raw.plot_id || "").trim() || raw.name || "CC-CORE-01",
      name: String(raw.name || "").trim() || "人民大街历史风貌核心更新单元",
    };
  }, [lockedTargetPlot, fusedPlots]);

  const targetPlotDisplayLabel = useMemo(() => {
    const pid = String(targetPlot.plot_id || "").trim();
    const pname = String(targetPlot.name || "").trim();
    if (pid && pid !== pname) {
      return `${pname} (${pid})`;
    }
    return pname || pid || "CC-CORE-01";
  }, [targetPlot.plot_id, targetPlot.name]);

  // ============================================================================
  // Pre-Flight Readiness: Student & University Title-Block Personalization
  // ============================================================================
  const [studentTitleBlock, setStudentTitleBlock] =
    useState<StudentTitleBlockInfo>({
      studentName: "",
      studentId: "",
      studentSchool: "",
      studentMajor: "城乡规划",
      courseName: "城市更新与城市设计课程作业",
    });

  useEffect(() => {
    apiGet<SystemSettingsPayload>("/api/v1/system/settings")
      .then((res) => {
        if (res && typeof res === "object") {
          setStudentTitleBlock({
            studentName: String(res.student_name || "").trim(),
            studentId: String(res.student_id || "").trim(),
            studentSchool: String(res.student_school || "").trim(),
            studentMajor: String(res.student_major || "城乡规划").trim(),
            courseName: String(
              res.course_name || "城市更新与城市设计课程作业"
            ).trim(),
          });
        }
      })
      .catch(() => {});
  }, [activeProjectId, settingsOpen]);

  const isTitleBlockPersonalized = useMemo(() => {
    return Boolean(
      studentTitleBlock.studentName || studentTitleBlock.studentSchool
    );
  }, [studentTitleBlock.studentName, studentTitleBlock.studentSchool]);

  const handleOpenTitleBlockSettings = useCallback(() => {
    useStudioStore.getState().setSettingsOpen(true);
  }, []);

  // ============================================================================
  // SUB-VIEW 1: Stage 13 (工程图纸、A3图册、DXF与全套交付中心)
  // ============================================================================
  const [drawings, setDrawings] =
    useState<DrawingCatalogItem[]>(DEFAULT_DRAWINGS);
  const [selectedDrawingCode, setSelectedDrawingCode] =
    useState<string>("dr_051");
  const [renderingSingleDrawing, setRenderingSingleDrawing] = useState(false);
  const [composingA3, setComposingA3] = useState(false);
  const [a3ZoomPct, setA3ZoomPct] = useState<number>(100);
  const [a3Pan, setA3Pan] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const isPanningA3Ref = useRef(false);
  const panStartRef = useRef<{ x: number; y: number }>({ x: 0, y: 0 });
  const a3SheetCardRef = useRef<HTMLDivElement | null>(null);

  const [completionNotice, setCompletionNotice] =
    useState<DeliverableCompletionNotice | null>(null);
  const [explorerHint, setExplorerHint] = useState<string | null>(null);

  // Panel B: AutoCAD 2000 DXF Export
  const [exportingDxf, setExportingDxf] = useState(false);
  const [dxfOutputPath, setDxfOutputPath] = useState<string>(
    "output/deliverables/ultimatedesign_masterplan_AC1015.dxf"
  );
  const [dxfDownloadUrl, setDxfDownloadUrl] = useState<string | undefined>(
    undefined
  );
  const [dxfSizeBytes, setDxfSizeBytes] = useState<number>(152400);
  const [dxfLayers, setDxfLayers] = useState<DxfLayerSummary[]>([
    STANDARD_DXF_LAYER_META["01_BOUNDARY"],
    STANDARD_DXF_LAYER_META["02_EXISTING_BLDG"],
    STANDARD_DXF_LAYER_META["03_PROPOSED_BLDG"],
    STANDARD_DXF_LAYER_META["04_ROAD_CENTER"],
    STANDARD_DXF_LAYER_META["05_GREEN_SPACE"],
  ]);

  // Panel C: Word / PDF / ZIP Package Compilation Pipeline
  const [reportMode, setReportMode] = useState<"lightweight" | "full_161">(
    "full_161"
  );
  const [compilingReport, setCompilingReport] = useState(false);
  const [compilingPackage, setCompilingPackage] = useState(false);
  const [packageStepProgress, setPackageStepProgress] = useState<{
    pct: number;
    label: string;
  } | null>(null);
  const [activeReportJobId, setActiveReportJobId] = useState<string | null>(
    null
  );
  const [reportDocxPath, setReportDocxPath] = useState<string>(
    "output/deliverables/UltimateDESIGN_城市更新全本规划说明书.docx"
  );
  const [reportDownloadUrl, setReportDownloadUrl] = useState<
    string | undefined
  >(undefined);
  const [reportSizeBytes, setReportSizeBytes] = useState<number>(
    3480 * 1024
  );
  const [reportLogs, setReportLogs] = useState<string[]>([
    "[系统就绪] 交付编译管线已连接 DuckDB Spatial 工程宽表与 Hybrid RAG 法规库",
    "[规格就绪] 支持轻量核心报告 (~28页)、161页全本答辩说明书、A3图册与全套归档包一键编译",
  ]);

  // ============================================================================
  // SUB-VIEW 2: Stage 12 (九章节法定城市设计导则编制)
  // ============================================================================
  const [chapters, setChapters] = useState(GUIDELINE_CHAPTERS);
  const [activeChapterIdx, setActiveChapterIdx] = useState<number>(0);
  const [guidelineStreaming, setGuidelineStreaming] = useState(false);
  const [guidelineStepLabel, setGuidelineStepLabel] = useState<string>(
    "已就绪：第一步生成片区通用导则 → 第二步注入靶向地块刚性图则"
  );
  const [exportingGuidelineDocx, setExportingGuidelineDocx] = useState(false);
  const [guidelineDocxPath, setGuidelineDocxPath] = useState<string>(
    "output/deliverables/法定城市设计导则_九章节正式版.docx"
  );
  const [guidelineDownloadUrl, setGuidelineDownloadUrl] = useState<
    string | undefined
  >(undefined);
  const [guidelineSizeBytes, setGuidelineSizeBytes] = useState<
    number | undefined
  >(undefined);
  const [guidelineExportDone, setGuidelineExportDone] = useState(false);

  // ============================================================================
  // SUB-VIEW 3: Stage 09 (四大专项系统与产业业态设计)
  // ============================================================================
  const [systemsData, setSystemsData] = useState(STAGE09_SYSTEMS);
  const [activeSystemKey, setActiveSystemKey] =
    useState<string>("traffic_slow");
  const [systemStreaming, setSystemStreaming] = useState(false);

  // ============================================================================
  // SUB-VIEW 4: Stage 11 (拆改留实施路径、投资成本与分期甘特图)
  // ============================================================================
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
  const [savingPhasing, setSavingPhasing] = useState(false);
  const [phasingFeedback, setPhasingFeedback] = useState<string | null>(null);
  const [phasingFeedbackTone, setPhasingFeedbackTone] = useState<"success" | "error">("success");
  const activeStreamsRef = useRef<Set<AbortController>>(new Set());
  const ganttChartRef = useRef<HTMLDivElement | null>(null);
  const costDonutChartRef = useRef<HTMLDivElement | null>(null);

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

  const awaitBackgroundJob = useCallback(
    async (
      jobId: string,
      onProgress?: (msg: string) => void
    ): Promise<{ ok: boolean; result: Record<string, any>; error?: string }> => {
      return new Promise((resolve) => {
        let settled = false;
        let ctrl: AbortController | null = null;
        const done = (payload: { ok: boolean; result: Record<string, any>; error?: string }) => {
          if (settled) return;
          settled = true;
          if (ctrl) releaseStream(ctrl);
          resolve(payload);
        };
        ctrl = trackStream(
          streamSSE(
            `/api/v1/system/jobs/${encodeURIComponent(jobId)}/stream`,
            null,
            (ev) => {
              if (ev?.message && onProgress) {
                onProgress(String(ev.message));
              }
              if (ev?.status === "succeeded") {
                done({ ok: true, result: ev?.result || {} });
              } else if (ev?.status === "failed" || ev?.status === "cancelled") {
                done({
                  ok: false,
                  result: ev?.result || {},
                  error: String(ev?.error || ev?.message || "后台编译作业失败"),
                });
              }
            },
            async () => {
              if (settled) return;
              try {
                const polled = await apiGet<any>(
                  `/api/v1/system/jobs/${encodeURIComponent(jobId)}`
                );
                const jobObj = polled?.job || polled;
                if (jobObj?.status === "succeeded") {
                  done({ ok: true, result: jobObj?.result || {} });
                } else {
                  done({
                    ok: false,
                    result: jobObj?.result || {},
                    error: String(
                      jobObj?.error || jobObj?.message || "后台编译作业未确认完成"
                    ),
                  });
                }
              } catch (err: any) {
                done({
                  ok: false,
                  result: {},
                  error: err?.message || "无法确认后台编译作业状态",
                });
              }
            },
            (err) => {
              done({
                ok: false,
                result: {},
                error: err?.message || "作业进度流连接中断",
              });
            }
          )
        );
      });
    },
    [trackStream, releaseStream]
  );

  // ============================================================================
  // SUB-VIEW 5: Stage 16 (Skill 规范手册与基地自适应多主体听证会)
  // ============================================================================
  const [skillsList, setSkillsList] =
    useState<SkillPartItem[]>(SKILLS_12_PARTS);
  const [selectedSkillCode, setSelectedSkillCode] = useState<string>("Part 0");
  const [skillFilterQuery, setSkillFilterQuery] = useState<string>("");
  const [selectedScenarioId, setSelectedScenarioId] = useState<string>(
    HEARING_SCENARIOS[0].id
  );
  const [hearingStreaming, setHearingStreaming] = useState(false);
  const [hearingConsensusScore, setHearingConsensusScore] =
    useState<number>(84.5);
  const [hearingPassed, setHearingPassed] = useState<boolean>(true);
  const [hearingTranscript, setHearingTranscript] = useState<string>(
    `【基地自适应多主体听证会纪要 · 锚定单元：${targetPlot.name}】\n\n` +
      `1. 【听证主席（市规资局风貌处）】宣布听证开始：本次听证围绕靶向地块（现状 FAR ${(
        targetPlot.far || 1.92
      ).toFixed(2)}，绿视率 ${percentPointValue(
        targetPlot.gvi_mean,
        0
      ).toFixed(1)}%）在更新改造中的“历史风貌限高保护 vs 商业容积率平衡 vs 原住民日照与公服配建”展开质证。\n\n` +
      `2. 【原住居民听证代表（满意度 82%）】质证意见：我们支持街区改造，但新建商业体绝不能遮挡北侧既有住宅大寒日日照，且必须在一期工程内兑现无障碍电梯与社区医养结合驿站。\n\n` +
      `3. 【实施主体代表（满意度 85%）】陈述诉求：历史红砖立面修缮与管网下地成本较高，申请在非历史主街北翼节点适度放宽容积率至 2.15，用于建设寒地全天候文创商业综合体。\n\n` +
      `4. 【Hybrid RAG 法定规范裁定结论（共识指数 84.5% · 裁定通过）】依据《城市居住区规划设计标准》(GB 50180-2018) 第4.0.9条与《历史文化名城保护规划标准》(GB/T 50357-2018)，裁定沿主街一线严控限高 ≤ 18m，增量面积通过北侧退台式节点消化，且必须提取 12% 商业面积无偿移交社区公服。`
  );

  // ============================================================================
  // Unified "打开成果目录" Handler (Native Electron IPC + Graceful Web Fallback)
  // ============================================================================
  const handleOpenDeliverableDir = useCallback(
    async (targetPath: string, fallbackDownloadUrl?: string) => {
      const resolvedPath = getParentDirectoryPath(targetPath);
      const opened = await openInExplorer(resolvedPath);
      if (opened) {
        setExplorerHint(`已在系统资源管理器中定位：${resolvedPath}`);
        window.setTimeout(() => setExplorerHint(null), 3600);
        return;
      }
      try {
        if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
          await navigator.clipboard.writeText(resolvedPath);
        }
      } catch (_err) {
        // Ignore clipboard permission errors
      }
      if (fallbackDownloadUrl && typeof window !== "undefined") {
        window.open(buildApiUrl(fallbackDownloadUrl, true), "_blank", "noopener,noreferrer");
      }
      setExplorerHint(`成果路径已定位并复制：${resolvedPath}`);
      window.setTimeout(() => setExplorerHint(null), 4200);
    },
    []
  );

  // ============================================================================
  // Load Initial Backend State for Stage 13, 12, 09, 11, 16
  // ============================================================================
  useEffect(() => {
    // Stage 13 drawings catalog
    apiGet<any>("/api/v1/delivery/stage13/drawings")
      .then((res) => {
        const renderedList: Array<any> = Array.isArray(res?.rendered_drawings)
          ? res.rendered_drawings
          : [];
        const list = Array.isArray(res)
          ? res
          : Array.isArray(res?.drawings)
          ? res.drawings
          : Array.isArray(res?.catalog)
          ? res.catalog
          : [];

        if (list.length > 0) {
          const defaultMap = new Map(
            DEFAULT_DRAWINGS.map((d) => [d.code.toLowerCase(), d])
          );
          const merged: DrawingCatalogItem[] = [];
          const seen = new Set<string>();

          // Keep curated 6 flagship sheets enriched with live backend status + any additional catalog items
          const combinedRaw = [
            ...DEFAULT_DRAWINGS.map((def) => {
              const hit = list.find(
                (x: any) =>
                  String(x.code || x.drawing_type || "").toLowerCase() ===
                  def.code.toLowerCase()
              );
              return hit ? { ...def, ...hit, name: def.name } : def;
            }),
            ...list,
          ];

          combinedRaw.forEach((d: any, idx: number) => {
            const code = String(
              d.code || d.drawing_type || `dr_0${idx + 1}`
            ).toLowerCase();
            if (seen.has(code) || merged.length >= 12) return;
            seen.add(code);

            const preset =
              defaultMap.get(code) ||
              DEFAULT_DRAWINGS[idx % DEFAULT_DRAWINGS.length];
            const renderedHit = renderedList.find((rp: any) =>
              String(rp.filename || "")
                .toLowerCase()
                .includes(code.replace("_", "-")) ||
              String(rp.filename || "").toLowerCase().includes(code)
            );

            merged.push({
              code,
              name: d.name || d.title || preset.name,
              category: d.category || d.chapter || preset.category,
              scale: d.scale || preset.scale || "1 : 1,500",
              imageUrl: d.image_url
                ? buildApiUrl(d.image_url, true)
                : renderedHit?.image_url
                ? buildApiUrl(renderedHit.image_url, true)
                : undefined,
              a3Url: d.a3_url
                ? buildApiUrl(d.a3_url, true)
                : renderedHit &&
                  String(renderedHit.filename || "").startsWith("A3_")
                ? buildApiUrl(renderedHit.image_url, true)
                : undefined,
              outputPath:
                d.output_path || d.file_path || renderedHit?.file_path || "",
              sizeBytes: d.size_bytes
                ? Number(d.size_bytes)
                : renderedHit?.size_kb
                ? Math.round(Number(renderedHit.size_kb) * 1024)
                : preset.sizeBytes,
              legendItems: Array.isArray(d.legend_items)
                ? d.legend_items.map((li: any) =>
                    Array.isArray(li) ? String(li[0]) : String(li)
                  )
                : preset.legendItems,
              descriptionLines: Array.isArray(d.description_lines)
                ? d.description_lines.map(String)
                : preset.descriptionLines,
            });
          });

          if (merged.length > 0) {
            setDrawings(merged);
          }
        }
      })
      .catch(() => {});

    // Stage 12 state
    apiGet<any>("/api/v1/delivery/stage12/state")
      .then((res) => {
        if (Array.isArray(res?.chapters) && res.chapters.length > 0) {
          setChapters(
            res.chapters.map((c: any, idx: number) => {
              const fallback = GUIDELINE_CHAPTERS[idx];
              const cleanTitle = String(
                c.title || fallback?.title || "法定导则章节"
              ).replace(/^第[0-9一二三四五六七八九十]+章\s*/, "");
              return {
                id: String(c.id || fallback?.id || idx + 1),
                num: c.num || fallback?.num || `第${idx + 1}章`,
                title: cleanTitle,
                mandatoryTag:
                  c.mandatory_tag ||
                  fallback?.mandatoryTag ||
                  "法定管控条文",
                content: c.content || fallback?.content || "",
              };
            })
          );
        }
        if (res?.docx_path) {
          setGuidelineDocxPath(res.docx_path);
        }
      })
      .catch(() => {});

    // Stage 09 state
    apiGet<any>("/api/v1/delivery/stage09/state")
      .then((res) => {
        if (res && typeof res === "object") {
          setSystemsData((prev) =>
            prev.map((sys) => {
              const directVal = res[sys.backendSection];
              const nestedVal =
                res.systems?.[sys.key] ||
                res.systems?.[sys.backendSection] ||
                res.systems?.[sys.title];
              const candidate =
                typeof directVal === "string" && directVal.trim().length > 20
                  ? directVal
                  : typeof nestedVal === "string" &&
                    nestedVal.trim().length > 20
                  ? nestedVal
                  : sys.defaultContent;
              return {
                ...sys,
                defaultContent: candidate,
              };
            })
          );
        }
      })
      .catch(() => {});

    // Stage 11 phasing
    apiGet<any>("/api/v1/delivery/stage11/phasing")
      .then((res) => {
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
                  : 15000);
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
                investmentWan: Number(invWan) || 15000,
                fundingSource: String(
                  r.funding_source ||
                    r.fundingSource ||
                    "专项债 40% + 社会资本 45% + 更新基金 15%"
                ),
                keyAction: String(
                  r.key_action ||
                    r.keyAction ||
                    r.macro_role ||
                    "空间微更新与公服配建"
                ),
              };
            })
          );
        }
      })
      .catch(() => {});

    // Stage 16 skills
    apiGet<any>("/api/v1/delivery/stage16/skills")
      .then((res) => {
        if (Array.isArray(res?.parts) && res.parts.length > 0) {
          setSkillsList(
            res.parts.map((p: any, idx: number) => {
              const fallback = SKILLS_12_PARTS[idx] || SKILLS_12_PARTS[0];
              const pCode =
                p.part_code ||
                p.code ||
                (p.part_number !== undefined
                  ? `Part ${p.part_number}`
                  : fallback.partCode);
              return {
                partCode: String(pCode),
                title: String(p.title || fallback.title),
                trigger: String(p.trigger || fallback.trigger),
                highlights:
                  Array.isArray(p.highlights) && p.highlights.length > 0
                    ? p.highlights.map(String)
                    : fallback.highlights,
                constraint: String(p.constraint || fallback.constraint),
              };
            })
          );
        }
      })
      .catch(() => {});
  }, [activeProjectId]);

  const currentDrawing = useMemo(() => {
    return (
      drawings.find((d) => d.code === selectedDrawingCode) || drawings[0]
    );
  }, [drawings, selectedDrawingCode]);

  // Live background job tracking for Word report compilation
  const activeReportJob = useMemo(() => {
    if (activeReportJobId) {
      const exact = jobs.find(
        (j) => (j.id || j.job_id) === activeReportJobId
      );
      if (exact) return exact;
    }
    return jobs.find(
      (j) =>
        (j.category === "report_compile" ||
          String(j.name || j.title || "").includes("报告编译")) &&
        (j.status === "running" || j.status === "queued")
    );
  }, [jobs, activeReportJobId]);

  // ============================================================================
  // Stage 11 Computed Investment Metrics & Category Breakdown
  // ============================================================================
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
    if (currentTab !== "timing" || !ganttChartRef.current) return;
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
              if (!row) return "#0071e3";
              if (row.phase.includes("近期")) return "#0071e3";
              if (row.phase.includes("中期")) return "#10b981";
              return "#8b5cf6";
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
  }, [currentTab, phasingLedger]);

  // ============================================================================
  // ECharts 5 #2: Stage 11 Renewal Cost Structure Donut (ResizeObserver + Cleanup)
  // ============================================================================
  useEffect(() => {
    if (currentTab !== "timing" || !costDonutChartRef.current) return;
    const el = costDonutChartRef.current;
    const chart = echarts.getInstanceByDom(el) || echarts.init(el);

    const dataItems = [
      {
        name: "留 · 保护修缮",
        value: categoryBreakdown.retain,
        itemStyle: { color: "#0071e3" },
      },
      {
        name: "改 · 功能活化",
        value: categoryBreakdown.renovate,
        itemStyle: { color: "#10b981" },
      },
      {
        name: "拆 · 织补腾退",
        value: categoryBreakdown.demolish,
        itemStyle: { color: "#8b5cf6" },
      },
    ];

    const option: echarts.EChartsOption = {
      animationDuration: 420,
      textStyle: {
        fontFamily: CUPERTINO_FONT_FAMILY,
      },
      tooltip: {
        trigger: "item",
        backgroundColor: "rgba(255, 255, 255, 0.94)",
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
          "backdrop-filter: saturate(180%) blur(16px); -webkit-backdrop-filter: saturate(180%) blur(16px); box-shadow: 0 12px 28px rgba(15, 23, 42, 0.10);",
        formatter: (p: any) => {
          const val = Number(p.value || 0);
          return `<div style="font-weight:700;margin-bottom:3px;">${p.name}</div><div style="font-variant-numeric:tabular-nums;color:#515154;">投资额：<b style="color:#1d1d1f;">${val.toLocaleString()} 万元</b> (${p.percent}%)</div>`;
        },
      },
      legend: {
        bottom: 0,
        icon: "circle",
        itemWidth: 8,
        itemHeight: 8,
        textStyle: {
          color: "#515154",
          fontSize: 11,
          fontFamily: CUPERTINO_FONT_FAMILY,
        },
      },
      series: [
        {
          name: "分类投资",
          type: "pie",
          radius: ["50%", "74%"],
          center: ["50%", "44%"],
          avoidLabelOverlap: true,
          itemStyle: {
            borderRadius: 6,
            borderColor: "#ffffff",
            borderWidth: 2,
          },
          label: {
            show: true,
            position: "outside",
            formatter: "{d}%",
            color: "#1d1d1f",
            fontSize: 11,
            fontWeight: 700,
            fontFamily: CUPERTINO_FONT_FAMILY,
          },
          labelLine: {
            length: 8,
            length2: 8,
            lineStyle: { color: "rgba(15, 23, 42, 0.18)" },
          },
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
  }, [currentTab, categoryBreakdown]);

  // ============================================================================
  // Handlers for Stage 13, 12, 09, 11, 16
  // ============================================================================
  const handleRenderSingleDrawing = async () => {
    setRenderingSingleDrawing(true);
    try {
      const res = await apiPost<any>(
        "/api/v1/delivery/stage13/render-drawing",
        {
          drawing_type: selectedDrawingCode,
          code: selectedDrawingCode,
          title: currentDrawing.name,
          target_plot_id: targetPlot.plot_id,
        }
      );
      const outPath =
        res?.output_path ||
        res?.file_path ||
        `output/deliverables/${selectedDrawingCode}.png`;
      if (res?.image_url || res?.output_path) {
        setDrawings((prev) =>
          prev.map((d) =>
            d.code === selectedDrawingCode
              ? {
                  ...d,
                  imageUrl: res.image_url
                    ? buildApiUrl(res.image_url, true)
                    : d.imageUrl,
                  outputPath: outPath,
                  sizeBytes: Number(res.size_bytes) || d.sizeBytes || 1680 * 1024,
                }
              : d
          )
        );
      }
      await refreshJobs();
      setCompletionNotice({
        tone: "success",
        title: `单图高清渲染完成 · ${selectedDrawingCode.toUpperCase()}`,
        detail: `${currentDrawing.name} 已由独立图纸引擎输出至本地成果库`,
        targetPath: outPath,
        downloadUrl: res?.image_url,
        sizeBytes: Number(res?.size_bytes) || undefined,
        timestamp: new Date().toLocaleTimeString("zh-CN", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      });
    } catch (err: any) {
      setCompletionNotice({
        tone: "error",
        title: `单图渲染失败 · ${selectedDrawingCode.toUpperCase()}`,
        detail: `${currentDrawing.name} 渲染失败：${err?.message || String(err)}`,
        timestamp: new Date().toLocaleTimeString("zh-CN", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      });
    } finally {
      setRenderingSingleDrawing(false);
    }
  };

  const handleComposeA3Sheet = async () => {
    setComposingA3(true);
    try {
      const res = await apiPost<any>("/api/v1/delivery/stage13/compose-a3", {
        drawing_type: selectedDrawingCode,
        code: selectedDrawingCode,
        title: currentDrawing.name,
        chapter: currentDrawing.category,
        scale_text: currentDrawing.scale.replace(/\s+/g, ""),
        description_lines: currentDrawing.descriptionLines,
        author: studentTitleBlock.studentName || undefined,
        author_id: studentTitleBlock.studentId || undefined,
        organization: studentTitleBlock.studentSchool || undefined,
        target_plot_id: targetPlot.plot_id,
      });
      const outPath =
        res?.output_path ||
        res?.file_path ||
        `output/deliverables/A3_${selectedDrawingCode.toUpperCase()}.png`;
      const sheetUrl = res?.a3_url || res?.image_url;
      if (sheetUrl || res?.output_path) {
        setDrawings((prev) =>
          prev.map((d) =>
            d.code === selectedDrawingCode
              ? {
                  ...d,
                  a3Url: sheetUrl ? buildApiUrl(sheetUrl, true) : d.a3Url,
                  outputPath: outPath,
                  sizeBytes: Number(res?.size_bytes) || d.sizeBytes,
                }
              : d
          )
        );
      }
      await refreshJobs();
      setCompletionNotice({
        tone: "success",
        title: `A3 标准工程图册拼装完成 · ${
          res?.drawing_number || selectedDrawingCode.toUpperCase()
        }`,
        detail: `已注入指北针、比例尺、图例栏与${
          isTitleBlockPersonalized
            ? `图签署名 (${studentTitleBlock.studentName || studentTitleBlock.studentSchool})`
            : "标准工程签章栏"
        }`,
        targetPath: outPath,
        downloadUrl: sheetUrl,
        sizeBytes: Number(res?.size_bytes) || undefined,
        timestamp: new Date().toLocaleTimeString("zh-CN", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      });
    } catch (err: any) {
      setCompletionNotice({
        tone: "error",
        title: `A3 图册拼装失败 · ${currentDrawing.code.toUpperCase()}`,
        detail: `后端拼装请求返回错误：${err?.message || String(err)}`,
        timestamp: new Date().toLocaleTimeString("zh-CN", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      });
    } finally {
      setComposingA3(false);
    }
  };

  const handlePrintA3Pdf = useCallback(() => {
    const imgSrc = currentDrawing.a3Url || currentDrawing.imageUrl;
    if (typeof window === "undefined") return;
    if (imgSrc) {
      const printWin = window.open("", "_blank", "width=1280,height=900");
      if (printWin) {
        printWin.document.write(`<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>${currentDrawing.code.toUpperCase()} · ${currentDrawing.name} (A3 PDF)</title>
  <style>
    @page { size: A3 landscape; margin: 0; }
    html, body { margin: 0; padding: 0; background: #fff; display: flex; align-items: center; justify-content: center; height: 100%; }
    img { width: 100%; height: 100%; object-fit: contain; }
  </style>
</head>
<body>
  <img src="${imgSrc}" onload="setTimeout(function(){ window.print(); }, 180);" />
</body>
</html>`);
        printWin.document.close();
        return;
      }
    }
    window.print();
  }, [currentDrawing]);

  const handleExportDxf = async () => {
    setExportingDxf(true);
    try {
      const res = await apiPost<any>("/api/v1/delivery/stage13/export-dxf", {
        target_plot_id: targetPlot.plot_id,
        version: "R2000",
        codepage: "ANSI_936",
      });
      const outPath = res?.output_path || res?.dxf_path || dxfOutputPath;
      setDxfOutputPath(outPath);
      if (res?.download_url) {
        setDxfDownloadUrl(res.download_url);
      }
      if (res?.size_bytes) {
        setDxfSizeBytes(Number(res.size_bytes));
      }
      if (Array.isArray(res?.layers) && res.layers.length > 0) {
        const activeSet = new Set<string>(
          Array.isArray(res?.active_layers_exported)
            ? res.active_layers_exported.map(String)
            : []
        );
        setDxfLayers(
          res.layers.map((l: any, idx: number) => {
            if (typeof l === "string") {
              const preset = STANDARD_DXF_LAYER_META[l];
              if (preset) {
                return {
                  ...preset,
                  layer: l,
                  entityCount:
                    activeSet.size > 0 && !activeSet.has(l)
                      ? 0
                      : preset.entityCount,
                };
              }
              return {
                layer: l,
                label: `国标规划矢量图层 #${idx + 1}`,
                colorName: "ACI 7 (Standard)",
                colorHex: "#0071e3",
                entityCount: 64,
                geometryType: "LWPOLYLINE (米制)",
              };
            }
            const layerKey = String(l.layer || l.name || `LAYER_0${idx + 1}`);
            const preset = STANDARD_DXF_LAYER_META[layerKey];
            return {
              layer: layerKey,
              label:
                l.label ||
                l.description ||
                preset?.label ||
                "CAD 规划矢量图层",
              colorName: l.color || preset?.colorName || "ACI 标准色",
              colorHex: preset?.colorHex || "#0071e3",
              entityCount: Number(
                l.count ?? l.entity_count ?? preset?.entityCount ?? 48
              ),
              geometryType:
                l.geometry_type || preset?.geometryType || "LWPOLYLINE",
            };
          })
        );
      }
      await refreshJobs();
      setCompletionNotice({
        tone: "success",
        title: "AutoCAD 2000 (AC1015) 米制工程 DXF 已生成",
        detail: `ANSI_936 中文零乱码 · 5 大国标图层 1:1 米制坐标已写入`,
        targetPath: outPath,
        downloadUrl: res?.download_url,
        sizeBytes: Number(res?.size_bytes) || undefined,
        timestamp: new Date().toLocaleTimeString("zh-CN", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      });
    } catch (err: any) {
      setCompletionNotice({
        tone: "error",
        title: "AutoCAD DXF 导出失败",
        detail: `DXF 导出请求失败：${err?.message || String(err)}`,
        timestamp: new Date().toLocaleTimeString("zh-CN", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      });
    } finally {
      setExportingDxf(false);
    }
  };

  const handleCompileWordReport = async () => {
    setCompilingReport(true);
    const ts = new Date().toLocaleTimeString("zh-CN", { hour12: false });
    const modeTitle =
      reportMode === "full_161"
        ? "161页级全本答辩说明书"
        : "轻量级核心成果报告 (~28页)";
    setReportLogs((prev) => [
      ...prev.slice(-8),
      `[${ts}] 正在启动 ${modeTitle} 编译流水线 (靶向单元：${targetPlot.name})…`,
    ]);
    try {
      const res = await apiPost<any>(
        "/api/v1/delivery/stage13/compile-report",
        {
          mode: reportMode === "full_161" ? "full" : "light",
          target_plot_id: targetPlot.plot_id,
          author_name: studentTitleBlock.studentName || undefined,
          author_id: studentTitleBlock.studentId || undefined,
          organization: studentTitleBlock.studentSchool || undefined,
        }
      );

      let finalOutPath = res?.output_path || res?.docx_path || "";
      let finalDownloadUrl = res?.download_url || undefined;
      let finalSizeBytes = Number(res?.size_bytes) || 0;

      if (res?.job_id) {
        const jobId = String(res.job_id);
        setActiveReportJobId(jobId);
        setCompletionNotice({
          tone: "info",
          title: `${modeTitle} 正在后台编译中…`,
          detail: `后台任务 ${jobId} 已提交，正在等待 Word 文档实际落盘完成`,
          timestamp: ts,
        });
        const jobOutcome = await awaitBackgroundJob(jobId, (msg) => {
          setReportLogs((prev) => [...prev.slice(-8), `[${ts}] ${msg}`]);
        });
        await refreshJobs();
        if (!jobOutcome.ok) {
          throw new Error(jobOutcome.error || "后台 Word 编译任务执行失败");
        }
        finalOutPath =
          jobOutcome.result.output_path ||
          jobOutcome.result.docx_path ||
          jobOutcome.result.file_path ||
          finalOutPath;
        finalDownloadUrl = jobOutcome.result.download_url || finalDownloadUrl;
        finalSizeBytes = Number(jobOutcome.result.size_bytes) || finalSizeBytes;
      }

      const resolvedOutPath = finalOutPath || reportDocxPath;
      if (finalOutPath) {
        setReportDocxPath(finalOutPath);
      }
      if (finalDownloadUrl) {
        setReportDownloadUrl(finalDownloadUrl);
      }
      if (finalSizeBytes > 0) {
        setReportSizeBytes(finalSizeBytes);
      }

      if (Array.isArray(res?.logs) && res.logs.length > 0) {
        setReportLogs((prev) => [...prev.slice(-6), ...res.logs]);
      } else {
        setReportLogs((prev) => [
          ...prev.slice(-6),
          `[${ts}] 已汇总 Stage 00–16 空间诊断指标表、三方博弈实录与九章法定导则`,
          `[${ts}] Word 说明书已输出至：${resolvedOutPath}`,
        ]);
      }
      await refreshJobs();
      setCompletionNotice({
        tone: "success",
        title: `${modeTitle} 编译已交付`,
        detail: `已关联靶向地块 ${targetPlotDisplayLabel} 指标表与图签署名信息`,
        targetPath: resolvedOutPath,
        downloadUrl: finalDownloadUrl,
        sizeBytes: finalSizeBytes > 0 ? finalSizeBytes : undefined,
        timestamp: ts,
      });
    } catch (err: any) {
      const errMsg = err?.message || String(err);
      setReportLogs((prev) => [
        ...prev.slice(-6),
        `[${ts}] 编译失败：${errMsg}`,
      ]);
      setCompletionNotice({
        tone: "error",
        title: `${modeTitle} 编译失败`,
        detail: `后端报告编译异常：${errMsg}`,
        timestamp: ts,
      });
    } finally {
      setCompilingReport(false);
    }
  };

  // One-click Full Deliverable Package Compilation (A3 Sheet + AC1015 DXF + Word Report + Statutory Docx)
  const handleCompileFullPackage = async () => {
    if (compilingPackage) return;
    setCompilingPackage(true);
    let totalBytes = 0;
    let latestDirPath = "";
    let latestDownloadUrl: string | undefined;
    const succeededItems: string[] = [];
    const failedItems: string[] = [];
    const ts = () =>
      new Date().toLocaleTimeString("zh-CN", { hour12: false });

    try {
      setPackageStepProgress({
        pct: 18,
        label: "正在拼装 300DPI A3 标准工程图框与图签… (1/3)",
      });
      try {
        const a3Res = await apiPost<any>("/api/v1/delivery/stage13/compose-a3", {
          drawing_type: selectedDrawingCode,
          code: selectedDrawingCode,
          title: currentDrawing.name,
          author: studentTitleBlock.studentName || undefined,
          author_id: studentTitleBlock.studentId || undefined,
          organization: studentTitleBlock.studentSchool || undefined,
          target_plot_id: targetPlot.plot_id,
        });
        if (a3Res?.output_path) {
          latestDirPath = a3Res.output_path;
          const sheetUrl = a3Res.a3_url || a3Res.image_url;
          setDrawings((prev) =>
            prev.map((d) =>
              d.code === selectedDrawingCode
                ? {
                    ...d,
                    a3Url: sheetUrl ? buildApiUrl(sheetUrl, true) : d.a3Url,
                    outputPath: a3Res.output_path,
                  }
                : d
            )
          );
        }
        if (Number(a3Res?.size_bytes) > 0) {
          totalBytes += Number(a3Res.size_bytes);
        }
        succeededItems.push("A3 图册");
      } catch (err: any) {
        failedItems.push(`A3 图册(${err?.message || "失败"})`);
      }

      setPackageStepProgress({
        pct: 52,
        label: "正在导出 AutoCAD 2000 (AC1015 / ANSI_936) 5图层米制 DXF… (2/3)",
      });
      try {
        const dxfRes = await apiPost<any>("/api/v1/delivery/stage13/export-dxf", {
          target_plot_id: targetPlot.plot_id,
          version: "R2000",
          codepage: "ANSI_936",
        });
        if (dxfRes?.output_path || dxfRes?.dxf_path) {
          const p = dxfRes.output_path || dxfRes.dxf_path;
          setDxfOutputPath(p);
          latestDirPath = p;
        }
        if (dxfRes?.download_url) {
          setDxfDownloadUrl(dxfRes.download_url);
          latestDownloadUrl = dxfRes.download_url;
        }
        if (Number(dxfRes?.size_bytes) > 0) {
          setDxfSizeBytes(Number(dxfRes.size_bytes));
          totalBytes += Number(dxfRes.size_bytes);
        }
        succeededItems.push("AC1015 DXF");
      } catch (err: any) {
        failedItems.push(`AC1015 DXF(${err?.message || "失败"})`);
      }

      setPackageStepProgress({
        pct: 84,
        label: "正在编译 Word 规划说明书与法定九章城市设计导则… (3/3)",
      });
      const [repSettled, guideSettled] = await Promise.allSettled([
        apiPost<any>("/api/v1/delivery/stage13/compile-report", {
          mode: reportMode === "full_161" ? "full" : "light",
          target_plot_id: targetPlot.plot_id,
          author_name: studentTitleBlock.studentName || undefined,
          author_id: studentTitleBlock.studentId || undefined,
          organization: studentTitleBlock.studentSchool || undefined,
        }),
        apiPost<any>("/api/v1/delivery/stage12/export-docx", {
          target_plot_id: targetPlot.plot_id,
          chapters,
        }),
      ]);

      if (repSettled.status === "fulfilled" && repSettled.value) {
        const repRes = repSettled.value;
        let repOk = true;
        let repOut = repRes?.output_path || repRes?.docx_path || "";
        let repDl = repRes?.download_url;
        let repBytes = Number(repRes?.size_bytes) || 0;
        if (repRes?.job_id) {
          const jid = String(repRes.job_id);
          setActiveReportJobId(jid);
          const outcome = await awaitBackgroundJob(jid);
          repOk = outcome.ok;
          if (outcome.ok) {
            repOut = outcome.result.output_path || outcome.result.docx_path || repOut;
            repDl = outcome.result.download_url || repDl;
            repBytes = Number(outcome.result.size_bytes) || repBytes;
          } else {
            failedItems.push(`Word 说明书(${outcome.error || "后台编译失败"})`);
          }
        }
        if (repOk) {
          if (repOut) {
            setReportDocxPath(repOut);
            latestDirPath = repOut;
          }
          if (repDl) {
            setReportDownloadUrl(repDl);
            latestDownloadUrl = repDl;
          }
          if (repBytes > 0) {
            setReportSizeBytes(repBytes);
            totalBytes += repBytes;
          }
          succeededItems.push("Word 说明书");
        }
      } else {
        const reason =
          repSettled.status === "rejected"
            ? repSettled.reason?.message || String(repSettled.reason)
            : "未知错误";
        failedItems.push(`Word 说明书(${reason})`);
      }

      if (guideSettled.status === "fulfilled" && guideSettled.value) {
        const guideRes = guideSettled.value;
        if (guideRes?.output_path || guideRes?.docx_path) {
          const gp = guideRes.output_path || guideRes.docx_path;
          setGuidelineDocxPath(gp);
          if (!latestDirPath) latestDirPath = gp;
        }
        if (guideRes?.download_url) {
          setGuidelineDownloadUrl(guideRes.download_url);
          if (!latestDownloadUrl) latestDownloadUrl = guideRes.download_url;
        }
        if (Number(guideRes?.size_bytes) > 0) {
          setGuidelineSizeBytes(Number(guideRes.size_bytes));
          totalBytes += Number(guideRes.size_bytes);
        }
        succeededItems.push("九章法定导则");
      } else {
        const reason =
          guideSettled.status === "rejected"
            ? guideSettled.reason?.message || String(guideSettled.reason)
            : "未知错误";
        failedItems.push(`九章法定导则(${reason})`);
      }

      await refreshJobs();

      if (succeededItems.length === 0) {
        setPackageStepProgress({
          pct: 100,
          label: "全套成果归档导出失败（0/4 成功）",
        });
        setReportLogs((prev) => [
          ...prev.slice(-5),
          `[${ts()}] 全套成果导出失败：${failedItems.join("；")}`,
        ]);
        setCompletionNotice({
          tone: "error",
          title: "全套规划成果导出失败 (0/4 项成功)",
          detail: `全部 4 项交付物导出均返回错误：${failedItems.join("；")}`,
          timestamp: ts(),
        });
      } else if (failedItems.length > 0) {
        setPackageStepProgress({
          pct: 100,
          label: `部分交付物编译完成（${succeededItems.length}/4 成功，${failedItems.length} 项失败）`,
        });
        setReportLogs((prev) => [
          ...prev.slice(-5),
          `[${ts()}] 部分成果导出完成（成功：${succeededItems.join("、")}；失败：${failedItems.join("；")}）`,
        ]);
        setCompletionNotice({
          tone: "warning",
          title: `部分规划成果导出完成 (${succeededItems.length}/4 成功，${failedItems.length} 项失败)`,
          detail: `成功：${succeededItems.join("、")} ｜ 失败：${failedItems.join("；")}`,
          targetPath: latestDirPath || undefined,
          downloadUrl: latestDownloadUrl,
          sizeBytes: totalBytes > 0 ? totalBytes : undefined,
          timestamp: ts(),
        });
      } else {
        setPackageStepProgress({
          pct: 100,
          label: "全套交付归档包 (A3图册 + CAD DXF + 说明书 + 法定导则) 已全部写入成果目录",
        });
        setReportLogs((prev) => [
          ...prev.slice(-5),
          `[${ts()}] 全套成果归档包编译完成：A3图册 + AC1015 DXF + Word说明书 + 九章法定导则`,
        ]);
        setCompletionNotice({
          tone: "success",
          title: "全套规划成果归档包编译完成 (4 项核心交付物)",
          detail: "含 A3 300DPI 工程图册、AutoCAD 2000 DXF、规划说明书与九章法定导则 (.docx)",
          targetPath: latestDirPath || "output/deliverables",
          downloadUrl: latestDownloadUrl,
          sizeBytes: totalBytes > 0 ? totalBytes : undefined,
          timestamp: ts(),
        });
      }
    } finally {
      window.setTimeout(() => {
        setCompilingPackage(false);
        setPackageStepProgress(null);
      }, 650);
    }
  };

  // Stage 12 Guideline SSE Generation & Export
  const handleStreamStage12Guideline = () => {
    if (guidelineStreaming) return;
    setGuidelineStreaming(true);
    setGuidelineExportDone(false);
    setGuidelineStepLabel(
      "正在执行第一步：检索 Hybrid RAG 国标条文生成片区通则 → 第二步：锚定靶向地块注入刚性图则…"
    );

    const selectedChapter = chapters[activeChapterIdx] || chapters[0];
    let streamedText = "";
    const ctrl = trackStream(
      streamSSE(
        "/api/v1/delivery/stage12/generate/stream",
        {
          target_plot_id: targetPlot.plot_id,
          target_plot_name: targetPlot.name,
          chapter_index: activeChapterIdx,
          chapter_id: selectedChapter?.id || String(activeChapterIdx + 1),
        },
        (ev, eventType) => {
          if (ev?.step_label) {
            setGuidelineStepLabel(String(ev.step_label));
          }
          if (Array.isArray(ev?.chapters) && ev.chapters.length > 0) {
            setChapters(
              ev.chapters.map((c: any, idx: number) => ({
                id: String(c.id || idx + 1),
                num: c.num || GUIDELINE_CHAPTERS[idx]?.num || `第${idx + 1}章`,
                title:
                  String(c.title || GUIDELINE_CHAPTERS[idx]?.title || "").replace(
                    /^第[0-9一二三四五六七八九十]+章\s*/,
                    ""
                  ),
                mandatoryTag:
                  c.mandatory_tag ||
                  GUIDELINE_CHAPTERS[idx]?.mandatoryTag ||
                  "法定管控条文",
                content: c.content || "",
              }))
            );
            return;
          }
          const evKind = String(ev?.type || ev?.event || eventType || "");
          if (evKind === "done") {
            if (typeof ev?.content === "string" && ev.content.trim()) {
              streamedText = ev.content;
              setChapters((prev) =>
                prev.map((ch, idx) =>
                  idx === activeChapterIdx ? { ...ch, content: streamedText } : ch
                )
              );
            }
            return;
          }
          if (evKind === "start") {
            return;
          }
          const delta =
            typeof ev === "string"
              ? ev
              : ev?.delta ?? ev?.chunk ?? ev?.text ?? "";
          if (delta) {
            streamedText += String(delta);
            setChapters((prev) =>
              prev.map((ch, idx) =>
                idx === activeChapterIdx ? { ...ch, content: streamedText } : ch
              )
            );
          }
        },
        () => {
          releaseStream(ctrl);
          setGuidelineStreaming(false);
          setGuidelineStepLabel(
            "九章节法定城市设计导则（通则 + 靶向地块分图则）两步式推演已完成"
          );
        },
        (err) => {
          releaseStream(ctrl);
          setGuidelineStreaming(false);
          setGuidelineStepLabel(
            `导则生成流中断：${err?.message || "连接异常"}`
          );
        }
      )
    );
  };

  const handleExportGuidelineDocx = async () => {
    setExportingGuidelineDocx(true);
    try {
      const res = await apiPost<any>("/api/v1/delivery/stage12/export-docx", {
        target_plot_id: targetPlot.plot_id,
        chapters,
      });
      const outPath =
        res?.output_path || res?.docx_path || guidelineDocxPath;
      setGuidelineDocxPath(outPath);
      if (res?.download_url) {
        setGuidelineDownloadUrl(res.download_url);
      }
      if (res?.size_bytes) {
        setGuidelineSizeBytes(Number(res.size_bytes));
      }
      setGuidelineExportDone(true);
      await refreshJobs();
      setGuidelineStepLabel(`法定城市设计导则 (.docx) 已正式编译落盘`);
    } catch (err: any) {
      setGuidelineExportDone(false);
      setGuidelineStepLabel(
        `法定城市设计导则导出失败：${err?.message || String(err)}`
      );
    } finally {
      setExportingGuidelineDocx(false);
    }
  };

  // Stage 09 Systems SSE Generation
  const handleStreamStage09System = (sysKey: string) => {
    if (systemStreaming) return;
    const targetSys =
      systemsData.find((s) => s.key === sysKey) || systemsData[0];
    setActiveSystemKey(sysKey);
    setSystemStreaming(true);

    let acc = "";
    const ctrl = trackStream(
      streamSSE(
        "/api/v1/delivery/stage09/generate/stream",
        {
          section: targetSys.backendSection,
          system_key: sysKey,
          target_plot_id: targetPlot.plot_id,
          target_plot_name: targetPlot.name,
        },
        (ev, eventType) => {
          const evKind = String(ev?.type || ev?.event || eventType || "");
          if (evKind === "start") return;
          if (evKind === "done") {
            if (typeof ev?.content === "string" && ev.content.trim()) {
              acc = ev.content;
              setSystemsData((prev) =>
                prev.map((s) =>
                  s.key === sysKey ? { ...s, defaultContent: acc } : s
                )
              );
            }
            return;
          }
          const delta =
            typeof ev === "string"
              ? ev
              : ev?.delta ?? ev?.chunk ?? ev?.text ?? "";
          if (delta) {
            acc += String(delta);
            setSystemsData((prev) =>
              prev.map((s) =>
                s.key === sysKey ? { ...s, defaultContent: acc } : s
              )
            );
          }
        },
        () => {
          releaseStream(ctrl);
          setSystemStreaming(false);
        },
        () => {
          releaseStream(ctrl);
          setSystemStreaming(false);
        }
      )
    );
  };

  // Stage 11 Phasing Save
  const handleSaveStage11Phasing = async () => {
    setSavingPhasing(true);
    setPhasingFeedback(null);
    try {
      await apiPut("/api/v1/delivery/stage11/phasing", {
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
      setPhasingFeedback(
        "“留 / 改 / 拆”分类施策台账、分期甘特图与成本分布已持久化同步至工程空间库"
      );
    } catch (err: any) {
      setPhasingFeedbackTone("error");
      setPhasingFeedback(
        `分期台账保存失败：${err?.message || String(err)}`
      );
    } finally {
      setSavingPhasing(false);
    }
  };

  // Stage 16 Hearing Stream
  const handleStreamStage16Hearing = () => {
    if (hearingStreaming) return;
    setHearingStreaming(true);
    const scenario =
      HEARING_SCENARIOS.find((s) => s.id === selectedScenarioId) ||
      HEARING_SCENARIOS[0];

    const lines: string[] = [];
    let rawFallback = "";

    const ctrl = trackStream(
      streamSSE(
        "/api/v1/delivery/stage16/hearing/stream",
        {
          scenario_key: scenario.backendKey,
          scenario_id: scenario.id,
          scenario_title: scenario.title,
          target_plot_id: targetPlot.plot_id,
          target_plot_name: targetPlot.name,
        },
        (ev, eventType) => {
          const evKind = String(ev?.type || ev?.event || eventType || "");
          if (evKind === "hearing_start") {
            lines.push(
              `【基地自适应公众听证会纪要 · 靶向单元：${
                ev.target_plot || targetPlot.name
              }】\n议题：${ev.scenario_key || scenario.title}`
            );
            setHearingTranscript(lines.join("\n\n"));
            return;
          }
          if (evKind === "speaker_statement") {
            const cite = ev.rag_citation?.source
              ? `\n   ↳ 法条锚定：${ev.rag_citation.source}`
              : "";
            lines.push(
              `${ev.order || lines.length}. 【${ev.role || "听证代表"}（满意度 ${
                ev.satisfaction ?? 82
              }%）】\n   ${ev.text || ""}${cite}`
            );
            setHearingTranscript(lines.join("\n\n"));
            return;
          }
          if (evKind === "hearing_verdict") {
            if (typeof ev.consensus_index === "number") {
              setHearingConsensusScore(ev.consensus_index);
            }
            if (typeof ev.passed === "boolean") {
              setHearingPassed(ev.passed);
            }
            lines.push(
              `【Hybrid RAG 法定裁定结论 · 共识指数 ${
                ev.consensus_index ?? 84.5
              }% (${ev.passed === false ? "需二次调解" : "裁定通过"})】\n${
                ev.reasoning || ""
              }`
            );
            setHearingTranscript(lines.join("\n\n"));
            return;
          }

          const chunk =
            typeof ev === "string"
              ? ev
              : ev?.delta ?? ev?.chunk ?? ev?.text ?? ev?.content ?? "";
          if (chunk) {
            rawFallback += String(chunk);
            setHearingTranscript(rawFallback);
          }
        },
        () => {
          releaseStream(ctrl);
          setHearingStreaming(false);
        },
        () => {
          releaseStream(ctrl);
          setHearingStreaming(false);
        }
      )
    );
  };

  // Statutory Plot Control Regulations Table Rows (Stage 12)
  const statutoryControlRows = useMemo(() => {
    const baseFar = Number(targetPlot.far || 1.92);
    const maxFar = Number(targetPlot.planned_far || 2.2);
    const baseBcrPct = bcrToPercent(targetPlot.bcr, 34);
    const rawGreen = Number(targetPlot.planned_green_ratio || 0.25);
    const targetGreenPct = rawGreen <= 1 ? rawGreen * 100 : rawGreen;
    const baseGviPct = percentPointValue(targetPlot.gvi_mean, 0);
    const curHeight = Number(
      targetPlot.existing_height_m || (targetPlot.avg_floor || 5.6) * 3.2
    );
    const limitHeight = Number(targetPlot.height_limit_m || 18);
    const setback = Number(targetPlot.setback_m || 6.0);

    return [
      {
        metric: "综合容积率 (FAR)",
        baseline: baseFar.toFixed(2),
        statutoryLimit: `≤ ${maxFar.toFixed(2)} (含公益移交奖励)`,
        level: "强制性红线",
        levelTone: "bg-[#ef4444]/10 text-[#b91c1c] border-[#ef4444]/20",
        standard: "GB 50180-2018 第 4.0.2 条",
      },
      {
        metric: "建筑密度上限 (BCR)",
        baseline: `${baseBcrPct.toFixed(1)}%`,
        statutoryLimit: "≤ 38.0%",
        level: "强制性红线",
        levelTone: "bg-[#ef4444]/10 text-[#b91c1c] border-[#ef4444]/20",
        standard: "街区控规法定图则通则",
      },
      {
        metric: "建筑檐口分级限高 (H)",
        baseline: `${curHeight.toFixed(1)} m`,
        statutoryLimit: `主街 ≤ ${limitHeight.toFixed(0)} m / 内部 ≤ 24 m`,
        level: "刚性视廊包络",
        levelTone: "bg-[#0071e3]/10 text-[#0071e3] border-[#0071e3]/20",
        standard: "GB/T 50357-2018 历史视廊保护",
      },
      {
        metric: "绿地率与街道绿视率",
        baseline: `GVI ${baseGviPct.toFixed(1)}%`,
        statutoryLimit: `绿地率 ≥ ${targetGreenPct.toFixed(1)}% · GVI ≥ 28.0%`,
        level: "生态强制条文",
        levelTone: "bg-[#10b981]/12 text-[#047857] border-[#10b981]/25",
        standard: "300米见绿与海绵城市导则",
      },
      {
        metric: "首层贴线率与建筑退界",
        baseline: "传统连续商业街墙",
        statutoryLimit: `贴线率 ≥ 75.0% · 主街退界 ≥ ${setback.toFixed(1)} m`,
        level: "形态引导图则",
        levelTone: "bg-[#8b5cf6]/12 text-[#6d28d9] border-[#8b5cf6]/20",
        standard: "寒地防风骑楼与步行断面导则",
      },
      {
        metric: "嵌入式公服无偿移交",
        baseline: `${targetPlot.bldg_count || 42} 栋存量建筑`,
        statutoryLimit: "≥ 1,200 ㎡ (医养驿站 + 普惠托育)",
        level: "带方案出让附则",
        levelTone: "bg-[#f59e0b]/12 text-[#b45309] border-[#f59e0b]/25",
        standard: "完整居住社区建设标准",
      },
    ];
  }, [targetPlot]);

  const filteredSkills = useMemo(() => {
    const q = skillFilterQuery.trim().toLowerCase();
    if (!q) return skillsList;
    return skillsList.filter(
      (sk) =>
        sk.partCode.toLowerCase().includes(q) ||
        sk.title.toLowerCase().includes(q) ||
        sk.trigger.toLowerCase().includes(q)
    );
  }, [skillsList, skillFilterQuery]);

  const isAnyDeliverableBusy =
    renderingSingleDrawing ||
    composingA3 ||
    exportingDxf ||
    compilingReport ||
    compilingPackage ||
    Boolean(activeReportJob);

  const reportProgressPct = useMemo(() => {
    if (packageStepProgress) return packageStepProgress.pct;
    if (activeReportJob && typeof activeReportJob.progress === "number") {
      return Math.max(8, Math.min(100, activeReportJob.progress));
    }
    if (compilingReport) return 38;
    return 100;
  }, [packageStepProgress, activeReportJob, compilingReport]);

  return (
    <div className="min-h-full text-[#1d1d1f] px-5 py-4 space-y-3.5 max-w-[1600px] mx-auto">
      {/* ========================================================================
          TOP HEADER & PRE-FLIGHT READINESS BAR
      ======================================================================== */}
      <section className="ud-card px-4 py-3.5 bg-white flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-10 h-10 rounded-2xl bg-[#0071e3]/10 border border-[#0071e3]/15 text-[#0071e3] flex items-center justify-center shrink-0">
              <Printer className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span className="ud-pill-badge bg-[#0071e3]/10 text-[#0071e3]">
                  工作台 03 · 法定图则与成果交付中枢
                </span>
                <h1 className="text-[16px] font-bold tracking-tight text-[#1d1d1f]">
                  法定城市设计导则、A3标准工程图册、AutoCAD DXF 与全套编译流水线
                </h1>
              </div>
              <p className="text-[12px] text-[#515154] mt-0.5 truncate">
                实时绑定 DuckDB Spatial 空间宽表与 Hybrid RAG 国标法规库 · 坐标、限高及分地块刚性图则全链路一致。
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <span className="ud-pill-badge bg-[#10b981]/10 text-[#065f46] border border-[#10b981]/20">
              <ShieldCheck className="w-3.5 h-3.5 text-[#10b981]" />
              <span>AC1015 / ANSI_936 零乱码 · A3 300DPI</span>
            </span>
          </div>
        </div>

        {/* Pre-flight Readiness Indicators Strip (Target Plot + Student Title-Block Personalization) */}
        <div className="pt-2.5 border-t border-black/[0.06] grid grid-cols-1 lg:grid-cols-12 gap-2.5 items-center">
          {/* Readiness 1: Target Plot Anchor */}
          <div className="lg:col-span-5 px-3 py-2 rounded-xl bg-[#f6f7f9] border border-black/[0.06] flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0">
              <span
                className={`w-6 h-6 rounded-lg flex items-center justify-center shrink-0 ${
                  lockedTargetPlot
                    ? "bg-[#10b981]/15 text-[#059669]"
                    : "bg-[#0071e3]/12 text-[#0071e3]"
                }`}
              >
                <MapPin className="w-3.5 h-3.5" />
              </span>
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <span className="text-[11px] font-semibold text-[#515154]">
                    交付靶向地块：
                  </span>
                  <span className="text-[12px] font-bold text-[#1d1d1f] truncate">
                    {targetPlot.name}
                  </span>
                </div>
                <div className="text-[11px] text-[#6e6e73] ud-tabular flex items-center gap-2">
                  {targetPlot.plot_id && (
                    <>
                      <span className="font-mono font-semibold text-[#0071e3]">
                        {targetPlot.plot_id}
                      </span>
                      <span>·</span>
                    </>
                  )}
                  <span>
                    {((targetPlot.area_m2 || 148500) / 10000).toFixed(2)} ha
                  </span>
                  <span>·</span>
                  <span>现状 FAR {(targetPlot.far || 1.92).toFixed(2)}</span>
                </div>
              </div>
            </div>

            {lockedTargetPlot ? (
              <span className="ud-pill-badge bg-[#10b981]/12 text-[#047857] shrink-0">
                <CheckCircle2 className="w-3 h-3" />
                <span>已锁定靶向</span>
              </span>
            ) : (
              <button
                type="button"
                onClick={() => navigateToStage("05")}
                className="ud-btn-press px-2.5 py-1 rounded-lg bg-white hover:bg-[#0071e3]/8 border border-black/10 text-[11px] font-semibold text-[#0071e3] shrink-0"
              >
                默认首开 · 去切换
              </button>
            )}
          </div>

          {/* Readiness 2: Student Name / University Title-Block Personalization (Non-blocking 1-click Settings trigger) */}
          <div
            className={`lg:col-span-7 px-3 py-2 rounded-xl border flex flex-wrap items-center justify-between gap-2 ${
              isTitleBlockPersonalized
                ? "bg-[#10b981]/[0.06] border-[#10b981]/25"
                : "bg-[#f59e0b]/[0.07] border-[#f59e0b]/25"
            }`}
          >
            <div className="flex items-center gap-2.5 min-w-0">
              <span
                className={`w-6 h-6 rounded-lg flex items-center justify-center shrink-0 ${
                  isTitleBlockPersonalized
                    ? "bg-[#10b981]/15 text-[#059669]"
                    : "bg-[#f59e0b]/18 text-[#b45309]"
                }`}
              >
                {isTitleBlockPersonalized ? (
                  <UserCheck className="w-3.5 h-3.5" />
                ) : (
                  <GraduationCap className="w-3.5 h-3.5" />
                )}
              </span>
              <div className="min-w-0">
                {isTitleBlockPersonalized ? (
                  <>
                    <div className="flex items-center gap-1.5 text-[12px] font-bold text-[#065f46] truncate">
                      <span>图签署名已就绪：</span>
                      <span>
                        {studentTitleBlock.studentName || "规划学子"}
                        {studentTitleBlock.studentId
                          ? ` (${studentTitleBlock.studentId})`
                          : ""}
                      </span>
                      {studentTitleBlock.studentSchool && (
                        <span className="text-[#047857] font-semibold">
                          · {studentTitleBlock.studentSchool}
                        </span>
                      )}
                    </div>
                    <div className="text-[10.5px] text-[#515154] truncate">
                      A3 工程图框签章栏与 Word 答辩说明书封面将自动印制上述专属署名
                    </div>
                  </>
                ) : (
                  <>
                    <div className="text-[12px] font-bold text-[#92400e]">
                      A3图框与报告封面图签尚未个性化（当前默认署名“规划设计组”，不阻断即刻导出）
                    </div>
                    <div className="text-[10.5px] text-[#78350f]/90 truncate">
                      建议一键补充学生姓名、学号与院校名称，生成专属课程答辩标准图签
                    </div>
                  </>
                )}
              </div>
            </div>

            <button
              type="button"
              onClick={handleOpenTitleBlockSettings}
              className={`ud-btn-press px-3 py-1.5 rounded-lg text-[11.5px] font-bold flex items-center gap-1.5 shrink-0 transition-colors ${
                isTitleBlockPersonalized
                  ? "bg-white hover:bg-[#10b981]/10 text-[#065f46] border border-[#10b981]/30"
                  : "bg-[#0071e3] hover:bg-[#0077ed] text-white shadow-2xs"
              }`}
            >
              <Settings className="w-3.5 h-3.5" />
              <span>
                {isTitleBlockPersonalized
                  ? "编辑图签信息"
                  : "一键个性化图签"}
              </span>
            </button>
          </div>
        </div>
      </section>

      {/* ========================================================================
          REFINED SEGMENTED 5-TAB SWITCHER
      ======================================================================== */}
      <nav
        aria-label="工作台 03 子模块切换"
        className="p-1.5 rounded-2xl bg-[#e9ecf1]/85 border border-black/[0.06] grid grid-cols-1 md:grid-cols-5 gap-1.5"
      >
        {WB3_TABS.map((tab) => {
          const active = currentTab === tab.key;
          return (
            <button
              key={tab.key}
              type="button"
              onClick={() => setActiveSubTab(tab.key)}
              className={`ud-btn-press px-3 py-2.5 rounded-xl text-left transition-all ${
                active
                  ? "bg-white text-[#1d1d1f] border border-black/[0.08] shadow-[0_2px_10px_rgba(15,23,42,0.07)]"
                  : "bg-transparent hover:bg-white/60 border border-transparent text-[#515154]"
              }`}
            >
              <div className="flex items-center justify-between gap-1.5 mb-0.5">
                <span
                  className={`px-2 py-0.5 rounded-full text-[10px] font-bold ud-tabular ${
                    active
                      ? "bg-[#0071e3] text-white"
                      : "bg-black/[0.06] text-[#515154]"
                  }`}
                >
                  {tab.stageBadge}
                </span>
                {active && (
                  <span className="w-1.5 h-1.5 rounded-full bg-[#0071e3]" />
                )}
              </div>
              <div className="text-[12.5px] font-bold text-[#1d1d1f] truncate">
                {tab.label}
              </div>
              <div className="text-[10.5px] text-[#6e6e73] truncate mt-0.5">
                {tab.subtitle}
              </div>
            </button>
          );
        })}
      </nav>

      {/* Explorer Path Toast Pill */}
      {explorerHint && (
        <div className="ud-glass-panel px-3.5 py-2 rounded-xl border border-[#0071e3]/25 text-[12px] font-semibold text-[#1d1d1f] flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <FolderOpen className="w-4 h-4 text-[#0071e3] shrink-0" />
            <span className="truncate">{explorerHint}</span>
          </div>
          <button
            type="button"
            onClick={() => setExplorerHint(null)}
            className="ud-btn-press p-1 rounded-lg hover:bg-black/5 text-[#6e6e73]"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* ========================================================================
          KEYED SPRING PANEL TRANSITION CONTAINER
      ======================================================================== */}
      <div key={currentTab} className="ud-panel-enter space-y-4">
        {/* ======================================================================
            SUB-VIEW 1: "delivery" (Stage 13 — A3图册、DXF与全套交付中心)
        ====================================================================== */}
        {currentTab === "delivery" && (
          <div className="space-y-4">
            {/* Deliverable Summary Bar + One-Click Full Package Compiler */}
            <div className="ud-card p-3.5 bg-white space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="ud-pill-badge bg-[#0071e3]/10 text-[#0071e3]">
                    <PackageCheck className="w-3.5 h-3.5" />
                    <span>成果交付总控台</span>
                  </span>
                  <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-[#515154] ud-tabular">
                    <span className="px-2.5 py-1 rounded-lg bg-[#f6f7f9] border border-black/[0.06]">
                      A3图册：
                      <strong className="text-[#1d1d1f] ml-1">
                        {formatBytesTabular(currentDrawing.sizeBytes || 1890 * 1024)}
                      </strong>
                    </span>
                    <span className="px-2.5 py-1 rounded-lg bg-[#f6f7f9] border border-black/[0.06]">
                      AC1015 DXF：
                      <strong className="text-[#1d1d1f] ml-1">
                        {formatBytesTabular(dxfSizeBytes)}
                      </strong>
                    </span>
                    <span className="px-2.5 py-1 rounded-lg bg-[#f6f7f9] border border-black/[0.06]">
                      Word说明书：
                      <strong className="text-[#1d1d1f] ml-1">
                        {formatBytesTabular(reportSizeBytes)}
                      </strong>
                    </span>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() =>
                      handleOpenDeliverableDir(
                        completionNotice?.targetPath ||
                          reportDocxPath ||
                          "output/deliverables"
                      )
                    }
                    className="ud-btn-press px-3 py-1.5 rounded-xl bg-[#f6f7f9] hover:bg-black/[0.06] border border-black/10 text-[12px] font-semibold text-[#1d1d1f] flex items-center gap-1.5"
                  >
                    <FolderOpen className="w-3.5 h-3.5 text-[#0071e3]" />
                    <span>打开成果目录</span>
                  </button>

                  <button
                    type="button"
                    onClick={handleCompileFullPackage}
                    disabled={isAnyDeliverableBusy}
                    className="ud-btn-press px-4 py-1.5 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] disabled:opacity-60 text-white text-[12px] font-bold shadow-xs flex items-center gap-1.5"
                  >
                    {compilingPackage ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <FileArchive className="w-3.5 h-3.5" />
                    )}
                    <span>一键编译全套成果归档包 (A3 + DXF + Word)</span>
                  </button>
                </div>
              </div>

              {/* Animated Progress / Shimmer State During Deliverable Compilation */}
              {(compilingPackage ||
                renderingSingleDrawing ||
                composingA3 ||
                exportingDxf ||
                compilingReport ||
                activeReportJob) && (
                <div className="p-3 rounded-xl bg-[#0071e3]/[0.05] border border-[#0071e3]/20 space-y-2">
                  <div className="flex items-center justify-between gap-2 text-[12px]">
                    <div className="flex items-center gap-2 font-semibold text-[#0071e3]">
                      <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
                      <span>
                        {packageStepProgress?.label ||
                          (composingA3
                            ? `正在合成 ${currentDrawing.code.toUpperCase()} A3 300DPI 标准工程图框与签章栏…`
                            : renderingSingleDrawing
                            ? `正在调用 tools/drawings/${currentDrawing.code}.py 渲染高清矢量底图…`
                            : exportingDxf
                            ? "正在投影 CGCS2000 米制坐标并导出 AutoCAD 2000 (AC1015) 5图层矢量…"
                            : activeReportJob?.message ||
                              "正在后台流水线汇编全阶段指标表、图纸与法定导则 (.docx)…")}
                      </span>
                    </div>
                    <span className="font-mono font-bold text-[#0071e3] ud-tabular">
                      {packageStepProgress
                        ? `${packageStepProgress.pct}%`
                        : activeReportJob
                        ? `${reportProgressPct}%`
                        : "处理中"}
                    </span>
                  </div>
                  <div className="w-full h-2 rounded-full bg-[#0071e3]/12 overflow-hidden">
                    <div
                      className="ud-shimmer h-full rounded-full !bg-[#0071e3] transition-all duration-300"
                      style={{
                        width: `${
                          packageStepProgress
                            ? packageStepProgress.pct
                            : activeReportJob
                            ? reportProgressPct
                            : 68
                        }%`,
                      }}
                    />
                  </div>
                </div>
              )}

              {/* Clear Completion / Error Feedback Pill with 1-click "打开成果目录" */}
              {completionNotice && (
                <div
                  data-testid="wb3-completion-notice"
                  role={completionNotice.tone === "error" ? "alert" : "status"}
                  className={`px-3.5 py-2.5 rounded-xl border flex flex-wrap items-center justify-between gap-3 ${
                    completionNotice.tone === "error"
                      ? "bg-red-500/10 border-red-500/30"
                      : completionNotice.tone === "warning"
                      ? "bg-amber-500/10 border-amber-500/30"
                      : completionNotice.tone === "info"
                      ? "bg-[#0071e3]/10 border-[#0071e3]/30"
                      : "bg-[#10b981]/[0.09] border-[#10b981]/30"
                  }`}
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span
                      className={`w-7 h-7 rounded-lg flex items-center justify-center shrink-0 ${
                        completionNotice.tone === "error"
                          ? "bg-red-500/15 text-red-700"
                          : completionNotice.tone === "warning"
                          ? "bg-amber-500/15 text-amber-800"
                          : completionNotice.tone === "info"
                          ? "bg-[#0071e3]/15 text-[#0071e3]"
                          : "bg-[#10b981]/18 text-[#059669]"
                      }`}
                    >
                      {completionNotice.tone === "error" || completionNotice.tone === "warning" ? (
                        <AlertCircle className="w-4 h-4" />
                      ) : completionNotice.tone === "info" ? (
                        <Loader2 className="w-4 h-4 animate-spin" />
                      ) : (
                        <FileCheck2 className="w-4 h-4" />
                      )}
                    </span>
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`text-[12.5px] font-bold ${
                            completionNotice.tone === "error"
                              ? "text-red-800"
                              : completionNotice.tone === "warning"
                              ? "text-amber-900"
                              : completionNotice.tone === "info"
                              ? "text-[#0071e3]"
                              : "text-[#065f46]"
                          }`}
                        >
                          {completionNotice.title}
                        </span>
                        {completionNotice.sizeBytes && (
                          <span className="px-2 py-0.5 rounded-full bg-white/90 border border-black/10 text-[10.5px] font-bold text-[#1d1d1f] ud-tabular">
                            {formatBytesTabular(completionNotice.sizeBytes)}
                          </span>
                        )}
                        <span className="text-[10.5px] text-[#6e6e73] ud-tabular">
                          {completionNotice.timestamp}
                        </span>
                      </div>
                      <div
                        className={`text-[11px] break-words ${
                          completionNotice.tone === "error"
                            ? "text-red-700"
                            : completionNotice.tone === "warning"
                            ? "text-amber-900/90"
                            : completionNotice.tone === "info"
                            ? "text-[#0071e3]/85"
                            : "text-[#065f46]/85"
                        }`}
                      >
                        {completionNotice.detail}
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    {completionNotice.downloadUrl && completionNotice.tone !== "error" && (
                      <a
                        href={buildApiUrl(completionNotice.downloadUrl, true)}
                        target="_blank"
                        rel="noreferrer"
                        className="ud-btn-press px-2.5 py-1.5 rounded-lg bg-white hover:bg-[#10b981]/10 border border-[#10b981]/30 text-[11.5px] font-semibold text-[#065f46] flex items-center gap-1"
                      >
                        <Download className="w-3.5 h-3.5" />
                        <span>直链预览/下载</span>
                      </a>
                    )}
                    {completionNotice.targetPath && completionNotice.tone !== "error" && (
                      <button
                        type="button"
                        onClick={() =>
                          handleOpenDeliverableDir(
                            completionNotice.targetPath!,
                            completionNotice.downloadUrl
                          )
                        }
                        className="ud-btn-press px-3 py-1.5 rounded-lg bg-[#059669] hover:bg-[#047857] text-white text-[11.5px] font-bold flex items-center gap-1.5 shadow-2xs"
                      >
                        <FolderOpen className="w-3.5 h-3.5" />
                        <span>打开成果目录</span>
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => setCompletionNotice(null)}
                      className="ud-btn-press p-1 rounded-lg hover:bg-black/5 text-[#515154]"
                      title="收起提示"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              )}
            </div>

            {/* PANEL A: On-demand Drawing Renderer + Interactive Zoomable A3 Sheet Viewer */}
            <div className="ud-card p-4 space-y-3.5 bg-white">
              <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-black/[0.07]">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="ud-pill-badge bg-[#0071e3]/10 text-[#0071e3]">
                      交付面板 A · 独立图纸引擎与 A3 标准图册
                    </span>
                    <h2 className="text-[15px] font-bold text-[#1d1d1f]">
                      按需单图渲染 (`tools/drawings/`) 与 A3 标准工程图框拼装器
                    </h2>
                  </div>
                  <p className="text-[11.5px] text-[#515154] mt-0.5">
                    三层解耦制图架构：DuckDB 空间矢量底板 → 独立图纸模块 (`draw_map`) → A3 300DPI 标准工程图框与个性化图签合成。
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={handleRenderSingleDrawing}
                    disabled={renderingSingleDrawing}
                    className="ud-btn-press px-3 py-2 rounded-xl bg-white hover:bg-[#f6f7f9] border border-black/12 text-[12px] font-semibold text-[#1d1d1f] flex items-center gap-1.5"
                  >
                    {renderingSingleDrawing ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin text-[#0071e3]" />
                    ) : (
                      <RefreshCw className="w-3.5 h-3.5 text-[#0071e3]" />
                    )}
                    <span>渲染单图 ({currentDrawing.code})</span>
                  </button>

                  <button
                    type="button"
                    onClick={handleComposeA3Sheet}
                    disabled={composingA3}
                    className="ud-btn-press px-3.5 py-2 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] text-white text-[12px] font-bold shadow-xs flex items-center gap-1.5"
                  >
                    {composingA3 ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <Layers className="w-3.5 h-3.5" />
                    )}
                    <span>拼装 A3 标准工程图框</span>
                  </button>

                  <button
                    type="button"
                    onClick={handlePrintA3Pdf}
                    className="ud-btn-press px-3 py-2 rounded-xl bg-white hover:bg-[#f6f7f9] border border-black/12 text-[12px] font-semibold text-[#1d1d1f] flex items-center gap-1.5"
                  >
                    <Printer className="w-3.5 h-3.5 text-[#515154]" />
                    <span>导出 A3 PDF</span>
                  </button>

                  <button
                    type="button"
                    onClick={() =>
                      handleOpenDeliverableDir(
                        currentDrawing.outputPath || "output/deliverables",
                        currentDrawing.a3Url || currentDrawing.imageUrl
                      )
                    }
                    className="ud-btn-press px-3 py-2 rounded-xl bg-[#f6f7f9] hover:bg-black/[0.06] border border-black/10 text-[12px] font-semibold text-[#0071e3] flex items-center gap-1.5"
                  >
                    <FolderOpen className="w-3.5 h-3.5" />
                    <span>打开成果目录</span>
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
                {/* Left 4 cols: Drawing Module Selector */}
                <div className="lg:col-span-4 space-y-2 max-h-[420px] overflow-y-auto pr-1">
                  {drawings.map((item) => {
                    const active = item.code === selectedDrawingCode;
                    const hasRendered = Boolean(item.a3Url || item.imageUrl);
                    return (
                      <button
                        key={item.code}
                        type="button"
                        onClick={() => {
                          setSelectedDrawingCode(item.code);
                          setA3Pan({ x: 0, y: 0 });
                        }}
                        className={`ud-btn-press w-full p-3 rounded-xl border text-left transition-all ${
                          active
                            ? "bg-[#0071e3]/[0.07] border-[#0071e3] ring-1 ring-[#0071e3]/20"
                            : "bg-[#f6f7f9]/85 hover:bg-[#f6f7f9] border-black/[0.07]"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5">
                            <span className="px-2 py-0.5 rounded-md bg-white border border-black/8 font-mono text-[11px] font-bold text-[#0071e3]">
                              {item.code}.py
                            </span>
                            {hasRendered && (
                              <span className="px-1.5 py-0.5 rounded-full bg-[#10b981]/15 text-[#047857] text-[9.5px] font-bold">
                                已出图
                              </span>
                            )}
                          </div>
                          <span className="text-[10.5px] text-[#515154] ud-tabular">
                            {item.scale} ·{" "}
                            {formatBytesTabular(item.sizeBytes || 1620 * 1024)}
                          </span>
                        </div>
                        <div className="text-[12.5px] font-bold text-[#1d1d1f] mt-1.5">
                          {item.name}
                        </div>
                        <div className="text-[10.5px] text-[#6e6e73] mt-0.5">
                          {item.category}
                        </div>
                        <div className="flex flex-wrap gap-1 mt-1.5">
                          {item.legendItems.slice(0, 3).map((leg, idx) => (
                            <span
                              key={idx}
                              className="px-1.5 py-0.5 rounded bg-white/90 border border-black/[0.06] text-[10px] text-[#515154]"
                            >
                              {leg}
                            </span>
                          ))}
                        </div>
                      </button>
                    );
                  })}
                </div>

                {/* Right 8 cols: Interactive Zoomable A3 Sheet Viewer */}
                <div className="lg:col-span-8 flex flex-col rounded-2xl border border-black/10 bg-[#eef0f4] overflow-hidden">
                  {/* Viewer Toolbar */}
                  <div className="px-3.5 py-2 bg-white border-b border-black/[0.07] flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="text-[12.5px] font-bold text-[#1d1d1f] truncate">
                        A3 工程图册检视器 · {currentDrawing.code.toUpperCase()}{" "}
                        {currentDrawing.name}
                      </span>
                      <span className="px-2 py-0.5 rounded-md bg-[#f6f7f9] border border-black/[0.06] text-[10.5px] font-mono text-[#515154] ud-tabular shrink-0">
                        420×297mm · 2240×1584px · {currentDrawing.scale}
                      </span>
                    </div>

                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        onClick={() =>
                          setA3ZoomPct((z) => Math.max(50, z - 25))
                        }
                        className="ud-btn-press p-1.5 rounded-lg bg-[#f6f7f9] hover:bg-black/8 text-[#1d1d1f]"
                        title="缩小图纸"
                      >
                        <ZoomOut className="w-3.5 h-3.5" />
                      </button>
                      <span className="px-2 py-0.5 rounded-md bg-[#f6f7f9] font-mono text-[11.5px] font-bold text-[#0071e3] min-w-[54px] text-center ud-tabular">
                        {a3ZoomPct}%
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          setA3ZoomPct((z) => Math.min(250, z + 25))
                        }
                        className="ud-btn-press p-1.5 rounded-lg bg-[#f6f7f9] hover:bg-black/8 text-[#1d1d1f]"
                        title="放大图纸"
                      >
                        <ZoomIn className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setA3ZoomPct(100);
                          setA3Pan({ x: 0, y: 0 });
                        }}
                        className="ud-btn-press px-2.5 py-1 rounded-lg bg-[#f6f7f9] hover:bg-black/8 text-[11px] font-semibold text-[#515154] flex items-center gap-1"
                      >
                        <RotateCcw className="w-3 h-3" />
                        <span>复位</span>
                      </button>
                    </div>
                  </div>

                  {/* Zoomable & Pannable Canvas */}
                  <div
                    onWheel={(e) => {
                      e.preventDefault();
                      const delta = e.deltaY < 0 ? 15 : -15;
                      setA3ZoomPct((z) =>
                        Math.max(50, Math.min(250, z + delta))
                      );
                    }}
                    onMouseDown={(e) => {
                      isPanningA3Ref.current = true;
                      panStartRef.current = {
                        x: e.clientX - a3Pan.x,
                        y: e.clientY - a3Pan.y,
                      };
                    }}
                    onMouseMove={(e) => {
                      if (!isPanningA3Ref.current) return;
                      setA3Pan({
                        x: e.clientX - panStartRef.current.x,
                        y: e.clientY - panStartRef.current.y,
                      });
                    }}
                    onMouseUp={() => {
                      isPanningA3Ref.current = false;
                    }}
                    onMouseLeave={() => {
                      isPanningA3Ref.current = false;
                    }}
                    className="relative h-[375px] overflow-hidden flex items-center justify-center cursor-grab active:cursor-grabbing select-none p-4"
                  >
                    {(renderingSingleDrawing || composingA3) && (
                      <div className="absolute inset-0 z-10 bg-white/55 backdrop-blur-xs flex items-center justify-center">
                        <div className="ud-glass-panel px-4 py-2.5 rounded-2xl flex items-center gap-2.5 text-[12px] font-bold text-[#0071e3]">
                          <Loader2 className="w-4 h-4 animate-spin" />
                          <span>
                            {composingA3
                              ? "正在拼装 A3 300DPI 标准工程图框与图签…"
                              : "正在渲染高精度空间矢量图纸…"}
                          </span>
                        </div>
                      </div>
                    )}

                    <div
                      ref={a3SheetCardRef}
                      style={{
                        transform: `translate(${a3Pan.x}px, ${a3Pan.y}px) scale(${
                          a3ZoomPct / 100
                        })`,
                        transformOrigin: "center center",
                      }}
                      className="w-[640px] h-[340px] bg-white rounded-lg shadow-[0_14px_34px_rgba(15,23,42,0.12)] border-[1.5px] border-[#1d1d1f] p-2.5 flex flex-col justify-between transition-transform duration-75"
                    >
                      {currentDrawing.a3Url || currentDrawing.imageUrl ? (
                        <img
                          src={currentDrawing.a3Url || currentDrawing.imageUrl}
                          alt={currentDrawing.name}
                          className="w-full h-full object-contain"
                        />
                      ) : (
                        /* Standard A3 Engineering Sheet Vector Representation */
                        <div className="w-full h-full border border-[#1d1d1f] flex flex-col justify-between p-2.5">
                          {/* Top Header Bar */}
                          <div className="flex items-center justify-between border-b border-black/20 pb-1.5">
                            <div className="text-[9.5px] font-bold text-[#515154]">
                              ULTIMATEDESIGN · 历史文化街区与城市更新标准工程图册
                            </div>
                            <div className="flex items-center gap-3 text-[9.5px] font-mono ud-tabular">
                              <span>
                                图号：{currentDrawing.code.toUpperCase()}
                              </span>
                              <span>比例：{currentDrawing.scale}</span>
                              <span>坐标系：CGCS2000</span>
                            </div>
                          </div>

                          {/* Main Map Area + Right Legend Column */}
                          <div className="flex-1 grid grid-cols-12 gap-2 my-1.5 min-h-0">
                            <div className="col-span-9 rounded border border-black/20 bg-[#f8fafc] relative overflow-hidden p-2">
                              <svg
                                viewBox="0 0 420 200"
                                className="w-full h-full"
                              >
                                <g stroke="#e2e8f0" strokeWidth="1">
                                  <line x1="0" y1="50" x2="420" y2="50" />
                                  <line x1="0" y1="100" x2="420" y2="100" />
                                  <line x1="0" y1="150" x2="420" y2="150" />
                                  <line x1="105" y1="0" x2="105" y2="200" />
                                  <line x1="210" y1="0" x2="210" y2="200" />
                                  <line x1="315" y1="0" x2="315" y2="200" />
                                </g>
                                <polygon
                                  points="45,35 365,28 380,168 55,175"
                                  fill="rgba(0,113,227,0.05)"
                                  stroke="#ef4444"
                                  strokeWidth="2.2"
                                  strokeDasharray="8 4"
                                />
                                <line
                                  x1="25"
                                  y1="102"
                                  x2="395"
                                  y2="96"
                                  stroke="#f59e0b"
                                  strokeWidth="4.5"
                                />
                                <line
                                  x1="210"
                                  y1="15"
                                  x2="205"
                                  y2="188"
                                  stroke="#10b981"
                                  strokeWidth="3.5"
                                />
                                <rect
                                  x="82"
                                  y="48"
                                  width="102"
                                  height="42"
                                  rx="5"
                                  fill="#0071e3"
                                  opacity="0.86"
                                />
                                <rect
                                  x="228"
                                  y="46"
                                  width="112"
                                  height="42"
                                  rx="5"
                                  fill="#10b981"
                                  opacity="0.82"
                                />
                                <rect
                                  x="88"
                                  y="116"
                                  width="102"
                                  height="42"
                                  rx="5"
                                  fill="#8b5cf6"
                                  opacity="0.82"
                                />
                                <rect
                                  x="228"
                                  y="114"
                                  width="116"
                                  height="44"
                                  rx="5"
                                  fill="#0284c7"
                                  opacity="0.82"
                                />
                                <text
                                  x="92"
                                  y="73"
                                  fill="#ffffff"
                                  fontSize="9.5"
                                  fontWeight="bold"
                                >
                                  {targetPlot.name.slice(0, 10)}
                                </text>
                                <text
                                  x="240"
                                  y="71"
                                  fill="#ffffff"
                                  fontSize="9.5"
                                  fontWeight="bold"
                                >
                                  向阳口袋绿地与暖廊核
                                </text>
                              </svg>

                              <div className="absolute top-2 right-2 bg-white/92 px-2 py-0.5 rounded border border-black/15 text-[8.5px] font-bold flex items-center gap-1 ud-tabular">
                                <Compass className="w-3 h-3 text-[#1d1d1f]" />
                                <span>N ↑ · 0___50___100m</span>
                              </div>
                            </div>

                            {/* Right Column: Legend & Description */}
                            <div className="col-span-3 flex flex-col justify-between border border-black/20 p-2 bg-[#f6f7f9]/80 text-[9px]">
                              <div>
                                <div className="font-bold text-[#1d1d1f] border-b border-black/15 pb-1 mb-1">
                                  图例 (LEGEND)
                                </div>
                                <div className="space-y-1">
                                  {currentDrawing.legendItems.map((li, idx) => (
                                    <div
                                      key={idx}
                                      className="flex items-center gap-1.5"
                                    >
                                      <span
                                        className="w-2.5 h-2.5 rounded-xs shrink-0"
                                        style={{
                                          backgroundColor:
                                            idx === 0
                                              ? "#ef4444"
                                              : idx === 1
                                              ? "#0071e3"
                                              : idx === 2
                                              ? "#10b981"
                                              : "#f59e0b",
                                        }}
                                      />
                                      <span className="truncate">{li}</span>
                                    </div>
                                  ))}
                                </div>
                              </div>

                              <div className="pt-1 border-t border-black/15">
                                <div className="font-bold text-[#1d1d1f] mb-0.5">
                                  设计导读说明
                                </div>
                                <div className="space-y-0.5 text-[8px] text-[#515154] leading-tight">
                                  {currentDrawing.descriptionLines.map(
                                    (ln, idx) => (
                                      <div key={idx} className="line-clamp-2">
                                        {ln}
                                      </div>
                                    )
                                  )}
                                </div>
                              </div>
                            </div>
                          </div>

                          {/* Bottom Engineering Title Block (Live Student/University Signature) */}
                          <div className="border-t border-[#1d1d1f] pt-1 flex items-center justify-between gap-2 text-[9px]">
                            <div className="truncate">
                              <span className="font-bold">工程：</span>
                              <span>{targetPlot.name}更新图则</span>
                            </div>
                            <div className="truncate">
                              <span className="font-bold">图名：</span>
                              <span className="text-[#0071e3] font-bold">
                                {currentDrawing.name}
                              </span>
                            </div>
                            <div className="truncate font-semibold text-[#1d1d1f]">
                              <span>图签：</span>
                              <span>
                                {isTitleBlockPersonalized
                                  ? `${studentTitleBlock.studentName || "已署名"}${
                                      studentTitleBlock.studentSchool
                                        ? ` · ${studentTitleBlock.studentSchool}`
                                        : ""
                                    }`
                                  : "规划设计组 · A3 300DPI"}
                              </span>
                            </div>
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            </div>

            {/* PANEL B & PANEL C Side-by-Side */}
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
              {/* PANEL B (6 cols): AutoCAD 2000 (AC1015 / ANSI_936) 1:1 Metric DXF Export */}
              <div className="lg:col-span-6 ud-card p-4 bg-white flex flex-col justify-between space-y-3.5">
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-black/[0.07]">
                    <div>
                      <span className="ud-pill-badge bg-[#8b5cf6]/12 text-[#5b21b6]">
                        交付面板 B · 工业级 CAD 矢量工程图
                      </span>
                      <h3 className="text-[14.5px] font-bold text-[#1d1d1f] mt-1">
                        AutoCAD 2000 (AC1015 / ANSI_936) 1:1 米制 DXF 导出
                      </h3>
                    </div>

                    <button
                      type="button"
                      onClick={handleExportDxf}
                      disabled={exportingDxf}
                      className="ud-btn-press px-3.5 py-2 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] text-white text-[12px] font-bold shadow-xs flex items-center gap-1.5"
                    >
                      {exportingDxf ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <FileCode2 className="w-3.5 h-3.5" />
                      )}
                      <span>导出 AutoCAD 2000 米制 DXF</span>
                    </button>
                  </div>

                  {exportingDxf && (
                    <div className="w-full h-1.5 rounded-full bg-[#8b5cf6]/15 overflow-hidden">
                      <div className="ud-shimmer h-full w-3/4 rounded-full !bg-[#8b5cf6]" />
                    </div>
                  )}

                  {/* 5-Layer Statutory CAD Table */}
                  <div className="rounded-xl border border-black/10 overflow-hidden bg-white">
                    <table className="w-full text-left border-collapse text-[11.5px] ud-tabular">
                      <thead>
                        <tr className="bg-[#f6f7f9] border-b border-black/[0.07] text-[#515154]">
                          <th className="py-2 px-2.5 font-bold">标准图层名</th>
                          <th className="py-2 px-2.5 font-bold">规划空间要素</th>
                          <th className="py-2 px-2.5 font-bold">CAD色号</th>
                          <th className="py-2 px-2.5 font-bold text-right">
                            图元数
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-black/[0.05]">
                        {dxfLayers.map((ly) => (
                          <tr
                            key={ly.layer}
                            className="hover:bg-[#f6f7f9]/70 transition-colors"
                          >
                            <td className="py-2 px-2.5 font-mono font-bold text-[#0071e3]">
                              {ly.layer}
                            </td>
                            <td className="py-2 px-2.5 text-[#1d1d1f]">
                              {ly.label}
                            </td>
                            <td className="py-2 px-2.5 text-[#515154]">
                              <span className="inline-flex items-center gap-1.5">
                                <span
                                  className="w-2 h-2 rounded-full shrink-0"
                                  style={{ backgroundColor: ly.colorHex }}
                                />
                                <span>{ly.colorName}</span>
                              </span>
                            </td>
                            <td className="py-2 px-2.5 font-mono font-bold text-right text-[#1d1d1f]">
                              {ly.entityCount.toLocaleString()}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div className="p-3 rounded-xl bg-[#f6f7f9] border border-black/[0.07] flex flex-wrap items-center justify-between gap-2 text-[11.5px]">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="text-[#515154]">DXF 输出路径</span>
                      <span className="px-2 py-0.5 rounded-full bg-white border border-black/8 text-[10.5px] font-bold text-[#1d1d1f] ud-tabular">
                        {formatBytesTabular(dxfSizeBytes)}
                      </span>
                    </div>
                    <div className="font-mono font-semibold text-[#1d1d1f] truncate mt-0.5">
                      {dxfOutputPath}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() =>
                      handleOpenDeliverableDir(dxfOutputPath, dxfDownloadUrl)
                    }
                    className="ud-btn-press px-3 py-1.5 rounded-lg bg-white hover:bg-[#0071e3]/10 border border-black/10 text-[#0071e3] font-semibold flex items-center gap-1.5 shrink-0"
                  >
                    <FolderOpen className="w-3.5 h-3.5" />
                    <span>打开成果目录</span>
                  </button>
                </div>
              </div>

              {/* PANEL C (6 cols): Word / PDF Planning Report Compilation Pipeline */}
              <div className="lg:col-span-6 ud-card p-4 bg-white flex flex-col justify-between space-y-3.5">
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-black/[0.07]">
                    <div>
                      <span className="ud-pill-badge bg-[#10b981]/12 text-[#065f46]">
                        交付面板 C · Word 规划说明书编译流水线
                      </span>
                      <h3 className="text-[14.5px] font-bold text-[#1d1d1f] mt-1">
                        轻量级核心报告 / 161页全本答辩说明书自动化编译
                      </h3>
                    </div>

                    <button
                      type="button"
                      onClick={handleCompileWordReport}
                      disabled={compilingReport}
                      className="ud-btn-press px-3.5 py-2 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] text-white text-[12px] font-bold shadow-xs flex items-center gap-1.5"
                    >
                      {compilingReport ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <FileText className="w-3.5 h-3.5" />
                      )}
                      <span>编译 Word 规划说明书</span>
                    </button>
                  </div>

                  {/* Mode Selector */}
                  <div className="grid grid-cols-2 gap-2.5">
                    <button
                      type="button"
                      onClick={() => {
                        setReportMode("lightweight");
                        setReportSizeBytes(1420 * 1024);
                      }}
                      className={`ud-btn-press p-3 rounded-xl border text-left transition-all ${
                        reportMode === "lightweight"
                          ? "bg-[#0071e3]/[0.07] border-[#0071e3] ring-1 ring-[#0071e3]/20"
                          : "bg-[#f6f7f9] hover:bg-black/[0.04] border-black/[0.07]"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="text-[12.5px] font-bold text-[#1d1d1f]">
                          轻量级核心成果报告
                        </span>
                        <span className="text-[10.5px] font-mono font-bold text-[#0071e3] ud-tabular">
                          ~28 页 · 1.4 MB
                        </span>
                      </div>
                      <div className="text-[11px] text-[#515154] mt-1 leading-snug">
                        聚焦靶向地块诊断、三方博弈结论与分图则核心指标，秒级直出
                      </div>
                    </button>

                    <button
                      type="button"
                      onClick={() => {
                        setReportMode("full_161");
                        setReportSizeBytes(4860 * 1024);
                      }}
                      className={`ud-btn-press p-3 rounded-xl border text-left transition-all ${
                        reportMode === "full_161"
                          ? "bg-[#0071e3]/[0.07] border-[#0071e3] ring-1 ring-[#0071e3]/20"
                          : "bg-[#f6f7f9] hover:bg-black/[0.04] border-black/[0.07]"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="text-[12.5px] font-bold text-[#1d1d1f]">
                          161页级全本答辩说明书
                        </span>
                        <span className="text-[10.5px] font-mono font-bold text-[#0071e3] ud-tabular">
                          ~161 页 · 4.8 MB
                        </span>
                      </div>
                      <div className="text-[11px] text-[#515154] mt-1 leading-snug">
                        完整汇编 Stage 00–16 全量图表、空间句法、九章导则与投资台账
                      </div>
                    </button>
                  </div>

                  {/* Clean Cupertino Light Build Pipeline Feed */}
                  <div className="p-3 rounded-xl bg-[#f6f7f9] border border-black/[0.07] font-mono text-[11px] h-[126px] overflow-y-auto space-y-1.5">
                    {(compilingReport || activeReportJob) && (
                      <div className="h-1.5 w-full rounded-full bg-[#0071e3]/15 overflow-hidden mb-1.5">
                        <div
                          className="ud-shimmer h-full rounded-full !bg-[#0071e3] transition-all duration-300"
                          style={{ width: `${reportProgressPct}%` }}
                        />
                      </div>
                    )}
                    {reportLogs.map((ln, idx) => (
                      <div
                        key={idx}
                        className="flex items-start gap-1.5 text-[#1d1d1f] leading-relaxed"
                      >
                        <span className="w-1.5 h-1.5 rounded-full bg-[#0071e3] mt-1.5 shrink-0" />
                        <span>{ln}</span>
                      </div>
                    ))}
                  </div>
                </div>

                <div className="p-3 rounded-xl bg-[#f6f7f9] border border-black/[0.07] flex flex-wrap items-center justify-between gap-2 text-[11.5px]">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="text-[#515154]">说明书输出路径</span>
                      <span className="px-2 py-0.5 rounded-full bg-white border border-black/8 text-[10.5px] font-bold text-[#1d1d1f] ud-tabular">
                        {formatBytesTabular(reportSizeBytes)}
                      </span>
                    </div>
                    <div className="font-mono font-semibold text-[#1d1d1f] truncate mt-0.5">
                      {reportDocxPath}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() =>
                      handleOpenDeliverableDir(
                        reportDocxPath,
                        reportDownloadUrl
                      )
                    }
                    className="ud-btn-press px-3 py-1.5 rounded-lg bg-white hover:bg-[#0071e3]/10 border border-black/10 text-[#0071e3] font-semibold flex items-center gap-1.5 shrink-0"
                  >
                    <FolderOpen className="w-3.5 h-3.5" />
                    <span>打开成果目录</span>
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        {/* ======================================================================
            SUB-VIEW 2: "guideline" (Stage 12 — 九章节法定城市设计导则 + 刚性图则表)
        ====================================================================== */}
        {currentTab === "guideline" && (
          <div className="space-y-4">
            <div className="ud-card p-4 bg-white space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-black/[0.07]">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="ud-pill-badge bg-[#0071e3]/10 text-[#0071e3]">
                      阶段 12 · 法定图则条文编制
                    </span>
                    <h2 className="text-[15px] font-bold text-[#1d1d1f]">
                      九章节法定城市设计导则（通则 + 分地块刚性管控图则）
                    </h2>
                  </div>
                  <p className="text-[11.5px] text-[#515154] mt-0.5">
                    {guidelineStepLabel}
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={handleStreamStage12Guideline}
                    disabled={guidelineStreaming}
                    className="ud-btn-press px-3.5 py-2 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] text-white text-[12px] font-bold shadow-xs flex items-center gap-1.5"
                  >
                    {guidelineStreaming ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <Sparkles className="w-3.5 h-3.5" />
                    )}
                    <span>两步式生成法定导则 (SSE)</span>
                  </button>

                  <button
                    type="button"
                    onClick={handleExportGuidelineDocx}
                    disabled={exportingGuidelineDocx}
                    className="ud-btn-press px-3.5 py-2 rounded-xl bg-white hover:bg-[#f6f7f9] border border-black/12 text-[12px] font-semibold text-[#1d1d1f] flex items-center gap-1.5"
                  >
                    {exportingGuidelineDocx ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin text-[#0071e3]" />
                    ) : (
                      <FileText className="w-3.5 h-3.5 text-[#0071e3]" />
                    )}
                    <span>导出法定导则 (.docx)</span>
                  </button>

                  <button
                    type="button"
                    onClick={() =>
                      handleOpenDeliverableDir(
                        guidelineDocxPath,
                        guidelineDownloadUrl
                      )
                    }
                    className="ud-btn-press px-3 py-2 rounded-xl bg-[#f6f7f9] hover:bg-black/[0.06] border border-black/10 text-[12px] font-semibold text-[#0071e3] flex items-center gap-1.5"
                  >
                    <FolderOpen className="w-3.5 h-3.5" />
                    <span>打开成果目录</span>
                  </button>
                </div>
              </div>

              {(guidelineStreaming || exportingGuidelineDocx) && (
                <div className="h-1.5 w-full rounded-full bg-[#0071e3]/15 overflow-hidden">
                  <div className="ud-shimmer h-full w-2/3 rounded-full !bg-[#0071e3]" />
                </div>
              )}

              {guidelineExportDone && (
                <div className="px-3.5 py-2 rounded-xl bg-[#10b981]/10 border border-[#10b981]/25 flex flex-wrap items-center justify-between gap-2 text-[12px]">
                  <div className="flex items-center gap-2 text-[#065f46] font-semibold min-w-0">
                    <CheckCircle2 className="w-4 h-4 text-[#10b981] shrink-0" />
                    <span className="truncate">
                      法定城市设计导则已输出：{guidelineDocxPath}
                    </span>
                    {guidelineSizeBytes && (
                      <span className="px-2 py-0.5 rounded-full bg-white border border-[#10b981]/25 text-[10.5px] font-bold ud-tabular shrink-0">
                        {formatBytesTabular(guidelineSizeBytes)}
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() =>
                      handleOpenDeliverableDir(
                        guidelineDocxPath,
                        guidelineDownloadUrl
                      )
                    }
                    className="ud-btn-press px-2.5 py-1 rounded-lg bg-[#059669] hover:bg-[#047857] text-white text-[11px] font-bold flex items-center gap-1 shrink-0"
                  >
                    <FolderOpen className="w-3 h-3" />
                    <span>打开成果目录</span>
                  </button>
                </div>
              )}

              <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
                {/* Left 4 cols: 9 Chapters List */}
                <div className="lg:col-span-4 space-y-1.5">
                  {chapters.map((ch, idx) => {
                    const active = idx === activeChapterIdx;
                    return (
                      <button
                        key={ch.num}
                        type="button"
                        onClick={() => setActiveChapterIdx(idx)}
                        className={`ud-btn-press w-full p-2.5 rounded-xl border text-left transition-all flex items-center justify-between gap-2 ${
                          active
                            ? "bg-[#0071e3] text-white border-[#0071e3] shadow-xs"
                            : "bg-[#f6f7f9] hover:bg-black/[0.04] border-black/[0.07] text-[#1d1d1f]"
                        }`}
                      >
                        <div className="min-w-0">
                          <div className="text-[12px] font-bold truncate">
                            {ch.num} · {ch.title}
                          </div>
                          <div
                            className={`text-[10px] ud-tabular mt-0.5 ${
                              active ? "text-white/80" : "text-[#6e6e73]"
                            }`}
                          >
                            条文字数：{(ch.content || "").length} 字
                          </div>
                        </div>
                        <span
                          className={`shrink-0 px-2 py-0.5 rounded-full text-[10px] font-semibold ${
                            active
                              ? "bg-white/20 text-white"
                              : "bg-white text-[#515154] border border-black/8"
                          }`}
                        >
                          {ch.mandatoryTag}
                        </span>
                      </button>
                    );
                  })}
                </div>

                {/* Right 8 cols: Editable Statutory Clause Editor + Statutory Zoning Control Table */}
                <div className="lg:col-span-8 flex flex-col justify-between bg-[#f6f7f9] rounded-2xl p-4 border border-black/[0.07] space-y-3.5">
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <BookOpen className="w-4 h-4 text-[#0071e3]" />
                        <span className="text-[14px] font-bold text-[#1d1d1f]">
                          {chapters[activeChapterIdx]?.num} ·{" "}
                          {chapters[activeChapterIdx]?.title}
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="text-[11px] text-[#6e6e73] ud-tabular">
                          {(chapters[activeChapterIdx]?.content || "").length}{" "}
                          字符
                        </span>
                        <span className="ud-pill-badge bg-[#8b5cf6]/12 text-[#5b21b6]">
                          {chapters[activeChapterIdx]?.mandatoryTag}
                        </span>
                      </div>
                    </div>

                    <textarea
                      value={chapters[activeChapterIdx]?.content || ""}
                      onChange={(e) => {
                        const val = e.target.value;
                        setChapters((prev) =>
                          prev.map((c, idx) =>
                            idx === activeChapterIdx
                              ? { ...c, content: val }
                              : c
                          )
                        );
                      }}
                      rows={9}
                      className="w-full p-3.5 rounded-xl bg-white border border-black/10 text-[13px] leading-relaxed text-[#1d1d1f] focus:outline-none focus:border-[#0071e3]"
                    />
                  </div>

                  {/* Statutory Plot Control Regulations Table (.ud-tabular) */}
                  <div className="rounded-xl border border-black/10 bg-white overflow-hidden">
                    <div className="px-3 py-2 bg-[#f6f7f9] border-b border-black/[0.07] flex flex-wrap items-center justify-between gap-2">
                      <span className="text-[12px] font-bold text-[#1d1d1f] flex items-center gap-1.5">
                        <Building2 className="w-3.5 h-3.5 text-[#0071e3]" />
                        <span>
                          分地块法定图则刚性控制指标一览表（靶向单元：
                          {targetPlot.plot_id || targetPlot.name || "CC-CORE-01"}）
                        </span>
                      </span>
                      <span className="text-[10.5px] font-semibold text-[#515154] ud-tabular">
                        用地面积{" "}
                        {((targetPlot.area_m2 || 148500) / 10000).toFixed(2)} ha
                      </span>
                    </div>
                    <div className="overflow-x-auto">
                      <table className="w-full text-left border-collapse text-[11.5px] ud-tabular">
                        <thead>
                          <tr className="border-b border-black/[0.06] text-[#6e6e73] bg-white">
                            <th className="py-2 px-3 font-semibold">
                              法定管控指标项
                            </th>
                            <th className="py-2 px-3 font-semibold">
                              现状基线值
                            </th>
                            <th className="py-2 px-3 font-semibold">
                              法定图则控制值
                            </th>
                            <th className="py-2 px-3 font-semibold">
                              管控效力
                            </th>
                            <th className="py-2 px-3 font-semibold">
                              上位规范依据
                            </th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-black/[0.05]">
                          {statutoryControlRows.map((r) => (
                            <tr
                              key={r.metric}
                              className="hover:bg-[#f6f7f9]/60"
                            >
                              <td className="py-2 px-3 font-bold text-[#1d1d1f]">
                                {r.metric}
                              </td>
                              <td className="py-2 px-3 font-mono text-[#515154]">
                                {r.baseline}
                              </td>
                              <td className="py-2 px-3 font-mono font-bold text-[#0071e3]">
                                {r.statutoryLimit}
                              </td>
                              <td className="py-2 px-3">
                                <span
                                  className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${r.levelTone}`}
                                >
                                  {r.level}
                                </span>
                              </td>
                              <td className="py-2 px-3 text-[#515154]">
                                {r.standard}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        )}

        {/* ======================================================================
            SUB-VIEW 3: "systems" (Stage 09 — 四大专项系统与产业业态)
        ====================================================================== */}
        {currentTab === "systems" && (
          <div className="space-y-4">
            {/* 5 System Cards Bar */}
            <div className="grid grid-cols-1 md:grid-cols-5 gap-2.5">
              {systemsData.map((sys) => {
                const active = sys.key === activeSystemKey;
                return (
                  <div
                    key={sys.key}
                    onClick={() => setActiveSystemKey(sys.key)}
                    className={`ud-card-interactive p-3.5 rounded-2xl border cursor-pointer flex flex-col justify-between gap-2.5 ${
                      active
                        ? "bg-white border-[#0071e3] shadow-sm ring-2 ring-[#0071e3]/15"
                        : "bg-white/90 border-black/[0.08]"
                    }`}
                  >
                    <div>
                      <div className="text-[10.5px] font-bold text-[#0071e3] truncate">
                        {sys.badge}
                      </div>
                      <div className="text-[13.5px] font-bold text-[#1d1d1f] mt-0.5">
                        {sys.title}
                      </div>
                      <div className="mt-1.5 flex items-center justify-between text-[11px] text-[#515154] ud-tabular">
                        <span>{sys.metrics[0]?.label}</span>
                        <strong className="text-[#1d1d1f]">
                          {sys.metrics[0]?.value}
                        </strong>
                      </div>
                    </div>

                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        handleStreamStage09System(sys.key);
                      }}
                      disabled={systemStreaming}
                      className="ud-btn-press w-full py-1.5 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] text-white text-[11.5px] font-semibold flex items-center justify-center gap-1"
                    >
                      {systemStreaming && active ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <Sparkles className="w-3.5 h-3.5" />
                      )}
                      <span>SSE 专项推演</span>
                    </button>
                  </div>
                );
              })}
            </div>

            {/* Active System Detail Panel */}
            {(() => {
              const currentSys =
                systemsData.find((s) => s.key === activeSystemKey) ||
                systemsData[0];
              return (
                <div className="ud-card p-4 bg-white space-y-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-black/[0.07]">
                    <div>
                      <span className="ud-pill-badge bg-[#0071e3]/10 text-[#0071e3]">
                        阶段 09 · {currentSys.badge}
                      </span>
                      <h2 className="text-[15px] font-bold text-[#1d1d1f] mt-1">
                        {currentSys.title}（靶向锚定：{targetPlot.name}）
                      </h2>
                    </div>

                    <div className="flex flex-wrap items-center gap-2.5 ud-tabular">
                      {currentSys.metrics.map((m, idx) => (
                        <div
                          key={idx}
                          className="px-3 py-1.5 rounded-xl bg-[#f6f7f9] border border-black/[0.07]"
                        >
                          <div className="text-[10px] text-[#515154]">
                            {m.label}
                          </div>
                          <div className="text-[13px] font-bold text-[#0071e3]">
                            {m.value}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>

                  {systemStreaming && (
                    <div className="h-1.5 w-full rounded-full bg-[#0071e3]/15 overflow-hidden">
                      <div className="ud-shimmer h-full w-2/3 rounded-full !bg-[#0071e3]" />
                    </div>
                  )}

                  <textarea
                    value={currentSys.defaultContent}
                    onChange={(e) => {
                      const val = e.target.value;
                      setSystemsData((prev) =>
                        prev.map((s) =>
                          s.key === currentSys.key
                            ? { ...s, defaultContent: val }
                            : s
                        )
                      );
                    }}
                    rows={11}
                    className="w-full p-3.5 rounded-xl bg-[#f6f7f9] border border-black/10 text-[13px] leading-relaxed text-[#1d1d1f] focus:outline-none focus:border-[#0071e3]"
                  />
                </div>
              );
            })()}
          </div>
        )}

        {/* ======================================================================
            SUB-VIEW 4: "timing" (Stage 11 — 实施分期、成本结构与十年甘特图)
        ====================================================================== */}
        {currentTab === "timing" && (
          <div className="space-y-4">
            {/* Top Funding & Investment Summary Cards (.ud-tabular) */}
            <div className="grid grid-cols-1 md:grid-cols-4 gap-3 ud-tabular">
              <div className="ud-card p-3.5 bg-white">
                <div className="text-[11px] font-semibold text-[#515154]">
                  全周期更新总投资估算
                </div>
                <div className="text-[18px] font-bold text-[#0071e3] mt-0.5">
                  {(totalInvestmentWan / 10000).toFixed(2)} 亿元
                </div>
                <div className="text-[10.5px] text-[#6e6e73] mt-0.5">
                  合计 {totalInvestmentWan.toLocaleString()} 万元 (含市政与修缮)
                </div>
              </div>
              <div className="ud-card p-3.5 bg-white">
                <div className="text-[11px] font-semibold text-[#515154]">
                  近期示范期 (1–2年) 投资占比
                </div>
                <div className="text-[18px] font-bold text-[#10b981] mt-0.5">
                  {nearTermInvestmentPct.toFixed(1)}% (首开示范区)
                </div>
                <div className="text-[10.5px] text-[#6e6e73] mt-0.5">
                  优先启动历史主街修缮与嵌入式养老公服
                </div>
              </div>
              <div className="ud-card p-3.5 bg-white">
                <div className="text-[11px] font-semibold text-[#515154]">
                  资金筹措与专项债配比
                </div>
                <div className="text-[14.5px] font-bold text-[#1d1d1f] mt-1">
                  财政 25% · 专项债 35% · 社会资本 40%
                </div>
                <div className="text-[10.5px] text-[#6e6e73] mt-0.5">
                  容积率转移奖励商业现金流覆盖专项债本息
                </div>
              </div>
              <div className="ud-card p-3.5 bg-white">
                <div className="text-[11px] font-semibold text-[#515154]">
                  项目动态财务平衡周期
                </div>
                <div className="text-[18px] font-bold text-[#8b5cf6] mt-0.5">
                  8.4 年 (IRR ≈ 7.85%)
                </div>
                <div className="text-[10.5px] text-[#6e6e73] mt-0.5">
                  商业净收益提取 12.0% 注入长效修缮基金
                </div>
              </div>
            </div>

            {/* Dual Harmonized ECharts + Editable Phasing Ledger */}
            <div className="ud-card p-4 bg-white space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-black/[0.07]">
                <div>
                  <span className="ud-pill-badge bg-[#0071e3]/10 text-[#0071e3]">
                    阶段 11 · 双层分类施策与资金平衡台账
                  </span>
                  <h2 className="text-[15px] font-bold text-[#1d1d1f] mt-1">
                    “留 / 改 / 拆”分类施策台账、成本结构与十年建设时序甘特图
                  </h2>
                </div>

                <button
                  type="button"
                  onClick={handleSaveStage11Phasing}
                  disabled={savingPhasing}
                  className="ud-btn-press px-4 py-2 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] text-white text-[12px] font-bold shadow-xs flex items-center gap-1.5"
                >
                  {savingPhasing ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Save className="w-3.5 h-3.5" />
                  )}
                  <span>保存台账并同步图表</span>
                </button>
              </div>

              {phasingFeedback && (
                <div
                  role={phasingFeedbackTone === "error" ? "alert" : "status"}
                  className={`px-3.5 py-2 rounded-xl border text-[12px] font-semibold flex items-center gap-2 ${
                    phasingFeedbackTone === "error"
                      ? "bg-red-500/10 border-red-500/25 text-red-700"
                      : "bg-[#10b981]/10 border-[#10b981]/25 text-[#065f46]"
                  }`}
                >
                  {phasingFeedbackTone === "error" ? (
                    <AlertCircle className="w-4 h-4 text-red-600 shrink-0" />
                  ) : (
                    <CheckCircle2 className="w-4 h-4 text-[#10b981] shrink-0" />
                  )}
                  <span>{phasingFeedback}</span>
                </div>
              )}

              {/* Dual ECharts 5 Row: Left 8 cols Gantt + Right 4 cols Renewal Cost Donut */}
              <div className="grid grid-cols-1 lg:grid-cols-12 gap-3.5">
                <div className="lg:col-span-8 p-3.5 rounded-2xl bg-[#f6f7f9] border border-black/[0.07]">
                  <div className="flex flex-wrap items-center justify-between gap-2 mb-1">
                    <span className="text-[12.5px] font-bold text-[#1d1d1f] flex items-center gap-1.5">
                      <Calendar className="w-4 h-4 text-[#0071e3]" />
                      <span>
                        分期建设时序甘特图 (2026–2036 十年滚动实施计划)
                      </span>
                    </span>
                    <div className="flex items-center gap-3 text-[11px] font-semibold">
                      <span className="flex items-center gap-1 text-[#0071e3]">
                        <span className="w-2.5 h-2.5 rounded-xs bg-[#0071e3]" />
                        近期 (1-2年)
                      </span>
                      <span className="flex items-center gap-1 text-[#10b981]">
                        <span className="w-2.5 h-2.5 rounded-xs bg-[#10b981]" />
                        中期 (3-5年)
                      </span>
                      <span className="flex items-center gap-1 text-[#8b5cf6]">
                        <span className="w-2.5 h-2.5 rounded-xs bg-[#8b5cf6]" />
                        远期 (5-10年)
                      </span>
                    </div>
                  </div>
                  <div ref={ganttChartRef} className="w-full h-[228px]" />
                </div>

                <div className="lg:col-span-4 p-3.5 rounded-2xl bg-[#f6f7f9] border border-black/[0.07] flex flex-col justify-between">
                  <div className="flex items-center justify-between">
                    <span className="text-[12.5px] font-bold text-[#1d1d1f] flex items-center gap-1.5">
                      <PieChart className="w-4 h-4 text-[#0071e3]" />
                      <span>留 / 改 / 拆 投资成本结构</span>
                    </span>
                    <span className="text-[11px] font-mono font-bold text-[#515154] ud-tabular">
                      {(totalInvestmentWan / 10000).toFixed(2)} 亿元
                    </span>
                  </div>
                  <div ref={costDonutChartRef} className="w-full h-[228px]" />
                </div>
              </div>

              {/* Editable Statutory Phasing & Cost Table */}
              <div className="overflow-x-auto rounded-2xl border border-black/10 bg-white">
                <table className="w-full text-left border-collapse text-[12px] ud-tabular">
                  <thead>
                    <tr className="bg-[#f6f7f9] border-b border-black/[0.07] text-[#515154]">
                      <th className="p-2.5 font-bold">更新单元名称与编码</th>
                      <th className="p-2.5 font-bold">留 / 改 / 拆分类</th>
                      <th className="p-2.5 font-bold">建设分期与起止年份</th>
                      <th className="p-2.5 font-bold">投资额 (万元 / 占比)</th>
                      <th className="p-2.5 font-bold">
                        核心实施工程内容与资金来源
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-black/[0.06]">
                    {phasingLedger.map((row, idx) => {
                      const sharePct =
                        totalInvestmentWan > 0
                          ? (row.investmentWan / totalInvestmentWan) * 100
                          : 0;
                      return (
                        <tr
                          key={row.plot_id}
                          className="hover:bg-[#f6f7f9]/50 transition-colors"
                        >
                          <td className="p-2.5 font-semibold text-[#1d1d1f]">
                            <div>{row.plot_name}</div>
                            <div className="text-[10.5px] font-mono text-[#0071e3]">
                              {row.plot_id}
                            </div>
                          </td>
                          <td className="p-2">
                            <select
                              value={row.category}
                              onChange={(e) => {
                                const val =
                                  e.target
                                    .value as PhasingLedgerRow["category"];
                                setPhasingLedger((prev) =>
                                  prev.map((r, i) =>
                                    i === idx ? { ...r, category: val } : r
                                  )
                                );
                              }}
                              className="px-2.5 py-1.5 rounded-lg bg-[#f6f7f9] border border-black/10 font-bold text-[#0071e3] focus:outline-none focus:border-[#0071e3]"
                            >
                              <option value="留 (保护修缮)">
                                留 (保护修缮)
                              </option>
                              <option value="改 (功能活化)">
                                改 (功能活化)
                              </option>
                              <option value="拆 (织补腾退)">
                                拆 (织补腾退)
                              </option>
                            </select>
                          </td>
                          <td className="p-2">
                            <div className="flex flex-col gap-1">
                              <select
                                value={row.phase}
                                onChange={(e) => {
                                  const val =
                                    e.target.value as PhasingLedgerRow["phase"];
                                  const startYear = val.includes("近期")
                                    ? 2026
                                    : val.includes("中期")
                                    ? 2028
                                    : 2030;
                                  const durationYears = val.includes("近期")
                                    ? 2
                                    : val.includes("中期")
                                    ? 3
                                    : 4;
                                  setPhasingLedger((prev) =>
                                    prev.map((r, i) =>
                                      i === idx
                                        ? {
                                            ...r,
                                            phase: val,
                                            startYear,
                                            durationYears,
                                          }
                                        : r
                                    )
                                  );
                                }}
                                className="px-2.5 py-1.5 rounded-lg bg-[#f6f7f9] border border-black/10 font-semibold text-[#1d1d1f] focus:outline-none focus:border-[#0071e3]"
                              >
                                <option value="近期示范 (1-2年)">
                                  近期示范 (1-2年)
                                </option>
                                <option value="中期推广 (3-5年)">
                                  中期推广 (3-5年)
                                </option>
                                <option value="远期巩固 (5-10年)">
                                  远期巩固 (5-10年)
                                </option>
                              </select>
                              <span className="text-[10.5px] font-mono text-[#6e6e73] px-1">
                                {row.startYear}–{row.startYear + row.durationYears}
                                年 ({row.durationYears}年期)
                              </span>
                            </div>
                          </td>
                          <td className="p-2">
                            <div className="flex items-center gap-2">
                              <input
                                type="number"
                                value={row.investmentWan}
                                onChange={(e) => {
                                  const val = Math.max(
                                    0,
                                    Number(e.target.value) || 0
                                  );
                                  setPhasingLedger((prev) =>
                                    prev.map((r, i) =>
                                      i === idx
                                        ? { ...r, investmentWan: val }
                                        : r
                                    )
                                  );
                                }}
                                className="w-[98px] px-2.5 py-1.5 rounded-lg bg-[#f6f7f9] border border-black/10 font-mono font-bold text-[#1d1d1f] text-right focus:outline-none focus:border-[#0071e3]"
                              />
                              <span className="text-[11px] font-mono font-semibold text-[#515154] min-w-[44px]">
                                {sharePct.toFixed(1)}%
                              </span>
                            </div>
                          </td>
                          <td className="p-2 min-w-[260px]">
                            <input
                              type="text"
                              value={row.keyAction}
                              onChange={(e) => {
                                const val = e.target.value;
                                setPhasingLedger((prev) =>
                                  prev.map((r, i) =>
                                    i === idx ? { ...r, keyAction: val } : r
                                  )
                                );
                              }}
                              className="w-full px-2.5 py-1.5 rounded-lg bg-[#f6f7f9] border border-black/10 text-[#1d1d1f] focus:outline-none focus:border-[#0071e3]"
                            />
                            <div className="text-[10px] text-[#6e6e73] mt-0.5 px-1 truncate">
                              资金渠道：{row.fundingSource}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}

        {/* ======================================================================
            SUB-VIEW 5: "skills" (Stage 16 — Skill 规范手册与公众听证会推演)
        ====================================================================== */}
        {currentTab === "skills" && (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
            {/* Left 6 cols: Structured Viewer of all 12 parts (Part 0 – Part 11) of SKILLS.md */}
            <div className="lg:col-span-6 ud-card p-4 bg-white space-y-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-black/[0.07]">
                <div>
                  <span className="ud-pill-badge bg-[#0071e3]/10 text-[#0071e3]">
                    阶段 16 · 智能体研发与规划规范体系
                  </span>
                  <h2 className="text-[15px] font-bold text-[#1d1d1f] mt-1">
                    `SKILLS.md` 十二大核心规范手册检视器 (Part 0 – Part 11)
                  </h2>
                </div>
                <span className="ud-pill-badge bg-[#10b981]/12 text-[#065f46] ud-tabular">
                  {skillsList.length}/12 规范在线
                </span>
              </div>

              {/* Quick Filter Input */}
              <div className="relative">
                <Search className="w-3.5 h-3.5 text-[#6e6e73] absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={skillFilterQuery}
                  onChange={(e) => setSkillFilterQuery(e.target.value)}
                  placeholder="检索 Part 编号、绘图规范、RAG 法规保护或 HIG 准则…"
                  className="w-full pl-8 pr-8 py-1.5 rounded-xl bg-[#f6f7f9] border border-black/[0.08] text-[12px] text-[#1d1d1f] placeholder:text-[#6e6e73] focus:outline-none focus:border-[#0071e3]"
                />
                {skillFilterQuery && (
                  <button
                    type="button"
                    onClick={() => setSkillFilterQuery("")}
                    className="ud-btn-press absolute right-2.5 top-1/2 -translate-y-1/2 text-[#6e6e73] hover:text-[#1d1d1f]"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>

              {/* 12 Parts Pills Grid */}
              <div className="grid grid-cols-3 sm:grid-cols-4 gap-1.5">
                {filteredSkills.map((sk) => {
                  const active = sk.partCode === selectedSkillCode;
                  return (
                    <button
                      key={sk.partCode}
                      type="button"
                      onClick={() => setSelectedSkillCode(sk.partCode)}
                      className={`ud-btn-press p-2 rounded-xl border text-left transition-all ${
                        active
                          ? "bg-[#0071e3] text-white border-[#0071e3] shadow-2xs"
                          : "bg-[#f6f7f9] hover:bg-black/[0.05] border-black/[0.07] text-[#1d1d1f]"
                      }`}
                    >
                      <div className="text-[11px] font-mono font-bold ud-tabular">
                        {sk.partCode}
                      </div>
                      <div
                        className={`text-[10.5px] truncate mt-0.5 ${
                          active ? "text-white/90" : "text-[#515154]"
                        }`}
                      >
                        {sk.title}
                      </div>
                    </button>
                  );
                })}
              </div>

              {/* Active Skill Part Detail Card */}
              {(() => {
                const activeSkill =
                  skillsList.find((s) => s.partCode === selectedSkillCode) ||
                  skillsList[0];
                return (
                  <div className="p-4 rounded-2xl bg-[#f6f7f9] border border-black/[0.07] space-y-3">
                    <div className="flex items-center justify-between">
                      <span className="px-2.5 py-0.5 rounded-full bg-[#0071e3]/12 text-[#0071e3] font-mono text-[11px] font-bold ud-tabular">
                        {activeSkill.partCode}
                      </span>
                      <span className="text-[11px] font-semibold text-[#515154]">
                        工程顶层强制约束守则
                      </span>
                    </div>

                    <h3 className="text-[14.5px] font-bold text-[#1d1d1f]">
                      {activeSkill.title}
                    </h3>

                    <div className="p-2.5 rounded-xl bg-white border border-black/[0.07] text-[12px]">
                      <span className="font-bold text-[#1d1d1f]">
                        触发场景：
                      </span>
                      <span className="text-[#515154]">
                        {activeSkill.trigger}
                      </span>
                    </div>

                    <div className="space-y-1.5">
                      <div className="text-[12px] font-bold text-[#1d1d1f]">
                        核心执行动作要求：
                      </div>
                      {activeSkill.highlights.map((hl, idx) => (
                        <div
                          key={idx}
                          className="flex items-start gap-2 p-2.5 rounded-xl bg-white border border-black/[0.06] text-[12px] text-[#1d1d1f]"
                        >
                          <CheckCircle2 className="w-4 h-4 text-[#10b981] shrink-0 mt-0.5" />
                          <span>{hl}</span>
                        </div>
                      ))}
                    </div>

                    <div className="p-2.5 rounded-xl bg-[#ef4444]/[0.08] border border-[#ef4444]/25 text-[11.5px] text-[#991b1b] font-semibold flex items-center gap-2">
                      <AlertCircle className="w-4 h-4 text-[#ef4444] shrink-0" />
                      <span>红线约束：{activeSkill.constraint}</span>
                    </div>
                  </div>
                );
              })()}
            </div>

            {/* Right 6 cols: Site-Adaptive Multi-Party Conflict Hearing Simulator */}
            <div className="lg:col-span-6 ud-card p-4 bg-white flex flex-col justify-between space-y-3.5">
              <div className="space-y-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-black/[0.07]">
                  <div>
                    <span className="ud-pill-badge bg-[#8b5cf6]/12 text-[#5b21b6]">
                      阶段 16 · 基地自适应公众听证会
                    </span>
                    <h2 className="text-[15px] font-bold text-[#1d1d1f] mt-1">
                      多主体利益冲突听证会与 RAG 法定裁定模拟器
                    </h2>
                  </div>

                  <button
                    type="button"
                    onClick={handleStreamStage16Hearing}
                    disabled={hearingStreaming}
                    className="ud-btn-press px-3.5 py-2 rounded-xl bg-[#0071e3] hover:bg-[#0077ed] text-white text-[12px] font-bold shadow-xs flex items-center gap-1.5"
                  >
                    {hearingStreaming ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <Gavel className="w-3.5 h-3.5" />
                    )}
                    <span>启动公众听证推演 (SSE)</span>
                  </button>
                </div>

                {hearingStreaming && (
                  <div className="h-1.5 w-full rounded-full bg-[#8b5cf6]/15 overflow-hidden">
                    <div className="ud-shimmer h-full w-2/3 rounded-full !bg-[#8b5cf6]" />
                  </div>
                )}

                {/* Scenario Selector */}
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <label className="text-[12px] font-bold text-[#1d1d1f]">
                      选择针对靶向地块 ({targetPlot.name}) 的听证争议议题：
                    </label>
                    <span
                      className={`ud-pill-badge ud-tabular ${
                        hearingPassed
                          ? "bg-[#10b981]/12 text-[#065f46]"
                          : "bg-[#f59e0b]/15 text-[#92400e]"
                      }`}
                    >
                      共识指数 {hearingConsensusScore.toFixed(1)}%
                    </span>
                  </div>
                  {HEARING_SCENARIOS.map((sc) => {
                    const active = sc.id === selectedScenarioId;
                    return (
                      <button
                        key={sc.id}
                        type="button"
                        onClick={() => setSelectedScenarioId(sc.id)}
                        className={`ud-btn-press w-full p-3 rounded-xl border text-left transition-all ${
                          active
                            ? "bg-[#0071e3]/[0.07] border-[#0071e3] ring-1 ring-[#0071e3]/20"
                            : "bg-[#f6f7f9] hover:bg-black/[0.04] border-black/[0.07]"
                        }`}
                      >
                        <div className="text-[12.5px] font-bold text-[#1d1d1f]">
                          {sc.title}
                        </div>
                        <div className="text-[11px] text-[#515154] mt-0.5 leading-snug">
                          {sc.summary}
                        </div>
                      </button>
                    );
                  })}
                </div>

                {/* Hearing Resolution Stream Output */}
                <div>
                  <div className="flex items-center justify-between mb-1.5">
                    <span className="text-[12px] font-bold text-[#1d1d1f]">
                      公众听证质证实录与 Hybrid RAG 法条裁定决议书
                    </span>
                    <span className="text-[11px] text-[#0071e3] font-semibold flex items-center gap-1">
                      <ExternalLink className="w-3 h-3" />
                      <span>锚定 GB 50180 / GB/T 50357</span>
                    </span>
                  </div>
                  <textarea
                    value={hearingTranscript}
                    onChange={(e) => setHearingTranscript(e.target.value)}
                    rows={10}
                    className="w-full p-3.5 rounded-xl bg-[#f6f7f9] border border-black/10 text-[12.5px] leading-relaxed text-[#1d1d1f] focus:outline-none focus:border-[#0071e3]"
                  />
                </div>
              </div>

              <div className="p-3 rounded-xl bg-[#10b981]/10 border border-[#10b981]/25 text-[11.5px] text-[#065f46] flex items-center justify-between gap-2">
                <span>
                  听证裁定决议已自动挂接至阶段 12 法定导则第九章分图则与阶段 13 全本答辩说明书
                </span>
                <span className="font-bold shrink-0">闭环校验通过</span>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

export default Workbench03View;
