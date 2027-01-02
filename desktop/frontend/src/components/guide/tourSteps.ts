import type { InspectorTabId, StudioId } from "../../types/api";
import type { PopoverSide } from "./tourGeometry";

export interface TourStepSpec {
  id: string;
  badge: string;
  title: string;
  body: string;
  tip?: string;
  targetSelector?: string;
  preferredSide: PopoverSide;
  studio?: StudioId;
  inspectorTab?: InspectorTabId;
  inspectorOpen?: boolean;
  inspectorPaneMode?: "inspector" | "copilot";
  sidebarCollapsed?: boolean;
}

export const INTERACTIVE_TOUR_STEPS: readonly TourStepSpec[] = [
  {
    id: "welcome",
    badge: "认识工作台",
    title: "欢迎使用 UltimateDESIGN",
    body: "用 1 分钟熟悉从现状建库、空间诊断、方案推演到成果交付的完整设计流程。",
    tip: "按左右方向键切换步骤，按 Esc 退出引导。",
    targetSelector: "[data-tour='overview-hero']",
    preferredSide: "bottom",
    studio: "overview",
    inspectorTab: "projects",
    sidebarCollapsed: false,
    inspectorOpen: true,
    inspectorPaneMode: "inspector",
  },
  {
    id: "sidebar",
    badge: "设计顺序",
    title: "左侧按五类任务组织工作室",
    body: "从「项目概览」到「成果交付」，选中一类即可在下方切换具体任务。收起侧栏后仍可点选简写，Nano Banana 画室固定在底部。",
    tip: "Ctrl + 0 返回概览，Ctrl + 1~6 切换原工作室，Ctrl + 7 打开画室。",
    targetSelector: "[data-tour='sidebar-nav']",
    preferredSide: "right",
    studio: "overview",
    sidebarCollapsed: false,
    inspectorOpen: true,
    inspectorPaneMode: "inspector",
  },
  {
    id: "toolbar-project",
    badge: "项目切换",
    title: "随时切换或新建独立项目库",
    body: "点击顶部项目名称，再选「新建库」，可选用 16 城高校示范预设或创建空白项目。各项目独占独立数据库，支持导入 GeoJSON、Shapefile (.zip)、CSV 或在线抓取 OSM 底图。",
    tip: "按 Ctrl + \\ 可收起侧栏，为三维地图留出更大画幅。",
    targetSelector: "[data-tour='toolbar-project']",
    preferredSide: "bottom",
    studio: "overview",
    sidebarCollapsed: false,
    inspectorOpen: true,
  },
  {
    id: "redline-authoring",
    badge: "划定红线",
    title: "在地图底部直接绘制或导入研究红线",
    body: "进入「基地建库 → 导入图层」后，点击地图底部工具栏的「绘制红线」即可自动切换 2D 正俯视并落点画框；也可点击「导入红线」上传 SHP.zip、AutoCAD DXF、奥维 KML 或 GeoJSON。",
    tip: "随时按 Ctrl + K 搜索「绘制研究红线」或「规划数据获取指南」。",
    targetSelector: "[data-testid='map-stage-toolbar']",
    preferredSide: "top",
    studio: "site",
    inspectorTab: "intake",
    sidebarCollapsed: false,
    inspectorOpen: true,
    inspectorPaneMode: "inspector",
  },
  {
    id: "map-stage",
    badge: "三维地图",
    title: "常驻三维画布，切页保留当前视角",
    body: "在基地建库、空间诊断与空间规划之间切换时，中央三维地图持续保留视角。单击地图上的地块即可选中查看指标。",
    tip: "左键拖拽平移，右键拖拽旋转俯仰，滚轮缩放。",
    targetSelector: "[data-tour='studio-stage']",
    preferredSide: "bottom",
    studio: "diagnosis",
    inspectorTab: "syntax",
    sidebarCollapsed: false,
    inspectorOpen: true,
    inspectorPaneMode: "inspector",
  },
  {
    id: "ai-harness",
    badge: "AI 规划助手",
    title: "右侧 AI 规划助手带你从 0 到 1 串联全流程",
    body: "打开右侧「AI 助手」可随时提问规划法规，或让智能体自动定位城市、引导画红线、拉取周边路网与 3D 建筑、运行现状诊断与规范校核；缺失前置步骤时会直接弹出可点击的操作卡片。",
    tip: "按 Ctrl + / 随时唤起或收起 AI 规划助手，按 Ctrl + I 切换属性检查器。",
    targetSelector: "[data-tour='inspector-panel']",
    preferredSide: "left",
    studio: "diagnosis",
    inspectorTab: "targeting",
    sidebarCollapsed: false,
    inspectorOpen: true,
    inspectorPaneMode: "copilot",
  },
  {
    id: "delivery",
    badge: "成果导出",
    title: "直接导出图册、CAD 与导则文档",
    body: "在「导则与交付」中编排分期计划、编辑九章设计导则，并一键导出 A3 分析图、AutoCAD 2000 2.5D DXF 和 Word 说明书初稿。",
    tip: "空间计算与文件导出均可离线运行；正式报批成果请结合地方规范人工复核。",
    targetSelector: "[data-tour='studio-stage']",
    preferredSide: "left",
    studio: "delivery",
    inspectorTab: "atlas",
    sidebarCollapsed: false,
    inspectorOpen: true,
    inspectorPaneMode: "inspector",
  },
  {
    id: "utilities",
    badge: "快捷工具",
    title: "账户、帮助与版本概况",
    body: "顶部右侧可查看账户与版本，在「帮助」中打开使用说明、演示大屏或重播开场。左侧可搜索（Ctrl + K），左下角是画室和设置。",
    tip: "随时按 F1 打开使用说明与快捷键列表。",
    targetSelector: "[data-tour='toolbar-utilities']",
    preferredSide: "bottom",
    studio: "overview",
    inspectorTab: "projects",
    sidebarCollapsed: false,
    inspectorOpen: true,
    inspectorPaneMode: "inspector",
  },
];

