import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

export interface ResizableSplitterProps {
  /** "vertical" separates left/right columns; "horizontal" separates top/bottom panes. */
  orientation: "vertical" | "horizontal";
  label: string;
  testId: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  /** Sign multiplier for pointer delta (+1 for left-to-right growth, -1 for right-edge dock). */
  direction?: 1 | -1;
  onResize: (nextValue: number) => void;
  onResizeEnd?: (finalValue: number, startValue: number) => void;
  onReset?: () => void;
  className?: string;
}

export function ResizableSplitter({
  orientation,
  label,
  testId,
  value,
  min,
  max,
  step = 16,
  direction = 1,
  onResize,
  onResizeEnd,
  onReset,
  className = "",
}: ResizableSplitterProps) {
  const [dragging, setDragging] = useState(false);
  const draggingRef = useRef(false);
  const startAxisRef = useRef(0);
  const startValueRef = useRef(value);
  const latestValueRef = useRef(value);
  const rafRef = useRef(0);

  useEffect(() => {
    if (!dragging) {
      latestValueRef.current = value;
    }
  }, [value, dragging]);

  useEffect(() => {
    return () => {
      if (rafRef.current) cancelAnimationFrame(rafRef.current);
      if (typeof document !== "undefined") {
        delete document.body.dataset.udResizing;
      }
    };
  }, []);

  const handlePointerDown = useCallback(
    (event: PointerEvent<HTMLDivElement>) => {
      if (event.button !== 0) return;
      event.preventDefault();
      event.currentTarget.setPointerCapture(event.pointerId);
      startAxisRef.current = orientation === "vertical" ? event.clientX : event.clientY;
      startValueRef.current = value;
      latestValueRef.current = value;
      draggingRef.current = true;
      setDragging(true);
      if (typeof document !== "undefined") {
        document.body.dataset.udResizing = "1";
      }
    },
    [orientation, value],
  );

  const handlePointerMove = useCallback(
    (event: PointerEvent<HTMLDivElement>) => {
      if (!draggingRef.current) return;
      const currentAxis = orientation === "vertical" ? event.clientX : event.clientY;
      const delta = (currentAxis - startAxisRef.current) * direction;
      const nextValue = startValueRef.current + delta;
      latestValueRef.current = nextValue;
      if (rafRef.current) return;
      rafRef.current = window.requestAnimationFrame(() => {
        rafRef.current = 0;
        onResize(latestValueRef.current);
      });
    },
    [orientation, direction, onResize],
  );

  const finishDrag = useCallback(
    (event: PointerEvent<HTMLDivElement>) => {
      if (!draggingRef.current) return;
      draggingRef.current = false;
      if (rafRef.current) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = 0;
      }
      try {
        if (event.currentTarget.hasPointerCapture(event.pointerId)) {
          event.currentTarget.releasePointerCapture(event.pointerId);
        }
      } catch {
        // Ignore if pointer capture already ended.
      }
      setDragging(false);
      if (typeof document !== "undefined") {
        delete document.body.dataset.udResizing;
      }
      if (onResizeEnd) {
        onResizeEnd(latestValueRef.current, startValueRef.current);
      } else {
        onResize(latestValueRef.current);
      }
    },
    [onResize, onResizeEnd],
  );

  const handleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLDivElement>) => {
      const multiplier = event.shiftKey ? 2 : 1;
      const delta = step * multiplier;
      let next: number | null = null;

      if (orientation === "vertical") {
        if (event.key === "ArrowLeft") next = value - delta * direction;
        else if (event.key === "ArrowRight") next = value + delta * direction;
      } else {
        if (event.key === "ArrowUp") next = value - delta * direction;
        else if (event.key === "ArrowDown") next = value + delta * direction;
      }

      if (event.key === "Home") next = min;
      else if (event.key === "End") next = max;
      else if (event.key === "Enter" && onReset) {
        event.preventDefault();
        onReset();
        return;
      }

      if (next !== null) {
        event.preventDefault();
        const bounded = Math.min(max, Math.max(min, next));
        onResize(bounded);
        onResizeEnd?.(bounded, value);
      }
    },
    [orientation, step, value, direction, min, max, onResize, onResizeEnd, onReset],
  );

  const isVertical = orientation === "vertical";

  return (
    <div
      role="separator"
      tabIndex={0}
      data-testid={testId}
      data-dragging={dragging ? "true" : undefined}
      aria-label={label}
      aria-orientation={orientation}
      aria-valuenow={Math.round(value)}
      aria-valuemin={Math.round(min)}
      aria-valuemax={Math.round(max)}
      title={`${label}（拖拽调节，双击重置）`}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={finishDrag}
      onPointerCancel={finishDrag}
      onDoubleClick={onReset}
      onKeyDown={handleKeyDown}
      className={
        `group relative z-30 select-none touch-none focus-visible:outline-none ` +
        (isVertical ? "w-2 -mx-1 cursor-col-resize" : "h-2 -my-1 cursor-row-resize") +
        (className ? ` ${className}` : "")
      }
    >
      <span
        aria-hidden="true"
        className={
          `pointer-events-none absolute transition-colors duration-150 ` +
          (isVertical ? "inset-y-0 left-1/2 w-[1px] -translate-x-1/2" : "inset-x-0 top-1/2 h-[1px] -translate-y-1/2") +
          (dragging
            ? " bg-[var(--accent)]"
            : " bg-[var(--sep-hairline)] group-hover:bg-[var(--accent)] group-focus-visible:bg-[var(--accent)]")
        }
      />
    </div>
  );
}
