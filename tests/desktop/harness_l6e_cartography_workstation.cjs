// Offline Full-Stack Electron + Real Python FastAPI Sidecar E2E Test for L6-E
// Statutory Planning Cartography Workstation (`控规图则与断面`).
//
// Invariants Verified:
// 1. 100% offline isolated temporary `UD_USER_DATA_DIR` with seeded local Chengdu project
//    (`workspace.duckdb` containing boundary, plots including corner parcel `plot_101`,
//    buildings with explicit `height_m` & one historical building, abutting arterial + branch
//    roads intersecting at a corner near `plot_101`, plus water) and real FastAPI sidecar
//    (`desktop/backend/main.py`) serving the real production `desktop/frontend/dist` bundle
//    inside real Electron 35+.
// 2. Zero external network requests (enforced by Electron `ses.webRequest.onBeforeRequest`).
// 3. Zero Electron 35+ single-arg `console-message` errors (filtering ONLY Chromium's benign
//    `ResizeObserver loop completed with undelivered notifications.`), zero `pageerror` /
//    `unhandledrejection` errors, and zero renderer crashes.
// 4. Initial read-only `GET /api/v1/harness-cartography/artifacts` returns `total_count === 0`
//    WITHOUT creating `harness-proposals.duckdb` on disk (both before and after opening
//    `DeliveryLoopPane` -> `delivery-tab-cartography`).
// 5. Existing `DeliveryLoopPane` sub-tabs (`s6`, `reporting`, `figures`) remain intact, with
//    `s6` active by default and zero unsolicited `/harness-cartography/` fetches prior to switch.
// 6. All 4 Statutory Planning Cartography Compilers end-to-end via live UI + sidecar:
//    - Card 1 Control Unit Sheet: auto-reads `plot_101` & abutting roads from `workspace.duckdb`,
//      enforces L6-A locked conditions (`max_far=2.4`, `max_height_m=36.0`, `kindergarten_m2=3200`)
//      alongside honest `"未核定（待补录）"` missing fields, renders live SVG `blob:` preview
//      (`<img data-testid="cartography-preview-img">` with `naturalWidth > 0`, zero
//      `dangerouslySetInnerHTML`), and passes authenticated SVG/PNG/DXF downloads.
//    - Card 2 Parametric Street Cross-Section (U-Section): mismatched redline triggers live
//      `cartography-section-width-badge` mismatch + disabled UI submit + backend HTTP 200
//      `status="blocked"` / `reason_code="SECTION_WIDTH_MISMATCH"` / `persisted=false`; balanced
//      24m collector street compiles cleanly (`status="ok"`, `width_conserved=true`, `d_to_h_ratio`
//      + enclosure label rendered, SVG/PNG/DXF downloads verified).
//    - Card 3 Continuous Streetscape Elevation & Skyline: auto-reads seeded road & buildings
//      (including historical building) + locked `max_height_m=36.0` -> `status="ok"`,
//      `projected_building_count >= 1`, `street_wall_continuity_ratio` rendered, SVG/PNG verified.
//    - Card 4 Zero-Drift Vector Spatial Structure Diagram: raw-coord spec blocked in UI
//      (`cartography-diagram-error` includes `RAW_COORDINATES_FORBIDDEN`) + direct backend HTTP
//      400 `RAW_COORDINATES_FORBIDDEN` probe; valid semantic-only spec referencing seeded
//      `axes`/`cores`/`clusters`/`gateways` compiles cleanly (`status="ok"`,
//      `zero_drift_verification.all_elements_grounded === true`, SVG contains
//      `<g id="basemap_buildings">` & `<g id="diagram_axes">`, PNG verified).
// 7. Hard Final Checks:
//    - Refresh archive (`cartography-refresh-btn`) lists all 4 compiled artifacts (`total_count=4`).
//    - `GET /artifacts` and all `GET /download` calls leave `harness-proposals.duckdb` SHA-256
//      0-byte unchanged (no `.wal`).
//    - Figure Gallery (`GET /api/v1/harness-figures/list`) contains all 4 L6-E auto-registered
//      figures with `has_svg === true` and `png_bytes > 0`.
//    - Delivery Dossier (`POST /api/v1/harness-delivery/dossier`) includes
//      `planning_cartography_summary` (read-only, 0-byte unchanged).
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

const PROJECT_ID = "l6e_e2e_site";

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

engine = sv2.SpatialEngineV2(projects_root)
engine.create_project(project_id, name="L6E法定控规图则与制图端到端测试项目", city="成都", clone_default=False)
engine.switch_project(project_id)

db = engine._get_connection(project_id)

boundary_gj = rect(-20.0, -20.0, 260.0, 220.0)
plot101_gj = rect(0.0, 0.0, 110.0, 90.0)
plot102_gj = rect(130.0, 0.0, 230.0, 90.0)
plot103_gj = rect(0.0, 110.0, 110.0, 190.0)

# Three frontage buildings north of Road 1 (y = -10m), within corridor_depth_m = 45m:
# - bldg_1: 21m standard building
# - bldg_2: 12m historical protected building
# - bldg_3: 42m taller tower (exceeds locked max_height_m=36m to also verify breach detection)
bldg1_gj = rect(10.0, 6.0, 42.0, 26.0)
bldg2_gj = rect(54.0, 8.0, 86.0, 28.0)
bldg3_gj = rect(142.0, 6.0, 178.0, 28.0)

# Road 1 (arterial, E-W, 280m, longest road -> auto-picked by Card 3; abutting south of plot_101)
# Road 2 (branch, N-S, 210m -> abutting west of plot_101; intersects Road 1 at (-10, -10) near corner!)
# Road 3 (collector, N-S, 200m -> separates plot_101 and plot_102)
road1_gj = line([(-30.0, -10.0), (250.0, -10.0)])
road2_gj = line([(-10.0, -30.0), (-10.0, 180.0)])
road3_gj = line([(120.0, -25.0), (120.0, 175.0)])

water1_gj = rect(135.0, 115.0, 225.0, 175.0)

