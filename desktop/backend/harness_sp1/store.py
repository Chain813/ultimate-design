"""Isolated DuckDB persistence for SP1 working anchors, light-edit undo/redo, proposal tree and spatial_op logs.

All tables live exclusively inside <project_dir>/harness-proposals.duckdb alongside
harness_saved. This module NEVER opens or mutates workspace.duckdb.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from threading import RLock
from typing import Any
from uuid import uuid4

import duckdb
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, shape
from shapely.ops import nearest_points

from desktop.backend.harness_r0.spatial import _GEOM_ERRORS, _geometry, _num, _plane
from desktop.backend.project_layer_settings import _checked_file

_DB_NAME = "harness-proposals.duckdb"
_DB_LOCK = RLock()
_DB_CONFIG = {"enable_external_access": "false", "threads": "1"}

ANCHOR_GEOM_TYPES: dict[str, tuple[str, ...]] = {
    "gate": ("Point",),
    "survey_point": ("Point",),
    "work_point": ("Point",),
    "work_line": ("LineString",),
    "courtyard": ("Polygon", "MultiPolygon"),
    "corridor": ("Polygon", "MultiPolygon"),
    "locked": ("Polygon", "MultiPolygon"),
    "work_polygon": ("Polygon", "MultiPolygon"),
}
ALLOWED_ORIGINS = frozenset({"human", "ai", "ai_edited"})
ALLOWED_SKILLS = frozenset({
    "renewal_variants",
    "street_diagnosis",
    "neighborhood_15min",
    "massing_study",
    "negotiation",
})
_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_MAX_ANCHORS = 500
_MAX_TREE_NODES = 500


class StoreError(ValueError):
    def __init__(self, code: str, status_code: int = 422):
        self.code = code
        self.status_code = status_code
        super().__init__(code)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _encode(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, OverflowError) as exc:
        raise StoreError("NON_JSON_PAYLOAD") from exc


def _digest(value: Any) -> str:
    return sha256(_encode(value).encode("utf-8")).hexdigest()


def _check_ref(value: Any, code: str = "INVALID_REFERENCE") -> str:
    if not isinstance(value, str) or not _REF_RE.fullmatch(value):
        raise StoreError(code)
    return value


def parse_store_limit(
    limit: Any,
    *,
    default: int | None = 100,
    min_limit: int = 1,
    max_limit: int = 200,
) -> int:
    """Strictly validate list/query `limit` in `[min_limit, max_limit]`.

    Rejects `bool`, non-int/non-finite floats & Decimals, strings with `len(s) > 18` BEFORE
    `int(s)` (blocking 4300-digit `int()` DoS), non-ASCII digits (`'²'`, `'١٢'`, `'１０'`),
    and out-of-range values with `StoreError("INVALID_LIMIT", status_code=400)`.
    """
    if limit is None:
        if default is None:
            raise StoreError("INVALID_LIMIT", status_code=400)
        iv = int(default)
    elif isinstance(limit, bool):
        raise StoreError("INVALID_LIMIT", status_code=400)
    elif isinstance(limit, int):
        iv = limit
    elif isinstance(limit, (float, Decimal)):
        try:
            fv = float(limit)
        except OverflowError as exc:
            raise StoreError("INVALID_LIMIT", status_code=400) from exc
        if not math.isfinite(fv) or not fv.is_integer():
            raise StoreError("INVALID_LIMIT", status_code=400)
        iv = int(fv)
    elif isinstance(limit, str):
        s = limit.strip()
        if not s or len(s) > 18 or not (s.isascii() and s.isdigit()):
            raise StoreError("INVALID_LIMIT", status_code=400)
        iv = int(s)
    else:
        raise StoreError("INVALID_LIMIT", status_code=400)
    if iv < min_limit or iv > max_limit:
        raise StoreError("INVALID_LIMIT", status_code=400)
    return iv


def _table_exists_ro(db: duckdb.DuckDBPyConnection, table_name: str) -> bool:
    row = db.execute(
        """
        SELECT 1 FROM information_schema.tables
        WHERE table_catalog = current_database() AND table_schema = 'main' AND table_name = ?
        LIMIT 1
        """,
        [table_name],
    ).fetchone()
    return row is not None


def _validate_anchor_geometry(kind: str, raw_geom: Any) -> dict[str, Any]:
    if kind not in ANCHOR_GEOM_TYPES:
        raise StoreError("INVALID_ANCHOR_KIND")
    try:
        geom = _geometry(raw_geom, ANCHOR_GEOM_TYPES[kind])
        x0, y0, x1, y1 = geom.bounds
        if not (-180.0 <= x0 <= x1 <= 180.0 and -90.0 <= y0 <= y1 <= 90.0):
            raise StoreError("COORDINATES_OUT_OF_RANGE")
        out = json.loads(_encode(raw_geom.get("geometry", raw_geom) if isinstance(raw_geom, dict) else raw_geom))
        if not isinstance(out, dict) or set(out) != {"type", "coordinates"}:
            raise StoreError("INVALID_GEOMETRY")
        return out
    except StoreError:
        raise
    except _GEOM_ERRORS as exc:
        raise StoreError("INVALID_GEOMETRY") from exc


def _sanitize_properties(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise StoreError("INVALID_PROPERTIES")
    allowed_keys = {
        "verified",
        "access",
        "open_conditions",
        "protection_status",
        "evidence_source",
        "source_ref",
        "notes",
        "mode",
        "category",
        "width_m",
        "area_m2",
        "length_m",
        "origin",
        "op",
    }
    cleaned: dict[str, Any] = {}
    for k, v in raw.items():
        if k not in allowed_keys:
            continue
        if isinstance(v, str) and len(v) > 300:
            raise StoreError("PROPERTY_VALUE_TOO_LONG")
        cleaned[k] = v
    cleaned.setdefault("origin", "human")
    if cleaned["origin"] not in ALLOWED_ORIGINS:
        raise StoreError("INVALID_ORIGIN")
    return cleaned


def _db_path(folder: Path) -> Path:
    path = _checked_file(Path(folder) / _DB_NAME)
    _checked_file(Path(folder) / (_DB_NAME + ".wal"))
    return path


def _init_tables(db: duckdb.DuckDBPyConnection) -> None:
    db.execute("""
        CREATE TABLE IF NOT EXISTS working_anchor_state (
            project_id VARCHAR PRIMARY KEY,
            current_revision BIGINT NOT NULL,
            max_revision BIGINT NOT NULL,
            updated_at VARCHAR NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS working_anchors (
            project_id VARCHAR NOT NULL,
            anchor_id VARCHAR NOT NULL,
            kind VARCHAR NOT NULL,
            label VARCHAR NOT NULL,
            geometry_json VARCHAR NOT NULL,
            properties_json VARCHAR NOT NULL,
            boundary_revision VARCHAR,
            project_version BIGINT,
            updated_at VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, anchor_id)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS working_anchor_snapshots (
            project_id VARCHAR NOT NULL,
            revision BIGINT NOT NULL,
            action_label VARCHAR NOT NULL,
            items_json VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, revision)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS proposal_tree_nodes (
            project_id VARCHAR NOT NULL,
            node_id VARCHAR NOT NULL,
            parent_node_id VARCHAR,
            skill_id VARCHAR NOT NULL,
            run_ref VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            branch_label VARCHAR NOT NULL,
            snapshot_digest VARCHAR NOT NULL,
            boundary_revision VARCHAR,
            project_version BIGINT,
            origin VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            metrics_json VARCHAR NOT NULL,
            payload_json VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, node_id)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS spatial_op_logs (
            project_id VARCHAR NOT NULL,
            op_id VARCHAR NOT NULL,
            op_name VARCHAR NOT NULL,
            params_json VARCHAR NOT NULL,
            analysis_crs VARCHAR,
            operator_rev VARCHAR NOT NULL,
            boundary_revision VARCHAR,
            project_version BIGINT,
            status VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            summary_json VARCHAR NOT NULL,
            saved_anchor_id VARCHAR,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, op_id)
        )
    """)


class WorkingAnchorStore:
    """Versioned working-layer anchor store with optimistic locking and transactional undo/redo."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    def _read_items(self, db: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
        rows = db.execute(
            """
            SELECT anchor_id, kind, label, geometry_json, properties_json,
                   boundary_revision, project_version, updated_at, created_at
            FROM working_anchors
            WHERE project_id = ?
            ORDER BY created_at ASC, anchor_id ASC
            """,
            [self.project_id],
        ).fetchall()
        items = []
        for r in rows:
            items.append({
                "anchor_id": r[0],
                "kind": r[1],
                "label": r[2],
                "geometry": json.loads(r[3]),
                "properties": json.loads(r[4]),
                "boundary_revision": r[5],
                "project_version": r[6],
                "updated_at": r[7],
                "created_at": r[8],
            })
        return items

    def _state(self, db: duckdb.DuckDBPyConnection) -> tuple[int, int]:
        row = db.execute(
            "SELECT current_revision, max_revision FROM working_anchor_state WHERE project_id = ?",
            [self.project_id],
        ).fetchone()
        if row is None:
            now = _now_iso()
            db.execute(
                "INSERT INTO working_anchor_state(project_id, current_revision, max_revision, updated_at) VALUES (?, 0, 0, ?)",
                [self.project_id, now],
            )
            db.execute(
                "INSERT OR IGNORE INTO working_anchor_snapshots(project_id, revision, action_label, items_json, created_at) VALUES (?, 0, 'init', '[]', ?)",
                [self.project_id, now],
            )
            return 0, 0
        return int(row[0]), int(row[1])

    def _envelope(self, items: list[dict[str, Any]], cur: int, mx: int) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "revision": cur,
            "max_revision": mx,
            "can_undo": cur > 0,
            "can_redo": cur < mx,
            "items": items,
        }

    def list(self) -> dict[str, Any]:
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return self._envelope([], 0, 0)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_tables(db)
                cur, mx = self._state(db)
                items = self._read_items(db)
                return self._envelope(items, cur, mx)

    def _commit_mutation(
        self,
        expected_revision: int | None,
        action_label: str,
        mutate_fn,
    ) -> dict[str, Any]:
        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    cur, mx = self._state(db)
                    if expected_revision is not None and int(expected_revision) != cur:
                        raise StoreError("ANCHOR_REVISION_CONFLICT", 409)
                    result_extra = mutate_fn(db)
                    items = self._read_items(db)
                    if len(items) > _MAX_ANCHORS:
                        raise StoreError("ANCHOR_LIMIT_EXCEEDED", 413)
                    new_rev = cur + 1
                    now = _now_iso()
                    db.execute(
                        "DELETE FROM working_anchor_snapshots WHERE project_id = ? AND revision > ?",
                        [self.project_id, cur],
                    )
                    db.execute(
                        "INSERT INTO working_anchor_snapshots(project_id, revision, action_label, items_json, created_at) VALUES (?, ?, ?, ?, ?)",
                        [self.project_id, new_rev, action_label, _encode(items), now],
                    )
                    db.execute(
                        "UPDATE working_anchor_state SET current_revision = ?, max_revision = ?, updated_at = ? WHERE project_id = ?",
                        [new_rev, new_rev, now, self.project_id],
                    )
                    db.execute("COMMIT")
                except Exception:
                    db.execute("ROLLBACK")
                    raise
                env = self._envelope(items, new_rev, new_rev)
                if isinstance(result_extra, dict):
                    env.update(result_extra)
                return env

    def create(
        self,
        *,
        kind: str,
        label: str,
        geometry: dict[str, Any],
        properties: dict[str, Any] | None = None,
        boundary_revision: str | None = None,
        project_version: int | None = None,
        expected_revision: int | None = None,
        anchor_id: str | None = None,
    ) -> dict[str, Any]:
        clean_geom = _validate_anchor_geometry(kind, geometry)
        clean_props = _sanitize_properties(properties)
        clean_label = str(label or "").strip()[:120] or f"{kind}_{uuid4().hex[:6]}"
        aid = _check_ref(anchor_id, "INVALID_ANCHOR_ID") if anchor_id else f"anc_{kind}_{uuid4().hex[:10]}"
        now = _now_iso()

        def mutate(db: duckdb.DuckDBPyConnection):
            exists = db.execute(
                "SELECT 1 FROM working_anchors WHERE project_id = ? AND anchor_id = ?",
                [self.project_id, aid],
            ).fetchone()
            if exists:
                raise StoreError("DUPLICATE_ANCHOR_ID", 409)
            db.execute(
                """
                INSERT INTO working_anchors(
                    project_id, anchor_id, kind, label, geometry_json, properties_json,
                    boundary_revision, project_version, updated_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    self.project_id,
                    aid,
                    kind,
                    clean_label,
                    _encode(clean_geom),
                    _encode(clean_props),
                    boundary_revision,
                    project_version,
                    now,
                    now,
                ],
            )
            return {"anchor_id": aid}

        return self._commit_mutation(expected_revision, f"create:{aid}", mutate)

    def update(
        self,
        anchor_id: str,
        *,
        label: str | None = None,
        geometry: dict[str, Any] | None = None,
        properties: dict[str, Any] | None = None,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        aid = _check_ref(anchor_id, "INVALID_ANCHOR_ID")
        now = _now_iso()

        def mutate(db: duckdb.DuckDBPyConnection):
            row = db.execute(
                "SELECT kind, label, geometry_json, properties_json FROM working_anchors WHERE project_id = ? AND anchor_id = ?",
                [self.project_id, aid],
            ).fetchone()
            if row is None:
                raise StoreError("ANCHOR_NOT_FOUND", 404)
            kind = row[0]
            next_label = str(label).strip()[:120] if label is not None and str(label).strip() else row[1]
            next_geom = _validate_anchor_geometry(kind, geometry) if geometry is not None else json.loads(row[2])
            if properties is not None:
                merged = {**json.loads(row[3]), **_sanitize_properties(properties)}
            else:
                merged = json.loads(row[3])
            db.execute(
                """
                UPDATE working_anchors
                SET label = ?, geometry_json = ?, properties_json = ?, updated_at = ?
                WHERE project_id = ? AND anchor_id = ?
                """,
                [next_label, _encode(next_geom), _encode(merged), now, self.project_id, aid],
            )
            return {"anchor_id": aid}

        return self._commit_mutation(expected_revision, f"update:{aid}", mutate)

    def delete(self, anchor_id: str, *, expected_revision: int | None = None) -> dict[str, Any]:
        aid = _check_ref(anchor_id, "INVALID_ANCHOR_ID")

        def mutate(db: duckdb.DuckDBPyConnection):
            row = db.execute(
                "SELECT 1 FROM working_anchors WHERE project_id = ? AND anchor_id = ?",
                [self.project_id, aid],
            ).fetchone()
            if row is None:
                raise StoreError("ANCHOR_NOT_FOUND", 404)
            db.execute(
                "DELETE FROM working_anchors WHERE project_id = ? AND anchor_id = ?",
                [self.project_id, aid],
            )
            return {"deleted_anchor_id": aid}

        return self._commit_mutation(expected_revision, f"delete:{aid}", mutate)

    def _restore_revision(self, target_rev: int, expected_revision: int | None) -> dict[str, Any]:
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                raise StoreError("NOTHING_TO_RESTORE", 409)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    cur, mx = self._state(db)
                    if expected_revision is not None and int(expected_revision) != cur:
                        raise StoreError("ANCHOR_REVISION_CONFLICT", 409)
                    if not (0 <= target_rev <= mx):
                        raise StoreError("REVISION_OUT_OF_RANGE", 409)
                    snap = db.execute(
                        "SELECT items_json FROM working_anchor_snapshots WHERE project_id = ? AND revision = ?",
                        [self.project_id, target_rev],
                    ).fetchone()
                    if snap is None:
                        raise StoreError("SNAPSHOT_NOT_FOUND", 404)
                    items = json.loads(snap[0])
                    db.execute("DELETE FROM working_anchors WHERE project_id = ?", [self.project_id])
                    for item in items:
                        db.execute(
                            """
                            INSERT INTO working_anchors(
                                project_id, anchor_id, kind, label, geometry_json, properties_json,
                                boundary_revision, project_version, updated_at, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            [
                                self.project_id,
                                item["anchor_id"],
                                item["kind"],
                                item["label"],
                                _encode(item["geometry"]),
                                _encode(item["properties"]),
                                item.get("boundary_revision"),
                                item.get("project_version"),
                                item["updated_at"],
                                item["created_at"],
                            ],
                        )
                    db.execute(
                        "UPDATE working_anchor_state SET current_revision = ?, updated_at = ? WHERE project_id = ?",
                        [target_rev, _now_iso(), self.project_id],
                    )
                    db.execute("COMMIT")
                except Exception:
                    db.execute("ROLLBACK")
                    raise
                return self._envelope(items, target_rev, mx)

    def undo(self, *, expected_revision: int | None = None) -> dict[str, Any]:
        cur = self.list()["revision"]
        if cur <= 0:
            raise StoreError("NOTHING_TO_UNDO", 409)
        return self._restore_revision(cur - 1, expected_revision)

    def redo(self, *, expected_revision: int | None = None) -> dict[str, Any]:
        state = self.list()
        if state["revision"] >= state["max_revision"]:
            raise StoreError("NOTHING_TO_REDO", 409)
        return self._restore_revision(state["revision"] + 1, expected_revision)


def _extract_vertices(geom) -> list[Point]:
    pts: list[Point] = []
    if geom.geom_type == "Point":
        pts.append(geom)
    elif geom.geom_type == "LineString":
        pts.extend(Point(c) for c in geom.coords)
    elif geom.geom_type == "Polygon":
        pts.extend(Point(c) for c in geom.exterior.coords)
        for ring in geom.interiors:
            pts.extend(Point(c) for c in ring.coords)
    elif hasattr(geom, "geoms"):
        for sub in geom.geoms:
            pts.extend(_extract_vertices(sub))
    return pts


def snap_geometry(
    geometry: dict[str, Any],
    target_features: list[dict[str, Any]],
    *,
    tolerance_m: float = 5.0,
    crs: str = "EPSG:4326",
) -> dict[str, Any]:
    """Snap Point/LineString/Polygon vertices to target vertices or boundaries in local metric coordinates."""
    if not _num(tolerance_m) or not (0.1 <= float(tolerance_m) <= 100.0):
        raise StoreError("INVALID_SNAP_TOLERANCE")
    try:
        src = _geometry(geometry, ("Point", "LineString", "Polygon"))
        plane = _plane(crs, src)
        src_p = plane.project(src)
    except _GEOM_ERRORS as exc:
        raise StoreError("INVALID_GEOMETRY") from exc

    targets: list[tuple[str, Any, list[Point]]] = []
    for idx, feat in enumerate(target_features[:1000]):
        try:
            tg = plane.project(_geometry(feat))
            layer = (feat.get("properties") or {}).get("layer") or feat.get("layer") or f"target_{idx}"
            targets.append((str(layer), tg, _extract_vertices(tg)))
        except _GEOM_ERRORS:
            continue

    tol = float(tolerance_m)
    details: list[dict[str, Any]] = []

    def snap_pt(pt: Point, vertex_index: int) -> tuple[float, float]:
        best_dist = tol + 1.0
        best_pt: Point | None = None
        best_mode = ""
        best_layer = ""
        # 1. Prefer vertex snap
        for layer, _, verts in targets:
            for v in verts:
                d = float(pt.distance(v))
                if d <= tol and d < best_dist:
                    best_dist = d
                    best_pt = v
                    best_mode = "vertex"
                    best_layer = layer
        # 2. Fallback to boundary/edge snap
        if best_pt is None:
            for layer, tg, _ in targets:
                boundary = tg.boundary if tg.geom_type in ("Polygon", "MultiPolygon") else tg
                if boundary.is_empty:
                    continue
                _, cand = nearest_points(pt, boundary)
                d = float(pt.distance(cand))
                if d <= tol and d < best_dist:
                    best_dist = d
                    best_pt = cand
                    best_mode = "edge"
                    best_layer = layer
        if best_pt is not None:
            details.append({
                "vertex_index": vertex_index,
                "mode": best_mode,
                "layer": best_layer,
                "distance_m": round(best_dist, 4),
            })
            return (float(best_pt.x), float(best_pt.y))
        return (float(pt.x), float(pt.y))

    if src_p.geom_type == "Point":
        snapped_p = Point(snap_pt(src_p, 0))
        total_vertices = 1
    elif src_p.geom_type == "LineString":
        coords = [snap_pt(Point(c), i) for i, c in enumerate(src_p.coords)]
        snapped_p = LineString(coords)
        total_vertices = len(coords)
    else:
        ext = list(src_p.exterior.coords)[:-1]
        snapped_ext = [snap_pt(Point(c), i) for i, c in enumerate(ext)]
        snapped_ext.append(snapped_ext[0])
        snapped_p = Polygon(snapped_ext)
        total_vertices = len(ext)

    if snapped_p.is_empty or not snapped_p.is_valid or (snapped_p.geom_type == "LineString" and not snapped_p.is_simple):
        return {
            "status": "blocked",
            "reason_code": "SNAP_BROKEN_TOPOLOGY",
            "geometry": plane.output(src_p),
            "snapped_count": 0,
            "total_vertices": total_vertices,
            "tolerance_m": tol,
            "analysis_crs": plane.dst.to_string(),
            "details": [],
        }

    return {
        "status": "ok",
        "reason_code": "OK",
        "geometry": plane.output(snapped_p),
        "snapped_count": len(details),
        "total_vertices": total_vertices,
        "tolerance_m": tol,
        "analysis_crs": plane.dst.to_string(),
        "details": details,
    }


class ProposalTreeStore:
    """Unified proposal version tree across R0 and R1: register, fork, same-baseline compare, non-destructive rollback."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    @staticmethod
    def _row_to_dict(r, *, current_boundary_revision: str | None = None, current_project_version: int | None = None) -> dict[str, Any]:
        stale = r[10] == "stale_needs_recompute"
        if current_boundary_revision is not None and r[7] != current_boundary_revision:
            stale = True
        if current_project_version is not None and r[8] is not None and int(r[8]) != int(current_project_version):
            stale = True
        return {
            "node_id": r[0],
            "parent_node_id": r[1],
            "skill_id": r[2],
            "run_ref": r[3],
            "title": r[4],
            "branch_label": r[5],
            "snapshot_digest": r[6],
            "boundary_revision": r[7],
            "project_version": r[8],
            "origin": r[9],
            "status": r[10],
            "metrics": json.loads(r[11]),
            "payload": json.loads(r[12]),
            "created_at": r[13],
            "stale": stale,
        }

    def list_nodes(
        self,
        *,
        current_boundary_revision: str | None = None,
        current_project_version: int | None = None,
    ) -> list[dict[str, Any]]:
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_tables(db)
                rows = db.execute(
                    """
                    SELECT node_id, parent_node_id, skill_id, run_ref, title, branch_label,
                           snapshot_digest, boundary_revision, project_version, origin, status,
                           metrics_json, payload_json, created_at
                    FROM proposal_tree_nodes
                    WHERE project_id = ?
                    ORDER BY created_at ASC, node_id ASC
                    """,
                    [self.project_id],
                ).fetchall()
                return [
                    self._row_to_dict(
                        r,
                        current_boundary_revision=current_boundary_revision,
                        current_project_version=current_project_version,
                    )
                    for r in rows
                ]

    def get_node(self, node_id: str) -> dict[str, Any]:
        nid = _check_ref(node_id, "INVALID_NODE_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                raise StoreError("TREE_NODE_NOT_FOUND", 404)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_tables(db)
                row = db.execute(
                    """
                    SELECT node_id, parent_node_id, skill_id, run_ref, title, branch_label,
                           snapshot_digest, boundary_revision, project_version, origin, status,
                           metrics_json, payload_json, created_at
                    FROM proposal_tree_nodes
                    WHERE project_id = ? AND node_id = ?
                    """,
                    [self.project_id, nid],
                ).fetchone()
                if row is None:
                    raise StoreError("TREE_NODE_NOT_FOUND", 404)
                return self._row_to_dict(row)

    def register_node(
        self,
        *,
        skill_id: str,
        run_ref: str,
        title: str,
        snapshot_digest: str,
        boundary_revision: str | None = None,
        project_version: int | None = None,
        parent_node_id: str | None = None,
        branch_label: str = "main",
        origin: str = "human",
        status: str = "saved",
        metrics: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        node_id: str | None = None,
    ) -> dict[str, Any]:
        if skill_id not in ALLOWED_SKILLS:
            raise StoreError("INVALID_SKILL_ID")
        if origin not in ALLOWED_ORIGINS:
            raise StoreError("INVALID_ORIGIN")
        _check_ref(run_ref, "INVALID_RUN_REF")
        if not isinstance(snapshot_digest, str) or len(snapshot_digest.strip()) < 8:
            raise StoreError("INVALID_SNAPSHOT_DIGEST")
        nid = _check_ref(node_id, "INVALID_NODE_ID") if node_id else f"tree_{uuid4().hex[:12]}"
        clean_title = str(title or "").strip()[:120] or f"{skill_id}_{nid[-6:]}"
        clean_branch = str(branch_label or "main").strip()[:60] or "main"
        now = _now_iso()

        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_tables(db)
                db.execute("BEGIN TRANSACTION")
                try:
                    cnt = db.execute(
                        "SELECT count(*) FROM proposal_tree_nodes WHERE project_id = ?",
                        [self.project_id],
                    ).fetchone()[0]
                    if cnt >= _MAX_TREE_NODES:
                        raise StoreError("TREE_LIMIT_EXCEEDED", 413)
                    if parent_node_id is not None:
                        _check_ref(parent_node_id, "INVALID_PARENT_NODE_ID")
                        p_exists = db.execute(
                            "SELECT 1 FROM proposal_tree_nodes WHERE project_id = ? AND node_id = ?",
                            [self.project_id, parent_node_id],
                        ).fetchone()
                        if not p_exists:
                            raise StoreError("PARENT_NODE_NOT_FOUND", 404)
                    db.execute(
                        """
                        INSERT INTO proposal_tree_nodes(
                            project_id, node_id, parent_node_id, skill_id, run_ref, title, branch_label,
                            snapshot_digest, boundary_revision, project_version, origin, status,
                            metrics_json, payload_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            self.project_id,
                            nid,
                            parent_node_id,
                            skill_id,
                            run_ref,
                            clean_title,
                            clean_branch,
                            snapshot_digest.strip(),
                            boundary_revision,
                            project_version,
                            origin,
                            str(status or "saved")[:40],
                            _encode(metrics or {}),
                            _encode(payload or {}),
                            now,
                        ],
                    )
                    db.execute("COMMIT")
                except Exception:
                    db.execute("ROLLBACK")
                    raise
        return self.get_node(nid)

    def fork_node(
        self,
        parent_node_id: str,
        *,
        title: str,
        branch_label: str | None = None,
        notes: str = "",
        payload_patch: dict[str, Any] | None = None,
        metrics_override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        parent = self.get_node(parent_node_id)
        next_origin = "ai_edited" if parent["origin"] == "ai" else parent["origin"]
        next_payload = {**parent["payload"], **(payload_patch or {})}
        if notes:
            next_payload["fork_notes"] = str(notes)[:400]
        next_metrics = {**parent["metrics"], **(metrics_override or {})}
        return self.register_node(
            skill_id=parent["skill_id"],
            run_ref=parent["run_ref"],
            title=title or f"{parent['title']} · 分支",
            branch_label=branch_label or f"fork_{uuid4().hex[:6]}",
            snapshot_digest=parent["snapshot_digest"],
            boundary_revision=parent["boundary_revision"],
            project_version=parent["project_version"],
            parent_node_id=parent["node_id"],
            origin=next_origin,
            status="draft_branch",
            metrics=next_metrics,
            payload=next_payload,
        )

    def rollback_node(self, target_node_id: str, *, title: str | None = None) -> dict[str, Any]:
        target = self.get_node(target_node_id)
        return self.register_node(
            skill_id=target["skill_id"],
            run_ref=target["run_ref"],
            title=title or f"回退至：{target['title']}",
            branch_label=f"rollback_{target['node_id'][-6:]}",
            snapshot_digest=target["snapshot_digest"],
            boundary_revision=target["boundary_revision"],
            project_version=target["project_version"],
            parent_node_id=target["node_id"],
            origin="human",
            status="rolled_back",
            metrics=target["metrics"],
            payload={**target["payload"], "rolled_back_from": target["node_id"]},
        )

    def compare_nodes(self, left_node_id: str, right_node_id: str) -> dict[str, Any]:
        left = self.get_node(left_node_id)
        right = self.get_node(right_node_id)
        if left["node_id"] == right["node_id"]:
            raise StoreError("SAME_NODE_COMPARE", 422)
        if (left["boundary_revision"] != right["boundary_revision"]
                or left["snapshot_digest"] != right["snapshot_digest"]
                or left["skill_id"] != right["skill_id"]):
            raise StoreError("BASELINE_MISMATCH", 409)

        def flatten_numeric(d: dict[str, Any], prefix: str = "") -> dict[str, float]:
            out: dict[str, float] = {}
            for k, v in d.items():
                key = f"{prefix}.{k}" if prefix else str(k)
                if isinstance(v, dict):
                    out.update(flatten_numeric(v, key))
                elif _num(v):
                    out[key] = float(v)
            return out

        l_nums = flatten_numeric(left["metrics"])
        r_nums = flatten_numeric(right["metrics"])
        all_keys = sorted(set(l_nums) | set(r_nums))
        metric_diffs = []
        for k in all_keys:
            lv = l_nums.get(k)
            rv = r_nums.get(k)
            metric_diffs.append({
                "metric": k,
                "left": lv,
                "right": rv,
                "delta": round(rv - lv, 4) if lv is not None and rv is not None else None,
            })

        l_actions = left["payload"].get("actions") or []
        r_actions = right["payload"].get("actions") or []
        l_sigs = sorted({_digest(a) for a in l_actions}) if isinstance(l_actions, list) else []
        r_sigs = sorted({_digest(a) for a in r_actions}) if isinstance(r_actions, list) else []
        return {
            "status": "ok",
            "comparable": True,
            "skill_id": left["skill_id"],
            "snapshot_digest": left["snapshot_digest"],
            "boundary_revision": left["boundary_revision"],
            "left": {k: left[k] for k in ("node_id", "title", "branch_label", "origin", "status", "created_at", "metrics")},
            "right": {k: right[k] for k in ("node_id", "title", "branch_label", "origin", "status", "created_at", "metrics")},
            "metric_diffs": metric_diffs,
            "action_summary": {
                "left_count": len(l_actions) if isinstance(l_actions, list) else 0,
                "right_count": len(r_actions) if isinstance(r_actions, list) else 0,
                "shared_exact_count": len(set(l_sigs) & set(r_sigs)),
            },
        }


class SpatialOpLogStore:
    """Append-only audit log for manual spatial_ops runs inside harness-proposals.duckdb."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    def append(
        self,
        *,
        op_name: str,
        params: dict[str, Any],
        result: dict[str, Any],
        boundary_revision: str | None = None,
        project_version: int | None = None,
        saved_anchor_id: str | None = None,
    ) -> str:
        op_id = f"sop_{uuid4().hex[:12]}"
        summary = {
            k: v
            for k, v in result.items()
            if k not in ("features", "geometry") and not (isinstance(v, list) and len(v) > 50)
        }
        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_tables(db)
                db.execute(
                    """
                    INSERT INTO spatial_op_logs(
                        project_id, op_id, op_name, params_json, analysis_crs, operator_rev,
                        boundary_revision, project_version, status, reason_code,
                        summary_json, saved_anchor_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        self.project_id,
                        op_id,
                        op_name,
                        _encode({k: v for k, v in params.items() if k not in ("geometries", "features", "left_geometries", "right_geometries", "sources", "targets", "zones")}),
                        result.get("analysis_crs"),
                        str(result.get("operator_rev") or "sp1.0"),
                        boundary_revision,
                        project_version,
                        str(result.get("status") or "unknown"),
                        str(result.get("reason_code") or "unknown"),
                        _encode(summary),
                        saved_anchor_id,
                        _now_iso(),
                    ],
                )
        return op_id

    def list(self, limit: int = 30) -> list[dict[str, Any]]:
        cap = max(1, min(100, int(limit)))
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_tables(db)
                rows = db.execute(
                    """
                    SELECT op_id, op_name, params_json, analysis_crs, operator_rev,
                           boundary_revision, project_version, status, reason_code,
                           summary_json, saved_anchor_id, created_at
                    FROM spatial_op_logs
                    WHERE project_id = ?
                    ORDER BY created_at DESC, op_id DESC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                return [
                    {
                        "op_id": r[0],
                        "op_name": r[1],
                        "params": json.loads(r[2]),
                        "analysis_crs": r[3],
                        "operator_rev": r[4],
                        "boundary_revision": r[5],
                        "project_version": r[6],
                        "status": r[7],
                        "reason_code": r[8],
                        "summary": json.loads(r[9]),
                        "saved_anchor_id": r[10],
                        "created_at": r[11],
                    }
                    for r in rows
                ]
