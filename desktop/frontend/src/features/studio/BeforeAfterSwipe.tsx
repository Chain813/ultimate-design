import { ArrowLeftRight } from "lucide-react";
import { SegmentedControl } from "../../components/ui";
import type { useVisualStudio } from "./useVisualStudio";

type Props = Pick<
  ReturnType<typeof useVisualStudio>,
  | "afterImageUrl"
  | "beforeAfterDeltas"
  | "beforeImageUrl"
  | "isDraggingSwipe"
  | "isDraggingSwipeRef"
  | "setAfterImageUrl"
  | "setBeforeImageUrl"
  | "setIsDraggingSwipe"
  | "setSwipePercent"
  | "swipeContainerRef"
  | "swipePercent"
  | "updateSwipeFromClientX"
>;

export function BeforeAfterSwipe({
  afterImageUrl,
  beforeAfterDeltas,
  beforeImageUrl,
  isDraggingSwipe,
  isDraggingSwipeRef,
  setAfterImageUrl,
  setBeforeImageUrl,
  setIsDraggingSwipe,
  setSwipePercent,
  swipeContainerRef,
  swipePercent,
  updateSwipeFromClientX,
}: Props) {
  const activePreset =
    swipePercent >= 70 ? "before" : swipePercent <= 30 ? "after" : "split";

  return (
    <section className="apple-surface-group space-y-4 p-4">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--separator)] pb-3">
        <div>
          <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-[var(--label-primary)]">
            改造前后对比
          </h2>
          <p className="mt-0.5 text-[12px] text-[var(--label-secondary)]">
            拖动分界线或按左右方向键，对比现状与更新方案。
          </p>
        </div>

        <div className="flex items-center gap-2">
          <SegmentedControl
            size="sm"
            ariaLabel="对比预设位置"
            value={activePreset}
            onChange={(val) =>
              setSwipePercent(val === "before" ? 85 : val === "after" ? 15 : 50)
            }
            options={[
              { value: "before", label: "现状" },
              { value: "split", label: "50:50" },
              { value: "after", label: "方案" },
            ]}
          />
          <span className="apple-badge-accent ud-tabular tabular-nums">
            {Math.round(swipePercent)}%
          </span>
        </div>
      </header>

      {/* Interactive Pointer-Capture & Keyboard Split-Curtain Viewport */}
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
            setSwipePercent((prev) => Math.max(2, Number((prev - step).toFixed(2))));
          } else if (e.key === "ArrowRight") {
            e.preventDefault();
            setSwipePercent((prev) => Math.min(98, Number((prev + step).toFixed(2))));
          } else if (e.key === "Home") {
            e.preventDefault();
            setSwipePercent(2);
          } else if (e.key === "End") {
            e.preventDefault();
            setSwipePercent(98);
          }
        }}
        className="group relative h-[320px] w-full cursor-ew-resize touch-none select-none overflow-hidden rounded-[12px] border border-[var(--separator-opaque)] bg-[var(--surface-secondary)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
      >
        {/* AFTER Layer */}
        <div className="pointer-events-none absolute inset-0 flex h-full w-full select-none flex-col justify-between bg-[#EEF5F0] p-3.5">
          {afterImageUrl ? (
            <img
              src={afterImageUrl}
              alt="改造后更新方案"
              draggable={false}
              onError={() => setAfterImageUrl("")}
              className="pointer-events-none absolute inset-0 h-full w-full select-none object-cover"
            />
          ) : (
            <svg
              viewBox="0 0 600 310"
              className="pointer-events-none absolute inset-0 h-full w-full select-none"
              preserveAspectRatio="none"
            >
              <rect width="600" height="310" fill="#F2F6F3" />
              <rect x="0" y="135" width="600" height="58" fill="#B7E4C7" opacity="0.6" />
              <circle cx="170" cy="164" r="36" fill="#74C69D" opacity="0.5" />
              <circle cx="420" cy="164" r="42" fill="#74C69D" opacity="0.5" />
              <path
                d="M 0 164 L 600 164"
                stroke="#248A3D"
                strokeWidth="8"
                strokeDasharray="10 6"
              />
              <rect x="45" y="38" width="110" height="78" rx="8" fill="#0071E3" opacity="0.82" />
              <rect x="185" y="42" width="135" height="74" rx="8" fill="#3B82F6" opacity="0.78" />
              <rect x="350" y="34" width="190" height="82" rx="8" fill="#248A3D" opacity="0.82" />
              <rect x="60" y="210" width="150" height="72" rx="8" fill="#0071E3" opacity="0.76" />
              <rect x="240" y="206" width="145" height="76" rx="8" fill="#475569" opacity="0.82" />
              <rect x="415" y="208" width="135" height="74" rx="8" fill="#B25000" opacity="0.78" />
              <text x="58" y="82" fill="#ffffff" fontSize="12" fontWeight="600">
                红砖合院活化与暖廊书吧
              </text>
              <text x="366" y="80" fill="#ffffff" fontSize="12" fontWeight="600">
                下沉雨水花园与林荫商业界面
              </text>
              <text x="252" y="248" fill="#ffffff" fontSize="11.5" fontWeight="600">
                社区养老驿站与全龄活动核
              </text>
            </svg>
          )}
          <div className="relative z-10 flex justify-end">
            <span className="rounded-full bg-black/68 px-2.5 py-1 text-[11px] font-medium text-white backdrop-blur-sm">
              改造后 · 更新方案
            </span>
          </div>
        </div>

        {/* BEFORE Layer */}
        <div
          className="pointer-events-none absolute inset-0 h-full w-full select-none bg-[#E5E7EB] p-3.5 will-change-[clip-path]"
          style={{
            clipPath: `inset(0 ${(100 - swipePercent).toFixed(2)}% 0 0)`,
          }}
        >
          {beforeImageUrl ? (
            <img
              src={beforeImageUrl}
              alt="改造前现状底图"
              draggable={false}
              onError={() => setBeforeImageUrl("")}
              className="pointer-events-none absolute inset-0 h-full w-full select-none object-cover"
            />
          ) : (
            <svg
              viewBox="0 0 600 310"
              className="pointer-events-none absolute inset-0 h-full w-full select-none"
              preserveAspectRatio="none"
            >
              <rect width="600" height="310" fill="#E5E7EB" />
              <rect x="0" y="142" width="600" height="44" fill="#9CA3AF" />
              <path
                d="M 0 164 L 600 164"
                stroke="#4B5563"
                strokeWidth="4"
                strokeDasharray="14 10"
              />
              <rect x="40" y="32" width="120" height="95" fill="#6B7280" />
              <rect x="175" y="35" width="150" height="92" fill="#64748B" />
              <rect x="345" y="30" width="200" height="96" fill="#475569" />
              <rect x="55" y="200" width="160" height="86" fill="#64748B" />
              <rect x="235" y="198" width="155" height="88" fill="#6B7280" />
              <rect x="410" y="202" width="140" height="82" fill="#475569" />
              <text x="55" y="84" fill="#ffffff" fontSize="12" fontWeight="600">
                现状围墙阻隔 · 院落采光局促
              </text>
              <text x="70" y="246" fill="#ffffff" fontSize="11.5" fontWeight="600">
                路侧占道停车 · 绿视率偏低
              </text>
            </svg>
          )}
          <div className="relative z-10 flex justify-start">
            <span className="rounded-full bg-black/68 px-2.5 py-1 text-[11px] font-medium text-white backdrop-blur-sm">
              改造前 · 现状底图
            </span>
          </div>
        </div>

        {/* Vertical Divider Handle */}
        <div
          className="pointer-events-none absolute inset-y-0 z-20 flex w-0.5 items-center justify-center bg-white shadow-[0_0_8px_rgba(0,0,0,0.3)]"
          style={{ left: `${swipePercent}%`, transform: "translateX(-50%)" }}
        >
          <div
            className={`flex h-9 w-9 items-center justify-center rounded-full bg-white text-[var(--accent)] shadow-[0_4px_12px_rgba(0,0,0,0.18)] ring-2 ring-[var(--accent)] transition-transform duration-150 ${
              isDraggingSwipe
                ? "scale-110 ring-4 ring-[var(--accent)]/25"
                : "group-hover:scale-105"
            }`}
          >
            <ArrowLeftRight className="h-4 w-4" />
          </div>
        </div>
      </div>

      {/* Range Slider */}
      <div className="flex items-center gap-3 px-0.5">
        <span className="text-[11px] font-medium text-[var(--label-secondary)]">现状</span>
        <input
          type="range"
          min={2}
          max={98}
          step={0.5}
          value={swipePercent}
          onChange={(e) => setSwipePercent(Number(e.target.value))}
          className="flex-1 cursor-pointer accent-[var(--accent)]"
        />
        <span className="text-[11px] font-medium text-[var(--label-primary)]">方案</span>
      </div>

      {/* Quantitative Delta Tiles */}
      <div className="grid grid-cols-2 gap-2.5 ud-tabular tabular-nums">
        {beforeAfterDeltas.map((item, idx) => (
          <div
            key={idx}
            className="apple-stat-tile flex items-center justify-between gap-2"
          >
            <div className="min-w-0">
              <div className="truncate text-[12px] font-medium text-[var(--label-primary)]">
                {item.label}
              </div>
              <div className="mt-0.5 truncate text-[11px] text-[var(--label-secondary)]">
                {item.before} →{" "}
                <span className="font-semibold text-[var(--label-primary)]">
                  {item.after}
                </span>
              </div>
            </div>
            <span
              className="shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold"
              style={{
                background: "var(--status-ok-tint)",
                color: "var(--status-ok)",
              }}
            >
              {item.delta}
            </span>
          </div>
        ))}
      </div>
    </section>
  );
}
