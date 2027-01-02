// Offline Electron UI regression for L5-A Autonomous Agent Workstation:
// - Default `r0` tab makes 0 unsolicited `/api/v1/harness-core/agent/*` fetches
// - `OrchestratorPane` defaults to `runs` (0 `/agent` fetches) -> clicking `orchestrator-agent-view`
//   loads the 7-pack / 37-tool catalog, verifies `gemini-helium` default & ZERO Ollama option
// - Submitting a goal creates a session, streams SSE (`turn_start` -> `assistant_delta` -> `tool_call`
//   -> `tool_result` -> `overlay_update` -> `approval_required`), renders inline approval card,
//   clicks `批准执行` -> sends `POST /approve` (`decision: "approve"`), renders completed receipt,
//   updated Token/CNY meter, and map overlay update
// - `CopilotPane` segmented toggle (`copilot-mode-agent`) renders compact AgentSessionPane cleanly
//   and switches back to `法规问答` (`copilot-mode-rag`) without breaking RAG chat UI
// - Zero external network requests; `.maplibregl-canvas` stays mounted & intact throughout
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const frontend = path.resolve(__dirname, "../../desktop/frontend");

if (!process.versions.electron) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-l5a-agent-"));
  const electron = process.env.UD_TEST_ELECTRON || require(path.join(frontend, "../electron/node_modules/electron"));
  const env = { ...process.env, UD_L5A_TEST: scratch, APPDATA: scratch, LOCALAPPDATA: scratch, HOME: scratch, USERPROFILE: scratch };
  delete env.ELECTRON_RUN_AS_NODE;
  const result = require("node:child_process").spawnSync(
    electron,
    [
      ...(process.platform === "linux" && process.env.CI ? ["--no-sandbox"] : []),
      "--disable-background-networking",
      "--user-data-dir=" + scratch,
      __filename,
    ],
    { env, windowsHide: true, stdio: "inherit", timeout: 115000 },
  );
  if (result.error) throw result.error;
  process.exitCode = result.status ?? 1;
  return;
}

const { app, BrowserWindow, session } = require("electron");
const scratch = process.env.UD_L5A_TEST;
app.setPath("userData", scratch);
app.commandLine.appendSwitch("use-angle", "swiftshader");

