// Offline Electron UI regression for Process Figure Gallery & Custom Folder Export:
// - Zero unsolicited `/api/v1/harness-figures` fetches on default `r0` or default `s6` tabs
// - Switching to `过程图库导出` (`delivery-tab-figures`) loads gallery thumbnails
// - Supports per-card checkbox toggle + one-click Select All / Deselect All (`fg-select-all`)
// - Captures live MapLibre 3D canvas snapshot (`fg-capture-map`) sending a real PNG data URL
// - Supports native directory picker (`window.udDesktop.pickDirectory`) + custom folder export (`fg-export-btn`)
// - Exposes `打开文件夹` (`fg-open-folder`) invoking `window.udDesktop.openInExplorer`
// - Zero external network requests; `.maplibregl-canvas` stays intact
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const frontend = path.resolve(__dirname, "../../desktop/frontend");

if (!process.versions.electron) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-fig-gallery-"));
  const electron = process.env.UD_TEST_ELECTRON || require(path.join(frontend, "../electron/node_modules/electron"));
  const env = { ...process.env, UD_FIG_TEST: scratch, APPDATA: scratch, LOCALAPPDATA: scratch, HOME: scratch, USERPROFILE: scratch };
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
const scratch = process.env.UD_FIG_TEST;
app.setPath("userData", scratch);
app.commandLine.appendSwitch("use-angle", "swiftshader");

function fixture() {
  Object.defineProperty(navigator, "onLine", { value: false });
  const pngBytes = Uint8Array.from(
    atob("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="),
    (c) => c.charCodeAt(0),
  );
  const storeItems = [
    {
      figure_id: "fig_111111111111",
      project_id: "qa",
      seq_no: 1,
      source_tool: "check_sunlight_and_fire",
      category: "spatial",
      title: "日照时长与消防间距校核",
      subtitle: "状态：blocked",
      receipt_id: "rcpt_sun_1",
      width_px: 1800,
      height_px: 1125,
      png_bytes: 204800,
      svg_bytes: 24576,
      has_svg: true,
      crs: "EPSG:32651",
      metrics: { min_sunshine_hours: 1.5, violation_count: 2 },
      created_at: "2026-12-21T00:00:00Z",
      png_url: "/api/v1/harness-figures/fig_111111111111/image?project_id=qa&fmt=png",
      svg_url: "/api/v1/harness-figures/fig_111111111111/image?project_id=qa&fmt=svg",
    },
    {
      figure_id: "fig_222222222222",
      project_id: "qa",
      seq_no: 2,
      source_tool: "evaluate_s4_massing",
      category: "spatial",
      title: "体块方案对比",
      subtitle: "状态：ok",
      receipt_id: "rcpt_s4_2",
      width_px: 1800,
      height_px: 1125,
      png_bytes: 184320,
      svg_bytes: 20480,
      has_svg: true,
      crs: "EPSG:4551",
      metrics: { far_a: 1.85, far_b: 2.1 },
      created_at: "2026-12-21T00:01:00Z",
      png_url: "/api/v1/harness-figures/fig_222222222222/image?project_id=qa&fmt=png",
      svg_url: "/api/v1/harness-figures/fig_222222222222/image?project_id=qa&fmt=svg",
    },
  ];

  window.qa = { calls: [], snapshots: [], exports: [], openedFolders: [], pickedCalls: 0 };
  window.udDesktop = {
    pickDirectory: async () => {
      window.qa.pickedCalls += 1;
      return "D:\\MyUrbanReport\\02_AnalysisFigures";
    },
    openInExplorer: async (p) => {
      window.qa.openedFolders.push(p);
      return true;
    },
  };

  window.fetch = async (input, opts) => {
    const raw = typeof input === "string" ? input : input?.url || String(input);
    const url = new URL(raw, "http://127.0.0.1:8765");
    const p = url.pathname;
    const method = (opts?.method || "GET").toUpperCase();
    window.qa.calls.push(method + " " + p);
    const body = opts?.body && typeof opts.body === "string" ? JSON.parse(opts.body) : null;

    if (p.endsWith("/harness-r0/skills")) return Response.json({ configured_model_available: true, requires_remote_consent: false });
    if (p.endsWith("/harness-r0/runs/saved")) return Response.json({ items: [] });
    if (p.endsWith("/harness-s4/studies")) return Response.json({ project_id: "qa", items: [] });
    if (p.endsWith("/harness-sp1/tree")) return Response.json({ project_id: "qa", items: [] });
    if (p.endsWith("/harness-figures/list")) {
      return Response.json({
        status: "ok",
        project_id: "qa",
        count: storeItems.length,
        default_export_dir: "D:\\DefaultExport\\qa",
        items: storeItems,
      });
    }
    if (p.includes("/harness-figures/") && p.endsWith("/image")) {
      return new Response(pngBytes, { status: 200, headers: { "Content-Type": "image/png" } });
    }
    if (p.endsWith("/harness-figures/snapshot") && method === "POST") {
      window.qa.snapshots.push(body);
      const added = {
        figure_id: "fig_333333333333",
        project_id: "qa",
        seq_no: 3,
        source_tool: "map_canvas_snapshot",
        category: "canvas_snapshot",
        title: body.title || "三维地图当前视角快照",
        subtitle: body.subtitle || "",
        width_px: 1280,
        height_px: 760,
        png_bytes: 120000,
        svg_bytes: 0,
        has_svg: false,
        crs: "MapLibre-3D",
        metrics: body.camera || {},
        created_at: "2026-12-21T00:02:00Z",
        png_url: "/api/v1/harness-figures/fig_333333333333/image?project_id=qa&fmt=png",
        svg_url: null,
      };
      storeItems.unshift(added);
      return Response.json({ status: "ok", project_id: "qa", figure: added });
    }
    if (p.endsWith("/harness-figures/export-folder") && method === "POST") {
      window.qa.exports.push(body);
      return Response.json({
        status: "ok",
        project_id: "qa",
        target_dir: body.target_dir,
        exported_figure_count: body.figure_ids.length,
        exported_file_count: body.figure_ids.length * body.formats.length,
        skipped_svg_count: 0,
        missing_figure_ids: [],
        files: body.figure_ids.map((id, idx) => ({
          figure_id: id,
          seq_no: idx + 1,
          title: id,
          format: "png",
          filename: `0${idx + 1}_${id}.png`,
          path: `${body.target_dir}\\0${idx + 1}_${id}.png`,
          bytes: 204800,
        })),
        manifest_path: `${body.target_dir}\\00_图件指标清单.json`,
      });
    }
    if (p.endsWith(".pbf")) return new Response(new Uint8Array());
    return Response.json({});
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
      fit_bbox: [125.32, 43.88, 125.34, 43.90],
    },
  });

  function GalleryHarness() {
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

  createRoot(document.getElementById("root")).render(React.createElement(GalleryHarness));
}

