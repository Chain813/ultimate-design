import assert from "node:assert/strict";
import test from "node:test";
import {
  canCancelPipelineRun,
  canResumePipelineRun,
  computeHarnessPanelWidth,
  createStoreLaunchRequest,
  describeThreeLinesCheck,
  extractBuildingsFromWorkspace,
  extractDistrictFabricOverlay,
  extractParcelsForPlanning,
  extractRuralVillageOverlay,
  extractSunlightFireOverlay,
  extractThreeLinesOverlay,
  formatCnyCost,
  formatDuplicateHouseholds,
  formatFetchErrorMessage,
  formatHonestCount,
  formatL4Metric,
  formatL4Percent,
  formatTokenCount,
  isIgnorableFetchError,
  normalizePlanningOverlay,
  normalizePlanningSubTab,
  parseOptionalGeoJson,
  pipelineDisplayLabel,
  pipelineStatusLabel,
  PROVIDER_MODE_LABELS,
  providerModeLabel,
  RURAL_FACILITY_CHECKLIST_ITEMS,
  solverStatusLabel,
  solverStatusTone,
  VILLAGE_CATEGORY_LABELS,
  VILLAGE_CATEGORY_RULES,
} from "../src/features/harness/l4Logic.ts";
import { color } from "../src/features/harness/overlay.ts";
import {
  emptyWorkspaceState,
  getWorkstationTitle,
  WORKSTATION_CORE_TABS,
  WORKSTATION_TAB_GROUPS,
} from "../src/features/harness/workspaceState.ts";
import type { S4ComparisonResponse, S4ParcelItem } from "../src/features/harness/s4Client.ts";
import type {
  DistrictFabricResponse,
  RuralVillageResponse,
  SunlightFireResponse,
  ThreeLinesResponse,
} from "../src/features/harness/planningClient.ts";

test("L4 honest formatters never turn null/undefined/NaN into 0 and preserve real 0", () => {
  assert.equal(formatL4Metric(null, " h"), "数据不足");
  assert.equal(formatL4Metric(undefined, " m"), "数据不足");
  assert.equal(formatL4Metric(Number.NaN, " ㎡"), "数据不足");
  assert.equal(formatL4Metric(Number.POSITIVE_INFINITY, " m"), "数据不足");
  assert.equal(formatL4Metric(0, " h", 2), "0 h");
  assert.equal(formatL4Metric(2.256, " h", 2), "2.26 h");

  assert.equal(formatL4Percent(null), "数据不足");
  assert.equal(formatL4Percent(0, true), "0%");
  assert.equal(formatL4Percent(0.625, true, 1), "62.5%");
  assert.equal(formatL4Percent(34.56, false, 1), "34.6%");

  assert.equal(formatCnyCost(null), "未计费");
  assert.equal(formatCnyCost(0), "¥0.0000");
  assert.equal(formatCnyCost(0.012458), "¥0.0125");

  assert.equal(formatTokenCount(null), "未统计");
  assert.equal(formatTokenCount(0), "0");
});

test("pipeline status labels, checkpoint resume/cancel predicates, and provider mode labels", () => {
  assert.equal(pipelineStatusLabel("paused"), "已暂停（检查点）");
  assert.equal(pipelineStatusLabel("completed"), "已完成");
  assert.equal(pipelineStatusLabel("running"), "执行中");
  assert.equal(pipelineStatusLabel("cancelled"), "已取消");
  assert.equal(pipelineStatusLabel("failed"), "执行异常");
  assert.equal(pipelineStatusLabel("skipped"), "已跳过");

  assert.equal(canResumePipelineRun("paused"), true);
  assert.equal(canResumePipelineRun("interrupted"), true);
  assert.equal(canResumePipelineRun("completed"), false);
  assert.equal(canResumePipelineRun("cancelled"), false);
  assert.equal(canResumePipelineRun("running"), false);

  assert.equal(canCancelPipelineRun("paused"), true);
  assert.equal(canCancelPipelineRun("running"), true);
  assert.equal(canCancelPipelineRun("completed"), false);
  assert.equal(canCancelPipelineRun("cancelled"), false);

  assert.equal(providerModeLabel("auto"), PROVIDER_MODE_LABELS.auto);
  assert.equal(providerModeLabel("deepseek"), "DeepSeek 直连");
  assert.equal(providerModeLabel("urbandraw_relay"), "UrbanDraw 云端中继");
  assert.equal(providerModeLabel("ollama_local"), "本地 Ollama（离线）");
  assert.equal(providerModeLabel(null), "未指定");

  assert.equal(pipelineDisplayLabel("urban_renewal_full"), "城市更新全流程编排");
  assert.equal(pipelineDisplayLabel("parcel_massing_compliance"), "地块体块与规范校核");
  assert.equal(pipelineDisplayLabel("rural_village_plan"), "多规合一村庄规划");
  assert.equal(pipelineDisplayLabel("custom_1", "自定义研究"), "自定义研究");
});

