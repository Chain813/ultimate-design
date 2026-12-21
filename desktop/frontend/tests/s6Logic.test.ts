import assert from "node:assert/strict";
import test from "node:test";
import { buildAcceptedPhasingEdits, cameraModeBadge, canCommitStage11 } from "../src/features/harness/s6Logic.ts";
import type { Stage11DiffRow } from "../src/features/harness/s6Client.ts";

const sampleRows: Stage11DiffRow[] = [
  {
    plot_id: "101",
    name: "核心更新地块",
    ledger_current: { renewal_mode: "", phase: "", start_year: null, duration_years: null, investment_wan: null, funding_source: "", macro_role: "" },
    harness_suggestion: { source_ref: "s4_1", source_skill: "massing_study", origin: "human", renewal_mode: "有机更新", phase: "近期", macro_role: "FAR=1.65" },
    has_suggestion: true,
    has_diff: true,
    default_keep_manual: true,
    stage11_jump_url: "#/delivery?stage=11&highlight_plot=101",
  },
  {
    plot_id: "102",
    name: "保留人工地块",
    ledger_current: { renewal_mode: "人工值", phase: "远期", start_year: null, duration_years: null, investment_wan: null, funding_source: "", macro_role: "" },
    harness_suggestion: null,
    has_suggestion: false,
    has_diff: false,
    default_keep_manual: true,
    stage11_jump_url: "#/delivery?stage=11&highlight_plot=102",
  },
];

test("canCommitStage11 requires all three human confirmations and at least one selected plot", () => {
  assert.equal(canCommitStage11([], { humanReviewed: true, preserveUnselectedManual: true, confirmWriteStage11: true }), false);
  assert.equal(canCommitStage11(["101"], { humanReviewed: true, preserveUnselectedManual: false, confirmWriteStage11: true }), false);
  assert.equal(canCommitStage11(["101"], { humanReviewed: true, preserveUnselectedManual: true, confirmWriteStage11: true }), true);
});

test("buildAcceptedPhasingEdits only exports explicitly selected rows and leaves unselected manual rows untouched", () => {
  const edits = buildAcceptedPhasingEdits(sampleRows, ["101"]);
  assert.equal(edits.length, 1);
  assert.equal(edits[0].plot_id, "101");
  assert.equal(edits[0].renewal_mode, "有机更新");
});

test("cameraModeBadge clearly distinguishes aligned overlay vs forced side-by-side downgrade", () => {
  const aligned = cameraModeBadge({ aligned: true, mode: "overlay_slider", mismatched_fields: [], white_model_pinned: true, warning: null });
  assert.equal(aligned.isForcedDowngrade, false);
  const forced = cameraModeBadge({ aligned: false, mode: "side_by_side_forced", mismatched_fields: ["pitch", "fov"], white_model_pinned: true, warning: "视角不一致" });
  assert.equal(forced.isForcedDowngrade, true);
  assert.match(forced.label, /强制降级并排/);
});
