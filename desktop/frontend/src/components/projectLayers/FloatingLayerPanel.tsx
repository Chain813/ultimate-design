import { useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent,
  type ReactNode, type RefObject, type SyntheticEvent } from "react";
import { Grip, GripHorizontal, RotateCcw, X } from "lucide-react";
import type { MapViewportPadding } from "../SpatialMap3D";

type Box = { x: number; y: number; w: number; h: number };
type Pane = "stage" | "compact" | "map";
type Action = "move" | "resize";
type Props = {
  pane: Pane;
  padding?: MapViewportPadding;
  opener: RefObject<HTMLButtonElement | null>;
  onClose: () => void;
  children: ReactNode;
};
type Drag = {
  id: number; kind: Action; handle: HTMLButtonElement; box: Box;
  x: number; y: number; sx: number; sy: number; next?: Box;
};
const stop = (e: SyntheticEvent) => e.stopPropagation();
const blockDrop = (e: SyntheticEvent) => { e.preventDefault(); stop(e); };
const cap = (v: number, max: number, min = 0) => Math.min(max, Math.max(min, Math.round(v)));

// All units are CSS pixels in the local map, not the screen, backing canvas or device pixels.
function available(w: number, h: number, top: number, padding?: MapViewportPadding): Box {
  const left = padding?.left ? padding.left + 20 : 8;
  const right = padding?.right ? padding.right + 20 : 8;
  const bottom = (padding?.bottom ?? 46) + 8;
  const width = cap(w - left - right, Math.max(0, w - 16), 248);
  const height = cap(h - top - bottom, Math.max(0, h - 16), 144);
  return { x: cap(left, w - width - 8, 8), y: cap(top, h - height - 8, 8), w: width, h: height };
}

function fit(box: Box, area: Box): Box {
  const w = cap(box.w, Math.min(540, area.w), 248);
  const h = cap(box.h, Math.min(720, area.h), 186);
  return { x: cap(box.x, area.w - w), y: cap(box.y, area.h - h), w, h };
}

function adjust(box: Box, area: Box, kind: Action, dx: number, dy: number): Box {
  return kind === "move" ? fit({...box, x:box.x + dx, y:box.y + dy}, area)
    : fit({...box, w:Math.min(area.w - box.x, box.w + dx), h:Math.min(area.h - box.y, box.h + dy)}, area);
}

function read(key: string): Box | null {
  try {
    const b = JSON.parse(localStorage.getItem(key) || "null");
    if (b && [b.x,b.y,b.w,b.h].every(n => Number.isFinite(n) && n >= 0 && n < 100000)
        && b.w > 0 && b.h > 0) return { x:b.x, y:b.y, w:b.w, h:b.h };
  } catch { /* Storage may be disabled on a school computer. */ }
  return null;
}

const icon = "grid size-7 shrink-0 place-items-center rounded-md hover:bg-black/5 focus-visible:outline-2 focus-visible:outline-blue-600";

