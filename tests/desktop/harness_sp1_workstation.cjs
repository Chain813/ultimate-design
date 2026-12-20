// Offline Electron UI regression for SP1 Unified Harness Workstation (draft, light editor, toolbox, tree).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const frontend = path.resolve(__dirname, "../../desktop/frontend");

if (!process.versions.electron) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-sp1-ws-"));
  const electron = process.env.UD_TEST_ELECTRON || require(path.join(frontend, "../electron/node_modules/electron"));
  const env = { ...process.env, UD_SP1_TEST: scratch, APPDATA: scratch, LOCALAPPDATA: scratch, HOME: scratch, USERPROFILE: scratch };
  delete env.ELECTRON_RUN_AS_NODE;
  const result = require("node:child_process").spawnSync(
    electron,
    ["--disable-background-networking", "--user-data-dir=" + scratch, __filename],
    { env, windowsHide: true, stdio: "inherit", timeout: 105000 },
  );
  if (result.error) throw result.error;
  process.exitCode = result.status ?? 1;
  return;
}

const { app, BrowserWindow, session } = require("electron");
const scratch = process.env.UD_SP1_TEST;
app.setPath("userData", scratch);
app.commandLine.appendSwitch("use-angle", "swiftshader");

function fixture() {
  Object.defineProperty(navigator, "onLine", { value: false });
  const calls = [];
  window.qa = { calls, store: useStudioStore };
  const boundary = {
    type: "Polygon",
    coordinates: [[[104.08, 30.665], [104.09, 30.665], [104.09, 30.675], [104.08, 30.675], [104.08, 30.665]]],
  };
  const bldgGeom = {
    type: "Polygon",
    coordinates: [[[104.082, 30.671], [104.083, 30.671], [104.083, 30.672], [104.082, 30.672], [104.082, 30.671]]],
  };
  let anchors = [
    {
      anchor_id: "anc_gate_1",
      kind: "gate",
      label: "东入口",
      geometry: { type: "Point", coordinates: [104.084, 30.67] },
      properties: { origin: "human", access: "open", verified: true },
      updated_at: "2026-12-20T00:00:00Z",
      created_at: "2026-12-20T00:00:00Z",
    },
  ];
  let treeNodes = [
    {
      node_id: "tree_1",
      parent_node_id: null,
      skill_id: "renewal_variants",
      run_ref: "run_1",
      title: "初版方案",
      branch_label: "main",
      snapshot_digest: "snap_001",
      boundary_revision: "a".repeat(32),
      project_version: 5,
      origin: "ai",
      status: "saved",
      metrics: { walk_distance_m: 160 },
      payload: { actions: [{ op: "repair" }] },
      created_at: "2026-12-20T00:00:00Z",
      stale: false,
    },
    {
      node_id: "tree_2",
      parent_node_id: "tree_1",
      skill_id: "renewal_variants",
      run_ref: "run_1",
      title: "优化分支",
      branch_label: "fork_1",
      snapshot_digest: "snap_001",
      boundary_revision: "a".repeat(32),
      project_version: 5,
      origin: "ai_edited",
      status: "draft_branch",
      metrics: { walk_distance_m: 120 },
      payload: { actions: [{ op: "repair" }, { op: "open_existing_gate" }] },
      created_at: "2026-12-20T00:05:00Z",
      stale: false,
    },
  ];

  window.fetch = async (input, opts = {}) => {
    const p = new URL(String(input), "https://project.invalid").pathname;
    const method = (opts.method || "GET").toUpperCase();
    calls.push(method + " " + p);
    if (p.endsWith("/harness-r0/skills")) {
      return Response.json({ configured_model_available: true, requires_remote_consent: true, configured_model_name: "deepseek-chat" });
    }
    if (p.endsWith("/harness-r0/runs/saved")) return Response.json({ items: [] });
    if (p.endsWith("/harness-r1/capabilities")) return Response.json({ local_model: { ready: false }, remote_model: { ready: true, model: "deepseek-chat" } });
    if (p.endsWith("/harness-r1/scenarios")) return Response.json({ items: [] });
    if (p.endsWith("/harness-r1/runs")) return Response.json({ items: [] });
    if (p.endsWith("/harness-sp1/draft/extract")) {
      return Response.json({
        status: "ok",
        project_id: "qa",
        project_version: 5,
        boundary_revision: "a".repeat(32),
        boundary,
        analysis_crs: "EPSG:32648",
        crs_screen: { status: "ok", reason_code: "OK", valid_count: 2, invalid_count: 0, issues: [], notice: "" },
        layer_counts: { buildings: 1, roads: 1 },
        working_anchor_count: 1,
        gaps: [],
        notice: "",
        r0_draft: {
          buildings: [{ feature_ref: "bldg_1", source_bldg_id: "1", kind: "building", label: "北楼", area_m2: 120, crosses_boundary: false, is_historical_hint: false, locked: false, verified: false, protection_status: "unknown", review_status: "unverified", source_layer: "buildings", geometry: bldgGeom }],
          anchors: [],
          walk_network: { crs: "EPSG:4326", nodes: [], edges: [], barriers: [] },
          suggested_walk_request: null,
        },
        r1_draft: {
          profile: { time: "09:00", speed_mps: 1, minutes: 15, user_group: "pedestrian" },
          walk_network: { nodes: [], edges: [], barriers: [] },
          origins: [],
          facilities: [],
          candidates: [],
          locked: [],
        },
      });
    }
    if (p.endsWith("/harness-sp1/draft/compile-r0")) {
      return Response.json({
        status: "ok",
        validated_against_live_scope: true,
        validation_note: "已通过 R0 核验校验",
        site_data: { source_ref: "现场核实", human_verified: true, features: { type: "FeatureCollection", features: [] } },
      });
    }
    if (p.endsWith("/harness-sp1/anchors") && method === "GET") {
      return Response.json({ project_id: "qa", revision: 1, max_revision: 1, can_undo: true, can_redo: false, items: anchors });
    }
    if (p.endsWith("/harness-sp1/spatial-ops/logs")) {
      return Response.json({ items: [] });
    }
    if (p.endsWith("/harness-sp1/spatial-ops/run")) {
      return Response.json({ status: "ok", reason_code: "ok", op: "measure", operator_rev: "sp1.0", analysis_crs: "EPSG:32648", total_area_m2: 98765.4 });
    }
    if (p.endsWith("/harness-sp1/tree") && method === "GET") {
      return Response.json({ project_id: "qa", project_version: 5, boundary_revision: "a".repeat(32), items: treeNodes });
    }
    if (p.endsWith("/harness-sp1/tree/compare")) {
      return Response.json({
        status: "ok",
        comparable: true,
        skill_id: "renewal_variants",
        snapshot_digest: "snap_001",
        left: treeNodes[0],
        right: treeNodes[1],
        metric_diffs: [{ metric: "walk_distance_m", left: 160, right: 120, delta: -40 }],
        action_summary: { left_count: 1, right_count: 2, shared_exact_count: 1 },
      });
    }
    return p.endsWith(".pbf") ? new Response(new Uint8Array()) : Response.json({});
  };

  useStudioStore.setState({
    activeProjectId: "qa",
    mvtRevision: 1,
    loading: false,
    projectViewport: {
      project_id: "qa",
      project_version: 5,
      fit_source: "boundary",
      fit_revision: "a".repeat(32),
      fit_bbox: [104.08, 30.665, 104.09, 30.675],
    },
  });
  createRoot(document.getElementById("root")).render(
    React.createElement(SpatialMap3D, {
      stageHud: true,
      initialPitch: 0,
      defaultLayers: { roads: false, buildings: false, boundary: false, syntax: false, plots: false, landuse: false, water: false, rails: false },
      viewportPadding: { left: 108, right: 120, top: 48, bottom: 62 },
    }),
  );
}

