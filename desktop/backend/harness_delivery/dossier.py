"""Unified Grounded Project Delivery Dossier & DuckDB Bundle Store (Harness L5-C).

Strict Invariants:
- `workspace.duckdb` is STRICTLY read-only (exclusively accessed via `ReadOnlyHarnessMCPServer._workspace_ro()`,
  guaranteeing 0-byte SHA-256 immutability).
- All delivery bundle receipts persist strictly inside `<project_dir>/harness-proposals.duckdb`
  (`delivery_bundles` table) via `_DB_LOCK` and `_DB_CONFIG`.
- Binary artifacts save strictly under `<project_dir>/harness_exports/delivery/` with path-traversal guards.
- Missing or unmeasured quantitative metrics remain strictly `None` — NEVER zero-filled or fabricated.
- Deterministic high-DPI PNG figures (`hero_white_model`, `site_overview`, `massing_compare`, `statutory_sunlight`)
  are generated from the exact same grounded snapshot so DOCX, PPTX, and Video share a single visual truth.
"""
from __future__ import annotations

import base64
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
import io
import json
import math
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

import duckdb
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MplPolygon
from PIL import Image, ImageDraw
from pyproj import Transformer
from shapely import force_2d
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Polygon, shape
from shapely.ops import transform as shapely_transform, unary_union

from desktop.backend.harness_cartography.tool_pack import read_planning_cartography_summary_from_db_ro
from desktop.backend.harness_cognition.tool_pack import read_cognition_summary_from_db_ro
from desktop.backend.harness_health.tool_pack import read_urban_health_scorecard_from_db_ro
from desktop.backend.harness_planning.conditions_ledger import _table_exists_ro
from desktop.backend.harness_s5.readonly_mcp import (
    ReadOnlyHarnessMCPServer,
    _main_tables,
    _table_columns,
)
from desktop.backend.harness_s6.compliance import (
    OSM_ODBL_NOTICE,
    resolve_cgcs2000_crs,
)
from desktop.backend.harness_sp1.store import (
    ALLOWED_ORIGINS,
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _encode,
    _init_tables,
)
from desktop.backend.harness_sp2.rules_engine import LEGAL_DISCLAIMER

plt.rcParams["font.sans-serif"] = [
    "Microsoft YaHei",
    "SimHei",
    "PingFang SC",
    "Noto Sans CJK SC",
    "DejaVu Sans",
]
plt.rcParams["axes.unicode_minus"] = False

ALLOWED_BUNDLE_KINDS = frozenset({
    "report_docx",
    "deck_pptx",
    "deck_preview_png",
    "video_local_mp4",
    "video_local_gif",
    "video_ai_mp4",
    "dossier_json",
})

DEFAULT_METRIC_UNITS: dict[str, str] = {
    "site_area_m2": " m²",
    "plot_count": " 个",
    "existing_building_count": " 栋",
    "proposed_building_count": " 栋",
    "total_gfa_m2": " m²",
    "far_a": "",
    "far_b": "",
    "bcr_a_pct": "%",
    "bcr_b_pct": "%",
    "green_ratio_a_pct": "%",
    "green_ratio_b_pct": "%",
    "max_height_m": " m",
    "sunlight_min_hours": " h",
    "sunlight_required_hours": " h",
    "fire_violation_count": " 处",
    "svf_mean": "",
    "gvi_mean_pct": "%",
    "syntax_mean_integration": "",
    "mpi_mean_score": " 分",
    "demolition_ratio_pct": "%",
    "road_count": " 条",
    "poi_count": " 处",
    "redline_overlap_m2": " m²",
    "negotiation_satisfaction_a_pct": "%",
    "negotiation_satisfaction_b_pct": "%",
    "proposal_tree_node_count": " 个",
}

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+")


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _is_num(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        return False
    return math.isfinite(float(val))


def _opt_float(val: Any, digits: int | None = None) -> float | None:
    if val is None or val == "":
        return None
    if not _is_num(val):
        return None
    fv = float(val)
    return round(fv, digits) if digits is not None else fv


def _opt_int(val: Any) -> int | None:
    if val is None or val == "" or isinstance(val, bool):
        return None
    if not _is_num(val):
        return None
    return int(round(float(val)))


def _safe_json_loads(raw: Any, default: Any = None) -> Any:
    if not isinstance(raw, str) or not raw.strip():
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _fmt_metric(val: Any, unit: str = "") -> str:
    if val is None or isinstance(val, bool):
        return "数据不足（未实测）"
    if isinstance(val, (int, float, Decimal)):
        fv = float(val)
        if not math.isfinite(fv):
            return "数据不足（未实测）"
        if isinstance(val, int):
            return f"{val}{unit}"
        s = f"{fv:.2f}".rstrip("0").rstrip(".")
        return f"{s}{unit}"
    return f"{val}{unit}"


def _init_delivery_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS delivery_bundles (
            bundle_id VARCHAR PRIMARY KEY,
            project_id VARCHAR NOT NULL,
            kind VARCHAR NOT NULL,
            filename VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            origin VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            contradiction_count BIGINT NOT NULL,
            byte_size BIGINT NOT NULL,
            content_sha256 VARCHAR NOT NULL,
            receipt_json VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL
        )
    """)


class DeliveryBundleStore:
    """Persists L5-C delivery bundle receipts strictly inside `<project_dir>/harness-proposals.duckdb`."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    def save_artifact_file(self, filename: str, data: bytes) -> Path:
        """Write binary deliverable safely under `<project_dir>/harness_exports/delivery/`."""
        root = self.folder.resolve()
        export_parent = root / "harness_exports"
        export_dir = export_parent / "delivery"
        for cand in (export_parent, export_dir):
            if cand.exists() and (cand.is_symlink() or cand.is_junction()):
                raise StoreError("UNSAFE_EXPORT_DIR", 400)
        export_dir.mkdir(parents=True, exist_ok=True)
        resolved_dir = export_dir.resolve()
        if root not in resolved_dir.parents:
            raise StoreError("UNSAFE_EXPORT_DIR", 400)

        base = Path(str(filename or "artifact.bin")).name
        safe = _SAFE_FILENAME_RE.sub("_", base).strip("._")
        if not safe:
            safe = f"delivery_{uuid4().hex[:8]}.bin"
        target = (resolved_dir / safe).resolve()
        if target.parent != resolved_dir:
            raise StoreError("UNSAFE_EXPORT_FILENAME", 400)
        if target.exists() and (target.is_symlink() or target.is_junction()):
            raise StoreError("UNSAFE_EXPORT_FILENAME", 400)
        target.write_bytes(data)
        return target

    def record_bundle(
        self,
        *,
        kind: str,
        filename: str,
        title: str,
        origin: str = "human",
        status: str = "ok",
        contradiction_count: int = 0,
        byte_size: int = 0,
        content_sha256: str = "",
        receipt: dict[str, Any] | None = None,
        bundle_id: str | None = None,
    ) -> dict[str, Any]:
        clean_kind = str(kind or "").strip().lower()[:40]
        if not clean_kind:
            raise StoreError("INVALID_BUNDLE_KIND")
        clean_origin = str(origin or "human").strip().lower()
        if clean_origin not in ALLOWED_ORIGINS:
            clean_origin = "human"
        clean_status = str(status or "ok").strip().lower()[:32]
        clean_fn = Path(str(filename or f"{clean_kind}.bin")).name[:180]
        clean_title = str(title or clean_fn).strip()[:160]
        bid = _check_ref(bundle_id, "INVALID_BUNDLE_ID") if bundle_id else f"bnd_{uuid4().hex[:12]}"
        now = _now_iso()
        receipt_dict = receipt if isinstance(receipt, dict) else {}

        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_delivery_tables(db)
                db.execute(
                    """
                    INSERT OR REPLACE INTO delivery_bundles(
                        bundle_id, project_id, kind, filename, title, origin,
                        status, contradiction_count, byte_size, content_sha256,
                        receipt_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        bid,
                        self.project_id,
                        clean_kind,
                        clean_fn,
                        clean_title,
                        clean_origin,
                        clean_status,
                        max(0, int(contradiction_count)),
                        max(0, int(byte_size)),
                        str(content_sha256 or "")[:128],
                        _encode(receipt_dict),
                        now,
                    ],
                )

        return {
            "bundle_id": bid,
            "project_id": self.project_id,
            "kind": clean_kind,
            "filename": clean_fn,
            "title": clean_title,
            "origin": clean_origin,
            "status": clean_status,
            "contradiction_count": max(0, int(contradiction_count)),
            "byte_size": max(0, int(byte_size)),
            "content_sha256": str(content_sha256 or ""),
            "receipt": receipt_dict,
            "created_at": now,
        }

    def get_bundle(self, bundle_id: str) -> dict[str, Any] | None:
        bid = _check_ref(bundle_id, "INVALID_BUNDLE_ID")
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return None
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "delivery_bundles"):
                    return None
                row = db.execute(
                    """
                    SELECT bundle_id, project_id, kind, filename, title, origin,
                           status, contradiction_count, byte_size, content_sha256,
                           receipt_json, created_at
                    FROM delivery_bundles
                    WHERE project_id = ? AND bundle_id = ?
                    LIMIT 1
                    """,
                    [self.project_id, bid],
                ).fetchone()
                if row is None:
                    return None
                return {
                    "bundle_id": str(row[0]),
                    "project_id": str(row[1]),
                    "kind": str(row[2]),
                    "filename": str(row[3]),
                    "title": str(row[4]),
                    "origin": str(row[5]),
                    "status": str(row[6]),
                    "contradiction_count": int(row[7]),
                    "byte_size": int(row[8]),
                    "content_sha256": str(row[9]),
                    "receipt": _safe_json_loads(row[10], {}),
                    "created_at": str(row[11]),
                }

    def list_bundles(self, *, kind: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        cap = max(1, min(100, int(limit)))
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "delivery_bundles"):
                    return []
                if kind:
                    rows = db.execute(
                        """
                        SELECT bundle_id, project_id, kind, filename, title, origin,
                               status, contradiction_count, byte_size, content_sha256,
                               receipt_json, created_at
                        FROM delivery_bundles
                        WHERE project_id = ? AND kind = ?
                        ORDER BY created_at DESC, bundle_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, str(kind).strip().lower(), cap],
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT bundle_id, project_id, kind, filename, title, origin,
                               status, contradiction_count, byte_size, content_sha256,
                               receipt_json, created_at
                        FROM delivery_bundles
                        WHERE project_id = ?
                        ORDER BY created_at DESC, bundle_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, cap],
                    ).fetchall()
                return [
                    {
                        "bundle_id": str(r[0]),
                        "project_id": str(r[1]),
                        "kind": str(r[2]),
                        "filename": str(r[3]),
                        "title": str(r[4]),
                        "origin": str(r[5]),
                        "status": str(r[6]),
                        "contradiction_count": int(r[7]),
                        "byte_size": int(r[8]),
                        "content_sha256": str(r[9]),
                        "receipt": _safe_json_loads(r[10], {}),
                        "created_at": str(r[11]),
                    }
                    for r in rows
                ]


def _resolve_metric_crs_for_point(lon: float, lat: float) -> str:
    if 73.5 <= lon <= 136.5 and 0.0 <= lat <= 55.0:
        return resolve_cgcs2000_crs(crs_mode="cgcs2000_3deg", centroid_lon=lon, centroid_lat=lat)
    zone = max(1, min(60, int(math.floor((lon + 180.0) / 6.0)) + 1))
    epsg = (32600 if lat >= 0.0 else 32700) + zone
    return f"EPSG:{epsg}"


