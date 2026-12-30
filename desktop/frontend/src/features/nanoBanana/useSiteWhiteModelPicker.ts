import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { apiGet, apiPost, appendCacheBust, buildApiUrl } from "../../services/apiClient";
import { useStudioStore } from "../../store/useStudioStore";
import { useProjectLayers } from "../../components/projectLayers/useProjectLayers";
import {
  projectMask,
  validRevision,
  verifiedScene,
  type WhiteMask,
  type WhiteReceipt,
  type WhiteRole,
  type WhiteScene,
} from "../studio/whiteLayerScene";
import type {
  BaseScopeMode,
  PlanContextData,
  PlanPlotOption,
  WhiteModelControlMode,
  WhiteModelViewPreset,
} from "../studio/useVisualStudio";
import type { FusedPlot } from "../../types/api";
import type { UploadedMediaItem } from "./types";

const PREVIEW_WIDTH = 1024;
const PREVIEW_HEIGHT = 576;

export interface UseSiteWhiteModelPickerOptions {
  activeProjectId: string;
  lockedTargetPlot?: Pick<FusedPlot, "plot_id" | "name"> | null;
  onCaptured: (item: UploadedMediaItem, scopeLabel: string) => void;
  onError?: (message: string) => void;
}

interface DepthPreviewState {
  receipt: WhiteReceipt | null;
  url: string;
  loading: boolean;
  bldgCount: number | null;
  visibleCount: number | null;
  intersectingCount: number | null;
  centroidInsideCount: number | null;
  selectionOutlineNorm: Array<Array<[number, number]>>;
  width: number | null;
  height: number | null;
  error: string | null;
}

const EMPTY_PREVIEW: DepthPreviewState = {
  receipt: null,
  url: "",
  loading: false,
  bldgCount: null,
  visibleCount: null,
  intersectingCount: null,
  centroidInsideCount: null,
  selectionOutlineNorm: [],
  width: null,
  height: null,
  error: null,
};

const LOADING_PREVIEW: DepthPreviewState = {
  ...EMPTY_PREVIEW,
  loading: true,
};

function normalizePlotSelection(plot?: Pick<FusedPlot, "plot_id" | "name"> | null) {
  const plotId = String(plot?.plot_id ?? "").trim();
  const plotName = String(plot?.name ?? "").trim();
  if (plotId) {
    return {
      baseScopeMode: "plot" as BaseScopeMode,
      selectedBasePlotId: plotId,
      selectedBasePlotName: plotName,
    };
  }
  return {
    baseScopeMode: "all" as BaseScopeMode,
    selectedBasePlotId: "",
    selectedBasePlotName: "",
  };
}

