import assert from "node:assert/strict";
import test from "node:test";
import {
  artifactKindLabel,
  cartographyStatusMeta,
  classifyStreetCanyonRatio,
  computeStreetCanyonEnclosure,
  CONTROL_SHEET_SCALE_OPTIONS,
  DEFAULT_DIAGRAM_SPEC_JSON,
  DEFAULT_STREET_ZONES,
  detectRawCoordsInDiagramSpec,
  formatCartographyMetric,
  formatCartographyWarning,
  formatContinuityRatioPct,
  formatRegulatoryIndicatorBadge,
  isRawCoordsForbiddenError,
  MISSING_DATA_LABEL,
  MISSING_REGULATORY_LABEL,
  parseDiagramSpecJson,
  SECTION_WIDTH_TOLERANCE_M,
  summarizeCartographyArtifacts,
  validateSectionWidthConservation,
} from "../src/features/harness/cartographyLogic.ts";
import {
  DELIVERY_SUBTABS,
  normalizeDeliverySubTab,
} from "../src/features/harness/deliveryStudioLogic.ts";
import { color } from "../src/features/harness/overlay.ts";
import { WORKSTATION_CORE_TABS } from "../src/features/harness/workspaceState.ts";
import type { CartographyArtifactsListResponse } from "../src/features/harness/cartographyClient.ts";

test("live section width conservation validator enforces 0.01m tolerance and outside-redline frontage rules", () => {
  assert.equal(SECTION_WIDTH_TOLERANCE_M, 0.01);

  // Default preset must conserve cleanly out of the box (18m)
  const preset = validateSectionWidthConservation(18, DEFAULT_STREET_ZONES);
  assert.equal(preset.validInput, true);
  assert.equal(preset.conserved, true);
  assert.equal(preset.widthDeltaM, 0);
  assert.equal(preset.tone, "ok");

  // Exact tolerance boundary: +0.01m and -0.01m MUST pass
  const plusTol = validateSectionWidthConservation(18, [
    { kind: "sidewalk", width_m: 3.01 },
    { kind: "motor_lane", width_m: 12.0 },
    { kind: "sidewalk", width_m: 3.0 },
  ]);
  assert.equal(plusTol.conserved, true);
  assert.equal(plusTol.widthDeltaM, 0.01);
  assert.equal(plusTol.tone, "ok");

  const minusTol = validateSectionWidthConservation(18, [
    { kind: "sidewalk", width_m: 2.99 },
    { kind: "motor_lane", width_m: 12.0 },
    { kind: "sidewalk", width_m: 3.0 },
  ]);
  assert.equal(minusTol.conserved, true);
  assert.equal(minusTol.widthDeltaM, -0.01);

  // Beyond tolerance (+0.02m / -0.50m) MUST fail conservation
  const overTol = validateSectionWidthConservation(18, [
    { kind: "sidewalk", width_m: 3.02 },
    { kind: "motor_lane", width_m: 12.0 },
    { kind: "sidewalk", width_m: 3.0 },
  ]);
  assert.equal(overTol.validInput, true);
  assert.equal(overTol.conserved, false);
  assert.equal(overTol.widthDeltaM, 0.02);
  assert.equal(overTol.tone, "blocked");

  const shortTol = validateSectionWidthConservation(18, [
    { kind: "sidewalk", width_m: 2.5 },
    { kind: "motor_lane", width_m: 12.0 },
    { kind: "sidewalk", width_m: 3.0 },
  ]);
  assert.equal(shortTol.conserved, false);
  assert.equal(shortTol.widthDeltaM, -0.5);
  assert.match(shortTol.badgeText, /17\.50/);

  // Outside-redline frontage zones at leading/trailing edges are EXCLUDED from redline sum,
  // but contribute to effective setbacks and total corridor width
  const withFrontage = validateSectionWidthConservation(
    18,
    [
      { kind: "frontage", width_m: 3.5, outside_redline: true },
      { kind: "sidewalk", width_m: 3.0 },
      { kind: "motor_lane", width_m: 12.0 },
      { kind: "sidewalk", width_m: 3.0 },
      { kind: "frontage", width_m: 2.5, outside_redline: true },
    ],
    2.0, // smaller than leading frontage 3.5 -> effective left setback = 3.5
    4.0, // larger than trailing frontage 2.5 -> effective right setback = 4.0
  );
  assert.equal(withFrontage.validInput, true);
  assert.equal(withFrontage.conserved, true);
  assert.equal(withFrontage.redlineZoneSumM, 18);
  assert.equal(withFrontage.outsideLeftSumM, 3.5);
  assert.equal(withFrontage.outsideRightSumM, 2.5);
  assert.equal(withFrontage.effectiveLeftSetbackM, 3.5);
  assert.equal(withFrontage.effectiveRightSetbackM, 4.0);
  assert.equal(withFrontage.totalCorridorWidthM, 25.5);

  // Sandwiched outside_redline zone inside redline MUST be rejected
  const sandwiched = validateSectionWidthConservation(18, [
    { kind: "sidewalk", width_m: 3.0 },
    { kind: "frontage", width_m: 2.0, outside_redline: true },
    { kind: "motor_lane", width_m: 15.0 },
  ]);
  assert.equal(sandwiched.validInput, false);
  assert.equal(sandwiched.conserved, false);
  assert.ok(sandwiched.placementError);
  assert.equal(sandwiched.tone, "blocked");

  // All zones outside redline or invalid widths MUST fail honestly
  const noInRedline = validateSectionWidthConservation(18, [
    { kind: "frontage", width_m: 3.0, outside_redline: true },
  ]);
  assert.equal(noInRedline.validInput, false);
  assert.equal(noInRedline.conserved, false);

  const badRedline = validateSectionWidthConservation(0, [{ kind: "sidewalk", width_m: 3.0 }]);
  assert.equal(badRedline.validInput, false);
  assert.equal(badRedline.conserved, false);
  assert.equal(badRedline.tone, "insufficient_data");

  const badZoneW = validateSectionWidthConservation(18, [
    { kind: "sidewalk", width_m: -2 },
    { kind: "motor_lane", width_m: 20 },
  ]);
  assert.equal(badZoneW.validInput, false);
  assert.ok(badZoneW.zoneError);
});

