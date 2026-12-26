"""L6-D Dynamic Spatiotemporal Urban Health Check Router (`/api/v1/harness-health`).

Endpoints (9 routes):
- POST /api/v1/harness-health/transit/feed
- POST /api/v1/harness-health/transit/feed/upload
- POST /api/v1/harness-health/transit/isochrone
- POST /api/v1/harness-health/facility-e2sfca
- POST /api/v1/harness-health/vitality-tidal
- POST /api/v1/harness-health/morphology/epoch
- POST /api/v1/harness-health/morphology/evolution
- GET  /api/v1/harness-health/scorecard
- POST /api/v1/harness-health/scorecard

Security & Isolation Invariants:
- Protected by `Depends(verify_session_token)` and bound via `active_project(project_id)`.
- Strict Pydantic request validation (`extra="forbid"`, `allow_inf_nan=False`, `StrictBool`, `StrictInt`, explicit bounds).
- Strictly READ-ONLY on `workspace.duckdb` and `project-materials.duckdb`.
- `GET /scorecard` is strictly READ-ONLY (0-byte SHA-256 unchanged on ALL DuckDB files; never creates missing DB).
- `/vitality-tidal` executes `assert_no_pii_payload` FIRST and rejects any PII with HTTP 400 (`PII_COLUMN_FORBIDDEN`).
- GTFS ZIP payloads > 25 MB are strictly rejected with HTTP 413 on both JSON base64 and bounded multipart upload.
- Analysis endpoints persist & record figures ONLY when `persist=True` AND `status != "insufficient_data"`.
- `except StoreError` ALWAYS precedes `except (ValueError, *_GEOM_ERRORS)` so StoreError HTTP codes (400/404/409/413/422) are preserved.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
import math
from pathlib import Path
from typing import Annotated, Any, Literal, NoReturn

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from shapely import force_2d, make_valid
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

from desktop.backend.deps import verify_session_token
from desktop.backend.harness_figures import maybe_record_tool_figure
from desktop.backend.harness_health import (
    DEFAULT_DETOUR_FACTOR as TRANSIT_DEFAULT_DETOUR_FACTOR,
    DEFAULT_ELDERLY_BEDS_PER_1000_SENIORS,
    DEFAULT_MAX_WALK_ACCESS_M,
    DEFAULT_MIN_ACTIVE_THRESHOLD,
    DEFAULT_OFFPEAK_DEPARTURE_HHMM,
    DEFAULT_OVERLOAD_THRESHOLD,
    DEFAULT_PEAK_DEPARTURE_HHMM,
    DEFAULT_SNAP_TOLERANCE_M,
    DEFAULT_THRESHOLDS_MIN,
    DEFAULT_WALK_SPEED_M_PER_MIN,
    MAX_GTFS_ZIP_BYTES,
    MODIFIED_IOU_THRESHOLD,
    PERSISTED_IOU_THRESHOLD,
    HealthCheckAssessmentStore,
    MorphologyEpochStore,
    TransitFeedStore,
    VitalityTidalStore,
    assert_no_pii_payload,
    build_urban_health_scorecard_ro,
    decode_gtfs_zip_base64,
    map_canonical_facility_category,
    solve_facility_supply_demand_e2sfca,
    solve_morphology_evolution,
    solve_multimodal_transit_isochrone,
    solve_vitality_tidal_diagnostics,
)
from desktop.backend.harness_health.facility_capacity import (
    DEFAULT_DETOUR_FACTOR as E2SFCA_DEFAULT_DETOUR_FACTOR,
)
from desktop.backend.harness_planning import LEGAL_DISCLAIMER
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS
from desktop.backend.harness_sp1.store import StoreError
from desktop.backend.project_layer_settings import LayerConflict, _active_dir

router = APIRouter(
    prefix="/api/v1/harness-health",
    tags=["harness-health"],
    dependencies=[Depends(verify_session_token)],
)

_GTFS_400_PREFIXES = (
    "GTFS_ZIP_BOMB_DETECTED",
    "GTFS_ZIP_PATH_TRAVERSAL",
    "GTFS_ZIP_UNSAFE_PATH",
    "GTFS_ZIP_SYMLINK",
    "GTFS_ZIP_TOO_MANY_MEMBERS",
    "CORRUPT_GTFS_ZIP",
    "INVALID_GTFS_ZIP",
    "INVALID_GTFS_ENCODING",
    "INVALID_GTFS_SCHEMA",
    "MISSING_GTFS_REQUIRED_TABLE",
    "INVALID_GTFS_BASE64",
)

_UPLOAD_CHUNK_BYTES = 1024 * 1024  # 1 MiB bounded streaming read chunk

_DEMOGRAPHIC_PLOT_COLS = (
    "pop_total",
    "population",
    "total_pop",
    "age_0_6_pct",
    "age_0_6_pop",
    "age_7_12_pct",
    "age_7_12_pop",
    "age_13_15_pct",
    "age_13_15_pop",
    "age_7_15_pct",
    "age_7_15_pop",
    "age_65_plus_pct",
    "age_65_plus_pop",
)

_FACILITY_CAPACITY_COLS = ("seats", "beds", "doctors", "area_m2", "capacity_value")

FacilityCategoryLiteral = Literal[
    "kindergarten",
    "primary_school",
    "middle_school",
    "elderly_care",
    "community_health",
    "park_green",
]

FiniteThresholdMin = Annotated[float, Field(ge=1.0, le=240.0, allow_inf_nan=False)]
FiniteCatchmentM = Annotated[float, Field(gt=0.0, le=10_000.0, allow_inf_nan=False)]


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TransitFeedBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    transit_network: dict[str, Any] | None = None
    gtfs_zip_base64: str | None = None
    feed_id: str | None = Field(default=None, min_length=1, max_length=64)
    title: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)


class TransitIsochroneBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    feed_id: str | None = Field(default=None, min_length=1, max_length=64)
    transit_network: dict[str, Any] | None = None
    gtfs_zip_base64: str | None = None
    origins: list[dict[str, Any]] | dict[str, Any] | None = None
    parcels: list[dict[str, Any]] | dict[str, Any] | None = None
    demand_zones: list[dict[str, Any]] | dict[str, Any] | None = None
    destinations: list[dict[str, Any]] | dict[str, Any] | None = None
    employment_nodes: list[dict[str, Any]] | dict[str, Any] | None = None
    roads: list[dict[str, Any]] | dict[str, Any] | None = None
    departure_time_hhmm: str | None = Field(default=None, min_length=4, max_length=12)
    peak_departure_hhmm: str | None = Field(default=None, min_length=4, max_length=12)
    offpeak_departure_hhmm: str | None = Field(default=None, min_length=4, max_length=12)
    period_mode: Literal["auto", "peak", "offpeak"] | None = None
    thresholds_min: list[FiniteThresholdMin] | None = Field(default=None, min_length=1, max_length=10)
    walk_speed_m_per_min: float | None = Field(default=None, ge=1.0, le=300.0, allow_inf_nan=False)
    max_walk_access_m: float | None = Field(default=None, ge=10.0, le=5000.0, allow_inf_nan=False)
    detour_factor: float | None = Field(default=None, ge=1.0, le=5.0, allow_inf_nan=False)
    title: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class FacilityE2sfcaBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    demand_zones: list[dict[str, Any]] | dict[str, Any] | None = None
    facilities: list[dict[str, Any]] | dict[str, Any] | None = None
    roads: list[dict[str, Any]] | dict[str, Any] | None = None
    categories: list[FacilityCategoryLiteral] | None = Field(default=None, min_length=1, max_length=6)
    benchmark_mode: Literal["age_cohort", "per_1000_pop"] | None = None
    elderly_beds_per_1000_seniors: float | None = Field(default=None, gt=0.0, le=500.0, allow_inf_nan=False)
    overload_threshold: float | None = Field(default=None, gt=0.0, le=10.0, allow_inf_nan=False)
    detour_factor: float | None = Field(default=None, ge=1.0, le=5.0, allow_inf_nan=False)
    snap_tolerance_m: float | None = Field(default=None, gt=0.0, le=5000.0, allow_inf_nan=False)
    catchment_overrides_m: dict[str, FiniteCatchmentM] | None = None
    title: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class VitalityTidalBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    records: list[dict[str, Any]] | dict[str, Any] | None = None
    zones: list[dict[str, Any]] | dict[str, Any] | None = None
    metadata: dict[str, Any] | None = None
    columns: list[str] | dict[str, Any] | None = None
    min_active_threshold: float | None = Field(default=None, ge=0.0, le=1_000_000.0, allow_inf_nan=False)
    note: str | None = Field(default=None, max_length=500)
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class MorphologyEpochBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    epoch_year: StrictInt = Field(ge=1800, le=2100)
    label: str | None = Field(default=None, max_length=120)
    buildings: list[dict[str, Any]] | dict[str, Any]
    roads: list[dict[str, Any]] | dict[str, Any] | None = None
    landuse: list[dict[str, Any]] | dict[str, Any] | None = None
    epoch_id: str | None = Field(default=None, min_length=1, max_length=64)


class MorphologyEvolutionBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    epochs: list[dict[str, Any]] | None = Field(default=None, max_length=50)
    parcel_boundary: dict[str, Any] | list[dict[str, Any]] | None = None
    persisted_iou_threshold: float | None = Field(default=None, ge=0.05, le=1.0, allow_inf_nan=False)
    modified_iou_threshold: float | None = Field(default=None, ge=0.01, le=0.99, allow_inf_nan=False)
    title: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class HealthScorecardSaveBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    assessment_id: str | None = Field(default=None, min_length=1, max_length=64)
    title: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)


@contextmanager
def _project_locked(project_id: str):
    engine, pid, _folder = active_project(project_id)
    with engine._get_project_lock(pid), engine._lock:
        try:
            folder = _active_dir(engine, pid)
            engine._get_connection(pid)
        except (LayerConflict, OSError, ValueError, KeyError):
            raise HTTPException(409, detail="PROJECT_CHANGED") from None
        yield engine, pid, folder


def _raise_for_value_error(exc: Exception) -> NoReturn:
    msg = str(exc)
    if msg.startswith("PII_COLUMN_FORBIDDEN"):
        raise HTTPException(400, detail=msg) from exc
    if msg.startswith("GTFS_ZIP_TOO_LARGE"):
        raise HTTPException(413, detail=msg) from exc
    if any(msg.startswith(prefix) for prefix in _GTFS_400_PREFIXES):
        raise HTTPException(400, detail=msg) from exc
    raise HTTPException(422, detail=msg) from exc


def _project_version_ro(engine, pid: str) -> int | None:
    try:
        return int(engine.get_project_version(pid))
    except Exception:
        return None


def _table_exists(db, table_name: str) -> bool:
    row = db.execute(
        """
        SELECT 1 FROM information_schema.tables
        WHERE table_catalog = current_database() AND table_schema = 'main' AND table_name = ?
        LIMIT 1
        """,
        [table_name],
    ).fetchone()
    return row is not None


def _table_columns(db, table_name: str) -> set[str]:
    rows = db.execute(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_catalog = current_database() AND table_schema = 'main' AND table_name = ?
        """,
        [table_name],
    ).fetchall()
    return {str(r[0]) for r in rows}


