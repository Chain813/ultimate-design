import assert from "node:assert/strict";
import test from "node:test";
import {
  extractDistrictRenewalOverlay,
  extractRuralConsolidationOverlay,
  formatBreakEvenFarStatus,
  formatCnyCompact,
  normalizePlanningSubTab,
  OWNERSHIP_CLASS_LABELS,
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
  assert.equal(PLANNING_SOLVER_TABS.length, 6);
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

test("extractDistrictRenewalOverlay and extractRuralConsolidationOverlay normalize and merge L6-B overlays", () => {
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
    operator_rev: "l6b-cap.v1",
    unit_total_gfa_cap_m2: 60000,
    baseline_unit_gfa_m2: 50000,
    post_transfer_unit_gfa_m2: 50000,
    total_sending_deficit_m2: 10000,
    total_transferred_gfa_m2: 10000,
    unabsorbed_gfa_m2: 0,
    unit_balance_ok: true,
    traffic_capacity_status: "ok",
    parcels: [],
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
    operator_rev: "l6b-net.v1",
    op: "connect_dead_end",
    overlay_geojson: {
      type: "FeatureCollection",
      features: [
        { type: "Feature", geometry: line, properties: { layer: "network_connector" } },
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
    operator_rev: "l6b-rural.v1",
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

test("overlay color() renders L6-B FAR transfer, hazard intrusion, and network subdivision layers distinctly", () => {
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

  // FAR transfer sending (amber), receiving (blue), arc (cyan)
  assert.deepEqual(color(mkPoly({ layer: "far_transfer_sending" }), "", true), [245, 158, 11, 78]);
  assert.deepEqual(color(mkPoly({ layer: "far_transfer_sending" }), "", false), [245, 158, 11, 235]);
  assert.deepEqual(color(mkPoly({ layer: "far_transfer_receiving" }), "", true), [37, 99, 235, 78]);
  assert.deepEqual(color(mkPoly({ layer: "far_transfer_receiving" }), "", false), [37, 99, 235, 235]);
  assert.deepEqual(color(mkLine({ layer: "far_transfer_arc" }), "", false), [6, 182, 212, 240]);

  // Rural hazard intrusion -> crimson (overrides generic blocked fallback)
  assert.deepEqual(color(mkPoly({ layer: "hazard_zone_intrusion", status: "blocked" }), "", true), [215, 0, 21, 95]);
  assert.deepEqual(color(mkPoly({ layer: "hazard_zone_intrusion", status: "blocked" }), "", false), [215, 0, 21, 245]);

  // Network & subdivision semantic layers are distinct from generic purple default [90,74,201,*]
  const genericDefault = [90, 74, 201];
  const subdivLayers = [
    "network_connector",
    "parcel_split_child",
    "parcel_merged",
    "sight_chamfer",
    "road_widening_strip",
  ];
  const seenRgb = new Set<string>();
  for (const layer of subdivLayers) {
    const stroke = color(mkPoly({ layer }), "", false);
    const rgb = stroke.slice(0, 3);
    assert.notDeepEqual(rgb, genericDefault, `${layer} should have a dedicated semantic color`);
    seenRgb.add(rgb.join(","));
  }
  assert.equal(seenRgb.size, subdivLayers.length, "each subdivision layer should have a distinct RGB color");
});
