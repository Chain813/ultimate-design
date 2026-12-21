import assert from "node:assert/strict";
import test from "node:test";
import {
  collectProjectTargets,
  demandStatusText,
  deriveWorkspaceNegotiationActions,
  formatAttributionSummary,
  isMcpWriteDenied,
} from "../src/features/harness/s5Logic.ts";
import { emptyWorkspaceState } from "../src/features/harness/workspaceState.ts";
import type { S4SavedStudy } from "../src/features/harness/s4Client.ts";
import type { ProposalTreeNode, WorkingAnchor } from "../src/features/harness/sp1Client.ts";

test("demandStatusText maps negotiation statuses cleanly", () => {
  assert.equal(demandStatusText("addressed"), "已响应");
  assert.equal(demandStatusText("conflict"), "冲突");
  assert.equal(demandStatusText("unaddressed"), "未响应");
});

test("formatAttributionSummary never invents percentages when 0 actions exist", () => {
  assert.match(
    formatAttributionSummary({
      status: "ok", project_id: "p1", template_id: null,
      attribution: { total_actions: 0, human_count: 0, ai_edited_count: 0, ai_count: 0, human_pct: null, ai_edited_pct: null, ai_pct: null, status: "insufficient_data" },
      completed_skills: [], missing_template_skills: [], field_evidence_count: 0, policy_violations: [], policy_compliant: true, decision_audit_chain: [],
    }),
    /数据不足/,
  );
  assert.match(
    formatAttributionSummary({
      status: "ok", project_id: "p1", template_id: "t1",
      attribution: { total_actions: 4, human_count: 2, ai_edited_count: 1, ai_count: 1, human_pct: 50, ai_edited_pct: 25, ai_pct: 25, status: "ok" },
      completed_skills: ["negotiation"], missing_template_skills: [], field_evidence_count: 1, policy_violations: [], policy_compliant: true, decision_audit_chain: [],
    }),
    /人工 50% \/ AI编辑 25% \/ AI生成 25%/,
  );
});

test("isMcpWriteDenied confirms fail-closed -32601 refusal", () => {
  assert.equal(isMcpWriteDenied({ jsonrpc: "2.0", id: 1, error: { code: -32601, message: "PERMISSION_DENIED_READONLY_MCP" } }), true);
  assert.equal(isMcpWriteDenied({ jsonrpc: "2.0", id: 1, result: { ok: true } }), false);
});

test("deriveWorkspaceNegotiationActions returns empty lists when project has no proposals (never injects hardcoded close_gate/open_gate)", () => {
  const derived = deriveWorkspaceNegotiationActions(emptyWorkspaceState(), [], []);
  assert.deepEqual(derived.variantA, []);
  assert.deepEqual(derived.variantB, []);
  assert.equal(derived.sourceLabel, "");
});