test("three-lines missing-layer display stays strictly insufficient_data and never reports ok or 0", () => {
  const missing = describeThreeLinesCheck(
    { status: "insufficient_data", reason_code: "MISSING_REDLINE_LAYER", overlap_area_m2: null },
    "永久基本农田",
  );
  assert.equal(missing.status, "insufficient_data");
  assert.equal(missing.statusText, "数据不足");
  assert.match(missing.detail, /数据不足|缺失/);
  assert.doesNotMatch(missing.detail, /0 ㎡/);

  const blocked = describeThreeLinesCheck(
    { status: "blocked", reason_code: "ENCROACH_PERMANENT_FARMLAND", overlap_area_m2: 128.4 },
    "永久基本农田",
  );
  assert.equal(blocked.status, "blocked");
  assert.match(blocked.detail, /128\.4 ㎡/);

  const exempt = describeThreeLinesCheck(
    { status: "ok", reason_code: "EXEMPT_RURAL_VILLAGE", outside_area_m2: 0, exempt: true },
    "城镇开发边界",
  );
  assert.equal(exempt.status, "ok");
  assert.match(exempt.statusText, /豁免/);
});

test("planning solver overlays guarantee non-empty feature_ref for native MapLibre rendering", () => {
  const sunFire: SunlightFireResponse = {
    operator_rev: "l4-sunfire.v1",
    analysis_crs: "EPSG:32650",
    status: "blocked",
    reason_code: "SUNLIGHT_AND_FIRE_VIOLATION",
    site_latitude_deg: 39.9,
    standard_day: "dahan",
    solar_declination_deg: -20.1,
    effective_window: "08:00-16:00",
    required_hours: 2.0,
    noon_solar_altitude_deg: 30.0,
    noon_shadow_factor: 1.73,
    sunlight: {
      status: "blocked",
      passed_count: 0,
      blocked_count: 1,
      min_sunshine_hours: 0.75,
      buildings: [],
      shadow_geojson: {
        type: "FeatureCollection",
        features: [{
          type: "Feature",
          geometry: { type: "Polygon", coordinates: [[[116.4, 39.9], [116.401, 39.9], [116.401, 39.901], [116.4, 39.9]]] },
          properties: { building_id: "b1" },
        }],
      },
    },
    fire_separation: {
      status: "blocked",
      checked_pairs: 1,
      violation_count: 1,
      violations: [],
      conflict_geojson: {
        type: "FeatureCollection",
        features: [{
          type: "Feature",
          geometry: { type: "LineString", coordinates: [[116.4, 39.9], [116.4001, 39.9]] },
          properties: {},
        }],
      },
    },
    fire_lane: { status: "ok", min_perimeter_clearance_m: 4.5, required_width_m: 4.0, turning_pad_required_m: 15, turning_pad_ok: true },
    disclaimer: "程序校核提示",
  };
  const merged = extractSunlightFireOverlay(sunFire);
  assert.ok(merged);
  assert.equal(merged.features.length, 2);
  assert.equal(merged.features[0].properties?.feature_ref, "b1");
  assert.equal(merged.features[0].properties?.kind, "shadow");
  assert.equal(merged.features[1].properties?.feature_ref, "fire_conflict_1");
  assert.equal(merged.features[1].properties?.status, "blocked");

  const threeLines: ThreeLinesResponse = {
    operator_rev: "l4-three-lines.v1",
    analysis_crs: "EPSG:32650",
    status: "blocked",
    reason_code: "ENCROACH_ECOLOGICAL_REDLINE",
    parcel_count: 1,
    checks: {
      permanent_farmland: { status: "insufficient_data", reason_code: "MISSING_LAYER", overlap_area_m2: null },
      ecological_redline: {
        status: "blocked",
        reason_code: "ENCROACH_ECOLOGICAL_REDLINE",
        overlap_area_m2: 45,
        overlap_geojson: {
          type: "FeatureCollection",
          features: [{
            type: "Feature",
            geometry: { type: "Polygon", coordinates: [[[116.4, 39.9], [116.401, 39.9], [116.401, 39.901], [116.4, 39.9]]] },
            properties: {},
          }],
        },
      },
      urban_development_boundary: { status: "insufficient_data", reason_code: "MISSING_LAYER", outside_area_m2: null },
    },
    landuse_compatibility: { status: "ok", checked_parcels: 1, conflict_count: 0, warning_count: 0, conflicts: [] },
    disclaimer: "程序校核提示",
  };
  const tlFc = extractThreeLinesOverlay(threeLines);
  assert.ok(tlFc);
  assert.equal(tlFc.features[0].properties?.feature_ref, "eco_overlap_1");

  const fabric: DistrictFabricResponse = {
    operator_rev: "l4-fabric.v1",
    analysis_crs: "EPSG:32650",
    status: "insufficient_data",
    reason_code: "MISSING_POPULATION",
    summary: { parcel_count: 2, total_site_area_m2: 12000, union_site_area_m2: 12000, total_gfa_m2: 24000, total_footprint_m2: 3600, weighted_far: 2.0, weighted_building_density_pct: 30 },
    parcels: [],
    street_wall: { status: "ok", continuity_ratio: 0.72, occupied_frontage_m: 144, total_frontage_m: 200, road_count: 2 },
    view_corridor: {
      status: "ok",
      intrusion_count: 0,
      max_intrusion_m: 0,
      intrusions: [],
      corridor_geojson: {
        type: "FeatureCollection",
        features: [{ type: "Feature", geometry: { type: "LineString", coordinates: [[116.4, 39.9], [116.41, 39.91]] }, properties: {} }],
      },
    },
    transport: { spaces_required: 240, proposed_parking_spaces: null, parking_deficit: null, peak_hour_person_trips: 500, peak_hour_pcu: 150 },
    public_facilities: { status: "insufficient_data", population: null },
    disclaimer: "程序校核提示",
  };
  const fabFc = extractDistrictFabricOverlay(fabric);
  assert.ok(fabFc);
  assert.equal(fabFc.features[0].properties?.kind, "view_corridor");

  const rural: RuralVillageResponse = {
    operator_rev: "l4-rural.v1",
    analysis_crs: "EPSG:32650",
    status: "ok",
    reason_code: "OK",
    village_name: "青山村",
    village_category: "tese_baohu",
    village_category_label: "特色保护类",
    homestead_check: { status: "ok", homestead_count: 1, new_homestead_count: 0, homestead_cap_m2: 160, max_floors: 3, max_height_m: 10, max_homestead_footprint_m2: 120, duplicate_households: [], violations: [] },
    farmland_balance: { status: "ok", occupied_farmland_m2: 0, supplemented_farmland_m2: 0, net_balance_m2: 0, occupied_permanent_farmland_m2: 0, violations: [] },
    collective_commercial: { status: "ok", area_m2: null, village_construction_area_m2: null, ratio_pct: null, max_ratio_pct: null },
    facilities_checklist: { status: "ok", completed_count: 5, total_count: 5, missing_items: [] },
    violations: [],
    overlay_geojson: null,
    disclaimer: "程序校核提示",
  };
  assert.equal(extractRuralVillageOverlay(rural), null);
  assert.equal(normalizePlanningOverlay({ type: "FeatureCollection", features: [] }), null);
  assert.equal(VILLAGE_CATEGORY_LABELS.banqian_chebing, "搬迁撤并类");
  assert.match(VILLAGE_CATEGORY_RULES.tese_baohu, /10m/);
});

