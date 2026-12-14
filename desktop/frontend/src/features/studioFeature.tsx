import { useCallback,useEffect,useRef,type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useStudioStore } from "../store/useStudioStore";
import type { FusedPlot } from "../types/api";

export interface StudioFeatureProps {
  tab: string;
  stageTarget?: HTMLElement | null;
  inspectorTarget?: HTMLElement | null;
}

const DEFAULT_FALLBACK_PLOT: FusedPlot = {
  plot_id: "", name: "待选择地块", dominant_landuse: "待核实", priority_tier: "待评估",
  area_m2: NaN, bldg_count: NaN, bcr: NaN, far: NaN, avg_floor: NaN, poi_density: NaN,
  gvi_mean: NaN, svf_mean: NaN, syntax_int_mean: NaN, mpi_score: NaN,
};

export function useTargetPlot() {
  const locked = useStudioStore((state) => state.lockedTargetPlot);
  const plots = useStudioStore((state) => state.fusedPlots);
  return locked || plots[0] || DEFAULT_FALLBACK_PLOT;
}

export function StudioFeatureSlots({
  stage,
  inspector,
  stageTarget,
  inspectorTarget,
}: Omit<StudioFeatureProps, "tab"> & { stage: ReactNode; inspector?: ReactNode }) {
  return (
    <>
      {stageTarget ? createPortal(stage, stageTarget) : stage}
      {inspectorTarget ? createPortal(inspector, inspectorTarget) : inspector}
    </>
  );
}

export function useActiveStreams() {
  const activeStreamsRef = useRef<Set<AbortController>>(new Set());
  useEffect(() => {
    const streams = activeStreamsRef.current;
    return () => {
      streams.forEach((ctrl) => ctrl.abort());
      streams.clear();
    };
  }, []);

  const trackStream = useCallback((ctrl: AbortController): AbortController => {
    activeStreamsRef.current.add(ctrl);
    return ctrl;
  }, []);

  const releaseStream = useCallback((ctrl: AbortController) => {
    activeStreamsRef.current.delete(ctrl);
  }, []);

  return { trackStream, releaseStream };
}

export function applySseTextEvent(
  current: string,
  ev: any,
  eventType?: string
): { next: string; changed: boolean } {
  if (typeof ev === "string") {
    return ev ? { next: current + ev, changed: true } : { next: current, changed: false };
  }
  if (!ev || typeof ev !== "object") {
    return { next: current, changed: false };
  }
  const isDoneEvent =
    eventType === "done" ||
    ev.type === "done" ||
    (ev.delta === undefined &&
      ev.chunk === undefined &&
      ev.text === undefined &&
      ev.content !== undefined &&
      ev.length !== undefined);
  if (isDoneEvent && typeof ev.content === "string") {
    return { next: ev.content, changed: true };
  }
  const incremental = ev.delta ?? ev.chunk ?? ev.text;
  if (incremental !== undefined && incremental !== null && String(incremental) !== "") {
    return { next: current + String(incremental), changed: true };
  }
  if (typeof ev.content === "string" && ev.content && !current) {
    return { next: ev.content, changed: true };
  }
  return { next: current, changed: false };
}
