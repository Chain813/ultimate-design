// Offline Full-Stack Electron + Real Python FastAPI Sidecar E2E Test for L6-C
// Vertical Grading, Underground Space, Spatial Hydrology/Wind FAI & Municipal Capacity Workstation.
//
// Invariants Verified:
// 1. 100% offline isolated temporary `UD_USER_DATA_DIR` with seeded local project (`workspace.duckdb`
//    containing boundary, plots, buildings, roads) and real FastAPI sidecar (`desktop/backend/main.py`)
//    serving the real production `desktop/frontend/dist` bundle inside real Electron 35+.
// 2. Zero external network requests (enforced by Electron `ses.webRequest.onBeforeRequest`).
// 3. Zero Electron 35+ single-arg `console-message` errors (filtering ONLY Chromium's benign
//    `ResizeObserver loop completed with undelivered notifications.`), zero `pageerror` /
//    `unhandledrejection` errors, and zero renderer crashes.
// 4. All 4 collapsible cards on the 7th Planning Solvers sub-tab (`竖向地下与市政物理场`):
//    - Card ① Vertical Grading: C3 empty-DEM `insufficient_data` -> sloped GeoJSON elevation points
//      earthwork KPIs + map overlay toggle + `terrain_grading_plans` persistence.
//    - Card ② Underground Space & L6-A Locked Green Cascade: human-only lock `min_green_ratio_pct=35`
//      -> shallow `soil_cover_depth_m=0.5` blocked (`UNDERGROUND_ERODED_GREEN_RATIO`, repair metrics)
//      -> deeper `soil_cover_depth_m=2.0` passes & increases green ratio -> `underground_space_studies`.
//    - Card ③ Spatial Hydrology & Wind FAI: empty-DEM `insufficient_data` -> bowl elevation points + LID
//      (`annual_runoff_control_rate_pct`, `lid_mitigated_peak_discharge_m3_s`, `inundation_hotspots`) ->
//      empty-wind `insufficient_data` (`MISSING_WIND_ROSE`) -> `prevailing_wind_dir_deg=180` FAI +
//      ventilation tier + corridors + overlay toggle -> `spatial_field_simulations`.
//    - Card ④ Municipal Capacity & NIMBY: Zone I (`severe_cold`) residential+commercial demands &
//      non-zero heating load + honest `insufficient_data` supply balance -> nearby `waste_transfer_station`
//      (<15m from residential receptor) blocked (`NIMBY_BUFFER_VIOLATION`) -> `municipal_capacity_audits`.
// 5. Hard Final Checks:
//    - `workspace.duckdb` SHA-256 is 0-byte identical before & after the entire E2E run.
//    - `POST /api/v1/harness-delivery/dossier` returns `engineering_fields_summary` covering all 5 L6-C domains.
//    - Clean child-process & temporary directory teardown.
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

const PROJECT_ID = "l6c_e2e_site";

