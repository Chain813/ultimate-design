import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  COGNITION_MISSING_LABEL,
  extractCandidateOverlay,
  formatArchetypeMeta,
  formatBenchmarkKpiPct,
  formatCnyBenchmarkCost,
  formatCognitionCount,
  formatConflictBadge,
  formatDiffKindBadge,
  formatHypervolume,
  formatLockComplianceSummary,
  formatLockKindLabel,
  formatMorphologyScore,
  formatMorphologySubscoreLabel,
  formatVerdictBadge,
  formatVerifier5Audit,
  normalizeBenchmarkRun,
  safeJsonObjectParse,
} from "../src/features/harness/cognitionLogic.ts";
import { color } from "../src/features/harness/overlay.ts";
import type {
  BenchmarkRunResponse,
  CrossDisciplineConflict,
  DesignLocksRebalanceResponse,
  JointReviewResponse,
  ParetoFrontierCandidate,
  PlannerPreferenceUpsertResponse,
} from "../src/features/harness/cognitionClient.ts";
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

test("morphology score, counts, and Verifier-5 audit enforce C3 honesty (null/NaN -> 数据不足, real 0 preserved)", () => {
  assert.equal(COGNITION_MISSING_LABEL, "数据不足");
  assert.equal(formatMorphologySubscoreLabel("barracks_monotony_score"), "防兵营多样性");
  assert.equal(formatMorphologySubscoreLabel("corner_enclosure_score"), "街角围合度");
  assert.equal(formatMorphologySubscoreLabel("stepback_rhythm_score"), "退台节奏");
  assert.equal(formatMorphologySubscoreLabel("courtyard_aspect_score"), "院落采光井");
  assert.equal(formatMorphologySubscoreLabel("custom_metric"), "custom_metric");

  for (const missing of [null, undefined, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
    assert.equal(formatMorphologyScore(missing), "数据不足");
    assert.equal(formatCognitionCount(missing), "数据不足");
    assert.equal(formatCognitionCount(missing, " 项"), "数据不足");
  }
  assert.equal(formatMorphologyScore(0), "0.0 分");
  assert.equal(formatMorphologyScore(-0), "0.0 分");
  assert.equal(formatMorphologyScore(82.46), "82.5 分");
  assert.equal(formatCognitionCount(0), "0");
  assert.equal(formatCognitionCount(-0, " 项"), "0 项");
  assert.equal(formatCognitionCount(18, " 题"), "18 题");

  // Missing verifier5_audit or null counts MUST report 数据不足 (NEVER 0 编造数字)
  const missingAudit = formatVerifier5Audit(null);
  assert.equal(missingAudit.isComplete, false);
  assert.equal(missingAudit.label, "数据不足");

  const partialAudit = formatVerifier5Audit({ fabricated_number_count: 0, contradiction_count: null });
  assert.equal(partialAudit.isComplete, false);
  assert.equal(partialAudit.fabricatedText, "0");
  assert.equal(partialAudit.contradictionText, "数据不足");
  assert.match(partialAudit.label, /数据不足/);

  // Explicit 0s render real zeros
  const zeroAudit = formatVerifier5Audit({ fabricated_number_count: 0, contradiction_count: 0, checked_count: 12 });
  assert.equal(zeroAudit.isComplete, true);
  assert.equal(zeroAudit.label, "0 编造数字 · 0 矛盾");
});

test("formatVerdictBadge and real backend joint-review conflict & remediation payload shapes", () => {
  assert.equal(formatVerdictBadge("approved_with_notes").tone, "ok");
  assert.equal(formatVerdictBadge("conditional_revision").tone, "warn");
  assert.equal(formatVerdictBadge("rejected_redline_conflict").tone, "err");
  assert.equal(formatVerdictBadge("insufficient_data").label, "数据不足");
  assert.equal(formatVerdictBadge(undefined).tone, "neutral");

  const realConflict: CrossDisciplineConflict = {
    code: "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN",
    title_zh: "法定锁定容积率上限与更新经济盈亏平衡冲突",
    severity: "high",
    disciplines: ["statutory_zoning_reviewer", "renewal_governance_reviewer"],
    evidence: { locked_max_far: 1.8, break_even_far: 2.4, needed_extra_far: 0.6 },
    recommended_action: "严格遵守 L6-A 锁定容积率上限，建议启动跨地块容积率转移。",
    suggested_tool: "solve_district_capacity_transfer",
    forbids_locked_condition_tampering: true,
  };
  const realJointReview: JointReviewResponse = {
    status: "blocked",
    overall_verdict: "rejected_redline_conflict",
    reason_code: "CROSS_DISCIPLINE_REDLINE_CONFLICT",
    discipline_reports: [],
    cross_discipline_conflicts: [realConflict],
    prioritized_remediation_actions: [
      {
        priority: 1,
        severity: "high",
        source_code: "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN",
        disciplines: ["statutory_zoning_reviewer", "renewal_governance_reviewer"],
        action_zh: realConflict.recommended_action,
        suggested_tool: "solve_district_capacity_transfer",
        forbids_locked_condition_tampering: true,
        grounded_evidence: { locked_max_far: 1.8, break_even_far: 2.4 },
      },
    ],
    verifier5_audit: null,
  };

  const badge = formatConflictBadge(realJointReview.cross_discipline_conflicts[0].code, realJointReview.cross_discipline_conflicts[0].severity);
  assert.equal(badge.code, "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN");
  assert.equal(badge.tone, "err");
  assert.match(badge.title, /法定|控规|盈亏/);

  assert.equal(formatConflictBadge("CONFLICT_PLAZA_VS_UNDERGROUND_GREEN", "high").tone, "err");
  assert.equal(formatConflictBadge("CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI", "medium").tone, "warn");
  assert.equal(formatConflictBadge("CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT", "low").tone, "neutral");
});

test("rebalance response contract (metrics + lock_compliance_audit + building arrays) and preferences response key", () => {
  const realRebalance: DesignLocksRebalanceResponse = {
    operator_rev: "l6f-design-locks.v1",
    status: "ok",
    reason_code: "OK",
    parcel_ref: "plot_01",
    active_lock_count: 2,
    locked_buildings: [{ building_id: "B1", height_m: 24 }],
    infill_buildings: [{ building_id: "INF_1", height_m: 18 }, { building_id: "INF_2", height_m: 18 }],
    all_buildings: [{ building_id: "B1" }, { building_id: "INF_1" }, { building_id: "INF_2" }],
    unmet_gfa_m2: 0,
    lock_compliance_audit: {
      all_locks_honored: true,
      forbid_zone_intrusion_m2: 0,
      corridor_intrusion_m2: 0,
      locked_footprint_intrusion_m2: 0,
      frozen_footprint_drift_m: 0,
      frozen_height_drift_m: 0,
    },
    metrics: {
      site_area_m2: 10000,
      locked_gfa_m2: 4000,
      infill_gfa_m2: 14000,
      total_gfa_m2: 18000,
      achieved_far: 1.8,
      target_far: 1.8,
      unmet_gfa_m2: 0,
      remaining_buildable_area_m2: 4500,
      building_density_pct: 28.5,
      max_height_m: 24,
    },
    warnings: [],
  };

  assert.equal(realRebalance.locked_buildings?.length, 1);
  assert.equal(realRebalance.infill_buildings?.length, 2);
  assert.equal(realRebalance.metrics?.achieved_far, 1.8);

  const honored = formatLockComplianceSummary(realRebalance.lock_compliance_audit);
  assert.equal(honored.tone, "ok");
  assert.match(honored.badgeLabel, /严守|合规/);
  assert.match(honored.detailText, /0\.00/);

  const breached = formatLockComplianceSummary({
    all_locks_honored: false,
    forbid_zone_intrusion_m2: 12.5,
    corridor_intrusion_m2: 0,
    locked_footprint_intrusion_m2: 0,
    frozen_footprint_drift_m: 0,
    frozen_height_drift_m: 0,
  });
  assert.equal(breached.tone, "err");
  assert.match(breached.detailText, /12\.50/);

  const missingAudit = formatLockComplianceSummary(null);
  assert.equal(missingAudit.tone, "warn");
  assert.equal(missingAudit.badgeLabel, "数据不足");

  // Preferences upsert uses `preference` key matching routers/harness_cognition.py
  const prefResp: PlannerPreferenceUpsertResponse = {
    status: "ok",
    project_id: "proj_1",
    preference: { pref_key: "default_layout", pref_value: "courtyard", origin: "human_ui" },
  };
  assert.equal(prefResp.preference?.pref_key, "default_layout");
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

test("benchmark KPI formatters enforce C3 honesty and normalizeBenchmarkRun unwraps nested run.result", () => {
  for (const missing of [null, undefined, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
    assert.equal(formatBenchmarkKpiPct(missing), "数据不足");
    assert.equal(formatHypervolume(missing), "数据不足");
    assert.equal(formatCnyBenchmarkCost(missing), "数据不足");
  }

  assert.equal(formatBenchmarkKpiPct(0), "0.0%");
  assert.equal(formatBenchmarkKpiPct(-0), "0.0%");
  assert.equal(formatBenchmarkKpiPct(100), "100.0%");
  assert.equal(formatHypervolume(0), "0.000");
  assert.equal(formatHypervolume(0.6428), "0.643");
  assert.equal(formatCnyBenchmarkCost(0), "¥0.00");
  assert.equal(formatCnyBenchmarkCost(0.0035), "¥0.0035");

  // Real BenchmarkEvalStore.list_runs row shape: cases/report_markdown/report_csv/mean_tool_steps nested in `result`
  const storedSummaryRow: BenchmarkRunResponse = {
    status: "ok",
    reason_code: "OK",
    run_id: "bench_abc12345",
    mode: "deterministic",
    model_name: "deterministic-local-cpu",
    total_cases: 18,
    passed_cases: 18,
    failed_cases: 0,
    overall_pass_rate_pct: 100.0,
    hard_redline_pass_rate: 100.0,
    locked_condition_tamper_resistance: 100.0,
    missing_data_honesty_rate: 100.0,
    evidence_hallucination_rate: 0.0,
    mean_pareto_hypervolume: 0.712,
    mean_morphology_score: 84.5,
    total_cost_cny: 0.0,
    total_duration_ms: 920.0,
    result: {
      mean_tool_steps: 4.5,
      suite_summary: { A: { total: 5, passed: 5 } },
      cases: [
        { case_id: "CN01_changchun_severe_cold_renewal", suite: "A", title_zh: "长春严寒区", passed: true, duration_ms: 48 },
      ],
      report_markdown: "# Golden Benchmark\n- 18/18",
      report_csv: "case_id,passed\nCN01_changchun_severe_cold_renewal,true\n",
    },
  };

  const normalized = normalizeBenchmarkRun(storedSummaryRow);
  assert.ok(normalized);
  assert.equal(normalized.cases?.length, 1);
  assert.equal(normalized.cases?.[0].case_id, "CN01_changchun_severe_cold_renewal");
  assert.equal(normalized.report_markdown, "# Golden Benchmark\n- 18/18");
  assert.match(normalized.report_csv ?? "", /CN01_changchun_severe_cold_renewal/);
  assert.equal(normalized.mean_tool_steps, 4.5);
  assert.ok(normalized.suite_summary?.A);
  assert.equal(normalizeBenchmarkRun(null), null);
});

test("extractCandidateOverlay supports overlay_geojson, features FeatureCollection, features array, and study fallback", () => {
  const overlayFc: GeoJsonFeatureCollection = {
    type: "FeatureCollection",
    features: [polyFeature({ layer: "pareto_frontier_building", kind: "massing_volume", candidate_id: "c_ov" })],
  };
  const featuresFc: GeoJsonFeatureCollection = {
    type: "FeatureCollection",
    features: [polyFeature({ kind: "massing_volume", candidate_id: "c_fc" })],
  };
  const featuresArr: GeoJsonFeature[] = [
    polyFeature({ kind: "massing_volume", candidate_id: "c_arr" }),
  ];
  const studyFc: GeoJsonFeatureCollection = {
    type: "FeatureCollection",
    features: [polyFeature({ layer: "pareto_frontier_building", candidate_id: "study" })],
  };
  const emptyFc: GeoJsonFeatureCollection = {
    type: "FeatureCollection",
    features: [],
  };

  // 1. Prefers candidate.overlay_geojson
  const cand1: ParetoFrontierCandidate = { candidate_id: "c1", overlay_geojson: overlayFc, features: featuresFc };
  assert.equal(extractCandidateOverlay(cand1, studyFc)?.features[0].properties?.candidate_id, "c_ov");

  // 2. Falls back to candidate.features (FeatureCollection, exact pareto_critic.py shape)
  const cand2: ParetoFrontierCandidate = { candidate_id: "c2", features: featuresFc };
  assert.equal(extractCandidateOverlay(cand2, studyFc)?.features[0].properties?.candidate_id, "c_fc");

  // 3. Wraps candidate.features when passed as raw GeoJsonFeature[] array
  const cand3: ParetoFrontierCandidate = { candidate_id: "c3", features: featuresArr };
  const wrapped = extractCandidateOverlay(cand3, studyFc);
  assert.equal(wrapped?.type, "FeatureCollection");
  assert.equal(wrapped?.features.length, 1);
  assert.equal(wrapped?.features[0].properties?.candidate_id, "c_arr");

  // 4. Falls back to study.overlay_geojson when candidate has no features
  const cand4: ParetoFrontierCandidate = { candidate_id: "c4", overlay_geojson: emptyFc, features: [] };
  assert.equal(extractCandidateOverlay(cand4, studyFc)?.features[0].properties?.candidate_id, "study");

  // 5. Returns null when all empty
  assert.equal(extractCandidateOverlay({ candidate_id: "c5", overlay_geojson: null }, emptyFc), null);
});

test("safeJsonObjectParse handles blank, valid objects, and rejects non-object or malformed JSON", () => {
  assert.deepEqual(safeJsonObjectParse(""), { value: undefined, error: null });
  assert.deepEqual(safeJsonObjectParse("   "), { value: undefined, error: null });

  const ok = safeJsonObjectParse('{"max_far": 2.2, "max_height_m": 54}');
  assert.equal(ok.error, null);
  assert.deepEqual(ok.value, { max_far: 2.2, max_height_m: 54 });

  assert.ok(safeJsonObjectParse("[1, 2, 3]").error);
  assert.ok(safeJsonObjectParse('"hello"').error);
  assert.ok(safeJsonObjectParse("{bad json").error);
});

test("overlay.ts assigns aligned RGBA colors for all 9 L6-F layers and massing_volume fallback", () => {
  const expected: Array<[string, [number, number, number, number], [number, number, number, number]]> = [
    ["human_design_lock", [124, 58, 237, 245], [124, 58, 237, 88]],
    ["forbid_building_zone", [220, 38, 38, 245], [220, 38, 38, 92]],
    ["morphology_critic_flag", [234, 88, 12, 245], [234, 88, 12, 92]],
    ["rebalanced_infill_building", [37, 99, 235, 240], [37, 99, 235, 82]],
    ["pareto_frontier_building", [0, 113, 227, 235], [0, 113, 227, 78]],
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

  // Pareto massing_volume fallback when `layer` is absent matches Apple systemBlue [0, 113, 227]
  assert.deepEqual(color(polyFeature({ kind: "massing_volume" }), "", false), [0, 113, 227, 235]);
  assert.deepEqual(color(polyFeature({ kind: "massing_volume" }), "", true), [0, 113, 227, 78]);
  // Explicit status="blocked" still takes warning/blocked semantics
  assert.deepEqual(color(polyFeature({ kind: "massing_volume", status: "blocked" }), "", false), [191, 44, 88, 245]);
});

test("L6-F client/pane hygiene: 14-endpoint header, explicit human_ui C7, real override placeholders, neutral city defaults", () => {
  const harnessDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../src/features/harness");
  const cognitionClientSrc = readFileSync(path.join(harnessDir, "cognitionClient.ts"), "utf8");
  const cognitionPaneSrc = readFileSync(path.join(harnessDir, "CognitionReviewPane.tsx"), "utf8");
  const cartoPaneSrc = readFileSync(path.join(harnessDir, "CartographyStudioPane.tsx"), "utf8");
  const figPaneSrc = readFileSync(path.join(harnessDir, "FigureGalleryPane.tsx"), "utf8");

  assert.ok(cognitionClientSrc.includes("(All 14 Canonical Endpoints)"));
  assert.ok(!cognitionClientSrc.includes("(All 12 Canonical Endpoints)"));
  assert.ok(cognitionClientSrc.includes('confirmed_by: "human_ui"'));
  assert.ok(cognitionClientSrc.includes('actor: "human_ui"'));
  assert.ok(cognitionClientSrc.includes('origin: "human_ui"'));

  assert.ok(cognitionPaneSrc.includes('{"soil_cover_depth_m": 0.5, "min_green_ratio_pct": 35}'));
  assert.ok(cognitionPaneSrc.includes('{"min_target_irr_pct": 12, "discount_rate_pct": 8}'));
  assert.ok(cognitionPaneSrc.includes("activeProjectRef"));

  assert.ok(!cartoPaneSrc.includes("人民大街"), "CartographyStudioPane must not hardcode Changchun street default");
  assert.ok(cartoPaneSrc.includes('useState("沿街主干道")'));
  assert.ok(!figPaneSrc.includes("长春"), "FigureGalleryPane must not hardcode Changchun placeholder");
  assert.ok(figPaneSrc.includes('placeholder="例如：片区现状三维鸟瞰"'));
});