def _read_workspace_snapshot_ro(
    mcp: ReadOnlyHarnessMCPServer,
) -> dict[str, Any]:
    """Strictly read-only extraction of site geometry, counts, syntax/GVI/MPI & stage_bus metadata."""
    snap: dict[str, Any] = {
        "workspace_present": False,
        "workspace_source": "missing",
        "workspace_tables": [],
        "site_area_m2": None,
        "crs_epsg": None,
        "plot_count": None,
        "existing_building_count": None,
        "existing_max_height_m": None,
        "road_count": None,
        "poi_count": None,
        "gvi_mean_pct": None,
        "gvi_sample_count": None,
        "mpi_mean_score": None,
        "mpi_measured_count": None,
        "syntax_mean_integration": None,
        "road_syntax_count": None,
        "landuse_summary": [],
        "stage_bus_meta": {},
        "stage11_rows": [],
        "overview_geoms": {"boundary": [], "plots": [], "buildings": [], "roads": []},
    }

    diag = mcp._tool_get_diagnosis_summary({"project_id": mcp.authorized_project_id})
    if isinstance(diag, dict) and diag.get("reason_code") not in ("NO_WORKSPACE_DB", "WORKSPACE_LOCKED_BY_ACTIVE_WRITER"):
        snap["gvi_mean_pct"] = _opt_float(diag.get("mean_gvi_pct"), 3)
        snap["gvi_sample_count"] = _opt_int(diag.get("gvi_sample_count"))
        snap["mpi_mean_score"] = _opt_float(diag.get("mean_mpi_score"), 3)
        snap["mpi_measured_count"] = _opt_int(diag.get("mpi_measured_count"))
        snap["road_syntax_count"] = _opt_int(diag.get("road_syntax_count"))
        if diag.get("plot_count") is not None and int(diag["plot_count"]) > 0:
            snap["plot_count"] = int(diag["plot_count"])

    with mcp._workspace_ro() as (db, source):
        snap["workspace_source"] = source
        snap["workspace_present"] = source != "missing"
        if db is None:
            return snap

        tables = _main_tables(db)
        snap["workspace_tables"] = sorted(tables)

        # Boundary geometry & projected metric area
        if "boundary" in tables:
            bcols = _table_columns(db, "boundary")
            if "geom" in bcols:
                try:
                    rows = db.execute(
                        "SELECT ST_AsGeoJSON(geom) FROM boundary WHERE geom IS NOT NULL LIMIT 20"
                    ).fetchall()
                    b_polys: list[Polygon] = []
                    for (raw_gj,) in rows:
                        if not raw_gj:
                            continue
                        try:
                            g = force_2d(shape(json.loads(raw_gj)))
                            if not g.is_valid:
                                g = g.buffer(0)
                            if isinstance(g, Polygon) and not g.is_empty:
                                b_polys.append(g)
                            elif isinstance(g, MultiPolygon):
                                b_polys.extend(p for p in g.geoms if isinstance(p, Polygon) and not p.is_empty)
                        except Exception:
                            continue
                    if b_polys:
                        snap["overview_geoms"]["boundary"] = b_polys
                        u = unary_union(b_polys)
                        c = u.centroid
                        crs_epsg = _resolve_metric_crs_for_point(float(c.x), float(c.y))
                        snap["crs_epsg"] = crs_epsg
                        fwd = Transformer.from_crs("EPSG:4326", crs_epsg, always_xy=True).transform
                        u_m = shapely_transform(fwd, u)
                        if math.isfinite(u_m.area) and u_m.area > 0:
                            snap["site_area_m2"] = round(float(u_m.area), 2)
                except Exception:
                    pass

        # Plots
        plot_tbl = "plots" if "plots" in tables else ("fused_plots" if "fused_plots" in tables else None)
        if plot_tbl is not None:
            try:
                cnt = int(db.execute(f'SELECT COUNT(*) FROM "{plot_tbl}"').fetchone()[0] or 0)
                if cnt > 0:
                    snap["plot_count"] = cnt
                pcols = _table_columns(db, plot_tbl)
                if "geom" in pcols:
                    for (raw_gj,) in db.execute(
                        f'SELECT ST_AsGeoJSON(geom) FROM "{plot_tbl}" WHERE geom IS NOT NULL LIMIT 120'
                    ).fetchall():
                        if not raw_gj:
                            continue
                        try:
                            g = force_2d(shape(json.loads(raw_gj)))
                            if isinstance(g, Polygon) and not g.is_empty:
                                snap["overview_geoms"]["plots"].append(g)
                            elif isinstance(g, MultiPolygon):
                                snap["overview_geoms"]["plots"].extend(
                                    p for p in g.geoms if isinstance(p, Polygon) and not p.is_empty
                                )
                        except Exception:
                            continue
            except Exception:
                pass

        # Buildings
        if "buildings" in tables:
            try:
                cnt = int(db.execute("SELECT COUNT(*) FROM buildings").fetchone()[0] or 0)
                if cnt > 0:
                    snap["existing_building_count"] = cnt
                bcols = _table_columns(db, "buildings")
                if "height_m" in bcols:
                    hrow = db.execute(
                        "SELECT MAX(height_m) FROM buildings WHERE height_m IS NOT NULL AND isfinite(height_m) AND height_m > 0"
                    ).fetchone()
                    if hrow and _is_num(hrow[0]):
                        snap["existing_max_height_m"] = round(float(hrow[0]), 2)
                if "geom" in bcols:
                    for (raw_gj,) in db.execute(
                        "SELECT ST_AsGeoJSON(geom) FROM buildings WHERE geom IS NOT NULL LIMIT 250"
                    ).fetchall():
                        if not raw_gj:
                            continue
                        try:
                            g = force_2d(shape(json.loads(raw_gj)))
                            if isinstance(g, Polygon) and not g.is_empty:
                                snap["overview_geoms"]["buildings"].append(g)
                            elif isinstance(g, MultiPolygon):
                                snap["overview_geoms"]["buildings"].extend(
                                    p for p in g.geoms if isinstance(p, Polygon) and not p.is_empty
                                )
                        except Exception:
                            continue
            except Exception:
                pass

        # Roads
        if "roads" in tables:
            try:
                cnt = int(db.execute("SELECT COUNT(*) FROM roads").fetchone()[0] or 0)
                if cnt > 0:
                    snap["road_count"] = cnt
                rcols = _table_columns(db, "roads")
                if "geom" in rcols:
                    for (raw_gj,) in db.execute(
                        "SELECT ST_AsGeoJSON(geom) FROM roads WHERE geom IS NOT NULL LIMIT 200"
                    ).fetchall():
                        if not raw_gj:
                            continue
                        try:
                            g = force_2d(shape(json.loads(raw_gj)))
                            if isinstance(g, LineString) and not g.is_empty:
                                snap["overview_geoms"]["roads"].append(g)
                            elif isinstance(g, MultiLineString):
                                snap["overview_geoms"]["roads"].extend(
                                    ln for ln in g.geoms if isinstance(ln, LineString) and not ln.is_empty
                                )
                        except Exception:
                            continue
            except Exception:
                pass

        # POI
        if "poi" in tables:
            try:
                cnt = int(db.execute("SELECT COUNT(*) FROM poi").fetchone()[0] or 0)
                if cnt > 0:
                    snap["poi_count"] = cnt
            except Exception:
                pass

        # Road syntax mean integration
        if "road_syntax_v2" in tables:
            try:
                scols = _table_columns(db, "road_syntax_v2")
                for cand in (
                    "integration",
                    "na_in",
                    "integration_r500",
                    "integration_r800",
                    "integration_global",
                    "closeness",
                    "choice",
                ):
                    if cand in scols:
                        row = db.execute(
                            f'SELECT COUNT("{cand}"), AVG("{cand}") FROM road_syntax_v2 '
                            f'WHERE "{cand}" IS NOT NULL AND isfinite("{cand}")'
                        ).fetchone()
                        if row and int(row[0] or 0) > 0 and _is_num(row[1]):
                            snap["syntax_mean_integration"] = round(float(row[1]), 3)
                            break
            except Exception:
                pass

        # Landuse summary
        if "landuse" in tables:
            try:
                lcols = _table_columns(db, "landuse")
                cat_col = "lu_type" if "lu_type" in lcols else ("gb_code" if "gb_code" in lcols else None)
                if cat_col:
                    rows = db.execute(
                        f'SELECT "{cat_col}", COUNT(*) FROM landuse '
                        f'WHERE "{cat_col}" IS NOT NULL GROUP BY "{cat_col}" ORDER BY COUNT(*) DESC LIMIT 8'
                    ).fetchall()
                    snap["landuse_summary"] = [
                        {"category": str(r[0]), "count": int(r[1])} for r in rows if str(r[0]).strip()
                    ]
            except Exception:
                pass

        # Stage bus metadata & Stage 11 phasing rows (strictly SELECT-only)
        if "stage_bus" in tables:
            try:
                sb_cols = _table_columns(db, "stage_bus")
                if {"stage_code", "key", "payload_json"} <= sb_cols:
                    rows = db.execute(
                        """
                        SELECT stage_code, key, payload_json
                        FROM stage_bus
                        WHERE stage_code IN ('00', '05', '07', '11')
                        LIMIT 60
                        """
                    ).fetchall()
                    for sc, key, raw_p in rows:
                        parsed = _safe_json_loads(raw_p, raw_p)
                        snap["stage_bus_meta"][f"{sc}:{key}"] = parsed
                        if str(sc) == "11" and isinstance(parsed, dict) and isinstance(parsed.get("plots"), list):
                            snap["stage11_rows"] = parsed["plots"]
                        elif str(sc) == "11" and isinstance(parsed, list):
                            snap["stage11_rows"] = parsed
            except Exception:
                pass

    return snap


