"""Lightweight Read-Only Narrow MCP Server (JSON-RPC 2.0 over stdio or loopback HTTP).

Strict Security Model:
- Exposes ONLY 4 read-only tools:
    1. get_authorized_project_meta
    2. get_diagnosis_summary
    3. get_adopted_proposals
    4. search_project_materials_summary
- In-process loopback RPC reuses `SpatialEngineV2`'s locked cursor so it NEVER conflicts with
  an active RW DuckDB connection on `workspace.duckdb`.
- Standalone stdio opens DuckDB strictly with `read_only=True` and `enable_external_access=false`,
  with transparent temp-dir snapshot copy (+ `.wal` when present) and GeoParquet cache / graceful
  locked fallback on Windows exclusive file locks (guaranteed zero mutation to `workspace.duckdb`).
- Enforces JSON Schema `additionalProperties: false`, required keys, types, and bounds on `tools/call`.
- Respects `project-materials.duckdb` `ai_status="disconnected"` boundary: raw text excerpts of
  disconnected materials are NEVER exposed to MCP clients (metadata + block/offset locators only).
- Any write / delete / SQL / shell / desktop tool call is IMMEDIATELY denied with JSON-RPC error
  -32601 (`PERMISSION_DENIED_READONLY_MCP`).
- Any cross-project `project_id` request is IMMEDIATELY denied with -32003 (`UNAUTHORIZED_PROJECT_SCOPE`).
- Never leaks raw exception strings, file paths, API keys, `.env`, original material BLOBs, or
  files outside the authorized project directory.
"""
from __future__ import annotations

from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Any

import duckdb

from desktop.backend.harness_sp1.store import _DB_LOCK, _check_ref

MCP_PROTOCOL_VERSION = "2024-11-05"
MCP_SERVER_NAME = "ultimatedesign-harness-readonly-mcp"
MCP_SERVER_VERSION = "2.3.0"
_RO_DB_CONFIG = {"enable_external_access": "false", "threads": "1"}
_PARQUET_LAYER_ALLOWLIST = (
    "boundary",
    "plots",
    "buildings",
    "landuse",
    "roads",
    "rails",
    "water",
    "poi",
    "traffic",
    "gvi",
    "nlp",
    "road_syntax_v2",
    "fused_plots",
)