def _finite_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return None
    return fv if math.isfinite(fv) else None


def _read_workspace_boundary_ro(engine, pid: str) -> dict[str, Any] | None:
    """Strictly read-only query of `main.boundary` (fallback `main.plots`)."""
    conn = engine._get_connection(pid)
    with closing(conn.cursor()) as db:
        for table_name in ("boundary", "plots"):
            if not _table_exists(db, table_name):
                continue
            cols = _table_columns(db, table_name)
            if "geom" not in cols:
                continue
            rows = db.execute(
                f'SELECT ST_AsGeoJSON(geom) FROM main."{table_name}" '
                "WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT 200"
            ).fetchall()
            polys = []
            for (raw_gj,) in rows:
                if not raw_gj:
                    continue
                try:
                    gj = json.loads(raw_gj)
                    if not isinstance(gj, dict) or gj.get("type") not in ("Polygon", "MultiPolygon"):
                        continue
                    g = force_2d(shape(gj))
                    if not g.is_valid:
                        g = make_valid(g)
                    if not g.is_empty and float(g.area) > 0.0:
                        polys.append(g)
                except Exception:
                    continue
            if polys:
                merged = unary_union(polys) if len(polys) > 1 else polys[0]
                if not merged.is_empty:
                    return mapping(merged)
    return None


