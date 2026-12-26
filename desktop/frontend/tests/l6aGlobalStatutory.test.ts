import assert from "node:assert/strict";
import test from "node:test";
import {
  buildPlanningConditionsPayload,
  BUILDING_SENSITIVITY_LABELS,
  CONDITION_FIELD_LABELS,
  conditionsRecordToForm,
  EMPTY_CONDITIONS_FORM,
  extractGlobalRegulationsOverlay,
  extractSunlightFireOverlay,
  formatConditionsLockBadge,
  formatOffsiteSunlightDelta,
  formatOperatorMetricValue,
  GLOBAL_SOLAR_DAY_OPTIONS,
  normalizePlanningSubTab,
  PLANNING_SOLVER_TABS,
  summarizeGlobalRegulations,
} from "../src/features/harness/l4Logic.ts";
import { color } from "../src/features/harness/overlay.ts";
import type {
  GlobalRegulationEvaluateResponse,
  OffsiteSunlightRow,
  PlanningConditionsRecord,
  SunlightFireResponse,
} from "../src/features/harness/planningClient.ts";

test("PLANNING_SOLVER_TABS exposes at least 5 tabs with all L6-A tabs intact and normalizePlanningSubTab handles global regulation aliases", () => {
  assert.ok(PLANNING_SOLVER_TABS.length >= 5);
  assert.deepEqual(PLANNING_SOLVER_TABS.slice(0, 5), [
    ["sunlight_fire", "日照与消防"],
    ["three_lines", "三区三线"],
    ["district_fabric", "多地块肌理"],
    ["rural_village", "乡村与村庄"],
    ["global_regulations", "全球法规与规划条件"],
  ]);

  assert.equal(normalizePlanningSubTab("sunlight_fire"), "sunlight_fire");
  assert.equal(normalizePlanningSubTab("three_lines"), "three_lines");
  assert.equal(normalizePlanningSubTab("district_fabric"), "district_fabric");
  assert.equal(normalizePlanningSubTab("rural_village"), "rural_village");
  assert.equal(normalizePlanningSubTab("global_regulations"), "global_regulations");
  assert.equal(normalizePlanningSubTab("regulations"), "global_regulations");
  assert.equal(normalizePlanningSubTab("conditions"), "global_regulations");
  assert.equal(normalizePlanningSubTab("invalid_tab"), null);
  assert.equal(normalizePlanningSubTab(undefined), null);
});

test("GLOBAL_SOLAR_DAY_OPTIONS and BUILDING_SENSITIVITY_LABELS expose complete global statutory metadata", () => {
  assert.deepEqual(GLOBAL_SOLAR_DAY_OPTIONS, [
    ["dahan", "大寒日 (北半球 1月20日)"],
    ["dongzhi", "冬至日 (北半球 12月21日)"],
    ["winter_solstice_south", "南半球冬至 (6月21日·正北向)"],
    ["equinox", "春/秋分日 (EN 17037 / BRE)"],
  ]);

  assert.deepEqual(BUILDING_SENSITIVITY_LABELS, {
    residential: "住宅",
    special_sensitive: "托幼/医院/养老 (冬至3h)",
    commercial_exempt: "商业/办公 (豁免受照)",
  });
});

test("formatOffsiteSunlightDelta formats before/after hours honestly without substituting 0 for nulls", () => {
  const blockedUnverified: OffsiteSunlightRow = {
    building_id: "ctx_b1",
    name: "北侧现状楼",
    sensitivity: "residential",
    use_verified: false,
    baseline_hours: 3.5,
    post_hours: 1.5,
    delta_hours: -2.0,
    required_hours: 2.0,
    standard_day_evaluated: "dahan",
    violation_type: "drops_below_standard",
    status: "blocked",
  };
  const r1 = formatOffsiteSunlightDelta(blockedUnverified);
  assert.equal(r1.summary, "3.50h → 1.50h");
  assert.equal(r1.isBlocked, true);
  assert.equal(r1.unverifiedBadge, "疑似住宅（待核）");
  assert.ok(r1.violationLabel && r1.violationLabel.length > 0);

  const okVerified: OffsiteSunlightRow = {
    building_id: "ctx_b2",
    name: "东侧商业楼",
    sensitivity: "commercial_exempt",
    use_verified: true,
    baseline_hours: 4.25,
    post_hours: 3.0,
    delta_hours: -1.25,
    required_hours: 0,
    violation_type: null,
    status: "ok",
  };
  const r2 = formatOffsiteSunlightDelta(okVerified);
  assert.equal(r2.summary, "4.25h → 3.00h");
  assert.equal(r2.isBlocked, false);
  assert.equal(r2.unverifiedBadge, null);
  assert.equal(r2.violationLabel, null);

  const missingHours: OffsiteSunlightRow = {
    building_id: "ctx_b3",
    sensitivity: "special_sensitive",
    use_verified: true,
    baseline_hours: null,
    post_hours: null,
    required_hours: 3.0,
    violation_type: null,
    status: "insufficient_data",
  };
  const r3 = formatOffsiteSunlightDelta(missingHours);
  assert.equal(r3.summary, "数据不足 → 数据不足");
  assert.equal(r3.isBlocked, false);
  assert.ok(!r3.summary.includes("0.00h"));

  // Exact backend uppercase violation_type codes
  assert.equal(
    formatOffsiteSunlightDelta({ ...blockedUnverified, violation_type: "NEWLY_SUBSTANDARD" }).violationLabel,
    "新增跌破法定日照标准",
  );
  assert.equal(
    formatOffsiteSunlightDelta({ ...blockedUnverified, violation_type: "WORSENED_EXISTING_SUBSTANDARD" }).violationLabel,
    "恶化既有不达标建筑日照",
  );
  assert.equal(
    formatOffsiteSunlightDelta({
      ...blockedUnverified,
      status: "insufficient_data",
      violation_type: "UNVERIFIED_IMPACTED_CONTEXT",
    }).violationLabel,
    "受新增阴影影响但现状用途未核实",
  );
});

