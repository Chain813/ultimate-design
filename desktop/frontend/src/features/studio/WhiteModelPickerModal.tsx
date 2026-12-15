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

const PRESET_ANGLES: Record<string, [number, number]> = {
  birdseye_sw: [-35, 38],
  birdseye_se: [35, 38],
  birdseye_nw: [-145, 38],
  overview_south: [0, 38],
};

function parseViewAngles(preset: string): { az: number; pitch: number } {
  const m = /^custom_az(-?\d+)_p(\d+)$/.exec(preset);
  if (m) return { az: Number(m[1]), pitch: Number(m[2]) };
  const [az, pitch] = PRESET_ANGLES[preset] ?? [-35, 38];
  return { az, pitch };
}

function buildCustomPreset(az: number, pitch: number): WhiteModelViewPreset {
  let a = Math.round(az);
  while (a > 180) a -= 360;
  while (a < -180) a += 360;
  const p = Math.max(15, Math.min(85, Math.round(pitch)));
  return `custom_az${a}_p${p}`;
}

const CONTROL_MODE_OPTIONS: ReadonlyArray<{ id: WhiteModelControlMode; label: string }> = [
  { id: "white_model", label: "三维白模" },
  { id: "plan_white", label: "平面白模" },
  { id: "canny", label: "边界线稿" },
];

type LayerId = "boundary" | "buildings" | "roads" | "water";
const layerLabels = [["boundary", "研究边界"], ["buildings", "建筑"], ["roads", "道路"], ["water", "水体"]] as const;

interface Props {
  layers: {
    visible: Record<LayerId, boolean>;
    available?: Record<LayerId, boolean>;
    ready: boolean;
    stale: boolean;
    rejectImage: () => void;
    canApply: boolean;
    onChange: (id: LayerId, visible: boolean) => void;
    reset: () => void;
    reload: () => void;
  };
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
  depthPreviewVisibleCount?: number | null;
  depthPreviewIntersectingCount?: number | null;
  depthPreviewCentroidInsideCount?: number | null;
  depthPreviewSelectionOutlineNorm?: Array<Array<[number, number]>>;
  depthPreviewWidth?: number | null;
  depthPreviewHeight?: number | null;
  showRedlineOverlay?: boolean;
  onToggleRedlineOverlay?: (show: boolean) => void;
  depthPreviewError: string | null;
  activeBaseScopeLabel: string;
  onApplyToGeneration: () => void;
}

