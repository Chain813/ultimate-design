// Offline Electron UI regression for L4 Workstation:
// - Default `r0` makes 0 unsolicited `/harness-core` or `/harness-planning` fetches
// - `OrchestratorPane` loads pipelines/providers/ledger, runs paused checkpoint, resumes, displays timeline + cost ledger
// - `PlanningSolversPane` switches across all 4 statutory solver subtabs (日照与消防, 三区三线, 多地块肌理, 乡村与村庄),
//   inspects outgoing request bodies, and renders results/overlays/disclaimers cleanly
// - Shell integration (`FloatingSidebar` + `useStudioStore.requestOpenHarness`) opens Harness to requested section without breaking map
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const frontend = path.resolve(__dirname, "../../desktop/frontend");

if (!process.versions.electron) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-l4-ws-"));
  const electron = process.env.UD_TEST_ELECTRON || require(path.join(frontend, "../electron/node_modules/electron"));
  const env = { ...process.env, UD_L4_TEST: scratch, APPDATA: scratch, LOCALAPPDATA: scratch, HOME: scratch, USERPROFILE: scratch };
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
const scratch = process.env.UD_L4_TEST;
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
  const conflictLine = {
    type: "LineString",
    coordinates: [[104.0824, 30.6694], [104.0825, 30.6694]],
  };

  let orchRuns = [];
  let ruralPlans = [];

  function makeRun(status, stepIdx) {
    const isDone = status === "completed";
    return {
      project_id: "qa",
      run_id: "orch_l4_demo_001",
      trace_id: "tr_l4_demo_001",
      pipeline_id: "urban_renewal_full",
      title: "城市更新全流程编排",
      status,
      overall_verdict: isDone ? "ok" : "paused",
      provider_mode: "auto",
      step_index: stepIdx,
      total_steps: 3,
      pause_after_step: isDone ? null : 1,
      boundary_revision: "a".repeat(32),
      project_version: 5,
      evidence_revision: 1,
      current_evidence_revision: 1,
      stale: false,
      stale_reasons: [],
      artifact_refs: isDone ? { s4_massing: "s4_ok_1", s6_narrative: "nar_1" } : { s4_massing: "s4_ok_1" },
      error_code: null,
      error_message: null,
      created_at: "2026-12-21T00:00:00Z",
      updated_at: "2026-12-21T00:01:00Z",
      steps: [
        { step_index: 0, step_id: "st_01_s4", skill_id: "s4_massing", title: "S4 体块推敲", status: "ok", reason_code: "OK", artifact_ref: "s4_ok_1", duration_ms: 42 },
        { step_index: 1, step_id: "st_02_sf", skill_id: "sunlight_fire", title: "日照与消防", status: isDone ? "ok" : "pending", reason_code: isDone ? "OK" : null, artifact_ref: isDone ? "sf_1" : null, duration_ms: isDone ? 65 : null },
        { step_index: 2, step_id: "st_03_s6", skill_id: "s6_narrative", title: "S6 交付叙述", status: isDone ? "ok" : "pending", reason_code: isDone ? "OK" : null, artifact_ref: isDone ? "nar_1" : null, duration_ms: isDone ? 18 : null },
      ],
      trace_events: [
        { event_id: "evt_1", trace_id: "tr_l4_demo_001", run_id: "orch_l4_demo_001", step_id: "st_01_s4", event_type: "step_completed", duration_ms: 42 },
        ...(isDone ? [{ event_id: "evt_2", trace_id: "tr_l4_demo_001", run_id: "orch_l4_demo_001", step_id: null, event_type: "run_completed", duration_ms: 125 }] : []),
      ],
      operator_rev: "l4-orchestrator.v1",
    };
  }

  window.fetch = async (input, opts = {}) => {
    const p = new URL(String(input), "https://project.invalid").pathname;
    const method = (opts.method || "GET").toUpperCase();
    calls.push(method + " " + p);
    const parsedBody = opts.body && typeof opts.body === "string" ? (() => { try { return JSON.parse(opts.body); } catch { return null; } })() : null;
    if (parsedBody) payloads.push({ method, path: p, body: parsedBody });

    if (p.endsWith("/harness-r0/skills")) return Response.json({ configured_model_available: true, requires_remote_consent: true, configured_model_name: "deepseek-chat" });
    if (p.endsWith("/harness-r0/runs/saved")) return Response.json({ items: [] });

    // ── L4 Core Orchestrator & Gateway mocks ──
    if (p.endsWith("/harness-core/providers")) {
      return Response.json({
        project_id: "qa",
        course_template_id: null,
        course_policy_active: false,
        allowed_ai_modes: ["manual_only", "local_only", "deepseek_redacted"],
        auto_resolved_provider: "deepseek",
        auto_blocked_reason: null,
        providers: [
          { provider: "deepseek", label: "DeepSeek 直连", configured: true, model: "deepseek-chat", requires_outbound_consent: true, allowed_by_course_policy: true, local_only: false },
          { provider: "urbandraw_relay", label: "UrbanDraw 云端通道", configured: false, model: null, requires_outbound_consent: true, allowed_by_course_policy: true, local_only: false },
          { provider: "ollama_local", label: "本地 Ollama", configured: true, model: "qwen2.5:7b", requires_outbound_consent: false, allowed_by_course_policy: true, local_only: true },
        ],
      });
    }
    if (p.endsWith("/harness-core/pipelines")) {
      return Response.json({
        project_id: "qa",
        operator_rev: "l4-orchestrator.v1",
        pipelines: [
          {
            pipeline_id: "urban_renewal_full",
            title: "城市更新全流程编排",
            description: "串联诊断、体块、日照消防与交付",
            steps: ["s4_massing", "sunlight_fire", "s6_narrative"],
            step_details: [
              { skill_id: "s4_massing", title: "S4 体块推敲", installed: true },
              { skill_id: "sunlight_fire", title: "日照与消防", installed: true },
              { skill_id: "s6_narrative", title: "S6 交付叙述", installed: true },
            ],
          },
          {
            pipeline_id: "parcel_massing_compliance",
            title: "地块体块与规范校核",
            description: "地块法定规范专项核查",
            steps: ["s4_massing", "sunlight_fire", "three_lines"],
          },
          {
            pipeline_id: "rural_village_plan",
            title: "多规合一村庄规划",
            description: "村庄分类、宅基地与耕地占补平衡",
            steps: ["three_lines", "rural_village", "sp2_rules"],
          },
        ],
      });
    }
    if (p.endsWith("/harness-core/runs") && method === "GET") {
      return Response.json({ project_id: "qa", items: orchRuns });
    }
    if (p.endsWith("/harness-core/runs") && method === "POST") {
      const paused = parsedBody && parsedBody.pause_after_step != null;
      const rec = makeRun(paused ? "paused" : "completed", paused ? 1 : 3);
      orchRuns = [rec];
      return Response.json(rec);
    }
    if (p.includes("/harness-core/runs/") && p.endsWith("/resume") && method === "POST") {
      const rec = makeRun("completed", 3);
      orchRuns = [rec];
      return Response.json(rec);
    }
    if (p.includes("/harness-core/runs/") && method === "GET") {
      return Response.json(orchRuns[0] || makeRun("completed", 3));
    }
    if (p.endsWith("/harness-core/ledger")) {
      return Response.json({
        project_id: "qa",
        total_calls: 2,
        ok_calls: 2,
        error_calls: 0,
        total_tokens: 640,
        total_estimated_cost_cny: 0.0024,
        avg_latency_ms: 480,
        by_skill: {
          street_diagnosis: { calls: 1, total_tokens: 280, estimated_cost_cny: 0.001 },
          narrative_v5: { calls: 1, total_tokens: 360, estimated_cost_cny: 0.0014 },
        },
        recent_calls: [
          { call_id: "llm_qa_01", skill_id: "street_diagnosis", provider: "deepseek", model: "deepseek-chat", input_tokens: 200, output_tokens: 80, total_tokens: 280, estimated_cost_cny: 0.001, latency_ms: 450, status: "ok", created_at: "2026-12-21T00:00:00Z" },
          { call_id: "llm_qa_02", skill_id: "narrative_v5", provider: "deepseek", model: "deepseek-chat", input_tokens: 260, output_tokens: 100, total_tokens: 360, estimated_cost_cny: 0.0014, latency_ms: 510, status: "ok", created_at: "2026-12-21T00:01:00Z" },
        ],
        recent_events: [
          { event_id: "evt_1", trace_id: "tr_l4_demo_001", run_id: "orch_l4_demo_001", step_id: "st_01_s4", event_type: "step_completed", duration_ms: 42 },
        ],
      });
    }

    // ── L4 Planning Solvers & S4 Parcels mocks ──
    if (p.endsWith("/harness-s4/parcels")) {
      return Response.json({
        project_id: "qa",
        protected_lock_count: 0,
        parcels: [{
          parcel_ref: "plot_901", plot_id: "901", name: "更新核心试验地块", source: "plots", area_m2: 10000,
          defaults: { max_height_m: 24, min_setback_m: 6, max_far: 2.0, max_density_pct: 35 },
          geometry: parcelGeom,
        }],
      });
    }
    if (p.endsWith("/harness-planning/sunlight-fire")) {
      return Response.json({
        receipt_id: "rcpt_sf_01",
        operator_rev: "l4-sunlight-fire.v1",
        analysis_crs: "EPSG:32648",
        status: "blocked",
        reason_code: "FIRE_SEPARATION_VIOLATION",
        site_latitude_deg: 30.67,
        standard_day: parsedBody?.standard_day || "dahan",
        solar_declination_deg: -20.1,
        effective_window: "08:00-16:00",
        required_hours: 2.0,
        noon_solar_altitude_deg: 39.2,
        noon_shadow_factor: 1.23,
        sunlight: {
          status: "ok",
          passed_count: 1,
          blocked_count: 0,
          min_sunshine_hours: 3.5,
          buildings: [{ building_id: "b_north", name: "北侧住宅", height_m: 18, is_residential: true, sunshine_hours: 3.5, avg_sunshine_hours: 3.75, required_hours: 2.0, spacing_ratio: 1.45, dominant_blocker_id: "b_south", status: "ok" }],
          shadow_geojson: { type: "FeatureCollection", features: [{ type: "Feature", geometry: shadowPoly, properties: { layer: "sunlight_shadow", solar_time: "12:00" } }] },
        },
        fire_separation: {
          status: "blocked",
          checked_pairs: 1,
          violation_count: 1,
          violations: [{ building_a: "b_south", building_b: "b_north", height_a_m: 30, height_b_m: 18, actual_clearance_m: 7.5, required_clearance_m: 9.0, deficit_m: 1.5, rule_tier: "high_to_multi" }],
          conflict_geojson: { type: "FeatureCollection", features: [{ type: "Feature", geometry: conflictLine, properties: { layer: "fire_conflict" } }] },
        },
        fire_lane: { status: "ok", min_perimeter_clearance_m: 4.5, required_width_m: 4.0, turning_pad_required_m: 15, turning_pad_ok: true },
        overlay_geojson: {
          type: "FeatureCollection",
          features: [
            { type: "Feature", geometry: shadowPoly, properties: { layer: "sunlight_shadow", building_id: "b_south" } },
            { type: "Feature", geometry: conflictLine, properties: { layer: "fire_conflict", building_a: "b_south", building_b: "b_north" } },
          ],
        },
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
    }
    if (p.endsWith("/harness-planning/three-lines")) {
      return Response.json({
        receipt_id: "rcpt_tl_01",
        operator_rev: "l4-three-lines.v1",
        analysis_crs: "EPSG:32648",
        status: "insufficient_data",
        reason_code: "MISSING_STATUTORY_REDLINE_LAYERS",
        parcel_count: 1,
        checks: {
          permanent_farmland: { status: "insufficient_data", reason_code: "MISSING_PERMANENT_FARMLAND_LAYER", overlap_area_m2: null },
          ecological_redline: { status: "insufficient_data", reason_code: "MISSING_ECOLOGICAL_REDLINE_LAYER", overlap_area_m2: null },
          urban_development_boundary: { status: "insufficient_data", reason_code: "MISSING_URBAN_DEV_BOUNDARY_LAYER", outside_area_m2: null, exempt: false },
        },
        landuse_compatibility: { status: "ok", checked_parcels: 1, conflict_count: 0, warning_count: 0, conflicts: [] },
        overlay_geojson: { type: "FeatureCollection", features: [{ type: "Feature", geometry: parcelGeom, properties: { layer: "proposed_parcel", parcel_id: "plot_901" } }] },
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
    }
    if (p.endsWith("/harness-planning/district-fabric")) {
      return Response.json({
        receipt_id: "rcpt_df_01",
        operator_rev: "l4-district-fabric.v1",
        analysis_crs: "EPSG:32648",
        status: "ok",
        reason_code: "OK",
        sub_statuses: { fabric: "ok", street_wall: "ok", view_corridor: "insufficient_data", parking: "ok", public_facilities: "insufficient_data" },
        summary: { parcel_count: 1, total_site_area_m2: 10000, union_site_area_m2: 10000, total_gfa_m2: 20000, total_footprint_m2: 3200, weighted_far: 2.0, weighted_building_density_pct: 32.0 },
        parcels: [],
        street_wall: { status: "ok", continuity_ratio: 0.72, occupied_frontage_m: 72, total_frontage_m: 100, road_count: 1 },
        view_corridor: { status: "insufficient_data", intrusion_count: 0, max_intrusion_m: 0, intrusions: [] },
        transport: { spaces_required: 220, by_category: { residential: 220 }, proposed_parking_spaces: null, parking_deficit: null, peak_hour_person_trips: 180, peak_hour_pcu: 41.5 },
        public_facilities: { status: "insufficient_data", population: null, requirements: null, adequacy: null },
        overlay_geojson: { type: "FeatureCollection", features: [{ type: "Feature", geometry: parcelGeom, properties: { layer: "district_parcel", parcel_id: "plot_901" } }] },
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
    }
    if (p.endsWith("/harness-planning/rural-village/plans") && method === "GET") {
      return Response.json({ project_id: "qa", items: ruralPlans, disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。" });
    }
    if (p.endsWith("/harness-planning/rural-village") && method === "POST") {
      const vname = parsedBody?.village_name || "青山示范村";
      const vcat = parsedBody?.village_category || "jiju_tisheng";
      const savedItem = {
        plan_id: "rvp_qa_demo_01",
        village_name: vname,
        village_category: vcat,
        status: "ok",
        reason_code: "OK",
        analysis_crs: "EPSG:32648",
        tree_node_id: null,
        created_at: "2026-12-21T00:02:00Z",
      };
      ruralPlans = [savedItem];
      return Response.json({
        ...savedItem,
        operator_rev: "l4-rural-village.v1",
        village_category_label: "集聚提升类",
        category_policy: {},
        boundary_check: { status: "insufficient_data" },
        homestead_check: { status: "ok", homestead_count: 1, new_homestead_count: 0, homestead_cap_m2: 160, max_floors: 3, max_height_m: 12, max_homestead_footprint_m2: 140, duplicate_households: [], violations: [] },
        farmland_balance: { status: "ok", occupied_farmland_m2: 200, supplemented_farmland_m2: 260, net_balance_m2: 60, occupied_permanent_farmland_m2: 0, violations: [] },
        collective_commercial: { status: "insufficient_data", area_m2: null, village_construction_area_m2: null, ratio_pct: null, max_ratio_pct: 15 },
        facilities_checklist: { status: "ok", completed_count: 4, total_count: 5, missing_items: ["cultural_center"], items: [] },
        violations: [],
        overlay_geojson: { type: "FeatureCollection", features: [] },
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
    }

    return p.endsWith(".pbf") ? new Response(new Uint8Array()) : Response.json({});
  };

  useStudioStore.setState({
    activeProjectId: "qa",
    activeStudio: "diagnosis",
    activeInspectorTab: "targeting",
    inspectorOpen: true,
    sidebarCollapsed: false,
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

  function HarnessShellTestHarness() {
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

  createRoot(document.getElementById("root")).render(React.createElement(HarnessShellTestHarness));
}

async function inspect() {
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const wait = async (fn, why) => {
    for (let i = 0; i < 140; i++) {
      const v = fn();
      if (v) return v;
      await delay(40);
    }
    throw Error(why + " | text=" + document.body.innerText.slice(0, 380));
  };
  const btn = (t) => [...document.querySelectorAll("button")].find((el) => el.textContent.trim().replace(/\s+/g, " ") === t);
  const byAria = (a) => document.querySelector('[aria-label="' + a + '"]');
  const byTestId = (id) => document.querySelector('[data-testid="' + id + '"]');
  const panel = () => document.querySelector("#ud-harness");
  const setVal = (el, val) => {
    const proto = el.tagName === "SELECT" ? HTMLSelectElement.prototype : el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, val);
    el.dispatchEvent(new Event(el.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  };
  const checks = {};

  // 1. Default r0 open via map HUD makes 0 unsolicited /harness-core or /harness-planning fetches
  await wait(() => btn("方案推演") && !btn("方案推演").disabled, "map ready");
  btn("方案推演").click();
  await wait(() => panel(), "open panel on default r0");
  await delay(120);
  checks.noUnsolicitedL4OnDefaultR0 = !window.qa.calls.some(
    (c) => c.includes("/harness-core") || c.includes("/harness-planning"),
  );

  // Close panel so we can test shell launch integration from FloatingSidebar!
  const closeBtn = byAria("关闭推演");
  if (closeBtn) closeBtn.click();
  await wait(() => !panel(), "panel closed");

  // 2. Shell integration: FloatingSidebar "规划工作站" opens Harness directly to OrchestratorPane & collapses inspector
  window.qa.store.setState({ inspectorOpen: true });
  const sidebarWsBtn = await wait(() => byTestId("sidebar-harness-workstation"), "sidebar workstation button");
  sidebarWsBtn.click();
  await wait(() => panel() && byTestId("orchestrator-pane"), "sidebar opened orchestrator pane");
  checks.shellSidebarOpensOrchestrator = true;
  checks.shellAutoCollapsesInspector = window.qa.store.getState().inspectorOpen === false;
  checks.orchestratorHeaderCorrect = (panel().querySelector("h2")?.textContent || "").includes("编排");

  // 3. OrchestratorPane loads providers/pipelines/ledger, runs paused checkpoint, resumes, and shows timeline + cost ledger
  await wait(
    () => window.qa.calls.some((c) => c.includes("/harness-core/providers"))
      && window.qa.calls.some((c) => c.includes("/harness-core/pipelines"))
      && window.qa.calls.some((c) => c.includes("/harness-core/ledger")),
    "core metadata loaded",
  );
  checks.coreMetadataLoaded = true;

  const pauseRunBtn = await wait(() => byAria("首步检查点运行"), "pause run button");
  pauseRunBtn.click();
  await wait(
    () => panel().textContent.includes("已暂停（检查点）")
      && Boolean(byAria("从检查点继续执行"))
      && !byAria("从检查点继续执行").disabled,
    "paused checkpoint shown & resume button enabled",
  );
  const startReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-core/runs") && x.method === "POST");
  checks.orchestratorPausePayloadValid = Boolean(startReq && startReq.body.project_id === "qa" && startReq.body.pause_after_step === 1);

  byAria("从检查点继续执行").click();
  await wait(
    () => panel().textContent.includes("已从检查点恢复运行")
      && Boolean(byTestId("orchestrator-step-timeline"))
      && byTestId("orchestrator-step-timeline").querySelectorAll("li").length === 3
      && window.qa.payloads.some((x) => x.path.includes("/harness-core/runs/") && x.path.endsWith("/resume")),
    "resumed run completed with 3 timeline steps",
  );
  const resumeReq = window.qa.payloads.find((x) => x.path.includes("/harness-core/runs/") && x.path.endsWith("/resume"));
  checks.orchestratorResumedWithTimeline = Boolean(
    resumeReq && resumeReq.body.project_id === "qa" && panel().textContent.includes("已从检查点恢复运行"),
  );

  // Switch to Token & Cost Ledger sub-view
  btn("Token 与费用台账").click();
  await wait(
    () => byTestId("orchestrator-ledger-view")
      && byTestId("orchestrator-ledger-entries")
      && panel().textContent.includes("¥0.0024")
      && panel().textContent.includes("640"),
    "cost ledger rendered",
  );
  checks.orchestratorLedgerRendered = true;

  // 4. Shell store launch (`useStudioStore.requestOpenHarness("solvers", "sunlight_fire")`) switches seamlessly
  window.qa.store.getState().requestOpenHarness("solvers", "sunlight_fire");
  await wait(() => byTestId("planning-solvers-pane") && byTestId("solver-panel-sunlight-fire"), "store opened solvers pane");
  checks.storeRequestOpenHarnessSolvers = (panel().querySelector("h2")?.textContent || "").includes("求解");

  // 4a. Subtab 1: 日照与消防
  const daySel = byAria("日照节气标准");
  if (daySel) setVal(daySel, "dongzhi");
  await delay(40);
  byAria("运行日照与消防校核").click();
  await wait(
    () => byTestId("sunlight-fire-result")
      && panel().textContent.includes("GB 50016 消防间距冲突")
      && panel().textContent.includes("程序校核提示"),
    "sunlight-fire result rendered",
  );
  const sfReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-planning/sunlight-fire"));
  checks.solverSunlightFireOk = Boolean(sfReq && sfReq.body.project_id === "qa" && sfReq.body.standard_day === "dongzhi");

  // 4b. Subtab 2: 三区三线
  btn("三区三线").click();
  await wait(() => byTestId("solver-panel-three-lines"), "three-lines subtab");
  byAria("运行三区三线与用地合规校验").click();
  await wait(
    () => byTestId("three-lines-result")
      && panel().textContent.includes("数据不足")
      && panel().textContent.includes("程序校核提示"),
    "three-lines result rendered",
  );
  const tlReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-planning/three-lines"));
  checks.solverThreeLinesOk = Boolean(tlReq && tlReq.body.project_id === "qa" && tlReq.body.project_type === "urban_construction");

  // 4c. Subtab 3: 多地块肌理
  btn("多地块肌理").click();
  await wait(() => byTestId("solver-panel-district-fabric"), "district-fabric subtab");
  byAria("运行多地块肌理与容量评估").click();
  await wait(
    () => byTestId("district-fabric-result")
      && panel().textContent.includes("72%")
      && panel().textContent.includes("数据不足"),
    "district-fabric result rendered",
  );
  const dfReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-planning/district-fabric"));
  checks.solverDistrictFabricOk = Boolean(dfReq && dfReq.body.project_id === "qa" && dfReq.body.population === null);

  // 4d. Subtab 4: 乡村与村庄
  btn("乡村与村庄").click();
  await wait(() => byTestId("solver-panel-rural-village"), "rural-village subtab");
  setVal(byAria("村庄名称"), "青山示范村");
  setVal(byAria("占用耕地面积"), "200");
  setVal(byAria("补充耕地面积"), "260");
  await delay(40);
  byAria("评估并保存村庄规划").click();
  await wait(
    () => byTestId("rural-village-result")
      && byTestId("rural-saved-plans")
      && panel().textContent.includes("青山示范村")
      && panel().textContent.includes("程序校核提示"),
    "rural-village result & saved list rendered",
  );
  const rvReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-planning/rural-village"));
  checks.solverRuralVillageOk = Boolean(
    rvReq && rvReq.body.project_id === "qa" && rvReq.body.village_name === "青山示范村" && rvReq.body.occupied_farmland_m2 === 200 && rvReq.body.supplemented_farmland_m2 === 260,
  );

  // Map canvas stayed mounted & intact throughout all shell + L4 transitions
  checks.mapCanvasIntact = Boolean(document.querySelector(".maplibregl-canvas"));

  return checks;
}

async function main() {
  const { build } = await import(pathToFileURL(path.join(frontend, "node_modules/vite/dist/node/index.js")));
  const entry = path.join(frontend, "harness-l4-entry.tsx").replaceAll("\\", "/");
  const code =
    'import React from "react";import {createRoot} from "react-dom/client";' +
    'import {SpatialMap3D} from "./src/components/SpatialMap3D";' +
    'import {FloatingSidebar} from "./src/components/shell/FloatingSidebar";' +
    'import {useStudioStore} from "./src/store/useStudioStore";' +
    "(" + fixture.toString() + ")()";
  const { output } = await build({
    root: frontend, configFile: false, envFile: false, publicDir: false, logLevel: "error",
    cacheDir: path.join(scratch, "vite"),
    plugins: [{ name: "test-l4", resolveId: (id) => (id === entry ? entry : null), load: (id) => (id === entry ? code : null) }],
    build: { write: false, minify: false, rollupOptions: { input: entry, output: { inlineDynamicImports: true } } },
  });
  const ses = session.fromPartition("l4-offline");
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
  console.log("l4_workstation:", JSON.stringify(result));
  assert.deepEqual(requests, []);
  assert.deepEqual(Object.keys(result).filter((k) => !result[k]), []);
  win.destroy();
}

app.on("window-all-closed", () => {});
setTimeout(() => app.exit(1), 105000);
app.whenReady().then(main).then(() => app.exit(0)).catch((e) => { console.error(e); app.exit(1); });
