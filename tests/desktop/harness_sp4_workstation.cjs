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
  const payloads = [];
  const downloads = [];
  window.qa = { calls, payloads, downloads, store: useStudioStore };

  // Spy on real browser anchor downloads triggered via `<a download=...>.click()`
  const origClick = HTMLAnchorElement.prototype.click;
  HTMLAnchorElement.prototype.click = function (...args) {
    if (this.hasAttribute("download") || this.download) {
      downloads.push({ download: String(this.download || this.getAttribute("download") || ""), href: String(this.href || "") });
      return;
    }
    return origClick.apply(this, args);
  };

  // Use BEIJING coordinates (116.40E, 39.91N) — completely distinct from old hardcoded Chengdu SAMPLE_BOARD_FC (104.082, 30.669)!
  const BJ_PARCEL_POLY = {
    type: "Polygon",
    coordinates: [[[116.398, 39.908], [116.402, 39.908], [116.402, 39.911], [116.398, 39.911], [116.398, 39.908]]],
  };
  const BJ_VOL_POLY = {
    type: "Polygon",
    coordinates: [[[116.399, 39.9085], [116.401, 39.9085], [116.401, 39.9102], [116.399, 39.9102], [116.399, 39.9085]]],
  };
  const BJ_MASSING_FC = {
    type: "FeatureCollection",
    features: [{
      type: "Feature",
      id: "bj_mass_a_1",
      properties: { feature_ref: "bj_mass_a_1", op: "massing", height_m: 19.5, base_height_m: 0 },
      geometry: BJ_VOL_POLY,
    }],
  };
  const BJ_STUDY = {
    study_id: "s4_bj_01",
    parcel_ref: "plot_808",
    parcel_name: "北京胡同更新地块",
    origin: "human",
    selected_variant: "A",
    conditions: { max_far: 1.8, max_height_m: 24, max_density_pct: 32, min_green_ratio_pct: 30, min_setback_m: 6 },
    comparison: {
      status: "ok",
      skill_id: "massing_study",
      operator_rev: "s4-massing.v1",
      parcel_ref: "plot_808",
      parcel_name: "北京胡同更新地块",
      parcel_geometry: BJ_PARCEL_POLY,
      conditions: { max_far: 1.8, max_height_m: 24 },
      variant_a: {
        variant_id: "A",
        parcel_ref: "plot_808",
        origin: "human",
        operator_rev: "s4-massing.v1",
        analysis_crs: "EPSG:32650",
        status: "ok",
        reason_code: "OK",
        params: { layout_type: "courtyard", orientation_deg: 0, setback_m: 6, podium_floors: 0, main_floors: 4, stepped_high_floors: 5, floor_height_m: 3.6, coverage_target_pct: 29, green_open_ratio_pct: 36, program_mix: { residential_pct: 50, commercial_pct: 30, public_service_pct: 20 }, rationale: "胡同院落" },
        metrics: { site_area_m2: 11200, buildable_area_m2: 8400, footprint_area_m2: 3248, total_gfa_m2: 16240, far: 1.45, building_density_pct: 29.0, green_ratio_pct: 36.0, max_height_m: 19.5, actual_min_setback_m: 6.4, protected_conflict_count: 0, demolition_ratio_pct: null, demolition_status: "insufficient_data", volume_count: 1 },
        violations: [],
        repair_history: [],
        repair_rounds_used: 0,
        features: BJ_MASSING_FC,
        disclaimer: "程序校核提示",
      },
      variant_b: {
        variant_id: "B",
        parcel_ref: "plot_808",
        origin: "human",
        operator_rev: "s4-massing.v1",
        analysis_crs: "EPSG:32650",
        status: "ok",
        reason_code: "OK",
        params: { layout_type: "point_towers", orientation_deg: 0, setback_m: 6, podium_floors: 0, main_floors: 4, stepped_high_floors: 5, floor_height_m: 3.6, coverage_target_pct: 25, green_open_ratio_pct: 40, program_mix: { residential_pct: 60, commercial_pct: 20, public_service_pct: 20 }, rationale: "点式" },
        metrics: { site_area_m2: 11200, buildable_area_m2: 8400, footprint_area_m2: 2800, total_gfa_m2: 14560, far: 1.3, building_density_pct: 25.0, green_ratio_pct: 40.0, max_height_m: 18.0, actual_min_setback_m: 6.8, protected_conflict_count: 0, demolition_ratio_pct: null, demolition_status: "insufficient_data", volume_count: 1 },
        violations: [],
        repair_history: [],
        repair_rounds_used: 0,
        features: BJ_MASSING_FC,
        disclaimer: "程序校核提示",
      },
      delta_b_minus_a: { far: -0.15 },
      disclaimer: "程序校核提示",
    },
    created_at: "2026-12-20T00:00:00Z",
  };
  const TINY_PNG_BYTES = new Uint8Array([
    137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82, 0, 0, 0, 1, 0, 0, 0, 1, 8, 2, 0, 0, 0, 144, 119, 83, 222,
    0, 0, 0, 12, 73, 68, 65, 84, 120, 156, 99, 248, 207, 192, 0, 0, 3, 1, 1, 0, 24, 221, 141, 176, 0, 0, 0, 0, 73, 69, 78, 68, 174, 66, 96, 130,
  ]);
  const TINY_ZIP_BYTES = new Uint8Array([0x50, 0x4b, 0x03, 0x04, 0x00, 0x00, 0x00, 0x00]);

  window.fetch = async (input, opts = {}) => {
    const p = new URL(String(input), "https://project.invalid").pathname;
    const method = (opts.method || "GET").toUpperCase();
    calls.push(method + " " + p);
    const parsedBody = opts.body && typeof opts.body === "string" ? (() => { try { return JSON.parse(opts.body); } catch { return null; } })() : null;
    if (parsedBody) payloads.push({ method, path: p, body: parsedBody });
    if (p.endsWith("/harness-r0/skills")) return Response.json({ configured_model_available: true, requires_remote_consent: true, configured_model_name: "deepseek-chat" });
    if (p.endsWith("/harness-r0/runs/saved")) return Response.json({ items: [] });
    if (p.endsWith("/harness-s4/studies")) return Response.json({ project_id: "qa", items: [BJ_STUDY] });
    if (p.endsWith("/harness-sp1/tree")) return Response.json({ project_id: "qa", items: [] });
    if (p.endsWith("/harness-s6/stage11/diff")) {
      return Response.json({
        status: "ok", project_id: "qa", target_plot_id: null, revision: "a".repeat(64), editable: true, suggested_count: 1,
        stage11_url: "#/delivery/phasing", notice: "默认保留人工现值",
        rows: [
          {
            plot_id: "808", name: "北京胡同更新地块",
            ledger_current: { renewal_mode: "", phase: "", start_year: null, duration_years: null, investment_wan: null, funding_source: "", macro_role: "" },
            harness_suggestion: { source_ref: "s4_bj_01", source_skill: "massing_study", origin: "human", renewal_mode: "改（有机更新·局部加建）", phase: "近期实施", macro_role: "FAR=1.45" },
            has_suggestion: true, has_diff: true, default_keep_manual: true, stage11_jump_url: "#/delivery/phasing?highlight_plot=808",
          },
        ],
      });
    }
    if (p.endsWith("/harness-s6/stage11/commit")) {
      return Response.json({
        status: "ok", project_id: "qa", updated_plot_ids: ["808"], new_revision: "b".repeat(64),
        stage11_jump_url: "#/delivery/phasing?highlight_plot=808",
        notice: "已通过乐观锁安全同步 1 个地块至 Stage 11 分期台账。",
      });
    }
    if (p.endsWith("/harness-s6/cartography/export")) {
      return new Response(TINY_PNG_BYTES, { status: 200, headers: { "Content-Type": "image/png", "Content-Disposition": 'attachment; filename="thematic-board.png"', "X-UD-GB45438-Standard": "GB 45438-2025" } });
    }
    if (p.endsWith("/harness-s6/camera-compare")) {
      const b = parsedBody || {};
      const aligned = Math.abs(Number(b.white_camera?.pitch ?? 0) - Number(b.render_camera?.pitch ?? 0)) < 0.5;
      return Response.json({
        aligned, mode: aligned ? "overlay_slider" : "side_by_side_forced",
        mismatched_fields: aligned ? [] : ["pitch"], white_model_pinned: true,
        warning: aligned ? null : "视角不一致，已强制降级为并排对照",
      });
    }
    if (p.endsWith("/harness-s6/narrative/verify")) {
      if (parsedBody?.export_docx) {
        return new Response(TINY_ZIP_BYTES, {
          status: 200,
          headers: {
            "Content-Type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "Content-Disposition": 'attachment; filename="harness-report-draft.docx"',
            "X-UD-GB45438-Standard": "GB 45438-2025",
          },
        });
      }
      return Response.json({
        status: "ok", verifier: "verifier_5_placeholder_lock",
        rendered_text: "GB 45438-2025", rendered_body: "本片区方案 A 容积率 1.45，最大建筑高度 19.5m，拆除占比 数据不足（未实测）。",
        effective_template: "", filled_values: { far_a: "1.45", max_height_a_m: "19.5m", demolition_a_pct: "数据不足（未实测）" },
        audit: { raw_numbers_blocked: false, blocked_raw_numbers: [], unknown_placeholders_blocked: [], fallback_applied: false, contradiction_count: 0, post_filter_hallucination_rate: 0.0 },
        gb45438: { standard: "GB 45438-2025", ai_generated: true, explicit_label: "GB 45438-2025", content_sha256: "c".repeat(64) },
      });
    }
    if (p.endsWith("/harness-s6/vector/export")) {
      if (parsedBody?.return_receipt_only) {
        return Response.json({
          status: "ok", format: "gpkg", filename: "harness_proposal_EPSG_4548.gpkg", target_crs: "EPSG:4548",
          feature_count: 1, bytes: 20480,
          roundtrip: { passed: true, driver: "GPKG", expected_count: 1, actual_count: 1, actual_crs: "EPSG:4548" },
          gb45438: { standard: "GB 45438-2025", ai_generated: false, explicit_label: "人工编绘" }, license_notice: "ODbL",
        });
      }
      return new Response(TINY_ZIP_BYTES, {
        status: 200,
        headers: {
          "Content-Type": "application/geopackage+sqlite3",
          "Content-Disposition": 'attachment; filename="harness_proposal_EPSG_4548.gpkg"',
          "X-UD-Target-CRS": "EPSG:4548",
          "X-UD-Roundtrip-Passed": "true",
          "X-UD-GB45438-Standard": "GB 45438-2025",
        },
      });
    }
    return p.endsWith(".pbf") ? new Response(new Uint8Array()) : Response.json({});
  };

  useStudioStore.setState({
    activeProjectId: "qa", mvtRevision: 1, loading: false,
    projectViewport: { project_id: "qa", project_version: 5, fit_source: "boundary", fit_revision: "a".repeat(32), fit_bbox: [116.395, 39.905, 116.405, 39.915] },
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
  const btnIncludes = (t) => [...document.querySelectorAll("button")].find((el) => el.textContent.trim().includes(t));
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
  await delay(120);

  // Verify real S6 heading
  const h2 = panel().querySelector("h2")?.textContent?.trim() || "";
  checks.deliveryHeaderFixed = h2.includes("交付") || h2.includes("合规");

  // 1. Stage 11 diff -> 3-way confirmation -> commit & jump link (#/delivery/phasing)
  btn("读取台账对比").click();
  const boxes = await wait(() => {
    const visible = [...panel().querySelectorAll('input[type="checkbox"]')].filter((el) => el.offsetParent !== null);
    return panel().textContent.includes("有采纳建议") && visible.length >= 4 ? visible : null;
  }, "stage11 diff checkboxes");
  boxes[0].click();
  boxes[1].click();
  boxes[3].click();
  await delay(60);
  btn("确认同步至 Stage 11").click();
  await wait(() => panel().textContent.includes("跳转 Stage 11 高亮地块"), "stage11 committed");
  const jumpAnchor = [...panel().querySelectorAll("a")].find((a) => a.textContent.includes("跳转 Stage 11"));
  checks.stage11JumpUrlValid = Boolean(jumpAnchor && String(jumpAnchor.getAttribute("href") || "").includes("#/delivery/phasing"));
  checks.stage11Synced = true;

  // 2. Thematic board export MUST send real Beijing geometry (NOT hardcoded Chengdu 104.082!) AND trigger real blob download!
  const boardBtn = await wait(() => { const b = btnIncludes("导出对比板"); return b && !b.disabled ? b : null; }, "board btn enabled");
  const dlBeforeBoard = window.qa.downloads.length;
  boardBtn.click();
  await wait(() => window.qa.payloads.some((x) => x.path.endsWith("/harness-s6/cartography/export")), "board request sent");
  await wait(() => window.qa.downloads.length > dlBeforeBoard, "board triggered real browser blob download");
  const boardReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-s6/cartography/export"));
  const boardJson = JSON.stringify(boardReq.body);
  checks.boardZeroHardcodedChengdu = !boardJson.includes("104.082") && !boardJson.includes("30.669") && boardJson.includes("116.39");
  checks.boardBlobDownloaded = window.qa.downloads.some((d) => d.download.includes("thematic-board") && d.href.startsWith("blob:"));

  // 3. Camera check MUST read LIVE MapLibre camera (NOT hardcoded Chengdu [104.0826, 30.6695]!)
  await wait(() => !btn("校验机位一致性").disabled, "camera btn enabled");
  setVal(panel().querySelector('[aria-label="效果图俯仰角"]'), "60");
  await delay(60);
  btn("校验机位一致性").click();
  await wait(() => panel().textContent.includes("已强制降级并排"), "camera downgrade");
  const camReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-s6/camera-compare"));
  const camJson = JSON.stringify(camReq?.body || {});
  checks.cameraLiveNoHardcodedChengdu = Boolean(
    camReq && camReq.body.project_id === "qa" && !camJson.includes("104.0826") && !camJson.includes("30.6695"),
  );
  checks.cameraForcedDowngrade = true;

  // 4. Verifier 5 MUST send real project metrics (far_a=1.45, NOT hardcoded 1.72!) AND DOCX export triggers real download!
  await wait(() => !btn("校核器 5 核验回填").disabled, "v5 btn enabled");
  btn("校核器 5 核验回填").click();
  await wait(() => panel().textContent.includes("矛盾数 0") && panel().textContent.includes("数据不足"), "verifier 5");
  const v5Req = window.qa.payloads.find((x) => x.path.endsWith("/harness-s6/narrative/verify") && !x.body.export_docx);
  checks.v5RealMetricsNoHardcoded172 = Boolean(v5Req && Number(v5Req.body.metric_receipt?.far_a) === 1.45 && Number(v5Req.body.metric_receipt?.max_height_a_m) === 19.5);
  checks.verifier5ZeroContradiction = true;

  const dlBeforeDocx = window.qa.downloads.length;
  await wait(() => !btn("导出合规 DOCX").disabled, "docx btn enabled");
  btn("导出合规 DOCX").click();
  await wait(() => window.qa.downloads.length > dlBeforeDocx, "docx triggered real browser blob download");
  checks.docxBlobDownloaded = window.qa.downloads.some((d) => d.download.endsWith(".docx") && d.href.startsWith("blob:"));

  // 5. CGCS2000 vector export MUST NOT hardcode return_receipt_only:true or Chengdu coords AND MUST trigger real blob download!
  const vecBtn = await wait(() => {
    const b = btn("导出矢量文件") || btnIncludes("导出矢量");
    return b && !b.disabled ? b : null;
  }, "vec btn enabled");
  const dlBeforeVec = window.qa.downloads.length;
  vecBtn.click();
  await wait(() => window.qa.payloads.some((x) => x.path.endsWith("/harness-s6/vector/export")), "vector export sent");
  await wait(() => window.qa.downloads.length > dlBeforeVec, "vector export triggered real browser blob download");
  const vecReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-s6/vector/export"));
  const vecJson = JSON.stringify(vecReq.body);
  checks.vectorNoReturnReceiptOnlyAndNoChengdu = Boolean(
    vecReq && !vecReq.body.return_receipt_only && !vecJson.includes("104.082") && vecJson.includes("116.39"),
  );
  checks.vectorBlobDownloaded = window.qa.downloads.some((d) => d.download.endsWith(".gpkg") && d.href.startsWith("blob:"));

  // Also verify secondary receipt-only button works cleanly when explicitly clicked
  const receiptOnlyBtn = btn("仅校验回执");
  if (receiptOnlyBtn && !receiptOnlyBtn.disabled) {
    receiptOnlyBtn.click();
    await wait(() => panel().textContent.includes("往返通过") && panel().textContent.includes("EPSG:4548"), "vector receipt displayed");
    checks.vectorReceiptButtonWorks = true;
  }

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
