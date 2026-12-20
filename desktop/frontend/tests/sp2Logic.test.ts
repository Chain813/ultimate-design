import assert from "node:assert/strict";
import test from "node:test";
import {
  bytesToHex,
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
  assert.equal(ruleStatusLabel("insufficient_data"), "待核验/缺数据");
  assert.equal(bytesToHex(new Uint8Array([0, 15, 255])), "000fff");
});