test("workspace extraction preserves real parcels and S4 massing without hardcoded city defaults", () => {
  const ws = emptyWorkspaceState();
  assert.deepEqual(extractBuildingsFromWorkspace(ws), []);
  const parcel: S4ParcelItem = {
    parcel_ref: "plot_909",
    plot_id: "909",
    name: "海口实测地块",
    source: "plots",
    area_m2: 8000,
    defaults: { max_far: 1.8, max_density_pct: 30, max_height_m: 24, min_setback_m: 6 },
    geometry: { type: "Polygon", coordinates: [[[110.32, 20.04], [110.321, 20.04], [110.321, 20.041], [110.32, 20.04]]] },
  };
  const comp = {
    parcel_ref: "plot_909",
    variant_a: {
      variant_id: "A",
      metrics: { far: 1.65, total_gfa_m2: 13200, footprint_area_m2: 2200, building_density_pct: 27.5, max_height_m: 21.6 },
      features: {
        type: "FeatureCollection",
        features: [{
          type: "Feature",
          properties: { feature_ref: "mass_a_1", height_m: 21.6, floors: 6 },
          geometry: parcel.geometry,
        }],
      },
    },
    variant_b: { variant_id: "B", metrics: {}, features: { type: "FeatureCollection", features: [] } },
  } as unknown as S4ComparisonResponse;
  ws.latestMassing = comp;
  ws.latestMassingVariant = "A";

  const bldgs = extractBuildingsFromWorkspace(ws);
  assert.equal(bldgs.length, 1);
  assert.equal(bldgs[0].building_id, "mass_a_1");
  assert.equal(bldgs[0].height_m, 21.6);

  const parcels = extractParcelsForPlanning([parcel], ws);
  assert.equal(parcels.length, 1);
  assert.equal(parcels[0].far, 1.65);
  assert.equal(parcels[0].gfa_m2, 13200);
  assert.equal(parcels[0].name, "海口实测地块");
});

