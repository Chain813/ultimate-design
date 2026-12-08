import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Check, Lightbulb, X } from "lucide-react";
import { useStudioStore } from "../../store/useStudioStore";
import {
  computeTourPopoverPosition,
  expandSpotlightRect,
  type RectBox,
} from "./tourGeometry";
import { INTERACTIVE_TOUR_STEPS } from "./tourSteps";

const DEFAULT_CARD_WIDTH = 368;
const DEFAULT_CARD_HEIGHT = 248;

function measureTarget(selector?: string): RectBox | null {
  if (!selector) return null;
  const el = document.querySelector<HTMLElement>(selector);
  if (!el) return null;
  const rect = el.getBoundingClientRect();
  if (rect.width < 4 || rect.height < 4) return null;
  return {
    left: rect.left,
    top: rect.top,
    width: rect.width,
    height: rect.height,
  };
}

export function InteractiveTourOverlay() {
  const tourActive = useStudioStore((s) => s.tourActive);
  const tourStepIndex = useStudioStore((s) => s.tourStepIndex);
  const introVisible = useStudioStore((s) => s.introVisible);
  const setTourStepIndex = useStudioStore((s) => s.setTourStepIndex);
  const finishTour = useStudioStore((s) => s.finishTour);
  const navigateToStudio = useStudioStore((s) => s.navigateToStudio);
  const setSidebarCollapsed = useStudioStore((s) => s.setSidebarCollapsed);
  const setInspectorOpen = useStudioStore((s) => s.setInspectorOpen);
  const setInspectorPaneMode = useStudioStore((s) => s.setInspectorPaneMode);

  const maskId = useId();
  const cardRef = useRef<HTMLDivElement>(null);
  const [geometry, setGeometry] = useState<{
    viewport: { width: number; height: number };
    targetRect: RectBox | null;
  }>(() => ({
    viewport: {
      width: typeof window !== "undefined" ? window.innerWidth : 1440,
      height: typeof window !== "undefined" ? window.innerHeight : 900,
    },
    targetRect: null,
  }));
  const [cardSize, setCardSize] = useState({ width: DEFAULT_CARD_WIDTH, height: DEFAULT_CARD_HEIGHT });
  const { viewport, targetRect } = geometry;

  const totalSteps = INTERACTIVE_TOUR_STEPS.length;
  const safeIndex = Math.max(0, Math.min(totalSteps - 1, tourStepIndex));
  const step = INTERACTIVE_TOUR_STEPS[safeIndex];
  const isFirst = safeIndex === 0;
  const isLast = safeIndex === totalSteps - 1;

  // Synchronize live workbench state + measure target atomically before browser paint
  useLayoutEffect(() => {
    if (!tourActive || introVisible) return;
    if (typeof step.sidebarCollapsed === "boolean") {
      setSidebarCollapsed(step.sidebarCollapsed);
    }
    if (typeof step.inspectorOpen === "boolean") {
      setInspectorOpen(step.inspectorOpen);
    }
    if (step.inspectorPaneMode) {
      setInspectorPaneMode(step.inspectorPaneMode);
    }
    if (step.studio) {
      navigateToStudio(step.studio, step.inspectorTab);
    }
  }, [
    tourActive,
    introVisible,
    step,
    navigateToStudio,
    setSidebarCollapsed,
    setInspectorOpen,
    setInspectorPaneMode,
  ]);

  // Continuously track target bounding box & viewport atomically across lazy mounts and resizes
  useLayoutEffect(() => {
    if (!tourActive || introVisible) return;
    let rafId = 0;
    let retryTimer = 0;
    let attempts = 0;
    let targetObserver: ResizeObserver | null = null;
    let observedEl: HTMLElement | null = null;

    const updateGeometry = () => {
      const nextViewport = { width: window.innerWidth, height: window.innerHeight };
      const el = step.targetSelector
        ? document.querySelector<HTMLElement>(step.targetSelector)
        : null;
      const measured = measureTarget(step.targetSelector);
      setGeometry({ viewport: nextViewport, targetRect: measured });

      if (el && el !== observedEl) {
        targetObserver?.disconnect();
        targetObserver = new ResizeObserver(() => {
          setGeometry({
            viewport: { width: window.innerWidth, height: window.innerHeight },
            targetRect: measureTarget(step.targetSelector),
          });
        });
        targetObserver.observe(el);
        observedEl = el;
      }

      if (!measured && step.targetSelector && attempts < 14) {
        attempts += 1;
        retryTimer = window.setTimeout(() => {
          rafId = requestAnimationFrame(updateGeometry);
        }, 50);
      }
    };

    // Measure immediately before paint, and once more after layout/lazy settle
    updateGeometry();
    rafId = requestAnimationFrame(updateGeometry);

    const rootObserver = new ResizeObserver(() => {
      rafId = requestAnimationFrame(updateGeometry);
    });
    rootObserver.observe(document.documentElement);

    const onViewportChange = () => {
      rafId = requestAnimationFrame(updateGeometry);
    };
    window.addEventListener("resize", onViewportChange);
    window.addEventListener("scroll", onViewportChange, true);
    return () => {
      cancelAnimationFrame(rafId);
      window.clearTimeout(retryTimer);
      targetObserver?.disconnect();
      rootObserver.disconnect();
      window.removeEventListener("resize", onViewportChange);
      window.removeEventListener("scroll", onViewportChange, true);
    };
  }, [tourActive, introVisible, step]);

  useLayoutEffect(() => {
    if (!tourActive || introVisible || !cardRef.current) return;
    const rect = cardRef.current.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      setCardSize((prev) =>
        Math.abs(prev.width - rect.width) > 2 || Math.abs(prev.height - rect.height) > 2
          ? { width: rect.width, height: rect.height }
          : prev,
      );
    }
  }, [tourActive, introVisible, safeIndex, viewport.width]);

  const handleNext = useCallback(() => {
    if (isLast) {
      finishTour(true);
    } else {
      setTourStepIndex(safeIndex + 1);
    }
  }, [isLast, safeIndex, finishTour, setTourStepIndex]);

  const handlePrev = useCallback(() => {
    if (!isFirst) {
      setTourStepIndex(safeIndex - 1);
    }
  }, [isFirst, safeIndex, setTourStepIndex]);

  useEffect(() => {
    if (!tourActive || introVisible) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        finishTour(true);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        handleNext();
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        handlePrev();
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [tourActive, introVisible, finishTour, handleNext, handlePrev]);

  if (!tourActive || introVisible) return null;

  const spotlight = targetRect ? expandSpotlightRect(targetRect, viewport, 6) : null;
  const effectiveCardWidth = Math.min(cardSize.width || DEFAULT_CARD_WIDTH, viewport.width - 32);
  const effectiveCardHeight = cardSize.height || DEFAULT_CARD_HEIGHT;
  const placement = computeTourPopoverPosition(
    spotlight,
    viewport,
    step.preferredSide,
    effectiveCardWidth,
    effectiveCardHeight,
  );

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`实机分步教程：第 ${safeIndex + 1} 步，共 ${totalSteps} 步`}
      data-testid="tour-overlay"
      className="fixed inset-0 z-[60] pointer-events-none"
    >
      {/* Frosted dim backdrop with true rounded cutout around the live highlighted UI control */}
      <svg
        aria-hidden="true"
        className="pointer-events-auto fixed inset-0 size-full"
        viewBox={`0 0 ${viewport.width} ${viewport.height}`}
        preserveAspectRatio="none"
      >
        <defs>
          <mask id={maskId}>
            <rect x="0" y="0" width={viewport.width} height={viewport.height} fill="white" />
            {spotlight && (
              <rect
                x={spotlight.left}
                y={spotlight.top}
                width={spotlight.width}
                height={spotlight.height}
                rx={16}
                ry={16}
                fill="black"
                style={{ transition: "all 180ms cubic-bezier(0.22, 1, 0.36, 1)" }}
              />
            )}
          </mask>
        </defs>
        <rect
          x="0"
          y="0"
          width={viewport.width}
          height={viewport.height}
          fill="rgba(15, 23, 42, 0.38)"
          mask={`url(#${maskId})`}
        />
      </svg>

      {/* Luminous Apple System Blue highlight ring gliding over the active DOM target */}
      {spotlight && (
        <div
          aria-hidden="true"
          data-testid="tour-spotlight"
          className="pointer-events-none fixed rounded-[16px] border-2 border-[#0071E3] shadow-[0_0_0_5px_rgba(0,113,227,0.18)]"
          style={{
            left: spotlight.left,
            top: spotlight.top,
            width: spotlight.width,
            height: spotlight.height,
            transition: "all 180ms cubic-bezier(0.22, 1, 0.36, 1)",
          }}
        />
      )}

      {/* Floating Liquid Glass Coachmark Card */}
      <div
        ref={cardRef}
        data-testid="tour-card"
        className="pointer-events-auto fixed w-[min(368px,calc(100vw-32px))] rounded-[20px] border border-white/85 bg-white/94 p-5 text-[#1D1D1F] shadow-[0_20px_50px_rgba(15,23,42,0.20),0_1px_2px_rgba(15,23,42,0.06)] backdrop-blur-xl"
        style={{
          left: placement.left,
          top: placement.top,
          transition: "left 180ms cubic-bezier(0.22, 1, 0.36, 1), top 180ms cubic-bezier(0.22, 1, 0.36, 1)",
        }}
      >
        <div className="flex items-center justify-between gap-2">
          <div
            data-testid="tour-step-badge"
            className="inline-flex items-center gap-1.5 rounded-full bg-[#0071E3]/[0.09] px-2.5 py-1 text-[11.5px] font-semibold text-[#0071E3]"
          >
            <span className="ud-tabular">
              {safeIndex + 1} / {totalSteps}
            </span>
            <span className="text-[#0071E3]/45">·</span>
            <span>{step.badge}</span>
          </div>
          <button
            type="button"
            data-testid="tour-close-btn"
            aria-label="退出实机教程"
            title="退出教程 (Esc)"
            onClick={() => finishTour(true)}
            className="grid size-7 place-items-center rounded-full text-[#6E6E73] transition-colors hover:bg-black/[0.06] hover:text-[#1D1D1F]"
          >
            <X size={15} />
          </button>
        </div>

        <h3 className="mt-3 text-[16px] font-semibold leading-snug tracking-[-0.015em] text-[#1D1D1F]">
          {step.title}
        </h3>
        <p className="mt-2 text-[13px] leading-[1.68] text-[#48484A]">
          {step.body}
        </p>

        {step.tip && (
          <div className="mt-3 flex items-start gap-2 rounded-xl bg-[#F5F7FA] px-3 py-2 text-[12px] leading-[1.55] text-[#515154]">
            <Lightbulb size={14} className="mt-0.5 shrink-0 text-[#0071E3]" />
            <span>{step.tip}</span>
          </div>
        )}

        {/* Clickable step progress dots */}
        <div className="mt-4 flex items-center gap-1.5" role="tablist" aria-label="教程步骤">
          {INTERACTIVE_TOUR_STEPS.map((item, idx) => {
            const active = idx === safeIndex;
            const passed = idx < safeIndex;
            return (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={active}
                aria-label={`跳到第 ${idx + 1} 步：${item.badge}`}
                onClick={() => setTourStepIndex(idx)}
                className={`h-1.5 rounded-full transition-all ${
                  active
                    ? "w-6 bg-[#0071E3]"
                    : passed
                      ? "w-2 bg-[#0071E3]/40 hover:bg-[#0071E3]/65"
                      : "w-2 bg-black/[0.14] hover:bg-black/[0.28]"
                }`}
              />
            );
          })}
        </div>

        {/* Footer actions */}
        <div className="mt-4 flex items-center justify-between gap-2 border-t border-black/[0.06] pt-3.5">
          <button
            type="button"
            onClick={() => finishTour(true)}
            className="rounded-lg px-2 py-1 text-[12.5px] font-medium text-[#6E6E73] transition-colors hover:bg-black/[0.05] hover:text-[#1D1D1F]"
          >
            跳过引导
          </button>

          <div className="flex items-center gap-2">
            {!isFirst && (
              <button
                type="button"
                data-testid="tour-prev-btn"
                onClick={handlePrev}
                className="inline-flex min-h-8 items-center gap-1 rounded-full border border-black/[0.10] bg-white px-3 text-[12.5px] font-medium text-[#1D1D1F] transition-colors hover:bg-black/[0.04]"
              >
                <ArrowLeft size={13} />
                <span>上一步</span>
              </button>
            )}
            <button
              type="button"
              data-testid="tour-next-btn"
              onClick={handleNext}
              className="inline-flex min-h-8 items-center gap-1.5 rounded-full bg-[#0071E3] px-4 text-[12.5px] font-medium text-white shadow-[0_4px_14px_rgba(0,113,227,0.28)] transition-all hover:bg-[#0077ED] active:scale-[0.98]"
            >
              <span>{isLast ? "完成，开始设计" : "下一步"}</span>
              {isLast ? <Check size={14} /> : <ArrowRight size={14} />}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