test("summarizeGlobalRegulations resolves backend *_count keys, short keys, and operator_results fallback", () => {
  // Real backend shape from evaluate_global_regulations()
  const backendLong: GlobalRegulationEvaluateResponse = {
    status: "blocked",
    reason_code: "SLANT_PLANE_BREACH",
    pack_id: "jp_bsa",
    summary: {
      total_operators: 9,
      ok_count: 6,
      blocked_count: 2,
      insufficient_data_count: 1,
    },
    operator_results: [],
  };
  assert.deepEqual(summarizeGlobalRegulations(backendLong), {
    total: 9,
    ok: 6,
    blocked: 2,
    insufficient_data: 1,
  });

  // Short router alias shape
  const shortAlias: GlobalRegulationEvaluateResponse = {
    status: "ok",
    reason_code: "OK",
    pack_id: "cn_gb50180",
    summary: { total: 9, ok: 8, blocked: 0, insufficient_data: 1 },
    operator_results: [],
  };
  assert.deepEqual(summarizeGlobalRegulations(shortAlias), {
    total: 9,
    ok: 8,
    blocked: 0,
    insufficient_data: 1,
  });

  // Missing summary falls back to counting operator_results statuses (never silent 0)
  const fallbackOnly: GlobalRegulationEvaluateResponse = {
    status: "blocked",
    reason_code: "MIXED",
    pack_id: "de_bauo",
    operator_results: [
      { operator_id: "OP1", title: "退界", status: "ok" },
      { operator_id: "OP2", title: "斜线", status: "blocked" },
      { operator_id: "OP3", title: "间距", status: "blocked" },
      { operator_id: "OP4", title: "绿地率", status: "insufficient_data" },
    ],
  };
  assert.deepEqual(summarizeGlobalRegulations(fallbackOnly), {
    total: 4,
    ok: 1,
    blocked: 2,
    insufficient_data: 1,
  });
});

test("formatConditionsLockBadge distinguishes locked, draft-only, and unlocked states", () => {
  const lockedRec: PlanningConditionsRecord = {
    revision: 2,
    status: "locked",
    conditions: { max_far: 2.2 },
    provenance: [],
    conditions_digest: "a".repeat(64),
    locked_by: "human_ui",
    note: "人工审定锁定",
    created_at: "2026-12-25T00:00:00Z",
  };
  const draftRec: PlanningConditionsRecord = {
    revision: 3,
    status: "draft",
    conditions: { max_far: 3.0 },
    provenance: [],
    conditions_digest: "b".repeat(64),
    locked_by: null,
    note: "本地抽取草案",
    created_at: "2026-12-25T00:10:00Z",
  };

  assert.deepEqual(formatConditionsLockBadge(lockedRec, null), {
    tone: "ok",
    label: "已锁定生效",
  });
  // Locked takes precedence even when a newer draft exists
  assert.deepEqual(formatConditionsLockBadge(lockedRec, draftRec), {
    tone: "ok",
    label: "已锁定生效",
  });
  assert.deepEqual(formatConditionsLockBadge(null, draftRec), {
    tone: "warn",
    label: "待人工审定草案",
  });
  assert.deepEqual(formatConditionsLockBadge(null, null), {
    tone: "neutral",
    label: "未锁定",
  });
});