async function inspect() {
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const wait = async (fn, why) => {
    for (let i = 0; i < 120; i++) {
      const v = fn();
      if (v) return v;
      await delay(40);
    }
    throw Error(why + " | text=" + document.body.innerText.slice(0, 300));
  };
  const btn = (t) => [...document.querySelectorAll("button")].find((el) => el.textContent.trim().replace(/\s+/g, " ") === t);
  const panel = () => document.querySelector("#ud-harness");
  const clickBtn = (t) => {
    const el = btn(t);
    if (!el) {
      throw Error("Missing button: " + t + " | buttons=" + [...(panel()?.querySelectorAll("button") || [])].map((x) => x.textContent.trim()).join(" | "));
    }
    el.click();
  };
  const checks = {};

  await wait(() => btn("方案推演") && !btn("方案推演").disabled, "map ready");
  clickBtn("方案推演");
  await wait(() => panel(), "open panel");
  await delay(120);

  // 1. Default R0 mount must NOT hit SP1 or R1 APIs
  checks.noUnsolicitedSp1OnMount = !window.qa.calls.some((c) => c.includes("harness-sp1") || c.includes("harness-r1"));

  // 2. Switch to 进场草案 -> extract -> verify building + consent -> compile into R0
  clickBtn("进场草案");
  await wait(() => btn("从当前底图抽取待核实草案"), "draft tab");
  clickBtn("从当前底图抽取待核实草案");
  await wait(() => panel().textContent.includes("北楼"), "extracted building");
  const cbs = [...panel().querySelectorAll('input[type="checkbox"]')];
  cbs.forEach((cb) => { if (!cb.checked) cb.click(); });
  await delay(80);
  clickBtn("编译并带入拆改留 (R0)");
  await wait(() => panel().textContent.includes("已载入进场草案"), "compiled draft carried to R0");
  checks.draftCarriedToR0 = true;

  // 3. Switch to 轻编辑 -> confirm read-only baseline badge & loaded working anchor
  clickBtn("轻编辑");
  await wait(() => panel().textContent.includes("现状底图只读锁定") && panel().textContent.includes("东入口"), "light editor loaded");
  checks.lightEditorLoaded = true;

  // 4. Switch to 工具箱 -> run human measure op
  clickBtn("工具箱");
  await wait(() => btn("执行计算并预览"), "toolbox loaded");
  clickBtn("执行计算并预览");
  await wait(() => panel().textContent.includes("98,765.4") || panel().textContent.includes("98765.4"), "measure receipt");
  checks.toolboxMeasured = true;

  // 5. Switch to 方案树 -> compare 2 same-baseline nodes
  clickBtn("方案树");
  await wait(() => panel().textContent.includes("初版方案") && panel().textContent.includes("优化分支"), "tree loaded");
  const leftBtns = [...panel().querySelectorAll("button")].filter((b) => b.textContent.trim() === "设为对比左");
  const rightBtns = [...panel().querySelectorAll("button")].filter((b) => b.textContent.trim() === "设为对比右");
  if (!leftBtns[0] || !rightBtns[1]) throw Error("Missing tree compare buttons");
  leftBtns[0].click();
  rightBtns[1].click();
  await delay(60);
  clickBtn("同基线对比所选两版");
  await wait(() => panel().textContent.includes("-40"), "tree compare delta");
  checks.treeCompared = true;

  // 6. Switch to 生活圈 tab inside unified workstation
  clickBtn("生活圈");
  await wait(() => panel().textContent.includes("开始规划推演"), "r1 tab inside unified panel");
  checks.unifiedR1Tab = true;

  return checks;
}

