import assert from "node:assert/strict";
import test from "node:test";
import {
  buildAcceptedPhasingEdits,
  cameraModeBadge,
  canCommitStage11,
  parseDownloadFilename,
  readLiveMapCamera,
  resolveDeliverySource,
} from "../src/features/harness/s6Logic.ts";
import type { Stage11DiffRow } from "../src/features/harness/s6Client.ts";
import type { S4ComparisonResponse, S4SavedStudy } from "../src/features/harness/s4Client.ts";
import type { ProposalTreeNode } from "../src/features/harness/sp1Client.ts";
import { emptyWorkspaceState, getWorkstationTitle, WORKSTATION_TAB_GROUPS } from "../src/features/harness/workspaceState.ts";

const sampleRows: Stage11DiffRow[] = [
  {
    plot_id: "101",
    name: "核心更新地块",
    ledger_current: { renewal_mode: "", phase: "", start_year: null, duration_years: null, investment_wan: null, funding_source: "", macro_role: "" },
    harness_suggestion: { source_ref: "s4_1", source_skill: "massing_study", origin: "human", renewal_mode: "改（有机更新·局部加建）", phase: "近期", macro_role: "FAR=1.65" },
    has_suggestion: true,
    has_diff: true,
    default_keep_manual: true,
    stage11_jump_url: "#/delivery/phasing?highlight_plot=101",
  },
  {
    plot_id: "102",
    name: "保留人工地块",
    ledger_current: { renewal_mode: "人工值", phase: "远期", start_year: null, duration_years: null, investment_wan: null, funding_source: "", macro_role: "" },
    harness_suggestion: null,
    has_suggestion: false,
    has_diff: false,
    default_keep_manual: true,
    stage11_jump_url: "#/delivery/phasing?highlight_plot=102",
  },
];

const realMassingComparison: S4ComparisonResponse = {
  status: "ok",
  skill_id: "massing_study",
  operator_rev: "s4-massing.v1",
  parcel_ref: "plot_beijing_09",
  parcel_name: "东四北地块",
  parcel_geometry: {
    type: "Polygon",
    coordinates: [[[116.41, 39.93], [116.412, 39.93], [116.412, 39.932], [116.41, 39.932], [116.41, 39.93]]],
  },
  conditions: { max_far: 2.1, max_height_m: 18 },
  variant_a: {
    variant_id: "A",
    parcel_ref: "plot_beijing_09",
    origin: "human",
    operator_rev: "s4-massing.v1",
    analysis_crs: "EPSG:32650",
    status: "ok",
    reason_code: "OK",
    params: {
      layout_type: "courtyard",
      orientation_deg: 10,
      setback_m: 6,
      podium_floors: 1,
      main_floors: 4,
      stepped_high_floors: 5,
      floor_height_m: 3.6,
      coverage_target_pct: 32,
      green_open_ratio_pct: 34,
      program_mix: { residential_pct: 55, commercial_pct: 25, public_service_pct: 20 },
      rationale: "围合院落",
    },
    metrics: {
      site_area_m2: 8000,
      buildable_area_m2: 6100,
      footprint_area_m2: 2400,
      total_gfa_m2: 14800,
      far: 1.85,
      building_density_pct: 30,
      green_ratio_pct: 34,
      max_height_m: 18,
      actual_min_setback_m: 6.1,
      protected_conflict_count: 0,
      demolition_ratio_pct: null,
      demolition_status: "insufficient_data",
      volume_count: 2,
    },
    violations: [],
    repair_history: [],
    repair_rounds_used: 0,
    features: {
      type: "FeatureCollection",
      features: [{
        type: "Feature",
        properties: { feature_ref: "mass_bj_a1", kind: "massing_volume", op: "massing", height_m: 18, base_height_m: 0 },
        geometry: {
          type: "Polygon",
          coordinates: [[[116.4103, 39.9303], [116.4117, 39.9303], [116.4117, 39.9317], [116.4103, 39.9317], [116.4103, 39.9303]]],
        },
      }],
    },
    disclaimer: "程序校核提示",
  },
  variant_b: {
    variant_id: "B",
    parcel_ref: "plot_beijing_09",
    origin: "human",
    operator_rev: "s4-massing.v1",
    analysis_crs: "EPSG:32650",
    status: "ok",
    reason_code: "OK",
    params: {
      layout_type: "podium_tower",
      orientation_deg: 0,
      setback_m: 6,
      podium_floors: 2,
      main_floors: 4,
      stepped_high_floors: 5,
      floor_height_m: 3.6,
      coverage_target_pct: 31,
      green_open_ratio_pct: 31,
      program_mix: { residential_pct: 40, commercial_pct: 40, public_service_pct: 20 },
      rationale: "裙房加塔楼",
    },
    metrics: {
      site_area_m2: 8000,
      buildable_area_m2: 6100,
      footprint_area_m2: 2480,
      total_gfa_m2: 15600,
      far: 1.95,
      building_density_pct: 31,
      green_ratio_pct: 31,
      max_height_m: 18,
      actual_min_setback_m: 6.0,
      protected_conflict_count: 0,
      demolition_ratio_pct: 12.4,
      demolition_status: "ok",
      volume_count: 2,
    },
    violations: [],
    repair_history: [],
    repair_rounds_used: 0,
    features: {
      type: "FeatureCollection",
      features: [{
        type: "Feature",
        properties: { feature_ref: "mass_bj_b1", kind: "massing_volume", op: "massing", height_m: 18, base_height_m: 0 },
        geometry: {
          type: "Polygon",
          coordinates: [[[116.4104, 39.9304], [116.4116, 39.9304], [116.4116, 39.9316], [116.4104, 39.9316], [116.4104, 39.9304]]],
        },
      }],
    },
    disclaimer: "程序校核提示",
  },
  delta_b_minus_a: { far: 0.1 },
  disclaimer: "程序校核提示",
};

