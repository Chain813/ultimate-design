import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import maplibregl from "maplibre-gl";
import { MapboxOverlay } from "@deck.gl/mapbox";
import { AmbientLight, DirectionalLight, LightingEffect } from "@deck.gl/core";
import { GeoJsonLayer, ScatterplotLayer } from "@deck.gl/layers";
import { HeatmapLayer } from "@deck.gl/aggregation-layers";
import {
  AlertTriangle,
  ArrowRight,
  Box,
  Camera,
  Check,
  ChevronDown,
  ChevronUp,
  Eye,
  Layers,
  Loader2,
  Minus,
  MoreHorizontal,
  Plus,
  Lock,
  PenTool,
  RotateCcw,
  Settings,
  Sliders,
  Sun,
  Trash2,
  Undo2,
  Upload,
  X,
} from "lucide-react";
import { ActionableBlockerCard } from "./ui/ActionableBlockerCard";
import { executeUiAction } from "../utils/uiActionBus";
import { apiUpload, fetchBinaryLayer, getMvtTileUrl } from "../services/apiClient";
import { addVertex, bindBoundaryUndo, canClose, DrawPreview, undoVertex } from "./DrawPreview";
import { FloatingLayerPanel } from "./projectLayers/FloatingLayerPanel";
import { ProjectOverlayPanel } from "./projectLayers/ProjectOverlayPanel";
import { overlayDeckLayers, useProjectOverlays } from "./projectLayers/useProjectOverlays";
import { ProjectLayerPanel } from "./projectLayers/ProjectLayerPanel";
import { classify, noData, valueFor } from "../features/analysis/analysisScene";
import { AnalysisMap } from "../features/analysis/AnalysisMap";
import { HarnessPanel } from "../features/harness/HarnessPanel";
import type { BriefDraft } from "../features/harness/TaskBrief";
import { type HarnessOverlay } from "../features/harness/overlay";
import { attachNativeHarnessOverlay } from "../features/harness/nativeOverlay";
import { useProjectLayers } from "./projectLayers/useProjectLayers";
import { applyMvtStyles, firstDeckGroup, heatRamp, mapLayerPlan, orderedDeckLayers } from "./projectLayers/mapLayerStyle";
import { boundaryUpload, locate, projectFrame, remember } from "../utils/projectCamera";
import { useStudioStore } from "../store/useStudioStore";
import { bcrToPercent, bcrToUnitRatio, percentPointValue } from "../utils/metrics";
import type {
  BinaryLayerPayload,
  FusedPlot,
  GeoJsonFeature,
  SolarSeasonKey,
  SyntaxMetricKey,
} from "../types/api";

export type LayerKey =
  | "boundary"
  | "plots"
  | "buildings"
  | "syntax"
  | "landuse"
  | "roads"
  | "rails"
  | "water"
  | "gvi"
  | "poi"
  | "traffic";

export type MapViewportPadding = Required<NonNullable<maplibregl.JumpToOptions["padding"]>>;

export interface SpatialMap3DProps {
  selectedPlotId?: string | null;
  onSelectPlot?: (plotId: string, plot?: FusedPlot) => void;
  onLockPlot?: (plot: FusedPlot) => void;
  height?: string | number;
  className?: string;
  initialCenter?: [number, number];
  initialZoom?: number;
  initialPitch?: number;
  defaultLayers?: Partial<Record<LayerKey, boolean>>;
  syntaxMetric?: SyntaxMetricKey;
  compactHud?: boolean;
  paused?: boolean;
  viewportPadding?: MapViewportPadding;
  activeLayerPreset?: Partial<Record<LayerKey, boolean>>;
  stageHud?: boolean;
  inspectorControlsTarget?: HTMLElement | null;
  harnessMode?: "docked" | "floating";
  harnessDockTarget?: HTMLElement | null;
  closeHarnessNonce?: number;
  allowDockedHarness?: boolean;
  onHarnessOpenChange?: (open: boolean) => void;
  onOpenInspector?: () => void;
}

const DEFAULT_CENTER: [number, number] = [0, 0];

const STAGE_TOOL = "flex min-h-8 shrink-0 items-center gap-1.5 rounded-full px-2.5 text-xs font-semibold text-[#1d1d1f] hover:bg-black/5 focus-visible:outline-2 focus-visible:outline-[#0071e3] aria-pressed:bg-[#0071e3]/12 aria-expanded:bg-black/5";

// MapboxOverlay has no pause method. Its interleaved Deck instance is attached to
// the map, so only pause its Luma animation loop and keep the Deck layers alive.
type DeckLoop = { start: () => Promise<unknown>; stop: () => void };

function interleavedDeckLoop(map: maplibregl.Map): DeckLoop | undefined {
  return (map as maplibregl.Map & { __deck?: { animationLoop?: DeckLoop } }).__deck?.animationLoop;
}

const FROSTED_HUD_STYLE: React.CSSProperties = {
  background: "rgba(255, 255, 255, 0.86)",
  backdropFilter: "saturate(180%) blur(20px)",
  WebkitBackdropFilter: "saturate(180%) blur(20px)",
  border: "1px solid rgba(15, 23, 42, 0.08)",
  boxShadow: "0 12px 32px rgba(15, 23, 42, 0.08), 0 2px 6px rgba(15, 23, 42, 0.04)",
};

const LAYER_LABELS: Array<{ key: LayerKey; label: string; color: string }> = [
  { key: "boundary", label: "研究红线", color: "#e11d48" },
  { key: "plots", label: "重点地块", color: "#0071e3" },
  { key: "buildings", label: "3D建筑白模", color: "#64748b" },
  { key: "syntax", label: "空间句法路网", color: "#d97706" },
  { key: "landuse", label: "用地现状", color: "#0d9488" },
  { key: "roads", label: "城市路网", color: "#94a3b8" },
  { key: "rails", label: "轨道交通", color: "#475569" },
  { key: "water", label: "水系格局", color: "#0284c7" },
  { key: "gvi", label: "GVI绿视3D柱", color: "#10b981" },
  { key: "poi", label: "POI活力热力", color: "#db2777" },
  { key: "traffic", label: "交通负荷节点", color: "#6366f1" },
];

const SYNTAX_METRICS: Array<{ key: SyntaxMetricKey; label: string; shortLabel: string }> = [
  { key: "int_r400", label: "R400m 步行整合度", shortLabel: "R400m 步行" },
  { key: "int_r800", label: "R800m 街区整合度", shortLabel: "R800m 街区" },
  { key: "int_rn", label: "全局 Rn 整合度", shortLabel: "全局 Rn" },
  { key: "choice_norm", label: "Brandes 穿行度 Choice", shortLabel: "穿行度 Choice" },
];

const SEASON_DECLINATION: Record<SolarSeasonKey, { label: string; declDeg: number }> = {
  winter: { label: "冬至日照", declDeg: -23.44 },
  great_cold: { label: "大寒日照(GB50180)", declDeg: -20.15 },
  equinox: { label: "春/秋分", declDeg: 0.0 },
  summer: { label: "夏至日照", declDeg: 23.44 },
};

const GB_LANDUSE_OPTIONS: Array<{
  code: string;
  label: string;
  color: [number, number, number];
}> = [
  { code: "MIX", label: "商住混合更新 (R/B)", color: [0, 113, 227] },
  { code: "R2", label: "二类居住用地 (R2)", color: [234, 179, 8] },
  { code: "B1B2", label: "商业商务混合 (B1/B2)", color: [225, 29, 72] },
  { code: "B4", label: "文旅微更新 (B4/W)", color: [217, 119, 6] },
  { code: "A3", label: "教育文化公服 (A2/A3)", color: [99, 102, 241] },
  { code: "G1", label: "公园绿地广场 (G1)", color: [16, 185, 129] },
];

function getSolarSpacingCoeff(latDeg: number): number {
  const a = Math.abs(latDeg);
  if (a < 25) return 1.0;
  if (a < 32) return 1.2;
  if (a < 40) return 1.5;
  return 1.75;
}

/**
 * Compute solar directional vector + ambient intensity for active project latitude
 */
function computeSolarLighting(
  hour: number,
  season: SolarSeasonKey,
  latitudeDeg: number
) {
  const latRad = (Math.max(-85, Math.min(85, latitudeDeg)) * Math.PI) / 180;
  const seasonMeta = SEASON_DECLINATION[season] || SEASON_DECLINATION.great_cold;
  const declRad = (seasonMeta.declDeg * Math.PI) / 180;
  const hourAngleRad = ((hour - 12) * 15 * Math.PI) / 180;

  const sinAlt =
    Math.sin(latRad) * Math.sin(declRad) +
    Math.cos(latRad) * Math.cos(declRad) * Math.cos(hourAngleRad);
  const altitude = Math.asin(Math.max(-0.8, Math.min(0.98, sinAlt)));

  const cosAz =
    (Math.sin(declRad) - Math.sin(latRad) * Math.sin(altitude)) /
    Math.max(0.001, Math.cos(latRad) * Math.cos(altitude));
  let azimuth = Math.acos(Math.max(-1, Math.min(1, cosAz)));
  if (hour > 12) {
    azimuth = 2 * Math.PI - azimuth;
  }

  const isDaytime = altitude > 0.03;
  const dirX = -Math.cos(altitude) * Math.sin(azimuth);
  const dirY = -Math.cos(altitude) * Math.cos(azimuth);
  const dirZ = -Math.max(0.2, Math.sin(altitude));

  // Warm golden hour tint vs crisp daylight vs moonlight
  const sunColor: [number, number, number] = !isDaytime
    ? [120, 145, 195]
    : altitude < 0.28
    ? [255, 208, 152]
    : [255, 251, 244];

  const ambientIntensity = isDaytime
    ? 0.58 + 0.34 * Math.sin(altitude)
    : 0.36;
  const directionalIntensity = isDaytime
    ? 1.12 + 0.85 * Math.sin(altitude)
    : 0.45;

  return {
    direction: [dirX, dirY, dirZ] as [number, number, number],
    sunColor,
    ambientIntensity,
    directionalIntensity,
    altitudeDeg: Math.round((altitude * 180) / Math.PI),
    azimuthDeg: Math.round((azimuth * 180) / Math.PI),
    isDaytime,
  };
}

/**
 * Self-contained Apple HIG Light offline vector canvas style so MapLibre never white-screens offline
 */
function buildOfflineAppleHigStyle(): maplibregl.StyleSpecification {
  return {
    version: 8,
    name: "UltimateDESIGN-AppleHIG-Offline",
    sources: {},
    layers: [
      {
        id: "ud-offline-bg",
        type: "background",
        paint: {
          "background-color": "#eef2f6",
        },
      },
    ],
  };
}

/**
 * Compute centroid [lon, lat] of a GeoJSON Polygon/MultiPolygon feature
 */
function getFeatureCentroid(feat?: GeoJsonFeature | null): [number, number] | null {
  if (!feat || !feat.geometry || !feat.geometry.coordinates) return null;
  const { type, coordinates } = feat.geometry;
  let ring: number[][] = [];
  if (type === "Polygon" && Array.isArray(coordinates[0])) {
    ring = coordinates[0];
  } else if (
    type === "MultiPolygon" &&
    Array.isArray(coordinates[0]) &&
    Array.isArray(coordinates[0][0])
  ) {
    ring = coordinates[0][0];
  } else if (type === "Point" && Array.isArray(coordinates)) {
    return [Number(coordinates[0]), Number(coordinates[1])];
  }
  if (!ring.length) return null;
  let sumLon = 0;
  let sumLat = 0;
  let count = 0;
  for (const pt of ring) {
    if (Array.isArray(pt) && pt.length >= 2) {
      sumLon += Number(pt[0]);
      sumLat += Number(pt[1]);
      count += 1;
    }
  }
  return count > 0 ? [sumLon / count, sumLat / count] : null;
}

// Never put late optional-layer results from an old project into the current view.
function useOptionalLayer(layer: "gvi" | "poi" | "traffic", key: string, enabled: boolean) {
  const [entry, setEntry] = useState<{ key: string; payload?: BinaryLayerPayload }>();
  const data = entry?.key === key ? entry.payload : undefined;
  useEffect(() => {
    if (!enabled || data) return;
    let stale = false;
    fetchBinaryLayer(layer).then(payload => {
      if (!stale) setEntry(payload.header.layer === layer ? { key, payload } : { key });
    }).catch(() => {
      if (!stale) setEntry({ key });
    });
    return () => { stale = true; };
  }, [enabled, data, key, layer]);
  const status = data ? (data.header.count > 0 ? "ready" : "empty")
    : !enabled ? "idle" : entry?.key === key ? "failed" : "loading";
  return { data, status };
}

/**
 * Build DepthMapX Blue -> Cyan -> Emerald -> Amber -> Crimson color expression for MapLibre
 */
function buildDepthMapXColorExpression(metric: SyntaxMetricKey): any {
  const maxVal =
    metric === "choice_norm"
      ? 0.45
      : metric === "int_r400"
      ? 2.4
      : metric === "int_r800"
      ? 2.2
      : 1.8;

  const valExpr = ["coalesce", ["to-number", ["get", metric]], 0];
  return [
    "interpolate",
    ["linear"],
    valExpr,
    0,
    "#2563eb", // Low Integration / Choice (Sapphire Blue)
    maxVal * 0.25,
    "#0891b2", // Teal Cyan
    maxVal * 0.5,
    "#10b981", // Emerald
    maxVal * 0.75,
    "#d97706", // Warm Amber
    maxVal,
    "#e11d48", // High Core Integration / Choice (Refined Crimson)
  ];
}

