import assert from "node:assert/strict";
import test from "node:test";
import {
  bytesToHex,
  deriveRulesAutoFill,
  formatMeasured,
  parseOptionalNumber,
  ruleStatusLabel,
  splitHighlightSpan,
} from "../src/features/harness/sp2Logic.ts";

test("formatMeasured never substitutes missing values with zero and preserves real zero", () => {
  assert.equal(formatMeasured(null, "%"), "未实测");
  assert.equal(formatMeasured(undefined, " m"), "未实测");
  assert.equal(formatMeasured(Number.NaN, "%"), "未实测");
  assert.equal(formatMeasured(0, "%"), "0%");
  assert.equal(formatMeasured(18.256, "%", 2), "18.26%");
});

test("parseOptionalNumber ignores blanks and invalid text while preserving zero", () => {
  assert.equal(parseOptionalNumber(""), undefined);
  assert.equal(parseOptionalNumber("   "), undefined);
  assert.equal(parseOptionalNumber("abc"), undefined);
  assert.equal(parseOptionalNumber("0"), 0);
  assert.equal(parseOptionalNumber("2.45"), 2.45);
});

test("splitHighlightSpan slices exact character offsets and rejects out-of-bounds spans", () => {
  const span = splitHighlightSpan("核心地块限高24米", 4, 9);
  assert.deepEqual(span, { before: "核心地块", match: "限高24米", after: "" });
  assert.equal(splitHighlightSpan("短文", 0, 10), null);
  assert.equal(splitHighlightSpan("短文", 2, 1), null);
  assert.equal(splitHighlightSpan("短文", null, 2), null);
});

test("ruleStatusLabel and bytesToHex format cleanly", () => {
  assert.equal(ruleStatusLabel("ok"), "满足阈值");
  assert.equal(ruleStatusLabel("blocked"), "触发约束");
  assert.equal(ruleStatusLabel("advisory"), "仅供参考");
  assert.equal(ruleStatusLabel("manual_review"), "需人工复核");
  assert.equal(ruleStatusLabel("insufficient_data"), "待核验/缺数据");
  assert.equal(bytesToHex(new Uint8Array([0, 15, 255])), "000fff");
});

test("deriveRulesAutoFill populates S4 massing, R1 coverage, and S2 diagnosis metrics without conflating GVI with green ratio", () => {
  const auto = deriveRulesAutoFill({
    latestMassingVariant: "B",
    latestMassing: {
      parcel_name: "核心地块",
      conditions: { max_far: 2.2, max_height_m: 24, max_density_pct: 32, min_green_ratio_pct: 30, min_setback_m: 6 },
      variant_a: {
        metrics: { far: 1.5, max_height_m: 18, building_density_pct: 28, green_ratio_pct: 35, actual_min_setback_m: 6.2, demolition_ratio_pct: null, protected_conflict_count: 0 },
      },
      variant_b: {
        metrics: { far: 2.05, max_height_m: 21.6, building_density_pct: 31, green_ratio_pct: 31.5, actual_min_setback_m: 6.0, demolition_ratio_pct: 14.2, protected_conflict_count: 0 },
      },
    },
    latestR1Metrics: { walk15_coverage_pct: 84.5 },
    latestDiag: {
      metrics: { road_count: 12, measured_road_count: 10, unknown_road_count: 2, priority_road_count: 3, mean_gvi_pct: 11.4, mean_mpi_score: 72.1, high_mpi_count: 4 },
    },
  });
  assert.equal(auto.fields.far, "2.05");
  assert.equal(auto.fields.heightM, "21.6");
  assert.equal(auto.fields.density, "31");
  assert.equal(auto.fields.green, "31.5");
  assert.equal(auto.fields.setbackM, "6");
  assert.equal(auto.fields.demoRatio, "14.2");
  assert.equal(auto.fields.walk15, "84.5");
  assert.equal(auto.conditions.maxFar, "2.2");
  assert.equal(auto.extraMetrics.mean_gvi_pct, 11.4);
  assert.equal(auto.extraMetrics.protected_conflict_count, 0);

  // S2 diagnosis alone must never copy GVI into green_ratio_pct
  const diagOnly = deriveRulesAutoFill({
    latestDiag: {
      metrics: { road_count: 5, measured_road_count: 4, unknown_road_count: 1, priority_road_count: 2, mean_gvi_pct: 19.8, mean_mpi_score: null, high_mpi_count: 0 },
    },
  });
  assert.equal(diagOnly.fields.green, undefined);
  assert.equal(diagOnly.extraMetrics.mean_gvi_pct, 19.8);
});