def _read_workspace_parcels_ro(engine, pid: str, *, limit: int = 200) -> list[dict[str, Any]]:
    """Strictly read-only query of `main.plots` (fallback `main.boundary`)."""
    conn = engine._get_connection(pid)
    with closing(conn.cursor()) as db:
        for table_name, id_col, prefix in (("plots", "plot_id", "plot"), ("boundary", "id", "boundary")):
            if not _table_exists(db, table_name):
                continue
            cols = _table_columns(db, table_name)
            if "geom" not in cols:
                continue
            sel_id = id_col if id_col in cols else "rowid"
            name_c = "name" if "name" in cols else "NULL"
            demo_cols = [c for c in _DEMOGRAPHIC_PLOT_COLS if c in cols]
            extra_sel = "".join(f', "{c}"' for c in demo_cols)
            rows = db.execute(
                f'SELECT {sel_id}, {name_c}, ST_AsGeoJSON(geom){extra_sel} FROM main."{table_name}" '
                "WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT ?",
                [int(limit)],
            ).fetchall()
            out: list[dict[str, Any]] = []
            for idx, row in enumerate(rows):
                pid_raw, pname, raw_gj = row[0], row[1], row[2]
                if not raw_gj:
                    continue
                try:
                    gj = json.loads(raw_gj)
                except Exception:
                    continue
                if not isinstance(gj, dict) or gj.get("type") not in ("Polygon", "MultiPolygon"):
                    continue
                raw_str = str(pid_raw).strip() if pid_raw is not None else ""
                zid = (
                    raw_str
                    if raw_str.startswith(f"{prefix}_")
                    else (f"{prefix}_{raw_str}" if raw_str else f"{prefix}_{idx + 1}")
                )
                rec: dict[str, Any] = {
                    "id": zid,
                    "zone_id": zid,
                    "parcel_id": zid,
                    "name": str(pname) if (pname is not None and str(pname).strip()) else zid,
                    "geometry": gj,
                }
                for col_name, val in zip(demo_cols, row[3:], strict=False):
                    fv = _finite_float(val)
                    if fv is not None:
                        rec[col_name] = fv
                out.append(rec)
            if out:
                return out
    return []