test("store launch request, drawer width, GeoJSON parser, and L4 workstation navigation metadata", () => {
  const req1 = createStoreLaunchRequest("orchestrator", 0);
  assert.deepEqual(req1, { section: "orchestrator", nonce: 1 });
  const req2 = createStoreLaunchRequest("solvers", req1.nonce, "three_lines");
  assert.deepEqual(req2, { section: "solvers", subTab: "three_lines", nonce: 2 });

  assert.equal(normalizePlanningSubTab("sunlight_fire"), "sunlight_fire");
  assert.equal(normalizePlanningSubTab("rural_village"), "rural_village");
  assert.equal(normalizePlanningSubTab("unknown"), null);

  assert.equal(computeHarnessPanelWidth(true, "orchestrator", "wide"), 216);
  assert.equal(computeHarnessPanelWidth(false, "r0", "standard"), 340);
  assert.equal(computeHarnessPanelWidth(false, "solvers", "standard"), 432);
  assert.equal(computeHarnessPanelWidth(false, "solvers", "wide"), 548);

  assert.deepEqual(parseOptionalGeoJson(""), { value: null, error: null });
  assert.equal(parseOptionalGeoJson("{bad").value, null);
  assert.ok(parseOptionalGeoJson("{bad").error);
  assert.equal(parseOptionalGeoJson('{"type":"FeatureCollection","features":[]}').error, null);

  assert.equal(solverStatusTone("ok"), "ok");
  assert.equal(solverStatusTone("blocked"), "blocked");
  assert.equal(solverStatusTone("insufficient_data"), "insufficient_data");
  assert.equal(solverStatusLabel("insufficient_data"), "数据不足");

  assert.equal(WORKSTATION_CORE_TABS.length, 3);
  assert.deepEqual(
    WORKSTATION_CORE_TABS.map(([id]) => id),
    ["orchestrator", "solvers", "modeling"],
  );
  assert.equal(WORKSTATION_TAB_GROUPS.length, 2);
  assert.equal(getWorkstationTitle("orchestrator"), "规划智能体编排总控");
  assert.equal(getWorkstationTitle("solvers"), "法定规划专业求解器");
  assert.equal(getWorkstationTitle("modeling"), "三维建模与 CAD / SketchUp / Blender 联动");
});

test("rural 6-key facility parity, duplicate_households object formatting, and backend overlay semantic colors", () => {
  assert.deepEqual(
    RURAL_FACILITY_CHECKLIST_ITEMS.map(([k]) => k),
    [
      "village_clinic",
      "elderly_daycare",
      "cultural_square",
      "sewage_treatment",
      "waste_sorting_station",
      "drinking_water_safe",
    ],
  );

  const formattedDup = formatDuplicateHouseholds([
    { household_id: "hh_01", homestead_ids: ["hs_1", "hs_2"], count: 2 },
    "hh_02",
  ]);
  assert.equal(formattedDup, "hh_01 2宗 (hs_1/hs_2)、hh_02");
  assert.ok(!formattedDup.includes("[object Object]"));

  const poly = { type: "Polygon" as const, coordinates: [[[116.4, 39.9], [116.401, 39.9], [116.401, 39.901], [116.4, 39.9]]] };
  const mk = (layer: string) => ({ type: "Feature" as const, geometry: poly, properties: { feature_ref: layer, layer } });

  // Shadow -> slate
  assert.deepEqual(color(mk("sunlight_shadow"), "", true), [51, 65, 85, 92]);
  // Encroachments / conflicts / intrusions / outside -> red
  for (const redLayer of [
    "fire_conflict",
    "permanent_farmland_encroachment",
    "ecological_redline_encroachment",
    "outside_urban_dev_boundary",
    "landuse_incompatibility",
    "view_corridor_intrusion",
    "outside_village_boundary",
  ]) {
    assert.deepEqual(color(mk(redLayer), "", false), [215, 0, 21, 245], `expected red for ${redLayer}`);
  }
  // View corridor -> blue
  for (const blueLayer of ["view_corridor_sightline", "view_corridor_zone"]) {
    assert.deepEqual(color(mk(blueLayer), "", false), [0, 113, 227, 225], `expected blue for ${blueLayer}`);
  }
  // Village construction boundary -> green
  assert.deepEqual(color(mk("village_construction_boundary"), "", false), [36, 138, 61, 225]);
});