async function main() {
  const { build } = await import(pathToFileURL(path.join(frontend, "node_modules/vite/dist/node/index.js")));
  const entry = path.join(frontend, "harness-sp1-entry.tsx").replaceAll("\\", "/");
  const code =
    'import React from "react";import {createRoot} from "react-dom/client";' +
    'import {SpatialMap3D} from "./src/components/SpatialMap3D";import {useStudioStore} from "./src/store/useStudioStore";' +
    "(" + fixture.toString() + ")()";
  const { output } = await build({
    root: frontend,
    configFile: false,
    envFile: false,
    publicDir: false,
    logLevel: "error",
    cacheDir: path.join(scratch, "vite"),
    plugins: [{ name: "test-sp1", resolveId: (id) => (id === entry ? entry : null), load: (id) => (id === entry ? code : null) }],
    build: { write: false, minify: false, rollupOptions: { input: entry, output: { inlineDynamicImports: true } } },
  });
  const ses = session.fromPartition("sp1-offline");
  const requests = [];
  const local = path.join(scratch, "start.html");
  fs.writeFileSync(local, '<!doctype html><meta charset="utf-8"><div id="root" style="width:1280px;height:760px"></div>');
  ses.webRequest.onBeforeRequest((r, cb) => {
    const ok = r.url === pathToFileURL(local).href || /^(data:|blob:)/.test(r.url);
    if (!ok) requests.push(r.url.split("?")[0]);
    cb({ cancel: !ok });
  });
  const win = new BrowserWindow({
    width: 1280,
    height: 760,
    show: false,
    webPreferences: { session: ses, offscreen: true, backgroundThrottling: false },
  });
  await win.loadFile(local);
  await win.webContents.executeJavaScript(output.find((o) => o.type === "chunk").code + "\n;void 0");
  const result = await win.webContents.executeJavaScript("(" + inspect.toString() + ")()", true);
  console.log("sp1_workstation:", JSON.stringify(result));
  assert.deepEqual(requests, []);
  assert.deepEqual(Object.keys(result).filter((k) => !result[k]), []);
  win.destroy();
}

app.on("window-all-closed", () => {});
setTimeout(() => app.exit(1), 95000);
app.whenReady().then(main).then(() => app.exit(0)).catch((e) => { console.error(e); app.exit(1); });