export function useSiteWhiteModelPicker({
  activeProjectId,
  lockedTargetPlot,
  onCaptured,
  onError,
}: UseSiteWhiteModelPickerOptions) {
  const mvtRevision = useStudioStore((s) => s.mvtRevision);
  const showOsmContext = useStudioStore((s) => s.showOsmContext);

  const onCapturedRef = useRef(onCaptured);
  const onErrorRef = useRef(onError);
  useLayoutEffect(() => {
    onCapturedRef.current = onCaptured;
    onErrorRef.current = onError;
  }, [onCaptured, onError]);

  const initialPlot = normalizePlotSelection(lockedTargetPlot);

  const [open, setOpen] = useState(false);
  const [capturing, setCapturing] = useState(false);
  const [captureError, setCaptureError] = useState<string | null>(null);
  const [planContext, setPlanContext] = useState<PlanContextData | null>(null);
  const [planContextLoading, setPlanContextLoading] = useState(false);
  const [controlMode, setControlModeState] = useState<WhiteModelControlMode>("white_model");
  const [viewPreset, setViewPresetState] = useState<WhiteModelViewPreset>("birdseye_sw");
  const [baseScopeMode, setBaseScopeMode] = useState<BaseScopeMode>(initialPlot.baseScopeMode);
  const [selectedBasePlotId, setSelectedBasePlotId] = useState<string>(initialPlot.selectedBasePlotId);
  const [selectedBasePlotName, setSelectedBasePlotName] = useState<string>(initialPlot.selectedBasePlotName);
  const [customBbox, setCustomBbox] = useState<[number, number, number, number] | null>(null);
  const [showRedlineOverlay, setShowRedlineOverlayState] = useState<boolean>(true);
  const [layerOverrides, setLayerOverrides] = useState<{ key: string; visible: WhiteMask } | null>(null);
  const [reloadId, setReloadId] = useState(0);
  const [preview, setPreview] = useState<DepthPreviewState>(EMPTY_PREVIEW);

  const planCtxSeqRef = useRef(0);
  const planCtxAbortRef = useRef<AbortController | null>(null);
  const depthReqSeqRef = useRef(0);
  const depthAbortRef = useRef<AbortController | null>(null);
  const captureSeqRef = useRef(0);
  const capturingRef = useRef(false);

  // Reset picker state when active project or locked plot target changes
  useEffect(() => {
    planCtxSeqRef.current += 1;
    planCtxAbortRef.current?.abort();
    planCtxAbortRef.current = null;
    depthReqSeqRef.current += 1;
    depthAbortRef.current?.abort();
    depthAbortRef.current = null;
    captureSeqRef.current += 1;
    capturingRef.current = false;

    const nextPlot = normalizePlotSelection(lockedTargetPlot);
    setOpen(false);
    setCapturing(false);
    setCaptureError(null);
    setPlanContext(null);
    setPlanContextLoading(false);
    setControlModeState("white_model");
    setViewPresetState("birdseye_sw");
    setBaseScopeMode(nextPlot.baseScopeMode);
    setSelectedBasePlotId(nextPlot.selectedBasePlotId);
    setSelectedBasePlotName(nextPlot.selectedBasePlotName);
    setCustomBbox(null);
    setLayerOverrides(null);
    setPreview(EMPTY_PREVIEW);
  }, [activeProjectId, lockedTargetPlot?.plot_id, lockedTargetPlot?.name]);

  // Clear transient capture errors when opening/closing the modal
  useEffect(() => {
    setCaptureError(null);
  }, [open]);

  // Clean up any in-flight requests on unmount
  useEffect(() => {
    return () => {
      planCtxSeqRef.current += 1;
      planCtxAbortRef.current?.abort();
      depthReqSeqRef.current += 1;
      depthAbortRef.current?.abort();
      captureSeqRef.current += 1;
      capturingRef.current = false;
    };
  }, []);

  const config = useProjectLayers(activeProjectId, mvtRevision, open);
  const layerRevision = config.revision;
  const layerConfigReady =
    open && config.phase === "ready" && config.projectId === activeProjectId && layerRevision !== null;

  const layerKey = useMemo(
    () => JSON.stringify([activeProjectId, mvtRevision, layerRevision, showOsmContext]),
    [activeProjectId, mvtRevision, layerRevision, showOsmContext],
  );
  const inheritedVisible = useMemo(() => projectMask(config.layers), [config.layers]);
  const visibleLayers: WhiteMask =
    layerOverrides?.key === layerKey ? layerOverrides.visible : inheritedVisible;

  const scene = useMemo<WhiteScene | null>(() => {
    if (!layerConfigReady || layerRevision === null) return null;
    return {
      revision: layerRevision,
      include_osm_context: showOsmContext,
      overrides: controlMode === "canny" ? { ...visibleLayers, water: false } : visibleLayers,
    };
  }, [layerConfigReady, layerRevision, showOsmContext, visibleLayers, controlMode]);

  const fetchPlanContext = useCallback(async () => {
    if (!activeProjectId) return;
    const seq = ++planCtxSeqRef.current;
    planCtxAbortRef.current?.abort();
    const abortCtrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    planCtxAbortRef.current = abortCtrl;
    setPlanContextLoading(true);
    setPlanContext(null);
    try {
      const res = await apiGet<any>(
        "/api/v1/aigc/stage15/plan-context",
        {
          project_id: activeProjectId,
          include_osm_context: showOsmContext,
          width: 1200,
          height: 900,
        },
        abortCtrl ? { signal: abortCtrl.signal } : undefined,
      );
      if (
        seq !== planCtxSeqRef.current ||
        abortCtrl?.signal.aborted ||
        !res ||
        res.project_id !== activeProjectId ||
        res.include_osm_context !== showOsmContext ||
        !validRevision(res.data_revision) ||
        !res.plan_image_url ||
        useStudioStore.getState().activeProjectId !== activeProjectId
      ) {
        return;
      }
      const plots: PlanPlotOption[] = Array.isArray(res.plots)
        ? res.plots.map((p: any) => {
            const bldgCnt = Number(p.bldg_count ?? 0);
            const centroidCnt = Number(p.centroid_inside_count ?? bldgCnt);
            const intersectingCnt = Number(p.intersecting_count ?? bldgCnt);
            return {
              plotId: String(p.plot_id ?? ""),
              name: String(p.name ?? ""),
              bbox: (Array.isArray(p.bbox) && p.bbox.length === 4
                ? [Number(p.bbox[0]), Number(p.bbox[1]), Number(p.bbox[2]), Number(p.bbox[3])]
                : [0, 0, 0, 0]) as [number, number, number, number],
              bboxNorm: (Array.isArray(p.bbox_norm) && p.bbox_norm.length === 4
                ? [
                    Number(p.bbox_norm[0]),
                    Number(p.bbox_norm[1]),
                    Number(p.bbox_norm[2]),
                    Number(p.bbox_norm[3]),
                  ]
                : [0, 0, 1, 1]) as [number, number, number, number],
              polygonNorm: Array.isArray(p.polygon_norm)
                ? p.polygon_norm.map((pt: any) => [Number(pt[0]), Number(pt[1])] as [number, number])
                : [],
              bldgCount: centroidCnt,
              intersectingCount: intersectingCnt,
              centroidInsideCount: centroidCnt,
            };
          })
        : [];
      setPlanContext({
        dataRevision: res.data_revision,
        projectId: String(res.project_id || activeProjectId),
        planImageUrl: appendCacheBust(buildApiUrl(String(res.plan_image_url), true)),
        planBbox: (Array.isArray(res.plan_bbox) && res.plan_bbox.length === 4
          ? [
              Number(res.plan_bbox[0]),
              Number(res.plan_bbox[1]),
              Number(res.plan_bbox[2]),
              Number(res.plan_bbox[3]),
            ]
          : [0, 0, 1, 1]) as [number, number, number, number],
        boundaryBbox: (Array.isArray(res.boundary_bbox) && res.boundary_bbox.length === 4
          ? [
              Number(res.boundary_bbox[0]),
              Number(res.boundary_bbox[1]),
              Number(res.boundary_bbox[2]),
              Number(res.boundary_bbox[3]),
            ]
          : [0, 0, 1, 1]) as [number, number, number, number],
        boundaryNorm: Array.isArray(res.boundary_norm)
          ? res.boundary_norm.map((pt: any) => [Number(pt[0]), Number(pt[1])] as [number, number])
          : [],
        totalBuildings: Number(res.total_buildings ?? 0),
        plots,
      });
    } catch {
      // Leave planContext null so UI prompts reload instead of showing stale surfaces
    } finally {
      if (seq === planCtxSeqRef.current) {
        setPlanContextLoading(false);
      }
    }
  }, [activeProjectId, showOsmContext, mvtRevision, reloadId]);

  useEffect(() => {
    if (open) {
      void fetchPlanContext();
    }
    return () => {
      planCtxSeqRef.current += 1;
      planCtxAbortRef.current?.abort();
      planCtxAbortRef.current = null;
    };
  }, [open, fetchPlanContext]);

  const fetchDepthPreview = useCallback(async () => {
    if (!open || !scene || !activeProjectId) return;
    const seq = ++depthReqSeqRef.current;
    depthAbortRef.current?.abort();
    const abortCtrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    depthAbortRef.current = abortCtrl;
    setPreview(LOADING_PREVIEW);

    try {
      const payload: Record<string, any> = {
        project_id: activeProjectId,
        control_mode: controlMode,
        mode: controlMode,
        view_preset: viewPreset,
        scene,
        draw_selection_outline: false,
        scope: baseScopeMode,
        width: PREVIEW_WIDTH,
        height: PREVIEW_HEIGHT,
      };
      if (baseScopeMode === "plot") {
        if (!selectedBasePlotId) {
          throw new Error("请先选择地块，或在总平面上框选范围。");
        }
        payload.plot_id = selectedBasePlotId;
        if (selectedBasePlotName) {
          payload.target_plot_name = selectedBasePlotName;
        }
      } else if (baseScopeMode === "bbox") {
        if (!customBbox) {
          throw new Error("请重新框选白模范围。");
        }
        payload.bbox = customBbox;
      }

      const res = await apiPost<any>(
        "/api/v1/aigc/stage15/depth-preview",
        payload,
        abortCtrl ? { signal: abortCtrl.signal } : undefined,
      );
      if (seq !== depthReqSeqRef.current || abortCtrl?.signal.aborted) return;

      const matchingBbox =
        baseScopeMode !== "bbox" ||
        (customBbox !== null &&
          Array.isArray(res?.focus_bbox) &&
          res.focus_bbox.length === 4 &&
          customBbox.every((n, i) => Math.abs(n - Number(res.focus_bbox[i])) < 1e-7));
      const matchingPlot =
        baseScopeMode !== "plot" ||
        ((!selectedBasePlotId || String(res?.plot_id ?? "") === selectedBasePlotId) &&
          (!selectedBasePlotName || String(res?.plot_name ?? "") === selectedBasePlotName));
      if (
        useStudioStore.getState().activeProjectId !== activeProjectId ||
        res?.project_id !== activeProjectId ||
        res?.scope !== baseScopeMode ||
        res?.control_mode !== controlMode ||
        res?.view_preset !== viewPreset ||
        !matchingBbox ||
        !matchingPlot
      ) {
        throw new Error("返回的白模与当前工程、地块或视角不匹配，请重新选择。");
      }

      const receipt = verifiedScene(
        res,
        scene,
        controlMode === "canny",
        PREVIEW_WIDTH,
        PREVIEW_HEIGHT,
      );
      const previewUrl = String(res.preview_url || res.image_url || "").trim();
      if (!previewUrl) {
        throw new Error("白模预览文件不完整，请重新渲染。");
      }
      const visibleCnt =
        typeof res.visible_count === "number"
          ? res.visible_count
          : typeof res.bldg_count === "number"
            ? res.bldg_count
            : null;
      const intersectingCnt =
        typeof res.intersecting_count === "number"
          ? res.intersecting_count
          : typeof res.metadata?.intersecting_count === "number"
            ? res.metadata.intersecting_count
            : null;
      const centroidCnt =
        typeof res.centroid_inside_count === "number"
          ? res.centroid_inside_count
          : typeof res.metadata?.centroid_inside_count === "number"
            ? res.metadata.centroid_inside_count
            : null;
      const outlineNorm: Array<Array<[number, number]>> = Array.isArray(res.selection_outline_norm)
        ? res.selection_outline_norm
            .filter((ring: any) => Array.isArray(ring) && ring.length >= 3)
            .map((ring: any) => ring.map((pt: any) => [Number(pt[0]), Number(pt[1])] as [number, number]))
        : [];

      setPreview({
        receipt,
        url: appendCacheBust(buildApiUrl(previewUrl, true)),
        loading: false,
        bldgCount: typeof res.bldg_count === "number" ? res.bldg_count : null,
        visibleCount: visibleCnt,
        intersectingCount: intersectingCnt,
        centroidInsideCount: centroidCnt,
        selectionOutlineNorm: outlineNorm,
        width: Number(res.width ?? PREVIEW_WIDTH) || PREVIEW_WIDTH,
        height: Number(res.height ?? PREVIEW_HEIGHT) || PREVIEW_HEIGHT,
        error: null,
      });
    } catch (err: any) {
      if (seq !== depthReqSeqRef.current || abortCtrl?.signal.aborted || err?.name === "AbortError") {
        return;
      }
      setPreview({
        ...EMPTY_PREVIEW,
        loading: false,
        error: err?.message || "白模底图渲染失败，请确认当前工程已导入建筑数据。",
      });
    }
  }, [
    open,
    scene,
    activeProjectId,
    controlMode,
    viewPreset,
    baseScopeMode,
    selectedBasePlotId,
    selectedBasePlotName,
    customBbox,
    reloadId,
  ]);

  useEffect(() => {
    if (open && scene) {
      void fetchDepthPreview();
    }
    return () => {
      depthReqSeqRef.current += 1;
      depthAbortRef.current?.abort();
      depthAbortRef.current = null;
    };
  }, [open, scene, fetchDepthPreview]);

  const activeBaseScopeLabel = useMemo(() => {
    if (baseScopeMode === "bbox") return "自定义框选范围";
    if (baseScopeMode === "all") return "全部研究范围";
    return selectedBasePlotName || "当前地块";
  }, [baseScopeMode, selectedBasePlotName]);

  const effectiveError =
    captureError ??
    (config.phase === "error"
      ? config.error ?? "工程图层读取失败，请重载。"
      : preview.error);
  const effectiveUrl = captureError || config.phase === "error" ? "" : preview.url;
  const effectiveLoading = captureError || config.phase === "error" ? false : preview.loading;

  const canApply =
    !capturing &&
    !captureError &&
    Boolean(scene) &&
    Boolean(preview.receipt?.token) &&
    Boolean(preview.receipt?.effective.buildings) &&
    (preview.bldgCount ?? 0) > 0 &&
    planContext?.dataRevision === preview.receipt?.data_revision;

  const setControlMode = useCallback((mode: WhiteModelControlMode) => {
    if (capturingRef.current) return;
    setCaptureError(null);
    setControlModeState(mode);
  }, []);

  const setViewPreset = useCallback((preset: WhiteModelViewPreset) => {
    if (capturingRef.current) return;
    setCaptureError(null);
    setViewPresetState(preset);
  }, []);

  const setShowRedlineOverlay = useCallback((show: boolean) => {
    if (capturingRef.current) return;
    setCaptureError(null);
    setShowRedlineOverlayState(show);
  }, []);

  const onSelectAllScope = useCallback(() => {
    if (capturingRef.current) return;
    setCaptureError(null);
    setBaseScopeMode("all");
    setCustomBbox(null);
  }, []);

  const onSelectPlotScope = useCallback((plotId: string, plotName: string) => {
    if (capturingRef.current) return;
    setCaptureError(null);
    setBaseScopeMode("plot");
    setSelectedBasePlotId(String(plotId ?? "").trim());
    setSelectedBasePlotName(String(plotName ?? "").trim());
    setCustomBbox(null);
  }, []);

  const onSelectCustomBbox = useCallback((bbox: [number, number, number, number]) => {
    if (capturingRef.current) return;
    setCaptureError(null);
    setBaseScopeMode("bbox");
    setCustomBbox(bbox);
  }, []);

  const layers = useMemo(
    () => ({
      visible: visibleLayers,
      available: preview.receipt?.available,
      ready: Boolean(scene) && Boolean(preview.receipt) && !effectiveError,
      stale:
        Boolean(planContext) &&
        Boolean(preview.receipt) &&
        planContext?.dataRevision !== preview.receipt?.data_revision,
      canApply,
      onChange: (id: WhiteRole, on: boolean) => {
        if (
          capturingRef.current ||
          !open ||
          !scene ||
          !preview.receipt?.available[id] ||
          (id === "water" && controlMode === "canny")
        ) {
          return;
        }
        setCaptureError(null);
        setLayerOverrides({
          key: layerKey,
          visible: { ...visibleLayers, [id]: on },
        });
      },
      reset: () => {
        if (capturingRef.current) return;
        setCaptureError(null);
        setLayerOverrides(null);
      },
      reload: () => {
        if (capturingRef.current) return;
        setCaptureError(null);
        void config.reload();
        setReloadId((n) => n + 1);
      },
      rejectImage: () => {
        setPreview({
          ...EMPTY_PREVIEW,
          loading: false,
          error: "预览图片加载失败，请重载图层。",
        });
      },
    }),
    [
      visibleLayers,
      preview.receipt,
      scene,
      effectiveError,
      planContext,
      canApply,
      open,
      controlMode,
      layerKey,
      config.reload,
    ],
  );

  const applySelection = useCallback(async () => {
    if (capturingRef.current || capturing || !canApply || !activeProjectId) return;
    const captureProjectId = activeProjectId;
    const seq = ++captureSeqRef.current;
    capturingRef.current = true;
    setCapturing(true);
    setCaptureError(null);
    try {
      const effectiveOverrides =
        controlMode === "canny" ? { ...visibleLayers, water: false } : visibleLayers;
      const res = await apiPost<any>("/api/v1/nano-banana/capture-site-base", {
        project_id: captureProjectId,
        scope: baseScopeMode,
        plot_id: baseScopeMode === "plot" ? selectedBasePlotId : null,
        plot_name: baseScopeMode === "plot" ? selectedBasePlotName : null,
        bbox: baseScopeMode === "bbox" ? customBbox : null,
        control_mode: controlMode,
        view_preset: viewPreset,
        draw_selection_outline: showRedlineOverlay,
        layer_overrides: effectiveOverrides,
        include_osm_context: showOsmContext,
      });
      if (
        seq !== captureSeqRef.current ||
        useStudioStore.getState().activeProjectId !== captureProjectId
      ) {
        return;
      }
      if (!res?.project_id || String(res.project_id) !== captureProjectId) {
        throw new Error("返回的基地白模属于其他工程，已拒绝载入，请重试。");
      }
      if (!res?.path || !res?.url) {
        throw new Error("基地白模抓取结果不完整，请重试。");
      }
      const uploadedItem: UploadedMediaItem = {
        project_id: String(res.project_id || captureProjectId),
        view_preset: String(res.view_preset || viewPreset),
        control_mode: String(res.control_mode || controlMode),
        scope: String(res.scope || baseScopeMode),
        kind: "image",
        filename: String(res.filename || "site_base.png"),
        path: String(res.path),
        url: String(res.url),
        width: typeof res.width === "number" ? res.width : undefined,
        height: typeof res.height === "number" ? res.height : undefined,
        has_alpha: typeof res.has_alpha === "boolean" ? res.has_alpha : false,
        size_bytes: typeof res.size_bytes === "number" ? res.size_bytes : undefined,
      };
      setOpen(false);
      onCapturedRef.current(uploadedItem, activeBaseScopeLabel);
    } catch (err) {
      if (seq !== captureSeqRef.current) return;
      const msg = err instanceof Error ? err.message : "基地白模抓取失败，请重试。";
      setCaptureError(msg);
      onErrorRef.current?.(msg);
    } finally {
      if (seq === captureSeqRef.current) {
        capturingRef.current = false;
        setCapturing(false);
      }
    }
  }, [
    capturing,
    canApply,
    activeProjectId,
    baseScopeMode,
    selectedBasePlotId,
    selectedBasePlotName,
    customBbox,
    controlMode,
    viewPreset,
    showRedlineOverlay,
    visibleLayers,
    showOsmContext,
    activeBaseScopeLabel,
  ]);

  const onClose = useCallback(() => {
    if (!capturingRef.current && !capturing) setOpen(false);
  }, [capturing]);

  const modalProps = {
    open,
    onClose,
    planContext,
    planContextLoading,
    onReloadPlanContext: () => {
      if (capturingRef.current) return;
      setCaptureError(null);
      void fetchPlanContext();
    },
    controlMode,
    onChangeControlMode: setControlMode,
    viewPreset,
    onChangeViewPreset: setViewPreset,
    baseScopeMode,
    selectedBasePlotId,
    selectedBasePlotName,
    customBbox,
    onSelectAllScope,
    onSelectPlotScope,
    onSelectCustomBbox,
    depthPreviewUrl: effectiveUrl,
    depthPreviewLoading: effectiveLoading,
    depthPreviewBldgCount: preview.bldgCount,
    depthPreviewVisibleCount: preview.visibleCount,
    depthPreviewIntersectingCount: preview.intersectingCount,
    depthPreviewCentroidInsideCount: preview.centroidInsideCount,
    depthPreviewSelectionOutlineNorm: preview.selectionOutlineNorm,
    depthPreviewWidth: preview.width,
    depthPreviewHeight: preview.height,
    showRedlineOverlay,
    onToggleRedlineOverlay: setShowRedlineOverlay,
    depthPreviewError: effectiveError,
    activeBaseScopeLabel,
    layers,
    onApplyToGeneration: () => {
      void applySelection();
    },
  };

  return {
    open,
    setOpen,
    onClose,
    capturing,
    planContext,
    planContextLoading,
    fetchPlanContext,
    controlMode,
    setControlMode,
    viewPreset,
    setViewPreset,
    baseScopeMode,
    selectedBasePlotId,
    selectedBasePlotName,
    customBbox,
    onSelectAllScope,
    onSelectPlotScope,
    onSelectCustomBbox,
    showRedlineOverlay,
    setShowRedlineOverlay,
    depthPreviewUrl: effectiveUrl,
    depthPreviewLoading: effectiveLoading,
    depthPreviewBldgCount: preview.bldgCount,
    depthPreviewVisibleCount: preview.visibleCount,
    depthPreviewIntersectingCount: preview.intersectingCount,
    depthPreviewCentroidInsideCount: preview.centroidInsideCount,
    depthPreviewSelectionOutlineNorm: preview.selectionOutlineNorm,
    depthPreviewWidth: preview.width,
    depthPreviewHeight: preview.height,
    depthPreviewError: effectiveError,
    activeBaseScopeLabel,
    layers,
    applySelection,
    modalProps,
  };
}
