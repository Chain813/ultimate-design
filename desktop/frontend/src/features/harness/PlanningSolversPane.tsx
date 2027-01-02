import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { Map as MapLibre } from "maplibre-gl";
import { Crosshair, FileSearch, Globe, Lock, Mountain, Plus, RefreshCw, ShieldCheck, Sparkles, Trash2, Unlock } from "lucide-react";
import { SpatialSourcePicker } from "../../components/ui/SpatialSourcePicker";
import type { Project } from "./contract";
import { DistrictRenewalTab } from "./DistrictRenewalTab";
import { EngineeringFieldsTab, type EngineeringOverlaySource } from "./EngineeringFieldsTab";
import type {
  MunicipalCapacityResponse,
  SpatialHydrologyResponse,
  UndergroundSpaceResponse,
  VerticalGradingResponse,
  WindVentilationResponse,
} from "./engineeringClient";
import { locateOverlay, type HarnessOverlay } from "./overlay";
import { button, card, hint, input, insetCard, primary, row, section, statTile } from "./HarnessControls";
import { listS4Parcels, type S4ParcelItem } from "./s4Client";
import { parseOptionalNumber } from "./sp2Logic";
import {
  solveRuralConsolidation,
  type CapacityTransferResponse,
  type NetworkSubdivisionResponse,
  type RenewalProformaResponse,
  type RuralConsolidationResponse,
} from "./districtClient";
import {
  evaluateGlobalRegulations,
  extractPlanningConditionsDraft,
  fetchGlobalRegulationPacks,
  fetchPlanningConditionsState,
  listRuralVillagePlans,
  lockPlanningConditions,
  saveContextBuildingOverrides,
  saveGlobalRegulationProfile,
  solveDistrictFabric,
  solveRuralVillagePlan,
  solveSunlightAndFire,
  solveThreeLines,
  unlockPlanningConditions,
  type BuildingSensitivity,
  type ClimateZone,
  type DistrictFabricResponse,
  type GlobalRegulationEvaluateResponse,
  type GlobalRegulationPacksResponse,
  type PlanningConditionProvenanceItem,
  type PlanningConditionsRecord,
  type PlanningConditionsStateResponse,
  type PlanningSolverStatus,
  type RuralHomesteadInput,
  type RuralVillageResponse,
  type RuralVillageSavedPlan,
  type StandardSolarDay,
  type SunlightFireResponse,
  type ThreeLinesProjectType,
  type ThreeLinesResponse,
  type UntaggedContextPolicy,
  type VillageCategory,
} from "./planningClient";
import {
  buildPlanningConditionsPayload,
  BUILDING_SENSITIVITY_LABELS,
  CONDITION_FIELD_LABELS,
  conditionsRecordToForm,
  describeThreeLinesCheck,
  EMPTY_CONDITIONS_FORM,
  extractBuildingsFromWorkspace,
  extractDistrictFabricOverlay,
  extractDistrictRenewalOverlay,
  extractEngineeringFieldsOverlay,
  extractGlobalRegulationsOverlay,
  extractParcelsForPlanning,
  extractRuralConsolidationOverlay,
  extractRuralVillageOverlay,
  extractSunlightFireOverlay,
  extractThreeLinesOverlay,
  formatConditionsLockBadge,
  formatDuplicateHouseholds,
  formatFetchErrorMessage,
  formatHonestCount,
  formatL4Metric,
  formatL4Percent,
  formatOffsiteSunlightDelta,
  formatOperatorMetricValue,
  GLOBAL_SOLAR_DAY_OPTIONS,
  isIgnorableFetchError,
  mergeOverlayCollections,
  normalizePlanningSubTab,
  parseOptionalGeoJson,
  parseOptionalGeoJsonList,
  PLANNING_SOLVER_TABS,
  RURAL_FACILITY_CHECKLIST_ITEMS,
  solverStatusLabel,
  solverStatusTone,
  summarizeGlobalRegulations,
  VILLAGE_CATEGORY_LABELS,
  VILLAGE_CATEGORY_RULES,
  type ConditionsFormState,
  type PlanningSolverTab,
} from "./l4Logic";
import type { HarnessWorkspaceState } from "./workspaceState";

const STATUS_BADGE: Record<PlanningSolverStatus, string> = {
  ok: "bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] text-[var(--status-ok,#248a3d)]",
  blocked: "bg-[var(--status-err-tint,rgba(215,0,21,0.09))] text-[var(--status-err,#d70015)]",
  insufficient_data: "bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] text-[var(--status-warn,#b25000)]",
};

const LOCK_BADGE_TONE: Record<"ok" | "warn" | "neutral", string> = {
  ok: STATUS_BADGE.ok,
  warn: STATUS_BADGE.insufficient_data,
  neutral: "bg-[var(--surface-secondary,#efeff4)] text-[var(--label-secondary,#6e6e73)]",
};

function isAbortError(err: unknown): boolean {
  return typeof err === "object" && err !== null && (err as { name?: unknown }).name === "AbortError";
}