MCP_READONLY_TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_authorized_project_meta",
        "description": "Read-only: query authorized project ID, boundary status, table inventory, and read-only policy.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string", "minLength": 1, "maxLength": 128}},
            "additionalProperties": False,
        },
    },
    {
        "name": "get_diagnosis_summary",
        "description": "Read-only: fetch quantitative site diagnosis summary (road syntax, GVI coverage, AHP-MPI counts; missing stays null).",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string", "minLength": 1, "maxLength": 128}},
            "additionalProperties": False,
        },
    },
    {
        "name": "get_adopted_proposals",
        "description": "Read-only: read saved proposal tree nodes, massing studies, and negotiation matrices from harness-proposals.duckdb.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "search_project_materials_summary",
        "description": (
            "Read-only: search parsed local project-materials.duckdb returning metadata and paragraph/offset "
            "locators (no raw BLOBs; ai_status='disconnected' materials never expose raw text excerpts)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "query": {"type": "string", "minLength": 1, "maxLength": 64},
                "include_excerpts": {"type": "boolean"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
]
_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {t["name"]: t["inputSchema"] for t in MCP_READONLY_TOOLS}
_ALLOWED_TOOL_NAMES = frozenset(_TOOL_SCHEMAS.keys())
_SAFE_VALIDATION_CODES = frozenset({
    "INVALID_ARGUMENTS",
    "UNKNOWN_TOOL_ARGUMENT",
    "MISSING_REQUIRED_ARGUMENT",
    "INVALID_ARGUMENT_TYPE",
    "INVALID_ARGUMENT_RANGE",
    "QUERY_REQUIRED",
    "INVALID_PROJECT_ID",
})
_SAFE_PERMISSION_CODES = frozenset({
    "UNAUTHORIZED_PROJECT_SCOPE",
    "PERMISSION_DENIED",
})


class MCPValidationError(ValueError):
    """Sanitized client input validation error carrying a fixed public error code."""

    def __init__(self, code: str):
        self.code = code if code in _SAFE_VALIDATION_CODES else "INVALID_ARGUMENTS"
        super().__init__(self.code)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _num(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        return False
    return math.isfinite(float(val))


def _safe_json_loads(raw: Any, default: Any) -> Any:
    if not isinstance(raw, str) or not raw.strip():
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _table_columns(db, table_name: str) -> set[str]:
    rows = db.execute(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_catalog = current_database() AND table_schema = 'main' AND table_name = ?
        """,
        [table_name],
    ).fetchall()
    return {str(r[0]) for r in rows}


def _main_tables(db) -> set[str]:
    rows = db.execute(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_catalog = current_database() AND table_schema = 'main'
        """
    ).fetchall()
    return {str(r[0]) for r in rows}


def _validate_tool_args(tool_name: str, raw_args: Any) -> dict[str, Any]:
    """Enforce JSON Schema additionalProperties=false, required keys, types, and bounds."""
    schema = _TOOL_SCHEMAS[tool_name]
    if raw_args is None:
        args: dict[str, Any] = {}
    elif isinstance(raw_args, dict):
        args = raw_args
    else:
        raise MCPValidationError("INVALID_ARGUMENTS")

    props = schema.get("properties") or {}
    if schema.get("additionalProperties") is False:
        extra = set(args.keys()) - set(props.keys())
        if extra:
            raise MCPValidationError("UNKNOWN_TOOL_ARGUMENT")

    for req_key in schema.get("required") or ():
        if req_key not in args or args[req_key] is None:
            raise MCPValidationError("MISSING_REQUIRED_ARGUMENT")

    validated: dict[str, Any] = {}
    for key, val in args.items():
        if val is None:
            if key in (schema.get("required") or ()):
                raise MCPValidationError("MISSING_REQUIRED_ARGUMENT")
            continue
        spec = props.get(key) or {}
        expected_type = spec.get("type")
        if expected_type == "string":
            if not isinstance(val, str):
                raise MCPValidationError("INVALID_ARGUMENT_TYPE")
            min_len = spec.get("minLength")
            max_len = spec.get("maxLength")
            check_s = val.strip() if (min_len is not None and min_len >= 1) else val
            if min_len is not None and len(check_s) < int(min_len):
                raise MCPValidationError("INVALID_ARGUMENT_RANGE")
            if max_len is not None and len(val) > int(max_len):
                raise MCPValidationError("INVALID_ARGUMENT_RANGE")
            validated[key] = val
        elif expected_type == "integer":
            if type(val) is not int:
                raise MCPValidationError("INVALID_ARGUMENT_TYPE")
            lo = spec.get("minimum")
            hi = spec.get("maximum")
            if (lo is not None and val < int(lo)) or (hi is not None and val > int(hi)):
                raise MCPValidationError("INVALID_ARGUMENT_RANGE")
            validated[key] = val
        elif expected_type == "boolean":
            if type(val) is not bool:
                raise MCPValidationError("INVALID_ARGUMENT_TYPE")
            validated[key] = val
        else:
            raise MCPValidationError("INVALID_ARGUMENT_TYPE")
    return validated


def _load_stage_bus_mpi_scores(db, tables: set[str]) -> dict[str, float]:
    if "stage_bus" not in tables:
        return {}
    row = db.execute(
        "SELECT payload_json FROM stage_bus WHERE stage_code = '05' AND key = 'mpi_ranking' LIMIT 1"
    ).fetchone()
    if not row or not row[0]:
        return {}
    payload = _safe_json_loads(row[0], None)
    if isinstance(payload, dict):
        items = payload.get("ranking") or payload.get("mpi_ranking") or []
    elif isinstance(payload, list):
        items = payload
    else:
        return {}
    scores: dict[str, float] = {}
    for entry in items:
        if not isinstance(entry, dict) or entry.get("simulated") is True:
            continue
        pid = entry.get("plot_id")
        val = entry.get("mpi_score")
        if pid is not None and _num(val) and 0.0 <= float(val) <= 100.0:
            scores[str(pid)] = round(float(val), 3)
    return scores


def _gvi_provenance_allowed(db, tables: set[str], gvi_count: int) -> bool:
    """Verify GVI provenance when stage_bus explicit project provenance is active.

    If `stage_bus` has explicit boundary provenance (`layer_source_boundary`) — indicating a real
    project workspace — require matching `layer_source_gvi` metadata so unverified seed points are
    not averaged as measured samples. Minimal standalone DBs without `stage_bus` still summarize
    finite [0, 100] values directly.
    """
    if "stage_bus" not in tables:
        return True
    b_row = db.execute(
        "SELECT payload_json FROM stage_bus WHERE stage_code = '00' AND key = 'layer_source_boundary' LIMIT 1"
    ).fetchone()
    if not b_row or not b_row[0]:
        return True
    g_row = db.execute(
        "SELECT payload_json FROM stage_bus WHERE stage_code = '00' AND key = 'layer_source_gvi' LIMIT 1"
    ).fetchone()
    if not g_row or not g_row[0]:
        return False
    meta = _safe_json_loads(g_row[0], {})
    if not isinstance(meta, dict) or not meta.get("file") or not meta.get("count"):
        return False
    return int(meta["count"]) == gvi_count


class ReadOnlyHarnessMCPServer:
    """Project-scoped, strictly read-only JSON-RPC 2.0 MCP server with fail-closed access control."""

    def __init__(
        self,
        project_dir: Path | str,
        authorized_project_id: str,
        *,
        engine: Any | None = None,
        audit_log: list[dict[str, Any]] | None = None,
        audit_lock: Any | None = None,
        prefer_snapshot_copy: bool = False,
    ):
        self.project_dir = Path(project_dir).resolve()
        self.authorized_project_id = _check_ref(authorized_project_id, "INVALID_PROJECT_ID")
        self._engine = engine
        self._audit_lock = audit_lock
        self.audit_log: list[dict[str, Any]] = audit_log if audit_log is not None else []
        self._prefer_snapshot_copy = bool(prefer_snapshot_copy)

    def _log(self, method: str, tool: str | None, allowed: bool, detail: str = "") -> None:
        entry = {
            "timestamp": _now_iso(),
            "project_id": self.authorized_project_id,
            "method": method,
            "tool": tool,
            "allowed": allowed,
            "detail": detail[:120],
        }
        ctx = self._audit_lock if self._audit_lock is not None else nullcontext()
        with ctx:
            self.audit_log.append(entry)
            if len(self.audit_log) > 200:
                del self.audit_log[:-200]

    def _verify_scope(self, args: dict[str, Any]) -> None:
        req_pid = args.get("project_id")
        if req_pid is not None and str(req_pid) != self.authorized_project_id:
            raise PermissionError("UNAUTHORIZED_PROJECT_SCOPE")

    def _safe_target(self, filename: str) -> Path | None:
        raw = self.project_dir / filename
        if raw.is_symlink() or raw.is_junction():
            return None
        target = raw.resolve()
        if target.parent != self.project_dir or not target.is_file():
            return None
        return target

    @staticmethod
    def _open_temp_snapshot(target: Path):
        """Copy a DuckDB file (+ optional .wal) to a disposable temp dir and open read_only=True.

        Original files in the project directory are NEVER modified.
        """
        td = tempfile.TemporaryDirectory(prefix="ud_mcp_ro_")
        try:
            dst = Path(td.name) / target.name
            shutil.copy2(target, dst)
            wal = Path(str(target) + ".wal")
            if wal.is_file() and not wal.is_symlink() and not wal.is_junction():
                try:
                    shutil.copy2(wal, Path(str(dst) + ".wal"))
                except OSError:
                    pass
            try:
                conn = duckdb.connect(str(dst), read_only=True, config=_RO_DB_CONFIG)
            except duckdb.Error:
                # If an uncheckpointed WAL exists in the disposable temp copy, fold it strictly
                # inside the temp copy only, then reopen read_only=True.
                with closing(duckdb.connect(str(dst), config=_RO_DB_CONFIG)) as tmp_rw:
                    tmp_rw.execute("CHECKPOINT")
                conn = duckdb.connect(str(dst), read_only=True, config=_RO_DB_CONFIG)
            return conn, td
        except Exception:
            td.cleanup()
            raise

    def _open_parquet_cache_ro(self) -> duckdb.DuckDBPyConnection | None:
        """Read-only in-memory fallback over project cache_geoparquet/*.parquet when Windows exclusively locks workspace.duckdb."""
        pq_dir_raw = self.project_dir / "cache_geoparquet"
        if pq_dir_raw.is_symlink() or pq_dir_raw.is_junction() or not pq_dir_raw.is_dir():
            return None
        pq_dir = pq_dir_raw.resolve()
        if pq_dir.parent != self.project_dir:
            return None
        loaded_any = False
        conn = duckdb.connect(":memory:", config=_RO_DB_CONFIG)
        try:
            import pyarrow.parquet as pq

            for tbl in _PARQUET_LAYER_ALLOWLIST:
                fp = pq_dir / f"{tbl}.parquet"
                if not fp.is_file() or fp.is_symlink() or fp.is_junction():
                    continue
                if fp.resolve().parent != pq_dir:
                    continue
                try:
                    arrow_tbl = pq.read_table(str(fp))
                    tmp_view = f"_pq_{tbl}"
                    conn.register(tmp_view, arrow_tbl)
                    conn.execute(f'CREATE TABLE "{tbl}" AS SELECT * FROM "{tmp_view}"')
                    conn.unregister(tmp_view)
                    loaded_any = True
                except Exception:
                    continue
        except Exception:
            conn.close()
            return None
        if not loaded_any:
            conn.close()
            return None
        return conn

    @contextmanager
    def _workspace_ro(self):
        """Yield `(db_cursor_or_conn, source_label)` without ever conflicting with an active RW SpatialEngineV2."""
        # Tier 1: In-process locked cursor from SpatialEngineV2 (zero config conflict, zero file lock)
        if self._engine is not None:
            conns = getattr(self._engine, "_connections", None)
            live = conns.get(self.authorized_project_id) if isinstance(conns, dict) else None
            if live is not None:
                cur = live.cursor()
                try:
                    yield cur, "engine_cursor"
                finally:
                    cur.close()
                return

        target = self._safe_target("workspace.duckdb")
        if target is None:
            yield None, "missing"
            return

        # Tier 2: Direct read_only=True connection (when no active exclusive writer holds workspace.duckdb)
        if not self._prefer_snapshot_copy:
            try:
                conn = duckdb.connect(str(target), read_only=True, config=_RO_DB_CONFIG)
                try:
                    yield conn, "direct_ro"
                finally:
                    conn.close()
                return
            except (duckdb.IOException, duckdb.ConnectionException, OSError):
                pass

        # Tier 3: Transparent temp-dir snapshot copy (works on POSIX locks and non-exclusive shares)
        try:
            conn, td = self._open_temp_snapshot(target)
            try:
                yield conn, "temp_snapshot_ro"
            finally:
                try:
                    conn.close()
                finally:
                    td.cleanup()
            return
        except (duckdb.Error, OSError):
            pass

        # Tier 4a: Windows exclusive-lock fallback via unlocked GeoParquet cache
        pq_conn = self._open_parquet_cache_ro()
        if pq_conn is not None:
            try:
                yield pq_conn, "parquet_cache_ro"
            finally:
                pq_conn.close()
            return

        # Tier 4b: Graceful read-only degradation (original workspace.duckdb is exclusively OS-locked)
        yield None, "locked_by_active_writer"

    @contextmanager
    def _file_ro(self, filename: str, *, use_proposals_lock: bool = False):
        """Open a secondary project DuckDB file strictly read-only with lock + temp-snapshot fallback."""
        target = self._safe_target(filename)
        if target is None:
            yield None
            return
        lock_ctx = _DB_LOCK if use_proposals_lock else nullcontext()
        with lock_ctx:
            if not self._prefer_snapshot_copy:
                try:
                    conn = duckdb.connect(str(target), read_only=True, config=_RO_DB_CONFIG)
                    try:
                        yield conn
                    finally:
                        conn.close()
                    return
                except (duckdb.IOException, duckdb.ConnectionException, OSError):
                    pass
            try:
                conn, td = self._open_temp_snapshot(target)
                try:
                    yield conn
                finally:
                    try:
                        conn.close()
                    finally:
                        td.cleanup()
                return
            except (duckdb.Error, OSError):
                yield None

    def _tool_get_meta(self, args: dict[str, Any]) -> dict[str, Any]:
        self._verify_scope(args)
        ws_tables: list[str] = []
        boundary_count: int | None = 0
        with self._workspace_ro() as (db, source):
            if db is not None:
                ws_tables = sorted(_main_tables(db))
                if "boundary" in ws_tables:
                    boundary_count = int(db.execute("SELECT COUNT(*) FROM boundary").fetchone()[0] or 0)
            elif source == "locked_by_active_writer":
                boundary_count = None
        return {
            "project_id": self.authorized_project_id,
            "read_only": True,
            "workspace_present": source != "missing",
            "workspace_locked": source == "locked_by_active_writer",
            "workspace_source": source,
            "workspace_tables": ws_tables,
            "boundary_feature_count": boundary_count,
            "proposals_db_present": self._safe_target("harness-proposals.duckdb") is not None,
            "materials_db_present": self._safe_target("project-materials.duckdb") is not None,
            "policy": "STRICT_READ_ONLY_NARROW_MCP",
        }

    def _tool_get_diagnosis_summary(self, args: dict[str, Any]) -> dict[str, Any]:
        self._verify_scope(args)
        with self._workspace_ro() as (db, source):
            if db is None:
                if source == "locked_by_active_writer":
                    return {
                        "project_id": self.authorized_project_id,
                        "status": "insufficient_data",
                        "reason_code": "WORKSPACE_LOCKED_BY_ACTIVE_WRITER",
                        "workspace_locked": True,
                        "road_syntax_count": None,
                        "gvi_sample_count": None,
                        "mean_gvi_pct": None,
                        "plot_count": None,
                        "mpi_measured_count": None,
                        "mean_mpi_score": None,
                        "notice": "workspace.duckdb 正被活动进程独占读写锁占用；缺测指标保持 null，绝不补 0。",
                    }
                return {
                    "project_id": self.authorized_project_id,
                    "status": "insufficient_data",
                    "reason_code": "NO_WORKSPACE_DB",
                }

            tables = _main_tables(db)
            road_count = int(db.execute("SELECT COUNT(*) FROM road_syntax_v2").fetchone()[0] or 0) if "road_syntax_v2" in tables else 0

            # Safe GVI summary: finite [0, 100] only, optional scalar boundary bbox filter, provenance-aware
            gvi_count = int(db.execute("SELECT COUNT(*) FROM gvi").fetchone()[0] or 0) if "gvi" in tables else 0
            mean_gvi = None
            gvi_verified = _gvi_provenance_allowed(db, tables, gvi_count)
            if gvi_count > 0 and gvi_verified:
                gcols = _table_columns(db, "gvi")
                if "gvi" in gcols:
                    bbox_where = ""
                    bbox_params: list[Any] = []
                    if "boundary" in tables and {"lon", "lat"} <= gcols:
                        bcols = _table_columns(db, "boundary")
                        if {"min_lon", "max_lon", "min_lat", "max_lat"} <= bcols:
                            b_row = db.execute(
                                "SELECT MIN(min_lon), MAX(max_lon), MIN(min_lat), MAX(max_lat) FROM boundary "
                                "WHERE min_lon IS NOT NULL AND max_lon IS NOT NULL AND min_lat IS NOT NULL AND max_lat IS NOT NULL"
                            ).fetchone()
                            if b_row and all(_num(x) for x in b_row):
                                bbox_where = " AND lon BETWEEN ? AND ? AND lat BETWEEN ? AND ?"
                                bbox_params = [float(b_row[0]), float(b_row[1]), float(b_row[2]), float(b_row[3])]
                    row = db.execute(
                        f"SELECT COUNT(gvi), AVG(gvi) FROM gvi "
                        f"WHERE gvi IS NOT NULL AND isfinite(gvi) AND gvi >= 0.0 AND gvi <= 100.0{bbox_where}",
                        bbox_params,
                    ).fetchone()
                    if row and int(row[0] or 0) > 0 and _num(row[1]):
                        mean_gvi = round(float(row[1]), 3)

            # Real SpatialEngineV2 plot + AHP-MPI alignment:
            # Prefer `plots` (fallback `fused_plots`); read MPI from table columns or `stage_bus` `05/mpi_ranking`!
            plot_table: str | None = None
            plot_count = 0
            if "plots" in tables:
                p_cnt = int(db.execute("SELECT COUNT(*) FROM plots").fetchone()[0] or 0)
                if p_cnt > 0 or "fused_plots" not in tables:
                    plot_table, plot_count = "plots", p_cnt
            if plot_table is None and "fused_plots" in tables:
                plot_table = "fused_plots"
                plot_count = int(db.execute("SELECT COUNT(*) FROM fused_plots").fetchone()[0] or 0)

            valid_plot_ids: set[str] | None = None
            if plot_table is not None:
                tcols = _table_columns(db, plot_table)
                if "plot_id" in tcols:
                    valid_plot_ids = {
                        str(r[0]) for r in db.execute(f"SELECT plot_id FROM {plot_table} WHERE plot_id IS NOT NULL").fetchall()
                    }

            mpi_by_pid: dict[str, float] = {}
            for candidate_tbl in ("plots", "fused_plots"):
                if candidate_tbl not in tables:
                    continue
                ccols = _table_columns(db, candidate_tbl)
                if "mpi_score" in ccols:
                    if "plot_id" in ccols:
                        for pid_v, sc_v in db.execute(
                            f"SELECT plot_id, mpi_score FROM {candidate_tbl} "
                            f"WHERE mpi_score IS NOT NULL AND isfinite(mpi_score) AND mpi_score >= 0.0 AND mpi_score <= 100.0"
                        ).fetchall():
                            pk = str(pid_v)
                            if valid_plot_ids is None or pk in valid_plot_ids:
                                mpi_by_pid.setdefault(pk, round(float(sc_v), 3))
                    else:
                        for idx, (sc_v,) in enumerate(
                            db.execute(
                                f"SELECT mpi_score FROM {candidate_tbl} "
                                f"WHERE mpi_score IS NOT NULL AND isfinite(mpi_score) AND mpi_score >= 0.0 AND mpi_score <= 100.0"
                            ).fetchall()
                        ):
                            mpi_by_pid.setdefault(f"row_{idx}", round(float(sc_v), 3))

            bus_mpi = _load_stage_bus_mpi_scores(db, tables)
            for pk, sc_v in bus_mpi.items():
                if valid_plot_ids is None or pk in valid_plot_ids:
                    mpi_by_pid.setdefault(pk, sc_v)

            mpi_measured = len(mpi_by_pid)
            mean_mpi = round(sum(mpi_by_pid.values()) / mpi_measured, 3) if mpi_measured > 0 else None

            has_any = (road_count + gvi_count + plot_count) > 0
            return {
                "project_id": self.authorized_project_id,
                "status": "ok" if has_any else "insufficient_data",
                "workspace_source": source,
                "road_syntax_count": road_count,
                "gvi_sample_count": gvi_count,
                "mean_gvi_pct": mean_gvi,
                "plot_count": plot_count,
                "mpi_measured_count": mpi_measured,
                "mean_mpi_score": mean_mpi,
                "notice": "缺测指标保持 null，绝不补 0。",
            }

    def _tool_get_adopted_proposals(self, args: dict[str, Any]) -> dict[str, Any]:
        self._verify_scope(args)
        limit = int(args.get("limit", 20))
        with self._file_ro("harness-proposals.duckdb", use_proposals_lock=True) as db:
            if db is None:
                return {"project_id": self.authorized_project_id, "tree_nodes": [], "massing_studies": [], "negotiation_rounds": []}
            tables = _main_tables(db)
            nodes = []
            if "proposal_tree_nodes" in tables:
                for r in db.execute(
                    """
                    SELECT node_id, skill_id, title, origin, status, metrics_json, created_at
                    FROM proposal_tree_nodes WHERE project_id = ? ORDER BY created_at DESC LIMIT ?
                    """,
                    [self.authorized_project_id, limit],
                ).fetchall():
                    nodes.append({
                        "node_id": r[0], "skill_id": r[1], "title": r[2], "origin": r[3],
                        "status": r[4], "stale": r[4] == "stale_needs_recompute",
                        "metrics": _safe_json_loads(r[5], {}), "created_at": r[6],
                    })
            massing = []
            if "massing_studies" in tables:
                for r in db.execute(
                    "SELECT study_id, parcel_ref, parcel_name, origin, comparison_json, created_at FROM massing_studies WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                    [self.authorized_project_id, limit],
                ).fetchall():
                    comp = _safe_json_loads(r[4], {})
                    massing.append({
                        "study_id": r[0],
                        "parcel_ref": r[1],
                        "parcel_name": r[2],
                        "origin": r[3],
                        "selected_variant": comp.get("selected_variant", "A") if isinstance(comp, dict) else "A",
                        "created_at": r[5],
                    })
            neg_rounds = []
            if "negotiation_rounds" in tables:
                for r in db.execute(
                    "SELECT round_id, round_no, title, origin, created_at FROM negotiation_rounds WHERE project_id = ? ORDER BY round_no DESC LIMIT ?",
                    [self.authorized_project_id, limit],
                ).fetchall():
                    neg_rounds.append({"round_id": r[0], "round_no": int(r[1]), "title": r[2], "origin": r[3], "created_at": r[4]})
            return {
                "project_id": self.authorized_project_id,
                "tree_nodes": nodes,
                "massing_studies": massing,
                "negotiation_rounds": neg_rounds,
            }

    def _tool_search_materials(self, args: dict[str, Any]) -> dict[str, Any]:
        self._verify_scope(args)
        q = str(args.get("query") or "").strip()[:64]
        if not q:
            raise MCPValidationError("QUERY_REQUIRED")
        include_excerpts = bool(args.get("include_excerpts", False))
        with self._file_ro("project-materials.duckdb") as db:
            if db is None:
                return {
                    "project_id": self.authorized_project_id,
                    "query": q,
                    "hit_count": 0,
                    "include_excerpts": include_excerpts,
                    "disconnected_redacted_count": 0,
                    "hits": [],
                }
            tables = _main_tables(db)
            if "materials" not in tables:
                return {
                    "project_id": self.authorized_project_id,
                    "query": q,
                    "hit_count": 0,
                    "include_excerpts": include_excerpts,
                    "disconnected_redacted_count": 0,
                    "hits": [],
                }
            hits: list[dict[str, Any]] = []
            # Read ONLY owner/id/metadata/blocks — NEVER select original BLOB!
            rows = db.execute(
                "SELECT id, metadata, blocks FROM materials WHERE owner = ? LIMIT 50",
                [self.authorized_project_id],
            ).fetchall()
            for mid, meta_raw, blocks_raw in rows:
                meta = _safe_json_loads(meta_raw, {})
                blocks = _safe_json_loads(blocks_raw, [])
                if not isinstance(meta, dict) or not isinstance(blocks, list):
                    continue
                ai_status = str(meta.get("ai_status") or "disconnected")
                for blk in blocks:
                    if not isinstance(blk, dict):
                        continue
                    txt = str(blk.get("text") or "")
                    pos = txt.find(q)
                    if pos >= 0:
                        if ai_status == "disconnected":
                            # Strict ai_status="disconnected" boundary: NEVER leak private text excerpts to MCP!
                            excerpt_val = None
                            redacted = True
                            reason = "AI_STATUS_DISCONNECTED"
                        elif include_excerpts:
                            lo = max(0, pos - 40)
                            hi = min(len(txt), pos + len(q) + 80)
                            excerpt_val = txt[lo:hi]
                            redacted = False
                            reason = None
                        else:
                            excerpt_val = None
                            redacted = True
                            reason = "EXCERPTS_OPT_IN_REQUIRED"

                        hit_item: dict[str, Any] = {
                            "material_id": str(mid),
                            "material_name": str(meta.get("name") or "")[:80],
                            "ai_status": ai_status,
                            "block_number": int(blk.get("number") or 1),
                            "offset": pos,
                            "excerpt_redacted": redacted,
                            "excerpt": excerpt_val,
                        }
                        if reason is not None:
                            hit_item["redaction_reason"] = reason
                        hits.append(hit_item)
                        if len(hits) >= 10:
                            break
                if len(hits) >= 10:
                    break
        return {
            "project_id": self.authorized_project_id,
            "query": q,
            "hit_count": len(hits),
            "include_excerpts": include_excerpts,
            "disconnected_redacted_count": sum(1 for h in hits if h.get("ai_status") == "disconnected"),
            "hits": hits,
        }

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any]:
        """Handle a single JSON-RPC 2.0 MCP request strictly fail-closed."""
        req_id = req.get("id") if isinstance(req, dict) else None
        if not isinstance(req, dict) or req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "INVALID_REQUEST"}}

        method = req["method"]
        raw_params = req.get("params")
        if raw_params is None:
            params: dict[str, Any] = {}
        elif isinstance(raw_params, dict):
            params = raw_params
        else:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "INVALID_PARAMS"}}

        if method == "initialize":
            self._log(method, None, True)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": MCP_SERVER_NAME, "version": MCP_SERVER_VERSION},
                    "readOnly": True,
                },
            }

        if method == "tools/list":
            self._log(method, None, True)
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_READONLY_TOOLS}}

        if method == "tools/call":
            tool_name = params.get("name")
            if not isinstance(tool_name, str) or not tool_name:
                self._log(method, "", False, "INVALID_TOOL_NAME")
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "INVALID_TOOL_NAME"}}
            if tool_name not in _ALLOWED_TOOL_NAMES:
                safe_name = "".join(ch for ch in tool_name[:48] if ch.isalnum() or ch in ("_", "-", "."))
                self._log(method, safe_name, False, "PERMISSION_DENIED_READONLY_MCP")
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32601,
                        "message": f"PERMISSION_DENIED_READONLY_MCP: tool '{safe_name}' is not allowed on read-only Harness MCP server.",
                    },
                }
            dispatch = {
                "get_authorized_project_meta": self._tool_get_meta,
                "get_diagnosis_summary": self._tool_get_diagnosis_summary,
                "get_adopted_proposals": self._tool_get_adopted_proposals,
                "search_project_materials_summary": self._tool_search_materials,
            }
            try:
                tool_args = _validate_tool_args(tool_name, params.get("arguments"))
                data = dispatch[tool_name](tool_args)
                self._log(method, tool_name, True)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                        "structuredContent": data,
                        "isError": False,
                    },
                }
            except PermissionError as exc:
                code = str(exc) if str(exc) in _SAFE_PERMISSION_CODES else "PERMISSION_DENIED"
                self._log(method, tool_name, False, code)
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32003, "message": code}}
            except MCPValidationError as exc:
                self._log(method, tool_name, False, exc.code)
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": exc.code}}
            except Exception as exc:
                # Never leak raw exception messages, file paths, or DB schemas to external MCP clients!
                self._log(method, tool_name, False, type(exc).__name__)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32603, "message": "INTERNAL_READONLY_STORAGE_ERROR"},
                }

        self._log(method, None, False, "METHOD_NOT_ALLOWED")
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "METHOD_NOT_ALLOWED"}}

    def run_stdio_loop(self, stdin=None, stdout=None) -> None:
        """Line-delimited JSON-RPC 2.0 stdio transport loop for local MCP clients."""
        inp = stdin or sys.stdin
        out = stdout or sys.stdout
        for raw_line in inp:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except Exception:
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "PARSE_ERROR"}}
            else:
                resp = self.handle_request(req)
            try:
                out.write(json.dumps(resp, ensure_ascii=False) + "\n")
            except UnicodeEncodeError:
                out.write(json.dumps(resp, ensure_ascii=True) + "\n")
            out.flush()