test("D/H street canyon classifier enforces C3 null honesty and matches all 4 enclosure bands", () => {
  // Missing / invalid ratio MUST emit C3 missing label (never 0)
  for (const missing of [null, undefined, Number.NaN, Number.POSITIVE_INFINITY, 0, -1]) {
    const res = classifyStreetCanyonRatio(missing);
    assert.equal(res.ratio, null);
    assert.equal(res.tone, "insufficient_data");
    assert.equal(res.display, MISSING_DATA_LABEL);
    assert.match(res.label, /待补录/);
  }

  // Exact 4 bands matching backend street_sections.py
  assert.equal(classifyStreetCanyonRatio(0.75).label, "紧凑亲密");
  assert.equal(classifyStreetCanyonRatio(1.0).label, "宜人街谷");
  assert.equal(classifyStreetCanyonRatio(1.0).tone, "ok");
  assert.equal(classifyStreetCanyonRatio(2.0).label, "宜人街谷");
  assert.equal(classifyStreetCanyonRatio(2.5).label, "适度开敞");
  assert.equal(classifyStreetCanyonRatio(3.0).label, "适度开敞");
  assert.equal(classifyStreetCanyonRatio(3.5).label, "开敞疏离");

  // Computing from corridor width & optional building heights: missing BOTH heights -> null (C3)
  const noHeights = computeStreetCanyonEnclosure(24, null, null);
  assert.equal(noHeights.ratio, null);
  assert.equal(noHeights.avgHeightM, null);
  assert.equal(noHeights.tone, "insufficient_data");
  assert.equal(noHeights.display, MISSING_DATA_LABEL);

  // Single-sided building height
  const oneSide = computeStreetCanyonEnclosure(27, 18, null);
  assert.equal(oneSide.avgHeightM, 18);
  assert.equal(oneSide.ratio, 1.5);
  assert.equal(oneSide.label, "宜人街谷");
  assert.equal(oneSide.tone, "ok");

  // Dual-sided building heights
  const bothSides = computeStreetCanyonEnclosure(24, 12, 24);
  assert.equal(bothSides.avgHeightM, 18);
  assert.equal(bothSides.ratio, 1.333);
  assert.equal(bothSides.label, "宜人街谷");
});

