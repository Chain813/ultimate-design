// Offline Electron UI regression for L5-B 3D Modeling / CAD / SketchUp / Blender Workstation:
// - Default `r0` tab makes 0 unsolicited `/api/v1/harness-modeling/*` fetches
// - Clicking `FloatingSidebar` `三维建模` (`sidebar-harness-modeling`) opens `ModelingStudioPane`
// - Builds Scene IR, applies a semantic edit, runs 3D raytrace (verifies sunlight/SVF metrics & map canvas intact)
// - Switches to `CAD 双向读写 (DXF)`: submits DXF audit + triggers CAD export ZIP download (validates blob + request body)
// - Switches to `SketchUp 深度联动`: triggers `.dae+.rb` ZIP + `.rbz` plugin downloads + probes bridge
// - Switches to `Blender 建模与桥接`: triggers `.glb+bpy` ZIP + `.py` add-on downloads
// - Zero external network requests; `.maplibregl-canvas` stays mounted & intact throughout
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const frontend = path.resolve(__dirname, "../../desktop/frontend");

if (!process.versions.electron) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-l5b-model-"));
  const electron = process.env.UD_TEST_ELECTRON || require(path.join(frontend, "../electron/node_modules/electron"));
  const env = { ...process.env, UD_L5B_TEST: scratch, APPDATA: scratch, LOCALAPPDATA: scratch, HOME: scratch, USERPROFILE: scratch };
  delete env.ELECTRON_RUN_AS_NODE;
  const result = require("node:child_process").spawnSync(
    electron,
    ["--disable-background-networking", "--user-data-dir=" + scratch, __filename],
    { env, windowsHide: true, stdio: "inherit", timeout: 115000 },
  );
  if (result.error) throw result.error;
  process.exitCode = result.status ?? 1;
  return;
}

const { app, BrowserWindow, session } = require("electron");
const scratch = process.env.UD_L5B_TEST;
app.setPath("userData", scratch);
app.commandLine.appendSwitch("use-angle", "swiftshader");

