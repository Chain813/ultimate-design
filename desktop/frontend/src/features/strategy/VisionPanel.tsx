import { ChevronDown, ChevronUp, Compass, Sparkles } from "lucide-react";
import { AppleButton } from "../../components/ui/AppleButton";
import { STAGE06_SECTION_META, type useStrategyStudio } from "./useStrategyStudio";

type Props = Pick<
  ReturnType<typeof useStrategyStudio>,
  | "activeStage06Key"
  | "handleGenerateStage06Section"
  | "setActiveStage06Key"
  | "setStage06Collapsed"
  | "setStage06Sections"
  | "stage06Collapsed"
  | "stage06Sections"
  | "stage06Feedback"
  | "stage06Streaming"
  | "targetPlot"
>;

export function VisionPanel({
  activeStage06Key,
  handleGenerateStage06Section,
  setActiveStage06Key,
  setStage06Collapsed,
  setStage06Sections,
  stage06Collapsed,
  stage06Sections,
  stage06Feedback,
  stage06Streaming,
  targetPlot,
}: Props) {
  const activeMeta =
    STAGE06_SECTION_META.find((m) => m.key === activeStage06Key) ??
    STAGE06_SECTION_META[0];
  const currentText = stage06Sections[activeStage06Key] || "";

  return (
    <section className="apple-surface-group space-y-4 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--sep-hairline)] pb-3.5">
        <div>
          <h2 className="text-[16px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
            更新愿景与案例对标
          </h2>
          <p className="mt-0.5 text-[12.5px] text-[var(--label-secondary)]">
            选择左侧任一主题，自动生成或直接修订「{targetPlot.name}」的更新定位
          </p>
        </div>
        <AppleButton
          variant="plain"
          size="sm"
          onClick={() => setStage06Collapsed((v) => !v)}
        >
          <span>{stage06Collapsed ? "展开" : "收起"}</span>
          {stage06Collapsed ? <ChevronDown size={14} /> : <ChevronUp size={14} />}
        </AppleButton>
      </div>

      {!stage06Collapsed && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          {/* Quiet Master List */}
          <div className="space-y-1.5 lg:col-span-5" role="listbox" aria-label="愿景主题">
            {STAGE06_SECTION_META.map((meta) => {
              const isSelected = activeStage06Key === meta.key;
              return (
                <button
                  key={meta.key}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  onClick={() => setActiveStage06Key(meta.key)}
                  className={`flex w-full items-start justify-between gap-2 rounded-[10px] border px-3 py-2.5 text-left transition-colors ${
                    isSelected
                      ? "border-[var(--accent)] bg-[var(--accent-tint)]"
                      : "border-[var(--sep-hairline)] bg-[var(--surface-canvas)] hover:bg-[var(--surface-paper)]"
                  }`}
                >
                  <div className="min-w-0 flex-1">
                    <div
                      className={`text-[13px] font-semibold ${
                        isSelected ? "text-[var(--accent)]" : "text-[var(--label-primary)]"
                      }`}
                    >
                      {meta.title}
                    </div>
                    <p className="mt-0.5 truncate text-[11.5px] text-[var(--label-secondary)]">
                      {meta.promptHint}
                    </p>
                  </div>
                  <span className="apple-badge-neutral shrink-0">{meta.badge}</span>
                </button>
              );
            })}
          </div>

          {/* Focused Detail Editor with Single Primary Action */}
          <div className="apple-inset-group flex flex-col space-y-3 p-4 lg:col-span-7">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Compass size={15} className="text-[var(--accent)]" />
                <span className="text-[13.5px] font-semibold text-[var(--label-primary)]">
                  {activeMeta.title}
                </span>
                <span className="ud-tabular text-[11px] text-[var(--label-tertiary)]">
                  {currentText.length} 字
                </span>
              </div>
              <AppleButton
                variant="prominent"
                size="sm"
                loading={stage06Streaming}
                onClick={() => handleGenerateStage06Section(activeStage06Key)}
              >
                <Sparkles size={12} />
                <span>{stage06Streaming ? "正在生成…" : "生成本节定位"}</span>
              </AppleButton>
            </div>

            {stage06Feedback && (
              <p role="status" className="text-[12px] text-[var(--label-secondary)]">{stage06Feedback}</p>
            )}
            <textarea
              aria-label={activeMeta.title}
              value={currentText}
              onChange={(e) =>
                setStage06Sections((prev) => ({
                  ...prev,
                  [activeStage06Key]: e.target.value,
                }))
              }
              rows={9}
              className="apple-field w-full flex-1 p-3 text-[13px] leading-[1.7]"
            />
          </div>
        </div>
      )}
    </section>
  );
}
