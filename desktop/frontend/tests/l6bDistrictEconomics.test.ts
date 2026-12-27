import assert from "node:assert/strict";
import test from "node:test";
import {
  buildParcelOwnershipQueryParams,
  extractDistrictRenewalOverlay,
  extractRuralConsolidationOverlay,
  formatBreakEvenFarStatus,
  formatCnyCompact,
  normalizePlanningSubTab,
  OWNERSHIP_CLASS_LABELS,
  parseOptionalGeoJsonList,
  PLANNING_SOLVER_TABS,
  RELOCATION_RISK_META,
} from "../src/features/harness/l4Logic.ts";
import { color } from "../src/features/harness/overlay.ts";
import type {
  CapacityTransferResponse,
  NetworkSubdivisionResponse,
  RuralConsolidationResponse,
} from "../src/features/harness/districtClient.ts";

test("PLANNING_SOLVER_TABS includes 6th L6-B tab and normalizePlanningSubTab resolves all L6-B aliases", () => {
  assert.ok(PLANNING_SOLVER_TABS.length >= 6);
  assert.deepEqual(PLANNING_SOLVER_TABS.slice(0, 5), [
    ["sunlight_fire", "日照与消防"],
    ["three_lines", "三区三线"],
    ["district_fabric", "多地块肌理"],
    ["rural_village", "乡村与村庄"],
    ["global_regulations", "全球法规与规划条件"],
  ]);
  assert.deepEqual(PLANNING_SOLVER_TABS[5], ["district_renewal", "片区统筹与更新算账"]);

  for (const alias of [
    "district_renewal",
    "capacity_transfer",
    "proforma",
    "renewal_proforma",
    "ownership",
    "network_subdivision",
  ]) {
    assert.equal(normalizePlanningSubTab(alias), "district_renewal", `alias ${alias} should map to district_renewal`);
  }
  assert.equal(normalizePlanningSubTab("unknown_l6b_tab"), null);
});

test("formatCnyCompact formats CNY magnitudes cleanly and strictly enforces C3 honesty on missing values", () => {
  assert.equal(formatCnyCompact(125_000_000), "¥1.25 亿");
  assert.equal(formatCnyCompact(-250_000_000), "-¥2.50 亿");
  assert.equal(formatCnyCompact(32_000_000), "¥3,200.0 万");
  assert.equal(formatCnyCompact(-18_500_000), "-¥1,850.0 万");
  assert.equal(formatCnyCompact(8_500), "¥8,500");
  assert.equal(formatCnyCompact(0), "¥0");
  assert.equal(formatCnyCompact(-0), "¥0");

  // Missing / non-finite values MUST return "—" and NEVER substitute 0
  assert.equal(formatCnyCompact(null), "—");
  assert.equal(formatCnyCompact(undefined), "—");
  assert.equal(formatCnyCompact(Number.NaN), "—");
  assert.equal(formatCnyCompact(Number.POSITIVE_INFINITY), "—");
  assert.equal(formatCnyCompact(Number.NEGATIVE_INFINITY), "—");
});

test("formatBreakEvenFarStatus detects locked FAR breach, feasible margin, and missing data honestly", () => {
  const blocked = formatBreakEvenFarStatus(3.2, 2.5, false);
  assert.equal(blocked.tone, "blocked");
  assert.match(blocked.label, /超出|阻断|不可行/);
  assert.match(blocked.detail, /3\.20/);
  assert.match(blocked.detail, /2\.50/);

  // Numeric breach alone also blocks even when boolean flag is omitted
  const numericBreach = formatBreakEvenFarStatus(2.85, 2.5, null);
  assert.equal(numericBreach.tone, "blocked");

  const ok = formatBreakEvenFarStatus(2.1, 2.5, true);
  assert.equal(ok.tone, "ok");
  assert.match(ok.detail, /2\.10/);
  assert.match(ok.detail, /2\.50/);

  const noCap = formatBreakEvenFarStatus(2.1, null, null);
  assert.equal(noCap.tone, "insufficient_data");
  assert.match(noCap.detail, /2\.10/);

  const missingBreakEven = formatBreakEvenFarStatus(null, 2.5, null);
  assert.equal(missingBreakEven.tone, "insufficient_data");
  assert.doesNotMatch(missingBreakEven.detail, /0\.00/);
});

