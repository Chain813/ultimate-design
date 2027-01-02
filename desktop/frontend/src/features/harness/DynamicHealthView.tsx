import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Building2,
  ClipboardCheck,
  Download,
  Eye,
  EyeOff,
  History,
  RefreshCw,
  Save,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  TrainFront,
  Upload,
} from "lucide-react";
import { triggerTemplateDownload } from "../../components/ui/DataAcquisitionGuideSheet";
import { SpatialSourcePicker } from "../../components/ui/SpatialSourcePicker";
import { button, card, hint, input, primary, row, statTile } from "./HarnessControls";
import type { Project } from "./contract";
import type { HarnessOverlay } from "./overlay";
import { parseOptionalNumber } from "./sp2Logic";
import {
  getHealthScorecard,
  runFacilityE2sfca,
  runMorphologyEvolution,
  runTransitIsochrone,
  runVitalityTidal,
  saveHealthScorecard,
  saveMorphologyEpoch,
  uploadTransitFeed,
  type FacilityCategoryKey,
  type FacilityE2sfcaRequest,
  type FacilityE2sfcaResponse,
  type HealthScorecardGetResponse,
  type HealthStatus,
  type MorphologyEpochSummary,
  type MorphologyEvolutionResponse,
  type TransitFeedSummary,
  type TransitIsochroneRequest,
  type TransitIsochroneResponse,
  type VitalityTidalRequest,
  type VitalityTidalResponse,
} from "./healthClient";
import {
  buildHealthOverlayLegend,
  FACILITY_CATEGORY_OPTIONS,
  formatHealthAreaKm2,
  formatHealthMetric,
  formatHealthMultiplier,
  formatHealthPercent,
  formatHealthSignedDelta,
  hasNighttimeTransitDesert,
  HEALTH_MISSING_LABEL,
  healthStatusMeta,
  isPiiForbiddenError,
  normalizeHealthOverlay,
  parseEpochYear,
  parseOptionalJsonPayload,
  parseTransitFeedInput,
  parseVitalityInputJson,
  summarizeHealthScorecard,
  vitalityTypologyMeta,
  type HealthOverlaySource,
} from "./healthLogic";

const DEMO_TRANSIT_FEED = JSON.stringify({
  title: "【教学示例】示范片区公交与轨道线网",
  stops: [
    { stop_id: "S1", name: "伪满皇宫站", lat: 43.9005, lon: 125.3422, mode: "rail" },
    { stop_id: "S2", name: "光复北路站", lat: 43.8975, lon: 125.3385, mode: "bus" },
    { stop_id: "S3", name: "东站广场站", lat: 43.8958, lon: 125.3368, mode: "bus" },
  ],
  lines: [
    { line_id: "L4", name: "轨道交通4号线", mode: "rail", stop_ids: ["S1"], peak_headway_min: 5, offpeak_headway_min: 10 },
    { line_id: "B264", name: "264路公交", mode: "bus", stop_ids: ["S1", "S2", "S3"], peak_headway_min: 8, offpeak_headway_min: 18 },
  ],
});

const DEMO_E2SFCA_DEMAND = JSON.stringify([
  {
    zone_id: "demo_Z1",
    name: "【教学示例】东站居住组团",
    pop_total: 2400,
    age_0_6_pop: 165,
    age_6_12_pop: 210,
    age_65_plus_pop: 440,
    geometry: { type: "Point", coordinates: [125.3376, 43.8968] },
  },
  {
    zone_id: "demo_Z2",
    name: "【教学示例】光复路历史街区",
    pop_total: 1850,
    age_0_6_pop: 120,
    age_6_12_pop: 150,
    age_65_plus_pop: 480,
    geometry: { type: "Point", coordinates: [125.3404, 43.8986] },
  },
  {
    zone_id: "demo_Z3",
    name: "【教学示例】陕西路商住片区",
    pop_total: 2100,
    age_0_6_pop: 145,
    age_6_12_pop: 185,
    age_65_plus_pop: 360,
    geometry: { type: "Point", coordinates: [125.3392, 43.8975] },
  },
]);

const DEMO_E2SFCA_FACILITIES = JSON.stringify([
  {
    facility_id: "demo_KG1",
    name: "【教学示例】示范中心幼儿园",
    category: "kindergarten",
    capacity_value: 180,
    capacity_unit: "seats",
    geometry: { type: "Point", coordinates: [125.3388, 43.8974] },
  },
  {
    facility_id: "demo_ELD1",
    name: "【教学示例】社区日间照料中心",
    category: "elderly_care",
    capacity_value: 60,
    capacity_unit: "beds",
    geometry: { type: "Point", coordinates: [125.3402, 43.8982] },
  },
  {
    facility_id: "demo_CH1",
    name: "【教学示例】街道社区卫生服务中心",
    category: "community_health",
    capacity_value: 12,
    capacity_unit: "doctors",
    geometry: { type: "Point", coordinates: [125.3380, 43.8970] },
  },
]);

const DEMO_VITALITY_TIDAL = JSON.stringify([
  { zone_id: "demo_Z1", name: "【教学示例】历史文化核心区", period: "morning_peak", count: 620, geometry: { type: "Point", coordinates: [125.3388, 43.8978] } },
  { zone_id: "demo_Z1", name: "【教学示例】历史文化核心区", period: "midday", count: 980, geometry: { type: "Point", coordinates: [125.3388, 43.8978] } },
  { zone_id: "demo_Z1", name: "【教学示例】历史文化核心区", period: "evening_peak", count: 840, geometry: { type: "Point", coordinates: [125.3388, 43.8978] } },
  { zone_id: "demo_Z1", name: "【教学示例】历史文化核心区", period: "night", count: 290, geometry: { type: "Point", coordinates: [125.3388, 43.8978] } },
  { zone_id: "demo_Z2", name: "【教学示例】站前办公组团", period: "morning_peak", count: 1120, geometry: { type: "Point", coordinates: [125.3412, 43.8992] } },
  { zone_id: "demo_Z2", name: "【教学示例】站前办公组团", period: "night", count: 110, geometry: { type: "Point", coordinates: [125.3412, 43.8992] } },
]);

const DEMO_EPOCH_BUILDINGS = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_hb_1", height_m: 12, floors: 4, name: "【教学示例】历史街区建筑 A" },
      geometry: { type: "Polygon", coordinates: [[[125.3380, 43.8974], [125.3386, 43.8974], [125.3386, 43.8979], [125.3380, 43.8979], [125.3380, 43.8974]]] },
    },
    {
      type: "Feature",
      properties: { id: "demo_hb_2", height_m: 18, floors: 6, name: "【教学示例】历史街区建筑 B" },
      geometry: { type: "Polygon", coordinates: [[[125.3390, 43.8975], [125.3397, 43.8975], [125.3397, 43.8981], [125.3390, 43.8981], [125.3390, 43.8975]]] },
    },
  ],
});

const DEMO_EPOCH_ROADS = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_hr_1", name: "【教学示例】街区骨干路" },
      geometry: { type: "LineString", coordinates: [[125.3375, 43.8972], [125.3402, 43.8972]] },
    },
  ],
});

export interface DynamicHealthViewProps {
  project: Project;
  active?: boolean;
  onOverlay: (value: HarnessOverlay | null) => void;
}

const TONE_BADGE: Record<HealthStatus | "neutral", string> = {
  ok: "bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] text-[var(--status-ok,#248a3d)]",
  blocked: "bg-[var(--status-err-tint,rgba(215,0,21,0.09))] text-[var(--status-err,#d70015)]",
  insufficient_data: "bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] text-[var(--status-warn,#b25000)]",
  neutral: "bg-[var(--surface-secondary,#efeff4)] text-[var(--label-secondary,#6e6e73)]",
};

const ALL_CATEGORIES: FacilityCategoryKey[] = FACILITY_CATEGORY_OPTIONS.map((c) => c.key);

