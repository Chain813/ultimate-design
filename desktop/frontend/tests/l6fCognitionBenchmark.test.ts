import assert from "node:assert/strict";
import test from "node:test";
import {
  COGNITION_MISSING_LABEL,
  extractCandidateOverlay,
  formatArchetypeMeta,
  formatBenchmarkKpiPct,
  formatCnyBenchmarkCost,
  formatConflictBadge,
  formatDiffKindBadge,
  formatHypervolume,
  formatLockKindLabel,
  formatMorphologyScore,
  formatMorphologySubscoreLabel,
  formatVerdictBadge,
  safeJsonObjectParse,
} from "../src/features/harness/cognitionLogic.ts";
import { color } from "../src/features/harness/overlay.ts";
import type { GeoJsonFeature, GeoJsonFeatureCollection } from "../src/types/api.ts";

function polyFeature(props: Record<string, unknown>): GeoJsonFeature {
  return {
    type: "Feature",
    geometry: {
      type: "Polygon",
      coordinates: [
        [
          [125.3, 43.8],
          [125.301, 43.8],
          [125.301, 43.801],
          [125.3, 43.801],
          [125.3, 43.8],
        ],
      ],
    },
    properties: props,
  };
}

test("formatArchetypeMeta returns distinct Chinese badge metadata for all 5 Pareto archetypes and graceful fallback", () => {
  const canonical = [
    "高容开发型",
    "日照宜居型",
    "风貌退台型",
    "经济平衡型",
    "形态均衡型",
  ];
  const seenShort = new Set<string>();
  for (const label of canonical) {
    const meta = formatArchetypeMeta(label);
    assert.equal(meta.label, label);
    assert.ok(meta.shortTag.length > 0, `expected shortTag for ${label}`);
    assert.ok(meta.description.length > 0, `expected description for ${label}`);
    assert.ok(["accent", "ok", "warn", "violet", "neutral"].includes(meta.tone));
    seenShort.add(meta.shortTag);
  }
  assert.equal(seenShort.size, 5, "all 5 archetypes should have distinct short tags");

  const custom = formatArchetypeMeta("定制原型A");
  assert.equal(custom.label, "定制原型A");
  assert.equal(custom.tone, "neutral");

  const empty = formatArchetypeMeta(null);
  assert.equal(empty.label, "前沿方案");
  assert.equal(empty.tone, "neutral");
});