test("OWNERSHIP_CLASS_LABELS and RELOCATION_RISK_META cover all statutory ownership classes and risk tiers", () => {
  assert.deepEqual(Object.keys(OWNERSHIP_CLASS_LABELS).sort(), [
    "collective_construction",
    "mixed_unknown",
    "private_residential_strata",
    "public_institution",
    "state_owned_allocated",
    "state_owned_granted",
  ]);
  for (const label of Object.values(OWNERSHIP_CLASS_LABELS)) {
    assert.ok(typeof label === "string" && label.trim().length > 0);
  }

  assert.equal(RELOCATION_RISK_META.low.tone, "ok");
  assert.equal(RELOCATION_RISK_META.medium.tone, "insufficient_data");
  assert.equal(RELOCATION_RISK_META.high.tone, "insufficient_data");
  assert.equal(RELOCATION_RISK_META.critical_holdout_risk.tone, "blocked");
  assert.equal(RELOCATION_RISK_META.critical_holdout_risk.badge, "CRITICAL_HOLDOUT_RISK");
});

test("parseOptionalGeoJsonList handles blank, FeatureCollection, JSON arrays, single objects, and rejects invalid inputs", () => {
  assert.deepEqual(parseOptionalGeoJsonList(""), { value: null, error: null });
  assert.deepEqual(parseOptionalGeoJsonList("   "), { value: null, error: null });

  const fc = parseOptionalGeoJsonList(
    JSON.stringify({
      type: "FeatureCollection",
      features: [{ type: "Feature", geometry: { type: "Polygon", coordinates: [] }, properties: { id: "p1" } }],
    }),
  );
  assert.equal(fc.error, null);
  assert.equal(fc.value?.length, 1);

  const arr = parseOptionalGeoJsonList(JSON.stringify([{ id: "ih_1", area_m2: 180 }, { id: "ih_2", area_m2: 200 }]));
  assert.equal(arr.error, null);
  assert.equal(arr.value?.length, 2);

  const single = parseOptionalGeoJsonList(JSON.stringify({ id: "ih_1", area_m2: 180 }));
  assert.equal(single.error, null);
  assert.equal(single.value?.length, 1);

  const bad = parseOptionalGeoJsonList("{invalid");
  assert.equal(bad.value, null);
  assert.ok(bad.error);

  const badArr = parseOptionalGeoJsonList("[1, 2, 3]");
  assert.equal(badArr.value, null);
  assert.ok(badArr.error);
});

