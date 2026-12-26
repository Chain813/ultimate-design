// Offline Electron UI regression for L6-B District Capacity Transfer, Semantic Road/Parcel Subdivision,
// Human-Audited Ownership Registry, Urban Renewal Pro Forma & Rural Consolidation / Hazard Avoidance:
// 1. Default `r0` and before opening 6th tab make 0 unsolicited calls to `/harness-district/*`
//    or `/harness-planning/rural-consolidation`.
// 2. 6th WAI-ARIA tab (`片区统筹与更新算账`, `role="tablist"` / `role="tab"` / `role="tabpanel"`):
//    lazy-loads `GET /api/v1/harness-district/ownership` once, runs capacity transfer omitting blank
//    `population_per_100m2_res` (C3 honesty), and renders before_far -> after_far table + traffic/facility badges.
// 3. Semantic road/parcel subdivision: dispatches `POST /api/v1/harness-district/network-subdivision` with
//    semantic `op` & numeric params (no hand-written geometry edits) and renders before/after connectivity & conservation error.
// 4. Human-audited ownership registry save: dispatches `POST /api/v1/harness-district/ownership` and renders
//    fragmentation index + `CRITICAL_HOLDOUT_RISK` badge.
// 5. Urban renewal financial pro forma: verifies empty-price C3 honesty run (`insufficient_data` + omitted prices)
//    and filled-price run returning `status="blocked"` (`FINANCIAL_DEFICIT_UNBALANCED`, `break_even_far: 3.1 > locked_max_far: 2.2`,
//    `feasible_under_locked_far: false`, `needed_subsidy_cny > 0`) with red locked-cap warning banner, NPV/IRR/Payback & levers.
// 6. Rural consolidation & hazard avoidance card in `rural_village` tab: dispatches
//    `POST /api/v1/harness-planning/rural-consolidation` and renders farmland/reclamation/hazard/elastic-facility cards.
// 7. Zero external network requests, zero console/page/crash errors, and `.maplibregl-canvas` stays intact throughout.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const frontend = path.resolve(__dirname, "../../desktop/frontend");

if (!process.versions.electron) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-l6b-ws-"));
  const electron = process.env.UD_TEST_ELECTRON || require(path.join(frontend, "../electron/node_modules/electron"));
  const env = { ...process.env, UD_L6B_TEST: scratch, APPDATA: scratch, LOCALAPPDATA: scratch, HOME: scratch, USERPROFILE: scratch };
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
const scratch = process.env.UD_L6B_TEST;
app.setPath("userData", scratch);
app.commandLine.appendSwitch("use-angle", "swiftshader");