function isAbortError(err: unknown): boolean {
  return typeof err === "object" && err !== null && (err as { name?: unknown }).name === "AbortError";
}

function StatusPill({
  status,
  tone,
  label,
}: {
  status?: string | null;
  tone?: HealthStatus | "neutral";
  label?: string;
}) {
  const meta = tone ? { tone, label: label ?? HEALTH_MISSING_LABEL } : healthStatusMeta(status);
  return (
    <span
      className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${TONE_BADGE[meta.tone]}`}
    >
      {label ?? meta.label}
    </span>
  );
}

function OverlayToggleRow({
  source,
  featureCount,
  activeSource,
  onShow,
  onClear,
}: {
  source: HealthOverlaySource;
  featureCount: number;
  activeSource: HealthOverlaySource | null;
  onShow: (src: HealthOverlaySource) => void;
  onClear: () => void;
}) {
  if (featureCount <= 0) return null;
  const showing = activeSource === source;
  return (
    <div className={row + " pt-1"}>
      {showing ? (
        <button
          type="button"
          className={button + " !min-h-7 !px-2 text-[11px]"}
          onClick={onClear}
        >
          <EyeOff size={12} aria-hidden="true" /> 清除图层叠加
        </button>
      ) : (
        <button
          type="button"
          className={button + " !min-h-7 !px-2 text-[11px]"}
          onClick={() => onShow(source)}
        >
          <Eye size={12} aria-hidden="true" /> 叠加至地图 ({featureCount})
        </button>
      )}
    </div>
  );
}

function arrayBufferToBase64(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf);
  const chunkSize = 0x8000;
  let binary = "";
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const slice = bytes.subarray(i, i + chunkSize);
    binary += String.fromCharCode(...slice);
  }
  return btoa(binary);
}

export function DynamicHealthView({ project, active = true, onOverlay }: DynamicHealthViewProps) {
  const projectId = project.project;

  // Scorecard & global status
  const [scorecard, setScorecard] = useState<HealthScorecardGetResponse | null>(null);
  const [scorecardLoading, setScorecardLoading] = useState(false);
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  // Active map overlay state
  const [activeOverlaySource, setActiveOverlaySource] = useState<HealthOverlaySource | null>(null);
  const [selectedRef, setSelectedRef] = useState("");

  // Card 1: Transit Isochrone state
  const [departureTime, setDepartureTime] = useState("08:00");
  const [offpeakTime, setOffpeakTime] = useState("21:00");
  const [periodMode, setPeriodMode] = useState<"auto" | "peak" | "offpeak">("auto");
  const [transitFeedInput, setTransitFeedInput] = useState("");
  const [gtfsZipBase64, setGtfsZipBase64] = useState("");
  const [gtfsFileName, setGtfsFileName] = useState("");
  const [latestFeed, setLatestFeed] = useState<TransitFeedSummary | null>(null);
  const [transitResult, setTransitResult] = useState<TransitIsochroneResponse | null>(null);

  // Card 2: Facility E2SFCA state
  const [selectedCategories, setSelectedCategories] = useState<FacilityCategoryKey[]>(ALL_CATEGORIES);
  const [benchmarkMode, setBenchmarkMode] = useState<"age_cohort" | "per_1000_pop">("age_cohort");
  const [overloadThresholdStr, setOverloadThresholdStr] = useState("1.15");
  const [elderlyBedsStr, setElderlyBedsStr] = useState("");
  const [e2sfcaDemandJson, setE2sfcaDemandJson] = useState("");
  const [e2sfcaFacilitiesJson, setE2sfcaFacilitiesJson] = useState("");
  const [e2sfcaResult, setE2sfcaResult] = useState<FacilityE2sfcaResponse | null>(null);

  // Card 3: Zero-PII Vitality Tidal state
  const [vitalityJson, setVitalityJson] = useState("");
  const [vitalityMinActiveStr, setVitalityMinActiveStr] = useState("");
  const [vitalityError, setVitalityError] = useState("");
  const [vitalityResult, setVitalityResult] = useState<VitalityTidalResponse | null>(null);

  // Card 4: Multi-Epoch Morphology state
  const [epochYearStr, setEpochYearStr] = useState("");
  const [epochLabelStr, setEpochLabelStr] = useState("");
  const [epochBuildingsJson, setEpochBuildingsJson] = useState("");
  const [epochRoadsJson, setEpochRoadsJson] = useState("");
  const [morphologyEpochs, setMorphologyEpochs] = useState<MorphologyEpochSummary[]>([]);
  const [morphologyResult, setMorphologyResult] = useState<MorphologyEvolutionResponse | null>(null);

  // Concurrency, abort, and stale-project refs
  const activeProjectRef = useRef(projectId);
  activeProjectRef.current = projectId;
  const prevProjectRef = useRef(projectId);
  const scorecardCtrlRef = useRef<AbortController | null>(null);
  const actionCtrlRef = useRef<AbortController | null>(null);
  const fetchedProjectRef = useRef<string>("");
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const beginAction = (label: string): { ctrl: AbortController; reqProjectId: string } | null => {
    if (actionCtrlRef.current || !activeProjectRef.current) return null;
    const ctrl = new AbortController();
    actionCtrlRef.current = ctrl;
    setBusy(label);
    setError("");
    setNotice("");
    return { ctrl, reqProjectId: activeProjectRef.current };
  };

  const finishAction = (ctrl: AbortController) => {
    if (actionCtrlRef.current === ctrl) {
      actionCtrlRef.current = null;
      setBusy("");
    }
  };

  // Abort all in-flight requests on unmount
  useEffect(() => {
    return () => {
      scorecardCtrlRef.current?.abort();
      scorecardCtrlRef.current = null;
      actionCtrlRef.current?.abort();
      actionCtrlRef.current = null;
    };
  }, []);

  // Reset transient state on project switch
  useEffect(() => {
    activeProjectRef.current = projectId;
    if (prevProjectRef.current === projectId) return;
    prevProjectRef.current = projectId;
    fetchedProjectRef.current = "";
    scorecardCtrlRef.current?.abort();
    scorecardCtrlRef.current = null;
    actionCtrlRef.current?.abort();
    actionCtrlRef.current = null;

    setScorecard(null);
    setScorecardLoading(false);
    setBusy("");
    setNotice("");
    setError("");
    setActiveOverlaySource(null);
    setSelectedRef("");
    setTransitFeedInput("");
    setGtfsZipBase64("");
    setGtfsFileName("");
    setLatestFeed(null);
    setTransitResult(null);
    setE2sfcaDemandJson("");
    setE2sfcaFacilitiesJson("");
    setE2sfcaResult(null);
    setVitalityJson("");
    setVitalityMinActiveStr("");
    setVitalityError("");
    setVitalityResult(null);
    setEpochYearStr("");
    setEpochLabelStr("");
    setEpochBuildingsJson("");
    setEpochRoadsJson("");
    setMorphologyEpochs([]);
    setMorphologyResult(null);
  }, [projectId]);

  // Read-only scorecard loader
  const fetchScorecard = useCallback(
    async (
      targetProjectId: string,
      mode: "hydrate_missing" | "replace" | "meta_only" = "hydrate_missing",
    ) => {
      if (!targetProjectId) return;
      scorecardCtrlRef.current?.abort();
      const ctrl = new AbortController();
      scorecardCtrlRef.current = ctrl;
      setScorecardLoading(true);
      try {
        const data = await getHealthScorecard(targetProjectId, ctrl.signal);
        if (ctrl.signal.aborted || activeProjectRef.current !== targetProjectId) return;
        setScorecard(data);
        if (mode === "replace") {
          setLatestFeed(data.latest_transit_feed ?? null);
        } else if (data.latest_transit_feed) {
          setLatestFeed(data.latest_transit_feed);
        }
        if (Array.isArray(data.morphology_epochs)) {
          setMorphologyEpochs(
            [...data.morphology_epochs].sort((a, b) => a.epoch_year - b.epoch_year),
          );
        }
        if (mode === "replace") {
          setTransitResult(data.transit_isochrone ?? null);
          setE2sfcaResult(data.facility_e2sfca ?? null);
          setVitalityResult(data.vitality_tidal ?? null);
          setMorphologyResult(data.morphology_evolution ?? null);
        } else if (mode === "hydrate_missing") {
          if (data.transit_isochrone) setTransitResult((prev) => prev ?? data.transit_isochrone ?? null);
          if (data.facility_e2sfca) setE2sfcaResult((prev) => prev ?? data.facility_e2sfca ?? null);
          if (data.vitality_tidal) setVitalityResult((prev) => prev ?? data.vitality_tidal ?? null);
          if (data.morphology_evolution) {
            setMorphologyResult((prev) => prev ?? data.morphology_evolution ?? null);
          }
        }
      } catch (e) {
        if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== targetProjectId) return;
        setError(e instanceof Error ? e.message : "读取动态城乡体检总览失败。");
      } finally {
        if (scorecardCtrlRef.current === ctrl) {
          scorecardCtrlRef.current = null;
          setScorecardLoading(false);
        }
      }
    },
    [],
  );

  // Auto-fetch read-only scorecard upon entering the tab or switching project
  useEffect(() => {
    if (!active || !projectId) return;
    if (fetchedProjectRef.current === projectId) return;
    fetchedProjectRef.current = projectId;
    void fetchScorecard(projectId, "hydrate_missing");
  }, [active, projectId, fetchScorecard]);

  // Derive normalized active overlay for the map
  const activeOverlayCollection = useMemo(() => {
    if (!activeOverlaySource) return null;
    if (activeOverlaySource === "transit") {
      return normalizeHealthOverlay(transitResult?.overlay_geojson, "transit");
    }
    if (activeOverlaySource === "e2sfca") {
      return normalizeHealthOverlay(e2sfcaResult?.overlay_geojson, "e2sfca");
    }
    if (activeOverlaySource === "vitality") {
      return normalizeHealthOverlay(vitalityResult?.overlay_geojson, "vitality");
    }
    if (activeOverlaySource === "morphology") {
      return normalizeHealthOverlay(morphologyResult?.overlay_geojson, "morphology");
    }
    return null;
  }, [activeOverlaySource, transitResult, e2sfcaResult, vitalityResult, morphologyResult]);

  // Push overlay cleanly when active; clear on deactivate/unmount
  useEffect(() => {
    if (!active) return;
    if (!activeOverlayCollection) {
      onOverlay(null);
      return;
    }
    onOverlay({
      data: activeOverlayCollection,
      selected: selectedRef,
      pick: (ref) => setSelectedRef(ref),
    });
    return () => onOverlay(null);
  }, [active, activeOverlayCollection, selectedRef, onOverlay]);

  const scorecardSummary = useMemo(
    () =>
      summarizeHealthScorecard(scorecard, {
        transit: transitResult,
        e2sfca: e2sfcaResult,
        vitality: vitalityResult,
        morphology: morphologyResult,
      }),
    [scorecard, transitResult, e2sfcaResult, vitalityResult, morphologyResult],
  );

  // Save composite scorecard snapshot
  const handleSaveScorecard = async () => {
    const flight = beginAction("正在保存 2025 城市体检综合总览卡");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const res = await saveHealthScorecard(
        { project_id: reqProjectId, title: `城市体检总览_${reqProjectId}` },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setNotice(
        res.persisted
          ? `已保存城市体检综合总览卡（编号 ${res.assessment_id ?? "已落盘"}）。`
          : `体检总览状态：${healthStatusMeta(res.status).label}（暂未落盘）。`,
      );
      void fetchScorecard(reqProjectId, "meta_only");
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "保存城市体检综合总览卡失败。");
    } finally {
      finishAction(ctrl);
    }
  };

  // Card 1: GTFS ZIP / JSON file picker handler
  const handleTransitFileChange = async (file: File | null) => {
    if (!file) return;
    setError("");
    const lower = file.name.toLowerCase();
    try {
      if (lower.endsWith(".zip")) {
        if (file.size > 25 * 1024 * 1024) {
          setError("GTFS 压缩包不能超过 25 MB。");
          return;
        }
        const buf = await file.arrayBuffer();
        setGtfsZipBase64(arrayBufferToBase64(buf));
        setGtfsFileName(file.name.slice(0, 120));
        setTransitFeedInput("");
        setNotice(`已载入 GTFS 压缩包「${file.name}」，点击「上传公交线网」即可入库。`);
      } else {
        const text = await file.text();
        setTransitFeedInput(text);
        setGtfsZipBase64("");
        setGtfsFileName(file.name.slice(0, 120));
        setNotice(`已载入线网文件「${file.name}」。`);
      }
    } catch {
      setError("读取公交线网文件失败，请确认文件可读且未损坏。");
    }
  };

  // Card 1: Upload Transit Feed
  const handleUploadTransitFeed = async () => {
    const parsed = parseTransitFeedInput(transitFeedInput, gtfsZipBase64);
    if (parsed.error) {
      setError(parsed.error);
      return;
    }
    if (!parsed.transit_network && !parsed.gtfs_zip_base64) {
      setError("请先粘贴公交时刻表 JSON 或选择 GTFS ZIP 文件后再上传。");
      return;
    }
    const flight = beginAction("正在上传公交/轨交时刻表数据");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const res = await uploadTransitFeed(
        {
          project_id: reqProjectId,
          ...(parsed.transit_network ? { transit_network: parsed.transit_network } : {}),
          ...(parsed.gtfs_zip_base64 ? { gtfs_zip_base64: parsed.gtfs_zip_base64 } : {}),
          ...(gtfsFileName ? { title: gtfsFileName.slice(0, 120) } : {}),
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setLatestFeed(res.feed);
      setGtfsZipBase64("");
      setGtfsFileName("");
      setTransitFeedInput("");
      setNotice(
        `已入库公交线网（${res.feed.stop_count} 站 / ${res.feed.line_count} 线 / 轨交 ${res.feed.rail_stop_count} 站）。`,
      );
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "上传公交线网失败。");
    } finally {
      finishAction(ctrl);
    }
  };

  // Card 1: Run Transit Isochrone
  const handleRunTransitIsochrone = async () => {
    const parsed = parseTransitFeedInput(transitFeedInput, gtfsZipBase64);
    if (parsed.error) {
      setError(parsed.error);
      return;
    }
    const flight = beginAction("正在计算多模式公交/轨交等时圈");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const peakDep = departureTime.trim() || "08:00";
      const offpeakDep = offpeakTime.trim() || "21:00";
      const activeDeparture = periodMode === "offpeak" ? offpeakDep : peakDep;
      const payload: TransitIsochroneRequest = {
        project_id: reqProjectId,
        ...(latestFeed?.feed_id && !parsed.transit_network && !parsed.gtfs_zip_base64
          ? { feed_id: latestFeed.feed_id }
          : {}),
        ...(parsed.transit_network ? { transit_network: parsed.transit_network } : {}),
        ...(parsed.gtfs_zip_base64 ? { gtfs_zip_base64: parsed.gtfs_zip_base64 } : {}),
        departure_time_hhmm: activeDeparture,
        peak_departure_hhmm: peakDep,
        offpeak_departure_hhmm: offpeakDep,
        period_mode: periodMode,
        thresholds_min: [15, 30, 45],
        persist: true,
      };
      const res = await runTransitIsochrone(payload, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setTransitResult(res);
      if (res.overlay_geojson?.features?.length) {
        setActiveOverlaySource("transit");
        setSelectedRef("");
      }
      setNotice(`公交/轨交等时圈计算完成（状态：${healthStatusMeta(res.status).label} · ${res.reason_code}）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "多模式公交/轨交等时圈计算失败。");
    } finally {
      finishAction(ctrl);
    }
  };

  // Card 2: Toggle category checkbox
  const toggleCategory = (key: FacilityCategoryKey) => {
    setSelectedCategories((prev) =>
      prev.includes(key) ? prev.filter((item) => item !== key) : [...prev, key],
    );
  };

  // Card 2: Run E2SFCA
  const handleRunFacilityE2sfca = async () => {
    const demandParsed = parseOptionalJsonPayload(e2sfcaDemandJson, "需求片区");
    const facParsed = parseOptionalJsonPayload(e2sfcaFacilitiesJson, "公服设施");
    if (demandParsed.error || facParsed.error) {
      setError(demandParsed.error || facParsed.error || "");
      return;
    }
    const flight = beginAction("正在运行分龄公服 E2SFCA 供需校核");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const payload: FacilityE2sfcaRequest = {
        project_id: reqProjectId,
        ...(selectedCategories.length > 0 ? { categories: selectedCategories } : {}),
        benchmark_mode: benchmarkMode,
        ...(demandParsed.value !== undefined ? { demand_zones: demandParsed.value } : {}),
        ...(facParsed.value !== undefined ? { facilities: facParsed.value } : {}),
        persist: true,
      };
      const ov = parseOptionalNumber(overloadThresholdStr);
      const beds = parseOptionalNumber(elderlyBedsStr);
      if (ov !== undefined) payload.overload_threshold = ov;
      if (beds !== undefined) payload.elderly_beds_per_1000_seniors = beds;

      const res = await runFacilityE2sfca(payload, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setE2sfcaResult(res);
      if (res.overlay_geojson?.features?.length) {
        setActiveOverlaySource("e2sfca");
        setSelectedRef("");
      }
      const overall = res.overall_status ?? res.status;
      setNotice(`分龄公服 E2SFCA 校核完成（状态：${healthStatusMeta(overall).label} · ${res.reason_code}）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "分龄公服 E2SFCA 供需校核失败。");
    } finally {
      finishAction(ctrl);
    }
  };

  // Card 3: Run Zero-PII Vitality Tidal
  const handleRunVitalityTidal = async () => {
    setVitalityError("");
    const parsed = parseVitalityInputJson(vitalityJson);
    if (parsed.error) {
      setVitalityError(parsed.error);
      return;
    }
    if (parsed.piiOffenders.length > 0) {
      setVitalityError(
        `PII_COLUMN_FORBIDDEN：前端隐私防火墙已拦截敏感个人字段（${parsed.piiOffenders.join("、")}）。本模块仅接受聚合片区/网格统计计数，严禁提交手机号、IMSI、IMEI、MAC、身份证、用户ID或设备ID等个人标识。`,
      );
      return;
    }

    const flight = beginAction("正在运行昼夜人群活力潮汐诊断");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const payload: VitalityTidalRequest = {
        project_id: reqProjectId,
        ...(parsed.records ? { records: parsed.records } : {}),
        ...(parsed.zones !== undefined ? { zones: parsed.zones } : {}),
        ...(parsed.columns !== undefined ? { columns: parsed.columns } : {}),
        ...(parsed.metadata ? { metadata: parsed.metadata } : {}),
        persist: true,
      };
      const minActive = parseOptionalNumber(vitalityMinActiveStr);
      if (minActive !== undefined) payload.min_active_threshold = minActive;

      const res = await runVitalityTidal(payload, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setVitalityResult(res);
      if (res.overlay_geojson?.features?.length) {
        setActiveOverlaySource("vitality");
        setSelectedRef("");
      }
      setNotice(`昼夜人群活力潮汐诊断完成（状态：${healthStatusMeta(res.status).label} · ${res.reason_code}）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      if (isPiiForbiddenError(e)) {
        const rawMsg = e instanceof Error ? e.message : String(e);
        setVitalityError(
          `PII_COLUMN_FORBIDDEN：服务端隐私安全校验拒绝本次请求。仅接受聚合片区/网格人数统计，严禁手机/IMSI/IMEI/MAC/身份证等个人标识。（${rawMsg}）`,
        );
      } else {
        setVitalityError(e instanceof Error ? e.message : "昼夜人群活力潮汐诊断失败。");
      }
    } finally {
      finishAction(ctrl);
    }
  };

  // Card 4: Save Historical Morphology Epoch
  const handleSaveEpoch = async () => {
    const yearParsed = parseEpochYear(epochYearStr);
    if (yearParsed.error || yearParsed.year === null) {
      setError(yearParsed.error || "请输入有效的历史时期年份。");
      return;
    }
    const bldgParsed = parseOptionalJsonPayload(epochBuildingsJson, "历史建筑基底");
    const roadParsed = parseOptionalJsonPayload(epochRoadsJson, "历史路网");
    if (bldgParsed.error || roadParsed.error) {
      setError(bldgParsed.error || roadParsed.error || "");
      return;
    }
    if (bldgParsed.value === undefined) {
      setError("保存时期快照时必须提供该时期的建筑基底 GeoJSON。");
      return;
    }

    const flight = beginAction(`正在保存 ${yearParsed.year} 期历史肌理快照`);
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const res = await saveMorphologyEpoch(
        {
          project_id: reqProjectId,
          epoch_year: yearParsed.year,
          ...(epochLabelStr.trim() ? { label: epochLabelStr.trim() } : {}),
          buildings: bldgParsed.value,
          ...(roadParsed.value !== undefined ? { roads: roadParsed.value } : {}),
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setMorphologyEpochs((prev) => {
        const filtered = prev.filter(
          (item) => item.epoch_id !== res.epoch.epoch_id && item.epoch_year !== res.epoch.epoch_year,
        );
        return [...filtered, res.epoch].sort((a, b) => a.epoch_year - b.epoch_year);
      });
      setNotice(
        `已入库 ${res.epoch.epoch_year} 年肌理快照（建筑 ${res.epoch.building_count} 栋）。`,
      );
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "保存历史时期快照失败。");
    } finally {
      finishAction(ctrl);
    }
  };

  // Card 4: Run Morphology Evolution Comparison
  const handleRunMorphologyEvolution = async () => {
    const flight = beginAction("正在运行多期历史肌理演变对比");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const res = await runMorphologyEvolution(
        {
          project_id: reqProjectId,
          persist: true,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setMorphologyResult(res);
      if (res.overlay_geojson?.features?.length) {
        setActiveOverlaySource("morphology");
        setSelectedRef("");
      }
      setNotice(`多期历史肌理演变对比完成（状态：${healthStatusMeta(res.status).label} · ${res.reason_code}）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "多期历史肌理演变对比失败。");
    } finally {
      finishAction(ctrl);
    }
  };

  const transitDesert = useMemo(() => hasNighttimeTransitDesert(transitResult), [transitResult]);
  const vitalityTypo = useMemo(
    () => vitalityTypologyMeta(vitalityResult?.district_typology),
    [vitalityResult],
  );
  const activeLegend = useMemo(
    () => (activeOverlaySource ? buildHealthOverlayLegend(activeOverlaySource) : []),
    [activeOverlaySource],
  );
  const disclaimerText =
    scorecard?.disclaimer ||
    transitResult?.disclaimer ||
    e2sfcaResult?.disclaimer ||
    vitalityResult?.disclaimer ||
    morphologyResult?.disclaimer ||
    "";

  const e2sfcaCategoryEntries = useMemo(
    () => Object.values(e2sfcaResult?.categories ?? {}),
    [e2sfcaResult],
  );

  return (
    <div className="flex flex-col gap-2.5" data-testid="dynamic-health-view">
      {/* Top Card: 2025 城市体检综合总览卡 */}
      <section className={card} data-testid="health-scorecard-card">
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <ClipboardCheck
              size={14}
              aria-hidden="true"
              className="shrink-0 text-[var(--accent,#0071e3)]"
            />
            <b className="truncate text-xs">2025 城市体检综合总览卡</b>
          </div>
          <StatusPill tone={scorecardSummary.overallTone} label={scorecardSummary.overallLabel} />
        </div>

        <div className="space-y-1">
          <div className="flex items-center justify-between text-[11px] text-[var(--label-secondary,#6e6e73)]">
            <span>
              体检维度完成度{" "}
              <strong className="font-semibold tabular-nums text-[var(--label-primary,#1d1d1f)]">
                {scorecardSummary.completedDimensions} / {scorecardSummary.totalDimensions}
              </strong>
            </span>
            <span className="tabular-nums">{scorecardSummary.completionPct}%</span>
          </div>
          <div
            className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-secondary,#efeff4)]"
            aria-hidden="true"
          >
            <div
              className="h-full rounded-full bg-[var(--accent,#0071e3)] transition-[width] duration-200"
              style={{ width: `${scorecardSummary.completionPct}%` }}
            />
          </div>
        </div>

        <div className="grid grid-cols-2 gap-1.5">
          {scorecardSummary.dimensions.map((dim) => {
            const isOverlayActive = activeOverlaySource === dim.key;
            return (
              <button
                key={dim.key}
                type="button"
                disabled={!dim.hasOverlay}
                onClick={() => {
                  if (!dim.hasOverlay) return;
                  setActiveOverlaySource(isOverlayActive ? null : dim.key);
                  setSelectedRef("");
                }}
                className={`${statTile} !p-2 text-left transition-colors ${
                  isOverlayActive
                    ? "!border-[var(--accent,#0071e3)] ring-1 ring-[var(--accent,#0071e3)]"
                    : ""
                } ${dim.hasOverlay ? "cursor-pointer hover:bg-[var(--surface-secondary,#efeff4)]" : "cursor-default"}`}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="truncate text-[11px] font-semibold text-[var(--label-primary,#1d1d1f)]">
                    {dim.title}
                  </span>
                  <StatusPill status={dim.status} />
                </div>
                <p className="mt-1 truncate text-[10.5px] tabular-nums text-[var(--label-secondary,#6e6e73)]">
                  {dim.summaryText}
                </p>
              </button>
            );
          })}
        </div>

        <div className={row}>
          <button
            type="button"
            data-testid="health-scorecard-refresh"
            className={button + " flex-1"}
            disabled={!projectId || scorecardLoading || !!busy}
            onClick={() => void fetchScorecard(projectId, "replace")}
          >
            <RefreshCw size={12} aria-hidden="true" className={scorecardLoading ? "animate-spin" : ""} />
            {scorecardLoading ? "读取中…" : "刷新只读总览"}
          </button>
          <button
            type="button"
            data-testid="health-scorecard-save"
            className={button + " flex-1"}
            disabled={!projectId || !!busy}
            onClick={() => void handleSaveScorecard()}
          >
            <Save size={12} aria-hidden="true" /> 保存总览快照
          </button>
        </div>

        {activeOverlaySource && activeLegend.length > 0 && (
          <div className="space-y-1.5 rounded-[9px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
            <div className="flex items-center justify-between gap-2 text-[10.5px]">
              <span className="font-medium text-[var(--label-primary,#1d1d1f)]">
                当前地图叠加图例
              </span>
              <button
                type="button"
                className="text-[10.5px] font-medium text-[var(--accent,#0071e3)] hover:underline"
                onClick={() => setActiveOverlaySource(null)}
              >
                清除叠加
              </button>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {activeLegend.map((item) => (
                <span
                  key={item.label}
                  className="inline-flex items-center gap-1 rounded-full bg-[var(--surface-paper,#ffffff)] px-2 py-0.5 text-[10px] text-[var(--label-secondary,#6e6e73)] border border-[var(--sep-hairline,rgba(0,0,0,0.08))]"
                >
                  <span
                    className="inline-block size-2 rounded-full"
                    style={{ backgroundColor: `rgb(${item.rgb[0]},${item.rgb[1]},${item.rgb[2]})` }}
                    aria-hidden="true"
                  />
                  {item.label}
                </span>
              ))}
            </div>
          </div>
        )}

        {disclaimerText && <p className={hint}>{disclaimerText}</p>}
      </section>

      {busy && (
        <p className="text-xs font-medium text-[var(--accent,#0071e3)]" role="status">
          {busy}…
        </p>
      )}
      {notice && !error && (
        <p
          className="rounded-[var(--radius-control,7px)] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2.5 py-1.5 text-[11px] font-medium text-[var(--status-ok,#248a3d)]"
          role="status"
        >
          {notice}
        </p>
      )}
      {error && (
        <p
          className="rounded-[var(--radius-control,7px)] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2.5 py-1.5 text-[11px] text-[var(--status-err,#d70015)]"
          role="alert"
        >
          {error}
        </p>
      )}

      {/* Card 1: 多模式公交/轨交等时圈 */}
      <details open className={card} data-testid="health-card-transit">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <TrainFront
              size={13}
              aria-hidden="true"
              className="shrink-0 text-[var(--accent,#0071e3)]"
            />
            <b className="truncate text-xs">多模式公交/轨交等时圈</b>
          </div>
          {transitResult && <StatusPill status={transitResult.status} />}
        </summary>

        <div className="space-y-2 pt-1.5">
          <p className={hint}>
            基于真实 GTFS 压缩包或公交时刻表计算 15/30/45 分钟等时圈、800m 轨交站点覆盖及昼夜可达性衰减；无时刻表时严格返回「数据不足」。
          </p>

          <div className="grid grid-cols-3 gap-1.5">
            <label className="block space-y-1">
              <span className={hint}>高峰出发</span>
              <input
                type="text"
                aria-label="高峰出发时刻"
                placeholder="08:00"
                className={input}
                value={departureTime}
                onChange={(e) => setDepartureTime(e.currentTarget.value)}
              />
            </label>
            <label className="block space-y-1">
              <span className={hint}>夜间对照</span>
              <input
                type="text"
                aria-label="夜间对照时刻"
                placeholder="21:00"
                className={input}
                value={offpeakTime}
                onChange={(e) => setOffpeakTime(e.currentTarget.value)}
              />
            </label>
            <label className="block space-y-1">
              <span className={hint}>发车模式</span>
              <select
                aria-label="发车模式"
                className={input}
                value={periodMode}
                onChange={(e) => setPeriodMode(e.currentTarget.value as "auto" | "peak" | "offpeak")}
              >
                <option value="auto">自动</option>
                <option value="peak">早高峰</option>
                <option value="offpeak">平峰/夜间</option>
              </select>
            </label>
          </div>

          <SpatialSourcePicker
            label="公交线网 / GTFS 数据（支持下方上传 .zip 或一键载入示例）"
            textareaAriaLabel="公交时刻表或GTFS输入"
            textareaTestId="health-transit-feed-input"
            allowProjectImport={false}
            allowFileUpload={false}
            value={transitFeedInput}
            onChange={(next) => {
              setTransitFeedInput(next);
              if (gtfsZipBase64) {
                setGtfsZipBase64("");
                setGtfsFileName("");
              }
            }}
            demoSample={{ label: "轨交+公交示范线网", value: DEMO_TRANSIT_FEED }}
            advancedLabel="高级：手动查看/粘贴公交线网 JSON"
          />

          <div className={row}>
            <input
              ref={fileInputRef}
              type="file"
              accept=".zip,.json"
              className="hidden"
              onChange={(e) => {
                const file = e.currentTarget.files?.[0] ?? null;
                e.currentTarget.value = "";
                void handleTransitFileChange(file);
              }}
            />
            <button
              type="button"
              className={button}
              disabled={!!busy}
              onClick={() => fileInputRef.current?.click()}
            >
              <Upload size={12} aria-hidden="true" />
              {gtfsFileName ? `已选 ${gtfsFileName}` : "选择 GTFS .zip / .json"}
            </button>
            <button
              type="button"
              data-testid="health-transit-upload-btn"
              className={button}
              disabled={!projectId || !!busy}
              onClick={() => void handleUploadTransitFeed()}
            >
              上传公交线网
            </button>
          </div>

          {latestFeed && (
            <p className={hint}>
              当前已入库线网：{latestFeed.title || latestFeed.feed_id}（{latestFeed.stop_count} 站 ·{" "}
              {latestFeed.line_count} 线 · 轨交 {latestFeed.rail_stop_count} 站）
            </p>
          )}

          <button
            type="button"
            data-testid="health-transit-run-btn"
            className={primary}
            disabled={!projectId || !!busy}
            onClick={() => void handleRunTransitIsochrone()}
          >
            运行多模式公交等时圈分析
          </button>

          {transitResult && (
            <div className="space-y-2 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-2">
              {transitDesert && (
                <div
                  role="alert"
                  className="flex items-center gap-1.5 rounded-[var(--radius-control,7px)] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-1.5 text-[11px] font-semibold text-[var(--status-err,#d70015)]"
                >
                  <AlertTriangle size={13} aria-hidden="true" className="shrink-0" />
                  <span>NIGHTTIME_TRANSIT_DESERT · 夜间公交可达性显著衰减（晚间/早高峰比值偏低）</span>
                </div>
              )}

              <div className="grid grid-cols-3 gap-1.5">
                <div className={statTile + " !p-2"}>
                  <p className={hint}>15 分钟圈</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthAreaKm2(transitResult.isochrone_areas_km2?.["15"])}
                  </p>
                </div>
                <div className={statTile + " !p-2"}>
                  <p className={hint}>30 分钟圈</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthAreaKm2(transitResult.isochrone_areas_km2?.["30"])}
                  </p>
                </div>
                <div className={statTile + " !p-2"}>
                  <p className={hint}>45 分钟圈</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthAreaKm2(
                      transitResult.reach_area_45min_km2 ?? transitResult.isochrone_areas_km2?.["45"],
                    )}
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-3 gap-1.5">
                <div className={statTile + " !p-2"}>
                  <p className={hint}>45分通勤覆盖</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthPercent(transitResult.commute_45min_job_or_area_coverage_pct)}
                  </p>
                </div>
                <div className={statTile + " !p-2"}>
                  <p className={hint}>800m 轨交覆盖</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthPercent(transitResult.rail_800m_population_or_plot_coverage_pct)}
                  </p>
                </div>
                <div className={statTile + " !p-2"}>
                  <p className={hint}>夜间/高峰比值</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthMetric(transitResult.peak_vs_offpeak_reach_ratio)}
                  </p>
                </div>
              </div>

              {transitResult.missing_inputs.length > 0 && (
                <p className={hint}>
                  缺失输入（C3 诚实保留）：{transitResult.missing_inputs.join("、")}
                </p>
              )}

              <OverlayToggleRow
                source="transit"
                featureCount={transitResult.overlay_geojson?.features?.length ?? 0}
                activeSource={activeOverlaySource}
                onShow={(src) => {
                  setActiveOverlaySource(src);
                  setSelectedRef("");
                }}
                onClear={() => setActiveOverlaySource(null)}
              />
            </div>
          )}
        </div>
      </details>

      {/* Card 2: 分龄公服 E2SFCA 真实容量供需 */}
      <details open className={card} data-testid="health-card-e2sfca">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <Building2
              size={13}
              aria-hidden="true"
              className="shrink-0 text-[var(--accent,#0071e3)]"
            />
            <b className="truncate text-xs">分龄公服 E2SFCA 真实容量供需</b>
          </div>
          {e2sfcaResult && (
            <StatusPill status={e2sfcaResult.overall_status ?? e2sfcaResult.status} />
          )}
        </summary>

        <div className="space-y-2 pt-1.5">
          <p className={hint}>
            基于真实年龄结构人口与设施学位/床位/医生/面积容量执行高斯两步移动搜索（E2SFCA），识别「步行可达但设施超负荷」的隐性缺口。
          </p>

          <div className="grid grid-cols-2 gap-1">
            {FACILITY_CATEGORY_OPTIONS.map((opt) => (
              <label
                key={opt.key}
                className="flex items-center gap-1.5 rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1 text-[11px]"
              >
                <input
                  type="checkbox"
                  checked={selectedCategories.includes(opt.key)}
                  onChange={() => toggleCategory(opt.key)}
                />
                <span className="truncate font-medium">{opt.label}</span>
                <span className="ml-auto text-[10px] text-[var(--label-secondary,#6e6e73)]">
                  {opt.radiusM}m
                </span>
              </label>
            ))}
          </div>

          <div className="grid grid-cols-3 gap-1.5">
            <label className="block space-y-1">
              <span className={hint}>人口口径</span>
              <select
                aria-label="公服基准模式"
                className={input}
                value={benchmarkMode}
                onChange={(e) =>
                  setBenchmarkMode(e.currentTarget.value as "age_cohort" | "per_1000_pop")
                }
              >
                <option value="age_cohort">分龄实测</option>
                <option value="per_1000_pop">千人指标</option>
              </select>
            </label>
            <label className="block space-y-1">
              <span className={hint}>超载阈值</span>
              <input
                type="number"
                step={0.05}
                min={1}
                max={3}
                aria-label="超载负荷阈值"
                className={input}
                value={overloadThresholdStr}
                onChange={(e) => setOverloadThresholdStr(e.currentTarget.value)}
              />
            </label>
            <label className="block space-y-1">
              <span className={hint}>养老床/千老</span>
              <input
                type="number"
                step={1}
                min={1}
                placeholder="默认 35"
                aria-label="每千老人床位"
                className={input}
                value={elderlyBedsStr}
                onChange={(e) => setElderlyBedsStr(e.currentTarget.value)}
              />
            </label>
          </div>

          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center justify-between gap-1.5">
              <button
                type="button"
                onClick={() => {
                  setE2sfcaDemandJson(DEMO_E2SFCA_DEMAND);
                  setE2sfcaFacilitiesJson(DEMO_E2SFCA_FACILITIES);
                }}
                className="inline-flex items-center gap-1 rounded-[7px] bg-[var(--accent-tint,rgba(0,113,227,0.10))] px-2 py-1 text-[11px] font-medium text-[var(--accent,#0071e3)] hover:bg-[rgba(0,113,227,0.16)]"
              >
                <Sparkles size={11} aria-hidden="true" />
                一键填入 15 分钟生活圈教学示例
              </button>
              <button
                type="button"
                onClick={() => triggerTemplateDownload("population_facilities")}
                className="inline-flex items-center gap-1 rounded-[7px] border border-[var(--sep-strong,rgba(0,0,0,0.12))] bg-[var(--surface-paper,#ffffff)] px-2 py-1 text-[11px] font-medium text-[var(--label-primary,#1d1d1f)] hover:bg-[var(--surface-secondary,#ececef)]"
              >
                <Download size={11} aria-hidden="true" />
                下载人口公服 Excel 模板 (.xlsx)
              </button>
            </div>
            <SpatialSourcePicker
              label="需求片区人口底数（留空读取工程底数或触发数据不足）"
              textareaAriaLabel="需求片区人口 JSON"
              geometryHint="polygon"
              value={e2sfcaDemandJson}
              onChange={setE2sfcaDemandJson}
              demoSample={{ label: "3 个分龄居住组团示例", value: DEMO_E2SFCA_DEMAND }}
              advancedLabel="高级：手动查看/粘贴需求片区 JSON"
            />
            <SpatialSourcePicker
              label="公服设施容量点位（幼儿园 / 养老 / 卫生中心等）"
              textareaAriaLabel="公服设施容量 JSON"
              geometryHint="point"
              value={e2sfcaFacilitiesJson}
              onChange={setE2sfcaFacilitiesJson}
              demoSample={{ label: "3 处公服设施容量示例", value: DEMO_E2SFCA_FACILITIES }}
              advancedLabel="高级：手动查看/粘贴公服设施 JSON"
            />
          </div>

          <button
            type="button"
            data-testid="health-e2sfca-run-btn"
            className={primary}
            disabled={!projectId || !!busy}
            onClick={() => void handleRunFacilityE2sfca()}
          >
            运行分龄公服 E2SFCA 供需评估
          </button>

          {e2sfcaResult && (
            <div className="space-y-2 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-2">
              <div className="grid grid-cols-2 gap-1.5">
                <div className={statTile + " !p-2"}>
                  <p className={hint}>综合供需比</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthMetric(e2sfcaResult.supply_demand_ratio)}
                  </p>
                </div>
                <div className={statTile + " !p-2"}>
                  <p className={hint}>需补齐容量</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthMetric(e2sfcaResult.additional_capacity_needed, "", 1)}
                  </p>
                </div>
                <div className={statTile + " !p-2"}>
                  <p className={hint}>超负荷设施预警</p>
                  <p
                    className={`text-xs font-semibold tabular-nums ${
                      e2sfcaResult.overloaded_facility_ids.length > 0
                        ? "text-[var(--status-err,#d70015)]"
                        : ""
                    }`}
                  >
                    {(e2sfcaResult.overall_status ?? e2sfcaResult.status) === "insufficient_data" &&
                    e2sfcaResult.evaluated_categories.length === 0
                      ? HEALTH_MISSING_LABEL
                      : `${e2sfcaResult.overloaded_facility_ids.length} 处`}
                  </p>
                </div>
                <div className={statTile + " !p-2"}>
                  <p className={hint}>供需缺口地块</p>
                  <p
                    className={`text-xs font-semibold tabular-nums ${
                      e2sfcaResult.deficit_parcel_ids.length > 0
                        ? "text-[var(--status-warn,#b25000)]"
                        : ""
                    }`}
                  >
                    {(e2sfcaResult.overall_status ?? e2sfcaResult.status) === "insufficient_data" &&
                    e2sfcaResult.evaluated_categories.length === 0
                      ? HEALTH_MISSING_LABEL
                      : `${e2sfcaResult.deficit_parcel_ids.length} 块`}
                  </p>
                </div>
              </div>

              {e2sfcaResult.overloaded_facility_ids.length > 0 && (
                <p className="rounded-[7px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-1 text-[11px] text-[var(--status-err,#d70015)]">
                  超载设施：{e2sfcaResult.overloaded_facility_ids.join("、")}
                </p>
              )}

              {e2sfcaCategoryEntries.length > 0 && (
                <div className="space-y-1">
                  {e2sfcaCategoryEntries.map((cat) => {
                    const spec = FACILITY_CATEGORY_OPTIONS.find((o) => o.key === cat.category);
                    return (
                      <div
                        key={cat.category}
                        className="flex items-center justify-between gap-2 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1.5 text-[11px]"
                      >
                        <div className="min-w-0">
                          <span className="font-semibold">{spec?.label ?? cat.category}</span>
                          <p className="truncate text-[10.5px] tabular-nums text-[var(--label-secondary,#6e6e73)]">
                            覆盖 {formatHealthPercent(cat.walking_coverage_pct)} · 供需{" "}
                            {formatHealthMetric(cat.supply_demand_ratio)} · 缺口{" "}
                            {formatHealthMetric(cat.additional_capacity_needed, ` ${cat.capacity_unit}`, 1)}
                          </p>
                        </div>
                        <StatusPill status={cat.status} />
                      </div>
                    );
                  })}
                </div>
              )}

              {e2sfcaResult.missing_inputs.length > 0 && (
                <p className={hint}>
                  缺失输入（C3 诚实保留）：{e2sfcaResult.missing_inputs.join("、")}
                </p>
              )}

              <OverlayToggleRow
                source="e2sfca"
                featureCount={e2sfcaResult.overlay_geojson?.features?.length ?? 0}
                activeSource={activeOverlaySource}
                onShow={(src) => {
                  setActiveOverlaySource(src);
                  setSelectedRef("");
                }}
                onClear={() => setActiveOverlaySource(null)}
              />
            </div>
          )}
        </div>
      </details>

      {/* Card 3: 昼夜人群活力潮汐 (Zero-PII) */}
      <details open className={card} data-testid="health-card-vitality">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <Activity
              size={13}
              aria-hidden="true"
              className="shrink-0 text-[var(--accent,#0071e3)]"
            />
            <b className="truncate text-xs">昼夜人群活力潮汐 (Zero-PII)</b>
          </div>
          {vitalityResult && <StatusPill status={vitalityResult.status} />}
        </summary>

        <div className="space-y-2 pt-1.5">
          {/* Mandatory Explicit Privacy Guard Banner */}
          <div className="flex items-start gap-1.5 rounded-[var(--radius-control,7px)] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2.5 py-1.5 text-[11px] text-[var(--label-primary,#1d1d1f)]">
            <ShieldCheck
              size={13}
              aria-hidden="true"
              className="mt-0.5 shrink-0 text-[var(--accent,#0071e3)]"
            />
            <span>仅接受聚合统计，严禁手机/IMSI/IMEI/MAC/身份证等个人标识</span>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-1.5">
            <button
              type="button"
              onClick={() => triggerTemplateDownload("vitality")}
              className="inline-flex items-center gap-1 rounded-[7px] border border-[var(--sep-strong,rgba(0,0,0,0.12))] bg-[var(--surface-paper,#ffffff)] px-2 py-1 text-[11px] font-medium text-[var(--label-primary,#1d1d1f)] hover:bg-[var(--surface-secondary,#ececef)]"
            >
              <Download size={11} aria-hidden="true" />
              下载分时段活力 Excel 模板 (.xlsx)
            </button>
          </div>

          <SpatialSourcePicker
            label="分时段聚合人数（至少 2 个时段，Zero-PII）"
            textareaAriaLabel="分时段聚合活力 JSON"
            textareaTestId="health-vitality-json-input"
            allowProjectImport={false}
            allowFileUpload={false}
            value={vitalityJson}
            onChange={(next) => {
              setVitalityJson(next);
              if (vitalityError) setVitalityError("");
            }}
            demoSample={{ label: "昼夜潮汐 2 片区 6 条聚合记录", value: DEMO_VITALITY_TIDAL }}
            advancedLabel="高级：手动查看/粘贴分时段活力 JSON"
          />

          <label className="block space-y-1">
            <span className={hint}>最低活跃门槛人数（可选，默认 5）</span>
            <input
              type="number"
              min={0}
              step={1}
              placeholder="默认 5"
              aria-label="最低活跃门槛"
              className={input}
              value={vitalityMinActiveStr}
              onChange={(e) => setVitalityMinActiveStr(e.currentTarget.value)}
            />
          </label>

          <button
            type="button"
            data-testid="health-vitality-run-btn"
            className={primary}
            disabled={!projectId || !!busy}
            onClick={() => void handleRunVitalityTidal()}
          >
            运行昼夜人群活力潮汐诊断
          </button>

          {vitalityError && (
            <div
              role="alert"
              data-testid="health-vitality-error"
              className="flex items-start gap-1.5 rounded-[var(--radius-control,7px)] border border-[var(--status-err,#d70015)]/25 bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2.5 py-2 text-[11px] font-medium text-[var(--status-err,#d70015)]"
            >
              <ShieldAlert size={14} aria-hidden="true" className="mt-0.5 shrink-0" />
              <span>{vitalityError}</span>
            </div>
          )}

          {vitalityResult && (
            <div className="space-y-2 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-medium text-[var(--label-secondary,#6e6e73)]">
                  片区活力类型
                </span>
                <StatusPill tone={vitalityTypo.tone} label={vitalityTypo.label} />
              </div>

              <div className="grid grid-cols-3 gap-1.5">
                <div className={statTile + " !p-2"}>
                  <p className={hint}>潮汐波幅</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthMultiplier(vitalityResult.district_metrics?.tidal_amplitude_ratio)}
                  </p>
                </div>
                <div className={statTile + " !p-2"}>
                  <p className={hint}>夜间留存率</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthPercent(
                      vitalityResult.district_metrics?.night_vitality_retention_pct,
                    )}
                  </p>
                </div>
                <div className={statTile + " !p-2"}>
                  <p className={hint}>24h 香农熵</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthMetric(vitalityResult.district_metrics?.diurnal_shannon_entropy)}
                  </p>
                </div>
              </div>

              <p className={hint}>
                已观测时段（{vitalityResult.period_count}）：
                {vitalityResult.observed_periods.length > 0
                  ? vitalityResult.observed_periods.join("、")
                  : HEALTH_MISSING_LABEL}
                {vitalityResult.status === "insufficient_data"
                  ? ` · 片区活力统计：${HEALTH_MISSING_LABEL}`
                  : ` · 夜间空城 ${vitalityResult.hollow_night_zone_ids.length} · 睡城外流 ${vitalityResult.dormitory_zone_ids.length} · 低活力 ${vitalityResult.inactive_zone_ids.length}`}
              </p>

              {vitalityResult.missing_inputs.length > 0 && (
                <p className={hint}>
                  缺失输入（C3 诚实保留）：{vitalityResult.missing_inputs.join("、")}
                </p>
              )}

              <OverlayToggleRow
                source="vitality"
                featureCount={vitalityResult.overlay_geojson?.features?.length ?? 0}
                activeSource={activeOverlaySource}
                onShow={(src) => {
                  setActiveOverlaySource(src);
                  setSelectedRef("");
                }}
                onClear={() => setActiveOverlaySource(null)}
              />
            </div>
          )}
        </div>
      </details>

      {/* Card 4: 多期历史肌理演变对比 */}
      <details open className={card} data-testid="health-card-morphology">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <History
              size={13}
              aria-hidden="true"
              className="shrink-0 text-[var(--accent,#0071e3)]"
            />
            <b className="truncate text-xs">多期历史肌理演变对比</b>
          </div>
          {morphologyResult && <StatusPill status={morphologyResult.status} />}
        </summary>

        <div className="space-y-2 pt-1.5">
          <p className={hint}>
            登记不少于 2 个不同年份的历史建筑基底快照，通过精确 IoU 匹配量化历史肌理留存率、拆除率、颗粒度粗化倍数与高度漂移。
          </p>

          <div className="grid grid-cols-2 gap-1.5">
            <label className="block space-y-1">
              <span className={hint}>时期年份</span>
              <input
                type="number"
                min={1800}
                max={2100}
                placeholder="如 1995 或 2025"
                aria-label="历史时期年份"
                className={input}
                value={epochYearStr}
                onChange={(e) => setEpochYearStr(e.currentTarget.value)}
              />
            </label>
            <label className="block space-y-1">
              <span className={hint}>时期标签（可选）</span>
              <input
                type="text"
                placeholder="如 历史底图"
                aria-label="历史时期标签"
                className={input}
                value={epochLabelStr}
                onChange={(e) => setEpochLabelStr(e.currentTarget.value)}
              />
            </label>
          </div>

          <SpatialSourcePicker
            label="该期建筑基底图层（支持上传 SHP.zip / DXF / KML / GeoJSON）"
            textareaAriaLabel="历史时期建筑基底 GeoJSON"
            geometryHint="polygon"
            value={epochBuildingsJson}
            onChange={setEpochBuildingsJson}
            demoSample={{ label: "历史建筑基底示例", value: DEMO_EPOCH_BUILDINGS }}
          />

          <SpatialSourcePicker
            label="该期路网图层（可选，用于交叉口密度变化）"
            textareaAriaLabel="历史时期路网 GeoJSON"
            geometryHint="line"
            value={epochRoadsJson}
            onChange={setEpochRoadsJson}
            demoSample={{ label: "历史街区路网示例", value: DEMO_EPOCH_ROADS }}
          />

          <div className={row}>
            <button
              type="button"
              data-testid="health-epoch-save-btn"
              className={button + " flex-1"}
              disabled={!projectId || !!busy}
              onClick={() => void handleSaveEpoch()}
            >
              保存时期快照
            </button>
            <button
              type="button"
              data-testid="health-morphology-run-btn"
              className={primary + " flex-1 !w-auto"}
              disabled={!projectId || !!busy}
              onClick={() => void handleRunMorphologyEvolution()}
            >
              运行演变对比
            </button>
          </div>

          {morphologyEpochs.length > 0 && (
            <div className="flex flex-wrap gap-1.5" aria-label="已保存历史时期快照">
              {morphologyEpochs.map((ep) => (
                <span
                  key={ep.epoch_id}
                  className="apple-badge-neutral tabular-nums"
                >
                  {ep.epoch_year}年{ep.label ? ` · ${ep.label}` : ""} ({ep.building_count}栋)
                </span>
              ))}
            </div>
          )}

          {morphologyResult && (
            <div className="space-y-2 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-2">
              <div className="flex items-center justify-between gap-2 text-[11px]">
                <span className="text-[var(--label-secondary,#6e6e73)]">
                  对比时期：
                  {morphologyResult.epoch_years.length > 0
                    ? morphologyResult.epoch_years.join(" → ")
                    : HEALTH_MISSING_LABEL}
                </span>
                {morphologyResult.momepy_enriched && (
                  <span className="apple-badge-accent">momepy 形态增强</span>
                )}
              </div>

              <div className="grid grid-cols-3 gap-1.5">
                <div className={statTile + " !p-2"}>
                  <p className={hint}>历史肌理留存</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthPercent(morphologyResult.historic_fabric_survival_pct)}
                  </p>
                </div>
                <div className={statTile + " !p-2"}>
                  <p className={hint}>历史拆除率</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthPercent(morphologyResult.demolition_rate_pct)}
                  </p>
                </div>
                <div className={statTile + " !p-2"}>
                  <p className={hint}>颗粒粗化比</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthMultiplier(morphologyResult.mean_footprint_coarsening_ratio)}
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-3 gap-1.5">
                <div className={statTile + " !p-2"}>
                  <p className={hint}>建筑密度变化</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthSignedDelta(morphologyResult.building_coverage_delta_pct, "%", 1)}
                  </p>
                </div>
                <div className={statTile + " !p-2"}>
                  <p className={hint}>均高漂移</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthSignedDelta(morphologyResult.mean_height_drift_m, " m", 2)}
                  </p>
                </div>
                <div className={statTile + " !p-2"}>
                  <p className={hint}>路网交叉变化</p>
                  <p className="text-xs font-semibold tabular-nums">
                    {formatHealthSignedDelta(morphologyResult.road_intersection_density_delta, " /km²", 2)}
                  </p>
                </div>
              </div>

              {morphologyResult.missing_inputs.length > 0 && (
                <p className={hint}>
                  缺失输入（C3 诚实保留）：{morphologyResult.missing_inputs.join("、")}
                </p>
              )}

              <OverlayToggleRow
                source="morphology"
                featureCount={morphologyResult.overlay_geojson?.features?.length ?? 0}
                activeSource={activeOverlaySource}
                onShow={(src) => {
                  setActiveOverlaySource(src);
                  setSelectedRef("");
                }}
                onClear={() => setActiveOverlaySource(null)}
              />
            </div>
          )}
        </div>
      </details>
    </div>
  );
}
