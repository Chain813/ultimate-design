"""Isolated DuckDB + project-folder persistence for the Harness Process Figure Gallery.

Stores figure metadata inside `<project_dir>/harness-proposals.duckdb` using the shared
`_DB_LOCK` and `_DB_CONFIG` from `harness_sp1.store`, and stores binary PNG/SVG files under
`<project_dir>/harness_figures/`. Strictly read-only with respect to `workspace.duckdb`.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

import duckdb

from desktop.backend.harness_sp1.store import StoreError, _DB_CONFIG, _DB_LOCK, _DB_NAME

FIGURES_DIR_NAME = "harness_figures"
MAX_FIGURES_PER_PROJECT = 200
_FIG_ID_RE = re.compile(r"^fig_[a-z0-9]{12}$")


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _safe_json(obj: Any) -> str:
    try:
        return json.dumps(obj, ensure_ascii=False, default=str)
    except Exception:
        return "{}"


def _parse_json(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _validate_figure_id(figure_id: str) -> str:
    fid = str(figure_id or "").strip()
    if not _FIG_ID_RE.match(fid):
        raise StoreError("INVALID_FIGURE_ID", status_code=400)
    return fid


class FigureGalleryStore:
    """Manages per-project process figures inside `harness-proposals.duckdb`."""

    def __init__(self, project_dir: Path | str, project_id: str) -> None:
        self.project_dir = Path(project_dir).resolve()
        self.project_id = str(project_id).strip()
        if not self.project_id:
            raise StoreError("PROJECT_ID_REQUIRED", status_code=400)
        self.db_path = self.project_dir / _DB_NAME
        self.figures_dir = self.project_dir / FIGURES_DIR_NAME

    def _connect(self) -> duckdb.DuckDBPyConnection:
        self.project_dir.mkdir(parents=True, exist_ok=True)
        conn = duckdb.connect(str(self.db_path), config=_DB_CONFIG)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS harness_figures (
                figure_id VARCHAR PRIMARY KEY,
                project_id VARCHAR NOT NULL,
                seq_no INTEGER NOT NULL,
                source_tool VARCHAR NOT NULL,
                category VARCHAR NOT NULL,
                title VARCHAR NOT NULL,
                subtitle VARCHAR NOT NULL,
                receipt_id VARCHAR,
                png_filename VARCHAR NOT NULL,
                svg_filename VARCHAR,
                width_px INTEGER NOT NULL,
                height_px INTEGER NOT NULL,
                png_bytes INTEGER NOT NULL,
                svg_bytes INTEGER NOT NULL,
                crs VARCHAR,
                metrics_json VARCHAR NOT NULL,
                created_at VARCHAR NOT NULL
            )
            """
        )
        return conn

    def _row_to_dict(self, row: tuple[Any, ...]) -> dict[str, Any]:
        (
            figure_id,
            project_id,
            seq_no,
            source_tool,
            category,
            title,
            subtitle,
            receipt_id,
            png_filename,
            svg_filename,
            width_px,
            height_px,
            png_bytes,
            svg_bytes,
            crs,
            metrics_json,
            created_at,
        ) = row
        has_svg = bool(svg_filename and int(svg_bytes or 0) > 0)
        return {
            "figure_id": str(figure_id),
            "project_id": str(project_id),
            "seq_no": int(seq_no),
            "source_tool": str(source_tool),
            "category": str(category),
            "title": str(title),
            "subtitle": str(subtitle or ""),
            "receipt_id": str(receipt_id) if receipt_id else None,
            "width_px": int(width_px or 0),
            "height_px": int(height_px or 0),
            "png_bytes": int(png_bytes or 0),
            "svg_bytes": int(svg_bytes or 0),
            "has_svg": has_svg,
            "crs": str(crs) if crs else None,
            "metrics": _parse_json(metrics_json),
            "created_at": str(created_at),
            "png_url": f"/api/v1/harness-figures/{figure_id}/image?project_id={project_id}&fmt=png",
            "svg_url": (
                f"/api/v1/harness-figures/{figure_id}/image?project_id={project_id}&fmt=svg"
                if has_svg
                else None
            ),
            "_png_filename": str(png_filename),
            "_svg_filename": str(svg_filename) if svg_filename else None,
        }

    @staticmethod
    def _public_record(rec: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in rec.items() if not k.startswith("_")}

    def register_figure(
        self,
        *,
        source_tool: str,
        category: str,
        title: str,
        subtitle: str = "",
        receipt_id: str | None = None,
        png_bytes: bytes,
        svg_bytes: bytes | None = None,
        width_px: int,
        height_px: int,
        crs: str | None = None,
        metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not png_bytes or len(png_bytes) < 24:
            raise StoreError("EMPTY_FIGURE_PNG", status_code=400)
        figure_id = f"fig_{uuid4().hex[:12]}"
        png_filename = f"{figure_id}.png"
        svg_filename = f"{figure_id}.svg" if (svg_bytes and len(svg_bytes) > 20) else None
        created_at = _now_iso()

        self.figures_dir.mkdir(parents=True, exist_ok=True)
        png_path = (self.figures_dir / png_filename).resolve()
        if not png_path.is_relative_to(self.figures_dir.resolve()):
            raise StoreError("UNSAFE_FIGURE_PATH", status_code=400)
        png_path.write_bytes(png_bytes)

        svg_len = 0
        if svg_filename and svg_bytes is not None:
            svg_path = (self.figures_dir / svg_filename).resolve()
            if not svg_path.is_relative_to(self.figures_dir.resolve()):
                raise StoreError("UNSAFE_FIGURE_PATH", status_code=400)
            svg_path.write_bytes(svg_bytes)
            svg_len = len(svg_bytes)

        evicted_files: list[str] = []
        with _DB_LOCK:
            with closing(self._connect()) as conn:
                row_max = conn.execute(
                    "SELECT COALESCE(MAX(seq_no), 0) FROM harness_figures WHERE project_id = ?",
                    [self.project_id],
                ).fetchone()
                next_seq = int(row_max[0] or 0) + 1
                conn.execute(
                    """
                    INSERT INTO harness_figures (
                        figure_id, project_id, seq_no, source_tool, category, title, subtitle,
                        receipt_id, png_filename, svg_filename, width_px, height_px,
                        png_bytes, svg_bytes, crs, metrics_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        figure_id,
                        self.project_id,
                        next_seq,
                        str(source_tool).strip()[:80],
                        str(category).strip()[:32],
                        str(title).strip()[:120],
                        str(subtitle or "").strip()[:240],
                        str(receipt_id).strip()[:120] if receipt_id else None,
                        png_filename,
                        svg_filename,
                        int(width_px),
                        int(height_px),
                        len(png_bytes),
                        svg_len,
                        str(crs).strip()[:48] if crs else None,
                        _safe_json(metrics or {}),
                        created_at,
                    ],
                )
                # Keep bounded figure count per project (evict oldest beyond cap)
                rows_all = conn.execute(
                    """
                    SELECT figure_id, png_filename, svg_filename
                    FROM harness_figures
                    WHERE project_id = ?
                    ORDER BY seq_no DESC
                    """,
                    [self.project_id],
                ).fetchall()
                if len(rows_all) > MAX_FIGURES_PER_PROJECT:
                    for old_id, old_png, old_svg in rows_all[MAX_FIGURES_PER_PROJECT:]:
                        conn.execute(
                            "DELETE FROM harness_figures WHERE figure_id = ? AND project_id = ?",
                            [old_id, self.project_id],
                        )
                        if old_png:
                            evicted_files.append(str(old_png))
                        if old_svg:
                            evicted_files.append(str(old_svg))

                inserted = conn.execute(
                    """
                    SELECT figure_id, project_id, seq_no, source_tool, category, title, subtitle,
                           receipt_id, png_filename, svg_filename, width_px, height_px,
                           png_bytes, svg_bytes, crs, metrics_json, created_at
                    FROM harness_figures
                    WHERE figure_id = ? AND project_id = ?
                    """,
                    [figure_id, self.project_id],
                ).fetchone()

        for fname in evicted_files:
            try:
                p = (self.figures_dir / fname).resolve()
                if p.is_relative_to(self.figures_dir.resolve()) and p.is_file():
                    p.unlink()
            except OSError:
                pass

        assert inserted is not None
        return self._public_record(self._row_to_dict(inserted))

    def list_figures(self, *, limit: int = 200, ascending: bool = False) -> list[dict[str, Any]]:
        order = "ASC" if ascending else "DESC"
        lim = max(1, min(int(limit), MAX_FIGURES_PER_PROJECT))
        with _DB_LOCK:
            if not self.db_path.is_file():
                return []
            with closing(self._connect()) as conn:
                rows = conn.execute(
                    f"""
                    SELECT figure_id, project_id, seq_no, source_tool, category, title, subtitle,
                           receipt_id, png_filename, svg_filename, width_px, height_px,
                           png_bytes, svg_bytes, crs, metrics_json, created_at
                    FROM harness_figures
                    WHERE project_id = ?
                    ORDER BY seq_no {order}
                    LIMIT ?
                    """,
                    [self.project_id, lim],
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            rec = self._row_to_dict(r)
            p = self.figures_dir / rec["_png_filename"]
            if p.is_file():
                out.append(self._public_record(rec))
        return out

    def get_figure_internal(self, figure_id: str) -> dict[str, Any] | None:
        fid = _validate_figure_id(figure_id)
        with _DB_LOCK:
            if not self.db_path.is_file():
                return None
            with closing(self._connect()) as conn:
                row = conn.execute(
                    """
                    SELECT figure_id, project_id, seq_no, source_tool, category, title, subtitle,
                           receipt_id, png_filename, svg_filename, width_px, height_px,
                           png_bytes, svg_bytes, crs, metrics_json, created_at
                    FROM harness_figures
                    WHERE figure_id = ? AND project_id = ?
                    """,
                    [fid, self.project_id],
                ).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def resolve_figure_file(self, figure_id: str, fmt: str = "png") -> tuple[Path, dict[str, Any]]:
        fmt_clean = str(fmt or "png").strip().lower()
        if fmt_clean not in ("png", "svg"):
            raise StoreError("UNSUPPORTED_FIGURE_FORMAT", status_code=400)
        rec = self.get_figure_internal(figure_id)
        if rec is None:
            raise StoreError("FIGURE_NOT_FOUND", status_code=404)
        fname = rec["_png_filename"] if fmt_clean == "png" else rec["_svg_filename"]
        if not fname:
            raise StoreError("FIGURE_FORMAT_UNAVAILABLE", status_code=404)
        base = self.figures_dir.resolve()
        target = (base / fname).resolve()
        if not target.is_relative_to(base) or not target.is_file():
            raise StoreError("FIGURE_FILE_MISSING", status_code=404)
        return target, self._public_record(rec)

    def delete_figure(self, figure_id: str) -> bool:
        rec = self.get_figure_internal(figure_id)
        if rec is None:
            return False
        fid = rec["figure_id"]
        with _DB_LOCK:
            with closing(self._connect()) as conn:
                conn.execute(
                    "DELETE FROM harness_figures WHERE figure_id = ? AND project_id = ?",
                    [fid, self.project_id],
                )
        base = self.figures_dir.resolve()
        for fname in (rec.get("_png_filename"), rec.get("_svg_filename")):
            if not fname:
                continue
            try:
                p = (base / str(fname)).resolve()
                if p.is_relative_to(base) and p.is_file():
                    p.unlink()
            except OSError:
                pass
        return True