test("extractDistrictRenewalOverlay and extractRuralConsolidationOverlay normalize canonical backend responses", () => {
  assert.equal(extractDistrictRenewalOverlay(null, null), null);
  assert.equal(extractRuralConsolidationOverlay(null), null);

  const poly = {
    type: "Polygon" as const,
    coordinates: [[[104.08, 30.66], [104.081, 30.66], [104.081, 30.661], [104.08, 30.66]]],
  };
  const line = {
    type: "LineString" as const,
    coordinates: [[104.0805, 30.6605], [104.0825, 30.6615]],
  };

  const capRes: CapacityTransferResponse = {
    status: "ok",
    reason_code: "OK",
    operator_rev: "l6b-capacity-transfer.v1",
    unit_total_gfa_cap_m2: 60000,
    before_unit_gfa_m2: 50000,
    after_unit_gfa_m2: 50000,
    sending_deficit_gfa_m2: 10000,
    total_receiving_headroom_gfa_m2: 15000,
    total_transferred_gfa_m2: 10000,
    unabsorbed_gfa_m2: 0,
    unit_balance_ok: true,
    traffic_capacity_status: "ok",
    traffic_analysis: {
      before_peak_hour_pcu_hr: 420,
      post_transfer_pcu_hr: 430,
      district_road_capacity_pcu_hr: 600,
      overflow_pcu_hr: 0,
    },
    parcels: [
      {
        parcel_id: "p_send",
        role: "sending",
        area_m2: 10000,
        landuse_code: "R21",
        before_far: 2.0,
        after_far: 1.0,
        before_gfa_m2: 20000,
        after_gfa_m2: 10000,
        transferred_gfa_m2: -10000,
        headroom_gfa_m2: 0,
        effective_max_far: 2.0,
      },
    ],
    overlay_geojson: {
      type: "FeatureCollection",
      features: [
        { type: "Feature", geometry: poly, properties: { layer: "far_transfer_sending", parcel_id: "p_send" } },
        { type: "Feature", geometry: line, properties: { layer: "far_transfer_arc" } },
      ],
    },
  };

  const netRes: NetworkSubdivisionResponse = {
    status: "ok",
    reason_code: "OK",
    operator_rev: "l6b-network-subdivision.v1",
    op: "connect_dead_end",
    before: { dead_end_count: 3, meshedness_alpha: 0.12 },
    after: { dead_end_count: 2, meshedness_alpha: 0.25 },
    children: [],
    overlay_geojson: {
      type: "FeatureCollection",
      features: [
        { type: "Feature", geometry: line, properties: { layer: "dead_end_connector" } },
      ],
    },
  };

  const merged = extractDistrictRenewalOverlay(capRes, netRes);
  assert.ok(merged);
  assert.equal(merged.features.length, 3);
  assert.equal(merged.features[0].properties?.feature_ref, "p_send");
  assert.equal(merged.features[1].properties?.feature_ref, "far_transfer_2");
  assert.equal(merged.features[2].properties?.feature_ref, "net_subdiv_1");

  const ruralConsRes: RuralConsolidationResponse = {
    status: "blocked",
    overall_status: "blocked",
    reason_code: "HAZARD_ZONE_INTRUSION",
    operator_rev: "l6b-rural-consolidation.v1",
    farmland_consolidation: {
      status: "ok",
      before: { patch_count: 10, mean_patch_ha: 0.5 },
      after: { patch_count: 3, mean_patch_ha: 1.67 },
      tractor_access: { status: "ok", coverage_ratio_pct: 91.2 },
      quality_balance: { status: "ok", weighted_net_balance_m2: 120.5 },
    },
    homestead_reclamation: {
      status: "ok",
      total_idle_area_m2: 2000,
      reclaimed_farmland_m2: 1600,
      transferable_quota_m2: 1200,
      point_supply_total_m2: 400,
      remaining_quota_m2: 800,
    },
    hazard_avoidance: {
      status: "blocked",
      reason_code: "HAZARD_ZONE_INTRUSION",
      checks: {
        flood_inundation: { status: "blocked", overlap_area_m2: 245.5 },
        geohazard: { status: "ok", overlap_area_m2: 0 },
        steep_slope_gt25: { status: "ok", overlap_area_m2: 0 },
      },
      violations: [{ code: "HAZARD_ZONE_INTRUSION", message: "侵占山洪淹没线" }],
    },
    elastic_facilities: {
      status: "ok",
      is_high_aging_village: true,
      township_shared_eligible: true,
      design_peak_population: 2200,
      seasonal_infrastructure: {
        status: "ok",
        required_water_m3_day: 264,
        required_sewage_m3_day: 211.2,
        required_parking_spaces: 110,
      },
    },
    overlay_geojson: {
      type: "FeatureCollection",
      features: [
        { type: "Feature", geometry: poly, properties: { layer: "hazard_zone_intrusion", status: "blocked" } },
      ],
    },
  };
  const rcOverlay = extractRuralConsolidationOverlay(ruralConsRes);
  assert.ok(rcOverlay);
  assert.equal(rcOverlay.features.length, 1);
  assert.equal(rcOverlay.features[0].properties?.feature_ref, "rural_consolidation_1");
});

