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
  window.qa = { calls, store: useStudioStore };
  let demands = [];
  const sampleYaml = "schema_version: ud.course_brief.v1\ntemplate_id: studio_2026\ncourse_title: 城市更新课程\nenabled_skills:\n  - negotiation\nallowed_ai_modes:\n  - manual_only\n";

  window.fetch = async (input, opts = {}) => {
    const p = new URL(String(input), "https://project.invalid").pathname;
    const method = (opts.method || "GET").toUpperCase();
    calls.push(method + " " + p);
    if (p.endsWith("/harness-r0/skills")) return Response.json({ configured_model_available: true, requires_remote_consent: true, configured_model_name: "deepseek-chat" });
    if (p.endsWith("/harness-r0/runs/saved")) return Response.json({ items: [] });
    if (p.endsWith("/harness-s5/demands") && method === "GET") return Response.json({ demands, rounds: [] });
    if (p.endsWith("/harness-s5/demands") && method === "POST") {
      const b = JSON.parse(String(opts.body));
      const item = { ...b, demand_id: "dem_ui01", created_at: "2026-12-20T00:00:00Z" };
      demands.push(item);
      return Response.json({ status: "ok", item });
    }
    if (p.endsWith("/harness-s5/negotiation/evaluate")) {
      return Response.json({
        status: "ok", demand_count: 1,
        variant_a: { status: "blocked", summary: { total_demands: 1, addressed_count: 0, conflict_count: 1, must_conflict_count: 1, unaddressed_count: 0, satisfaction_rate_pct: 0 }, demand_to_actions: [], action_to_demands: [] },
        variant_b: {
          status: "ok", summary: { total_demands: 1, addressed_count: 1, conflict_count: 0, must_conflict_count: 0, unaddressed_count: 0, satisfaction_rate_pct: 100 },
          demand_to_actions: [{ demand_id: "dem_ui01", stakeholder_group: "resident", stakeholder_label: "片区居民代表", target_stable_uid: "gate_01", priority: "must", intent: "open_access", status: "addressed", matched_action_refs: ["b_act_1"], conflicting_action_refs: [], conflict_reason: null }],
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
      const b = JSON.parse(String(opts.body));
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
  const panel = () => document.querySelector("#ud-harness");
  const checks = {};

  await wait(() => btn("方案推演") && !btn("方案推演").disabled, "map ready");
  btn("方案推演").click();
  await wait(() => panel(), "open panel");
  await delay(80);
  checks.noUnsolicitedS5 = !window.qa.calls.some((c) => c.includes("harness-s5"));

  btn("协商与教学").click();
  await wait(() => panel().textContent.includes("仅 4 个只读工具"), "ecosystem tab loaded");
  checks.mcpListLoaded = true;

  btn("登记绑定诉求").click();
  await wait(() => panel().textContent.includes("dem_ui01") && !btn("评估 A/B 双向追溯矩阵 (1)").disabled, "demand created");
  btn("评估 A/B 双向追溯矩阵 (1)").click();
  await wait(() => panel().textContent.includes("方案 B 满足率：100%") && panel().textContent.includes("已响应"), "matrix evaluated");
  checks.negotiationMatrixOk = true;

  await wait(() => !btn("保存任务书模板").disabled, "tpl btn ready");
  btn("保存任务书模板").click();
  await wait(() => panel().textContent.includes("已保存教师课程任务书模板"), "template saved");
  await wait(() => !btn("生成学生署名审计包").disabled, "audit btn ready");
  btn("生成学生署名审计包").click();
  await wait(() => panel().textContent.includes("人工 50% / AI编辑 50%"), "student audit shown");
  checks.teacherAndAuditOk = true;

  await wait(() => !btn("安全自检：越权写库拦截").disabled, "mcp deny btn ready");
  btn("安全自检：越权写库拦截").click();
  await wait(() => panel().textContent.includes("PERMISSION_DENIED_READONLY_MCP"), "mcp write denied");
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
