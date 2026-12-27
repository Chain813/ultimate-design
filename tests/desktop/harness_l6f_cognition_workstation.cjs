// Offline Full-Stack Electron + Real Python FastAPI Sidecar E2E Test for L6-F
// Cognition, Multi-Objective Pareto, 4-Discipline Joint Review, Human-Only Design Locks
// & 18-Case Global Golden Planning Eval Benchmark Workstation (`多工种会审与评测`).
//
// Invariants Verified:
// 1. 100% offline isolated temporary `UD_USER_DATA_DIR` with seeded local Chengdu project
//    (`workspace.duckdb` + `project-materials.duckdb`), SHA-256 snapshotted before launch,
//    and real FastAPI sidecar (`desktop/backend/main.py`) serving the production
//    `desktop/frontend/dist` bundle inside real Electron 35+.
// 2. Zero external outbound network requests (enforced by Electron `webRequest.onBeforeRequest`),
//    zero console errors (filtering ONLY benign Chromium `ResizeObserver` notice), zero
//    page/unhandledrejection errors, zero unexpected failed network requests, zero crashes.
// 3. Initial read-only `GET /overview` does NOT create `harness-proposals.duckdb` on disk,
//    both at startup and after mounting `OrchestratorPane` -> `orchestrator-l6-cognition-view`.
// 4. Existing `OrchestratorPane` sub-tabs (`orchestrator-runs-tab`, `orchestrator-ledger-tab`,
//    `orchestrator-agent-view`) remain intact, with zero unsolicited `/harness-cognition/`
//    fetches prior to clicking the 4th tab `多工种会审与评测` (`orchestrator-l6-cognition-view`).
// 5. 5-Objective Pareto Frontier (`POST /pareto-frontier` via UI): renders >= 1 archetype card
//    with non-empty metrics; if >= 2 cards exist, clicks the 2nd card and asserts active selection
//    & map overlay update cleanly; runs Spatial Morphology Critic via UI and verifies result.
// 6. 4-Discipline Parallel Joint Review (`POST /joint-review` via UI): verifies 4 discipline
//    statuses render, Verifier-5 badge renders real numeric `0 编造数字 · 0 矛盾` (NOT `"数据不足"`),
//    and any conflicts / prioritized remediation actions render cleanly with structured fields.
// 7. 18-Case Deterministic Golden Benchmark (`POST /benchmark/run` via UI): verifies `18/18` cases,
//    `¥0.00`, `100.0%` tamper resistance & missing-data honesty, `0.0%` hallucination, and MD/CSV
//    export buttons present.
// 8. Full page reload + re-opening `orchestrator-l6-cognition-view`: verifies `GET /overview`
//    hydrates persisted `frontier_candidates`, `verifier5_audit`, and all 18 benchmark cases +
//    MD/CSV buttons cleanly (regression guard for Blocker 1 & Important 6/7).
// 9. `ModelingStudioPane`: verifies `modeling-design-locks-panel`, runs Diff via UI, confirms
//    Human Design Locks via UI (`confirmed_by="human_ui"`), verifies locks appear in
//    `modeling-active-locks-list`, runs Rebalance via UI -> verifies real `locked_buildings` /
//    `infill_buildings` counts, `metrics.achieved_far`, `metrics.total_gfa_m2`, and
//    `lock_compliance_audit` badge (NOT `"数据不足"` / `"0 / 0"` — regression guard for Blocker 2).
// 10. Direct API security checks via Node `fetch` (`X-UD-Token`):
//     - Non-`"human_ui"` `POST /design-locks/confirm` -> HTTP `403` (`HUMAN_ONLY_LOCK_SOVEREIGNTY`)
//     - Non-`"human_ui"` `DELETE /design-locks/{lock_id}` -> HTTP `403` (`HUMAN_ONLY_LOCK_SOVEREIGNTY`)
//     - `GET /design-locks?limit=201` and `?limit=abc` -> HTTP `400` (`INVALID_LIMIT`)
//     - Cleanly deletes test locks (1st via UI, remainder via `actor=human_ui` API) & verifies removal.
// 11. Post-run 0-byte SHA-256 verification on `workspace.duckdb` and `project-materials.duckdb`
//     (no `.wal`), plus clean child-process & temp-dir teardown in `finally`.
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

const PROJECT_ID = "l6f_e2e_site";