def _read_workspace_roads_ro(engine, pid: str, *, limit: int = 400) -> list[dict[str, Any]]:
    """Strictly read-only query of `main.roads`."""
    conn = engine._get_connection(pid)
    out: list[dict[str, Any]] = []
    with closing(conn.cursor()) as db:
        if not _table_exists(db, "roads"):
            return out
        cols = _table_columns(db, "roads")
        if "geom" not in cols:
            return out
        id_c = "road_id" if "road_id" in cols else ("id" if "id" in cols else "rowid")
        name_c = "name" if "name" in cols else "NULL"
        rows = db.execute(
            f"SELECT {id_c}, {name_c}, ST_AsGeoJSON(geom) FROM main.roads "
            "WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT ?",
            [int(limit)],
        ).fetchall()
        for idx, (rid_raw, rname, raw_gj) in enumerate(rows):
            if not raw_gj:
                continue
            try:
                gj = json.loads(raw_gj)
            except Exception:
                continue
            if not isinstance(gj, dict) or gj.get("type") not in ("LineString", "MultiLineString"):
                continue
            rid = f"road_{rid_raw}" if rid_raw is not None else f"road_{idx + 1}"
            out.append({
                "id": rid,
                "name": str(rname) if (rname is not None and str(rname).strip()) else rid,
                "geometry": gj,
            })
    return out


def _read_workspace_facilities_ro(engine, pid: str, *, limit: int = 300) -> list[dict[str, Any]]:
    """Strictly read-only query of `main.poi` / `main.pois`."""
    conn = engine._get_connection(pid)
    with closing(conn.cursor()) as db:
        for table_name in ("poi", "pois"):
            if not _table_exists(db, table_name):
                continue
            cols = _table_columns(db, table_name)
            if "geom" not in cols:
                continue
            id_c = "poi_id" if "poi_id" in cols else ("id" if "id" in cols else "rowid")
            name_c = "name" if "name" in cols else "NULL"
            cat_c = "category" if "category" in cols else ("kind" if "kind" in cols else ("type" if "type" in cols else "NULL"))
            unit_c = "unit" if "unit" in cols else "NULL"
            cap_cols = [c for c in _FACILITY_CAPACITY_COLS if c in cols]
            extra_sel = "".join(f', "{c}"' for c in cap_cols)
            rows = db.execute(
                f'SELECT {id_c}, {name_c}, {cat_c}, {unit_c}, ST_AsGeoJSON(geom){extra_sel} FROM main."{table_name}" '
                "WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT ?",
                [int(limit)],
            ).fetchall()
            out: list[dict[str, Any]] = []
            for idx, row in enumerate(rows):
                fid_raw, fname, fcat, funit, raw_gj = row[0], row[1], row[2], row[3], row[4]
                if not raw_gj:
                    continue
                cat = map_canonical_facility_category(fcat)
                if cat is None:
                    continue
                try:
                    gj = json.loads(raw_gj)
                except Exception:
                    continue
                if not isinstance(gj, dict) or gj.get("type") not in (
                    "Point",
                    "MultiPoint",
                    "Polygon",
                    "MultiPolygon",
                ):
                    continue
                fid = f"poi_{fid_raw}" if fid_raw is not None else f"poi_{idx + 1}"
                rec: dict[str, Any] = {
                    "facility_id": fid,
                    "name": str(fname) if (fname is not None and str(fname).strip()) else fid,
                    "category": cat,
                    "geometry": gj,
                }
                if isinstance(funit, str) and funit.strip():
                    rec["unit"] = funit.strip()
                for col_name, val in zip(cap_cols, row[5:], strict=False):
                    fv = _finite_float(val)
                    if fv is not None:
                        rec[col_name] = fv
                out.append(rec)
            return out
    return []