export const SpatialMap3D: React.FC<SpatialMap3DProps> = ({
  selectedPlotId: propSelectedPlotId,
  onSelectPlot,
  onLockPlot,
  height = "100%",
  className = "",
  initialCenter = DEFAULT_CENTER,
  initialZoom = 1,
  initialPitch = 52,
  defaultLayers,
  syntaxMetric: propSyntaxMetric,
  compactHud = false,
  paused = false,
  viewportPadding,
  activeLayerPreset,
  stageHud = false,
  inspectorControlsTarget,
  harnessMode = "floating",
  harnessDockTarget = null,
  closeHarnessNonce = 0,
  allowDockedHarness = false,
  onHarnessOpenChange,
  onOpenInspector,
}) => {
  const {
    activeRoute,
    activeStudio,
    syntaxRun,
    spatialSyntaxSummary: receipt,
    activeProjectId,
    fusedPlots,
    fusedPlotsGeojson,
    massingGeojson,
    boundaryGeojson,
    projectViewport,
    selectedPlotId: storeSelectedPlotId,
    lockedTargetPlot,
    loading: storeLoading,
    mvtRevision,
    showOsmContext,
    setShowOsmContext,
    osmContextMeta,
    mapDrawMode,
    setMapDrawMode,
    syntaxScopePolygon,
    setSyntaxScopePolygon,
    setActiveRoute,
    setSettingsOpen,
    setSelectedPlotId,
    lockTargetPlot,
    updatePlotMassing,
    applyMassingPreset,
    createCustomPlot,
    deleteCustomPlot,
    setInspectorOpen,
    harnessLaunchRequest,
    clearHarnessLaunchRequest,
    harnessDrawerWidth,
    setHarnessDrawerWidth,
    harnessSuspendedForDraw,
    setHarnessSuspendedForDraw,
    pendingMapCamera,
    clearPendingMapCamera,
  } = useStudioStore();

  const effectiveSelectedPlotId = String(
    (propSelectedPlotId !== undefined ? propSelectedPlotId : storeSelectedPlotId) ?? ""
  ).trim() || null;

  const numericHeight = typeof height === "number" ? height : 640;
  const isCompactViewport = compactHud || numericHeight <= 540;

  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const deckOverlayRef = useRef<MapboxOverlay | null>(null);
  const deckReadyRef = useRef(false);
  const pausedRef = useRef(paused);
  const lastSelectionFocusRef = useRef("");
  useLayoutEffect(() => {
    pausedRef.current = paused;
  }, [paused]);
  const [mapLoaded, setMapLoaded] = useState(false);
  const [offlineFallbackActive, setOfflineFallbackActive] = useState(false);
  const [satelliteBasemap, setSatelliteBasemap] = useState(false);
  const satelliteBasemapRef = useRef(false);
  useEffect(() => {
    satelliteBasemapRef.current = satelliteBasemap;
  }, [satelliteBasemap]);
  const [liveFps, setLiveFps] = useState<number>(
    () => (typeof window === "undefined" ? 60 : window.udDesktop?.runtimeConfig?.displayRefreshHz || 60)
  );
  const unlockFpsActive = typeof window !== "undefined" && Boolean(window.udDesktop?.runtimeConfig?.unlockFps);

  // Subtle selection / lock pulse ring feedback on the floating Plot-Inspector Card
  const [selectionPulse, setSelectionPulse] = useState<"select" | "lock" | null>(null);
  const [handoffBusy, setHandoffBusy] = useState(false);
  const [lockFailed, setLockFailed] = useState(false);
  useEffect(() => setLockFailed(false), [activeProjectId, mvtRevision, effectiveSelectedPlotId]);

  // Measure real native refresh cadence (60 / 120 / 144 / 240+ FPS)
  useEffect(() => {
    if (paused) return;
    let rafId = 0;
    let frames = 0;
    let lastTs = performance.now();
    const tick = (now: number) => {
      frames += 1;
      const elapsed = now - lastTs;
      if (elapsed >= 600) {
        setLiveFps(Math.round((frames * 1000) / elapsed));
        frames = 0;
        lastTs = now;
      }
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [paused]);

  const projectLayers = useProjectLayers(activeProjectId, mvtRevision, !paused, activeLayerPreset ?? defaultLayers);
  const projectOverlays = useProjectOverlays(activeProjectId, !paused);
  const [overlayPage, setOverlayPage] = useState(false);
  // Keep local toggles available with an older / unavailable backend.
  const defaults = useMemo<Record<LayerKey, boolean>>(() => ({
    boundary: true,
    plots: true,
    buildings: true,
    syntax: true,
    landuse: true,
    roads: true,
    rails: true,
    water: true,
    gvi: false,
    poi: false,
    traffic: false,
    ...defaultLayers,
    ...activeLayerPreset,
  }), [activeLayerPreset, defaultLayers]);
  const [local, setLocal] = useState<{ id: string; preset: typeof defaults; values: typeof defaults }>();
  const fallback = local?.id === activeProjectId && local.preset === defaults ? local.values : defaults;
  const { styles, visible: configured } = useMemo(
    () => mapLayerPlan(projectLayers.layers, fallback), [projectLayers.layers, fallback]
  );
  const owned = receipt?.project_id === activeProjectId && projectViewport?.project_id === activeProjectId
    && receipt?.project_version === projectViewport?.project_version && receipt?.diagnosis_stamp && receipt.total_segments>0;
  const run = syntaxRun?.project === activeProjectId && syntaxRun.revision === mvtRevision ? syntaxRun : null;
  const live = owned && run?.result && run.result.stamp === receipt?.diagnosis_stamp && activeStudio === "diagnosis"
    ? run.result.data : null;
  const [hiddenRun,hideRun] = useState<symbol>();
  const showLive = !!live && hiddenRun !== run?.id;
  // Never draw the saved, single-color tile on top of a result, or an older solve after failure.
  const stamp = owned && !live && (!run || run.result?.stamp === receipt?.diagnosis_stamp)
    ? String(receipt?.diagnosis_stamp) : "";
  const visibleLayers = useMemo(() => ({ ...configured, syntax: configured.syntax && !!stamp }),
    [configured,stamp]);

  // WYSIWYG 3D white-model shutter capture mode
  const [whiteModelCaptureMode, setWhiteModelCaptureMode] = useState(false);
  const [capturingMapShot, setCapturingMapShot] = useState(false);
  const [captureError, setCaptureError] = useState<string | null>(null);
  const captureSeqRef = useRef(0);

  useEffect(() => {
    if (paused) {
      captureSeqRef.current += 1;
      setWhiteModelCaptureMode(false);
      setCapturingMapShot(false);
      setCaptureError(null);
    }
  }, [paused]);

  useEffect(() => {
    captureSeqRef.current += 1;
    setWhiteModelCaptureMode(false);
    setCapturingMapShot(false);
    setCaptureError(null);
  }, [activeProjectId]);

  useEffect(() => {
    return () => {
      captureSeqRef.current += 1;
    };
  }, []);

  const renderVisibleLayers = useMemo(() => {
    if (!whiteModelCaptureMode) return visibleLayers;
    return {
      ...visibleLayers,
      syntax: false,
      gvi: false,
      poi: false,
      traffic: false,
      landuse: false,
      rails: false,
      buildings: true,
      roads: true,
      water: true,
      boundary: true,
      plots: true,
    };
  }, [visibleLayers, whiteModelCaptureMode]);

  const renderStyles = useMemo(() => {
    if (!whiteModelCaptureMode) return styles;
    return {
      ...styles,
      buildings: styles.buildings
        ? { ...styles.buildings, color: null, rgb: undefined, opacity: 1 }
        : undefined,
      plots: styles.plots
        ? { ...styles.plots, color: null, rgb: undefined, opacity: 1 }
        : undefined,
      roads: styles.roads
        ? { ...styles.roads, color: null, rgb: undefined, opacity: 1 }
        : undefined,
      water: styles.water
        ? { ...styles.water, color: null, rgb: undefined, opacity: 1 }
        : undefined,
    };
  }, [styles, whiteModelCaptureMode]);

  // Solar, Space Syntax, Regulatory Envelope & Interactive Height / Drawing states
  const [solarHour, setSolarHour] = useState<number>(14.5);
  const [solarSeason, setSolarSeason] = useState<SolarSeasonKey>("great_cold");
  const [is3DPitch, setIs3DPitch] = useState<boolean>(initialPitch > 10);
  const [metricChoice,chooseMetric] = useState<{project:string; key:SyntaxMetricKey}>();
  const syntaxMetric = metricChoice?.project === activeProjectId ? metricChoice.key : propSyntaxMetric ?? "int_r400";
  const setSyntaxMetric = (key:SyntaxMetricKey) => chooseMetric({project:activeProjectId,key});
  const liveStyle = useMemo(() => {
    if (!live) return null;
    const values = live.features.map(f => valueFor(syntaxMetric,f.properties[syntaxMetric]))
      .filter((v):v is number => v !== null);
    const bins = classify(syntaxMetric,values);
    const rgba = (hex:string): [number,number,number,number] => {
      const n=parseInt(hex.slice(1),16);
      return [n>>16,(n>>8)&255,n&255,255];
    };
    const colors = bins.map(bin => rgba(bin.color));
    const missing = rgba(noData);
    return { bins, missing:live.features.length-values.length,
      color: (f:any) => {
        const value=valueFor(syntaxMetric,f.properties[syntaxMetric]);
        return value === null ? missing : colors[bins.findIndex(b=>value<=b.max)];
      }
    };
  }, [live,syntaxMetric]);
  const [analysisOwner, openAnalysis] = useState("");
  const analysisKey = JSON.stringify([activeProjectId,mvtRevision,activeRoute]);
  const analysisOpen = !paused && analysisOwner === analysisKey && mapDrawMode === "none";
  const [harnessOwner, openHarness] = useState("");
  const [harnessSection, setHarnessSection] = useState<NonNullable<React.ComponentProps<typeof HarnessPanel>["initialSection"]>>("r0");
  const [harnessSubTab, setHarnessSubTab] = useState<string | undefined>(undefined);
  const [harnessLaunchNonce, setHarnessLaunchNonce] = useState(0);
  const neighborhoodButton = useRef<HTMLButtonElement>(null);
  const [harnessOverlay, setHarnessOverlay] = useState<HarnessOverlay|null>(null);
  const harnessKey = JSON.stringify([activeProjectId,mvtRevision,projectViewport?.project_version,projectViewport?.fit_source,projectViewport?.fit_revision]);
  const briefScope = JSON.stringify([activeProjectId,projectViewport?.fit_source,projectViewport?.fit_revision]);
  const briefDraft = useRef<BriefDraft | null>(null);
  const harnessAvailable = stageHud && (!paused || allowDockedHarness) && mapLoaded && !analysisOpen && mapDrawMode === "none"
    && !!activeProjectId && projectViewport?.project_id === activeProjectId;
  const harnessOpen = harnessAvailable && harnessOwner === harnessKey;
  const harnessButton = useRef<HTMLButtonElement>(null);
  const harnessActive = useRef(false);
  const prevHarnessOpen = useRef(false);
  const lastHarnessTargetRef = useRef<{ section: typeof harnessSection; subTab?: string; projectId: string } | null>(null);
  const suspendedHarnessRef = useRef<{ section: typeof harnessSection; subTab?: string; projectId: string } | null>(null);
  const wasDrawingBoundaryRef = useRef(false);
  const nativeHarness = useRef<ReturnType<typeof attachNativeHarnessOverlay>|null>(null);
  useEffect(() => {
    if (harnessOpen) {
      lastHarnessTargetRef.current = { section: harnessSection, subTab: harnessSubTab, projectId: activeProjectId };
    }
    onHarnessOpenChange?.(harnessOpen);
  }, [harnessOpen, harnessSection, harnessSubTab, activeProjectId, onHarnessOpenChange]);
  useEffect(() => {
    return () => {
      onHarnessOpenChange?.(false);
    };
  }, [onHarnessOpenChange]);
  const prevCloseHarnessNonce = useRef(closeHarnessNonce);
  useEffect(() => {
    if (closeHarnessNonce !== prevCloseHarnessNonce.current) {
      prevCloseHarnessNonce.current = closeHarnessNonce;
      lastHarnessTargetRef.current = null;
      suspendedHarnessRef.current = null;
      openHarness("");
    }
  }, [closeHarnessNonce]);
  useLayoutEffect(()=>{
    harnessActive.current = harnessOpen;
    if (!harnessOwner) briefDraft.current = null;
    else if (!harnessOpen && (!paused || allowDockedHarness)) {
      // A solver refresh invalidates actions, not an unsubmitted same-site brief.
      if (harnessAvailable && briefDraft.current?.scope === briefScope) openHarness(harnessKey);
      else { briefDraft.current = null; openHarness(""); }
    }
  },[harnessOpen,harnessOwner,harnessAvailable,harnessKey,briefScope,paused,allowDockedHarness]);
  useEffect(() => {
    if (!harnessLaunchRequest || !stageHud || (paused && !allowDockedHarness) || !mapLoaded || !activeProjectId || projectViewport?.project_id !== activeProjectId) {
      return;
    }
    setLayerDrawerOpen(false);
    setSolarPopoverOpen(false);
    openAnalysis("");
    if (mapDrawMode !== "none") setMapDrawMode("none");
    setHarnessSection(harnessLaunchRequest.section);
    setHarnessSubTab(harnessLaunchRequest.subTab);
    setHarnessLaunchNonce(harnessLaunchRequest.nonce);
    openHarness(harnessKey);
    if (harnessMode !== "docked") {
      setInspectorOpen?.(false);
    }
    clearHarnessLaunchRequest?.();
  }, [harnessLaunchRequest, stageHud, paused, allowDockedHarness, mapLoaded, activeProjectId, projectViewport, mapDrawMode, setMapDrawMode, harnessKey, harnessMode, setInspectorOpen, clearHarnessLaunchRequest]);
  useEffect(() => {
    if (harnessOpen && !prevHarnessOpen.current && harnessMode !== "docked") {
      setInspectorOpen?.(false);
    }
    prevHarnessOpen.current = harnessOpen;
  }, [harnessOpen, harnessMode, setInspectorOpen]);
  useEffect(()=>{
    const map = mapRef.current;
    if (!map || !harnessOpen) return;
    setHoverPlot(null);
    const native = attachNativeHarnessOverlay(map);
    nativeHarness.current = native;
    return ()=>{
      nativeHarness.current = null;
      native.dispose();
    };
  },[harnessOpen]);
  useEffect(()=>{
    nativeHarness.current?.setOverlay(harnessOverlay);
  },[harnessOpen,harnessOverlay]);
  const [layerDrawerOpen, setLayerDrawerOpen] = useState(false);
  const layerOpener = useRef<HTMLButtonElement>(null);
  const layerPane = stageHud ? "stage" : isCompactViewport ? "compact" : "map";
  const [solarPopoverOpen, setSolarPopoverOpen] = useState(false);
  const [moreToolsOpen, setMoreToolsOpen] = useState(false);
  const [mapContainerWidth, setMapContainerWidth] = useState<number>(800);
  const [showEnvelope, setShowEnvelope] = useState<boolean>(true);
  const [colorByLanduse, setColorByLanduse] = useState<boolean>(false);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const updateWidth = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 0) setMapContainerWidth(rect.width);
    };
    updateWidth();
    const ro = new ResizeObserver(updateWidth);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    if (paused) setMoreToolsOpen(false);
  }, [paused]);

  // Instant 0-latency WebGL height override map while dragging sliders
  const [liveHeightMap, setLiveHeightMap] = useState<
    Record<
      string,
      {
        plot_shape_id?: string;
        solve_mode: "height_driven" | "far_driven";
        effective_height_m: number;
        height_limit_m: number;
        podium_height_m: number;
        setback_m: number;
        planned_bcr: number;
        planned_far: number;
        landuse_code: string;
      }
    >
  >({});
  const [massingOpen, setMassingOpen] = useState<boolean>(false);
  const [savingMassing, setSavingMassing] = useState<boolean>(false);
  const [presetBusy, setPresetBusy] = useState<boolean>(false);
  const [massingToast, setMassingToast] = useState<string>("");

  // Unified mutually exclusive interactive polygon drawing mode ("plot" vs "syntax-scope")
  const drawingMode = mapDrawMode !== "none";
  const isSyntaxScopeDrawing = mapDrawMode === "syntax-scope";
  const drawingBoundary = mapDrawMode === "boundary";
  const [boundaryError,setBoundaryError] = useState("");
  const [drawCoords, setDrawCoords] = useState<Array<[number, number]>>([]);
  const ringReady = useMemo(() => canClose(drawCoords), [drawCoords]);
  const [newPlotName, setNewPlotName] = useState<string>("课程设计新建地块");
  const [newPlotLanduse, setNewPlotLanduse] = useState<string>("MIX");
  const [newPlotHeight, setNewPlotHeight] = useState<number>(24);
  const [drawingBusy, setDrawingBusy] = useState<boolean>(false);
  const drawingModeRef = useRef<boolean>(false);
  drawingModeRef.current = drawingMode && !drawingBusy;

  // Reset in-progress vertices & clear hover tooltip whenever draw mode or active project changes
  useEffect(() => {
    setDrawCoords([]);
    setBoundaryError("");
    if (mapDrawMode !== "none") {
      setHoverPlot(null);
    }
  }, [mapDrawMode, activeProjectId]);

  useEffect(() => {
    if (drawingMode || harnessOpen || analysisOpen) {
      captureSeqRef.current += 1;
      setWhiteModelCaptureMode(false);
      setCapturingMapShot(false);
      setCaptureError(null);
      setMoreToolsOpen(false);
    }
  }, [drawingMode, harnessOpen, analysisOpen]);

  // Suspend/restore Harness automatically across boundary drawing and enforce 2D top-down entry
  useEffect(() => {
    if (drawingBoundary) {
      wasDrawingBoundaryRef.current = true;
      if (
        harnessSuspendedForDraw &&
        !suspendedHarnessRef.current &&
        lastHarnessTargetRef.current?.projectId === activeProjectId
      ) {
        suspendedHarnessRef.current = lastHarnessTargetRef.current;
      }
      const map = mapRef.current;
      if (map && mapLoaded && map.getPitch() > 10) {
        draftPose.current = { projectId: activeProjectId, pitch: map.getPitch(), bearing: map.getBearing() };
        map.jumpTo({ pitch: 0, bearing: 0 });
        setIs3DPitch(false);
      }
      return;
    }

    if (wasDrawingBoundaryRef.current && !drawingBusy) {
      wasDrawingBoundaryRef.current = false;
      if (harnessSuspendedForDraw) {
        setHarnessSuspendedForDraw(false);
      }
      const saved = suspendedHarnessRef.current;
      if (saved && saved.projectId === activeProjectId) {
        suspendedHarnessRef.current = null;
        useStudioStore.getState().requestOpenHarness(saved.section, saved.subTab);
      }
    }
  }, [drawingBoundary, drawingBusy, harnessSuspendedForDraw, activeProjectId, mapLoaded, setHarnessSuspendedForDraw]);

  // Consume external camera requests (from uiActionBus / AI Harness)
  useEffect(() => {
    const map = mapRef.current;
    if (paused || !mapLoaded || !map || !pendingMapCamera) return;
    const { bbox, center, zoom, pitch, bearing } = pendingMapCamera;
    if (bbox && bbox.length === 4 && bbox.every((n) => Number.isFinite(n))) {
      map.fitBounds(
        [[bbox[0], bbox[1]], [bbox[2], bbox[3]]],
        {
          padding: viewportPadding ?? 48,
          pitch: pitch !== undefined ? pitch : map.getPitch(),
          bearing: bearing !== undefined ? bearing : map.getBearing(),
          duration: 680,
          essential: true,
        }
      );
      if (pitch !== undefined) setIs3DPitch(pitch > 10);
    } else {
      map.flyTo({
        ...(center ? { center } : {}),
        ...(zoom !== undefined ? { zoom } : {}),
        ...(pitch !== undefined ? { pitch } : {}),
        ...(bearing !== undefined ? { bearing } : {}),
        duration: 650,
        essential: true,
      });
      if (pitch !== undefined) setIs3DPitch(pitch > 10);
    }
    clearPendingMapCamera();
  }, [paused, mapLoaded, pendingMapCamera, viewportPadding, clearPendingMapCamera]);

  // Boundary draft controls never write GIS data, submit or change the active plot.
  const draftPose = useRef<{ projectId: string; pitch: number; bearing: number } | null>(null);
  useLayoutEffect(() => { draftPose.current = null; }, [activeProjectId, mapDrawMode]);
  const boundaryActive = useCallback(() => {
    const state = useStudioStore.getState();
    return drawingBoundary && !drawingBusy && !pausedRef.current && drawingModeRef.current &&
      state.activeProjectId === activeProjectId && state.mapDrawMode === "boundary";
  }, [activeProjectId, drawingBoundary, drawingBusy]);
  const undoBoundary = useCallback(() => {
    if (!boundaryActive()) return;
    setBoundaryError("");
    setDrawCoords(undoVertex);
  }, [boundaryActive]);
  useLayoutEffect(() => {
    const map = mapRef.current;
    if (paused || !mapLoaded || !map || !drawingBoundary || drawingBusy || !activeProjectId ||
        layerDrawerOpen || solarPopoverOpen) return;
    return bindBoundaryUndo(map, boundaryActive, undoBoundary);
  }, [activeProjectId, boundaryActive, undoBoundary, drawingBoundary, drawingBusy,
    paused, mapLoaded, layerDrawerOpen, solarPopoverOpen]);
  const setBoundaryView = (threeD: boolean) => {
    const map = mapRef.current;
    if (!map || !mapLoaded || !boundaryActive()) return;
    if (!threeD && map.getPitch() > 10) {
      draftPose.current = { projectId: activeProjectId, pitch: map.getPitch(), bearing: map.getBearing() };
    }
    const pose = draftPose.current?.projectId === activeProjectId ? draftPose.current : null;
    // Preserve the current map center, zoom, and every geographic anchor in the draft.
    map.jumpTo({ pitch: threeD ? (pose?.pitch ?? 54) : 0, bearing: threeD ? (pose?.bearing ?? -16) : 0 });
    setIs3DPitch(map.getPitch() > 10);
  };

  // Hover tooltip state
  const [hoverPlot, setHoverPlot] = useState<{
    x: number;
    y: number;
    plot: FusedPlot;
  } | null>(null);

  const layerKey = JSON.stringify([activeProjectId, mvtRevision]);
  const gvi = useOptionalLayer("gvi", layerKey, !paused && renderVisibleLayers.gvi);
  const poi = useOptionalLayer("poi", layerKey, !paused && renderVisibleLayers.poi);
  const traffic = useOptionalLayer("traffic", layerKey, !paused && renderVisibleLayers.traffic);
  const binaryCache = useMemo(() => ({ gvi: gvi.data, poi: poi.data, traffic: traffic.data }),
    [gvi.data, poi.data, traffic.data]);
  const binaryStatus = useMemo(() => ({ gvi: gvi.status, poi: poi.status, traffic: traffic.status }),
    [gvi.status, poi.status, traffic.status]);

  useEffect(() => {
    chooseMetric(undefined);
  }, [propSyntaxMetric,activeProjectId]);

  const syntaxOwner = useMemo(()=>({project:activeProjectId,stamp}),[activeProjectId,stamp]);
  const mvtSettingsRef = useRef({
    syntaxMetric,
    visibleLayers: renderVisibleLayers,
    styles: renderStyles,
    mvtRevision,
    showOsmContext,
    syntaxOwner,
    whiteModelCaptureMode,
  });
  useLayoutEffect(() => {
    mvtSettingsRef.current = {
      syntaxMetric,
      visibleLayers: renderVisibleLayers,
      styles: renderStyles,
      mvtRevision,
      showOsmContext,
      syntaxOwner,
      whiteModelCaptureMode,
    };
  }, [syntaxMetric, renderVisibleLayers, renderStyles, mvtRevision, showOsmContext, syntaxOwner, whiteModelCaptureMode]);

  const syncSatelliteBasemap = useCallback((map: maplibregl.Map, enabled: boolean) => {
    const imgLayerId = "ud-basemap-satellite-img";
    const lblLayerId = "ud-basemap-satellite-lbl";
    const imgSrcId = "ud-basemap-satellite-src";
    const lblSrcId = "ud-basemap-satellite-lbl-src";
    const vis = enabled ? "visible" : "none";
    const beforeId = map.getLayer("ud-layer-water") ? "ud-layer-water" : undefined;
    try {
      if (!map.getSource(imgSrcId)) {
        if (!enabled) return;
        let savedToken = "";
        try {
          savedToken = window.localStorage.getItem("ud_tianditu_tk")?.trim() || "";
        } catch {
          // Map rendering must also work when browser storage is unavailable.
        }
        const tk = savedToken || String((import.meta as any).env?.VITE_TIANDITU_TK || "").trim();
        const imgTiles = tk
          ? [
              `https://t0.tianditu.gov.cn/DataServer?T=img_w&x={x}&y={y}&l={z}&tk=${encodeURIComponent(tk)}`,
              `https://t1.tianditu.gov.cn/DataServer?T=img_w&x={x}&y={y}&l={z}&tk=${encodeURIComponent(tk)}`,
              `https://t2.tianditu.gov.cn/DataServer?T=img_w&x={x}&y={y}&l={z}&tk=${encodeURIComponent(tk)}`,
            ]
          : [
              "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
            ];
        map.addSource(imgSrcId, {
          type: "raster",
          tiles: imgTiles,
          tileSize: 256,
          maxzoom: 18,
          attribution: tk ? "© 天地图 Tianditu" : "© Esri World Imagery (WGS-84)",
        });
        map.addLayer(
          {
            id: imgLayerId,
            type: "raster",
            source: imgSrcId,
            paint: { "raster-opacity": 0.92 },
          },
          beforeId
        );
        if (tk && !map.getSource(lblSrcId)) {
          map.addSource(lblSrcId, {
            type: "raster",
            tiles: [
              `https://t0.tianditu.gov.cn/DataServer?T=cia_w&x={x}&y={y}&l={z}&tk=${encodeURIComponent(tk)}`,
              `https://t1.tianditu.gov.cn/DataServer?T=cia_w&x={x}&y={y}&l={z}&tk=${encodeURIComponent(tk)}`,
            ],
            tileSize: 256,
            maxzoom: 18,
          });
          map.addLayer(
            {
              id: lblLayerId,
              type: "raster",
              source: lblSrcId,
              paint: { "raster-opacity": 0.88 },
            },
            beforeId
          );
        }
      } else {
        if (map.getLayer(imgLayerId)) map.setLayoutProperty(imgLayerId, "visibility", vis);
        if (map.getLayer(lblLayerId)) map.setLayoutProperty(lblLayerId, "visibility", vis);
      }
    } catch {
      // Style may still be transitioning
    }
  }, []);

  // Mount MVT sources once per project/revision. Layer changes only update the existing style.
  const attachLocalMvtLayers = useCallback(
    (map: maplibregl.Map, styleOnly = false) => {
      const {
        syntaxMetric,
        visibleLayers,
        styles,
        mvtRevision: rev,
        showOsmContext: incOsm,
        whiteModelCaptureMode: captureWhite,
      } = mvtSettingsRef.current;
      const mvtConfigs: Array<{
        sourceId: string;
        layerName: string;
        layerSpec: maplibregl.LayerSpecification;
        visibilityKey: LayerKey;
      }> = [
        {
          sourceId: "ud-mvt-water",
          layerName: "water",
          visibilityKey: "water",
          layerSpec: {
            id: "ud-layer-water",
            type: "fill",
            source: "ud-mvt-water",
            "source-layer": "water",
            paint: {
              "fill-color": captureWhite ? "#dbeafe" : "#93c5fd",
              "fill-opacity": 0.72,
            },
          },
        },
        {
          sourceId: "ud-mvt-landuse",
          layerName: "landuse",
          visibilityKey: "landuse",
          layerSpec: {
            id: "ud-layer-landuse",
            type: "fill",
            source: "ud-mvt-landuse",
            "source-layer": "landuse",
            paint: {
              "fill-color": [
                "coalesce",
                ["get", "color"],
                ["get", "Color"],
                "#bbf7d0",
              ] as any,
              "fill-opacity": 0.38,
            },
          },
        },
        {
          sourceId: "ud-mvt-roads",
          layerName: "roads",
          visibilityKey: "roads",
          layerSpec: {
            id: "ud-layer-roads",
            type: "line",
            source: "ud-mvt-roads",
            "source-layer": "roads",
            paint: {
              "line-color": captureWhite
                ? "#cbd5e1"
                : ([
                    "case",
                    ["==", ["get", "data_source"], "osm_context"],
                    "#cbd5e1",
                    "#64748b",
                  ] as any),
              "line-width": [
                "interpolate",
                ["linear"],
                ["zoom"],
                11,
                0.8,
                15,
                2.4,
              ] as any,
              "line-opacity": [
                "case",
                ["==", ["get", "data_source"], "osm_context"],
                0.55,
                0.82,
              ] as any,
            },
          },
        },
        {
          sourceId: "ud-mvt-rails",
          layerName: "rails",
          visibilityKey: "rails",
          layerSpec: {
            id: "ud-layer-rails",
            type: "line",
            source: "ud-mvt-rails",
            "source-layer": "rails",
            paint: {
              "line-color": "#475569",
              "line-width": 1.9,
              "line-dasharray": [3, 2],
            },
          },
        },
        {
          sourceId: "ud-mvt-syntax",
          layerName: "road_syntax_v2",
          visibilityKey: "syntax",
          layerSpec: {
            id: "ud-layer-syntax",
            type: "line",
            source: "ud-mvt-syntax",
            "source-layer": "road_syntax_v2",
            paint: {
              "line-color": buildDepthMapXColorExpression(syntaxMetric),
              "line-width": [
                "interpolate",
                ["linear"],
                ["zoom"],
                11,
                1.5,
                15,
                4.0,
              ] as any,
              "line-opacity": 0.9,
            },
          },
        },
        {
          sourceId: "ud-mvt-buildings",
          layerName: "buildings",
          visibilityKey: "buildings",
          layerSpec: {
            id: "ud-layer-buildings-osm",
            type: "fill-extrusion",
            source: "ud-mvt-buildings",
            "source-layer": "buildings",
            filter: ["==", ["get", "data_source"], "osm_context"] as any,
            paint: {
              "fill-extrusion-color": captureWhite ? "#f1f5f9" : "#e2e8f0",
              "fill-extrusion-height": [
                "case",
                [">", ["to-number", ["get", "height_m"], 0], 0],
                ["to-number", ["get", "height_m"], 12],
                [">", ["to-number", ["get", "floor"], 0], 0],
                ["*", ["to-number", ["get", "floor"], 3], 3.2],
                12,
              ] as any,
              "fill-extrusion-base": 0,
              "fill-extrusion-opacity": captureWhite ? 0.72 : 0.48,
            },
          },
        },
        {
          sourceId: "ud-mvt-buildings",
          layerName: "buildings",
          visibilityKey: "buildings",
          layerSpec: {
            id: "ud-layer-buildings",
            type: "fill-extrusion",
            source: "ud-mvt-buildings",
            "source-layer": "buildings",
            filter: ["!=", ["get", "data_source"], "osm_context"] as any,
            paint: {
              "fill-extrusion-color": captureWhite
                ? "#f8fafc"
                : ([
                    "case",
                    [
                      "any",
                      ["==", ["get", "is_historical"], true],
                      ["==", ["get", "is_historical"], 1],
                      ["==", ["get", "is_historical"], "1"],
                    ],
                    "#d97706",
                    [
                      "interpolate",
                      ["linear"],
                      [
                        "case",
                        [">", ["to-number", ["get", "height_m"], 0], 0],
                        ["to-number", ["get", "height_m"], 12],
                        [">", ["to-number", ["get", "floor"], 0], 0],
                        ["*", ["to-number", ["get", "floor"], 3], 3.2],
                        12,
                      ],
                      0,
                      "#e2e8f0",
                      24,
                      "#cbd5e1",
                      60,
                      "#93c5fd",
                      110,
                      "#3b82f6",
                    ],
                  ] as any),
              "fill-extrusion-height": [
                "case",
                [">", ["to-number", ["get", "height_m"], 0], 0],
                ["to-number", ["get", "height_m"], 12],
                [">", ["to-number", ["get", "floor"], 0], 0],
                ["*", ["to-number", ["get", "floor"], 3], 3.2],
                12,
              ] as any,
              "fill-extrusion-base": 0,
              "fill-extrusion-opacity": captureWhite ? 0.96 : 0.88,
            },
          },
        },
      ];

      if (styleOnly) {
        applyMvtStyles(map, mvtConfigs, styles, visibleLayers);
        return;
      }
      const firstDeckLayerId = firstDeckGroup(map);
      for (const cfg of mvtConfigs) {
        if (!map.getSource(cfg.sourceId)) {
          map.addSource(cfg.sourceId, {
            type: "vector",
            tiles: [getMvtTileUrl(cfg.layerName, rev, incOsm, mvtSettingsRef.current.syntaxOwner)],
            minzoom: 9,
            maxzoom: 18,
          });
        }
        if (!map.getLayer(cfg.layerSpec.id)) {
          map.addLayer(
            {
              ...cfg.layerSpec,
              layout: {
                visibility: visibleLayers[cfg.visibilityKey] ? "visible" : "none",
              },
            } as any,
            firstDeckLayerId
          );
        }
      }
      applyMvtStyles(map, mvtConfigs, styles, visibleLayers);
    },
    []
  );

  // Initialize MapLibre GL + Deck.GL MapboxOverlay + ResizeObserver
  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const isOfflineEnv =
      typeof navigator !== "undefined" && navigator.onLine === false;

    const map = new maplibregl.Map({
      container: containerRef.current,
      style: isOfflineEnv
        ? buildOfflineAppleHigStyle()
        : "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
      center: initialCenter,
      zoom: initialZoom,
      pitch: initialPitch,
      maxPitch: 82,
      bearing: -14,
      attributionControl: false,
      canvasContextAttributes: { preserveDrawingBuffer: true, antialias: true },
    });

    if (isOfflineEnv) {
      setOfflineFallbackActive(true);
    }

    const deckOverlay = new MapboxOverlay({
      interleaved: true,
      layers: [],
      onLoad: () => {
        if (mapRef.current !== map) return;
        deckReadyRef.current = true;
        if (pausedRef.current) interleavedDeckLoop(map)?.stop();
      },
    });

    map.addControl(deckOverlay as any);
    if (!stageHud) {
      map.addControl(
        new maplibregl.NavigationControl({ visualizePitch: true }),
        "bottom-right"
      );
    }
    if (viewportPadding && !pausedRef.current) map.setPadding(viewportPadding);

    let fallbackTriggered = isOfflineEnv;
    map.on("error", (ev: any) => {
      const msg = String(ev?.error?.message || "");
      if (
        !fallbackTriggered &&
        (msg.includes("cartocdn") ||
          msg.includes("Failed to fetch") ||
          msg.includes("ERR_"))
      ) {
        fallbackTriggered = true;
        setOfflineFallbackActive(true);
        map.setStyle(buildOfflineAppleHigStyle());
        map.once("styledata", () => {
          attachLocalMvtLayers(map);
          setMapLoaded(true);
        });
      }
    });

    map.on("load", () => {
      attachLocalMvtLayers(map);
      setMapLoaded(true);
    });

    map.on("click", (e: maplibregl.MapMouseEvent) => {
      if (pausedRef.current || !drawingModeRef.current) return;
      if (e.originalEvent && e.originalEvent.button !== 0 && useStudioStore.getState().mapDrawMode === "boundary") return;
      const { lng, lat } = e.lngLat;
      setDrawCoords(prev => addVertex(prev, lng, lat));
    });

    let rafResize = 0;
    const resizeObserver =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => {
            cancelAnimationFrame(rafResize);
            rafResize = requestAnimationFrame(() => {
              if (!pausedRef.current) mapRef.current?.resize();
            });
          })
        : null;
    resizeObserver?.observe(containerRef.current);

    mapRef.current = map;
    deckOverlayRef.current = deckOverlay;

    return () => {
      cancelAnimationFrame(rafResize);
      resizeObserver?.disconnect();
      map.remove();
      mapRef.current = null;
      deckOverlayRef.current = null;
      deckReadyRef.current = false;
    };
  }, []);

  useLayoutEffect(() => {
    const map = mapRef.current;
    if (!map || !stageHud) return;
    if (paused) {
      map.stop();
      if (deckReadyRef.current) interleavedDeckLoop(map)?.stop();
    } else {
      if (deckReadyRef.current) void interleavedDeckLoop(map)?.start();
      map.triggerRepaint();
    }
  }, [paused, stageHud]);

  useLayoutEffect(() => {
    const map = mapRef.current;
    if (!map || paused || !viewportPadding) return;
    map.resize();
    const current = map.getPadding();
    if (
      current.top !== viewportPadding.top ||
      current.bottom !== viewportPadding.bottom ||
      current.left !== viewportPadding.left ||
      current.right !== viewportPadding.right
    ) {
      map.setPadding(viewportPadding);
    }
  }, [paused, viewportPadding]);

  useEffect(() => {
    if (paused) {
      setHoverPlot(null);
      setSelectionPulse(null);
    }
  }, [paused]);

  const mvtSyncSigRef = useRef(`${activeProjectId}:${mvtRevision}:${showOsmContext ? 1 : 0}`);
  const syntaxStampRef = useRef(stamp);
  useEffect(() => {
    const map = mapRef.current;
    const nextSig = `${activeProjectId}:${mvtRevision}:${showOsmContext ? 1 : 0}`;
    if (!map || !mapLoaded) return;
    const newStamp = syntaxStampRef.current !== stamp;
    syntaxStampRef.current = stamp;
    if (mvtSyncSigRef.current === nextSig) {
      if (newStamp && stamp) {
        const saved = map.getSource("ud-mvt-syntax") as maplibregl.VectorTileSource | undefined;
        saved?.setTiles([getMvtTileUrl("road_syntax_v2",mvtRevision,showOsmContext,syntaxOwner)]);
      }
      return;
    }
    mvtSyncSigRef.current = nextSig;
    const layerIds = [
      "ud-layer-water",
      "ud-layer-landuse",
      "ud-layer-roads",
      "ud-layer-rails",
      "ud-layer-syntax",
      "ud-layer-buildings-osm",
      "ud-layer-buildings",
    ];
    const sourceIds = [
      "ud-mvt-water",
      "ud-mvt-landuse",
      "ud-mvt-roads",
      "ud-mvt-rails",
      "ud-mvt-syntax",
      "ud-mvt-buildings",
    ];
    layerIds.forEach((lid) => {
      if (map.getLayer(lid)) map.removeLayer(lid);
    });
    sourceIds.forEach((sid) => {
      if (map.getSource(sid)) map.removeSource(sid);
    });
    attachLocalMvtLayers(map);
  }, [activeProjectId, mvtRevision, showOsmContext, mapLoaded, attachLocalMvtLayers, stamp, syntaxOwner]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapLoaded) return;
    syncSatelliteBasemap(map, satelliteBasemap && !whiteModelCaptureMode);
  }, [satelliteBasemap, whiteModelCaptureMode, mapLoaded, syncSatelliteBasemap]);

  const frame = useMemo(() => projectFrame(activeProjectId,projectViewport), [activeProjectId,projectViewport]);
  const lastFrame = useRef("");
  useEffect(() => {
    const map = mapRef.current;
    if (paused || !map || !mapLoaded) return;
    const signature = JSON.stringify([activeProjectId,frame?.token]);
    if (lastFrame.current !== signature) {
      if (frame) locate(map,frame,stageHud,initialPitch);
      else map.jumpTo({center:[0,0],zoom:1,pitch:0,bearing:0});
      setIs3DPitch(map.getPitch()>10);
      lastFrame.current = signature;
    }
    if (!frame) return;
    const onMoveEnd = () => {
      const state = useStudioStore.getState();
      if (pausedRef.current || state.activeProjectId !== frame.id || state.projectViewport !== projectViewport) return;
      setIs3DPitch(map.getPitch()>10);
      if (stageHud && !harnessOpen) remember(map,frame);
    };
    map.on("moveend",onMoveEnd);
    return () => { map.off("moveend",onMoveEnd); };
  }, [activeProjectId,frame,projectViewport,mapLoaded,initialPitch,stageHud,paused,harnessOpen]);

  // Adjust paint, visibility and in-stack order without replacing MVT sources.
  // Skip redundant re-application when resuming from `paused` if inputs have not changed.
  const lastMvtStyleRef = useRef<{
    map: unknown;
    styles: unknown;
    visibleLayers: unknown;
    syntaxMetric: unknown;
    whiteModelCaptureMode: boolean;
    attach: unknown;
  } | null>(null);
  useEffect(() => {
    const map = mapRef.current;
    if (paused || !map || !mapLoaded) return;
    const prev = lastMvtStyleRef.current;
    if (
      prev &&
      prev.map === map &&
      prev.styles === renderStyles &&
      prev.visibleLayers === renderVisibleLayers &&
      prev.syntaxMetric === syntaxMetric &&
      prev.whiteModelCaptureMode === whiteModelCaptureMode &&
      prev.attach === attachLocalMvtLayers
    ) {
      return;
    }
    lastMvtStyleRef.current = {
      map,
      styles: renderStyles,
      visibleLayers: renderVisibleLayers,
      syntaxMetric,
      whiteModelCaptureMode,
      attach: attachLocalMvtLayers,
    };
    attachLocalMvtLayers(map, true);
  }, [renderStyles, renderVisibleLayers, syntaxMetric, whiteModelCaptureMode, mapLoaded, paused, attachLocalMvtLayers]);

  // Smooth camera flyTo + inspector feedback pulse when selectedPlotId changes
  const canFocusSelection = !paused && (!stageHud || mapLoaded);
  useEffect(() => {
    if (!effectiveSelectedPlotId) {
      lastSelectionFocusRef.current = "";
      return;
    }
    if (!canFocusSelection) return;
    const selectionKey = `${activeProjectId}:${effectiveSelectedPlotId}`;
    if (selectionKey === lastSelectionFocusRef.current) return;
    setSelectionPulse("select");
    const pulseTimer = window.setTimeout(() => {
      setSelectionPulse((cur) => (cur === "select" ? null : cur));
    }, 620);

    const map = mapRef.current;
    if (map) {
      let targetCoord: [number, number] | null = null;
      const plotMeta = fusedPlots.find(
        (p) => String(p.plot_id) === String(effectiveSelectedPlotId)
      );
      if (plotMeta?.lon && plotMeta?.lat) {
        targetCoord = [Number(plotMeta.lon), Number(plotMeta.lat)];
      } else if (plotMeta?.centroid && plotMeta.centroid.length === 2) {
        targetCoord = [Number(plotMeta.centroid[0]), Number(plotMeta.centroid[1])];
      } else if (fusedPlotsGeojson?.features) {
        const feat = fusedPlotsGeojson.features.find(
          (f) =>
            String(f.properties?.plot_id ?? f.properties?.id ?? f.id) ===
            String(effectiveSelectedPlotId)
        );
        targetCoord = getFeatureCentroid(feat);
      }

      if (targetCoord && Number.isFinite(targetCoord[0]) && Number.isFinite(targetCoord[1])) {
        lastSelectionFocusRef.current = selectionKey;
        map.flyTo({
          center: targetCoord,
          zoom: Math.max(map.getZoom(), 14.9),
          pitch: is3DPitch ? Math.max(map.getPitch(), 50) : 0,
          curve: 1.32,
          duration: 780,
          essential: true,
        });
      }
    }

    return () => window.clearTimeout(pulseTimer);
  }, [effectiveSelectedPlotId, fusedPlots, fusedPlotsGeojson, is3DPitch, canFocusSelection, stageHud, activeProjectId]);

  // Lookup plot metrics by plot_id
  const plotByIdMap = useMemo(() => {
    const m = new Map<string, FusedPlot>();
    fusedPlots.forEach((p) => {
      if (p.plot_id != null && String(p.plot_id).trim()) m.set(String(p.plot_id), p);
    });
    return m;
  }, [fusedPlots]);

  // Convert binary Float32Array payload into structured point array for Deck.GL
  const buildBinaryPoints = useCallback((payload?: BinaryLayerPayload) => {
    if (!payload || !payload.data || payload.header.count <= 0) return [];
    const { count, stride, fields } = payload.header;
    const lonIdx = Math.max(0, fields.indexOf("lon"));
    const latIdx = Math.max(1, fields.indexOf("lat"));
    const valIdx = fields.length > 2 ? 2 : 0;
    const pts: Array<{ position: [number, number]; value: number; aux: number }> = [];
    const arr = payload.data;
    const maxItems = Math.min(count, Math.floor(arr.length / Math.max(1, stride)));
    for (let i = 0; i < maxItems; i++) {
      const base = i * stride;
      const lon = arr[base + lonIdx];
      const lat = arr[base + latIdx];
      if (!Number.isFinite(lon) || !Number.isFinite(lat)) continue;
      pts.push({
        position: [lon, lat],
        value: arr[base + valIdx] ?? 0.5,
        aux: stride > 3 ? arr[base + 3] : 0.5,
      });
    }
    return pts;
  }, []);

  const activeLatitude = projectViewport?.latitude ?? 0;
  const solarState = useMemo(
    () => computeSolarLighting(solarHour, solarSeason, activeLatitude),
    [solarHour, solarSeason, activeLatitude]
  );

  const liveHeightSignature = useMemo(() => JSON.stringify(liveHeightMap), [liveHeightMap]);

  const onSelectPlotRef = useRef(onSelectPlot);
  useLayoutEffect(() => {
    onSelectPlotRef.current = onSelectPlot;
  }, [onSelectPlot]);

  const deckLayerInputs = [
    projectOverlays.projectId,
    projectOverlays.revision,
    projectOverlays.layers,
    projectOverlays.shapes,
    live, liveStyle, showLive,
    renderVisibleLayers,
    renderStyles,
    whiteModelCaptureMode,
    boundaryGeojson,
    fusedPlotsGeojson,
    massingGeojson,
    effectiveSelectedPlotId,
    lockedTargetPlot,
    binaryCache,
    solarState,
    showEnvelope,
    colorByLanduse,
    liveHeightMap,
    liveHeightSignature,
    drawingMode,
    mapDrawMode,
    syntaxScopePolygon,
    plotByIdMap,
    buildBinaryPoints,
    setSelectedPlotId,
  ] as const;
  const appliedDeckLayers = useRef<{ overlay: MapboxOverlay; inputs: typeof deckLayerInputs } | null>(null);
  const deckOwner = useRef(activeProjectId);
  useLayoutEffect(() => {
    if (deckOwner.current !== activeProjectId) {
      // A plot ID may be reused by another city.
      setLiveHeightMap({});
      setMassingToast("");
      setMassingOpen(false);
      setHoverPlot(null);
      // A hidden map can outlive a workspace: retire old render objects before the next paint.
      deckOverlayRef.current?.setProps({ layers: [] });
      appliedDeckLayers.current = null;
      deckOwner.current = activeProjectId;
    }
  }, [activeProjectId]);

  // Build Deck.GL interleaved layers + GPU LightingEffect only when inputs changed.
  useEffect(() => {
    const overlay = deckOverlayRef.current;
    if (!overlay || paused) return;
    const applied = appliedDeckLayers.current;
    if (
      applied?.overlay === overlay &&
      deckLayerInputs.every((value, index) => Object.is(value, applied.inputs[index]))
    ) return;

    const layers: any[] = [];
    const plotRgb = renderStyles.plots?.rgb;
    // 1. Study Scope Red Boundary Layer
    if (renderVisibleLayers.boundary && boundaryGeojson?.features?.length) {
      layers.push(
        new GeoJsonLayer({
          id: "ud-deck-boundary",
          data: boundaryGeojson as any,
          filled: false,
          stroked: true,
          lineWidthMinPixels: 2.4,
          getLineColor: [...(renderStyles.boundary?.rgb ?? [225, 29, 72]), 225],
          opacity: renderStyles.boundary?.opacity ?? 1,
          pickable: false,
        })
      );
    }

    // 2. Interactive Parametric Plots Layer (Custom Height + Landuse Coloring + Live Drag)
    if (renderVisibleLayers.plots && fusedPlotsGeojson?.features?.length) {
      layers.push(
        new GeoJsonLayer({
          id: "ud-deck-fused-plots",
          opacity: renderStyles.plots?.opacity ?? 1,
          data: fusedPlotsGeojson as any,
          pickable: !drawingMode && !whiteModelCaptureMode,
          stroked: true,
          filled: true,
          extruded: true,
          wireframe: !whiteModelCaptureMode,
          lineWidthMinPixels: whiteModelCaptureMode ? 1.2 : 2,
          transitions: {
            getElevation: { duration: 240 },
            getFillColor: { duration: 220 },
          },
          getElevation: (f: any) => {
            const props = f?.properties || {};
            const pid = String(props.plot_id ?? props.id ?? f?.id ?? "");
            const live = liveHeightMap[pid];
            if (live) {
              return Math.max(3, live.podium_height_m || live.effective_height_m || 12);
            }
            const effH = Number(
              props.effective_height_m ??
                props.custom_height_m ??
                props.existing_height_m ??
                0
            );
            if (effH > 0) {
              const podH = Number(props.podium_height_m ?? effH);
              return Math.max(3, Math.min(effH, podH));
            }
            const isSelected = pid === String(effectiveSelectedPlotId || "");
            const isLocked = !!pid && pid === String(lockedTargetPlot?.plot_id ?? "");
            return isLocked ? 22 : isSelected ? 17 : 9;
          },
          getFillColor: (f: any) => {
            if (whiteModelCaptureMode) return [248, 250, 252, 255];
            const props = f?.properties || {};
            const pid = String(props.plot_id ?? props.id ?? f?.id ?? "");
            const live = liveHeightMap[pid];
            const luCode = live?.landuse_code || props.landuse_code || "MIX";
            const effH = live?.effective_height_m ?? Number(props.effective_height_m || 12);
            const limH = live?.height_limit_m ?? Number(props.height_limit_m || 24);
            const exceeded = effH > limH + 0.05;
            const isLocked = !!pid && pid === String(lockedTargetPlot?.plot_id ?? "");
            const isSelected = pid === String(effectiveSelectedPlotId || "");
            if (exceeded) return [225, 29, 72, 180]; // Height limit warning Crimson
            if (plotRgb && !isLocked && !isSelected) return [...plotRgb, colorByLanduse ? 140 : 84];
            if (colorByLanduse) {
              const foundLu = GB_LANDUSE_OPTIONS.find((o) => o.code === luCode);
              const rgb = foundLu ? foundLu.color : [0, 113, 227];
              return [rgb[0], rgb[1], rgb[2], isSelected || isLocked ? 205 : 140];
            }
            if (isLocked) return [16, 185, 129, 185]; // Emerald locked target plot
            if (isSelected) return [0, 113, 227, 175]; // Apple HIG Accent Blue selected plot
            return [0, 113, 227, 84];
          },
          getLineColor: (f: any) => {
            if (whiteModelCaptureMode) return [148, 163, 184, 185];
            const props = f?.properties || {};
            const pid = String(props.plot_id ?? props.id ?? f?.id ?? "");
            const live = liveHeightMap[pid];
            const effH = live?.effective_height_m ?? Number(props.effective_height_m || 12);
            const limH = live?.height_limit_m ?? Number(props.height_limit_m || 24);
            if (effH > limH + 0.05) return [190, 18, 60, 255];
            const isLocked = !!pid && pid === String(lockedTargetPlot?.plot_id ?? "");
            const isSelected = pid === String(effectiveSelectedPlotId || "");
            if (isLocked) return [5, 150, 105, 255];
            if (isSelected) return [0, 113, 227, 255];
            return [...(plotRgb ?? [30, 64, 175]), 165];
          },
          updateTriggers: {
            getFillColor: [
              whiteModelCaptureMode,
              renderStyles.plots?.color,
              effectiveSelectedPlotId,
              lockedTargetPlot?.plot_id,
              colorByLanduse,
              liveHeightSignature,
            ],
            getLineColor: [
              whiteModelCaptureMode,
              renderStyles.plots?.color,
              effectiveSelectedPlotId,
              lockedTargetPlot?.plot_id,
              liveHeightSignature,
            ],
            getElevation: [
              effectiveSelectedPlotId,
              lockedTargetPlot?.plot_id,
              liveHeightSignature,
            ],
          },
          onHover: (info: any) => {
            if (pausedRef.current) return;
            if (!info?.object || drawingMode || harnessActive.current) {
              setHoverPlot(null);
              return;
            }
            const props = info.object.properties || {};
            const pid = String(props.plot_id ?? props.id ?? info.object.id ?? "");
            const mergedPlot: FusedPlot = {
              plot_id: pid,
              name: props.name || pid,
              area_m2: Number(props.area_m2 || props.shape_area || 0),
              bldg_count: Number(props.bldg_count ?? NaN),
              bcr: Number(props.bcr ?? NaN),
              far: Number(props.far ?? NaN),
              avg_floor: Number(props.avg_floor ?? NaN),
              poi_density: Number(props.poi_density ?? NaN),
              gvi_mean: Number(props.gvi_mean ?? NaN),
              svf_mean: Number(props.svf_mean ?? NaN),
              syntax_int_mean: Number(props.syntax_int_mean ?? NaN),
              mpi_score: Number.isFinite(props.mpi_score) ? props.mpi_score : undefined,
              effective_height_m: Number(props.effective_height_m || 12),
              height_limit_m: Number(props.height_limit_m || 24),
              ...(plotByIdMap.get(pid) || {}),
            };
            setHoverPlot({
              x: info.x,
              y: info.y,
              plot: mergedPlot,
            });
          },
          onClick: (info: any) => {
            if (pausedRef.current || drawingMode || harnessActive.current || !info?.object) return;
            const props = info.object.properties || {};
            const pid = String(props.plot_id ?? props.id ?? info.object.id ?? "");
            if (!pid) return;
            const plotObj = plotByIdMap.get(pid) || (props as FusedPlot);
            setSelectedPlotId(pid);
            onSelectPlotRef.current?.(pid, plotObj);
          },
        })
      );
    }

    // 2B. Stepped Tower Massing Layer (above podium) + Regulatory Height Limit Envelope Box
    if (renderVisibleLayers.plots && massingGeojson?.features?.length) {
      const towerFeatures = massingGeojson.features.filter((ft: any) => {
        const pid = String(ft?.properties?.plot_id ?? "");
        const live = liveHeightMap[pid];
        if (ft?.properties?.tier !== "tower") return false;
        const effH = live ? live.effective_height_m : Number(ft?.properties?.height_m || 0);
        const podH = live ? live.podium_height_m : Number(ft?.properties?.base_height_m || 0);
        return effH > podH + 1.0;
      });
      if (towerFeatures.length > 0) {
        layers.push(
          new GeoJsonLayer({
            id: "ud-deck-parametric-towers",
            opacity: renderStyles.plots?.opacity ?? 1,
            data: { type: "FeatureCollection", features: towerFeatures } as any,
            pickable: false,
            filled: true,
            stroked: true,
            extruded: true,
            wireframe: !whiteModelCaptureMode,
            lineWidthMinPixels: whiteModelCaptureMode ? 1.1 : 1.5,
            getElevation: (ft: any) => {
              const pid = String(ft?.properties?.plot_id ?? "");
              const live = liveHeightMap[pid];
              return live ? live.effective_height_m : Number(ft?.properties?.height_m || 24);
            },
            getFillColor: (ft: any) => {
              if (whiteModelCaptureMode) return [248, 250, 252, 255];
              const pid = String(ft?.properties?.plot_id ?? "");
              const live = liveHeightMap[pid];
              const effH = live ? live.effective_height_m : Number(ft?.properties?.height_m || 24);
              const limH = live ? live.height_limit_m : Number(ft?.properties?.height_limit_m || 30);
              if (effH > limH + 0.05) return [225, 29, 72, 215];
              if (plotRgb && pid !== effectiveSelectedPlotId && pid !== String(lockedTargetPlot?.plot_id ?? ""))
                return [...plotRgb, colorByLanduse ? 205 : 190];
              if (colorByLanduse) {
                const luCode = live?.landuse_code || ft?.properties?.landuse_code || "MIX";
                const foundLu = GB_LANDUSE_OPTIONS.find((o) => o.code === luCode);
                const rgb = foundLu ? foundLu.color : [59, 130, 246];
                return [rgb[0], rgb[1], rgb[2], 205];
              }
              return pid === String(effectiveSelectedPlotId || "")
                ? [0, 113, 227, 215]
                : [148, 163, 184, 190];
            },
            getLineColor: whiteModelCaptureMode ? [148, 163, 184, 185] : [255, 255, 255, 165],
            updateTriggers: {
              getElevation: [liveHeightSignature],
              getFillColor: [
                whiteModelCaptureMode,
                effectiveSelectedPlotId,
                lockedTargetPlot?.plot_id,
                colorByLanduse,
                liveHeightSignature,
                renderStyles.plots?.color,
              ],
            },
          })
        );
      }

      if (showEnvelope && !whiteModelCaptureMode) {
        const envFeatures = massingGeojson.features.filter(
          (ft: any) => ft?.properties?.tier === "envelope"
        );
        if (envFeatures.length > 0) {
          layers.push(
            new GeoJsonLayer({
              id: "ud-deck-height-envelope",
              opacity: renderStyles.plots?.opacity ?? 1,
              data: { type: "FeatureCollection", features: envFeatures } as any,
              pickable: false,
              filled: false,
              stroked: true,
              extruded: true,
              wireframe: true,
              lineWidthMinPixels: 1.4,
              getElevation: (ft: any) => {
                const pid = String(ft?.properties?.plot_id ?? "");
                const live = liveHeightMap[pid];
                return live ? live.height_limit_m : Number(ft?.properties?.height_limit_m || 24);
              },
              getLineColor: (ft: any) => {
                const pid = String(ft?.properties?.plot_id ?? "");
                const live = liveHeightMap[pid];
                const effH = live ? live.effective_height_m : Number(ft?.properties?.effective_height_m || 12);
                const limH = live ? live.height_limit_m : Number(ft?.properties?.height_limit_m || 24);
                if (effH > limH + 0.05) return [225, 29, 72, 220];
                return pid === String(effectiveSelectedPlotId || "")
                  ? [0, 113, 227, 150]
                  : [100, 116, 139, 80];
              },
              updateTriggers: {
                getElevation: [liveHeightSignature],
                getLineColor: [effectiveSelectedPlotId, liveHeightSignature],
              },
            })
          );
        }
      }
    }

    // 2D. Persisted Custom Space Syntax Scope Polygon Highlight
    if (syntaxScopePolygon && !isSyntaxScopeDrawing && !whiteModelCaptureMode) {
      layers.push(
        new GeoJsonLayer({
          id: "ud-deck-syntax-scope",
          data: {
            type: "FeatureCollection",
            features: [syntaxScopePolygon],
          } as any,
          filled: true,
          stroked: true,
          lineWidthMinPixels: 2.5,
          getFillColor: [217, 119, 6, 26],
          getLineColor: [217, 119, 6, 235],
        })
      );
    }

    // 3. Zero-Copy Binary GVI / SVF 3D Extruded Prisms (GeoJsonLayer avoids ANGLE D3D11 ColumnLayer UBO context loss)
    if (renderVisibleLayers.gvi && binaryCache.gvi) {
      // DuckDB stores GVI in percentage points, including values between 0 and 1.
      const gviPts = buildBinaryPoints(binaryCache.gvi).filter(
        point => Number.isFinite(point.value) && point.value >= 0 && point.value <= 100
      );
      if (gviPts.length > 0) {
        const prismFeatures = gviPts.map((pt, idx) => {
          const [lon, lat] = pt.position;
          const gviNorm = pt.value / 100;
          const rMeters = 18;
          const dLat = rMeters / 111132;
          const dLon = rMeters / (111319 * Math.max(0.2, Math.cos((lat * Math.PI) / 180)));
          const ring: Array<[number, number]> = [];
          for (let k = 0; k < 8; k += 1) {
            const ang = (k * Math.PI) / 4;
            ring.push([lon + Math.cos(ang) * dLon, lat + Math.sin(ang) * dLat]);
          }
          ring.push(ring[0]);
          return {
            type: "Feature",
            id: `gvi-${idx}`,
            properties: { gviNorm, height_m: gviNorm * 180 },
            geometry: { type: "Polygon", coordinates: [ring] },
          };
        });
        layers.push(
          new GeoJsonLayer({
            id: "ud-deck-gvi-columns",
            opacity: styles.gvi?.opacity ?? 1,
            updateTriggers: { getFillColor: [styles.gvi?.color] },
            data: { type: "FeatureCollection", features: prismFeatures } as any,
            filled: true,
            stroked: false,
            extruded: true,
            pickable: false,
            getElevation: (ft: any) => ft.properties.height_m,
            getFillColor: (ft: any) =>
              styles.gvi?.rgb ? [...styles.gvi.rgb, 210] :
                Number(ft?.properties?.gviNorm || 0) >= 0.25
                  ? [16, 185, 129, 210]
                  : [245, 158, 11, 210],
          })
        );
      }
    }

    // 4. Zero-Copy Binary POI Vitality Heatmap
    if (renderVisibleLayers.poi && binaryCache.poi) {
      const poiPts = buildBinaryPoints(binaryCache.poi);
      if (poiPts.length > 0) {
        layers.push(
          new HeatmapLayer({
            id: "ud-deck-poi-heatmap",
            opacity: styles.poi?.opacity ?? 1,
            ...(styles.poi?.rgb ? { colorRange: heatRamp(styles.poi.rgb) } : {}),
            data: poiPts,
            getPosition: (d: any) => d.position,
            getWeight: (d: any) => Math.max(1, Number(d.value || 1)),
            radiusPixels: 38,
            intensity: 1.3,
            threshold: 0.05,
          })
        );
      }
    }

    // 5. Zero-Copy Binary Traffic Load Nodes
    if (renderVisibleLayers.traffic && binaryCache.traffic) {
      const trafficPts = buildBinaryPoints(binaryCache.traffic);
      if (trafficPts.length > 0) {
        layers.push(
          new ScatterplotLayer({
            id: "ud-deck-traffic-nodes",
            opacity: styles.traffic?.opacity ?? 1,
            updateTriggers: { getFillColor: [styles.traffic?.color] },
            data: trafficPts,
            getPosition: (d: any) => d.position,
            getRadius: (d: any) => Math.max(25, Number(d.value || 1) * 35),
            getFillColor: (d: any) =>
              styles.traffic?.rgb ? [...styles.traffic.rgb, d.value > 0.7 ? 205 : 190] :
                d.value > 0.7 ? [225, 29, 72, 205] : [99, 102, 241, 190],
            pickable: false,
          })
        );
      }
    }

    // GPU Real-Time Solar LightingEffect
    const ambientLight = new AmbientLight({
      color: [255, 255, 255],
      intensity: solarState.ambientIntensity,
    });
    const sunDirectionalLight = new DirectionalLight({
      color: solarState.sunColor,
      intensity: solarState.directionalIntensity,
      direction: solarState.direction,
    });
    const lightingEffect = new LightingEffect({
      ambientLight,
      sunDirectionalLight,
    });

    // This is a temporary diagnostic overlay, not a material change to any project layer.
    // Use the solver's uncut geometry and class breaks shared with the analysis sheet.
    const result = !whiteModelCaptureMode && showLive && live && liveStyle ? [new GeoJsonLayer({
      id:"ud-deck-syntax-result", data:live as any, filled:false, stroked:true, pickable:false,
      lineWidthUnits:"pixels", getLineWidth:3.2, lineJointRounded:true, lineCapRounded:true,
      getLineColor:liveStyle.color, updateTriggers:{getLineColor:[liveStyle]},
      parameters:{depthCompare:"always",depthWriteEnabled:false},
    })] : [];
    overlay.setProps({
      // Files are visual underlays, below the study boundary, plot feedback and drawing tools.
      layers: [
        ...(whiteModelCaptureMode ? [] : overlayDeckLayers(projectOverlays)),
        ...orderedDeckLayers(layers, renderStyles),
        ...result,
      ],
      effects: [lightingEffect],
    });
    appliedDeckLayers.current = { overlay, inputs: deckLayerInputs };
  }, [...deckLayerInputs, paused]);

  const toggleLayer = (key: LayerKey) => {
    setLocal({ id: activeProjectId, preset: defaults, values: { ...fallback, [key]: !fallback[key] } });
  };

  const handleTogglePitch = () => {
    if (drawingBoundary) return setBoundaryView(!is3DPitch);
    const map = mapRef.current;
    const next3D = !is3DPitch;
    setIs3DPitch(next3D);
    if (map) {
      map.easeTo({
        pitch: next3D ? 54 : 0,
        bearing: next3D ? -16 : 0,
        duration: 580,
      });
    }
  };

  const handleResetCamera = () => {
    const map = mapRef.current;
    if (map && frame?.bounds) locate(map, frame, false, is3DPitch ? 52 : 0);
  };

  const handleDropToStreetLevel = useCallback(() => {
    const map = mapRef.current;
    if (!map || !mapLoaded || capturingMapShot) return;
    setIs3DPitch(true);
    map.easeTo({
      pitch: 76,
      zoom: Math.max(map.getZoom(), 17.6),
      duration: 620,
      essential: true,
    });
  }, [mapLoaded, capturingMapShot]);

  const handleExitWhiteModelCapture = useCallback(() => {
    if (capturingMapShot) return;
    captureSeqRef.current += 1;
    setWhiteModelCaptureMode(false);
    setCaptureError(null);
  }, [capturingMapShot]);

  const handleCaptureWhiteModelShot = useCallback(async () => {
    const map = mapRef.current;
    if (!map || !mapLoaded || capturingMapShot || !activeProjectId) return;
    const captureProjectId = activeProjectId;
    const seq = ++captureSeqRef.current;
    setCapturingMapShot(true);
    setCaptureError(null);
    try {
      await new Promise<void>((resolve) => {
        let settled = false;
        let timerId: number | null = null;
        const finish = () => {
          if (settled) return;
          settled = true;
          if (timerId !== null) {
            window.clearTimeout(timerId);
            timerId = null;
          }
          map.off("render", finish);
          window.requestAnimationFrame(() => {
            window.requestAnimationFrame(() => resolve());
          });
        };
        map.once("render", finish);
        map.triggerRepaint();
        timerId = window.setTimeout(finish, 300);
      });

      if (
        seq !== captureSeqRef.current ||
        pausedRef.current ||
        useStudioStore.getState().activeProjectId !== captureProjectId
      ) {
        return;
      }

      const pitch = map.getPitch();
      const bearing = map.getBearing();
      const canvas = map.getCanvas();
      const blob = await new Promise<Blob | null>((resolve) => {
        canvas.toBlob((b) => resolve(b), "image/png");
      });

      if (
        seq !== captureSeqRef.current ||
        pausedRef.current ||
        useStudioStore.getState().activeProjectId !== captureProjectId
      ) {
        return;
      }

      if (!blob || blob.size === 0) {
        throw new Error("未能读取三维画布图像，请确认地图已渲染完成。");
      }

      const filename = `map3d_${Math.round(pitch)}p_${Date.now()}.png`;
      const formData = new FormData();
      formData.append("file", blob, filename);

      const uploaded = await apiUpload<{
        kind: "image";
        filename: string;
        path: string;
        url: string;
        width?: number;
        height?: number;
        has_alpha?: boolean;
        size_bytes?: number;
      }>("/api/v1/nano-banana/upload", formData);

      if (
        seq !== captureSeqRef.current ||
        pausedRef.current ||
        useStudioStore.getState().activeProjectId !== captureProjectId
      ) {
        return;
      }
      if (!uploaded?.path || !uploaded?.url) {
        throw new Error("白模截图上传返回不完整，请重试。");
      }

      const cameraLabel =
        pitch >= 62
          ? `3D人视 · 俯仰${Math.round(pitch)}°`
          : `3D鸟瞰 · 俯仰${Math.round(pitch)}°`;

      const store = useStudioStore.getState();
      store.setPendingStudioCapture({
        projectId: captureProjectId,
        strictGisAnchor: true,
        cameraLabel,
        item: {
          kind: "image",
          filename: uploaded.filename || filename,
          path: uploaded.path,
          url: uploaded.url,
          width: uploaded.width,
          height: uploaded.height,
          has_alpha: uploaded.has_alpha,
          size_bytes: uploaded.size_bytes,
          project_id: captureProjectId,
          control_mode: "white_model",
          view_preset: `map3d_b${Math.round(bearing)}_p${Math.round(pitch)}`,
        },
      });
      setWhiteModelCaptureMode(false);
      store.navigateToStudio("studio", "aigc");
    } catch (err) {
      if (seq === captureSeqRef.current) {
        setCaptureError(err instanceof Error ? err.message : "白模截取失败，请重试。");
      }
    } finally {
      if (seq === captureSeqRef.current) {
        setCapturingMapShot(false);
      }
    }
  }, [activeProjectId, capturingMapShot, mapLoaded]);

  const handleToggleDrawing = () => {
    const nextMode = mapDrawMode !== "none" ? "none" : "plot";
    setMapDrawMode(nextMode);
    setDrawCoords([]);
    if (nextMode !== "none") onOpenInspector?.();
  };

  const handleStartRedlineDraw = useCallback(() => {
    if (drawingMode || !mapLoaded) return;
    if (harnessOpen || harnessOwner) {
      suspendedHarnessRef.current = {
        section: harnessSection,
        subTab: harnessSubTab,
        projectId: activeProjectId,
      };
      setHarnessSuspendedForDraw(true);
    }
    setLayerDrawerOpen(false);
    setSolarPopoverOpen(false);
    setMoreToolsOpen(false);
    const map = mapRef.current;
    if (map && map.getPitch() > 10) {
      draftPose.current = { projectId: activeProjectId, pitch: map.getPitch(), bearing: map.getBearing() };
      map.jumpTo({ pitch: 0, bearing: 0 });
      setIs3DPitch(false);
    }
    setMapDrawMode("boundary");
  }, [drawingMode, mapLoaded, harnessOpen, harnessOwner, harnessSection, harnessSubTab, activeProjectId, setHarnessSuspendedForDraw, setMapDrawMode]);

  const saveBoundary = async () => {
    const store = useStudioStore.getState();
    if (!drawingBoundary || !ringReady || drawingBusy || store.activeProjectId !== activeProjectId) return;
    try {
      const upload = boundaryUpload(activeProjectId, drawCoords);
      if (!window.confirm("将以手绘范围替换当前工程的研究红线。不会修改已有地块或道路。确认保存？")) return;
      setDrawingBusy(true);
      const res = await apiUpload("/api/v1/assets/ingest/upload", upload);
      if (useStudioStore.getState().activeProjectId !== activeProjectId) return;
      if (res?.project_id !== activeProjectId || res?.status !== "ok" || res?.layer_type !== "boundary")
        throw Error("无法确认保存结果，请刷新工程核实。");
      store.bumpMvtRevision(res.project_version);
      await Promise.all([store.refreshFusedPlots(true),store.refreshSystemHud()]);
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("ud:boundary-saved", { detail: { projectId: activeProjectId } }));
      }
      setMapDrawMode("none");
    } catch (e) {
      if (useStudioStore.getState().activeProjectId === activeProjectId)
        setBoundaryError(e instanceof Error ? e.message : "未能保存研究红线。");
    } finally {
      setDrawingBusy(false);
    }
  };

  const handleConfirmSyntaxScope = () => {
    if (!ringReady) return;
    const ring = [...drawCoords, drawCoords[0]];
    setSyntaxScopePolygon({
      type: "Feature",
      properties: { mode: "custom_polygon", vertex_count: drawCoords.length },
      geometry: { type: "Polygon", coordinates: [ring] },
    });
    setMapDrawMode("none");
    setDrawCoords([]);
  };

  const formatSolarTime = (val: number) => {
    const hrs = Math.floor(val);
    const mins = Math.round((val - hrs) * 60);
    return `${String(hrs).padStart(2, "0")}:${String(mins).padStart(2, "0")}`;
  };

  // Inspecting a parcel is independent of choosing the design target.
  const currentlySelectedPlot = effectiveSelectedPlotId
    ? plotByIdMap.get(effectiveSelectedPlotId) ?? null : null;
  const designPlot = lockedTargetPlot?.project_id === activeProjectId &&
    plotByIdMap.get(String(lockedTargetPlot?.plot_id))?.name === lockedTargetPlot?.name
    ? lockedTargetPlot : null;
  const isCurrentlyLocked = !!designPlot && String(designPlot.plot_id) === effectiveSelectedPlotId;
  const designLabel = designPlot ? `${designPlot.name} #${designPlot.plot_id}` : "未指定";

  const handleSetDesignPlot = async (plot: FusedPlot) => {
    if (handoffBusy || isCurrentlyLocked) return;
    setHandoffBusy(true);
    setLockFailed(false);
    try {
      const applied = await lockTargetPlot(plot);
      const live = useStudioStore.getState();
      if (live.activeProjectId !== activeProjectId || live.mvtRevision !== mvtRevision ||
          String(live.selectedPlotId) !== String(plot.plot_id)) return;
      if (!applied) {
        setLockFailed(true);
        return;
      }
      setSelectionPulse("lock");
      onLockPlot?.(plot);
      window.setTimeout(() => setSelectionPulse(cur => cur === "lock" ? null : cur), 800);
    } finally {
      setHandoffBusy(false);
    }
  };

  const activeDraft = useMemo(() => {
    if (!currentlySelectedPlot) return null;
    const pid = String(currentlySelectedPlot.plot_id);
    const live = liveHeightMap[pid];
    if (live && live.plot_shape_id === currentlySelectedPlot.plot_shape_id) return live;
    return {
      plot_shape_id: currentlySelectedPlot.plot_shape_id as string | undefined,
      solve_mode: "height_driven" as const,
      effective_height_m: Number(
        currentlySelectedPlot.effective_height_m ??
          currentlySelectedPlot.existing_height_m ??
          18
      ),
      height_limit_m: Number(currentlySelectedPlot.height_limit_m ?? 24),
      podium_height_m: Number(currentlySelectedPlot.podium_height_m ?? 9),
      setback_m: Number(currentlySelectedPlot.setback_m ?? 4),
      planned_bcr: bcrToUnitRatio(
        currentlySelectedPlot.planned_bcr ?? currentlySelectedPlot.bcr,
        0.32
      ),
      planned_far: Number(
        currentlySelectedPlot.planned_far ?? currentlySelectedPlot.far ?? 1.6
      ),
      landuse_code: String(currentlySelectedPlot.landuse_code || "MIX"),
    };
  }, [currentlySelectedPlot, liveHeightMap]);

  const patchLiveDraft = useCallback(
    (patch: Partial<NonNullable<typeof activeDraft>>) => {
      if (!currentlySelectedPlot || !activeDraft) return;
      const pid = String(currentlySelectedPlot.plot_id);
      const next = { ...activeDraft, ...patch };
      const areaM2 = Number(currentlySelectedPlot.area_m2);
      if (!Number.isFinite(areaM2) || areaM2 <= 0) return;
      const side = Math.sqrt(areaM2);
      const setbackRatio = Math.max(0.35, Math.min(1, (Math.max(0, side - 2 * next.setback_m) / side) ** 2));
      const effBcr = Math.max(0.08, next.planned_bcr * setbackRatio);
      const floorH = currentlySelectedPlot.floor_height_m ?? 3.6;
      const towerCoverage = currentlySelectedPlot.tower_coverage_ratio ?? 0.65;

      if (next.solve_mode === "far_driven") {
        const podF = Math.max(1, next.podium_height_m / floorH);
        const podFar = effBcr * podF;
        if (next.planned_far <= podFar) {
          next.effective_height_m = Number(
            Math.max(3.5, (next.planned_far / effBcr) * floorH).toFixed(1)
          );
        } else {
          const towerBcr = Math.max(0.05, effBcr * towerCoverage);
          next.effective_height_m = Number(
            (next.podium_height_m + ((next.planned_far - podFar) / towerBcr) * floorH).toFixed(1)
          );
        }
        next.effective_height_m = Math.min(240, next.effective_height_m);
      } else {
        const podH = Math.min(next.podium_height_m, next.effective_height_m);
        next.podium_height_m = podH;
        const podF = podH / floorH;
        const towerF = Math.max(0, (next.effective_height_m - podH) / floorH);
        next.planned_far = Number(Math.max(.1, effBcr * (podF + towerF * towerCoverage)).toFixed(2));
      }
      setLiveHeightMap((prev) => ({ ...prev, [pid]: next }));
    },
    [currentlySelectedPlot, activeDraft]
  );

  const handleSaveMassing = async () => {
    if (!currentlySelectedPlot || !activeDraft) return;
    setSavingMassing(true);
    setMassingToast("");
    try {
      const pid = String(currentlySelectedPlot.plot_id);
      const result = await updatePlotMassing(pid, {
        plot_shape_id: activeDraft.plot_shape_id,
        solve_mode: activeDraft.solve_mode,
        height_m: activeDraft.effective_height_m,
        height_limit_m: activeDraft.height_limit_m,
        podium_height_m: activeDraft.podium_height_m,
        setback_m: activeDraft.setback_m,
        target_bcr: activeDraft.planned_bcr,
        target_far: activeDraft.planned_far,
        landuse_code: activeDraft.landuse_code,
      });
      if (useStudioStore.getState().activeProjectId !== activeProjectId) return;
      const warning = result?.massing?.features?.find((f: any) =>
        String(f.properties?.plot_id) === pid && f.properties?.massing_warning)?.properties.massing_warning;
      setLiveHeightMap((prev) => {
        const copy = { ...prev };
        delete copy[pid];
        return copy;
      });
      setMassingToast(warning || `已保存 ${currentlySelectedPlot.name} 控高 (${result.plot.effective_height_m}m)`);
    } catch (err: any) {
      if (useStudioStore.getState().activeProjectId !== activeProjectId) return;
      setMassingToast(`保存提示: ${err?.message || "请稍后重试"}`);
    } finally {
      setSavingMassing(false);
    }
  };

  const handleApplyPreset = async (preset: string) => {
    setPresetBusy(true);
    setMassingToast("");
    try {
      await applyMassingPreset(preset);
      if (useStudioStore.getState().activeProjectId !== activeProjectId) return;
      setLiveHeightMap({});
      setMassingToast(
        preset === "reset_existing"
          ? "已恢复全区现状基准高度"
          : `已应用「${preset}」三维天际线预设`
      );
    } catch (err: any) {
      if (useStudioStore.getState().activeProjectId === activeProjectId)
        setMassingToast(err?.message || "未能应用预设，请重试。");
    } finally {
      setPresetBusy(false);
    }
  };

  const handleFinishDrawPlot = async () => {
    if (!ringReady) return;
    setDrawingBusy(true);
    try {
      await createCustomPlot({
        name: newPlotName.trim() || "学生手绘更新地块",
        coordinates: drawCoords,
        properties: {
          landuse_code: newPlotLanduse,
          height_m: newPlotHeight,
          height_limit_m: Math.max(24, Math.round(newPlotHeight * 1.25)),
        },
      });
      if (useStudioStore.getState().activeProjectId !== activeProjectId) return;
      setMapDrawMode("none");
      setDrawCoords([]);
      setMassingToast(`已生成手绘地块「${newPlotName.trim() || "新建地块"}」(${newPlotHeight}m)`);
    } catch (err: any) {
      setMassingToast(`建块提示: ${err?.message || "请确保多边形顶点无交叉"}`);
    } finally {
      setDrawingBusy(false);
    }
  };

  const solarCoeff = projectViewport?.solar_coeff ?? getSolarSpacingCoeff(activeLatitude);
  const currentSolarSpacingM = activeDraft
    ? (activeDraft.effective_height_m * solarCoeff).toFixed(1)
    : "0.0";
  const isDraftExceeded = activeDraft
    ? activeDraft.effective_height_m > activeDraft.height_limit_m + 0.05
    : false;

  const missingOptionalLayers = useMemo(() => {
    const labels: string[] = [];
    if (visibleLayers.gvi && binaryStatus.gvi === "empty") labels.push("GVI绿视柱");
    if (visibleLayers.poi && binaryStatus.poi === "empty") labels.push("POI活力热力");
    if (visibleLayers.traffic && binaryStatus.traffic === "empty") labels.push("交通负荷节点");
    return labels;
  }, [visibleLayers, binaryStatus]);

  const solarControls = (
    <>
      <div className="flex items-center gap-1.5 text-[11.5px] font-bold text-[#1d1d1f] ud-tabular">
        <Sun
          className={`w-4 h-4 ${
            solarState.isDaytime ? "text-[#f59e0b]" : "text-[#6366f1]"
          }`}
        />
        <span>{formatSolarTime(solarHour)}</span>
      </div>

      <input
        type="range"
        aria-label="日照时间"
        min={6}
        max={20}
        step={0.25}
        value={solarHour}
        onChange={(e) => setSolarHour(parseFloat(e.target.value))}
        className="w-20 accent-[#0071e3] cursor-pointer"
        title={`GPU 实时太阳高度角 ${solarState.altitudeDeg}° / 方位角 ${solarState.azimuthDeg}°`}
      />

      <select
        aria-label="日照季节"
        value={solarSeason}
        onChange={(e) => setSolarSeason(e.target.value as SolarSeasonKey)}
        className="px-2 py-1 rounded-lg bg-white/90 border border-slate-900/[0.08] text-[11px] font-semibold text-[#1d1d1f] focus:outline-none"
      >
        <option value="great_cold">大寒日照</option>
        <option value="winter">冬至日照</option>
        <option value="equinox">春秋分</option>
        <option value="summer">夏至日照</option>
      </select>
    </>
  );

  const swallowOverlayDrop = (e: React.DragEvent) => {
    if (overlayPage) { e.preventDefault(); e.stopPropagation(); }
  };
  const layerControls = (
    <div
      className="space-y-2 p-2"
      onDragOver={swallowOverlayDrop} onDrop={swallowOverlayDrop}
    >
      <div role="group" aria-label="图层类型" className="grid grid-cols-2 gap-1 rounded-xl bg-black/5 p-1 text-xs font-semibold">
        <button type="button" aria-pressed={!overlayPage} onClick={() => setOverlayPage(false)}
          className="rounded-lg py-1.5 aria-pressed:bg-white aria-pressed:shadow-sm">工程图层</button>
        <button type="button" aria-pressed={overlayPage} onClick={() => setOverlayPage(true)}
          className="rounded-lg py-1.5 aria-pressed:bg-white aria-pressed:shadow-sm">文件叠加</button>
      </div>
      {overlayPage ? (
        <ProjectOverlayPanel key={activeProjectId} model={projectOverlays} onLocate={bounds => {
          const map = mapRef.current;
          if (!map || !mapLoaded || pausedRef.current || useStudioStore.getState().activeProjectId !== activeProjectId ||
              !projectOverlays.layers.some(row => row.bbox === bounds)) return;
          locate(map,{id:activeProjectId, token:"overlay", bounds},false,0);
          setLayerDrawerOpen(false);
        }} />
      ) : <>
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] font-bold text-[#1d1d1f]">
          可见图层
        </span>
        {offlineFallbackActive ? (
          <span className="ud-pill-badge bg-emerald-500/12 text-emerald-800 border border-emerald-500/20 !text-[10px] !py-0.5 !px-2">
            离线矢量底图已启用
          </span>
        ) : (
          <span className="text-[10.5px] font-medium text-[#6e6e73] ud-tabular">
             {projectLayers.layers.length ? projectLayers.layers.filter(row => row.visible).length
               : Object.values(visibleLayers).filter(Boolean).length}/11 已开启
          </span>
        )}
      </div>

      <ProjectLayerPanel model={projectLayers} labels={LAYER_LABELS} />
      <div className="flex flex-wrap gap-1.5">
        {!projectLayers.layers.length && LAYER_LABELS.map((ly) => {
          const active = visibleLayers[ly.key];
          const isBinKey = ly.key === "gvi" || ly.key === "poi" || ly.key === "traffic";
          const binLoading =
            isBinKey && binaryStatus[ly.key as "gvi" | "poi" | "traffic"] === "loading";
          return (
            <button
              key={ly.key}
              type="button"
              onClick={() => toggleLayer(ly.key)}
              aria-pressed={active}
              className={`ud-btn-press flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold transition-all ${
                active
                  ? "bg-white text-[#1d1d1f] shadow-2xs border border-slate-900/[0.12]"
                  : "bg-slate-900/[0.04] text-[#6e6e73] border border-transparent opacity-75 hover:opacity-100 hover:bg-white/60"
              }`}
            >
              <span
                className={`w-2 h-2 rounded-full ${binLoading ? "animate-ping" : ""}`}
                style={{
                  backgroundColor: active ? ly.color : "#94a3b8",
                }}
              />
              <span>{ly.label}</span>
            </button>
          );
        })}

        {osmContextMeta?.mounted && (
          <button
            type="button"
            onClick={() => setShowOsmContext(!showOsmContext)}
            aria-pressed={showOsmContext}
            title={`© OpenStreetMap contributors · ${osmContextMeta.region || ""} (${osmContextMeta.snapshot_date || osmContextMeta.data_year || "2026"})`}
            className={`ud-btn-press flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold transition-all ${
              showOsmContext
                ? "bg-sky-50 text-sky-800 shadow-2xs border border-sky-300"
                : "bg-slate-900/[0.04] text-[#6e6e73] border border-transparent opacity-75 hover:opacity-100 hover:bg-white/60"
            }`}
          >
            <span
              className="w-2 h-2 rounded-full"
              style={{ backgroundColor: showOsmContext ? "#0284c7" : "#94a3b8" }}
            />
            <span>
              OSM 周边底图 · {osmContextMeta.snapshot_date || osmContextMeta.data_year || "2026"}
            </span>
          </button>
        )}

        <button
          type="button"
          onClick={() => setSatelliteBasemap((v) => !v)}
          aria-pressed={satelliteBasemap}
          data-testid="toggle-satellite-basemap"
          title="在线无偏移卫星遥感底图（已配置天地图 Token 时优先走天地图，否则自动使用 Esri WGS-84 影像）"
          className={`ud-btn-press flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold transition-all ${
            satelliteBasemap
              ? "bg-emerald-50 text-emerald-800 shadow-2xs border border-emerald-300"
              : "bg-slate-900/[0.04] text-[#6e6e73] border border-transparent opacity-75 hover:opacity-100 hover:bg-white/60"
          }`}
        >
          <span
            className="w-2 h-2 rounded-full"
            style={{ backgroundColor: satelliteBasemap ? "#059669" : "#94a3b8" }}
          />
          <span>卫星遥感</span>
        </button>
      </div>

      {Object.values(binaryStatus).includes("failed") && (
        <div role="alert" className="text-xs text-amber-800">可选图层加载失败，请重新开启该图层。</div>
      )}
      {missingOptionalLayers.length > 0 && (
        <div className="apple-inset-group px-2.5 py-1.5 flex items-center justify-between gap-2 text-[10.5px] text-[var(--label-secondary)]">
          <span className="truncate">
            可选图层（{missingOptionalLayers.join(" / ")}）尚未导入数据
          </span>
          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={() => setActiveRoute("wb1", "assets")}
              className="ud-btn-press px-2 py-0.5 rounded-md bg-white border border-[var(--sep-strong)] font-medium text-[var(--label-primary)] hover:bg-[var(--surface-secondary)]"
            >
              导入数据
            </button>
            <button
              type="button"
              onClick={() => setSettingsOpen(true)}
              className="ud-btn-press px-2 py-0.5 rounded-md bg-white border border-[var(--sep-strong)] font-medium text-[var(--accent)] hover:bg-[var(--accent-tint)]"
            >
              配置密钥
            </button>
          </div>
        </div>
      )}

      {stageHud && (
        <div className="flex flex-wrap items-center gap-2 text-[11px]">
          <button type="button" onClick={() => setShowEnvelope(!showEnvelope)}
            aria-pressed={showEnvelope}
            className="flex items-center gap-1 rounded-md border border-slate-900/10 px-2 py-1 aria-pressed:bg-[#0071e3]/10">
            <Box className="size-3.5" /> 限高盒
          </button>
          {visibleLayers.syntax && !styles.syntax?.color && (
            <span className="flex items-center gap-1.5 text-[#515154]">
              句法色阶 <span className="h-2 w-16 rounded-full bg-gradient-to-r from-[#2563eb] via-[#10b981] to-[#e11d48]" /> 低至高
            </span>
          )}
          <span className="ml-auto text-[#515154] ud-tabular">{liveFps} FPS</span>
        </div>
      )}

      {visibleLayers.syntax && !styles.syntax?.color && (
        <div className="pt-2 border-t border-slate-900/[0.08] flex flex-wrap items-center justify-between gap-1.5">
          <span className="text-[11px] font-semibold text-[#515154]">
            空间句法色阶:
          </span>
          <div className="flex flex-wrap items-center gap-1">
            {SYNTAX_METRICS.map((sm) => (
              <button
                key={sm.key}
                type="button"
                onClick={() => setSyntaxMetric(sm.key)}
                className={`ud-btn-press px-2 py-0.5 rounded-md text-[10.5px] font-semibold transition-all ${
                  syntaxMetric === sm.key
                    ? "bg-[#0071e3] text-white shadow-2xs"
                    : "bg-white/85 hover:bg-white text-[#1d1d1f] border border-slate-900/[0.08]"
                }`}
                title={sm.label}
              >
                {sm.shortLabel}
              </button>
            ))}
          </div>
        </div>
      )}
      </>}
    </div>
  );

  const inspectorControls = (
    <>
      {drawingMode && !isSyntaxScopeDrawing && !drawingBoundary && (
        <div
          className={stageHud
            ? "space-y-2 border-b border-slate-900/[0.08] p-3"
            : "ud-glass-panel ud-panel-enter absolute bottom-12 left-3 z-30 rounded-2xl p-3 w-[430px] max-w-[calc(100%-24px)] space-y-2"}
          style={stageHud ? undefined : {
            ...FROSTED_HUD_STYLE,
            border: "1px solid rgba(16, 185, 129, 0.35)",
          }}
        >
          <div className="flex items-center justify-between">
            <span
              className={`text-[12px] font-bold flex items-center gap-1.5 ud-tabular ${
                isSyntaxScopeDrawing ? "text-[#92400e]" : "text-[#065f46]"
              }`}
            >
              <PenTool className={`w-3.5 h-3.5 ${isSyntaxScopeDrawing ? "text-[#d97706]" : "text-[#10b981]"}`} />
              {isSyntaxScopeDrawing
                ? `手绘空间句法范围 (${drawCoords.length} 个顶点 · 请在地图左键依次点击)`
                : `手绘规划地块 (${drawCoords.length} 个顶点 · 请在地图左键依次点击)`}
            </span>
            <button
              type="button"
              onClick={() => {
                setMapDrawMode("none");
                setDrawCoords([]);
              }}
              className="ud-btn-press p-1 rounded-lg hover:bg-black/5 text-[#515154]"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>

          {!isSyntaxScopeDrawing && (
            <div className="grid grid-cols-3 gap-1.5 text-[11px]">
              <input
                type="text"
                value={newPlotName}
                onChange={(e) => setNewPlotName(e.target.value)}
                placeholder="地块名称"
                className="px-2 py-1 rounded-lg bg-white border border-slate-900/[0.1] text-[#1d1d1f]"
              />
              <select
                value={newPlotLanduse}
                onChange={(e) => setNewPlotLanduse(e.target.value)}
                className="px-2 py-1 rounded-lg bg-white border border-slate-900/[0.1] text-[#1d1d1f]"
              >
                {GB_LANDUSE_OPTIONS.map((o) => (
                  <option key={o.code} value={o.code}>
                    {o.label}
                  </option>
                ))}
              </select>
              <div className="flex items-center gap-1 bg-white rounded-lg border border-slate-900/[0.1] px-2 py-1 ud-tabular">
                <span className="text-[#515154]">控高</span>
                <input
                  type="number"
                  min={3}
                  max={200}
                  value={newPlotHeight}
                  onChange={(e) => setNewPlotHeight(Number(e.target.value) || 24)}
                  className="w-full bg-transparent font-bold text-[#0071e3] focus:outline-none ud-tabular"
                />
                <span>m</span>
              </div>
            </div>
          )}

          {drawCoords.length >= 3 && !ringReady && <p role="alert" className="text-xs text-red-700">范围重叠或没有面积，请撤销顶点后重试。</p>}
          <div className="flex items-center justify-between gap-2">
            <button
              type="button"
              onClick={() => setDrawCoords((prev) => prev.slice(0, -1))}
              disabled={drawCoords.length === 0}
              className="ud-btn-press px-2.5 py-1 rounded-lg bg-white border border-slate-900/[0.1] text-[11px] font-semibold text-[#1d1d1f] disabled:opacity-40 flex items-center gap-1"
            >
              <Undo2 className="w-3 h-3" />
              <span>撤销顶点</span>
            </button>

            {isSyntaxScopeDrawing ? (
              <button
                type="button"
                disabled={!ringReady}
                onClick={handleConfirmSyntaxScope}
                className="ud-btn-press px-3 py-1 rounded-lg bg-[#d97706] hover:bg-[#b45309] disabled:opacity-40 text-white text-[11px] font-bold flex items-center gap-1"
              >
                <Check className="w-3.5 h-3.5" />
                <span>确认句法计算范围</span>
              </button>
            ) : (
              <button
                type="button"
                disabled={!ringReady || drawingBusy}
                onClick={handleFinishDrawPlot}
                className="ud-btn-press px-3 py-1 rounded-lg bg-[#10b981] hover:bg-[#059669] disabled:opacity-40 text-white text-[11px] font-bold flex items-center gap-1"
              >
                <Check className="w-3.5 h-3.5" />
                <span>{drawingBusy ? "入库中…" : "闭合生成 3D 地块"}</span>
              </button>
            )}
          </div>
        </div>
      )}

      {currentlySelectedPlot && activeDraft ? (
        <div
          className={`p-3 space-y-2.5 transition-shadow duration-300 ${stageHud
            ? ""
            : "ud-glass-panel absolute top-3 right-3 z-20 rounded-2xl w-[314px] max-h-[calc(100%-54px)] overflow-y-auto"} ${
            selectionPulse === "lock"
              ? "ring-2 ring-emerald-500/50"
              : selectionPulse === "select"
              ? "ring-2 ring-[#0071e3]/40"
              : ""
          }`}
          style={stageHud ? undefined : FROSTED_HUD_STYLE}
        >
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0 space-y-1" aria-live="polite">
              <div className="truncate text-[13px] font-bold text-[#1d1d1f]" title={currentlySelectedPlot.name}>
                正在查看：{currentlySelectedPlot.name} #{currentlySelectedPlot.plot_id}
              </div>
              <div className="truncate text-[11px] font-semibold text-emerald-800" title={designLabel}>
                当前设计地块：{designLabel}
              </div>
              {isDraftExceeded && (
                <span className="inline-flex items-center gap-0.5 text-[10px] font-bold text-rose-700">
                  <AlertTriangle className="w-3 h-3" />超限高
                </span>
              )}
            </div>
            <div className="shrink-0 rounded-lg bg-slate-900/[0.04] px-2 py-1 text-right ud-tabular">
              <div className="text-[10px] font-semibold text-[#6e6e73]">MPI</div>
              <div className="text-[12px] font-bold text-[#0071e3]">
                {Number.isFinite(currentlySelectedPlot.mpi_score)
                  ? Number(currentlySelectedPlot.mpi_score).toFixed(1) : "暂无"}
              </div>
            </div>
          </div>

          {/* Core Spatial Metrics Strip (Tabular Numbers) */}
          <div className="grid grid-cols-4 gap-1.5 text-[11px] ud-tabular">
            <div className="p-1.5 rounded-xl bg-white/85 border border-slate-900/[0.06]">
              <div className="text-[9.5px] text-[#6e6e73]">用地面积</div>
              <div className="font-bold text-[#1d1d1f] mt-0.5">
                {Number.isFinite(currentlySelectedPlot.area_m2)
                  ? `${(currentlySelectedPlot.area_m2 / 10000).toFixed(2)} ha` : "暂无"}
              </div>
            </div>
            <div className="p-1.5 rounded-xl bg-white/85 border border-slate-900/[0.06]">
              <div className="text-[9.5px] text-[#6e6e73]">容积率 FAR</div>
              <div className="font-bold text-[#0071e3] mt-0.5">
                {activeDraft.planned_far.toFixed(2)}
              </div>
            </div>
            <div className="p-1.5 rounded-xl bg-white/85 border border-slate-900/[0.06]">
              <div className="text-[9.5px] text-[#6e6e73]">密度 BCR</div>
              <div className="font-bold text-[#1d1d1f] mt-0.5">
                {(activeDraft.planned_bcr * 100).toFixed(0)}%
              </div>
            </div>
            <div className="p-1.5 rounded-xl bg-white/85 border border-slate-900/[0.06]">
              <div className="text-[9.5px] text-[#6e6e73]">规划控高 H</div>
              <div className={`font-bold mt-0.5 ${isDraftExceeded ? "text-rose-600" : "text-[#1d1d1f]"}`}>
                {activeDraft.effective_height_m.toFixed(0)}m
              </div>
            </div>
          </div>

          <div className="flex flex-col gap-1.5">
            {!isCurrentlyLocked ? (
              <button
                type="button"
                disabled={handoffBusy}
                onClick={() => handleSetDesignPlot(currentlySelectedPlot)}
                className="ud-btn-press flex w-full items-center justify-center gap-1.5 rounded-xl bg-[#0071e3] px-3 py-2 text-[11.5px] font-bold text-white shadow-sm hover:bg-[#0077ed] disabled:opacity-60"
              >
                <Lock className="h-3.5 w-3.5" />
                {handoffBusy ? "正在设置…" : "设为设计地块"}
              </button>
            ) : activeRoute !== "wb2" && activeRoute !== "datav-popout" && (
              <button
                type="button"
                onClick={() => setActiveRoute("wb2", "strategy")}
                className="ud-btn-press flex w-full items-center justify-center gap-1.5 rounded-xl bg-[#0071e3] px-3 py-2 text-[11.5px] font-bold text-white"
              >
                进入博弈共识 <ArrowRight className="h-3.5 w-3.5" />
              </button>
            )}
            {lockFailed && !isCurrentlyLocked && (
              <p role="alert" className="text-xs text-rose-700">未能设置设计地块，请检查工程后重试。</p>
            )}

            <button
              type="button"
              onClick={() => setMassingOpen((v) => !v)}
              className="ud-btn-press w-full py-1.5 px-2.5 rounded-xl bg-white/85 hover:bg-white border border-slate-900/[0.08] text-[11px] font-semibold text-[#1d1d1f] flex items-center justify-between transition-colors"
            >
              <span className="flex items-center gap-1.5">
                <Sliders className="w-3.5 h-3.5 text-[#0071e3]" />
                <span>三维控高与体量实时推演</span>
              </span>
              <span className="flex items-center gap-1 text-[10px] text-[#6e6e73] ud-tabular">
                <span>日照距 {currentSolarSpacingM}m</span>
                {massingOpen ? (
                  <ChevronUp className="w-3.5 h-3.5" />
                ) : (
                  <ChevronDown className="w-3.5 h-3.5" />
                )}
              </span>
            </button>
          </div>

          {massingOpen && (
            <div className="ud-panel-enter pt-2 border-t border-slate-900/[0.08] space-y-2 text-[11px]">
              {/* Couple Solve Mode & Color Mode */}
              <div className="flex items-center justify-between gap-1">
                <div className="flex rounded-lg bg-slate-900/[0.05] p-0.5">
                  <button
                    type="button"
                    onClick={() => patchLiveDraft({ solve_mode: "height_driven" })}
                    className={`ud-btn-press px-2 py-0.5 rounded-md text-[10.5px] font-semibold transition-all ${
                      activeDraft.solve_mode === "height_driven"
                        ? "bg-white text-[#0071e3] shadow-2xs"
                        : "text-[#515154]"
                    }`}
                  >
                    定高推算FAR
                  </button>
                  <button
                    type="button"
                    onClick={() => patchLiveDraft({ solve_mode: "far_driven" })}
                    className={`ud-btn-press px-2 py-0.5 rounded-md text-[10.5px] font-semibold transition-all ${
                      activeDraft.solve_mode === "far_driven"
                        ? "bg-white text-[#0071e3] shadow-2xs"
                        : "text-[#515154]"
                    }`}
                  >
                    按FAR反算高度
                  </button>
                </div>

                <label className="flex items-center gap-1 text-[10px] text-[#515154] cursor-pointer">
                  <input
                    type="checkbox"
                    checked={colorByLanduse}
                    onChange={(e) => setColorByLanduse(e.target.checked)}
                    className="accent-[#0071e3]"
                  />
                  <span>国标用地色</span>
                </label>
              </div>

              {/* GB Landuse Select */}
              <div className="flex items-center gap-1.5">
                <span className="text-[10.5px] text-[#515154] shrink-0">用地性质:</span>
                <select
                  value={activeDraft.landuse_code}
                  onChange={(e) => patchLiveDraft({ landuse_code: e.target.value })}
                  className="flex-1 px-2 py-1 rounded-lg bg-white border border-slate-900/[0.1] text-[11px] font-semibold text-[#1d1d1f]"
                >
                  {GB_LANDUSE_OPTIONS.map((o) => (
                    <option key={o.code} value={o.code}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>

              {/* Height Slider or FAR Slider */}
              {activeDraft.solve_mode === "height_driven" ? (
                <div>
                  <div className="flex items-center justify-between mb-0.5">
                    <span className="font-semibold text-[#1d1d1f]">自定义规划高度 H (m)</span>
                    <input
                      type="number"
                      min={3.5}
                      max={200}
                      step={0.5}
                      value={activeDraft.effective_height_m}
                      onChange={(e) =>
                        patchLiveDraft({
                          effective_height_m: Math.max(3.5, Number(e.target.value) || 3.5),
                        })
                      }
                      className="w-16 px-1.5 py-0.5 rounded bg-white border border-slate-900/[0.1] text-right font-bold text-[#0071e3] ud-tabular"
                    />
                  </div>
                  <input
                    type="range"
                    min={3.5}
                    max={150}
                    step={0.5}
                    value={Math.min(150, activeDraft.effective_height_m)}
                    onChange={(e) => patchLiveDraft({ effective_height_m: Number(e.target.value) })}
                    className="w-full accent-[#0071e3] cursor-pointer"
                  />
                </div>
              ) : (
                <div>
                  <div className="flex items-center justify-between mb-0.5">
                    <span className="font-semibold text-[#1d1d1f]">目标容积率 FAR (反算高度)</span>
                    <input
                      type="number"
                      min={0.2}
                      max={10}
                      step={0.05}
                      value={activeDraft.planned_far}
                      onChange={(e) =>
                        patchLiveDraft({
                          planned_far: Math.max(0.2, Number(e.target.value) || 1.0),
                        })
                      }
                      className="w-16 px-1.5 py-0.5 rounded bg-white border border-slate-900/[0.1] text-right font-bold text-[#0071e3] ud-tabular"
                    />
                  </div>
                  <input
                    type="range"
                    min={0.2}
                    max={8}
                    step={0.05}
                    value={Math.min(8, activeDraft.planned_far)}
                    onChange={(e) => patchLiveDraft({ planned_far: Number(e.target.value) })}
                    className="w-full accent-[#0071e3] cursor-pointer"
                  />
                </div>
              )}

              {/* Regulatory Height Limit, Podium, Setback, BCR */}
              <div className="grid grid-cols-2 gap-2 ud-tabular">
                <div>
                  <div className="flex justify-between text-[10px] text-[#515154]">
                    <span>控规限高</span>
                    <span className="font-bold">{activeDraft.height_limit_m}m</span>
                  </div>
                  <input
                    type="range"
                    min={6}
                    max={180}
                    step={1}
                    value={Math.min(180, activeDraft.height_limit_m)}
                    onChange={(e) => patchLiveDraft({ height_limit_m: Number(e.target.value) })}
                    className="w-full accent-amber-500"
                  />
                </div>
                <div>
                  <div className="flex justify-between text-[10px] text-[#515154]">
                    <span>裙房高度</span>
                    <span className="font-bold">{activeDraft.podium_height_m}m</span>
                  </div>
                  <input
                    type="range"
                    min={3}
                    max={30}
                    step={0.5}
                    value={Math.min(30, activeDraft.podium_height_m)}
                    onChange={(e) => patchLiveDraft({ podium_height_m: Number(e.target.value) })}
                    className="w-full accent-[#0071e3]"
                  />
                </div>
                <div>
                  <div className="flex justify-between text-[10px] text-[#515154]">
                    <span>沿街退界</span>
                    <span className="font-bold">{activeDraft.setback_m}m</span>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={20}
                    step={0.5}
                    value={activeDraft.setback_m}
                    onChange={(e) => patchLiveDraft({ setback_m: Number(e.target.value) })}
                    className="w-full accent-emerald-600"
                  />
                </div>
                <div>
                  <div className="flex justify-between text-[10px] text-[#515154]">
                    <span>建筑密度</span>
                    <span className="font-bold">{(activeDraft.planned_bcr * 100).toFixed(0)}%</span>
                  </div>
                  <input
                    type="range"
                    min={0.1}
                    max={0.65}
                    step={0.01}
                    value={activeDraft.planned_bcr}
                    onChange={(e) => patchLiveDraft({ planned_bcr: Number(e.target.value) })}
                    className="w-full accent-indigo-600"
                  />
                </div>
              </div>

              {/* Summary & Save + Delete */}
              <div className="flex items-center justify-between text-[10px] text-[#515154] bg-white/80 rounded-lg px-2 py-1 border border-slate-900/[0.06] ud-tabular">
                <span>
                  估算计容{" "}
                  {currentlySelectedPlot.area_m2 > 0 ?
                    Math.round(currentlySelectedPlot.area_m2 * activeDraft.planned_far).toLocaleString() + " ㎡" : "资料不足"}
                </span>
                <span>
                  ≈ {Math.max(1, Math.round(activeDraft.effective_height_m / 3.6))} 层 · 系数{" "}
                  {solarCoeff}H
                </span>
              </div>

              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={savingMassing}
                  onClick={handleSaveMassing}
                  className="ud-btn-press flex-1 py-1.5 px-2.5 rounded-lg bg-[#0071e3] hover:bg-[#0077ed] text-white text-[11px] font-bold"
                >
                  {savingMassing ? "写入 DuckDB 中…" : "应用并固化三维高度"}
                </button>
                {currentlySelectedPlot.is_user_drawn && <button
                  type="button"
                  onClick={async () => {
                    if (!window.confirm("确定删除该手绘地块和对应的体量方案？")) return;
                    try { await deleteCustomPlot(currentlySelectedPlot.plot_id); }
                    catch (err: any) {
                      if (useStudioStore.getState().activeProjectId === activeProjectId)
                        setMassingToast(err?.message || "无法删除此地块。");
                    }
                  }}
                  className="ud-btn-press p-1.5 rounded-lg bg-white hover:bg-rose-50 border border-slate-900/[0.1] text-rose-600"
                  title="删除当前手绘地块"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>}
              </div>

              {/* 4 Quick Skyline Presets */}
              <div className="pt-1.5 border-t border-slate-900/[0.06]">
                <div className="text-[10px] text-[#515154] mb-1">全区一键天际线策略:</div>
                <div className="grid grid-cols-2 gap-1 text-[10px]">
                  <button
                    type="button"
                    disabled={presetBusy}
                    onClick={() => handleApplyPreset("heritage_stepped")}
                    className="ud-btn-press px-2 py-1 rounded-md bg-white hover:bg-slate-50 border border-slate-900/[0.08] font-semibold text-[#1d1d1f]"
                  >
                    历史梯级 (12-24m)
                  </button>
                  <button
                    type="button"
                    disabled={presetBusy}
                    onClick={() => handleApplyPreset("human_scale")}
                    className="ud-btn-press px-2 py-1 rounded-md bg-white hover:bg-slate-50 border border-slate-900/[0.08] font-semibold text-[#1d1d1f]"
                  >
                    宜人尺度 (15-24m)
                  </button>
                  <button
                    type="button"
                    disabled={presetBusy}
                    onClick={() => handleApplyPreset("tod_intensive")}
                    className="ud-btn-press px-2 py-1 rounded-md bg-white hover:bg-slate-50 border border-slate-900/[0.08] font-semibold text-[#1d1d1f]"
                  >
                    TOD集约 (28-78m)
                  </button>
                  <button
                    type="button"
                    disabled={presetBusy}
                    onClick={() => handleApplyPreset("reset_existing")}
                    className="ud-btn-press px-2 py-1 rounded-md bg-white hover:bg-slate-50 border border-slate-900/[0.08] font-semibold text-[#515154]"
                  >
                    恢复现状高度
                  </button>
                </div>
              </div>

              {massingToast && (
                <div className="px-2.5 py-1 rounded-lg bg-emerald-50 border border-emerald-200/80 text-emerald-800 text-[10.5px] font-semibold">
                  {massingToast}
                </div>
              )}
            </div>
          )}
        </div>
      ) : fusedPlots.length ? (
        <div className={stageHud ? "space-y-1 p-3 text-xs" : "ud-glass-panel absolute right-3 top-3 z-20 w-[280px] space-y-1 rounded-2xl p-3 text-xs"}
          style={stageHud ? undefined : FROSTED_HUD_STYLE} aria-live="polite">
          <div className="font-bold">正在查看：未选择</div>
          <div className="truncate text-emerald-800" title={designLabel}>当前设计地块：{designLabel}</div>
          <p className="text-[11px] text-[#515154]">点击地图上的地块查看详情，不会改变设计地块。</p>
        </div>
      ) : (
        !storeLoading && (
          <div
            className={stageHud ? "p-3 space-y-2 text-xs" : "ud-glass-panel absolute top-3 right-3 z-20 rounded-2xl p-3 w-[280px] space-y-2 text-xs"}
            style={stageHud ? undefined : FROSTED_HUD_STYLE}
          >
            <div className="font-bold text-[#1d1d1f]">尚未加载重点更新地块</div>
            <p className="text-[11px] text-[#515154] leading-relaxed">
              当前工程暂未导入重点地块矢量图层，可直接手绘建块或前往资产中心导入 GeoJSON / SHP。
            </p>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setActiveRoute("wb1", "assets")}
                className="ud-btn-press flex-1 py-1.5 px-2.5 rounded-lg bg-[#0071e3] text-white text-[11px] font-bold"
              >
                导入空间矢量
              </button>
              <button
                type="button"
                onClick={() => setSettingsOpen(true)}
                className="ud-btn-press py-1.5 px-2.5 rounded-lg bg-white border border-slate-900/[0.1] text-[11px] font-semibold text-[#1d1d1f] flex items-center gap-1"
              >
                <Settings className="w-3 h-3" />
                <span>设置</span>
              </button>
            </div>
          </div>
        )
      )}

    </>
  );

  return (
    <div
      className={`relative w-full overflow-hidden bg-[#eef2f6] select-none ${stageHud ? "" : "rounded-2xl border border-slate-900/[0.08]"} ${className}`}
      style={{ height }}
    >
      {/* MapLibre GL + Deck.GL Interleaved WebGL2 Canvas */}
      <div ref={containerRef} className="w-full h-full" />
      {!paused && drawingMode && mapRef.current && drawCoords.length > 0 && (
        <DrawPreview map={mapRef.current} mode={mapDrawMode} vertices={drawCoords} closed={ringReady} />
      )}
      {!paused && !drawingMode && frame && !frame.bounds && !projectOverlays.layers.length && (
        <div
          className="pointer-events-auto absolute top-16 z-20 w-[min(368px,calc(100%-24px))]"
          style={{ left: (viewportPadding?.left || 0) + 12 }}
        >
          <ActionableBlockerCard
            severity="info"
            compact
            testId="empty-map-blocker"
            title="当前工程尚无空间底图"
            message="直接在地图上绘制研究红线、导入 SHP/DXF/KML/GeoJSON，或一键体验长春全要素示范案例。"
            actions={[
              { kind: "open_redline_drawer", label: "在地图上绘制红线", primary: true },
              { kind: "import_layer", label: "导入红线文件", params: { layer: "boundary" } },
              { kind: "load_demo_case", label: "体验长春示范案例" },
            ]}
          />
        </div>
      )}

      {/* Non-blocking shimmer loading indicator positioned cleanly above bottom legend (never overlapping top HUD) */}
      {!stageHud && (!mapLoaded || (storeLoading && fusedPlots.length === 0)) && (
        <div
          className="ud-glass-panel pointer-events-none absolute bottom-12 left-1/2 -translate-x-1/2 z-10 rounded-full px-3.5 py-1.5 text-[11px] font-semibold text-[#1d1d1f] flex items-center gap-2 overflow-hidden whitespace-nowrap"
          style={FROSTED_HUD_STYLE}
        >
          <span className="w-2 h-2 rounded-full bg-[#0071e3] animate-pulse shrink-0" />
          <span>正在同步三维空间矢量底盘与句法瓦片…</span>
        </div>
      )}

      {harnessOpen && mapRef.current && (() => {
        const harnessElement = (
          <HarnessPanel
            key={harnessKey}
            mode={harnessMode === "docked" && harnessDockTarget ? "docked" : "floating"}
            briefScope={briefScope}
            briefDraft={briefDraft}
            initialSection={harnessSection}
            initialSubTab={harnessSubTab}
            launchNonce={harnessLaunchNonce}
            drawerWidth={harnessDrawerWidth}
            onChangeDrawerWidth={setHarnessDrawerWidth}
            map={mapRef.current}
            padding={viewportPadding}
            project={{
              project: activeProjectId,
              version: projectViewport?.project_version,
              boundaryRevision: projectViewport?.fit_source === "boundary" ? projectViewport.fit_revision : undefined,
            }}
            onOverlay={setHarnessOverlay}
            close={() => {
              lastHarnessTargetRef.current = null;
              suspendedHarnessRef.current = null;
              setHarnessSuspendedForDraw(false);
              openHarness("");
              (harnessSection === "r1" ? neighborhoodButton : harnessButton).current?.focus();
            }}
          />
        );
        return harnessMode === "docked" && harnessDockTarget
          ? createPortal(harnessElement, harnessDockTarget)
          : harnessElement;
      })()}
      {analysisOpen && mapRef.current && projectViewport?.project_id === activeProjectId &&
        typeof projectViewport.project_version === "number" && (
        <AnalysisMap key={analysisKey} map={mapRef.current} project={activeProjectId}
          version={projectViewport.project_version} revision={mvtRevision}
          hasBoundary={projectViewport.fit_source==="boundary" && !!projectViewport.fit_revision}
          initialMetric={showLive || (visibleLayers.syntax && !visibleLayers.gvi) ? syntaxMetric : "gvi"}
          syntaxFallback={syntaxMetric}
          close={()=>openAnalysis("")}/>
      )}
      {stageHud ? (
        <div
          inert={analysisOpen}
          className="pointer-events-none absolute bottom-4 z-20 flex flex-col items-center gap-2"
          style={{
            left: viewportPadding?.left ?? 0,
            right: viewportPadding?.right ?? 0,
          }}
          onKeyDown={(event) => {
            if (event.key === "Escape" && (layerDrawerOpen || solarPopoverOpen || moreToolsOpen || (whiteModelCaptureMode && !capturingMapShot))) {
              event.stopPropagation();
              setLayerDrawerOpen(false);
              setSolarPopoverOpen(false);
              setMoreToolsOpen(false);
              if (!capturingMapShot) {
                setWhiteModelCaptureMode(false);
                setCaptureError(null);
              }
            }
          }}
        >
          {whiteModelCaptureMode && !paused && (
            <div
              role="region"
              aria-label="白模取景快门"
              data-testid="white-model-shutter-pill"
              className="apple-glass-regular pointer-events-auto flex max-w-[calc(100%-16px)] flex-col items-center gap-1.5 rounded-2xl px-3 py-2"
              style={FROSTED_HUD_STYLE}
            >
              <div className="flex flex-wrap items-center justify-center gap-1.5">
                <button
                  type="button"
                  disabled={capturingMapShot}
                  onClick={handleDropToStreetLevel}
                  className="ud-btn-press inline-flex min-h-8 items-center gap-1.5 rounded-full border border-slate-900/10 bg-white/90 px-3 text-xs font-semibold text-[#1d1d1f] transition-colors hover:bg-white disabled:opacity-50"
                >
                  <Eye className="size-3.5 text-[#0071e3]" />
                  <span>落到人视</span>
                </button>
                <button
                  type="button"
                  disabled={capturingMapShot}
                  onClick={() => void handleCaptureWhiteModelShot()}
                  className="ud-btn-press inline-flex min-h-8 items-center gap-1.5 rounded-full bg-[#0071e3] px-3.5 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-[#0077ed] disabled:opacity-60"
                >
                  {capturingMapShot ? (
                    <Loader2 className="size-3.5 animate-spin" />
                  ) : (
                    <Camera className="size-3.5" />
                  )}
                  <span>{capturingMapShot ? "正在截取并送入生图…" : "截取当前视角 → 送入生图"}</span>
                </button>
                <button
                  type="button"
                  disabled={capturingMapShot}
                  onClick={handleExitWhiteModelCapture}
                  className="ud-btn-press inline-flex min-h-8 items-center gap-1 rounded-full px-2.5 text-xs font-medium text-[#515154] transition-colors hover:bg-black/5 hover:text-[#1d1d1f] disabled:opacity-50"
                >
                  <X className="size-3.5" />
                  <span>退出取景</span>
                </button>
              </div>
              {captureError && (
                <p role="alert" className="text-[11px] font-medium text-rose-700">
                  {captureError}
                </p>
              )}
            </div>
          )}
          {live && liveStyle && !drawingMode && !analysisOpen && (
            <div aria-label="本次句法结果" className="pointer-events-auto flex max-w-full flex-wrap items-center justify-center gap-2 rounded-xl bg-white/95 px-3 py-2 text-xs text-slate-700 shadow-sm">
              <button type="button" aria-pressed={showLive} className="font-medium text-[#0066cc]"
                onClick={()=>hideRun(showLive?run?.id:undefined)}>{showLive?"隐藏本次句法":"显示本次句法"}</button>
              {showLive && <>
                <select aria-label="句法着色指标" className="bg-transparent font-semibold" value={syntaxMetric}
                  onChange={e=>setSyntaxMetric(e.target.value as SyntaxMetricKey)}>
                  {SYNTAX_METRICS.map(m=><option key={m.key} value={m.key}>{m.label}</option>)}
                </select>
                {liveStyle.bins.length>0 && <span className="flex items-center gap-1">
                  {liveStyle.bins.length===1?"同值":"低"}
                  {liveStyle.bins.map(bin=><span key={bin.max} title={"分级上限 "+bin.max}
                    className="h-2.5 w-4 rounded-sm" style={{backgroundColor:bin.color}}/>)}
                  {liveStyle.bins.length>1 && "高"}
                </span>}
                {liveStyle.missing>0 && <span>灰色缺测 {liveStyle.missing}</span>}
              </>}
            </div>
          )}
          {solarPopoverOpen && (
            <div className="apple-glass-regular pointer-events-auto rounded-2xl px-3 py-2">
              <div className="flex flex-wrap items-center gap-2">{solarControls}</div>
              <p className="mt-1 text-[11px] text-[#515154]">太阳高度角 {solarState.altitudeDeg}° · GPU 实时阴影</p>
            </div>
          )}
          {(() => {
            const isNarrowToolbar = mapContainerWidth < 860;
            const secondaryTools = (
              <>
                <button type="button" ref={harnessButton} className={STAGE_TOOL} aria-expanded={harnessOpen&&harnessSection==="r0"}
                  aria-controls={harnessOpen ? "ud-harness" : undefined}
                  disabled={!mapLoaded || drawingMode || !activeProjectId || projectViewport?.project_id!==activeProjectId}
                  onClick={()=>{setLayerDrawerOpen(false);setSolarPopoverOpen(false);setMoreToolsOpen(false);setHarnessSection("r0");setHarnessSubTab(undefined);openHarness(harnessOpen&&harnessSection==="r0" ? "" : harnessKey);}}>
                  方案推演
                </button>
                <button type="button" ref={neighborhoodButton} className={STAGE_TOOL} aria-expanded={harnessOpen&&harnessSection==="r1"}
                  aria-controls={harnessOpen&&harnessSection==="r1" ? "ud-harness" : undefined}
                  disabled={!mapLoaded || drawingMode || !activeProjectId || projectViewport?.project_id!==activeProjectId}
                  onClick={()=>{setLayerDrawerOpen(false);setSolarPopoverOpen(false);setMoreToolsOpen(false);setHarnessSection("r1");setHarnessSubTab(undefined);openHarness(harnessOpen&&harnessSection==="r1" ? "" : harnessKey);}}>
                  生活圈推演
                </button>
                <button type="button" className={STAGE_TOOL} aria-expanded={analysisOpen}
                  disabled={!mapLoaded || harnessOpen || drawingMode || !frame?.bounds || typeof projectViewport?.project_version !== "number"}
                  onClick={() => {setLayerDrawerOpen(false); setSolarPopoverOpen(false); setMoreToolsOpen(false); openAnalysis(analysisKey);}}>
                  分析图
                </button>
                <button type="button" className={STAGE_TOOL} aria-expanded={solarPopoverOpen} disabled={!frame?.bounds}
                  onClick={() => { setSolarPopoverOpen(!solarPopoverOpen); setLayerDrawerOpen(false); setMoreToolsOpen(false); }}>
                  <Sun className="size-4" /> 日照
                </button>
                <button type="button" className={STAGE_TOOL} onClick={() => { handleTogglePitch(); setMoreToolsOpen(false); }} aria-pressed={is3DPitch}>
                  {is3DPitch ? "3D 轴测" : "2D 平面"}
                </button>
                <button
                  type="button"
                  className={STAGE_TOOL}
                  aria-pressed={whiteModelCaptureMode}
                  disabled={!mapLoaded || drawingMode || harnessOpen || analysisOpen || !activeProjectId || capturingMapShot}
                  onClick={() => {
                    setMoreToolsOpen(false);
                    if (whiteModelCaptureMode) {
                      handleExitWhiteModelCapture();
                      return;
                    }
                    setLayerDrawerOpen(false);
                    setSolarPopoverOpen(false);
                    setHoverPlot(null);
                    setCaptureError(null);
                    setWhiteModelCaptureMode(true);
                  }}
                  title="切换纯净建筑白模取景，自由旋转或落到人视后送入 AI 生图"
                >
                  <Camera className="size-4" /> 白模取景
                </button>
                <button type="button" className={STAGE_TOOL} onClick={() => { setMoreToolsOpen(false); handleToggleDrawing(); }} disabled={harnessOpen || drawingBoundary} aria-pressed={drawingMode && !drawingBoundary}
                  aria-label={drawingBoundary ? "手绘规划地块" : isSyntaxScopeDrawing ? "退出句法手绘范围" : drawingMode ? "取消绘地" : "手绘规划地块"}>
                  <PenTool className="size-4" />{" "}
                  {isSyntaxScopeDrawing
                    ? `取消句法手绘 (${drawCoords.length})`
                    : drawingMode && !drawingBoundary
                    ? `绘地 (${drawCoords.length})`
                    : "绘地"}
                </button>
                <button type="button" className={STAGE_TOOL} onClick={() => mapRef.current?.zoomOut()}
                  aria-label="缩小地图" title="缩小地图">
                  <Minus className="size-4" />
                </button>
                <button type="button" className={STAGE_TOOL} onClick={() => mapRef.current?.zoomIn()}
                  aria-label="放大地图" title="放大地图">
                  <Plus className="size-4" />
                </button>
                <button type="button" className={STAGE_TOOL} onClick={() => { setMoreToolsOpen(false); handleResetCamera(); }}
                  aria-label="定位研究红线" title="定位研究红线（无红线时显示全部项目图层）" disabled={!frame?.bounds}>
                  <RotateCcw className="size-4" /> 定位红线
                </button>
                {onOpenInspector && (
                  <button type="button" className={STAGE_TOOL} onClick={() => { setMoreToolsOpen(false); onOpenInspector(); }} aria-label="打开地图检查器" title="打开地图检查器">
                    <Sliders className="size-4" />
                  </button>
                )}
              </>
            );
            return (
              <>
                {isNarrowToolbar && moreToolsOpen && (
                  <div
                    role="region"
                    aria-label="更多地图工具"
                    data-testid="map-more-tools-popover"
                    className="apple-glass-regular pointer-events-auto flex max-w-[calc(100%-16px)] flex-wrap items-center justify-center gap-1 rounded-2xl p-1.5 shadow-md"
                    style={FROSTED_HUD_STYLE}
                  >
                    {secondaryTools}
                  </div>
                )}
                <div
                  role="group"
                  aria-label="地图工具"
                  data-testid="map-stage-toolbar"
                  className="apple-glass-clear pointer-events-auto flex max-w-[calc(100%-12px)] items-center gap-0.5 rounded-full p-1"
                >
                  <button
                    type="button"
                    data-testid="map-draw-redline-btn"
                    className={`${STAGE_TOOL} shrink-0 font-semibold text-[#0071e3]`}
                    disabled={drawingMode || !mapLoaded}
                    title="在地图上点击绘制研究红线（自动切换 2D 正俯视，可随时暂停方案推演）"
                    onClick={handleStartRedlineDraw}
                  >
                    <PenTool className="size-3.5" /> 绘制红线
                  </button>
                  <button
                    type="button"
                    data-testid="map-import-redline-btn"
                    className={`${STAGE_TOOL} shrink-0`}
                    disabled={drawingMode}
                    title="导入 SHP / DXF / KML / GeoJSON 研究红线"
                    onClick={() => {
                      setLayerDrawerOpen(false);
                      setSolarPopoverOpen(false);
                      setMoreToolsOpen(false);
                      executeUiAction({ kind: "import_layer", label: "导入红线", params: { layer: "boundary" } });
                    }}
                  >
                    <Upload className="size-3.5" /> 导入红线
                  </button>
                  <button
                    type="button"
                    ref={layerOpener}
                    className={`${STAGE_TOOL} shrink-0`}
                    aria-expanded={layerDrawerOpen}
                    onClick={() => { setLayerDrawerOpen(!layerDrawerOpen); setSolarPopoverOpen(false); setMoreToolsOpen(false); }}
                  >
                    <Layers className="size-3.5" /> 图层
                  </button>
                  {isNarrowToolbar ? (
                    <button
                      type="button"
                      data-testid="map-more-tools-btn"
                      className={`${STAGE_TOOL} shrink-0`}
                      aria-expanded={moreToolsOpen}
                      aria-label="更多工具"
                      title="更多地图工具（推演、日照、2D/3D、白模取景、绘地、缩放）"
                      onClick={() => { setMoreToolsOpen((v) => !v); setLayerDrawerOpen(false); setSolarPopoverOpen(false); }}
                    >
                      <MoreHorizontal className="size-4" /> 更多工具
                    </button>
                  ) : (
                    secondaryTools
                  )}
                  {!mapLoaded && <span role="status" className="sr-only">正在载入地图</span>}
                </div>
              </>
            );
          })()}
        </div>
      ) : (
        <div className="absolute top-3 left-3 z-20 flex flex-col gap-2 max-w-[436px]">
          {/* Primary Bar: Solar Time Slider + Season + 2D/3D Pitch + Reset */}
          <div
            className="ud-glass-panel rounded-2xl px-3 py-2 flex flex-wrap items-center gap-2"
            style={FROSTED_HUD_STYLE}
          >
            {solarControls}

            <button
              type="button"
              onClick={handleTogglePitch}
              className={`ud-btn-press px-2.5 py-1 rounded-lg text-[11px] font-bold border transition-all ${
                is3DPitch
                  ? "bg-[#0071e3] text-white border-[#0071e3] shadow-2xs"
                  : "bg-white/90 text-[#1d1d1f] border-slate-900/[0.08] hover:bg-white"
              }`}
            >
              {is3DPitch ? "3D 轴测" : "2D 平面"}
            </button>

            <button
              type="button"
              onClick={() => setShowEnvelope((v) => !v)}
              className={`ud-btn-press flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] font-semibold border transition-all ${
                showEnvelope
                  ? "bg-[var(--accent-tint)] text-[var(--accent)] border-[var(--accent)]/30"
                  : "bg-white/90 text-[#515154] border-slate-900/[0.08] hover:bg-white"
              }`}
              title="显示/隐藏控规法定限高三维包络盒"
            >
              <Box className="w-3.5 h-3.5" />
              <span>限高盒</span>
            </button>

            <button
              type="button"
              onClick={handleToggleDrawing}
              className={`ud-btn-press flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] font-bold border transition-all ${
                drawingMode
                  ? "bg-[#10b981] text-white border-[#10b981]"
                  : "bg-white/90 text-[#1d1d1f] border-slate-900/[0.08] hover:border-[#0071e3]/40"
              }`}
              title="在地图上点选多边形顶点绘制新规划地块并自定义高度"
            >
              <PenTool className="w-3.5 h-3.5" />
              <span>{drawingMode ? "绘地中…" : "绘地建块"}</span>
            </button>

            <button
              type="button"
              onClick={handleResetCamera}
              className="ud-btn-press p-1.5 rounded-lg bg-white/90 hover:bg-white border border-slate-900/[0.08] text-[#515154]"
              title="定位研究范围" disabled={!frame?.bounds}
            >
              <RotateCcw className="w-3.5 h-3.5" />
            </button>

            <button
              type="button" ref={layerOpener} aria-expanded={layerDrawerOpen}
              onClick={() => setLayerDrawerOpen((v) => !v)}
              className={`ud-btn-press flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-semibold border transition-all ${
                layerDrawerOpen
                  ? "bg-[#1d1d1f] text-white border-[#1d1d1f]"
                  : "bg-white/90 text-[#1d1d1f] border-slate-900/[0.08] hover:bg-white"
              }`}
            >
              <Layers className="w-3.5 h-3.5" />
              <span>图层</span>
            </button>
          </div>

        </div>
      )}

      {!paused && layerDrawerOpen && (
        <FloatingLayerPanel key={layerPane} pane={layerPane} padding={viewportPadding}
          opener={layerOpener} onClose={() => setLayerDrawerOpen(false)}>
          {layerControls}
        </FloatingLayerPanel>
      )}

      {!paused && (isSyntaxScopeDrawing || drawingBoundary) && (
        <div
          data-research-draft={drawingBoundary ? "" : undefined}
          className="ud-glass-panel ud-panel-enter absolute bottom-14 left-1/2 -translate-x-1/2 z-30 rounded-2xl p-3 w-[440px] max-w-[calc(100%-24px)] space-y-2 shadow-lg"
          style={{
            ...FROSTED_HUD_STYLE,
            border: "1px solid rgba(217, 119, 6, 0.55)",
          }}
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-[12px] font-bold flex items-center gap-1.5 text-[#92400e] ud-tabular">
              <PenTool className="w-3.5 h-3.5 text-[#d97706] shrink-0" />
              <span>{drawingBoundary ? "手绘研究红线" : "手绘空间句法计算范围"}（已点 {drawCoords.length} 个顶点 · 左键落点）</span>
            </span>
            <button
              type="button"
              onClick={() => {
                setMapDrawMode("none");
                setDrawCoords([]);
              }}
              disabled={drawingBusy} aria-label={drawingBoundary ? "退出绘制研究红线" : "退出手绘句法范围"}
              className="ud-btn-press p-1 rounded-lg hover:bg-black/5 text-[#515154]"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
          {drawingBoundary && (
            <div role="group" aria-label="研究红线绘制视角" className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <button type="button" disabled={drawingBusy} aria-label="绘制视角切到二维正俯视" onClick={() => setBoundaryView(false)}
                className="rounded-lg border bg-white px-2 py-1 text-[#1d1d1f] disabled:opacity-40">2D 正俯视</button>
              <button type="button" disabled={drawingBusy} aria-label="绘制视角切到三维轴测" onClick={() => setBoundaryView(true)}
                className="rounded-lg border bg-white px-2 py-1 text-[#1d1d1f] disabled:opacity-40">3D 轴测</button>
              <span className="text-[#92400e]">切换保留顶点</span>
            </div>
          )}
          {boundaryError && <p role="alert" className="text-red-700 text-xs">{boundaryError}</p>}
          {drawCoords.length >= 3 && !ringReady && <p role="alert" className="text-xs text-red-700">红线重叠或没有面积，请撤销顶点后重试。</p>}
          <div className="flex items-center justify-between gap-2">
            <button
              type="button"
              onClick={drawingBoundary ? undoBoundary : () => setDrawCoords(undoVertex)}
              aria-keyshortcuts={drawingBoundary ? "Control+Z" : undefined}
              disabled={drawingBusy || drawCoords.length === 0}
              className="ud-btn-press px-2.5 py-1 rounded-lg bg-white border border-slate-900/[0.1] text-[11px] font-semibold text-[#1d1d1f] disabled:opacity-40 flex items-center gap-1"
            >
              <Undo2 className="w-3 h-3" />
              <span>{drawingBoundary ? "撤销顶点 · Ctrl+Z" : "撤销顶点"}</span>
            </button>
            <button
              type="button"
              disabled={!ringReady || drawingBusy}
              onClick={drawingBoundary ? saveBoundary : handleConfirmSyntaxScope}
              className="ud-btn-press px-3 py-1 rounded-lg bg-[#d97706] hover:bg-[#b45309] disabled:opacity-40 text-white text-[11px] font-bold flex items-center gap-1"
            >
              <Check className="w-3.5 h-3.5" />
                <span>{drawingBoundary ? "确认保存研究红线" : "确认句法计算范围（至少 3 点）"}</span>
            </button>
          </div>
        </div>
      )}

      {stageHud
        ? !paused && inspectorControlsTarget && createPortal(inspectorControls, inspectorControlsTarget)
        : inspectorControls}

      {/* Hover Tooltip for 3D Target Plot */}
      {!paused && hoverPlot && (stageHud ? (
        <div
          className="apple-glass-regular pointer-events-none absolute z-10 max-w-48 truncate rounded-lg px-2 py-1 text-xs font-medium text-[#1d1d1f]"
          style={{ left: hoverPlot.x + 12, top: hoverPlot.y - 12 }}
        >
          {hoverPlot.plot.name}
        </div>
      ) : (
        <div
          className="ud-glass-panel pointer-events-none absolute z-30 rounded-xl p-2.5 w-[236px] text-[11.5px] space-y-1.5 ud-tabular"
          style={{
            ...FROSTED_HUD_STYLE,
            left: Math.min(hoverPlot.x + 14, 620),
            top: Math.max(hoverPlot.y - 18, 12),
          }}
        >
          <div className="font-bold text-[#1d1d1f] flex items-center justify-between gap-2">
            <span className="truncate">{hoverPlot.plot.name}</span>
            <span className="text-[10px] px-1.5 py-0.5 rounded-md bg-[#0071e3]/10 text-[#0071e3] shrink-0">
              #{hoverPlot.plot.plot_id}
            </span>
          </div>
          <div className="grid grid-cols-2 gap-x-2.5 gap-y-0.5 text-[11px] text-[#515154]">
            <span>
              规划控高: <strong className="text-[#1d1d1f]">{Number(hoverPlot.plot.effective_height_m || 12).toFixed(1)}m</strong>
            </span>
            <span>
              方案限高: <strong className="text-[#1d1d1f]">≤{Number(hoverPlot.plot.height_limit_m || 24).toFixed(0)}m</strong>
            </span>
            <span>建筑栋数: {Number.isFinite(hoverPlot.plot.bldg_count) ? hoverPlot.plot.bldg_count + " 栋" : "未采集"}</span>
            <span>容积率: {Number.isFinite(hoverPlot.plot.far) ? Number(hoverPlot.plot.far).toFixed(2) : "未采集"}</span>
            <span>
              建筑密度: {Number.isFinite(hoverPlot.plot.bcr) ? bcrToPercent(hoverPlot.plot.bcr, 0).toFixed(1) + "%" : "未采集"}
            </span>
            <span>
              绿视率: {Number.isFinite(hoverPlot.plot.gvi_mean) ? percentPointValue(hoverPlot.plot.gvi_mean, 0).toFixed(1) + "%" : "未采集"}
            </span>
            <span>
              POI密度: {Number.isFinite(hoverPlot.plot.poi_density) ? Number(hoverPlot.plot.poi_density).toFixed(1) : "未采集"}
            </span>
            <span>
              句法整合: {Number.isFinite(hoverPlot.plot.syntax_int_mean) ? Number(hoverPlot.plot.syntax_int_mean).toFixed(2) : "未采集"}
            </span>
          </div>
          <div className="text-[10px] text-[#0071e3] font-semibold pt-0.5 border-t border-slate-900/[0.06]">
            点击可查看地块详情，不会改变设计地块
          </div>
        </div>
      ))}

      {/* Bottom-Right DepthMapX & Solar Legend Pill */}
      {!stageHud && <div
        className="ud-glass-panel absolute bottom-3 right-12 z-20 rounded-xl px-3 py-1.5 flex items-center gap-3 text-[11px] text-[#1d1d1f] ud-tabular"
        style={FROSTED_HUD_STYLE}
      >
        <div className="flex items-center gap-1.5">
          <span className="font-semibold text-[#515154]">句法色阶:</span>
          <span className="w-16 h-2 rounded-full bg-gradient-to-r from-[#2563eb] via-[#10b981] to-[#e11d48]" />
          <span className="text-[10px] text-[#515154]">低 → 高</span>
        </div>
        <div className="h-3 w-[1px] bg-slate-900/[0.1]" />
        <div className="text-[10.5px] text-[#515154]">
          太阳高度角 {solarState.altitudeDeg}° · GPU实时阴影
        </div>
        <div className="h-3 w-[1px] bg-slate-900/[0.1]" />
        <div
          className="text-[10.5px] font-semibold text-[#0071e3] ud-tabular"
          title={
            unlockFpsActive
              ? "已解除 VSync 帧率上限（菜单栏「性能与渲染」可切换）"
              : "跟随显示器原生刷新率同步（菜单栏「性能与渲染」可解除 VSync 封顶）"
          }
        >
          {liveFps} FPS {unlockFpsActive ? "· 无上限" : "· 原生刷"}
        </div>
      </div>}
    </div>
  );
};

export default SpatialMap3D;
