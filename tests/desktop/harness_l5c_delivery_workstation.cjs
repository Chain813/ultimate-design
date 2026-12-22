// Offline Electron UI regression for L5-C Delivery Reporting & Media Studio:
// - Default `r0` tab makes 0 unsolicited `/api/v1/harness-delivery/*` fetches
// - Switching to `成果交付` keeps default SP4 view intact (`delivery-tab-s6`) with 0 `/harness-delivery` fetches
// - Switching to `完整汇报套件 (文本/PPT/视频)` (`delivery-tab-reporting`) opens `ReportingStudioPane`
// - Assembles dossier and verifies readiness pills (`l5c-dossier-readiness`)
// - Triggers real `.docx` blob download and checks `0 矛盾 · GB 45438-2025` badge
// - Triggers real `.pptx` blob download and renders 4×2 PNG contact sheet preview
// - Triggers real local `.mp4` blob download
// - Estimates AI video cost and verifies `l5c-generate-ai-video` stays disabled until `l5c-confirm-paid-video` is checked
// - Zero external network requests; `.maplibregl-canvas` stays intact throughout
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const frontend = path.resolve(__dirname, "../../desktop/frontend");

if (!process.versions.electron) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-l5c-deliv-"));
  const electron = process.env.UD_TEST_ELECTRON || require(path.join(frontend, "../electron/node_modules/electron"));
  const env = { ...process.env, UD_L5C_TEST: scratch, APPDATA: scratch, LOCALAPPDATA: scratch, HOME: scratch, USERPROFILE: scratch };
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
const scratch = process.env.UD_L5C_TEST;
app.setPath("userData", scratch);
app.commandLine.appendSwitch("use-angle", "swiftshader");