test("C3 regulatory indicator badge and metric formatters preserve genuine 0 and surface 未核定（待补录）", () => {
  assert.equal(MISSING_REGULATORY_LABEL, "未核定（待补录）");

  const missingBadge = formatRegulatoryIndicatorBadge({
    key: "far_max",
    label: "容积率上限",
    value: null,
    display: "未核定（待补录）",
    source: "missing",
    verified: false,
  });
  assert.equal(missingBadge.missing, true);
  assert.equal(missingBadge.display, MISSING_REGULATORY_LABEL);
  assert.equal(missingBadge.tone, "warn");
  assert.equal(missingBadge.sourceLabel, "待补录");

  // Explicit numeric 0 MUST NOT be misclassified as missing!
  const explicitZero = formatRegulatoryIndicatorBadge({
    key: "min_green_ratio_pct",
    label: "绿地率下限",
    value: 0,
    display: "0%",
    source: "locked_ledger",
    verified: true,
  });
  assert.equal(explicitZero.missing, false);
  assert.equal(explicitZero.display, "0%");
  assert.equal(explicitZero.tone, "ok");
  assert.equal(explicitZero.sourceLabel, "法定条件锁定");

  const callerUnverified = formatRegulatoryIndicatorBadge({
    key: "max_height_m",
    label: "建筑限高",
    value: 36,
    display: "36.0 m",
    source: "caller_unverified",
    verified: false,
  });
  assert.equal(callerUnverified.missing, false);
  assert.equal(callerUnverified.verified, false);
  assert.equal(callerUnverified.tone, "neutral");

  // Metric & continuity ratio honest formatters
  assert.equal(formatCartographyMetric(null, " m"), MISSING_DATA_LABEL);
  assert.equal(formatCartographyMetric(Number.NaN, " m"), MISSING_DATA_LABEL);
  assert.equal(formatCartographyMetric(0, " m", 1), "0 m");
  assert.equal(formatCartographyMetric(-0, " m", 1), "0 m");
  assert.equal(formatCartographyMetric(42.567, " m", 2), "42.57 m");

  assert.equal(formatContinuityRatioPct(null), MISSING_DATA_LABEL);
  assert.equal(formatContinuityRatioPct(undefined), MISSING_DATA_LABEL);
  assert.equal(formatContinuityRatioPct(0), "0%");
  assert.equal(formatContinuityRatioPct(0.684), "68.4%");
  assert.equal(formatContinuityRatioPct(1), "100%");
});