const SEED_PYTHON_SCRIPT = `
import hashlib
import json
import math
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

# Changchun anchor (Climate Zone I - severe cold, 43.8171N)
LON0, LAT0 = 125.3235, 43.8171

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

engine = sv2.SpatialEngineV2(projects_root)
engine.create_project(project_id, name="L6C物理场端到端测试项目", city="长春", clone_default=False)
engine.switch_project(project_id)

db = engine._get_connection(project_id)
parcel_gj = rect(0.0, 0.0, 120.0, 120.0)
bldg1_gj = rect(20.0, 20.0, 50.0, 45.0)
bldg2_gj = rect(70.0, 70.0, 100.0, 95.0)
road1_gj = line([(5.0, 58.0), (115.0, 58.0)])

db.execute(
    "INSERT INTO boundary VALUES (1, 'L6C测试红线', 14400.0, 125.323, 43.817, 125.326, 43.819, ST_GeomFromGeoJSON(?))",
    [json.dumps(parcel_gj)],
)
db.execute(
    "INSERT INTO plots VALUES (101, '核心地块A', 14400.0, 125.323, 43.817, 125.326, 43.819, ST_GeomFromGeoJSON(?))",
    [json.dumps(parcel_gj)],
)
db.execute(
    """
    INSERT INTO buildings VALUES
        (1, 6.0, 18.0, FALSE, 'normal', '', '', 750.0, 125.323, 43.817, 125.324, 43.818, ST_GeomFromGeoJSON(?)),
        (2, 6.0, 18.0, FALSE, 'normal', '', '', 750.0, 125.324, 43.817, 125.325, 43.818, ST_GeomFromGeoJSON(?))
    """,
    [json.dumps(bldg1_gj), json.dumps(bldg2_gj)],
)
db.execute(
    "INSERT INTO roads VALUES (1, 'osm_l6c_r1', '基地中轴支路', 'residential', 3, '支路', 110.0, 125.323, 43.817, 125.325, 43.818, ST_GeomFromGeoJSON(?))",
    [json.dumps(road1_gj)],
)
# Populate minimal valid rows in auxiliary tables so SpatialEngineV2 startup never drops/recreates empty schemas
db.execute(
    "INSERT INTO landuse VALUES (1, 1, 'R2', 'R2', '#facc15', 14400.0, 125.323, 43.817, 125.326, 43.819, ST_GeomFromGeoJSON(?))",
    [json.dumps(parcel_gj)],
)
db.execute(
    "INSERT INTO rails VALUES (1, 'rl_1', '轨交廊道', 'rail', 125.323, 43.817, 125.325, 43.818, ST_GeomFromGeoJSON(?))",
    [json.dumps(line([(0.0, 115.0), (120.0, 115.0)]))],
)
db.execute(
    "INSERT INTO water VALUES (1, '景观水系', 'water', 125.323, 43.817, 125.324, 43.818, ST_GeomFromGeoJSON(?))",
    [json.dumps(rect(5.0, 95.0, 18.0, 110.0))],
)
db.execute(
    "INSERT INTO poi VALUES (1, '社区便民点', 'retail', '长春示范街', 125.324, 43.8175, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(50.0, 50.0))],
)
db.execute(
    "INSERT INTO traffic VALUES (1, '中轴路口', 'node', 520.0, 0.25, 125.324, 43.8175, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(60.0, 58.0))],
)
db.execute(
    "INSERT INTO gvi VALUES (1, 24.0, 42.0, 28.0, 10.0, 14.0, 125.324, 43.8175, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(40.0, 58.0))],
)
db.execute(
    "INSERT INTO nlp VALUES (1, 0.78, '环境', 'survey', '空间开敞整洁', 125.324, 43.8175, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(55.0, 58.0))],
)

engine.ensure_project_initialized(project_id)
engine.build_fused_plots_table(project_id)
db.execute("CHECKPOINT")
engine._connections.pop(project_id).close()

ws_path = projects_root / project_id / "workspace.duckdb"
ws_sha = hashlib.sha256(ws_path.read_bytes()).hexdigest()

# 1. Synthetic gentle ~3% sloped elevation points for Card ① Vertical Grading
sloped_points = []
for x in (-40.0, 40.0, 100.0, 180.0):
    for y in (-40.0, 40.0, 100.0, 180.0):
        z = round(20.0 + 0.025 * x + 0.015 * y, 3)
        sloped_points.append({
            "type": "Feature",
            "geometry": pt(x, y),
            "properties": {"z_m": z},
        })

# 2. Synthetic closed-bowl elevation points (outer rim ~15.0m, central depression ~11.0m at (60, 60))
#    so D8 terrain analysis detects real inundation_hotspots for Card ③-A Spatial Hydrology
bowl_points = []
grid_coords = (-20.0, 10.0, 35.0, 60.0, 85.0, 110.0, 140.0)
for x in grid_coords:
    for y in grid_coords:
        dist = math.hypot((x - 60.0) / 55.0, (y - 60.0) / 55.0)
        z = round(11.0 + 4.0 * min(1.0, dist * dist), 3)
        bowl_points.append({
            "type": "Feature",
            "geometry": pt(x, y),
            "properties": {"z_m": z},
        })

# 3. Synthetic NIMBY waste transfer station 5m (<15m buffer) north of residential receptor bldg1
nimby_facilities = [
    {
        "id": "wts_e2e_1",
        "kind": "waste_transfer_station",
        "scale": "small",
        "geometry": pt(35.0, 50.0),
    }
]
nimby_receptors = [
    {
        "id": "res_e2e_1",
        "kind": "residential",
        "geometry": bldg1_gj,
    }
]

fixtures_out.write_text(
    json.dumps(
        {
            "projectId": project_id,
            "projectDir": str(projects_root / project_id),
            "workspaceDbPath": str(ws_path),
            "workspaceSha256Before": ws_sha,
            "slopedElevationPoints": sloped_points,
            "bowlElevationPoints": bowl_points,
            "nimbyFacilities": nimby_facilities,
            "nimbyReceptors": nimby_receptors,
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

ws_sha_after = hashlib.sha256(ws_path.read_bytes()).hexdigest()
wal_exists = ws_wal_path.exists()

tables_counts = {}
hydro_count = 0
wind_count = 0
if prop_path.exists():
    con = duckdb.connect(str(prop_path), read_only=True)
    try:
        for tbl in (
            "terrain_grading_plans",
            "underground_space_studies",
            "spatial_field_simulations",
            "municipal_capacity_audits",
            "planning_conditions_ledger",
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
        if tables_counts.get("spatial_field_simulations", 0) > 0:
            hydro_count = int(
                con.execute(
                    "SELECT COUNT(*) FROM main.spatial_field_simulations WHERE project_id = ? AND simulation_kind = 'spatial_hydrology'",
                    [project_id],
                ).fetchone()[0]
            )
            wind_count = int(
                con.execute(
                    "SELECT COUNT(*) FROM main.spatial_field_simulations WHERE project_id = ? AND simulation_kind = 'wind_ventilation'",
                    [project_id],
                ).fetchone()[0]
            )
    finally:
        con.close()

out = {
    "workspaceSha256Before": expected_ws_sha,
    "workspaceSha256After": ws_sha_after,
    "workspaceZeroByteIdentical": (ws_sha_after == expected_ws_sha) and (not wal_exists),
    "workspaceWalExists": wal_exists,
    "proposalsDbExists": prop_path.exists(),
    "tablesCounts": tables_counts,
    "hydroSimulationCount": hydro_count,
    "windSimulationCount": wind_count,
}
print(json.dumps(out, ensure_ascii=False))
`;

function allocateFreeLoopbackPort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const addr = srv.address();
      const port = typeof addr === "object" && addr ? addr.port : 18765;
      srv.close(() => resolve(port));
    });
  });
}

function httpRequestJson(urlStr, headers = {}) {
  return new Promise((resolve, reject) => {
    const req = http.get(urlStr, { headers, timeout: 3000, agent: false }, (res) => {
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
    });
    req.on("error", reject);
    req.on("timeout", () => {
      req.destroy(new Error("HTTP_TIMEOUT"));
    });
  });
}