function fixture() {
  Object.defineProperty(navigator, "onLine", { value: false });
  const calls = [];
  const payloads = [];
  window.qa = { calls, payloads, store: useStudioStore };

  const parcelGeom = {
    type: "Polygon",
    coordinates: [[[104.082, 30.669], [104.083, 30.669], [104.083, 30.67], [104.082, 30.67], [104.082, 30.669]]],
  };
  const shadowPoly = {
    type: "Polygon",
    coordinates: [[[104.0822, 30.6692], [104.0828, 30.6692], [104.0828, 30.6697], [104.0822, 30.6697], [104.0822, 30.6692]]],
  };

  // Build exact 7-pack / 37-tool catalog metadata matching spec §3
  const packSpecs = [
    ["pack_meta", "工具发现", ["general", "urban_renewal", "parcel_massing", "rural_village"], ["load_tool_pack", "search_tools"]],
    ["pack_perception", "场地感知", ["general", "urban_renewal", "rural_village"], [
      "get_authorized_project_meta", "query_site_features", "inspect_site_data_quality",
      "analyze_terrain_slope", "inspect_building_extraction_status", "search_project_materials_summary",
    ]],
    ["pack_diagnosis", "定量诊断", ["general", "urban_renewal"], [
      "get_diagnosis_summary", "run_s2_quantitative_diagnosis", "compute_spatial_syntax_metrics",
      "analyze_15min_life_circle", "measure_urban_morphology", "inspect_streetview_gvi",
    ]],
    ["pack_editing_massing", "体块推敲", ["parcel_massing"], [
      "run_spatial_op_preview", "evaluate_s4_massing", "optimize_s4_massing_params",
      "save_s4_massing_study", "get_adopted_proposals", "fork_or_rollback_proposal",
    ]],
    ["pack_statutory", "法定校核", ["parcel_massing", "rural_village"], [
      "check_sunlight_and_fire", "check_three_lines_compliance", "check_district_fabric",
      "evaluate_rural_village_plan", "check_planning_rules_and_rag", "estimate_solar_microclimate",
      "estimate_sponge_city_runoff",
    ]],
    ["pack_strategy_collab", "策略协商", [], [
      "inspect_strategy_and_sandbox", "estimate_renewal_balance",
      "evaluate_stakeholder_negotiation", "get_course_template_policy",
    ]],
    ["pack_visual_delivery", "可视化交付", [], [
      "render_white_model_view", "verify_camera_consistency", "compose_thematic_board",
      "verify_and_draft_narrative", "export_cgcs2000_vector", "stage11_phasing_sync",
    ]],
  ];
  const allTools = [];
  const allPacks = packSpecs.map(([pack_id, title, default_loaded_for_modes, names]) => {
    const tools = names.map((name) => {
      const risk_level =
        name === "stage11_phasing_sync" ? "external_write"
          : (name === "save_s4_massing_study" || name === "fork_or_rollback_proposal"
            || name === "compose_thematic_board" || name === "export_cgcs2000_vector")
            ? "proposal_write" : "read_only";
      const entry = {
        name,
        pack_id,
        title: name,
        description: `Tool ${name}`,
        risk_level,
        requires_approval_in_balanced: risk_level !== "read_only",
        optional_deps: name === "measure_urban_morphology" ? ["momepy"]
          : name === "estimate_solar_microclimate" ? ["ladybug_core"]
            : name === "estimate_sponge_city_runoff" ? ["pyswmm"] : [],
      };
      allTools.push(entry);
      return entry;
    });
    return { pack_id, title, default_loaded_for_modes, tool_count: tools.length, tools };
  });

  function sseResponse(events) {
    const encoder = new TextEncoder();
    const chunks = events.map(
      (ev) => `event: ${ev.event}\ndata: ${JSON.stringify(ev.data)}\n\n`,
    );
    const body = new ReadableStream({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
        controller.close();
      },
    });
    return new Response(body, {
      status: 200,
      headers: { "Content-Type": "text/event-stream; charset=utf-8" },
    });
  }

  const SESSION_ID = "ag_qa_demo_001";
  const APPROVAL_ID = "appr_qa_001";
  let sessionsList = [];

  const overlayFc = {
    type: "FeatureCollection",
    features: [
      {
        type: "Feature",
        id: "ov_shadow_01",
        geometry: shadowPoly,
        properties: { layer: "sunlight_shadow", building_id: "b_south" },
      },
      {
        type: "Feature",
        id: "ov_parcel_01",
        geometry: parcelGeom,
        properties: { layer: "proposed_parcel", parcel_id: "plot_901" },
      },
    ],
  };

  function makeCompletedDetail() {
    return {
      session_id: SESSION_ID,
      project_id: "qa",
      title: "核心地块体块优化与日照复核",
      mode: "parcel_massing",
      permission_preset: "balanced",
      provider_mode: "gemini_direct",
      model: "gemini-helium",
      status: "completed",
      loaded_packs: ["pack_meta", "pack_editing_massing", "pack_statutory"],
      turn_count: 3,
      total_tokens: 1840,
      total_cost_cny: 0.0082,
      max_turns: 50,
      soft_budget_cny: null,
      max_budget_cny: null,
      boundary_revision: "a".repeat(32),
      project_version: 5,
      evidence_revision: 1,
      stale: false,
      messages: [
        { msg_id: "m1", seq: 1, role: "user", content: "校核 plot_901 日照消防并保存合规体块方案" },
        { msg_id: "m2", seq: 2, role: "assistant", content: "已完成优化并保存体块研究（回执 rcpt_save_01），容积率 1.92，日照与消防校核均为 ok。" },
      ],
      tool_calls: [
        {
          call_id: "tc_sf_01",
          turn_index: 1,
          tool_name: "check_sunlight_and_fire",
          pack_id: "pack_statutory",
          risk_level: "read_only",
          status: "ok",
          guard_decision: "approve",
          reason_code: "OK",
          receipt_id: "rcpt_sf_01",
          duration_ms: 48,
          result_summary: { status: "ok", min_sunshine_hours: 2.6 },
          overlay_geojson: overlayFc,
        },
        {
          call_id: "tc_save_01",
          turn_index: 2,
          tool_name: "save_s4_massing_study",
          pack_id: "pack_editing_massing",
          risk_level: "proposal_write",
          status: "ok",
          guard_decision: "approve",
          reason_code: "OK",
          receipt_id: "rcpt_save_01",
          duration_ms: 35,
          result_summary: { status: "ok", study_id: "s4_study_01", far: 1.92 },
        },
      ],
      pending_approvals: [],
    };
  }

  window.fetch = async (input, opts = {}) => {
    const p = new URL(String(input), "https://project.invalid").pathname;
    const method = (opts.method || "GET").toUpperCase();
    calls.push(method + " " + p);
    const parsedBody = opts.body && typeof opts.body === "string"
      ? (() => { try { return JSON.parse(opts.body); } catch { return null; } })()
      : null;
    if (parsedBody) payloads.push({ method, path: p, body: parsedBody });

    // Minimal L0 / L4 mocks so HarnessPanel & OrchestratorPane mount cleanly
    if (p.endsWith("/harness-r0/skills")) return Response.json({ configured_model_available: true, requires_remote_consent: true, configured_model_name: "gemini-helium" });
    if (p.endsWith("/harness-r0/runs/saved")) return Response.json({ items: [] });
    if (p.endsWith("/harness-core/providers")) {
      return Response.json({
        project_id: "qa",
        course_policy_active: false,
        allowed_ai_modes: ["manual_only", "local_only", "deepseek_redacted"],
        auto_resolved_provider: "gemini_direct",
        auto_blocked_reason: null,
        providers: [
          { provider: "gemini_direct", label: "Gemini 直连", configured: true, model: "gemini-helium", requires_outbound_consent: true, allowed_by_course_policy: true, local_only: false },
          { provider: "deepseek", label: "DeepSeek 直连", configured: true, model: "deepseek-chat", requires_outbound_consent: true, allowed_by_course_policy: true, local_only: false },
        ],
      });
    }
    if (p.endsWith("/harness-core/pipelines")) return Response.json({ project_id: "qa", pipelines: [] });
    if (p.endsWith("/harness-core/runs")) return Response.json({ project_id: "qa", items: [] });
    if (p.endsWith("/harness-core/ledger")) {
      return Response.json({
        project_id: "qa", total_calls: 0, ok_calls: 0, error_calls: 0,
        total_tokens: 0, total_estimated_cost_cny: 0, avg_latency_ms: 0,
        by_skill: {}, recent_calls: [], recent_events: [],
      });
    }
    if (p.endsWith("/copilot/history")) {
      return Response.json({
        active_project_id: "qa",
        history: [{ id: "h1", role: "assistant", content: "当前为法规问答模式，支持规范条款检索。", timestamp: "09:00", stage_label: "法规问答" }],
      });
    }

    // ── L5-A Autonomous Agent API mocks ──
    if (p.endsWith("/harness-core/agent/tools/catalog")) {
      return Response.json({
        project_id: "qa",
        catalog_rev: "l5a-catalog.v1",
        total_tools: allTools.length,
        packs: allPacks,
        tools: allTools,
        optional_enhancers: {
          momepy: { available: true, version: "1.0.0" },
          ladybug_core: { available: true, version: "0.45.8" },
          pyswmm: { available: true, version: "2.2.0" },
          osmnx: { available: false, version: null },
          transbigdata: { available: false, version: null },
        },
        catalog_check: { ok: true, issues: [] },
      });
    }
    if (p.endsWith("/harness-core/agent/sessions") && method === "GET") {
      return Response.json({ project_id: "qa", items: sessionsList });
    }
    if (p.endsWith("/harness-core/agent/sessions") && method === "POST") {
      const created = {
        session_id: SESSION_ID,
        project_id: "qa",
        title: parsedBody?.title || "自主规划任务",
        mode: parsedBody?.mode || "parcel_massing",
        permission_preset: parsedBody?.permission_preset || "balanced",
        provider_mode: parsedBody?.provider_mode || "auto",
        model: parsedBody?.model || "gemini-helium",
        status: "idle",
        loaded_packs: ["pack_meta", "pack_editing_massing", "pack_statutory"],
        turn_count: 0,
        total_tokens: 0,
        total_cost_cny: 0,
        max_turns: parsedBody?.max_turns ?? 50,
        soft_budget_cny: parsedBody?.soft_budget_cny ?? null,
        max_budget_cny: parsedBody?.max_budget_cny ?? null,
        messages: [],
        tool_calls: [],
        pending_approvals: [],
      };
      sessionsList = [created];
      return Response.json(created);
    }
    if (p.endsWith(`/harness-core/agent/sessions/${SESSION_ID}/turn/stream`) && method === "POST") {
      return sseResponse([
        {
          event: "turn_start",
          data: {
            turn_index: 1,
            loaded_packs: ["pack_meta", "pack_editing_massing", "pack_statutory"],
          },
        },
        {
          event: "assistant_delta",
          data: { delta: "正在调用日照与消防校核工具评估 plot_901..." },
        },
        {
          event: "tool_call",
          data: {
            call_id: "tc_sf_01",
            turn_index: 1,
            tool_name: "check_sunlight_and_fire",
            pack_id: "pack_statutory",
            risk_level: "read_only",
            arguments: { parcel_ref: "plot_901", standard_day: "dahan" },
            status: "running",
          },
        },
        {
          event: "tool_result",
          data: {
            call_id: "tc_sf_01",
            tool_name: "check_sunlight_and_fire",
            pack_id: "pack_statutory",
            risk_level: "read_only",
            status: "ok",
            guard_decision: "approve",
            reason_code: "OK",
            receipt_id: "rcpt_sf_01",
            duration_ms: 48,
            result_summary: { status: "ok", min_sunshine_hours: 2.6 },
            overlay_summary: { feature_count: 2, layers: ["sunlight_shadow", "proposed_parcel"] },
          },
        },
        {
          event: "overlay_update",
          data: { overlay_geojson: overlayFc },
        },
        {
          event: "approval_required",
          data: {
            approval_id: APPROVAL_ID,
            call_id: "tc_save_01",
            tool_name: "save_s4_massing_study",
            pack_id: "pack_editing_massing",
            risk_level: "proposal_write",
            arguments: { parcel_ref: "plot_901", title: "plot_901 合规体块方案" },
            preview_summary: "将保存优化后的 S4 体块研究至独立提案库 harness-proposals.duckdb（不修改现状库）",
            estimated_cost_cny: 0.0,
          },
        },
        {
          event: "turn_complete",
          data: {
            status: "waiting_approval",
            turn_count: 2,
            total_tokens: 1120,
            total_cost_cny: 0.0051,
          },
        },
      ]);
    }
    if (p.endsWith(`/harness-core/agent/sessions/${SESSION_ID}/approve`) && method === "POST") {
      const done = makeCompletedDetail();
      sessionsList = [done];
      return Response.json(done);
    }
    if (p.endsWith(`/harness-core/agent/sessions/${SESSION_ID}`) && method === "GET") {
      return Response.json(sessionsList[0] || makeCompletedDetail());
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

  function AgentWorkstationTestHarness() {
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
      React.createElement(CopilotPane, { key: "qa-copilot" }),
    );
  }

  createRoot(document.getElementById("root")).render(React.createElement(AgentWorkstationTestHarness));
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

  // 1. Default r0 tab makes ZERO unsolicited /api/v1/harness-core/agent/* fetches
  await wait(() => btn("方案推演") && !btn("方案推演").disabled, "map ready");
  btn("方案推演").click();
  await wait(() => panel(), "open panel on default r0");
  await delay(120);
  checks.noUnsolicitedAgentOnDefaultR0 = !window.qa.calls.some((c) => c.includes("/harness-core/agent"));

  // 2. Open OrchestratorPane -> default `runs` sub-view still makes ZERO /agent fetches
  const closeBtn = document.querySelector('[aria-label="关闭推演"]');
  if (closeBtn) closeBtn.click();
  await wait(() => !panel(), "panel closed");
  const sidebarWsBtn = await wait(() => byTestId("sidebar-harness-workstation"), "sidebar workstation btn");
  sidebarWsBtn.click();
  await wait(() => panel() && byTestId("orchestrator-pane"), "orchestrator pane opened");
  await delay(100);
  checks.noUnsolicitedAgentOnRunsTab = !window.qa.calls.some((c) => c.includes("/harness-core/agent"));

  // 3. Click `orchestrator-agent-view` (自主规划 Agent) -> loads 37-tool catalog, zero Ollama option
  const agentViewTab = await wait(() => byTestId("orchestrator-agent-view"), "orchestrator agent view tab");
  agentViewTab.click();
  await wait(
    () => byTestId("orchestrator-agent-panel")
      && byTestId("agent-tool-catalog-summary")
      && byTestId("agent-tool-catalog-summary").textContent.includes("37"),
    "37-tool catalog loaded",
  );
  const provSelect = byTestId("agent-provider-select");
  const provValues = [...provSelect.querySelectorAll("option")].map((o) => o.value);
  const provLabels = [...provSelect.querySelectorAll("option")].map((o) => o.textContent || "").join(" ");
  checks.catalog37ToolsLoaded = byTestId("agent-tool-catalog-summary").textContent.includes("37");
  checks.zeroOllamaProviderOption =
    provValues.length === 5
    && !provValues.includes("ollama_local")
    && !/ollama/i.test(provLabels)
    && !/ollama/i.test(byTestId("agent-session-pane").textContent || "");
  checks.defaultModelGeminiHelium = byTestId("agent-model-select")?.value === "gemini-helium";
  checks.enhancerBadgesPresent =
    Boolean(byTestId("agent-enhancer-momepy"))
    && Boolean(byTestId("agent-enhancer-ladybug_core"))
    && Boolean(byTestId("agent-enhancer-pyswmm"));

  // 4. Submit a planning goal -> streams SSE tool_call + tool_result + overlay_update + approval_required
  const goalInput = byTestId("agent-goal-input");
  setVal(goalInput, "校核 plot_901 日照消防并保存合规体块方案");
  await delay(30);
  byTestId("agent-send-btn").click();
  await wait(
    () => byTestId("agent-approval-card")
      && byTestId("agent-tool-call-tc_sf_01")
      && byTestId("agent-approve-btn"),
    "streamed tool_call and inline approval_required card",
  );
  const createReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-core/agent/sessions") && x.method === "POST");
  checks.sessionCreatedWithHelium = Boolean(
    createReq && createReq.body.project_id === "qa" && createReq.body.model === "gemini-helium",
  );
  checks.streamedToolCallAndApprovalCard = Boolean(
    byTestId("agent-tool-call-tc_sf_01") && byTestId("agent-approval-card"),
  );

  // 5. Click `批准执行` -> sends POST /approve (decision: "approve") -> renders completed tool_result, meter & synthesis
  byTestId("agent-approve-btn").click();
  await wait(
    () => byTestId("agent-tool-call-tc_save_01")
      && byTestId("agent-cost-meter")
      && byTestId("agent-cost-meter").textContent.includes("0.0082")
      && (byTestId("agent-timeline")?.textContent || "").includes("rcpt_save_01"),
    "approval resolved with completed receipt & updated cost meter",
  );
  const approveReq = window.qa.payloads.find(
    (x) => x.path.includes("/harness-core/agent/sessions/") && x.path.endsWith("/approve") && x.method === "POST",
  );
  checks.approvePayloadSent = Boolean(
    approveReq
    && approveReq.body.project_id === "qa"
    && approveReq.body.approval_id === "appr_qa_001"
    && approveReq.body.decision === "approve"
    && approveReq.body.resume === true,
  );
  const meterText = byTestId("agent-cost-meter").textContent || "";
  checks.costMeterUpdated = meterText.includes("0.0082") && (meterText.includes("1,840") || meterText.includes("1840"));

  // 6. Verify CopilotPane defaults to unified Agent mode and switches cleanly to RAG ("法规问答模式") and back
  window.qa.store.setState({ copilotOpen: true });
  await wait(() => byTestId("copilot-drawer") && byTestId("copilot-mode-agent") && byTestId("copilot-mode-rag"), "copilot drawer opened in default Agent mode");
  await delay(80);
  const initialAgentPanel = byTestId("copilot-agent-panel");
  checks.copilotDefaultAgentModeOk = Boolean(
    byTestId("copilot-mode-agent").getAttribute("aria-pressed") === "true"
    && initialAgentPanel
    && initialAgentPanel.getAttribute("aria-hidden") !== "true"
    && !initialAgentPanel.classList.contains("hidden")
    && initialAgentPanel.querySelector('[data-testid="agent-session-pane"][data-compact="true"]'),
  );

  byTestId("copilot-mode-rag").click();
  await wait(
    () => {
      const agentPanel = byTestId("copilot-agent-panel");
      const hidden = !agentPanel || agentPanel.getAttribute("aria-hidden") === "true" || agentPanel.classList.contains("hidden");
      return hidden && (byTestId("copilot-drawer").textContent || "").includes("法规问答模式");
    },
    "copilot switched into RAG mode cleanly",
  );
  checks.copilotRagModeIntact =
    byTestId("copilot-mode-rag").getAttribute("aria-pressed") === "true"
    && (byTestId("copilot-drawer").textContent || "").includes("法规问答模式");

  byTestId("copilot-mode-agent").click();
  await wait(
    () => byTestId("copilot-agent-panel")
      && byTestId("copilot-agent-panel").getAttribute("aria-hidden") !== "true"
      && !byTestId("copilot-agent-panel").classList.contains("hidden")
      && byTestId("copilot-agent-panel").querySelector('[data-testid="agent-session-pane"][data-compact="true"]'),
    "copilot compact agent mode mounted",
  );
  checks.copilotCompactAgentMounted = true;

  byTestId("copilot-mode-rag").click();
  await wait(
    () => {
      const agentPanel = byTestId("copilot-agent-panel");
      const hidden = !agentPanel || agentPanel.getAttribute("aria-hidden") === "true" || agentPanel.classList.contains("hidden");
      return hidden && (byTestId("copilot-drawer").textContent || "").includes("法规问答模式");
    },
    "copilot switched back to RAG cleanly",
  );
  checks.copilotSwitchBackToRagOk = true;

  // 7. Map canvas stayed mounted & intact throughout all L5-A transitions
  checks.mapCanvasIntact = Boolean(document.querySelector(".maplibregl-canvas"));

  return checks;
}

