import React, { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Box,
  Check,
  Crop,
  Layers,
  Loader2,
  Map as MapIcon,
  RotateCcw,
  X,
} from "lucide-react";
import { AppleButton, SegmentedControl } from "../../components/ui";
import type {
  BaseScopeMode,
  PlanContextData,
  WhiteModelControlMode,
  WhiteModelViewPreset,
} from "./useVisualStudio";

const VIEW_PRESET_OPTIONS: ReadonlyArray<{ id: WhiteModelViewPreset; label: string }> = [
  { id: "birdseye_sw", label: "西南" },
  { id: "birdseye_se", label: "东南" },
  { id: "birdseye_nw", label: "西北" },
  { id: "overview_south", label: "正南" },
];

const CONTROL_MODE_OPTIONS: ReadonlyArray<{ id: WhiteModelControlMode; label: string }> = [
  { id: "white_model", label: "三维白模" },
  { id: "plan_white", label: "平面白模" },
  { id: "canny", label: "边界线稿" },
];

interface Props {
  open: boolean;
  onClose: () => void;
  planContext: PlanContextData | null;
  planContextLoading: boolean;
  onReloadPlanContext: () => void;
  controlMode: WhiteModelControlMode;
  onChangeControlMode: (mode: WhiteModelControlMode) => void;
  viewPreset: WhiteModelViewPreset;
  onChangeViewPreset: (preset: WhiteModelViewPreset) => void;
  baseScopeMode: BaseScopeMode;
  selectedBasePlotId: string;
  selectedBasePlotName: string;
  customBbox: [number, number, number, number] | null;
  onSelectAllScope: () => void;
  onSelectPlotScope: (plotId: string, plotName: string) => void;
  onSelectCustomBbox: (bbox: [number, number, number, number]) => void;
  depthPreviewUrl: string;
  depthPreviewLoading: boolean;
  depthPreviewBldgCount: number | null;
  depthPreviewError: string | null;
  activeBaseScopeLabel: string;
  onApplyToGeneration: () => void;
}

const SVG_W = 1000;
const SVG_H = 750;

