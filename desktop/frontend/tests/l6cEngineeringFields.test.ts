import assert from "node:assert/strict";
import test from "node:test";
import {
  extractEngineeringFieldsOverlay,
  faiVentilationTierMeta,
  formatEarthworkVolumeM3,
  formatUtilityLoad,
  normalizePlanningSubTab,
  PLANNING_SOLVER_TABS,
  soilCoverCreditBadge,
  undergroundStatusSummary,
} from "../src/features/harness/l4Logic.ts";
import { color } from "../src/features/harness/overlay.ts";
import type {
  UndergroundSpaceResponse,
  VerticalGradingResponse,
} from "../src/features/harness/engineeringClient.ts";

test("PLANNING_SOLVER_TABS exposes 7th L6-C engineering tab and normalizePlanningSubTab resolves all L6-C aliases", () => {
  assert.equal(PLANNING_SOLVER_TABS.length, 7);
  assert.deepEqual(PLANNING_SOLVER_TABS[6], ["engineering_fields", "竖向地下与市政物理场"]);

  for (const alias of [
    "engineering_fields",
    "engineering",
    "vertical_grading",
    "underground_space",
    "spatial_fields",
    "spatial_hydrology",
    "wind_ventilation",
    "municipal_capacity",
  ]) {
    assert.equal(
      normalizePlanningSubTab(alias),
      "engineering_fields",
      `alias ${alias} should resolve to engineering_fields`,
    );
  }
  assert.equal(normalizePlanningSubTab("unknown_l6c_tab"), null);
});

test("formatEarthworkVolumeM3 formats cut/fill volumes accurately and strictly obeys C3 honesty on missing values", () => {
  assert.equal(formatEarthworkVolumeM3(12345.6), "12,345.6 m³");
  assert.equal(formatEarthworkVolumeM3(-450.24), "-450.2 m³");
  assert.equal(formatEarthworkVolumeM3(0), "0.0 m³");
  assert.equal(formatEarthworkVolumeM3(-0), "0.0 m³");
  assert.equal(formatEarthworkVolumeM3(9876543.21), "9,876,543.2 m³");

  // Missing / non-finite values MUST return "数据不足" and NEVER substitute 0
  assert.equal(formatEarthworkVolumeM3(null), "数据不足");
  assert.equal(formatEarthworkVolumeM3(undefined), "数据不足");
  assert.equal(formatEarthworkVolumeM3(Number.NaN), "数据不足");
  assert.equal(formatEarthworkVolumeM3(Number.POSITIVE_INFINITY), "数据不足");
  assert.equal(formatEarthworkVolumeM3(Number.NEGATIVE_INFINITY), "数据不足");
});