async function inspect() {
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const wait = async (fn, why) => {
    for (let i = 0; i < 160; i++) {
      const v = fn();
      if (v) return v;
      await delay(40);
    }
    throw Error(why + " | text=" + document.body.innerText.slice(0, 480));
  };
  const btn = (t) => [...document.querySelectorAll("button")].find((el) => el.textContent.trim().replace(/\s+/g, " ") === t);
  const byTestId = (id) => document.querySelector('[data-testid="' + id + '"]');
  const checks = {};

  // 1. Default r0 & s6 make ZERO unsolicited /harness-figures fetches
  await wait(() => btn("方案推演") && !btn("方案推演").disabled, "map ready");
  btn("方案推演").click();
  await wait(() => document.querySelector("#ud-harness"), "harness opened");
  await delay(100);
  checks.noUnsolicitedFiguresOnR0 = !window.qa.calls.some((c) => c.includes("/harness-figures"));

  btn("成果交付").click();
  await wait(() => byTestId("delivery-tab-figures"), "delivery figures tab visible");
  await delay(100);
  checks.noUnsolicitedFiguresOnS6 = !window.qa.calls.some((c) => c.includes("/harness-figures"));

  // 2. Open 过程图库导出 -> renders 2 initial figures and selects all by default
  byTestId("delivery-tab-figures").click();
  await wait(() => byTestId("fg-card-fig_111111111111") && byTestId("fg-card-fig_222222222222"), "figure cards rendered");
  checks.initialFiguresLoaded = true;

  // 3. Test Deselect All -> Select All -> Uncheck 1
  byTestId("fg-select-all").click();
  await wait(() => byTestId("fg-export-btn").disabled === true, "export disabled when none selected");
  checks.deselectAllWorks = true;

  byTestId("fg-select-all").click();
  await wait(() => byTestId("fg-export-btn").disabled === false, "export enabled after select all");
  checks.selectAllWorks = true;

  byTestId("fg-check-fig_222222222222").click();
  await delay(40);
  checks.singleToggleWorks = byTestId("fg-check-fig_222222222222").checked === false && byTestId("fg-check-fig_111111111111").checked === true;

  // 4. Capture live MapLibre 3D canvas snapshot
  byTestId("fg-capture-map").click();
  await wait(() => byTestId("fg-card-fig_333333333333") && window.qa.snapshots.length === 1, "canvas snapshot captured");
  checks.canvasSnapshotSentRealPng = String(window.qa.snapshots[0].image_data_url || "").startsWith("data:image/png;base64,");

  // 5. Pick custom local folder via native Electron picker + check SVG format + export selected
  byTestId("fg-pick-dir").click();
  await wait(() => byTestId("fg-target-dir").value === "D:\\MyUrbanReport\\02_AnalysisFigures", "custom folder picked");
  checks.nativeFolderPickerWorked = window.qa.pickedCalls === 1;

  byTestId("fg-fmt-svg").click();
  await delay(40);
  byTestId("fg-export-btn").click();
  await wait(() => byTestId("fg-export-result") && window.qa.exports.length === 1, "export completed");

  const expReq = window.qa.exports[0];
  checks.exportedOnlySelectedFigures =
    expReq.figure_ids.includes("fig_111111111111") &&
    expReq.figure_ids.includes("fig_333333333333") &&
    !expReq.figure_ids.includes("fig_222222222222");
  checks.exportedCustomFolderAndFormats =
    expReq.target_dir === "D:\\MyUrbanReport\\02_AnalysisFigures" &&
    expReq.formats.includes("png") &&
    expReq.formats.includes("svg");

  // 6. Click 打开文件夹 -> calls window.udDesktop.openInExplorer
  byTestId("fg-open-folder").click();
  await wait(() => window.qa.openedFolders.length === 1, "explorer opened");
  checks.openInExplorerCalled = window.qa.openedFolders[0] === "D:\\MyUrbanReport\\02_AnalysisFigures";
  checks.mapCanvasIntact = Boolean(document.querySelector(".maplibregl-canvas"));

  return checks;
}