test("deriveWorkspaceNegotiationActions maps real R0 actions and S4 studies onto Variant A & B targets", () => {
  const ws = emptyWorkspaceState();
  ws.latestR0Actions = [
    { action_ref: "a1", target_stable_uid: "gate_north", op: "open_existing_gate", summary: "开放北门", variant: "A", origin: "human" },
    { action_ref: "b1", target_stable_uid: "bldg_old_2", op: "repair", summary: "修缮老建筑", variant: "B", origin: "human" },
  ];
  const fromR0 = deriveWorkspaceNegotiationActions(ws, [], []);
  assert.equal(fromR0.variantA.length, 1);
  assert.equal(fromR0.variantA[0].target_stable_uid, "gate_north");
  assert.equal(fromR0.variantA[0].op, "open_gate");
  assert.equal(fromR0.variantB[0].target_stable_uid, "bldg_old_2");
  assert.equal(fromR0.variantB[0].op, "repair");

  const savedStudy: S4SavedStudy = {
    study_id: "s4_1",
    parcel_ref: "plot_88",
    parcel_name: "核心更新地块",
    origin: "human",
    conditions: { max_height_m: 24 },
    comparison: {
      status: "ok",
      skill_id: "massing_study",
      operator_rev: "s4-massing.v1",
      parcel_ref: "plot_88",
      parcel_name: "核心更新地块",
      parcel_geometry: {},
      conditions: { max_height_m: 24 },
      variant_a: {
        variant_id: "A", parcel_ref: "plot_88", origin: "human", operator_rev: "v1", analysis_crs: "EPSG:32648",
        status: "ok", reason_code: "OK",
        params: { layout_type: "courtyard", orientation_deg: 0, setback_m: 6, podium_floors: 0, main_floors: 4, stepped_high_floors: 5, floor_height_m: 3.6, coverage_target_pct: 30, green_open_ratio_pct: 35, program_mix: { residential_pct: 50, commercial_pct: 30, public_service_pct: 20 }, rationale: "" },
        metrics: { site_area_m2: 5000, buildable_area_m2: 4000, footprint_area_m2: 1500, total_gfa_m2: 7500, far: 1.5, building_density_pct: 30, green_ratio_pct: 35, max_height_m: 18, actual_min_setback_m: 6, protected_conflict_count: 0, demolition_ratio_pct: null, demolition_status: "insufficient_data", volume_count: 1 },
        violations: [], repair_history: [], repair_rounds_used: 0, features: { type: "FeatureCollection", features: [] }, disclaimer: "",
      },
      variant_b: {
        variant_id: "B", parcel_ref: "plot_88", origin: "human", operator_rev: "v1", analysis_crs: "EPSG:32648",
        status: "blocked", reason_code: "R_PLAN_HEIGHT",
        params: { layout_type: "podium_tower", orientation_deg: 15, setback_m: 6, podium_floors: 2, main_floors: 6, stepped_high_floors: 9, floor_height_m: 3.6, coverage_target_pct: 32, green_open_ratio_pct: 30, program_mix: { residential_pct: 40, commercial_pct: 40, public_service_pct: 20 }, rationale: "" },
        metrics: { site_area_m2: 5000, buildable_area_m2: 4000, footprint_area_m2: 1600, total_gfa_m2: 11200, far: 2.24, building_density_pct: 32, green_ratio_pct: 30, max_height_m: 32.4, actual_min_setback_m: 6, protected_conflict_count: 0, demolition_ratio_pct: null, demolition_status: "insufficient_data", volume_count: 2 },
        violations: [{ rule_id: "R_PLAN_HEIGHT", metric: "max_height_m", actual: 32.4, limit: 24, message: "超限高" }],
        repair_history: [], repair_rounds_used: 0, features: { type: "FeatureCollection", features: [] }, disclaimer: "",
      },
      delta_b_minus_a: {},
      disclaimer: "",
    },
    created_at: "2026-12-20T00:00:00Z",
  };
  const fromS4 = deriveWorkspaceNegotiationActions(emptyWorkspaceState(), [savedStudy], []);
  assert.equal(fromS4.variantA[0].target_stable_uid, "plot_88");
  assert.equal(fromS4.variantA[0].op, "courtyard_massing");
  assert.equal(fromS4.variantB[0].op, "tower_upgrade");
});

test("collectProjectTargets deduplicates real anchors, parcels, and proposal tree targets", () => {
  const anchors: WorkingAnchor[] = [{
    anchor_id: "anc_gate_9", kind: "gate", label: "南门入口",
    geometry: { type: "Point", coordinates: [116.4, 39.9] },
    properties: {}, updated_at: "", created_at: "",
  }];
  const tree: ProposalTreeNode[] = [{
    node_id: "t1", skill_id: "renewal_variants", run_ref: "r1", title: "节点A", branch_label: "main",
    snapshot_digest: "s", origin: "human", status: "saved", metrics: {},
    payload: { actions: [{ feature_ref: "anc_gate_9", op: "open_existing_gate" }] },
    created_at: "", stale: false,
  }];
  const targets = collectProjectTargets(emptyWorkspaceState(), anchors, [
    { parcel_ref: "plot_88", plot_id: "88", name: "地块88", source: "plots", area_m2: 4000, defaults: {}, geometry: {} },
  ], []);
  assert.deepEqual(targets.map((t) => t.uid), ["anc_gate_9", "plot_88"]);

  const fromTree = deriveWorkspaceNegotiationActions(emptyWorkspaceState(), [], tree);
  assert.equal(fromTree.variantA[0].target_stable_uid, "anc_gate_9");
  assert.equal(fromTree.variantA[0].op, "open_gate");
});
