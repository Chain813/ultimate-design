import { useEffect,useMemo,useState } from "react";
import { openDatavPopout } from "../../services/apiClient";
import { STUDIOS } from "../../store/studioRegistry";
import { STAGE_MATRIX,useStudioStore } from "../../store/useStudioStore";
import { SheetModal } from "../ui/SheetModal";

interface Command {
  id: string;
  label: string;
  keywords?: string;
  run: () => void;
}

function matches(query: string, candidate: string): boolean {
  let index = 0;
  for (const letter of candidate) {
    if (letter === query[index]) index++;
    if (index === query.length) return true;
  }
  return false;
}

export function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const {
    activeProjectId, fusedPlots, selectedPlotId, navigateToStudio, navigateToStage,
    setSelectedPlotId, lockTargetPlot, startTour, setGuideOpen, openIntro, requestOpenHarness,
  } = useStudioStore();
  useEffect(() => { if (open) { setQuery(""); setIndex(0); } }, [open]);
  const commands = useMemo(() => {
    const actions: Command[] = [
      { id: "harness-orchestrator", label: "打开规划智能体编排工作站", keywords: "harness orchestrator agent pipeline workflow 规划工作站 编排总控 智能体 流水线", run: () => requestOpenHarness("orchestrator") },
      { id: "harness-modeling", label: "打开三维建模与 CAD/SU/Blender 工作台", keywords: "modeling 3d scene ir cad dxf sketchup blender cityjson raytrace 三维建模 场景模型 联动 光追", run: () => requestOpenHarness("modeling", "scene") },
      { id: "harness-cad-import", label: "导入并校核 CAD DXF 图纸", keywords: "cad dxf import audit layer polyline autocad 导入 校核 图纸", run: () => requestOpenHarness("modeling", "cad") },
      { id: "harness-sketchup-export", label: "导出 SketchUp 建模包 (.dae + .rb)", keywords: "sketchup dae rb rbz obj ruby export 草图大师 导出 建模包", run: () => requestOpenHarness("modeling", "sketchup") },
      { id: "harness-figure-gallery", label: "打开过程图库并导出分析配图 (PNG/SVG)", keywords: "figures gallery png svg export folder ppt 过程图库 配图 导出 文件夹 图片", run: () => requestOpenHarness("delivery", "figures") },
      { id: "harness-control-unit-sheet", label: "编制分地块控规法定图则卡", keywords: "cartography control unit sheet statutory parcel redline setback dxf svg 控规 法定图则 分地块 图则卡 退线 出入口", run: () => requestOpenHarness("delivery", "cartography") },
      { id: "harness-street-section", label: "编制参数化街道横断面 (U-Section)", keywords: "cartography street section u-section cjj37 elevation skyline diagram 街道横断面 断面 街景立面 天际线 空间结构图 零漂移", run: () => requestOpenHarness("delivery", "cartography") },
      { id: "harness-report-docx", label: "生成完整城市设计文本 (.docx)", keywords: "report docx word 27 完整文本 报告 说明书 汇报 零矛盾", run: () => requestOpenHarness("delivery", "reporting") },
      { id: "harness-deck-pptx", label: "生成方案概要提纲 (.pptx)（可选）", keywords: "pptx ppt deck slides presentation 概要 提纲 幻灯片 可选", run: () => requestOpenHarness("delivery", "reporting") },
      { id: "harness-video-mp4", label: "合成方案漫游汇报视频 (.mp4)（可选）", keywords: "video mp4 flythrough 漫游 视频 汇报 动画 轨道 可选", run: () => requestOpenHarness("delivery", "reporting") },
      { id: "harness-sunlight-fire", label: "运行日照与消防规范校核", keywords: "sunlight daylight fire gb50180 gb50016 日照 阴影 消防 间距 车道 专业求解", run: () => requestOpenHarness("solvers", "sunlight_fire") },
      { id: "harness-three-lines", label: "运行三区三线与用地合规校验", keywords: "three lines farmland ecological redline udb landuse 三区三线 永农 生态红线 城镇开发边界 用地兼容", run: () => requestOpenHarness("solvers", "three_lines") },
      { id: "harness-rural-village", label: "打开乡村与村庄规划", keywords: "rural village homestead farmland 乡村 村庄规划 宅基地 占补平衡 集聚提升 特色保护", run: () => requestOpenHarness("solvers", "rural_village") },
      { id: "harness-cost-ledger", label: "查看 AI 推演费用与追踪台账", keywords: "ledger cost token cny trace audit 费用 台账 追踪 耗时 账单", run: () => requestOpenHarness("orchestrator", "ledger") },
      { id: "aigc-chat", label: "打开 Nano Banana 画室", keywords: "nano banana omni aigc image video render gemini urbandraw 生图 视频 效果图 渲染", run: () => navigateToStudio("nano-banana") },
      { id: "tour", label: "开始分步教程", keywords: "guide tour onboarding help 教程 新手 引导", run: () => startTour(0) },
      { id: "guide", label: "打开使用说明与快捷键", keywords: "help manual docs f1 说明 帮助 快捷键", run: () => setGuideOpen(true) },
      { id: "intro", label: "重播开场引导", keywords: "intro replay portal 开场 片头", run: () => openIntro() },
      { id: "dxf", label: "导出 CAD 图纸 (DXF)", keywords: "autocad cad 工程 13", run: () => navigateToStage("13") },
      { id: "lock", label: "锁定目标地块", run: () => {
        if (selectedPlotId) void lockTargetPlot(selectedPlotId);
        navigateToStudio("diagnosis", "targeting");
      } },
      { id: "datav", label: "打开演示大屏", run: () => void openDatavPopout(activeProjectId) },
      { id: "new-project", label: "新建项目库", keywords: "new create project db 建库 新建 工程 城市", run: () => window.dispatchEvent(new CustomEvent("ud:open-new-project")) },
      { id: "project", label: "切换项目", run: () => navigateToStudio("overview", "projects") },
    ];
    const studios: Command[] = STUDIOS.map((studio, i) => ({ id: studio.id, label: studio.title,
      keywords: String(i + 1).padStart(2, "0"), run: () => navigateToStudio(studio.id) }));
    const stages: Command[] = STAGE_MATRIX.map((stage) => ({ id: stage.code, label: stage.code + "  " + stage.name,
      keywords: stage.description + " " + stage.phase, run: () => stage.code === "14"
        ? void openDatavPopout(activeProjectId) : navigateToStage(stage.code) }));
    const plots: Command[] = fusedPlots.map((plot) => ({ id: "plot:" + plot.plot_id,
      label: plot.name || String(plot.plot_id), keywords: String(plot.plot_id), run: () => {
        setSelectedPlotId(String(plot.plot_id));
        navigateToStudio("diagnosis", "targeting");
      } }));
    return [...studios, ...actions, ...stages, ...plots];
  }, [activeProjectId, fusedPlots, selectedPlotId, navigateToStage, navigateToStudio, setSelectedPlotId, lockTargetPlot, startTour, setGuideOpen, openIntro, requestOpenHarness]);
  const results = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return commands.slice(0, 10);
    const paths = commands.filter((entry) => matches(q, (entry.label + " " + (entry.keywords ?? "")).toLowerCase()));
    return paths.sort((first, second) =>
      Number(second.id === q || second.label.toLowerCase().includes(q)) -
      Number(first.id === q || first.label.toLowerCase().includes(q))).slice(0, 12);
  }, [commands, query]);
  const run = (item?: Command) => {
    if (!item) return;
    onClose();
    item.run();
  };
  return <SheetModal open={open} title="命令面板" onClose={onClose} className="apple-glass-regular">
    <input autoFocus value={query} aria-label="搜索工作室、地块或命令" data-ud-command-input="true"
      placeholder="搜索工作室、地块或命令…" className="apple-field w-full"
      onChange={(event) => { setQuery(event.target.value); setIndex(0); }}
      onKeyDown={(event) => {
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          event.preventDefault();
          if (results.length) setIndex((index + (event.key === "ArrowDown" ? 1 : -1) + results.length) % results.length);
        } else if (event.key === "Enter") {
          event.preventDefault();
          run(results[index]);
        }
      }} />
    <ul className="mt-3 max-h-80 overflow-auto">
      {results.map((item, i) => <li key={item.id}><button type="button" onPointerMove={() => setIndex(i)} onClick={() => run(item)}
        className={`mb-px w-full rounded-md px-3 py-2 text-left text-sm ${index === i ? "bg-[var(--accent-tint)]" : ""}`}>{item.label}</button></li>)}
      {results.length === 0 && <li className="p-3 text-sm text-[var(--label-secondary)]">没有匹配项</li>}
    </ul>
  </SheetModal>;
}