test("soilCoverCreditBadge and undergroundStatusSummary reflect soil-cover discount tiers and L6-A locked floor breaches", () => {
  const shallow = soilCoverCreditBadge(0.5, 0.0);
  assert.equal(shallow.tone, "blocked");
  assert.match(shallow.label, /0%|不计/);

  const midLow = soilCoverCreditBadge(1.0, 0.5);
  assert.equal(midLow.tone, "insufficient_data");
  assert.match(midLow.label, /50%/);

  const midHigh = soilCoverCreditBadge(2.0, 0.7);
  assert.equal(midHigh.tone, "ok");
  assert.match(midHigh.label, /70%/);

  const full = soilCoverCreditBadge(3.2, 1.0);
  assert.equal(full.tone, "ok");
  assert.match(full.label, /100%|全额/);

  // Depth-only derivation when explicit credit is omitted
  assert.equal(soilCoverCreditBadge(0.4, null).tone, "blocked");
  assert.equal(soilCoverCreditBadge(3.0, null).tone, "ok");

  // Missing both depth and credit -> insufficient_data
  const missing = soilCoverCreditBadge(null, null);
  assert.equal(missing.tone, "insufficient_data");
  assert.match(missing.label, /数据不足/);

  const blockedRes: UndergroundSpaceResponse = {
    operator_rev: "l6c-underground-space.v1",
    status: "blocked",
    overall_status: "blocked",
    reason_code: "UNDERGROUND_ERODED_GREEN_RATIO",
    green_audit: {
      status: "blocked",
      reason_code: "UNDERGROUND_ERODED_GREEN_RATIO",
      effective_green_ratio_pct: 22.5,
      target_min_green_ratio_pct: 35.0,
      soil_cover_depth_m: 0.5,
      soil_cover_credit: 0.0,
      basement_shrink_m2_needed: 1250.5,
      min_soil_depth_m_needed: 1.5,
    },
    parking_audit: {
      status: "ok",
      reason_code: "OK",
      required_levels: 2,
      max_basement_levels: 3,
      stalls_per_floor: 180,
      required_parking_spaces: 300,
    },
  };
  const sumBlocked = undergroundStatusSummary(blockedRes);
  assert.equal(sumBlocked.tone, "blocked");
  assert.match(sumBlocked.detail, /22\.5/);
  assert.match(sumBlocked.detail, /35/);
  assert.match(sumBlocked.detail, /1,250\.5|1250\.5/);

  const okRes: UndergroundSpaceResponse = {
    operator_rev: "l6c-underground-space.v1",
    status: "ok",
    overall_status: "ok",
    reason_code: "OK",
    green_audit: {
      status: "ok",
      reason_code: "OK",
      effective_green_ratio_pct: 36.4,
      target_min_green_ratio_pct: 35.0,
      soil_cover_depth_m: 2.0,
      soil_cover_credit: 0.7,
    },
    parking_audit: {
      status: "ok",
      reason_code: "OK",
      required_levels: 2,
      max_basement_levels: 3,
      stalls_per_floor: 180,
      required_parking_spaces: 300,
    },
  };
  const sumOk = undergroundStatusSummary(okRes);
  assert.equal(sumOk.tone, "ok");

  const sumEmpty = undergroundStatusSummary(null);
  assert.equal(sumEmpty.tone, "insufficient_data");
});

test("faiVentilationTierMeta maps QX/T 437-2018 tiers and numeric FAI fallback honestly", () => {
  const smooth = faiVentilationTierMeta("smooth", 0.22);
  assert.equal(smooth.tone, "ok");
  assert.equal(smooth.badge, "SMOOTH");

  const moderate = faiVentilationTierMeta("moderate", 0.41);
  assert.equal(moderate.tone, "insufficient_data");
  assert.equal(moderate.badge, "MODERATE");

  const blocked = faiVentilationTierMeta("wind_blocking", 0.68);
  assert.equal(blocked.tone, "blocked");
  assert.equal(blocked.badge, "WIND_BLOCKING");

  // Numeric fallback when tier string is null
  assert.equal(faiVentilationTierMeta(null, 0.31).tone, "ok");
  assert.equal(faiVentilationTierMeta(null, 0.45).tone, "insufficient_data");
  assert.equal(faiVentilationTierMeta(null, 0.55).tone, "blocked");

  // Missing both -> insufficient_data
  const missing = faiVentilationTierMeta(null, null);
  assert.equal(missing.tone, "insufficient_data");
  assert.equal(missing.badge, "INSUFFICIENT_DATA");
});

test("formatUtilityLoad enforces strict C3 honesty without ever substituting 0 for missing metrics", () => {
  assert.equal(formatUtilityLoad(null, "m³/d"), "数据不足（未实测）");
  assert.equal(formatUtilityLoad(undefined, "kW"), "数据不足（未实测）");
  assert.equal(formatUtilityLoad(Number.NaN, "MW"), "数据不足（未实测）");
  assert.equal(formatUtilityLoad(Number.POSITIVE_INFINITY, "kW"), "数据不足（未实测）");

  // Real 0 is preserved honestly
  assert.equal(formatUtilityLoad(0, "MW"), "0 MW");
  assert.equal(formatUtilityLoad(1250.567, "m³/d"), "1,250.57 m³/d");
  assert.equal(formatUtilityLoad(3.4567, "MW", 3), "3.457 MW");
});