async function main() {
  const { build } = await import(pathToFileURL(path.join(frontend, "node_modules/vite/dist/node/index.js")));
  const entry = path.join(frontend, "harness-l5a-entry.tsx").replaceAll("\\", "/");
  const code =
    'import React from "react";import {createRoot} from "react-dom/client";' +
    'import {SpatialMap3D} from "./src/components/SpatialMap3D";' +
    'import {FloatingSidebar} from "./src/components/shell/FloatingSidebar";' +
    'import {CopilotPane} from "./src/components/shell/CopilotPane";' +
    'import {useStudioStore} from "./src/store/useStudioStore";' +
    "(" + fixture.toString() + ")()";
  const { output } = await build({
    root: frontend, configFile: false, envFile: false, publicDir: false, logLevel: "error",
    cacheDir: path.join(scratch, "vite"),
    plugins: [{ name: "test-l5a", resolveId: (id) => (id === entry ? entry : null), load: (id) => (id === entry ? code : null) }],
    build: { write: false, minify: false, rollupOptions: { input: entry, output: { inlineDynamicImports: true } } },
  });
  const ses = session.fromPartition("l5a-offline");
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
  console.log("l5a_agent_workstation:", JSON.stringify(result));
  assert.deepEqual(requests, []);
  assert.deepEqual(Object.keys(result).filter((k) => !result[k]), []);
  win.destroy();
}

app.on("window-all-closed", () => {});
setTimeout(() => app.exit(1), 105000);
app.whenReady().then(main).then(() => app.exit(0)).catch((e) => { console.error(e); app.exit(1); });
