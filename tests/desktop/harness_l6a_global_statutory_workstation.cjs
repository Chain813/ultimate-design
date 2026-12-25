// Offline Electron UI regression for L6-A Global Statutory Regulations, Off-Site Sunlight/Fire Rescue Pad & Local Planning Conditions Ledger:
// 1. Default `r0` makes 0 unsolicited calls to `/harness-planning/regulations/*`, `/harness-planning/conditions*`,
//    `/harness-planning/context-buildings/*`, or `/harness-planning/sunlight-fire`.
// 2. Sunlight & Fire tab: global solar days (southern hemisphere / equinox), untagged context policy toggle,
//    off-site baseline -> post non-worsening diff table (`NEWLY_SUBSTANDARD` / `WORSENED_EXISTING_SUBSTANDARD`),
//    GB 50016 §7.2 fire rescue pad summary card, and context building sensitivity override tagger.
// 3. 5th WAI-ARIA tab (`全球法规与规划条件`, `role="tablist"` / `role="tab"` / `role="tabpanel"`): lazy-loads all 12
//    global regulation packs + conditions state, saves profile (`jp_bsa_slant_shadow`), runs OP1-OP9 audit without
//    forbidden extra keys (`parcels` / `include_workspace_context`), and renders ok / blocked / insufficient_data / not_applicable badges.
// 4. Human-only local 《规划条件》 zero-outbound extraction (`0 B` + populated form + provenance excerpts),
//    human lock (`确认锁定生效` -> `已锁定生效` + unlock enabled), and human unlock lifecycle.
// 5. Zero external network requests, zero console/page errors, and `.maplibregl-canvas` stays intact throughout.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const frontend = path.resolve(__dirname, "../../desktop/frontend");

