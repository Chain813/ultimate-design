// Offline Full-Stack Electron + Real Python FastAPI Sidecar E2E Test for L6-D
// Dynamic Spatiotemporal Urban Health Check Workstation.
//
// Invariants Verified:
// 1. 100% offline isolated temporary `UD_USER_DATA_DIR` with seeded local project (`workspace.duckdb`
//    containing boundary, plots, buildings, roads around Chengdu) and real FastAPI sidecar
//    (`desktop/backend/main.py`) serving the real production `desktop/frontend/dist` bundle inside
//    real Electron 35+.
// 2. Zero external network requests (enforced by Electron `ses.webRequest.onBeforeRequest`).
// 3. Zero Electron 35+ single-arg `console-message` errors (filtering ONLY Chromium's benign
//    `ResizeObserver loop completed with undelivered notifications.`), zero `pageerror` /
//    `unhandledrejection` errors, and zero renderer crashes.
// 4. Default SP2 Preservation + Segmented Switch to Dynamic Urban Health Check:
//    - Survey/Diagnosis workspace defaults to `S2 静态现状诊断` (`diag-tab-static-s2`) with zero
//      unsolicited `/api/v1/harness-health/` traffic before switching.
//    - Switching to `diag-tab-dynamic-health` loads `health-scorecard-card` read-only (`0 / 4`
//      completed initially) WITHOUT creating `harness-proposals.duckdb` on disk.
// 5. All 4 Dynamic Urban Health Check Cards + Consolidated 2025 Scorecard:
//    - Card 1 Multimodal Transit Isochrone: empty-feed C3 `数据不足` (`MISSING_TRANSIT_SCHEDULE`,
//      `persisted=false`, still no `harness-proposals.duckdb`) -> JSON rail+bus schedule upload ->
//      peak vs off-peak isochrone run (`status="ok"`, 15/30/45-min areas, 800m rail coverage,
//      peak/off-peak contrast, `transit_isochrone` + `transit_stop` overlay & toggle).
//    - Card 2 Age-Structured Gaussian E2SFCA: 200 age-0-6 children + 60-seat kindergarten within
//      400m -> `blocked`, overloaded `kg_01`, `supply_demand_ratio=0.3`,
//      `additional_capacity_needed=140`, `facility_overloaded` + `e2sfca_deficit` overlay.
//    - Card 3 Diurnal Vitality Tidal & Zero-PII Guard: client-side UI PII rejection (`phone`)
//      rendering `PII_COLUMN_FORBIDDEN` in `health-vitality-error` with zero leaked network calls,
//      PLUS direct Node backend HTTP 400 `PII_COLUMN_FORBIDDEN` probe with `imsi` -> valid
//      aggregated multi-period records (`morning_peak`, `midday`, `night`) -> `status="ok"`,
//      district typology, tidal amplitude, night retention %, entropy, `vitality_tidal_zone` overlay.
//    - Card 4 Multi-Epoch Historical Morphology Evolution: save 1995 & 2025 building+road epochs ->
//      verify stored list -> run evolution (`status="ok"`, `historic_fabric_survival_pct`,
//      `demolition_rate_pct`, `mean_footprint_coarsening_ratio`, `epoch_persisted` +
//      `epoch_demolished` + `epoch_newly_built` overlay).
//    - Consolidated 2025 Scorecard: refresh `4 / 4` -> save receipt into `harness-proposals.duckdb`
//      -> reload read-only `GET /scorecard` with 0-byte SHA-256 unchanged on `harness-proposals.duckdb`.
// 6. Hard Final Checks:
//    - Figure Gallery contains all 4 L6-D auto-generated figures (`has_svg === true`).
//    - Delivery Dossier includes `urban_health_check_summary` (read-only, 0-byte DB mutation).
//    - `workspace.duckdb` SHA-256 is 0-byte identical before & after the entire E2E run.
//    - Clean child-process & temporary directory teardown in `finally`.
"use strict";

const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");
const { spawn, spawnSync, execSync } = require("node:child_process");

const repoRoot = path.resolve(__dirname, "../..");
const frontendDir = path.join(repoRoot, "desktop", "frontend");
const distIndexPath = path.join(frontendDir, "dist", "index.html");
const pythonExe =
  process.env.UD_TEST_PYTHON ||
  (process.platform === "win32"
    ? path.join(repoRoot, ".venv", "Scripts", "python.exe")
    : path.join(repoRoot, ".venv", "bin", "python"));

const PROJECT_ID = "l6d_e2e_site";