test("extractEngineeringFieldsOverlay normalizes L6-C GeoJSON collections and guarantees feature_ref", () => {
  assert.equal(extractEngineeringFieldsOverlay(null), null);

  const poly = {
    type: "Polygon" as const,
    coordinates: [[[125.32, 43.88], [125.321, 43.88], [125.321, 43.881], [125.32, 43.88]]],
  };
  const gradingRes: VerticalGradingResponse = {
    operator_rev: "l6c-vertical-grading.v1",
    status: "ok",
    reason_code: "OK",
    overlay_geojson: {
      type: "FeatureCollection",
      features: [
        { type: "Feature", geometry: poly, properties: { layer: "cut_zone", pad_id: "pad_1" } },
        { type: "Feature", geometry: poly, properties: { layer: "fill_zone" } },
      ],
    },
  };

  const fc = extractEngineeringFieldsOverlay(gradingRes.overlay_geojson, "grading");
  assert.ok(fc);
  assert.equal(fc.features.length, 2);
  assert.ok(String(fc.features[0].properties?.feature_ref || "").length > 0);
  assert.equal(fc.features[1].properties?.feature_ref, "grading_2");
});

test("overlay color() styles ALL 13 real L6-C backend layers distinctly including tier-based fai_wind_cell", () => {
  const poly = {
    type: "Polygon" as const,
    coordinates: [[[125.32, 43.88], [125.321, 43.88], [125.321, 43.881], [125.32, 43.88]]],
  };
  const line = {
    type: "LineString" as const,
    coordinates: [[125.32, 43.88], [125.322, 43.882]],
  };
  const mkPoly = (props: Record<string, unknown>) => ({
    type: "Feature" as const,
    geometry: poly,
    properties: { feature_ref: "f1", ...props },
  });
  const mkLine = (props: Record<string, unknown>) => ({
    type: "Feature" as const,
    geometry: line,
    properties: { feature_ref: "f2", ...props },
  });

  const genericDefault = [90, 74, 201];

  // All 13 real L6-C layers must have explicit semantic colors (never fall through to generic purple)
  const all13Layers = [
    "cut_zone",
    "fill_zone",
    "steep_road_violation",
    "high_retaining_wall",
    "basement_envelope",
    "over_slab_green_zone",
    "natural_soil_zone",
    "tod_concourse",
    "inundation_hotspot",
    "runoff_flow_path",
    "fai_wind_cell",
    "ventilation_corridor",
    "nimby_buffer_conflict",
  ];
  for (const layer of all13Layers) {
    const stroke = color(mkPoly({ layer }), "", false);
    const fill = color(mkPoly({ layer }), "", true);
    assert.notDeepEqual(stroke.slice(0, 3), genericDefault, `${layer} stroke must not be generic fallback`);
    assert.notDeepEqual(fill.slice(0, 3), genericDefault, `${layer} fill must not be generic fallback`);
  }

  // Grading cut vs fill must be visually distinct (amber/orange vs sky/blue)
  const cutRgb = color(mkPoly({ layer: "cut_zone" }), "", false).slice(0, 3);
  const fillRgb = color(mkPoly({ layer: "fill_zone" }), "", false).slice(0, 3);
  assert.notDeepEqual(cutRgb, fillRgb);
  assert.ok(cutRgb[0] > cutRgb[2], "cut_zone should be warm amber/orange");
  assert.ok(fillRgb[2] > fillRgb[0], "fill_zone should be cool sky/blue");

  // Hard violation layers -> crimson
  for (const crimsonLayer of ["steep_road_violation", "high_retaining_wall", "nimby_buffer_conflict"]) {
    assert.deepEqual(color(mkLine({ layer: crimsonLayer }), "", false), [215, 0, 21, 245], `${crimsonLayer} stroke must be crimson`);
    assert.deepEqual(color(mkPoly({ layer: crimsonLayer }), "", true), [215, 0, 21, 95], `${crimsonLayer} fill must be crimson`);
  }

  // Underground layers distinct from one another and aligned with renderer.py hues
  assert.deepEqual(color(mkPoly({ layer: "basement_envelope" }), "", false), [15, 118, 110, 235]);
  assert.deepEqual(color(mkPoly({ layer: "basement_envelope" }), "", true), [15, 118, 110, 74]);
  assert.deepEqual(color(mkPoly({ layer: "tod_concourse" }), "", false), [124, 58, 237, 240]);
  assert.deepEqual(color(mkPoly({ layer: "tod_concourse" }), "", true), [124, 58, 237, 84]);
  const ugRgbs = new Set(
    ["basement_envelope", "over_slab_green_zone", "natural_soil_zone", "tod_concourse"].map((layer) =>
      color(mkPoly({ layer }), "", false).slice(0, 3).join(","),
    ),
  );
  assert.equal(ugRgbs.size, 4, "all 4 underground layers should have distinct RGB colors");

  // Hydrology: inundation_hotspot severity-split (crimson for high/blocked vs sky-blue for low/moderate) + runoff_flow_path
  const hotspotHighRgb = color(mkPoly({ layer: "inundation_hotspot", severity: "high" }), "", false).slice(0, 3);
  const hotspotBlockedSevRgb = color(mkPoly({ layer: "inundation_hotspot", severity: "blocked" }), "", false).slice(0, 3);
  const hotspotBlockedStatusRgb = color(mkPoly({ layer: "inundation_hotspot", status: "blocked" }), "", false).slice(0, 3);
  const hotspotModRgb = color(mkPoly({ layer: "inundation_hotspot", severity: "moderate" }), "", false).slice(0, 3);
  const hotspotDefaultRgb = color(mkPoly({ layer: "inundation_hotspot" }), "", false).slice(0, 3);
  const flowRgb = color(mkLine({ layer: "runoff_flow_path" }), "", false).slice(0, 3);
  assert.deepEqual(hotspotHighRgb, [190, 18, 60], "high severity inundation_hotspot must be crimson");
  assert.deepEqual(hotspotBlockedSevRgb, [190, 18, 60], "blocked severity inundation_hotspot must be crimson");
  assert.deepEqual(hotspotBlockedStatusRgb, [190, 18, 60], "blocked status inundation_hotspot must be crimson");
  assert.deepEqual(hotspotModRgb, [2, 132, 199], "moderate inundation_hotspot must be sky-blue");
  assert.deepEqual(hotspotDefaultRgb, [2, 132, 199], "default/low inundation_hotspot must be sky-blue");
  assert.ok(flowRgb[2] > 150, "runoff_flow_path should be cyan/blue");

  // FAI wind cells: 3 distinct tier colors via p.tier AND numeric p.fai fallback
  const faiSmooth = color(mkPoly({ layer: "fai_wind_cell", tier: "smooth", fai: 0.2 }), "", true);
  const faiModerate = color(mkPoly({ layer: "fai_wind_cell", tier: "moderate", fai: 0.42 }), "", true);
  const faiBlocking = color(mkPoly({ layer: "fai_wind_cell", tier: "wind_blocking", fai: 0.65 }), "", true);
  assert.notDeepEqual(faiSmooth.slice(0, 3), faiModerate.slice(0, 3));
  assert.notDeepEqual(faiModerate.slice(0, 3), faiBlocking.slice(0, 3));
  assert.notDeepEqual(faiSmooth.slice(0, 3), faiBlocking.slice(0, 3));
  assert.deepEqual(faiBlocking.slice(0, 3), [215, 0, 21], "wind_blocking cell must be crimson");

  // Numeric p.fai fallback without p.tier
  assert.deepEqual(color(mkPoly({ layer: "fai_wind_cell", fai: 0.62 }), "", true), faiBlocking);
  assert.deepEqual(color(mkPoly({ layer: "fai_wind_cell", fai: 0.4 }), "", true), faiModerate);
  assert.deepEqual(color(mkPoly({ layer: "fai_wind_cell", fai: 0.15 }), "", true), faiSmooth);

  // Ventilation corridor -> vibrant cyan/blue
  const corrColor = color(mkLine({ layer: "ventilation_corridor" }), "", false);
  assert.ok(corrColor[2] > 180 && corrColor[1] > 140, "ventilation_corridor should be vibrant cyan/blue");
});