test("overlay color() renders ALL real L6-B backend layer names distinctly and maps collisions/hazards to crimson", () => {
  const poly = {
    type: "Polygon" as const,
    coordinates: [[[104.08, 30.66], [104.081, 30.66], [104.081, 30.661], [104.08, 30.66]]],
  };
  const line = {
    type: "LineString" as const,
    coordinates: [[104.08, 30.66], [104.082, 30.662]],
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

  // FAR transfer sending (amber), receiving (blue), fixed (slate), arc (cyan)
  assert.deepEqual(color(mkPoly({ layer: "far_transfer_sending" }), "", true), [245, 158, 11, 78]);
  assert.deepEqual(color(mkPoly({ layer: "far_transfer_sending" }), "", false), [245, 158, 11, 235]);
  assert.deepEqual(color(mkPoly({ layer: "far_transfer_receiving" }), "", true), [37, 99, 235, 78]);
  assert.deepEqual(color(mkPoly({ layer: "far_transfer_receiving" }), "", false), [37, 99, 235, 235]);
  assert.deepEqual(color(mkPoly({ layer: "far_transfer_fixed" }), "", true), [100, 116, 139, 60]);
  assert.deepEqual(color(mkLine({ layer: "far_transfer_arc" }), "", false), [6, 182, 212, 240]);

  // Crimson hard-block layers: hazard_zone_intrusion & protected_lock_collision
  for (const crimsonLayer of ["hazard_zone_intrusion", "protected_lock_collision"]) {
    assert.deepEqual(
      color(mkPoly({ layer: crimsonLayer, status: "blocked" }), "", true),
      [215, 0, 21, 95],
      `${crimsonLayer} fill must be crimson`,
    );
    assert.deepEqual(
      color(mkPoly({ layer: crimsonLayer, status: "blocked" }), "", false),
      [215, 0, 21, 245],
      `${crimsonLayer} stroke must be crimson`,
    );
  }

  // Real backend network & subdivision layer names must never fall through to generic purple [90, 74, 201]
  const genericDefault = [90, 74, 201];
  const realBackendSubdivLayers = [
    "dead_end_connector",
    "dead_end_connector_corridor",
    "sight_chamfer_triangle",
    "chamfered_parcel",
    "subdivided_parcel",
    "internal_branch_road",
    "merged_parcel",
    "parcel_deducted_strip",
    "parcel_remaining",
    "road_widening_strip",
  ];
  for (const layer of realBackendSubdivLayers) {
    const stroke = color(mkPoly({ layer }), "", false);
    const fill = color(mkPoly({ layer }), "", true);
    assert.notDeepEqual(stroke.slice(0, 3), genericDefault, `${layer} should have a dedicated semantic stroke color`);
    assert.notDeepEqual(fill.slice(0, 3), genericDefault, `${layer} should have a dedicated semantic fill color`);
  }

  // Legacy aliases also remain distinct
  const aliasLayers = [
    "network_connector",
    "parcel_split_child",
    "parcel_merged",
    "sight_chamfer",
    "road_widening_strip",
  ];
  const seenRgb = new Set<string>();
  for (const layer of aliasLayers) {
    const stroke = color(mkPoly({ layer }), "", false);
    seenRgb.add(stroke.slice(0, 3).join(","));
  }
  assert.equal(seenRgb.size, aliasLayers.length, "each alias subdivision layer should have a distinct RGB color");

  // Pruned unused hazard aliases must no longer map to L6-B crimson (only canonical hazard_zone_intrusion & protected_lock_collision)
  for (const pruned of ["flood_intrusion", "geohazard_intrusion", "steep_slope_intrusion"]) {
    assert.deepEqual(color(mkPoly({ layer: pruned }), "", false).slice(0, 3), genericDefault);
  }
});

test("buildParcelOwnershipQueryParams forwards optional renewal_mode and consent_threshold_pct honestly", () => {
  assert.deepEqual(buildParcelOwnershipQueryParams("proj_a"), { project_id: "proj_a" });
  assert.deepEqual(
    buildParcelOwnershipQueryParams("proj_a", { renewal_mode: "full_demolition", consent_threshold_pct: 90 }),
    { project_id: "proj_a", renewal_mode: "full_demolition", consent_threshold_pct: 90 },
  );
  // Preserves explicit 0 threshold while omitting null/undefined/NaN
  assert.deepEqual(
    buildParcelOwnershipQueryParams("proj_a", { renewal_mode: "micro_renewal", consent_threshold_pct: 0 }),
    { project_id: "proj_a", renewal_mode: "micro_renewal", consent_threshold_pct: 0 },
  );
  assert.deepEqual(
    buildParcelOwnershipQueryParams("proj_a", { renewal_mode: "organic_mixed", consent_threshold_pct: null }),
    { project_id: "proj_a", renewal_mode: "organic_mixed" },
  );
  assert.deepEqual(
    buildParcelOwnershipQueryParams("proj_a", { consent_threshold_pct: Number.NaN }),
    { project_id: "proj_a" },
  );
});
