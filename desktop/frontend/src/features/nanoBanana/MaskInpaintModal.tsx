import { useEffect, useRef, useState } from "react";
import { Eraser, Paintbrush, RotateCcw, Trash2, X } from "lucide-react";
import { AppleButton } from "../../components/ui";
import { apiUpload, buildApiUrl } from "../../services/apiClient";
import type { UploadedMediaItem } from "./types";

interface MaskInpaintModalProps {
  open: boolean;
  sourceUrl: string;
  onClose: () => void;
  onSaved: (mask: UploadedMediaItem) => void;
}

const MAX_WORKING_DIM = 2048;
const MAX_UNDO_STEPS = 10;

export function MaskInpaintModal({ open, sourceUrl, onClose, onSaved }: MaskInpaintModalProps) {
  const displayCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const maskCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);
  const undoStackRef = useRef<ImageData[]>([]);
  const drawingRef = useRef(false);
  const lastPointRef = useRef<{ x: number; y: number } | null>(null);

  const [tool, setTool] = useState<"paint" | "erase">("paint");
  const [brushSize, setBrushSize] = useState(44);
  const [canvasSize, setCanvasSize] = useState<{ w: number; h: number }>({ w: 0, h: 0 });
  const [canUndo, setCanUndo] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [open, onClose]);

  const renderComposite = () => {
    const disp = displayCanvasRef.current;
    const mask = maskCanvasRef.current;
    const img = imgRef.current;
    if (!disp || !mask || !img) return;
    const ctx = disp.getContext("2d");
    if (!ctx) return;
    ctx.clearRect(0, 0, disp.width, disp.height);
    ctx.drawImage(img, 0, 0, disp.width, disp.height);
    ctx.save();
    ctx.globalAlpha = 0.52;
    ctx.drawImage(mask, 0, 0);
    ctx.restore();
  };

  useEffect(() => {
    if (!open || !sourceUrl) return;
    let cancelled = false;
    setError("");
    setCanvasSize({ w: 0, h: 0 });
    imgRef.current = null;
    undoStackRef.current = [];
    drawingRef.current = false;
    lastPointRef.current = null;
    setCanUndo(false);

    const img = new Image();
    img.onload = () => {
      if (cancelled) return;
      imgRef.current = img;
      const rawW = img.naturalWidth || 1024;
      const rawH = img.naturalHeight || 576;
      const maxDim = Math.max(rawW, rawH);
      const scale = maxDim > MAX_WORKING_DIM ? MAX_WORKING_DIM / maxDim : 1;
      const w = Math.max(64, Math.round(rawW * scale));
      const h = Math.max(64, Math.round(rawH * scale));
      setCanvasSize({ w, h });

      const maskCanvas = maskCanvasRef.current;
      const dispCanvas = displayCanvasRef.current;
      if (!maskCanvas || !dispCanvas) return;
      maskCanvas.width = w;
      maskCanvas.height = h;
      dispCanvas.width = w;
      dispCanvas.height = h;

      const mCtx = maskCanvas.getContext("2d", { willReadFrequently: true });
      if (mCtx) {
        mCtx.clearRect(0, 0, w, h);
      }
      renderComposite();
    };
    img.onerror = () => {
      if (!cancelled) setError("无法加载底图");
    };
    // Omit crossOrigin: img is only drawn to displayCanvas (never read back), avoiding Chromium no-cors cache mismatch
    img.src = buildApiUrl(sourceUrl);
    return () => {
      cancelled = true;
      img.onload = null;
      img.onerror = null;
    };
  }, [open, sourceUrl]);

  const getCanvasPoint = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const canvas = displayCanvasRef.current;
    if (!canvas) return { x: 0, y: 0 };
    const rect = canvas.getBoundingClientRect();
    const scaleX = canvas.width / Math.max(1, rect.width);
    const scaleY = canvas.height / Math.max(1, rect.height);
    return {
      x: (e.clientX - rect.left) * scaleX,
      y: (e.clientY - rect.top) * scaleY,
    };
  };

  const pushUndo = () => {
    const mask = maskCanvasRef.current;
    const mCtx = mask?.getContext("2d", { willReadFrequently: true });
    if (!mask || !mCtx) return;
    undoStackRef.current.push(mCtx.getImageData(0, 0, mask.width, mask.height));
    if (undoStackRef.current.length > MAX_UNDO_STEPS) undoStackRef.current.shift();
    setCanUndo(true);
  };

  const strokeTo = (pt: { x: number; y: number }) => {
    const mask = maskCanvasRef.current;
    const mCtx = mask?.getContext("2d", { willReadFrequently: true });
    if (!mask || !mCtx) return;
    const scaledRadius = Math.max(4, (brushSize * Math.max(mask.width, mask.height)) / 1000);
    mCtx.save();
    mCtx.lineCap = "round";
    mCtx.lineJoin = "round";
    mCtx.lineWidth = scaledRadius * 2;
    if (tool === "erase") {
      mCtx.globalCompositeOperation = "destination-out";
      mCtx.strokeStyle = "rgba(0,0,0,1)";
    } else {
      mCtx.globalCompositeOperation = "source-over";
      mCtx.strokeStyle = "#FF3B30";
    }
    const prev = lastPointRef.current ?? pt;
    mCtx.beginPath();
    mCtx.moveTo(prev.x, prev.y);
    mCtx.lineTo(pt.x, pt.y);
    mCtx.stroke();
    mCtx.restore();
    lastPointRef.current = pt;
    renderComposite();
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (e.button !== 0 || !canvasSize.w || !imgRef.current) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    pushUndo();
    drawingRef.current = true;
    const pt = getCanvasPoint(e);
    lastPointRef.current = pt;
    strokeTo(pt);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!drawingRef.current) return;
    strokeTo(getCanvasPoint(e));
  };

  const handlePointerUp = () => {
    drawingRef.current = false;
    lastPointRef.current = null;
  };

  const handleUndo = () => {
    const mask = maskCanvasRef.current;
    const mCtx = mask?.getContext("2d", { willReadFrequently: true });
    const prev = undoStackRef.current.pop();
    if (!mask || !mCtx || !prev) return;
    mCtx.putImageData(prev, 0, 0);
    setCanUndo(undoStackRef.current.length > 0);
    renderComposite();
  };

  const handleClear = () => {
    const mask = maskCanvasRef.current;
    const mCtx = mask?.getContext("2d", { willReadFrequently: true });
    if (!mask || !mCtx || !canvasSize.w) return;
    pushUndo();
    mCtx.clearRect(0, 0, mask.width, mask.height);
    renderComposite();
  };

  const handleSave = async () => {
    const mask = maskCanvasRef.current;
    if (!mask || !canvasSize.w || !canvasSize.h) return;
    setSaving(true);
    setError("");
    try {
      const exportCanvas = document.createElement("canvas");
      exportCanvas.width = mask.width;
      exportCanvas.height = mask.height;
      const eCtx = exportCanvas.getContext("2d");
      const mCtx = mask.getContext("2d", { willReadFrequently: true });
      if (!eCtx || !mCtx) throw new Error("画布初始化失败");

      const srcData = mCtx.getImageData(0, 0, mask.width, mask.height).data;
      const outImg = eCtx.createImageData(mask.width, mask.height);
      const out = outImg.data;
      let paintedPixels = 0;
      for (let i = 0; i < srcData.length; i += 4) {
        const isPainted = srcData[i + 3] > 20;
        const val = isPainted ? 255 : 0;
        if (isPainted) paintedPixels++;
        out[i] = val;
        out[i + 1] = val;
        out[i + 2] = val;
        out[i + 3] = 255;
      }
      if (paintedPixels === 0) {
        setError("请先涂抹需要重绘的区域");
        setSaving(false);
        return;
      }
      eCtx.putImageData(outImg, 0, 0);

      const blob = await new Promise<Blob | null>((resolve) =>
        exportCanvas.toBlob(resolve, "image/png"),
      );
      if (!blob) throw new Error("蒙版导出失败");
      const fd = new FormData();
      fd.append("file", blob, `mask_${Date.now()}.png`);
      const uploaded = await apiUpload<UploadedMediaItem>("/api/v1/nano-banana/upload", fd);
      onSaved(uploaded);
      onClose();
    } catch (err: any) {
      setError(err?.message || "蒙版保存失败");
    } finally {
      setSaving(false);
    }
  };

  if (!open) return null;

  return (
    <div
      data-ud-view-modal="true"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-sm"
    >
      <div className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-[var(--sep-hairline)] bg-[var(--surface-paper)] shadow-2xl">
        <div className="flex items-center justify-between border-b border-[var(--sep-hairline)] px-4 py-2.5">
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold">手绘重绘蒙版</span>
            <span className="text-xs text-[var(--label-secondary)]">
              涂抹区重绘，未涂抹区保持原样
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className="rounded-lg p-1.5 text-[var(--label-secondary)] hover:bg-black/5"
          >
            <X size={16} />
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2 border-b border-[var(--sep-hairline)] px-4 py-2 text-xs">
          <div className="inline-flex rounded-lg bg-black/[0.05] p-0.5">
            <button
              type="button"
              onClick={() => setTool("paint")}
              className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium ${
                tool === "paint" ? "bg-white text-[var(--accent)] shadow-xs" : "text-[var(--label-secondary)]"
              }`}
            >
              <Paintbrush size={13} /> 涂抹
            </button>
            <button
              type="button"
              onClick={() => setTool("erase")}
              className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium ${
                tool === "erase" ? "bg-white text-[var(--accent)] shadow-xs" : "text-[var(--label-secondary)]"
              }`}
            >
              <Eraser size={13} /> 擦除
            </button>
          </div>
          <label className="flex items-center gap-2 text-[var(--label-secondary)]">
            <span>笔刷</span>
            <input
              type="range"
              min={8}
              max={120}
              value={brushSize}
              onChange={(e) => setBrushSize(Number(e.target.value))}
              className="w-28 accent-[var(--accent)]"
            />
            <span className="w-7 text-right ud-tabular">{brushSize}</span>
          </label>
          <div className="ml-auto flex items-center gap-1.5">
            <AppleButton variant="secondary" size="sm" onClick={handleUndo} disabled={!canUndo}>
              <RotateCcw size={13} /> 撤销
            </AppleButton>
            <AppleButton variant="secondary" size="sm" onClick={handleClear} disabled={!canvasSize.w}>
              <Trash2 size={13} /> 清空
            </AppleButton>
          </div>
        </div>

        <div className="relative flex min-h-[320px] flex-1 items-center justify-center overflow-auto bg-[#161618] p-4">
          <canvas
            ref={displayCanvasRef}
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerUp}
            onPointerCancel={handlePointerUp}
            onPointerLeave={handlePointerUp}
            style={canvasSize.w ? { aspectRatio: `${canvasSize.w} / ${canvasSize.h}` } : undefined}
            className="h-auto w-auto max-h-[62vh] max-w-full cursor-crosshair rounded-lg shadow-lg touch-none"
          />
          <canvas ref={maskCanvasRef} className="hidden" />
        </div>

        <div className="flex items-center justify-between border-t border-[var(--sep-hairline)] px-4 py-2.5">
          <span className="text-xs text-[#FF3B30]">{error}</span>
          <div className="flex items-center gap-2">
            <AppleButton variant="secondary" size="sm" onClick={onClose}>
              取消
            </AppleButton>
            <AppleButton
              variant="prominent"
              size="sm"
              onClick={() => void handleSave()}
              disabled={saving || !canvasSize.w}
            >
              {saving ? "保存中…" : "确认蒙版"}
            </AppleButton>
          </div>
        </div>
      </div>
    </div>
  );
}