test("C2 raw-coordinate client pre-check rejects raw coords/keys/WKT while allowing OSM digit-only IDs", () => {
  // Legitimate semantic spec including OSM unsigned digit-only IDs MUST PASS
  const cleanSpec = {
    axes: [
      { label: "人民大街活力主轴", style: "primary", road_refs: ["518392014", "518392015", "road_01"] },
    ],
    cores: [
      { label: "核心枢纽广场", anchor_id: "518392014", parcel_ref: "101" },
    ],
    clusters: [
      { label: "历史文保片区", member_refs: ["101", "102", "parcel_03"] },
    ],
    corridors: [
      { label: "站前视线通廊", from_ref: "518392014", to_ref: "518392019" },
    ],
    gateways: [{ label: "北门户", anchor_id: "900123" }],
  };
  const cleanCheck = detectRawCoordsInDiagramSpec(cleanSpec);
  assert.equal(cleanCheck.hasRawCoords, false);
  assert.deepEqual(cleanCheck.offenders, []);
  assert.equal(cleanCheck.message, null);

  // Forbidden coordinate keys, camelCase variants, numeric pairs, WKT, and embedded JSON MUST BE REJECTED
  const badSamples: Array<[string, unknown]> = [
    ["coordinates key", { axes: [{ label: "主轴", coordinates: [[125.32, 43.88]] }] }],
    ["lon key", { cores: [{ label: "核心", lon: 125.32 }] }],
    ["lat key", { cores: [{ label: "核心", lat: 43.88 }] }],
    ["xCoord camelCase key", { cores: [{ label: "核心", xCoord: 500000 }] }],
    ["yCoord camelCase key", { cores: [{ label: "核心", yCoord: 4860000 }] }],
    ["geometry key", { axes: [{ label: "主轴", geometry: { type: "LineString" } }] }],
    ["bbox key", { bbox: [125.3, 43.8, 125.4, 43.9] }],
    ["numeric coordinate array", { cores: [{ label: "核心", pos: [125.32, 43.88] }] }],
    ["raw number array in ref list", { axes: [{ label: "主轴", road_refs: [518392014, 518392015] }] }],
    ["scalar non-string ref number", { cores: [{ label: "核心", anchor_id: 123 }] }],
    ["scalar non-string ref bool", { cores: [{ label: "核心", ref: true }] }],
    ["float string pair in ref list", { axes: [{ label: "主轴", road_refs: ["125.32", "43.88"] }] }],
    ["WKT point string", { cores: [{ label: "POINT(125.32 43.88)", anchor_id: "p1" }] }],
    ["coord pair string", { cores: [{ label: "125.32, 43.88", anchor_id: "p1" }] }],
    ["embedded JSON coords", { cores: [{ note: '{"lon": 125.32, "lat": 43.88}', anchor_id: "p1" }] }],
  ];

  for (const [desc, sample] of badSamples) {
    const res = detectRawCoordsInDiagramSpec(sample);
    assert.equal(res.hasRawCoords, true, `expected C2 raw-coord rejection for ${desc}`);
    assert.ok(res.offenders.length > 0, `expected non-empty offenders for ${desc}`);
    assert.ok(res.message && res.message.includes("RAW_COORDINATES_FORBIDDEN"));
  }

  // parseDiagramSpecJson integrates JSON parsing + C2 check
  const okParsed = parseDiagramSpecJson(JSON.stringify(cleanSpec));
  assert.equal(okParsed.error, null);
  assert.equal(okParsed.rawCoordOffenders.length, 0);
  assert.ok(okParsed.spec);

  const badJson = parseDiagramSpecJson("{invalid");
  assert.ok(badJson.error);
  assert.equal(badJson.spec, null);

  const arrayRoot = parseDiagramSpecJson("[[125.32, 43.88]]");
  assert.ok(arrayRoot.error);
  assert.equal(arrayRoot.spec, null);

  const rawCoordParsed = parseDiagramSpecJson(JSON.stringify({ cores: [{ xCoord: 125.32 }] }));
  assert.ok(rawCoordParsed.rawCoordOffenders.length > 0);
  assert.equal(rawCoordParsed.spec, null);

  assert.equal(isRawCoordsForbiddenError({ code: "RAW_COORDINATES_FORBIDDEN", message: "blocked" }), true);
  assert.equal(isRawCoordsForbiddenError(new Error("RAW_COORDINATES_FORBIDDEN: lon not allowed")), true);
  assert.equal(isRawCoordsForbiddenError(new Error("INTERNAL_ERROR")), false);
});