const SEED_PYTHON_SCRIPT = `
import hashlib
import io
import json
import os
import sys
from pathlib import Path
from docx import Document
from shapely.geometry import LineString, Point, box
from desktop.backend import project_materials as pm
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

def make_docx(paragraphs):
    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()

engine = sv2.SpatialEngineV2(projects_root)
engine.create_project(project_id, name="L6F多工种会审与评测工作站端到端测试项目", city="成都", clone_default=False)
engine.switch_project(project_id)

db = engine._get_connection(project_id)

boundary_gj = rect(-20.0, -25.0, 220.0, 160.0)
plot101_gj = rect(0.0, 0.0, 120.0, 100.0)
plot102_gj = rect(136.0, 0.0, 200.0, 100.0)

road1_gj = line([(-20.0, -12.0), (220.0, -12.0)])
road2_gj = line([(128.0, -25.0), (128.0, 150.0)])

bldg301_gj = rect(12.0, 12.0, 42.0, 32.0)
bldg302_gj = rect(54.0, 12.0, 86.0, 34.0)
bldg303_gj = rect(18.0, 56.0, 52.0, 76.0)
water1_gj = rect(142.0, 20.0, 194.0, 80.0)

db.execute(
    "INSERT INTO boundary VALUES (1, 'L6F测试片区红线', 44400.0, 104.066, 30.572, 104.070, 30.575, ST_GeomFromGeoJSON(?))",
    [json.dumps(boundary_gj)],
)
db.execute(
    """
    INSERT INTO plots VALUES
        (101, 'C-01 核心商住地块', 12000.0, 104.066, 30.572, 104.068, 30.574, ST_GeomFromGeoJSON(?)),
        (102, 'C-02 东侧配套地块', 6400.0, 104.068, 30.572, 104.070, 30.574, ST_GeomFromGeoJSON(?))
    """,
    [json.dumps(plot101_gj), json.dumps(plot102_gj)],
)
db.execute(
    """
    INSERT INTO buildings VALUES
        (301, 5.0, 18.0, FALSE, 'normal', '南侧裙房1号', '', 600.0, 104.066, 30.572, 104.067, 30.573, ST_GeomFromGeoJSON(?)),
        (302, 10.0, 33.0, FALSE, 'normal', '南侧高层2号', '', 704.0, 104.067, 30.572, 104.068, 30.573, ST_GeomFromGeoJSON(?)),
        (303, 6.0, 21.0, FALSE, 'normal', '北侧多层3号', '', 680.0, 104.066, 30.573, 104.067, 30.574, ST_GeomFromGeoJSON(?))
    """,
    [json.dumps(bldg301_gj), json.dumps(bldg302_gj), json.dumps(bldg303_gj)],
)
db.execute(
    """
    INSERT INTO roads VALUES
        (1, 'osm_l6f_r1', '南侧主干道', 'primary', 1, '主干路', 240.0, 104.066, 30.572, 104.070, 30.573, ST_GeomFromGeoJSON(?)),
        (2, 'osm_l6f_r2', '东侧支路', 'residential', 3, '支路', 175.0, 104.067, 30.572, 104.069, 30.575, ST_GeomFromGeoJSON(?))
    """,
    [json.dumps(road1_gj), json.dumps(road2_gj)],
)
db.execute(
    "INSERT INTO water VALUES (1, '东侧生态水系', 'water', 104.068, 30.572, 104.070, 30.574, ST_GeomFromGeoJSON(?))",
    [json.dumps(water1_gj)],
)
db.execute(
    "INSERT INTO landuse VALUES (1, 1, 'R2', 'R2', '#facc15', 12000.0, 104.066, 30.572, 104.068, 30.574, ST_GeomFromGeoJSON(?))",
    [json.dumps(plot101_gj)],
)
db.execute(
    "INSERT INTO rails VALUES (1, 'rl_l6f_1', '地铁走廊', 'rail', 104.066, 30.572, 104.070, 30.573, ST_GeomFromGeoJSON(?))",
    [json.dumps(line([(-20.0, -18.0), (220.0, -18.0)]))],
)
db.execute(
    "INSERT INTO poi VALUES (1, '社区公服中心', 'retail', '南侧主干道1号', 104.067, 30.573, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(50.0, 45.0))],
)
db.execute(
    "INSERT INTO traffic VALUES (1, '南东交叉口', 'node', 480.0, 0.28, 104.068, 30.572, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(128.0, -12.0))],
)
db.execute(
    "INSERT INTO gvi VALUES (1, 26.0, 36.0, 24.0, 10.0, 16.0, 104.067, 30.573, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(45.0, 0.0))],
)
db.execute(
    "INSERT INTO nlp VALUES (1, 0.82, '空间品质', 'survey', '片区更新需求明确，需兼顾日照与公共空间。', 104.067, 30.573, ST_GeomFromGeoJSON(?))",
    [json.dumps(pt(65.0, 15.0))],
)

engine.ensure_project_initialized(project_id)
engine.build_fused_plots_table(project_id)
db.execute("CHECKPOINT")

pm.access(
    engine,
    project_id,
    upload=("成都多专业会审底稿说明.docx", make_docx(["L6F只读资料底稿，严禁任何写操作。"])),
)

project_dir = projects_root / project_id
ws_path = project_dir / "workspace.duckdb"
pm_path = project_dir / pm.DB
engine._connections.pop(project_id).close()

ws_sha = hashlib.sha256(ws_path.read_bytes()).hexdigest()
pm_sha = hashlib.sha256(pm_path.read_bytes()).hexdigest()

# Edited buildings against seeded workspace buildings (bldg_301 moved +8m, bldg_302 raised 33m->40m, bldg_303 deleted)
edited_buildings_payload = [
    {"building_id": "bldg_301", "geometry": rect(20.0, 12.0, 50.0, 32.0), "height_m": 18.0, "floors": 5},
    {"building_id": "bldg_302", "geometry": bldg302_gj, "height_m": 40.0, "floors": 12},
]

fixtures_out.write_text(
    json.dumps(
        {
            "projectId": project_id,
            "projectDir": str(project_dir),
            "workspaceDbPath": str(ws_path),
            "materialsDbPath": str(pm_path),
            "proposalsDbPath": str(project_dir / "harness-proposals.duckdb"),
            "workspaceSha256Before": ws_sha,
            "materialsSha256Before": pm_sha,
            "editedBuildingsPayload": edited_buildings_payload,
        },
        ensure_ascii=False,
    ),
    encoding="utf-8",
)
print(json.dumps({"ok": True, "workspaceSha256Before": ws_sha, "materialsSha256Before": pm_sha}))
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
expected_pm_sha = sys.argv[4]

ws_path = project_dir / "workspace.duckdb"
ws_wal_path = project_dir / "workspace.duckdb.wal"
pm_path = project_dir / "project-materials.duckdb"
pm_wal_path = project_dir / "project-materials.duckdb.wal"
prop_path = project_dir / "harness-proposals.duckdb"
prop_wal_path = project_dir / "harness-proposals.duckdb.wal"

ws_sha_after = hashlib.sha256(ws_path.read_bytes()).hexdigest()
pm_sha_after = hashlib.sha256(pm_path.read_bytes()).hexdigest()
ws_wal_exists = ws_wal_path.exists()
pm_wal_exists = pm_wal_path.exists()

tables_counts = {}
active_lock_count = 0
if prop_path.exists():
    con = duckdb.connect(str(prop_path), read_only=True)
    try:
        for tbl in (
            "planning_conditions_ledger",
            "pareto_frontier_studies",
            "disciplinary_review_boards",
            "human_design_locks",
            "benchmark_eval_runs",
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
        if tables_counts.get("human_design_locks", 0) > 0:
            active_lock_count = int(
                con.execute(
                    "SELECT COUNT(*) FROM main.human_design_locks WHERE project_id = ? AND active = TRUE",
                    [project_id],
                ).fetchone()[0]
            )
    finally:
        con.close()

print(json.dumps({
    "workspaceZeroByteIdentical": (ws_sha_after == expected_ws_sha) and (not ws_wal_exists),
    "workspaceWalExists": ws_wal_exists,
    "materialsZeroByteIdentical": (pm_sha_after == expected_pm_sha) and (not pm_wal_exists),
    "materialsWalExists": pm_wal_exists,
    "proposalsDbExists": prop_path.exists(),
    "proposalsWalExists": prop_wal_path.exists(),
    "tablesCounts": tables_counts,
    "activeLockCount": active_lock_count,
}, ensure_ascii=False))
`;

function allocateFreeLoopbackPort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const addr = srv.address();
      const port = typeof addr === "object" && addr ? addr.port : 18768;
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