const SEED_PYTHON_SCRIPT = `
import hashlib
import json
import os
import sys
from pathlib import Path
from shapely.geometry import LineString, Point, box
from desktop.backend.harness_r0 import spatial
from src.core import spatial_engine_v2 as sv2

user_data_dir = Path(sys.argv[1])
project_id = sys.argv[2]
fixtures_out = Path(sys.argv[3])

os.environ["UD_USER_DATA_DIR"] = str(user_data_dir)
projects_root = user_data_dir / "projects"

# Chengdu anchor (104.0665E, 30.5728N)
LON0, LAT0 = 104.0665, 30.5728

def rect(x0, y0, x1, y1):
    p = spatial._plane("EPSG:4326", Point(LON0, LAT0))
    o = p.project(Point(LON0, LAT0))
    return p.output(box(o.x + x0, o.y + y0, o.x + x1, o.y + y1))

def line(coords_m):
    p = spatial._plane("EPSG:4326", Point(LON0, LAT0))
    o = p.project(Point(LON0, LAT0))
    return p.output(LineString([(o.x + dx, o.y + dy) for dx, dy in coords_m]))

def pt(dx, dy):
    p = spatial._plane("EPSG:4326", Point(LON0, LAT0))
    o = p.project(Point(LON0, LAT0))
    return p.output(Point(o.x + dx, o.y + dy))

def lonlat(dx, dy):
    g = pt(dx, dy)
    return [round(float(g["coordinates"][0]), 7), round(float(g["coordinates"][1]), 7)]

engine = sv2.SpatialEngineV2(projects_root)
engine.create_project(project_id, name="L6D动态城乡体检端到端测试项目", city="成都", clone_default=False)
engine.switch_project(project_id)

db = engine._get_connection(project_id)
parcel_gj = rect(0.0, 0.0, 120.0, 120.0)
bldg1_gj = rect(15.0, 15.0, 45.0, 40.0)
bldg2_gj = rect(65.0, 65.0, 100.0, 95.0)
road1_gj = line([(0.0, 60.0), (4000.0, 60.0)])
road2_gj = line([(60.0, -200.0), (60.0, 400.0)])
road3_gj = line([(1250.0, -300.0), (1250.0, 2100.0)])
road4_gj = line([(2450.0, -400.0), (2450.0, 600.0)])
road5_gj = line([(3650.0, -400.0), (3650.0, 600.0)])
road6_gj = line([(850.0, 950.0), (1650.0, 950.0)])
road7_gj = line([(850.0, 1850.0), (1650.0, 1850.0)])

db.execute(
    "INSERT INTO boundary VALUES (1, 'L6D测试红线', 14400.0, 104.066, 30.572, 104.068, 30.574, ST_GeomFromGeoJSON(?))",
    [json.dumps(parcel_gj)],
)
db.execute(
    "INSERT INTO plots VALUES (101, '核心街区101', 14400.0, 104.066, 30.572, 104.068, 30.574, ST_GeomFromGeoJSON(?))",
    [json.dumps(parcel_gj)],
)
db.execute(
    """
    INSERT INTO buildings VALUES
        (1, 6.0, 18.0, FALSE, 'normal', '', '', 750.0, 104.066, 30.572, 104.067, 30.573, ST_GeomFromGeoJSON(?)),
        (2, 8.0, 24.0, FALSE, 'normal', '', '', 1050.0, 104.067, 30.573, 104.068, 30.574, ST_GeomFromGeoJSON(?))
    """,
    [json.dumps(bldg1_gj), json.dumps(bldg2_gj)],
)
db.execute(
    """
    INSERT INTO roads VALUES
        (1, 'osm_l6d_r1', '测试中轴大街', 'secondary', 2, '次干路', 4000.0, 104.066, 30.572, 104.109, 30.574, ST_GeomFromGeoJSON(?)),
        (2, 'osm_l6d_r2', '测试南北支路', 'residential', 3, '支路', 600.0, 104.066, 30.570, 104.068, 30.577, ST_GeomFromGeoJSON(?)),
        (3, 'osm_l6d_r3', '东门接驳干道', 'secondary', 2, '次干路', 2400.0, 104.079, 30.570, 104.081, 30.592, ST_GeomFromGeoJSON(?)),
        (4, 'osm_l6d_r4', '高新商务纵路', 'secondary', 2, '次干路', 1000.0, 104.091, 30.569, 104.093, 30.579, ST_GeomFromGeoJSON(?)),
        (5, 'osm_l6d_r5', '科学城纵路', 'secondary', 2, '次干路', 1000.0, 104.104, 30.569, 104.106, 30.579, ST_GeomFromGeoJSON(?)),
        (6, 'osm_l6d_r6', '社区北站横路', 'residential', 3, '支路', 800.0, 104.075, 30.581, 104.084, 30.582, ST_GeomFromGeoJSON(?)),
        (7, 'osm_l6d_r7', '湿地公园横路', 'residential', 3, '支路', 800.0, 104.075, 30.589, 104.084, 30.590, ST_GeomFromGeoJSON(?))
    """,
    [
        json.dumps(road1_gj),
        json.dumps(road2_gj),
        json.dumps(road3_gj),
        json.dumps(road4_gj),
        json.dumps(road5_gj),
        json.dumps(road6_gj),
        json.dumps(road7_gj),
    ],
)
# Populate minimal valid rows in auxiliary tables so SpatialEngineV2 startup never mutates empty schemas
db.execute(
    "INSERT INTO landuse VALUES (1, 1, 'R2', 'R2', '#facc15', 14400.0, 104.066, 30.572, 104.068, 30.574, ST_GeomFromGeoJSON(?))",
    [json.dumps(parcel_gj)],
)
db.execute(
    "INSERT INTO rails VALUES (1, 'rl_l6d_1', '地铁1号线走廊', 'rail', 104.066, 30.572, 104.071, 30.574, ST_GeomFromGeoJSON(?))",
    [json.dumps(line([(0.0, 110.0), (400.0, 110.0)]))],
)
db.execute(
    "INSERT INTO water VALUES (1, '社区景观水体', 'water', 104.066, 30.572, 104.067, 30.574, ST_GeomFromGeoJSON(?))",
    [json.dumps(rect(5.0, 95.0, 18.0, 110.0))],
)
db.execute(
    "INSERT INTO poi VALUES (1, '社区便民点', 'retail', '测试大街1号', 104.067, 30.573, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(50.0, 50.0))],
)
db.execute(
    "INSERT INTO traffic VALUES (1, '中轴路口', 'node', 480.0, 0.28, 104.067, 30.573, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(60.0, 60.0))],
)
db.execute(
    "INSERT INTO gvi VALUES (1, 22.0, 40.0, 26.0, 12.0, 16.0, 104.067, 30.573, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(45.0, 60.0))],
)
db.execute(
    "INSERT INTO nlp VALUES (1, 0.76, '活力', 'survey', '白天商业活跃夜间偏冷清', 104.067, 30.573, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(55.0, 60.0))],
)

engine.ensure_project_initialized(project_id)
engine.build_fused_plots_table(project_id)
db.execute("CHECKPOINT")
engine._connections.pop(project_id).close()

ws_path = projects_root / project_id / "workspace.duckdb"
ws_sha = hashlib.sha256(ws_path.read_bytes()).hexdigest()

# 1. Card 1 Transit Network JSON: rail + feeder bus with strong peak vs off-peak headway contrast
r0 = lonlat(50.0, 50.0)
r1 = lonlat(1250.0, 50.0)
r2 = lonlat(2450.0, 50.0)
r3 = lonlat(3650.0, 50.0)
b1 = lonlat(1250.0, 950.0)
b2 = lonlat(1250.0, 1850.0)

transit_network = {
    "stops": [
        {"stop_id": "R0", "name": "核心枢纽站", "lon": r0[0], "lat": r0[1], "mode": "rail"},
        {"stop_id": "R1", "name": "东门换乘站", "lon": r1[0], "lat": r1[1], "mode": "rail"},
        {"stop_id": "R2", "name": "高新商务站", "lon": r2[0], "lat": r2[1], "mode": "rail"},
        {"stop_id": "R3", "name": "科学城总站", "lon": r3[0], "lat": r3[1], "mode": "rail"},
        {"stop_id": "B1", "name": "社区接驳北站", "lon": b1[0], "lat": b1[1], "mode": "bus"},
        {"stop_id": "B2", "name": "湿地公园公交站", "lon": b2[0], "lat": b2[1], "mode": "bus"},
    ],
    "lines": [
        {
            "line_id": "L1_RAIL",
            "name": "地铁1号线",
            "mode": "rail",
            "stop_sequence": ["R0", "R1", "R2", "R3"],
            "segment_minutes": [6.0, 6.0, 6.0],
            "peak_headway_min": 4.0,
            "offpeak_headway_min": 40.0,
        },
        {
            "line_id": "B1_FEEDER",
            "name": "接驳公交101路",
            "mode": "bus",
            "stop_sequence": ["R1", "B1", "B2"],
            "segment_minutes": [5.0, 5.0],
            "peak_headway_min": 6.0,
            "offpeak_headway_min": 44.0,
        },
    ],
}

# 2. Card 2 Age-Structured Gaussian E2SFCA: 200 age-0-6 children + overloaded 60-seat kindergarten within 400m
e2sfca_demand_zones = [
    {
        "zone_id": "plot_101",
        "geometry": parcel_gj,
        "pop_total": 2500,
        "age_0_6_pct": 8.0,  # 200 age-0-6 children -> 200 seats required
    }
]
e2sfca_facilities = [
    {
        "facility_id": "kg_01",
        "name": "中心社区幼儿园",
        "category": "kindergarten",
        "geometry": pt(300.0, 60.0),  # 240m along road from centroid (60, 60) -> < 400m
        "seats": 60,  # supply_demand_ratio = 60 / 200 = 0.3, additional_capacity_needed = 140
    }
]

# 3. Card 3 Vitality Tidal: PII-tainted payload & clean aggregated multi-period records
vitality_pii_phone = [
    {"zone_id": "plot_101", "period": "morning_peak", "count": 900, "phone": "13800138000"},
    {"zone_id": "plot_101", "period": "night", "count": 120},
]
vitality_valid_records = [
    {"zone_id": "plot_101", "period": "morning_peak", "count": 900},
    {"zone_id": "plot_101", "period": "midday", "count": 1100},
    {"zone_id": "plot_101", "period": "night", "count": 120},
]

# 4. Card 4 Multi-Epoch Historical Morphology (1995 vs 2025)
epoch_1995_buildings = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature", "geometry": rect(10.0, 10.0, 30.0, 30.0), "properties": {"id": "b95_1", "height_m": 9.0}},
        {"type": "Feature", "geometry": rect(40.0, 10.0, 60.0, 30.0), "properties": {"id": "b95_2", "height_m": 9.0}},
        {"type": "Feature", "geometry": rect(70.0, 10.0, 90.0, 30.0), "properties": {"id": "b95_3", "height_m": 9.0}},
        {"type": "Feature", "geometry": rect(10.0, 50.0, 30.0, 70.0), "properties": {"id": "b95_4", "height_m": 9.0}},
    ],
}
epoch_1995_roads = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature", "geometry": line([(0.0, 40.0), (120.0, 40.0)]), "properties": {"id": "r95_1"}},
        {"type": "Feature", "geometry": line([(35.0, 0.0), (35.0, 120.0)]), "properties": {"id": "r95_2"}},
        {"type": "Feature", "geometry": line([(65.0, 0.0), (65.0, 120.0)]), "properties": {"id": "r95_3"}},
    ],
}
epoch_2025_buildings = {
    "type": "FeatureCollection",
    "features": [
        # b95_1 persisted
        {"type": "Feature", "geometry": rect(10.0, 10.0, 30.0, 30.0), "properties": {"id": "b25_1", "height_m": 9.0}},
        # b95_4 modified/expanded
        {"type": "Feature", "geometry": rect(10.0, 50.0, 36.0, 75.0), "properties": {"id": "b25_4", "height_m": 15.0}},
        # b95_2 & b95_3 demolished; replaced by mega-block newly built tower
        {"type": "Feature", "geometry": rect(45.0, 45.0, 110.0, 105.0), "properties": {"id": "b25_mega", "height_m": 42.0}},
    ],
}
epoch_2025_roads = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature", "geometry": line([(0.0, 40.0), (120.0, 40.0)]), "properties": {"id": "r25_1"}},
        {"type": "Feature", "geometry": line([(35.0, 0.0), (35.0, 120.0)]), "properties": {"id": "r25_2"}},
    ],
}

fixtures_out.write_text(
    json.dumps(
        {
            "projectId": project_id,
            "projectDir": str(projects_root / project_id),
            "workspaceDbPath": str(ws_path),
            "proposalsDbPath": str(projects_root / project_id / "harness-proposals.duckdb"),
            "workspaceSha256Before": ws_sha,
            "transitNetwork": transit_network,
            "e2sfcaDemandZones": e2sfca_demand_zones,
            "e2sfcaFacilities": e2sfca_facilities,
            "vitalityPiiPhone": vitality_pii_phone,
            "vitalityValidRecords": vitality_valid_records,
            "epoch1995": {
                "year": 1995,
                "label": "1995历史街巷基底",
                "buildings": epoch_1995_buildings,
                "roads": epoch_1995_roads,
            },
            "epoch2025": {
                "year": 2025,
                "label": "2025现状更新肌理",
                "buildings": epoch_2025_buildings,
                "roads": epoch_2025_roads,
            },
        },
        ensure_ascii=False,
    ),
    encoding="utf-8",
)
print(json.dumps({"ok": True, "workspaceSha256Before": ws_sha, "size": ws_path.stat().st_size}))
`;