test("canCommitStage11 requires all three human confirmations and at least one selected plot", () => {
  assert.equal(canCommitStage11([], { humanReviewed: true, preserveUnselectedManual: true, confirmWriteStage11: true }), false);
  assert.equal(canCommitStage11(["101"], { humanReviewed: true, preserveUnselectedManual: false, confirmWriteStage11: true }), false);
  assert.equal(canCommitStage11(["101"], { humanReviewed: true, preserveUnselectedManual: true, confirmWriteStage11: true }), true);
});

test("buildAcceptedPhasingEdits only exports explicitly selected rows and leaves unselected manual rows untouched", () => {
  const edits = buildAcceptedPhasingEdits(sampleRows, ["101"]);
  assert.equal(edits.length, 1);
  assert.equal(edits[0].plot_id, "101");
  assert.equal(edits[0].renewal_mode, "改（有机更新·局部加建）");
});

test("cameraModeBadge clearly distinguishes aligned overlay vs forced side-by-side downgrade", () => {
  const aligned = cameraModeBadge({ aligned: true, mode: "overlay_slider", mismatched_fields: [], white_model_pinned: true, warning: null });
  assert.equal(aligned.isForcedDowngrade, false);
  const forced = cameraModeBadge({ aligned: false, mode: "side_by_side_forced", mismatched_fields: ["pitch", "fov"], white_model_pinned: true, warning: "视角不一致" });
  assert.equal(forced.isForcedDowngrade, true);
  assert.match(forced.label, /强制降级并排/);
});

test("readLiveMapCamera reads live MapLibre viewport instead of hardcoded Chengdu coordinates", () => {
  const cam = readLiveMapCamera({
    getCenter: () => ({ lng: 121.4737012, lat: 31.2304158 }),
    getZoom: () => 15.8234,
    getPitch: () => 38.5,
    getBearing: () => -14.25,
    getContainer: () => ({ clientWidth: 1180, clientHeight: 720 }),
    transform: { fov: 42 },
  });
  assert.deepEqual(cam, {
    center: [121.473701, 31.230416],
    zoom: 15.823,
    pitch: 38.5,
    bearing: -14.25,
    fov: 42,
    width: 1180,
    height: 720,
  });
});