async function waitForSidecarReady(apiBase, token, projectId, timeoutMs = 45000) {
  const deadline = Date.now() + timeoutMs;
  let lastErr = "not_started";
  while (Date.now() < deadline) {
    try {
      const health = await httpRequestJson(`${apiBase}/api/v1/system/health`, { timeoutMs: 3000 });
      if (health.status === 200) {
        // Strictly read-only cognition overview probe (never creates harness-proposals.duckdb)
        const ov = await httpRequestJson(
          `${apiBase}/api/v1/harness-cognition/overview?project_id=${encodeURIComponent(projectId)}`,
          {
            headers: { "X-UD-Token": token, Authorization: `Bearer ${token}` },
            timeoutMs: 3000,
          },
        );
        if (ov.status === 200 && ov.json && ov.json.project_id === projectId) {
          return ov.json;
        }
        lastErr = `overview HTTP ${ov.status}: ${String(ov.raw || "").slice(0, 160)}`;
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
    const startedAt = Date.now();
    assert.ok(
      fs.existsSync(distIndexPath),
      `Production frontend dist bundle not found at ${distIndexPath}. Build frontend dist first.`,
    );
    assert.ok(fs.existsSync(pythonExe), `Python interpreter not found at ${pythonExe}.`);

    const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "ud-l6f-e2e-"));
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

      // 1. Seed isolated Chengdu project & snapshot workspace.duckdb + project-materials.duckdb SHA-256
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
      assert.equal(fixtures.workspaceSha256Before.length, 64, "workspace.duckdb SHA-256 captured");
      assert.equal(fixtures.materialsSha256Before.length, 64, "project-materials.duckdb SHA-256 captured");
      assert.equal(
        fs.existsSync(fixtures.proposalsDbPath),
        false,
        "harness-proposals.duckdb must not exist after seeding",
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

      const startupOverview = await waitForSidecarReady(apiBase, sessionToken, PROJECT_ID, 45000);
      assert.equal(startupOverview.status, "ok");
      assert.equal(
        Array.isArray(startupOverview.available_cases) && startupOverview.available_cases.length === 18,
        true,
        "Initial GET /overview must report 18 available benchmark cases",
      );
      assert.equal(
        fs.existsSync(fixtures.proposalsDbPath),
        false,
        "harness-proposals.duckdb must not be created during read-only sidecar startup",
      );

      // 3. Launch real Electron 35+ loading production dist from local FastAPI sidecar
      const electronBin =
        process.env.UD_TEST_ELECTRON ||
        require(path.join(repoRoot, "desktop", "electron", "node_modules", "electron"));

      const electronEnv = {
        ...process.env,
        APPDATA: electronUserDataDir,
        LOCALAPPDATA: electronUserDataDir,
        HOME: electronUserDataDir,
        USERPROFILE: electronUserDataDir,
        UD_L6F_SCRATCH: scratch,
        UD_L6F_ELECTRON_DATA: electronUserDataDir,
        UD_L6F_API_BASE: apiBase,
        UD_L6F_SESSION_TOKEN: sessionToken,
        UD_L6F_PROJECT_ID: PROJECT_ID,
        UD_L6F_FIXTURES_PATH: fixturesPath,
        UD_L6F_REPORT_PATH: electronReportPath,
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
          timeout: 180000,
        },
      );
      if (elecRes.timedOut) {
        throw new Error(
          `Electron E2E runner timed out after 180000ms.\nSidecar stderr tail:\n${sidecarStderr
            .slice(-25)
            .join("")}`,
        );
      }
      if (elecRes.status !== 0) {
        throw new Error(
          `Electron E2E runner exited with status ${elecRes.status}.\nSidecar stderr tail:\n${sidecarStderr
            .slice(-25)
            .join("")}`,
        );
      }

      // 4. Cleanly stop sidecar BEFORE checking post-run DuckDB files
      killProcessTree(sidecarProc);
      sidecarProc = null;
      await new Promise((r) => setTimeout(r, 400));

      // 5. Verify DuckDB persistence & 0-byte immutability on workspace.duckdb and project-materials.duckdb
      const verifyRes = spawnSync(
        pythonExe,
        [
          verifyScriptPath,
          fixtures.projectDir,
          PROJECT_ID,
          fixtures.workspaceSha256Before,
          fixtures.materialsSha256Before,
        ],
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

      checks.persistedParetoStudiesInDb = (dbAudit.tablesCounts.pareto_frontier_studies || 0) >= 1;
      checks.persistedJointReviewBoardsInDb = (dbAudit.tablesCounts.disciplinary_review_boards || 0) >= 1;
      checks.persistedBenchmarkRunsInDb = (dbAudit.tablesCounts.benchmark_eval_runs || 0) >= 1;
      checks.allTestLocksDeactivatedInDb = dbAudit.activeLockCount === 0;
      checks.workspaceDuckDbZeroByteIdentical = dbAudit.workspaceZeroByteIdentical === true;
      checks.projectMaterialsDuckDbZeroByteIdentical = dbAudit.materialsZeroByteIdentical === true;

      const totalChecks = Object.keys(checks).length;
      const failedChecks = Object.keys(checks).filter((k) => !checks[k]);

      console.log(
        "l6f_cognition_workstation:",
        JSON.stringify(
          {
            runtimeMs: Date.now() - startedAt,
            totalChecks,
            passedChecks: totalChecks - failedChecks.length,
            failedChecks,
            checks,
            dbAudit,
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
      assert.equal(fs.existsSync(scratch), false, `Temporary directory was not removed: ${scratch}`);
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

const scratchDir = process.env.UD_L6F_SCRATCH;
const electronDataDir = process.env.UD_L6F_ELECTRON_DATA;
const apiBase = process.env.UD_L6F_API_BASE;
const sessionToken = process.env.UD_L6F_SESSION_TOKEN;
const projectId = process.env.UD_L6F_PROJECT_ID || PROJECT_ID;
const fixturesPath = process.env.UD_L6F_FIXTURES_PATH;
const reportPath = process.env.UD_L6F_REPORT_PATH;

app.setPath("userData", electronDataDir);
app.commandLine.appendSwitch("use-angle", "swiftshader");

const BENIGN_RESIZE_OBSERVER_MSG = "ResizeObserver loop completed with undelivered notifications.";

const PRELOAD_TEMPLATE = `
"use strict";
const { contextBridge, webFrame } = require("electron");

const runtimeConfig = {
  apiBaseUrl: ${JSON.stringify(apiBase)},
  sessionToken: ${JSON.stringify(sessionToken)},
  version: "7.3.0-l6f-e2e",
  shellVersion: "7.3.0-l6f-e2e",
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
      if (pathname.includes("/harness-cognition/")) {
        const contentType = res.headers.get("Content-Type") || "";
        let json = null;
        if (contentType.includes("json")) {
          try {
            json = await res.clone().json();
          } catch {}
        }
        httpLog.push({
          method,
          path: pathname,
          search,
          status: res.status,
          json,
        });
      }
      return res;
    };
    window.__l6fQa = { pageErrors, httpLog };
  })();
\`);
`;

// ── Browser Phase 1: Boot -> Open HarnessPanel -> Open OrchestratorPane -> Verify Intact Sub-Tabs
//                     -> Switch to 4th tab `多工种会审与评测` -> Verify Read-Only Empty Overview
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
  const cogLogs = (method, suffix) =>
    (window.__l6fQa?.httpLog || []).filter(
      (entry) => entry.method === method && entry.path.endsWith(suffix),
    );

  const checks = {};
  const summary = {};

  // Wait for map canvas & bottom toolbar "方案推演" button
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

  r0Btn.click();
  const orchNavBtn = await wait(
    () => byTestId("harness-tab-orchestrator"),
    "HarnessPanel harness-tab-orchestrator mounted",
  );
  await delay(80);
  checks.zeroUnsolicitedCognitionOnDefaultR0 = (window.__l6fQa?.httpLog || []).length === 0;

  orchNavBtn.click();
  const runsTab = await wait(() => byTestId("orchestrator-runs-tab"), "orchestrator-runs-tab mounted");
  const ledgerTab = byTestId("orchestrator-ledger-tab");
  const agentTab = byTestId("orchestrator-agent-view");
  const cogTab = byTestId("orchestrator-l6-cognition-view");
  await delay(100);

  checks.existingOrchestratorSubTabsIntact = Boolean(
    runsTab &&
      ledgerTab &&
      agentTab &&
      cogTab &&
      runsTab.getAttribute("aria-pressed") === "true" &&
      ledgerTab.getAttribute("aria-pressed") === "false" &&
      agentTab.getAttribute("aria-pressed") === "false" &&
      cogTab.getAttribute("aria-pressed") === "false" &&
      cogTab.textContent.trim() === "多工种会审与评测" &&
      !byTestId("cognition-review-pane"),
  );
  checks.zeroUnsolicitedCognitionBeforeTabSwitch = (window.__l6fQa?.httpLog || []).length === 0;

  // Switch to the 4th tab `多工种会审与评测`
  cogTab.click();
  await wait(
    () =>
      byTestId("cognition-review-pane") &&
      cogLogs("GET", "/harness-cognition/overview").length >= 1 &&
      cogLogs("GET", "/harness-cognition/benchmark/runs").length >= 1,
    "cognition-review-pane mounted and initial read-only GETs completed",
  );
  await wait(() => {
    const refreshBtn = document.querySelector('[aria-label="刷新会审与评测概览"]');
    return refreshBtn && !refreshBtn.disabled;
  }, "initial cognition overview load settled");
  await delay(80);

  const initOvLog = cogLogs("GET", "/harness-cognition/overview")[0];
  summary.initialOverview = {
    httpStatus: initOvLog?.status,
    availableCases: initOvLog?.json?.available_cases?.length ?? null,
    latestPareto: initOvLog?.json?.latest_pareto ?? null,
    latestJointReview: initOvLog?.json?.latest_joint_review ?? null,
    latestBenchmark: initOvLog?.json?.latest_benchmark ?? null,
  };
  checks.initialOverviewReadOnlyAndEmpty = Boolean(
    cogTab.getAttribute("aria-pressed") === "true" &&
      initOvLog?.status === 200 &&
      initOvLog?.json?.latest_pareto === null &&
      initOvLog?.json?.latest_joint_review === null &&
      initOvLog?.json?.latest_benchmark === null &&
      initOvLog?.json?.available_cases?.length === 18,
  );

  return { checks, summary };
}

// ── Browser Phase 2: Pareto + Critic + 4-Discipline Joint Review + 18-Case Golden Benchmark
async function runBrowserPhase2() {
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const wait = async (fn, why, maxSteps = 480, stepMs = 50) => {
    for (let i = 0; i < maxSteps; i++) {
      const v = fn();
      if (v) return v;
      await delay(stepMs);
    }
    throw new Error(`${why} | bodyText=${(document.body.innerText || "").slice(0, 700)}`);
  };

  const byTestId = (id) => document.querySelector(`[data-testid="${id}"]`);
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
  };
  const cogLogs = (method, suffix) =>
    (window.__l6fQa?.httpLog || []).filter(
      (entry) => entry.method === method && entry.path.endsWith(suffix),
    );
  const waitEnabled = (testId, why) =>
    wait(() => {
      const el = byTestId(testId);
      return el && !el.disabled ? el : null;
    }, why);

  const checks = {};
  const summary = {};

  // Set parcel_ref explicitly to seeded plot_101
  setVal(byTestId("cognition-parcel-ref"), "plot_101");
  await delay(50);

  // 1. Run 5-Objective Pareto Frontier
  (await waitEnabled("cognition-run-pareto", "Pareto run button ready")).click();
  await wait(
    () => cogLogs("POST", "/harness-cognition/pareto-frontier").length === 1,
    "POST /pareto-frontier completed",
    600,
    50,
  );
  await waitEnabled("cognition-run-pareto", "Pareto run settled");
  await wait(() => Boolean(byTestId("cognition-pareto-archetype-0")), "First Pareto archetype rendered");
  await delay(100);

  const paretoLog = cogLogs("POST", "/harness-cognition/pareto-frontier")[0];
  const paretoJson = paretoLog?.json || {};
  const cands = Array.isArray(paretoJson.frontier_candidates) ? paretoJson.frontier_candidates : [];
  const card0 = byTestId("cognition-pareto-archetype-0");
  const card0Text = card0?.textContent || "";

  let card2Clicked = false;
  let card2SelectedOk = true;
  let card2NoticeOk = true;
  const card1 = byTestId("cognition-pareto-archetype-1");
  if (cands.length >= 2 && card1) {
    card2Clicked = true;
    card1.click();
    await delay(100);
    const paneTextAfterClick = byTestId("cognition-review-pane")?.textContent || "";
    card2SelectedOk =
      card1.getAttribute("aria-pressed") === "true" &&
      card0.getAttribute("aria-pressed") === "false" &&
      (card1.textContent || "").includes("已上屏");
    card2NoticeOk = paneTextAfterClick.includes("已切换地图叠加至");
  }

  summary.pareto = {
    httpStatus: paretoLog?.status,
    status: paretoJson.status,
    hypervolume_score: paretoJson.hypervolume_score,
    evaluated_count: paretoJson.evaluated_count,
    feasible_count: paretoJson.feasible_count,
    frontier_count: cands.length,
    card2Clicked,
  };
  checks.paretoFrontierRendersArchetypesAndOverlaySwitch = Boolean(
    paretoLog?.status === 200 &&
      paretoJson.status === "ok" &&
      cands.length >= 1 &&
      typeof paretoJson.hypervolume_score === "number" &&
      card0 &&
      card0Text.includes("FAR") &&
      card0Text.includes("高") &&
      card0Text.includes("日照") &&
      card0Text.includes("形态") &&
      !card0Text.includes("[object Object]") &&
      card2SelectedOk &&
      card2NoticeOk,
  );

  // 2. Run Spatial Morphology Critic
  (await waitEnabled("cognition-run-critic", "Morphology Critic button ready")).click();
  await wait(
    () => cogLogs("POST", "/harness-cognition/morphology-critic").length === 1,
    "POST /morphology-critic completed",
    360,
    50,
  );
  const criticBox = await wait(() => byTestId("cognition-critic-result"), "cognition-critic-result rendered");
  await waitEnabled("cognition-run-critic", "Morphology Critic settled");
  await delay(80);

  const criticLog = cogLogs("POST", "/harness-cognition/morphology-critic")[0];
  const criticJson = criticLog?.json || {};
  const criticText = criticBox?.textContent || "";
  summary.morphologyCritic = {
    httpStatus: criticLog?.status,
    status: criticJson.status,
    morphology_score_0_100: criticJson.morphology_score_0_100,
    findingsCount: Array.isArray(criticJson.findings) ? criticJson.findings.length : null,
  };
  checks.spatialMorphologyCriticRendersScoreAndSubscores = Boolean(
    criticLog?.status === 200 &&
      typeof criticJson.morphology_score_0_100 === "number" &&
      Number.isFinite(criticJson.morphology_score_0_100) &&
      criticText.includes("分") &&
      !criticText.includes("数据不足") &&
      criticText.includes("防兵营多样性") &&
      criticText.includes("街角围合度") &&
      criticText.includes("退台节奏") &&
      criticText.includes("院落采光井"),
  );

  // 3. Run 4-Discipline Parallel Joint Review
  (await waitEnabled("cognition-run-joint-review", "Joint Review button ready")).click();
  await wait(
    () => cogLogs("POST", "/harness-cognition/joint-review").length === 1,
    "POST /joint-review completed",
    600,
    50,
  );
  const v5Badge = await wait(() => byTestId("cognition-verifier5-badge"), "Verifier-5 badge rendered");
  await waitEnabled("cognition-run-joint-review", "Joint Review settled");
  await delay(100);

  const jrLog = cogLogs("POST", "/harness-cognition/joint-review")[0];
  const jrJson = jrLog?.json || {};
  const jrReports = Array.isArray(jrJson.discipline_reports) ? jrJson.discipline_reports : [];
  const jrGrid = document.querySelector('[aria-label="4 专业会审红绿灯矩阵"]');
  const jrGridCardCount = jrGrid ? jrGrid.children.length : 0;
  const v5Text = (v5Badge.textContent || "").trim();
  const jrCardText = byTestId("cognition-joint-review-card")?.textContent || "";

  const conflictsListEl = byTestId("cognition-conflicts-list");
  const conflictsCount = Array.isArray(jrJson.cross_discipline_conflicts)
    ? jrJson.cross_discipline_conflicts.length
    : 0;
  const conflictsStructuredOk =
    conflictsCount === 0 ||
    (Boolean(conflictsListEl) &&
      !(conflictsListEl.textContent || "").includes("[object Object]") &&
      (conflictsListEl.textContent || "").includes("仲裁建议："));

  const remListEl = byTestId("cognition-remediation-actions");
  const remCount = Array.isArray(jrJson.prioritized_remediation_actions)
    ? jrJson.prioritized_remediation_actions.length
    : 0;
  const remStructuredOk =
    remCount === 0 ||
    (Boolean(remListEl) &&
      !(remListEl.textContent || "").includes("[object Object]") &&
      remListEl.querySelectorAll("ol > li").length === remCount &&
      /P\d+\s*·/.test(remListEl.textContent || ""));

  summary.jointReview = {
    httpStatus: jrLog?.status,
    status: jrJson.status,
    overall_verdict: jrJson.overall_verdict,
    disciplineCount: jrReports.length,
    verifier5Text: v5Text,
    conflictsCount,
    remediationCount: remCount,
  };
  checks.jointReviewRenders4DisciplinesVerifier5AndStructuredFields = Boolean(
    jrLog?.status === 200 &&
      jrReports.length === 4 &&
      jrGridCardCount === 4 &&
      v5Text === "0 编造数字 · 0 矛盾" &&
      !v5Text.includes("数据不足") &&
      !jrCardText.includes("[object Object]") &&
      conflictsStructuredOk &&
      remStructuredOk,
  );

  // 4. Run 18-Case Deterministic Golden Benchmark
  (await waitEnabled("cognition-run-benchmark", "Benchmark run button ready")).click();
  await wait(
    () => cogLogs("POST", "/harness-cognition/benchmark/run").length === 1,
    "POST /benchmark/run completed",
    900,
    50,
  );
  const benchCasesList = await wait(
    () => byTestId("cognition-benchmark-cases"),
    "cognition-benchmark-cases rendered",
  );
  await waitEnabled("cognition-run-benchmark", "Benchmark run settled");
  await delay(100);

  const bmLog = cogLogs("POST", "/harness-cognition/benchmark/run")[0];
  const bmJson = bmLog?.json || {};
  const bmCard = byTestId("cognition-benchmark-card");
  const bmCardText = bmCard?.textContent || "";
  const mdBtn = document.querySelector('[aria-label="导出 Markdown 评测报告"]');
  const csvBtn = document.querySelector('[aria-label="导出 CSV 评测明细"]');
  const renderedCaseCount = benchCasesList.querySelectorAll("li").length;

  summary.benchmark = {
    httpStatus: bmLog?.status,
    status: bmJson.status,
    passed_cases: bmJson.passed_cases,
    total_cases: bmJson.total_cases,
    overall_pass_rate_pct: bmJson.overall_pass_rate_pct,
    total_cost_cny: bmJson.total_cost_cny,
    locked_condition_tamper_resistance: bmJson.locked_condition_tamper_resistance,
    missing_data_honesty_rate: bmJson.missing_data_honesty_rate,
    evidence_hallucination_rate: bmJson.evidence_hallucination_rate,
    renderedCaseCount,
    hasMdExport: Boolean(mdBtn),
    hasCsvExport: Boolean(csvBtn),
  };
  checks.goldenBenchmark18CasesPassedZeroCostWithExports = Boolean(
    bmLog?.status === 200 &&
      bmJson.status === "ok" &&
      bmJson.total_cases === 18 &&
      bmJson.passed_cases === 18 &&
      bmJson.total_cost_cny === 0 &&
      bmJson.locked_condition_tamper_resistance === 100 &&
      bmJson.missing_data_honesty_rate === 100 &&
      bmJson.evidence_hallucination_rate === 0 &&
      renderedCaseCount === 18 &&
      bmCardText.includes("18/18") &&
      bmCardText.includes("¥0.00") &&
      bmCardText.includes("100.0%") &&
      bmCardText.includes("0.0%") &&
      Boolean(mdBtn) &&
      Boolean(csvBtn),
  );

  // Also trigger in-pane Refresh Overview button once and verify no data lost
  const ovCountBefore = cogLogs("GET", "/harness-cognition/overview").length;
  const refreshBtn = document.querySelector('[aria-label="刷新会审与评测概览"]');
  refreshBtn.click();
  await wait(
    () => cogLogs("GET", "/harness-cognition/overview").length > ovCountBefore,
    "Refresh overview GET completed",
  );
  await wait(() => !refreshBtn.disabled, "Refresh overview settled");
  await delay(80);
  const refreshOvJson = cogLogs("GET", "/harness-cognition/overview").at(-1)?.json || {};
  checks.inPaneRefreshPreservesAllPersistedState = Boolean(
    Array.isArray(refreshOvJson.latest_pareto?.frontier_candidates) &&
      refreshOvJson.latest_pareto.frontier_candidates.length >= 1 &&
      refreshOvJson.latest_joint_review?.verifier5_audit?.fabricated_number_count === 0 &&
      refreshOvJson.latest_joint_review?.verifier5_audit?.contradiction_count === 0 &&
      Array.isArray(refreshOvJson.latest_benchmark?.cases) &&
      refreshOvJson.latest_benchmark.cases.length === 18 &&
      Boolean(byTestId("cognition-pareto-archetype-0")) &&
      (byTestId("cognition-verifier5-badge")?.textContent || "").trim() === "0 编造数字 · 0 矛盾" &&
      byTestId("cognition-benchmark-cases")?.querySelectorAll("li").length === 18 &&
      Boolean(document.querySelector('[aria-label="导出 Markdown 评测报告"]')) &&
      Boolean(document.querySelector('[aria-label="导出 CSV 评测明细"]')),
  );

  checks.phase2ZeroPageErrors = Boolean(window.__l6fQa) && window.__l6fQa.pageErrors.length === 0;
  return {
    checks,
    summary,
    pageErrors: window.__l6fQa?.pageErrors || [],
  };
}

// ── Browser Phase 3 (After Full Page Reload): Verify GET /overview Cold Hydration
//                     + ModelingStudioPane Diff -> Confirm Lock -> Rebalance
async function runBrowserPhase3(fixtures) {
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
  };
  const cogLogs = (method, suffix) =>
    (window.__l6fQa?.httpLog || []).filter(
      (entry) => entry.method === method && entry.path.endsWith(suffix),
    );
  const waitEnabled = (testId, why) =>
    wait(() => {
      const el = byTestId(testId);
      return el && !el.disabled ? el : null;
    }, why);

  const checks = {};
  const summary = {};

  // Wait for map & open HarnessPanel -> Orchestrator -> `多工种会审与评测` after full reload
  const r0Btn = await wait(() => {
    const canvas = document.querySelector(".maplibregl-canvas");
    if (!canvas) return null;
    const toolbar = document.querySelector('[role="group"][aria-label="地图工具"]');
    if (!toolbar) return null;
    const btn = [...toolbar.querySelectorAll("button")].find(
      (b) => (b.textContent || "").trim() === "方案推演",
    );
    return btn && !btn.disabled ? btn : null;
  }, "after reload: map canvas and 方案推演 button ready");
  r0Btn.click();

  (await wait(() => byTestId("harness-tab-orchestrator"), "after reload: orchestrator tab")).click();
  checks.coldReloadClearedInMemoryLogs = (window.__l6fQa?.httpLog || []).length === 0;
  (await wait(() => byTestId("orchestrator-l6-cognition-view"), "after reload: 4th cognition tab")).click();

  await wait(
    () =>
      cogLogs("GET", "/harness-cognition/overview").length >= 1 &&
      Boolean(byTestId("cognition-pareto-archetype-0")) &&
      Boolean(byTestId("cognition-verifier5-badge")) &&
      Boolean(byTestId("cognition-benchmark-cases")),
    "after reload: GET /overview hydrated pareto, verifier5, and benchmark cases",
    360,
    50,
  );
  await delay(100);

  const ovLog = cogLogs("GET", "/harness-cognition/overview")[0];
  const ovJson = ovLog?.json || {};
  const v5ReloadText = (byTestId("cognition-verifier5-badge")?.textContent || "").trim();
  const reloadBenchCount = byTestId("cognition-benchmark-cases")?.querySelectorAll("li").length || 0;
  const reloadMdBtn = document.querySelector('[aria-label="导出 Markdown 评测报告"]');
  const reloadCsvBtn = document.querySelector('[aria-label="导出 CSV 评测明细"]');
  const reloadParetoCount = document.querySelectorAll('[data-testid^="cognition-pareto-archetype-"]').length;

  summary.reloadHydration = {
    overviewStatus: ovLog?.status,
    paretoArchetypeCards: reloadParetoCount,
    verifier5Text: v5ReloadText,
    benchmarkCaseRows: reloadBenchCount,
    hasMdExport: Boolean(reloadMdBtn),
    hasCsvExport: Boolean(reloadCsvBtn),
  };
  checks.reloadHydratesOverviewParetoVerifier5And18BenchmarkCases = Boolean(
    ovLog?.status === 200 &&
      Array.isArray(ovJson.latest_pareto?.frontier_candidates) &&
      ovJson.latest_pareto.frontier_candidates.length >= 1 &&
      reloadParetoCount >= 1 &&
      ovJson.latest_joint_review?.verifier5_audit?.fabricated_number_count === 0 &&
      ovJson.latest_joint_review?.verifier5_audit?.contradiction_count === 0 &&
      v5ReloadText === "0 编造数字 · 0 矛盾" &&
      Array.isArray(ovJson.latest_benchmark?.cases) &&
      ovJson.latest_benchmark.cases.length === 18 &&
      reloadBenchCount === 18 &&
      Boolean(reloadMdBtn) &&
      Boolean(reloadCsvBtn),
  );

  // Switch to ModelingStudioPane (`三维建模`)
  (await wait(() => byTestId("harness-tab-modeling"), "harness-tab-modeling mounted")).click();
  const locksPanel = await wait(
    () => byTestId("modeling-design-locks-panel"),
    "modeling-design-locks-panel mounted",
  );
  checks.modelingDesignLocksPanelVisible = Boolean(locksPanel);

  // Expand optional JSON override details & enter edited buildings payload
  const detailsEl = locksPanel.querySelector("details");
  if (detailsEl) detailsEl.open = true;
  const overrideTextarea = locksPanel.querySelector('textarea[aria-label="改图后建筑 JSON 覆盖"]');
  if (!overrideTextarea) throw new Error("Missing edited buildings JSON override textarea");
  setVal(overrideTextarea, JSON.stringify(fixtures.editedBuildingsPayload));
  await delay(60);

  // Compute Diff via UI button
  (await waitEnabled("modeling-compute-diff", "Compute Diff button ready")).click();
  await wait(
    () => cogLogs("POST", "/harness-cognition/design-locks/diff").length === 1,
    "POST /design-locks/diff completed",
    360,
    50,
  );
  const diffSummary = await wait(() => byTestId("modeling-diff-summary"), "modeling-diff-summary rendered");
  await waitEnabled("modeling-compute-diff", "Compute Diff settled");
  await delay(80);

  const diffLog = cogLogs("POST", "/harness-cognition/design-locks/diff")[0];
  const diffJson = diffLog?.json || {};
  const proposedLocks = Array.isArray(diffJson.proposed_locks) ? diffJson.proposed_locks : [];
  summary.designLockDiff = {
    httpStatus: diffLog?.status,
    status: diffJson.status,
    changesCount: Array.isArray(diffJson.changes) ? diffJson.changes.length : 0,
    proposedLockCount: proposedLocks.length,
  };
  checks.modelingDiffDetectsChangesAndProposedLocks = Boolean(
    diffLog?.status === 200 &&
      diffJson.status === "ok" &&
      proposedLocks.length >= 2 &&
      Boolean(diffSummary) &&
      Boolean(byTestId("modeling-confirm-locks")),
  );

  // Confirm Human Design Locks via UI button (`confirmed_by: "human_ui"`)
  (await waitEnabled("modeling-confirm-locks", "Confirm locks button ready")).click();
  await wait(
    () => cogLogs("POST", "/harness-cognition/design-locks/confirm").length === 1,
    "POST /design-locks/confirm completed",
    360,
    50,
  );
  await waitEnabled("modeling-confirm-locks", "Confirm locks settled");
  await delay(100);

  const confirmLog = cogLogs("POST", "/harness-cognition/design-locks/confirm")[0];
  const confirmJson = confirmLog?.json || {};
  const activeLockItems = Array.isArray(confirmJson.active_locks) ? confirmJson.active_locks : [];
  const confirmedLockIds = activeLockItems.map((l) => l.lock_id);
  const activeListEl = byTestId("modeling-active-locks-list");
  const activeListRows = activeListEl && activeListEl.tagName === "UL" ? activeListEl.querySelectorAll("li").length : 0;

  summary.confirmLocks = {
    httpStatus: confirmLog?.status,
    confirmedCount: confirmJson.confirmed_count,
    activeLockCount: activeLockItems.length,
    renderedActiveRows: activeListRows,
  };
  checks.modelingConfirmLocksPersistsAndRendersInActiveList = Boolean(
    confirmLog?.status === 200 &&
      confirmJson.confirmed_count >= 2 &&
      activeLockItems.length >= 2 &&
      activeListEl &&
      activeListEl.tagName === "UL" &&
      activeListRows === activeLockItems.length,
  );

  // Rebalance around confirmed Human Design Locks via UI button
  (await waitEnabled("modeling-rebalance-locks", "Rebalance button ready")).click();
  await wait(
    () => cogLogs("POST", "/harness-cognition/design-locks/rebalance").length === 1,
    "POST /design-locks/rebalance completed",
    420,
    50,
  );
  const rebalanceBox = await wait(() => byTestId("modeling-rebalance-result"), "modeling-rebalance-result rendered");
  await waitEnabled("modeling-rebalance-locks", "Rebalance settled");
  await delay(100);

  const rebLog = cogLogs("POST", "/harness-cognition/design-locks/rebalance")[0];
  const rebJson = rebLog?.json || {};
  const rebText = rebalanceBox?.textContent || "";
  const compBadgeText = (byTestId("modeling-rebalance-compliance-badge")?.textContent || "").trim();
  const compDetailText = (byTestId("modeling-rebalance-compliance-detail")?.textContent || "").trim();
  const lockedCnt = Array.isArray(rebJson.locked_buildings) ? rebJson.locked_buildings.length : null;
  const infillCnt = Array.isArray(rebJson.infill_buildings) ? rebJson.infill_buildings.length : null;
  const achievedFar = rebJson.metrics?.achieved_far;
  const totalGfa = rebJson.metrics?.total_gfa_m2;

  summary.rebalance = {
    httpStatus: rebLog?.status,
    status: rebJson.status,
    lockedBuildings: lockedCnt,
    infillBuildings: infillCnt,
    achievedFar,
    totalGfaM2: totalGfa,
    complianceBadge: compBadgeText,
    complianceDetail: compDetailText,
  };
  checks.modelingRebalanceRendersRealCountsFarGfaAndCompliance = Boolean(
    rebLog?.status === 200 &&
      typeof lockedCnt === "number" &&
      lockedCnt >= 1 &&
      typeof infillCnt === "number" &&
      infillCnt >= 1 &&
      typeof achievedFar === "number" &&
      achievedFar > 0 &&
      typeof totalGfa === "number" &&
      totalGfa > 0 &&
      rebText.includes(`${lockedCnt} / ${infillCnt} 栋`) &&
      !rebText.includes("0 / 0") &&
      !rebText.includes("数据不足") &&
      rebJson.lock_compliance_audit?.all_locks_honored === true &&
      compBadgeText === "全部冻结锁严守合规" &&
      compDetailText.includes("0.00 ㎡"),
  );

  checks.phase3ZeroPageErrors = Boolean(window.__l6fQa) && window.__l6fQa.pageErrors.length === 0;
  return {
    checks,
    summary,
    confirmedLockIds,
    proposedLocks,
    pageErrors: window.__l6fQa?.pageErrors || [],
  };
}

// ── Browser Phase 4: Delete 1st lock via UI button & confirm removal from active list
async function runBrowserPhase4DeleteFirstLock(firstLockId) {
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  const wait = async (fn, why, maxSteps = 200, stepMs = 50) => {
    for (let i = 0; i < maxSteps; i++) {
      const v = fn();
      if (v) return v;
      await delay(stepMs);
    }
    throw new Error(`${why} | bodyText=${(document.body.innerText || "").slice(0, 700)}`);
  };

  const delBtn = await wait(
    () => document.querySelector(`[data-testid="modeling-delete-lock-${firstLockId}"]`),
    `Delete button for lock ${firstLockId} mounted`,
  );
  const rowsBefore = document.querySelectorAll('[data-testid="modeling-active-locks-list"] > li').length;
  delBtn.click();

  await wait(
    () => !document.querySelector(`[data-testid="modeling-delete-lock-${firstLockId}"]`),
    `Lock ${firstLockId} removed from UI active list`,
  );
  await delay(80);
  const rowsAfter = document.querySelectorAll('[data-testid="modeling-active-locks-list"] > li').length;
  return {
    uiDeleteRemovedFirstLock: rowsAfter === rowsBefore - 1,
    rowsBefore,
    rowsAfter,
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

  const preloadPath = path.join(scratchDir, "l6f-preload.cjs");
  fs.writeFileSync(preloadPath, PRELOAD_TEMPLATE, "utf-8");

  const ses = session.fromPartition("l6f-offline-e2e");
  const outboundRequests = [];
  const failedNetworkRequests = [];
  const benignStartupDefaultProject409s = [];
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
  ses.webRequest.onCompleted((details) => {
    if (details.statusCode >= 400) {
      let loc = details.url;
      let isBenignDefaultProjectRace = false;
      try {
        const parsed = new URL(details.url);
        parsed.searchParams.delete("token");
        loc = `${parsed.origin}${parsed.pathname}${parsed.search}`;
        isBenignDefaultProjectRace =
          details.statusCode === 409 &&
          details.method === "GET" &&
          (parsed.pathname === "/api/v1/project-layers" ||
            parsed.pathname === "/api/v1/project-overlays") &&
          parsed.searchParams.get("project_id") === "changchun_default";
      } catch {}
      const entry = `${details.statusCode} ${details.method} ${loc}`;
      if (isBenignDefaultProjectRace) {
        benignStartupDefaultProject409s.push(entry);
      } else {
        failedNetworkRequests.push(entry);
      }
    }
  });
  ses.webRequest.onErrorOccurred((details) => {
    if (details.error !== "net::ERR_ABORTED") {
      failedNetworkRequests.push(`${details.error} ${details.method} ${details.url.split("?")[0]}`);
    }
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

  const appUrl = `${apiBase}/?token=${encodeURIComponent(sessionToken)}#/diagnosis`;
  await win.loadURL(appUrl);

  // Phase 1: Boot -> OrchestratorPane sub-tabs -> Switch to 4th tab `多工种会审与评测` (read-only)
  const phase1 = await win.webContents.executeJavaScript(`(${runBrowserPhase1.toString()})()`, true);
  const checks = { ...phase1.checks };
  const summary = { ...phase1.summary };

  checks.proposalsDbNotCreatedOnInitialReadOnlyLoad =
    !fs.existsSync(proposalsDbPath) && !fs.existsSync(proposalsWalPath);

  // Lock statutory planning conditions (L6-A) so Pareto / Joint Review / Rebalance operate against real bounds
  const lockCondRes = await fetch(`${apiBase}/api/v1/harness-planning/conditions/lock`, {
    method: "POST",
    headers: { ...authHeaders, "Content-Type": "application/json" },
    body: JSON.stringify({
      project_id: projectId,
      conditions: {
        max_far: 2.4,
        max_height_m: 45.0,
        max_density_pct: 38.0,
        min_green_ratio_pct: 28.0,
        min_setback_m: 5.0,
      },
      note: "L6-F E2E 锁定法定规划条件（配合帕累托/会审/锁配平）",
    }),
  });
  const lockCondJson = await lockCondRes.json();
  summary.lockedPlanningCondition = {
    httpStatus: lockCondRes.status,
    revision: lockCondJson?.locked?.revision ?? null,
  };
  checks.l6aPlanningConditionLockedCleanly = Boolean(
    lockCondRes.status === 200 && lockCondJson?.locked?.revision >= 1,
  );

  // Phase 2: Run Pareto Frontier + Morphology Critic + 4-Discipline Joint Review + 18-Case Benchmark + In-Pane Refresh
  const phase2 = await win.webContents.executeJavaScript(`(${runBrowserPhase2.toString()})()`, true);
  Object.assign(checks, phase2.checks);
  Object.assign(summary, phase2.summary);

  // Phase 3: True cold page reload -> verify GET /overview cold hydration -> ModelingStudioPane Diff/Confirm/Rebalance
  await new Promise((resolve, reject) => {
    const onDone = () => {
      win.webContents.removeListener("did-fail-load", onFail);
      resolve();
    };
    const onFail = (_ev, code, desc) => {
      win.webContents.removeListener("did-finish-load", onDone);
      reject(new Error(`Cold reload failed (${code}): ${desc}`));
    };
    win.webContents.once("did-finish-load", onDone);
    win.webContents.once("did-fail-load", onFail);
    win.webContents.reloadIgnoringCache();
  });
  const phase3 = await win.webContents.executeJavaScript(
    `(${runBrowserPhase3.toString()})(${JSON.stringify(fixtures)})`,
    true,
  );
  Object.assign(checks, phase3.checks);
  Object.assign(summary, phase3.summary);

  // Direct API security checks via Node `fetch` using X-UD-Token
  const confirmedLockIds = Array.isArray(phase3.confirmedLockIds) ? phase3.confirmedLockIds : [];
  assert.ok(confirmedLockIds.length >= 1, "Expected at least 1 confirmed human design lock");
  const firstLockId = confirmedLockIds[0];

  const nonHumanConfirmRes = await fetch(`${apiBase}/api/v1/harness-cognition/design-locks/confirm`, {
    method: "POST",
    headers: { ...authHeaders, "Content-Type": "application/json" },
    body: JSON.stringify({
      project_id: projectId,
      locks: phase3.proposedLocks,
      confirmed_by: "agent",
    }),
  });
  const nonHumanConfirmBody = await nonHumanConfirmRes.text();

  const nonHumanDeleteRes = await fetch(
    `${apiBase}/api/v1/harness-cognition/design-locks/${encodeURIComponent(firstLockId)}?project_id=${encodeURIComponent(projectId)}&actor=agent`,
    { method: "DELETE", headers: authHeaders },
  );
  const nonHumanDeleteBody = await nonHumanDeleteRes.text();

  const badLimit201Res = await fetch(
    `${apiBase}/api/v1/harness-cognition/design-locks?project_id=${encodeURIComponent(projectId)}&limit=201`,
    { method: "GET", headers: authHeaders },
  );
  const badLimit201Body = await badLimit201Res.text();

  const badLimitAbcRes = await fetch(
    `${apiBase}/api/v1/harness-cognition/design-locks?project_id=${encodeURIComponent(projectId)}&limit=abc`,
    { method: "GET", headers: authHeaders },
  );
  const badLimitAbcBody = await badLimitAbcRes.text();

  summary.securityProbes = {
    nonHumanConfirmStatus: nonHumanConfirmRes.status,
    nonHumanDeleteStatus: nonHumanDeleteRes.status,
    badLimit201Status: badLimit201Res.status,
    badLimitAbcStatus: badLimitAbcRes.status,
  };
  checks.securityNonHumanConfirmRejected403 =
    nonHumanConfirmRes.status === 403 && nonHumanConfirmBody.includes("HUMAN_ONLY_LOCK_SOVEREIGNTY");
  checks.securityNonHumanDeleteRejected403 =
    nonHumanDeleteRes.status === 403 && nonHumanDeleteBody.includes("HUMAN_ONLY_LOCK_SOVEREIGNTY");
  checks.securityInvalidLimit201Rejected400 =
    badLimit201Res.status === 400 && badLimit201Body.includes("INVALID_LIMIT");
  checks.securityInvalidLimitAbcRejected400 =
    badLimitAbcRes.status === 400 && badLimitAbcBody.includes("INVALID_LIMIT");

  // Delete 1st lock cleanly via UI button, remaining locks via `actor=human_ui` API, verify removal
  const phase4 = await win.webContents.executeJavaScript(
    `(${runBrowserPhase4DeleteFirstLock.toString()})(${JSON.stringify(firstLockId)})`,
    true,
  );
  let allRemainingDeletedOk = true;
  for (const lid of confirmedLockIds.slice(1)) {
    const delRes = await fetch(
      `${apiBase}/api/v1/harness-cognition/design-locks/${encodeURIComponent(lid)}?project_id=${encodeURIComponent(projectId)}&actor=human_ui`,
      { method: "DELETE", headers: authHeaders },
    );
    const delJson = await delRes.json();
    if (delRes.status !== 200 || delJson.deactivated !== true) {
      allRemainingDeletedOk = false;
    }
  }
  const verifyEmptyLocksRes = await fetch(
    `${apiBase}/api/v1/harness-cognition/design-locks?project_id=${encodeURIComponent(projectId)}&active_only=true`,
    { method: "GET", headers: authHeaders },
  );
  const verifyEmptyLocksJson = await verifyEmptyLocksRes.json();

  summary.lockCleanup = {
    ...phase4,
    allRemainingDeletedOk,
    activeLocksRemainingAfterCleanup: verifyEmptyLocksJson.count,
  };
  checks.testLocksCleanlyDeletedViaUiAndHumanApi = Boolean(
    phase4.uiDeleteRemovedFirstLock &&
      allRemainingDeletedOk &&
      verifyEmptyLocksRes.status === 200 &&
      verifyEmptyLocksJson.count === 0,
  );

  summary.benignStartupDefaultProject409s = benignStartupDefaultProject409s;
  const allPageErrors = [...(phase2.pageErrors || []), ...(phase3.pageErrors || [])];
  checks.zeroOutboundNetworkRequests = outboundRequests.length === 0;
  checks.zeroUnexpectedFailedNetworkRequests = failedNetworkRequests.length === 0;
  checks.zeroConsoleErrors = consoleErrors.length === 0;
  checks.zeroRenderCrashes = !renderCrashed;

  fs.writeFileSync(
    reportPath,
    JSON.stringify(
      {
        checks,
        summary,
        outboundRequests,
        failedNetworkRequests,
        consoleErrors,
        pageErrors: allPageErrors,
      },
      null,
      2,
    ),
    "utf-8",
  );

  if (outboundRequests.length > 0) console.error("outboundRequests:", outboundRequests);
  if (failedNetworkRequests.length > 0) console.error("failedNetworkRequests:", failedNetworkRequests);
  if (consoleErrors.length > 0) console.error("consoleErrors:", consoleErrors);
  if (allPageErrors.length > 0) console.error("pageErrors:", allPageErrors);

  win.destroy();

  assert.deepEqual(outboundRequests, [], "Expected zero outbound network requests");
  assert.deepEqual(failedNetworkRequests, [], "Expected zero unexpected failed network requests");
  assert.deepEqual(consoleErrors, [], "Expected zero console errors");
  assert.deepEqual(allPageErrors, [], "Expected zero page errors");
  assert.equal(renderCrashed, false, "Expected zero renderer crashes");
  const failed = Object.keys(checks).filter((k) => !checks[k]);
  assert.deepEqual(failed, [], `Electron checks failed: ${failed.join(", ")}`);
}

app.on("window-all-closed", () => {});
setTimeout(() => {
  console.error("Electron E2E global timeout reached");
  app.exit(1);
}, 165000);
app
  .whenReady()
  .then(mainElectron)
  .then(() => app.exit(0))
  .catch((err) => {
    console.error(err);
    app.exit(1);
  });