db.execute(
    "INSERT INTO boundary VALUES (1, 'L6E控规测试片区红线', 67200.0, 104.066, 30.572, 104.070, 30.575, ST_GeomFromGeoJSON(?))",
    [json.dumps(boundary_gj)],
)
db.execute(
    """
    INSERT INTO plots VALUES
        (101, '锦城核心转角地块101', 9900.0, 104.066, 30.572, 104.068, 30.574, ST_GeomFromGeoJSON(?)),
        (102, '东侧配套居住地块102', 9000.0, 104.068, 30.572, 104.069, 30.574, ST_GeomFromGeoJSON(?)),
        (103, '北侧公共服务地块103', 8800.0, 104.066, 30.574, 104.068, 30.575, ST_GeomFromGeoJSON(?))
    """,
    [json.dumps(plot101_gj), json.dumps(plot102_gj), json.dumps(plot103_gj)],
)
db.execute(
    """
    INSERT INTO buildings VALUES
        (1, 7.0, 21.0, FALSE, 'normal', '', '', 640.0, 104.066, 30.572, 104.067, 30.573, ST_GeomFromGeoJSON(?)),
        (2, 3.0, 12.0, TRUE, 'protected', '川西历史风貌骑楼', '二级历史建筑', 640.0, 104.067, 30.572, 104.068, 30.573, ST_GeomFromGeoJSON(?)),
        (3, 14.0, 42.0, FALSE, 'normal', '', '', 792.0, 104.068, 30.572, 104.069, 30.573, ST_GeomFromGeoJSON(?))
    """,
    [json.dumps(bldg1_gj), json.dumps(bldg2_gj), json.dumps(bldg3_gj)],
)
db.execute(
    """
    INSERT INTO roads VALUES
        (1, 'osm_l6e_r1', '天府核心主干路', 'primary', 1, '主干路', 280.0, 104.066, 30.572, 104.070, 30.573, ST_GeomFromGeoJSON(?)),
        (2, 'osm_l6e_r2', '文创西支路', 'residential', 3, '支路', 210.0, 104.066, 30.572, 104.067, 30.575, ST_GeomFromGeoJSON(?)),
        (3, 'osm_l6e_r3', '锦城东次干路', 'secondary', 2, '次干路', 200.0, 104.067, 30.572, 104.068, 30.575, ST_GeomFromGeoJSON(?))
    """,
    [json.dumps(road1_gj), json.dumps(road2_gj), json.dumps(road3_gj)],
)
db.execute(
    "INSERT INTO water VALUES (1, '锦城生态水系', 'water', 104.068, 30.573, 104.069, 30.575, ST_GeomFromGeoJSON(?))",
    [json.dumps(water1_gj)],
)
# Populate minimal valid rows in auxiliary tables so SpatialEngineV2 startup never mutates empty schemas
db.execute(
    "INSERT INTO landuse VALUES (1, 1, 'R2', 'R2', '#facc15', 9900.0, 104.066, 30.572, 104.068, 30.574, ST_GeomFromGeoJSON(?))",
    [json.dumps(plot101_gj)],
)
db.execute(
    "INSERT INTO rails VALUES (1, 'rl_l6e_1', '地铁1号线走廊', 'rail', 104.066, 30.572, 104.070, 30.573, ST_GeomFromGeoJSON(?))",
    [json.dumps(line([(-20.0, -16.0), (240.0, -16.0)]))],
)
db.execute(
    "INSERT INTO poi VALUES (1, '锦城社区服务点', 'retail', '天府核心主干路1号', 104.067, 30.573, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(50.0, 45.0))],
)
db.execute(
    "INSERT INTO traffic VALUES (1, '主干支路交叉口', 'node', 520.0, 0.31, 104.066, 30.572, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(-10.0, -10.0))],
)
db.execute(
    "INSERT INTO gvi VALUES (1, 24.0, 38.0, 26.0, 12.0, 18.0, 104.067, 30.573, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(45.0, 0.0))],
)
db.execute(
    "INSERT INTO nlp VALUES (1, 0.80, '风貌', 'survey', '沿街历史骑楼风貌良好', 104.067, 30.573, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(65.0, 15.0))],
)

engine.ensure_project_initialized(project_id)
engine.build_fused_plots_table(project_id)
db.execute("CHECKPOINT")
engine._connections.pop(project_id).close()

ws_path = projects_root / project_id / "workspace.duckdb"
ws_sha = hashlib.sha256(ws_path.read_bytes()).hexdigest()

raw_coord_diagram_spec = {
    "cores": [{"ref": "plot_101", "lon": 104.08, "lat": 30.67}],
}