function fixture() {
  Object.defineProperty(navigator, "onLine", { value: false });
  const calls = [];
  const payloads = [];
  const pageErrors = [];
  const isBenignResizeObserverMsg = (msg) =>
    /^ResizeObserver loop (completed with undelivered notifications|limit exceeded)\.?$/i.test(String(msg || "").trim());
  window.addEventListener("error", (ev) => {
    const msg = String(ev?.message || ev?.error || "window_error");
    if (!isBenignResizeObserverMsg(msg)) pageErrors.push(msg);
  });
  window.addEventListener("unhandledrejection", (ev) => {
    pageErrors.push(String(ev?.reason || "unhandled_rejection"));
  });
  window.qa = { calls, payloads, pageErrors, store: useStudioStore };

  const parcelGeom1 = {
    type: "Polygon",
    coordinates: [[[104.082, 30.669], [104.083, 30.669], [104.083, 30.67], [104.082, 30.67], [104.082, 30.669]]],
  };
  const parcelGeom2 = {
    type: "Polygon",
    coordinates: [[[104.0832, 30.669], [104.0842, 30.669], [104.0842, 30.67], [104.0832, 30.67], [104.0832, 30.669]]],
  };
  const transferArcGeom = {
    type: "LineString",
    coordinates: [[104.0825, 30.6695], [104.0837, 30.6695]],
  };
  const connectorRoadGeom = {
    type: "LineString",
    coordinates: [[104.0824, 30.6691], [104.0836, 30.6699]],
  };
  const hazardPoly = {
    type: "Polygon",
    coordinates: [[[104.0823, 30.6693], [104.0829, 30.6693], [104.0829, 30.6698], [104.0823, 30.6698], [104.0823, 30.6693]]],
  };

  let savedOwnershipRecords = [];
  let savedFragmentation = {
    status: "insufficient_data",
    reason_code: "MISSING_OWNERSHIP_REGISTRY",
    renewal_mode: "organic_mixed",
    parcel_count: 0,
    total_area_m2: null,
    total_households: null,
    households_per_ha: null,
    ownership_class_shares: {},
    shannon_entropy: null,
    normalized_entropy: null,
    fragmentation_index: null,
    weighted_consent_rate_pct: null,
    household_weighted_consent_rate_pct: null,
    consent_coverage_pct: 0.0,
    consent_threshold_pct: 80.0,
    relocation_risk_tier: null,
    holdout_parcels: [],
    missing_consent_parcels: [],
    missing_inputs: ["ownership_records"],
  };

  window.fetch = async (input, opts = {}) => {
    const p = new URL(String(input), "https://project.invalid").pathname;
    const method = (opts.method || "GET").toUpperCase();
    calls.push(method + " " + p);
    const parsedBody = opts.body && typeof opts.body === "string"
      ? (() => { try { return JSON.parse(opts.body); } catch { return null; } })()
      : null;
    if (parsedBody) payloads.push({ method, path: p, body: parsedBody });

    if (p.endsWith("/harness-r0/skills")) {
      return Response.json({ configured_model_available: true, requires_remote_consent: true, configured_model_name: "deepseek-chat" });
    }
    if (p.endsWith("/harness-r0/runs/saved")) {
      return Response.json({ items: [] });
    }
    if (p.endsWith("/harness-s4/parcels")) {
      return Response.json({
        project_id: "qa",
        protected_lock_count: 0,
        parcels: [
          {
            parcel_ref: "plot_l6b_01",
            plot_id: "201",
            name: "历史风貌移出地块",
            source: "plots",
            area_m2: 10000,
            defaults: { max_height_m: 18, min_setback_m: 8, max_far: 2.0, max_density_pct: 32 },
            geometry: parcelGeom1,
          },
          {
            parcel_ref: "plot_l6b_02",
            plot_id: "202",
            name: "轨交TOD承接地块",
            source: "plots",
            area_m2: 10000,
            defaults: { max_height_m: 60, min_setback_m: 8, max_far: 3.5, max_density_pct: 30 },
            geometry: parcelGeom2,
          },
        ],
      });
    }
    if (p.endsWith("/harness-planning/rural-village/plans") && method === "GET") {
      return Response.json({ project_id: "qa", items: [], disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。" });
    }

    // ── L6-B Ownership Registry GET / POST ──
    if (p.endsWith("/harness-district/ownership") && method === "GET") {
      return Response.json({
        project_id: "qa",
        records: [...savedOwnershipRecords],
        fragmentation: { ...savedFragmentation },
      });
    }
    if (p.endsWith("/harness-district/ownership") && method === "POST") {
      const incoming = Array.isArray(parsedBody?.records) ? parsedBody.records : [];
      savedOwnershipRecords = incoming.map((r, idx) => ({
        ...r,
        record_id: "own_" + (idx + 1),
        verified_by: "human_ui",
        updated_at: "2026-12-26T03:45:00Z",
      }));
      const threshold = typeof parsedBody?.consent_threshold_pct === "number" ? parsedBody.consent_threshold_pct : 95;
      savedFragmentation = {
        status: "blocked",
        reason_code: "CRITICAL_HOLDOUT_RISK",
        parcel_count: savedOwnershipRecords.length,
        total_area_m2: 20000,
        total_households: 180,
        fragmentation_index: 0.84,
        shannon_entropy: 1.42,
        households_per_ha: 90,
        weighted_consent_rate_pct: 64.0,
        consent_threshold_pct: threshold,
        consent_met: false,
        relocation_risk_tier: "critical_holdout_risk",
        missing_inputs: [],
      };
      return Response.json({
        project_id: "qa",
        saved_count: savedOwnershipRecords.length,
        records: [...savedOwnershipRecords],
        fragmentation: { ...savedFragmentation },
      });
    }

    // ── L6-B District Capacity Transfer & FAR Balancing (Canonical Backend Schema) ──
    if (p.endsWith("/harness-district/capacity-transfer") && method === "POST") {
      const hasPopDensity = typeof parsedBody?.population_per_100m2_res === "number";
      return Response.json({
        status: hasPopDensity ? "ok" : "ok",
        reason_code: "OK",
        operator_rev: "l6b-capacity-transfer.v1",
        analysis_crs: "EPSG:32648",
        transfer_id: "ct_l6b_01",
        transfer_policy: parsedBody?.transfer_policy ?? "tod_priority",
        unit_total_gfa_cap_m2: parsedBody?.unit_total_gfa_cap_m2 ?? 50000,
        before_unit_gfa_m2: 40000,
        after_unit_gfa_m2: 40000,
        sending_deficit_gfa_m2: 10000,
        total_receiving_headroom_gfa_m2: 15000,
        total_transferred_gfa_m2: 10000,
        unabsorbed_gfa_m2: 0,
        unit_balance_ok: true,
        traffic_capacity_status: "ok",
        traffic_analysis: {
          before_peak_hour_pcu_hr: 590.0,
          baseline_post_send_pcu_hr: 520.0,
          unconstrained_post_transfer_pcu_hr: 612.5,
          post_transfer_pcu_hr: 612.5,
          district_road_capacity_pcu_hr: parsedBody?.district_road_capacity_pcu_hr ?? 800,
          overflow_pcu_hr: 0.0,
          baseline_overflow_pcu_hr: 0.0,
          traffic_curtailed_gfa_m2: 0.0,
        },
        facility_capacity: {
          status: hasPopDensity ? "ok" : "insufficient_data",
          reason_code: hasPopDensity ? "OK" : "MISSING_POPULATION_DENSITY",
          missing_inputs: hasPopDensity ? [] : ["population_per_100m2_res"],
          estimated_population: hasPopDensity ? 1120 : null,
          requirements_m2: null,
          deficits_m2: null,
        },
        locked_conditions_meta: {
          locked_active: true,
          locked_revision: 1,
          conditions_digest: "d".repeat(64),
          locked_condition_enforced: true,
          clamped_fields: ["max_far"],
        },
        parcels: [
          {
            parcel_id: "plot_l6b_01",
            name: "历史风貌移出地块",
            role: "sending",
            area_m2: 10000,
            landuse_code: "R21",
            landuse_label: "二类居住用地",
            before_far: 2.0,
            after_far: 1.0,
            effective_max_far: 2.0,
            before_gfa_m2: 20000,
            after_gfa_m2: 10000,
            transferred_gfa_m2: -10000,
            headroom_gfa_m2: 0,
            protected_heritage: true,
          },
          {
            parcel_id: "plot_l6b_02",
            name: "轨交TOD承接地块",
            role: "receiving",
            area_m2: 10000,
            landuse_code: "R21",
            landuse_label: "二类居住用地",
            before_far: 2.0,
            after_far: 3.0,
            effective_max_far: 3.5,
            before_gfa_m2: 20000,
            after_gfa_m2: 30000,
            transferred_gfa_m2: 10000,
            headroom_gfa_m2: 15000,
            protected_heritage: false,
          },
        ],
        transfer_flows: [
          { from_parcel_id: "plot_l6b_01", to_parcel_id: "plot_l6b_02", transferred_gfa_m2: 10000 },
        ],
        overlay_geojson: {
          type: "FeatureCollection",
          features: [
            { type: "Feature", geometry: parcelGeom1, properties: { layer: "far_transfer_sending", parcel_id: "plot_l6b_01" } },
            { type: "Feature", geometry: parcelGeom2, properties: { layer: "far_transfer_receiving", parcel_id: "plot_l6b_02" } },
            { type: "Feature", geometry: transferArcGeom, properties: { layer: "far_transfer_arc", feature_ref: "arc_01" } },
          ],
        },
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
    }

    // ── L6-B Semantic Road Network & Parcel Subdivision (Canonical Backend Schema) ──
    if (p.endsWith("/harness-district/network-subdivision") && method === "POST") {
      return Response.json({
        status: "ok",
        reason_code: "OK",
        operator_rev: "l6b-network-subdivision.v1",
        analysis_crs: "EPSG:32648",
        op: parsedBody?.op || "connect_dead_end",
        draft_id: "net_draft_l6b_01",
        target_road_ref: parsedBody?.target_road_ref || "road_dead_01",
        connect_to_road_ref: parsedBody?.connect_to_road_ref || "road_main_02",
        connector_length_m: 84.5,
        total_deducted_area_m2: 180.5,
        area_conservation_error_m2: 0.0008,
        before: {
          dead_end_count: 3,
          intersection_count: 4,
          meshedness_alpha: 0.14,
        },
        after: {
          dead_end_count: 2,
          intersection_count: 5,
          meshedness_alpha: 0.28,
        },
        delta: {
          dead_end_delta: -1,
          intersection_delta: 1,
          meshedness_alpha_delta: 0.14,
        },
        collisions: [],
        overlay_geojson: {
          type: "FeatureCollection",
          features: [
            { type: "Feature", geometry: connectorRoadGeom, properties: { layer: "dead_end_connector", feature_ref: "conn_01" } },
          ],
        },
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
    }

    // ── L6-B Urban Renewal Financial Pro Forma (Canonical Backend Schema) ──
    if (p.endsWith("/harness-district/renewal-proforma") && method === "POST") {
      const missing = [];
      if (parsedBody?.relocation_cost_per_m2 == null) missing.push("relocation_cost_per_m2");
      if (parsedBody?.new_build_cost_per_m2 == null) missing.push("new_build_cost_per_m2");
      if (parsedBody?.sale_price_per_m2 == null) missing.push("sale_price_per_m2");
      if (parsedBody?.discount_rate_pct == null) missing.push("discount_rate_pct");
      if (parsedBody?.horizon_years == null) missing.push("horizon_years");
      if (missing.length > 0) {
        return Response.json({
          status: "insufficient_data",
          reason_code: "MISSING_ECONOMIC_ASSUMPTIONS",
          operator_rev: "l6b-renewal-proforma.v1",
          model_id: "pf_l6b_empty",
          missing_inputs: missing,
          total_capex_cny: null,
          total_revenue_cny: null,
          net_profit_cny: null,
          static_profit_margin_pct: null,
          npv_cny: null,
          irr_pct: null,
          dynamic_payback_years: null,
          peak_funding_gap_cny: null,
          total_site_far: 2.7,
          break_even_far: null,
          locked_max_far: parsedBody?.locked_max_far ?? null,
          feasible_under_locked_far: null,
          needed_subsidy_cny: null,
          needed_extra_far: null,
          needed_cost_reduction_pct: null,
          planning_conditions_meta: {
            locked_active: false,
            locked_revision: null,
            conditions_digest: null,
            clamped_fields: [],
            locked_condition_enforced: false,
          },
          cash_flow_table: [],
          disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
        });
      }
      return Response.json({
        status: "blocked",
        reason_code: "FINANCIAL_DEFICIT_UNBALANCED",
        operator_rev: "l6b-renewal-proforma.v1",
        model_id: "pf_l6b_01",
        missing_inputs: [],
        current_far: 1.0,
        total_site_far: 2.7,
        saleable_gfa_m2: 25000,
        total_capex_cny: 315500000,
        total_sales_revenue_cny: 268000000,
        total_operating_noi_cny: 0,
        total_terminal_value_cny: 0,
        total_subsidy_cny: 0,
        total_revenue_cny: 268000000,
        net_profit_cny: -47500000,
        static_profit_margin_pct: -15.1,
        npv_cny: -68400000,
        irr_pct: 2.85,
        dynamic_payback_years: 14.2,
        peak_funding_gap_cny: -192000000,
        break_even_far: 3.1,
        locked_max_far: parsedBody?.locked_max_far ?? 2.2,
        feasible_under_locked_far: false,
        needed_subsidy_cny: 72500000,
        needed_extra_far: 0.9,
        needed_cost_reduction_pct: 18.4,
        planning_conditions_meta: {
          locked_active: true,
          locked_revision: 2,
          conditions_digest: "e".repeat(64),
          clamped_fields: ["max_far"],
          locked_condition_enforced: true,
        },
        cash_flow_table: [
          { year: 0, capex_cny: 160000000, sales_revenue_cny: 0, operating_noi_cny: 0, net_cf_cny: -160000000, cumulative_cf_cny: -160000000 },
          { year: 1, capex_cny: 155500000, sales_revenue_cny: 123500000, operating_noi_cny: 0, net_cf_cny: -32000000, cumulative_cf_cny: -192000000 },
          { year: 2, capex_cny: 0, sales_revenue_cny: 144500000, operating_noi_cny: 0, net_cf_cny: 144500000, cumulative_cf_cny: -47500000 },
        ],
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
    }

    // ── L6-B Rural Land Consolidation & Natural Hazard Avoidance (Canonical Backend Schema) ──
    if (p.endsWith("/harness-planning/rural-consolidation") && method === "POST") {
      return Response.json({
        status: "blocked",
        overall_status: "blocked",
        reason_code: "HAZARD_ZONE_INTRUSION",
        operator_rev: "l6b-rural-consolidation.v1",
        analysis_crs: "EPSG:32648",
        village_name: parsedBody?.village_name || "青山示范村",
        plan_id: "rc_l6b_01",
        sub_statuses: {
          farmland_consolidation: "ok",
          homestead_reclamation: "ok",
          hazard_avoidance: "blocked",
          elastic_facilities: "ok",
        },
        farmland_consolidation: {
          status: "ok",
          reason_code: "OK",
          before: { patch_count: 18, mean_patch_ha: 0.45, largest_patch_ratio_pct: 22.0 },
          after: { patch_count: 4, mean_patch_ha: 2.05, largest_patch_ratio_pct: 68.5 },
          tractor_access: { status: "ok", reason_code: "OK", access_radius_m: 250, coverage_ratio_pct: 92.4 },
          quality_balance: { status: "ok", reason_code: "OK", weighted_net_balance_m2: 145.6 },
          missing_inputs: [],
          violations: [],
        },
        homestead_reclamation: {
          status: "ok",
          reason_code: "OK",
          idle_homestead_count: 14,
          total_idle_area_m2: 2400,
          reclamation_yield_ratio: parsedBody?.reclamation_yield_ratio ?? 0.85,
          reclaimed_farmland_m2: 2040,
          village_self_retained_quota_m2: 620,
          transferable_quota_m2: 1420,
          point_supply_total_m2: 320,
          remaining_quota_m2: 1100,
          overflow_m2: 0,
          missing_inputs: [],
          violations: [],
        },
        hazard_avoidance: {
          status: "blocked",
          reason_code: "HAZARD_ZONE_INTRUSION",
          checked_site_count: 2,
          geohazard_buffer_m: parsedBody?.geohazard_buffer_m ?? 35,
          checks: {
            flood_inundation: { status: "blocked", reason_code: "HAZARD_ZONE_INTRUSION", overlap_area_m2: 385.5 },
            geohazard: { status: "blocked", reason_code: "HAZARD_ZONE_INTRUSION", overlap_area_m2: 120.0, buffer_m: 35 },
            steep_slope_gt25: { status: "ok", reason_code: "OK", overlap_area_m2: 0 },
          },
          violations: [
            { code: "HAZARD_ZONE_INTRUSION", hazard_type: "flood_inundation", overlap_area_m2: 385.5, message: "拟建选址侵入山洪淹没线 385.5 ㎡，须强制避让" },
            { code: "HAZARD_ZONE_INTRUSION", hazard_type: "geohazard", overlap_area_m2: 120.0, message: "拟建选址侵入地灾安全缓冲区 120.0 ㎡" },
          ],
          missing_inputs: [],
        },
        elastic_facilities: {
          status: "ok",
          reason_code: "OK",
          permanent_population: parsedBody?.permanent_population ?? 1200,
          elderly_65_plus_pct: parsedBody?.elderly_65_plus_pct ?? 24,
          is_high_aging_village: true,
          holiday_peak_population: parsedBody?.holiday_peak_population ?? 2600,
          design_peak_population: 2600,
          distance_to_township_km: parsedBody?.distance_to_township_km ?? 2.5,
          township_shared_eligible: true,
          seasonal_infrastructure: {
            status: "ok",
            reason_code: "OK",
            required_water_m3_day: 312.0,
            supplied_water_m3_day: 350.0,
            water_deficit_m3_day: 0,
            required_sewage_m3_day: 249.6,
            supplied_sewage_m3_day: 280.0,
            sewage_deficit_m3_day: 0,
            required_parking_spaces: 130,
            supplied_parking_spaces: 140,
            parking_deficit_spaces: 0,
          },
          missing_inputs: [],
          violations: [],
        },
        violations: [
          {
            code: "HAZARD_ZONE_INTRUSION",
            message: "拟建选址侵入山洪淹没线 385.5 ㎡，须强制避让",
            severity: "blocking",
          },
        ],
        missing_inputs: [],
        overlay_geojson: {
          type: "FeatureCollection",
          features: [
            { type: "Feature", geometry: hazardPoly, properties: { layer: "hazard_zone_intrusion", status: "blocked" } },
          ],
        },
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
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
    mvtRevision: 1,
    loading: false,
    projectViewport: {
      project_id: "qa",
      project_version: 6,
      fit_source: "boundary",
      fit_revision: "b".repeat(32),
      fit_bbox: [104.08, 30.665, 104.09, 30.675],
    },
  });

  function L6BWorkstationTestHarness() {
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

  createRoot(document.getElementById("root")).render(React.createElement(L6BWorkstationTestHarness));
}

async function inspect() {
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const wait = async (fn, why) => {
    for (let i = 0; i < 160; i++) {
      const v = fn();
      if (v) return v;
      await delay(40);
    }
    throw Error(why + " | text=" + document.body.innerText.slice(0, 600));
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
  const hasL6BCall = () =>
    window.qa.calls.some(
      (c) => c.includes("/harness-district/") || c.includes("/harness-planning/rural-consolidation"),
    );
  const checks = {};

  // ── 1. Zero Unsolicited L6-B Calls on Default `r0` & Before Opening 6th Tab ──
  await wait(() => btn("方案推演") && !btn("方案推演").disabled, "map ready");
  btn("方案推演").click();
  await wait(() => panel(), "open panel on default r0");
  await delay(140);
  checks.noUnsolicitedL6BOnDefaultR0 = !hasL6BCall();

  window.qa.store.getState().requestOpenHarness("solvers", "sunlight_fire");
  await wait(
    () =>
      byTestId("planning-solvers-pane") &&
      byTestId("solver-panel-sunlight-fire") &&
      (byTestId("planning-solvers-pane").textContent || "").includes("工程地块 2"),
    "open solvers pane on sunlight_fire with s4 parcels loaded",
  );
  await delay(120);
  checks.noUnsolicitedL6BBeforeSixthTab = !hasL6BCall();

  // ── 2. 6th WAI-ARIA Tab (片区统筹与更新算账) Lazy Ownership Load + Capacity Transfer ──
  const tablist = document.querySelector('[role="tablist"][aria-label="专业求解器模块"]');
  const tabs = tablist ? [...tablist.querySelectorAll('[role="tab"]')] : [];
  const sixthTab = byTestId("solver-tab-district-renewal");
  const sixthTabPresent =
    tabs.length >= 6 &&
    Boolean(sixthTab) &&
    tabs[5] === sixthTab &&
    sixthTab.textContent.trim() === "片区统筹与更新算账";

  sixthTab.click();
  const sixthPanel = await wait(() => byTestId("solver-panel-district-renewal"), "6th tabpanel mounted");
  checks.sixthWaiAriaTabMounted =
    sixthTabPresent &&
    sixthTab.getAttribute("aria-selected") === "true" &&
    sixthPanel.getAttribute("role") === "tabpanel" &&
    sixthPanel.getAttribute("aria-labelledby") === "solver-tab-district_renewal";

  await wait(
    () =>
      window.qa.calls.filter((c) => c === "GET /api/v1/harness-district/ownership").length === 1 &&
      Boolean(byTestId("save-ownership-registry-btn")) &&
      byTestId("save-ownership-registry-btn").disabled === false,
    "lazy GET /harness-district/ownership completed once",
  );
  await delay(80);
  checks.lazyOwnershipGetFiredOnce =
    window.qa.calls.filter((c) => c === "GET /api/v1/harness-district/ownership").length === 1;

  // Capacity Transfer: keep `population_per_100m2_res` blank -> verify C3 honesty omission
  const popDensityInput = byAria("每百平米住宅人口密度");
  const roadCapInput = byAria("片区道路高峰容量");
  const popDensityBlankByDefault = Boolean(popDensityInput && popDensityInput.value === "");
  if (roadCapInput) setVal(roadCapInput, "800");
  await delay(30);

  const runCapBtn = await wait(() => {
    const el = byTestId("run-capacity-transfer-btn");
    return el && !el.disabled ? el : null;
  }, "run capacity transfer button enabled");
  runCapBtn.click();
  await wait(
    () => Boolean(byTestId("capacity-transfer-result")) && Boolean(byTestId("capacity-transfer-table")),
    "capacity transfer result and table rendered",
  );

  const capReq = window.qa.payloads.find(
    (x) => x.path.endsWith("/harness-district/capacity-transfer") && x.method === "POST",
  );
  checks.capacityTransferPayloadC3Honest = Boolean(
    popDensityBlankByDefault &&
      capReq &&
      capReq.body.project_id === "qa" &&
      capReq.body.unit_total_gfa_cap_m2 === 50000 &&
      capReq.body.transfer_policy === "tod_priority" &&
      capReq.body.district_road_capacity_pcu_hr === 800 &&
      Array.isArray(capReq.body.parcels) &&
      capReq.body.parcels.length === 2 &&
      (!("population_per_100m2_res" in capReq.body) || capReq.body.population_per_100m2_res === null),
  );

  const capResText = byTestId("capacity-transfer-result")?.textContent || "";
  const capTableText = byTestId("capacity-transfer-table")?.textContent || "";
  checks.capacityTransferTableAndBadgesRendered =
    capTableText.includes("历史风貌移出地块") &&
    capTableText.includes("轨交TOD承接地块") &&
    capTableText.includes("2 → 1") &&
    capTableText.includes("2 → 3") &&
    capTableText.includes("-10000 ㎡") &&
    capTableText.includes("10000 ㎡") &&
    capTableText.includes("余量 15000 ㎡") &&
    capResText.includes("40000 ㎡ → 40000 ㎡") &&
    capResText.includes("单元总量守恒") &&
    capResText.includes("612.5 pcu/h") &&
    capResText.includes("通过") &&
    capResText.includes("数据不足");

  // ── 3. Semantic Road/Parcel Subdivision ──
  const netOpSel = byTestId("network-subdivision-op-select");
  if (netOpSel) setVal(netOpSel, "connect_dead_end");
  const targetRoadInput = byAria("目标断头路编号");
  const connectToInput = byAria("接入目标道路编号");
  const newWidthInput = byAria("新建连接道路宽度");
  if (targetRoadInput) setVal(targetRoadInput, "road_dead_01");
  if (connectToInput) setVal(connectToInput, "road_main_02");
  if (newWidthInput) setVal(newWidthInput, "12");
  await delay(30);

  const runNetBtn = await wait(() => {
    const el = byTestId("run-network-subdivision-btn");
    return el && !el.disabled ? el : null;
  }, "run network subdivision button enabled");
  runNetBtn.click();
  await wait(() => Boolean(byTestId("network-subdivision-result")), "network subdivision result rendered");

  const netReq = window.qa.payloads.find(
    (x) => x.path.endsWith("/harness-district/network-subdivision") && x.method === "POST",
  );
  checks.networkSubdivisionSemanticPayloadValid = Boolean(
    netReq &&
      netReq.body.project_id === "qa" &&
      netReq.body.op === "connect_dead_end" &&
      netReq.body.target_road_ref === "road_dead_01" &&
      netReq.body.connect_to_road_ref === "road_main_02" &&
      netReq.body.new_width_m === 12 &&
      netReq.body.persist === true &&
      (!Array.isArray(netReq.body.parcels) || netReq.body.parcels[0].parcel_id === "plot_l6b_01") &&
      !("geometry" in netReq.body) &&
      !("new_geometry" in netReq.body) &&
      !("edited_geometry" in netReq.body) &&
      !("coordinates" in netReq.body) &&
      !("geojson" in netReq.body),
  );

  const netResText = byTestId("network-subdivision-result")?.textContent || "";
  checks.networkSubdivisionSummaryRendered =
    netResText.includes("connect_dead_end") &&
    netResText.includes("通过") &&
    netResText.includes("180.5 ㎡") &&
    netResText.includes("0.0008 ㎡") &&
    netResText.includes("84.5 m") &&
    netResText.includes("dead_end_count") &&
    netResText.includes("3 → 2") &&
    netResText.includes("intersection_count") &&
    netResText.includes("4 → 5") &&
    netResText.includes("meshedness_alpha") &&
    netResText.includes("0.14 → 0.28");

  // ── 4. Human-Audited Ownership Registry Save (Strict C3 Empty Start -> Human Entry -> CRITICAL_HOLDOUT_RISK) ──
  const ownershipInitiallyEmpty = Boolean(byTestId("ownership-empty-state")) && !byAria("权属面积 1");
  const addOwnerRowBtn = await wait(() => byTestId("add-ownership-row-btn"), "add ownership row button");
  addOwnerRowBtn.click();
  await wait(() => Boolean(byAria("权属面积 1")), "first blank ownership row mounted");
  const firstRowStartsBlank =
    byAria("权属面积 1")?.value === "" &&
    byAria("涉及户数 1")?.value === "" &&
    byAria("拆迁同意率 1")?.value === "";
  addOwnerRowBtn.click();
  await wait(() => Boolean(byAria("权属面积 2")), "second blank ownership row mounted");

  const renewalModeSel = byAria("更新实施模式");
  const consentThreshInput = byAria("法定同意率阈值");
  if (renewalModeSel) setVal(renewalModeSel, "full_demolition");
  if (consentThreshInput) setVal(consentThreshInput, "95");
  setVal(byAria("产权地块编号 1"), "plot_l6b_01");
  setVal(byAria("产权性质 1"), "private_residential_strata");
  setVal(byAria("权属面积 1"), "10000");
  setVal(byAria("涉及户数 1"), "180");
  setVal(byAria("拆迁同意率 1"), "64");
  setVal(byAria("产权地块编号 2"), "plot_l6b_02");
  setVal(byAria("产权性质 2"), "state_owned_granted");
  setVal(byAria("权属面积 2"), "10000");
  setVal(byAria("涉及户数 2"), "0");
  setVal(byAria("拆迁同意率 2"), "100");
  await delay(30);

  const saveOwnerBtn = await wait(() => {
    const el = byTestId("save-ownership-registry-btn");
    return el && !el.disabled ? el : null;
  }, "save ownership registry button enabled");
  saveOwnerBtn.click();
  await wait(
    () =>
      window.qa.payloads.some((x) => x.path.endsWith("/harness-district/ownership") && x.method === "POST") &&
      (byTestId("relocation-risk-badge")?.textContent || "").includes("CRITICAL_HOLDOUT_RISK"),
    "ownership registry saved and CRITICAL_HOLDOUT_RISK rendered",
  );

  const ownReq = window.qa.payloads.find(
    (x) => x.path.endsWith("/harness-district/ownership") && x.method === "POST",
  );
  checks.ownershipSavePayloadValid = Boolean(
    ownershipInitiallyEmpty &&
      firstRowStartsBlank &&
      ownReq &&
      ownReq.body.project_id === "qa" &&
      ownReq.body.renewal_mode === "full_demolition" &&
      ownReq.body.consent_threshold_pct === 95 &&
      Array.isArray(ownReq.body.records) &&
      ownReq.body.records.length === 2 &&
      ownReq.body.records[0].parcel_id === "plot_l6b_01" &&
      ownReq.body.records[0].area_m2 === 10000 &&
      ownReq.body.records[0].household_count === 180 &&
      ownReq.body.records[0].consent_rate_pct === 64,
  );

  const ownSummaryText = byTestId("ownership-fragmentation-summary")?.textContent || "";
  const riskBadgeText = byTestId("relocation-risk-badge")?.textContent || "";
  checks.ownershipFragmentationAndHoldoutBadgeRendered =
    riskBadgeText.includes("CRITICAL_HOLDOUT_RISK") &&
    riskBadgeText.includes("高钉子户/阻断风险") &&
    ownSummaryText.includes("0.84") &&
    ownSummaryText.includes("64%") &&
    ownSummaryText.includes("95%") &&
    ownSummaryText.includes("阻断/违规");

  // ── 5. Urban Renewal Financial Pro Forma (Empty-Price C3 Honesty + break_even_far > locked_max_far Warning) ──
  const economicLabels = ["拆迁补偿单价", "保留改造单价", "新建建安单价", "可售物业均价", "自持物业年租金", "折现率", "测算周期年数"];
  const allPricesInitiallyBlank = economicLabels.every((lbl) => (byAria(lbl)?.value ?? "nonempty") === "");

  const runProformaBtn1 = await wait(() => {
    const el = byTestId("run-renewal-proforma-btn");
    return el && !el.disabled ? el : null;
  }, "run proforma button enabled for empty-price check");
  runProformaBtn1.click();
  await wait(
    () => Boolean(byTestId("renewal-proforma-result")) && Boolean(byTestId("proforma-missing-inputs")),
    "empty-price proforma insufficient_data rendered",
  );

  const proformaPayloads1 = window.qa.payloads.filter(
    (x) => x.path.endsWith("/harness-district/renewal-proforma") && x.method === "POST",
  );
  const pfReqEmpty = proformaPayloads1[0];
  const missingInputsText = byTestId("proforma-missing-inputs")?.textContent || "";
  checks.proformaEmptyPriceC3Honest = Boolean(
    allPricesInitiallyBlank &&
      pfReqEmpty &&
      pfReqEmpty.body.project_id === "qa" &&
      pfReqEmpty.body.site_area_m2 === 10000 &&
      !("relocation_cost_per_m2" in pfReqEmpty.body) &&
      !("new_build_cost_per_m2" in pfReqEmpty.body) &&
      !("sale_price_per_m2" in pfReqEmpty.body) &&
      !("discount_rate_pct" in pfReqEmpty.body) &&
      !("horizon_years" in pfReqEmpty.body) &&
      missingInputsText.includes("sale_price_per_m2") &&
      (byTestId("renewal-proforma-result")?.textContent || "").includes("数据不足"),
  );

  // Fill realistic prices & locked_max_far=2.2 -> triggers break_even_far: 3.1 > locked_max_far: 2.2 warning
  setVal(byAria("拆迁补偿单价"), "18000");
  setVal(byAria("保留改造单价"), "4500");
  setVal(byAria("新建建安单价"), "6500");
  setVal(byAria("可售物业均价"), "22000");
  setVal(byAria("自持物业年租金"), "960");
  setVal(byAria("折现率"), "8");
  setVal(byAria("测算周期年数"), "10");
  setVal(byAria("法定锁定容积率上限"), "2.2");
  await delay(30);

  const runProformaBtn2 = await wait(() => {
    const el = byTestId("run-renewal-proforma-btn");
    return el && !el.disabled ? el : null;
  }, "run proforma button enabled for filled-price check");
  runProformaBtn2.click();
  await wait(
    () =>
      window.qa.payloads.filter((x) => x.path.endsWith("/harness-district/renewal-proforma") && x.method === "POST").length === 2 &&
      (byTestId("proforma-breakeven-banner")?.textContent || "").includes("盈亏平衡 FAR 超出锁定上限") &&
      Boolean(byTestId("proforma-levers")),
    "filled-price proforma blocked warning & levers rendered",
  );

  const pfReqFilled = window.qa.payloads.filter(
    (x) => x.path.endsWith("/harness-district/renewal-proforma") && x.method === "POST",
  )[1];
  checks.proformaFilledPayloadValid = Boolean(
    pfReqFilled &&
      pfReqFilled.body.project_id === "qa" &&
      pfReqFilled.body.relocation_cost_per_m2 === 18000 &&
      pfReqFilled.body.renovation_cost_per_m2 === 4500 &&
      pfReqFilled.body.new_build_cost_per_m2 === 6500 &&
      pfReqFilled.body.sale_price_per_m2 === 22000 &&
      pfReqFilled.body.annual_rent_per_m2 === 960 &&
      pfReqFilled.body.discount_rate_pct === 8 &&
      pfReqFilled.body.horizon_years === 10 &&
      pfReqFilled.body.locked_max_far === 2.2,
  );

  const pfResText = byTestId("renewal-proforma-result")?.textContent || "";
  const pfBannerEl = byTestId("proforma-breakeven-banner");
  const pfBannerText = pfBannerEl?.textContent || "";
  const pfLeversText = byTestId("proforma-levers")?.textContent || "";
  const pfLockedBadgeText = byTestId("proforma-locked-conditions-badge")?.textContent || "";
  checks.proformaBreakEvenWarningAndLeversRendered =
    Boolean(pfBannerEl && pfBannerEl.className.includes("status-err")) &&
    pfLockedBadgeText.includes("已联动锁定规划条件 v2") &&
    pfBannerText.includes("盈亏平衡 FAR 超出锁定上限") &&
    pfBannerText.includes("3.10 ＞ 法定锁定上限 2.20") &&
    pfBannerText.includes("缺口 +0.90") &&
    pfResText.includes("阻断/违规") &&
    pfResText.includes("-¥6,840.0 万") &&
    pfResText.includes("2.85%") &&
    pfResText.includes("14.2 年") &&
    pfResText.includes("3.1 / 2.2") &&
    pfLeversText.includes("可行财务平衡调控杠杆") &&
    pfLeversText.includes("¥7,250.0 万") &&
    pfLeversText.includes("0.9") &&
    pfLeversText.includes("18.4%");

  // ── 6. Rural Consolidation & Hazard Avoidance Card in `rural_village` Tab ──
  checks.noRuralConsolidationBeforeRuralTab = !window.qa.calls.some((c) =>
    c.includes("/harness-planning/rural-consolidation"),
  );

  const ruralTab = byTestId("solver-tab-rural-village");
  ruralTab.click();
  await wait(
    () => Boolean(byTestId("solver-panel-rural-village")) && Boolean(byTestId("rural-consolidation-card")),
    "rural_village tab & L6-B consolidation card mounted",
  );

  setVal(byAria("闲置宅基地复垦折算率"), "0.85");
  setVal(byAria("村庄常住人口"), "1200");
  setVal(byAria("65岁以上老龄化比例"), "24");
  setVal(byAria("节假日返乡峰值人口"), "2600");
  setVal(byAria("距乡镇中心距离"), "2.5");
  setVal(byAria("地灾隐患区安全缓冲距离"), "35");
  await delay(30);

  const runRuralConsBtn = await wait(() => {
    const el = byTestId("run-rural-consolidation-btn");
    return el && !el.disabled ? el : null;
  }, "run rural consolidation button enabled");
  runRuralConsBtn.click();
  await wait(() => Boolean(byTestId("rural-consolidation-result")), "rural consolidation result rendered");

  const rcReq = window.qa.payloads.find(
    (x) => x.path.endsWith("/harness-planning/rural-consolidation") && x.method === "POST",
  );
  checks.ruralConsolidationPayloadValid = Boolean(
    rcReq &&
      rcReq.body.project_id === "qa" &&
      rcReq.body.reclamation_yield_ratio === 0.85 &&
      rcReq.body.permanent_population === 1200 &&
      rcReq.body.elderly_65_plus_pct === 24 &&
      rcReq.body.holiday_peak_population === 2600 &&
      rcReq.body.distance_to_township_km === 2.5 &&
      rcReq.body.geohazard_buffer_m === 35 &&
      rcReq.body.persist === true &&
      typeof rcReq.body.provided_facilities === "object" &&
      rcReq.body.provided_facilities.primary_school === false &&
      !("water_capacity_m3_day" in rcReq.body.provided_facilities) &&
      !("sewage_capacity_m3_day" in rcReq.body.provided_facilities) &&
      !("parking_spaces" in rcReq.body.provided_facilities),
  );

  const rcResText = byTestId("rural-consolidation-result")?.textContent || "";
  checks.ruralConsolidationCardsRendered =
    rcResText.includes("农田连片与占补") &&
    rcResText.includes("图斑 18 → 4") &&
    rcResText.includes("灌排 92.4%") &&
    rcResText.includes("等别净当量 145.6 ㎡") &&
    rcResText.includes("空心村复垦指标") &&
    rcResText.includes("复垦 2040 ㎡") &&
    rcResText.includes("结余 1420 ㎡") &&
    rcResText.includes("闲置 2400 ㎡") &&
    rcResText.includes("余量 1100 ㎡") &&
    rcResText.includes("地灾/山洪红线避让") &&
    rcResText.includes("侵入 2 处") &&
    rcResText.includes("山洪 385.5 ㎡") &&
    rcResText.includes("地灾 120 ㎡") &&
    rcResText.includes("老龄化/弹性公服") &&
    rcResText.includes("高龄刚性配建") &&
    rcResText.includes("可乡镇共享") &&
    rcResText.includes("设计峰值 2600 人") &&
    rcResText.includes("供水 312 m³/d") &&
    rcResText.includes("污水 249.6 m³/d") &&
    rcResText.includes("停车 130 位") &&
    rcResText.includes("拟建选址侵入山洪淹没线 385.5 ㎡");

  // ── 7. Map Canvas Intact & Zero Renderer Page Errors ──
  checks.mapCanvasIntact = Boolean(document.querySelector(".maplibregl-canvas"));
  checks.zeroPageErrors = window.qa.pageErrors.length === 0;

  return checks;
}

async function main() {
  const { build } = await import(pathToFileURL(path.join(frontend, "node_modules/vite/dist/node/index.js")));
  const entry = path.join(frontend, "harness-l6b-entry.tsx").replaceAll("\\", "/");
  const code =
    'import React from "react";import {createRoot} from "react-dom/client";' +
    'import {SpatialMap3D} from "./src/components/SpatialMap3D";' +
    'import {FloatingSidebar} from "./src/components/shell/FloatingSidebar";' +
    'import {useStudioStore} from "./src/store/useStudioStore";' +
    "(" + fixture.toString() + ")()";
  const { output } = await build({
    root: frontend, configFile: false, envFile: false, publicDir: false, logLevel: "error",
    cacheDir: path.join(scratch, "vite"),
    plugins: [{ name: "test-l6b", resolveId: (id) => (id === entry ? entry : null), load: (id) => (id === entry ? code : null) }],
    build: { write: false, minify: false, rollupOptions: { input: entry, output: { inlineDynamicImports: true } } },
  });
  const ses = session.fromPartition("l6b-offline");
  const requests = [];
  const consoleErrors = [];
  let renderCrashed = false;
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
  const isBenignResizeObserverMsg = (msg) =>
    /^ResizeObserver loop (completed with undelivered notifications|limit exceeded)\.?$/i.test(String(msg || "").trim());
  win.webContents.on("console-message", (ev) => {
    const level = ev?.level;
    const message = String(ev?.message ?? "");
    if ((level === 3 || level === "error") && !isBenignResizeObserverMsg(message)) {
      consoleErrors.push(message);
    }
  });
  win.webContents.on("render-process-gone", () => {
    renderCrashed = true;
  });
  await win.loadFile(local);
  await win.webContents.executeJavaScript(output.find((o) => o.type === "chunk").code + "\n;void 0");
  const result = await win.webContents.executeJavaScript("(" + inspect.toString() + ")()", true);
  const pageErrors = await win.webContents.executeJavaScript("window.qa?.pageErrors || []", true);
  result.zeroOutboundRequests = requests.length === 0;
  result.zeroConsoleErrors = consoleErrors.length === 0;
  result.zeroRenderCrashes = !renderCrashed;
  console.log("l6b_district_renewal_workstation:", JSON.stringify(result));
  if (requests.length > 0) console.error("outboundRequests:", requests);
  if (consoleErrors.length > 0) console.error("consoleErrors:", consoleErrors);
  if (pageErrors.length > 0) console.error("pageErrors:", pageErrors);
  assert.deepEqual(requests, []);
  assert.deepEqual(consoleErrors, []);
  assert.deepEqual(pageErrors, []);
  assert.equal(renderCrashed, false);
  assert.deepEqual(Object.keys(result).filter((k) => !result[k]), []);
  win.destroy();
}

app.on("window-all-closed", () => {});
setTimeout(() => app.exit(1), 105000);
app.whenReady().then(main).then(() => app.exit(0)).catch((e) => { console.error(e); app.exit(1); });