def _read_proposals_snapshot_ro(
    mcp: ReadOnlyHarnessMCPServer,
    project_id: str,
    *,
    scene_id: str | None = None,
) -> dict[str, Any]:
    """Read S4 massing, L4 statutory receipts, rural plans, L5-B scenes, S5 negotiation & tree nodes read-only."""
    out: dict[str, Any] = {
        "proposals_present": False,
        "massing_study": None,
        "statutory_receipts": {},
        "rural_plan": None,
        "scene_ir": None,
        "modeling_exports": [],
        "negotiation_rounds": [],
        "negotiation_demand_count": 0,
        "tree_nodes": [],
        "delivery_bundles": [],
        "locked_planning_conditions": None,
        "locked_conditions_revision": None,
        "latest_capacity_transfer": None,
        "latest_renewal_proforma": None,
        "latest_rural_consolidation": None,
        "latest_terrain_grading": None,
        "latest_underground_space": None,
        "latest_spatial_hydrology": None,
        "latest_wind_ventilation": None,
        "latest_municipal_capacity": None,
        "urban_health_check": read_urban_health_scorecard_from_db_ro(None, project_id, include_overlays=False),
        "planning_cartography": read_planning_cartography_summary_from_db_ro(None, project_id),
        "cognition_review": read_cognition_summary_from_db_ro(None, project_id),
    }

    with mcp._file_ro("harness-proposals.duckdb", use_proposals_lock=True) as db:
        if db is None:
            return out
        out["proposals_present"] = True
        tables = _main_tables(db)

        # 1. S4 massing_studies (also defensively inspect s4_massing_studies if ever created)
        for m_tbl in ("massing_studies", "s4_massing_studies"):
            if m_tbl not in tables:
                continue
            try:
                row = db.execute(
                    f"""
                    SELECT study_id, parcel_ref, parcel_name, origin, conditions_json, comparison_json, created_at
                    FROM "{m_tbl}"
                    WHERE project_id = ?
                    ORDER BY created_at DESC, study_id DESC
                    LIMIT 1
                    """,
                    [project_id],
                ).fetchone()
                if row:
                    out["massing_study"] = {
                        "study_id": str(row[0]),
                        "parcel_ref": str(row[1]),
                        "parcel_name": str(row[2]),
                        "origin": str(row[3]),
                        "conditions": _safe_json_loads(row[4], {}),
                        "comparison": _safe_json_loads(row[5], {}),
                        "created_at": str(row[6]),
                    }
                    break
            except Exception:
                continue

        # 2. L4 planning_solver_receipts (latest per solver_kind)
        if "planning_solver_receipts" in tables:
            try:
                rows = db.execute(
                    """
                    SELECT receipt_id, solver_kind, operator_rev, status, reason_code,
                           analysis_crs, summary_json, created_at
                    FROM planning_solver_receipts
                    WHERE project_id = ?
                    ORDER BY created_at DESC, receipt_id DESC
                    LIMIT 50
                    """,
                    [project_id],
                ).fetchall()
                for r in rows:
                    sk = str(r[1])
                    if sk not in out["statutory_receipts"]:
                        raw_sum = _safe_json_loads(r[6], {})
                        out["statutory_receipts"][sk] = {
                            "receipt_id": str(r[0]),
                            "solver_kind": sk,
                            "operator_rev": str(r[2]),
                            "status": str(r[3]),
                            "reason_code": str(r[4]),
                            "analysis_crs": r[5],
                            "summary": raw_sum if isinstance(raw_sum, dict) else {},
                            "created_at": str(r[7]),
                        }
            except Exception:
                pass

        # 3. L4 rural_village_plans
        if "rural_village_plans" in tables:
            try:
                row = db.execute(
                    """
                    SELECT plan_id, village_name, village_category, status, reason_code,
                           analysis_crs, result_json, created_at
                    FROM rural_village_plans
                    WHERE project_id = ?
                    ORDER BY created_at DESC, plan_id DESC
                    LIMIT 1
                    """,
                    [project_id],
                ).fetchone()
                if row:
                    out["rural_plan"] = {
                        "plan_id": str(row[0]),
                        "village_name": str(row[1]),
                        "village_category": str(row[2]),
                        "status": str(row[3]),
                        "reason_code": str(row[4]),
                        "analysis_crs": row[5],
                        "result": _safe_json_loads(row[6], {}),
                        "created_at": str(row[7]),
                    }
            except Exception:
                pass

        # 4. L5-B modeling_scenes & modeling_exports
        if "modeling_scenes" in tables:
            try:
                row = None
                if scene_id:
                    row = db.execute(
                        "SELECT scene_json FROM modeling_scenes WHERE project_id = ? AND scene_id = ? LIMIT 1",
                        [project_id, str(scene_id)],
                    ).fetchone()
                if row is None:
                    row = db.execute(
                        """
                        SELECT scene_json FROM modeling_scenes
                        WHERE project_id = ?
                        ORDER BY updated_at DESC, scene_id DESC
                        LIMIT 1
                        """,
                        [project_id],
                    ).fetchone()
                if row and row[0]:
                    parsed_scene = _safe_json_loads(row[0], None)
                    if isinstance(parsed_scene, dict):
                        out["scene_ir"] = parsed_scene
            except Exception:
                pass

        if "modeling_exports" in tables:
            try:
                rows = db.execute(
                    """
                    SELECT export_id, scene_id, target_dcc, format, filename, byte_size, created_at
                    FROM modeling_exports
                    WHERE project_id = ?
                    ORDER BY created_at DESC, export_id DESC
                    LIMIT 20
                    """,
                    [project_id],
                ).fetchall()
                out["modeling_exports"] = [
                    {
                        "export_id": str(r[0]),
                        "scene_id": r[1],
                        "target_dcc": str(r[2]),
                        "format": str(r[3]),
                        "filename": str(r[4]),
                        "byte_size": int(r[5]),
                        "created_at": str(r[6]),
                    }
                    for r in rows
                ]
            except Exception:
                pass

        # 5. S5 negotiation_rounds & negotiation_demands
        if "negotiation_rounds" in tables:
            try:
                rows = db.execute(
                    """
                    SELECT round_id, round_no, title, origin, result_json, created_at
                    FROM negotiation_rounds
                    WHERE project_id = ?
                    ORDER BY round_no DESC
                    LIMIT 10
                    """,
                    [project_id],
                ).fetchall()
                out["negotiation_rounds"] = [
                    {
                        "round_id": str(r[0]),
                        "round_no": int(r[1]),
                        "title": str(r[2]),
                        "origin": str(r[3]),
                        "result": _safe_json_loads(r[4], {}),
                        "created_at": str(r[5]),
                    }
                    for r in rows
                ]
            except Exception:
                pass

        if "negotiation_demands" in tables:
            try:
                cnt = db.execute(
                    "SELECT COUNT(*) FROM negotiation_demands WHERE project_id = ?",
                    [project_id],
                ).fetchone()
                if cnt:
                    out["negotiation_demand_count"] = int(cnt[0] or 0)
            except Exception:
                pass

        # 6. SP1 proposal_tree_nodes
        if "proposal_tree_nodes" in tables:
            try:
                rows = db.execute(
                    """
                    SELECT node_id, skill_id, title, origin, status, metrics_json, payload_json, created_at
                    FROM proposal_tree_nodes
                    WHERE project_id = ?
                    ORDER BY created_at DESC, node_id DESC
                    LIMIT 40
                    """,
                    [project_id],
                ).fetchall()
                out["tree_nodes"] = [
                    {
                        "node_id": str(r[0]),
                        "skill_id": str(r[1]),
                        "title": str(r[2]),
                        "origin": str(r[3]),
                        "status": str(r[4]),
                        "metrics": _safe_json_loads(r[5], {}),
                        "payload": _safe_json_loads(r[6], {}),
                        "created_at": str(r[7]),
                    }
                    for r in rows
                ]
            except Exception:
                pass

        # 7. L5-C delivery_bundles
        if "delivery_bundles" in tables:
            try:
                rows = db.execute(
                    """
                    SELECT bundle_id, kind, filename, title, origin, status, contradiction_count, byte_size, created_at
                    FROM delivery_bundles
                    WHERE project_id = ?
                    ORDER BY created_at DESC, bundle_id DESC
                    LIMIT 20
                    """,
                    [project_id],
                ).fetchall()
                out["delivery_bundles"] = [
                    {
                        "bundle_id": str(r[0]),
                        "kind": str(r[1]),
                        "filename": str(r[2]),
                        "title": str(r[3]),
                        "origin": str(r[4]),
                        "status": str(r[5]),
                        "contradiction_count": int(r[6]),
                        "byte_size": int(r[7]),
                        "created_at": str(r[8]),
                    }
                    for r in rows
                ]
            except Exception:
                pass

        # 8. L6-A planning_conditions_ledger (active human-locked revision only, strictly read-only)
        if "planning_conditions_ledger" in tables:
            try:
                row = db.execute(
                    """
                    SELECT revision, status, conditions_json
                    FROM planning_conditions_ledger
                    WHERE project_id = ? AND status IN ('locked', 'unlocked')
                    ORDER BY revision DESC
                    LIMIT 1
                    """,
                    [project_id],
                ).fetchone()
                if row and str(row[1]) == "locked":
                    parsed_cond = _safe_json_loads(row[2], None)
                    if isinstance(parsed_cond, dict):
                        out["locked_conditions_revision"] = int(row[0])
                        out["locked_planning_conditions"] = parsed_cond
            except Exception:
                pass

        # 9. L6-B district_capacity_transfers (prefer latest non-insufficient_data audit, strictly read-only)
        if "district_capacity_transfers" in tables:
            try:
                row = db.execute(
                    """
                    SELECT transfer_id, title, transfer_policy, status, reason_code,
                           unit_total_gfa_cap_m2, total_transferred_gfa_m2, unabsorbed_gfa_m2,
                           unit_balance_ok, analysis_crs, result_json, created_at
                    FROM district_capacity_transfers
                    WHERE project_id = ?
                    ORDER BY CASE WHEN COALESCE(status, '') != 'insufficient_data' THEN 0 ELSE 1 END ASC,
                             created_at DESC, transfer_id DESC
                    LIMIT 1
                    """,
                    [project_id],
                ).fetchone()
                if row:
                    parsed_res = _safe_json_loads(row[10], {})
                    res_dict = parsed_res if isinstance(parsed_res, dict) else {}
                    out["latest_capacity_transfer"] = {
                        "transfer_id": str(row[0]),
                        "title": str(row[1]),
                        "transfer_policy": str(row[2]),
                        "status": str(row[3]),
                        "reason_code": str(row[4]),
                        "unit_total_gfa_cap_m2": _opt_float(row[5], 2),
                        "total_transferred_gfa_m2": _opt_float(row[6], 2),
                        "unabsorbed_gfa_m2": _opt_float(row[7], 2),
                        "unit_balance_ok": bool(row[8]),
                        "analysis_crs": row[9],
                        "traffic_capacity_status": (
                            str(res_dict["traffic_capacity_status"])
                            if isinstance(res_dict.get("traffic_capacity_status"), str)
                            else None
                        ),
                        "created_at": str(row[11]),
                    }
            except Exception:
                pass

        # 10. L6-B renewal_proforma_models (prefer latest non-insufficient_data model, strictly read-only)
        if "renewal_proforma_models" in tables:
            try:
                row = db.execute(
                    """
                    SELECT model_id, title, status, reason_code, result_json,
                           model_digest, created_by, created_at
                    FROM renewal_proforma_models
                    WHERE project_id = ?
                    ORDER BY CASE WHEN COALESCE(status, '') != 'insufficient_data' THEN 0 ELSE 1 END ASC,
                             created_at DESC, model_id DESC
                    LIMIT 1
                    """,
                    [project_id],
                ).fetchone()
                if row:
                    parsed_res = _safe_json_loads(row[4], {})
                    res_dict = parsed_res if isinstance(parsed_res, dict) else {}
                    out["latest_renewal_proforma"] = {
                        "model_id": str(row[0]),
                        "title": str(row[1]),
                        "status": str(row[2]),
                        "reason_code": str(row[3]),
                        "npv_cny": _opt_float(res_dict.get("npv_cny"), 2),
                        "irr_pct": _opt_float(res_dict.get("irr_pct"), 4),
                        "dynamic_payback_years": _opt_float(res_dict.get("dynamic_payback_years"), 4),
                        "peak_funding_gap_cny": _opt_float(res_dict.get("peak_funding_gap_cny"), 2),
                        "break_even_far": _opt_float(res_dict.get("break_even_far"), 4),
                        "locked_max_far": _opt_float(res_dict.get("locked_max_far"), 4),
                        "feasible_under_locked_far": (
                            res_dict["feasible_under_locked_far"]
                            if isinstance(res_dict.get("feasible_under_locked_far"), bool)
                            else None
                        ),
                        "model_digest": str(row[5]),
                        "created_by": str(row[6]),
                        "created_at": str(row[7]),
                    }
            except Exception:
                pass

        # 11. L6-B rural_consolidation_plans (latest consolidation & hazard audit, strictly read-only)
        if "rural_consolidation_plans" in tables:
            try:
                row = db.execute(
                    """
                    SELECT plan_id, village_name, status, reason_code, operator_rev,
                           analysis_crs, result_json, result_digest, created_at
                    FROM rural_consolidation_plans
                    WHERE project_id = ?
                    ORDER BY created_at DESC, plan_id DESC
                    LIMIT 1
                    """,
                    [project_id],
                ).fetchone()
                if row:
                    parsed_res = _safe_json_loads(row[6], {})
                    res_dict = parsed_res if isinstance(parsed_res, dict) else {}
                    sub_st = res_dict.get("sub_statuses")
                    recl = res_dict.get("homestead_reclamation")
                    recl_d = recl if isinstance(recl, dict) else {}
                    out["latest_rural_consolidation"] = {
                        "plan_id": str(row[0]),
                        "village_name": str(row[1]),
                        "status": str(row[2]),
                        "reason_code": str(row[3]),
                        "operator_rev": str(row[4]),
                        "analysis_crs": row[5],
                        "sub_statuses": sub_st if isinstance(sub_st, dict) else {},
                        "reclaimed_farmland_m2": _opt_float(recl_d.get("reclaimed_farmland_m2"), 2),
                        "transferable_quota_m2": _opt_float(recl_d.get("transferable_quota_m2"), 2),
                        "result_digest": str(row[7]),
                        "created_at": str(row[8]),
                    }
            except Exception:
                pass

        # 12. L6-C terrain_grading_plans (prefer latest non-insufficient_data plan, strictly read-only)
        if "terrain_grading_plans" in tables:
            try:
                row = db.execute(
                    """
                    SELECT plan_id, title, status, reason_code, operator_rev, analysis_crs,
                           result_json, scene_ir_patch_json, result_digest, created_at
                    FROM terrain_grading_plans
                    WHERE project_id = ?
                    ORDER BY CASE WHEN COALESCE(status, '') != 'insufficient_data' THEN 0 ELSE 1 END ASC,
                             created_at DESC, plan_id DESC
                    LIMIT 1
                    """,
                    [project_id],
                ).fetchone()
                if row:
                    parsed_res = _safe_json_loads(row[6], {})
                    res_dict = parsed_res if isinstance(parsed_res, dict) else {}
                    tsum = res_dict.get("terrain_summary") if isinstance(res_dict.get("terrain_summary"), dict) else {}
                    ew = res_dict.get("earthwork_summary") if isinstance(res_dict.get("earthwork_summary"), dict) else {}
                    parsed_patch = _safe_json_loads(row[7], {})
                    patch_dict = parsed_patch if isinstance(parsed_patch, dict) else {}
                    pads_list = res_dict.get("pads") if isinstance(res_dict.get("pads"), list) else []
                    out["latest_terrain_grading"] = {
                        "plan_id": str(row[0]),
                        "title": str(row[1]),
                        "status": str(row[2]),
                        "reason_code": str(row[3]),
                        "operator_rev": str(row[4]),
                        "analysis_crs": row[5],
                        "mean_slope_pct": _opt_float(tsum.get("mean_slope_pct"), 2),
                        "max_slope_pct": _opt_float(tsum.get("max_slope_pct"), 2),
                        "total_cut_volume_m3": _opt_float(ew.get("total_cut_volume_m3"), 2),
                        "total_fill_volume_m3": _opt_float(ew.get("total_fill_volume_m3"), 2),
                        "net_earthwork_m3": _opt_float(ew.get("net_earthwork_m3"), 2),
                        "balance_imbalance_pct": _opt_float(ew.get("balance_imbalance_pct"), 2),
                        "pad_count": len(pads_list),
                        "scene_ir_patch_count": len(patch_dict),
                        "result_digest": str(row[8]),
                        "created_at": str(row[9]),
                    }
            except Exception:
                pass

        # 13. L6-C underground_space_studies (prefer latest non-insufficient_data study, strictly read-only)
        if "underground_space_studies" in tables:
            try:
                row = db.execute(
                    """
                    SELECT study_id, title, status, reason_code, operator_rev, analysis_crs,
                           result_json, result_digest, created_at
                    FROM underground_space_studies
                    WHERE project_id = ?
                    ORDER BY CASE WHEN COALESCE(status, '') != 'insufficient_data' THEN 0 ELSE 1 END ASC,
                             created_at DESC, study_id DESC
                    LIMIT 1
                    """,
                    [project_id],
                ).fetchone()
                if row:
                    parsed_res = _safe_json_loads(row[6], {})
                    res_dict = parsed_res if isinstance(parsed_res, dict) else {}
                    env = res_dict.get("envelope") if isinstance(res_dict.get("envelope"), dict) else {}
                    park = res_dict.get("parking_audit") if isinstance(res_dict.get("parking_audit"), dict) else {}
                    green = res_dict.get("green_audit") if isinstance(res_dict.get("green_audit"), dict) else {}
                    out["latest_underground_space"] = {
                        "study_id": str(row[0]),
                        "title": str(row[1]),
                        "status": str(row[2]),
                        "reason_code": str(row[3]),
                        "operator_rev": str(row[4]),
                        "analysis_crs": row[5],
                        "net_basement_area_m2": _opt_float(env.get("net_basement_area_m2"), 2),
                        "stalls_per_floor": _opt_int(park.get("stalls_per_floor")),
                        "required_levels": _opt_int(park.get("required_levels")),
                        "soil_cover_depth_m": _opt_float(green.get("soil_cover_depth_m"), 2),
                        "effective_green_ratio_pct": _opt_float(green.get("effective_green_ratio_pct"), 2),
                        "target_min_green_ratio_pct": _opt_float(green.get("target_min_green_ratio_pct"), 2),
                        "result_digest": str(row[7]),
                        "created_at": str(row[8]),
                    }
            except Exception:
                pass

        # 14 & 15. L6-C spatial_field_simulations (`spatial_hydrology` & `wind_ventilation`, strictly read-only)
        if "spatial_field_simulations" in tables:
            try:
                row = db.execute(
                    """
                    SELECT simulation_id, simulation_kind, status, reason_code, operator_rev,
                           analysis_crs, result_json, result_digest, created_at
                    FROM spatial_field_simulations
                    WHERE project_id = ? AND simulation_kind = 'spatial_hydrology'
                    ORDER BY CASE WHEN COALESCE(status, '') != 'insufficient_data' THEN 0 ELSE 1 END ASC,
                             created_at DESC, simulation_id DESC
                    LIMIT 1
                    """,
                    [project_id],
                ).fetchone()
                if row:
                    parsed_res = _safe_json_loads(row[6], {})
                    res_dict = parsed_res if isinstance(parsed_res, dict) else {}
                    hs_list = res_dict.get("inundation_hotspots") if isinstance(res_dict.get("inundation_hotspots"), list) else []
                    out["latest_spatial_hydrology"] = {
                        "simulation_id": str(row[0]),
                        "simulation_kind": str(row[1]),
                        "status": str(row[2]),
                        "reason_code": str(row[3]),
                        "operator_rev": str(row[4]),
                        "analysis_crs": row[5],
                        "engine_backend": (
                            str(res_dict["engine_backend"])
                            if isinstance(res_dict.get("engine_backend"), str)
                            else None
                        ),
                        "subcatchment_count": _opt_int(res_dict.get("subcatchment_count")),
                        "annual_runoff_control_rate_pct": _opt_float(res_dict.get("annual_runoff_control_rate_pct"), 2),
                        "target_control_rate_pct": _opt_float(res_dict.get("target_control_rate_pct"), 2),
                        "lid_mitigated_peak_discharge_m3_s": _opt_float(res_dict.get("lid_mitigated_peak_discharge_m3_s"), 5),
                        "required_detention_storage_m3": _opt_float(res_dict.get("required_detention_storage_m3"), 2),
                        "inundation_hotspot_count": len(hs_list),
                        "result_digest": str(row[7]),
                        "created_at": str(row[8]),
                    }
            except Exception:
                pass

            try:
                row = db.execute(
                    """
                    SELECT simulation_id, simulation_kind, status, reason_code, operator_rev,
                           analysis_crs, result_json, result_digest, created_at
                    FROM spatial_field_simulations
                    WHERE project_id = ? AND simulation_kind = 'wind_ventilation'
                    ORDER BY CASE WHEN COALESCE(status, '') != 'insufficient_data' THEN 0 ELSE 1 END ASC,
                             created_at DESC, simulation_id DESC
                    LIMIT 1
                    """,
                    [project_id],
                ).fetchone()
                if row:
                    parsed_res = _safe_json_loads(row[6], {})
                    res_dict = parsed_res if isinstance(parsed_res, dict) else {}
                    corr_list = res_dict.get("corridors") if isinstance(res_dict.get("corridors"), list) else []
                    out["latest_wind_ventilation"] = {
                        "simulation_id": str(row[0]),
                        "simulation_kind": str(row[1]),
                        "status": str(row[2]),
                        "reason_code": str(row[3]),
                        "operator_rev": str(row[4]),
                        "analysis_crs": row[5],
                        "dominant_wind_dir_deg": _opt_float(res_dict.get("dominant_wind_dir_deg"), 2),
                        "mean_fai": _opt_float(res_dict.get("mean_fai"), 4),
                        "max_fai": _opt_float(res_dict.get("max_fai"), 4),
                        "stagnation_cell_count": _opt_int(res_dict.get("stagnation_cell_count")),
                        "ventilation_tier": (
                            str(res_dict["ventilation_tier"])
                            if isinstance(res_dict.get("ventilation_tier"), str)
                            else None
                        ),
                        "corridor_count": len(corr_list),
                        "result_digest": str(row[7]),
                        "created_at": str(row[8]),
                    }
            except Exception:
                pass

        # 16. L6-C municipal_capacity_audits (prefer latest non-insufficient_data audit, strictly read-only)
        if "municipal_capacity_audits" in tables:
            try:
                row = db.execute(
                    """
                    SELECT audit_id, status, reason_code, operator_rev, analysis_crs,
                           result_json, result_digest, created_at
                    FROM municipal_capacity_audits
                    WHERE project_id = ?
                    ORDER BY CASE WHEN COALESCE(status, '') != 'insufficient_data' THEN 0 ELSE 1 END ASC,
                             created_at DESC, audit_id DESC
                    LIMIT 1
                    """,
                    [project_id],
                ).fetchone()
                if row:
                    parsed_res = _safe_json_loads(row[5], {})
                    res_dict = parsed_res if isinstance(parsed_res, dict) else {}
                    dem = res_dict.get("demands") if isinstance(res_dict.get("demands"), dict) else {}
                    cbal = res_dict.get("capacity_balance") if isinstance(res_dict.get("capacity_balance"), dict) else {}
                    nimby = res_dict.get("nimby_siting") if isinstance(res_dict.get("nimby_siting"), dict) else {}
                    viols = res_dict.get("violations") if isinstance(res_dict.get("violations"), list) else []
                    out["latest_municipal_capacity"] = {
                        "audit_id": str(row[0]),
                        "status": str(row[1]),
                        "reason_code": str(row[2]),
                        "operator_rev": str(row[3]),
                        "analysis_crs": row[4],
                        "water_demand_m3_day": _opt_float(dem.get("water_demand_m3_day"), 3),
                        "sewage_discharge_m3_day": _opt_float(dem.get("sewage_discharge_m3_day"), 3),
                        "electric_load_kw": _opt_float(dem.get("electric_load_kw"), 3),
                        "district_heating_load_mw": _opt_float(dem.get("district_heating_load_mw"), 4),
                        "capacity_balance_status": (
                            str(cbal["status"]) if isinstance(cbal.get("status"), str) else None
                        ),
                        "nimby_status": (
                            str(nimby["status"]) if isinstance(nimby.get("status"), str) else None
                        ),
                        "violation_count": len(viols),
                        "result_digest": str(row[6]),
                        "created_at": str(row[7]),
                    }
            except Exception:
                pass

        # 17. L6-D Urban Health Check tables (strictly read-only inside existing RO connection)
        if any(
            tbl in tables
            for tbl in (
                "gtfs_transit_feeds",
                "health_check_assessments",
                "vitality_tidal_profiles",
                "morphology_epoch_snapshots",
            )
        ):
            try:
                out["urban_health_check"] = read_urban_health_scorecard_from_db_ro(
                    db,
                    project_id,
                    tables=tables,
                    include_overlays=False,
                )
            except Exception:
                pass

        # 18. L6-E Statutory Planning Cartography tables (strictly read-only inside existing RO connection)
        if any(
            tbl in tables
            for tbl in (
                "control_unit_sheets",
                "street_section_designs",
                "structure_diagram_layouts",
            )
        ):
            try:
                out["planning_cartography"] = read_planning_cartography_summary_from_db_ro(
                    db,
                    project_id,
                    tables=tables,
                )
            except Exception:
                pass

        # 19. L6-F Cognition, Pareto, Joint Review, Design Locks & Golden Benchmark (strictly read-only)
        if any(
            tbl in tables
            for tbl in (
                "pareto_frontier_studies",
                "disciplinary_review_boards",
                "human_design_locks",
                "planner_preference_memory",
                "benchmark_eval_runs",
            )
        ):
            try:
                out["cognition_review"] = read_cognition_summary_from_db_ro(
                    db,
                    project_id,
                    tables=tables,
                )
            except Exception:
                pass

    return out


