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
    id: "inspector",
    badge: "检视与助手",
    title: "右侧检查器与 AI 规划助手",
    body: "右侧检查器随当前任务显示工具和参数。右侧的「AI 助手」可单独打开，收起时保留当前工程的对话。",
    tip: "按 Ctrl + I 收放右侧面板，按 Ctrl + / 打开 AI 助手。",
    targetSelector: "[data-tour='inspector-panel']",
    preferredSide: "left",
    studio: "diagnosis",
    inspectorTab: "targeting",
    sidebarCollapsed: false,
    inspectorOpen: true,
    inspectorPaneMode: "inspector",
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
    role: "计算路网句法可达性与活力分布、按权重评分锁定更新地块，并可在三维画布启动「方案推演」规划智能体工作站。",
    outputs: "路网热力图、地块排序、定量诊断与体块基线",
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
    role: "在三维沙盘中调整用地配比与容积率平衡，编排四大专项，并可在「方案推演」中调用日照/消防/三区三线求解与 CAD/SketchUp/Blender 三维建模联动。",
    outputs: "用地平衡方案、专项文本、法定合规回执与三维建模交付包",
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
    role: "排定留改拆实施时序，编写法定导则与听证材料，并在规划工作站输出 CGCS2000 矢量、27 节零矛盾完整文本与 8 页设计院汇报 PPT（可选漫游视频）。",
    outputs: "A3 图册、CGCS2000 DXF/GPKG、完整文本 (.docx) 与汇报 PPT (.pptx)",
  },
];

export const KEYBOARD_SHORTCUTS: ReadonlyArray<{ keys: string; desc: string }> = [
  { keys: "Ctrl + K", desc: "打开命令面板（搜索工作室、智能体编排、三维建模、完整文本/PPT 或操作）" },
  { keys: "Ctrl + 0 ~ 6", desc: "在项目概览与六个工作室之间切换" },
  { keys: "Ctrl + 7", desc: "打开独立 Nano Banana 画室（静帧与视频）" },
  { keys: "Ctrl + \\", desc: "展开或收起左侧导航栏" },
  { keys: "Ctrl + I", desc: "展开或隐藏右侧检查器" },
  { keys: "Ctrl + /", desc: "打开或收起右侧 AI 规划助手（支持问答与自主智能体双模式）" },
  { keys: "Ctrl + Shift + D", desc: "打开独立演示大屏窗口" },
  { keys: "Ctrl + ,", desc: "打开模型、AI 生图与热更新设置" },
  { keys: "Ctrl + O", desc: "快速前往「01 基地建库 → 导入」" },
  { keys: "F1", desc: "打开或关闭使用说明" },
  { keys: "Esc", desc: "关闭当前弹窗或退出分步教程" },
];