function fixture() {
  Object.defineProperty(navigator, "onLine", { value: false });
  const calls = [];
  const payloads = [];
  const downloads = [];
  const blobUrls = [];
  window.qa = { calls, payloads, downloads, blobUrls, store: useStudioStore };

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

  const TINY_PNG_B64 =
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";
  const TINY_ZIP = new Uint8Array([0x50, 0x4b, 0x05, 0x06, ...new Array(18).fill(0)]);
  const TINY_MP4 = new Uint8Array([
    0x00, 0x00, 0x00, 0x18, 0x66, 0x74, 0x79, 0x70,
    0x69, 0x73, 0x6f, 0x6d, 0x00, 0x00, 0x02, 0x00,
    0x69, 0x73, 0x6f, 0x6d, 0x69, 0x73, 0x6f, 0x32,
  ]);

  function binResp(bytes, mime, filename, extraHeaders = {}) {
    return new Response(bytes, {
      status: 200,
      headers: {
        "Content-Type": mime,
        "Content-Disposition": `attachment; filename="${filename}"`,
        "X-UD-GB45438-Standard": "GB 45438-2025",
        "X-UD-Contradiction-Count": "0",
        "X-UD-Roundtrip-Passed": "true",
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

    // Minimal L0 & SP4 mocks so HarnessPanel & default DeliveryLoopPane mount cleanly
    if (p.endsWith("/harness-r0/skills")) {
      return Response.json({ configured_model_available: true, requires_remote_consent: true, configured_model_name: "gemini-helium" });
    }
    if (p.endsWith("/harness-r0/runs/saved")) return Response.json({ items: [] });
    if (p.endsWith("/harness-s4/studies")) return Response.json({ project_id: "qa", items: [] });
    if (p.includes("/proposal-tree")) return Response.json({ project_id: "qa", items: [] });

    // ── L5-C Reporting & Media API mocks ──
    if (p.endsWith("/harness-delivery/bundles") && method === "GET") {
      return Response.json({ project_id: "qa", items: [], total: 0 });
    }
    if (p.endsWith("/harness-delivery/dossier") && method === "POST") {
      const readiness = {
        workspace: true,
        diagnosis_s2: true,
        massing_s4: true,
        statutory_l4: true,
        scene_ir_l5b: true,
        negotiation_s5: false,
        stage11: false,
      };
      const metric_receipt = {
        site_area_m2: 12000,
        plot_count: 2,
        existing_building_count: 1,
        proposed_building_count: 1,
        total_gfa_m2: 18500,
        far_a: 1.54,
        bcr_a_pct: 31.2,
        green_ratio_a_pct: 35.0,
        max_height_m: 33.0,
        sunlight_min_hours: 2.15,
        fire_violation_count: 0,
        svf_mean: 0.64,
        gvi_mean_pct: null,
      };
      const units = { site_area_m2: "m²", far_a: "", gvi_mean_pct: "%" };
      const dossierPayload = {
        dossier_id: "dos_l5c_qa_01",
        project_id: "qa",
        title: parsedBody?.title || "L5C 城市设计汇报套件",
        variant: parsedBody?.variant || "A",
        readiness,
        metric_receipt,
        units,
      };
      return Response.json({
        status: "ok",
        reason_code: "OK",
        project_id: "qa",
        dossier_id: "dos_l5c_qa_01",
        title: dossierPayload.title,
        variant: dossierPayload.variant,
        author: parsedBody?.author || "规划编制组",
        institution: parsedBody?.institution || "城市设计研究院",
        readiness,
        metric_receipt,
        units,
        statutory_rows: [],
        variant_comparison: {},
        phasing_summary: {},
        deliverables_inventory: [],
        figures_available: ["hero_white_model_png_b64", "site_overview_png_b64"],
        receipt_id: "rcpt_dos_01",
        dossier: dossierPayload,
      });
    }
    if (p.endsWith("/harness-delivery/report-docx") && method === "POST") {
      return binResp(
        TINY_ZIP,
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "ud_report_qa_27sec.docx",
        { "X-UD-Bundle-Id": "bnd_docx_01", "X-UD-Export-Format": "report_docx" },
      );
    }
    if (p.endsWith("/harness-delivery/deck-pptx") && method === "POST") {
      return binResp(
        TINY_ZIP,
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "ud_deck_qa_8slides.pptx",
        { "X-UD-Bundle-Id": "bnd_pptx_01", "X-UD-Export-Format": "deck_pptx" },
      );
    }
    if (p.endsWith("/harness-delivery/deck-preview") && method === "POST") {
      return Response.json({
        status: "ok",
        reason_code: "OK",
        project_id: "qa",
        slide_count: 8,
        width: 1280,
        height: 720,
        preview_data_url: `data:image/png;base64,${TINY_PNG_B64}`,
        image_path: "deck_preview_sheet.png",
        slides_meta: Array.from({ length: 8 }, (_, idx) => ({ index: idx + 1, title: `Slide ${idx + 1}` })),
        gb45438: { standard: "GB 45438-2025" },
        receipt_id: "rcpt_prev_01",
      });
    }
    if (p.endsWith("/harness-delivery/video/local-mp4") && method === "POST") {
      return binResp(
        TINY_MP4,
        "video/mp4",
        "ud_flythrough_qa.mp4",
        { "X-UD-Bundle-Id": "bnd_mp4_01", "X-UD-Export-Format": "local_mp4" },
      );
    }
    if (p.endsWith("/harness-delivery/video/ai-estimate") && method === "POST") {
      return Response.json({
        status: "ok",
        reason_code: "OK",
        project_id: "qa",
        model: "gemini-omni-1.2-flash",
        resolution: parsedBody?.resolution || "720p",
        duration_sec: parsedBody?.duration_sec || 5,
        tokens_per_sec: 5792,
        total_tokens: 28960,
        usd_per_sec: 0.0695,
        estimated_cost_usd: 0.3475,
        fx_rate: 7.25,
        estimated_cost_cny: 2.5194,
        unit_label: "元",
        paid_media_required: true,
        receipt_id: "rcpt_est_01",
      });
    }
    if (p.endsWith("/harness-delivery/video/ai-generate") && method === "POST") {
      if (!parsedBody?.confirm_paid_media) {
        return Response.json({ detail: "PAID_MEDIA_APPROVAL_REQUIRED" }, { status: 403 });
      }
      return Response.json({
        status: "unavailable",
        reason_code: "VIDEO_PROVIDER_NOT_CONFIGURED",
        quote: { estimated_cost_cny: 2.5194 },
        gb45438: { standard: "GB 45438-2025" },
        receipt_id: "rcpt_aiv_01",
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

  function DeliveryWorkstationTestHarness() {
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

  createRoot(document.getElementById("root")).render(React.createElement(DeliveryWorkstationTestHarness));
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
  const panel = () => document.querySelector("#ud-harness");
  const setVal = (el, val) => {
    const proto = el.tagName === "SELECT" ? HTMLSelectElement.prototype : el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, val);
    el.dispatchEvent(new Event(el.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  };
  const checks = {};

  // 1. Default `r0` tab makes ZERO unsolicited /harness-delivery fetches
  await wait(() => btn("方案推演") && !btn("方案推演").disabled, "map ready");
  btn("方案推演").click();
  await wait(() => panel(), "open panel on default r0");
  await delay(120);
  checks.noUnsolicitedDeliveryOnDefaultR0 = !window.qa.calls.some((c) => c.includes("/harness-delivery"));

  // 2. Switch to 成果交付 -> default SP4 view stays intact with 0 /harness-delivery fetches
  btn("成果交付").click();
  await wait(() => btn("读取台账对比") && byTestId("delivery-tab-s6") && byTestId("delivery-tab-reporting"), "delivery tab default SP4 view");
  await delay(100);
  checks.defaultSp4ViewIntact = byTestId("delivery-tab-s6").getAttribute("aria-pressed") === "true" && Boolean(btn("读取台账对比"));
  checks.noUnsolicitedDeliveryOnDefaultS6 = !window.qa.calls.some((c) => c.includes("/harness-delivery"));

  // 3. Switch to 完整汇报套件 (文本/PPT/视频) -> opens ReportingStudioPane
  byTestId("delivery-tab-reporting").click();
  await wait(() => byTestId("reporting-studio-pane") && byTestId("l5c-build-dossier"), "reporting studio pane opened");
  checks.reportingPaneOpened = true;

  // 4. Assemble dossier & verify readiness pills (5/7 ready)
  byTestId("l5c-build-dossier").click();
  await wait(() => {
    const container = byTestId("l5c-dossier-readiness");
    const txt = panel()?.textContent || "";
    return container && container.querySelectorAll('[data-testid^="l5c-readiness-"]').length >= 5 && txt.includes("5/7");
  }, "dossier readiness pills rendered");
  checks.dossierAssembled = true;

  // 5. Export 27-section DOCX -> real blob download + badge
  const dlBeforeDocx = window.qa.downloads.length;
  (await wait(() => { const el = byTestId("l5c-export-docx"); return el && !el.disabled ? el : null; }, "DOCX btn enabled")).click();
  await wait(() => window.qa.downloads.length > dlBeforeDocx, "DOCX download triggered");
  await wait(() => (byTestId("l5c-docx-badge")?.textContent || "").includes("GB 45438-2025"), "DOCX badge rendered");
  checks.docxExportDownloaded = window.qa.downloads.some((d) => d.download.endsWith(".docx") && d.href.startsWith("blob:"));

  // 6. Optional PPTX outline starts collapsed by default, then expands on demand -> real blob download + 4×2 preview sheet render
  const pptxDetails = byTestId("l5c-pptx-optional-section");
  checks.pptxSectionCollapsedByDefault = Boolean(pptxDetails) && pptxDetails.open === false;
  (await wait(() => byTestId("l5c-pptx-optional-toggle"), "PPTX optional toggle present")).click();
  await wait(() => byTestId("l5c-pptx-optional-section")?.open === true, "PPTX optional section expanded");
  checks.pptxSectionExpandedOnDemand = true;

  const dlBeforePptx = window.qa.downloads.length;
  (await wait(() => { const el = byTestId("l5c-export-pptx"); return el && !el.disabled ? el : null; }, "PPTX btn enabled")).click();
  await wait(() => window.qa.downloads.length > dlBeforePptx, "PPTX download triggered");
  checks.pptxExportDownloaded = window.qa.downloads.some((d) => d.download.endsWith(".pptx") && d.href.startsWith("blob:"));

  (await wait(() => { const el = byTestId("l5c-preview-pptx"); return el && !el.disabled ? el : null; }, "PPTX preview btn enabled")).click();
  const previewImg = await wait(() => byTestId("l5c-pptx-preview-img"), "PPTX 4x2 preview img rendered");
  checks.pptxPreviewRendered = String(previewImg.getAttribute("src") || "").startsWith("data:image/png;base64,");

  // 7. Optional video section starts collapsed by default, then expands on demand to export local zero-cost MP4
  const videoDetails = byTestId("l5c-video-optional-section");
  checks.videoSectionCollapsedByDefault = Boolean(videoDetails) && videoDetails.open === false;
  (await wait(() => byTestId("l5c-video-optional-toggle"), "video optional toggle present")).click();
  await wait(() => byTestId("l5c-video-optional-section")?.open === true, "video optional section expanded");
  checks.videoSectionExpandedOnDemand = true;

  const dlBeforeMp4 = window.qa.downloads.length;
  (await wait(() => { const el = byTestId("l5c-export-local-mp4"); return el && !el.disabled ? el : null; }, "MP4 btn enabled")).click();
  await wait(() => window.qa.downloads.length > dlBeforeMp4, "local MP4 download triggered");
  checks.localMp4Downloaded = window.qa.downloads.some((d) => d.download.endsWith(".mp4") && d.href.startsWith("blob:"));

  // 8. Paid AI video gate: estimate cost & ensure generate stays disabled until confirm_paid_media is checked
  const genBtn = byTestId("l5c-generate-ai-video");
  checks.aiVideoDisabledBeforeEstimateAndConfirm = genBtn.disabled === true;

  (await wait(() => { const el = byTestId("l5c-estimate-ai-video"); return el && !el.disabled ? el : null; }, "AI estimate btn enabled")).click();
  await wait(() => {
    const qText = byTestId("l5c-ai-video-quote")?.textContent || "";
    return qText.includes("2.52") || qText.includes("2.5194") || qText.includes("¥");
  }, "AI video cost quote rendered");
  checks.aiVideoStillDisabledWithoutConfirm = byTestId("l5c-generate-ai-video").disabled === true;

  const promptInput = byTestId("l5c-ai-video-prompt");
  if (promptInput) setVal(promptInput, "清晨航拍城市设计鸟瞰漫游镜头");
  const allowRemote = byTestId("l5c-ai-video-allow-remote");
  const publicConfirmed = byTestId("l5c-ai-video-public-confirmed");
  if (allowRemote && !allowRemote.checked) allowRemote.click();
  if (publicConfirmed && !publicConfirmed.checked) publicConfirmed.click();
  await delay(30);
  checks.aiVideoDisabledWithOnlyOutboundConsent = byTestId("l5c-generate-ai-video").disabled === true;

  const confirmPaid = byTestId("l5c-confirm-paid-video");
  if (!confirmPaid.checked) confirmPaid.click();
  await wait(() => byTestId("l5c-generate-ai-video").disabled === false, "AI video enabled after explicit confirm");
  checks.aiVideoEnabledAfterConfirm = true;

  // 9. Map canvas intact & all downloads backed by real blobs
  checks.mapCanvasIntact = Boolean(document.querySelector(".maplibregl-canvas")) && window.qa.blobUrls.length >= 3;

  return checks;
}

async function main() {
  const { build } = await import(pathToFileURL(path.join(frontend, "node_modules/vite/dist/node/index.js")));
  const entry = path.join(frontend, "harness-l5c-entry.tsx").replaceAll("\\", "/");
  const code =
    'import React from "react";import {createRoot} from "react-dom/client";' +
    'import {SpatialMap3D} from "./src/components/SpatialMap3D";' +
    'import {FloatingSidebar} from "./src/components/shell/FloatingSidebar";' +
    'import {useStudioStore} from "./src/store/useStudioStore";' +
    "(" + fixture.toString() + ")()";
  const { output } = await build({
    root: frontend, configFile: false, envFile: false, publicDir: false, logLevel: "error",
    cacheDir: path.join(scratch, "vite"),
    plugins: [{ name: "test-l5c", resolveId: (id) => (id === entry ? entry : null), load: (id) => (id === entry ? code : null) }],
    build: { write: false, minify: false, rollupOptions: { input: entry, output: { inlineDynamicImports: true } } },
  });
  const ses = session.fromPartition("l5c-offline");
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
  console.log("l5c_delivery_workstation:", JSON.stringify(result));
  assert.deepEqual(requests, []);
  assert.deepEqual(Object.keys(result).filter((k) => !result[k]), []);
  win.destroy();
}

app.on("window-all-closed", () => {});
setTimeout(() => app.exit(1), 105000);
app.whenReady().then(main).then(() => app.exit(0)).catch((e) => { console.error(e); app.exit(1); });
