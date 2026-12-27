"""L4 Statutory Urban & Rural Planning Solvers (GB 50180, GB 50016, Three-Lines, District Fabric, Rural Village).

Strict invariants:
- Pure deterministic metric-CRS computation reusing `harness_r0.spatial._plane`.
- `workspace.duckdb` is strictly READ-ONLY; solver receipts and rural village plans
  persist exclusively inside `<project_dir>/harness-proposals.duckdb` via `_DB_LOCK` & `_DB_CONFIG`.
- Missing statutory layers or population denominators remain honestly `insufficient_data`
  (NEVER silently defaulted to 0 or `ok`).
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
from typing import Any
from uuid import uuid4

import duckdb
from shapely import force_2d
from shapely.geometry import Point, mapping, shape

from desktop.backend.harness_r0.spatial import _GEOM_ERRORS, _Plane, _plane
from desktop.backend.harness_sp1.store import (
    StoreError,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _encode,
    _init_tables,
    _table_exists_ro,
    parse_store_limit,
)
from desktop.backend.harness_sp2.rules_engine import LEGAL_DISCLAIMER

__all__ = [
    "ContextBuildingOverrideStore",
    "LEGAL_DISCLAIMER",
    "LocalRegulationProfileStore",
    "PlanningConditionsLedgerStore",
    "PlanningReceiptStore",
    "RURAL_CONSOLIDATION_REV",
    "RuralConsolidationStore",
    "RuralVillagePlanStore",
    "analyze_farmland_consolidation",
    "build_analysis_plane",
    "check_rural_hazard_avoidance",
    "evaluate_elastic_rural_facilities",
    "evaluate_global_regulations",
    "evaluate_homestead_reclamation",
    "expand_context_overrides_map",
    "extract_conditions_from_project_materials",
    "extract_geometries",
    "list_global_regulation_packs",
    "load_global_regulation_pack",
    "recommend_global_pack",
    "resolve_effective_planning_conditions",
    "solve_district_fabric",
    "solve_rural_consolidation",
    "solve_rural_village_plan",
    "solve_sunlight_and_fire",
    "solve_three_lines_compliance",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _num(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        return False
    return math.isfinite(float(val))


def _opt_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    if not _num(val):
        return None
    return float(val)


def _clean_single_geometry(raw: Any, allowed_kinds: tuple[str, ...] | None = None):
    """Parse a single GeoJSON Geometry or Feature into a valid 2D Shapely geometry."""
    if not isinstance(raw, dict):
        raise ValueError("INVALID_GEOMETRY")
    geom_dict = raw.get("geometry") if raw.get("type") == "Feature" else raw
    if not isinstance(geom_dict, dict):
        raise ValueError("INVALID_GEOMETRY")
    gtype = geom_dict.get("type")
    valid_types = {
        "Point",
        "MultiPoint",
        "LineString",
        "MultiLineString",
        "Polygon",
        "MultiPolygon",
    }
    if gtype not in valid_types:
        raise ValueError("INVALID_GEOMETRY")
    if allowed_kinds and gtype not in allowed_kinds:
        raise ValueError("INVALID_GEOMETRY_TYPE")
    if gtype in ("Polygon", "MultiPolygon"):
        coords = geom_dict.get("coordinates")
        parts = [coords] if gtype == "Polygon" else coords
        if not isinstance(parts, (list, tuple)) or not parts:
            raise ValueError("INVALID_GEOMETRY")
        for part in parts:
            if not isinstance(part, (list, tuple)) or not part:
                raise ValueError("INVALID_GEOMETRY")
            for ring in part:
                if not isinstance(ring, (list, tuple)) or len(ring) < 4 or tuple(ring[0]) != tuple(ring[-1]):
                    raise ValueError("INVALID_POLYGON_RING")
    geom = force_2d(shape(geom_dict))
    if geom.is_empty or not geom.is_valid:
        raise ValueError("INVALID_GEOMETRY")
    bounds = geom.bounds
    if not all(math.isfinite(v) for v in bounds):
        raise ValueError("NON_FINITE_COORDINATES")
    return geom


def extract_geometries(raw: Any, allowed_kinds: tuple[str, ...] | None = None) -> list[Any]:
    """Extract 1+ valid 2D Shapely geometries from GeoJSON Geometry, Feature, FeatureCollection, or sequence."""
    if raw is None:
        return []
    out: list[Any] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            out.extend(extract_geometries(item, allowed_kinds=allowed_kinds))
        return out
    if isinstance(raw, dict) and raw.get("type") == "FeatureCollection":
        feats = raw.get("features")
        if not isinstance(feats, (list, tuple)):
            raise ValueError("INVALID_FEATURE_COLLECTION")
        for feat in feats:
            out.extend(extract_geometries(feat, allowed_kinds=allowed_kinds))
        return out
    geom = _clean_single_geometry(raw, allowed_kinds=allowed_kinds)
    out.append(geom)
    return out


def build_analysis_plane(
    geoms: list[Any],
    *,
    crs: str = "EPSG:4326",
    analysis_crs: str | None = None,
) -> _Plane:
    """Create a single metric CRS plane anchored at the combined centroid of all geometries."""
    valid = [g for g in geoms if g is not None and not g.is_empty]
    if not valid:
        raise ValueError("NO_GEOMETRIES_FOR_PLANE")
    xs: list[float] = []
    ys: list[float] = []
    for g in valid:
        c = g.centroid
        if math.isfinite(c.x) and math.isfinite(c.y):
            xs.append(float(c.x))
            ys.append(float(c.y))
    if not xs:
        raise ValueError("INVALID_GEOMETRY_CENTROIDS")
    anchor = Point(sum(xs) / len(xs), sum(ys) / len(ys))
    return _plane(crs, anchor, analysis_crs=analysis_crs)


def _init_planning_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS planning_solver_receipts (
            project_id VARCHAR NOT NULL,
            receipt_id VARCHAR NOT NULL,
            solver_kind VARCHAR NOT NULL,
            operator_rev VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            analysis_crs VARCHAR,
            summary_json VARCHAR NOT NULL,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, receipt_id)
        )
    """)