function fixture() {
  Object.defineProperty(navigator, "onLine", { value: false });
  const calls = [];
  const payloads = [];
  const downloads = [];
  const blobUrls = [];
  window.qa = { calls, payloads, downloads, blobUrls, store: useStudioStore };

  // Spy on real blob URL creation & anchor click downloads
  const origCreateObjectURL = URL.createObjectURL.bind(URL);
  URL.createObjectURL = (blob) => {
    const url = origCreateObjectURL(blob);
    blobUrls.push({ url, size: blob?.size ?? 0, type: blob?.type ?? "" });
    return url;
  };
  const origAnchorClick = HTMLAnchorElement.prototype.click;
  HTMLAnchorElement.prototype.click = function (...args) {
    if (this.download || String(this.href || "").startsWith("blob:")) {
      downloads.push({ download: this.download || "", href: String(this.href || "") });
      return;
    }
    return origAnchorClick.apply(this, args);
  };

  const SCENE_ID = "sc_l5b_qa_001";
  let sceneRev = 1;
  let savedScenes = [];

  function makeSceneIr() {
    return {
      type: "CityJSON",
      version: "2.0",
      scene_id: SCENE_ID,
      project_id: "qa",
      title: "L5B 规划方案 A",
      variant: "A",
      scene_revision: sceneRev,
      transform: { scale: [1, 1, 1], translate: [412000, 3393000, 0] },
      metadata: {
        crs_epsg: 4544,
        local_origin_m: [412000, 3393000, 0],
        site_latitude_deg: 30.67,
        site_longitude_deg: 104.08,
      },
      parcels: [{ parcel_id: "P-201", landuse_code: "R2", setback_m: 6.0, area_m2: 12000 }],
      buildings: [
        {
          building_id: "B-PR-1",
          stable_uid: "uid_pr_1",
          role: "proposed",
          podium_floors: 2,
          tower_floors: 8,
          roof_type: "flat",
          material_id: "proposed_tower",
          gfa_m2: 14500,
        },
        {
          building_id: "B-EX-1",
          stable_uid: "uid_ex_1",
          role: "existing",
          podium_floors: 5,
          tower_floors: 0,
          roof_type: "flat",
          material_id: "existing_mass",
          gfa_m2: 3200,
        },
      ],
      roads: [{ road_id: "R-1", width_m: 16 }],
      green_water: [{ id: "GW-1", kind: "park" }],
      cameras: [{ name: "Birdseye_SW" }],
      metrics: {
        site_area_m2: 12000,
        total_gfa_m2: 17700 + (sceneRev - 1) * 1800,
        far: Number((1.48 + (sceneRev - 1) * 0.15).toFixed(2)),
        bcr: 0.31,
        max_height_m: 33.0 + (sceneRev - 1) * 3.3,
        building_count: 2,
      },
    };
  }

  const overlayFc = {
    type: "FeatureCollection",
    features: [
      {
        type: "Feature",
        id: "ov_b_pr_1",
        geometry: {
          type: "Polygon",
          coordinates: [[[104.082, 30.669], [104.0826, 30.669], [104.0826, 30.6695], [104.082, 30.6695], [104.082, 30.669]]],
        },
        properties: { layer: "scene_ir_podium", building_id: "B-PR-1" },
      },
    ],
  };

  function zipResponse(filename, extraHeaders = {}) {
    // Minimal valid empty ZIP header bytes ("PK\x05\x06" + 18 zero bytes)
    const zipBytes = new Uint8Array([0x50, 0x4b, 0x05, 0x06, ...new Array(18).fill(0)]);
    return new Response(zipBytes, {
      status: 200,
      headers: {
        "Content-Type": "application/zip",
        "Content-Disposition": `attachment; filename="${filename}"`,
        ...extraHeaders,
      },
    });
  }

  window.fetch = async (input, opts = {}) => {
    const p = new URL(String(input), "https://project.invalid").pathname;
    const method = (opts.method || "GET").toUpperCase();
    calls.push(method + " " + p);
    const parsedBody = opts.body && typeof opts.body === "string"
      ? (() => { try { return JSON.parse(opts.body); } catch { return null; } })()
      : null;
    if (parsedBody) payloads.push({ method, path: p, body: parsedBody });

    // Minimal L0 mocks so HarnessPanel mounts cleanly on default `r0`
    if (p.endsWith("/harness-r0/skills")) return Response.json({ configured_model_available: true, requires_remote_consent: true, configured_model_name: "gemini-helium" });
    if (p.endsWith("/harness-r0/runs/saved")) return Response.json({ items: [] });

    // ── L5-B Modeling API mocks ──
    if (p.endsWith("/harness-modeling/scene-ir/list") && method === "GET") {
      return Response.json({ project_id: "qa", items: savedScenes });
    }
    if (p.endsWith("/harness-modeling/scene-ir/build") && method === "POST") {
      const ir = makeSceneIr();
      savedScenes = [{ scene_id: SCENE_ID, title: ir.title, variant: "A", scene_revision: sceneRev, crs_epsg: 4544, metrics: ir.metrics }];
      return Response.json({
        status: "ok",
        reason_code: "OK",
        scene_id: SCENE_ID,
        project_id: "qa",
        variant: "A",
        title: ir.title,
        scene_revision: sceneRev,
        crs_epsg: 4544,
        local_origin_m: [412000, 3393000, 0],
        metrics: ir.metrics,
        scene_ir: ir,
        overlay_geojson: overlayFc,
        receipt_id: "rcpt_build_01",
      });
    }
    if (p.endsWith(`/harness-modeling/scene-ir/${SCENE_ID}`) && method === "GET") {
      const ir = makeSceneIr();
      return Response.json({ status: "ok", scene_id: SCENE_ID, project_id: "qa", scene_revision: sceneRev, metrics: ir.metrics, scene_ir: ir, overlay_geojson: overlayFc });
    }
    if (p.endsWith(`/harness-modeling/scene-ir/${SCENE_ID}/edit`) && method === "POST") {
      sceneRev += 1;
      const ir = makeSceneIr();
      return Response.json({
        status: "ok",
        reason_code: "OK",
        scene_id: SCENE_ID,
        scene_revision: sceneRev,
        applied_ops: parsedBody?.operations?.length || 1,
        metrics: ir.metrics,
        scene_ir: ir,
        overlay_geojson: overlayFc,
        receipt_id: "rcpt_edit_02",
      });
    }
    if (p.endsWith(`/harness-modeling/scene-ir/${SCENE_ID}/raytrace-3d`) && method === "POST") {
      return Response.json({
        status: "ok",
        reason_code: "OK",
        scene_id: SCENE_ID,
        standard_day: parsedBody?.standard_day || "dahan",
        site_latitude_deg: 30.67,
        noon_solar_altitude_deg: 39.2,
        sunlight_3d: { avg_sunshine_hours: 3.45, min_sunshine_hours: 2.15, passed_count: 11, blocked_count: 1 },
        svf_3d: { mean_svf: 0.64, min_svf: 0.42, max_svf: 0.88, sample_count: 16 },
        view_corridor_3d: { status: "clear", occluded: false },
        overlay_geojson: overlayFc,
        receipt_id: "rcpt_ray_03",
      });
    }
    if (p.endsWith("/harness-modeling/cad/import-audit") && method === "POST") {
      return Response.json({
        status: "ok",
        reason_code: "OK",
        filename: parsedBody?.filename || "paste.dxf",
        insunits: 6,
        unit_warning: null,
        layers: ["01_BOUNDARY", "04_PROPOSED_PODIUM"],
        entity_counts: { LWPOLYLINE: 2 },
        closure_audit: { closed_count: 1, open_count: 1 },
        total_parcel_area_m2: 12000,
        warnings: [],
        receipt_id: "rcpt_audit_04",
      });
    }
    if (p.endsWith("/harness-modeling/cad/export") && method === "POST") {
      return zipResponse(`ud_cad_${SCENE_ID}.zip`, {
        "X-UD-GB45438-Standard": "GB/T-45438",
        "X-UD-Target-CRS": "EPSG:4544",
        "X-UD-Roundtrip-Passed": "true",
      });
    }
    if (p.endsWith("/harness-modeling/sketchup/export") && method === "POST") {
      return zipResponse(`ud_sketchup_${SCENE_ID}.zip`, { "X-UD-Export-Format": "sketchup_dae_rb_zip" });
    }
    if (p.endsWith("/harness-modeling/sketchup/plugin-rbz") && method === "GET") {
      return zipResponse("ud_sketchup_bridge.rbz");
    }
    if (p.endsWith("/harness-modeling/blender/export") && method === "POST") {
      return zipResponse(`ud_blender_${SCENE_ID}.zip`, { "X-UD-Export-Format": "blender_glb_bpy_zip" });
    }
    if (p.endsWith("/harness-modeling/blender/addon") && method === "GET") {
      return new Response("# UltimateDESIGN Blender bridge\n", {
        status: 200,
        headers: {
          "Content-Type": "text/x-python",
          "Content-Disposition": 'attachment; filename="ud_blender_bridge.py"',
        },
      });
    }
    if (p.endsWith("/harness-modeling/bridges/status") && method === "GET") {
      return Response.json({
        status: "ok",
        project_id: "qa",
        host: "127.0.0.1",
        bridges: {
          sketchup: { target: "sketchup", port: 19831, connected: false, mode: "offline" },
          blender: { target: "blender", port: 19832, connected: false, mode: "offline", headless_blender: { installed: false, path: null } },
          autocad: { target: "autocad", port: 19833, connected: false, mode: "offline" },
        },
      });
    }

    return p.endsWith(".pbf") ? new Response(new Uint8Array()) : Response.json({});
  };

  useStudioStore.setState({
    activeProjectId: "qa",
    activeStudio: "diagnosis",
    activeInspectorTab: "targeting",
    inspectorOpen: false,
    sidebarCollapsed: false,
    copilotOpen: false,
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

  function ModelingWorkstationTestHarness() {
    const sidebarRef = React.useRef(null);
    return React.createElement(
      "div",
      { style: { position: "relative", width: "1280px", height: "760px" } },
      React.createElement(SpatialMap3D, {
        height: "100%",
        stageHud: true,
        initialPitch: 0,
        defaultLayers: { roads: false, buildings: false, boundary: false, syntax: false, plots: false, landuse: false, water: false, rails: false },
        viewportPadding: { left: 244, right: 120, top: 48, bottom: 62 },
      }),
      React.createElement(FloatingSidebar, { sidebarRef, onCommand: () => {} }),
    );
  }

  createRoot(document.getElementById("root")).render(React.createElement(ModelingWorkstationTestHarness));
}

async function inspect() {
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const wait = async (fn, why) => {
    for (let i = 0; i < 160; i++) {
      const v = fn();
      if (v) return v;
      await delay(40);
    }
    throw Error(why + " | text=" + document.body.innerText.slice(0, 420));
  };
  const btn = (t) => [...document.querySelectorAll("button")].find((el) => el.textContent.trim().replace(/\s+/g, " ") === t);
  const byTestId = (id) => document.querySelector('[data-testid="' + id + '"]');
  const panel = () => document.querySelector("#ud-harness");
  const setVal = (el, val) => {
    const proto = el.tagName === "SELECT" ? HTMLSelectElement.prototype : el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, val);
    el.dispatchEvent(new Event(el.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  };
  const checks = {};

  // 1. Default r0 tab makes ZERO unsolicited /harness-modeling fetches
  await wait(() => btn("方案推演") && !btn("方案推演").disabled, "map ready");
  btn("方案推演").click();
  await wait(() => panel(), "open panel on default r0");
  await delay(120);
  checks.noUnsolicitedModelingOnDefaultR0 = !window.qa.calls.some((c) => c.includes("/harness-modeling"));

  // 2. Click FloatingSidebar 三维建模 -> opens ModelingStudioPane
  const closeBtn = document.querySelector('[aria-label="关闭推演"]');
  if (closeBtn) closeBtn.click();
  await wait(() => !panel(), "panel closed");
  const sidebarModelBtn = await wait(() => byTestId("sidebar-harness-modeling"), "sidebar modeling btn");
  sidebarModelBtn.click();
  await wait(() => panel() && byTestId("modeling-studio-pane"), "modeling studio pane opened");
  checks.modelingPaneOpened = true;

  // 3. Build Scene IR -> apply semantic edit -> run 3D raytrace
  (await wait(() => byTestId("modeling-build-scene"), "build scene btn")).click();
  await wait(
    () => byTestId("modeling-scene-summary") && (byTestId("modeling-scene-summary").textContent || "").includes("4544"),
    "scene IR summary rendered",
  );
  checks.sceneIrBuilt = true;

  const podiumInput = byTestId("modeling-edit-podium");
  const towerInput = byTestId("modeling-edit-tower");
  const roofSel = byTestId("modeling-edit-roof");
  if (podiumInput) setVal(podiumInput, "3");
  if (towerInput) setVal(towerInput, "12");
  if (roofSel) setVal(roofSel, "gable");
  byTestId("modeling-apply-edit").click();
  await wait(
    () => window.qa.payloads.some((x) => x.path.endsWith("/edit") && x.method === "POST"),
    "semantic edit POST sent",
  );
  const editReq = window.qa.payloads.find((x) => x.path.endsWith("/edit") && x.method === "POST");
  checks.semanticEditSent = Boolean(editReq && editReq.body.project_id === "qa" && Array.isArray(editReq.body.operations) && editReq.body.operations.length > 0);

  byTestId("modeling-run-raytrace").click();
  await wait(
    () => {
      const txt = byTestId("modeling-raytrace-result")?.textContent || "";
      return txt.includes("3.45") || txt.includes("0.64") || txt.includes("2.15");
    },
    "3D raytrace metrics rendered",
  );
  const rayTxt = byTestId("modeling-raytrace-result").textContent || "";
  checks.raytraceMetricsRendered = (rayTxt.includes("3.45") || rayTxt.includes("2.15")) && rayTxt.includes("0.64");

  // 4. Switch to CAD 双向读写 (DXF): audit + real ZIP download
  byTestId("modeling-tab-cad").click();
  await wait(() => byTestId("modeling-cad-audit") && byTestId("modeling-cad-export"), "CAD tab controls visible");
  setVal(byTestId("modeling-cad-text"), "0\nSECTION\n2\nHEADER\n0\nENDSEC\n0\nEOF\n");
  await delay(20);
  byTestId("modeling-cad-audit").click();
  await wait(
    () => byTestId("modeling-cad-audit-result") && (byTestId("modeling-cad-audit-result").textContent || "").length > 4,
    "CAD audit result rendered",
  );
  checks.cadAuditRendered = true;

  const dlBeforeCad = window.qa.downloads.length;
  byTestId("modeling-cad-export").click();
  await wait(() => window.qa.downloads.length > dlBeforeCad, "CAD ZIP download triggered");
  const cadExpReq = window.qa.payloads.find((x) => x.path.endsWith("/cad/export") && x.method === "POST");
  checks.cadExportDownloadAndBody = Boolean(
    cadExpReq
    && cadExpReq.body.project_id === "qa"
    && window.qa.downloads[window.qa.downloads.length - 1].download.includes(".zip"),
  );

  // 5. Switch to SketchUp 深度联动: .dae+.rb ZIP + .rbz plugin + bridge probe
  byTestId("modeling-tab-sketchup").click();
  await wait(() => byTestId("modeling-su-export") && byTestId("modeling-su-rbz"), "SketchUp tab visible");
  const dlBeforeSu = window.qa.downloads.length;
  byTestId("modeling-su-export").click();
  await wait(() => window.qa.downloads.length > dlBeforeSu, "SketchUp ZIP download triggered");
  const dlBeforeRbz = window.qa.downloads.length;
  byTestId("modeling-su-rbz").click();
  await wait(() => window.qa.downloads.length > dlBeforeRbz, "SketchUp RBZ download triggered");
  const statusCallsBeforeProbe = window.qa.calls.filter((c) => c.includes("/bridges/status")).length;
  byTestId("modeling-su-probe").click();
  await wait(
    () => window.qa.calls.filter((c) => c.includes("/bridges/status")).length > statusCallsBeforeProbe,
    "SketchUp bridge probe called",
  );
  checks.sketchupZipRbzAndProbe =
    window.qa.downloads.some((d) => d.download.includes("sketchup") && d.download.includes(".zip"))
    && window.qa.downloads.some((d) => d.download.includes(".rbz"));

  // 6. Switch to Blender 建模与桥接: .glb+bpy ZIP + .py add-on download
  byTestId("modeling-tab-blender").click();
  await wait(() => byTestId("modeling-blender-export") && byTestId("modeling-blender-addon"), "Blender tab visible");
  const dlBeforeBl = window.qa.downloads.length;
  byTestId("modeling-blender-export").click();
  await wait(() => window.qa.downloads.length > dlBeforeBl, "Blender ZIP download triggered");
  const dlBeforePy = window.qa.downloads.length;
  byTestId("modeling-blender-addon").click();
  await wait(() => window.qa.downloads.length > dlBeforePy, "Blender addon download triggered");
  checks.blenderZipAndAddon =
    window.qa.downloads.some((d) => d.download.includes("blender") && d.download.includes(".zip"))
    && window.qa.downloads.some((d) => d.download.includes(".py"))
    && window.qa.blobUrls.length >= 5;

  // 7. Map canvas intact throughout
  checks.mapCanvasIntact = Boolean(document.querySelector(".maplibregl-canvas"));

  return checks;
}

async function main() {
  const { build } = await import(pathToFileURL(path.join(frontend, "node_modules/vite/dist/node/index.js")));
  const entry = path.join(frontend, "harness-l5b-entry.tsx").replaceAll("\\", "/");
  const code =
    'import React from "react";import {createRoot} from "react-dom/client";' +
    'import {SpatialMap3D} from "./src/components/SpatialMap3D";' +
    'import {FloatingSidebar} from "./src/components/shell/FloatingSidebar";' +
    'import {useStudioStore} from "./src/store/useStudioStore";' +
    "(" + fixture.toString() + ")()";
  const { output } = await build({
    root: frontend, configFile: false, envFile: false, publicDir: false, logLevel: "error",
    cacheDir: path.join(scratch, "vite"),
    plugins: [{ name: "test-l5b", resolveId: (id) => (id === entry ? entry : null), load: (id) => (id === entry ? code : null) }],
    build: { write: false, minify: false, rollupOptions: { input: entry, output: { inlineDynamicImports: true } } },
  });
  const ses = session.fromPartition("l5b-offline");
  const requests = [];
  const local = path.join(scratch, "start.html");
  fs.writeFileSync(local, '<!doctype html><meta charset="utf-8"><div id="root" style="width:1280px;height:760px"></div>');
  ses.webRequest.onBeforeRequest((r, cb) => {
    const ok = r.url === pathToFileURL(local).href || /^(data:|blob:)/.test(r.url);
    if (!ok) requests.push(r.url.split("?")[0]);
    cb({ cancel: !ok });
  });
  const win = new BrowserWindow({
    width: 1280, height: 760, show: false,
    webPreferences: { session: ses, offscreen: true, backgroundThrottling: false },
  });
  await win.loadFile(local);
  await win.webContents.executeJavaScript(output.find((o) => o.type === "chunk").code + "\n;void 0");
  const result = await win.webContents.executeJavaScript("(" + inspect.toString() + ")()", true);
  console.log("l5b_modeling_workstation:", JSON.stringify(result));
  assert.deepEqual(requests, []);
  assert.deepEqual(Object.keys(result).filter((k) => !result[k]), []);
  win.destroy();
}

app.on("window-all-closed", () => {});
setTimeout(() => app.exit(1), 105000);
app.whenReady().then(main).then(() => app.exit(0)).catch((e) => { console.error(e); app.exit(1); });
