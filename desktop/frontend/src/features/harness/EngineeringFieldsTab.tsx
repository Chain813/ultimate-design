import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Crosshair,
  Droplets,
  Eye,
  EyeOff,
  Layers,
  Lock,
  Mountain,
  Sparkles,
  Wind,
  Zap,
} from "lucide-react";
import { SpatialSourcePicker } from "../../components/ui/SpatialSourcePicker";
import { button, card, hint, input, primary, row, statTile } from "./HarnessControls";
import type { S4ParcelItem } from "./s4Client";
import { parseOptionalNumber } from "./sp2Logic";
import type { ClimateZone, PlanningSolverStatus, SunlightBuildingInput } from "./planningClient";
import {
  runMunicipalCapacity,
  runSpatialHydrology,
  runUndergroundSpace,
  runVerticalGrading,
  runWindVentilation,
  type MunicipalAvailableCapacitiesInput,
  type MunicipalCapacityRequest,
  type MunicipalCapacityResponse,
  type MunicipalProgramKey,
  type SpatialHydrologyRequest,
  type SpatialHydrologyResponse,
  type UndergroundSpaceRequest,
  type UndergroundSpaceResponse,
  type VerticalGradingRequest,
  type VerticalGradingResponse,
  type WindRoseSectorInput,
  type WindVentilationRequest,
  type WindVentilationResponse,
} from "./engineeringClient";
import {
  faiVentilationTierMeta,
  formatEarthworkVolumeM3,
  formatHonestCount,
  formatL4Metric,
  formatL4Percent,
  formatUtilityLoad,
  parseOptionalGeoJson,
  parseOptionalGeoJsonList,
  soilCoverCreditBadge,
  solverStatusLabel,
  solverStatusTone,
  undergroundStatusSummary,
} from "./l4Logic";

const CITY_WIND_ROSE_PRESETS: Array<{
  city: string;
  seasonNote: string;
  dominantDir: number;
  rose: Array<{ dir_deg: number; freq_pct: number }>;
}> = [
  { city: "长春", seasonNote: "夏季西南主导风（SW 225°）", dominantDir: 225, rose: [{ dir_deg: 225, freq_pct: 48 }, { dir_deg: 180, freq_pct: 32 }, { dir_deg: 270, freq_pct: 20 }] },
  { city: "北京", seasonNote: "夏季东南/南风主导（SSE 155°）", dominantDir: 155, rose: [{ dir_deg: 155, freq_pct: 46 }, { dir_deg: 180, freq_pct: 34 }, { dir_deg: 135, freq_pct: 20 }] },
  { city: "上海", seasonNote: "夏季东南季风主导（SE 135°）", dominantDir: 135, rose: [{ dir_deg: 135, freq_pct: 52 }, { dir_deg: 112, freq_pct: 28 }, { dir_deg: 157, freq_pct: 20 }] },
  { city: "广州", seasonNote: "夏季东南/偏南季风（SSE 160°）", dominantDir: 160, rose: [{ dir_deg: 160, freq_pct: 50 }, { dir_deg: 135, freq_pct: 30 }, { dir_deg: 180, freq_pct: 20 }] },
  { city: "成都", seasonNote: "全年偏北/东北弱风（NNE 25°）", dominantDir: 25, rose: [{ dir_deg: 25, freq_pct: 45 }, { dir_deg: 0, freq_pct: 35 }, { dir_deg: 45, freq_pct: 20 }] },
  { city: "武汉", seasonNote: "夏季东南/西南交替风（SE 140°）", dominantDir: 140, rose: [{ dir_deg: 140, freq_pct: 44 }, { dir_deg: 180, freq_pct: 34 }, { dir_deg: 205, freq_pct: 22 }] },
  { city: "南京", seasonNote: "夏季东南季风（ESE 125°）", dominantDir: 125, rose: [{ dir_deg: 125, freq_pct: 48 }, { dir_deg: 150, freq_pct: 32 }, { dir_deg: 90, freq_pct: 20 }] },
  { city: "深圳", seasonNote: "夏季偏南/西南海风（S 185°）", dominantDir: 185, rose: [{ dir_deg: 185, freq_pct: 50 }, { dir_deg: 155, freq_pct: 30 }, { dir_deg: 210, freq_pct: 20 }] },
];

const DEMO_ELEV_POINTS = JSON.stringify({
  type: "FeatureCollection",
  features: [
    { type: "Feature", properties: { z_m: 214.2, label: "【教学示例】北侧高程点" }, geometry: { type: "Point", coordinates: [125.337, 43.899] } },
    { type: "Feature", properties: { z_m: 213.5, label: "【教学示例】中北高程点" }, geometry: { type: "Point", coordinates: [125.340, 43.899] } },
    { type: "Feature", properties: { z_m: 212.4, label: "【教学示例】中心高程点" }, geometry: { type: "Point", coordinates: [125.3385, 43.8975] } },
    { type: "Feature", properties: { z_m: 211.6, label: "【教学示例】西南高程点" }, geometry: { type: "Point", coordinates: [125.337, 43.896] } },
    { type: "Feature", properties: { z_m: 211.0, label: "【教学示例】东南排水口点" }, geometry: { type: "Point", coordinates: [125.341, 43.896] } },
  ],
});

const DEMO_GRADING_PADS = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_pad_1", design_z_m: 212.8, name: "【教学示例】商业台地 A" },
      geometry: { type: "Polygon", coordinates: [[[125.3375, 43.8970], [125.3392, 43.8970], [125.3392, 43.8982], [125.3375, 43.8982], [125.3375, 43.8970]]] },
    },
  ],
});

const DEMO_GRADING_ROADS = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_road_1", road_class: "collector", name: "【教学示例】片区次干路" },
      geometry: { type: "LineString", coordinates: [[125.3368, 43.8986], [125.3390, 43.8974], [125.3412, 43.8962]] },
    },
  ],
});

const DEMO_UG_BASEMENT = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_bsmt_1", name: "【教学示例】地下一层车库轮廓" },
      geometry: { type: "Polygon", coordinates: [[[125.3376, 43.8968], [125.3396, 43.8968], [125.3396, 43.8982], [125.3376, 43.8982], [125.3376, 43.8968]]] },
    },
  ],
});

const DEMO_UG_HERITAGE = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_heritage_1", name: "【教学示例】历史建筑地下保护区" },
      geometry: { type: "Polygon", coordinates: [[[125.3400, 43.8985], [125.3412, 43.8985], [125.3412, 43.8994], [125.3400, 43.8994], [125.3400, 43.8985]]] },
    },
  ],
});

const DEMO_UG_WATER = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_blueline_1", name: "【教学示例】滨河水系蓝线" },
      geometry: { type: "LineString", coordinates: [[125.3362, 43.8958], [125.3418, 43.8959]] },
    },
  ],
});

const DEMO_UG_TOD = JSON.stringify({
  geometry: { type: "LineString", coordinates: [[125.3388, 43.8975], [125.3418, 43.8995]] },
  corridor_width_m: 6.5,
  clear_height_m: 3.5,
  label: "【教学示例】地铁站至地下商业连通道",
});

const DEMO_HYDRO_SUBCATCHMENTS = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_sc_1", slope_pct: 1.8, impervious_pct: 68, name: "【教学示例】北侧商业子汇水区" },
      geometry: { type: "Polygon", coordinates: [[[125.3370, 43.8975], [125.3405, 43.8975], [125.3405, 43.8992], [125.3370, 43.8992], [125.3370, 43.8975]]] },
    },
    {
      type: "Feature",
      properties: { id: "demo_sc_2", slope_pct: 1.2, impervious_pct: 42, name: "【教学示例】南侧公园子汇水区" },
      geometry: { type: "Polygon", coordinates: [[[125.3370, 43.8958], [125.3405, 43.8958], [125.3405, 43.8975], [125.3370, 43.8975], [125.3370, 43.8958]]] },
    },
  ],
});

const DEMO_NIMBY_FACILITIES = JSON.stringify([
  { id: "demo_w1", kind: "waste_transfer_station", name: "【教学示例】小型垃圾转运站", geometry: { type: "Point", coordinates: [125.3365, 43.8962] } },
  { id: "demo_f1", kind: "fire_station", name: "【教学示例】片区一级消防站", geometry: { type: "Point", coordinates: [125.3418, 43.8998] } },
]);

const DEMO_NIMBY_RECEPTORS = JSON.stringify([
  {
    id: "demo_r1",
    kind: "residential",
    name: "【教学示例】东站居住社区",
    geometry: { type: "Polygon", coordinates: [[[125.3378, 43.8972], [125.3398, 43.8972], [125.3398, 43.8986], [125.3378, 43.8986], [125.3378, 43.8972]]] },
  },
]);

export type EngineeringOverlaySource =
  | "grading"
  | "underground"
  | "hydrology"
  | "wind"
  | "municipal";

const STATUS_BADGE: Record<PlanningSolverStatus, string> = {
  ok: "bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] text-[var(--status-ok,#248a3d)]",
  blocked: "bg-[var(--status-err-tint,rgba(215,0,21,0.09))] text-[var(--status-err,#d70015)]",
  insufficient_data: "bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] text-[var(--status-warn,#b25000)]",
};

const UTILITY_LABELS: Record<"water" | "sewage" | "electric" | "heating", { name: string; unit: string }> = {
  water: { name: "给水日需水量", unit: "m³/d" },
  sewage: { name: "污水日排放量", unit: "m³/d" },
  electric: { name: "用电峰值负荷", unit: "kW" },
  heating: { name: "采暖热负荷", unit: "MW" },
};

function isAbortError(err: unknown): boolean {
  return typeof err === "object" && err !== null && (err as { name?: unknown }).name === "AbortError";
}

