import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { isMapStudio, STUDIO_MAP_PRESETS } from "../../store/studioRegistry";
import type { LayerKey, MapViewportPadding } from "../SpatialMap3D";

const SpatialMap3D = lazy(() => import("../SpatialMap3D"));

const DISABLED_LAYERS: Record<LayerKey, boolean> = {
  boundary: false,
  plots: false,
  buildings: false,
  syntax: false,
  landuse: false,
  roads: false,
  rails: false,
  water: false,
  gvi: false,
  poi: false,
  traffic: false,
};

const MAP_PRESETS = {
  site: { ...DISABLED_LAYERS, ...STUDIO_MAP_PRESETS.site },
  diagnosis: { ...DISABLED_LAYERS, ...STUDIO_MAP_PRESETS.diagnosis },
  masterplan: { ...DISABLED_LAYERS, ...STUDIO_MAP_PRESETS.masterplan },
};

function visibleWidth(element?: HTMLElement | null) {
  if (!element || element.hidden) return 0;
  const style = element.ownerDocument.defaultView?.getComputedStyle(element);
  if (style?.display === "none" || style?.visibility === "hidden") return 0;
  return Math.round(element.getBoundingClientRect().width);
}

export function measureMapPadding(sidebar?: HTMLElement | null, inspector?: HTMLElement | null): MapViewportPadding {
  return { top: 64, left: visibleWidth(sidebar), right: visibleWidth(inspector), bottom: 72 };
}

export interface MapStageHostProps {
  studio: string;
  paused?: boolean;
  eagerActivate?: boolean;
  sidebarRef?: RefObject<HTMLElement | null>;
  inspectorRef?: RefObject<HTMLElement | null>;
  inspectorControlsRef?: RefObject<HTMLElement | null>;
  onOpenInspector?: () => void;
}

export function MapStageHost({
  studio,
  paused = false,
  eagerActivate = false,
  sidebarRef,
  inspectorRef,
  inspectorControlsRef,
  onOpenInspector,
}: MapStageHostProps) {
  const hostRef = useRef<HTMLDivElement>(null);
  const active = isMapStudio(studio);
  const [mapActivated, setMapActivated] = useState(active || eagerActivate);
  useEffect(() => {
    if ((active || eagerActivate) && !mapActivated) {
      setMapActivated(true);
    }
  }, [active, eagerActivate, mapActivated]);
  const preset = active ? MAP_PRESETS[studio] : undefined;
  const [padding, setPadding] = useState(() => measureMapPadding());
  const [inspectorTarget, setInspectorTarget] = useState<HTMLElement | null>(null);

  const measure = useCallback(() => {
    const next = measureMapPadding(sidebarRef?.current, inspectorRef?.current);
    setPadding((current) =>
      current.left === next.left && current.right === next.right ? current : next,
    );
    setInspectorTarget(inspectorControlsRef?.current ?? null);
  }, [sidebarRef, inspectorRef, inspectorControlsRef]);

  useLayoutEffect(() => {
    measure();
    let rafId = 0;
    const scheduleMeasure = () => {
      if (rafId) return;
      rafId = window.requestAnimationFrame(() => {
        rafId = 0;
        measure();
      });
    };
    const sizeObserver = new ResizeObserver(scheduleMeasure);
    const visibilityObserver = new MutationObserver(scheduleMeasure);
    if (hostRef.current) sizeObserver.observe(hostRef.current);
    for (const overlay of [sidebarRef?.current, inspectorRef?.current]) {
      if (!overlay) continue;
      sizeObserver.observe(overlay);
      visibilityObserver.observe(overlay, { attributes: true, attributeFilter: ["class", "hidden", "style"] });
    }
    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      sizeObserver.disconnect();
      visibilityObserver.disconnect();
    };
  }, [studio, measure, sidebarRef, inspectorRef]);

  return (
    <div
      ref={hostRef}
      data-stage="map-host"
      aria-hidden={!active}
      inert={!active}
      className={`absolute inset-0 ${active ? "" : "invisible pointer-events-none opacity-0"}`}
    >
      {mapActivated && (
        <Suspense fallback={<div className="size-full bg-[#eef2f6]" />}>
          <SpatialMap3D
            height="100%"
            paused={!active || paused}
            defaultLayers={MAP_PRESETS.site}
            viewportPadding={padding}
            activeLayerPreset={preset}
            stageHud
            inspectorControlsTarget={inspectorTarget}
            onOpenInspector={onOpenInspector}
            onSelectPlot={onOpenInspector}
          />
        </Suspense>
      )}
    </div>
  );
}

export default MapStageHost;
