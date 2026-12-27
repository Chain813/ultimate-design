import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import type { StandardSolarDay } from "../src/features/harness/modelingClient.ts";
import {
  buildBuildingSemanticEditOps,
  extractModelingOverlay,
  extractSceneBuildings,
  formatBridgeStatusBadge,
  formatFileSizeKb,
  formatInsunits,
  formatLocalOrigin,
  formatRaytrace3dSummary,
  formatSceneSummary,
  MODELING_SUBTABS,
  normalizeModelingSubTab,
  summarizeDxfAudit,
} from "../src/features/harness/modelingLogic.ts";
import { color } from "../src/features/harness/overlay.ts";
import { parseDownloadFilename } from "../src/features/harness/s6Logic.ts";
import {
  getWorkstationTitle,
  WORKSTATION_CORE_TABS,
} from "../src/features/harness/workspaceState.ts";

test("modeling subtab navigation and workstation core tab integration", () => {
  assert.deepEqual(
    MODELING_SUBTABS.map(([id]) => id),
    ["scene", "cad", "sketchup", "blender"],
  );
  assert.equal(normalizeModelingSubTab("scene"), "scene");
  assert.equal(normalizeModelingSubTab("raytrace"), "scene");
  assert.equal(normalizeModelingSubTab("dxf"), "cad");
  assert.equal(normalizeModelingSubTab("SU"), "sketchup");
  assert.equal(normalizeModelingSubTab("bpy"), "blender");
  assert.equal(normalizeModelingSubTab("unknown"), null);

  assert.equal(WORKSTATION_CORE_TABS.length, 3);
  assert.deepEqual(
    WORKSTATION_CORE_TABS.map(([id]) => id),
    ["orchestrator", "solvers", "modeling"],
  );
  assert.equal(getWorkstationTitle("modeling"), "三维建模与 CAD / SketchUp / Blender 联动");
});

test("Scene IR summary formatting preserves null as 数据不足 and formats real metrics", () => {
  assert.equal(formatSceneSummary(null), null);
  assert.equal(formatLocalOrigin(null), "未记录");
  assert.equal(formatLocalOrigin([412345.678, 3391234.5, 0]), "[412345.68, 3391234.50, 0.00]");

  const summary = formatSceneSummary({
    status: "ok",
    scene_id: "scn_001",
    project_id: "p1",
    scene_revision: 3,
    crs_epsg: 4544,
    local_origin_m: [412345.1, 3391234.2, 0],
    metrics: {
      building_count: 2,
      existing_building_count: 1,
      proposed_building_count: 1,
      total_gfa_m2: 12450.5,
      far: null,
      bcr_pct: 28.4,
      max_height_m: 36,
      site_area_m2: 8000,
    },
    scene_ir: {
      cityjson_version: "2.0",
      buildings: [
        { building_id: "b_ex_1", role: "existing" },
        { building_id: "b_pr_1", role: "proposed", podium_floors: 2, tower_floors: 10 },
      ],
    },
  });

  assert.ok(summary);
  assert.equal(summary.revisionLabel, "Rev.3");
  assert.equal(summary.crsLabel, "EPSG:4544");
  assert.equal(summary.cityjsonVersion, "CityJSON 2.0");
  assert.equal(summary.tiles.find((t) => t.key === "buildings")?.value, "2（1/1）");
  assert.equal(summary.tiles.find((t) => t.key === "far")?.value, "数据不足");
  assert.equal(summary.tiles.find((t) => t.key === "gfa")?.value, "12450.5 ㎡");
  assert.equal(extractSceneBuildings({ buildings: [{ building_id: "b1" }, { building_id: "" }] }).length, 1);
});

test("semantic building edit builder validates inputs and emits exact ops", () => {
  const missing = buildBuildingSemanticEditOps({
    buildingId: "",
    podiumFloors: "2",
    towerFloors: "8",
    roofType: "",
    materialId: "",
  });
  assert.ok(missing.error);
  assert.equal(missing.operations.length, 0);

  const zeroSum = buildBuildingSemanticEditOps({
    buildingId: "b_1",
    podiumFloors: "0",
    towerFloors: "0",
    roofType: "",
    materialId: "",
  });
  assert.match(zeroSum.error || "", /大于 0/);

  const valid = buildBuildingSemanticEditOps({
    buildingId: "b_1",
    podiumFloors: "3",
    towerFloors: "9",
    roofType: "gable",
    materialId: "stone_warm",
    parcelId: "p_1",
    setbackM: "6.5",
  });
  assert.equal(valid.error, null);
  assert.deepEqual(
    valid.operations.map((o) => o.op),
    ["set_podium_tower", "set_roof_type", "set_material", "set_parcel_setback"],
  );
  assert.equal(valid.operations[0].params?.podium_floors, 3);
  assert.equal(valid.operations[0].params?.tower_floors, 9);
  assert.equal(valid.operations[3].params?.setback_m, 6.5);
});

test("3D raytrace summary formatting handles occluded view corridors and insufficient data", () => {
  const occluded = formatRaytrace3dSummary({
    status: "blocked",
    scene_id: "scn_1",
    standard_day: "dahan",
    sunlight_3d: { status: "ok", min_sunshine_hours: 2.25, avg_sunshine_hours: 3.5, passed_count: 3, blocked_count: 1 },
    svf_3d: { status: "ok", mean_svf: 0.6124, min_svf: 0.31, max_svf: 0.94 },
    view_corridor_3d: { status: "blocked", occluded: true, occluder_ids: ["b_tower_2"], max_intrusion_m: 4.2 },
  });
  assert.ok(occluded);
  assert.equal(occluded.overallTone, "blocked");
  assert.equal(occluded.sunlightMinText, "2.25 h");
  assert.equal(occluded.sunlightCountsText, "达标 3 / 不足 1");
  assert.equal(occluded.svfMeanText, "0.612");
  assert.equal(occluded.svfRangeText, "0.310–0.940");
  assert.match(occluded.corridorText, /b_tower_2/);
  assert.match(occluded.corridorText, /4\.2 m/);

  const empty = formatRaytrace3dSummary({
    status: "insufficient_data",
    scene_id: "scn_empty",
    standard_day: "dongzhi",
  });
  assert.ok(empty);
  assert.equal(empty.sunlightMinText, "数据不足");
  assert.equal(empty.svfMeanText, "数据不足");
  assert.equal(empty.corridorText, "未启用视廊检测");
});