async function main() {
  const { build } = await import(pathToFileURL(path.join(frontend, "node_modules/vite/dist/node/index.js")));
  const entry = path.join(frontend, "harness-figures-entry.tsx").replaceAll("\\", "/");
  const code =
    'import React from "react";import {createRoot} from "react-dom/client";' +
    'import {SpatialMap3D} from "./src/components/SpatialMap3D";' +
    'import {FloatingSidebar} from "./src/components/shell/FloatingSidebar";' +
    'import {useStudioStore} from "./src/store/useStudioStore";' +
    "(" + fixture.toString() + ")()";
  const { output } = await build({
    root: frontend, configFile: false, envFile: false, publicDir: false, logLevel: "error",
    cacheDir: path.join(scratch, "vite"),
    plugins: [{ name: "test-figures", resolveId: (id) => (id === entry ? entry : null), load: (id) => (id === entry ? code : null) }],
    build: { write: false, minify: false, rollupOptions: { input: entry, output: { inlineDynamicImports: true } } },
  });
  const ses = session.fromPartition("figures-offline");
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
  console.log("figures_gallery_workstation:", JSON.stringify(result));
  assert.deepEqual(requests, []);
  assert.deepEqual(Object.keys(result).filter((k) => !result[k]), []);
  win.destroy();
}

app.on("window-all-closed", () => {});
setTimeout(() => app.exit(1), 105000);
app.whenReady().then(main).then(() => app.exit(0)).catch((e) => { console.error(e); app.exit(1); });
