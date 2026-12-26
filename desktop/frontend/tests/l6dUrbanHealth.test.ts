import assert from "node:assert/strict";
import test from "node:test";
import {
  buildHealthOverlayLegend,
  detectPiiInPayload,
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
  parseTransitFeedInput,
  parseVitalityInputJson,
  summarizeHealthScorecard,
  vitalityTypologyMeta,
} from "../src/features/harness/healthLogic.ts";
import { color } from "../src/features/harness/overlay.ts";
import type {
  FacilityE2sfcaResponse,
  HealthScorecardGetResponse,
  MorphologyEvolutionResponse,
  TransitIsochroneResponse,
  VitalityTidalResponse,
} from "../src/features/harness/healthClient.ts";

test("C3 honesty formatters strictly emit 数据不足 on missing/non-finite inputs and preserve real zeros", () => {
  for (const missing of [null, undefined, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
    assert.equal(formatHealthMetric(missing), HEALTH_MISSING_LABEL);
    assert.equal(formatHealthPercent(missing), HEALTH_MISSING_LABEL);
    assert.equal(formatHealthAreaKm2(missing), HEALTH_MISSING_LABEL);
    assert.equal(formatHealthMultiplier(missing), HEALTH_MISSING_LABEL);
    assert.equal(formatHealthSignedDelta(missing, " m"), HEALTH_MISSING_LABEL);
  }

  // Genuine numeric 0 / -0 MUST stay 0 (never misclassified as missing)
  assert.equal(formatHealthMetric(0, " 座", 0), "0 座");
  assert.equal(formatHealthMetric(-0, " 座", 0), "0 座");
  assert.equal(formatHealthPercent(0), "0%");
  assert.equal(formatHealthPercent(64.26), "64.3%");
  assert.equal(formatHealthAreaKm2(0), "0 km²");
  assert.equal(formatHealthAreaKm2(12.345), "12.35 km²");
  assert.equal(formatHealthMultiplier(0), "0×");
  assert.equal(formatHealthMultiplier(1.856), "1.86×");

  // Signed deltas preserve sign for morphology drift & coverage changes
  assert.equal(formatHealthSignedDelta(3.456, " m", 2), "+3.46 m");
  assert.equal(formatHealthSignedDelta(-1.24, "%", 1), "-1.2%");
  assert.equal(formatHealthSignedDelta(0, " m", 2), "0 m");
  assert.equal(formatHealthSignedDelta(-0.001, " m", 2), "0 m");
});

test("detectPiiInPayload and parseVitalityInputJson reject all PII identifiers while allowing legitimate aggregate keys", () => {
  // Legitimate aggregated urban vitality payload MUST pass cleanly
  const cleanPayload = {
    columns: ["zone_id", "grid_id", "parcel_id", "period", "count", "hotel_count", "macro_zone"],
    metadata: { project_id: "proj_1", record_id: "rec_1", profile_id: "prof_1", building_id: "b_1" },
    records: [
      { zone_id: "z_north", grid_id: "g_01", period: "morning_peak", count: 420 },
      { zone_id: "z_north", grid_id: "g_01", period: "night", count: 185 },
    ],
  };
  const cleanCheck = detectPiiInPayload(cleanPayload);
  assert.equal(cleanCheck.hasPii, false);
  assert.deepEqual(cleanCheck.offenders, []);

  // Direct, nested, Chinese, camelCase, schema-column, and raw MAC/email PII MUST be caught
  const piiSamples: Array<[string, unknown]> = [
    ["phone key", [{ zone_id: "z1", period: "midday", count: 50, phone: "13800138000" }]],
    ["imsi key", [{ zone_id: "z1", imsi: "460001234567890" }]],
    ["imei key", [{ zone_id: "z1", imei: "356938035643809" }]],
    ["mac_address key", [{ zone_id: "z1", mac_address: "aa:bb:cc:dd:ee:ff" }]],
    ["idCard camelCase", [{ zone_id: "z1", idCard: "110101199001011234" }]],
    ["user_id key", [{ zone_id: "z1", user_id: "u_99" }]],
    ["device_id nested", { metadata: { device_id: "dev_42" }, records: [] }],
    ["Chinese 身份证号", [{ zone_id: "z1", 身份证号: "110101199001011234" }]],
    ["Chinese 手机号", [{ zone_id: "z1", 手机号: "13900001111" }]],
    ["schema columns array", { columns: ["zone_id", "openid", "count"], records: [] }],
    ["raw MAC value", [{ zone_id: "z1", label: "AA:BB:CC:DD:EE:FF" }]],
    ["raw email value", [{ zone_id: "z1", note: "contact alice@example.org" }]],
  ];

  for (const [desc, sample] of piiSamples) {
    const check = detectPiiInPayload(sample);
    assert.equal(check.hasPii, true, `expected PII detection for ${desc}`);
    assert.ok(check.offenders.length > 0, `expected non-empty offenders for ${desc}`);
  }

  // parseVitalityInputJson supports raw record arrays, GeoJSON FeatureCollection/Feature, and full objects
  const parsedArr = parseVitalityInputJson(
    JSON.stringify([
      { zone_id: "z1", period: "morning_peak", count: 100 },
      { zone_id: "z1", period: "night", count: 60 },
    ]),
  );
  assert.equal(parsedArr.error, null);
  assert.equal(parsedArr.piiOffenders.length, 0);
  assert.equal(Array.isArray(parsedArr.records) ? parsedArr.records.length : 0, 2);

  const parsedFc = parseVitalityInputJson(
    JSON.stringify({
      type: "FeatureCollection",
      features: [
        { type: "Feature", properties: { zone_id: "z1", period: "midday", count: 200 }, geometry: null },
      ],
    }),
  );
  assert.equal(parsedFc.error, null);
  assert.equal(parsedFc.piiOffenders.length, 0);
  assert.ok(parsedFc.records && !Array.isArray(parsedFc.records) && parsedFc.records.type === "FeatureCollection");

  const parsedUnrecognized = parseVitalityInputJson(JSON.stringify({ foo: 1 }));
  assert.ok(parsedUnrecognized.error);

  const parsedPii = parseVitalityInputJson(
    JSON.stringify([{ zone_id: "z1", period: "midday", count: 10, mobile: "13800000000" }]),
  );
  assert.equal(parsedPii.error, null);
  assert.ok(parsedPii.piiOffenders.length > 0);

  const parsedBad = parseVitalityInputJson("{invalid json");
  assert.ok(parsedBad.error);

  // Server 400 PII error detector
  assert.equal(isPiiForbiddenError(new Error("PII_COLUMN_FORBIDDEN: mobile not allowed")), true);
  assert.equal(isPiiForbiddenError({ code: "PII_COLUMN_FORBIDDEN", message: "forbidden" }), true);
  assert.equal(isPiiForbiddenError(new Error("NETWORK_TIMEOUT")), false);
});

test("hasNighttimeTransitDesert, vitalityTypologyMeta, healthStatusMeta & category specs behave honestly", () => {
  assert.equal(FACILITY_CATEGORY_OPTIONS.length, 6);

  assert.equal(healthStatusMeta("ok").tone, "ok");
  assert.equal(healthStatusMeta("blocked").tone, "blocked");
  assert.equal(healthStatusMeta("insufficient_data").tone, "insufficient_data");
  assert.equal(healthStatusMeta(null).tone, "insufficient_data");

  const desertByWarn: TransitIsochroneResponse = {
    status: "ok",
    reason_code: "OK",
    missing_inputs: [],
    isochrone_areas_km2: { "15": 1.2, "30": 4.5, "45": 9.8 },
    reach_area_45min_km2: 9.8,
    commute_45min_job_or_area_coverage_pct: 72.0,
    rail_800m_population_or_plot_coverage_pct: 55.0,
    rail_stop_count: 2,
    peak_vs_offpeak_reach_ratio: 0.42,
    warnings: ["NIGHTTIME_TRANSIT_DESERT"],
    disclaimer: "test",
  };
  assert.equal(hasNighttimeTransitDesert(desertByWarn), true);

  const desertByRatio: TransitIsochroneResponse = {
    ...desertByWarn,
    warnings: [],
    peak_vs_offpeak_reach_ratio: 0.38,
  };
  assert.equal(hasNighttimeTransitDesert(desertByRatio), true);

  const healthyNight: TransitIsochroneResponse = {
    ...desertByWarn,
    warnings: [],
    peak_vs_offpeak_reach_ratio: 0.82,
  };
  assert.equal(hasNighttimeTransitDesert(healthyNight), false);

  const missingRatio: TransitIsochroneResponse = {
    ...desertByWarn,
    warnings: [],
    peak_vs_offpeak_reach_ratio: null,
  };
  assert.equal(hasNighttimeTransitDesert(missingRatio), false);

  assert.equal(vitalityTypologyMeta("balanced_all_day").tone, "ok");
  assert.equal(vitalityTypologyMeta("daytime_cbd_hollow_night").tone, "blocked");
  assert.equal(vitalityTypologyMeta("dormitory_tidal_outflow").tone, "insufficient_data");
  assert.equal(vitalityTypologyMeta("chronically_inactive").tone, "neutral");
  assert.equal(vitalityTypologyMeta("transitional_mixed").tone, "neutral");
  assert.equal(vitalityTypologyMeta("transitional_mixed").label, "昼夜过渡混合型");
  assert.equal(vitalityTypologyMeta(null).label, HEALTH_MISSING_LABEL);
  assert.equal(buildHealthOverlayLegend("vitality").some((e) => e.label === "过渡混合区"), true);
});

test("normalizeHealthOverlay ensures non-empty feature_ref for MapLibre fill rendering and builds semantic legends", () => {
  assert.equal(normalizeHealthOverlay(null, "transit"), null);
  assert.equal(normalizeHealthOverlay({ type: "FeatureCollection", features: [] }, "transit"), null);

  const poly = {
    type: "Polygon" as const,
    coordinates: [[[125.32, 43.88], [125.33, 43.88], [125.33, 43.89], [125.32, 43.88]]],
  };
  const pt = { type: "Point" as const, coordinates: [125.325, 43.885] };

  const fc = normalizeHealthOverlay(
    {
      type: "FeatureCollection",
      features: [
        { type: "Feature", geometry: poly, properties: { layer: "transit_isochrone", threshold_min: 15 } },
        { type: "Feature", geometry: pt, properties: { layer: "transit_stop", stop_id: "S_RAIL_1", mode: "rail" } },
      ],
    },
    "transit",
  );
  assert.ok(fc);
  assert.equal(fc.features.length, 2);
  assert.equal(fc.features[0].properties.feature_ref, "transit_1");
  assert.equal(fc.features[1].properties.feature_ref, "S_RAIL_1");
  assert.equal(fc.features[1].properties.mode, "rail");

  for (const src of ["transit", "e2sfca", "vitality", "morphology"] as const) {
    const legend = buildHealthOverlayLegend(src);
    assert.ok(legend.length >= 2, `legend for ${src} should have entries`);
  }
});

test("summarizeHealthScorecard aggregates 4 dimensions honestly and merges live in-session updates", () => {
  const emptySum = summarizeHealthScorecard(null);
  assert.equal(emptySum.completedDimensions, 0);
  assert.equal(emptySum.totalDimensions, 4);
  assert.equal(emptySum.completionPct, 0);
  assert.equal(emptySum.overallTone, "insufficient_data");
  assert.equal(emptySum.missingDimensions.length, 4);

  const okTransit: TransitIsochroneResponse = {
    status: "ok",
    reason_code: "OK",
    missing_inputs: [],
    isochrone_areas_km2: { "15": 1.5, "30": 5.0, "45": 12.4 },
    reach_area_45min_km2: 12.4,
    commute_45min_job_or_area_coverage_pct: 78.5,
    rail_800m_population_or_plot_coverage_pct: 61.0,
    rail_stop_count: 3,
    peak_vs_offpeak_reach_ratio: 0.85,
    warnings: [],
    disclaimer: "d",
  };
  const blockedFacility: FacilityE2sfcaResponse = {
    status: "blocked",
    overall_status: "blocked",
    reason_code: "FACILITY_OVERLOADED",
    evaluated_categories: ["kindergarten"],
    categories: {},
    overloaded_facility_ids: ["kg_1"],
    deficit_parcel_ids: ["p_2"],
    supply_demand_ratio: 0.72,
    additional_capacity_needed: 120,
    violations: [],
    missing_inputs: [],
    disclaimer: "d",
  };
  const insuffVitality: VitalityTidalResponse = {
    status: "insufficient_data",
    reason_code: "INSUFFICIENT_TIME_PERIODS",
    missing_inputs: ["at_least_two_time_periods"],
    observed_periods: ["midday"],
    period_count: 1,
    zone_count: 1,
    district_typology: null,
    district_metrics: {
      tidal_amplitude_ratio: null,
      night_vitality_retention_pct: null,
      diurnal_shannon_entropy: null,
    },
    zones: [],
    hollow_night_zone_ids: [],
    dormitory_zone_ids: [],
    inactive_zone_ids: [],
    warnings: [],
    disclaimer: "d",
  };
  const okVitality: VitalityTidalResponse = {
    ...insuffVitality,
    status: "ok",
    reason_code: "OK",
    missing_inputs: [],
    observed_periods: ["morning_peak", "night"],
    period_count: 2,
    district_typology: "balanced_all_day",
    district_metrics: {
      tidal_amplitude_ratio: 1.35,
      night_vitality_retention_pct: 74.2,
      diurnal_shannon_entropy: 0.91,
    },
  };
  const okMorphology: MorphologyEvolutionResponse = {
    status: "ok",
    reason_code: "OK",
    missing_inputs: [],
    epoch_years: [1995, 2025],
    epoch_count: 2,
    historic_fabric_survival_pct: 68.5,
    demolition_rate_pct: 21.0,
    mean_footprint_coarsening_ratio: 1.42,
    building_coverage_delta_pct: 4.5,
    mean_height_drift_m: 6.2,
    road_intersection_density_delta: -0.8,
    momepy_enriched: true,
    warnings: [],
    disclaimer: "d",
  };

  // Partial scorecard with 1 ok, 1 blocked, 1 insufficient_data (must NOT count insufficient_data as complete!)
  const partialScorecard: HealthScorecardGetResponse = {
    project_id: "p1",
    operator_rev: "l6d-scorecard.v1",
    status: "partial",
    completed_dimensions: 2,
    total_dimensions: 4,
    transit_feed_count: 1,
    transit_isochrone: okTransit,
    facility_e2sfca: blockedFacility,
    vitality_tidal: insuffVitality,
    morphology_epoch_count: 1,
    morphology_epochs: [],
    morphology_evolution: null,
    missing_dimensions: ["vitality_tidal", "morphology_evolution"],
    disclaimer: "d",
  };

  const partialSum = summarizeHealthScorecard(partialScorecard);
  assert.equal(partialSum.completedDimensions, 2);
  assert.equal(partialSum.completionPct, 50);
  assert.equal(partialSum.overallTone, "blocked");
  assert.deepEqual(partialSum.missingDimensions, ["vitality_tidal", "morphology_evolution"]);

  // Merging live ok results for all 4 dimensions yields 100% ok
  const fullOkSum = summarizeHealthScorecard(partialScorecard, {
    transit: okTransit,
    e2sfca: { ...blockedFacility, status: "ok", overall_status: "ok", overloaded_facility_ids: [], deficit_parcel_ids: [] },
    vitality: okVitality,
    morphology: okMorphology,
  });
  assert.equal(fullOkSum.completedDimensions, 4);
  assert.equal(fullOkSum.completionPct, 100);
  assert.equal(fullOkSum.overallTone, "ok");
  assert.deepEqual(fullOkSum.missingDimensions, []);
});

test("overlay color() renders exact distinct semantic RGB colors for ALL 10 L6-D urban health layers before generic fallbacks", () => {
  const poly = {
    type: "Polygon" as const,
    coordinates: [[[125.32, 43.88], [125.33, 43.88], [125.33, 43.89], [125.32, 43.88]]],
  };
  const pt = { type: "Point" as const, coordinates: [125.325, 43.885] };
  const mkPoly = (props: Record<string, unknown>) => ({
    type: "Feature" as const,
    geometry: poly,
    properties: { feature_ref: "h1", ...props },
  });
  const mkPt = (props: Record<string, unknown>) => ({
    type: "Feature" as const,
    geometry: pt,
    properties: { feature_ref: "h2", ...props },
  });

  // 1. transit_isochrone (15m / 30m / 45m+ / missing null fallback)
  assert.deepEqual(color(mkPoly({ layer: "transit_isochrone", threshold_min: 15 }), "", false).slice(0, 3), [2, 132, 199]);
  assert.deepEqual(color(mkPoly({ layer: "transit_isochrone", threshold_min: 30 }), "", false).slice(0, 3), [14, 165, 233]);
  assert.deepEqual(color(mkPoly({ layer: "transit_isochrone", threshold_min: 45 }), "", false).slice(0, 3), [56, 189, 248]);
  assert.deepEqual(color(mkPoly({ layer: "transit_isochrone", threshold_min: null }), "", false).slice(0, 3), [56, 189, 248]);
  assert.deepEqual(color(mkPoly({ layer: "transit_isochrone" }), "", false).slice(0, 3), [56, 189, 248]);
  assert.deepEqual(color(mkPoly({ layer: "transit_isochrone", threshold_min: 15 }), "", true).slice(0, 3), [2, 132, 199]);

  // 2. transit_stop (rail / brt / bus-other)
  assert.deepEqual(color(mkPt({ layer: "transit_stop", mode: "rail" }), "", false).slice(0, 3), [79, 70, 229]);
  assert.deepEqual(color(mkPt({ layer: "transit_stop", mode: "brt" }), "", false).slice(0, 3), [8, 145, 178]);
  assert.deepEqual(color(mkPt({ layer: "transit_stop", mode: "bus" }), "", false).slice(0, 3), [100, 116, 139]);

  // 3. e2sfca_deficit (even with status="blocked" must NOT fall back to generic [191,44,88])
  assert.deepEqual(color(mkPoly({ layer: "e2sfca_deficit", status: "blocked" }), "", false).slice(0, 3), [234, 88, 12]);
  assert.deepEqual(color(mkPoly({ layer: "e2sfca_deficit", status: "blocked" }), "", true).slice(0, 3), [234, 88, 12]);

  // 4. facility_overloaded
  assert.deepEqual(color(mkPt({ layer: "facility_overloaded", status: "blocked" }), "", false).slice(0, 3), [220, 38, 38]);

  // 5. facility_adequate
  assert.deepEqual(color(mkPt({ layer: "facility_adequate", status: "ok" }), "", false).slice(0, 3), [22, 163, 74]);

  // 6. vitality_tidal_zone (4 typologies + fallback)
  assert.deepEqual(
    color(mkPoly({ layer: "vitality_tidal_zone", typology: "balanced_all_day", status: "ok" }), "", true).slice(0, 3),
    [22, 163, 74],
  );
  assert.deepEqual(
    color(mkPoly({ layer: "vitality_tidal_zone", typology: "daytime_cbd_hollow_night", status: "blocked" }), "", true).slice(0, 3),
    [220, 38, 38],
  );
  assert.deepEqual(
    color(mkPoly({ layer: "vitality_tidal_zone", typology: "dormitory_tidal_outflow" }), "", true).slice(0, 3),
    [217, 119, 6],
  );
  assert.deepEqual(
    color(mkPoly({ layer: "vitality_tidal_zone", typology: "chronically_inactive" }), "", true).slice(0, 3),
    [100, 116, 139],
  );
  assert.deepEqual(
    color(mkPoly({ layer: "vitality_tidal_zone", typology: "mixed_other" }), "", true).slice(0, 3),
    [124, 58, 237],
  );

  // 7-10. Multi-epoch morphology evolution layers
  assert.deepEqual(color(mkPoly({ layer: "epoch_persisted" }), "", true).slice(0, 3), [5, 150, 105]);
  assert.deepEqual(color(mkPoly({ layer: "epoch_modified" }), "", true).slice(0, 3), [217, 119, 6]);
  assert.deepEqual(color(mkPoly({ layer: "epoch_demolished" }), "", true).slice(0, 3), [220, 38, 38]);
  assert.deepEqual(color(mkPoly({ layer: "epoch_newly_built" }), "", true).slice(0, 3), [37, 99, 235]);
});

test("parseTransitFeedInput and parseEpochYear validate transit schedules, GTFS base64, and historic epoch years", () => {
  const emptyFeed = parseTransitFeedInput("");
  assert.equal(emptyFeed.error, null);
  assert.equal(emptyFeed.transit_network, undefined);
  assert.equal(emptyFeed.gtfs_zip_base64, undefined);

  const jsonFeed = parseTransitFeedInput('{"stops":[],"lines":[]}');
  assert.equal(jsonFeed.error, null);
  assert.deepEqual(jsonFeed.transit_network, { stops: [], lines: [] });

  const zipFeed = parseTransitFeedInput("", "UEsDBAoAAAAAA");
  assert.equal(zipFeed.error, null);
  assert.equal(zipFeed.gtfs_zip_base64, "UEsDBAoAAAAAA");

  const b64Feed = parseTransitFeedInput("UEsDBAoAAAAAABBBBBBBBB==");
  assert.equal(b64Feed.error, null);
  assert.equal(b64Feed.gtfs_zip_base64, "UEsDBAoAAAAAABBBBBBBBB==");

  const badFeed = parseTransitFeedInput("not json and not valid!");
  assert.ok(badFeed.error);

  assert.deepEqual(parseEpochYear("1995"), { year: 1995, error: null });
  assert.deepEqual(parseEpochYear("2025"), { year: 2025, error: null });
  assert.ok(parseEpochYear("").error);
  assert.ok(parseEpochYear("1799").error);
  assert.ok(parseEpochYear("2025.5").error);
  assert.ok(parseEpochYear("2101").error);
});
