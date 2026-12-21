// Offline Electron UI smoke regression for SP4 (Stage 11 3-way sync, thematic board, camera forced downgrade, Verifier 5, CGCS2000 roundtrip).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const frontend = path.resolve(__dirname, "../../desktop/frontend");

if (!process.versions.electron) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-sp4-ws-"));
  const electron = process.env.UD_TEST_ELECTRON || require(path.join(frontend, "../electron/node_modules/electron"));
  const env = { ...process.env, UD_SP4_TEST: scratch, APPDATA: scratch, LOCALAPPDATA: scratch, HOME: scratch, USERPROFILE: scratch };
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
const scratch = process.env.UD_SP4_TEST;
app.setPath("userData", scratch);
app.commandLine.appendSwitch("use-angle", "swiftshader");

function fixture() {
  Object.defineProperty(navigator, "onLine", { value: false });
  const calls = [];
  window.qa = { calls, store: useStudioStore };
  const TINY_PNG_BYTES = new Uint8Array([
    137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82, 0, 0, 0, 1, 0, 0, 0, 1, 8, 2, 0, 0, 0, 144, 119, 83, 222,
    0, 0, 0, 12, 73, 68, 65, 84, 120, 156, 99, 248, 207, 192, 0, 0, 3, 1, 1, 0, 24, 221, 141, 176, 0, 0, 0, 0, 73, 69, 78, 68, 174, 66, 96, 130,
  ]);

  window.fetch = async (input, opts = {}) => {
    const p = new URL(String(input), "https://project.invalid").pathname;
    const method = (opts.method || "GET").toUpperCase();
    calls.push(method + " " + p);
    if (p.endsWith("/harness-r0/skills")) return Response.json({ configured_model_available: true, requires_remote_consent: true, configured_model_name: "deepseek-chat" });
    if (p.endsWith("/harness-r0/runs/saved")) return Response.json({ items: [] });
    if (p.endsWith("/harness-s6/stage11/diff")) {
      return Response.json({
        status: "ok", project_id: "qa", target_plot_id: null, revision: "a".repeat(64), editable: true, suggested_count: 1,
        stage11_url: "#/delivery?stage=11", notice: "默认保留人工现值",
        rows: [
          {
            plot_id: "101", name: "核心更新地块",
            ledger_current: { renewal_mode: "", phase: "", start_year: null, duration_years: null, investment_wan: null, funding_source: "", macro_role: "" },
            harness_suggestion: { source_ref: "s4_1", source_skill: "massing_study", origin: "human", renewal_mode: "有机更新·局部加建", phase: "近期实施", macro_role: "FAR=1.72" },
            has_suggestion: true, has_diff: true, default_keep_manual: true, stage11_jump_url: "#/delivery?stage=11&highlight_plot=101",
          },
        ],
      });
    }
    if (p.endsWith("/harness-s6/stage11/commit")) {
      return Response.json({
        status: "ok", project_id: "qa", updated_plot_ids: ["101"], new_revision: "b".repeat(64),
        stage11_jump_url: "#/delivery?stage=11&highlight_plot=101",
        notice: "已通过乐观锁安全同步 1 个地块至 Stage 11 分期台账。",
      });
    }
    if (p.endsWith("/harness-s6/cartography/export")) {
      return new Response(TINY_PNG_BYTES, { status: 200, headers: { "Content-Type": "image/png", "Content-Disposition": 'attachment; filename="thematic-board.png"', "X-UD-GB45438-Standard": "GB 45438-2025" } });
    }
    if (p.endsWith("/harness-s6/camera-compare")) {
      const b = opts.body ? JSON.parse(String(opts.body)) : {};
      const aligned = b.white_camera?.pitch === b.render_camera?.pitch;
      return Response.json({
        aligned, mode: aligned ? "overlay_slider" : "side_by_side_forced",
        mismatched_fields: aligned ? [] : ["pitch"], white_model_pinned: true,
        warning: aligned ? null : "视角不一致，已强制降级为并排对照",
      });
    }
    if (p.endsWith("/harness-s6/narrative/verify")) {
      return Response.json({
        status: "ok", verifier: "verifier_5_placeholder_lock",
        rendered_text: "GB 45438-2025", rendered_body: "本片区方案 A 容积率 1.72，最大建筑高度 21.6m，拆除占比 数据不足（未实测）。",
        effective_template: "", filled_values: { far_a: "1.72" },
        audit: { raw_numbers_blocked: false, blocked_raw_numbers: [], unknown_placeholders_blocked: [], fallback_applied: false, contradiction_count: 0, post_filter_hallucination_rate: 0.0 },
        gb45438: { standard: "GB 45438-2025", ai_generated: true, explicit_label: "GB 45438-2025", content_sha256: "c".repeat(64) },
      });
    }
    if (p.endsWith("/harness-s6/vector/export")) {
      return Response.json({
        status: "ok", format: "gpkg", filename: "harness_proposal_EPSG_4544.gpkg", target_crs: "EPSG:4544",
        feature_count: 2, bytes: 20480,
        roundtrip: { passed: true, driver: "GPKG", expected_count: 2, actual_count: 2, actual_crs: "EPSG:4544" },
        gb45438: { standard: "GB 45438-2025", ai_generated: false, explicit_label: "人工编绘" }, license_notice: "ODbL",
      });
    }
    return p.endsWith(".pbf") ? new Response(new Uint8Array()) : Response.json({});
  };

  useStudioStore.setState({
    activeProjectId: "qa", mvtRevision: 1, loading: false,
    projectViewport: { project_id: "qa", project_version: 5, fit_source: "boundary", fit_revision: "a".repeat(32), fit_bbox: [104.08, 30.665, 104.09, 30.675] },
  });
  createRoot(document.getElementById("root")).render(
    React.createElement(SpatialMap3D, {
      stageHud: true, initialPitch: 0,
      defaultLayers: { roads: false, buildings: false, boundary: false, syntax: false, plots: false, landuse: false, water: false, rails: false },
      viewportPadding: { left: 108, right: 120, top: 48, bottom: 62 },
    }),
  );
}