test("resolveDeliverySource returns honest empty state when no project outputs exist (never fabricates Chengdu/1.72 stubs)", () => {
  const empty = resolveDeliverySource(emptyWorkspaceState(), [], []);
  assert.equal(empty.hasGeometry, false);
  assert.equal(empty.hasMetrics, false);
  assert.equal(empty.thematicPanels.length, 0);
  assert.equal(empty.vectorFeatures, null);
  assert.deepEqual(empty.metricReceipt, {});
});

test("resolveDeliverySource binds live/saved S4 geometry & real metrics with selected variant B respected", () => {
  const saved: S4SavedStudy = {
    study_id: "s4_bj01",
    parcel_ref: "plot_beijing_09",
    parcel_name: "东四北地块",
    origin: "human",
    conditions: realMassingComparison.conditions,
    comparison: { ...realMassingComparison, selected_variant: "B" },
    created_at: "2026-12-20T00:00:00Z",
  };
  const resolved = resolveDeliverySource(emptyWorkspaceState(), [saved], []);
  assert.equal(resolved.hasGeometry, true);
  assert.equal(resolved.hasMetrics, true);
  assert.equal(resolved.thematicPanels.length, 3);
  assert.equal(resolved.metricReceipt.far_a, 1.85);
  assert.equal(resolved.metricReceipt.far_b, 1.95);
  assert.equal(resolved.metricReceipt.demolition_a_pct, null);
  assert.equal(resolved.metricReceipt.demolition_b_pct, 12.4);
  // Vector features come from selected variant B (Beijing coordinates, never Chengdu)
  assert.ok(resolved.vectorFeatures!.features.some((f) => f.properties.feature_ref === "mass_bj_b1"));
  assert.ok(!JSON.stringify(resolved).includes("104.082"));
});

test("resolveDeliverySource falls back to saved ProposalTree metrics when no S4 study exists", () => {
  const tree: ProposalTreeNode[] = [{
    node_id: "tree_1",
    skill_id: "renewal_variants",
    run_ref: "run_1",
    title: "拆改留归档",
    branch_label: "main",
    snapshot_digest: "snap_1",
    origin: "human",
    status: "saved",
    metrics: { walk_distance_m: 145, public_space_m2: 320 },
    payload: {},
    created_at: "2026-12-20T00:00:00Z",
    stale: false,
  }];
  const resolved = resolveDeliverySource(emptyWorkspaceState(), [], tree);
  assert.equal(resolved.hasGeometry, false);
  assert.equal(resolved.hasMetrics, true);
  assert.equal(resolved.metricReceipt.walk_distance_m, 145);
  assert.equal(resolved.metricReceipt.public_space_m2, 320);
});

test("parseDownloadFilename parses RFC 5987 and quoted Content-Disposition headers safely", () => {
  assert.equal(parseDownloadFilename('attachment; filename="thematic-board.pdf"', "fallback.bin"), "thematic-board.pdf");
  assert.equal(
    parseDownloadFilename("attachment; filename*=UTF-8''CGCS2000_%E6%96%B9%E6%A1%88.gpkg", "fallback.gpkg"),
    "CGCS2000_方案.gpkg",
  );
  assert.equal(parseDownloadFilename("", "fallback.docx"), "fallback.docx");
});

test("workstation titles and 2-row grouped tabs cover all 12 sections accurately", () => {
  assert.equal(getWorkstationTitle("massing"), "参数化体块推敲");
  assert.equal(getWorkstationTitle("delivery"), "成果交付与合规");
  assert.equal(getWorkstationTitle("ecosystem"), "多方协商与教学");
  assert.equal(WORKSTATION_TAB_GROUPS.length, 2);
  assert.equal(WORKSTATION_TAB_GROUPS[0].tabs.length, 6);
  assert.equal(WORKSTATION_TAB_GROUPS[1].tabs.length, 6);
});