const VERIFY_DB_PYTHON_SCRIPT = `
import hashlib
import json
import sys
from pathlib import Path
import duckdb

project_dir = Path(sys.argv[1])
project_id = sys.argv[2]
expected_ws_sha = sys.argv[3]

ws_path = project_dir / "workspace.duckdb"
ws_wal_path = project_dir / "workspace.duckdb.wal"
prop_path = project_dir / "harness-proposals.duckdb"
prop_wal_path = project_dir / "harness-proposals.duckdb.wal"

ws_sha_after = hashlib.sha256(ws_path.read_bytes()).hexdigest()
wal_exists = ws_wal_path.exists()

tables_counts = {}
assessment_kinds = {}
epoch_years = []
figure_tools = []
if prop_path.exists():
    con = duckdb.connect(str(prop_path), read_only=True)
    try:
        for tbl in (
            "gtfs_transit_feeds",
            "health_check_assessments",
            "vitality_tidal_profiles",
            "morphology_epoch_snapshots",
            "harness_figures",
        ):
            exists = con.execute(
                "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'main' AND table_name = ?",
                [tbl],
            ).fetchone()[0]
            if exists:
                tables_counts[tbl] = int(
                    con.execute(f'SELECT COUNT(*) FROM main."{tbl}" WHERE project_id = ?', [project_id]).fetchone()[0]
                )
            else:
                tables_counts[tbl] = 0
        if tables_counts.get("health_check_assessments", 0) > 0:
            rows = con.execute(
                "SELECT assessment_kind, COUNT(*) FROM main.health_check_assessments WHERE project_id = ? GROUP BY assessment_kind",
                [project_id],
            ).fetchall()
            assessment_kinds = {str(k): int(v) for k, v in rows}
        if tables_counts.get("morphology_epoch_snapshots", 0) > 0:
            rows = con.execute(
                "SELECT epoch_year FROM main.morphology_epoch_snapshots WHERE project_id = ? ORDER BY epoch_year ASC",
                [project_id],
            ).fetchall()
            epoch_years = [int(r[0]) for r in rows]
        if tables_counts.get("harness_figures", 0) > 0:
            rows = con.execute(
                "SELECT DISTINCT source_tool FROM main.harness_figures WHERE project_id = ? ORDER BY source_tool ASC",
                [project_id],
            ).fetchall()
            figure_tools = [str(r[0]) for r in rows]
    finally:
        con.close()

out = {
    "workspaceSha256Before": expected_ws_sha,
    "workspaceSha256After": ws_sha_after,
    "workspaceZeroByteIdentical": (ws_sha_after == expected_ws_sha) and (not wal_exists),
    "workspaceWalExists": wal_exists,
    "proposalsDbExists": prop_path.exists(),
    "proposalsWalExists": prop_wal_path.exists(),
    "tablesCounts": tables_counts,
    "assessmentKinds": assessment_kinds,
    "epochYears": epoch_years,
    "figureTools": figure_tools,
}
print(json.dumps(out, ensure_ascii=False))
`;

function sha256File(filePath) {
  return crypto.createHash("sha256").update(fs.readFileSync(filePath)).digest("hex");
}

function allocateFreeLoopbackPort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const addr = srv.address();
      const port = typeof addr === "object" && addr ? addr.port : 18766;
      srv.close(() => resolve(port));
    });
  });
}

function httpRequestJson(urlStr, opts = {}) {
  return new Promise((resolve, reject) => {
    const method = (opts.method || "GET").toUpperCase();
    const payload = opts.body !== undefined ? JSON.stringify(opts.body) : null;
    const headers = { ...(opts.headers || {}) };
    if (payload !== null) {
      headers["Content-Type"] = "application/json";
      headers["Content-Length"] = Buffer.byteLength(payload, "utf-8");
    }
    const req = http.request(
      urlStr,
      {
        method,
        headers,
        timeout: opts.timeoutMs || 15000,
        agent: false,
      },
      (res) => {
        let body = "";
        res.setEncoding("utf-8");
        res.on("data", (chunk) => {
          body += chunk;
        });
        res.on("end", () => {
          try {
            resolve({ status: res.statusCode, json: body ? JSON.parse(body) : null, raw: body });
          } catch {
            resolve({ status: res.statusCode, json: null, raw: body });
          }
        });
      },
    );
    req.on("error", reject);
    req.on("timeout", () => {
      req.destroy(new Error("HTTP_TIMEOUT"));
    });
    if (payload !== null) req.write(payload);
    req.end();
  });
}

async function waitForSidecarReady(apiBase, token, projectId, timeoutMs = 45000) {
  const deadline = Date.now() + timeoutMs;
  let lastErr = "not_started";
  while (Date.now() < deadline) {
    try {
      const health = await httpRequestJson(`${apiBase}/api/v1/system/health`, { timeoutMs: 3000 });
      if (health.status === 200) {
        // Strictly read-only health scorecard probe (never creates harness-proposals.duckdb)
        const sc = await httpRequestJson(
          `${apiBase}/api/v1/harness-health/scorecard?project_id=${encodeURIComponent(projectId)}`,
          {
            headers: { "X-UD-Token": token, Authorization: `Bearer ${token}` },
            timeoutMs: 3000,
          },
        );
        if (sc.status === 200 && sc.json && sc.json.project_id === projectId) {
          return sc.json;
        }
        lastErr = `scorecard HTTP ${sc.status}: ${String(sc.raw || "").slice(0, 160)}`;
      } else {
        lastErr = `health HTTP ${health.status}`;
      }
    } catch (err) {
      lastErr = err instanceof Error ? err.message : String(err);
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Sidecar did not become ready within ${timeoutMs}ms (${lastErr})`);
}

function killProcessTree(proc) {
  if (!proc || !proc.pid) return;
  try {
    if (process.platform === "win32") {
      execSync(`taskkill /PID ${proc.pid} /T /F`, { stdio: "ignore", windowsHide: true });
    } else {
      process.kill(proc.pid, "SIGTERM");
    }
  } catch {
    // Process already exited
  }
}

function runProcessAsync(bin, args, opts = {}) {
  return new Promise((resolve, reject) => {
    const { timeout, ...spawnOpts } = opts;
    const child = spawn(bin, args, spawnOpts);
    let timedOut = false;
    let timer = null;
    if (timeout && timeout > 0) {
      timer = setTimeout(() => {
        timedOut = true;
        killProcessTree(child);
      }, timeout);
    }
    child.on("error", (err) => {
      if (timer) clearTimeout(timer);
      reject(err);
    });
    child.on("close", (code, signal) => {
      if (timer) clearTimeout(timer);
      resolve({ status: code, signal, timedOut });
    });
  });
}

function removeDirWithRetry(dirPath) {
  for (let attempt = 0; attempt < 8; attempt++) {
    try {
      if (fs.existsSync(dirPath)) {
        fs.rmSync(dirPath, { recursive: true, force: true });
      }
      return;
    } catch {
      const waitUntil = Date.now() + 200;
      while (Date.now() < waitUntil) {
        // brief sync backoff for Windows file handle release
      }
    }
  }
}

// ============================================================================
// Outer Node.js Orchestrator: Seed -> Launch Real Sidecar -> Run Electron -> Verify DB & Teardown
// ============================================================================
if (!process.versions.electron) {
  (async () => {
    assert.ok(
      fs.existsSync(distIndexPath),
      `Production frontend dist bundle not found at ${distIndexPath}. Build frontend dist first.`,
    );
    assert.ok(fs.existsSync(pythonExe), `Python interpreter not found at ${pythonExe}.`);

    const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-l6d-e2e-"));
    const userDataDir = path.join(scratch, "user-data");
    const electronUserDataDir = path.join(scratch, "electron-user-data");
    const fixturesPath = path.join(scratch, "fixtures.json");
    const electronReportPath = path.join(scratch, "electron-report.json");
    const seedScriptPath = path.join(scratch, "seed_project.py");
    const verifyScriptPath = path.join(scratch, "verify_db.py");

    let sidecarProc = null;
    const sidecarStderr = [];

    try {
      fs.mkdirSync(userDataDir, { recursive: true });
      fs.mkdirSync(electronUserDataDir, { recursive: true });
      fs.writeFileSync(seedScriptPath, SEED_PYTHON_SCRIPT, "utf-8");
      fs.writeFileSync(verifyScriptPath, VERIFY_DB_PYTHON_SCRIPT, "utf-8");

      // 1. Seed isolated realistic local project & capture workspace.duckdb SHA-256 BEFORE launching
      const seedRes = spawnSync(pythonExe, [seedScriptPath, userDataDir, PROJECT_ID, fixturesPath], {
        cwd: repoRoot,
        env: {
          ...process.env,
          PYTHONUTF8: "1",
          PYTHONPATH: repoRoot,
          UD_USER_DATA_DIR: userDataDir,
        },
        encoding: "utf-8",
        windowsHide: true,
        timeout: 60000,
      });
      if (seedRes.status !== 0) {
        throw new Error(`Project seeding failed (exit ${seedRes.status}):\n${seedRes.stderr}\n${seedRes.stdout}`);
      }
      const fixtures = JSON.parse(fs.readFileSync(fixturesPath, "utf-8"));
      assert.ok(
        typeof fixtures.workspaceSha256Before === "string" && fixtures.workspaceSha256Before.length === 64,
        "workspace.duckdb SHA-256 before launch must be captured",
      );
      assert.equal(
        fs.existsSync(fixtures.proposalsDbPath),
        false,
        "harness-proposals.duckdb must not exist after clean workspace seeding",
      );

      // 2. Launch real local Python FastAPI sidecar (100% offline, isolated UD_USER_DATA_DIR)
      const port = await allocateFreeLoopbackPort();
      const apiBase = `http://127.0.0.1:${port}`;
      const sessionToken = crypto.randomBytes(32).toString("hex");

      const sidecarEnv = {
        ...process.env,
        PYTHONNOUSERSITE: "1",
        PYTHONUTF8: "1",
        PYTHONPATH: repoRoot,
        UD_HOST: "127.0.0.1",
        UD_PORT: String(port),
        UD_SESSION_TOKEN: sessionToken,
        UD_USER_DATA_DIR: userDataDir,
        UD_DESKTOP_MODE: "1",
        UD_WORKSPACE_ROOT: repoRoot,
        NO_PROXY: "127.0.0.1,localhost",
        GEMINI_API_KEY: "",
        GEMINI_API_BASE_URL: "",
      };

      sidecarProc = spawn(pythonExe, [path.join(repoRoot, "desktop", "backend", "main.py")], {
        cwd: repoRoot,
        env: sidecarEnv,
        windowsHide: true,
        stdio: ["ignore", "pipe", "pipe"],
      });
      sidecarProc.stdout.resume();
      sidecarProc.stderr.on("data", (chunk) => {
        const line = chunk.toString("utf-8");
        if (sidecarStderr.length < 120) sidecarStderr.push(line);
      });
      sidecarProc.stderr.resume();

      await waitForSidecarReady(apiBase, sessionToken, PROJECT_ID, 45000);
      assert.equal(
        fs.existsSync(fixtures.proposalsDbPath),
        false,
        "harness-proposals.duckdb must not be created during read-only sidecar startup",
      );

      // 3. Launch real Electron 35+ loading real built dist from local FastAPI sidecar
      const electronBin =
        process.env.UD_TEST_ELECTRON ||
        require(path.join(repoRoot, "desktop", "electron", "node_modules", "electron"));

      const electronEnv = {
        ...process.env,
        APPDATA: electronUserDataDir,
        LOCALAPPDATA: electronUserDataDir,
        HOME: electronUserDataDir,
        USERPROFILE: electronUserDataDir,
        UD_L6D_SCRATCH: scratch,
        UD_L6D_ELECTRON_DATA: electronUserDataDir,
        UD_L6D_API_BASE: apiBase,
        UD_L6D_SESSION_TOKEN: sessionToken,
        UD_L6D_PROJECT_ID: PROJECT_ID,
        UD_L6D_FIXTURES_PATH: fixturesPath,
        UD_L6D_REPORT_PATH: electronReportPath,
      };
      delete electronEnv.ELECTRON_RUN_AS_NODE;

      const elecRes = await runProcessAsync(
        electronBin,
        ["--disable-background-networking", `--user-data-dir=${electronUserDataDir}`, __filename],
        {
          cwd: repoRoot,
          env: electronEnv,
          windowsHide: true,
          stdio: "inherit",
          timeout: 150000,
        },
      );
      if (elecRes.timedOut) {
        throw new Error(
          `Electron E2E runner timed out after 150000ms.\nSidecar stderr tail:\n${sidecarStderr
            .slice(-20)
            .join("")}`,
        );
      }
      if (elecRes.status !== 0) {
        throw new Error(
          `Electron E2E runner exited with status ${elecRes.status}.\nSidecar stderr tail:\n${sidecarStderr
            .slice(-20)
            .join("")}`,
        );
      }

      // 4. Cleanly stop sidecar BEFORE checking post-run DuckDB files
      killProcessTree(sidecarProc);
      sidecarProc = null;
      await new Promise((r) => setTimeout(r, 400));

      // 5. Verify DuckDB persistence & 0-byte workspace.duckdb immutability
      const verifyRes = spawnSync(
        pythonExe,
        [verifyScriptPath, fixtures.projectDir, PROJECT_ID, fixtures.workspaceSha256Before],
        {
          cwd: repoRoot,
          env: { ...process.env, PYTHONUTF8: "1", PYTHONPATH: repoRoot },
          encoding: "utf-8",
          windowsHide: true,
          timeout: 30000,
        },
      );
      if (verifyRes.status !== 0) {
        throw new Error(`Post-run DuckDB verification failed:\n${verifyRes.stderr}\n${verifyRes.stdout}`);
      }
      const dbAudit = JSON.parse(verifyRes.stdout.trim());

      const electronReport = JSON.parse(fs.readFileSync(electronReportPath, "utf-8"));
      const checks = electronReport.checks;

      const expectedFigureTools = [
        "analyze_diurnal_vitality_tidal",
        "analyze_historical_morphology_evolution",
        "evaluate_facility_supply_demand_e2sfca",
        "evaluate_multimodal_transit_isochrone",
      ];

      checks.persistedGtfsTransitFeeds = (dbAudit.tablesCounts.gtfs_transit_feeds || 0) >= 1;
      checks.persistedHealthCheckAssessmentsAll4Kinds = Boolean(
        (dbAudit.assessmentKinds.transit_isochrone || 0) >= 1 &&
          (dbAudit.assessmentKinds.facility_e2sfca || 0) >= 1 &&
          (dbAudit.assessmentKinds.morphology_evolution || 0) >= 1 &&
          (dbAudit.assessmentKinds.health_scorecard || 0) >= 1,
      );
      checks.persistedVitalityTidalProfiles = (dbAudit.tablesCounts.vitality_tidal_profiles || 0) >= 1;
      checks.persistedMorphologyEpochSnapshots1995And2025 =
        (dbAudit.tablesCounts.morphology_epoch_snapshots || 0) === 2 &&
        JSON.stringify(dbAudit.epochYears) === JSON.stringify([1995, 2025]);
      checks.persistedAllFourL6dFiguresInDb = expectedFigureTools.every((t) =>
        (dbAudit.figureTools || []).includes(t),
      );
      checks.workspaceDuckDbZeroByteIdentical = dbAudit.workspaceZeroByteIdentical === true;

      const totalChecks = Object.keys(checks).length;
      const failedChecks = Object.keys(checks).filter((k) => !checks[k]);

      console.log(
        "l6d_urban_health_workstation:",
        JSON.stringify(
          {
            totalChecks,
            passedChecks: totalChecks - failedChecks.length,
            failedChecks,
            checks,
            dbAudit: {
              workspaceZeroByteIdentical: dbAudit.workspaceZeroByteIdentical,
              workspaceWalExists: dbAudit.workspaceWalExists,
              proposalsDbExists: dbAudit.proposalsDbExists,
              proposalsWalExists: dbAudit.proposalsWalExists,
              tablesCounts: dbAudit.tablesCounts,
              assessmentKinds: dbAudit.assessmentKinds,
              epochYears: dbAudit.epochYears,
              figureTools: dbAudit.figureTools,
            },
            summary: electronReport.summary,
          },
          null,
          2,
        ),
      );

      assert.deepEqual(failedChecks, [], `Failed E2E checks: ${failedChecks.join(", ")}`);
    } finally {
      killProcessTree(sidecarProc);
      sidecarProc = null;
      removeDirWithRetry(scratch);
    }
  })().catch((err) => {
    console.error(err);
    process.exitCode = 1;
  });
  return;
}