async function inspect() {
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const wait = async (fn, why) => {
    for (let i = 0; i < 120; i++) { const v = fn(); if (v) return v; await delay(40); }
    throw Error(why + " | text=" + document.body.innerText.slice(0, 320));
  };
  const btn = (t) => [...document.querySelectorAll("button")].find((el) => el.textContent.trim().replace(/\s+/g, " ") === t);
  const panel = () => document.querySelector("#ud-harness");
  const setVal = (el, val) => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value").set.call(el, val);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  };
  const checks = {};

  await wait(() => btn("方案推演") && !btn("方案推演").disabled, "map ready");
  btn("方案推演").click();
  await wait(() => panel(), "open panel");
  await delay(80);
  checks.noUnsolicitedS6 = !window.qa.calls.some((c) => c.includes("harness-s6"));

  btn("成果交付").click();
  await wait(() => btn("读取台账对比"), "delivery tab");

  // 1. Stage 11 diff -> 3-way confirmation -> commit & jump link
  btn("读取台账对比").click();
  await wait(() => panel().textContent.includes("核心更新地块"), "stage11 diff");
  const boxes = [...panel().querySelectorAll('input[type="checkbox"]')];
  // Check plot 101 + humanReviewed + confirmWrite (preserveManual is already true)
  boxes[0].click();
  boxes[1].click();
  boxes[3].click();
  await delay(60);
  btn("确认同步至 Stage 11").click();
  await wait(() => panel().textContent.includes("跳转 Stage 11 高亮地块"), "stage11 committed");
  checks.stage11Synced = true;

  // 2. Thematic board export with GB 45438 (wait for Stage 11 refresh busy flag to clear)
  await wait(() => !btn("导出对比板（含比例尺/指北针/GB 45438）").disabled, "board btn enabled");
  btn("导出对比板（含比例尺/指北针/GB 45438）").click();
  await wait(() => panel().textContent.includes("GB 45438-2025"), "board exported");
  checks.boardExported = true;

  // 3. Camera mismatch forces side-by-side downgrade
  await wait(() => !btn("校验机位一致性").disabled, "camera btn enabled");
  setVal(panel().querySelector('[aria-label="效果图俯仰角"]'), "60");
  await delay(60);
  btn("校验机位一致性").click();
  await wait(() => panel().textContent.includes("已强制降级并排"), "camera downgrade");
  checks.cameraForcedDowngrade = true;

  // 4. Verifier 5 fills receipt & keeps missing honest
  await wait(() => !btn("校核器 5 核验回填").disabled, "v5 btn enabled");
  btn("校核器 5 核验回填").click();
  await wait(() => panel().textContent.includes("矛盾数 0") && panel().textContent.includes("数据不足"), "verifier 5");
  checks.verifier5ZeroContradiction = true;

  // 5. CGCS2000 vector GDAL roundtrip check
  await wait(() => !btn("校验导出").disabled, "vec btn enabled");
  btn("校验导出").click();
  await wait(() => panel().textContent.includes("往返通过") && panel().textContent.includes("EPSG:4544"), "vector roundtrip");
  checks.vectorRoundtripOk = true;

  return checks;
}

async function main() {
  const { build } = await import(pathToFileURL(path.join(frontend, "node_modules/vite/dist/node/index.js")));
  const entry = path.join(frontend, "harness-sp4-entry.tsx").replaceAll("\\", "/");
  const code =
    'import React from "react";import {createRoot} from "react-dom/client";' +
    'import {SpatialMap3D} from "./src/components/SpatialMap3D";import {useStudioStore} from "./src/store/useStudioStore";' +
    "(" + fixture.toString() + ")()";
  const { output } = await build({
    root: frontend, configFile: false, envFile: false, publicDir: false, logLevel: "error",
    cacheDir: path.join(scratch, "vite"),
    plugins: [{ name: "test-sp4", resolveId: (id) => (id === entry ? entry : null), load: (id) => (id === entry ? code : null) }],
    build: { write: false, minify: false, rollupOptions: { input: entry, output: { inlineDynamicImports: true } } },
  });
  const ses = session.fromPartition("sp4-offline");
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
  console.log("sp4_workstation:", JSON.stringify(result));
  assert.deepEqual(requests, []);
  assert.deepEqual(Object.keys(result).filter((k) => !result[k]), []);
  win.destroy();
}

app.on("window-all-closed", () => {});
setTimeout(() => app.exit(1), 95000);
app.whenReady().then(main).then(() => app.exit(0)).catch((e) => { console.error(e); app.exit(1); });