const SVG_W = 1000;
const SVG_H = 750;
// Fit the 4:3 frame between the header and actions at high zoom. Keep at least a
// 288 × 216 drag surface when the height budget (viewport minus 201 px) is small.
const FRAME_SIZE = "mx-auto aspect-[4/3] w-full max-w-[max(288px,calc(133.333dvh-268px))]";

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
  depthPreviewVisibleCount,
  depthPreviewIntersectingCount,
  depthPreviewCentroidInsideCount,
  depthPreviewSelectionOutlineNorm,
  depthPreviewWidth,
  depthPreviewHeight,
  showRedlineOverlay = true,
  onToggleRedlineOverlay,
  depthPreviewError,
  activeBaseScopeLabel,
  layers,
  onApplyToGeneration,
}: Props) {
  const [localRedlineOverlay, setLocalRedlineOverlay] = useState(true);
  const redlineVisible = onToggleRedlineOverlay ? showRedlineOverlay : localRedlineOverlay;
  const setRedlineVisible = (next: boolean) => {
    if (onToggleRedlineOverlay) onToggleRedlineOverlay(next);
    else setLocalRedlineOverlay(next);
  };
  const effectiveVisibleCount = depthPreviewVisibleCount ?? depthPreviewBldgCount;
  const selectedPlotOption = useMemo(() => {
    if (baseScopeMode !== "plot" || !planContext?.plots?.length) return null;
    return (
      planContext.plots.find((p) =>
        selectedBasePlotId ? p.plotId === selectedBasePlotId : p.name === selectedBasePlotName
      ) ?? null
    );
  }, [baseScopeMode, planContext?.plots, selectedBasePlotId, selectedBasePlotName]);
  const parcelCentroidCount =
    depthPreviewCentroidInsideCount ?? selectedPlotOption?.centroidInsideCount ?? selectedPlotOption?.bldgCount ?? null;
  const parcelIntersectingCount =
    depthPreviewIntersectingCount ?? selectedPlotOption?.intersectingCount ?? selectedPlotOption?.bldgCount ?? null;
  const previewAspectRatio =
    depthPreviewWidth && depthPreviewHeight && depthPreviewWidth > 0 && depthPreviewHeight > 0
      ? `${depthPreviewWidth} / ${depthPreviewHeight}`
      : undefined;
  const panelRef = useRef<HTMLDivElement | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [hoveredPlotId, setHoveredPlotId] = useState<string | null>(null);
  const [dragStart, setDragStart] = useState<{
    nx: number; ny: number; pointerId: number; plotId?: string;
  } | null>(null);
  const [liveView, setLiveView] = useState<{ az: number; pitch: number } | null>(null);
  const orbitRef = useRef<{ x: number; y: number; az: number; pitch: number } | null>(null);
  const shownView = liveView ?? parseViewAngles(viewPreset);

  const commitView = (v: { az: number; pitch: number }) => {
    const next = buildCustomPreset(v.az, v.pitch);
    setLiveView(null);
    if (next !== viewPreset) onChangeViewPreset(next);
  };
  const [dragCurrent, setDragCurrent] = useState<{ nx: number; ny: number } | null>(null);

  useEffect(() => {
    orbitRef.current = null;
    setLiveView(null);
    setDragStart(null);
    setDragCurrent(null);
  }, [open, planContext?.projectId, controlMode]);

  useEffect(() => {
    const panel = panelRef.current;
    if (!open || !panel) return;
    const opener = document.activeElement;
    panel.querySelector<HTMLButtonElement>("header button")?.focus({ preventScroll: true });
    return () => {
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true });
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        onClose();
      } else if (event.key === "Tab" && !event.altKey && !event.ctrlKey && !event.metaKey && panelRef.current) {
        const panel = panelRef.current;
        const controls = Array.from(panel.querySelectorAll<HTMLElement>("button:enabled, input:enabled, [tabindex='0']"))
          .filter(el => el.tabIndex >= 0);
        const first = controls[0], last = controls[controls.length - 1];
        if (first && (!panel.contains(document.activeElement) || document.activeElement === (event.shiftKey ? first : last))) {
          event.preventDefault();
          (event.shiftKey ? last : first).focus({ preventScroll: true });
        }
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
    if (e.button !== 0 || dragStart || !planContext?.planBbox) return;
    const pt = getNormalizedPoint(e.clientX, e.clientY);
    if (!pt) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    // Capture on the SVG, remembering which polygon the pointer started on.
    // Decide click versus drag only once, on release (capture retargets click).
    const plotId = (e.target as SVGElement).dataset.plotId;
    setDragStart({...pt, pointerId: e.pointerId, plotId});
    setDragCurrent(pt);
  };

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    if (dragStart?.pointerId !== e.pointerId) return;
    const pt = getNormalizedPoint(e.clientX, e.clientY);
    if (pt) setDragCurrent(pt);
  };

  const handlePointerUp = (e: React.PointerEvent<SVGSVGElement>) => {
    if (dragStart?.pointerId !== e.pointerId) return;
    const end = getNormalizedPoint(e.clientX, e.clientY);
    if (!dragStart || !end || !planContext?.planBbox) {
      setDragStart(null);
      setDragCurrent(null);
      return;
    }
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    const dx = Math.abs(end.nx - dragStart.nx);
    const dy = Math.abs(end.ny - dragStart.ny);
    if (dx >= 0.025 && dy >= 0.025) {
      const [lon0, lat0, lon1, lat1] = planContext.planBbox;
      const nxMin = Math.min(dragStart.nx, end.nx);
      const nxMax = Math.max(dragStart.nx, end.nx);
      const nyMin = Math.min(dragStart.ny, end.ny);
      const nyMax = Math.max(dragStart.ny, end.ny);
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
    } else if (dx < 0.025 && dy < 0.025 && dragStart.plotId !== undefined) {
      const plot = planContext.plots.find(p => p.plotId === dragStart.plotId);
      if (plot) onSelectPlotScope(plot.plotId, plot.name);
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
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-3 backdrop-blur-xs sm:px-6"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div ref={panelRef} className="flex max-h-[min(100%,max(480px,92dvh))] w-full max-w-[1140px] flex-col overflow-hidden rounded-[20px] border border-[var(--sep-hairline)] bg-[var(--surface-paper)] shadow-[0_24px_64px_rgba(15,23,42,0.22)]">
        {/* Header */}
        <header className="flex shrink-0 items-center justify-between gap-3 border-b border-[var(--sep-hairline)] px-5 py-3">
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
              左侧全域图用于点选或框选，不随图层开关变化。右侧预览是实际生图底图。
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
        <div role="region" aria-label="白模画布与选区设置" tabIndex={0}
          className="grid min-h-0 flex-1 grid-cols-1 gap-4 overflow-y-auto overscroll-contain p-4 lg:grid-cols-[minmax(0,1.45fr)_minmax(310px,1fr)] lg:p-5">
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

            <div className={`${FRAME_SIZE} relative shrink-0 overflow-hidden rounded-[14px] border border-[var(--sep-hairline)] bg-[#ECEFF4]`}>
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
                    onPointerCancel={(e) => {
                      if (dragStart?.pointerId !== e.pointerId) return;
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
                        (selectedBasePlotId ? selectedBasePlotId === plot.plotId : selectedBasePlotName === plot.name);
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
                            data-plot-id={plot.plotId}
                            onPointerEnter={() => setHoveredPlotId(plot.plotId)}
                            onPointerLeave={() =>
                              setHoveredPlotId((prev) => (prev === plot.plotId ? null : prev))
                            }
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
                                {plot.name} ({plot.intersectingCount != null && plot.intersectingCount !== plot.bldgCount
                                  ? `质心${plot.bldgCount}/相交${plot.intersectingCount}栋`
                                  : `${plot.bldgCount}栋`})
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
              {activeDragNormRect && activeDragNormRect.w > 0.008 && activeDragNormRect.h > 0.008 && (
                <div
                  data-testid="plan-drag-hint"
                  className="pointer-events-none absolute right-2.5 top-2.5 rounded-full bg-[#0071E3]/92 px-2.5 py-1 text-[11px] font-medium text-white shadow-xs backdrop-blur-xs"
                >
                  框选范围中 · 松手后更新预览
                </div>
              )}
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
                    (selectedBasePlotId ? selectedBasePlotId === plot.plotId : selectedBasePlotName === plot.name);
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
                        {plot.intersectingCount != null && plot.intersectingCount !== plot.bldgCount
                          ? `${plot.bldgCount}/${plot.intersectingCount}栋`
                          : `${plot.bldgCount}栋`}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {/* Right: Live Selected Region White-Model Preview & Controls */}
          <div className="flex min-w-0 flex-col rounded-[14px] border border-[var(--sep-hairline)] bg-[var(--surface-canvas)] p-3.5">
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-1.5">
                <div className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--label-primary)]">
                  <Box size={14} className="text-[var(--accent)]" />
                  <span>实时生图底图预览</span>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {parcelCentroidCount !== null && parcelIntersectingCount !== null && (
                    <span
                      data-testid="parcel-bldg-count"
                      className="apple-badge-neutral ud-tabular"
                      title="按真实选区多边形统计：质心在内（归属）/ 与边界相交（不随视角变化）"
                    >
                      选区 质心 {parcelCentroidCount} / 相交 {parcelIntersectingCount} 栋
                    </span>
                  )}
                  {effectiveVisibleCount !== null && (
                    <span
                      data-testid="viewport-visible-count"
                      className="apple-badge-neutral ud-tabular"
                      title="当前相机取景框内可见建筑栋数（含周边语境）"
                    >
                      视口可见 {effectiveVisibleCount} 栋
                    </span>
                  )}
                </div>
              </div>

              <div
                className={`${FRAME_SIZE} relative flex items-center justify-center overflow-hidden rounded-[12px] border border-[var(--sep-hairline)] ${
                  controlMode === "canny" ? "bg-[#141820]" : "bg-[#ECEFF4]"
                }`}
              >
                {depthPreviewUrl ? (
                  <div
                    className="relative flex max-h-full max-w-full items-center justify-center"
                    style={previewAspectRatio ? { aspectRatio: previewAspectRatio, width: "100%", height: "100%" } : { width: "100%", height: "100%" }}
                  >
                    <img
                      src={depthPreviewUrl}
                      alt="选中区域建筑白模预览"
                      onError={layers.rejectImage}
                      draggable={false}
                      title={controlMode === "plan_white" ? undefined : "按住拖动调整视角（松手后更新）"}
                      onPointerDown={(e) => {
                        if (e.button !== 0 || controlMode === "plan_white") return;
                        e.currentTarget.setPointerCapture(e.pointerId);
                        const cur = parseViewAngles(viewPreset);
                        orbitRef.current = { x: e.clientX, y: e.clientY, az: cur.az, pitch: cur.pitch };
                      }}
                      onPointerMove={(e) => {
                        const o = orbitRef.current;
                        if (!o) return;
                        setLiveView({
                          az: o.az + (e.clientX - o.x) * 0.6,
                          pitch: Math.max(15, Math.min(85, o.pitch + (e.clientY - o.y) * 0.3)),
                        });
                      }}
                      onPointerUp={(e) => {
                        const o = orbitRef.current;
                        orbitRef.current = null;
                        if (e.currentTarget.hasPointerCapture?.(e.pointerId)) {
                          e.currentTarget.releasePointerCapture(e.pointerId);
                        }
                        if (o) commitView({ az: o.az + (e.clientX - o.x) * 0.6, pitch: o.pitch + (e.clientY - o.y) * 0.3 });
                      }}
                      onPointerCancel={(e) => {
                        orbitRef.current = null;
                        if (e.currentTarget.hasPointerCapture?.(e.pointerId)) {
                          e.currentTarget.releasePointerCapture(e.pointerId);
                        }
                        setLiveView(null);
                      }}
                      style={{ touchAction: "none" }}
                      className={`size-full object-contain ${controlMode === "plan_white" ? "" : "cursor-grab active:cursor-grabbing"} ${liveView ? "opacity-80" : ""}`}
                    />
                    {redlineVisible &&
                      Array.isArray(depthPreviewSelectionOutlineNorm) &&
                      depthPreviewSelectionOutlineNorm.length > 0 && (
                        <svg
                          data-testid="preview-redline-overlay"
                          viewBox={`0 0 ${SVG_W} ${SVG_H}`}
                          preserveAspectRatio="none"
                          className="pointer-events-none absolute inset-0 size-full"
                        >
                          {depthPreviewSelectionOutlineNorm.map((ring, idx) => {
                            const pts = ring
                              .map(([nx, ny]) => `${(nx * SVG_W).toFixed(1)},${(ny * SVG_H).toFixed(1)}`)
                              .join(" ");
                            return (
                              <g key={idx}>
                                <polygon
                                  points={pts}
                                  fill="none"
                                  stroke={controlMode === "canny" ? "rgba(18,22,30,0.8)" : "rgba(255,255,255,0.85)"}
                                  strokeWidth={4.5}
                                  strokeDasharray="10 6"
                                />
                                <polygon
                                  points={pts}
                                  fill="none"
                                  stroke={controlMode === "canny" ? "#F87171" : "#DC2626"}
                                  strokeWidth={2.5}
                                  strokeDasharray="10 6"
                                />
                              </g>
                            );
                          })}
                        </svg>
                      )}
                  </div>
                ) : (
                  <div className="flex size-full items-center justify-center px-4 text-center text-[12px] text-[var(--label-secondary)]">
                    {depthPreviewError || "正在生成所选区域的建筑白模…"}
                  </div>
                )}
                {liveView && (
                  <div
                    data-testid="orbit-drag-hint"
                    className="pointer-events-none absolute bottom-2.5 left-1/2 -translate-x-1/2 whitespace-nowrap rounded-full bg-black/75 px-3 py-1 text-[11px] font-medium text-white shadow-xs backdrop-blur-xs ud-tabular"
                  >
                    方位 {Math.round(shownView.az)}° · 俯仰 {Math.round(shownView.pitch)}° · 松手后更新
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

              <fieldset className="min-w-0 space-y-1.5 text-[11.5px] text-[var(--label-secondary)]">
                <legend className="sr-only">生图底图图层</legend>
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <span className="font-medium text-[var(--label-primary)]">底图图层 · 仅本次</span>
                  <button type="button" className="text-[var(--accent)]"
                    onClick={layers.ready && !layers.stale && !depthPreviewError ? layers.reset : layers.reload}>
                    {layers.ready && !layers.stale && !depthPreviewError ? "恢复工程设置" : "重载工程图层"}
                  </button>
                </div>
                {layers.ready && (
                  <div className="grid grid-cols-2 gap-1.5">
                    {layerLabels.map(([id, label]) => {
                      const unsupported = controlMode === "canny" && id === "water";
                      const absent = layers.available?.[id] === false;
                      const disabled = unsupported || absent;
                      return (
                        <label key={id} className="inline-flex items-center gap-1.5 rounded-md bg-[var(--surface-secondary)] px-2 py-1">
                          <input type="checkbox" className="accent-[var(--accent)]" data-layer={id}
                            disabled={disabled} checked={!disabled && layers.visible[id]}
                            onChange={e => layers.onChange(id, e.currentTarget.checked)} />
                          {label}{unsupported ? "（线稿不绘制）" : absent ? "（暂无数据）" : ""}
                        </label>
                      );
                    })}
                    <label className="col-span-2 inline-flex items-center gap-1.5 rounded-md bg-[var(--surface-secondary)] px-2 py-1">
                      <input
                        type="checkbox"
                        className="accent-[#DC2626]"
                        data-layer="selection_outline"
                        checked={redlineVisible}
                        onChange={(e) => setRedlineVisible(e.currentTarget.checked)}
                      />
                      选区红线（预览叠加，不裁切周边建筑）
                    </label>
                  </div>
                )}
                <p role="status">{layers.stale ? "选区与预览版本不一致，请重载工程图层。" : !depthPreviewLoading && depthPreviewBldgCount === 0
                  ? "当前未显示建筑，仅可预览。请勾选建筑或调整选区。"
                  : "只继承工程显隐，不改变地图样式。勾选仅刷新本地预览。"}</p>
              </fieldset>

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
                  <div className="grid grid-cols-[52px_1fr_36px] items-center gap-x-2 gap-y-1.5 pt-1 text-[11.5px] text-[var(--label-secondary)]">
                    <span>水平旋转</span>
                    <input
                      type="range"
                      min={-180}
                      max={180}
                      step={1}
                      value={Math.round(shownView.az)}
                      onChange={(e) => setLiveView({ az: Number(e.target.value), pitch: shownView.pitch })}
                      onPointerUp={() => liveView && commitView(liveView)}
                      onKeyUp={() => liveView && commitView(liveView)}
                      aria-label="水平旋转角度"
                    />
                    <span className="ud-tabular text-right">{Math.round(shownView.az)}°</span>
                    <span>俯仰角</span>
                    <input
                      type="range"
                      min={15}
                      max={85}
                      step={1}
                      value={Math.round(shownView.pitch)}
                      onChange={(e) => setLiveView({ az: shownView.az, pitch: Number(e.target.value) })}
                      onPointerUp={() => liveView && commitView(liveView)}
                      onKeyUp={() => liveView && commitView(liveView)}
                      aria-label="俯仰角度"
                    />
                    <span className="ud-tabular text-right">{Math.round(shownView.pitch)}°</span>
                  </div>
                  <div className="text-[10.5px] text-[var(--label-tertiary)]">拖动预览图或滑块调整视角（松手后更新预览）</div>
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
          </div>
        </div>

        <footer className="flex shrink-0 items-center justify-end gap-2 border-t border-[var(--sep-hairline)] px-4 py-2.5 lg:px-5">
          <AppleButton variant="secondary" size="sm" onClick={onClose}>
            取消
          </AppleButton>
          <AppleButton
            variant="prominent"
            size="sm"
            data-testid="apply-white-model-btn"
            disabled={!layers.canApply || !planContext || planContextLoading || !depthPreviewUrl || depthPreviewLoading || !!depthPreviewError || !!liveView}
            onClick={onApplyToGeneration}
          >
            <Check size={14} />
            <span>应用为生图底图</span>
          </AppleButton>
        </footer>
      </div>
    </div>,
    document.body
  );
}
