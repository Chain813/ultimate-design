import { useEffect, useRef, useState } from "react";
import {
  ArrowRight,
  BookOpen,
  Compass,
  Cpu,
  Keyboard,
  MousePointerClick,
  PenTool,
  Play,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { useStudioStore } from "../../store/useStudioStore";
import { executeUiAction } from "../../utils/uiActionBus";
import { AppleButton } from "../ui";
import { SegmentedControl } from "../ui/SegmentedControl";
import { KEYBOARD_SHORTCUTS, STUDIO_MANUAL_ITEMS } from "./tourSteps";

type GuideTab = "workflow" | "shortcuts" | "offline";

const GUIDE_TABS: readonly { id: GuideTab; label: string }[] = [
  { id: "workflow", label: "设计流程" },
  { id: "shortcuts", label: "快捷键与手势" },
  { id: "offline", label: "离线与模型" },
];

export function GuideHubSheet() {
  const guideOpen = useStudioStore((s) => s.guideOpen);
  const setGuideOpen = useStudioStore((s) => s.setGuideOpen);
  const startTour = useStudioStore((s) => s.startTour);
  const setSettingsOpen = useStudioStore((s) => s.setSettingsOpen);
  const navigateToStudio = useStudioStore((s) => s.navigateToStudio);

  const [tab, setTab] = useState<GuideTab>("workflow");
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!guideOpen) return;
    const raf = window.requestAnimationFrame(() => panelRef.current?.focus());
    return () => window.cancelAnimationFrame(raf);
  }, [guideOpen]);

  if (!guideOpen) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="使用说明与快速上手"
      data-testid="guide-hub-modal"
      data-ud-view-modal="true"
      onClick={() => setGuideOpen(false)}
      className="ud-modal-backdrop fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4"
    >
      <div
        ref={panelRef}
        tabIndex={-1}
        onClick={(event) => event.stopPropagation()}
        className="ud-modal-panel flex max-h-[86vh] w-full max-w-[660px] flex-col overflow-hidden rounded-[var(--radius-sheet)] bg-[var(--surface-paper)] outline-none"
      >
        {/* Header */}
        <div className="flex shrink-0 items-center justify-between border-b border-black/[0.07] bg-white px-6 pb-4 pt-5">
          <div className="flex items-center gap-3">
            <div className="grid size-9 place-items-center rounded-xl bg-[#0071E3]/[0.09] text-[#0071E3]">
              <Compass size={19} />
            </div>
            <div>
              <h2 className="text-[16px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
                使用说明
              </h2>
              <p className="text-[12px] text-[var(--label-secondary)]">
                随时启动分步教程，或查看六大工作室、AI 方案推演与快捷键。
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <kbd className="hidden rounded-md border border-black/[0.08] bg-[#F5F7FA] px-1.5 py-0.5 font-mono text-[10.5px] text-[#6E6E73] sm:inline-block">
              F1 / Esc
            </kbd>
            <button
              type="button"
              aria-label="关闭使用说明"
              onClick={() => setGuideOpen(false)}
              className="grid size-8 place-items-center rounded-lg text-[#6E6E73] transition-colors hover:bg-black/[0.06] hover:text-[#1D1D1F]"
            >
              <X size={18} />
            </button>
          </div>
        </div>

        {/* Scrollable Content */}
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-5">
          {/* Interactive Tour Hero Banner */}
          <div className="apple-inset-group flex flex-wrap items-center justify-between gap-4 p-4">
            <div className="min-w-[220px] flex-1">
              <div className="text-[14px] font-semibold text-[var(--label-primary)]">
                1 分钟实机分步教程
              </div>
              <p className="mt-1 text-[12.5px] leading-[1.6] text-[var(--label-secondary)]">
                逐步高亮演示导航栏、绘制/导入研究红线、三维画布、AI 规划助手与交付导出。
              </p>
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              <AppleButton
                variant="bordered"
                onClick={() => {
                  setGuideOpen(false);
                  executeUiAction({ kind: "open_redline_drawer", label: "在地图上绘制红线" });
                }}
              >
                <PenTool size={13} />
                <span>去画红线</span>
              </AppleButton>
              <AppleButton
                variant="bordered"
                onClick={() => {
                  setGuideOpen(false);
                  executeUiAction({ kind: "open_data_guide", label: "规划数据获取指南" });
                }}
              >
                <BookOpen size={13} />
                <span>数据获取指南</span>
              </AppleButton>
              <AppleButton
                variant="prominent"
                data-testid="guide-start-tour-btn"
                onClick={() => startTour(0)}
              >
                <Play size={13} fill="currentColor" />
                <span>开始教程</span>
              </AppleButton>
            </div>
          </div>

          <SegmentedControl
            label="使用说明分页"
            options={GUIDE_TABS}
            value={tab}
            onChange={setTab}
          />

          {tab === "workflow" && (
            <ol className="divide-y divide-black/[0.06] rounded-2xl border border-black/[0.07] bg-white">
              {STUDIO_MANUAL_ITEMS.map((item) => (
                <li
                  key={item.id}
                  className="flex items-start justify-between gap-4 px-4 py-3.5 transition-colors hover:bg-[#F7F9FC]"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="ud-intro-mono rounded-md bg-[#0071E3]/[0.08] px-1.5 py-0.5 text-[11px] font-semibold text-[#0071E3]">
                        {item.step}
                      </span>
                      <span className="text-[14px] font-semibold text-[#1D1D1F]">
                        {item.name}
                      </span>
                    </div>
                    <p className="mt-1.5 text-[12.5px] leading-[1.6] text-[#48484A]">
                      {item.role}
                    </p>
                    <p className="mt-1 text-[11.5px] text-[#6E6E73]">
                      主要产出：{item.outputs}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setGuideOpen(false);
                      navigateToStudio(item.id);
                    }}
                    className="mt-0.5 inline-flex shrink-0 items-center gap-1 rounded-full border border-black/[0.08] bg-white px-3 py-1.5 text-[12px] font-medium text-[#1D1D1F] transition-colors hover:border-[#0071E3]/40 hover:text-[#0071E3]"
                  >
                    <span>前往</span>
                    <ArrowRight size={12} />
                  </button>
                </li>
              ))}
            </ol>
          )}

          {tab === "shortcuts" && (
            <div className="space-y-4">
              <div className="rounded-2xl border border-black/[0.07] bg-white p-4">
                <div className="flex items-center gap-2 text-[13px] font-semibold text-[#1D1D1F]">
                  <MousePointerClick size={15} className="text-[#0071E3]" />
                  <span>三维空间画布手势</span>
                </div>
                <div className="mt-3 grid grid-cols-2 gap-2.5 text-[12.5px] text-[#48484A]">
                  <div className="rounded-xl bg-[#F5F7FA] px-3 py-2">
                    <strong className="font-semibold text-[#1D1D1F]">左键拖拽</strong> · 平移城市视野
                  </div>
                  <div className="rounded-xl bg-[#F5F7FA] px-3 py-2">
                    <strong className="font-semibold text-[#1D1D1F]">右键拖拽</strong> · 旋转方位与俯仰倾角
                  </div>
                  <div className="rounded-xl bg-[#F5F7FA] px-3 py-2">
                    <strong className="font-semibold text-[#1D1D1F]">鼠标滚轮</strong> · 无级缩放细节与全局
                  </div>
                  <div className="rounded-xl bg-[#F5F7FA] px-3 py-2">
                    <strong className="font-semibold text-[#1D1D1F]">单击地块</strong> · 选中并在右侧查看指标
                  </div>
                </div>
              </div>

              <div className="rounded-2xl border border-black/[0.07] bg-white p-4">
                <div className="flex items-center gap-2 text-[13px] font-semibold text-[#1D1D1F]">
                  <Keyboard size={15} className="text-[#0071E3]" />
                  <span>常用键盘快捷键</span>
                </div>
                <dl className="mt-3 divide-y divide-black/[0.05]">
                  {KEYBOARD_SHORTCUTS.map((entry) => (
                    <div
                      key={entry.keys}
                      className="flex items-center justify-between gap-4 py-2 text-[12.5px]"
                    >
                      <dt className="text-[#48484A]">{entry.desc}</dt>
                      <dd className="shrink-0">
                        <kbd className="rounded-md border border-black/[0.10] bg-[#F5F7FA] px-2 py-0.5 font-mono text-[11px] font-medium text-[#1D1D1F]">
                          {entry.keys}
                        </kbd>
                      </dd>
                    </div>
                  ))}
                </dl>
              </div>
            </div>
          )}

          {tab === "offline" && (
            <div className="space-y-3">
              <div className="apple-surface-group flex items-start gap-3 p-4">
                <span
                  className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-[10px]"
                  style={{
                    background: "var(--status-ok-tint)",
                    color: "var(--status-ok)",
                  }}
                >
                  <ShieldCheck size={16} />
                </span>
                <div>
                  <div className="text-[13.5px] font-semibold text-[var(--label-primary)]">
                    无需联网即可运行核心空间计算
                  </div>
                  <p className="mt-1 text-[12.5px] leading-[1.6] text-[var(--label-secondary)]">
                    三维底图、路网句法、地块评分、体块测算、日照/消防/三区三线校核、CAD/SketchUp/Blender 模型导出，以及本地版 Word 完整设计说明书全部无需联网即可完成；需要 AI 规划助手、文字润色或高清效果图时，在「设置」中登录 UrbanDraw 账号或填写个人 API Key 即可开启。
                  </p>
                </div>
              </div>

              <div className="apple-surface-group flex items-start gap-3 p-4">
                <span className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-[10px] bg-[var(--accent-tint)] text-[var(--accent)]">
                  <Sparkles size={16} />
                </span>
                <div className="flex-1">
                  <div className="text-[13.5px] font-semibold text-[var(--label-primary)]">
                    按需开启大模型与零显卡 AI 生图
                  </div>
                  <p className="mt-1 text-[12.5px] leading-[1.6] text-[var(--label-secondary)]">
                    AI 规划助手与文本润色支持登录 UrbanDraw 账号一键使用（内置 Gemini / DeepSeek），也支持填写个人 API Key 或自定义兼容接口；「05 地段生形」与画室支持云端高清生图，也支持本机 SD WebUI。
                  </p>
                  <button
                    type="button"
                    onClick={() => {
                      setGuideOpen(false);
                      setSettingsOpen(true);
                    }}
                    className="mt-2.5 inline-flex items-center gap-1 text-[12.5px] font-medium text-[var(--accent)] hover:underline"
                  >
                    <span>打开模型与生图设置</span>
                    <ArrowRight size={13} />
                  </button>
                </div>
              </div>

              <div className="apple-surface-group flex items-start gap-3 p-4">
                <span className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-[10px] bg-[var(--surface-secondary)] text-[var(--label-secondary)]">
                  <Cpu size={16} />
                </span>
                <div>
                  <div className="text-[13.5px] font-semibold text-[var(--label-primary)]">
                    本机隐私隔离与轻量化热更新
                  </div>
                  <p className="mt-1 text-[12.5px] leading-[1.6] text-[var(--label-secondary)]">
                    你的原始现状底图始终只读保护，所有 AI 方案草稿都单独存放，随时可撤销回退，不会覆盖原始数据；项目文件与个人密钥均保存在本机，重要写入和付费功能都会先弹出确认，涉密项目可全程离线使用核心分析与导出功能。
                  </p>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
