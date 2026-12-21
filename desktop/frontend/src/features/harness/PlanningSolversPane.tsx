import { useCallback, useEffect, useMemo, useState } from "react";
import type { Map as MapLibre } from "maplibre-gl";
import { Crosshair, Plus, RefreshCw, Trash2 } from "lucide-react";
import type { Project } from "./contract";
import { locateOverlay, type HarnessOverlay } from "./overlay";
import { button, card, hint, input, insetCard, Options, primary, row, section, statTile } from "./HarnessControls";
import { listS4Parcels, type S4ParcelItem } from "./s4Client";
import { parseOptionalNumber } from "./sp2Logic";
import {
  listRuralVillagePlans,
  solveDistrictFabric,
  solveRuralVillagePlan,
  solveSunlightAndFire,
  solveThreeLines,
  type ClimateZone,
  type DistrictFabricResponse,
  type PlanningSolverStatus,
  type RuralHomesteadInput,
  type RuralVillageResponse,
  type RuralVillageSavedPlan,
  type StandardSolarDay,
  type SunlightFireResponse,
  type ThreeLinesProjectType,
  type ThreeLinesResponse,
  type VillageCategory,
} from "./planningClient";
import {
  describeThreeLinesCheck,
  extractBuildingsFromWorkspace,
  extractDistrictFabricOverlay,
  extractParcelsForPlanning,
  extractRuralVillageOverlay,
  extractSunlightFireOverlay,
  extractThreeLinesOverlay,
  formatDuplicateHouseholds,
  formatL4Metric,
  formatL4Percent,
  normalizePlanningSubTab,
  parseOptionalGeoJson,
  PLANNING_SOLVER_TABS,
  RURAL_FACILITY_CHECKLIST_ITEMS,
  solverStatusLabel,
  solverStatusTone,
  VILLAGE_CATEGORY_LABELS,
  VILLAGE_CATEGORY_RULES,
  type PlanningSolverTab,
} from "./l4Logic";
import type { HarnessWorkspaceState } from "./workspaceState";