if (!process.versions.electron) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-l6a-ws-"));
  const electron = process.env.UD_TEST_ELECTRON || require(path.join(frontend, "../electron/node_modules/electron"));
  const env = { ...process.env, UD_L6A_TEST: scratch, APPDATA: scratch, LOCALAPPDATA: scratch, HOME: scratch, USERPROFILE: scratch };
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
const scratch = process.env.UD_L6A_TEST;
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

  const parcelGeom = {
    type: "Polygon",
    coordinates: [[[104.082, 30.669], [104.083, 30.669], [104.083, 30.67], [104.082, 30.67], [104.082, 30.669]]],
  };
  const shadowPoly = {
    type: "Polygon",
    coordinates: [[[104.0822, 30.6692], [104.0828, 30.6692], [104.0828, 30.6697], [104.0822, 30.6697], [104.0822, 30.6692]]],
  };
  const padPoly = {
    type: "Polygon",
    coordinates: [[[104.0821, 30.6691], [104.0823, 30.6691], [104.0823, 30.6692], [104.0821, 30.6692], [104.0821, 30.6691]]],
  };

  const GLOBAL_PACKS = [
    {
      pack_id: "cn_northeast_severe_cold",
      title_zh: "中国东北严寒区（I类气候区）",
      title_en: "China Severe Cold Zone I",
      jurisdiction_family: "CN",
      hemisphere_default: "northern",
      representative_cities: ["长春", "哈尔滨", "沈阳"],
      source_standards: ["GB 50180-2018 城市居住区规划设计标准"],
      solar: { standard_day: "dahan", required_hours: 2.0 },
    },
    {
      pack_id: "cn_north_cold",
      title_zh: "中国华北与西北寒冷区（II类气候区）",
      title_en: "China Cold Zone II",
      jurisdiction_family: "CN",
      hemisphere_default: "northern",
      representative_cities: ["北京", "西安", "济南"],
      source_standards: ["GB 50180-2018 城市居住区规划设计标准"],
      solar: { standard_day: "dahan", required_hours: 2.0 },
    },
    {
      pack_id: "cn_east_yangtze",
      title_zh: "中国长三角与长江中下游夏热冬冷区（III类）",
      title_en: "China Yangtze Delta Zone III",
      jurisdiction_family: "CN",
      hemisphere_default: "northern",
      representative_cities: ["上海", "南京", "苏州"],
      source_standards: ["上海市城市规划管理技术规定"],
      solar: { standard_day: "dahan", required_hours: 2.0 },
    },
    {
      pack_id: "cn_south_subtropical",
      title_zh: "中国华南夏热冬暖与港澳可持续导则区（IV类）",
      title_en: "China South Subtropical Zone IV & HK SBD",
      jurisdiction_family: "CN",
      hemisphere_default: "northern",
      representative_cities: ["广州", "深圳", "香港"],
      source_standards: ["GB 50180-2018", "HK PNAP APP-152"],
      solar: { standard_day: "dongzhi", required_hours: 1.0 },
    },
    {
      pack_id: "cn_southwest_mountain",
      title_zh: "中国西南山地丘陵区（III/V类）",
      title_en: "China Southwest Mountain Zone III/V",
      jurisdiction_family: "CN",
      hemisphere_default: "northern",
      representative_cities: ["重庆", "成都", "贵阳"],
      source_standards: ["GB 50180-2018 城市居住区规划设计标准", "成都市规划管理技术规定"],
      solar: { standard_day: "dahan", required_hours: 2.0 },
    },
    {
      pack_id: "jp_bsa_slant_shadow",
      title_zh: "日本建筑基准法（斜线限制 + 日影规制 + 前面道路容积率）",
      title_en: "Japan Building Standards Act",
      jurisdiction_family: "JP",
      hemisphere_default: "northern",
      representative_cities: ["东京", "大阪", "横滨"],
      source_standards: ["Japan Building Standards Act Art. 52/56/56-2"],
      solar: { standard_day: "dongzhi", required_hours: 3.0 },
    },
    {
      pack_id: "sg_tropical_ura",
      title_zh: "新加坡与赤道热带高密区（URA LUSH / GnPR）",
      title_en: "Equatorial Tropical & Singapore URA",
      jurisdiction_family: "SG",
      hemisphere_default: "equatorial",
      representative_cities: ["新加坡", "吉隆坡", "雅加达"],
      source_standards: ["Singapore URA Development Control Handbooks"],
      solar: { standard_day: "equinox", required_hours: 2.0 },
    },
    {
      pack_id: "eu_continental_baunvo",
      title_zh: "欧洲大陆区（BauNVO / 0.4H Abstandsflächen / EN 17037）",
      title_en: "Continental Europe BauNVO & EN 17037",
      jurisdiction_family: "EU",
      hemisphere_default: "northern",
      representative_cities: ["柏林", "慕尼黑", "巴黎"],
      source_standards: ["German BauNVO & MBO §6", "EN 17037"],
      solar: { standard_day: "equinox", required_hours: 1.5 },
    },
    {
      pack_id: "uk_bre_daylight",
      title_zh: "英国与英联邦区（BRE BR 209 采光角）",
      title_en: "UK & Commonwealth BRE BR 209",
      jurisdiction_family: "UK",
      hemisphere_default: "northern",
      representative_cities: ["伦敦", "曼彻斯特", "爱丁堡"],
      source_standards: ["BRE BR 209 (2022)", "London Plan UGF"],
      solar: { standard_day: "equinox", required_hours: 2.0 },
    },
    {
      pack_id: "us_sky_exposure_fbc",
      title_zh: "北美区（NYC 天空暴露面 + Toronto 45°角平面 + FBC）",
      title_en: "North America NYC Sky Exposure Plane & FBC",
      jurisdiction_family: "US",
      hemisphere_default: "northern",
      representative_cities: ["纽约", "多伦多", "芝加哥"],
      source_standards: ["NYC Zoning Resolution", "Toronto Tall Building Guidelines"],
      solar: { standard_day: "equinox", required_hours: 2.0 },
    },
    {
      pack_id: "mena_arid_courtyard",
      title_zh: "中东与干旱炎热区（遮阴街谷 H/W + 西晒控制）",
      title_en: "Middle East & Arid Hot Courtyard/Canyon",
      jurisdiction_family: "MENA",
      hemisphere_default: "northern",
      representative_cities: ["迪拜", "利雅得", "阿布扎比"],
      source_standards: ["Abu Dhabi Estidama Pearl Rating System"],
      solar: { standard_day: "equinox", required_hours: 2.0 },
    },
    {
      pack_id: "sh_aus_latam_solar",
      title_zh: "南半球区（澳洲 NSW SEPP 65 + 圣保罗 PDE）",
      title_en: "Southern Hemisphere NSW SEPP 65 & São Paulo PDE",
      jurisdiction_family: "SH",
      hemisphere_default: "southern",
      representative_cities: ["悉尼", "墨尔本", "圣保罗"],
      source_standards: ["NSW SEPP 65 ADG", "São Paulo PDE"],
      solar: { standard_day: "winter_solstice_south", required_hours: 2.0 },
    },
  ];

  let activePackId = "cn_southwest_mountain";
  let contextOverrides = [];
  let draftConditions = null;
  let lockedConditions = null;
  let historyCount = 0;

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
        parcels: [{
          parcel_ref: "plot_l6a_01",
          plot_id: "101",
          name: "全球法规试验地块",
          source: "plots",
          area_m2: 10000,
          defaults: { max_height_m: 36, min_setback_m: 8, max_far: 2.2, max_density_pct: 30 },
          geometry: parcelGeom,
        }],
      });
    }
    if (p.endsWith("/harness-planning/rural-village/plans") && method === "GET") {
      return Response.json({ project_id: "qa", items: [], disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。" });
    }

    // ── L6-A Sunlight & Fire (Global Solar Day + Off-Site Non-Worsening + Fire Rescue Pad) ──
    if (p.endsWith("/harness-planning/sunlight-fire") && method === "POST") {
      const day = parsedBody?.standard_day || "winter_solstice_south";
      const hemisphere = day === "winter_solstice_south" ? "southern" : "northern";
      return Response.json({
        receipt_id: "rcpt_l6a_sf_01",
        operator_rev: "l6a-sunlight-fire.v2",
        analysis_crs: "EPSG:32648",
        status: "blocked",
        reason_code: "OFFSITE_SUNLIGHT_AND_FIRE_RESCUE_PAD_BLOCKED",
        site_latitude_deg: -33.87,
        hemisphere,
        standard_day: day,
        solar_declination_deg: 23.44,
        effective_window: "09:00-15:00",
        required_hours: 2.0,
        noon_solar_altitude_deg: 32.69,
        noon_shadow_factor: 1.56,
        old_city_relaxation_applied: Boolean(parsedBody?.is_old_city_renewal),
        sunlight: {
          status: "ok",
          passed_count: 2,
          blocked_count: 0,
          min_sunshine_hours: 2.75,
          buildings: [
            { building_id: "tower_a", name: "拟建高层A栋", height_m: 45, is_residential: true, sunshine_hours: 2.75, avg_sunshine_hours: 3.1, required_hours: 2.0, spacing_ratio: 1.4, dominant_blocker_id: null, status: "ok" },
          ],
          shadow_geojson: { type: "FeatureCollection", features: [{ type: "Feature", geometry: shadowPoly, properties: { layer: "sunlight_shadow", solar_time: "12:00" } }] },
        },
        offsite_sunlight: {
          status: "blocked",
          checked_count: 2,
          impacted_count: 2,
          blocked_count: 2,
          unverified_impacted_building_ids: ["ctx_b_01"],
          buildings: [
            {
              building_id: "ctx_b_01",
              name: "北邻现状住宅1#",
              sensitivity: "residential",
              use_verified: false,
              baseline_hours: 2.5,
              post_hours: 1.25,
              delta_hours: -1.25,
              required_hours: 2.0,
              standard_day_evaluated: day,
              violation_type: "NEWLY_SUBSTANDARD",
              status: "blocked",
            },
            {
              building_id: "ctx_b_02",
              name: "东邻老旧住宅2#",
              sensitivity: "residential",
              use_verified: true,
              baseline_hours: 1.6,
              post_hours: 1.1,
              delta_hours: -0.5,
              required_hours: 2.0,
              standard_day_evaluated: day,
              violation_type: "WORSENED_EXISTING_SUBSTANDARD",
              status: "blocked",
            },
          ],
        },
        fire_separation: {
          status: "ok",
          checked_pairs: 1,
          violation_count: 0,
          violations: [],
          conflict_geojson: { type: "FeatureCollection", features: [] },
        },
        fire_lane: {
          status: "ok",
          min_perimeter_clearance_m: 4.5,
          required_width_m: 4.0,
          turning_pad_required_m: 15,
          turning_pad_ok: true,
        },
        fire_rescue_pad: {
          status: "blocked",
          applicable_highrise_count: 2,
          passed_count: 1,
          blocked_count: 1,
          buildings: [
            { building_id: "tower_a", status: "ok", message: "20m×10m 登高操作场地净空达标" },
            { building_id: "tower_b", status: "blocked", reason_code: "FIRE_RESCUE_PAD_OBSTRUCTED", message: "登高操作场地进深不足 10m（GB 50016 §7.2.2）" },
          ],
          pad_geojson: { type: "FeatureCollection", features: [{ type: "Feature", geometry: padPoly, properties: { layer: "fire_rescue_pad", building_id: "tower_b", status: "blocked" } }] },
        },
        overlay_geojson: {
          type: "FeatureCollection",
          features: [
            { type: "Feature", geometry: shadowPoly, properties: { layer: "sunlight_shadow", building_id: "tower_a" } },
            { type: "Feature", geometry: padPoly, properties: { layer: "fire_rescue_pad", building_id: "tower_b", status: "blocked" } },
          ],
        },
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
    }

    // ── L6-A Context Building Sensitivity Override ──
    if (p.endsWith("/harness-planning/context-buildings/override") && method === "POST") {
      const incoming = Array.isArray(parsedBody?.overrides) ? parsedBody.overrides : [];
      for (const item of incoming) {
        const idx = contextOverrides.findIndex((o) => o.building_id === item.building_id);
        const rec = {
          building_id: item.building_id,
          sensitivity: item.sensitivity,
          verified_by: "human_ui",
          note: item.note || null,
          updated_at: "2026-12-25T10:00:00Z",
        };
        if (idx >= 0) contextOverrides[idx] = rec;
        else contextOverrides.push(rec);
      }
      return Response.json({
        project_id: "qa",
        context_overrides: [...contextOverrides],
        updated_count: incoming.length,
      });
    }

    // ── L6-A 12 Global Regulation Packs & Profile ──
    if (p.endsWith("/harness-planning/regulations/packs") && method === "GET") {
      return Response.json({
        project_id: "qa",
        active_pack_id: activePackId,
        recommended_pack_id: "cn_southwest_mountain",
        hemisphere: "northern",
        site_latitude_deg: 30.67,
        packs: GLOBAL_PACKS,
        custom_overrides: {},
      });
    }
    if (p.endsWith("/harness-planning/regulations/profile") && method === "POST") {
      activePackId = parsedBody?.pack_id || activePackId;
      return Response.json({
        project_id: "qa",
        pack_id: activePackId,
        custom_overrides: parsedBody?.custom_overrides || {},
        updated_at: "2026-12-25T10:01:00Z",
      });
    }
    if (p.endsWith("/harness-planning/regulations/evaluate") && method === "POST") {
      const pid = parsedBody?.pack_id || activePackId;
      const matched = GLOBAL_PACKS.find((x) => x.pack_id === pid);
      return Response.json({
        status: "blocked",
        reason_code: "GLOBAL_REGULATION_VIOLATIONS",
        pack_id: pid,
        pack_title_zh: matched?.title_zh || pid,
        receipt_id: "rcpt_l6a_reg_01",
        summary: {
          total_operators: 9,
          ok_count: 6,
          blocked_count: 2,
          insufficient_data_count: 1,
          not_applicable_count: 2,
        },
        operator_results: [
          {
            operator_id: "OP1_PIECEWISE_SETBACK",
            title: "分段退线与河道蓝线校核",
            status: "ok",
            applicable: true,
            reason_code: "OK",
            missing_inputs: [],
            metrics: { min_actual_setback_m: 8.4, required_setback_m: 6.0 },
          },
          {
            operator_id: "OP2_SLANT_SKY_EXPOSURE_PLANE",
            title: "道路/邻地/北侧斜线与天空暴露面",
            status: "blocked",
            applicable: true,
            reason_code: "SLANT_PLANE_EXCEEDED",
            message: "拟建高层顶部超出道路斜线 1.25H 限高包络 4.2m",
            missing_inputs: [],
            metrics: { max_intrusion_m: 4.2, road_slant_slope: 1.25 },
          },
          {
            operator_id: "OP3_PROPORTIONAL_SEPARATION_ABSTAND",
            title: "比例间距与隐私分级控制",
            status: "ok",
            applicable: true,
            reason_code: "OK",
            missing_inputs: [],
            metrics: { min_clearance_m: 18.5 },
          },
          {
            operator_id: "OP4_FACADE_WIDTH_AND_PERMEABILITY",
            title: "连续面宽与建筑通透率",
            status: "ok",
            applicable: true,
            reason_code: "OK",
            missing_inputs: [],
            metrics: { max_facade_width_m: 48.0, permeability_pct: 28.5 },
          },
          {
            operator_id: "OP5_BUILD_TO_ZONE_FRONTAGE",
            title: "形态控规贴线率 (Build-to-Zone)",
            status: "ok",
            applicable: false,
            reason_code: "NOT_APPLICABLE",
            message: "日本建筑基准法规则包未启用北美 FBC 贴线率强制条款",
            missing_inputs: [],
            metrics: {},
          },
          {
            operator_id: "OP6_TOWER_COVERAGE_AND_ROAD_FAR",
            title: "塔楼覆盖率与前面道路容积率折算",
            status: "ok",
            applicable: true,
            reason_code: "OK",
            missing_inputs: [],
            metrics: { front_road_width_m: parsedBody?.front_road_width_m ?? 12.0, effective_road_far: 4.8 },
          },
          {
            operator_id: "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN",
            title: "用地红线外日影等时线与开放空间日照",
            status: "blocked",
            applicable: true,
            reason_code: "SHADOW_ISOCHRONE_5M_EXCEEDED",
            message: "红线外 5m 处冬至连续日影 4.5h 超过限值 4.0h",
            missing_inputs: [],
            metrics: { max_shadow_hours_5m: 4.5, limit_5m_h: 4.0 },
          },
          {
            operator_id: "OP8_BIOTOPE_GNPR_AND_GFA_EXEMPTION_BONUS",
            title: "生态绿化系数 (BAF/GnPR) 与豁免奖励",
            status: "insufficient_data",
            applicable: true,
            reason_code: "MISSING_SURFACE_AREAS",
            message: "未提供分类下垫面面积表，按诚实原则标为数据不足",
            missing_inputs: ["surface_areas_m2"],
            metrics: { baf_score: null },
          },
          {
            operator_id: "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY",
            title: "气候街谷/骑楼通廊与山地边坡退距",
            status: "ok",
            applicable: false,
            reason_code: "NOT_APPLICABLE",
            message: "当前法系规则包未配置干热街谷/骑楼或山地边坡条款",
            missing_inputs: [],
            metrics: {},
          },
        ],
        overlay_geojson: {
          type: "FeatureCollection",
          features: [
            { type: "Feature", geometry: shadowPoly, properties: { layer: "op7_shadow_isochrone", operator_id: "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN" } },
          ],
        },
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
    }

    // ── L6-A Human-Only Local 《规划条件》 Extraction + Lock / Unlock Ledger ──
    if (p.endsWith("/harness-planning/conditions") && method === "GET") {
      return Response.json({
        project_id: "qa",
        locked: lockedConditions,
        latest_draft: draftConditions,
        history_count: historyCount,
        context_overrides: [...contextOverrides],
      });
    }
    if (p.endsWith("/harness-planning/conditions/extract") && method === "POST") {
      const extractedConds = {
        landuse_code: "R21",
        max_far: 2.2,
        min_far: null,
        max_density_pct: 30,
        min_green_ratio_pct: 35,
        max_height_m: 36,
        min_setback_m: 8,
        parking_per_100m2: 1.2,
      };
      const provenance = [
        {
          field: "max_far",
          raw_match: "容积率不大于2.2",
          value: 2.2,
          unit: null,
          material_id: "mat_cond_01",
          material_name: "天府片区规划条件通知书.docx",
          block_number: 3,
          char_start: 14,
          char_end: 23,
          excerpt: "本地块用地性质为二类城镇住宅用地（R21），容积率不大于2.2，建筑密度≤30%，绿地率≥35%。",
        },
        {
          field: "max_height_m",
          raw_match: "建筑限高36米",
          value: 36,
          unit: "m",
          material_id: "mat_cond_01",
          material_name: "天府片区规划条件通知书.docx",
          block_number: 4,
          char_start: 0,
          char_end: 7,
          excerpt: "建筑限高36米，临城市支路建筑退线距离不少于8米，机动车配建1.2个/100㎡。",
        },
      ];
      draftConditions = {
        revision: 1,
        status: "draft",
        conditions: extractedConds,
        provenance,
        conditions_digest: "d4af71c000112233445566778899aabb",
        locked_by: null,
        note: null,
        created_at: "2026-12-25T10:02:00Z",
      };
      historyCount += 1;
      return Response.json({
        project_id: "qa",
        status: "ok",
        outbound_bytes: 0,
        scanned_materials: 2,
        matched_field_count: 7,
        conditions: extractedConds,
        provenance,
        draft: draftConditions,
        disclaimer: "程序校核提示，不构成法定合规审查或工程审批结论。",
      });
    }
    if (p.endsWith("/harness-planning/conditions/lock") && method === "POST") {
      lockedConditions = {
        revision: 2,
        status: "locked",
        conditions: parsedBody?.conditions || {},
        provenance: Array.isArray(parsedBody?.provenance) ? parsedBody.provenance : [],
        conditions_digest: "10ck3d0000112233445566778899aabb",
        locked_by: "human_ui",
        note: parsedBody?.note || null,
        created_at: "2026-12-25T10:03:00Z",
      };
      historyCount += 1;
      return Response.json({
        project_id: "qa",
        record: lockedConditions,
        locked: lockedConditions,
        latest_draft: draftConditions,
      });
    }
    if (p.endsWith("/harness-planning/conditions/unlock") && method === "POST") {
      lockedConditions = null;
      historyCount += 1;
      return Response.json({
        project_id: "qa",
        status: "unlocked",
        locked: null,
        latest_draft: draftConditions,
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
      project_version: 5,
      fit_source: "boundary",
      fit_revision: "a".repeat(32),
      fit_bbox: [104.08, 30.665, 104.09, 30.675],
    },
  });

  function L6AWorkstationTestHarness() {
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

  createRoot(document.getElementById("root")).render(React.createElement(L6AWorkstationTestHarness));
}

async function inspect() {
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const wait = async (fn, why) => {
    for (let i = 0; i < 160; i++) {
      const v = fn();
      if (v) return v;
      await delay(40);
    }
    throw Error(why + " | text=" + document.body.innerText.slice(0, 500));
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

  // ── 1. Zero unsolicited L6-A network calls on default `r0` ──
  await wait(() => btn("方案推演") && !btn("方案推演").disabled, "map ready");
  btn("方案推演").click();
  await wait(() => panel(), "open panel on default r0");
  await delay(140);
  checks.noUnsolicitedL6AOnDefaultR0 = !window.qa.calls.some(
    (c) =>
      c.includes("/harness-planning/regulations") ||
      c.includes("/harness-planning/conditions") ||
      c.includes("/harness-planning/context-buildings") ||
      c.includes("/harness-planning/sunlight-fire"),
  );

  // ── 2. Sunlight & Fire Tab: Global Solar Day + Off-Site Non-Worsening + Sensitivity Tagger + Fire Rescue Pad ──
  window.qa.store.getState().requestOpenHarness("solvers", "sunlight_fire");
  await wait(() => byTestId("planning-solvers-pane") && byTestId("solver-panel-sunlight-fire"), "open sunlight_fire tab");
  await delay(100);
  checks.noLazyGlobalCallsBeforeFifthTab = !window.qa.calls.some(
    (c) => c.includes("/harness-planning/regulations") || c.includes("/harness-planning/conditions"),
  );

  const daySel = await wait(() => byAria("日照节气标准"), "global solar day selector");
  const dayOptionValues = [...daySel.options].map((o) => o.value);
  checks.globalSolarDayOptionsPresent =
    dayOptionValues.includes("dahan") &&
    dayOptionValues.includes("dongzhi") &&
    dayOptionValues.includes("winter_solstice_south") &&
    dayOptionValues.includes("equinox");

  setVal(daySel, "winter_solstice_south");
  await delay(30);

  const conservativeBtn = btn("保守底线");
  const verifyUseBtn = btn("强制核实");
  const defaultWasConservative = Boolean(conservativeBtn && conservativeBtn.getAttribute("aria-pressed") === "true");
  verifyUseBtn.click();
  await wait(() => btn("强制核实")?.getAttribute("aria-pressed") === "true", "untagged policy toggled to require_verified_use");
  checks.untaggedPolicyToggled = defaultWasConservative && btn("强制核实")?.getAttribute("aria-pressed") === "true";

  byAria("运行日照与消防校核").click();
  await wait(
    () =>
      byTestId("sunlight-fire-result") &&
      byTestId("offsite-sunlight-card") &&
      byTestId("fire-rescue-pad-card"),
    "sunlight-fire L6-A cards rendered",
  );

  const sfReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-planning/sunlight-fire") && x.method === "POST");
  checks.sunlightFireRequestPayloadValid = Boolean(
    sfReq &&
      sfReq.body.project_id === "qa" &&
      sfReq.body.standard_day === "winter_solstice_south" &&
      sfReq.body.untagged_context_policy === "require_verified_use" &&
      sfReq.body.check_offsite_impact === true &&
      sfReq.body.check_fire_rescue_pad === true,
  );

  const offsiteText = byTestId("offsite-sunlight-card").textContent || "";
  checks.offsiteDiffTableRendered =
    offsiteText.includes("北邻现状住宅1#") &&
    offsiteText.includes("东邻老旧住宅2#") &&
    offsiteText.includes("2.50h → 1.25h") &&
    offsiteText.includes("1.60h → 1.10h") &&
    offsiteText.includes("疑似住宅（待核）") &&
    offsiteText.includes("新增跌破法定日照标准") &&
    offsiteText.includes("恶化既有不达标建筑日照");

  const padText = byTestId("fire-rescue-pad-card").textContent || "";
  checks.fireRescuePadCardRendered =
    padText.includes("GB 50016 §7.2") &&
    padText.includes("2 栋") &&
    padText.includes("tower_a") &&
    padText.includes("tower_b");

  // Context building sensitivity override tagger
  const sensSel = await wait(() => byAria("客体建筑 ctx_b_01 用途分类"), "context sensitivity select");
  setVal(sensSel, "commercial_exempt");
  await wait(
    () =>
      window.qa.payloads.some((x) => x.path.endsWith("/harness-planning/context-buildings/override")) &&
      (panel()?.textContent || "").includes("已标注 ctx_b_01") &&
      !(byTestId("offsite-sunlight-card")?.textContent || "").includes("疑似住宅（待核）"),
    "context building override persisted & UI updated",
  );
  const ovReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-planning/context-buildings/override") && x.method === "POST");
  checks.contextBuildingSensitivityOverrideDispatched = Boolean(
    ovReq &&
      ovReq.body.project_id === "qa" &&
      Array.isArray(ovReq.body.overrides) &&
      ovReq.body.overrides.length === 1 &&
      ovReq.body.overrides[0].building_id === "ctx_b_01" &&
      ovReq.body.overrides[0].sensitivity === "commercial_exempt",
  );

  // ── 3. 5th WAI-ARIA Tab (全球法规与规划条件) — 12 Global Packs & OP1–OP9 Audit ──
  const tablist = document.querySelector('[role="tablist"][aria-label="专业求解器模块"]');
  const tabs = tablist ? [...tablist.querySelectorAll('[role="tab"]')] : [];
  const fifthTab = byTestId("solver-tab-global-regulations");
  const fiveTabsValid =
    tabs.length === 5 &&
    Boolean(fifthTab) &&
    tabs[4] === fifthTab &&
    fifthTab.textContent.trim() === "全球法规与规划条件";

  fifthTab.click();
  const fifthPanel = await wait(() => byTestId("solver-panel-global-regulations"), "5th tabpanel mounted");
  checks.fiveWaiAriaTabsPresent =
    fiveTabsValid &&
    fifthTab.getAttribute("aria-selected") === "true" &&
    fifthPanel.getAttribute("role") === "tabpanel" &&
    fifthPanel.getAttribute("aria-labelledby") === "solver-tab-global_regulations";

  // Verify lazy GET packs (12 packs + recommended badge) & GET conditions
  const packSel = await wait(() => {
    const sel = byTestId("global-regulation-pack-select");
    return sel && sel.options.length === 12 ? sel : null;
  }, "12 global regulation packs lazily loaded");
  await wait(
    () =>
      window.qa.calls.some((c) => c === "GET /api/v1/harness-planning/regulations/packs") &&
      window.qa.calls.some((c) => c === "GET /api/v1/harness-planning/conditions"),
    "lazy packs and conditions GET calls completed",
  );
  const expected12Packs = [
    "cn_northeast_severe_cold",
    "cn_north_cold",
    "cn_east_yangtze",
    "cn_south_subtropical",
    "cn_southwest_mountain",
    "jp_bsa_slant_shadow",
    "sg_tropical_ura",
    "eu_continental_baunvo",
    "uk_bre_daylight",
    "us_sky_exposure_fbc",
    "mena_arid_courtyard",
    "sh_aus_latam_solar",
  ];
  const renderedPackIds = [...packSel.options].map((o) => o.value);
  checks.lazyGlobalMetaLoadedWith12Packs =
    renderedPackIds.length === 12 &&
    expected12Packs.every((id) => renderedPackIds.includes(id)) &&
    packSel.value === "cn_southwest_mountain" &&
    (fifthPanel.textContent || "").includes("推荐：") &&
    (byTestId("planning-conditions-ledger-card")?.textContent || "").includes("已人工标注周边客体建筑用途 1 栋");

  // Select jp_bsa_slant_shadow & save profile
  setVal(packSel, "jp_bsa_slant_shadow");
  await delay(30);
  const saveProfileBtn = await wait(() => {
    const el = byTestId("save-regulation-profile-btn");
    return el && !el.disabled ? el : null;
  }, "save regulation profile button enabled");
  saveProfileBtn.click();
  await wait(
    () =>
      window.qa.payloads.some((x) => x.path.endsWith("/harness-planning/regulations/profile")) &&
      (panel()?.textContent || "").includes("已保存当前工程适用规则包"),
    "regulation profile saved",
  );
  const profReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-planning/regulations/profile") && x.method === "POST");
  checks.globalPackProfileSaved = Boolean(
    profReq && profReq.body.project_id === "qa" && profReq.body.pack_id === "jp_bsa_slant_shadow",
  );

  // Run OP1–OP9 evaluation & verify payload hygiene + all 9 operator cards & badges
  const roadInput = byAria("临街道路宽度");
  if (roadInput) setVal(roadInput, "12");
  await delay(30);
  const evalBtn = await wait(() => {
    const el = byTestId("run-global-regulations-btn");
    return el && !el.disabled ? el : null;
  }, "run global regulations button enabled");
  evalBtn.click();
  const opCards = await wait(
    () => {
      const list = byTestId("global-operator-cards");
      return list && list.querySelectorAll("li").length === 9 ? list : null;
    },
    "OP1-OP9 operator cards rendered",
  );

  const evalReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-planning/regulations/evaluate") && x.method === "POST");
  checks.globalEvalPayloadCleanNoForbiddenKeys = Boolean(
    evalReq &&
      evalReq.body.project_id === "qa" &&
      evalReq.body.pack_id === "jp_bsa_slant_shadow" &&
      evalReq.body.front_road_width_m === 12 &&
      !("parcels" in evalReq.body) &&
      !("include_workspace_context" in evalReq.body),
  );

  const expectedOpIds = [
    "OP1_PIECEWISE_SETBACK",
    "OP2_SLANT_SKY_EXPOSURE_PLANE",
    "OP3_PROPORTIONAL_SEPARATION_ABSTAND",
    "OP4_FACADE_WIDTH_AND_PERMEABILITY",
    "OP5_BUILD_TO_ZONE_FRONTAGE",
    "OP6_TOWER_COVERAGE_AND_ROAD_FAR",
    "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN",
    "OP8_BIOTOPE_GNPR_AND_GFA_EXEMPTION_BONUS",
    "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY",
  ];
  const opCardsText = opCards.textContent || "";
  checks.globalOperatorsOp1ToOp9Rendered =
    opCards.querySelectorAll("li").length === 9 &&
    expectedOpIds.every((id) => opCardsText.includes(id)) &&
    opCardsText.includes("通过") &&
    opCardsText.includes("阻断/违规") &&
    opCardsText.includes("数据不足") &&
    opCardsText.includes("缺失输入：surface_areas_m2") &&
    opCardsText.includes("本法系不适用");

  // ── 4. Human-Only Local 《规划条件》 Extraction + Lock / Unlock Lifecycle ──
  const unlockBeforeLock = byTestId("unlock-planning-conditions-btn");
  const unlockInitiallyDisabled = Boolean(unlockBeforeLock && unlockBeforeLock.disabled === true);

  const extractBtn = await wait(() => {
    const el = byTestId("extract-conditions-draft-btn");
    return el && !el.disabled ? el : null;
  }, "extract conditions button enabled");
  extractBtn.click();
  await wait(
    () =>
      window.qa.payloads.some((x) => x.path.endsWith("/harness-planning/conditions/extract")) &&
      Boolean(byTestId("conditions-provenance-list")) &&
      (panel()?.textContent || "").includes("0 B") &&
      (byTestId("conditions-lock-badge")?.textContent || "").trim() === "待人工审定草案",
    "local zero-outbound extraction rendered draft, form, and provenance",
  );
  const provText = byTestId("conditions-provenance-list").textContent || "";
  checks.conditionsExtractZeroOutboundAndPopulated =
    unlockInitiallyDisabled &&
    (panel()?.textContent || "").includes("0 B") &&
    (panel()?.textContent || "").includes("本地零外发") &&
    byAria("用地性质代码")?.value === "R21" &&
    byAria("容积率上限")?.value === "2.2" &&
    byAria("建筑密度上限")?.value === "30" &&
    byAria("绿地率下限")?.value === "35" &&
    byAria("建筑限高")?.value === "36" &&
    byAria("退线距离下限")?.value === "8" &&
    byAria("车位配建标准")?.value === "1.2" &&
    provText.includes("天府片区规划条件通知书.docx") &&
    provText.includes("容积率不大于2.2") &&
    byTestId("unlock-planning-conditions-btn")?.disabled === true;

  // Fill optional review note and human-lock
  const noteInput = byAria("人工审定备注");
  setVal(noteInput, "核对规划条件通知书（2026年第12号）后人工锁定");
  await delay(30);
  const lockBtn = await wait(() => {
    const el = byTestId("lock-planning-conditions-btn");
    return el && !el.disabled ? el : null;
  }, "lock planning conditions button enabled");
  lockBtn.click();
  await wait(
    () =>
      window.qa.payloads.some((x) => x.path.endsWith("/harness-planning/conditions/lock")) &&
      (byTestId("conditions-lock-badge")?.textContent || "").trim() === "已锁定生效" &&
      byTestId("unlock-planning-conditions-btn")?.disabled === false,
    "conditions locked badge updated and unlock button enabled",
  );
  const lockReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-planning/conditions/lock") && x.method === "POST");
  const ledgerTextAfterLock = byTestId("planning-conditions-ledger-card")?.textContent || "";
  checks.conditionsLockedHumanOnly = Boolean(
    lockReq &&
      lockReq.body.project_id === "qa" &&
      lockReq.body.conditions?.landuse_code === "R21" &&
      lockReq.body.conditions?.max_far === 2.2 &&
      lockReq.body.note === "核对规划条件通知书（2026年第12号）后人工锁定" &&
      Array.isArray(lockReq.body.provenance) &&
      lockReq.body.provenance.length === 2 &&
      (byTestId("conditions-lock-badge")?.textContent || "").trim() === "已锁定生效" &&
      ledgerTextAfterLock.includes("生效版本 v2") &&
      ledgerTextAfterLock.includes("human_ui") &&
      byTestId("unlock-planning-conditions-btn")?.disabled === false,
  );

  // Human-only unlock
  byTestId("unlock-planning-conditions-btn").click();
  await wait(
    () =>
      window.qa.payloads.some((x) => x.path.endsWith("/harness-planning/conditions/unlock")) &&
      (byTestId("conditions-lock-badge")?.textContent || "").trim() !== "已锁定生效" &&
      byTestId("unlock-planning-conditions-btn")?.disabled === true,
    "conditions unlocked cleanly",
  );
  const unlockReq = window.qa.payloads.find((x) => x.path.endsWith("/harness-planning/conditions/unlock") && x.method === "POST");
  checks.conditionsUnlockedHumanOnly = Boolean(
    unlockReq &&
      unlockReq.body.project_id === "qa" &&
      (panel()?.textContent || "").includes("已解除规划条件锁定") &&
      (byTestId("conditions-lock-badge")?.textContent || "").trim() === "待人工审定草案" &&
      byTestId("unlock-planning-conditions-btn")?.disabled === true,
  );

  // ── 5. Map Canvas Intact & Zero Renderer Page Errors ──
  checks.mapCanvasIntact = Boolean(document.querySelector(".maplibregl-canvas"));
  checks.zeroPageErrors = window.qa.pageErrors.length === 0;

  return checks;
}

async function main() {
  const { build } = await import(pathToFileURL(path.join(frontend, "node_modules/vite/dist/node/index.js")));
  const entry = path.join(frontend, "harness-l6a-entry.tsx").replaceAll("\\", "/");
  const code =
    'import React from "react";import {createRoot} from "react-dom/client";' +
    'import {SpatialMap3D} from "./src/components/SpatialMap3D";' +
    'import {FloatingSidebar} from "./src/components/shell/FloatingSidebar";' +
    'import {useStudioStore} from "./src/store/useStudioStore";' +
    "(" + fixture.toString() + ")()";
  const { output } = await build({
    root: frontend, configFile: false, envFile: false, publicDir: false, logLevel: "error",
    cacheDir: path.join(scratch, "vite"),
    plugins: [{ name: "test-l6a", resolveId: (id) => (id === entry ? entry : null), load: (id) => (id === entry ? code : null) }],
    build: { write: false, minify: false, rollupOptions: { input: entry, output: { inlineDynamicImports: true } } },
  });
  const ses = session.fromPartition("l6a-offline");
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
  result.zeroConsoleErrors = consoleErrors.length === 0;
  result.zeroRenderCrashes = !renderCrashed;
  console.log("l6a_global_statutory_workstation:", JSON.stringify(result));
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
