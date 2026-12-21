"""Standalone local stdio entrypoint for UltimateDESIGN Read-Only Narrow MCP Server.

Usage:
  python scripts/harness_mcp_readonly.py --project-dir <path_to_project> --project-id <project_id>

Automatically falls back to a disposable temp-dir read-only snapshot copy (or unlocked
cache_geoparquet read-only projection / graceful locked response on Windows exclusive file locks)
so `workspace.duckdb` is NEVER mutated and active Desktop sessions never crash the MCP server.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop.backend.harness_s5.readonly_mcp import ReadOnlyHarnessMCPServer


def main() -> None:
    parser = argparse.ArgumentParser(description="UltimateDESIGN Harness Read-Only MCP Server (stdio)")
    parser.add_argument("--project-dir", required=True, help="Authorized local project folder")
    parser.add_argument("--project-id", required=True, help="Authorized project ID")
    parser.add_argument(
        "--snapshot-copy",
        action="store_true",
        help="Prefer disposable temp-dir snapshot copy instead of direct read_only open",
    )
    args = parser.parse_args()
    srv = ReadOnlyHarnessMCPServer(
        args.project_dir,
        args.project_id,
        prefer_snapshot_copy=bool(args.snapshot_copy),
    )
    srv.run_stdio_loop()


if __name__ == "__main__":
    main()