test("artifact list summarizer, warning formatter, and DeliverySubTab cartography aliases work cleanly", () => {
  // DeliverySubTab aliases & 3-core-tab invariant
  assert.equal(WORKSTATION_CORE_TABS.length, 3);
  assert.deepEqual(
    DELIVERY_SUBTABS.map(([id]) => id),
    ["s6", "reporting", "figures", "cartography"],
  );
  assert.equal(DELIVERY_SUBTABS.find(([id]) => id === "cartography")?.[1], "控规图则与断面");

  for (const alias of [
    "cartography",
    "CARTOGRAPHY",
    "control-sheet",
    "control_sheet",
    "street-section",
    "street_section",
    "elevation",
    "diagram",
  ]) {
    assert.equal(normalizeDeliverySubTab(alias), "cartography", `expected ${alias} -> cartography`);
  }
  assert.equal(normalizeDeliverySubTab("s6"), "s6");
  assert.equal(normalizeDeliverySubTab("reporting"), "reporting");
  assert.equal(normalizeDeliverySubTab("figures"), "figures");
  assert.equal(normalizeDeliverySubTab("unknown_tab"), null);

  // Artifact summarizer empty vs populated
  const emptySum = summarizeCartographyArtifacts(null);
  assert.equal(emptySum.totalCount, 0);
  assert.equal(emptySum.hasArtifacts, false);
  assert.equal(emptySum.counts.control_unit_sheet, 0);

  const sampleResp: CartographyArtifactsListResponse = {
    project_id: "proj_demo",
    total_count: 3,
    counts: {
      control_unit_sheet: 1,
      street_section: 1,
      streetscape_elevation: 0,
      structure_diagram: 1,
    },
    items: [
      {
        artifact_id: "sheet_01",
        artifact_kind: "control_unit_sheet",
        title: "A-01 分地块法定图则卡",
        status: "ok",
        reason_code: "OK",
        created_at: "2026-12-27T06:00:00Z",
        available_formats: ["svg", "png", "dxf"],
        download_urls: { svg: "/a", png: "/b", dxf: "/c" },
      },
      {
        artifact_id: "sec_01",
        artifact_kind: "street_section",
        title: "人民大街横断面",
        status: "ok",
        reason_code: "OK",
        created_at: "2026-12-27T06:05:00Z",
        available_formats: ["svg", "png", "dxf"],
        download_urls: { svg: "/a", png: "/b", dxf: "/c" },
      },
      {
        artifact_id: "sdiag_01",
        artifact_kind: "structure_diagram",
        title: "一轴两带空间结构图",
        status: "ok",
        reason_code: "OK",
        created_at: "2026-12-27T06:10:00Z",
        available_formats: ["svg", "png"],
        download_urls: { svg: "/a", png: "/b" },
      },
    ],
    disclaimer: "test",
  };
  const popSum = summarizeCartographyArtifacts(sampleResp);
  assert.equal(popSum.totalCount, 3);
  assert.equal(popSum.hasArtifacts, true);
  assert.equal(popSum.counts.control_unit_sheet, 1);
  assert.equal(popSum.counts.street_section, 1);
  assert.equal(popSum.counts.streetscape_elevation, 0);
  assert.equal(popSum.counts.structure_diagram, 1);
  assert.match(popSum.summaryText, /3/);
  assert.equal(artifactKindLabel("control_unit_sheet"), "控规法定图则卡");
  assert.equal(artifactKindLabel("street_section"), "街道横断面");
  assert.equal(artifactKindLabel("streetscape_elevation"), "街景立面天际线");
  assert.equal(artifactKindLabel("structure_diagram"), "空间结构意向图");
  assert.equal(cartographyStatusMeta("ok").tone, "ok");
  assert.equal(cartographyStatusMeta("blocked").tone, "blocked");
  assert.equal(cartographyStatusMeta("insufficient_data").tone, "insufficient_data");

  // Warning formatter
  assert.equal(formatCartographyWarning("普通告警"), "普通告警");
  assert.equal(
    formatCartographyWarning({ code: "NARROW_SIDEWALK_CJJ37", message: "人行道净宽不足 2.0m" }),
    "人行道净宽不足 2.0m",
  );
  assert.equal(formatCartographyWarning({ code: "PIPE_CONFLICT" }), "PIPE_CONFLICT");

  // Review regression assertions: 1:10000 scale, road_refs default template, null drift honesty, 0m height parity
  assert.ok(CONTROL_SHEET_SCALE_OPTIONS.some((opt) => opt.value === "10000"));
  const defaultSpec = JSON.parse(DEFAULT_DIAGRAM_SPEC_JSON);
  assert.ok(Array.isArray(defaultSpec.axes?.[0]?.road_refs));
  assert.equal(defaultSpec.axes?.[0]?.via_refs, undefined);
  assert.equal(formatCartographyMetric(null, " m", 2), MISSING_DATA_LABEL);
  const zeroH = computeStreetCanyonEnclosure(18, 0, 0);
  assert.equal(zeroH.ratio, 18);
  assert.equal(zeroH.label, "开敞疏离");
});