async function waitForSidecarReady(apiBase, token, projectId, timeoutMs = 45000) {
  const deadline = Date.now() + timeoutMs;
  let lastErr = "not_started";
  while (Date.now() < deadline) {
    try {
      const health = await httpRequestJson(`${apiBase}/api/v1/system/health`);
      if (health.status === 200) {
        const parcels = await httpRequestJson(
          `${apiBase}/api/v1/harness-s4/parcels?project_id=${encodeURIComponent(projectId)}`,
          { "X-UD-Token": token, Authorization: `Bearer ${token}` },
        );
        if (parcels.status === 200 && Array.isArray(parcels.json?.parcels) && parcels.json.parcels.length >= 1) {
          return parcels.json;
        }
        lastErr = `parcels HTTP ${parcels.status}: ${String(parcels.raw || "").slice(0, 160)}`;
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

    const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-l6c-e2e-"));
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

      await waitForSidecarReady(apiBase, sessionToken, PROJECT_ID, 45000);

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
        UD_L6C_SCRATCH: scratch,
        UD_L6C_ELECTRON_DATA: electronUserDataDir,
        UD_L6C_API_BASE: apiBase,
        UD_L6C_SESSION_TOKEN: sessionToken,
        UD_L6C_PROJECT_ID: PROJECT_ID,
        UD_L6C_FIXTURES_PATH: fixturesPath,
        UD_L6C_REPORT_PATH: electronReportPath,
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

      checks.persistedTerrainGradingPlans = dbAudit.tablesCounts.terrain_grading_plans >= 1;
      checks.persistedUndergroundSpaceStudies = dbAudit.tablesCounts.underground_space_studies >= 2;
      checks.persistedSpatialFieldSimulations =
        dbAudit.hydroSimulationCount >= 1 && dbAudit.windSimulationCount >= 1;
      checks.persistedMunicipalCapacityAudits = dbAudit.tablesCounts.municipal_capacity_audits >= 1;
      checks.workspaceDuckDbZeroByteIdentical = dbAudit.workspaceZeroByteIdentical === true;

      const totalChecks = Object.keys(checks).length;
      const failedChecks = Object.keys(checks).filter((k) => !checks[k]);

      console.log(
        "l6c_engineering_workstation:",
        JSON.stringify(
          {
            totalChecks,
            passedChecks: totalChecks - failedChecks.length,
            failedChecks,
            checks,
            dbAudit: {
              workspaceZeroByteIdentical: dbAudit.workspaceZeroByteIdentical,
              workspaceWalExists: dbAudit.workspaceWalExists,
              tablesCounts: dbAudit.tablesCounts,
              hydroSimulationCount: dbAudit.hydroSimulationCount,
              windSimulationCount: dbAudit.windSimulationCount,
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

const scratchDir = process.env.UD_L6C_SCRATCH;
const electronDataDir = process.env.UD_L6C_ELECTRON_DATA;
const apiBase = process.env.UD_L6C_API_BASE;
const sessionToken = process.env.UD_L6C_SESSION_TOKEN;
const projectId = process.env.UD_L6C_PROJECT_ID || PROJECT_ID;
const fixturesPath = process.env.UD_L6C_FIXTURES_PATH;
const reportPath = process.env.UD_L6C_REPORT_PATH;

app.setPath("userData", electronDataDir);
app.commandLine.appendSwitch("use-angle", "swiftshader");

const PRELOAD_TEMPLATE = `
"use strict";
const { contextBridge, webFrame } = require("electron");

const runtimeConfig = {
  apiBaseUrl: ${JSON.stringify(apiBase)},
  sessionToken: ${JSON.stringify(sessionToken)},
  version: "7.3.0-l6c-e2e",
  shellVersion: "7.3.0-l6c-e2e",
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
    const isBenignRo = (msg) =>
      /^ResizeObserver loop (completed with undelivered notifications|limit exceeded)\\.?$/i.test(String(msg || "").trim());
    const pageErrors = [];
    window.addEventListener("error", (ev) => {
      const msg = String(ev?.message || ev?.error || "window_error");
      if (!isBenignRo(msg)) pageErrors.push(msg);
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
      if (
        pathname.includes("/harness-engineering/") ||
        pathname.includes("/harness-planning/") ||
        pathname.includes("/harness-delivery/")
      ) {
        let json = null;
        try {
          json = await res.clone().json();
        } catch {}
        httpLog.push({ method, path: pathname, status: res.status, json });
      }
      return res;
    };
    window.__l6cQa = { pageErrors, httpLog };
  })();
\`);
`;

async function runBrowserAssertions(fixtures, token, apiBaseUrl, pid) {
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const wait = async (fn, why, maxSteps = 250, stepMs = 50) => {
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
  const openParentDetails = (el) => {
    let cur = el?.parentElement;
    while (cur) {
      if (cur.tagName === "DETAILS") cur.open = true;
      cur = cur.parentElement;
    }
  };
  const engineeringLogs = (suffix) =>
    (window.__l6cQa?.httpLog || []).filter(
      (entry) => entry.method === "POST" && entry.path.endsWith(suffix),
    );

  const checks = {};
  const summary = {};

  // ── 1. Production UI Booted, Map Ready & Open Planning Solvers Pane ──
  const solversBtn = await wait(
    () => {
      const b = byTestId("sidebar-harness-solvers");
      const mapCanvas = document.querySelector(".maplibregl-canvas");
      return b && mapCanvas ? b : null;
    },
    "workbench sidebar-harness-solvers and map canvas mounted",
  );
  checks.workstationMountedAndMapReady = Boolean(solversBtn && document.querySelector(".maplibregl-canvas"));

  solversBtn.click();
  await wait(
    () => {
      const pane = byTestId("planning-solvers-pane");
      return pane && (pane.textContent || "").includes("工程地块 1");
    },
    "planning-solvers-pane mounted with seeded project parcel loaded",
  );
  await delay(120);

  checks.zeroUnsolicitedEngineeringCallsBeforeTab = !(window.__l6cQa?.httpLog || []).some((e) =>
    e.path.includes("/harness-engineering/"),
  );

  // ── 2. Click 7th Sub-Tab (`竖向地下与市政物理场`) & Verify All 4 Collapsible Cards ──
  const tablist = document.querySelector('[role="tablist"][aria-label="专业求解器模块"]');
  const tabs = tablist ? [...tablist.querySelectorAll('[role="tab"]')] : [];
  const seventhTab = byTestId("solver-tab-engineering-fields");
  assertCondition(Boolean(seventhTab), "7th sub-tab solver-tab-engineering-fields missing");
  seventhTab.click();

  const panel = await wait(
    () => byTestId("solver-panel-engineering-fields"),
    "solver-panel-engineering-fields mounted",
  );

  const card1 = byTestId("l6c-card-vertical-grading");
  const card2 = byTestId("l6c-card-underground-space");
  const card3 = byTestId("l6c-card-spatial-fields");
  const card4 = byTestId("l6c-card-municipal-capacity");
  checks.seventhSubTabAndFourCardsRendered = Boolean(
    tabs.length >= 7 &&
      tabs[6] === seventhTab &&
      seventhTab.textContent.trim() === "竖向地下与市政物理场" &&
      seventhTab.getAttribute("aria-selected") === "true" &&
      panel.getAttribute("role") === "tabpanel" &&
      card1 &&
      card2 &&
      card3 &&
      card4,
  );

  // ── 3. Card ① Vertical Grading: Empty DEM C3 Honesty -> Sloped GeoJSON -> Overlay Toggle ──
  const runGradingBtn = byTestId("l6c-run-vertical-grading");
  runGradingBtn.click();
  await wait(
    () =>
      engineeringLogs("/harness-engineering/vertical-grading").length === 1 &&
      Boolean(byTestId("l6c-result-vertical-grading")),
    "Card 1 missing-DEM vertical grading response rendered",
  );
  const vgMissingLog = engineeringLogs("/harness-engineering/vertical-grading")[0];
  const vgMissingText = byTestId("l6c-result-vertical-grading")?.textContent || "";
  checks.card1VerticalGradingMissingDemC3Honest = Boolean(
    vgMissingLog.status === 200 &&
      vgMissingLog.json?.status === "insufficient_data" &&
      vgMissingLog.json?.reason_code === "MISSING_DEM_OR_ELEVATION_SAMPLES" &&
      vgMissingLog.json?.persisted === false &&
      vgMissingText.includes("MISSING_DEM_OR_ELEVATION_SAMPLES") &&
      vgMissingText.includes("数据不足") &&
      !vgMissingText.includes("通过") &&
      !vgMissingText.includes("0.0 m³"),
  );

  const elevInput = byAria("实测高程点 GeoJSON");
  setVal(elevInput, JSON.stringify(fixtures.slopedElevationPoints));
  await delay(40);

  const runGradingBtn2 = await wait(
    () => {
      const el = byTestId("l6c-run-vertical-grading");
      return el && !el.disabled ? el : null;
    },
    "Card 1 run button ready for sloped run",
  );
  runGradingBtn2.click();
  await wait(
    () => engineeringLogs("/harness-engineering/vertical-grading").length === 2,
    "Card 1 sloped vertical grading response received",
  );
  await delay(80);
  const vgSlopedLog = engineeringLogs("/harness-engineering/vertical-grading")[1];
  const vgSlopedJson = vgSlopedLog.json || {};
  const vgSlopedText = byTestId("l6c-result-vertical-grading")?.textContent || "";
  const ew = vgSlopedJson.earthwork_summary || {};
  const cutVol = ew.total_cut_volume_m3 ?? ew.total_cut_m3 ?? ew.cut_volume_m3;
  const fillVol = ew.total_fill_volume_m3 ?? ew.total_fill_m3 ?? ew.fill_volume_m3;
  summary.verticalGrading = {
    status: vgSlopedJson.status,
    reason_code: vgSlopedJson.reason_code,
    plan_id: vgSlopedJson.plan_id,
    cut_m3: cutVol,
    fill_m3: fillVol,
  };
  checks.card1VerticalGradingSlopedKpisRendered = Boolean(
    vgSlopedLog.status === 200 &&
      (vgSlopedJson.status === "ok" || vgSlopedJson.status === "blocked") &&
      vgSlopedJson.persisted === true &&
      typeof vgSlopedJson.plan_id === "string" &&
      vgSlopedJson.plan_id.startsWith("tgp_") &&
      typeof cutVol === "number" &&
      Number.isFinite(cutVol) &&
      typeof fillVol === "number" &&
      Number.isFinite(fillVol) &&
      vgSlopedText.includes("m³") &&
      vgSlopedText.includes("台地设计标高"),
  );

  // Verify overlay toggle for Card ① works cleanly
  const clearGradingOverlayBtn = await wait(
    () => byTestId("l6c-overlay-clear-grading"),
    "Card 1 grading overlay auto-active button visible",
  );
  clearGradingOverlayBtn.click();
  const showGradingOverlayBtn = await wait(
    () => byTestId("l6c-overlay-show-grading"),
    "Card 1 grading overlay cleared",
  );
  showGradingOverlayBtn.click();
  const restoredGradingOverlayBtn = await wait(
    () => byTestId("l6c-overlay-clear-grading"),
    "Card 1 grading overlay restored",
  );
  checks.card1VerticalGradingOverlayToggleClean = Boolean(restoredGradingOverlayBtn);

  // ── 4. Card ② Underground Space & L6-A Human-Only Locked Green Cascade ──
  const lockRes = await window.fetch(`${apiBaseUrl}/api/v1/harness-planning/conditions/lock`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-UD-Token": token,
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify({
      project_id: pid,
      conditions: {
        landuse_code: "R21",
        min_green_ratio_pct: 35.0,
        parking_per_100m2: 1.0,
      },
      note: "L6-C E2E: human-locked statutory min_green_ratio_pct=35%",
    }),
  });
  const lockJson = await lockRes.json();
  checks.l6aConditionsLockedMinGreenRatio35 = Boolean(
    lockRes.status === 200 &&
      lockJson?.locked?.conditions?.min_green_ratio_pct === 35.0 &&
      lockJson?.locked?.revision >= 1,
  );

  // Run Card ② with shallow soil_cover_depth_m = 0.5 (and caller min_green = 10 to prove locked 35% clamp!)
  setVal(byAria("地下评估总计容建面"), "20000");
  setVal(byAria("地下室顶板覆土深度"), "0.5");
  setVal(byAria("地下评估绿地率下限"), "10");
  await delay(40);

  const runUgBtn1 = await wait(
    () => {
      const el = byTestId("l6c-run-underground-space");
      return el && !el.disabled ? el : null;
    },
    "Card 2 run button ready for shallow soil check",
  );
  runUgBtn1.click();
  await wait(
    () =>
      engineeringLogs("/harness-engineering/underground-space").length === 1 &&
      Boolean(byTestId("l6c-result-underground-space")),
    "Card 2 shallow soil blocked result rendered",
  );
  await delay(80);
  const ugShallowLog = engineeringLogs("/harness-engineering/underground-space")[0];
  const ugShallowJson = ugShallowLog.json || {};
  const ugShallowText = byTestId("l6c-result-underground-space")?.textContent || "";
  const shallowGreenPct = ugShallowJson.green_audit?.effective_green_ratio_pct;
  const shrinkNeeded = ugShallowJson.green_audit?.basement_shrink_m2_needed;
  const minSoilNeeded = ugShallowJson.green_audit?.min_soil_depth_m_needed;
  summary.undergroundShallow = {
    status: ugShallowJson.status,
    reason_code: ugShallowJson.reason_code,
    effective_green_ratio_pct: shallowGreenPct,
    target_min_green_ratio_pct: ugShallowJson.green_audit?.target_min_green_ratio_pct,
    basement_shrink_m2_needed: shrinkNeeded,
    min_soil_depth_m_needed: minSoilNeeded,
  };
  checks.card2UndergroundShallowSoilBlockedByLockedGreen = Boolean(
    ugShallowLog.status === 200 &&
      ugShallowJson.status === "blocked" &&
      ugShallowJson.reason_code === "UNDERGROUND_ERODED_GREEN_RATIO" &&
      ugShallowJson.locked_conditions_meta?.locked_active === true &&
      ugShallowJson.green_audit?.target_min_green_ratio_pct === 35.0 &&
      typeof shrinkNeeded === "number" &&
      shrinkNeeded > 0 &&
      typeof minSoilNeeded === "number" &&
      minSoilNeeded > 0.5 &&
      ugShallowText.includes("已联动锁定规划条件") &&
      ugShallowText.includes("地下室侵蚀绿地率（阻断）") &&
      ugShallowText.includes("绿地率修复测算") &&
      ugShallowText.includes("需缩减顶板外挑") &&
      ugShallowText.includes("加厚覆土至"),
  );

  // Update soil_cover_depth_m = 2.0 -> re-run -> effective green ratio increases & passes
  setVal(byAria("地下室顶板覆土深度"), "2.0");
  await delay(40);
  const runUgBtn2 = await wait(
    () => {
      const el = byTestId("l6c-run-underground-space");
      return el && !el.disabled ? el : null;
    },
    "Card 2 run button ready for deep soil check",
  );
  runUgBtn2.click();
  await wait(
    () => engineeringLogs("/harness-engineering/underground-space").length === 2,
    "Card 2 deep soil response received",
  );
  await delay(80);
  const ugDeepLog = engineeringLogs("/harness-engineering/underground-space")[1];
  const ugDeepJson = ugDeepLog.json || {};
  const ugDeepText = byTestId("l6c-result-underground-space")?.textContent || "";
  const deepGreenPct = ugDeepJson.green_audit?.effective_green_ratio_pct;
  summary.undergroundDeep = {
    status: ugDeepJson.status,
    study_id: ugDeepJson.study_id,
    effective_green_ratio_pct: deepGreenPct,
  };
  checks.card2UndergroundDeepSoilPassesAndPersists = Boolean(
    ugDeepLog.status === 200 &&
      ugDeepJson.status === "ok" &&
      ugDeepJson.persisted === true &&
      typeof ugDeepJson.study_id === "string" &&
      ugDeepJson.study_id.startsWith("ugs_") &&
      typeof shallowGreenPct === "number" &&
      typeof deepGreenPct === "number" &&
      deepGreenPct > shallowGreenPct &&
      deepGreenPct >= 35.0 &&
      ugDeepText.includes("地下车库与覆土绿地均通过"),
  );

  // Verify underground overlay toggle
  const clearUgOverlayBtn = await wait(
    () => byTestId("l6c-overlay-clear-underground"),
    "Card 2 underground overlay active",
  );
  clearUgOverlayBtn.click();
  const showUgOverlayBtn = await wait(
    () => byTestId("l6c-overlay-show-underground"),
    "Card 2 underground overlay cleared",
  );
  checks.card2UndergroundOverlayToggleClean = Boolean(showUgOverlayBtn);

  // ── 5. Card ③-A Spatial Hydrology: Empty DEM C3 -> Bowl DEM + LID ──
  const runHydroBtn1 = await wait(
    () => {
      const el = byTestId("l6c-run-spatial-hydrology");
      return el && !el.disabled ? el : null;
    },
    "Card 3A hydrology run button ready for empty DEM",
  );
  runHydroBtn1.click();
  await wait(
    () =>
      engineeringLogs("/harness-engineering/spatial-hydrology").length === 1 &&
      Boolean(byTestId("l6c-result-spatial-hydrology")),
    "Card 3A missing-DEM hydrology result rendered",
  );
  const hyMissLog = engineeringLogs("/harness-engineering/spatial-hydrology")[0];
  const hyMissText = byTestId("l6c-result-spatial-hydrology")?.textContent || "";
  checks.card3HydrologyMissingDemC3Honest = Boolean(
    hyMissLog.status === 200 &&
      hyMissLog.json?.status === "insufficient_data" &&
      hyMissLog.json?.reason_code === "MISSING_DEM_OR_SUBCATCHMENTS" &&
      hyMissLog.json?.persisted === false &&
      hyMissText.includes("数据不足") &&
      hyMissText.includes("缺失水文地形输入"),
  );

  // Fill synthetic bowl elevation points + LID ratios
  const hydroElevInput = byAria("水文高程点 JSON");
  openParentDetails(hydroElevInput);
  setVal(hydroElevInput, JSON.stringify(fixtures.bowlElevationPoints));
  setVal(byAria("生物滞留带占比"), "20");
  setVal(byAria("透水铺装占比"), "30");
  setVal(byAria("绿色屋顶占比"), "25");
  await delay(40);

  const runHydroBtn2 = await wait(
    () => {
      const el = byTestId("l6c-run-spatial-hydrology");
      return el && !el.disabled ? el : null;
    },
    "Card 3A hydrology run button ready for bowl DEM + LID",
  );
  runHydroBtn2.click();
  await wait(
    () => engineeringLogs("/harness-engineering/spatial-hydrology").length === 2,
    "Card 3A bowl DEM hydrology response received",
    400,
    50,
  );
  await delay(80);
  const hyBowlLog = engineeringLogs("/harness-engineering/spatial-hydrology")[1];
  const hyBowlJson = hyBowlLog.json || {};
  const hyBowlText = byTestId("l6c-result-spatial-hydrology")?.textContent || "";
  const hotspotCount = Array.isArray(hyBowlJson.inundation_hotspots) ? hyBowlJson.inundation_hotspots.length : 0;
  summary.spatialHydrology = {
    status: hyBowlJson.status,
    engine_backend: hyBowlJson.engine_backend,
    simulation_id: hyBowlJson.simulation_id,
    annual_runoff_control_rate_pct: hyBowlJson.annual_runoff_control_rate_pct,
    lid_mitigated_peak_discharge_m3_s: hyBowlJson.lid_mitigated_peak_discharge_m3_s,
    hotspot_count: hotspotCount,
  };
  checks.card3HydrologyBowlAndLidRendered = Boolean(
    hyBowlLog.status === 200 &&
      (hyBowlJson.status === "ok" || hyBowlJson.status === "blocked") &&
      hyBowlJson.persisted === true &&
      typeof hyBowlJson.simulation_id === "string" &&
      hyBowlJson.simulation_id.startsWith("sfs_") &&
      (hyBowlJson.engine_backend === "pyswmm_multi_subcatchment" ||
        hyBowlJson.engine_backend === "builtin_scs_cn_routing") &&
      typeof hyBowlJson.annual_runoff_control_rate_pct === "number" &&
      Number.isFinite(hyBowlJson.annual_runoff_control_rate_pct) &&
      typeof hyBowlJson.lid_mitigated_peak_discharge_m3_s === "number" &&
      hyBowlJson.lid_mitigated_peak_discharge_m3_s > 0 &&
      hotspotCount >= 1 &&
      (hyBowlText.includes("PySWMM5 多子汇水区") || hyBowlText.includes("SCS-CN 兜底路由")) &&
      hyBowlText.includes("m³/s") &&
      hyBowlText.includes(`${hotspotCount} 处`),
  );

  // ── 6. Card ③-B Wind Ventilation FAI: Empty Wind C3 -> 180° Wind -> Overlay Toggle ──
  const runWindBtn1 = await wait(
    () => {
      const el = byTestId("l6c-run-wind-ventilation");
      return el && !el.disabled ? el : null;
    },
    "Card 3B wind run button ready for empty wind direction",
  );
  runWindBtn1.click();
  await wait(
    () =>
      engineeringLogs("/harness-engineering/wind-ventilation").length === 1 &&
      Boolean(byTestId("l6c-result-wind-ventilation")),
    "Card 3B missing-wind result rendered",
  );
  const windMissLog = engineeringLogs("/harness-engineering/wind-ventilation")[0];
  const windMissText = byTestId("l6c-result-wind-ventilation")?.textContent || "";
  checks.card3WindMissingDirectionC3Honest = Boolean(
    windMissLog.status === 200 &&
      windMissLog.json?.status === "insufficient_data" &&
      windMissLog.json?.reason_code === "MISSING_WIND_ROSE" &&
      windMissLog.json?.persisted === false &&
      windMissText.includes("数据不足") &&
      windMissText.includes("缺失风场气象输入"),
  );

  setVal(byAria("主导风向方位角"), "180");
  await delay(40);
  const runWindBtn2 = await wait(
    () => {
      const el = byTestId("l6c-run-wind-ventilation");
      return el && !el.disabled ? el : null;
    },
    "Card 3B wind run button ready for 180 deg run",
  );
  runWindBtn2.click();
  await wait(
    () => engineeringLogs("/harness-engineering/wind-ventilation").length === 2,
    "Card 3B wind 180 deg response received",
  );
  await delay(80);
  const wind180Log = engineeringLogs("/harness-engineering/wind-ventilation")[1];
  const wind180Json = wind180Log.json || {};
  const wind180Text = byTestId("l6c-result-wind-ventilation")?.textContent || "";
  const corridorCount = Array.isArray(wind180Json.corridors) ? wind180Json.corridors.length : 0;
  summary.windVentilation = {
    status: wind180Json.status,
    simulation_id: wind180Json.simulation_id,
    mean_fai: wind180Json.mean_fai,
    max_fai: wind180Json.max_fai,
    ventilation_tier: wind180Json.ventilation_tier,
    corridor_count: corridorCount,
  };
  checks.card3Wind180FaiTierAndCorridorsRendered = Boolean(
    wind180Log.status === 200 &&
      (wind180Json.status === "ok" || wind180Json.status === "blocked") &&
      wind180Json.persisted === true &&
      typeof wind180Json.simulation_id === "string" &&
      wind180Json.simulation_id.startsWith("sfs_") &&
      typeof wind180Json.mean_fai === "number" &&
      Number.isFinite(wind180Json.mean_fai) &&
      typeof wind180Json.max_fai === "number" &&
      Number.isFinite(wind180Json.max_fai) &&
      ["smooth", "moderate", "wind_blocking"].includes(wind180Json.ventilation_tier) &&
      corridorCount >= 1 &&
      (wind180Text.includes("通风顺畅") || wind180Text.includes("中等风阻") || wind180Text.includes("风墙阻断")) &&
      wind180Text.includes(`${corridorCount} 条`),
  );

  const clearWindOverlayBtn = await wait(
    () => byTestId("l6c-overlay-clear-wind"),
    "Card 3B wind overlay active",
  );
  clearWindOverlayBtn.click();
  const showWindOverlayBtn = await wait(
    () => byTestId("l6c-overlay-show-wind"),
    "Card 3B wind overlay cleared",
  );
  showWindOverlayBtn.click();
  const restoredWindOverlayBtn = await wait(
    () => byTestId("l6c-overlay-clear-wind"),
    "Card 3B wind overlay restored",
  );
  checks.card3WindOverlayToggleClean = Boolean(restoredWindOverlayBtn);

  // ── 7. Card ④ Municipal Capacity (Zone I Severe Cold) & NIMBY Waste Transfer Violation ──
  setVal(byAria("居住计容建面"), "40000");
  setVal(byAria("商业计容建面"), "10000");
  setVal(byAria("市政气候分区"), "I");
  await delay(40);

  const runMuniBtn1 = await wait(
    () => {
      const el = byTestId("l6c-run-municipal-capacity");
      return el && !el.disabled ? el : null;
    },
    "Card 4 municipal run button ready for Zone I check",
  );
  runMuniBtn1.click();
  await wait(
    () =>
      engineeringLogs("/harness-engineering/municipal-capacity").length === 1 &&
      Boolean(byTestId("l6c-result-municipal-capacity")),
    "Card 4 Zone I municipal demands rendered",
  );
  await delay(80);
  const muniZone1Log = engineeringLogs("/harness-engineering/municipal-capacity")[0];
  const muniZone1Json = muniZone1Log.json || {};
  const muniZone1Text = byTestId("l6c-result-municipal-capacity")?.textContent || "";
  const dem = muniZone1Json.demands || {};
  // Exact engineering formulas:
  // water = 40000*0.0055 + 10000*0.0080 = 300.0 m3/day
  // sewage = 300.0 * 0.85 = 255.0 m3/day
  // electric = (40000*45 + 10000*90)/1000 * 0.75 = 2025.0 kW
  // heating (Zone I) = (40000*42 + 10000*65)/1e6 = 2.33 MW
  summary.municipalZone1 = {
    status: muniZone1Json.status,
    capacity_balance_status: muniZone1Json.capacity_balance?.status,
    demands: dem,
  };
  checks.card4MunicipalZone1DemandsAndHonestInsufficientSupply = Boolean(
    muniZone1Log.status === 200 &&
      Math.abs((dem.water_demand_m3_day ?? -1) - 300.0) < 1e-6 &&
      Math.abs((dem.sewage_discharge_m3_day ?? -1) - 255.0) < 1e-6 &&
      Math.abs((dem.electric_load_kw ?? -1) - 2025.0) < 1e-6 &&
      typeof dem.district_heating_load_mw === "number" &&
      Math.abs(dem.district_heating_load_mw - 2.33) < 1e-4 &&
      muniZone1Json.capacity_balance?.status === "insufficient_data" &&
      muniZone1Json.status === "insufficient_data" &&
      muniZone1Text.includes("300 m³/d") &&
      muniZone1Text.includes("255 m³/d") &&
      muniZone1Text.includes("2,025 kW") &&
      muniZone1Text.includes("2.33 MW") &&
      muniZone1Text.includes("数据不足（未实测）"),
  );

  // Add nearby waste_transfer_station (<15m from residential receptor) -> blocked (NIMBY_BUFFER_VIOLATION)
  const facInput = byAria("市政邻避设施 JSON");
  const recInput = byAria("敏感保护目标 JSON");
  openParentDetails(facInput);
  setVal(facInput, JSON.stringify(fixtures.nimbyFacilities));
  setVal(recInput, JSON.stringify(fixtures.nimbyReceptors));
  await delay(40);

  const runMuniBtn2 = await wait(
    () => {
      const el = byTestId("l6c-run-municipal-capacity");
      return el && !el.disabled ? el : null;
    },
    "Card 4 municipal run button ready for NIMBY check",
  );
  runMuniBtn2.click();
  await wait(
    () => engineeringLogs("/harness-engineering/municipal-capacity").length === 2,
    "Card 4 NIMBY violation response received",
  );
  await delay(80);
  const muniNimbyLog = engineeringLogs("/harness-engineering/municipal-capacity")[1];
  const muniNimbyJson = muniNimbyLog.json || {};
  const muniNimbyText = byTestId("l6c-result-municipal-capacity")?.textContent || "";
  summary.municipalNimby = {
    status: muniNimbyJson.status,
    reason_code: muniNimbyJson.reason_code,
    audit_id: muniNimbyJson.audit_id,
    nimby_status: muniNimbyJson.nimby_siting?.status,
  };
  checks.card4MunicipalNimbyBlockedRendered = Boolean(
    muniNimbyLog.status === 200 &&
      muniNimbyJson.status === "blocked" &&
      muniNimbyJson.reason_code === "NIMBY_BUFFER_VIOLATION" &&
      muniNimbyJson.nimby_siting?.status === "blocked" &&
      muniNimbyJson.persisted === true &&
      typeof muniNimbyJson.audit_id === "string" &&
      muniNimbyJson.audit_id.startsWith("mca_") &&
      muniNimbyText.includes("NIMBY_BUFFER_VIOLATION") &&
      muniNimbyText.includes("阻断/违规") &&
      muniNimbyText.includes("邻避选址核查"),
  );

  // ── 8. Verify Delivery Dossier includes `engineering_fields_summary` cleanly ──
  const dossierRes = await window.fetch(`${apiBaseUrl}/api/v1/harness-delivery/dossier`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-UD-Token": token,
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify({
      project_id: pid,
      generate_figures: false,
    }),
  });
  const dossierPayload = await dossierRes.json();
  const ef = dossierPayload?.dossier?.engineering_fields_summary || null;
  summary.dossierEngineeringFields = ef
    ? {
        hasGrading: Boolean(ef.latest_terrain_grading),
        hasUnderground: Boolean(ef.latest_underground_space),
        hasHydrology: Boolean(ef.latest_spatial_hydrology),
        hasWind: Boolean(ef.latest_wind_ventilation),
        hasMunicipal: Boolean(ef.latest_municipal_capacity),
        markdownLen: typeof ef.markdown_summary === "string" ? ef.markdown_summary.length : 0,
      }
    : null;
  checks.deliveryDossierIncludesEngineeringFieldsSummary = Boolean(
    dossierRes.status === 200 &&
      ef &&
      ef.latest_terrain_grading?.plan_id === vgSlopedJson.plan_id &&
      ef.latest_underground_space?.study_id === ugDeepJson.study_id &&
      ef.latest_spatial_hydrology?.simulation_id === hyBowlJson.simulation_id &&
      ef.latest_wind_ventilation?.simulation_id === wind180Json.simulation_id &&
      ef.latest_municipal_capacity?.audit_id === muniNimbyJson.audit_id &&
      typeof ef.markdown_summary === "string" &&
      ef.markdown_summary.length > 20,
  );

  // ── 9. Map Canvas Intact & Zero Renderer Page Errors ──
  checks.mapCanvasIntactThroughout = Boolean(document.querySelector(".maplibregl-canvas"));
  checks.zeroPageErrors = Boolean(window.__l6cQa) && window.__l6cQa.pageErrors.length === 0;

  return {
    checks,
    summary,
    pageErrors: window.__l6cQa?.pageErrors || [],
  };

  function assertCondition(cond, msg) {
    if (!cond) throw new Error(msg);
  }
}

async function mainElectron() {
  const fixtures = JSON.parse(fs.readFileSync(fixturesPath, "utf-8"));
  const preloadPath = path.join(scratchDir, "l6c-preload.cjs");
  fs.writeFileSync(preloadPath, PRELOAD_TEMPLATE, "utf-8");

  const ses = session.fromPartition("l6c-offline-e2e");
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

  // Electron 35+ single-arg console-message listener (filtering ONLY Chromium's benign ResizeObserver loop notice)
  const isBenignResizeObserverMsg = (msg) =>
    /^ResizeObserver loop (completed with undelivered notifications|limit exceeded)\.?$/i.test(
      String(msg || "").trim(),
    );
  win.webContents.on("console-message", (ev) => {
    const level = ev?.level;
    const message = String(ev?.message ?? "");
    if ((level === 3 || level === "error") && !isBenignResizeObserverMsg(message)) {
      consoleErrors.push(message);
    }
  });
  win.webContents.on("render-process-gone", (_ev, details) => {
    renderCrashed = true;
    consoleErrors.push(`render-process-gone: ${details?.reason || "unknown"}`);
  });

  await win.loadURL(`${apiBase}/?token=${encodeURIComponent(sessionToken)}#/diagnosis`);

  const script = `(${runBrowserAssertions.toString()})(${JSON.stringify(fixtures)}, ${JSON.stringify(
    sessionToken,
  )}, ${JSON.stringify(apiBase)}, ${JSON.stringify(projectId)})`;
  const browserReport = await win.webContents.executeJavaScript(script, true);

  const checks = browserReport.checks;
  checks.zeroOutboundNetworkRequests = outboundRequests.length === 0;
  checks.zeroConsoleErrors = consoleErrors.length === 0;
  checks.zeroRenderCrashes = !renderCrashed;

  fs.writeFileSync(
    reportPath,
    JSON.stringify(
      {
        checks,
        summary: browserReport.summary,
        outboundRequests,
        consoleErrors,
        pageErrors: browserReport.pageErrors,
      },
      null,
      2,
    ),
    "utf-8",
  );

  if (outboundRequests.length > 0) console.error("outboundRequests:", outboundRequests);
  if (consoleErrors.length > 0) console.error("consoleErrors:", consoleErrors);
  if (browserReport.pageErrors.length > 0) console.error("pageErrors:", browserReport.pageErrors);

  win.destroy();

  assert.deepEqual(outboundRequests, [], "Expected zero outbound network requests");
  assert.deepEqual(consoleErrors, [], "Expected zero console errors");
  assert.deepEqual(browserReport.pageErrors, [], "Expected zero page errors");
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