// ============================================================================
// Inner Electron 35+ Process: Real Built `dist` UI + Real Local Sidecar HTTP
// ============================================================================
const { app, BrowserWindow, session } = require("electron");

const scratchDir = process.env.UD_L6D_SCRATCH;
const electronDataDir = process.env.UD_L6D_ELECTRON_DATA;
const apiBase = process.env.UD_L6D_API_BASE;
const sessionToken = process.env.UD_L6D_SESSION_TOKEN;
const projectId = process.env.UD_L6D_PROJECT_ID || PROJECT_ID;
const fixturesPath = process.env.UD_L6D_FIXTURES_PATH;
const reportPath = process.env.UD_L6D_REPORT_PATH;

app.setPath("userData", electronDataDir);
app.commandLine.appendSwitch("use-angle", "swiftshader");

const BENIGN_RESIZE_OBSERVER_MSG = "ResizeObserver loop completed with undelivered notifications.";

const PRELOAD_TEMPLATE = `
"use strict";
const { contextBridge, webFrame } = require("electron");

const runtimeConfig = {
  apiBaseUrl: ${JSON.stringify(apiBase)},
  sessionToken: ${JSON.stringify(sessionToken)},
  version: "7.3.0-l6d-e2e",
  shellVersion: "7.3.0-l6d-e2e",
  platform: process.platform,
  isPackaged: false,
  sidecarMode: "python-e2e",
  unlockFps: false,
  displayRefreshHz: 60,
};

contextBridge.exposeInMainWorld("udDesktop", {
  runtimeConfig,
  getRuntimeConfig: () => Promise.resolve(runtimeConfig),
  whenBackendReady: () => Promise.resolve(true),
  getDesktopPreferences: () => Promise.resolve({ unlockFps: false, autoUpdateEnabled: false }),
  setDesktopPreferences: (prefs) => Promise.resolve({ unlockFps: false, autoUpdateEnabled: false, ...prefs }),
  getHotUpdateStatus: () => Promise.resolve({ active: false, phase: "idle" }),
  getAutoUpdateState: () => Promise.resolve({ phase: "idle" }),
  triggerAutoUpdateCheck: () => Promise.resolve({ phase: "idle" }),
  confirmHotBundleBoot: () => Promise.resolve({ ok: true }),
  getUrbanDrawAccount: () => Promise.resolve({
    connected: false,
    device_id: "",
    device_name: "",
    email_masked: "",
    username: "",
    expires_at: "",
    api_base_url: "",
    web_base_url: "",
  }),
  onHotUpdateProgress: () => () => {},
  onAutoUpdateState: () => () => {},
  onMenuCommand: () => () => {},
  onWindowCloseRequested: () => () => {},
  setUnsavedSettingsState: () => {},
  confirmWindowClose: () => {},
  cancelWindowClose: () => {},
});

// Inject offline navigator flag, intro/tour skip flags, page error capture & transparent HTTP observer
// in the main world BEFORE the production React bundle mounts.
webFrame.executeJavaScript(\`
  (() => {
    try { Object.defineProperty(navigator, "onLine", { value: false, configurable: true }); } catch {}
    try {
      localStorage.setItem("ud_intro_skip_v1", "1");
      localStorage.setItem("ud_onboarding_tour_done_v1", "1");
    } catch {}
    const BENIGN_RO = "ResizeObserver loop completed with undelivered notifications.";
    const pageErrors = [];
    window.addEventListener("error", (ev) => {
      const msg = String(ev?.message || ev?.error || "window_error").trim();
      if (msg !== BENIGN_RO) pageErrors.push(msg);
    });
    window.addEventListener("unhandledrejection", (ev) => {
      pageErrors.push(String(ev?.reason || "unhandled_rejection"));
    });

    const httpLog = [];
    const origFetch = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const urlStr = typeof input === "string" ? input : (input && input.url) || String(input);
      let pathname = urlStr;
      try { pathname = new URL(urlStr, window.location.origin).pathname; } catch {}
      const method = ((init && init.method) || "GET").toUpperCase();
      const res = await origFetch(input, init);
      if (pathname.includes("/harness-health/")) {
        let json = null;
        try {
          json = await res.clone().json();
        } catch {}
        httpLog.push({ method, path: pathname, status: res.status, json });
      }
      return res;
    };
    window.__l6dQa = { pageErrors, httpLog };
  })();
\`);
`;

