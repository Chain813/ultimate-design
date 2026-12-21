// Offline Electron UI smoke regression for SP2 (quantitative S2 diagnosis, YAML/RAG rules, material jump, backfill staleness).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const frontend = path.resolve(__dirname, "../../desktop/frontend");

if (!process.versions.electron) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-sp2-ws-"));
  const electron = process.env.UD_TEST_ELECTRON || require(path.join(frontend, "../electron/node_modules/electron"));
  const env = { ...process.env, UD_SP2_TEST: scratch, APPDATA: scratch, LOCALAPPDATA: scratch, HOME: scratch, USERPROFILE: scratch };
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
const scratch = process.env.UD_SP2_TEST;
app.setPath("userData", scratch);
app.commandLine.appendSwitch("use-angle", "swiftshader");

function fixture() {
  Object.defineProperty(navigator, "onLine", { value: false });
  const calls = [];
  const payloads = {};
  window.qa = { calls, payloads, store: useStudioStore };
  const matId = "2".repeat(32);
  let treeStale = false;
  const boundary = {
    type: "Polygon",
    coordinates: [[[104.08, 30.665], [104.09, 30.665], [104.09, 30.675], [104.08, 30.675], [104.08, 30.665]]],
  };

  window.fetch = async (input, opts = {}) => {
    const p = new URL(String(input), "https://project.invalid").pathname;
    const method = (opts.method || "GET").toUpperCase();
    calls.push(method + " " + p);
    const parsedBody = opts.body && typeof opts.body === "string" ? (() => { try { return JSON.parse(opts.body); } catch { return opts.body; } })() : null;
    if (parsedBody && typeof parsedBody === "object") {
      payloads[method + " " + p] = parsedBody;
    }
    if (p.endsWith("/harness-r0/skills")) {
      return Response.json({ configured_model_available: true, requires_remote_consent: true, configured_model_name: "deepseek-chat" });
    }
    if (p.endsWith("/harness-r0/runs/saved")) return Response.json({ items: [] });
    if (p.endsWith("/harness-sp1/anchors")) {
      return Response.json({ project_id: "qa", revision: 0, max_revision: 0, can_undo: false, can_redo: false, items: [] });
    }
    if (p.endsWith("/harness-s4/parcels")) {
      return Response.json({
        project_id: "qa",
        protected_lock_count: 0,
        parcels: [{
          parcel_ref: "plot_202", plot_id: "202", name: "北京旧城更新地块", source: "plots", area_m2: 9600,
          defaults: { max_height_m: 24, min_setback_m: 6, max_far: 2.0, max_density_pct: 35 },
          geometry: boundary,
        }],
      });
    }
    if (p.endsWith("/harness-s4/evaluate")) {
      const mkVar = (id) => ({
        variant_id: id, parcel_ref: "plot_202", origin: "human", operator_rev: "s4-massing.v1", analysis_crs: "EPSG:32648",
        status: "ok", reason_code: "OK",
        params: { layout_type: "courtyard", orientation_deg: 0, setback_m: 6, podium_floors: 0, main_floors: 4, stepped_high_floors: 6, floor_height_m: 3.6, coverage_target_pct: 31, green_open_ratio_pct: 34, program_mix: { residential_pct: 50, commercial_pct: 30, public_service_pct: 20 }, rationale: "围合" },
        metrics: { site_area_m2: 9600, buildable_area_m2: 7200, footprint_area_m2: 2976, total_gfa_m2: 18432, far: 1.92, building_density_pct: 31.0, green_ratio_pct: 34.0, max_height_m: 28.0, actual_min_setback_m: 6.2, protected_conflict_count: 0, demolition_ratio_pct: null, demolition_status: "insufficient_data", volume_count: 1 },
        violations: [], repair_history: [], repair_rounds_used: 0,
        features: { type: "FeatureCollection", features: [{ type: "Feature", id: `mass_${id}`, properties: { feature_ref: `mass_${id}`, op: "massing", height_m: 28.0, base_height_m: 0 }, geometry: boundary }] },
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
      return Response.json({
        status: "ok", skill_id: "massing_study", operator_rev: "s4-massing.v1",
        parcel_ref: "plot_202", parcel_name: "北京旧城更新地块", parcel_geometry: boundary,
        conditions: parsedBody?.conditions || {}, variant_a: mkVar("A"), variant_b: mkVar("B"),
        delta_b_minus_a: { far: 0 }, disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
    }
    if (p.endsWith("/harness-sp2/diagnosis/run")) {
      return Response.json({
        status: "ok",
        reason_code: "OK",
        operator_rev: "s2-quant.v1",
        artifact_ref: "diag_test_01",
        scope_ref: "s2_scope_01",
        boundary,
        analysis_scope: { kind: "project_boundary", buffer_m: 0, analysis_only: true, is_buffered: false },
        metrics: {
          road_count: 2,
          measured_road_count: 1,
          unknown_road_count: 1,
          priority_road_count: 1,
          r800_cutoff: 9.0,
          choice_cutoff: 0.8,
          mean_gvi_pct: 9.2,
          plot_count: 1,
          mpi_measured_count: 0,
          mpi_uncomputed_count: 1,
          high_mpi_count: 0,
          mean_mpi_score: null,
          mpi_status: "insufficient_data",
          survey_count: 2,
          analysis_crs: "EPSG:32648",
          notice: "缺测绝不补 0。",
        },
        roads: [
          { feature_ref: "road_p1", label: "高可达低绿街", priority: true, rank: 1, status: "ok", reason_code: "PRIORITY_CHECK", r800: 9.4, choice_norm: 0.85, connectivity: 5, gvi_pct: 9.2, svf_pct: 30, sample_count: 1, coord: [104.084, 30.67] },
          { feature_ref: "road_u2", label: "缺样点支巷", priority: false, status: "insufficient_data", reason_code: "NO_MATCHED_SAMPLES", r800: 6.1, choice_norm: 0.4, connectivity: 3, gvi_pct: null, svf_pct: null, sample_count: 0, coord: [104.085, 30.671] },
        ],
        plot_diagnostics: [],
        survey_items: [
          { survey_no: 1, feature_ref: "road_p1", kind: "road", label: "高可达低绿街", status: "ok", reason_code: "PRIORITY_CHECK", coord: [104.084, 30.67], evidence_refs: ["ev1"], next_action: "优先现场踏勘" },
          { survey_no: 2, feature_ref: "road_u2", kind: "road", label: "缺样点支巷", status: "insufficient_data", reason_code: "NO_MATCHED_SAMPLES", coord: [104.085, 30.671], evidence_refs: ["ev2"], next_action: "补采绿视率" },
        ],
        features: { type: "FeatureCollection", features: [] },
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
    }
    if (p.endsWith("/harness-sp2/rules/check")) {
      return Response.json({
        status: "blocked",
        reason_code: "RULE_CONFLICT",
        ruleset_rev: "sp2-rules.v1",
        skill_id: "renewal_variants",
        summary: { total: 2, ok: 1, blocked: 1, insufficient_data: 0 },
        rule_results: [
          { rule_id: "R_PLAN_HEIGHT", title: "建筑限高上限校核", category: "regulatory_control", source_doc: "项目控规", clause: "不得超限高", machine_checkable: true, unit: "m", measured_value: 28, threshold_value: 24, delta: 4, status: "blocked", reason_code: "THRESHOLD_EXCEEDED", message: "实测/方案值 28m 触发阈值 24m（差值 +4m）。" },
          { rule_id: "R_PLAN_FAR", title: "地块容积率上限校核", category: "regulatory_control", source_doc: "项目控规", clause: "不得超上限", machine_checkable: true, unit: "", measured_value: 2.2, threshold_value: 2.5, delta: -0.3, status: "ok", reason_code: "WITHIN_THRESHOLD", message: "满足阈值。" },
        ],
        rag_query: "限高",
        retrieval_status: "matched",
        retrieved_clauses: [
          { clause_id: "mat_222_p2_0", origin_type: "project_material", source: "本项目资料 · 段落 #2", excerpt: "核心地块限高不得超过24米。", score: 1.0, material_id: matId, block_number: 2, start: 4, end: 11, ai_status: "disconnected" },
        ],
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
    }
    if (p.endsWith("/harness-sp2/evidence/materials")) {
      return Response.json({ project_id: "qa", items: [{ id: matId, name: "片区控规条件.pdf", kind: "pdf", sha256: "b".repeat(64), text_units: 2 }] });
    }
    if (p.includes("/harness-sp2/evidence/materials/") && p.endsWith("/jump")) {
      return Response.json({
        project_id: "qa",
        material: { id: matId, name: "片区控规条件.pdf", kind: "pdf", sha256: "b".repeat(64), ai_status: "disconnected", text_units: 2 },
        block: { number: 2, text: "核心地块限高不得超过24米。" },
        context_blocks: [{ number: 2, text: "核心地块限高不得超过24米。" }],
        highlight: { start: 4, end: 11, before: "核心地块", match: "限高不得超过2", after: "4米。" },
      });
    }
    if (p.endsWith("/harness-sp2/evidence/records")) {
      return Response.json({ project_id: "qa", evidence_revision: treeStale ? 1 : 0, items: [] });
    }
    if (p.endsWith("/harness-sp2/evidence/backfill")) {
      treeStale = true;
      return Response.json({ status: "ok", record_id: "fev_1", evidence_revision: 1, anchor_updated: false, invalidated_tree_node_ids: ["tree_old_1"], invalidated_count: 1, notice: "已登记现场证据回填（修订 e1），并自动将 1 份旧方案标为已失效（需重算）。" });
    }
    if (p.endsWith("/harness-sp1/tree")) {
      return Response.json({
        project_id: "qa",
        items: [{
          node_id: "tree_old_1",
          parent_node_id: null,
          skill_id: "renewal_variants",
          run_ref: "run_1",
          title: "旧版方案",
          branch_label: "main",
          snapshot_digest: "snap_001",
          boundary_revision: "a".repeat(32),
          project_version: 5,
          origin: "human",
          status: treeStale ? "stale_needs_recompute" : "saved",
          metrics: {},
          payload: {},
          created_at: "2026-12-20T00:00:00Z",
          stale: treeStale,
        }],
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
  await delay(100);

  // 1. Default R0 mount makes zero SP2 requests
  checks.noUnsolicitedSp2 = !window.qa.calls.some((c) => c.includes("harness-sp2"));

  // 2. Quantitative S2 diagnosis displays unmeasured honestly (未实测) and numbered checklist
  btn("定量诊断").click();
  await wait(() => btn("运行 S2 定量现状诊断"), "diag tab");
  btn("运行 S2 定量现状诊断").click();
  await wait(() => panel().textContent.includes("高可达低绿街") && panel().textContent.includes("未实测") && panel().textContent.includes("#2"), "diag results");
  const diagReq = window.qa.payloads["POST /api/v1/harness-sp2/diagnosis/run"];
  checks.diagPayloadValid = Boolean(diagReq && diagReq.project_id === "qa" && diagReq.boundary_revision === "a".repeat(32) && diagReq.project_version === 5);
  checks.diagQuantitativeOk = true;

  // 2b. Run S4 massing so shared cross-stage metrics auto-populate RulesCheckPane (eliminating empty metrics: {})
  btn("体块推敲").click();
  await wait(() => panel().textContent.includes("北京旧城更新地块"), "s4 tab loaded for cross-stage flow");
  btn("生成 3D 体块并校核").click();
  await wait(() => panel().textContent.includes("1.92"), "s4 massing metrics ready");

  // 3. Rules & RAG check auto-populates non-empty metrics from S4, sends real payload, renders disclaimer + jumps to local material
  btn("规范校核").click();
  await wait(() => btn("运行规则与规范校核"), "rules tab");
  await delay(80);
  btn("运行规则与规范校核").click();
  await wait(() => panel().textContent.includes("不构成法定合规审查") && btn("跳至本地原文段落 #2"), "rules & rag clauses");
  const rulesReq = window.qa.payloads["POST /api/v1/harness-sp2/rules/check"];
  const sentMetrics = rulesReq && rulesReq.metrics && typeof rulesReq.metrics === "object" ? rulesReq.metrics : {};
  checks.rulesAutoPopulatedNonEmptyMetrics =
    Object.keys(sentMetrics).length > 0 &&
    Number(sentMetrics.far) === 1.92 &&
    Number(sentMetrics.height_m) === 28 &&
    Number(sentMetrics.building_density_pct) === 31 &&
    Number(sentMetrics.green_ratio_pct) === 34;
  checks.rulesDisclaimerAndClause = true;
  btn("跳至本地原文段落 #2").click();
  await wait(() => panel().textContent.includes("片区控规条件.pdf") && panel().textContent.includes("限高不得超过2"), "material jump highlight");
  checks.materialJumpHighlighted = true;

  // 4. Submit field survey backfill -> verify actual outgoing payload & ProposalTree stale_needs_recompute!
  const targetInput = panel().querySelector('[aria-label="补调研对象代号"]');
  const notesInput = panel().querySelector('[aria-label="现场核实说明"]');
  setVal(targetInput, "road_u2");
  setVal(notesInput, "现场补采完成，已确认通行宽度与绿视遮蔽。");
  await delay(80);
  btn("提交现场回填并标记旧方案失效").click();
  await wait(() => panel().textContent.includes("自动将 1 份旧方案标为已失效"), "backfill invalidated notice");
  const bfReq = window.qa.payloads["POST /api/v1/harness-sp2/evidence/backfill"];
  checks.backfillPayloadValid = Boolean(bfReq && bfReq.target_ref === "road_u2" && String(bfReq.notes || "").includes("现场补采完成"));
  checks.backfillInvalidated = true;

  // 4b. Verify no unmount amnesia: switching back to 定量诊断 still retains prior diagnosis output!
  btn("定量诊断").click();
  await delay(60);
  checks.noUnmountAmnesiaOnDiag = panel().textContent.includes("高可达低绿街");

  btn("方案树").click();
  await wait(() => panel().textContent.includes("证据已更新·需重算"), "tree reflects stale status");
  checks.treeShowsStale = true;

  return checks;
}

async function main() {
  const { build } = await import(pathToFileURL(path.join(frontend, "node_modules/vite/dist/node/index.js")));
  const entry = path.join(frontend, "harness-sp2-entry.tsx").replaceAll("\\", "/");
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
    plugins: [{ name: "test-sp2", resolveId: (id) => (id === entry ? entry : null), load: (id) => (id === entry ? code : null) }],
    build: { write: false, minify: false, rollupOptions: { input: entry, output: { inlineDynamicImports: true } } },
  });
  const ses = session.fromPartition("sp2-offline");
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
  console.log("sp2_workstation:", JSON.stringify(result));
  assert.deepEqual(requests, []);
  assert.deepEqual(Object.keys(result).filter((k) => !result[k]), []);
  win.destroy();
}

app.on("window-all-closed", () => {});
setTimeout(() => app.exit(1), 95000);
app.whenReady().then(main).then(() => app.exit(0)).catch((e) => { console.error(e); app.exit(1); });