export function WhiteModelPickerModal({
  open,
  onClose,
  planContext,
  planContextLoading,
  onReloadPlanContext,
  controlMode,
  onChangeControlMode,
  viewPreset,
  onChangeViewPreset,
  baseScopeMode,
  selectedBasePlotId,
  selectedBasePlotName,
  customBbox,
  onSelectAllScope,
  onSelectPlotScope,
  onSelectCustomBbox,
  depthPreviewUrl,
  depthPreviewLoading,
  depthPreviewBldgCount,
  depthPreviewError,
  activeBaseScopeLabel,
  onApplyToGeneration,
}: Props) {
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [hoveredPlotId, setHoveredPlotId] = useState<string | null>(null);
  const [dragStart, setDragStart] = useState<{ nx: number; ny: number } | null>(null);
  const [dragCurrent, setDragCurrent] = useState<{ nx: number; ny: number } | null>(null);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [open, onClose]);

  const savedCustomNormRect = useMemo(() => {
    if (baseScopeMode !== "bbox" || !customBbox || !planContext?.planBbox) return null;
    const [lon0, lat0, lon1, lat1] = planContext.planBbox;
    const lonSpan = Math.max(lon1 - lon0, 1e-6);
    const latSpan = Math.max(lat1 - lat0, 1e-6);
    const x0 = Math.max(0, Math.min(1, (customBbox[0] - lon0) / lonSpan));
    const x1 = Math.max(0, Math.min(1, (customBbox[2] - lon0) / lonSpan));
    const y0 = Math.max(0, Math.min(1, (lat1 - customBbox[3]) / latSpan));
    const y1 = Math.max(0, Math.min(1, (lat1 - customBbox[1]) / latSpan));
    return {
      x: Math.min(x0, x1),
      y: Math.min(y0, y1),
      w: Math.abs(x1 - x0),
      h: Math.abs(y1 - y0),
    };
  }, [baseScopeMode, customBbox, planContext?.planBbox]);

  const activeDragNormRect = useMemo(() => {
    if (!dragStart || !dragCurrent) return null;
    return {
      x: Math.min(dragStart.nx, dragCurrent.nx),
      y: Math.min(dragStart.ny, dragCurrent.ny),
      w: Math.abs(dragCurrent.nx - dragStart.nx),
      h: Math.abs(dragCurrent.ny - dragStart.ny),
    };
  }, [dragStart, dragCurrent]);

  if (!open) return null;

  const getNormalizedPoint = (clientX: number, clientY: number) => {
    const el = svgRef.current;
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    return {
      nx: Math.max(0, Math.min(1, (clientX - rect.left) / rect.width)),
      ny: Math.max(0, Math.min(1, (clientY - rect.top) / rect.height)),
    };
  };

  const handlePointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    if (e.button !== 0 || !planContext?.planBbox) return;
    const pt = getNormalizedPoint(e.clientX, e.clientY);
    if (!pt) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setDragStart(pt);
    setDragCurrent(pt);
  };

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!dragStart) return;
    const pt = getNormalizedPoint(e.clientX, e.clientY);
    if (pt) setDragCurrent(pt);
  };

  const handlePointerUp = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!dragStart || !dragCurrent || !planContext?.planBbox) {
      setDragStart(null);
      setDragCurrent(null);
      return;
    }
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    const dx = Math.abs(dragCurrent.nx - dragStart.nx);
    const dy = Math.abs(dragCurrent.ny - dragStart.ny);
    if (dx >= 0.025 && dy >= 0.025) {
      const [lon0, lat0, lon1, lat1] = planContext.planBbox;
      const nxMin = Math.min(dragStart.nx, dragCurrent.nx);
      const nxMax = Math.max(dragStart.nx, dragCurrent.nx);
      const nyMin = Math.min(dragStart.ny, dragCurrent.ny);
      const nyMax = Math.max(dragStart.ny, dragCurrent.ny);
      const minLon = lon0 + nxMin * (lon1 - lon0);
      const maxLon = lon0 + nxMax * (lon1 - lon0);
      const maxLat = lat1 - nyMin * (lat1 - lat0);
      const minLat = lat1 - nyMax * (lat1 - lat0);
      onSelectCustomBbox([
        Number(minLon.toFixed(6)),
        Number(minLat.toFixed(6)),
        Number(maxLon.toFixed(6)),
        Number(maxLat.toFixed(6)),
      ]);
    }
    setDragStart(null);
    setDragCurrent(null);
  };

  const shownRect = activeDragNormRect ?? savedCustomNormRect;

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label="建筑白模平面展示与选区"
      data-testid="white-model-picker-modal"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-3 backdrop-blur-xs sm:p-6"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="flex max-h-[92vh] w-full max-w-[1140px] flex-col overflow-hidden rounded-[20px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] shadow-[0_24px_64px_rgba(15,23,42,0.22)]">
        {/* Header */}
        <header className="flex shrink-0 items-center justify-between gap-3 border-b border-[var(--sep-hairline)] px-5 py-3.5">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <MapIcon size={16} className="shrink-0 text-[var(--accent)]" />
              <h2 className="truncate text-[15px] font-semibold tracking-[-0.01em] text-[var(--label-primary)]">
                建筑白模平面展示与自由选区
              </h2>
              {planContext && (
                <span className="apple-badge-neutral ud-tabular">
                  {planContext.totalBuildings.toLocaleString()} 栋建筑
                </span>
              )}
            </div>
            <p className="mt-0.5 truncate text-[12px] text-[var(--label-secondary)]">
              在左侧平面白模上直接点击地块，或按住鼠标左键拖拽框选任意建筑群范围，右侧实时同步三维/平面生图底图。
            </p>
          </div>
          <button
            type="button"
            aria-label="关闭白模选区弹窗"
            onClick={onClose}
            className="grid size-8 shrink-0 place-items-center rounded-full text-[var(--label-secondary)] transition-colors hover:bg-[var(--surface-secondary)] hover:text-[var(--label-primary)]"
          >
            <X size={16} />
          </button>
        </header>

        {/* Body */}
        <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 overflow-y-auto p-4 lg:grid-cols-[minmax(0,1.45fr)_minmax(310px,1fr)] lg:p-5">
          {/* Left: Interactive 2D Architectural White-Model Plan */}
          <div className="flex min-w-0 flex-col gap-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-[12px] font-medium text-[var(--label-primary)]">
                <Crop size={14} className="text-[var(--accent)]" />
                <span>2D 建筑白模总平面（点击地块 / 拖拽框选）</span>
              </div>
              <div className="flex items-center gap-1.5">
                <AppleButton
                  variant={baseScopeMode === "all" ? "tinted" : "secondary"}
                  size="sm"
                  onClick={onSelectAllScope}
                >
                  <RotateCcw size={12} />
                  <span>全部研究范围</span>
                </AppleButton>
                <AppleButton
                  variant="plain"
                  size="sm"
                  onClick={onReloadPlanContext}
                  disabled={planContextLoading}
                >
                  {planContextLoading ? (
                    <Loader2 size={12} className="animate-spin" />
                  ) : (
                    <Layers size={12} />
                  )}
                  <span>重载平面</span>
                </AppleButton>
              </div>
            </div>

            <div className="relative aspect-[4/3] w-full overflow-hidden rounded-[14px] border border-[var(--sep-hairline)] bg-[#ECEFF4]">
              {planContext?.planImageUrl ? (
                <>
                  <img
                    src={planContext.planImageUrl}
                    alt="研究范围建筑白模平面图"
                    draggable={false}
                    className="pointer-events-none size-full select-none object-fill"
                  />
                  <svg
                    ref={svgRef}
                    viewBox={`0 0 ${SVG_W} ${SVG_H}`}
                    preserveAspectRatio="none"
                    onPointerDown={handlePointerDown}
                    onPointerMove={handlePointerMove}
                    onPointerUp={handlePointerUp}
                    onPointerCancel={() => {
                      setDragStart(null);
                      setDragCurrent(null);
                    }}
                    className="absolute inset-0 size-full cursor-crosshair touch-none select-none"
                  >
                    {/* Clickable Key Plot Polygons */}
                    {planContext.plots.map((plot) => {
                      if (!plot.polygonNorm.length) return null;
                      const ptsStr = plot.polygonNorm
                        .map(([nx, ny]) => `${(nx * SVG_W).toFixed(1)},${(ny * SVG_H).toFixed(1)}`)
                        .join(" ");
                      const isSelected =
                        baseScopeMode === "plot" &&
                        (selectedBasePlotId === plot.plotId ||
                          selectedBasePlotName === plot.name);
                      const isHovered = hoveredPlotId === plot.plotId;
                      const [bx0, by0, bx1, by1] = plot.bboxNorm;
                      const cx = ((bx0 + bx1) / 2) * SVG_W;
                      const cy = ((by0 + by1) / 2) * SVG_H;

                      return (
                        <g key={plot.plotId}>
                          <polygon
                            points={ptsStr}
                            fill={
                              isSelected
                                ? "rgba(0, 113, 227, 0.22)"
                                : isHovered
                                  ? "rgba(0, 113, 227, 0.14)"
                                  : "rgba(0, 113, 227, 0.06)"
                            }
                            stroke={isSelected ? "#0071E3" : "rgba(0, 113, 227, 0.65)"}
                            strokeWidth={isSelected ? 3 : 1.8}
                            strokeDasharray={isSelected ? undefined : "7 5"}
                            className="cursor-pointer transition-colors"
                            onPointerEnter={() => setHoveredPlotId(plot.plotId)}
                            onPointerLeave={() =>
                              setHoveredPlotId((prev) => (prev === plot.plotId ? null : prev))
                            }
                            onClick={(ev) => {
                              ev.stopPropagation();
                              onSelectPlotScope(plot.plotId, plot.name);
                            }}
                          />
                          {(isSelected || isHovered) && (
                            <g className="pointer-events-none">
                              <rect
                                x={Math.max(8, Math.min(SVG_W - 180, cx - 84))}
                                y={Math.max(8, cy - 16)}
                                width={168}
                                height={28}
                                rx={14}
                                fill="rgba(255, 255, 255, 0.94)"
                                stroke={isSelected ? "#0071E3" : "rgba(15,23,42,0.16)"}
                                strokeWidth={1.2}
                              />
                              <text
                                x={Math.max(8, Math.min(SVG_W - 180, cx - 84)) + 84}
                                y={Math.max(8, cy - 16) + 18}
                                textAnchor="middle"
                                fontSize={12.5}
                                fontWeight={600}
                                fill={isSelected ? "#0071E3" : "#1D1D1F"}
                              >
                                {plot.name} ({plot.bldgCount}栋)
                              </text>
                            </g>
                          )}
                        </g>
                      );
                    })}

                    {/* Active or Saved Custom Selection Rectangle */}
                    {shownRect && shownRect.w > 0.004 && shownRect.h > 0.004 && (
                      <g className="pointer-events-none">
                        <rect
                          x={shownRect.x * SVG_W}
                          y={shownRect.y * SVG_H}
                          width={shownRect.w * SVG_W}
                          height={shownRect.h * SVG_H}
                          fill="rgba(0, 113, 227, 0.14)"
                          stroke="#0071E3"
                          strokeWidth={2.5}
                          strokeDasharray="8 5"
                          rx={4}
                        />
                      </g>
                    )}
                  </svg>
                </>
              ) : (
                <div className="flex size-full flex-col items-center justify-center gap-2 text-[12.5px] text-[var(--label-secondary)]">
                  {planContextLoading ? (
                    <>
                      <Loader2 size={20} className="animate-spin text-[var(--accent)]" />
                      <span>正在从空间数据库渲染建筑白模平面…</span>
                    </>
                  ) : (
                    <span>暂无可用建筑平面数据，请点击「重载平面」重试。</span>
                  )}
                </div>
              )}

              {/* Subtle Bottom-Left Legend Pill */}
              <div className="pointer-events-none absolute bottom-2.5 left-2.5 flex items-center gap-2 rounded-full border border-black/[0.08] bg-white/90 px-2.5 py-1 text-[11px] font-medium text-[var(--label-primary)] shadow-xs backdrop-blur-xs">
                <span className="inline-block size-2 rounded-full bg-[#0071E3]" />
                <span>当前选区：{activeBaseScopeLabel}</span>
              </div>
            </div>

            {/* Quick Plot Chips */}
            {planContext && planContext.plots.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] font-medium text-[var(--label-secondary)]">
                  快捷选地块：
                </span>
                {planContext.plots.map((plot) => {
                  const active =
                    baseScopeMode === "plot" &&
                    (selectedBasePlotId === plot.plotId || selectedBasePlotName === plot.name);
                  return (
                    <button
                      key={plot.plotId}
                      type="button"
                      onClick={() => onSelectPlotScope(plot.plotId, plot.name)}
                      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11.5px] font-medium transition-colors ${
                        active
                          ? "border-[var(--accent)] bg-[var(--accent-tint)] text-[var(--accent)]"
                          : "border-[var(--sep-hairline)] bg-[var(--surface-canvas)] text-[var(--label-primary)] hover:border-[var(--sep-strong)] hover:bg-white"
                      }`}
                    >
                      <span>{plot.name}</span>
                      <span className="text-[10.5px] opacity-70 ud-tabular">
                        {plot.bldgCount}栋
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {/* Right: Live Selected Region White-Model Preview & Controls */}
          <div className="flex min-w-0 flex-col justify-between gap-3.5 rounded-[14px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-3.5">
            <div className="space-y-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--label-primary)]">
                  <Box size={14} className="text-[var(--accent)]" />
                  <span>实时生图底图预览</span>
                </div>
                {depthPreviewBldgCount !== null && (
                  <span className="apple-badge-neutral ud-tabular">
                    含 {depthPreviewBldgCount} 栋建筑
                  </span>
                )}
              </div>

              <div
                className={`relative aspect-[4/3] w-full overflow-hidden rounded-[12px] border border-[var(--sep-hairline)] ${
                  controlMode === "canny" ? "bg-[#141820]" : "bg-[#ECEFF4]"
                }`}
              >
                {depthPreviewUrl ? (
                  <img
                    src={depthPreviewUrl}
                    alt="选中区域建筑白模预览"
                    className="size-full object-contain"
                  />
                ) : (
                  <div className="flex size-full items-center justify-center px-4 text-center text-[12px] text-[var(--label-secondary)]">
                    {depthPreviewError || "正在生成所选区域的建筑白模…"}
                  </div>
                )}
                {depthPreviewLoading && (
                  <div className="absolute right-2.5 top-2.5 inline-flex items-center gap-1.5 rounded-full bg-white/90 px-2.5 py-1 text-[11px] font-medium text-[var(--label-primary)] shadow-xs backdrop-blur-xs">
                    <Loader2 size={12} className="animate-spin text-[var(--accent)]" />
                    <span>渲染中…</span>
                  </div>
                )}
              </div>

              <div className="space-y-2">
                <div className="text-[11.5px] font-medium text-[var(--label-secondary)]">
                  底图表现方式
                </div>
                <SegmentedControl
                  fullWidth
                  size="sm"
                  ariaLabel="底图表现方式"
                  value={controlMode}
                  onChange={onChangeControlMode}
                  options={CONTROL_MODE_OPTIONS}
                />
              </div>

              {controlMode !== "plan_white" && (
                <div className="space-y-2">
                  <div className="text-[11.5px] font-medium text-[var(--label-secondary)]">
                    三维鸟瞰方位角
                  </div>
                  <SegmentedControl
                    fullWidth
                    size="sm"
                    ariaLabel="三维鸟瞰方位角"
                    value={viewPreset}
                    onChange={onChangeViewPreset}
                    options={VIEW_PRESET_OPTIONS}
                  />
                </div>
              )}

              <div className="rounded-[10px] border border-[var(--sep-hairline)] bg-white p-2.5 text-[11.5px] leading-[1.6] text-[var(--label-secondary)]">
                <div className="flex items-center justify-between gap-2">
                  <span>已选范围</span>
                  <span className="truncate font-medium text-[var(--label-primary)]">
                    {activeBaseScopeLabel}
                  </span>
                </div>
                <div className="mt-1 flex items-center justify-between gap-2">
                  <span>生图约束</span>
                  <span className="font-medium text-[var(--accent)]">
                    直接作为 Gemini / ControlNet 空间底图
                  </span>
                </div>
              </div>
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-[var(--sep-hairline)] pt-3">
              <AppleButton variant="secondary" size="sm" onClick={onClose}>
                取消
              </AppleButton>
              <AppleButton
                variant="prominent"
                size="sm"
                data-testid="apply-white-model-btn"
                disabled={!depthPreviewUrl || depthPreviewLoading}
                onClick={onApplyToGeneration}
              >
                <Check size={14} />
                <span>应用为生图底图</span>
              </AppleButton>
            </div>
          </div>
        </div>
      </div>
    </div>,
    document.body
  );
}