// ── Browser Phase 1: Boot -> Open DiagnosisPane -> Verify Default SP2 -> Switch to Dynamic Health
//                     -> Verify Initial Read-Only Scorecard (0 / 4) -> Card 1 C3 Empty-Feed Run
async function runBrowserPhase1() {
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const wait = async (fn, why, maxSteps = 260, stepMs = 50) => {
    for (let i = 0; i < maxSteps; i++) {
      const v = fn();
      if (v) return v;
      await delay(stepMs);
    }
    throw new Error(`${why} | bodyText=${(document.body.innerText || "").slice(0, 700)}`);
  };

  const byTestId = (id) => document.querySelector(`[data-testid="${id}"]`);
  const healthLogs = (method, suffix) =>
    (window.__l6dQa?.httpLog || []).filter(
      (entry) => entry.method === method && entry.path.endsWith(suffix),
    );

  const checks = {};
  const summary = {};

  // 1. Wait for production map canvas & bottom toolbar "方案推演" button (read-only r0 entry)
  const r0Btn = await wait(() => {
    const canvas = document.querySelector(".maplibregl-canvas");
    if (!canvas) return null;
    const toolbar = document.querySelector('[role="group"][aria-label="地图工具"]');
    if (!toolbar) return null;
    const btn = [...toolbar.querySelectorAll("button")].find(
      (b) => (b.textContent || "").trim() === "方案推演",
    );
    return btn && !btn.disabled ? btn : null;
  }, "map canvas and enabled 方案推演 button mounted");
  checks.workstationMountedAndMapReady = Boolean(r0Btn && document.querySelector(".maplibregl-canvas"));

  // 2. Open HarnessPanel on r0 (zero DB creation) -> click "定量诊断" tab to mount DiagnosisPane
  r0Btn.click();
  const diagNavBtn = await wait(
    () => document.querySelector('nav[aria-label="工作站模块"] button[title="准备与诊断 · 定量诊断"]'),
    "HarnessPanel 工作站模块 -> 定量诊断 tab mounted",
  );
  diagNavBtn.click();

  const staticTab = await wait(
    () => byTestId("diag-tab-static-s2"),
    "DiagnosisPane diag-tab-static-s2 mounted",
  );
  const dynamicTab = byTestId("diag-tab-dynamic-health");
  await delay(100);

  checks.defaultActiveTabIsStaticS2 = Boolean(
    staticTab &&
      dynamicTab &&
      staticTab.textContent.trim() === "S2 静态现状诊断" &&
      staticTab.getAttribute("aria-selected") === "true" &&
      dynamicTab.textContent.trim() === "动态城乡体检" &&
      dynamicTab.getAttribute("aria-selected") === "false" &&
      !byTestId("health-scorecard-card"),
  );
  checks.zeroUnsolicitedHealthCallsBeforeTab = (window.__l6dQa?.httpLog || []).length === 0;

  // 3. Switch to Dynamic Urban Health Check -> read-only GET /scorecard loads 0 / 4
  dynamicTab.click();
  const scorecardCard = await wait(
    () =>
      byTestId("health-scorecard-card") && healthLogs("GET", "/harness-health/scorecard").length >= 1
        ? byTestId("health-scorecard-card")
        : null,
    "health-scorecard-card mounted and initial GET /scorecard completed",
  );
  await delay(100);

  const initialScLog = healthLogs("GET", "/harness-health/scorecard")[0];
  const initialScJson = initialScLog?.json || {};
  const initialScText = scorecardCard.textContent || "";
  summary.initialScorecard = {
    status: initialScJson.status,
    completed_dimensions: initialScJson.completed_dimensions,
    total_dimensions: initialScJson.total_dimensions,
    operator_rev: initialScJson.operator_rev,
  };
  checks.initialReadOnlyScorecardZeroOfFour = Boolean(
    dynamicTab.getAttribute("aria-selected") === "true" &&
      initialScLog.status === 200 &&
      initialScJson.status === "insufficient_data" &&
      initialScJson.completed_dimensions === 0 &&
      initialScJson.total_dimensions === 4 &&
      initialScText.includes("0 / 4") &&
      initialScText.includes("0%"),
  );

  // 4. Card 1 without feed -> honest C3 `数据不足` (`insufficient_data`) without crashing or persisting
  const transitRunBtn = await wait(() => {
    const el = byTestId("health-transit-run-btn");
    return el && !el.disabled ? el : null;
  }, "Card 1 transit run button ready");
  transitRunBtn.click();

  await wait(
    () => healthLogs("POST", "/harness-health/transit/isochrone").length === 1,
    "Card 1 empty-feed POST /transit/isochrone completed",
  );
  await delay(100);

  const emptyTransitLog = healthLogs("POST", "/harness-health/transit/isochrone")[0];
  const emptyTransitJson = emptyTransitLog?.json || {};
  const transitCardText = byTestId("health-card-transit")?.textContent || "";
  summary.transitEmptyC3 = {
    status: emptyTransitJson.status,
    reason_code: emptyTransitJson.reason_code,
    persisted: emptyTransitJson.persisted,
  };
  checks.card1EmptyFeedC3InsufficientData = Boolean(
    emptyTransitLog.status === 200 &&
      emptyTransitJson.status === "insufficient_data" &&
      emptyTransitJson.reason_code === "MISSING_TRANSIT_SCHEDULE" &&
      emptyTransitJson.persisted === false &&
      emptyTransitJson.figure === null &&
      transitCardText.includes("数据不足"),
  );

  return { checks, summary };
}