export interface StudioGuideItem {
  id: StudioId;
  step: string;
  name: string;
  role: string;
  outputs: string;
}

export const STUDIO_MANUAL_ITEMS: readonly StudioGuideItem[] = [
  {
    id: "site",
    step: "01",
    name: "基地建库",
    role: "导入研究边界、建筑白模、OSM 路网及文档街景，完成坐标核验与入库。",
    outputs: "三维现状底板与资料档案",
  },
  {
    id: "diagnosis",
    step: "02",
    name: "空间诊断",
    role: "分析路网可达性与地块优先级，也可在地图上方点「方案推演」调用 AI 规划助手与日照/规范校核。",
    outputs: "路网热力图、地块排序、现状诊断与体块基线",
  },
  {
    id: "strategy",
    step: "03",
    name: "博弈共识",
    role: "梳理片区愿景，模拟政府、居民与开发商协商并整理落地策略矩阵。",
    outputs: "三方协商纪要与更新策略表",
  },
  {
    id: "masterplan",
    step: "04",
    name: "空间规划",
    role: "调整用地配比与容积率平衡、编排四大专项，并可在「方案推演」中做日照/消防/三区三线检查及 CAD/SketchUp/Blender 导出。",
    outputs: "用地平衡表、专项文本、规范核查与可编辑三维模型包",
  },
  {
    id: "studio",
    step: "05",
    name: "地段生形",
    role: "类网页对话框生图，支持 GIS 白模锚定、最多 4 张参考图与 Ctrl+V 粘贴，多轮精修并一键卷帘对比。",
    outputs: "1K/2K 建筑规划效果图与改造前后卷帘对比",
  },
  {
    id: "delivery",
    step: "06",
    name: "导则与交付",
    role: "编排分期计划与设计导则，一键导出带坐标的 CAD/GIS 图纸与数字自动核对的 Word 完整设计说明书。",
    outputs: "A3 图册、CAD/GIS 图纸与 Word 完整说明书",
  },
];

export const KEYBOARD_SHORTCUTS: ReadonlyArray<{ keys: string; desc: string }> = [
  { keys: "Ctrl + K", desc: "打开命令面板（快速搜索工作室、日照校核、三维导出或 Word 说明书生成）" },
  { keys: "Ctrl + 0 ~ 6", desc: "在项目概览与六个工作室之间切换" },
  { keys: "Ctrl + 7", desc: "打开独立 Nano Banana 画室（静帧与视频）" },
  { keys: "Ctrl + \\", desc: "展开或收起左侧导航栏" },
  { keys: "Ctrl + I", desc: "展开或隐藏右侧检查器" },
  { keys: "Ctrl + /", desc: "打开或收起右侧 AI 规划助手" },
  { keys: "Ctrl + Shift + D", desc: "打开独立演示大屏窗口" },
  { keys: "Ctrl + ,", desc: "打开模型、AI 生图与热更新设置" },
  { keys: "Ctrl + O", desc: "快速前往「01 基地建库 → 导入」" },
  { keys: "F1", desc: "打开或关闭使用说明" },
  { keys: "Esc", desc: "关闭当前弹窗或退出分步教程" },
];
