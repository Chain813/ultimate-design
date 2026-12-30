import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Download, Maximize2, X, ZoomIn, ZoomOut } from "lucide-react";
import { buildApiUrl } from "../../services/apiClient";
import { downloadMedia } from "./mediaActions";

interface ImageLightboxProps {
  url: string;
  onClose: () => void;
  onError?: (message: string) => void;
}

/** 100% means one CSS pixel per source pixel, not a zoomed-to-fit thumbnail. */
export function ImageLightbox({ url, onClose, onError }: ImageLightboxProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [scale, setScale] = useState<number | null>(null);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null);
  const [viewport, setViewport] = useState({ w: window.innerWidth, h: window.innerHeight });
  const [error, setError] = useState("");
  const drag = useRef<{ id: number; x: number; y: number } | null>(null);
  const fit = natural
    ? Math.min(1, (viewport.w * 0.94) / natural.w, Math.max(1, viewport.h - 132) / natural.h)
    : 1;
  const zoom = scale ?? fit;

  useEffect(() => {
    const dialog = dialogRef.current!;
    dialog.showModal();
    const resize = () => setViewport({ w: window.innerWidth, h: window.innerHeight });
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      dialog.close();
    };
  }, []);

  function center(next: number | null) {
    setScale(next);
    setOffset({ x: 0, y: 0 });
  }

  function zoomBy(factor: number) {
    const next = Math.min(8, Math.max(Math.min(fit, 0.1), zoom * factor));
    setScale(next);
    setOffset(({ x, y }) => ({ x: (x * next) / zoom, y: (y * next) / zoom }));
  }

  async function handleDownload() {
    try {
      setError("");
      await downloadMedia(url);
    } catch (err) {
      const message = err instanceof Error ? err.message : "下载失败";
      setError(message);
      onError?.(message);
    }
  }

  const tool = "rounded-lg p-2 hover:bg-white/15 focus-visible:ring-2 focus-visible:ring-white";
  return createPortal(
    <dialog
      ref={dialogRef}
      data-ud-view-modal="true"
      role="dialog"
      aria-modal="true"
      aria-label="图片预览"
      className="fixed inset-0 m-0 flex h-screen max-h-none w-screen max-w-none items-center justify-center overflow-hidden border-0 bg-black/85 p-0 text-white backdrop-blur-sm"
      onCancel={(e) => { e.preventDefault(); onClose(); }}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          e.stopPropagation();
          onClose();
        }
      }}
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
      onWheel={(e) => { if (e.deltaY) zoomBy(e.deltaY < 0 ? 1.12 : 1 / 1.12); }}
    >
      <div className="absolute right-3 top-3 z-10 flex max-w-[96vw] items-center gap-1 rounded-xl bg-black/60 p-1.5 backdrop-blur">
        <button type="button" title="缩小" onClick={() => zoomBy(0.8)} className={tool}><ZoomOut size={16} /></button>
        <span className="min-w-[42px] text-center text-xs tabular-nums">{Math.round(zoom * 100)}%</span>
        <button type="button" title="放大" onClick={() => zoomBy(1.25)} className={tool}><ZoomIn size={16} /></button>
        <button type="button" title="原始大小 (100%)" onClick={() => center(1)} className={tool}>1:1</button>
        <button type="button" title="适应窗口" onClick={() => center(null)} className={tool}><Maximize2 size={16} /></button>
        <button type="button" title="下载原图" onClick={() => void handleDownload()} className={tool}><Download size={16} /></button>
        <button type="button" title="关闭 (Esc)" onClick={onClose} className={tool}><X size={18} /></button>
      </div>
      <img
        src={buildApiUrl(url, url.startsWith("/"))}
        alt="预览原图"
        draggable={false}
        onLoad={(e) => setNatural({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })}
        onError={() => setError("原图加载失败，请检查文件是否还在。")}
        onDoubleClick={() => center(scale === null ? (fit === 1 ? 2 : 1) : null)}
        onPointerDown={(e) => {
          if (e.button !== 0) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          drag.current = { id: e.pointerId, x: e.clientX - offset.x, y: e.clientY - offset.y };
        }}
        onPointerMove={(e) => {
          const d = drag.current;
          if (d?.id === e.pointerId) setOffset({ x: e.clientX - d.x, y: e.clientY - d.y });
        }}
        onLostPointerCapture={() => { drag.current = null; }}
        style={{
          width: natural?.w, height: natural?.h, visibility: natural ? "visible" : "hidden",
          transform: `translate(${offset.x}px, ${offset.y}px) scale(${zoom})`,
        }}
        className="max-h-none max-w-none shrink-0 cursor-grab touch-none select-none shadow-2xl active:cursor-grabbing"
      />
      <div className="pointer-events-none absolute bottom-4 z-10 rounded-full bg-black/70 px-3 py-1 text-xs text-white/90">
        {error || (natural ? `原图 ${natural.w} × ${natural.h} px · 滚轮缩放 · 拖动平移 · 双击切换` : "正在加载原图…")}
      </div>
    </dialog>,
    document.body,
  );
}
