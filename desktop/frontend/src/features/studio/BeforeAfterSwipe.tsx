import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { useVisualStudio } from "./useVisualStudio";

type Props = Pick<ReturnType<typeof useVisualStudio>,
  "beforeImageUrl" | "afterImageUrl" | "beforeAfterDeltas" | "targetPlot" | "fusedPlots"> & {
    comparisonProject: string;
    plotLocked: boolean;
  };
type Size = { w: number; h: number };
type Side = "before" | "after";
type Picture = Size | "error" | null;
const fit = { zoom: 1, x: 0, y: 0 };
const clamp = (x: number, low: number, high: number) => Math.min(high, Math.max(low, x));
const button = "rounded-lg border border-[var(--separator)] px-3 py-1.5 text-xs hover:bg-[var(--surface-secondary)] aria-pressed:bg-[var(--accent-tint)] aria-pressed:text-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] disabled:opacity-45";

// Common normalized pan, limited separately to the overflow after contain-fitting.
// In curtain mode both layers have identical geometry; the clip stays on the stationary parent.
function room(box: Size, image: Picture, zoom: number) {
  if (!image || image === "error") return { x: 0, y: 0 };
  const scale = Math.min(box.w / image.w, box.h / image.h) * zoom;
  return { x: Math.max(0, (image.w * scale - box.w) / 2), y: Math.max(0, (image.h * scale - box.h) / 2) };
}