test("DXF audit summary catches binary DWG, open polylines, and INSUNITS", () => {
  assert.equal(formatInsunits(4), "毫米 (Millimeters)");
  assert.equal(formatInsunits(6), "米 (Meters)");
  assert.equal(formatInsunits(null), "未指定");

  const dwg = summarizeDxfAudit({
    status: "blocked",
    reason_code: "UNSUPPORTED_BINARY_DWG",
    filename: "site.dwg",
    guidance: "请使用 AutoCAD 另存为 ASCII DXF 后重试。",
  });
  assert.ok(dwg);
  assert.equal(dwg.isUnsupportedDwg, true);
  assert.equal(dwg.badgeText, "不支持二进制 DWG");
  assert.equal(dwg.tone, "blocked");

  const dxf = summarizeDxfAudit({
    status: "ok",
    filename: "parcel.dxf",
    insunits: 6,
    layers: ["01_BOUNDARY", "04_PROPOSED_PODIUM"],
    entity_counts: { LWPOLYLINE: 4, TEXT: 2 },
    closure_audit: { closed_count: 3, open_count: 1 },
    total_parcel_area_m2: 6420.3,
  });
  assert.ok(dxf);
  assert.equal(dxf.layerCount, 2);
  assert.equal(dxf.entityTotal, 6);
  assert.equal(dxf.closedCountText, "3 条");
  assert.equal(dxf.openCountText, "1 条");
  assert.equal(dxf.areaText, "6420.3 ㎡");
  assert.ok(dxf.warnings.some((w) => w.includes("未闭合")));
});

test("DCC bridge badges, overlay semantic colors, file sizes, and Content-Disposition filename", () => {
  const unprobed = formatBridgeStatusBadge(null, 19831);
  assert.equal(unprobed.label, "未探测");
  assert.equal(unprobed.endpointText, "127.0.0.1:19831");

  const live = formatBridgeStatusBadge({ connected: true, port: 19831, version: "1.0.0" }, 19831);
  assert.equal(live.tone, "ok");
  assert.equal(live.label, "实时已连接");

  const offlineBlender = formatBridgeStatusBadge(
    { connected: false, port: 19832, status: "offline", headless_blender: { installed: false } },
    19832,
  );
  assert.equal(offlineBlender.tone, "insufficient_data");
  assert.match(offlineBlender.headlessText || "", /未检测到本机 Blender/);

  const poly = { type: "Polygon" as const, coordinates: [[[116.4, 39.9], [116.401, 39.9], [116.401, 39.901], [116.4, 39.9]]] };
  const mk = (layer: string) => ({ type: "Feature" as const, geometry: poly, properties: { feature_ref: layer, layer } });
  assert.deepEqual(color(mk("cad_open_polyline_warn"), "", false), [215, 0, 21, 245]);
  assert.deepEqual(color(mk("cad_import_parcel"), "", false), [36, 138, 61, 230]);
  assert.deepEqual(color(mk("scene_ir_podium"), "", true), [92, 116, 145, 72]);
  assert.deepEqual(color(mk("scene_ir_tower"), "", true), [45, 95, 195, 86]);
  assert.deepEqual(color(mk("scene_ir_setback"), "", true), [202, 112, 0, 38]);
  assert.deepEqual(color(mk("raytrace_sunlight_3d"), "", true), [217, 119, 6, 92]);
  assert.deepEqual(color(mk("raytrace_svf_point"), "", false), [14, 116, 144, 240]);

  assert.equal(extractModelingOverlay({ type: "FeatureCollection", features: [] }), null);
  assert.ok(extractModelingOverlay({ type: "FeatureCollection", features: [mk("scene_ir_tower")] }));
  assert.equal(formatFileSizeKb(512), "1 KB");
  assert.equal(formatFileSizeKb(2 * 1024 * 1024), "2.00 MB");
  assert.equal(
    parseDownloadFilename('attachment; filename="ud_cad_scn_1.zip"', "fallback.zip"),
    "ud_cad_scn_1.zip",
  );
  assert.equal(
    parseDownloadFilename("attachment; filename*=UTF-8''ud_sketchup_%E6%B5%8B%E8%AF%95.zip", "fallback.zip"),
    "ud_sketchup_测试.zip",
  );
});

test("modelingClient.ts StandardSolarDay matches all 5 backend global days and narrows buildSceneIr crs_mode", () => {
  const allDays: StandardSolarDay[] = [
    "dahan",
    "dongzhi",
    "winter_solstice_north",
    "winter_solstice_south",
    "equinox",
  ];
  assert.equal(allDays.length, 5);

  const harnessDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../src/features/harness");
  const modelingClientSrc = readFileSync(path.join(harnessDir, "modelingClient.ts"), "utf8");
  for (const day of allDays) {
    assert.ok(modelingClientSrc.includes(`"${day}"`), `modelingClient.ts must declare StandardSolarDay "${day}"`);
  }
  assert.ok(!modelingClientSrc.includes('"cgcs2000_geo"'), "buildSceneIr crs_mode must not include unsupported cgcs2000_geo");
});
