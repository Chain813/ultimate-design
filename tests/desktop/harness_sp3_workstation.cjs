// Offline Electron UI smoke regression for SP3 (S4 parametric massing, blocked->repaired, zero-drift 3D switch, white model & tree save).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const frontend = path.resolve(__dirname, "../../desktop/frontend");

if (!process.versions.electron) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-sp3-ws-"));
  const electron = process.env.UD_TEST_ELECTRON || require(path.join(frontend, "../electron/node_modules/electron"));
  const env = { ...process.env, UD_SP3_TEST: scratch, APPDATA: scratch, LOCALAPPDATA: scratch, HOME: scratch, USERPROFILE: scratch };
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
const scratch = process.env.UD_SP3_TEST;
app.setPath("userData", scratch);
app.commandLine.appendSwitch("use-angle", "swiftshader");

function fixture() {
  Object.defineProperty(navigator, "onLine", { value: false });
  const calls = [];
  const payloads = [];
  window.qa = { calls, payloads, store: useStudioStore, map: null };
  // Capture live MapLibre instance cleanly via prototype hook without modifying SpatialMap3D.tsx
  const origGetCenter = maplibregl.Map.prototype.getCenter;
  if (!origGetCenter.__qaWrapped) {
    const wrapped = function (...args) {
      if (!window.qa.map) window.qa.map = this;
      return origGetCenter.apply(this, args);
    };
    wrapped.__qaWrapped = true;
    maplibregl.Map.prototype.getCenter = wrapped;
  }
  const PARCEL_POLY = { type: "Polygon", coordinates: [[[104.082, 30.669], [104.0832, 30.669], [104.0832, 30.6699], [104.082, 30.6699], [104.082, 30.669]]] };
  const PARCEL_POLY_2 = { type: "Polygon", coordinates: [[[104.084, 30.669], [104.0852, 30.669], [104.0852, 30.6699], [104.084, 30.6699], [104.084, 30.669]]] };
  const VOL_POLY = { type: "Polygon", coordinates: [[[104.0823, 30.6692], [104.0829, 30.6692], [104.0829, 30.6697], [104.0823, 30.6697], [104.0823, 30.6692]]] };
  const TINY_PNG_BYTES = new Uint8Array([
    137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82, 0, 0, 0, 1, 0, 0, 0, 1, 8, 2, 0, 0, 0, 144, 119, 83, 222,
    0, 0, 0, 12, 73, 68, 65, 84, 120, 156, 99, 248, 207, 192, 0, 0, 3, 1, 1, 0, 24, 221, 141, 176, 0, 0, 0, 0, 73, 69, 78, 68, 174, 66, 96, 130,
  ]);
  const makeVariant = (id, blocked, rounds) => ({
    variant_id: id,
    parcel_ref: "plot_101",
    origin: "human",
    operator_rev: "s4-massing.v1",
    analysis_crs: "EPSG:32648",
    status: blocked ? "blocked" : "ok",
    reason_code: blocked ? "R_PLAN_HEIGHT" : "OK",
    params: {
      layout_type: id === "A" ? "courtyard" : "podium_tower",
      orientation_deg: 0, setback_m: 6, podium_floors: 2, main_floors: blocked ? 8 : 5,
      stepped_high_floors: blocked ? 10 : 6, floor_height_m: 3.6, coverage_target_pct: 30, green_open_ratio_pct: 35,
      program_mix: { residential_pct: 50, commercial_pct: 30, public_service_pct: 20 },
      rationale: "围合院落",
    },
    metrics: {
      site_area_m2: 9600, buildable_area_m2: 7200, footprint_area_m2: 2880, total_gfa_m2: blocked ? 28800 : 16800,
      far: blocked ? 3.0 : 1.75, building_density_pct: 30.0, green_ratio_pct: 35.0,
      max_height_m: blocked ? 36.0 : 21.6, actual_min_setback_m: 6.2, protected_conflict_count: 0,
      demolition_ratio_pct: null, demolition_status: "insufficient_data", volume_count: 1,
    },
    violations: blocked ? [{ rule_id: "R_PLAN_HEIGHT", metric: "max_height_m", actual: 36, limit: 24, message: "建筑高度 36m 超过控规限高 24m。" }] : [],
    repair_history: rounds ? [{ round: 1, prior_violations: ["R_PLAN_HEIGHT"], adjustments: ["stepped_high_floors->6"], after_status: "ok", remaining_violations: [] }] : [],
    repair_rounds_used: rounds,
    features: {
      type: "FeatureCollection",
      features: [{ type: "Feature", id: `mass_${id}`, properties: { feature_ref: `mass_${id}`, op: "massing", height_m: blocked ? 36 : 21.6, base_height_m: 0 }, geometry: VOL_POLY }],
    },
    disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
  });

  window.fetch = async (input, opts = {}) => {
    const p = new URL(String(input), "https://project.invalid").pathname;
    const method = (opts.method || "GET").toUpperCase();
    calls.push(method + " " + p);
    const parsedBody = opts.body && typeof opts.body === "string" ? (() => { try { return JSON.parse(opts.body); } catch { return null; } })() : null;
    if (parsedBody) payloads.push({ method, path: p, body: parsedBody });
    if (p.endsWith("/harness-r0/skills")) return Response.json({ configured_model_available: true, requires_remote_consent: true, configured_model_name: "deepseek-chat" });
    if (p.endsWith("/harness-r0/runs/saved")) return Response.json({ items: [] });
    if (p.endsWith("/harness-s4/parcels")) {
      return Response.json({
        project_id: "qa",
        protected_lock_count: 1,
        parcels: [
          { parcel_ref: "plot_101", plot_id: "101", name: "核心更新地块", source: "plots", area_m2: 9600, defaults: { max_height_m: 24, min_setback_m: 6, max_far: 2.0, max_density_pct: 35 }, geometry: PARCEL_POLY },
          { parcel_ref: "plot_102", plot_id: "102", name: "滨水次核心地块", source: "plots", area_m2: 8800, defaults: { max_height_m: 18, min_setback_m: 8, max_far: 1.5, max_density_pct: 28 }, geometry: PARCEL_POLY_2 },
        ],
      });
    }
    if (p.endsWith("/harness-s4/evaluate")) {
      const b = opts.body ? JSON.parse(String(opts.body)) : {};
      return Response.json({
        status: b.auto_repair ? "ok" : "blocked",
        skill_id: "massing_study",
        operator_rev: "s4-massing.v1",
        parcel_ref: "plot_101",
        parcel_name: "核心更新地块",
        parcel_geometry: PARCEL_POLY,
        conditions: b.conditions || {},
        variant_a: makeVariant("A", !b.auto_repair, b.auto_repair ? 1 : 0),
        variant_b: makeVariant("B", false, 0),
        delta_b_minus_a: { far: 0 },
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
    }
    if (p.endsWith("/harness-s4/white-model-preview")) {
      return new Response(TINY_PNG_BYTES, { status: 200, headers: { "Content-Type": "image/png" } });
    }
    if (p.endsWith("/harness-s4/save")) {
      return Response.json({ study_id: "s4_demo01", tree_node_id: "tree_s4_01", created_at: "2026-12-20T00:00:00Z" });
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
    throw Error(why + " | text=" + document.body.innerText.slice(0, 320));
  };
  const btn = (t) => [...document.querySelectorAll("button")].find((el) => el.textContent.trim().replace(/\s+/g, " ") === t);
  const panel = () => document.querySelector("#ud-harness");
  const checks = {};

  await wait(() => btn("方案推演") && !btn("方案推演").disabled, "map ready");
  btn("方案推演").click();
  await wait(() => panel(), "open panel");
  await delay(100);

  checks.noUnsolicitedS4 = !window.qa.calls.some((c) => c.includes("harness-s4"));

  btn("体块推敲").click();
  await wait(() => panel().textContent.includes("核心更新地块"), "s4 parcels loaded");
  checks.parcelLoaded = true;

  // Verify panel heading is specific to S4 Massing (not stale default "方案推演")
  const h2 = panel().querySelector("h2")?.textContent?.trim() || "";
  checks.massingHeaderFixed = h2.includes("体块");

  btn("生成 3D 体块并校核").click();
  await wait(() => panel().textContent.includes("控规阻断提示") && panel().textContent.includes("数据不足"), "blocked & insufficient_data shown");
  const eval1 = window.qa.payloads.find((x) => x.path.endsWith("/harness-s4/evaluate") && x.body.auto_repair === false);
  checks.evalPayloadValid = Boolean(
    eval1 && eval1.body.parcel_ref === "plot_101" && eval1.body.conditions?.max_height_m === 24 &&
    eval1.body.variant_a && !("coordinates" in eval1.body.variant_a) && !("geometry" in eval1.body.variant_a),
  );
  checks.blockedAndHonest = true;

  btn("本地回修（≤2轮）").click();
  await wait(() => panel().textContent.includes("已完成局部回修"), "bounded repair applied");
  const eval2 = window.qa.payloads.find((x) => x.path.endsWith("/harness-s4/evaluate") && x.body.auto_repair === true);
  checks.repairPayloadValid = Boolean(eval2 && eval2.body.max_repair_rounds === 2);
  checks.repairedOk = true;

  // Capture MapLibre camera state BEFORE switching Base / A / B and prove ZERO camera drift!
  const readCamera = () => {
    const m = window.qa.map;
    if (!m) return null;
    const c = m.getCenter();
    return { lng: Number(c.lng.toFixed(6)), lat: Number(c.lat.toFixed(6)), zoom: Number(m.getZoom().toFixed(4)), pitch: Number(m.getPitch().toFixed(2)), bearing: Number(m.getBearing().toFixed(2)) };
  };
  const camBefore = readCamera();
  btn("体块方案 B").click();
  await delay(80);
  const camAfterB = readCamera();
  btn("现状").click();
  await delay(80);
  const camAfterBase = readCamera();
  btn("体块方案 A").click();
  await delay(80);
  const camAfterA = readCamera();
  const sameCam = (x, y) => Boolean(x && y && x.lng === y.lng && x.lat === y.lat && x.zoom === y.zoom && x.pitch === y.pitch && x.bearing === y.bearing);
  checks.cameraUnchangedOnABSwitch = sameCam(camBefore, camAfterB) && sameCam(camBefore, camAfterBase) && sameCam(camBefore, camAfterA);
  checks.viewportSwitched = true;

  btn("联动 2.5D 白模预览").click();
  await wait(() => panel().querySelector('img[alt="S4 白模预览"]'), "white model preview rendered");
  const wmReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-s4/white-model-preview"));
  checks.whiteModelPayloadValid = Boolean(wmReq && wmReq.body.parcel_ref === "plot_101" && Array.isArray(wmReq.body.massing_fc?.features) && wmReq.body.massing_fc.features.length > 0);
  checks.whiteModelShown = true;

  btn("保存 B 案入树").click();
  await wait(() => panel().textContent.includes("已保存体块研究 s4_demo01"), "saved to tree");
  const saveReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-s4/save"));
  checks.saveVariantBPayloadValid = Boolean(saveReq && saveReq.body.selected_variant === "B" && saveReq.body.parcel_ref === "plot_101" && saveReq.body.register_tree === true);
  checks.savedToTree = true;

  return checks;
}

async function main() {
  const { build } = await import(pathToFileURL(path.join(frontend, "node_modules/vite/dist/node/index.js")));
  const entry = path.join(frontend, "harness-sp3-entry.tsx").replaceAll("\\", "/");
  const code =
    'import React from "react";import {createRoot} from "react-dom/client";import maplibregl from "maplibre-gl";' +
    'import {SpatialMap3D} from "./src/components/SpatialMap3D";import {useStudioStore} from "./src/store/useStudioStore";' +
    "(" + fixture.toString() + ")()";
  const { output } = await build({
    root: frontend,
    configFile: false,
    envFile: false,
    publicDir: false,
    logLevel: "error",
    cacheDir: path.join(scratch, "vite"),
    plugins: [{ name: "test-sp3", resolveId: (id) => (id === entry ? entry : null), load: (id) => (id === entry ? code : null) }],
    build: { write: false, minify: false, rollupOptions: { input: entry, output: { inlineDynamicImports: true } } },
  });
  const ses = session.fromPartition("sp3-offline");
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
  console.log("sp3_workstation:", JSON.stringify(result));
  assert.deepEqual(requests, []);
  assert.deepEqual(Object.keys(result).filter((k) => !result[k]), []);
  win.destroy();
}

app.on("window-all-closed", () => {});
setTimeout(() => app.exit(1), 95000);
app.whenReady().then(main).then(() => app.exit(0)).catch((e) => { console.error(e); app.exit(1); });