function StatusPill({ status, text }: { status: string | null | undefined; text?: string }) {
  const tone = solverStatusTone(status);
  return (
    <span className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${STATUS_BADGE[tone]}`}>
      {text ?? solverStatusLabel(status)}
    </span>
  );
}

interface HomesteadDraftRow {
  id: string;
  household_id: string;
  footprint_m2: string;
  floors: string;
  height_m: string;
  is_new: boolean;
}

const DEFAULT_FACILITY_ITEMS: Array<[string, string]> = RURAL_FACILITY_CHECKLIST_ITEMS;

const DEMO_THREE_LINES_FARMLAND = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_farmland_1", name: "【教学示例】永久基本农田保护片区", watermark: "教学示例数据 · 仅作演示" },
      geometry: {
        type: "Polygon",
        coordinates: [[[125.331, 43.892], [125.335, 43.892], [125.335, 43.895], [125.331, 43.895], [125.331, 43.892]]],
      },
    },
  ],
});

const DEMO_THREE_LINES_ECO = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_eco_1", name: "【教学示例】生态保护红线湿地缓冲带", watermark: "教学示例数据 · 仅作演示" },
      geometry: {
        type: "Polygon",
        coordinates: [[[125.344, 43.901], [125.348, 43.901], [125.348, 43.904], [125.344, 43.904], [125.344, 43.901]]],
      },
    },
  ],
});

const DEMO_THREE_LINES_UDB = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_udb_1", name: "【教学示例】城镇开发边界范围", watermark: "教学示例数据 · 仅作演示" },
      geometry: {
        type: "Polygon",
        coordinates: [[[125.330, 43.890], [125.350, 43.890], [125.350, 43.908], [125.330, 43.908], [125.330, 43.890]]],
      },
    },
  ],
});

const DEMO_VILLAGE_BOUNDARY = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_village_1", name: "【教学示例】示范村庄建设边界", watermark: "教学示例数据 · 仅作演示" },
      geometry: {
        type: "Polygon",
        coordinates: [[[125.336, 43.895], [125.341, 43.895], [125.341, 43.899], [125.336, 43.899], [125.336, 43.895]]],
      },
    },
  ],
});

const DEMO_IDLE_HOMESTEADS = JSON.stringify([
  { id: "demo_ih_1", area_m2: 220, name: "【教学示例】闲置宅基地 1 号" },
  { id: "demo_ih_2", area_m2: 185, name: "【教学示例】闲置宅基地 2 号" },
  { id: "demo_ih_3", area_m2: 240, name: "【教学示例】闲置宅基地 3 号" },
]);

const DEMO_EXISTING_FARMLAND = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_ef_1", grade: 7, name: "【教学示例】零散耕地 A" },
      geometry: { type: "Polygon", coordinates: [[[125.332, 43.893], [125.334, 43.893], [125.334, 43.895], [125.332, 43.895], [125.332, 43.893]]] },
    },
    {
      type: "Feature",
      properties: { id: "demo_ef_2", grade: 7, name: "【教学示例】零散耕地 B" },
      geometry: { type: "Polygon", coordinates: [[[125.335, 43.893], [125.337, 43.893], [125.337, 43.895], [125.335, 43.895], [125.335, 43.893]]] },
    },
  ],
});

const DEMO_CONSOLIDATED_FARMLAND = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_cf_1", grade: 5, has_tractor_road: true, name: "【教学示例】连片高标准农田" },
      geometry: { type: "Polygon", coordinates: [[[125.332, 43.893], [125.3375, 43.893], [125.3375, 43.8955], [125.332, 43.8955], [125.332, 43.893]]] },
    },
  ],
});

const DEMO_FLOOD_ZONE = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_flood_1", name: "【教学示例】山洪沟道淹没线" },
      geometry: { type: "Polygon", coordinates: [[[125.342, 43.894], [125.344, 43.894], [125.344, 43.896], [125.342, 43.896], [125.342, 43.894]]] },
    },
  ],
});

const DEMO_GEOHAZARD_ZONE = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_geo_1", name: "【教学示例】滑坡隐患区" },
      geometry: { type: "Polygon", coordinates: [[[125.345, 43.895], [125.347, 43.895], [125.347, 43.897], [125.345, 43.897], [125.345, 43.895]]] },
    },
  ],
});

const DEMO_STEEP_SLOPE = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_slope_1", name: "【教学示例】>25°陡坡禁建区" },
      geometry: { type: "Polygon", coordinates: [[[125.347, 43.898], [125.349, 43.898], [125.349, 43.900], [125.347, 43.900], [125.347, 43.898]]] },
    },
  ],
});

const DEMO_PROPOSED_SITES = JSON.stringify({
  type: "FeatureCollection",
  features: [
    {
      type: "Feature",
      properties: { id: "demo_site_1", name: "【教学示例】拟建集中安置点" },
      geometry: { type: "Polygon", coordinates: [[[125.338, 43.896], [125.340, 43.896], [125.340, 43.898], [125.338, 43.898], [125.338, 43.896]]] },
    },
  ],
});

interface Props {
  project: Project;
  map: MapLibre;
  workspace: HarnessWorkspaceState;
  active?: boolean;
  initialSubTab?: string;
  launchNonce?: number;
  onOverlay: (value: HarnessOverlay | null) => void;
  onTreeUpdated?: () => void;
}

export function PlanningSolversPane({
  project,
  map,
  workspace,
  active = true,
  initialSubTab,
  launchNonce,
  onOverlay,
  onTreeUpdated,
}: Props) {
  const [subTab, setSubTab] = useState<PlanningSolverTab>(() => normalizePlanningSubTab(initialSubTab) ?? "sunlight_fire");
  const [parcelsState, setParcelsState] = useState<{ projectId: string; items: S4ParcelItem[] }>({
    projectId: project.project,
    items: [],
  });
  const parcels = useMemo(
    () => (parcelsState.projectId === project.project ? parcelsState.items : []),
    [parcelsState, project.project],
  );
  const [pickedRef, setPickedRef] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // ① Sunlight & Fire state
  const [standardDay, setStandardDay] = useState<StandardSolarDay>("dahan");
  const [climateZone, setClimateZone] = useState<"" | ClimateZone>("");
  const [requiredHoursStr, setRequiredHoursStr] = useState("");
  const [fireLaneWidthStr, setFireLaneWidthStr] = useState("4.0");
  const [includeWorkspaceBuildings, setIncludeWorkspaceBuildings] = useState(true);
  const [untaggedContextPolicy, setUntaggedContextPolicy] = useState<UntaggedContextPolicy>("conservative_residential");
  const [isOldCityRenewal, setIsOldCityRenewal] = useState(false);
  const [sunFireResult, setSunFireResult] = useState<SunlightFireResponse | null>(null);

  // ② Three Lines state
  const [projectType, setProjectType] = useState<ThreeLinesProjectType>("urban_construction");
  const [farmlandGeoText, setFarmlandGeoText] = useState("");
  const [ecoGeoText, setEcoGeoText] = useState("");
  const [udbGeoText, setUdbGeoText] = useState("");
  const [threeLinesResult, setThreeLinesResult] = useState<ThreeLinesResponse | null>(null);

  // ③ District Fabric state
  const [populationStr, setPopulationStr] = useState("");
  const [parkingStr, setParkingStr] = useState("");
  const [useViewCorridor, setUseViewCorridor] = useState(false);
  const [vpLon, setVpLon] = useState("");
  const [vpLat, setVpLat] = useState("");
  const [vpEyeH, setVpEyeH] = useState("1.6");
  const [lmLon, setLmLon] = useState("");
  const [lmLat, setLmLat] = useState("");
  const [lmH, setLmH] = useState("45");
  const [corridorWidthStr, setCorridorWidthStr] = useState("30");
  const [fabricResult, setFabricResult] = useState<DistrictFabricResponse | null>(null);

  // ④ Rural & Village state
  const [villageName, setVillageName] = useState("");
  const [villageCategory, setVillageCategory] = useState<VillageCategory>("jiju_tisheng");
  const [homesteadCapStr, setHomesteadCapStr] = useState("160");
  const [maxFloorsStr, setMaxFloorsStr] = useState("3");
  const [maxHeightStr, setMaxHeightStr] = useState("");
  const [occFarmlandStr, setOccFarmlandStr] = useState("");
  const [suppFarmlandStr, setSuppFarmlandStr] = useState("");
  const [occPermFarmlandStr, setOccPermFarmlandStr] = useState("0");
  const [collectiveAreaStr, setCollectiveAreaStr] = useState("");
  const [villageBoundaryText, setVillageBoundaryText] = useState("");
  const [registerTree, setRegisterTree] = useState(false);
  const [homesteads, setHomesteads] = useState<HomesteadDraftRow[]>([
    { id: "hs_1", household_id: "hh_01", footprint_m2: "140", floors: "2", height_m: "7.2", is_new: false },
  ]);
  const [facilities, setFacilities] = useState<Record<string, boolean>>({
    village_clinic: true,
    elderly_daycare: true,
    cultural_square: true,
    sewage_treatment: true,
    waste_sorting_station: true,
    drinking_water_safe: true,
  });
  const [ruralResult, setRuralResult] = useState<RuralVillageResponse | null>(null);
  const [savedPlans, setSavedPlans] = useState<RuralVillageSavedPlan[]>([]);

  // ④-B Rural Land Consolidation & Hazard Avoidance (L6-B) state
  const [reclamationYieldStr, setReclamationYieldStr] = useState("0.80");
  const [ruralPermPopStr, setRuralPermPopStr] = useState("");
  const [elderlyPctStr, setElderlyPctStr] = useState("");
  const [holidayPeakPopStr, setHolidayPeakPopStr] = useState("");
  const [townshipDistKmStr, setTownshipDistKmStr] = useState("");
  const [geohazardBufStr, setGeohazardBufStr] = useState("");
  const [hasPrimarySchool, setHasPrimarySchool] = useState(false);
  const [ruralWaterCapStr, setRuralWaterCapStr] = useState("");
  const [ruralSewageCapStr, setRuralSewageCapStr] = useState("");
  const [ruralParkingCapStr, setRuralParkingCapStr] = useState("");
  const [idleHomesteadsGeoText, setIdleHomesteadsGeoText] = useState("");
  const [existingFarmlandGeoText, setExistingFarmlandGeoText] = useState("");
  const [consolidatedFarmlandGeoText, setConsolidatedFarmlandGeoText] = useState("");
  const [floodGeoText, setFloodGeoText] = useState("");
  const [geohazardGeoText, setGeohazardGeoText] = useState("");
  const [steepSlopeGeoText, setSteepSlopeGeoText] = useState("");
  const [proposedSitesGeoText, setProposedSitesGeoText] = useState("");
  const [ruralConsResult, setRuralConsResult] = useState<RuralConsolidationResponse | null>(null);

  // ⑥ District Capacity, Subdivision & Renewal Pro Forma (L6-B) results lifted across sub-tab switches
  const [capTransferResult, setCapTransferResult] = useState<CapacityTransferResponse | null>(null);
  const [netSubdivResult, setNetSubdivResult] = useState<NetworkSubdivisionResponse | null>(null);
  const [proformaResult, setProformaResult] = useState<RenewalProformaResponse | null>(null);

  // ⑦ Engineering & Spatial Fields (L6-C) results lifted across sub-tab switches
  const [gradingResult, setGradingResult] = useState<VerticalGradingResponse | null>(null);
  const [undergroundResult, setUndergroundResult] = useState<UndergroundSpaceResponse | null>(null);
  const [hydrologyResult, setHydrologyResult] = useState<SpatialHydrologyResponse | null>(null);
  const [windResult, setWindResult] = useState<WindVentilationResponse | null>(null);
  const [municipalResult, setMunicipalResult] = useState<MunicipalCapacityResponse | null>(null);
  const [engineeringOverlaySource, setEngineeringOverlaySource] = useState<EngineeringOverlaySource | null>(null);

  // ⑤ Global Statutory Regulations & Planning Conditions Ledger state
  const [packsState, setPacksState] = useState<GlobalRegulationPacksResponse | null>(null);
  const [selectedPackId, setSelectedPackId] = useState("");
  const [frontRoadWidthStr, setFrontRoadWidthStr] = useState("");
  const [globalEvalResult, setGlobalEvalResult] = useState<GlobalRegulationEvaluateResponse | null>(null);
  const [conditionsState, setConditionsState] = useState<PlanningConditionsStateResponse | null>(null);
  const [condForm, setCondForm] = useState<ConditionsFormState>({ ...EMPTY_CONDITIONS_FORM });
  const [extraConditions, setExtraConditions] = useState<Record<string, unknown>>({});
  const [activeProvenance, setActiveProvenance] = useState<PlanningConditionProvenanceItem[]>([]);
  const [condNote, setCondNote] = useState("");
  const [loadingGlobalMeta, setLoadingGlobalMeta] = useState(false);

  // Concurrency, abort, and stale-project guards
  const activeProjectRef = useRef(project.project);
  activeProjectRef.current = project.project;
  const prevProjectRef = useRef(project.project);
  const actionCtrlRef = useRef<AbortController | null>(null);
  const metaCtrlRef = useRef<AbortController | null>(null);
  const metaSeqRef = useRef(0);
  const tabRefs = useRef<Partial<Record<PlanningSolverTab, HTMLButtonElement | null>>>({});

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

  const supersedeMetaLoads = useCallback(() => {
    metaCtrlRef.current?.abort();
    metaCtrlRef.current = null;
    metaSeqRef.current += 1;
    setLoadingGlobalMeta(false);
  }, []);

  const syncConditionFormFromRecord = useCallback((rec: PlanningConditionsRecord | null | undefined) => {
    if (!rec) {
      setCondForm({ ...EMPTY_CONDITIONS_FORM });
      setExtraConditions({});
      setActiveProvenance([]);
      return;
    }
    setCondForm(conditionsRecordToForm(rec.conditions));
    setExtraConditions(rec.conditions ?? {});
    setActiveProvenance(Array.isArray(rec.provenance) ? rec.provenance : []);
  }, []);

  // Abort any in-flight requests on unmount
  useEffect(() => {
    return () => {
      actionCtrlRef.current?.abort();
      actionCtrlRef.current = null;
      metaCtrlRef.current?.abort();
      metaCtrlRef.current = null;
      metaSeqRef.current += 1;
    };
  }, []);

  // Reset all project-scoped state & abort stale in-flight requests when switching projects
  useEffect(() => {
    activeProjectRef.current = project.project;
    if (prevProjectRef.current === project.project) return;
    prevProjectRef.current = project.project;
    actionCtrlRef.current?.abort();
    actionCtrlRef.current = null;
    metaCtrlRef.current?.abort();
    metaCtrlRef.current = null;
    metaSeqRef.current += 1;
    setParcelsState({ projectId: project.project, items: [] });
    setPickedRef("");
    setBusy("");
    setError("");
    setNotice("");
    setStandardDay("dahan");
    setClimateZone("");
    setRequiredHoursStr("");
    setFireLaneWidthStr("4.0");
    setIncludeWorkspaceBuildings(true);
    setUntaggedContextPolicy("conservative_residential");
    setIsOldCityRenewal(false);
    setSunFireResult(null);
    setProjectType("urban_construction");
    setFarmlandGeoText("");
    setEcoGeoText("");
    setUdbGeoText("");
    setThreeLinesResult(null);
    setPopulationStr("");
    setParkingStr("");
    setUseViewCorridor(false);
    setVpLon("");
    setVpLat("");
    setVpEyeH("1.6");
    setLmLon("");
    setLmLat("");
    setLmH("45");
    setCorridorWidthStr("30");
    setFabricResult(null);
    setVillageName("");
    setVillageCategory("jiju_tisheng");
    setHomesteadCapStr("160");
    setMaxFloorsStr("3");
    setMaxHeightStr("");
    setOccFarmlandStr("");
    setSuppFarmlandStr("");
    setOccPermFarmlandStr("0");
    setCollectiveAreaStr("");
    setVillageBoundaryText("");
    setRegisterTree(false);
    setHomesteads([
      { id: "hs_1", household_id: "hh_01", footprint_m2: "140", floors: "2", height_m: "7.2", is_new: false },
    ]);
    setFacilities({
      village_clinic: true,
      elderly_daycare: true,
      cultural_square: true,
      sewage_treatment: true,
      waste_sorting_station: true,
      drinking_water_safe: true,
    });
    setRuralResult(null);
    setReclamationYieldStr("0.80");
    setRuralPermPopStr("");
    setElderlyPctStr("");
    setHolidayPeakPopStr("");
    setTownshipDistKmStr("");
    setGeohazardBufStr("");
    setHasPrimarySchool(false);
    setRuralWaterCapStr("");
    setRuralSewageCapStr("");
    setRuralParkingCapStr("");
    setIdleHomesteadsGeoText("");
    setExistingFarmlandGeoText("");
    setConsolidatedFarmlandGeoText("");
    setFloodGeoText("");
    setGeohazardGeoText("");
    setSteepSlopeGeoText("");
    setProposedSitesGeoText("");
    setRuralConsResult(null);
    setCapTransferResult(null);
    setNetSubdivResult(null);
    setProformaResult(null);
    setGradingResult(null);
    setUndergroundResult(null);
    setHydrologyResult(null);
    setWindResult(null);
    setMunicipalResult(null);
    setEngineeringOverlaySource(null);
    setSavedPlans([]);
    setPacksState(null);
    setSelectedPackId("");
    setFrontRoadWidthStr("");
    setGlobalEvalResult(null);
    setConditionsState(null);
    setCondForm({ ...EMPTY_CONDITIONS_FORM });
    setExtraConditions({});
    setActiveProvenance([]);
    setCondNote("");
    setLoadingGlobalMeta(false);
  }, [project.project]);

  // Honor external subtab jump (e.g. CommandPalette)
  useEffect(() => {
    const target = normalizePlanningSubTab(initialSubTab);
    if (target) setSubTab(target);
  }, [initialSubTab, launchNonce]);

  const loadRuralPlans = useCallback(
    async (signal?: AbortSignal, reqProjectId = project.project) => {
      try {
        const res = await listRuralVillagePlans(reqProjectId, 30, signal);
        if (!signal?.aborted && activeProjectRef.current === reqProjectId) {
          setSavedPlans(Array.isArray(res?.items) ? res.items : []);
        }
      } catch (e) {
        if (activeProjectRef.current !== reqProjectId) return;
        if (isIgnorableFetchError(e, signal)) {
          if (!signal?.aborted && !isAbortError(e)) {
            setSavedPlans([]);
          }
          return;
        }
        setError(formatFetchErrorMessage(e, "读取村庄规划历史记录失败"));
      }
    },
    [project.project],
  );

  // Load real project parcels + persisted rural plans only when this pane is active
  useEffect(() => {
    if (!active) return;
    const reqProjectId = project.project;
    const ctrl = new AbortController();
    void (async () => {
      const [parcelsOutcome, ruralOutcome] = await Promise.allSettled([
        listS4Parcels(reqProjectId, ctrl.signal),
        listRuralVillagePlans(reqProjectId, 30, ctrl.signal),
      ]);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      const loadErrors: string[] = [];
      if (parcelsOutcome.status === "fulfilled") {
        setParcelsState({
          projectId: reqProjectId,
          items: Array.isArray(parcelsOutcome.value?.parcels) ? parcelsOutcome.value.parcels : [],
        });
      } else if (isIgnorableFetchError(parcelsOutcome.reason, ctrl.signal)) {
        if (!isAbortError(parcelsOutcome.reason)) {
          setParcelsState({ projectId: reqProjectId, items: [] });
        }
      } else {
        loadErrors.push(formatFetchErrorMessage(parcelsOutcome.reason, "读取工程地块列表失败"));
      }
      if (ruralOutcome.status === "fulfilled") {
        setSavedPlans(Array.isArray(ruralOutcome.value?.items) ? ruralOutcome.value.items : []);
      } else if (isIgnorableFetchError(ruralOutcome.reason, ctrl.signal)) {
        if (!isAbortError(ruralOutcome.reason)) {
          setSavedPlans([]);
        }
      } else {
        loadErrors.push(formatFetchErrorMessage(ruralOutcome.reason, "读取村庄规划历史记录失败"));
      }
      if (loadErrors.length > 0) {
        setError(loadErrors.join("；"));
      }
    })();
    return () => ctrl.abort();
  }, [active, project.project]);

  // Refresh planning conditions state ONLY (without re-fetching packs or clobbering selectedPackId)
  const refreshConditionsState = useCallback(
    async (signal: AbortSignal, reqProjectId: string, syncForm = false) => {
      const data = await fetchPlanningConditionsState(reqProjectId, signal);
      if (signal.aborted || activeProjectRef.current !== reqProjectId) return null;
      setConditionsState(data);
      if (syncForm) {
        syncConditionFormFromRecord(data.locked ?? data.latest_draft);
      }
      return data;
    },
    [syncConditionFormFromRecord],
  );

  const loadGlobalStatutoryMeta = useCallback(
    async (syncForm = true) => {
      metaCtrlRef.current?.abort();
      const ctrl = new AbortController();
      metaCtrlRef.current = ctrl;
      const seq = ++metaSeqRef.current;
      const reqProjectId = project.project;
      setLoadingGlobalMeta(true);
      try {
        const [packsRes, condRes] = await Promise.allSettled([
          fetchGlobalRegulationPacks(reqProjectId, ctrl.signal),
          fetchPlanningConditionsState(reqProjectId, ctrl.signal),
        ]);
        if (ctrl.signal.aborted || metaSeqRef.current !== seq || activeProjectRef.current !== reqProjectId) {
          return;
        }
        const loadErrors: string[] = [];
        if (packsRes.status === "fulfilled" && packsRes.value) {
          const data = packsRes.value;
          setPacksState(data);
          if (syncForm) {
            setSelectedPackId(
              data.active_pack_id || data.recommended_pack_id || data.packs?.[0]?.pack_id || "",
            );
          }
        } else if (packsRes.status === "rejected" && !isAbortError(packsRes.reason)) {
          loadErrors.push(
            packsRes.reason instanceof Error ? packsRes.reason.message : "加载全球法规规则包失败",
          );
        }
        if (condRes.status === "fulfilled" && condRes.value) {
          setConditionsState(condRes.value);
          if (syncForm) {
            syncConditionFormFromRecord(condRes.value.locked ?? condRes.value.latest_draft);
          }
        } else if (condRes.status === "rejected" && !isAbortError(condRes.reason)) {
          loadErrors.push(
            condRes.reason instanceof Error ? condRes.reason.message : "加载规划条件台账失败",
          );
        }
        if (loadErrors.length > 0) {
          setError(loadErrors.join("；"));
        }
      } finally {
        if (metaCtrlRef.current === ctrl) {
          metaCtrlRef.current = null;
        }
        if (!ctrl.signal.aborted && metaSeqRef.current === seq && activeProjectRef.current === reqProjectId) {
          setLoadingGlobalMeta(false);
        }
      }
    },
    [project.project, syncConditionFormFromRecord],
  );

  // Lazy-load Global Regulation Packs & Planning Conditions strictly when active && subTab === "global_regulations"
  useEffect(() => {
    if (!active || subTab !== "global_regulations") return;
    void loadGlobalStatutoryMeta(true);
    return () => {
      supersedeMetaLoads();
    };
  }, [active, subTab, loadGlobalStatutoryMeta, supersedeMetaLoads]);

  const workspaceBuildings = useMemo(() => extractBuildingsFromWorkspace(workspace), [workspace]);
  const planningParcels = useMemo(() => extractParcelsForPlanning(parcels, workspace), [parcels, workspace]);

  const activeOverlayFc = useMemo(() => {
    if (subTab === "sunlight_fire") return extractSunlightFireOverlay(sunFireResult);
    if (subTab === "three_lines") return extractThreeLinesOverlay(threeLinesResult);
    if (subTab === "district_fabric") return extractDistrictFabricOverlay(fabricResult);
    if (subTab === "rural_village") {
      return mergeOverlayCollections([
        extractRuralVillageOverlay(ruralResult),
        extractRuralConsolidationOverlay(ruralConsResult),
      ]);
    }
    if (subTab === "district_renewal") {
      return extractDistrictRenewalOverlay(capTransferResult, netSubdivResult);
    }
    if (subTab === "engineering_fields") {
      if (engineeringOverlaySource === "grading") {
        return extractEngineeringFieldsOverlay(gradingResult?.overlay_geojson, "grading");
      }
      if (engineeringOverlaySource === "underground") {
        return extractEngineeringFieldsOverlay(undergroundResult?.overlay_geojson, "underground");
      }
      if (engineeringOverlaySource === "hydrology") {
        return extractEngineeringFieldsOverlay(hydrologyResult?.overlay_geojson, "hydrology");
      }
      if (engineeringOverlaySource === "wind") {
        return extractEngineeringFieldsOverlay(windResult?.overlay_geojson, "wind");
      }
      if (engineeringOverlaySource === "municipal") {
        return extractEngineeringFieldsOverlay(municipalResult?.overlay_geojson, "municipal");
      }
      return null;
    }
    return extractGlobalRegulationsOverlay(globalEvalResult);
  }, [
    subTab,
    sunFireResult,
    threeLinesResult,
    fabricResult,
    ruralResult,
    ruralConsResult,
    globalEvalResult,
    capTransferResult,
    netSubdivResult,
    engineeringOverlaySource,
    gradingResult,
    undergroundResult,
    hydrologyResult,
    windResult,
    municipalResult,
  ]);

  useEffect(() => {
    if (!active) return;
    if (!activeOverlayFc) {
      onOverlay(null);
      return;
    }
    onOverlay({
      data: activeOverlayFc,
      selected: pickedRef,
      pick: (ref) => setPickedRef(ref),
    });
  }, [active, activeOverlayFc, pickedRef, onOverlay]);

  const handleLocateOverlay = () => {
    if (!activeOverlayFc || !locateOverlay(map, activeOverlayFc.features, "", 420)) {
      setError("当前结果暂无可定位的矢量几何。");
    }
  };

  // ① Run Sunlight & Fire
  const handleRunSunlightFire = async () => {
    const flight = beginAction("正在计算日照阴影与消防间距");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const reqHours = parseOptionalNumber(requiredHoursStr);
      const laneW = parseOptionalNumber(fireLaneWidthStr);
      const res = await solveSunlightAndFire(
        {
          project_id: reqProjectId,
          ...(workspaceBuildings.length > 0 ? { buildings: workspaceBuildings } : {}),
          ...(workspace.latestMassing?.parcel_geometry
            ? { parcel_boundary: workspace.latestMassing.parcel_geometry }
            : planningParcels[0]?.geometry
            ? { parcel_boundary: planningParcels[0].geometry }
            : {}),
          include_workspace_buildings: includeWorkspaceBuildings,
          standard_day: standardDay,
          climate_zone: climateZone || null,
          required_hours: reqHours ?? null,
          step_minutes: 15,
          fire_lane_width_m: laneW ?? null,
          untagged_context_policy: untaggedContextPolicy,
          is_old_city_renewal: isOldCityRenewal,
          check_offsite_impact: true,
          check_fire_rescue_pad: true,
          persist: true,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setSunFireResult(res);
      setPickedRef("");
      setNotice(`日照与消防校核完成（CRS ${res.analysis_crs || "自动"}）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "日照与消防校核失败");
    } finally {
      finishAction(ctrl);
    }
  };

  const handleOverrideContextBuilding = async (buildingId: string, sensitivity: BuildingSensitivity) => {
    const flight = beginAction(`正在保存客体建筑 ${buildingId} 用途标注`);
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const res = await saveContextBuildingOverrides(
        {
          project_id: reqProjectId,
          overrides: [{ building_id: buildingId, sensitivity }],
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setSunFireResult((prev) => {
        if (!prev?.offsite_sunlight) return prev;
        return {
          ...prev,
          offsite_sunlight: {
            ...prev.offsite_sunlight,
            buildings: prev.offsite_sunlight.buildings.map((b) =>
              b.building_id === buildingId ? { ...b, sensitivity, use_verified: true } : b,
            ),
          },
        };
      });
      const updatedList = res?.context_overrides ?? res?.overrides;
      if (Array.isArray(updatedList)) {
        setConditionsState((prev) => (prev ? { ...prev, context_overrides: updatedList } : prev));
      }
      setNotice(`已标注 ${buildingId} 为「${BUILDING_SENSITIVITY_LABELS[sensitivity]}」（仅写入提案台账，未修改现状库），可重新校核日照。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "保存客体建筑用途标注失败");
    } finally {
      finishAction(ctrl);
    }
  };

  // ② Run Three Lines
  const handleRunThreeLines = async () => {
    const farm = parseOptionalGeoJson(farmlandGeoText);
    const eco = parseOptionalGeoJson(ecoGeoText);
    const udb = parseOptionalGeoJson(udbGeoText);
    const parseErr = farm.error || eco.error || udb.error;
    if (parseErr) {
      setError(parseErr);
      setNotice("");
      return;
    }
    const flight = beginAction("正在校核三区三线与用地兼容性");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const redlineLayers: Record<string, Record<string, unknown>> = {};
      if (farm.value) redlineLayers.permanent_farmland = farm.value;
      if (eco.value) redlineLayers.ecological_redline = eco.value;
      if (udb.value) redlineLayers.urban_development_boundary = udb.value;

      const res = await solveThreeLines(
        {
          project_id: reqProjectId,
          ...(planningParcels.length > 0
            ? {
                parcels: planningParcels.map((p) => ({
                  parcel_id: p.parcel_id,
                  parcel_ref: p.parcel_ref,
                  name: p.name,
                  geometry: p.geometry,
                  ...(p.landuse_code ? { landuse_code: p.landuse_code } : {}),
                })),
              }
            : {}),
          project_type: projectType,
          ...(Object.keys(redlineLayers).length > 0 ? { redline_layers: redlineLayers } : {}),
          include_workspace_context: true,
          persist: true,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setThreeLinesResult(res);
      setPickedRef("");
      setNotice(`三区三线校核完成（共校核 ${res.parcel_count} 个地块）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "三区三线合规校验失败");
    } finally {
      finishAction(ctrl);
    }
  };

  // ③ Run District Fabric
  const handleRunDistrictFabric = async () => {
    const pop = parseOptionalNumber(populationStr);
    const park = parseOptionalNumber(parkingStr);
    let viewCorridor: {
      viewpoint: [number, number, number];
      landmark: [number, number, number];
      corridor_width_m?: number;
    } | null = null;
    if (useViewCorridor) {
      const vLon = parseOptionalNumber(vpLon);
      const vLat = parseOptionalNumber(vpLat);
      const vEye = parseOptionalNumber(vpEyeH) ?? 1.6;
      const lLon = parseOptionalNumber(lmLon);
      const lLat = parseOptionalNumber(lmLat);
      const lH = parseOptionalNumber(lmH);
      const cW = parseOptionalNumber(corridorWidthStr) ?? 30;
      if (vLon == null || vLat == null || lLon == null || lLat == null || lH == null) {
        setError("启用 3D 视廊校核时，请完整填写视点与地标经纬度及地标标高。");
        setNotice("");
        return;
      }
      viewCorridor = {
        viewpoint: [vLon, vLat, vEye],
        landmark: [lLon, lLat, lH],
        corridor_width_m: cW,
      };
    }

    const flight = beginAction("正在计算多地块肌理与公服容量");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const res = await solveDistrictFabric(
        {
          project_id: reqProjectId,
          ...(planningParcels.length > 0 ? { parcels: planningParcels } : {}),
          ...(workspaceBuildings.length > 0 ? { buildings: workspaceBuildings } : {}),
          view_corridor: viewCorridor,
          population: pop ?? null,
          proposed_parking_spaces: park != null ? Math.round(park) : null,
          include_workspace_context: true,
          persist: true,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setFabricResult(res);
      setPickedRef("");
      setNotice(`片区多地块评估完成（${res.summary?.parcel_count ?? 0} 个地块）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "多地块肌理与容量评估失败");
    } finally {
      finishAction(ctrl);
    }
  };

  // ④ Run Rural & Village Plan
  const handleRunRuralVillage = async () => {
    const vb = parseOptionalGeoJson(villageBoundaryText);
    if (vb.error) {
      setError(vb.error);
      setNotice("");
      return;
    }
    const flight = beginAction("正在校核并保存村庄规划方案");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    const trimmedName = villageName.trim() || `${reqProjectId}_村庄规划`;
    try {
      const cap = parseOptionalNumber(homesteadCapStr) ?? 160;
      const mFloors = parseOptionalNumber(maxFloorsStr) ?? 3;
      const mHeight = parseOptionalNumber(maxHeightStr);
      const occFarm = parseOptionalNumber(occFarmlandStr);
      const suppFarm = parseOptionalNumber(suppFarmlandStr);
      const occPerm = parseOptionalNumber(occPermFarmlandStr) ?? 0;
      const collArea = parseOptionalNumber(collectiveAreaStr);

      const cleanHomesteads: RuralHomesteadInput[] = homesteads.map((h, idx) => ({
        homestead_id: h.id || `hs_${idx + 1}`,
        household_id: h.household_id.trim() || `hh_${idx + 1}`,
        footprint_m2: parseOptionalNumber(h.footprint_m2) ?? 0,
        floors: Math.max(1, Math.round(parseOptionalNumber(h.floors) ?? 1)),
        height_m: parseOptionalNumber(h.height_m) ?? 0,
        is_new: h.is_new,
      }));

      const res = await solveRuralVillagePlan(
        {
          project_id: reqProjectId,
          village_name: trimmedName,
          village_category: villageCategory,
          village_boundary: vb.value,
          homesteads: cleanHomesteads,
          homestead_cap_m2: cap,
          max_floors: Math.max(1, Math.round(mFloors)),
          max_height_m: mHeight ?? null,
          occupied_farmland_m2: occFarm ?? null,
          supplemented_farmland_m2: suppFarm ?? null,
          occupied_permanent_farmland_m2: occPerm,
          collective_commercial_area_m2: collArea ?? null,
          facilities_checklist: facilities,
          boundary_revision: project.boundaryRevision ?? null,
          project_version: project.version ?? null,
          persist: true,
          register_tree: registerTree,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setRuralResult(res);
      setPickedRef("");
      setNotice(`村庄规划校核完成${res.plan_id ? `（已持久化 ${res.plan_id}）` : ""}。`);
      await loadRuralPlans(ctrl.signal, reqProjectId);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      if (registerTree && res.tree_node_id) {
        onTreeUpdated?.();
      }
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "乡村与村庄规划校核失败");
    } finally {
      finishAction(ctrl);
    }
  };

  const handleRefreshRuralPlans = async () => {
    const flight = beginAction("正在刷新村庄规划列表");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      await loadRuralPlans(ctrl.signal, reqProjectId);
    } finally {
      finishAction(ctrl);
    }
  };

  // ④-B Run L6-B Comprehensive Rural Land Consolidation & Natural Hazard Avoidance
  const handleRunRuralConsolidation = async () => {
    const flood = parseOptionalGeoJson(floodGeoText);
    const geo = parseOptionalGeoJson(geohazardGeoText);
    const slope = parseOptionalGeoJson(steepSlopeGeoText);
    const proposed = parseOptionalGeoJsonList(proposedSitesGeoText);
    const idleHs = parseOptionalGeoJsonList(idleHomesteadsGeoText);
    const existFarm = parseOptionalGeoJsonList(existingFarmlandGeoText);
    const consFarm = parseOptionalGeoJsonList(consolidatedFarmlandGeoText);
    const parseErr =
      flood.error ||
      geo.error ||
      slope.error ||
      proposed.error ||
      idleHs.error ||
      existFarm.error ||
      consFarm.error;
    if (parseErr) {
      setError(parseErr);
      setNotice("");
      return;
    }

    const flight = beginAction("正在运行乡村全域整治与地质灾害避让校核");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const yieldRatio = parseOptionalNumber(reclamationYieldStr);
      const permPop = parseOptionalNumber(ruralPermPopStr);
      const elderlyPct = parseOptionalNumber(elderlyPctStr);
      const holidayPop = parseOptionalNumber(holidayPeakPopStr);
      const townshipKm = parseOptionalNumber(townshipDistKmStr);
      const geoBuf = parseOptionalNumber(geohazardBufStr);
      const waterCap = parseOptionalNumber(ruralWaterCapStr);
      const sewageCap = parseOptionalNumber(ruralSewageCapStr);
      const parkingCap = parseOptionalNumber(ruralParkingCapStr);

      const providedFacilities: Record<string, boolean | number> = {
        ...facilities,
        primary_school: hasPrimarySchool,
      };
      if (waterCap != null) providedFacilities.water_capacity_m3_day = waterCap;
      if (sewageCap != null) providedFacilities.sewage_capacity_m3_day = sewageCap;
      if (parkingCap != null) providedFacilities.parking_spaces = Math.max(0, Math.round(parkingCap));

      const res = await solveRuralConsolidation(
        {
          project_id: reqProjectId,
          ...(villageName.trim() ? { village_name: villageName.trim() } : {}),
          ...(existFarm.value ? { existing_farmland_patches: existFarm.value } : {}),
          ...(consFarm.value ? { consolidated_farmland_patches: consFarm.value } : {}),
          ...(idleHs.value ? { idle_homesteads: idleHs.value } : {}),
          ...(yieldRatio != null ? { reclamation_yield_ratio: yieldRatio } : {}),
          ...(permPop != null && permPop > 0 ? { permanent_population: Math.round(permPop) } : {}),
          ...(elderlyPct != null ? { elderly_65_plus_pct: elderlyPct } : {}),
          ...(holidayPop != null ? { holiday_peak_population: Math.round(holidayPop) } : {}),
          ...(townshipKm != null ? { distance_to_township_km: townshipKm } : {}),
          ...(geoBuf != null ? { geohazard_buffer_m: geoBuf } : {}),
          ...(flood.value ? { flood_inundation_zones: flood.value } : {}),
          ...(geo.value ? { geohazard_zones: geo.value } : {}),
          ...(slope.value ? { steep_slope_gt25_zones: slope.value } : {}),
          ...(proposed.value ? { proposed_sites: proposed.value } : {}),
          provided_facilities: providedFacilities,
          persist: true,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setRuralConsResult(res);
      setPickedRef("");
      const overall = res.overall_status ?? res.status;
      setNotice(`乡村全域整治与地灾避让校核完成（综合判定：${solverStatusLabel(overall)}）。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "乡村全域整治与地灾避让校核失败");
    } finally {
      finishAction(ctrl);
    }
  };

  // ⑤ Global Statutory Regulations & Planning Conditions Ledger handlers
  const handleSaveRegulationProfile = async () => {
    if (!selectedPackId) {
      setError("请先选择一个全球规划法系规则包。");
      return;
    }
    const flight = beginAction("正在保存工程规划法系配置");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    supersedeMetaLoads();
    try {
      await saveGlobalRegulationProfile(
        {
          project_id: reqProjectId,
          pack_id: selectedPackId,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setPacksState((prev) => (prev ? { ...prev, active_pack_id: selectedPackId } : prev));
      const matched = packsState?.packs?.find((p) => p.pack_id === selectedPackId);
      setNotice(`已保存当前工程适用规则包：${matched?.title_zh || selectedPackId}。`);
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "保存规则包配置失败");
    } finally {
      finishAction(ctrl);
    }
  };

  const handleEvaluateGlobalRegulations = async () => {
    const flight = beginAction("正在运行全球法规 9 大几何算子校核");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    try {
      const roadW = parseOptionalNumber(frontRoadWidthStr);
      const res = await evaluateGlobalRegulations(
        {
          project_id: reqProjectId,
          ...(selectedPackId ? { pack_id: selectedPackId } : {}),
          ...(workspaceBuildings.length > 0 ? { buildings: workspaceBuildings } : {}),
          ...(workspace.latestMassing?.parcel_geometry
            ? { parcel_boundary: workspace.latestMassing.parcel_geometry }
            : planningParcels[0]?.geometry
            ? { parcel_boundary: planningParcels[0].geometry }
            : {}),
          ...(roadW != null ? { front_road_width_m: roadW } : {}),
          persist: true,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setGlobalEvalResult(res);
      setPickedRef("");
      const counts = summarizeGlobalRegulations(res);
      setNotice(
        `全球法规校核完成（通过 ${counts.ok} · 阻断 ${counts.blocked} · 数据不足 ${counts.insufficient_data}）。`,
      );
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "全球法规 9 大几何算子校核失败");
    } finally {
      finishAction(ctrl);
    }
  };

  const handleExtractConditionsDraft = async () => {
    const flight = beginAction("正在从工程资料库本地抽取规划条件草案");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    supersedeMetaLoads();
    try {
      const res = await extractPlanningConditionsDraft(
        {
          project_id: reqProjectId,
          save_draft: true,
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      const hasExtracted =
        res.status === "ok" ||
        (typeof res.matched_field_count === "number" && res.matched_field_count > 0) ||
        (Array.isArray(res.provenance) && res.provenance.length > 0);
      if (hasExtracted) {
        setCondForm(conditionsRecordToForm(res.conditions));
        setExtraConditions(res.conditions ?? {});
        setActiveProvenance(Array.isArray(res.provenance) ? res.provenance : []);
      }
      await refreshConditionsState(ctrl.signal, reqProjectId, false);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      if (hasExtracted) {
        setNotice(
          `本地零外发抽取完成（识别 ${res.matched_field_count ?? res.provenance?.length ?? 0} 项条件，外发字节 ${res.outbound_bytes ?? 0} B），请人工核对后点击「确认锁定生效」。`,
        );
      } else {
        setNotice("工程资料库暂未检出可解析的《规划条件》条款，已保留当前表单内容，可在下方手工录入并人工锁定。");
      }
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "本地抽取规划条件草案失败");
    } finally {
      finishAction(ctrl);
    }
  };

  const handleLockPlanningConditions = async () => {
    const built = buildPlanningConditionsPayload(condForm, extraConditions);
    if (built.error || !built.conditions) {
      setError(built.error ?? "规划条件参数无效。");
      setNotice("");
      return;
    }

    const flight = beginAction("正在人工审定并锁定规划条件");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    supersedeMetaLoads();
    try {
      await lockPlanningConditions(
        {
          project_id: reqProjectId,
          conditions: built.conditions,
          provenance: activeProvenance,
          ...(condNote.trim() ? { note: condNote.trim() } : {}),
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      await refreshConditionsState(ctrl.signal, reqProjectId, true);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setNotice("规划条件已人工审定锁定生效；所有求解器与规则引擎将强制遵循锁定上限。");
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "锁定规划条件失败");
    } finally {
      finishAction(ctrl);
    }
  };

  const handleUnlockPlanningConditions = async () => {
    const flight = beginAction("正在解除规划条件锁定");
    if (!flight) return;
    const { ctrl, reqProjectId } = flight;
    supersedeMetaLoads();
    try {
      await unlockPlanningConditions(
        {
          project_id: reqProjectId,
          ...(condNote.trim() ? { note: condNote.trim() } : {}),
        },
        ctrl.signal,
      );
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      await refreshConditionsState(ctrl.signal, reqProjectId, false);
      if (ctrl.signal.aborted || activeProjectRef.current !== reqProjectId) return;
      setNotice("已解除规划条件锁定（审计记录已留存）。");
    } catch (e) {
      if (ctrl.signal.aborted || isAbortError(e) || activeProjectRef.current !== reqProjectId) return;
      setError(e instanceof Error ? e.message : "解除规划条件锁定失败");
    } finally {
      finishAction(ctrl);
    }
  };

  const handleTabKeyDown = (e: KeyboardEvent<HTMLButtonElement>, currentIdx: number) => {
    const count = PLANNING_SOLVER_TABS.length;
    let nextIdx = -1;
    if (e.key === "ArrowRight") nextIdx = (currentIdx + 1) % count;
    else if (e.key === "ArrowLeft") nextIdx = (currentIdx - 1 + count) % count;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = count - 1;
    if (nextIdx < 0) return;
    e.preventDefault();
    const [nextId] = PLANNING_SOLVER_TABS[nextIdx];
    setError("");
    setNotice("");
    setSubTab(nextId);
    tabRefs.current[nextId]?.focus();
  };

  const selectedPack = useMemo(
    () => packsState?.packs?.find((p) => p.pack_id === selectedPackId) ?? null,
    [packsState, selectedPackId],
  );
  const recommendedPack = useMemo(
    () => packsState?.packs?.find((p) => p.pack_id === packsState.recommended_pack_id) ?? null,
    [packsState],
  );
  const lockBadge = useMemo(
    () => formatConditionsLockBadge(conditionsState?.locked, conditionsState?.latest_draft),
    [conditionsState],
  );
  const globalSummary = useMemo(
    () => summarizeGlobalRegulations(globalEvalResult),
    [globalEvalResult],
  );

  const addHomesteadRow = () => {
    const nextIdx = homesteads.length + 1;
    setHomesteads((prev) => [
      ...prev,
      {
        id: `hs_${nextIdx}`,
        household_id: `hh_${String(nextIdx).padStart(2, "0")}`,
        footprint_m2: "130",
        floors: "2",
        height_m: "7.2",
        is_new: true,
      },
    ]);
  };

  const threeLineItems = useMemo(() => {
    if (!threeLinesResult) return [];
    return [
      describeThreeLinesCheck(threeLinesResult.checks?.permanent_farmland, "永久基本农田"),
      describeThreeLinesCheck(threeLinesResult.checks?.ecological_redline, "生态保护红线"),
      describeThreeLinesCheck(threeLinesResult.checks?.urban_development_boundary, "城镇开发边界"),
    ];
  }, [threeLinesResult]);

  return (
    <div className="space-y-3" data-testid="planning-solvers-pane">
      {/* Real project data context bar */}
      <div className={insetCard}>
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <span className="text-[11.5px] font-semibold text-[var(--label-primary,#1d1d1f)]">
            法定规划专业求解器 · 现状库只读
          </span>
          <span className="apple-badge-neutral tabular-nums">
            工程地块 {parcels.length} · 体块 {workspaceBuildings.length}
          </span>
        </div>
        <p className={hint}>
          自动读取当前工程实测地块/体块参与几何运算；缺失图层或未填人口时诚实标为「数据不足」，绝不补 0 或伪造坐标。
        </p>
      </div>

      <div
        role="tablist"
        aria-label="专业求解器模块"
        className="flex flex-wrap gap-0.5 rounded-[9px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-secondary,#efeff4)] p-0.5"
      >
        {PLANNING_SOLVER_TABS.map(([id, title], idx) => {
          const isSelected = subTab === id;
          return (
            <button
              ref={(el) => {
                tabRefs.current[id] = el;
              }}
              type="button"
              role="tab"
              key={id}
              id={`solver-tab-${id}`}
              data-testid={`solver-tab-${id.replace(/_/g, "-")}`}
              aria-selected={isSelected}
              aria-controls={`solver-panel-${id}`}
              tabIndex={isSelected ? 0 : -1}
              className="min-w-[78px] flex-1 whitespace-nowrap rounded-[7px] px-2 py-1.5 text-[11px] font-medium text-[var(--label-secondary,#6e6e73)] transition-colors duration-150 aria-selected:bg-[var(--surface-paper,#ffffff)] aria-selected:text-[var(--accent,#0071e3)] aria-selected:shadow-2xs focus-visible:outline-2 focus-visible:outline-offset-[-1px] focus-visible:outline-[var(--accent,#0071e3)]"
              onKeyDown={(e) => handleTabKeyDown(e, idx)}
              onClick={() => {
                setError("");
                setNotice("");
                setSubTab(id);
              }}
            >
              {title}
            </button>
          );
        })}
      </div>

      {busy && <p className="text-xs font-medium text-[var(--accent,#0071e3)]" role="status">{busy}…</p>}
      {notice && !error && <p className="rounded-[var(--radius-control,7px)] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2.5 py-1.5 text-[11px] font-medium text-[var(--status-ok,#248a3d)]" role="status">{notice}</p>}
      {error && <p className="rounded-[var(--radius-control,7px)] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2.5 py-1.5 text-[11px] text-[var(--status-err,#d70015)]" role="alert">{error}</p>}

      {/* ① Sunlight & Fire */}
      {subTab === "sunlight_fire" && (
        <div
          role="tabpanel"
          id="solver-panel-sunlight_fire"
          aria-labelledby="solver-tab-sunlight_fire"
          className="space-y-2.5"
          data-testid="solver-panel-sunlight-fire"
        >
          <div className={card}>
            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className={hint}>日照标准日（全球南北半球）</span>
                <select
                  aria-label="日照节气标准"
                  className={input}
                  value={standardDay}
                  onChange={(e) => setStandardDay(e.currentTarget.value as StandardSolarDay)}
                >
                  {GLOBAL_SOLAR_DAY_OPTIONS.map(([dayId, dayLabel]) => (
                    <option key={dayId} value={dayId}>{dayLabel}</option>
                  ))}
                </select>
              </label>
              <label className="space-y-1">
                <span className={hint}>建筑气候分区（可选）</span>
                <select
                  aria-label="建筑气候分区"
                  className={input}
                  value={climateZone}
                  onChange={(e) => setClimateZone(e.currentTarget.value as "" | ClimateZone)}
                >
                  <option value="">自动（默认标准）</option>
                  {(["I", "II", "III", "IV", "V", "VI", "VII"] as ClimateZone[]).map((z) => (
                    <option key={z} value={z}>气候区 {z}</option>
                  ))}
                </select>
              </label>
              <label className="space-y-1">
                <span className={hint}>日照时长要求（小时，留空按国标）</span>
                <input
                  type="number"
                  step={0.5}
                  min={0.5}
                  max={8}
                  aria-label="最低日照时数"
                  placeholder={
                    standardDay === "dahan"
                      ? "默认 2.0"
                      : standardDay === "dongzhi"
                      ? "默认 1.0"
                      : "按规则包（如 2.0）"
                  }
                  className={input}
                  value={requiredHoursStr}
                  onChange={(e) => setRequiredHoursStr(e.currentTarget.value)}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>消防车道宽度（米，GB 50016）</span>
                <input
                  type="number"
                  step={0.5}
                  min={1}
                  max={20}
                  aria-label="消防车道宽度"
                  className={input}
                  value={fireLaneWidthStr}
                  onChange={(e) => setFireLaneWidthStr(e.currentTarget.value)}
                />
              </label>
            </div>
            <div className="space-y-1.5 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
              <div className="flex flex-wrap items-center justify-between gap-1.5">
                <span className={hint}>未标注周边建筑用途策略</span>
                <div
                  role="group"
                  aria-label="未标注周边建筑用途策略"
                  className="inline-flex gap-0.5 rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-secondary,#efeff4)] p-0.5"
                >
                  {([
                    ["conservative_residential", "保守底线"],
                    ["require_verified_use", "强制核实"],
                  ] as Array<[UntaggedContextPolicy, string]>).map(([pol, lbl]) => (
                    <button
                      key={pol}
                      type="button"
                      aria-pressed={untaggedContextPolicy === pol}
                      className="rounded-[5px] px-2 py-0.5 text-[10.5px] font-medium text-[var(--label-secondary,#6e6e73)] transition-colors aria-pressed:bg-[var(--surface-paper,#ffffff)] aria-pressed:text-[var(--accent,#0071e3)] aria-pressed:shadow-2xs focus-visible:outline-2 focus-visible:outline-[var(--accent,#0071e3)]"
                      onClick={() => setUntaggedContextPolicy(pol)}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
              </div>
              <label className="flex items-center gap-2 text-[11px] text-[var(--label-primary,#1d1d1f)]">
                <input
                  type="checkbox"
                  aria-label="旧区改建折减 (大寒1h)"
                  className="size-3.5 accent-[var(--accent,#0071e3)]"
                  checked={isOldCityRenewal}
                  onChange={(e) => setIsOldCityRenewal(e.currentTarget.checked)}
                />
                旧区改建折减 (大寒1h · GB 50180)
              </label>
              <label className="flex items-center gap-2 text-[11px] text-[var(--label-primary,#1d1d1f)]">
                <input
                  type="checkbox"
                  aria-label="包含现状周边建筑"
                  className="size-3.5 accent-[var(--accent,#0071e3)]"
                  checked={includeWorkspaceBuildings}
                  onChange={(e) => setIncludeWorkspaceBuildings(e.currentTarget.checked)}
                />
                纳入工程库现状周边建筑参与日照遮挡与消防间距计算
              </label>
            </div>
            <div className={row}>
              <button
                type="button"
                aria-label="运行日照与消防校核"
                className={primary + " flex-1"}
                disabled={!!busy}
                onClick={() => void handleRunSunlightFire()}
              >
                运行日照与消防校核
              </button>
              {activeOverlayFc && (
                <button type="button" className={button} aria-label="定位阴影与消防冲突" onClick={handleLocateOverlay}>
                  <Crosshair size={13} aria-hidden="true" /> 定位图斑
                </button>
              )}
            </div>
          </div>

          {sunFireResult && (
            <div className="space-y-2.5" data-testid="sunlight-fire-result">
              <div className={card}>
                <div className="flex items-center justify-between gap-2">
                  <b className="text-xs">日照与消防综合判定</b>
                  <StatusPill status={sunFireResult.status} />
                </div>
                <dl className="grid grid-cols-2 gap-1.5 tabular-nums">
                  <div className={statTile}>
                    <dt className={hint}>场地纬度 / 正午高度角</dt>
                    <dd className="font-semibold">
                      {formatL4Metric(sunFireResult.site_latitude_deg, "°", 2)} / {formatL4Metric(sunFireResult.noon_solar_altitude_deg, "°", 1)}
                    </dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>正午影长系数 / CRS</dt>
                    <dd className="font-semibold">
                      {formatL4Metric(sunFireResult.noon_shadow_factor, "H", 2)} · {sunFireResult.analysis_crs || "—"}
                    </dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>最小有效日照时长</dt>
                    <dd className="font-semibold">
                      {formatL4Metric(sunFireResult.sunlight?.min_sunshine_hours, " h", 2)}（要求 {formatL4Metric(sunFireResult.required_hours, " h", 1)}）
                    </dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>消防间距违规 / 车道净宽</dt>
                    <dd className="font-semibold">
                      {formatHonestCount(
                        sunFireResult.fire_separation?.violation_count,
                        " 处",
                        sunFireResult.fire_separation?.status,
                      )}{" "}
                      / {formatL4Metric(sunFireResult.fire_lane?.min_perimeter_clearance_m, " m", 1)}
                    </dd>
                  </div>
                </dl>
                <p className={hint}>
                  消防回车场要求：{formatL4Metric(sunFireResult.fire_lane?.turning_pad_required_m, "m", 0)} × {formatL4Metric(sunFireResult.fire_lane?.turning_pad_required_m, "m", 0)} · 状态：{solverStatusLabel(sunFireResult.fire_lane?.status)}
                  {sunFireResult.hemisphere ? ` · 半球：${sunFireResult.hemisphere}` : ""}
                  {sunFireResult.old_city_relaxation_applied ? " · 已适用旧区改建折减" : ""}
                </p>
                {sunFireResult.locked_conditions_meta?.locked_active && (
                  <p className="flex items-center gap-1 rounded-[7px] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2 py-1 text-[10.5px] font-medium text-[var(--status-ok,#248a3d)]">
                    <Lock size={11} aria-hidden="true" className="shrink-0" />
                    已强制执行锁定规划条件 v{sunFireResult.locked_conditions_meta.locked_revision ?? "—"}
                    {sunFireResult.locked_conditions_meta.clamped_fields?.length > 0
                      ? `（钳制字段：${sunFireResult.locked_conditions_meta.clamped_fields.join("、")}）`
                      : ""}
                  </p>
                )}
              </div>

              {sunFireResult.offsite_sunlight && (
                <div className={card} data-testid="offsite-sunlight-card">
                  <div className="flex items-center justify-between gap-2">
                    <b className="text-xs">场外客体建筑日照不恶化前后对比</b>
                    {sunFireResult.offsite_sunlight.status === "not_applicable" ? (
                      <span className="inline-flex shrink-0 items-center rounded-full bg-[var(--surface-secondary,#efeff4)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--label-secondary,#6e6e73)]">
                        无适用客体
                      </span>
                    ) : (
                      <StatusPill status={sunFireResult.offsite_sunlight.status} />
                    )}
                  </div>
                  <p className={hint + " tabular-nums"}>
                    核查客体 {sunFireResult.offsite_sunlight.checked_count} 栋 · 受影响 {sunFireResult.offsite_sunlight.impacted_count} 栋 · 阻断 {sunFireResult.offsite_sunlight.blocked_count} 栋
                  </p>
                  {sunFireResult.offsite_sunlight.buildings?.length > 0 ? (
                    <ul className="space-y-1.5">
                      {sunFireResult.offsite_sunlight.buildings.map((ob) => {
                        const delta = formatOffsiteSunlightDelta(ob);
                        const isInsuff = ob.status === "insufficient_data";
                        return (
                          <li
                            key={ob.building_id}
                            className={`space-y-1.5 rounded-[8px] border px-2 py-1.5 ${
                              delta.isBlocked
                                ? "border-[var(--status-err,#d70015)]/25 bg-[var(--status-err-tint,rgba(215,0,21,0.06))]"
                                : isInsuff
                                ? "border-[var(--status-warn,#b25000)]/25 bg-[var(--status-warn-tint,rgba(178,80,0,0.08))]"
                                : "border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)]"
                            }`}
                          >
                            <div className="flex flex-wrap items-center justify-between gap-1.5">
                              <div className="min-w-0 flex items-center gap-1.5">
                                <span className="truncate font-medium">{ob.name || ob.building_id}</span>
                                {delta.unverifiedBadge && (
                                  <span className="inline-flex shrink-0 items-center rounded-full bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--status-warn,#b25000)]">
                                    {delta.unverifiedBadge}
                                  </span>
                                )}
                              </div>
                              <StatusPill status={ob.status} />
                            </div>
                            <div className="flex flex-wrap items-center justify-between gap-1.5 text-[11px] tabular-nums">
                              <span className="font-medium text-[var(--label-primary,#1d1d1f)]">
                                日照前后：{delta.summary}
                              </span>
                              <span className={hint}>
                                要求 {formatL4Metric(ob.required_hours, "h", 1)}
                              </span>
                            </div>
                            {delta.violationLabel && (
                              <p
                                className={`text-[10.5px] font-medium ${
                                  isInsuff
                                    ? "text-[var(--status-warn,#b25000)]"
                                    : "text-[var(--status-err,#d70015)]"
                                }`}
                              >
                                {isInsuff ? "待核原因：" : "违规原因："}
                                {delta.violationLabel}
                              </p>
                            )}
                            <label className="flex items-center gap-1.5">
                              <span className={hint + " shrink-0"}>用途标注</span>
                              <select
                                aria-label={`客体建筑 ${ob.building_id} 用途分类`}
                                className={input + " !min-h-7 !py-0.5 text-[11px]"}
                                value={ob.sensitivity}
                                disabled={!!busy}
                                onChange={(e) =>
                                  void handleOverrideContextBuilding(
                                    ob.building_id,
                                    e.currentTarget.value as BuildingSensitivity,
                                  )
                                }
                              >
                                {(Object.keys(BUILDING_SENSITIVITY_LABELS) as BuildingSensitivity[]).map((sens) => (
                                  <option key={sens} value={sens}>
                                    {BUILDING_SENSITIVITY_LABELS[sens]}
                                  </option>
                                ))}
                              </select>
                            </label>
                          </li>
                        );
                      })}
                    </ul>
                  ) : (
                    <p className={hint}>当前范围内未检出受拟建阴影影响的场外现状客体建筑。</p>
                  )}
                </div>
              )}

              {sunFireResult.fire_rescue_pad && (
                <div className={card} data-testid="fire-rescue-pad-card">
                  <div className="flex items-center justify-between gap-2">
                    <b className="text-xs">高层消防登高操作场地（GB 50016 §7.2）</b>
                    <StatusPill status={sunFireResult.fire_rescue_pad.status} />
                  </div>
                  <dl className="grid grid-cols-3 gap-1.5 tabular-nums">
                    <div className={statTile}>
                      <dt className={hint}>适用高层</dt>
                      <dd className="font-semibold">{sunFireResult.fire_rescue_pad.applicable_highrise_count} 栋</dd>
                    </div>
                    <div className={statTile}>
                      <dt className={hint}>场地达标</dt>
                      <dd className="font-semibold text-[var(--status-ok,#248a3d)]">
                        {sunFireResult.fire_rescue_pad.passed_count} 栋
                      </dd>
                    </div>
                    <div className={statTile}>
                      <dt className={hint}>场地受阻</dt>
                      <dd className="font-semibold text-[var(--status-err,#d70015)]">
                        {sunFireResult.fire_rescue_pad.blocked_count} 栋
                      </dd>
                    </div>
                  </dl>
                  {Array.isArray(sunFireResult.fire_rescue_pad.buildings) &&
                    sunFireResult.fire_rescue_pad.buildings.length > 0 && (
                      <ul className="space-y-1">
                        {sunFireResult.fire_rescue_pad.buildings.map((fb, idx) => {
                          const bid = String(fb.building_id ?? fb.name ?? `highrise_${idx + 1}`);
                          const st = String(fb.status ?? "insufficient_data");
                          const msg = String(fb.message ?? fb.reason_code ?? "");
                          return (
                            <li
                              key={bid + idx}
                              className="flex items-center justify-between gap-2 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1 text-[11px]"
                            >
                              <div className="min-w-0">
                                <div className="truncate font-medium">{bid}</div>
                                {msg && <div className={hint + " truncate"}>{msg}</div>}
                              </div>
                              <StatusPill status={st} />
                            </li>
                          );
                        })}
                      </ul>
                    )}
                </div>
              )}

              {sunFireResult.sunlight?.buildings?.length > 0 && (
                <div className={card}>
                  <div className="flex items-center justify-between">
                    <b className="text-xs">分栋日照校核（通过 {sunFireResult.sunlight.passed_count} / 阻断 {sunFireResult.sunlight.blocked_count}）</b>
                    <StatusPill status={sunFireResult.sunlight.status} />
                  </div>
                  <ul className="space-y-1.5">
                    {sunFireResult.sunlight.buildings.map((b) => (
                      <li key={b.building_id} className="flex items-center justify-between gap-2 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1.5">
                        <div className="min-w-0">
                          <div className="truncate font-medium">{b.name || b.building_id} · H={formatL4Metric(b.height_m, "m", 1)}</div>
                          <div className={hint}>
                            日照 {formatL4Metric(b.sunshine_hours, "h", 2)} · 间距比 L/H {formatL4Metric(b.spacing_ratio, "", 2)}
                            {b.dominant_blocker_id ? ` · 主遮挡 ${b.dominant_blocker_id}` : ""}
                          </div>
                        </div>
                        <StatusPill status={b.status} />
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {sunFireResult.fire_separation?.violations?.length > 0 && (
                <div className={card}>
                  <div className="flex items-center justify-between">
                    <b className="text-xs text-[var(--status-err,#d70015)]">GB 50016 消防间距冲突（已标红叠图）</b>
                    <StatusPill status="blocked" />
                  </div>
                  <ul className="space-y-1.5">
                    {sunFireResult.fire_separation.violations.map((v, idx) => (
                      <li key={`${v.building_a}-${v.building_b}-${idx}`} className="rounded-[8px] border border-[var(--status-err,#d70015)]/25 bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-1.5 text-[11px]">
                        <div className="font-semibold text-[var(--status-err,#d70015)]">
                          {v.building_a} ↔ {v.building_b}（{v.rule_tier}）
                        </div>
                        <div className="tabular-nums text-[var(--label-primary,#1d1d1f)]">
                          实测净距 {formatL4Metric(v.actual_clearance_m, "m", 2)} ＜ 规范要求 {formatL4Metric(v.required_clearance_m, "m", 1)}（缺口 {formatL4Metric(v.deficit_m, "m", 2)}）
                        </div>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <p className={hint}>{sunFireResult.disclaimer}</p>
            </div>
          )}
        </div>
      )}

      {/* ② Three Lines & Landuse */}
      {subTab === "three_lines" && (
        <div
          role="tabpanel"
          id="solver-panel-three_lines"
          aria-labelledby="solver-tab-three_lines"
          className="space-y-2.5"
          data-testid="solver-panel-three-lines"
        >
          <div className={card}>
            <label className="block space-y-1">
              <span className={hint}>项目建设类型</span>
              <select
                aria-label="三区三线项目类型"
                className={input}
                value={projectType}
                onChange={(e) => setProjectType(e.currentTarget.value as ThreeLinesProjectType)}
              >
                <option value="urban_construction">城镇建设用地（须位于城镇开发边界内）</option>
                <option value="rural_village">村庄建设用地（依法适用村庄豁免判定）</option>
                <option value="linear_infrastructure">线性基础设施（依法适用线性豁免判定）</option>
              </select>
            </label>
            <div className="space-y-2 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-2">
              <div className="flex flex-wrap items-center justify-between gap-1.5">
                <span className="text-[11px] font-medium text-[var(--label-primary,#1d1d1f)]">
                  法定红线图层（支持上传 SHP.zip / DXF / KML 或一键载入示例）
                </span>
                <button
                  type="button"
                  onClick={() => {
                    setFarmlandGeoText(DEMO_THREE_LINES_FARMLAND);
                    setEcoGeoText(DEMO_THREE_LINES_ECO);
                    setUdbGeoText(DEMO_THREE_LINES_UDB);
                  }}
                  className="inline-flex items-center gap-1 rounded-[7px] bg-[var(--accent-tint,rgba(0,113,227,0.10))] px-2 py-0.5 text-[10.5px] font-medium text-[var(--accent,#0071e3)] hover:bg-[rgba(0,113,227,0.16)]"
                >
                  <Sparkles size={11} aria-hidden="true" />
                  一键填入三线教学示例
                </button>
              </div>
              <SpatialSourcePicker
                label="永久基本农田图层（可选）"
                textareaAriaLabel="永久基本农田图层 GeoJSON"
                geometryHint="polygon"
                value={farmlandGeoText}
                onChange={setFarmlandGeoText}
                demoSample={{ label: "永久基本农田示例", value: DEMO_THREE_LINES_FARMLAND }}
              />
              <SpatialSourcePicker
                label="生态保护红线图层（可选）"
                textareaAriaLabel="生态保护红线图层 GeoJSON"
                geometryHint="polygon"
                value={ecoGeoText}
                onChange={setEcoGeoText}
                demoSample={{ label: "生态保护红线示例", value: DEMO_THREE_LINES_ECO }}
              />
              <SpatialSourcePicker
                label="城镇开发边界图层（可选）"
                textareaAriaLabel="城镇开发边界图层 GeoJSON"
                geometryHint="polygon"
                value={udbGeoText}
                onChange={setUdbGeoText}
                demoSample={{ label: "城镇开发边界示例", value: DEMO_THREE_LINES_UDB }}
              />
            </div>
            <div className={row}>
              <button
                type="button"
                aria-label="运行三区三线与用地合规校验"
                className={primary + " flex-1"}
                disabled={!!busy}
                onClick={() => void handleRunThreeLines()}
              >
                运行三区三线与用地合规校验
              </button>
              {activeOverlayFc && (
                <button type="button" className={button} aria-label="定位红线冲突图斑" onClick={handleLocateOverlay}>
                  <Crosshair size={13} aria-hidden="true" /> 定位
                </button>
              )}
            </div>
          </div>

          {threeLinesResult && (
            <div className="space-y-2.5" data-testid="three-lines-result">
              <div className={card}>
                <div className="flex items-center justify-between gap-2">
                  <b className="text-xs">三区三线合规判定（{threeLinesResult.parcel_count} 地块）</b>
                  <StatusPill status={threeLinesResult.status} />
                </div>
                <div className="space-y-1.5">
                  {threeLineItems.map((item) => (
                    <div key={item.label} className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold">{item.label}</span>
                        <StatusPill status={item.status} text={item.statusText} />
                      </div>
                      <p className={hint + " mt-0.5"}>{item.detail}</p>
                    </div>
                  ))}
                </div>
              </div>

              <div className={card}>
                <div className="flex items-center justify-between gap-2">
                  <b className="text-xs">国标用地兼容性（GB 用地分类）</b>
                  <StatusPill status={threeLinesResult.landuse_compatibility?.status} />
                </div>
                <p className={hint}>
                  核查地块{" "}
                  {formatHonestCount(
                    threeLinesResult.landuse_compatibility?.checked_parcels,
                    " 个",
                    threeLinesResult.landuse_compatibility?.status,
                  )}{" "}
                  · 阻断冲突{" "}
                  {formatHonestCount(
                    threeLinesResult.landuse_compatibility?.conflict_count,
                    " 处",
                    threeLinesResult.landuse_compatibility?.status,
                  )}{" "}
                  · 预警{" "}
                  {formatHonestCount(
                    threeLinesResult.landuse_compatibility?.warning_count,
                    " 处",
                    threeLinesResult.landuse_compatibility?.status,
                  )}
                </p>
                {threeLinesResult.landuse_compatibility?.conflicts?.length > 0 && (
                  <ul className="space-y-1">
                    {threeLinesResult.landuse_compatibility.conflicts.map((c, idx) => (
                      <li key={idx} className="rounded-[8px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-1 text-[11px] text-[var(--status-err,#d70015)]">
                        {c.parcel_a} ({c.code_a}) ↔ {c.parcel_b} ({c.code_b}) · 实距 {formatL4Metric(c.distance_m, "m", 1)}（要求 ≥{formatL4Metric(c.min_required_m, "m", 0)}）
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <p className={hint}>{threeLinesResult.disclaimer}</p>
            </div>
          )}
        </div>
      )}

      {/* ③ District Fabric & Capacity */}
      {subTab === "district_fabric" && (
        <div
          role="tabpanel"
          id="solver-panel-district_fabric"
          aria-labelledby="solver-tab-district_fabric"
          className="space-y-2.5"
          data-testid="solver-panel-district-fabric"
        >
          <div className={card}>
            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className={hint}>规划常住人口（人，留空标数据不足）</span>
                <input
                  type="number"
                  min={0}
                  step={100}
                  aria-label="规划常住人口"
                  placeholder="留空则诚实标数据不足"
                  className={input}
                  value={populationStr}
                  onChange={(e) => setPopulationStr(e.currentTarget.value)}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>拟配建停车位（个，可选）</span>
                <input
                  type="number"
                  min={0}
                  step={10}
                  aria-label="拟配建停车位"
                  placeholder="留空仅测算规范需配"
                  className={input}
                  value={parkingStr}
                  onChange={(e) => setParkingStr(e.currentTarget.value)}
                />
              </label>
            </div>
            <label className="flex items-center gap-2 text-[11px] text-[var(--label-primary,#1d1d1f)]">
              <input
                type="checkbox"
                aria-label="启用 3D 视廊限高校核"
                className="size-3.5 accent-[var(--accent,#0071e3)]"
                checked={useViewCorridor}
                onChange={(e) => setUseViewCorridor(e.currentTarget.checked)}
              />
              启用 3D 视廊与天际线穿透高度校核
            </label>
            {useViewCorridor && (
              <div className="grid grid-cols-3 gap-1.5 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
                <input type="number" step="0.0001" aria-label="视点经度" placeholder="视点经度" className={input} value={vpLon} onChange={(e) => setVpLon(e.currentTarget.value)} />
                <input type="number" step="0.0001" aria-label="视点纬度" placeholder="视点纬度" className={input} value={vpLat} onChange={(e) => setVpLat(e.currentTarget.value)} />
                <input type="number" step="0.5" aria-label="视点标高" placeholder="眼高 m" className={input} value={vpEyeH} onChange={(e) => setVpEyeH(e.currentTarget.value)} />
                <input type="number" step="0.0001" aria-label="地标经度" placeholder="地标经度" className={input} value={lmLon} onChange={(e) => setLmLon(e.currentTarget.value)} />
                <input type="number" step="0.0001" aria-label="地标纬度" placeholder="地标纬度" className={input} value={lmLat} onChange={(e) => setLmLat(e.currentTarget.value)} />
                <input type="number" step="1" aria-label="地标标高" placeholder="目标高 m" className={input} value={lmH} onChange={(e) => setLmH(e.currentTarget.value)} />
                <input type="number" step="5" aria-label="视廊宽度" placeholder="廊宽 m" className={input + " col-span-3"} value={corridorWidthStr} onChange={(e) => setCorridorWidthStr(e.currentTarget.value)} />
              </div>
            )}
            <div className={row}>
              <button
                type="button"
                aria-label="运行多地块肌理与容量评估"
                className={primary + " flex-1"}
                disabled={!!busy}
                onClick={() => void handleRunDistrictFabric()}
              >
                运行多地块肌理与容量评估
              </button>
              {activeOverlayFc && (
                <button type="button" className={button} aria-label="定位片区视廊图斑" onClick={handleLocateOverlay}>
                  <Crosshair size={13} aria-hidden="true" /> 定位
                </button>
              )}
            </div>
          </div>

          {fabricResult && (
            <div className="space-y-2.5" data-testid="district-fabric-result">
              <div className={card}>
                <div className="flex items-center justify-between gap-2">
                  <b className="text-xs">片区多地块总体指标（{fabricResult.summary?.parcel_count ?? 0} 地块）</b>
                  <StatusPill status={fabricResult.status} />
                </div>
                <dl className="grid grid-cols-2 gap-1.5 tabular-nums">
                  <div className={statTile}>
                    <dt className={hint}>总用地面积 / 总建面</dt>
                    <dd className="font-semibold">
                      {formatL4Metric(fabricResult.summary?.total_site_area_m2, " ㎡", 0)} / {formatL4Metric(fabricResult.summary?.total_gfa_m2, " ㎡", 0)}
                    </dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>加权平均 FAR / 密度</dt>
                    <dd className="font-semibold">
                      {formatL4Metric(fabricResult.summary?.weighted_far, "", 2)} / {formatL4Percent(fabricResult.summary?.weighted_building_density_pct, false, 1)}
                    </dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>街道界面连续度</dt>
                    <dd className="font-semibold">
                      {formatL4Percent(fabricResult.street_wall?.continuity_ratio, true, 1)}（道路{" "}
                      {formatHonestCount(
                        fabricResult.street_wall?.road_count,
                        " 条",
                        fabricResult.street_wall?.status,
                      )}
                      ）
                    </dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>配建停车需求 / 高峰 PCU</dt>
                    <dd className="font-semibold">
                      {formatL4Metric(fabricResult.transport?.spaces_required, " 位", 0)} / {formatL4Metric(fabricResult.transport?.peak_hour_pcu, " pcu/h", 1)}
                    </dd>
                  </div>
                </dl>
              </div>

              <div className={card}>
                <div className="flex items-center justify-between gap-2">
                  <b className="text-xs">3D 视廊限高与公服配套容量</b>
                  <div className="flex items-center gap-1">
                    <StatusPill status={fabricResult.view_corridor?.status} text={`视廊:${solverStatusLabel(fabricResult.view_corridor?.status)}`} />
                    <StatusPill status={fabricResult.public_facilities?.status} text={`公服:${solverStatusLabel(fabricResult.public_facilities?.status)}`} />
                  </div>
                </div>
                {fabricResult.view_corridor?.intrusions?.length > 0 ? (
                  <ul className="space-y-1">
                    {fabricResult.view_corridor.intrusions.map((intr, idx) => (
                      <li key={idx} className="rounded-[8px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-1 text-[11px] text-[var(--status-err,#d70015)]">
                        {intr.building_id} 侵入视廊 {formatL4Metric(intr.intrusion_m, "m", 2)}（建筑高 {formatL4Metric(intr.building_height_m, "m", 1)} ＞ 视线允许 {formatL4Metric(intr.allowed_height_m, "m", 1)}）
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className={hint}>
                    视廊穿透建筑：
                    {formatHonestCount(
                      fabricResult.view_corridor?.intrusion_count,
                      " 栋",
                      fabricResult.view_corridor?.status,
                    )}
                    。
                  </p>
                )}
                <p className={hint}>
                  公服人口基数：{formatL4Metric(fabricResult.public_facilities?.population, " 人", 0, "数据不足（未提供规划人口）")}
                </p>
              </div>

              <p className={hint}>{fabricResult.disclaimer}</p>
            </div>
          )}
        </div>
      )}

      {/* ④ Rural & Village Planning */}
      {subTab === "rural_village" && (
        <div
          role="tabpanel"
          id="solver-panel-rural_village"
          aria-labelledby="solver-tab-rural_village"
          className="space-y-2.5"
          data-testid="solver-panel-rural-village"
        >
          <div className={card}>
            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className={hint}>村庄名称</span>
                <input
                  type="text"
                  aria-label="村庄名称"
                  placeholder="例：青山示范村"
                  className={input}
                  value={villageName}
                  onChange={(e) => setVillageName(e.currentTarget.value)}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>四类村庄分类</span>
                <select
                  aria-label="四类村庄分类"
                  className={input}
                  value={villageCategory}
                  onChange={(e) => setVillageCategory(e.currentTarget.value as VillageCategory)}
                >
                  {(Object.keys(VILLAGE_CATEGORY_LABELS) as VillageCategory[]).map((cat) => (
                    <option key={cat} value={cat}>{VILLAGE_CATEGORY_LABELS[cat]}</option>
                  ))}
                </select>
              </label>
            </div>
            <p className="rounded-[8px] bg-[var(--accent-tint,rgba(0,113,227,0.10))] px-2 py-1.5 text-[11px] text-[var(--accent,#0071e3)]">
              分类管控要点：{VILLAGE_CATEGORY_RULES[villageCategory]}
            </p>

            <div className="grid grid-cols-3 gap-1.5">
              <label className="space-y-1">
                <span className={hint}>宅基地上限 (㎡)</span>
                <input type="number" min={80} max={240} aria-label="宅基地上限面积" className={input} value={homesteadCapStr} onChange={(e) => setHomesteadCapStr(e.currentTarget.value)} />
              </label>
              <label className="space-y-1">
                <span className={hint}>层数上限</span>
                <input type="number" min={1} max={6} aria-label="村庄最大层数" className={input} value={maxFloorsStr} onChange={(e) => setMaxFloorsStr(e.currentTarget.value)} />
              </label>
              <label className="space-y-1">
                <span className={hint}>限高 (m，可选)</span>
                <input type="number" min={3} max={24} aria-label="村庄最大限高" placeholder={villageCategory === "tese_baohu" ? "默认 10" : "默认 12"} className={input} value={maxHeightStr} onChange={(e) => setMaxHeightStr(e.currentTarget.value)} />
              </label>
              <label className="space-y-1">
                <span className={hint}>占用耕地 (㎡)</span>
                <input type="number" min={0} aria-label="占用耕地面积" placeholder="可选" className={input} value={occFarmlandStr} onChange={(e) => setOccFarmlandStr(e.currentTarget.value)} />
              </label>
              <label className="space-y-1">
                <span className={hint}>补充耕地 (㎡)</span>
                <input type="number" min={0} aria-label="补充耕地面积" placeholder="占补平衡" className={input} value={suppFarmlandStr} onChange={(e) => setSuppFarmlandStr(e.currentTarget.value)} />
              </label>
              <label className="space-y-1">
                <span className={hint}>占用永农 (㎡)</span>
                <input type="number" min={0} aria-label="占用永久基本农田面积" className={input} value={occPermFarmlandStr} onChange={(e) => setOccPermFarmlandStr(e.currentTarget.value)} />
              </label>
            </div>

            <label className="block space-y-1">
              <span className={hint}>集体经营性建设用地面积 (㎡，可选)</span>
              <input type="number" min={0} aria-label="集体经营性建设用地面积" placeholder="可选" className={input} value={collectiveAreaStr} onChange={(e) => setCollectiveAreaStr(e.currentTarget.value)} />
            </label>

            {/* Homestead list builder */}
            <div className="space-y-1.5 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-semibold">宅基地台账（一户一宅校核 · {homesteads.length} 宗）</span>
                <button type="button" className={button + " !min-h-6 !px-2 text-[11px]"} aria-label="新增宅基地记录" onClick={addHomesteadRow}>
                  <Plus size={12} aria-hidden="true" /> 新增
                </button>
              </div>
              {homesteads.map((hs, idx) => (
                <div key={hs.id + idx} className="grid grid-cols-12 items-center gap-1">
                  <input
                    type="text"
                    aria-label={`宅基地户号 ${idx + 1}`}
                    placeholder="户号"
                    className={input + " col-span-3 !min-h-7 !px-1.5"}
                    value={hs.household_id}
                    onChange={(e) => {
                      const val = e.currentTarget.value;
                      setHomesteads((prev) => prev.map((it, k) => (k === idx ? { ...it, household_id: val } : it)));
                    }}
                  />
                  <input
                    type="number"
                    aria-label={`宅基地面积 ${idx + 1}`}
                    placeholder="㎡"
                    className={input + " col-span-3 !min-h-7 !px-1.5"}
                    value={hs.footprint_m2}
                    onChange={(e) => {
                      const val = e.currentTarget.value;
                      setHomesteads((prev) => prev.map((it, k) => (k === idx ? { ...it, footprint_m2: val } : it)));
                    }}
                  />
                  <input
                    type="number"
                    aria-label={`宅基地高度 ${idx + 1}`}
                    placeholder="高m"
                    className={input + " col-span-2 !min-h-7 !px-1.5"}
                    value={hs.height_m}
                    onChange={(e) => {
                      const val = e.currentTarget.value;
                      setHomesteads((prev) => prev.map((it, k) => (k === idx ? { ...it, height_m: val } : it)));
                    }}
                  />
                  <label className="col-span-3 flex items-center gap-1 text-[10.5px]">
                    <input
                      type="checkbox"
                      aria-label={`新增宅基地 ${idx + 1}`}
                      checked={hs.is_new}
                      onChange={(e) => {
                        const checked = e.currentTarget.checked;
                        setHomesteads((prev) => prev.map((it, k) => (k === idx ? { ...it, is_new: checked } : it)));
                      }}
                    />
                    新增
                  </label>
                  <button
                    type="button"
                    aria-label={`删除宅基地 ${idx + 1}`}
                    className="col-span-1 grid size-6 place-items-center rounded text-[var(--label-secondary,#6e6e73)] hover:text-[var(--status-err,#d70015)]"
                    onClick={() => setHomesteads((prev) => prev.filter((_, k) => k !== idx))}
                  >
                    <Trash2 size={12} aria-hidden="true" />
                  </button>
                </div>
              ))}
            </div>

            <div className="flex flex-wrap gap-2">
              {DEFAULT_FACILITY_ITEMS.map(([k, lbl]) => (
                <label key={k} className="flex items-center gap-1 text-[11px]">
                  <input
                    type="checkbox"
                    aria-label={`乡村配套 ${lbl}`}
                    checked={Boolean(facilities[k])}
                    onChange={(e) => {
                      const checked = e.currentTarget.checked;
                      setFacilities((prev) => ({ ...prev, [k]: checked }));
                    }}
                  />
                  {lbl}
                </label>
              ))}
            </div>

            <SpatialSourcePicker
              label="村庄建设边界（可选）"
              textareaAriaLabel="村庄建设边界 GeoJSON"
              geometryHint="polygon"
              value={villageBoundaryText}
              onChange={setVillageBoundaryText}
              demoSample={{ label: "示范村庄建设边界", value: DEMO_VILLAGE_BOUNDARY }}
            />

            <label className="flex items-center gap-2 text-[11px]">
              <input
                type="checkbox"
                aria-label="同步登记至方案树"
                checked={registerTree}
                onChange={(e) => setRegisterTree(e.currentTarget.checked)}
              />
              同步登记至方案版本树
            </label>

            <div className={row}>
              <button
                type="button"
                aria-label="评估并保存村庄规划"
                className={primary + " flex-1"}
                disabled={!!busy}
                onClick={() => void handleRunRuralVillage()}
              >
                评估并保存村庄规划
              </button>
              <button
                type="button"
                aria-label="刷新已保存村庄方案"
                className={button}
                disabled={!!busy}
                onClick={() => void handleRefreshRuralPlans()}
              >
                <RefreshCw size={13} aria-hidden="true" /> 刷新列表
              </button>
            </div>
          </div>

          {ruralResult && (
            <div className={card} data-testid="rural-village-result">
              <div className="flex items-center justify-between gap-2">
                <b className="text-xs">{ruralResult.village_name} · {ruralResult.village_category_label}</b>
                <StatusPill status={ruralResult.status} />
              </div>
              <dl className="grid grid-cols-2 gap-1.5 tabular-nums">
                <div className={statTile}>
                  <dt className={hint}>宅基地校核（新增 {ruralResult.homestead_check?.new_homestead_count ?? 0} 宗）</dt>
                  <dd className="font-semibold">
                    {solverStatusLabel(ruralResult.homestead_check?.status)} · 最大 {formatL4Metric(ruralResult.homestead_check?.max_homestead_footprint_m2, " ㎡", 1)}
                  </dd>
                </div>
                <div className={statTile}>
                  <dt className={hint}>耕地占补净平衡</dt>
                  <dd className="font-semibold">
                    {solverStatusLabel(ruralResult.farmland_balance?.status)} · {formatL4Metric(ruralResult.farmland_balance?.net_balance_m2, " ㎡", 1)}
                  </dd>
                </div>
                <div className={statTile}>
                  <dt className={hint}>集体经营性建设用地占比</dt>
                  <dd className="font-semibold">{formatL4Percent(ruralResult.collective_commercial?.ratio_pct, false, 1)}</dd>
                </div>
                <div className={statTile}>
                  <dt className={hint}>乡村配套设施达标</dt>
                  <dd className="font-semibold">
                    {ruralResult.facilities_checklist?.completed_count ?? 0}/{ruralResult.facilities_checklist?.total_count ?? 0}
                  </dd>
                </div>
              </dl>
              {ruralResult.homestead_check?.duplicate_households?.length > 0 && (
                <p className="rounded-[8px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-1 text-[11px] text-[var(--status-err,#d70015)]">
                  一户多宅冲突：{formatDuplicateHouseholds(ruralResult.homestead_check.duplicate_households)}
                </p>
              )}
              {ruralResult.violations?.length > 0 && (
                <ul className="space-y-1">
                  {ruralResult.violations.map((v, idx) => (
                    <li key={idx} className="rounded-[8px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-1 text-[11px] text-[var(--status-err,#d70015)]">
                      {v.message || v.code || "村庄规划合规阻断"}
                    </li>
                  ))}
                </ul>
              )}
              <p className={hint}>{ruralResult.disclaimer}</p>
            </div>
          )}

          {/* L6-B Comprehensive Rural Land Consolidation & Natural Hazard Avoidance */}
          <div className={card} data-testid="rural-consolidation-card">
            <div className="flex items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-1.5">
                <Mountain size={13} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
                <b className="truncate text-xs">乡村全域整治与地质灾害避让 (L6-B)</b>
              </div>
              {ruralConsResult && (
                <StatusPill status={ruralConsResult.overall_status ?? ruralConsResult.status} />
              )}
            </div>
            <p className={hint}>
              评估高标准农田连片度与质量占补、空心村宅基地复垦结余指标、山洪/地灾/＞25°陡坡红线避让，以及老龄化与返乡峰值弹性公服配建。
            </p>

            <div className="grid grid-cols-2 gap-1.5">
              <label className="space-y-1">
                <span className={hint}>闲置宅基地复垦折算率 (0.60–0.95)</span>
                <input
                  type="number"
                  step={0.05}
                  min={0.6}
                  max={0.95}
                  aria-label="闲置宅基地复垦折算率"
                  className={input}
                  value={reclamationYieldStr}
                  onChange={(e) => setReclamationYieldStr(e.currentTarget.value)}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>村庄常住人口（人，留空标数据不足）</span>
                <input
                  type="number"
                  min={1}
                  step={50}
                  aria-label="村庄常住人口"
                  placeholder="可选"
                  className={input}
                  value={ruralPermPopStr}
                  onChange={(e) => setRuralPermPopStr(e.currentTarget.value)}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>65岁以上老龄化比例 (%)</span>
                <input
                  type="number"
                  min={0}
                  max={100}
                  step={1}
                  aria-label="65岁以上老龄化比例"
                  placeholder="≥20% 触发适老刚性配建"
                  className={input}
                  value={elderlyPctStr}
                  onChange={(e) => setElderlyPctStr(e.currentTarget.value)}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>节假日返乡峰值人口（人）</span>
                <input
                  type="number"
                  min={0}
                  step={50}
                  aria-label="节假日返乡峰值人口"
                  placeholder="核算给排水与停车峰值"
                  className={input}
                  value={holidayPeakPopStr}
                  onChange={(e) => setHolidayPeakPopStr(e.currentTarget.value)}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>距乡镇中心距离 (km)</span>
                <input
                  type="number"
                  min={0}
                  step={0.5}
                  aria-label="距乡镇中心距离"
                  placeholder="≤3km 可与乡镇共享公服"
                  className={input}
                  value={townshipDistKmStr}
                  onChange={(e) => setTownshipDistKmStr(e.currentTarget.value)}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>地灾隐患区安全缓冲距离 (m)</span>
                <input
                  type="number"
                  min={0}
                  step={5}
                  aria-label="地灾隐患区安全缓冲距离"
                  placeholder="默认 30"
                  className={input}
                  value={geohazardBufStr}
                  onChange={(e) => setGeohazardBufStr(e.currentTarget.value)}
                />
              </label>
            </div>

            <div className="space-y-1.5 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
              <label className="flex items-center gap-1.5 text-[11px] text-[var(--label-primary,#1d1d1f)]">
                <input
                  type="checkbox"
                  aria-label="村级小学配套"
                  className="size-3.5 accent-[var(--accent,#0071e3)]"
                  checked={hasPrimarySchool}
                  onChange={(e) => setHasPrimarySchool(e.currentTarget.checked)}
                />
                已配置村级小学（primary_school；距镇 ＞3km 时须村级自配）
              </label>
              <div className="grid grid-cols-3 gap-1.5">
                <label className="space-y-0.5">
                  <span className={hint}>供水能力 (m³/d)</span>
                  <input
                    type="number"
                    min={0}
                    step={10}
                    aria-label="现状或规划供水能力"
                    placeholder="留空标数据不足"
                    className={input + " !min-h-7 !px-1.5"}
                    value={ruralWaterCapStr}
                    onChange={(e) => setRuralWaterCapStr(e.currentTarget.value)}
                  />
                </label>
                <label className="space-y-0.5">
                  <span className={hint}>污水能力 (m³/d)</span>
                  <input
                    type="number"
                    min={0}
                    step={10}
                    aria-label="现状或规划污水处理能力"
                    placeholder="留空标数据不足"
                    className={input + " !min-h-7 !px-1.5"}
                    value={ruralSewageCapStr}
                    onChange={(e) => setRuralSewageCapStr(e.currentTarget.value)}
                  />
                </label>
                <label className="space-y-0.5">
                  <span className={hint}>停车泊位 (位)</span>
                  <input
                    type="number"
                    min={0}
                    step={5}
                    aria-label="现状或规划乡村停车泊位"
                    placeholder="留空标数据不足"
                    className={input + " !min-h-7 !px-1.5"}
                    value={ruralParkingCapStr}
                    onChange={(e) => setRuralParkingCapStr(e.currentTarget.value)}
                  />
                </label>
              </div>
            </div>

            <details className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-2">
              <summary className="cursor-pointer text-[11px] font-medium text-[var(--label-primary,#1d1d1f)]">
                农田图斑 / 闲置宅基地 / 山洪地灾与拟选址空间图层（可选）
              </summary>
              <div className="mt-2 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <span className={hint}>支持直接上传 CAD DXF / SHP.zip / KML，无需手动粘贴 GeoJSON</span>
                  <button
                    type="button"
                    onClick={() => {
                      setIdleHomesteadsGeoText(DEMO_IDLE_HOMESTEADS);
                      setExistingFarmlandGeoText(DEMO_EXISTING_FARMLAND);
                      setConsolidatedFarmlandGeoText(DEMO_CONSOLIDATED_FARMLAND);
                      setFloodGeoText(DEMO_FLOOD_ZONE);
                      setGeohazardGeoText(DEMO_GEOHAZARD_ZONE);
                      setSteepSlopeGeoText(DEMO_STEEP_SLOPE);
                      setProposedSitesGeoText(DEMO_PROPOSED_SITES);
                    }}
                    className="inline-flex items-center gap-1 rounded-[7px] bg-[var(--accent-tint,rgba(0,113,227,0.10))] px-2 py-0.5 text-[10.5px] font-medium text-[var(--accent,#0071e3)] hover:bg-[rgba(0,113,227,0.16)]"
                  >
                    <Sparkles size={11} aria-hidden="true" />
                    一键填入乡村整治全套示例
                  </button>
                </div>
                <SpatialSourcePicker
                  label="闲置宅基地图层（idle_homesteads）"
                  textareaAriaLabel="闲置宅基地 GeoJSON"
                  geometryHint="polygon"
                  value={idleHomesteadsGeoText}
                  onChange={setIdleHomesteadsGeoText}
                  demoSample={{ label: "3 宗闲置宅基地示例", value: DEMO_IDLE_HOMESTEADS }}
                />
                <SpatialSourcePicker
                  label="整治前耕地图斑（existing_farmland_patches）"
                  textareaAriaLabel="整治前耕地图斑 GeoJSON"
                  geometryHint="polygon"
                  value={existingFarmlandGeoText}
                  onChange={setExistingFarmlandGeoText}
                  demoSample={{ label: "整治前零散耕地", value: DEMO_EXISTING_FARMLAND }}
                />
                <SpatialSourcePicker
                  label="整治后高标准农田图斑（consolidated_farmland_patches）"
                  textareaAriaLabel="整治后农田图斑 GeoJSON"
                  geometryHint="polygon"
                  value={consolidatedFarmlandGeoText}
                  onChange={setConsolidatedFarmlandGeoText}
                  demoSample={{ label: "连片高标准农田", value: DEMO_CONSOLIDATED_FARMLAND }}
                />
                <SpatialSourcePicker
                  label="山洪淹没线图层"
                  textareaAriaLabel="山洪淹没线 GeoJSON"
                  geometryHint="polygon"
                  value={floodGeoText}
                  onChange={setFloodGeoText}
                  demoSample={{ label: "山洪淹没区示例", value: DEMO_FLOOD_ZONE }}
                />
                <SpatialSourcePicker
                  label="滑坡/泥石流地灾隐患区图层"
                  textareaAriaLabel="地质灾害隐患区 GeoJSON"
                  geometryHint="polygon"
                  value={geohazardGeoText}
                  onChange={setGeohazardGeoText}
                  demoSample={{ label: "滑坡隐患区示例", value: DEMO_GEOHAZARD_ZONE }}
                />
                <SpatialSourcePicker
                  label="＞25° 陡坡禁建区图层"
                  textareaAriaLabel="陡坡禁建区 GeoJSON"
                  geometryHint="polygon"
                  value={steepSlopeGeoText}
                  onChange={setSteepSlopeGeoText}
                  demoSample={{ label: "陡坡禁建区示例", value: DEMO_STEEP_SLOPE }}
                />
                <SpatialSourcePicker
                  label="拟建宅基地/公服选址图层"
                  textareaAriaLabel="乡村拟建选址 GeoJSON"
                  geometryHint="polygon"
                  value={proposedSitesGeoText}
                  onChange={setProposedSitesGeoText}
                  demoSample={{ label: "拟建集中安置点", value: DEMO_PROPOSED_SITES }}
                />
              </div>
            </details>

            <div className={row}>
              <button
                type="button"
                data-testid="run-rural-consolidation-btn"
                aria-label="运行乡村全域整治与地灾避让校核"
                className={primary + " flex-1"}
                disabled={!!busy}
                onClick={() => void handleRunRuralConsolidation()}
              >
                运行乡村全域整治与地灾避让校核
              </button>
              {activeOverlayFc && (
                <button type="button" className={button} aria-label="定位乡村地灾与整治图斑" onClick={handleLocateOverlay}>
                  <Crosshair size={13} aria-hidden="true" /> 定位
                </button>
              )}
            </div>

            {ruralConsResult && (
              <div className="space-y-2 border-t border-[var(--sep-hairline,rgba(0,0,0,0.08))] pt-2" data-testid="rural-consolidation-result">
                <div className="grid grid-cols-2 gap-1.5 tabular-nums">
                  <div className={statTile}>
                    <div className="flex items-center justify-between gap-1">
                      <span className={hint}>农田连片与占补</span>
                      <StatusPill status={ruralConsResult.farmland_consolidation?.status} />
                    </div>
                    <div className="mt-1 text-[11px] font-semibold">
                      图斑 {formatL4Metric(ruralConsResult.farmland_consolidation?.before?.patch_count, "", 0)} → {formatL4Metric(ruralConsResult.farmland_consolidation?.after?.patch_count, "", 0)} · 灌排 {formatL4Percent(ruralConsResult.farmland_consolidation?.tractor_access?.coverage_ratio_pct, false, 1)}
                    </div>
                    {ruralConsResult.farmland_consolidation?.quality_balance?.weighted_net_balance_m2 != null && (
                      <div className={hint}>
                        等别净当量 {formatL4Metric(ruralConsResult.farmland_consolidation.quality_balance.weighted_net_balance_m2, " ㎡", 1)}
                      </div>
                    )}
                  </div>
                  <div className={statTile}>
                    <div className="flex items-center justify-between gap-1">
                      <span className={hint}>空心村复垦指标</span>
                      <StatusPill status={ruralConsResult.homestead_reclamation?.status} />
                    </div>
                    <div className="mt-1 text-[11px] font-semibold">
                      复垦 {formatL4Metric(ruralConsResult.homestead_reclamation?.reclaimed_farmland_m2, " ㎡", 0)} · 结余 {formatL4Metric(ruralConsResult.homestead_reclamation?.transferable_quota_m2, " ㎡", 0)}
                    </div>
                    {(ruralConsResult.homestead_reclamation?.total_idle_area_m2 != null ||
                      ruralConsResult.homestead_reclamation?.remaining_quota_m2 != null) && (
                      <div className={hint}>
                        闲置 {formatL4Metric(ruralConsResult.homestead_reclamation?.total_idle_area_m2, " ㎡", 0)} · 余量 {formatL4Metric(ruralConsResult.homestead_reclamation?.remaining_quota_m2, " ㎡", 0)}
                      </div>
                    )}
                  </div>
                  <div className={statTile}>
                    <div className="flex items-center justify-between gap-1">
                      <span className={hint}>地灾/山洪红线避让</span>
                      <StatusPill status={ruralConsResult.hazard_avoidance?.status} />
                    </div>
                    <div className="mt-1 text-[11px] font-semibold">
                      侵入{" "}
                      {formatHonestCount(
                        Array.isArray(ruralConsResult.hazard_avoidance?.violations)
                          ? ruralConsResult.hazard_avoidance.violations.length
                          : null,
                        " 处",
                        ruralConsResult.hazard_avoidance?.status,
                      )}{" "}
                      · 山洪 {formatL4Metric(ruralConsResult.hazard_avoidance?.checks?.flood_inundation?.overlap_area_m2, " ㎡", 1)}
                    </div>
                    {(ruralConsResult.hazard_avoidance?.checks?.geohazard?.overlap_area_m2 != null ||
                      ruralConsResult.hazard_avoidance?.checks?.steep_slope_gt25?.overlap_area_m2 != null) && (
                      <div className={hint}>
                        地灾 {formatL4Metric(ruralConsResult.hazard_avoidance?.checks?.geohazard?.overlap_area_m2, " ㎡", 1)} · 陡坡 {formatL4Metric(ruralConsResult.hazard_avoidance?.checks?.steep_slope_gt25?.overlap_area_m2, " ㎡", 1)}
                      </div>
                    )}
                  </div>
                  <div className={statTile}>
                    <div className="flex items-center justify-between gap-1">
                      <span className={hint}>老龄化/弹性公服</span>
                      <StatusPill status={ruralConsResult.elastic_facilities?.status} />
                    </div>
                    <div className="mt-1 text-[11px] font-semibold">
                      {ruralConsResult.elastic_facilities?.is_high_aging_village === true
                        ? "高龄刚性配建"
                        : ruralConsResult.elastic_facilities?.is_high_aging_village === false
                        ? "常规配建"
                        : "老龄占比待补"}
                      {" · "}
                      {ruralConsResult.elastic_facilities?.township_shared_eligible === true
                        ? "可乡镇共享"
                        : ruralConsResult.elastic_facilities?.township_shared_eligible === false
                        ? "村级自配"
                        : "距镇距离待补"}
                    </div>
                    {ruralConsResult.elastic_facilities?.design_peak_population != null && (
                      <div className={hint}>
                        设计峰值 {formatL4Metric(ruralConsResult.elastic_facilities.design_peak_population, " 人", 0)}
                      </div>
                    )}
                  </div>
                </div>
                {ruralConsResult.elastic_facilities?.seasonal_infrastructure && (
                  <p className={hint + " tabular-nums"}>
                    返乡峰值配套需配：供水 {formatL4Metric(ruralConsResult.elastic_facilities.seasonal_infrastructure.required_water_m3_day, " m³/d", 1)} · 污水 {formatL4Metric(ruralConsResult.elastic_facilities.seasonal_infrastructure.required_sewage_m3_day, " m³/d", 1)} · 停车 {formatL4Metric(ruralConsResult.elastic_facilities.seasonal_infrastructure.required_parking_spaces, " 位", 0)}
                  </p>
                )}
                {Array.isArray(ruralConsResult.missing_inputs) && ruralConsResult.missing_inputs.length > 0 && (
                  <p className="rounded-[7px] bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] px-2 py-1 text-[10.5px] text-[var(--status-warn,#b25000)]">
                    缺失输入图层或参数：{ruralConsResult.missing_inputs.join("、")}
                  </p>
                )}
                {Array.isArray(ruralConsResult.violations) && ruralConsResult.violations.length > 0 && (
                  <ul className="space-y-1">
                    {ruralConsResult.violations.map((v, idx) => (
                      <li key={idx} className="rounded-[7px] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2 py-1 text-[11px] text-[var(--status-err,#d70015)]">
                        {v.message || v.code || "乡村全域整治合规阻断"}
                      </li>
                    ))}
                  </ul>
                )}
                {ruralConsResult.disclaimer && <p className={hint}>{ruralConsResult.disclaimer}</p>}
              </div>
            )}
          </div>

          {/* Persisted Rural Village Plans */}
          <div className={section}>
            <div className="flex items-center justify-between">
              <b className="text-xs">已持久化村庄规划方案（{savedPlans.length}）</b>
            </div>
            {savedPlans.length === 0 ? (
              <p className={hint}>当前工程暂无已保存的村庄规划记录。</p>
            ) : (
              <ul className="space-y-1.5" data-testid="rural-saved-plans">
                {savedPlans.map((item) => (
                  <li key={item.plan_id} className="flex items-center justify-between gap-2 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] px-2.5 py-1.5">
                    <div className="min-w-0">
                      <div className="truncate font-medium">{item.village_name}</div>
                      <div className={hint}>
                        {VILLAGE_CATEGORY_LABELS[item.village_category] || item.village_category} · {item.plan_id.slice(0, 12)}
                      </div>
                    </div>
                    <StatusPill status={item.status} />
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}

      {/* ⑤ Global Statutory Regulations & Planning Conditions Ledger */}
      {subTab === "global_regulations" && (
        <div
          role="tabpanel"
          id="solver-panel-global_regulations"
          aria-labelledby="solver-tab-global_regulations"
          className="space-y-3"
          data-testid="solver-panel-global-regulations"
        >
          {/* Section 1: 12 Global Regulation Packs & 9 Dynamic Geometry Operators (OP1-OP9) */}
          <div className={card}>
            <div className="flex items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-1.5">
                <Globe size={13} aria-hidden="true" className="shrink-0 text-[var(--accent,#0071e3)]" />
                <b className="truncate text-xs">全球 12 大规划法系规则包与 9 大几何算子</b>
              </div>
              <button
                type="button"
                className={button + " !min-h-7 !px-2 text-[11px]"}
                aria-label="刷新全球法规与规划条件"
                disabled={!!busy || loadingGlobalMeta}
                onClick={() => {
                  setError("");
                  setNotice("");
                  void loadGlobalStatutoryMeta(true);
                }}
              >
                <RefreshCw size={12} aria-hidden="true" /> 刷新
              </button>
            </div>

            {packsState && (
              <div className="flex flex-wrap items-center justify-between gap-1.5 rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1.5 text-[11px] tabular-nums">
                <span className="text-[var(--label-secondary,#6e6e73)]">
                  场地纬度 {formatL4Metric(packsState.site_latitude_deg, "°", 2)} · 半球 {packsState.hemisphere ?? "数据不足"}
                </span>
                {packsState.recommended_pack_id && (
                  <span className="inline-flex items-center rounded-full bg-[var(--accent-tint,rgba(0,113,227,0.10))] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--accent,#0071e3)]">
                    推荐：{recommendedPack?.title_zh ?? packsState.recommended_pack_id}
                  </span>
                )}
              </div>
            )}

            <label className="block space-y-1">
              <span className={hint}>适用规划法系规则包（{packsState?.packs?.length ?? 0} 套）</span>
              <select
                aria-label="全球规划法系规则包"
                data-testid="global-regulation-pack-select"
                className={input}
                value={selectedPackId}
                disabled={loadingGlobalMeta && !packsState}
                onChange={(e) => setSelectedPackId(e.currentTarget.value)}
              >
                {!packsState?.packs?.length ? (
                  <option value="">{loadingGlobalMeta ? "正在加载全球规则包…" : "暂无可用规则包"}</option>
                ) : (
                  packsState.packs.map((pack) => {
                    const cities = Array.isArray(pack.representative_cities)
                      ? pack.representative_cities.slice(0, 3).join(" / ")
                      : "";
                    const isRec = pack.pack_id === packsState.recommended_pack_id;
                    return (
                      <option key={pack.pack_id} value={pack.pack_id}>
                        {pack.title_zh}
                        {cities ? `（${cities}）` : ""}
                        {isRec ? " · 推荐" : ""}
                      </option>
                    );
                  })
                )}
              </select>
            </label>

            {selectedPack && (
              <div className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2 py-1.5 text-[11px]">
                <div className="font-medium text-[var(--label-primary,#1d1d1f)]">
                  {selectedPack.title_en} · {selectedPack.jurisdiction_family}
                </div>
                <p className={hint}>
                  法规依据：{selectedPack.source_standards?.join("；") || "—"}
                </p>
              </div>
            )}

            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className={hint}>临街道路宽度（米，可选）</span>
                <input
                  type="number"
                  min={2}
                  max={120}
                  step={0.5}
                  aria-label="临街道路宽度"
                  placeholder="留空自动推断或标数据不足"
                  className={input}
                  value={frontRoadWidthStr}
                  onChange={(e) => setFrontRoadWidthStr(e.currentTarget.value)}
                />
              </label>
              <div className="flex items-end">
                <button
                  type="button"
                  data-testid="save-regulation-profile-btn"
                  aria-label="保存规则包配置"
                  className={button + " w-full"}
                  disabled={!!busy || loadingGlobalMeta || !selectedPackId}
                  onClick={() => void handleSaveRegulationProfile()}
                >
                  <ShieldCheck size={13} aria-hidden="true" /> 保存规则包
                </button>
              </div>
            </div>

            <div className={row}>
              <button
                type="button"
                data-testid="run-global-regulations-btn"
                aria-label="运行 9 大几何算子校核"
                className={primary + " flex-1"}
                disabled={!!busy}
                onClick={() => void handleEvaluateGlobalRegulations()}
              >
                运行 9 大几何算子校核
              </button>
              {activeOverlayFc && (
                <button
                  type="button"
                  className={button}
                  aria-label="定位法规冲突图斑"
                  onClick={handleLocateOverlay}
                >
                  <Crosshair size={13} aria-hidden="true" /> 定位
                </button>
              )}
            </div>
          </div>

          {globalEvalResult && (
            <div className="space-y-2" data-testid="global-regulations-result">
              <div className={card}>
                <div className="flex items-center justify-between gap-2">
                  <b className="truncate text-xs">
                    {globalEvalResult.pack_title_zh || selectedPack?.title_zh || globalEvalResult.pack_id} · 校核总评
                  </b>
                  <StatusPill status={globalEvalResult.status} />
                </div>
                <dl className="grid grid-cols-4 gap-1.5 tabular-nums">
                  <div className={statTile}>
                    <dt className={hint}>总计</dt>
                    <dd className="font-semibold">{globalSummary.total}</dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>通过</dt>
                    <dd className="font-semibold text-[var(--status-ok,#248a3d)]">{globalSummary.ok}</dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>阻断</dt>
                    <dd className="font-semibold text-[var(--status-err,#d70015)]">{globalSummary.blocked}</dd>
                  </div>
                  <div className={statTile}>
                    <dt className={hint}>数据不足</dt>
                    <dd className="font-semibold text-[var(--status-warn,#b25000)]">{globalSummary.insufficient_data}</dd>
                  </div>
                </dl>
                {globalEvalResult.locked_conditions_meta?.locked_active && (
                  <p className="flex items-center gap-1 rounded-[7px] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2 py-1 text-[10.5px] font-medium text-[var(--status-ok,#248a3d)]">
                    <Lock size={11} aria-hidden="true" className="shrink-0" />
                    已联动锁定规划条件 v{globalEvalResult.locked_conditions_meta.locked_revision ?? "—"}
                    {globalEvalResult.locked_conditions_meta.clamped_fields?.length > 0
                      ? `（钳制：${globalEvalResult.locked_conditions_meta.clamped_fields.join("、")}）`
                      : ""}
                  </p>
                )}
              </div>

              <ul className="space-y-1.5" data-testid="global-operator-cards">
                {(globalEvalResult.operator_results ?? []).map((op) => {
                  const metricEntries = op.metrics
                    ? Object.entries(op.metrics).filter(([, v]) =>
                        v === null || typeof v === "number" || typeof v === "boolean" || typeof v === "string",
                      )
                    : [];
                  return (
                    <li
                      key={op.operator_id}
                      className="space-y-1 rounded-[10px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-2.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-1.5">
                          <span className="inline-flex shrink-0 items-center rounded bg-[var(--surface-secondary,#efeff4)] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--label-primary,#1d1d1f)]">
                            {op.operator_id}
                          </span>
                          <span className="truncate text-xs font-semibold text-[var(--label-primary,#1d1d1f)]">
                            {op.title}
                          </span>
                          {op.applicable === false && (
                            <span className="inline-flex shrink-0 rounded-full bg-[var(--surface-secondary,#efeff4)] px-1.5 py-0.5 text-[10px] text-[var(--label-secondary,#6e6e73)]">
                              本法系不适用
                            </span>
                          )}
                        </div>
                        <StatusPill status={op.status} />
                      </div>
                      {(op.message || op.reason_code) && (
                        <p className={hint}>{op.message || op.reason_code}</p>
                      )}
                      {op.missing_inputs && op.missing_inputs.length > 0 && (
                        <p className="rounded-[6px] bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] px-2 py-1 text-[10.5px] text-[var(--status-warn,#b25000)]">
                          缺失输入：{op.missing_inputs.join("、")}
                        </p>
                      )}
                      {metricEntries.length > 0 && (
                        <div className="flex flex-wrap gap-1.5 pt-0.5 text-[10.5px] tabular-nums text-[var(--label-secondary,#6e6e73)]">
                          {metricEntries.slice(0, 4).map(([k, v]) => (
                            <span
                              key={k}
                              className="rounded bg-[var(--surface-canvas,#f5f5f7)] px-1.5 py-0.5"
                            >
                              {k}: <strong className="font-medium text-[var(--label-primary,#1d1d1f)]">{formatOperatorMetricValue(v)}</strong>
                            </span>
                          ))}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
              {globalEvalResult.disclaimer && <p className={hint}>{globalEvalResult.disclaimer}</p>}
            </div>
          )}

          {/* Section 2: Local Zero-Outbound Planning Conditions Extraction & Human-Only Lock Ledger */}
          <div className={card} data-testid="planning-conditions-ledger-card">
            <div className="flex items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-1.5">
                {conditionsState?.locked ? (
                  <Lock size={13} aria-hidden="true" className="shrink-0 text-[var(--status-ok,#248a3d)]" />
                ) : (
                  <Unlock size={13} aria-hidden="true" className="shrink-0 text-[var(--label-secondary,#6e6e73)]" />
                )}
                <b className="truncate text-xs">资料库《规划条件》本机抽取与人工锁定台账</b>
              </div>
              <span
                data-testid="conditions-lock-badge"
                className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${LOCK_BADGE_TONE[lockBadge.tone]}`}
              >
                {lockBadge.label}
              </span>
            </div>

            <p className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] px-2.5 py-1.5 text-[11px] leading-relaxed text-[var(--label-secondary,#6e6e73)]">
              仅限规划师人工审定锁定；后端 AI 智能体工具对法定上位规划条件严格只读解读，禁止私自锁定或篡改。
            </p>

            {conditionsState?.locked && (
              <p className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] tabular-nums text-[var(--status-ok,#248a3d)]">
                <span className="font-semibold">生效版本 v{conditionsState.locked.revision}</span>
                <span>摘要 {conditionsState.locked.conditions_digest?.slice(0, 12) || "—"}</span>
                <span>锁定人 {conditionsState.locked.locked_by || "human_ui"}</span>
              </p>
            )}

            <button
              type="button"
              data-testid="extract-conditions-draft-btn"
              aria-label="从工程资料库本地抽取草案"
              className={button + " w-full"}
              disabled={!!busy || loadingGlobalMeta}
              onClick={() => void handleExtractConditionsDraft()}
            >
              <FileSearch size={13} aria-hidden="true" /> 从工程资料库本地抽取草案
            </button>

            {activeProvenance.length > 0 && (
              <details
                open
                className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2"
                data-testid="conditions-provenance-list"
              >
                <summary className="cursor-pointer text-[11px] font-semibold text-[var(--label-primary,#1d1d1f)]">
                  条款原文溯源摘录（{activeProvenance.length} 项 · 本机零外发）
                </summary>
                <ul className="mt-2 space-y-1.5">
                  {activeProvenance.map((p, idx) => (
                    <li
                      key={`${p.field}-${p.material_id}-${p.block_number}-${idx}`}
                      className="rounded-[7px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-paper,#ffffff)] p-2 text-[11px]"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-1">
                        <span className="font-semibold text-[var(--label-primary,#1d1d1f)]">
                          {CONDITION_FIELD_LABELS[p.field] ?? p.field}
                          {p.value != null ? `：${String(p.value)}${p.unit ? ` ${p.unit}` : ""}` : ""}
                        </span>
                        <span className={hint + " tabular-nums"}>
                          {p.material_name} · #{p.block_number}
                        </span>
                      </div>
                      <blockquote className="mt-1 border-l-2 border-[var(--accent,#0071e3)]/40 pl-2 text-[10.5px] leading-relaxed text-[var(--label-secondary,#6e6e73)]">
                        “{p.excerpt}”
                      </blockquote>
                    </li>
                  ))}
                </ul>
              </details>
            )}

            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className={hint}>用地性质代码 (landuse_code)</span>
                <input
                  type="text"
                  aria-label="用地性质代码"
                  placeholder="例：R21 / B1"
                  className={input}
                  value={condForm.landuse_code}
                  onChange={(e) => {
                    const v = e.currentTarget.value;
                    setCondForm((prev) => ({ ...prev, landuse_code: v }));
                  }}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>容积率上限 (max_far)</span>
                <input
                  type="number"
                  step={0.05}
                  min={0.05}
                  max={20}
                  aria-label="容积率上限"
                  placeholder="留空不设限"
                  className={input}
                  value={condForm.max_far}
                  onChange={(e) => {
                    const v = e.currentTarget.value;
                    setCondForm((prev) => ({ ...prev, max_far: v }));
                  }}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>容积率下限 (min_far)</span>
                <input
                  type="number"
                  step={0.01}
                  min={0.01}
                  max={20}
                  aria-label="容积率下限"
                  placeholder="可选"
                  className={input}
                  value={condForm.min_far}
                  onChange={(e) => {
                    const v = e.currentTarget.value;
                    setCondForm((prev) => ({ ...prev, min_far: v }));
                  }}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>建筑密度上限 % (max_density_pct)</span>
                <input
                  type="number"
                  step={0.5}
                  min={1}
                  max={100}
                  aria-label="建筑密度上限"
                  placeholder="例：32"
                  className={input}
                  value={condForm.max_density_pct}
                  onChange={(e) => {
                    const v = e.currentTarget.value;
                    setCondForm((prev) => ({ ...prev, max_density_pct: v }));
                  }}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>绿地率下限 % (min_green_ratio_pct)</span>
                <input
                  type="number"
                  step={0.5}
                  min={0}
                  max={95}
                  aria-label="绿地率下限"
                  placeholder="例：35"
                  className={input}
                  value={condForm.min_green_ratio_pct}
                  onChange={(e) => {
                    const v = e.currentTarget.value;
                    setCondForm((prev) => ({ ...prev, min_green_ratio_pct: v }));
                  }}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>建筑限高 m (max_height_m)</span>
                <input
                  type="number"
                  step={0.5}
                  min={2}
                  max={650}
                  aria-label="建筑限高"
                  placeholder="例：24"
                  className={input}
                  value={condForm.max_height_m}
                  onChange={(e) => {
                    const v = e.currentTarget.value;
                    setCondForm((prev) => ({ ...prev, max_height_m: v }));
                  }}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>退线距离下限 m (min_setback_m)</span>
                <input
                  type="number"
                  step={0.5}
                  min={0}
                  max={100}
                  aria-label="退线距离下限"
                  placeholder="例：8"
                  className={input}
                  value={condForm.min_setback_m}
                  onChange={(e) => {
                    const v = e.currentTarget.value;
                    setCondForm((prev) => ({ ...prev, min_setback_m: v }));
                  }}
                />
              </label>
              <label className="space-y-1">
                <span className={hint}>车位配建 个/100㎡ (parking_per_100m2)</span>
                <input
                  type="number"
                  step={0.1}
                  min={0}
                  max={10}
                  aria-label="车位配建标准"
                  placeholder="例：1.2"
                  className={input}
                  value={condForm.parking_per_100m2}
                  onChange={(e) => {
                    const v = e.currentTarget.value;
                    setCondForm((prev) => ({ ...prev, parking_per_100m2: v }));
                  }}
                />
              </label>
            </div>

            <label className="block space-y-1">
              <span className={hint}>人工审定备注（可选）</span>
              <input
                type="text"
                aria-label="人工审定备注"
                placeholder="例：核对规划条件通知书（2026年第12号）后锁定"
                className={input}
                value={condNote}
                onChange={(e) => setCondNote(e.currentTarget.value)}
              />
            </label>

            <div className={row}>
              <button
                type="button"
                data-testid="lock-planning-conditions-btn"
                aria-label="确认锁定生效"
                className={primary + " flex-1"}
                disabled={!!busy || loadingGlobalMeta}
                onClick={() => void handleLockPlanningConditions()}
              >
                <Lock size={13} aria-hidden="true" /> 确认锁定生效
              </button>
              <button
                type="button"
                data-testid="unlock-planning-conditions-btn"
                aria-label="解除锁定"
                className={button}
                disabled={!!busy || loadingGlobalMeta || !conditionsState?.locked}
                onClick={() => void handleUnlockPlanningConditions()}
              >
                <Unlock size={13} aria-hidden="true" /> 解除锁定
              </button>
            </div>

            {conditionsState?.context_overrides && conditionsState.context_overrides.length > 0 && (
              <p className={hint}>
                已人工标注周边客体建筑用途 {conditionsState.context_overrides.length} 栋（仅存提案台账，未修改现状库）。
              </p>
            )}
          </div>
        </div>
      )}

      {/* ⑥ District Capacity, Subdivision, Ownership & Renewal Pro Forma (L6-B) */}
      {subTab === "district_renewal" && (
        <DistrictRenewalTab
          projectId={project.project}
          active={active}
          s4Parcels={parcels}
          lockedMaxFar={
            typeof conditionsState?.locked?.conditions?.max_far === "number" &&
            Number.isFinite(conditionsState.locked.conditions.max_far)
              ? conditionsState.locked.conditions.max_far
              : null
          }
          capResult={capTransferResult}
          onCapResult={setCapTransferResult}
          netResult={netSubdivResult}
          onNetResult={setNetSubdivResult}
          proformaResult={proformaResult}
          onProformaResult={setProformaResult}
          hasActiveOverlay={Boolean(activeOverlayFc)}
          onLocateOverlay={handleLocateOverlay}
        />
      )}

      {/* ⑦ Vertical Grading, Underground Space, Spatial Hydrology/Wind & Municipal Capacity (L6-C) */}
      {subTab === "engineering_fields" && (
        <EngineeringFieldsTab
          projectId={project.project}
          s4Parcels={parcels}
          workspaceParcelGeometry={workspace.latestMassing?.parcel_geometry ?? null}
          workspaceBuildings={workspaceBuildings}
          lockedMinGreenRatioPct={
            typeof conditionsState?.locked?.conditions?.min_green_ratio_pct === "number" &&
            Number.isFinite(conditionsState.locked.conditions.min_green_ratio_pct)
              ? conditionsState.locked.conditions.min_green_ratio_pct
              : null
          }
          lockedParkingPer100m2={
            typeof conditionsState?.locked?.conditions?.parking_per_100m2 === "number" &&
            Number.isFinite(conditionsState.locked.conditions.parking_per_100m2)
              ? conditionsState.locked.conditions.parking_per_100m2
              : null
          }
          gradingResult={gradingResult}
          onGradingResult={setGradingResult}
          undergroundResult={undergroundResult}
          onUndergroundResult={setUndergroundResult}
          hydrologyResult={hydrologyResult}
          onHydrologyResult={setHydrologyResult}
          windResult={windResult}
          onWindResult={setWindResult}
          municipalResult={municipalResult}
          onMunicipalResult={setMunicipalResult}
          activeOverlaySource={engineeringOverlaySource}
          onSelectOverlaySource={setEngineeringOverlaySource}
          onLocateOverlay={handleLocateOverlay}
        />
      )}
    </div>
  );
}