test("extractGlobalRegulationsOverlay and extractSunlightFireOverlay normalize L6-A geometries", () => {
  assert.equal(extractGlobalRegulationsOverlay(null), null);

  const emptyEval: GlobalRegulationEvaluateResponse = {
    status: "ok",
    reason_code: "OK",
    pack_id: "cn_gb50180",
    summary: { total: 9, ok: 9, blocked: 0, insufficient_data: 0 },
    operator_results: [],
    overlay_geojson: { type: "FeatureCollection", features: [] },
  };
  assert.equal(extractGlobalRegulationsOverlay(emptyEval), null);

  const poly = {
    type: "Polygon" as const,
    coordinates: [[[104.08, 30.66], [104.081, 30.66], [104.081, 30.661], [104.08, 30.66]]],
  };
  const withOverlay: GlobalRegulationEvaluateResponse = {
    status: "blocked",
    reason_code: "SLANT_PLANE_BREACH",
    pack_id: "jp_bsa",
    pack_title_zh: "日本建筑基准法斜线规则包",
    summary: { total: 9, ok: 7, blocked: 1, insufficient_data: 1 },
    operator_results: [
      { operator_id: "OP1", title: "斜线包络限高", status: "blocked", reason_code: "SLANT_PLANE_BREACH" },
    ],
    overlay_geojson: {
      type: "FeatureCollection",
      features: [
        { type: "Feature", geometry: poly, properties: { layer: "slant_plane_breach", status: "blocked" } },
      ],
    },
  };
  const fc = extractGlobalRegulationsOverlay(withOverlay);
  assert.ok(fc);
  assert.equal(fc.features.length, 1);
  assert.equal(fc.features[0].properties?.feature_ref, "global_reg_1");
  assert.equal(fc.features[0].properties?.layer, "slant_plane_breach");

  // SunlightFireResponse fallback picks up fire_rescue_pad.pad_geojson when overlay_geojson is omitted
  const sunFirePadOnly: SunlightFireResponse = {
    operator_rev: "l6a-sunfire.v2",
    analysis_crs: "EPSG:32648",
    status: "blocked",
    reason_code: "FIRE_RESCUE_PAD_BLOCKED",
    site_latitude_deg: 30.67,
    standard_day: "dahan",
    solar_declination_deg: -20.1,
    effective_window: "08:00-16:00",
    required_hours: 2.0,
    noon_solar_altitude_deg: 39.2,
    noon_shadow_factor: 1.23,
    sunlight: { status: "ok", passed_count: 1, blocked_count: 0, min_sunshine_hours: 3.0, buildings: [] },
    fire_separation: { status: "ok", checked_pairs: 0, violation_count: 0, violations: [] },
    fire_lane: { status: "ok", min_perimeter_clearance_m: 4.5, required_width_m: 4.0, turning_pad_required_m: 15, turning_pad_ok: true },
    fire_rescue_pad: {
      status: "blocked",
      applicable_highrise_count: 1,
      passed_count: 0,
      blocked_count: 1,
      pad_geojson: {
        type: "FeatureCollection",
        features: [{ type: "Feature", geometry: poly, properties: { building_id: "tower_1", status: "blocked" } }],
      },
    },
    disclaimer: "程序校核提示",
  };
  const sfOverlay = extractSunlightFireOverlay(sunFirePadOnly);
  assert.ok(sfOverlay);
  assert.equal(sfOverlay.features.length, 1);
  assert.equal(sfOverlay.features[0].properties?.layer, "fire_rescue_pad");
  assert.equal(sfOverlay.features[0].properties?.feature_ref, "tower_1");
});

test("overlay color() maps L6-A fire rescue pad and statutory breach layers accurately", () => {
  const poly = {
    type: "Polygon" as const,
    coordinates: [[[116.4, 39.9], [116.401, 39.9], [116.401, 39.901], [116.4, 39.9]]],
  };
  const mk = (props: Record<string, unknown>) => ({
    type: "Feature" as const,
    geometry: poly,
    properties: { feature_ref: "f1", ...props },
  });

  // fire_rescue_pad ok -> emerald
  assert.deepEqual(color(mk({ layer: "fire_rescue_pad", status: "ok" }), "", true), [36, 138, 61, 72]);
  assert.deepEqual(color(mk({ layer: "fire_rescue_pad", status: "ok" }), "", false), [36, 138, 61, 235]);

  // fire_rescue_pad blocked -> crimson
  assert.deepEqual(color(mk({ layer: "fire_rescue_pad", status: "blocked" }), "", true), [215, 0, 21, 95]);
  assert.deepEqual(color(mk({ layer: "fire_rescue_pad", status: "blocked" }), "", false), [215, 0, 21, 245]);

  // Statutory breach layers (including real OP1/OP3/OP9 backend layer names) -> crimson
  for (const layer of [
    "slant_plane_breach",
    "shadow_isochrone",
    "setback_deficit",
    "offsite_sunlight_blocked",
    "setback_violation",
    "separation_violation",
    "abstand_violation",
    "slope_setback_violation",
  ]) {
    assert.deepEqual(color(mk({ layer }), "", true), [215, 0, 21, 95], `expected crimson fill for ${layer}`);
    assert.deepEqual(color(mk({ layer }), "", false), [215, 0, 21, 245], `expected crimson stroke for ${layer}`);
    assert.deepEqual(
      color(mk({ kind: layer }), "", false),
      [215, 0, 21, 245],
      `expected crimson stroke for kind=${layer}`,
    );
  }
});