def _format_feed_response(saved: dict[str, Any], pid: str) -> dict[str, Any]:
    feed_payload = {
        **saved,
        "source_kind": saved.get("source_format"),
    }
    return {
        "status": "ok",
        "persisted": True,
        "project_id": pid,
        "feed": feed_payload,
        "disclaimer": LEGAL_DISCLAIMER,
    }


def _read_bounded_upload(upload: UploadFile, max_bytes: int) -> bytes:
    """Read multipart UploadFile in bounded chunks, immediately aborting with HTTP 413 if > max_bytes."""
    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            remaining = (max_bytes + 1) - total
            if remaining <= 0:
                break
            chunk = upload.file.read(min(_UPLOAD_CHUNK_BYTES, remaining))
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(413, detail="GTFS_ZIP_TOO_LARGE")
            chunks.append(chunk)
    finally:
        try:
            upload.file.close()
        except Exception:
            pass
    data = b"".join(chunks)
    if not data:
        raise HTTPException(400, detail="CORRUPT_GTFS_ZIP")
    return data


# ---------------------------------------------------------------------------
# 1 & 2. GTFS / JSON Transit Schedule Feed Ingestion
# ---------------------------------------------------------------------------


@router.post("/transit/feed")
def post_transit_feed(body: TransitFeedBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (_engine, pid, folder):
        if body.transit_network is not None and body.gtfs_zip_base64 is not None:
            raise HTTPException(400, detail="AMBIGUOUS_TRANSIT_FEED_PAYLOAD")
        if body.transit_network is None and body.gtfs_zip_base64 is None:
            raise HTTPException(400, detail="MISSING_TRANSIT_FEED_PAYLOAD")
        try:
            raw_zip = decode_gtfs_zip_base64(body.gtfs_zip_base64) if body.gtfs_zip_base64 is not None else None
            saved = TransitFeedStore(folder, pid).save_feed(
                network=body.transit_network,
                gtfs_zip_bytes=raw_zip,
                feed_id=body.feed_id,
                title=body.title,
                note=body.note,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            _raise_for_value_error(exc)
        return _format_feed_response(saved, pid)


@router.post("/transit/feed/upload")
def post_transit_feed_upload(
    project_id: str = Form(..., min_length=1, max_length=96),
    file: UploadFile = File(...),
    feed_id: str | None = Form(default=None, min_length=1, max_length=64),
    title: str | None = Form(default=None, max_length=120),
    note: str | None = Form(default=None, max_length=500),
) -> dict[str, Any]:
    raw_bytes = _read_bounded_upload(file, MAX_GTFS_ZIP_BYTES)
    resolved_title = title
    if resolved_title is None and file.filename:
        stem = Path(file.filename).stem.strip()
        if stem:
            resolved_title = stem[:120]

    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            saved = TransitFeedStore(folder, pid).save_feed(
                gtfs_zip_bytes=raw_bytes,
                feed_id=feed_id,
                title=resolved_title,
                note=note,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            _raise_for_value_error(exc)
        return _format_feed_response(saved, pid)


# ---------------------------------------------------------------------------
# 3. Schedule-Aware Multi-Modal Transit Isochrone & 800m Rail Coverage
# ---------------------------------------------------------------------------


@router.post("/transit/isochrone")
def post_transit_isochrone(body: TransitIsochroneBody) -> dict[str, Any]:
    departure_time_hhmm = DEFAULT_PEAK_DEPARTURE_HHMM if body.departure_time_hhmm is None else body.departure_time_hhmm
    peak_departure_hhmm = DEFAULT_PEAK_DEPARTURE_HHMM if body.peak_departure_hhmm is None else body.peak_departure_hhmm
    offpeak_departure_hhmm = (
        DEFAULT_OFFPEAK_DEPARTURE_HHMM if body.offpeak_departure_hhmm is None else body.offpeak_departure_hhmm
    )
    period_mode = "auto" if body.period_mode is None else body.period_mode
    thresholds_min = DEFAULT_THRESHOLDS_MIN if body.thresholds_min is None else list(body.thresholds_min)
    walk_speed_m_per_min = (
        DEFAULT_WALK_SPEED_M_PER_MIN if body.walk_speed_m_per_min is None else body.walk_speed_m_per_min
    )
    max_walk_access_m = DEFAULT_MAX_WALK_ACCESS_M if body.max_walk_access_m is None else body.max_walk_access_m
    detour_factor = TRANSIT_DEFAULT_DETOUR_FACTOR if body.detour_factor is None else body.detour_factor

    with _project_locked(body.project_id) as (engine, pid, folder):
        if body.transit_network is not None and body.gtfs_zip_base64 is not None:
            raise HTTPException(400, detail="AMBIGUOUS_TRANSIT_FEED_PAYLOAD")

        transit_network = body.transit_network
        raw_zip: bytes | None = None
        resolved_feed_id: str | None = body.feed_id
        try:
            if body.gtfs_zip_base64 is not None:
                raw_zip = decode_gtfs_zip_base64(body.gtfs_zip_base64)
                resolved_feed_id = None
            elif transit_network is None:
                feed_store = TransitFeedStore(folder, pid)
                if resolved_feed_id is not None:
                    stored = feed_store.get_feed(resolved_feed_id)
                    if stored is None:
                        raise StoreError("TRANSIT_FEED_NOT_FOUND", status_code=404)
                    transit_network = stored["network"]
                    resolved_feed_id = stored["feed_id"]
                else:
                    stored = feed_store.get_latest_feed()
                    if stored is not None:
                        transit_network = stored["network"]
                        resolved_feed_id = stored["feed_id"]

            origins = body.origins
            parcels = body.parcels
            demand_zones = body.demand_zones
            if origins is None and parcels is None and demand_zones is None:
                parcels = _read_workspace_parcels_ro(engine, pid)
            roads = body.roads if body.roads is not None else _read_workspace_roads_ro(engine, pid)

            result = solve_multimodal_transit_isochrone(
                transit_network=transit_network,
                gtfs_zip_bytes=raw_zip,
                origins=origins,
                parcels=parcels,
                demand_zones=demand_zones,
                destinations=body.destinations,
                employment_nodes=body.employment_nodes,
                roads=roads,
                departure_time_hhmm=departure_time_hhmm,
                peak_departure_hhmm=peak_departure_hhmm,
                offpeak_departure_hhmm=offpeak_departure_hhmm,
                period_mode=period_mode,
                thresholds_min=thresholds_min,
                walk_speed_m_per_min=walk_speed_m_per_min,
                max_walk_access_m=max_walk_access_m,
                detour_factor=detour_factor,
                analysis_crs=body.analysis_crs,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            _raise_for_value_error(exc)

        saved_id: str | None = None
        fig: dict[str, Any] | None = None
        if body.persist and result.get("status") != "insufficient_data":
            req_dump = body.model_dump(mode="json", exclude={"gtfs_zip_base64"})
            if body.gtfs_zip_base64 is not None:
                req_dump["gtfs_zip_bytes_len"] = len(raw_zip) if raw_zip is not None else 0
            req_dump["resolved_feed_id"] = resolved_feed_id
            try:
                saved = HealthCheckAssessmentStore(folder, pid).save_assessment(
                    assessment_kind="transit_isochrone",
                    request_payload=req_dump,
                    result=result,
                    title=body.title,
                    project_version=_project_version_ro(engine, pid),
                    note=body.note,
                )
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            saved_id = saved["assessment_id"]
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="evaluate_multimodal_transit_isochrone",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=saved_id,
                origin="human",
            )

        return {
            **result,
            "project_id": pid,
            "feed_id": resolved_feed_id,
            "assessment_id": saved_id,
            "persisted": bool(saved_id),
            "figure": fig,
        }


# ---------------------------------------------------------------------------
# 4. Age-Structured Gaussian E2SFCA Public Facility Supply-Demand Capacity
# ---------------------------------------------------------------------------


@router.post("/facility-e2sfca")
def post_facility_e2sfca(body: FacilityE2sfcaBody) -> dict[str, Any]:
    benchmark_mode = "age_cohort" if body.benchmark_mode is None else body.benchmark_mode
    elderly_beds = (
        DEFAULT_ELDERLY_BEDS_PER_1000_SENIORS
        if body.elderly_beds_per_1000_seniors is None
        else body.elderly_beds_per_1000_seniors
    )
    overload_threshold = DEFAULT_OVERLOAD_THRESHOLD if body.overload_threshold is None else body.overload_threshold
    detour_factor = E2SFCA_DEFAULT_DETOUR_FACTOR if body.detour_factor is None else body.detour_factor
    snap_tolerance_m = DEFAULT_SNAP_TOLERANCE_M if body.snap_tolerance_m is None else body.snap_tolerance_m

    with _project_locked(body.project_id) as (engine, pid, folder):
        demand_zones = (
            body.demand_zones if body.demand_zones is not None else _read_workspace_parcels_ro(engine, pid)
        )
        facilities = (
            body.facilities if body.facilities is not None else _read_workspace_facilities_ro(engine, pid)
        )
        roads = body.roads if body.roads is not None else _read_workspace_roads_ro(engine, pid)

        try:
            result = solve_facility_supply_demand_e2sfca(
                demand_zones,
                facilities,
                roads=roads,
                categories=body.categories,
                benchmark_mode=benchmark_mode,
                elderly_beds_per_1000_seniors=elderly_beds,
                overload_threshold=overload_threshold,
                detour_factor=detour_factor,
                snap_tolerance_m=snap_tolerance_m,
                catchment_overrides_m=body.catchment_overrides_m,
                analysis_crs=body.analysis_crs or "auto",
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            _raise_for_value_error(exc)

        saved_id: str | None = None
        fig: dict[str, Any] | None = None
        if body.persist and result.get("status") != "insufficient_data":
            try:
                saved = HealthCheckAssessmentStore(folder, pid).save_assessment(
                    assessment_kind="facility_e2sfca",
                    request_payload=body.model_dump(mode="json"),
                    result=result,
                    title=body.title,
                    project_version=_project_version_ro(engine, pid),
                    note=body.note,
                )
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            saved_id = saved["assessment_id"]
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="evaluate_facility_supply_demand_e2sfca",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=saved_id,
                origin="human",
            )

        return {
            **result,
            "project_id": pid,
            "assessment_id": saved_id,
            "persisted": bool(saved_id),
            "figure": fig,
        }


# ---------------------------------------------------------------------------
# 5. Zero-PII Diurnal Population Vitality Tidal Diagnostics
# ---------------------------------------------------------------------------


@router.post("/vitality-tidal")
def post_vitality_tidal(body: VitalityTidalBody) -> dict[str, Any]:
    min_active = DEFAULT_MIN_ACTIVE_THRESHOLD if body.min_active_threshold is None else body.min_active_threshold

    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            # Strict Zero-PII Guard executes FIRST before any workspace read or solver logic
            assert_no_pii_payload({
                "records": body.records,
                "zones": body.zones,
                "metadata": body.metadata,
                "columns": body.columns,
                "note": body.note,
            })
            zones = body.zones if body.zones is not None else _read_workspace_parcels_ro(engine, pid)
            result = solve_vitality_tidal_diagnostics(
                body.records,
                zones=zones,
                metadata=body.metadata,
                min_active_threshold=min_active,
                analysis_crs=body.analysis_crs or "auto",
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            _raise_for_value_error(exc)

        saved_id: str | None = None
        fig: dict[str, Any] | None = None
        if body.persist and result.get("status") != "insufficient_data":
            try:
                saved = VitalityTidalStore(folder, pid).save_profile(
                    request_payload=body.model_dump(mode="json"),
                    result=result,
                    project_version=_project_version_ro(engine, pid),
                    note=body.note,
                )
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            except (ValueError, *_GEOM_ERRORS) as exc:
                _raise_for_value_error(exc)
            saved_id = saved["profile_id"]
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="analyze_diurnal_vitality_tidal",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=saved_id,
                origin="human",
            )

        return {
            **result,
            "project_id": pid,
            "profile_id": saved_id,
            "persisted": bool(saved_id),
            "figure": fig,
        }


# ---------------------------------------------------------------------------
# 6 & 7. Multi-Epoch Historical Urban Morphology Snapshots & Evolution
# ---------------------------------------------------------------------------


@router.post("/morphology/epoch")
def post_morphology_epoch(body: MorphologyEpochBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (_engine, pid, folder):
        try:
            saved = MorphologyEpochStore(folder, pid).save_epoch(
                epoch_year=body.epoch_year,
                buildings=body.buildings,
                label=body.label,
                roads=body.roads,
                landuse=body.landuse,
                epoch_id=body.epoch_id,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            _raise_for_value_error(exc)
        return {
            "status": "ok",
            "persisted": True,
            "project_id": pid,
            "epoch": saved,
            "disclaimer": LEGAL_DISCLAIMER,
        }


@router.post("/morphology/evolution")
def post_morphology_evolution(body: MorphologyEvolutionBody) -> dict[str, Any]:
    persisted_iou = (
        PERSISTED_IOU_THRESHOLD if body.persisted_iou_threshold is None else body.persisted_iou_threshold
    )
    modified_iou = MODIFIED_IOU_THRESHOLD if body.modified_iou_threshold is None else body.modified_iou_threshold

    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            epochs = (
                body.epochs
                if body.epochs is not None
                else MorphologyEpochStore(folder, pid).list_epochs(limit=50, include_geometries=True)
            )
            parcel_boundary = (
                body.parcel_boundary
                if body.parcel_boundary is not None
                else _read_workspace_boundary_ro(engine, pid)
            )
            result = solve_morphology_evolution(
                epochs,
                parcel_boundary=parcel_boundary,
                analysis_crs=body.analysis_crs or "auto",
                persisted_iou_threshold=persisted_iou,
                modified_iou_threshold=modified_iou,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            _raise_for_value_error(exc)

        saved_id: str | None = None
        fig: dict[str, Any] | None = None
        if body.persist and result.get("status") != "insufficient_data":
            try:
                saved = HealthCheckAssessmentStore(folder, pid).save_assessment(
                    assessment_kind="morphology_evolution",
                    request_payload=body.model_dump(mode="json"),
                    result=result,
                    title=body.title,
                    project_version=_project_version_ro(engine, pid),
                    note=body.note,
                )
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            saved_id = saved["assessment_id"]
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="analyze_historical_morphology_evolution",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=saved_id,
                origin="human",
            )

        return {
            **result,
            "project_id": pid,
            "assessment_id": saved_id,
            "persisted": bool(saved_id),
            "figure": fig,
        }


# ---------------------------------------------------------------------------
# 8 & 9. Consolidated 2025 Urban Health Check Scorecard (GET RO / POST Save)
# ---------------------------------------------------------------------------


@router.get("/scorecard")
def get_urban_health_scorecard(
    project_id: str = Query(..., min_length=1, max_length=96),
) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            return build_urban_health_scorecard_ro(folder, pid)
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc


@router.post("/scorecard")
def post_urban_health_scorecard(body: HealthScorecardSaveBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            compact_scorecard = build_urban_health_scorecard_ro(folder, pid, include_overlays=False)
            if compact_scorecard["completed_dimensions"] == 0 or compact_scorecard["status"] == "insufficient_data":
                return {
                    "status": compact_scorecard["status"],
                    "persisted": False,
                    "project_id": pid,
                    "assessment_id": None,
                    "scorecard": compact_scorecard,
                    "disclaimer": LEGAL_DISCLAIMER,
                }
            saved = HealthCheckAssessmentStore(folder, pid).save_assessment(
                assessment_kind="health_scorecard",
                request_payload=body.model_dump(mode="json"),
                result=compact_scorecard,
                assessment_id=body.assessment_id,
                title=body.title,
                project_version=_project_version_ro(engine, pid),
                note=body.note,
            )
            updated = build_urban_health_scorecard_ro(folder, pid, include_overlays=True)
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            _raise_for_value_error(exc)

        return {
            "status": updated["status"],
            "persisted": True,
            "project_id": pid,
            "assessment_id": saved["assessment_id"],
            "scorecard": updated,
            "disclaimer": LEGAL_DISCLAIMER,
        }
