// Offline Electron UI smoke regression for SP5 (S5 bidirectional negotiation, teacher course template, student audit, read-only MCP denial).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const frontend = path.resolve(__dirname, "../../desktop/frontend");

if (!process.versions.electron) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-sp5-ws-"));
  const electron = process.env.UD_TEST_ELECTRON || require(path.join(frontend, "../electron/node_modules/electron"));
  const env = { ...process.env, UD_SP5_TEST: scratch, APPDATA: scratch, LOCALAPPDATA: scratch, HOME: scratch, USERPROFILE: scratch };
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
const scratch = process.env.UD_SP5_TEST;
app.setPath("userData", scratch);
app.commandLine.appendSwitch("use-angle", "swiftshader");

function fixture() {
  Object.defineProperty(navigator, "onLine", { value: false });
  const calls = [];
  const payloads = [];
  window.qa = { calls, payloads, store: useStudioStore };
  let demands = [];
  const sampleYaml = "schema_version: ud.course_brief.v1\ntemplate_id: studio_2026\ncourse_title: 城市更新课程\nenabled_skills:\n  - negotiation\nallowed_ai_modes:\n  - manual_only\n";

  window.fetch = async (input, opts = {}) => {
    const p = new URL(String(input), "https://project.invalid").pathname;
    const method = (opts.method || "GET").toUpperCase();
    calls.push(method + " " + p);
    const parsedBody = opts.body && typeof opts.body === "string" ? (() => { try { return JSON.parse(opts.body); } catch { return null; } })() : null;
    if (parsedBody) payloads.push({ method, path: p, body: parsedBody });
    if (p.endsWith("/harness-r0/skills")) return Response.json({ configured_model_available: true, requires_remote_consent: true, configured_model_name: "deepseek-chat" });
    if (p.endsWith("/harness-r0/runs/saved")) return Response.json({ items: [] });
    if (p.endsWith("/harness-sp1/anchors")) {
      return Response.json({
        project_id: "qa", revision: 1, max_revision: 1, can_undo: false, can_redo: false,
        items: [{
          anchor_id: "anc_heritage_09", kind: "gate", label: "南门历史牌坊",
          geometry: { type: "Point", coordinates: [104.083, 30.67] },
          properties: { origin: "human", access: "open", verified: true },
          created_at: "2026-12-20T00:00:00Z", updated_at: "2026-12-20T00:00:00Z",
        }],
      });
    }
    if (p.endsWith("/harness-sp1/tree")) {
      return Response.json({
        project_id: "qa", project_version: 5, boundary_revision: "a".repeat(32),
        items: [{
          node_id: "tree_r0_real", parent_node_id: null, skill_id: "renewal_variants", run_ref: "r0_real_1",
          title: "已保存真实方案", branch_label: "main", snapshot_digest: "snap_real",
          boundary_revision: "a".repeat(32), project_version: 5, origin: "human", status: "saved",
          metrics: {},
          payload: {
            actions: [
              { action_ref: "real_tree_a1", feature_ref: "bldg_hist_09", target_stable_uid: "bldg_hist_09", op: "repair", summary: "保留修缮历史立面" },
              { action_ref: "real_tree_b1", feature_ref: "bldg_hist_09", target_stable_uid: "bldg_hist_09", op: "reuse", summary: "功能活化复用" },
            ],
          },
          created_at: "2026-12-20T00:00:00Z", stale: false,
        }],
      });
    }
    if (p.endsWith("/harness-s4/parcels")) {
      return Response.json({
        project_id: "qa",
        protected_lock_count: 0,
        parcels: [{
          parcel_ref: "plot_808", plot_id: "808", name: "历史街区核心地块", source: "plots", area_m2: 9600,
          defaults: { max_height_m: 24, min_setback_m: 6, max_far: 2.0, max_density_pct: 35 },
          geometry: { type: "Polygon", coordinates: [[[104.082, 30.669], [104.083, 30.669], [104.083, 30.67], [104.082, 30.67], [104.082, 30.669]]] },
        }],
      });
    }
    if (p.endsWith("/harness-s4/studies")) {
      return Response.json({ project_id: "qa", items: [] });
    }
    if (p.endsWith("/harness-s5/demands") && method === "GET") return Response.json({ demands, rounds: [] });
    if (p.endsWith("/harness-s5/demands") && method === "POST") {
      const b = parsedBody || {};
      const item = { ...b, demand_id: "dem_ui01", created_at: "2026-12-20T00:00:00Z" };
      demands.push(item);
      return Response.json({ status: "ok", item });
    }
    if (p.endsWith("/harness-s5/negotiation/evaluate")) {
      const b = parsedBody || {};
      const firstBRef = b.variant_b_actions?.[0]?.action_ref || "b_act_1";
      const targetUid = demands[0]?.target_stable_uid || "bldg_hist_09";
      return Response.json({
        status: "ok", demand_count: demands.length || 1,
        variant_a: { status: "ok", summary: { total_demands: 1, addressed_count: 1, conflict_count: 0, must_conflict_count: 0, unaddressed_count: 0, satisfaction_rate_pct: 100 }, demand_to_actions: [], action_to_demands: [] },
        variant_b: {
          status: "ok", summary: { total_demands: 1, addressed_count: 1, conflict_count: 0, must_conflict_count: 0, unaddressed_count: 0, satisfaction_rate_pct: 100 },
          demand_to_actions: [{ demand_id: "dem_ui01", stakeholder_group: "heritage_expert", stakeholder_label: "文保专家", target_stable_uid: targetUid, priority: "must", intent: "preserve", status: "addressed", matched_action_refs: [firstBRef], conflicting_action_refs: [], conflict_reason: null }],
          action_to_demands: [],
        },
        disclaimer: "程序校核提示",
      });
    }
    if (p.endsWith("/harness-s5/course-template")) {
      return Response.json({ project_id: "qa", is_custom: false, template: {}, serialized: sampleYaml, format: "yaml" });
    }
    if (p.endsWith("/harness-s5/course-template/import")) {
      return Response.json({ status: "ok", template: {}, serialized: sampleYaml });
    }
    if (p.endsWith("/harness-s5/student-audit")) {
      return Response.json({
        status: "ok", project_id: "qa", template_id: "studio_2026",
        attribution: { total_actions: 2, human_count: 1, ai_edited_count: 1, ai_count: 0, human_pct: 50, ai_edited_pct: 50, ai_pct: 0, status: "ok" },
        completed_skills: ["negotiation"], missing_template_skills: [], field_evidence_count: 1,
        policy_violations: [], policy_compliant: true, decision_audit_chain: [],
      });
    }
    if (p.endsWith("/harness-s5/mcp/tools")) {
      return Response.json({ read_only: true, tools: [{ name: "get_authorized_project_meta", description: "ro" }, { name: "get_diagnosis_summary", description: "ro" }, { name: "get_adopted_proposals", description: "ro" }, { name: "search_project_materials_summary", description: "ro" }] });
    }
    if (p.endsWith("/harness-s5/mcp/rpc")) {
      const b = parsedBody || {};
      if (b.rpc?.params?.name === "execute_sql") {
        return Response.json({ jsonrpc: "2.0", id: 1, error: { code: -32601, message: "PERMISSION_DENIED_READONLY_MCP" } });
      }
      return Response.json({ jsonrpc: "2.0", id: 1, result: { structuredContent: { project_id: "qa", read_only: true } } });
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
  checks.noUnsolicitedS5 = !window.qa.calls.some((c) => c.includes("harness-s5"));

  btn("协商与教学").click();
  await wait(() => panel().textContent.includes("仅 4 个只读工具") || panel().textContent.includes("只读 MCP"), "ecosystem tab loaded");
  const h2 = panel().querySelector("h2")?.textContent?.trim() || "";
  checks.ecosystemHeaderFixed = h2.includes("协商") || h2.includes("教学");
  // MCP diagnostics must live inside a collapsed <details> element, not polluting primary planner UI!
  const mcpDetails = [...panel().querySelectorAll("details")].find((d) => d.textContent.includes("MCP"));
  checks.mcpCollapsedInDetails = Boolean(mcpDetails && !mcpDetails.open);
  checks.mcpListLoaded = true;

  // Register demand bound to a real non-default target UID (`bldg_hist_09`)
  const targetInput = panel().querySelector('[aria-label="绑定对象 stable_uid"]');
  if (targetInput) {
    setVal(targetInput, "bldg_hist_09");
    await delay(40);
  }
  btn("登记绑定诉求").click();
  await wait(() => panel().textContent.includes("dem_ui01"), "demand created");

  // Load real actions from Proposal Tree (`从工程成果载入`) or add real action via builder, then evaluate!
  const loadTreeBtn = btn("从工程成果载入") || btnIncludes("从工程成果") || btnIncludes("载入方案树");
  if (loadTreeBtn && !loadTreeBtn.disabled) {
    loadTreeBtn.click();
    await delay(80);
  }
  const addBBtn = btn("添加到方案 B");
  if (addBBtn && !addBBtn.disabled) {
    addBBtn.click();
    await delay(60);
  } else {
    const addABtn = btn("添加到方案 A");
    if (addABtn && !addABtn.disabled) {
      addABtn.click();
      await delay(60);
    }
  }
  const evalBtn = await wait(() => { const b = btnIncludes("评估 A/B 双向追溯矩阵"); return b && !b.disabled ? b : null; }, "eval btn ready");
  evalBtn.click();
  await wait(() => panel().textContent.includes("方案 B 满足率：100%") && panel().textContent.includes("已响应"), "matrix evaluated");

  // Inspect actual outgoing negotiation payload: MUST NOT send legacy hardcoded `close_gate` + `open_gate` pair!
  const negReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-s5/negotiation/evaluate"));
  const vaActs = negReq?.body?.variant_a_actions || [];
  const vbActs = negReq?.body?.variant_b_actions || [];
  const isLegacyHardcodedPair =
    vaActs.length === 1 && vbActs.length === 1 &&
    vaActs[0]?.action_ref === "a_act_1" && vaActs[0]?.op === "close_gate" &&
    vbActs[0]?.action_ref === "b_act_1" && vbActs[0]?.op === "open_gate";
  const allTargets = [...vaActs, ...vbActs].map((a) => a.target_stable_uid);
  checks.negotiationActionsNotHardcodedStub = Boolean(
    negReq && (vaActs.length > 0 || vbActs.length > 0) && !isLegacyHardcodedPair && !allTargets.includes("gate_01"),
  );
  checks.negotiationMatrixOk = true;

  await wait(() => !btn("保存任务书模板").disabled, "tpl btn ready");
  btn("保存任务书模板").click();
  await wait(() => panel().textContent.includes("已保存教师课程任务书模板"), "template saved");
  await wait(() => !btn("生成学生署名审计包").disabled, "audit btn ready");
  btn("生成学生署名审计包").click();
  await wait(() => panel().textContent.includes("人工 50% / AI编辑 50%"), "student audit shown");
  checks.teacherAndAuditOk = true;

  // Open collapsed developer MCP <details> before running write-denial self-test
  if (mcpDetails && !mcpDetails.open) {
    mcpDetails.querySelector("summary")?.click();
    await delay(40);
  }
  await wait(() => btn("安全自检：越权写库拦截") && !btn("安全自检：越权写库拦截").disabled, "mcp deny btn ready");
  btn("安全自检：越权写库拦截").click();
  await wait(() => panel().textContent.includes("PERMISSION_DENIED_READONLY_MCP"), "mcp write denied");
  const mcpReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-s5/mcp/rpc"));
  checks.mcpRpcPayloadValid = Boolean(mcpReq && mcpReq.body.project_id === "qa" && mcpReq.body.rpc?.params?.name === "execute_sql");
  checks.mcpWriteDeniedOk = true;

  return checks;
}

async function main() {
  const { build } = await import(pathToFileURL(path.join(frontend, "node_modules/vite/dist/node/index.js")));
  const entry = path.join(frontend, "harness-sp5-entry.tsx").replaceAll("\\", "/");
  const code =
    'import React from "react";import {createRoot} from "react-dom/client";' +
    'import {SpatialMap3D} from "./src/components/SpatialMap3D";import {useStudioStore} from "./src/store/useStudioStore";' +
    "(" + fixture.toString() + ")()";
  const { output } = await build({
    root: frontend, configFile: false, envFile: false, publicDir: false, logLevel: "error",
    cacheDir: path.join(scratch, "vite"),
    plugins: [{ name: "test-sp5", resolveId: (id) => (id === entry ? entry : null), load: (id) => (id === entry ? code : null) }],
    build: { write: false, minify: false, rollupOptions: { input: entry, output: { inlineDynamicImports: true } } },
  });
  const ses = session.fromPartition("sp5-offline");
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
  console.log("sp5_workstation:", JSON.stringify(result));
  assert.deepEqual(requests, []);
  assert.deepEqual(Object.keys(result).filter((k) => !result[k]), []);
  win.destroy();
}

app.on("window-all-closed", () => {});
setTimeout(() => app.exit(1), 95000);
app.whenReady().then(main).then(() => app.exit(0)).catch((e) => { console.error(e); app.exit(1); });