// ── Browser Phase 2: Card 1 Upload+Run -> Card 2 E2SFCA -> Card 3 Zero-PII & Valid Vitality
//                     -> Card 4 1995/2025 Epochs & Evolution -> Scorecard Refresh (4/4) & Save
async function runBrowserPhase2(fixtures) {
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const wait = async (fn, why, maxSteps = 300, stepMs = 50) => {
    for (let i = 0; i < maxSteps; i++) {
      const v = fn();
      if (v) return v;
      await delay(stepMs);
    }
    throw new Error(`${why} | bodyText=${(document.body.innerText || "").slice(0, 700)}`);
  };

  const byTestId = (id) => document.querySelector(`[data-testid="${id}"]`);
  const byAria = (label) => document.querySelector(`[aria-label="${label}"]`);
  const setVal = (el, val) => {
    if (!el) throw new Error(`Missing form control when setting value=${String(val).slice(0, 40)}`);
    const proto =
      el.tagName === "SELECT"
        ? HTMLSelectElement.prototype
        : el.tagName === "TEXTAREA"
          ? HTMLTextAreaElement.prototype
          : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, val);
    el.dispatchEvent(new Event(el.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
    if (el.tagName === "SELECT") {
      el.dispatchEvent(new Event("input", { bubbles: true }));
    }
  };
  const healthLogs = (method, suffix) =>
    (window.__l6dQa?.httpLog || []).filter(
      (entry) => entry.method === method && entry.path.endsWith(suffix),
    );
  const overlayLayers = (json) =>
    new Set(
      ((json && json.overlay_geojson && json.overlay_geojson.features) || []).map((f) =>
        String((f && f.properties && (f.properties.layer || f.properties.kind)) || ""),
      ),
    );
  const waitEnabled = (testId, why) =>
    wait(() => {
      const el = byTestId(testId);
      return el && !el.disabled ? el : null;
    }, why);

  const checks = {};
  const summary = {};

  // ── Card 1: Upload JSON Transit Schedule -> Run Peak vs Off-Peak Isochrone ──
  setVal(byTestId("health-transit-feed-input"), JSON.stringify(fixtures.transitNetwork));
  await delay(40);
  (await waitEnabled("health-transit-upload-btn", "Card 1 upload button ready")).click();
  await wait(
    () => healthLogs("POST", "/harness-health/transit/feed").length === 1,
    "Card 1 POST /transit/feed completed",
  );
  await delay(100);

  const uploadLog = healthLogs("POST", "/harness-health/transit/feed")[0];
  const uploadJson = uploadLog?.json || {};
  const uploadedFeedId = uploadJson?.feed?.feed_id || "";
  const transitCardAfterUpload = byTestId("health-card-transit")?.textContent || "";
  summary.transitUpload = {
    feed_id: uploadedFeedId,
    stop_count: uploadJson?.feed?.stop_count,
    line_count: uploadJson?.feed?.line_count,
    rail_stop_count: uploadJson?.feed?.rail_stop_count,
  };
  checks.card1TransitFeedUploadedAndDisplayed = Boolean(
    uploadLog.status === 200 &&
      uploadJson.status === "ok" &&
      uploadJson.persisted === true &&
      typeof uploadedFeedId === "string" &&
      uploadedFeedId.length > 0 &&
      uploadJson.feed?.stop_count === 6 &&
      uploadJson.feed?.line_count === 2 &&
      uploadJson.feed?.rail_stop_count === 4 &&
      transitCardAfterUpload.includes("当前已入库线网") &&
      transitCardAfterUpload.includes("6 站") &&
      transitCardAfterUpload.includes("2 线") &&
      transitCardAfterUpload.includes("轨交 4 站"),
  );

  // Clear inline textarea so Run proves it loads the persisted feed via feed_id from DuckDB
  setVal(byTestId("health-transit-feed-input"), "");
  await delay(40);
  (await waitEnabled("health-transit-run-btn", "Card 1 run button ready after upload")).click();
  await wait(
    () => healthLogs("POST", "/harness-health/transit/isochrone").length === 2,
    "Card 1 live POST /transit/isochrone completed",
    360,
    50,
  );
  await delay(120);

  const transitRunLog = healthLogs("POST", "/harness-health/transit/isochrone")[1];
  const transitRunJson = transitRunLog?.json || {};
  const transitCardAfterRun = byTestId("health-card-transit")?.textContent || "";
  const transitScorecardText = byTestId("health-scorecard-card")?.textContent || "";
  const transitLayers = overlayLayers(transitRunJson);
  const a15 = transitRunJson?.isochrone_areas_km2?.["15"];
  const a30 = transitRunJson?.isochrone_areas_km2?.["30"];
  const a45 = transitRunJson?.isochrone_areas_km2?.["45"];
  const railCov = transitRunJson?.rail_800m_population_or_plot_coverage_pct;
  const peakOffRatio = transitRunJson?.peak_vs_offpeak_reach_ratio;

  summary.transitIsochrone = {
    status: transitRunJson.status,
    feed_id: transitRunJson.feed_id,
    assessment_id: transitRunJson.assessment_id,
    areas_km2: transitRunJson.isochrone_areas_km2,
    rail_800m_coverage_pct: railCov,
    peak_vs_offpeak_reach_ratio: peakOffRatio,
    overlay_layers: [...transitLayers].sort(),
  };
  checks.card1TransitIsochroneOkWithPeakOffpeakAndOverlay = Boolean(
    transitRunLog.status === 200 &&
      transitRunJson.status === "ok" &&
      transitRunJson.persisted === true &&
      transitRunJson.feed_id === uploadedFeedId &&
      typeof transitRunJson.assessment_id === "string" &&
      transitRunJson.assessment_id.startsWith("hca_") &&
      typeof a15 === "number" &&
      a15 > 0 &&
      typeof a30 === "number" &&
      a30 > a15 &&
      typeof a45 === "number" &&
      a45 > a30 &&
      typeof railCov === "number" &&
      railCov > 0 &&
      typeof peakOffRatio === "number" &&
      Number.isFinite(peakOffRatio) &&
      peakOffRatio > 0 &&
      peakOffRatio < 0.5 &&
      transitCardAfterRun.includes("NIGHTTIME_TRANSIT_DESERT") &&
      transitCardAfterRun.includes("km²") &&
      transitCardAfterRun.includes("%") &&
      transitLayers.has("transit_isochrone") &&
      transitLayers.has("transit_stop") &&
      transitScorecardText.includes("当前地图叠加图例") &&
      transitScorecardText.includes("15分钟等时圈") &&
      transitScorecardText.includes("轨交站点"),
  );

  // Verify Card 1 overlay toggle (clear -> show) works cleanly on MapLibre
  const transitClearOverlayBtn = [...byTestId("health-card-transit").querySelectorAll("button")].find((b) =>
    (b.textContent || "").includes("清除图层叠加"),
  );
  if (transitClearOverlayBtn) {
    transitClearOverlayBtn.click();
    await delay(60);
    const transitShowOverlayBtn = [...byTestId("health-card-transit").querySelectorAll("button")].find((b) =>
      (b.textContent || "").includes("叠加至地图"),
    );
    if (transitShowOverlayBtn) transitShowOverlayBtn.click();
    await delay(60);
  }
  checks.card1TransitOverlayToggleClean = Boolean(
    transitClearOverlayBtn &&
      (byTestId("health-scorecard-card")?.textContent || "").includes("当前地图叠加图例"),
  );

  // ── Card 2: Age-Structured Gaussian E2SFCA (200 children vs 60-seat kg_01 within 400m) ──
  const e2sfcaCard = byTestId("health-card-e2sfca");
  // Uncheck the 5 non-kindergarten checkboxes so evaluation targets kindergarten cleanly
  const e2Checkboxes = [...e2sfcaCard.querySelectorAll('input[type="checkbox"]')];
  for (const cb of e2Checkboxes) {
    const lblText = (cb.closest("label")?.textContent || "").trim();
    if (!lblText.includes("幼儿园") && cb.checked) {
      cb.click();
    }
  }
  await delay(40);
  setVal(byAria("需求片区人口 JSON"), JSON.stringify(fixtures.e2sfcaDemandZones));
  setVal(byAria("公服设施容量 JSON"), JSON.stringify(fixtures.e2sfcaFacilities));
  await delay(40);

  (await waitEnabled("health-e2sfca-run-btn", "Card 2 E2SFCA run button ready")).click();
  await wait(
    () => healthLogs("POST", "/harness-health/facility-e2sfca").length === 1,
    "Card 2 POST /facility-e2sfca completed",
    360,
    50,
  );
  await delay(120);

  const e2Log = healthLogs("POST", "/harness-health/facility-e2sfca")[0];
  const e2Json = e2Log?.json || {};
  const e2CardText = byTestId("health-card-e2sfca")?.textContent || "";
  const e2ScorecardText = byTestId("health-scorecard-card")?.textContent || "";
  const e2Layers = overlayLayers(e2Json);
  summary.facilityE2sfca = {
    status: e2Json.status,
    reason_code: e2Json.reason_code,
    assessment_id: e2Json.assessment_id,
    overloaded_facility_ids: e2Json.overloaded_facility_ids,
    deficit_parcel_ids: e2Json.deficit_parcel_ids,
    supply_demand_ratio: e2Json.supply_demand_ratio,
    additional_capacity_needed: e2Json.additional_capacity_needed,
    overlay_layers: [...e2Layers].sort(),
  };
  checks.card2E2sfcaOverloadedKindergartenBlockedAndOverlay = Boolean(
    e2Log.status === 200 &&
      e2Json.status === "blocked" &&
      e2Json.persisted === true &&
      typeof e2Json.assessment_id === "string" &&
      e2Json.assessment_id.startsWith("hca_") &&
      Array.isArray(e2Json.overloaded_facility_ids) &&
      e2Json.overloaded_facility_ids.includes("kg_01") &&
      Array.isArray(e2Json.deficit_parcel_ids) &&
      e2Json.deficit_parcel_ids.includes("plot_101") &&
      typeof e2Json.supply_demand_ratio === "number" &&
      Math.abs(e2Json.supply_demand_ratio - 0.3) < 1e-6 &&
      typeof e2Json.additional_capacity_needed === "number" &&
      Math.abs(e2Json.additional_capacity_needed - 140) < 1e-6 &&
      e2CardText.includes("预警/阻断") &&
      e2CardText.includes("kg_01") &&
      e2CardText.includes("0.3") &&
      e2CardText.includes("140") &&
      e2Layers.has("facility_overloaded") &&
      e2Layers.has("e2sfca_deficit") &&
      e2ScorecardText.includes("超负荷设施") &&
      e2ScorecardText.includes("供需缺口地块"),
  );

  // ── Card 3: Zero-PII Guard (`phone`) -> Valid Aggregated Multi-Period Vitality Tidal ──
  setVal(byTestId("health-vitality-json-input"), JSON.stringify(fixtures.vitalityPiiPhone));
  await delay(40);
  (await waitEnabled("health-vitality-run-btn", "Card 3 vitality run button ready for PII check")).click();

  const vitalityErrEl = await wait(
    () => byTestId("health-vitality-error"),
    "Card 3 Zero-PII error alert health-vitality-error rendered",
  );
  await delay(80);
  const piiErrText = vitalityErrEl.textContent || "";
  checks.card3VitalityZeroPiiPhoneBlockedInUi = Boolean(
    piiErrText.includes("PII_COLUMN_FORBIDDEN") &&
      healthLogs("POST", "/harness-health/vitality-tidal").length === 0,
  );

  // Replace with valid aggregated multi-period records (`morning_peak`, `midday`, `night`)
  setVal(byTestId("health-vitality-json-input"), JSON.stringify(fixtures.vitalityValidRecords));
  await delay(40);
  (await waitEnabled("health-vitality-run-btn", "Card 3 vitality run button ready for valid records")).click();
  await wait(
    () => healthLogs("POST", "/harness-health/vitality-tidal").length === 1,
    "Card 3 valid POST /vitality-tidal completed",
  );
  await delay(120);

  const vitLog = healthLogs("POST", "/harness-health/vitality-tidal")[0];
  const vitJson = vitLog?.json || {};
  const vitCardText = byTestId("health-card-vitality")?.textContent || "";
  const vitScorecardText = byTestId("health-scorecard-card")?.textContent || "";
  const vitLayers = overlayLayers(vitJson);
  const vitMetrics = vitJson.district_metrics || {};
  summary.vitalityTidal = {
    status: vitJson.status,
    profile_id: vitJson.profile_id,
    district_typology: vitJson.district_typology,
    district_metrics: vitMetrics,
    observed_periods: vitJson.observed_periods,
    overlay_layers: [...vitLayers].sort(),
  };
  checks.card3VitalityValidAggregatedOkAndOverlay = Boolean(
    vitLog.status === 200 &&
      vitJson.status === "ok" &&
      vitJson.persisted === true &&
      typeof vitJson.profile_id === "string" &&
      vitJson.profile_id.startsWith("vtp_") &&
      !byTestId("health-vitality-error") &&
      vitJson.district_typology === "daytime_cbd_hollow_night" &&
      typeof vitMetrics.tidal_amplitude_ratio === "number" &&
      vitMetrics.tidal_amplitude_ratio > 1.0 &&
      typeof vitMetrics.night_vitality_retention_pct === "number" &&
      Number.isFinite(vitMetrics.night_vitality_retention_pct) &&
      typeof vitMetrics.diurnal_shannon_entropy === "number" &&
      vitMetrics.diurnal_shannon_entropy > 0 &&
      vitCardText.includes("白昼CBD·夜间空城") &&
      vitCardText.includes("×") &&
      vitCardText.includes("%") &&
      vitLayers.has("vitality_tidal_zone") &&
      vitScorecardText.includes("夜间空城"),
  );

  // ── Card 4: Multi-Epoch Historical Morphology (Save 1995 & 2025 -> Run Evolution) ──
  setVal(byAria("历史时期年份"), String(fixtures.epoch1995.year));
  setVal(byAria("历史时期标签"), fixtures.epoch1995.label);
  setVal(byAria("历史时期建筑基底 GeoJSON"), JSON.stringify(fixtures.epoch1995.buildings));
  setVal(byAria("历史时期路网 GeoJSON"), JSON.stringify(fixtures.epoch1995.roads));
  await delay(40);
  (await waitEnabled("health-epoch-save-btn", "Card 4 save epoch 1995 button ready")).click();
  await wait(
    () => healthLogs("POST", "/harness-health/morphology/epoch").length === 1,
    "Card 4 epoch 1995 POST /morphology/epoch completed",
  );
  await delay(100);

  setVal(byAria("历史时期年份"), String(fixtures.epoch2025.year));
  setVal(byAria("历史时期标签"), fixtures.epoch2025.label);
  setVal(byAria("历史时期建筑基底 GeoJSON"), JSON.stringify(fixtures.epoch2025.buildings));
  setVal(byAria("历史时期路网 GeoJSON"), JSON.stringify(fixtures.epoch2025.roads));
  await delay(40);
  (await waitEnabled("health-epoch-save-btn", "Card 4 save epoch 2025 button ready")).click();
  await wait(
    () => healthLogs("POST", "/harness-health/morphology/epoch").length === 2,
    "Card 4 epoch 2025 POST /morphology/epoch completed",
  );
  await delay(100);

  const ep1Log = healthLogs("POST", "/harness-health/morphology/epoch")[0];
  const ep2Log = healthLogs("POST", "/harness-health/morphology/epoch")[1];
  const storedEpochsText = byAria("已保存历史时期快照")?.textContent || "";
  checks.card4MorphologyEpochs1995And2025SavedAndListed = Boolean(
    ep1Log.status === 200 &&
      ep1Log.json?.persisted === true &&
      ep1Log.json?.epoch?.epoch_year === 1995 &&
      ep2Log.status === 200 &&
      ep2Log.json?.persisted === true &&
      ep2Log.json?.epoch?.epoch_year === 2025 &&
      storedEpochsText.includes("1995年") &&
      storedEpochsText.includes("2025年"),
  );

  (await waitEnabled("health-morphology-run-btn", "Card 4 run morphology evolution button ready")).click();
  await wait(
    () => healthLogs("POST", "/harness-health/morphology/evolution").length === 1,
    "Card 4 POST /morphology/evolution completed",
    360,
    50,
  );
  await delay(120);

  const morphLog = healthLogs("POST", "/harness-health/morphology/evolution")[0];
  const morphJson = morphLog?.json || {};
  const morphCardText = byTestId("health-card-morphology")?.textContent || "";
  const morphScorecardText = byTestId("health-scorecard-card")?.textContent || "";
  const morphLayers = overlayLayers(morphJson);
  summary.morphologyEvolution = {
    status: morphJson.status,
    assessment_id: morphJson.assessment_id,
    epoch_years: morphJson.epoch_years,
    historic_fabric_survival_pct: morphJson.historic_fabric_survival_pct,
    demolition_rate_pct: morphJson.demolition_rate_pct,
    mean_footprint_coarsening_ratio: morphJson.mean_footprint_coarsening_ratio,
    overlay_layers: [...morphLayers].sort(),
  };
  checks.card4MorphologyEvolutionOkWithOverlay = Boolean(
    morphLog.status === 200 &&
      morphJson.status === "ok" &&
      morphJson.persisted === true &&
      typeof morphJson.assessment_id === "string" &&
      morphJson.assessment_id.startsWith("hca_") &&
      JSON.stringify(morphJson.epoch_years) === JSON.stringify([1995, 2025]) &&
      typeof morphJson.historic_fabric_survival_pct === "number" &&
      Number.isFinite(morphJson.historic_fabric_survival_pct) &&
      typeof morphJson.demolition_rate_pct === "number" &&
      morphJson.demolition_rate_pct > 0 &&
      typeof morphJson.mean_footprint_coarsening_ratio === "number" &&
      morphJson.mean_footprint_coarsening_ratio > 1.5 &&
      morphCardText.includes("1995 → 2025") &&
      morphCardText.includes("%") &&
      morphCardText.includes("×") &&
      morphLayers.has("epoch_persisted") &&
      morphLayers.has("epoch_demolished") &&
      morphLayers.has("epoch_newly_built") &&
      morphScorecardText.includes("历史留存肌理") &&
      morphScorecardText.includes("已拆除肌理") &&
      morphScorecardText.includes("新建建筑"),
  );

  // ── Consolidated 2025 Scorecard Refresh (4 / 4) -> Save Receipt ──
  const getCountBeforeRefresh = healthLogs("GET", "/harness-health/scorecard").length;
  (await waitEnabled("health-scorecard-refresh", "Scorecard refresh button ready")).click();
  await wait(
    () => healthLogs("GET", "/harness-health/scorecard").length > getCountBeforeRefresh,
    "Scorecard refresh GET /scorecard completed",
  );
  await delay(100);

  const refreshedScLog = healthLogs("GET", "/harness-health/scorecard").at(-1);
  const refreshedScJson = refreshedScLog?.json || {};
  const refreshedScText = byTestId("health-scorecard-card")?.textContent || "";
  checks.scorecardRefreshShowsFourOfFourCompleted = Boolean(
    refreshedScLog.status === 200 &&
      refreshedScJson.completed_dimensions === 4 &&
      refreshedScJson.total_dimensions === 4 &&
      Array.isArray(refreshedScJson.missing_dimensions) &&
      refreshedScJson.missing_dimensions.length === 0 &&
      refreshedScText.includes("4 / 4") &&
      refreshedScText.includes("100%"),
  );

  const getCountBeforeSave = healthLogs("GET", "/harness-health/scorecard").length;
  (await waitEnabled("health-scorecard-save", "Scorecard save button ready")).click();
  await wait(
    () =>
      healthLogs("POST", "/harness-health/scorecard").length === 1 &&
      healthLogs("GET", "/harness-health/scorecard").length > getCountBeforeSave,
    "Scorecard POST /scorecard and follow-up GET /scorecard completed",
  );
  await waitEnabled("health-scorecard-refresh", "Scorecard refresh re-enabled after save");
  await delay(120);

  const saveScLog = healthLogs("POST", "/harness-health/scorecard")[0];
  const saveScJson = saveScLog?.json || {};
  const savedScorecardId = saveScJson?.assessment_id || "";
  summary.savedScorecard = {
    status: saveScJson.status,
    persisted: saveScJson.persisted,
    assessment_id: savedScorecardId,
  };
  checks.scorecardSavePersistedReceipt = Boolean(
    saveScLog.status === 200 &&
      saveScJson.persisted === true &&
      typeof savedScorecardId === "string" &&
      savedScorecardId.startsWith("hca_"),
  );

  return { checks, summary, savedScorecardId };
}

// ── Browser Phase 3: Read-Only Reload GET /scorecard & Final UI Integrity ──
async function runBrowserPhase3(savedScorecardId) {
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const wait = async (fn, why, maxSteps = 200, stepMs = 50) => {
    for (let i = 0; i < maxSteps; i++) {
      const v = fn();
      if (v) return v;
      await delay(stepMs);
    }
    throw new Error(`${why} | bodyText=${(document.body.innerText || "").slice(0, 700)}`);
  };

  const byTestId = (id) => document.querySelector(`[data-testid="${id}"]`);
  const healthLogs = (method, suffix) =>
    (window.__l6dQa?.httpLog || []).filter(
      (entry) => entry.method === method && entry.path.endsWith(suffix),
    );

  const prevGets = healthLogs("GET", "/harness-health/scorecard").length;
  const refreshBtn = await wait(() => {
    const el = byTestId("health-scorecard-refresh");
    return el && !el.disabled ? el : null;
  }, "Scorecard refresh button ready for read-only reload check");
  refreshBtn.click();

  await wait(
    () => healthLogs("GET", "/harness-health/scorecard").length > prevGets,
    "Read-only reload GET /scorecard completed",
  );
  await wait(() => {
    const el = byTestId("health-scorecard-refresh");
    return el && !el.disabled ? el : null;
  }, "Scorecard refresh settled after reload");
  await delay(100);

  const reloadLog = healthLogs("GET", "/harness-health/scorecard").at(-1);
  const reloadJson = reloadLog?.json || {};
  const checks = {
    scorecardReloadReturnsSavedReceipt: Boolean(
      reloadLog.status === 200 &&
        reloadJson.completed_dimensions === 4 &&
        reloadJson.total_dimensions === 4 &&
        reloadJson.saved_scorecard?.assessment_id === savedScorecardId,
    ),
    mapCanvasIntactThroughout: Boolean(document.querySelector(".maplibregl-canvas")),
    zeroPageErrors: Boolean(window.__l6dQa) && window.__l6dQa.pageErrors.length === 0,
  };

  return {
    checks,
    pageErrors: window.__l6dQa?.pageErrors || [],
  };
}

async function mainElectron() {
  const fixtures = JSON.parse(fs.readFileSync(fixturesPath, "utf-8"));
  const proposalsDbPath = fixtures.proposalsDbPath;
  const proposalsWalPath = `${proposalsDbPath}.wal`;
  const authHeaders = {
    "X-UD-Token": sessionToken,
    Authorization: `Bearer ${sessionToken}`,
  };

  const preloadPath = path.join(scratchDir, "l6d-preload.cjs");
  fs.writeFileSync(preloadPath, PRELOAD_TEMPLATE, "utf-8");

  const ses = session.fromPartition("l6d-offline-e2e");
  const outboundRequests = [];
  const consoleErrors = [];
  let renderCrashed = false;

  const allowedOrigin = new URL(apiBase).origin;
  ses.webRequest.onBeforeRequest((details, callback) => {
    const u = details.url || "";
    const ok =
      u.startsWith(allowedOrigin + "/") ||
      u === allowedOrigin ||
      /^(data:|blob:|devtools:)/.test(u);
    if (!ok) {
      outboundRequests.push(u.split("?")[0]);
    }
    callback({ cancel: !ok });
  });

  const win = new BrowserWindow({
    width: 1440,
    height: 900,
    show: false,
    webPreferences: {
      session: ses,
      preload: preloadPath,
      contextIsolation: true,
      nodeIntegration: false,
      offscreen: true,
      backgroundThrottling: false,
    },
  });

  // Electron 35+ single-arg console-message listener filtering ONLY Chromium's benign ResizeObserver notice
  win.webContents.on("console-message", (ev) => {
    const level = ev?.level;
    const message = String(ev?.message ?? "").trim();
    if ((level === 3 || level === "error") && message !== BENIGN_RESIZE_OBSERVER_MSG) {
      consoleErrors.push(message);
    }
  });
  win.webContents.on("render-process-gone", (_ev, details) => {
    renderCrashed = true;
    consoleErrors.push(`render-process-gone: ${details?.reason || "unknown"}`);
  });

  await win.loadURL(`${apiBase}/?token=${encodeURIComponent(sessionToken)}#/diagnosis`);

  // Phase 1: Default SP2 -> Switch to Dynamic Health -> Initial Read-Only Scorecard -> Card 1 C3 empty
  const phase1 = await win.webContents.executeJavaScript(`(${runBrowserPhase1.toString()})()`, true);

  const checks = { ...phase1.checks };
  const summary = { ...phase1.summary };

  // Node Checkpoint 1: Verify harness-proposals.duckdb was NOT created by read-only initial load or C3 empty run
  checks.proposalsDbNotCreatedOnInitialReadOnlyLoad =
    !fs.existsSync(proposalsDbPath) && !fs.existsSync(proposalsWalPath);

  // Direct Backend HTTP 400 Zero-PII Probe with `imsi` (executed from Node outside Chromium)
  const piiProbeRes = await httpRequestJson(`${apiBase}/api/v1/harness-health/vitality-tidal`, {
    method: "POST",
    headers: authHeaders,
    body: {
      project_id: projectId,
      records: [
        { zone_id: "plot_101", period: "morning_peak", count: 900, imsi: "460001234567890" },
        { zone_id: "plot_101", period: "night", count: 120 },
      ],
      persist: true,
    },
  });
  summary.backendPiiImsiProbe = {
    status: piiProbeRes.status,
    detail: piiProbeRes.json?.detail ?? piiProbeRes.raw,
  };
  checks.backendPiiImsiRejectedHttp400 = Boolean(
    piiProbeRes.status === 400 &&
      String(piiProbeRes.json?.detail || "").includes("PII_COLUMN_FORBIDDEN") &&
      !fs.existsSync(proposalsDbPath),
  );

  // Phase 2: All 4 Dynamic Health Cards + Consolidated 2025 Scorecard Refresh & Save
  const phase2 = await win.webContents.executeJavaScript(
    `(${runBrowserPhase2.toString()})(${JSON.stringify(fixtures)})`,
    true,
  );
  Object.assign(checks, phase2.checks);
  Object.assign(summary, phase2.summary);

  // Node Checkpoint 2: Capture harness-proposals.duckdb SHA-256 BEFORE read-only reload GET /scorecard
  assert.ok(fs.existsSync(proposalsDbPath), "harness-proposals.duckdb must exist after persisting L6-D results");
  const proposalsShaBeforeReload = sha256File(proposalsDbPath);
  const walBeforeReload = fs.existsSync(proposalsWalPath);

  // Phase 3: Read-Only UI Reload GET /scorecard & final renderer checks
  const phase3 = await win.webContents.executeJavaScript(
    `(${runBrowserPhase3.toString()})(${JSON.stringify(phase2.savedScorecardId)})`,
    true,
  );
  Object.assign(checks, phase3.checks);

  const proposalsShaAfterReload = sha256File(proposalsDbPath);
  const walAfterReload = fs.existsSync(proposalsWalPath);
  checks.scorecardReloadZeroByteProposalsDbUnchanged = Boolean(
    proposalsShaAfterReload === proposalsShaBeforeReload && !walBeforeReload && !walAfterReload,
  );

  // Verify Figure Gallery API contains all 4 L6-D analytical figures with SVG + PNG
  const figListRes = await httpRequestJson(
    `${apiBase}/api/v1/harness-figures/list?project_id=${encodeURIComponent(projectId)}`,
    { headers: authHeaders },
  );
  const figItems = Array.isArray(figListRes.json?.items) ? figListRes.json.items : [];
  const figByTool = new Map(figItems.map((it) => [it.source_tool, it]));
  const requiredL6dTools = [
    "evaluate_multimodal_transit_isochrone",
    "evaluate_facility_supply_demand_e2sfca",
    "analyze_diurnal_vitality_tidal",
    "analyze_historical_morphology_evolution",
  ];
  summary.figureGallery = {
    count: figItems.length,
    source_tools: requiredL6dTools.filter((t) => figByTool.has(t)),
  };
  checks.figureGalleryHasAllFourL6dFiguresWithSvg = Boolean(
    figListRes.status === 200 &&
      requiredL6dTools.every((t) => {
        const item = figByTool.get(t);
        return Boolean(item && item.has_svg === true && item.png_bytes > 0);
      }),
  );

  // Verify Delivery Dossier includes `urban_health_check_summary` (read-only, 0-byte DB mutation)
  const proposalsShaBeforeDossier = sha256File(proposalsDbPath);
  const dossierRes = await httpRequestJson(`${apiBase}/api/v1/harness-delivery/dossier`, {
    method: "POST",
    headers: authHeaders,
    body: { project_id: projectId, generate_figures: false },
  });
  const proposalsShaAfterDossier = sha256File(proposalsDbPath);
  const uhc = dossierRes.json?.dossier?.urban_health_check_summary || null;
  summary.dossierUrbanHealthCheck = uhc
    ? {
        completed_dimensions: uhc.completed_dimensions,
        total_dimensions: uhc.total_dimensions,
        transit_feed_count: uhc.transit_feed_count,
        morphology_epoch_count: uhc.morphology_epoch_count,
        saved_scorecard_id: uhc.saved_scorecard?.assessment_id ?? null,
        markdown_len: typeof uhc.markdown_summary === "string" ? uhc.markdown_summary.length : 0,
      }
    : null;
  checks.deliveryDossierIncludesUrbanHealthCheckSummaryReadOnly = Boolean(
    dossierRes.status === 200 &&
      uhc &&
      uhc.completed_dimensions === 4 &&
      uhc.total_dimensions === 4 &&
      uhc.saved_scorecard?.assessment_id === phase2.savedScorecardId &&
      typeof uhc.markdown_summary === "string" &&
      uhc.markdown_summary.length > 20 &&
      proposalsShaAfterDossier === proposalsShaBeforeDossier,
  );

  checks.zeroOutboundNetworkRequests = outboundRequests.length === 0;
  checks.zeroConsoleErrors = consoleErrors.length === 0;
  checks.zeroRenderCrashes = !renderCrashed;

  fs.writeFileSync(
    reportPath,
    JSON.stringify(
      {
        checks,
        summary,
        outboundRequests,
        consoleErrors,
        pageErrors: phase3.pageErrors,
      },
      null,
      2,
    ),
    "utf-8",
  );

  if (outboundRequests.length > 0) console.error("outboundRequests:", outboundRequests);
  if (consoleErrors.length > 0) console.error("consoleErrors:", consoleErrors);
  if (phase3.pageErrors.length > 0) console.error("pageErrors:", phase3.pageErrors);

  win.destroy();

  assert.deepEqual(outboundRequests, [], "Expected zero outbound network requests");
  assert.deepEqual(consoleErrors, [], "Expected zero console errors");
  assert.deepEqual(phase3.pageErrors, [], "Expected zero page errors");
  assert.equal(renderCrashed, false, "Expected zero renderer crashes");
  const failed = Object.keys(checks).filter((k) => !checks[k]);
  assert.deepEqual(failed, [], `Electron checks failed: ${failed.join(", ")}`);
}

app.on("window-all-closed", () => {});
setTimeout(() => {
  console.error("Electron E2E global timeout reached");
  app.exit(1);
}, 135000);
app
  .whenReady()
  .then(mainElectron)
  .then(() => app.exit(0))
  .catch((err) => {
    console.error(err);
    app.exit(1);
  });