const STATUS_BADGE: Record<PlanningSolverStatus, string> = {
  ok: "bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] text-[var(--status-ok,#248a3d)]",
  blocked: "bg-[var(--status-err-tint,rgba(215,0,21,0.09))] text-[var(--status-err,#d70015)]",
  insufficient_data: "bg-[var(--status-warn-tint,rgba(178,80,0,0.10))] text-[var(--status-warn,#b25000)]",
};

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
  const [parcels, setParcels] = useState<S4ParcelItem[]>([]);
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

  // Honor external subtab jump (e.g. CommandPalette)
  useEffect(() => {
    const target = normalizePlanningSubTab(initialSubTab);
    if (target) setSubTab(target);
  }, [initialSubTab, launchNonce]);

  const loadRuralPlans = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const res = await listRuralVillagePlans(project.project, 30, signal);
        if (!signal?.aborted) {
          setSavedPlans(Array.isArray(res?.items) ? res.items : []);
        }
      } catch {
        // Rural list may be empty or backend still initializing
      }
    },
    [project.project],
  );

  // Load real project parcels + persisted rural plans when this pane mounts
  useEffect(() => {
    const ctrl = new AbortController();
    listS4Parcels(project.project, ctrl.signal)
      .then((res) => {
        if (!ctrl.signal.aborted) {
          setParcels(Array.isArray(res?.parcels) ? res.parcels : []);
        }
      })
      .catch(() => {
        // Project may rely directly on workspace DuckDB buildings/layers
      });
    void loadRuralPlans(ctrl.signal);
    return () => ctrl.abort();
  }, [project.project, loadRuralPlans]);

  const workspaceBuildings = useMemo(() => extractBuildingsFromWorkspace(workspace), [workspace]);
  const planningParcels = useMemo(() => extractParcelsForPlanning(parcels, workspace), [parcels, workspace]);

  const activeOverlayFc = useMemo(() => {
    if (subTab === "sunlight_fire") return extractSunlightFireOverlay(sunFireResult);
    if (subTab === "three_lines") return extractThreeLinesOverlay(threeLinesResult);
    if (subTab === "district_fabric") return extractDistrictFabricOverlay(fabricResult);
    return extractRuralVillageOverlay(ruralResult);
  }, [subTab, sunFireResult, threeLinesResult, fabricResult, ruralResult]);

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
    setBusy("正在计算日照阴影与消防间距");
    setError("");
    setNotice("");
    try {
      const reqHours = parseOptionalNumber(requiredHoursStr);
      const laneW = parseOptionalNumber(fireLaneWidthStr);
      const res = await solveSunlightAndFire({
        project_id: project.project,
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
        persist: true,
      });
      setSunFireResult(res);
      setPickedRef("");
      setNotice(`日照与消防校核完成（CRS ${res.analysis_crs || "自动"}）。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "日照与消防校核失败");
    } finally {
      setBusy("");
    }
  };

  // ② Run Three Lines
  const handleRunThreeLines = async () => {
    setBusy("正在校核三区三线与用地兼容性");
    setError("");
    setNotice("");
    const farm = parseOptionalGeoJson(farmlandGeoText);
    const eco = parseOptionalGeoJson(ecoGeoText);
    const udb = parseOptionalGeoJson(udbGeoText);
    const parseErr = farm.error || eco.error || udb.error;
    if (parseErr) {
      setError(parseErr);
      setBusy("");
      return;
    }
    try {
      const redlineLayers: Record<string, Record<string, unknown>> = {};
      if (farm.value) redlineLayers.permanent_farmland = farm.value;
      if (eco.value) redlineLayers.ecological_redline = eco.value;
      if (udb.value) redlineLayers.urban_development_boundary = udb.value;

      const res = await solveThreeLines({
        project_id: project.project,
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
      });
      setThreeLinesResult(res);
      setPickedRef("");
      setNotice(`三区三线校核完成（共校核 ${res.parcel_count} 个地块）。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "三区三线合规校验失败");
    } finally {
      setBusy("");
    }
  };

  // ③ Run District Fabric
  const handleRunDistrictFabric = async () => {
    setBusy("正在计算多地块肌理与公服容量");
    setError("");
    setNotice("");
    try {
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
          setBusy("");
          return;
        }
        viewCorridor = {
          viewpoint: [vLon, vLat, vEye],
          landmark: [lLon, lLat, lH],
          corridor_width_m: cW,
        };
      }

      const res = await solveDistrictFabric({
        project_id: project.project,
        ...(planningParcels.length > 0 ? { parcels: planningParcels } : {}),
        ...(workspaceBuildings.length > 0 ? { buildings: workspaceBuildings } : {}),
        view_corridor: viewCorridor,
        population: pop ?? null,
        proposed_parking_spaces: park != null ? Math.round(park) : null,
        include_workspace_context: true,
        persist: true,
      });
      setFabricResult(res);
      setPickedRef("");
      setNotice(`片区多地块评估完成（${res.summary?.parcel_count ?? 0} 个地块）。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "多地块肌理与容量评估失败");
    } finally {
      setBusy("");
    }
  };

  // ④ Run Rural & Village Plan
  const handleRunRuralVillage = async () => {
    const trimmedName = villageName.trim() || `${project.project}_村庄规划`;
    setBusy("正在校核并保存村庄规划方案");
    setError("");
    setNotice("");
    const vb = parseOptionalGeoJson(villageBoundaryText);
    if (vb.error) {
      setError(vb.error);
      setBusy("");
      return;
    }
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

      const res = await solveRuralVillagePlan({
        project_id: project.project,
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
      });
      setRuralResult(res);
      setPickedRef("");
      setNotice(`村庄规划校核完成${res.plan_id ? `（已持久化 ${res.plan_id}）` : ""}。`);
      await loadRuralPlans();
      if (registerTree && res.tree_node_id) {
        onTreeUpdated?.();
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "乡村与村庄规划校核失败");
    } finally {
      setBusy("");
    }
  };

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

      <Options<PlanningSolverTab>
        label="专业求解器模块"
        value={subTab}
        items={PLANNING_SOLVER_TABS}
        change={(next) => {
          setError("");
          setNotice("");
          setSubTab(next);
        }}
      />

      {busy && <p className="text-xs font-medium text-[var(--accent,#0071e3)]" role="status">{busy}…</p>}
      {notice && !error && <p className="rounded-[var(--radius-control,7px)] bg-[var(--status-ok-tint,rgba(36,138,61,0.10))] px-2.5 py-1.5 text-[11px] font-medium text-[var(--status-ok,#248a3d)]" role="status">{notice}</p>}
      {error && <p className="rounded-[var(--radius-control,7px)] bg-[var(--status-err-tint,rgba(215,0,21,0.09))] px-2.5 py-1.5 text-[11px] text-[var(--status-err,#d70015)]" role="alert">{error}</p>}

      {/* ① Sunlight & Fire */}
      {subTab === "sunlight_fire" && (
        <div className="space-y-2.5" data-testid="solver-panel-sunlight-fire">
          <div className={card}>
            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className={hint}>节气标准 (GB 50180)</span>
                <select
                  aria-label="日照节气标准"
                  className={input}
                  value={standardDay}
                  onChange={(e) => setStandardDay(e.currentTarget.value as StandardSolarDay)}
                >
                  <option value="dahan">大寒日（08:00-16:00 · 2.0h）</option>
                  <option value="dongzhi">冬至日（09:00-15:00 · 1.0h）</option>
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
                  placeholder={standardDay === "dahan" ? "默认 2.0" : "默认 1.0"}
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
                  <Crosshair size={13} /> 定位图斑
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
                      {sunFireResult.fire_separation?.violation_count ?? 0} 处 / {formatL4Metric(sunFireResult.fire_lane?.min_perimeter_clearance_m, " m", 1)}
                    </dd>
                  </div>
                </dl>
                <p className={hint}>
                  消防回车场要求：{formatL4Metric(sunFireResult.fire_lane?.turning_pad_required_m, "m", 0)} × {formatL4Metric(sunFireResult.fire_lane?.turning_pad_required_m, "m", 0)} · 状态：{solverStatusLabel(sunFireResult.fire_lane?.status)}
                </p>
              </div>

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
        <div className="space-y-2.5" data-testid="solver-panel-three-lines">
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
            <details className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
              <summary className="cursor-pointer text-[11px] font-medium text-[var(--label-primary,#1d1d1f)]">
                附加法定红线图层 GeoJSON（可选，缺失时诚实标数据不足）
              </summary>
              <div className="mt-2 space-y-2">
                <label className="block space-y-1">
                  <span className={hint}>永久基本农田图层 GeoJSON</span>
                  <textarea
                    rows={2}
                    aria-label="永久基本农田图层 GeoJSON"
                    placeholder='{"type":"FeatureCollection","features":[...]}'
                    className={input + " font-mono text-[11px]"}
                    value={farmlandGeoText}
                    onChange={(e) => setFarmlandGeoText(e.currentTarget.value)}
                  />
                </label>
                <label className="block space-y-1">
                  <span className={hint}>生态保护红线图层 GeoJSON</span>
                  <textarea
                    rows={2}
                    aria-label="生态保护红线图层 GeoJSON"
                    placeholder='{"type":"FeatureCollection","features":[...]}'
                    className={input + " font-mono text-[11px]"}
                    value={ecoGeoText}
                    onChange={(e) => setEcoGeoText(e.currentTarget.value)}
                  />
                </label>
                <label className="block space-y-1">
                  <span className={hint}>城镇开发边界图层 GeoJSON</span>
                  <textarea
                    rows={2}
                    aria-label="城镇开发边界图层 GeoJSON"
                    placeholder='{"type":"FeatureCollection","features":[...]}'
                    className={input + " font-mono text-[11px]"}
                    value={udbGeoText}
                    onChange={(e) => setUdbGeoText(e.currentTarget.value)}
                  />
                </label>
              </div>
            </details>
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
                  <Crosshair size={13} /> 定位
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
                  核查地块 {threeLinesResult.landuse_compatibility?.checked_parcels ?? 0} 个 · 阻断冲突 {threeLinesResult.landuse_compatibility?.conflict_count ?? 0} 处 · 预警 {threeLinesResult.landuse_compatibility?.warning_count ?? 0} 处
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
        <div className="space-y-2.5" data-testid="solver-panel-district-fabric">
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
                  <Crosshair size={13} /> 定位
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
                      {formatL4Percent(fabricResult.street_wall?.continuity_ratio, true, 1)}（道路 {fabricResult.street_wall?.road_count ?? 0} 条）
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
                  <p className={hint}>视廊穿透建筑：{fabricResult.view_corridor?.intrusion_count ?? 0} 栋。</p>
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
        <div className="space-y-2.5" data-testid="solver-panel-rural-village">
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
                  <Plus size={12} /> 新增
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
                    <Trash2 size={12} />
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

            <details className="rounded-[8px] border border-[var(--sep-hairline,rgba(0,0,0,0.08))] bg-[var(--surface-canvas,#f5f5f7)] p-2">
              <summary className="cursor-pointer text-[11px] font-medium">村庄建设边界 GeoJSON（可选）</summary>
              <textarea
                rows={2}
                aria-label="村庄建设边界 GeoJSON"
                placeholder='{"type":"Polygon","coordinates":[[...]]}'
                className={input + " mt-1.5 font-mono text-[11px]"}
                value={villageBoundaryText}
                onChange={(e) => setVillageBoundaryText(e.currentTarget.value)}
              />
            </details>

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
                onClick={() => void loadRuralPlans()}
              >
                <RefreshCw size={13} /> 刷新列表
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
    </div>
  );
}