export function BeforeAfterSwipe({ beforeImageUrl, afterImageUrl, beforeAfterDeltas, comparisonProject, plotLocked, targetPlot, fusedPlots }: Props) {
  const hasPlot = !!String(targetPlot.plot_id ?? "").trim();
  const comparisonPlot = hasPlot
    ? (plotLocked ? "已锁定 " : "候选地块 ") + targetPlot.name + " #" + targetPlot.plot_id
    : "待选择地块";
  // Stage 10 currently keys image pairs by plot name, not plot ID.
  const ambiguous = fusedPlots.some(p => p.name === targetPlot.name && String(p.plot_id) !== String(targetPlot.plot_id));
  const useSaved = hasPlot && !ambiguous;
  const [local, setLocal] = useState({ before: "", after: "" });
  const [sizes, setSizes] = useState<Record<Side, Picture>>({ before: null, after: null });
  const [lens, setLens] = useState(fit);
  const [split, setSplit] = useState(50);
  const [confirmed, setConfirmed] = useState(false);
  const [box, setBox] = useState({ w: 0, h: 0 });
  const viewport = useRef<HTMLDivElement>(null);
  const pan = useRef<{ id: number; x: number; y: number; base: typeof fit; span: { x: number; y: number } } | null>(null);
  const sliding = useRef<number | null>(null);
  const before = local.before || (useSaved ? beforeImageUrl : "");
  const after = local.after || (useSaved ? afterImageUrl : "");
  const a = before ? sizes.before : null, b = after ? sizes.after : null;
  const loaded = a && a !== "error" && b && b !== "error";
  // Equal dimensions alone never prove spatial registration.
  const comparable = !!loaded && a.w * b.h === b.w * a.h;
  const swipe = comparable && confirmed;
  const pane = { w: box.w / (swipe ? 1 : 2), h: box.h };

  useLayoutEffect(() => {
    const el = viewport.current;
    if (!el) return;
    const measure = () => {
      const { width: w, height: h } = el.getBoundingClientRect();
      setBox({ w, h });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  useEffect(() => () => { if (local.before) URL.revokeObjectURL(local.before); }, [local.before]);
  useEffect(() => () => { if (local.after) URL.revokeObjectURL(local.after); }, [local.after]);

  function reset() {
    pan.current = null; sliding.current = null;
    setLens(fit); setSplit(50);
  }
  useEffect(() => { if (!before || !after) { setConfirmed(false); reset(); } }, [before, after]);
  const zoom = (step: number) => setLens(v => {
    const z = clamp(v.zoom + step, 1, 5);
    return z === 1 ? fit : { ...v, zoom: z };
  });
  function moveSlider(x: number) {
    const rect = viewport.current?.getBoundingClientRect();
    if (rect && rect.width) setSplit(clamp(Math.round((x - rect.left) * 100 / rect.width), 0, 100));
  }
  function layer(side: Side, src: string, label: string) {
    const size = sizes[side];
    const span = room(pane, size, lens.zoom);
    const transform = "translate(" + span.x * lens.x + "px, " + span.y * lens.y + "px) scale(" + lens.zoom + ")";
    return <div key={side} className="pointer-events-none absolute inset-y-0 overflow-hidden bg-[var(--surface-secondary)]"
      style={{
        left: swipe || side === "before" ? 0 : "50%", width: swipe ? "100%" : "50%",
        clipPath: swipe && side === "before" ? "inset(0 " + (100 - split) + "% 0 0)" : undefined,
      }}>
      {src && size !== "error" ?
        <img key={src} src={src} alt={label} draggable={false} className="size-full object-contain" style={{ transform }}
          onLoad={e => {
            const { naturalWidth: w, naturalHeight: h } = e.currentTarget;
            setSizes(prev => ({ ...prev, [side]: w && h ? { w, h } : "error" }));
          }}
          onError={() => { setSizes(prev => ({ ...prev, [side]: "error" })); setConfirmed(false); reset(); }} />
        : <div className="grid size-full place-items-center text-sm text-[var(--label-secondary)]">
          {size === "error" ? label + "加载失败" : "待提供" + label}
        </div>}
    </div>;
  }
  function localInput(side: Side, label: string) {
    const dims = side === "before" ? a : b;
    return <label className="inline-flex min-w-0 flex-wrap items-center gap-2 text-xs">
      <span>{label}{local[side] ? " · 本地临时" : ""}</span>
      {dims && dims !== "error" && <span className="ud-tabular">{dims.w} × {dims.h}</span>}
      <span className="cursor-pointer rounded-lg bg-[var(--surface-secondary)] px-2 py-1.5 text-[var(--accent)] focus-within:ring-2">
        本地选图
        <input type="file" className="sr-only" accept="image/png,image/jpeg,image/webp" aria-label={"本地选取" + label + "，仅临时查看"}
          onChange={e => {
            const file = e.currentTarget.files?.[0];
            e.currentTarget.value = "";
            if (!file) return;
            const url = URL.createObjectURL(file);
            setLocal(prev => ({ ...prev, [side]: url }));
            setSizes(prev => ({ ...prev, [side]: null }));
            setConfirmed(false); reset();
          }} />
      </span>
    </label>;
  }

  return (
    <section className="apple-surface-group space-y-3 p-4" aria-label="改造前后对比">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--separator)] pb-3">
        <div>
          <h2 className="text-[15px] font-semibold">改造前后对比</h2>
          <p className="text-xs text-[var(--label-secondary)]">{comparisonProject} · {comparisonPlot}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className={button} aria-pressed={!swipe} onClick={() => { setConfirmed(false); reset(); }}>并排</button>
          <button type="button" className={button} data-testid="compare-confirm" disabled={!comparable}
            aria-pressed={swipe} onClick={() => { if (comparable) setConfirmed(true); }}>
            {swipe ? "临时卷帘" : "确认同机位同范围，开启卷帘"}
          </button>
          <button type="button" className={button} data-testid="compare-half" disabled={!swipe} onClick={() => setSplit(50)}>50:50</button>
          <button type="button" className={button} aria-label="缩小两图" disabled={lens.zoom <= 1} onClick={() => zoom(-0.5)}>−</button>
          <output className="text-xs ud-tabular">{Math.round(lens.zoom * 100)}%</output>
          <button type="button" className={button} aria-label="放大两图" data-testid="compare-plus" disabled={lens.zoom >= 5} onClick={() => zoom(0.5)}>+</button>
          <button type="button" className={button} data-testid="compare-fit" onClick={reset}>全图</button>
        </div>
      </header>
      <p role="status" className="text-xs text-[var(--label-secondary)]">
        {swipe ? "未配准，仅供目测。聚焦分界线后按方向键微调，Home / End 查看单图。"
          : loaded && !comparable ? "未配准 · 画幅不同，已完整并排显示。"
            : "未配准 · 核对拍摄位置与范围后再用卷帘。"}
        放大后拖动或按方向键平移；按 0 恢复全图。
      </p>
      {ambiguous && <p role="alert">存在同名地块，已隐藏无法确认归属的工程图片。</p>}
      <div className="grid grid-cols-2 gap-2">{localInput("before", "现状图")}{localInput("after", "方案图")}</div>
      {(local.before || local.after) && <div className="flex items-center justify-between gap-2 text-xs">
        <span>本地图片仅临时查看，不上传、不改工程。</span>
        <button type="button" data-testid="compare-restore" className={button} onClick={() => {
          setSizes({ before: local.before ? null : a, after: local.after ? null : b });
          setLocal({ before: "", after: "" }); setConfirmed(false); reset();
        }}>恢复工程图</button>
      </div>}
      <div ref={viewport} role="group" tabIndex={0} data-testid="compare-viewport"
        aria-label="对比画布，方向键平移，加减键缩放，0 恢复全图"
        className="relative h-[clamp(240px,52vh,680px)] w-full touch-none select-none overflow-hidden rounded-xl focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
        style={{ cursor: lens.zoom > 1 ? "grab" : "default" }}
        onKeyDown={e => {
          if (e.target !== e.currentTarget) return;
          if (e.key === "+" || e.key === "=") zoom(0.5);
          else if (e.key === "-") zoom(-0.5);
          else if (e.key === "0") reset();
          else if (e.key.startsWith("Arrow") && lens.zoom > 1) {
            const dx = e.key === "ArrowLeft" ? 1 : e.key === "ArrowRight" ? -1 : 0;
            const dy = e.key === "ArrowUp" ? 1 : e.key === "ArrowDown" ? -1 : 0;
            setLens(v => ({ ...v, x: clamp(v.x + dx * 0.15, -1, 1), y: clamp(v.y + dy * 0.15, -1, 1) }));
          } else return;
          e.preventDefault();
        }}
        onPointerDown={e => {
          if (e.button !== 0 || lens.zoom <= 1 || pan.current || sliding.current !== null) return;
          e.currentTarget.focus({ preventScroll: true });
          e.currentTarget.setPointerCapture(e.pointerId);
          const right = !swipe && e.clientX - e.currentTarget.getBoundingClientRect().left > pane.w;
          pan.current = { id: e.pointerId, x: e.clientX, y: e.clientY, base: lens, span: room(pane, right ? b : a, lens.zoom) };
        }}
        onPointerMove={e => {
          const start = pan.current;
          if (!start || start.id !== e.pointerId) return;
          const { base, span } = start;
          setLens({
            ...base,
            x: span.x ? clamp(base.x + (e.clientX - start.x) / span.x, -1, 1) : 0,
            y: span.y ? clamp(base.y + (e.clientY - start.y) / span.y, -1, 1) : 0,
          });
        }}
        onPointerUp={e => { if (pan.current?.id === e.pointerId) pan.current = null; }}
        onLostPointerCapture={e => { if (pan.current?.id === e.pointerId) pan.current = null; }}
        onPointerCancel={e => { if (pan.current?.id === e.pointerId) pan.current = null; }}
      >
        {layer("after", after, "方案图")}
        {layer("before", before, "现状图")}
        {swipe && <div data-testid="compare-divider" role="slider" tabIndex={0}
          aria-label="现状图占比" aria-valuemin={0} aria-valuemax={100} aria-valuenow={split}
          aria-valuetext={"现状 " + split + "%，方案 " + (100 - split) + "%"}
          className="absolute inset-y-0 z-10 flex w-9 -translate-x-1/2 cursor-ew-resize touch-none items-center justify-center focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          style={{ left: split + "%" }}
          onKeyDown={e => {
            const n = e.shiftKey ? 10 : 2;
            if (e.key === "Home") setSplit(0);
            else if (e.key === "End") setSplit(100);
            else if (e.key === "ArrowLeft" || e.key === "ArrowDown") setSplit(v => Math.max(0, v - n));
            else if (e.key === "ArrowRight" || e.key === "ArrowUp") setSplit(v => Math.min(100, v + n));
            else return;
            e.preventDefault(); e.stopPropagation();
          }}
          onPointerDown={e => {
            e.stopPropagation();
            if (e.button !== 0 || pan.current || sliding.current !== null) return;
            e.currentTarget.focus({ preventScroll: true });
            e.currentTarget.setPointerCapture(e.pointerId);
            sliding.current = e.pointerId;
            moveSlider(e.clientX);
          }}
          onPointerMove={e => { if (sliding.current === e.pointerId) moveSlider(e.clientX); }}
          onPointerUp={e => { if (sliding.current === e.pointerId) { moveSlider(e.clientX); sliding.current = null; } }}
          onLostPointerCapture={e => { if (sliding.current === e.pointerId) sliding.current = null; }}
          onPointerCancel={e => { if (sliding.current === e.pointerId) sliding.current = null; }}>
          <span aria-hidden className="absolute inset-y-0 w-0.5 bg-white shadow" />
          <span aria-hidden className="relative rounded-full bg-white px-2 py-1 text-xs text-black shadow">{split}%</span>
        </div>}
      </div>

      {useSaved && !local.before && !local.after && (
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
      )}
    </section>
  );
}