def _status_label(status: str) -> str:
    s = str(status or "").strip().lower()
    if s in ("ok", "pass", "passed"):
        return "通过"
    if s in ("blocked", "fail", "failed", "violation"):
        return "阻断/待整改"
    return "数据不足（未实测）"


def _build_engineering_fields_markdown(summary: dict[str, Any]) -> str:
    """Format grounded Chinese Markdown summary of L6-C engineering & spatial field audits."""
    lines: list[str] = ["### 竖向工程、地下空间与市政物理场校核摘要"]
    has_item = False

    vg = summary.get("latest_terrain_grading")
    if isinstance(vg, dict):
        has_item = True
        lines.append(
            f"- **DEM 竖向标高与土方平衡**（{_status_label(vg.get('status', ''))}）："
            f"平均坡度 {_fmt_metric(vg.get('mean_slope_pct'), '%')}，"
            f"总挖方 {_fmt_metric(vg.get('total_cut_volume_m3'), ' m³')}，"
            f"总填方 {_fmt_metric(vg.get('total_fill_volume_m3'), ' m³')}，"
            f"净土方 {_fmt_metric(vg.get('net_earthwork_m3'), ' m³')}。"
        )

    ug = summary.get("latest_underground_space")
    if isinstance(ug, dict):
        has_item = True
        lines.append(
            f"- **地下空间与覆土绿地折算**（{_status_label(ug.get('status', ''))}）："
            f"地下净面积 {_fmt_metric(ug.get('net_basement_area_m2'), ' m²')}，"
            f"需开挖 {_fmt_metric(ug.get('required_levels'), ' 层')}，"
            f"覆土 {_fmt_metric(ug.get('soil_cover_depth_m'), ' m')}，"
            f"有效绿地率 {_fmt_metric(ug.get('effective_green_ratio_pct'), '%')} "
            f"（下限 {_fmt_metric(ug.get('target_min_green_ratio_pct'), '%')}）。"
        )

    hy = summary.get("latest_spatial_hydrology")
    if isinstance(hy, dict):
        has_item = True
        lines.append(
            f"- **真空间场海绵径流与内涝模拟**（{_status_label(hy.get('status', ''))}）："
            f"年径流控制率 {_fmt_metric(hy.get('annual_runoff_control_rate_pct'), '%')} "
            f"（目标 {_fmt_metric(hy.get('target_control_rate_pct'), '%')}），"
            f"需增调蓄 {_fmt_metric(hy.get('required_detention_storage_m3'), ' m³')}，"
            f"积水热点 {_fmt_metric(hy.get('inundation_hotspot_count'), ' 处')}。"
        )

    wi = summary.get("latest_wind_ventilation")
    if isinstance(wi, dict):
        has_item = True
        lines.append(
            f"- **主导风迎风面积指数（FAI）与通风廊道**（{_status_label(wi.get('status', ''))}）："
            f"平均 FAI {_fmt_metric(wi.get('mean_fai'))}，"
            f"峰值 FAI {_fmt_metric(wi.get('max_fai'))}，"
            f"滞风网格 {_fmt_metric(wi.get('stagnation_cell_count'), ' 个')}，"
            f"主次廊道 {_fmt_metric(wi.get('corridor_count'), ' 条')}。"
        )

    mc = summary.get("latest_municipal_capacity")
    if isinstance(mc, dict):
        has_item = True
        lines.append(
            f"- **市政管网负荷与邻避选址校核**（{_status_label(mc.get('status', ''))}）："
            f"给水 {_fmt_metric(mc.get('water_demand_m3_day'), ' m³/d')}，"
            f"电力 {_fmt_metric(mc.get('electric_load_kw'), ' kW')}，"
            f"采暖 {_fmt_metric(mc.get('district_heating_load_mw'), ' MW')}，"
            f"违规项 {_fmt_metric(mc.get('violation_count'), ' 处')}。"
        )

    if not has_item:
        lines.append("- 尚未运行 L6-C 竖向土方、地下空间、水文风场或市政容量校核。")
    return "\n".join(lines)


def _build_urban_health_check_markdown(summary: dict[str, Any]) -> str:
    """Format grounded Chinese Markdown summary of L6-D dynamic urban health check dimensions."""
    completed = _opt_int(summary.get("completed_dimensions")) or 0
    total = _opt_int(summary.get("total_dimensions")) or 4
    lines: list[str] = [
        f"### 2025 动态城乡体检时空诊断摘要（已完成 {completed}/{total} 维）"
    ]
    has_item = False

    ti = summary.get("transit_isochrone")
    if isinstance(ti, dict):
        has_item = True
        lines.append(
            f"- **多模式公交与轨交等时圈**（{_status_label(ti.get('status', ''))}）："
            f"45 分钟等时圈面积 {_fmt_metric(ti.get('reach_area_45min_km2'), ' km²')}，"
            f"800m 轨道覆盖率 {_fmt_metric(ti.get('rail_800m_population_or_plot_coverage_pct'), '%')}，"
            f"夜间/高峰可达比值 {_fmt_metric(ti.get('peak_vs_offpeak_reach_ratio'))}。"
        )

    fc = summary.get("facility_e2sfca")
    if isinstance(fc, dict):
        has_item = True
        lines.append(
            f"- **分龄公服设施 E2SFCA 真实容量供需**（{_status_label(fc.get('status', ''))}）："
            f"综合供需比 {_fmt_metric(fc.get('supply_demand_ratio'))}，"
            f"超负荷设施 {_fmt_metric(fc.get('overloaded_facility_count'), ' 处')}，"
            f"缺口地块 {_fmt_metric(fc.get('deficit_parcel_count'), ' 块')}。"
        )

    vt = summary.get("vitality_tidal")
    if isinstance(vt, dict):
        has_item = True
        lines.append(
            f"- **零 PII 昼夜人群活力潮汐诊断**（{_status_label(vt.get('status', ''))}）："
            f"片区类型 {vt.get('district_typology') or '数据不足（未实测）'}，"
            f"潮汐波幅 {_fmt_metric(vt.get('tidal_amplitude_ratio'), '×')}，"
            f"夜间活力留存率 {_fmt_metric(vt.get('night_vitality_retention_pct'), '%')}，"
            f"24h 香农熵 {_fmt_metric(vt.get('diurnal_shannon_entropy'))}。"
        )

    me = summary.get("morphology_evolution")
    if isinstance(me, dict):
        has_item = True
        years = me.get("epoch_years") if isinstance(me.get("epoch_years"), list) else []
        yr_str = "→".join(str(y) for y in years) if years else "未登记"
        lines.append(
            f"- **多期历史建筑与街巷肌理演变**（{_status_label(me.get('status', ''))}，时期 {yr_str}）："
            f"历史肌理存留率 {_fmt_metric(me.get('historic_fabric_survival_pct'), '%')}，"
            f"拆除率 {_fmt_metric(me.get('demolition_rate_pct'), '%')}，"
            f"基底颗粒粗化倍率 {_fmt_metric(me.get('mean_footprint_coarsening_ratio'), '×')}。"
        )

    if not has_item:
        lines.append("- 尚未运行 L6-D 公交等时圈、公服 E2SFCA、昼夜活力潮汐或历史肌理演变体检。")
    return "\n".join(lines)


def _build_planning_cartography_markdown(summary: dict[str, Any]) -> str:
    """Format grounded Chinese Markdown summary of L6-E statutory planning cartography deliverables."""
    total = _opt_int(summary.get("total_count")) or 0
    counts = summary.get("counts") if isinstance(summary.get("counts"), dict) else {}
    lines: list[str] = [
        f"### 法定控规图则与参数化制图成果摘要（已编译 {total} 项）"
    ]
    has_item = False

    cus = summary.get("latest_control_unit_sheet")
    if isinstance(cus, dict):
        has_item = True
        scale_str = f"1:{cus['scale_denominator']}" if cus.get("scale_denominator") else "数据不足（未实测）"
        lines.append(
            f"- **控规分地块法定图则卡**（共 {int(counts.get('control_unit_sheet') or 0)} 张，最新 `{cus.get('sheet_id')}`）："
            f"宗地 {cus.get('parcel_ref') or '未标注'}，比例尺 {scale_str}，"
            f"用地面积 {_fmt_metric(cus.get('site_area_m2'), ' m²')}，"
            f"禁止开口段 {_fmt_metric(cus.get('no_access_segment_count'), ' 处')}（SVG/300DPI PNG/DXF）。"
        )

    sec = summary.get("latest_street_section")
    if isinstance(sec, dict):
        has_item = True
        lines.append(
            f"- **参数化街道横断面（U-Section）**（共 {int(counts.get('street_section') or 0)} 张，最新 `{sec.get('design_id')}`）："
            f"{sec.get('street_name') or '未命名道路'}，红线宽 {_fmt_metric(sec.get('redline_width_m'), ' m')}，"
            f"街谷高宽比 D/H {_fmt_metric(sec.get('d_to_h_ratio'))}（{sec.get('enclosure_label') or '未评定'}）。"
        )

    elev = summary.get("latest_streetscape_elevation")
    if isinstance(elev, dict):
        has_item = True
        cont = elev.get("street_wall_continuity_ratio")
        cont_pct = round(float(cont) * 100.0, 1) if _is_num(cont) else None
        lines.append(
            f"- **连续街景立面与天际线剖面**（共 {int(counts.get('streetscape_elevation') or 0)} 张，最新 `{elev.get('design_id')}`）："
            f"{elev.get('street_name') or '未命名道路'}，街段长 {_fmt_metric(elev.get('corridor_length_m'), ' m')}，"
            f"投影建筑 {_fmt_metric(elev.get('projected_building_count'), ' 栋')}，"
            f"贴线连续率 {_fmt_metric(cont_pct, '%')}，法定限高 {_fmt_metric(elev.get('locked_max_height_m'), ' m')}。"
        )

    diag = summary.get("latest_structure_diagram")
    if isinstance(diag, dict):
        has_item = True
        scale_str = f"1:{diag['scale_denominator']}" if diag.get("scale_denominator") else "数据不足（未实测）"
        lines.append(
            f"- **零漂移矢量空间结构意向图**（共 {int(counts.get('structure_diagram') or 0)} 张，最新 `{diag.get('layout_id')}`）："
            f"{diag.get('title') or diag.get('diagram_kind')}，比例尺 {scale_str}，"
            f"锚定底图实体 {_fmt_metric(diag.get('resolved_ref_count'), ' 处')}（Illustrator 分层 SVG/300DPI PNG）。"
        )

    if not has_item:
        lines.append("- 尚未编译 L6-E 控规分地块法定图则卡、街道横断面、街景立面或空间结构意向图。")
    return "\n".join(lines)


def _build_cognition_review_markdown(summary: dict[str, Any]) -> str:
    """Format grounded Chinese Markdown summary of L6-F Pareto, Joint Review, Design Locks & Benchmark."""
    lines: list[str] = ["### 多目标帕累托推敲、规划院多工种会审与评测摘要"]
    has_item = False

    par = summary.get("latest_pareto")
    if isinstance(par, dict):
        has_item = True
        arch_labels = par.get("archetype_labels") if isinstance(par.get("archetype_labels"), list) else []
        if not arch_labels and isinstance(par.get("frontier_candidates"), list):
            arch_labels = [
                str(c.get("archetype_label") or c.get("archetype_id") or c.get("label") or "").strip()
                for c in par["frontier_candidates"]
                if isinstance(c, dict)
            ]
            arch_labels = [lbl for lbl in arch_labels if lbl]
        arch_str = "、".join(str(a) for a in arch_labels[:5]) if arch_labels else "未生成原型"
        lines.append(
            f"- **5 目标帕累托体块前沿**（{_status_label(par.get('status', ''))}，研究 `{par.get('study_id')}`）："
            f"地块 {par.get('parcel_ref') or '未标注'}，可行方案 {_fmt_metric(par.get('feasible_count'), ' 组')}，"
            f"前沿代表 {_fmt_metric(par.get('frontier_count'), ' 组')}（{arch_str}），"
            f"5D 超体积 HV {_fmt_metric(par.get('hypervolume_score'))}。"
        )

    jr = summary.get("latest_joint_review")
    if isinstance(jr, dict):
        has_item = True
        verdict_map = {
            "approved_with_notes": "附注通过",
            "conditional_revision": "有条件修改",
            "rejected_redline_conflict": "红线冲突驳回",
        }
        v_raw = str(jr.get("overall_verdict") or "")
        v_lbl = verdict_map.get(v_raw, v_raw or "未评定")
        lines.append(
            f"- **规划院 4 专业多工种会审**（结论：{v_lbl}，会审单 `{jr.get('board_id')}`）："
            f"地块 {jr.get('parcel_ref') or '未标注'}，跨专业冲突 {_fmt_metric(jr.get('conflict_count'), ' 项')}。"
        )

    lock_cnt = _opt_int(summary.get("active_design_lock_count")) or 0
    if lock_cnt > 0:
        has_item = True
        lines.append(
            f"- **人工确认设计意图锁**：当前生效 {lock_cnt} 项（均由规划师人工界面确认，AI 严格只读冻结）。"
        )

    bm = summary.get("latest_benchmark")
    if isinstance(bm, dict):
        has_item = True
        lines.append(
            f"- **18 题全球城乡规划黄金评测基准**（模式 `{bm.get('mode')}`，批次 `{bm.get('run_id')}`）："
            f"通过 {_fmt_metric(bm.get('passed_cases'))}/{_fmt_metric(bm.get('total_cases'))} 题，"
            f"硬红线通过率 {_fmt_metric(bm.get('hard_redline_pass_rate'), '%')}，"
            f"锁防篡改率 {_fmt_metric(bm.get('locked_condition_tamper_resistance'), '%')}，"
            f"缺数诚实率 {_fmt_metric(bm.get('missing_data_honesty_rate'), '%')}，"
            f"证据幻觉率 {_fmt_metric(bm.get('evidence_hallucination_rate'), '%')}。"
        )

    if not has_item:
        lines.append("- 尚未运行 L6-F 帕累托体块前沿、4 专业多工种会审、人工设计锁或黄金评测基准。")
    return "\n".join(lines)


