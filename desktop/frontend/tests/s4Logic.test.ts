import assert from "node:assert/strict";
import test from "node:test";
import { nativeHarnessData } from "../src/features/harness/nativeOverlay.ts";
import {
  describeSelectedMassingFeature,
  formatS4Metric,
  massingLocateFeatures,
  massingOverlayForView,
  metricLight,
  parcelConditionDefaults,
} from "../src/features/harness/s4Logic.ts";
import type { S4ComparisonResponse, S4ParcelItem, S4VariantResult } from "../src/features/harness/s4Client.ts";

const mockVariant = (id: "A" | "B", blocked: boolean): S4VariantResult => ({
  variant_id: id,
  parcel_ref: "plot_101",
  origin: "human",
  operator_rev: "s4-massing.v1",
  analysis_crs: "EPSG:32648",
  status: blocked ? "blocked" : "ok",
  reason_code: blocked ? "R_PLAN_HEIGHT" : "OK",
  params: {
    layout_type: id === "A" ? "courtyard" : "podium_tower",
    orientation_deg: 0,
    setback_m: 6,
    podium_floors: 2,
    main_floors: 5,
    stepped_high_floors: 6,
    floor_height_m: 3.6,
    coverage_target_pct: 30,
    green_open_ratio_pct: 35,
    program_mix: { residential_pct: 50, commercial_pct: 30, public_service_pct: 20 },
    rationale: "ok",
  },
  metrics: {
    site_area_m2: 10000,
    buildable_area_m2: 7500,
    footprint_area_m2: 3000,
    total_gfa_m2: 18000,
    far: 1.8,
    building_density_pct: 30,
    green_ratio_pct: 35,
    max_height_m: blocked ? 30 : 21.6,
    actual_min_setback_m: 6.2,
    protected_conflict_count: 0,
    demolition_ratio_pct: null,
    demolition_status: "insufficient_data",
    volume_count: 1,
  },
  violations: blocked ? [{ rule_id: "R_PLAN_HEIGHT", metric: "max_height_m", actual: 30, limit: 24, message: "超限高" }] : [],
  repair_history: [],
  repair_rounds_used: 0,
  features: {
    type: "FeatureCollection",
    features: [{
      type: "Feature",
      properties: { feature_ref: `mass_${id}`, op: "massing", height_m: blocked ? 30 : 21.6, base_height_m: 0 },
      geometry: { type: "Polygon", coordinates: [[[104.08, 30.67], [104.081, 30.67], [104.081, 30.671], [104.08, 30.671], [104.08, 30.67]]] },
    }],
  },
  disclaimer: "程序校核提示",
});

test("formatS4Metric never turns null into 0 and preserves real 0", () => {
  assert.equal(formatS4Metric(null, "%"), "数据不足");
  assert.equal(formatS4Metric(undefined, "m"), "数据不足");
  assert.equal(formatS4Metric(0, "处", 0), "0处");
  assert.equal(formatS4Metric(1.846, "", 2), "1.85");
});

test("metricLight distinguishes ok, blocked, and insufficient_data", () => {
  const va = mockVariant("A", true);
  assert.equal(metricLight(va, "max_height_m", 30), "blocked");
  assert.equal(metricLight(va, "far", 1.8), "ok");
  assert.equal(metricLight(va, "demolition_ratio_pct", null), "insufficient_data");
});

test("massingOverlayForView swaps base/A/B cleanly and nativeHarnessData preserves 3D height_m", () => {
  const comp: S4ComparisonResponse = {
    status: "ok",
    skill_id: "massing_study",
    operator_rev: "s4-massing.v1",
    parcel_ref: "plot_101",
    parcel_name: "核心地块",
    parcel_geometry: { type: "Polygon", coordinates: [[[104.08, 30.67], [104.082, 30.67], [104.082, 30.672], [104.08, 30.672], [104.08, 30.67]]] },
    conditions: {},
    variant_a: mockVariant("A", true),
    variant_b: mockVariant("B", false),
    delta_b_minus_a: {},
    disclaimer: "程序校核提示",
  };
  const baseFc = massingOverlayForView(comp, "base")!;
  assert.equal(baseFc.features.length, 1);
  const aFc = massingOverlayForView(comp, "A")!;
  assert.equal(aFc.features.length, 2);
  const native = nativeHarnessData({ data: aFc, selected: "", pick: () => {} });
  assert.equal(native.features[0].properties?.height_m, undefined);
  assert.equal(native.features[1].properties?.height_m, 30);
  assert.equal(native.features[1].properties?.base_height_m, 0);
});

test("parcelConditionDefaults reloads per-parcel regulatory defaults when switching parcelRef", () => {
  const parcelB: S4ParcelItem = {
    parcel_ref: "plot_202",
    plot_id: "202",
    name: "滨水地块",
    source: "plots",
    area_m2: 6400,
    defaults: { max_far: 1.4, max_density_pct: 28, max_height_m: 15, min_setback_m: 8 },
    geometry: { type: "Polygon", coordinates: [[[116.4, 39.9], [116.401, 39.9], [116.401, 39.901], [116.4, 39.901], [116.4, 39.9]]] },
  };
  assert.deepEqual(parcelConditionDefaults(parcelB), {
    maxFar: "1.4",
    maxDensity: "28",
    maxHeight: "15",
    minSetback: "8",
  });
  // Missing defaults fall back cleanly without producing "null" or "undefined"
  const sparseParcel: S4ParcelItem = { ...parcelB, defaults: { max_height_m: 18 } };
  assert.deepEqual(parcelConditionDefaults(sparseParcel), {
    maxFar: "2.0",
    maxDensity: "35",
    maxHeight: "18",
    minSetback: "6",
  });
});

test("describeSelectedMassingFeature and massingLocateFeatures resolve clicked volume and parcel geometry", () => {
  const va = mockVariant("A", true);
  va.features.features[0].properties = {
    feature_ref: "mass_A",
    kind: "massing_volume",
    variant_id: "A",
    tier: "tower",
    floors: 8,
    height_m: 30,
    base_height_m: 7.2,
    footprint_m2: 900,
    gfa_m2: 7200,
    setback_m: 6,
  };
  const comp: S4ComparisonResponse = {
    status: "blocked",
    skill_id: "massing_study",
    operator_rev: "s4-massing.v1",
    parcel_ref: "plot_101",
    parcel_name: "核心地块",
    parcel_geometry: { type: "Polygon", coordinates: [[[104.08, 30.67], [104.082, 30.67], [104.082, 30.672], [104.08, 30.672], [104.08, 30.67]]] },
    conditions: {},
    variant_a: va,
    variant_b: mockVariant("B", false),
    delta_b_minus_a: {},
    disclaimer: "",
  };
  const detail = describeSelectedMassingFeature(comp, "A", "mass_A");
  assert.ok(detail);
  assert.equal(detail.title, "塔楼体块");
  assert.equal(detail.heightM, 30);
  assert.equal(detail.floors, 8);
  assert.equal(detail.gfaM2, 7200);

  const parcelOnly: S4ParcelItem = {
    parcel_ref: "plot_202",
    plot_id: "202",
    name: "滨水地块",
    source: "plots",
    area_m2: 6400,
    defaults: {},
    geometry: { type: "Polygon", coordinates: [[[116.4, 39.9], [116.401, 39.9], [116.401, 39.901], [116.4, 39.901], [116.4, 39.9]]] },
  };
  assert.equal(massingLocateFeatures(null, "A", parcelOnly).length, 1);
  assert.equal(massingLocateFeatures(comp, "A", parcelOnly).length, 2);
});