valid_diagram_spec = {
    "axes": [
        {"id": "AX-1", "label": "天府核心活力主轴", "style": "primary", "road_refs": ["road_1"]},
        {"id": "AX-2", "label": "文创西慢行联系带", "style": "green", "road_refs": ["road_2"]},
    ],
    "cores": [
        {"id": "CORE-1", "label": "锦城核心公服节点", "tier": "primary", "parcel_ref": "plot_101"},
        {"id": "CORE-2", "label": "滨水文化次节点", "tier": "secondary", "parcel_ref": "plot_103"},
    ],
    "clusters": [
        {"id": "CL-1", "label": "核心综合更新组团", "member_refs": ["plot_101", "plot_102"]},
    ],
    "gateways": [
        {"id": "GW-1", "label": "西侧形象门户", "ref": "bldg_1", "toward_ref": "plot_102"},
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
            "rawCoordDiagramSpec": raw_coord_diagram_spec,
            "validDiagramSpec": valid_diagram_spec,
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
import xml.etree.ElementTree as ET
from pathlib import Path
import duckdb
import ezdxf

project_dir = Path(sys.argv[1])
project_id = sys.argv[2]
expected_ws_sha = sys.argv[3]

ws_path = project_dir / "workspace.duckdb"
ws_wal_path = project_dir / "workspace.duckdb.wal"
prop_path = project_dir / "harness-proposals.duckdb"
prop_wal_path = project_dir / "harness-proposals.duckdb.wal"
carto_dir = project_dir / "harness_exports" / "cartography"

ws_sha_after = hashlib.sha256(ws_path.read_bytes()).hexdigest()
wal_exists = ws_wal_path.exists()

tables_counts = {}
section_design_kinds = {}
figure_tools = []
if prop_path.exists():
    con = duckdb.connect(str(prop_path), read_only=True)
    try:
        for tbl in (
            "planning_conditions_ledger",
            "control_unit_sheets",
            "street_section_designs",
            "structure_diagram_layouts",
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
        if tables_counts.get("street_section_designs", 0) > 0:
            rows = con.execute(
                "SELECT design_kind, COUNT(*) FROM main.street_section_designs WHERE project_id = ? GROUP BY design_kind",
                [project_id],
            ).fetchall()
            section_design_kinds = {str(k): int(v) for k, v in rows}
        if tables_counts.get("harness_figures", 0) > 0:
            rows = con.execute(
                "SELECT DISTINCT source_tool FROM main.harness_figures WHERE project_id = ? ORDER BY source_tool ASC",
                [project_id],
            ).fetchall()
            figure_tools = [str(r[0]) for r in rows]
    finally:
        con.close()

svg_files_checked = 0
svg_all_xml_valid = True
dxf_files_checked = 0
dxf_all_ezdxf_valid = True
if carto_dir.is_dir():
    for svg_f in sorted(carto_dir.glob("*.svg")):
        svg_files_checked += 1
        try:
            root = ET.fromstring(svg_f.read_text(encoding="utf-8"))
            if not root.tag.endswith("svg"):
                svg_all_xml_valid = False
        except Exception:
            svg_all_xml_valid = False
    for dxf_f in sorted(carto_dir.glob("*.dxf")):
        dxf_files_checked += 1
        try:
            doc = ezdxf.readfile(str(dxf_f))
            if doc.dxfversion != "AC1024":
                dxf_all_ezdxf_valid = False
        except Exception:
            dxf_all_ezdxf_valid = False

out = {
    "workspaceSha256Before": expected_ws_sha,
    "workspaceSha256After": ws_sha_after,
    "workspaceZeroByteIdentical": (ws_sha_after == expected_ws_sha) and (not wal_exists),
    "workspaceWalExists": wal_exists,
    "proposalsDbExists": prop_path.exists(),
    "proposalsWalExists": prop_wal_path.exists(),
    "tablesCounts": tables_counts,
    "sectionDesignKinds": section_design_kinds,
    "figureTools": figure_tools,
    "svgFilesChecked": svg_files_checked,
    "svgAllXmlValid": svg_all_xml_valid and svg_files_checked >= 4,
    "dxfFilesChecked": dxf_files_checked,
    "dxfAllEzdxfValid": dxf_all_ezdxf_valid and dxf_files_checked >= 2,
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
      const port = typeof addr === "object" && addr ? addr.port : 18767;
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
        timeout: opts.timeoutMs || 20000,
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
            resolve({
              status: res.statusCode,
              headers: res.headers,
              json: body ? JSON.parse(body) : null,
              raw: body,
            });
          } catch {
            resolve({ status: res.statusCode, headers: res.headers, json: null, raw: body });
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

function httpRequestBytes(urlStr, opts = {}) {
  return new Promise((resolve, reject) => {
    const method = (opts.method || "GET").toUpperCase();
    const headers = { ...(opts.headers || {}) };
    const req = http.request(
      urlStr,
      {
        method,
        headers,
        timeout: opts.timeoutMs || 20000,
        agent: false,
      },
      (res) => {
        const chunks = [];
        res.on("data", (chunk) => {
          chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
        });
        res.on("end", () => {
          resolve({
            status: res.statusCode,
            headers: res.headers,
            buffer: Buffer.concat(chunks),
          });
        });
      },
    );
    req.on("error", reject);
    req.on("timeout", () => {
      req.destroy(new Error("HTTP_TIMEOUT"));
    });
    req.end();
  });
}

function isValidPngBuffer(buf) {
  if (!Buffer.isBuffer(buf) || buf.length < 32) return false;
  const sig = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  return buf.subarray(0, 8).equals(sig);
}

function hasSecurityAndGbHeaders(headers) {
  return (
    String(headers["x-ud-gb45438-standard"] || "") === "GB 45438-2025" &&
    String(headers["x-content-type-options"] || "").toLowerCase() === "nosniff"
  );
}

async function waitForSidecarReady(apiBase, token, projectId, timeoutMs = 45000) {
  const deadline = Date.now() + timeoutMs;
  let lastErr = "not_started";
  while (Date.now() < deadline) {
    try {
      const health = await httpRequestJson(`${apiBase}/api/v1/system/health`, { timeoutMs: 3000 });
      if (health.status === 200) {
        // Strictly read-only cartography artifacts probe (never creates harness-proposals.duckdb)
        const art = await httpRequestJson(
          `${apiBase}/api/v1/harness-cartography/artifacts?project_id=${encodeURIComponent(projectId)}`,
          {
            headers: { "X-UD-Token": token, Authorization: `Bearer ${token}` },
            timeoutMs: 3000,
          },
        );
        if (art.status === 200 && art.json && art.json.project_id === projectId) {
          return art.json;
        }
        lastErr = `artifacts HTTP ${art.status}: ${String(art.raw || "").slice(0, 160)}`;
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

    const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-l6e-e2e-"));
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

      // 1. Seed isolated realistic Chengdu project & capture workspace.duckdb SHA-256 BEFORE launching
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

      const startupArtifacts = await waitForSidecarReady(apiBase, sessionToken, PROJECT_ID, 45000);
      assert.equal(
        startupArtifacts.total_count,
        0,
        "Initial read-only GET /api/v1/harness-cartography/artifacts must return total_count === 0",
      );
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
        UD_L6E_SCRATCH: scratch,
        UD_L6E_ELECTRON_DATA: electronUserDataDir,
        UD_L6E_API_BASE: apiBase,
        UD_L6E_SESSION_TOKEN: sessionToken,
        UD_L6E_PROJECT_ID: PROJECT_ID,
        UD_L6E_FIXTURES_PATH: fixturesPath,
        UD_L6E_REPORT_PATH: electronReportPath,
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
          timeout: 165000,
        },
      );
      if (elecRes.timedOut) {
        throw new Error(
          `Electron E2E runner timed out after 165000ms.\nSidecar stderr tail:\n${sidecarStderr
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

      // 5. Verify DuckDB persistence, SVG/DXF parse integrity & 0-byte workspace.duckdb immutability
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
        "compile_control_unit_sheet",
        "compile_spatial_structure_diagram",
        "compile_street_cross_section",
        "compile_streetscape_elevation",
      ];

      checks.persistedControlUnitSheetsInDb = (dbAudit.tablesCounts.control_unit_sheets || 0) === 1;
      checks.persistedStreetSectionAndElevationDesignsInDb = Boolean(
        (dbAudit.tablesCounts.street_section_designs || 0) === 2 &&
          (dbAudit.sectionDesignKinds.cross_section || 0) === 1 &&
          (dbAudit.sectionDesignKinds.streetscape_elevation || 0) === 1,
      );
      checks.persistedStructureDiagramLayoutsInDb = (dbAudit.tablesCounts.structure_diagram_layouts || 0) === 1;
      checks.persistedAllFourL6eFiguresInDb = expectedFigureTools.every((t) =>
        (dbAudit.figureTools || []).includes(t),
      );
      checks.persistedSvgAndDxfFilesRoundtripValid = Boolean(
        dbAudit.svgAllXmlValid === true && dbAudit.dxfAllEzdxfValid === true,
      );
      checks.workspaceDuckDbZeroByteIdentical = dbAudit.workspaceZeroByteIdentical === true;

      const totalChecks = Object.keys(checks).length;
      const failedChecks = Object.keys(checks).filter((k) => !checks[k]);

      console.log(
        "l6e_cartography_workstation:",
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
              sectionDesignKinds: dbAudit.sectionDesignKinds,
              figureTools: dbAudit.figureTools,
              svgFilesChecked: dbAudit.svgFilesChecked,
              svgAllXmlValid: dbAudit.svgAllXmlValid,
              dxfFilesChecked: dbAudit.dxfFilesChecked,
              dxfAllEzdxfValid: dbAudit.dxfAllEzdxfValid,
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

const scratchDir = process.env.UD_L6E_SCRATCH;
const electronDataDir = process.env.UD_L6E_ELECTRON_DATA;
const apiBase = process.env.UD_L6E_API_BASE;
const sessionToken = process.env.UD_L6E_SESSION_TOKEN;
const projectId = process.env.UD_L6E_PROJECT_ID || PROJECT_ID;
const fixturesPath = process.env.UD_L6E_FIXTURES_PATH;
const reportPath = process.env.UD_L6E_REPORT_PATH;

app.setPath("userData", electronDataDir);
app.commandLine.appendSwitch("use-angle", "swiftshader");

const BENIGN_RESIZE_OBSERVER_MSG = "ResizeObserver loop completed with undelivered notifications.";

const PRELOAD_TEMPLATE = `
"use strict";
const { contextBridge, webFrame } = require("electron");

const runtimeConfig = {
  apiBaseUrl: ${JSON.stringify(apiBase)},
  sessionToken: ${JSON.stringify(sessionToken)},
  version: "7.3.0-l6e-e2e",
  shellVersion: "7.3.0-l6e-e2e",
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
      let search = "";
      try {
        const parsed = new URL(urlStr, window.location.origin);
        pathname = parsed.pathname;
        search = parsed.search;
      } catch {}
      const method = ((init && init.method) || "GET").toUpperCase();
      const res = await origFetch(input, init);
      if (pathname.includes("/harness-cartography/")) {
        const contentType = res.headers.get("Content-Type") || "";
        const isBinaryDownload = pathname.endsWith("/download");
        let json = null;
        if (!isBinaryDownload && contentType.includes("json")) {
          try {
            json = await res.clone().json();
          } catch {}
        }
        httpLog.push({
          method,
          path: pathname,
          search,
          status: res.status,
          contentType,
          gb45438Standard: res.headers.get("X-UD-GB45438-Standard") || null,
          json,
        });
      }
      return res;
    };
    window.__l6eQa = { pageErrors, httpLog };
  })();
\`);
`;

// ── Browser Phase 1: Boot -> Open HarnessPanel -> Open DeliveryLoopPane -> Verify Intact Sub-Tabs
//                     -> Switch to `控规图则与断面` (`delivery-tab-cartography`) -> Verify Read-Only 0 State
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
  const cartoLogs = (method, suffix) =>
    (window.__l6eQa?.httpLog || []).filter(
      (entry) => entry.method === method && entry.path.endsWith(suffix),
    );

  const checks = {};
  const summary = {};

  // 1. Wait for production map canvas & bottom toolbar "方案推演" button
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

  // 2. Open HarnessPanel on r0 (zero DB creation) -> click "成果交付" tab to mount DeliveryLoopPane
  r0Btn.click();
  const deliveryNavBtn = await wait(
    () => document.querySelector('nav[aria-label="工作站模块"] button[title="推敲与交付 · 成果交付"]'),
    "HarnessPanel 工作站模块 -> 成果交付 tab mounted",
  );
  await delay(80);
  checks.zeroUnsolicitedCartographyOnDefaultR0 = (window.__l6eQa?.httpLog || []).length === 0;

  deliveryNavBtn.click();
  const tabS6 = await wait(() => byTestId("delivery-tab-s6"), "DeliveryLoopPane delivery-tab-s6 mounted");
  const tabReporting = byTestId("delivery-tab-reporting");
  const tabFigures = byTestId("delivery-tab-figures");
  const tabCartography = byTestId("delivery-tab-cartography");
  await delay(100);

  checks.existingDeliverySubTabsIntactAndDefaultS6 = Boolean(
    tabS6 &&
      tabReporting &&
      tabFigures &&
      tabCartography &&
      tabS6.getAttribute("aria-pressed") === "true" &&
      tabReporting.getAttribute("aria-pressed") === "false" &&
      tabFigures.getAttribute("aria-pressed") === "false" &&
      tabCartography.getAttribute("aria-pressed") === "false" &&
      tabCartography.textContent.trim() === "控规图则与断面" &&
      !byTestId("cartography-artifacts-card"),
  );
  checks.zeroUnsolicitedCartographyOnDefaultS6 = (window.__l6eQa?.httpLog || []).length === 0;

  // 3. Switch to `控规图则与断面` (`delivery-tab-cartography`) -> read-only GET /artifacts returns 0
  tabCartography.click();
  const artifactsCard = await wait(
    () =>
      byTestId("cartography-artifacts-card") &&
      cartoLogs("GET", "/harness-cartography/artifacts").length >= 1
        ? byTestId("cartography-artifacts-card")
        : null,
    "cartography-artifacts-card mounted and initial GET /artifacts completed",
  );
  await wait(() => {
    const refreshBtn = byTestId("cartography-refresh-btn");
    return refreshBtn && !refreshBtn.disabled;
  }, "initial artifacts load settled");
  await delay(80);

  const initialArtLog = cartoLogs("GET", "/harness-cartography/artifacts")[0];
  const initialArtJson = initialArtLog?.json || {};
  const initialCardText = artifactsCard.textContent || "";
  summary.initialArtifacts = {
    total_count: initialArtJson.total_count,
    counts: initialArtJson.counts,
  };
  checks.cartographyTabLoadsEmptyArchiveReadOnly = Boolean(
    tabCartography.getAttribute("aria-pressed") === "true" &&
      initialArtLog.status === 200 &&
      initialArtJson.total_count === 0 &&
      Array.isArray(initialArtJson.items) &&
      initialArtJson.items.length === 0 &&
      initialCardText.includes("共 0 份") &&
      initialCardText.includes("尚无已编控规图则卡"),
  );

  return { checks, summary };
}

// ── Browser Phase 2: All 4 Cartography Compilers + Live Preview + Client Guards + Archive Refresh
async function runBrowserPhase2(fixtures) {
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const wait = async (fn, why, maxSteps = 320, stepMs = 50) => {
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
  const cartoLogs = (method, suffix) =>
    (window.__l6eQa?.httpLog || []).filter(
      (entry) => entry.method === method && entry.path.endsWith(suffix),
    );
  const waitEnabled = (testId, why) =>
    wait(() => {
      const el = byTestId(testId);
      return el && !el.disabled ? el : null;
    }, why);
  const waitPreviewLoaded = (prevBlobSrc, why) =>
    wait(() => {
      const img = byTestId("cartography-preview-img");
      if (!img) return null;
      const src = String(img.getAttribute("src") || "");
      if (!src.startsWith("blob:") || src === prevBlobSrc) return null;
      return img.complete && img.naturalWidth > 0 ? img : null;
    }, why, 300, 50);

  const checks = {};
  const summary = {};
  const artifactIds = {};

  // ── Card 1: Parcel-Level Statutory Control Unit Sheet (`控规分地块法定图则卡`) ──
  // Leave parcel_ref / geometry / roads empty to prove automatic grounding from workspace.duckdb
  const prevPreviewSrc1 = String(byTestId("cartography-preview-img")?.getAttribute("src") || "");
  (await waitEnabled("cartography-sheet-compile-btn", "Card 1 compile button ready")).click();
  await wait(
    () => cartoLogs("POST", "/harness-cartography/control-unit-sheet").length === 1,
    "Card 1 POST /control-unit-sheet completed",
    360,
    50,
  );
  const sheetPreviewImg = await waitPreviewLoaded(
    prevPreviewSrc1,
    "Card 1 live SVG blob preview img loaded with naturalWidth > 0",
  );
  await waitEnabled("cartography-sheet-compile-btn", "Card 1 idle after compile");
  await delay(100);

  const sheetLog = cartoLogs("POST", "/harness-cartography/control-unit-sheet")[0];
  const sheetJson = sheetLog?.json || {};
  const sheetCardText = byTestId("cartography-card-sheet")?.textContent || "";
  const previewContainer = sheetPreviewImg.parentElement;
  const inlineSvgInsidePreview = previewContainer ? previewContainer.querySelector("svg") : null;

  const mandatoryInds = Array.isArray(sheetJson.mandatory_indicators) ? sheetJson.mandatory_indicators : [];
  const guidanceInds = Array.isArray(sheetJson.guidance_indicators) ? sheetJson.guidance_indicators : [];
  const farInd = mandatoryInds.find((i) => i.key === "max_far" || i.key === "far");
  const heightInd = mandatoryInds.find((i) => i.key === "max_height_m");
  const missingInd = [...mandatoryInds, ...guidanceInds].find((i) => i.display === "未核定（待补录）");

  artifactIds.controlUnitSheet = sheetJson.artifact_id || sheetJson.sheet_id || "";
  summary.controlUnitSheet = {
    status: sheetJson.status,
    artifact_id: artifactIds.controlUnitSheet,
    parcel_ref: sheetJson.parcel_ref,
    scale_denominator: sheetJson.scale_denominator,
    analysis_crs: sheetJson.analysis_crs,
    metrics: sheetJson.metrics,
    locked_active: sheetJson.locked_conditions_meta?.locked_active,
    previewNaturalWidth: sheetPreviewImg.naturalWidth,
    previewNaturalHeight: sheetPreviewImg.naturalHeight,
  };

  checks.card1ControlUnitSheetCompiledWithLockedAndMissingParity = Boolean(
    sheetLog.status === 200 &&
      sheetJson.status === "ok" &&
      sheetJson.persisted === true &&
      typeof artifactIds.controlUnitSheet === "string" &&
      artifactIds.controlUnitSheet.length > 0 &&
      sheetJson.parcel_ref === "plot_101" &&
      sheetJson.locked_conditions_meta?.locked_active === true &&
      (sheetJson.metrics?.site_area_m2 || 0) > 9000 &&
      (sheetJson.metrics?.no_access_segment_count || 0) >= 1 &&
      (sheetJson.metrics?.floating_facility_count || 0) >= 1 &&
      farInd &&
      farInd.verified === true &&
      String(farInd.display || "").includes("2.4") &&
      heightInd &&
      heightInd.verified === true &&
      String(heightInd.display || "").includes("36") &&
      Boolean(missingInd) &&
      sheetCardText.includes("强制性控制指标（法定底线）") &&
      sheetCardText.includes("引导性控制指标（弹性引导）") &&
      sheetCardText.includes("法定条件锁定") &&
      sheetCardText.includes("未核定（待补录）"),
  );
  checks.card1LiveSvgBlobPreviewLoadedSafely = Boolean(
    String(sheetPreviewImg.getAttribute("src") || "").startsWith("blob:") &&
      sheetPreviewImg.complete === true &&
      sheetPreviewImg.naturalWidth > 0 &&
      !inlineSvgInsidePreview,
  );

  // ── Card 2: Parametric Street Cross-Section (`U-Section`) ──
  // Step 2a: Tweak redline width from 18m -> 24m (while default zones sum to 18.00 m) -> mismatch!
  const redlineInput = byAria("道路红线宽度");
  setVal(redlineInput, "24");
  await delay(60);

  const mismatchBadgeText = byTestId("cartography-section-width-badge")?.textContent || "";
  const sectionCompileBtn = byTestId("cartography-section-compile-btn");
  checks.card2ClientWidthMismatchFlaggedAndSubmitDisabled = Boolean(
    mismatchBadgeText.includes("24.00 m") &&
      mismatchBadgeText.includes("18.00 m") &&
      mismatchBadgeText.includes("-6.00 m") &&
      mismatchBadgeText.includes("需补足 6.00 m") &&
      sectionCompileBtn &&
      sectionCompileBtn.disabled === true,
  );

  // Step 2b: Configure balanced 24m collector street (CJJ 37 compliant + D/H canyon heights 18m/18m)
  setVal(byAria("横断面街道名称"), "锦城次干路");
  setVal(byAria("道路等级"), "collector");
  setVal(byAria("左侧建筑退线"), "3");
  setVal(byAria("右侧建筑退线"), "3");
  setVal(byAria("左侧建筑高度"), "18");
  setVal(byAria("右侧建筑高度"), "18");

  // Add 1 zone (7th zone) as `median` (2.0m), and widen sidewalks (4.5m each) & cycle tracks (3.0m each):
  // 4.5 + 3.0 + 3.5 + 3.5 + 3.0 + 4.5 + 2.0 = 24.00 m (100% CJJ 37 compliant!)
  const addZoneBtn = [...byTestId("cartography-card-section").querySelectorAll("button")].find((b) =>
    (b.textContent || "").includes("添加功能带"),
  );
  if (!addZoneBtn) throw new Error("Card 2 添加功能带 button must exist");
  addZoneBtn.click();
  await wait(() => Boolean(byAria("第 7 带类型")), "Card 2 7th zone row added");

  setVal(byAria("第 1 带宽度"), "4.5");
  setVal(byAria("第 2 带宽度"), "3.0");
  setVal(byAria("第 3 带宽度"), "3.5");
  setVal(byAria("第 4 带宽度"), "3.5");
  setVal(byAria("第 5 带宽度"), "3.0");
  setVal(byAria("第 6 带宽度"), "4.5");
  setVal(byAria("第 7 带类型"), "median");
  setVal(byAria("第 7 带宽度"), "2.0");
  await delay(80);

  const balancedBadgeText = byTestId("cartography-section-width-badge")?.textContent || "";
  const prevPreviewSrc2 = String(byTestId("cartography-preview-img")?.getAttribute("src") || "");
  const enabledSectionBtn = await waitEnabled(
    "cartography-section-compile-btn",
    "Card 2 compile button enabled after restoring 24m width conservation",
  );
  enabledSectionBtn.click();

  await wait(
    () => cartoLogs("POST", "/harness-cartography/street-section").length === 1,
    "Card 2 POST /street-section completed",
    360,
    50,
  );
  const secPreviewImg = await waitPreviewLoaded(
    prevPreviewSrc2,
    "Card 2 live SVG blob preview img loaded",
  );
  await waitEnabled("cartography-section-compile-btn", "Card 2 idle after compile");
  await delay(100);

  const secLog = cartoLogs("POST", "/harness-cartography/street-section")[0];
  const secJson = secLog?.json || {};
  const secCardText = byTestId("cartography-card-section")?.textContent || "";

  artifactIds.streetSection = secJson.artifact_id || secJson.design_id || "";
  summary.streetSection = {
    status: secJson.status,
    artifact_id: artifactIds.streetSection,
    street_name: secJson.street_name,
    road_class: secJson.road_class,
    redline_width_m: secJson.redline_width_m,
    width_conserved: secJson.width_conserved,
    cjj37_compliant: secJson.cjj37_compliant,
    d_to_h_ratio: secJson.d_to_h_ratio,
    enclosure_label: secJson.enclosure_label,
    previewNaturalWidth: secPreviewImg.naturalWidth,
  };

  checks.card2Balanced24mCollectorStreetCompiledOk = Boolean(
    balancedBadgeText.includes("24.00 m") &&
      balancedBadgeText.includes("守恒通过") &&
      secLog.status === 200 &&
      secJson.status === "ok" &&
      secJson.persisted === true &&
      secJson.road_class === "collector" &&
      secJson.redline_width_m === 24 &&
      secJson.width_conserved === true &&
      secJson.cjj37_compliant === true &&
      typeof secJson.d_to_h_ratio === "number" &&
      Math.abs(secJson.d_to_h_ratio - 1.667) < 0.02 &&
      secJson.enclosure_label === "宜人街谷" &&
      secCardText.includes("CJJ 37 达标") &&
      secCardText.includes("1.67") &&
      secCardText.includes("宜人街谷") &&
      secPreviewImg.naturalWidth > 0,
  );

  // ── Card 3: Continuous Streetscape Elevation & Skyline ──
  // Leave road_ref / locked_max_height_m empty to prove automatic grounding from workspace.duckdb + locked ledger
  setVal(byAria("立面街道名称"), "天府核心主干路");
  await delay(40);
  const prevPreviewSrc3 = String(byTestId("cartography-preview-img")?.getAttribute("src") || "");
  (await waitEnabled("cartography-elevation-compile-btn", "Card 3 compile button ready")).click();

  await wait(
    () => cartoLogs("POST", "/harness-cartography/streetscape-elevation").length === 1,
    "Card 3 POST /streetscape-elevation completed",
    360,
    50,
  );
  const elevPreviewImg = await waitPreviewLoaded(
    prevPreviewSrc3,
    "Card 3 live SVG blob preview img loaded",
  );
  await waitEnabled("cartography-elevation-compile-btn", "Card 3 idle after compile");
  await delay(100);

  const elevLog = cartoLogs("POST", "/harness-cartography/streetscape-elevation")[0];
  const elevJson = elevLog?.json || {};
  const elevCardText = byTestId("cartography-card-elevation")?.textContent || "";

  artifactIds.streetscapeElevation = elevJson.artifact_id || elevJson.design_id || "";
  summary.streetscapeElevation = {
    status: elevJson.status,
    artifact_id: artifactIds.streetscapeElevation,
    street_name: elevJson.street_name,
    projected_building_count: elevJson.projected_building_count,
    street_wall_continuity_ratio: elevJson.street_wall_continuity_ratio,
    locked_max_height_m: elevJson.locked_max_height_m,
    height_limit_breach_ids: elevJson.height_limit_breach_ids,
    previewNaturalWidth: elevPreviewImg.naturalWidth,
  };

  checks.card3StreetscapeElevationCompiledOk = Boolean(
    elevLog.status === 200 &&
      elevJson.status === "ok" &&
      elevJson.persisted === true &&
      typeof elevJson.projected_building_count === "number" &&
      elevJson.projected_building_count >= 3 &&
      typeof elevJson.street_wall_continuity_ratio === "number" &&
      elevJson.street_wall_continuity_ratio > 0 &&
      elevJson.locked_max_height_m === 36 &&
      Array.isArray(elevJson.height_limit_breach_ids) &&
      elevJson.height_limit_breach_ids.includes("bldg_3") &&
      elevCardText.includes("投影建筑 3 栋") &&
      elevCardText.includes("%") &&
      elevCardText.includes("36 m") &&
      elevPreviewImg.naturalWidth > 0,
  );

  // ── Card 4: Zero-Drift Vector Spatial Structure Diagram (`一轴两带多节点`) ──
  // Step 4a: Inject raw lon/lat coordinates -> UI C2 guard MUST block & render RAW_COORDINATES_FORBIDDEN
  setVal(byTestId("cartography-diagram-spec-input"), JSON.stringify(fixtures.rawCoordDiagramSpec));
  await delay(40);
  (await waitEnabled("cartography-diagram-compile-btn", "Card 4 compile button ready for C2 guard")).click();

  const diagramErrEl = await wait(
    () => byTestId("cartography-diagram-error"),
    "Card 4 C2 error alert cartography-diagram-error rendered",
  );
  await delay(80);
  const diagramErrText = diagramErrEl.textContent || "";
  checks.card4RawCoordsBlockedInUiWithZeroNetworkLeak = Boolean(
    diagramErrText.includes("RAW_COORDINATES_FORBIDDEN") &&
      cartoLogs("POST", "/harness-cartography/structure-diagram").length === 0,
  );

  // Step 4b: Input valid semantic-only spec referencing seeded axes/cores/clusters/gateways
  setVal(byTestId("cartography-diagram-spec-input"), JSON.stringify(fixtures.validDiagramSpec, null, 2));
  await delay(40);
  const prevPreviewSrc4 = String(byTestId("cartography-preview-img")?.getAttribute("src") || "");
  (await waitEnabled("cartography-diagram-compile-btn", "Card 4 compile button ready for valid spec")).click();

  await wait(
    () => cartoLogs("POST", "/harness-cartography/structure-diagram").length === 1,
    "Card 4 POST /structure-diagram completed",
    360,
    50,
  );
  const diagPreviewImg = await waitPreviewLoaded(
    prevPreviewSrc4,
    "Card 4 live SVG blob preview img loaded",
  );
  await waitEnabled("cartography-diagram-compile-btn", "Card 4 idle after compile");
  await delay(100);

  const diagLog = cartoLogs("POST", "/harness-cartography/structure-diagram")[0];
  const diagJson = diagLog?.json || {};
  const diagCardText = byTestId("cartography-card-diagram")?.textContent || "";
  const zd = diagJson.zero_drift_verification || {};

  artifactIds.structureDiagram = diagJson.artifact_id || diagJson.layout_id || "";
  summary.structureDiagram = {
    status: diagJson.status,
    artifact_id: artifactIds.structureDiagram,
    diagram_kind: diagJson.diagram_kind,
    scale_label: diagJson.scale_label,
    zero_drift_verification: zd,
    previewNaturalWidth: diagPreviewImg.naturalWidth,
  };

  checks.card4ValidSemanticDiagramCompiledZeroDrift = Boolean(
    diagLog.status === 200 &&
      diagJson.status === "ok" &&
      diagJson.persisted === true &&
      !byTestId("cartography-diagram-error") &&
      zd.raw_coords_rejected === true &&
      zd.all_elements_grounded === true &&
      zd.max_anchor_drift_m === 0 &&
      (zd.resolved_ref_count || 0) >= 6 &&
      (zd.unresolved_ref_count || 0) === 0 &&
      diagCardText.includes("零漂移校验") &&
      diagCardText.includes("0.00 m") &&
      diagPreviewImg.naturalWidth > 0,
  );

  // ── Archive Refresh (`cartography-refresh-btn`) -> Verify all 4 compiled artifacts listed ──
  const getCountBeforeRefresh = cartoLogs("GET", "/harness-cartography/artifacts").length;
  (await waitEnabled("cartography-refresh-btn", "Archive refresh button ready")).click();
  await wait(
    () => cartoLogs("GET", "/harness-cartography/artifacts").length > getCountBeforeRefresh,
    "Archive refresh GET /artifacts completed",
  );
  await waitEnabled("cartography-refresh-btn", "Archive refresh settled");
  await delay(120);

  const refreshLog = cartoLogs("GET", "/harness-cartography/artifacts").at(-1);
  const refreshJson = refreshLog?.json || {};
  const archiveCard = byTestId("cartography-artifacts-card");
  const archiveItemsCount = archiveCard ? archiveCard.querySelectorAll("ul > li").length : 0;
  const archiveCardText = archiveCard?.textContent || "";

  summary.refreshedArchive = {
    total_count: refreshJson.total_count,
    counts: refreshJson.counts,
    renderedItemCount: archiveItemsCount,
  };
  checks.archiveRefreshListsAllFourCompiledArtifacts = Boolean(
    refreshLog.status === 200 &&
      refreshJson.total_count === 4 &&
      refreshJson.counts?.control_unit_sheet === 1 &&
      refreshJson.counts?.street_section === 1 &&
      refreshJson.counts?.streetscape_elevation === 1 &&
      refreshJson.counts?.structure_diagram === 1 &&
      archiveItemsCount === 4 &&
      archiveCardText.includes("共 4 份"),
  );

  checks.mapCanvasIntactThroughout = Boolean(document.querySelector(".maplibregl-canvas"));
  checks.zeroPageErrors = Boolean(window.__l6eQa) && window.__l6eQa.pageErrors.length === 0;

  return {
    checks,
    summary,
    artifactIds,
    pageErrors: window.__l6eQa?.pageErrors || [],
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

  const preloadPath = path.join(scratchDir, "l6e-preload.cjs");
  fs.writeFileSync(preloadPath, PRELOAD_TEMPLATE, "utf-8");

  const ses = session.fromPartition("l6e-offline-e2e");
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

  // Phase 1: Boot -> DeliveryLoopPane -> Verify intact sub-tabs -> Switch to `控规图则与断面` (read-only 0)
  const phase1 = await win.webContents.executeJavaScript(`(${runBrowserPhase1.toString()})()`, true);
  const checks = { ...phase1.checks };
  const summary = { ...phase1.summary };

  // Node Checkpoint 1: Initial read-only GET /artifacts MUST NOT create harness-proposals.duckdb
  checks.proposalsDbNotCreatedOnInitialReadOnlyLoad =
    !fs.existsSync(proposalsDbPath) && !fs.existsSync(proposalsWalPath);

  // Direct Backend Probe A (Card 2): Mismatched redline width -> HTTP 200 blocked + SECTION_WIDTH_MISMATCH + persisted=false
  const sectionMismatchRes = await httpRequestJson(`${apiBase}/api/v1/harness-cartography/street-section`, {
    method: "POST",
    headers: authHeaders,
    body: {
      project_id: projectId,
      street_name: "宽度不守恒测试路",
      road_class: "collector",
      redline_width_m: 24.0,
      zones: [
        { kind: "sidewalk", width_m: 3.0 },
        { kind: "cycle_track", width_m: 2.5 },
        { kind: "motor_lane", width_m: 3.5 },
        { kind: "motor_lane", width_m: 3.5 },
        { kind: "cycle_track", width_m: 2.5 },
        { kind: "sidewalk", width_m: 3.0 },
      ],
      persist: true,
    },
  });
  summary.backendSectionMismatchProbe = {
    httpStatus: sectionMismatchRes.status,
    status: sectionMismatchRes.json?.status,
    reason_code: sectionMismatchRes.json?.reason_code,
    persisted: sectionMismatchRes.json?.persisted,
    width_conserved: sectionMismatchRes.json?.width_conserved,
  };
  checks.backendSectionWidthMismatchBlockedNotPersisted = Boolean(
    sectionMismatchRes.status === 200 &&
      sectionMismatchRes.json?.status === "blocked" &&
      sectionMismatchRes.json?.reason_code === "SECTION_WIDTH_MISMATCH" &&
      sectionMismatchRes.json?.persisted === false &&
      sectionMismatchRes.json?.width_conserved === false &&
      !fs.existsSync(proposalsDbPath),
  );

  // Direct Backend Probe B (Card 4): Raw `coordinates` injection -> HTTP 400 RAW_COORDINATES_FORBIDDEN
  const rawCoordProbeRes = await httpRequestJson(`${apiBase}/api/v1/harness-cartography/structure-diagram`, {
    method: "POST",
    headers: authHeaders,
    body: {
      project_id: projectId,
      diagram_kind: "spatial_structure",
      title: "非法坐标注入探测",
      spec: {
        axes: [
          {
            label: "非法坐标轴",
            coordinates: [
              [104.0665, 30.5728],
              [104.0685, 30.5735],
            ],
          },
        ],
      },
      persist: true,
    },
  });
  summary.backendRawCoordsProbe = {
    httpStatus: rawCoordProbeRes.status,
    detail: rawCoordProbeRes.json?.detail ?? rawCoordProbeRes.raw,
  };
  checks.backendRawCoordinatesRejectedHttp400 = Boolean(
    rawCoordProbeRes.status === 400 &&
      String(rawCoordProbeRes.json?.detail || "").includes("RAW_COORDINATES_FORBIDDEN") &&
      !fs.existsSync(proposalsDbPath),
  );

  // Lock ONE L6-A planning condition (`max_far=2.4`, `max_height_m=36.0`, `kindergarten_m2=3200`)
  // Leaves `max_density_pct` & `min_green_ratio_pct` unlocked so Card 1 tests BOTH locked verbatim parity
  // AND `"未核定（待补录）"` missing fields cleanly!
  const lockRes = await httpRequestJson(`${apiBase}/api/v1/harness-planning/conditions/lock`, {
    method: "POST",
    headers: authHeaders,
    body: {
      project_id: projectId,
      conditions: {
        max_far: 2.4,
        max_height_m: 36.0,
        required_facilities_m2: { kindergarten_m2: 3200 },
      },
      note: "L6-E E2E 锁定部分规划条件（核验法定条件优先与未核定字段）",
    },
  });
  summary.lockedPlanningCondition = {
    httpStatus: lockRes.status,
    revision: lockRes.json?.locked?.revision ?? null,
  };
  checks.l6aPlanningConditionLockedCleanly = Boolean(
    lockRes.status === 200 && lockRes.json?.locked?.revision >= 1,
  );

  // Phase 2: Interactive compilation of all 4 cards + archive refresh in real Electron UI
  const phase2 = await win.webContents.executeJavaScript(
    `(${runBrowserPhase2.toString()})(${JSON.stringify(fixtures)})`,
    true,
  );
  Object.assign(checks, phase2.checks);
  Object.assign(summary, phase2.summary);

  // Node Checkpoint 2: Capture harness-proposals.duckdb SHA-256 BEFORE read-only downloads,
  // figure gallery check, and delivery dossier audit.
  assert.ok(fs.existsSync(proposalsDbPath), "harness-proposals.duckdb must exist after compiling L6-E artifacts");
  const proposalsShaBeforeRoAudit = sha256File(proposalsDbPath);
  const walBeforeRoAudit = fs.existsSync(proposalsWalPath);

  // Helper for authenticated artifact download
  const downloadArtifact = (aid, fmt) =>
    httpRequestBytes(
      `${apiBase}/api/v1/harness-cartography/artifacts/${encodeURIComponent(aid)}/download?project_id=${encodeURIComponent(projectId)}&fmt=${encodeURIComponent(fmt)}`,
      { headers: authHeaders },
    );

  // 1. Verify read-only GET /artifacts
  const roArtifactsRes = await httpRequestJson(
    `${apiBase}/api/v1/harness-cartography/artifacts?project_id=${encodeURIComponent(projectId)}`,
    { headers: authHeaders },
  );
  checks.nodeReadOnlyArtifactsListShowsFour = Boolean(
    roArtifactsRes.status === 200 && roArtifactsRes.json?.total_count === 4,
  );

  // 2. Card 1 authenticated downloads: SVG + PNG + DXF
  const sheetId = phase2.artifactIds.controlUnitSheet;
  const sheetSvg = await downloadArtifact(sheetId, "svg");
  const sheetPng = await downloadArtifact(sheetId, "png");
  const sheetDxf = await downloadArtifact(sheetId, "dxf");
  const sheetSvgText = sheetSvg.buffer.toString("utf-8");
  const sheetDxfText = sheetDxf.buffer.toString("utf-8");
  const requiredSheetDxfLayers = [
    "01_REDLINE",
    "02_BUILDING_CONTROL_LINE",
    "03_NO_ACCESS_BAR",
    "04_ACCESS_ARROWS",
    "05_FACILITY_ICONS",
    "06_CONTROL_TABLE",
  ];
  summary.card1Downloads = {
    svgBytes: sheetSvg.buffer.length,
    pngBytes: sheetPng.buffer.length,
    dxfBytes: sheetDxf.buffer.length,
  };
  checks.card1AuthenticatedSvgPngDxfDownloadsValid = Boolean(
    sheetSvg.status === 200 &&
      hasSecurityAndGbHeaders(sheetSvg.headers) &&
      sheetSvgText.includes("<svg") &&
      sheetSvgText.includes("</svg>") &&
      sheetSvgText.includes('id="redline"') &&
      sheetSvgText.includes('id="control_table"') &&
      sheetPng.status === 200 &&
      hasSecurityAndGbHeaders(sheetPng.headers) &&
      isValidPngBuffer(sheetPng.buffer) &&
      sheetDxf.status === 200 &&
      hasSecurityAndGbHeaders(sheetDxf.headers) &&
      sheetDxfText.includes("AC1024") &&
      sheetDxfText.includes("SECTION") &&
      sheetDxfText.includes("EOF") &&
      requiredSheetDxfLayers.every((lyr) => sheetDxfText.includes(lyr)),
  );

  // 3. Card 2 authenticated downloads: SVG + PNG + DXF
  const secId = phase2.artifactIds.streetSection;
  const secSvg = await downloadArtifact(secId, "svg");
  const secPng = await downloadArtifact(secId, "png");
  const secDxf = await downloadArtifact(secId, "dxf");
  const secSvgText = secSvg.buffer.toString("utf-8");
  const secDxfText = secDxf.buffer.toString("utf-8");
  summary.card2Downloads = {
    svgBytes: secSvg.buffer.length,
    pngBytes: secPng.buffer.length,
    dxfBytes: secDxf.buffer.length,
  };
  checks.card2AuthenticatedSvgPngDxfDownloadsValid = Boolean(
    secSvg.status === 200 &&
      hasSecurityAndGbHeaders(secSvg.headers) &&
      secSvgText.includes("<svg") &&
      secSvgText.includes("</svg>") &&
      secSvgText.includes('id="section_dimensions"') &&
      secPng.status === 200 &&
      hasSecurityAndGbHeaders(secPng.headers) &&
      isValidPngBuffer(secPng.buffer) &&
      secDxf.status === 200 &&
      hasSecurityAndGbHeaders(secDxf.headers) &&
      secDxfText.includes("AC1024") &&
      secDxfText.includes("SECTION") &&
      secDxfText.includes("EOF"),
  );

  // 4. Card 3 authenticated downloads: SVG + PNG
  const elevId = phase2.artifactIds.streetscapeElevation;
  const elevSvg = await downloadArtifact(elevId, "svg");
  const elevPng = await downloadArtifact(elevId, "png");
  const elevSvgText = elevSvg.buffer.toString("utf-8");
  summary.card3Downloads = {
    svgBytes: elevSvg.buffer.length,
    pngBytes: elevPng.buffer.length,
  };
  checks.card3AuthenticatedSvgPngDownloadsValid = Boolean(
    elevSvg.status === 200 &&
      hasSecurityAndGbHeaders(elevSvg.headers) &&
      elevSvgText.includes("<svg") &&
      elevSvgText.includes("</svg>") &&
      elevPng.status === 200 &&
      hasSecurityAndGbHeaders(elevPng.headers) &&
      isValidPngBuffer(elevPng.buffer),
  );

  // 5. Card 4 authenticated downloads: SVG (basemap_buildings & diagram_axes) + PNG
  const diagId = phase2.artifactIds.structureDiagram;
  const diagSvg = await downloadArtifact(diagId, "svg");
  const diagPng = await downloadArtifact(diagId, "png");
  const diagSvgText = diagSvg.buffer.toString("utf-8");
  summary.card4Downloads = {
    svgBytes: diagSvg.buffer.length,
    pngBytes: diagPng.buffer.length,
  };
  checks.card4AuthenticatedSvgPngDownloadsValid = Boolean(
    diagSvg.status === 200 &&
      hasSecurityAndGbHeaders(diagSvg.headers) &&
      diagSvgText.includes("<svg") &&
      diagSvgText.includes("</svg>") &&
      diagSvgText.includes('id="basemap_buildings"') &&
      diagSvgText.includes('id="diagram_axes"') &&
      diagPng.status === 200 &&
      hasSecurityAndGbHeaders(diagPng.headers) &&
      isValidPngBuffer(diagPng.buffer),
  );

  // Verify GET /artifacts + all GET /download calls left harness-proposals.duckdb 0-byte unchanged (no .wal)
  const proposalsShaAfterDownloads = sha256File(proposalsDbPath);
  const walAfterDownloads = fs.existsSync(proposalsWalPath);
  checks.readOnlyArtifactsAndDownloadsZeroByteProposalsDbUnchanged = Boolean(
    proposalsShaAfterDownloads === proposalsShaBeforeRoAudit && !walBeforeRoAudit && !walAfterDownloads,
  );

  // 6. Verify Figure Gallery API contains all 4 L6-E auto-registered figures (`has_svg === true`, `png_bytes > 0`)
  const figListRes = await httpRequestJson(
    `${apiBase}/api/v1/harness-figures/list?project_id=${encodeURIComponent(projectId)}`,
    { headers: authHeaders },
  );
  const figItems = Array.isArray(figListRes.json?.items) ? figListRes.json.items : [];
  const figByTool = new Map(figItems.map((it) => [it.source_tool, it]));
  const requiredL6eTools = [
    "compile_control_unit_sheet",
    "compile_street_cross_section",
    "compile_streetscape_elevation",
    "compile_spatial_structure_diagram",
  ];
  summary.figureGallery = {
    count: figItems.length,
    source_tools: requiredL6eTools.filter((t) => figByTool.has(t)),
  };
  checks.figureGalleryHasAllFourL6eFiguresWithSvgAndPng = Boolean(
    figListRes.status === 200 &&
      requiredL6eTools.every((t) => {
        const item = figByTool.get(t);
        return Boolean(item && item.has_svg === true && Number(item.png_bytes) > 0);
      }),
  );

  // 7. Verify Delivery Dossier includes `planning_cartography_summary` (read-only, 0-byte unchanged)
  const proposalsShaBeforeDossier = sha256File(proposalsDbPath);
  const dossierRes = await httpRequestJson(`${apiBase}/api/v1/harness-delivery/dossier`, {
    method: "POST",
    headers: authHeaders,
    body: { project_id: projectId, generate_figures: false },
  });
  const proposalsShaAfterDossier = sha256File(proposalsDbPath);
  const walAfterDossier = fs.existsSync(proposalsWalPath);
  const pcs = dossierRes.json?.dossier?.planning_cartography_summary || null;
  summary.dossierPlanningCartography = pcs
    ? {
        status: pcs.status,
        total_count: pcs.total_count,
        counts: pcs.counts,
        latest_sheet_id: pcs.latest_control_unit_sheet?.sheet_id ?? null,
        latest_section_id: pcs.latest_street_section?.design_id ?? null,
        latest_elevation_id: pcs.latest_streetscape_elevation?.design_id ?? null,
        latest_diagram_id: pcs.latest_structure_diagram?.layout_id ?? null,
        markdown_len: typeof pcs.markdown_summary === "string" ? pcs.markdown_summary.length : 0,
      }
    : null;
  checks.deliveryDossierIncludesPlanningCartographySummaryReadOnly = Boolean(
    dossierRes.status === 200 &&
      pcs &&
      pcs.status === "ok" &&
      pcs.total_count === 4 &&
      pcs.counts?.control_unit_sheet === 1 &&
      pcs.counts?.street_section === 1 &&
      pcs.counts?.streetscape_elevation === 1 &&
      pcs.counts?.structure_diagram === 1 &&
      pcs.latest_control_unit_sheet?.sheet_id === sheetId &&
      pcs.latest_street_section?.design_id === secId &&
      pcs.latest_streetscape_elevation?.design_id === elevId &&
      pcs.latest_structure_diagram?.layout_id === diagId &&
      typeof pcs.markdown_summary === "string" &&
      pcs.markdown_summary.length > 40 &&
      proposalsShaAfterDossier === proposalsShaBeforeDossier &&
      !walAfterDossier,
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
        pageErrors: phase2.pageErrors,
      },
      null,
      2,
    ),
    "utf-8",
  );

  if (outboundRequests.length > 0) console.error("outboundRequests:", outboundRequests);
  if (consoleErrors.length > 0) console.error("consoleErrors:", consoleErrors);
  if (phase2.pageErrors.length > 0) console.error("pageErrors:", phase2.pageErrors);

  win.destroy();

  assert.deepEqual(outboundRequests, [], "Expected zero outbound network requests");
  assert.deepEqual(consoleErrors, [], "Expected zero console errors");
  assert.deepEqual(phase2.pageErrors, [], "Expected zero page errors");
  assert.equal(renderCrashed, false, "Expected zero renderer crashes");
  const failed = Object.keys(checks).filter((k) => !checks[k]);
  assert.deepEqual(failed, [], `Electron checks failed: ${failed.join(", ")}`);
}

app.on("window-all-closed", () => {});
setTimeout(() => {
  console.error("Electron E2E global timeout reached");
  app.exit(1);
}, 150000);
app
  .whenReady()
  .then(mainElectron)
  .then(() => app.exit(0))
  .catch((err) => {
    console.error(err);
    app.exit(1);
  });