test("overlay.ts maps all 12 L6-E cartography layers with renderer.py hex-hue parity", () => {
  const poly = {
    type: "Polygon" as const,
    coordinates: [[[116.4, 39.9], [116.401, 39.9], [116.401, 39.901], [116.4, 39.9]]],
  };
  const mk = (props: Record<string, unknown>) => ({
    type: "Feature" as const,
    geometry: poly,
    properties: { feature_ref: "carto_f1", ...props },
  });
  const genericDefault = [90, 74, 201];

  // Exact hex-to-RGB parity with desktop/backend/harness_figures/renderer.py:349-376
  const expected: Array<[string, [number, number, number], Record<string, unknown>?]> = [
    ["control_redline", [215, 0, 21]],             // #D70015
    ["control_setback", [190, 24, 93]],            // #BE185D
    ["control_no_access", [220, 38, 38]],          // #DC2626
    ["control_entry_arrow", [29, 78, 216]],        // #1D4ED8
    ["streetscape_corridor_axis", [15, 118, 110]], // #0F766E
    ["streetscape_facade_building", [29, 78, 216]], // #1D4ED8 default
    ["diagram_axis", [234, 88, 12]],               // #EA580C
    ["diagram_core", [220, 38, 38]],               // #DC2626
    ["diagram_cluster", [124, 58, 237]],           // #7C3AED
    ["diagram_corridor", [2, 132, 199]],           // #0284C7
    ["diagram_gateway", [185, 28, 28]],            // #B91C1C
    ["diagram_renewal_action", [15, 118, 110]],    // #0F766E
  ];

  for (const [layer, rgb] of expected) {
    const strokeByLayer = color(mk({ layer }), "", false);
    const fillByLayer = color(mk({ layer }), "", true);
    const strokeByKind = color(mk({ kind: layer }), "", false);
    assert.notDeepEqual(strokeByLayer.slice(0, 3), genericDefault, `${layer} must not fall back to generic purple`);
    assert.deepEqual(strokeByLayer.slice(0, 3), rgb, `${layer} stroke RGB must match renderer.py`);
    assert.deepEqual(fillByLayer.slice(0, 3), rgb, `${layer} fill RGB must match renderer.py`);
    assert.deepEqual(strokeByKind.slice(0, 3), rgb, `${layer} kind RGB must match renderer.py`);
  }

  // control_redline is outline-only (transparent fill matching renderer.py face="none")
  assert.equal(color(mk({ layer: "control_redline" }), "", true)[3], 0);
  assert.ok(color(mk({ layer: "control_redline" }), "", false)[3] >= 230);

  // streetscape_facade_building 3-way semantic split matching renderer.py:360-364
  assert.deepEqual(
    color(mk({ layer: "streetscape_facade_building", breaches_height_limit: true }), "", false).slice(0, 3),
    [220, 38, 38], // #DC2626 height-limit breach
  );
  assert.deepEqual(
    color(mk({ layer: "streetscape_facade_building", role: "heritage_protected" }), "", false).slice(0, 3),
    [180, 83, 9], // #B45309 heritage protected
  );
  assert.deepEqual(
    color(mk({ layer: "streetscape_facade_building", role: "standard" }), "", false).slice(0, 3),
    [29, 78, 216], // #1D4ED8 standard projected facade
  );
});
