"""Lightweight Read-Only Narrow MCP Server (JSON-RPC 2.0 over stdio or loopback HTTP).

Strict Security Model:
- Exposes ONLY 4 read-only tools:
    1. get_authorized_project_meta
    2. get_diagnosis_summary
    3. get_adopted_proposals
    4. search_project_materials_summary
- Opens DuckDB connections strictly with `read_only=True` and `enable_external_access=false`.
- Any write / delete / SQL / shell / desktop tool call is IMMEDIATELY denied with JSON-RPC error
  -32601 (`PERMISSION_DENIED_READONLY_MCP`).
- Any cross-project `project_id` request is IMMEDIATELY denied with -32003 (`UNAUTHORIZED_PROJECT_SCOPE`).
- Never exposes API keys, `.env`, original material BLOBs, or files outside the authorized project directory.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any

import duckdb

from desktop.backend.harness_sp1.store import _check_ref

MCP_PROTOCOL_VERSION = "2024-11-05"
MCP_SERVER_NAME = "ultimatedesign-harness-readonly-mcp"
MCP_SERVER_VERSION = "2.2.0"
_RO_DB_CONFIG = {"enable_external_access": "false", "threads": "1"}

MCP_READONLY_TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_authorized_project_meta",
        "description": "Read-only: query authorized project ID, boundary status, table inventory, and read-only policy.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
            "additionalProperties": False,
        },
    },
    {
        "name": "get_diagnosis_summary",
        "description": "Read-only: fetch quantitative site diagnosis summary (road syntax, GVI coverage, AHP-MPI counts; missing stays null).",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
            "additionalProperties": False,
        },
    },
    {
        "name": "get_adopted_proposals",
        "description": "Read-only: read saved proposal tree nodes, massing studies, and negotiation matrices from harness-proposals.duckdb.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50}},
            "additionalProperties": False,
        },
    },
    {
        "name": "search_project_materials_summary",
        "description": "Read-only: search parsed local project-materials.duckdb returning paragraph numbers and excerpt snippets only (no raw BLOBs).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "query": {"type": "string", "minLength": 1, "maxLength": 64},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
]
_ALLOWED_TOOL_NAMES = frozenset(t["name"] for t in MCP_READONLY_TOOLS)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class ReadOnlyHarnessMCPServer:
    """Project-scoped, strictly read-only JSON-RPC 2.0 MCP server with fail-closed access control."""

    def __init__(self, project_dir: Path | str, authorized_project_id: str):
        self.project_dir = Path(project_dir).resolve()
        self.authorized_project_id = _check_ref(authorized_project_id, "INVALID_PROJECT_ID")
        self.audit_log: list[dict[str, Any]] = []

    def _log(self, method: str, tool: str | None, allowed: bool, detail: str = "") -> None:
        self.audit_log.append({
            "timestamp": _now_iso(),
            "method": method,
            "tool": tool,
            "allowed": allowed,
            "detail": detail,
        })
        if len(self.audit_log) > 200:
            self.audit_log = self.audit_log[-200:]

    def _verify_scope(self, args: dict[str, Any]) -> None:
        req_pid = args.get("project_id")
        if req_pid is not None and str(req_pid) != self.authorized_project_id:
            raise PermissionError("UNAUTHORIZED_PROJECT_SCOPE")

    def _open_ro(self, filename: str) -> duckdb.DuckDBPyConnection | None:
        target = (self.project_dir / filename).resolve()
        if target.parent != self.project_dir or not target.is_file():
            return None
        return duckdb.connect(str(target), read_only=True, config=_RO_DB_CONFIG)

    def _tool_get_meta(self, args: dict[str, Any]) -> dict[str, Any]:
        self._verify_scope(args)
        ws_tables: list[str] = []
        boundary_count = 0
        db = self._open_ro("workspace.duckdb")
        if db is not None:
            with closing(db):
                ws_tables = sorted(
                    str(r[0]) for r in db.execute(
                        "SELECT table_name FROM information_schema.tables WHERE table_schema='main'"
                    ).fetchall()
                )
                if "boundary" in ws_tables:
                    boundary_count = int(db.execute("SELECT COUNT(*) FROM boundary").fetchone()[0] or 0)
        return {
            "project_id": self.authorized_project_id,
            "read_only": True,
            "workspace_present": db is not None,
            "workspace_tables": ws_tables,
            "boundary_feature_count": boundary_count,
            "proposals_db_present": (self.project_dir / "harness-proposals.duckdb").is_file(),
            "materials_db_present": (self.project_dir / "project-materials.duckdb").is_file(),
            "policy": "STRICT_READ_ONLY_NARROW_MCP",
        }

    def _tool_get_diagnosis_summary(self, args: dict[str, Any]) -> dict[str, Any]:
        self._verify_scope(args)
        db = self._open_ro("workspace.duckdb")
        if db is None:
            return {"project_id": self.authorized_project_id, "status": "insufficient_data", "reason_code": "NO_WORKSPACE_DB"}
        with closing(db):
            tables = {
                str(r[0]) for r in db.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema='main'"
                ).fetchall()
            }
            road_count = int(db.execute("SELECT COUNT(*) FROM road_syntax_v2").fetchone()[0] or 0) if "road_syntax_v2" in tables else 0
            gvi_count = int(db.execute("SELECT COUNT(*) FROM gvi").fetchone()[0] or 0) if "gvi" in tables else 0
            mean_gvi = None
            if gvi_count > 0:
                cols = {str(r[0]) for r in db.execute("SELECT column_name FROM information_schema.columns WHERE table_name='gvi'").fetchall()}
                if "gvi" in cols:
                    row = db.execute("SELECT AVG(gvi) FROM gvi WHERE gvi IS NOT NULL").fetchone()
                    mean_gvi = round(float(row[0]), 3) if (row and row[0] is not None) else None
            plot_count = int(db.execute("SELECT COUNT(*) FROM fused_plots").fetchone()[0] or 0) if "fused_plots" in tables else 0
            mpi_measured = 0
            mean_mpi = None
            if plot_count > 0:
                pcols = {str(r[0]) for r in db.execute("SELECT column_name FROM information_schema.columns WHERE table_name='fused_plots'").fetchall()}
                if "mpi_score" in pcols:
                    row = db.execute("SELECT COUNT(mpi_score), AVG(mpi_score) FROM fused_plots WHERE mpi_score IS NOT NULL").fetchone()
                    mpi_measured = int(row[0] or 0)
                    mean_mpi = round(float(row[1]), 3) if (row and row[1] is not None) else None

            has_any = (road_count + gvi_count + plot_count) > 0
            return {
                "project_id": self.authorized_project_id,
                "status": "ok" if has_any else "insufficient_data",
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
        limit = max(1, min(50, int(args.get("limit") or 20)))
        db = self._open_ro("harness-proposals.duckdb")
        if db is None:
            return {"project_id": self.authorized_project_id, "tree_nodes": [], "massing_studies": [], "negotiation_rounds": []}
        with closing(db):
            tables = {
                str(r[0]) for r in db.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema='main'"
                ).fetchall()
            }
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
                        "metrics": json.loads(r[5]), "created_at": r[6],
                    })
            massing = []
            if "massing_studies" in tables:
                for r in db.execute(
                    "SELECT study_id, parcel_ref, parcel_name, origin, created_at FROM massing_studies WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                    [self.authorized_project_id, limit],
                ).fetchall():
                    massing.append({"study_id": r[0], "parcel_ref": r[1], "parcel_name": r[2], "origin": r[3], "created_at": r[4]})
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
            raise ValueError("QUERY_REQUIRED")
        db = self._open_ro("project-materials.duckdb")
        if db is None:
            return {"project_id": self.authorized_project_id, "query": q, "hits": []}
        hits: list[dict[str, Any]] = []
        with closing(db):
            # Read ONLY owner/id/metadata/blocks — NEVER select original BLOB!
            rows = db.execute(
                "SELECT id, metadata, blocks FROM materials WHERE owner = ? LIMIT 50",
                [self.authorized_project_id],
            ).fetchall()
            for mid, meta_raw, blocks_raw in rows:
                meta = json.loads(meta_raw)
                blocks = json.loads(blocks_raw)
                for blk in blocks:
                    txt = str(blk.get("text") or "")
                    pos = txt.find(q)
                    if pos >= 0:
                        lo = max(0, pos - 40)
                        hi = min(len(txt), pos + len(q) + 80)
                        hits.append({
                            "material_id": mid,
                            "material_name": str(meta.get("name") or "")[:80],
                            "block_number": int(blk.get("number") or 1),
                            "offset": pos,
                            "excerpt": txt[lo:hi],
                        })
                        if len(hits) >= 10:
                            return {"project_id": self.authorized_project_id, "query": q, "hits": hits}
        return {"project_id": self.authorized_project_id, "query": q, "hits": hits}

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any]:
        """Handle a single JSON-RPC 2.0 MCP request strictly fail-closed."""
        req_id = req.get("id")
        if not isinstance(req, dict) or req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "INVALID_REQUEST"}}

        method = req["method"]
        params = req.get("params") if isinstance(req.get("params"), dict) else {}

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
            tool_name = str(params.get("name") or "")
            tool_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            if tool_name not in _ALLOWED_TOOL_NAMES:
                self._log(method, tool_name, False, "PERMISSION_DENIED_READONLY_MCP")
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32601,
                        "message": f"PERMISSION_DENIED_READONLY_MCP: tool '{tool_name}' is not allowed on read-only Harness MCP server.",
                    },
                }
            dispatch = {
                "get_authorized_project_meta": self._tool_get_meta,
                "get_diagnosis_summary": self._tool_get_diagnosis_summary,
                "get_adopted_proposals": self._tool_get_adopted_proposals,
                "search_project_materials_summary": self._tool_search_materials,
            }
            try:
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
                self._log(method, tool_name, False, str(exc))
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32003, "message": str(exc)}}
            except Exception as exc:
                self._log(method, tool_name, False, str(exc))
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}

        self._log(method, None, False, "METHOD_NOT_ALLOWED")
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"METHOD_NOT_ALLOWED: {method}"}}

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
            out.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out.flush()