test("morphology score and subscore formatters enforce C3 honesty (null/NaN -> 数据不足, real 0 preserved)", () => {
  assert.equal(COGNITION_MISSING_LABEL, "数据不足");
  assert.equal(formatMorphologySubscoreLabel("barracks_monotony_score"), "防兵营多样性");
  assert.equal(formatMorphologySubscoreLabel("corner_enclosure_score"), "街角围合度");
  assert.equal(formatMorphologySubscoreLabel("stepback_rhythm_score"), "退台节奏");
  assert.equal(formatMorphologySubscoreLabel("courtyard_aspect_score"), "院落采光井");
  assert.equal(formatMorphologySubscoreLabel("custom_metric"), "custom_metric");

  for (const missing of [null, undefined, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
    assert.equal(formatMorphologyScore(missing), "数据不足");
  }
  assert.equal(formatMorphologyScore(0), "0.0 分");
  assert.equal(formatMorphologyScore(-0), "0.0 分");
  assert.equal(formatMorphologyScore(82.46), "82.5 分");
  assert.equal(formatMorphologyScore(100), "100.0 分");
});

test("formatVerdictBadge maps all 4 joint-review verdicts and handles unknown gracefully", () => {
  const approved = formatVerdictBadge("approved_with_notes");
  assert.equal(approved.tone, "ok");
  assert.match(approved.label, /通过/);

  const conditional = formatVerdictBadge("conditional_revision");
  assert.equal(conditional.tone, "warn");
  assert.match(conditional.label, /修订|条件/);

  const rejected = formatVerdictBadge("rejected_redline_conflict");
  assert.equal(rejected.tone, "err");
  assert.match(rejected.label, /驳回|红线|冲突/);

  const insufficient = formatVerdictBadge("insufficient_data");
  assert.equal(insufficient.tone, "warn");
  assert.equal(insufficient.label, "数据不足");

  const unknown = formatVerdictBadge(undefined);
  assert.equal(unknown.tone, "neutral");
  assert.ok(unknown.label.length > 0);
});

test("formatConflictBadge maps all 4 canonical cross-discipline conflict codes with severity tones", () => {
  const c1 = formatConflictBadge("CONFLICT_PLAZA_VS_UNDERGROUND_GREEN", "high");
  assert.equal(c1.tone, "err");
  assert.match(c1.title, /地下|绿地|覆土/);

  const c2 = formatConflictBadge("CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN", "high");
  assert.equal(c2.tone, "err");
  assert.match(c2.title, /控规|法定|测算|盈亏/);

  const c3 = formatConflictBadge("CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI", "medium");
  assert.equal(c3.tone, "warn");
  assert.match(c3.title, /日照|通风|风廊/);

  const c4 = formatConflictBadge("CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT", "low");
  assert.equal(c4.tone, "neutral");
  assert.match(c4.title, /公服|配套|缺口/);

  const fallback = formatConflictBadge("CUSTOM_CONFLICT_X", "warning");
  assert.equal(fallback.code, "CUSTOM_CONFLICT_X");
  assert.equal(fallback.tone, "warn");
  assert.equal(fallback.title, "CUSTOM_CONFLICT_X");
});

test("formatDiffKindBadge and formatLockKindLabel cover all 5 diff kinds and 4 human design lock kinds", () => {
  assert.equal(formatDiffKindBadge("MOVED_FOOTPRINT").label, "移动基底");
  assert.equal(formatDiffKindBadge("RESIZED_HEIGHT_FLOORS").label, "调整高度/层数");
  assert.equal(formatDiffKindBadge("ADDED_HUMAN_BUILDING").label, "人工新增");
  assert.equal(formatDiffKindBadge("DELETED_AI_BUILDING").label, "人工删除→禁建区");
  assert.equal(formatDiffKindBadge("CARVED_OPEN_CORRIDOR").label, "手绘开敞通廊");
  assert.equal(formatDiffKindBadge("DELETED_AI_BUILDING").tone, "err");
  assert.equal(formatDiffKindBadge("ADDED_HUMAN_BUILDING").tone, "ok");

  assert.equal(formatLockKindLabel("keep_building_footprint"), "锁定建筑基底");
  assert.equal(formatLockKindLabel("keep_building_height"), "锁定建筑高度/层数");
  assert.equal(formatLockKindLabel("forbid_building_zone"), "锁定禁建开敞区");
  assert.equal(formatLockKindLabel("preserve_open_corridor"), "锁定开敞通廊");
  assert.equal(formatLockKindLabel("unknown_lock"), "unknown_lock");
});

test("benchmark KPI formatters enforce C3 honesty (never render 0% or ¥0.00 for null/NaN)", () => {
  for (const missing of [null, undefined, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
    assert.equal(formatBenchmarkKpiPct(missing), "数据不足");
    assert.equal(formatHypervolume(missing), "数据不足");
    assert.equal(formatCnyBenchmarkCost(missing), "数据不足");
  }

  // Genuine numeric 0 MUST render as 0, never misclassified as missing
  assert.equal(formatBenchmarkKpiPct(0), "0.0%");
  assert.equal(formatBenchmarkKpiPct(-0), "0.0%");
  assert.equal(formatBenchmarkKpiPct(100), "100.0%");
  assert.equal(formatBenchmarkKpiPct(94.44), "94.4%");

  assert.equal(formatHypervolume(0), "0.000");
  assert.equal(formatHypervolume(0.6428), "0.643");

  assert.equal(formatCnyBenchmarkCost(0), "¥0.00");
  assert.equal(formatCnyBenchmarkCost(0.0035), "¥0.0035");
  assert.equal(formatCnyBenchmarkCost(1.25), "¥1.25");
});

test("extractCandidateOverlay prefers candidate GeoJSON and falls back safely to study overlay", () => {
  const candFc: GeoJsonFeatureCollection = {
    type: "FeatureCollection",
    features: [polyFeature({ layer: "pareto_frontier_building", candidate_id: "c1" })],
  };
  const studyFc: GeoJsonFeatureCollection = {
    type: "FeatureCollection",
    features: [polyFeature({ layer: "pareto_frontier_building", candidate_id: "study" })],
  };
  const emptyFc: GeoJsonFeatureCollection = {
    type: "FeatureCollection",
    features: [],
  };

  const picked = extractCandidateOverlay({ candidate_id: "c1", overlay_geojson: candFc }, studyFc);
  assert.equal(picked?.features.length, 1);
  assert.equal(picked?.features[0].properties?.candidate_id, "c1");

  const fallback = extractCandidateOverlay({ candidate_id: "c2", overlay_geojson: emptyFc }, studyFc);
  assert.equal(fallback?.features.length, 1);
  assert.equal(fallback?.features[0].properties?.candidate_id, "study");

  const none = extractCandidateOverlay({ candidate_id: "c3", overlay_geojson: null }, emptyFc);
  assert.equal(none, null);
});

test("safeJsonObjectParse handles blank, valid objects, and rejects non-object or malformed JSON", () => {
  assert.deepEqual(safeJsonObjectParse(""), { value: undefined, error: null });
  assert.deepEqual(safeJsonObjectParse("   "), { value: undefined, error: null });

  const ok = safeJsonObjectParse('{"max_far": 2.2, "max_height_m": 54}');
  assert.equal(ok.error, null);
  assert.deepEqual(ok.value, { max_far: 2.2, max_height_m: 54 });

  const arr = safeJsonObjectParse("[1, 2, 3]");
  assert.equal(arr.value, undefined);
  assert.ok(arr.error && arr.error.length > 0);

  const prim = safeJsonObjectParse('"hello"');
  assert.equal(prim.value, undefined);
  assert.ok(prim.error && prim.error.length > 0);

  const bad = safeJsonObjectParse("{bad json");
  assert.equal(bad.value, undefined);
  assert.ok(bad.error && bad.error.length > 0);
});

test("overlay.ts assigns exact semantic RGBA colors for all 9 L6-F cognition and design-lock layers", () => {
  const expected: Array<[string, [number, number, number, number], [number, number, number, number]]> = [
    ["human_design_lock", [124, 58, 237, 245], [124, 58, 237, 88]],
    ["forbid_building_zone", [220, 38, 38, 245], [220, 38, 38, 92]],
    ["morphology_critic_flag", [234, 88, 12, 245], [234, 88, 12, 92]],
    ["rebalanced_infill_building", [0, 113, 227, 240], [0, 113, 227, 82]],
    ["pareto_frontier_building", [14, 116, 144, 235], [14, 116, 144, 78]],
    ["human_diff_moved", [79, 70, 229, 240], [79, 70, 229, 84]],
    ["human_diff_resized", [217, 119, 6, 240], [217, 119, 6, 84]],
    ["human_diff_added", [22, 163, 74, 240], [22, 163, 74, 84]],
    ["human_diff_deleted", [225, 29, 72, 245], [225, 29, 72, 92]],
  ];

  const rgbStrings = new Set<string>();
  for (const [layer, strokeRgba, fillRgba] of expected) {
    assert.deepEqual(color(polyFeature({ layer }), "", false), strokeRgba, `${layer} stroke via layer`);
    assert.deepEqual(color(polyFeature({ layer }), "", true), fillRgba, `${layer} fill via layer`);
    assert.deepEqual(color(polyFeature({ kind: layer }), "", false), strokeRgba, `${layer} stroke via kind`);
    assert.deepEqual(color(polyFeature({ kind: layer }), "", true), fillRgba, `${layer} fill via kind`);
    rgbStrings.add(strokeRgba.slice(0, 3).join(","));
  }
  assert.equal(rgbStrings.size, 9, "all 9 L6-F semantic layers must have distinct RGB hues");
});