class PlanningReceiptStore:
    """Persists statutory planning solver receipts strictly inside <project_dir>/harness-proposals.duckdb."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    def save_receipt(
        self,
        *,
        solver_kind: str,
        operator_rev: str,
        status: str,
        reason_code: str,
        analysis_crs: str | None,
        summary: dict[str, Any],
    ) -> dict[str, Any]:
        rid = f"plan_{solver_kind}_{uuid4().hex[:10]}"
        now = _now_iso()
        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_planning_tables(db)
                db.execute(
                    """
                    INSERT INTO planning_solver_receipts(
                        project_id, receipt_id, solver_kind, operator_rev,
                        status, reason_code, analysis_crs, summary_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        self.project_id,
                        rid,
                        str(solver_kind)[:40],
                        str(operator_rev)[:40],
                        str(status)[:32],
                        str(reason_code)[:64],
                        analysis_crs,
                        _encode(summary),
                        now,
                    ],
                )
        return {"receipt_id": rid, "created_at": now}

    def list_receipts(self, *, solver_kind: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        cap = parse_store_limit(limit, default=None)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "planning_solver_receipts"):
                    return []
                if solver_kind:
                    rows = db.execute(
                        """
                        SELECT receipt_id, solver_kind, operator_rev, status, reason_code,
                               analysis_crs, summary_json, created_at
                        FROM planning_solver_receipts
                        WHERE project_id = ? AND solver_kind = ?
                        ORDER BY created_at DESC, receipt_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, solver_kind, cap],
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT receipt_id, solver_kind, operator_rev, status, reason_code,
                               analysis_crs, summary_json, created_at
                        FROM planning_solver_receipts
                        WHERE project_id = ?
                        ORDER BY created_at DESC, receipt_id DESC
                        LIMIT ?
                        """,
                        [self.project_id, cap],
                    ).fetchall()
                return [
                    {
                        "receipt_id": r[0],
                        "solver_kind": r[1],
                        "operator_rev": r[2],
                        "status": r[3],
                        "reason_code": r[4],
                        "analysis_crs": r[5],
                        "summary": json.loads(r[6]),
                        "created_at": r[7],
                    }
                    for r in rows
                ]


def safe_geojson_output(plane: _Plane, geom) -> dict[str, Any] | None:
    if geom is None or geom.is_empty:
        return None
    try:
        return plane.output(geom)
    except _GEOM_ERRORS:
        return mapping(geom)


# Re-export solvers at package level (imported lazily / directly after submodules exist)
from desktop.backend.harness_planning.sunlight_fire import solve_sunlight_and_fire  # noqa: E402
from desktop.backend.harness_planning.three_lines import solve_three_lines_compliance  # noqa: E402
from desktop.backend.harness_planning.district_fabric import solve_district_fabric  # noqa: E402
from desktop.backend.harness_planning.rural_village import (  # noqa: E402
    RuralVillagePlanStore,
    solve_rural_village_plan,
)
from desktop.backend.harness_planning.conditions_ledger import (  # noqa: E402
    ContextBuildingOverrideStore,
    PlanningConditionsLedgerStore,
    expand_context_overrides_map,
    extract_conditions_from_project_materials,
    resolve_effective_planning_conditions,
)
from desktop.backend.harness_planning.local_regulations import (  # noqa: E402
    LocalRegulationProfileStore,
    evaluate_global_regulations,
    list_global_regulation_packs,
    load_global_regulation_pack,
    recommend_global_pack,
)
from desktop.backend.harness_planning.rural_consolidation import (  # noqa: E402
    RURAL_CONSOLIDATION_REV,
    RuralConsolidationStore,
    analyze_farmland_consolidation,
    check_rural_hazard_avoidance,
    evaluate_elastic_rural_facilities,
    evaluate_homestead_reclamation,
    solve_rural_consolidation,
)