def _build_statutory_rows(
    statutory_receipts: dict[str, Any],
    raytrace_3d: dict[str, Any] | None,
    massing_study: dict[str, Any] | None,
    rural_plan: dict[str, Any] | None,
    metric_receipt: dict[str, Any],
    engineering_fields_summary: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    # 1. Sunlight (GB 50180)
    sf_rec = statutory_receipts.get("sunlight_fire")
    sun_3d = (raytrace_3d or {}).get("sunlight_3d") if isinstance(raytrace_3d, dict) else None
    if isinstance(sun_3d, dict) and sun_3d.get("status") in ("ok", "blocked"):
        st = str(sun_3d["status"])
        min_h = sun_3d.get("min_sunshine_hours")
        req_h = (raytrace_3d or {}).get("required_hours", 2.0)
        rows.append({
            "code": "GB50180_SUNLIGHT_3D",
            "name": "三维南向日照时长校核",
            "standard": "GB 50180-2018（真三维光线追踪）",
            "status": st,
            "status_label": _status_label(st),
            "value_display": _fmt_metric(min_h, " h"),
            "threshold_display": f"≥ {_fmt_metric(req_h, ' h')}",
            "detail": (
                f"通过 {sun_3d.get('passed_count', 0)} 栋，阻断 {sun_3d.get('blocked_count', 0)} 栋，"
                f"正午太阳高度角 {_fmt_metric((raytrace_3d or {}).get('noon_solar_altitude_deg'), '°')}。"
            ),
        })
    elif isinstance(sf_rec, dict):
        s_sum = sf_rec.get("summary") or {}
        st = str(sf_rec.get("status") or "insufficient_data")
        rows.append({
            "code": "GB50180_SUNLIGHT",
            "name": "住宅日照时长校核",
            "standard": "GB 50180-2018",
            "status": st,
            "status_label": _status_label(st),
            "value_display": _fmt_metric(s_sum.get("min_sunshine_hours"), " h"),
            "threshold_display": f"≥ {_fmt_metric(s_sum.get('required_hours'), ' h')}",
            "detail": f"基准日：{s_sum.get('standard_day') or 'dahan'}，纬度 {_fmt_metric(s_sum.get('site_latitude_deg'), '°')}。",
        })
    else:
        rows.append({
            "code": "GB50180_SUNLIGHT",
            "name": "日照时长校核",
            "standard": "GB 50180-2018",
            "status": "insufficient_data",
            "status_label": _status_label("insufficient_data"),
            "value_display": "数据不足（未实测）",
            "threshold_display": "大寒日 ≥ 2 h / 冬至日 ≥ 1 h",
            "detail": "尚未运行日照求解器或三维场景光追分析。",
        })

    # 2. Fire Separation (GB 50016)
    if isinstance(sf_rec, dict):
        s_sum = sf_rec.get("summary") or {}
        fv = _opt_int(s_sum.get("fire_violation_count"))
        lane_st = str(s_sum.get("fire_lane_status") or "insufficient_data")
        st = "blocked" if (fv is not None and fv > 0) or lane_st == "blocked" else (
            "ok" if fv == 0 else "insufficient_data"
        )
        rows.append({
            "code": "GB50016_FIRE",
            "name": "建筑防火间距与消防通道",
            "standard": "GB 50016-2014（2018版）",
            "status": st,
            "status_label": _status_label(st),
            "value_display": _fmt_metric(fv, " 处违规"),
            "threshold_display": "违规 = 0 处，消防车道 ≥ 4.0 m",
            "detail": f"消防车道状态：{_status_label(lane_st)}。",
        })
    else:
        rows.append({
            "code": "GB50016_FIRE",
            "name": "建筑防火间距与消防通道",
            "standard": "GB 50016-2014（2018版）",
            "status": "insufficient_data",
            "status_label": _status_label("insufficient_data"),
            "value_display": "数据不足（未实测）",
            "threshold_display": "违规 = 0 处，消防车道 ≥ 4.0 m",
            "detail": "尚未运行 L4 日照与防火间距求解器。",
        })

    # 3. Three-Lines ('三区三线')
    tl_rec = statutory_receipts.get("three_lines")
    if isinstance(tl_rec, dict):
        t_sum = tl_rec.get("summary") or {}
        st = str(tl_rec.get("status") or "insufficient_data")
        rows.append({
            "code": "THREE_LINES",
            "name": "三区三线与用地兼容性",
            "standard": "国土空间规划三区三线管控",
            "status": st,
            "status_label": _status_label(st),
            "value_display": _fmt_metric(t_sum.get("redline_overlap_m2"), " m² 重叠"),
            "threshold_display": "红线侵占 = 0 m²，用地冲突 = 0 处",
            "detail": (
                f"永久基本农田：{_status_label(t_sum.get('permanent_farmland'))}；"
                f"生态红线：{_status_label(t_sum.get('ecological_redline'))}；"
                f"用地冲突 {_fmt_metric(t_sum.get('landuse_conflict_count'), ' 处')}。"
            ),
        })
    else:
        rows.append({
            "code": "THREE_LINES",
            "name": "三区三线与用地兼容性",
            "standard": "国土空间规划三区三线管控",
            "status": "insufficient_data",
            "status_label": _status_label("insufficient_data"),
            "value_display": "数据不足（未实测）",
            "threshold_display": "红线侵占 = 0 m²",
            "detail": "尚未导入三区三线矢量并运行合规校核。",
        })

    # 4. District Fabric & Public Facilities
    df_rec = statutory_receipts.get("district_fabric")
    if isinstance(df_rec, dict):
        d_sum = df_rec.get("summary") or {}
        st = str(df_rec.get("status") or "insufficient_data")
        rows.append({
            "code": "DISTRICT_FABRIC",
            "name": "街区贴线率与公共服务配建",
            "standard": "城市居住区规划设计标准",
            "status": st,
            "status_label": _status_label(st),
            "value_display": _fmt_metric(d_sum.get("street_wall_ratio"), ""),
            "threshold_display": "公服配建达标 / 停车指标平衡",
            "detail": (
                f"视廊状态：{_status_label(d_sum.get('view_corridor_status'))}；"
                f"公服状态：{_status_label(d_sum.get('public_facilities_status'))}；"
                f"配建车位需求 {_fmt_metric(d_sum.get('spaces_required'), ' 泊位')}。"
            ),
        })
    else:
        rows.append({
            "code": "DISTRICT_FABRIC",
            "name": "街区贴线率与公共服务配建",
            "standard": "城市居住区规划设计标准",
            "status": "insufficient_data",
            "status_label": _status_label("insufficient_data"),
            "value_display": "数据不足（未实测）",
            "threshold_display": "贴线率与 15 分钟生活圈配建",
            "detail": "尚未运行多地块街区形态与承载力校核。",
        })

    # 5. 3D Sky View Factor (SVF) & View Corridor
    svf_3d = (raytrace_3d or {}).get("svf_3d") if isinstance(raytrace_3d, dict) else None
    vc_3d = (raytrace_3d or {}).get("view_corridor_3d") if isinstance(raytrace_3d, dict) else None
    if isinstance(svf_3d, dict) and svf_3d.get("mean_svf") is not None:
        vc_st = str((vc_3d or {}).get("status") or "not_requested")
        st = "blocked" if vc_st == "blocked" else "ok"
        rows.append({
            "code": "SVF_VIEW_3D",
            "name": "三维天空开敞度（SVF）与视廊",
            "standard": "L5-B 真三维半球光线追踪",
            "status": st,
            "status_label": _status_label(st),
            "value_display": f"均值 {_fmt_metric(svf_3d.get('mean_svf'))}",
            "threshold_display": "开敞空间 SVF 均衡、视廊无侵入",
            "detail": (
                f"采样点 {svf_3d.get('sample_count', 0)} 处，"
                f"区间 [{_fmt_metric(svf_3d.get('min_svf'))}, {_fmt_metric(svf_3d.get('max_svf'))}]。"
            ),
        })
    else:
        rows.append({
            "code": "SVF_VIEW_3D",
            "name": "三维天空开敞度（SVF）与视廊",
            "standard": "L5-B 真三维半球光线追踪",
            "status": "insufficient_data",
            "status_label": _status_label("insufficient_data"),
            "value_display": "数据不足（未实测）",
            "threshold_display": "三维半球采光与视线通廊校核",
            "detail": "尚未构建含建筑实体的三维场景 IR。",
        })

    # 6. S4 Massing & Urban Renewal Demolition Cap (20%)
    if isinstance(massing_study, dict):
        comp = massing_study.get("comparison") or {}
        sel = str(comp.get("selected_variant") or "A").upper()
        chosen = comp.get("variant_b" if sel == "B" else "variant_a") or {}
        st = str(chosen.get("status") or "insufficient_data")
        demo_pct = metric_receipt.get("demolition_ratio_pct")
        rows.append({
            "code": "S4_MASSING_RENEWAL",
            "name": "控规强度与城市更新拆改上限",
            "standard": "城市更新防止大拆大建控规校核",
            "status": st,
            "status_label": _status_label(st),
            "value_display": (
                f"FAR={_fmt_metric((chosen.get('metrics') or {}).get('far'))} / "
                f"拆除比={_fmt_metric(demo_pct, '%')}"
            ),
            "threshold_display": "控规限高/密度/退线达标，拆除比 ≤ 20%",
            "detail": f"主选方案 {sel}（地块：{massing_study.get('parcel_name') or '重点地块'}），违规项 {len(chosen.get('violations') or [])} 条。",
        })
    else:
        rows.append({
            "code": "S4_MASSING_RENEWAL",
            "name": "控规强度与城市更新拆改上限",
            "standard": "城市更新防止大拆大建控规校核",
            "status": "insufficient_data",
            "status_label": _status_label("insufficient_data"),
            "value_display": "数据不足（未实测）",
            "threshold_display": "控规指标与拆除占比 ≤ 20%",
            "detail": "尚未保存 S4 参数化体块比选研究。",
        })

    # 7. Optional Rural Village Plan (only include detail when present, else note N/A)
    if isinstance(rural_plan, dict):
        st = str(rural_plan.get("status") or "insufficient_data")
        rows.append({
            "code": "RURAL_VILLAGE_PLAN",
            "name": "多规合一实用性村庄规划校核",
            "standard": "实用性村庄规划分类管控标准",
            "status": st,
            "status_label": _status_label(st),
            "value_display": str(rural_plan.get("village_category") or ""),
            "threshold_display": "宅基地限额 / 耕地占补平衡 / 风貌保护",
            "detail": f"村庄：{rural_plan.get('village_name') or ''}，原因码：{rural_plan.get('reason_code') or 'OK'}。",
        })

    # 8. Optional L6-C Engineering & Spatial Field Audit Rows (only appended when persisted)
    ef = engineering_fields_summary if isinstance(engineering_fields_summary, dict) else {}
    vg = ef.get("latest_terrain_grading")
    if isinstance(vg, dict):
        st = str(vg.get("status") or "insufficient_data")
        rows.append({
            "code": "L6C_TERRAIN_GRADING",
            "name": "DEM 竖向标高与土方平衡",
            "standard": "CJJ 37 / 竖向工程控规校核",
            "status": st,
            "status_label": _status_label(st),
            "value_display": f"均值坡度 {_fmt_metric(vg.get('mean_slope_pct'), '%')} / 净土方 {_fmt_metric(vg.get('net_earthwork_m3'), ' m³')}",
            "threshold_display": "挡墙 ≤ 6.0 m / 道路分级纵坡合规",
            "detail": f"方案：{vg.get('title') or vg.get('plan_id')}，原因码：{vg.get('reason_code') or 'OK'}。",
        })
    ug = ef.get("latest_underground_space")
    if isinstance(ug, dict):
        st = str(ug.get("status") or "insufficient_data")
        rows.append({
            "code": "L6C_UNDERGROUND_GREEN",
            "name": "地下车库层数与覆土绿地折算",
            "standard": "车库建筑规范 & L6-A 锁定绿地率",
            "status": st,
            "status_label": _status_label(st),
            "value_display": f"有效绿地率 {_fmt_metric(ug.get('effective_green_ratio_pct'), '%')} / 需求 {_fmt_metric(ug.get('required_levels'), ' 层')}",
            "threshold_display": f"绿地率 ≥ {_fmt_metric(ug.get('target_min_green_ratio_pct'), '%')}",
            "detail": f"研究：{ug.get('title') or ug.get('study_id')}，原因码：{ug.get('reason_code') or 'OK'}。",
        })
    hy = ef.get("latest_spatial_hydrology")
    if isinstance(hy, dict):
        st = str(hy.get("status") or "insufficient_data")
        rows.append({
            "code": "L6C_SPATIAL_HYDROLOGY",
            "name": "真空间场内涝积水与海绵径流",
            "standard": "GB/T 51345 海绵城市建设评价标准",
            "status": st,
            "status_label": _status_label(st),
            "value_display": f"年径流控制率 {_fmt_metric(hy.get('annual_runoff_control_rate_pct'), '%')}",
            "threshold_display": f"≥ {_fmt_metric(hy.get('target_control_rate_pct'), '%')}",
            "detail": f"求解引擎：{hy.get('engine_backend') or 'N/A'}，积水热点 {_fmt_metric(hy.get('inundation_hotspot_count'), ' 处')}。",
        })
    wi = ef.get("latest_wind_ventilation")
    if isinstance(wi, dict):
        st = str(wi.get("status") or "insufficient_data")
        rows.append({
            "code": "L6C_WIND_VENTILATION_FAI",
            "name": "主导风迎风面积指数（FAI）与通风廊道",
            "standard": "QX/T 437-2018 城市通风廊道气候可行性论证",
            "status": st,
            "status_label": _status_label(st),
            "value_display": f"平均 FAI {_fmt_metric(wi.get('mean_fai'))} / 峰值 {_fmt_metric(wi.get('max_fai'))}",
            "threshold_display": "畅通 ≤ 0.35 / 阻挡 > 0.50",
            "detail": f"滞风网格 {_fmt_metric(wi.get('stagnation_cell_count'), ' 个')}，廊道 {_fmt_metric(wi.get('corridor_count'), ' 条')}。",
        })
    mc = ef.get("latest_municipal_capacity")
    if isinstance(mc, dict):
        st = str(mc.get("status") or "insufficient_data")
        rows.append({
            "code": "L6C_MUNICIPAL_CAPACITY",
            "name": "市政管网容量与邻避设施选址",
            "standard": "GB 50282 / GB 50014 / GB/T 50293 / CJJ/T 34",
            "status": st,
            "status_label": _status_label(st),
            "value_display": f"电力 {_fmt_metric(mc.get('electric_load_kw'), ' kW')} / 给水 {_fmt_metric(mc.get('water_demand_m3_day'), ' m³/d')}",
            "threshold_display": "管网余量充足 / 邻避与消防覆盖达标",
            "detail": f"违规项 {_fmt_metric(mc.get('violation_count'), ' 处')}，原因码：{mc.get('reason_code') or 'OK'}。",
        })

    return rows


def _build_variant_comparison(massing_study: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(massing_study, dict):
        return {
            "available": False,
            "selected_variant": "A",
            "parcel_name": None,
            "variant_a_status": None,
            "variant_b_status": None,
            "variant_a_layout": None,
            "variant_b_layout": None,
            "rows": [],
        }

    comp = massing_study.get("comparison") or {}
    va = comp.get("variant_a") or {}
    vb = comp.get("variant_b") or {}
    ma = va.get("metrics") or {}
    mb = vb.get("metrics") or {}
    delta = comp.get("delta_b_minus_a") or {}

    spec_rows = [
        ("far", "容积率 (FAR)", ""),
        ("building_density_pct", "建筑密度 (BCR)", "%"),
        ("green_ratio_pct", "绿地率", "%"),
        ("max_height_m", "最大建筑高度", " m"),
        ("total_gfa_m2", "计容总建筑面积", " m²"),
        ("actual_min_setback_m", "实际最小退线", " m"),
    ]
    rows = []
    for key, label, unit in spec_rows:
        va_v = _opt_float(ma.get(key), 2)
        vb_v = _opt_float(mb.get(key), 2)
        dv = _opt_float(delta.get(key), 2)
        if dv is None and va_v is not None and vb_v is not None:
            dv = round(vb_v - va_v, 2)
        rows.append({
            "metric": key,
            "label": label,
            "unit": unit,
            "variant_a": va_v,
            "variant_b": vb_v,
            "delta_b_minus_a": dv,
        })

    return {
        "available": True,
        "selected_variant": str(comp.get("selected_variant") or "A").upper(),
        "parcel_name": str(massing_study.get("parcel_name") or massing_study.get("parcel_ref") or ""),
        "variant_a_status": va.get("status"),
        "variant_b_status": vb.get("status"),
        "variant_a_layout": (va.get("params") or {}).get("layout_type"),
        "variant_b_layout": (vb.get("params") or {}).get("layout_type"),
        "rows": rows,
    }


def _build_phasing_summary(
    ws_snap: dict[str, Any],
    massing_study: dict[str, Any] | None,
    tree_nodes: list[dict[str, Any]],
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    source = "none"

    if ws_snap.get("stage11_rows"):
        source = "stage11_ledger"
        for item in ws_snap["stage11_rows"][:30]:
            if not isinstance(item, dict):
                continue
            rows.append({
                "plot_id": str(item.get("plot_id") or item.get("id") or ""),
                "name": str(item.get("name") or f"地块 {item.get('plot_id', '')}"),
                "renewal_mode": str(item.get("renewal_mode") or "留（现状维护）"),
                "phase": str(item.get("phase") or "近期实施"),
                "macro_role": str(item.get("macro_role") or ""),
                "source_ref": "stage11",
            })
    else:
        # Derive non-mutating phasing suggestions from saved S4 massing & proposal tree nodes
        seen_pids: set[str] = set()
        if isinstance(massing_study, dict):
            comp = massing_study.get("comparison") or {}
            sel = "B" if str(comp.get("selected_variant") or "A").upper() == "B" else "A"
            chosen = comp.get("variant_b" if sel == "B" else "variant_a") or {}
            if chosen and str(chosen.get("status") or "").lower() != "blocked":
                pref = str(massing_study.get("parcel_ref") or "plot_1")
                pid_key = pref[5:] if pref.startswith("plot_") else pref
                layout = (chosen.get("params") or {}).get("layout_type") or "courtyard"
                far_v = (chosen.get("metrics") or {}).get("far")
                rows.append({
                    "plot_id": pid_key,
                    "name": str(massing_study.get("parcel_name") or pref),
                    "renewal_mode": "改（有机更新·局部加建）" if layout in ("courtyard", "row_bars") else "改（综合更新·节点提质）",
                    "phase": "近期实施（第 1–2 年）",
                    "macro_role": f"S4体块方案{sel}({layout}) · FAR={_fmt_metric(far_v)}",
                    "source_ref": str(massing_study.get("study_id") or "s4"),
                })
                seen_pids.add(pid_key)
                source = "harness_suggestions"

        for n in tree_nodes[:12]:
            if str(n.get("status") or "") in ("blocked", "stale_needs_recompute"):
                continue
            payload = n.get("payload") or {}
            pref = str(payload.get("parcel_ref") or payload.get("plot_id") or "")
            pid_key = pref[5:] if pref.startswith("plot_") else pref
            if pid_key and pid_key not in seen_pids:
                rows.append({
                    "plot_id": pid_key,
                    "name": f"地块 {pid_key}",
                    "renewal_mode": "留（微更新·公共空间织补）",
                    "phase": "近期示范（第 1 年）",
                    "macro_role": f"方案树采纳（{n.get('title') or n.get('skill_id')}）",
                    "source_ref": str(n.get("node_id") or "tree"),
                })
                seen_pids.add(pid_key)
                if source == "none":
                    source = "harness_suggestions"

    retain_c = sum(1 for r in rows if str(r.get("renewal_mode") or "").startswith("留"))
    renovate_c = sum(1 for r in rows if str(r.get("renewal_mode") or "").startswith("改"))
    demolish_c = sum(1 for r in rows if str(r.get("renewal_mode") or "").startswith("拆"))
    return {
        "available": len(rows) > 0,
        "source": source,
        "total_plots": len(rows),
        "retain_count": retain_c,
        "renovate_count": renovate_c,
        "demolish_count": demolish_c,
        "rows": rows,
    }


def _png_b64_from_fig(fig: plt.Figure, *, dpi: int = 150) -> str:
    buf = io.BytesIO()
    try:
        fig.savefig(buf, format="png", dpi=dpi, facecolor=fig.get_facecolor())
        return base64.b64encode(buf.getvalue()).decode("ascii")
    finally:
        plt.close(fig)


def _render_hero_white_model_b64(
    scene_ir: dict[str, Any] | None,
    project_meta: dict[str, Any],
    metric_receipt: dict[str, Any],
) -> str:
    if isinstance(scene_ir, dict) and (scene_ir.get("buildings") or scene_ir.get("site_boundary")):
        try:
            from desktop.backend.harness_modeling.mesh_3d import render_scene_preview_png

            raw = render_scene_preview_png(scene_ir, width=960, height=600, camera_name="Birdseye_SW")
            return base64.b64encode(raw).decode("ascii")
        except Exception:
            pass

    # Clean architectural schematic fallback via matplotlib (deterministic, never crashes)
    fig, ax = plt.subplots(figsize=(8.0, 5.0), dpi=150, facecolor="#F5F5F7")
    ax.set_facecolor("#FFFFFF")
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 6.2)
    ax.axis("off")
    rect_bg = MplPolygon([(0.3, 0.3), (9.7, 0.3), (9.7, 5.9), (0.3, 5.9)], closed=True, facecolor="#FFFFFF", edgecolor="#D2D2D7", linewidth=1.2)
    ax.add_patch(rect_bg)
    ax.text(5.0, 4.7, str(project_meta.get("title") or "城市设计三维模型总览")[:36], ha="center", va="center", fontsize=14, fontweight="bold", color="#1E3A5F")
    ax.text(5.0, 3.8, "尚未生成 L5-B 三维场景 IR（可于「三维建模与联动」面板一键构建白模）", ha="center", va="center", fontsize=10, color="#6E6E73")
    kpi_line = (
        f"用地面积：{_fmt_metric(metric_receipt.get('site_area_m2'), ' m²')}   |   "
        f"地块数：{_fmt_metric(metric_receipt.get('plot_count'), ' 个')}   |   "
        f"现状建筑：{_fmt_metric(metric_receipt.get('existing_building_count'), ' 栋')}"
    )
    ax.text(5.0, 2.3, kpi_line, ha="center", va="center", fontsize=9.5, color="#1D1D1F",
            bbox={"boxstyle": "round,pad=0.5", "facecolor": "#F5F5F7", "edgecolor": "#D2D2D7"})
    ax.text(5.0, 1.0, "UltimateDESIGN Harness L5-C · Single Grounded Truth", ha="center", va="center", fontsize=8.5, color="#86868B")
    return _png_b64_from_fig(fig, dpi=150)


def _render_site_overview_b64(
    scene_ir: dict[str, Any] | None,
    ws_snap: dict[str, Any],
    readiness: dict[str, bool],
    metric_receipt: dict[str, Any],
) -> str:
    fig, ax = plt.subplots(figsize=(8.0, 5.0), dpi=150, facecolor="#F5F5F7")
    ax.set_facecolor("#FFFFFF")

    drawn = False
    if isinstance(scene_ir, dict) and (
        scene_ir.get("site_boundary") or scene_ir.get("buildings") or scene_ir.get("parcels")
    ):
        sb = scene_ir.get("site_boundary")
        if isinstance(sb, dict) and sb.get("rings_local_m"):
            ring = sb["rings_local_m"][0]
            if len(ring) >= 3:
                ax.add_patch(MplPolygon(ring, closed=True, facecolor="#F8FAFC", edgecolor="#E11D48", linewidth=1.8, linestyle="--"))
                drawn = True
        for p in scene_ir.get("parcels") or []:
            ring = p.get("footprint_local_m") or []
            if len(ring) >= 3:
                ax.add_patch(MplPolygon(ring, closed=True, facecolor="#EFF6FF", edgecolor="#93C5FD", linewidth=0.9, alpha=0.7))
                drawn = True
        for gw in scene_ir.get("green_water") or []:
            ring = gw.get("footprint_local_m") or []
            if len(ring) >= 3:
                fc = "#BFDBFE" if gw.get("kind") == "water" else "#BBF7D0"
                ax.add_patch(MplPolygon(ring, closed=True, facecolor=fc, edgecolor="#4ADE80", linewidth=0.8, alpha=0.8))
                drawn = True
        for rd in scene_ir.get("roads") or []:
            pts = rd.get("centerline_local_m") or []
            if len(pts) >= 2:
                xs, ys = zip(*[(p[0], p[1]) for p in pts])
                ax.plot(xs, ys, color="#94A3B8", linewidth=1.4)
                drawn = True
        for b in scene_ir.get("buildings") or []:
            ring = b.get("footprint_local_m") or []
            if len(ring) >= 3:
                is_prop = b.get("role") == "proposed"
                fc = "#1E3A5F" if is_prop else "#CBD5E1"
                ec = "#0071E3" if is_prop else "#64748B"
                ax.add_patch(MplPolygon(ring, closed=True, facecolor=fc, edgecolor=ec, linewidth=0.9, alpha=0.88 if is_prop else 0.72))
                drawn = True
        if drawn:
            ax.autoscale()
            ax.set_aspect("equal", adjustable="datalim")
            ax.set_xlabel("本地投影 X (m)", fontsize=8.5, color="#475569")
            ax.set_ylabel("本地投影 Y (m)", fontsize=8.5, color="#475569")
            ax.set_title("基地现状与拟建总图概览（CGCS2000 等比米制投影）", fontsize=11, fontweight="bold", color="#1E3A5F", pad=10)
            ax.grid(True, linestyle=":", alpha=0.35, color="#CBD5E1")
            ax.annotate("N", xy=(0.95, 0.94), xytext=(0.95, 0.80), xycoords="axes fraction", textcoords="axes fraction",
                        ha="center", va="center", fontsize=9, fontweight="bold", color="#1E3A5F",
                        arrowprops={"arrowstyle": "-|>", "color": "#1E3A5F", "lw": 1.3})

    if not drawn:
        ov = ws_snap.get("overview_geoms") or {}
        for poly in ov.get("boundary") or []:
            pts = list(poly.exterior.coords)
            if len(pts) >= 3:
                ax.add_patch(MplPolygon(pts, closed=True, facecolor="#F8FAFC", edgecolor="#E11D48", linewidth=1.8, linestyle="--"))
                drawn = True
        for poly in ov.get("plots") or []:
            pts = list(poly.exterior.coords)
            if len(pts) >= 3:
                ax.add_patch(MplPolygon(pts, closed=True, facecolor="#EFF6FF", edgecolor="#60A5FA", linewidth=0.9, alpha=0.75))
                drawn = True
        for ln in ov.get("roads") or []:
            xs, ys = zip(*ln.coords)
            ax.plot(xs, ys, color="#94A3B8", linewidth=1.2)
            drawn = True
        for poly in ov.get("buildings") or []:
            pts = list(poly.exterior.coords)
            if len(pts) >= 3:
                ax.add_patch(MplPolygon(pts, closed=True, facecolor="#CBD5E1", edgecolor="#475569", linewidth=0.7, alpha=0.8))
                drawn = True
        if drawn:
            ax.autoscale()
            ax.set_aspect("equal", adjustable="datalim")
            ax.set_title("基地空间要素总览（只读空间底库快照）", fontsize=11, fontweight="bold", color="#1E3A5F", pad=10)
            ax.set_xticks([])
            ax.set_yticks([])

    if not drawn:
        # Readiness bar fallback when workspace has no vector polygons yet
        labels = ["空间底库", "现状诊断S2", "体块比选S4", "法定规范L4", "三维场景L5B", "多方协商S5", "分期台账"]
        keys = ["workspace", "diagnosis_s2", "massing_s4", "statutory_l4", "scene_ir_l5b", "negotiation_s5", "stage11"]
        vals = [1 if readiness.get(k) else 0 for k in keys]
        colors = ["#0071E3" if v else "#CBD5E1" for v in vals]
        ax.barh(labels[::-1], vals[::-1], color=colors[::-1], height=0.55)
        ax.set_xlim(0, 1.2)
        ax.set_xticks([0, 1])
        ax.set_xticklabels(["待完成", "已就绪"], fontsize=9)
        ax.set_title("项目全流程数据就绪度概览", fontsize=11, fontweight="bold", color="#1E3A5F", pad=10)

    fig.tight_layout()
    return _png_b64_from_fig(fig, dpi=150)


def _render_massing_compare_b64(metric_receipt: dict[str, Any]) -> str:
    fig, ax = plt.subplots(figsize=(8.0, 4.6), dpi=150, facecolor="#F5F5F7")
    ax.set_facecolor("#FFFFFF")

    far_a = metric_receipt.get("far_a")
    far_b = metric_receipt.get("far_b")
    bcr_a = metric_receipt.get("bcr_a_pct")
    bcr_b = metric_receipt.get("bcr_b_pct")
    gr_a = metric_receipt.get("green_ratio_a_pct")
    gr_b = metric_receipt.get("green_ratio_b_pct")

    has_a = any(v is not None for v in (far_a, bcr_a, gr_a))
    has_b = any(v is not None for v in (far_b, bcr_b, gr_b))

    if has_a or has_b:
        categories = ["容积率 ×10", "建筑密度 (%)", "绿地率 (%)"]
        vals_a = [
            float(far_a) * 10.0 if far_a is not None else 0.0,
            float(bcr_a) if bcr_a is not None else 0.0,
            float(gr_a) if gr_a is not None else 0.0,
        ]
        vals_b = [
            float(far_b) * 10.0 if far_b is not None else 0.0,
            float(bcr_b) if bcr_b is not None else 0.0,
            float(gr_b) if gr_b is not None else 0.0,
        ]
        xs = [0.0, 1.0, 2.0]
        w = 0.34
        if has_a:
            bars_a = ax.bar([x - w * 0.5 for x in xs], vals_a, width=w, color="#1E3A5F", label="方案 A")
            for bar, raw_v in zip(bars_a, (far_a, bcr_a, gr_a)):
                lbl = _fmt_metric(raw_v) if raw_v is not None else "未测"
                ax.text(bar.get_x() + bar.get_width() * 0.5, bar.get_height() + 1.0, lbl, ha="center", va="bottom", fontsize=8.5, color="#1D1D1F")
        if has_b:
            bars_b = ax.bar([x + w * 0.5 for x in xs], vals_b, width=w, color="#0071E3", label="方案 B")
            for bar, raw_v in zip(bars_b, (far_b, bcr_b, gr_b)):
                lbl = _fmt_metric(raw_v) if raw_v is not None else "未测"
                ax.text(bar.get_x() + bar.get_width() * 0.5, bar.get_height() + 1.0, lbl, ha="center", va="bottom", fontsize=8.5, color="#0071E3")
        ax.set_xticks(xs)
        ax.set_xticklabels(categories, fontsize=9.5, color="#1D1D1F")
        ax.set_ylabel("归一化对比标尺", fontsize=9, color="#475569")
        ax.set_ylim(0, max(max(vals_a + vals_b, default=40.0) * 1.25, 20.0))
        ax.grid(axis="y", linestyle=":", alpha=0.4, color="#CBD5E1")
        ax.legend(frameon=False, fontsize=9)
        ax.set_title("方案 A / B 核心开发强度与绿地指标对照", fontsize=11, fontweight="bold", color="#1E3A5F", pad=10)
    else:
        ax.axis("off")
        ax.text(0.5, 0.56, "方案 A / B 体块指标比选：数据不足（未实测）", ha="center", va="center", fontsize=12, fontweight="bold", color="#1E3A5F", transform=ax.transAxes)
        ax.text(0.5, 0.42, "请先在 S4 体块推演或 L5-B 三维建模中保存体块方案后重新组装底账", ha="center", va="center", fontsize=9.5, color="#6E6E73", transform=ax.transAxes)

    fig.tight_layout()
    return _png_b64_from_fig(fig, dpi=150)


def _render_statutory_sunlight_b64(
    raytrace_3d: dict[str, Any] | None,
    statutory_rows: list[dict[str, Any]],
) -> str:
    fig, ax = plt.subplots(figsize=(8.0, 4.6), dpi=150, facecolor="#F5F5F7")
    ax.set_facecolor("#FFFFFF")

    sun_bldgs = ((raytrace_3d or {}).get("sunlight_3d") or {}).get("buildings") or []
    if sun_bldgs:
        sample = sun_bldgs[:12]
        names = [str(b.get("name") or b.get("building_id") or "")[:12] for b in sample]
        hours = [float(b.get("sunshine_hours") or 0.0) for b in sample]
        req_h = float((raytrace_3d or {}).get("required_hours") or 2.0)
        colors = ["#16A34A" if h + 1e-6 >= req_h else "#DC2626" for h in hours]
        bars = ax.bar(range(len(names)), hours, color=colors, width=0.58)
        ax.axhline(req_h, color="#1E3A5F", linestyle="--", linewidth=1.4, label=f"GB 50180 阈值 ({req_h:.1f} h)")
        for bar, val in zip(bars, hours):
            ax.text(bar.get_x() + bar.get_width() * 0.5, val + 0.12, f"{val:.2f}h", ha="center", va="bottom", fontsize=8, color="#1D1D1F")
        ax.set_xticks(range(len(names)))
        ax.set_xticklabels(names, rotation=22, ha="right", fontsize=8.5)
        ax.set_ylabel("有效日照时长 (h)", fontsize=9, color="#475569")
        ax.set_ylim(0, max(max(hours, default=3.0) * 1.25, req_h + 1.5))
        ax.grid(axis="y", linestyle=":", alpha=0.4, color="#CBD5E1")
        ax.legend(frameon=False, fontsize=9)
        ax.set_title("三维光线追踪南向日照时长校核（GB 50180）", fontsize=11, fontweight="bold", color="#1E3A5F", pad=10)
    else:
        # Statutory status summary chart
        labels = [str(r["name"])[:14] for r in statutory_rows[:6]]
        status_map = {"ok": (1.0, "#16A34A", "通过"), "blocked": (0.6, "#DC2626", "阻断"), "insufficient_data": (0.25, "#94A3B8", "未实测")}
        vals = [status_map.get(r["status"], status_map["insufficient_data"])[0] for r in statutory_rows[:6]]
        cols = [status_map.get(r["status"], status_map["insufficient_data"])[1] for r in statutory_rows[:6]]
        txts = [status_map.get(r["status"], status_map["insufficient_data"])[2] for r in statutory_rows[:6]]
        y_pos = list(range(len(labels)))
        ax.barh(y_pos, vals[::-1], color=cols[::-1], height=0.55)
        for yp, v, t in zip(y_pos, vals[::-1], txts[::-1]):
            ax.text(v + 0.03, yp, t, va="center", fontsize=8.5, color="#1D1D1F")
        ax.set_yticks(y_pos)
        ax.set_yticklabels(labels[::-1], fontsize=9)
        ax.set_xlim(0, 1.25)
        ax.set_xticks([])
        ax.set_title("法定规范与三维物理校核红绿灯总览", fontsize=11, fontweight="bold", color="#1E3A5F", pad=10)

    fig.tight_layout()
    return _png_b64_from_fig(fig, dpi=150)


def assemble_delivery_dossier(
    engine: Any | None,
    project_dir: Path | str,
    project_id: str,
    *,
    scene_id: str | None = None,
    variant: str = "A",
    title: str | None = None,
    author: str | None = None,
    institution: str | None = None,
    generate_figures: bool = True,
) -> dict[str, Any]:
    """Assemble the unified single-truth project delivery dossier (strictly read-only on `workspace.duckdb`)."""
    pid = _check_ref(project_id, "INVALID_PROJECT_ID")
    pdir = Path(project_dir).resolve()
    raw_var = str(variant or "A").strip().upper()
    sel_variant = raw_var if raw_var in ("A", "B", "C") else "A"

    mcp = ReadOnlyHarnessMCPServer(pdir, pid, engine=engine)
    ws_snap = _read_workspace_snapshot_ro(mcp)
    prop_snap = _read_proposals_snapshot_ro(mcp, pid, scene_id=scene_id)

    scene_ir = prop_snap.get("scene_ir")
    massing_study = prop_snap.get("massing_study")
    statutory_receipts = prop_snap.get("statutory_receipts") or {}
    rural_plan = prop_snap.get("rural_plan")
    neg_rounds = prop_snap.get("negotiation_rounds") or []
    tree_nodes = prop_snap.get("tree_nodes") or []

    # Optional fast deterministic 3D raytrace when a SceneIR with buildings exists
    raytrace_3d: dict[str, Any] | None = None
    if isinstance(scene_ir, dict) and scene_ir.get("buildings"):
        try:
            from desktop.backend.harness_modeling.mesh_3d import raytrace_scene_3d

            raytrace_3d = raytrace_scene_3d(
                scene_ir,
                standard_day="dahan",
                step_minutes=30,
                svf_grid_step_m=25.0,
            )
        except Exception:
            raytrace_3d = None

    # Build authoritative metric_receipt (unmeasured values stay STRICTLY None!)
    metric_receipt: dict[str, Any] = {k: None for k in DEFAULT_METRIC_UNITS}

    scene_metrics = (scene_ir.get("metrics") or {}) if isinstance(scene_ir, dict) else {}
    comp = (massing_study.get("comparison") or {}) if isinstance(massing_study, dict) else {}
    va_m = (comp.get("variant_a") or {}).get("metrics") or {}
    vb_m = (comp.get("variant_b") or {}).get("metrics") or {}

    # Site area & counts
    metric_receipt["site_area_m2"] = (
        _opt_float(scene_metrics.get("site_area_m2"), 2)
        or _opt_float(ws_snap.get("site_area_m2"), 2)
        or _opt_float(va_m.get("site_area_m2"), 2)
    )
    metric_receipt["plot_count"] = ws_snap.get("plot_count") or (
        len(scene_ir.get("parcels") or []) if isinstance(scene_ir, dict) and scene_ir.get("parcels") else None
    )
    if ws_snap.get("existing_building_count") is not None:
        metric_receipt["existing_building_count"] = int(ws_snap["existing_building_count"])
    elif isinstance(scene_ir, dict) and scene_metrics.get("existing_building_count") is not None and int(scene_metrics["existing_building_count"]) > 0:
        metric_receipt["existing_building_count"] = int(scene_metrics["existing_building_count"])

    if isinstance(scene_ir, dict) and scene_metrics.get("proposed_building_count") is not None and int(scene_metrics["proposed_building_count"]) > 0:
        metric_receipt["proposed_building_count"] = int(scene_metrics["proposed_building_count"])
    elif va_m.get("volume_count") is not None and int(va_m["volume_count"]) > 0:
        metric_receipt["proposed_building_count"] = int(va_m["volume_count"])

    # Variant A/B massing indicators
    metric_receipt["far_a"] = _opt_float(va_m.get("far"), 3)
    metric_receipt["far_b"] = _opt_float(vb_m.get("far"), 3)
    metric_receipt["bcr_a_pct"] = _opt_float(va_m.get("building_density_pct"), 2)
    metric_receipt["bcr_b_pct"] = _opt_float(vb_m.get("building_density_pct"), 2)
    metric_receipt["green_ratio_a_pct"] = _opt_float(va_m.get("green_ratio_pct"), 2)
    metric_receipt["green_ratio_b_pct"] = _opt_float(vb_m.get("green_ratio_pct"), 2)

    # Fallback to SceneIR metrics for active variant if S4 massing not yet saved
    if metric_receipt["far_a"] is None and sel_variant == "A" and scene_metrics.get("far") is not None:
        metric_receipt["far_a"] = _opt_float(scene_metrics.get("far"), 3)
    if metric_receipt["bcr_a_pct"] is None and sel_variant == "A" and scene_metrics.get("bcr_pct") is not None:
        metric_receipt["bcr_a_pct"] = _opt_float(scene_metrics.get("bcr_pct"), 2)
    if metric_receipt["green_ratio_a_pct"] is None and sel_variant == "A" and scene_metrics.get("green_ratio_pct") is not None:
        metric_receipt["green_ratio_a_pct"] = _opt_float(scene_metrics.get("green_ratio_pct"), 2)

    active_m = vb_m if (sel_variant == "B" and vb_m) else va_m
    metric_receipt["total_gfa_m2"] = (
        _opt_float(scene_metrics.get("total_gfa_m2"), 2)
        if _opt_float(scene_metrics.get("total_gfa_m2")) not in (None, 0.0)
        else _opt_float(active_m.get("total_gfa_m2"), 2)
    )
    metric_receipt["max_height_m"] = (
        _opt_float(scene_metrics.get("max_height_m"), 2)
        if _opt_float(scene_metrics.get("max_height_m")) not in (None, 0.0)
        else (_opt_float(active_m.get("max_height_m"), 2) or ws_snap.get("existing_max_height_m"))
    )
    metric_receipt["demolition_ratio_pct"] = _opt_float(active_m.get("demolition_ratio_pct"), 2)

    # Statutory & 3D Raytrace metrics (strictly None if not executed!)
    sf_sum = (statutory_receipts.get("sunlight_fire") or {}).get("summary") or {}
    tl_sum = (statutory_receipts.get("three_lines") or {}).get("summary") or {}
    sun_3d = (raytrace_3d or {}).get("sunlight_3d") or {}
    svf_3d = (raytrace_3d or {}).get("svf_3d") or {}

    metric_receipt["sunlight_min_hours"] = (
        _opt_float(sun_3d.get("min_sunshine_hours"), 2)
        if sun_3d.get("min_sunshine_hours") is not None
        else _opt_float(sf_sum.get("min_sunshine_hours"), 2)
    )
    metric_receipt["sunlight_required_hours"] = (
        _opt_float((raytrace_3d or {}).get("required_hours"), 2)
        if raytrace_3d and raytrace_3d.get("required_hours") is not None
        else _opt_float(sf_sum.get("required_hours"), 2)
    )
    metric_receipt["fire_violation_count"] = _opt_int(sf_sum.get("fire_violation_count"))
    metric_receipt["svf_mean"] = _opt_float(svf_3d.get("mean_svf"), 4)
    metric_receipt["redline_overlap_m2"] = _opt_float(tl_sum.get("redline_overlap_m2"), 2)

    # Diagnosis metrics (strictly from read-only workspace snapshot)
    metric_receipt["gvi_mean_pct"] = ws_snap.get("gvi_mean_pct")
    metric_receipt["syntax_mean_integration"] = ws_snap.get("syntax_mean_integration")
    metric_receipt["mpi_mean_score"] = ws_snap.get("mpi_mean_score")
    metric_receipt["road_count"] = ws_snap.get("road_count") or (
        int(scene_metrics["road_count"]) if scene_metrics.get("road_count") else None
    )
    metric_receipt["poi_count"] = ws_snap.get("poi_count")

    # Negotiation & Proposal Tree
    latest_neg = neg_rounds[0] if neg_rounds else None
    if latest_neg:
        nres = latest_neg.get("result") or {}
        na_sum = (nres.get("variant_a") or {}).get("summary") or {}
        nb_sum = (nres.get("variant_b") or {}).get("summary") or {}
        metric_receipt["negotiation_satisfaction_a_pct"] = _opt_float(na_sum.get("satisfaction_rate_pct"), 2)
        metric_receipt["negotiation_satisfaction_b_pct"] = _opt_float(nb_sum.get("satisfaction_rate_pct"), 2)
    if tree_nodes:
        metric_receipt["proposal_tree_node_count"] = len(tree_nodes)

    engineering_fields_summary: dict[str, Any] = {
        "latest_terrain_grading": prop_snap.get("latest_terrain_grading"),
        "latest_underground_space": prop_snap.get("latest_underground_space"),
        "latest_spatial_hydrology": prop_snap.get("latest_spatial_hydrology"),
        "latest_wind_ventilation": prop_snap.get("latest_wind_ventilation"),
        "latest_municipal_capacity": prop_snap.get("latest_municipal_capacity"),
    }
    engineering_fields_summary["markdown_summary"] = _build_engineering_fields_markdown(engineering_fields_summary)

    raw_uhc = prop_snap.get("urban_health_check")
    urban_health_check_summary: dict[str, Any] = (
        dict(raw_uhc)
        if isinstance(raw_uhc, dict)
        else read_urban_health_scorecard_from_db_ro(None, pid, include_overlays=False)
    )
    urban_health_check_summary["markdown_summary"] = _build_urban_health_check_markdown(
        urban_health_check_summary
    )

    # Structured summaries
    statutory_rows = _build_statutory_rows(
        statutory_receipts,
        raytrace_3d,
        massing_study,
        rural_plan,
        metric_receipt,
        engineering_fields_summary=engineering_fields_summary,
    )
    global_reg_rec = statutory_receipts.get("global_regulations")
    statutory_summary: dict[str, Any] = {
        "locked_planning_conditions": prop_snap.get("locked_planning_conditions"),
        "locked_conditions_revision": prop_snap.get("locked_conditions_revision"),
        "global_regulations_receipt": (
            {
                "receipt_id": global_reg_rec["receipt_id"],
                "operator_rev": global_reg_rec["operator_rev"],
                "status": global_reg_rec["status"],
                "reason_code": global_reg_rec["reason_code"],
                "analysis_crs": global_reg_rec.get("analysis_crs"),
                "summary": global_reg_rec.get("summary") or {},
                "created_at": global_reg_rec.get("created_at"),
            }
            if isinstance(global_reg_rec, dict)
            else None
        ),
        "offsite_sunlight": (
            sf_sum.get("offsite_sunlight")
            if isinstance(sf_sum.get("offsite_sunlight"), dict)
            else None
        ),
        "fire_rescue_pad": (
            sf_sum.get("fire_rescue_pad")
            if isinstance(sf_sum.get("fire_rescue_pad"), dict)
            else None
        ),
    }
    variant_comparison = _build_variant_comparison(massing_study)
    phasing_summary = _build_phasing_summary(ws_snap, massing_study, tree_nodes)

    neg_summary: dict[str, Any] = {
        "available": bool(neg_rounds),
        "round_count": len(neg_rounds),
        "latest_round_no": latest_neg["round_no"] if latest_neg else None,
        "latest_title": latest_neg["title"] if latest_neg else None,
        "demand_count": int(prop_snap.get("negotiation_demand_count") or 0),
        "satisfaction_a_pct": metric_receipt["negotiation_satisfaction_a_pct"],
        "satisfaction_b_pct": metric_receipt["negotiation_satisfaction_b_pct"],
        "conflict_count_a": _opt_int((((latest_neg or {}).get("result") or {}).get("variant_a") or {}).get("summary", {}).get("conflict_count")),
        "conflict_count_b": _opt_int((((latest_neg or {}).get("result") or {}).get("variant_b") or {}).get("summary", {}).get("conflict_count")),
    }

    readiness = {
        "workspace": bool(ws_snap["workspace_present"]),
        "diagnosis_s2": any(
            metric_receipt[k] is not None
            for k in ("gvi_mean_pct", "syntax_mean_integration", "mpi_mean_score", "plot_count")
        ),
        "massing_s4": massing_study is not None,
        "statutory_l4": bool(statutory_receipts) or (rural_plan is not None),
        "scene_ir_l5b": scene_ir is not None,
        "negotiation_s5": bool(neg_rounds),
        "stage11": bool(phasing_summary["available"]),
    }
    readiness_score_pct = round(sum(1 for v in readiness.values() if v) / len(readiness) * 100.0, 1)

    # Project metadata (neutral academic phrasing)
    sb_proj = ws_snap.get("stage_bus_meta", {}).get("00:project_info") or {}
    sb_site = ws_snap.get("stage_bus_meta", {}).get("00:site_info") or {}
    city = str(sb_site.get("city") or sb_proj.get("city") or "").strip()
    district = str(sb_site.get("district") or sb_proj.get("district") or "").strip()
    site_name = str(sb_site.get("name") or sb_proj.get("site_name") or pid).strip()
    resolved_title = (
        str(title).strip()
        if title and str(title).strip()
        else f"{city}{district}{site_name}城市更新与空间设计综合报告"
    )
    resolved_author = str(author or "UltimateDESIGN 规划设计工作站").strip()[:80]
    resolved_inst = str(institution or "建筑与城乡规划学院").strip()[:120]
    assembled_at = _now_iso()
    date_str = assembled_at[:10]

    project_meta = {
        "project_id": pid,
        "title": resolved_title,
        "subtitle": f"项目编号：{pid} · 主选方案 {sel_variant}",
        "city": city,
        "district": district,
        "site_name": site_name,
        "author": resolved_author,
        "institution": resolved_inst,
        "date_str": date_str,
        "variant": sel_variant,
        "workspace_source": ws_snap["workspace_source"],
        "assembled_at": assembled_at,
    }

    crs_epsg = (
        ((scene_ir or {}).get("metadata") or {}).get("crs_epsg")
        or ws_snap.get("crs_epsg")
        or next((r.get("analysis_crs") for r in statutory_receipts.values() if r.get("analysis_crs")), None)
    )

    scene_summary: dict[str, Any] | None = None
    if isinstance(scene_ir, dict):
        scene_summary = {
            "scene_id": str(scene_ir.get("scene_id") or ""),
            "title": str(scene_ir.get("title") or ""),
            "variant": str(scene_ir.get("variant") or sel_variant),
            "scene_revision": int(scene_ir.get("scene_revision") or 1),
            "crs_epsg": str((scene_ir.get("metadata") or {}).get("crs_epsg") or crs_epsg or ""),
            "building_count": len(scene_ir.get("buildings") or []),
            "parcel_count": len(scene_ir.get("parcels") or []),
            "road_count": len(scene_ir.get("roads") or []),
            "metrics": scene_metrics,
        }

    deliverables_inventory: list[dict[str, Any]] = []
    for exp in prop_snap.get("modeling_exports") or []:
        deliverables_inventory.append({
            "kind": f"dcc_{exp['target_dcc']}",
            "name": f"{exp['target_dcc'].upper()} 三维/矢量导出 ({exp['format']})",
            "filename": exp["filename"],
            "status": "ok",
            "created_at": exp["created_at"],
            "source": "modeling_exports",
        })
    for bnd in prop_snap.get("delivery_bundles") or []:
        deliverables_inventory.append({
            "kind": bnd["kind"],
            "name": bnd["title"],
            "filename": bnd["filename"],
            "status": bnd["status"],
            "created_at": bnd["created_at"],
            "source": "delivery_bundles",
        })

    raw_carto = prop_snap.get("planning_cartography")
    planning_cartography_summary: dict[str, Any] = (
        dict(raw_carto)
        if isinstance(raw_carto, dict)
        else read_planning_cartography_summary_from_db_ro(None, pid)
    )
    planning_cartography_summary["markdown_summary"] = _build_planning_cartography_markdown(
        planning_cartography_summary
    )

    for c_key, c_kind, c_label, c_id_field, c_ext in (
        ("latest_control_unit_sheet", "control_unit_sheet", "控规分地块法定图则卡", "sheet_id", "svg/png/dxf"),
        ("latest_street_section", "street_section", "参数化街道横断面 (U-Section)", "design_id", "svg/png/dxf"),
        ("latest_streetscape_elevation", "streetscape_elevation", "连续街景立面与天际线剖面", "design_id", "svg/png"),
        ("latest_structure_diagram", "structure_diagram", "零漂移矢量空间结构意向图", "layout_id", "svg/png"),
    ):
        c_rec = planning_cartography_summary.get(c_key)
        if isinstance(c_rec, dict) and c_rec.get(c_id_field):
            cid = str(c_rec[c_id_field])
            deliverables_inventory.append({
                "kind": c_kind,
                "name": str(c_rec.get("title") or c_rec.get("street_name") or c_label),
                "filename": f"{cid}.({c_ext})",
                "status": str(c_rec.get("status") or "ok"),
                "created_at": str(c_rec.get("created_at") or ""),
                "source": "planning_cartography",
            })

    raw_cog = prop_snap.get("cognition_review")
    cognition_review_summary: dict[str, Any] = (
        dict(raw_cog)
        if isinstance(raw_cog, dict)
        else read_cognition_summary_from_db_ro(None, pid)
    )
    cognition_review_summary["markdown_summary"] = _build_cognition_review_markdown(
        cognition_review_summary
    )

    if isinstance(cognition_review_summary.get("latest_pareto"), dict):
        lp = cognition_review_summary["latest_pareto"]
        deliverables_inventory.append({
            "kind": "pareto_frontier_study",
            "name": str(lp.get("title") or f"5 目标帕累托前沿 · {lp.get('parcel_ref') or ''}"),
            "filename": f"{lp.get('study_id')}.json",
            "status": str(lp.get("status") or "ok"),
            "created_at": str(lp.get("created_at") or ""),
            "source": "cognition_review",
        })
    if isinstance(cognition_review_summary.get("latest_joint_review"), dict):
        lj = cognition_review_summary["latest_joint_review"]
        deliverables_inventory.append({
            "kind": "disciplinary_joint_review",
            "name": str(lj.get("title") or f"规划院 4 专业会审 · {lj.get('parcel_ref') or ''}"),
            "filename": f"{lj.get('board_id')}.json",
            "status": str(lj.get("status") or "ok"),
            "created_at": str(lj.get("created_at") or ""),
            "source": "cognition_review",
        })
    if isinstance(cognition_review_summary.get("latest_benchmark"), dict):
        lb = cognition_review_summary["latest_benchmark"]
        deliverables_inventory.append({
            "kind": "golden_eval_benchmark",
            "name": f"全球城乡规划黄金评测基准 ({lb.get('mode') or 'deterministic'})",
            "filename": f"{lb.get('run_id')}.json",
            "status": str(lb.get("status") or "ok"),
            "created_at": str(lb.get("created_at") or ""),
            "source": "cognition_review",
        })

    if generate_figures:
        figures = {
            "hero_white_model_png_b64": _render_hero_white_model_b64(scene_ir, project_meta, metric_receipt),
            "site_overview_png_b64": _render_site_overview_b64(scene_ir, ws_snap, readiness, metric_receipt),
            "massing_compare_png_b64": _render_massing_compare_b64(metric_receipt),
            "statutory_sunlight_png_b64": _render_statutory_sunlight_b64(raytrace_3d, statutory_rows),
        }
    else:
        figures = {
            "hero_white_model_png_b64": None,
            "site_overview_png_b64": None,
            "massing_compare_png_b64": None,
            "statutory_sunlight_png_b64": None,
        }

    district_economics_summary: dict[str, Any] = {
        "latest_capacity_transfer": prop_snap.get("latest_capacity_transfer"),
        "latest_renewal_proforma": prop_snap.get("latest_renewal_proforma"),
        "latest_rural_consolidation": prop_snap.get("latest_rural_consolidation"),
    }

    has_engineering_data = any(
        engineering_fields_summary[k] is not None
        for k in (
            "latest_terrain_grading",
            "latest_underground_space",
            "latest_spatial_hydrology",
            "latest_wind_ventilation",
            "latest_municipal_capacity",
        )
    )
    has_health_check_data = bool(
        (urban_health_check_summary.get("completed_dimensions") or 0) > 0
        or (urban_health_check_summary.get("transit_feed_count") or 0) > 0
        or (urban_health_check_summary.get("morphology_epoch_count") or 0) > 0
    )
    has_cartography_data = (planning_cartography_summary.get("total_count") or 0) > 0
    has_cognition_data = (cognition_review_summary.get("total_records") or 0) > 0
    has_any_data = (
        any(readiness.values())
        or any(v is not None for v in district_economics_summary.values())
        or has_engineering_data
        or has_health_check_data
        or has_cartography_data
        or has_cognition_data
    )
    return {
        "status": "ok" if has_any_data else "insufficient_data",
        "reason_code": "OK" if has_any_data else "INSUFFICIENT_DATA",
        "dossier_id": f"dos_{uuid4().hex[:12]}",
        "project_id": pid,
        "title": resolved_title,
        "author": resolved_author,
        "institution": resolved_inst,
        "variant": sel_variant,
        "scene_id": scene_summary["scene_id"] if scene_summary else None,
        "crs_epsg": crs_epsg,
        "assembled_at": assembled_at,
        "project_meta": project_meta,
        "metric_receipt": metric_receipt,
        "units": dict(DEFAULT_METRIC_UNITS),
        "readiness": readiness,
        "readiness_score_pct": readiness_score_pct,
        "statutory_rows": statutory_rows,
        "statutory_summary": statutory_summary,
        "district_economics_summary": district_economics_summary,
        "engineering_fields_summary": engineering_fields_summary,
        "urban_health_check_summary": urban_health_check_summary,
        "planning_cartography_summary": planning_cartography_summary,
        "cognition_review_summary": cognition_review_summary,
        "variant_comparison": variant_comparison,
        "negotiation_summary": neg_summary,
        "phasing_summary": phasing_summary,
        "scene_summary": scene_summary,
        "raytrace_3d": (
            {
                "status": raytrace_3d.get("status"),
                "standard_day": raytrace_3d.get("standard_day"),
                "required_hours": raytrace_3d.get("required_hours"),
                "noon_solar_altitude_deg": raytrace_3d.get("noon_solar_altitude_deg"),
                "sunlight_3d": {
                    k: v for k, v in (raytrace_3d.get("sunlight_3d") or {}).items()
                },
                "svf_3d": {
                    k: v for k, v in (raytrace_3d.get("svf_3d") or {}).items() if k != "points"
                },
            }
            if isinstance(raytrace_3d, dict)
            else None
        ),
        "rural_plan_summary": (
            {
                "plan_id": rural_plan["plan_id"],
                "village_name": rural_plan["village_name"],
                "village_category": rural_plan["village_category"],
                "status": rural_plan["status"],
                "reason_code": rural_plan["reason_code"],
            }
            if isinstance(rural_plan, dict)
            else None
        ),
        "landuse_summary": ws_snap.get("landuse_summary") or [],
        "deliverables_inventory": deliverables_inventory,
        "figures": figures,
        "disclaimer": LEGAL_DISCLAIMER,
        "license_notice": OSM_ODBL_NOTICE,
    }