test("conditions form helpers preserve 0, convert blanks to null, preserve extraConditions, and validate min_far <= max_far", () => {
  assert.equal(CONDITION_FIELD_LABELS.max_far, "容积率上限");
  assert.equal(CONDITION_FIELD_LABELS.landuse_code, "用地性质代码");
  assert.deepEqual(EMPTY_CONDITIONS_FORM, {
    landuse_code: "",
    max_far: "",
    min_far: "",
    max_density_pct: "",
    min_green_ratio_pct: "",
    max_height_m: "",
    min_setback_m: "",
    parking_per_100m2: "",
  });

  // conditionsRecordToForm preserves real 0 and maps null/undefined/NaN to ""
  assert.deepEqual(conditionsRecordToForm(null), EMPTY_CONDITIONS_FORM);
  assert.deepEqual(
    conditionsRecordToForm({
      landuse_code: "R21",
      max_far: 2.2,
      min_far: null,
      max_density_pct: 32.5,
      min_green_ratio_pct: 0,
      max_height_m: Number.NaN,
      min_setback_m: 0,
      parking_per_100m2: 0,
    }),
    {
      landuse_code: "R21",
      max_far: "2.2",
      min_far: "",
      max_density_pct: "32.5",
      min_green_ratio_pct: "0",
      max_height_m: "",
      min_setback_m: "0",
      parking_per_100m2: "0",
    },
  );

  // buildPlanningConditionsPayload preserves 0, converts blanks to null, uppercases landuse_code, keeps extraConditions
  const built = buildPlanningConditionsPayload(
    {
      landuse_code: "  r21 ",
      max_far: "2.2",
      min_far: "1.0",
      max_density_pct: "",
      min_green_ratio_pct: "0",
      max_height_m: "24",
      min_setback_m: "0",
      parking_per_100m2: "0",
    },
    {
      required_facilities_m2: { kindergarten_m2: 3200 },
      is_old_city_renewal: true,
    },
  );
  assert.equal(built.error, null);
  assert.deepEqual(built.conditions, {
    required_facilities_m2: { kindergarten_m2: 3200 },
    is_old_city_renewal: true,
    landuse_code: "R21",
    max_far: 2.2,
    min_far: 1.0,
    max_density_pct: null,
    min_green_ratio_pct: 0,
    max_height_m: 24,
    min_setback_m: 0,
    parking_per_100m2: 0,
  });

  // Rejects min_far > max_far
  const badFarOrder = buildPlanningConditionsPayload({
    ...EMPTY_CONDITIONS_FORM,
    min_far: "3.0",
    max_far: "2.2",
  });
  assert.equal(badFarOrder.conditions, null);
  assert.ok(badFarOrder.error && /min_far|下限/.test(badFarOrder.error));

  // Accepts min_far === max_far
  const equalFar = buildPlanningConditionsPayload({
    ...EMPTY_CONDITIONS_FORM,
    min_far: "2.0",
    max_far: "2.0",
  });
  assert.equal(equalFar.error, null);
  assert.equal(equalFar.conditions?.min_far, 2.0);
  assert.equal(equalFar.conditions?.max_far, 2.0);

  // Rejects non-numeric text
  const invalidNum = buildPlanningConditionsPayload({
    ...EMPTY_CONDITIONS_FORM,
    max_height_m: "abc",
  });
  assert.equal(invalidNum.conditions, null);
  assert.ok(invalidNum.error && invalidNum.error.includes("建筑限高"));

  // formatOperatorMetricValue never converts null/undefined/NaN to 0 and preserves real 0
  assert.equal(formatOperatorMetricValue(null), "数据不足");
  assert.equal(formatOperatorMetricValue(undefined), "数据不足");
  assert.equal(formatOperatorMetricValue(Number.NaN), "数据不足");
  assert.equal(formatOperatorMetricValue(""), "数据不足");
  assert.equal(formatOperatorMetricValue(0), "0");
  assert.equal(formatOperatorMetricValue(12.345), "12.35");
  assert.equal(formatOperatorMetricValue(true), "是");
  assert.equal(formatOperatorMetricValue(false), "否");
  assert.equal(formatOperatorMetricValue("R21"), "R21");
  assert.equal(formatOperatorMetricValue({ nested: 1 }), "");
});