test("formatHonestCount enforces C3 missing-data honesty while preserving real numeric 0", () => {
  // insufficient_data status ALWAYS renders 数据不足 even if a numeric 0 or positive count is present
  assert.equal(formatHonestCount(0, " 处", "insufficient_data"), "数据不足");
  assert.equal(formatHonestCount(3, " 栋", "insufficient_data"), "数据不足");
  assert.equal(formatHonestCount(0, " 条", "INSUFFICIENT_DATA"), "数据不足");
  assert.equal(formatHonestCount(0, " 对", "insufficient_data", "—"), "—");

  // null / undefined / NaN / Infinity render missingLabel regardless of status
  assert.equal(formatHonestCount(null, " 处", "ok"), "数据不足");
  assert.equal(formatHonestCount(undefined, " 条", "ok"), "数据不足");
  assert.equal(formatHonestCount(Number.NaN, " 对", "ok"), "数据不足");
  assert.equal(formatHonestCount(Number.POSITIVE_INFINITY, " 栋", "ok"), "数据不足");
  assert.equal(formatHonestCount(null, "", undefined, "—"), "—");

  // Genuine numeric 0 and positive counts are preserved when status !== insufficient_data
  assert.equal(formatHonestCount(0, " 处", "ok"), "0 处");
  assert.equal(formatHonestCount(-0, " 条", "ok"), "0 条");
  assert.equal(formatHonestCount(0, " 对", "blocked"), "0 对");
  assert.equal(formatHonestCount(0, "", undefined, "—"), "0");
  assert.equal(formatHonestCount(4, " 处", "blocked"), "4 处");
  assert.equal(formatHonestCount(12, " 栋", "ok"), "12 栋");
});

test("isIgnorableFetchError ignores AbortError and HTTP 404 while surfacing real 401/403/500/network failures", () => {
  const aborted = new AbortController();
  aborted.abort();
  assert.equal(isIgnorableFetchError(new Error("anything"), aborted.signal), true);

  assert.equal(isIgnorableFetchError(new DOMException("aborted", "AbortError")), true);
  assert.equal(isIgnorableFetchError({ name: "AbortError", message: "The operation was aborted." }), true);
  assert.equal(isIgnorableFetchError({ status: 404, message: "Not Found" }), true);
  assert.equal(isIgnorableFetchError(new Error("404 Not Found")), true);
  assert.equal(isIgnorableFetchError(new Error("Not Found")), true);
  assert.equal(isIgnorableFetchError(new Error("PROJECT_NOT_FOUND")), true);

  // Real auth/server/network errors MUST NOT be swallowed
  assert.equal(isIgnorableFetchError({ status: 401, message: "Unauthorized" }), false);
  assert.equal(isIgnorableFetchError({ status: 403, message: "Forbidden" }), false);
  assert.equal(isIgnorableFetchError({ status: 500, message: "Internal Server Error" }), false);
  assert.equal(isIgnorableFetchError(new Error("401 Unauthorized")), false);
  assert.equal(isIgnorableFetchError(new Error("403 Forbidden")), false);
  assert.equal(isIgnorableFetchError(new Error("500 Internal Server Error")), false);
  assert.equal(isIgnorableFetchError(new TypeError("Failed to fetch")), false);
  assert.equal(isIgnorableFetchError(null), false);

  assert.equal(formatFetchErrorMessage(new Error("500 DB failed"), "读取列表失败"), "读取列表失败：500 DB failed");
  assert.equal(formatFetchErrorMessage(new Error("   "), "读取列表失败"), "读取列表失败");
  assert.equal(formatFetchErrorMessage(null, "读取列表失败"), "读取列表失败");
});