function StatusPill({ status, text }: { status: string | null | undefined; text?: string }) {
  if (status === "not_applicable" || status === "not_evaluated") {
    return (
      <span className="inline-flex shrink-0 items-center rounded-full bg-[var(--surface-secondary,#efeff4)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--label-secondary,#6e6e73)]">
        {text ?? "不适用"}
      </span>
    );
  }
  const tone = solverStatusTone(status);
  return (
    <span className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${STATUS_BADGE[tone]}`}>
      {text ?? solverStatusLabel(status)}
    </span>
  );
}

function OverlayControls({
  source,
  featureCount,
  activeSource,
  onShow,
  onClear,
  onLocate,
}: {
  source: EngineeringOverlaySource;
  featureCount: number;
  activeSource: EngineeringOverlaySource | null;
  onShow: (src: EngineeringOverlaySource) => void;
  onClear: () => void;
  onLocate: () => void;
}) {
  if (featureCount <= 0) return null;
  const isShowing = activeSource === source;
  return (
    <div className={row + " pt-1"}>
      {isShowing ? (
        <button
          type="button"
          data-testid={`l6c-overlay-clear-${source}`}
          aria-label="清除叠加"
          className={button + " !min-h-7 !px-2 text-[11px]"}
          onClick={onClear}
        >
          <EyeOff size={12} aria-hidden="true" /> 清除叠加
        </button>
      ) : (
        <button
          type="button"
          data-testid={`l6c-overlay-show-${source}`}
          aria-label="叠加至地图"
          className={button + " !min-h-7 !px-2 text-[11px]"}
          onClick={() => onShow(source)}
        >
          <Eye size={12} aria-hidden="true" /> 叠加至地图 ({featureCount})
        </button>
      )}
      {isShowing && (
        <button
          type="button"
          aria-label="定位矢量图层"
          className={button + " !min-h-7 !px-2 text-[11px]"}
          onClick={onLocate}
        >
          <Crosshair size={12} aria-hidden="true" /> 定位
        </button>
      )}
    </div>
  );
}

export interface EngineeringFieldsTabProps {
  projectId: string;
  s4Parcels: S4ParcelItem[];
  workspaceParcelGeometry: Record<string, unknown> | null;
  workspaceBuildings: SunlightBuildingInput[];
  lockedMinGreenRatioPct: number | null;
  lockedParkingPer100m2: number | null;
  gradingResult: VerticalGradingResponse | null;
  onGradingResult: (res: VerticalGradingResponse | null) => void;
  undergroundResult: UndergroundSpaceResponse | null;
  onUndergroundResult: (res: UndergroundSpaceResponse | null) => void;
  hydrologyResult: SpatialHydrologyResponse | null;
  onHydrologyResult: (res: SpatialHydrologyResponse | null) => void;
  windResult: WindVentilationResponse | null;
  onWindResult: (res: WindVentilationResponse | null) => void;
  municipalResult: MunicipalCapacityResponse | null;
  onMunicipalResult: (res: MunicipalCapacityResponse | null) => void;
  activeOverlaySource: EngineeringOverlaySource | null;
  onSelectOverlaySource: (src: EngineeringOverlaySource | null) => void;
  onLocateOverlay: () => void;
}

export function EngineeringFieldsTab({
  projectId,
  s4Parcels,
  workspaceParcelGeometry,
  workspaceBuildings,
  lockedMinGreenRatioPct,
  lockedParkingPer100m2,
  gradingResult,
  onGradingResult,
  undergroundResult,
  onUndergroundResult,
  hydrologyResult,
  onHydrologyResult,
  windResult,
  onWindResult,
  municipalResult,
  onMunicipalResult,
  activeOverlaySource,
  onSelectOverlaySource,
  onLocateOverlay,
}: EngineeringFieldsTabProps) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // ① Vertical Grading state (ZERO fabricated defaults)
  const [demPathStr, setDemPathStr] = useState("");
  const [elevPointsJson, setElevPointsJson] = useState("");
  const [floodLevelStr, setFloodLevelStr] = useState("");
  const [floodFreeboardStr, setFloodFreeboardStr] = useState("");
  const [compactionStr, setCompactionStr] = useState("");
  const [maxWallStr, setMaxWallStr] = useState("");
  const [roadStepStr, setRoadStepStr] = useState("");
  const [gradingPadsJson, setGradingPadsJson] = useState("");
  const [gradingRoadsJson, setGradingRoadsJson] = useState("");

  // ② Underground Space & Soil-Cover Discount state (ZERO fabricated defaults)
  const [ugTotalGfaStr, setUgTotalGfaStr] = useState("");
  const [ugReqParkingStr, setUgReqParkingStr] = useState("");
  const [ugParkingRateStr, setUgParkingRateStr] = useState("");
  const [ugSetbackStr, setUgSetbackStr] = useState("");
  const [ugMaxLevelsStr, setUgMaxLevelsStr] = useState("");
  const [ugSoilDepthStr, setUgSoilDepthStr] = useState("");
  const [ugMinGreenStr, setUgMinGreenStr] = useState("");
  const [ugCivilDefenseStr, setUgCivilDefenseStr] = useState("");
  const [ugCoreMepStr, setUgCoreMepStr] = useState("");
  const [ugBasementJson, setUgBasementJson] = useState("");
  const [ugHeritageJson, setUgHeritageJson] = useState("");
  const [ugWaterBluelineJson, setUgWaterBluelineJson] = useState("");
  const [ugTodConcourseJson, setUgTodConcourseJson] = useState("");

  // ③-A Spatial Hydrology state (ZERO fabricated defaults)
  const [hydroDemPathStr, setHydroDemPathStr] = useState("");
  const [hydroElevPointsJson, setHydroElevPointsJson] = useState("");
  const [hydroSubcatchmentsJson, setHydroSubcatchmentsJson] = useState("");
  const [designStormStr, setDesignStormStr] = useState("");
  const [stormDurationStr, setStormDurationStr] = useState("");
  const [targetControlRateStr, setTargetControlRateStr] = useState("");
  const [bioPctStr, setBioPctStr] = useState("");
  const [permPavingPctStr, setPermPavingPctStr] = useState("");
  const [greenRoofPctStr, setGreenRoofPctStr] = useState("");

  // ③-B Wind Ventilation (FAI) state (ZERO fabricated wind direction defaults!)
  const [windDirStr, setWindDirStr] = useState("");
  const [windRoseJson, setWindRoseJson] = useState("");
  const [windCellSizeStr, setWindCellSizeStr] = useState("");

  // ④ Municipal Capacity & NIMBY state (ZERO fabricated GFA or upstream capacity defaults!)
  const [gfaResStr, setGfaResStr] = useState("");
  const [gfaComStr, setGfaComStr] = useState("");
  const [gfaOffStr, setGfaOffStr] = useState("");
  const [gfaPubStr, setGfaPubStr] = useState("");
  const [gfaIndStr, setGfaIndStr] = useState("");
  const [climateZoneStr, setClimateZoneStr] = useState<"" | ClimateZone>("");
  const [includeHeatingMode, setIncludeHeatingMode] = useState<"auto" | "true" | "false">("auto");
  const [simultaneityStr, setSimultaneityStr] = useState("");
  const [availWaterStr, setAvailWaterStr] = useState("");
  const [availSewageStr, setAvailSewageStr] = useState("");
  const [availElectricStr, setAvailElectricStr] = useState("");
  const [availHeatingStr, setAvailHeatingStr] = useState("");
  const [nimbyFacilitiesJson, setNimbyFacilitiesJson] = useState("");
  const [nimbyReceptorsJson, setNimbyReceptorsJson] = useState("");
  const [fireCoverageMaxStr, setFireCoverageMaxStr] = useState("");

  // Concurrency, abort, and stale-project guards
  const activeProjectRef = useRef(projectId);
  activeProjectRef.current = projectId;
  const prevProjectRef = useRef(projectId);
  const actionCtrlRef = useRef<AbortController | null>(null);

  const beginAction = (label: string): { ctrl: AbortController; reqProjectId: string } | null => {
    if (actionCtrlRef.current) return null;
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

  // Abort in-flight requests on unmount
  useEffect(() => {
    return () => {
      actionCtrlRef.current?.abort();
      actionCtrlRef.current = null;
    };
  }, []);

  // Reset transient inputs & abort stale requests on project switch
  useEffect(() => {
    activeProjectRef.current = projectId;
    if (prevProjectRef.current === projectId) return;
    prevProjectRef.current = projectId;
    actionCtrlRef.current?.abort();
    actionCtrlRef.current = null;
    setBusy("");
    setError("");
    setNotice("");
    setDemPathStr("");
    setElevPointsJson("");
    setFloodLevelStr("");
    setFloodFreeboardStr("");
    setCompactionStr("");
    setMaxWallStr("");
    setRoadStepStr("");
    setGradingPadsJson("");
    setGradingRoadsJson("");
    setUgTotalGfaStr("");
    setUgReqParkingStr("");
    setUgParkingRateStr("");
    setUgSetbackStr("");
    setUgMaxLevelsStr("");
    setUgSoilDepthStr("");
    setUgMinGreenStr("");
    setUgCivilDefenseStr("");
    setUgCoreMepStr("");
    setUgBasementJson("");
    setUgHeritageJson("");
    setUgWaterBluelineJson("");
    setUgTodConcourseJson("");
    setHydroDemPathStr("");
    setHydroElevPointsJson("");
    setHydroSubcatchmentsJson("");
    setDesignStormStr("");
    setStormDurationStr("");
    setTargetControlRateStr("");
    setBioPctStr("");
    setPermPavingPctStr("");
    setGreenRoofPctStr("");
    setWindDirStr("");
    setWindRoseJson("");
    setWindCellSizeStr("");
    setGfaResStr("");
    setGfaComStr("");
    setGfaOffStr("");
    setGfaPubStr("");
    setGfaIndStr("");
    setClimateZoneStr("");
    setIncludeHeatingMode("auto");
    setSimultaneityStr("");
    setAvailWaterStr("");
    setAvailSewageStr("");
    setAvailElectricStr("");
    setAvailHeatingStr("");
    setNimbyFacilitiesJson("");
    setNimbyReceptorsJson("");
    setFireCoverageMaxStr("");
  }, [projectId]);

  const effectiveParcelGeometry = useMemo(
    () => workspaceParcelGeometry ?? s4Parcels[0]?.geometry ?? null,
    [workspaceParcelGeometry, s4Parcels],
  );

  // ① Vertical Grading handler
  const handleRunVerticalGrading = async () => {
    const elevParsed = parseOptionalGeoJsonList(elevPointsJson);
    const padsParsed = parseOptionalGeoJsonList(gradingPadsJson);
    const roadsParsed = parseOptionalGeoJsonList(gradingRoadsJson);
    const parseErr = elevParsed.error || padsParsed.error || roadsParsed.error;
    if (parseErr) {
      setError(parseErr);
      setNotice("");
      return;
    }

    const flight = beginAction("正在运行 DEM 竖向标高与土方平衡求解");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const payload: VerticalGradingRequest = {
        project_id: reqProjectId,
        ...(effectiveParcelGeometry ? { parcel_boundary: effectiveParcelGeometry } : {}),
        ...(demPathStr.trim() ? { dem_path: demPathStr.trim() } : {}),
        ...(elevParsed.value ? { elevation_points: elevParsed.value } : {}),
        ...(padsParsed.value
          ? { pads: padsParsed.value }
          : workspaceBuildings.length > 0
          ? {
              pads: workspaceBuildings.map((b) => ({
                id: b.building_id || b.id,
                name: b.name,
                geometry: b.geometry,
              })),
            }
          : {}),
        ...(roadsParsed.value ? { roads: roadsParsed.value } : {}),
        persist: true,
      };
      const flood = parseOptionalNumber(floodLevelStr);
      const freeboard = parseOptionalNumber(floodFreeboardStr);
      const compact = parseOptionalNumber(compactionStr);
      const wall = parseOptionalNumber(maxWallStr);
      const step = parseOptionalNumber(roadStepStr);
      if (flood !== undefined) payload.design_flood_level_m = flood;
      if (freeboard !== undefined) payload.flood_freeboard_m = freeboard;
      if (compact !== undefined) payload.compaction_factor = compact;
      if (wall !== undefined) payload.max_retaining_wall_m = wall;
      if (step !== undefined) payload.road_sample_step_m = step;

      const res = await runVerticalGrading(payload, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      onGradingResult(res);
      if (res.overlay_geojson?.features?.length) {
        onSelectOverlaySource("grading");
      }
      setNotice(`竖向标高与土方平衡校核完成（状态：${solverStatusLabel(res.status)} · ${res.reason_code}）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "竖向标高与土方平衡计算失败");
    } finally {
      finishAction(ctrl);
    }
  };

  // ② Underground Space & Soil-Cover Discount handler
  const handleRunUndergroundSpace = async () => {
    const bsmtParsed = parseOptionalGeoJson(ugBasementJson);
    const heritageParsed = parseOptionalGeoJsonList(ugHeritageJson);
    const waterParsed = parseOptionalGeoJsonList(ugWaterBluelineJson);
    const todParsed = parseOptionalGeoJson(ugTodConcourseJson);
    const parseErr = bsmtParsed.error || heritageParsed.error || waterParsed.error || todParsed.error;
    if (parseErr) {
      setError(parseErr);
      setNotice("");
      return;
    }

    const flight = beginAction("正在运行地下车库包络与覆土绿地折算校核");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const payload: UndergroundSpaceRequest = {
        project_id: reqProjectId,
        ...(effectiveParcelGeometry ? { parcel_boundary: effectiveParcelGeometry } : {}),
        ...(workspaceBuildings.length > 0
          ? { building_footprints: workspaceBuildings.map((b) => b.geometry) }
          : {}),
        ...(bsmtParsed.value ? { basement_footprint: bsmtParsed.value } : {}),
        ...(heritageParsed.value ? { protected_heritage_locks: heritageParsed.value } : {}),
        ...(waterParsed.value ? { water_blueline: waterParsed.value } : {}),
        ...(todParsed.value ? { tod_concourse: todParsed.value } : {}),
        persist: true,
      };
      const optMap: Array<[keyof UndergroundSpaceRequest, string, boolean?]> = [
        ["total_gfa_m2", ugTotalGfaStr],
        ["required_parking_spaces", ugReqParkingStr],
        ["parking_per_100m2", ugParkingRateStr],
        ["basement_setback_m", ugSetbackStr],
        ["max_basement_levels", ugMaxLevelsStr, true],
        ["soil_cover_depth_m", ugSoilDepthStr],
        ["min_green_ratio_pct", ugMinGreenStr],
        ["civil_defense_ratio_pct", ugCivilDefenseStr],
        ["core_mep_ratio", ugCoreMepStr],
      ];
      for (const [field, raw, isInt] of optMap) {
        const val = parseOptionalNumber(raw);
        if (val !== undefined) {
          (payload as unknown as Record<string, unknown>)[field] = isInt ? Math.round(val) : val;
        }
      }

      const res = await runUndergroundSpace(payload, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      onUndergroundResult(res);
      if (res.overlay_geojson?.features?.length) {
        onSelectOverlaySource("underground");
      }
      const overall = res.overall_status ?? res.status;
      setNotice(`地下车库与覆土绿地校核完成（综合判定：${solverStatusLabel(overall)} · ${res.reason_code}）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "地下车库与覆土绿地折算计算失败");
    } finally {
      finishAction(ctrl);
    }
  };

  // ③-A Spatial Hydrology handler
  const handleRunSpatialHydrology = async () => {
    const elevParsed = parseOptionalGeoJsonList(hydroElevPointsJson);
    const subParsed = parseOptionalGeoJsonList(hydroSubcatchmentsJson);
    const parseErr = elevParsed.error || subParsed.error;
    if (parseErr) {
      setError(parseErr);
      setNotice("");
      return;
    }

    const flight = beginAction("正在运行多子汇水区海绵径流与 D8 内涝模拟");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const bio = parseOptionalNumber(bioPctStr);
      const perm = parseOptionalNumber(permPavingPctStr);
      const green = parseOptionalNumber(greenRoofPctStr);
      const lidRatios: Record<string, number> = {};
      if (bio !== undefined) lidRatios.bioretention_pct = bio;
      if (perm !== undefined) lidRatios.permeable_paving_pct = perm;
      if (green !== undefined) lidRatios.green_roof_pct = green;

      const payload: SpatialHydrologyRequest = {
        project_id: reqProjectId,
        ...(effectiveParcelGeometry ? { parcel_boundary: effectiveParcelGeometry } : {}),
        ...(workspaceBuildings.length > 0
          ? {
              buildings: workspaceBuildings.map((b) => ({
                id: b.building_id || b.id,
                geometry: b.geometry,
                height_m: b.height_m,
              })),
            }
          : {}),
        ...(hydroDemPathStr.trim() ? { dem_path: hydroDemPathStr.trim() } : {}),
        ...(elevParsed.value ? { elevation_points: elevParsed.value } : {}),
        ...(subParsed.value ? { subcatchments: subParsed.value } : {}),
        ...(Object.keys(lidRatios).length > 0 ? { lid_ratios: lidRatios } : {}),
        persist: true,
      };
      const storm = parseOptionalNumber(designStormStr);
      const dur = parseOptionalNumber(stormDurationStr);
      const target = parseOptionalNumber(targetControlRateStr);
      if (storm !== undefined) payload.design_storm_mm = storm;
      if (dur !== undefined) payload.storm_duration_hr = dur;
      if (target !== undefined) payload.target_control_rate_pct = target;

      const res = await runSpatialHydrology(payload, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      onHydrologyResult(res);
      if (res.overlay_geojson?.features?.length) {
        onSelectOverlaySource("hydrology");
      }
      setNotice(`海绵径流与 D8 内涝模拟完成（${solverStatusLabel(res.status)} · ${res.engine_backend || res.reason_code}）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "多子汇水区海绵内涝模拟失败");
    } finally {
      finishAction(ctrl);
    }
  };

  // ③-B Wind Ventilation (FAI) handler
  const handleRunWindVentilation = async () => {
    let parsedRose: WindRoseSectorInput[] | undefined;
    const trimmedRose = windRoseJson.trim();
    if (trimmedRose) {
      try {
        const raw = JSON.parse(trimmedRose);
        if (!Array.isArray(raw)) {
          setError("季节风玫瑰必须为 JSON 数组，例如 [{\"dir_deg\": 180, \"freq_pct\": 60}]。");
          setNotice("");
          return;
        }
        parsedRose = raw as WindRoseSectorInput[];
      } catch {
        setError("风玫瑰 JSON 解析失败，请检查括号与字段格式。");
        setNotice("");
        return;
      }
    }

    const flight = beginAction("正在计算迎风面积比（FAI）与最小阻力通风廊道");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const payload: WindVentilationRequest = {
        project_id: reqProjectId,
        ...(effectiveParcelGeometry ? { parcel_boundary: effectiveParcelGeometry } : {}),
        ...(workspaceBuildings.length > 0
          ? {
              buildings: workspaceBuildings.map((b) => ({
                id: b.building_id || b.id,
                geometry: b.geometry,
                height_m: b.height_m,
                ...(b.floors != null ? { floors: b.floors } : {}),
              })),
            }
          : {}),
        ...(parsedRose ? { wind_rose: parsedRose } : {}),
        persist: true,
      };
      const dir = parseOptionalNumber(windDirStr);
      const cell = parseOptionalNumber(windCellSizeStr);
      if (dir !== undefined) payload.prevailing_wind_dir_deg = dir;
      if (cell !== undefined) payload.cell_size_m = cell;

      const res = await runWindVentilation(payload, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      onWindResult(res);
      if (res.overlay_geojson?.features?.length) {
        onSelectOverlaySource("wind");
      }
      setNotice(`风场 FAI 与通风廊道模拟完成（${solverStatusLabel(res.status)} · ${res.reason_code}）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "迎风面积比（FAI）与通风廊道模拟失败");
    } finally {
      finishAction(ctrl);
    }
  };

  // ④ Municipal Capacity & NIMBY handler
  const handleRunMunicipalCapacity = async () => {
    const facParsed = parseOptionalGeoJsonList(nimbyFacilitiesJson);
    const recParsed = parseOptionalGeoJsonList(nimbyReceptorsJson);
    const parseErr = facParsed.error || recParsed.error;
    if (parseErr) {
      setError(parseErr);
      setNotice("");
      return;
    }

    const flight = beginAction("正在校核市政基础设施容量与邻避设施间距");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const programGfa: Partial<Record<MunicipalProgramKey, number>> = {};
      const gfaEntries: Array<[MunicipalProgramKey, string]> = [
        ["residential", gfaResStr],
        ["commercial", gfaComStr],
        ["office", gfaOffStr],
        ["public_service", gfaPubStr],
        ["industrial", gfaIndStr],
      ];
      for (const [k, raw] of gfaEntries) {
        const val = parseOptionalNumber(raw);
        if (val !== undefined) programGfa[k] = val;
      }

      const availCaps: MunicipalAvailableCapacitiesInput = {};
      const wCap = parseOptionalNumber(availWaterStr);
      const sCap = parseOptionalNumber(availSewageStr);
      const eCap = parseOptionalNumber(availElectricStr);
      const hCap = parseOptionalNumber(availHeatingStr);
      if (wCap !== undefined) availCaps.water_m3_day = wCap;
      if (sCap !== undefined) availCaps.sewage_m3_day = sCap;
      if (eCap !== undefined) availCaps.electric_kw = eCap;
      if (hCap !== undefined) availCaps.heating_mw = hCap;

      const validMunicipalParcels = s4Parcels
        .filter((p) => p.geometry)
        .map((p) => ({ id: p.parcel_ref || p.plot_id, name: p.name, geometry: p.geometry }));

      const payload: MunicipalCapacityRequest = {
        project_id: reqProjectId,
        ...(Object.keys(programGfa).length > 0 ? { program_gfa_m2: programGfa } : {}),
        ...(climateZoneStr ? { climate_zone: climateZoneStr } : {}),
        ...(includeHeatingMode !== "auto" ? { include_heating: includeHeatingMode === "true" } : {}),
        ...(Object.keys(availCaps).length > 0 ? { available_capacities: availCaps } : {}),
        ...(facParsed.value ? { facilities: facParsed.value } : {}),
        ...(recParsed.value ? { receptors: recParsed.value } : {}),
        ...(validMunicipalParcels.length > 0 ? { parcels: validMunicipalParcels } : {}),
        persist: true,
      };
      const sim = parseOptionalNumber(simultaneityStr);
      const fireMax = parseOptionalNumber(fireCoverageMaxStr);
      if (sim !== undefined) payload.simultaneity_factor = sim;
      if (fireMax !== undefined) payload.fire_coverage_max_m = fireMax;

      const res = await runMunicipalCapacity(payload, ctrl.signal);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      onMunicipalResult(res);
      if (res.overlay_geojson?.features?.length) {
        onSelectOverlaySource("municipal");
      }
      const overall = res.overall_status ?? res.status;
      setNotice(`市政容量与邻避选址校核完成（综合判定：${solverStatusLabel(overall)} · ${res.reason_code}）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "市政容量与邻避设施校核失败");
    } finally {
      finishAction(ctrl);
    }
  };

  // Derived view helpers
  const ugSummary = useMemo(
    () => (undergroundResult ? undergroundStatusSummary(undergroundResult) : null),
    [undergroundResult],
  );
  const ugSoilBadge = useMemo(
    () =>
      undergroundResult?.green_audit
        ? soilCoverCreditBadge(
            undergroundResult.green_audit.soil_cover_depth_m,
            undergroundResult.green_audit.soil_cover_credit,
          )
        : null,
    [undergroundResult],
  );
  const windTierMeta = useMemo(
    () => (windResult ? faiVentilationTierMeta(windResult.ventilation_tier, windResult.mean_fai) : null),
    [windResult],
  );

  const gradingCut =
    gradingResult?.earthwork_summary?.total_cut_volume_m3 ??
    gradingResult?.earthwork_summary?.total_cut_m3 ??
    gradingResult?.earthwork_summary?.cut_volume_m3;
  const gradingFill =
    gradingResult?.earthwork_summary?.total_fill_volume_m3 ??
    gradingResult?.earthwork_summary?.total_fill_m3 ??
    gradingResult?.earthwork_summary?.fill_volume_m3;
  const gradingBalanceErr =
    gradingResult?.earthwork_summary?.balance_imbalance_pct ??
    gradingResult?.earthwork_summary?.balance_error_pct;

  return (
    <div
      role="tabpanel"
      id="solver-panel-engineering_fields"
      aria-labelledby="solver-tab-engineering_fields"
      className="space-y-3"
      data-testid="solver-panel-engineering-fields"
    >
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

      {/* ① 竖向标高与土方平衡 */}
      <details open className={card} data-testid="l6c-card-vertical-grading">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <Mountain size={13} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
            <b className="truncate text-xs">竖向标高与土方平衡</b>
          </div>
          {gradingResult && <StatusPill status={gradingResult.status} />}
        </summary>

        <div className="space-y-2 pt-1.5">
          <p className={hint}>
            需提供真实 GeoTIFF DEM 或实测高程点；缺失地形数据时严守 C3 诚实原则返回「数据不足」，绝不假设平地 z=0。
          </p>

          <label className="block space-y-1">
            <span className={hint}>GeoTIFF DEM 文件路径（可选）</span>
            <input
              type="text"
              aria-label="GeoTIFF DEM 路径"
              placeholder="留空则使用下方高程点 JSON"
              className={input}
              value={demPathStr}
              onChange={(e) => setDemPathStr(e.currentTarget.value)}
            />
          </label>

          <SpatialSourcePicker
            label="实测高程点 / 等高线（可选，缺失时严格返回数据不足）"
            textareaAriaLabel="实测高程点 GeoJSON"
            geometryHint="point"
            value={elevPointsJson}
            onChange={setElevPointsJson}
            demoSample={{ label: "5 点高程采样示例", value: DEMO_ELEV_POINTS }}
          />

          <div className="grid grid-cols-2 gap-1.5">
            <label className="space-y-1">
              <span className={hint}>设计防洪水位 (m)</span>
              <input
                type="number"
                step={0.1}
                aria-label="设计防洪水位"
                placeholder="可选，如 12.0"
                className={input}
                value={floodLevelStr}
                onChange={(e) => setFloodLevelStr(e.currentTarget.value)}
              />
            </label>
            <label className="space-y-1">
              <span className={hint}>防洪安全超高 (m)</span>
              <input
                type="number"
                step={0.1}
                min={0}
                aria-label="防洪安全超高"
                placeholder="默认 0.5"
                className={input}
                value={floodFreeboardStr}
                onChange={(e) => setFloodFreeboardStr(e.currentTarget.value)}
              />
            </label>
            <label className="space-y-1">
              <span className={hint}>压实系数 k</span>
              <input
                type="number"
                step={0.01}
                min={0.5}
                max={2}
                aria-label="土方压实系数"
                placeholder="默认 1.05"
                className={input}
                value={compactionStr}
                onChange={(e) => setCompactionStr(e.currentTarget.value)}
              />
            </label>
            <label className="space-y-1">
              <span className={hint}>挡土墙最大限高 (m)</span>
              <input
                type="number"
                step={0.5}
                min={0.5}
                aria-label="挡土墙最大限高"
                placeholder="默认 6.0"
                className={input}
                value={maxWallStr}
                onChange={(e) => setMaxWallStr(e.currentTarget.value)}
              />
            </label>
          </div>

          <details className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
            <summary className="cursor-pointer text-[11px] font-medium text-[var(--label-primary,#1d1d1f)]">
              自定义台地、道路与采样步长（可选）
            </summary>
            <div className="mt-2 space-y-1.5">
              <label className="block space-y-1">
                <span className={hint}>道路纵坡采样步长 (m)</span>
                <input
                  type="number"
                  step={1}
                  min={1}
                  aria-label="道路纵坡采样步长"
                  placeholder="默认 10.0"
                  className={input}
                  value={roadStepStr}
                  onChange={(e) => setRoadStepStr(e.currentTarget.value)}
                />
              </label>
              <SpatialSourcePicker
                label={`台地多边形（留空自动读取工程体块 ${workspaceBuildings.length} 栋）`}
                textareaAriaLabel="台地多边形 JSON"
                geometryHint="polygon"
                value={gradingPadsJson}
                onChange={setGradingPadsJson}
                demoSample={{ label: "商业台地多边形示例", value: DEMO_GRADING_PADS }}
              />
              <SpatialSourcePicker
                label="道路中心线（含 level/road_class）"
                textareaAriaLabel="道路中心线 JSON"
                geometryHint="line"
                value={gradingRoadsJson}
                onChange={setGradingRoadsJson}
                demoSample={{ label: "片区次干路示例", value: DEMO_GRADING_ROADS }}
              />
            </div>
          </details>

          <button
            type="button"
            data-testid="l6c-run-vertical-grading"
            aria-label="运行竖向标高与土方平衡"
            className={primary}
            disabled={!!busy}
            onClick={() => void handleRunVerticalGrading()}
          >
            运行竖向标高与土方平衡
          </button>

          {gradingResult && (
            <div
              className="space-y-2 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-2"
              data-testid="l6c-result-vertical-grading"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold">
                  评估结论 · <span className="font-mono text-[10.5px]">{gradingResult.reason_code}</span>
                </span>
                <StatusPill status={gradingResult.status} />
              </div>

              {Array.isArray(gradingResult.missing_inputs) && gradingResult.missing_inputs.length > 0 && (
                <p className="rounded-[7px] bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] px-2 py-1 text-[10.5px] text-[var(--status-warn,#b25000)]">
                  缺失必要输入（未假定平地）：{gradingResult.missing_inputs.join("、")}
                </p>
              )}

              <dl className="grid grid-cols-2 gap-1.5 tabular-nums">
                <div className={statTile}>
                  <dt className={hint}>总挖方 / 总填方</dt>
                  <dd className="font-semibold">
                    {formatEarthworkVolumeM3(gradingCut)} / {formatEarthworkVolumeM3(gradingFill)}
                  </dd>
                </div>
                <div className={statTile}>
                  <dt className={hint}>净土方 / 平衡偏差</dt>
                  <dd className="font-semibold">
                    {formatEarthworkVolumeM3(gradingResult.earthwork_summary?.net_earthwork_m3)} ·{" "}
                    {formatL4Percent(gradingBalanceErr, false, 1)}
                  </dd>
                </div>
                <div className={statTile}>
                  <dt className={hint}>地形平均 / 最大坡度</dt>
                  <dd className="font-semibold">
                    {formatL4Percent(gradingResult.terrain_summary?.mean_slope_pct, false, 1)} /{" "}
                    {formatL4Percent(gradingResult.terrain_summary?.max_slope_pct, false, 1)}
                  </dd>
                </div>
                <div className={statTile}>
                  <dt className={hint}>陡坡(&gt;25°)占比 / 最大挡墙</dt>
                  <dd className="font-semibold">
                    {formatL4Percent(gradingResult.terrain_summary?.steep_area_gt25_pct, false, 1)} /{" "}
                    {formatL4Metric(gradingResult.earthwork_summary?.max_retaining_wall_m_actual, " m", 2)}
                  </dd>
                </div>
              </dl>

              {Array.isArray(gradingResult.pads) && gradingResult.pads.length > 0 && (
                <div className="space-y-1 text-[10.5px] tabular-nums">
                  <div className="font-semibold text-[var(--label-primary,#1d1d1f)]">
                    台地设计标高（{gradingResult.pads.length} 处 · SceneIR 补丁{" "}
                    {Object.keys(gradingResult.scene_ir_elevation_patch ?? {}).length} 项）
                  </div>
                  <ul className="space-y-1">
                    {gradingResult.pads.slice(0, 6).map((p) => (
                      <li
                        key={p.pad_id}
                        className="flex items-center justify-between gap-2 rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1"
                      >
                        <span className="truncate font-medium">{p.name || p.pad_id}</span>
                        <span className="shrink-0 text-[var(--label-secondary,#6e6e73)]">
                          z* {formatL4Metric(p.design_z_m, "m", 2)} · 挡墙 {formatL4Metric(p.max_retaining_wall_m_actual, "m", 2)}
                        </span>
                        <StatusPill status={p.status} />
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {Array.isArray(gradingResult.road_slopes) && gradingResult.road_slopes.length > 0 && (
                <div className="space-y-1 text-[10.5px] tabular-nums">
                  <div className="font-semibold text-[var(--label-primary,#1d1d1f)]">道路纵坡核查</div>
                  <ul className="space-y-1">
                    {gradingResult.road_slopes.slice(0, 6).map((r) => (
                      <li
                        key={r.road_id}
                        className="flex items-center justify-between gap-2 rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1"
                      >
                        <span className="truncate font-medium">{r.name || r.road_id}</span>
                        <span className="shrink-0 text-[var(--label-secondary,#6e6e73)]">
                          最大 {formatL4Percent(r.max_grade_pct, false, 2)} / 限 {formatL4Percent(r.max_allowed_grade_pct, false, 1)}
                        </span>
                        <StatusPill status={r.status} />
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {Array.isArray(gradingResult.violations) && gradingResult.violations.length > 0 && (
                <p className="rounded-[7px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-1 text-[10.5px] text-[var(--status-err,#d70015)]">
                  违规项（{gradingResult.violations.length}）：
                  {gradingResult.violations
                    .slice(0, 4)
                    .map((v) => String(v.code || v.message || "VIOLATION"))
                    .join("、")}
                </p>
              )}

              <OverlayControls
                source="grading"
                featureCount={gradingResult.overlay_geojson?.features?.length ?? 0}
                activeSource={activeOverlaySource}
                onShow={onSelectOverlaySource}
                onClear={() => onSelectOverlaySource(null)}
                onLocate={onLocateOverlay}
              />
              {gradingResult.disclaimer && <p className={hint}>{gradingResult.disclaimer}</p>}
            </div>
          )}
        </div>
      </details>

      {/* ② 地下车库与覆土绿地折算 */}
      <details open className={card} data-testid="l6c-card-underground-space">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <Layers size={13} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
            <b className="truncate text-xs">地下车库与覆土绿地折算</b>
          </div>
          {undergroundResult && <StatusPill status={undergroundResult.overall_status ?? undergroundResult.status} />}
        </summary>

        <div className="space-y-2 pt-1.5">
          <p className={hint}>
            自动联动 L6-A 人工锁定的绿地率下限与车位配建标准；浅覆土（&lt;0.6m）按 0 折算并精准测算地下室退让面积。
          </p>

          <div className="grid grid-cols-2 gap-1.5">
            <label className="space-y-1">
              <span className={hint}>地上总计容建面 (㎡)</span>
              <input
                type="number"
                min={0}
                aria-label="地下评估总计容建面"
                placeholder="留空按实测输入"
                className={input}
                value={ugTotalGfaStr}
                onChange={(e) => setUgTotalGfaStr(e.currentTarget.value)}
              />
            </label>
            <label className="space-y-1">
              <span className={hint}>需配建车位数 (个，可选)</span>
              <input
                type="number"
                min={0}
                aria-label="需配建车位数"
                placeholder="留空按建面×指标"
                className={input}
                value={ugReqParkingStr}
                onChange={(e) => setUgReqParkingStr(e.currentTarget.value)}
              />
            </label>
            <label className="space-y-1">
              <span className={hint}>车位配建指标 (个/100㎡)</span>
              <input
                type="number"
                min={0}
                step={0.1}
                aria-label="每百平米车位配建指标"
                placeholder={lockedParkingPer100m2 != null ? `已锁定 ${lockedParkingPer100m2}` : "留空读取锁定台账"}
                className={input}
                value={ugParkingRateStr}
                onChange={(e) => setUgParkingRateStr(e.currentTarget.value)}
              />
            </label>
            <label className="space-y-1">
              <span className={hint}>顶板覆土深度 (m)</span>
              <input
                type="number"
                min={0}
                step={0.1}
                aria-label="地下室顶板覆土深度"
                placeholder="默认 1.5（如 0.5 / 2.0）"
                className={input}
                value={ugSoilDepthStr}
                onChange={(e) => setUgSoilDepthStr(e.currentTarget.value)}
              />
            </label>
            <label className="space-y-1">
              <span className={hint}>地下室退界 (m)</span>
              <input
                type="number"
                min={0}
                step={0.5}
                aria-label="地下室退界距离"
                placeholder="默认 5.0"
                className={input}
                value={ugSetbackStr}
                onChange={(e) => setUgSetbackStr(e.currentTarget.value)}
              />
            </label>
            <label className="space-y-1">
              <span className={hint}>最大地下室层数</span>
              <select
                aria-label="最大地下室层数"
                className={input}
                value={ugMaxLevelsStr}
                onChange={(e) => setUgMaxLevelsStr(e.currentTarget.value)}
              >
                <option value="">默认（B3）</option>
                <option value="1">B1（最多 1 层）</option>
                <option value="2">B2（最多 2 层）</option>
                <option value="3">B3（最多 3 层）</option>
                <option value="4">B4（最多 4 层）</option>
              </select>
            </label>
            <label className="space-y-1">
              <span className={hint}>绿地率下限 (%)</span>
              <input
                type="number"
                min={0}
                max={95}
                step={0.5}
                aria-label="地下评估绿地率下限"
                placeholder={lockedMinGreenRatioPct != null ? `已锁定 ${lockedMinGreenRatioPct}%` : "留空读取锁定台账"}
                className={input}
                value={ugMinGreenStr}
                onChange={(e) => setUgMinGreenStr(e.currentTarget.value)}
              />
            </label>
            <label className="space-y-1">
              <span className={hint}>人防配建比例 (%，可选)</span>
              <input
                type="number"
                min={0}
                max={100}
                step={0.5}
                aria-label="人防配建比例"
                placeholder="可选，如 6"
                className={input}
                value={ugCivilDefenseStr}
                onChange={(e) => setUgCivilDefenseStr(e.currentTarget.value)}
              />
            </label>
          </div>

          <details className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
            <summary className="cursor-pointer text-[11px] font-medium text-[var(--label-primary,#1d1d1f)]">
              设备核比例、自定义地下室轮廓、文保蓝线与 TOD 连通道（可选）
            </summary>
            <div className="mt-2 space-y-1.5">
              <label className="block space-y-1">
                <span className={hint}>核心筒与机房占比 (0–0.8)</span>
                <input
                  type="number"
                  min={0}
                  max={0.8}
                  step={0.05}
                  aria-label="核心筒与机房占比"
                  placeholder="默认 0.18"
                  className={input}
                  value={ugCoreMepStr}
                  onChange={(e) => setUgCoreMepStr(e.currentTarget.value)}
                />
              </label>
              <SpatialSourcePicker
                label="自定义地下室轮廓（可选）"
                textareaAriaLabel="自定义地下室轮廓 GeoJSON"
                geometryHint="polygon"
                value={ugBasementJson}
                onChange={setUgBasementJson}
                demoSample={{ label: "地下车库轮廓示例", value: DEMO_UG_BASEMENT }}
              />
              <SpatialSourcePicker
                label="文保地下避让区（可选）"
                textareaAriaLabel="文保地下避让区 GeoJSON"
                geometryHint="polygon"
                value={ugHeritageJson}
                onChange={setUgHeritageJson}
                demoSample={{ label: "历史建筑保护区示例", value: DEMO_UG_HERITAGE }}
              />
              <SpatialSourcePicker
                label="水系蓝线避让区（可选）"
                textareaAriaLabel="水系蓝线避让区 GeoJSON"
                geometryHint="line"
                value={ugWaterBluelineJson}
                onChange={setUgWaterBluelineJson}
                demoSample={{ label: "滨河蓝线示例", value: DEMO_UG_WATER }}
              />
              <SpatialSourcePicker
                label="TOD 地下连通道（可选，含通道宽度与净高）"
                textareaAriaLabel="TOD 地下连通道 JSON"
                geometryHint="line"
                value={ugTodConcourseJson}
                onChange={setUgTodConcourseJson}
                demoSample={{ label: "6.5m 宽 TOD 地下连通道", value: DEMO_UG_TOD }}
              />
            </div>
          </details>

          <button
            type="button"
            data-testid="l6c-run-underground-space"
            aria-label="运行地下车库与覆土绿地折算"
            className={primary}
            disabled={!!busy}
            onClick={() => void handleRunUndergroundSpace()}
          >
            运行地下车库与覆土绿地折算
          </button>

          {undergroundResult && (
            <div
              className="space-y-2 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-2"
              data-testid="l6c-result-underground-space"
            >
              {undergroundResult.locked_conditions_meta?.locked_active && (
                <p className="flex items-center gap-1 rounded-[7px] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2 py-1 text-[10.5px] font-medium text-[var(--status-ok,#248a3d)]">
                  <Lock size={11} aria-hidden="true" className="shrink-0" />
                  已联动锁定规划条件 v{undergroundResult.locked_conditions_meta.locked_revision ?? "—"}
                  {undergroundResult.locked_conditions_meta.clamped_fields?.length > 0
                    ? `（强制执行：${undergroundResult.locked_conditions_meta.clamped_fields.join("、")}）`
                    : ""}
                </p>
              )}

              {ugSummary && (
                <div
                  className={`rounded-[8px] border px-2.5 py-2 text-[11px] ${
                    ugSummary.tone === "blocked"
                      ? "border-[var(--status-err,#d70015)]/30 bg-[var(--status-err-tint,rgba(215,0,21,0.09))] text-[var(--status-err,#d70015)]"
                      : ugSummary.tone === "ok"
                      ? "border-[var(--status-ok,#248a3d)]/25 bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] text-[var(--status-ok,#248a3d)]"
                      : "border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] text-[var(--label-secondary,#6e6e73)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2 font-semibold">
                    <span className="flex items-center gap-1">
                      {ugSummary.tone === "blocked" && <AlertTriangle size={12} aria-hidden="true" />}
                      {ugSummary.label}
                    </span>
                    {ugSoilBadge && <StatusPill status={ugSoilBadge.tone} text={ugSoilBadge.label} />}
                  </div>
                  <p className="mt-0.5 leading-relaxed">{ugSummary.detail}</p>
                </div>
              )}

              <dl className="grid grid-cols-2 gap-1.5 tabular-nums">
                <div className={statTile}>
                  <dt className={hint}>单层净面积 / 最小内切宽</dt>
                  <dd className="font-semibold">
                    {formatL4Metric(undergroundResult.envelope?.net_basement_area_m2, " ㎡", 0)} /{" "}
                    {formatL4Metric(undergroundResult.envelope?.inscribed_width_m, " m", 1)}
                  </dd>
                </div>
                <div className={statTile}>
                  <dt className={hint}>需求层数 / 限高上限</dt>
                  <dd className="font-semibold">
                    {undergroundResult.parking_audit?.required_levels != null
                      ? `B${undergroundResult.parking_audit.required_levels}`
                      : "数据不足"}{" "}
                    /{" "}
                    {undergroundResult.parking_audit?.max_basement_levels != null
                      ? `B${undergroundResult.parking_audit.max_basement_levels}`
                      : "—"}
                  </dd>
                </div>
                <div className={statTile}>
                  <dt className={hint}>折算有效绿地率 / 法定下限</dt>
                  <dd className="font-semibold">
                    {formatL4Percent(undergroundResult.green_audit?.effective_green_ratio_pct, false, 2)} /{" "}
                    {formatL4Percent(undergroundResult.green_audit?.target_min_green_ratio_pct, false, 1)}
                  </dd>
                </div>
                <div className={statTile}>
                  <dt className={hint}>单层车位 / 总需车位</dt>
                  <dd className="font-semibold">
                    {formatL4Metric(undergroundResult.parking_audit?.stalls_per_floor, " 个", 0)} /{" "}
                    {formatL4Metric(undergroundResult.parking_audit?.required_parking_spaces, " 个", 0)}
                  </dd>
                </div>
              </dl>

              {(undergroundResult.green_audit?.basement_shrink_m2_needed != null ||
                undergroundResult.green_audit?.min_soil_depth_m_needed != null) && (
                <div className="rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2.5 py-1.5 text-[11px] tabular-nums">
                  <span className="font-semibold">绿地率修复测算：</span>
                  需缩减顶板外挑{" "}
                  <b>{formatL4Metric(undergroundResult.green_audit?.basement_shrink_m2_needed, " ㎡", 1)}</b>，或加厚覆土至{" "}
                  <b>{formatL4Metric(undergroundResult.green_audit?.min_soil_depth_m_needed, " m", 2)}</b>。
                </div>
              )}

              <div className="flex flex-wrap items-center gap-1.5 text-[10.5px]">
                <span className={hint}>分项状态：</span>
                <StatusPill
                  status={undergroundResult.civil_defense_audit?.status}
                  text={`人防 ${solverStatusLabel(undergroundResult.civil_defense_audit?.status)}`}
                />
                <StatusPill
                  status={undergroundResult.tod_concourse_audit?.status}
                  text={
                    undergroundResult.tod_concourse_audit?.status === "not_applicable"
                      ? "TOD 未配置"
                      : `TOD ${solverStatusLabel(undergroundResult.tod_concourse_audit?.status)}`
                  }
                />
              </div>

              {Array.isArray(undergroundResult.warnings) && undergroundResult.warnings.length > 0 && (
                <p className="rounded-[7px] bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] px-2 py-1 text-[10.5px] text-[var(--status-warn,#b25000)]">
                  工程预警：{undergroundResult.warnings.join("、")}
                </p>
              )}

              <OverlayControls
                source="underground"
                featureCount={undergroundResult.overlay_geojson?.features?.length ?? 0}
                activeSource={activeOverlaySource}
                onShow={onSelectOverlaySource}
                onClear={() => onSelectOverlaySource(null)}
                onLocate={onLocateOverlay}
              />
              {undergroundResult.disclaimer && <p className={hint}>{undergroundResult.disclaimer}</p>}
            </div>
          )}
        </div>
      </details>

      {/* ③ 真空间场内涝与通风廊道（FAI） */}
      <details open className={card} data-testid="l6c-card-spatial-fields">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <Wind size={13} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
            <b className="truncate text-xs">真空间场内涝与通风廊道（FAI）</b>
          </div>
          <div className="flex items-center gap-1">
            {hydrologyResult && <StatusPill status={hydrologyResult.status} text={`水文 ${solverStatusLabel(hydrologyResult.status)}`} />}
            {windResult && <StatusPill status={windResult.status} text={`风场 ${solverStatusLabel(windResult.status)}`} />}
          </div>
        </summary>

        <div className="space-y-3 pt-1.5">
          {/* 3A: Spatial Hydrology */}
          <div className="space-y-2 rounded-[9px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
            <div className="flex items-center gap-1.5 text-[11.5px] font-semibold">
              <Droplets size={12} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
              <span>多子汇水区海绵径流与 D8 内涝积水点</span>
            </div>

            <div className="grid grid-cols-2 gap-1.5">
              <label className="space-y-1">
                <span className={hint}>设计降雨量 (mm)</span>
                <input
                  type="number"
                  min={1}
                  aria-label="设计降雨量"
                  placeholder="默认 80"
                  className={input}
                  value={designStormStr}
                  onChange={(e) => setDesignStormStr(e.currentTarget.value)}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>降雨历时 (h)</span>
                <input
                  type="number"
                  min={0.25}
                  step={0.25}
                  aria-label="降雨历时"
                  placeholder="默认 2.0"
                  className={input}
                  value={stormDurationStr}
                  onChange={(e) => setStormDurationStr(e.currentTarget.value)}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>年径流控制率目标 (%)</span>
                <input
                  type="number"
                  min={1}
                  max={99}
                  aria-label="年径流控制率目标"
                  placeholder="默认 75"
                  className={input}
                  value={targetControlRateStr}
                  onChange={(e) => setTargetControlRateStr(e.currentTarget.value)}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>生物滞留带占比 (%)</span>
                <input
                  type="number"
                  min={0}
                  max={100}
                  aria-label="生物滞留带占比"
                  placeholder="可选，如 20"
                  className={input}
                  value={bioPctStr}
                  onChange={(e) => setBioPctStr(e.currentTarget.value)}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>透水铺装占比 (%)</span>
                <input
                  type="number"
                  min={0}
                  max={100}
                  aria-label="透水铺装占比"
                  placeholder="可选，如 30"
                  className={input}
                  value={permPavingPctStr}
                  onChange={(e) => setPermPavingPctStr(e.currentTarget.value)}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>绿色屋顶占比 (%)</span>
                <input
                  type="number"
                  min={0}
                  max={100}
                  aria-label="绿色屋顶占比"
                  placeholder="可选，如 25"
                  className={input}
                  value={greenRoofPctStr}
                  onChange={(e) => setGreenRoofPctStr(e.currentTarget.value)}
                />
              </label>
            </div>

            <details className="rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-2">
              <summary className="cursor-pointer text-[11px] font-medium">
                水文 DEM / 高程点 / 子汇水区坡度图层（缺省时返回数据不足）
              </summary>
              <div className="mt-2 space-y-2">
                <input
                  type="text"
                  aria-label="水文 DEM 路径"
                  placeholder="GeoTIFF DEM 路径（可选）"
                  className={input}
                  value={hydroDemPathStr}
                  onChange={(e) => setHydroDemPathStr(e.currentTarget.value)}
                />
                <SpatialSourcePicker
                  label="水文高程点（可选）"
                  textareaAriaLabel="水文高程点 JSON"
                  geometryHint="point"
                  value={hydroElevPointsJson}
                  onChange={setHydroElevPointsJson}
                  demoSample={{ label: "水文 5 点高程示例", value: DEMO_ELEV_POINTS }}
                />
                <SpatialSourcePicker
                  label="子汇水区（含坡度与不透水率）"
                  textareaAriaLabel="子汇水区 JSON"
                  geometryHint="polygon"
                  value={hydroSubcatchmentsJson}
                  onChange={setHydroSubcatchmentsJson}
                  demoSample={{ label: "2 个典型子汇水区", value: DEMO_HYDRO_SUBCATCHMENTS }}
                />
              </div>
            </details>

            <button
              type="button"
              data-testid="l6c-run-spatial-hydrology"
              aria-label="运行多子汇水区海绵内涝模拟"
              className={primary}
              disabled={!!busy}
              onClick={() => void handleRunSpatialHydrology()}
            >
              运行多子汇水区海绵内涝模拟
            </button>

            {hydrologyResult && (
              <div
                className="space-y-2 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-2"
                data-testid="l6c-result-spatial-hydrology"
              >
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <span className="text-[11px] font-semibold">
                    引擎：
                    {hydrologyResult.engine_backend === "pyswmm_multi_subcatchment"
                      ? "PySWMM5 多子汇水区"
                      : hydrologyResult.engine_backend === "builtin_scs_cn_routing"
                      ? "SCS-CN 兜底路由"
                      : "未执行"}
                  </span>
                  <StatusPill status={hydrologyResult.status} />
                </div>

                {Array.isArray(hydrologyResult.missing_inputs) && hydrologyResult.missing_inputs.length > 0 && (
                  <p className="rounded-[7px] bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] px-2 py-1 text-[10.5px] text-[var(--status-warn,#b25000)]">
                    缺失水文地形输入：{hydrologyResult.missing_inputs.join("、")}
                  </p>
                )}

                <dl className="grid grid-cols-2 gap-1.5 tabular-nums">
                  <div className={statTile}>
                    <dt className={hint}>年径流控制率 / 目标</dt>
                    <dd className="font-semibold">
                      {formatL4Percent(hydrologyResult.annual_runoff_control_rate_pct, false, 1)} /{" "}
                      {formatL4Percent(hydrologyResult.target_control_rate_pct, false, 1)}
                    </dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>需调蓄容积 / 内涝点</dt>
                    <dd className="font-semibold">
                      {formatEarthworkVolumeM3(hydrologyResult.required_detention_storage_m3)} ·{" "}
                      {formatHonestCount(
                        Array.isArray(hydrologyResult.inundation_hotspots)
                          ? hydrologyResult.inundation_hotspots.length
                          : null,
                        " 处",
                        hydrologyResult.status,
                      )}
                    </dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>开发前 / 后洪峰流量</dt>
                    <dd className="font-semibold">
                      {formatL4Metric(hydrologyResult.pre_dev_peak_discharge_m3_s, " m³/s", 3)} /{" "}
                      {formatL4Metric(hydrologyResult.post_dev_peak_discharge_m3_s, " m³/s", 3)}
                    </dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>LID 削峰后流量</dt>
                    <dd className="font-semibold">
                      {formatL4Metric(hydrologyResult.lid_mitigated_peak_discharge_m3_s, " m³/s", 3)}
                    </dd>
                  </div>
                </dl>

                <OverlayControls
                  source="hydrology"
                  featureCount={hydrologyResult.overlay_geojson?.features?.length ?? 0}
                  activeSource={activeOverlaySource}
                  onShow={onSelectOverlaySource}
                  onClear={() => onSelectOverlaySource(null)}
                  onLocate={onLocateOverlay}
                />
              </div>
            )}
          </div>

          {/* 3B: Wind Ventilation FAI */}
          <div className="space-y-2 rounded-[9px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
            <div className="flex items-center gap-1.5 text-[11.5px] font-semibold">
              <Wind size={12} aria-hidden="true" className="text-[var(--accent,#0071e3)]" />
              <span>迎风面积比（FAI λF）与通风廊道（LCP）</span>
            </div>
            <p className={hint}>
              不预设虚构主导风向；请填写实测气象主导风向角或季节风玫瑰，缺失风向数据时严格返回「数据不足」。
            </p>

            <div className="grid grid-cols-2 gap-1.5">
              <label className="space-y-1">
                <span className={hint}>主导风向方位角 (0–360°)</span>
                <input
                  type="number"
                  min={0}
                  max={360}
                  step={5}
                  aria-label="主导风向方位角"
                  placeholder="必填其一，如南风 180"
                  className={input}
                  value={windDirStr}
                  onChange={(e) => setWindDirStr(e.currentTarget.value)}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>分析网格分辨率 (m)</span>
                <input
                  type="number"
                  min={5}
                  max={500}
                  step={5}
                  aria-label="风场网格分辨率"
                  placeholder="默认 50"
                  className={input}
                  value={windCellSizeStr}
                  onChange={(e) => setWindCellSizeStr(e.currentTarget.value)}
                />
              </label>
            </div>

            <div className="space-y-1.5 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-2">
              <div className="flex flex-wrap items-center justify-between gap-1">
                <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--label-primary,#1d1d1f)]">
                  <Sparkles size={11} className="text-[var(--accent,#0071e3)]" aria-hidden="true" />
                  中国主要城市季节风玫瑰预设（一键填入，教学参考）
                </span>
                {windRoseJson.trim() && (
                  <button
                    type="button"
                    onClick={() => setWindRoseJson("")}
                    className="text-[10.5px] text-[var(--label-secondary,#6e6e73)] hover:text-[var(--status-err,#d70015)]"
                  >
                    清空风玫瑰
                  </button>
                )}
              </div>
              <div className="flex flex-wrap gap-1">
                {CITY_WIND_ROSE_PRESETS.map((preset) => (
                  <button
                    key={preset.city}
                    type="button"
                    title={preset.seasonNote}
                    onClick={() => {
                      setWindDirStr(String(preset.dominantDir));
                      setWindRoseJson(JSON.stringify(preset.rose));
                    }}
                    className="rounded-[7px] border border-[var(--sep-strong,rgba(0,0,0,0.12))] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-0.5 text-[11px] font-medium text-[var(--label-primary,#1d1d1f)] hover:border-[var(--accent,#0071e3)] hover:bg-[var(--accent-tint,rgba(0,113,227,0.10))] hover:text-[var(--accent,#0071e3)]"
                  >
                    {preset.city}
                  </button>
                ))}
              </div>
              {windRoseJson.trim() && (
                <p className="rounded-[6px] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2 py-1 text-[10.5px] font-medium text-[var(--status-ok,#248a3d)]">
                  已载入季节风玫瑰配置（主导方位角 {windDirStr || "按玫瑰权重"}°）
                </p>
              )}
              <details className="pt-0.5">
                <summary className="cursor-pointer text-[10.5px] text-[var(--label-secondary,#6e6e73)]">
                  高级：手动查看/编辑季节风玫瑰 JSON
                </summary>
                <textarea
                  rows={2}
                  aria-label="季节风玫瑰 JSON"
                  placeholder='示例 [{"dir_deg":180,"freq_pct":65},{"dir_deg":135,"freq_pct":35}]'
                  className={input + " mt-1.5 font-mono text-[11px]"}
                  value={windRoseJson}
                  onChange={(e) => setWindRoseJson(e.currentTarget.value)}
                />
              </details>
            </div>

            <button
              type="button"
              data-testid="l6c-run-wind-ventilation"
              aria-label="运行风场 FAI 与通风廊道模拟"
              className={primary}
              disabled={!!busy}
              onClick={() => void handleRunWindVentilation()}
            >
              运行风场 FAI 与通风廊道模拟
            </button>

            {windResult && (
              <div
                className="space-y-2 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-2"
                data-testid="l6c-result-wind-ventilation"
              >
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  {windTierMeta && <StatusPill status={windTierMeta.tone} text={windTierMeta.label} />}
                  <StatusPill status={windResult.status} />
                </div>

                {Array.isArray(windResult.missing_inputs) && windResult.missing_inputs.length > 0 && (
                  <p className="rounded-[7px] bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] px-2 py-1 text-[10.5px] text-[var(--status-warn,#b25000)]">
                    缺失风场气象输入：{windResult.missing_inputs.join("、")}
                  </p>
                )}

                <dl className="grid grid-cols-2 gap-1.5 tabular-nums">
                  <div className={statTile}>
                    <dt className={hint}>平均 FAI / 峰值 FAI</dt>
                    <dd className="font-semibold">
                      {formatL4Metric(windResult.mean_fai, "", 3)} / {formatL4Metric(windResult.max_fai, "", 3)}
                    </dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>静风阻断格 / 通风廊道</dt>
                    <dd className="font-semibold">
                      {formatL4Metric(windResult.stagnation_cell_count, " 格", 0)} /{" "}
                      {formatHonestCount(
                        Array.isArray(windResult.corridors) ? windResult.corridors.length : null,
                        " 条",
                        windResult.status,
                      )}
                    </dd>
                  </div>
                </dl>

                {Array.isArray(windResult.wind_blocking_building_ids) &&
                  windResult.wind_blocking_building_ids.length > 0 && (
                    <p className="rounded-[7px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-1 text-[10.5px] text-[var(--status-err,#d70015)]">
                      主要风墙阻断建筑：{windResult.wind_blocking_building_ids.slice(0, 8).join("、")}
                    </p>
                  )}

                <OverlayControls
                  source="wind"
                  featureCount={windResult.overlay_geojson?.features?.length ?? 0}
                  activeSource={activeOverlaySource}
                  onShow={onSelectOverlaySource}
                  onClear={() => onSelectOverlaySource(null)}
                  onLocate={onLocateOverlay}
                />
              </div>
            )}
          </div>
        </div>
      </details>

      {/* ④ 市政容量与邻避设施校核 */}
      <details open className={card} data-testid="l6c-card-municipal-capacity">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <Zap size={13} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
            <b className="truncate text-xs">市政容量与邻避设施校核</b>
          </div>
          {municipalResult && <StatusPill status={municipalResult.overall_status ?? municipalResult.status} />}
        </summary>

        <div className="space-y-2 pt-1.5">
          <p className={hint}>
            分业态计算给水、污水、用电与严寒/寒冷区供热负荷；上位管网/厂站供给留空时诚实标为「数据不足」，不假设供给无限。
          </p>

          <div className="grid grid-cols-2 gap-1.5">
            <label className="space-y-1">
              <span className={hint}>居住计容建面 (㎡)</span>
              <input
                type="number"
                min={0}
                aria-label="居住计容建面"
                placeholder="可选，如 50000"
                className={input}
                value={gfaResStr}
                onChange={(e) => setGfaResStr(e.currentTarget.value)}
              />
            </label>
            <label className="space-y-1">
              <span className={hint}>商业计容建面 (㎡)</span>
              <input
                type="number"
                min={0}
                aria-label="商业计容建面"
                placeholder="可选"
                className={input}
                value={gfaComStr}
                onChange={(e) => setGfaComStr(e.currentTarget.value)}
              />
            </label>
            <label className="space-y-1">
              <span className={hint}>办公计容建面 (㎡)</span>
              <input
                type="number"
                min={0}
                aria-label="办公计容建面"
                placeholder="可选"
                className={input}
                value={gfaOffStr}
                onChange={(e) => setGfaOffStr(e.currentTarget.value)}
              />
            </label>
            <label className="space-y-1">
              <span className={hint}>公服 / 工业建面 (㎡)</span>
              <div className="grid grid-cols-2 gap-1">
                <input
                  type="number"
                  min={0}
                  aria-label="公服计容建面"
                  placeholder="公服"
                  className={input + " !px-1.5"}
                  value={gfaPubStr}
                  onChange={(e) => setGfaPubStr(e.currentTarget.value)}
                />
                <input
                  type="number"
                  min={0}
                  aria-label="工业计容建面"
                  placeholder="工业"
                  className={input + " !px-1.5"}
                  value={gfaIndStr}
                  onChange={(e) => setGfaIndStr(e.currentTarget.value)}
                />
              </div>
            </label>
            <label className="space-y-1">
              <span className={hint}>建筑气候分区</span>
              <select
                aria-label="市政气候分区"
                className={input}
                value={climateZoneStr}
                onChange={(e) => setClimateZoneStr(e.currentTarget.value as "" | ClimateZone)}
              >
                <option value="">未指定</option>
                <option value="I">I 严寒区（自动启用供热）</option>
                <option value="II">II 寒冷区（自动启用供热）</option>
                <option value="III">III 夏热冬冷区</option>
                <option value="IV">IV 夏热冬暖区</option>
                <option value="V">V 温和区</option>
                <option value="VI">VI 严寒高海拔</option>
                <option value="VII">VII 严寒极区</option>
              </select>
            </label>
            <label className="space-y-1">
              <span className={hint}>集中供热核算 / 需要系数</span>
              <div className="grid grid-cols-2 gap-1">
                <select
                  aria-label="集中供热核算开关"
                  className={input + " !px-1.5"}
                  value={includeHeatingMode}
                  onChange={(e) => setIncludeHeatingMode(e.currentTarget.value as "auto" | "true" | "false")}
                >
                  <option value="auto">按分区</option>
                  <option value="true">启用</option>
                  <option value="false">关闭</option>
                </select>
                <input
                  type="number"
                  min={0.1}
                  max={1}
                  step={0.05}
                  aria-label="用电同时系数"
                  placeholder="0.75"
                  className={input + " !px-1.5"}
                  value={simultaneityStr}
                  onChange={(e) => setSimultaneityStr(e.currentTarget.value)}
                />
              </div>
            </label>
          </div>

          <details className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
            <summary className="cursor-pointer text-[11px] font-medium text-[var(--label-primary,#1d1d1f)]">
              上位供给余量与邻避设施 / 消防站选址 JSON（可选，留空按 C3 诚实标注）
            </summary>
            <div className="mt-2 space-y-1.5">
              <div className="grid grid-cols-2 gap-1.5">
                <input
                  type="number"
                  min={0}
                  aria-label="上位给水供给容量"
                  placeholder="给水余量 m³/d（留空标数据不足）"
                  className={input}
                  value={availWaterStr}
                  onChange={(e) => setAvailWaterStr(e.currentTarget.value)}
                />
                <input
                  type="number"
                  min={0}
                  aria-label="上位污水接纳容量"
                  placeholder="污水余量 m³/d（留空标数据不足）"
                  className={input}
                  value={availSewageStr}
                  onChange={(e) => setAvailSewageStr(e.currentTarget.value)}
                />
                <input
                  type="number"
                  min={0}
                  aria-label="上位供电容量"
                  placeholder="供电余量 kW（留空标数据不足）"
                  className={input}
                  value={availElectricStr}
                  onChange={(e) => setAvailElectricStr(e.currentTarget.value)}
                />
                <input
                  type="number"
                  min={0}
                  step={0.1}
                  aria-label="上位供热容量"
                  placeholder="供热余量 MW（留空标数据不足）"
                  className={input}
                  value={availHeatingStr}
                  onChange={(e) => setAvailHeatingStr(e.currentTarget.value)}
                />
              </div>
              <input
                type="number"
                min={100}
                step={100}
                aria-label="消防站覆盖半径上限"
                placeholder="消防站最大覆盖半径 m（默认 2500）"
                className={input}
                value={fireCoverageMaxStr}
                onChange={(e) => setFireCoverageMaxStr(e.currentTarget.value)}
              />
              <SpatialSourcePicker
                label="市政邻避设施（变电站 / 垃圾转运站 / 消防站等）"
                textareaAriaLabel="市政邻避设施 JSON"
                geometryHint="point"
                value={nimbyFacilitiesJson}
                onChange={setNimbyFacilitiesJson}
                demoSample={{ label: "转运站+消防站示例", value: DEMO_NIMBY_FACILITIES }}
              />
              <SpatialSourcePicker
                label="敏感保护目标（住宅 / 幼儿园 / 学校 / 医院）"
                textareaAriaLabel="敏感保护目标 JSON"
                geometryHint="polygon"
                value={nimbyReceptorsJson}
                onChange={setNimbyReceptorsJson}
                demoSample={{ label: "居住敏感目标示例", value: DEMO_NIMBY_RECEPTORS }}
              />
            </div>
          </details>

          <button
            type="button"
            data-testid="l6c-run-municipal-capacity"
            aria-label="运行市政容量与邻避设施校核"
            className={primary}
            disabled={!!busy}
            onClick={() => void handleRunMunicipalCapacity()}
          >
            运行市政容量与邻避设施校核
          </button>

          {municipalResult && (
            <div
              className="space-y-2 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-2"
              data-testid="l6c-result-municipal-capacity"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold">
                  容量平衡 · <span className="font-mono text-[10.5px]">{municipalResult.reason_code}</span>
                </span>
                <StatusPill status={municipalResult.overall_status ?? municipalResult.status} />
              </div>

              {Array.isArray(municipalResult.missing_inputs) && municipalResult.missing_inputs.length > 0 && (
                <p className="rounded-[7px] bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] px-2 py-1 text-[10.5px] text-[var(--status-warn,#b25000)]">
                  缺失输入（未虚构供给余量）：{municipalResult.missing_inputs.join("、")}
                </p>
              )}

              <dl className="grid grid-cols-2 gap-1.5 tabular-nums">
                <div className={statTile}>
                  <dt className={hint}>给水日需水量</dt>
                  <dd className="font-semibold">
                    {formatUtilityLoad(municipalResult.demands?.water_demand_m3_day, "m³/d", 1)}
                  </dd>
                </div>
                <div className={statTile}>
                  <dt className={hint}>污水日排放量</dt>
                  <dd className="font-semibold">
                    {formatUtilityLoad(municipalResult.demands?.sewage_discharge_m3_day, "m³/d", 1)}
                  </dd>
                </div>
                <div className={statTile}>
                  <dt className={hint}>用电峰值负荷</dt>
                  <dd className="font-semibold">
                    {formatUtilityLoad(municipalResult.demands?.electric_load_kw, "kW", 1)}
                  </dd>
                </div>
                <div className={statTile}>
                  <dt className={hint}>北方集中供热负荷</dt>
                  <dd className="font-semibold">
                    {municipalResult.capacity_audit?.heating_applicable === false
                      ? "本气候区不适用"
                      : formatUtilityLoad(municipalResult.demands?.district_heating_load_mw, "MW", 3)}
                  </dd>
                </div>
              </dl>

              {municipalResult.capacity_balance && (
                <div className="space-y-1 text-[10.5px] tabular-nums">
                  <div className="font-semibold text-[var(--label-primary,#1d1d1f)]">上位供给平衡校核</div>
                  <ul className="space-y-1">
                    {(["water", "sewage", "electric", "heating"] as const).map((key) => {
                      const item = municipalResult.capacity_balance?.[key];
                      if (!item) return null;
                      const meta = UTILITY_LABELS[key];
                      return (
                        <li
                          key={key}
                          className="flex items-center justify-between gap-2 rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1"
                        >
                          <span className="font-medium">{meta.name}</span>
                          <span className="text-[var(--label-secondary,#6e6e73)]">
                            {item.status === "not_applicable"
                              ? "不适用"
                              : `供给 ${formatUtilityLoad(item.available, meta.unit, 1)}`}
                          </span>
                          <StatusPill status={item.status} />
                        </li>
                      );
                    })}
                  </ul>
                </div>
              )}

              {municipalResult.nimby_siting && municipalResult.nimby_siting.status !== "not_evaluated" && (
                <div className="flex flex-wrap items-center justify-between gap-1.5 rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1.5 text-[10.5px]">
                  <span>
                    邻避选址核查（
                    {formatHonestCount(
                      municipalResult.nimby_siting.checked_nimby_pairs,
                      " 对",
                      municipalResult.nimby_siting.status,
                    )}
                    {municipalResult.nimby_siting.fire_station_coverage
                      ? ` · 消防最远 ${formatL4Metric(municipalResult.nimby_siting.fire_station_coverage.farthest_distance_m, "m", 0)}`
                      : ""}
                    ）
                  </span>
                  <StatusPill status={municipalResult.nimby_siting.status} />
                </div>
              )}

              {Array.isArray(municipalResult.violations) && municipalResult.violations.length > 0 && (
                <p className="rounded-[7px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-1 text-[10.5px] text-[var(--status-err,#d70015)]">
                  违规项（{municipalResult.violations.length}）：
                  {municipalResult.violations
                    .slice(0, 4)
                    .map((v) => String(v.code || v.utility || "VIOLATION"))
                    .join("、")}
                </p>
              )}

              <OverlayControls
                source="municipal"
                featureCount={municipalResult.overlay_geojson?.features?.length ?? 0}
                activeSource={activeOverlaySource}
                onShow={onSelectOverlaySource}
                onClear={() => onSelectOverlaySource(null)}
                onLocate={onLocateOverlay}
              />
              {municipalResult.disclaimer && <p className={hint}>{municipalResult.disclaimer}</p>}
            </div>
          )}
        </div>
      </details>
    </div>
  );
}