export function FloatingLayerPanel({ pane, padding, opener, onClose, children }: Props) {
  const key = "ud.map.layer-panel.v1." + pane;
  const initial: Box = { x:0, y:0, w:pane === "compact" ? 286 : 308, h:pane === "compact" ? 300 : 374 };
  const host = useRef<HTMLDivElement>(null);
  const handle = useRef<HTMLButtonElement>(null);
  const drag = useRef<Drag | null>(null);
  const [size, setSize] = useState({w:0,h:0,top:0});
  const [saved, setSaved] = useState(() => read(key));
  const [draft, setDraft] = useState<Box | null>(null);
  const area = available(size.w, size.h, pane === "stage" ? (padding?.top ?? 64) + 10 : size.top, padding);
  // With both sidebars open on a scaled desktop, leave room to see the map below the list.
  const small = area.w < 420 && (!saved || saved.w > area.w || saved.h > area.h);
  const preferred = small ? { ...initial, w:268, h:Math.min(initial.h, area.h * 0.58) } : saved ?? initial;
  const box = fit(draft ?? preferred, area);
  const measured = area.w > 0 && area.h > 0;

  function commit(value?: Box) {
    setSaved(value ?? null);
    try {
      if (value) localStorage.setItem(key, JSON.stringify(value));
      else localStorage.removeItem(key);
    } catch { /* The in-memory position is still usable. */ }
  }

  function end(save: boolean, pointer?: number) {
    const old = drag.current;
    if (!old || (pointer !== undefined && pointer !== old.id)) return;
    drag.current = null;
    if (old.handle.hasPointerCapture(old.id)) old.handle.releasePointerCapture(old.id);
    if (save && old.next) commit(old.next);
    setDraft(null);
  }

  useLayoutEffect(() => {
    const el = host.current;
    if (!el) return;
    const measure = () => {
      const bounds = el.getBoundingClientRect();
      const edge = opener.current?.getBoundingClientRect().bottom ?? bounds.top;
      const top = Math.max(64, Math.ceil((edge - bounds.top) * el.clientHeight / (bounds.height || 1)) + 14);
      setSize({ w:el.clientWidth, h:el.clientHeight, top });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    if (opener.current) observer.observe(opener.current);
    return () => { observer.disconnect(); drag.current = null; };
  }, [opener]);

  // Responsive clamping is temporary. A small display must not overwrite a larger desktop layout.
  useLayoutEffect(() => { end(false); }, [area.w, area.h, area.x, area.y]);
  useLayoutEffect(() => { if (measured) handle.current?.focus({preventScroll:true}); }, [measured]);

  function controls(kind: Action) {
    return {
      onPointerDown(e: PointerEvent<HTMLButtonElement>) {
        const el = host.current;
        if (!el || !e.isPrimary || e.button !== 0 || drag.current) return;
        const rect = el.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        e.preventDefault();
        e.currentTarget.focus({ preventScroll:true });
        e.currentTarget.setPointerCapture(e.pointerId);
        drag.current = { id:e.pointerId, kind, handle:e.currentTarget, box, x:e.clientX, y:e.clientY,
          sx:el.clientWidth / rect.width, sy:el.clientHeight / rect.height };
      },
      onPointerMove(e: PointerEvent<HTMLButtonElement>) {
        const d = drag.current;
        if (!d || e.pointerId !== d.id || d.kind !== kind) return;
        d.next = adjust(d.box, area, kind, (e.clientX-d.x)*d.sx, (e.clientY-d.y)*d.sy);
        setDraft(d.next);
      },
      onPointerUp: (e: PointerEvent) => end(true, e.pointerId),
      onPointerCancel: (e: PointerEvent) => end(false, e.pointerId),
      onLostPointerCapture: (e: PointerEvent) => end(false, e.pointerId),
      onKeyDown(e: KeyboardEvent) {
        const step = e.shiftKey ? 40 : 10;
        const dx = e.key === "ArrowLeft" ? -step : e.key === "ArrowRight" ? step : 0;
        const dy = e.key === "ArrowUp" ? -step : e.key === "ArrowDown" ? step : 0;
        if (drag.current || !(dx || dy)) return;
        e.preventDefault();
        commit(adjust(box, area, kind, dx, dy));
      },
    };
  }

  function close() {
    end(false);
    onClose();
    opener.current?.focus({preventScroll:true});
  }

  return <div ref={host} className="pointer-events-none absolute inset-0 z-[25]">
    <section role="region" aria-label="浮动图层面板"
      className="apple-glass-regular pointer-events-auto absolute flex flex-col overflow-hidden rounded-2xl border border-black/10 text-[#1d1d1f] shadow-lg"
      style={{ left:area.x+box.x, top:area.y+box.y, width:box.w, height:box.h, visibility:measured ? "visible" : "hidden" }}
      onPointerDown={stop} onPointerMove={stop} onPointerUp={stop} onPointerCancel={stop}
      onMouseDown={stop} onMouseMove={stop} onMouseUp={stop} onClick={stop} onDoubleClick={stop}
      onTouchStart={stop} onTouchMove={stop} onTouchEnd={stop} onWheel={stop}
      onDragOver={blockDrop} onDrop={blockDrop} onKeyDown={e => {
        e.stopPropagation();
        if (e.key === "Escape") { e.preventDefault(); if (drag.current) end(false); else close(); }
      }}>
      <div className="flex shrink-0 items-center gap-1 border-b border-black/5 p-1">
        <button ref={handle} type="button" aria-label="移动图层面板，可用方向键" title="拖动或按方向键移动，Shift 加速"
          className="flex h-7 min-w-0 flex-1 touch-none items-center gap-2 rounded-lg px-2 text-xs font-semibold cursor-grab active:cursor-grabbing focus-visible:outline-2 focus-visible:outline-blue-600"
          {...controls("move")}><Grip size={14} aria-hidden="true"/>图层</button>
        <button type="button" className={icon} aria-label="恢复面板位置和大小" title="恢复面板位置和大小"
          onClick={() => { end(false); commit(); }}><RotateCcw size={14} aria-hidden="true"/></button>
        <button type="button" className={icon} aria-label="收起图层面板" title="收起（Esc）" onClick={close}>
          <X size={16} aria-hidden="true"/></button>
      </div>
      <div className={"min-h-0 flex-1 overflow-auto overscroll-contain [scrollbar-width:thin] " +
          (box.h < 280 ? "[&_[data-layer-actions]]:static" : "scroll-pb-12")}>{children}</div>
      <button type="button" aria-label="调整图层面板大小，可用方向键" title="拖动或按方向键调整大小，Shift 加速"
        className="mr-1 flex h-5 w-8 shrink-0 touch-none cursor-nwse-resize items-center justify-center self-end rounded focus-visible:outline-2 focus-visible:outline-blue-600"
        {...controls("resize")}><GripHorizontal size={16} aria-hidden="true"/></button>
    </section>
  </div>;
}
